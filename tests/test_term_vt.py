"""Tests for bob.term_vt.Screen -- the pure VT100/xterm emulator for Tier 3.

Every assertion here is pure: bytes in, grid out, no PTY, no server, no browser. Split-feed
correctness (an escape sequence or a UTF-8 character arriving across two feed() calls) is the
single most likely real-world bug, so it gets its own dedicated section.
"""
import base64
import contextlib
import io
import json
import os
import queue
import shlex
import signal
import sys
import tempfile
import threading
import time
import tty
import unittest
from unittest import mock

from bob import config, gateway, term_gate, term_vt
from bob.term_vt import Screen


FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def _rows(snap):
    return {r[0]: r for r in snap["rows"]}


def _txt(s, r):
    """The row's text straight off the grid, right-trimmed. Deliberately NOT via snapshot():
    these assertions are about what a painter would draw, not about the diff protocol."""
    return "".join(c[0] for c in s.grid[r]).rstrip()


def _grid(s):
    return [_txt(s, r) for r in range(s.rows)]


def _codes(s, r):
    return [c[1] for c in s.grid[r]]


def _capture(name):
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


class TestBasicText(unittest.TestCase):
    def test_simple_text_and_cursor(self):
        s = Screen(cols=20, rows=5)
        s.feed(b"abc")
        snap = s.snapshot(-1)
        rows = _rows(snap)
        self.assertEqual(rows[0][1], "abc")
        self.assertEqual(snap["cursor"], [0, 3])

    def test_cr_lf_bs(self):
        s = Screen(cols=20, rows=5)
        s.feed(b"hello")
        self.assertEqual((s.cur_r, s.cur_c), (0, 5))
        s.feed(b"\x08\x08")           # BS BS -> col 3
        self.assertEqual(s.cur_c, 3)
        s.feed(b"WO")                 # overwrite l,o -> "helWO"
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "helWO")
        s.feed(b"\r\n")                # CR then LF -> row 1, col 0
        self.assertEqual((s.cur_r, s.cur_c), (1, 0))
        s.feed(b"X")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[1][1], "X")

    def test_tabs(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"a\tb")
        # 'a' at col0 -> cursor 1; TAB -> next stop of 8 -> col8; 'b' at col8 -> cursor 9
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1][0], "a")
        self.assertEqual(rows[0][1][8], "b")
        self.assertEqual(s.cur_c, 9)

    def test_lf_alone_does_not_carriage_return(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"ab\n")   # bare LF: down one row, column unchanged (real VT100 semantics)
        self.assertEqual((s.cur_r, s.cur_c), (1, 2))


class TestCursorMoves(unittest.TestCase):
    def test_cup_and_clear(self):
        s = Screen(cols=20, rows=8)
        s.feed(b"\x1b[2J\x1b[5;10Hx")
        snap = s.snapshot(-1)
        rows = _rows(snap)
        self.assertEqual(rows[4][1][9], "x")
        # every other visible cell on that row is still default blank
        self.assertEqual(rows[4][1][:9], " " * 9)
        # no other row has any non-blank content
        for r, entry in rows.items():
            if r != 4:
                self.assertEqual(entry[1], "")

    def test_cuu_cud_cuf_cub(self):
        s = Screen(cols=20, rows=10)
        s.feed(b"\x1b[5;5H")           # row4,col4 (0-based)
        s.feed(b"\x1b[2A")              # up 2 -> row2
        self.assertEqual(s.cur_r, 2)
        s.feed(b"\x1b[3B")              # down 3 -> row5
        self.assertEqual(s.cur_r, 5)
        s.feed(b"\x1b[2C")              # right 2 -> col6
        self.assertEqual(s.cur_c, 6)
        s.feed(b"\x1b[4D")              # left 4 -> col2
        self.assertEqual(s.cur_c, 2)

    def test_cursor_clamped_to_screen(self):
        s = Screen(cols=10, rows=5)
        s.feed(b"\x1b[100;100H")
        self.assertEqual((s.cur_r, s.cur_c), (4, 9))
        s.feed(b"\x1b[100A")
        self.assertEqual(s.cur_r, 0)


class TestErase(unittest.TestCase):
    def test_el_variants(self):
        s = Screen(cols=10, rows=2)
        s.feed(b"0123456789")
        s.feed(b"\x1b[1;6H\x1b[0K")   # from col5 to end of line
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "01234")

        s2 = Screen(cols=10, rows=2)
        s2.feed(b"0123456789")
        s2.feed(b"\x1b[1;6H\x1b[1K")  # from start to col5 inclusive
        rows2 = _rows(s2.snapshot(-1))
        self.assertEqual(rows2[0][1][:6], " " * 6)
        self.assertEqual(rows2[0][1][6:], "6789")

        s3 = Screen(cols=10, rows=2)
        s3.feed(b"0123456789")
        s3.feed(b"\x1b[1;6H\x1b[2K")  # whole line
        rows3 = _rows(s3.snapshot(-1))
        self.assertEqual(rows3.get(0, [0, "", []])[1], "")

    def test_ed_variants(self):
        s = Screen(cols=5, rows=3)
        s.feed(b"\x1b[1;1HAAAAA\x1b[2;1HBBBBB\x1b[3;1HCCCCC")
        s.feed(b"\x1b[2;3H\x1b[0J")   # cursor to end of screen
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AAAAA")
        self.assertEqual(rows[1][1], "BB")
        self.assertEqual(rows.get(2, [2, "", []])[1], "")

        s2 = Screen(cols=5, rows=3)
        s2.feed(b"\x1b[1;1HAAAAA\x1b[2;1HBBBBB\x1b[3;1HCCCCC")
        s2.feed(b"\x1b[2;3H\x1b[1J")  # start of screen to cursor
        rows2 = _rows(s2.snapshot(-1))
        self.assertEqual(rows2.get(0, [0, "", []])[1], "")
        self.assertEqual(rows2[1][1][:3], "   ")
        self.assertEqual(rows2[1][1][3:], "BB")
        self.assertEqual(rows2[2][1], "CCCCC")


class TestEraseUsesActiveSgr(unittest.TestCase):
    def test_erase_paints_with_current_background(self):
        s = Screen(cols=10, rows=2)
        s.feed(b"\x1b[44m")     # blue background
        s.feed(b"\x1b[2K")       # erase whole current line under that background
        rows = _rows(s.snapshot(-1))
        # trailing default blanks are normally trimmed to "" -- but these carry a background,
        # so the row must report a run covering the full width, not an empty run list.
        self.assertEqual(rows[0][1], " " * 10)
        self.assertEqual(rows[0][2], [[0, 10, "44"]])


class TestSGR(unittest.TestCase):
    def test_color_carries_and_resets(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b[31mR\x1b[0mN")
        rows = _rows(s.snapshot(-1))
        text, runs = rows[0][1], rows[0][2]
        self.assertEqual(text, "RN")
        self.assertEqual(runs, [[0, 1, "31"]])   # only R is styled; N carries no run

    def test_bold_and_reverse_combine(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b[1;7mX")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][2], [[0, 1, "1;7"]])

    def test_256_and_truecolor(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b[38;5;208mA\x1b[0m\x1b[48;2;10;20;30mB")
        rows = _rows(s.snapshot(-1))
        runs = {tuple(r[:2]): r[2] for r in [rows[0]]}
        text, runlist = rows[0][1], rows[0][2]
        self.assertEqual(text, "AB")
        self.assertEqual(runlist, [[0, 1, "38;5;208"], [1, 2, "48;2;10;20;30"]])

    def test_truncated_extended_color_is_noop_not_leaked_attribute(self):
        # A truncated "38;5" (no palette index) or "38;2" (no RGB) must never fall through and
        # have its leftover numeric sub-param reinterpreted as an ordinary SGR code -- 5 is
        # blink, 2 is dim. This used to leak: \x1b[38;5m turned blink on.
        for seq, attr in ((b"\x1b[38;5mX", "blink"), (b"\x1b[48;5mY", "blink"),
                           (b"\x1b[38;2mX", "dim"), (b"\x1b[48;2mY", "dim")):
            s = Screen(cols=10, rows=2)
            s.feed(seq)
            self.assertFalse(getattr(s, attr), "sequence %r leaked into %s" % (seq, attr))
            self.assertIsNone(s.fg)
            self.assertIsNone(s.bg)
            rows = _rows(s.snapshot(-1))
            self.assertEqual(rows[0][2], [])   # no spurious run at all

        # a partially-given truecolor (only 1 of 3 components) must also be fully swallowed
        s2 = Screen(cols=10, rows=2)
        s2.feed(b"\x1b[38;2;10mZ")
        self.assertIsNone(s2.fg)
        self.assertFalse(s2.dim)
        rows2 = _rows(s2.snapshot(-1))
        self.assertEqual(rows2[0][2], [])

        # a bare "38" (nothing following) must also be a clean no-op
        s3 = Screen(cols=10, rows=2)
        s3.feed(b"\x1b[38mZ")
        self.assertIsNone(s3.fg)
        rows3 = _rows(s3.snapshot(-1))
        self.assertEqual(rows3[0][2], [])

        # a valid extended color followed by a real attribute still works (the good path is
        # not collateral damage from the truncated-path fix)
        s4 = Screen(cols=10, rows=2)
        s4.feed(b"\x1b[38;5;208;1mZ")
        self.assertEqual(s4.fg, "38;5;208")
        self.assertTrue(s4.bold)


class TestAltScreen(unittest.TestCase):
    def test_primary_preserved_across_alt(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"primary1")
        self.assertFalse(s.alt)
        s.feed(b"\x1b[?1049h")
        self.assertTrue(s.alt)
        s.feed(b"\x1b[1;1HALTBUF")
        rows_alt = _rows(s.snapshot(-1))
        self.assertEqual(rows_alt[0][1], "ALTBUF")

        s.feed(b"\x1b[?1049l")
        self.assertFalse(s.alt)
        rows_primary = _rows(s.snapshot(-1))
        self.assertEqual(rows_primary[0][1], "primary1")


class TestScrollRegion(unittest.TestCase):
    def test_only_region_rows_scroll(self):
        s = Screen(cols=10, rows=6)
        for r in range(6):
            s.feed(("\x1b[%d;1H%s" % (r + 1, chr(ord("A") + r))).encode())
        s.feed(b"\x1b[2;5r")     # region = rows 1..4 (0-based)
        s.feed(b"\x1b[5;1H")     # cursor to row4 (0-based) = scroll_bot
        s.feed(b"\n\n\n")        # three scroll-ups
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows.get(0, [0, "A", []])[1], "A")     # untouched, above region
        self.assertEqual(rows.get(5, [5, "F", []])[1], "F")     # untouched, below region
        self.assertEqual(rows[1][1], "E")                        # shifted up 3: B,C,D,E -> E
        self.assertEqual(rows.get(2, [2, "", []])[1], "")
        self.assertEqual(rows.get(3, [3, "", []])[1], "")
        self.assertEqual(rows.get(4, [4, "", []])[1], "")

    def test_reverse_index_scrolls_down_at_top(self):
        s = Screen(cols=5, rows=4)
        s.feed(b"\x1b[1;1HAAAAA\x1b[2;1HBBBBB\x1b[3;1HCCCCC\x1b[4;1HDDDDD")
        s.feed(b"\x1b[2;3r")      # region rows 1..2 (0-based)
        s.feed(b"\x1b[2;1H")       # cursor to row1 = scroll_top
        s.feed(b"\x1bM")           # RI -> scroll region down
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AAAAA")   # unaffected
        self.assertEqual(rows.get(1, [1, "", []])[1], "")   # blank inserted at top of region
        self.assertEqual(rows[2][1], "BBBBB")   # shifted down
        self.assertEqual(rows[3][1], "DDDDD")   # unaffected


class TestAutowrap(unittest.TestCase):
    def test_wraps_at_right_margin(self):
        s = Screen(cols=5, rows=3)
        s.feed(b"ABCDE")
        self.assertEqual((s.cur_r, s.cur_c), (0, 4))
        self.assertTrue(s.pending_wrap)
        s.feed(b"F")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "ABCDE")
        self.assertEqual(rows[1][1], "F")
        self.assertEqual((s.cur_r, s.cur_c), (1, 1))

    def test_no_wrap_when_decawm_off(self):
        s = Screen(cols=5, rows=3)
        s.feed(b"\x1b[?7l")
        s.feed(b"ABCDEF")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "ABCDF")   # F overwrote E at the last column
        self.assertEqual(s.cur_r, 0)             # never moved to row 1


class TestCursorVisibility(unittest.TestCase):
    def test_dectcem(self):
        s = Screen(cols=10, rows=3)
        self.assertTrue(s.cursor_visible)
        s.feed(b"\x1b[?25l")
        self.assertFalse(s.cursor_visible)
        s.feed(b"\x1b[?25h")
        self.assertTrue(s.cursor_visible)


class TestSnapshotScreenStateFields(unittest.TestCase):
    """`cursor_visible`, `bracketed_paste` and `bell` -- the parity-integration gap: the client
    (`ext_vt.js`) already reads these three off every SSE snapshot; this class pins that the
    server actually puts them there, and that a bell/mode change alone never bumps `v` (that
    counter is reserved for row content -- see the module docstring's "`v` is monotonic")."""

    def test_dectcem_flows_into_snapshot(self):
        s = Screen(cols=10, rows=3)
        self.assertTrue(s.snapshot(-1)["cursor_visible"])
        s.feed(b"\x1b[?25l")
        self.assertFalse(s.snapshot(-1)["cursor_visible"])
        s.feed(b"\x1b[?25h")
        self.assertTrue(s.snapshot(-1)["cursor_visible"])

    def test_bracketed_paste_flips_in_snapshot(self):
        s = Screen(cols=10, rows=3)
        self.assertFalse(s.snapshot(-1)["bracketed_paste"])
        s.feed(b"\x1b[?2004h")
        self.assertTrue(s.snapshot(-1)["bracketed_paste"])
        s.feed(b"\x1b[?2004l")
        self.assertFalse(s.snapshot(-1)["bracketed_paste"])

    def test_bell_increments_and_holds_steady_between_bells(self):
        s = Screen(cols=10, rows=3)
        self.assertEqual(s.snapshot(-1)["bell"], 0)
        s.feed(b"\x07")
        self.assertEqual(s.snapshot(-1)["bell"], 1)
        # a snapshot with no bell fed in between must not change the count
        self.assertEqual(s.snapshot(-1)["bell"], 1)
        s.feed(b"\x07\x07\x07")
        self.assertEqual(s.snapshot(-1)["bell"], 4)

    def test_bell_survives_alt_screen_round_trip(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x07\x07")
        self.assertEqual(s.bell, 2)
        s.feed(b"\x1b[?1049h")   # enter alt
        self.assertEqual(s.bell, 2)
        s.feed(b"\x07")
        self.assertEqual(s.bell, 3)
        s.feed(b"\x1b[?1049l")   # leave alt -- must not reset the counter
        self.assertEqual(s.bell, 3)

    def test_bell_survives_ris(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x07\x07")
        self.assertEqual(s.bell, 2)
        s.feed(b"\x1bc")         # RIS -- bell is a client-event stream, not screen state
        self.assertEqual(s.bell, 2)
        s.feed(b"\x07")
        self.assertEqual(s.bell, 3)

    def test_ris_resets_cursor_visible_and_bracketed_paste(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?25l\x1b[?2004h")
        self.assertFalse(s.cursor_visible)
        self.assertTrue(s.bracketed_paste)
        s.feed(b"\x1bc")
        self.assertTrue(s.cursor_visible)
        self.assertFalse(s.bracketed_paste)

    def test_bell_alone_does_not_bump_v(self):
        s = Screen(cols=10, rows=3)
        v1 = s.v
        s.feed(b"\x07\x07\x07")
        self.assertEqual(s.v, v1)

    def test_dectcem_toggle_alone_does_not_bump_v(self):
        s = Screen(cols=10, rows=3)
        v1 = s.v
        s.feed(b"\x1b[?25l")
        self.assertEqual(s.v, v1)
        s.feed(b"\x1b[?25h")
        self.assertEqual(s.v, v1)

    def test_bracketed_paste_toggle_alone_does_not_bump_v(self):
        s = Screen(cols=10, rows=3)
        v1 = s.v
        s.feed(b"\x1b[?2004h")
        self.assertEqual(s.v, v1)
        s.feed(b"\x1b[?2004l")
        self.assertEqual(s.v, v1)


class TestMouseReportingSnapshot(unittest.TestCase):
    """`mouse` -- DEC private tracking modes `?1000`/`?1002`/`?1003` (most inclusive wins) and
    `?1006` (SGR extended coordinates), tracked independently and published in `snapshot()`
    exactly the way `bracketed_paste` already is. The emulator only records that a program
    REQUESTED tracking; it generates no mouse events itself -- that is the client's job (see the
    module docstring's "Explicitly out of scope" section)."""

    def test_default_is_no_tracking(self):
        s = Screen(cols=10, rows=3)
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 0, "sgr": False})

    def test_mode_1000_flips_in_snapshot(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1000h")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 1000)
        s.feed(b"\x1b[?1000l")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 0)

    def test_mode_1002_and_1003_each_set_their_own_mode(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1002h")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 1002)
        s.feed(b"\x1b[?1002l\x1b[?1003h")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 1003)
        s.feed(b"\x1b[?1003l")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 0)

    def test_layering_falls_back_to_1002_when_1003_turns_off(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1002h")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 1002)
        s.feed(b"\x1b[?1003h")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 1003)   # most inclusive wins
        s.feed(b"\x1b[?1003l")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 1002)   # falls back, NOT to 0
        s.feed(b"\x1b[?1002l")
        self.assertEqual(s.snapshot(-1)["mouse"]["mode"], 0)

    def test_sgr_flips_independently_of_mode(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1006h")
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 0, "sgr": True})
        s.feed(b"\x1b[?1006l")
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 0, "sgr": False})

    def test_combined_real_world_sequence(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1002h\x1b[?1006h")
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 1002, "sgr": True})
        s.feed(b"\x1b[?1006l\x1b[?1002l")
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 0, "sgr": False})

    def test_ris_resets_mouse_state(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1003h\x1b[?1006h")
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 1003, "sgr": True})
        s.feed(b"\x1bc")         # RIS
        self.assertEqual(s.snapshot(-1)["mouse"], {"mode": 0, "sgr": False})

    def test_mouse_mode_toggle_does_not_corrupt_surrounding_stream(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"A\x1b[?1000hB")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AB")

    def test_mouse_mode_toggle_alone_does_not_bump_v(self):
        s = Screen(cols=10, rows=3)
        v1 = s.v
        s.feed(b"\x1b[?1002h\x1b[?1006h\x1b[?1002l\x1b[?1006l")
        self.assertEqual(s.v, v1)


class TestFocusReportingSnapshot(unittest.TestCase):
    """`focus_events` -- DEC private mode `?1004`, tracked and published in `snapshot()` exactly
    the way `bracketed_paste`/`mouse` already are (see TestMouseReportingSnapshot, the model for
    this class at every step). The emulator only records that a program REQUESTED focus in/out
    reports; it generates no focus events itself -- that is the client's job."""

    def test_default_is_false(self):
        s = Screen(cols=10, rows=3)
        self.assertFalse(s.snapshot(-1)["focus_events"])

    def test_mode_1004_flips_in_snapshot(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1004h")
        self.assertTrue(s.snapshot(-1)["focus_events"])
        s.feed(b"\x1b[?1004l")
        self.assertFalse(s.snapshot(-1)["focus_events"])

    def test_ris_resets_focus_events(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1004h")
        self.assertTrue(s.snapshot(-1)["focus_events"])
        s.feed(b"\x1bc")         # RIS
        self.assertFalse(s.snapshot(-1)["focus_events"])

    def test_focus_events_toggle_does_not_corrupt_surrounding_stream(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"A\x1b[?1004hB")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AB")

    def test_focus_events_toggle_alone_does_not_bump_v(self):
        s = Screen(cols=10, rows=3)
        v1 = s.v
        s.feed(b"\x1b[?1004h\x1b[?1004l")
        self.assertEqual(s.v, v1)

    def test_rides_the_sse_frame_the_way_mouse_does(self):
        """Not just Screen.snapshot() in isolation -- pins that `focus_events` actually reaches
        the wire the same way `mouse` does (see TestWireFormat, which pins the full key set)."""
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1004h")
        snap = s.snapshot(-1)
        self.assertIn("focus_events", snap)
        self.assertIs(snap["focus_events"], True)


class TestSnapshotVersioning(unittest.TestCase):
    def test_only_changed_rows_returned_and_v_bumps(self):
        s = Screen(cols=20, rows=5)
        s.feed(b"abc")
        snap1 = s.snapshot(-1)
        v1 = snap1["v"]
        self.assertTrue(v1 > 0)

        s.feed(b"\x1b[3;1Hxyz")   # only row 2 (0-based) touched
        snap2 = s.snapshot(v1)
        self.assertEqual(len(snap2["rows"]), 1)
        self.assertEqual(snap2["rows"][0][0], 2)
        self.assertGreater(snap2["v"], v1)

        # nothing changed since the latest v -> empty rows, cursor/alt still present
        snap3 = s.snapshot(snap2["v"])
        self.assertEqual(snap3["rows"], [])
        self.assertIn("cursor", snap3)
        self.assertIn("alt", snap3)

    def test_pure_cursor_move_does_not_bump_v(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"hi")
        v1 = s.v
        s.feed(b"\x1b[1;1H")   # cursor move only, no grid write
        self.assertEqual(s.v, v1)


class TestSplitFeeds(unittest.TestCase):
    def test_csi_split_across_calls(self):
        s = Screen(cols=20, rows=5)
        s.feed(b"\x1b[3")
        s.feed(b"1mR")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][2], [[0, 1, "31"]])

    def test_csi_split_right_after_esc(self):
        s = Screen(cols=20, rows=5)
        s.feed(b"\x1b")
        s.feed(b"[5;10Hx")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[4][1][9], "x")

    def test_utf8_multibyte_split_across_calls(self):
        s = Screen(cols=20, rows=3)
        chunk = "café".encode("utf-8")   # 'é' is 2 bytes: 0xc3 0xa9
        split_at = len("caf".encode("utf-8")) + 1  # split inside the 2-byte char
        s.feed(chunk[:split_at])
        s.feed(chunk[split_at:])
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "café")

    def test_osc_terminator_split_across_calls(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b]0;hello")
        s.feed(b"\x07AFTER")
        self.assertEqual(s.title, "hello")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AFTER")


class TestResize(unittest.TestCase):
    """Screen.resize -- the Screen-side half of Tier 3's TIOCSWINSZ rule."""

    def test_grow_pads_and_shrink_crops(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"abcdefghij")            # fills row 0 exactly
        s.resize(20, 3)
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "abcdefghij")   # preserved, not corrupted by the grow
        self.assertEqual(s.cols, 20)
        s.resize(5, 3)
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "abcde")         # cropped to the new width, not wrapped

    def test_row_count_changes(self):
        s = Screen(cols=10, rows=5)
        s.feed(b"row0\r\nrow1\r\nrow2")
        s.resize(10, 2)                   # shrink rows: row 2 is gone
        self.assertEqual(s.rows, 2)
        snap = s.snapshot(-1)
        self.assertEqual(len(snap["rows"]), 2)
        s.resize(10, 5)                   # grow back: new rows are blank, not garbage
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[2][1], "")
        self.assertEqual(rows[2][2], [])

    def test_cursor_and_scroll_region_clamped(self):
        s = Screen(cols=20, rows=10)
        s.feed(b"\x1b[3;8r")              # scroll region rows 3-8
        s.feed(b"\x1b[9;15H")             # cursor at row 9 (0-based 8), col 15 (0-based 14)
        s.resize(10, 5)
        self.assertLess(s.cur_r, 5)
        self.assertLess(s.cur_c, 10)
        self.assertEqual((s.scroll_top, s.scroll_bot), (0, 4))

    def test_resize_forces_full_redraw_on_next_snapshot(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"hi")
        v0 = s.snapshot(-1)["v"]
        snap_before = s.snapshot(v0)
        self.assertEqual(snap_before["rows"], [])     # nothing changed since v0 yet
        s.resize(20, 3)
        snap_after = s.snapshot(v0)
        self.assertEqual(len(snap_after["rows"]), 3)  # every row redrawn, not just the resized one

    def test_noop_when_dimensions_unchanged(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"x")
        v0 = s.v
        s.resize(10, 3)
        self.assertEqual(s.v, v0)          # no spurious version bump / dirty-all


class TestOutOfScopeConsumed(unittest.TestCase):
    def test_mouse_reporting_modes_consumed_without_corrupting_stream(self):
        """Mouse tracking modes are now STATE, tracked and published via snapshot()["mouse"]
        (see TestMouseReportingSnapshot) -- they are no longer discarded no-ops. What this test
        protects is narrower and still true: the private-mode sequences must be consumed cleanly
        at the byte level, without corrupting or dropping the surrounding text stream."""
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b[?1000h\x1b[?1002h\x1b[?1006habc\x1b[?1000l\x1b[?1006ldef")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "abcdef")

    def test_bracketed_paste_is_noop(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b[?2004hpasted\x1b[?2004l")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "pasted")

    def test_sixel_dcs_consumed_without_corrupting_stream(self):
        s = Screen(cols=20, rows=3)
        # DCS ... ST, with a payload full of bytes that could look like other sequences
        payload = b"q\"1;1;100;100#0;2;0;0;0#0!100~~\x1b[31m"
        s.feed(b"\x1bP" + payload + b"\x1b\\AFTER")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AFTER")
        self.assertEqual(rows[0][2], [])   # the fake "\x1b[31m" inside the DCS body must NOT apply

    def test_osc_beyond_title_discarded(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b]52;c;bm9pc2U=\x07AFTER")
        rows = _rows(s.snapshot(-1))
        self.assertEqual(rows[0][1], "AFTER")
        self.assertEqual(s.title, "")   # unrelated OSC must not clobber title

    def test_title_set_osc0_and_osc2(self):
        s = Screen(cols=20, rows=3)
        s.feed(b"\x1b]0;window title\x07")
        self.assertEqual(s.title, "window title")
        s.feed(b"\x1b]2;icon title\x1b\\")
        self.assertEqual(s.title, "icon title")


class _FakeHeaders:
    def __init__(self, headers=None):
        self._h = {"Host": "localhost:8790", **(headers or {})}   # real requests always carry a Host

    def get(self, key, default=""):
        return self._h.get(key, default)


class _FakeHandler:
    """Stands in for the real Handler: records the one _json() call a route makes."""

    def __init__(self, headers=None):
        self.headers = _FakeHeaders(headers)
        self.calls = []

    def _json(self, obj, code=200, etag=False):
        self.calls.append((obj, code))


class _Q:
    """Stands in for urlparse's result -- only `.query` is used by screen_stream."""

    def __init__(self, q):
        self.query = q


def _drain(pt, timeout=10.0):
    """Wait for the reader thread to finish the PTY (it owns the waitpid)."""
    _wait_for(lambda: pt.done, timeout)
    return pt


def _wait_for(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def _join_deferred_starts(timeout=15.0):
    """A fresh folder shell's resume/new start is DEFERRED (`_folder_settled` holds ~1.5s before
    typing). Join those threads inside the test's patch scope: left running they type/back-stop
    after the patches are undone and leak calls into the next test."""
    for p in list(term_vt.PTYS.values()):
        t = p.deferred
        if t is not None:
            t.join(timeout)


class TestClampAndIsClaude(unittest.TestCase):
    def test_clamp_int_within_bounds(self):
        self.assertEqual(term_vt._clamp_int(80, 20, 500, 100), 80)

    def test_clamp_int_clamps_out_of_range(self):
        self.assertEqual(term_vt._clamp_int(5, 20, 500, 100), 20)
        self.assertEqual(term_vt._clamp_int(99999, 20, 500, 100), 500)

    def test_clamp_int_falls_back_on_garbage(self):
        self.assertEqual(term_vt._clamp_int("nope", 20, 500, 100), 100)
        self.assertEqual(term_vt._clamp_int(None, 20, 500, 100), 100)

    def test_is_claude_true_for_unprefixed_id(self):
        self.assertTrue(term_vt._is_claude("170670c5-f8c1-4ac9-90aa-a1706021166a"))

    def test_is_claude_false_for_a_provider_prefix(self):
        from bob.registry import PROVIDERS
        prefixed = [p for p in PROVIDERS if p.prefix]
        if not prefixed:
            self.skipTest("no prefixed provider registered")
        self.assertFalse(term_vt._is_claude(prefixed[0].prefix + "some-id"))


class _FakePs:
    """Stands in for subprocess.run's CompletedProcess -- only .returncode/.stdout are read."""

    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout


class TestNoteForegroundPrimitives(unittest.TestCase):
    def test_wrapper_keeps_pgid_after_claude_exit(self):
        import select
        import subprocess

        # A wrapper can retain its foreground group after its Claude child exits.
        # Substitute tcgetpgrp with that unchanging group, but use a real process.
        child = subprocess.Popen([sys.executable, "-c",
                                  "import time; print('ready', flush=True); time.sleep(60)"],
                                 stdout=subprocess.PIPE, start_new_session=True)
        kq = None
        try:
            self.assertEqual(child.stdout.readline(), b"ready\n")
            pid = child.pid
            if hasattr(select, "kqueue"):
                kq = select.kqueue()
                kq.control([select.kevent(pid, filter=select.KQ_FILTER_PROC,
                                          flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                          fflags=select.KQ_NOTE_EXIT)], 0, 0)
            pt = term_vt.Pty(pid=pid, fd=7, screen=Screen())
            with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=pid), \
                 mock.patch.object(term_vt, "_claude_in_pgid", return_value=pid), \
                 mock.patch.object(term_vt, "_FG_CACHE", {pid: (pid, time.monotonic() + 60)}):
                ident = term_vt._fg_claude_ident(7)
                self.assertEqual(ident, (pid, pid))
                self.assertTrue(term_vt._note_target_ok(pt, 7, 0, ident))
                child.kill()
                if kq:
                    self.assertTrue(kq.control(None, 1, 3))
                else:
                    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
                self.assertFalse(term_vt._note_target_ok(pt, 7, 0, ident), "unreaped child")
                child.wait(timeout=3)
                self.assertFalse(term_vt._note_target_ok(pt, 7, 0, ident), "reaped child")
        finally:
            if kq:
                kq.close()
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
            child.stdout.close()

    def test_foreground_switch_between_reads_blesses_nothing(self):
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=[101, 102]), \
             mock.patch.object(term_vt, "_claude_in_pgid", return_value=103), \
             mock.patch.object(term_vt, "_claude_alive_in", return_value=True):
            self.assertIsNone(term_vt._fg_claude_ident(7))
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=[101, 101]), \
             mock.patch.object(term_vt, "_claude_in_pgid", return_value=103), \
             mock.patch.object(term_vt, "_claude_alive_in", return_value=True):
            self.assertEqual(term_vt._fg_claude_ident(7), (101, 103))

    def test_note_primitives_never_read_fg_cache(self):
        class ForbiddenCache(dict):
            def get(self, *args):
                raise AssertionError("note verification used foreground cache")
        pt = term_vt.Pty(pid=101, fd=7, screen=Screen())
        with mock.patch.object(term_vt, "_FG_CACHE", ForbiddenCache({101: (103, float('inf'))})), \
             mock.patch.object(term_vt, "_fg_claude_pid", side_effect=AssertionError("cached probe")), \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=101), \
             mock.patch.object(term_vt, "_claude_in_pgid", side_effect=[0, 103]), \
             mock.patch.object(term_vt, "_claude_alive_in", return_value=True):
            self.assertIsNone(term_vt._fg_claude_ident(7))
            ident = term_vt._fg_claude_ident(7)
            self.assertEqual(ident, (101, 103))
            self.assertTrue(term_vt._note_target_ok(pt, 7, 0, ident))

    def test_dedicated_pane_leader_group_is_accepted(self):
        pt = term_vt.Pty(pid=101, fd=7, screen=Screen())
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=101), \
             mock.patch.object(term_vt, "_claude_in_pgid", return_value=103), \
             mock.patch.object(term_vt, "_claude_alive_in", return_value=True):
            ident = term_vt._fg_claude_ident(pt.fd)
            self.assertEqual(ident, (pt.pid, 103))
            self.assertTrue(term_vt._note_target_ok(pt, 7, 0, ident))

    def test_target_guards_and_final_foreground_check(self):
        pt = term_vt.Pty(pid=101, fd=7, screen=Screen())
        with mock.patch.object(term_vt, "_claude_alive_in", return_value=True) as alive, \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=101) as foreground:
            self.assertTrue(term_vt._note_target_ok(pt, 7, 0, (101, 103)))
            alive.assert_called_once_with(103, 101)
            foreground.assert_called_once_with(7)
            for change in ("gen", "fd", "closing", "parked"):
                with self.subTest(change=change):
                    pt.write_gen, pt.fd, pt.closing, pt.fd_parked = 0, 7, False, set()
                    if change == "gen": pt.write_gen = 1
                    if change == "fd": pt.fd = 8
                    if change == "closing": pt.closing = True
                    if change == "parked": pt.fd_parked.add(7)
                    self.assertFalse(term_vt._note_target_ok(pt, 7, 0, (101, 103)))
            pt.write_gen, pt.fd, pt.closing, pt.fd_parked = 0, 7, False, set()
            foreground.side_effect = OSError("closed")
            self.assertFalse(term_vt._note_target_ok(pt, 7, 0, (101, 103)))

    def test_linux_proc_zombie_fails_closed(self):
        with mock.patch.object(term_vt.sys, "platform", "linux"), \
             mock.patch.object(term_vt.os, "getpgid", return_value=101), \
             mock.patch.object(term_vt.os.path, "isdir", return_value=True), \
             mock.patch("builtins.open", mock.mock_open(read_data="103 (name with ) chars) Z 1")):
            self.assertFalse(term_vt._claude_alive_in(103, 101))

    def test_input_snapshot_captures_input_screen_and_retarget(self):
        pt = term_vt.Pty(fd=7, screen=Screen(cols=20, rows=12))
        first = term_vt.input_snapshot(pt)
        self.assertEqual(first, (0, term_vt._body_rows_version(pt), 0, None))
        pt.input_seq += 1
        typed = term_vt.input_snapshot(pt)
        self.assertNotEqual(first, typed)
        pt.screen.feed(b"body")
        output = term_vt.input_snapshot(pt)
        self.assertNotEqual(typed, output)
        with term_vt._LOCK:
            term_vt._retarget(pt)
        self.assertNotEqual(output, term_vt.input_snapshot(pt))


class TestForegroundIsClaude(unittest.TestCase):
    """`_foreground_is_claude()` -- the pty-liveness check behind GET /api/term/attached.
    `os.tcgetpgrp`/`subprocess.run` are mocked throughout: this asserts the function's own
    logic, not the real `ps`/tty machinery (which `TestAttachedRoute` doesn't touch either,
    per the task's own guidance to mock rather than depend on a real `claude` process).

    setUp/tearDown clear the pgid cache so these tests (several of which reuse pgid 4242) never
    depend on run order or leak state into `TestForegroundIsClaudeCache` below."""

    def setUp(self):
        term_vt._FG_CACHE.clear()

    def tearDown(self):
        term_vt._FG_CACHE.clear()

    def test_true_when_ps_reports_claude(self):
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=4242), \
             mock.patch.object(term_vt.subprocess, "run", return_value=_FakePs(0, "claude\n")):
            self.assertTrue(term_vt._foreground_is_claude(7))

    def test_false_when_ps_reports_a_different_command(self):
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=4242), \
             mock.patch.object(term_vt.subprocess, "run", side_effect=[_FakePs(0, "bash\n"), _FakePs(1, "")]):
            self.assertFalse(term_vt._foreground_is_claude(7))

    def test_false_when_tcgetpgrp_raises(self):
        """A dead/invalid fd: tcgetpgrp raises OSError -- report False, never propagate."""
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=OSError("bad fd")):
            self.assertFalse(term_vt._foreground_is_claude(7))

    def test_false_when_ps_raises(self):
        """Unsupported platform / no `ps` on PATH -- report False, never propagate."""
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=4242), \
             mock.patch.object(term_vt.subprocess, "run", side_effect=FileNotFoundError("no ps")):
            self.assertFalse(term_vt._foreground_is_claude(7))

    def test_false_when_ps_exits_nonzero(self):
        """The pgid raced out from under us between tcgetpgrp and ps -p -- no such process."""
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=4242), \
             mock.patch.object(term_vt.subprocess, "run", return_value=_FakePs(1, "")):
            self.assertFalse(term_vt._foreground_is_claude(7))


class TestForegroundIsClaudeCache(unittest.TestCase):
    """The pgid -> comm cache inside `_foreground_is_claude()`, added to cut the sustained
    `ps`-fork rate the client's 2s-per-open-terminal poll of GET /api/term/attached otherwise
    causes. `tcgetpgrp` still runs on every single call -- only the `ps` fork that resolves a
    pgid to a command name is ever skipped. Each test uses pgids not used elsewhere in this file,
    and setUp/tearDown clear the cache anyway so nothing here can depend on run order."""

    def setUp(self):
        term_vt._FG_CACHE.clear()

    def tearDown(self):
        term_vt._FG_CACHE.clear()

    def test_second_call_same_pgid_is_a_cache_hit_no_second_fork(self):
        ps = mock.Mock(return_value=_FakePs(0, "claude\n"))
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=5001), \
             mock.patch.object(term_vt.subprocess, "run", ps):
            self.assertTrue(term_vt._foreground_is_claude(7))
            self.assertTrue(term_vt._foreground_is_claude(7))
            self.assertTrue(term_vt._foreground_is_claude(7))
        self.assertEqual(ps.call_count, 1, "a repeat poll of the same pgid must not fork ps again")

    def test_changed_pgid_is_a_cache_miss_forks_again(self):
        """A different pgid is a different cache key entirely -- no reuse of the old entry."""
        ps = mock.Mock(side_effect=[_FakePs(0, "claude\n"), _FakePs(0, "vim\n")])
        pgids = iter([5002, 5003])
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=lambda fd: next(pgids)), \
             mock.patch.object(term_vt.subprocess, "run", ps):
            self.assertTrue(term_vt._foreground_is_claude(7))
            self.assertFalse(term_vt._foreground_is_claude(7))
        self.assertEqual(ps.call_count, 2)

    def test_ttl_expiring_forces_a_fresh_fork(self):
        ps = mock.Mock(return_value=_FakePs(0, "claude\n"))
        clock = [1000.0]
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=5004), \
             mock.patch.object(term_vt.subprocess, "run", ps), \
             mock.patch.object(term_vt.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertTrue(term_vt._foreground_is_claude(7))
            clock[0] += term_vt.FG_CACHE_TTL - 0.01     # still inside the TTL window
            self.assertTrue(term_vt._foreground_is_claude(7))
            self.assertEqual(ps.call_count, 1, "still within TTL -- must be a cache hit")
            clock[0] += 1.0                              # now past the TTL
            self.assertTrue(term_vt._foreground_is_claude(7))
        self.assertEqual(ps.call_count, 2, "expired entry must trigger a fresh ps fork")

    def test_fail_closed_paths_still_hold_with_cache_in_place(self):
        """Every existing failure path from TestForegroundIsClaude, re-run with the cache live,
        using pgids not touched by any other test. None of these may be cached as a hit -- a
        failure must never calcify into a stale True on a later call."""
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=OSError("bad fd")):
            self.assertFalse(term_vt._foreground_is_claude(7))

        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=5005), \
             mock.patch.object(term_vt.subprocess, "run", side_effect=FileNotFoundError("no ps")):
            self.assertFalse(term_vt._foreground_is_claude(7))
        self.assertNotIn(5005, term_vt._FG_CACHE)

        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=5006), \
             mock.patch.object(term_vt.subprocess, "run", return_value=_FakePs(1, "")):
            self.assertFalse(term_vt._foreground_is_claude(7))
        self.assertNotIn(5006, term_vt._FG_CACHE)

        # A pgid that just failed must still resolve correctly (not short-circuited to False by
        # a phantom cache entry) once ps actually succeeds for it.
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=5005), \
             mock.patch.object(term_vt.subprocess, "run", return_value=_FakePs(0, "claude\n")):
            self.assertTrue(term_vt._foreground_is_claude(7))

    def test_claude_exiting_flips_the_answer_on_the_very_next_call(self):
        """The most important case: the user quits Claude, the pty's foreground pgid changes to
        the shell's, and the answer must flip to False on the VERY NEXT poll -- driven by
        tcgetpgrp (which runs unconditionally on every call), not delayed by the cache TTL."""
        ps = mock.Mock(side_effect=[_FakePs(0, "claude\n"), _FakePs(0, "zsh\n"), _FakePs(1, "")])
        pgids = iter([6001, 6002])
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=lambda fd: next(pgids)), \
             mock.patch.object(term_vt.subprocess, "run", ps):
            self.assertTrue(term_vt._foreground_is_claude(7))   # claude in the foreground
            self.assertFalse(term_vt._foreground_is_claude(7))  # quit -> shell resumes, same poll
        self.assertEqual(ps.call_count, 3, "the new shell pgid requires ps and pgrep")

    def test_cache_cannot_grow_unbounded(self):
        def probe(argv, **kwargs):
            return _FakePs(1, "") if argv[0] == "pgrep" else _FakePs(0, "bash\n")
        with mock.patch.object(term_vt.subprocess, "run", side_effect=probe):
            for pgid in range(7000, 7000 + term_vt.FG_CACHE_MAX + 50):
                with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=pgid):
                    term_vt._foreground_is_claude(7)
        self.assertEqual(len(term_vt._FG_CACHE), term_vt.FG_CACHE_MAX)


class TestSpawnAndScreen(unittest.TestCase):
    """Real pty.fork() + a real Screen -- the feasibility spike for Tier 3's plumbing."""

    def setUp(self):
        self._ptys = []
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"        # test_..._keys_route goes through guard()

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in self._ptys:
            pt.kill()
            _drain(pt, 5)

    def _spawn(self, argv, cwd=None, cols=80, rows=24):
        pt = term_vt.spawn(cwd or os.getcwd(), argv, cols, rows)
        self._ptys.append(pt)
        return pt

    def test_spawn_feed_keys_snapshot_shows_the_echo(self):
        """THE load-bearing one: a real shell, real keystrokes written through the `keys` route,
        and the resulting output showing up in Screen.snapshot() -- proving the pty -> reader
        thread -> Screen.feed() -> snapshot() pipeline actually works end to end."""
        shell = os.environ.get("SHELL", "/bin/bash")
        pt = self._spawn([shell, "-l"])
        term_vt.PTYS[pt.id] = pt
        h = _FakeHandler()
        payload = base64.b64encode(b"echo hi-from-tier3\n").decode()
        term_vt.keys(h, None, {"session": "", "tty": pt.id, "data": payload})
        self.assertEqual(h.calls[-1], ({"ok": True}, 200))

        def seen():
            with pt.lock:
                snap = pt.screen.snapshot(-1)
            return any("hi-from-tier3" in r[1] for r in snap["rows"])

        self.assertTrue(_wait_for(seen, 10), "echo never showed up in the Screen snapshot")
        del term_vt.PTYS[pt.id]

    def test_resize_applies_tiocswinsz_and_the_screen(self):
        pt = self._spawn(["cat"])
        self.assertEqual((pt.screen.cols, pt.screen.rows), (80, 24))
        term_vt._set_winsize(pt.fd, 40, 120)
        with pt.lock:
            pt.screen.resize(120, 40)
        self.assertEqual((pt.screen.cols, pt.screen.rows), (120, 40))
        import fcntl
        import struct as _struct
        import termios
        packed = fcntl.ioctl(pt.fd, termios.TIOCGWINSZ, _struct.pack("HHHH", 0, 0, 0, 0))
        got_rows, got_cols = _struct.unpack("HHHH", packed)[:2]
        self.assertEqual((got_rows, got_cols), (40, 120))

    def test_no_zombie_left_behind(self):
        pt = self._spawn(["echo", "bye"])
        _drain(pt)
        self.assertIsNotNone(pt.rc)            # the reader thread reaped it
        with self.assertRaises(ChildProcessError):
            os.waitpid(pt.pid, 0)              # a second waitpid finds nothing

    def test_kill_stops_a_running_child(self):
        pt = self._spawn(["sleep", "30"])
        time.sleep(0.3)
        pt.kill()
        _drain(pt)
        self.assertTrue(pt.done)
        self.assertEqual(pt.rc, -9)            # SIGKILL, reported as a negative signal number


class TestProcessGroupKill(unittest.TestCase):
    def test_kill_reaches_a_grandchild_that_ignores_sighup(self):
        """Signalling one pid was clean only by ACCIDENT -- see Pty.kill's docstring. A grandchild
        that ignores SIGHUP (an ordinary TUI worker/watcher) survives a bare `kill` and keeps
        running after the PTY is marked dead; killpg reaches the whole process group."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            pidfile = os.path.join(td, "grandchild.pid")
            script = os.path.join(td, "escaper.py")
            with open(script, "w") as f:
                f.write(
                    "import os, signal, sys, time\n"
                    "if os.fork() == 0:\n"
                    "    signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
                    "    open(%r, 'w').write(str(os.getpid()))\n"
                    "    time.sleep(60)\n"
                    "    os._exit(0)\n"
                    "time.sleep(60)\n" % pidfile)
            pt = term_vt.spawn(td, ["python3", script], 80, 24)
            try:
                self.assertTrue(_wait_for(lambda: os.path.exists(pidfile) and os.path.getsize(pidfile), 10),
                                 "grandchild never started")   # non-empty: open() creates it before write()
                with open(pidfile) as f:
                    gpid = int(f.read())
                try:
                    pt.kill()
                    _drain(pt, 10)

                    def gone():
                        try:
                            os.kill(gpid, 0)
                            return False
                        except ProcessLookupError:
                            return True

                    self.assertTrue(_wait_for(gone, 5), "grandchild %d survived the kill" % gpid)
                finally:
                    try:
                        os.kill(gpid, 9)
                    except OSError:
                        pass
            finally:
                pt.kill()
                _drain(pt, 5)


class TestKillRunsExitTraps(unittest.TestCase):
    """Regression: Pty.kill() SIGKILLed a login shell mid-rc, so `pyenv rehash` never ran its
    `trap release_lock EXIT` and ~/.pyenv/shims/.pyenv-shim leaked. Every later login shell then
    waited 2x60s on that lock, past FOLDER_STARTUP_WAIT, and every Resume ended "shell never
    reached its prompt -- claude was not started". A killed pane must let EXIT traps run."""

    # The pyenv-rehash shape: take a lock, register an EXIT trap that releases it, do work.
    JOB = "trap 'rm -f {lock}' EXIT; : > {lock}; sleep 30"

    def _assert_lock_released(self, argv, folder, typed=False, fg_job=False):
        with tempfile.TemporaryDirectory() as td:
            lock = os.path.join(td, "LOCK")
            job = "bash -c %s" % shlex.quote(self.JOB.format(lock=lock))
            pt = term_vt.spawn(td, argv(td, job), 80, 24)
            pt.folder = folder
            try:
                if typed:
                    time.sleep(0.3)
                    os.write(pt.fd, (job + "\n").encode())
                self.assertTrue(_wait_for(lambda: os.path.exists(lock), 10), "job never took the lock")
                if fg_job:   # the zsh-rc shape: the job owns the tty's foreground group
                    self.assertTrue(_wait_for(lambda: os.tcgetpgrp(pt.fd) != pt.pid, 5),
                                    "the job never became the foreground group")
            finally:
                t0 = time.time()
                pt.kill()
                took = time.time() - t0
                _drain(pt, 5)
            self.assertTrue(_wait_for(lambda: not os.path.exists(lock), 3),
                            "kill() skipped the job's EXIT trap: its lock leaked")
            self.assertLess(took, 3 * term_vt.KILL_GRACE + 1.0)

    def test_folder_shell_killed_with_a_foreground_job_releases_its_lock(self):
        """THE production shape: zsh runs `pyenv rehash` from .zshrc as a foreground job in its
        own process group -- kill()'s fg-group branch, hung up before the shell."""
        self._assert_lock_released(lambda td, job: ["/bin/bash", "--noprofile", "--norc", "-i"],
                                   folder=True, typed=True, fg_job=True)

    def test_plain_pty_killed_mid_job_releases_its_lock(self):
        """The test suite's shape: `$SHELL -l` spawned straight, not as a folder pty. Before the
        fix its job got only the kernel's group-wide hangup, which bash 3.2 loses ~1 in 40 --
        a leak per many `make check` runs, not per run, so this is coverage, not the red test."""
        self._assert_lock_released(lambda td, job: ["/bin/bash", "--noprofile", "--norc", "-i"],
                                   folder=False, typed=True, fg_job=True)

    @unittest.skipUnless(os.path.exists("/bin/zsh"), "needs zsh")
    def test_zsh_killed_during_each_back_to_back_rc_job_leaks_no_lock(self):
        """The production shape: zsh (the macOS default) whose .zshrc runs pyenv-rehash-shaped
        jobs back to back (`pyenv init --path` then `pyenv init -` each rehash), killed while EACH
        one holds the lock. Deterministic: every job marks `ready.N` once its trap is installed and
        the kill lands exactly then. The shell must be frozen (job N+1 never starts) and the job
        must release its lock -- base SIGKILLed the foreground group and leaked every time."""
        job = ("bash -c 'set -o noclobber; until : > \"$L\" 2>/dev/null; do sleep 0.05; done; "
               "set +o noclobber; trap \"rm -f \\\"$L\\\"\" EXIT; : > \"$L.ready.{n}\"; /bin/sleep 0.3'\n")
        for k in (1, 2, 3):
            with tempfile.TemporaryDirectory() as td:
                lock = os.path.join(td, "LOCK")
                with open(os.path.join(td, ".zshrc"), "w") as f:
                    f.write("".join(job.format(n=n) for n in (1, 2, 3)))
                pt = term_vt.spawn(td, ["/usr/bin/env", "ZDOTDIR=" + td, "L=" + lock,
                                        "/bin/zsh", "-d", "-l"], 80, 24)
                pt.folder, pt.startup_done = True, False      # a freshly spawned folder shell
                try:
                    self.assertTrue(_wait_for(lambda: os.path.exists(lock + ".ready.%d" % k), 15),
                                    "rc job %d never installed its trap" % k)
                finally:
                    pt.kill()
                    _drain(pt, 5)
                self.assertTrue(_wait_for(lambda: not os.path.exists(lock), 3),
                                "kill() during rc job %d leaked its lock" % k)
                time.sleep(0.5)
                self.assertFalse(os.path.exists(lock + ".ready.%d" % (k + 1)),
                                 "the shell started rc job %d after kill() -- it was not frozen" % (k + 1))

    def test_kill_never_leaves_the_shell_stopped_when_the_wait_fails(self):
        """kill() SIGSTOPs the shell before it waits; a wait that raises (kqueue() -> EMFILE) must
        still end in the SIGKILL, never a forever-stopped shell nobody can reap."""
        import errno
        with tempfile.TemporaryDirectory() as td:
            pt = term_vt.spawn(td, ["/bin/bash", "--noprofile", "--norc", "-i"], 80, 24)
            pt.folder = True
            time.sleep(0.3)
            os.write(pt.fd, b"sleep 30\n")
            self.assertTrue(_wait_for(lambda: os.tcgetpgrp(pt.fd) != pt.pid, 5))
            with mock.patch.object(term_vt.select, "kqueue", side_effect=OSError(errno.EMFILE, "x"),
                                   create=True):
                pt.kill()                                  # must not raise
            _drain(pt, 5)
            self.assertTrue(pt.done, "the shell was left stopped")
            self.assertTrue(_wait_for(lambda: not term_vt._group_alive(pt.pid), 5))

    def test_sighup_ignoring_job_still_dies_within_the_grace(self):
        """The SIGKILL fallback still lands: a TUI ignoring SIGHUP costs at most KILL_GRACE."""
        with tempfile.TemporaryDirectory() as td:
            pt = term_vt.spawn(td, ["/bin/bash", "--noprofile", "--norc", "-c",
                                    "trap '' HUP; echo up; sleep 30"], 80, 24)
            pid = pt.pid
            self.assertTrue(_wait_for(lambda: term_vt._group_alive(pid), 5))
            t0 = time.time()
            pt.kill()
            self.assertLess(time.time() - t0, 2 * term_vt.KILL_GRACE + 1.0)
            _drain(pt, 5)
            self.assertTrue(_wait_for(lambda: not term_vt._group_alive(pid), 5),
                            "a SIGHUP-ignoring group survived kill()")


class TestHermeticTestShells(unittest.TestCase):
    def test_login_shells_spawned_by_tests_never_read_the_users_dotfiles(self):
        """tests/__init__.py: every `$SHELL -l` a test spawns gets an empty ZDOTDIR, never ~."""
        z = os.environ.get("ZDOTDIR", "")
        self.assertTrue(z and os.path.isdir(z), "ZDOTDIR must point at a temp dir")
        # no rc files -- a test zsh may still leave a .zsh_history there (macOS /etc/zshrc)
        self.assertFalse([f for f in (".zshenv", ".zprofile", ".zshrc", ".zlogin")
                          if os.path.exists(os.path.join(z, f))])
        self.assertNotEqual(os.path.realpath(z), os.path.realpath(os.path.expanduser("~")))


class TestNeverKillsOwnProcessGroup(unittest.TestCase):
    """pty.fork() returns to the parent before the child's setsid, so getpgid(child) can be the
    PARENT's group; killpg of it SIGKILLs this process. Nothing here may ever signal our group."""

    def test_pty_kill_never_signals_own_group_when_getpgid_races(self):
        own = os.getpgrp()
        pt = term_vt.Pty(tid="ownpg", pid=424242, fd=-1)
        with mock.patch.object(term_vt.os, "getpgid", lambda p: own), \
             mock.patch.object(term_vt.os, "killpg") as killpg, \
             mock.patch.object(term_vt.os, "kill") as kill:
            pt.kill()
        self.assertNotIn(mock.call(own, signal.SIGKILL), killpg.call_args_list)
        for c in killpg.call_args_list + kill.call_args_list:   # no signal at all, SIGHUP included
            self.assertNotEqual(c[0][0], own)
        kill.assert_any_call(424242, signal.SIGKILL)

    def test_folder_pty_kill_never_signals_own_group_via_fg(self):
        own = os.getpgrp()
        pt = term_vt.Pty(tid="ownpg2", pid=424242, fd=99)
        pt.folder = True
        with mock.patch.object(term_vt.os, "getpgid", lambda p: own), \
             mock.patch.object(term_vt.os, "tcgetpgrp", lambda fd: own), \
             mock.patch.object(term_vt.os, "killpg") as killpg, \
             mock.patch.object(term_vt.os, "kill") as kill:
            pt.kill()
        self.assertNotIn(mock.call(own, signal.SIGKILL), killpg.call_args_list)
        for c in killpg.call_args_list + kill.call_args_list:
            self.assertNotEqual(c[0][0], own)


class TestRoutes(unittest.TestCase):
    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        self._session_cwd0 = term_gate.session_cwd

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        # kill only -- no _drain(): most PTYS here are fake placeholders (pid=0, never spawned,
        # so `done` never flips) and draining each would burn its whole timeout for nothing. A
        # real spawned pty's reader thread is a daemon and reaps itself off-thread; kill() alone
        # is enough to stop it running, and this loop does not need to wait for that to finish.
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_gate.session_cwd = self._session_cwd0

    def test_routes_are_registered(self):
        from bob import server
        self.assertIs(server.EXTRA_POST["/api/term/pty"], term_vt.open_pty)
        self.assertIs(server.EXTRA_POST["/api/term/keys"], term_vt.keys)
        self.assertIs(server.EXTRA_POST["/api/term/resize"], term_vt.resize_pty)
        self.assertIs(server.EXTRA_POST["/api/term/close"], term_vt.close_pty)
        self.assertIs(server.EXTRA_GET["/api/term/screen"], term_vt.screen_stream)
        self.assertIs(server.EXTRA_GET["/api/term/attached"], term_vt.attached)

    def test_pty_403s_when_terminal_disabled(self):
        config.TERMINAL = False
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x", "cols": 80, "rows": 24})
        self.assertEqual(h.calls[-1][1], 403)
        self.assertFalse(term_gate.allowed())

    def test_pty_400s_a_non_dict_body(self):
        h = _FakeHandler()
        term_vt.open_pty(h, None, "not a dict")
        self.assertEqual(h.calls[-1][1], 400)

    def test_pty_400s_missing_session(self):
        h = _FakeHandler()
        term_vt.open_pty(h, None, {})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("session", obj["error"])

    def test_pty_400s_bad_mode(self):
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x", "mode": "sudo"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("mode", obj["error"])

    def test_pty_400s_resume_for_a_non_claude_session(self):
        from bob.registry import PROVIDERS
        prefixed = [p for p in PROVIDERS if p.prefix]
        if not prefixed:
            self.skipTest("no prefixed provider registered")
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": prefixed[0].prefix + "x", "mode": "resume"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("Claude-only", obj["error"])

    def test_pty_404s_when_session_has_no_cwd(self):
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "no-such-session-id"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 404)

    def test_one_over_the_cap_gets_429(self):
        for i in range(config.MAX_TERMS):
            term_vt.PTYS["fake%d" % i] = term_vt.Pty(tid="fake%d" % i)  # pid 0, done False
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 429)
        self.assertIn("too many", obj["error"])

    def test_cap_is_read_late_bound_from_config(self):
        """The cap is `config.MAX_TERMS`, not a copy frozen into term_vt at import time --
        so a caller (or a test) that sets it sees it take effect on the very next open."""
        self.assertFalse(hasattr(term_vt, "MAX_PTYS"), "the old hardcoded cap must be gone")
        old = config.MAX_TERMS
        try:
            config.MAX_TERMS = 1
            term_vt.PTYS["only"] = term_vt.Pty(tid="only")
            term_gate.session_cwd = lambda sid: "/tmp"
            h = _FakeHandler()
            term_vt.open_pty(h, None, {"session": "x"})
            obj, code = h.calls[-1]
            self.assertEqual(code, 429)
            self.assertIn("max 1", obj["error"])
        finally:
            config.MAX_TERMS = old

    def test_429_lists_the_terminals_holding_the_slots(self):
        """The dead end this closes: the body must name WHICH ttys hold the cap, so the client
        can offer a reclaim instead of an unactionable string."""
        old = config.MAX_TERMS
        try:
            config.MAX_TERMS = 2
            for i, cwd in enumerate(("/tmp/a", "/tmp/b")):
                pt = term_vt.Pty(tid="held%d" % i, cwd=cwd, cmd="claude --resume s%d" % i)
                pt.started = 1000.0 + i          # deterministic order
                term_vt.PTYS[pt.id] = pt
            term_gate.session_cwd = lambda sid: "/tmp"
            h = _FakeHandler()
            term_vt.open_pty(h, None, {"session": "x"})
            obj, code = h.calls[-1]
            self.assertEqual(code, 429)
            self.assertEqual([t["tty"] for t in obj["terminals"]], ["held0", "held1"])
            self.assertEqual(obj["terminals"][0]["cwd"], "/tmp/a")
            self.assertEqual(obj["terminals"][1]["cmd"], "claude --resume s1")
            self.assertEqual(obj["terminals"][0]["started"], 1000.0)
        finally:
            config.MAX_TERMS = old

    def test_max_terms_env_parsing_and_clamp(self):
        """BOB_MAX_TERMS is user input reaching a resource cap, so every branch of the
        parse gets pinned: default, clamp at both ends, and the garbage-falls-back path.
        A negative or zero value must clamp to 1, not disable terminals outright.
        Execs config.py's SOURCE into a throwaway namespace per case (it imports nothing but
        `os`). Not importlib.reload() -- that would re-read every other env-driven setting in the
        shared module and stomp what concurrent test classes have patched there. Not
        spec_from_file_location either: that goes through SourceFileLoader, which happily runs a
        stale __pycache__/config.*.pyc whenever its (mtime-to-the-second, size) header still
        matches, so an edit-and-rerun inside the same wall-clock second would assert against the
        PREVIOUS source and lie. Reading the file is the one way to be sure it is the file.
        """
        with open(config.__file__, encoding="utf-8") as fh:
            src = compile(fh.read(), config.__file__, "exec")

        def fresh(raw):
            env = {k: v for k, v in os.environ.items() if k != "BOB_MAX_TERMS"}
            if raw is not None:
                env["BOB_MAX_TERMS"] = raw
            ns = {"__file__": config.__file__}      # config.py resolves paths relative to itself
            with mock.patch.dict(os.environ, env, clear=True):
                exec(src, ns)
            return ns["MAX_TERMS"]

        for raw, want in [(None, 12), ("", 12), ("8", 8), ("0", 1), ("-5", 1),
                          ("64", 64), ("65", 64), ("100000", 64), ("abc", 12), ("3.7", 12)]:
            with self.subTest(raw=raw):
                self.assertEqual(fresh(raw), want)

    def test_live_list_omits_finished_ptys(self):
        live = term_vt.Pty(tid="live")
        gone = term_vt.Pty(tid="gone")
        gone.done, gone.ended = True, time.time()
        term_vt.PTYS["live"], term_vt.PTYS["gone"] = live, gone
        self.assertEqual([t["tty"] for t in term_vt._live_list()], ["live"])

    def test_close_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.close_pty(h, None, {"session": "", "tty": "nope"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 404)

    def test_close_rejects_a_non_object_body(self):
        h = _FakeHandler()
        term_vt.close_pty(h, None, "a string")
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)

    def test_close_is_a_no_op_success_on_an_already_finished_pty(self):
        pt = term_vt.Pty(tid="fin")
        pt.done, pt.ended = True, time.time()   # what finish() leaves behind; ended=0.0 would be
        term_vt.PTYS["fin"] = pt                # reaped by _reap() before the lookup, and is a 404
        h = _FakeHandler()
        term_vt.close_pty(h, None, {"session": "", "tty": "fin"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual((obj["ok"], obj["closed"]), (True, False))

    def test_close_kills_a_live_pty_and_frees_the_slot(self):
        """End to end on a REAL child: open a pty, close it, and assert the slot comes back --
        i.e. the reader thread saw EOF and ran finish(), not just that kill() returned."""
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x", "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        tid = obj["tty"]
        self.assertEqual(term_vt._live_count(), 1)
        h2 = _FakeHandler()
        term_vt.close_pty(h2, None, {"session": "x", "tty": tid})   # the session open_pty was called for
        # Not exact-equality: the folder-terminal close response also carries `killed`
        # (pids) and `confirmed` (see close_pty's docstring / reports/FOLDER-TERMINAL.md's
        # C5) -- assert the two keys this test actually cares about.
        obj2, code2 = h2.calls[-1]
        self.assertEqual(code2, 200, obj2)
        self.assertEqual((obj2.get("ok"), obj2.get("closed")), (True, True))
        for _ in range(200):                      # reader thread flips `done` on EOF
            if term_vt.PTYS[tid].done:
                break
            time.sleep(0.02)
        self.assertTrue(term_vt.PTYS[tid].done, "close must free the slot, not just signal")
        self.assertEqual(term_vt._live_count(), 0)

    def test_close_is_behind_the_same_gate_as_every_other_term_route(self):
        """A refused gate must short-circuit BEFORE the tty is looked up or killed."""
        pt = term_vt.Pty(tid="guarded")
        term_vt.PTYS["guarded"] = pt
        old_guard = term_gate.guard
        try:
            term_gate.guard = lambda handler: False
            h = _FakeHandler()
            term_vt.close_pty(h, None, {"session": "", "tty": "guarded"})
            self.assertEqual(h.calls, [])
            self.assertFalse(pt.done)
        finally:
            term_gate.guard = old_guard

    def test_list_is_registered_in_extra_get(self):
        from bob import server
        self.assertIs(server.EXTRA_GET["/api/term/list"], term_vt.term_list)

    def test_list_returns_live_terminals_with_full_key_set(self):
        """Assert the FULL key set so a dropped field fails loudly, not silently. The
        folder-terminal feature (reports/FOLDER-TERMINAL.md) added `folder`/`overflow`/`fg`
        to every row (see `_live_list`'s docstring) -- this plain, non-folder `Pty` reports
        them at their defaults."""
        pt = term_vt.Pty(tid="p1", cwd="/tmp/proj", cmd="claude --resume s1")
        pt.session, pt.mode = "s1", "resume"
        term_vt.PTYS["p1"] = pt
        h = _FakeHandler()
        # Force an identity refresh even when a preceding test hit the shared poll throttle.
        with mock.patch.object(term_vt, "_IDENTITY_LAST", 0):
            term_vt.term_list(h, _Q(""))
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(len(obj["terminals"]), 1)
        row = obj["terminals"][0]
        self.assertEqual(set(row.keys()),
                         {"tty", "cmd", "cwd", "shell_cwd", "started", "session", "mode", "suffix", "forked",
                          "folder", "overflow", "fg", "title", "idle_s", "idle_note", "viewers", "last_hold", "live_session", "identity"})
        self.assertEqual(row["live_session"], "")
        self.assertEqual(row["identity"], "unverified")
        self.assertEqual(row["last_hold"], "")
        self.assertEqual(row["viewers"], 0)
        self.assertIsInstance(row["idle_s"], int)
        self.assertEqual(row["title"], "proj - Anthropic models - Claude Code")
        self.assertEqual(row["tty"], "p1")
        self.assertEqual(row["cwd"], "/tmp/proj")
        self.assertEqual(row["cmd"], "claude --resume s1")
        self.assertEqual(row["session"], "s1")
        self.assertEqual(row["mode"], "resume")
        self.assertEqual(row["suffix"], "-resume")
        self.assertEqual(row["folder"], False)
        self.assertEqual(row["overflow"], False)
        self.assertIsNone(row["fg"])

    def test_list_max_is_read_late_bound_from_config(self):
        """`max` must be `config.MAX_TERMS` re-read on every call, not a value frozen at import
        time -- mirrors `test_cap_is_read_late_bound_from_config`'s discipline for the 429 path."""
        old = config.MAX_TERMS
        try:
            config.MAX_TERMS = 3
            h = _FakeHandler()
            term_vt.term_list(h, _Q(""))
            self.assertEqual(h.calls[-1][0]["max"], 3)
            config.MAX_TERMS = 7
            h2 = _FakeHandler()
            term_vt.term_list(h2, _Q(""))
            self.assertEqual(h2.calls[-1][0]["max"], 7)
        finally:
            config.MAX_TERMS = old

    def test_list_excludes_finished_ptys_and_orders_oldest_first(self):
        newer = term_vt.Pty(tid="newer")
        newer.started = 2000.0
        older = term_vt.Pty(tid="older")
        older.started = 1000.0
        gone = term_vt.Pty(tid="gone")
        gone.done, gone.ended = True, time.time()
        for pt in (newer, older, gone):
            term_vt.PTYS[pt.id] = pt
        h = _FakeHandler()
        term_vt.term_list(h, _Q(""))
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual([t["tty"] for t in obj["terminals"]], ["older", "newer"])

    def test_list_empty_case(self):
        h = _FakeHandler()
        term_vt.term_list(h, _Q(""))
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(obj, {"terminals": [], "max": config.MAX_TERMS})

    def test_list_is_behind_the_same_gate_as_every_other_term_route(self):
        """A refused gate must short-circuit BEFORE any terminal is enumerated."""
        pt = term_vt.Pty(tid="guarded")
        term_vt.PTYS["guarded"] = pt
        old_guard = term_gate.guard
        try:
            term_gate.guard = lambda handler: False
            h = _FakeHandler()
            term_vt.term_list(h, _Q(""))
            self.assertEqual(h.calls, [])
        finally:
            term_gate.guard = old_guard

    def test_list_session_and_mode_present_and_correct(self):
        """A pty opened with a session/mode reports both; a plain `cwd` shell (never given
        either) reports empty strings, not a missing key -- the client must never see
        `undefined`.

        The two opens below must land on DIFFERENT cwds: post folder-terminal, a second
        `mode="cwd"` open of the SAME directory attaches to the first pty instead of
        spawning a sibling (see `_folder_pty`/open_pty's "Folder terminal" docstring
        section) -- opening "/tmp" twice here would just report the FIRST open's
        session/mode back, which is `test_second_cwd_open_reuses_folder_shell` in
        tests/test_folder_terminal.py's own territory, not what this test is pinning."""
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "sess-42", "cols": 40, "rows": 10, "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        tid = obj["tty"]

        h2 = _FakeHandler()
        term_vt.term_list(h2, _Q(""))
        rows = {r["tty"]: r for r in h2.calls[-1][0]["terminals"]}
        self.assertEqual(rows[tid]["session"], "sess-42")
        self.assertEqual(rows[tid]["mode"], "cwd")

        # A plain, session-less shell (the sidebar picker's "cwd" form) gets empty strings --
        # a DIFFERENT cwd so this is a genuinely new folder pty, not a reuse of the one above.
        with tempfile.TemporaryDirectory() as other_dir:
            h3 = _FakeHandler()
            term_vt.open_pty(h3, None, {"cwd": other_dir, "cols": 40, "rows": 10, "mode": "cwd"})
            obj3, code3 = h3.calls[-1]
            self.assertEqual(code3, 200)
            tid3 = obj3["tty"]
            self.assertNotEqual(tid3, tid, "the two cwds must not share a folder pty")

            h4 = _FakeHandler()
            term_vt.term_list(h4, _Q(""))
            rows2 = {r["tty"]: r for r in h4.calls[-1][0]["terminals"]}
            self.assertEqual(rows2[tid3]["session"], "")
            self.assertEqual(rows2[tid3]["mode"], "cwd")

    def test_open_pty_spawns_a_real_shell_and_registers_it(self):
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x", "cols": 40, "rows": 10, "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertIn(obj["tty"], term_vt.PTYS)
        pt = term_vt.PTYS[obj["tty"]]
        self.assertEqual((pt.screen.cols, pt.screen.rows), (40, 10))

    def test_pty_new_mode_spawns_claude_with_no_args(self):
        """mode="new" on a Claude session id no longer execs `claude` in a dedicated pty of
        its own -- it is TYPED into the one shared folder shell for the cwd (see
        open_pty's "Folder terminal" docstring section and _inject_argv). So this now pins
        the injected text instead of spawn()'s argv, and additionally proves spawn() is
        called exactly once here (for the shell itself, since PTYS is empty for "/tmp" at
        the start of this test) -- not a second time with `["claude"]` as its own argv.
        `_wait_for_quiescence`/`_inject_write` are stubbed so the folder path succeeds,
        the same technique tests/test_folder_terminal.py uses against this server."""
        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()

        # Patch spawn() to capture the argv without actually spawning
        spawn_argv = []
        original_spawn = term_vt.spawn
        def capture_spawn(cwd, argv, cols, rows):
            spawn_argv.append(argv)
            # The writer is mocked; its pane still needs a published fd to be writable.
            return term_vt.Pty(tid="test-pty-new", fd=999999)

        term_vt.spawn = capture_spawn
        injected = []

        def _capture(pt, data):
            injected.append(data)
            return True

        try:
            with mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=0), \
                 mock.patch.object(term_vt, "_inject_write", side_effect=_capture):
                term_vt.open_pty(h, None, {"session": "claude-sid", "mode": "new", "cols": 80, "rows": 24})
                _join_deferred_starts()    # the fresh shell's start is deferred (settle, then type)
            obj, code = h.calls[-1]
            self.assertEqual(code, 200)
            shell_argv = [os.environ.get("SHELL", "/bin/bash"), "-l"]
            self.assertEqual(spawn_argv, [shell_argv],
                              "mode=new against a fresh folder must spawn only the shell")
            joined = b"".join(injected)
            self.assertIn(b"claude", joined, "the shell must have `claude` typed into it")
        finally:
            term_vt.spawn = original_spawn

    def test_pty_new_mode_accepted_for_non_claude_session(self):
        """mode="new" is accepted for a non-Claude session id (e.g., auggie:xxx).

        Unlike "resume" which requires Claude, "new" merely borrows the session's cwd
        to start a fresh conversation, so it is valid for any session type.
        """
        from bob.registry import PROVIDERS
        prefixed = [p for p in PROVIDERS if p.prefix]
        if not prefixed:
            self.skipTest("no prefixed provider registered")

        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()

        # Patch spawn() to avoid actual process spawning
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="test-pty-auggie")
        try:
            # Use a non-Claude session id (prefixed)
            non_claude_sid = prefixed[0].prefix + "x"
            term_vt.open_pty(h, None, {"session": non_claude_sid, "mode": "new"})
            obj, code = h.calls[-1]
            self.assertEqual(code, 200, "mode=new should be accepted for non-Claude sessions")
        finally:
            term_vt.spawn = original_spawn

    def test_pty_resume_still_rejected_for_non_claude_session_after_new_mode_added(self):
        """Verify that mode="resume" still rejects non-Claude sessions (proving we narrowed nothing).

        This is a regression test to ensure that adding mode="new" didn't accidentally
        weaken the guard on mode="resume".
        """
        from bob.registry import PROVIDERS
        prefixed = [p for p in PROVIDERS if p.prefix]
        if not prefixed:
            self.skipTest("no prefixed provider registered")

        term_gate.session_cwd = lambda sid: "/tmp"
        h = _FakeHandler()
        non_claude_sid = prefixed[0].prefix + "x"
        term_vt.open_pty(h, None, {"session": non_claude_sid, "mode": "resume"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("Claude-only", obj["error"])

    # -- the session-less {cwd, mode} form (no `session` in the body) --------------------

    def _capture_spawn(self, tid="test-pty-cwd", fd=-1):
        """Patch term_vt.spawn to record (cwd, argv) instead of actually forking, returning a
        fake Pty so the route completes -- same technique test_pty_new_mode_spawns_claude_with_
        no_args already uses. Restored via addCleanup."""
        calls = []
        original = term_vt.spawn
        def fake(cwd, argv, cols, rows):
            calls.append((cwd, argv))
            return term_vt.Pty(tid=tid, fd=fd)
        term_vt.spawn = fake
        self.addCleanup(lambda: setattr(term_vt, "spawn", original))
        return calls

    def test_pty_cwd_form_spawns_without_a_session(self):
        """{cwd, mode} with no `session` at all -- the sidebar's session-less picker."""
        with tempfile.TemporaryDirectory() as d:
            calls = self._capture_spawn()
            h = _FakeHandler()
            term_vt.open_pty(h, None, {"cwd": d, "cols": 40, "rows": 10, "mode": "cwd"})
            obj, code = h.calls[-1]
            self.assertEqual(code, 200)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], d)

    def test_pty_cwd_form_mode_new_spawns_claude_with_no_args(self):
        """See test_pty_new_mode_spawns_claude_with_no_args above: mode="new" now types
        `claude` into the shared folder shell rather than spawning it directly, so
        spawn() is called only once here, for the shell itself."""
        with tempfile.TemporaryDirectory() as d:
            calls = self._capture_spawn(fd=999999)  # _inject_write is mocked
            h = _FakeHandler()
            injected = []

            def _capture(pt, data):
                injected.append(data)
                return True

            with mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=0), \
                 mock.patch.object(term_vt, "_inject_write", side_effect=_capture):
                term_vt.open_pty(h, None, {"cwd": d, "mode": "new"})
                _join_deferred_starts()    # the fresh shell's start is deferred (settle, then type)
            obj, code = h.calls[-1]
            self.assertEqual(code, 200)
            shell_argv = [os.environ.get("SHELL", "/bin/bash"), "-l"]
            self.assertEqual(calls, [(d, shell_argv)],
                              "mode=new against a fresh folder must spawn only the shell")
            joined = b"".join(injected)
            self.assertIn(b"claude", joined, "the shell must have `claude` typed into it")

    def test_pty_cwd_form_expands_tilde(self):
        """`~` in a session-less `cwd` is expanded server-side (the browser has no shell to do
        it), same as term_gate.session_cwd's own paths are always already-absolute."""
        calls = self._capture_spawn()
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"cwd": "~", "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(calls[0][0], os.path.expanduser("~"))

    def test_pty_cwd_form_missing_cwd_400(self):
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("cwd", obj["error"])

    def test_pty_cwd_form_blank_cwd_400(self):
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"cwd": "   ", "mode": "cwd"})
        self.assertEqual(h.calls[-1][1], 400)

    def test_pty_cwd_form_nonexistent_path_400(self):
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"cwd": "/no/such/path/bob-test-xyz", "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("directory", obj["error"])

    def test_pty_cwd_form_rejects_a_file_not_a_directory(self):
        with tempfile.NamedTemporaryFile() as f:
            h = _FakeHandler()
            term_vt.open_pty(h, None, {"cwd": f.name, "mode": "cwd"})
            obj, code = h.calls[-1]
            self.assertEqual(code, 400)
            self.assertIn("directory", obj["error"])

    def test_pty_cwd_form_resume_without_session_400(self):
        """mode="resume" with a cwd and no session is meaningless -- rejected, not guessed at."""
        with tempfile.TemporaryDirectory() as d:
            h = _FakeHandler()
            term_vt.open_pty(h, None, {"cwd": d, "mode": "resume"})
            obj, code = h.calls[-1]
            self.assertEqual(code, 400)
            self.assertIn("session", obj["error"])

    def test_pty_session_form_ignores_absent_cwd_field(self):
        """The original session-scoped form still works with no `cwd` in the body at all --
        this is the regression guard that the new branch didn't disturb the old one."""
        term_gate.session_cwd = lambda sid: "/tmp"
        calls = self._capture_spawn()
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "some-session", "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(calls[0][0], "/tmp")

    def test_keys_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.keys(h, None, {"session": "", "tty": "nope", "data": ""})
        self.assertEqual(h.calls[-1][1], 404)

    def test_keys_400s_bad_base64(self):
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1", pid=0, fd=-1)
        h = _FakeHandler()
        term_vt.keys(h, None, {"session": "", "tty": "p1", "data": "not-valid-base64!!"})
        self.assertEqual(h.calls[-1][1], 400)

    def test_resize_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.resize_pty(h, None, {"session": "", "tty": "nope", "cols": 80, "rows": 24})
        self.assertEqual(h.calls[-1][1], 404)

    def test_screen_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.screen_stream(h, _Q("session=&tty=nope"))
        self.assertEqual(h.calls[-1][1], 404)

    def test_attached_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.attached(h, _Q("session=&tty=nope"))
        self.assertEqual(h.calls[-1][1], 404)

    def test_attached_reports_true_when_claude_is_in_the_foreground(self):
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1", pid=0, fd=-1)
        old = term_vt._foreground_is_claude
        try:
            term_vt._foreground_is_claude = lambda fd: True
            h = _FakeHandler()
            term_vt.attached(h, _Q("session=&tty=p1"))
            self.assertEqual(h.calls[-1], ({"claude_attached": True, "login_ok": False}, 200))
        finally:
            term_vt._foreground_is_claude = old

    def test_attached_reports_false_when_something_else_is_in_the_foreground(self):
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1", pid=0, fd=-1)
        old = term_vt._foreground_is_claude
        try:
            term_vt._foreground_is_claude = lambda fd: False
            h = _FakeHandler()
            term_vt.attached(h, _Q("session=&tty=p1"))
            self.assertEqual(h.calls[-1], ({"claude_attached": False, "login_ok": False}, 200))
        finally:
            term_vt._foreground_is_claude = old

    def test_attached_reports_false_when_the_check_cannot_be_made(self):
        """End to end through the real (unmocked) `_foreground_is_claude`: a dead/placeholder
        fd (-1, same default `Pty(tid=...)` uses everywhere else in this file for a fake
        placeholder) makes `os.tcgetpgrp` raise -- the route must still answer 200/False, never
        a 500 or a raise, exactly like TestForegroundIsClaude.test_false_when_tcgetpgrp_raises."""
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1", pid=0, fd=-1)
        h = _FakeHandler()
        term_vt.attached(h, _Q("session=&tty=p1"))
        self.assertEqual(h.calls[-1], ({"claude_attached": False, "login_ok": False}, 200))

    def test_attached_is_behind_the_same_gate_as_every_other_term_route(self):
        """A refused gate must short-circuit BEFORE the tty is looked up at all."""
        term_vt.PTYS["guarded"] = term_vt.Pty(tid="guarded")
        old_guard = term_gate.guard
        try:
            term_gate.guard = lambda handler: False
            h = _FakeHandler()
            term_vt.attached(h, _Q("session=&tty=guarded"))
            self.assertEqual(h.calls, [])
        finally:
            term_gate.guard = old_guard


class TestTermCwds(unittest.TestCase):
    """GET /api/term/cwds -- the directory list feeding the sidebar's session-less picker.
    Landed on the shared seam (registry.all_sessions()), so these tests fake out THAT seam
    rather than any one provider -- see term_vt.term_cwds's own docstring for the contract."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0

    def _fake_sessions(self, rows):
        """Patch bob.registry.all_sessions() -- term_cwds imports it by name at call
        time (late import, same pattern as term_gate.session_cwd), so patching the module
        attribute before calling is picked up."""
        from bob import registry
        original = registry.all_sessions
        registry.all_sessions = lambda: rows
        self.addCleanup(lambda: setattr(registry, "all_sessions", original))

    def test_403s_when_terminal_disabled(self):
        config.TERMINAL = False
        h = _FakeHandler()
        term_vt.term_cwds(h, _Q(""))
        self.assertEqual(h.calls[-1][1], 403)

    def test_empty_when_no_sessions(self):
        self._fake_sessions([])
        h = _FakeHandler()
        term_vt.term_cwds(h, _Q(""))
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(obj["cwds"], [])

    def test_dedupes_by_directory_keeping_the_newest_mtime_and_drops_missing_dirs(self):
        with tempfile.TemporaryDirectory() as old_dir, tempfile.TemporaryDirectory() as new_dir:
            gone = tempfile.mkdtemp()
            os.rmdir(gone)     # a cwd that no longer exists on disk
            self._fake_sessions([
                {"cwd": old_dir, "mtime": 100, "project": "old-proj-stale"},
                {"cwd": old_dir, "mtime": 500, "project": "old-proj"},   # same dir, NEWER -- wins both rank and label
                {"cwd": new_dir, "mtime": 300, "project": "new-proj"},
                {"cwd": gone, "mtime": 999},              # dropped: no longer exists
                {"cwd": "", "mtime": 1000},                # dropped: blank cwd
            ])
            h = _FakeHandler()
            term_vt.term_cwds(h, _Q(""))
            obj, code = h.calls[-1]
            self.assertEqual(code, 200)
            cwds = obj["cwds"]
            paths = [c["path"] for c in cwds]

            self.assertEqual(len(paths), 2)                       # deduplicated, gone/blank dropped
            self.assertEqual(len(paths), len(set(paths)))
            self.assertNotIn(gone, paths)
            # old_dir's newest visit (500) outranks new_dir's only visit (300) -- most-recent-first
            self.assertEqual(paths, [os.path.abspath(old_dir), os.path.abspath(new_dir)])
            by_path = {c["path"]: c for c in cwds}
            self.assertEqual(by_path[os.path.abspath(old_dir)]["mtime"], 500)
            self.assertEqual(by_path[os.path.abspath(old_dir)]["label"], "old-proj")
            self.assertEqual(by_path[os.path.abspath(new_dir)]["label"], "new-proj")

    def test_label_falls_back_to_basename_when_project_field_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self._fake_sessions([{"cwd": d, "mtime": 1, "project": ""}])
            h = _FakeHandler()
            term_vt.term_cwds(h, _Q(""))
            obj = h.calls[-1][0]
            self.assertEqual(obj["cwds"][0]["label"], os.path.basename(d.rstrip(os.sep)))

    def test_capped_at_cwd_list_cap_keeping_the_most_recent(self):
        dirs = [tempfile.mkdtemp() for _ in range(term_vt.CWD_LIST_CAP + 5)]
        try:
            rows = [{"cwd": d, "mtime": i, "project": "p%d" % i} for i, d in enumerate(dirs)]
            self._fake_sessions(rows)
            h = _FakeHandler()
            term_vt.term_cwds(h, _Q(""))
            obj = h.calls[-1][0]
            self.assertEqual(len(obj["cwds"]), term_vt.CWD_LIST_CAP)
            # the highest-mtime dirs survive the cap (mtime == index here, so the tail of `dirs`)
            kept = {c["path"] for c in obj["cwds"]}
            expected = {os.path.abspath(d) for d in dirs[-term_vt.CWD_LIST_CAP:]}
            self.assertEqual(kept, expected)
        finally:
            for d in dirs:
                if os.path.isdir(d):
                    os.rmdir(d)

    def test_route_registered(self):
        from bob import server
        self.assertIs(server.EXTRA_GET["/api/term/cwds"], term_vt.term_cwds)


class _StreamHandler(_FakeHandler):
    """A handler backed by one end of a real socketpair, so screen_stream() can run its SSE loop
    and _peer_gone() can see the client actually go away. Mirrors term_run's own _StreamHandler."""

    def __init__(self):
        import socket as _s
        _FakeHandler.__init__(self)
        self.connection, self.peer = _s.socketpair()
        self.wfile = self.connection.makefile("wb")

    def send_response(self, code):
        pass

    def send_header(self, k, v):
        pass

    def end_headers(self):
        pass

    def close_peer(self):
        try:
            self.peer.close()
        except OSError:
            pass

    def close(self):
        self.close_peer()
        for sock in (self.wfile, self.connection):
            try:
                sock.close()
            except OSError:
                pass


class TestStreamAccounting(unittest.TestCase):
    """MAX_STREAMS (thread exhaustion) and the per-PTY viewer refcount (premature teardown)."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        # kill only -- see TestRoutes.tearDown's comment: draining fake (pid=0) placeholders
        # would burn the full timeout on each one for nothing.
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def test_stream_429s_past_max_streams(self):
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1")
        term_vt._STREAMS = term_vt.MAX_STREAMS
        h = _FakeHandler()
        term_vt.screen_stream(h, _Q("session=&tty=p1"))
        obj, code = h.calls[-1]
        self.assertEqual(code, 429)
        self.assertIn("too many", obj["error"])
        self.assertEqual(term_vt.PTYS["p1"].viewers, 0)       # a refused viewer takes no slot
        self.assertEqual(term_vt._STREAMS, term_vt.MAX_STREAMS)

    def test_unknown_tty_holds_no_stream_slot(self):
        h = _FakeHandler()
        term_vt.screen_stream(h, _Q("session=&tty=nope"))
        self.assertEqual(h.calls[-1][1], 404)
        self.assertEqual(term_vt._STREAMS, 0)

    def test_one_viewer_leaving_does_not_kill_the_pty_for_the_other(self):
        """Deterministic reproduction of the bug Tier 2 shipped first: two viewers on one PTY,
        close only the first, and the second must NOT be cut off. Unlike Tier 2's one-shot jobs,
        the PTY must also survive the LAST viewer leaving (it is a persistent shell a client is
        meant to reattach to) -- see screen_stream's docstring for why that difference is
        deliberate."""
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        a, b = _StreamHandler(), _StreamHandler()
        ta = threading.Thread(target=term_vt.screen_stream, args=(a, _Q("session=&tty=" + pt.id)))
        tb = threading.Thread(target=term_vt.screen_stream, args=(b, _Q("session=&tty=" + pt.id)))
        ta.daemon = tb.daemon = True
        ta.start(); tb.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 2, 5),
                             "both viewers should be counted")
            a.close_peer()
            ta.join(5)
            self.assertFalse(ta.is_alive())
            self.assertTrue(_wait_for(lambda: pt.viewers == 1, 5))
            self.assertFalse(pt.done, "the surviving viewer was cut off")
            self.assertTrue(tb.is_alive(), "viewer B ended early")
            b.close_peer()
            tb.join(5)
            self.assertTrue(_wait_for(lambda: pt.viewers == 0, 5))
            time.sleep(0.3)
            self.assertFalse(pt.done, "the PTY must survive its last viewer leaving")
        finally:
            pt.kill()
            _drain(pt, 5)
            a.close(); b.close()
        self.assertEqual(term_vt._STREAMS, 0)

    def test_finished_stream_releases_its_slot(self):
        pt = term_vt.Pty(tid="done1")
        pt.done, pt.rc = True, 0
        term_vt.PTYS["done1"] = pt
        h = _StreamHandler()
        term_vt.screen_stream(h, _Q("session=&tty=done1"))
        self.assertEqual(term_vt._STREAMS, 0)
        self.assertEqual(pt.viewers, 0)
        h.close()

    def test_watched_idle_pty_is_reaped_and_stream_ends(self):
        ttl0 = config.TERM_IDLE_TTL_MIN
        self.addCleanup(setattr, config, "TERM_IDLE_TTL_MIN", ttl0)
        config.TERM_IDLE_TTL_MIN = 30
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.screen_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers == 1, 5))
            config.TERM_IDLE_TTL_MIN = 0.001
            self.assertTrue(_drain(pt, 5).done, "a watched but idle PTY must be reaped")
            t.join(5)
            self.assertFalse(t.is_alive(), "the stream must end once the PTY is reaped")
            h.connection.close()
            data = b""
            h.peer.settimeout(1)
            try:
                while True:
                    c = h.peer.recv(65536)
                    if not c:
                        break
                    data += c
            except OSError:
                pass
            self.assertIn(b"no activity for", data)
        finally:
            pt.kill()
            _drain(pt, 5)
            term_vt.PTYS.pop(pt.id, None)
            h.close()
        self.assertEqual(pt.viewers, 0)
        self.assertEqual(term_vt._STREAMS, 0)

    def test_stream_attach_detach_does_not_touch_idle_clock(self):
        ttl0 = config.TERM_IDLE_TTL_MIN
        self.addCleanup(setattr, config, "TERM_IDLE_TTL_MIN", ttl0)
        config.TERM_IDLE_TTL_MIN = 30
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        try:
            self.assertTrue(_wait_for(lambda: pt._act_v is not None, 5))
            for route in (term_vt.screen_stream, term_vt.raw_stream):
                pt.last_active = before = time.time() - 120
                h = _StreamHandler()
                t = threading.Thread(target=route, args=(h, _Q("session=&tty=" + pt.id)))
                t.daemon = True
                t.start()
                self.assertTrue(_wait_for(lambda: pt.viewers == 1, 5))
                h.close_peer()
                t.join(5)
                self.assertFalse(t.is_alive())
                self.assertTrue(_wait_for(lambda: pt.viewers == 0, 5))
                self.assertEqual(pt.last_active, before, route.__name__)
                h.close()
        finally:
            pt.kill()
            _drain(pt, 5)
            term_vt.PTYS.pop(pt.id, None)


class TestWireFormat(unittest.TestCase):
    """The two integration bugs neither TestRoutes nor TestStreamAccounting can see on their own:
    a named `event:` frame that EventSource.onmessage silently swallows, and a shared (rather
    than per-viewer) `since` that would starve whichever viewer attached second. The client half
    of this wire format is already built and committed, so this shape is FIXED -- these tests
    exist to keep the server from drifting away from it."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def test_stream_frames_carry_no_event_name(self):
        pt = term_vt.Pty(tid="fmt1")
        pt.screen = Screen(cols=10, rows=2)
        pt.screen.feed(b"hi")
        term_vt.PTYS["fmt1"] = pt
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.screen_stream, args=(h, _Q("session=&tty=fmt1")))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            h.peer.settimeout(3)
            captured = h.peer.recv(65536)
        finally:
            h.close_peer()
            t.join(5)
            h.close()
        # EventSource.onmessage only fires for UNNAMED events -- a stray `event: <name>` line
        # here would go permanently, silently dark on the client with no error anywhere.
        self.assertIn(b"data: ", captured)
        self.assertNotIn(b"event:", captured)
        payload = json.loads(captured.split(b"data: ", 1)[1].split(b"\n\n", 1)[0])
        self.assertEqual(
            set(payload.keys()),
            {"v", "rows", "cursor", "alt", "cursor_visible", "bracketed_paste", "mouse",
             "focus_events", "bell", "notices", "starting"},
        )
        self.assertEqual(payload["notices"], [])
        self.assertIs(payload["starting"], False)   # a plain Pty() defaults to starting=False

    def test_second_viewer_attaching_to_a_live_tty_gets_a_full_repaint(self):
        pt = term_vt.Pty(tid="fmt2")
        pt.screen = Screen(cols=10, rows=2)
        pt.screen.feed(b"AAAAAAAAAA")           # fills row 0 -- unmistakable in a captured frame
        term_vt.PTYS["fmt2"] = pt

        a = _StreamHandler()
        ta = threading.Thread(target=term_vt.screen_stream, args=(a, _Q("session=&tty=fmt2")))
        ta.daemon = True
        ta.start()
        b = None
        tb = None
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            a.peer.settimeout(3)
            first = a.peer.recv(65536)
            self.assertIn(b"AAAAAAAAAA", first)     # viewer A's `since` has now moved past 0

            # A second viewer, attaching AFTER A has already "seen" and consumed this content,
            # must still get its own full repaint -- `since` is per-connection, not shared, or
            # whichever viewer attaches second would starve on an empty diff forever.
            b = _StreamHandler()
            tb = threading.Thread(target=term_vt.screen_stream, args=(b, _Q("session=&tty=fmt2")))
            tb.daemon = True
            tb.start()
            self.assertTrue(_wait_for(lambda: pt.viewers >= 2, 5))
            b.peer.settimeout(3)
            second = b.peer.recv(65536)
            self.assertIn(b"AAAAAAAAAA", second)
        finally:
            a.close_peer()
            ta.join(5)
            a.close()
            if b is not None:
                b.close_peer()
                tb.join(5)
                b.close()


_CLAUDE_LAYOUT_CHILD = r'''
import sys, time
W = sys.stdout.write
W("\x1b[16;1H" + ("─" * 40) + "\x1b[17;1H❯ " + "\x1b[18;1H" + ("─" * 40))
W("\x1b[2;1Hbody start"); sys.stdout.flush()
BODY = %(body)s
n = 0
while True:
    n += 1
    W("\x1b7")
    W("\x1b[18;1H\x1b[2K" + ("─" * 40))
    for row in (19, 20, 21, 22, 23, 24):
        W("\x1b[%%d;1H\x1b[2Kstatus %%d" %% (row, n))
    if BODY:
        W("\x1b[%%d;1Hbody %%d" %% (3 + n %% 10, n))
    W("\x1b8"); sys.stdout.flush()
    time.sleep(0.2)
'''


_NO_BAND_CHILD = r'''
import sys, time
W = sys.stdout.write
W("\x1b[2;1Hbody start"); sys.stdout.flush()
n = 0
while True:
    n += 1
    W("\x1b[%d;1Hspin %d" % (3 + n % 10, n)); sys.stdout.flush()
    time.sleep(0.2)
'''

_NO_BAND_STATIC_CHILD = r'''
import sys, time
sys.stdout.write("\x1b[2;1Hdialog: allow this tool?"); sys.stdout.flush()
time.sleep(60)
'''

_NO_BAND_FOOTER_CHILD = r'''
import sys, time
W = sys.stdout.write
W("\x1b[2;1Hbody start"); sys.stdout.flush()
n = 0
while True:
    n += 1
    for row in (22, 23, 24):
        W("\x1b[%d;1H\x1b[2Kstatus %d" % (row, n))
    sys.stdout.flush()
    time.sleep(0.2)
'''


class TestIdleTimeout(unittest.TestCase):
    """No keystrokes AND no viewers for the idle TTL -> the reader thread reaps the PTY."""

    def setUp(self):
        self._ttl0 = config.TERM_IDLE_TTL_MIN

    def tearDown(self):
        config.TERM_IDLE_TTL_MIN = self._ttl0

    def test_idle_pty_is_reaped(self):
        config.TERM_IDLE_TTL_MIN = 0.001          # ~0.06s
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        try:
            self.assertTrue(_drain(pt, 5).done, "idle PTY with no viewers was never reaped")
            self.assertIsNotNone(pt.rc)
        finally:
            pt.kill()

    def test_idle_reap_logs_one_line(self):
        config.TERM_IDLE_TTL_MIN = 30
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                config.TERM_IDLE_TTL_MIN = 0.001
                self.assertTrue(_drain(pt, 5).done)
            lines = [l for l in buf.getvalue().splitlines() if "idle-reaped" in l]
            self.assertEqual(len(lines), 1, buf.getvalue())
            self.assertIn(pt.id, lines[0])
        finally:
            pt.kill()

    def test_plain_shell_reap_never_forks_ps(self):
        """The idle reap must not fork `ps` (cold pgid cache) for a screen that isn't Claude's."""
        config.TERM_IDLE_TTL_MIN = 0.001
        real = term_vt.subprocess.run
        calls = []

        def counting(cmd, *a, **kw):
            if cmd and cmd[0] == "ps":
                calls.append(cmd)
            return real(cmd, *a, **kw)
        with term_vt._FG_CACHE_LOCK:
            term_vt._FG_CACHE.clear()
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        try:
            with mock.patch.object(term_vt.subprocess, "run", counting):
                self.assertTrue(_drain(pt, 5).done)
            self.assertEqual(calls, [], "plain-shell reap forked ps")
        finally:
            pt.kill()

    def test_viewer_alone_does_not_prevent_idle_reap(self):
        config.TERM_IDLE_TTL_MIN = 0.001
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        pt.viewers = 1                     # simulate an attached viewer, no route needed
        try:
            self.assertTrue(_drain(pt, 5).done, "a displayed-but-idle PTY must still be reaped")
        finally:
            pt.viewers = 0
            pt.kill()
            _drain(pt, 5)

    def test_login_pty_is_not_idle_reaped(self):
        config.TERM_IDLE_TTL_MIN = 0.001
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24, login="claudeai")
        try:
            time.sleep(2.5)
            self.assertFalse(pt.done, "a login pty is bounded by LOGIN_WATCH_MAX, not the idle TTL")
        finally:
            pt.kill()
            _drain(pt, 5)

    def _guarded(self):
        """Terminal routes on; restored by cleanup. Registers nothing -- callers add their pty."""
        t0, a0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        def undo():
            config.TERMINAL, config.AUTH = t0, a0
        self.addCleanup(undo)

    def _idle_pty(self):
        """A sleep pty past the reader's first activity sample, with last_active backdated 120 s."""
        config.TERM_IDLE_TTL_MIN = 30
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        def undo():
            pt.kill()
            _drain(pt, 5)
            term_vt.PTYS.pop(pt.id, None)
        self.addCleanup(undo)
        self.assertTrue(_wait_for(lambda: pt._act_v is not None, 5))
        pt.last_active = time.time() - 120
        return pt, pt.last_active

    def test_same_size_resize_does_not_touch_idle_clock(self):
        self._guarded()
        pt, before = self._idle_pty()
        term_vt.resize_pty(_FakeHandler(), None, {"session": "", "tty": pt.id, "cols": 80, "rows": 24})
        self.assertEqual(pt.last_active, before)

    def test_focus_report_does_not_touch_but_a_key_does(self):
        self._guarded()
        pt, before = self._idle_pty()
        b64 = lambda b: base64.b64encode(b).decode()
        term_vt.keys(_FakeHandler(), None, {"session": "", "tty": pt.id, "data": b64(b"\x1b[I")})
        term_vt.keys(_FakeHandler(), None, {"session": "", "tty": pt.id, "data": b64(b"\x1b[O")})
        self.assertEqual(pt.last_active, before)
        term_vt.keys(_FakeHandler(), None, {"session": "", "tty": pt.id, "data": b64(b"x")})
        self.assertGreater(pt.last_active, before)

    def _claude(self, body):
        script = _CLAUDE_LAYOUT_CHILD % {"body": "True" if body else "False"}
        return term_vt.spawn(os.getcwd(), [sys.executable, "-c", script], 80, 24)

    # the child is python, not claude: pretend Claude is the foreground so the footer rule applies
    @mock.patch.object(term_vt, "_repl_is_local", return_value=True)
    @mock.patch.object(term_vt, "_claude_work_children", return_value=[])
    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_claude_footer_redraw_does_not_hold_off_reap(self, _fg, _kids, _loc):
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        pt = self._claude(body=False)
        try:
            self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 5), "fake Claude never drew")
            self.assertTrue(_drain(pt, 12).done,
                            "footer-only redraws kept a viewer-less Claude pty alive")
        finally:
            pt.kill()

    # the child is python, not claude: pretend Claude is the foreground so the footer rule applies
    @mock.patch.object(term_vt, "_repl_is_local", return_value=True)
    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_body_output_holds_off_reap(self, _fg, _loc):
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        pt = self._claude(body=True)
        try:
            time.sleep(6)                          # > 2x the TTL
            self.assertFalse(pt.done, "body output must count as activity")
        finally:
            pt.kill()
            _drain(pt, 5)

    def test_progress_under_rule_prompt_holds_off_reap(self):
        """A non-Claude shell whose prompt has a `─` rule must not look like a Claude footer: an
        in-place `\\r` progress bar below it is activity, so the viewer-less pty is not reaped."""
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        script = (
            "import sys, time\n"
            "w = sys.stdout.write\n"
            "w('\\x1b[2J\\x1b[15;1H' + '\\u2500' * 60 + '\\x1b[16;1H\\u276f cmd')\n"
            "sys.stdout.flush()\n"
            "i = 0\n"
            "while True:\n"
            "    i += 1\n"
            "    w('\\x1b[17;1H\\r' + 'progress %d' % i + ' ' * 10)\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(0.2)\n")
        pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", script], 80, 24)
        try:
            time.sleep(6)                          # > 2x the TTL
            self.assertFalse(pt.done, "progress bar under a rule prompt must count as activity")
        finally:
            pt.kill()
            _drain(pt, 5)

    def test_printing_program_forks_ps_at_most_once_per_cache_ttl(self):
        """A program that keeps printing pays `_foreground_is_claude`'s cached probe, not a `ps` a second:
        this runs on the reader loop, once per pane."""
        calls = []
        real = term_vt.subprocess.run

        def counting(cmd, *a, **k):
            if cmd and cmd[0] == "ps":
                calls.append(cmd)
            return real(cmd, *a, **k)

        term_vt._FG_CACHE.clear()
        script = "import time\nwhile True:\n    print('x', flush=True)\n    time.sleep(0.2)\n"
        with mock.patch.object(term_vt.subprocess, "run", counting):
            pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", script], 80, 24)
            try:
                time.sleep(7)                      # 7 one-second samples, > FG_CACHE_TTL (5s)
                self.assertLessEqual(len(calls), 3, "the reader forked ps on every sample")
            finally:
                pt.kill()
                _drain(pt, 5)

    def test_repl_is_local_asks_the_foreground_group_not_the_shell(self):
        """A folder pane's Claude is a job in its own process group. Asking about `pt.pid` (the shell)
        would read every local Claude in a folder shell as a client and close it mid-turn."""
        from tests.test_folder_terminal import _FOLDER_SHELL_SCRIPT
        with tempfile.TemporaryDirectory() as sess, mock.patch.object(config, "LIVE_SESSIONS_DIR", sess):
            pidfile = os.path.join(sess, "job.pid")
            pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", _FOLDER_SHELL_SCRIPT, pidfile], 80, 24)
            pt.folder = True                       # kill() also takes the foreground job
            try:
                self.assertTrue(_wait_for(lambda: os.path.exists(pidfile) and os.path.getsize(pidfile) > 0
                                          and os.tcgetpgrp(pt.fd) != pt.pid, 10), "no foreground job")
                with open(pidfile) as fh:
                    job = int(fh.read())
                self.assertEqual(os.tcgetpgrp(pt.fd), job)
                shell_file = os.path.join(sess, "%d.json" % pt.pid)
                with open(shell_file, "w") as fh:
                    json.dump({"pid": pt.pid, "kind": "interactive"}, fh)
                self.assertFalse(term_vt._repl_is_local(pt), "the shell's file answered for its job")
                os.remove(shell_file)
                with open(os.path.join(sess, "%d.json" % job), "w") as fh:
                    json.dump({"pid": job, "kind": "interactive"}, fh)
                self.assertTrue(term_vt._repl_is_local(pt))
            finally:
                pt.kill()
                _drain(pt, 5)

    def test_pane_does_not_inherit_the_child_session_marker(self):
        """A server started from a Claude's Bash tool has CLAUDE_CODE_CHILD_SESSION. A pane's Claude that
        inherits it writes no sessions/<pid>.json (real binary: file absent, `Transcript saving is off`),
        so a working local REPL reads as a client. Only that marker goes."""
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDECODE": "1"}):
            pt = term_vt.spawn(os.getcwd(), ["sh", "-c",
                                             'echo "marker=[$CLAUDE_CODE_CHILD_SESSION] cc=[$CLAUDECODE]"; sleep 30'],
                               80, 24)
        try:
            def line():
                with pt.lock:
                    return " ".join(Screen._encode_row(r)[0] for r in pt.screen.grid)
            self.assertTrue(_wait_for(lambda: "marker=[" in line(), 10), "the child never printed")
            self.assertIn("marker=[] cc=[1]", line())
        finally:
            pt.kill()
            _drain(pt, 5)

    def test_plain_shell_activity_never_forks_ps(self):
        """An idle plain pty (no screen change) never forks `ps` from `_note_activity`."""
        calls = []
        real = term_vt.subprocess.run

        def counting(cmd, *a, **k):
            if cmd and cmd[0] == "ps":
                calls.append(cmd)
            return real(cmd, *a, **k)

        term_vt._FG_CACHE.clear()
        with mock.patch.object(term_vt.subprocess, "run", counting):
            pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
            try:
                self.assertTrue(_wait_for(lambda: pt._act_v is not None, 5))
                time.sleep(7)                      # > FG_CACHE_TTL (5s): old code forked ps here
                self.assertEqual(calls, [], "a plain shell pty forked ps from _note_activity")
            finally:
                pt.kill()
                _drain(pt, 5)

    def test_ttl_change_applies_without_restart(self):
        config.apply_overrides({"TERM_IDLE_TTL_MIN": 30})
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        try:
            # the reader's first _note_activity touches last_active; let it run before backdating
            self.assertTrue(_wait_for(lambda: pt._act_v is not None, 5))
            pt.last_active = time.time() - 120    # idle 2 min: inside a 30 min TTL
            time.sleep(1.6)
            self.assertFalse(pt.done, "reaped under a 30 min TTL")
            config.apply_overrides({"TERM_IDLE_TTL_MIN": 1})   # live change, same running reader
            self.assertEqual(config.TERM_IDLE_TTL_MIN, 1)
            self.assertTrue(_drain(pt, 5).done, "new TTL not picked up by the running reader")
        finally:
            pt.kill()
            config.apply_overrides({})


    # ---- background work keeps a Claude pty alive (see _claude_busy) ----

    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_claude_with_background_work_is_not_reaped(self, _fg):
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        with mock.patch.object(term_vt, "_fg_claude_pid", return_value=123), \
             mock.patch.object(term_vt, "_claude_work_children", return_value=[99999],
                               create=True):
            pt = self._claude(body=False)
            try:
                self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 30), "fake Claude never drew")
                time.sleep(6)                      # > 2x the TTL
                self.assertFalse(pt.done, "a Claude with tool work still running was reaped")
                self.assertEqual(pt.last_hold, "busy")
                with term_vt._LOCK:
                    term_vt.PTYS[pt.id] = pt
                try:
                    with term_vt._LOCK:
                        rows = term_vt._live_list(orl=None)
                    self.assertEqual([r["last_hold"] for r in rows if r["tty"] == pt.id], ["busy"])
                finally:
                    with term_vt._LOCK:
                        term_vt.PTYS.pop(pt.id, None)
            finally:
                pt.kill()
                _drain(pt, 5)

    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_busy_probe_runs_once_per_ttl_not_every_second(self, _fg):
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        calls = []
        with mock.patch.object(term_vt, "_fg_claude_pid", return_value=123), \
             mock.patch.object(term_vt, "_claude_work_children",
                               side_effect=lambda pid: calls.append(pid) or [1], create=True):
            pt = self._claude(body=False)
            try:
                self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 5))
                time.sleep(7.5)
                self.assertTrue(1 <= len(calls) <= 3, "probe calls: %d" % len(calls))
            finally:
                pt.kill()
                _drain(pt, 5)

    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_idle_claude_with_only_helpers_is_reaped(self, _fg):
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        with mock.patch.object(term_vt, "_claude_work_children", return_value=[], create=True):
            pt = self._claude(body=False)
            try:
                self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 5))
                self.assertTrue(_drain(pt, 12).done)
            finally:
                pt.kill()

    def test_plain_shell_ignores_the_child_probe(self):
        config.TERM_IDLE_TTL_MIN = 0.001
        with mock.patch.object(term_vt, "_claude_work_children", return_value=[1],
                               create=True) as probe:
            pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
            try:
                self.assertTrue(_drain(pt, 5).done)
                probe.assert_not_called()
            finally:
                pt.kill()

    def test_claude_work_children_classifies_by_group(self):
        out = " 100 1 100\n 200 100 200\n 201 100 100\n 300 999 300\n"
        with mock.patch.object(term_vt.subprocess, "run",
                               return_value=mock.Mock(returncode=0, stdout=out)):
            self.assertEqual(term_vt._claude_work_children(100), [200])
        with mock.patch.object(term_vt.subprocess, "run", side_effect=OSError("no ps")):
            self.assertEqual(term_vt._claude_work_children(100), [])
        with mock.patch.object(term_vt.subprocess, "run",
                               return_value=mock.Mock(returncode=1, stdout=out)):
            self.assertEqual(term_vt._claude_work_children(100), [])


    # ---- a Claude CLIENT's redraws are not work; a local REPL's body rows still are ----

    @mock.patch.object(term_vt, "_repl_is_local", return_value=False)
    @mock.patch.object(term_vt, "_claude_work_children", return_value=[])
    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_client_body_redraw_does_not_hold_off_reap(self, _fg, _kids, _loc):
        """U1: the agents board / a thin client animates body rows for jobs running elsewhere."""
        config.TERM_IDLE_TTL_MIN = 0.05           # 3s
        pt = self._claude(body=True)
        try:
            self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 5), "fake Claude never drew")
            self.assertTrue(_drain(pt, 12).done, "a Claude client's body redraws held the pane open")
        finally:
            pt.kill()

    @mock.patch.object(term_vt, "_repl_is_local", return_value=False)
    @mock.patch.object(term_vt, "_claude_work_children", return_value=[])
    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_client_without_input_box_is_reaped(self, _fg, _kids, _loc):
        """U2: no rule row (band None), a spinner in a body row: still a client, still reaped."""
        config.TERM_IDLE_TTL_MIN = 0.05
        pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", _NO_BAND_CHILD], 80, 24)
        try:
            self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 5), "child never drew")
            self.assertTrue(_drain(pt, 12).done, "a band-less client pane was held by the v-path")
        finally:
            pt.kill()

    @mock.patch.object(term_vt, "_repl_is_local", return_value=True)
    @mock.patch.object(term_vt, "_claude_work_children", return_value=[])
    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_local_dialog_footer_redraw_does_not_hold_off_reap(self, _fg, _kids, _loc):
        """U4: a local REPL with no recognisable input box redrawing only its bottom rows."""
        config.TERM_IDLE_TTL_MIN = 30  # let the child draw before starting the short idle TTL
        pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", _NO_BAND_FOOTER_CHILD], 80, 24)
        try:
            self.assertTrue(_wait_for(lambda: pt.screen.v > 3, 20), "child never drew")
            config.TERM_IDLE_TTL_MIN = 0.05
            self.assertTrue(_drain(pt, 20).done, "footer-only redraws without a band held the pane open")
        finally:
            pt.kill()

    @mock.patch.object(term_vt, "_repl_is_local", return_value=False)
    @mock.patch.object(term_vt, "_foreground_is_claude", return_value=True)
    def test_work_in_a_dialog_keeps_labelled_pane(self, _fg, _loc):
        """U8: no band, but the pane is labelled with a session: _claude_busy must still probe."""
        config.TERM_IDLE_TTL_MIN = 0.05
        with mock.patch.object(term_vt, "_fg_claude_pid", return_value=123), \
             mock.patch.object(term_vt, "_claude_work_children", return_value=[1]):
            pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", _NO_BAND_STATIC_CHILD], 80, 24)
            pt.mode, pt.session = "resume", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            try:
                self.assertTrue(_wait_for(lambda: pt.screen.v > 0, 5), "child never drew")
                time.sleep(6)
                self.assertFalse(pt.done, "tool work behind a dialog (no band) was reaped")
            finally:
                pt.kill()
                _drain(pt, 5)

    def test_claude_work_children_skips_the_daemon(self):
        """U7: `claude daemon run` is long-lived in its own group but is not this Claude's tool work."""
        out = (" 100 1 100 claude\n 200 100 200 /x/bin/claude daemon run --origin transient\n"
               " 201 100 201 /bin/zsh -c sleep 9\n 202 100 100 node mcp\n")
        with mock.patch.object(term_vt.subprocess, "run",
                               return_value=mock.Mock(returncode=0, stdout=out)):
            self.assertEqual(term_vt._claude_work_children(100), [201])
        other = " 100 1 100 claude\n 300 100 300 docker daemon run\n"
        with mock.patch.object(term_vt.subprocess, "run",
                               return_value=mock.Mock(returncode=0, stdout=other)):
            self.assertEqual(term_vt._claude_work_children(100), [300])

    # ---- finish() never pins the row on a child that outlives its pty ----

    def test_finish_does_not_pin_on_child_that_outlives_pty(self):
        """U9: a child that closed its tty and never exits must not hold the reader thread forever."""
        script = "import os,time; [os.close(i) for i in (0,1,2)]; time.sleep(20)"
        p = mock.patch.object(term_vt, "FINISH_REAP_WAIT", 0.3)
        p.start()
        self.addCleanup(p.stop)
        pt = term_vt.spawn(os.getcwd(), [sys.executable, "-c", script], 80, 24)
        self.addCleanup(term_vt._kill_group, pt.pid)
        # 10s stays under the child's 20s, so an unbounded wait is still RED, and a loaded machine's
        # slow python start is not.
        self.assertTrue(_wait_for(lambda: pt.done, 10), "finish() pinned on a child that outlived its pty")
        self.assertIsNone(pt.rc)
        # finish() handed the pid to the orphan reaper (which survives nothing it can't re-find after an
        # in-place exec), not to a thread of its own: it is reaped once it exits.
        self.assertIn(pt.pid, term_vt._ORPHANS, "finish() did not hand the pid to the orphan reaper")
        term_vt._kill_group(pt.pid)
        self.assertTrue(_wait_for(lambda: pt.pid not in term_vt._ORPHANS, 3), "the orphan reaper kept the pid")

    def test_finish_still_records_rc(self):
        """U10: the bounded wait still records the exit status (green before and after)."""
        pt = term_vt.spawn(os.getcwd(), ["sh", "-c", "exit 3"], 80, 24)
        self.assertTrue(_drain(pt, 5).done)
        self.assertEqual(pt.rc, 3)
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        pt.kill()
        self.assertTrue(_drain(pt, 5).done)
        self.assertEqual(pt.rc, -9)


class TestEviction(unittest.TestCase):
    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)

    def _stale(self):
        pt = term_vt.Pty(tid="stale")
        pt.done = True
        pt.ended = time.time() - 1200          # older than the 10-minute linger window
        term_vt.PTYS["stale"] = pt

    def test_every_route_sweeps_finished_ptys(self):
        for call in (lambda h: term_vt.keys(h, None, {"session": "", "tty": "nope", "data": ""}),
                     lambda h: term_vt.resize_pty(h, None, {"session": "", "tty": "nope"}),
                     lambda h: term_vt.screen_stream(h, _Q("session=&tty=nope"))):
            self._stale()
            self.assertIn("stale", term_vt.PTYS)
            call(_FakeHandler())
            self.assertNotIn("stale", term_vt.PTYS)


class TestAbsoluteAddressing(unittest.TestCase):
    """CHA/VPA/CNL/CPL -- the finals `top` uses for almost every cell it paints.

    Discarding `d` silently is why the process table used to land entirely on row 0: `top`
    addresses rows with VPA and columns with CHA, and an ignored VPA leaves the cursor wherever
    the previous row's text left it.
    """

    def test_vpa_moves_the_row_and_leaves_the_column(self):
        # THE minimal repro from the adversarial review: this used to render on row 0.
        s = Screen(cols=40, rows=5)
        s.feed(b"\x1b[2dLINE-TWO")
        self.assertEqual(_txt(s, 0), "")
        self.assertEqual(_txt(s, 1), "LINE-TWO")

    def test_vpa_keeps_the_column(self):
        s = Screen(cols=40, rows=5)
        s.feed(b"ABCD\x1b[3dX")            # col stays at 4, row becomes 2
        self.assertEqual(_txt(s, 2), "    X")

    def test_vpa_defaults_and_clamps(self):
        s = Screen(cols=10, rows=4)
        s.feed(b"\x1b[3;1H\x1b[d")          # bare VPA == row 1
        self.assertEqual(s.cur_r, 0)
        s.feed(b"\x1b[99d")
        self.assertEqual(s.cur_r, 3)

    def test_cha_moves_the_column_and_leaves_the_row(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[2;1HAB\x1b[10GZ")
        self.assertEqual(s.cur_r, 1)
        self.assertEqual(_txt(s, 1), "AB       Z")
        s.feed(b"\x1b[G")                   # bare CHA == column 1
        self.assertEqual(s.cur_c, 0)
        s.feed(b"\x1b[99G")
        self.assertEqual(s.cur_c, 19)

    def test_cnl_and_cpl_go_to_column_zero(self):
        s = Screen(cols=20, rows=8)
        s.feed(b"\x1b[3;9Hx\x1b[2E")        # CNL 2: row 2 -> 4, column -> 0
        self.assertEqual((s.cur_r, s.cur_c), (4, 0))
        s.feed(b"\x1b[3;9Hx\x1b[2F")        # CPL 2: row 2 -> 0, column -> 0
        self.assertEqual((s.cur_r, s.cur_c), (0, 0))

    def test_cnl_cpl_clamp_at_the_screen_edges(self):
        s = Screen(cols=10, rows=4)
        s.feed(b"\x1b[99E")
        self.assertEqual(s.cur_r, 3)
        s.feed(b"\x1b[99F")
        self.assertEqual(s.cur_r, 0)


class TestInsertDeleteChars(unittest.TestCase):
    """ICH/DCH/ECH: shift or fill WITHIN the line, vacated cells carry the ACTIVE SGR."""

    def test_dch_deletes_and_pulls_the_rest_left(self):
        # THE second minimal repro: a shell line-edit that used to leave a stray "d" behind.
        s = Screen(cols=40, rows=3)
        s.feed(b"echo hello world\x08\x08\x08\x08\x08Bworld"
               b"\x08\x08\x08\x08\x08\x08\x1b[1Pworld")
        self.assertEqual(_txt(s, 0), "echo hello world")

    def test_ich_inserts_blanks_and_pushes_right(self):
        s = Screen(cols=10, rows=2)
        s.feed(b"ABCDEF\x1b[1;3H\x1b[2@")
        self.assertEqual(_txt(s, 0), "AB  CDEF")

    def test_ich_truncates_at_the_right_margin_never_wraps(self):
        s = Screen(cols=6, rows=2)
        s.feed(b"ABCDEF\x1b[1;1H\x1b[2@")
        self.assertEqual(_txt(s, 0), "  ABCD")
        self.assertEqual(_txt(s, 1), "")           # nothing spilled onto the next row

    def test_dch_beyond_the_line_just_clears_the_tail(self):
        s = Screen(cols=6, rows=2)
        s.feed(b"ABCDEF\x1b[1;3H\x1b[99P")
        self.assertEqual(_txt(s, 0), "AB")

    def test_ech_erases_in_place_without_shifting(self):
        s = Screen(cols=10, rows=2)
        s.feed(b"ABCDEFGH\x1b[1;3H\x1b[3X")
        self.assertEqual(_txt(s, 0), "AB   FGH")   # F..H did NOT move left
        self.assertEqual(s.cur_c, 2)               # ECH does not move the cursor

    def test_vacated_cells_carry_the_active_sgr(self):
        """The same rule EL/ED already follow -- a TUI editing its own coloured status line in
        place must not punch unstyled holes in it."""
        # ICH/ECH vacate cells at the cursor; DCH vacates them at the RIGHT MARGIN.
        for seq, col in ((b"\x1b[3@", 0), (b"\x1b[3P", 7), (b"\x1b[3X", 0)):
            s = Screen(cols=10, rows=2)
            s.feed(b"ABCDEFGH\x1b[1;1H\x1b[41m" + seq)
            self.assertIn("41", _codes(s, 0)[col], seq)


class TestInsertDeleteLines(unittest.TestCase):
    """IL/DL/SU/SD operate on the SCROLL REGION, never on the whole screen."""

    def _six(self):
        s = Screen(cols=6, rows=6)
        for r in range(6):
            s.feed(("\x1b[%d;1H%s" % (r + 1, chr(ord("A") + r))).encode())
        return s

    def test_il_pushes_down_only_inside_the_region(self):
        s = self._six()
        s.feed(b"\x1b[2;5r\x1b[3;1H\x1b[L")     # region rows 1..4, cursor row 2, insert 1
        self.assertEqual(_grid(s), ["A", "B", "", "C", "D", "F"])   # E fell off, F untouched

    def test_dl_pulls_up_only_inside_the_region(self):
        s = self._six()
        s.feed(b"\x1b[2;5r\x1b[2;1H\x1b[M")     # region rows 1..4, cursor row 1, delete 1
        self.assertEqual(_grid(s), ["A", "C", "D", "E", "", "F"])

    def test_il_dl_are_noops_outside_the_region(self):
        s = self._six()
        s.feed(b"\x1b[2;5r\x1b[6;1H\x1b[L")     # cursor below the region
        self.assertEqual(_grid(s), ["A", "B", "C", "D", "E", "F"])
        s.feed(b"\x1b[1;1H\x1b[M")               # cursor above the region
        self.assertEqual(_grid(s), ["A", "B", "C", "D", "E", "F"])

    def test_il_dl_move_the_cursor_to_column_zero(self):
        s = self._six()
        s.feed(b"\x1b[3;5H\x1b[L")
        self.assertEqual(s.cur_c, 0)
        s.feed(b"\x1b[3;5H\x1b[M")
        self.assertEqual(s.cur_c, 0)

    def test_su_and_sd_scroll_the_region_without_moving_the_cursor(self):
        s = self._six()
        s.feed(b"\x1b[2;5r\x1b[1;3H\x1b[2S")     # SU 2 inside rows 1..4
        self.assertEqual(_grid(s), ["A", "D", "E", "", "", "F"])
        self.assertEqual((s.cur_r, s.cur_c), (0, 2))
        s.feed(b"\x1b[1S")                        # a bare SU is 1 line
        self.assertEqual(_grid(s), ["A", "E", "", "", "", "F"])
        s.feed(b"\x1b[2T")                        # SD 2 puts blanks back at the region top
        self.assertEqual(_grid(s), ["A", "", "", "E", "", "F"])


class TestBackTab(unittest.TestCase):
    def test_cbt_walks_back_over_tab_stops(self):
        s = Screen(cols=40, rows=2)
        s.feed(b"\x1b[1;21H\x1b[Z")      # col 20 -> previous stop at 16
        self.assertEqual(s.cur_c, 16)
        s.feed(b"\x1b[2Z")                # two more stops -> 0
        self.assertEqual(s.cur_c, 0)

    def test_cbt_from_a_tab_stop_goes_to_the_previous_one(self):
        s = Screen(cols=40, rows=2)
        s.feed(b"\x1b[1;9H\x1b[Z")        # col 8 IS a stop -> 0
        self.assertEqual(s.cur_c, 0)
        s.feed(b"\x1b[Z")                  # already home: stays
        self.assertEqual(s.cur_c, 0)


class TestOriginMode(unittest.TestCase):
    """DECOM (`?6`): row addressing becomes relative to the scroll region."""

    def test_cup_and_vpa_are_region_relative_under_decom(self):
        s = Screen(cols=10, rows=8)
        s.feed(b"\x1b[3;6r\x1b[?6h")       # region rows 2..5 (0-based)
        self.assertEqual(s.cur_r, 2)        # setting DECOM homes to the region top
        s.feed(b"\x1b[1;1HX")
        self.assertEqual(_txt(s, 2), "X")
        s.feed(b"\x1b[2dY")
        self.assertEqual(_txt(s, 3), " Y")

    def test_decom_clamps_addressing_inside_the_region(self):
        s = Screen(cols=10, rows=8)
        s.feed(b"\x1b[3;6r\x1b[?6h\x1b[99;1HZ")
        self.assertEqual(_txt(s, 5), "Z")   # clamped to the region bottom, not row 7

    def test_resetting_decom_restores_absolute_addressing(self):
        s = Screen(cols=10, rows=8)
        s.feed(b"\x1b[3;6r\x1b[?6h\x1b[?6l")
        self.assertEqual((s.cur_r, s.cur_c), (0, 0))
        s.feed(b"\x1b[1;1HQ")
        self.assertEqual(_txt(s, 0), "Q")

    def test_cpr_is_region_relative_under_decom(self):
        s = Screen(cols=10, rows=8)
        s.feed(b"\x1b[3;6r\x1b[?6h\x1b[2;3H\x1b[6n")
        self.assertEqual(s.pop_replies(), b"\x1b[2;3R")


class TestSaveRestoreCursor(unittest.TestCase):
    """DECSC/DECRC and their `CSI s` / `CSI u` aliases save ATTRIBUTES, not just a position."""

    def test_decsc_decrc_round_trip_the_sgr(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[31m\x1b[2;5H\x1b7")      # save under red, at row1 col4
        s.feed(b"\x1b[0m\x1b[1;1Hplain")
        s.feed(b"\x1b8X")
        self.assertEqual((s.cur_r, s.cur_c), (1, 5))
        self.assertEqual(_codes(s, 1)[4], "31")

    def test_csi_s_and_u_use_the_same_slot(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[3;7H\x1b[s\x1b[1;1H\x1b[u")
        self.assertEqual((s.cur_r, s.cur_c), (2, 6))

    def test_alt_and_primary_have_independent_save_slots(self):
        """A TUI doing ESC 7 inside the alt screen must not clobber the position `?1049l`
        restores the primary screen to."""
        s = Screen(cols=20, rows=6)
        s.feed(b"\x1b[4;9H\x1b7")               # DECSC in the PRIMARY buffer: row3 col8
        s.feed(b"\x1b[?1049h")
        s.feed(b"\x1b[2;3H\x1b7")               # DECSC in the ALT buffer: must not clobber it
        s.feed(b"\x1b[6;1H\x1b8")
        self.assertEqual((s.cur_r, s.cur_c), (1, 2))    # alt's own save works
        s.feed(b"\x1b[?1049l\x1b[1;1H\x1b8")
        self.assertEqual((s.cur_r, s.cur_c), (3, 8),
                         "the alt buffer's DECSC overwrote the primary buffer's save slot")


class TestAltScreenRestoresEverything(unittest.TestCase):
    def test_1049l_restores_the_sgr_not_just_the_position(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[32m\x1b[?1049h\x1b[41mALT\x1b[?1049l")
        s.feed(b"\x1b[1;1Hafter")
        self.assertEqual(_codes(s, 0)[0], "32", "the alt screen's background leaked out with it")

    def test_reentering_alt_starts_from_a_clean_buffer(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[?1049hFIRST-RUN\x1b[?1049l")
        s.feed(b"\x1b[?1049h")
        self.assertEqual(_grid(s), ["", "", "", ""], "stale alt content survived the round trip")

    def test_primary_content_still_survives_the_round_trip(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[1;1Hprimary\x1b[?1049hALT\x1b[?1049l")
        self.assertEqual(_txt(s, 0), "primary")


class TestNulInsideCsi(unittest.TestCase):
    def test_nul_inside_a_csi_is_ignored_not_printed(self):
        """The only path by which escape residue ever reached cell text: the NUL ended the
        sequence early and the real final byte was printed as a character."""
        s = Screen(cols=10, rows=2)
        s.feed(b"A\x1b[3\x00mB")
        self.assertEqual(_txt(s, 0), "AB")
        self.assertEqual(_codes(s, 0)[1], "3")   # ...and the SGR still took effect

    def test_nul_does_not_corrupt_a_multi_param_csi(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[\x002;\x004H*")
        self.assertEqual(_txt(s, 1), "   *")


class TestDeviceReports(unittest.TestCase):
    """DSR/DA: a real `vim` BLOCKS on these at startup. See Screen.pop_replies."""

    def test_cpr_reports_the_1_based_cursor_position(self):
        s = Screen(cols=20, rows=6)
        s.feed(b"\x1b[3;7H\x1b[6n")
        self.assertEqual(s.pop_replies(), b"\x1b[3;7R")
        self.assertEqual(s.pop_replies(), b"")   # drained, not repeated

    def test_dsr_5_reports_terminal_ok(self):
        s = Screen(cols=20, rows=6)
        s.feed(b"\x1b[5n")
        self.assertEqual(s.pop_replies(), b"\x1b[0n")

    def test_primary_and_secondary_da(self):
        s = Screen(cols=20, rows=6)
        s.feed(b"\x1b[c")
        self.assertEqual(s.pop_replies(), b"\x1b[?1;2c")
        s.feed(b"\x1b[>c")
        self.assertTrue(s.pop_replies().startswith(b"\x1b[>"))

    def test_replies_never_reach_the_grid(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[6n\x1b[>c\x1b[5n")
        self.assertEqual(_grid(s), ["", "", "", ""])

    def test_undrained_replies_stay_bounded(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b[6n" * 20000)
        self.assertLessEqual(len(s.pending_replies), term_vt.MAX_REPLIES)


class TestUnterminatedStringSequence(unittest.TestCase):
    """B3: an OSC/DCS with no terminator used to buffer the whole rest of the stream forever."""

    def test_pending_never_exceeds_the_cap(self):
        s = Screen(cols=20, rows=4)
        for _ in range(20):
            s.feed(b"\x1bP" + b"x" * 20000)
        self.assertLessEqual(len(s._pending), term_vt.MAX_PENDING)

    def test_the_screen_keeps_working_after_an_abandoned_sequence(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1bP" + b"\x00" * (term_vt.MAX_PENDING + 100))
        self.assertGreaterEqual(s.resyncs, 1)
        s.feed(b"\x1b[2J\x1b[1;1HALIVE")
        self.assertEqual(_txt(s, 0), "ALIVE")

    def test_a_short_unterminated_sequence_is_still_buffered_for_the_next_feed(self):
        """The cap must not break the split-read contract: a real OSC arriving in two pieces
        still has to parse identically to one that arrived whole."""
        s = Screen(cols=20, rows=4)
        s.feed(b"\x1b]0;my-ti")
        self.assertEqual(s.resyncs, 0)
        s.feed(b"tle\x07done")
        self.assertEqual(s.title, "my-title")
        self.assertEqual(_txt(s, 0), "done")

    def test_real_bin_sh_bytes_do_not_wedge_the_screen(self):
        """/bin/sh carries a stray DCS introducer; `cat /bin/sh` used to kill the tty for good."""
        if not os.path.exists("/bin/sh"):
            self.skipTest("no /bin/sh")
        with open("/bin/sh", "rb") as f:
            blob = f.read()
        s = Screen(cols=80, rows=24)
        worst = 0
        for i in range(0, len(blob), 4096):
            s.feed(blob[i:i + 4096])
            worst = max(worst, len(s._pending))
        self.assertLessEqual(worst, term_vt.MAX_PENDING)
        v_before = s.v
        s.feed(b"\x1b[2J\x1b[1;1Hstill-here")
        self.assertEqual(_txt(s, 0), "still-here")
        self.assertGreater(s.v, v_before)


class TestVersionIsMonotonic(unittest.TestCase):
    """B4: `v` is the diff protocol's clock. Rewinding it strands every attached viewer."""

    def test_ris_does_not_rewind_v(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"one\x1b[2;1Htwo")
        since = s.snapshot(-1)["v"]
        s.feed(b"\x1bc")
        self.assertGreaterEqual(s.v, since)

    def test_ris_repaints_every_row_for_a_viewer_holding_an_old_since(self):
        s = Screen(cols=20, rows=4)
        s.feed(b"one\x1b[2;1Htwo")
        since = s.snapshot(-1)["v"]
        s.feed(b"\x1bcfresh")
        snap = s.snapshot(since)
        self.assertEqual(sorted(r[0] for r in snap["rows"]), [0, 1, 2, 3])
        self.assertEqual(_txt(s, 0), "fresh")

    def test_ris_still_resets_everything_else(self):
        s = Screen(cols=20, rows=6)
        s.feed(b"\x1b[41m\x1b[2;5r\x1b[?7l\x1b[?1049h\x1bc")
        self.assertEqual(s._cur_code, "")
        self.assertEqual((s.scroll_top, s.scroll_bot), (0, 5))
        self.assertTrue(s.autowrap)
        self.assertFalse(s.alt)
        self.assertEqual(_grid(s), [""] * 6)

    def test_v_is_monotonic_across_reset_resize_and_alt_switches(self):
        s = Screen(cols=20, rows=4)
        seen = []
        for step in (b"hello", b"\x1bc", b"after", b"\x1b[?1049h", b"\x1b[?1049l", b"\x1bc"):
            s.feed(step)
            seen.append(s.v)
            s.resize(s.cols + 1, s.rows)
            seen.append(s.v)
        self.assertEqual(seen, sorted(seen), "v went backwards: %r" % (seen,))


class TestReaderAnswersDeviceReports(unittest.TestCase):
    """B7's other half: `Screen` accumulates the answer, `_reader` writes it back to the pty.

    Without this the emulator is write-only, and any program that asks the terminal a question
    and waits for the reply -- `vim` does, on startup -- simply hangs.
    """

    _PROG = (
        "import os,sys,tty\n"
        "tty.setraw(0)\n"
        "os.write(1, b'\\x1b[6n')\n"
        "buf = b''\n"
        "while not buf.endswith(b'R'):\n"
        "    ch = os.read(0, 1)\n"
        "    if not ch: sys.exit(1)\n"
        "    buf += ch\n"
        "os.write(1, b'CPR=' + buf[2:-1] + b'\\r\\n')\n"
    )

    def test_a_child_blocked_on_cpr_gets_its_answer(self):
        import sys as _sys
        pt = term_vt.spawn(os.getcwd(), [_sys.executable, "-c", self._PROG], 80, 24)
        try:
            def answered():
                with pt.lock:
                    return any("CPR=" in r[1] for r in pt.screen.snapshot(-1)["rows"])
            self.assertTrue(_wait_for(answered, 15),
                            "the child never received a cursor position report")
            with pt.lock:
                text = " ".join(r[1] for r in pt.screen.snapshot(-1)["rows"])
            self.assertIn("CPR=1;1", text)   # 1-based, and the query itself printed nothing
        finally:
            pt.kill()
            _drain(pt, 5)


class TestRealCapturedStreams(unittest.TestCase):
    """The gap every hand-written test above missed: NOTHING here was ever fed a real program's
    bytes. These three fixtures are verbatim `pty.fork()` captures -- vim, zsh's line editor and
    ncurses' own `tput` output -- and each one's grid was diffed row-by-row against `pyte` (a
    third-party emulator used as an oracle in a throwaway venv; it is deliberately NOT a
    dependency of anything shipped) until the differing-row count reached zero."""

    def test_tput_capture_exercises_every_newly_added_final(self):
        """236 bytes of real terminfo output: VPA, CHA, ECH, DCH, ICH, IL, DL and CBT, each
        emitted by ncurses rather than typed by hand."""
        s = Screen(cols=80, rows=24)
        s.feed(_capture("vt_tput.bin"))
        self.assertEqual([(i, t) for i, t in enumerate(_grid(s)) if t], [
            (0, "ROW-ZERO"),
            (2, "        VPA-ROW-TWO"),      # VPA kept the column CHA/text had left it at
            (4, "          CHA-COL-TEN"),
            (6, "aaa    aaa"),               # ECH 4 erased in place, nothing shifted
            (8, "01456789"),                 # two DCH pulled the tail left
            (10, "X   YZ"),                  # ICH 3 pushed YZ right
            (12, "L12"), (14, "L13"), (15, "L14"),   # IL 1 opened a gap at row 13
            (16, "M17"), (17, "M18"),               # DL 1 removed M16
            (20, "                CBT"),     # CBT from column 20 -> the stop at 16
            (22, "DONE"),
        ])
        self.assertEqual(s._pending, b"")
        self.assertEqual(s.resyncs, 0)

    def test_vim_capture_renders_the_file_and_the_edits(self):
        """A real `vim -u NONE README.md` session (open, dd, dd, o, p, i, 5x, :q!) with its
        `ESC[6n` / `ESC[>c` queries answered live from `pop_replies()`. Carries a real DCS
        (`ESC P zz ESC \\`), real DECSTBM traffic and real IL/DL."""
        blob = _capture("vt_vim.bin")
        cut = blob.rfind(b"\x1b[?1049l")     # everything up to leaving the alt screen
        self.assertGreater(cut, 0)
        s = Screen(cols=80, rows=24)
        for i in range(0, cut, 64):          # 64-byte reads: split-feed correctness, for real
            s.feed(blob[i:min(i + 64, cut)])
        self.assertTrue(s.alt)
        self.assertEqual(_txt(s, 0), "# Bob - The Builder")
        self.assertEqual(_txt(s, 10), "INSERTED LINE")   # the `o` command's IL
        self.assertEqual(_txt(s, 11), ">>")              # `0i>>>` then `5x`
        self.assertEqual(_txt(s, 17), "</p>")
        for r in range(24):                              # no escape residue anywhere
            self.assertNotIn("\x1b", _txt(s, r))
            self.assertNotIn("zz", _txt(s, r), "the DCS payload leaked into the grid")
        s.feed(blob[cut:])
        self.assertFalse(s.alt)
        self.assertIsNone(s.alt_grid)
        self.assertEqual(s._cur_code, "")
        self.assertEqual(s._pending, b"")
        self.assertEqual(s.resyncs, 0)

    def test_zsh_line_edit_capture_leaves_no_deleted_characters_behind(self):
        """A real zsh line editor moving mid-line and deleting with `ESC[P` -- the shape that
        used to leave the deleted characters on screen."""
        s = Screen(cols=80, rows=24)
        s.feed(_capture("vt_zsh.bin"))
        self.assertEqual([t for t in _grid(s) if t.strip()],
                         ["$ echo XYZha beta gamma", "XYZha beta gamma", "$ exit"])


class TestScrollbackBasic(unittest.TestCase):
    """Feed more lines than a small screen holds; scrolled-off rows must show up in `history()`,
    oldest first, with their SGR runs intact -- and the live grid keeps only what's left."""

    def _fill(self, s, lines):
        for text in lines:
            s.feed(text)

    def test_scrolled_off_rows_land_in_history_in_order_with_sgr_intact(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[31mL0\x1b[0m\r\n")   # L0 written in red, then reset
        s.feed(b"L1\r\n")
        s.feed(b"L2\r\n")
        s.feed(b"L3\r\n")
        s.feed(b"L4\r\n")                  # by now L0, L1, L2 have scrolled off the top

        self.assertEqual(s.scrollback_len, 3)
        self.assertEqual(list(s.scrollback), [
            ("L0", [[0, 2, "31"]]),
            ("L1", []),
            ("L2", []),
        ])
        # live grid keeps exactly what's left
        self.assertEqual(_txt(s, 0), "L3")
        self.assertEqual(_txt(s, 1), "L4")

    def test_history_offset_and_count_select_the_right_window(self):
        s = Screen(cols=10, rows=3)
        for text in (b"\x1b[31mL0\x1b[0m\r\n", b"L1\r\n", b"L2\r\n", b"L3\r\n", b"L4\r\n"):
            s.feed(text)
        h = s.history(1, 3)
        self.assertEqual(h["total"], 3)
        self.assertEqual(h["offset"], 1)
        self.assertEqual(h["rows"], [
            [0, "L0", [[0, 2, "31"]]],
            [1, "L1", []],
            [2, "L2", []],
        ])
        # a smaller count returns just the bottom-most slice of the same history
        h2 = s.history(1, 1)
        self.assertEqual(h2["rows"], [[0, "L2", []]])


class TestScrollbackAltScreenExcluded(unittest.TestCase):
    def test_alt_screen_scrolling_never_enters_history(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"\x1b[?1049h")               # enter alt
        for i in range(6):                   # scrolls repeatedly on the alt buffer
            s.feed(("A%d\r\n" % i).encode())
        self.assertEqual(s.scrollback_len, 0)
        s.feed(b"\x1b[?1049l")                # leave alt
        self.assertEqual(s.scrollback_len, 0)

    def test_primary_scrolling_before_and_after_alt_still_counts(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"P0\r\nP1\r\nP2\r\nP3\r\n")   # one primary scroll before alt
        before = s.scrollback_len
        self.assertGreater(before, 0)
        s.feed(b"\x1b[?1049h")
        s.feed(b"X0\r\nX1\r\nX2\r\nX3\r\n")   # alt scrolling: must not add
        self.assertEqual(s.scrollback_len, before)
        s.feed(b"\x1b[?1049l")
        self.assertEqual(s.scrollback_len, before)


class TestScrollbackMidRegionNotHistory(unittest.TestCase):
    def test_scroll_region_not_starting_at_row_zero_is_a_redraw_not_history(self):
        s = Screen(cols=10, rows=5)
        s.feed(b"\x1b[2;5r")     # DECSTBM: region rows 2..5 (1-based) -> scroll_top = 1
        s.feed(b"\x1b[5;1H")     # cursor to the bottom of that region
        for i in range(6):
            s.feed(("M%d\r\n" % i).encode())
        self.assertEqual(s.scrollback_len, 0)

    def test_scroll_region_starting_at_row_zero_does_enter_history(self):
        s = Screen(cols=10, rows=5)
        s.feed(b"\x1b[1;3r")     # region rows 1..3 (1-based) -> scroll_top = 0: this IS the top
        s.feed(b"\x1b[3;1H")     # cursor to the bottom of that region
        for i in range(6):
            s.feed(("N%d\r\n" % i).encode())
        self.assertGreater(s.scrollback_len, 0)


class TestScrollbackCap(unittest.TestCase):
    def test_cap_holds_and_drops_the_oldest(self):
        original = term_vt.SCROLLBACK_MAX
        term_vt.SCROLLBACK_MAX = 5
        try:
            s = Screen(cols=10, rows=1)   # every extra line forces a scroll
            for i in range(12):
                s.feed(("L%02d\r\n" % i).encode())
            self.assertEqual(s.scrollback_len, 5)
            self.assertEqual([t for t, _ in s.scrollback],
                              ["L07", "L08", "L09", "L10", "L11"])
        finally:
            term_vt.SCROLLBACK_MAX = original


class TestScrollbackOffsetClamping(unittest.TestCase):
    def setUp(self):
        self.s = Screen(cols=10, rows=3)
        for text in (b"L0\r\n", b"L1\r\n", b"L2\r\n", b"L3\r\n", b"L4\r\n"):
            self.s.feed(text)
        self.assertEqual(self.s.scrollback_len, 3)

    def test_offset_zero_returns_nothing(self):
        h = self.s.history(0, 5)
        self.assertEqual(h, {"rows": [], "total": 3, "offset": 0})

    def test_negative_offset_clamps_to_zero(self):
        h = self.s.history(-7, 5)
        self.assertEqual(h["rows"], [])
        self.assertEqual(h["offset"], 0)

    def test_offset_beyond_retained_clamps_to_the_oldest_available(self):
        h = self.s.history(999, 2)
        self.assertEqual(h["offset"], 3)                  # clamped down to `total`
        self.assertEqual(h["rows"], [[0, "L0", []]])       # only the oldest row exists that far back

    def test_offset_within_range_is_used_unclamped(self):
        h = self.s.history(2, 5)
        self.assertEqual(h["offset"], 2)

    def test_zero_count_returns_nothing_but_still_reports_total_and_offset(self):
        h = self.s.history(2, 0)
        self.assertEqual(h["rows"], [])
        self.assertEqual(h["total"], 3)
        self.assertEqual(h["offset"], 2)


class TestScrollbackDoesNotTouchVersioning(unittest.TestCase):
    """The load-bearing guarantee: scrolling into history must be invisible to the `v`/`row_v`
    diff protocol -- see the module docstring's warning about a version-counter rewind freezing
    viewers forever. `history()` must never move that needle."""

    def test_v_and_row_v_are_unchanged_by_any_number_of_history_calls(self):
        s = Screen(cols=10, rows=3)
        for text in (b"L0\r\n", b"L1\r\n", b"L2\r\n", b"L3\r\n", b"L4\r\n"):
            s.feed(text)
        v_before = s.v
        row_v_before = list(s.row_v)
        for offset, count in [(0, 3), (1, 3), (2, 1), (999, 5), (-1, 3), (1, 0)]:
            s.history(offset, count)
        self.assertEqual(s.v, v_before)
        self.assertEqual(s.row_v, row_v_before)

    def test_live_snapshot_since_is_identical_whether_or_not_history_was_read_in_between(self):
        s = Screen(cols=10, rows=3)
        s.feed(b"L0\r\nL1\r\nL2\r\nL3\r\n")
        since = s.v
        s.feed(b"\x1b[3;1HZZ")               # one more live change, row 2 (0-based)
        snap_without = s.snapshot(since)

        s2 = Screen(cols=10, rows=3)
        s2.feed(b"L0\r\nL1\r\nL2\r\nL3\r\n")
        since2 = s2.v
        self.assertEqual(since, since2)
        s2.history(1, 3)                     # interleave a scrollback read -- must not matter
        s2.feed(b"\x1b[3;1HZZ")
        snap_with = s2.snapshot(since2)

        self.assertEqual(snap_without, snap_with)


class TestScrollbackAcrossResize(unittest.TestCase):
    def test_resize_does_not_corrupt_or_drop_history(self):
        s = Screen(cols=10, rows=3)
        for text in (b"L0\r\n", b"L1\r\n", b"L2\r\n", b"L3\r\n", b"L4\r\n"):
            s.feed(text)
        before = list(s.scrollback)
        s.resize(20, 6)
        self.assertEqual(list(s.scrollback), before)
        self.assertEqual(s.scrollback_len, 3)
        # still readable correctly after the resize
        h = s.history(1, 3)
        self.assertEqual(h["rows"], [[0, "L0", []], [1, "L1", []], [2, "L2", []]])


class TestScrollbackAcrossReset(unittest.TestCase):
    def test_ris_keeps_scrollback_real_xterm_behaviour(self):
        """`ESC c` (RIS) clears the visible grid and cursor state but real xterm does NOT
        discard terminal history -- see the module docstring's "Scrollback" section for why
        `_reset()` deliberately preserves `self.scrollback` alongside `v`/`pending_replies`."""
        s = Screen(cols=10, rows=3)
        for text in (b"K0\r\n", b"K1\r\n", b"K2\r\n", b"K3\r\n", b"K4\r\n"):
            s.feed(text)
        before = list(s.scrollback)
        self.assertGreater(len(before), 0)
        s.feed(b"\x1bc")                     # RIS
        self.assertEqual(list(s.scrollback), before)
        self.assertEqual(s.scrollback_len, len(before))
        # and the grid really was reset underneath it
        self.assertEqual(_txt(s, 0), "")


class TestScrollbackRealCapture(unittest.TestCase):
    """The same lesson TestRealCapturedStreams exists for: hand-written escape sequences pass
    hand-written tests. Feed a real captured zsh session through a screen too small to hold it
    and check the resulting scrollback against what a real terminal would retain."""

    def test_real_zsh_capture_scrolled_lines_land_in_history(self):
        s = Screen(cols=80, rows=2)          # small enough that the capture overflows it
        s.feed(_capture("vt_zsh.bin"))
        self.assertEqual(s.scrollback_len, 2)
        self.assertEqual([t for t, _ in s.scrollback],
                          ["$ echo XYZha beta gamma", "XYZha beta gamma"])
        # what's left on screen is exactly the tail the real fixture ends with
        self.assertEqual(_txt(s, 0), "$ exit")
        h = s.history(1, 2)
        self.assertEqual(h["total"], 2)
        self.assertEqual([r[1] for r in h["rows"]],
                          ["$ echo XYZha beta gamma", "XYZha beta gamma"])


class TestScrollbackRoute(unittest.TestCase):
    """GET /api/term/scrollback -- same guard/registration pattern as TestRoutes above."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)

    def test_route_is_registered(self):
        from bob import server
        self.assertIs(server.EXTRA_GET["/api/term/scrollback"], term_vt.term_scrollback)

    def test_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.term_scrollback(h, _Q("session=&tty=nope"))
        self.assertEqual(h.calls[-1][1], 404)

    def test_403s_when_terminal_disabled(self):
        config.TERMINAL = False
        h = _FakeHandler()
        term_vt.term_scrollback(h, _Q("session=&tty=whatever"))
        self.assertEqual(h.calls[-1][1], 403)

    def test_returns_history_for_a_known_tty(self):
        screen = Screen(cols=10, rows=3)
        for text in (b"L0\r\n", b"L1\r\n", b"L2\r\n", b"L3\r\n", b"L4\r\n"):
            screen.feed(text)
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1", screen=screen)
        h = _FakeHandler()
        term_vt.term_scrollback(h, _Q("session=&tty=p1&offset=1&rows=3"))
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(obj["total"], 3)
        self.assertEqual(obj["offset"], 1)
        self.assertEqual([r[1] for r in obj["rows"]], ["L0", "L1", "L2"])

    def test_missing_query_params_default_to_no_rows(self):
        screen = Screen(cols=10, rows=3)
        for text in (b"L0\r\n", b"L1\r\n", b"L2\r\n", b"L3\r\n", b"L4\r\n"):
            screen.feed(text)
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1", screen=screen)
        h = _FakeHandler()
        term_vt.term_scrollback(h, _Q("session=&tty=p1"))
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(obj["rows"], [])            # offset defaulted to 0

    def test_reads_a_finished_pty_without_404ing(self):
        """Unlike `keys`/`resize`, a finished PTY's history is still legitimately readable."""
        screen = Screen(cols=10, rows=3)
        screen.feed(b"L0\r\nL1\r\nL2\r\nL3\r\n")
        pt = term_vt.Pty(tid="p1", screen=screen)
        pt.done = True
        pt.ended = time.time()          # else _reap() (called by every route) drops it on sight
        term_vt.PTYS["p1"] = pt
        h = _FakeHandler()
        term_vt.term_scrollback(h, _Q("session=&tty=p1&offset=1&rows=3"))
        self.assertEqual(h.calls[-1][1], 200)


class TestInject(unittest.TestCase):
    """`term_vt.inject()` -- the inject-when-ready primitive. `term_vt._inject_write` (the sole
    place `inject()` writes to the pty) is monkeypatched to a recorder rather than patching
    `os.write` globally, so a stray reader thread from an unrelated real-PTY test elsewhere in
    the suite can never interleave into `self.writes` and flake this class.
    """

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()

        self._consts0 = (
            term_vt.INJECT_QUIET_WINDOW, term_vt.INJECT_MIN_WAIT, term_vt.INJECT_MAX_WAIT,
            term_vt.INJECT_POLL_INTERVAL, term_vt.INJECT_KEY_GAP, term_vt.INJECT_RESEND_DELAY,
        )
        # Scaled-down but structurally identical to production: same floor/ceiling/poll/resend
        # LOGIC, just fast enough that this class doesn't cost the suite real seconds.
        term_vt.INJECT_QUIET_WINDOW = 0.1
        term_vt.INJECT_MIN_WAIT = 0.0
        term_vt.INJECT_MAX_WAIT = 2.0
        term_vt.INJECT_POLL_INTERVAL = 0.02
        term_vt.INJECT_KEY_GAP = 0.01
        term_vt.INJECT_RESEND_DELAY = 0.05

        self._orig_inject_write = term_vt._inject_write
        self.writes = []

        def fake_inject_write(pt, data):
            self.writes.append(data)
            return True

        term_vt._inject_write = fake_inject_write

        self.pt = term_vt.Pty(tid="inj1", pid=0, fd=99, screen=Screen(cols=80, rows=24))
        self.pt.last_output = time.time() - 10   # already quiet, well past INJECT_QUIET_WINDOW
        term_vt.PTYS["inj1"] = self.pt

    def tearDown(self):
        term_vt._inject_write = self._orig_inject_write
        (term_vt.INJECT_QUIET_WINDOW, term_vt.INJECT_MIN_WAIT, term_vt.INJECT_MAX_WAIT,
         term_vt.INJECT_POLL_INTERVAL, term_vt.INJECT_KEY_GAP, term_vt.INJECT_RESEND_DELAY) = self._consts0
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)

    def test_inject_and_folder_serialize_and_reject_retired_fd(self):
        for folder in (False, True):
            with self.subTest(folder=folder):
                self.writes.clear()
                h = _FakeHandler()
                ready, done = threading.Event(), threading.Event()
                result = []

                def quiet(*args, **kwargs):
                    ready.set()
                    return True

                def run():
                    if folder:
                        result.append(term_vt._inject_argv(self.pt, ["echo", "x"]))
                    else:
                        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "x", "submit": False})
                    done.set()

                with mock.patch.object(term_vt, "_wait_for_quiescence", side_effect=quiet), \
                     mock.patch.object(term_vt, "_fg_pgid", return_value=self.pt.pid), \
                     mock.patch.object(term_vt.os, "tcgetpgrp", return_value=self.pt.pid):
                    self.pt.input_lock.acquire()
                    worker = threading.Thread(target=run)
                    worker.start()
                    try:
                        self.assertTrue(ready.wait(3))
                        self.assertFalse(done.wait(0.1), "writer bypassed the input lock")
                        self.assertEqual(self.writes, [])
                    finally:
                        self.pt.input_lock.release()
                        worker.join(3)
                    self.assertFalse(worker.is_alive())
                    self.assertTrue(self.writes)
                    self.writes.clear()
                    self.pt.fd = -1
                    try:
                        run()
                        self.assertEqual(self.writes, [], "retired pane received input")
                        if folder:
                            self.assertFalse(result[-1][0])
                        else:
                            self.assertFalse(h.calls[-1][0]["ok"])
                    finally:
                        self.pt.fd = 99

    def test_user_write_tracks_keystrokes_but_not_focus_reports(self):
        self.pt.last_key = 0
        with mock.patch.object(term_vt.os, 'write', side_effect=lambda fd, data: len(data)), \
             mock.patch.object(term_vt.time, 'time', return_value=123):
            self.assertTrue(term_vt._user_write(self.pt, b'x'))
            self.assertEqual(self.pt.last_key, 123)
        with mock.patch.object(term_vt.os, 'write', side_effect=lambda fd, data: len(data)), \
             mock.patch.object(term_vt.time, 'time', return_value=200):
            self.assertTrue(term_vt._user_write(self.pt, b'\x1b[I'))
            self.assertEqual(self.pt.last_key, 123)

    def test_inject_generation_change_blocks_enter(self):
        writes = []
        with mock.patch.object(term_vt, '_inject_write', self._orig_inject_write), \
             mock.patch.object(term_vt.os, 'write', side_effect=lambda fd, data: writes.append(bytes(data)) or len(data)):
            with term_vt._inject_guard(self.pt) as fd:
                self.assertEqual(fd, self.pt.fd)
                self.assertTrue(term_vt._inject_write(self.pt, b'hello'))
                with term_vt._LOCK:
                    self.pt.write_gen += 1
                self.assertFalse(term_vt._inject_write(self.pt, b'\r'))
        self.assertEqual(writes, [b'hello'])

    def test_inject_retarget_between_text_and_enter_is_refused(self):
        writes = []
        h = _FakeHandler()
        def retarget(_delay):
            with term_vt._LOCK:
                self.pt.write_gen += 1
        with mock.patch.object(term_vt, '_inject_write', self._orig_inject_write), \
             mock.patch.object(term_vt, '_wait_for_quiescence', return_value=True), \
             mock.patch.object(term_vt, '_foreground_is_claude', return_value=True), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=retarget), \
             mock.patch.object(term_vt.os, 'write', side_effect=lambda fd, data: writes.append(bytes(data)) or len(data)):
            term_vt.inject(h, None, {'session':'', 'tty':'inj1', 'text':'hello', 'require_claude':True})
        self.assertEqual(writes, [b'hello'])
        self.assertFalse(h.calls[-1][0]['ok'])

    def test_inject_keeps_descriptor_pinned_during_write(self):
        master, slave = os.openpty()
        self.pt.fd = master
        entered, proceed = threading.Event(), threading.Event()
        real_write = os.write
        h = _FakeHandler()
        def delayed_write(fd, data):
            if fd == master:
                entered.set()
                if not proceed.wait(3):
                    raise OSError("test timeout")
            return real_write(fd, data)
        worker = None
        try:
            with mock.patch.object(term_vt, "_inject_write", self._orig_inject_write), \
                 mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
                 mock.patch.object(term_vt, "INPUT_LOCK_WAIT", 0.05), \
                 mock.patch.object(term_vt.os, "write", side_effect=delayed_write):
                worker = threading.Thread(target=term_vt.inject, args=(
                    h, None, {"session": "", "tty": "inj1", "text": "x", "submit": False}))
                worker.start()
                self.assertTrue(entered.wait(3))
                self.pt.finish()
                self.assertEqual(self.pt.fd, -1)
                self.assertIn(master, self.pt.fd_parked)
                os.fstat(master)
                proceed.set()
                worker.join(3)
                self.assertFalse(worker.is_alive())
                self.assertNotIn(master, self.pt.fd_parked)
                with self.assertRaises(OSError):
                    os.fstat(master)
        finally:
            proceed.set()
            if worker:
                worker.join(3)
            if self.pt.fd >= 0:
                self.pt.finish()
            os.close(slave)

    def test_route_registered(self):
        from bob import server
        self.assertIs(server.EXTRA_POST["/api/term/inject"], term_vt.inject)

    def test_inject_into_quiet_pty_sends_text_then_cr_as_separate_writes(self):
        """THE load-bearing one: text and the submitting CR must arrive as two distinct
        `os.write` calls, never concatenated into one -- see `inject()`'s own docstring for why."""
        calls = []

        def fake_write(pt, data):
            calls.append(data)
            if data == b"\r":
                # Simulate the child's response to a real Enter: a fresh prompt line. Must
                # actually paint a character (not just CR/LF) -- Screen only bumps `v` on a
                # dirtied row, and bare cursor movement with nothing drawn never dirties one.
                pt.screen.feed(b"\r\n$ ")
            return True

        term_vt._inject_write = fake_write
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "echo hi"})
        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)
        self.assertEqual(calls, [b"echo hi", b"\r"])
        self.assertEqual(obj["cr_attempts"], 1)
        self.assertTrue(obj["submitted"])

    def test_inject_while_output_streaming_waits_then_sends_once_quiet(self):
        """Do not write while body rows change; write once after they become quiet."""
        term_vt.INJECT_MAX_WAIT = 20.0
        busy = threading.Event()
        busy.set()
        reads = []
        real_version = term_vt._body_rows_version
        version = [0]

        def body_version(pt):
            if pt is self.pt and busy.is_set():
                version[0] += 1
                with pt.lock:
                    pt.last_output = time.time()
                    pt.screen.feed(("\x1b[1;1Hbusy %d" % version[0]).encode())
                reads.append(time.monotonic())
            return real_version(pt)

        h = _FakeHandler()
        with mock.patch.object(term_vt, "_body_rows_version", side_effect=body_version):
            worker = threading.Thread(target=term_vt.inject, args=(
                h, None, {"session": "", "tty": "inj1", "text": "x", "submit": False}), daemon=True)
            worker.start()
            try:
                self.assertTrue(_wait_for(lambda: (len(reads) >= 2 and reads[-1] - reads[0] >= 0.3)
                                          or not worker.is_alive(), 10), "inject never observed streaming")
                self.assertGreaterEqual(len(reads), 2, "inject never observed streaming")
                self.assertGreaterEqual(reads[-1] - reads[0], 0.3)
                self.assertTrue(worker.is_alive(), "inject returned while the PTY was still busy")
                self.assertEqual(self.writes, [], "inject wrote while the PTY was still busy")
            finally:
                busy.clear()
                worker.join(15)
            self.assertFalse(worker.is_alive(), "inject did not finish after the PTY became quiet")

        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)
        self.assertEqual(self.writes, [b"x"])

    def test_inject_overall_timeout_returns_cleanly_instead_of_hanging(self):
        """A PTY that never goes quiet within INJECT_MAX_WAIT must not hang the calling thread --
        `inject()` must return a clean {"ok": false, ...} well inside a bounded time."""
        term_vt.INJECT_QUIET_WINDOW = 5.0    # unreachable within the ceiling below
        term_vt.INJECT_MAX_WAIT = 0.2
        term_vt.INJECT_MIN_WAIT = 0.0
        self.pt.last_output = time.time()    # "active" for the whole wait

        start = time.time()
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "x"})
        elapsed = time.time() - start

        obj, code = h.calls[-1]
        self.assertFalse(obj["ok"])
        self.assertIn("reason", obj)
        self.assertLess(elapsed, 1.0, "inject() blocked far longer than INJECT_MAX_WAIT")
        self.assertEqual(self.writes, [])    # never wrote anything into the still-busy pty

    def test_inject_submit_false_sends_text_and_no_cr(self):
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "echo hi", "submit": False})
        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)
        self.assertEqual(self.writes, [b"echo hi"])
        self.assertEqual(obj["cr_attempts"], 0)

    def test_inject_clear_first_sends_ctrl_e_then_ctrl_u_before_text(self):
        h = _FakeHandler()
        term_vt.inject(h, None,
                        {"session": "", "tty": "inj1", "text": "hi", "submit": False, "clear_first": True})
        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)
        self.assertEqual(self.writes, [b"\x05", b"\x15", b"hi"])

    def test_inject_resends_cr_up_to_the_cap_when_never_confirmed(self):
        """The recorder fake never mutates `screen.v`, so every CR looks unconfirmed -- inject()
        must give up after exactly INJECT_RESEND_MAX_ATTEMPTS, not loop forever."""
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "echo hi"})
        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)
        self.assertEqual(obj["cr_attempts"], term_vt.INJECT_RESEND_MAX_ATTEMPTS)
        self.assertFalse(obj["submitted"])
        self.assertEqual(self.writes, [b"echo hi"] + [b"\r"] * term_vt.INJECT_RESEND_MAX_ATTEMPTS)

    def test_inject_bracket_wraps_multiline_text(self):
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "line1\nline2", "submit": False})
        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)
        self.assertEqual(self.writes, [b"\x1b[200~line1\nline2\x1b[201~"])

    def test_inject_403s_when_terminal_disabled(self):
        config.TERMINAL = False
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1", "text": "x"})
        self.assertEqual(h.calls[-1][1], 403)
        self.assertFalse(term_gate.allowed())
        self.assertEqual(self.writes, [])

    def test_inject_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "nope", "text": "x"})
        self.assertEqual(h.calls[-1][1], 404)

    def test_inject_400s_a_non_dict_body(self):
        h = _FakeHandler()
        term_vt.inject(h, None, "not a dict")
        self.assertEqual(h.calls[-1][1], 400)

    def test_inject_400s_missing_text(self):
        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": "inj1"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("text", obj["error"])


class TestInjectEndToEnd(unittest.TestCase):
    """Real pty.fork() + a real `/bin/sh` + the real, unmocked `inject()` route -- the same kind
    of feasibility proof `TestSpawnAndScreen.test_spawn_feed_keys_snapshot_shows_the_echo` is for
    `keys()`. `/bin/sh` (not the login shell) so this doesn't pay the ~75s pyenv-lock startup
    tax the login shell carries on this machine."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._consts0 = (
            term_vt.INJECT_QUIET_WINDOW, term_vt.INJECT_MIN_WAIT, term_vt.INJECT_MAX_WAIT,
            term_vt.INJECT_RESEND_DELAY,
        )
        # Real quiescence detection against a real shell, just with a shorter window/ceiling than
        # production so this one test doesn't cost the suite multiple seconds.
        term_vt.INJECT_QUIET_WINDOW = 0.3
        term_vt.INJECT_MIN_WAIT = 0.1
        term_vt.INJECT_MAX_WAIT = 5.0
        term_vt.INJECT_RESEND_DELAY = 0.3
        self._pt = None

    def tearDown(self):
        (term_vt.INJECT_QUIET_WINDOW, term_vt.INJECT_MIN_WAIT, term_vt.INJECT_MAX_WAIT,
         term_vt.INJECT_RESEND_DELAY) = self._consts0
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        if self._pt is not None:
            self._pt.kill()
            _drain(self._pt, 5)
            term_vt.PTYS.pop(self._pt.id, None)

    def test_inject_echo_into_a_real_shell_end_to_end(self):
        pt = term_vt.spawn(os.getcwd(), ["/bin/sh"], 80, 24)
        self._pt = pt
        term_vt.PTYS[pt.id] = pt

        h = _FakeHandler()
        term_vt.inject(h, None, {"session": "", "tty": pt.id, "text": "echo INJECT-OK", "submit": True})
        obj, code = h.calls[-1]
        self.assertTrue(obj["ok"], obj)

        def seen():
            with pt.lock:
                snap = pt.screen.snapshot(-1)
            return any("INJECT-OK" in r[1] for r in snap["rows"])

        self.assertTrue(_wait_for(seen, 10), "INJECT-OK never showed up in the Screen snapshot")

        with pt.lock:
            snap = pt.screen.snapshot(-1)
        matching = [r[1] for r in snap["rows"] if "INJECT-OK" in r[1]]
        print("\n[end-to-end] inject() route result: %r" % obj)
        print("[end-to-end] matching snapshot row(s): %r" % matching)
        self.assertTrue(matching)


# ============================================================================================
# BOB_TERM_RENDERER: the second, switchable xterm.js raw-byte path -- see the big comment
# above term_vt.raw_stream() for the full rationale (a deliberate exception to conventions rule
# 4). Covers: the config default/fallback, the server-owned "which renderer" reporting (open_pty's
# response + the dedicated GET route), the raw byte tee itself (real PTY -> real bytes on the
# wire), and the vendored static assets being served.
# ============================================================================================

class TestTermRendererConfigDefault(unittest.TestCase):
    """config.TERM_RENDERER's actual env-parsing/fallback logic -- NOT covered by the other
    classes below, which (like every other terminal test in this file) monkeypatch
    config.TERM_RENDERER directly rather than exercising os.environ.

    Execs config.py's SOURCE into a throwaway namespace per case (same idiom as
    test_max_terms_env_parsing_and_clamp). It must NOT importlib.reload(config): a reload
    re-runs the module body in place, which resets CONFIG_FILE and every other app-owned path
    to the package dir and clobbers the hermetic redirects tests/__init__.py installed -- every
    later test in the same process (the selfcheck's single-process discover) would then read
    the real bob/config.json, key included."""

    def setUp(self):
        with open(config.__file__, encoding="utf-8") as fh:
            self._src = compile(fh.read(), config.__file__, "exec")

    def _renderer_with(self, value):
        env = {k: v for k, v in os.environ.items()
               if k not in ("BOB_TERM_RENDERER", "TRACKER_TERM_RENDERER")}
        if value is not None:
            env["BOB_TERM_RENDERER"] = value
        ns = {"__file__": config.__file__}      # config.py resolves paths relative to itself
        with mock.patch.dict(os.environ, env, clear=True):
            exec(self._src, ns)
        return ns["TERM_RENDERER"]

    def test_default_is_xterm_when_unset(self):
        self.assertEqual(self._renderer_with(None), "xterm")

    def test_xterm_is_honoured(self):
        self.assertEqual(self._renderer_with("xterm"), "xterm")

    def test_grid_is_honoured_explicitly(self):
        self.assertEqual(self._renderer_with("grid"), "grid")

    def test_garbage_value_falls_back_to_grid_not_the_new_default(self):
        # Deliberate: an unrecognised value is user/env error, not a preference, so it falls back
        # to the SAFER renderer ("grid" -- repaint on reconnect, server-backed scrollback,
        # mid-session notices) rather than mirroring the new "xterm" default. See the comment
        # above config.TERM_RENDERER for the reasoning.
        self.assertEqual(self._renderer_with("nonsense"), "grid")


class TestRendererIsServerOwned(unittest.TestCase):
    """The client is TOLD the renderer, never asked (conventions rule 5) -- open_pty()'s response
    carries it, and GET /api/term/renderer serves the same value standalone (for a reconnecting
    ?tty= tab that never calls open_pty() again). Both routes read config.TERM_RENDERER live, so
    monkeypatching it here (exactly like every other test in this file monkeypatches
    config.TERMINAL/config.AUTH) is the direct, correct way to prove that -- see
    TestTermRendererConfigDefault above for the env-var half of the contract."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        self._renderer0 = config.TERM_RENDERER
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        self._session_cwd0 = term_gate.session_cwd
        term_gate.session_cwd = lambda sid: os.getcwd()

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        config.TERM_RENDERER = self._renderer0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_gate.session_cwd = self._session_cwd0

    def test_renderer_route_is_registered(self):
        from bob import server
        self.assertIs(server.EXTRA_GET["/api/term/renderer"], term_vt.renderer_info)

    def test_renderer_route_defaults_to_grid(self):
        config.TERM_RENDERER = "grid"
        h = _FakeHandler()
        term_vt.renderer_info(h, None)
        self.assertEqual(h.calls[-1], ({"renderer": "grid"}, 200))

    def test_renderer_route_reports_xterm_when_configured(self):
        config.TERM_RENDERER = "xterm"
        h = _FakeHandler()
        term_vt.renderer_info(h, None)
        self.assertEqual(h.calls[-1], ({"renderer": "xterm"}, 200))

    def test_renderer_route_403s_when_terminal_disabled(self):
        config.TERMINAL = False
        h = _FakeHandler()
        term_vt.renderer_info(h, None)
        self.assertEqual(h.calls[-1][1], 403)

    def test_open_pty_response_carries_the_current_renderer(self):
        config.TERM_RENDERER = "xterm"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x", "cols": 80, "rows": 24, "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 200)
        self.assertEqual(obj.get("renderer"), "xterm")
        self.assertIn("tty", obj)
        term_vt.PTYS[obj["tty"]].kill()

    def test_open_pty_response_defaults_to_grid(self):
        config.TERM_RENDERER = "grid"
        h = _FakeHandler()
        term_vt.open_pty(h, None, {"session": "x", "cols": 80, "rows": 24, "mode": "cwd"})
        obj, code = h.calls[-1]
        self.assertEqual(obj.get("renderer"), "grid")
        term_vt.PTYS[obj["tty"]].kill()


class TestScreenSerialize(unittest.TestCase):
    def assert_roundtrip(self, source, replay=1000, suffix=b""):
        before = (source.v, list(source.row_v))
        data = source.serialize(replay)
        self.assertEqual(before, (source.v, list(source.row_v)))
        copy = Screen(source.cols, source.rows)
        copy.feed(data)
        if suffix:
            source.feed(suffix)
            copy.feed(suffix)
        for key in ("primary", "alt_grid", "alt", "cur_r", "cur_c", "pending_wrap",
                    "scroll_top", "scroll_bot", "origin_mode", "autowrap", "cursor_visible",
                    "_mouse_1000", "_mouse_1002", "_mouse_1003", "mouse_sgr", "focus_events",
                    "bracketed_paste", "app_cursor", "app_keypad", "_cur_code", "_saves"):
            self.assertEqual(getattr(copy, key), getattr(source, key), key)
        self.assertEqual(list(copy.scrollback), list(source.scrollback)[-replay:] if replay else [])

    def test_primary_history_modes_and_pending_wrap(self):
        s = Screen(10, 4)
        s.feed(b"one\r\ntwo\r\nthree\r\nfour\r\nfive\r\n\x1b[31m1234567890")
        s.feed(b"\x1b[?1;1000;1002;1003;1004;1006;2004h\x1b=")
        self.assert_roundtrip(s)

    def test_alternate_saves_scroll_region_and_origin(self):
        s = Screen(16, 5)
        s.feed(b"primary\x1b[2;4r\x1b[?6h\x1b[2;4H\x1b[31m\x1b[?1049h")
        s.feed(b"\x1b[1;1Halternate\x1b[32m\x1b7\x1b[?25l")
        self.assert_roundtrip(s)

    def test_pending_wrap_is_restored_before_future_text(self):
        s = Screen(5, 3)
        s.feed(b"12345")
        self.assertTrue(s.pending_wrap)
        self.assert_roundtrip(s, suffix=b"X")

    def test_partial_escape_and_utf8_continue(self):
        for partial, suffix in ((b"\x1b[3", b"1mred"), (b"\xe2\x82", b"\xac!")):
            with self.subTest(partial=partial):
                s = Screen(12, 3)
                s.feed(b"start" + partial)
                self.assert_roundtrip(s, suffix=suffix)

    def test_replays_only_requested_history(self):
        s = Screen(8, 3)
        for n in range(10):
            s.feed((str(n) + "\r\n").encode())
        self.assert_roundtrip(s, replay=2)

    def test_real_capture_roundtrips_across_split_feeds(self):
        for name in ("vt_zsh.bin", "vt_vim.bin", "vt_tput.bin"):
            data = _capture(name)
            with self.subTest(capture=name):
                s = Screen(80, 24)
                points = (len(data) // 4, len(data) // 2, 3 * len(data) // 4)
                start = 0
                for end in (*points, len(data)):
                    s.feed(data[start:end])
                    start = end
                self.assert_roundtrip(s)


class TestRawStreamRoute(unittest.TestCase):
    """GET /api/term/raw -- the xterm.js raw-byte counterpart to screen_stream(). Reuses PTYS,
    _LOCK, _STREAMS/MAX_STREAMS and the per-Pty viewers refcount exactly like screen_stream() --
    these tests pin that sharing, not a second accounting system."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def test_bootstrap_and_live_bytes_are_atomic(self):
        pt = term_vt.Pty(tid="bootstrap", screen=Screen(cols=10, rows=3))
        term_vt.PTYS[pt.id] = pt
        pt.screen.feed(b"before")
        seen = []
        def capture(handler, current, q):
            with current.lock:
                current.screen.feed(b"after")
                term_vt._tee_raw(current, b"after")
            seen.extend([q.get_nowait(), q.get_nowait(), q.get_nowait()])
        with mock.patch.object(term_vt, "_raw_stream_body", side_effect=capture):
            term_vt.raw_stream(_FakeHandler(), _Q("session=&tty=bootstrap"))
        self.assertEqual(seen[0], ("size", 10, 3))
        self.assertEqual(seen[2], b"after")
        view = Screen(10, 3)
        view.feed(seen[1] + seen[2])
        self.assertEqual(view.primary, pt.screen.primary)
        self.assertEqual(pt.raw_queues, [])

    def test_serialize_failure_still_delivers_size_and_live_bytes(self):
        pt = term_vt.Pty(tid="fallback", screen=Screen(cols=10, rows=3))
        term_vt.PTYS[pt.id] = pt
        seen = []
        def capture(handler, current, q):
            with current.lock:
                term_vt._tee_raw(current, b"live")
            seen.extend([q.get_nowait(), q.get_nowait()])
        with mock.patch.object(Screen, "serialize", side_effect=ValueError), \
             mock.patch.object(term_vt, "_raw_stream_body", side_effect=capture):
            term_vt.raw_stream(_FakeHandler(), _Q("session=&tty=fallback"))
        self.assertEqual(seen, [("size", 10, 3), b"live"])

    def test_size_frame_precedes_bootstrap_on_wire(self):
        pt = term_vt.Pty(tid="wire", screen=Screen(cols=80, rows=24))
        pt.screen.feed(b"existing")
        pt.done = True
        term_vt.PTYS[pt.id] = pt
        frames = []
        h = _StreamHandler()
        try:
            with mock.patch.object(term_vt, "_reap"), \
                 mock.patch.object(term_vt, "_write", side_effect=lambda handler, frame: frames.append(frame) or True), \
                 mock.patch.object(term_vt, "_peer_gone", return_value=False):
                term_vt.raw_stream(h, _Q("session=&tty=wire"))
        finally:
            h.close_peer()
            h.close()
        self.assertTrue(frames[0].startswith('event: size\ndata: '))
        size = json.loads(frames[0].splitlines()[1][6:])
        self.assertEqual(size, {"cols": 80, "rows": 24})
        self.assertIn(b"existing", base64.b64decode(frames[1].splitlines()[0][6:]))

    def test_resize_holds_lock_and_emits_only_changed_size(self):
        pt = term_vt.Pty(tid="resize", screen=Screen(cols=80, rows=24))
        pt.fd = 42
        term_vt.PTYS[pt.id] = pt
        q = queue.Queue()
        pt.raw_queues.append(q)
        locked = []
        try:
            with mock.patch.object(term_vt, "_reap"), \
                 mock.patch.object(term_vt, "_set_winsize", side_effect=lambda *a: locked.append(pt.lock.locked())):
                term_vt.resize_pty(_FakeHandler(), None, {"session": "", "tty": pt.id, "cols": 90, "rows": 30})
                term_vt.resize_pty(_FakeHandler(), None, {"session": "", "tty": pt.id, "cols": 90, "rows": 30})
            self.assertEqual(locked, [True, True])
            self.assertEqual(q.get_nowait(), ("size", 90, 30))
            self.assertTrue(q.empty())
        finally:
            pt.fd = -1

    def test_route_is_registered(self):
        from bob import server
        self.assertIs(server.EXTRA_GET["/api/term/raw"], term_vt.raw_stream)

    def test_403s_when_terminal_disabled(self):
        config.TERMINAL = False
        h = _FakeHandler()
        term_vt.raw_stream(h, _Q("session=&tty=nope"))
        self.assertEqual(h.calls[-1][1], 403)

    def test_404s_an_unknown_tty(self):
        h = _FakeHandler()
        term_vt.raw_stream(h, _Q("session=&tty=nope"))
        self.assertEqual(h.calls[-1][1], 404)
        self.assertEqual(term_vt._STREAMS, 0)

    def test_429s_past_max_streams(self):
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1")
        term_vt._STREAMS = term_vt.MAX_STREAMS
        h = _FakeHandler()
        term_vt.raw_stream(h, _Q("session=&tty=p1"))
        obj, code = h.calls[-1]
        self.assertEqual(code, 429)
        self.assertEqual(term_vt.PTYS["p1"].viewers, 0)

    def test_shares_the_stream_budget_with_screen_stream(self):
        """A raw viewer and a grid viewer draw from the SAME `_STREAMS` counter -- proving there
        is no separate, unbounded accounting system for the new path."""
        term_vt.PTYS["p1"] = term_vt.Pty(tid="p1")
        term_vt.PTYS["p1"].screen = Screen(cols=10, rows=2)
        term_vt._STREAMS = term_vt.MAX_STREAMS - 1
        h_grid = _StreamHandler()
        t = threading.Thread(target=term_vt.screen_stream, args=(h_grid, _Q("session=&tty=p1")))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: term_vt._STREAMS == term_vt.MAX_STREAMS, 5))
            h_raw = _FakeHandler()
            term_vt.raw_stream(h_raw, _Q("session=&tty=p1"))   # the shared budget is already exhausted
            self.assertEqual(h_raw.calls[-1][1], 429)
        finally:
            h_grid.close_peer()
            t.join(5)
            h_grid.close()
        term_vt.PTYS["p1"].kill()

    def test_raw_bytes_tee_from_a_real_pty_to_the_sse_wire(self):
        """The load-bearing one: a real shell, real keystrokes through keys(), and the exact raw
        bytes showing up base64-framed on the /api/term/raw SSE connection -- proving the tee in
        _reader() actually delivers, not just that the route accepts a connection."""
        shell = os.environ.get("SHELL", "/bin/bash")
        pt = term_vt.spawn(os.getcwd(), [shell, "-l"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            payload = base64.b64encode(b"echo raw-tee-ok\n").decode()
            hk = _FakeHandler()
            term_vt.keys(hk, None, {"session": "", "tty": pt.id, "data": payload})

            h.peer.settimeout(10)
            seen = b""
            deadline = time.time() + 10
            while b"raw-tee-ok" not in seen and time.time() < deadline:
                try:
                    chunk = h.peer.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
            self.assertIn(b"data: ", seen, "no SSE frame arrived at all")
            frames = [ln[len(b"data: "):] for ln in seen.split(b"\n\n") if ln.startswith(b"data: ")]
            decoded = b""
            for f in frames:
                try:
                    decoded += base64.b64decode(f, validate=True)
                except Exception:
                    pass   # a partial trailing frame cut off mid-recv() -- ignore, not a real one
            self.assertIn(b"raw-tee-ok", decoded,
                          "the raw byte tee did not deliver the real PTY output")
        finally:
            h.close_peer()
            t.join(5)
            h.close()
            pt.kill()
            _drain(pt, 5)

    def test_viewer_leaving_removes_its_queue_but_the_pty_survives(self):
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            self.assertTrue(_wait_for(lambda: len(pt.raw_queues) == 1, 5))
            h.close_peer()
            t.join(5)
            self.assertTrue(_wait_for(lambda: pt.viewers == 0, 5))
            self.assertTrue(_wait_for(lambda: len(pt.raw_queues) == 0, 5))
            time.sleep(0.3)
            self.assertFalse(pt.done, "the PTY must survive its last raw viewer leaving")
        finally:
            h.close()
            pt.kill()
            _drain(pt, 5)


class TestNoticeReachesRawViewer(unittest.TestCase):
    """End-to-end proof that `_feed_note` closes the asymmetry documented in its own docstring: a
    `raw_stream()`/xterm.js viewer now sees the SAME note text a `screen_stream()`/grid viewer
    does, over the real SSE wire, through the real `raw_stream()` route -- not just at the
    `pt.raw_queues` unit level TestFeedNote already covers. Mirrors TestRawStreamRoute's own
    `test_raw_bytes_tee_from_a_real_pty_to_the_sse_wire` (real spawned shell, real /api/term/raw
    connection)."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def test_a_note_fired_after_attach_reaches_the_raw_viewer(self):
        shell = os.environ.get("SHELL", "/bin/bash")
        pt = term_vt.spawn(os.getcwd(), [shell, "-l"], 80, 24)
        term_vt.PTYS[pt.id] = pt
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: len(pt.raw_queues) == 1, 5))
            term_vt._feed_note(pt, "raw viewer note test")

            h.peer.settimeout(10)
            seen, decoded = b"", []
            deadline = time.time() + 10
            note = b"\r\nraw viewer note test\r\n"
            while note not in decoded and time.time() < deadline:
                try:
                    chunk = h.peer.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
                decoded = []
                for frame in seen.split(b"\n\n")[:-1]:
                    if frame.startswith(b"data: "):
                        decoded.append(base64.b64decode(frame[6:], validate=True))
            self.assertTrue(decoded and decoded[0].startswith(b"\x1bc"),
                            "the first bytes bootstrap the screen")
            self.assertIn(note, decoded, "live note bytes must follow the bootstrap unchanged")
        finally:
            h.close_peer()
            t.join(5)
            h.close()
            pt.kill()
            _drain(pt, 5)

    def test_a_raw_viewer_attaching_after_the_notice_now_gets_it_as_a_named_event(self):
        """POLICY REVERSAL, deliberate: this test used to be named
        `test_a_raw_viewer_attaching_after_the_notice_does_not_get_it_retroactively` and PINNED
        the opposite of what it asserts below -- it asserted `assertNotIn` on the notice text,
        with a comment calling the gap "a REAL, INTENDED behavioural difference ... Pinned here,
        not papered over." That invariant is now REVERSED on purpose, not papered over a second
        time: `raw_stream()`'s "KNOWN GAP" was about raw PTY BYTES having no scrollback (`Screen`
        retains the interpreted grid for a fresh `since=-1` repaint; the raw byte tee never did,
        and still doesn't -- that part is unchanged). But `Pty.notices` was never part of that
        byte tee -- it is retained independently (see `Pty.add_notice`/`_feed_note`) -- so there
        was never an inherent reason a raw/xterm viewer couldn't also replay it. `_raw_stream_body`
        now does exactly that: it walks `pt.notices` against its own per-viewer `since_notice`
        cursor on every loop tick and replays anything unseen, INCLUDING a notice that fired
        before this viewer ever attached, as a named `event: notice\\ndata: <json>\\n\\n` SSE
        frame on the SAME `/api/term/raw` connection (see that function's docstring for why the
        event must be NAMED: an unnamed frame would be run through the client's `_b64ToBytes()`
        and written into xterm.js as garbage). This test is now the PIN for that new behaviour."""
        pt = term_vt.Pty(tid="rawlate1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        term_vt._feed_note(pt, "fired before any raw viewer attached")

        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            h.peer.settimeout(10)
            seen = b""
            deadline = time.time() + 10
            while b"event: notice" not in seen and time.time() < deadline:
                try:
                    chunk = h.peer.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
            self.assertIn(b"event: notice", seen,
                          "a late raw viewer must now receive a notice queued before it attached "
                          "-- as a NAMED event frame")
            frames = seen.split(b"\n\n")
            notice_frames = [f for f in frames if f.startswith(b"event: notice")]
            self.assertTrue(notice_frames, "no event: notice frame found in: %r" % seen)
            data_line = next(ln for ln in notice_frames[0].split(b"\n") if ln.startswith(b"data: "))
            payload = json.loads(data_line[len(b"data: "):])
            self.assertEqual(payload["text"], "fired before any raw viewer attached")
            self.assertIn("seq", payload)
        finally:
            h.close_peer()
            t.join(5)
            h.close()
            pt.kill()
            _drain(pt, 5)


class TestRawStreamNoticeEventDelivery(unittest.TestCase):
    """Further coverage of the gap closed above (see `TestNoticeReachesRawViewer.
    test_a_raw_viewer_attaching_after_the_notice_now_gets_it_as_a_named_event`, the inverted pin):
    the wire-format safety property (never a bare `data:` frame), multi-viewer fan-out, live
    delivery, non-duplication across loop ticks, the finished-pty replay trap, and a regression
    guard that the grid path's own wire format did not move."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    @staticmethod
    def _open_raw(pt):
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        return h, t

    @staticmethod
    def _recv_until(h, marker, timeout=10):
        h.peer.settimeout(timeout)
        seen = b""
        deadline = time.time() + timeout
        while marker not in seen and time.time() < deadline:
            try:
                chunk = h.peer.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            seen += chunk
        return seen

    def test_notice_json_never_arrives_as_a_bare_unnamed_data_frame(self):
        """Guards the exact client-side failure mode: `EventSource.onmessage` fires for every
        UNNAMED `data:` frame and runs it through `_b64ToBytes()`, writing the result straight
        into xterm.js as terminal bytes. If a notice's JSON payload were ever sent as a bare
        `data:` frame instead of inside a NAMED `event: notice` frame, that JSON (`{`, `"`, `:`)
        would fail to base64-decode and land as garbage on screen. So every bare `data:` frame on
        this connection -- one NOT immediately preceded by an `event:` line -- must always be
        valid base64 (the genuine byte tee), never raw JSON."""
        pt = term_vt.Pty(tid="rawbare1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        term_vt._feed_note(pt, "must not leak as a bare data frame")
        h, t = self._open_raw(pt)
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            seen = self._recv_until(h, b"event: notice")
            self.assertIn(b"event: notice", seen, "notice event never arrived")
            for block in seen.split(b"\n\n"):
                if not block.strip() or block.startswith(b"event: notice") or block.startswith(b": "):
                    continue
                if block.startswith(b"data: "):
                    payload = block[len(b"data: "):]
                    try:
                        base64.b64decode(payload, validate=True)
                    except Exception:
                        self.fail("a bare data: frame carried non-base64 content -- looks like "
                                  "raw JSON leaked onto the unnamed-event channel: %r" % payload)
        finally:
            h.close_peer(); t.join(5); h.close()
            pt.kill(); _drain(pt, 5)

    def test_two_independent_raw_viewers_each_receive_the_notice(self):
        """Per-viewer `since_notice` cursor -- mirrors _screen_stream_body's own guarantee that
        one viewer consuming a notice can never starve another attached to the same Pty."""
        pt = term_vt.Pty(tid="rawtwo1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        ha, ta = self._open_raw(pt)
        hb, tb = self._open_raw(pt)
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 2, 5))
            term_vt._feed_note(pt, "for both raw viewers")
            for h in (ha, hb):
                seen = self._recv_until(h, b"event: notice")
                self.assertIn(b"event: notice", seen)
                self.assertIn(b"for both raw viewers", seen)
        finally:
            ha.close_peer(); ta.join(5); ha.close()
            hb.close_peer(); tb.join(5); hb.close()
            pt.kill(); _drain(pt, 5)

    def test_a_notice_fired_while_attached_is_delivered_live(self):
        pt = term_vt.Pty(tid="rawlive1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        h, t = self._open_raw(pt)
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            term_vt._feed_note(pt, "fired live while attached")
            seen = self._recv_until(h, b"event: notice")
            self.assertIn(b"event: notice", seen)
            self.assertIn(b"fired live while attached", seen)
        finally:
            h.close_peer(); t.join(5); h.close()
            pt.kill(); _drain(pt, 5)

    def test_the_same_notice_is_not_resent_on_a_later_loop_tick(self):
        """The per-viewer cursor must ADVANCE once a notice is sent, or the 0.2s-tick loop would
        re-deliver the same entry on every subsequent iteration."""
        pt = term_vt.Pty(tid="rawonce1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        h, t = self._open_raw(pt)
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            term_vt._feed_note(pt, "sent exactly once")
            seen = self._recv_until(h, b"event: notice")
            self.assertEqual(seen.count(b"event: notice"), 1)
            # several more 0.2s ticks elapse here -- a re-send would show up as a second frame
            h.peer.settimeout(1.0)
            try:
                more = h.peer.recv(65536)
            except OSError:
                more = b""
            self.assertNotIn(b"event: notice", more,
                              "the same seq must never be re-sent once the cursor has advanced")
        finally:
            h.close_peer(); t.join(5); h.close()
            pt.kill(); _drain(pt, 5)

    def test_a_finished_pty_with_queued_notices_still_replays_them(self):
        """Trap 1 from the design pass: notices must be checked BEFORE the `pt.done` branch in
        `_raw_stream_body`, or a viewer attaching to an already-finished pty -- an immediately
        empty byte queue -- would return before ever getting a chance to replay them."""
        pt = term_vt.Pty(tid="rawdone1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        term_vt._feed_note(pt, "queued, then the pty finished")
        pt.done, pt.ended = True, time.time()   # what finish() leaves behind -- ended=0.0 (the
                                                 # __init__ default) would look like it finished
                                                 # 600s+ ago and get dropped by _reap() before the
                                                 # raw_stream() route ever sees it (see _reap()'s
                                                 # `t.ended < cut` check)
        h, t = self._open_raw(pt)
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            seen = self._recv_until(h, b"event: notice")
            self.assertIn(b"event: notice", seen,
                          "a finished pty must still replay a queued notice before the stream "
                          "ends")
            self.assertIn(b"queued, then the pty finished", seen)
        finally:
            h.close_peer(); t.join(5); h.close()
            pt.kill(); _drain(pt, 5)

    def test_screen_stream_wire_format_is_unchanged_by_this(self):
        """Regression guard: closing the raw-stream gap must not leak into the grid path, whose
        wire format is FIXED (see `_screen_stream_body`'s own docstring) -- `EventSource.
        onmessage` only fires for UNNAMED frames, so any `event:` line on this connection would go
        silently unseen by the real client. The grid path keeps delivering a notice via the
        existing `notices` JSON key, never as a named event."""
        pt = term_vt.Pty(tid="screenreg1", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.screen_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            term_vt._feed_note(pt, "still delivered via the notices key, not a named event")
            marker = b"still delivered via the notices key"
            h.peer.settimeout(5)
            seen = b""
            deadline = time.time() + 5
            while marker not in seen and time.time() < deadline:
                try:
                    chunk = h.peer.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
            self.assertNotIn(b"event:", seen,
                              "the grid /api/term/screen wire format must never carry a named "
                              "event frame")
            frames = seen.split(b"\n\n")
            target = next(f for f in frames if marker in f)
            frame = json.loads(target.split(b"data: ", 1)[1])
            self.assertIn("still delivered via the notices key, not a named event",
                           [n["text"] for n in frame.get("notices", [])])
        finally:
            h.close_peer(); t.join(5); h.close()
            pt.kill(); _drain(pt, 5)


class TestRawQueueOverflow(unittest.TestCase):
    """RAW_QUEUE_MAXLEN's drop-oldest overflow policy -- a slow/stalled raw viewer must not grow
    its queue without bound, and must not block _reader()'s single write-side thread either."""

    def test_full_queue_drops_the_oldest_chunk_not_the_newest(self):
        pt = term_vt.Pty(tid="ovf1")
        pt.screen = Screen(cols=10, rows=2)
        q = queue.Queue(maxsize=3)
        pt.raw_queues.append(q)
        for i in range(5):
            chunk = ("%d" % i).encode()
            try:
                q.put_nowait(chunk)
            except Exception:
                try:
                    q.get_nowait()
                except Exception:
                    pass
                q.put_nowait(chunk)
        drained = []
        while True:
            try:
                drained.append(q.get_nowait())
            except Exception:
                break
        self.assertEqual(drained, [b"2", b"3", b"4"])   # 0 and 1 were dropped, newest kept


class TestVendoredXtermAssets(unittest.TestCase):
    """The vendored xterm.js/css/addon-fit.js static files -- served plain (not inlined into the
    baked page, see the route's own docstring for why), lazily fetched only by the client's
    _loadXtermAssets() the first time the xterm renderer is actually used."""

    def test_routes_are_registered(self):
        from bob import server
        for path in ("/vendor/xterm.js", "/vendor/xterm.css", "/vendor/addon-fit.js"):
            self.assertIn(path, server.EXTRA_GET, "%s not registered" % path)

    def _serve(self, fname, ctype):
        import io

        class _Cap:
            def __init__(self):
                self.status = None
                self.hdrs = {}
                self.wfile = io.BytesIO()

            def send_response(self, code):
                self.status = code

            def send_header(self, k, v):
                self.hdrs[k] = v

            def end_headers(self):
                pass

            def send_error(self, code):
                self.status = code

        h = _Cap()
        term_vt._serve_vendor(h, None, fname, ctype)
        return h

    def test_xterm_js_is_served_with_its_licence_header_and_a_js_content_type(self):
        h = self._serve("xterm.js", "application/javascript; charset=utf-8")
        self.assertEqual(h.status, 200)
        self.assertEqual(h.hdrs.get("Content-Type"), "application/javascript; charset=utf-8")
        body = h.wfile.getvalue()
        self.assertIn(b"MIT", body[:2000])
        self.assertIn(b"xterm.js", body[:2000])
        self.assertGreater(len(body), 100000)   # the real minified bundle, not a stub

    def test_xterm_css_is_served(self):
        h = self._serve("xterm.css", "text/css; charset=utf-8")
        self.assertEqual(h.status, 200)
        self.assertEqual(h.hdrs.get("Content-Type"), "text/css; charset=utf-8")
        self.assertIn(b"MIT", h.wfile.getvalue()[:2000])

    def test_addon_fit_js_is_served(self):
        h = self._serve("addon-fit.js", "application/javascript; charset=utf-8")
        self.assertEqual(h.status, 200)
        self.assertIn(b"MIT", h.wfile.getvalue()[:2000])

    def test_missing_vendor_file_404s_instead_of_crashing(self):
        h = self._serve("does-not-exist.js", "application/javascript")
        self.assertEqual(h.status, 404)

    def test_vendor_files_carry_a_long_lived_cache_header(self):
        h = self._serve("xterm.js", "application/javascript; charset=utf-8")
        self.assertIn("immutable", h.hdrs.get("Cache-Control", ""))


def _bare_pty(tid="bt", cwd="/tmp"):
    """A `Pty` with no real process behind it -- for exercising `_resume_backstop`/
    `_retry_with_fork`/`_feed_note` without ever forking or execing anything."""
    return term_vt.Pty(tid=tid, pid=0, fd=-1, screen=Screen(cols=80, rows=24), cwd=cwd)


class _ResumeModeRoutes(unittest.TestCase):
    """Shared fixture for mode="resume" open_pty tests: an isolated config.PROJECTS (so
    the badge classifier -- providers/claude.py's _is_bg_agent, which term_gate.
    resume_argv no longer consults -- is test-controlled by whichever session files this
    test writes), terminal enabled, PTYS cleared, session_cwd stubbed (the on-disk cwd
    check is not what's under test here)."""

    def setUp(self):
        from bob.providers import claude as _claude
        self._claude = _claude
        self._projects0 = config.PROJECTS
        config.PROJECTS = tempfile.mkdtemp()
        _claude._META_CACHE.clear()
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        self._session_cwd0 = term_gate.session_cwd
        term_gate.session_cwd = lambda sid, resume=False: "/tmp"

    def tearDown(self):
        config.PROJECTS = self._projects0
        self._claude._META_CACHE.clear()
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_gate.session_cwd = self._session_cwd0

    def _write_bg_session(self, sid):
        """A minimal session file the BADGE classifier (providers/claude.py's
        _is_bg_agent) will classify True (entrypoint sdk-cli) -- used to prove
        term_gate.resume_argv() no longer forks on it, since that classifier now feeds
        only the sidebar's 🤖 badge, not this decision."""
        d = os.path.join(config.PROJECTS, "proj")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, sid + ".jsonl"), "w") as fh:
            fh.write(json.dumps({"cwd": "/tmp", "entrypoint": "sdk-cli",
                                  "timestamp": "2026-06-01T00:00:00Z",
                                  "message": {"role": "user", "content": "go"}}) + "\n")


class TestOpenPtyForkedAndNoticeFields(_ResumeModeRoutes):
    """The client contract: POST /api/term/pty gains exactly `forked` (bool) and `notice`
    (str|null). Both are answered from what open_pty knows BEFORE the spawned child has
    produced any output -- see that route's own docstring -- so `notice` is always None
    here. `forked` no longer varies with the session's transcript at all: term_gate.
    resume_argv() stopped guessing proactively (see its docstring for why a transcript-
    based guess turned out to be over-broad), so `forked` is now False for EVERY
    mode="resume" open, background-agent session or not -- see
    TestResumeBackstopFiresOnRefusal below for the mechanism that now forks it instead."""

    def test_forked_false_for_a_background_agent_session_too(self):
        """The regression test for the over-broad-detection bug: a session whose
        transcript claims sessionKind=="bg"/entrypoint=="sdk-cli" must NOT be forked
        proactively any more -- only term_vt's backstop (on an actual CLI refusal) may
        fork it now.

        Post folder-terminal, `mode="resume"` no longer execs the resume argv in a
        dedicated pty it can inspect directly -- it TYPES it into the one shared folder
        shell (see open_pty's "Folder terminal" docstring section). The fake `Pty` this
        test's `spawn` stub returns has no real fd (`fd=-1` by default), so the real
        `_inject_write` would fail against it and the open would fall through to the
        `overflow` branch with a non-None `notice` -- a fixture artifact, not the
        behaviour under test. `_wait_for_quiescence`/`_inject_write` are stubbed so the
        folder path succeeds, exactly as tests/test_folder_terminal.py's
        TestFolderResumeInjection does against the same server."""
        self._write_bg_session("bg-sess")
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="pf1")
        try:
            with mock.patch.object(term_vt, "_resume_backstop"), \
                 mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
                 mock.patch.object(term_vt, "_inject_write", return_value=True):
                h = _FakeHandler()
                term_vt.open_pty(h, None, {"session": "bg-sess", "mode": "resume"})
        finally:
            term_vt.spawn = original_spawn
        obj, code = h.calls[-1]
        self.assertEqual(code, 200, obj)
        self.assertFalse(obj["forked"])
        self.assertIsNone(obj["notice"])

    def test_forked_false_for_an_ordinary_session(self):
        """No session file written for "plain" at all -- find_session() finds nothing,
        exactly like a real non-agent id would resolve. Same False result as the
        background-agent case above -- both go through the identical un-classified path
        now.

        See the sibling test above for why `_wait_for_quiescence`/`_inject_write` are
        stubbed: the fake folder-shell `Pty` this test's `spawn` stub returns has no real
        fd to type into."""
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="pf2")
        try:
            with mock.patch.object(term_vt, "_resume_backstop"), \
                 mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
                 mock.patch.object(term_vt, "_inject_write", return_value=True):
                h = _FakeHandler()
                term_vt.open_pty(h, None, {"session": "plain", "mode": "resume"})
                _join_deferred_starts()    # else the thread outlives the patches and leaks a backstop call
        finally:
            term_vt.spawn = original_spawn
        obj, code = h.calls[-1]
        self.assertEqual(code, 200, obj)
        self.assertFalse(obj["forked"])
        self.assertIsNone(obj["notice"])

    def test_cwd_and_new_modes_never_start_the_backstop(self):
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="pf3")
        try:
            for mode in ("cwd", "new"):
                with self.subTest(mode=mode), mock.patch.object(term_vt, "_resume_backstop") as backstop:
                    h = _FakeHandler()
                    term_vt.open_pty(h, None, {"session": "whatever-%s" % mode, "mode": mode})
                    _join_deferred_starts()
                    time.sleep(0.05)
                    obj, code = h.calls[-1]
                    self.assertEqual(code, 200, obj)
                    self.assertFalse(obj["forked"])
                    backstop.assert_not_called()
        finally:
            term_vt.spawn = original_spawn

    def test_resume_mode_starts_the_backstop_with_the_right_args(self):
        """`already_forked` (the 3rd positional arg _resume_backstop gets) reflects the
        fast-path decision -- which is now always False, even for a session whose
        transcript claims to be a background agent, since resume_argv() no longer forks
        proactively. This is exactly why the backstop must run unconditionally: it is now
        the ONLY thing that can fork a genuine background-agent resume for this tier."""
        self._write_bg_session("bg-sess2")
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="pf4")
        try:
            with mock.patch.object(term_vt, "_resume_backstop") as backstop, \
                 mock.patch.object(term_vt, "_inject_argv", return_value=(True, "")):
                h = _FakeHandler()
                term_vt.open_pty(h, None, {"session": "bg-sess2", "mode": "resume",
                                            "cols": 77, "rows": 21})
                self.assertTrue(_wait_for(lambda: backstop.called))
                _join_deferred_starts()
        finally:
            term_vt.spawn = original_spawn
        pt_arg, sid_arg, forked_arg, cols_arg, rows_arg = backstop.call_args[0]
        self.assertEqual(sid_arg, "bg-sess2")
        self.assertFalse(forked_arg)
        self.assertEqual((cols_arg, rows_arg), (77, 21))


class TestResumeBackstopFiresOnRefusal(unittest.TestCase):
    """Unit tests for `_resume_backstop` in isolation -- a bare `Pty` (no real process),
    feeding bytes directly into the SAME tee mechanism raw_stream() uses (`pt.raw_queues`),
    exactly like a real `_reader()` would after seeing the CLI's actual output."""

    def _feed(self, pt, data):
        self.assertTrue(_wait_for(lambda: bool(pt.raw_queues)))
        with pt.lock:
            qs = list(pt.raw_queues)
        for q in qs:
            q.put(data)

    def test_refusal_plus_nonzero_exit_triggers_exactly_one_fork_retry_when_attach_is_unavailable(self):
        """Original intent of this test, made EXPLICIT about which retry path it drives: "a
        refusal plus a non-zero exit triggers exactly ONE retry." `sid` here ("refused-sid") is
        non-empty, so `term_gate.attach_target()` resolves a fallback short id from `sid[:8]` even
        against this LEGACY refusal text (which carries no `claude attach <id>` hint of its own) --
        meaning `_resume_backstop` DOES attempt `_retry_with_attach` first. That attempt is faked
        here to return False (attach unavailable/refused -- the same signal a stale short id or a
        failed execvp produces on the real path), so the backstop must fall back to
        `_retry_with_fork` exactly once. Both retry functions are faked -- neither `_fork_child` nor
        a real subprocess is ever reached, so this can never exec a real `claude` process (see the
        sibling test below for the attach-succeeds half, and TestResumeBackstopAttachRecovery for
        the attach argv itself)."""
        pt = _bare_pty()
        fork_calls = []
        with mock.patch.object(term_vt, "_retry_with_attach", return_value=False) as attach, \
             mock.patch.object(term_vt, "_retry_with_fork",
                                side_effect=lambda p, sid, c, r: fork_calls.append(sid)):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "refused-sid", False, 80, 24))
            t.start()
            self._feed(pt, b"Session refused-sid is currently running as a "
                           b"background agent (bg). Use `claude agents`...")
            pt.done, pt.rc = True, 1
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        attach.assert_called_once()
        self.assertEqual(fork_calls, ["refused-sid"])

    def test_a_size_event_on_the_tee_does_not_end_the_watch(self):
        """The tee also carries ("size", cols, rows) tuples: one before the refusal must not kill the watcher."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "_retry_with_attach", return_value=False), \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop, args=(pt, "refused-sid", False, 80, 24))
            t.start()
            self._feed(pt, ("size", 120, 40))
            self._feed(pt, b"Session refused-sid is currently running as a background agent (bg). Use `claude agents`...")
            pt.done, pt.rc = True, 1
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        fork.assert_called_once()

    def test_refusal_plus_nonzero_exit_triggers_exactly_one_attach_retry_when_attach_succeeds(self):
        """Companion to the fork-path test above, covering the other branch of the same "attach
        first, fork only as fallback" choice: when `_retry_with_attach` succeeds (a resolvable
        short id and a live replacement child -- the normal case), exactly one retry happens
        overall, and it is the attach, never the fork. Faked exactly like the fork-path twin, so
        neither real retry function nor `_fork_child` is ever reached -- no real `claude`
        subprocess."""
        pt = _bare_pty()
        attach_calls = []

        def _fake_attach(p, sid, target, cols, rows):
            attach_calls.append(sid)
            p.done, p.rc = False, None    # what a successful real swap leaves behind
            return True

        with mock.patch.object(term_vt, "_retry_with_attach", side_effect=_fake_attach), \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "refused-sid", False, 80, 24))
            t.start()
            self._feed(pt, b"Session refused-sid is currently running as a "
                           b"background agent (bg). Use `claude agents`...")
            pt.done, pt.rc = True, 1
            self.assertTrue(_wait_for(lambda: len(attach_calls) == 1))
            pt.done, pt.rc = True, 0      # the attach child itself then exits cleanly -- no fallback
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        self.assertEqual(attach_calls, ["refused-sid"])
        fork.assert_not_called()

    def test_a_deliberate_sigkill_is_not_mistaken_for_the_refusal(self):
        """Regression: close_pty (the ✕ that frees a capacity slot) and _reader's idle reap both
        SIGKILL the child, so `rc == -SIGKILL`. Inside the backstop's 2.5s window that used to be
        indistinguishable from the CLI's own non-zero refusal exit -- the backstop would RESURRECT
        the pty the user just asked to destroy (_retry_with_fork resets `done` to False and forks a
        --fork-session child), so close returned {"closed": true} while the slot never freed.

        Deliberately shares the exact refusal text with
        test_refusal_plus_nonzero_exit_triggers_exactly_one_retry above: rc is the ONLY difference,
        so this goes red the moment the SIGKILL guard is dropped."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_fork") as retry:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "killed-sid", False, 80, 24))
            t.start()
            self._feed(pt, b"Session killed-sid is currently running as a "
                           b"background agent (bg). Use `claude agents`...")
            pt.done, pt.rc = True, -signal.SIGKILL
            t.join(timeout=2)
        retry.assert_not_called()

    def test_a_requested_close_is_not_resurrected_even_when_the_kill_was_a_no_op(self):
        """The half `rc != -SIGKILL` cannot cover. `Pty.kill()` no-ops on an already-`done` pty,
        so a ✕ arriving just after the child's own non-zero exit leaves `rc = 1` -- byte-identical
        to a refusal. Only the INTENT flag distinguishes them, so close_pty sets `pt.closing`
        before the done-check and the backstop honours it.

        rc is deliberately 1 here, not -SIGKILL: this test goes red if the SIGKILL guard is doing
        all the work and `closing` is not consulted."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_fork") as retry:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "closed-sid", False, 80, 24))
            t.start()
            self._feed(pt, b"Session closed-sid is currently running as a "
                           b"background agent (bg). Use `claude agents`...")
            # what finish() leaves behind; `ended` matters -- at 0.0 close_pty's _reap() would
            # drop the record first and the route would 404 before reaching the flag at all
            pt.done, pt.rc, pt.ended = True, 1, time.time()
            term_vt.PTYS[pt.id] = pt
            h = _FakeHandler()
            term_vt.close_pty(h, None, {"session": "", "tty": pt.id})   # ...and only THEN the user clicks ✕
            self.assertEqual(h.calls[-1], ({"ok": True, "closed": False}, 200))
            t.join(timeout=2)
        self.assertTrue(pt.closing)
        retry.assert_not_called()

    def test_retry_abandons_the_fork_if_the_close_lands_mid_fork(self):
        """The third resurrection path, and the one neither guard above can reach: the backstop
        checks `not pt.closing` and only THEN calls _retry_with_fork, whose _fork_child is a real
        window. During it `pt.done` is still True, so a ✕ arriving there marks `closing`, sees
        `done`, and returns {"closed": false} without killing anything -- and the swap then hands
        the closed pty a new child and resets `done`. Reproduced naturally ~1 run in 20; made
        deterministic here by clicking ✕ from inside a stretched _fork_child.

        Calls the REAL _retry_with_fork on purpose: the sibling tests mock it out, so the race
        lives entirely in code they cannot see."""
        pt = _bare_pty()
        pt.done, pt.rc, pt.ended = True, 1, time.time()
        term_vt.PTYS[pt.id] = pt
        real_fork = term_vt._fork_child
        forked = []

        def slow_fork(cwd, argv, cols, rows):
            pid, fd = real_fork(cwd, argv, cols, rows)
            forked.append(pid)
            h = _FakeHandler()                       # the ✕, landing mid-fork
            term_vt.close_pty(h, None, {"session": "", "tty": pt.id})
            return pid, fd

        with mock.patch.object(term_vt, "_fork_child", slow_fork), \
             mock.patch.object(term_gate, "resume_argv",
                                lambda s: ["/bin/sh", "-c", "sleep 30"]):
            term_vt._retry_with_fork(pt, "raced-sid", 80, 24)

        self.assertTrue(pt.closing)
        self.assertTrue(pt.done, "a pty closed mid-fork must stay dead")
        self.assertEqual(term_vt._live_count(), 0, "the slot must not come back occupied")
        self.assertFalse(pt.forked, "the abandoned retry must not be swapped in")
        self.assertEqual(len(forked), 1)
        for _ in range(100):                          # the abandoned child must be reaped, not orphaned
            try:
                os.kill(forked[0], 0)
            except OSError:
                break
            time.sleep(0.02)
        else:
            self.fail("the abandoned fork is still running")

    def test_abandoned_fork_never_killpgs_own_group(self):
        own = os.getpgrp()
        pt = _bare_pty()
        pt.done, pt.rc, pt.ended = True, 1, time.time()
        term_vt.PTYS[pt.id] = pt
        real_fork = term_vt._fork_child
        real_killpg = os.killpg
        forked, seen = [], []

        def slow_fork(cwd, argv, cols, rows):
            pid, fd = real_fork(cwd, argv, cols, rows)
            forked.append(pid)
            pt.closing = True                         # deterministic abandon
            return pid, fd

        def guarded(pg, sig):
            seen.append(pg)
            if pg == own:
                os.kill(forked[0], signal.SIGKILL)
                return
            real_killpg(pg, sig)

        with mock.patch.object(term_vt, "_fork_child", slow_fork), \
             mock.patch.object(term_vt.os, "getpgid", lambda p: own), \
             mock.patch.object(term_vt.os, "killpg", guarded), \
             mock.patch.object(term_gate, "resume_argv",
                                lambda s: ["/bin/sh", "-c", "sleep 30"]):
            term_vt._retry_with_fork(pt, "raced-sid", 80, 24)
        self.assertNotIn(own, seen)
        self.assertFalse(pt.forked)
        self.assertEqual(len(forked), 1)
        for _ in range(100):
            try:
                os.kill(forked[0], 0)
            except OSError:
                break
            time.sleep(0.02)
        else:
            self.fail("the abandoned fork is still running")

    def test_close_blocks_on_the_swap_instead_of_racing_it(self):
        """The end of the check-then-act chain, and it must be pinned by BEHAVIOUR, not by code
        shape. Three earlier versions guarded this with one more check than the last, and each
        only shrank the window: the caller's `not pt.closing`, a re-check after _fork_child, then
        the ~12us between that re-check and `done = False`. In every one, `pt.done` was still True
        when the ✕ landed, so close_pty set `closing`, read `done`, took the NO-KILL branch, and
        the swap committed behind it -- slot re-occupied after a 200 from close.

        The racer is released from inside the commit, i.e. AFTER _retry_with_fork has read
        `pt.closing` and decided to proceed. That is the window a fourth check would have left
        open, and the reply distinguishes the two worlds exactly:

          with _LOCK -- close blocks until the swap lands, then sees done=False -> {"closed": true}
          without    -- close slips in first, sees done=True   -> {"closed": false}, slot leaks

        (An earlier version of this test released the racer and then WAITED for it, so close_pty
        always completed before the decision was read; `pt.closing` was already True either way
        and it passed with the lock removed. Asserting on the reply is what makes it real.)"""
        pt = _bare_pty()
        pt.done, pt.rc, pt.ended = True, 1, time.time()
        term_vt.PTYS[pt.id] = pt
        at_commit = threading.Event()
        reply = {}

        class GatedLock:
            """Stands in for `pt.lock`. Its first acquisition is the commit's own, so releasing
            the racer there lands it precisely between the decision and `done = False`."""

            def __init__(self):
                self.real, self.fired = threading.Lock(), False

            def __enter__(self):
                if not self.fired:
                    self.fired = True
                    at_commit.set()
                    time.sleep(0.3)      # long enough for the racer to reach and block on _LOCK
                return self.real.__enter__()

            def __exit__(self, *exc):
                return self.real.__exit__(*exc)

        def racer():
            at_commit.wait(5)
            h = _FakeHandler()
            term_vt.close_pty(h, None, {"session": "", "tty": pt.id})
            reply["got"] = h.calls[-1] if h.calls else None

        pt.lock = GatedLock()
        t = threading.Thread(target=racer, daemon=True)
        t.start()
        with mock.patch.object(term_gate, "resume_argv",
                                lambda s: ["/bin/sh", "-c", "sleep 30"]):
            term_vt._retry_with_fork(pt, "raced-sid", 80, 24)
        t.join(timeout=5)

        # Not exact-equality: the folder-terminal close response also carries `killed`
        # (pids) and `confirmed` (see close_pty's docstring / reports/FOLDER-TERMINAL.md's
        # C5) -- assert the two keys (and the code) this test actually cares about.
        got_obj, got_code = reply.get("got") or (None, None)
        self.assertEqual(got_code, 200)
        self.assertEqual((got_obj or {}).get("ok"), True,
                          "close must not be able to observe the pre-swap state")
        self.assertEqual((got_obj or {}).get("closed"), True,
                          "close must not be able to observe the pre-swap state")
        self.assertTrue(pt.closing)
        for _ in range(200):         # close killed the swapped-in child; its reader flips done
            if term_vt._live_count() == 0:
                break
            time.sleep(0.02)
        self.assertEqual(term_vt._live_count(), 0, "a closed pty must not hold a slot")

    def test_already_forked_suppresses_the_retry(self):
        """A session the fast path already forked can't ALSO hit the bg-agent refusal --
        that's exactly what --fork-session avoids -- so even if this text somehow showed
        up, already_forked=True must never retry."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_fork") as retry:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "already-forked-sid", True, 80, 24))
            t.start()
            self._feed(pt, b"Session already-forked-sid is currently running as a "
                           b"background agent (bg).")
            pt.done, pt.rc = True, 1
            t.join(timeout=2)
        retry.assert_not_called()

    def test_unrelated_nonzero_exit_does_not_trigger_a_retry(self):
        """A resume that fails for some OTHER reason must not be mistaken for the
        specific bg-agent refusal."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_fork") as retry:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "other-error-sid", False, 80, 24))
            t.start()
            self._feed(pt, b"claude: permission denied\n")
            pt.done, pt.rc = True, 1
            t.join(timeout=2)
        retry.assert_not_called()

    def test_missing_transcript_sets_notice_and_does_not_retry(self):
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_fork") as retry:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "missing-sid", False, 80, 24))
            t.start()
            self._feed(pt, b"No conversation found with session ID: missing-sid\n")
            t.join(timeout=2)
        retry.assert_not_called()
        self.assertIsNotNone(pt.notice)
        self.assertIn("no prior transcript", pt.notice)
        snap = pt.screen.snapshot(-1)
        # Collapse the row-wrap boundary spacing (Screen wraps at a fixed column with no
        # word-wrap, so a phrase spanning two rows can pick up an extra space) -- same
        # normalisation term_gate._normalize_output uses for the same reason.
        joined = " ".join(" ".join(text for _, text, _ in snap["rows"]).split())
        self.assertIn("no prior transcript", joined)

    def test_healthy_resume_produces_no_backstop_log_output(self):
        """If the fast path's classification is healthy, this backstop sees nothing to
        react to and prints nothing -- the log line's ABSENCE is the healthy case; its
        presence is what would flag the fast path having broken."""
        pt = _bare_pty()
        pt.done, pt.rc = True, 0
        buf = io.StringIO()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.2), \
             mock.patch.object(term_vt, "BACKSTOP_DONE_GRACE", 0.05), \
             contextlib.redirect_stdout(buf):
            term_vt._resume_backstop(pt, "healthy-sid", False, 80, 24)
        self.assertEqual(buf.getvalue(), "")

    def test_watcher_deregisters_its_tee_queue_when_it_returns(self):
        pt = _bare_pty()
        pt.done, pt.rc = True, 0
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.2), \
             mock.patch.object(term_vt, "BACKSTOP_DONE_GRACE", 0.05):
            term_vt._resume_backstop(pt, "sid-cleanup", False, 80, 24)
        self.assertEqual(pt.raw_queues, [])


class TestResumeBackstopAttachRecovery(unittest.TestCase):
    """Regression coverage for the bug where term_gate pinned the CLI's OLD refusal wording,
    `looks_like_bg_refusal()` stopped matching the CURRENT one, and `_resume_backstop()` never
    fired at all -- a `mode="resume"` terminal just hung forever on a background-session
    refusal. The fix (see `_retry_with_attach`/`_resume_backstop` in bob/term_vt.py)
    prefers `claude attach <short-id>` -- which re-enters the REAL live session -- over the old
    `--fork-session` consolation-prize retry, falling back to fork only when attach cannot be
    attempted or its own child also dies. These tests drive `_resume_backstop` directly with a
    bare (processless) `Pty`, exactly like `TestResumeBackstopFiresOnRefusal` above, and
    intercept at `_fork_child` (the actual spawn primitive) rather than asserting on log
    strings, so a test only passes if the real argv the code would exec is the one asserted."""

    FULL_SID = "e30d3b6a-046e-483b-b0f5-e0a1d692abfa"
    SHORT_SID = "e30d3b6a"

    # Verbatim from a real capture (see term_gate.BG_REFUSAL_MARKERS's docstring) -- the
    # CURRENT CLI wording that the pinned-old-string bug stopped matching.
    CURRENT_REFUSAL = (
        b"Session e30d3b6a-046e-483b-b0f5-e0a1d692abfa is running as a background session "
        b"(e30d3b6a). Run `claude attach e30d3b6a` to open it, or `claude stop e30d3b6a` "
        b"first to resume it here. Add --fork-session to branch off a copy instead."
    )

    # The LEGACY wording (term_gate.REFUSAL_MARKER): no `claude attach <id>` hint at all --
    # only `claude agents` (an interactive picker with no scriptable argv).
    LEGACY_REFUSAL = (
        b"Session legacy-sid is currently running as a background agent (bg). Use "
        b"`claude agents` to find and attach to it, or add --fork-session to branch off "
        b"a copy."
    )

    def _feed(self, pt, data):
        self.assertTrue(_wait_for(lambda: bool(pt.raw_queues)))
        with pt.lock:
            qs = list(pt.raw_queues)
        for q in qs:
            q.put(data)

    def test_current_wording_refusal_retries_with_claude_attach(self):
        """THE test for the user's actual bug: a mode="resume" pty whose child prints the
        CURRENT verbatim refusal and exits non-zero must end up running
        `claude attach e30d3b6a` -- asserted on the real argv `_fork_child` would exec, not on
        a log line. Also proves no fork bookkeeping happens on this path (task 3): no
        store.record_fork, no store.capture_fork_snapshot, no pt.forked."""
        pt = _bare_pty()
        argvs = []

        def _fake_fork(cwd, argv, cols, rows):
            argvs.append(argv)
            return (4242, 99)

        with mock.patch.object(term_vt, "_fork_child", side_effect=_fake_fork), \
             mock.patch.object(term_vt, "_reader"), \
             mock.patch.object(term_vt.store, "record_fork") as record_fork, \
             mock.patch.object(term_vt.store, "capture_fork_snapshot") as capture_snap, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork_fallback:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        self.assertEqual(argvs, [["claude", "attach", self.SHORT_SID]])
        fork_fallback.assert_not_called()
        record_fork.assert_not_called()
        capture_snap.assert_not_called()
        self.assertFalse(pt.forked, "an attach re-enters the REAL session -- no `⑂ fork` chip")

    def test_legacy_wording_still_triggers_attach_via_sid_fallback(self):
        """The LEGACY refusal carries no `claude attach <id>` hint to parse (only `claude
        agents`), but `attach_target()` falls back to `sid[:8]` when `sid` is known -- so an
        older `claude` binary elsewhere must still recover via attach, not silently degrade to
        the fork-only consolation prize."""
        pt = _bare_pty()
        sid = "legacylegacy1234567890"
        argvs = []

        def _fake_fork(cwd, argv, cols, rows):
            argvs.append(argv)
            return (1, 2)

        with mock.patch.object(term_vt, "_fork_child", side_effect=_fake_fork), \
             mock.patch.object(term_vt, "_reader"), \
             mock.patch.object(term_vt.store, "record_fork") as record_fork, \
             mock.patch.object(term_vt.store, "capture_fork_snapshot") as capture_snap, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork_fallback:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, sid, False, 80, 24))
            t.start()
            self._feed(pt, self.LEGACY_REFUSAL)
            pt.done, pt.rc = True, 1
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        self.assertEqual(argvs, [["claude", "attach", sid[:8]]])
        fork_fallback.assert_not_called()
        record_fork.assert_not_called()
        capture_snap.assert_not_called()
        self.assertFalse(pt.forked)

    def test_attach_feeds_a_visible_notice_into_the_pane(self):
        """The notice is set and fed to the pane (task 4): both the structured `pt.notices`
        queue (the SSE `notices` frame / raw-stream replay channel) and the visible screen
        text a `screen_stream()` viewer already attached would see."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "_fork_child", return_value=(1, 2)), \
             mock.patch.object(term_vt, "_reader"), \
             mock.patch.object(term_vt.store, "record_fork"), \
             mock.patch.object(term_vt.store, "capture_fork_snapshot"):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertTrue(any("attached to the live session" in n["text"] for n in pt.notices))
        # The screen side wraps at a fixed column with no word-wrap, so a phrase spanning two
        # rows can pick up an extra space MID-WORD (same artifact test_missing_transcript_...
        # above works around) -- asserted on a substring short enough not to straddle that
        # wrap boundary, not the whole sentence.
        snap = pt.screen.snapshot(-1)
        joined = " ".join(" ".join(text for _, text, _ in snap["rows"]).split())
        self.assertIn("already running in the background", joined)
        self.assertIn("claude attach e30d3b6a", joined)

    def test_attach_failure_falls_back_to_fork_and_terminal_is_not_left_dead(self):
        """The "never leave a dead pane" guarantee (task 5): the attach child spawns (a real
        `_retry_with_attach` runs, only `_fork_child`/`_reader` are faked) but then itself
        exits non-zero -- `_retry_with_fork` must run, so the terminal recovers instead of
        sitting dead."""
        pt = _bare_pty()
        attach_argvs = []

        def _fake_fork(cwd, argv, cols, rows):
            attach_argvs.append(argv)
            return (999, 88)

        fork_calls = []

        def _fake_retry_with_fork(p, sid, cols, rows):
            fork_calls.append(sid)

        with mock.patch.object(term_vt, "_fork_child", side_effect=_fake_fork), \
             mock.patch.object(term_vt, "_reader"), \
             mock.patch.object(term_vt.store, "record_fork"), \
             mock.patch.object(term_vt.store, "capture_fork_snapshot"), \
             mock.patch.object(term_vt, "_retry_with_fork", side_effect=_fake_retry_with_fork):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1                      # the ORIGINAL child refuses
            self.assertTrue(_wait_for(lambda: len(attach_argvs) == 1))
            self.assertFalse(pt.done, "the real attach swap must have cleared done for the "
                                       "replacement child")
            pt.done, pt.rc = True, 1                      # ...and the ATTACH child itself dies
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        self.assertEqual(attach_argvs, [["claude", "attach", self.SHORT_SID]])
        self.assertEqual(fork_calls, [self.FULL_SID])

    def test_at_most_one_attach_and_at_most_one_fork_across_many_iterations(self):
        """AT MOST ONCE each (task 6): `attach_tried` latches after the first attempt so the
        refusal branch can never re-enter even while the buffer still holds the refusal text
        and `pt.done`/`pt.rc` still look like a match on every later poll tick -- driven here
        across several real BACKSTOP_POLL ticks, not asserted after a single one."""
        pt = _bare_pty()
        attach_calls = []
        fork_calls = []

        def _fake_attach(p, sid, target, cols, rows):
            attach_calls.append(target)
            p.done, p.rc = False, None      # what a successful real swap would leave behind
            return True

        def _fake_fork(p, sid, cols, rows):
            fork_calls.append(sid)

        with mock.patch.object(term_vt, "_retry_with_attach", side_effect=_fake_attach), \
             mock.patch.object(term_vt, "_retry_with_fork", side_effect=_fake_fork):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1
            self.assertTrue(_wait_for(lambda: len(attach_calls) == 1))
            # Hold steady for several backstop ticks -- the one-shot latch must not re-enter
            # just because the tee'd buffer still holds the refusal text.
            time.sleep(term_vt.BACKSTOP_POLL * 5)
            self.assertEqual(len(attach_calls), 1)
            self.assertEqual(fork_calls, [])
            pt.done, pt.rc = True, 1        # the (fake) attach child itself now dies
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        self.assertEqual(attach_calls, [self.SHORT_SID])
        self.assertEqual(fork_calls, [self.FULL_SID])

    def test_closing_suppresses_attach_and_fork_and_does_not_resurrect(self):
        """Intent guard (task 7): the user clicked ✕ (pt.closing) before the refusal-looking
        output arrived -- neither retry may fire, and the pty must stay dead so the capacity
        slot frees instead of leaking (the close_pty regression this guard exists for)."""
        pt = _bare_pty()
        pt.closing = True
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_attach") as attach, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1
            t.join(timeout=2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_not_called()
        self.assertTrue(pt.done, "a pty closed by the user must stay dead, not be resurrected")

    def test_sigkill_is_not_mistaken_for_the_refusal_on_the_attach_path(self):
        """Intent guard (task 7): WE killed it (rc == -SIGKILL, e.g. the idle reaper) and
        nobody set `closing` -- still not a refusal, on the attach path exactly like the
        pre-existing fork-path test above."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_attach") as attach, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, -signal.SIGKILL
            t.join(timeout=2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_not_called()

    def test_already_forked_suppresses_attach_too(self):
        """Intent guard (task 7): a session the fast path already forked can't ALSO hit this
        refusal, so `already_forked=True` must suppress the attach retry exactly like it
        already suppresses the fork retry (see the pre-existing fork-path test)."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_attach") as attach, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, True, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1
            t.join(timeout=2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_not_called()

    def test_no_attach_target_falls_back_to_fork_never_a_bare_attach(self):
        """NO TARGET (task 8): the LEGACY wording carries no `claude attach <id>` hint, and an
        empty `sid` leaves attach_target() with no fallback either -- `_retry_with_attach` must
        never even be attempted (never a bare `claude attach` with an empty argument), and the
        fork fallback must still run so the pty recovers."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_attach") as attach, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "", False, 80, 24))
            t.start()
            self._feed(pt, self.LEGACY_REFUSAL)
            pt.done, pt.rc = True, 1
            t.join(timeout=2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_called_once_with(pt, "", 80, 24)

    def test_clean_exit_does_not_trigger_either_retry(self):
        """NEGATIVE (task 9): the child exits 0 -- `pt.rc not in (0, None)` fails, so neither
        retry may fire even though the refusal text is sitting right there in the buffer."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_attach") as attach, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, self.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 0
            t.join(timeout=2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_not_called()

    def test_no_refusal_marker_does_not_trigger_either_retry(self):
        """NEGATIVE (task 9): a resume that fails for some OTHER reason -- output that never
        matches BG_REFUSAL_MARKERS -- must not be mistaken for the specific bg-agent refusal on
        either retry path."""
        pt = _bare_pty()
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.3), \
             mock.patch.object(term_vt, "_retry_with_attach") as attach, \
             mock.patch.object(term_vt, "_retry_with_fork") as fork:
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, b"claude: permission denied\n")
            pt.done, pt.rc = True, 1
            t.join(timeout=2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_not_called()


class TestResumeBackstopStreamRecoversAfterAttach(unittest.TestCase):
    """Closes the UNPROVEN half of the attach-recovery story. `TestResumeBackstopAttachRecovery`
    above only proves `_retry_with_attach` spawns the right argv (`claude attach <short-id>`) --
    it never proves the SSE stream a reconnecting client re-opens actually resumes into a LIVE
    pane afterward. The user's reported symptom was a terminal stuck forever on the refusal text
    under a "reconnecting..." header: `GET /api/term/raw` (`_raw_stream_body`, ~term_vt.py:3160)
    closes its SSE connection the instant `pt.done` becomes True -- true for the ORIGINAL refused
    child -- and the browser's `EventSource` then reconnects with the SAME `?tty=<id>`. The claim
    under test is that by the time it reconnects, the swapped-in attach child has left this SAME
    `Pty` looking alive, present in `PTYS`, and streamable -- not that the swap merely picked the
    right argv.

    Drives the REAL `_retry_with_attach` (only `_fork_child`/`_reader` faked, exactly like
    `TestResumeBackstopAttachRecovery`'s tests do for the same reason: no real process, no real
    reader thread, but every other line of the swap runs for real) and asserts on the state a
    reconnecting `/api/term/raw` viewer would actually observe -- registry lookup, `pt.done`,
    `pt.notices`, and a real `raw_stream()` connection fed through the exact `_tee_raw` mechanism
    `_reader()` uses."""

    FULL_SID = "e30d3b6a-046e-483b-b0f5-e0a1d692abfa"
    SHORT_SID = "e30d3b6a"

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def _feed(self, pt, data):
        self.assertTrue(_wait_for(lambda: bool(pt.raw_queues)))
        with pt.lock:
            qs = list(pt.raw_queues)
        for q in qs:
            q.put(data)

    def _refused_pty(self, tid="streamrec"):
        """A pty in exactly the state `_resume_backstop` sees when it calls `_retry_with_attach`:
        the ORIGINAL child already exited non-zero (the refusal), `starting` still True (the
        readiness question `open_pty()` left open), registered in `PTYS` under its tty id exactly
        like `open_pty()` would leave it -- so a reconnecting `/api/term/raw?tty=<id>` finds it
        the same way a real client's `EventSource` would."""
        pt = _bare_pty(tid=tid)
        pt.done, pt.rc = True, 1
        pt.starting = True
        term_vt.PTYS[pt.id] = pt
        return pt

    def test_1_pty_is_not_done_after_the_swap(self):
        """THE single fact the whole "stream resumes" story rests on: if the swap left `pt.done`
        True, a reconnecting client's `_raw_stream_body` loop would see `not data and pt.done` on
        its very first tick and return immediately -- an immediately-closed stream forever, which
        IS the reported bug. See the RED/GREEN proof in the report for confirmation this actually
        bites: a one-line scratch edit that skips the `pt.done = False` reset makes this fail."""
        pt = self._refused_pty(tid="streamrec1")
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"):
            ok = term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertTrue(ok)
        self.assertFalse(pt.done, "a reconnecting client's SSE stream closes forever the instant "
                                   "_raw_stream_body sees pt.done True -- the swap must clear it")
        self.assertIsNone(pt.rc)

    def test_2_pty_keeps_its_identity_and_stays_in_the_registry(self):
        """A client reconnecting after the SSE stream closes re-opens `/api/term/raw?tty=<id>`
        with the SAME id it already held -- so the swap must keep the SAME tty id, and the pty
        must still be the one `PTYS` hands back for that id (the actual registry `raw_stream()`
        looks a pty up in), not a new object under a new key."""
        pt = self._refused_pty(tid="streamrec2")
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"):
            term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertEqual(pt.id, "streamrec2")
        self.assertIs(term_vt.PTYS.get("streamrec2"), pt,
                      "a client reconnecting with the same ?tty=<id> must still find this pty")

    def test_3a_pid_and_fd_actually_change_to_the_new_child(self):
        """Proves the swap is REAL, not nominal: `pt.pid`/`pt.fd` must become the replacement
        child's values, not stay the (already-dead) refused child's. The refused child's own fd
        is already closed and its pid already reaped by `Pty.finish()` -- the reader thread that
        observed its exit -- BEFORE `_resume_backstop` ever sees `pt.done` and calls this, so
        `pt.fd == -1` here models that real precondition rather than inventing a leak that cannot
        occur on this path (see test_3b below for the ONE path that spawns a child and must clean
        up after itself: the abandoned swap)."""
        pt = self._refused_pty(tid="streamrec3a")
        self.assertEqual(pt.fd, -1, "the refused child's fd is already closed by Pty.finish() "
                                     "by the time this runs in the real flow")
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"):
            term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertEqual((pt.pid, pt.fd), (4242, 99))

    def test_3b_abandoned_swap_does_not_leak_the_replacement_child(self):
        """The other half of task 3: if the user closes the pane WHILE the attach is being
        spawned (`pt.closing` flips True mid-swap), `_retry_with_attach` still spawned a REAL
        replacement child before it noticed -- and must not leave THAT one as an open fd / zombie
        pid either. Uses a real `_fork_child` (mirrors the existing
        `test_retry_abandons_the_fork_if_the_close_lands_mid_fork` pattern for `_retry_with_fork`)
        with `term_gate.attach_argv` swapped for a real, harmless long-lived child so the reap can
        be observed with `os.kill(pid, 0)` instead of mocking `os` itself."""
        pt = self._refused_pty(tid="streamrec3b")
        pt.closing = True
        spawned = []
        real_fork = term_vt._fork_child

        def _spawn_sleep(cwd, argv, cols, rows):
            pid, fd = real_fork(cwd, ["/bin/sh", "-c", "sleep 30"], cols, rows)
            spawned.append(pid)
            return pid, fd

        with mock.patch.object(term_vt, "_fork_child", _spawn_sleep):
            ok = term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertTrue(ok, "the abandoned path still returns True -- see its docstring")
        self.assertTrue(pt.closing)
        self.assertEqual(len(spawned), 1)
        for _ in range(150):
            try:
                os.kill(spawned[0], 0)
            except OSError:
                break
            time.sleep(0.02)
        else:
            self.fail("the abandoned attach child is still running -- leaked, not reaped")

    def test_3c_abandoned_attach_never_killpgs_own_group(self):
        """getpgid(child) can be OUR group right after pty.fork(); the abandoned branch must not
        killpg it (that SIGKILLed the test runner), yet must still reap the child."""
        own = os.getpgrp()
        pt = self._refused_pty(tid="streamrec3c")
        pt.closing = True
        spawned, seen = [], []
        real_fork = term_vt._fork_child
        real_killpg = os.killpg

        def _spawn_sleep(cwd, argv, cols, rows):
            pid, fd = real_fork(cwd, ["/bin/sh", "-c", "sleep 30"], cols, rows)
            spawned.append(pid)
            return pid, fd

        def guarded(pg, sig):
            seen.append(pg)
            if pg == own:                     # what the old code does: deflect, never deliver
                os.kill(spawned[0], signal.SIGKILL)
                return
            real_killpg(pg, sig)

        with mock.patch.object(term_vt, "_fork_child", _spawn_sleep), \
             mock.patch.object(term_vt.os, "getpgid", lambda p: own), \
             mock.patch.object(term_vt.os, "killpg", guarded):
            ok = term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertTrue(ok)
        self.assertNotIn(own, seen)
        for _ in range(150):
            try:
                os.kill(spawned[0], 0)
            except OSError:
                break
            time.sleep(0.02)
        else:
            self.fail("the abandoned attach child is still running")

    def test_4_output_from_the_replacement_child_reaches_a_late_subscriber(self):
        """The end-to-end "the pane comes back to life" assertion: a raw-stream consumer that
        subscribes to `/api/term/raw?tty=<id>` AFTER the swap has already happened -- exactly a
        reconnecting `EventSource` -- must receive bytes written by the REPLACEMENT (attach)
        child. `_reader` is faked (no real fd behind this bare pty), so the bytes are fed through
        the exact same `_tee_raw`/`screen.feed` pair the real reader thread calls under
        `pt.lock`, standing in for the replacement child's own output the way
        `TestResumeBackstopFiresOnRefusal`'s `_feed` helper already does for the watcher's own
        queue."""
        pt = self._refused_pty(tid="streamrec4")
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"):
            term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)

        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            data = b"replacement child is alive\n"
            with pt.lock:
                pt.screen.feed(data)
                term_vt._tee_raw(pt, data)

            h.peer.settimeout(10)
            seen = b""
            deadline = time.time() + 10
            while b"replacement child is alive" not in seen and time.time() < deadline:
                try:
                    chunk = h.peer.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
            frames = [ln[len(b"data: "):] for ln in seen.split(b"\n\n") if ln.startswith(b"data: ")]
            decoded = b""
            for f in frames:
                try:
                    decoded += base64.b64decode(f, validate=True)
                except Exception:
                    pass
            self.assertIn(b"replacement child is alive", decoded,
                          "a viewer subscribing AFTER the swap never saw the replacement "
                          "child's own output -- the pane did not really come back to life")
        finally:
            h.close_peer()
            t.join(5)
            h.close()

    def test_5_retry_with_attach_leaves_starting_set(self):
        """INVERTED from the original test_5, which pinned the exact bug an adversarial review
        proved out: `_retry_with_attach` clearing `pt.starting` itself, right when the replacement
        child was installed. That closes a grid-renderer client's EventSource mid-recovery, because
        `_screen_stream_body()`'s terminating condition is `done and not starting` -- clearing here
        makes it true in the gap between the attach child's own eventual death and the fork retry
        reviving the pty, and a viewer copying that condition at its real ~0.05s cadence measured
        12 of 12 attach->fail->fork trials closing early. The fix moves ownership of the flag
        entirely to `_resume_backstop`: that function keeps watching the swapped-in child and can
        still fall back to `_retry_with_fork` for the whole of the continued watch, so the pane
        must keep advertising "still settling" for all of it. See `_retry_with_attach`'s own
        closing comment for the full account, and test_6/test_9/test_10 below for the paths that
        now own clearing it instead."""
        pt = self._refused_pty(tid="streamrec5")
        self.assertTrue(pt.starting)
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"):
            ok = term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertTrue(ok)
        self.assertTrue(pt.starting, "_retry_with_attach must LEAVE `starting` SET -- clearing "
                                      "it here is the exact regression this test pins")

    def test_6_resume_backstop_clears_starting_once_attach_settles_not_at_backstop_window(self):
        """The other half of the story test_5 above sets up: if `_retry_with_attach` no longer
        clears `starting`, something still must -- and it must not simply be "wait out the full
        BACKSTOP_WINDOW", which is precisely the stuck-looking-pane symptom this whole mechanism
        exists to avoid. Drives the REAL refusal -> `_retry_with_attach` -> settle sequence with a
        SURVIVING attach child -- its `done`/`rc` are never touched again after the swap lands --
        so the only way this loop can end is `_resume_backstop`'s ATTACH_SETTLE settle-return, not
        the BACKSTOP_WINDOW deadline and not a child exit. `ATTACH_SETTLE`/`BACKSTOP_WINDOW`/
        `BACKSTOP_POLL` are shrunk for this test only (restored in `finally`), and the assertion is
        on the RELATIONSHIP between them (elapsed well under BACKSTOP_WINDOW), not a hardcoded
        wall-clock number, so this stays honest if the production constants change."""
        orig = (term_vt.BACKSTOP_WINDOW, term_vt.ATTACH_SETTLE, term_vt.BACKSTOP_POLL)
        term_vt.BACKSTOP_WINDOW = 2.0
        term_vt.ATTACH_SETTLE = 0.3
        term_vt.BACKSTOP_POLL = 0.02
        try:
            pt = _bare_pty(tid="streamrec6")
            pt.starting = True
            with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
                 mock.patch.object(term_vt, "_reader"), \
                 mock.patch.object(term_vt, "_retry_with_fork") as fork_fallback:
                t = threading.Thread(target=term_vt._resume_backstop,
                                      args=(pt, self.FULL_SID, False, 80, 24))
                start = time.time()
                t.start()
                self._feed(pt, TestResumeBackstopAttachRecovery.CURRENT_REFUSAL)
                pt.done, pt.rc = True, 1                  # the ORIGINAL child refuses
                self.assertTrue(_wait_for(lambda: not pt.done, timeout=1),
                                "the attach swap never landed within the shrunk window")
                # The ATTACH child SURVIVES from here on -- pt.done/pt.rc are never touched
                # again, so neither the attach-died branch nor a window expiry can end this;
                # only the settle-return (ATTACH_SETTLE after the swap) can.
                t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
            elapsed = time.time() - start
            self.assertFalse(t.is_alive(), "the backstop thread never returned")
            self.assertFalse(pt.starting, "starting must clear once the attach child settles")
            fork_fallback.assert_not_called()
            self.assertLess(elapsed, term_vt.BACKSTOP_WINDOW,
                            "resolved by idling out the full BACKSTOP_WINDOW instead of the "
                            "much shorter ATTACH_SETTLE settle-return")
        finally:
            term_vt.BACKSTOP_WINDOW, term_vt.ATTACH_SETTLE, term_vt.BACKSTOP_POLL = orig

    def test_7_late_subscriber_still_receives_the_pending_attach_notice(self):
        """A late-joining client (a fresh reconnect, `since_notice=0`) must be TOLD why its
        session changed, not silently land in a different-looking pane. `_raw_stream_body`
        replays `pt.notices` with `seq > since_notice` on every loop tick -- including entries
        queued before this viewer ever attached (see `TestNoticeReachesRawViewer`'s own pin for
        that policy) -- so the attach notice `_retry_with_attach` queues must still be there,
        with a `seq` a fresh consumer would replay, for a viewer that only subscribes AFTER the
        swap already happened."""
        pt = self._refused_pty(tid="streamrec6")
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"):
            term_vt._retry_with_attach(pt, self.FULL_SID, self.SHORT_SID, 80, 24)
        self.assertTrue(any("attached to the live session" in n["text"] for n in pt.notices))

        h = _StreamHandler()
        t = threading.Thread(target=term_vt.raw_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
            h.peer.settimeout(10)
            seen = b""
            deadline = time.time() + 10
            while b"event: notice" not in seen and time.time() < deadline:
                try:
                    chunk = h.peer.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
            frames = seen.split(b"\n\n")
            notice_frames = [f for f in frames if f.startswith(b"event: notice")]
            self.assertTrue(notice_frames,
                            "a late raw viewer never received the pending attach notice -- "
                            "the user would land in a different-looking session with no "
                            "explanation")
            data_line = next(ln for ln in notice_frames[0].split(b"\n") if ln.startswith(b"data: "))
            payload = json.loads(data_line[len(b"data: "):])
            self.assertIn("attached to the live session", payload["text"])
            self.assertIn("seq", payload)
        finally:
            h.close_peer()
            t.join(5)
            h.close()

    def test_8_full_recovery_completes_within_bounded_backstop_ticks(self):
        """BOUNDED, task 7: the whole refusal -> attach -> live sequence must resolve within a
        small, fixed number of `BACKSTOP_POLL` ticks -- not by sleeping out the (real, 8s)
        `BACKSTOP_WINDOW`. `BACKSTOP_WINDOW`/`BACKSTOP_POLL`/`BACKSTOP_DONE_GRACE` are shrunk for
        the duration of this test only and restored in the `finally` below, so this stays fast and
        deterministic regardless of the production constants: drives the REAL `_resume_backstop`
        loop end to end (refusal -> real `_retry_with_attach` -> replacement child exits cleanly)
        and asserts wall-clock elapsed stays well under even the shrunk `BACKSTOP_WINDOW`, proving
        the loop resolved on the `BACKSTOP_DONE_GRACE` tick rather than idling out the deadline."""
        orig = (term_vt.BACKSTOP_WINDOW, term_vt.BACKSTOP_POLL, term_vt.BACKSTOP_DONE_GRACE)
        term_vt.BACKSTOP_WINDOW = 1.0
        term_vt.BACKSTOP_POLL = 0.02
        term_vt.BACKSTOP_DONE_GRACE = 0.05
        try:
            pt = self._refused_pty(tid="streamrec7")
            pt.done, pt.rc = False, None      # _resume_backstop watches a FRESH spawn, not a
                                                # pre-refused one -- undo _refused_pty's refusal
                                                # state so this models the real caller (open_pty)
            with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
                 mock.patch.object(term_vt, "_reader"), \
                 mock.patch.object(term_vt, "_retry_with_fork") as fork_fallback:
                t = threading.Thread(target=term_vt._resume_backstop,
                                      args=(pt, self.FULL_SID, False, 80, 24))
                start = time.time()
                t.start()
                self._feed(pt, TestResumeBackstopAttachRecovery.CURRENT_REFUSAL)
                pt.done, pt.rc = True, 1                       # the original child refuses
                self.assertTrue(_wait_for(lambda: not pt.done, timeout=1),
                                "the attach swap never landed within the shrunk window")
                pt.done, pt.rc = True, 0                       # the replacement exits cleanly
                t.join(timeout=2)
            elapsed = time.time() - start
            self.assertFalse(t.is_alive(), "the backstop thread never returned")
            fork_fallback.assert_not_called()
            self.assertLess(elapsed, term_vt.BACKSTOP_WINDOW + 0.5,
                            "resolved by idling out a full window instead of a bounded number "
                            "of BACKSTOP_POLL ticks")
        finally:
            term_vt.BACKSTOP_WINDOW, term_vt.BACKSTOP_POLL, term_vt.BACKSTOP_DONE_GRACE = orig

    def test_9_attach_child_dies_non_zero_falls_back_to_fork_and_still_clears_starting(self):
        """The fork-fallback exit from `_resume_backstop`'s attach branch, closing the gap test_6
        above does not cover: here the ATTACH child itself dies non-zero (a stale short id, a bg
        session that ended in the meantime, a failed execvp) instead of settling. `_retry_with_fork`
        is faked out here to a bare call-recorder, so the ONLY thing that can clear `starting` on
        this path is `_resume_backstop`'s own `finally` -- proving that ownership holds on the
        fork-fallback exit too, not only on the settle-return test_6 already proved."""
        pt = _bare_pty(tid="streamrec9")
        pt.starting = True
        fork_calls = []
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt, "_reader"), \
             mock.patch.object(term_vt, "_retry_with_fork",
                                side_effect=lambda p, sid, c, r: fork_calls.append(sid)):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, self.FULL_SID, False, 80, 24))
            t.start()
            self._feed(pt, TestResumeBackstopAttachRecovery.CURRENT_REFUSAL)
            pt.done, pt.rc = True, 1                      # the ORIGINAL child refuses
            self.assertTrue(_wait_for(lambda: not pt.done, timeout=1),
                            "the attach swap never landed")
            self.assertTrue(pt.starting, "must still be SET mid-recovery -- see test_5")
            pt.done, pt.rc = True, 1                      # ...and the ATTACH child itself dies
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        self.assertEqual(fork_calls, [self.FULL_SID])
        self.assertFalse(pt.starting, "the fork-fallback exit must still clear starting")

    def test_10_abandoned_swap_mid_attach_still_clears_starting_and_never_forks(self):
        """The ABANDONED half of `_retry_with_attach` (`pt.closing` flips mid-swap, see that
        function's docstring and test_3b above), driven through the FULL `_resume_backstop` loop
        rather than in isolation. `pt.closing` is flipped from inside the faked `_fork_child` --
        exactly where the real race lands: after the replacement child is spawned, before
        `_retry_with_attach`'s `_LOCK`-guarded check-then-act ever reads it -- so the REAL
        `_retry_with_attach` takes its abandoned branch and returns True without touching
        `pt.done`/`pt.rc` (they stay at the ORIGINAL refusal's True/1). Back in `_resume_backstop`,
        `not pt.closing` then blocks the attach-child-died branch from ever firing even though
        `pt.done`/`pt.rc` look exactly like a dead attach child -- so this loop can only end via
        BACKSTOP_DONE_GRACE expiry, and its `finally` must still be the one to clear `starting`,
        with NO fork ever attempted for a pane the user already asked to destroy."""
        orig = (term_vt.BACKSTOP_WINDOW, term_vt.BACKSTOP_DONE_GRACE, term_vt.BACKSTOP_POLL)
        term_vt.BACKSTOP_WINDOW = 2.0
        term_vt.BACKSTOP_DONE_GRACE = 0.05
        term_vt.BACKSTOP_POLL = 0.02
        try:
            pt = _bare_pty(tid="streamrec10")
            pt.starting = True

            def _fake_fork_then_close(cwd, argv, cols, rows):
                pt.closing = True     # the (checked int) equivalent of the user clicking X while
                                       # the attach child is still being spawned
                return (999999999, -1)   # a pid past any real PID range and an already-invalid
                                          # fd -- the abandoned branch's cleanup (os.close/
                                          # os.killpg/os.waitpid) tolerates both not existing,
                                          # every one of those calls is guarded by its own
                                          # except clause in _retry_with_attach

            with mock.patch.object(term_vt, "_fork_child", _fake_fork_then_close), \
                 mock.patch.object(term_vt, "_retry_with_fork") as fork_fallback:
                t = threading.Thread(target=term_vt._resume_backstop,
                                      args=(pt, self.FULL_SID, False, 80, 24))
                t.start()
                self._feed(pt, TestResumeBackstopAttachRecovery.CURRENT_REFUSAL)
                pt.done, pt.rc = True, 1                  # the ORIGINAL child refuses
                t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
            self.assertFalse(t.is_alive(), "the backstop thread never returned")
            self.assertTrue(pt.closing)
            self.assertFalse(pt.starting, "an abandoned mid-attach swap must still clear "
                                           "starting -- the finally is the only owner left")
            fork_fallback.assert_not_called()
        finally:
            term_vt.BACKSTOP_WINDOW, term_vt.BACKSTOP_DONE_GRACE, term_vt.BACKSTOP_POLL = orig


class TestRetryWithFork(unittest.TestCase):
    """Unit tests for `_retry_with_fork` in isolation: `_fork_child` and `threading.Thread`
    are both faked, so this never touches a real process or a real reader thread."""

    def test_rewires_the_same_pty_in_place(self):
        pt = _bare_pty(tid="rt1")
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt.threading, "Thread") as Thread:
            term_vt._retry_with_fork(pt, "retry-sid", 80, 24)
        self.assertEqual(pt.id, "rt1")                 # SAME tty id -- not a new Pty
        self.assertEqual((pt.pid, pt.fd), (4242, 99))
        self.assertTrue(pt.forked)
        self.assertFalse(pt.done)
        self.assertIsNone(pt.rc)
        self.assertIn("--fork-session", pt.cmd)
        self.assertIn("retry-sid", pt.cmd)
        Thread.assert_called_once()
        self.assertIs(Thread.call_args[1]["target"], term_vt._reader)
        self.assertEqual(Thread.call_args[1]["args"], (pt,))

    def test_feeds_a_visible_note_into_the_new_screen(self):
        pt = _bare_pty(tid="rt2")
        with mock.patch.object(term_vt, "_fork_child", return_value=(1, 2)), \
             mock.patch.object(term_vt.threading, "Thread"):
            term_vt._retry_with_fork(pt, "retry-sid2", 80, 24)
        snap = pt.screen.snapshot(-1)
        joined = " ".join(" ".join(text for _, text, _ in snap["rows"]).split())
        # The screen hard-wraps at 80 columns, so a word can split across rows
        # ("automa"/"tically"); compare ignoring whitespace so the assertion
        # checks the note text, not where the wrap happened to land.
        self.assertIn("retriedautomaticallywith--fork-session", "".join(joined.split()))

    def test_logs_the_one_line_that_detects_a_broken_fast_path(self):
        pt = _bare_pty(tid="rt3")
        buf = io.StringIO()
        with mock.patch.object(term_vt, "_fork_child", return_value=(1, 2)), \
             mock.patch.object(term_vt.threading, "Thread"), \
             contextlib.redirect_stdout(buf):
            term_vt._retry_with_fork(pt, "retry-sid3", 80, 24)
        self.assertIn("backstop fired", buf.getvalue())
        self.assertIn("retry-sid3", buf.getvalue())


class TestFeedNote(unittest.TestCase):
    def test_feed_note_writes_a_line_visible_in_the_screen(self):
        pt = _bare_pty()
        term_vt._feed_note(pt, "hello from bob")
        snap = pt.screen.snapshot(-1)
        joined = " ".join(text for _, text, _ in snap["rows"])
        self.assertIn("hello from bob", joined)

    def test_feed_note_also_queues_a_structured_notice(self):
        """The async counterpart to the visible-text assertion above -- both channels are
        populated by the SAME call, under the SAME lock acquisition (see _feed_note's docstring)."""
        pt = _bare_pty()
        term_vt._feed_note(pt, "hello from bob")
        self.assertEqual(len(pt.notices), 1)
        self.assertEqual(pt.notices[0]["text"], "hello from bob")
        self.assertEqual(pt.notices[0]["seq"], 1)

    def test_feed_note_tees_the_exact_same_bytes_into_raw_queues(self):
        """The raw/xterm renderer's counterpart to the screen-visible-text assertion above --
        this is the asymmetry fix itself: `_feed_note` must push the SAME bytes it fed into
        `pt.screen` onto every attached `pt.raw_queues` entry too, via `_tee_raw` (the identical
        drop-oldest enqueue path `_reader()` uses for real PTY output), not a second hand-written
        copy of the line."""
        pt = _bare_pty()
        q = queue.Queue(maxsize=8)
        pt.raw_queues.append(q)
        term_vt._feed_note(pt, "hello from bob")
        raw_chunk = q.get_nowait()
        self.assertEqual(raw_chunk, b"\r\nhello from bob\r\n")

    def test_feed_note_populates_all_three_sinks_from_one_call(self):
        """The whole contract in one assertion: ONE `_feed_note()` call populates the grid, the
        raw-queue tee, AND the structured notice queue -- built from a single line, not three
        independently-constructed copies that could drift out of sync with each other."""
        pt = _bare_pty()
        q = queue.Queue(maxsize=8)
        pt.raw_queues.append(q)
        term_vt._feed_note(pt, "all three sinks")

        snap = pt.screen.snapshot(-1)                      # 1. grid renderer
        joined = " ".join(text for _, text, _ in snap["rows"])
        self.assertIn("all three sinks", joined)

        self.assertEqual(q.get_nowait(), b"\r\nall three sinks\r\n")   # 2. raw/xterm renderer

        self.assertEqual(pt.notices[-1]["text"], "all three sinks")    # 3. structured notice


class TestNoticeQueueMechanics(unittest.TestCase):
    """Direct tests of `Pty.add_notice`/`Pty.notices` in isolation -- no SSE loop, no real
    process. `Pty.notice` (singular, the pre-existing synchronous field `_resume_backstop` sets on
    the missing-transcript case) is untouched by any of this -- see the field's own comment and
    TestResumeBackstopFiresOnRefusal.test_missing_transcript_sets_notice_and_does_not_retry, which
    still passes unmodified."""

    def test_seq_is_monotonic_and_never_reused_even_past_the_cap(self):
        pt = _bare_pty()
        total = term_vt.NOTICE_QUEUE_MAX + 5
        with pt.lock:
            for i in range(total):
                pt.add_notice("n%d" % i)
        seqs = [n["seq"] for n in pt.notices]
        # strictly increasing, no duplicate -- and the retained window is exactly the cap
        self.assertEqual(seqs, list(range(total - term_vt.NOTICE_QUEUE_MAX + 1, total + 1)))
        self.assertEqual(len(pt.notices), term_vt.NOTICE_QUEUE_MAX)
        # the CAP dropped the OLDEST entries, not the newest
        texts = [n["text"] for n in pt.notices]
        self.assertNotIn("n0", texts)
        self.assertEqual(texts[-1], "n%d" % (total - 1))
        self.assertEqual(pt._notice_seq, total)   # the counter itself never rewinds

    def test_add_notice_alone_never_bumps_screen_v(self):
        """`v` is the ROW-DIFF protocol's clock (see the module docstring's "`v` is monotonic"
        section) -- a notice is not row content, so queuing one must not move it, independent of
        whatever `_feed_note`'s own text write into the grid legitimately does."""
        pt = _bare_pty()
        v_before = pt.screen.v
        with pt.lock:
            pt.add_notice("queue-only, no screen write")
        self.assertEqual(pt.screen.v, v_before)

    def test_feed_note_text_write_and_notice_queue_do_not_interfere(self):
        pt = _bare_pty()
        pt.screen.feed(b"hello")            # ordinary content -- v moves for this reason alone
        v1 = pt.screen.v
        term_vt._feed_note(pt, "a note")     # feeds CRLF+text (legitimately bumps v) AND queues
        self.assertGreater(pt.screen.v, v1)
        self.assertEqual(len(pt.notices), 1)


class TestNoticeDeliveryOverScreenStream(unittest.TestCase):
    """End-to-end proof that `/api/term/screen` delivers `Pty.notices` asynchronously, per
    viewer, over the SAME SSE connection the row diff already uses -- the actual gap this change
    closes: previously the only channel for a late Option-C event was the synthesized on-screen
    text line, which arrives whenever it happens to arrive relative to a poll, with no structured
    signal a client could act on (dismiss, toast, log) independently of parsing screen text."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def _open(self, pt):
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.screen_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
        return h, t

    @staticmethod
    def _recv_frame(h):
        h.peer.settimeout(3)
        raw = h.peer.recv(65536)
        return json.loads(raw.split(b"data: ", 1)[1].split(b"\n\n", 1)[0])

    def test_notice_queued_before_attach_is_delivered_on_the_first_frame(self):
        pt = term_vt.Pty(tid="nq1", screen=Screen(cols=10, rows=2))
        term_vt._feed_note(pt, "queued before anyone attached")
        term_vt.PTYS[pt.id] = pt
        h, t = self._open(pt)
        try:
            frame = self._recv_frame(h)
            self.assertIn("queued before anyone attached",
                           [n["text"] for n in frame["notices"]])
        finally:
            h.close_peer(); t.join(5); h.close()

    def test_two_viewers_each_receive_the_notice_independently(self):
        pt = term_vt.Pty(tid="nq2", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        a, ta = self._open(pt)
        b, tb = self._open(pt)
        try:
            self._recv_frame(a)      # each viewer's own initial (empty-notices) repaint
            self._recv_frame(b)
            term_vt._feed_note(pt, "for both viewers")
            fa = self._recv_frame(a)
            fb = self._recv_frame(b)
            self.assertIn("for both viewers", [n["text"] for n in fa["notices"]])
            self.assertIn("for both viewers", [n["text"] for n in fb["notices"]])
            # neither viewer's consumption affected the other's -- a follow-up notice sent to
            # only one connection's channel is not what's tested here, but the shared underlying
            # `pt.notices` queue must not have been mutated by either read (only appended to by
            # add_notice) -- both still see the same one entry queued so far.
            self.assertEqual(len(pt.notices), 1)
        finally:
            a.close_peer(); ta.join(5); a.close()
            b.close_peer(); tb.join(5); b.close()

    def test_notice_on_an_idle_terminal_triggers_a_frame_on_its_own(self):
        """No row change, no cursor move, no bell -- a pending notice ALONE must be enough to
        trigger a frame, exactly the fix `bell` itself already needed in this same `changed`
        computation (see _screen_stream_body's docstring). Without this, a notice arriving on an
        otherwise-quiet terminal would sit unsent until the next unrelated screen change."""
        pt = term_vt.Pty(tid="nq3", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        h, t = self._open(pt)
        try:
            self._recv_frame(h)      # initial repaint, empty notices -- terminal now fully idle
            term_vt._feed_note(pt, "idle-terminal notice")
            frame = self._recv_frame(h)     # must arrive with no further screen output at all
            self.assertIn("idle-terminal notice", [n["text"] for n in frame["notices"]])
        finally:
            h.close_peer(); t.join(5); h.close()

    def test_v_is_not_bumped_by_a_notice_alone(self):
        """The diff protocol's clock must stay row-content-only -- pinning this at the SSE level,
        not just at the `Screen`/`Pty.add_notice` unit level above, since this is the layer that
        actually decides what `since` (== v) advances to. Uses `pt.add_notice()` directly (not
        `_feed_note()`, which ALSO legitimately writes text into the grid and would bump `v` for
        that unrelated reason) to isolate the notice-queue-alone case."""
        pt = term_vt.Pty(tid="nq4", screen=Screen(cols=10, rows=2))
        term_vt.PTYS[pt.id] = pt
        h, t = self._open(pt)
        try:
            first = self._recv_frame(h)
            v_before = first["v"]
            with pt.lock:
                pt.add_notice("no row content, just a notice")
            frame = self._recv_frame(h)
            self.assertEqual(frame["v"], v_before)
            self.assertEqual(frame["rows"], [])
            self.assertIn("no row content, just a notice", [n["text"] for n in frame["notices"]])
        finally:
            h.close_peer(); t.join(5); h.close()

    def test_synchronous_notice_field_on_open_pty_is_still_null(self):
        """Non-negotiable: POST /api/term/pty's existing `notice` field (answered from what is
        known AT RESPONSE TIME, always None -- see open_pty's own docstring) must not regress just
        because an async channel now exists alongside it. TestOpenPtyForkedAndNoticeFields already
        covers this end-to-end through open_pty()'s session-scoped form; this is the same pin
        through the session-LESS form (mode="cwd", no `session` at all)."""
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="nq5")
        try:
            h = _FakeHandler()
            term_vt.open_pty(h, None, {"cwd": "/tmp", "mode": "cwd"})
        finally:
            term_vt.spawn = original_spawn
        obj, code = h.calls[-1]
        self.assertEqual(code, 200, obj)
        self.assertIsNone(obj["notice"])


class TestStartingFieldOnOpenPty(_ResumeModeRoutes):
    """POST /api/term/pty's `starting` field (see open_pty()'s readiness-state section): True
    only for a fresh mode="resume" open -- and reflected on the `Pty` itself, not just the JSON
    response, since that's what `_screen_stream_body()` actually reads. Never True for "cwd"/
    "new", which never touch the flag at all (it stays at `Pty.__init__`'s own default False)."""

    def test_starting_true_for_resume_mode(self):
        original_spawn = term_vt.spawn
        made = []
        # cold resume: the root shell is spawned and claimed (sf1)
        term_vt.spawn = lambda cwd, argv, cols, rows: made.append(1) or term_vt.Pty(tid="sf%d" % len(made))
        try:
            with mock.patch.object(term_vt, "_resume_backstop"):
                h = _FakeHandler()
                term_vt.open_pty(h, None, {"session": "any-sid", "mode": "resume"})
        finally:
            term_vt.spawn = original_spawn
        obj, code = h.calls[-1]
        self.assertEqual(code, 200, obj)
        self.assertIs(obj["starting"], True)
        self.assertTrue(term_vt.PTYS["sf1"].starting)

    def test_backstop_thread_failing_to_start_does_not_wedge_the_pane(self):
        """`_resume_backstop` is the SOLE owner of clearing `starting` now that `Pty.finish()`
        leaves it alone, so a resume pane that never gets a backstop would withhold rows FOREVER --
        a permanently blank terminal, strictly worse than the refusal flash this state exists to
        hide. The pty is already registered in PTYS by the time the thread is started, and
        `Thread.start()` can genuinely fail under thread exhaustion, so that failure must undo the
        flag instead of leaking a wedged pane."""
        def _boom(*a, **kw):
            raise RuntimeError("can't start new thread")
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="sf-wedge")
        try:
            with mock.patch.object(term_vt.threading, "Thread", _boom):
                h = _FakeHandler()
                term_vt.open_pty(h, None, {"session": "wedged-sid", "mode": "resume"})
        finally:
            term_vt.spawn = original_spawn
        obj, code = h.calls[-1]
        self.assertEqual(code, 200, obj)
        self.assertIs(obj["starting"], False,
                      "must not tell the client to await a readiness signal that cannot arrive")
        self.assertFalse(term_vt.PTYS["sf-wedge"].starting,
                         "a resume pane with no backstop must not stay stuck in `starting`")

    def test_starting_false_for_cwd_and_new_modes(self):
        original_spawn = term_vt.spawn
        term_vt.spawn = lambda cwd, argv, cols, rows: term_vt.Pty(tid="sf2")
        try:
            for mode in ("cwd", "new"):
                with self.subTest(mode=mode):
                    h = _FakeHandler()
                    term_vt.open_pty(h, None, {"session": "any-sid-%s" % mode, "mode": mode})
                    obj, code = h.calls[-1]
                    self.assertEqual(code, 200, obj)
                    self.assertIs(obj["starting"], False)
                    self.assertFalse(term_vt.PTYS["sf2"].starting)
        finally:
            term_vt.spawn = original_spawn


class TestStartingReadinessState(unittest.TestCase):
    """The per-pty `starting` readiness flag as seen over a live `/api/term/screen` SSE stream:
    while a `mode="resume"` pty's refusal question is still open, `_screen_stream_body()`
    withholds row content (but not cursor/alt/bell/notices) from every grid viewer, and once it
    clears the very next frame is a full, uncapped replay -- see that function's docstring for why
    leaving `since` pinned during `starting` is what makes that replay free, with no second code
    path and no separate buffer to keep in sync."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def _open(self, pt):
        h = _StreamHandler()
        t = threading.Thread(target=term_vt.screen_stream, args=(h, _Q("session=&tty=" + pt.id)))
        t.daemon = True
        t.start()
        self.assertTrue(_wait_for(lambda: pt.viewers >= 1, 5))
        return h, t

    @staticmethod
    def _recv_frame(h):
        h.peer.settimeout(3)
        raw = h.peer.recv(65536)
        return json.loads(raw.split(b"data: ", 1)[1].split(b"\n\n", 1)[0])

    def test_frame_while_starting_withholds_rows_but_keeps_notices(self):
        pt = term_vt.Pty(tid="st1", screen=Screen(cols=10, rows=2))
        pt.screen.feed(b"AAAAAAAAAA")
        with pt.lock:
            pt.starting = True
            pt.add_notice("still starting")
        term_vt.PTYS[pt.id] = pt
        h, t = self._open(pt)
        try:
            frame = self._recv_frame(h)
            self.assertEqual(frame["rows"], [])
            self.assertIs(frame["starting"], True)
            self.assertIn("still starting", [n["text"] for n in frame["notices"]])
        finally:
            h.close_peer(); t.join(5); h.close()

    def test_since_is_not_advanced_while_starting_so_rows_replay_once_cleared(self):
        pt = term_vt.Pty(tid="st2", screen=Screen(cols=10, rows=2))
        pt.screen.feed(b"AAAAAAAAAA")
        with pt.lock:
            pt.starting = True
        term_vt.PTYS[pt.id] = pt
        h, t = self._open(pt)
        try:
            first = self._recv_frame(h)
            self.assertEqual(first["rows"], [])
            self.assertIs(first["starting"], True)

            # More output arrives while STILL starting -- also withheld, not just the first row.
            pt.screen.feed(b"BBBBBBBBBB")
            second = self._recv_frame(h)
            self.assertEqual(second["rows"], [])
            self.assertIs(second["starting"], True)

            # Flag clears -- with no further screen output at all, the very next frame must carry
            # EVERYTHING withheld so far (both rows), because `since` was never advanced while
            # starting was True.
            with pt.lock:
                pt.starting = False
            third = self._recv_frame(h)
            self.assertIs(third["starting"], False)
            texts = " ".join(text for _, text, _ in third["rows"])
            self.assertIn("AAAAAAAAAA", texts)
            self.assertIn("BBBBBBBBBB", texts)
        finally:
            h.close_peer(); t.join(5); h.close()

    def test_non_resume_pty_is_never_starting_and_frames_are_unaffected(self):
        """A "cwd"/"new" pty never sets `starting` at all (default False from `Pty.__init__`) --
        so its frames must carry real row content from the very first one, exactly as before this
        capability existed."""
        pt = term_vt.Pty(tid="st3", screen=Screen(cols=10, rows=2))
        pt.screen.feed(b"CCCCCCCCCC")
        term_vt.PTYS[pt.id] = pt
        self.assertFalse(pt.starting)
        h, t = self._open(pt)
        try:
            frame = self._recv_frame(h)
            self.assertIs(frame["starting"], False)
            texts = " ".join(text for _, text, _ in frame["rows"])
            self.assertIn("CCCCCCCCCC", texts)
        finally:
            h.close_peer(); t.join(5); h.close()

    def test_done_while_starting_keeps_stream_open_until_starting_clears(self):
        """The refusal-recovery race `_screen_stream_body`'s own docstring calls out under its
        `done and not starting` bullet: a refused `mode="resume"` child exits (`pt.done = True`)
        mid-recovery while `starting` is still True, and `_retry_with_fork()` is about to revive
        this SAME `Pty` a moment later. If the loop returned on `done` alone the SSE connection
        would close in between and the browser's EventSource would fire `onerror` -- so with both
        flags True the body must NOT return, and once `starting` is cleared (the replacement child
        answered, or the backstop gave up) it must return promptly on the very next poll."""
        pt = term_vt.Pty(tid="st5", screen=Screen(cols=10, rows=2))
        with pt.lock:
            pt.starting = True
            pt.done = True
            pt.ended = time.time()   # otherwise _reap() (called from every route) drops this
                                      # already-"done" record before the stream ever attaches
        term_vt.PTYS[pt.id] = pt
        h, t = self._open(pt)
        try:
            frame = self._recv_frame(h)
            self.assertIs(frame["starting"], True)
            # `done` is already True here too -- if the loop returned on `done` alone the thread
            # would have exited by now. Give it a bounded moment and confirm it is still running.
            t.join(0.5)
            self.assertTrue(t.is_alive(),
                             "_screen_stream_body returned while starting was still True, "
                             "despite pt.done -- the resume-refusal SSE connection must stay open")

            with pt.lock:
                pt.starting = False
            # Now `done and not starting` -- the very next poll (<=0.05s tick) must return.
            t.join(5)
            self.assertFalse(t.is_alive(),
                              "_screen_stream_body did not return promptly once starting cleared")
        finally:
            if t.is_alive():
                with pt.lock:
                    pt.starting = False
                h.close_peer()
                t.join(5)
            h.close()


class TestStartingClearedByBackstop(unittest.TestCase):
    """Every place `Pty.starting` is cleared OTHER than a live SSE viewer's own read (that side is
    covered by TestStartingReadinessState above): the settle-based "this is an ordinary resume"
    conclusion, the fork retry's own completion, `Pty.finish()`, and the unconditional fail-open
    in `_resume_backstop`'s `finally` -- a pty must never be left stuck in `starting` forever just
    because none of the others ever ran."""

    def test_finish_does_not_clear_starting(self):
        """INVERTED deliberately. The refused child exiting is the NORMAL MIDDLE of a recovery,
        not the end of one -- it exits(1) at ~2.61s and `_retry_with_fork` revives this same Pty
        moments later. Clearing `starting` here would reveal the refusal at exactly the moment the
        flag exists to hide it, and would also let the SSE stream close mid-recovery. Fail-open is
        still guaranteed, just by `_resume_backstop`'s `finally` instead (covered by
        test_fail_open_when_backstop_exits_without_matching_anything)."""
        pt = _bare_pty()
        with pt.lock:
            pt.starting = True
        pt.finish()
        self.assertTrue(pt.starting, "finish() must leave the recovery's readiness state alone")
        self.assertTrue(pt.done)

    def _feed(self, pt, data):
        self.assertTrue(_wait_for(lambda: bool(pt.raw_queues)))
        with pt.lock:
            qs = list(pt.raw_queues)
        for q in qs:
            q.put(data)

    def test_fail_open_when_backstop_exits_without_matching_anything(self):
        """The child already looks done, for some reason entirely unrelated to a refusal (e.g.
        `claude` itself just exited 0) -- BEFORE the loop even gets a chance to see any output, so
        neither the settle-clear (which requires `not pt.done`) nor a refusal match can ever fire.
        Only the unconditional clear in `finally` can end this pty's `starting` state."""
        pt = _bare_pty()
        with pt.lock:
            pt.starting = True
        pt.done, pt.rc = True, 0
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 0.2), \
             mock.patch.object(term_vt, "BACKSTOP_DONE_GRACE", 0.05):
            term_vt._resume_backstop(pt, "healthy-sid", False, 80, 24)
        self.assertFalse(pt.starting)

    def test_settle_clears_starting_for_an_ordinary_non_refusing_resume(self):
        """The other clearing path: output that never matches the refusal marker, once
        BACKSTOP_SETTLE has passed since it first arrived, concludes "ordinary resume" on its own
        -- without waiting for the child to exit or for BACKSTOP_WINDOW to run out."""
        pt = _bare_pty()
        with pt.lock:
            pt.starting = True
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 3.0), \
             mock.patch.object(term_vt, "BACKSTOP_SETTLE", 0.1):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "ordinary-sid", False, 80, 24))
            t.start()
            try:
                self._feed(pt, b"an ordinary CLI banner, not the refusal text\n")
                self.assertTrue(_wait_for(lambda: pt.starting is False, timeout=2))
                # The child never exited during this wait -- proves the SETTLE path cleared it,
                # not the fail-open `finally` (which only runs once this function returns).
                self.assertTrue(t.is_alive())
            finally:
                pt.done = True     # let the watcher's grace window end the thread promptly
                t.join(timeout=2)

    def test_escape_only_output_does_not_start_the_settle_clock(self):
        """THE REGRESSION THIS CLASS EXISTS FOR. A real `claude --resume` writes a terminal-init
        escape burst at t~=0 and prints the refusal about two seconds later (measured: 2.05s).
        The settle clock must not start on those escapes -- if it does, it expires while the child
        is still alive and no refusal has printed, clears `starting`, and the refusal paints into
        the pane after all. That defeats the flag entirely on the live path while every other test
        in this file still passes, because none of them model the gap between "first bytes" and
        "first readable text"."""
        pt = _bare_pty(tid="st-esc")
        with pt.lock:
            pt.starting = True
        with mock.patch.object(term_vt, "BACKSTOP_WINDOW", 3.0), \
             mock.patch.object(term_vt, "BACKSTOP_SETTLE", 0.1):
            t = threading.Thread(target=term_vt._resume_backstop,
                                  args=(pt, "esc-sid", False, 80, 24))
            t.start()
            try:
                # Exactly what the CLI emits before it prints anything a human can read.
                self._feed(pt, b"\x1b7\x1b[r\x1b8\x1b[?25h\x1b[?25l\x1b[?2004h"
                                b"\x1b[?1004h\x1b[?2031h\x1b[>0q\x1b[c")
                # Well past BACKSTOP_SETTLE: if the clock had started on those bytes it would
                # already have fired by now.
                time.sleep(0.4)
                self.assertTrue(pt.starting,
                                "escape-only output must not satisfy the settle heuristic")
                # Real text now starts the clock for real.
                self._feed(pt, b"an ordinary CLI banner\n")
                self.assertTrue(_wait_for(lambda: pt.starting is False, timeout=2))
            finally:
                pt.done = True
                t.join(timeout=2)

    def test_retry_with_fork_clears_starting(self):
        pt = _bare_pty(tid="rt-st1")
        with pt.lock:
            pt.starting = True
        with mock.patch.object(term_vt, "_fork_child", return_value=(4242, 99)), \
             mock.patch.object(term_vt.threading, "Thread"):
            term_vt._retry_with_fork(pt, "retry-sid", 80, 24)
        self.assertFalse(pt.starting)


class TestSessionOwnership(unittest.TestCase):
    """Strict session isolation: every tty-addressed route needs `session` (400 without) and the
    (session, tty) pair must satisfy `_pty_owned` (409 {mismatch:true} otherwise). RED if a route
    drops its check: the (b) mismatch assertions and the (d) stream-slot accounting both fail."""

    def setUp(self):
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, "u:p"
        self._ptys0 = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        term_vt._STREAMS = 0
        self._fds = []

    def tearDown(self):
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        for fd in self._fds:
            try:
                os.close(fd)
            except OSError:
                pass
        for pt in list(term_vt.PTYS.values()):
            pt.kill()
        term_vt.PTYS.clear()
        term_vt.PTYS.update(self._ptys0)
        term_vt._STREAMS = 0

    def _pty(self, session="A", tid="own1"):
        r, w = os.pipe()
        self._fds += [r, w]
        pt = term_vt.Pty(tid=tid, pid=0, fd=w, screen=Screen(80, 24))
        pt.session = session
        term_vt.PTYS[tid] = pt
        return pt

    def _call(self, route, tty, session=None, blank=False):
        """-> the handler after one call. session=None omits it; blank=True sends `session=` on GETs."""
        h = _FakeHandler()
        sess = {} if session is None else {"session": session}
        if route == "keys":
            term_vt.keys(h, None, dict(sess, tty=tty, data=base64.b64encode(b"x").decode()))
        elif route == "resize":
            term_vt.resize_pty(h, None, dict(sess, tty=tty, cols=80, rows=24))
        elif route == "inject":
            term_vt.inject(h, None, dict(sess, tty=tty, text="x"))
        elif route == "close":
            term_vt.close_pty(h, None, dict(sess, tty=tty))
        else:
            fn = {"attached": term_vt.attached, "scrollback": term_vt.term_scrollback,
                  "screen": term_vt.screen_stream, "raw": term_vt.raw_stream}[route]
            q = "tty=" + tty + ("" if session is None else "&session=" + session)
            fn(h, _Q(q))
        return h

    ROUTES = ("keys", "resize", "inject", "close", "attached", "scrollback", "screen", "raw")

    def test_a_missing_session_is_400_on_every_route(self):
        self._pty("A")
        for route in self.ROUTES:
            with self.subTest(route=route):
                obj, code = self._call(route, "own1").calls[-1]
                self.assertEqual(code, 400, obj)
                self.assertEqual(obj["error"], "session required")

    def test_another_sessions_pair_is_409_mismatch_on_every_route(self):
        pt = self._pty("A")
        for route in self.ROUTES:
            with self.subTest(route=route):
                obj, code = self._call(route, "own1", "B").calls[-1]
                self.assertEqual(code, 409, obj)
                self.assertTrue(obj.get("mismatch"), obj)
                self.assertEqual(obj["error"], term_vt.SESSION_MISMATCH)
        self.assertFalse(pt.closing, "a refused close must not mark the pty closing")

    def test_the_owning_session_is_accepted_on_every_route(self):
        self._pty("A")
        fake = lambda *a, **k: None
        for route in self.ROUTES:
            with self.subTest(route=route), \
                 mock.patch.object(term_vt, "_screen_stream_body", fake), \
                 mock.patch.object(term_vt, "_raw_stream_body", fake), \
                 mock.patch.object(term_vt, "_wait_for_quiescence", return_value=False):
                if route == "close":
                    term_vt.PTYS["own1"].done = True
                    term_vt.PTYS["own1"].ended = time.time()
                h = self._call(route, "own1", "A")
                if route in ("screen", "raw"):
                    self.assertEqual(h.calls, [], "a stream body writes via the handler, not _json")
                    continue
                obj, code = h.calls[-1]
                self.assertNotIn(code, (400, 409), obj)

    def test_a_refused_stream_takes_no_slot_and_no_viewer(self):
        pt = self._pty("A")
        for route in ("screen", "raw"):
            with self.subTest(route=route):
                self._call(route, "own1", "B")
                self.assertEqual(term_vt._STREAMS, 0)
                self.assertEqual(pt.viewers, 0)

    def test_blank_session_is_a_real_value_not_absent(self):
        """`?session=` (a session-less shell) must read as "" -- parse_qs drops blanks by default."""
        self._pty("")
        h = self._call("scrollback", "own1", "")
        self.assertNotIn(h.calls[-1][1], (400, 409), h.calls[-1])
        self._pty("A", tid="own2")
        h = self._call("scrollback", "own2", "")
        self.assertEqual(h.calls[-1][1], 409)

    def test_close_mismatch_on_a_busy_folder_pty_is_mismatch_not_busy(self):
        pt = self._pty("A")
        pt.folder = True
        with mock.patch.object(term_vt, "_fg_pgid", return_value=4242), \
             mock.patch.object(term_vt, "_refresh_fg"):
            obj, code = self._call("close", "own1", "B").calls[-1]
        self.assertEqual(code, 409)
        self.assertTrue(obj.get("mismatch"))
        self.assertNotIn("busy", obj)
        self.assertFalse(pt.closing)

    def test_unknown_tty_is_still_404_once_a_session_is_named(self):
        for route in self.ROUTES:
            if route in ("screen", "raw"):
                continue
            with self.subTest(route=route):
                self.assertEqual(self._call(route, "nope", "A").calls[-1][1], 404)


class TestInputWriterSafety(unittest.TestCase):
    def test_resize_serializes_close_and_fd_reuse(self):
        import fcntl
        import struct
        import termios

        master, slave = os.openpty()
        other, other_slave = os.openpty()
        pt = term_vt.Pty(tid="resize-race", pid=0, fd=master, screen=Screen(80, 24))
        handler = _FakeHandler()
        at_lock, finished = threading.Event(), threading.Event()
        real_set = term_vt._set_winsize
        worker = None
        reused, observed_screen = [], []
        lock = threading.Lock()

        class ReportingLock:
            def __enter__(self):
                if threading.current_thread() is worker:
                    at_lock.set()
                lock.acquire()
                return self

            def __exit__(self, *args):
                lock.release()

        def replace_fd():
            pt.finish()
            observed_screen.append((pt.screen.rows, pt.screen.cols))
            os.dup2(other, master)
            reused.append(True)
            finished.set()

        def resize_at_race(fd, rows, cols):
            nonlocal worker
            resize_holds_lock = lock.locked()
            worker = threading.Thread(target=replace_fd)
            worker.start()
            self.assertTrue(at_lock.wait(3))
            if not resize_holds_lock:
                self.assertTrue(finished.wait(3))
            real_set(fd, rows, cols)

        try:
            real_set(other, 24, 80)
            with mock.patch.object(term_gate, "guard", return_value=True), \
                 mock.patch.object(term_vt, "_LOCK", ReportingLock()), \
                 mock.patch.dict(term_vt.PTYS, {pt.id: pt}, clear=True), \
                 mock.patch.object(term_vt, "_set_winsize", side_effect=resize_at_race):
                term_vt.resize_pty(handler, None, {"tty": pt.id, "session": "", "cols": 91, "rows": 37})
            worker.join(3)
            self.assertFalse(worker.is_alive())
            rows, cols, _, _ = struct.unpack("HHHH", fcntl.ioctl(other_slave, termios.TIOCGWINSZ, bytes(8)))
            self.assertEqual((rows, cols), (24, 80), "resize reached a reused fd")
            self.assertEqual(observed_screen, [(37, 91)], "close interleaved before screen resize")
            self.assertEqual(handler.calls[-1][1], 200)
        finally:
            if worker:
                worker.join(3)
            if reused:
                os.close(master)
            elif pt.fd >= 0:
                pt.finish()
            os.close(slave)
            os.close(other)
            os.close(other_slave)

    def test_user_write_completes_short_writes(self):
        self.assertTrue(hasattr(term_vt, "_user_write"))
        master, slave = os.openpty()
        tty.setraw(slave)
        pt = term_vt.Pty(pid=0, fd=master)
        actual_write = os.write
        try:
            with mock.patch.object(term_vt.os, "write", side_effect=lambda fd, data: actual_write(fd, data[:1])):
                self.assertTrue(term_vt._user_write(pt, b"abc"))
            self.assertEqual(os.read(slave, 3), b"abc")
            self.assertEqual(pt.input_seq, 1)
        finally:
            pt.finish()
            os.close(slave)

    def test_keys_reports_a_busy_input_lock(self):
        self.assertTrue(hasattr(term_vt, "_user_write"))
        master, slave = os.openpty()
        pt = term_vt.Pty(tid="writer-busy", pid=0, fd=master)
        handler = _FakeHandler()
        try:
            with mock.patch.object(config, "TERMINAL", True), \
                 mock.patch.object(config, "AUTH", "u:p"), \
                 mock.patch.object(term_vt, "INPUT_LOCK_WAIT", 0.01), \
                 mock.patch.dict(term_vt.PTYS, {pt.id: pt}, clear=True):
                pt.input_lock.acquire()
                term_vt.keys(handler, None, {"session": "", "tty": pt.id, "data": "eA=="})
                self.assertEqual(handler.calls[-1][1], 503)
                self.assertEqual(pt.input_seq, 0)
                pt.input_lock.release()
        finally:
            if pt.input_lock.locked():
                pt.input_lock.release()
            pt.finish()
            os.close(slave)

    def test_user_write_waits_and_ignores_focus_for_sequence(self):
        self.assertTrue(hasattr(term_vt, "_user_write"))
        master, slave = os.openpty()
        tty.setraw(slave)
        pt = term_vt.Pty(pid=0, fd=master)
        wrote = threading.Event()
        result = []
        try:
            pt.input_lock.acquire()
            t = threading.Thread(target=lambda: (result.append(term_vt._user_write(pt, b"x")), wrote.set()))
            t.start()
            self.assertFalse(wrote.wait(0.05))
            self.assertEqual(pt.input_seq, 0)
            pt.input_lock.release()
            t.join(3)
            self.assertFalse(t.is_alive())
            self.assertEqual(result, [True])
            self.assertEqual(os.read(slave, 1), b"x")
            self.assertEqual(pt.input_seq, 1)
            self.assertTrue(term_vt._user_write(pt, b"\x1b[I"))
            self.assertEqual(pt.input_seq, 1)
        finally:
            if pt.input_lock.locked():
                pt.input_lock.release()
            pt.finish()
            os.close(slave)

    def test_finish_parks_a_writer_fd_until_the_last_unpin(self):
        self.assertTrue(hasattr(term_vt, "_user_write"))
        master, slave = os.openpty()
        tty.setraw(slave)
        pt = term_vt.Pty(pid=0, fd=master)
        entered, proceed = threading.Event(), threading.Event()
        written, unpin = threading.Event(), threading.Event()
        actual_write = os.write
        def delayed_write(fd, data):
            if fd != master:
                return actual_write(fd, data)
            entered.set()
            if not proceed.wait(3):
                raise OSError("test timeout")
            count = actual_write(fd, data)
            written.set()
            if not unpin.wait(3):
                raise OSError("test timeout")
            return count
        pipes = []
        result = []
        try:
            with mock.patch.object(term_vt, "INPUT_LOCK_WAIT", 0.05), \
                 mock.patch.object(term_vt.os, "write", side_effect=delayed_write):
                t = threading.Thread(target=lambda: result.append(term_vt._user_write(pt, b"x")))
                t.start()
                self.assertTrue(entered.wait(3))
                pt.finish()
                self.assertEqual(pt.fd, -1)
                self.assertIn(master, pt.fd_parked)
                os.fstat(master)
                for _ in range(8):
                    pipes.extend(os.pipe())
                self.assertNotIn(master, pipes)
                proceed.set()
                self.assertTrue(written.wait(3))
                self.assertEqual(os.read(slave, 1), b"x")
                unpin.set()
                t.join(3)
                self.assertFalse(t.is_alive())
                self.assertEqual(result, [True])
                self.assertNotIn(master, pt.fd_parked)
                with self.assertRaises(OSError):
                    os.fstat(master)
        finally:
            proceed.set()
            unpin.set()
            if 't' in locals():
                t.join(3)
            for fd in pipes:
                os.close(fd)
            if pt.fd >= 0:
                pt.finish()
            os.close(slave)

    def test_finish_waits_for_input_lock_before_closing(self):
        self.assertTrue(hasattr(term_vt, "_user_write"))
        master, slave = os.openpty()
        pt = term_vt.Pty(pid=0, fd=master)
        completed = threading.Event()
        try:
            pt.input_lock.acquire()
            t = threading.Thread(target=lambda: (pt.finish(), completed.set()))
            t.start()
            self.assertFalse(completed.wait(0.05))
            os.fstat(master)
            pt.input_lock.release()
            self.assertTrue(completed.wait(3))
            t.join(3)
            self.assertEqual(pt.fd, -1)
        finally:
            if pt.input_lock.locked():
                pt.input_lock.release()
            if 't' in locals():
                t.join(3)
            if pt.fd >= 0:
                pt.finish()
            os.close(slave)


if __name__ == "__main__":
    unittest.main()


class TestGatewayLaunch(_ResumeModeRoutes):
    """The OpenRouter launcher is user-configured and EMPTY by default: opening or resuming an
    OpenRouter session without it is a 400 with the reason and spawns nothing."""

    def setUp(self):
        super().setUp()
        self._cfg0 = (config.GATEWAY, config.OPENROUTER_LAUNCHER, config.OPENROUTER_SLOTS_FILE)
        self.tmpd = tempfile.mkdtemp()
        self.launcher = os.path.join(self.tmpd, "or-launch")
        with open(self.launcher, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(self.launcher, 0o755)
        config.GATEWAY, config.OPENROUTER_LAUNCHER, config.OPENROUTER_SLOTS_FILE = "anthropic", "", ""
        # An OpenRouter key is saved here (the gateway choice exists); without one a new session runs on Anthropic
        # (tests.test_pending_pty_prompt...test_no_key_openrouter_gateway_runs_plain_claude).
        p = mock.patch.object(term_vt.gateway, "openrouter_enabled", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        config.GATEWAY, config.OPENROUTER_LAUNCHER, config.OPENROUTER_SLOTS_FILE = self._cfg0
        super().tearDown()

    @staticmethod
    def _await_typed(h, injected, timeout=5):
        """Wait (bounded) for the Enter that ends the typed launcher line, when the open succeeded."""
        deadline = time.time() + timeout
        while b"\r" not in b"".join(injected) and h.calls[-1][1] == 200 and time.time() < deadline:
            time.sleep(0.02)

    def _open(self, body):
        """open_pty with spawn + injection faked; returns (handler, spawn_calls, injected_bytes)."""
        spawned, injected = [], []
        h = _FakeHandler()
        with mock.patch.object(term_vt, "spawn", side_effect=lambda cwd, argv, c, r: spawned.append(argv)
                               or term_vt.Pty(tid="gw-%d" % len(spawned), fd=999999)), \
             mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=0), \
             mock.patch.object(term_vt, "_inject_write", side_effect=lambda pt, d: injected.append(d) or True):
            term_vt.open_pty(h, None, dict(body, cwd=self.tmpd))
            # A fresh folder shell is started by a background thread (one terminal per session),
            # so the launcher line is typed after open_pty returns; wait for it while faked.
            self._await_typed(h, injected)
        return h, spawned, b"".join(injected)

    def test_pty_new_openrouter_unconfigured_is_400_and_spawns_nothing(self):
        h, spawned, injected = self._open({"mode": "new", "gateway": "openrouter"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertIn("not configured", obj["error"])
        self.assertIs(obj["openrouter_configured"], False)
        self.assertEqual((spawned, injected), ([], b""))

    def test_pty_resume_openrouter_unconfigured_is_400(self):
        spawned = []
        h = _FakeHandler()
        with mock.patch.object(term_gate, "resume_plan", side_effect=gateway.GatewayError("not configured x")), \
             mock.patch.object(term_vt, "spawn", side_effect=lambda *a: spawned.append(a)):
            term_vt.open_pty(h, None, {"session": "or-sid", "mode": "resume"})
        obj, code = h.calls[-1]
        self.assertEqual(code, 400)
        self.assertEqual(obj, {"error": "not configured x", "openrouter_configured": False})
        self.assertEqual(spawned, [])

    def test_pty_new_follows_config_gateway(self):
        config.OPENROUTER_LAUNCHER = self.launcher
        config.GATEWAY = "openrouter"
        h, _, injected = self._open({"mode": "new"})
        self.assertEqual(h.calls[-1][1], 200)
        self.assertIn(self.launcher.encode(), injected)
        config.GATEWAY = "anthropic"
        d2 = tempfile.mkdtemp()
        h2 = _FakeHandler()
        inj2 = []
        with mock.patch.object(term_vt, "spawn", side_effect=lambda *a: term_vt.Pty(tid="gw-an", fd=999999)), \
             mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=0), \
             mock.patch.object(term_vt, "_inject_write", side_effect=lambda pt, d: inj2.append(d) or True):
            term_vt.open_pty(h2, None, {"mode": "new", "cwd": d2})
            self._await_typed(h2, inj2)
        self.assertRegex(b"".join(inj2), rb"(^|\s|\x15)claude(\s|\r|$)")
        self.assertNotIn(self.launcher.encode(), b"".join(inj2))

    def test_pty_new_body_gateway_overrides_and_invalid_ignored(self):
        config.OPENROUTER_LAUNCHER = self.launcher        # config.GATEWAY stays anthropic
        h, _, injected = self._open({"mode": "new", "gateway": "openrouter"})
        self.assertEqual(h.calls[-1][1], 200)
        self.assertIn(self.launcher.encode(), injected)
        d2 = tempfile.mkdtemp()
        h2, inj2 = _FakeHandler(), []
        with mock.patch.object(term_vt, "spawn", side_effect=lambda *a: term_vt.Pty(tid="gw-bad", fd=999999)), \
             mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt.os, "tcgetpgrp", return_value=0), \
             mock.patch.object(term_vt, "_inject_write", side_effect=lambda pt, d: inj2.append(d) or True):
            term_vt.open_pty(h2, None, {"mode": "new", "cwd": d2, "gateway": "bedrock"})   # ignored -> config
            self._await_typed(h2, inj2)
        self.assertEqual(h2.calls[-1][1], 200)
        self.assertNotIn(self.launcher.encode(), b"".join(inj2))

    def test_retry_with_fork_gateway_error_feeds_note_and_clears_starting(self):
        pt = _bare_pty(tid="gwr1")
        pt.starting = True
        buf = io.StringIO()
        with mock.patch.object(term_gate, "resume_argv", side_effect=gateway.GatewayError("launcher cleared")), \
             mock.patch.object(term_vt, "_fork_child") as fork, \
             contextlib.redirect_stdout(buf):
            term_vt._retry_with_fork(pt, "or-sid", 80, 24)
        fork.assert_not_called()
        self.assertFalse(pt.starting)
        joined = " ".join(" ".join(t for _, t, _ in pt.screen.snapshot(-1)["rows"]).split())
        self.assertIn("launcher cleared", joined)

    def test_retry_with_fork_keeps_or_launcher(self):
        pt = _bare_pty(tid="gwr2")
        with mock.patch.object(term_gate, "resume_argv", return_value=[self.launcher, "--resume", "or-sid"]), \
             mock.patch.object(term_vt, "_fork_child", return_value=(1, 2)) as fork, \
             mock.patch.object(term_vt.threading, "Thread"):
            term_vt._retry_with_fork(pt, "or-sid", 80, 24)
        self.assertEqual(fork.call_args[0][1], [self.launcher, "--resume", "or-sid", "--fork-session"])


class TestIdleSessionLive(unittest.TestCase):
    """Idle TTL vs a session that is still live elsewhere: a viewer-less pty whose foreground is a
    Claude is HELD (not touched, not reaped) while its session's transcript was written within
    max(LIVE_WINDOW, TTL), or its daemon REPL still has tool work. Real provider lookups against a
    temp PROJECTS/roster; only `_foreground_is_claude` (the child is `sleep`) is patched."""

    SID = "11111111-2222-3333-4444-555555555555"

    def setUp(self):
        import shutil
        import tempfile
        self._saved = (config.TERM_IDLE_TTL_MIN, config.LIVE_WINDOW, config.PROJECTS,
                       config.DAEMON_ROSTER, getattr(term_vt, "SESSION_LIVE_RECHECK", None), config.JOBS_DIR)
        self.tmp = tempfile.mkdtemp(prefix="idle-live-")
        config.JOBS_DIR = os.path.join(self.tmp, "jobs")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        config.PROJECTS = os.path.join(self.tmp, "projects")
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        config.DAEMON_ROSTER = os.path.join(self.tmp, "no-roster.json")
        config.LIVE_WINDOW = 60
        term_vt.SESSION_LIVE_RECHECK = 0.2
        self.transcript = os.path.join(config.PROJECTS, "proj", self.SID + ".jsonl")
        self._stop = threading.Event()
        self.addCleanup(self._stop.set)

    def tearDown(self):
        (config.TERM_IDLE_TTL_MIN, config.LIVE_WINDOW, config.PROJECTS, config.DAEMON_ROSTER,
         recheck, config.JOBS_DIR) = self._saved
        if recheck is None:
            if hasattr(term_vt, "SESSION_LIVE_RECHECK"):
                del term_vt.SESSION_LIVE_RECHECK
        else:
            term_vt.SESSION_LIVE_RECHECK = recheck

    def _write(self, age=0.0):
        with open(self.transcript, "a") as fh:
            fh.write("{}\n")
        t = time.time() - age
        os.utime(self.transcript, (t, t))

    def _writer(self, every=0.3):
        """Another terminal driving the session: keep touching the transcript."""
        def run():
            while not self._stop.is_set():
                try:
                    os.utime(self.transcript, None)
                except OSError:
                    pass
                self._stop.wait(every)
        self._write()
        threading.Thread(target=run, daemon=True).start()

    def _pty(self, session=SID, mode="resume"):
        """A viewer-less `sleep` pty. TTL stays large until the labels are in place (the reader
        would otherwise reap before they are set), then `_go` drops it to the test's real TTL."""
        config.TERM_IDLE_TTL_MIN = 30
        pt = term_vt.spawn(os.getcwd(), ["sleep", "30"], 80, 24)
        pt.mode, pt.session = mode, session
        self.addCleanup(lambda: (pt.kill(), _drain(pt, 5)))
        return pt

    def _go(self, ttl):
        config.TERM_IDLE_TTL_MIN = ttl

    def _fg(self, value=True):
        p = mock.patch.object(term_vt, "_foreground_is_claude", return_value=value)
        p.start()
        self.addCleanup(p.stop)

    def _roster(self):
        me = os.getpid()
        with open(config.DAEMON_ROSTER, "w") as fh:
            json.dump({"supervisorPid": me,
                       "workers": {"x": {"pid": me, "sessionId": self.SID, "replPid": me}}}, fh)

    def _job(self, inflight):
        os.makedirs(os.path.join(config.JOBS_DIR, "x"), exist_ok=True)
        with open(os.path.join(config.JOBS_DIR, "x", "state.json"), "w") as fh:
            json.dump({"sessionId": self.SID, "inFlight": inflight}, fh)

    def _held(self, inflight, fg=True):
        self._fg(fg)
        self._write(age=config.LIVE_WINDOW + 600)
        self._roster()
        self._work([])
        self._job(inflight)
        pt = self._pty()
        self._go(0.001)
        return pt

    def _work(self, kids):
        me = os.getpid()
        p = mock.patch.object(term_vt, "_claude_work_children",
                              side_effect=lambda pid: kids if pid == me else [])
        p.start()
        self.addCleanup(p.stop)

    def test_U1_live_elsewhere_session_holds_off_reap(self):
        self._fg()
        self._writer()
        pt = self._pty()
        self._go(0.001)
        time.sleep(2.5)
        self.assertFalse(pt.done, "a session written to in the last seconds was idle-reaped")

    def test_U2_quiet_session_is_reaped(self):
        self._fg()
        self._write(age=config.LIVE_WINDOW + 5)
        pt = self._pty()
        self._go(0.001)
        self.assertTrue(_drain(pt, 15).done, "a quiet session's pty was held forever")

    def test_U3a_forked_dedicated_copy_ignores_parent_liveness(self):
        self._fg()
        self._writer()
        pt = self._pty()
        pt.forked = True
        self._go(0.001)
        self.assertTrue(_drain(pt, 5).done, "a forked copy was kept alive by its parent's writes")

    def test_U3b_forked_folder_fg_ignores_parent_liveness(self):
        self._fg()
        self._writer()
        pt = self._pty(session="", mode="")
        pt.folder = True
        pt.fg = {"session": self.SID, "mode": "resume", "started": time.time(), "forked": True}
        self._go(0.001)
        self.assertTrue(_drain(pt, 5).done, "a forked folder fg was kept alive by its parent's writes")

    def test_U4_live_session_bare_shell_is_reaped(self):
        self._fg(False)
        self._writer()
        pt = self._pty()
        self._go(0.001)
        self.assertTrue(_drain(pt, 5).done, "a bare shell was held by a live session id")

    def test_U5a_daemon_repl_tool_work_holds_off_reap(self):
        self._fg()
        self._write(age=config.LIVE_WINDOW + 600)
        self._roster()
        self._work([1])
        pt = self._pty()
        self._go(0.001)
        time.sleep(2.5)
        self.assertFalse(pt.done, "a daemon REPL with tool work was idle-reaped")

    def test_U5b_daemon_repl_idle_is_reaped(self):
        self._fg()
        self._write(age=config.LIVE_WINDOW + 600)
        self._roster()
        self._work([])
        pt = self._pty()
        self._go(0.001)
        self.assertTrue(_drain(pt, 20).done, "an idle daemon REPL held the pty")

    def test_U5c_background_shell_inflight_without_child_is_reaped(self):
        pt = self._held({"tasks": 1, "kinds": ["local_bash"]})
        self.assertTrue(_drain(pt, 20).done, "a stale local_bash in-flight count held the pty with no ps child")

    def test_U5d_monitor_inflight_without_child_is_reaped(self):
        pt = self._held({"tasks": 1, "kinds": ["monitor"]})
        self.assertTrue(_drain(pt, 20).done, "a stale monitor in-flight count held the pty with no ps child")

    def test_U5e_background_agent_live_holds_off_reap(self):
        pt = self._held({"tasks": 1, "kinds": ["local_agent"]})
        time.sleep(2.5)
        self.assertFalse(pt.done, "a job with a live background agent was idle-reaped")

    def test_U5f_drained_job_is_reaped(self):
        pt = self._held({"tasks": 1, "kinds": ["local_agent"]})
        time.sleep(2.5)
        self.assertFalse(pt.done)
        self._job({"tasks": 0, "queued": 1, "kinds": ["local_agent"]})
        self.assertTrue(_drain(pt, 5).done, "a drained job kept the pty held")
        pt2 = self._pty()
        self._job({"tasks": 1, "kinds": ["local_agent", "artifact_watch"], "drainableMonitors": 1})
        self._go(0.001)
        self.assertTrue(_drain(pt2, 5).done, "an artifact watch (drainable) held the pty")

    def test_U5g_bare_shell_with_inflight_job_is_reaped(self):
        pt = self._held({"tasks": 1, "kinds": ["local_agent"]}, fg=False)
        self.assertTrue(_drain(pt, 5).done, "a bare shell was held by a job's in-flight work")

    def test_U5h_unlatched_new_pty_latches_then_holds(self):
        """No dashboard polling: the reaper itself must latch a `new` pane's session id first."""
        self._fg()
        self._write(age=config.LIVE_WINDOW + 600)
        self._roster()
        self._work([])
        self._job({"tasks": 1, "kinds": ["local_agent"]})
        pt = self._pty(session="", mode="new")
        with term_vt._LOCK:
            term_vt.PTYS[pt.id] = pt
        self.addCleanup(lambda: term_vt.PTYS.pop(pt.id, None))
        self._go(0.001)
        with mock.patch("bob.providers.claude.newest_session_in_cwd", return_value=self.SID):
            time.sleep(2.5)
        self.assertEqual(pt.spawned, self.SID)
        self.assertFalse(pt.done, "an unlatched new pane with an in-flight agent was reaped")

    def test_U6_sessionless_pty_never_probes(self):
        self._fg()
        self._writer()
        pt = self._pty(session="", mode="resume")
        self._go(0.001)
        with mock.patch("bob.providers.claude.session_last_active", create=True) as sla, \
             mock.patch("bob.providers.claude.daemon_repl_pid", create=True) as drp, \
             mock.patch("bob.providers.claude.job_inflight", create=True) as jif:
            self.assertTrue(_drain(pt, 5).done)
        sla.assert_not_called()
        drp.assert_not_called()
        jif.assert_not_called()

    def test_U7_pty_session_ids_table(self):
        S, X = "S", "X"

        def mk(**kw):
            p = term_vt.Pty()
            for k, v in kw.items():
                setattr(p, k, v)
            return p
        ids = term_vt._pty_session_ids
        self.assertEqual(ids(mk(folder=True, fg={"session": S, "mode": "resume"})), (S,))
        self.assertEqual(ids(mk(folder=True, spawned=X, fg={"session": "", "mode": "new"})), ())   # spawned is an EARLIER job's id: never fall back
        self.assertEqual(ids(mk(folder=True, spawned=X, fg={"session": S, "forked": True})), ())
        self.assertEqual(ids(mk(folder=True, spawned=X, fg=None)), (X,))
        self.assertEqual(ids(mk(folder=True, session=S, mode="resume", fg=None)), ())   # never pt.session
        self.assertEqual(ids(mk(mode="resume", session=S)), (S,))
        self.assertEqual(ids(mk(mode="new", spawned=X, session="")), (X,))
        self.assertEqual(ids(mk(mode="resume", session=S, spawned=S)), (S,))            # deduped
        self.assertEqual(ids(mk(mode="resume", session=S, forked=True)), ())
        self.assertEqual(ids(mk(mode="cwd")), ())

    def test_U8a_window_uses_live_window(self):
        self._fg()
        config.LIVE_WINDOW = 5
        self._write()
        t0 = time.time()
        pt = self._pty()
        self._go(0.001)
        time.sleep(max(0, t0 + 3 - time.time()))
        self.assertFalse(pt.done, "reaped inside LIVE_WINDOW")
        # Generous upper bound: the reaper ticks once a second and the full gate runs ~100
        # modules in parallel, so 4 s of slack past the 5 s window flaked under load. The
        # property under test is the LOWER bound above (never reaped inside the window).
        self.assertTrue(_wait_for(lambda: pt.done, max(0, t0 + 20 - time.time())),
                        "still held long after LIVE_WINDOW")

    def test_U8c_session_live_boundary_is_live_window(self):
        self._fg()
        config.LIVE_WINDOW = 5
        self._write(age=4.5)
        pt = self._pty()
        config.TERM_IDLE_TTL_MIN = 0.001      # _pty set 30 min; the window must come from LIVE_WINDOW
        self.assertTrue(term_vt._session_live(pt, time.time()))
        self._write(age=5.5)
        self.assertFalse(term_vt._session_live(pt, time.time()))

    def test_U8b_window_uses_ttl_when_larger(self):
        self._fg()
        config.LIVE_WINDOW = 1
        self._write()
        t0 = time.time()
        pt = self._pty()
        self._go(0.1)                                   # 6s TTL > LIVE_WINDOW
        time.sleep(max(0, t0 + 4 - time.time()))
        self._write()                                   # one write at t0+4
        time.sleep(max(0, t0 + 7.5 - time.time()))
        self.assertFalse(pt.done, "window ignored the larger TTL")
        self.assertTrue(_wait_for(lambda: pt.done, max(0, t0 + 14 - time.time())))

    def test_U9_hold_does_not_touch_idle_clock(self):
        self._fg()
        self._writer()
        pt = self._pty()
        self.assertTrue(_wait_for(lambda: pt._act_v is not None, 2))
        before = pt.last_active
        self._go(0.001)
        # the reader's select wakes once a second; poll for the hold itself rather than a fixed
        # sleep (a loaded box can starve the reader past 1.5s), then let one more tick pass
        self.assertTrue(_wait_for(lambda: pt.last_hold == "live", 10), "reap never deferred on live")
        time.sleep(0.5)
        self.assertFalse(pt.done)
        self.assertEqual(pt.last_active, before, "a hold must not reset the idle clock")
        self.assertEqual(pt.last_hold, "live")

    def test_session_live_probe_is_rate_limited(self):          # U10
        self._fg()
        self._writer()
        term_vt.SESSION_LIVE_RECHECK = 30.0
        with mock.patch.object(term_vt, "_session_live", side_effect=term_vt._session_live) as sl:
            pt = self._pty()
            self._go(0.001)
            time.sleep(3.5)
            self.assertFalse(pt.done)
            self.assertEqual(sl.call_count, 1, "the held pty was re-probed inside SESSION_LIVE_RECHECK")


def _retarget_violations(source):
    """Check each lexical function, including nested functions, independently."""
    import ast

    class Scan(ast.NodeVisitor):
        def __init__(self):
            self.classes = []
            self.functions = []
            self.mutations = {}
            self.calls = {}

        def visit_ClassDef(self, node):
            self.classes.append(node.name)
            self.generic_visit(node)
            self.classes.pop()

        def visit_FunctionDef(self, node):
            name = '.'.join(self.classes + self.functions + [node.name])
            self.functions.append(node.name)
            self.mutations.setdefault(name, [])
            self.calls.setdefault(name, set())
            self.generic_visit(node)
            self.functions.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def owner(self):
            return '.'.join(self.classes + self.functions)

        def visit_Call(self, node):
            if self.functions and isinstance(node.func, ast.Name):
                self.calls[self.owner()].add(node.func.id)
            self.generic_visit(node)

        def visit_Attribute(self, node):
            if (self.functions and isinstance(node.ctx, ast.Store)
                    and node.attr in {'fd', 'pid', 'child', 'child_pid', 'child_fd',
                                      'fg', 'closing', 'session', 'spawned'}):
                self.mutations[self.owner()].append(node.lineno)
            self.generic_visit(node)

        def visit_Subscript(self, node):
            if (self.functions and isinstance(node.ctx, ast.Store)
                    and isinstance(node.slice, ast.Constant) and node.slice.value == 'session'
                    and (isinstance(node.value, ast.Name) and node.value.id == 'fg'
                         or isinstance(node.value, ast.Attribute) and node.value.attr == 'fg')):
                self.mutations[self.owner()].append(node.lineno)
            self.generic_visit(node)

    scan = Scan()
    scan.visit(ast.parse(source))
    violations = {}
    for name, lines in scan.mutations.items():
        # Screen.fg is a terminal COLOR, never a pane; Pty.__init__ is unpublished initialization.
        if name.startswith('Screen.') or name == 'Pty.__init__':
            continue
        if lines and not scan.calls[name].intersection({'_retarget', '_install_child'}):
            violations[name] = lines
    return violations


class TestPaneWriteGeneration(unittest.TestCase):
    def test_every_retargeting_function_including_nested_is_guarded(self):
        from pathlib import Path
        source = Path(term_vt.__file__).read_text()
        self.assertEqual(_retarget_violations(source), {})
        # A call in the parent must not conceal a missing call in a nested rollback.
        bad = 'def outer(fp):\n _retarget(fp)\n def release():\n  fp.fg, x = None, 1\n'
        self.assertEqual(_retarget_violations(bad), {'outer.release': [4]})
        bad = 'def f(pt, fg):\n pt.pid += 1\n fg["session"] = "new"\n'
        self.assertEqual(_retarget_violations(bad), {'f': [2, 3]})

    def test_install_waits_for_input_lock_then_swaps_and_retires_old_fd(self):
        old, old_peer = os.pipe()
        new, new_peer = os.pipe()
        pt = term_vt.Pty(pid=11, fd=old, screen=Screen())
        entered, done = threading.Event(), threading.Event()
        result = []
        def install():
            entered.set()
            result.append(term_vt._install_child(pt, 22, new, Screen(), 'new', forked=True))
            done.set()
        pt.input_lock.acquire()
        thread = threading.Thread(target=install)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertFalse(done.wait(.1))
            self.assertEqual((pt.pid, pt.fd, pt.write_gen), (11, old, 0))
        finally:
            pt.input_lock.release()
            thread.join(3)
        try:
            self.assertFalse(thread.is_alive())
            self.assertEqual(result, [True])
            self.assertEqual((pt.pid, pt.fd, pt.write_gen, pt.forked), (22, new, 1, True))
            with self.assertRaises(OSError):
                os.fstat(old)
        finally:
            for fd in (old_peer, new, new_peer):
                os.close(fd)

    def test_install_timeout_does_not_publish_and_pinned_old_fd_is_parked(self):
        old, old_peer = os.pipe()
        new, new_peer = os.pipe()
        pt = term_vt.Pty(pid=11, fd=old, screen=Screen())
        try:
            with term_vt._LOCK:
                self.assertEqual(term_vt._pin_fd(pt), old)
            pt.input_lock.acquire()
            try:
                with mock.patch.object(term_vt, 'INPUT_LOCK_WAIT', .01):
                    self.assertFalse(term_vt._install_child(pt, 22, new, Screen(), 'new'))
                self.assertEqual((pt.pid, pt.fd, pt.write_gen), (11, old, 0))
            finally:
                pt.input_lock.release()
            self.assertTrue(term_vt._install_child(pt, 22, new, Screen(), 'new'))
            self.assertIn(old, pt.fd_parked)
            os.fstat(old)
            with term_vt._LOCK:
                term_vt._unpin_fd(pt, old)
            self.assertNotIn(old, pt.fd_parked)
            with self.assertRaises(OSError):
                os.fstat(old)
        finally:
            for fd in (old_peer, new, new_peer):
                os.close(fd)

    def test_swap_release_restore_and_clear_each_retarget(self):
        for restore in (True, False):
            with self.subTest(restore=restore):
                old = {'session': 'old', 'mode': 'resume'}
                pt = term_vt.Pty(pid=1, screen=Screen())
                pt.folder, pt.fg, pt.ident = True, old, {'pgid': 0}
                cand = {'fg': old, 'pg': 0, 'kind': 'thin'}
                with mock.patch.object(term_vt, '_pane_sid', return_value=('old', 'live')), \
                     mock.patch.object(term_vt, '_fg_pgid', return_value=0), \
                     mock.patch.object(term_vt, '_folder_wait_prompt', return_value=not restore), \
                     mock.patch.object(term_vt, '_inject_argv', return_value=(False, 'failed')):
                    self.assertIsNone(term_vt._swap_in(pt, cand, 'new', ['claude'], False, 80, 24))
                self.assertEqual(pt.write_gen, 2)  # initial claim plus rollback
                self.assertIs(pt.fg, old if restore else None)

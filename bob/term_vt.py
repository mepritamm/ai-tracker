"""Tier 3's pure VT100/xterm screen emulator: bytes in, changed-row grid out.

`Screen` has NO pty, NO server, NO browser dependency -- it is a self-contained state machine
that turns a byte stream (whatever a PTY would hand you) into a 2-D character grid plus cursor
and mode state, and reports only the rows that changed since a given version. That is the whole
point of building it first: it is fully unit-testable, and the PTY/route/JS plumbing that another
agent adds on top of it is mechanical.

## The `snapshot(since)` contract -- read this before writing a client against it

    Screen(cols, rows).snapshot(since) -> {
        "v": int,                    # current version counter (monotonic, bumps on any row change)
        "rows": [[row_index, text, runs], ...],   # only rows whose content changed after `since`
        "cursor": [row, col],        # always current, regardless of `since` -- 0-based
        "alt": bool,                 # True while the alternate screen buffer is active
        "cursor_visible": bool,      # DECTCEM (`?25`) -- always current, regardless of `since`
        "bracketed_paste": bool,     # DEC private mode `?2004` -- always current, regardless of `since`
        "mouse": {"mode": int, "sgr": bool},  # mouse-reporting REQUEST state -- always current,
                                      # regardless of `since`. `mode` is 0 (no tracking) or the DEC
                                      # private mode number of whichever tracking mode is currently
                                      # in effect (1000/1002/1003, most inclusive wins -- see
                                      # `_dispatch_private`). `sgr` reflects `?1006` independently.
                                      # The emulator only TRACKS the request; it generates no mouse
                                      # events itself -- that is the client's job.
        "focus_events": bool,        # DEC private mode `?1004` -- always current, regardless of
                                      # `since`. Tracked exactly like `bracketed_paste`/`mouse`: the
                                      # emulator only records that a program asked for focus in/out
                                      # reports (`ESC[I`/`ESC[O`); generating those from actual
                                      # browser focus/blur events is the client's job.
        "bell": int,                 # monotonic count of BEL (\\x07) bytes fed so far, never reset
    }

- Pass `since=-1` for a full redraw (every row, since every row's stamp is >= 0). Pass the `v`
  you last received to get only what changed since then.
- `row_index` is 0-based.
- `text` is the row's characters (each character occupies exactly one display column -- see
  "wide characters" below), right-trimmed of any *trailing* cells that are both a plain space
  AND carry no SGR styling. Trailing cells that are styled (e.g. a colour-filled blank block at
  the end of a status line) are NOT trimmed, because a `runs` entry may reference them -- the
  painter must pad any un-covered columns after `text` with the row's background colour, not
  assume blank-uncolored.
- `runs` is a list of `[start_col, end_col, code]` (end exclusive, both 0-based), only for
  stretches of the row that carry NON-default SGR styling. A column not covered by any run is
  plain/default styling. `code` is a semicolon-joined SGR parameter string -- exactly what you'd
  place between `ESC[` and `m` to reproduce that cell's style -- built in this FIXED order:
  attribute codes present from {1 bold, 2 dim, 3 italic, 4 underline, 5 blink, 7 reverse,
  9 strike}, then the foreground code (`30`-`37`, `90`-`97`, `38;5;N`, or `38;2;R;G;B`), then the
  background code (`40`-`47`, `100`-`107`, `48;5;N`, or `48;2;R;G;B`). `code` is never empty --
  an empty/default style never produces a run.

## `v` is monotonic FOR THE LIFE OF THE OBJECT -- reset and resize included

`v` only ever increases: `ESC c` (RIS), `resize()` and alt-screen switches all bump it and stamp
every row dirty, rather than starting a new counter. A viewer holding `since=N` must never be
told "nothing changed" while the grid is being repainted underneath it, and RIS is exactly what
a user types (`reset`) when the screen already looks wrong.

## Scrollback -- `history(offset, count)`, read this before writing a client against it

`Screen` retains up to `SCROLLBACK_MAX` lines of the PRIMARY screen's history, appended by
`_scroll_up` as rows fall off the top, and readable via `history()` (see that method's own
docstring for the exact offset/count contract). Two rules make this behave like a real terminal
rather than a second copy of the live grid:

- **Alt-screen output never enters scrollback.** `vim`/`top`/`less` run on the alternate screen;
  a real terminal does not pollute your history with their repaints, so any row scrolled while
  `self.alt` is true is discarded, never retained.
- **Only a scroll whose region starts at row 0 enters history.** A `DECSTBM` region with
  `scroll_top > 0` (a pager's fixed status line, a split) scrolling is a REDRAW of that region,
  not new history -- exactly the DECSTBM-vs-full-screen distinction the module already draws for
  `IL`/`DL` above. Only `scroll_top == 0` means "this is the top of the screen actually scrolling
  away", which is what a shell prompt or a pager's main pane does.
- **Retained lines are immutable.** Each entry is encoded (`text`, `runs`) via `_encode_row` at
  the moment it leaves the screen, not stored as a live cell reference -- a later SGR change or
  an erase to the grid can never retroactively alter a line already in history.
- **`history()` never touches `v`/`row_v`.** It is a pure read over `self.scrollback`, entirely
  outside the `snapshot()` diff protocol -- see "`v` is monotonic" below, which this must never
  violate.
- **`ESC c` (RIS) keeps scrollback.** Real xterm's hard reset clears the visible grid and cursor
  state but does not discard terminal history; `_reset()` preserves `self.scrollback` across the
  reinitialization for the same reason it preserves `v` and `pending_replies`.

## `pop_replies()` -- the one thing that flows back TOWARDS the child

Some sequences are questions, not commands: `ESC[6n` asks where the cursor is, `ESC[c` / `ESC[>c`
ask what the terminal is, and a real program (`vim`, every startup) BLOCKS until it gets an
answer. `Screen` owns no file descriptor, so it accumulates the answer in `pending_replies` and
whoever owns the pty drains it with `pop_replies()` after each `feed()` and writes the bytes back
to the master fd -- see `_reader`. A caller that never drains is not corrupted, just mute: the
buffer is capped at `MAX_REPLIES`.

## Explicitly out of scope -- accepted and consumed, never left to corrupt the stream

These are parsed just far enough to find their terminator and are then silently discarded; they
never reach the grid and never leave dangling bytes for the next character to inherit:

- **Mouse reporting**: private CSI modes `?1000` (press/release), `?1002` (press/release + drag),
  `?1003` (any motion) and `?1006` (SGR extended coordinates) are TRACKED and published via
  `snapshot()`'s `mouse` field -- the emulator records which mode a program asked for, nothing
  more. It does not encode or emit mouse events itself; generating those from actual mouse input
  is the client's job. `?1005` and `?1015` (the utf8 and urxvt coordinate encodings) remain
  genuinely out of scope: consumed as no-op private-mode set/reset, same as any unrecognized code.
- **Focus reporting** (`?1004`): TRACKED and published via `snapshot()`'s `focus_events` field,
  exactly like `bracketed_paste` and `mouse` above -- the emulator records that a program asked
  for `ESC[I`/`ESC[O` focus in/out reports, nothing more; generating those from actual browser
  focus/blur events is the client's job.
- **`?2031`**: Claude Code sets this at startup (confirmed by a raw pty capture -- see this
  session's ground truth). What it MEANS was not determined, and no meaning is guessed here: it
  is consumed as an unrecognized private mode set/reset, same as any other unknown code -- a
  harmless no-op, not a tracked field.
- **Sixel / other graphics** (DCS `ESC P ... ST`, and the sibling string types SOS `ESC X`, PM
  `ESC ^`, APC `ESC _`): the whole string is scanned for its terminator (`ESC \\` or `BEL`) and
  thrown away as one unit, so binary payload inside it (which can legitimately contain bytes
  that look like other escape codes) does not desync the parser.
- **Wide characters (CJK / emoji double-width) and combining marks**: not implemented -- every
  decoded Unicode code point is treated as exactly one display column, and a combining mark
  (including emoji variation selector U+FE0F) occupies its own cell instead of joining the
  character before it. Columns after such a character visually misalign; this is a known,
  deliberate gap, not a bug, and it is the ONE row on which this emulator still disagrees with
  `pyte` across the real captured streams in `tests/fixtures/`.
- **Every OSC beyond title-set** (`ESC ] 0 ;` / `ESC ] 2 ;`, terminated by `BEL` or `ESC \\`):
  the title text is captured onto `self.title` (not part of `snapshot()` -- it's outside the
  documented contract but harmless to expose); any other OSC number is consumed and discarded.

## Erase uses the currently-active SGR, not a hard default

`EL`/`ED` fill erased cells with a space carrying the CURRENTLY ACTIVE style, exactly like a real
terminal -- this is what lets a TUI set a background colour and then clear-to-paint it. A blank
row is therefore not always `text=""` with no runs: if the erase happened under an active
background colour, the erased cells are styled blanks and will show up as a run over otherwise
empty `text` (see the `runs`-vs-trailing-trim rule above). A fresh, never-erased cell (from
`__init__` or from growing past what was ever written) is always plain default.

## Split reads are load-bearing, not an edge case

A real PTY read can split ANY multi-byte unit -- an escape sequence, a UTF-8 character -- at any
byte boundary. `feed()` keeps unconsumed trailing bytes in `self._pending` and re-prepends them to
the next call, so an escape sequence or a UTF-8 code point split across two `feed()` calls parses
identically to one that arrived whole. Malformed UTF-8 is decoded with `errors="replace"` rather
than raising.

## The PTY routes below -- an UNRESTRICTED shell, and that is deliberate

`Screen` above is pure and safe by construction: bytes in, grid out, no side effects. Everything
below it is not. `POST /api/term/pty` starts a REAL shell (or `claude --resume <sid>`) on the
machine running this server; `POST /api/term/keys` writes whatever bytes the caller sends straight
into that shell's stdin. There is no allowlist here -- unlike Tier 2 (`term_run.py`), an allowlist
would defeat the entire point of a terminal -- so once a caller can reach these routes they can run
anything this server's own OS user can run.

**The only thing standing between a caller and that shell is `term_gate.guard()`**:
`BOB_TERMINAL=1` *and* a configured `BOB_AUTH`, plus a same-origin check on POSTs. There is
DELIBERATELY NO loopback / `127.0.0.1` check here, and no `BOB_TERMINAL_REMOTE` escape hatch
either -- both appeared in the original plan (docs/terminal-tiers-plan.md Sec 5 rule 4) and both
were removed on an explicit, informed decision, recorded in that same file's ERRATA section: a
loopback check is not a security boundary once `make tunnel` is in the picture, because
`cloudflared` terminates on this machine and dials the server over loopback, so EVERY request that
arrives through the public tunnel also presents `client_address[0] == "127.0.0.1"` and would sail
straight through such a check. Tier 1 demonstrated this concretely with an equivalent forwarder
before Tier 3 was built. Adding the check back "to be safe" would not make anything safer; it would
only make it easier for the next reader to believe there is a network boundary here where there is
none, which is worse than having no check at all.

**What this means concretely.** Anyone who can reach this server's HTTP port AND knows
`BOB_AUTH` gets a real, interactive shell as this server's own user -- the same whether they
are on localhost, on the LAN, or on the far end of a Cloudflare tunnel. `BOB_AUTH` is not "a
login" here; while `BOB_TERMINAL=1` is set, it is the entire perimeter, and it deserves the
seriousness of a root password, not a dashboard password. The user was told this in exactly these
terms and chose it anyway, on the stated grounds that the tunnel URL and the credential are both
rotated regularly. That tradeoff is theirs to make; do not silently "fix" it back.
"""

import base64
import calendar
import collections
import contextlib
import json
import os
import pty
import queue
import re
import select
import shlex
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid

from . import config, gateway, models, server, store, term_gate, term_run
# Circular by design, exactly like term_run's own import of `server` -- see that module's
# docstring comment. server.py's bottom-of-file loader imports this module by name, and this
# module registers its routes back into server.EXTRA_GET/EXTRA_POST. Safe because those two dicts
# are created near the top of server.py, long before the loader runs. term_run is imported for its
# strip_git_env -- the single source of truth for "what git environment must not survive into a
# spawned child" -- reused here rather than duplicated (see strip_git_env's own docstring for why
# duplicating it would be a bug waiting to happen).

TAB_STOP = 8

MAX_PENDING = 4096
"""Hard cap on the unconsumed tail `feed()` will carry across calls (B3).

A legitimate OSC/DCS/SOS/PM/APC string is short -- a title, a termcap query, a sixel frame.
An UNTERMINATED one is not: `_handle_string_seq` finds no BEL/ST, returns None, and every
subsequent byte of the stream is buffered forever with the screen frozen behind it. That is not
hypothetical -- of 447 real binaries under /bin and /usr/bin, four contain a stray DCS
introducer (`/bin/sh` has one at offset 87584), so a plain `cat /bin/sh` in a terminal used to
wedge the emulator permanently and grow `_pending` without bound. Past this many bytes we give
up on the sequence instead of on the stream: the introducer is discarded and parsing resumes as
ordinary text from just after it (see `Screen.resyncs`)."""

MAX_REPLIES = 8192
"""Cap on un-drained DSR/DA reply bytes (B7). The reader loop drains after every `feed()`, so
this only matters if nobody ever calls `pop_replies()` -- a `Screen` used bare in a test, or a
pty whose write side died. Bounded rather than unbounded is the whole point."""

RAW_BOOT_SCROLLBACK = 1000

SCROLLBACK_MAX = 5000
"""ponytail: hard cap on retained scrollback lines per `Screen` (primary screen only -- see
`Screen._scroll_up`). Each retained line is a `(text, runs)` pair, small on its own, but a
`Screen` can live for the life of a long-running PTY session and a busy `make check` alone
scrolls thousands of lines past in seconds. 5000 lines is generous headroom over real xterm's
own default (1000) while keeping worst-case memory bounded and independent of session length."""


def _blank_row(cols):
    return [(" ", "")] * cols


_Save = collections.namedtuple("_Save", "r c attrs origin")
"""What DECSC (`ESC 7`) actually saves, and what DECRC (`ESC 8`) actually restores.

Position ALONE is the bug B5 fixes: DECSC saves the graphic rendition and the origin-mode flag
too, so a TUI that does `ESC 7`, paints a coloured status bar, then `ESC 8` expects its previous
colour back -- restoring only (r, c) leaves the status bar's background smeared across everything
it writes next. xterm's `?1049` is defined in terms of DECSC/DECRC, so it inherits this.
"""


class Screen:
    """A VT100/xterm-ish terminal screen. `feed(bytes)` is the only mutator; `snapshot(since)`
    is the only reader that matters to a caller (see module docstring for its exact shape)."""

    def __init__(self, cols=100, rows=30):
        self.cols = cols
        self.rows = rows

        self.primary = [_blank_row(cols) for _ in range(rows)]
        self.alt_grid = None
        self.grid = self.primary
        self.alt = False
        # One save slot PER BUFFER, indexed by int(self.alt) -- xterm keeps a separate saved
        # cursor for the normal and the alternate screen, and sharing one slot means a TUI that
        # does ESC 7 inside the alt screen silently overwrites the position `?1049l` will later
        # restore the primary screen to. Each entry is the full DECSC record (see `_save_cursor`),
        # not just a position: DECSC saves the SGR attributes and origin mode too.
        self._saves = [None, None]

        self.cur_r = 0
        self.cur_c = 0
        self.pending_wrap = False

        self.scroll_top = 0
        self.scroll_bot = rows - 1

        self.autowrap = True
        self.app_cursor = False
        self.app_keypad = False
        self.cursor_visible = True
        self.bracketed_paste = False   # DEC private mode `?2004` -- reported in snapshot(), the
                                        # actual ESC[200~/201~ wrapping is the client's job
        self.focus_events = False      # DEC private mode `?1004` -- reported in snapshot(), the
                                        # actual ESC[I/ESC[O focus in/out reports are the client's
                                        # job (mirrors bracketed_paste/mouse exactly)
        self._mouse_1000 = False       # DEC private modes `?1000`/`?1002`/`?1003` -- tracked
        self._mouse_1002 = False       # independently so that layering (e.g. disabling 1003
        self._mouse_1003 = False       # while 1002 is still on) falls back correctly; see
                                        # `_update_mouse_mode`
        self.mouse_mode = 0            # computed from the three flags above -- 0, or the DEC
                                        # number of the most inclusive mode currently enabled;
                                        # reported in snapshot(), no events generated here
        self.mouse_sgr = False         # DEC private mode `?1006` (SGR extended coordinates) --
                                        # independent of mouse_mode, reported in snapshot()
        self.origin_mode = False    # DECOM (`?6`): row params are relative to the scroll region

        self.title = ""
        self.bell = 0    # monotonic count of BEL (\x07) bytes fed; a client-side event stream,
                          # not screen state -- survives RIS (_reset), never rewound. See snapshot().

        # current SGR attribute state
        self.bold = self.dim = self.italic = self.underline = False
        self.blink = self.reverse = self.strike = False
        self.fg = None
        self.bg = None
        self._cur_code = ""

        self.v = 0
        self.row_v = [0] * rows
        self._bumped = False   # has this feed() call already bumped self.v?

        # Primary-screen scrollback: rows pushed here by `_scroll_up` as they fall off the top,
        # oldest at the LEFT, most-recently-scrolled (i.e. closest to the live top row) at the
        # RIGHT. Bounded by SCROLLBACK_MAX -- appending past that silently drops the oldest.
        self.scrollback = collections.deque(maxlen=SCROLLBACK_MAX)

        self._pending = b""    # unconsumed tail bytes across feed() calls (bounded: MAX_PENDING)
        self.resyncs = 0       # how many times an over-long unterminated sequence was abandoned
        self.pending_replies = bytearray()   # DSR/DA answers owed to the child; see pop_replies

    # ---------------------------------------------------------------- public

    def feed(self, data):
        """Parse ANSI and mutate the grid. The only entry point."""
        if self._pending:
            data = self._pending + data
            self._pending = b""
        self._bumped = False

        n = len(data)
        i = 0
        while i < n:
            b = data[i]
            if b == 0x1B:  # ESC
                consumed = self._handle_escape(data, i)
                if consumed is None:      # incomplete -- need more bytes
                    if n - i > MAX_PENDING:
                        # Not "more is coming" -- this sequence has no terminator in a whole
                        # MAX_PENDING of stream, so waiting for one freezes the screen forever
                        # (B3). Abandon the introducer, keep the stream: resume the parse right
                        # after `ESC <type>` as ordinary text.
                        self.resyncs += 1
                        i += 2 if n - i >= 2 else 1
                        continue
                    self._pending = bytes(data[i:])
                    return
                i += consumed
            elif b < 0x20:
                i += self._handle_control(b)
            else:
                consumed = self._handle_text(data, i, n)
                if consumed is None:      # incomplete UTF-8 char -- need more bytes
                    self._pending = bytes(data[i:])
                    return
                i += consumed

    def pop_replies(self):
        """Bytes the terminal owes the child, drained (B7).

        A `Screen` is an output device with one narrow input duct: some sequences are QUESTIONS
        (`ESC[6n` "where is the cursor?", `ESC[>c` "what are you?") and a real program BLOCKS
        waiting for the answer -- `vim` sends both on startup. Answering is not the parser's job
        to perform (it owns no fd), so it accumulates the answer here and whoever owns the pty
        writes it back after each `feed()`; see `_reader`. Returns b"" when nothing is owed.
        """
        out = bytes(self.pending_replies)
        del self.pending_replies[:]
        return out

    def _reply(self, data):
        if len(self.pending_replies) + len(data) <= MAX_REPLIES:
            self.pending_replies += data

    def snapshot(self, since):
        """Rows changed since version `since`, plus
        cursor/alt/cursor_visible/bracketed_paste/mouse/focus_events/bell.

        The last six are screen (or client-event) STATE, not row diffs -- like `cursor` and
        `alt`, they are always the CURRENT value regardless of `since`, never filtered by it.
        """
        rows_out = []
        for r in range(self.rows):
            if self.row_v[r] > since:
                rows_out.append(self._row_entry(r))
        return {
            "v": self.v, "rows": rows_out, "cursor": [self.cur_r, self.cur_c], "alt": self.alt,
            "cursor_visible": self.cursor_visible, "bracketed_paste": self.bracketed_paste,
            "mouse": {"mode": self.mouse_mode, "sgr": self.mouse_sgr},
            "focus_events": self.focus_events,
            "bell": self.bell,
        }

    @property
    def scrollback_len(self):
        """How many lines are currently retained -- cheap, for a client sizing a scrollbar
        without paying for a full `history()` call."""
        return len(self.scrollback)

    def history(self, offset: int, count: int) -> dict:
        """Rows from scrollback, for a viewport scrolled `offset` lines above the live top.

        offset=0 means the live viewport (return nothing; the caller uses snapshot()).
        offset=N returns the `count` rows whose bottom edge sits N lines above the live
        viewport's top row -- i.e. what the user sees after scrolling up N lines.
        Clamped: an offset beyond what is retained returns the oldest rows available.

        Returns {"rows": [[i, text, runs], ...], "total": int, "offset": int}
          rows   -- `i` is the row index WITHIN THE RETURNED VIEW (0..count-1), not an
                    absolute history index; text/runs use exactly the same encoding as
                    snapshot() (text is RIGHT-TRIMMED of trailing default-styled cells,
                    runs are [[start, end_exclusive, sgr_param_string], ...]).
          total  -- how many lines are currently retained (so the client can size a scrollbar)
          offset -- the offset actually used after clamping (may be < the one requested)

        Pure read: never touches `self.v`, `self.row_v` or anything `snapshot()`/the diff
        protocol depends on -- see the module docstring's "`v` is monotonic" section. Scrolling
        into history must never make a live viewer's `since` look stale or fresh.
        """
        total = len(self.scrollback)
        try:
            offset = int(offset)
        except (TypeError, ValueError):
            offset = 0
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 0
        offset = max(0, min(offset, total))
        count = max(0, count)
        if offset == 0 or count == 0:
            return {"rows": [], "total": total, "offset": offset}
        bottom = total - offset                    # 0-based index of the bottom-most row wanted
        start = max(0, bottom - count + 1)
        window = list(self.scrollback)[start:bottom + 1]
        rows = [[i, text, runs] for i, (text, runs) in enumerate(window)]
        return {"rows": rows, "total": total, "offset": offset}

    @staticmethod
    def _paint_line(text, runs):
        out, pos = [], 0
        for start, end, code in runs:
            if start > pos:
                out.append("\x1b[0m" + text[pos:start])
            out.append("\x1b[0m\x1b[" + code + "m" + text[start:end])
            pos = end
        out.append("\x1b[0m" + text[pos:] + "\x1b[0m")
        return "".join(out)

    def serialize(self, scrollback=0):
        """Paint a bounded snapshot and parser tail without mutating screen state."""
        out = ["\x1bc\x1b[?7l"]
        count = max(0, int(scrollback))
        history = list(self.scrollback)[-count:] if count else []
        primary = history + [self._encode_row(row) for row in self.primary]
        out.append("\x1b[0m\r\n".join(self._paint_line(*row) for row in primary))
        if self.scroll_top or self.scroll_bot != self.rows - 1:
            out.append("\x1b[%d;%dr" % (self.scroll_top + 1, self.scroll_bot + 1))

        def position(r, c, origin):
            out.append("\x1b[?6%s" % ("h" if origin else "l"))
            out.append("\x1b[%d;%dH" % (r - self.scroll_top + 1 if origin else r + 1, c + 1))

        def save(slot, escape):
            if slot is not None:
                position(slot.r, slot.c, slot.origin)
                code = self._sgr_for(slot.attrs)
                out.append("\x1b[0m" + ("\x1b[" + code + "m" if code else "") + escape)

        if self.alt:
            save(self._saves[0], "")
            out.append("\x1b[?1049h\x1b[?6l")
            for r, row in enumerate(self.alt_grid):
                out.append("\x1b[%d;1H" % (r + 1) + self._paint_line(*self._encode_row(row)))
            save(self._saves[1], "\x1b7")
        else:
            save(self._saves[0], "\x1b7")
        for enabled, mode in ((self.autowrap, 7), (self._mouse_1000, 1000),
                              (self._mouse_1002, 1002), (self._mouse_1003, 1003),
                              (self.mouse_sgr, 1006), (self.focus_events, 1004),
                              (self.bracketed_paste, 2004), (self.app_cursor, 1)):
            if enabled:
                out.append("\x1b[?%dh" % mode)
        if not self.cursor_visible:
            out.append("\x1b[?25l")
        if self.app_keypad:
            out.append("\x1b=")
        if self.title:
            title = "".join(ch for ch in self.title if ord(ch) >= 32 and not 127 <= ord(ch) < 160)
            out.append("\x1b]0;" + title + "\x07")
        position(self.cur_r, self.cols - 1 if self.pending_wrap else self.cur_c, self.origin_mode)
        if self.pending_wrap:
            ch, code = self.grid[self.cur_r][self.cols - 1]
            out.append("\x1b[0m" + ("\x1b[" + code + "m" if code else "") + ch)
        out.append("\x1b[0m" + ("\x1b[" + self._cur_code + "m" if self._cur_code else ""))
        return "".join(out).encode("utf-8") + self._pending

    def resize(self, cols, rows):
        """Change the grid dimensions in place, preserving whatever fits from the top-left.

        The PTY side of a resize is `TIOCSWINSZ` (see term_vt's `_set_winsize`); this is the
        Screen-side half of the same operation, and both must happen together or the emulator's
        idea of the grid's shape silently diverges from the real pty's. Not a real xterm's resize
        semantics (a real terminal reflows text and can scroll its viewport) -- this is the same
        kind of deliberate simplification as the "wide characters" gap documented above: each
        existing row is cropped or space-padded to the new column count, rows beyond the new row
        count are dropped and short grids are padded with blank rows, the cursor and scroll region
        are clamped into the new bounds, and every row is marked dirty so the next `snapshot()`
        (at ANY `since`) redraws the whole grid rather than trying to describe a resize as a diff.
        """
        if cols == self.cols and rows == self.rows:
            return

        def _resized(grid):
            out = []
            for r in range(rows):
                if r < len(grid):
                    row = grid[r]
                    row = row[:cols] if cols <= len(row) else row + _blank_row(cols - len(row))
                else:
                    row = _blank_row(cols)
                out.append(row)
            return out

        self.primary = _resized(self.primary)
        if self.alt_grid is not None:
            self.alt_grid = _resized(self.alt_grid)
        self.grid = self.alt_grid if self.alt else self.primary

        self.cols, self.rows = cols, rows
        self.cur_r = min(self.cur_r, rows - 1)
        self.cur_c = min(self.cur_c, cols - 1)
        self.pending_wrap = False
        self.scroll_top, self.scroll_bot = 0, rows - 1
        for k, save in enumerate(self._saves):
            if save is not None:
                self._saves[k] = save._replace(r=min(save.r, rows - 1), c=min(save.c, cols - 1))

        self.v += 1
        self.row_v = [self.v] * rows

    # ------------------------------------------------------------- internals

    def _row_entry(self, r):
        text, runs = self._encode_row(self.grid[r])
        return [r, text, runs]

    @staticmethod
    def _encode_row(cells):
        """`cells` (a list of `(ch, code)` tuples) -> `(text, runs)` in exactly `snapshot()`'s
        documented row encoding. Shared by `_row_entry` (live rows) and `_push_scrollback`
        (rows leaving the top of the screen) so there is exactly one place that knows this
        format -- see the module docstring's `runs`/trailing-trim rules."""
        end = len(cells)
        while end > 0 and cells[end - 1] == (" ", ""):
            end -= 1
        text = "".join(c[0] for c in cells[:end])
        runs = []
        if end:
            run_start = 0
            run_code = cells[0][1]
            for c in range(1, end):
                code = cells[c][1]
                if code != run_code:
                    if run_code:
                        runs.append([run_start, c, run_code])
                    run_start = c
                    run_code = code
            if run_code:
                runs.append([run_start, end, run_code])
        return text, runs

    def _push_scrollback(self, cells):
        """One row that just scrolled off the top of the primary screen -> retained history.

        Encoded immediately via `_encode_row` (text + runs, not the raw cell list): a later SGR
        change or erase mutates the LIVE grid's cells, never this already-retained tuple, so
        history stays an immutable snapshot of what was actually on screen when it scrolled off
        -- see the module docstring's "Retained lines are immutable" rule."""
        self.scrollback.append(self._encode_row(cells))

    def _dirty(self, r):
        if not self._bumped:
            self.v += 1
            self._bumped = True
        self.row_v[r] = self.v

    # -- control characters (C0, < 0x20) --------------------------------

    def _handle_control(self, b):
        if b == 0x08:          # BS
            self.cur_c = max(0, self.cur_c - 1)
            self.pending_wrap = False
        elif b == 0x09:        # TAB
            self.cur_c = min(self.cols - 1, ((self.cur_c // TAB_STOP) + 1) * TAB_STOP)
            self.pending_wrap = False
        elif b in (0x0A, 0x0B, 0x0C):  # LF, VT, FF -- all "index"
            self._index()
        elif b == 0x0D:        # CR
            self.cur_c = 0
            self.pending_wrap = False
        elif b == 0x07:        # BEL -- bump the client-event counter, never `_dirty()`: a bell
            self.bell += 1     # is not row content and must not bump `v` (see snapshot()'s bell).
        # any other C0 control: no-op, consumed
        return 1

    # -- printable text / UTF-8 decode -----------------------------------

    def _handle_text(self, data, i, n):
        b0 = data[i]
        if b0 < 0x80:
            length = 1
        elif 0xC0 <= b0 <= 0xDF:
            length = 2
        elif 0xE0 <= b0 <= 0xEF:
            length = 3
        elif 0xF0 <= b0 <= 0xF7:
            length = 4
        else:
            length = 1   # stray continuation/invalid byte -- decode alone, replaced below
        if i + length > n:
            return None  # incomplete -- ask for more
        chunk = bytes(data[i:i + length])
        text = chunk.decode("utf-8", errors="replace")
        for ch in text or "�":
            self._put_char(ch)
        return length

    def _put_char(self, ch):
        if self.pending_wrap:
            self._index()
            self.cur_c = 0
            self.pending_wrap = False
        self.grid[self.cur_r][self.cur_c] = (ch, self._cur_code)
        self._dirty(self.cur_r)
        if self.cur_c == self.cols - 1:
            if self.autowrap:
                self.pending_wrap = True
            # else: stay put, next char overwrites the last column
        else:
            self.cur_c += 1

    # -- escape sequences --------------------------------------------------

    def _handle_escape(self, data, i):
        """Returns bytes consumed starting at data[i] (i.e. including the ESC byte), or None if
        more data is needed before this sequence can be parsed."""
        n = len(data)
        if i + 1 >= n:
            return None
        b1 = data[i + 1]

        if b1 == 0x5B:  # '[' -- CSI
            return self._handle_csi(data, i)
        if b1 in (0x5D, 0x50, 0x58, 0x5E, 0x5F):  # ']' OSC, 'P' DCS, 'X' SOS, '^' PM, '_' APC
            return self._handle_string_seq(data, i, b1)
        if b1 == 0x44:   # 'D' IND
            self._index()
            return 2
        if b1 == 0x4D:   # 'M' RI
            self._reverse_index()
            return 2
        if b1 == 0x45:   # 'E' NEL
            self._index()
            self.cur_c = 0
            self.pending_wrap = False
            return 2
        if b1 == 0x37:   # '7' DECSC
            self._save_cursor()
            return 2
        if b1 == 0x38:   # '8' DECRC
            self._restore_cursor()
            return 2
        if b1 in (0x3D, 0x3E):  # application / numeric keypad
            self.app_keypad = b1 == 0x3D
            return 2
        if b1 == 0x63:   # 'c' RIS -- full reset
            self._reset()
            return 2
        if b1 in (0x28, 0x29, 0x2A, 0x2B):  # '(' ')' '*' '+' charset designators -- 3 bytes total
            if i + 2 >= n:
                return None
            return 3
        # unrecognized ESC + byte: consume defensively so we never get stuck
        return 2

    def _handle_string_seq(self, data, i, kind):
        """OSC/DCS/SOS/PM/APC: `ESC <kind> ... (BEL | ESC \\)`. Consumed as one unit; only OSC
        0/2 (title-set) is inspected, everything else -- including sixel payload inside a DCS --
        is discarded without being interpreted."""
        n = len(data)
        j = i + 2
        while j < n:
            if data[j] == 0x07:              # BEL terminator
                body = bytes(data[i + 2:j])
                end = j + 1
                self._consume_string_seq(kind, body)
                return end - i
            if data[j] == 0x1B and j + 1 < n and data[j + 1] == 0x5C:  # ST = ESC \
                body = bytes(data[i + 2:j])
                end = j + 2
                self._consume_string_seq(kind, body)
                return end - i
            if data[j] == 0x1B and j + 1 >= n:
                return None   # might be the start of ST -- need one more byte to know
            j += 1
        return None  # terminator not found yet -- need more data

    def _consume_string_seq(self, kind, body):
        if kind == 0x5D:  # ']' OSC
            try:
                text = body.decode("utf-8", errors="replace")
            except Exception:
                return
            head, sep, rest = text.partition(";")
            if sep and head in ("0", "2"):
                self.title = rest
        # DCS/SOS/PM/APC (sixel etc.): discarded, nothing to extract

    # -- CSI: ESC [ params intermediates final --------------------------

    def _handle_csi(self, data, i):
        n = len(data)
        j = i + 2
        while j < n:
            b = data[j]
            if 0x30 <= b <= 0x3F or 0x20 <= b <= 0x2F or b == 0x00:
                # NUL inside a CSI is IGNORED, exactly as xterm ignores it (B6). Treating it as
                # a stray byte instead ends the sequence early and leaves the real final byte to
                # be printed: `ESC[3<NUL>mB` rendered a literal "m" into the grid -- the only
                # path by which escape residue ever reached cell text. The NUL is stripped from
                # the parameter bytes below so it cannot poison the int() parse either.
                j += 1
                continue
            if 0x40 <= b <= 0x7E:
                final = b
                params_raw = bytes(data[i + 2:j]).replace(b"\x00", b"")
                self._dispatch_csi(params_raw, chr(final))
                return j - i + 1
            # stray byte outside the CSI grammar -- bail out, consume through here
            self._dispatch_csi(bytes(data[i + 2:j]), chr(b) if b < 0x80 else "?")
            return j - i + 1
        return None  # final byte not seen yet -- need more data

    @staticmethod
    def _parse_params(raw):
        if not raw:
            return []
        out = []
        for part in raw.split(";"):
            try:
                out.append(int(part) if part != "" else 0)
            except ValueError:
                out.append(0)
        return out

    def _dispatch_csi(self, params_raw, final):
        marker = params_raw[:1]
        private = marker in (b"?", b">", b"<", b"=")
        body = params_raw[1:] if private else params_raw
        try:
            text = body.decode("ascii", errors="ignore")
        except Exception:
            text = ""
        params = self._parse_params(text)

        if private:
            if marker == b">" and final == "c":
                # Secondary DA. `vim` asks this on startup and waits for the answer -- see
                # pop_replies. "xterm, patch level 136, no firmware version" is the shape every
                # client already knows how to ignore.
                self._reply(b"\x1b[>0;136;0c")
            elif marker == b"?":
                self._dispatch_private(params, final)
            return

        if final == "c":                       # primary DA -- "VT100 with advanced video"
            if not params or params[0] == 0:
                self._reply(b"\x1b[?1;2c")
            return
        if final == "n":                       # DSR
            self._device_status(params[0] if params else 0)
            return
        if final == "G":                       # CHA -- absolute column
            n = params[0] if params and params[0] else 1
            self.cur_c = min(max(n - 1, 0), self.cols - 1)
            self.pending_wrap = False
            return
        if final == "d":                       # VPA -- absolute row
            n = params[0] if params and params[0] else 1
            self.cur_r = self._abs_row(n - 1)
            self.pending_wrap = False
            return
        if final in ("E", "F"):                # CNL / CPL -- n lines down/up, column 0
            n = params[0] if params and params[0] else 1
            if final == "E":
                self.cur_r = min(self.rows - 1, self.cur_r + n)
            else:
                self.cur_r = max(0, self.cur_r - n)
            self.cur_c = 0
            self.pending_wrap = False
            return
        if final == "@":                       # ICH -- insert blanks, shift the rest right
            self._insert_chars(params[0] if params and params[0] else 1)
            return
        if final == "P":                       # DCH -- delete chars, shift the rest left
            self._delete_chars(params[0] if params and params[0] else 1)
            return
        if final == "X":                       # ECH -- erase in place, no shifting
            self._erase_chars(params[0] if params and params[0] else 1)
            return
        if final in ("L", "M"):                # IL / DL -- inside the scroll region only
            n = params[0] if params and params[0] else 1
            self._insert_lines(n) if final == "L" else self._delete_lines(n)
            return
        if final in ("S", "T"):                # SU / SD -- scroll the region, cursor unmoved
            n = params[0] if params and params[0] else 1
            if self.scroll_top <= self.scroll_bot:
                self._scroll_up(n) if final == "S" else self._scroll_down(n)
            return
        if final == "Z":                       # CBT -- back-tab
            n = params[0] if params and params[0] else 1
            for _ in range(n):
                self.cur_c = max(0, ((self.cur_c - 1) // TAB_STOP) * TAB_STOP)
            self.pending_wrap = False
            return
        if final == "s":                       # ANSI.SYS save cursor (same slot as DECSC)
            self._save_cursor()
            return
        if final == "u":                       # ANSI.SYS restore cursor (same slot as DECRC)
            self._restore_cursor()
            return

        if final in ("A", "B", "C", "D"):
            n = params[0] if params and params[0] else 1
            if final == "A":
                self.cur_r = max(0, self.cur_r - n)
            elif final == "B":
                self.cur_r = min(self.rows - 1, self.cur_r + n)
            elif final == "C":
                self.cur_c = min(self.cols - 1, self.cur_c + n)
            elif final == "D":
                self.cur_c = max(0, self.cur_c - n)
            self.pending_wrap = False
        elif final in ("H", "f"):
            row = params[0] if len(params) >= 1 and params[0] else 1
            col = params[1] if len(params) >= 2 and params[1] else 1
            self.cur_r = self._abs_row(row - 1)
            self.cur_c = min(max(col - 1, 0), self.cols - 1)
            self.pending_wrap = False
        elif final == "J":
            self._erase_display(params[0] if params else 0)
        elif final == "K":
            self._erase_line(params[0] if params else 0)
        elif final == "m":
            self._sgr(params)
        elif final == "r":
            top = params[0] if len(params) >= 1 and params[0] else 1
            bot = params[1] if len(params) >= 2 and params[1] else self.rows
            top0 = min(max(top - 1, 0), self.rows - 1)
            bot0 = min(max(bot - 1, 0), self.rows - 1)
            if top0 < bot0:
                self.scroll_top, self.scroll_bot = top0, bot0
            else:
                self.scroll_top, self.scroll_bot = 0, self.rows - 1
            self._home()
        # any other final byte: no-op, consumed

    def _home(self):
        """Cursor to the home position -- the top of the SCROLL REGION under origin mode."""
        self.cur_r = self.scroll_top if self.origin_mode else 0
        self.cur_c = 0
        self.pending_wrap = False

    def _abs_row(self, row0):
        """Turn a 0-based absolute row parameter (CUP's first, VPA's only) into a grid row.

        Under DECOM (`?6h`) row 1 means the FIRST ROW OF THE SCROLL REGION, not of the screen,
        and the cursor may not be addressed outside that region at all -- which is the whole
        reason a pager can set a region and then address "line 1" without knowing where its
        region starts.
        """
        if self.origin_mode:
            return min(max(self.scroll_top + row0, self.scroll_top), self.scroll_bot)
        return min(max(row0, 0), self.rows - 1)

    def _device_status(self, mode, private=False):
        """DSR: the child asked a question and is BLOCKING on the answer (B7)."""
        if mode == 6:      # CPR -- cursor position report, 1-based, origin-mode relative
            r = self.cur_r - self.scroll_top if self.origin_mode else self.cur_r
            self._reply(b"\x1b[%s%d;%dR" % (b"?" if private else b"", r + 1, self.cur_c + 1))
        elif mode == 5 and not private:
            self._reply(b"\x1b[0n")            # "terminal OK"

    def _dispatch_private(self, params, final):
        if final == "n":                                  # DECDSR, e.g. `ESC[?6n`
            self._device_status(params[0] if params else 0, private=True)
            return
        if final not in ("h", "l"):
            return
        set_ = final == "h"
        for code in params:
            if code == 1049:
                if set_:
                    self._enter_alt()
                else:
                    self._leave_alt()
            elif code == 1:                               # DECCKM
                self.app_cursor = set_
            elif code == 6:                               # DECOM -- origin mode
                self.origin_mode = set_
                self._home()                              # setting or resetting DECOM homes
            elif code == 7:
                self.autowrap = set_
            elif code == 25:
                self.cursor_visible = set_
            elif code == 2004:
                self.bracketed_paste = set_
            elif code == 1000:
                self._mouse_1000 = set_
                self._update_mouse_mode()
            elif code == 1002:
                self._mouse_1002 = set_
                self._update_mouse_mode()
            elif code == 1003:
                self._mouse_1003 = set_
                self._update_mouse_mode()
            elif code == 1006:
                self.mouse_sgr = set_
            elif code == 1004:
                self.focus_events = set_
            # 1005/1015 (mouse utf8/urxvt coordinate encodings), 2031 (Claude Code sets it,
            # meaning undetermined -- see module docstring) and any other private mode: no-op --
            # see module docstring's "Explicitly out of scope" section

    def _update_mouse_mode(self):
        """Recompute `self.mouse_mode` from the three independent 1000/1002/1003 flags.

        Most inclusive wins (1003 > 1002 > 1000), and each flag is tracked on its own so that
        turning 1003 off while 1002 is still on falls back to 1002, not to 0 -- real programs do
        enable and disable these in layers (e.g. vim raising 1002 then briefly promoting to 1003
        for a drag-select mode, then dropping back).
        """
        if self._mouse_1003:
            self.mouse_mode = 1003
        elif self._mouse_1002:
            self.mouse_mode = 1002
        elif self._mouse_1000:
            self.mouse_mode = 1000
        else:
            self.mouse_mode = 0

    # -- erase -----------------------------------------------------------

    def _erase_line(self, mode):
        r = self.cur_r
        blank = (" ", self._cur_code)
        row = self.grid[r]
        if mode == 0:
            for c in range(self.cur_c, self.cols):
                row[c] = blank
        elif mode == 1:
            for c in range(0, self.cur_c + 1):
                row[c] = blank
        else:  # 2 or anything else
            for c in range(self.cols):
                row[c] = blank
        self._dirty(r)

    # -- insert / delete within one line (ICH, DCH, ECH) ------------------
    #
    # All three shift or fill WITHIN THE CURRENT LINE ONLY -- never across the row boundary --
    # and the cells they vacate are filled with the CURRENTLY ACTIVE SGR, exactly like erase
    # (see the module docstring's "Erase uses the currently-active SGR" section). Filling with a
    # hard default instead would punch unstyled holes into a TUI's coloured status line every
    # time it edits one in place.

    def _insert_chars(self, n):
        r, c = self.cur_r, self.cur_c
        n = min(n, self.cols - c)
        if n <= 0:
            return
        row = self.grid[r]
        blank = (" ", self._cur_code)
        self.grid[r] = row[:c] + [blank] * n + row[c:self.cols - n]
        self._dirty(r)
        self.pending_wrap = False

    def _delete_chars(self, n):
        r, c = self.cur_r, self.cur_c
        n = min(n, self.cols - c)
        if n <= 0:
            return
        row = self.grid[r]
        blank = (" ", self._cur_code)
        self.grid[r] = row[:c] + row[c + n:self.cols] + [blank] * n
        self._dirty(r)
        self.pending_wrap = False

    def _erase_chars(self, n):
        r, c = self.cur_r, self.cur_c
        n = min(n, self.cols - c)
        if n <= 0:
            return
        blank = (" ", self._cur_code)
        row = self.grid[r]
        for k in range(c, c + n):
            row[k] = blank
        self._dirty(r)
        self.pending_wrap = False

    # -- insert / delete whole lines (IL, DL) ------------------------------

    def _insert_lines(self, n):
        """IL: push `n` blank lines in at the cursor row, INSIDE THE SCROLL REGION.

        The region, not the screen, is the boundary that matters: a pager with a fixed status
        line at the bottom sets `DECSTBM` and then inserts lines above it, and an IL that
        shifted the whole screen would push that status line off the end of the world.
        """
        top, bot = self.scroll_top, self.scroll_bot
        r = self.cur_r
        if not (top <= r <= bot):
            return
        n = min(n, bot - r + 1)
        if n <= 0:
            return
        block = self.grid[r:bot + 1]
        self.grid[r:bot + 1] = [_blank_row(self.cols) for _ in range(n)] + block[:len(block) - n]
        for k in range(r, bot + 1):
            self._dirty(k)
        self.cur_c = 0
        self.pending_wrap = False

    def _delete_lines(self, n):
        """DL: drop `n` lines at the cursor row, pulling the rest of the REGION up."""
        top, bot = self.scroll_top, self.scroll_bot
        r = self.cur_r
        if not (top <= r <= bot):
            return
        n = min(n, bot - r + 1)
        if n <= 0:
            return
        block = self.grid[r:bot + 1]
        self.grid[r:bot + 1] = block[n:] + [_blank_row(self.cols) for _ in range(n)]
        for k in range(r, bot + 1):
            self._dirty(k)
        self.cur_c = 0
        self.pending_wrap = False

    def _erase_display(self, mode):
        blank = (" ", self._cur_code)
        if mode == 0:
            for c in range(self.cur_c, self.cols):
                self.grid[self.cur_r][c] = blank
            self._dirty(self.cur_r)
            for r in range(self.cur_r + 1, self.rows):
                self.grid[r] = [blank] * self.cols
                self._dirty(r)
        elif mode == 1:
            for r in range(0, self.cur_r):
                self.grid[r] = [blank] * self.cols
                self._dirty(r)
            for c in range(0, self.cur_c + 1):
                self.grid[self.cur_r][c] = blank
            self._dirty(self.cur_r)
        else:  # 2 or 3: whole screen
            for r in range(self.rows):
                self.grid[r] = [blank] * self.cols
                self._dirty(r)

    # -- SGR ---------------------------------------------------------------

    def _reset_attrs(self):
        self.bold = self.dim = self.italic = self.underline = False
        self.blink = self.reverse = self.strike = False
        self.fg = None
        self.bg = None

    @staticmethod
    def _sgr_for(attrs):
        parts = [str(code) for enabled, code in zip(attrs[:7], (1, 2, 3, 4, 5, 7, 9)) if enabled]
        parts.extend(color for color in attrs[7:] if color)
        return ";".join(parts)

    def _recompute_code(self):
        self._cur_code = self._sgr_for(self._attrs())

    def _sgr(self, params):
        if not params:
            params = [0]
        i = 0
        ln = len(params)
        while i < ln:
            p = params[i]
            if p == 0:
                self._reset_attrs()
            elif p == 1:
                self.bold = True
            elif p == 2:
                self.dim = True
            elif p == 3:
                self.italic = True
            elif p == 4:
                self.underline = True
            elif p == 5:
                self.blink = True
            elif p == 7:
                self.reverse = True
            elif p == 9:
                self.strike = True
            elif p == 22:
                self.bold = self.dim = False
            elif p == 23:
                self.italic = False
            elif p == 24:
                self.underline = False
            elif p == 25:
                self.blink = False
            elif p == 27:
                self.reverse = False
            elif p == 29:
                self.strike = False
            elif 30 <= p <= 37:
                self.fg = str(p)
            elif p == 38 or p == 48:
                # Extended (256-color / truecolor) fg (38) or bg (48). A truncated form --
                # "38;5" with no index, "38;2" with 0-2 of the 3 RGB components, or "38" with
                # nothing after it -- must still consume whatever sub-params it DID see, so
                # they can never fall through and be reinterpreted as ordinary attribute codes
                # (5 = blink, 2 = dim -- a truncated "38;5" would otherwise silently turn on
                # blink and leak into every character written after it).
                if i + 1 < ln:
                    mode = params[i + 1]
                    if mode == 5 and i + 2 < ln:
                        code = "%d;5;%d" % (p, params[i + 2])
                        i += 2
                    elif mode == 2 and i + 4 < ln:
                        code = "%d;2;%d;%d;%d" % (p, params[i + 2], params[i + 3], params[i + 4])
                        i += 4
                    elif mode in (2, 5):
                        code = None            # incomplete -- no-op, but still consume below
                        i = ln - 1              # swallow the rest of this malformed tail
                    else:
                        code = None            # unrecognised colour-space id -- consume just it
                        i += 1
                    if code is not None:
                        if p == 38:
                            self.fg = code
                        else:
                            self.bg = code
                # else: 38/48 was the final param with nothing after it -- no-op, nothing to consume
            elif p == 39:
                self.fg = None
            elif 40 <= p <= 47:
                self.bg = str(p)
            elif p == 49:
                self.bg = None
            elif 90 <= p <= 97:
                self.fg = str(p)
            elif 100 <= p <= 107:
                self.bg = str(p)
            # any other SGR code: ignored
            i += 1
        self._recompute_code()

    # -- index / reverse-index / scrolling ---------------------------------

    def _index(self):
        if self.cur_r == self.scroll_bot:
            self._scroll_up(1)
        elif self.cur_r < self.rows - 1:
            self.cur_r += 1
        self.pending_wrap = False

    def _reverse_index(self):
        if self.cur_r == self.scroll_top:
            self._scroll_down(1)
        elif self.cur_r > 0:
            self.cur_r -= 1
        self.pending_wrap = False

    def _scroll_up(self, count):
        top, bot = self.scroll_top, self.scroll_bot
        region = self.grid[top:bot + 1]
        if top == 0 and not self.alt:
            # The top of the SCREEN (not just of some mid-screen region) is what's actually
            # scrolling away, and it's the primary buffer -- exactly the two conditions the
            # module docstring's "Scrollback" section documents. `region[:count]` is oldest-first
            # (row 0 was the topmost/oldest of what's leaving), which is also `deque.append`
            # order -- see `self.scrollback`'s own comment for why that's the right order.
            for cells in region[:count]:
                self._push_scrollback(cells)
        region = region[count:] + [_blank_row(self.cols) for _ in range(count)]
        self.grid[top:bot + 1] = region
        for r in range(top, bot + 1):
            self._dirty(r)

    def _scroll_down(self, count):
        top, bot = self.scroll_top, self.scroll_bot
        region = self.grid[top:bot + 1]
        region = [_blank_row(self.cols) for _ in range(count)] + region[:-count or None]
        self.grid[top:bot + 1] = region
        for r in range(top, bot + 1):
            self._dirty(r)

    # -- DECSC / DECRC (and their `CSI s` / `CSI u` aliases) ----------------

    def _attrs(self):
        return (self.bold, self.dim, self.italic, self.underline,
                self.blink, self.reverse, self.strike, self.fg, self.bg)

    def _save_cursor(self):
        self._saves[int(self.alt)] = _Save(self.cur_r, self.cur_c, self._attrs(), self.origin_mode)

    def _restore_cursor(self):
        save = self._saves[int(self.alt)]
        if save is None:
            # DECRC with nothing saved homes the cursor and clears attributes, per DEC.
            self.origin_mode = False
            self._reset_attrs()
            self._recompute_code()
            self._home()
            return
        self.origin_mode = save.origin
        self.cur_r = min(max(save.r, 0), self.rows - 1)
        self.cur_c = min(max(save.c, 0), self.cols - 1)
        (self.bold, self.dim, self.italic, self.underline,
         self.blink, self.reverse, self.strike, self.fg, self.bg) = save.attrs
        self._recompute_code()
        self.pending_wrap = False

    # -- alt screen ----------------------------------------------------------

    def _enter_alt(self):
        """`?1049h` == DECSC, switch to the alternate buffer, clear it.

        The clear is not optional and the buffer must be FRESH: keeping the previous alt grid
        around means the next TUI to start (or the same one restarted) paints on top of the last
        one's leftovers, and every cell it never writes shows the previous program's output --
        which reads as a corrupted screen, not as a stale cache.
        """
        if self.alt:
            return
        self._save_cursor()                                    # into the PRIMARY slot
        self.alt_grid = [_blank_row(self.cols) for _ in range(self.rows)]
        self.grid = self.alt_grid
        self.alt = True
        self.cur_r, self.cur_c = 0, 0
        self.pending_wrap = False
        for r in range(self.rows):
            self._dirty(r)

    def _leave_alt(self):
        """`?1049l` == switch back to the primary buffer, then DECRC.

        DECRC, not "put the cursor back": xterm's 1049 is DEFINED in terms of DECSC/DECRC, so it
        restores the graphic rendition as well. Restoring position alone leaves whatever colour
        the TUI happened to be painting with active over the shell prompt that comes back.
        """
        if not self.alt:
            return
        self.grid = self.primary
        self.alt = False
        self.alt_grid = None                                   # drop it -- see _enter_alt
        self._saves[1] = None                                  # the alt buffer's slot dies with it
        self._restore_cursor()                                 # from the PRIMARY slot
        for r in range(self.rows):
            self._dirty(r)

    # -- RIS full reset --------------------------------------------------

    def _reset(self):
        """`ESC c` -- everything back to power-on state EXCEPT the version counter (B4).

        `self.v` is the diff protocol's clock, and a viewer holding `since=N` asks "what changed
        after N?". Rewinding `v` to 0 makes every row's stamp <= that viewer's `since` forever,
        so it is told "nothing changed" while the grid is being completely repainted underneath
        it -- the one failure the protocol must never produce, and RIS is exactly what a user
        types (`reset`) when the screen already looks wrong. So `v` survives, and every row is
        stamped dirty so a viewer at ANY `since` gets the full repaint.

        Scrollback survives too, for the same real-xterm-behaviour reason documented in the
        module docstring's "Scrollback" section: RIS clears the visible grid, not your history.

        `cursor_visible`, `bracketed_paste`, `focus_events` and the mouse-tracking state
        (`mouse_mode`, `mouse_sgr`) are SCREEN state, so RIS resets them like real xterm does --
        `__init__` below already sets them back to their power-on defaults (`True`, `False`,
        `False`, `0`, `False`), nothing extra to preserve. `bell` is the opposite: it is a
        client-side EVENT counter, not screen state (see its own field comment), so it survives
        the reinit exactly like `v` does, for the same reason -- a viewer's `since`-style
        comparison against it must never appear to rewind.
        """
        cols, rows, v, replies, scrollback, bell = (
            self.cols, self.rows, self.v, self.pending_replies, self.scrollback, self.bell)
        self.__init__(cols, rows)
        self.v = v
        self.pending_replies = replies
        self.scrollback = scrollback
        self.bell = bell
        for r in range(rows):
            self._dirty(r)


# ============================================================================================
# Tier 3's PTY session table + the four routes. See the module docstring above ("The PTY routes
# below") for the security stance -- read it before touching anything past this line.
# ============================================================================================

DEFAULT_COLS, DEFAULT_ROWS = 100, 30
MIN_COLS, MAX_COLS = 20, 500
MIN_ROWS, MAX_ROWS = 5, 200

# The concurrent-shell cap now lives in config (BOB_MAX_TERMS, default 12) -- referenced
# late-bound as `config.MAX_TERMS` at the check site, never copied into a module constant here, so
# tests and callers see one source of truth (CLAUDE.md's "overridable paths are late-bound via
# config.NAME"). Each live PTY still pins a Screen grid + a reader thread + a forked child, which
# is why a cap exists at all; what changed is that 4 was far below what this app is FOR (watching
# several concurrent AI sessions), and that hitting it is no longer a dead end -- see open_pty's
# 429 branch and close_pty() below.
MAX_STREAMS = 24         # concurrent SSE /api/term/screen connections, across all PTYs -- see
                          # term_run.stream's docstring for the thread-exhaustion measurement this
                          # cap exists to prevent (same ThreadingHTTPServer, same failure mode).
# Idle reap TTL is `config.TERM_IDLE_TTL_MIN` (minutes, live-tunable), read at check time in `_reader`.
_FOCUS_REPORTS = (b"\x1b[I", b"\x1b[O")   # ?1004 focus in/out: the pane gained/lost focus, not input -- never resets the idle clock
INPUT_LOCK_WAIT = 5.0    # bound waiting for another writer or a stalled writer during finish
FINISH_REAP_WAIT = 5.0   # s finish() waits for the child after closing the pty; past this the row is released
SESSION_LIVE_RECHECK = 30.0   # s between re-probes while an idle pty is HELD by _session_live (no touch: the idle clock keeps running)
_REAP_LINGER = 600        # seconds a FINISHED pty's record (its final rc) lingers in PTYS before
                          # being dropped, mirroring term_run._reap_old's 10-minute window.
                          # An OVERFLOW pty (see `Pty.overflow`) gets NO linger at all -- it is
                          # dropped by `_reap()` the moment it finishes, per the user's "back to one
                          # terminal per folder" rule: a finished overflow row in the manage list is
                          # exactly the clutter the folder terminal exists to remove.
FG_PENDING_GRACE = 20.0   # seconds a folder pty's `fg` claim may sit with NO foreground job ever
                          # observed before `_refresh_fg()` gives up on it. Covers the honest gap
                          # between the line being typed (`_inject_argv` re-stamps `fg["started"]`
                          # at Enter, so the grace counts from there, not from the claim -- a
                          # deferred start can type up to FOLDER_STARTUP_WAIT after the claim) and
                          # the shell actually forking the typed command, with margin, and
                          # self-heals the one case nobody can observe: a job that ran and exited
                          # between two `_refresh_fg()` calls (`claude: command not found` dies in
                          # milliseconds; the list poll that drives the refresh runs every ~2s).
                          # Without it such a claim would mark the folder shell busy forever.
FOLDER_SPAWN_WAIT = 3.0   # seconds a second opener of a cwd waits for the FIRST opener's folder
                          # shell to land in PTYS (`_FOLDER_SPAWNING`) before looking again. A
                          # spawn is a fork plus a thread start -- milliseconds; this is the ceiling
                          # past which the waiter stops trusting the reservation, not a budget.
CLOSE_CONFIRM_WAIT = 2.0  # seconds close_pty() waits for PROOF that everything it killed is gone --
CLOSE_CONFIRM_POLL = 0.05 # `pt.done` (the reader reaped the shell) AND `os.kill(pid, 0)` raising
                          # for every targeted pid -- before answering. Bounded: past this it still
                          # answers, with `confirmed: false`, rather than hanging the request.

RAW_QUEUE_MAXLEN = 512
"""Per-viewer cap on un-drained chunks in a `Pty.raw_queues` entry (see `raw_stream()` below). A
slow/stalled SSE consumer must not grow this without bound -- past the cap, `_reader()` drops the
OLDEST queued chunk to make room for the newest one, the same "give up on the old thing, not on
the stream" tradeoff `SCROLLBACK_MAX`/`MAX_REPLIES`/`MAX_PENDING` already make above. A dropped
chunk is a real, visible gap in that one viewer's xterm.js buffer -- there is no resend -- but the
alternative (blocking `_reader()`'s single write-side thread on a wedged reader) would stall the
Screen/grid path too, since both are fed from the same `feed()` call under the same lock."""

NOTICE_QUEUE_MAX = 50
"""Per-`Pty` cap on retained entries in `Pty.notices` (see that field's own comment, and the
"Async notices" section above `_feed_note()` below). A notice is a rare, synthesized status line
(a resume-refusal retry, a missing-transcript warning) -- there is no realistic path that produces
more than a handful of these over a session's life, so this is generous headroom, not a tuned
figure like `RAW_QUEUE_MAXLEN`. Bounded anyway for the same reason every other queue in this file
is: an abandoned `Pty` that somehow accumulated many notices (or a future caller of `add_notice`
this docstring doesn't yet anticipate) must not grow the record without bound. Past the cap,
`add_notice` drops the OLDEST entry to make room for the newest -- same "give up on the old thing,
not on the stream" tradeoff as `SCROLLBACK_MAX`/`MAX_REPLIES`/`MAX_PENDING`/`RAW_QUEUE_MAXLEN`. A
dropped notice is invisible to a viewer whose `since_notice` is old enough to have missed it, but
`seq` itself is never reused (see `Pty.add_notice`), so a client can always detect the gap."""

PTYS = {}                # id -> Pty
_STREAMS = 0              # open SSE connections across all PTYs; guarded by _LOCK
_LOCK = threading.Lock()
_SLOTS_RESERVED = 0       # terminal slots promised to openers whose fork is still in flight
                          # (folder-shell, overflow and /login reservations). Guarded by _LOCK; checked together with
                          # `_live_count()` in the SAME section that increments it, so K concurrent
                          # openers can never overshoot config.MAX_TERMS.
_MCP_RELOAD_RESERVED = {}  # sid -> private token; guarded by _LOCK
_RESUME_SPAWNING = {}     # resume session id -> threading.Event: some open_pty() is opening that session
                          # right now. Guarded by _LOCK; released by open_pty()'s wrapper on EVERY
                          # exit. A second opener of the same session waits (FOLDER_SPAWN_WAIT) and
                          # then finds the first one's pty/claim instead of spawning its own.
_FOLDER_SPAWNING = {}     # cwd -> threading.Event: a folder shell for that cwd is being spawned
                          # by some open_pty() right now and is not in PTYS yet. Guarded by _LOCK;
                          # set + removed by the spawner on every exit. See open_pty()'s
                          # find-or-spawn block for the race this closes.

FG_CACHE_TTL = 5          # seconds a resolved pgid -> comm mapping is trusted before the next
                          # `ps` fork -- see `_foreground_is_claude()`'s docstring for why this is
                          # keyed on pgid (the exit-detection signal) and what this TTL actually
                          # bounds (pid-recycle exposure), not exit-detection latency.
FG_CACHE_MAX = 128        # hard cap on distinct pgids remembered at once -- generous headroom
                          # over config.MAX_TERMS's ceiling of 64 (each open terminal contributes
                          # at most one live entry at a time; a churn of many short-lived foreground
                          # commands in one terminal must still not grow this without bound).
_FG_CACHE = {}            # pgid -> (Claude pid or 0, expires_at monotonic); guarded by _FG_CACHE_LOCK
_FG_CACHE_LOCK = threading.Lock()


def _clamp_int(v, lo, hi, default):
    """`int(v)` clamped to [lo, hi], or `default` if `v` isn't an int-like value at all. Used for
    cols/rows from the client -- never trust a browser-supplied size directly into a struct.pack."""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _is_claude(sid):
    """True when `sid` belongs to the unprefixed (Claude) provider.

    Mirrors term_launch._is_claude's logic exactly (registry.PROVIDERS' prefixes are the single
    source of truth for this) but is its own copy rather than a shared import: the three terminal
    tiers are deliberately file-disjoint past Step 0 (docs/terminal-tiers-plan.md Sec 6: "After
    Step 0 there is no shared file between the three tiers"), so this five-line predicate is
    duplicated on purpose rather than becoming the one cross-tier coupling.
    """
    from .registry import PROVIDERS
    for p in PROVIDERS:
        if p.prefix and sid.startswith(p.prefix):
            return False
    return True


def _set_winsize(fd, rows, cols):
    """`TIOCSWINSZ` -- without this a TUI renders at its compiled-in default (usually 80x24)
    forever, no matter how big the browser's pane actually is. Called on create AND on every
    resize (rule 1) -- best effort, exactly like term_run._set_winsize."""
    try:
        import fcntl
        import termios
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except Exception:
        pass


def _retarget(pt):
    """Advance a pane's write target generation. Caller holds _LOCK."""
    pt.write_gen += 1


class Pty:
    """One live (or just-finished) PTY session: the master fd, the child pid, and the `Screen`
    that turns its output into a grid.

    `lock` guards `screen` AND `notices`/`_notice_seq` -- `feed()` (from the reader thread) and
    `snapshot()` (from a viewer's SSE loop) must never run concurrently, since both mutate/read
    the same grid and version counter, and `add_notice()` shares the lock for the same reason: a
    notice is always queued alongside a `screen.feed()` call (see `_feed_note()`), so one caller
    holding the lock for both keeps the two in sync from a viewer's point of view. Everything else
    here (`viewers`, `done`, `rc`, `last_active`) is only ever touched under the MODULE-level
    `_LOCK`, exactly like term_run.Job's fields.
    """

    def __init__(self, tid=None, pid=0, fd=-1, screen=None, cwd="", cmd=""):
        self.id = tid or uuid.uuid4().hex[:12]
        self.pid = pid
        self.fd = fd
        # Lock order: input_lock -> _LOCK -> lock. A published master is closed under
        # _LOCK only, and never while pinned; finish parks it until the last unpin.
        self.input_lock = threading.Lock()
        self.input_seq = 0
        self.write_gen = 0         # changed under _LOCK on any write-target retarget
        self.fd_pins = {}           # fd -> active writers, guarded by _LOCK
        self.fd_parked = set()      # retired, still-open fds, guarded by _LOCK
        self.screen = screen
        self.cwd = cwd
        self.cmd = cmd
        self.resume_base = None    # pre-prompt argv for the current resume's fork retry
        self.exact_sid = ""        # Bob-issued identity, never the heuristic display label
        self.attach_short = ""     # a Bob-issued attach must still be that thin client
        self.ident = None          # last tty + foreground-group identity snapshot
        self.exact_void_pgid = 0   # live identity supersedes the issued key for this group
        self.session = ""          # the session id this pty was opened against, or "" for a
                                    # session-less `cwd` open (see open_pty()'s "Two ways in").
                                    # Set once, right after construction, by open_pty() -- never
                                    # by spawn() itself, which knows nothing of the request body.
                                    # Exposed by _live_list() so a "peek into this terminal" link
                                    # built from that list can carry `sid` and get the full
                                    # ContextBar, not a degraded view. Write-once, read under
                                    # _LOCK like every other PTYS-dict-visible field here.
        self.grants = set()        # every session id (incl. "") open_pty() has handed this tty to;
                                    # add-only, under _LOCK. See _pty_owned().
        self.mode = ""              # "cwd" | "resume" | "new", set alongside `session` above for
                                    # the same reason (the standalone view's `?mode=` param).
        self.spawned = ""          # the session id this terminal CREATED after the fact, for a
                                    # "cwd"/"new" open that had none to begin with (`claude` typed
                                    # into a bare shell, or the bare `claude` of mode="new", writes
                                    # a brand-new transcript the moment it starts). Resolved by
                                    # `resolve_spawned()` below, which watches this pty's cwd for a
                                    # transcript newer than `started` and not already claimed by
                                    # another live pty. A LATCH, not a poll: once non-empty it is
                                    # never re-probed and never cleared, because a terminal's first
                                    # session is the one whose title names it -- a later `/clear`
                                    # or a second `claude` in the same shell must not rename the
                                    # row out from under the user. `_live_list()` reports
                                    # `spawned or session`, so the row starts session-less and
                                    # silently acquires the real id (and with it the human title
                                    # the client resolves from that id) within a poll or two.
                                    # `mode` deliberately does NOT change with it: the LAUNCH mode
                                    # is what the `-terminal`/`-new` suffix names, and that is
                                    # history, not state.
        self.spawn_probe = 0.0     # time.time() of the last `resolve_spawned()` filesystem probe
                                    # for this pty, or 0.0 for never-probed. Purely a throttle
                                    # (see that function's `throttle` argument): the list route
                                    # that drives the probe is polled every ~2s per client, and a
                                    # directory glob per pty per poll per client is real I/O for a
                                    # question whose answer changes at most once in a terminal's
                                    # life. Written under `_LOCK` -- which is also what makes two
                                    # concurrent list requests unable to probe the same pty twice.
        self.viewers = 0           # open SSE /api/term/screen connections; guarded by _LOCK
        self.raw_queues = []       # queue.Queue per open /api/term/raw viewer -- see raw_stream()
                                    # and the BOB_TERM_RENDERER switch comment below. Mutated
                                    # only under `self.lock` (same lock _reader() already holds
                                    # while it tees into these), never PTYS's module-level _LOCK.
        self.done = False
        self.rc = None
        self.starting = False      # True only for a `mode="resume"` pty between open_pty() and
                                    # the moment the refusal/no-refusal question is settled -- see
                                    # open_pty()'s "readiness state" section and
                                    # _screen_stream_body()'s use of it. False (and permanently
                                    # irrelevant) for every other mode, so a "cwd"/"new" pty is
                                    # completely unaffected. Guarded by `self.lock`, same as
                                    # `screen` -- every reader/writer of this field already holds
                                    # it for the snapshot/notices it reads or writes alongside.
        self.forked = False        # --fork-session is in effect for THIS running child --
                                    # either the fast path (term_gate.resume_argv) chose it
                                    # up front, or Option C's backstop (_resume_backstop)
                                    # retried into it after the fact. Bookkeeping only: the
                                    # POST /api/term/pty response's "forked" field is set
                                    # from what's known at RESPONSE time, which for a late
                                    # backstop retry is necessarily before this flips True
                                    # -- see open_pty()'s docstring for how that's surfaced
                                    # instead (a note fed straight into the terminal).
        self.closing = False       # the user asked for this pty to go away (close_pty). Checked
                                    # by _resume_backstop, which must never resurrect a pty that
                                    # was deliberately closed -- `rc == -SIGKILL` alone is only a
                                    # PROXY for that intent and misses the case where the child
                                    # had ALREADY exited non-zero when the ✕ was clicked (kill()
                                    # no-ops on a done pty, so rc stays 1 and looks like the CLI
                                    # refusing). Write-once, never cleared: a closed pty is never
                                    # reopened, only replaced. See close_pty().
        self.folder = False        # THE folder terminal for `cwd`: one login shell per directory,
                                    # shared by every open against that directory (see open_pty()'s
                                    # "Folder terminal" section). `mode` stays "cwd" for its whole
                                    # life -- a resume/new does not respawn it, it is TYPED into it
                                    # as a foreground job, and `fg` below says which one is running.
        self.mix = None            # model-picker launch ({wrapper, roles, sid}) of a DEDICATED pty; a folder shell keeps it
                                    # in its claim (`fg["mix"]`) so it dies with the job. See `_pane_mix`/`_propagate_mix`.
        self.reservation = None    # the wrapper claim this pane was opened under (the proxy cycle's own resume)
        self.deferred = None       # the `_deferred_folder_start` thread, when one was spawned
        self.login = ""            # "claudeai"/"console" for a Config login terminal (`claude auth login`): never
                                    # listed in Manage terminals, never latched to a session, never a restart
                                    # candidate; finish() records its outcome (see _login_finished)
        self.login_timed_out = False   # _login_watch killed it at LOGIN_WATCH_MAX
        self.overflow = False      # a DEDICATED pty opened because the folder shell was busy
                                    # (open_pty()'s fallback). Lives exactly as long as its child:
                                    # `_reap()` drops it with no linger and close_pty() deletes it
                                    # from PTYS in the same request, so the manage list is back to
                                    # one row per folder the moment it is finished with.
        self.fg = None             # folder ptys only: what THIS APP typed into the shell and
                                    # believes is its foreground job -- `{"session": sid or "",
                                    # "mode": "resume"|"new", "started": time.time()}` -- or None
                                    # when the shell is (believed) idle at its prompt. A job the
                                    # user typed themselves is NOT here (it is still busy by
                                    # `_fg_pgid()`, which is the kernel's answer and the one every
                                    # decision uses; this is the label). Cleared by `_refresh_fg()`
                                    # once a job has been seen and the prompt is back. Guarded by
                                    # `_LOCK` like every other PTYS-visible field.
        self.fg_seen_child = False # folder ptys only: `_refresh_fg()` has observed a foreground
                                    # pgrp OTHER than the shell's since `fg` was last set/cleared --
                                    # the latch that turns "prompt is back" into "the job EXITED"
                                    # rather than "the job has not started yet".
        self.fg_pending = False    # folder ptys only: `fg` is CLAIMED but the line has not been
                                    # typed yet -- the window between open_pty()'s claim under
                                    # `_LOCK` and `_inject_argv()`'s Enter, up to 16s of UNLOCKED
                                    # waiting for quiet and for the prompt. While it is set nothing
                                    # `_refresh_fg()` sees counts: a foreground group then is the
                                    # shell's own startup job (`pyenv rehash` from .zshrc), not the
                                    # claimed one, and latching it made the next prompt sighting
                                    # clear the claim BEFORE Claude was ever typed. Set with the
                                    # claim, cleared by `_inject_argv()` on every exit.
        self.startup_done = True   # folder ptys only: False from open_pty's spawn of a folder shell
                                    # until `_folder_settled` has seen its rc files finish (or gave
                                    # up). While False, an open claims the shell and DEFERS (waits
                                    # it out) instead of the sync type / busy->overflow. Default True
                                    # so every reused/fixture shell keeps the old path. Under _LOCK.
        self.run_dirs = {}         # folder ptys only: {sid: worktree top the session RUNS in} (`""`
                                    # keys a `new` claim). Written under `_LOCK`, NEVER cleared by
                                    # `_refresh_fg` -- the fork/attach retypes happen after `fg` is gone.
                                    # Server-side only: never on the wire (see `_fg_public`).
        self.shell_cmd = ""        # folder ptys only: the login shell's own argv string, so `cmd`
                                    # (which follows the running job while one is typed in) can be
                                    # put back when the prompt returns.
        self.notice = None         # human-readable warning set by _resume_backstop on the
                                    # missing-transcript case; same late-availability caveat
        self.notices = collections.deque(maxlen=NOTICE_QUEUE_MAX)   # ordered {"seq","text"}
                                    # entries -- the ASYNC counterpart to `self.notice` above, see
                                    # "Async notices" above `_feed_note()` and `add_notice()` below.
                                    # Guarded by `self.lock`, same as `screen`.
        self._notice_seq = 0       # last seq handed out by add_notice() -- monotonic for the life
                                    # of this Pty, NEVER reused even once an entry falls off the
                                    # bounded `notices` deque above (mirrors `Screen.v`'s own
                                    # "monotonic for the life of the object" rule).
        self.ended = 0.0           # time.time() when finish() ran; 0.0 while still live
        self.started = time.time()
        self.last_active = self.started   # last keystroke/paste/inject, or a screen change `_note_activity` counts -- idle clock (viewers never move it)
        self.last_key = 0.0  # actual user input, distinct from the screen-activity clock
        self._act_v = None        # last screen-activity version `_note_activity` saw (reader-only)
        self._act_raw = None   # last screen.v _note_activity sampled (reader-only)
        self._act_t = 0.0         # when `_note_activity` last sampled (throttle; reader-only)
        self.last_hold = ""   # reader-only: what the idle reap last deferred on: "busy", "live" or ""
        self.busy_touch = None  # activity timestamp of the most recent busy hold
        self.live_hold = 0.0   # reader-only: the idle reap re-checks _session_live no sooner than this
        self.last_output = self.started   # last time the CHILD actually produced bytes -- written
                                           # only by `_reader` (single-writer, no lock needed, same
                                           # informal style as `last_active`); this is what
                                           # `inject()`'s quiescence wait polls, deliberately
                                           # distinct from `last_active` (which also moves on a
                                           # keystroke, which does not mean the TUI has
                                           # finished redrawing)
        self.lock = threading.Lock()      # guards `screen` only

    def touch(self):
        self.last_active = time.time()

    def add_notice(self, text):
        """Queue `text` for asynchronous delivery over `/api/term/screen`'s SSE stream (see
        `_screen_stream_body()`), as `{"seq": <int>, "text": text}`. MUST be called with
        `self.lock` held -- exactly like every other mutation of `screen`, since a viewer's poll
        of `snapshot()` + this queue must see a consistent pair, never one updated mid-way through
        the other. `seq` is assigned from `self._notice_seq`, which only ever increases (never
        reused, even past the `NOTICE_QUEUE_MAX` cap where the oldest entry is silently dropped by
        the bounded deque itself) -- a client can therefore always detect a gap by seq, and two
        viewers attached to the same `Pty` each track their own delivery position independently
        (their own `since_notice` local, mirroring `since` for row diffs), so one viewer consuming
        a notice can never rob another of it.
        """
        self._notice_seq += 1
        self.notices.append({"seq": self._notice_seq, "text": text})

    def kill(self):
        """SIGKILL the whole process group, not just `pid`.

        pty.fork() makes the child a session leader, so signalling the bare pid was only ever
        clean by accident (the kernel's own SIGHUP to the foreground group happened to take
        grandchildren down with it). A grandchild that ignores SIGHUP -- an ordinary TUI's worker
        thread/process, a watcher -- survives a bare `kill` and keeps running after the PTY is
        marked dead. See term_run.Job.kill's docstring for the fuller account and
        TestProcessGroupKill below for the reproduction this guards against.

        A FOLDER pty's shell has job control, which puts every foreground job -- the `claude`
        this app typed into it -- in its OWN process group. Killing the shell's group alone
        therefore orphans the session's Claude (the kernel's SIGHUP to the foreground group is
        ignorable, and a TUI ignores it), so the foreground group is killed FIRST, here, on the
        one kill path every caller shares (close_pty, the idle reap, test teardown) rather than
        only in close_pty. `close_pty()` is what then PROVES both are gone. Our own process group
        is never signalled -- see `_kill_group`.

        Never SIGKILL a foreground job outright: SIGKILL skips EXIT traps, so a shell killed
        mid-rc leaked its rc jobs' locks -- see KILL_GRACE for the regression. The shell is
        STOPPED while its foreground job is hung up: a live shell would start its next rc job
        and re-send SIGHUP to it, and bash aborts an EXIT trap on a second fatal signal
        (measured, both). During startup the frozen shell's rc job first gets KILL_GRACE to
        finish UNSIGNALLED -- bash 3.2 under load still drops a trap on SIGHUP now and then
        (measured 5/180; 0/300 with this wait). Then the shell is SIGKILLed -- on every path,
        even if the wait raises, so it can never be left stopped; its exit hangs up whatever still holds
        the foreground once, and each group gets KILL_GRACE before its SIGKILL. Any pty, not
        only a folder one: `$SHELL -l` spawned directly (the test suite) runs the same rc files.
        """
        if self.pid > 0 and not self.done:
            own = os.getpgrp()
            # `fg > 0` is load-bearing, not hygiene: once the shell (the session leader) is dead
            # the tty has NO foreground group and tcgetpgrp reports 0 -- and killpg(0) is "my own
            # process group", i.e. this server. Measured, not hypothetical: a second kill() on a
            # not-yet-reaped folder pty took the test runner down with it. Read BEFORE the shell
            # dies, for the same reason.
            # The master cannot close and be reused by another pane during this probe.
            with _LOCK:
                try:
                    fg = os.tcgetpgrp(self.fd)
                except OSError:
                    fg = 0
            if fg > 0 and fg != self.pid and fg != own:
                # Freeze the shell (it starts no next rc job, forwards no SIGHUP), then hang up the
                # job's LEADER alone -- pyenv execs pyenv-rehash, so the leader IS the trap owner,
                # and bash 3.2 skips the trap ~1/40 when it and its child are signalled together
                # (0/40 leader-only, measured). Its children go with the group's SIGKILL below.
                # ponytail: a trap owned by a NON-leader pipeline member gets no grace of its own.
                try:
                    os.kill(self.pid, signal.SIGSTOP)
                    if not self.startup_done:
                        _wait_exit(fg, KILL_GRACE)       # a short rc job just finishes on its own
                    os.kill(fg, signal.SIGHUP)
                    _wait_exit(fg, KILL_GRACE)
                except Exception:
                    pass
                finally:
                    try:
                        os.kill(self.pid, signal.SIGKILL)    # also ends a stopped shell
                    except (ProcessLookupError, PermissionError, OSError):
                        pass
            else:
                fg = 0
                try:
                    os.kill(self.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            # Its exit hangs up the tty's foreground group once -- the shell's own group when no job
            # held it (an rc job sharing that group runs its trap then). Each group gets the grace,
            # then the SIGKILL. pid as the pgid, never getpgid(pid) -- see `_kill_group`.
            for pg in (g for g in (fg, self.pid) if g > 0 and g != own):
                end = time.time() + KILL_GRACE
                while pg == self.pid and time.time() < end and _group_alive(pg):
                    time.sleep(0.02)
                try:
                    os.killpg(pg, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass

    def finish(self):
        """Close the master fd and reap the child -- always called from the reader thread, so
        `waitpid()` happens exactly once and nothing is left as a zombie. The wait is bounded
        (FINISH_REAP_WAIT): a child that outlives its pty must not pin the row, so the one waitpid
        then moves to the orphan reaper (`adopt_orphans`)."""
        got = self.input_lock.acquire(timeout=INPUT_LOCK_WAIT)
        try:
            with _LOCK:
                _retarget(self)
                fd, self.fd = self.fd, -1
                if fd >= 0:
                    if self.fd_pins.get(fd):
                        self.fd_parked.add(fd)
                        print("[bob] terminal %s: fd %d parked behind a stalled writer" % (self.id, fd))
                    else:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
        finally:
            if got:
                self.input_lock.release()
        if self.pid > 0:
            pid, end = self.pid, time.time() + FINISH_REAP_WAIT
            while True:
                try:
                    got, status = os.waitpid(pid, os.WNOHANG)
                except (ChildProcessError, OSError):
                    break
                if got:
                    self.rc = -os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status)
                    break
                if time.time() >= end:      # stuck in the kernel's exit, or outlived its tty: never pin the row on it
                    print("[bob] terminal %s: pid %d still not reaped %gs after its pty closed" % (self.id, pid, FINISH_REAP_WAIT))
                    adopt_orphans([pid])
                    break
                time.sleep(0.05)
        # DELIBERATELY does NOT clear `starting`. The refused child exiting is the NORMAL middle
        # of a recovery, not the end of one: it exits(1) at ~2.61s and `_retry_with_fork` then
        # revives this same Pty with a --fork-session child. Clearing here would reveal the
        # refusal at exactly the moment we exist to hide it. Fail-open is still guaranteed, just
        # by the right owner: `starting` is only ever set for a mode="resume" open, and every such
        # open starts a `_resume_backstop` whose `finally` clears the flag unconditionally within
        # BACKSTOP_WINDOW -- so no pty can be stuck even if the child dies in a way nobody
        # examined. See open_pty()'s readiness-state section.
        if self.login:
            _login_finished(self)       # BEFORE done: the record exists by the time anything sees it end
        self.done = True
        self.ended = time.time()


ORPHAN_POLL = 1.0       # s between WNOHANG passes over adopted pids
ORPHAN_MAX = 4096       # cap on the adopted set; past it new pids are dropped with one log line
_ORPHANS = set()        # pids this image waits on that no Pty/Job owns
_ORPHAN_LOCK = threading.Lock()
_ORPHAN_THREAD = None


def adopt_orphans(pids):
    """Wait on these pids -- our own children nobody else waits on -- from one daemon thread, WNOHANG,
    every ORPHAN_POLL. Only ever waitpid(pid, WNOHANG) on a NAMED pid, never waitpid(-1), which would
    steal a subprocess.Popen's status (Popen then reports returncode 0 for a failed git/gh/lsof).
    Signals nothing. Returns how many were added; starts the thread when it is not running."""
    global _ORPHAN_THREAD
    added, dropped, failed = 0, 0, None
    with _ORPHAN_LOCK:
        for pid in pids:
            pid = int(pid)
            if pid <= 0 or pid in _ORPHANS:
                continue
            if len(_ORPHANS) >= ORPHAN_MAX:
                dropped += 1
                continue
            _ORPHANS.add(pid)
            added += 1
        if _ORPHANS and _ORPHAN_THREAD is None:
            th = threading.Thread(target=_orphan_loop, name="term-orphan-reaper", daemon=True)
            try:
                th.start()          # its first pass blocks on this lock until _ORPHAN_THREAD is set
                _ORPHAN_THREAD = th
            except RuntimeError as e:
                failed = e          # pids stay adopted; the next call retries the start
    if failed is not None:
        print("[bob] orphan reaper did not start (%s); retrying on the next hand-off" % failed)
    if dropped:
        print("[bob] orphan reaper full (%d): %d pid(s) not adopted" % (ORPHAN_MAX, dropped))
    return added


def _reap_now(pid):
    """One waitpid(pid, WNOHANG) on a named pid: True once it is reaped, or is not (or no longer) our child."""
    try:
        got, _ = os.waitpid(pid, os.WNOHANG)
    except (ChildProcessError, OSError):
        return True
    return bool(got)


def _orphan_pass():
    """One WNOHANG pass over the adopted pids: drop each one `_reap_now` is done with."""
    with _ORPHAN_LOCK:
        pids = list(_ORPHANS)
    gone = [pid for pid in pids if _reap_now(pid)]
    if gone:
        with _ORPHAN_LOCK:
            _ORPHANS.difference_update(gone)


def _orphan_loop():
    """Thread body: a pass, then exit (clearing _ORPHAN_THREAD under the lock, so adopt_orphans restarts
    it race-free) once nothing is left, else sleep ORPHAN_POLL."""
    global _ORPHAN_THREAD
    try:
        while True:
            _orphan_pass()
            with _ORPHAN_LOCK:
                if not _ORPHANS:
                    _ORPHAN_THREAD = None
                    return
            time.sleep(ORPHAN_POLL)
    finally:                    # an unexpected exit must not leave a dead thread marked as running
        with _ORPHAN_LOCK:
            if _ORPHAN_THREAD is threading.current_thread():
                _ORPHAN_THREAD = None


def _parse_lstart(s):
    """`ps -o lstart=` under LC_ALL=C TZ=UTC -> epoch seconds, or None when it does not parse."""
    try:
        return calendar.timegm(time.strptime(" ".join(s.split()), "%a %b %d %H:%M:%S %Y"))
    except (ValueError, OverflowError):
        return None


def adopt_inherited(t0):
    """At startup: adopt every child of this process that started before this image (`t0`) -- one a
    previous image of the same PID left behind across an in-place exec, zombie or still exiting. Lists
    them with a read-only `ps -A -o pid=,ppid=,lstart=`; a row whose start time does not parse, or that is
    not strictly before floor(t0), is skipped, so no child this image spawned is ever taken from its owner.
    `ps` missing, slow or unparseable adopts nothing (one log line); never falls back to waitpid(-1)."""
    me, cutoff = os.getpid(), int(t0)
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,lstart="], capture_output=True, text=True,
                             timeout=3, env=dict(os.environ, LC_ALL="C", TZ="UTC")).stdout or ""
    except Exception as e:
        print("[bob] could not list children left by a previous image: %s" % type(e).__name__)
        return 0
    pids = []
    for ln in out.splitlines():
        parts = ln.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        if int(parts[1]) != me:
            continue
        born = _parse_lstart(parts[2])
        # ponytail: lstart has whole-second resolution, so a child the previous image started in t0's own
        # second is not adopted here (it is adopted on the next exec). Strict `<` on floor(t0) is what keeps
        # every child of this image with its owner; don't loosen it to `<=`.
        if born is not None and born < cutoff:
            pids.append(int(parts[0]))
    if not pids:
        return 0
    adopt_orphans([p for p in pids if not _reap_now(p)])    # zombies go now; the still-exiting ones later
    print("[bob] adopted %d children left by a previous image" % len(pids))
    return len(pids)


KILL_GRACE = 1.0
"""How long `Pty.kill()` lets each hung-up process group exit (running its EXIT traps) before
the SIGKILL.
The regression this guards: SIGKILLing a login shell mid-rc killed `pyenv rehash` before its
`trap release_lock EXIT`, leaking ~/.pyenv/shims/.pyenv-shim; every later login shell then
waited 60s per rehash (x2 in a typical .zshrc) -- past FOLDER_STARTUP_WAIT -- so every Resume
ended "shell never reached its prompt". Only a group that ignores SIGHUP (a TUI) pays the wait.
Measured on a real pty: a SIGHUP'd trap owner exits p95 0.19s, max 0.43s -- 0.3s leaked 1 in 40.
The idle reap pays it in full: kill() runs on the reader thread, so the SIGKILLed shell stays an
unreaped zombie (EPERM, counted alive) for the whole wait -- bounded, on the pty's own thread."""


def _group_alive(pg):
    """killpg(pg, 0) -- only ESRCH means gone. macOS answers EPERM once ANY member is a zombie,
    which happens while the rest still run their EXIT trap (measured: treating EPERM as gone
    SIGKILLed the trap mid-run), so EPERM counts as alive; the grace bounds the wait."""
    try:
        os.killpg(pg, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _wait_exit(pid, timeout):
    """Block until `pid` -- not necessarily our child -- has EXITED, or `timeout` passes. Unlike
    kill(pid, 0) a zombie counts as exited: `Pty.kill()` waits on a job whose parent shell it has
    stopped, so nobody reaps it. kqueue NOTE_EXIT where available (macOS/BSD), /proc otherwise."""
    if hasattr(select, "kqueue"):
        try:
            kq = select.kqueue()          # EMFILE must degrade to no grace, never raise into kill()
        except OSError:
            return
        try:
            kq.control([select.kevent(pid, filter=select.KQ_FILTER_PROC,
                                      flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                      fflags=select.KQ_NOTE_EXIT)], 1, timeout)
        except OSError:
            pass                         # ESRCH: already gone
        finally:
            kq.close()
        return
    end = time.time() + timeout
    while time.time() < end:
        try:
            with open("/proc/%d/stat" % pid) as f:
                if f.read().rsplit(")", 1)[1].split()[0] in ("Z", "X"):
                    return
        except (OSError, IndexError):
            return
        time.sleep(0.02)


def _kill_group(pid):
    """SIGKILL a pty.fork() child's whole process group, then the child itself.
    Signals `pid` AS the pgid -- never os.getpgid(pid): pty.fork() returns to the parent before the
    child's login_tty()/setsid(), and in that window getpgid(child) is the PARENT's group (measured
    253/300 on the abandoned-swap path) -- killpg of it SIGKILLed the test runner / would kill this
    server. After setsid pgid == pid, so killpg(pid) reaches grandchildren; before it no group with
    that id exists (ESRCH) and os.kill below reaps the child. Our own group is never a target."""
    if pid <= 0:
        return
    if pid != os.getpgrp():
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _fork_child(cwd, argv, cols, rows):
    """pty.fork() + execvp in `cwd`, sized to (cols, rows) from the very first ioctl (rule 1).
    Returns (pid, fd) -- the raw primitive `spawn()` wraps into a new `Pty`, and the ONE piece
    Option C's backstop (`_resume_backstop`/`_retry_with_fork`) needs to swap a fresh child into
    an EXISTING `Pty` (same tty id) after a refused resume, without re-deriving any of this.

    No shell anywhere on the "resume" path: argv is `["claude", "--resume", sid]`, executed
    directly by execvp, exactly like term_run's own no-shell policy. The "cwd" (plain shell) path
    IS a shell -- the user's own login shell -- because an interactive terminal that cannot run a
    shell is not a terminal; that is the feature this tier exists to provide, not a gap in it.

    Child setup below mirrors term_run.spawn()'s almost line for line -- see that function's own
    comments for why each piece is there (strip_git_env, PAGER/GIT_EDITOR hardening). The only
    difference: COLUMNS/LINES are set to the REAL negotiated size instead of term_run's fixed
    120x30, since a Screen already tracks the true size and there is no reason to lie to the child
    about it.
    """
    pid, fd = pty.fork()
    if pid == 0:                                        # child
        try:
            os.chdir(cwd or "/")
            os.environ["TERM"] = "xterm-256color"
            os.environ["COLUMNS"] = str(cols)
            os.environ["LINES"] = str(rows)
            # Inherited GIT_* would silently retarget a `git` invocation at another repository --
            # see term_run.strip_git_env's docstring for the concrete failure this closes.
            term_run.strip_git_env(os.environ)
            os.environ["GIT_TERMINAL_PROMPT"] = "0"
            # A server started from a Claude's Bash tool would hand this marker on. A pane's Claude is
            # no child of that one, and with it set writes no sessions/<pid>.json and no transcript,
            # so `_repl_is_local` reads a working local REPL as a client and the idle reap closes it.
            os.environ.pop("CLAUDE_CODE_CHILD_SESSION", None)
            os.execvp(argv[0], argv)                     # <-- the only exec on this path
        except Exception:
            pass
        os._exit(127)                                    # execvp only returns on failure
    _set_winsize(fd, rows, cols)
    return pid, fd


def spawn(cwd, argv, cols, rows, login=""):
    """`_fork_child` plus the bookkeeping a caller actually wants: a `Screen`, a `Pty` record,
    and the reader thread that drains the pty into that Screen. See `_fork_child` for the
    fork/exec details."""
    pid, fd = _fork_child(cwd, argv, cols, rows)
    screen = Screen(cols=cols, rows=rows)
    pt = Pty(pid=pid, fd=fd, screen=screen, cwd=cwd, cmd=shlex.join(argv))
    pt.login = login                # before the reader can run, so finish() sees it
    t = threading.Thread(target=_reader, args=(pt,), daemon=True)
    t.start()
    return pt


def _tee_raw(pt, item):
    """Queue bytes or a size event for every raw viewer; drop the oldest item on overflow.

    The reader, notice producer and resize route call this with pt.lock held, ordering each item
    against screen mutation and subscription.
    """
    for q in pt.raw_queues:
        try:
            q.put_nowait(item)
        except queue.Full:
            try:
                q.get_nowait()
            except queue.Empty:
                pass
            try:
                q.put_nowait(item)
            except queue.Full:
                pass


def _repl_is_local(pt):
    """Does the pty's foreground Claude host its conversation here? True when there is no provider
    (the flattened bundle), which keeps the body-rows rule. A dead pty is False."""
    c = _provider()
    if c is None:
        return True
    try:
        return c.repl_is_local(_fg_claude_pid(pt.fd) or os.tcgetpgrp(pt.fd))
    except OSError:
        return False


def _note_activity(pt, now):
    """Idle clock: touch `pt` only when the screen changed in a way that means work. Any change for
    a non-Claude program. For a Claude that hosts its own conversation, a change above the footer
    band (`_body_rows_version`). For a Claude CLIENT (thin, `claude agents`, `claude attach`,
    parked), never: the agents board animates a body row for every session working anywhere on the
    machine, and closing a client does not stop its job. Sampled at most once a second; `_reader`
    calls this every loop. No `ps` unless the screen changed, and none on the first sample."""
    if now - pt._act_t < 1.0:
        return
    pt._act_t = now
    with pt.lock:
        raw = pt.screen.v
    if raw == pt._act_raw:
        return
    first, pt._act_raw = pt._act_raw is None, raw
    v = raw
    if not first and _foreground_is_claude(pt.fd):   # outside pt.lock
        if not _repl_is_local(pt):
            return
        v = _body_rows_version(pt)                  # takes pt.lock itself
    if v != pt._act_v:
        pt.touch()                       # touch BEFORE publishing _act_v: a waiter on _act_v then
        pt._act_v = v                    # never has its backdated last_active overwritten


def _idle_due(pt, now):
    """The idle reap's trigger: no counted activity for TERM_IDLE_TTL_MIN, and no live HOLD pending.
    Deliberately NOT gated on `pt.viewers`: a dashboard pane that merely displays a terminal
    keeps an SSE stream open forever, so a viewer gate meant "never" (term-idle-reap).
    A Config login pty is bounded by LOGIN_WATCH_MAX (`_login_watch`), never by the idle TTL."""
    return not pt.login and now - pt.last_active > config.TERM_IDLE_TTL_MIN * 60 and now >= pt.live_hold


def _reader(pt):
    """Drain the pty into `pt.screen` via `feed()` until EOF, or until the idle timeout fires.
    Owns the reap: the thread that reads the fd is the thread that `waitpid()`s it, so there is exactly one waitpid per child and never a zombie (mirrors term_run._reader).

    The idle check lives in this loop (rather than a separate timer thread) because `select`'s own
    timeout already wakes this thread once a second regardless of PTY activity -- a second thread
    would be more machinery than the bound is worth, exactly the reasoning term_run._reap_old uses
    for not running a background sweep.

    The reap is deferred twice: `_claude_busy` (in-pty tool work: touch, re-probed one TTL later) and
    `_session_live` (the session is live elsewhere: HOLD, re-probed every SESSION_LIVE_RECHECK,
    never touching `last_active`, so the pane closes once the session goes quiet; also held while its
    live daemon job reports an in-flight agent). A pane with no latched session id is resolved
    (`resolve_spawned`) before that judgement, so no open dashboard is needed.
    """
    try:
        while True:
            if pt.screen is not None:
                _note_activity(pt, time.time())
            now = time.time()
            if _idle_due(pt, now):
                if not _pty_session_ids(pt):
                    resolve_spawned()    # latch a Bob-launched new/cwd pane's id (no lock held here; 5 s throttled per pty)
                if _claude_busy(pt):
                    pt.touch()       # in-pty tool work counts as activity; re-probed one TTL later
                    pt.busy_touch = pt.last_active
                    pt.last_hold = "busy"
                elif _session_live(pt, now):
                    pt.live_hold = now + SESSION_LIVE_RECHECK   # HOLD, not touch: reaped once the session goes quiet
                    pt.last_hold = "live"
                else:
                    if pt.screen is not None:
                        _feed_note(pt, "[bob] closed: no activity for %g min (Config → Terminal → Idle terminal TTL)"
                                   % config.TERM_IDLE_TTL_MIN)
                    print("[bob] terminal %s: idle-reaped after %ds (session %s, last hold %r)"
                          % (pt.id, int(now - pt.last_active), ",".join(_pty_session_ids(pt)) or "-", pt.last_hold), flush=True)
                    pt.kill()
                    break
            try:
                r, _, _ = select.select([pt.fd], [], [], 1.0)
            except (OSError, ValueError):
                break
            if not r:
                continue
            try:
                data = os.read(pt.fd, 65536)
            except OSError:                              # EIO == child closed the pty (exited)
                break
            if not data:
                break
            pt.last_output = time.time()   # see the field's own comment: stamped BEFORE feed() so
                                            # a caller polling it never sees a stale "quiet" read
                                            # while this very chunk is still being parsed
            with pt.lock:
                pt.screen.feed(data)
                reply = pt.screen.pop_replies()
                # TEE, not a second read of the fd (rule: "the existing reader thread already
                # feeds Screen; tee the bytes rather than reading the fd twice" -- reading the
                # same fd from two threads would race and split each PTY write unpredictably
                # between them). Every raw_stream() viewer gets the SAME bytes Screen just
                # parsed, unparsed -- see RAW_QUEUE_MAXLEN for the overflow policy.
                _tee_raw(pt, data)
            if reply:
                # The child asked the terminal a question (`ESC[6n`, `ESC[>c`) and is BLOCKING on
                # the answer -- `vim` sends both while starting up. Screen owns no fd, so this
                # loop is the reply channel; without it the emulator is write-only and a TUI
                # simply hangs. Best effort: a failed write here means the pty is already gone,
                # which the next read reports properly.
                try:
                    os.write(pt.fd, reply)
                except OSError:
                    pass
            if pt.screen is None:            # no emulator to judge by: any output is activity
                pt.touch()
    finally:
        pt.finish()


def _live_count():
    return sum(1 for p in PTYS.values() if not p.done)


def _slots_add(n):
    """Reserve `n` slots (folder-shell, overflow and /login reservations). Call UNDER `_LOCK`, in the section that checked them."""
    global _SLOTS_RESERVED
    _SLOTS_RESERVED += n


def _slots_release(n=1):
    """Give back `n` reserved slots once the pty is in PTYS or its spawn failed. Takes `_LOCK` itself."""
    global _SLOTS_RESERVED
    with _LOCK:
        _SLOTS_RESERVED = max(0, _SLOTS_RESERVED - n)


# --------------------------------------------------------------------------- folder terminal
# One login shell per directory, shared by every session in it. A `resume`/`new` open no longer
# execs `claude` in a pty of its own; it is TYPED into that shell as a foreground job, and when
# Claude exits the shell is back at its prompt -- the "original state" -- ready for the next one.
# The kernel already keeps the one fact everything below turns on: an interactive login shell has
# job control, so each foreground job runs in its OWN process group and `tcgetpgrp(master)` names
# it. Idle therefore means "the foreground group IS the shell's", with no `ps`, no parsing and no
# guessing -- one syscall per question, the same one `_foreground_is_claude()` already relies on.
# ponytail: assumes a job-control shell (bash/zsh/fish -- every login shell macOS ships). Under a
# shell without job control (`sh`, `dash`) the foreground group never changes, every job looks
# idle, and a second open would type into the running program. Not guarded: $SHELL is the user's
# own choice and a non-job-control login shell is not one anybody sets.

def _fg_pgid(pt):
    """The pty's foreground process group, or the shell's own pid (== "idle") when the pty is
    dead/closed and the question has no answer -- a finished folder shell has nothing in its
    foreground, and callers must never mistake an OSError for "busy". The same normalisation
    covers a tty with NO foreground group at all (the shell is dead but not yet reaped, and
    tcgetpgrp reports 0): every caller compares the result against `pt.pid` or signals it, and
    0 must never reach `killpg` -- see `Pty.kill()` for the measured consequence."""
    try:
        fg = os.tcgetpgrp(pt.fd)
    except OSError:
        return pt.pid
    return fg if fg > 0 else pt.pid


def _refresh_fg(pt):
    """Reconcile `pt.fg` (what this app believes is running in a folder shell) with what the
    kernel says is in the foreground. Cheap on purpose -- one syscall, no `ps` -- because the
    list poll calls it for every folder pty every ~2s. Call under `_LOCK`, like every other
    mutation of a PTYS-visible field; the decisions built on the result (open_pty's idle check,
    close_pty's busy check) are check-then-act sequences that need the same critical section.

    A foreground group other than the shell's latches `fg_seen_child`; the prompt coming BACK
    after that latch is the job exiting, so the label is cleared and `cmd` reverts to the shell's
    own. The prompt with no job ever seen is the honest gap between a claim and the shell forking
    the typed command -- left alone, until `FG_PENDING_GRACE` says it has been too long (see that
    constant for the two cases it exists for).

    A claim that is still PENDING (`fg_pending`: claimed, not yet typed) is not reconciled at
    all -- neither latched nor cleared. Whatever holds the foreground in that window is by
    definition not the claimed job (it has not been typed), and the latch it would set is what
    turned the prompt's return into "the job exited" before the job existed: `fg` went None
    under a running Claude, a same-session re-open then failed to peek and opened a duplicate
    `--resume`, and close_pty's 409 carried `fg: null`."""
    if pt.fg_pending:
        return
    fg = _fg_pgid(pt)
    if fg != pt.pid:
        pt.fg_seen_child = True
        return
    if pt.fg_seen_child or (pt.fg is not None
                            and time.time() - pt.fg.get("started", 0) > FG_PENDING_GRACE):
        pt.fg_seen_child = False
        pt.fg = None
        _retarget(pt)
        pt.cmd = pt.shell_cmd or pt.cmd


def _fg_public(fg):
    """`fg` as the wire sees it: the claim's server-side bookkeeping (`grants`, a set; `forked`)
    stays off the JSON rows."""
    return None if fg is None else {k: v for k, v in fg.items() if k not in ("grants", "forked", "mix", "exact", "pgid", "attach_short")}


def _record_launch(mix, mode, cwd):
    """Write the launch record of a NEW picker session, only once the pty/shell has taken the line. Never raises."""
    if mix and mode == "new":
        try:
            models.record_session(mix["sid"], mix["wrapper"], mix["roles"], cwd)
        except Exception:
            pass


def _pane_mix(p):
    """The model-picker launch this pane's running Claude came from, or None. A folder shell answers from its current
    claim only (a hand-typed claude later in the same shell must not inherit it)."""
    if p.folder:
        fg = p.fg
        return fg.get("mix") if fg else None
    return p.mix


def _propagate_mix(rows):
    """H2: a pane launched through the picker keeps its wrapper + roles across `/clear` and forks. Any session id the
    pane is now seen running that has no launch record inherits the pane's. Never raises."""
    for r in rows or ():
        try:
            mix, target = r.get("mix"), r.get("target")
            if r.get("daemon"):
                continue          # a daemon-hosted session's model env lives in the daemon, not in this pane
            if mix and target and models.mix_record(target) is None:
                models.record_session(target, mix["wrapper"], mix["roles"], r.get("cwd") or "", parent=mix.get("sid") or "")
        except Exception:
            pass


def _daemon_commands(short, bg):
    """The two commands shown for a session a background daemon hosts: stop it, then resume it (through the model
    picker's recorded wrapper when it has one)."""
    from .registry import resume_cmd_or_plain
    return ["claude stop " + short] + [c for c in [resume_cmd_or_plain(bg, None)] if c]


def _folder_pty(cwd):
    """The live folder shell for `cwd`, or None. Call under `_LOCK`. Equal-STRING match, on
    purpose: `cwd` arrives either verbatim from a session's transcript (`term_gate.session_cwd`)
    or `expanduser`'d from the picker, and both are what the shell was chdir'd into -- there is
    no canonical form to normalise to that would not also change where the shell lives.
    ponytail: `~/foo` and `~/foo/` are two folders here; the picker never emits the second."""
    for p in PTYS.values():
        if p.folder and not p.done and not p.closing and p.cwd == cwd:
            return p
    return None


def _folder_wait_prompt(pt, wait=None):
    """Block until the folder shell is back at its prompt (foreground group == the shell), or
    give up after `wait` (BACKSTOP_WINDOW by default). The backstop's folder counterpart of "the refused child has
    exited": a dedicated pty is simply `done` at that point, a folder pty is idle. False when
    the pty died or was closed meanwhile -- nothing to type into."""
    deadline = time.time() + (BACKSTOP_WINDOW if wait is None else wait)
    while time.time() < deadline:
        if pt.done or pt.closing:
            return False
        if _fg_pgid(pt) == pt.pid:
            return True
        time.sleep(BACKSTOP_POLL)
    return False


def _run_dir(p, sid=None):
    """Where a folder shell's session RUNS (the worktree top) while the shell itself sits at the
    repo root. With an explicit `sid`: its recorded run dir, else the shell's cwd. With none: the
    CURRENT claim's (`p.fg["session"]`) -- only while a claim exists, else `p.cwd`, so a stale
    `run_dirs[""]` from an earlier `new` never labels an idle root shell (review C3). Plain dict
    reads: callable with or without `_LOCK`."""
    if sid is None:
        fg = p.fg
        if fg is None:
            return p.cwd
        sid = fg.get("session") or ""
    return p.run_dirs.get(sid) or p.cwd


def _inject_argv(pt, argv, deferred=False, sid=None):
    """Type `argv` at a folder shell's prompt and press Enter -- the folder counterpart of
    `_fork_child`: where a dedicated pty execs argv directly, the folder shell runs it as a
    foreground job. Built from `inject()`'s own primitives (`_wait_for_quiescence`,
    `_inject_write`, `_bracket_if_needed`, all defined further down) rather than a second typing
    implementation; `shlex.join` makes the line safe for any argv the resume path can build.
    Deliberately does NOT resend the CR the way `inject()` does: a shell prompt never eats an
    Enter, and a second one would run the command twice. Returns (ok, reason) -- `reason` is the
    human-readable failure the caller surfaces as the response `notice`.

    Quiet is not the same as LISTENING, so the prompt is waited for as well: a fresh `zsh -l`
    on this machine hands its foreground to a silent `pyenv rehash` ~0.2s in and keeps it there
    for seconds (longer when several shells start at once and contend for its lock). A line
    typed then sits in the tty's input queue and runs later -- but `fg` would have been claimed,
    seen a job (the rehash), and been cleared as "exited" before Claude ever started. Bounded
    by the same INJECT_MAX_WAIT as the quiescence wait; on expiry a synchronous caller falls back
    to a dedicated pty rather than leaving a line queued behind an unknown job.

    `deferred=True` is `_deferred_folder_start`'s mode: the caller has already waited the shell's
    rc files out (`_folder_settled`), so there is no prompt wait here -- a busy foreground fails
    at once -- and a failed attempt KEEPS `fg_pending` set, the claim staying authoritative while
    the caller settles again and retries (never a second pty).

    Owns the END of the caller's `fg_pending` window (see that field on `Pty`): the flag is
    cleared on every exit, and on the typed exit `fg_seen_child` is reset with it in the same
    critical section, so the only foreground group that can ever latch the claim is one seen
    AFTER Enter -- the job itself. A failed exit leaves the claim for the caller to release."""
    typed = False
    try:
        if not _wait_for_quiescence(pt, quiet_since=pt.last_output):
            return False, "folder shell never went quiet"
        deadline = time.time() + (0 if deferred else INJECT_MAX_WAIT)
        while True:
            # Sample before checking the prompt: a concurrent key must invalidate the check.
            seq = pt.input_seq
            if _fg_pgid(pt) == pt.pid:
                break
            if pt.done or time.time() >= deadline:
                return False, "folder shell never returned to its prompt"
            time.sleep(INJECT_POLL_INTERVAL)
        with _LOCK:
            rd = _run_dir(pt, sid)
        line = shlex.join(argv)
        if rd and os.path.realpath(rd) != os.path.realpath(pt.cwd):
            # The shell sits at the repo root; the session runs in its worktree. Shell-agnostic
            # (zsh/bash/fish) and argv[0] is exactly what gateway.launcher returned -- never
            # shutil.which (the server's PATH can pick a different `claude`, review C1).
            line = "sh -c 'cd \"$0\" && exec \"$@\"' " + shlex.join([rd] + list(argv))
        if "\n" in line or "\r" in line:
            return False, "unsafe path"
        # Never bracketed: macOS /bin/bash 3.2 does not understand bracketed paste and a long
        # worktree line would arrive mangled (row 2). `inject()` keeps its own bracketing.
        with _inject_guard(pt) as fd:
            if fd < 0:
                return False, "write failed"
            # _inject_guard increments input_seq once on acquiring the lock.
            try:
                at_prompt = os.tcgetpgrp(fd) == pt.pid
            except OSError:
                at_prompt = False
            if not at_prompt or pt.input_seq != seq + 1:
                return False, "folder shell never returned to its prompt"
            if not _inject_write(pt, b"\x15"):
                return False, "write failed"
            if not _inject_write(pt, line.encode()):
                return False, "write failed"
            time.sleep(INJECT_KEY_GAP)
            if not _inject_write(pt, b"\r"):
                return False, "write failed"
            typed = True
    finally:
        with _LOCK:
            if typed or not deferred:
                pt.fg_pending = False
            if typed:
                pt.fg_seen_child = False
                if pt.fg is not None:
                    pt.fg["started"] = time.time()   # FG_PENDING_GRACE counts from Enter, not the claim
    pt.cmd = shlex.join(argv)
    pt.touch()
    return True, ""


_MODE_SUFFIX ={"cwd": "-terminal", "new": "-new", "resume": "-resume"}
"""The name suffix each launch mode earns in the terminal list, e.g. a `cwd` open of the
`bob` project reads as `bob-terminal`. The mapping lives HERE, server-side, and
rides out on every `_live_list()` row as `suffix`, because conventions rule 5 says the server
owns the label and the client only renders it: the alternative -- a `{cwd: '-terminal', ...}`
literal in app.js keyed off the `mode` field -- is the client re-deriving a server value, and
the two copies drift the first time a fourth mode appears here and nowhere else. Unknown/empty
modes map to `""` via `.get`, which is why `suffix` can be reported unconditionally."""


def resolve_spawned(throttle=5.0, new_only=False):
    """Latch each session-less terminal onto the Claude session it went on to CREATE.

    A terminal opened in mode `cwd` (a login shell) or `new` (a bare `claude`) starts with
    `Pty.session == ""`, so its row has no id and the client has no title to resolve for it --
    it stays "terminal in ~/foo" forever, even after the user's `claude` has been writing a real
    transcript in that directory for an hour. This walks the candidates and asks the Claude
    provider for the newest transcript rooted at the pty's cwd that appeared AFTER the pty
    started, and on a hit stores it in `Pty.spawned`; `_live_list()` then reports that id and the
    row renames itself on the next poll. A `resume` open is never a candidate: it already has the
    id it was launched against, by definition.

    `new_only` is open_pty's resume-time scan. It probes only `new` launches (a dedicated
    mode=="new" pty or a folder fg new); plain cwd shells are left to the 2s list poll's
    throttled scan.

    LOCK ORDERING -- the point of this function's shape. Both critical sections (the candidate
    scan with its `spawn_probe` reservation, and the per-candidate CLAIM below) are SEPARATE,
    TOP-LEVEL `with _LOCK:` blocks; every filesystem call happens with the lock released, in
    between them. `_LOCK` is the module-wide mutex behind PTYS, and the route that calls this is
    polled every ~2s by every open client -- globbing a session directory while holding it would
    stall `open_pty`, `close_pty`, `resize_pty` and every other terminal route behind directory
    I/O on someone else's disk. `_LOCK` is a plain `threading.Lock()` and is NOT reentrant, so
    the claim block must never be nested inside the scan block (and this function must never be
    called from a caller already holding `_LOCK` -- see `term_list()`'s docstring, which spells
    out that it calls this BEFORE its own critical section for exactly that reason): a nested
    acquire is a hard, unrecoverable deadlock of the whole server, not a slow path. Neither
    critical section touches `pt.lock`, so there is still no lock PAIR to order here.

    Two concurrent list requests cannot double-probe: `spawn_probe` is stamped inside the same
    critical section that selects the candidate, so the second thread's `now - p.spawn_probe >=
    throttle` test fails and it takes no candidates at all.

    CLAIMING IS ATOMIC, AND THE SNAPSHOT ALONE IS NOT ENOUGH. `claimed` is a per-thread snapshot
    of every id a live pty already holds (`session` or `spawned`), and it feeds `exclude` so the
    provider never even offers an id someone owns. But a snapshot goes stale the moment the lock
    drops: two `GET /api/term/list` requests (this is a ThreadingHTTPServer -- two browser tabs
    are two threads) can each snapshot BEFORE either writes, both see the same brand-new
    transcript, and both store it. `spawned` is a permanent latch that is never cleared, so the
    result is two rows wearing the same session name forever. The store below therefore
    RE-ACQUIRES `_LOCK` and re-derives the answer from live PTYS -- not from the stale snapshot
    -- immediately before writing. PTYS is deliberately the single source of truth rather than a
    module-level claimed-id set: a parallel set would have to be invalidated on every teardown
    path (`close_pty`, `_reap`, `Pty.finish`), and the first one that forgot would poison an id
    for the life of the process, whereas a scan of live ptys cannot go stale by construction.

    A cwd holding a FORKED pty is skipped entirely. `_retry_with_fork` swaps a `--fork-session`
    child into a `resume` pty; that child writes a BRAND-NEW transcript in the same cwd whose id
    we can never learn (`store.record_fork` records the PARENT id -- the child's is never
    reported back), so it can never appear in `claimed` and it passes every filter
    `newest_session_in_cwd` applies (source `cli`, started after the neighbour pty). A sibling
    `cwd` shell in that directory would then permanently latch its neighbour's fork onto its own
    row. Since an unattributable fork transcript is indistinguishable from a genuinely new
    session, and a WRONG name on a row is worse than no rename, such a candidate simply keeps
    the name it has. The guard is narrow on purpose -- only a cwd where a forked pty is actually
    live -- so the ordinary case still renames.

    A FOLDER pty is a `cwd` shell and latches exactly like one for the first session it creates
    -- but a `new` typed into it (`Pty.fg` with `mode == "new"` and no session yet) is ALSO a
    candidate, every time, with the probe anchored on the JOB's start (`fg["started"]`) rather
    than the shell's: the shell may be hours old and have latched long ago, and the question is
    "which transcript did THIS job create". A hit fills `fg["session"]` (so the row can name the
    running session) and still latches `spawned` if that was never set. A `resume` typed into
    it is never a candidate for the same reason a `resume` pty never was -- its id is known --
    and cannot be mis-latched either way: `newest_session_in_cwd` matches on a session's START,
    and a resumed transcript started before the job did.

    Never raises: a missing/broken provider (the flattened `dist/bob.py` has no
    `bob.providers` package at all) or a failing probe just leaves `spawned` empty, which
    is exactly the pre-existing behaviour.

    COST CEILING. A warm probe measures ~10ms, and probes run one per candidate, synchronously,
    on the request thread. At `config.MAX_TERMS`'s ceiling of 64 session-less terminals that is
    ~0.6s on one poll -- tolerable because `throttle` means any given pty is probed at most once
    per 5s and a latched pty stops being a candidate forever after. If it ever does bite, the
    upgrade is to move the probe loop (everything between the two critical sections) onto a
    single background thread that writes `spawned` the same way; nothing else in the design has
    to change. Not built now -- a background thread for a cost nobody has hit is machinery the
    bound does not yet justify.
    """
    now = time.time()
    with _LOCK:
        claimed = set()
        forked_cwds = set()
        cands = []
        for p in PTYS.values():
            if p.done or p.login:
                continue
            if p.session:
                claimed.add(p.session)
            if p.spawned:
                claimed.add(p.spawned)
            if p.forked:
                forked_cwds.add(p.cwd)   # see the docstring: this directory may hold a fork
                                          # transcript whose id nobody can attribute
                forked_cwds.add(_run_dir(p))
                forked_cwds.update(d for d in p.run_dirs.values() if d)   # worktree tops it ran in
            fg = p.fg if p.folder else None
            if fg is not None and fg.get("session"):
                claimed.add(fg["session"])
            if p.exact_sid or (fg and fg.get("exact")):
                continue
            # A `new` typed into a folder shell whose transcript is not yet known -- see the
            # docstring's folder paragraph: probed from the JOB's start, not the shell's.
            fg_new = fg is not None and fg.get("mode") == "new" and not fg.get("session")
            latch = (p.mode == "new") if new_only else (p.mode in ("cwd", "new"))
            if (((latch and not p.spawned) or fg_new)
                    and _run_dir(p) not in forked_cwds and now - p.spawn_probe >= throttle):
                cands.append((p, fg["started"] if fg_new else p.started))
        # A forked pty later in the iteration cannot un-select a candidate already appended above
        # (PTYS is a dict, so the order is arbitrary), so the filter is applied once more here,
        # against the COMPLETE set -- still inside the same critical section, still no I/O.
        cands = [(p, after) for p, after in cands if _run_dir(p) not in forked_cwds]
        for p, _ in cands:
            p.spawn_probe = now     # reserve, under the lock, before any I/O below
    # ---- _LOCK IS RELEASED FROM HERE DOWN: filesystem work only, until the claim block below
    # ---- re-acquires it. No _live_list, and no acquire that is NESTED inside another.
    if not cands:
        return
    try:
        # Guarded, late-bound, and an *expression* rather than a `from . import` statement --
        # the same idiom registry._attached_pty() uses to reach into this module, and for the
        # same two reasons: the provider is only needed on this rare path (this module is
        # imported at server startup), and scripts/bundle.py's strip_module() leaves an
        # __import__ call alone, so in the flattened bundle this simply raises and we return.
        _claude = __import__("%s.providers.claude" % __package__, fromlist=["claude"])
    except Exception:
        return
    exclude = tuple(claimed)
    for p, after in cands:
        rdir = _run_dir(p)      # the worktree for a folder shell's claim, else its cwd
        try:
            sid = _claude.newest_session_in_cwd(rdir, after, exclude=exclude)
        except Exception:
            sid = ""
        if not sid:
            continue
        # THE CLAIM. A separate, top-level `with _LOCK:` -- never nested inside the scan above,
        # which closed long ago (`_LOCK` is not reentrant; nesting would deadlock the server).
        # Everything inside is a plain attribute read/store over live ptys: no I/O, no `pt.lock`,
        # no call that could re-enter this lock, so the section is O(live ptys) and bounded.
        # `claimed`/`forked_cwds` were accurate when they were snapshotted and may not be now, so
        # both questions are asked again HERE, against live PTYS, in the same critical section
        # that does the store -- which is what makes the claim atomic rather than check-then-act.
        with _LOCK:
            taken = any(
                (q.session == sid or q.spawned == sid)
                or (q.forked and _run_dir(p) in (q.cwd, _run_dir(q), *q.run_dirs.values()))
                for q in PTYS.values() if not q.done)
            if not taken and not p.exact_sid and not (p.folder and p.fg and p.fg.get("exact")):
                if not p.spawned:
                    p.spawned = sid    # the first-session latch, exactly as before
                    _retarget(p)
                fg = p.fg if p.folder else None
                if fg is not None and fg.get("mode") == "new" and not fg.get("session"):
                    fg["session"] = sid    # the running job now has a name (folder ptys only)
                    _retarget(p)
        # Claimed either way -- by us, or by whoever won the race -- so it must not be re-offered
        # to a later candidate sharing this cwd.
        claimed.add(sid)
        exclude = tuple(claimed)


def _cmd_argv(cmd):
    try:
        return shlex.split(cmd or "")
    except ValueError:
        return (cmd or "").split()


def _strip_env(argv):
    """`argv` without a leading `env [-u VAR]... [VAR=val]...` prefix (the model picker's launch shape)."""
    if not argv or os.path.basename(argv[0]) != "env":
        return argv
    i = 1
    while i < len(argv) and (argv[i] == "-u" or "=" in argv[i]):
        i += 2 if argv[i] == "-u" else 1
    return argv[i:]


def _cmd_argv0(cmd):
    """`_cmd_argv(cmd)` with the model picker's `env` prefix skipped: argv[0] is the wrapper or claude."""
    return _strip_env(_cmd_argv(cmd))


def _argv_name(argv):
    """Basename of the program an argv runs, ignoring an `env` prefix (the startup notes name the wrapper, not env)."""
    a = _strip_env(list(argv or ()))
    return os.path.basename(a[0]) if a else ""


def _wrapper_live(path):
    """[{id, title}] of the live Bob panes whose command (after the env prefix) or folder-claim record is exactly
    this wrapper."""
    out = []
    with _LOCK:
        for p in PTYS.values():
            if p.done or p.closing:
                continue
            mix = _pane_mix(p)
            a = _cmd_argv0(p.cmd)
            if (mix and mix.get("wrapper") == path) or (a and a[0] == path and not p.folder):
                out.append({"id": p.id, "title": os.path.basename(p.cwd or "") or p.id})
    return out


def _wrapper_live_count(path):
    return len(_wrapper_live(path))


def _cmd_gateway(cmd, or_launcher):
    """gateway.OPENROUTER when `cmd` is/starts with the OpenRouter launcher path (it may hold spaces,
    so a prefix test, not shlex) or its argv[0] equals it; gateway.ANTHROPIC for a `claude` argv[0]; else ""."""
    cmd = cmd or ""
    if or_launcher and (cmd == or_launcher or cmd.startswith(or_launcher + " ")):
        return gateway.OPENROUTER
    argv = _cmd_argv0(cmd)
    a0 = argv[0] if argv else ""
    if a0 and or_launcher and a0 == or_launcher:
        return gateway.OPENROUTER
    return gateway.ANTHROPIC if os.path.basename(a0) == "claude" else ""


def _login_ok(cmd, or_launcher):
    """Server policy for the in-terminal /login button: only a pty the app launched with the Anthropic
    `claude` launcher, never a `claude attach` pane."""
    return _cmd_gateway(cmd, or_launcher) == gateway.ANTHROPIC and _cmd_argv(cmd)[1:2] != ["attach"]


def _term_title(p, or_launcher=""):
    """Tab title "<folder> - <Anthropic models|OpenRouter models> - <Claude Code|Auggie>". Read off
    `p.cmd`'s argv[0] (the shell when idle, the launcher once a job runs): the configured OpenRouter
    launcher path -> OpenRouter, `claude` -> Anthropic, `auggie` -> "<folder> - Auggie" (no gateway
    part), anything else "<folder> - Terminal". `or_launcher` is `gateway.or_launcher()[0]`.
    The label follows `p.cmd`, so known gaps: (a) the `claude attach` retry pane (bare "claude") on an
    OpenRouter session reads Anthropic; (b) clearing/changing the OpenRouter launcher setting after
    spawn makes a running OpenRouter tab read "Terminal"; (c) `claude` typed by hand into a folder
    shell reads "Terminal" (`_refresh_fg` never rewrites cmd), as does the brief window before a
    deferred claim is injected; (d) the Auggie branch is unreachable from terminals today (nothing
    spawns/injects `auggie`) -- kept so a future Auggie launch labels correctly.
    ponytail: label is derived from the lossy cmd string; upgrade = store the gateway on Pty at the cmd= sites."""
    rd = _run_dir(p)   # where claude runs (the worktree), not the shared shell's folder
    folder = os.path.basename((rd or "").rstrip(os.sep)) or rd or ""
    gw = _cmd_gateway(p.cmd, or_launcher)
    if gw == gateway.OPENROUTER:
        tail = ["OpenRouter models", "Claude Code"]
    elif gw == gateway.ANTHROPIC:
        tail = ["Anthropic models", "Claude Code"]
    elif os.path.basename((_cmd_argv(p.cmd) or [""])[0]) == "auggie":
        tail = ["Auggie"]
    elif _cmd_argv0(p.cmd) != _cmd_argv(p.cmd) and _cmd_argv0(p.cmd):      # a model-picker wrapper: name it
        tail = [os.path.basename(_cmd_argv0(p.cmd)[0]), "Claude Code"]
    else:
        tail = ["Terminal"]
    return " - ".join([folder] + tail if folder else tail)


def _idle_note(pt, now):
    """Server-owned idle clock and any still-current reap hold."""
    if pt.login:
        return ""
    idle_s = int(now - pt.last_active)
    note = "idle %d min" % (idle_s // 60)
    if pt.last_hold == "busy" and pt.last_active == pt.busy_touch and idle_s < config.TERM_IDLE_TTL_MIN * 60:
        note += " · held: tool work"
    elif pt.last_hold == "live" and now < pt.live_hold:
        note += " · held: session live"
    return note


def _live_list(orl=None, hide_login=False):
    """The live PTYs as plain dicts, oldest first -- what `open_pty()`'s 429 hands back so the
    client can show WHICH terminals hold the slots and close one, and what `GET /api/term/list`
    (below) hands back on demand for the same purpose. Call under `_LOCK`.

    `session`/`mode`/`suffix` are always present, even when empty (a plain `cwd` shell has no
    session) -- the client must see `""`, never `undefined`, so a "peek into this terminal" link
    can always be built the same way. `forked` rides along for the same reason: it is the LIVE
    value of `Pty.forked`, so it reflects a LATE backstop retry too (unlike the POST
    /api/term/pty response, which necessarily went out before `_resume_backstop` could flip it).
    Without it a peeked terminal silently loses its `⑂ fork` chip, because the peek URL can only
    carry what this row exposes.

    `session` is `spawned or session`: a `cwd`/`new` terminal that has since created its own
    Claude session (see `resolve_spawned()` above) reports THAT id, so the row follows the real
    session and the client's id -> title lookup renames it with no user action. `suffix` is the
    server's own label for the LAUNCH mode (`_MODE_SUFFIX`) and is deliberately NOT recomputed
    when a session is resolved -- how the terminal was opened doesn't change just because we
    finally learned what it created -- and it is a plain lookup with a `""` default so an
    unrecognised or empty mode still yields a key, never a missing one (conventions rule 5: the
    label is the server's to decide, the client's only to render).

    `folder`/`overflow`/`fg` are the folder-terminal fields (see the "folder terminal" section
    above): `fg` is the label dict or null, so a row can say "running <session>" and a close can
    warn before killing it. Callers refresh `fg` (`_refresh_fg`) before building the list --
    this only reports. `orl` is `gateway.or_launcher()[0]`, computed by the caller BEFORE taking
    `_LOCK` (it stats the filesystem); `None` falls back to computing it here (direct callers only).

    `title` is the server's browser-tab label, always a str (see `_term_title`). `idle_s`/`viewers`/
    `last_hold` expose the idle clock (seconds idle, attached viewers, what the reap last deferred on)."""
    orl = gateway.or_launcher()[0] if orl is None else orl   # fallback for callers not under _LOCK
    now = time.time()
    return [{"tty": p.id, "cmd": p.cmd, "cwd": _run_dir(p), "shell_cwd": p.cwd, "started": p.started,
             "session": p.spawned or p.session, "mode": p.mode,
             "live_session": _pane_sid(p)[0], "identity": _pane_sid(p)[1],
             "suffix": _MODE_SUFFIX.get(p.mode, ""), "forked": p.forked,
             "title": _term_title(p, orl),
             "folder": p.folder, "overflow": p.overflow, "fg": _fg_public(p.fg),
             "idle_s": int(now - p.last_active), "viewers": p.viewers, "last_hold": p.last_hold,
             "idle_note": _idle_note(p, now)}
            for p in sorted(PTYS.values(), key=lambda p: p.started) if not p.done and not (hide_login and p.login)]


def _reap():
    """Drop finished PTYs older than `_REAP_LINGER` so PTYS cannot grow without bound. Called from
    EVERY route, not just `open_pty()` -- see term_run._reap_old's docstring for why an
    open-once-only sweep leaves a pinned record for the life of the process. An overflow pty
    gets no linger at all -- see `_REAP_LINGER`'s own comment."""
    cut = time.time() - _REAP_LINGER
    for tid in [t.id for t in PTYS.values() if t.done and (t.overflow or t.ended < cut)]:
        PTYS.pop(tid, None)


def _peer_gone(handler):
    """True once the SSE client has closed its end. See term_run._peer_gone's docstring for why a
    failed write alone is not a reliable detector (the first send after a peer vanishes lands in
    the kernel buffer; only the SECOND write raises) -- same reasoning, same technique, here."""
    try:
        r, _, _ = select.select([handler.connection], [], [], 0)
        return bool(r) and handler.connection.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


def _write(handler, text):
    """One SSE write+flush inside the repo's BrokenPipeError/ConnectionResetError guard
    (conventions rule 8). Returns False once this client is gone."""
    try:
        handler.wfile.write(text.encode())
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError):
        return False


# ------------------------------------------------------ Option C: the resume backstop
#
# term_gate.resume_argv() (Option A, the fast path) no longer guesses --fork-session up front
# at all -- see that function's docstring for why a transcript-based guess turned out to be
# over-broad, and why a live registry cross-check measured too slow (750-960ms/call on this
# machine) to run synchronously on every resume. So EVERY `mode="resume"` open relies on this
# backstop now, not just the ones the fast path missed. The CLI's own EARLY OUTPUT is the only
# signal left, and it can only arrive AFTER open_pty() has already spawned the child. Both
# functions below therefore run in a background thread, started by open_pty() right after spawn,
# and are the one legitimate reason a "late fork" exists: the POST /api/term/pty response (see
# open_pty()'s own docstring) has necessarily already gone out with `forked` reflecting only the
# fast-path decision (today: always False) by the time either of these could fire.

BACKSTOP_WINDOW = 8.0
"""Total seconds `_resume_backstop` watches a fresh `mode="resume"` child's output for either
the bg-agent refusal or the missing-transcript message before giving up. Bounds the ONE daemon
thread this spawns per resume so it can never run forever against a hung child.

WAS 2.5, on the matrix's claim (docs/claude-resume-command-matrix.md) that the refusal
"self-terminates almost immediately". Re-measured against a real pty on this machine, a genuine
background-agent refusal takes **2.05s to print and 2.61s to exit(1)** -- the CLI's own startup
dominates, and the exit landed PAST the old deadline every time. So the watcher gave up ~0.1s
before the `pt.done`/`pt.rc` it is waiting for existed, and `_retry_with_fork` could not fire
even once the matcher was fixed. 8.0 is headroom over a slow cold start, not a tuned deadline.

An ordinary (non-refused) resume now holds its watcher thread for the full 8s instead of 2.5s,
which is why the buffer it scans is capped -- see BACKSTOP_SCAN_BYTES."""


BACKSTOP_SCAN_BYTES = 65536
"""How much of a watched child's output `_resume_backstop` keeps to match against. The whole
buffer is re-scanned on every BACKSTOP_POLL tick, so an unbounded one makes a chatty resume
(a long transcript replaying into the pane) quadratic for the length of the window -- a cost
that tripled when the window went 2.5 -> 8.0. Both markers are ~100 bytes and are printed
before anything else the CLI emits, so a tail this size cannot lose a match that a full buffer
would have found; the tail (not the head) is kept so the wrap-spanning normalisation still sees
whole lines."""

BACKSTOP_POLL = 0.1
"""How often `_resume_backstop` re-checks its tee'd output and `pt.done`/`pt.rc` while inside
BACKSTOP_WINDOW -- small relative to that window so a fast refusal is noticed promptly."""

BACKSTOP_DONE_GRACE = 0.3
"""Once the child has exited, how much longer `_resume_backstop` keeps watching before giving
up -- gives any output already in flight (queued but not yet delivered to this watcher's tee) a
moment to arrive, without extending every ordinary (non-refused) resume's watch out to the full
BACKSTOP_WINDOW."""

BACKSTOP_SETTLE = 0.5
"""How long `_resume_backstop` waits, after a watched child's FIRST output arrives, before it
will conclude "this is an ordinary resume, not a refusal" and clear `Pty.starting` early (see
open_pty()'s readiness-state section). The refusal marker can arrive split across chunks, so
non-matching bytes on the very first poll are not proof of anything by themselves -- this window
gives a genuinely-in-progress marker time to finish arriving before the non-match is trusted.

0.5 is comfortably UNDER the measured 2.05s at which a real refusal's marker prints (see
BACKSTOP_WINDOW's docstring): on this machine a refused resume produces NO output at all until
that marker (and its preamble) lands in one piece, so this window elapses while a genuine
refusal is still completely silent -- `text` stays empty, `first_output_at` stays unset, and the
clear never fires for it. An ordinary resume, by contrast, starts painting well inside 0.5s, so
its `starting` placeholder clears promptly instead of sitting through the full BACKSTOP_WINDOW."""

ATTACH_SETTLE = 4.0
"""How long `_resume_backstop` watches a swapped-in `claude attach` child (see
`_retry_with_attach`) before concluding the recovery worked -- at which point it RETURNS, and its
`finally` clears `Pty.starting` on the way out. The sibling of BACKSTOP_SETTLE for the one child
that constant cannot judge.

**ANCHORED ON THE SWAP, NOT ON OUTPUT -- and that is the whole point of it being a separate
constant.** The obvious implementation is to re-arm BACKSTOP_SETTLE's own machinery for the
replacement child (reset `first_output_at`, drop `buf`) and let "first printable output + 0.5s"
decide again. That was tried and it DOES NOT WORK, for a reason nothing about the constants
suggests: `_retry_with_attach` calls `_feed_note`, and `_feed_note` pushes its line through
`_tee_raw` onto every `pt.raw_queues` entry -- INCLUDING this watcher's own queue. So the
re-armed clock anchors on OUR OWN injected note, roughly at the swap, and fires ~0.5s later no
matter what the attach child is doing; measured, the churn came straight back at attach
lifetimes past 0.5s. Any future output-anchored scheme hits the same wall. Don't re-try it.

**WHY 4.0.** What must NOT happen is the settle firing while a failing attach is still on its way
to dying -- that hands the user a dead pane instead of the fork fallback, which is the original
bug. The measured death of the analogous child (a refused `claude --resume`, same binary, same
cold start dominating) is 2.61s: prints at 2.05s, exits at 2.61s (see BACKSTOP_WINDOW). Add
BACKSTOP_POLL of observation lag and the number to beat is ~2.7s. 4.0 leaves ~1.3s of margin,
about 50% over measured, and is deliberately biased LONG: the two failure directions are not
symmetric -- too short costs the user a dead terminal, too long costs them a slightly longer
"starting…". It is also exactly half of BACKSTOP_WINDOW, which is the placeholder the pane would
otherwise sit through, and it stays well clear of that outer bound so the deadline never
pre-empts this."""


def _feed_note(pt, text):
    """Record a LATE-firing Option-C event (see the section docstring above) on EVERY channel a
    viewer -- grid or raw -- can learn about it from. The POST /api/term/pty response already
    went out by the time either condition below can possibly be known, so none of these is that
    response; the line is built exactly ONCE and fed to all three sinks so they can never drift
    into slightly different wording:

    1. `pt.screen.feed(line)` -- a synthesized, CRLF-terminated status line written straight into
       the grid. This is what makes the note visible to a `screen_stream()`/grid-renderer viewer
       (it rides the ordinary row-diff protocol, no client change needed), and it is what a LATE
       grid viewer (one that attaches after this fires) still sees too: the line is baked into
       row content a fresh `since=-1` snapshot replays in full, same as any other output.
    2. `_tee_raw(pt, line)` -- the SAME bytes pushed onto every currently-open `raw_stream()`
       viewer's queue, exactly the way `_reader()` tees genuine PTY output (see that function and
       `_tee_raw`'s own docstring): this is what makes the note visible to a `raw_stream()`/
       xterm.js-renderer viewer. The raw tee itself is live-only, but a later viewer reconstructs
       visible and retained text through the serialized screen bootstrap.
       **Never write `line` to `pt.fd`** -- these bytes are a synthesized notice for viewers, not
       input to the child process; writing them to the pty would send them to the running program
       as keystrokes.
    3. `pt.add_notice(text)` -- the structured, per-viewer-tracked queue BOTH stream routes now
       deliver from: `_screen_stream_body()` merges it into the SSE frame's `notices` key (added
       alongside `screen.snapshot()`'s own fields, never inside `Screen` itself -- the queue lives
       on `Pty`, `Screen` has no notion of it), and `_raw_stream_body()` walks the SAME queue to
       emit a named `event: notice\\ndata: <json>\\n\\n` frame on the raw byte SSE connection --
       see that function's own docstring for the mechanism. This replays the structured notice
       independently of the reconstructed screen text on a later attach.

    All three happen under ONE `pt.lock` acquisition -- the same lock `_tee_raw`'s other caller
    (`_reader`) and every other mutator of `pt.screen`/`pt.raw_queues` already holds -- so a
    concurrent `_screen_stream_body()` or `raw_stream()` poll can never observe one sink updated
    without the others.
    """
    with pt.lock:
        line = ("\r\n" + text + "\r\n").encode("utf-8", "replace")
        pt.screen.feed(line)
        _tee_raw(pt, line)
        pt.add_notice(text)


def _folder_retype(pt, sid, argv, forked=False):
    """The folder-pty half of both retries below: instead of `_fork_child`-ing a replacement
    child into the pty (a pid swap -- there is no pid to swap in a shared shell, and a second
    `claude` forked beside the shell would fight it for the tty), wait for the refused `claude`
    to hand the prompt back, re-claim `fg` for this retry and TYPE `argv` at that prompt, exactly
    as open_pty() typed the original. Same `_LOCK` mutual exclusion against `close_pty` as the
    swap it replaces: `closing` is read and the claim written in one critical section, so a ✕
    that lands first wins and nothing is typed into a shell that is being killed (a ✕ landing
    after the claim kills the shell under the write, which then simply fails). The claim is
    made PENDING (`fg_pending`, the same discipline as open_pty's claim) so `_refresh_fg()`
    leaves it alone until `_inject_argv` has typed the line and reset `fg_seen_child` itself.
    True once the line has been typed; False when there was nothing to type into (dead/closed
    pty, prompt never came back, write failed).

    The same critical section also refuses to type OVER another session's claim: the prompt
    can be showing because `_refresh_fg()` cleared this retry's own `fg` when the refused
    `claude` exited and a NEW open has since claimed the shell for a different session (or a
    `new`) and is still in its pending window. Re-claiming there would type this retry into
    the line the other open is about to type -- two jobs queued at one prompt. That refusal
    is surfaced as a notice (the pane belongs to the other session now, so nothing is fed
    into its screen) and reported False like every other "nothing to type into"."""
    if not _folder_wait_prompt(pt):
        print("[bob] terminal %s: folder shell never returned to its prompt -- "
              "retry abandoned" % pt.id)
        return False
    with _LOCK:
        abandoned = pt.closing
        other = pt.fg if pt.fg is not None and pt.fg.get("session") != sid else None
        if not abandoned and other is None:
            pt.fg = {"session": sid, "exact": "" if forked else sid,
                     "attach_short": argv[2] if len(argv) == 3 and argv[1] == "attach" else "",
                     "mode": "resume", "started": time.time(), "grants": {sid},
                     "mix": models.pane_mix(sid)}
            _retarget(pt)
            pt.ident = None
            if forked:
                pt.fg["forked"] = True    # tagged IN the claim: no window where _session_ptys sees it untagged
            pt.fg_seen_child = False
            pt.fg_pending = True
    if abandoned:
        print("[bob] terminal %s: retry abandoned -- closed while waiting for the "
              "folder shell" % pt.id)
        return False
    if other is not None:
        what = "%s %s" % (other.get("mode") or "job", other.get("session") or "session")
        print("[bob] terminal %s: retry abandoned -- the folder shell was claimed for "
              "%s meanwhile" % (pt.id, what))
        with pt.lock:
            pt.add_notice("[bob] note: the retry for session %s was abandoned -- this "
                          "folder terminal is now running %s" % (sid, what))
        return False
    ok, why = _inject_argv(pt, argv, sid=sid)
    if not ok:
        print("[bob] terminal %s: could not type the retry into the folder shell (%s)"
              % (pt.id, why))
        with _LOCK:
            pt.fg = None
            _retarget(pt)
        return False
    return True


def _install_child(pt, pid: int, fd: int, screen, cmd: str, **extra) -> bool:
    """Install a child in input_lock -> _LOCK -> pt.lock order; false leaves fd to caller."""
    if not pt.input_lock.acquire(timeout=INPUT_LOCK_WAIT):
        return False
    try:
        with _LOCK:
            if pt.closing:
                return False
            old_fd = pt.fd
            with pt.lock:
                pt.screen = screen
            pt.pid, pt.fd = pid, fd
            pt.cmd = cmd
            pt.done, pt.rc, pt.ended = False, None, 0.0
            for name, value in extra.items():
                setattr(pt, name, value)
            _retarget(pt)
            if old_fd >= 0 and old_fd != fd:
                if pt.fd_pins.get(old_fd):
                    pt.fd_parked.add(old_fd)
                else:
                    try:
                        os.close(old_fd)
                    except OSError:
                        pass
            return True
    finally:
        pt.input_lock.release()


def _retry_with_fork(pt, sid, cols, rows):
    """The one-shot retry itself: fork a NEW child with --fork-session (reusing term_gate.
    resume_argv's own argv-building rather than re-deriving `["claude", "--resume", sid]`) and
    swap it into THIS SAME `Pty` -- same tty id the client already holds, fresh `Screen`, a new
    `_reader` thread. Called at most once per `_resume_backstop` run (that caller returns
    immediately after this), so this itself never loops.

    On a FOLDER pty nothing is forked: the retry is typed into the shared shell instead
    (`_folder_retype`), the same reader keeps reading, and everything else -- the pre-exec
    snapshot, `forked`, `record_fork`, the note, the `starting` clear -- is unchanged."""
    try:
        argv = list(pt.resume_base) if pt.resume_base is not None else term_gate.resume_argv(sid)
    except gateway.GatewayError as e:     # the launcher setting was cleared mid-resume
        _feed_note(pt, "[bob] note: " + str(e))
        with pt.lock:
            pt.starting = False
        print("[bob] terminal %s: resume retry for session %s abandoned: %s" % (pt.id, sid, e))
        return
    if "--fork-session" not in argv:
        argv.append("--fork-session")
    try:
        gate = models.gate_argv(argv, reservation=pt.reservation)
    except gateway.GatewayError as e:     # the wrapper's proxy is restarting under another owner
        _feed_note(pt, "[bob] note: %s The resume was not retried." % e)
        with pt.lock:
            pt.starting = False
        print("[bob] terminal %s: resume retry for session %s abandoned: %s" % (pt.id, sid, e))
        return
    started = []
    try:
        _fork_retry(pt, sid, argv, cols, rows, started)
    finally:
        if gate is not None:
            gate.handoff() if started else gate.release()


def _fork_retry(pt, sid, argv, cols, rows, started):
    """`_retry_with_fork` past its gate; appends to `started` once the fork retry is typed or spawned."""
    # The line every genuine background-agent resume now prints once, since Option A no longer
    # forks proactively (see term_gate.resume_argv's docstring) -- this backstop firing is the
    # EXPECTED path for those, not a failure detector any more.
    print("[bob] terminal %s: resume refusal backstop fired for session %s -- "
          "retrying with --fork-session" % (pt.id, sid))
    # Captured HERE, BEFORE _fork_child's execvp below -- not after, and not folded into the
    # record_fork() call further down. store.record_fork's whole fork-lineage design (see
    # store.py's "fork lineage" module comment) depends on `pre_existing` naming every session id
    # that existed BEFORE the child could possibly have written its own transcript. Captured after
    # the exec, a fast-writing child could land IN this very listing and get permanently excluded
    # as "pre-existing" -- exactly the ordering bug store.py's defect-2 fix closes. A bookkeeping
    # failure here must never turn the user-visible recovery (the fork retry itself) into a crash,
    # so it's swallowed exactly like the record_fork() call below already is -- but see the
    # `except` branch just below for why `fork_snapshot` must NOT simply come back `None` on
    # that path.
    try:
        fork_snapshot = store.capture_fork_snapshot(sid)
    except Exception as exc:
        print("[bob] terminal %s: capture_fork_snapshot failed for session %s: %r"
              % (pt.id, sid, exc))
        # NOT `None` -- to record_fork(), `snapshot=None` means "no snapshot was
        # supplied, please self-capture", and a self-capture here would run AFTER
        # _fork_child's execvp below, reopening the exact pre-exec-vs-post-exec race
        # this whole capture-before-exec dance exists to close. Passing an explicit,
        # unusable snapshot instead makes record_fork() use it as given: `pre_existing:
        # None` trips resolve_fork_child's refuse-gate, so the fork honestly stays
        # unresolved (and is retried, then abandoned) rather than silently swallowing
        # the child forever.
        fork_snapshot = {"parent_uuids": [], "parent_dir": "", "pre_existing": None, "parent_ct": None}
    if pt.folder:
        # Typed, not forked -- see the docstring. The snapshot above was still captured BEFORE
        # the line was typed, which is the ordering record_fork() depends on. `forked` stays set
        # for the life of the folder pty even after this child exits (it is never cleared for a
        # dedicated pty either): resolve_spawned()'s fork-transcript guard hangs off it, and a
        # wrong name on a row is worse than a stale ⑂ chip.
        # ponytail: the chip outlives the fork it describes on a folder row.
        if not _folder_retype(pt, sid, argv, forked=True):
            return
        started.append(True)
        with _LOCK:
            pt.forked = True
        try:
            store.record_fork(sid, _run_dir(pt, sid), time.time(), fork_snapshot)
        except Exception as exc:
            print("[bob] terminal %s: record_fork failed for session %s: %r" % (pt.id, sid, exc))
        _feed_note(pt, "[bob] note: the resume was refused as a running background agent; "
                       "retried automatically with --fork-session -- this is now a COPY under a "
                       "new session id, not the live agent")
        with pt.lock:
            pt.starting = False
        return
    pid, fd = _fork_child(pt.cwd, argv, cols, rows)
    screen = Screen(cols=cols, rows=rows)     # allocate before the lock; it touches nothing shared
    # MUTUAL EXCLUSION, not another re-check. `close_pty` and this swap are two check-then-act
    # sequences over the same two fields, and every version of this guarded by an extra check just
    # moved the window: the caller's `not pt.closing`, then a re-check after `_fork_child`, then
    # the ~12us between that re-check and `done = False`. In each one `pt.done` is still True, so
    # `close_pty` sets `closing`, reads `done`, and takes the {"closed": false} NO-KILL branch --
    # and the swap commits behind it, handing an already-closed pty a fresh --fork-session child.
    # A fourth check would only make the window smaller again.
    #
    # So both sides run their read-decide-write under `_LOCK` instead, and whichever gets there
    # first wins deterministically:
    #   close first  -> `closing` is set, this block abandons the fork, the pty stays dead.
    #   swap first   -> `done` is False by the time close_pty looks, so it takes the KILL branch
    #                    and kills the child we just forked.
    # Either order frees the slot. (`pt.lock` nests inside `_LOCK` here; no path in this module
    # takes them the other way round -- every `with pt.lock` block closes before any `with _LOCK`.)
    if not _install_child(pt, pid, fd, screen, shlex.join(argv), forked=True):
        try:
            os.close(fd)
        except OSError:
            pass
        _kill_group(pid)
        try:
            os.waitpid(pid, 0)
        except (ChildProcessError, OSError):
            pass
        print("[bob] terminal %s: retry abandoned -- closed or input lock timed out while forking" % pt.id)
        return
    started.append(True)
    # This is the ONLY moment the parent/child fork link is knowable: Claude Code writes the
    # fork to a brand-new session id and never reports it back (see store.py's "fork lineage"
    # section), so `sid` (the parent) and `pt.cwd` (the terminal's cwd -- verbatim, matching what
    # the parent's own transcript's first `cwd` line recorded, since `term_gate.session_cwd` reads
    # it straight off that transcript with no path normalization) have to be captured right here,
    # right now, or the association is gone for good. `fork_snapshot` itself was captured EARLIER
    # still -- before _fork_child's execvp above, see that call site's own comment -- and is simply
    # handed along here; record_fork never re-derives it. A failure to record must never turn a
    # successful fork retry -- the user-visible recovery -- into a crash, so it's swallowed.
    try:
        store.record_fork(sid, _run_dir(pt, sid), time.time(), fork_snapshot)
    except Exception as exc:
        print("[bob] terminal %s: record_fork failed for session %s: %r" % (pt.id, sid, exc))
    _feed_note(pt, "[bob] note: the resume was refused as a running background agent; "
                   "retried automatically with --fork-session -- this is now a COPY under a "
                   "new session id, not the live agent")
    threading.Thread(target=_reader, args=(pt,), daemon=True).start()
    # The replacement child is live and being read -- the readiness question `pt.starting` was
    # tracking (refused vs. not) is now answered, so a `_screen_stream_body()` viewer can go back
    # to seeing real rows. This is the LOAD-BEARING clear for the "refused" path -- the fail-open
    # one in `_resume_backstop`'s `finally` fires moments later too, but only as a safety net.
    with pt.lock:
        pt.starting = False


def _retry_with_attach(pt, sid, target, cols, rows):
    """The PREFERRED one-shot retry for a bg-agent refusal: re-exec `claude attach <target>`
    and swap THAT child into this same `Pty` -- same tty id the client already holds, fresh
    `Screen`, a new `_reader` thread. Deliberately modelled line-for-line on `_retry_with_fork`
    above and reusing its swap machinery (the `_LOCK` mutual exclusion against `close_pty`, the
    abandoned-swap cleanup, the replacement reader thread) -- see that function's long comments
    for WHY each of those pieces is shaped the way it is. A second, subtly-different swap
    mechanism next to it would be the next bug. The ONE piece deliberately NOT copied is that
    function's `pt.starting = False`: the fork retry is terminal and this one is not, so clearing
    it here would advertise "settled" mid-recovery -- see the comment at the end of this function,
    and do not "restore the symmetry" without reading it.

    **WHY THIS RUNS BEFORE THE FORK.** Both retries answer the same refusal, but they hand the
    user two very different things. `--fork-session` branches a COPY off the transcript under a
    brand-new session id: the live agent keeps running in the background, untouched, and the
    pane the user is looking at is a duplicate that will diverge from it -- which is why the
    fork retry, though it always "worked", never actually resumed anything from the user's point
    of view. `claude attach <short-id>` re-enters the REAL, still-running session: same id, same
    agent, the thing the user asked for when they clicked resume. So attach is the answer and
    the fork is the consolation prize -- tried only if attach cannot be attempted or its own
    child dies (see `_resume_backstop`'s fallback branch), because a copy still beats a dead
    terminal.

    THREE things this deliberately does NOT do, all for one reason -- **an attach re-enters an
    EXISTING session, it does not create one**:
      * no `store.capture_fork_snapshot` / no `store.record_fork` -- there is no parent/child
        lineage to record. The id the user is now talking to IS `sid`; inventing a fork edge
        for it would poison store.py's fork lineage with a child that never existed.
      * no `pt.forked = True` -- the `⑂ fork` chip means "this pane is a copy". On an attach it
        would be a lie in the one direction that matters to the user.
      * no `--fork-session` anywhere in `argv`.

    Returns True when a replacement child was installed -- and also on the `abandoned` path,
    where one was spawned and then deliberately reaped because the user closed the pty
    underneath us (there is nothing to fall back TO once the pane is gone). Returns False only
    when no attach could be ATTEMPTED at all: an empty `target`, or a fork that raised. False is
    the caller's signal to fall back to `_retry_with_fork`.
    """
    argv = term_gate.attach_argv(target)
    if not argv:
        # term_gate.attach_target() yielded "" -- no `claude attach <id>` hint in the refusal
        # (the LEGACY wording carries none) and no `sid` to shorten. Nothing to attach TO.
        print("[bob] terminal %s: no attach target for session %s -- "
              "falling back to --fork-session" % (pt.id, sid))
        return False
    print("[bob] terminal %s: resume refusal backstop fired for session %s -- "
          "retrying with `claude attach %s`" % (pt.id, sid, target))
    if pt.folder:
        # Typed into the shared shell, not forked -- see `_folder_retype` and `_retry_with_fork`'s
        # folder branch. The three "does NOT do" items above hold here verbatim, and so does the
        # closing comment's rule: no `pt.starting = False` -- the caller keeps watching. A
        # `closing` seen inside `_folder_retype` returns False here, but the caller's own
        # `not pt.closing` guard on its fork fallback makes that the same "nothing resurrected"
        # outcome as the dedicated path's abandoned-True.
        if not _folder_retype(pt, sid, argv):
            return False
        _feed_note(pt, "[bob] note: this session was already running in the background -- "
                       "attached to the live session with `claude attach %s`" % target)
        return True
    try:
        pid, fd = _fork_child(pt.cwd, argv, cols, rows)
    except Exception as exc:
        # Only the PARENT-side failures land here (pty.fork() out of ptys/fds, the winsize
        # ioctl). A failed execvp does NOT: _fork_child's child exits 127 instead, which the
        # caller's continued watch sees as "the attach child died non-zero" and falls back on
        # exactly like a stale bg session would.
        print("[bob] terminal %s: attach retry could not spawn for session %s: %r"
              % (pt.id, sid, exc))
        return False
    screen = Screen(cols=cols, rows=rows)     # allocate before the lock; it touches nothing shared
    # The SAME mutual exclusion as _retry_with_fork's swap, for the same reason and in the same
    # lock order (`pt.lock` nests inside `_LOCK`; nothing in this module takes them the other way
    # round) -- read that function's comment, this is the identical check-then-act race against
    # `close_pty`, not a second design of it.
    if not _install_child(pt, pid, fd, screen, shlex.join(argv),
                          attach_short=target, ident=None, exact_void_pgid=0):
        try:
            os.close(fd)
        except OSError:
            pass
        _kill_group(pid)
        try:
            os.waitpid(pid, 0)
        except (ChildProcessError, OSError):
            pass
        print("[bob] terminal %s: attach retry abandoned -- closed or input lock timed out while attaching" % pt.id)
        # True, NOT False. The pty is gone because the user clicked ✕. Reporting failure here
        # would send the caller into `_retry_with_fork`, which would resurrect the very pane
        # they just told us to destroy -- the exact bug the `closing` guards exist to prevent.
        return True
    _feed_note(pt, "[bob] note: this session was already running in the background -- "
                   "attached to the live session with `claude attach %s`" % target)
    threading.Thread(target=_reader, args=(pt,), daemon=True).start()
    # **NO `pt.starting = False` HERE, and that asymmetry with `_retry_with_fork` is deliberate.**
    # `_retry_with_fork` is TERMINAL -- every path that reaches it returns immediately after, so
    # nothing can retry past it and "a replacement child is installed" really is the final answer
    # to the readiness question. This function is NOT: `_resume_backstop` keeps watching the child
    # installed above and still falls back to `_retry_with_fork` if it dies non-zero. Clearing
    # here advertises "settled" while recovery is still in flight, and `_screen_stream_body`'s
    # terminating condition -- `done and not starting` (see its comment, which explains that the
    # flag exists precisely to hold the SSE stream open across a child's death) -- then fires in
    # the gap between the attach child's exit and the fork retry reviving the pty, closing the
    # EventSource mid-recovery. That is the reconnect churn `starting` was introduced to
    # eliminate; a viewer copying that condition verbatim at its real 0.05s cadence closed early
    # in 12 of 12 attach->fail->fork trials before this clear was removed.
    #
    # Nothing is left stuck, and there is no second clearing site to keep in sync: from here the
    # flag is owned SOLELY by `_resume_backstop` -- this function's only caller -- whose `finally`
    # clears it unconditionally on every exit path, including the abandoned one below and
    # including plain window expiry. Its settle-clear stands itself down for the rest of the watch
    # (`not attach_tried`, see there), so "recovery concluded" and "`starting` cleared" become the
    # same instant instead of two instants with a fork retry in between.
    #
    # THE PRICE, stated plainly so nobody re-derives it as a bug: a SUCCESSFUL attach shows the
    # client's "starting…" placeholder for ATTACH_SETTLE past the swap instead of painting rows
    # immediately. That is not an oversight to optimise away in isolation -- it is the same
    # interval during which `_resume_backstop` can still yank this child out and fork, and a pane
    # cannot honestly claim to be settled while that is true. The earlier code made the opposite
    # trade (clear now, accept the churn) and the churn is the symptom users actually reported.
    # ATTACH_SETTLE exists to keep that honest interval as short as the measurements allow rather
    # than letting it run to BACKSTOP_WINDOW; read its docstring before shortening it further.
    return True


def _resume_backstop(pt, sid, already_forked, cols, rows, no_recovery=False):
    """Watches a just-spawned `mode="resume"` child's raw output for up to BACKSTOP_WINDOW
    seconds, via the SAME tee `raw_stream()` uses (`pt.raw_queues`) -- not a second read of the
    fd. Two independent things it reacts to:

    1. **The bg-agent refusal** (term_gate.looks_like_bg_refusal), only when `already_forked` is
       False -- a session the fast path already forked can't ALSO hit this refusal (that's
       exactly what --fork-session avoids), so there is nothing to retry. On a match (and the
       child having actually exited non-zero -- the refusal exits immediately, per the matrix),
       it retries ONCE with `_retry_with_attach` (`claude attach <short-id>`, which gives the
       user back the REAL live session -- see that function for why it goes first) and keeps
       watching the replacement child in this same loop. If the attach could not be attempted,
       or its own child then dies non-zero (a bg session that ended in the meantime, a stale
       short id, a failed execvp), it falls back ONCE to `_retry_with_fork` and returns. Each
       retry is one-shot: `attach_tried` gates the first and returning gates the second, so this
       function still never loops.
    2. **The missing-transcript message** (term_gate.looks_like_missing_transcript) -- not a
       retry trigger (the CLI already recovered on its own), just records `pt.notice` and feeds
       a note so the terminal doesn't silently pretend the resumed transcript is the one shown.

    Also owns clearing `Pty.starting` for the "turned out fine" case: once the child's first
    output arrives and, BACKSTOP_SETTLE later, still doesn't look like the refusal AND the child
    is still alive, this concludes "ordinary resume" and clears it early (see BACKSTOP_SETTLE's
    own docstring for why that ordering is safe against a real refusal). And unconditionally in
    `finally`, REGARDLESS of which way this function exits -- window expiry, an unrelated child
    exit, anything -- so a pty can never be left stuck in `starting` because this watcher gave up
    without either of the two conditions above ever resolving. Fail-open, not fail-stuck.

    That settle-clear covers the ATTACH child too, and has to: `_retry_with_attach` deliberately
    does not clear `starting` itself, because the pane must keep advertising "still settling"
    across the WHOLE attach->(maybe fork) recovery -- fork is still fork-able right up until this
    function returns, and a viewer told "settled" in between closes its stream mid-recovery (see
    that function's closing comment). So once the attach branch below fires, the settle-clear
    stands itself down (`not attach_tried`) and this `finally` becomes the SOLE owner of the flag
    -- which also covers `_retry_with_attach`'s ABANDONED return, where a child is spawned, reaped
    and nothing else changes. The cost of that is a successful attach sitting in the client's
    "starting…" placeholder until this watch ends; see `_retry_with_attach` for why that is the
    right side of the trade, and ATTACH_SETTLE for the settle-RETURN that ends the watch as soon
    as the attach child has proved itself, so "as long as the watch runs" is ~4s and not the full
    BACKSTOP_WINDOW. Every exit from that watch -- settled, forked, expired, abandoned -- leaves
    through this one `finally`; there is no second clearing site to keep in sync.
    """
    q = queue.Queue(maxsize=256)
    with pt.lock:
        pt.raw_queues.append(q)
    buf = bytearray()
    notice_fired = False
    first_output_at = None   # time.time() of the first non-empty `text` seen -- see BACKSTOP_SETTLE
    deadline = time.time() + BACKSTOP_WINDOW
    grace_until = None      # set once pt.done is first observed -- see BACKSTOP_DONE_GRACE
    attach_settle_at = None  # set once, at the attach swap -- see ATTACH_SETTLE
    attach_tried = False    # one-shot latch: at most ONE `claude attach` retry per run, and once
                            # it is set the refusal branch below can never re-enter (`buf` still
                            # holds the refusal text, so looks_like_bg_refusal() keeps matching --
                            # this flag, not the matcher, is what makes the retry one-shot). The
                            # fork retry is one-shot by construction: every path that reaches it
                            # returns immediately after.
    child_seen = False      # FOLDER ptys only: this watch has seen the shell hand its foreground
                            # to a job. A folder pty is never `done` when the typed `claude`
                            # exits -- the shell is -- so "the child exited" is instead "a job was
                            # seen, and the prompt is back" (`gone`, below). Reset alongside the
                            # other watch state whenever a retry types a NEW job, and kept here
                            # rather than read off `pt.fg_seen_child`, which `_refresh_fg()`
                            # clears the moment IT notices the prompt -- possibly before this
                            # loop's next tick.
    try:
        while True:
            now = time.time()
            if now >= deadline or (grace_until is not None and now >= grace_until):
                return
            try:
                item = q.get(timeout=BACKSTOP_POLL)
                if not isinstance(item, tuple):  # the tee also carries ("size", cols, rows): see _tee_raw
                    buf += item
                del buf[:-BACKSTOP_SCAN_BYTES]   # keep a bounded tail; see BACKSTOP_SCAN_BYTES
            except queue.Empty:
                pass
            if pt.folder:
                at_prompt = _fg_pgid(pt) == pt.pid
                if not at_prompt and not child_seen:
                    # The job has just started. Everything scanned so far was the SHELL -- the
                    # echo of the typed line, a prompt redraw -- and none of it is the child's
                    # output the settle below must anchor on, so the scan starts over here.
                    child_seen = True
                    del buf[:]
                    first_output_at = None
                gone = pt.done or (child_seen and at_prompt)
            else:
                gone = pt.done
            # `died` is the "exited AND it was a failure" half of every retry trigger below. A
            # dedicated pty has an rc to ask and two "did WE kill it" guards (see the refusal
            # branch's comment); a folder pty's job has no rc this side of the shell, so the
            # refusal marker plus the prompt coming back IS the verdict, and only `closing`
            # (the user's ✕, the one guard that is intent rather than a proxy) still applies.
            died = gone and not pt.closing and (
                pt.folder or (pt.rc not in (0, None) and pt.rc != -signal.SIGKILL))
            text = bytes(buf)
            # Anchor the settle on the first PRINTABLE output, not the first bytes. A real
            # `claude --resume` writes a terminal-init escape burst
            # (\x1b7\x1b[r\x1b8\x1b[?25h\x1b[?25l\x1b[?2004h...) at t~=0, roughly TWO SECONDS
            # before it prints anything a human could read -- measured: the refusal text lands at
            # 2.05s. Anchoring on raw bytes therefore fired the settle at ~0.5s, cleared `starting`
            # while the child was still alive and no refusal had been printed yet, and let the
            # refusal paint into the pane after all -- defeating the whole point of the flag while
            # every unit test still passed, because none of them modelled that gap.
            # `_normalize_output` strips escapes to whitespace and collapses, so an init burst
            # normalises to "" and only real text starts the clock.
            # ponytail: relies on the CLI printing NOTHING readable before the refusal, which is
            # what the capture shows. If a future CLI adds an early banner this clears too soon and
            # the refusal flashes again -- the old behaviour, not a hang, since every clearing path
            # here is fail-open.
            if first_output_at is None and term_gate._normalize_output(text):
                first_output_at = now
            # `not attach_tried` STANDS THIS CLAUSE DOWN once an attach is in flight, and it is
            # load-bearing rather than belt-and-braces. This clause answers "is the ORIGINAL
            # resume ordinary?"; after a refusal that question is settled (it wasn't) and the only
            # open question is the attach child's fate, which this clause is not equipped to
            # judge -- an attach failure prints no marker at all (see the fallback branch below),
            # so `not looks_like_bg_refusal(text)` says nothing about it. Left un-gated it would
            # also fire ACCIDENTALLY: `buf` keeps only the last BACKSTOP_SCAN_BYTES, so a chatty
            # attach child (a long transcript replaying into the pane -- the good case!) pushes
            # the refusal text out of the scanned tail, the refusal clause goes true, and
            # `starting` clears while a fork fallback is still possible. That is exactly the
            # premature clear removed from `_retry_with_attach` -- read its closing comment --
            # arriving by a second route. From here the `finally` owns the flag.
            if (pt.starting and not attach_tried and first_output_at is not None
                    and now - first_output_at >= BACKSTOP_SETTLE
                    and not gone and not term_gate.looks_like_bg_refusal(text)):
                with pt.lock:
                    pt.starting = False
            if not notice_fired and term_gate.looks_like_missing_transcript(text):
                notice_fired = True
                pt.notice = ("no prior transcript was found for this session -- a brand-new "
                              "conversation was started instead")
                _feed_note(pt, "[bob] note: " + pt.notice)
                print("[bob] terminal %s: missing-transcript notice fired for session %s"
                      % (pt.id, sid))
            if (not already_forked and not attach_tried and died
                    and term_gate.looks_like_bg_refusal(text)):
                if no_recovery:
                    pt.notice = "MCP reload could not resume the session; run the displayed resume command manually."
                    _feed_note(pt, "[bob] " + pt.notice)
                    return
                # `died` folds in two guards, because they catch different actors, and the intent
                # one is the load-bearing half:
                #   `pt.closing` -- the user clicked ✕ to free a capacity slot. This is INTENT,
                #     and it holds whether or not the kill did anything: `Pty.kill()` no-ops on an
                #     already-`done` pty, so a close arriving just after the child's own non-zero
                #     exit leaves `rc = 1`, indistinguishable from a refusal by rc alone.
                #   `rc == -SIGKILL` -- WE killed it and nobody set `closing`: `_reader`'s idle
                #     reap. (Unreachable in practice -- the idle TTL defaults to 30 min and this window is
                #     2.5s -- but the reaper is a real second killer, so it gets a real guard.)
                # Without these the backstop reads a deliberate kill as the CLI refusing and
                # RESURRECTS the pty it was just told to destroy: _retry_with_fork resets `done`
                # back to False and forks a --fork-session child nobody asked for, so close
                # returns 200 while the slot never frees.
                #
                # ATTACH FIRST, FORK ONLY IF ATTACH ISN'T POSSIBLE. The refusal itself tells us
                # the command that works -- "Run `claude attach e30d3b6a` to open it" -- and that
                # command hands the user back the LIVE session they clicked resume on.
                # `--fork-session` only ever hands them a COPY that diverges from the agent still
                # running in the background, which is why this recovery "worked" for a year while
                # the user's actual complaint ("it never really resumed") stayed true. So the fork
                # is demoted to the fallback: it is still strictly better than a dead pane, and
                # nothing else here changes. See `_retry_with_attach`'s docstring.
                target = term_gate.attach_target(text, sid)
                if target and _retry_with_attach(pt, sid, target, cols, rows):
                    attach_tried = True
                    # Keep watching the REPLACEMENT child in THIS loop rather than starting a
                    # second watcher thread -- the attach can itself fail (the bg session ended
                    # between the refusal printing and us attaching, or the short id is stale),
                    # and a terminal left dead is exactly what this backstop exists to prevent.
                    # Three resets are what make that continued watch real rather than nominal:
                    #   `grace_until` -- already armed by the REFUSED child's own exit on an
                    #     earlier tick, it would end this loop within BACKSTOP_DONE_GRACE and the
                    #     attach child's fate would never be observed. It belonged to a process
                    #     that no longer exists.
                    #   `deadline` -- the original is measured from the ORIGINAL spawn and a
                    #     refusal burns ~2.6s of it (see BACKSTOP_WINDOW), leaving too little for
                    #     an attach's own ~2s cold start to fail inside. A just-spawned child gets
                    #     a full BACKSTOP_WINDOW; that is what the constant means, and this is the
                    #     same kind of watch over the same kind of child.
                    #   `attach_settle_at` -- ARMS the settle-return below, the one thing that
                    #     ends this continued watch on success rather than on expiry. See
                    #     ATTACH_SETTLE, and note it is anchored HERE, on the swap, not on any
                    #     output.
                    # `pt.starting` is deliberately NOT among them: it stays SET for the whole of
                    # this continued watch, because a fork fallback is still possible for the
                    # whole of this continued watch. Neither `_retry_with_attach` nor the
                    # settle-clear above will touch it now (see both) -- the `finally` clears it
                    # when this watch genuinely ends, and that is the point.
                    grace_until = None
                    deadline = time.time() + BACKSTOP_WINDOW
                    attach_settle_at = time.time() + ATTACH_SETTLE
                    child_seen = False     # folder: the attach job has not started yet
                    continue
                _retry_with_fork(pt, sid, cols, rows)
                return
            if attach_tried and died:
                # The attach child ITSELF died non-zero: a stale short id, a bg session that
                # ended in the seconds since the refusal printed, or _fork_child's own exit 127
                # from a failed execvp. No marker match is required -- an attach that exits
                # non-zero has already said everything there is to say -- but the same two
                # "did WE kill it" guards as the branch above still apply verbatim, and for the
                # identical reasons: without them a ✕ landing during the attach watch would be
                # read as an attach failure and fork a child nobody asked for.
                # Reachable at most once: `attach_tried` can only be set by the branch above
                # (itself one-shot), and this branch returns.
                print("[bob] terminal %s: `claude attach` retry exited rc=%r for session "
                      "%s -- falling back to --fork-session" % (pt.id, pt.rc, sid))
                _retry_with_fork(pt, sid, cols, rows)
                return
            if (attach_settle_at is not None and now >= attach_settle_at and not gone
                    and (not pt.folder or child_seen)):
                # THE ATTACH WORKED. The replacement child has been alive for ATTACH_SETTLE --
                # (on a folder pty: has been SEEN to start -- a typed line the shell never ran
                # would otherwise look exactly like a child that is quietly alive) --
                # comfortably past the point a failing one would have died and been caught by the
                # branch directly above, which is checked FIRST on every tick precisely so a dead
                # child is never mistaken for a settled one.
                #
                # This RETURNS rather than clearing `pt.starting` in place, and that distinction
                # is the entire reason this is safe. Clearing here and watching on would recreate
                # the very hole removed from `_retry_with_attach`, just narrower: a window in
                # which the pane says "settled" while a fork fallback is still armed. Returning
                # instead retires the fallback and clears the flag in the SAME breath -- the
                # `finally` below does the clearing -- so "recovery concluded" and "`starting`
                # cleared" remain one instant with nothing in between, exactly as they are on the
                # expiry path. The invariant is preserved; only the wait gets shorter.
                #
                # What it costs: an attach that dies LATER than ATTACH_SETTLE no longer gets the
                # fork fallback. That is a deliberate, bounded trade -- see ATTACH_SETTLE for the
                # measured margin behind the number -- and it degrades to ordinary end-of-life
                # (the child died, the stream closes, which is correct once recovery is over),
                # not to the stuck pane this backstop exists to prevent.
                print("[bob] terminal %s: `claude attach` retry settled for session %s"
                      % (pt.id, sid))
                return
            if gone and grace_until is None:
                grace_until = time.time() + BACKSTOP_DONE_GRACE
    finally:
        # Fail-open, unconditional: however this function is exiting (window expiry, an
        # already_forked resume with nothing to detect, an unrelated done -- anything), a pty
        # must never be left stuck in `starting` just because neither the settle-clear above nor
        # `_retry_with_attach`/`_retry_with_fork` happened to run. See this function's own
        # docstring.
        with pt.lock:
            pt.starting = False
            if q in pt.raw_queues:
                pt.raw_queues.remove(q)


# --------------------------------------------------------------------------- routes

def _with_prompt(argv, p):
    """Append the optional `mode=new`/`mode=resume` body `prompt` as claude's positional [prompt] argument (an
    interactive session that starts on it). Ignored when not a string, blank, over 4000 chars, or
    starting with `-` (it would parse as a flag), or holding a control character (typed into a shell:
    ^U/^C/an early bracketed-paste end); `shlex.join` in `_inject_argv` quotes the rest."""
    if (isinstance(p, str) and p.strip() and len(p) <= 4000 and not p.lstrip().startswith("-")
            and not any(ord(c) < 32 or c == "\x7f" for c in p)):
        return argv + [p]
    return argv


def open_pty(handler, parsed, body, *, reservation=None):
    """POST /api/term/pty -- see `_open_pty`. This wrapper only releases the per-session resume
    reservation `_open_pty` may take, on every exit (400/404/409/429/500 and exceptions included).
    `reservation`: an in-process caller's own claim on a wrapper (the proxy cycle), never from a request."""
    own, gates = [], []
    try:
        return _open_pty(handler, parsed, body, own, gates, reservation)
    finally:
        for g in gates:          # the wrapper's proxy-start gate: once its port answers if the wrapper was started
            g.handoff() if getattr(g, "launched", False) else g.release()      # (never blocks); a refused launch frees it now
        for k, ev in own:
            with _LOCK:
                if _RESUME_SPAWNING.get(k) is ev:
                    del _RESUME_SPAWNING[k]
            ev.set()


def _open_pty(handler, parsed, body, own, gates, reservation=None):
    """POST /api/term/pty {session, cols, rows, mode} -> {tty, renderer, forked, notice, starting}.
    Also accepts a SESSION-LESS form: {cwd, cols, rows, mode} -- see "Two ways in" below.

    `mode` follows term_launch's own naming (`"cwd"` = a plain login shell in the session's
    working directory; `"resume"` = `claude --resume <sid>` (see `term_gate.resume_argv` for
    when this gains `--fork-session`); `"new"` = a fresh Claude session with `argv =
    [gateway.launcher(config.GATEWAY)]` (overridable by an optional body `gateway`) borrowing the session's cwd) so the three buttons this route serves stay
    consistent with Tier 1's. `"resume"` is refused for a non-Claude session id, exactly like
    term_launch.open_terminal -- see `_is_claude`. `"new"` is accepted for any session id (Claude
    or Auggie/etc.) because it merely borrows the working directory to start a fresh conversation.

    ## Two ways in: `session` or `cwd`

    The sidebar's "+ New terminal"/"+ New Claude session" buttons live ABOVE the session list --
    no session is necessarily selected there, so the caller supplies a directory directly instead:

        {cwd: "<path>", cols, rows, mode}      # mode is "cwd" or "new" -- see below

    versus the original, still-unchanged session-scoped form:

        {session: "<id>", cols, rows, mode}    # mode is "cwd", "resume" or "new"

    Which form is used is decided purely by whether `session` is present in the body -- a
    truthy `session` always takes the ORIGINAL path (cwd is resolved from the session via
    `term_gate.session_cwd`, exactly as before this capability existed); an absent/empty
    `session` takes the NEW path (`cwd` is taken from the body directly). `mode="resume"`
    always requires a session -- there is no such thing as "resume" without knowing WHICH
    conversation to resume, so a session-less `mode="resume"` request is rejected with a plain
    400 rather than silently falling back to something else.

    ## Validating a caller-supplied `cwd` -- what this check is, and what it is NOT

    Accepting a caller-supplied `cwd` here grants NO new capability: `mode="cwd"`/`"new"` already
    hand the caller an unrestricted interactive shell (see the module docstring's "unrestricted
    shell" section), and the very first thing a user can type into it is `cd /anywhere` -- so a
    path supplied at open-time is not a privilege boundary, and this function does not treat it
    as one. There is deliberately NO allowlist of "permitted" directories here; building one would
    be security theatre over a shell that can walk out of it in one keystroke, and would only
    slow down (never stop) the one caller this gate actually restricts, which is the
    unauthenticated/wrong-origin one `term_gate.guard()` already rejects above.

    What the check below IS for: catching a typo or a stale path before it wastes a shell slot
    and lands the user somewhere they didn't intend. `os.path.expanduser` resolves a leading `~`
    (the browser has no shell to do that expansion for us), and `os.path.isdir` requires the
    result to exist AND be a directory, not e.g. a regular file -- both are ordinary input
    hygiene, not a security boundary, and are rejected with a 400 rather than a 403/404 for
    exactly that reason: this is "that input was malformed", not "you may not access this".

    `forked` (bool) and `notice` (str or null) are the client contract: `forked` is `--fork-
    session` was applied (this tty is a COPY, not the live session), `notice` is a human-
    readable warning (e.g. the missing-transcript case) to surface.

    `starting` (bool) is a THIRD, independent field, True only for a fresh `mode="resume"` pty
    (always False otherwise) -- it is NOT about `--fork-session`, it is about whether the refusal
    question is still open. While True, `_screen_stream_body()` withholds row content from every
    `screen_stream()` viewer of this tty (see that function's own docstring) so a refusal that is
    about to be auto-retried never paints into the pane at all; it clears itself, asynchronously,
    once `_resume_backstop` resolves one way or the other -- see that function's docstring for the
    two ways it can, and `Pty.starting`/`Pty.finish()` for the unconditional fail-open.

    **Both fields are answered from what is knowable AT RESPONSE TIME, which is BEFORE the
    spawned child has produced a single byte of output** (spawn() returns as soon as pty.fork()
    has happened; nothing about the child's own behaviour -- refused, silently started fresh, or
    genuinely resumed -- is observable yet). So in this response: `forked` reflects ONLY the
    fast-path decision (term_gate.resume_argv, computed before spawning -- today that decision
    never forks proactively, see that function's docstring, so `forked` is always False here)
    and `notice` is null EXCEPT when a takeover just displaced another session (the response then
    names it: see "Folder terminal" below). A `mode="resume"` spawn also starts `_resume_backstop` as a
    background daemon thread (see the section above) that can, seconds later, retry with
    --fork-session on a refusal or set a notice on a missing transcript -- but by definition
    AFTER this response was already sent. That late outcome is communicated the only way it can
    be at that point: a synthesized note line fed straight into the terminal's own Screen
    (_feed_note), plus a server-side log line, NOT a follow-up JSON payload -- there is no route
    that re-delivers `forked`/`notice` after the fact today.

    ## Folder terminal: one shell per directory, every mode runs inside it

    Every open FINDS OR SPAWNS the one folder shell for `cwd` (`_folder_pty`, a login shell
    with `Pty.folder` set, `mode == "cwd"` for life) and answers with its tty; the response
    gains `reused` (it already existed) and `folder` (this tty IS the shared shell). Then, by
    mode:
      * `"cwd"` -- that is the whole answer. A second "terminal" click on the same folder
        attaches to the same shell instead of spawning a sibling.
      * `"resume"`/`"new"` with the shell IDLE (foreground group == the shell's, no `fg` claim
        pending) -- the exact argv a dedicated pty would have exec'd is TYPED at its prompt
        (`_inject_argv`, after the same quiescence wait `inject()` uses -- this is the one open
        that blocks the request for ~2s, the shell has to be listening before it is typed at)
        and `fg` records what is running. When that Claude exits the shell is back at its
        prompt, idle, in its original state -- nothing to reap, nothing to respawn.
      * `"resume"` while the shell is already running THAT session -- a peek: the same tty,
        nothing typed.
      * `"resume"` of a BACKGROUND session (one a live Claude-daemon REPL hosts) while the shell shows
        ANOTHER background session's `claude attach` client, nobody is watching it, and the shell is
        still in this folder -- the pane is TAKEN OVER (`_swap_candidate`/`_swap_in`): SIGTERM to the
        client's group (the session lives in the daemon; the client holds nothing), the terminal modes
        it left on are reset, the new resume is typed at the prompt it leaves, and the response
        `notice` names the displaced session. A PARKED pane (`parkedJobId` in its sessions file, no
        unseen work children) is taken the same way, with a longer wait for its graceful exit and
        no mode reset. Every refusal of the guards falls through to the dedicated pty below.
      * `"resume"` of a session that was PARKED into a daemon job (its transcript ends in a
        `continued-in` marker naming a live job) runs THAT job: `sid` is resolved once, at the top,
        and the response's `session` names what actually runs in the tty so the client binds to it.
      * otherwise the shell is busy (some other session, a job the user typed, or the typed
        line could not be delivered) -- this falls through to the pre-folder behaviour: a
        DEDICATED pty for this one session, flagged `overflow` so it vanishes from the list the
        moment it is finished with (`_reap`, `close_pty`), and `notice` says why. The user chose
        this over queueing or refusing ("silently open a dedicated one, then remove it").
    `reused` is honest, not nominal: False when this very request spawned the folder shell.
    """
    if not term_gate.guard(handler):
        return
    if not isinstance(body, dict):      # do_POST accepts ANY JSON value, "a string" included
        return handler._json({"error": "bad body: expected a JSON object"}, 400)
    sid = body.get("session") or ""
    mode = body.get("mode", "cwd")
    if mode not in ("cwd", "resume", "new"):
        return handler._json({"error": "bad mode"}, 400)
    req_sid, bg = sid, ""
    rt = {"action": "resume", "sid": sid, "short": "", "why": "direct"}
    exact = ""
    token = body.get("_mcp_reload_token")
    with _LOCK:
        no_recovery = bool(token is not None and _MCP_RELOAD_RESERVED.get(sid) is token)
    if sid:
        # Original, session-scoped form -- unchanged from before the cwd form existed.
        if mode == "resume" and not _is_claude(sid):
            return handler._json({"error": "resume is Claude-only"}, 400)
        if mode == "resume":
            rt = rt if no_recovery else _resume_target(sid)
            sid = rt["sid"]
            bg = sid if rt["action"] == "attach" else ""
        # resume=True: a removed worktree/folder shouldn't block resuming -- claude looks the
        # session up by id, so any existing ancestor directory works (term_gate.session_cwd).
        # Passed only on resume: cwd/new keep the old plain call (some tests stub session_cwd
        # with a one-arg lambda; unconditionally passing resume=False would break those too).
        cwd = (term_gate.session_cwd(sid, resume=True) or term_gate.session_cwd(req_sid, resume=True)
               if mode == "resume" else term_gate.session_cwd(sid))
        # Placement BEFORE the 404, in all three modes (row 6): a worktree session's shell is the
        # repo root and the session runs in the worktree top; a removed worktree answers 409.
        tok = body.get("recreate") if isinstance(body.get("recreate"), str) else None
        if tok and term_gate.recreate_forbidden(handler):     # E1: never from a read-only / tunnel request
            return handler._json({"error": "recreating a worktree is not allowed from a read-only or tunnel request"}, 403)
        pl = term_gate.place(sid, cwd, mode, token=tok) if tok else term_gate.place(sid, cwd, mode)
        if pl.get("error"):
            body409 = {"error": pl["error"]}
            if pl.get("recreate"):
                body409["recreate"] = pl["recreate"]
            return handler._json(body409, 409)
        if not pl.get("shell"):
            return handler._json({"error": "session not found or its cwd no longer exists"}, 404)
        cwd, run_dir = pl["shell"], pl.get("run")
    else:
        # Session-less form: the caller supplies a directory directly (the sidebar picker).
        if mode == "resume":
            return handler._json({"error": "mode=resume requires a session"}, 400)
        raw_cwd = body.get("cwd")
        if not isinstance(raw_cwd, str) or not raw_cwd.strip():
            return handler._json({"error": "cwd required when no session is given"}, 400)
        cwd = os.path.expanduser(raw_cwd.strip())
        if not os.path.isdir(cwd):
            return handler._json({"error": "cwd does not exist or is not a directory"}, 400)
        run_dir = cwd
    cols = _clamp_int(body.get("cols"), MIN_COLS, MAX_COLS, DEFAULT_COLS)
    rows = _clamp_int(body.get("rows"), MIN_ROWS, MAX_ROWS, DEFAULT_ROWS)
    forked = False
    login = ""          # set only for a Config login open (mode=new, Anthropic, prompt in LOGIN_ARGV)
    mix = None          # the model-picker launch this pane runs (resume of a recorded session; S4: a new launch)
    resume_base = None
    said = {}           # {"notices": [...]} when this launch runs a role on a one-run fallback
    if mode == "resume":
        try:   # [launcher, "--resume", sid] -- no proactive fork
            if "resume_wrapper" in body and not isinstance(body["resume_wrapper"], str):
                raise models.ModelError("resume_wrapper must be a string")
            if "resume_gateway_path" in body and not isinstance(body["resume_gateway_path"], str):
                raise models.ModelError("resume_gateway_path must be a string")
            opts = term_gate.resume_options(rt, req_sid, body)
            argv = (term_gate.attach_argv(rt["short"]) if rt["action"] == "attach" else
                    term_gate.resume_argv(sid, **opts) if opts else term_gate.resume_argv(sid))
            if getattr(argv, "notices", None):
                said = {"notices": list(argv.notices)}
        except gateway.GatewayError as e:     # nothing is spawned or claimed
            err = {"error": str(e), "openrouter_configured": False}
            if getattr(e, "recreate", ""):
                err["recreate"] = e.recreate       # a missing picker wrapper: the SPA offers to rebuild it
            return handler._json(err, getattr(e, "status", 400))
        exact = sid
        if rt["action"] != "attach":
            # The resolved executable is directly before --resume, including env-prefixed launches.
            resume_at = next((i for i, arg in enumerate(argv) if arg == "--resume"), 0)
            path = argv[resume_at - 1] if resume_at else ""
            resume_base = list(argv)
            argv = _with_prompt(argv, body.get("prompt"))
            forked = "--fork-session" in argv
            mix = models.pane_mix(sid)
            if mix and mix["wrapper"] != path:
                mix = None
    elif mode == "new":
        gw = body.get("gateway")   # optional per-open override of config.GATEWAY; other values ignored
        gw_eff = gateway.new_session_gateway(gw if gw in (gateway.ANTHROPIC, gateway.OPENROUTER) else config.GATEWAY)
        lp = body.get("prompt")
        if isinstance(lp, str) and lp.strip() == AUGGIE_LOGIN_PROMPT:
            # Config's Auggie login: `auggie auth login --headless` from a fixed constant, on any gateway
            # (it never touches the Claude launcher). The prompt only SELECTS this row; it is never typed.
            from .agent_cli import _agent_spec
            spec = _agent_spec("auggie")
            if not spec or not spec.get("path"):
                return handler._json({"error": "auggie not found on the server's PATH"}, 400)
            argv, login = [spec["path"], *AUGGIE_LOGIN_ARGS], "auggie"
            row = None
        else:
            login_row = isinstance(lp, str) and lp.strip() in LOGIN_ARGV     # a login row never takes a wrapper
            try:
                ml = None if login_row else models.launch_argv(body)         # {wrapper, roles}: the model picker
                orgw = gw_eff == gateway.OPENROUTER
                exact = ml[1] if ml else str(uuid.uuid4())
                argv = ml[0] if ml else gateway.add_session_flags(
                    gateway.launcher_argv(gw_eff) + ["--session-id", exact], orgw,
                    orgw and models.passes_own_settings(gateway.or_launcher()[0]))
            except gateway.GatewayError as e:
                return handler._json({"error": str(e), "openrouter_configured": False}, 400)
            if ml:
                mix = ml[2]
                if mix.get("notices"):
                    said = {"notices": mix["notices"]}
            row = (None if ml else
                   LOGIN_ARGV.get(lp.strip()) if gw_eff == gateway.ANTHROPIC and isinstance(lp, str) else None)
        if login:
            pass
        elif row:
            # A login open: `claude auth login` (never the /login REPL command), argv from the fixed table.
            login = row[0]
            exact = ""
            argv = [argv[0]] + list(row[1])
        else:
            argv = _with_prompt(argv, lp)
    else:
        argv = None                          # "cwd" IS the folder shell; nothing to type into it
    busy = None         # a resume on a reserved wrapper may only VIEW a pane already running the session
    if argv:
        try:   # the FINAL argv decides: the picker, the configured launcher and a resume are gated alike
            g = models.gate_argv(argv, reservation=reservation)
        except gateway.GatewayError as e:     # the wrapper's proxy is being restarted: nothing is spawned or claimed
            if mode != "resume" or not isinstance(e, models.ReservationBusy):
                return handler._json({"error": str(e)}, getattr(e, "status", 400))
            g, busy = None, e
        if g:
            gates.append(g)
    shell_argv = [os.environ.get("SHELL", "/bin/bash"), "-l"]
    orl = gateway.or_launcher()[0]       # fs I/O: resolved here, never under _LOCK, for the 429 lists
    # ---- the folder shell: find it, or spawn it (see the docstring's "Folder terminal" section)
    # The spawn cannot sit under `_LOCK` (a fork plus a reader thread, same as before), so the
    # lookup-then-spawn is made one step by a RESERVATION instead: the first opener of a cwd with
    # no shell registers it in `_FOLDER_SPAWNING` and spawns; a concurrent opener that finds the
    # cwd reserved waits for that spawn (bounded by FOLDER_SPAWN_WAIT) and looks again, finding
    # the shell the first one registered. Without it two simultaneous first opens both passed the
    # lookup, both spawned `folder=True`, and the manage list showed two folder rows for one cwd.
    reserved = None     # this request's own reservation, when it is the one spawning
    waited = False
    dedicated_now = False   # a /login open: its own pty, slot already reserved
    if mode == "resume":
        _refresh_identity(force=True)  # never promote a heuristic display label to a resume key
        # One opener per session at a time: a double click / second tab that arrives while the first
        # is still opening S waits for it, and the loop's `_session_pty` then finds its pty or claim
        # (without this two openers of S against a busy root each spawn an overflow claude).
        with _LOCK:
            reserved_reload = _MCP_RELOAD_RESERVED.get(sid) or _MCP_RELOAD_RESERVED.get(req_sid)
            if reserved_reload is not None and reserved_reload is not token:
                return handler._json({"error": "MCP reload is in progress for this session"}, 409)
            other = _RESUME_SPAWNING.get(sid)
            if other is None:
                ev = _RESUME_SPAWNING[sid] = threading.Event()
                own.append((sid, ev))
        if other is not None:
            other.wait(FOLDER_SPAWN_WAIT)
            _refresh_identity(force=True)
    while True:
        with _LOCK:
            _reap()
            if mode == "resume":
                hit, bound = _session_pty(sid), sid
                if hit is None and req_sid != sid and rt["why"] in ("live-job", "job-conversation", "original"):
                    hit, bound = _session_pty(req_sid), req_sid
                if hit is not None:
                    hit.grants.add(bound)
                    _log_resume(req_sid, rt, hit.id, _pane_sid(hit)[1], bool(body.get("prompt") and rt["action"] == "attach"))
                    return handler._json({"tty": hit.id, "session": bound, "renderer": config.TERM_RENDERER,
                                          "forked": hit.forked, "notice": None,
                                          "starting": False, "reused": True,
                                          "attached": True, "folder": hit.folder})
                if busy is not None:     # same lock as the lookup: a pane that ended can't turn into a start
                    return handler._json({"error": str(busy)}, busy.status)
            fp = _folder_pty(cwd)
            reused = fp is not None
            if login:
                # A login open is ALWAYS its own dedicated pty (never typed into a shared shell).
                # Reserve its slot HERE, under the lock that counts them, then fork outside it.
                free = config.MAX_TERMS - _live_count() - _SLOTS_RESERVED
                if free < 1:
                    return handler._json({"error": "too many running terminals (max %d)"
                                          % config.MAX_TERMS, "terminals": _live_list(orl)}, 429)
                _slots_add(1)
                dedicated_now = True
                break
            pending = None if fp is not None else _FOLDER_SPAWNING.get(cwd)
            if fp is None and (pending is None or waited):
                if _live_count() + _SLOTS_RESERVED >= config.MAX_TERMS:
                    # Ride the list of slot-holders on the 429 itself rather than making the client
                    # ask a second route for it: this response IS the only moment that list is
                    # wanted, and it is the same "server-owned policy handed to the client on the
                    # response that already exists" move the `renderer` field below makes. Without
                    # it the cap is a dead end -- closeVT() only detaches, so the slots are held by
                    # terminals the user cannot see, cannot name and cannot reclaim short of
                    # waiting out the idle TTL.
                    return handler._json({"error": "too many running terminals (max %d)"
                                          % config.MAX_TERMS, "terminals": _live_list(orl)}, 429)
                reserved = _FOLDER_SPAWNING[cwd] = threading.Event()
                _slots_add(1)     # the shell's slot, held until it is in PTYS (or the spawn failed)
        if fp is not None or reserved is not None:
            break
        # Someone else is spawning this cwd's shell right now: let them finish, then look again.
        # ponytail: one wait only. A spawn that is STILL in flight after FOLDER_SPAWN_WAIT (or a
        # third opener that re-reserved after the first spawn failed) is spawned past, which is
        # the pre-reservation duplicate -- a plain shell nobody reuses -- not a hang or a refusal.
        pending.wait(FOLDER_SPAWN_WAIT)
        waited = True
    if dedicated_now:
        return handler._json(*_spawn_dedicated(run_dir or cwd, argv, mode, sid, forked, cols, rows, held=True,
                                               login=login))
    if fp is None:
        try:
            try:
                fp = spawn(cwd, shell_argv, cols, rows)
            except OSError as e:
                return handler._json({"error": "spawn failed: %s" % e}, 500)
            with _LOCK:
                fp.session = sid    # the opener; `fg` names what is RUNNING
                fp.mode = "cwd"
                fp.folder = True
                fp.shell_cmd = fp.cmd
                fp.startup_done = False   # until `_folder_settled` has seen the rc files finish
                _retarget(fp)
                PTYS[fp.id] = fp
        finally:
            # Released on EVERY exit, the failed spawn included, so a waiter re-runs the lookup
            # against the truth (the shell, or nothing -- in which case it spawns itself).
            with _LOCK:
                if _FOLDER_SPAWNING.get(cwd) is reserved:
                    del _FOLDER_SPAWNING[cwd]
            reserved.set()
            _slots_release()
    if mode == "cwd" and not reused:
        try:
            threading.Thread(target=_folder_settled, args=(fp, time.time() + FOLDER_STARTUP_WAIT,
                                                            _slow_start_note(fp)),
                             name="folder-settle-%s" % fp.id, daemon=True).start()
        except RuntimeError:
            with _LOCK:
                fp.startup_done = True   # no watcher: later opens take the old (settled) path
    if mode == "cwd":
        with _LOCK:
            _refresh_fg(fp)
            fgs = _pane_sid(fp)[0]
            # Another session's claude holds the shared shell: hand this opener a shell of its
            # own (the overflow path below) rather than a window onto that session.
            taken = fp.fg is not None and sid != (fgs or None) and sid not in fp.fg.get("grants", ())
            if not taken:
                fp.grants.add(sid)
        if not taken:
            return handler._json({"tty": fp.id, "session": sid, "renderer": config.TERM_RENDERER, "forked": False,
                                  "notice": None, "starting": False, "reused": reused,
                                  "folder": True})
        argv = shell_argv
    # ---- resume/new: type it into the shell if idle, peek if it is already this session, else
    # ---- fall through to a dedicated overflow pty
    busy_what = None
    with _LOCK:
        _refresh_fg(fp)
        fg = fp.fg
        settled = reused and fp.startup_done
        if mode == "cwd":      # only reachable when `taken`: never claim or type into the shared shell
            busy_what = "another session holds the shared shell"
        elif fg is None and (not settled or _fg_pgid(fp) == fp.pid):
            # (A shell whose startup has not SETTLED -- one THIS request just spawned, or a cwd
            # shell spawned moments ago (`startup_done` False) -- is claimed even while its rc
            # files still hold the foreground: that job is its own startup, and
            # `_deferred_folder_start` below waits it out instead of the sync type / abandoning
            # the shell for an overflow pty.)
            # The CLAIM, under the lock that every other open's idle check takes -- so two
            # simultaneous resumes into one shell cannot both find it idle and both type. It is
            # PENDING from here until `_inject_argv` below has pressed Enter (see `Pty.fg_pending`):
            # the list poll's `_refresh_fg()` runs unlocked-to-us for those seconds and must not
            # mistake the shell's own startup job for this claim's.
            fp.fg = {"session": sid if mode == "resume" else exact, "exact": exact, "mode": mode,
                     "started": time.time(), "grants": {sid, exact}, "mix": mix,
                     "attach_short": rt["short"] if mode == "resume" and rt["action"] == "attach" else ""}
            _retarget(fp)
            fp.ident = None
            fp.resume_base = resume_base
            if run_dir:      # the worktree top; kept per session, NEVER cleared with `fg`
                fp.run_dirs[sid if mode == "resume" else exact] = run_dir
            fp.fg_seen_child = False
            fp.fg_pending = True
            fp.reservation = reservation
        elif mode == "resume" and _pane_sid(fp)[0] == sid:
            busy_what = ""       # peek: it is already running this very session
        elif fg is not None:
            busy_what = "running %s %s" % (fg.get("mode") or "job", fg.get("session") or "session")
        else:
            busy_what = "a foreground job"    # something the user typed themselves
    if busy_what == "":
        with _LOCK:
            fp.grants.add(sid)
            if fp.fg is not None:
                fp.fg.setdefault("grants", set()).add(sid)
            if mode == "resume":
                _log_resume(req_sid, rt, fp.id, _pane_sid(fp)[1], bool(body.get("prompt") and rt["action"] == "attach"))
        return handler._json({"tty": fp.id, "session": sid, "renderer": config.TERM_RENDERER, "forked": fp.forked,
                              "notice": None, "starting": False, "reused": True, "folder": True,
                              "attached": True})
    if busy_what is None and not settled:
        starting = mode == "resume" and rt["action"] != "attach"
        if starting:
            with fp.lock:
                fp.starting = True
        try:
            fp.deferred = threading.Thread(
                target=_deferred_folder_start, name="folder-start-%s" % fp.id, daemon=True,
                args=(fp, argv, sid, mode, forked, cols, rows, mix, run_dir or cwd, no_recovery, reservation))
            fp.deferred.start()            # this request's gate is released: the worker takes its own when it types
        except RuntimeError:     # thread exhaustion: undo the claim and the placeholder
            with _LOCK:
                fp.fg, fp.fg_seen_child, fp.fg_pending = None, False, False
                _retarget(fp)
                fp.startup_done = True
            with fp.lock:
                fp.starting = False
            starting = False
        with _LOCK:
            fp.grants.add(sid)
        if mode == "resume":
            _log_resume(req_sid, rt, fp.id, "spawn", bool(body.get("prompt") and rt["action"] == "attach"))
        return handler._json({"tty": fp.id, "session": sid, "renderer": config.TERM_RENDERER, "forked": forked,
                              "notice": None, "starting": starting, "reused": reused,
                              "folder": True, **said})
    if busy_what is None:
        starting = mode == "resume" and rt["action"] != "attach"
        if starting:
            # Set BEFORE the line is typed -- see the readiness-state section above
            # `_resume_backstop`; a viewer of the shared shell sees the placeholder rather than a
            # refusal flash, exactly as a dedicated resume pane would.
            with fp.lock:
                fp.starting = True
        ok, why = _inject_argv(fp, argv, sid=sid if mode == "resume" else "")
        if ok:
            _mark_launched(gates)
            _record_launch(mix, mode, run_dir or cwd)
            if starting:
                starting = (_start_backstop(fp, sid, forked, cols, rows, True) if no_recovery
                            else _start_backstop(fp, sid, forked, cols, rows))
            with _LOCK:
                fp.grants.add(sid)
            if mode == "resume":
                _log_resume(req_sid, rt, fp.id, "spawn", bool(body.get("prompt") and rt["action"] == "attach"))
            return handler._json({"tty": fp.id, "session": sid, "renderer": config.TERM_RENDERER, "forked": forked,
                                  "notice": None, "starting": starting, "reused": reused,
                                  "folder": True, **said})
        # The shell would not take the line (never went quiet, or the write failed because it
        # is dying). Release the claim and give the user a dedicated pane instead of a shell
        # with nothing running in it -- the same fallback as "busy", with a truthful reason.
        with _LOCK:
            fp.fg, fp.fg_seen_child, fp.fg_pending = None, False, False
            _retarget(fp)
        with fp.lock:
            fp.starting = False
        busy_what = why
    # ---- an unwatched pane showing ANOTHER background session's daemon client is taken over
    with _LOCK:
        swap_verified = _pane_sid(fp)[1] in ("live", "attach", "parked")
    if mode == "resume" and busy_what and bg and swap_verified:
        cand = _swap_candidate(fp, sid, cwd)
        reply = cand and _swap_in(fp, cand, sid, argv, forked, cols, rows, run_dir=run_dir, mix=mix, resume_base=resume_base)
        if reply:
            _mark_launched(gates)
            _log_resume(req_sid, rt, fp.id, "spawn", bool(body.get("prompt") and rt["action"] == "attach"))
            return handler._json(reply)
    # ---- overflow: the pre-folder behaviour, verbatim, plus the `overflow` flag
    with _LOCK:
        _reap()
        if _live_count() + _SLOTS_RESERVED >= config.MAX_TERMS:
            return handler._json({"error": "too many running terminals (max %d)" % config.MAX_TERMS,
                                  "terminals": _live_list(orl)}, 429)
        _slots_add(1)     # held across the fork so a burst of overflows cannot overshoot the cap
    extra = {"no_recovery": True} if no_recovery else {}
    if reservation is not None:
        extra["reservation"] = reservation
    if resume_base is not None:
        extra["resume_base"] = resume_base
    result, status = _spawn_dedicated(run_dir or cwd, argv, mode, sid, forked, cols, rows, held=True,
                                      mix=mix, gates=gates, exact_sid=exact,
                                      attach_short=rt["short"] if mode == "resume" and rt["action"] == "attach" else "", **extra)
    if mode == "resume" and status == 200:
        _log_resume(req_sid, rt, result.get("tty", "new"), "spawn", bool(body.get("prompt") and rt["action"] == "attach"))
    handler._json(dict(result, **said) if status == 200 else result, status)


def _mark_launched(gates):
    """The wrapper was really started or typed: its proxy-start gate may now be held until the port answers."""
    for g in gates or ():
        g.launched = True


def _spawn_dedicated(spawn_cwd, argv, mode, sid, forked, cols, rows, held=False, login="", mix=None, gates=None, no_recovery=False, resume_base=None, exact_sid="", attach_short="", reservation=None):
    """Spawn a dedicated overflow pty running `argv` in `spawn_cwd` and register it. Returns the
    `(body, status)` for `_json`. `held`: the caller reserved one slot in `_SLOTS_RESERVED`; it is
    given back once the pty is in PTYS or the spawn failed (never under `_LOCK` while forking)."""
    try:
        try:
            pt = spawn(spawn_cwd, argv, cols, rows, login=login)    # a dedicated pty runs IN the worktree
        except OSError as e:
            return {"error": "spawn failed: %s" % e}, 500
        with _LOCK:
            pt.session = sid
            pt.mode = mode
            pt.exact_sid = exact_sid
            pt.attach_short = attach_short
            if mode == "new":
                pt.spawned = exact_sid
            _retarget(pt)
        pt.forked = forked
        pt.mix = mix
        pt.resume_base = resume_base
        pt.reservation = reservation
        _mark_launched(gates)
        _record_launch(mix, mode, spawn_cwd)
        pt.overflow = True
        starting = mode == "resume" and not attach_short
        if starting:
            # Set BEFORE the backstop thread starts (and thus before any viewer can possibly learn
            # this tty id and attach a `screen_stream()`) -- see the readiness-state section above
            # `_resume_backstop` and `_screen_stream_body()`'s use of this flag. Guarded by `pt.lock`
            # like every other field it shares that lock with.
            with pt.lock:
                pt.starting = True
        with _LOCK:
            pt.grants.add(sid)
            PTYS[pt.id] = pt
    finally:
        if held:
            _slots_release()
    if login:
        try:
            threading.Thread(target=_login_watch, args=(pt,), name="login-watch-%s" % pt.id,
                             daemon=True).start()
        except RuntimeError:
            pass        # no watcher: login still works; it just has no timeout
    if mode == "resume" and not attach_short:
        starting = (_start_backstop(pt, sid, forked, cols, rows, True) if no_recovery
                    else _start_backstop(pt, sid, forked, cols, rows))
    # `renderer` is server-owned policy handed to the client, never asked of it (conventions rule
    # 5). `starting` rides the same way: True only for a fresh `mode="resume"` pty (a "cwd"/"new"
    # pty answers False here and never touches the flag again), so a viewer attaching later already
    # knows to expect `_screen_stream_body()`'s rows-suppressed frames until the `starting` key in
    # those frames itself goes False.
    return {"tty": pt.id, "session": sid, "renderer": config.TERM_RENDERER, "forked": forked,
            "notice": None, "starting": starting, "reused": False, "folder": False}, 200


# ------------------------------------------------------ taking over an unwatched daemon-client pane
#
# A folder's shell can be showing a THIN CLIENT of a background session A (`claude --resume A` on
# a session the Claude daemon hosts makes the CLI turn itself into `claude attach <short>`). The
# session lives in the daemon, not in that pane, so SIGTERM to the client costs A nothing (measured
# on 2.1.318: the REPL, its tools and its transcript are unaffected; the client exits in ~0.05s and
# does no terminal cleanup, hence _TERM_MODE_RESET). When someone opens ANOTHER background session B
# in that folder and nobody is watching the pane, B takes the pane over instead of opening a new one.

THIN_DETACH_WAIT = 2.0      # measured 0.05s: the client has no SIGTERM handler
PARKED_DETACH_WAIT = 8.0    # measured 1-2.6s: a parked TUI exits gracefully and runs its SessionEnd hooks
PARKED_WORK_SETTLE = 3.0    # a parked TUI's own hooks (iTerm `it2`, osascript) show as children for ~1-2s after each event
VIEWER_GRACE = 0.5          # grid streams poll _peer_gone every 0.05s, raw ones every 0.2s
_TERM_MODE_RESET = b"\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?25h"
"""What a killed `claude attach` client leaves on: alt screen, mouse (1000/1002/1003 + SGR), focus
reporting, a hidden cursor. Fed to the Screen and the raw viewers before the next line is typed."""


LOGIN_PROMPT = "/login"
LOGIN_CONSOLE_PROMPT = "/login --console"
# Config's two login buttons send one of these prompts; the request only SELECTS a row, argv text never comes
# from it. Each runs the CLI's own `claude auth login` (no REPL, so no session, transcript or trust prompt).
LOGIN_ARGV = {LOGIN_PROMPT: ("claudeai", ("auth", "login")),
              LOGIN_CONSOLE_PROMPT: ("console", ("auth", "login", "--console"))}
# Config's Auggie "Log in / Switch account": a selector prompt (never typed) and the fixed argv tail. --headless
# makes `auggie auth login` exit after authenticating instead of starting the agent (no Auggie chat session).
AUGGIE_LOGIN_PROMPT = "auggie auth login"
AUGGIE_LOGIN_ARGS = ("auth", "login", "--headless")
LOGIN_POLL = 0.5
LOGIN_WATCH_MAX = 1800.0


def _login_outcome(pt):
    """ok / timeout / closed (closed by the user, signalled or never reaped) / failed, from how the pty ended."""
    if pt.rc == 0:
        return "ok"
    if pt.login_timed_out:
        return "timeout"
    if pt.closing or pt.rc is None or pt.rc == 130 or pt.rc < 0:
        return "closed"
    return "failed"


def _login_finished(pt):
    """Pty.finish(): the one thing a Claude login leaves behind is its outcome (store.record_login); an Auggie
    login records none. Either way the cached account status is dropped. Never raises."""
    claude = pt.login in ("claudeai", "console")
    try:
        if claude:
            store.record_login(_login_outcome(pt))
    except Exception:
        pass
    try:
        from .accounts import usage_invalidate
        usage_invalidate("claude" if claude else "auggie_auth")
    except Exception:
        pass


def _login_watch(pt):
    """Own thread per login open: a login still running at LOGIN_WATCH_MAX is killed (its own process group).
    Records nothing (finish() does) and deletes nothing."""
    try:
        deadline = time.time() + LOGIN_WATCH_MAX
        while not pt.done:
            if time.time() >= deadline:
                pt.login_timed_out = True
                pt.kill()
                return
            time.sleep(LOGIN_POLL)
    except Exception:
        pass


def _provider():
    """The Claude provider module, or None (the flattened bundle has no package to import from)."""
    try:
        return __import__("%s.providers.claude" % __package__, fromlist=["claude"])
    except Exception:
        return None


def _background_target(sid):
    """The id of the live daemon session that runs `sid`: `sid` itself when a daemon REPL hosts it, the
    job it was parked into (one hop, via its `continued-in` marker) when that is hosted, else "".
    Reads the roster and the transcript's tail; never raises."""
    try:
        c = _provider()
        return c.background_id(sid) if c is not None else ""
    except Exception:
        return ""


def _thin_client_short(pgid):
    """<short> when `ps -o args= -p pgid` is exactly three tokens `*/claude attach <short>`, else "".
    Forks: never call under _LOCK. A path with spaces or a quoted name reads as "" (the safe answer)."""
    try:
        out = subprocess.run(["ps", "-o", "args=", "-p", str(int(pgid))],
                             capture_output=True, text=True, timeout=2)
    except Exception:
        return ""
    toks = (out.stdout or "").split()
    if len(toks) != 3 or toks[1] != "attach" or os.path.basename(toks[0]) != "claude":
        return ""
    return toks[2] if re.fullmatch(r"[0-9a-f]{4,64}", toks[2]) else ""


def _shell_cwd(pid):
    """The process's real cwd, or "" when unknown. Never raises. Forks: never call under _LOCK."""
    try:
        return os.readlink("/proc/%d/cwd" % pid)
    except OSError:
        pass
    try:
        out = subprocess.run(["lsof", "-a", "-d", "cwd", "-p", str(pid), "-Fn"],
                             capture_output=True, text=True, timeout=2).stdout
    except Exception:
        return ""
    return next((l[1:] for l in out.splitlines() if l.startswith("n")), "")


def _swap_candidate(fp, sid, cwd):
    """-> {fg, pg, kind, shown} when folder pty `fp` may be taken over for background session `sid`,
    else None. Forks ps/lsof: never call under _LOCK. Every check runs BEFORE any signal and any
    failure is None (= a dedicated pty, as before)."""
    try:
        end = time.time() + VIEWER_GRACE
        while fp.viewers > 0 and time.time() < end:    # a just-closed pane's stream takes a beat to drop
            time.sleep(0.05)
        with _LOCK:
            _refresh_fg(fp)
            fg = fp.fg
            if (fg is None or not fg.get("session") or fg.get("session") == sid or fg.get("forked")
                    or fp.done or fp.closing or fp.starting or fp.fg_pending or fp.viewers > 0):
                return None
            verified_sid, how = _pane_sid(fp)
            ident = fp.ident or {}
            verified = (how in ("live", "attach") and verified_sid == fg["session"] or
                        how == "parked" and ident.get("parked_sid") == fg["session"])
            if not verified:
                return None
            verified_pgid = ident.get("pgid")
        pg = _fg_pgid(fp)
        if pg <= 0 or pg == fp.pid or pg != verified_pgid:
            return None
        real = _shell_cwd(fp.pid)
        if real and os.path.realpath(real) != os.path.realpath(cwd):
            return None                                  # the shell has cd'd away: not this folder
        c = _provider()
        if c is None:
            return None
        shown = fg["session"]
        short = _thin_client_short(pg)
        expected_short = fg.get("attach_short")
        short_matches = short == expected_short if expected_short else shown.startswith(short)
        if how in ("live", "attach") and len(short) >= 4 and short_matches and c.daemon_repl_pid(shown) > 0:
            return {"fg": fg, "pg": pg, "kind": "thin", "shown": shown}
        # A PARKED pane (Left arrow at an empty prompt): its conversation lives in a daemon job, the
        # TUI is only a client. Its args are unchanged, so identity comes from the sessions file;
        # unseen work would show as non-standing children, and an unreadable `ps` is "unknown".
        if how != "parked":
            return None
        claude_pid = _fg_claude_pid(fp.fd) or pg
        job = c.parked_job_id(claude_pid, shown)
        if not job:
            return None
        end = time.time() + PARKED_WORK_SETTLE       # hook children are transient: sample until clean
        while True:
            work = _claude_work_children(claude_pid, strict=True)
            if work == []:
                return {"fg": fg, "pg": pg, "kind": "parked", "shown": job}
            if work is None or time.time() >= end:
                return None
            time.sleep(0.25)
    except Exception:
        return None




def _agent_kids(pid):
    """[(pid, lstart)] of `pid`'s tool-work children (`_claude_work_children`, non-strict), each with its
    start time captured NOW so `_agent_sweep` can never signal a recycled pid. Forks: not under _LOCK."""
    c = _provider()
    ps = c._ps_lstart if c is not None else (lambda _p: "")
    return [(k, ps(k)) for k in _claude_work_children(pid)]


def _agent_sweep(kids, shell_pid):
    """SIGTERM (then, after 2s, SIGKILL) the process group of each `(pid, lstart)` that is still the SAME
    process (start time unchanged) and whose group is not 0, ours, or the shell's. -> count signalled.
    Also stops `run_in_background` shells the session started. Never raises."""
    c = _provider()
    ps = c._ps_lstart if c is not None else (lambda _p: "")
    sent = []
    for k, lstart in kids or ():
        try:
            if not lstart or ps(k) != lstart:
                continue
            g = os.getpgid(k)
            if g in (0, os.getpgrp(), shell_pid) or g in (x[1] for x in sent):
                continue
            os.killpg(g, signal.SIGTERM)
            sent.append((k, g, lstart))
        except OSError:
            continue
    if sent:
        time.sleep(2.0)
        for k, g, lstart in sent:
            try:
                if ps(k) == lstart:
                    os.killpg(g, signal.SIGKILL)
            except OSError:
                pass
    return len(sent)


def _identity_read(pt):
    """The validated pid-file entries on pane `pt`'s own tty, read now: never the shared identity cache, which a
    list poll may rewrite at any moment. [] on any failure. Forks `ps`: never call under _LOCK."""
    try:
        c = _provider()
        entries, ttys = c.live_identities([pt.pid]) if c is not None else ([], {})
    except Exception:
        return []
    tty = ttys.get(pt.pid)
    return [e for e in entries if tty and e.get("tty") == tty]


def _identity_matches(here, sid, pgid, claude_pid, proc_start):
    """Is the one Claude in foreground group `pgid` of that tty exactly the process the user confirmed?"""
    group = [e for e in here if e.get("pgid") == pgid]
    return bool(len(group) == 1 and proc_start and group[0].get("sid") == sid
                and group[0].get("pid") == claude_pid and group[0].get("proc_start") == proc_start)


def _fg_is(pt, pgid):
    try:
        return os.tcgetpgrp(pt.fd) == pgid
    except OSError:
        return False


def _proc_gone(pid):
    """True only on proof that `pid` no longer exists."""
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


_NOT_THAT_PROGRAM = "a different program is now running in that terminal"
_NOT_CONFIRMED_SESSION = "Bob could not confirm this terminal still runs that session, so nothing was signalled"


def upgrade_check(tty, sid, pgid, claude_pid, proc_start, thin=False, job_short="", showing=False):
    """`stop_for_upgrade`'s identity check with no signal -> "" or the refusal. A closed terminal and a folder
    shell already at its prompt pass (the stop itself sends those nothing) unless `showing`: the caller is about to
    stop a process elsewhere (`claude stop`) and needs the terminal to still show that session."""
    with _LOCK:
        _reap()
        pt = PTYS.get(tty)
        if pt is None or pt.done or pt.closing:
            return "its terminal closed" if showing else ""
        if pt.folder and _fg_pgid(pt) == pt.pid:
            return _NOT_THAT_PROGRAM if showing else ""
        if not _fg_is(pt, pgid):
            return _NOT_THAT_PROGRAM
    if thin:
        ok = bool(job_short) and _thin_client_short(pgid) == job_short
    else:
        ok = _identity_matches(_identity_read(pt), sid, pgid, claude_pid, proc_start)
    return "" if ok else _NOT_CONFIRMED_SESSION


def stop_for_upgrade(tty, sid, pgid, claude_pid, proc_start, thin=False, job_short=""):
    """Stop the Claude in Bob pane `tty` for an agent upgrade or a proxy cycle: SIGTERM its foreground group
    `pgid`, wait PARKED_DETACH_WAIT, SIGKILL fallback, then sweep its tool children. A folder pane keeps its
    shell and tty. Before each signal the target is re-read and must still be the one the user confirmed:
    session `sid`, process `claude_pid` started at `proc_start`, in group `pgid`; for a `thin` viewer of a
    background job (no pid file), `claude attach <job_short>` in that group. SIGKILL also goes ahead when
    that tty has no entry any more and the Claude process is proven gone. Anything else sends nothing. A pane that
    closed, or fell back to its own shell, since the first look needs no signal and is not an error.
    -> {stopped, graceful, confirmed, work_children, orphans_killed, error, closed}. Never raises."""
    out = {"stopped": False, "graceful": False, "confirmed": False, "work_children": 0,
           "orphans_killed": 0, "error": "", "closed": False}
    try:
        with _LOCK:
            _reap()
            pt = PTYS.get(tty)
            if pt is None or pt.done or pt.closing:
                out["error"], out["closed"] = "its terminal closed", True
                return out
            _refresh_fg(pt)
            pane, fd = pt.pid, pt.fd
            already = bool(pt.folder and _fg_pgid(pt) == pane)
            if not already and (pgid <= 0 or pgid == os.getpgrp() or not _fg_is(pt, pgid)):
                out["error"] = _NOT_THAT_PROGRAM
                return out

        def same_pane():     # under _LOCK
            return PTYS.get(tty) is pt and pt.pid == pane and pt.fd == fd and _fg_is(pt, pgid)

        def left():          # under _LOCK: the program left by itself -> "closed", "prompt" or ""
            _reap()
            if PTYS.get(tty) is not pt or pt.done or pt.closing:
                return "closed"
            return "prompt" if pt.folder and _fg_pgid(pt) == pane else ""

        def closed():
            out["error"], out["closed"] = "its terminal closed", True
            return out

        kids = []
        if not already:
            cp = (_claude_in_pgid(pgid) or pgid) if thin else claude_pid
            kids = _agent_kids(cp)
            refusal = upgrade_check(tty, sid, pgid, claude_pid, proc_start, thin, job_short)
            with _LOCK:
                state = left()
                if state == "closed":
                    return closed()
                if state:
                    already = True                  # back at its shell: nothing to signal
                else:
                    if not refusal and not same_pane():
                        refusal = _NOT_THAT_PROGRAM
                    if refusal:
                        out["error"] = refusal
                        return out
                    try:
                        os.killpg(pgid, signal.SIGTERM)
                    except OSError:
                        pass
        out["work_children"] = len(kids)
        if pt.folder:
            graceful = _folder_wait_prompt(pt, PARKED_DETACH_WAIT)
        else:
            end = time.time() + PARKED_DETACH_WAIT
            while not pt.done and time.time() < end:
                time.sleep(BACKSTOP_POLL)
            graceful = pt.done
        out["graceful"] = graceful
        if not graceful:
            if already:
                return out
            if thin:
                ok = _thin_client_short(pgid) == job_short
            else:
                here = _identity_read(pt)
                ok = _identity_matches(here, sid, pgid, claude_pid, proc_start) or (
                    not here and _proc_gone(claude_pid))
            with _LOCK:
                if ok and same_pane():
                    try:
                        os.killpg(pgid, signal.SIGKILL)
                    except OSError:
                        pass
                else:
                    state = left()
                    if state == "closed":
                        return closed()
                    if not state:
                        return out                  # unconfirmed: no kill, no sweep
            end = time.time() + CLOSE_CONFIRM_WAIT
            while time.time() < end:
                if pt.folder:
                    if _fg_pgid(pt) == pt.pid:
                        break
                elif pt.done:
                    break
                time.sleep(BACKSTOP_POLL)
        gone = _proc_gone(pgid)
        if pt.folder:
            with _LOCK:
                _refresh_fg(pt)
                claim_cleared = pt.fg is None
            out["confirmed"] = gone and claim_cleared
        else:
            out["confirmed"] = gone and pt.done
        if (thin or job_short) and out["confirmed"] and pt.screen is not None:
            with pt.lock:
                pt.screen.feed(_TERM_MODE_RESET)
                _tee_raw(pt, _TERM_MODE_RESET)
        out["orphans_killed"] = _agent_sweep(kids, pt.pid)
        out["stopped"] = True
    except Exception as e:
        out["error"] = "stop failed: %s" % e
    return out


class _Internal:
    headers = {"Host": "127.0.0.1"}   # term_gate.guard's loopback-Host check; no Origin = same-origin

    def __init__(self):
        self.reply = (500, {"error": "no reply"})

    def _json(self, obj, code=200, headers=None):
        self.reply = (code, obj)


def call_route(fn, body, **internal):
    """Call an `open_pty`/`close_pty`-shaped route in-process -> (code, obj). `internal`: keyword arguments no
    request can supply (`open_pty`'s `reservation`)."""
    h = _Internal()
    fn(h, None, body, **internal)
    return h.reply


def _swap_in(fp, cand, sid, argv, forked, cols, rows, run_dir=None, mix=None, resume_base=None):
    """Take `fp` over for `sid`: claim, SIGTERM the displaced client, type `argv` at the prompt it
    leaves. -> the open_pty response dict, or None (nothing typed; the caller opens a dedicated pty)."""
    old, pg, kind = cand["fg"], cand["pg"], cand["kind"]
    with _LOCK:
        verified_sid, how = _pane_sid(fp)
        ident = fp.ident or {}
        verified = (kind == "thin" and how in ("live", "attach") and verified_sid == old.get("session") or
                    kind == "parked" and how == "parked" and ident.get("parked_sid") == old.get("session"))
        if (fp.fg is not old or fp.viewers > 0 or fp.closing or fp.done or _fg_pgid(fp) != pg
                or not verified or ident.get("pgid") != pg):
            return None
        # The claim names the target at once, so a concurrent open of it peeks instead of racing us,
        # and `fg_pending` stops the list poll's _refresh_fg from latching the dying client.
        attach_short = argv[2] if len(argv) == 3 and argv[1] == "attach" else ""
        fp.fg = {"session": sid, "exact": sid, "mode": "resume", "started": time.time(),
                 "grants": {sid}, "mix": mix, "attach_short": attach_short}
        _retarget(fp)
        fp.ident = None
        if run_dir:
            fp.run_dirs[sid] = run_dir
        fp.fg_seen_child = False
        fp.fg_pending = True
        fp.touch()                  # the idle reap must not take the shell mid-swap
        with fp.lock:
            fp.starting = True

    def release(restore):
        with _LOCK:
            fp.fg_pending = False
            if restore and not fp.closing and not fp.done:
                fp.fg, fp.fg_seen_child = old, True
                _retarget(fp)
            elif not restore:
                fp.fg, fp.fg_seen_child = None, False
                _retarget(fp)
        with fp.lock:
            fp.starting = False

    if pg > 0 and pg != fp.pid and pg != os.getpgrp():
        try:
            os.killpg(pg, signal.SIGTERM)                # never SIGKILL: the client must leave cleanly
        except OSError:
            pass
    if not _folder_wait_prompt(fp, PARKED_DETACH_WAIT if kind == "parked" else THIN_DETACH_WAIT):
        release(True)
        return None
    if kind == "thin":
        with fp.lock:
            fp.screen.feed(_TERM_MODE_RESET)
            _tee_raw(fp, _TERM_MODE_RESET)
    ok, _why = _inject_argv(fp, argv, sid=sid)
    if not ok:
        release(False)
        return None
    fp.resume_base = resume_base
    starting = _start_backstop(fp, sid, forked, cols, rows) if not attach_short else False
    if not starting:
        with fp.lock:
            fp.starting = False
    notice = None
    if cand["shown"] != sid:
        c = _provider()
        title = c.session_label(cand["shown"]) if c is not None else ""
        notice = '%s (%s) keeps running in the background. Reopen it from the dashboard.' % (
            '"%s"' % title if title else "session", cand["shown"][:8])
    with _LOCK:
        fp.grants.add(sid)
    return {"tty": fp.id, "session": sid, "renderer": config.TERM_RENDERER, "forked": forked,
            "notice": notice, "starting": starting, "reused": True, "folder": True}


def mcp_reload_reserve(sid):
    """Block concurrent terminal resumes while a verified daemon job is stopped."""
    with _LOCK:
        if sid in _MCP_RELOAD_RESERVED or sid in _RESUME_SPAWNING or _session_pty(sid):
            return None
        token = object()
        _MCP_RELOAD_RESERVED[sid] = token
        return token


def mcp_reload_release(sid, token):
    with _LOCK:
        if _MCP_RELOAD_RESERVED.get(sid) is token:
            del _MCP_RELOAD_RESERVED[sid]


_IDENTITY_LAST = 0.0


def _refresh_identity(force=False):
    """Read process identities outside the terminal lock; publish only an unchanged snapshot."""
    global _IDENTITY_LAST
    now = time.time()
    with _LOCK:
        if not force and now - _IDENTITY_LAST < 2:
            return
        _IDENTITY_LAST = now
        panes = [(p, p.pid, p.fd, p.fg, (p.fg or {}).get("attach_short", "") if p.folder
                  else p.attach_short) for p in PTYS.values() if not p.done and not p.closing and not p.login]
    groups = {}
    for p, pid, fd, fg, short in panes:
        try:
            pgid = os.tcgetpgrp(fd)
            if pgid > 0:
                groups[p.id] = pgid
        except OSError:
            pass
    try:
        provider = _provider()
        entries, ttys = provider.live_identities([pid for _, pid, _, _, _ in panes]) if provider else ([], {})
    except Exception:
        entries, ttys = [], {}
    thin = {p.id: _thin_client_short(groups[p.id]) for p, _, _, _, short in panes
            if short and p.id in groups}
    with _LOCK:
        for p, pid, fd, fg, short in panes:
            pgid = groups.get(p.id)
            if PTYS.get(p.id) is not p or p.pid != pid or p.fd != fd:
                continue
            if p.fg is not fg:
                p.ident = {"pgid": 0, "state": "unverified", "sid": "", "at": now}
                continue
            if not pgid:
                p.ident = {"pgid": 0, "state": "unverified", "sid": "", "at": now}
                continue
            try:
                unchanged = os.tcgetpgrp(fd) == pgid
            except OSError:
                unchanged = False
            if not unchanged:
                p.ident = {"pgid": 0, "state": "unverified", "sid": "", "at": now}
                continue
            if p.folder and fg and pgid != pid and not p.fg_pending:
                fg.setdefault("pgid", pgid)
            matches = [e for e in entries if ttys.get(pid) and e.get("tty") == ttys[pid]
                       and e.get("pgid") == pgid]
            ids = {e.get("sid") for e in matches if e.get("sid")}
            if len(ids) > 1:
                state, sid = "unverified", ""
            elif matches and any(e.get("parked") for e in matches):
                state, sid = "parked", ""
            elif len(ids) == 1:
                state, sid = "live", next(iter(ids))
            elif short and thin.get(p.id) == short:
                state, sid = "attach", (fg or {}).get("exact", "") if p.folder else p.exact_sid
            else:
                state, sid = "none", ""
            if state in ("live", "parked", "unverified"):
                p.exact_void_pgid = pgid
            p.ident = {"pgid": pgid, "state": state, "sid": sid, "at": now}
            if state == "parked" and len(ids) == 1 and all(e.get("parked") for e in matches):
                p.ident["parked_sid"] = next(iter(ids))


def _pane_sid(p):
    """Verified identity only. Caller holds _LOCK; never trust spawned/display labels."""
    if (p.forked and not p.folder) or (p.folder and p.fg and p.fg.get("forked")):
        return "", ""
    ident = p.ident or {}
    state, pgid = ident.get("state", "none"), ident.get("pgid", 0)
    if state in ("live", "attach"):
        return ident.get("sid", ""), state
    if state in ("parked", "unverified"):
        return "", state
    fg = p.fg if p.folder else None
    if p.folder:
        if not fg or fg.get("forked"):
            return "", ""
        exact = fg.get("exact", "")
        pending = not fg.get("pgid") and time.time() - fg.get("started", 0) <= FG_PENDING_GRACE
        if fg.get("pgid") and fg.get("pgid") != pgid:
            return "", "unverified"
        if not fg.get("pgid") and not pending:
            return "", ""
        if fg.get("attach_short") and not pending:
            return "", "unverified"
    else:
        exact = p.exact_sid
        if p.attach_short:
            return "", "unverified"
    if exact and (not pgid or p.exact_void_pgid != pgid):
        return exact, "exact"
    return "", ""


def _resume_target(sid):
    try:
        p = _provider()
        return p.resume_target(sid) if p else {"action": "resume", "sid": sid, "short": "", "why": "direct"}
    except Exception:
        return {"action": "resume", "sid": sid, "short": "", "why": "direct"}


def _log_resume(req, rt, tty, via, prompt_dropped=False):
    # Only bounded identifiers and fixed enum values, never paths or argv.
    safe = lambda s: re.sub(r"[^a-zA-Z0-9_-]", "", str(s))[:8]
    print("bob resume req=%s target=%s action=%s why=%s tty=%s via=%s%s" %
          (safe(req), safe(rt.get("sid", "")), rt.get("action", "resume"), rt.get("why", "direct"),
           re.sub(r"[^a-zA-Z0-9_-]", "", str(tty))[:32] or "new", via,
           " prompt=dropped" if prompt_dropped else ""), file=sys.stderr, flush=True)


def _session_pty(sid):
    """The live pty already running Claude session `sid` (a folder shell whose `fg` names it, or
    a dedicated pty opened/latched onto it), or None. Call under `_LOCK`. A resume of such a
    session must attach to it, never type a second `claude --resume` somewhere else. A forked
    pty runs a `--fork-session` copy under a new id, so it is never a hit."""
    return next(_session_ptys(sid), None)


def _session_ptys(sid):
    """Every live pty running session `sid`, in PTYS order (see `_session_pty`). Call under
    `_LOCK`. registry._attached_pty needs all of them: the first may have dropped back to a shell."""
    if not sid:
        return
    for p in list(PTYS.values()):
        if p.done or p.closing or (p.forked and not p.folder):
            continue
        if p.folder:
            _refresh_fg(p)
            if p.fg and p.fg.get("forked"):
                continue
        if _pane_sid(p)[0] == sid:
            yield p


SESSION_MISMATCH = "terminal belongs to another session"


def _req_session(body=None, parsed=None):
    """The `session` a tty-addressed request names: a str -- "" included, meaning a session-less
    folder shell -- or None when it names none. Strict: every caller answers None with 400.
    keep_blank_values because `?session=` (the "" case) must not read as absent."""
    if body is not None:
        v = body.get("session")
    else:
        from urllib.parse import parse_qs
        vals = parse_qs(parsed.query, keep_blank_values=True).get("session")
        v = vals[0] if vals else None
    return v if isinstance(v, str) else None


def _pty_owned(p, sid):
    """THE one ownership rule every tty-addressed route checks. Call under _LOCK.
    `sid` may address `p` when the server handed `p` to `sid` (grants), when `sid` opened it
    (session), when `p` created `sid` (spawned -- the list row's own `session` field), or when
    `sid` is what the app typed into this folder shell's foreground (fg). The "" session (a
    Terminals-tab / launch-pad shell) may address only a pty that was opened session-less."""
    if p.folder and p.fg is not None:
        # An app claim is on the shell (named or not yet latched): only the claimed session
        # (and whoever the claim granted) may type into or read it -- shell-level grants do not
        # reach through.
        fs = p.fg.get("session")
        return (bool(fs) and sid == fs) or sid in p.fg.get("grants", ())
    if sid in p.grants:
        return True
    if sid == "":
        return p.session == ""
    return (p.session == sid or p.spawned == sid
            or bool(p.folder and p.fg and p.fg.get("session") == sid))


def _mismatch(handler, tid):
    return handler._json({"error": SESSION_MISMATCH, "mismatch": True, "tty": tid}, 409)


FOLDER_STARTUP_WAIT = 300.0
"""How long a folder shell THIS request just spawned may take to reach its prompt (slow rc files:
pyenv rehash, nvm, ...) before the deferred start gives up. Far longer than INJECT_MAX_WAIT on
purpose: the alternative to waiting is a second pty for the same session. Was 120s -- exactly the
2x60s a stale pyenv lock costs a typical .zshrc, so Resume gave up the moment the shell would have
come up. An idle shell settles within INJECT_QUIET_WINDOW, so this only ever bounds a shell still
running its rc files (or one that settles but never takes the line)."""
FOLDER_STARTUP_NOTE = 10.0
"""After this long without a prompt, the deferred start tells the viewer what it is waiting on,
so the pane is never blank and silent for minutes."""
FOLDER_STARTUP_POLL = 0.1
PYENV_LOCK_STALE = 60.0
"""A pyenv rehash holds ~/.pyenv/shims/.pyenv-shim for well under a second; pyenv itself gives up
waiting on it after 60s. Older than that, it is a leaked lock (its owner was SIGKILLed)."""


def _startup_diag(fp):
    """Read-only diagnosis for the slow-startup notes: the foreground job the shell is waiting on,
    and a stale pyenv rehash lock if there is one. Never touches the file -- the hint says how.
    Forks `ps`: never call under _LOCK."""
    msg, pg = "", _fg_pgid(fp)
    if pg != fp.pid:
        try:
            what = subprocess.run(["ps", "-o", "args=", "-p", str(int(pg))], capture_output=True,
                                  text=True, timeout=2).stdout.strip()
        except Exception:
            what = ""
        if what:
            msg = " (running: %s)" % what[:120]
    lock = os.path.join(os.environ.get("PYENV_ROOT") or os.path.expanduser("~/.pyenv"),
                        "shims", ".pyenv-shim")
    try:
        age = time.time() - os.stat(lock).st_mtime
    except OSError:
        age = 0
    if age > PYENV_LOCK_STALE:
        msg += (" -- %s is %dm old: a stale pyenv lock makes every shell wait 60s per rehash; "
                "if no `pyenv rehash` is running, remove it: rm %s" % (lock, age // 60, shlex.quote(lock)))
    return msg


def _slow_start_note(fp):
    """The slow-start progress note (base bc0f44e) for a CWD-mode shell nobody has typed into: it only
    says what the shell waits on, for whoever is viewing it. (A resume/new opener's own deferred
    start prints its own note, naming what it will start.)"""
    def slow():
        try:
            _feed_note(fp, "bob: waiting for your shell's startup files%s" % _startup_diag(fp))
        except Exception:
            pass
    return slow


def _folder_settled(fp, deadline, on_slow=None):
    """Block until the folder shell has held its OWN foreground continuously for
    INJECT_QUIET_WINDOW seconds -- its rc files have stopped handing the terminal to jobs. A
    single idle sample is not enough: a fresh shell reads idle at t~0 and again in the ~0.2s gaps
    between rc jobs (measured: 0.000 SHELL, 0.205 JOB, 0.419 SHELL, 0.604 JOB, 0.944 SHELL).
    False on deadline or when the shell died/closed. `on_slow` runs once, FOLDER_STARTUP_NOTE in. Marks `fp.startup_done` on
    EVERY return: after this the shell is treated like any reused one (busy means busy)."""
    idle_since = None
    slow_at = time.time() + FOLDER_STARTUP_NOTE if on_slow else 0
    try:
        while not (fp.done or fp.closing):
            now = time.time()
            if now >= deadline:          # FIRST, so a settled-but-never-typable shell cannot loop forever
                return False
            if slow_at and now >= slow_at:
                slow_at = 0
                on_slow()
            if _fg_pgid(fp) != fp.pid:
                idle_since = None
            elif idle_since is None:
                idle_since = now
            elif now - idle_since >= INJECT_QUIET_WINDOW:
                return True
            time.sleep(FOLDER_STARTUP_POLL)
        return False
    finally:
        with _LOCK:
            fp.startup_done = True


def _deferred_folder_start(fp, argv, sid, mode, forked, cols, rows, mix=None, where="", no_recovery=False,
                           reservation=None):
    """Type `argv` into a just-spawned folder shell once its startup has finished. Runs on a
    daemon thread (`fp.deferred`); never spawns a pty. The claim on `fp.fg` (pending) was made
    by open_pty; on failure it is released and a note is fed to the terminal.

    "Finished startup" is `_folder_settled` (the shell held its own foreground for
    INJECT_QUIET_WINDOW), not one idle sample: a fresh shell reads idle at t~0 and between rc
    jobs. If a job reappears after the settle, `_inject_argv(deferred=True)` fails at once with
    the claim still pending, and this settles again -- all inside FOLDER_STARTUP_WAIT. A slow
    start says what it waits on (FOLDER_STARTUP_NOTE)."""
    ok = False
    busy = ""
    deadline = time.time() + FOLDER_STARTUP_WAIT

    def slow():
        try:
            _feed_note(fp, "bob: waiting for your shell's startup files%s \u2014 %s starts at "
                           "the prompt" % (_startup_diag(fp), _argv_name(argv)))
        except Exception:
            pass
    try:
        while _folder_settled(fp, deadline, slow):
            slow = None                       # one progress note per start, not one per settle
            try:
                gate = models.gate_argv(argv, reservation=reservation)
            except gateway.GatewayError as e:      # the wrapper's proxy is restarting: type nothing
                busy = str(e)
                break
            try:
                ok, why = _inject_argv(fp, argv, deferred=True, sid=sid if mode == "resume" else "")
            finally:
                if gate is not None:
                    gate.handoff() if ok else gate.release()
            if ok or why == "write failed":   # never retype after a (partial) write
                break
            # not ready after all: claim still pending (deferred=True), settle again -- never a second pty.
        if ok:
            _record_launch(mix, mode, where)
        if ok and mode == "resume" and not (len(argv) > 1 and argv[1] == "attach"):
            if no_recovery:
                _start_backstop(fp, sid, forked, cols, rows, True)
            else:
                _start_backstop(fp, sid, forked, cols, rows)
    finally:
        if not ok:
            with _LOCK:
                fp.fg, fp.fg_seen_child, fp.fg_pending = None, False, False
                _retarget(fp)
            with fp.lock:
                fp.starting = False
            if not (fp.done or fp.closing):
                try:
                    _feed_note(fp, "bob: %s %s was not started." % (busy, _argv_name(argv)) if busy else
                                   "bob: shell never reached its prompt%s \u2014 %s was not "
                                   "started" % (_startup_diag(fp), _argv_name(argv)))
                except Exception:
                    pass


def _start_backstop(pt, sid, forked, cols, rows, no_recovery=False):
    """Start `_resume_backstop` for a just-launched `mode="resume"` -- dedicated pty or a line
    typed into a folder shell, one copy of the one failure case. Returns the `starting` value
    the response should carry: True, or False when the thread could not start."""
    try:
        args = (pt, sid, forked, cols, rows) + ((True,) if no_recovery else ())
        threading.Thread(target=_resume_backstop, args=args,
                          daemon=True).start()
        return True
    except RuntimeError:
            # The backstop is the SOLE owner of clearing `starting` (Pty.finish() deliberately
            # does not -- see its comment), so a pty that never gets one would withhold rows
            # forever: a permanently blank terminal, strictly worse than the refusal flash this
            # whole state exists to hide. Thread.start() can genuinely fail under exhaustion, and
            # the pty is already in PTYS by this point, so undo the flag rather than leak a
            # wedged pane. The terminal still works -- it just loses the auto-fork recovery and
            # shows whatever the CLI prints, which is exactly the old behaviour.
            with pt.lock:
                pt.starting = False
            print("[bob] terminal %s: could not start the resume backstop -- "
                  "readiness disabled for this pane" % pt.id)
            return False


CWD_LIST_CAP = 20
"""Max entries `term_cwds()` returns. The picker is a quick-pick list, not a filesystem browser --
this is generous enough to cover "every project touched recently" on a normal machine while
keeping the response (and the dropdown it renders into) small. Distinct working directories are
already deduplicated before this cap is applied, so it bounds DISTINCT projects, not raw sessions."""


def term_cwds(handler, parsed):
    """GET /api/term/cwds -> {"cwds": [{"path", "label", "mtime"}, ...]}.

    Feeds the sidebar's directory picker for the session-less "+ New terminal"/"+ New Claude
    session" buttons (see `open_pty()`'s "Two ways in" section) -- with no session selected, the
    picker needs SOME list of directories to offer, and the sessions this app already knows about
    are the obvious source: every provider's `cwd` is a real, meaningful working directory a user
    has actually worked in recently.

    Landed on the SHARED SEAM (`registry.all_sessions()`, conventions rule 3) rather than reading
    one provider's list directly -- a directory from ANY provider (Claude, Auggie, Augment
    VSCode/Cursor) belongs in the picker equally; there is nothing Claude-specific about "start a
    shell in a directory I recently worked in".

    Distinct directories, most-recently-used first: sessions sharing a `cwd` collapse into ONE
    entry stamped with the MOST RECENT of their `mtime`s (a directory visited by three sessions
    ranks by the newest visit, not the oldest or a duplicate triplicate). `label` is the
    project/basename a user would recognise at a glance -- reuses each provider's own `project`
    field (already `os.path.basename(cwd)` in every provider, see providers/*.py) rather than
    recomputing it, falling back to a basename of `path` itself for the one degenerate case where
    a session's `project` came back empty. `path` is always the absolute, existing directory.

    Two policies apply BEFORE ranking, both server-owned (conventions rule 5 -- the client just
    renders what it's given):
      - a `cwd` that no longer exists on disk (the project was deleted/moved since the session
        ran) is dropped -- offering a directory `open_pty()`'s own validation would immediately
        reject is worse than not listing it;
      - the result is capped at `CWD_LIST_CAP` entries (see that constant) after ranking, so the
        MOST RECENT directories survive the cap, not an arbitrary prefix of provider order.
    """
    if not term_gate.guard(handler):
        return
    from .registry import all_sessions   # late import: registry pulls in every provider, and this
                                          # module is imported from server.py at startup, same
                                          # reasoning as term_gate.session_cwd's own late import.
    best_mtime = {}    # absolute cwd -> newest mtime seen
    label_for = {}      # absolute cwd -> label (kept in sync with best_mtime's owner)
    for s in all_sessions():
        raw = (s.get("cwd") or "").strip()
        if not raw:
            continue
        cwd = os.path.abspath(os.path.expanduser(raw))
        if not os.path.isdir(cwd):
            continue
        mtime = s.get("mtime") or 0
        if cwd not in best_mtime or mtime > best_mtime[cwd]:
            best_mtime[cwd] = mtime
            label_for[cwd] = s.get("project") or os.path.basename(cwd.rstrip(os.sep)) or cwd
    ranked = sorted(best_mtime.items(), key=lambda kv: -kv[1])[:CWD_LIST_CAP]
    out = [{"path": p, "label": label_for[p], "mtime": m} for p, m in ranked]
    handler._json({"cwds": out})


def _pin_fd(pt):
    """Pin the published fd; caller holds input_lock and _LOCK."""
    fd = pt.fd
    if fd < 0 or pt.closing:
        return -1
    pt.fd_pins[fd] = pt.fd_pins.get(fd, 0) + 1
    return fd


def _unpin_fd(pt, fd):
    """Release a pin under _LOCK, closing a retired fd at its last pin."""
    if fd < 0:
        return
    count = pt.fd_pins[fd] - 1
    if count:
        pt.fd_pins[fd] = count
    else:
        del pt.fd_pins[fd]
        if fd in pt.fd_parked:
            pt.fd_parked.remove(fd)
            try:
                os.close(fd)
            except OSError:
                pass


@contextlib.contextmanager
def _pinned_fd(pt):
    """Pin through the caller's syscalls; caller holds input_lock."""
    with _LOCK:
        fd = _pin_fd(pt)
    try:
        yield fd
    finally:
        with _LOCK:
            _unpin_fd(pt, fd)


@contextlib.contextmanager
def _inject_guard(pt):
    """Serialize an injection sequence and pin its fd for every write in that sequence."""
    if not pt.input_lock.acquire(timeout=INPUT_LOCK_WAIT):
        yield -1
        return
    try:
        with _LOCK:
            fd = _pin_fd(pt)
            if fd >= 0:
                pt.input_seq += 1
                # Only the input-lock holder accesses these transient values.
                pt._inject_fd = fd
                pt._inject_gen = pt.write_gen
        try:
            yield fd
        finally:
            if fd >= 0:
                del pt._inject_fd, pt._inject_gen
                with _LOCK:
                    _unpin_fd(pt, fd)
    finally:
        pt.input_lock.release()


def _user_write(pt, data):
    """Write keyboard input under the pane lock; None means it was busy."""
    if not pt.input_lock.acquire(timeout=INPUT_LOCK_WAIT):
        return None
    try:
        with _pinned_fd(pt) as fd:
            if fd < 0:
                return False
            if data not in _FOCUS_REPORTS:
                pt.input_seq += 1
                pt.last_key = time.time()
            try:
                remaining = memoryview(data)
                while remaining:
                    n = os.write(fd, remaining)
                    if n <= 0:
                        return False
                    remaining = remaining[n:]
                return True
            except OSError:
                return False
    finally:
        pt.input_lock.release()


def keys(handler, parsed, body):
    """POST /api/term/keys {tty, data} (data: base64) -> {ok: true}.

    Writes raw bytes to the PTY's stdin -- this IS the "unrestricted shell" surface described in
    the module docstring: whatever bytes arrive here are typed at a real shell (or `claude
    --resume`) as this server's own OS user, with no allowlist and no interpretation.
    """
    if not term_gate.guard(handler):
        return
    if not isinstance(body, dict):
        return handler._json({"error": "bad body: expected a JSON object"}, 400)
    tid = body.get("tty") or ""
    sid = _req_session(body)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        owned = pt is None or _pty_owned(pt, sid)
    if pt is None or pt.done:
        return handler._json({"error": "no such terminal"}, 404)
    if not owned:
        return _mismatch(handler, tid)
    try:
        data = base64.b64decode(body.get("data") or "", validate=False)
    except Exception:
        return handler._json({"error": "bad base64"}, 400)
    if data not in _FOCUS_REPORTS:
        pt.touch()
    result = _user_write(pt, data)
    if result is None:
        return handler._json({"error": "terminal busy: a queued note is being typed"}, 503)
    if not result:
        return handler._json({"error": "write failed"}, 500)
    if pt.folder and not pt.startup_done:
        # The user typed into this shell: it is theirs now, so it counts as settled. Otherwise
        # open_pty would claim a busy (e.g. `npm run dev`) shell for another session's deferred start.
        with _LOCK:
            pt.startup_done = True
    handler._json({"ok": True})


def close_pty(handler, parsed, body):
    """POST /api/term/close {tty} -> {ok: true, closed: bool}.

    The reclaim half of the cap. Until this existed the ONLY way a slot came back was
    the idle TTL (`TERM_IDLE_TTL_MIN`, default 30 min) or the child exiting on its own -- and since the modal's ✕ (`closeVT`)
    deliberately only detaches so you can reattach the same tty later, a user who closed four
    modals was holding four slots they had no way to see or release. Same `term_gate.guard` as
    every other route: killing a shell this server started is exactly as privileged as typing
    `exit` into it, which `keys` above already allows.

    `Pty.kill()` SIGKILLs the whole process group; the reader thread notices EOF and runs
    `finish()`, which is what actually flips `done` and frees the slot -- so this does NOT touch
    `PTYS` or `done` itself (single-writer discipline, see `_reader`). An already-finished tty is
    a no-op success, not a 404: the caller's intent ("make this slot go away") is satisfied.

    ## Folder terminals: ask first, then PROVE it

    A folder shell with a live foreground job (`_fg_pgid` != the shell -- a session's Claude,
    or something the user typed) answers **409 `{busy: true, fg, tty}`** and kills nothing
    unless the body carries `force: true`; the client turns that into "<session> is running in
    this terminal -- close anyway?". The user asked for two things here and this route is
    where both land: confirm before killing a running session, and make sure the close really
    kills BOTH the shell and the session's process. The second is not a given -- a job-control
    shell puts `claude` in its own process group, so killing the shell's group orphans it --
    which is why `Pty.kill()` kills the foreground group first, and why this route then WAITS
    (bounded by CLOSE_CONFIRM_WAIT) for `pt.done` AND for `os.kill(pid, 0)` to raise for every
    pid it targeted, answering `{ok, closed, killed: [pids], confirmed: bool}`. `confirmed:
    false` is a real answer ("something survived, or the reaper has not caught up"), never a
    5xx. Every pty gets the same shape; a dedicated one simply has a one-pid `killed` list.

    An OVERFLOW pty is additionally deleted from PTYS right here, in the same request, so the
    manage list never shows a finished overflow row (the `_reap` linger is for the FINAL rc of
    a pty the user may want to read; an overflow pty exists only to be gone).
    """
    if not term_gate.guard(handler):
        return
    if not isinstance(body, dict):
        return handler._json({"error": "bad body: expected a JSON object"}, 400)
    tid = body.get("tty") or ""
    sid = _req_session(body)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        if pt is not None and not _pty_owned(pt, sid):
            return _mismatch(handler, tid)
        if pt is not None:
            targets = [pt.pid] if pt.pid > 0 else []
            if pt.folder and not pt.done:
                _refresh_fg(pt)
                fg = _fg_pgid(pt)
                if fg != pt.pid:
                    if not body.get("force"):
                        return handler._json({"busy": True, "fg": _fg_public(pt.fg), "tty": tid}, 409)
                    targets.append(fg)
            # `closing` is set and `done` is read in ONE critical section, under the same lock
            # `_retry_with_fork` commits its swap beneath -- see the mutual-exclusion comment
            # there. Split them and the backstop can resurrect this pty in the gap: it would see
            # `done` still True, take the no-kill branch below, and get a fresh child anyway.
            pt.closing = True
            _retarget(pt)
            was_done = pt.done
            if was_done and pt.overflow:
                PTYS.pop(tid, None)
    if pt is None:
        return handler._json({"error": "no such terminal"}, 404)
    if was_done:
        return handler._json({"ok": True, "closed": False})
    if _pane_mix(pt):               # H2: record a /clear successor before the pane's launch record is lost (forks ps; no lock)
        _propagate_mix([r for r in upgrade_candidates(light=True) if r.get("tty") == tid])
    pt.kill()                       # the syscall itself needs no lock; the decision did
    deadline = time.time() + CLOSE_CONFIRM_WAIT if targets else 0   # no process, nothing to await
    confirmed = False
    while True:
        alive = []
        for p in targets:
            try:
                os.kill(p, 0)
                alive.append(p)      # still exists (possibly a zombie awaiting its reap)
            except ProcessLookupError:
                pass
            except OSError:
                alive.append(p)      # EPERM etc.: exists, just not ours to signal -- not proof
        if pt.done and not alive:
            confirmed = True
            break
        if time.time() >= deadline:
            break
        time.sleep(CLOSE_CONFIRM_POLL)
    if pt.overflow:
        with _LOCK:
            PTYS.pop(tid, None)
    handler._json({"ok": True, "closed": True, "killed": targets, "confirmed": confirmed})


def term_list(handler, parsed):
    """GET /api/term/list -> {"terminals": [{tty, cmd, cwd, started, session, mode, suffix, title}, ...],
    "max": <int>}.

    The on-demand counterpart to `open_pty()`'s 429 body: today a user can only see/manage their
    running terminals once they hit the cap and get refused. A "Manage terminals" panel needs the
    same list available any time, not just as a side effect of a rejection -- so this is a thin
    wrapper around the SAME `_live_list()` the 429 path already builds (conventions rule 4: one
    enumeration, not two). `max` is `config.MAX_TERMS`, read late-bound here exactly like the 429
    check above reads it (never copied into a client-side constant -- conventions rule 5, server
    owns policy; see `test_cap_is_read_late_bound_from_config` for the discipline this mirrors).

    This route is also what DRIVES `resolve_spawned()` -- the poll that already exists is the
    natural clock for "has this session-less terminal created a session yet?", so no timer thread
    is needed. It runs BEFORE the `_LOCK` below, never inside it: it takes and releases the lock
    itself around its candidate scan and does its filesystem work in between (see its docstring's
    lock-ordering note), and calling it from inside this critical section would both deadlock on
    the non-reentrant `_LOCK` and put directory I/O on the path of every other terminal route.
    Its own `throttle` keeps the probe rate sane no matter how many clients are polling.
    """
    if not term_gate.guard(handler):
        return
    resolve_spawned()
    from urllib.parse import parse_qs
    fresh = parsed is not None and parse_qs(parsed.query).get("fresh") == ["1"]
    _refresh_identity(force=fresh)
    orl = gateway.or_launcher()[0]      # fs I/O: before the lock
    with _LOCK:
        _reap()
        for p in PTYS.values():
            if p.folder and not p.done:
                _refresh_fg(p)      # one syscall each -- the poll IS the clock for `fg`, too
        terminals = _live_list(orl, hide_login=True)     # a login terminal is a modal, not a managed terminal
    handler._json({"terminals": terminals, "max": config.MAX_TERMS}, etag=True)


def resize_pty(handler, parsed, body):
    """POST /api/term/resize {tty, cols, rows} -> {ok: true}.

    Rule 1: `TIOCSWINSZ` on the real pty AND a matching `Screen.resize()` -- without both, either
    the child's own idea of the terminal size never changes (it keeps wrapping at whatever size it
    started at), or the Screen's grid silently disagrees with what the pty is actually producing.
    """
    if not term_gate.guard(handler):
        return
    if not isinstance(body, dict):
        return handler._json({"error": "bad body: expected a JSON object"}, 400)
    tid = body.get("tty") or ""
    sid = _req_session(body)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        missing = pt is None or pt.done or pt.fd < 0
        owned = missing or _pty_owned(pt, sid)
        if not missing and owned:
            # The fd and the screen are one child: finish and retry swaps must not retire
            # or replace either between the ioctl and resizing its matching screen.
            with pt.lock:
                cols = _clamp_int(body.get("cols"), MIN_COLS, MAX_COLS, pt.screen.cols)
                rows = _clamp_int(body.get("rows"), MIN_ROWS, MAX_ROWS, pt.screen.rows)
                changed = (cols, rows) != (pt.screen.cols, pt.screen.rows)
                _set_winsize(pt.fd, rows, cols)
                pt.screen.resize(cols, rows)
                if changed:
                    _tee_raw(pt, ("size", cols, rows))
    if missing:
        return handler._json({"error": "no such terminal"}, 404)
    if not owned:
        return _mismatch(handler, tid)
    handler._json({"ok": True})


def _is_claude_daemon(args):
    """The background-session supervisor a Claude may have spawned: long-lived in its own group, but not this Claude's tool work."""
    toks = args.split(None, 3)
    return len(toks) >= 3 and toks[1:3] == ["daemon", "run"] and "claude" in toks[0]


def _is_fsmonitor(args):
    """A git fsmonitor process or Claude Code's stdin-watcher with the same git argv."""
    toks = (args or "").split()
    return toks[-2:] == ["fsmonitor--daemon", "run"] and any(
        os.path.basename(t) == "git" for t in toks[:-2])


_STANDING_HELPERS = (_is_fsmonitor,)


def _claude_work_children(claude_pid, strict=False):
    """Direct children doing tool work, excluding standing helpers and Claude's daemon.

    The fsmonitor stdin-watcher exits when Claude closes stdin. Exclusion intentionally applies
    to idle reap, daemon liveness, strict parked takeover and agent sweeps; the watcher is not
    signalled by the sweep. An unexpected member of its process group keeps it as work. `args`
    is never logged. Failed ps returns [] or, with strict=True, None (unknown, fail closed).
    """
    fail = None if strict else []
    try:
        out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,pgid=,args="],
                             capture_output=True, text=True, timeout=2)
    except Exception:
        return fail
    if out.returncode != 0:
        return fail
    rows = []
    for line in (out.stdout or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3:
            continue
        try:
            pid, ppid, pgid = (int(x) for x in parts[:3])
        except ValueError:
            continue
        rows.append((pid, ppid, pgid, parts[3] if len(parts) > 3 else ""))
    own = next((pgid for pid, _, pgid, _ in rows if pid == claude_pid), claude_pid)
    groups = {}
    for _, _, pgid, args in rows:
        groups.setdefault(pgid, []).append(args)
    return [pid for pid, ppid, pgid, args in rows
            if ppid == claude_pid and pgid != own and not _is_claude_daemon(args)
            and not any(h(args) and all(h(a) for a in groups[pgid]) for h in _STANDING_HELPERS)]


def upgrade_candidates(light=False):
    """The Bob panes whose foreground is a Claude, as agent-upgrade rows (plan 5.3). Forks `ps`:
    never call under _LOCK. Never raises (-> []). light=True (the last_terms recorder) keeps the pane walk,
    the pid-file-beats-label session id and the daemon target, but skips the transcript parse, `ps` and
    argv work only agent-upgrade needs (thin/needs_slot/stoppable/command come back as inert defaults)."""
    try:
        with _LOCK:
            _reap()
            panes = [p for p in PTYS.values() if not p.done and not p.closing and not p.login]
            for p in panes:
                if p.folder:
                    _refresh_fg(p)
        c = _provider()
        run = {}
        if c is not None:
            try:
                run = {r["pid"]: r for r in c.running_sessions()}
            except Exception:
                run = {}
        orl = gateway.or_launcher()[0]
        rows = []
        for p in panes:
            if not _foreground_is_claude(p.fd):
                continue
            pg = _fg_pgid(p) if p.folder else p.pid
            label = (_pty_session_ids(p) or ("",))[0]
            claude_pid = _fg_claude_pid(p.fd) or pg
            e = run.get(claude_pid)
            proc_start = e.get("procStart", "") if e else ""
            sid = e["id"] if e and e.get("host") == "tui" else label
            relabelled = label if (label and sid != label) else ""
            bg = _background_target(sid) if sid else ""
            daemon = bool(bg)
            thin = False if light else bool(_thin_client_short(pg))
            target = bg or sid
            entry = e
            if daemon:
                entry = next((r for r in run.values() if r.get("id") == bg and r.get("kind") == "bg"), None)
            version = entry.get("version", "") if entry else ""
            short = (entry.get("job") or "") if daemon and entry else ""
            cwd_to = "" if light else (term_gate.session_cwd(target, resume=True) if target else "")
            needs_slot = False if light else not any(q.folder and q.cwd == cwd_to and (q is p or (q.fg is None and _fg_pgid(q) == q.pid))
                                 for q in panes)
            stoppable, reason, argv, info = True, "", None, None
            if light:
                stoppable = False
            elif not sid:
                stoppable, reason = False, ("Bob cannot tell which session this terminal runs "
                                            "(for example Claude's agent view)")
            elif not term_gate.allowed():
                stoppable, reason = False, ("terminals are disabled here (BOB_TERMINAL=0, or a network "
                                            "bind without BOB_AUTH)")
            else:
                try:
                    argv, info = term_gate.resume_plan(target, preview=True)
                except gateway.GatewayError as err:
                    stoppable, reason = False, str(err)
                if stoppable and not cwd_to:
                    stoppable, reason = False, "its folder no longer exists"
                elif stoppable and daemon and not re.fullmatch(r"[0-9a-f]{4,64}", short or ""):
                    stoppable, reason = False, "could not find its background job"
                elif stoppable and thin and not daemon:
                    stoppable, reason = False, "could not find its background job"
            if light:
                command = []
            elif daemon:
                command = _daemon_commands(short, bg)
            else:
                command = [shlex.join(argv)] if argv else []
            rows.append({"tty": p.id, "session": sid, "relabelled": relabelled, "target": target, "pid": pg,
                         "pgid": pg, "claude_pid": claude_pid, "proc_start": proc_start,   # what a stop re-checks
                         "version": version, "status": (entry or {}).get("status_raw"), "cwd": p.cwd,
                         "title": _term_title(p, orl), "mix": _pane_mix(p),
                         "cols": p.screen.cols if p.screen else DEFAULT_COLS,
                         "rows": p.screen.rows if p.screen else DEFAULT_ROWS,
                         "folder": p.folder, "thin": thin, "daemon": daemon, "job_short": short,
                         "needs_slot": needs_slot, "stoppable": stoppable, "reason": reason,
                         "command": command})
            if daemon and short:
                try:
                    entry = models.wrapper_for_settings_path(_provider().job_settings_path(short))
                    if entry:
                        rows[-1]["wrapper"] = entry.get("name") or os.path.basename(entry.get("path", ""))
                except Exception:
                    pass
            if info and not info.get("error") and info.get("path"):
                key = "resume_gateway_path" if info.get("silent_gateway") else "resume_wrapper"
                rows[-1][key] = info["path"]
        groups = {}
        for r in rows:
            if r["target"]:
                groups.setdefault(r["target"], []).append(r)
        for r in rows:
            g = groups.get(r["target"], [])
            if len(g) > 1:
                r["dup_group"] = sorted(x["tty"] for x in g)
                first = next((x for x in g if x["stoppable"]), None)
                r["primary"] = r is first
            else:
                r["dup_group"], r["primary"] = [], True
        return rows
    except Exception:
        return []


# --- the "Resume all prior terminals" record (bob/last_terms.json) -----------------------------
# One flat dict {session id: {cwd, title, seen, cols, rows}}, merged across every Bob run from this
# checkout. Entries are only ever added or refreshed, never removed because a pane closed, and a tick with
# no live Claude pane never writes. Written through store._update_json (locked, atomic).
LAST_TERMS_MAX = 32
REMEMBER_EVERY = 15.0          # s between fingerprint checks
REMEMBER_FULL_EVERY = 60.0     # s between forced recomputes
_REMEMBER_ON = False           # set only by start_remember(); False = never write (tests, bundle)
_REMEMBER_STOP = threading.Event()
_REMEMBER_LOCK = threading.Lock()  # serialises whole ticks (loop vs the restart thread)
_LAST_FP, _LAST_FULL = None, 0.0


def _pane_fingerprint():
    """Cheap change detector for the open panes (syscalls only, no ps)."""
    with _LOCK:
        _reap()
        return tuple(sorted((p.id, _fg_pgid(p) if p.folder else p.pid)
                            for p in PTYS.values() if not p.done and not p.closing))


def _entries(rows, now):
    """{session id: entry} from upgrade_candidates() rows; rows with no target are skipped, first wins."""
    out = {}
    for r in rows:
        t = r.get("target")
        if t and t not in out:
            out[t] = {"cwd": r["cwd"], "title": r["title"], "seen": now, "cols": r["cols"], "rows": r["rows"]}
    return out


def _merge_terms(d, live):
    """Merge live entries into the stored dict d in place. False = do not write (no live entry)."""
    if not live:
        return False
    for k in [k for k, v in d.items() if not (isinstance(k, str) and isinstance(v, dict)
                                               and isinstance(v.get("seen"), (int, float)))]:
        d.pop(k, None)
    for sid, e in live.items():
        old = d.get(sid) or {}
        d[sid] = dict(e, seen=max(e["seen"], old.get("seen") or 0))
    for k in sorted(d, key=lambda k: d[k]["seen"], reverse=True)[LAST_TERMS_MAX:]:
        d.pop(k, None)
    return True


def remember_terminals(final=False):
    """Merge the live Claude panes into the on-disk record. Never raises; a no-op unless start_remember ran."""
    global _LAST_FP, _LAST_FULL
    if not _REMEMBER_ON:
        return
    try:
        _refresh_identity()
        with _REMEMBER_LOCK:
            now, fp = time.time(), _pane_fingerprint()
            if not fp:
                return                                   # no pane open: nothing to record
            if not final and fp == _LAST_FP and now - _LAST_FULL < REMEMBER_FULL_EVERY:
                return
            rows = upgrade_candidates(light=True)                   # forks ps: never under _LOCK (it isn't)
            _propagate_mix(rows)
            live = _entries(rows, now)
            _LAST_FP, _LAST_FULL = fp, now
            store._update_json(config.LAST_TERMS_FILE, lambda d: _merge_terms(d, live))
    except Exception:
        pass


def _remember_loop():
    while not _REMEMBER_STOP.wait(REMEMBER_EVERY):
        remember_terminals()


def start_remember():
    """Turn recording on and start the daemon ticker. True when running."""
    global _REMEMBER_ON
    if _REMEMBER_ON:
        return True
    _REMEMBER_ON = True
    _REMEMBER_STOP.clear()
    try:
        threading.Thread(target=_remember_loop, name="term-remember", daemon=True).start()
    except RuntimeError:
        _REMEMBER_ON = False
        return False
    return True


def remembered_terminals():
    """The remembered sessions, newest seen first, each entry plus "session". Never raises."""
    try:
        d = store._load_json(config.LAST_TERMS_FILE, {})
        if not isinstance(d, dict):
            return []
        rows = [dict(v, session=k) for k, v in d.items()
                if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("seen"), (int, float))]
        rows.sort(key=lambda r: r["seen"], reverse=True)
        return [r for r in rows if store._find_transcript(r["session"]) != ""][:LAST_TERMS_MAX]
    except Exception:
        return []


# --- the "Resume all prior terminals" plan (read-only; plan 3.3) ---------------------------------------
RA_ONLY_CLAUDE = "only Claude Code sessions can be resumed in a Bob terminal"
RA_DAEMON = ("still running in Claude's background daemon; nothing was lost. Open it from its session row "
             "to watch it")
RA_DESKTOP = "open in the Claude desktop app"
RA_TUI = ("running in another terminal (pid %d), outside Bob's terminals; resuming it here would run it "
          "twice. If you just restarted Bob, wait a few seconds and press again")
RA_ERROR = "could not check this session: %s"
RA_NO_CWD = "its transcript or its folder no longer exists"


def _ra_need(cwds, idle):
    """Slots a list of open cwds costs. An idle folder shell takes one session free (typed into it);
    every other open, or a second one for the same idle shell, is a new pty."""
    used, n = set(), 0
    for cwd in cwds:
        if cwd in idle and cwd not in used:
            used.add(cwd)
        else:
            n += 1
    return n


def resume_all_plan():
    """What "Resume all prior terminals" would do, with no side effects: {open, cannot, already, free, max,
    in_use, idle}. Forks `ps` (running_sessions): never call under _LOCK. Never raises (-> empty plan)."""
    try:
        ents = remembered_terminals()
        c = _provider()
        hosts = {}
        if c is not None:
            try:
                for r in c.running_sessions():
                    hosts.setdefault(r["id"], []).append(r)
            except Exception:
                hosts = {}
        with _LOCK:
            _reap()
            in_use = _live_count()
            idle = {p.cwd for p in PTYS.values()
                    if p.folder and not p.done and not p.closing and p.fg is None and _fg_pgid(p) == p.pid}
            is_open = {e["session"]: _session_pty(e["session"]) is not None for e in ents}
        opened, cannot, already = [], [], []
        for e in ents:
            try:
                sid, cwd = e["session"], e.get("cwd") or ""
                title = ((c.session_label(sid) if c is not None else "") or e.get("title") or
                         os.path.basename(cwd) or sid[:8])
                row = {"session": sid, "title": title, "cwd": cwd, "seen": e.get("seen"),
                       "cols": e.get("cols"), "rows": e.get("rows"), "reason": "", "command": [], "checked": False}
                hs = hosts.get(sid, [])
                reason = ""
                if not _is_claude(sid):
                    reason = RA_ONLY_CLAUDE
                elif is_open.get(sid):
                    already.append(title)
                    continue
                elif any(h.get("host") == "daemon" for h in hs) or _background_target(sid):
                    reason = RA_DAEMON
                elif any(h.get("host") == "desktop" for h in hs):
                    reason = RA_DESKTOP
                elif any(h.get("host") == "tui" for h in hs):
                    reason = RA_TUI % next(h.get("pid") or 0 for h in hs if h.get("host") == "tui")
                else:
                    argv = None
                    try:
                        argv = term_gate.resume_argv(sid, preview=True)
                    except gateway.GatewayError as err:
                        reason = str(err)
                    if not reason:
                        cwd2 = term_gate.session_cwd(sid, resume=True, fast=True)
                        if cwd2:
                            row["cwd"], row["command"] = cwd2, [shlex.join(argv)]
                        else:
                            reason = RA_NO_CWD
                row["reason"] = reason
                (cannot if reason else opened).append(row)
            except Exception as err:
                cannot.append({"session": e.get("session", ""), "title": str(e.get("session", ""))[:8],
                               "cwd": e.get("cwd") or "", "seen": e.get("seen"), "cols": e.get("cols"),
                               "rows": e.get("rows"), "reason": RA_ERROR % err, "command": [], "checked": False})
        free = max(0, config.MAX_TERMS - in_use)
        ticked = []
        for row in opened:
            row["checked"] = _ra_need(ticked + [row["cwd"]], idle) <= free
            if row["checked"]:
                ticked.append(row["cwd"])
        return {"open": opened, "cannot": cannot, "already": already, "free": free, "max": config.MAX_TERMS,
                "in_use": in_use, "idle": sorted(idle)}
    except Exception as err:
        print("bob: resume all: plan failed: %s" % err, flush=True)
        return {"open": [], "cannot": [], "already": [], "free": 0, "max": getattr(config, "MAX_TERMS", 0),
                "in_use": 0, "idle": []}


def _claude_busy(pt):
    """True when the pty's foreground is a Claude with tool work still running. Plain shells: False.
    Sees only tools that are children of the pty's own Claude; a daemon thin client's tools live under
    the daemon REPL, and a session driven from elsewhere writes no children here -- that is `_session_live`."""
    if pt.fd < 0 or pt.screen is None:
        return False
    with pt.lock:                   # cheap screen check first: a reap must never fork `ps` for a
        band = _footer_anchor_band(pt.screen)     # screen that doesn't look like Claude
    # a labelled pane (session id) may sit behind a dialog with no input box (band None); a plain shell
    # has no label, so it still never forks at reap
    if band is None and not _pty_session_ids(pt):
        return False
    claude_pid = _fg_claude_pid(pt.fd)   # probe outside pt.lock
    return claude_pid > 0 and bool(_claude_work_children(claude_pid))


def _pty_session_ids(pt):
    """Session id(s) this pty runs, for the idle reap. UNLOCKED snapshot (F5): plain attribute
    reads, no _LOCK, no _refresh_fg. A stale label is only partly guarded: _foreground_is_claude
    checks that SOME Claude is in the foreground, not that it is the one the label names, so a
    different Claude started later can still be held by the old label's liveness. A folder pty with
    an fg label uses only fg's session (never `spawned`, which may be an earlier job's; unlike
    _session_ptys it does use `spawned` for a hand-typed claude, fg None). A forked copy runs under
    an id we never learn -> ()."""
    fg, spawned = pt.fg, pt.spawned
    if pt.folder:
        if fg is not None:
            if fg.get("forked"):
                return ()
            s = fg.get("session")       # resolve_spawned sets spawned+fg.session together: "" here means
            return (s,) if s else ()    # spawned names an EARLIER job's session, so never fall back to it
        return (spawned,) if spawned else ()            # a `claude` typed by hand
    if pt.forked:
        return ()
    return tuple(dict.fromkeys(s for s in (spawned, pt.session if pt.mode == "resume" else "") if s))


def _session_live(pt, now):
    """D1/D3: the idle pty's foreground Claude runs a session whose transcript (or agent files) was
    written within max(LIVE_WINDOW, TTL), or whose Claude-daemon REPL still has tool work or its
    live job reports an in-flight background agent. Order: ids -> stat -> roster -> state.json ->
    ps. Never raises (a raise would kill the reader thread).
    Known gaps: a local interactive REPL pane (no roster worker) is never in-flight-checked; a setsid'd child counts as work (`_claude_busy`); a launcher that is neither Claude nor a supported shell fails the fg gate; a pending permission dialog counts as idle after one window; a
    later hand-typed Claude can be held by an old session's liveness. Also, a live session is held
    whoever wrote the transcript last, including this pane's own Claude."""
    try:
        if pt.fd < 0 or pt.screen is None:
            return False
        sids = _pty_session_ids(pt)
        if not sids:
            return False                                 # plain shells: no fs, no ps
        try:
            _claude = __import__("%s.providers.claude" % __package__, fromlist=["claude"])  # same lazy-import idiom as the resume path
        except Exception:
            return False
        window = max(config.LIVE_WINDOW, config.TERM_IDLE_TTL_MIN * 60)
        if any(now - _claude.session_last_active(s) < window for s in sids):
            return _foreground_is_claude(pt.fd)
        hosts = [h for h in (_claude.daemon_repl_pid(s) for s in sids) if h > 0]
        if not hosts or not _foreground_is_claude(pt.fd):
            return False
        return any(_claude.job_inflight(s) > 0 for s in sids) or any(_claude_work_children(h) for h in hosts)
    except Exception:
        return False


_WRAPPER_SHELLS = frozenset(("bash", "sh", "zsh", "dash"))


def _claude_in_pgid(pgid):
    """Resolve a group without the foreground cache. None means the probe failed."""
    try:
        out = subprocess.run(["ps", "-o", "comm=", "-p", str(pgid)],
                             capture_output=True, text=True, timeout=1)
        if out.returncode != 0 or not (out.stdout or "").strip():
            return None
        comm = os.path.basename(out.stdout.strip()).lower()
        pid = pgid if comm == "claude" else 0
        if comm in _WRAPPER_SHELLS:
            found = subprocess.run(["pgrep", "-x", "-P", str(pgid), "-g", str(pgid), "claude"],
                                   capture_output=True, text=True, timeout=1)
            if found.returncode not in (0, 1):
                return None
            if found.returncode == 0:
                values = (found.stdout or "").split()
                if not values or any(not v.isascii() or not v.isdigit() or int(v) <= 0 for v in values):
                    return None
                pid = int(values[0]) if len(values) == 1 else 0
        return pid
    except Exception:
        return None


def _claude_alive_in(pid, pgid):
    """Check the resolved process is still alive in the same group, without forking."""
    try:
        if os.getpgid(pid) != pgid:
            return False
        # Linux retains a zombie's pgid until it is reaped. Without procfs the
        # portable getpgid check is the best available signal.
        if sys.platform.startswith("linux") and os.path.isdir("/proc"):
            with open("/proc/%d/stat" % pid) as f:
                stat = f.read()
            end = stat.rfind(")")
            fields = stat[end + 1:].split() if end >= 0 else []
            if not fields or fields[0] == "Z":
                return False
        return True
    except OSError:
        return False


def _fg_claude_ident(fd):
    """Resolve the current foreground Claude without the poller's pgid cache."""
    try:
        pgid = os.tcgetpgrp(fd)
        if pgid <= 0:
            return None
        pid = _claude_in_pgid(pgid)
        if not pid or os.tcgetpgrp(fd) != pgid or not _claude_alive_in(pid, pgid):
            return None
        return pgid, pid
    except OSError:
        return None


def _note_target_ok(pt, fd, gen, ident):
    """Last check before each note write; the final syscall checks the foreground."""
    if pt.write_gen != gen or pt.fd != fd or pt.closing or fd in pt.fd_parked:
        return False
    pgid, pid = ident
    if not _claude_alive_in(pid, pgid):
        return False
    try:
        return os.tcgetpgrp(fd) == pgid
    except OSError:
        return False


def _fg_claude_pid(fd):
    """Return the foreground Claude CLI pid, or 0 if absent or ambiguous.

    `mode` (how the terminal was opened -- "cwd"/"resume"/"new") is only a PROXY for this. A
    `cwd`-mode plain shell where the user later typed `claude` themselves is running one with no
    way to tell from `mode` alone; a `resume`/`new` pane whose `claude` process already exited is
    the mirror-image false positive. `os.tcgetpgrp(fd)` (stdlib, POSIX -- macOS and Linux both)
    gives the terminal's foreground process GROUP; when a shell launches a foreground command it
    normally becomes that group's own leader, so its pid equals the pgid. For a shell leader,
    accept only one direct child named claude in that same process group.

    Deliberately conservative: ANY failure here (pty already dead, platform without
    `tcgetpgrp`/`ps`, the process racing to exit between the two calls, `ps` missing) reports
    False rather than raising or guessing True. Hiding the model-switcher button is the harmless
    failure; showing it when nothing is listening for "/model ..." would type a slash command
    into a bash prompt instead -- the harmful one. This is POLICY the server decides once here;
    callers must not re-derive it (conventions rule 5).

    ## The pgid->Claude-pid cache

    The client polls `attached()` every ~2s per open terminal; at the terminal cap that is a
    sustained fork-per-poll just to read a command name that essentially never changes between
    polls. `tcgetpgrp` is a cheap syscall and runs on EVERY call, unconditionally -- it is also
    the exit-detection signal (see below), so it must never be skipped. The `ps` and, for a shell,
    `pgrep` results are cached as a Claude pid or 0, keyed on the pgid itself, not on `fd`/tty.

    For a normal job-control shell, quitting Claude changes the foreground group immediately and
    the new pgid misses the cache. A non-exec wrapper can retain its group while its Claude child
    starts or exits, so its answer can lag by `FG_CACHE_TTL` (5s). The TTL also bounds the rarer
    risk: a pid/pgid getting reused by an unrelated process while a stale "claude"
    entry for that same number is still cached, which would need the OS to hand out that exact
    recently-freed pgid again AND that new process to become this same pty's foreground within the
    TTL window -- pids are allocated ~monotonically with wraparound over tens of thousands, so an
    immediate exact-number reuse is already unlikely; the TTL just puts a hard ceiling (a few
    seconds) on how long a coincidence like that could show a stale True. A `ps` or `pgrep`
    failure is never cached -- only a resolved answer is stored. `FG_CACHE_MAX` bounds the dict itself
    against unbounded growth from a terminal that churns through many distinct foreground pgids.
    """
    try:
        pgid = os.tcgetpgrp(fd)
    except OSError:
        return 0
    if pgid <= 0:
        return 0
    now = time.monotonic()
    with _FG_CACHE_LOCK:
        hit = _FG_CACHE.get(pgid)
        if hit is not None and hit[1] > now:
            return hit[0]
    pid = _claude_in_pgid(pgid)
    if pid is None:
        return 0
    # Known gap: a fresh OpenRouter-launcher terminal reads "bash" for its first moments and that is
    # cached for FG_CACHE_TTL, so the model switcher can stay hidden for up to ~5s after start.
    with _FG_CACHE_LOCK:
        if pgid not in _FG_CACHE and len(_FG_CACHE) >= FG_CACHE_MAX:
            _FG_CACHE.pop(next(iter(_FG_CACHE)), None)  # oldest entry -- bound growth, not precise LRU
        _FG_CACHE[pgid] = (pid, now + FG_CACHE_TTL)
    return pid


def _foreground_is_claude(fd):
    """Is the pty's foreground a verified Claude? See `_fg_claude_pid` for its cache and limits."""
    return _fg_claude_pid(fd) > 0


def attached(handler, parsed):
    """GET /api/term/attached?tty=<id> -> {"claude_attached": bool, "login_ok": bool}.

    `login_ok` is the server-computed gate for the /login button: true only when the terminal was
    launched with the Anthropic `claude` launcher, and it implies `claude_attached`.

    The server-owned answer to "is a Claude CLI listening on this pty" -- see
    `_foreground_is_claude()` above for why `mode` alone can't answer this and why a failure here
    reports False. Same guard/lookup/404 shape as every other `/api/term/*` route (`resize_pty`
    just above is the closest analogue): no weaker auth than a route that can already write bytes
    to this same pty via `/api/term/keys`.
    """
    if not term_gate.guard(handler):
        return
    from urllib.parse import parse_qs
    tid = parse_qs(parsed.query).get("tty", [""])[0]
    sid = _req_session(parsed=parsed)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    orl = gateway.or_launcher()[0]      # fs I/O: before the lock
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        if pt is not None and pt.folder and not pt.done:
            _refresh_fg(pt)         # this poll runs per open terminal: keep `fg` honest from it too
        owned = pt is None or _pty_owned(pt, sid)
        lo = pt is not None and _login_ok(pt.cmd, orl)
    if pt is None or pt.done:
        return handler._json({"error": "no such terminal"}, 404)
    if not owned:
        return _mismatch(handler, tid)
    fa = _foreground_is_claude(pt.fd)
    handler._json({"claude_attached": fa, "login_ok": bool(fa and lo)})


def screen_stream(handler, parsed):
    """GET /api/term/screen?tty=<id> -> SSE of `Screen.snapshot(since)` payloads, one connection
    per viewer.

    Two accounting jobs happen here, both under `_LOCK`, mirroring term_run.stream()'s almost
    exactly -- see that function's docstring for the thread-exhaustion measurement `MAX_STREAMS`
    prevents (unbounded SSE connections each pin a ThreadingHTTPServer thread; enough of them and
    the whole dashboard, not just this panel, stops answering ANY request) and for the
    premature-teardown bug the per-PTY viewer refcount fixes (closing one of two open tabs on the
    same session must not cut the other one off).

    The one deliberate difference from Tier 2: `term_run.stream()` kills its job the instant the
    LAST viewer disconnects, because a finished one-shot command has nothing left to show anyone.
    A PTY here is a persistent shell -- the whole point of `tty` being a stable id the client can
    reattach to is that closing every tab and coming back later finds the SAME session still
    running -- so the last viewer leaving kills nothing. Viewers do not affect the idle
    clock at all: `_reader()` reaps a PTY after `TERM_IDLE_TTL_MIN` of no input or counted output,
    whether or not a pane shows it.
    """
    global _STREAMS
    if not term_gate.guard(handler):
        return
    from urllib.parse import parse_qs
    tid = parse_qs(parsed.query).get("tty", [""])[0]
    sid = _req_session(parsed=parsed)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        mismatch = pt is not None and not _pty_owned(pt, sid)
        busy = pt is not None and _STREAMS >= MAX_STREAMS
        if pt is not None and not busy and not mismatch:
            _STREAMS += 1
            pt.viewers += 1
    if pt is None:                                       # returns fast, holds no thread
        return handler._json({"error": "no such terminal", "tty": tid}, 404)
    if mismatch:
        return _mismatch(handler, tid)
    if busy:
        return handler._json({"error": "too many open screen streams (max %d)" % MAX_STREAMS}, 429)
    try:
        _screen_stream_body(handler, pt)
    finally:
        with _LOCK:
            _STREAMS -= 1
            pt.viewers -= 1


def _screen_stream_body(handler, pt):
    """The SSE loop itself. Polls Screen state under `pt.lock` (`feed()` from the reader thread
    and `snapshot()` from here must never run concurrently) and sends only what changed since the
    last send -- rule 3, never a whole grid except the very first message (`since=-1`, per
    `Screen.snapshot`'s own documented contract). A poll that produced no new rows but a moved
    cursor (e.g. arrow-key navigation with nothing printed) still counts as a change: the cursor
    and `alt` fields are always current in `snapshot()`'s output regardless of `since`, so this
    loop tracks them itself to decide whether there is anything worth sending.

    The wire format is FIXED by the already-built, already-committed client and must not drift:

    * Every data frame is a PLAIN, UNNAMED `data: <json>\\n\\n` line -- never `event: <name>`.
      The client's `EventSource.onmessage` only fires for unnamed events; one named `event:`
      frame and the terminal goes permanently, silently dark. (Tier 2's `term_run.stream()` right
      next door DOES send `event: end` -- that pattern is deliberately not mirrored on THIS route.
      `raw_stream()`'s `_raw_stream_body()`, by contrast, DOES now mirror it: it sends named
      `event: notice` frames on its own connection, for the reason given in that function's own
      docstring -- unlike this route, it has no JSON envelope for an unnamed frame to carry a
      structured notice inside, so a named event is the only channel it has. That divergence is
      real and scoped to the raw stream; this route's own wire format stays exactly as documented
      here.) The `: ping\\n\\n` heartbeat is a comment line, not a `data:`/`event:` frame, so
      EventSource ignores it for free -- that one is safe as-is.
    * The JSON object carries EXACTLY the keys `Screen.snapshot()` returns -- `v`, `rows`,
      `cursor`, `alt`, `cursor_visible`, `bracketed_paste`, `mouse`, `focus_events`, `bell` --
      verbatim, unpadded, PLUS two keys this function adds itself: `notices` (see below) and
      `starting` (see next). No other wrapping, no other extra keys, ever.
    * `starting` is `Pty.starting`, read under the SAME lock acquisition as the snapshot, on
      EVERY frame (not just while True) -- see `open_pty()`'s readiness-state section for what
      sets/clears it. While it is True, `rows` in the OUTGOING frame is forced to `[]` regardless
      of what `Screen.snapshot()` actually returned, and -- critically -- the local `since` is NOT
      advanced to `snap["v"]` afterwards, so the NEXT poll asks `Screen.snapshot()` the same
      question again. This is deliberate, not a missed update: once `starting` finally goes False,
      that next poll's `since` is still whatever it was before `starting` ever began (`-1` on the
      common case of a viewer attaching before the flag clears), so `Screen.snapshot()` naturally
      returns a FULL, complete-so-far grid on the very first non-suppressed frame -- a real replay
      of everything withheld, with no second code path and no separate buffer to keep in sync.
      Cursor, `alt`, `cursor_visible`, `bracketed_paste`, `mouse`, `focus_events`, `bell` and
      `notices` are UNAFFECTED by `starting` and keep flowing normally throughout -- only row
      content is withheld.
    * `notices` is `[{"seq": <int>, "text": <str>}, ...]`, only entries THIS VIEWER has not yet
      been sent -- `[]` when there are none. Tracked with a local `since_notice`, exactly the way
      `since` already tracks the row diff per-viewer (see the very next bullet): two viewers on
      the same `tty` each get their own delivery position, so one consuming a notice can never
      starve the other of it. `seq` is monotonic and never reused (`Pty.add_notice`), so a client
      can detect a gap if the queue's cap (`NOTICE_QUEUE_MAX`) dropped something before it was
      delivered. Unlike `rows`, a pending notice is NOT part of `Screen.snapshot()` -- it lives on
      `Pty.notices`, is read under the SAME `pt.lock` acquisition as the snapshot so the two can
      never observe a torn state, and merged into the outgoing dict here. Critically, a pending
      notice with NO OTHER change (no new rows, cursor didn't move, `bell` didn't tick) must still
      trigger a frame on its own -- exactly the fix `bell` itself needed (see the `changed`
      computation below): a notice arriving while the terminal is otherwise idle must not sit
      unsent until the next unrelated screen change.
    * `since` is a LOCAL variable of this call, i.e. per-viewer: two viewers on the same `tty`
      (the deliberately-supported "New tab, same session" case) each start their own SSE
      connection, each running its own `_screen_stream_body()`, each with its own `since = -1` --
      so each gets its own full repaint on attach, and neither one's progress starves the other's.
    * There is no special "the PTY ended" frame. If the PTY's last output changed the grid, that
      change is sent as an ordinary data frame in the same iteration `done` is observed (the
      snapshot and the done/rc flags are read together under one lock, so nothing after the last
      byte is ever lost) -- then the loop just returns and the SSE connection closes. A client
      that wants to know "did the shell exit" reads that from the connection closing, not from a
      distinguished payload shape.

    Returns on client disconnect or once the PTY has finished; the caller owns the stream slot and
    the viewer refcount, so this never kills anything and never mutates PTYS.
    """
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")       # no Content-Length: body is open-ended
        handler.end_headers()
    except (BrokenPipeError, ConnectionResetError):
        return
    since = -1
    since_notice = 0    # this viewer's own delivery position into pt.notices -- see docstring's
                         # `notices` bullet. 0 is safe as "nothing delivered yet" because
                         # Pty.add_notice's seq starts at 1 and only ever increases.
    last_cursor, last_alt, last_cv, last_bp, last_mouse, last_focus_events, last_bell = (
        None, None, None, None, None, None, None)
    quiet = time.time()
    while True:
        with pt.lock:
            starting = pt.starting
            # While starting, ask for rows we already know we will throw away -- i.e. none.
            # Passing `since` here would rebuild the ENTIRE grid on every 50ms tick (`since` is
            # pinned, and a pinned `since == -1` makes `changed` unconditionally true), holding
            # `pt.lock` against `_reader`/`_feed_note` ~20x a second for up to BACKSTOP_WINDOW.
            # `snapshot(screen.v)` returns the same everything-else with `rows` already empty,
            # because no row's version can exceed the screen's own. The viewer's real `since`
            # stays pinned regardless, so the first post-`starting` frame is still a full replay.
            snap = pt.screen.snapshot(pt.screen.v if starting else since)
            pending_notices = [n for n in pt.notices if n["seq"] > since_notice]
            done = pt.done
        cursor = tuple(snap["cursor"])
        # cursor_visible/bracketed_paste/mouse/focus_events/bell are screen (or client-event)
        # state, not row content -- exactly like cursor/alt, a change in any of them alone (no
        # row, no cursor move) must still trigger a frame, or a bare `\a` with no other output
        # would never reach the client. `pending_notices` joins that same list for the identical
        # reason -- see the docstring's `notices` bullet: a notice with nothing else changed must
        # still trigger a frame.
        changed = (
            snap["rows"] or (since == -1 and not starting)
            or cursor != last_cursor or snap["alt"] != last_alt
            or snap["cursor_visible"] != last_cv or snap["bracketed_paste"] != last_bp
            or snap["mouse"] != last_mouse
            or snap["focus_events"] != last_focus_events
            or snap["bell"] != last_bell
            or pending_notices
        )
        if changed:
            if starting:
                # Withhold row content and DO NOT advance `since` -- see the docstring's
                # `starting` bullet for why leaving it pinned is exactly what makes the first
                # post-`starting` frame a full, correct replay with no extra machinery.
                snap["rows"] = []
            else:
                since = snap["v"]
            last_cursor, last_alt = cursor, snap["alt"]
            last_cv, last_bp = snap["cursor_visible"], snap["bracketed_paste"]
            last_mouse, last_focus_events = snap["mouse"], snap["focus_events"]
            last_bell = snap["bell"]
            if pending_notices:
                since_notice = pending_notices[-1]["seq"]
            snap["notices"] = pending_notices   # merged in here, NOT part of Screen.snapshot()
                                                 # itself -- the queue lives on Pty, see _feed_note
            snap["starting"] = starting         # likewise -- see the docstring's `starting` bullet
            if not _write(handler, "data: %s\n\n" % json.dumps(snap)):
                return
            quiet = time.time()
        if done and not starting:
            # `starting` keeps the stream ALIVE across a child's death. A refused resume exits(1)
            # mid-recovery and `_retry_with_fork` revives this same Pty (same tty id) seconds
            # later; returning here would close the SSE connection in between, the client's
            # EventSource would fire onerror, and the pane would show the reconnect churn this
            # whole readiness state exists to eliminate. The stream stays open, sees the
            # replacement child's output, and ends normally on the NEXT `done` once `starting` has
            # cleared. Bounded, not open-ended: every `starting` pane has a `_resume_backstop`
            # whose `finally` clears the flag within BACKSTOP_WINDOW, so this can hold a dead
            # pty's stream open for at most that long.
            return
        if _peer_gone(handler):                          # instant: the tab closed
            return
        if time.time() - quiet > 10:                     # heartbeat: keeps proxies from idling us
            quiet = time.time()
            if not _write(handler, ": ping\n\n"):
                return
        time.sleep(0.05)


def term_scrollback(handler, parsed):
    """GET /api/term/scrollback?tty=<id>&offset=<N>&rows=<M> -> Screen.history(offset, rows).

    Same guard and 404 shape as `screen_stream`'s neighbouring GET route right above -- and, like
    that route, deliberately does NOT 404 on a finished (`pt.done`) PTY: reading history from a
    shell that already exited is exactly when a viewer is most likely to want it. Takes `pt.lock`
    only for the duration of the `history()` call itself; `history()` never touches `v`/`row_v`
    (see its own docstring), so this can never desync a live SSE stream running concurrently on
    the same `Pty`.
    """
    if not term_gate.guard(handler):
        return
    from urllib.parse import parse_qs
    qs = parse_qs(parsed.query)
    tid = qs.get("tty", [""])[0]
    sid = _req_session(parsed=parsed)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        owned = pt is None or _pty_owned(pt, sid)
    if pt is None:
        return handler._json({"error": "no such terminal", "tty": tid}, 404)
    if not owned:
        return _mismatch(handler, tid)
    offset = _clamp_int(qs.get("offset", ["0"])[0], 0, SCROLLBACK_MAX, 0)
    count = _clamp_int(qs.get("rows", ["0"])[0], 0, SCROLLBACK_MAX, 0)
    with pt.lock:
        result = pt.screen.history(offset, count)
    handler._json(result)


# --------------------------------------------------------------------- inject-when-ready
#
# `keys()` above already writes arbitrary bytes to the PTY -- that is the entire security
# surface, and it existed before this primitive and is unchanged by it. `inject()` below is NOT
# a new capability, only a more reliable way to drive the one `keys()` already grants: naively
# writing "text\r" through `keys()` at the wrong moment gets silently swallowed by a TUI that is
# still booting or mid-redraw, so this adds (1) a bounded wait for PTY quiescence before typing,
# (2) the text and the submitting CR as two separate writes, and (3) a bounded number of CR
# resends if the line still looks unsubmitted. All three are heuristics inferred from watching a
# real `claude` TUI misbehave under naive injection, not protocol guarantees -- see `inject()`'s
# own docstring for exactly what each one does and how each can misfire.

INJECT_QUIET_WINDOW = 1.5
"""Seconds of NO PTY output required before the terminal is considered settled enough to type
into. Mirrors the reference implementation's ~1.5s figure: a TUI that is still booting or mid
frame-redraw swallows input that arrives while it's rebuilding its own view of the screen, so
`_wait_for_quiescence` blocks until this much silence has passed since `Pty.last_output`."""

INJECT_MIN_WAIT = 0.3
"""Floor on how long `_wait_for_quiescence` waits before it will ever return True, even when the
PTY already LOOKS quiet the instant `inject()` is called. Without this, injecting immediately
after `open_pty()` (before the child has emitted its first byte) or immediately after the
previous output happened to stop `INJECT_QUIET_WINDOW` seconds ago would race a redraw that is
about to start, rather than one already finished -- this floor gives that redraw a chance to
begin and reset the quiet clock before we commit to typing."""

INJECT_MAX_WAIT = 8.0
"""Hard ceiling on the total time `_wait_for_quiescence` will wait for the terminal to go quiet.
This is what keeps `inject()` from blocking the HTTP handler thread indefinitely against a
program that never stops producing output (a runaway `tail -f`, a busy build log) -- past this
many seconds the wait gives up and `inject()` returns `{"ok": false, "reason": ...}` instead of
hanging the request."""

INJECT_POLL_INTERVAL = 0.05
"""How often `_wait_for_quiescence` re-checks `Pty.last_output` while waiting. Small relative to
`INJECT_QUIET_WINDOW`/`INJECT_MAX_WAIT` so the wait notices new output (and resets the quiet
clock) promptly, without busy-spinning."""

INJECT_KEY_GAP = 0.03
"""Pause between the Ctrl+E and Ctrl+U writes of `clear_first`, and between the text write and
the first CR write. Not load-bearing for correctness (each is already a genuinely separate
`os.write`) -- it exists so the child's read loop sees them as separate input events rather than
one coalesced read, on the same theory as sending text and CR as separate writes in the first
place: a TUI's input handling is more reliable across the boundary of two reads than inside the
middle of one."""

INJECT_RESEND_DELAY = 0.4
"""After sending CR, how long `inject()` waits before checking whether the screen changed (a
proxy for "did the Enter actually submit"). Short enough that three attempts stay well inside
`INJECT_MAX_WAIT`'s HTTP-response budget, long enough to give the child a moment to draw its
response to a real Enter."""

INJECT_RESEND_MAX_ATTEMPTS = 3
"""Total CR sends `inject()` will attempt (the first send plus up to two resends) before giving
up on confirming submission. Reproduces the reference implementation's documented behaviour that
Claude's TUI sometimes eats the first Enter."""

INJECT_BRACKET_LEN_THRESHOLD = 200
"""`inject()` wraps `text` in DEC bracketed-paste markers (`ESC[200~` / `ESC[201~`) when it
contains a newline OR is at least this many characters -- long enough that a line editor doing
per-character work (history search, syntax highlighting) while it streams in could plausibly
misbehave the same way a naive multi-line paste does. A short single-line command does not need
the wrapper and skipping it avoids depending on the child having bracketed-paste mode enabled for
the overwhelmingly common case."""

INJECT_IGNORE_BOTTOM_ROWS = 5
"""The FLOOR on how many rows, counted from the bottom of the screen, `_body_rows_version`
excludes when deciding whether a terminal is "quiet". Claude's own footer -- rule, input box,
rule, status line(s), mode line -- redraws on a timer well inside `INJECT_QUIET_WINDOW`, and a
naive "any byte since last_output" quiescence check (the original bug: see
`_wait_for_quiescence`'s docstring) never sees that terminal go quiet, so `inject()` always times
out against it. Rows ABOVE this band are real transcript output and must still hold the wait --
only the footer band itself is exempt. This is only a floor: `_body_rows_version` widens the band
past this fixed count when it can find Claude's actual input-box rule on screen (see
`_footer_anchor_band`), because a fixed count is defeated the moment the footer grows past it --
a wrapped status/mode line, a queued-message line, a compact warning -- and the redrawing rows
that land above it starve quiescence exactly like the original bug."""


def _footer_anchor_band(screen):
    """How many bottom rows are Claude's own input box + footer, going by what's actually on
    screen right now, or None when no such layout is recognisable (a plain program, or a `>`/`❯`
    sitting in scrollback text rather than a live input line).

    Claude's bottom layout (top to bottom) is: a rule row (box-drawing `─` characters,
    possibly with a session name mixed in), the input line (starts with `❯`, or `>` on
    older versions), another rule row, then the footer lines proper. The anchor this returns is
    the FIRST of those -- the rule row directly above the input line -- because the whole block
    from there down redraws together (input box border included) on Claude's status timer, not
    just the footer text below it.

    Finds the input line by scanning from the bottom of the screen up, stopping at the first
    (i.e. bottommost) row whose left-stripped text starts with the prompt marker -- only within
    the BOTTOM HALF of the screen, so a `>`/`❯` left over in scrollback-ish text higher up
    on a tall pane is never mistaken for the live prompt. The row directly above that must itself
    look like a rule (a run of at least 4 `─` characters) before it's trusted; a program that
    merely happens to print a line starting with `>` (a shell prompt, a quoted email) falls back
    to None rather than guessing.

    Cheap by construction: scans only the bottom half of `screen.grid`, and reuses
    `Screen._encode_row` (the same per-row text extraction `snapshot()`/`history()` already use)
    rather than walking cells itself.

    Callers must hold `pt.lock` -- this only reads `screen.grid`, never mutates it."""
    rows = screen.rows
    if rows < 2:
        return None
    grid = screen.grid
    half = rows // 2
    prompt_row = None
    for r in range(rows - 1, half - 1, -1):
        text = Screen._encode_row(grid[r])[0].lstrip()
        if text.startswith("❯") or text.startswith(">"):
            prompt_row = r
            break
    if prompt_row is None or prompt_row == 0:
        return None
    rule_row = prompt_row - 1
    rule_text = Screen._encode_row(grid[rule_row])[0]
    if rule_text.count("─") < 4:
        return None
    return rows - rule_row


def _note_box_frame(screen):
    """Return (prompt row, marker, lower row), or None for ambiguous geometry."""
    if screen is None:
        return None
    band = _footer_anchor_band(screen)
    if band is None:
        return None
    row_index = screen.rows - band + 1
    upper = ''.join(ch for ch, _ in screen.grid[row_index - 1])
    start = len(upper) - len(upper.lstrip())
    border = upper.strip()
    if len(border) < 4 or border != '─' * len(border):
        return None
    marker = next((i for i, (ch, _) in enumerate(screen.grid[row_index]) if not ch.isspace()), None)
    if (marker is None or screen.grid[row_index][marker][0] != '❯'
            or marker + 1 >= screen.cols or not screen.grid[row_index][marker + 1][0].isspace()
            or not start <= marker < start + len(border)):
        return None
    # A full-width draft row followed by a prompt-looking continuation could
    # otherwise masquerade as the upper border of a second empty box.
    for r in range(row_index - 1):
        previous = ''.join(ch for ch, _ in screen.grid[r]).strip()
        if (len(previous) >= 4 and previous == '─' * len(previous)
                and ''.join(ch for ch, _ in screen.grid[r + 1]).lstrip().startswith('❯')):
            return None
    # A second full-width row can be a draft, not a border. Never guess which.
    bounds = [r for r in range(row_index + 1, screen.rows)
              if ''.join(ch for ch, _ in screen.grid[r]) == upper]
    if len(bounds) != 1:
        return None
    return row_index, marker, bounds[0]


def _note_dim(code):
    # Color parameters can contain 2; only attributes before the color count.
    for part in code.split(';'):
        if part == '2':
            return True
        if part.isdigit() and int(part) >= 30:
            break
    return False


def _input_box_text(screen):
    """Read a note target's prompt, failing closed on unknown geometry or cursor."""
    frame = _note_box_frame(screen)
    if frame is None:
        return None
    row, marker, lower = frame
    cells = screen.grid[row][marker + 2:] + [cell for r in screen.grid[row + 1:lower] for cell in r]
    raw = ''.join(ch for ch, _ in cells).rstrip()
    if screen.cur_r == row and screen.cur_c == marker + 2 and not screen.pending_wrap:
        # Blank cells or the observed dim suggestion are the only accepted empty state.
        if not raw:
            return ''
        if re.fullmatch(r'Try ".*"', raw) and all(ch.isspace() or _note_dim(code) for ch, code in cells):
            return ''
    return raw or None


def _note_width(screen, frame):
    if frame is None:
        return None
    upper = ''.join(ch for ch, _ in screen.grid[frame[0] - 1])
    return len(upper.rstrip()) - (frame[1] + 2)


def note_width(pt):
    """Usable single-line width, or None for ambiguous and attach panes."""
    with pt.lock:
        if pt.attach_short or (pt.fg or {}).get('attach_short'):
            return None
        return _note_width(pt.screen, _note_box_frame(pt.screen))


def note_line_typeable(line, width):
    return width is not None and bool(line) and len(line) < width and all(' ' <= ch <= '~' for ch in line)


def _note_line_fits(screen, line, frame):
    return note_line_typeable(line, _note_width(screen, frame))


def _note_box_matches(screen, line):
    """Prove exactly this note is present at the cursor before sending Enter."""
    frame = _note_box_frame(screen)
    if not _note_line_fits(screen, line, frame):
        return False
    row, marker, lower = frame
    end = marker + 2 + len(line)
    if (screen.pending_wrap or screen.cur_r != row or screen.cur_c != end
            or any(not ch.isspace() for cells in screen.grid[row + 1:lower] for ch, _ in cells)):
        return False
    cells = screen.grid[row][marker + 2:]
    return (''.join(ch for ch, _ in cells[:len(line)]) == line
            and all(not _note_dim(code) for _, code in cells[:len(line)])
            and all(ch.isspace() for ch, _ in cells[len(line):]))


def _body_rows_version(pt):
    """`pt.screen.row_v`, minus a bottom band, as a tuple -- the quiescence signal
    `_wait_for_quiescence` and `inject()`'s post-CR submitted check compare across polls instead
    of `Pty.last_output`/`Screen.v`, so a footer redraw confined to that band can neither keep
    the terminal from looking quiet nor fake a submitted Enter.

    The band is `max(INJECT_IGNORE_BOTTOM_ROWS, _footer_anchor_band(pt.screen))` -- the fixed
    floor, widened to reach Claude's own input-box rule when `_footer_anchor_band` can find one
    on screen right now (a taller-than-usual footer -- wrapped status line, queued messages, a
    compact warning -- pushes that rule further up than the floor covers, and without the widening
    those rows would land back in "body" and reintroduce the starved-quiescence bug). No anchor
    found -> the floor alone, unchanged from before.

    Read under `pt.lock` -- the same lock `_reader()` holds while `feed()` mutates
    `pt.screen`/`row_v` (see `Pty.lock`'s own comment) -- so this can never read a half-updated
    row_v mid-`feed()`, and `_footer_anchor_band`'s read of `screen.grid` is consistent with it.

    When the live row count is at or below the band, ignoring it would ignore the whole screen,
    so it falls back to using every row instead. A resize changes `len(row_v)` itself, which
    changes the length of the tuple this returns -- already "a change" to any caller diffing two
    of these, with no special-casing needed.

    Callers must not call this against a `pt` whose `screen` is None (`_wait_for_quiescence`
    falls back to `last_output` in that case instead)."""
    with pt.lock:
        row_v = pt.screen.row_v
        band = INJECT_IGNORE_BOTTOM_ROWS
        anchor_band = _footer_anchor_band(pt.screen)
        if anchor_band is not None and anchor_band > band:
            band = anchor_band
        body = max(1, len(row_v) - band)
        return tuple(row_v[:body])


def _note_box_snapshot(screen):
    frame = _note_box_frame(screen)
    if frame is None:
        return None
    row, _, lower = frame
    return (tuple(tuple(screen.grid[r]) for r in range(row - 1, lower + 1)),
            screen.cur_r, screen.cur_c, screen.pending_wrap)


def input_snapshot(pt):
    """Capture the input counter, stable body, box and pane generation for two sweeps."""
    with _LOCK:
        body = _body_rows_version(pt) if pt.screen is not None else None
        with pt.lock:
            box = _note_box_snapshot(pt.screen)
        return pt.input_seq, body, pt.write_gen, box

def type_note(pt, sid: str, line: str, snap: tuple, mark, unmark, guard=None) -> dict:
    """Type a pre-prefixed queued line into its verified idle pane, never clearing it.

    `sent` means a text write was attempted, including a failed or partial write;
    the caller must not automatically retry it. Callbacks take the notes flock
    outside input_lock, before the first write or after a completely unsent attempt.
    """
    if not mark():
        return {"sent": False, "submitted": False, "reason": "claim lost"}
    sent = False
    locked = False
    fd = -1
    try:
        if not pt.input_lock.acquire(timeout=INPUT_LOCK_WAIT):
            return {"sent": False, "submitted": False, "reason": "terminal busy"}
        locked = True
        with _LOCK:
            if pt.done or pt.closing or not _pty_owned(pt, sid) or pt.write_gen != snap[2]:
                return {"sent": False, "submitted": False, "reason": "terminal changed"}
            fd = _pin_fd(pt)
            gen = pt.write_gen
        if fd < 0:
            return {"sent": False, "submitted": False, "reason": "terminal changed"}
        if pt.input_seq != snap[0]:
            return {"sent": False, "submitted": False, "reason": "you typed in it"}
        if (None if pt.screen is None else _body_rows_version(pt)) != snap[1]:
            return {"sent": False, "submitted": False, "reason": "terminal output changed"}
        with pt.lock:
            box = _input_box_text(pt.screen)
            fits = _note_line_fits(pt.screen, line, _note_box_frame(pt.screen))
            if _note_box_snapshot(pt.screen) != snap[3]:
                return {"sent": False, "submitted": False, "reason": "input box changed"}
        if box is None:
            return {"sent": False, "submitted": False, "reason": "no input box on screen"}
        if box != "":
            return {"sent": False, "submitted": False, "reason": "draft in the input box"}
        if not fits:
            return {"sent": False, "submitted": False, "reason": "can't verify on screen — non-ASCII or longer than one line; delivered by the hook on wake, or copy it"}
        ident = _fg_claude_ident(fd)
        if ident is None:
            return {"sent": False, "submitted": False, "reason": "claude not in foreground"}
        if guard is not None and not guard(ident):
            return {"sent": False, "submitted": False, "reason": "session no longer idle or turn changed"}
        data = memoryview(_bracket_if_needed(line))
        pt.input_seq += 1
        while data:
            if not _note_target_ok(pt, fd, gen, ident):
                return {"sent": sent, "submitted": False, "reason": "terminal changed mid-note" if sent else "terminal changed"}
            sent = True  # an attempted write may have produced bytes even if it raises
            try:
                count = os.write(fd, data)
            except OSError:
                return {"sent": True, "submitted": False, "reason": "write failed"}
            if count <= 0:
                return {"sent": True, "submitted": False, "reason": "write failed"}
            data = data[count:]
        time.sleep(INJECT_KEY_GAP)
        for _ in range(INJECT_RESEND_MAX_ATTEMPTS):
            before = _body_rows_version(pt)
            with pt.lock:
                matches = _note_box_matches(pt.screen, line)
            if not matches:
                return {"sent": sent, "submitted": False, "reason": "terminal changed mid-note"}
            if not _note_target_ok(pt, fd, gen, ident):
                try:
                    gone = not _claude_alive_in(ident[1], ident[0]) or os.tcgetpgrp(fd) != ident[0]
                except OSError:
                    gone = True
                if gone:
                    with pt.lock:
                        pt.add_notice("[bob] note: Claude exited while a queued note was being typed -- the terminal's line may hold its text; clear it before pressing Enter")
                return {"sent": sent, "submitted": False, "reason": "terminal changed mid-note"}
            try:
                if os.write(fd, b"\r") != 1:
                    return {"sent": sent, "submitted": False, "reason": "write failed"}
            except OSError:
                return {"sent": sent, "submitted": False, "reason": "write failed"}
            time.sleep(INJECT_RESEND_DELAY)
            with pt.lock:
                box = _input_box_text(pt.screen)
            if _body_rows_version(pt) != before or box == "":
                return {"sent": sent, "submitted": True, "reason": None}
        return {"sent": sent, "submitted": False, "reason": "submission not confirmed"}
    finally:
        if fd >= 0:
            with _LOCK:
                _unpin_fd(pt, fd)
        if locked:
            if sent:
                pt.touch()
            pt.input_lock.release()
        if not sent:
            unmark()


def _wait_for_quiescence(pt, quiet_since=None):
    """Block the calling (HTTP handler) thread until `pt` has been silent for
    `INJECT_QUIET_WINDOW` seconds, AT LEAST `INJECT_MIN_WAIT` seconds have elapsed since this
    call started (see that constant's own comment), and no more than `INJECT_MAX_WAIT` seconds
    total have elapsed.

    Returns True once quiet, False on timeout. Bounded strictly by `INJECT_MAX_WAIT` on every
    path -- this is the one thing standing between `inject()` and hanging the HTTP handler thread
    against a PTY that never stops producing output; the WORST CASE wall-clock time this function
    can consume is `INJECT_MAX_WAIT` (plus at most one `INJECT_POLL_INTERVAL` of overshoot).

    The idle clock resets on a `_body_rows_version(pt)` CHANGE, not on every `pt.last_output`
    byte -- a footer confined to the bottom `INJECT_IGNORE_BOTTOM_ROWS` rows (Claude's status
    line redrawing faster than `INJECT_QUIET_WINDOW`) never resets it, while real transcript
    output above that band still does. `pt.screen is None` (no Screen at all for this pty) falls
    back to the original `pt.last_output`-based check, since there is no `row_v` to diff.

    Reads the `INJECT_*` constants BY NAME on every iteration (not as bound default arguments) so
    a caller -- production code choosing to retune them, or a test monkeypatching
    `term_vt.INJECT_QUIET_WINDOW` etc. -- sees the effect immediately, exactly like `_reader`'s
    own late-bound read of `config.TERM_IDLE_TTL_MIN`.

    `quiet_since` (optional, Screen branch only) seeds the idle clock with the time the shell
    last produced output (`pt.last_output`) instead of call time, so an already-idle shell does
    not wait a fresh `INJECT_QUIET_WINDOW`; `INJECT_MIN_WAIT` still floors the wait.
    """
    start = time.time()
    deadline = start + INJECT_MAX_WAIT
    has_screen = pt.screen is not None
    last_change = start if quiet_since is None else min(start, quiet_since)
    last_version = _body_rows_version(pt) if has_screen else None
    while True:
        now = time.time()
        if has_screen:
            version = _body_rows_version(pt)
            if version != last_version:
                last_version = version
                last_change = now
            idle = now - last_change
        else:
            idle = now - pt.last_output
        elapsed = now - start
        if idle >= INJECT_QUIET_WINDOW and elapsed >= INJECT_MIN_WAIT:
            return True
        if now >= deadline:
            return False
        time.sleep(INJECT_POLL_INTERVAL)


def _inject_write(pt, data):
    """Write to the fd pinned by _inject_guard; refuse a retired or replaced pane."""
    fd = getattr(pt, "_inject_fd", -1)
    with _LOCK:
        if fd < 0 or pt.fd != fd or pt.closing or pt.write_gen != getattr(pt, '_inject_gen', None):
            return False
    try:
        remaining = memoryview(data)
        while remaining:
            n = os.write(fd, remaining)
            if n <= 0:
                return False
            remaining = remaining[n:]
        return True
    except OSError:
        return False


def _bracket_if_needed(text):
    """`text` -> UTF-8 bytes, wrapped in DEC bracketed-paste markers when `INJECT_BRACKET_LEN_
    THRESHOLD` or a newline says a plain literal write risks being misread mid-stream (see that
    constant's own comment). Never includes the submitting CR -- that is always its own write."""
    payload = text.encode("utf-8")
    if "\n" in text or "\r" in text or len(text) >= INJECT_BRACKET_LEN_THRESHOLD:
        return b"\x1b[200~" + payload + b"\x1b[201~"
    return payload


def inject(handler, parsed, body):
    """POST /api/term/inject {tty, text, submit=true, clear_first=false}
        -> {"ok": true, "quiescent": bool, "cr_attempts": int, "submitted": bool}
        or {"ok": false, "reason": str}                                     (never a 5xx/4xx for
                                                                              "the wait timed out")

    **Read this before treating this as anything more than a macro.** This route does not talk
    to `claude`, does not know what a "model" is, and does not parse or validate `text` in any
    way -- it types `text` (then, unless `submit` is false, a CR) into whatever process happens to
    be attached to `tty` right now, exactly as `keys()` above would if a human typed it at the
    keyboard. If that process is `claude`, `/model sonnet` + Enter does what you'd expect. If it
    is a plain shell (`mode="cwd"`), the exact same bytes land at the shell prompt as literal
    input -- `/model sonnet` becomes "run the file /model with argument sonnet", not a slash
    command, because there IS no slash-command concept here, only a PTY that doesn't know or care
    what's reading its stdin. This route grants NO new capability over `keys()`, which already
    writes arbitrary bytes to the same fd with no allowlist and no interpretation (see the module
    docstring's "unrestricted shell" section) -- it is a more reliable way to use that existing
    surface, not a new one, and `term_gate.guard()` is the same and only perimeter either way.

    What "more reliable" buys you, and why each piece is a heuristic that can misfire:

    1. **Waits for quiescence first** (`_wait_for_quiescence`, bounded by `INJECT_MAX_WAIT` --
       see that constant for the worst-case wait). A TUI that is still booting or mid-redraw
       swallows input arriving while it's rebuilding its own idea of the screen; naively writing
       straight through `keys()` at the wrong instant is exactly the failure this exists to avoid.
       MISFIRE: a program that legitimately never stops producing output (a live log tail) never
       looks quiet, so this always times out against it -- `inject()` is the wrong tool for that
       target, not a bug in the wait.
    2. **Text, then CR as a separate `os.write`** -- not concatenated into one write. Reproduces
       the reference implementation's finding that some TUIs process a combined "text\\r" write
       differently (worse) than the same bytes arriving as two reads.
    3. **Resends CR up to `INJECT_RESEND_MAX_ATTEMPTS` times** if the screen's body-rows version
       (`_body_rows_version` -- everything but the bottom `INJECT_IGNORE_BOTTOM_ROWS` footer rows,
       so a footer redraw alone can't fake a submit) hasn't moved `INJECT_RESEND_DELAY` seconds
       after a CR -- Claude's TUI is known to sometimes eat the first Enter. MISFIRE, both
       directions: (a) a command that legitimately
       produces NO visible output (e.g. a cleared/blank response) looks identical to a swallowed
       Enter, so this can resend CR into an already-submitted line and doubly-execute it; (b) a
       command that's simply slow to respond (past `INJECT_RESEND_DELAY` but before it draws
       anything) reads the same way. This is a heuristic inferred from observed behaviour, not a
       protocol-level acknowledgement that the line was received -- treat `"submitted": false` in
       the response as "we couldn't confirm it", not as "it definitely failed".

    `clear_first` (optional, default false) sends Ctrl+E (`\\x05`, end-of-line) then Ctrl+U
    (`\\x15`, kill-to-start-of-line) before the text, so a half-typed draft already sitting at the
    prompt does not get interleaved with the injected command instead of replaced by it. Only
    useful against a line editor that binds those two keys the usual (readline-ish) way; a program
    that doesn't will see two literal control bytes land in its input instead.

    Long or multi-line `text` is wrapped in bracketed-paste markers automatically -- see
    `_bracket_if_needed`/`INJECT_BRACKET_LEN_THRESHOLD` -- so a multi-line body's embedded
    newlines are not each individually mistaken for a submitting Enter by a line-oriented editor.
    """
    if not term_gate.guard(handler):
        return
    if not isinstance(body, dict):
        return handler._json({"error": "bad body: expected a JSON object"}, 400)
    tid = body.get("tty") or ""
    sid = _req_session(body)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    text = body.get("text")
    if not isinstance(text, str) or text == "":
        return handler._json({"error": "text required"}, 400)
    submit = bool(body.get("submit", True))
    clear_first = bool(body.get("clear_first", False))
    require_claude = bool(body.get("require_claude", False))   # model/effort senders: never type a slash command into a bare shell
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        owned = pt is None or _pty_owned(pt, sid)
    if pt is None or pt.done:
        return handler._json({"error": "no such terminal"}, 404)
    if not owned:
        return _mismatch(handler, tid)

    pt.touch()
    if not _wait_for_quiescence(pt):
        return handler._json({"ok": False, "reason": "terminal never went quiet"})
    with _inject_guard(pt) as fd:
        if fd < 0:
            return handler._json({"ok": False, "reason": "write failed"})
        with _LOCK:      # the foreground may have changed hands during the wait
            still = _pty_owned(pt, sid)
        if not still:
            return _mismatch(handler, tid)
        if require_claude and not _foreground_is_claude(fd):
            return handler._json({"ok": False, "reason": "claude not in foreground"})
        if body.get("guard_draft") is True:
            with pt.lock:
                draft = _input_box_text(pt.screen)
            if draft is None:
                return handler._json({"ok": False, "reason": "no input box on screen"})
            if draft:
                return handler._json({"ok": False, "draft": draft})

        if clear_first:
            if not _inject_write(pt, b"\x05"):                    # Ctrl+E: end of line
                return handler._json({"ok": False, "reason": "write failed"})
            time.sleep(INJECT_KEY_GAP)
            if not _inject_write(pt, b"\x15"):                    # Ctrl+U: kill to start of line
                return handler._json({"ok": False, "reason": "write failed"})
            time.sleep(INJECT_KEY_GAP)

        if not _inject_write(pt, _bracket_if_needed(text)):
            return handler._json({"ok": False, "reason": "write failed"})

        cr_attempts = 0
        submitted = not submit                # no CR requested -> nothing to confirm
        if submit:
            time.sleep(INJECT_KEY_GAP)
            for _ in range(INJECT_RESEND_MAX_ATTEMPTS):
                v_before = _body_rows_version(pt)
                if not _inject_write(pt, b"\r"):
                    return handler._json({"ok": False, "reason": "write failed"})
                cr_attempts += 1
                time.sleep(INJECT_RESEND_DELAY)
                v_after = _body_rows_version(pt)
                if v_after != v_before:
                    submitted = True
                    break

    pt.touch()
    handler._json({"ok": True, "quiescent": True, "cr_attempts": cr_attempts, "submitted": submitted})


# ============================================================================================
# The BOB_TERM_RENDERER switch -- a raw-byte path for xterm.js, alongside term_vt.Screen.
#
# THIS IS A DELIBERATE, KNOWING EXCEPTION TO conventions rule 4 ("a capability must hold for
# every provider / land it on the shared seam, never two parallel implementations"). It does not
# apply here because the two things below are not two implementations of ONE capability -- they
# are two RENDERERS the user explicitly asked to keep BOTH of, switchable, after hitting
# rendering-fidelity problems with the hand-written Screen/JS painter above and wanting the
# battle-tested xterm.js (already used in another project of the user's) as an alternative, not
# a replacement. `screen_stream()` above serves term_vt.Screen's PARSED rows; `raw_stream()`
# below serves the SAME PTY's RAW bytes, undecoded, straight from the tee `_reader()` performs
# into `Pty.raw_queues` (see that field's own comment) -- so xterm.js's own VT100 engine, not
# Screen, does the interpreting. Both read the SAME `Pty` from the SAME `PTYS` table, share the
# SAME viewer-refcount/`_STREAMS` accounting and the SAME `term_gate.guard()` perimeter -- the
# only thing duplicated is the row-vs-byte INTERPRETATION, not the session/PTY plumbing.
#
# The switch is `config.TERM_RENDERER` (env `BOB_TERM_RENDERER=grid|xterm`, default "xterm" --
# see config.py's own comment on that constant). It is resolved ONCE, server-side, at read time
# here -- `open_pty()` above hands it to the client in its response (`renderer` key) and
# `renderer_info()` just below serves it standalone (for a reconnecting `?tty=` tab, which never
# calls `open_pty()` again) -- so the CLIENT NEVER DECIDES which renderer to build; it only reads
# what the server already chose (conventions rule 5). ext_vt.js's `openVT()`/`bootStandalone()`
# are the two places that branch on it.
# ============================================================================================

def renderer_info(handler, parsed):
    """GET /api/term/renderer -> {"renderer": "grid"|"xterm"}.

    The one other place (besides `open_pty()`'s response) the client learns which renderer to
    build -- needed because a reconnecting standalone `?tty=` tab (bootStandalone() in ext_vt.js)
    attaches to an EXISTING tty without ever calling `open_pty()` again, so it has no other way to
    learn the server's choice short of guessing.
    """
    if not term_gate.guard(handler):
        return
    handler._json({"renderer": config.TERM_RENDERER})


def raw_stream(handler, parsed):
    """GET /api/term/raw?tty=<id> -> SSE of base64-encoded RAW PTY output bytes, one connection
    per viewer -- the xterm.js counterpart to `screen_stream()` above. Same guard, same `PTYS`
    lookup, same `_STREAMS`/`MAX_STREAMS` cap and the same per-`Pty` `viewers` refcount as
    `screen_stream()` -- a raw viewer and a grid viewer draw from the exact same shared budget,
    because both pin the same kind of resource (an SSE connection, a ThreadingHTTPServer thread).

    Wire format: `data: <base64>\\n\\n`, one chunk per frame, in the exact order `_reader()` read
    them off the pty -- xterm.js's `Terminal.write()` accepts the decoded bytes directly and does
    its own VT100 interpretation, so unlike `screen_stream()` there is no JSON envelope and no
    `since`/versioning concept here at all: this is a plain byte tee, not a diffed snapshot.

    Every subscription starts with a named size event and an atomic serialized screen bootstrap,
    including up to RAW_BOOT_SCROLLBACK history rows. Subsequent frames contain live bytes.

    NOTICES: `Pty.notices` (see `_feed_note()`/
    `Pty.add_notice`) is retained independently of the raw byte tee, so `_raw_stream_body()` below
    also walks that queue on every loop tick and replays any entry a given viewer has not yet
    seen -- including one that fired before this viewer ever attached -- as a named
    `event: notice\\ndata: <json>\\n\\n` SSE frame on this SAME connection (no second route, no
    second EventSource, no new server state; see that function's own docstring for the mechanism
    and why the event must be NAMED, never a bare `data:` frame). This closes what used to be a
    standing gap for the xterm renderer: a viewer that attaches or reconnects after a notice fired
    now sees it, exactly like the grid renderer's `notices` field already provides via
    `_screen_stream_body()`.
    """
    global _STREAMS
    if not term_gate.guard(handler):
        return
    from urllib.parse import parse_qs
    tid = parse_qs(parsed.query).get("tty", [""])[0]
    sid = _req_session(parsed=parsed)
    if sid is None:
        return handler._json({"error": "session required"}, 400)
    q = queue.Queue(maxsize=RAW_QUEUE_MAXLEN)
    with _LOCK:
        _reap()
        pt = PTYS.get(tid)
        mismatch = pt is not None and not _pty_owned(pt, sid)
        busy = pt is not None and _STREAMS >= MAX_STREAMS
        if pt is not None and not busy and not mismatch:
            _STREAMS += 1
            pt.viewers += 1
    if pt is None:                                       # returns fast, holds no thread
        return handler._json({"error": "no such terminal", "tty": tid}, 404)
    if mismatch:
        return _mismatch(handler, tid)
    if busy:
        return handler._json({"error": "too many open screen streams (max %d)" % MAX_STREAMS}, 429)
    with pt.lock:
        if pt.screen is not None:
            q.put_nowait(("size", pt.screen.cols, pt.screen.rows))
            try:
                boot = pt.screen.serialize(scrollback=RAW_BOOT_SCROLLBACK)
            except Exception:
                boot = b""  # Retain the old live-only behavior if serialization fails.
            if boot:
                q.put_nowait(boot)
        pt.raw_queues.append(q)
    try:
        _raw_stream_body(handler, pt, q)
    finally:
        with pt.lock:
            if q in pt.raw_queues:
                pt.raw_queues.remove(q)
        with _LOCK:
            _STREAMS -= 1
            pt.viewers -= 1


def _raw_stream_body(handler, pt, q):
    """The SSE loop for one `raw_stream()` viewer. Blocks on its own `queue.Queue` (fed by
    `_reader()`'s tee, see `Pty.raw_queues`) rather than polling `Screen` like
    `_screen_stream_body()` does -- there is no shared version counter to diff against here, just
    bytes and named `size` events arriving in order. The first size precedes the bootstrap bytes.
    Mirrors that function's peer-gone check and 10s ping heartbeat.

    Also delivers/replays `Pty.notices` as named `event: notice\\ndata: <json>\\n\\n` frames on
    this SAME connection -- no new route, no second `EventSource` (a second one would double-count
    `pt.viewers`, whose leak was a real bug here before), no new timer, no new server state. This
    MUST be a named event, never folded into a bare `data:` frame: the client's default
    `onmessage` handler runs every unnamed frame through `_b64ToBytes()` and writes the result
    straight into xterm.js as terminal bytes, so a JSON notice sent unnamed would render as
    garbage on screen. A named event is inert to a plain `onmessage` listener and requires its own
    `addEventListener("notice", ...)` to be seen at all -- exactly the precedent `term_run.stream`
    already sets with its own `event: end` frame (see `bob/term_run.py`'s `stream()`),
    consumed the same way by `ext_run.js`'s `addEventListener("end", ...)` alongside its
    `onmessage`.

    Per-viewer delivery cursor `since_notice` mirrors `_screen_stream_body()`'s own local of the
    same name for the identical reason: `seq` is monotonic and never reused (`Pty.add_notice`), so
    each independently-attached raw viewer tracks its own position into `pt.notices` and one
    viewer consuming a notice can never starve another.

    Checked BEFORE the `pt.done` branch below, deliberately: a viewer attaching to an
    already-finished pty sees an immediately-empty byte queue, and returning on that alone (the
    ORIGINAL bug this guards against) would exit before ever giving a still-unreplayed notice a
    chance to go out -- a finished pty with queued notices must still replay them.

    The `pt._notice_seq` read that gates the `with pt.lock` block below is deliberately UNLOCKED --
    a plain, cheap int comparison safe to make every 0.2s tick even while the child is silent (and
    exactly the informal "no lock needed for a monotonic single-writer int" style `last_output`
    already uses elsewhere in this file). `_raw_stream_body()` otherwise never takes `pt.lock` at
    all; when the child is chatty, `q.get()` above returns instantly and this loop spins hot, so
    taking the lock unconditionally on every iteration would put new, frequent lock traffic on a
    path that would then contend with `_reader()`'s own `feed()` -- only take it, to build the
    actual pending list, once the cheap peek says there is something new to send.
    """
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
    except (BrokenPipeError, ConnectionResetError):
        return
    since_notice = 0    # this viewer's own delivery position into pt.notices -- 0 is safe as
                         # "nothing delivered yet" because Pty.add_notice's seq starts at 1 and
                         # only ever increases (mirrors _screen_stream_body()'s own local).
    quiet = time.time()
    while True:
        try:
            data = q.get(timeout=0.2)
        except queue.Empty:
            data = None
        if data:
            if isinstance(data, tuple) and data[0] == "size":
                frame = "event: size\ndata: %s\n\n" % json.dumps({"cols": data[1], "rows": data[2]})
            else:
                frame = "data: %s\n\n" % base64.b64encode(data).decode("ascii")
            if not _write(handler, frame):
                return
            quiet = time.time()
        if pt._notice_seq > since_notice:      # cheap unlocked peek -- see docstring's lock note
            with pt.lock:
                pending = [n for n in pt.notices if n["seq"] > since_notice]
            for n in pending:
                since_notice = n["seq"]
                if not _write(handler, "event: notice\ndata: %s\n\n" % json.dumps(n)):
                    return
            quiet = time.time()
        if not data and pt.done:                # nothing left queued and the pty is gone -- but
                                                  # only after the notice check above (trap 1)
            return
        if _peer_gone(handler):                           # instant: the tab closed
            return
        if time.time() - quiet > 10:                      # heartbeat: keeps proxies from idling us
            quiet = time.time()
            if not _write(handler, ": ping\n\n"):
                return


# ---- vendored static assets (xterm.js, mermaid.js) --------------------------------------------
# Served as plain files, NOT inlined into the baked page (unlike ext_vt.js/css -- see page.py's
# read_ext()): xterm.js alone is ~480KB minified, mermaid.min.js ~3.4MB. Even though the default
# terminal renderer is "xterm" (config.TERM_RENDERER), lazy-loading these assets ensures users who
# never open a terminal / never view a diagram don't pay for them. ext_vt.js's
# `_loadXtermAssets()` and app.js's `_loadMermaidAssets()` each fetch their own asset lazily,
# exactly once, only the first time the feature that needs it actually activates (see conventions
# rule 2 for lazy loading as the binding invariant for vendored front-end assets).
# Gated by the SAME `_authok()` every other non-`/api` path already goes through in
# `Handler.do_GET` (see server.py) -- no separate check needed here.
_VENDOR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "vendor")
_VENDOR_FILES = {
    "/vendor/xterm.js": ("xterm.js", "application/javascript; charset=utf-8"),
    "/vendor/xterm.css": ("xterm.css", "text/css; charset=utf-8"),
    "/vendor/addon-fit.js": ("addon-fit.js", "application/javascript; charset=utf-8"),
    # mermaid.js (~3.4MB minified) -- same lazy-load-only story as xterm.js above, but
    # for diagram rendering (app.js's renderMermaid()/_loadMermaidAssets(), called from
    # both the classic SPA and ext_cr_detail.js's Control Room narration timeline). Never
    # fetched unless a diagram actually renders.
    "/vendor/mermaid.min.js": ("mermaid.min.js", "application/javascript; charset=utf-8"),
}


def _serve_vendor(handler, parsed, fname, ctype):
    path = os.path.join(_VENDOR_DIR, fname)
    try:
        with open(path, "rb") as fh:
            body = fh.read()
    except OSError:
        handler.send_error(404)
        return
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        # These are pinned, vendored, version-named-in-the-header-comment files that never change
        # under a running server -- safe to cache hard, unlike "/" (see server.py's no-store
        # comment on why THAT must never be cached).
        handler.send_header("Cache-Control", "public, max-age=31536000, immutable")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass


server.EXTRA_POST["/api/term/pty"] = open_pty
server.EXTRA_POST["/api/term/keys"] = keys
server.EXTRA_POST["/api/term/resize"] = resize_pty
server.EXTRA_POST["/api/term/inject"] = inject
server.EXTRA_POST["/api/term/close"] = close_pty
server.EXTRA_GET["/api/term/attached"] = attached
server.EXTRA_GET["/api/term/screen"] = screen_stream
server.EXTRA_GET["/api/term/scrollback"] = term_scrollback
server.EXTRA_GET["/api/term/renderer"] = renderer_info
server.EXTRA_GET["/api/term/raw"] = raw_stream
server.EXTRA_GET["/api/term/cwds"] = term_cwds
server.EXTRA_GET["/api/term/list"] = term_list
for _path, (_fname, _ctype) in _VENDOR_FILES.items():
    server.EXTRA_GET[_path] = (lambda h, p, fn=_fname, ct=_ctype: _serve_vendor(h, p, fn, ct))

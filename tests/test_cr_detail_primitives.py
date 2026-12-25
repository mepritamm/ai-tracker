"""Finding #8 — Control Room session detail must build its controls on the
shared UI primitives (UI.button / UI.seg / UI.chip), not hand-rolled crd-*
markup, and must not carry the dark solid-button inversion that made the
detail disagree with the board.

Red before the fix: ext_cr_detail.js hand-builds crd-btn / crd-iconbtn /
crd-seg / crd-note-chip / crd-pill-state / crd-statchip controls and
ext_cr_detail.css has `[data-theme="dark"] .cr .crd-btn-solid`.
"""
import os
import re
import unittest

_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "aitracker", "web")


def _read(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as fh:
        return fh.read()


# The one empty state-pill mount test_mcp_chip.py pins by exact source string.
# It is a mount point (paintStatePill fills it), not a hand-built control.
_PINNED_MOUNTS = (
    '<span class="crd-pill crd-pill-state"></span>',
)

# A literal tag whose class attribute carries one of the six legacy control
# families. Inner spans (crd-statchip-label/-val, crd-seg-elapsed, …) are not
# controls and are excluded by the (?!-\\w) guard.
_HAND_BUILT = re.compile(
    r'''<(?:button|span)\b[^>]*\bclass\s*=\s*["'][^"']*?\b'''
    r'''crd-(?:btn|iconbtn|seg|note-chip|pill-state|statchip)(?![-\w])'''
)


class TestDetailControlsUseSharedPrimitives(unittest.TestCase):
    def setUp(self):
        self.js = _read("ext_cr_detail.js")
        self.css = _read("ext_cr_detail.css")

    def test_no_hand_built_legacy_controls_outside_pinned_mounts(self):
        src = self.js
        for pinned in _PINNED_MOUNTS:
            src = src.replace(pinned, "")
        found = _HAND_BUILT.findall(src)
        self.assertEqual(found, [], "hand-built crd-* controls remain: %r" % (found,))

    def test_detail_delegates_to_shared_primitives(self):
        for primitive in ("UI.button", "UI.seg", "UI.chip"):
            self.assertIn(primitive, self.js)

    def test_stat_chip_builder_uses_ui_chip(self):
        m = re.search(r"function statChip\(.*?\n  \}", self.js, re.S)
        self.assertIsNotNone(m, "statChip() not found")
        self.assertIn("UI.chip", m.group(0))

    def test_spine_segments_use_ui_seg(self):
        m = re.search(r"function renderSpine\(.*?\n  \}", self.js, re.S)
        self.assertIsNotNone(m, "renderSpine() not found")
        self.assertIn("UI.seg", m.group(0))

    def test_dark_solid_button_inversion_is_gone(self):
        css = re.sub(r"/\*.*?\*/", "", self.css, flags=re.S)
        self.assertNotRegex(
            css,
            r'(?:\[data-theme="dark"\]|\.is-dark)[^{]*\.crd-btn-solid',
            "the dark .crd-btn-solid inversion must be dropped so detail matches the board",
        )

    def test_solid_button_uses_the_board_accent_paint(self):
        m = re.search(r"\.cr \.crd-btn-solid\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(m, ".crd-btn-solid rule missing")
        self.assertIn("var(--accent)", m.group(1))
        self.assertNotIn("--fill-action", m.group(1))

    def test_no_new_hex_or_z_index_literals(self):
        self.assertNotRegex(self.css, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotRegex(self.css, r"z-index:\s*[0-9]+")

    def test_rail_control_hides_groups_and_writes_pref(self):
        """P2: the rail's segmented control (State|Evidence|Images) hides the two
        non-selected groups and writes the per-browser `cr.railTab` pref; a stored
        `images` on a session without images falls back to `state`; Expand all /
        Collapse all acts on the visible group only."""
        js = self.js
        # selectRailTab hides the non-selected groups and writes the pref.
        m = re.search(r"function selectRailTab\(.*?\n  \}", js, re.S)
        self.assertIsNotNone(m, "selectRailTab() not found")
        self.assertIn("g.hidden = g.getAttribute(\"data-rail-tab\") !== v", m.group(0))
        self.assertIn("writeRailTab(v)", m.group(0))
        # A stored `images` on a session without images falls back to `state`.
        self.assertIn('if (ui.railTab === "images" && !imagesN) selectRailTab(node, ui, "state")', js)
        # Expand all / Collapse all reads the selected tab, not a hard-coded column.
        m2 = re.search(r'case "expand-all":\s*case "collapse-all":\s*\{.*?\n        \}', js, re.S)
        self.assertIsNotNone(m2, "expand-all/collapse-all case not found")
        self.assertIn("ui.railTab", m2.group(0))
        self.assertIn("EVIDENCE_PANELS", m2.group(0))
        self.assertIn("STATE_PANELS", m2.group(0))


if __name__ == "__main__":
    unittest.main()

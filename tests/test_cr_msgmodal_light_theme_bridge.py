"""Regression test for the #msgmodal palette bridge removal (ext_cr_boot.css).

History: the control view's narration dialog is app.js's shared
openText()/#msgmodal — a SIBLING of #nextRoot, never its descendant — so it
sits outside `.tracker-next`. A dark bridge was added first, then a light
bridge, each carrying literal `var(--token, #hex)` fallbacks because #msgmodal
could not see the control-room tokens. W4 PP0 (palette parity) made classic and
Control Room resolve the SAME semantic tokens from the `:root` blocks, so the
dark bridge was deleted in W5/X2. The light bridge survived as a "defensive"
token-only bridge, but it re-pointed the shared dialog to different semantic
tokens in CR vs classic (subtitle `--text-muted` vs classic's `--text-faint`,
close hover `--fill-row-hover` vs `--line-default`, button hover
`--line-focus` vs `--accent`). It was deleted in the review fix wave: with one
semantic token set on `:root`, #msgmodal needs no view-scoped bridge at all.

What this file guards now: no #msgmodal/#diffmodal colour rule is scoped by
#nextRoot (or any other id), the dark clone stays gone, and the [hidden] rule
keeps the dialog toggle working.
"""
import os
import re
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
sys.path.insert(0, _ROOT)

_WEB = os.path.join(_ROOT, "aitracker", "web")


def _read_web_file(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as f:
        return f.read()


class TestMsgModalBridgeRemoved(unittest.TestCase):
    def setUp(self):
        self.css = _read_web_file("ext_cr_boot.css")

    def test_no_msgmodal_or_diffmodal_selector_is_scoped_by_another_id(self):
        """The hard constraint: no rule may re-point the shared dialog to a
        different token set in one view. #nextRoot-gated selectors are exactly
        how the deleted bridge diverged, so any non-[hidden] selector naming
        #msgmodal/#diffmodal fails."""
        selector_lines = re.findall(
            r"^([^\n{]*#(?:msgmodal|diffmodal)[^\n{]*)\{", self.css, re.MULTILINE)
        self.assertGreater(len(selector_lines), 0,
                           "no #msgmodal/#diffmodal selectors found at all")
        bad = []
        for raw in selector_lines:
            sel = raw.strip()
            if "[hidden]" in sel:
                continue
            bad.append(sel)
        self.assertEqual(
            bad, [],
            "found #msgmodal/#diffmodal selector(s) outside the [hidden] rule: %r" % bad,
        )

    def test_dark_token_clone_is_gone(self):
        # W5/X2 deleted the dark bridge: after PP0 the root dark semantic
        # tokens already paint #msgmodal correctly in the control view.
        self.assertNotIn("#nextRoot.is-dark", self.css)

    def test_nextroot_precedes_msgmodal_in_served_dom_order(self):
        from aitracker import page
        html = page.build_page()
        next_root_at = html.index("id=nextRoot")
        msgmodal_at = html.index("id=msgmodal")
        self.assertLess(next_root_at, msgmodal_at)


if __name__ == "__main__":
    unittest.main()

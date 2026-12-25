"""UI control-class contract for the control room (and plans surfaces).

The shared split button (`termSplit`, shared.js) adds only layout classes
(`tsplit-primary`, `tsplit-caret`); the button's APPEARANCE comes from the
caller's `primaryCls`/`caretCls`. A caller that invents a class name no CSS
defines therefore renders a native, unthemed <button> — exactly the "Resume"
defect the control-room Plans index shipped with (`cr-plans-resume-btn`, in the
markup but in no stylesheet). It passed the UI gate because every existing
assertion checked `UI.*` construction of the controls ext_plans.js builds
itself; the Resume split is a `termSplit` widget whose class contract was
never checked.

This pins the contract generically across the whole control room: it scans
every `termSplit(...)` call in `web/*.js` — the detail header, the board hero,
the terminal split, the classic launch bar and the Plans index's row/preview
Resume — and fails when any appearance token is not defined in the loaded CSS.
A UI.* primitive (`UI.button`/`UI.chip`/`UI.seg`) is always safe because its
`ui-*` class is defined in ui.css; a themed button class (`crd-btn`,
`cr-tile-action`, `mini`, …) is accepted because it is token-driven and
defined; only an invented name fails.
"""
import glob
import os
import re
import unittest

from tests import _websrc


def _css_classes():
    """Every class token defined as a class selector in the web CSS."""
    classes = set()
    for path in sorted(glob.glob(os.path.join(_websrc.WEB, "*.css"))):
        with open(path, encoding="utf-8") as fh:
            classes.update(re.findall(r"\.([A-Za-z][A-Za-z0-9_-]*)", fh.read()))
    return classes


def _split_appearance_tokens():
    """(source file, prop, token) for every primaryCls/caretCls token."""
    out = []
    for path in sorted(glob.glob(os.path.join(_websrc.WEB, "*.js"))):
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        for m in re.finditer(r"(primaryCls|caretCls)\s*:\s*['\"]([^'\"]*)['\"]", src):
            for tok in m.group(2).split():
                out.append((name, m.group(1), tok))
    return out


class SplitButtonClassContract(unittest.TestCase):
    def test_appearance_classes_are_defined_in_css(self):
        defined = _css_classes()
        # Sanity: the CSS we read is the real sheet (a class every view uses).
        self.assertIn("tsplit-primary", defined)
        self.assertIn("ui-btn", defined)
        missing = [
            "%s:%s %r" % (f, prop, tok)
            for (f, prop, tok) in _split_appearance_tokens()
            if tok not in defined
        ]
        self.assertEqual(
            missing, [],
            "split-button appearance class(es) with no CSS definition "
            "(would render a native <button>):\n  " + "\n  ".join(missing))

    def test_plans_resume_split_uses_the_control_room_button_class(self):
        # The Plans index's Resume split must pass the same themed button class
        # the detail header / Plan for review panel pass, never an invented one.
        src = _websrc.read("ext_plans.js")
        block = src[src.index("split = termSplit({"):]
        block = block[:block.index("});")]
        self.assertIn("primaryCls: 'crd-btn crd-btn-solid'", block)
        self.assertIn("caretCls: 'crd-btn crd-btn-solid'", block)
        self.assertNotIn("cr-plans-resume-btn", src)


if __name__ == "__main__":
    unittest.main()

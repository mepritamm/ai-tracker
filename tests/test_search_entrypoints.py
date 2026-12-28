"""Every "search everywhere" entry point goes through the shared UI.nav seam.

The typed results page (ext_search.js) is one implementation behind
UI.nav.open('search', ...). Each surface keeps its own inline search and adds
only the navigation call; none may reach into the page's private state (its
host id, mount flag, snippet builder or module globals), which would fork the
capability and drift from the shared page.

Source-level, same idiom as tests/test_cr_topsearch.py: read the web sources
through tests/_websrc.py so a moved function is found (or fails loudly).
"""
import os
import re
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
sys.path.insert(0, _ROOT)

from tests import _websrc  # noqa: E402


ENTRYPOINTS = (
    "renderTopSearch",
    "renderSessionsView",
    "searchEverywhere",
    "seeAllResults",
    "searchForm",
    "openSearchAll",
    "openSearchAllDetail",
)


class TestSearchEntrypoints(unittest.TestCase):
    def test_every_entrypoint_opens_the_shared_search_page(self):
        for name in ENTRYPOINTS:
            _filename, body = _websrc.find_def(name)
            self.assertIn("UI.nav.open('search'", body,
                          "%s must open the shared search page" % name)

    def test_no_entrypoint_reaches_into_the_search_module(self):
        # Comments may name ext_search.js; what is forbidden is a code
        # reference to its private state.
        forbidden = re.compile(r"\b(?:searchMounted|markedSnippet|HOST_ID|state\.hits|state\.q)\b")
        for name in ENTRYPOINTS:
            _filename, body = _websrc.find_def(name)
            hit = forbidden.search(body)
            self.assertIsNone(hit, "%s reaches into ext_search internals: %r"
                              % (name, hit.group(0) if hit else ""))

    def test_new_enter_handlers_are_ime_safe(self):
        for filename, marker in (
            ("ext_search.js", "els.input.addEventListener('keydown'"),
            ("ext_cr_detail.js", '".crd-search-input").addEventListener("keydown"'),
            ("ext_plans.js", "index.els.search.addEventListener('keydown'"),
            ("app.js", '$("q").addEventListener("keydown"'),
            ("app.js", '$("dq").addEventListener("keydown"'),
        ):
            src = _websrc.read(filename)
            at = src.index(marker)
            handler = src[at:at + 400]
            self.assertIn("isComposing", handler,
                          "%s handler %r must ignore IME composition" % (filename, marker))


if __name__ == "__main__":
    unittest.main()
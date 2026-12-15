#!/usr/bin/env python3
"""Regression tests + evals for tracker.py — the mandatory gate (run via `make check`).

Stdlib `unittest` only — no dependencies, matching the app's zero-dep rule. This is a
safety net so a change can't silently break an existing feature:

  * granular unit tests for the pure helpers (fast, they pinpoint the break);
  * end-to-end "evals" that parse a realistic fixture session and assert the WHOLE
    derived view (summary, counts, commands, tokens, git branch, provider routing);
  * the embedded `--selfcheck` run as one guarded smoke test, so its rich fixtures
    (background agents/shells, diffs, command output, search boilerplate) count too.

Run: `python3 -m unittest -q test_tracker`  (or `make check`).
"""
import json
import os
import tempfile
import unittest

import aitracker.config as _config
from aitracker import util as _util, store as _store, overview as _overview, registry as _registry
from aitracker.providers import claude as _claude, auggie as _auggie
from tests.test_selfcheck import _run as _selfcheck_fn


class TestAgentReportOverview(unittest.TestCase):
    def test_agent_report_does_not_replace_session_headline_or_now(self):
        own = {"t": "old", "text": "my own words"}
        report = {"t": "new", "text": "agent report", "from_agent": {"aid": "a"}}
        self.assertEqual(_overview.headline({"narrative": [report, own]}, "narration")["text"], "my own words")
        d = {"counts": {"commits": 0, "tests": 0, "tests_failed": 0, "errors": 0, "todos": 0}, "meta": {}}
        args = (d, [], [], [], [], [], [], [], [own, report], [], 999, None, None)
        self.assertIn("my own words", _overview.build_overview(*args)["now"])

    def test_running_agent_overview_uses_doing(self):
        d = {"counts": {"commits": 0, "tests": 0, "tests_failed": 0, "errors": 0, "todos": 0}, "meta": {}}
        args = (d, [], [], [], [], [], [], [], [],
                [{"running": True, "doing": {"label": "Edit · a.py"}, "last": "old"}], 0, None, None)
        self.assertIn("Edit · a.py", _overview.build_overview(*args)["now"])


class _Shim:
    """Adapter so main's tracker.* test body runs against the aitracker package.
    Reads resolve across the modules; writes to the overridable path globals
    (PROJECTS/AUGMENT_DIR/…) route to config, which every module reads live."""
    _mods = (_config, _util, _store, _overview, _registry, _claude, _auggie)

    def __getattr__(self, k):
        if k == "_selfcheck":
            return _selfcheck_fn
        for m in self._mods:
            if hasattr(m, k):
                return getattr(m, k)
        raise AttributeError(k)

    def __setattr__(self, k, v):
        setattr(_config, k, v)


tracker = _Shim()


# --- helpers: tracker keeps a few module-level globals (data paths + caches).
# Snapshot/restore them so tests that repoint them can't leak into each other. ---
_GLOBALS = ("PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS", "FLAGS_FILE", "TITLES_FILE", "TASKS_DIR")


def _snapshot():
    return {k: getattr(tracker, k) for k in _GLOBALS if hasattr(tracker, k)}


def _restore(snap):
    for k, v in snap.items():
        setattr(tracker, k, v)
    for cache in ("_AUGGIE_LIST_CACHE", "_META_CACHE"):
        if hasattr(tracker, cache):
            getattr(tracker, cache).clear()


class TestSelfcheckSmoke(unittest.TestCase):
    """The embedded --selfcheck must pass — it's the fixture-based eval the skills
    gate on. Running it here keeps its coverage (agents, shells, diffs, output,
    search) inside the suite. Guarded, since it repoints module globals."""

    def test_selfcheck_passes(self):
        snap = _snapshot()
        try:
            tracker._selfcheck()   # raises AssertionError on any regression
        finally:
            _restore(snap)


class TestCmdKind(unittest.TestCase):
    def test_classification(self):
        cases = {
            "git commit -m 'x'": "commit",
            "pytest -q tests/": "test",
            "npm test": "test",
            "pip install requests": "install",
            "make build": "build",
            "git status": "git",
            "ls -la /tmp": "cmd",
        }
        for cmd, kind in cases.items():
            self.assertEqual(tracker.cmd_kind(cmd), kind, cmd)


class TestShortTitle(unittest.TestCase):
    def test_strips_filler(self):
        self.assertEqual(tracker._short_title("Can you add a footer to the page"),
                         "Add a footer to the page")
        self.assertEqual(tracker._short_title("please fix the bug"), "Fix the bug")

    def test_truncates_long(self):
        self.assertTrue(tracker._short_title("word " * 40).endswith("…"))

    def test_empty(self):
        self.assertEqual(tracker._short_title(""), "")


class TestSearchHelpers(unittest.TestCase):
    def test_window_centers_and_ellipsizes(self):
        w = tracker._window("the quick brown fox jumps", "brown", pad=4)
        self.assertIn("brown", w)
        self.assertTrue(w.startswith("…") and w.endswith("…"))

    def test_boilerplate_is_excluded(self):
        data = "\n".join([
            json.dumps({"type": "user", "message": {"role": "user", "content": "fix the auth bug"}}),
            json.dumps({"type": "user", "message": {"role": "user",
                        "content": "<system-reminder>skills: xyztool-automation</system-reminder>"}}),
        ])
        cnt, snip, inq = tracker._match_content(data, "auth bug")
        self.assertGreaterEqual(cnt, 1)
        self.assertTrue(inq and "auth bug" in snip.lower())
        # a term living only inside the injected skill list must NOT match
        self.assertEqual(tracker._match_content(data, "xyztool-automation")[0], 0)


class TestGitBranch(unittest.TestCase):
    def test_normal_repo(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, ".git"))
        with open(os.path.join(d, ".git", "HEAD"), "w") as f:
            f.write("ref: refs/heads/feature/x\n")
        self.assertEqual(tracker._git_branch(d), "feature/x")

    def test_worktree(self):
        base = tempfile.mkdtemp()
        gitdir = os.path.join(base, "wt-gitdir")
        os.makedirs(gitdir)
        with open(os.path.join(gitdir, "HEAD"), "w") as f:
            f.write("ref: refs/heads/wt-branch\n")
        wt = tempfile.mkdtemp()
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write("gitdir: " + gitdir + "\n")
        self.assertEqual(tracker._git_branch(wt), "wt-branch")

    def test_missing_is_empty(self):
        self.assertEqual(tracker._git_branch("/no/such/dir"), "")
        self.assertEqual(tracker._git_branch(""), "")


class TestFlagsAndTitles(unittest.TestCase):
    def setUp(self):
        self.snap = _snapshot()
        tracker.FLAGS_FILE = tempfile.mktemp(suffix=".json")
        tracker.TITLES_FILE = tempfile.mktemp(suffix=".json")

    def tearDown(self):
        _restore(self.snap)

    def test_flags_roundtrip(self):
        self.assertEqual(tracker.load_flags(), [])          # missing file -> empty
        tracker.save_flags([{"id": 1, "note": "x", "resolved": False}])
        got = tracker.load_flags()
        self.assertEqual(got[0]["note"], "x")
        got[0]["resolved"] = True
        tracker.save_flags(got)
        self.assertTrue(tracker.load_flags()[0]["resolved"])

    def test_titles_roundtrip(self):
        self.assertEqual(tracker.load_titles(), {})
        tracker._save_json(tracker.TITLES_FILE, {"sess": "My Title"})
        self.assertEqual(tracker.load_titles()["sess"], "My Title")


class TestContextWindow(unittest.TestCase):
    """The shared `context_window(current, limit)` helper both providers call."""

    def test_both_known_computes_pct(self):
        self.assertEqual(tracker.context_window(110, 550), {"current": 110, "limit": 550, "pct": 20.0})

    def test_limit_unknown_no_pct(self):
        self.assertEqual(tracker.context_window(100, None), {"current": 100, "limit": None, "pct": None})

    def test_current_unknown_no_pct(self):
        self.assertEqual(tracker.context_window(None, 1000), {"current": None, "limit": 1000, "pct": None})

    def test_both_unknown(self):
        self.assertEqual(tracker.context_window(None, None), {"current": None, "limit": None, "pct": None})

    def test_zero_limit_does_not_divide_by_zero(self):
        # a malformed/zero limit must never raise or fabricate a percentage
        self.assertEqual(tracker.context_window(50, 0), {"current": 50, "limit": 0, "pct": None})

    def test_negative_limit_no_pct(self):
        self.assertEqual(tracker.context_window(50, -5), {"current": 50, "limit": -5, "pct": None})

    def test_rounds_to_one_decimal(self):
        self.assertEqual(tracker.context_window(1, 3)["pct"], 33.3)


class TestClaudeEval(unittest.TestCase):
    """End-to-end: a realistic Claude session -> the full derived view."""

    def test_parse_session_view(self):
        rows = [
            {"type": "user", "cwd": "/x/proj", "gitBranch": "main",
             "message": {"role": "user", "content": "build the thing"}},
            {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z",
             "message": {"usage": {"input_tokens": 100, "output_tokens": 20},
                         "content": [
                             {"type": "text", "text": "working on it"},
                             {"type": "tool_use", "name": "Write",
                              "input": {"file_path": "/x/proj/a.py", "content": "x\n"}},
                             {"type": "tool_use", "id": "b1", "name": "Bash",
                              "input": {"command": "git commit -m \"init\""}}]}},
        ]
        p = tempfile.mktemp(suffix=".jsonl")
        with open(p, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        d = tracker.parse_session(p)
        os.unlink(p)
        self.assertEqual(d["meta"]["cwd"], "/x/proj")
        self.assertEqual(d["meta"]["gitBranch"], "main")
        self.assertEqual(d["tokens"]["in"], 100)
        self.assertEqual(d["counts"]["created"], 1)
        self.assertEqual(d["commits"][0]["msg"], "init")
        self.assertEqual([r["text"] for r in d["requests"]], ["build the thing"])
        self.assertIn("working on it", [n["text"] for n in d["narrative"]])
        # current context occupancy, distinct from the cumulative `tokens` total; Claude's
        # transcript never states a window size -> limit/pct honestly None, not guessed.
        self.assertEqual(d["context"], {"current": 100, "limit": None, "pct": None})

    def test_context_current_is_the_latest_turn_not_a_sum(self):
        """Two usage blocks: `tokens.in` (cumulative) sums both; `context.current` (this
        turn's occupancy) reflects only the LATEST one — the two must diverge, or the
        capability collapsed back into a re-statement of `tokens`."""
        rows = [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z",
             "message": {"usage": {"input_tokens": 100, "output_tokens": 10}, "content": [
                 {"type": "text", "text": "first turn"}]}},
            {"type": "assistant", "timestamp": "2026-06-22T10:01:00Z",
             "message": {"usage": {"input_tokens": 40, "cache_read_input_tokens": 25,
                                    "output_tokens": 5}, "content": [
                 {"type": "text", "text": "second turn"}]}},
        ]
        p = tempfile.mktemp(suffix=".jsonl")
        with open(p, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        d = tracker.parse_session(p)
        os.unlink(p)
        self.assertEqual(d["tokens"]["in"], 165)               # 100 + (40+25) summed across both turns
        self.assertEqual(d["context"]["current"], 65)          # only the LATEST turn: 40+25
        self.assertIsNone(d["context"]["limit"])
        self.assertIsNone(d["context"]["pct"])

    def test_usage_counted_once_per_message_id(self):
        """Claude Code writes ONE assistant message as several JSONL lines (a line per content
        block), each repeating the message's whole usage block. tokens must count that message
        once — while every line's CONTENT (narration, commands) is still captured, so the dedup
        gates only the usage add and never skips the line."""
        usage = {"input_tokens": 10, "cache_read_input_tokens": 100,
                 "cache_creation_input_tokens": 5, "output_tokens": 7}
        base = {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z"}
        rows = [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            dict(base, message={"id": "msg_1", "role": "assistant", "usage": usage,
                                "content": [{"type": "thinking", "thinking": "hm"}]}),
            dict(base, message={"id": "msg_1", "role": "assistant", "usage": usage,
                                "content": [{"type": "text", "text": "running it"}]}),
            dict(base, message={"id": "msg_1", "role": "assistant", "usage": usage,
                                "content": [{"type": "tool_use", "id": "tb1", "name": "Bash",
                                             "input": {"command": "echo hi"}}]}),
        ]
        p = tempfile.mktemp(suffix=".jsonl")
        with open(p, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        d = tracker.parse_session(p)
        os.unlink(p)
        self.assertEqual(d["tokens"], {"in": 115, "out": 7})      # once, not 345 / 21
        self.assertIn("running it", [n["text"] for n in d["narrative"]])
        self.assertEqual([c["cmd"] for c in d["commands"]], ["echo hi"])
        self.assertEqual(d["heartbeat"]["total"]["out"], 7)       # the heartbeat dedups the same way

    def test_context_absent_when_no_usage_at_all(self):
        """No assistant `usage` block anywhere -> current stays None, not 0 (0 would lie:
        it would read as 'we know the session used zero tokens' instead of 'unknown')."""
        rows = [{"type": "user", "message": {"role": "user", "content": "go"}}]
        p = tempfile.mktemp(suffix=".jsonl")
        with open(p, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        d = tracker.parse_session(p)
        os.unlink(p)
        self.assertEqual(d["context"], {"current": None, "limit": None, "pct": None})


class TestAuggieEval(unittest.TestCase):
    """End-to-end: a realistic Auggie session -> parity with Claude's shape."""

    def setUp(self):
        self.snap = _snapshot()
        tracker.AUGMENT_DIR = tempfile.mkdtemp()
        tracker.AUGGIE_SESSIONS = os.path.join(tracker.AUGMENT_DIR, "sessions")
        os.makedirs(tracker.AUGGIE_SESSIONS)
        os.makedirs(os.path.join(tracker.AUGMENT_DIR, "task-storage", "tasks"))
        with open(os.path.join(tracker.AUGMENT_DIR, "settings.json"), "w") as f:
            json.dump({"indexingAllowDirs": ["/idx"]}, f)
        tracker._AUGGIE_LIST_CACHE.clear()
        with open(os.path.join(tracker.AUGGIE_SESSIONS, "s.json"), "w") as f:
            json.dump({"sessionId": "s", "modified": "2026-06-27T05:48:03Z",
                       "customTitle": "Do a thing",
                       "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z", "exchange": {
                           "request_message": "please do a thing",
                           "response_text": "doing it now",
                           "request_nodes": [{"ide_state_node": {"current_terminal": {
                               "current_working_directory": "/work/repo"}}}],
                           "response_nodes": [
                               {"token_usage": {"input_tokens": 5, "output_tokens": 7,
                                                "cache_read_input_tokens": 50}},
                               {"tool_use": {"tool_name": "launch-process",
                                             "input_json": {"command": "pytest -q"}}},
                               {"tool_use": {"tool_name": "view",
                                             "input_json": {"path": "x.py", "type": "file"}}}]}}]}, f)

    def tearDown(self):
        _restore(self.snap)

    def test_detail_parity(self):
        d = tracker.parse_auggie("s")
        self.assertEqual(d["meta"]["source"], "auggie")
        self.assertEqual(d["meta"]["cwd"], "/work/repo")            # real IDE cwd, not the fallback
        self.assertEqual(d["tokens"], {"in": 55, "out": 7})         # input + cache, like Claude
        self.assertEqual(len(d["commands"]), 1)                     # launch-process -> command
        self.assertEqual(d["counts"]["read"], 1)                    # view -> read
        self.assertEqual(d["counts"]["tests"], 1)                   # pytest classified
        self.assertEqual([r["text"] for r in d["requests"]], ["please do a thing"])
        self.assertIn("doing it now", [n["text"] for n in d["narrative"]])
        # this fixture's token_usage carries no max_context_tokens -> honestly None,
        # same rule as Claude: no limit stated in the logs, no fabricated denominator.
        self.assertEqual(d["context"], {"current": 55, "limit": None, "pct": None})

    def test_context_limit_derived_when_stated(self):
        """Unlike Claude, Auggie's real token_usage blocks DO carry max_context_tokens
        (confirmed against ~/.augment/sessions/*.json) -> a genuine limit/pct, not None.
        Two response_nodes prove `current` tracks the LATEST block, not a sum."""
        with open(os.path.join(tracker.AUGGIE_SESSIONS, "s2.json"), "w") as f:
            json.dump({"sessionId": "s2", "modified": "2026-06-27T05:48:03Z",
                       "customTitle": "Ctx test",
                       "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z", "exchange": {
                           "request_message": "go", "response_text": "on it",
                           "response_nodes": [
                               {"token_usage": {"input_tokens": 10, "output_tokens": 1,
                                                "max_context_tokens": 1000}}]}},
                                       {"finishedAt": "2026-06-27T05:48:10Z", "exchange": {
                           "response_text": "done",
                           "response_nodes": [
                               {"token_usage": {"input_tokens": 5, "cache_read_input_tokens": 245,
                                                "output_tokens": 2, "max_context_tokens": 1000}}]}}]}, f)
        tracker._AUGGIE_LIST_CACHE.clear()
        d = tracker.parse_auggie("s2")
        self.assertEqual(d["context"], {"current": 250, "limit": 1000, "pct": 25.0})

    def test_list_uses_ide_cwd(self):
        al = tracker.list_auggie()
        self.assertEqual(len(al), 1)
        self.assertEqual(al[0]["title"], "Do a thing")             # customTitle wins
        self.assertEqual(al[0]["project"], "repo")                 # basename of the real IDE cwd

    def test_search_hits_and_ranks_title(self):
        hits = tracker.search_auggie("do a thing")
        self.assertTrue(any(h["id"] == "auggie:s" and h["titleMatch"] for h in hits))
        self.assertEqual(tracker.search_auggie("zzznotfoundzzz"), [])


class TestProviders(unittest.TestCase):
    def test_parse_any_routes_by_prefix(self):
        # unknown ids route to the owning provider and return None, not raise
        self.assertIsNone(tracker.parse_any("auggie:does-not-exist"))
        self.assertIsNone(tracker.parse_any("no-such-claude-session-id"))

    def test_registry_present(self):
        self.assertTrue(tracker.PROVIDERS, "at least one provider must be registered")
        prefixes = {p.prefix for p in tracker.PROVIDERS}
        self.assertIn("auggie:", prefixes)
        self.assertIn("", prefixes)   # the default (Claude) provider


if __name__ == "__main__":
    unittest.main()

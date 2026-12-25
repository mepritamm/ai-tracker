#!/usr/bin/env python3
"""Integration coverage for the Control Room server capabilities that so far only had
selfcheck (unit-level) assertions: POST /api/config, the cross-stack GET /api/search,
the new shared-shape fields on /api/list and /api/session, and the no-host-gating
invariant on the served page. Boots the REAL server on an ephemeral port and drives it
over real HTTP -- the same idiom tests/test_integration.py's TestServerEndToEnd already
uses (_snap/_restore/_empty_env, ThreadingHTTPServer on port 0, http.client, addCleanup
teardown), copied here rather than invented afresh, and not touching that file (another
agent is appending to it) or test_selfcheck.py.

Stdlib only. Every server this file boots is torn down via addCleanup, including on
failure; every path this file overrides is a tempfile/tempdir, restored in the same way.
"""
import http.client
import json
import os
import re
import shlex
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.parse

import aitracker.config as config
from aitracker import server as _server
from aitracker import gateway
from aitracker.providers import auggie as _auggie
from aitracker.providers import claude as _claude


# ---------------------------------------------------------------------------
# Harness -- same shape as tests/test_integration.py's _snap/_restore/_empty_env,
# extended with CONFIG_FILE (POST /api/config's target) and the plain config globals
# that GET/POST /api/config mutate live (config.apply_overrides repoints them).
# ---------------------------------------------------------------------------

_PATHS = ("PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS", "VSCODE_WS_ROOT", "CURSOR_WS_ROOT",
          "FLAGS_FILE", "TITLES_FILE", "PINS_FILE", "NOTES_FILE", "TASKS_DIR", "PORT_FILE",
          "TOKEN_FILE", "CONFIG_FILE", "FORKS_FILE", "HIDDEN_FILE")

_CFG_ATTRS = ("LIVE_WINDOW", "TERM_RENDERER", "MAX_TERMS", "TERMINAL", "TERM_IDLE_TTL_MIN", "SNAPSHOT_TTL_MIN",
              "GATEWAY", "OPENROUTER_LAUNCHER", "OPENROUTER_SLOTS_FILE", "HEADER_LINE", "TERM_THEME", "BYPASS_PERMISSIONS", "EXTERNAL_TERMINAL", "UI_VIEW")



def _snap():
    s = {k: getattr(config, k) for k in _PATHS}
    s["AUTH"] = config.AUTH
    s["_cfg"] = {k: getattr(config, k) for k in _CFG_ATTRS}
    s["_max_terms_env"] = os.environ.get("TRACKER_MAX_TERMS")
    return s


def _restore(s):
    for k in _PATHS:
        setattr(config, k, s[k])
    config.AUTH = s["AUTH"]
    for k, v in s["_cfg"].items():
        setattr(config, k, v)
    if s["_max_terms_env"] is None:
        os.environ.pop("TRACKER_MAX_TERMS", None)
    else:
        os.environ["TRACKER_MAX_TERMS"] = s["_max_terms_env"]
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()


def _empty_env():
    """Repoint every data path (and CONFIG_FILE) at fresh temp locations. CONFIG_FILE is
    a tempfile.mktemp() path -- deliberately never created here, so _load_json(CONFIG_FILE,
    {}) sees no pre-existing overrides and every test starts from the built-in defaults.
    config.AUTH is force-cleared: TRACKER_AUTH is exported in the shell this runs in (a
    real value a real developer set for their own dashboard), and config.AUTH is a plain
    module constant resolved once at import time -- so it does NOT pick up a later
    os.environ change. Every existing test class that needs unauthenticated routes
    (TestTermCountBadge, TestBasicAuth's _auth_off, etc. in test_integration.py) already
    repoints config.AUTH directly for exactly this reason; this is the same idiom, just
    folded into the shared setUp instead of repeated per class."""
    config.PROJECTS = tempfile.mkdtemp()
    config.AUGMENT_DIR = tempfile.mkdtemp()
    config.AUGGIE_SESSIONS = os.path.join(config.AUGMENT_DIR, "sessions")
    os.makedirs(config.AUGGIE_SESSIONS)
    # Augment VSCode/Cursor extension roots -- WITHOUT this override AugmentVscodeProvider/
    # AugmentCursorProvider read the real machine's actual workspaceStorage (hundreds of the
    # developer's own real sessions leaked straight into /api/list during first authoring of
    # this file -- confirmed by running it). Same override tests/test_integration.py's own
    # _empty_env() makes, for the identical reason.
    config.VSCODE_WS_ROOT = tempfile.mkdtemp()
    config.CURSOR_WS_ROOT = tempfile.mkdtemp()
    config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
    config.TITLES_FILE = tempfile.mktemp(suffix=".json")
    config.PINS_FILE = tempfile.mktemp(suffix=".json")
    config.HIDDEN_FILE = tempfile.mktemp(suffix=".json")
    config.NOTES_FILE = tempfile.mktemp(suffix=".json")
    config.TASKS_DIR = tempfile.mkdtemp()
    config.PORT_FILE = tempfile.mktemp()
    config.TOKEN_FILE = tempfile.mktemp()
    config.CONFIG_FILE = tempfile.mktemp(suffix=".json")
    config.FORKS_FILE = tempfile.mktemp(suffix=".json")
    config.AUTH = ""
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()


def _write_claude(sid, prompt="go", cwd="/x", mtime=None):
    """Minimal valid Claude session: one user line the parsers can read cwd/prompt off."""
    d = os.path.join(config.PROJECTS, "proj")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, sid + ".jsonl")
    with open(path, "w") as fh:
        fh.write(json.dumps({"type": "user", "cwd": cwd,
                              "message": {"role": "user", "content": prompt}}) + "\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _write_claude_with_todo(sid):
    """A Claude session whose one TodoWrite call gives parse_session's `todos` a real
    entry -- proves started_at/ended_at are present as KEYS on every todo (they're set
    unconditionally in the started_at/ended_at join loop, null here since there's no
    TaskCreate/TaskUpdate/task-store backing this fixture -- see providers/claude.py's
    comment above that loop)."""
    d = os.path.join(config.PROJECTS, "proj")
    os.makedirs(d, exist_ok=True)
    lines = [
        {"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}},
        {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z",
         "message": {"content": [
             {"type": "tool_use", "name": "TodoWrite", "input": {"todos": [
                 {"content": "Ship the thing", "activeForm": "Shipping the thing",
                  "status": "in_progress"}]}}]}},
    ]
    with open(os.path.join(d, sid + ".jsonl"), "w") as fh:
        for o in lines:
            fh.write(json.dumps(o) + "\n")


def _write_auggie(sid, title, req="the request", resp="the reply", root_uuid=None):
    d = {"sessionId": sid, "modified": "2026-06-27T05:48:03Z", "customTitle": title,
         "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z",
                           "exchange": {"request_message": req, "response_text": resp}}]}
    if root_uuid:
        d["rootTaskUuid"] = root_uuid
    json.dump(d, open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))


def _mk_auggie_task_file(uuid, name, state, subtasks=None):
    """One Auggie CLI task-storage file -- AUGMENT_DIR/task-storage/tasks/<uuid>, filename
    IS the uuid with no extension (providers/auggie.py's _load_task_file/_auggie_all read
    it that way; this is a DIFFERENT layout from the per-workspace VSCode/Cursor extension
    task store tests/test_integration.py's _mk_augment_task builds)."""
    d = os.path.join(config.AUGMENT_DIR, "task-storage", "tasks")
    os.makedirs(d, exist_ok=True)
    json.dump({"uuid": uuid, "name": name, "state": state, "subTasks": subtasks or []},
               open(os.path.join(d, uuid), "w"))


def _write_auggie_with_todo(sid, title="Has a todo"):
    """An Auggie session whose rootTaskUuid resolves (via the task-storage files above) to
    one child todo -- proves todo_times_approximate is True and started_at/ended_at are
    present as keys (always null for Auggie -- see _auggie_resolve's own comment on why
    there's no reliable id join, unlike Claude's exact task-store join)."""
    root, child = "root-" + sid, "child-" + sid
    _mk_auggie_task_file(root, "root", "PENDING", subtasks=[child])
    _mk_auggie_task_file(child, "Ship the thing", "IN_PROGRESS")
    _write_auggie(sid, title, root_uuid=root)


class _ServerCase(unittest.TestCase):
    """Boots the real server on an ephemeral port against an emptied env; every request
    goes over real HTTP. Teardown is registered via addCleanup (LIFO: shutdown ->
    server_close -> restore config), so a failing test still leaves no server running and
    no leftover config.json."""

    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.addCleanup(self.srv.server_close)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.addCleanup(self.srv.shutdown)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def _get_json(self, path):
        st, body = self._get(path)
        return st, json.loads(body)

    def _post(self, path, payload):
        body = json.dumps(payload).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, body=body,
                   headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        r = c.getresponse()
        resp = r.read()
        c.close()
        return r.status, json.loads(resp)


# =============================================================================
# 1. POST /api/config
# =============================================================================

class TestApiConfigWrite(_ServerCase):
    """POST/GET /api/config over real HTTP -- see config.py's big module comment for the
    precedence contract (config.json > env > default) this is proving end-to-end."""

    def setUp(self):
        super().setUp()
        os.environ.pop("TRACKER_MAX_TERMS", None)   # clean baseline for the precedence test

    def test_bypass_permissions_round_trip_and_applies_live(self):
        self.addCleanup(setattr, config, "BYPASS_PERMISSIONS", config.BYPASS_PERMISSIONS)
        st, j = self._post("/api/config", {"key": "BYPASS_PERMISSIONS", "value": False})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "BYPASS_PERMISSIONS", "value": False, "restart": False})
        st, j = self._get_json("/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(j["BYPASS_PERMISSIONS"], {"value": False, "overridden": True, "restart": False})
        self.assertIs(config.BYPASS_PERMISSIONS, False)
        self.assertEqual(gateway.session_flags(False), [])
        st, _ = self._post("/api/config", {"key": "BYPASS_PERMISSIONS", "value": True})
        self.assertEqual(st, 200)
        self.assertEqual(gateway.session_flags(False), [gateway.ALLOW_BYPASS])

    def test_bypass_permissions_rejects_junk(self):
        for bad in ("no", 0, None):
            st, result = self._post("/api/config", {"key": "BYPASS_PERMISSIONS", "value": bad})
            self.assertEqual(st, 400)
            self.assertEqual(result["error"], "invalid value for BYPASS_PERMISSIONS")
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_bypass_permissions_refused_when_proxied(self):
        for value in (False, True):
            with self.subTest(value=value):
                body = json.dumps({"key": "BYPASS_PERMISSIONS", "value": value})
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                try:
                    c.request("POST", "/api/config", body=body, headers={"Content-Type": "application/json", "X-Forwarded-For": "1.2.3.4"})
                    r = c.getresponse()
                    self.assertEqual(r.status, 403)
                    self.assertEqual(json.loads(r.read())["error"], "bypass permissions can only be changed from this machine")
                finally:
                    c.close()
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_valid_key_accepted_and_takes_effect_on_a_later_read(self):
        st, j = self._post("/api/config", {"key": "MAX_TERMS", "value": 5})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "MAX_TERMS", "value": 5, "restart": False})

        # a SEPARATE GET (not just the POST's own echo) sees the same value -- proves it
        # actually reached config.json, not just this one response.
        st, j = self._get_json("/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(j["MAX_TERMS"], {"value": 5, "overridden": True, "restart": False})
        self.assertTrue(os.path.exists(config.CONFIG_FILE))
        self.assertEqual(json.load(open(config.CONFIG_FILE))["MAX_TERMS"], 5)

    def test_term_idle_ttl_min_round_trip(self):
        st, j = self._post("/api/config", {"key": "TERM_IDLE_TTL_MIN", "value": 45})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "TERM_IDLE_TTL_MIN", "value": 45, "restart": False})
        st, j = self._get_json("/api/config")
        self.assertEqual(j["TERM_IDLE_TTL_MIN"], {"value": 45, "overridden": True, "restart": False})
        self.assertEqual(json.load(open(config.CONFIG_FILE))["TERM_IDLE_TTL_MIN"], 45)
        self.assertEqual(config.TERM_IDLE_TTL_MIN, 45)

    def test_snapshot_ttl_post_validates_and_applies_live(self):
        st, j = self._post("/api/config", {"key": "SNAPSHOT_TTL_MIN", "value": 45})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "SNAPSHOT_TTL_MIN", "value": 45, "restart": False})
        st, j = self._get_json("/api/config")
        self.assertEqual(j["SNAPSHOT_TTL_MIN"], {"value": 45, "overridden": True, "restart": False})
        self.assertEqual(config.SNAPSHOT_TTL_MIN, 45)
        for bad in (0, 1441, "x"):
            st, j = self._post("/api/config", {"key": "SNAPSHOT_TTL_MIN", "value": bad})
            self.assertEqual(st, 400)
            self.assertEqual(j, {"error": "invalid value for SNAPSHOT_TTL_MIN"})

    def test_term_idle_ttl_min_out_of_range_is_400(self):
        for bad in (0, 1441):
            st, j = self._post("/api/config", {"key": "TERM_IDLE_TTL_MIN", "value": bad})
            self.assertEqual(st, 400)
            self.assertEqual(j, {"error": "invalid value for TERM_IDLE_TTL_MIN"})
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_unknown_key_is_rejected_with_400(self):
        """RED demonstration #1: a key that isn't on config.EDITABLE at all."""
        st, j = self._post("/api/config", {"key": "NOT_A_REAL_SETTING", "value": 1})
        self.assertEqual(st, 400)
        self.assertEqual(j, {"error": "unknown config key", "key": "NOT_A_REAL_SETTING"})
        # never wrote a config.json at all for a rejected key
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_tracker_auth_is_rejected_even_though_its_not_a_typo(self):
        """THE most important assertion in this file. TRACKER_AUTH gates every route with
        HTTP Basic Auth (server.py's config.AUTH) -- but it is DELIBERATELY EXCLUDED from
        config.EDITABLE (see config.py's comment beside `AUTH = os.environ.get(...)`)
        because writing a password typed into a Config-dialog form into a plaintext
        config.json, on a server that may be reachable over a tunnel, is a real security
        regression, not a convenience. This must 400 exactly like any other unknown key --
        proving the dialog can never persist a credential to disk."""
        st, j = self._post("/api/config", {"key": "TRACKER_AUTH", "value": "someone:newpass"})
        self.assertEqual(st, 400)
        self.assertEqual(j["error"], "unknown config key")
        self.assertEqual(j["key"], "TRACKER_AUTH")
        # ...and no config.json was written with the attempted credential in it
        self.assertFalse(os.path.exists(config.CONFIG_FILE))
        # config.AUTH itself (the live gate) is completely unaffected by the rejected write
        self.assertEqual(config.AUTH, "")

    def test_out_of_range_value_is_rejected_and_never_reaches_disk(self):
        """RED demonstration #2: MAX_TERMS is clamped to [1, 64] -- 9999 is a valid int,
        just out of range, so this exercises VALIDATORS, not the key-membership check."""
        st, j = self._post("/api/config", {"key": "MAX_TERMS", "value": 9999})
        self.assertEqual(st, 400)
        self.assertEqual(j, {"error": "invalid value for MAX_TERMS"})
        self.assertFalse(os.path.exists(config.CONFIG_FILE))
        # a wrong-TYPE value for a different key is rejected the same way (bool where a
        # string enum is required)
        st, j = self._post("/api/config", {"key": "TERM_RENDERER", "value": True})
        self.assertEqual(st, 400)
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_precedence_config_over_env_over_builtin_default(self):
        # 1) nothing set anywhere -> the built-in default (12), not overridden
        st, j = self._get_json("/api/config")
        self.assertEqual(j["MAX_TERMS"], {"value": 12, "overridden": False, "restart": False})

        # 2) TRACKER_MAX_TERMS set, still no config.json override -> env wins over default
        os.environ["TRACKER_MAX_TERMS"] = "7"
        st, j = self._get_json("/api/config")
        self.assertEqual(j["MAX_TERMS"], {"value": 7, "overridden": False, "restart": False})

        # 3) a config.json override on top of that same env var -> config.json wins over env
        st, j = self._post("/api/config", {"key": "MAX_TERMS", "value": 5})
        self.assertEqual(st, 200)
        st, j = self._get_json("/api/config")
        self.assertEqual(j["MAX_TERMS"], {"value": 5, "overridden": True, "restart": False})


class TestApiConfigIconKeys(_ServerCase):
    """ICON_STYLE/ICON_SCALE -- the two Config-dialog knobs added for the icon-sprite
    conversion (config.py: config.EDITABLE/config.VALIDATORS, resolve_icon_style/
    resolve_icon_scale). Same POST/GET round-trip idiom as TestApiConfigWrite above;
    kept as its own class since it's a distinct feature, not a MAX_TERMS variant."""

    def test_icon_style_each_valid_value_round_trips(self):
        for val in ("icons", "emoji", "text"):
            st, j = self._post("/api/config", {"key": "ICON_STYLE", "value": val})
            self.assertEqual(st, 200)
            self.assertEqual(j, {"ok": True, "key": "ICON_STYLE", "value": val, "restart": False})

            # a separate GET confirms it actually reached config.json, not just the echo
            st, j = self._get_json("/api/config")
            self.assertEqual(st, 200)
            self.assertEqual(j["ICON_STYLE"], {"value": val, "overridden": True, "restart": False})
            self.assertEqual(json.load(open(config.CONFIG_FILE))["ICON_STYLE"], val)

    def test_icon_style_invalid_value_is_rejected_and_never_reaches_disk(self):
        st, j = self._post("/api/config", {"key": "ICON_STYLE", "value": "sparkles"})
        self.assertEqual(st, 400)
        self.assertEqual(j, {"error": "invalid value for ICON_STYLE"})
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_icon_scale_in_range_value_round_trips(self):
        st, j = self._post("/api/config", {"key": "ICON_SCALE", "value": 150})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "ICON_SCALE", "value": 150, "restart": False})

        st, j = self._get_json("/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(j["ICON_SCALE"], {"value": 150, "overridden": True, "restart": False})
        self.assertEqual(json.load(open(config.CONFIG_FILE))["ICON_SCALE"], 150)

    def test_icon_scale_out_of_range_is_rejected_and_never_reaches_disk(self):
        # below range
        st, j = self._post("/api/config", {"key": "ICON_SCALE", "value": 74})
        self.assertEqual(st, 400)
        self.assertEqual(j, {"error": "invalid value for ICON_SCALE"})
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

        # above range
        st, j = self._post("/api/config", {"key": "ICON_SCALE", "value": 201})
        self.assertEqual(st, 400)
        self.assertEqual(j, {"error": "invalid value for ICON_SCALE"})
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_icon_scale_boundary_values_are_accepted(self):
        """Off-by-one guard on the [75, 200] clamp -- both edges must be INSIDE the range."""
        for val in (75, 200):
            st, j = self._post("/api/config", {"key": "ICON_SCALE", "value": val})
            self.assertEqual(st, 200)
            self.assertEqual(j, {"ok": True, "key": "ICON_SCALE", "value": val, "restart": False})
            st, j = self._get_json("/api/config")
            self.assertEqual(j["ICON_SCALE"], {"value": val, "overridden": True, "restart": False})

    def test_icon_keys_default_in_snapshot_when_unoverridden(self):
        """Nothing overridden anywhere -> the defaults that reproduce today's appearance
        exactly: ICON_STYLE "icons", ICON_SCALE 100 (see resolve_icon_style/
        resolve_icon_scale in config.py)."""
        st, j = self._get_json("/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(j["ICON_STYLE"], {"value": "icons", "overridden": False, "restart": False})
        self.assertEqual(j["ICON_SCALE"], {"value": 100, "overridden": False, "restart": False})


class TestApiConfigTermTheme(_ServerCase):
    """TERM_THEME (Config -> Terminal -> Terminal colours): black (default) | app, baked into
    <html data-term-theme> by page.build_page()."""

    def test_default_is_black_and_page_carries_it(self):
        st, j = self._get_json("/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(j["TERM_THEME"], {"value": "black", "overridden": False, "restart": False})
        self.assertIn(b'<html data-term-theme="black">', self._get("/")[1])

    def test_app_round_trips_to_disk_and_page(self):
        st, j = self._post("/api/config", {"key": "TERM_THEME", "value": "app"})
        self.assertEqual((st, j), (200, {"ok": True, "key": "TERM_THEME", "value": "app", "restart": False}))
        st, j = self._get_json("/api/config")
        self.assertEqual(j["TERM_THEME"], {"value": "app", "overridden": True, "restart": False})
        self.assertEqual(json.load(open(config.CONFIG_FILE))["TERM_THEME"], "app")
        self.assertIn(b'<html data-term-theme="app">', self._get("/")[1])

    def test_invalid_value_is_rejected_and_never_reaches_disk(self):
        st, j = self._post("/api/config", {"key": "TERM_THEME", "value": "light"})
        self.assertEqual((st, j), (400, {"error": "invalid value for TERM_THEME"}))
        self.assertFalse(os.path.exists(config.CONFIG_FILE))


class TestApiConfigUiView(_ServerCase):
    """UI_VIEW (Config -> Interface -> View): cr (default) | classic, baked into the
    page's inline head script as `var v='cr'/*__UI_VIEW__*/` by page.build_page()."""

    def test_default_is_cr_and_page_carries_it(self):
        st, j = self._get_json("/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(j["UI_VIEW"], {"value": "cr", "overridden": False, "restart": False})
        self.assertIn(b"var v=\"cr\"/*__UI_VIEW__*/", self._get("/")[1])

    def test_classic_round_trips_to_disk_and_page(self):
        st, j = self._post("/api/config", {"key": "UI_VIEW", "value": "classic"})
        self.assertEqual((st, j), (200, {"ok": True, "key": "UI_VIEW", "value": "classic", "restart": False}))
        st, j = self._get_json("/api/config")
        self.assertEqual(j["UI_VIEW"], {"value": "classic", "overridden": True, "restart": False})
        self.assertEqual(json.load(open(config.CONFIG_FILE))["UI_VIEW"], "classic")
        self.assertIn(b"var v=\"classic\"/*__UI_VIEW__*/", self._get("/")[1])

    def test_invalid_value_is_rejected_and_never_reaches_disk(self):
        st, j = self._post("/api/config", {"key": "UI_VIEW", "value": "next"})
        self.assertEqual((st, j), (400, {"error": "invalid value for UI_VIEW"}))
        self.assertFalse(os.path.exists(config.CONFIG_FILE))


# =============================================================================
# 2. GET /api/search -- whole-stack cross-session search (not /api/list's 200 window)
# =============================================================================

class TestApiSearchWholeStack(_ServerCase):
    def test_search_hit_shape_matches_what_the_client_reads(self):
        """ext_cr_board.js's search-hit handling (aitracker/web/ext_cr_board.js, the comment
        above scheduleSessionsSearch's fetch) states the exact shape a raw /api/search hit
        carries: {id, project, title, agent, matches, snippet, inQuery, titleMatch, mtime}.
        Assert the real HTTP response carries exactly those fields, nothing more/less."""
        _write_claude("term-hit", prompt="please deploy the shiny widget now")
        st, j = self._get_json("/api/search?q=shiny%20widget")
        self.assertEqual(st, 200)
        self.assertTrue(j, "expected at least one hit")
        hit = next(h for h in j if h["id"] == "term-hit")
        expected_keys = {"id", "project", "title", "agent", "matches", "snippet",
                          "inQuery", "titleMatch", "mtime", "hidden"}
        self.assertEqual(set(hit.keys()), expected_keys)
        self.assertIsInstance(hit["matches"], int)
        self.assertIsInstance(hit["inQuery"], bool)
        self.assertIsInstance(hit["titleMatch"], bool)

    def test_empty_and_whitespace_query_degrade_to_empty_list(self):
        _write_claude("anything", prompt="hello world")
        for q in ("", "   ", "\t\n "):
            st, j = self._get_json("/api/search?q=" + urllib.parse.quote(q))
            self.assertEqual(st, 200, repr(q))
            self.assertEqual(j, [], repr(q))

    def test_search_covers_sessions_api_list_has_already_dropped(self):
        """/api/list caps each provider at its newest 200 (providers/claude.py's
        list_sessions(limit=200)) -- the Sessions destination's search must still reach an
        OLDER session than that. Build 221 Claude sessions (well past the 200 cutoff) with
        one deliberately the GLOBAL oldest and carrying a unique term; prove /api/list has
        dropped it while /api/search still finds it."""
        base = time.time() - 100000
        _write_claude("historic-session", prompt="zzzhistoricmarker is buried here", mtime=base)
        for i in range(1, 221):
            _write_claude("filler-%03d" % i, prompt="just filler content", mtime=base + i)
        _claude._META_CACHE.clear()

        st, j = self._get_json("/api/list")
        self.assertEqual(st, 200)
        ids = [s["id"] for s in j]
        self.assertEqual(len(ids), 200, "list_sessions(limit=200) must still cap at 200")
        self.assertNotIn("historic-session", ids, "the 200-per-provider window must have dropped it")

        st, j = self._get_json("/api/search?q=zzzhistoricmarker")
        self.assertEqual(st, 200)
        self.assertIn("historic-session", [h["id"] for h in j],
                       "search must cover the whole stack, not just /api/list's window")


# =============================================================================
# 3. /api/list -- shared-shape fields, present + consistently typed for EVERY provider
# =============================================================================

class TestApiListSharedFields(_ServerCase):
    def test_todo_pr_and_now_line_fields_present_and_typed_alike_on_every_provider(self):
        _write_claude("c1")
        _write_auggie("a1", "Auggie one")
        st, j = self._get_json("/api/list")
        self.assertEqual(st, 200)
        ids = {s["id"] for s in j}
        self.assertEqual(ids, {"c1", "auggie:a1"}, "fixture must be found via both providers")

        for s in j:
            for k in ("todo_total", "todo_done"):
                self.assertIsInstance(s[k], int, (s["id"], k))
            self.assertTrue(s["todo_current"] is None or isinstance(s["todo_current"], str), s["id"])
            idx = s["todo_current_index"]
            self.assertTrue(idx is None or (isinstance(idx, int) and not isinstance(idx, bool)), s["id"])
            self.assertTrue(s["pr_num"] is None or isinstance(s["pr_num"], int), s["id"])
            self.assertTrue(s["pr_url"] is None or isinstance(s["pr_url"], str), s["id"])
            self.assertTrue(s["pr_repo"] is None or isinstance(s["pr_repo"], str), s["id"])
            self.assertIsInstance(s["pr_state"], str, s["id"])   # always a string, never None
            self.assertIsInstance(s["now_line"], str, s["id"])   # always a string, "" when not live

        # `model`: present on the session-LIST dict for BOTH providers (providers/claude.py's
        # list_sessions -- "model": sm.get("model") or ""; providers/auggie.py's list_auggie
        # -- "model": e.get("model") or "") -- always a string, "" when unknown.
        for s in j:
            self.assertIn("model", s, s["id"])
            self.assertIsInstance(s["model"], str, s["id"])


# =============================================================================
# 4. /api/session -- pinned/note_count/open_flags/todo_times_approximate/per-todo timestamps
# =============================================================================

class TestApiSessionSharedFields(_ServerCase):
    def test_pinned_note_count_open_flags_present_for_both_providers(self):
        _write_claude("c2")
        _write_auggie("a2", "Auggie two")

        for sid in ("c2", "auggie:a2"):
            st, j = self._get_json("/api/session?id=" + sid)
            self.assertEqual(st, 200, sid)
            self.assertIs(j["pinned"], False, sid)
            self.assertEqual(j["note_count"], 0, sid)
            self.assertEqual(j["open_flags"], 0, sid)

        # flip pinned/note_count/open_flags for one of them and confirm the detail dict
        # actually reflects it (not just always-zero placeholders)
        self._post("/api/pin", {"session": "c2", "pinned": True})
        self._post("/api/notes", {"session": "c2", "text": "a note"})
        self._post("/api/flags", {"session": "c2", "project": "x", "note": "a gap"})
        st, j = self._get_json("/api/session?id=c2")
        self.assertIs(j["pinned"], True)
        self.assertEqual(j["note_count"], 1)
        self.assertEqual(j["open_flags"], 1)

    def test_pin_route_round_trips_pinned_and_unpinned(self):
        """The control-room detail view's new pin toggle (ext_cr_detail.js's `.crd-pin`
        button, bridged via 'cr:pin-toggle' in ext_cr_boot.js) POSTs this SAME /api/pin
        route classic's togglePin() (app.js) and the rail's toggleSessionPin()
        (ext_cr_board.js) already use -- unlike the test above (which only ever pins),
        this proves the round trip BOTH ways: pinning must report pinned, and a
        following unpin must actually clear it again (not just append-only)."""
        _write_claude("c2b")
        st, j = self._get_json("/api/session?id=c2b")
        self.assertIs(j["pinned"], False, "starts unpinned")

        st, j = self._post("/api/pin", {"session": "c2b", "pinned": True})
        self.assertEqual(st, 200)
        st, j = self._get_json("/api/session?id=c2b")
        self.assertIs(j["pinned"], True, "pin must be reflected on the detail dict")

        st, j = self._post("/api/pin", {"session": "c2b", "pinned": False})
        self.assertEqual(st, 200)
        st, j = self._get_json("/api/session?id=c2b")
        self.assertIs(j["pinned"], False, "unpin must actually clear it, not just no-op")

    def test_todo_times_approximate_and_per_todo_timestamp_keys(self):
        _write_claude_with_todo("c3")
        _write_auggie_with_todo("a3")

        st, j = self._get_json("/api/session?id=c3")
        self.assertEqual(st, 200)
        self.assertIs(j["todo_times_approximate"], False, "Claude's join is exact")
        self.assertTrue(j["todos"], "fixture must produce at least one todo")
        for t in j["todos"]:
            self.assertIn("started_at", t)
            self.assertIn("ended_at", t)

        st, j = self._get_json("/api/session?id=auggie:a3")
        self.assertEqual(st, 200)
        self.assertIs(j["todo_times_approximate"], True, "Auggie's join is name-matched, not exact")
        self.assertTrue(j["todos"], "fixture must produce at least one todo")
        for t in j["todos"]:
            self.assertIn("started_at", t)
            self.assertIn("ended_at", t)


# =============================================================================
# 5. Served page -- recorded-user-data controls are never host-gated
# =============================================================================

class TestServedPageNotHostGated(_ServerCase):
    def test_no_host_gating_on_flag_rename_pin_note_controls(self):
        st, body = self._get("/")
        self.assertEqual(st, 200)
        page = body.decode("utf-8", "replace")

        # the exact bug class conventions.md calls out: a `.remote` CSS class hiding a
        # recorded-user-data control from a remote/tunnel viewer. Must be fully gone.
        self.assertNotIn(".remote", page)

    def test_detail_pin_toggle_is_always_rendered_in_both_label_forms(self):
        """GAP CLOSE: the detail view's PINNED marker used to be a display-only pill,
        `hidden` outright whenever the session wasn't pinned -- so there was no way to
        pin an unpinned session from this view at all. `.crd-pin` (ext_cr_detail.js) is
        now a real toggle button, unconditionally present in the skeleton (never
        `hidden`), with paintPinButton() filling in BOTH the "Pinned" (on) and "Pin"
        (off) visible label text plus a distinct title for each direction -- pinned
        again by exact substring, the same idiom this suite already uses for JS-source
        pins (e.g. TestRailPrefConfigRowAndVocabulary in test_cr_rail_toggle.py)."""
        st, body = self._get("/")
        self.assertEqual(st, 200)
        page = body.decode("utf-8", "replace")

        # the button itself: a real <button>, unconditionally in the skeleton (no
        # `hidden` attribute -- this is the actual fix, since the old markup this
        # replaced was `<span class="crd-pill crd-pill-pinned" hidden>`).
        self.assertIn(
            '<button class="crd-pin" data-act="toggle-pin" type="button" aria-pressed="false">'
            '<span class="crd-ico"></span><span class="crd-btn-label"></span></button>',
            page,
        )
        # both visible label words paintPinButton() can produce for the same button.
        self.assertIn('"Pinned" : "Pin"', page)
        # both title/aria-label copies for the two toggle directions.
        self.assertIn('"Unpin this session" : "Pin to top"', page)
        # not gated to localhost (conventions.md: a control that only RECORDS user data
        # must work from a remote host, e.g. over a tunnel) -- unlike the "External"
        # button (deliberately isLocalhost-gated a few lines above it in renderHeader,
        # since it needs the machine's own bound port), no line of the served page ever
        # pairs the pin toggle with an isLocalhost/location.hostname check.
        for line in page.splitlines():
            if "crd-pin" in line:
                self.assertNotIn("isLocalhost", line)
                self.assertNotIn("location.hostname", line)

        controls = ('class=addflag', 'class=addnote', 'data-act="toggle-flag"',
                    'data-act="rename"', 'togglePin(')
        for marker in controls:
            self.assertIn(marker, page, "control must be baked into the page: %s" % marker)

        # `location.hostname`/`localOnly()` gating DOES legitimately exist in this app --
        # but ONLY for the one approved OS-process-launch exception ext_launch.js documents
        # ("Do not 'fix' it to match the usual rule") -- opening a real terminal on the
        # machine running the server. It must never sit next to a recorded-user-data
        # control. Confirm none of the controls above falls within a plausible
        # if(isLocalhost)/if(localOnly()) block's reach of a location.hostname check.
        gate_positions = [m.start() for m in re.finditer(r"location\.hostname", page)]
        self.assertTrue(gate_positions, "sanity: the approved terminal-launch exception must still exist")
        for marker in controls:
            for pos in (m.start() for m in re.finditer(re.escape(marker), page)):
                nearest = min(abs(pos - g) for g in gate_positions)
                self.assertGreater(nearest, 300,
                    "%r sits only %d chars from a location.hostname gate" % (marker, nearest))


if __name__ == "__main__":
    unittest.main()


# =============================================================================
# 6. Model gateway (Anthropic | OpenRouter) -- config round trip, session meta, page rows
# =============================================================================

def _write_claude_model(sid, model):
    """A Claude session whose one assistant turn records `message.model` -- the field the
    gateway is derived from (a `vendor/model` id means OpenRouter)."""
    d = os.path.join(config.PROJECTS, "proj")
    os.makedirs(d, exist_ok=True)
    lines = [
        {"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}},
        {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z",
         "message": {"role": "assistant", "model": model,
                      "content": [{"type": "text", "text": "ok"}]}},
    ]
    with open(os.path.join(d, sid + ".jsonl"), "w") as fh:
        for o in lines:
            fh.write(json.dumps(o) + "\n")


def _mk_exec(name="or-launcher"):
    path = os.path.join(tempfile.mkdtemp(), name)
    with open(path, "w") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    os.chmod(path, 0o755)
    return path


_GW_META_KEYS = ("gateway", "model_ladder", "model_hints", "model_slot", "model_label",
                 "model_update", "resume_cmd")


class TestGatewayEndToEnd(_ServerCase):
    """GET/POST /api/config for the gateway keys, the session meta every provider returns,
    the PTY-open refusal and the served Config rows. CONFIG_FILE is a temp path (see
    _empty_env), and the three keys are in _CFG_ATTRS so a POST never leaks across tests."""

    def test_gateway_config_round_trip(self):
        st, j = self._get_json("/api/config")
        self.assertEqual(j["GATEWAY"], {"value": "anthropic", "overridden": False, "restart": False})
        st, j = self._post("/api/config", {"key": "GATEWAY", "value": "openrouter"})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "GATEWAY", "value": "openrouter", "restart": False})
        self.assertEqual(config.GATEWAY, "openrouter")
        self.assertEqual(json.load(open(config.CONFIG_FILE))["GATEWAY"], "openrouter")
        st, j = self._get_json("/api/config")
        self.assertEqual(j["GATEWAY"], {"value": "openrouter", "overridden": True, "restart": False})

    def test_gateway_invalid_value_rejected_never_reaches_disk(self):
        for bad in ("bedrock", "", True, 3):
            st, j = self._post("/api/config", {"key": "GATEWAY", "value": bad})
            self.assertEqual(st, 400, bad)
            self.assertEqual(j, {"error": "invalid value for GATEWAY"})
        self.assertFalse(os.path.exists(config.CONFIG_FILE))
        self.assertEqual(config.GATEWAY, "anthropic")
        for key in ("OPENROUTER_LAUNCHER", "OPENROUTER_SLOTS_FILE"):
            st, j = self._post("/api/config", {"key": key, "value": 5})
            self.assertEqual(st, 400, key)
            st, j = self._post("/api/config", {"key": key, "value": "x" * 2000})
            self.assertEqual(st, 400, key)
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_openrouter_launcher_and_slots_round_trip_and_configured_flag(self):
        st, j = self._get_json("/api/config")
        self.assertIs(j["OPENROUTER_CONFIGURED"], False)
        self.assertEqual(j["OPENROUTER_LAUNCHER"]["value"], "")
        self.assertEqual(j["OPENROUTER_SLOTS_FILE"]["value"], "")
        # a launcher path that does not exist is stored but is NOT configured
        self._post("/api/config", {"key": "OPENROUTER_LAUNCHER", "value": "/nonexistent/launcher"})
        self.assertIs(self._get_json("/api/config")[1]["OPENROUTER_CONFIGURED"], False)
        lau = _mk_exec()
        st, j = self._post("/api/config", {"key": "OPENROUTER_LAUNCHER", "value": lau})
        self.assertEqual(j, {"ok": True, "key": "OPENROUTER_LAUNCHER", "value": lau, "restart": False})
        slots = os.path.join(tempfile.mkdtemp(), "slots.env")
        st, j = self._post("/api/config", {"key": "OPENROUTER_SLOTS_FILE", "value": slots})
        self.assertEqual(st, 200)
        st, j = self._get_json("/api/config")
        self.assertIs(j["OPENROUTER_CONFIGURED"], True)
        self.assertEqual(j["OPENROUTER_LAUNCHER"], {"value": lau, "overridden": True, "restart": False})
        self.assertEqual(j["OPENROUTER_SLOTS_FILE"], {"value": slots, "overridden": True, "restart": False})
        self.assertEqual(json.load(open(config.CONFIG_FILE))["OPENROUTER_LAUNCHER"], lau)
        self._post("/api/config", {"key": "OPENROUTER_LAUNCHER", "value": ""})
        self.assertIs(self._get_json("/api/config")[1]["OPENROUTER_CONFIGURED"], False)

    def _meta(self, sid):
        st, j = self._get_json("/api/session?id=" + urllib.parse.quote(sid))
        self.assertEqual(st, 200)
        return j["meta"]

    def test_session_meta_gateway_fields_openrouter_and_anthropic(self):
        _write_claude_model("or-sess", "openai/gpt-6.1-sol")
        _write_claude_model("an-sess", "claude-sonnet-4-6")
        m = self._meta("or-sess")
        self.assertEqual(m["gateway"], "openrouter")
        self.assertEqual(m["model_ladder"], ["haiku", "sonnet", "opus"])
        self.assertEqual(m["model_hints"], {})
        self.assertIsNone(m["model_slot"])
        self.assertIs(m["openrouter_configured"], False)
        self.assertIsNone(m["resume_cmd"])                  # unconfigured: no command to offer
        self.assertEqual(m["model_label"], "gpt-6.1-sol (OpenRouter)")
        self.assertIsNone(m["model_update"])                # the newer-model nudge is Anthropic-only
        a = self._meta("an-sess")
        self.assertEqual(a["gateway"], "anthropic")
        self.assertEqual(a["model_ladder"], ["haiku", "sonnet", "opus", "fable"])
        self.assertEqual(a["model_hints"], {})
        self.assertEqual(a["resume_cmd"], "claude --resume an-sess " + gateway.ALLOW_BYPASS)
        self.assertNotIn("openrouter_configured", a)
        # configured: slot file + launcher flip the OpenRouter meta, Anthropic is untouched
        lau = _mk_exec()
        slots = os.path.join(tempfile.mkdtemp(), "slots.env")
        with open(slots, "w") as fh:
            fh.write("OR_MODEL_HIGH=openai/gpt-6.1-sol\nOR_MODEL_LOW=vendor/small\n")
        self._post("/api/config", {"key": "OPENROUTER_LAUNCHER", "value": lau})
        self._post("/api/config", {"key": "OPENROUTER_SLOTS_FILE", "value": slots})
        m2 = self._meta("or-sess")
        self.assertIs(m2["openrouter_configured"], True)
        self.assertEqual(m2["resume_cmd"], shlex.join([lau, "--resume", "or-sess", gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()]))
        self.assertEqual(m2["model_hints"], {"opus": "openai/gpt-6.1-sol", "sonnet": "openai/gpt-6.1-sol",
                                              "haiku": "vendor/small"})
        self.assertIsNone(m2["model_slot"])                  # opus and sonnet share it: ambiguous
        self.assertEqual({k: self._meta("an-sess")[k] for k in _GW_META_KEYS},
                         {k: a[k] for k in _GW_META_KEYS})

    def test_session_meta_gateway_fields_other_providers(self):
        _write_auggie("aug-1", "An auggie session")
        m = self._meta("auggie:aug-1")
        self.assertEqual(m["model_hints"], {})
        self.assertNotIn("resume_cmd", m)                    # Claude-only
        self.assertIsNone(m["model_slot"])
        self.assertIsNone(m["model_update"])
        self.assertIn(m["gateway"], ("", "anthropic"))

    def test_list_carries_gateway_for_every_provider(self):
        _write_claude_model("or-sess", "openai/gpt-6.1-sol")
        _write_claude_model("an-sess", "claude-sonnet-4-6")
        _write_auggie("aug-1", "An auggie session")
        st, rows = self._get_json("/api/list")
        self.assertEqual(st, 200)
        by = {r["id"]: r for r in rows}
        self.assertEqual(by["or-sess"]["gateway"], "openrouter")
        self.assertEqual(by["or-sess"]["model_label"], "gpt-6.1-sol (OpenRouter)")
        self.assertEqual(by["an-sess"]["gateway"], "anthropic")
        self.assertTrue(rows and all("gateway" in r and "model_label" in r for r in rows))

    def test_pty_and_external_open_report_unconfigured(self):
        # With an OpenRouter key saved (the gateway choice exists); with none, new sessions run on Anthropic
        # (tests.test_pending_pty_prompt...test_no_key_openrouter_gateway_runs_plain_claude).
        from aitracker import gateway
        p = mock.patch.object(gateway, "openrouter_enabled", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        cwd = tempfile.mkdtemp()
        st, j = self._post("/api/term/pty", {"cwd": cwd, "mode": "new", "gateway": "openrouter"})
        if st == 403:
            self.skipTest("terminal tier gated in this environment: %s" % j.get("error"))
        self.assertEqual(st, 400)
        self.assertIn("not configured", j["error"])
        self.assertIs(j["openrouter_configured"], False)
        # the setting alone (no per-open override) refuses the same way
        config.GATEWAY = "openrouter"
        st, j = self._post("/api/term/pty", {"cwd": cwd, "mode": "new"})
        self.assertEqual(st, 400)
        self.assertIn("not configured", j["error"])

    def test_page_has_gateway_rows_without_host_gating(self):
        st, body = self._get("/")
        self.assertEqual(st, 200)
        page = body.decode("utf-8", "replace")
        self.assertIn("serverRow('Model gateway', 'GATEWAY'", page)
        self.assertIn("serverRow('OpenRouter launcher', 'OPENROUTER_LAUNCHER'", page)
        self.assertIn("serverRow('OpenRouter slot file', 'OPENROUTER_SLOTS_FILE'", page)
        a = page.index("serverRow('Model gateway'")
        b = page.index("serverRow('Command allowlist'", a)
        sl = page[a:b]
        self.assertNotIn("location.hostname", sl)
        self.assertNotIn("localOnly", sl)
        self.assertNotIn("isLocalhost", sl)


# =============================================================================
# Remove session (hidden.json, sticky)
# =============================================================================

from aitracker import registry as _registry


class TestRemoveSession(_ServerCase):
    def _listed(self):
        st, j = self._get_json("/api/list")
        self.assertEqual(st, 200)
        return {r["id"] for r in j}

    def test_hide_route_round_trips(self):
        _write_claude("h1")
        # F4: the harness must have repointed the file away from the worktree.
        self.assertTrue(os.path.realpath(config.HIDDEN_FILE).startswith(
            os.path.realpath(tempfile.gettempdir())))
        self.assertIn("h1", self._listed())
        st, j = self._post("/api/hide", {"session": "h1", "hidden": True})
        self.assertEqual((st, j), (200, {"ok": True}))
        self.assertNotIn("h1", self._listed())
        with open(config.HIDDEN_FILE) as fh:
            d = json.load(fh)
        self.assertIsInstance(d["h1"], float)
        st, j = self._post("/api/hide", {"session": "h1", "hidden": False})
        self.assertEqual(st, 200)
        self.assertIn("h1", self._listed())
        with open(config.HIDDEN_FILE) as fh:
            self.assertNotIn("h1", json.load(fh))
        self.assertEqual(self._post("/api/hide", {})[0], 400)
        self.assertEqual(self._post("/api/hide", {"session": 5})[0], 400)
        self.assertEqual(self._post("/api/hide", {"session": "x" * 600, "hidden": True})[0], 400)

    def test_hidden_filter_spans_providers_and_keeps_internal_callers(self):
        _write_claude("h2")
        _write_auggie("a2", "t")
        with open(config.HIDDEN_FILE, "w") as fh:
            json.dump({"h2": 1.0, "auggie:a2": 1.0}, fh)
        shown = {s["id"] for s in _registry.all_sessions(include_hidden=False)}
        self.assertNotIn("h2", shown)
        self.assertNotIn("auggie:a2", shown)
        every = {s["id"] for s in _registry.all_sessions()}
        self.assertIn("h2", every)
        self.assertIn("auggie:a2", every)

    def test_removed_session_stays_hidden_through_new_activity(self):
        now = time.time()
        path = _write_claude("h3", mtime=now - 100)
        self._post("/api/hide", {"session": "h3", "hidden": True})
        self.assertNotIn("h3", self._listed())
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + 5))
        with open(path, "a") as fh:
            fh.write(json.dumps({"type": "user", "timestamp": iso,
                                  "message": {"role": "user", "content": "more"}}) + "\n")
        os.utime(path, (now + 5, now + 5))
        _claude._META_CACHE.clear()
        self.assertNotIn("h3", self._listed())
        self._post("/api/hide", {"session": "h3", "hidden": False})
        self.assertIn("h3", self._listed())

    def test_search_marks_hidden_hits(self):
        _write_claude("s1", prompt="please frobnicate the gizmo")
        _write_claude("s2", prompt="also frobnicate the gizmo")
        self._post("/api/hide", {"session": "s1", "hidden": True})
        st, j = self._get_json("/api/search?q=frobnicate")
        self.assertEqual(st, 200)
        by = {h["id"]: h for h in j}
        self.assertIs(by["s1"]["hidden"], True)
        self.assertIs(by["s2"]["hidden"], False)

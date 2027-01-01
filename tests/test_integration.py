#!/usr/bin/env python3
"""End-to-end evals across the seams that unit tests don't reach: the HTTP server,
the page assembly (web/ inlining), cross-source search ranking, the standalone
bundle, and a few pure helpers. Stdlib only."""
import ast
import base64
import http.client
import json
import sys
import os
import re
import runpy
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import bob.config as config
from bob import server as _server
from bob import gateway
from bob.page import build_page
from bob.registry import search_all
from bob.overview import build_overview
from bob.util import _first_line, _iso_epoch, TRACKER_LINE_PREFIX
from bob.providers import auggie as _auggie
from bob.providers import claude as _claude

_PATHS = ("PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS", "FLAGS_FILE", "TITLES_FILE", "PINS_FILE", "TASKS_DIR", "NOTES_FILE", "PORT_FILE", "TOKEN_FILE")


def _texts(resp):
    return [n["text"] for n in resp["notes"]]


def _snap():
    return {k: getattr(config, k) for k in _PATHS}


def _restore(s):
    for k, v in s.items():
        setattr(config, k, v)
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()


def _empty_env():
    """Repoint every data path at empty temp dirs so listings are deterministic."""
    config.PROJECTS = tempfile.mkdtemp()
    config.AUGMENT_DIR = tempfile.mkdtemp()
    config.AUGGIE_SESSIONS = os.path.join(config.AUGMENT_DIR, "sessions")
    os.makedirs(config.AUGGIE_SESSIONS)
    # Augment VSCode / Cursor extension roots — same pattern: repoint to empty temp
    # dirs so the providers see nothing on this machine when tests build their fixtures.
    config.VSCODE_WS_ROOT = tempfile.mkdtemp()
    config.CURSOR_WS_ROOT = tempfile.mkdtemp()
    config.NOTES_FILE = tempfile.mktemp(suffix=".json")
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()


def _write_auggie(sid, title, req="the request", resp="the reply"):
    json.dump({"sessionId": sid, "modified": "2026-06-27T05:48:03Z", "customTitle": title,
               "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z",
                                "exchange": {"request_message": req, "response_text": resp}}]},
              open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))


def _mk_augment_task(root, ws_hash, folder, uuid, description):
    """Minimal Augment.vscode-augment workspace + one task — matches the real
    layout (augment-user-assets/task-storage/tasks/<uuid>.json + workspace.json)
    that bob.providers.augment_ext._scan_workspaces()/_iter_tasks() read."""
    ws_dir = os.path.join(root, ws_hash)
    tasks_dir = os.path.join(ws_dir, "Augment.vscode-augment",
                              "augment-user-assets", "task-storage", "tasks")
    os.makedirs(tasks_dir)
    json.dump({"folder": "file://" + folder}, open(os.path.join(ws_dir, "workspace.json"), "w"))
    json.dump({"uuid": uuid, "name": "Current Task List", "description": description,
               "state": "NOT_STARTED", "lastUpdated": 1700000000000},
              open(os.path.join(tasks_dir, uuid + ".json"), "w"))


class TestBuildPage(unittest.TestCase):
    """page.py assembles web/index.html + app.css + app.js into one document."""

    def test_control_room_note_identity_wired(self):
        page = build_page()
        event = page[page.index('case "note-remove":'):page.index('case "note-push":')]
        handler = page[page.index("on('cr:note-remove'"):page.index("on('cr:run-command'")]
        self.assertIn('id: rmNote && rmNote.id', event)
        self.assertIn('id: payload.id || null', handler)

    def test_classic_search_reads_truncation_header_and_renders_hint(self):
        page = build_page()
        search = page[page.index('async function doSearch()'):page.index('function clearSearch()')]
        sidebar = page[page.index('function renderSide()'):page.index('const liveN=sessions.filter')]
        self.assertIn("response.headers.get('X-Search-Truncated')", search)
        self.assertIn('More results — refine your search.', sidebar)

    def test_inlines_web_assets(self):
        p = build_page()
        self.assertTrue(p.lstrip().lower().startswith("<!doctype"))
        self.assertNotIn("__CSS__", p)          # placeholders fully substituted
        self.assertNotIn("__JS__", p)
        self.assertIn(".side{", p)              # a CSS rule made it in
        self.assertIn("function render", p)     # the JS made it in
        self.assertIn("Bob - The Builder", p)
        # sidebar header: renamed to cover the terminal-manager panel it now also opens
        self.assertIn("class=ttl>Sessions and Terminals<", p)
        self.assertNotIn("class=ttl>Sessions<", p)
        self.assertIn("rel=icon", p)            # the favicon
        # installable-on-phone bits (Add to Home Screen -> fullscreen)
        self.assertIn("apple-mobile-web-app-capable", p)
        self.assertIn("rel=apple-touch-icon", p)
        self.assertIn("rel=manifest", p)
        self.assertIn("max-width:600px", p)    # the phone responsive block is baked in
        self.assertIn("min-width:601px", p)    # the tablet master-detail block is baked in
        self.assertNotIn(".remote", p)          # flags queue to the local server → usable from a tunnel/phone, not gated
        self.assertIn("notes_list", p)          # notes stack panel baked into page
        # mobile: Sessions is a left slide-in drawer (hamburger + scrim + off-canvas rule)
        self.assertIn("toggleDrawer", p)
        self.assertIn("id=scrim", p)
        self.assertIn(".app.draweropen .side", p)
        self.assertIn("addNote", p)             # notes JS function present
        self.assertIn("pushNote", p)            # push-to-live-session wired into the inlined SPA
        # both compose buttons must be addable from mobile/tablet (remote host): flags queue to the
        # server's flags.json and are picked up by /fix-flags locally later, so flagging-while-away is
        # the ideal phone workflow — neither button is gated on the (now-removed) .remote class.
        self.assertIn("class=addnote", p)                   # note button present
        self.assertIn("class=addflag", p)                   # flag button present
        self.assertNotIn(".remote", p)                      # …and neither is hidden on remote hosts
        # touch devices have no :hover — pin/rename (hover-only) must stay usable on the phone/tablet drawer
        self.assertIn("@media(hover:none)", p)
        # design parity: Dark/Light theme system + toggle + pre-paint init
        self.assertIn("html.light", p)                 # Light-mode token block
        self.assertIn("toggleTheme", p)                # theme toggle
        self.assertIn("localStorage.theme", p)         # pre-paint init hook
        self.assertNotIn("#8b949e", p)                 # a hardcoded grey is fully tokenised now
        # State | Activity two-column body + Pinned/Recent sidebar bands
        self.assertIn("class=statecol", p)
        self.assertIn("class=actcol", p)
        self.assertIn("◐ State", p)
        self.assertIn("secband", p)
        # Pull requests panel lives in the State column (before Activity), right after Progress
        self.assertIn("id=prpanel", p)
        self.assertLess(p.index("id=card_todos"), p.index("id=prpanel"))   # after Progress
        self.assertLess(p.index("id=prpanel"), p.index("class=actcol"))    # …still in the State column
        # Flags panel is opt-in: hidden card revealed by the header "🚩 Flag an issue" toggle,
        # and it sits above the State|Activity split.
        self.assertIn("id=flagbtn", p)
        self.assertIn("toggleFlags", p)
        self.assertIn("id=flagcard", p)
        self.assertLess(p.index("id=flagcard"), p.index("class=statecol"))  # above the split
        self.assertRegex(p, r"id=flagcard[^>]*style=display:none")          # hidden until toggled
        # Cross-session flag list: a flag raised on a session you aren't viewing was unreachable
        # before this panel. Lives in the sidebar (above the session list), opened by its own 🚩.
        self.assertIn("id=allflagsbtn", p)
        self.assertIn("toggleAllFlags", p)
        self.assertIn("id=allflags", p)
        self.assertLess(p.index("id=allflags "), p.index("id=slist"))        # above the session list
        self.assertRegex(p, r"id=allflags[^>]*style=display:none")           # opt-in, like the session panel
        self.assertIn("jumpToFlag", p)                                       # a row opens its session
        self.assertIn("class=flagbadge", p)                                  # 🚩N on a flagged sidebar row
        self.assertIn("open_flags", p)                                       # …fed by the server field, not re-derived
        # a session blocked on an unanswered question reads as waiting, never as "idle 26m ago"
        self.assertIn("waiting on you", p)
        self.assertIn("d.waiting", p)
        # every flag control stays usable from a phone/tunnel — flags are plain user data
        self.assertNotIn(".remote", p)
        # Background-work drawer adopts the sidebar's warm --side surface (palette parity, both themes)
        self.assertIn(".bgdrawer .card{background:var(--surface-sunken)}", p)
        self.assertIn(".bgdrawer .agent{background:var(--surface-sunken)}", p)
        # in-session search: box in the Activity column + results card + click-through wiring,
        # served from the local endpoint (usable on phone/tunnel — no host gating)
        self.assertIn("id=dq", p)                       # the in-session search input
        self.assertIn("id=dresults", p)                 # its results container
        self.assertIn("session_search", p)              # client calls the endpoint
        self.assertIn("SessionSearch.mount", p)         # hits render in the shared widget
        self.assertIn("_detailSearchMount", p)          # …mounted on Classic's results box
        # it's revealed by a 🔍 toggle next to the active badge (hidden until clicked, like the flag panel)
        self.assertIn("id=dsearchbtn", p)
        self.assertIn("toggleDetailSearch", p)
        self.assertLess(p.index("id=activebadge"), p.index("id=dsearchbtn"))   # button sits by the active status
        self.assertLess(p.index("id=dsearchbtn"), p.index("class=statecol"))   # …in the header, above the body
        # the search card spans BOTH columns above the State|Activity split, like the flag card
        self.assertIn('class="card span2" id=dsearchcard', p)                  # full-width card
        self.assertLess(p.index("id=dsearchcard"), p.index("class=statecol"))  # above the split
        self.assertRegex(p, r"id=dsearchcard[^>]*style=display:none")          # hidden until toggled
        self.assertLess(p.index("id=dq"), p.index("class=statecol"))           # the input lives in that card, not the columns
        # phone modal is a bottom sheet (full-width, anchored to the bottom edge), not a floating band
        self.assertIn("align-items:flex-end", p)
        # …sized in dvh (the actual visible height), so a large narration's header can't be pushed off the top
        self.assertIn("100dvh", p)
        self.assertIn("90dvh", p)
        # the modal body is the scroll region (min-height:0), so the header stays pinned & visible
        self.assertRegex(p, r"\.msgbody\{[^}]*min-height:0")
        self.assertRegex(p, r"\.modal \.mb\{[^}]*min-height:0")
        # each rendered code block carries its own ⧉ Copy button (like docs sites)
        self.assertIn("class=codecopy", p)          # the button markup in mdBlock's code-fence output
        self.assertIn("function copyCode", p)       # its click handler
        # popped-out "New tab" page carries the current theme + is tokenised (no hardcoded dark colours)
        self.assertIn("html${theme}", p)                # popOut stamps html.light onto the new tab
        # …and declares a viewport, else a large narration opened in a new tab renders at desktop width on mobile
        _po = p.index("html${theme}")
        self.assertIn("name=viewport", p[_po:_po + 220])
        self.assertIn(".pw h1{font:600 15px/1.3 inherit;color:var(--text-primary)", p)
        # Collapsible panels: every card header carries a chevron and toggles its own body.
        # One shared CSS rule + one delegated handler cover all panels (State/Activity/background) —
        # no per-panel duplication, and state lives on the static .card so it survives re-renders.
        self.assertIn(".card.collapsed>:not(h2){display:none", p)   # collapsed hides the body, keeps the header
        self.assertIn(".card>h2::before", p)                        # the chevron affordance
        self.assertIn("function toggleCard", p)                     # the shared toggle
        self.assertIn('.card>h2")', p)                              # delegated to every card header, not one panel
        # Mermaid fences render as diagrams, everywhere mdBlock renders markdown.
        # Hand-rolled SVG renders FIRST, synchronously — no mermaid.js needed for that
        # part, still zero-dep at parse time. mermaid.js itself IS now vendored (product
        # owner approved, conventions rule 2) but ONLY as a lazily-fetched /vendor/ asset
        # that upgrades the hand-rolled fallback in place — never a CDN, never loaded
        # eagerly (see TestMermaidVendorLoader in tests/test_mermaid.py for the lazy-load
        # assertion, and this file's own laziness proof would show no eager request).
        self.assertIn("function mermaidSvg", p)                     # the renderer is baked into the page
        self.assertIn("mermaidSvg(src)", p)                         # …and mdBlock's fence branch calls it
        self.assertIn(".mmd .mmdsvg{", p)                           # its styling came along
        self.assertIn(".mmdsvg .mmdn{fill:var(--surface-raised)", p)  # tokenised → readable in light and dark
        # Sequence diagrams share the dispatcher — same seam, second diagram type
        self.assertIn("function _mermaidSeqSvg", p)                 # the sequence renderer is baked in too
        self.assertIn(".mmdsvg .mmsp{fill:var(--surface-raised)", p)  # its participant boxes are tokenised
        # The REAL mermaid.js renderer — one shared function both UIs call, lazy-loaded
        # from the vendored (not CDN) path only when a diagram is about to render.
        self.assertIn("function renderMermaid(code, el)", p)
        self.assertIn('"/vendor/mermaid.min.js"', p)
        self.assertIn("function upgradeMermaidIn(root)", p)
        self.assertIn(".mmd-slot{display:contents}", p)


class TestSearchAllRanking(unittest.TestCase):
    """registry.search_all merges providers and ranks title matches first — across sources."""

    def setUp(self):
        self.snap = _snap()
        _empty_env()
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("s", "Deploy the widget", req="deploy the widget please", resp="on it")

    def tearDown(self):
        _restore(self.snap)

    def test_title_match_ranks_first(self):
        r = search_all("deploy the widget")
        self.assertTrue(r, "auggie session must be found")
        self.assertEqual(r[0]["id"], "auggie:s")
        self.assertTrue(r[0]["titleMatch"])

    def test_no_match_is_empty(self):
        self.assertEqual(search_all("zzznotfoundzzz"), [])

    def test_search_result_shape_identical_across_providers(self):
        """Every provider's search hit must carry the SAME keys. This is the exact
        shape that drifted: augment_ext used to emit {id, titleMatch, inQuery, mtime,
        text, source} while ClaudeProvider/AuggieProvider emitted {id, project, title,
        agent, matches, snippet, inQuery, titleMatch, mtime} — renderSide() (web/app.js)
        reads the latter, so the former rendered as "undefined×" search rows."""
        term = "reply"
        _write_claude("cq", 1)                                   # assistant text: "reply number 0"
        _write_auggie("aq2", "Some other title", req="do a reply please", resp="ok")
        _mk_augment_task(config.VSCODE_WS_ROOT, "wsx", "/tmp/projx", "tux", "please reply soon")

        res = search_all(term)
        by_source = {}
        for r in res:
            if r["id"].startswith("auggie:"):
                by_source.setdefault("auggie", r)
            elif r["id"].startswith("augment-vscode:"):
                by_source.setdefault("augment-vscode", r)
            elif r["id"] == "cq":
                by_source.setdefault("claude", r)

        self.assertEqual(set(by_source), {"claude", "auggie", "augment-vscode"},
                          "fixture must be found via all three providers")
        expected = {"id", "project", "title", "agent", "matches", "snippet",
                    "inQuery", "titleMatch", "mtime", "hidden"}
        for name, r in by_source.items():
            self.assertEqual(set(r.keys()), expected, "shape mismatch for %s" % name)


class TestServerEndToEnd(unittest.TestCase):
    """Boot the real server on an ephemeral port and exercise the routes."""

    def setUp(self):
        self.snap = _snap()
        _empty_env()
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        _restore(self.snap)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def _post(self, path, payload):
        body = json.dumps(payload).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        r = c.getresponse()
        resp = r.read()
        c.close()
        return r.status, json.loads(resp)

    def test_agent_report_session_agent_and_page(self):
        from tests.test_narration import agent_report_rows
        folder = os.path.join(config.PROJECTS, "project")
        os.makedirs(os.path.join(folder, "sess", "subagents"))
        with open(os.path.join(folder, "sess.jsonl"), "w") as f:
            for row in agent_report_rows():
                f.write(json.dumps(row) + "\n")
        with open(os.path.join(folder, "sess", "subagents", "agent-a.jsonl"), "w") as f:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "SubagentHandback", "input": {"message": "alpha report"}}]}}) + "\n")
        st, body = self._get('/api/session?id=sess')
        self.assertEqual(st, 200)
        self.assertTrue(any(x.get('from_agent', {}).get('aid') == 'a' for x in json.loads(body)['narrative']))
        st, body = self._get('/api/agent?id=sess&agent=a')
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)['report'], 'alpha report')
        st, body = self._get('/')
        self.assertEqual(st, 200)
        self.assertIn(b'cr-amap-now', body)
        self.assertIn(b'crd-entry-agentmsg', body)
        self.assertNotIn(b'.remote', body)

    def test_serves_page(self):
        st, body = self._get("/")
        self.assertEqual(st, 200)
        self.assertIn(b"<!doctype", body.lower())
        self.assertIn(b"Bob - The Builder", body)

    def test_served_page_includes_unified_header_search(self):
        st, body = self._get('/')
        self.assertEqual(st, 200)
        self.assertTrue(b"id: 'cr-topsearch-input'" in body)
        self.assertTrue(b'cr-topsearch-pop' in body)
        self.assertFalse(b'function railRowsFor(' in body)

    def test_page_is_not_cached(self):
        # the page is rebuilt at each restart; without no-store a plain reload serves the
        # stale cached doc and new UI never shows. Assert the freshness header is present.
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/")
        r = c.getresponse()
        r.read()
        cc = r.getheader("Cache-Control")
        c.close()
        self.assertEqual(cc, "no-store")

    def test_api_list_is_json(self):
        st, body = self._get("/api/list")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), [])          # empty env -> no sessions

    def test_api_list_includes_auggie(self):
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("s", "Hello world")
        st, body = self._get("/api/list")
        self.assertEqual(st, 200)
        ids = [s["id"] for s in json.loads(body)]
        self.assertIn("auggie:s", ids)

    def test_api_session_carries_heartbeat_and_page_has_panel(self):
        """Heartbeat is a shared-shape field served on /api/session for any provider, and the SPA
        ships the panel that renders it (server field + client reader — conventions 4/5)."""
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("hb", "Hello heartbeat")
        st, body = self._get("/api/session?id=auggie:hb")
        self.assertEqual(st, 200)
        hb = json.loads(body)["heartbeat"]
        self.assertIn("total", hb)
        self.assertEqual(set(hb["total"]), {"out", "fresh", "cache", "calls"})
        st, page = self._get("/")
        self.assertIn(b'data-panel="heartbeat"', page)

    def test_api_session_missing_is_404(self):
        st, _ = self._get("/api/session?id=no-such-session-xyz")
        self.assertEqual(st, 404)

    def test_api_search_is_json(self):
        st, body = self._get("/api/search?q=zzznotfound")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), [])

    def test_api_session_search_finds_prompt(self):
        # end-to-end over parse_any: an Auggie session's own prompt is searchable in-session
        _write_auggie("ss", "Widget", req="deploy the widget now", resp="done")
        st, body = self._get("/api/session_search?id=auggie:ss&q=deploy%20widget")
        self.assertEqual(st, 200)
        hits = json.loads(body)["hits"]
        self.assertTrue(any(h["kind"] == "prompt" and "widget" in h["text"] for h in hits))

    def test_api_session_search_empty_query_is_empty(self):
        _write_auggie("ss2", "Widget", req="deploy the widget", resp="done")
        st, body = self._get("/api/session_search?id=auggie:ss2&q=")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["hits"], [])

    def test_api_session_search_missing_session_is_empty(self):
        st, body = self._get("/api/session_search?id=no-such-xyz&q=hello")
        self.assertEqual(st, 200)          # parse_any returns None -> clean empty result, not a 500
        self.assertEqual(json.loads(body)["hits"], [])

    def test_unknown_route_404(self):
        st, _ = self._get("/api/nope")
        self.assertEqual(st, 404)

    def test_notes_add_and_delete(self):
        # add two notes
        st, j = self._post("/api/notes", {"session": "sess-x", "text": "first plan"})
        self.assertEqual(st, 200)
        self.assertEqual(_texts(j), ["first plan"])

        st, j = self._post("/api/notes", {"session": "sess-x", "text": "second plan"})
        self.assertEqual(st, 200)
        self.assertEqual(_texts(j), ["first plan", "second plan"])

        # delete index 0 (first note)
        st, j = self._post("/api/notes/delete", {"session": "sess-x", "index": 0})
        self.assertEqual(st, 200)
        self.assertEqual(_texts(j), ["second plan"])

        # delete the last note — stack cleaned up
        st, j = self._post("/api/notes/delete", {"session": "sess-x", "index": 0})
        self.assertEqual(st, 200)
        self.assertEqual(_texts(j), [])

    def test_notes_push_then_drain(self):
        for t in ("one", "two", "three"):
            self._post("/api/notes", {"session": "sess-p", "text": t})

        # nothing queued yet -> the drain hands back nothing
        st, j = self._post("/api/notes/next", {"session": "sess-p"})
        self.assertEqual((st, j["note"]), (200, None))

        # queue the 2nd and 3rd; the drain serves them oldest-first, not click-order
        self._post("/api/notes/push", {"session": "sess-p", "index": 2})
        st, j = self._post("/api/notes/push", {"session": "sess-p", "index": 1})
        self.assertEqual([n["pushed"] for n in j["notes"]], [False, True, True])

        st, j = self._post("/api/notes/next", {"session": "sess-p"})
        self.assertEqual(j["note"], "two")                       # oldest queued wins
        st, j = self._post("/api/notes/next", {"session": "sess-p"})
        self.assertEqual(j["note"], "three")
        st, j = self._post("/api/notes/next", {"session": "sess-p"})
        self.assertIsNone(j["note"])                             # delivered notes leave the stack

        # the un-pushed one is untouched
        st, j = self._post("/api/notes/delete", {"session": "sess-p", "index": 99})
        self.assertEqual(_texts(j), ["one"])

    def test_queued_note_and_claimed_hook_drain(self):
        from bob import store
        st, j = self._post("/api/notes", {"session": "claim-test", "text": "one", "pushed": True})
        self.assertEqual(st, 200)
        self.assertTrue(j["notes"][0]["pushed"])
        self.assertEqual(store.claim_next_note("claim-test", "token", time.time()), "one")
        st, j = self._post("/api/notes/next", {"session": "claim-test"})
        self.assertEqual((st, j["note"]), (200, None))
        store.release_claim("claim-test", "token")
        st, j = self._post("/api/notes/next", {"session": "claim-test"})
        self.assertEqual((st, j["note"]), (200, "one"))

    def test_notes_push_toggles_off(self):
        self._post("/api/notes", {"session": "sess-q", "text": "maybe"})
        self._post("/api/notes/push", {"session": "sess-q", "index": 0})
        st, j = self._post("/api/notes/push", {"session": "sess-q", "index": 0})
        self.assertEqual([n["pushed"] for n in j["notes"]], [False])
        st, j = self._post("/api/notes/next", {"session": "sess-q"})
        self.assertIsNone(j["note"])                             # un-queued stays put

    def test_notes_push_bad_input_rejected(self):
        self._post("/api/notes", {"session": "sess-r", "text": "n"})
        for bad in ({"session": "sess-r", "index": 9},            # past the end
                    {"session": "sess-r", "index": -1},           # negative
                    {"session": "sess-r", "index": "0"},          # not an int
                    {"session": "sess-r"},                        # no index at all
                    {"index": 0},                                 # no session
                    {"session": "never-seen", "index": 0}):       # unknown session
            st, _ = self._post("/api/notes/push", bad)
            self.assertEqual(st, 400, bad)
        # …and the note it couldn't touch is unchanged, still un-queued
        st, j = self._post("/api/notes/delete", {"session": "sess-r", "index": 99})
        self.assertEqual([(n["text"], n["pushed"]) for n in j["notes"]], [("n", False)])

    def test_route_accepts_note_id_and_refuses_sending(self):
        from bob import store
        sid = "note-id-route"
        store.save_notes({sid: ["legacy"]})
        for route in ("/api/notes/push", "/api/notes/delete"):
            st, j = self._post(route, {"session": sid, "id": "../x"})
            self.assertEqual(st, 400)
        st, j = self._post("/api/notes/push", {"session": sid, "id": "i0"})
        self.assertEqual(st, 409)
        note_id = j["notes"][0]["id"]
        self.assertRegex(note_id, r"^[0-9a-f]{12}$")
        st, j = self._post("/api/notes/push", {"session": sid, "id": note_id})
        self.assertEqual(st, 200)
        self.assertTrue(j["notes"][0]["pushed"])
        self.assertEqual(store.claim_next_note(sid, "t", 1), "legacy")
        self.assertTrue(store.mark_sending(sid, "t", 2, 10, "turn"))
        for route in ("/api/notes/push", "/api/notes/delete"):
            for selector in ({"id": note_id}, {"index": 0}):
                st, j = self._post(route, {"session": sid, **selector})
                self.assertEqual((st, j["error"]), (409, "too late: being typed"))

    def _hook(self, payload, port=None):
        """Run the real Stop hook against this test server, exactly as Claude Code would:
        hook JSON on stdin, decision JSON on stdout."""
        env = dict(os.environ, PORT=str(port if port is not None else self.port))
        env.pop("BOB_AUTH", None)
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "hooks", "drain-notes.py")
        p = subprocess.run([sys.executable, script], input=json.dumps(payload).encode(),
                           capture_output=True, env=env, timeout=20)
        return p.returncode, p.stdout.decode().strip()

    def test_stop_hook_delivers_a_pushed_note(self):
        self._post("/api/notes", {"session": "hooked", "text": "kept quiet"})
        self._post("/api/notes", {"session": "hooked", "text": "deliver me"})
        self._post("/api/notes/push", {"session": "hooked", "index": 1})

        rc, out = self._hook({"session_id": "hooked", "hook_event_name": "Stop",
                              "stop_hook_active": False})
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"decision": "block", "reason": TRACKER_LINE_PREFIX + "deliver me"})

        # delivered once and only once — the next turn ends normally
        rc, out = self._hook({"session_id": "hooked", "stop_hook_active": False})
        self.assertEqual((rc, out), (0, ""))
        # the un-pushed note is still sitting in the stack, untouched
        st, j = self._post("/api/notes/delete", {"session": "hooked", "index": 99})
        self.assertEqual(_texts(j), ["kept quiet"])

    def test_wake_hooks_reach_a_session_that_stop_never_will(self):
        """The bug this closes: an IDLE session ends no further turn, so Stop alone leaves a
        pushed note queued forever. UserPromptSubmit/SessionStart are the wake paths, and they
        inject context (not a turn decision) — a different output shape off the same drain."""
        for event in ("UserPromptSubmit", "SessionStart"):
            self._post("/api/notes", {"session": "idle", "text": "look at %s" % event})
            self._post("/api/notes/push", {"session": "idle", "index": 0})
            rc, out = self._hook({"session_id": "idle", "hook_event_name": event})
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out), {"hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": "Queued note from the bob dashboard: look at %s" % event}})
            # one drain per wake — the note is gone, not re-injected on the next prompt
            self.assertEqual(self._hook({"session_id": "idle", "hook_event_name": event}), (0, ""))

    def test_hook_finds_a_server_that_fell_back_off_8790(self):
        """bind() walks past a busy 8790, so the hook must read the port the server actually
        published — assuming the default silently queries whatever else owns 8790, forever."""
        self._post("/api/notes", {"session": "moved", "text": "found you"})
        self._post("/api/notes/push", {"session": "moved", "index": 0})

        config.PORT_FILE = tempfile.mktemp()
        _server.publish_endpoint(self.port)                  # what run() does at startup
        self.assertEqual(open(config.PORT_FILE).read(), str(self.port))

        # no PORT env at all — discovery has to come from the published file
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "hooks", "drain-notes.py")
        real = os.path.join(os.path.dirname(script), "..", "bob", "port")
        os.makedirs(os.path.dirname(real), exist_ok=True)
        had = os.path.exists(real)
        prev = open(real).read() if had else None
        try:
            open(real, "w").write(str(self.port))
            env = {k: v for k, v in os.environ.items() if k not in ("PORT", "BOB_AUTH")}
            p = subprocess.run([sys.executable, script],
                               input=json.dumps({"session_id": "moved",
                                                 "hook_event_name": "Stop"}).encode(),
                               capture_output=True, env=env, timeout=20)
            self.assertEqual(json.loads(p.stdout.decode()),
                             {"decision": "block", "reason": TRACKER_LINE_PREFIX + "found you"})
        finally:
            if had:
                open(real, "w").write(prev)
            else:
                os.remove(real)

    def test_publish_endpoint_survives_an_unwritable_location(self):
        # a read-only install must still serve — publishing is best-effort only
        d = os.path.join(tempfile.mkdtemp(), "no-such-dir")
        config.PORT_FILE, config.TOKEN_FILE = os.path.join(d, "port"), os.path.join(d, "token")
        _server.publish_endpoint(1234)      # must not raise

    def test_hook_logs_why_a_delivery_failed_instead_of_vanishing(self):
        """Silence toward the turn is correct; silence toward the user is what made three
        separate faults each look like 'nothing queued'. A failed attempt must say why."""
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "hooks", "drain-notes.py")
        log = os.path.join(os.path.dirname(script), "..", "bob", "drain.log")
        before = open(log).read() if os.path.exists(log) else None
        dead = socket.socket(); dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]; dead.close()
        try:
            if os.path.exists(log):
                os.remove(log)
            env = dict(os.environ, PORT=str(port))
            env.pop("BOB_AUTH", None)
            p = subprocess.run([sys.executable, script],
                               input=json.dumps({"session_id": "s", "hook_event_name": "Stop"}).encode(),
                               capture_output=True, env=env, timeout=20)
            self.assertEqual((p.returncode, p.stdout.decode().strip()), (0, ""))   # still silent to the turn
            self.assertIn("cannot reach", open(log).read())                        # …but not to the user
        finally:
            if before is None:
                if os.path.exists(log):
                    os.remove(log)
            else:
                open(log, "w").write(before)

    def test_hook_ignores_events_it_was_not_wired_for(self):
        # a stray registration (PreToolUse, a future event) must not silently eat a queued note
        self._post("/api/notes", {"session": "stray", "text": "still mine"})
        self._post("/api/notes/push", {"session": "stray", "index": 0})
        self.assertEqual(self._hook({"session_id": "stray", "hook_event_name": "PreToolUse"}), (0, ""))
        st, j = self._post("/api/notes/next", {"session": "stray"})
        self.assertEqual(j["note"], "still mine")   # never drained by the wrong event

    def test_stop_hook_stays_silent_on_every_no_op(self):
        self._post("/api/notes", {"session": "quiet", "text": "never pushed"})
        for payload, why in (
                ({"session_id": "quiet", "stop_hook_active": False}, "queued nothing"),
                ({"session_id": "quiet", "stop_hook_active": True}, "already inside an injected turn"),
                ({"stop_hook_active": False}, "no session_id"),
                ({}, "empty payload")):
            self.assertEqual(self._hook(payload), (0, ""), why)

    def test_stop_hook_never_stalls_a_turn_when_bob_is_down(self):
        # closed port: the hook must fail open (exit 0, no output), not hang or error the turn
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]
        dead.close()
        self.assertEqual(self._hook({"session_id": "x"}, port=port), (0, ""))
        self.assertEqual(self._hook("not json at all"), (0, ""))

    def test_push_when_tells_the_truth_per_session(self):
        """The UI must not promise 'lands this turn' to a session with no turn in flight —
        so the DETAIL dict carries the delivery expectation, for both providers."""
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("aw", "Auggie one")
        _write_claude("live", 1)
        _write_claude("idle", 1)
        stale = time.time() - (config.LIVE_WINDOW + 60)
        os.utime(os.path.join(config.PROJECTS, "proj", "idle.jsonl"), (stale, stale))
        _claude._META_CACHE.clear()

        def when(sid):
            st, body = self._get("/api/session?id=" + sid)
            self.assertEqual(st, 200)
            return json.loads(body)["push_when"]

        self.assertEqual(when("live"), "turn")        # live -> its next turn-end delivers
        self.assertEqual(when("idle"), "wake")        # idle -> waits for the next prompt/resume
        self.assertEqual(when("auggie:aw"), "none")   # no hook at all -> deliver by hand

    def test_note_count_on_the_shared_list_dict(self):
        """The sidebar 📝 badge reads note_count off the LIST dict — filled for both producers,
        and it must survive the stored-note shape (a drain drops the count back)."""
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("an", "Auggie one")
        _write_claude("cl", 1)

        def counts():
            _auggie._AUGGIE_LIST_CACHE.clear()
            _claude._META_CACHE.clear()
            st, body = self._get("/api/list")
            self.assertEqual(st, 200)
            return {s["id"]: s["note_count"] for s in json.loads(body)}

        self.assertEqual(counts(), {"auggie:an": 0, "cl": 0})   # present and zero for both
        for sid in ("auggie:an", "cl"):
            self._post("/api/notes", {"session": sid, "text": "a"})
            self._post("/api/notes", {"session": sid, "text": "b"})
            self._post("/api/notes/push", {"session": sid, "index": 0})
        self.assertEqual(counts(), {"auggie:an": 2, "cl": 2})   # queued notes still count
        for sid in ("auggie:an", "cl"):
            self._post("/api/notes/next", {"session": sid})
        self.assertEqual(counts(), {"auggie:an": 1, "cl": 1})   # delivered ones stop counting

    def test_notes_drain_unknown_session_is_empty(self):
        # the hook fires at the end of EVERY turn, so the no-notes case is the common one
        st, j = self._post("/api/notes/next", {"session": "never-seen"})
        self.assertEqual((st, j["note"]), (200, None))
        st, j = self._post("/api/notes/next", {})
        self.assertEqual((st, j["note"]), (200, None))

    def test_notes_legacy_strings_upgrade(self):
        # notes.json written before push existed: bare strings, not dicts
        with open(config.NOTES_FILE, "w") as fh:
            json.dump({"sess-old": ["written by an older build"]}, fh)
        st, j = self._post("/api/notes/push", {"session": "sess-old", "index": 0})
        self.assertEqual(st, 200)
        st, j = self._post("/api/notes/next", {"session": "sess-old"})
        self.assertEqual(j["note"], "written by an older build")

    def test_notes_empty_text_rejected(self):
        st, j = self._post("/api/notes", {"session": "sess-y", "text": "   "})
        self.assertEqual(st, 400)

    def test_notes_missing_session_rejected(self):
        st, j = self._post("/api/notes", {"text": "oops"})
        self.assertEqual(st, 400)

    def test_flag_open_count_reaches_the_session_list(self):
        """The whole 🚩 wiring over real HTTP: raise → counted on /api/list → resolve → uncounted.

        _empty_env() does NOT repoint FLAGS_FILE, so set it here — otherwise this test would
        write into the user's own flags.json.
        """
        config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("s", "Hello world")

        def _entry():
            _auggie._AUGGIE_LIST_CACHE.clear()
            st, body = self._get("/api/list")
            self.assertEqual(st, 200)
            return {s["id"]: s for s in json.loads(body)}["auggie:s"]

        self.assertEqual(_entry()["open_flags"], 0)            # present and zero before any flag

        st, flag = self._post("/api/flags", {"session": "auggie:s", "project": "x", "note": "a gap"})
        self.assertEqual(st, 201)
        self.assertEqual(_entry()["open_flags"], 1)            # the id the client posts == the list id

        st, _ = self._post("/api/flags/resolve", {"id": flag["id"]})
        self.assertEqual(st, 200)
        self.assertEqual(_entry()["open_flags"], 0)            # resolved flags stop counting

        st, body = self._get("/api/flags")                     # …but stay listable cross-session
        self.assertEqual([f["note"] for f in json.loads(body)], ["a gap"])

    def test_api_session_carries_waiting(self):
        """`waiting` must be on the DETAIL dict for both providers — the header renders off it."""
        os.makedirs(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks"))
        open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w").write('{"indexingAllowDirs":["/x"]}')
        _write_auggie("plain", "Nothing pending")
        st, body = self._get("/api/session?id=auggie:plain")
        self.assertEqual(st, 200)
        self.assertIs(json.loads(body)["waiting"], False)

        json.dump({"sessionId": "blocked", "modified": "2026-06-27T05:48:03Z", "customTitle": "Blocked",
                   "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z",
                                    "exchange": {"request_message": "which?", "response_text": "asking",
                                                 "response_nodes": [{"tool_use": {"tool_name": "ask-user",
                                                                     "tool_use_id": "w1"}}]}}]},
                  open(os.path.join(config.AUGGIE_SESSIONS, "blocked.json"), "w"))
        st, body = self._get("/api/session?id=auggie:blocked")
        self.assertEqual(st, 200)
        self.assertIs(json.loads(body)["waiting"], True)

        _write_claude("csess", 2)
        st, body = self._get("/api/session?id=csess")
        self.assertEqual(st, 200)
        self.assertIs(json.loads(body)["waiting"], False)   # Claude fills the same key

    def test_notes_invalid_index_is_noop(self):
        self._post("/api/notes", {"session": "sess-z", "text": "note"})
        # out-of-range index: no crash, note still there
        st, j = self._post("/api/notes/delete", {"session": "sess-z", "index": 99})
        self.assertEqual(st, 200)
        self.assertEqual(_texts(j), ["note"])

    # -- the sidebar's session-less terminal picker: GET /api/term/cwds, POST /api/term/pty
    # with {cwd, mode} and no `session` at all -- see term_vt.term_cwds/open_pty's docstrings.

    def _write_claude_session_at(self, sid, cwd, mtime=None):
        """A minimal Claude session file with a REAL, existing `cwd` -- unlike the module-level
        `_write_claude()` helper (which hardcodes cwd="/x"), /api/term/cwds requires the
        directory to actually exist on disk, so this points it at a real one."""
        d = os.path.join(config.PROJECTS, "proj-" + sid)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, sid + ".jsonl")
        with open(path, "w") as fh:
            fh.write(json.dumps({"type": "user", "cwd": cwd,
                                  "message": {"role": "user", "content": "go"}}) + "\n")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_term_cwds_live_lists_real_existing_dirs_most_recent_first(self):
        """GET /api/term/cwds over real HTTP -- built from registry.all_sessions() (the shared
        seam, conventions rule 3), most-recently-used first, dropping a cwd that no longer
        exists on disk."""
        old_dir = tempfile.mkdtemp()
        new_dir = tempfile.mkdtemp()
        gone_dir = tempfile.mkdtemp()
        os.rmdir(gone_dir)          # a cwd that no longer exists on disk
        now = time.time()
        self._write_claude_session_at("s-old", old_dir, now - 100)
        self._write_claude_session_at("s-new", new_dir, now - 10)
        self._write_claude_session_at("s-gone", gone_dir, now - 1)

        st, body = self._get("/api/term/cwds")
        self.assertEqual(st, 200)
        cwds = json.loads(body)["cwds"]
        real_paths = [os.path.realpath(c["path"]) for c in cwds]

        self.assertIn(os.path.realpath(new_dir), real_paths)
        self.assertIn(os.path.realpath(old_dir), real_paths)
        self.assertNotIn(os.path.realpath(gone_dir), real_paths)   # dropped: no longer exists
        idx = {p: i for i, p in enumerate(real_paths)}
        self.assertLess(idx[os.path.realpath(new_dir)], idx[os.path.realpath(old_dir)])  # newest first

    def test_open_pty_cwd_form_live_spawns_in_the_given_directory(self):
        """POST /api/term/pty accepts {cwd, mode} with NO `session` at all -- proven end-to-end
        over a real HTTP round trip, not just the unit-level _FakeHandler calls in
        test_term_vt.py: the spawned shell's own `Pty.cwd` is exactly the directory asked for."""
        from bob import term_vt
        d = tempfile.mkdtemp()
        st, j = self._post("/api/term/pty", {"cwd": d, "cols": 40, "rows": 10, "mode": "cwd"})
        self.assertEqual(st, 200)
        pt = term_vt.PTYS.get(j["tty"])
        try:
            self.assertIsNotNone(pt)
            self.assertEqual(pt.cwd, d)
        finally:
            if pt is not None:
                pt.kill()          # real spawned shell -- don't leak the process

    def test_open_pty_cwd_form_live_rejects_bad_paths_and_bare_resume(self):
        st, j = self._post("/api/term/pty", {"cwd": "/no/such/bob-test-dir", "mode": "cwd"})
        self.assertEqual(st, 400)

        f = tempfile.mktemp()
        open(f, "w").write("x")
        st, j = self._post("/api/term/pty", {"cwd": f, "mode": "cwd"})   # a file, not a directory
        self.assertEqual(st, 400)

        st, j = self._post("/api/term/pty", {"cwd": tempfile.mkdtemp(), "mode": "resume"})
        self.assertEqual(st, 400)          # resume is meaningless without a session
        self.assertIn("session", j["error"])

    def test_resume_twice_real_spawn_yields_one_terminal(self):
        """Real ptys, real HTTP (the eval for the terminal-resume regression): Resume of one session,
        a double POST and a second Resume all end with ONE listed terminal and one tty. Hermetic: a
        tmp HOME and no ENV, so `/bin/sh -l` sources nobody's profile; the "claude" typed into the
        root shell is a sleeping python."""
        import uuid
        from bob import term_gate, term_vt
        root = os.path.realpath(tempfile.mkdtemp())
        home = os.path.realpath(tempfile.mkdtemp())
        sid = str(uuid.uuid4())
        env = {"SHELL": "/bin/sh", "HOME": home}
        removed = {k: os.environ.pop(k) for k in ("ENV",) if k in os.environ}
        t0, a0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, ""
        ptys0 = set(term_vt.PTYS)
        try:
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(term_gate, "resume_argv",
                                      side_effect=lambda s: [sys.executable, "-c", "import time;time.sleep(30)"]), \
                    mock.patch.object(term_gate, "session_cwd", side_effect=lambda s, resume=False: root), \
                    mock.patch.object(term_gate, "recorded_run_dir", side_effect=lambda s, meta=None: ("", "")):
                body = {"session": sid, "mode": "resume", "cols": 80, "rows": 24}
                st, first = self._post("/api/term/pty", body)
                self.assertEqual(st, 200, first)
                out = []
                ts = [threading.Thread(target=lambda: out.append(self._post("/api/term/pty", body)))
                      for _ in range(2)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(15)
                st2, again = self._post("/api/term/pty", body)
                rows, stable_since, deadline = None, None, time.time() + 10
                while time.time() < deadline:
                    _, data = self._get("/api/term/list")
                    now = sorted(t["tty"] for t in json.loads(data)["terminals"] if t["tty"] not in ptys0)
                    if now != rows:
                        rows, stable_since = now, time.time()
                    elif time.time() - stable_since >= 1.0:
                        break
                    time.sleep(0.1)
            self.assertEqual(st2, 200, again)
            self.assertEqual([s_ for s_, _ in out], [200, 200], out)
            self.assertEqual({first["tty"], again["tty"]} | {j["tty"] for _, j in out}, {first["tty"]})
            self.assertEqual(rows, [first["tty"]], "one Resume must be ONE terminal")
            fp = term_vt.PTYS[first["tty"]]
            end = time.time() + 20
            while time.time() < end and term_vt._fg_pgid(fp) == fp.pid:
                time.sleep(0.2)
            self.assertNotEqual(term_vt._fg_pgid(fp), fp.pid, "claude (the stand-in) was started in the root shell")
            self.assertEqual(fp.fg["session"], sid)
        finally:
            for k, v in removed.items():
                os.environ[k] = v
            config.TERMINAL, config.AUTH = t0, a0
            for tid in list(term_vt.PTYS):
                if tid not in ptys0:
                    try:
                        term_vt.PTYS[tid].kill()
                    except Exception:
                        pass
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(home, ignore_errors=True)


class TestTermCountBadge(unittest.TestCase):
    """The sidebar's "☰ Manage terminals" badge (bob/web/ext_launch.js) folds the live
    terminal count into /api/list's response as an X-Term-Count header -- the same
    header-not-body trick X-Server-Now uses (see test_liveness_clock.py and the comment at the
    /api/list route + server._term_count() in bob/server.py), so the sidebar reads it off
    the poll it already makes instead of a second timer hitting GET /api/term/list. Real HTTP,
    real spawned PTYs -- not a stubbed count."""

    def setUp(self):
        self.snap = _snap()
        _empty_env()
        self._terminal0, self._auth0 = config.TERMINAL, config.AUTH
        config.TERMINAL, config.AUTH = True, ""     # loopback + terminal on -> the count is live
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        config.TERMINAL, config.AUTH = self._terminal0, self._auth0
        _restore(self.snap)

    def _headers(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        r.read()
        h = dict(r.getheaders())
        c.close()
        return h

    def _post(self, path, payload):
        body = json.dumps(payload).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        r = c.getresponse()
        resp = json.loads(r.read())
        c.close()
        return r.status, resp

    def test_zero_when_nothing_running(self):
        h = self._headers("/api/list")
        self.assertEqual(h.get("X-Term-Count"), "0")

    def test_count_reflects_real_live_terminals_and_excludes_finished(self):
        from bob import term_vt
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        st, j1 = self._post("/api/term/pty", {"cwd": d1, "cols": 40, "rows": 10, "mode": "cwd"})
        self.assertEqual(st, 200)
        st, j2 = self._post("/api/term/pty", {"cwd": d2, "cols": 40, "rows": 10, "mode": "cwd"})
        self.assertEqual(st, 200)
        try:
            self.assertEqual(self._headers("/api/list").get("X-Term-Count"), "2")

            pt1 = term_vt.PTYS.get(j1["tty"])
            self.assertIsNotNone(pt1)
            pt1.kill()
            for _ in range(100):          # the reader thread marks .done asynchronously
                if pt1.done:
                    break
                time.sleep(0.05)
            self.assertTrue(pt1.done, "the killed terminal never finished")

            # the finished one no longer counts -- a bare "still 2" would mean _live_count()
            # (or the reap it doesn't need) is being miscounted
            self.assertEqual(self._headers("/api/list").get("X-Term-Count"), "1")
        finally:
            for j in (j1, j2):
                pt = term_vt.PTYS.get(j["tty"])
                if pt is not None and not pt.done:
                    pt.kill()

    def test_body_shape_is_unchanged_a_bare_array(self):
        # the count rides the header, exactly like X-Server-Now -- /api/list's body must stay a
        # bare array, not gain a sibling key (that would break every existing consumer/test).
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/list")
        r = c.getresponse()
        body = r.read()
        c.close()
        self.assertIsInstance(json.loads(body), list)

    def test_header_omitted_when_terminal_disabled(self):
        config.TERMINAL = False
        h = self._headers("/api/list")
        self.assertNotIn("X-Term-Count", h)


class TestTermCountGating(unittest.TestCase):
    """server._term_count()'s degrade-to-None branches, exercised directly rather than over full
    HTTP (TestTermCountBadge above already proves the header round-trips) -- this is the branch
    that will silently rot if nothing pins it: reachable beyond loopback with no BOB_AUTH
    must degrade exactly like GET /api/term/list's own term_gate.guard() does, since a count
    promising a working "Manage terminals" panel that then 403s on click would be worse than no
    badge at all."""

    def setUp(self):
        self._terminal0 = config.TERMINAL
        self._auth0 = config.AUTH
        self._bind0 = config.BIND_HOST

    def tearDown(self):
        config.TERMINAL = self._terminal0
        config.AUTH = self._auth0
        config.BIND_HOST = self._bind0

    def test_none_when_terminal_disabled(self):
        config.TERMINAL = False
        self.assertIsNone(_server._term_count())

    def test_none_when_terminal_disabled_even_if_otherwise_allowed(self):
        config.TERMINAL = False
        config.BIND_HOST = "127.0.0.1"
        config.AUTH = ""
        self.assertIsNone(_server._term_count())

    def test_none_when_reachable_beyond_loopback_without_auth(self):
        config.TERMINAL = True
        config.BIND_HOST = "0.0.0.0"
        config.AUTH = ""
        self.assertIsNone(_server._term_count())

    def test_an_int_when_reachable_beyond_loopback_with_auth_configured(self):
        config.TERMINAL = True
        config.BIND_HOST = "0.0.0.0"
        config.AUTH = "u:p"
        self.assertIsInstance(_server._term_count(), int)

    def test_an_int_on_the_default_loopback_config(self):
        config.TERMINAL = True
        config.BIND_HOST = "127.0.0.1"
        config.AUTH = ""
        self.assertIsInstance(_server._term_count(), int)

    def test_count_acquires_the_module_lock(self):
        # _term_count() reads term_vt.PTYS via term_vt._live_count(), which just iterates the
        # dict -- and PTYS is mutated from other request threads by open_pty()/_reap()
        # (ThreadingHTTPServer). term_vt's own discipline (see _live_list()'s docstring, "Call
        # under _LOCK", and the pre-existing caller at term_vt.py ~2079-2081) says that read must
        # happen under term_vt._LOCK. The actual race -- a RuntimeError from a dict resize
        # mid-iteration -- isn't reliably reproducible under the GIL (a tight loop of concurrent
        # mutators can run clean for a long time), so instead of chasing a flaky repro this pins
        # the CONTRACT: swap in an instrumented lock standing in for term_vt._LOCK and assert
        # _term_count() actually acquires it. Removing the `with term_vt._LOCK:` wrapper around
        # the call makes this go red even though the underlying race stays silent.
        from bob import term_vt
        config.TERMINAL = True
        config.BIND_HOST = "127.0.0.1"
        config.AUTH = ""

        real_lock = term_vt._LOCK
        acquired = []

        class _SpyLock:
            def __enter__(self):
                acquired.append(True)
                return real_lock.__enter__()

            def __exit__(self, *exc):
                return real_lock.__exit__(*exc)

        term_vt._LOCK = _SpyLock()
        try:
            result = _server._term_count()
        finally:
            term_vt._LOCK = real_lock

        self.assertIsInstance(result, int)
        self.assertTrue(acquired, "_term_count() must acquire term_vt._LOCK while reading PTYS "
                                   "-- iterating the dict unlocked can raise RuntimeError under "
                                   "a concurrent open_pty()/_reap() mutation")


class TestBasicAuth(unittest.TestCase):
    """config.AUTH gates every route with HTTP Basic Auth; empty (default) lets all through."""

    def setUp(self):
        self.snap = _snap()
        _empty_env()
        self._auth0 = config.AUTH
        config.AUTH = "alice:s3cret"          # read live by the Handler
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        config.AUTH = self._auth0
        self.srv.shutdown()
        self.srv.server_close()
        _restore(self.snap)

    def _get(self, path, cred=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdr = {}
        if cred is not None:
            hdr["Authorization"] = "Basic " + base64.b64encode(cred.encode()).decode()
        c.request("GET", path, headers=hdr)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_unauth_html_serves_login_page(self):
        st, body = self._get("/")                     # a styled page, NOT the browser Basic dialog
        self.assertEqual(st, 200)
        self.assertIn(b"Unlock dashboard", body)      # the login form
        self.assertNotIn(b"Cloudflare", body)         # no transport name leaked
        self.assertNotIn(b"Tunnel", body)

    def test_unauth_api_is_401(self):
        self.assertEqual(self._get("/api/list")[0], 401)

    def test_basic_reaches_dashboard(self):
        st, body = self._get("/", "alice:s3cret")     # curl -u path still works
        self.assertEqual(st, 200)
        self.assertIn(b"Bob - The Builder", body)
        self.assertNotIn(b"Unlock dashboard", body)   # the app, not the login page

    def test_login_cookie_flow(self):
        # POST /login with good creds sets a signed cookie; the cookie alone then grants the dashboard.
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/login", body=json.dumps({"user": "alice", "pass": "s3cret"}),
                  headers={"Content-Type": "application/json"})
        r = c.getresponse(); r.read(); setc = r.getheader("Set-Cookie"); c.close()
        self.assertIn("ai_auth=", setc or "")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/", headers={"Cookie": setc.split(";")[0]})
        r = c.getresponse(); body = r.read(); st = r.status; c.close()
        self.assertEqual(st, 200)
        self.assertIn(b"Bob - The Builder", body)
        self.assertNotIn(b"Unlock dashboard", body)

    def test_login_bad_creds_401_no_cookie(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/login", body=json.dumps({"user": "alice", "pass": "nope"}),
                  headers={"Content-Type": "application/json"})
        r = c.getresponse(); r.read(); setc = r.getheader("Set-Cookie"); st = r.status; c.close()
        self.assertEqual(st, 401)
        self.assertIsNone(setc)

    def test_forged_cookie_rejected(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/list", headers={"Cookie": "ai_auth=99999999999.deadbeef"})
        r = c.getresponse(); r.read(); st = r.status; c.close()
        self.assertEqual(st, 401)

    def test_wrong_credentials_401(self):
        self.assertEqual(self._get("/api/list", "alice:wrong")[0], 401)

    def test_correct_credentials_200(self):
        self.assertEqual(self._get("/api/list", "alice:s3cret")[0], 200)

    def test_default_off_lets_all_through(self):
        config.AUTH = ""                        # simulate no BOB_AUTH set (the default)
        self.assertEqual(self._get("/api/list")[0], 200)   # no creds, still served

    def _auth_off(self):
        config.AUTH = ""

    def _raw(self, method, path, auth):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdr = {"Authorization": auth} if auth is not None else {}
        if method == "POST":
            hdr["Content-Type"] = "application/json"
            c.request("POST", path, body="{}", headers=hdr)
        else:
            c.request(method, path, headers=hdr)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_post_route_also_requires_auth(self):
        # the guard is on do_POST too, not just do_GET — a mutation must not slip through
        self.assertEqual(self._raw("POST", "/api/flags", None), 401)

    def test_drain_hook_authenticates_with_the_published_token(self):
        """The failure that made push look broken: with a login configured, the hook 401s —
        it's spawned by the AI tool, so it never inherits BOB_AUTH from a shell. The server
        publishes a token for exactly this caller."""
        config.PORT_FILE, config.TOKEN_FILE = tempfile.mktemp(), tempfile.mktemp()
        _server.publish_endpoint(self.port)
        self.assertTrue(os.path.exists(config.TOKEN_FILE), "a login is set -> publish a token")
        self.assertEqual(oct(os.stat(config.TOKEN_FILE).st_mode)[-3:], "600", "owner-only")

        tok = open(config.TOKEN_FILE).read().strip()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/notes/next", body="{}",
                  headers={"Content-Type": "application/json", "Cookie": "ai_auth=" + tok})
        r = c.getresponse(); r.read(); st = r.status; c.close()
        self.assertEqual(st, 200, "the published token must open the drain")

        # …and it is a real credential, not a bypass: a forged one still 401s
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/notes/next", body="{}",
                  headers={"Content-Type": "application/json", "Cookie": "ai_auth=9999999999.beef"})
        r = c.getresponse(); r.read(); st = r.status; c.close()
        self.assertEqual(st, 401)

    def test_no_token_published_when_no_login_is_configured(self):
        config.PORT_FILE, config.TOKEN_FILE = tempfile.mktemp(), tempfile.mktemp()
        open(config.TOKEN_FILE, "w").write("stale-from-when-auth-was-on")
        self._auth_off()
        _server.publish_endpoint(self.port)
        self.assertFalse(os.path.exists(config.TOKEN_FILE),
                         "login turned off -> the live credential must not linger on disk")

    def test_note_drain_requires_auth(self):
        # /api/notes/next hands a note to whoever asks — it's the one route an *external* process
        # (the Stop hook) calls, so an unauthenticated caller must never drain someone's queue.
        self.assertEqual(self._raw("POST", "/api/notes/next", None), 401)
        self.assertEqual(self._raw("POST", "/api/notes/push", None), 401)
        good = "Basic " + base64.b64encode(b"alice:s3cret").decode()
        self.assertEqual(self._raw("POST", "/api/notes/next", good), 200)   # the hook's -u path works

    def test_malformed_or_non_basic_header_401(self):
        # a bad Authorization header must 401 cleanly (no 500), exercising the decode try/except
        self.assertEqual(self._raw("GET", "/api/list", "Basic not_valid_base64!!"), 401)
        self.assertEqual(self._raw("GET", "/api/list", "Bearer sometoken"), 401)


class TestHostEnv(unittest.TestCase):
    """cli honors HOST (default 127.0.0.1) and passes it to run() — default-localhost guards
    against accidentally exposing the server; the env is what LAN/Tailscale setup relies on."""

    def _run_main_capturing_host(self, host_env):
        import bob.cli as cli
        cap, orig, old_argv = {}, cli.run, sys.argv
        old_host = os.environ.pop("HOST", None)
        if host_env is not None:
            os.environ["HOST"] = host_env
        cli.run = lambda **kw: cap.update(kw)      # don't actually serve_forever
        try:
            sys.argv = ["bob"]              # no flags -> the serve path
            cli.main()
        finally:
            cli.run, sys.argv = orig, old_argv
            os.environ.pop("HOST", None)
            if old_host is not None:
                os.environ["HOST"] = old_host
        return cap.get("host")

    def test_defaults_to_localhost(self):
        self.assertEqual(self._run_main_capturing_host(None), "127.0.0.1")

    def test_host_env_is_honored(self):
        self.assertEqual(self._run_main_capturing_host("0.0.0.0"), "0.0.0.0")


class TestPortFallback(unittest.TestCase):
    """bind() skips a busy port and takes the next free one."""

    def test_bind_skips_busy_port(self):
        busy = _server.Server(("127.0.0.1", 0), _server.Handler)   # occupy an ephemeral port
        p = busy.server_address[1]
        try:
            srv = _server.bind("127.0.0.1", p, tries=10)
            try:
                self.assertNotEqual(srv.server_address[1], p)       # didn't reuse the busy port
                self.assertGreater(srv.server_address[1], p)        # took a later one
            finally:
                srv.server_close()
        finally:
            busy.server_close()


class TestDecisions(unittest.TestCase):
    """AskUserQuestion (Claude) + ask-user (Auggie) surface as `decisions`, open ones pinned first."""

    def setUp(self):
        self.snap = _snap(); _empty_env()

    def tearDown(self):
        _restore(self.snap)

    def test_claude_decisions(self):
        d = os.path.join(config.PROJECTS, "proj"); os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "s1.jsonl")
        lines = [
            {"type": "assistant", "timestamp": "2026-07-16T10:00:00Z", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "a1", "name": "AskUserQuestion", "input": {"questions": [
                    {"question": "Ship it now?", "header": "Scope",
                     "options": [{"label": "Yes"}, {"label": "No"}]}]}}]}},
            {"type": "user", "timestamp": "2026-07-16T10:01:00Z", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "a1",
                 "content": 'Your questions have been answered: "Ship it now?"="Yes"'}]}},
            {"type": "assistant", "timestamp": "2026-07-16T10:02:00Z", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "a2", "name": "AskUserQuestion", "input": {"questions": [
                    {"question": "Which DB?", "header": "DB",
                     "options": [{"label": "pg"}, {"label": "sqlite"}]}]}}]}},
        ]
        open(path, "w").write("\n".join(json.dumps(x) for x in lines))
        dec = _claude.parse_session(path)["decisions"]
        self.assertEqual(len(dec), 2)
        self.assertTrue(dec[0]["open"])                                  # open pinned first
        self.assertEqual(dec[0]["questions"][0]["header"], "DB")
        self.assertEqual(dec[0]["questions"][0]["options"], ["pg", "sqlite"])
        decided = next(x for x in dec if not x["open"])
        self.assertIn("Yes", decided["answer"])
        self.assertFalse(decided["answer"].startswith("Your questions"))  # prefix stripped

    def _ask_session(self, name, asks):
        """asks = [(question_text, result_text, is_error, toolUseResult_or_None)] -> parsed decisions."""
        d = os.path.join(config.PROJECTS, "proj"); os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name + ".jsonl")
        lines = []
        for i, (q, res, err, tur) in enumerate(asks):
            qs = q if isinstance(q, list) else [q]
            lines.append({"type": "assistant", "timestamp": "2026-07-16T10:%02d:00Z" % (i * 2), "message": {
                "role": "assistant", "content": [{"type": "tool_use", "id": "a%d" % i, "name": "AskUserQuestion",
                    "input": {"questions": [{"question": x, "header": "H", "options": [{"label": "o"}]} for x in qs]}}]}})
            blk = {"type": "tool_result", "tool_use_id": "a%d" % i, "content": res}
            if err:
                blk["is_error"] = True
            rec = {"type": "user", "timestamp": "2026-07-16T10:%02d:30Z" % (i * 2),
                   "message": {"role": "user", "content": [blk]}}
            if tur is not None:
                rec["toolUseResult"] = tur
            lines.append(rec)
        open(path, "w").write("\n".join(json.dumps(x) for x in lines))
        return _claude.parse_session(path)["decisions"]

    def test_claude_decisions_strip_trailer_and_alt_prefix(self):
        dec = self._ask_session("s2", [
            ("Ship it now?", 'Your questions have been answered: "Ship it now?"="Yes". You can now continue with these answers in mind.', False, None),
            ("Pick?", 'The user answered: "Pick?"="B". Read the answers carefully \u2014 they may request clarification, changes, or that you not proceed \u2014 and follow what they actually say.', False, None),
        ])
        by = {x["questions"][0]["q"]: x for x in dec}
        self.assertFalse(by["Ship it now?"]["answer"].endswith("in mind."))
        self.assertEqual(by["Ship it now?"]["answer"], '"Ship it now?"="Yes"')
        self.assertEqual(by["Pick?"]["answer"], '"Pick?"="B"')

    def test_claude_multi_question_answers(self):
        tur = {"questions": [], "answers": {"Q1 text": "A", "Q2 text": ["x", "y"]},
               "annotations": {"Q1 text": {"notes": "only on staging", "preview": "P"}}}
        dec = self._ask_session("s3", [(["Q1 text", "Q2 text"],
            'Your questions have been answered: "Q1 text"="A", "Q2 text"="x, y". You can now continue with these answers in mind.',
            False, tur)])
        self.assertEqual(len(dec), 1)
        qs = dec[0]["questions"]
        self.assertEqual(qs[0]["answer"], "A \u2014 notes: only on staging")
        self.assertEqual(qs[1]["answer"], "x, y")
        self.assertEqual(dec[0]["answer"], "A \u2014 notes: only on staging; x, y")  # S2: joined per-question answers
        self.assertFalse(dec[0]["open"])

    def test_claude_ask_blob_replay_ignored(self):
        """I5: api-request-blob records replay earlier messages; they must not reopen an answered ask."""
        d = os.path.join(config.PROJECTS, "proj"); os.makedirs(d, exist_ok=True)
        tu = {"type": "tool_use", "id": "a0", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "Go?", "header": "H", "options": [{"label": "Go"}]}]}}
        res = {"type": "tool_result", "tool_use_id": "a0",
               "content": 'Your questions have been answered: "Go?"="Go, implement it"'}
        for variant in ("A", "B"):
            path = os.path.join(d, "blob%s.jsonl" % variant)
            lines = [
                {"type": "assistant", "timestamp": "2026-07-16T10:00:00Z", "message": {"role": "assistant", "content": [tu]}},
                {"type": "user", "timestamp": "2026-07-16T10:01:00Z", "toolUseResult": {"answers": {"Go?": "Go, implement it"}},
                 "message": {"role": "user", "content": [res]}},
                {"type": "api-request-blob", "message": {"role": "assistant", "content": [tu]}},
            ]
            if variant == "B":
                lines.append({"type": "api-request-blob", "message": {"role": "user", "content": [res]}})
            open(path, "w").write("\n".join(json.dumps(x) for x in lines))
            r = _claude.parse_session(path)
            dec = r["decisions"]
            self.assertEqual(len(dec), 1, variant)
            self.assertFalse(dec[0]["open"], variant)
            self.assertEqual(dec[0]["t"], "2026-07-16T10:00:00Z", variant)
            self.assertEqual(dec[0]["questions"][0]["answer"], "Go, implement it", variant)
            self.assertFalse(r["waiting"], variant)

    def test_claude_declined_ask_is_clean(self):
        base = ("The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it was a file edit, "
                "the new_string was NOT written to the file). STOP what you are doing and wait for the user to tell you how to proceed.")
        dec = self._ask_session("s4", [
            ("Q one?", base, True, None),
            ("Q two?", base + " To tell you how to proceed, the user said:\nclarify first\n\nNote: The user's next message may contain a correction.", True, None),
            ("Q three?", "[Tool call interrupted: the session ended before this call's result was recorded, so its outcome is unknown.]", True, None),
        ])
        by = {x["questions"][0]["q"]: x for x in dec}
        self.assertEqual(by["Q one?"]["answer"], "Declined")
        self.assertEqual(by["Q two?"]["answer"], "Declined \u2014 clarify first")
        self.assertEqual(by["Q three?"]["answer"], "No answer recorded")
        for x in dec:
            self.assertFalse(x["open"])
            self.assertNotIn("answer", x["questions"][0])

    def test_auggie_decisions(self):
        sid = "au1"
        doc = {"sessionId": sid, "modified": "2026-07-16T10:00:00Z", "chatHistory": [
            {"finishedAt": "2026-07-16T10:00:00Z", "exchange": {"request_message": "go", "response_nodes": [
                {"tool_use": {"tool_use_id": "q1", "tool_name": "ask-user",
                              "input_json": json.dumps({"question": "Proceed?",
                                                        "suggested_responses": ["Yes", "No"]})}}]}},
            {"finishedAt": "2026-07-16T10:01:00Z", "exchange": {"request_message": "", "response_nodes": [],
                "request_nodes": [{"tool_result_node": {"tool_use_id": "q1",
                                                        "content": "User responded: Yes, go ahead"}}]}},
        ]}
        json.dump(doc, open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))
        dec = _auggie.parse_auggie(sid)["decisions"]
        self.assertEqual(len(dec), 1)
        self.assertFalse(dec[0]["open"])
        self.assertEqual(dec[0]["questions"][0]["options"], ["Yes", "No"])
        self.assertIn("Yes", dec[0]["answer"])
        self.assertNotIn("User responded", dec[0]["answer"])             # prefix stripped


class TestAuggiePRs(unittest.TestCase):
    """The PR panel shows PRs the session created OR actively worked on (URL in the assistant's
    narration/commands), not ones only referenced in a user prompt. Auggie logs no command
    output, so each `gh pr create` is tied to the first PR URL at/after it for the created flag."""

    def setUp(self):
        self.snap = _snap(); _empty_env()

    def tearDown(self):
        _restore(self.snap)

    def test_created_pr_attributed_and_prompt_ref_hidden(self):
        sid = "aupr"
        doc = {"sessionId": sid, "modified": "2026-07-16T10:03:00Z", "chatHistory": [
            {"finishedAt": "2026-07-16T10:00:00Z", "exchange": {                # #99 pasted in a PROMPT → reference only
                "request_message": "see https://github.com/o/r/pull/99 for context", "response_text": "ok",
                "response_nodes": []}},
            {"finishedAt": "2026-07-16T10:01:00Z", "exchange": {                # runs gh pr create (no URL here)
                "request_message": "", "response_text": "creating it now", "response_nodes": [
                    {"tool_use": {"tool_use_id": "c1", "tool_name": "launch-process",
                                  "input_json": json.dumps({"command": "gh pr create --base main"})}}]}},
            {"finishedAt": "2026-07-16T10:02:00Z", "exchange": {                # the created URL, two turns later
                "request_message": "", "response_text": "Done — PR #7 https://github.com/o/r/pull/7",
                "response_nodes": []}},
        ]}
        json.dump(doc, open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))
        prs = _auggie.parse_auggie(sid)["prs"]
        nums = [p["num"] for p in prs]
        self.assertIn("7", nums)                                               # the generated PR shows
        self.assertTrue(next(p for p in prs if p["num"] == "7")["created"])    # ...flagged created
        self.assertNotIn("99", nums)                                           # prompt-only reference stays hidden

    def test_worked_on_same_repo_shows_crossrepo_hidden(self):
        # no create — the session works an EXISTING PR in its own repo (widgets), while its
        # narration also lists a PR in another repo (a status report). Only the own-repo one shows.
        sid = "aupr2"
        ide = {"ide_state_node": {"current_terminal": {"current_working_directory": "/home/me/proj/widgets"}}}
        doc = {"sessionId": sid, "modified": "2026-07-16T10:01:00Z", "chatHistory": [
            {"finishedAt": "2026-07-16T10:00:00Z", "exchange": {
                "request_message": "use the same PR", "request_nodes": [ide],
                "response_text": "", "response_nodes": []}},
            {"finishedAt": "2026-07-16T10:01:00Z", "exchange": {
                "request_message": "", "response_nodes": [],
                "response_text": ("PR #48 is now 1 clean commit https://github.com/acme/widgets/pull/48 "
                                  "(related: https://github.com/acme/other/pull/9)")}},
        ]}
        json.dump(doc, open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))
        prs = _auggie.parse_auggie(sid)["prs"]
        self.assertEqual([p["num"] for p in prs], ["48"])                      # own-repo worked-on shows
        self.assertFalse(prs[0]["created"])                                    # not created — worked on
        self.assertNotIn("9", [p["num"] for p in prs])                        # cross-repo status mention hidden


class TestPinnedSessions(unittest.TestCase):
    """A pinned session sorts to the top of all_sessions(), over recency — read live from pins.json."""

    def setUp(self):
        self.snap = _snap(); _empty_env()
        config.PINS_FILE = os.path.join(tempfile.mkdtemp(), "pins.json")

    def tearDown(self):
        _restore(self.snap)

    def _wr(self, sid, modified):
        json.dump({"sessionId": sid, "modified": modified, "customTitle": sid,
                   "chatHistory": [{"finishedAt": modified,
                                    "exchange": {"request_message": "hi", "response_text": "ok"}}]},
                  open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))
        _auggie._AUGGIE_LIST_CACHE.clear()

    def test_pinned_sorts_first(self):
        from bob.registry import all_sessions
        self._wr("old", "2026-07-16T10:00:00Z")
        self._wr("new", "2026-07-16T11:00:00Z")
        ids = [s["id"] for s in all_sessions()]
        self.assertLess(ids.index("auggie:new"), ids.index("auggie:old"))   # newest-first by default
        json.dump(["auggie:old"], open(config.PINS_FILE, "w"))              # pin the older one
        _auggie._AUGGIE_LIST_CACHE.clear()
        ses = all_sessions()
        self.assertEqual(ses[0]["id"], "auggie:old")                        # pinned jumps to the top
        self.assertTrue(ses[0]["pinned"])
        self.assertFalse(next(s for s in ses if s["id"] == "auggie:new")["pinned"])


class TestOverviewSynthesis(unittest.TestCase):
    """build_overview turns the derived counts into the Goal / Now / So-far line."""

    def test_goal_now_sofar(self):
        d = {"meta": {"cwd": "/x/proj", "gitBranch": "main"},
             "counts": {"done": 1, "todos": 2, "created": 1, "edited": 0, "read": 0,
                        "commits": 1, "tests": 0, "tests_failed": 0, "errors": 0,
                        "agents": 0, "searches": 0}}
        todos = [{"content": "a", "status": "completed"}, {"content": "b", "status": "in_progress"}]
        files = [{"path": "/x/proj/a.py", "created": True}]
        cmds = [{"kind": "commit", "ok": True}]
        ov = build_overview(d, todos, files, cmds, [{"msg": "init"}], [], [],
                            [{"text": "build the thing"}], [{"text": "starting"}], [],
                            5, "2026-06-22T10:00:00Z", "2026-06-22T10:05:00Z")
        self.assertEqual(ov["goal"], "build the thing")
        self.assertEqual(ov["now"], "▶ b")   # the in-progress todo
        self.assertEqual(ov["now_kind"], "todo")   # the "now" click jumps to the Progress panel
        self.assertIn("proj", ov["where"])
        self.assertTrue(ov["now"].startswith("▶"))

    def test_now_kind_agents(self):
        d = {"meta": {"cwd": "/x/proj"}, "counts": {"done": 0, "todos": 0, "created": 0, "edited": 0,
             "read": 0, "commits": 0, "tests": 0, "tests_failed": 0, "errors": 0, "agents": 0, "searches": 0}}
        ov = build_overview(d, [], [], [], [], [], [], [], [{"text": "hi"}],
                            [{"running": True, "task": "exploring the repo"}],
                            5, "2026-06-22T10:00:00Z", "2026-06-22T10:05:00Z")
        self.assertEqual(ov["now_kind"], "agents")   # running agent → Background agents panel
        self.assertTrue(ov["now"].startswith("⚙"))


class TestHelpers(unittest.TestCase):
    def test_first_line(self):
        self.assertEqual(_first_line("first line\nsecond"), "first line")
        self.assertEqual(_first_line("\n\n  hello  \nx")[:5], "hello")
        self.assertEqual(_first_line(""), "")

    def test_iso_epoch(self):
        self.assertGreater(_iso_epoch("2026-06-27T05:48:03Z"), 0)
        self.assertEqual(_iso_epoch(""), 0.0)
        self.assertEqual(_iso_epoch(None), 0.0)
        # later timestamp -> larger epoch
        self.assertGreater(_iso_epoch("2026-06-27T06:00:00Z"), _iso_epoch("2026-06-27T05:00:00Z"))


def _write_claude(sid, n_replies):
    """A Claude session under config.PROJECTS with n_replies narration entries."""
    d = os.path.join(config.PROJECTS, "proj")
    os.makedirs(d, exist_ok=True)
    lines = [{"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}}]
    for k in range(n_replies):
        lines.append({"type": "assistant", "timestamp": "2026-06-22T10:00:%02dZ" % (k % 60),
                      "message": {"content": [{"type": "text", "text": "reply number %d" % k}]}})
    with open(os.path.join(d, sid + ".jsonl"), "w") as fh:
        for o in lines:
            fh.write(json.dumps(o) + "\n")


class TestNarrationPagination(unittest.TestCase):
    """The route pages narration: /api/session ships one page + a total; the full
    tail is served on demand by /api/narration. History is unbounded end-to-end."""

    def setUp(self):
        self.snap = _snap()
        _empty_env()
        _write_claude("spage", 200)
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        _restore(self.snap)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse(); body = r.read(); c.close()
        return r.status, json.loads(body)

    def test_session_ships_one_page_and_total(self):
        st, d = self._get("/api/session?id=spage")
        self.assertEqual(st, 200)
        self.assertEqual(len(d["narrative"]), 60)              # NARR_PAGE, not 200
        self.assertEqual(d["narrative_total"], 200)
        self.assertEqual(d["narrative"][0]["text"], "reply number 199")   # newest first

    def test_narration_serves_the_tail(self):
        st, j = self._get("/api/narration?id=spage&offset=60&limit=60")
        self.assertEqual(st, 200)
        self.assertEqual(j["total"], 200)
        self.assertEqual(j["offset"], 60)
        self.assertEqual(len(j["items"]), 60)
        self.assertEqual(j["items"][0]["text"], "reply number 139")       # 200-1-60

    def test_pages_tile_to_cover_everything(self):
        seen = []
        for off in range(0, 200, 60):
            _, j = self._get("/api/narration?id=spage&offset=%d&limit=60" % off)
            seen += [it["text"] for it in j["items"]]
        self.assertEqual(len(seen), 200)                       # nothing dropped
        self.assertEqual(len(set(seen)), 200)                  # nothing duplicated

    def test_offset_past_end_is_empty(self):
        _, j = self._get("/api/narration?id=spage&offset=999&limit=60")
        self.assertEqual(j["items"], [])
        self.assertEqual(j["total"], 200)

    def test_narration_missing_session_404(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/narration?id=nope-xyz")
        r = c.getresponse(); r.read(); c.close()
        self.assertEqual(r.status, 404)


@unittest.skipUnless(shutil.which("node"), "node not available")
class TestNarrationBareUrlsAreLinks(unittest.TestCase):
    """Bare http(s) URLs in session text (a PR column in a narration table) render as
    links, for BOTH providers, through the SERVED page's real bundle: the classic modal
    (mdBlock) and the control room (mdHtml, decision panel)."""

    PR = "https://github.com/o/r/pull/1106"

    def setUp(self):
        self.snap = _snap()
        _empty_env()
        d = os.path.join(config.PROJECTS, "proj"); os.makedirs(d, exist_ok=True)
        lines = [{"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}},
                 {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z", "message": {"content": [
                     {"type": "text", "text": "| Ticket | PR |\n|---|---|\n| PROJ-1 | %s |" % self.PR}]}}]
        with open(os.path.join(d, "surl.jsonl"), "w") as fh:
            fh.write("\n".join(json.dumps(o) for o in lines) + "\n")
        _write_auggie("aurl", "t", resp="opened %s." % self.PR)
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        _restore(self.snap)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path); r = c.getresponse(); body = r.read().decode(); c.close()
        self.assertEqual(r.status, 200, path)
        return body

    def test_bare_urls_render_as_links_on_every_path(self):
        from tests.test_links_liveness import _JS_PREAMBLE, _JS_MID, _extract_script_content, _run_node
        claude = json.loads(self._get("/api/session?id=surl"))["narrative"][0]["text"]
        auggie = json.loads(self._get("/api/session?id=auggie:aurl"))["narrative"][0]["text"]
        self.assertIn(self.PR, claude); self.assertIn(self.PR, auggie)
        tail = r"""
var C = %s, A = %s, I = window.CR.detail._internal, wrap = makeEl();
I.renderDecisions(wrap, {decisions: [{open: true, questions: [{q: "merge " + %s + "?", options: [%s]}]}]}, {sid: "surl", qPage: {}});
console.log("===URL_JSON_START===" + JSON.stringify({classic_claude: mdBlock(C), classic_auggie: mdBlock(A),
  cr_claude: I.mdHtml(null, C), cr_auggie: I.mdHtml(null, A), decision: wrap.innerHTML}));
""" % (json.dumps(claude), json.dumps(auggie), json.dumps(self.PR), json.dumps(self.PR))
        js = "\n".join([_JS_PREAMBLE, _extract_script_content(self._get("/")), _JS_MID, tail])
        rc, out, err = _run_node(js)
        self.assertEqual(rc, 0, err)
        got = json.loads(out[out.index("===URL_JSON_START===") + len("===URL_JSON_START==="):].strip())
        link = '<a href="%s" target=_blank rel=noopener>%s</a>' % (self.PR, self.PR)
        for k, html in got.items():
            self.assertIn(link, html, "%s: bare URL not linked: %r" % (k, html))
        self.assertIn("<td>" + link + "</td>", got["classic_claude"])   # the screenshot's table cell
        self.assertIn(link + ".", got["classic_auggie"])                 # trailing period stays outside
        self.assertEqual(got["decision"].count(link), 2)                 # question AND option

    def test_goal_line_is_inline_markdown_and_link_clicks_do_not_toggle(self):
        page = self._get("/")
        self.assertIn('var body = typeof md === "function" ? md(goalText) : esc(goalText);', page)
        self.assertNotIn("goalEl.textContent = goalText", page)
        self.assertIn('if (!ev.target.closest("a") && !String(window.getSelection()', page)


class TestTermIdleTtlEndToEnd(unittest.TestCase):
    """TERM_IDLE_TTL_MIN end to end: the real server's /api/config, and the served page's row."""

    def setUp(self):
        self._saved = {k: getattr(config, k) for k in ("CONFIG_FILE", "TERM_IDLE_TTL_MIN", "SNAPSHOT_TTL_MIN", "AUTH",
                                                         "LIVE_WINDOW", "PROJECTS", "DAEMON_ROSTER", "TERMINAL",
                                                         "NOTES_FILE")}
        self._tmpdir = tempfile.mkdtemp()
        config.CONFIG_FILE = os.path.join(self._tmpdir, "config.json")   # POST must never touch the real one
        config.AUTH = ""
        config.apply_overrides({})
        # Hermetic: /api/list must not scan the real ~/.claude (slow cold -> 5s client timeout).
        for k in ("PROJECTS", "AUGMENT_DIR"):
            _p = mock.patch.object(config, k, self._tmpdir)
            _p.start()
            self.addCleanup(_p.stop)
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._saved.items():
            setattr(config, k, v)
        config.apply_overrides({})
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _req(self, method, path, payload=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        body = json.dumps(payload).encode() if payload is not None else None
        c.request(method, path, body=body,
                  headers={"Content-Type": "application/json"} if body else {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_config_default_and_post_round_trip(self):
        st, data = self._req("GET", "/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data)["TERM_IDLE_TTL_MIN"]["value"], 30)
        st, data = self._req("POST", "/api/config", {"key": "TERM_IDLE_TTL_MIN", "value": 45})
        self.assertEqual(st, 200)
        st, data = self._req("GET", "/api/config")
        self.assertEqual(json.loads(data)["TERM_IDLE_TTL_MIN"]["value"], 45)
        self.assertEqual(config.TERM_IDLE_TTL_MIN, 45)

    def _hdrs(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("GET", path)
        r = c.getresponse()
        r.read()
        h = dict((k.lower(), v) for k, v in r.getheaders())
        c.close()
        return r.status, h

    def test_snapshot_ttl_reaches_the_client_live(self):
        st, h = self._hdrs("/api/list")
        self.assertEqual(h.get("x-snapshot-ttl"), "30")
        st, data = self._req("POST", "/api/config", {"key": "SNAPSHOT_TTL_MIN", "value": 45})
        self.assertEqual(st, 200)
        st, h = self._hdrs("/api/list")
        self.assertEqual(h.get("x-snapshot-ttl"), "45", "a Config edit must reach the next list poll, no restart")
        st, data = self._req("GET", "/")
        page = data.decode("utf-8")
        self.assertIn("serverRow('Session snapshot TTL', 'SNAPSHOT_TTL_MIN'", page)
        self.assertIn('res.headers.get("X-Snapshot-TTL")', page)

    def test_json_responses_are_no_store(self):
        for path in ("/api/session?id=nope", "/api/narration?id=nope", "/api/list"):
            st, h = self._hdrs(path)
            self.assertEqual(h.get("cache-control"), "no-store", path)

    def test_drain_then_stale_push_and_delete_are_refused(self):
        config.NOTES_FILE = os.path.join(self._tmpdir, "notes.json")
        with open(config.NOTES_FILE, "w") as fh:
            json.dump({"S": [{"text": "n0", "pushed": True}, {"text": "n1", "pushed": False},
                             {"text": "n2", "pushed": False}]}, fh)
        st, data = self._req("POST", "/api/notes/next", {"session": "S"})
        response = json.loads(data)                           # drains n0 -> [n1, n2]
        self.assertEqual(response["note"], "n0")
        self.assertEqual(response["prefixed"], TRACKER_LINE_PREFIX + "n0")
        self.assertEqual(TRACKER_LINE_PREFIX, "[bob note] ")
        for route in ("/api/notes/push", "/api/notes/delete"):
            st, data = self._req("POST", route, {"session": "S", "index": 1, "text": "n1"})   # the position seen before the drain
            self.assertEqual(st, 409, route)
            self.assertEqual(json.loads(data)["error"], "notes changed")
        stack = json.load(open(config.NOTES_FILE))["S"]
        self.assertEqual([n["text"] for n in stack], ["n1", "n2"], "n2 must be neither deleted nor toggled")
        self.assertFalse(stack[1].get("pushed"))
        st, data = self._req("POST", "/api/notes/push", {"session": "S", "index": 0, "text": "n1"})
        self.assertEqual(st, 200)
        st, data = self._req("POST", "/api/notes/push", {"session": "S", "index": 0})        # no text: as before
        self.assertEqual(st, 200)
        st, data = self._req("POST", "/api/notes/delete", {"session": "S", "index": 0, "text": "n1"})
        self.assertEqual(st, 200)
        st, data = self._req("POST", "/api/notes/delete", {"session": "S", "index": 0})      # no text: as before
        self.assertEqual(st, 200)
        self.assertNotIn("S", json.load(open(config.NOTES_FILE)))

    def test_stale_out_of_range_index_with_text_is_refused(self):
        config.NOTES_FILE = os.path.join(self._tmpdir, "notes.json")
        with open(config.NOTES_FILE, "w") as fh:
            json.dump({"S": [{"text": "n0", "pushed": True}, {"text": "n1", "pushed": False}]}, fh)
        self._req("POST", "/api/notes/next", {"session": "S"})   # -> [n1]
        for route in ("/api/notes/push", "/api/notes/delete"):
            st, data = self._req("POST", route, {"session": "S", "index": 1, "text": "n1"})
            self.assertEqual(st, 409, route)
            self.assertEqual(json.loads(data)["error"], "notes changed")
        self.assertEqual([n["text"] for n in json.load(open(config.NOTES_FILE))["S"]], ["n1"])

    def test_duplicate_text_stale_push_is_refused_by_pushed_state(self):
        config.NOTES_FILE = os.path.join(self._tmpdir, "notes.json")
        start = [{"text": "X", "pushed": True}, {"text": "A", "pushed": False}, {"text": "A", "pushed": True}]
        with open(config.NOTES_FILE, "w") as fh:
            json.dump({"S": start}, fh)
        self._req("POST", "/api/notes/next", {"session": "S"})   # drains X -> [A, A pushed]
        for route in ("/api/notes/push", "/api/notes/delete"):
            st, data = self._req("POST", route, {"session": "S", "index": 1, "text": "A", "pushed": False})
            self.assertEqual(st, 409, route)
        self.assertEqual([(n["text"], n["pushed"]) for n in json.load(open(config.NOTES_FILE))["S"]],
                         [("A", False), ("A", True)])

    def test_served_page_has_row_ungated_and_no_overflow_tag(self):
        st, data = self._req("GET", "/")
        self.assertEqual(st, 200)
        page = data.decode("utf-8")
        i = page.index("serverRow('Idle terminal TTL', 'TERM_IDLE_TTL_MIN'")
        # not gated by host: nothing around the row reads location.hostname
        self.assertNotIn("location.hostname", page[max(0, i - 1500):i + 1500])
        self.assertNotIn("[overflow]", page)

    def test_page_live_follows_live_window_override(self):
        """I2: POST /api/config LIVE_WINDOW, then a fresh GET / serves that number as the SPA's LIVE."""
        st, _ = self._req("POST", "/api/config", {"key": "LIVE_WINDOW", "value": 120})
        self.assertEqual(st, 200)
        st, data = self._req("GET", "/")
        self.assertEqual(st, 200)
        m = re.search(r"const\s+LIVE\s*=\s*(\d+)", data.decode("utf-8"))
        self.assertIsNotNone(m, "LIVE const must be present in the served page")
        self.assertEqual(int(m.group(1)), 120)

    def _listed(self, tty):
        st, data = self._req("GET", "/api/term/list")
        self.assertEqual(st, 200)
        return any(t.get("tty") == tty for t in json.loads(data)["terminals"])

    def test_client_pane_reaped_local_repl_kept(self):
        """A Claude CLIENT's redrawing body is not work and is reaped; a local REPL's is, and stays listed
        with a fresh idle clock. Over the real /api/term/list."""
        from bob import term_vt
        from tests.test_term_vt import _CLAUDE_LAYOUT_CHILD
        sessions = os.path.join(self._tmpdir, "sessions")
        os.makedirs(sessions)
        saved = config.LIVE_SESSIONS_DIR
        config.LIVE_SESSIONS_DIR = sessions
        config.TERMINAL = True
        config.TERM_IDLE_TTL_MIN = 30
        script = _CLAUDE_LAYOUT_CHILD % {"body": "True"}
        client = term_vt.spawn(self._tmpdir, [sys.executable, "-c", script], 80, 24)
        local = term_vt.spawn(self._tmpdir, [sys.executable, "-c", script], 80, 24)
        with open(os.path.join(sessions, "%d.json" % local.pid), "w") as fh:
            json.dump({"pid": local.pid, "kind": "interactive"}, fh)
        with term_vt._LOCK:
            term_vt.PTYS[client.id] = client
            term_vt.PTYS[local.id] = local
        try:
            with mock.patch.object(term_vt, "_foreground_is_claude", return_value=True), \
                 mock.patch.object(term_vt, "_claude_work_children", return_value=[]):
                config.TERM_IDLE_TTL_MIN = 0.1             # 6s: a redraw stalled by a loaded machine must not reap `local`
                end = time.time() + 20
                while time.time() < end and self._listed(client.id):
                    time.sleep(0.25)
                self.assertFalse(self._listed(client.id), "a Claude client's redraws kept its pane open")
                self.assertTrue(self._listed(local.id), "a local REPL mid-turn was reaped")
                st, data = self._req("GET", "/api/term/list")
                row = [t for t in json.loads(data)["terminals"] if t["tty"] == local.id][0]
                self.assertLess(row["idle_s"], 6)
        finally:
            config.LIVE_SESSIONS_DIR = saved
            for pt in (client, local):
                pt.kill()
                with term_vt._LOCK:
                    term_vt.PTYS.pop(pt.id, None)

    def test_live_session_terminal_survives_ttl_until_quiet(self):
        """I1: a viewer-less Claude pty whose session transcript keeps being written (another terminal
        drives it) survives the idle TTL; once the transcript goes quiet it is reaped."""
        from bob import term_vt
        sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        config.TERMINAL = True
        config.LIVE_WINDOW = 60
        config.PROJECTS = os.path.join(self._tmpdir, "projects")
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        config.DAEMON_ROSTER = os.path.join(self._tmpdir, "no-roster.json")
        transcript = os.path.join(config.PROJECTS, "proj", sid + ".jsonl")
        with open(transcript, "w") as fh:
            fh.write("{}\n")
        recheck0 = term_vt.SESSION_LIVE_RECHECK
        term_vt.SESSION_LIVE_RECHECK = 0.3
        config.TERM_IDLE_TTL_MIN = 30                       # labels first, then the short TTL
        pt = term_vt.spawn(self._tmpdir, ["sleep", "60"], 80, 24)
        pt.mode, pt.session = "resume", sid
        with term_vt._LOCK:
            term_vt.PTYS[pt.id] = pt
        stop = threading.Event()

        def writer():
            while not stop.is_set():
                os.utime(transcript, None)
                stop.wait(0.5)
        wt = threading.Thread(target=writer, daemon=True)
        try:
            with mock.patch.object(term_vt, "_foreground_is_claude", return_value=True):
                wt.start()
                config.TERM_IDLE_TTL_MIN = 0.02             # 1.2s
                time.sleep(4)
                self.assertFalse(pt.done)
                self.assertTrue(self._listed(pt.id), "a live session's terminal was reaped by the idle TTL")
                stop.set()
                wt.join()
                old = time.time() - (max(config.LIVE_WINDOW, 1.2) + 5)
                os.utime(transcript, (old, old))
                time.sleep(1.5)                             # > 1 TTL
                end = time.time() + 8
                while time.time() < end and self._listed(pt.id):
                    time.sleep(0.25)
                self.assertFalse(self._listed(pt.id), "a quiet session's terminal was never reaped")
        finally:
            stop.set()
            term_vt.SESSION_LIVE_RECHECK = recheck0
            pt.kill()
            with term_vt._LOCK:
                term_vt.PTYS.pop(pt.id, None)


class TestBundle(unittest.TestCase):
    """`make bundle` produces a valid, standalone single-file build that actually RUNS.

    A syntax check alone let a broken bundle ship: `python3 dist/bob.py --selfcheck` raised
    `NameError: AugmentVscodeProvider` because scripts/bundle.py's ORDER omitted
    `providers/augment_ext.py`, which registry.py's PROVIDERS list references. Fixing that
    surfaced a second, independent bug -- server.py's terminal-tier loader does
    `__import__("%s.%s" % (__package__, _m))` to optionally pull in real package submodules;
    run standalone (`__package__` is `None`, not `""`), that raises `ModuleNotFoundError`
    with `e.name == "None"`, which fails the loop's own `e.name != "None.term_vt"` check and
    re-raises -- crashing --version/--help/--selfcheck alike. bundle.py now excises that loop
    when bundling server.py (the terminal tiers -- term_launch/term_run/term_vt -- cross-
    reference each other and server/store via bare `module.attr` access that only resolves
    inside the real package; they are intentionally NOT part of the standalone bundle, which
    simply ships without the terminal feature, same as before this fix for any other
    genuinely-absent module).

    Both failures were runtime-only -- ast.parse() is silent on both -- so this test actually
    EXECUTES the bundle as a subprocess. --selfcheck is included and cheap: bundle.py replaces
    cli.py's real self-check with a one-line print (see its own comment) precisely because the
    real one discovers and runs the whole test suite *from inside itself*, which would make this
    test crawl -- that full run is what `make check` already covers in the source tree."""

    def setUp(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        bundler = os.path.join(root, "scripts", "bundle.py")
        if not os.path.exists(bundler):
            self.skipTest("no bundler")
        runpy.run_path(bundler, run_name="__main__")
        self.root = root
        self.dist = os.path.join(root, "dist", "bob.py")

    def _run(self, *args):
        return subprocess.run([sys.executable, self.dist, *args],
                               capture_output=True, text=True, timeout=30)

    def test_bundle_is_syntactically_valid_and_self_contained(self):
        src = open(self.dist).read()
        ast.parse(src)                          # syntactically valid
        self.assertIn("PAGE = ", src)           # page inlined
        self.assertIn("def main(", src)
        self.assertNotIn("from .", src)         # no leftover intra-package imports

    def test_bundle_version_runs(self):
        r = self._run("--version")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bob", r.stdout)

    def test_bundle_help_runs(self):
        r = self._run("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Usage:", r.stdout)

    def test_bundle_has_one_status_def_and_no_name_collisions(self):
        # schedule.py/pending.py are flattened into the same namespace as tunnel.py (`status`, `_lock`):
        # a second top-level def/assignment of one name silently shadows the first.
        src = open(self.dist).read()
        self.assertEqual(len(re.findall(r"^def status\(", src, re.M)), 1)
        names = {}
        for n in ast.parse(src).body:
            for nm in ([n.name] if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else
                       [t.id for tg in n.targets for t in ast.walk(tg) if isinstance(t, ast.Name)]
                       if isinstance(n, ast.Assign) else []):      # tuple targets count too (AGENT_STEP_OLD, ...)
                names[nm] = names.get(nm, 0) + 1
        for nm in ("sched_install", "sched_status", "sched_uninstall", "cli_main", "tick", "clean", "_pending_lock", "_lock",
                   "_sched_run", "_run", "update_status", "update_fetch", "update_apply", "start_restart", "restart_in_place",
                   "_AGENT_JOB_LOCK", "running_sessions", "session_state", "user_line_has", "transcript_size", "resume_cmd"):
            self.assertEqual(names.get(nm), 1, nm)
        # every top-level name of agent_cli.py is flattened into the same namespace: none may collide (M4, N2)
        mod = ast.parse(open(os.path.join(self.root, "bob", "agent_cli.py")).read())
        for n in mod.body:
            for nm in ([n.name] if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else
                       [t.id for tg in n.targets for t in ast.walk(tg) if isinstance(t, ast.Name)]
                       if isinstance(n, ast.Assign) else
                       [t.id for t in ast.walk(n.target) if isinstance(t, ast.Name)] if isinstance(n, ast.AnnAssign) else []):
                self.assertEqual(names.get(nm), 1, nm)
        self.assertEqual(names.get("_root"), 2)   # schedule.py and update.py: identical bodies, last wins

    def test_bundle_update_status_reports_bundle_without_git(self):
        r = subprocess.run([sys.executable, "-c", "import runpy; ns = runpy.run_path(%r, run_name='b'); st = ns['update_status'](); print(st['kind'], st['can_update'])" % self.dist],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "bundle False"), r.stderr)

    def test_bundle_pending_cli_runs_with_temp_home(self):
        """`--pending --dry-run` and `--pending --scheduler-status` exit 0 from the bundle. HOME is a temp dir, the
        interval is off, and the bundle is copied to a tempdir so pending.json never lands in dist/. SCRATCH_ROOT
        (not HOME-derived) is blanked through the bundle's own globals so the real /tmp/claude-<uid> is never walked."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        script = os.path.join(tmp, "bob.py")
        shutil.copy(self.dist, script)
        driver = ("import runpy,sys; ns = runpy.run_path(%r, run_name='bundle_pending'); "
                  "ns['cli_main'].__globals__['SCRATCH_ROOT'] = None; sys.argv = [%r] + sys.argv[1:]; ns['main']()" % (script, script))
        env = dict(os.environ, HOME=home, USERPROFILE=home, BOB_PENDING_INTERVAL="off")
        env.pop("BOB_AUTH", None)
        for args, needle in ((("--pending", "--dry-run"), "pending-work [dry-run]"),
                             (("--pending", "--scheduler-status"), '"installed"'),
                             (("--pending", "--if-due"), "off")):
            r = subprocess.run([sys.executable, "-c", driver, *args], capture_output=True, text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(needle, r.stdout)
        self.assertEqual(os.listdir(os.path.join(home)), [".bob-pending.lock"])   # nothing else written under HOME

    def test_bundle_selfcheck_runs_without_crashing(self):
        # Neutered to a one-line print by bundle.py (see the class docstring) -- not the full
        # suite, so it's cheap enough to run here rather than only via `make bundle` by hand.
        r = self._run("--selfcheck")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bundle_imports_and_instantiates_every_provider(self):
        # The actual regression: PROVIDERS referenced a class scripts/bundle.py never inlined.
        # Load the bundle as a plain module (run_name != "__main__", so its own
        # `if __name__ == "__main__": main()` doesn't try to start a server) and exercise the
        # shared seam for real, the way registry.all_sessions() is exercised in the live app.
        ns = runpy.run_path(self.dist, run_name="bob_bundle_smoke")
        names = {type(p).__name__ for p in ns["PROVIDERS"]}
        self.assertEqual(
            names,
            {"ClaudeProvider", "AuggieProvider", "AugmentVscodeProvider", "AugmentCursorProvider"})
        sessions = ns["all_sessions"]()         # the shared seam -- must not raise
        self.assertIsInstance(sessions, list)

    def test_bundle_resume_cmd_and_meta_without_models(self):
        """The model picker (models.py) is terminal tier and not bundled: registry's resume_cmd must degrade to
        today's text, not NameError."""
        ns = runpy.run_path(self.dist, run_name="bob_bundle_smoke2")
        self.assertEqual(ns["resume_cmd"]("sid-x", "claude-opus-5-5"), "claude --resume sid-x " + gateway.ALLOW_BYPASS)
        self.assertIsNone(ns["_models"]())

    def test_bundle_readonly_gate_does_not_break_local_callers(self):
        """The read-only gate's caller-identity helpers must live at module level in server.py:
        bundle.py strips only top-level imports and does not bundle term_launch, so a late
        relative import would raise inside dist/bob.py and fail closed for LOCALHOST too.
        Run the real bundle with the env floor on: a local POST is 200 and /api/list carries no
        X-Read-Only. Copied into a tempdir so its app-owned json files never touch dist/."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        script = os.path.join(tmp, "bob.py")
        shutil.copy(self.dist, script)
        env = dict(os.environ, BOB_TUNNEL_READONLY="1", PORT=str(port), HOST="127.0.0.1")
        env.pop("BOB_AUTH", None)
        env.pop("BOB_NO_BROWSER", None)   # leaks in when the gate runs from a Bob terminal/service; cli.main() would skip the browser launch
        env.pop("TRACKER_NO_BROWSER", None)   # config.env() falls back to the legacy prefix
        env.pop("BOB_SERVICE_PID", None)
        env.pop("TRACKER_SERVICE_PID", None)
        env.pop("AITRACKER_SERVICE_PID", None)   # pre-rename service marker cli.main() still reads
        # run() opens a browser tab; python's webbrowser honours $BROWSER first, so point it at a
        # recorder that drops a marker instead of launching a real browser during the gate.
        marker = os.path.join(tmp, "browser_called")
        recorder = os.path.join(tmp, "recorder.py")
        with open(recorder, "w") as fh:
            fh.write("import sys\nopen(%r, 'w').write(' '.join(sys.argv[1:]))\n" % marker)
        env["BROWSER"] = "%s %s %%s" % (sys.executable, recorder)
        proc = subprocess.Popen([sys.executable, script], env=env, cwd=tmp,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            def req(method, path, body=None):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                c.request(method, path, body=body, headers={"Content-Type": "application/json"})
                r = c.getresponse()
                r.read()
                out = (r.status, dict(r.getheaders()))
                c.close()
                return out
            deadline = time.time() + 15
            while True:
                try:
                    st, hdrs = req("GET", "/api/list")
                    break
                except OSError:
                    if time.time() > deadline or proc.poll() is not None:
                        raise
                    time.sleep(0.2)
            self.assertEqual(st, 200)
            self.assertNotIn("X-Read-Only", hdrs)
            pst, _h = req("POST", "/api/pin", json.dumps({"session": "bundle-ro-probe", "pinned": False}))
            self.assertEqual(pst, 200)
            self.assertEqual(req("GET", "/api/list")[0], 200)
            # the stub, not a real browser, was reached (webbrowser launches it asynchronously)
            t_end = time.time() + 5
            while not os.path.exists(marker) and time.time() < t_end:
                time.sleep(0.1)
            self.assertTrue(os.path.exists(marker), "BROWSER stub never called")
        finally:
            proc.terminate()                 # by PID only -- never pkill -f bob
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    def test_bundle_save_json_works(self):
        # scripts/bundle.py's HEADER dropped store.py's own `import fcntl, ..., uuid` (stripped
        # as a top-level intra-module import, never re-added) -- _save_json() (used by every
        # config.json write, including tunnel.py's) raised NameError as soon as it was actually
        # called, invisible to test_bundle_selfcheck_runs_without_crashing since that path
        # never calls it. Load the bundle as a plain module and call it for real.
        ns = runpy.run_path(self.dist, run_name="bob_bundle_smoke_save_json")
        p = os.path.join(tempfile.mkdtemp(), "d.json")
        ns["_save_json"](p, {"a": 1})
        self.assertTrue(os.path.exists(p))

    def test_bundle_openrouter_meta_works(self):
        # The OpenRouter path (slots() -> shlex.split) must run inside the standalone bundle; it
        # raised NameError: shlex because HEADER omitted gateway.py's import. The bundle flattens
        # config.X to a plain global, and runpy returns a COPY of the globals, so the slot-file
        # path is set on the function's own __globals__ (the dict slots() actually reads).
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        slot_file = os.path.join(d, "slots.env")
        with open(slot_file, "w") as f:
            f.write("OR_MODEL_HIGH=acme/high-1\nOR_MODEL_MID=acme/mid-1\nOR_MODEL_LOW=acme/low-1\n")
        ns = runpy.run_path(self.dist, run_name="bob_bundle_smoke_gw")
        ns["slots"].__globals__["OPENROUTER_SLOTS_FILE"] = slot_file
        with mock.patch.dict(os.environ):
            for k in ("OR_MODEL_HIGH", "OR_MODEL_MID", "OR_MODEL_LOW"):
                os.environ.pop(k, None)
            self.assertEqual(ns["slots"]()["opus"], "acme/high-1")
            meta = ns["model_meta"]("acme/high-1")
        self.assertEqual(meta["gateway"], "openrouter")
        self.assertEqual(meta["model_slot"], "opus")

    def test_bundle_header_covers_every_stdlib_import(self):
        # strip_module() drops every top-level import from each inlined module and HEADER must
        # re-bind them all; a missing name is a NameError on first use (gateway.py's shlex).
        def bound(line):
            out = set()
            m = re.match(r'^import (.+)$', line)
            if m:
                for part in m.group(1).split(","):
                    out.add(part.strip().split(" as ")[-1].split(".")[0])
            m = re.match(r'^from (?!\.)(\S+) import (.+)$', line)
            if m:
                for part in m.group(2).split(","):
                    out.add(part.strip().split(" as ")[-1].strip())
            return out

        ns = runpy.run_path(os.path.join(self.root, "scripts", "bundle.py"),
                            run_name="bundle_header_check")
        header_names = set()
        for line in ns["HEADER"].splitlines():
            header_names |= bound(line)
        missing = []
        for rel in ns["ORDER"]:
            with open(os.path.join(self.root, "bob", rel)) as f:
                for line in f.read().splitlines():
                    if re.match(r'^(import |from (?!\.))', line):
                        for name in sorted(bound(line) - header_names):
                            missing.append("%s: %s" % (rel, name))
        self.assertEqual(missing, [], "HEADER must re-import every stdlib name the modules use")


class TestCoverageGaps(unittest.TestCase):
    """High-value gaps across modules: liveness-constant parity, provider isolation,
    multi-pin ordering, atomic store writes, and Claude search AND-semantics."""

    def setUp(self):
        self.snap = _snap(); _empty_env()

    def tearDown(self):
        _restore(self.snap)

    def test_live_constant_matches_server(self):
        # the one-liveness-constant invariant: the page's LIVE must equal server LIVE_WINDOW
        import re
        m = re.search(r"const\s+LIVE\s*=\s*(\d+)", build_page())
        self.assertIsNotNone(m, "LIVE const must be present in the served page")
        self.assertEqual(int(m.group(1)), int(config.LIVE_WINDOW))

    def test_broken_provider_isolated(self):
        # one provider raising in list() must not sink the whole session list
        from bob.registry import all_sessions, PROVIDERS
        _write_auggie("ok1", "Good one")

        class _Boom:
            def available(self): return True
            def list(self): raise RuntimeError("boom")
        saved = list(PROVIDERS)
        try:
            PROVIDERS.append(_Boom())
            ids = [s["id"] for s in all_sessions()]
            self.assertIn("auggie:ok1", ids)          # the survivor is still listed
        finally:
            PROVIDERS[:] = saved

    def test_multiple_pins_keep_recency(self):
        from bob.registry import all_sessions
        config.PINS_FILE = os.path.join(tempfile.mkdtemp(), "pins.json")
        for sid, mod in [("a", "2026-07-16T10:00:00Z"), ("b", "2026-07-16T11:00:00Z"), ("c", "2026-07-16T12:00:00Z")]:
            json.dump({"sessionId": sid, "modified": mod, "customTitle": sid,
                       "chatHistory": [{"finishedAt": mod, "exchange": {"request_message": "hi", "response_text": "ok"}}]},
                      open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w"))
        _auggie._AUGGIE_LIST_CACHE.clear()
        json.dump(["auggie:a", "auggie:c"], open(config.PINS_FILE, "w"))
        ids = [s["id"] for s in all_sessions()]
        self.assertLess(ids.index("auggie:c"), ids.index("auggie:a"))   # among pinned, newest first
        self.assertLess(ids.index("auggie:a"), ids.index("auggie:b"))   # both pinned above the unpinned one

    def test_store_roundtrip_and_corrupt_tolerance(self):
        from bob.store import _save_json, _load_json
        p = os.path.join(tempfile.mkdtemp(), "d.json")
        _save_json(p, {"x": [1, 2]})
        self.assertEqual(_load_json(p, None), {"x": [1, 2]})
        self.assertFalse(os.path.exists(p + ".tmp"))            # atomic: the temp file is swapped away
        open(p, "w").write("{ not valid json")
        self.assertEqual(_load_json(p, "DEFAULT"), "DEFAULT")   # corrupt file -> default, never throws

    def test_claude_search_and_semantics(self):
        from bob.registry import search_all
        d = os.path.join(config.PROJECTS, "p"); os.makedirs(d)
        def _wr(name, text):
            open(os.path.join(d, name + ".jsonl"), "w").write(json.dumps(
                {"cwd": "/p", "entrypoint": "cli", "timestamp": "2026-06-01T00:00:00Z",
                 "message": {"role": "user", "content": text}}) + "\n")
        _wr("aaa", "please fix the auth bug now")
        _wr("bbb", "unrelated deploy notes")
        _claude._META_CACHE.clear()
        ids = [r["id"] for r in search_all("auth bug")]
        self.assertIn("aaa", ids)                # both terms present -> match
        self.assertNotIn("bbb", ids)             # a term missing -> excluded (AND semantics)


class TestPollerInFlightGuard(unittest.TestCase):
    """Source pins for the in-flight guard on the two client pollers (app.js: loadSide()/poll()).

    Without a guard, setInterval(loadSide,5000) / setInterval(poll,2000) keep firing regardless
    of whether the previous call finished; when /api/list is genuinely slow (measured: 36.6s cold,
    >60s under load), stacked calls exhaust the browser's 6-socket-per-host budget and starve
    every other request on the page, including the terminal's own polling. These assertions pin
    the shape of the fix directly against the shipped app.js source (there is no JS engine in the
    stdlib) -- see TestPollerInFlightGuardExecuted below for a behavioural check that actually
    runs the guard logic under Node."""

    def setUp(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "bob", "web", "app.js"), encoding="utf-8") as fh:
            self.src = fh.read()

    def test_loadSide_has_its_own_inflight_flag(self):
        self.assertIn("let sideBusy=false;", self.src)
        i = self.src.index("async function loadSide(){")
        body_end = self.src.index("\nfunction pick(id)", i)   # loadSide is the last stmt before pick()
        body = self.src[i:body_end]
        self.assertIn("if(sideBusy)return;", body)     # guard at entry
        self.assertIn("sideBusy=true;", body)           # set before the fetch
        self.assertIn("finally{sideBusy=false;}", body)  # released unconditionally

    def test_poll_has_its_own_inflight_flag_independent_of_loadSide(self):
        # pollBusy's declaration now also introduces pollSeq (the race-fix's sequence number) on
        # the same statement -- assert the declaration exists without pinning exact spacing/
        # adjacency (e.g. "let pollBusy=false;" alone broke the moment pollSeq was added next to
        # it), and assert pollSeq is declared and reset to 0 alongside it.
        self.assertRegex(self.src, r"\blet\s+pollBusy\s*=\s*false\b")
        self.assertRegex(self.src, r"\bpollSeq\s*=\s*0\b")
        i = self.src.index("async function poll(){")
        body_end = self.src.index("\nconst KICON=", i)   # poll is the last stmt before KICON
        body = self.src[i:body_end]
        self.assertIn("pollBusy", body)
        self.assertIn("pollSeq", body)   # sequence number guards stale/out-of-order responses
        # released by the LATEST poll only: an aborted/superseded poll's finally must not free the
        # flag a newer request now holds (it would let every tick start a fetch and skip the
        # hung-fetch expiry). pollSeq only advances right after that newer poll sets pollBusy.
        self.assertIn("finally{ if(seq===pollSeq) pollBusy=false; }", body)
        # the two pollers must not share one flag -- a slow /api/list must not block /api/session
        self.assertNotIn("sideBusy", body)

    def test_guard_release_sits_in_a_finally_covering_the_fetch(self):
        # both releases must be reachable on the reject path too, not only after a successful
        # .json() parse -- i.e. the finally must wrap the try that contains the fetch/await, not
        # merely follow it as a sibling statement that a thrown error would skip.
        # Declaration pattern is a regex, not a literal substring: pollBusy's declaration line
        # grew a second variable (pollSeq) next to it for the race fix, and a literal
        # "let pollBusy=false;" match broke the instant that landed. Matching just the
        # `let <flag>=false` fragment (with flexible whitespace) is resilient to what else shares
        # the statement.
        for flag, decl_pattern in (
            ("sideBusy", r"\blet\s+sideBusy\s*=\s*false\b"),
            ("pollBusy", r"\blet\s+pollBusy\s*=\s*false\b"),
        ):
            m = re.search(decl_pattern, self.src)
            self.assertIsNotNone(m, "declaration for %s not found" % flag)
            start = m.start()
            # the nearest `try{` after the flag's declaration must be closed by a `finally` that
            # clears the same flag, before any other top-level `let `/`function ` declaration.
            try_idx = self.src.index("try{", start)
            # poll()'s release is conditional on being the latest request (seq===pollSeq)
            fm = re.compile(r"finally\{\s*(?:if\(seq===pollSeq\)\s*)?" + flag + r"=false;\s*\}").search(self.src, try_idx)
            self.assertIsNotNone(fm, "no finally releasing %s after its try{}" % flag)
            finally_idx = fm.start()
            # sanity bound: the finally must be close to its try (same function body), not some
            # unrelated finally{} further down the file
            self.assertLess(finally_idx - try_idx, 500, "finally{%s=false} is not the release for this try{}" % flag)

    def test_intervals_preserve_polling_fallback_and_recovery(self):
        # Stream slows polling; disconnected fallback and recovery both use the same timer.
        self.assertEqual(config.LIST_POLL_MS, 5000)
        self.assertEqual(config.LIST_STREAM_POLL_MS, 15000)
        self.assertIn("setInterval(sideTick,eventStreamOpen?LIST_STREAM_POLL_MS:LIST_POLL_MS);", self.src)
        self.assertIn("timer=setInterval(poll,2000);", self.src)


def _extract_js_block(src, start_marker, func_marker):
    """From `start_marker` (e.g. the flag's `let ...=false;` declaration) through the matching
    closing brace of the function introduced by `func_marker` (found at or after start_marker) --
    a self-contained snippet that declares both the flag and the guarded function, pasteable
    verbatim into a Node harness. Brace-counts the raw text; safe here because neither loadSide()
    nor poll() contains a stray unbalanced `{`/`}` inside a string (checked by hand -- poll()'s
    one template literal, `${esc(d.error)}: ${esc(cur)}`, contributes two balanced pairs)."""
    start = src.index(start_marker)
    open_idx = src.index("{", src.index(func_marker, start))
    depth = 0
    i = open_idx
    while i < len(src):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    return src[start:i + 1]


class TestPollerInFlightGuardExecuted(unittest.TestCase):
    """Behavioural (EXECUTED) counterpart to TestPollerInFlightGuard: the source pins above can
    confirm the SHAPE of the fix but not that it actually stops a second call from starting while
    the first is still pending, or that a rejected fetch truly unwedges the flag -- both are
    timing/control-flow properties that only show up by running the real functions. Extracted
    verbatim (by source-text slicing, not retyped) out of bob/web/app.js and executed under
    Node with mocked fetch/DOM globals, following the same pattern as
    tests/test_term_vt_exec.py (owned by another agent in this session; not modified here).

    Node is not a project dependency -- skipped outright when `node` isn't on PATH, so `make
    check` stays green without it, exactly like test_term_vt_exec.py."""

    _HAS_NODE = shutil.which("node") is not None

    @classmethod
    def setUpClass(cls):
        if not cls._HAS_NODE:
            return
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "bob", "web", "app.js"), encoding="utf-8") as fh:
            src = fh.read()
        cls._loadside_src = _extract_js_block(src, "let sideBusy=false;", "async function loadSide(){")
        # marker deliberately omits the trailing ";" -- pollBusy's declaration now shares its
        # statement with pollSeq ("let pollBusy=false, pollSeq=0;"), so a marker ending in ";"
        # would no longer match. Slicing starts at "let pollBusy=false" either way; the rest of
        # the declaration (", pollSeq=0;") is captured by the block extraction that follows since
        # it sits between this start point and poll()'s closing brace.
        cls._poll_src = _extract_js_block(src, "let pollBusy=false", "async function poll(){")

    _MOCKS = """
'use strict';
var window = {};   // app.js's server-owned board paging writes window.boardInitial/boardPage
var sessions = [];
var listNow = 0;
var cur = null;
var lastData = null;
var __renderSideCalls = 0, __loadFlagsCalls = 0, __renderCalls = 0, __checkCompletionsCalls = 0;
function renderSide(){ __renderSideCalls++; }
function loadFlags(){ __loadFlagsCalls++; }
function render(d){ __renderCalls++; }
function checkCompletions(d){ __checkCompletionsCalls++; }
var sessAbort = { signal: undefined };   // poll() rides it; resetSession swaps it on a switch
var sessRefreshing = false, snapTtlMin = 0;   // poll()'s hung-fetch check / loadSide()'s TTL header read
function sessShown(){ return false; }
function sessLanded(id, d){ lastData = d; render(d); return true; }   // app.js: cache + renderFor + clear loading mark
function esc(s){ return String(s); }
function serverRestarted(res){ return false; }
function loadPending(){}
var termCount = null;   // loadSide()'s X-Term-Count read target -- see app.js's own declaration
var SIDE_EXT = [];      // loadSide() fires this after renderSide(); empty here, same as a page
                         // with no terminal-feature module loaded -- the guard behaviour under
                         // test doesn't depend on any hook actually being registered
function $(id){ return { innerHTML: '', textContent: '' }; }

var __fetchCalls = [];
function cachedJSON(url, options) { return fetch(url, options); }
function fetch(url) {
  return new Promise(function (resolve, reject) {
    __fetchCalls.push({ url: url, resolve: resolve, reject: reject });
  });
}
function __resolveList(i) {
  __fetchCalls[i].resolve({ headers: { get: function () { return null; } }, json: function () { return Promise.resolve([]); } });
}
function __resolveSession(i) {
  __fetchCalls[i].resolve({ ok: true, status: 200, json: function () { return Promise.resolve({}); } });
}
"""

    def _run(self, js_source):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "harness.js")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(js_source)
            proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise AssertionError(
                "node harness exited %d\n--- stdout ---\n%s\n--- stderr ---\n%s"
                % (proc.returncode, proc.stdout, proc.stderr)
            )
        try:
            return json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception as e:
            raise AssertionError(
                "could not parse JSON from node harness output: %r\nfull stdout:\n%s\nstderr:\n%s"
                % (e, proc.stdout, proc.stderr)
            )

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_loadSide_second_call_is_a_noop_while_first_is_pending(self):
        script = self._MOCKS + self._loadside_src + """
async function main() {
  var p1 = loadSide();
  var p2 = loadSide();   // must NOT fetch again -- previous call hasn't settled
  var callsWhilePending = __fetchCalls.length;
  __resolveList(0);
  await p1; await p2;
  console.log(JSON.stringify({ callsWhilePending: callsWhilePending, busyAfter: sideBusy, renderSideCalls: __renderSideCalls }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertEqual(result["callsWhilePending"], 1, "a second loadSide() while one is in flight must not issue a new fetch")
        self.assertFalse(result["busyAfter"], "the guard must be released once the pending call settles")
        self.assertEqual(result["renderSideCalls"], 1, "only the single real fetch should have rendered")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_loadSide_guard_released_on_rejected_fetch(self):
        script = self._MOCKS + self._loadside_src + """
async function main() {
  var p1 = loadSide();
  __fetchCalls[0].reject(new Error('network down'));
  await p1;
  var busyAfterFailure = sideBusy;
  // guard must not be wedged permanently "in flight" -- a second call must fetch again
  var p2 = loadSide();
  var fetchedAgain = __fetchCalls.length === 2;
  __resolveList(1);
  await p2;
  console.log(JSON.stringify({ busyAfterFailure: busyAfterFailure, fetchedAgain: fetchedAgain }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertFalse(result["busyAfterFailure"], "a rejected fetch must clear the guard, not leave it stuck")
        self.assertTrue(result["fetchedAgain"], "after a failure the next loadSide() must be allowed to fetch")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_poll_second_call_is_a_noop_while_first_is_pending(self):
        script = self._MOCKS + self._poll_src + """
async function main() {
  cur = "sess1";
  var p1 = poll();
  var p2 = poll();   // must NOT fetch again -- previous call hasn't settled
  var callsWhilePending = __fetchCalls.length;
  __resolveSession(0);
  await p1; await p2;
  console.log(JSON.stringify({ callsWhilePending: callsWhilePending, busyAfter: pollBusy, renderCalls: __renderCalls }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertEqual(result["callsWhilePending"], 1, "a second poll() while one is in flight must not issue a new fetch")
        self.assertFalse(result["busyAfter"], "the guard must be released once the pending call settles")
        self.assertEqual(result["renderCalls"], 1)

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_poll_guard_released_on_rejected_fetch(self):
        script = self._MOCKS + self._poll_src + """
async function main() {
  cur = "sess1";
  var p1 = poll();
  __fetchCalls[0].reject(new Error('network down'));
  await p1;
  var busyAfterFailure = pollBusy;
  var p2 = poll();
  var fetchedAgain = __fetchCalls.length === 2;
  __resolveSession(1);
  await p2;
  console.log(JSON.stringify({ busyAfterFailure: busyAfterFailure, fetchedAgain: fetchedAgain }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertFalse(result["busyAfterFailure"], "a rejected fetch must clear the guard, not leave it stuck")
        self.assertTrue(result["fetchedAgain"], "after a failure the next poll() must be allowed to fetch")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_poll_current_in_order_response_is_applied(self):
        # the baseline "happy path" for the seq/id guard: a response that lands while it is both
        # the latest poll issued (seq===pollSeq) and still for the selected session (id===cur)
        # must be painted -- lastData set, render()/loadFlags()/checkCompletions() all invoked.
        script = self._MOCKS + self._poll_src + """
async function main() {
  cur = "sess1";
  var p1 = poll();
  __fetchCalls[0].resolve({ ok: true, status: 200, json: function () { return Promise.resolve({ marker: "sess1-payload" }); } });
  await p1;
  console.log(JSON.stringify({
    renderCalls: __renderCalls, loadFlagsCalls: __loadFlagsCalls, checkCompletionsCalls: __checkCompletionsCalls,
    lastData: lastData, busyAfter: pollBusy
  }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertEqual(result["renderCalls"], 1, "a current, in-order response must be painted")
        self.assertEqual(result["loadFlagsCalls"], 1)
        self.assertEqual(result["checkCompletionsCalls"], 1)
        self.assertEqual(result["lastData"], {"marker": "sess1-payload"}, "lastData must be set to the response that was actually applied")
        self.assertFalse(result["busyAfter"])

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_poll_response_after_selection_changed_is_discarded(self):
        # the primary race this fix closes: the user switches to a different session while the
        # first session's /api/session fetch is still in flight. The stale response must not be
        # painted under the new session's header (id!==cur when it lands).
        script = self._MOCKS + self._poll_src + """
async function main() {
  cur = "sess1";
  var p1 = poll();                 // fetch issued for sess1
  cur = "sess2";                   // user selects a different session before it resolves
  __fetchCalls[0].resolve({ ok: true, status: 200, json: function () { return Promise.resolve({ marker: "stale-sess1-payload" }); } });
  await p1;
  console.log(JSON.stringify({
    renderCalls: __renderCalls, loadFlagsCalls: __loadFlagsCalls, checkCompletionsCalls: __checkCompletionsCalls,
    lastData: lastData, busyAfter: pollBusy
  }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertEqual(result["renderCalls"], 0, "a response for a session the user has navigated away from must never be painted")
        self.assertEqual(result["loadFlagsCalls"], 0)
        self.assertEqual(result["checkCompletionsCalls"], 0)
        self.assertIsNone(result["lastData"], "lastData must not be overwritten by a stale response")
        self.assertFalse(result["busyAfter"], "the guard must still be released even though the response was discarded")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_poll_stale_out_of_order_seq_for_same_session_is_discarded(self):
        # Belt-and-suspenders half of the same guard: even when the session id hasn't changed, a
        # reply must be discarded if it is no longer the latest request issued (seq!==pollSeq).
        # pollBusy already serializes poll()'s own real dispatches (a second call while one is
        # pending is a no-op, see test_poll_second_call_is_a_noop_while_first_is_pending), so an
        # actually-out-of-order pair of in-flight requests can't be produced by calling poll()
        # twice through the public entry point. To exercise the seq check itself in isolation, we
        # bump the module-level `pollSeq` counter directly between issuing the fetch and resolving
        # it -- modelling "a newer request was issued and this reply is now stale" the same way a
        # genuinely concurrent caller would, without fighting the pollBusy guard to get there.
        script = self._MOCKS + self._poll_src + """
async function main() {
  cur = "sess1";
  var p1 = poll();          // captures seq=1, id="sess1"
  pollSeq++;                 // simulate a newer request having been issued in the meantime
  __fetchCalls[0].resolve({ ok: true, status: 200, json: function () { return Promise.resolve({ marker: "stale-seq-payload" }); } });
  await p1;
  console.log(JSON.stringify({
    renderCalls: __renderCalls, loadFlagsCalls: __loadFlagsCalls, checkCompletionsCalls: __checkCompletionsCalls,
    lastData: lastData, busyAfter: pollBusy, pollSeqAfter: pollSeq
  }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertEqual(result["renderCalls"], 0, "a reply for a superseded seq must never be painted, even for the same session id")
        self.assertEqual(result["loadFlagsCalls"], 0)
        self.assertEqual(result["checkCompletionsCalls"], 0)
        self.assertIsNone(result["lastData"], "lastData must not be overwritten by an out-of-order reply")
        # The synthetic pollSeq++ stands for a newer request, and in real code that request set
        # pollBusy itself (pollSeq only advances right after pollBusy=true) and releases it in
        # its own finally. So the stale poll must leave the flag alone.
        self.assertTrue(result["busyAfter"], "a superseded poll must not release the guard the newer request owns")
        self.assertEqual(result["pollSeqAfter"], 2, "sanity: the simulated newer request is still reflected in pollSeq")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_loadSide_and_poll_guards_are_independent(self):
        # a slow /api/list must not block /api/session refreshes, or vice versa -- both guarded
        # calls made while both are "slow" (unresolved) must each issue their own fetch.
        script = self._MOCKS + self._loadside_src + self._poll_src + """
async function main() {
  cur = "sess1";
  var pList1 = loadSide();     // pending, unresolved
  var pSess1 = poll();         // pending, unresolved -- must NOT be blocked by loadSide's guard
  var callsWhileBothPending = __fetchCalls.length;
  __resolveList(0);
  __resolveSession(1);
  await pList1; await pSess1;
  console.log(JSON.stringify({ callsWhileBothPending: callsWhileBothPending }));
}
main().catch(function (e) { console.error(e.stack || String(e)); process.exit(1); });
"""
        result = self._run(script)
        self.assertEqual(result["callsWhileBothPending"], 2, "loadSide() and poll() must guard independently, not share one flag")


# ---------------------------------------------------------------------------------------------
# T15: pending-work worker, end to end on a realistic fake machine (all temp; real gh/~/.claude untouched)
# ---------------------------------------------------------------------------------------------
import contextlib as _contextlib
import hashlib as _hashlib
import io as _io
from bob import pending as _pending
from bob import registry as _registry
from tests.pending_fixture import make_fixture as _make_fixture, requires_git as _requires_git
from tests.test_cr_routes import _ServerCase as _CrServerCase


def _tree_digest(root):
    """{relative path: sha1 | symlink target | 'dir'} for a tree; a `.git` DIRECTORY (a primary repo's admin
    area, which git itself touches) is skipped, a linked worktree's `.git` file is included."""
    out = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not (d == ".git" and not os.path.islink(os.path.join(dp, d)))]
        for n in dns + fns:
            fp = os.path.join(dp, n)
            rel = os.path.relpath(fp, root)
            if os.path.islink(fp):
                out[rel] = "-> " + os.readlink(fp)
            elif os.path.isdir(fp):
                out[rel] = "dir"
            else:
                with open(fp, "rb") as fh:
                    out[rel] = _hashlib.sha1(fh.read()).hexdigest()
    return out


@_requires_git
class TestPendingWorkEndToEnd(_CrServerCase):
    """CLI list-only pass, then the HTTP routes, then a Safe-delete pass, over one fake machine."""

    def _transcript(self, slug, sid, cwd, age_days=0):
        d = os.path.join(config.PROJECTS, slug)
        os.makedirs(d, exist_ok=True)
        fp = os.path.join(d, sid + ".jsonl")
        with open(fp, "w") as fh:
            fh.write(json.dumps({"type": "user", "cwd": cwd, "sessionId": sid, "timestamp": "2026-11-01T10:00:00Z",
                                 "message": {"role": "user", "content": "work on " + os.path.basename(cwd)}}) + "\n")
        if age_days:
            t = time.time() - age_days * 86400
            os.utime(fp, (t, t))

    def _put(self, path, text="x\n", age_days=10):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
        t = time.time() - age_days * 86400
        os.utime(path, (t, t))

    def _age_dirs(self, root, days=10):
        t = time.time() - days * 86400
        for dp, dns, _fns in os.walk(root):
            for d in dns:
                os.utime(os.path.join(dp, d), (t, t))
            os.utime(dp, (t, t))

    def setUp(self):
        super().setUp()
        fx = self.fx = _make_fixture(self)
        for name in ("PENDING_CLEAN", "PENDING_INTERVAL"):
            p = mock.patch.object(config, name, getattr(config, name))
            p.start()
            self.addCleanup(p.stop)
        # the REAL registry, but only the Claude provider and only the fake ~/.claude/projects
        for target, attr, val in ((_registry, "PROVIDERS", [_registry.ClaudeProvider()]),
                                  (_pending, "all_cwds", _registry.all_cwds)):
            p = mock.patch.object(target, attr, val)
            p.start()
            self.addCleanup(p.stop)
        # --- repo A: primary checkout (clean) with linked worktrees in several states
        self.dirty = fx.worktree("feat-dirty")
        self._write(self.dirty, "a.txt", "one\nedited line\n")
        self._write(self.dirty, "notes.md", "scratch notes\n")
        self.unpushed = fx.worktree("feat-unpushed")
        fx.commit(self.unpushed, "feature.py", "print('hi')\n", msg="add feature")
        self.merged = fx.worktree("feat-merged")
        fx.age(self.merged, 10)
        self.gone = fx.worktree("feat-gone")
        shutil.rmtree(self.gone)
        # --- repo B: no commits yet; repo C lives one level below a plain parent-folder cwd
        self.nocommit = os.path.join(fx.root, "fresh")
        fx.git(fx.root, "init", "-b", "main", self.nocommit)
        self.parent = os.path.join(fx.root, "parent")
        self.child = os.path.join(self.parent, "child")
        os.makedirs(self.parent)
        fx.git(self.parent, "init", "-b", "main", self.child)
        fx.commit(self.child, "c.txt", "child\n")
        # --- transcripts of the fake ~/.claude (the merged worktree's is old)
        self._transcript("-repo", "sess-primary", fx.repo)
        self._transcript("-dirty", "sess-dirty", self.dirty)
        self._transcript("-unpushed", "sess-unpushed", self.unpushed)
        self._transcript("-merged", "sess-merged", self.merged, age_days=10)
        self._transcript("-gone", "sess-gone", self.gone)
        self._transcript("-fresh", "sess-fresh", self.nocommit)
        self._transcript("-parent", "sess-parent", self.parent)
        # --- jobs: one working, one done (plain tmp), one done whose tmp holds a .git dir
        jobs = fx.paths["JOBS_DIR"]
        fx.job("job-working", "running", cwd=self.unpushed, sessionId="sess-unpushed")
        self._put(os.path.join(jobs, "job-working", "tmp", "wip.txt"))
        fx.job("job-done", "done", cwd=fx.repo, sessionId="sess-job-done")
        self._put(os.path.join(jobs, "job-done", "tmp", "out", "result.txt"), "result\n")
        fx.job("job-git", "done", cwd=fx.repo, sessionId="sess-job-git")
        self._put(os.path.join(jobs, "job-git", "tmp", "proj", ".git", "HEAD"), "ref: refs/heads/x\n")
        self.t_working, self.t_done, self.t_git = (os.path.join(jobs, j, "tmp") for j in ("job-working", "job-done", "job-git"))
        for t in (self.t_working, self.t_done, self.t_git):
            self._age_dirs(t)
        # --- scratch root: an old tree whose session still has a recent transcript
        self.scratch = os.path.join(fx.paths["SCRATCH_ROOT"], "-repo", "sess-dirty")
        self._put(os.path.join(self.scratch, "tool-results", "big.txt"), "data\n")
        self._age_dirs(self.scratch)
        os.chmod(fx.paths["SCRATCH_ROOT"], 0o700)

    @staticmethod
    def _write(cwd, name, text):
        with open(os.path.join(cwd, name), "w") as fh:
            fh.write(text)

    def _cli(self, *argv):
        buf = _io.StringIO()
        with _contextlib.redirect_stdout(buf):
            rc = _pending.cli_main(list(argv))
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def test_t15_machine_cli_then_routes_then_safe_delete(self):
        fx = self.fx
        trees = {"primary": fx.repo, "dirty": self.dirty, "unpushed": self.unpushed, "merged": self.merged,
                 "fresh": self.nocommit, "child": self.child, "t_working": self.t_working, "t_done": self.t_done,
                 "t_git": self.t_git, "scratch": self.scratch, "projects": config.PROJECTS}
        before = {k: _tree_digest(v) for k, v in trees.items()}
        wt_list_before = fx.git(fx.repo, "worktree", "list", "--porcelain")

        # ---- pass 1: the CLI, list-only
        rep = json.loads(self._cli("--dry-run", "--json"))
        self.assertEqual(rep["mode"], "dry-run")
        names = {os.path.basename(i["path"]): i for i in rep["items"]}
        self.assertEqual(sorted(names), sorted(["repo", "feat-dirty", "feat-unpushed", "feat-merged", "feat-gone",
                                                "fresh", "child"]))
        self.assertEqual({n: i["verdict"] for n, i in names.items()},
                         {"repo": "clean", "feat-dirty": "pending", "feat-unpushed": "pending", "feat-merged": "clean",
                          "feat-gone": "missing", "fresh": "pending", "child": "pending"})
        self.assertEqual(names["feat-dirty"]["reason"], "1 uncommitted, 1 untracked")
        self.assertEqual(names["feat-unpushed"]["reason"], "1 unpushed")
        self.assertEqual(names["feat-gone"]["reason"], "worktree directory gone")
        self.assertEqual(names["fresh"]["reason"], "no commits yet")
        self.assertEqual(names["child"]["reason"], "1 unpushed")
        self.assertEqual(names["feat-merged"]["reason"], "merged into origin/main")
        self.assertEqual([n for n, i in names.items() if i["deletable"]], ["feat-merged"])
        tmp = {os.path.relpath(t["path"], fx.root): t for t in rep["tmp"]}
        self.assertEqual(sorted(tmp), ["jobs/job-done/tmp", "jobs/job-git/tmp", "jobs/job-working/tmp",
                                       "scratch/-repo/sess-dirty"])
        self.assertEqual(tmp["jobs/job-done/tmp"]["verdict"], "stale")
        self.assertEqual(tmp["jobs/job-git/tmp"]["reason"], "holds a git repo")
        self.assertEqual(tmp["jobs/job-working/tmp"]["reason"], "job running")
        self.assertEqual(tmp["scratch/-repo/sess-dirty"]["reason"], "recent transcript")
        self.assertEqual(sorted(w["path"] for w in rep["would_delete"]), sorted([self.merged, self.t_done, fx.repo]))
        self.assertEqual((rep["deleted"], rep["refused"]), ([], []))
        # nothing deleted in list-only mode
        self.assertEqual({k: _tree_digest(v) for k, v in trees.items()}, before)
        self.assertEqual(fx.git(fx.repo, "worktree", "list", "--porcelain"), wt_list_before)

        # ---- the server routes
        st, got = self._get_json("/api/pending")
        self.assertEqual(st, 200)
        self.assertEqual(sorted(i["path"] for i in got["items"]), sorted(i["path"] for i in rep["items"]))
        order = [i["verdict"] for i in got["items"]]
        self.assertEqual(order[:5], ["pending"] * 4 + ["missing"])      # unfinished work first
        card = got["card"]
        self.assertTrue(card["show"])
        self.assertEqual(card["count"], 6)                               # 4 pending + 1 missing + 1 stale tmp
        self.assertRegex(card["summary"], r"^5 worktrees with unfinished work \(oldest idle \d+d\); 1 stale tmp tree$")
        self.assertEqual(card["as_of"], time.strftime("%Y-%m-%d"))
        self.assertFalse(got["running"])

        st, d = self._get_json("/api/pending/item?id=" + names["feat-dirty"]["id"])
        self.assertEqual(st, 200)
        self.assertIn("edited line", d["md"])                            # the uncommitted diff content
        self.assertIn("notes.md", d["md"])                               # the untracked file
        self.assertEqual(d["resume"]["cwd"], fx.repo)
        self.assertNotRegex(d["resume"]["prompt"], r"[\x00-\x1f]")       # a single line
        self.assertIn(self.dirty, d["resume"]["prompt"])
        st, u = self._get_json("/api/pending/item?id=" + names["feat-unpushed"]["id"])
        self.assertEqual(st, 200)
        self.assertIn("add feature", u["md"])                            # the unpushed commit
        self.assertEqual(u["resume"]["cwd"], fx.repo)
        # its transcript links the worktree: Resume reopens that session with the live git state
        self.assertEqual(u["resume"]["session"], "sess-unpushed")
        self.assertIn("1 commits on no remote", u["resume"]["prompt"])
        self.assertNotRegex(u["resume"]["prompt"], r"[\x00-\x1f]")
        self.assertEqual(self._get_json("/api/pending/item?id=nope")[0], 404)
        self.assertEqual({k: _tree_digest(v) for k, v in trees.items()}, before)    # reading is read-only too

        # ---- pass 2: Safe delete (config file, then the CLI entry the scheduler uses)
        with open(config.CONFIG_FILE, "w") as fh:
            json.dump({"PENDING_CLEAN": "safe"}, fh)
        self._cli()
        st, after = self._get_json("/api/pending")
        self.assertEqual(after["mode"], "safe")
        self.assertEqual(after["refused"], [])
        removed = {(r["kind"], r["path"]) for r in after["deleted"]}
        # the clean merged idle worktree, the finished job's plain tmp, and the stale registration of the gone one
        self.assertEqual(removed, {("worktree", self.merged), ("scratch", self.t_done), ("prune", fx.repo)})
        self.assertFalse(os.path.exists(self.merged))
        self.assertFalse(os.path.exists(self.t_done))
        self.assertEqual(fx.git(fx.repo, "branch", "--list", "feat-merged"), "")
        self.assertNotIn(self.merged, fx.git(fx.repo, "worktree", "list", "--porcelain"))
        survivors = [k for k in trees if k not in ("merged", "t_done")]
        self.assertEqual({k: _tree_digest(trees[k]) for k in survivors}, {k: before[k] for k in survivors})
        for b in ("feat-dirty", "feat-unpushed", "feat-gone"):
            self.assertNotEqual(fx.git(fx.repo, "branch", "--list", b), "", b + " branch must survive")
        self.assertNotIn("stale tmp", after["card"]["summary"])


class TestMakeServeEnv(unittest.TestCase):
    """`make serve` must leave PORT unset unless the caller set it (cli --serve reuses the
    LaunchAgent plist's port only when PORT is absent from the env)."""
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _dry(self, *args, port=None):
        env = {k: v for k, v in os.environ.items() if k != "PORT"}
        if port is not None:
            env["PORT"] = port
        r = subprocess.run(["make", "-n", "serve", *args], cwd=self.ROOT, env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    @unittest.skipUnless(shutil.which("make"), "make not on PATH")
    def test_port_only_passed_when_caller_set_it(self):
        out = self._dry()
        self.assertIn("python3 -m bob --serve", out)
        self.assertNotIn("PORT=", out)
        self.assertIn("PORT=9000 python3 -m bob --serve", self._dry("PORT=9000"))
        self.assertIn("PORT=9001", self._dry(port="9001"))


class TestLastLoginEndToEnd(unittest.TestCase):
    """Real server on an ephemeral port: /api/claude/auth serves last_login; the page ships both login buttons."""

    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()
        d = tempfile.mkdtemp()
        for k, v in (("AUTH", ""), ("CONFIG_FILE", os.path.join(d, "config.json")),
                     ("LAST_LOGIN_FILE", os.path.join(d, "last_login.json"))):
            p = mock.patch.object(config, k, v)
            p.start()
            self.addCleanup(p.stop)
        m = mock.patch.object(_server, "claude_auth_status", return_value={
            "available": True, "logged_in": True, "auth_method": "claude.ai", "subscription": "max",
            "label": "Logged in", "error": ""})
        m.start()
        self.addCleanup(m.stop)
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.addCleanup(self.srv.server_close)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_auth_route_serves_last_login(self):
        st, body = self._get("/api/claude/auth")
        self.assertEqual(st, 200)
        self.assertIsNone(json.loads(body).get("last_login"))
        from bob import store
        self.assertTrue(store.record_login("ok"))
        st, body = self._get("/api/claude/auth")
        ll = json.loads(body)["last_login"]
        self.assertEqual(st, 200)
        self.assertEqual(ll["outcome"], "ok")
        self.assertTrue(ll["label"])
        self.assertIsInstance(ll["at"], (int, float))
        self.assertIsInstance(ll["ok_at"], (int, float))

    def test_page_has_both_login_buttons(self):
        st, body = self._get("/")
        self.assertEqual(st, 200)
        page = body.decode("utf-8")
        self.assertIn("Log in with Console (API)", page)
        self.assertIn("login('console')", page)
        self.assertIn("login('claudeai')", page)
        self.assertIn("Last login: ", page)
        i = page.index("cr-claude-login-block")
        block = page[i - 300:i + 4000]
        self.assertNotIn("location.hostname", block)
        self.assertNotIn("location.host", block)
        # no phone (<=600px) or tablet (601-900px) media block touches the login controls
        for m in re.finditer(r"@media[^{]*(max-width:\s*600px|min-width:\s*601px)[^{]*\{", page):
            depth, j = 1, m.end()
            while j < len(page) and depth:
                depth += {"{": 1, "}": -1}.get(page[j], 0)
                j += 1
            self.assertNotIn("cr-claude-login", page[m.end():j])


if __name__ == "__main__":
    unittest.main()

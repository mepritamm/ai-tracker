"""Rule-R fixture and the base goldens (step 0).

Builds one synthetic Claude session that carries every optional key the rule-R routes can
carry and the five rule-R secrets, serves it from a real handler, and records -- on the
UNTOUCHED code (base 956453c) -- the exact key set of every rule-R answer at every nesting
level, plus the Config teardown sequences M3c/M3d.

No session content is real: every row here is constructed, every secret is a marker string.
The goldens are written once, before any feature change, by

    python3 -m tests._remote_fixture

and the RR tests (step 4) compare against them; this module adds no test of its own.
"""
import contextlib
import json
import os
import tempfile
import threading
from unittest import mock

import bob.config as config
from bob import server as _server
from bob.providers import claude
from tests.test_tunnel import _get

# A proxy header marks a request as remote (server._proxy_header). X-Forwarded-For is a
# proxy fingerprint but NOT a cloudflared marker (tunnel.via_tunnel keys on Cf-Connecting-Ip/
# Cf-Ray), so this is a plain remote caller, not a tunnel visit -- exactly rule R's subject.
PROXIED = {"X-Forwarded-For": "9.9.9.9"}

BASE_COMMIT = "956453c"
SID = "0123abcd-1111-2222-3333-444455556666"
AGENT_ID = "abc"

# Five distinct secrets, one per place rule R must never reach: an MCP tool input, a
# subagent's output, a Read result, a main-transcript output past 20,000 characters, and a
# readable thinking block. Each is a marker, never anything anyone typed.
SECRETS = {
    "mcp_input": "SECRET-MCP-IN-9f1a",
    "subagent_output": "SECRET-SUBAGENT-OUT-4b2c",
    "read_result": "SECRET-READ-RESULT-7d3e",
    "long_output": "SECRET-LONG-OUTPUT-1c5f",
    "thinking": "SECRET-THINKING-8a6d",
}

_MCP = "mcp__example__lookup"
_CMD_ID = "toolu-cmd-1"
_MCP_ID = "toolu-mcp-1"
_READ_ID = "toolu-read-1"
_LONG_ID = "toolu-long-1"
_WRITE_ID = "toolu-write-1"
_AGENT_CALL_ID = "toolu-agent-1"
_PENDING_ID = "toolu-pending-1"
_SHELL_ID = "shell-1"

_TS = "2026-12-01T10:00:%02d.000Z"


def _row(kind, sec, content):
    return {"type": kind, "timestamp": _TS % sec, "message": {"role": kind, "content": content}}


def _assistant_text(sec, text):
    return _row("assistant", sec, [{"type": "text", "text": text}])


def _tool_use(sec, tid, name, inp):
    return _row("assistant", sec, [{"type": "tool_use", "id": tid, "name": name, "input": inp}])


def _tool_result(sec, tid, content, is_error=False):
    block = {"type": "tool_result", "tool_use_id": tid, "content": content}
    if is_error:
        block["is_error"] = True
    return _row("user", sec, [block])


def _session_rows(file_path):
    """The main transcript. Order matters: the pending call is LAST (nothing after it)."""
    long_out = ("padding line for the long-output secret. " * 800) + SECRETS["long_output"]
    assert len(long_out) > 20000
    return [
        # A real prompt, so the session has a title and the pending call can follow it.
        _row("user", 0, "Build the alpha report"),
        _assistant_text(1, "The alpha report is ready. needle appears here."),
        # A command row with an id, and its output.
        _tool_use(2, _CMD_ID, "Bash", {"command": "echo alpha-one", "description": "Alpha one"}),
        _tool_result(3, _CMD_ID, "alpha-one"),
        # A file edit, so /api/diff has an operation.
        _tool_use(4, _WRITE_ID, "Write", {"file_path": file_path, "content": "hello\n"}),
        _tool_result(5, _WRITE_ID, "File created"),
        # A Read whose RESULT carries a secret.
        _tool_use(6, _READ_ID, "Read", {"file_path": "/x/readme.md"}),
        _tool_result(7, _READ_ID, SECRETS["read_result"]),
        # An MCP call whose INPUT carries a secret (and which is NOT left open).
        _tool_use(8, _MCP_ID, _MCP, {"token": SECRETS["mcp_input"], "query": "hello"}),
        _tool_result(9, _MCP_ID, "mcp done"),
        # A Bash output past 20,000 characters carrying the fifth-place secret.
        _tool_use(10, _LONG_ID, "Bash", {"command": "cat big.txt", "description": "Big output"}),
        _tool_result(11, _LONG_ID, long_out),
        # A background shell, so the session has a `shells` row.
        _tool_use(12, "toolu-shell-1", "Bash",
                  {"command": "sleep 60", "description": "Background", "run_in_background": True}),
        _tool_result(13, "toolu-shell-1",
                     "Command running in background with ID: %s. Output is being written "
                     "to: /tmp/%s.output." % (_SHELL_ID, _SHELL_ID)),
        # An Agent dispatch, so the detail's `agents` list is not empty.
        _tool_use(14, _AGENT_CALL_ID, "Agent",
                  {"description": "Research agent", "subagent_type": "general-purpose",
                   "prompt": "research the docs"}),
        _tool_result(15, _AGENT_CALL_ID, "Agent started"),
        # A readable thinking block carrying a secret. Nothing after it opens a call.
        _row("assistant", 16, [{"type": "thinking", "thinking": SECRETS["thinking"],
                                "signature": "sig-not-a-secret"}]),
        _assistant_text(17, "Thinking finished."),
        # A request row with from_tracker: a queued bob note (human origin).
        {"type": "attachment", "timestamp": _TS % 18,
         "attachment": {"type": "queued_command", "commandMode": "prompt",
                        "origin": {"kind": "human"},
                        "prompt": "[bob note] keep going please"}},
        # A narrative row with from_agent: a delivered peer hand-back.
        {"type": "attachment", "timestamp": _TS % 19,
         "attachment": {"type": "queued_command", "commandMode": "prompt",
                        "origin": {"kind": "peer", "handback": True,
                                   "senderTaskId": AGENT_ID, "name": "scout",
                                   "handbackReportText": "Agent checked the docs; nothing alarming."}}},
        # The ONE open Bash call (no result): the pending permission call, named.
        _tool_use(20, _PENDING_ID, "Bash",
                  {"command": "rm -rf /tmp/demo", "description": "Remove the demo dir"}),
    ]


def _agent_rows():
    """A subagent with >50 messages (so /api/agent carries messages_total) and one of its
    tool RESULTS carrying a secret."""
    rows = [_row("user", 0, "Research the thing")]
    for i in range(60):
        rows.append(_assistant_text(i + 1, "agent message %02d" % i))
    rows.append(_tool_use(61, "toolu-agent-read", "Read", {"file_path": "/x/notes.md"}))
    rows.append(_tool_result(62, "toolu-agent-read", SECRETS["subagent_output"]))
    return rows


def _write(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def build(root):
    """Create the fixture under `root`; return the ids a caller needs. Idempotent per root."""
    projects = os.path.join(root, "projects")
    project = os.path.join(projects, "proj")
    os.makedirs(project, exist_ok=True)
    path = os.path.join(project, SID + ".jsonl")
    file_path = os.path.join(project, "note.txt")
    with open(file_path, "w", encoding="utf-8") as fh:
        fh.write("hello\n")
    _write(path, _session_rows(file_path))
    _write(os.path.join(project, SID, "subagents", "agent-%s.jsonl" % AGENT_ID), _agent_rows())
    with open(os.path.join(project, SID, "subagents", "agent-%s.meta.json" % AGENT_ID), "w") as fh:
        json.dump({"description": "Research agent", "finished": True}, fh)
    return {
        "root": root,
        "projects": projects,
        "sid": SID,
        "path": path,
        "file_path": file_path,
        "agent": AGENT_ID,
        "pending_id": _PENDING_ID,
        "cmd_id": _CMD_ID,
        "shell_id": _SHELL_ID,
    }


@contextlib.contextmanager
def env(root, pending_since=None):
    """Patch the app's filesystem homes at `root` and report the pending permission wait."""
    paths = {
        "PROJECTS": os.path.join(root, "projects"),
        "LIVE_SESSIONS_DIR": os.path.join(root, "sessions"),
        "JOBS_DIR": os.path.join(root, "jobs"),
        "TASKS_DIR": os.path.join(root, "tasks"),
        "AUGMENT_DIR": os.path.join(root, "augment"),
        "AUGGIE_SESSIONS": os.path.join(root, "augment", "sessions"),
    }
    for value in paths.values():
        os.makedirs(value, exist_ok=True)
    # Keep the wrapper scan away from the developer's real PATH/wrappers.
    patchers = [mock.patch.object(config, k, v) for k, v in paths.items()]
    patchers.append(mock.patch.object(config, "AUTH", ""))
    since = pending_since if pending_since is not None else 1797847200
    patchers.append(mock.patch.object(
        claude, "live_waits", lambda: {SID: {"for": "permission prompt", "since": since}}))
    for p in patchers:
        p.start()
    try:
        yield
    finally:
        for p in reversed(patchers):
            p.stop()


@contextlib.contextmanager
def serving():
    """A real handler server on an ephemeral loopback port (never 8787/8790)."""
    srv = _server.Server(("127.0.0.1", 0), _server.Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        srv.shutdown()
        srv.server_close()


def shape(value):
    """Every key set at every nesting level; scalars collapse to null, lists keep their rows."""
    if isinstance(value, dict):
        return {k: shape(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [shape(v) for v in value]
    return None


def _get_json(port, path, headers=PROXIED):
    st, body, _h = _get(port, path, headers=headers)
    try:
        return st, json.loads(body)
    except ValueError:
        return st, None


def remote_shapes(port, built):
    """Hit every rule-R route as a remote caller and record status + key shape."""
    sid = built["sid"]
    st, detail = _get_json(port, "/api/session?id=" + sid)
    # The diff ref and the first command id come from the (remote) session answer itself.
    file_ref = ""
    for f in detail.get("files") or []:
        if f.get("ref"):
            file_ref = f["ref"]
            break
    out = {
        "/api/session": {"status": st, "shape": shape(detail)},
        "/api/narration": _route(port, "/api/narration?id=%s&offset=0&limit=50" % sid),
        "/api/session_search": _route(port, "/api/session_search?id=%s&q=alpha" % sid),
        "/api/output": _route(port, "/api/output?id=%s&cmd=%s" % (sid, built["cmd_id"])),
        "/api/agent": _route(port, "/api/agent?id=%s&agent=%s" % (sid, built["agent"])),
        "/api/diff": _route(port, "/api/diff?id=%s&ref=%s" % (sid, file_ref)),
    }
    return out


def _route(port, path):
    st, obj = _get_json(port, path)
    return {"status": st, "shape": shape(obj)}


def capture_remote_shapes(dest):
    """Write the remote key-set golden, measured on the untouched code."""
    root = tempfile.mkdtemp(prefix="remote-fixture-")
    built = build(root)
    with env(root), serving() as port:
        data = {
            "commit": BASE_COMMIT,
            "note": "Remote key sets measured on base, before wave 1. Every key set here is "
                    "today's answer to a proxy-header (remote) caller.",
            "routes": remote_shapes(port, built),
        }
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return data


# --- Config teardown (M3c/M3d) --------------------------------------------------------
# The stack/URL/visible-layer baseline for the agent-map pane, Show me, and a browser Back
# over a route-less popup. M3c runs in the same ui.js + ext_cr_dialogs.js harness
# tests/test_cr_modal_stack.py uses; M3d needs the router, so it runs the assembled bundle
# with tests/test_ui_routes.py's history shim. Each sequence gets a fresh node process, so
# no sequence inherits another's dialog stack.

_SNAP_JS = r"""
function snap(tag) {
  return {
    tag: tag,
    top: window.CR.dialogs.topName(),
    url: window.location.pathname + window.location.search,
    wraps: root.querySelectorAll('.cr-dialog-wrap').length,
    scrims: root.querySelectorAll('.ui-scrim').length,
    dialogs: root.querySelectorAll('.cr-dialog').length,
    showme: root.querySelectorAll('.cr-showme-tag').length,
    front: !!window.UI.modals.front()
  };
}
function esc() {
  // A real browser reports an exception in one listener and still runs the rest.
  __keys.forEach(function (fn) { try { fn({ key: 'Escape', keyCode: 27, preventDefault: function () {} }); } catch (e) {} });
}
var opened = [];
var ctx = { icon: function () { return ''; }, on: function () {},
            emit: function (name, payload) {
              if (name === 'dialog:opened' || name === 'dialog:closed') {
                opened.push(name + ':' + ((payload && payload.name) || ''));
              }
            } };
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.dialogs.mount(root, ctx);
"""

_MAP_TAIL = _SNAP_JS + r"""
var out = {};
window.CR.dialogs.open('agent-map', { sessionId: 's',
  session: { meta: { title: 'T' }, agents_bg: [ { aid: 'a1', task: 'x', state: 'running' } ] } });
var nodes = root.querySelectorAll('.cr-amap-btn');
if (nodes.length && nodes[0]._listeners.click) nodes[0]._listeners.click();
out.map_pane_open = snap('pane-open');
esc();
out.map_after_first_escape = snap('after-1-escape');
esc();
out.map_after_second_escape = snap('after-2-escapes');
out.map_events = opened.slice();
console.log('===ROUTE_TEARDOWN===' + JSON.stringify(out));
"""

_CONFIG_TAIL = _SNAP_JS + r"""
var out = {};
window.CR.dialogs.open('config', { section: 'Board', show: 'cfg:NOTIFY_CMD' });
out.config_showme = snap('config-showme');
esc();
out.config_after_first_escape = snap('config-after-1-escape');
esc();
out.config_after_teardown = snap('config-after-teardown');
out.config_events = opened.slice();
console.log('===ROUTE_TEARDOWN===' + JSON.stringify(out));
"""

_M3D_TAIL = _SNAP_JS + r"""
var out = {};
// The bundle's boot timer never fires under the fake DOM, so register its renderer and
// start the router by hand -- exactly the two calls init() makes.
UI.route.on(window.CR.boot.renderRoute);
UI.route.start();
window.history.state = { route: 'board' };
window.CR.dialogs.open('config', { section: 'Board', show: 'cfg:NOTIFY_CMD' });
out.before_popup = snap('config-routed');
window.CR.dialogs.open('flags', { flags: [] });
out.popup_open = snap('route-less-popup');
window.history.back();
out.after_back = snap('after-back');
out.events = opened.slice();
console.log('===ROUTE_TEARDOWN===' + JSON.stringify(out));
"""

_PRE = r"""
window.location = {
  href: "http://localhost/", search: "", pathname: "/", hash: "",
  host: "localhost", hostname: "localhost", origin: "http://localhost"
};
window.history = (function () {
  function set(url) {
    var m = /^([^?#]*)(\?[^#]*)?(#.*)?$/.exec(String(url || "/"));
    window.location.pathname = m[1] || "/";
    window.location.search = m[2] || "";
    window.location.hash = m[3] || "";
    window.location.href = "http://localhost" + window.location.pathname +
      window.location.search + window.location.hash;
  }
  var stack = [{ s: null, u: "/" }], at = 0;
  var h = {
    state: stack[0].s,
    pushState: function (s, t, u) {
      stack = stack.slice(0, at + 1);
      stack.push({ s: s, u: u });
      at = stack.length - 1;
      this.state = stack[at].s; set(stack[at].u);
    },
    replaceState: function (s, t, u) {
      stack[at] = { s: s, u: u };
      this.state = stack[at].s; set(stack[at].u);
    },
    back: function () {
      if (at <= 0) return false;
      at--;
      this.state = stack[at].s; set(stack[at].u);
      (window.__listeners.popstate || []).forEach(function (fn) { fn({}); });
      return true;
    }
  };
  return h;
})();
window.__listeners = {};
window.addEventListener = function (type, fn) {
  (window.__listeners[type] = window.__listeners[type] || []).push(fn);
};
window.removeEventListener = function () {};
var __keys = [];
document.addEventListener = function (type, fn) { if (type === 'keydown') __keys.push(fn); };
window.ExtVT = {
  mountInto: function () {
    return { onStatus: function(){}, onNotice: function(){}, onForked: function(){},
             focus: function(){}, destroy: function(){} };
  },
  ttyQuery: function () { return ''; },
  ttyBody: function () { return {}; }
};
"""


def _run_node_harness(script):
    from tests.test_cr_rail_cap_and_selection import _run_node
    rc, stdout, stderr = _run_node(script)
    marker = "===ROUTE_TEARDOWN==="
    idx = stdout.find(marker)
    if rc != 0 or idx < 0:
        raise RuntimeError("teardown harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return json.loads(stdout[idx + len(marker):].strip())


def capture_route_teardown(dest):
    """Write the Config teardown golden, measured on the untouched code."""
    from tests.test_cr_rail_cap_and_selection import _DOM_MID, _dom_preamble
    from tests.test_cr_modal_stack import _read
    from tests.test_ui_routes import _bundle_js

    def light(tail):
        return _run_node_harness("\n".join([
            _dom_preamble(), _PRE, _read("ui.js"), _read("ext_cr_dialogs.js"), _DOM_MID, tail]))

    sequences = {"M3c": {}, "M3d": {}}
    sequences["M3c"].update(light(_MAP_TAIL))
    sequences["M3c"].update(light(_CONFIG_TAIL))
    sequences["M3d"].update(_run_node_harness("\n".join([
        _dom_preamble(), _PRE, _bundle_js(), _DOM_MID, _M3D_TAIL])))
    data = {
        "commit": BASE_COMMIT,
        "note": "Config teardown stack/URL/visible-layer baseline measured on base (step 0). "
                "M3c/M3d compare against this exactly.",
        "sequences": sequences,
    }
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return data


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    fixtures = os.path.join(here, "fixtures")
    os.makedirs(fixtures, exist_ok=True)
    out = capture_remote_shapes(os.path.join(fixtures, "remote_shapes_956453c.json"))
    print(json.dumps({"routes": sorted(out["routes"])}, indent=2))
    teardown = capture_route_teardown(os.path.join(fixtures, "route_teardown_956453c.json"))
    print(json.dumps(teardown["sequences"], indent=2))

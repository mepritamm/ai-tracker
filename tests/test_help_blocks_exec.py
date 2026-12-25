"""P7 — the action buttons mounted inside Setup and Help guide steps.

Executes the real assembled bundle (ui.js + app.js + every ext_*.js) under the
shared fake DOM. It proves the Help step mounts Config's OWN block factories
(never a copy): the service, update, Claude-login, tunnel, wrapper and LiteLLM
elements; the decision-10 confirms for service/tunnel/Claude login in BOTH
surfaces; the update 409 confirm inside the step; a wrapper create's 409 notice
reaching window.confirm verbatim; and one /api/help/state re-read after an
action. Skipped without node.
"""
import json
import os
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from aitracker import help_content, models
from tests.test_cr_rail_cap_and_selection import (  # noqa: E402
    _DOM_MID,
    _HAS_NODE,
    _dom_preamble,
    _extract_marker_json,
    _run_node,
)
from tests.test_help_screen_exec import _PRE, _bundle_js, _state_for  # noqa: E402


_STUB = r"""
var SCEN = window.__SCEN__;
var fetchLog = [];
var confirms = [];
var confirmAnswer = true;
window.confirm = function (t) { confirms.push(String(t)); return confirmAnswer; };
function J(body, status) {
  status = status || 200;
  return Promise.resolve({ ok: status >= 200 && status < 300, status: status,
    json: function () { return Promise.resolve(body); } });
}
window.fetch = function (url, opt) {
  opt = opt || {};
  var method = opt.method || 'GET';
  var body = opt.body ? JSON.parse(opt.body) : undefined;
  fetchLog.push([method, url, body]);
  if (url === '/api/help/state') return J(SCEN.state);
  if (url === '/api/service' && method === 'GET') return J(SCEN.svc);
  if (url === '/api/service') {
    var sr = SCEN.svcPost || { status: 200, body: SCEN.svc };
    return J(sr.body, sr.status);
  }
  if (url === '/api/update' && method === 'GET') return J(SCEN.update);
  if (url === '/api/update/apply') {
    var ar = (SCEN.applyReplies || []).shift() || { status: 200, body: {} };
    return J(ar.body, ar.status);
  }
  if (url === '/api/update/fetch') return J(SCEN.update);
  if (url.indexOf('/api/claude/auth') === 0) return J(SCEN.auth);
  if (url === '/api/tunnel' && method === 'GET') return J(SCEN.tunnel);
  if (url === '/api/tunnel/ctl') {
    var tr = SCEN.tunnelCtl || { status: 200, body: SCEN.tunnelOn };
    return J(tr.body, tr.status);
  }
  if (url === '/api/tunnel/reveal') return J(SCEN.reveal || {});
  if (url === '/api/models') return J(SCEN.models);
  if (url === '/api/models/wrapper') {
    var wr = SCEN.wrapperReply || { status: 200, body: {} };
    return J(wr.body, wr.status);
  }
  if (url === '/api/usage/openrouter?peek=1') return J({ key_set: true, file: 'cfg.json' });
  if (url === '/api/term/close') return J({ ok: true });
  if (url.indexOf('/api/term/attached?') === 0) return J({ claude_attached: true }, 200);
  return J({});
};
"""


_TAIL = r"""
function byAttr(node, attr, value, out) {
  out = out || [];
  (node._children || []).forEach(function (c) {
    if (c._attrs && c._attrs[attr] === value) out.push(c);
    byAttr(c, attr, value, out);
  });
  return out;
}
function txt(n) {
  if (!n) return '';
  if (n.tagName === '#TEXT') return n.textContent || '';
  // Most CR controls set the label through the `text` attribute (a plain
  // textContent property in this fake DOM); HELP.h builds text-node children.
  var s = n.textContent || '';
  (n._children || []).forEach(function (c) { s += txt(c); });
  return s;
}
function fire(node) {
  var fn = node && node._listeners && node._listeners.click;
  if (fn) fn({ target: node, preventDefault: function () {} });
}
function button(root, label) {
  var all = [];
  (function walk(n) {
    (n._children || []).forEach(function (c) {
      if (c.tagName === 'BUTTON' && txt(c) === label) all.push(c);
      walk(c);
    });
  })(root);
  return all[0] || null;
}
async function tick(n) {
  // _dom_preamble replaces window.setTimeout with a no-op, so wait on
  // microtasks; every fetch stub resolves in one.
  n = n || 60;
  for (var i = 0; i < n; i++) await Promise.resolve();
}
function stateFetches() {
  return fetchLog.filter(function (x) { return x[1] === '/api/help/state'; }).length;
}
function posts(path) {
  return fetchLog.filter(function (x) { return x[0] === 'POST' && x[1] === path; });
}
(async function () {
  var out = {};
  var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
  var dlg = makeReal('div'); dlg.isConnected = true; docBody.appendChild(dlg);
  var manifest = window.__HELP_MANIFEST__;
  var state = window.__HELP_STATE__;
  state.steps['launch.login'] = { status: 'todo', detail: '', needs: [] };
  window.CR.dialogs.mount(dlg, { icon: function () { return ''; }, readOnly: function () { return false; },
    on: function () {}, emit: function () {} });
  // setData before mount: mount() otherwise starts its own /api/help load,
  // which would overwrite the fixture manifest.
  window.CR.help.setData(manifest, state);
  window.CR.help.mount(root, { emit: function () {}, on: function () {} });

  var steps = [
    ['service', 'keep-running', 'service', '.cr-svc-block'],
    ['update', 'stay-current', 'update', '.cr-update-block'],
    ['claudeLogin', 'launch', 'login', '.cr-claude-login-block'],
    ['tunnel', 'remote', 'start', '.cr-tunnel-disclosure'],
    ['wrappers', 'mix-models', 'wrapper', '.mixwrappers'],
    ['litellm', 'mix-models', 'litellm', '.mixlitellm'],
    ['openrouterKey', 'openrouter', 'key', '.cr-or-key-block'],
  ];
  out.mounts = {};
  for (var i = 0; i < steps.length; i++) {
    var s = steps[i];
    window.location.hash = '#help/guide/' + s[1] + '/' + s[2];
    window.CR.help.route();
    await tick(12);
    var card = queryAllReal(root, '.cr-help-block').filter(function (n) {
      return n.getAttribute('data-block') === s[0];
    })[0];
    out.mounts[s[0]] = {
      card: !!card,
      el: card ? queryAllReal(card, s[3]).length : 0,
      toggle: s[0] === 'tunnel' && card ? queryAllReal(card, '.cr-toggle').length : 0,
    };
  }

  // A non-local viewer gets no action block, and the note says why.
  state.viewer = { local: false, readonly: false, terminal: true };
  window.CR.help.setData(manifest, state);
  out.nonLocal = {};
  for (var j = 0; j < steps.length; j++) {
    window.location.hash = '#help/guide/' + steps[j][1] + '/' + steps[j][2];
    window.CR.help.route();
    await tick(3);
    out.nonLocal[steps[j][0]] = {
      blocks: queryAllReal(root, '.cr-help-block').length,
      note: (function () {
        var n = queryAllReal(root, '.cr-help-viewonly')[0];
        return n ? txt(n) : '';
      })(),
    };
  }
  state.viewer = { local: true, readonly: false, terminal: true };
  window.CR.help.setData(manifest, state);

  // Update's 409 needs_confirm renders inside the mounted step.
  SCEN.applyReplies = [{ status: 409, body: { error: '2 open terminals will close', needs_confirm: true } }];
  window.location.hash = '#help/guide/stay-current/update';
  window.CR.help.route();
  await tick(8);
  var upd = queryAllReal(root, '.cr-update-block')[0];
  var upBtn = upd && button(upd, 'Update and restart');
  if (upBtn) { fire(upBtn); await tick(10); }
  out.updateConfirm = {
    text: upd ? txt(upd) : '',
    buttons: upd ? queryAllReal(upd, '.cr-update-confirm').length : 0,
    inside: upd ? queryAllReal(upd, '.cr-update-confirm').length === 1 : false,
  };

  // Wrapper create's 409 notice reaches the shared window.confirm verbatim.
  window.location.hash = '#help/guide/mix-models/wrapper';
  window.CR.help.route();
  await tick(12);
  var wb = queryAllReal(root, '.mixwrappers')[0];
  var create = wb && button(wb, 'Create wrapper');
  confirmAnswer = false;
  confirms = [];
  if (create) { fire(create); await tick(10); }
  out.wrapperNotice = confirms.slice();
  confirmAnswer = true;

  // The hand-edited wrapper's background-parity snippet is a collapsed,
  // labelled disclosure: the shell in its own box, the last-line change as a
  // separate step, and Copy in the header row (never over the code).
  var wb2 = queryAllReal(root, '.mixwrappers')[0];
  var det = wb2 && queryAllReal(wb2, '.mixbg-details')[0];
  var code = wb2 && queryAllReal(wb2, '.mixbg-pre')[0];
  var head = wb2 && queryAllReal(wb2, '.mixbg-head')[0];
  out.bgBlock = {
    label: wb2 ? txt(queryAllReal(wb2, '.mixbg-title')[0]) : '',
    summary: wb2 ? txt(queryAllReal(wb2, '.mixbg-summary')[0]) : '',
    collapsed: det ? !det.open : null,
    code: code ? txt(code) : '',
    step: wb2 ? queryAllReal(wb2, '.mixbg-step').length : 0,
    inline: wb2 ? queryAllReal(wb2, '.mixbg-inline').map(txt) : [],
    copyInHead: head ? queryAllReal(head, '.mixbg-copy').length : 0,
    copyInCode: code ? queryAllReal(code, '.mixbg-copy').length : 0
  };

  // Service: shared confirm in Help; Cancel posts nothing, accept posts once
  // and re-reads /api/help/state exactly once.
  window.location.hash = '#help/guide/keep-running/service';
  window.CR.help.route();
  await tick(8);
  var svc = queryAllReal(root, '.cr-svc-block')[0];
  var install = svc && button(svc, 'Install');
  confirmAnswer = false;
  confirms = [];
  if (install) { fire(install); await tick(6); }
  out.helpServiceCancel = { posts: posts('/api/service').length, confirms: confirms.slice() };
  var beforeState = stateFetches();
  confirmAnswer = true;
  if (install) { fire(install); await tick(12); }
  out.helpServiceAccept = {
    posts: posts('/api/service').length,
    stateDelta: stateFetches() - beforeState,
  };

  // The same shared confirm lives in Config's own block.
  window.CR.dialogs.open('config', { section: 'Server' });
  await tick(10);
  var cfgSvc = queryAllReal(dlg, '.cr-svc-block')[0];
  var cfgInstall = cfgSvc && button(cfgSvc, 'Install');
  confirmAnswer = false;
  confirms = [];
  var svcPosts = posts('/api/service').length;
  if (cfgInstall) { fire(cfgInstall); await tick(6); }
  out.configServiceCancel = { posts: posts('/api/service').length - svcPosts, confirms: confirms.slice() };
  confirmAnswer = true;
  if (cfgInstall) { fire(cfgInstall); await tick(10); }
  out.configServiceAccept = { posts: posts('/api/service').length - svcPosts };
  window.CR.dialogs.close();
  await tick(4);

  // Tunnel: disclosure + switch mount in Help; the shared confirm names the effect.
  SCEN.tunnel = { on: false, cloudflared: true };
  SCEN.tunnelOn = { on: true, url: 'https://t.example', cloudflared: true };
  window.location.hash = '#help/guide/remote/start';
  window.CR.help.route();
  await tick(8);
  var tun = queryAllReal(root, '.cr-help-block').filter(function (n) {
    return n.getAttribute('data-block') === 'tunnel';
  })[0];
  var ttoggle = tun && queryAllReal(tun, '.cr-toggle')[0];
  confirmAnswer = false;
  confirms = [];
  var tunPosts = posts('/api/tunnel/ctl').length;
  if (ttoggle) { fire(ttoggle); await tick(6); }
  out.helpTunnelCancel = { posts: posts('/api/tunnel/ctl').length - tunPosts, confirms: confirms.slice() };
  confirmAnswer = true;
  if (ttoggle) { fire(ttoggle); await tick(10); }
  out.helpTunnelAccept = { posts: posts('/api/tunnel/ctl').length - tunPosts };

  // Config's Tunnel section mounts the same block and confirm.
  window.CR.dialogs.open('config', { section: 'Tunnel' });
  await tick(10);
  var cfgTun = queryAllReal(dlg, '.cr-tunnel-switch-block')[0];
  var cfgTog = cfgTun && queryAllReal(cfgTun, '.cr-toggle')[0];
  confirmAnswer = false;
  confirms = [];
  var cfgTunPosts = posts('/api/tunnel/ctl').length;
  if (cfgTog) { fire(cfgTog); await tick(6); }
  out.configTunnelCancel = { posts: posts('/api/tunnel/ctl').length - cfgTunPosts, confirms: confirms.slice() };
  confirmAnswer = true;
  if (cfgTog) { fire(cfgTog); await tick(10); }
  out.configTunnelAccept = { posts: posts('/api/tunnel/ctl').length - cfgTunPosts };
  window.CR.dialogs.close();
  await tick(4);

  // Claude login: the terminal opens over the Help screen after the confirm.
  var opens = [], mounts = [];
  window.ExtLaunch = { openAt: function () { opens.push(Array.prototype.slice.call(arguments)); return Promise.resolve({ ok: true, tty: 'L1', renderer: 'grid' }); } };
  window.ExtVT.mountInto = function (el, t, o) {
    mounts.push({ t: t, o: o });
    return { onStatus: function () {}, onNotice: function () {}, onForked: function () {},
             focus: function () {}, destroy: function () {} };
  };
  window.ExtVT.ttyBody = function (tty, x, s) { return { tty: tty, session: s }; };
  window.ExtVT.ttyQuery = function (t) { return 'tty=' + t + '&session='; };
  window.location.hash = '#help/guide/launch/login';
  window.CR.help.route();
  await tick(8);
  var login = queryAllReal(root, '.cr-claude-login-block')[0];
  var loginBtn = login && button(login, 'Log in');
  confirmAnswer = false;
  confirms = [];
  if (loginBtn) { fire(loginBtn); await tick(6); }
  out.helpLoginCancel = { opens: opens.length, confirms: confirms.slice() };
  confirmAnswer = true;
  if (loginBtn) { fire(loginBtn); await tick(12); }
  out.helpLoginAccept = {
    opens: opens.length,
    mounts: mounts.length,
    dialog: queryAllReal(dlg, '.cr-dialog-login').length,
    helpStill: queryAllReal(root, '.cr-claude-login-block').length,
  };
  while (queryAllReal(dlg, '.cr-dialog-wrap').length) {
    var n = queryAllReal(dlg, '.cr-dialog-wrap').length;
    window.CR.dialogs.close();
    await tick(4);
    if (queryAllReal(dlg, '.cr-dialog-wrap').length >= n) break;
  }

  console.log('===HELP_BLOCKS===' + JSON.stringify(out));
})().catch(function (e) { console.error(e && e.stack || e); process.exit(1); });
"""


def _run():
    manifest = help_content.manifest()
    state = _state_for(manifest)
    state["steps"]["launch.login"] = {"status": "todo", "detail": "", "needs": []}
    scen = {
        "state": state,
        "svc": {"supported": True, "installed": False, "can_install": True,
                "install_port": 8790, "this_port": 8790, "started_at": "a"},
        "svcPost": {"status": 200, "body": {"supported": True, "installed": True,
                    "can_install": True, "install_port": 8790, "port": 8790,
                    "loaded": True, "pid": 7, "started_at": "b"}},
        "update": {"kind": "git", "version": "1", "branch": "main", "head": "abc1234",
                   "head_subject": "x", "behind": 1, "upstream": "personal/main",
                   "dirty": [], "fetched_at": 1, "started_at": 1, "can_update": True,
                   "terminals": 0},
        "auth": {"available": True, "logged_in": False, "label": "not logged in"},
        "tunnel": {"on": False, "cloudflared": True},
        "tunnelOn": {"on": True, "url": "https://t.example", "cloudflared": True},
        "models": {"wrappers": [{"name": "claude-mix", "path": "/bin/claude-mix", "kind": "mix",
                                       "bg_parity": "tracker",
                                       "bg_parity_snippet": "SHELL LINE\n\n" + models.GATEWAY_SNIPPET_FOR_USER.split("\n\n", 1)[1]}],
                   "create_ready": True, "scanning": False,
                   "roles": [], "catalog": [], "defaults": {}, "litellm": {}},
        "wrapperReply": {"status": 409, "body": {
            "needs": "confirm", "notice": "Create the wrapper? NOTICE-VERBATIM"}},
    }
    script = "".join([
        _dom_preamble(),
        _PRE,
        "window.__SCEN__ = ", json.dumps(scen), ";\n",
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        "window.__HELP_STATE__ = ", json.dumps(state), ";\n",
        _STUB,
        _bundle_js(),
        _DOM_MID,
        _TAIL,
    ])
    rc, stdout, stderr = _run_node(script, timeout=120)
    if rc != 0:
        raise AssertionError("help-blocks harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_BLOCKS===")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestHelpActionBlocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run()

    def test_every_block_step_mounts_its_config_factory_element(self):
        for block, info in self.out["mounts"].items():
            self.assertTrue(info["card"], block + ": no mounted .cr-help-block")
            self.assertGreaterEqual(info["el"], 1, block + ": Config factory element absent")
        self.assertGreaterEqual(self.out["mounts"]["tunnel"]["toggle"], 1)

    def test_non_local_viewer_gets_no_block_and_the_note(self):
        for block, info in self.out["nonLocal"].items():
            self.assertEqual(info["blocks"], 0, block + " mounted for a non-local viewer")
            self.assertIn("Only from the machine running the tracker", info["note"])

    def test_wrapper_snippet_is_a_collapsed_labelled_disclosure(self):
        block = self.out["bgBlock"]
        self.assertEqual(block["label"], "Make claude-mix work in the background")
        self.assertEqual(block["summary"], "Show the lines to add")
        self.assertTrue(block["collapsed"])
        self.assertEqual(block["code"], "SHELL LINE")
        self.assertEqual(block["step"], 1)
        self.assertEqual(block["inline"], [
            "claude \"$@\"",
            models.GATEWAY_SNIPPET_FOR_USER.split(" to `", 1)[1].rsplit("`.", 1)[0],
        ])
        self.assertEqual(block["copyInHead"], 1)       # Copy is in the header row...
        self.assertEqual(block["copyInCode"], 0)       # ...never over the code

    def test_update_needs_confirm_renders_inside_the_step(self):
        self.assertTrue(self.out["updateConfirm"]["inside"])
        self.assertIn("2 open terminals will close", self.out["updateConfirm"]["text"])
        self.assertIn("Update anyway", self.out["updateConfirm"]["text"])

    def test_wrapper_create_409_notice_reaches_confirm_verbatim(self):
        self.assertEqual(self.out["wrapperNotice"], ["Create the wrapper? NOTICE-VERBATIM"])

    def test_service_confirm_cancel_and_accept_in_help(self):
        self.assertEqual(self.out["helpServiceCancel"]["posts"], 0)
        self.assertIn("launchd at login on port 8790", self.out["helpServiceCancel"]["confirms"][0])
        self.assertEqual(self.out["helpServiceAccept"]["posts"], 1)
        self.assertEqual(self.out["helpServiceAccept"]["stateDelta"], 1)

    def test_service_confirm_is_the_same_shared_block_in_config(self):
        self.assertEqual(self.out["configServiceCancel"]["posts"], 0)
        self.assertIn("launchd at login on port 8790", self.out["configServiceCancel"]["confirms"][0])
        self.assertEqual(self.out["configServiceAccept"]["posts"], 1)

    def test_tunnel_confirm_cancel_and_accept(self):
        self.assertEqual(self.out["helpTunnelCancel"]["posts"], 0)
        self.assertIn("every start mints a new address", self.out["helpTunnelCancel"]["confirms"][0])
        self.assertEqual(self.out["helpTunnelAccept"]["posts"], 1)
        self.assertEqual(self.out["configTunnelCancel"]["posts"], 0)
        self.assertIn("every start mints a new address", self.out["configTunnelCancel"]["confirms"][0])
        self.assertEqual(self.out["configTunnelAccept"]["posts"], 1)

    def test_claude_login_confirm_then_terminal_over_help(self):
        self.assertEqual(self.out["helpLoginCancel"]["opens"], 0)
        self.assertIn("every Claude Code session on this machine", self.out["helpLoginCancel"]["confirms"][0])
        self.assertEqual(self.out["helpLoginAccept"]["opens"], 1)
        self.assertEqual(self.out["helpLoginAccept"]["mounts"], 1)
        self.assertEqual(self.out["helpLoginAccept"]["dialog"], 1)
        self.assertEqual(self.out["helpLoginAccept"]["helpStill"], 1)


if __name__ == "__main__":
    unittest.main()
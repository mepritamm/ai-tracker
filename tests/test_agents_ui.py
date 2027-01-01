"""Static source assertions for the Config dialog's Agents section (S7). Every sentence is
server-written; the poller is module-level, not owned by the dialog DOM."""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "bob", "web", "ext_cr_dialogs.js")


def _src():
    with open(_JS, encoding="utf-8") as f:
        return f.read()


def _agents_code(s):
    a = s.index("var _agentJobTimer")
    return s[a:s.index("function renderConfig(")]


class AgentsUiTest(unittest.TestCase):
    def test_section_listed_and_dispatched(self):
        s = _src()
        self.assertRegex(s, r"var sections = \[[^\]]*'Terminal', 'Agents'")
        self.assertIn("active === 'Agents'", s)
        self.assertRegex(s, r"active === 'Agents'\) \{\s*var agEl = agentsBlock\(\); if \(agEl\) body\.appendChild\(agEl\)")

    def test_b_n2_both_outside_renderings_show_out_of_date_text(self):
        code = _agents_code(_src())
        lines = [l for l in code.splitlines() if "o.title" in l]
        self.assertEqual(len(lines), 2, lines)          # the warning and the job view
        for l in lines:
            self.assertIn("o.out_of_date_text", l)

    def test_routes_referenced(self):
        code = _agents_code(_src())
        self.assertIn("'/api/agents'", code)
        self.assertIn("'/api/agents/run'", code)

    def test_no_server_text_hardcoded(self):
        code = _agents_code(_src())
        for phrase in ("will be stopped", "continue, re-read", "updates itself", "out of date"):
            self.assertNotIn(phrase, code)

    def test_poller_is_module_scope(self):
        s = _src()
        a = s.index("var _agentJobTimer")
        self.assertLess(a, s.index("function agentsBlock"))
        self.assertLess(a, s.index("function agentWatchJob"))
        # declared at IIFE scope: two-space indent, not inside agentsBlock
        self.assertRegex(s, r"\n  var _agentJobTimer = null, _agentToasted = null, _agentWatchId = null;")

    def test_poller_survives_a_failed_poll_and_restarts_for_a_new_job(self):
        code = _agents_code(_src())
        self.assertRegex(code, r"if \(!r\.ok\) return;")
        self.assertRegex(code, r"_agentWatchId === id\) return;")

    def test_toasts_server_summary(self):
        self.assertIn("toast({ title: j.summary", _agents_code(_src()))

    def test_no_session_storage(self):
        self.assertNotIn("sessionStorage", _agents_code(_src()))

    def test_confirm_flow(self):
        code = _agents_code(_src())
        self.assertIn("cr-update-confirm cr-agents-confirm", code)
        self.assertIn("needs_confirm", code)
        self.assertRegex(code, r"\{ tty: c\.tty, session: c\.session \}")
        self.assertIn("agentWatchJob(", code)

    def test_confirm_sends_every_shown_copy(self):
        code = _agents_code(_src())
        self.assertRegex(code, r"\(plan\.stop \|\| \[\]\)\.map\(function \(c\) \{ return \{ tty: c\.tty, session: c\.session \}")

    def test_every_field_the_ui_reads_is_emitted_by_the_server(self):
        """Field fit: each `x.field` the Agents code reads is a key of the dict the server really emits
        (agent_cli's own functions, fake term_vt/provider rows). A renamed server key goes red here."""
        from bob import agent_cli as ac
        from bob.providers import claude as _claude
        code = _agents_code(_src())
        reads = {}
        for var, name in re.findall(r"(?<![\w.])(a|c|o|i|j|job|plan|st)\.([a-z_]+)", code):
            reads.setdefault({"j": "job"}.get(var, var), set()).add(name)

        def cand(tty, sid, **kw):
            d = {"tty": tty, "session": sid, "relabelled": "", "target": sid, "pid": 5, "version": "2.1.1",
                 "status": "busy", "cwd": "/w", "title": "T", "cols": 80, "rows": 24, "folder": True, "thin": False,
                 "daemon": False, "job_short": "", "needs_slot": False, "stoppable": True, "reason": "",
                 "command": ["claude --resume " + sid], "dup_group": [], "primary": True}
            d.update(kw)
            return d

        class TV:
            def upgrade_candidates(self):
                return [cand("a", "S1", relabelled="R" * 12),
                        cand("b", "S2", dup_group=["b", "c"], primary=True),
                        cand("c", "S2", dup_group=["b", "c"], primary=False),
                        cand("d", "S3", stoppable=False, reason="why", command=[])]

        outside = [{"id": "Z", "pid": 9, "version": "2.0.0", "kind": "interactive", "job": "", "host": "tui",
                    "state": "idle", "status_raw": "idle", "cwd": "/o", "title": "O", "model": ""}]
        with mock.patch.object(ac, "_agent_tv", lambda: TV()), \
             mock.patch.object(ac, "session_state", lambda sid, status=None: "busy"), \
             mock.patch.object(_claude.ClaudeProvider, "running", lambda s: outside), \
             mock.patch.dict(ac._AGENT_VERSIONS, {"claude": {"version": "2.1.325", "checked_at": time.time()}}):
            status = ac.agent_status()
            plan = ac.agent_plan_upgrade("claude")
        self.assertIsNotNone(plan)
        item = ac._agent_item(cand("a", "S1"), "prompted", "detail")
        job = {"id": 1, "agent": "claude", "action": "upgrade", "state": "done", "step": "s", "started": 0,
               "finished": 1, "old": "1", "new": "2", "output": "o", "items": [item],
               "outside": plan["outside"], "summary": "sum"}

        def keys(rows):
            return set().union(*[set(r) for r in rows]) if rows else set()
        emitted = {"agents": keys(status["agents"]), "st": set(status), "plan": set(plan),
                   "c": keys(plan["stop"]) | keys(plan["cannot_stop"]), "o": keys(plan["outside"]),
                   "i": keys(job["items"]), "job": set(job)}
        emitted["a"] = emitted.pop("agents")
        self.assertTrue(plan["stop"] and plan["cannot_stop"] and plan["outside"], plan)
        for var, names in reads.items():
            missing = names - emitted[var]
            self.assertFalse(missing, "the UI reads %s.%s but the server emits only %s"
                             % (var, sorted(missing), sorted(emitted[var])))
        self.assertIn("out_of_date_text", reads["o"])
        self.assertTrue(set(reads) >= {"a", "c", "o", "i", "job", "plan", "st"}, reads)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_node_check(self):
        r = subprocess.run(["node", "--check", _JS], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()


_APP = os.path.join(os.path.dirname(_JS), "app.js")


def _slice(text, start, end):
    a = text.index(start)
    return text[a:text.index(end, a)]


@unittest.skipUnless(shutil.which("node"), "node not available")
class ProxyCycleAnnounce(unittest.TestCase):
    """The 2 s /api/list poll's X-Agent-Job header makes the page watch a background proxy_cycle job it did not start."""

    def node(self, js):
        import json
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(js)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:600])
        return json.loads(r.stdout)

    def test_header_calls_agent_announce_once_per_proxy_cycle_job(self):
        app = open(_APP, encoding="utf-8").read()
        code = _slice(app, "let agentJobSeen", "// server-decided read-only view")
        out = self.node("global.window = {agentAnnounceJob: function (id) { calls.push(id); }}; var calls = [];\n" + code + """
noteAgentJob(null); noteAgentJob(""); noteAgentJob("7:upgrade");
noteAgentJob("7:proxy_cycle"); noteAgentJob("7:proxy_cycle"); noteAgentJob("8:proxy_cycle");
console.log(JSON.stringify(calls));""")
        self.assertEqual(out, [7, 8])               # once per new id; another action or no header: nothing
        self.assertIn("noteAgentJob(res.headers.get(\"X-Agent-Job\"))", app)

    def test_announce_toasts_the_server_step_then_watches(self):
        js = _src()
        code = _slice(js, "function agentAnnounceJob(", "window.agentAnnounceJob")
        base = ("var toasts = [], watched = [], JOB = null;\n"
                "function crCall() { return Promise.resolve({ok: true, body: {job: JOB}}); }\n"
                "function toast(o) { toasts.push(o.title); }\nfunction agentWatchJob(id) { watched.push(id); }\n" + code + "\n")
        out = self.node(base + """
(async function () {
  JOB = {id: 7, state: "running", step: "claude-a: aliases changed - restarting its LiteLLM proxy; Bob terminals x close and resume in 10 s"};
  agentAnnounceJob(7); await new Promise(r => setTimeout(r, 5));
  var a = [toasts.slice(), watched.slice()];
  JOB = {id: 7, state: "done", step: "x", summary: "done"}; agentAnnounceJob(7); await new Promise(r => setTimeout(r, 5));
  var b = [toasts.slice(), watched.slice()];
  JOB = {id: 9, state: "running", step: "other"}; agentAnnounceJob(7); await new Promise(r => setTimeout(r, 5));
  console.log(JSON.stringify([a, b, [toasts.length, watched.length]]));
})();""")
        self.assertEqual(out[0], [["claude-a: aliases changed - restarting its LiteLLM proxy; Bob terminals x close and resume in 10 s"], [7]])
        self.assertEqual(out[1][0], out[0][0])     # a finished job: no step toast, but still watched (its summary toast follows)
        self.assertEqual(out[1][1], [7, 7])
        self.assertEqual(out[2], [1, 2])           # a different job id: ignored

    def test_empty_step_is_retried_until_the_notice_is_known(self):          # review B-m3
        code = _slice(_src(), "function agentAnnounceJob(", "window.agentAnnounceJob")
        out = self.node("""var toasts = [], watched = [], JOB = {id: 7, state: "running", step: ""};
var _st = setTimeout; setTimeout = function (f) { return _st(f, 5); };
function crCall() { return Promise.resolve({ok: true, body: {job: JOB}}); }
function toast(o) { toasts.push(o.title); }
function agentWatchJob(id) { watched.push(id); }
""" + code + """
(async function () {
  agentAnnounceJob(7); await new Promise(r => _st(r, 15));
  var early = toasts.length;
  JOB = {id: 7, state: "running", step: "claude-a: restarting"}; await new Promise(r => _st(r, 100));
  console.log(JSON.stringify([early, toasts, watched]));
})();""")
        self.assertEqual(out, [0, ["claude-a: restarting"], [7]])


_EXPLAIN_HARNESS = r"""
class Cls { constructor(el){this.el=el;}
  _l(){return (this.el.className||'').split(/\s+/).filter(Boolean);}
  add(...c){const l=this._l();c.forEach(x=>{if(!l.includes(x))l.push(x)});this.el.className=l.join(' ');}
  remove(...c){this.el.className=this._l().filter(x=>!c.includes(x)).join(' ');}
  toggle(c,f){const on=f===undefined?!this._l().includes(c):f;on?this.add(c):this.remove(c);return on;}
  contains(c){return this._l().includes(c);} }
class El { constructor(tag){this.tagName=tag;this.children=[];this.parentNode=null;this.className='';
  this.attrs={};this.handlers={};this.classList=new Cls(this);this._text='';this.value='';this.style={};}
  get firstChild(){return this.children[0]||null;}
  get offsetParent(){return {};}
  appendChild(c){if(c.parentNode)c.parentNode.removeChild(c);c.parentNode=this;this.children.push(c);return c;}
  removeChild(c){this.children=this.children.filter(x=>x!==c);c.parentNode=null;return c;}
  set innerHTML(v){this.children.forEach(c=>c.parentNode=null);this.children=[];this._text='';}
  get innerHTML(){return '';}
  set textContent(v){this.children=[];this._text=String(v);}
  get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  setAttribute(k,v){this.attrs[k]=String(v);} getAttribute(k){return this.attrs[k];}
  removeAttribute(k){delete this.attrs[k];}
  addEventListener(t,f){(this.handlers[t]=this.handlers[t]||[]).push(f);}
  removeEventListener(){} focus(){}
  fire(t){(this.handlers[t]||[]).forEach(f=>f({target:this,preventDefault(){}}));}
  _all(out){this.children.forEach(c=>{if(c.tagName){out.push(c);c._all(out);}});return out;}
  _m(sel){return sel.split(',').some(s=>{s=s.trim();
    if(s[0]==='.')return this.classList.contains(s.slice(1));
    return s===this.tagName||s==='*';});}
  querySelectorAll(sel){return this._all([]).filter(e=>e._m(sel));}
  querySelector(sel){return this.querySelectorAll(sel)[0]||null;} }
class Txt { constructor(t){this.textContent=t;this.parentNode=null;} }
global.window = global; global.CR = undefined;
global.document = { createElement:t=>new El(t), createElementNS:(n,t)=>new El(t),
  createTextNode:t=>new Txt(t), addEventListener(){}, activeElement:null };
global.sessionStorage = {getItem(){return null;},setItem(){}};
global.location = {host:'x'};
const OWNER = process.argv[3] !== '1';
const MODELS = { wrappers: [
  {path:'claude', name:'claude', label:'claude (Anthropic)', kind:'plain', pickable:['main', 'haiku', 'sonnet', 'opus', 'fable'],
   servable_by_role:{main:['claude-haiku-5-5','claude-sonnet-5-5','claude-opus-5-5']}},
  {path:'/bin/claude-mix', name:'claude-mix', label:'claude-mix', kind:'mix', pickable:['main'],
   servable_by_role:{main:['claude-haiku-5-5','claude-opus-5-5']}},
  {path:'/bin/claude-or', name:'claude-or', label:'OpenRouter launcher', kind:'or-lib', pickable:['main'],
   servable_by_role:{main:['z-ai/glm-5','anthropic/claude-sonnet-5']}},
  {path:'/bin/claude-fixed', name:'claude-fixed', kind:'fixed', pickable:[]},
  {path:'/bin/claude-hard', name:'claude-hard', kind:'mix', pickable:[]},
  {path:'/bin/claude-gone', name:'claude-gone', kind:'mix', missing:true, pickable:['main'],
   servable_by_role:{main:['claude-opus-5-5']}} ],
  health: {'claude-haiku-5-5': {state:'unroutable'}} };
let target = {ok:true, label:'claude haiku 5.5 - claude subscription',
  recipient:'Anthropic, with your Claude login', fp:'f', error:''};
const posts = [];
let refreshCalls = 0;
let holdModel = false, releaseModel = null;
global.explainTargetRefresh = () => { refreshCalls++; };
global.ExtModels = {
  load: cb => cb(MODELS),
  roleDefaultOptions: (d, role, w) => {
    const rows = [];
    (d.wrappers || []).forEach(x => {
      if (x.path !== w) return;
      ((x.servable_by_role || {})[role.id] || []).forEach(m => {
        const h = (d.health || {})[m] || {};
        if (h.state === 'unroutable') rows.push([m, m + ' \u2014 unroutable', true]);
        else rows.push([m, m]);
      });
    });
    return rows;
  },
};
global.fetch = (url, opt) => {
  const json = (body, ok=true, status=200) => Promise.resolve({ok, status, json: () => Promise.resolve(body)});
  if (url === '/api/session/explain/target') {
    if (!OWNER) return json({error:'refused: Host is not loopback'}, false, 403);
    return json(target);
  }
  if (url === '/api/config' && opt && opt.method === 'POST') {
    const b = JSON.parse(opt.body); posts.push(b);
    if (b.key === 'EXPLAIN_MODEL' && holdModel) {
      return new Promise(res => { releaseModel = () => res(json({value: b.value})); });
    }
    if (b.key === 'EXPLAIN_MODEL' && b.value) {
      target = Object.assign({}, target, {label: b.value + ' - claude subscription'});
    }
    return json({value: b.value});
  }
  if (url === '/api/config') return json({EXPLAIN_WRAPPER:{value:''}, EXPLAIN_MODEL:{value:''}, AUTH_SET:false});
  if (url === '/api/tunnel') return json({on:false});
  if (url === '/api/agents') return json({agents:[]});
  return json({});
};
const tick = () => new Promise(r => setTimeout(r, 20));
const SRC = require('fs').readFileSync(process.argv[2], 'utf8');
const opts = sel => sel.children.filter(c => c.tagName === 'option');
(async () => {
  (0, eval)(SRC);
  const root = new El('div');
  window.CR.dialogs.mount(root, {icon: () => ''});
  await tick();
  window.CR.dialogs.open('config', {section: 'Agents'});
  await tick(); await tick(); await tick();
  const note = () => {
    const ps = root.querySelectorAll('p').filter(n => n.textContent.indexOf('Explain') >= 0);
    return ps.length ? ps[ps.length - 1].textContent : '';
  };
  const sels = root.querySelectorAll('select');
  const out = {mode: OWNER ? 'owner' : 'nonowner', selects: sels.length, note: note()};
  if (OWNER) {
    const wsel = sels[0], msel = sels[1];
    out.labels = sels.map(s => s.getAttribute('aria-label'));
    out.wrapperFirst = opts(wsel)[0].getAttribute('value');
    out.wrapperFirstText = opts(wsel)[0].textContent;
    out.wrapperValues = opts(wsel).map(o => o.getAttribute('value'));
    out.modelPlain = opts(msel).map(o => [o.getAttribute('value'), !!o.disabled]);
    wsel.value = '/bin/claude-mix'; wsel.fire('change');
    out.afterWrapper = {note: note(), posts: posts.slice()};
    out.modelMix = opts(msel).map(o => [o.getAttribute('value'), !!o.disabled]);
    msel.value = 'claude-opus-5-5'; msel.fire('change');
    await tick(); await tick(); await tick();
    out.posts = posts.slice();
    out.afterModel = note();
    out.refresh = refreshCalls;
    // C4: a save that has not been acknowledged yet must not trigger the refresh.
    holdModel = true; refreshCalls = 0;
    msel.value = 'claude-haiku-5-5'; msel.fire('change');
    await tick(); await tick();
    out.beforeAck = { posted: posts[posts.length - 1], refresh: refreshCalls };
    if (releaseModel) releaseModel();
    await tick(); await tick(); await tick();
    out.afterAck = { refresh: refreshCalls };
    holdModel = false;
    // C4: choosing the blank plain default persists it explicitly.
    wsel.value = 'claude'; wsel.fire('change');
    await tick(); await tick();
    msel.value = ''; msel.fire('change');
    await tick(); await tick(); await tick();
    out.blank = posts[posts.length - 1];
  }
  console.log('OUT:' + JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
"""


class ExplainModelRowTest(unittest.TestCase):
    """T26: Config -> Agents -> Explain model. Executed against the real dialog code in a fake DOM;
    /api/models and the wrapper scan are stubs shaped like the server's own answer."""

    def _run(self, nonowner=False):
        import json
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_EXPLAIN_HARNESS)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, _JS, "1" if nonowner else "0"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:1200])
        return json.loads(r.stdout.split("OUT:", 1)[1])

    def test_owner_lists_filters_fills_and_saves_the_explain_model(self):
        out = self._run()
        self.assertEqual(out["wrapperFirst"], "claude")
        self.assertIn("plain claude", out["wrapperFirstText"])
        self.assertIn("/bin/claude-mix", out["wrapperValues"])
        self.assertIn("/bin/claude-or", out["wrapperValues"])
        for filtered in ("/bin/claude-fixed", "/bin/claude-hard", "/bin/claude-gone"):
            self.assertNotIn(filtered, out["wrapperValues"])
        # plain first: the whole set comes from the plain entry's servable_by_role.main
        self.assertEqual(out["modelPlain"][0][0], "")
        self.assertIn(["claude-opus-5-5", False], out["modelPlain"])
        self.assertNotIn("anthropic/claude-sonnet-5", [x[0] for x in out["modelPlain"]])
        # a wrapper pick with no servable model asks for a model first, and saves nothing yet
        self.assertEqual(out["afterWrapper"]["posts"], [])
        self.assertIn("Choose a model", out["afterWrapper"]["note"])
        self.assertIn(["claude-haiku-5-5", True], out["modelMix"])     # unroutable id disabled
        self.assertIn(["claude-opus-5-5", False], out["modelMix"])
        # choosing the model saves the wrapper first, then the model
        self.assertEqual(out["posts"], [
            {"key": "EXPLAIN_WRAPPER", "value": "/bin/claude-mix"},
            {"key": "EXPLAIN_MODEL", "value": "claude-opus-5-5"},
        ])
        self.assertIn("Explain uses claude-opus-5-5", out["afterModel"])
        self.assertIn("Scripts go to Anthropic, with your Claude login.", out["afterModel"])
        self.assertGreaterEqual(out["refresh"], 1)       # the Explain buttons repaint after a save
        # C4: both selects carry an accessible name.
        self.assertEqual(out["labels"], ["Explain model", "Explain model id"])
        # C4: the model save was still in flight, so nothing refreshed yet.
        self.assertEqual(out["beforeAck"]["posted"], {"key": "EXPLAIN_MODEL", "value": "claude-haiku-5-5"})
        self.assertEqual(out["beforeAck"]["refresh"], 0)
        self.assertGreaterEqual(out["afterAck"]["refresh"], 1)
        # C4: the blank plain default is written explicitly, not just shown.
        self.assertEqual(out["blank"], {"key": "EXPLAIN_MODEL", "value": ""})

    def test_non_owner_page_shows_only_the_notice(self):
        out = self._run(nonowner=True)
        self.assertEqual(out["selects"], 0)
        self.assertEqual(out["note"], "Choose the Explain model on the machine running Bob.")


_BOOT_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "bob", "web", "ext_cr_boot.js")


def _boot_src():
    with open(_BOOT_JS, encoding="utf-8") as f:
        return f.read()


def _boot_function(source, name):
    m = re.search(r'function\s+' + re.escape(name) + r'\s*\([^)]*\)\s*\{', source)
    if not m:
        raise AssertionError("function %s() not found in ext_cr_boot.js" % name)
    depth = 0
    for i in range(source.index('{', m.start()), len(source)):
        c = source[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return source[m.start():i + 1]
    raise AssertionError("unterminated function %s()" % name)


_NAV_HARNESS = r"""
global.window = global;
global.CR = { dialogs: {}, detail: {} };
var handlers = {};
global.UI = { nav: { on: function (t, f) { handlers[t] = f; } } };
var cfgCalls = [], opened = [];
function openSessionDialog(route, opts) { opened.push({ route: route, opts: opts }); }
function firstRun() {}
function getUiMode() { return 'next'; }
window.CR.openConfigSection = function (section, opts) { cfgCalls.push([section, opts]); };
%s
%s
registerNav();
handlers['config']({ section: 'Agents', show: 'cfg:EXPLAIN_MODEL' });
handlers['session:item']({ route: { name: 'session.agents', sid: 'S' }, focus: 'A', key: 'k',
  agentRow: { aid: 'A', desc: 'fetched row' } });
var base = { agents_bg: [{ aid: 'x' }], meta: { t: 1 } };
var merged = withAgentRow(base, { aid: 'y', desc: 'new' });
var same = withAgentRow(base, { aid: 'x' });
var empty = withAgentRow({}, { aid: 'z' });
console.log('NAVOUT:' + JSON.stringify({
  cfg: cfgCalls,
  item: opened[0] && opened[0].opts,
  mergedAids: merged.agents_bg.map(function (r) { return r.aid; }),
  baseAids: base.agents_bg.map(function (r) { return r.aid; }),
  baseUnchanged: base.agents_bg.length === 1 && merged.meta === base.meta && merged !== base,
  sameIsBase: same === base,
  emptyAids: empty.agents_bg.map(function (r) { return r.aid; })
}));
"""


@unittest.skipUnless(shutil.which("node") is not None, "node not available")
class SessionItemAgentRowTest(unittest.TestCase):
    """C4/B8: the session:item handler forwards `show` and an optional `agentRow`, and the
    merge never mutates lastData."""

    @classmethod
    def setUpClass(cls):
        src = _boot_src()
        js = _NAV_HARNESS % (_boot_function(src, "registerNav"), _boot_function(src, "withAgentRow"))
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(js)
            path = fh.name
        try:
            r = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(path)
        if r.returncode != 0:
            raise AssertionError(r.stderr[:1200])
        cls.out = __import__("json").loads(r.stdout.split("NAVOUT:", 1)[1])

    def test_config_nav_forwards_show_to_open_config_section(self):
        self.assertEqual(self.out["cfg"], [["Agents", {"show": "cfg:EXPLAIN_MODEL"}]])

    def test_session_item_forwards_agent_row(self):
        item = self.out["item"]
        self.assertEqual(item["focus"], "A")
        self.assertEqual(item["key"], "k")
        self.assertEqual(item["agentRow"], {"aid": "A", "desc": "fetched row"})
        self.assertTrue(item["push"])

    def test_with_agent_row_clones_and_never_mutates_last_data(self):
        self.assertEqual(self.out["mergedAids"], ["x", "y"])
        self.assertEqual(self.out["baseAids"], ["x"])
        self.assertTrue(self.out["baseUnchanged"])
        self.assertTrue(self.out["sameIsBase"])
        self.assertEqual(self.out["emptyAids"], ["z"])

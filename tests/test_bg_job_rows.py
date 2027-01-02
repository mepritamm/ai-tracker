"""Background gateway commands on the shared detail and agent-row seams."""
import json
import os
import unittest
from unittest import mock

from tests import test_term_vt_exec as js_harness

from bob import agent_cli, config, models, registry
from bob.providers import claude
from tests.test_models import _Resume, SID


class TestBackgroundJobRows(_Resume):
    def setUp(self):
        super().setUp()
        self.patch = mock.patch.object(config, "JOBS_DIR", os.path.join(self.tmp, "jobs"))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.session(SID, "claude-opus-5-5")
        self.route(SID)
        self.short = "a9876543"
        self.jobdir = os.path.join(config.JOBS_DIR, self.short)
        os.makedirs(self.jobdir)
        self.entry = next(x for x in models.discover(wait=True) if x["path"] == self.mix_path)
        self.settings = os.path.join(self.entry["config_dir"], "gateway-settings.json")
        settings_patch = mock.patch.object(config, "GATEWAY_SETTINGS_DIR", os.path.join(self.tmp, "settings"))
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        with open(os.path.join(self.entry["config_dir"], "master.key"), "w") as fh:
            fh.write("sk-fixture")

    def job(self, state, detail="", settings=None):
        data = {"sessionId": SID, "state": state, "detail": detail}
        if settings is not None:
            data["respawnFlags"] = ["--settings", settings]
        with open(os.path.join(self.jobdir, "state.json"), "w") as fh:
            json.dump(data, fh)

    def test_detail_job_gateway_respawn_for_stopped_wrapper_job(self):
        self.job("stopped", settings=self.settings)
        detail = registry.parse_any(SID)
        job = detail["meta"]["job_gateway"]
        self.assertEqual(job["wrapper"], "claude-mix")
        self.assertEqual(job["commands"], [models.respawn_cmd(self.entry, self.short, "/tmp"), "claude rm " + self.short])
        self.assertTrue(job["commands"][0].startswith("cd /tmp && "))
        self.assertIn(self.mix_path + " respawn " + self.short, job["commands"][0])
        # The raw path came from a job record: unlike the separately computed resume command,
        # it must never be exposed through the response.
        self.assertNotIn(self.settings, json.dumps(detail))
        self.assertIn("--resume " + SID, detail["meta"]["resume_cmd"])
        self.assertIn(models.gateway_settings_file(self.entry), detail["meta"]["resume_cmd"])
        self.assertNotIn("sk-fixture", json.dumps(detail))

    def test_stopped_job_without_cwd_retains_remove_command(self):
        self.job("stopped", settings=self.settings)
        provider = claude.ClaudeProvider()
        with mock.patch.object(registry, "provider_for", return_value=provider), \
             mock.patch.object(provider, "parse", return_value={"meta": {"cwd": ""}, "job": {"state": "stopped"}}):
            job = registry.parse_any(SID)["meta"]["job_gateway"]
        self.assertEqual(job["commands"], ["claude rm " + self.short])

    def test_prefix_no_gateway_job_offers_resume_on_wrapper(self):
        self.job("failed", detail="No LLM gateway: session stopped")
        job = registry.parse_any(SID)["meta"]["job_gateway"]
        self.assertEqual(job["resume_on"], "claude-mix")
        self.assertEqual(job["commands"], ["claude rm " + self.short])
        self.assertIn("Resume continues", job["note"])

    def test_unknown_settings_path_is_never_forwarded_or_called_prefix_failure(self):
        raw = "/job-owned/private-gateway-settings.json"
        self.job("failed", "No LLM gateway: session stopped", raw)
        detail = registry.parse_any(SID)
        self.assertNotIn(raw, json.dumps(detail))
        self.assertIsNone(detail["meta"]["job_gateway"])

    def test_running_job_does_not_offer_respawn(self):
        self.job("running", settings=self.settings)
        self.assertIsNone(registry.parse_any(SID)["meta"]["job_gateway"])

    def test_agents_daemon_row_wrapper_label(self):
        self.job("running", settings=self.settings)
        row = {"id": SID, "pid": 5, "version": "2.1.300", "kind": "bg", "job": self.short,
               "host": "daemon", "cwd": "/tmp", "title": "x", "model": "claude-opus-5-5"}
        spec = {"id": "claude", "provider": mock.Mock()}
        spec["provider"].running.return_value = [row]
        result = agent_cli._agent_outside(spec, "2.1.325", set(), set())[0]
        self.assertEqual(result["wrapper"], "claude-mix")
        self.assertIn("claude-mix", result["how"])
        self.assertEqual(result["command"][0], "claude stop " + self.short)
        self.assertNotIn(self.settings, json.dumps(result))

    @unittest.skipUnless(js_harness._HAS_NODE, "node not available")
    def test_models_ui_renders_server_snippet_behavior(self):
        web = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bob", "web")
        with open(os.path.join(web, "ext_models.js"), encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("function splitBgSnippet(text)")
        body = src[start:src.index("  function catalog(", start)]
        snippet = 'SHELL LINE\n\n' + models.GATEWAY_SNIPPET_FOR_USER.split('\n\n', 1)[1]
        script = """
function el(tag, cls, text) {
  var e = {tag:tag, cls:cls, text:text, children:[], open:false,
    appendChild:function(x){this.children.push(x);return x;},
    setAttribute:function(){}, addEventListener:function(n,f){ if (n === 'click') this.onclick=f; }};
  e.classList = {add:function(c){e.cls = (e.cls ? e.cls + ' ' : '') + c;},
                 remove:function(){}};
  e.querySelector = function(sel){ var c = sel.charAt(0) === '.' ? sel.slice(1) : sel;
    return (function walk(n){ if (n.cls === c) return n; for (var i=0;i<n.children.length;i++){ var f=walk(n.children[i]); if (f) return f; } return null; })(e); };
  return e;
}
function runner(){return {line:function(){},run:function(){}};}
function button(label){return el('button', null, label);}
function testBlock(){} function pollBusy(){} function copyText(text){copied=text;}
var copied=null;
global.window = {UI:{button:function(label, opts){ return el('button', opts.class, label); }}};
""" + body + """
function flatten(x){return [x].concat(...x.children.map(flatten));}
var snippet=__SNIPPET__;
var data={wrappers:[{name:'mix', path:'/bin/mix', kind:'mix', bg_parity:'tracker', bg_parity_snippet:snippet},
                    {name:'made', path:'/bin/made', kind:'mix', bg_parity:'wrapper', bg_parity_snippet:'NOT SHOWN'}]};
var nodes=flatten(wrappers(data,function(){},function(){}));
var details=nodes.filter(x=>x.cls==='mixbg-details')[0];
var codes=nodes.filter(x=>x.tag==='code');
var copy=nodes.filter(x=>x.cls==='mixbg-copy')[0];
copy.onclick();
console.log(JSON.stringify({texts:nodes.map(x=>x.text), copies:nodes.filter(x=>x.cls==='mixbg-copy').length,
  copied:copied, collapsed:details.open !== true,
  title:nodes.filter(x=>x.cls==='mixbg-title')[0].text,
  summary:nodes.filter(x=>x.cls==='mixbg-summary')[0].text,
  code:codes[0].text, codeCount:codes.length,
  inline:nodes.filter(x=>x.cls==='mixbg-inline').map(x=>x.text),
  step:nodes.filter(x=>x.cls==='mixbg-step').length}));
""".replace("__SNIPPET__", json.dumps(snippet))
        with mock.patch.dict(os.environ, {"PATH": self._path0}):
            result = js_harness._run_node(script)
        self.assertNotIn("NOT SHOWN", result["texts"])
        self.assertEqual(result["copies"], 1)
        self.assertTrue(result["collapsed"])
        self.assertEqual(result["title"], "Make mix work in the background")
        self.assertEqual(result["summary"], "Show the lines to add")
        self.assertEqual(result["code"], "SHELL LINE")
        self.assertEqual(result["codeCount"], 3)          # shell + the two inline commands
        self.assertEqual(result["inline"],
                         ['claude "$@"', models.GATEWAY_SNIPPET_FOR_USER.split(' to `', 1)[1].rsplit('`.', 1)[0]])
        self.assertEqual(result["step"], 1)
        self.assertEqual(result["copied"], snippet)

    @unittest.skipUnless(js_harness._HAS_NODE, "node not available")
    def test_job_recovery_widget_renders_and_clears(self):
        web = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bob", "web")
        with open(os.path.join(web, "app.js"), encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("function paintJobGateway(")
        body = src[start:src.index("function render(d)", start)]
        script = """
var copied=null;
var document={createElement:function(tag){return {tag:tag,textContent:'',children:[],
  appendChild:function(x){this.children.push(x);return x;},replaceChildren:function(){this.children=[];}};}};
function copyCode(button){copied=button;}
""" + body + """
var slot=document.createElement('div');
paintJobGateway(slot,{note:'<safe>', commands:['cmd one','cmd two']});
var note=slot.children[0].textContent, blocks=slot.children.slice(1);
var cmds=blocks.map(b=>b.children[1].children[0].textContent);
blocks[0].children[0].onclick();
var didCopy=copied===blocks[0].children[0];
paintJobGateway(slot,null);
console.log(JSON.stringify({note:note,commands:cmds,copied:didCopy,hidden:slot.hidden,remaining:slot.children.length}));
"""
        with mock.patch.dict(os.environ, {"PATH": self._path0}):
            result = js_harness._run_node(script)
        self.assertEqual(result, {"note": "<safe>", "commands": ["cmd one", "cmd two"],
                                  "copied": True, "hidden": True, "remaining": 0})

    def test_models_ui_renders_server_snippet(self):
        web = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bob", "web")
        with open(os.path.join(web, "ext_models.js"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn("w.bg_parity_snippet", source)
        self.assertNotIn("gateway-settings-if-absent", source)
        # The snippet is folded behind a labelled collapsed disclosure, its code
        # lives in a bounded box, and Copy is a UI primitive in a header row.
        self.assertIn('"Make " + w.name + " work in the background"', source)
        self.assertIn('"Show the lines to add"', source)
        self.assertIn('"mixbg-code"', source)
        self.assertIn('"mixbg-step"', source)
        self.assertIn('"mixbg-inline"', source)
        self.assertIn("window.UI.button", source)
        self.assertNotIn('"codecopy"', source)
        self.assertNotIn('el("div", "cblock")', source)
        with open(os.path.join(web, "app.js"), encoding="utf-8") as fh:
            self.assertIn("paintJobGateway(jobSlot,m.job_gateway)", fh.read())
        with open(os.path.join(web, "ext_cr_detail.js"), encoding="utf-8") as fh:
            self.assertIn("paintJobGateway(qs(node, \".crd-job-gateway\"), meta.job_gateway)", fh.read())

"""External terminal preference: server policy and live split-button behavior."""
import http.client
import json
import unittest
from unittest import mock

from aitracker import config, term_launch
from tests.test_term_launch import _FakeHandler
from tests.test_cr_routes import _ServerCase
from tests.test_cr_dialogs_config_exec import _BYPASS_HARNESS, _run, _HAS_NODE
from tests import _tsplit_dom as D


class TestExternalTerminalSetting(unittest.TestCase):
    def setUp(self):
        for key, value in (("TERMINAL", True), ("AUTH", "u:p"), ("EXTERNAL_TERMINAL", False)):
            self.addCleanup(setattr, config, key, getattr(config, key))
            setattr(config, key, value)

    def test_default_is_off_and_editable(self):
        self.assertIs(config.resolve_external_terminal({}), False)
        self.assertIs(config.resolve_external_terminal({"EXTERNAL_TERMINAL": "yes"}), False)
        self.assertIn("EXTERNAL_TERMINAL", config.EDITABLE)
        self.assertIn("EXTERNAL_TERMINAL", config._PLAIN_ATTR_KEYS)
        self.assertNotIn("EXTERNAL_TERMINAL", config.RESTART_REQUIRED)
        self.assertFalse(config.VALIDATORS["EXTERNAL_TERMINAL"]("yes")[0])

    def test_open_refuses_when_off(self):
        with mock.patch.object(term_launch.subprocess, "run") as run:
            for mode in ("resume", "cwd"):
                h = _FakeHandler()
                term_launch.open_terminal(h, None, {"session": "abc-123", "mode": mode})
                obj, status = h.calls[-1]
                self.assertEqual(status, 403)
                self.assertIs(obj.get("disabled"), True)
                self.assertIn("Config → Terminal", obj.get("error", ""))
            remote = _FakeHandler(headers={"X-Forwarded-For": "192.0.2.1"})
            term_launch.open_terminal(remote, None, {"session": "abc-123", "mode": "cwd"})
            self.assertEqual(remote.calls[-1][1], 403)
            self.assertIs(remote.calls[-1][0].get("remote"), True)
            self.assertNotIn("disabled", remote.calls[-1][0])
            run.assert_not_called()

    def test_probe_reflects_setting(self):
        h = _FakeHandler()
        term_launch.open_terminal(h, None, {"session": ""})
        self.assertEqual(h.calls[-1][1], 403)
        config.EXTERNAL_TERMINAL = True
        h = _FakeHandler()
        term_launch.open_terminal(h, None, {"session": ""})
        self.assertEqual(h.calls[-1], ({"error": "session required"}, 400))


class TestExternalTerminalConfig(_ServerCase):
    def test_config_post_is_local_only(self):
        key = "EXTERNAL_TERMINAL"
        for value in (True, False):
            prior = config.EXTERNAL_TERMINAL
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                with mock.patch.object(config, "AUTH", "u:p"):
                    c.request("POST", "/api/config", json.dumps({"key": key, "value": value}),
                              {"Content-Type": "application/json", "Cf-Connecting-Ip": "192.0.2.1",
                               "Authorization": "Basic dTpw"})
                    r = c.getresponse()
                    self.assertEqual(r.status, 403)
                    self.assertIn("only be changed from this machine", json.loads(r.read())["error"])
            finally:
                c.close()
            self.assertIs(config.EXTERNAL_TERMINAL, prior)
            st, result = self._post("/api/config", {"key": key, "value": value})
            self.assertEqual(st, 200)
            self.assertEqual(result, {"ok": True, "key": key, "value": value, "restart": False})
            st, result = self._get_json("/api/config")
            self.assertEqual(st, 200)
            self.assertEqual(result[key], {"value": value, "overridden": True, "restart": False})
            self.assertIs(config.EXTERNAL_TERMINAL, value)


@unittest.skipUnless(_HAS_NODE and D.HAS_NODE, "node not on PATH")
class TestExternalTerminalUI(unittest.TestCase):
    def test_dialog_row_posts_and_resets_probe(self):
        harness = (_BYPASS_HARNESS
                   .replace("const posts = [],", "let resetCount = 0; window.termExtReset = () => { resetCount++; }; const posts = [],")
                   .replace("BYPASS_PERMISSIONS", "EXTERNAL_TERMINAL")
                   .replace("Offer bypass permissions", "External terminal launch")
                   .replace("status: row().querySelector", "resets: resetCount, status: row().querySelector"))
        result = _run(harness, "off")
        self.assertTrue(result["found"])
        self.assertFalse(result["on"])
        self.assertEqual(result["posts"], [{"key": "EXTERNAL_TERMINAL", "value": True}])
        self.assertEqual(result["resets"], 1)

    def test_ext_reset_reshows_split(self):
        source = D.FAKE_DOM + D.helpers_js() + r"""
(async function(){
  let status = 403;
  fetchImpl = () => Promise.resolve({status});
  const split = mount(termSplit({key:'test', resumable:true}));
  await termExtReset(); const off = split._ts.iExt.hidden;
  status = 400; await termExtReset(); const on = split._ts.iExt.hidden;
  status = 403; await termExtReset(); const offAgain = split._ts.iExt.hidden;
  console.log('OUT:' + JSON.stringify({off,on,offAgain}));
})().catch(e => {console.error(e); process.exit(1);});
"""
        self.assertEqual(D.run(source), {"off": True, "on": False, "offAgain": True})

    def test_cr_header_resume_on_is_wired(self):
        # The header split takes the control room's one Resume handler set.
        src = D.read("ext_cr_detail.js")
        source = D.extract(src, "crResumeHandlers") + "\n" + D.extract(src, "mountHeaderSplit") + r"""
let handlers, emitted = [];
function termSplit(){return {};}
function qs(){return {appendChild(){}};}
function termSplitOn(s,h){handlers=h;}
const node={}, ui={sid:'abc-123'};
mountHeaderSplit(node,{emit:(name, payload)=>emitted.push({name,payload})},ui);
if (handlers.resumeOn) handlers.resumeOn();
console.log('OUT:' + JSON.stringify(emitted));
"""
        self.assertEqual(D.run(source), [{"name": "session:resume", "payload": {"id": "abc-123", "forceWrapper": True}}])

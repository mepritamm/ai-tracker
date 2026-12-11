"""Static source assertions for the Config dialog's Agents section (S7). Every sentence is
server-written; the poller is module-level, not owned by the dialog DOM."""
import os
import re
import shutil
import subprocess
import time
import unittest
from unittest import mock

_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "aitracker", "web", "ext_cr_dialogs.js")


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
        from aitracker import agent_cli as ac
        from aitracker.providers import claude as _claude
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
  JOB = {id: 7, state: "running", step: "claude-a: aliases changed - restarting its LiteLLM proxy; tracker terminals x close and resume in 10 s"};
  agentAnnounceJob(7); await new Promise(r => setTimeout(r, 5));
  var a = [toasts.slice(), watched.slice()];
  JOB = {id: 7, state: "done", step: "x", summary: "done"}; agentAnnounceJob(7); await new Promise(r => setTimeout(r, 5));
  var b = [toasts.slice(), watched.slice()];
  JOB = {id: 9, state: "running", step: "other"}; agentAnnounceJob(7); await new Promise(r => setTimeout(r, 5));
  console.log(JSON.stringify([a, b, [toasts.length, watched.length]]));
})();""")
        self.assertEqual(out[0], [["claude-a: aliases changed - restarting its LiteLLM proxy; tracker terminals x close and resume in 10 s"], [7]])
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

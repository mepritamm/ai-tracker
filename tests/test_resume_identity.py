"""Identity-verified terminal reuse and background resume decisions."""
import contextlib
import io
import time
import unittest
from unittest import mock

from aitracker import config, term_gate, term_launch, term_vt
from tests.test_folder_terminal import _FakeHandler


class ResumeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, config, "EXTERNAL_TERMINAL", config.EXTERNAL_TERMINAL)
        config.EXTERNAL_TERMINAL = True
        self.old = dict(term_vt.PTYS)
        term_vt.PTYS.clear()
        self.addCleanup(lambda: (term_vt.PTYS.clear(), term_vt.PTYS.update(self.old)))

    def pane(self, name, pid=100, folder=False):
        p = term_vt.Pty(tid=name, pid=pid, fd=pid, cwd="/fixture")
        p.folder, p.startup_done = folder, True
        term_vt.PTYS[name] = p
        return p

    def refresh(self, group, entries, tty="ttys1", thin=""):
        provider = mock.Mock()
        provider.live_identities.return_value = (entries, {p.pid: tty for p in term_vt.PTYS.values()})
        with mock.patch.object(term_vt, "_provider", return_value=provider), \
             mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=lambda fd: group.get(fd, fd)), \
             mock.patch.object(term_vt, "_thin_client_short", return_value=thin):
            term_vt._refresh_identity(force=True)

    def hit(self, sid):
        with term_vt._LOCK:
            return term_vt._session_pty(sid)

    def test_incident_replay_heuristic_never_steals_exact_identity(self):
        f = self.pane("folder", 100, True)
        f.spawned = "S"
        p = self.pane("older", 101)
        p.mode, p.spawned = "new", "A"
        q = self.pane("picker", 102)
        q.mode, q.exact_sid, q.spawned = "new", "A", "A"
        self.assertIs(self.hit("A"), q)
        self.assertIsNone(self.hit("S"))

    def test_live_wins_over_exact_and_stays_void(self):
        p = self.pane("a")
        p.exact_sid = "A"
        self.assertIs(self.hit("A"), p)
        self.refresh({100: 201}, [{"sid": "B", "pgid": 201, "tty": "ttys1", "parked": False}])
        self.assertIsNone(self.hit("A"))
        self.assertIs(self.hit("B"), p)
        self.refresh({100: 201}, [])
        self.assertIsNone(self.hit("A"))

    def test_nonexec_wrapper_uses_tty_and_foreground_group(self):
        p = self.pane("wrapper")
        self.refresh({100: 500}, [{"sid": "A", "pid": 501, "pgid": 500, "tty": "ttys1", "parked": False},
                                  {"sid": "B", "pid": 502, "pgid": 500, "tty": "other", "parked": False}])
        self.assertIs(self.hit("A"), p)
        self.assertIsNone(self.hit("B"))

    def test_ambiguous_and_parked_never_reuse_exact(self):
        p = self.pane("p")
        p.exact_sid = "A"
        both = [{"sid": sid, "pgid": 200, "tty": "ttys1", "parked": False} for sid in ("A", "B")]
        self.refresh({100: 200}, both)
        self.assertEqual(term_vt._pane_sid(p), ("", "unverified"))
        self.assertIsNone(self.hit("A"))
        self.refresh({100: 200}, [{"sid": "A", "pgid": 200, "tty": "ttys1", "parked": True}])
        self.assertEqual(term_vt._pane_sid(p), ("", "parked"))

    def test_lost_tty_or_changed_pgid_invalidates_old_snapshot(self):
        p = self.pane("p")
        p.ident = {"pgid": 100, "state": "live", "sid": "A", "at": time.time()}
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=OSError()):
            term_vt._refresh_identity(force=True)
        self.assertIsNone(self.hit("A"))
        p.ident = {"pgid": 100, "state": "live", "sid": "A", "at": time.time()}
        with mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=[100, 101]):
            term_vt._refresh_identity(force=True)
        self.assertIsNone(self.hit("A"))

    def test_stale_folder_exact_cannot_reclaim_other_foreground(self):
        p = self.pane("folder", 100, True)
        p.fg = {"session": "A", "exact": "A", "pgid": 201, "started": time.time(), "mode": "resume"}
        self.refresh({100: 202}, [])
        with mock.patch.object(term_vt, "_fg_pgid", return_value=202):
            self.assertIsNone(self.hit("A"))
        self.refresh({100: 202}, [{"sid": "B", "pgid": 202, "tty": "ttys1", "parked": False}])
        with mock.patch.object(term_vt, "_fg_pgid", return_value=202):
            self.assertIs(self.hit("B"), p)

    def test_resolver_never_relabels_exact_pane(self):
        p = self.pane("p")
        p.mode, p.exact_sid = "new", "A"
        with mock.patch("aitracker.providers.claude.newest_session_in_cwd", return_value="B") as probe:
            term_vt.resolve_spawned(throttle=0)
        probe.assert_not_called()
        self.assertEqual(p.spawned, "")

    def test_resume_list_forces_identity_refresh_but_poll_does_not(self):
        from urllib.parse import urlparse
        for query, expected in (('', False), ('?fresh=1', True)):
            h = _FakeHandler()
            with mock.patch.object(term_gate, 'guard', return_value=True), \
                 mock.patch.object(term_vt, 'resolve_spawned'), \
                 mock.patch.object(term_vt, '_refresh_identity') as refresh, \
                 mock.patch.object(term_vt.gateway, 'or_launcher', return_value=('', '')), \
                 mock.patch.object(term_vt, '_reap'):
                term_vt.term_list(h, urlparse('/api/term/list' + query))
            if expected:
                refresh.assert_called_once_with(force=True)
            else:
                self.assertIn(refresh.call_args, (mock.call(), mock.call(force=False)))

    def test_list_exposes_verified_identity_not_label(self):
        p = self.pane("p")
        p.spawned, p.exact_sid = "B", "A"
        with term_vt._LOCK:
            row = term_vt._live_list("")[0]
        self.assertEqual((row["session"], row["live_session"], row["identity"]), ("B", "A", "exact"))

    def _open(self, sid, rt, folder, body=None, identities=None):
        h = _FakeHandler()
        provider = mock.Mock()
        provider.resume_target.return_value = rt
        provider.live_identities.return_value = (identities or [], {folder.pid: "tracker-tty"})
        spawned = term_vt.Pty(tid="overflow", pid=300, fd=300, cwd="/fixture")
        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.object(term_gate, "guard", return_value=True))
            st.enter_context(mock.patch.object(term_gate, "session_cwd", return_value="/fixture"))
            st.enter_context(mock.patch.object(term_gate, "place", return_value={"shell": "/fixture", "run": "/fixture"}))
            st.enter_context(mock.patch.object(term_vt, "_provider", return_value=provider))
            st.enter_context(mock.patch.object(term_vt, "_fg_pgid", return_value=folder.pid))
            st.enter_context(mock.patch.object(term_vt.os, "tcgetpgrp", side_effect=lambda fd: fd))
            inj = st.enter_context(mock.patch.object(term_vt, "_inject_argv", return_value=(True, "")))
            spawn = st.enter_context(mock.patch.object(term_vt, "spawn", return_value=spawned))
            st.enter_context(mock.patch.object(term_vt, "_start_backstop", return_value=False))
            st.enter_context(mock.patch.object(term_vt.models, "pane_mix", return_value=None))
            st.enter_context(mock.patch.object(term_vt.models, 'wrapper_for', return_value={'path': '/wrapper'}))
            st.enter_context(mock.patch.object(term_gate, "resume_argv", side_effect=lambda s, **kw: ["wrapper", "--resume", s]))
            stderr = st.enter_context(contextlib.redirect_stderr(io.StringIO()))
            term_vt.open_pty(h, None, dict({"session": sid, "mode": "resume"}, **(body or {})))
        return h.calls[-1], inj, spawn, stderr.getvalue(), provider

    def test_failed_job_never_reuses_heuristic_pane_and_logs_once(self):
        p = self.pane("wrong", 101)
        p.spawned, p.mode = "A", "new"
        folder = self.pane("folder", 100, True)
        result, inj, spawn, log, _ = self._open("A", {"action": "resume", "sid": "A", "short": "", "why": "original"}, folder)
        self.assertEqual(result[0]["tty"], "folder")
        self.assertEqual(inj.call_args.args[1], ["wrapper", "--resume", "A"])
        self.assertEqual(p.spawned, "A")
        self.assertEqual(len(log.splitlines()), 1)
        self.assertIn("req=A target=A", log)
        self.assertNotIn("/", log)
        spawn.assert_not_called()

    def test_job_conversation_resumes_target_and_live_job_attaches_without_prompt(self):
        for rt, expected in [({"action": "resume", "sid": "J", "short": "", "why": "job-conversation"}, ["wrapper", "--resume", "J"]),
                             ({"action": "attach", "sid": "J", "short": "abcdef12", "why": "live-job"}, ["claude", "attach", "abcdef12"])]:
            with self.subTest(rt=rt):
                term_vt.PTYS.clear()
                folder = self.pane("folder", 100, True)
                result, inj, _, log, _ = self._open("A", rt, folder, {"prompt": "do work"})
                self.assertEqual(result[1], 200)
                self.assertEqual(inj.call_args.args[1], expected if rt["action"] == "attach" else expected + ["do work"])
                if rt["action"] == "attach":
                    self.assertIn("prompt=dropped", log)
                    self.assertEqual(folder.fg["attach_short"], "abcdef12")

    def test_retargeted_resume_pins_job_then_original_wrapper_in_both_routes(self):
        from aitracker import models
        from aitracker.providers import claude
        for route in ('pty', 'external'):
            for job_path, expected in (({'path': '/job-wrapper'}, '/job-wrapper'), (None, '/original-wrapper')):
                with self.subTest(route=route, job_path=job_path):
                    term_vt.PTYS.clear()
                    folder = self.pane('folder', 100, True)
                    rt = {'action': 'resume', 'sid': 'J', 'short': '', 'why': 'job-conversation', 'from': 'A', 'job_short': 'deadbeef'}
                    h = _FakeHandler()
                    with contextlib.ExitStack() as st:
                        st.enter_context(mock.patch.object(term_gate, 'guard', return_value=True))
                        st.enter_context(mock.patch.object(term_gate, 'session_cwd', return_value='/fixture'))
                        st.enter_context(mock.patch.object(term_gate, 'place', return_value={'shell': '/fixture', 'run': '/fixture'}))
                        st.enter_context(mock.patch.object(term_vt, '_resume_target', return_value=rt))
                        st.enter_context(mock.patch.object(claude, 'job_settings_path', return_value='/job/settings.json'))
                        st.enter_context(mock.patch.object(models, 'wrapper_for_settings_path', return_value=job_path))
                        wrapper = st.enter_context(mock.patch.object(models, 'wrapper_for', return_value={'path': '/original-wrapper'}))
                        resume = st.enter_context(mock.patch.object(term_gate, 'resume_argv', return_value=['wrapper', '--resume', 'J']))
                        if route == 'pty':
                            st.enter_context(mock.patch.object(term_vt, '_refresh_identity'))
                            st.enter_context(mock.patch.object(term_vt, '_fg_pgid', return_value=100))
                            st.enter_context(mock.patch.object(term_vt, '_inject_argv', return_value=(True, '')))
                            st.enter_context(mock.patch.object(term_vt, '_start_backstop', return_value=False))
                            term_vt.open_pty(h, None, {'session': 'A', 'mode': 'resume', 'resume_gateway_path': '/stale'})
                        else:
                            st.enter_context(mock.patch.object(term_launch, '_local_caller', return_value=(True, '')))
                            st.enter_context(mock.patch.object(term_launch.subprocess, 'run'))
                            term_launch.open_terminal(h, None, {'session': 'A', 'mode': 'resume', 'resume_gateway_path': '/stale'})
                    self.assertEqual(h.calls[-1][1], 200, h.calls[-1])
                    resume.assert_called_once_with('J', choice=expected)
                    if job_path is None:
                        wrapper.assert_called_once_with('A')

    def test_retargeted_resume_respects_explicit_choice_and_refuses_unknown(self):
        rt = {'action': 'resume', 'why': 'moved-from', 'job_short': 'deadbeef'}
        with mock.patch.object(term_vt.models, 'wrapper_for_settings_path', return_value=None), \
             mock.patch.object(term_vt.models, 'wrapper_for', return_value=None), \
             mock.patch('aitracker.providers.claude.job_settings_path', return_value='/path/settings.json'):
            self.assertEqual(term_gate.resume_options(rt, 'A', {'resume_wrapper': '/chosen'}), {'choice': '/chosen'})
            with self.assertRaises(term_vt.models.ModelError):
                term_gate.resume_options(rt, 'A', {})

    def test_moved_from_falls_back_to_requested_session_wrapper(self):
        rt = {'action': 'resume', 'sid': 'original', 'why': 'moved-from', 'job_short': ''}
        with mock.patch.object(term_vt.models, 'wrapper_for', side_effect=[None, {'path': '/requested-wrapper'}]) as resolve:
            opts = term_gate.resume_options(rt, 'job', {})
        self.assertEqual(opts, {'choice': '/requested-wrapper'})
        self.assertEqual(resolve.call_args_list, [mock.call('original'), mock.call('job')])

    def test_mcp_reload_bypasses_resolver(self):
        p = self.pane("folder", 100, True)
        token = object()
        term_vt._MCP_RELOAD_RESERVED["A"] = token
        self.addCleanup(term_vt._MCP_RELOAD_RESERVED.pop, "A", None)
        result, inj, _, _, provider = self._open("A", {"action": "attach", "sid": "J", "short": "abcdef12", "why": "live-job"}, p, {"_mcp_reload_token": token})
        self.assertEqual(result[1], 200)
        provider.resume_target.assert_not_called()
        self.assertEqual(inj.call_args.args[1], ["wrapper", "--resume", "A"])

    def test_folder_attach_retry_identity_and_fork_exclusion(self):
        p = self.pane('folder', 100, True)
        with mock.patch.object(term_vt, '_folder_wait_prompt', return_value=True), \
             mock.patch.object(term_vt, '_inject_argv', return_value=(True, '')), \
             mock.patch.object(term_vt.models, 'pane_mix', return_value=None):
            self.assertTrue(term_vt._folder_retype(p, 'A', ['claude', 'attach', 'abcdef12']))
            self.assertIs(self.hit('A'), p)
            p.fg['started'] -= term_vt.FG_PENDING_GRACE + 1
            p.fg_pending = False
            self.refresh({100: 200}, [], thin='abcdef12')
            self.assertIs(self.hit('A'), p)
            self.refresh({100: 200}, [], thin='deadbeef')
            self.assertIsNone(self.hit('A'))
            self.assertTrue(term_vt._folder_retype(p, 'A', ['claude', '--resume', 'A', '--fork-session'], forked=True))
            self.assertIsNone(self.hit('A'))

    def test_dedicated_attach_retry_rechecks_target(self):
        p = self.pane('dedicated', 100)
        p.exact_sid = 'A'
        p.ident = {'state': 'live', 'sid': 'old', 'pgid': 200}
        with mock.patch.object(term_vt, '_fork_child', return_value=(300, 300)), \
             mock.patch.object(term_vt, '_feed_note'), \
             mock.patch.object(term_vt.threading, 'Thread'):
            self.assertTrue(term_vt._retry_with_attach(p, 'A', 'abcdef12', 80, 24))
        self.assertIsNone(self.hit('A'))
        self.refresh({300: 400}, [], thin='abcdef12')
        self.assertIs(self.hit('A'), p)
        self.refresh({300: 400}, [], thin='deadbeef')
        self.assertIsNone(self.hit('A'))

    def test_attach_identity_requires_matching_thin_client(self):
        p = self.pane("attached")
        p.exact_sid, p.attach_short = "J", "abcdef12"
        self.refresh({100: 200}, [], thin="abcdef12")
        self.assertIs(self.hit("J"), p)
        self.refresh({100: 200}, [], thin="deadbeef")
        self.assertIsNone(self.hit("J"))

    def test_second_resume_reuses_pending_folder_claim(self):
        p = self.pane("folder", 100, True)
        p.fg = {"session": "A", "exact": "A", "mode": "resume", "started": time.time(), "grants": {"A"}}
        p.fg_pending = True
        result, inject, spawn, log, _ = self._open("A", {"action": "resume", "sid": "A", "short": "", "why": "direct"}, p)
        self.assertEqual(result[0]["tty"], "folder")
        self.assertTrue(result[0]["reused"])
        inject.assert_not_called()
        spawn.assert_not_called()
        self.assertIn("via=exact", log)

    def test_foreign_tty_does_not_prevent_second_resume(self):
        p = self.pane("folder", 100, True)
        foreign = [{"sid": "A", "pgid": 100, "tty": "external-tty", "parked": False}]
        result, inject, _, _, _ = self._open("A", {"action": "resume", "sid": "A", "short": "", "why": "direct"}, p, identities=foreign)
        self.assertEqual(result[1], 200)
        self.assertEqual(inject.call_args.args[1], ["wrapper", "--resume", "A"])

    def test_nonpicker_new_has_exact_id_but_login_does_not(self):
        for gateway_name, prompt, login in (("anthropic", None, False), ("openrouter", None, False),
                                            ("anthropic", "/login", True)):
            with self.subTest(gateway=gateway_name, login=login):
                term_vt.PTYS.clear()
                folder = self.pane("folder", 100, True)
                dedicated = term_vt.Pty(tid="login", pid=300, fd=300)
                h = _FakeHandler()
                with contextlib.ExitStack() as st:
                    st.enter_context(mock.patch.object(term_gate, "guard", return_value=True))
                    st.enter_context(mock.patch.object(term_vt.gateway, "new_session_gateway", return_value=gateway_name))
                    st.enter_context(mock.patch.object(term_vt.gateway, "launcher_argv", return_value=["claude"]))
                    st.enter_context(mock.patch.object(term_vt.models, "launch_argv", return_value=None))
                    st.enter_context(mock.patch.object(term_vt, "_fg_pgid", return_value=100))
                    inject = st.enter_context(mock.patch.object(term_vt, "_inject_argv", return_value=(True, "")))
                    spawn = st.enter_context(mock.patch.object(term_vt, "spawn", return_value=dedicated))
                    st.enter_context(mock.patch.object(term_vt, "_login_watch"))
                    body = {"mode": "new", "cwd": "/"}
                    folder.cwd = "/"
                    if prompt:
                        body["prompt"] = prompt
                    term_vt.open_pty(h, None, body)
                self.assertEqual(h.calls[-1][1], 200)
                if login:
                    self.assertNotIn("--session-id", spawn.call_args.args[1])
                else:
                    argv = inject.call_args.args[1]
                    self.assertEqual(argv[argv.index("--session-id") + 1], folder.fg["exact"])

    def test_external_terminal_uses_resolved_target(self):
        for rt, expected in (({"action": "attach", "sid": "J", "short": "abcde123", "why": "live-job"}, "claude attach abcde123"),
                             ({"action": "resume", "sid": "J", "short": "", "why": "job-conversation"}, "--resume J")):
            with self.subTest(action=rt["action"]):
                h = _FakeHandler()
                with mock.patch.object(term_gate, "guard", return_value=True), \
                     mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), \
                     mock.patch.object(term_gate, "session_cwd", return_value="/fixture"), \
                     mock.patch.object(term_gate, "place", return_value={"shell": "/fixture"}), \
                     mock.patch.object(term_vt, "_resume_target", return_value=rt), \
                     mock.patch.object(term_vt.models, 'wrapper_for', return_value={'path': '/wrapper'}), \
                     mock.patch.object(term_gate, "resume_argv", side_effect=lambda sid, **kw: ["wrapper", "--resume", sid]), \
                     mock.patch.object(term_launch.subprocess, "run") as run, \
                     contextlib.redirect_stderr(io.StringIO()) as stderr:
                    term_launch.open_terminal(h, None, {"session": "A", "mode": "resume"})
                self.assertEqual(h.calls[-1][1], 200)
                self.assertIn(expected, run.call_args.args[0][-1])
                self.assertIn("via=external", stderr.getvalue())

    def test_external_attach_script_has_no_fallback(self):
        script = term_launch.build_script("/fixture", "J", "resume", "Terminal", ["claude", "attach", "abcdef12"])
        self.assertIn("claude attach abcdef12", script)
        self.assertNotIn("--fork-session", script)
        self.assertNotIn("||", script)


if __name__ == "__main__":
    unittest.main()

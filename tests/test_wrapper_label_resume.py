"""Route-derived wrapper identity and one-shot resume choices."""
import http.client
import json
import os
import shlex
import shutil
import tempfile
from unittest import mock

from bob import accounts, config, gateway, models, registry, term_gate
from bob.providers import claude
from tests.test_models import _Resume, SID, MIX_TEXT, OR_TEXT, YAML_TEXT


def routed_resume(path):
    return gateway.add_session_flags(gateway.wrap_launcher(path) + ["--resume", SID], True, models.passes_own_settings(path))


def resume_segment(argv):
    pos = argv.index("--resume")
    return argv[pos - 1:pos + 2]


class TestWrapperResolver(_Resume):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, config, "EXTERNAL_TERMINAL", config.EXTERNAL_TERMINAL)
        config.EXTERNAL_TERMINAL = True
        claude._ROUTE_HEAD.clear()
        claude._TAIL_MEMO.clear()
        claude._MODEL_MEMO.clear()
        models._LIVE_PORT_CACHE.clear()
        self.addCleanup(claude._ROUTE_HEAD.clear)
        self.addCleanup(claude._TAIL_MEMO.clear)
        self.addCleanup(claude._MODEL_MEMO.clear)
        self.addCleanup(models._LIVE_PORT_CACHE.clear)

    def transcript(self):
        return os.path.join(config.PROJECTS, "proj", SID + ".jsonl")

    def two_mix(self):
        other = self.wrapper("claude-mine", MIX_TEXT.replace("claude-mix", "claude-mine").replace("4010", "4011"))
        self.yaml("claude-mine", YAML_TEXT.replace("or-high", "unique-mine"))
        models.discover(refresh=True, wait=True)
        return other

    def test_first_route_reads_first_marker(self):
        self.route(SID)
        self.route(SID, "anthropic", "login")
        self.assertEqual(claude.first_route(self.transcript())["provider"], "customEndpoint")
        self.assertEqual(claude._tail_scan(self.transcript())["route"]["provider"], "anthropic")

    def test_first_route_unknown_provider_is_not_skipped(self):
        self.route(SID, "bedrock", "login")
        self.assertIsNone(claude.first_route(self.transcript()))
        self.route(SID, "customEndpoint", "login")
        self.assertIsNone(claude.first_route(self.transcript()))
        self.assertEqual(claude._tail_scan(self.transcript())["route"]["provider"], "customEndpoint")

    def test_latest_invalid_route_clears_previous_route(self):
        self.route(SID)
        self.route(SID, "bedrock", "login")
        tail = claude._tail_scan(self.transcript())
        self.assertIsNone(tail["route"])
        self.assertTrue(tail["route_latest_invalid"])

    def test_later_route_does_not_replace_launch_route(self):
        self.route(SID)
        self.route(SID, "anthropic", "login")
        w = models.wrapper_for(SID)
        self.assertEqual(w["path"], self.mix_path)
        self.assertIn("last resumed on plain claude", w["note"].lower())

    def test_route_credential_allowlist_drops_unknown_values(self):
        self.route(SID, "customEndpoint", "sk-ant-TESTTOKEN")
        self.assertIsNone(claude.first_route(self.transcript()))
        self.assertNotIn("TESTTOKEN", json.dumps(models.wrapper_for(SID)))
        self.assertNotIn("TESTTOKEN", json.dumps(registry.parse_any(SID)))

    def test_first_route_head_cap_falls_back_to_tail(self):
        with open(self.transcript(), "w") as f:
            f.write(('x' * 120 + '\n') * 10000)
        self.route(SID, "anthropic", "login")
        self.assertIsNone(claude.first_route(self.transcript()))
        self.assertEqual(models.wrapper_for(SID)["source"], "route-late")

    def test_route_beats_conflicting_record(self):
        self.route(SID, "anthropic", "login")
        models.record_session(SID, self.mix_path, {"main": "or-high"})
        w = models.wrapper_for(SID)
        self.assertEqual((w["path"], w["confidence"]), ("claude", "exact"))
        self.assertIn("launch record", w["note"].lower())
        self.assertEqual(models.resume_plan(SID)[0], ["claude", "--resume", SID, gateway.ALLOW_BYPASS])

    def test_route_plain_beats_vendor_model(self):
        self.route(SID, "anthropic", "login")
        self.assertEqual(models.wrapper_for(SID, "openai/gpt-x")["path"], "claude")

    def test_route_litellm_single_candidate(self):
        self.route(SID)
        w = models.wrapper_for(SID, "claude-opus-5-5")
        self.assertEqual((w["path"], w["confidence"]), (self.mix_path, "inferred"))

    def test_route_token_is_or_lib_without_any_assistant_turn(self):
        p = self.wrapper("claude-or", OR_TEXT)
        config.OPENROUTER_LAUNCHER = p
        models.discover(refresh=True, wait=True)
        self.route(SID, "customEndpoint", "token")
        models.record_session(SID, self.mix_path, {"main": "or-high"})
        self.assertEqual(models.wrapper_for(SID)["path"], p)

    def test_record_breaks_litellm_tie_only(self):
        other = self.two_mix()
        self.route(SID)
        models.record_session(SID, other, {"main": "unique-mine"})
        with mock.patch.object(models, "_live_pick", return_value=None):
            w = models.wrapper_for(SID)
        self.assertEqual((w["path"], w["confidence"]), (other, "exact"))
        self.assertIn("launch record", w["note"].lower())

    def test_record_breaks_or_lib_tie(self):
        configured = self.wrapper("claude-or", OR_TEXT)
        original = self.wrapper("claude-or2", OR_TEXT)
        config.OPENROUTER_LAUNCHER = configured
        models.discover(refresh=True, wait=True)
        self.route(SID, "customEndpoint", "token")
        models.record_session(SID, original, {"main": "openai/gpt-4"})
        argv = models.resume_plan(SID)[0]
        self.assertEqual(resume_segment(argv), [original, "--resume", SID])
        self.assertIn("OR_START_MODEL=openai/gpt-4", argv)

    def test_record_never_crosses_route_class(self):
        original = self.wrapper("claude-or2", OR_TEXT)
        models.discover(refresh=True, wait=True)
        self.route(SID)
        models.record_session(SID, original, {"main": "openai/gpt-4"})
        self.assertEqual(resume_segment(models.resume_plan(SID)[0]), [self.mix_path, "--resume", SID])

    def test_record_beats_live_for_same_class(self):
        other = self.two_mix()
        self.route(SID)
        models.record_session(SID, self.mix_path, {"main": "or-high"})
        with mock.patch.object(models, "_live_pick", return_value=next(w for w in models.discover() if w["path"] == other)):
            self.assertEqual(resume_segment(models.resume_plan(SID)[0]), [self.mix_path, "--resume", SID])

    def test_resume_choice_refuses_a_dead_default_with_no_fallback(self):
        self.route(SID)
        with mock.patch.object(accounts, "openrouter_listed", return_value=([], True, True)):   # or-high's target left the key
            with self.assertRaisesRegex(models.ModelError, "Sonnet-tier = or-high is removed.*Resume on"):
                models.resume_plan(SID, choice=self.mix_path)
            with self.assertRaises(models.ModelError):
                models.validate(self.mix_path, {})

    def test_record_roles_applied_only_on_matching_wrapper(self):
        other = self.two_mix()
        self.route(SID)
        models.record_session(SID, self.mix_path, {"main": "or-high"})
        self.assertIn("ANTHROPIC_MODEL=or-high", models.resume_plan(SID, choice=self.mix_path)[0])
        argv = models.resume_plan(SID, choice=other)[0]
        self.assertFalse(any(v.startswith("ANTHROPIC_MODEL=") for v in argv))

    def test_missing_launch_wrapper_refuses_with_recreate(self):
        gone = os.path.join(self.bin, "claude-gone")
        self.route(SID)
        models.record_session(SID, gone, {})
        self.assertTrue(models.wrapper_for(SID)["error"])
        with self.assertRaises(models.ModelError) as cm:
            models.resume_plan(SID)
        self.assertEqual(cm.exception.recreate, gone)

    def test_record_guard_ignored_on_plain_route(self):
        self.route(SID, "anthropic", "login")
        models.record_session(SID, os.path.join(self.bin, "gone"), {})
        self.assertEqual(models.wrapper_for(SID)["path"], "claude")

    def test_ambiguous_litellm_is_port_order_guess_not_error(self):
        self.two_mix()
        self.route(SID)
        with mock.patch.object(models, "_live_pick", return_value=None):
            w = models.wrapper_for(SID)
        self.assertEqual((w["path"], w["source"], w["confidence"], w["error"]), (self.mix_path, "port-order", "guess", ""))
        self.assertEqual(resume_segment(models.resume_plan(SID)[0]), [self.mix_path, "--resume", SID])

    def test_lsof_skipped_for_tail_only_route(self):
        self.two_mix()
        with open(self.transcript(), "w") as f:
            f.write(('x' * 120 + '\n') * 10000)
        self.route(SID)
        with mock.patch.object(models, "_live_pick") as live:
            models.wrapper_for(SID)
            live.assert_not_called()

    def test_unrecorded_head_uses_tail_without_lsof(self):
        self.two_mix()
        self.route(SID, "unrecorded", "unrecorded")
        self.route(SID)
        with mock.patch.object(models, "_live_pick") as live:
            self.assertEqual(models.wrapper_for(SID)["kind"], "mix")
            live.assert_not_called()

    def test_malformed_route_marker_cannot_prove_absence(self):
        with open(self.transcript(), "w") as f:
            f.write('{"type":"api-request-route",BROKEN}\n')
        with mock.patch.object(models, "_live_pick") as live:
            models.wrapper_for(SID)
            live.assert_not_called()

    def test_lsof_skipped_for_unread_middle(self):
        self.two_mix()
        with open(self.transcript(), "w") as f:
            f.write(('x' * 120 + '\n') * 10000)
        with mock.patch.object(models, "_live_pick") as live:
            models.wrapper_for(SID)
            live.assert_not_called()

    def test_lsof_allowed_for_head_litellm_route(self):
        self.two_mix()
        self.route(SID)
        with mock.patch.object(models, "_live_pick", return_value=None) as live:
            models.wrapper_for(SID)
            live.assert_called_once()

    def test_lsof_allowed_for_proven_absent_route(self):
        self.session(SID, "claude-opus-5-5")
        with mock.patch.object(models, "_live_pick", return_value=None) as live:
            models.wrapper_for(SID)
            live.assert_called_once()

    def test_overlapping_head_and_tail_prove_route_absence(self):
        with open(self.transcript(), "w") as f:
            f.write(('x' * 120 + '\n') * 9000)
        self.assertTrue(claude.route_absence_proven(self.transcript()))
        with mock.patch.object(models, "_live_pick", return_value=None) as live:
            models.wrapper_for(SID)
            live.assert_called_once()

    def test_litellm_live_port_picks_exact(self):
        other = self.two_mix()
        self.route(SID)
        rows = [{"id": SID, "pid": 1234, "procStart": "start"}]
        with mock.patch.object(claude, "running_sessions", return_value=rows), mock.patch.object(claude, "_ps_lstart", return_value="start"), mock.patch.object(models.update, "_run", return_value=(0, b'n127.0.0.1:50717->127.0.0.1:4011\n', b'')) as run:
            w = models.wrapper_for(SID)
        self.assertEqual((w["path"], w["source"], w["confidence"]), (other, "live", "exact"))
        self.assertEqual(run.call_args.args[0], ["lsof", "-nP", "-a", "-p", "1234", "-iTCP", "-sTCP:ESTABLISHED", "-Fn"])

    def test_lsof_miss_backoff_and_peer_validation(self):
        self.two_mix()
        with mock.patch.object(claude, "_ps_lstart", return_value="start"), mock.patch.object(models.update, "_run", return_value=(0, b'n127.0.0.1:5000->10.0.0.1:4010\n', b'')) as run:
            self.assertIsNone(models._live_port(1234, "start"))
            self.assertIsNone(models._live_port(1234, "start"))
            self.assertEqual(run.call_count, 1)

    def test_choice_plain_and_choice_equal_to_resolved_are_identical_argv(self):
        self.route(SID)
        self.assertEqual(models.resume_plan(SID, choice="claude")[0], ["claude", "--resume", SID, gateway.ALLOW_BYPASS])
        self.assertEqual(models.resume_plan(SID)[0], models.resume_plan(SID, choice=self.mix_path)[0])

    def test_resume_choice_rejects_non_string_and_argv_text(self):
        self.route(SID)
        for choice in (123, ["claude"], "claude --dangerously-skip-permissions", "claude-mix"):
            with self.subTest(choice=choice), self.assertRaises(models.ModelError):
                models.resume_plan(SID, choice=choice)

    def test_resume_choice_non_scanned_path_refused(self):
        evil_dir = os.path.join(self.tmp, "evil")
        os.makedirs(evil_dir)
        evil = self.wrapper("claude-evil", MIX_TEXT, where=evil_dir)
        with self.assertRaisesRegex(models.ModelError, "not found by the scan"):
            models.resume_plan(SID, choice=evil)
        from bob import term_vt, term_launch
        from tests.test_folder_terminal import _FakeHandler
        body = {"session": SID, "mode": "resume", "resume_wrapper": evil}
        with mock.patch.object(term_gate, "guard", return_value=True), mock.patch.object(term_gate, "session_cwd", return_value=self.tmp), mock.patch.object(term_gate, "place", return_value={"shell": self.tmp}), mock.patch.object(term_vt, "_background_target", return_value=""), mock.patch.object(term_launch, "_background_target", return_value=""), mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), mock.patch.object(models, "spawn_gate") as gate, mock.patch.object(term_launch, "build_script") as script:
            h = _FakeHandler()
            term_vt.open_pty(h, None, body)
            self.assertEqual(h.calls[-1][1], 400)
            self.assertIn("not found by the scan", h.calls[-1][0]["error"])
            gate.assert_not_called()
            h = _FakeHandler()
            term_launch.open_terminal(h, None, body)
            self.assertEqual(h.calls[-1][1], 400)
            script.assert_not_called()

    def test_resolver_never_writes_mix_json(self):
        self.route(SID)
        models.record_session(SID, self.mix_path, {"main": "or-high"})
        with open(config.MIX_FILE, "rb") as f:
            before = os.stat(config.MIX_FILE).st_mtime_ns, f.read()
        models.wrapper_for(SID)
        models.resume_plan(SID, choice="claude")
        with open(config.MIX_FILE, "rb") as f:
            after = os.stat(config.MIX_FILE).st_mtime_ns, f.read()
        self.assertEqual(before, after)

    def test_meta_wrapper_shape_claude(self):
        self.session(SID, "claude-opus-5-5")
        self.route(SID)
        w = registry.parse_any(SID)["meta"]["wrapper"]
        self.assertEqual(set(w), {"name", "path", "kind", "source", "confidence", "note", "error"})
        self.assertEqual(w["path"], self.mix_path)

    def test_label_and_resume_never_disagree(self):
        self.session(SID, "claude-opus-5-5")
        self.route(SID)
        meta = registry.parse_any(SID)["meta"]
        argv = term_gate.resume_argv(SID)
        self.assertEqual(meta["wrapper"]["path"], resume_segment(argv)[0])
        self.assertIn(gateway.ALLOW_BYPASS, argv)
        self.assertEqual(shlex.split(meta["resume_cmd"]), argv)

    def subagent_model(self, model):
        d = os.path.join(os.path.splitext(self.transcript())[0], "subagents")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "agent-one.jsonl"), "w") as f:
            f.write(json.dumps({"type": "api-request", "params": {"model": model}}) + "\n")

    def test_litellm_alias_then_default_then_port_order(self):
        other = self.two_mix()
        self.route(SID)
        self.subagent_model("or-high")
        with mock.patch.object(models, "_live_pick", return_value=None):
            self.assertEqual((models.wrapper_for(SID)["path"], models.wrapper_for(SID)["source"]), (self.mix_path, "alias"))
            self.subagent_model("unknown")
            config.MIX_WRAPPER = other
            self.assertEqual((models.wrapper_for(SID)["path"], models.wrapper_for(SID)["source"]), (other, "default"))
            config.MIX_WRAPPER = ""
            self.assertEqual(models.wrapper_for(SID)["source"], "port-order")

    def test_no_route_live_then_alias_then_model(self):
        other = self.two_mix()
        self.session(SID, "claude-opus-5-5")
        with mock.patch.object(models, "_live_pick", return_value=models.wrapper_entry(other)):
            self.assertEqual((models.wrapper_for(SID)["path"], models.wrapper_for(SID)["source"]), (other, "live"))
        self.subagent_model("or-high")
        with mock.patch.object(models, "_live_pick", return_value=None):
            self.assertEqual(models.wrapper_for(SID)["source"], "alias")
            self.subagent_model("unknown")
            self.assertEqual((models.wrapper_for(SID)["path"], models.wrapper_for(SID)["source"]), ("claude", "model"))

    def test_lsof_trigger_exact(self):
        self.route(SID)
        with mock.patch.object(models, "_live_pick") as live:
            models.wrapper_for(SID)
            live.assert_not_called()
        self.two_mix()
        with mock.patch.object(models, "_live_pick", return_value=None) as live:
            models.wrapper_for(SID)
            live.assert_called_once()
        with mock.patch.object(claude, "_ps_lstart", return_value="different"), mock.patch.object(models.update, "_run") as run:
            self.assertIsNone(models._live_port(1234, "start"))
            run.assert_not_called()
        self.session(SID, "claude-opus-5-5")
        claude._ROUTE_HEAD.clear()
        with mock.patch.object(models, "discover", return_value=[]), mock.patch.object(models, "_live_pick") as live:
            models.wrapper_for(SID)
            live.assert_not_called()

    def test_model_fallback_matches_todays_launcher(self):
        self.session(SID, "claude-opus-5-5")
        with mock.patch.object(models, "_live_pick", return_value=None):
            self.assertEqual(models.wrapper_for(SID)["path"], term_gate._launcher_for(SID))
            self.assertEqual(models.wrapper_for(SID)["source"], "model")

    def test_model_fallback_unscanned_gateway_matches_label_and_argv(self):
        outside = os.path.join(self.tmp, "external")
        os.makedirs(outside)
        p = self.wrapper("gateway", "#!/bin/sh\nexec claude \"$@\"\n", where=outside)
        config.OPENROUTER_LAUNCHER = p
        self.session(SID, "openai/gpt-x")
        with mock.patch.object(models, "_live_pick", return_value=None):
            w = models.wrapper_for(SID)
            argv, _ = models.resume_plan(SID)
            meta = registry.parse_any(SID)["meta"]
        self.assertEqual((w["path"], w["confidence"]), (p, "guess"))
        self.assertTrue(w["silent_gateway"])
        self.assertEqual(argv, routed_resume(p))
        self.assertEqual(meta["wrapper"]["path"], p)
        self.assertEqual(shlex.split(meta["resume_cmd"]), argv)

    def test_stale_gateway_path_refuses_before_launch(self):
        from bob import term_vt, term_launch
        from tests.test_folder_terminal import _FakeHandler
        outside = os.path.join(self.tmp, "external")
        os.makedirs(outside)
        old = self.wrapper("old-gateway", "#!/bin/sh\nexec claude \"$@\"\n", where=outside)
        new = self.wrapper("new-gateway", "#!/bin/sh\nexec claude \"$@\"\n", where=outside)
        config.OPENROUTER_LAUNCHER = new
        self.session(SID, "openai/gpt-x")
        body = {"session": SID, "mode": "resume", "resume_gateway_path": old}
        with mock.patch.object(models, "_live_pick", return_value=None), mock.patch.object(term_gate, "guard", return_value=True), mock.patch.object(term_gate, "session_cwd", return_value=self.tmp), mock.patch.object(term_gate, "place", return_value={"shell": self.tmp}), mock.patch.object(term_vt, "_background_target", return_value=""), mock.patch.object(term_launch, "_background_target", return_value=""), mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), mock.patch.object(term_vt, "spawn", side_effect=AssertionError("spawn attempted")) as spawn, mock.patch.object(term_launch, "build_script", side_effect=AssertionError("script attempted")) as script, mock.patch.object(term_launch.subprocess, "run", side_effect=AssertionError("launch attempted")) as launch:
            for fn in (term_vt.open_pty, term_launch.open_terminal):
                h = _FakeHandler()
                fn(h, None, body)
                self.assertEqual(h.calls[-1][1], 409)
                self.assertIn(old, h.calls[-1][0]["error"])
                self.assertIn(new, h.calls[-1][0]["error"])
            spawn.assert_not_called()
            script.assert_not_called()
            launch.assert_not_called()
            argv, _ = models.resume_plan(SID, gateway_path=new)
            self.assertEqual(argv, routed_resume(new))

    def test_model_fallback_missing_gateway_is_refused(self):
        config.OPENROUTER_LAUNCHER = os.path.join(self.tmp, "missing")
        self.session(SID, "openai/gpt-x")
        with mock.patch.object(models, "_live_pick", return_value=None):
            self.assertTrue(models.wrapper_for(SID)["error"])
            with self.assertRaises(models.ModelError):
                models.resume_plan(SID)

    def test_resume_argv_mix_inferred_unsets_roles(self):
        self.route(SID)
        entry = models.wrapper_entry(self.mix_path)
        expected = models.env_prefix({}, "mix", auto_model=models._auto_model(entry)) + [self.mix_path, "--resume", SID]
        self.assertEqual(term_gate.resume_argv(SID), gateway.add_session_flags(expected, True, entry["own_settings"]))

    def test_route_resume_keeps_base_auto_model_policy(self):
        self.route(SID)
        with mock.patch.object(models, "_auto_model", return_value="claude-sonnet-5"):
            argv = term_gate.resume_argv(SID)
        self.assertIn(models.AUTO_MODE_ENV + "=claude-sonnet-5", argv)
        self.assertIn(gateway.ALLOW_BYPASS, argv)

    def test_route_resume_honors_base_bypass_toggle(self):
        self.route(SID)
        with mock.patch.object(config, "BYPASS_PERMISSIONS", False):
            argv = term_gate.resume_argv(SID)
            self.assertNotIn(gateway.ALLOW_BYPASS, argv)
            self.assertIn("--settings", argv)  # routed trust remains independent of bypass
        with mock.patch.object(config, "BYPASS_PERMISSIONS", True):
            self.assertIn(gateway.ALLOW_BYPASS, term_gate.resume_argv(SID))

    def test_resume_or_lib_byte_identical_to_today(self):
        p = self.wrapper("claude-or", OR_TEXT)
        config.OPENROUTER_LAUNCHER = p
        models.discover(refresh=True, wait=True)
        self.route(SID, "customEndpoint", "token")
        with mock.patch.object(gateway, "or_key_env", return_value=["-u", "OPENROUTER_API_KEY", "OR_KEY_CMD=fixture"]):
            self.assertEqual(term_gate.resume_argv(SID), routed_resume(p))

    def test_resume_refuses_missing_never_plain(self):
        self.two_mix()  # a remaining wrapper must not become a silent replacement
        self.route(SID)
        models.record_session(SID, self.mix_path, {})
        os.unlink(self.mix_path)
        models.discover(refresh=True, wait=True)
        with self.assertRaises(models.ModelError):
            term_gate.resume_argv(SID)
        self.assertIsNone(registry.resume_cmd(SID, "claude-opus-5-5"))
        self.assertEqual(registry.resume_cmd_or_plain(SID, "claude-opus-5-5"), "")

    def test_upgrade_restart_keeps_live_resolved_wrapper(self):
        from bob import agent_cli, term_vt
        other = self.two_mix()
        self.route(SID)
        pt = term_vt.Pty(tid="fake", pid=1234, fd=9, cwd=self.tmp)
        pt.session = SID
        running = [{"id": SID, "pid": 1234, "host": "tui", "procStart": "start"}]
        provider = mock.Mock()
        provider.running_sessions.return_value = running
        with mock.patch.dict(term_vt.PTYS, {"fake": pt}, clear=True), \
             mock.patch.object(term_vt, "_reap"), mock.patch.object(term_vt, "_provider", return_value=provider), \
             mock.patch.object(term_vt, "_foreground_is_claude", return_value=True), \
             mock.patch.object(term_vt, "_pty_session_ids", return_value=(SID,)), \
             mock.patch.object(term_vt, "_background_target", return_value=""), \
             mock.patch.object(term_vt, "_thin_client_short", return_value=""), \
             mock.patch.object(term_gate, "allowed", return_value=True), \
             mock.patch.object(term_gate, "session_cwd", return_value=self.tmp), \
             mock.patch.object(claude, "running_sessions", return_value=running), \
             mock.patch.object(claude, "_ps_lstart", return_value="start"), \
             mock.patch.object(models.update, "_run", return_value=(0, b'n127.0.0.1:50000->127.0.0.1:4011\n', b'')):
            row = term_vt.upgrade_candidates()[0]
        self.assertIn(other, row["command"][0])
        with mock.patch.object(claude, "running_sessions", return_value=[]), \
             mock.patch.object(term_vt, "call_route", return_value=(200, {"tty": "resumed"})) as call:
            agent_cli._agent_resume({"items": []}, term_vt, row, False)
        self.assertEqual(call.call_args.args[1]["resume_wrapper"], other)

    def test_upgrade_candidate_with_blocked_default_is_not_stoppable(self):
        """The proxy_cycle/agent-restart pre-check (term_vt upgrade_candidates -> term_gate.resume_plan -> _resume_argv):
        a blank role on a wrapper default the key no longer lists must make the pane NOT stoppable, so the cycle never
        stops a session it could not resume."""
        from bob import accounts, term_vt
        self.route(SID)
        models.record_session(SID, self.mix_path, {})
        pt = term_vt.Pty(tid="fake", pid=1234, fd=9, cwd=self.tmp)
        pt.session = SID
        running = [{"id": SID, "pid": 1234, "host": "tui", "procStart": "start"}]
        provider = mock.Mock()
        provider.running_sessions.return_value = running
        with mock.patch.object(accounts, "openrouter_listed", return_value=([], True, True)), \
             mock.patch.dict(term_vt.PTYS, {"fake": pt}, clear=True), \
             mock.patch.object(term_vt, "_reap"), mock.patch.object(term_vt, "_provider", return_value=provider), \
             mock.patch.object(term_vt, "_foreground_is_claude", return_value=True), \
             mock.patch.object(term_vt, "_pty_session_ids", return_value=(SID,)), \
             mock.patch.object(term_vt, "_background_target", return_value=""), \
             mock.patch.object(term_vt, "_thin_client_short", return_value=""), \
             mock.patch.object(term_gate, "allowed", return_value=True), \
             mock.patch.object(term_gate, "session_cwd", return_value=self.tmp), \
             mock.patch.object(claude, "running_sessions", return_value=running), \
             mock.patch.object(claude, "_ps_lstart", return_value="start"):
            row = term_vt.upgrade_candidates()[0]
        self.assertIs(row["stoppable"], False)
        self.assertIn("or-high is removed from your key; no healthy", row["reason"])
        self.assertEqual(row["command"], [])

    def test_every_resume_seam_uses_the_resolver(self):
        from bob import term_vt, term_launch
        from tests.test_folder_terminal import _FakeHandler
        self.session(SID, "claude-opus-5-5")
        self.route(SID)
        argv = term_gate.resume_argv(SID)
        self.assertIn(self.mix_path, argv)
        self.assertIn(self.mix_path, registry.resume_cmd(SID, "claude-opus-5-5"))
        self.assertIn(self.mix_path, term_vt._daemon_commands("abcd", SID)[1])
        pt = term_vt.Pty(tid="fake", pid=1234, fd=9, cwd=self.tmp)
        pt.session = SID
        provider = mock.Mock()
        provider.running_sessions.return_value = [{"id": SID, "pid": 1234, "host": "tui"}]
        with mock.patch.dict(term_vt.PTYS, {"fake": pt}, clear=True), mock.patch.object(term_vt, "_reap"), mock.patch.object(term_vt, "_provider", return_value=provider), mock.patch.object(term_vt, "_foreground_is_claude", return_value=True), mock.patch.object(term_vt, "_pty_session_ids", return_value=(SID,)), mock.patch.object(term_vt, "_background_target", return_value=""), mock.patch.object(term_vt, "_thin_client_short", return_value=""), mock.patch.object(term_gate, "allowed", return_value=True), mock.patch.object(term_gate, "session_cwd", return_value=self.tmp):
            rows = term_vt.upgrade_candidates()
        self.assertIn(self.mix_path, rows[0]["command"][0])
        for choice in (None, "claude"):
            h = _FakeHandler()
            body = {"session": SID, "mode": "resume"}
            if choice:
                body["resume_wrapper"] = choice
            with mock.patch.object(term_gate, "guard", return_value=True), mock.patch.object(term_gate, "session_cwd", return_value=self.tmp), mock.patch.object(term_gate, "place", return_value={"shell": self.tmp}), mock.patch.object(term_launch, "_background_target", return_value=""), mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), mock.patch.object(term_launch, "build_script", return_value="script") as script, mock.patch.object(term_launch.subprocess, "run"):
                term_launch.open_terminal(h, None, body)
            self.assertEqual(h.calls[-1][1], 200)
            expected = choice or self.mix_path
            self.assertIn(expected, script.call_args.args[4])

    def test_daemon_row_uses_transcript_not_model_arg(self):
        from bob import term_vt
        p = self.wrapper("claude-or", OR_TEXT)
        config.OPENROUTER_LAUNCHER = p
        models.discover(refresh=True, wait=True)
        self.route(SID, "customEndpoint", "token")
        self.assertIn(p, term_vt._daemon_commands("abcd", SID)[1])

    def test_mcp_reload_allowed_only_for_plain_non_record(self):
        self.session(SID, "claude-opus-5-5")
        self.route(SID, "anthropic", "login")
        meta = {"entrypoint": "cli", "gateway": "anthropic", "model": "claude-opus-5-5", "resume_cmd": "claude --resume x"}
        with mock.patch.object(registry, "job_short", return_value="abcd"), mock.patch.object(registry, "_live_workers", return_value={"abcd": {"sessionId": SID}}):
            self.assertTrue(registry.mcp_reload_hint(SID, meta)["allowed"])
            models.record_session(SID, "claude", {})
            self.assertFalse(registry.mcp_reload_hint(SID, meta)["allowed"])

    def test_mcp_first_plain_latest_custom_is_show_only(self):
        self.session(SID, "claude-opus-5-5")
        self.route(SID, "anthropic", "login")
        self.route(SID, "customEndpoint", "login")
        meta = {"entrypoint": "cli", "gateway": "anthropic", "model": "claude-opus-5-5", "resume_cmd": "claude --resume x"}
        with mock.patch.object(registry, "job_short", return_value="abcd"), mock.patch.object(registry, "_live_workers", return_value={"abcd": {"sessionId": SID}}):
            self.assertFalse(registry.mcp_reload_hint(SID, meta)["allowed"])

    def test_mcp_unrecognized_latest_route_is_show_only(self):
        self.session(SID, "claude-opus-5-5")
        self.route(SID, "anthropic", "login")
        self.route(SID, "customEndpoint", "unknown-credential")
        meta = {"entrypoint": "cli", "gateway": "anthropic", "model": "claude-opus-5-5", "resume_cmd": "claude --resume x"}
        with mock.patch.object(registry, "job_short", return_value="abcd"), mock.patch.object(registry, "_live_workers", return_value={"abcd": {"sessionId": SID}}):
            self.assertFalse(registry.mcp_reload_hint(SID, meta)["allowed"])

    def test_mcp_anthropic_model_alias_mix_is_show_only(self):
        self.session(SID, "claude-opus-5-5")
        self.subagent_model("or-high")
        meta = {"entrypoint": "cli", "gateway": "anthropic", "model": "claude-opus-5-5", "resume_cmd": "claude --resume x"}
        with mock.patch.object(models, "_live_pick", return_value=None), mock.patch.object(registry, "job_short", return_value="abcd"), mock.patch.object(registry, "_live_workers", return_value={"abcd": {"sessionId": SID}}):
            self.assertEqual(models.wrapper_for(SID)["source"], "alias")
            self.assertFalse(registry.mcp_reload_hint(SID, meta)["allowed"])

    def test_mcp_base_plain_without_route_still_allowed(self):
        self.session(SID, "claude-opus-5-5")
        meta = {"entrypoint": "cli", "gateway": "anthropic", "model": "claude-opus-5-5", "resume_cmd": "claude --resume x"}
        with mock.patch.object(models, "_live_pick", return_value=None), mock.patch.object(registry, "job_short", return_value="abcd"), mock.patch.object(registry, "_live_workers", return_value={"abcd": {"sessionId": SID}}):
            self.assertTrue(registry.mcp_reload_hint(SID, meta)["allowed"])


class TestResumeRepick(_Resume):
    """Resume-time role re-picks land on the session's record, so every later resume re-applies them."""

    def _repick(self, sid=SID, wrapper=None, roles=None):
        return models.api_session_models({"id": sid, "wrapper": wrapper or self.mix_path,
                                          "roles": roles if roles is not None else {"main": "claude-opus-5-5"}})

    def _mix_bytes(self):
        try:
            with open(config.MIX_FILE, "rb") as f:
                return f.read()
        except OSError:
            return None

    def test_repick_invalid_id_rejected(self):
        self.route(SID)
        before = self._mix_bytes()
        code, out = self._repick(roles={"main": "bad id!"})
        self.assertEqual(code, 400)
        self.assertIn("error", out)
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_unknown_role_rejected(self):
        self.route(SID)
        before = self._mix_bytes()
        code, out = self._repick(roles={"subagent": "claude-opus-5-5"})
        self.assertEqual(code, 400)
        self.assertIn("unknown role", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_role_not_pickable_rejected(self):
        hard = self.wrapper("claude-hard", MIX_TEXT.replace("claude-mix", "claude-hard")
                            .replace("4010", "4012").replace('  claude "$@"', '  claude --model pinned "$@"')
                            + '\nexec claude "$@"\n')
        self.yaml("claude-hard")
        models.discover(refresh=True, wait=True)
        self.route(SID)
        before = self._mix_bytes()
        code, out = self._repick(wrapper=hard, roles={"main": "claude-opus-5-5"})
        self.assertEqual(code, 400)
        self.assertIn("cannot pick", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_persists_and_plain_resume_reuses(self):
        self.route(SID)
        code, out = self._repick(roles={"main": "claude-opus-5-5"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["sid"], SID)
        argv = models.resume_plan(SID)[0]
        self.assertIn("ANTHROPIC_MODEL=claude-opus-5-5", argv)
        self.assertIn("-u", argv)
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL", argv)
        self.assertLess(argv.index("-u"), argv.index("ANTHROPIC_DEFAULT_SONNET_MODEL"))
        self.assertNotIn("ANTHROPIC_DEFAULT_SONNET_MODEL=claude-opus-5-5", argv)

    def test_repick_replaces_record_keeps_cwd_parent_at(self):
        self.route(SID)
        models.record_session(SID, self.mix_path, {"main": "or-high"}, "/tmp/cwd", parent="parent-1")
        before = models.mix_record(SID)
        code, out = self._repick(roles={"implementer": "claude-sonnet-5-5"})
        self.assertEqual(code, 200, out)
        rec = models.mix_record(SID)
        self.assertEqual(rec["wrapper"], self.mix_path)
        self.assertEqual(rec["roles"], {"implementer": "claude-sonnet-5-5"})
        self.assertEqual(rec["cwd"], "/tmp/cwd")
        self.assertEqual(rec["parent"], "parent-1")
        self.assertEqual(rec["at"], before["at"])
        self.assertIsInstance(rec["repicked"], int)

    def test_repick_creates_record_for_unrecorded_session(self):
        self.route(SID)
        self.assertIsNone(models.mix_record(SID))
        code, out = self._repick(roles={"main": "claude-opus-5-5"})
        self.assertEqual(code, 200, out)
        rec = models.mix_record(SID)
        self.assertEqual(rec["wrapper"], self.mix_path)
        self.assertEqual(rec["roles"], {"main": "claude-opus-5-5"})
        self.assertEqual(rec["cwd"], "")
        self.assertNotIn("parent", rec)
        self.assertIsInstance(rec["at"], int)
        self.assertIsInstance(rec["repicked"], int)

    def test_repick_wrapper_change_drops_roles(self):
        other = self.wrapper("claude-mine", MIX_TEXT.replace("claude-mix", "claude-mine").replace("4010", "4011"))
        self.yaml("claude-mine", YAML_TEXT.replace("or-high", "unique-mine"))
        models.discover(refresh=True, wait=True)
        self.route(SID)
        code, _ = self._repick(roles={"main": "claude-opus-5-5"})
        self.assertEqual(code, 200)
        self.assertEqual(models.mix_record(SID)["roles"], {"main": "claude-opus-5-5"})
        argv = models.resume_plan(SID, choice=other)[0]
        self.assertFalse(any(a.startswith("ANTHROPIC_MODEL=") for a in argv))
        self.assertEqual(argv[argv.index("--resume") - 1], other)

    def test_repick_cross_class_refused(self):
        self.route(SID, "anthropic", "login")
        before = self._mix_bytes()
        code, out = self._repick(roles={"main": "claude-opus-5-5"})
        self.assertEqual(code, 400)
        self.assertIn("only on a plain wrapper", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_silent_gateway_refused(self):
        self.route(SID)
        before = self._mix_bytes()
        with mock.patch.object(models, "wrapper_for", return_value={"path": "/x/claude-or", "kind": "or-lib",
                                                                   "silent_gateway": True}):
            code, out = self._repick()
        self.assertEqual(code, 400)
        self.assertIn("guessed", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_orlib_model_guess_refused(self):
        l1 = self.wrapper("claude-or1", OR_TEXT)
        l2 = self.wrapper("claude-or2", OR_TEXT)
        models.discover(refresh=True, wait=True)
        self.session(SID, "openai/gpt-x")
        with mock.patch.object(claude, "route_absence_proven", return_value=False), \
             mock.patch.object(models.gateway, "launcher", return_value=l1):
            info = models.wrapper_for(SID)
            self.assertEqual((info["kind"], info["source"], info["path"]), ("or-lib", "model", l1))
            self.assertEqual(models.repick_kind(info)[0], "")
            code, out = self._repick(wrapper=l2, roles={"main": "or-high"})
        self.assertEqual(code, 400)
        self.assertIn("guessed", out["error"])
        self.assertIsNone(models.mix_record(SID))

    def test_repick_missing_wrapper_refused(self):
        gone = os.path.join(self.bin, "claude-gone")
        self.route(SID)
        models.record_session(SID, gone, {"main": "or-high"})
        before = self._mix_bytes()
        code, out = self._repick(wrapper=self.mix_path)
        self.assertEqual(code, 400)
        self.assertIn("Recreate", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_attach_target_refused(self):
        self.route(SID)
        before = self._mix_bytes()
        with mock.patch.object(claude, "resume_target", return_value={"action": "attach", "sid": SID,
                                                                      "short": "abc123", "why": "live-job"}):
            code, out = self._repick()
        self.assertEqual(code, 409)
        self.assertIn("background job", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_repick_saves_on_retargeted_sid(self):
        job = "job-1234"
        self.route(SID)
        self.route(job)
        with mock.patch.object(claude, "resume_target", return_value={"action": "resume", "sid": job,
                                                                      "short": "", "why": "job-conversation"}):
            code, out = self._repick()
        self.assertEqual(code, 200, out)
        self.assertEqual(out["sid"], job)
        self.assertIsNone(models.mix_record(SID))
        self.assertEqual(models.mix_record(job)["roles"], {"main": "claude-opus-5-5"})

    def test_repick_auggie_id_rejected(self):
        before = self._mix_bytes()
        code, out = self._repick(sid="auggie:au-1")
        self.assertEqual(code, 400)
        self.assertIn("Claude", out["error"])
        self.assertEqual(self._mix_bytes(), before)

    def test_pane_mix_and_resume_cmd_carry_repick(self):
        self.route(SID)
        code, _ = self._repick(roles={"main": "claude-opus-5-5"})
        self.assertEqual(code, 200)
        self.assertEqual(models.pane_mix(SID)["roles"], {"main": "claude-opus-5-5"})
        cmd = registry.resume_cmd(SID, "claude-opus-5-5")
        self.assertIn("ANTHROPIC_MODEL=claude-opus-5-5", cmd)


from tests.test_models import _Launch
from tests.test_cr_routes import _ServerCase, _write_claude, _write_auggie


class TestResumeChoiceTerminal(_Launch):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        self.mine = self.wrapper("claude-mine", MIX_TEXT.replace("claude-mix", "claude-mine").replace("4010", "4011"))
        self.yaml("claude-mine")
        models.discover(refresh=True, wait=True)
        path = os.path.join(config.PROJECTS, "proj", SID + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "api-request-route", "provider": "customEndpoint", "credential": "login"}) + "\n")
        models.record_session(SID, self.mix_path, {"main": "or-high"})

    def resume(self, **extra):
        from bob import term_vt
        with mock.patch.object(term_gate, "place", return_value={"shell": self._tmpdir}), mock.patch.object(term_vt, "_background_target", return_value=""):
            return self._open(dict({"session": SID, "mode": "resume"}, **extra))

    def test_resume_choice_overrides_once_and_writes_nothing(self):
        from bob import term_vt
        with open(config.MIX_FILE, "rb") as f:
            before = os.stat(config.MIX_FILE).st_mtime_ns, f.read()
        (body, code), injected = self.resume(resume_wrapper=self.mine)
        self.assertEqual(code, 200, body)
        self.assertEqual(resume_segment(injected.call_args[0][1]), [self.mine, "--resume", SID])
        self.assertIsNone(term_vt.PTYS["fo1"].fg["mix"])
        with open(config.MIX_FILE, "rb") as f:
            self.assertEqual(before, (os.stat(config.MIX_FILE).st_mtime_ns, f.read()))
        (body, code), injected = self.resume()
        self.assertEqual(code, 200, body)
        self.assertEqual(resume_segment(injected.call_args[0][1]), [self.mix_path, "--resume", SID])
        self.assertEqual(term_vt.PTYS["fo1"].fg["mix"]["wrapper"], self.mix_path)

    def test_resume_route_rejects_non_string_and_argv_text(self):
        for value in (None, 123, ["claude"], "claude --dangerously-skip-permissions", "claude-mix"):
            with self.subTest(value=value):
                (body, code), injected = self.resume(resume_wrapper=value)
                self.assertEqual(code, 400, body)
                injected.assert_not_called()

    def test_resume_wrapper_ignored_outside_resume_mode(self):
        (body, code), injected = self.new(resume_wrapper="not-a-wrapper")
        self.assertEqual(code, 200, body)
        self.assertNotIn("not-a-wrapper", injected.call_args[0][1])

    def test_open_pty_resume_inferred_mix_takes_spawn_gate(self):
        only = [w for w in models._cached() if w["path"] == self.mix_path]
        with mock.patch.object(models, "mix_record", return_value=None), mock.patch.object(models, "discover", return_value=only), mock.patch.object(models, "spawn_gate", wraps=models.spawn_gate) as gate:
            self.assertEqual(models.wrapper_for(SID)["confidence"], "inferred")
            (body, code), _ = self.resume()
        self.assertEqual(code, 200, body)
        gate.assert_called_once_with(self.mix_path, reservation=None)


class TestWrapperRoute(_ServerCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="wrapper-route-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        keys = ("MIX_FILE", "WRAPPER_BIN_DIR", "WRAPPER_CONFIG_ROOT", "MIX_WRAPPER", "MIX_MODELS",
                "MIX_ROLES", "OPENROUTER_LAUNCHER", "OPENROUTER_SLOTS_FILE")
        saved = {k: getattr(config, k) for k in keys}
        self.addCleanup(lambda: [setattr(config, k, v) for k, v in saved.items()])
        config.MIX_FILE = os.path.join(self.tmp, "mix.json")
        config.WRAPPER_BIN_DIR = os.path.join(self.tmp, "bin")
        config.WRAPPER_CONFIG_ROOT = os.path.join(self.tmp, "cfg")
        os.makedirs(config.WRAPPER_BIN_DIR)
        os.makedirs(config.WRAPPER_CONFIG_ROOT)
        config.MIX_WRAPPER = config.MIX_MODELS = config.MIX_ROLES = ""
        config.OPENROUTER_LAUNCHER = config.OPENROUTER_SLOTS_FILE = ""
        path0 = os.environ.get("PATH", "")
        self.addCleanup(lambda: os.environ.__setitem__("PATH", path0))
        os.environ["PATH"] = config.WRAPPER_BIN_DIR + os.pathsep + "/usr/bin" + os.pathsep + "/bin"
        self.addCleanup(models._reset_scan)
        models._reset_scan()

    def wrapper(self, name, text):
        p = os.path.join(config.WRAPPER_BIN_DIR, name)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, 0o755)
        return p

    def yaml(self, name, text=YAML_TEXT):
        d = os.path.join(config.WRAPPER_CONFIG_ROOT, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "litellm.yaml"), "w") as f:
            f.write(text)

    def _mix_session(self):
        path = self.wrapper("claude-mix", MIX_TEXT)
        self.yaml("claude-mix")
        models.discover(refresh=True, wait=True)
        sp = _write_claude(SID)
        with open(sp, "a") as f:
            f.write(json.dumps({"type": "api-request-route", "provider": "customEndpoint",
                                "credential": "login"}) + "\n")
        return path

    def _post_raw(self, path, payload, headers=None):
        body = json.dumps(payload)
        h = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, body=body, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw)

    def test_meta_wrapper_null_for_auggie(self):
        _write_auggie("au-1", "Auggie test")
        status, data = self._get_json("/api/session?id=auggie:au-1")
        self.assertEqual(status, 200)
        self.assertIn("wrapper", data["meta"])
        self.assertIsNone(data["meta"]["wrapper"])

    def test_session_wrapper_route(self):
        from bob import server
        path = _write_claude(SID)
        with open(path, "a") as f:
            f.write(json.dumps({"type": "api-request-route", "provider": "anthropic", "credential": "login"}) + "\n")
        status, result = self._get_json("/api/session/wrapper?id=" + SID)
        self.assertEqual(status, 200)
        self.assertEqual(result["choices"][0]["path"], "claude")
        self.assertEqual(result["wrapper"], self._get_json("/api/session?id=" + SID)[1]["meta"]["wrapper"])
        self.assertNotIn("/api/session/wrapper", server._RO_GET_ALLOW)
        self.assertIsNone(self._get_json("/api/session/wrapper?id=auggie:unknown")[1]["wrapper"])

    def test_session_wrapper_carries_blocked_defaults_and_pending(self):
        from bob import accounts
        self._mix_session()
        with mock.patch.object(accounts, "openrouter_listed", return_value=([], False, False)):
            status, cold = self._get_json("/api/session/wrapper?id=" + SID)
        self.assertEqual(status, 200)
        self.assertEqual(cold["default_blocked"], {})
        self.assertIs(cold["defaults_pending"], True)
        with mock.patch.object(accounts, "openrouter_listed", return_value=([], True, True)):
            status, warm = self._get_json("/api/session/wrapper?id=" + SID)
        self.assertEqual(status, 200)
        self.assertEqual(set(warm["default_blocked"]), {"implementer"})
        self.assertIn("wrapper default is not on your OpenRouter key", warm["default_blocked"]["implementer"])
        self.assertIs(warm["defaults_pending"], False)
        self.assertEqual(cold["default_fallbacks"], {})
        self.assertEqual(warm["default_fallbacks"], {"implementer": {"from": "or-high", "to": None, "tier_unknown": False}})
        with mock.patch.object(claude, "resume_target", return_value={"action": "attach", "sid": SID, "short": "ab12", "why": "x"}):
            attach = self._get_json("/api/session/wrapper?id=" + SID)[1]
        self.assertEqual((attach["default_blocked"], attach["default_fallbacks"]), ({}, {}))

    def test_gateway_guess_signals_no_picker(self):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, "gateway")
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexec claude \"$@\"\n")
        os.chmod(p, 0o755)
        path = _write_claude(SID)
        with open(path, "a") as f:
            f.write(json.dumps({"type": "assistant", "message": {"model": "openai/gpt-x", "content": []}}) + "\n")
        with mock.patch.object(config, "OPENROUTER_LAUNCHER", p), mock.patch.object(models, "discover", return_value=[]):
            status, result = self._get_json("/api/session/wrapper?id=" + SID)
            self.assertEqual(status, 200)
            self.assertTrue(result["silent_gateway"])
            self.assertEqual(result["wrapper"]["path"], p)
            self.assertEqual(models.resume_plan(SID)[0], routed_resume(p))

    def test_session_wrapper_get_has_record_and_models_kind(self):
        path = self._mix_session()
        models.record_session(SID, path, {"main": "or-high"}, "/tmp")
        status, result = self._get_json("/api/session/wrapper?id=" + SID)
        self.assertEqual(status, 200)
        self.assertEqual(result["record"]["wrapper"], path)
        self.assertEqual(result["record"]["roles"], {"main": "or-high"})
        self.assertEqual(result["models_kind"], "mix")
        self.assertIn("uncached", result["models_note"])

    def test_session_wrapper_get_uses_retargeted_sid(self):
        path = self._mix_session()
        job = "job-1234"
        models.record_session(job, path, {"main": "or-high"}, "/tmp")
        with mock.patch.object(claude, "resume_target", return_value={"action": "resume", "sid": job,
                                                                      "short": "", "why": "job-conversation"}):
            status, result = self._get_json("/api/session/wrapper?id=" + SID)
        self.assertEqual(status, 200)
        self.assertEqual(result["record"]["wrapper"], path)
        self.assertEqual(result["record"]["roles"], {"main": "or-high"})
        # moved-from: the requested id has no transcript; the target does, so models_kind is resolvable.
        old = "cccccccc-1111-2222-3333-444444444444"
        old_path = _write_claude(old)
        with open(old_path, "a") as f:
            f.write(json.dumps({"type": "api-request-route", "provider": "customEndpoint",
                                "credential": "login"}) + "\n")
        with mock.patch.object(claude, "resume_target", return_value={"action": "resume", "sid": old,
                                                                      "short": "", "why": "moved-from"}):
            status, result = self._get_json("/api/session/wrapper?id=dddddddd-1111-2222-3333-444444444444")
        self.assertEqual(status, 200)
        self.assertEqual(result["models_kind"], "mix")

    def test_session_models_route_saves_and_guards(self):
        from bob import server as srv
        path = self._mix_session()
        body = {"id": SID, "wrapper": path, "roles": {"main": "claude-opus-5-5"}}
        status, out = self._post("/api/session/models", body)
        self.assertEqual(status, 200, out)
        self.assertEqual(out["sid"], SID)
        self.assertIs(out["live_pane"], False)
        self.assertEqual(models.mix_record(SID)["roles"], {"main": "claude-opus-5-5"})
        with open(config.MIX_FILE, "rb") as f:
            saved = f.read()
        status, _ = self._post_raw("/api/session/models", body, {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        with mock.patch.object(config, "TERMINAL", False):
            status, _ = self._post("/api/session/models", body)
        self.assertEqual(status, 403)
        with mock.patch.object(config, "resolve_tunnel_readonly", lambda _o: True):
            status, out = self._post_raw("/api/session/models", body, {"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(status, 403)
        self.assertEqual(out, srv._RO_BODY)
        with open(config.MIX_FILE, "rb") as f:
            self.assertEqual(f.read(), saved)

    def test_heading_wrapper_chip_and_resume_picker(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("id=hwrap", page)
        self.assertIn("resumeChoice", page)
        self.assertIn("mixresumewrap", page)
        self.assertIn("resume_wrapper", page)
        self.assertIn("/api/session/models", page)
        self.assertIn("mixresume-models", page)
        web = os.path.join(os.path.dirname(models.__file__), "web")
        for name in ("app.js", "ext_vt.js", "ext_launch.js", "ext_cr_term.js", "ext_cr_boot.js"):
            with open(os.path.join(web, name), encoding="utf8") as f:
                source = f.read()
            with self.subTest(file=name):
                self.assertIn("resumeChoice", source)
                self.assertIn("resume_wrapper", source)
        with open(os.path.join(web, "ext_models.js"), encoding="utf8") as f:
            source = f.read()
        self.assertNotIn("location.hostname", source)
        compare = source.index("shown !== w.path")
        self.assertLess(compare, source.index("if (!force && w.confidence === 'exact'", compare))
        self.assertIn("chip.dataset.sessionId === sid", source)
        self.assertIn(".wrapchip[hidden]{display:none!important}", page)


class TestShownCommandStartsNothing(_Resume):
    def test_detail_resume_cmd_starts_no_proxy_check(self):
        self.route(SID)
        models.record_session(SID, self.mix_path, {"implementer": "or-high"})
        with mock.patch.object(models, "_check_start_locked", return_value=None) as started:
            self.assertIn(self.mix_path, registry.resume_cmd(SID, None))
            self.assertIn(self.mix_path, registry.resume_cmd(SID, None, info=models.wrapper_for(SID)))
        started.assert_not_called()

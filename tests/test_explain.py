"""Explain's owner-only HTTP contract and one-shot CLI, with no model calls."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bob import config, gateway, models, server, update
from bob.store import _save_json
from tests.test_tunnel import _ServerCase, _get, _post

ROUTE = "/api/session/explain"
HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
OR_MODEL = "example/text-model"
CLAUDE = "/fixture/bin/claude"
SCRIPT = "printf '%s\\n' 'fixture'\n# preserve this line\r\n"
CRED = "owner:fixture"


class ExplainTests(_ServerCase):
    def setUp(self):
        super().setUp()
        from bob import explain
        self.explain = explain
        self.patch(explain, "_results", {})
        self.patch(explain, "_completed", set())
        self.patch(explain, "_starts", explain.deque())
        self.patch(config, "EXPLAIN_WRAPPER", "")
        self.patch(config, "EXPLAIN_MODEL", "")
        self.patch(models, "cli_catalog", lambda: {"latest": {"haiku": HAIKU}})
        self.patch(models, "_cached", lambda: [])
        self.patch(models, "catalog", lambda _: [
            {"id": HAIKU, "provider": gateway.ANTHROPIC},
            {"id": SONNET, "provider": gateway.ANTHROPIC},
            {"id": OR_MODEL, "provider": gateway.OPENROUTER},
        ])
        self.patch(models, "model_health", lambda _: {})
        self.patch(explain, "_agent_spec", mock.Mock(return_value={"path": CLAUDE}))
        self.patch(gateway, "or_launcher", lambda: ("", "unconfigured"))
        self.provider = SimpleNamespace(
            pending_call=mock.Mock(return_value={"id": "toolu_fixture", "tool": "Bash", "cmd": SCRIPT,
                                                 "desc": "Print fixture text", "said": "Fixture assistant text"}),
            parse=mock.Mock(return_value={"meta": {"cwd": "/fixture/project"}}),
        )
        self.patch(explain, "provider_for", lambda _: self.provider)
        self.runner = mock.Mock(side_effect=AssertionError("a test must install a fake CLI result"))
        self.patch(explain, "_run", self.runner)

    def patch(self, module, name, value):
        p = mock.patch.object(module, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def get_target(self, **kwargs):
        status, raw, _ = _get(self.port, ROUTE + "/target", **kwargs)
        return status, json.loads(raw)

    def post(self, fp, call="toolu_fixture", *, poll=False, cred=None, headers=None, **extra):
        status, raw, _ = _post(self.port, ROUTE, dict(session="s1", call=call, fp=fp, poll=poll, **extra),
                               cred=cred, headers=headers)
        return status, json.loads(raw)

    def finish(self, fp):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            status, reply = self.post(fp, poll=True)
            if reply.get("state") != "loading":
                self.assertEqual(status, 200, reply)
                return reply
            time.sleep(.005)
        self.fail("fake Explain runner did not finish")

    def success(self, text="It prints fixture text."):
        self.runner.side_effect = lambda *_a, **_k: (0, json.dumps({"result": text}).encode(), b"")

    def entry(self, kind, *, pickable=("main",), aliases=()):
        entry = {"kind": kind, "name": "fixture-wrapper", "path": "/fixture/bin/fixture-wrapper",
                 "pickable": pickable, "aliases": aliases}
        config.EXPLAIN_WRAPPER = entry["name"]
        self.patch(models, "_cached", lambda: [entry])
        self.patch(models, "wrapper_entry", mock.Mock(return_value=entry))
        self.patch(models, "_or_enabled", lambda: True)
        return entry

    def test_default_argv_env_and_stdin(self):  # T12
        self.success()
        status, target = self.get_target()
        self.assertEqual(status, 200)
        self.assertEqual(target["recipient"], "Anthropic")
        self.assertNotIn(CLAUDE, json.dumps(target))
        with mock.patch.dict(os.environ, {"ANTHROPIC_MODEL": "fixture-env-model",
                                          "ANTHROPIC_DEFAULT_HAIKU_MODEL": "fixture-env-haiku",
                                          "OPENROUTER_API_KEY": "fixture-env-key", "OR_KEY_CMD": "fixture-cmd",
                                          "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_USE_VERTEX": "1",
                                          "CLAUDE_CODE_USE_FOUNDRY": "1", "CLAUDE_WRAPPER_PORT": "9999",
                                          "OR_BASE_URL": "https://fixture.invalid", "BASH_ENV": "/fixture/env"}):
            self.assertEqual(self.post(target["fp"])[0], 202)
            self.assertEqual(self.finish(target["fp"])["state"], "done")
        args, kwargs = self.runner.call_args
        self.assertEqual(args, (models.env_prefix({"main": HAIKU}, "plain", plain=True) + [
            CLAUDE, "-p", "--tools", "", "--safe-mode", "--strict-mcp-config", "--setting-sources", "",
            "--disallowedTools", "mcp__*", "--no-session-persistence", "--output-format", "json", "--effort", "low",
            "--max-budget-usd", "0.25",
            "--system-prompt", self.explain._SYSTEM_PROMPT,
        ], 60))
        self.assertNotIn(SCRIPT, "\n".join(args[0]))
        self.assertIn(SCRIPT.encode(), kwargs["stdin"])
        self.assertIn(b"/fixture/project", kwargs["stdin"])
        self.assertIn(b"Fixture assistant text", kwargs["stdin"])
        self.assertNotIn("OR_KEY_CMD", "\n".join(args[0]))
        self.assertFalse(any(k.startswith("ANTHROPIC_") or k in {"OR_KEY_CMD", "OPENROUTER_API_KEY"}
                             for k in kwargs["env"]))
        self.assertFalse({"CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
                          "CLAUDE_WRAPPER_PORT", "OR_BASE_URL", "BASH_ENV"} & kwargs["env"].keys())
        self.assertEqual(kwargs["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "2048")
        self.assertEqual(kwargs["cwd"], os.path.expanduser("~"))

    @unittest.skipUnless(os.name == "posix", "Explain requires POSIX")
    def test_plain_claude_can_find_login_without_inheriting_user(self):
        import pwd

        actual_user = pwd.getpwuid(os.getuid()).pw_name
        fp = self.get_target()[1]["fp"]

        def run(*_args, env, **_kwargs):
            if env.get("USER") != actual_user:
                return (1, json.dumps({"is_error": True,
                                       "result": "Not logged in · Please run /login"}).encode(), b"")
            return 0, b'{"result":"It prints fixture text."}', b""

        self.runner.side_effect = run
        with mock.patch.dict(os.environ, {"USER": "fixture-override"}):
            self.assertEqual(self.post(fp)[0], 202)
            self.assertEqual(self.finish(fp)["state"], "done")
        self.runner.assert_called_once()
        self.assertEqual(self.runner.call_args.kwargs["env"]["USER"], actual_user)

    def test_login_failure_reports_exit_and_known_json_diagnostic(self):
        self.runner.side_effect = lambda *_a, **_k: (
            1, json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}).encode(), b"")
        fp = self.get_target()[1]["fp"]
        self.assertEqual(self.post(fp)[0], 202)
        self.assertEqual(self.finish(fp), {"state": "error", "error":
                         "Claude CLI exited with code 1: Not logged in · Please run /login"})

    def test_failure_keeps_only_safe_stderr_excerpt_and_exit_code(self):
        self.runner.side_effect = lambda *_a, **_k: (
            2, b"", b"error: unknown option 'fixture-key'\n" + SCRIPT.encode())
        fp = self.get_target()[1]["fp"]
        self.assertEqual(self.post(fp)[0], 202)
        self.assertEqual(self.finish(fp), {"state": "error", "error":
                         "Claude CLI exited with code 2: error: unknown option"})

    def test_denies_mcp_tools(self):
        self.success()
        fp = self.get_target()[1]["fp"]
        self.assertEqual(self.post(fp)[0], 202)
        self.assertEqual(self.finish(fp)["state"], "done")
        argv = self.runner.call_args.args[0]
        self.assertIn("--disallowedTools", argv)
        self.assertEqual(argv[argv.index("--disallowedTools") + 1], "mcp__*")

    def test_explain_is_unavailable_on_non_posix(self):  # A7
        fp = self.get_target()[1]["fp"]
        with mock.patch.object(self.explain, "os", SimpleNamespace(name="nt", path=os.path, sep=os.sep)):
            status, target = self.get_target()
            self.assertEqual(status, 200)
            self.assertFalse(target["ok"])
            self.assertIn("POSIX", target["error"])
            self.assertEqual(self.post(fp), (409, {"error": target["error"]}))
        self.provider.pending_call.assert_not_called()
        self.runner.assert_not_called()

    def test_loading_done_and_cached(self):  # T13
        self.success("It prints text.\x00" + "x" * 800)
        _, target = self.get_target()
        fp = target["fp"]
        self.assertEqual(self.post(fp), (202, {"state": "loading"}))
        done = self.finish(fp)
        self.assertEqual((done["state"], len(done["text"])), ("done", 700))
        self.assertNotIn("\x00", done["text"])
        self.provider.pending_call.return_value = None
        self.assertEqual(self.post(fp), (200, done))
        self.assertEqual(self.post(fp, poll=True), (200, done))
        self.runner.assert_called_once()

    def test_nested_call_without_description(self):  # T13b
        self.success()
        self.provider.pending_call.return_value.update(agent="nested agent", desc="")
        fp = self.get_target()[1]["fp"]
        self.assertEqual(self.post(fp)[0], 202)
        self.assertEqual(self.finish(fp)["text"], "It prints fixture text.")
        self.runner.assert_called_once()
        self.assertEqual(self.runner.call_args.kwargs["stdin"].count(SCRIPT.encode()), 1)

    def test_failures_and_retry_hold(self):  # T14
        fp = self.get_target()[1]["fp"]
        self.assertNotEqual(self.post(fp, poll=True)[1].get("state"), "loading")
        self.runner.assert_not_called()
        for result in ((None, b"", b"timeout"), (1, b"", b"fixture-secret"),
                       (0, b'{"is_error":true,"result":"fixture-secret"}', b""),
                       (0, b"not json", b""), (0, b'{"result":" "}', b"")):
            with self.subTest(result=result):
                self.runner.side_effect = lambda *_a, **_k: result
                clock = self.patch(self.explain, "_now", mock.Mock(return_value=time.monotonic()))
                self.assertEqual(self.post(fp)[0], 202)
                done = self.finish(fp)
                self.assertEqual(done["state"], "error")
                self.assertNotIn("fixture-secret", json.dumps(done))
                count = self.runner.call_count
                self.assertEqual(self.post(fp), (200, done))
                self.assertEqual(self.runner.call_count, count)
                clock.return_value += 11
                # Move this failure's timestamp back before the next subtest's clock.
                self.success()
                self.assertEqual(self.post(fp)[0], 202)
                self.assertEqual(self.finish(fp)["state"], "done")
                self.explain._results.clear()
                self.explain._completed.clear()

    def test_owner_only_and_ignores_request_script_and_argv(self):  # T15, T15b
        config.AUTH = CRED
        fp = self.get_target(cred=CRED)[1]["fp"]
        foreign = {"Host": "foreign.invalid"}
        handler = SimpleNamespace(headers=foreign, client_address=("127.0.0.1", 0))
        self.assertTrue(server._local_caller(handler)[0])
        for hdr in (foreign, {"X-Forwarded-For": "192.0.2.1"}, {"Origin": "https://foreign.invalid"}):
            with self.subTest(headers=hdr):
                self.assertEqual(self.get_target(cred=CRED, headers=hdr)[0], 403)
                self.assertEqual(self.post(fp, cred=CRED, headers=hdr)[0], 403)
        handler.client_address = ("192.0.2.1", 0)
        handler._json = mock.Mock()
        self.explain._route(handler, None, {"session": "s1", "call": "toolu_fixture", "fp": fp})
        self.explain._target_route(handler, None)
        self.assertEqual([c.args[1] for c in handler._json.call_args_list], [403, 403])
        self.provider.pending_call.return_value = None
        self.assertEqual(self.post(fp, cred=CRED), (409, {"error": "This command is no longer waiting."}))
        self.runner.assert_not_called()
        self.provider.pending_call.return_value = {"tool": "Bash", "cmd": SCRIPT}
        self.success()
        self.assertEqual(self.post(fp, cred=CRED, script="ignore-me", model="ignore-me", wrapper="ignore-me",
                                   argv=["ignore-me"])[0], 202)
        config.AUTH = ""
        self.assertEqual(self.finish(fp)["state"], "done")
        self.assertNotIn("ignore-me", repr(self.runner.call_args))

    def test_remote_refused_with_and_without_readonly(self):  # RR2
        config.AUTH = CRED
        for readonly in (False, True):
            with self.subTest(readonly=readonly):
                _save_json(config.CONFIG_FILE, {"TUNNEL_READONLY": readonly})
                st, ans = self.post("0" * 16, cred=CRED, headers={"CF-Connecting-IP": "192.0.2.1"})
                self.assertEqual(st, 403, ans)
                self.assertEqual(set(ans), {"error", "readonly"} if readonly else {"error"})
        self.provider.pending_call.assert_not_called()
        self.runner.assert_not_called()

    def test_concurrent_and_rate_limits(self):  # T16
        started, release = threading.Event(), threading.Event()
        def fake(*_a, **_k):
            started.set()
            release.wait(3)
            return 0, b'{"result":"fixture"}', b""
        self.runner.side_effect = fake
        fp = self.get_target()[1]["fp"]
        self.assertEqual(self.post(fp)[0], 202)
        try:
            self.assertTrue(started.wait(3))
            self.assertEqual(self.post(fp, "toolu_second"), (429, {"error":
                "Another explanation is running. Try again in a moment."}))
        finally:
            release.set()
        self.finish(fp)
        self.explain._starts.extend([time.monotonic()] * 29)
        self.assertEqual(self.post(fp, "toolu_third")[0], 429)
        self.runner.assert_called_once()

    def test_openrouter_wrapper(self):  # T19
        entry = self.entry("or-lib")
        config.EXPLAIN_MODEL = OR_MODEL
        key = "fake-saved-key-never-in-argv"
        _save_json(config.CONFIG_FILE, {"OPENROUTER_API_KEY": key})
        self.success()
        target = self.get_target()[1]
        self.assertEqual(target["recipient"], "OpenRouter")
        self.assertEqual(self.post(target["fp"])[0], 202)
        self.finish(target["fp"])
        args, kwargs = self.runner.call_args
        prefix = models.env_prefix({"main": OR_MODEL}, "or-lib")
        self.assertEqual(args[0][:len(prefix) + 1], prefix + [entry["path"]])
        self.assertIn("OR_START_MODEL=" + OR_MODEL, prefix)
        self.assertIn("OPENROUTER_API_KEY", prefix)
        self.assertTrue(any(s.startswith("OR_KEY_CMD=") for s in prefix))
        self.assertNotIn("--effort", args[0])
        self.assertNotIn(key, repr((args, kwargs["env"])))

    def mix_fixture(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        name, port = "claude-fixture", 4060
        wrapper, cd = root / "bin" / name, root / name
        wrapper.parent.mkdir()
        cd.mkdir()
        wrapper.write_text(models._render_wrapper(name, port, "fixture-key-command"))
        wrapper.chmod(0o700)
        (cd / "litellm.yaml").write_text(
            f"model_list:\n  - model_name: {HAIKU}\n    litellm_params: {{ model: anthropic/{HAIKU} }}\n"
            f"  - model_name: {OR_MODEL}\n    litellm_params: {{ model: anthropic/{OR_MODEL}, "
            "api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }\n"
            '  - model_name: "anthropic/*"\n    litellm_params: { model: "anthropic/*" }\n')
        (cd / "hooks.py").write_text("# fixture callback\n")
        pid = cd / "litellm.pid"
        pid.write_text("1234\n")
        built = time.time()
        for name, offset in (("litellm.yaml", -1), ("hooks.py", -1), ("litellm.pid", 0)):
            os.utime(cd / name, (built + offset, built + offset))
        self.patch(config, "WRAPPER_CONFIG_ROOT", str(root))
        self.patch(models, "_cached", lambda: [models.wrapper_entry(str(wrapper))])
        self.patch(models, "_or_enabled", lambda: True)
        config.EXPLAIN_WRAPPER, config.EXPLAIN_MODEL = str(wrapper), HAIKU
        ps = self.patch(models, "proxy_status", mock.Mock(side_effect=lambda _: {
            "running": True, "started_at": pid.stat().st_mtime, "aliases_pending": False}))
        live = self.patch(models, "proxy_check_result", mock.Mock(side_effect=lambda _e, _wait: {
            "state": "ok", "ids": {HAIKU, OR_MODEL}, "started_at": pid.stat().st_mtime}))
        settings = self.patch(models, "gateway_settings_path", mock.Mock(return_value="/fixture/gateway.json"))
        return wrapper, cd, ps, live, settings

    def test_mix_routes_and_refuses_inactive_or_unverified_proxy(self):  # T20 and A3
        wrapper, _, ps, spy, _ = self.mix_fixture()
        self.success()
        for mid, destination in ((HAIKU, "Anthropic"), (OR_MODEL, "OpenRouter")):
            config.EXPLAIN_MODEL = mid
            target = self.get_target()[1]
            self.assertEqual(target["recipient"], destination + " via the claude-fixture proxy")
            self.assertEqual(self.post(target["fp"])[0], 202)
            self.assertEqual(self.finish(target["fp"])["state"], "done")
            argv = self.runner.call_args.args[0]
            self.assertIn("ANTHROPIC_MODEL=" + mid, argv)
            self.assertIn(CLAUDE, argv)
            self.assertNotIn(str(wrapper), argv)
            self.assertEqual(argv[argv.index("--settings") + 1], "/fixture/gateway.json")
            self.assertNotIn("OR_KEY_CMD", repr(self.runner.call_args))
        previous_fp = target["fp"]
        self.assertTrue(spy.call_count)
        self.assertTrue(all(c.args[1] == 0 for c in spy.call_args_list))
        ps.side_effect = None
        for value in (None, {"running": False}, {"running": True, "started_at": 0},
                      {"running": True, "started_at": 1, "aliases_pending": True}):
            with self.subTest(proxy=value):
                ps.return_value = value
                target = self.get_target()[1]
                self.assertFalse(target["ok"])
                self.assertIn("Restart proxy in Config → Models", target["error"])
                st, refusal = self.post(previous_fp, "toolu_new_request")
                self.assertEqual(st, 409)
                self.assertEqual(refusal["error"], target["error"])
                self.assertEqual(self.runner.call_count, 2)

    def test_mix_refuses_alternate_port(self):  # A3
        self.mix_fixture()
        fp = self.get_target()[1]["fp"]
        with mock.patch.dict(os.environ, {"CLAUDE_WRAPPER_PORT": "9999"}):
            status, response = self.post(fp)
        self.assertEqual(status, 409)
        self.assertIn("port", response["error"])
        self.runner.assert_not_called()

    def test_mix_refuses_newer_callback(self):  # A3
        _, cd, _, _, _ = self.mix_fixture()
        fp = self.get_target()[1]["fp"]
        newer = (cd / "litellm.pid").stat().st_mtime + 1
        os.utime(cd / "hooks.py", (newer, newer))
        status, response = self.post(fp)
        self.assertEqual(status, 409)
        self.assertIn("callback", response["error"])
        self.runner.assert_not_called()

    def test_mix_refuses_generation_change_before_send(self):  # A3
        _, cd, _, _, _ = self.mix_fixture()
        fp = self.get_target()[1]["fp"]
        call = self.provider.pending_call.return_value

        def replace_proxy(*_):
            pid = cd / "litellm.pid"
            newer = pid.stat().st_mtime + 1
            os.utime(pid, (newer, newer))
            return call

        self.provider.pending_call.side_effect = replace_proxy
        self.assertEqual(self.post(fp)[0], 202)
        reply = self.finish(fp)
        self.assertEqual(reply["state"], "error")
        self.assertIn("changed", reply["error"])
        self.runner.assert_not_called()

    def test_mix_refuses_missing_settings(self):  # A3
        _, _, _, _, settings = self.mix_fixture()
        fp = self.get_target()[1]["fp"]
        settings.return_value = None
        self.assertEqual(self.post(fp)[0], 202)
        reply = self.finish(fp)
        self.assertEqual(reply["state"], "error")
        self.assertIn("settings", reply["error"])
        self.runner.assert_not_called()

    def test_mix_refuses_unverified_model_route(self):  # A3
        _, _, _, live, _ = self.mix_fixture()
        fp = self.get_target()[1]["fp"]
        live.side_effect = None
        live.return_value = None
        status, response = self.post(fp)
        self.assertEqual(status, 409)
        self.assertIn("verify", response["error"])
        self.runner.assert_not_called()

    def test_missing_blank_fixed_hard_and_unservable(self):  # T21
        self.explain._agent_spec.side_effect = AssertionError("must never fall back to plain")
        config.EXPLAIN_WRAPPER = "/fixture/bin/gone"
        self.assertIn("wrapper gone is gone", self.get_target()[1]["error"])
        self.entry("or-lib")
        self.assertIn("Choose a model", self.get_target()[1]["error"])
        config.EXPLAIN_MODEL = OR_MODEL
        self.entry("fixed")
        self.assertIn("can't run a chosen model", self.get_target()[1]["error"])
        self.entry("mix", pickable=())
        self.assertIn("can't run a chosen model", self.get_target()[1]["error"])
        self.entry("or-lib")
        with mock.patch.object(models, "_or_enabled", return_value=False):
            self.assertIn("OpenRouter is off", self.get_target()[1]["error"])
        config.EXPLAIN_MODEL = "example/unavailable-model"
        self.assertIn("not available", self.get_target()[1]["error"])
        self.runner.assert_not_called()

    def test_fingerprint_change_requires_new_target(self):  # T22
        self.success()
        old = self.get_target()[1]["fp"]
        self.assertEqual(self.post(old)[0], 202)
        old_done = self.finish(old)
        config.EXPLAIN_MODEL = SONNET
        new = self.get_target()[1]["fp"]
        self.assertNotEqual(new, old)
        self.assertEqual(self.post(old), (409, {"error": "The Explain model changed. Check the button and try again."}))
        self.runner.assert_called_once()
        self.assertEqual(self.post(new)[0], 202)
        self.assertNotEqual(old_done["model"], self.finish(new)["model"])
        self.assertEqual(self.post(old, poll=True), (200, old_done))
        self.assertEqual(self.runner.call_count, 2)

    def test_same_source_fallback_is_reported(self):  # T23
        self.success()
        fp = self.get_target()[1]["fp"]
        fallback = SimpleNamespace(blocking=False, roles={"main": SONNET}, rows=[])
        with mock.patch.object(models, "resolve_roles", return_value=fallback):
            self.assertEqual(self.get_target()[1]["fp"], fp)
            self.assertEqual(self.post(fp)[0], 202)
            result = self.finish(fp)
        self.assertIn("ANTHROPIC_MODEL=" + SONNET, self.runner.call_args.args[0])
        self.assertEqual(result["model"], models.display_label(SONNET, "claude"))
        self.assertIn(result["model"], result.get("notice", ""))


class ExplainConfigTests(_ServerCase):
    def test_model_config_owner_only(self):  # T24
        self.addCleanup(config.apply_overrides, {})
        for raw, valid in (("", True), (OR_MODEL, True), ([], False), ("a" * 201, False),
                           ("a b", False), ("a\n", False)):
            self.assertIs(config._v_model_id(raw)[0], valid)
        config.AUTH = CRED
        foreign = {"Host": "foreign.invalid"}
        values = {"EXPLAIN_WRAPPER": "/fixture/bin/wrapper", "EXPLAIN_MODEL": HAIKU}
        for key, value in values.items():
            payload = {"key": key, "value": value}
            self.assertEqual(_post(self.port, "/api/config", payload, CRED)[0], 200)
            self.assertEqual(_post(self.port, "/api/config", payload, CRED, foreign)[0], 403)
        for path in ("/api/config", "/api/help/state"):
            st, raw, _ = _get(self.port, path, CRED, foreign)
            self.assertEqual(st, 200)
            body = json.loads(raw)
            cfg = body.get("cfg", body)
            for key in values:
                self.assertEqual(cfg[key]["value"], "")
                self.assertIs(cfg[key]["overridden"], False)
        cfg = json.loads(_get(self.port, "/api/config", CRED)[1])
        self.assertEqual({key: cfg[key]["value"] for key in values}, values)


class ExplainHelpersTests(unittest.TestCase):
    @unittest.skipUnless(os.path.isfile("/bin/cat"), "/bin/cat is unavailable")
    def test_run_accepts_stdin_and_default_stays_closed(self):  # T17
        self.assertEqual(update._run(["/bin/cat"], 5, stdin=b"x"), (0, b"x", b""))
        self.assertEqual(update._run(["/bin/cat"], 5), (0, b"", b""))

    def test_wrapper_lookup_keeps_default_and_accepts_explicit_value(self):  # T25
        path = "/fixture/bin/claude-mix"
        wrappers = [{"path": path, "name": "claude-mix"}]
        for configured, want in ((path, path), ("claude-mix", path), ("claude", "claude"), ("gone", "")):
            with mock.patch.object(config, "MIX_WRAPPER", configured):
                self.assertEqual(models.default_wrapper(wrappers), want)
                self.assertEqual(models.default_wrapper(wrappers, raw="claude-mix"), path)

    def test_openrouter_alias_host_is_label_bounded(self):
        hosts = {"openrouter.ai": "openrouter", "us.openrouter.ai": "openrouter",
                 "evil-openrouter.ai": None, "openrouter.ai.evil.com": None}
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "litellm.yaml")
            path.write_text("model_list:\n" + "".join(
                "  - model_name: alias-%d\n    litellm_params:\n      model: anthropic/fixture\n"
                "      api_base: https://%s/api\n" % (i, host) for i, host in enumerate(hosts)))
            rows, _ = models._parse_aliases(path)
        self.assertEqual([r["route"] for r in rows], list(hosts.values()))
        self.assertEqual([r["provider"] for r in rows], [gateway.OPENROUTER] * 2 + [gateway.ANTHROPIC] * 2)


class ExplainFallbackTests(ExplainTests):

    def test_explain_target_names_gateway_fallback_on_same_recipient(self):
        spare = "claude-haiku-5-4"
        self.patch(models, "cli_catalog", lambda: {"latest": {"haiku": HAIKU}, "gateway": {"haiku": spare}, "rows": []})
        self.patch(models, "catalog", lambda _: [{"id": HAIKU, "provider": gateway.ANTHROPIC},
                                                 {"id": spare, "provider": gateway.ANTHROPIC}])
        healthy = self.get_target()[1]
        bad = {(models.PLAIN, HAIKU): {"state": "unroutable", "cls": "not_found", "bad": 2, "at": 0, "via": "apierr"}}
        self.patch(models, "model_health", lambda *_a: bad)
        target = self.get_target()[1]
        self.assertEqual((target["recipient"], target["fp"]), (healthy["recipient"], healthy["fp"]), target)
        self.assertEqual(target["label"], models.display_label(spare, "claude"))



for _name in [n for n in dir(ExplainTests) if n.startswith("test_")]:
    setattr(ExplainFallbackTests, _name, None)            # only its own test, on the inherited fixture

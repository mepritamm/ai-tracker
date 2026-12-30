"""bob CLI: serve the dashboard, or run the self-check."""
import json
import os
import sys

from . import __version__, config
from . import folder_rename
from . import rename_sweep
from .server import run, _port_busy
from .pending import cli_main
from .store import secure_config_file
from .util import stamp_streams
from .schedule import svc_install, svc_uninstall, svc_status, svc_baked, svc_spawn_deferred, svc_log_path

HELP = """bob — live dashboard for AI coding sessions (Claude Code, Auggie, …).

Usage: bob [--serve | --selfcheck | --version | --help]
       --serve   install as a background service on 8790 (or the next free port; the port stays locked), then return;
                 runs in the foreground instead in a worktree / off macOS
       bob [--install-service | --reinstall-service | --uninstall-service | --service-status]   (macOS LaunchAgent)
       bob --pending [--dry-run] [--json] [--if-due] [--install-scheduler] [--uninstall-scheduler] [--scheduler-status]
       bob --migrate-state   move app state from the pre-rename package dir into bob/ (never overwrites),
                             then re-bake every Bob-created wrapper's key command and sweep
                             old-name leftovers
       bob --rename-check    read-only report of old-name leftovers; changes nothing
       bob --rename-folder [--check]
                             move this checkout to ../bobthebuilder and leave the old path
                             as a symlink; --check only prints the plan
Env:   PORT          (default 8790)
       HOST          bind address (default 127.0.0.1; use 0.0.0.0 for LAN/Tailscale access)
       BOB_AUTH  "user:pass" to require HTTP Basic Auth on every route (default off)
       BOB_TUNNEL_READONLY=1  make every non-local caller (tunnel/Tailscale/LAN) view-only; cannot be
                     switched off from config. Header-less forwarders (ssh -R, VS Code port-forward)
                     look local and are NOT covered.
"""


def _selfcheck():
    import collections
    import tempfile
    import unittest
    from types import SimpleNamespace
    from unittest import mock
    from . import models, registry, term_vt

    class SessionRegressionChecks(unittest.TestCase):
        def test_image_metadata_providers(self):
            import json
            from .providers import claude, auggie
            with tempfile.TemporaryDirectory(prefix="tracker-image-selfcheck-") as tmp:
                path = os.path.join(tmp, "fixture.jsonl")
                with open(path, "w") as fh:
                    fh.write(json.dumps({"type": "user", "message": {"content": [{"type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": "YWJj"}}]}}) + "\n")
                self.assertEqual(claude._transcript_pass(path)["images"][0]["ref"], "0:0")
                os.mkdir(os.path.join(tmp, "sessions"))
                with open(os.path.join(tmp, "sessions", "fixture.json"), "w") as fh:
                    json.dump({"chatHistory": [{"exchange": {"request_nodes": [{"image_node":
                        {"format": 1, "image_data": "YWJj"}}]}}]}, fh)
                with mock.patch.object(config, "AUGGIE_SESSIONS", os.path.join(tmp, "sessions")):
                    self.assertEqual(auggie.parse_auggie("fixture")["images"][0]["ref"], "0:0")

        def _usage_details(self):
            from .providers import claude, auggie
            usage = {'input_tokens': 10, 'cache_read_input_tokens': 5,
                     'cache_creation_input_tokens': 3, 'output_tokens': 4}
            with tempfile.TemporaryDirectory(prefix='tracker-usage-selfcheck-') as tmp:
                path = os.path.join(tmp, 'fixture.jsonl')
                with open(path, 'w') as fh:
                    fh.write(json.dumps({'type': 'assistant', 'timestamp': '2026-07-13T12:00:00Z',
                        'message': {'id': 'm1', 'model': 'claude-opus-4-5', 'usage': usage, 'content': []}}) + '\n')
                with open(os.path.join(tmp, 'fixture.json'), 'w') as fh:
                    json.dump({'sessionId': 'fixture', 'chatHistory': [{'finishedAt': '2026-07-13T12:00:00Z',
                        'exchange': {'response_nodes': [{'token_usage': usage}]}}]}, fh)
                with mock.patch.multiple(claude, load_tasks=lambda *a: [], load_titles=lambda: {},
                        load_notes=lambda: {}, _host_start=lambda *a: 0, _blocked_jobs=lambda: {},
                        _live_daemon_shorts=lambda: set(), job_for=lambda *a: None,
                        mcp_state=lambda *a: {}, child_agent_sessions=lambda *a: []), \
                     mock.patch.object(config, 'AUGGIE_SESSIONS', tmp):
                    return claude.parse_session(path), auggie.parse_auggie('fixture')

        def test_context_series_providers(self):
            for detail in self._usage_details():
                self.assertEqual([p[1] for p in detail['context_series']], [18])

        def test_usage_mix_providers(self):
            for detail in self._usage_details():
                self.assertEqual((detail['usage_mix']['uncached_in'], detail['usage_mix']['cache_read']), (10, 5))

        def test_gateway_settings_argv(self):
            # These are synthetic entries and a synthetic key; no real wrapper is run.
            with tempfile.TemporaryDirectory(prefix="tracker-selfcheck-") as tmp:
                with mock.patch.multiple(config, GATEWAY_SETTINGS_DIR=os.path.join(tmp, "settings"),
                                         AUTO_MODE_TRUST_FILE=os.path.join(tmp, "trust.json"),
                                         WRAPPER_CONFIG_ROOT=tmp, MIX_FILE=os.path.join(tmp, "mix.json")):
                    for name, kind in (("claude-mix", "mix"), ("claude-created", "mix"),
                                       ("claude-launcher", "or-lib"), ("claude", "plain")):
                        with self.subTest(wrapper=name):
                            cdir = os.path.join(tmp, name)
                            os.mkdir(cdir)
                            secret = "sk-SELF-CHECK-FIXTURE"
                            with open(os.path.join(cdir, "master.key"), "w") as f:
                                f.write(secret)
                            path = os.path.join(tmp, name)
                            if kind == "mix":
                                text = models._render_wrapper(name, 4010, "true")
                                if name == "claude-mix":  # a wrapper without the template-3 marker
                                    text = text.replace(models.GATEWAY_SNIPPET, "").replace(
                                        '${GWARGS[@]+"${GWARGS[@]}"} ', "")
                                entry = models.classify(path, text)
                                self.assertEqual(entry["kind"], kind)
                                self.assertFalse(entry["own_settings"])
                            elif kind == "or-lib":
                                entry = models.classify(path, '#!/bin/bash\nor_models\nexec claude "$@"\n')
                                self.assertEqual(entry["kind"], kind)
                            else:
                                entry = models.plain_entry()
                            with mock.patch.object(models, "validate", return_value=(entry, {})):
                                argv, _, _ = models.launch_argv({"wrapper": entry["path"], "roles": {}})
                            self.assertTrue(secret not in repr(argv), "gateway key leaked into argv")
                            if kind == "mix":
                                self.assertEqual(argv.count("--settings"), 1)
                                path = argv[argv.index("--settings") + 1]
                                self.assertTrue(path.startswith(config.GATEWAY_SETTINGS_DIR + os.sep))
                                with open(path) as f:
                                    settings = json.load(f)
                                self.assertEqual(settings["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4010")
                            elif kind == "plain":
                                self.assertNotIn("--settings", argv)
                            else:
                                self.assertEqual(argv.count("--settings"), 1)
                                self.assertIn("autoMode", json.loads(argv[argv.index("--settings") + 1]))

        def test_resume_reuses_live_identity_not_label(self):
            for kind in ("claude", "claude-mix", "created-mix", "or-lib"):
                with self.subTest(wrapper=kind):
                    pane = term_vt.Pty(tid="fixture", pid=123, fd=123, cwd="/fixture", cmd=kind)
                    pane.mode, pane.session, pane.spawned, pane.exact_sid = "resume", "wanted", "wanted", "wanted"
                    pane.ident = {"pgid": 123, "state": "live", "sid": "other", "at": 0}
                    with mock.patch.object(term_vt, "PTYS", {pane.id: pane}), term_vt._LOCK:
                        self.assertEqual(list(term_vt._session_ptys("wanted")), [])
                        self.assertEqual(list(term_vt._session_ptys("other")), [pane])

        def test_wrapper_label_list_detail_parity(self):
            info = {"name": "claude-fixture", "path": "/fixture/claude-fixture", "kind": "mix",
                    "source": "route", "confidence": "exact", "note": "", "error": ""}
            def provider(prefix, sid):
                return SimpleNamespace(prefix=prefix, available=lambda: True,
                    list=lambda: [{"id": sid, "mtime": 1, "model": "fixture-model"}],
                    parse=lambda _sid: {"meta": {"model": "fixture-model"}})
            providers = [provider("", "fixture-session"), provider("auggie:", "auggie:fixture")]
            with mock.patch.object(registry, "PROVIDERS", providers), \
                 mock.patch.multiple(registry, load_pins=lambda: [], load_notes=lambda: {},
                     load_flags=lambda: [], load_forks=lambda: {}, resolve_fork_child=lambda *a: "",
                     fork_parent_of=lambda *a: "", load_titles=lambda: {}, load_title_sync=lambda: {},
                     _attached_pty=lambda sid: None, term_home=lambda sid, meta: ("", ""),
                     resume_cmd=lambda *a, **kw: None), \
                 mock.patch.multiple(models, _WL=collections.OrderedDict(), _WL_Q=collections.OrderedDict(),
                     _WL_ACTIVE={}, _WL_THREAD={"t": None}, _sessions=lambda: {},
                     _wl_start_locked=lambda: None, wrapper_for=lambda sid, model: info,
                     session_mix=lambda sid: None):
                registry.all_sessions()  # queue resolution; list requests never resolve labels inline
                models._wl_drain()
                rows = {r["id"]: r for r in registry.all_sessions()}
                detail = registry.parse_any("fixture-session")
                other = registry.parse_any("auggie:fixture")
                self.assertEqual(rows["fixture-session"]["wrapper"], models.public_wrapper(info))
                self.assertEqual(rows["fixture-session"]["wrapper"], detail["meta"]["wrapper"])
                self.assertIn("wrapper", rows["auggie:fixture"])
                self.assertIn("wrapper", other["meta"])
                self.assertIsNone(rows["auggie:fixture"]["wrapper"])
                self.assertIsNone(other["meta"]["wrapper"])

        def test_plan_view_claude_and_auggie(self):
            import json
            import tempfile
            from . import plans as _plans
            from .providers import claude as _c
            sid = "11111111-2222-3333-4444-555555555555"
            with tempfile.TemporaryDirectory(prefix="tracker-plan-selfcheck-") as tmp:
                pdir = os.path.join(tmp, "plans")
                draft = os.path.join(pdir, sid + "-drafts")
                proj = os.path.join(tmp, "projects", "p")
                auggie_dir = os.path.join(tmp, "augment", "sessions")
                for d in (draft, proj, auggie_dir, os.path.join(tmp, "file-history")):
                    os.makedirs(d, exist_ok=True)
                body = "# Selfcheck plan\n"
                ppath = os.path.join(draft, "plan-for-review.md")
                with open(ppath, "w") as fh:
                    fh.write(body)
                tpath = os.path.join(proj, sid + ".jsonl")
                with open(tpath, "w") as fh:
                    fh.write(json.dumps({"type": "user", "sessionId": sid,
                                         "message": {"role": "user", "content": "plan it"}}) + "\n")
                    fh.write(json.dumps({"type": "assistant", "sessionId": sid,
                        "message": {"role": "assistant", "content": [
                            {"type": "tool_use", "id": "w1", "name": "Write",
                             "input": {"file_path": ppath, "content": body}}]}}) + "\n")
                with open(os.path.join(auggie_dir, "a1.json"), "w") as fh:
                    json.dump({"sessionId": "a1", "chatHistory": [
                        {"finishedAt": "2026-06-27T05:47:50Z",
                         "exchange": {"request_message": "hi", "response_text": "yo"}}]}, fh)
                with mock.patch.multiple(config, PLANS=pdir, FILE_HISTORY=os.path.join(tmp, "file-history"),
                                         PROJECTS=os.path.join(tmp, "projects"),
                                         AUGGIE_SESSIONS=auggie_dir), \
                     mock.patch.multiple(_c, load_tasks=lambda *a: [], load_titles=lambda: {},
                                         load_notes=lambda: {}, load_ledger=lambda: [],
                                         _host_start=lambda *a: 0, _blocked_jobs=lambda: {},
                                         live_waits=lambda: {}, job_for=lambda *a: None,
                                         mcp_state=lambda *a: {}, child_agent_sessions=lambda *a: [],
                                         parse_shells=lambda *a, **k: []):
                    detail = _c.parse_session(tpath)
                    self.assertEqual(detail["plan"]["title"], "Selfcheck plan")
                    self.assertIsNone(registry.parse_any("auggie:a1")["plan"])

        def test_fsmonitor_children_are_not_work(self):
            for group in (100, 90):  # plain foreground and a non-exec wrapper's group
                with self.subTest(group=group):
                    ps = (f"100 1 {group} claude --resume fixture\n"
                          "200 100 200 /bin/sh -c watcher sh /usr/bin/git fsmonitor--daemon run\n"
                          "201 200 200 /usr/bin/git fsmonitor--daemon run\n"
                          "202 200 200 /bin/sh -c watcher sh /usr/bin/git fsmonitor--daemon run\n")
                    result = SimpleNamespace(returncode=0, stdout=ps)
                    with mock.patch.object(term_vt.subprocess, "run", return_value=result):
                        self.assertEqual(term_vt._claude_work_children(100), [])
                        result.stdout += "300 100 300 /bin/sh -c run-tool\n"
                        self.assertEqual(term_vt._claude_work_children(100), [300])

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = unittest.TestLoader()
    suite = unittest.TestSuite([loader.loadTestsFromTestCase(SessionRegressionChecks),
                                loader.discover(os.path.join(here, "tests"), top_level_dir=here)])
    ok = unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
    if ok:
        print("selfcheck ok")
    sys.exit(0 if ok else 1)


def main():
    if "--version" in sys.argv or "-v" in sys.argv:
        print("bob", __version__)
        return
    if "--help" in sys.argv or "-h" in sys.argv:
        print(HELP.strip())
        return
    if "--selfcheck" in sys.argv:
        _selfcheck()
        return
    if "--migrate-state" in sys.argv:
        rows = config.migrate_state()
        for name, action in rows:
            print("bob: %-24s %s" % (name, action))
        try:
            from . import models
        except ImportError:             # the standalone bundle has no package
            models = None
        rebaked = models._upgrade_created() if models is not None else []
        for row in rebaked:
            print("bob: wrapper %-38s %s" % (
                row["path"], "re-baked" if row["ok"] else "skipped: " + row.get("error", "")))
        rs = sys.modules.get("bob.rename_sweep")
        swept = rs.run_cli() if rs is not None else []
        if not rows and not rebaked and not swept:
            print("bob: no legacy state to migrate")
        return
    if "--rename-check" in sys.argv:
        rs = sys.modules.get("bob.rename_sweep")
        if rs is None:
            print("bob: rename check unavailable in this build")
        else:
            rs.run_cli(check_only=True)
        return
    if "--rename-folder" in sys.argv:
        fr = sys.modules.get("bob.folder_rename")
        if fr is None:
            print("bob: folder rename unavailable in this build")
            sys.exit(1)
        sys.exit(fr.run_cli(check_only="--check" in sys.argv))
        return
    if "--pending" in sys.argv:
        sys.exit(cli_main(sys.argv[1:]))
    port = int(os.environ.get("PORT", 8790))
    host = os.environ.get("HOST", "127.0.0.1")   # 0.0.0.0 to reach it from a phone/tablet on LAN/Tailscale
    # run from a dashboard terminal (old or new service): bootout would kill us. The
    # pre-rename service exported AITRACKER_SERVICE_PID, which config.env() (TRACKER_)
    # does not cover.
    in_svc = bool(config.env("SERVICE_PID") or os.environ.get("AITRACKER_SERVICE_PID"))
    if in_svc and ("--serve" in sys.argv or "--install-service" in sys.argv or "--reinstall-service" in sys.argv):
        config.SERVICE = True       # write the plist only; the detached helper does launchctl
    if "--serve" in sys.argv:
        secure_config_file()    # tighten config.json even if the service install below fails
        if config.env("AUTH"):
            print("bob: note: BOB_AUTH is not carried into the background service (loopback-only, no login)", file=sys.stderr)
        baked = svc_baked()
        if baked and "PORT" not in os.environ:
            port = baked[0]         # locked port from the first install; HOST still comes from the env
        if not baked or port != baked[0] or host != baked[1]:
            port = next((p for p in range(port, port + 20) if not _port_busy(host, p)), port)
        rc = svc_install(port, host)
        if rc == 3:
            svc_spawn_deferred(True)
            print("bob: deferred: the service restarts in about 2 s")
            rc = 0
        if rc == 0:
            print(f"bob: installed as a background service on http://localhost:{port} "
                  f"(port locked; `make service-uninstall` to remove); log: {svc_log_path()}")
            sys.exit(0)
        if rc == 1:
            print(f"bob: service install failed; see {svc_log_path()} or run make service-status")
            sys.exit(1)
        print("bob: cannot install as a service here; running in the foreground instead")
    if "--install-service" in sys.argv or "--reinstall-service" in sys.argv:
        secure_config_file()
        if "--reinstall-service" in sys.argv and "PORT" not in os.environ:
            port, host = svc_baked() or (port, host)
        rc = svc_install(port, host)
        if rc == 3:
            svc_spawn_deferred(True)
            print("bob: deferred: the service restarts in about 2 s")
            rc = 0
        sys.exit(rc)
    if "--uninstall-service" in sys.argv:
        sys.exit(svc_uninstall())
    if "--service-status" in sys.argv:
        print(json.dumps(svc_status()))
        return
    stamp_streams()   # server log lines carry a timestamp (BOB_LOG_STAMP=0 turns it off)
    service = "--service" in sys.argv   # internal: the LaunchAgent's flag (strict port, no browser, no tunnel)
    run(host=host, port=port, open_browser=not service and not config.env("NO_BROWSER"), service=service)   # run() picks the next free port if this one is busy, and opens the browser

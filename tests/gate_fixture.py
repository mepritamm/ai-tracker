"""The launch fixture the wrapper-gate tests share: stub wrappers in a temp folder and the real open_pty route with
typing and spawning stubbed (tests.test_models._Launch)."""
from bob import models


def launch(tc):
    """-> a live _Launch fixture; every wrapper claim and gate it leaves is dropped afterwards."""
    from tests.test_models import _Launch
    fx = _Launch(methodName="runTest")
    fx.setUp()
    tc.addCleanup(fx.doCleanups)

    def clear():
        models._RESERVED.clear()
        models._GATES.pop(models._gate_key(fx.mix_path), None)
    clear()
    tc.addCleanup(clear)
    return fx


OPUS_OLD, OPUS_NEW = "claude-opus-5-5", "claude-opus-5-6"


def dead_opus(tc, path):
    """`claude-opus-5-6` (the catalog's latest) is unroutable on `path`; the gateway's 5-5 is healthy."""
    from unittest import mock
    cat = {"rows": [{"id": OPUS_NEW}], "latest": {"opus": OPUS_NEW}, "gateway": {"opus": OPUS_OLD}}
    bad = {"state": "unroutable", "cls": "not_found", "bad": 2, "at": 0, "via": "apierr"}
    for p in (mock.patch.object(models, "cli_catalog", return_value=cat),
              mock.patch.object(models, "model_health", return_value={(path, OPUS_NEW): bad}),
              mock.patch.object(models, "proxy_check_result", return_value=None)):
        p.start()
        tc.addCleanup(p.stop)


def resumable(fx, sid):
    """A transcript for `sid` that routes through a LiteLLM wrapper, so a resume can pick `fx.mix_path`."""
    import json, os
    from bob import config
    os.makedirs(os.path.join(config.PROJECTS, "proj"), exist_ok=True)
    with open(os.path.join(config.PROJECTS, "proj", sid + ".jsonl"), "w") as f:
        f.write(json.dumps({"type": "api-request-route", "provider": "customEndpoint", "credential": "login"}) + "\n")
    models.discover(refresh=True, wait=True)

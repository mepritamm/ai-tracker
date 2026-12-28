#!/usr/bin/env python3
"""Claude Code hook — deliver one bob note into a session.

Wire all three up in ~/.claude/settings.json, pointing at this same file:

    "Stop":             [{"hooks": [{"type": "command", "timeout": 5, "command": "python3 …/drain-notes.py"}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "command", "timeout": 5, "command": "python3 …/drain-notes.py"}]}],
    "SessionStart":     [{"matcher": "startup|resume",
                          "hooks": [{"type": "command", "timeout": 5, "command": "python3 …/drain-notes.py"}]}]

Why three. `Stop` fires at the end of a turn, which delivers within seconds — but only to a
session that HAS a turn in flight. A session parked at the prompt never ends another turn, so
on `Stop` alone a note pushed at an idle session waits forever. `UserPromptSubmit` and
`SessionStart` are the wake paths: the note rides along the next time you talk to that session
or resume it. Stop alone still works, it just can't reach an idle session — which is the
common case, since you push a note precisely when you're not sitting in that terminal.

Each event takes a different output shape (Stop steers the turn; the other two inject context),
so this script picks the shape from `hook_event_name`.

Anything unexpected — no tracker, no notes, bad stdin, an unknown event — exits 0 silently.
A queued note must never be able to break the session it was meant to help.

Finding the tracker: PORT env if set, else the port the server wrote at startup
(`bob/port`, falling back to the pre-rename `aitracker/port` — it falls back past 8790 when
something else already holds it), else 8790. If the tracker requires a login, it also writes
`bob/token` (or the legacy `aitracker/token`) and this hook presents it — a hook is spawned by
the AI tool, so it never inherits BOB_AUTH from your shell.

Delivery is silent by design, but a *failed* attempt is written to `bob/drain.log` (or the
legacy `aitracker/drain.log`) — otherwise a misconfigured hook is indistinguishable from an
empty queue. Read that file first when a note stays stuck at "queued".

Env: PORT (override), BOB_AUTH ("user:pass", overrides the published token), with the
deprecated TRACKER_AUTH read as a fallback.
"""
import base64
import json
import os
import sys
import urllib.request

try:
    hook = json.load(sys.stdin)
except Exception:
    hook = None
if not isinstance(hook, dict):       # anything unexpected on stdin -> carry on normally
    sys.exit(0)

if hook.get("stop_hook_active"):     # Stop only: already inside an injected turn — don't chain
    sys.exit(0)

event = hook.get("hook_event_name") or "Stop"
sid = hook.get("session_id")
if not sid or event not in ("Stop", "UserPromptSubmit", "SessionStart"):
    sys.exit(0)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _data_paths(name):
    """The current bob/ path first, then the pre-rename aitracker/ fallback."""
    return [os.path.join(HERE, "bob", name), os.path.join(HERE, "aitracker", name)]


def _published(name, default=""):
    """Read a file the server writes at startup next to its own data (port, token)."""
    for p in _data_paths(name):
        try:
            with open(p) as fh:
                return fh.read().strip()
        except OSError:
            continue
    return default


def _note(msg):
    """Record why a delivery attempt failed. Silence is right for the *turn* — a queued note
    must never break the session it was meant to help — but silence for the *user* means a
    misconfigured hook looks identical to an empty queue, which is how three separate faults
    (no hook, wrong event, wrong port) each went unnoticed. Only failures land here, never the
    ordinary 'nothing queued', or it would write on every turn."""
    try:
        p = next((p for p in _data_paths("drain.log") if os.path.isdir(os.path.dirname(p))),
                 _data_paths("drain.log")[0])
        old = ""
        if os.path.exists(p) and os.path.getsize(p) < 64000:
            with open(p) as fh:
                old = fh.read()
        with open(p, "w") as fh:
            fh.write(old + msg + "\n")
    except OSError:
        pass


port = os.environ.get("PORT") or _published("port") or "8790"
url = "http://127.0.0.1:%s/api/notes/next" % port
req = urllib.request.Request(url, data=json.dumps({"session": sid, "event": event}).encode(),
                             headers={"Content-Type": "application/json"})

cred = os.environ.get("BOB_AUTH", "") or os.environ.get("TRACKER_AUTH", "")
token = _published("token")
if cred:
    req.add_header("Authorization", "Basic " + base64.b64encode(cred.encode()).decode())
elif token:
    # The server hands local callers this when a login is configured — a hook is spawned by the
    # AI tool, so it never inherits BOB_AUTH from your shell.
    req.add_header("Cookie", "ai_auth=" + token)

try:
    # ponytail: short timeout — a wedged tracker must never stall a turn or a session start.
    payload = json.load(urllib.request.urlopen(req, timeout=2))
    note = payload.get("note")
    prefixed = payload.get("prefixed") or note
    remaining = payload.get("remaining", 0)
except Exception as e:
    code = getattr(e, "code", None)
    if code == 401:
        _note("%s: 401 from %s — the tracker wants a login and this hook has no usable "
              "credential. Restart the tracker so it republishes bob/token, or set "
              "BOB_AUTH for the hook." % (event, url))
    elif code:
        _note("%s: HTTP %s from %s" % (event, code, url))
    else:
        _note("%s: cannot reach %s (%s) — is the tracker running, and is bob/port "
              "current?" % (event, url, e))
    sys.exit(0)

if not note:
    sys.exit(0)

if event == "Stop":
    # `decision: block` hands the note back as the next instruction, so it's acted on now.
    suffix = " (%d more queued)" % remaining if type(remaining) is int and remaining > 0 else ""
    print(json.dumps({"decision": "block", "reason": prefixed + suffix}))
else:
    # UserPromptSubmit / SessionStart are context-only. Label it so the note reads as a queued
    # instruction from the dashboard rather than as something the user just typed.
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": event,
        "additionalContext": "Queued note from the bob dashboard: " + note,
    }}))

"""Tier 1 — launch a real Terminal/iTerm tab at a session's cwd, optionally resuming Claude.

Registers POST /api/term/open into server.EXTRA_POST at import time (see the loader at the
bottom of server.py). This module is file-disjoint from Step 0 and the other terminal tiers —
it never edits server.py, page.py, index.html or app.js.

What this route can and cannot promise
--------------------------------------
It starts a process on the Mac running Bob, so it must never act for a remote caller.
**The real gate is `term_gate.guard()`: BOB_TERMINAL=1 *and* a configured BOB_AUTH.**
Everything below that is a mitigation, not a guarantee:

* A loopback peer address is not evidence of a local user. `make tunnel` runs
  `cloudflared tunnel --url http://localhost:<port>`, so the tunnel terminates on this machine
  and dials the server over loopback — every request that arrives from the public internet has
  `client_address[0] == "127.0.0.1"`. Checking the peer address alone is worthless here.
* So we also refuse anything carrying a proxy's fingerprint (`_PROXY_HEADERS`), which is what
  cloudflared and the usual reverse proxies add. That closes the `make tunnel` path.
* **Residual limitation, stated plainly:** an authenticated caller on the LAN who reaches the
  port directly (`HOST=0.0.0.0`), or a proxy configured to strip its own headers, still
  presents as an unproxied loopback client and would be allowed through. "Local-only" here is
  BEST EFFORT, not a guarantee. What actually stands between a stranger and a terminal on this
  Mac is BOB_AUTH.
"""
import os
import re
import shlex
import subprocess

from . import config, gateway, models, server, term_gate

TERM_APPS = ("Terminal", "iTerm")   # BOB_TERM_APP; anything else falls back to Terminal

# The caller-identity helpers live in server.py (module level, so the standalone bundle has them
# and server.Handler's read-only gate can use them without a late import). Aliased here so this
# module and its tests keep their historical names.
_PROXY_HEADERS = server._PROXY_HEADERS
_proxy_header = server._proxy_header
_local_caller = server._local_caller

# Glob metacharacters and path separators. providers.claude.find_session interpolates the sid
# straight into glob.glob("<PROJECTS>/*/<sid>.jsonl"), so a sid of "*" quietly resolves to
# whichever session sorts first — one the caller never named. "*" is not a typo of a session id.
_SID_BAD = re.compile(r"[*?\[\]/\\]")


def normalize_sid(sid):
    """The sid as it will actually be resolved, or "" when its shape is unusable.

    `providers.claude.find_session` strips whitespace and drops ".jsonl" before it globs, so the
    raw body value and the session that really gets opened can differ — and the value handed to
    `claude --resume` must be the one that was resolved, not the one that was typed. Normalise
    the same way find_session does, and reject outright anything with a glob metacharacter, a
    path separator, or surrounding whitespace.
    """
    if not isinstance(sid, str) or not sid or sid != sid.strip():
        return ""
    if _SID_BAD.search(sid):
        return ""
    if sid.endswith(".jsonl"):
        sid = sid[:-len(".jsonl")]
    if ".jsonl" in sid:                 # find_session's .replace() would strip it; we don't guess
        return ""
    return sid


def _is_claude(sid):
    """True when `sid` belongs to the unprefixed (Claude) provider. Late import: registry
    pulls in every provider, and this module is imported from server at startup."""
    from .registry import PROVIDERS
    for p in PROVIDERS:
        if p.prefix and sid.startswith(p.prefix):
            return False
    return True


def build_script(cwd: str, sid: str, mode: str, app: str, resume_argv=None, run_dir=None) -> str:
    """Return the AppleScript source that opens a tab and runs the command.

    Pure function -- no side effects -- so the test can assert the exact string. `cwd` comes
    out of a session log file, so it is untrusted input to a shell: it is shlex-quoted for the
    inner shell command FIRST, then the whole inner command is escaped for the AppleScript
    string literal (backslash, then double-quote) -- in that order, or a `"` surviving the first
    step could still break out of the AppleScript string in the second. `sid` reaches here only
    via normalize_sid().

    `resume_argv`, used only when `mode == "resume"`, is the exact argv to run -- e.g.
    `["claude", "--resume", sid]` or, for a background-agent session, that plus
    `--fork-session` (see `term_gate.resume_argv`, the ONE seam that decides this; both
    terminal tiers call it, so this function never re-decides it itself, which is what
    would let it drift from term_vt's PTY path). It is computed by the caller (`open_terminal`)
    and handed in, rather than looked up here, so `build_script` stays pure -- it never touches
    the registry/filesystem on its own. Falls back to the plain resume argv when omitted, so
    existing direct callers (and tests) that don't care about forking keep working unchanged.

    Option C's backstop, Tier-1 shape: unlike term_vt's PTY (which can watch the child's output
    and retry -- see term_vt._resume_backstop), this route hands off to `osascript` and never
    sees the spawned Terminal/iTerm tab again, so there is nothing here to retry AFTER the fact.
    The fallback is built into the command ITSELF instead: when `resume_argv` does not already
    include `--fork-session` (today: always -- see term_gate.resume_argv's docstring for why the
    fast path stopped guessing), the inner shell command becomes a chain of fallbacks:
    `(<resume> || [<attach>] || <resume> --fork-session)`, where [<attach>] is included when
    available. On refusal of the plain resume, the shell tries `claude attach` first to return to
    the REAL session (resumes in place), and only if that also fails does it fall back to forking
    a copy with `--fork-session`. All retry logic runs in the shell with no bob involvement.
    If `resume_argv` ever forks up front again, there would be nothing to fall back to, so the
    plain single command would be used unchanged -- that branch is kept for exactly that case.
    There is no Tier-1 equivalent of the missing-transcript notice (term_vt.Screen) -- an external
    Terminal/iTerm tab is opaque to this server once launched, so that case is left to the CLI's
    own already-observed behaviour (silently starts a fresh conversation; see
    docs/claude-resume-command-matrix.md) with no warning surfaced here.

    `run_dir` (a worktree session): the tab opens at `cwd` (the repo root) and the resume chain runs
    in a `sh -c 'cd "$0" && ...' <run_dir>` subshell, so Claude runs in the worktree and the tab is
    left at the root. Every path is shlex-quoted first, then AppleScript-escaped.
    """
    inner = "" if run_dir else "cd %s" % shlex.quote(cwd)
    if mode == "resume":
        argv = resume_argv or ["claude", "--resume", sid]
        primary = " ".join(shlex.quote(a) for a in argv)
        if "--fork-session" in argv or (len(argv) > 1 and argv[1] == "attach"):
            inner += (" && " if inner else "") + primary
        else:
            # Build fallback chain: (<resume> || [<attach>] || <resume> --fork-session)
            # attach returns the REAL session (resumes in place); fork-session only ever makes a copy.
            # attach is inserted first so we try to return to the real session before falling back to a copy.
            fallback_parts = [primary]

            # Add attach as the first fallback, if available
            if sid:
                short_id = sid[:8]
                attach_argv_list = term_gate.attach_argv(short_id)
                if attach_argv_list:
                    attach_cmd = " ".join(shlex.quote(a) for a in attach_argv_list)
                    fallback_parts.append(attach_cmd)

            # Add fork-session as the final fallback
            fork_fallback = " ".join(shlex.quote(a) for a in argv + ["--fork-session"])
            fallback_parts.append(fork_fallback)

            # Join all fallbacks with || and wrap in parens
            chain = " || ".join(fallback_parts)
            inner += (" && " if inner else "") + "(%s)" % chain
        if run_dir:
            inner = "cd %s && sh -c %s %s" % (shlex.quote(cwd),
                                              shlex.quote('cd "$0" && ' + inner), shlex.quote(run_dir))
    escaped = inner.replace("\\", "\\\\").replace('"', '\\"')
    if app == "iTerm":
        return (
            'tell application "iTerm"\n'
            "  activate\n"
            "  create window with default profile\n"
            "  tell current session of current window\n"
            '    write text "%s"\n'
            "  end tell\n"
            "end tell"
        ) % escaped
    return (
        'tell application "Terminal"\n'
        "  activate\n"
        '  do script "%s"\n'
        "end tell"
    ) % escaped


def open_terminal(handler, parsed, body) -> None:
    """POST /api/term/open -- {"session": "<sid>", "mode": "cwd"|"resume"} -> {"ok": true}."""
    if not term_gate.guard(handler):
        return
    ok, err = _local_caller(handler)
    if not ok:
        handler._json({"error": err, "remote": True}, 403)
        return
    if not config.EXTERNAL_TERMINAL:
        handler._json({"error": "External terminal launch is off — turn it on in Config → Terminal",
                       "disabled": True}, 403)
        return
    if not isinstance(body, dict):      # server.do_POST accepts ANY JSON value, "a string" included
        handler._json({"error": "bad body: expected a JSON object"}, 400)
        return
    raw = body.get("session", "")
    mode = body.get("mode", "cwd")
    if not raw:
        handler._json({"error": "session required"}, 400)
        return
    sid = normalize_sid(raw)
    if not sid:
        handler._json({"error": "bad session id"}, 400)
        return
    if mode not in ("cwd", "resume"):
        handler._json({"error": "bad mode"}, 400)
        return
    if mode == "resume" and not _is_claude(sid):
        handler._json({"error": "resume is Claude-only"}, 400)
        return
    # resume=True: a removed worktree/folder shouldn't block resuming -- claude looks the
    # session up by id, so any existing ancestor directory works (term_gate.session_cwd).
    # Passed only on resume: cwd keeps the old plain call (some tests stub session_cwd with a
    # one-arg lambda; unconditionally passing resume=False would break those too).
    req_sid = sid
    if mode == "resume":
        from .term_vt import _resume_target
        rt = _resume_target(sid)
        sid = rt["sid"]
    cwd = (term_gate.session_cwd(sid, resume=True) or term_gate.session_cwd(req_sid, resume=True)
           if mode == "resume" else term_gate.session_cwd(sid))
    # Placement BEFORE the 404, all modes (row 6): a worktree session's tab opens at the repo root.
    tok = body.get("recreate") if isinstance(body.get("recreate"), str) else None
    if tok and term_gate.recreate_forbidden(handler):     # E1: never from a read-only / tunnel request
        handler._json({"error": "recreating a worktree is not allowed from a read-only or tunnel request"}, 403)
        return
    pl = term_gate.place(sid, cwd, mode, token=tok) if tok else term_gate.place(sid, cwd, mode)
    if pl.get("error"):
        body409 = {"error": pl["error"]}
        if pl.get("recreate"):
            body409["recreate"] = pl["recreate"]
        handler._json(body409, 409)
        return
    if not pl.get("shell"):
        handler._json({"error": "session not found or its cwd no longer exists"}, 404)
        return
    cwd, run_dir = pl["shell"], pl.get("run")
    if run_dir == cwd:
        run_dir = None
    app = config.env("TERM_APP", "Terminal")
    if app not in TERM_APPS:
        app = "Terminal"
    # same seam term_vt.open_pty uses for its PTY argv -- see term_gate.resume_argv's
    # docstring for why this hands a COPY of a live agent's conversation rather than
    # attaching to it.
    try:
        if mode == "resume" and "resume_wrapper" in body and not isinstance(body["resume_wrapper"], str):
            raise gateway.GatewayError("resume_wrapper must be a string")
        if mode == "resume" and "resume_gateway_path" in body and not isinstance(body["resume_gateway_path"], str):
            raise gateway.GatewayError("resume_gateway_path must be a string")
        opts = term_gate.resume_options(rt, req_sid, body) if mode == "resume" else {}
        resume_argv = (term_gate.attach_argv(rt["short"]) if rt["action"] == "attach" else
                       term_gate.resume_argv(sid, **opts)) if mode == "resume" else None
        gate = models.gate_argv(resume_argv)     # 409 while the wrapper's proxy is restarting
    except gateway.GatewayError as e:     # nothing is launched
        handler._json({"error": str(e), "openrouter_configured": False}, getattr(e, "status", 400))
        return
    launched = False
    try:
        script = build_script(cwd, sid, mode, app, resume_argv, run_dir=run_dir)
        try:
            subprocess.run(["osascript", "-e", script], check=True, timeout=10,
                            capture_output=True)
        except Exception as e:
            handler._json({"error": "failed to launch terminal: %s" % e}, 500)
            return
        launched = True
    finally:
        if gate is not None:
            gate.handoff() if launched else gate.release()
    if mode == "resume":
        from .term_vt import _log_resume
        _log_resume(req_sid, rt, "new", "external")
    notices = getattr(resume_argv, "notices", None)
    handler._json(dict({"ok": True}, **({"notices": list(notices)} if notices else {})))


def _background_target(sid):
    """The daemon job that runs `sid` (itself, or the one it was parked into), else "". Never raises."""
    try:
        c = __import__("%s.providers.claude" % __package__, fromlist=["claude"])
        return c.background_id(sid)
    except Exception:
        return ""


server.EXTRA_POST["/api/term/open"] = open_terminal

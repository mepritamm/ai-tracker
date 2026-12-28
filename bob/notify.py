"""Local command on a long Claude turn ending while no dashboard is watching.

Turns already busy at startup are timed from their first observed busy sweep. Auggie
has no equivalent pid-file status and is not eligible. Nothing is persisted here.
"""
import collections
import json
import os
import re
import stat
import sys
import threading
import time

from . import config, models, server, update, util
from .providers import claude

NOTIFY_TICK = 10.0
QUIET_FOR = 60.0
MAX_PER_HOUR = 20
RUN_TIMEOUT = 15
_BUSY_SINCE = {}
_SENT = {}
_RUNS = collections.deque()
_TEST = threading.Event()
_TEST_LOCK = threading.Lock()
LAST = {"at": 0.0, "rc": None, "reason": "", "sid": ""}
_START_LOCK = threading.Lock()
_STARTED = False


def _session_statuses():
    """Read just pid files, not transcripts, titles, daemon state or processes."""
    rows = []
    try:
        root = os.open(config.LIVE_SESSIONS_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return rows
    try:
        for name in sorted(os.listdir(root)):
            if not re.fullmatch(r"[1-9][0-9]*\.json", name):
                continue
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
                with os.fdopen(fd, "r") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        continue
                    raw = json.load(f)
                if not isinstance(raw, dict):
                    continue
                pid, started, sid = raw.get("pid"), raw.get("procStart"), raw.get("sessionId")
                status, cwd = raw.get("status"), raw.get("cwd")
                if (type(pid) is not int or pid <= 0 or name != str(pid) + ".json"
                        or not isinstance(started, str) or not started.strip()
                        or not isinstance(sid, str) or not sid):
                    continue
                rows.append({"id": sid, "pid": pid, "procStart": " ".join(started.split()),
                             "status_raw": status, "cwd": cwd if isinstance(cwd, str) else ""})
            except (OSError, ValueError, UnicodeError):
                continue
    finally:
        os.close(root)
    # Conflicting pid files for the same session cannot establish one turn safely.
    counts = collections.Counter(row["id"] for row in rows)
    return [row for row in rows if counts[row["id"]] == 1]


def _edges(rows, now):
    # Use the actual pid-file status, not session_state's transcript fallback: the
    # permission to invoke commands is limited to pid-file busy -> idle transitions.
    live = set()
    ended = []
    for row in rows:
        sid = row.get("id")
        if not isinstance(sid, str) or not sid:
            continue
        live.add(sid)
        state = row.get("status_raw")
        identity = (row.get("pid"), row.get("procStart"))
        previous = _BUSY_SINCE.get(sid)
        if previous and previous[1] != identity:
            _BUSY_SINCE.pop(sid, None)
            previous = None
        if state == "busy":
            _BUSY_SINCE.setdefault(sid, (now, identity))
        elif state == "idle" and previous:
            since, _identity = _BUSY_SINCE.pop(sid)
            seconds = max(0, now - since)
            if seconds >= config.NOTIFY_MIN_TURN and _SENT.get(sid) != since:
                ended.append({"sid": sid, "pid": identity[0], "procStart": identity[1],
                              "cwd": row.get("cwd"), "seconds": seconds, "since": since})
    for sid in set(_BUSY_SINCE) - live:
        _BUSY_SINCE.pop(sid, None)
    for sid in set(_SENT) - live:
        _SENT.pop(sid, None)
    return ended


def _quiet(now):
    return now - server.LAST_LIST_POLL >= QUIET_FOR


def _safe(value):
    return ''.join(c for c in str(value or '') if c.isprintable() and c not in '"\\`')[:120]


def _argv(cmd, cand):
    title = _safe(cand.get("title")) or "Claude session"
    project = _safe(os.path.basename(os.path.normpath(cand.get("cwd") or "")))
    minutes = str(round(cand.get("seconds", 0) / 60))
    values = {"{title}": title, "{project}": project, "{minutes}": minutes}
    # Single pass: token text occurring inside a title is data, not a second substitution.
    token = re.compile(r"\{(?:title|project|minutes)\}")
    def substitute(part):
        result = token.sub(lambda m: values[m.group()], part)[:200]
        return (' ' + result[:199]) if part in values and result.startswith('-') else result
    return [cmd[0]] + [substitute(part) for part in cmd[1:]]


def _run_once(argv, why, sid, now):
    _RUNS.append(now)
    try:
        # update._run treats an empty env as absent and would then inherit credentials.
        env = models._clean_env() or {"PATH": os.defpath}
        env.pop("OR_KEY_CMD", None)
        rc, _out, _err = update._run(argv, RUN_TIMEOUT, env=env, cwd=os.path.expanduser("~"))
        reason = "completed" if rc == 0 else "timeout or launch failed" if rc is None else "command failed"
    except Exception:
        rc, reason = None, "command failed"
    LAST.update(at=now, rc=rc, reason=why + ": " + reason, sid=sid)


def tick(now=None):
    now = time.time() if now is None else now
    while _RUNS and _RUNS[0] <= now - 3600:
        _RUNS.popleft()
    cmd = config.NOTIFY_CMD
    if not cmd:
        _BUSY_SINCE.clear()
        _SENT.clear()
        with _TEST_LOCK:
            _TEST.clear()
        return 0
    candidates = _edges(_session_statuses(), now)
    with _TEST_LOCK:
        test = _TEST.is_set()
        _TEST.clear()
    count = 0
    if test and len(_RUNS) < MAX_PER_HOUR:
        _run_once(_argv(cmd, {"title": "Test", "cwd": "~", "seconds": 0}), "test", "", now)
        count += 1
    running = None
    for cand in candidates:
        # Consume the edge even if a dashboard is open or the rate limit is full.
        _SENT[cand["sid"]] = cand["since"]
        if _quiet(now) and len(_RUNS) < MAX_PER_HOUR:
            if running is None:
                try:
                    running = claude.running_sessions()
                except Exception:
                    running = []
            match = next((row for row in running if row.get("id") == cand["sid"]
                          and row.get("pid") == cand["pid"]
                          and row.get("procStart") == cand["procStart"]), None)
            if match:
                cand["title"] = match.get("title")
                cand["cwd"] = match.get("cwd") or cand["cwd"]
            _run_once(_argv(cmd, cand), "turn", cand["sid"], now)
            count += 1
    return count


_SWEEP_LOG = util.SweepLog("notify")


def _loop():
    while True:
        started = time.monotonic()
        try:
            n = tick()
            stop = "done" if config.NOTIFY_CMD else "off"
        except Exception as exc:
            n, stop = 0, util.sweep_stop("unavailable", type(exc).__name__)
        try:
            _SWEEP_LOG.note(stop, (time.monotonic() - started) * 1000, progressed=n > 0, force=n > 0,
                            runs=n, hour=len(_RUNS))
        except Exception:
            pass  # monitoring must not take down the server
        _TEST.wait(NOTIFY_TICK)


def start():
    global _STARTED
    if sys.platform != "darwin":
        return False
    with _START_LOCK:
        if _STARTED:
            return False
        _STARTED = True
        threading.Thread(target=_loop, name="notify", daemon=True).start()
    return True


def _status(handler, _parsed):
    if not server._local_caller(handler)[0]:
        return handler._json({"error": "notify status is only available on this machine"}, 403)
    return handler._json({"enabled": bool(config.NOTIFY_CMD), "min_turn": config.NOTIFY_MIN_TURN, "last": dict(LAST)})


def _test(handler, _parsed, _body):
    if not server._local_caller(handler)[0]:
        return handler._json({"error": "notify test is only available on this machine"}, 403)
    if not config.NOTIFY_CMD:
        return handler._json({"error": "notify command is not configured"}, 400)
    with _TEST_LOCK:
        _TEST.set()
    return handler._json({"queued": True}, 202)


server.EXTRA_GET["/api/notify/status"] = _status
server.EXTRA_POST["/api/notify/test"] = _test

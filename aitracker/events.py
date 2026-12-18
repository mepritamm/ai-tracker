"""A bounded, content-free update stream for the existing list and detail polls."""
import glob
import hashlib
import json
import os
import select
import socket
import threading
import time

from . import config
from .providers import claude
from .util import safe_path_component

MAX_EVENT_STREAMS = 8
PING_SECONDS = 15
WATCH_SECONDS = 1
_lock = threading.Condition()
_streams = 0
_started = False
_version = 0
_session_versions = {}
_tracked = {}
_previous = None


def _stat(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def remember(rows):
    """Resolve the 50 newest visible list entries to files the providers already read."""
    newest = sorted(rows, key=lambda row: row.get('mtime') or 0, reverse=True)[:50]
    wanted = {r.get('id') for r in newest if isinstance(r.get('id'), str)}
    paths = {}
    if any(':' not in sid for sid in wanted):
        for path in glob.glob(os.path.join(config.PROJECTS, '*', '*.jsonl')):
            sid = os.path.basename(path)[:-6]
            if sid in wanted and sid not in paths:
                paths[sid] = path
    for sid in wanted:
        if sid.startswith('auggie:'):
            name = safe_path_component(sid[len('auggie:'):])
            if name:
                paths[sid] = os.path.join(config.AUGGIE_SESSIONS, name + '.json')
    with _lock:
        _tracked.clear()
        _tracked.update(paths)


def _fingerprint():
    with _lock:
        paths = dict(_tracked)
    dirs = [config.PROJECTS, config.AUGGIE_SESSIONS]
    try:
        with os.scandir(config.PROJECTS) as entries:
            dirs.extend(e.path for e in entries if e.is_dir())
    except OSError:
        pass
    files = [getattr(config, n, None) for n in ('FLAGS_FILE', 'NOTES_FILE', 'TITLES_FILE',
             'PINS_FILE', 'HIDDEN_FILE', 'SEEN_FILE', 'NOTE_QUEUE_FILE')]
    static = tuple((p, _stat(p)) for p in sorted(dirs + [p for p in files if p]))
    # Only the liveness fields are retained, not a process title, path, or model.
    live = tuple(sorted((str(r.get('id', '')), str(r.get('pid', '')),
                         str(r.get('state', '')), str(r.get('status_raw', '')))
                        for r in claude.running_sessions()))
    live_hash = hashlib.sha256(repr(live).encode()).digest()
    return (static, live_hash), {sid: (path, _stat(path)) for sid, path in paths.items()}


def sweep():
    """Take one watcher sample; publish a version only when it changes."""
    global _previous, _version
    current = _fingerprint()
    with _lock:
        old = _previous
        _previous = current
        if old is None or current == old:
            return
        _version += 1
        changed = {sid for sid in current[1].keys() | old[1].keys()
                   if current[1].get(sid) != old[1].get(sid)}
        for sid in changed:
            _session_versions[sid] = _version
        for sid in list(_session_versions):
            if sid not in current[1]:
                del _session_versions[sid]
        _lock.notify_all()


def _watch(stop=None):
    while not (stop and stop.is_set()):
        try:
            sweep()
        except Exception:
            # A transient filesystem failure must not permanently disable the watcher.
            pass
        if stop:
            stop.wait(WATCH_SECONDS)
        else:
            time.sleep(WATCH_SECONDS)


def start():
    global _started
    with _lock:
        if _started:
            return False
        _started = True
        threading.Thread(target=_watch, name='events-watcher', daemon=True).start()
    return True


def _disconnected(conn):
    try:
        ready, _, _ = select.select([conn], [], [], 0)
        return bool(ready) and conn.recv(1, socket.MSG_PEEK) == b''
    except (OSError, ValueError):
        return True


def stream(handler, parsed):
    global _streams
    with _lock:
        if _streams >= MAX_EVENT_STREAMS:
            return handler._json({'error': 'too many event streams'}, 503)
        _streams += 1
        seen = _version
    try:
        start()
        handler.close_connection = True
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('X-Accel-Buffering', 'no')
        handler.send_header('Connection', 'close')
        handler.end_headers()
        handler.wfile.write(b': ping\n\n')
        handler.wfile.flush()
        ping_at = time.monotonic() + PING_SECONDS
        while True:
            with _lock:
                if seen == _version:
                    _lock.wait(timeout=min(WATCH_SECONDS, max(0, ping_at - time.monotonic())))
                version = _version
                changed = [sid for sid, v in _session_versions.items() if v > seen]
            if _disconnected(handler.connection):
                break
            if version != seen:
                payload = json.dumps({'list': version, 'sessions': sorted(changed)}, separators=(',', ':'))
                handler.wfile.write(('event: v\ndata: ' + payload + '\n\n').encode())
                handler.wfile.flush()
                seen = version
            if time.monotonic() >= ping_at:
                handler.wfile.write(b': ping\n\n')
                handler.wfile.flush()
                ping_at = time.monotonic() + PING_SECONDS
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    finally:
        with _lock:
            _streams -= 1


from .server import EXTRA_GET
EXTRA_GET['/api/events'] = stream

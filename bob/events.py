"""A bounded, content-free update stream for the existing list and detail polls."""
import glob
import json
import os
import select
import socket
import sys
import threading
import time

from . import config, plans, usage_acc
from .providers import claude
from .util import safe_path_component

MAX_EVENT_STREAMS = 8
PING_SECONDS = 15
WATCH_SECONDS = 1
_lock = threading.Condition()
_streams = 0
_started = False
_version = 0
_cfg_version = 0
_cfg_stamp = None
_models_version = 0
_catalog_stamp = None
_plans_version = 0
_arts_version = 0
_arts_seq = None
_session_versions = {}
_tracked = {}
_previous = None
_path_cache = (None, {})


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
        global _path_cache
        dirs = glob.glob(os.path.join(config.PROJECTS, '*'))
        stamp = (config.PROJECTS, _stat(config.PROJECTS), tuple(sorted((d, _stat(d)) for d in dirs)))
        with _lock:
            if stamp != _path_cache[0]:
                found = {}
                for path in glob.glob(os.path.join(config.PROJECTS, '*', '*.jsonl')):
                    found.setdefault(os.path.basename(path)[:-6], path)
                _path_cache = (stamp, found)
            paths.update((sid, path) for sid, path in _path_cache[1].items() if sid in wanted)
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
             'PINS_FILE', 'HIDDEN_FILE', 'SEEN_FILE', 'NOTE_QUEUE_FILE', 'CONFIG_FILE')]
    static = tuple((p, _stat(p)) for p in sorted(dirs + [p for p in files if p]))
    # Pid-file directory and file timestamps only; no process or transcript reads.
    pidfiles = glob.glob(os.path.join(config.LIVE_SESSIONS_DIR, '*.json'))
    live = tuple((p, _stat(p)) for p in sorted(pidfiles))
    # Plan files: stat-only and memoized (plans.index); an edit made outside any session moves it.
    plan_sig = tuple(sorted((sid, e["mtime"], e["size"]) for sid, e in plans.index().items()))
    return ((static, (_stat(config.LIVE_SESSIONS_DIR), live)),
            {sid: (path, _stat(path)) for sid, path in paths.items()}, plan_sig)


def sweep():
    """Take one watcher sample; publish a version only when it changes."""
    global _previous, _version, _cfg_version, _cfg_stamp, _plans_version, _arts_version, _arts_seq, _catalog_stamp
    seq = usage_acc.ARTS_SEQ
    with _lock:
        if _arts_seq is None:
            _arts_seq = seq
        elif seq != _arts_seq:
            _arts_seq = seq
            _version += 1
            _arts_version = _version
            _lock.notify_all()
    current = _fingerprint()
    cfg = _stat(config.CONFIG_FILE)
    catalog = _catalog_stamp_now()
    with _lock:
        old = _previous
        _previous = current
        if _cfg_stamp is not None and cfg != _cfg_stamp:
            _cfg_version += 1
        _cfg_stamp = cfg
        if _catalog_stamp is not None and catalog != _catalog_stamp:
            # A catalog change only wakes the model-sources thread (which pushes the `models` counter when it
            # actually stores something new); it never moves `list` here.
            m = sys.modules.get("bob.models")
            if m is not None:
                m.sources_wake("catalog")
        _catalog_stamp = catalog
        if old is None or current == old:
            return
        _version += 1
        if current[2] != old[2]:
            _plans_version = _version
        changed = {sid for sid in current[1].keys() | old[1].keys()
                   if current[1].get(sid) != old[1].get(sid)}
        for sid in changed:
            _session_versions[sid] = _version
        for sid in list(_session_versions):
            if sid not in current[1]:
                del _session_versions[sid]
        _lock.notify_all()


def cfg_version():
    return _cfg_version


def bump_models():
    """Move the `models` counter (a model source, an auto-applied role, a Test probe or a live proxy check
    result changed). Deliberately never touches `_version`, so a models change never moves `list`."""
    global _models_version
    with _lock:
        _models_version += 1
        _lock.notify_all()


def _catalog_stamp_now():
    """(dir mtime, ((name, mtime) of each *-cc.json / *-ccd.json)) — stat-only, no file reads, no socket."""
    try:
        files = sorted((e.name, _stat(e.path)) for e in os.scandir(config.MODEL_CATALOG_DIR)
                       if e.is_file() and (e.name.endswith("-cc.json") or e.name.endswith("-ccd.json")))
        return (_stat(config.MODEL_CATALOG_DIR), tuple(files))
    except OSError:
        return (None, ())


def _watch(stop=None):
    global _started
    while not (stop and stop.is_set()):
        if stop is None:
            with _lock:
                if not _streams:
                    _started = False
                    return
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
        models_seen = _models_version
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
                if seen == _version and models_seen == _models_version:
                    _lock.wait(timeout=min(WATCH_SECONDS, max(0, ping_at - time.monotonic())))
                version = _version
                models_v = _models_version
                cfg = _cfg_version
                plans_v = _plans_version
                arts_v = _arts_version
                changed = [sid for sid, v in _session_versions.items() if v > seen]
            if _disconnected(handler.connection):
                break
            if version != seen or models_v != models_seen:
                payload = json.dumps({'list': version, 'models': models_v, 'plans': plans_v, 'artifacts': arts_v,
                                      'sessions': sorted(changed), 'cfg': cfg},
                                     separators=(',', ':'))
                handler.wfile.write(('event: v\ndata: ' + payload + '\n\n').encode())
                handler.wfile.flush()
                seen = version
                models_seen = models_v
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

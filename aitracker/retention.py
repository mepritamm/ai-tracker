"""Read-only, approximate Claude transcript retention status."""
import collections
import glob
import json
import os
import time
import stat
import threading
from . import config

MANAGED_SETTINGS = '/Library/Application Support/ClaudeCode/managed-settings.json'
_SETTINGS_LIMIT = 1024 * 1024
_KEYS = ('cleanupPeriodDays', 'desktopSessionCleanupPeriodDays')
_IDENTITY_LIMIT = 1024 * 1024
_IDENTITY_CACHE = collections.OrderedDict()
_IDENTITY_LOCK = threading.Lock()


def _nonblocking(path, flags):
    return os.open(path, flags | os.O_NONBLOCK)


def _settings(path):
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _SETTINGS_LIMIT:
            return None
        with open(path, 'rb', opener=_nonblocking) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _SETTINGS_LIMIT:
                return None
            raw = f.read(_SETTINGS_LIMIT + 1)
        if len(raw) > _SETTINGS_LIMIT:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        # Only the two permitted settings ever leave this function.
        return {k: data[k] for k in _KEYS if k in data}
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, ValueError):
        return None


def resolve_settings(cwd=''):
    """Resolve only the approved retention keys; an unknowable deciding scope fails closed."""
    scopes = [('managed', MANAGED_SETTINGS)]
    if cwd:
        scopes += [('project-local', os.path.join(cwd, '.claude', 'settings.local.json')),
                   ('project', os.path.join(cwd, '.claude', 'settings.json'))]
    scopes.append(('user', os.path.expanduser('~/.claude/settings.json')))
    out = {}
    cache = {}
    for key, label, default, minimum in ((_KEYS[0], 'days', 30, 1), (_KEYS[1], 'desktop', 0, 0)):
        candidates = scopes if label == 'days' else [x for x in scopes if x[0] in ('managed', 'user')]
        result, source = default, 'default'
        for scope, path in candidates:
            if path not in cache:
                cache[path] = _settings(path)
            obj = cache[path]
            if obj is None:
                result, source = None, 'unknown'
                break
            if key not in obj:
                continue
            value = obj[key]
            if type(value) is not int or value < minimum:
                result, source = None, 'unknown'
            else:
                result, source = value, scope
            break
        out[label + ('_days' if label == 'desktop' else '')] = result
        out[label + '_source'] = source
    return out


def _identity(path):
    """Inspect at most the last MiB, caching only the two identity fields."""
    with _IDENTITY_LOCK:  # also bounds concurrent request-handler reads
        try:
            info = os.stat(path)
            if not stat.S_ISREG(info.st_mode):
                return '', ''
            key = (path, info.st_size, info.st_mtime_ns)
            if key in _IDENTITY_CACHE:
                _IDENTITY_CACHE.move_to_end(key)
                return _IDENTITY_CACHE[key]
            with open(path, 'rb', opener=_nonblocking) as f:
                actual = os.fstat(f.fileno())
                if not stat.S_ISREG(actual.st_mode) or (actual.st_size, actual.st_mtime_ns) != key[1:]:
                    return '', ''
                pos, lower, buf = info.st_size, max(0, info.st_size - _IDENTITY_LIMIT), b''
                entry, cwd = '', ''
                while pos > lower:
                    size = min(pos - lower, 65536)
                    pos -= size
                    f.seek(pos)
                    buf = f.read(size) + buf
                    if pos == 0:
                        buf = b'\n' + buf
                    end = len(buf)
                    while True:
                        i = buf.rfind(b'\n', 0, end)
                        if i < 0:
                            break
                        try:
                            o = json.loads(buf[i + 1:end])
                        except (ValueError, UnicodeError):
                            o = None
                        end = i
                        if isinstance(o, dict):
                            if not entry and isinstance(o.get('entrypoint'), str):
                                entry = o['entrypoint']
                            if not cwd and isinstance(o.get('cwd'), str):
                                cwd = o['cwd']
                            if entry and (cwd or entry == 'claude-desktop'):
                                break
                    if entry and (cwd or entry == 'claude-desktop'):
                        break
                    buf = buf[:end]
        except OSError:
            return '', ''
        _IDENTITY_CACHE[key] = (entry, cwd)
        if len(_IDENTITY_CACHE) > 1024:
            _IDENTITY_CACHE.popitem(last=False)
        return entry, cwd


def claude_retention():
    """Status for Config and setup health; no transcript or settings writes."""
    out = resolve_settings()
    out.update(oldest=None, at_risk=0, exempt=0, unknown=0, basis='last-write-approx')
    per_cwd = {}
    now = time.time()
    for path in glob.iglob(os.path.join(config.PROJECTS, '*', '*.jsonl')):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        out['oldest'] = mtime if out['oldest'] is None else min(out['oldest'], mtime)
        entry, cwd = _identity(path)
        if entry not in ('cli', 'sdk-cli', 'claude-vscode', 'claude-desktop'):
            out['unknown'] += 1
            continue
        if cwd not in per_cwd:
            per_cwd[cwd] = resolve_settings(cwd)
        settings = per_cwd[cwd]
        if entry == 'claude-desktop':
            days = settings['desktop_days']
            if days == 0:
                out['exempt'] += 1
                continue
            cutoff = days
        else:
            if not cwd:
                out['unknown'] += 1
                continue
            days = settings['days']
            cutoff = max(0, days - 3) if days is not None else None
        if cutoff is None:
            out['unknown'] += 1
        elif (now - mtime) / 86400 > cutoff:
            out['at_risk'] += 1
    out['summary'] = summary(out)
    return out


def summary(status):
    days, source = status.get('days'), status.get('days_source', 'unknown')
    if days is None:
        primary = 'Claude transcript retention is unknown.'
    else:
        primary = 'Claude keeps transcripts %d days after their last activity (approximate; from %s).' % (days, source)
        if source in ('default', 'user'):
            primary += ' Set cleanupPeriodDays in ~/.claude/settings.json to keep more.'
        elif source == 'managed':
            primary += ' Retention is set by managed settings.'
    desktop = status.get('desktop_days')
    if desktop is None:
        extra = 'Desktop retention is unknown.'
    elif desktop == 0:
        extra = 'Desktop sessions: kept at any age.'
    else:
        extra = 'Desktop sessions: %d days.' % desktop
    return primary + ' ' + extra + ' Auggie retention: not applicable.'

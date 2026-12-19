"""Local setup checks. Nothing here starts a CLI or opens a network connection."""
import json
import os
import stat
import threading
import time

from . import accounts, gateway, tindex

TTL = 60.0
_LOCK = threading.Lock()
_CACHE = {'at': 0.0, 'value': None}
_SERVICE = None
_RETENTION = None
_AGENT_AVAILABLE = {}
MANAGED_SETTINGS = '/Library/Application Support/ClaudeCode/managed-settings.json'


def note_service(status):
    """Remember only the service state, never its paths or process metadata."""
    global _SERVICE
    with _LOCK:
        _SERVICE = {k: status.get(k) for k in ('supported', 'installed', 'loaded', 'error')}
        _CACHE['value'] = None


def note_retention(status):
    global _RETENTION
    with _LOCK:
        _RETENTION = {k: status.get(k) for k in ('at_risk', 'unknown', 'summary')}
        _CACHE['value'] = None


def note_agent_status(status):
    """Remember availability only; never retain the executable paths."""
    global _AGENT_AVAILABLE
    available = {row['id']: bool(row.get('path')) for row in status.get('agents', [])
                 if row.get('id') in ('claude', 'auggie')}
    with _LOCK:
        if available != _AGENT_AVAILABLE:
            _AGENT_AVAILABLE = available
            _CACHE['value'] = None


def _hook_file(path):
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0))
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            with os.fdopen(fd, 'rb', closefd=False) as f:
                raw = f.read(1024 * 1024 + 1)
        finally:
            os.close(fd)
        if len(raw) > 1024 * 1024:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        hooks = data.get('hooks', {})
        for event in ('Stop', 'UserPromptSubmit', 'SessionStart'):
            rows = hooks.get(event, []) if isinstance(hooks, dict) else []
            for group in rows if isinstance(rows, list) else []:
                if not isinstance(group, dict):
                    continue
                commands = group.get('hooks', [])
                for command in commands if isinstance(commands, list) else []:
                    text = command.get('command') if isinstance(command, dict) else None
                    if isinstance(text, str) and 'hooks/drain-notes.py' in text:
                        return True
        return False
    except FileNotFoundError:
        return False
    except (OSError, ValueError, UnicodeError):
        return None


def _hook():
    unknown = False
    for path in (MANAGED_SETTINGS, os.path.expanduser('~/.claude/settings.json')):
        value = _hook_file(path)
        if value is True:
            return True
        unknown |= value is None
    return None if unknown else False


def _item(key, ok, title, detail, section, optional=False):
    if ok is None and section:
        detail = 'Not checked yet. Open Config → %s.' % section
    return {'id': key, 'ok': ok, 'title': title, 'detail': detail, 'optional': optional,
            'fix': {'kind': 'dialog', 'target': section} if section else None}


def checks(now=None):
    """Return a cached, deliberately small health snapshot; unknown is not failure."""
    global _CACHE
    now = time.time() if now is None else now
    with _LOCK:
        if _CACHE['value'] is not None and 0 <= now - _CACHE['at'] < TTL:
            return [dict(x, fix=dict(x['fix']) if x['fix'] else None) for x in _CACHE['value']]
        import sys
        agent = sys.modules.get('aitracker.agent_cli')
        models = sys.modules.get('aitracker.models')
        hook = _hook()
        service = _SERVICE
        auth = gateway.claude_auth_cached()
        key = accounts.openrouter_peek()['key_set']
        idx = tindex.status()
        rows = [
            _item('hook', hook, 'Queued-note hook',
                  ('Not checked yet: unable to read Claude settings.' if hook is None else
                   'The queued-note hook is configured.' if hook else
                   'Add hooks/drain-notes.py to the Stop hook in ~/.claude/settings.json.'), None),
            _item('service', None if service is None or service.get('error') else (not service.get('supported') or bool(service.get('installed'))),
                  'Background service', 'Check the background service in Config.', 'Server'),
            _item('claude-login', None if auth is None else bool(auth.get('logged_in')), 'Claude login', 'Check the Claude login in Config.', 'Server'),
            _item('openrouter', True, 'OpenRouter key', 'Configured.' if key else 'Not set up (optional).',
                  'Server', optional=not key),
        ]
        for aid, label in (('claude', 'Claude'), ('auggie', 'Auggie')):
            c = (agent._AGENT_VERSIONS.get(aid) if agent else None) or None
            absent_optional = aid == 'auggie' and _AGENT_AVAILABLE.get(aid) is False
            rows.append(_item(aid + '-version', True if absent_optional else (None if c is None else bool(c.get('version'))),
                              label + ' CLI', 'Not set up (optional).' if absent_optional else 'Check the agent in Config.',
                              None if absent_optional else 'Agents', optional=absent_optional))
        scan = models._SCAN if models is not None else None
        wrappers = models._cached() if scan and scan.get('at') else None
        absent_wrapper = wrappers is not None and not any(x.get('kind') == 'mix' for x in wrappers)
        rows.append(_item('wrappers', None if wrappers is None else True, 'LiteLLM wrappers',
                          'Not set up (optional).' if absent_wrapper else 'Wrappers are available.',
                          None if absent_wrapper else 'Models', optional=absent_wrapper))
        ret = _RETENTION
        risk = ret.get('at_risk') if ret else None
        unknown = ret.get('unknown', 0) if ret else 0
        retention_ok = None if risk is None or (risk == 0 and unknown) else risk == 0
        retention_row = _item('retention', retention_ok, 'Transcript retention',
                              '%d sessions at risk of cleanup.' % risk if risk is not None else '', 'Server')
        if risk == 0 and unknown:
            retention_row['detail'] = '%d sessions have unknown retention.' % unknown
        rows.append(retention_row)
        state = idx.get('state')
        busy = state == 'busy' or idx.get('reason') == 'BlockingIOError'
        index_detail = ('Updating in the background; search may use a direct scan meanwhile.' if busy else
                        'Unavailable on this platform (no file locking); search uses a direct scan.'
                        if idx.get('reason') == tindex.NO_FILE_LOCK else
                        ('Not checked yet. ' if state in (None, 'idle') else '') +
                        'The index rebuilds in the background when possible; search uses a direct scan meanwhile.')
        index_row = _item('index', None if busy or state in (None, 'idle', 'building') else state != 'unavailable',
                          'Search index', index_detail, None)
        if busy:
            index_row['state'] = 'updating'
        rows.append(index_row)
        _CACHE = {'at': now, 'value': rows}
        return [dict(x, fix=dict(x['fix']) if x['fix'] else None) for x in rows]

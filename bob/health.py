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
_SERVICE_WATCH = None
_RETENTION = None
_AGENT_AVAILABLE = {}
MANAGED_SETTINGS = '/Library/Application Support/ClaudeCode/managed-settings.json'


def note_service(status):
    """Remember only the service state, never its paths or process metadata."""
    global _SERVICE
    with _LOCK:
        _SERVICE = {k: status.get(k) for k in ('supported', 'installed', 'loaded', 'error')}
        _CACHE['value'] = None


def note_service_watch(status):
    global _SERVICE_WATCH
    clean = {}
    if isinstance(status, dict):
        for label, row in status.items():
            if isinstance(row, dict):
                clean[str(label)] = {k: row.get(k) for k in ("ok", "state", "detail")}
    with _LOCK:
        _SERVICE_WATCH = clean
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


_PROGRESS_STATES = ('ready', 'stale', 'building')


def _progress_row(key, title, st, texts):
    """One shape for the background caches' rows: state, neutral and progress are server-owned.

    texts maps a state to (ok, neutral, detail); detail is formatted with the status dict.
    """
    st = st or {}
    state = st.get('state')
    reason = st.get('reason')
    if state == 'busy' or reason == 'BlockingIOError':
        state = 'updating'
    elif reason == tindex.NO_FILE_LOCK:
        state = 'unavailable-lock'
    elif reason == tindex.IndexTaken.__name__ and 'unavailable-taken' in texts:
        state = 'unavailable-taken'
    elif state not in texts:
        state = 'idle' if state in (None, 'idle') else 'unavailable'
    ok, neutral, detail = texts[state]
    values = {k: st.get(k) for k in ('docs', 'total', 'pending', 'built_pct', 'reason')}
    values = {k: (v if v is not None else 0) for k, v in values.items()}
    values['docs_s'] = '' if values['docs'] == 1 else 's'  # "1 document", "2 documents"
    row = _item(key, ok, title, detail.format(**values), None)
    row['state'] = 'unavailable' if state.startswith('unavailable') else state
    row['neutral'] = neutral
    row['progress'] = ({k: st.get(k) for k in ('docs', 'total', 'pending', 'built_pct', 'swept_at')}
                       if state in _PROGRESS_STATES else None)
    return row


_DIRECT = 'The index rebuilds in the background when possible; search uses a direct scan meanwhile.'
_INDEX_TEXTS = {
    'updating': (None, True, 'Updating in the background; search may use a direct scan meanwhile.'),
    'unavailable-lock': (False, False, 'Unavailable on this platform (no file locking); search uses a direct scan.'),
    'unavailable-taken': (False, False, 'This index was changed by another version of the dashboard. Search is slower '
                                        'but correct meanwhile; the index is retried within a minute.'),
    'idle': (None, False, 'Not checked yet. ' + _DIRECT),
    'unavailable': (False, False, _DIRECT),
    'building': (None, True, 'Building: {docs:,} of {total:,} documents covered (indexed or scanned directly) '
                             '({built_pct}%); '
                             'search uses a direct scan for the rest meanwhile.'),
    'ready': (True, False, 'Up to date: {docs:,} of {total:,} documents covered (indexed or scanned directly).'),
    'stale': (True, True, '{pending:,} new or changed documents are searched directly until the next sweep '
                          'indexes them ({docs:,} of {total:,} indexed).'),
}
_USAGE_TEXTS = {
    'updating': (None, True, 'Updating in the background.'),
    'unavailable-lock': (False, False, 'Unavailable on this platform (no file locking).'),
    'idle': (None, False, 'Not checked yet.'),
    'unavailable': (False, False, 'Unavailable: {reason}.'),
    'building': (None, True, 'Building: {built_pct}% processed ({docs:,} document{docs_s}).'),
    'ready': (True, False, 'Up to date ({docs:,} document{docs_s}).'),
    'stale': (True, True, 'Catching up on new activity ({built_pct}% processed).'),
}


def _index_row(st):
    return _progress_row('index', 'Search index', st, _INDEX_TEXTS)


def _usage_row(st):
    row = _progress_row('usage', 'Usage cache', st, _USAGE_TEXTS)
    if row['progress'] is not None:
        row['progress'].update(total=None, pending=None)  # the usage cache tracks neither
    return row


def checks(now=None):
    """Return a cached, deliberately small health snapshot; unknown is not failure."""
    global _CACHE
    now = time.time() if now is None else now
    with _LOCK:
        if _CACHE['value'] is not None and 0 <= now - _CACHE['at'] < TTL:
            return [dict(x, fix=dict(x['fix']) if x['fix'] else None) for x in _CACHE['value']]
        import sys
        agent = sys.modules.get('bob.agent_cli')
        models = sys.modules.get('bob.models')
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
        watch = _SERVICE_WATCH
        if watch is not None:
            bad = {k: v for k, v in watch.items() if not v.get('ok')}
            detail = '; '.join('%s: %s' % (k, (v or {}).get('state') or '') for k, v in watch.items())
            rows.append(_item('service-watch', not bad, 'Background job watch',
                              detail or 'Jobs are healthy.', 'Server', optional=False))
        rows.append(retention_row)
        rows.append(_index_row(idx))
        usage = sys.modules.get('bob.usage_acc')
        rows.append(_usage_row(usage.status() if usage is not None else None))
        try:
            rs = sys.modules.get("bob.rename_sweep")
            if rs is not None:
                s = rs.summary()
                if s is not None:
                    action = s.get("action") or []
                    required = int(s.get("required_action") or 0)
                    cleaned = int(s.get("cleaned") or 0)
                    if not action:
                        rows.append(_item('rename', True, 'Rename leftovers',
                                          'No old-name leftovers.', None))
                    else:
                        row = _item('rename', False if required else True, 'Rename leftovers',
                                    'Cleaned %d old-name items; %d need your action.' % (cleaned, len(action)),
                                    None, optional=not required)
                        row['fix'] = {'kind': 'commands', 'items': [
                            ({'title': i.get('title') or '', 'command': i['command']}
                             if i.get('command')
                             else {'title': i.get('title') or '',
                                   'dialog': (i.get('fix') or {}).get('dialog') or 'Server'})
                            for i in action]}
                        rows.append(row)
        except Exception:
            pass                          # a malformed sweep report must not 500 /api/health
        try:
            fr = sys.modules.get("bob.folder_rename")
            if fr is not None:
                st = fr.status()
                if st is not None:
                    state = st.get('state')
                    name = st.get('name') or ''
                    if state == 'done' or 'bob' in name.lower():
                        rows.append(_item('folder-rename', True, 'Checkout folder',
                                          'The checkout folder is %s.'
                                          % (name or 'bobthebuilder'), None))
                    elif state in ('skip', 'skipped'):
                        pass      # a non-primary checkout: silent (M1)
                    else:
                        row = _item('folder-rename', False, 'Checkout folder',
                                    'The checkout folder could not be renamed: %s.'
                                    % (st.get('reason') or state), None, optional=False)
                        if st.get('command'):
                            row['fix'] = {'kind': 'commands', 'items': [
                                {'title': 'Rename the checkout folder', 'command': st['command']}]}
                        rows.append(row)
        except Exception:
            pass                          # a folder-rename status must not 500 /api/health
        _CACHE = {'at': now, 'value': rows}
        return [dict(x, fix=dict(x['fix']) if x['fix'] else None) for x in rows]

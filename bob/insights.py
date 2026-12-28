"""Cross-session Insights computed from the rebuildable usage rollups."""
import datetime
import math
import time
from collections import defaultdict

from . import tindex, usage_acc
from .providers import claude

_NO_LOCK = 'Usage history unavailable on this platform (no file locking)'


def _local(epoch, tz):
    # tz follows Date.getTimezoneOffset(): minutes west of UTC.
    return datetime.datetime.fromtimestamp(epoch - tz * 60, datetime.timezone.utc)


def _configured(sources, ids):
    """Configured server names only, for Claude sessions present in the window."""
    cwds = {claude._session_meta(info['path']).get('cwd') for sid, info in sources.items()
            if sid in ids and info.get('provider') == '' and info.get('path')}
    names = set()
    for cwd in cwds:
        if cwd:
            names.update(e['name'] for e in claude.mcp_configured(cwd) if isinstance(e.get('name'), str))
    return names


def _percentile(values, fraction):
    if not values:
        return None
    values.sort()
    return values[max(0, math.ceil(len(values) * fraction) - 1)]


def build(days, tz, now=None, day=None):
    days, tz = int(days), int(tz)
    if not 1 <= days <= 90 or not -840 <= tz <= 840:
        raise ValueError('days or timezone out of range')
    now = time.time() if now is None else now
    since = now - days * 86400
    local_today = _local(now, tz).date()
    try:
        selected = datetime.date.fromisoformat(day) if day else local_today
    except (TypeError, ValueError):
        raise ValueError('invalid day')
    if not _local(since, tz).date() <= selected <= local_today:
        raise ValueError('day outside the selected window')
    start = datetime.datetime.combine(selected, datetime.time(), datetime.timezone.utc).timestamp() + tz * 60
    end = start + 86400
    raw = usage_acc.rollups(since, now)
    result = {'spend': {'bucket_size': 'hour' if days <= 2 else 'day', 'buckets': [], 'total': 0, 'unpriced': 0,
                        'caveat': 'Resumed or forked sessions that copy history can count it again (typically a few percent)'},
              'tools': {'items': [], 'dead_weight': []}, 'commands': [], 'timeline': [],
              'built_pct': raw.get('built_pct', 0), 'oversized': raw.get('oversized', 0),
              'note': raw.get('note', ''), 'ready': False, 'day': selected.isoformat(), 'day_min': _local(since, tz).date().isoformat(),
              'day_max': local_today.isoformat(), 'day_start': start, 'day_end': end}
    if tindex.status().get('reason') == tindex.NO_FILE_LOCK or tindex.NO_FILE_LOCK in result['note']:
        result['note'] = _NO_LOCK
        result['oversized'] = 0
        return result
    if result['note']:
        return result
    result['ready'] = True
    marker = raw.get('rebuilt_at')
    if marker is not None and since < marker:
        result['note'] = 'costs before %s were computed when the cache was initialized or rebuilt' % _local(marker, tz).strftime('%Y-%m-%d %H:%M')

    groups = defaultdict(lambda: defaultdict(float))
    hourly = days <= 2
    for row in raw['minutes']:
        result['spend']['unpriced'] += row.get('unpriced', 0) or 0
        local = _local(row['minute'], tz)
        label = local.strftime('%Y-%m-%d %H:00' if hourly else '%Y-%m-%d')
        groups[label][(row.get('model') or 'Unknown', 'agent' if row.get('who') else '')] += row.get('usd', 0) or 0
    for label, series in sorted(groups.items()):
        entries = [{'model': model, 'who': who, 'usd': value} for (model, who), value in sorted(series.items())]
        result['spend']['buckets'].append({'label': label, 'series': entries, 'total': sum(x['usd'] for x in entries)})
    result['spend']['total'] = sum(b['total'] for b in result['spend']['buckets'])
    # Derive the palette from the cache's full series set, not the window's ranking.
    universe = sorted({(model or 'Unknown', 'agent' if who else '') for model, who in raw.get('series', [])} |
                      {key for values in groups.values() for key in values})
    result['spend']['legend'] = [{'model': model, 'who': who} for model, who in universe[:7]]
    if len(universe) > 7:
        result['spend']['legend'].append({'model': 'Other', 'who': ''})

    sources = raw.get('sources', {})
    counts = defaultdict(int)
    ids = set()
    for section in ('minutes', 'tools', 'commands', 'spans'):
        ids.update(row.get('sid') for row in raw[section] if row.get('sid'))
    for row in raw['tools']:
        source = sources.get(row.get('sid'), {}).get('provider', '')
        server = 'auggie' if source == 'auggie:' else (row.get('server') or 'other')
        counts[(server, row.get('name') or 'Unknown')] += row.get('n', 0) or 0
    result['tools']['items'] = [{'server': server, 'name': name, 'count': count}
                               for (server, name), count in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
    used = {claude._mcp_norm(server) for server, _ in counts}
    result['tools']['dead_weight'] = sorted(name for name in _configured(sources, ids) if claude._mcp_norm(name) not in used)

    commands = defaultdict(lambda: {'count': 0, 'failures': 0, 'durations': []})
    for row in raw['commands']:
        entry = commands[row.get('head') or 'Unknown']
        entry['count'] += 1
        entry['failures'] += bool(row.get('err'))
        duration = row.get('dur_ms')
        if isinstance(duration, (int, float)) and 0 <= duration < float('inf'):
            entry['durations'].append(duration)
    result['commands'] = [{'head': head, 'count': e['count'], 'failures': e['failures'],
                           'p50_ms': _percentile(e['durations'], .5), 'p95_ms': _percentile(e['durations'], .95)}
                          for head, e in sorted(commands.items(), key=lambda p: (-p[1]['failures'], -p[1]['count'], p[0]))]

    lanes = defaultdict(list)
    for row in raw['spans']:
        if row['t1'] >= start and row['t0'] < end:
            lanes[row['sid']].append({'t0': max(start, row['t0']), 't1': min(end, row['t1']), 'who': row.get('who') or ''})
    result['timeline'] = [{'sid': sid, 'spans': sorted(spans, key=lambda s: (s['t0'], s['who']))}
                          for sid, spans in sorted(lanes.items())]
    return result

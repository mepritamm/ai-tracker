"""Incremental, rebuildable usage rollups in ordinary SQLite tables."""
import contextlib
import json
import os
import sys
import threading
import time
import zlib
try:
    import sqlite3
except ImportError:
    sqlite3 = None

from . import config, tindex, util


_SCHEMA = (
    'CREATE TABLE IF NOT EXISTS ucur (doc TEXT PRIMARY KEY, sid TEXT NOT NULL, provider TEXT NOT NULL, who TEXT NOT NULL, path TEXT NOT NULL, dev INTEGER NOT NULL, ino INTEGER NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, offset INTEGER NOT NULL, pending_json TEXT NOT NULL, hash_n INTEGER NOT NULL DEFAULT 0, head_crc INTEGER NOT NULL DEFAULT 0, tail_crc INTEGER NOT NULL DEFAULT 0, ctime_ns INTEGER NOT NULL DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS oversized (doc TEXT NOT NULL, sid TEXT NOT NULL, offset INTEGER NOT NULL, size INTEGER NOT NULL, PRIMARY KEY(doc, offset))',
    'CREATE TABLE IF NOT EXISTS minute (doc TEXT NOT NULL, minute INTEGER NOT NULL, model TEXT NOT NULL, who TEXT NOT NULL, uncached INTEGER NOT NULL DEFAULT 0, cw5m INTEGER NOT NULL DEFAULT 0, cw1h INTEGER NOT NULL DEFAULT 0, cache_created_total INTEGER NOT NULL DEFAULT 0, cread INTEGER NOT NULL DEFAULT 0, out INTEGER NOT NULL DEFAULT 0, think INTEGER NOT NULL DEFAULT 0, usd REAL NOT NULL DEFAULT 0, priced INTEGER NOT NULL DEFAULT 0, unpriced INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(doc, minute, model, who))',
    'CREATE TABLE IF NOT EXISTS tools (doc TEXT NOT NULL, t REAL NOT NULL, name TEXT NOT NULL, server TEXT NOT NULL, n INTEGER NOT NULL, last_t REAL, PRIMARY KEY(doc, t, name, server))',
    'CREATE TABLE IF NOT EXISTS cmds (doc TEXT NOT NULL, t REAL, dur_ms REAL, head TEXT, err INTEGER)',
    'CREATE TABLE IF NOT EXISTS spans (doc TEXT NOT NULL, t0 REAL, t1 REAL, who TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS imgs (doc TEXT NOT NULL, t REAL, media TEXT, ref TEXT)',
    'CREATE TABLE IF NOT EXISTS usage_latest (doc TEXT NOT NULL, mid TEXT NOT NULL, minute INTEGER NOT NULL, model TEXT NOT NULL, who TEXT NOT NULL, signature TEXT NOT NULL, rates_json TEXT NOT NULL, priced INTEGER NOT NULL, usd REAL NOT NULL, PRIMARY KEY(doc, mid))',
    'CREATE TABLE IF NOT EXISTS usage_prices (doc TEXT NOT NULL, mid TEXT NOT NULL, model TEXT NOT NULL, speed TEXT NOT NULL, mode TEXT NOT NULL, rates_json TEXT NOT NULL, PRIMARY KEY(doc, mid, model, speed, mode))',
    'CREATE TABLE IF NOT EXISTS arts (doc TEXT NOT NULL, slug TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(doc, slug))',
    'CREATE TABLE IF NOT EXISTS plans (doc TEXT NOT NULL, path TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(doc, path))',
    # P1 model-health rollup (additive, like `plans`): one error row per API failure and the
    # last requested model per document. `t` is an epoch; `status` is the raw HTTP status or
    # NULL (a connection failure); `cls` is one of util.API_ERROR_CLASSES, never a message.
    'CREATE TABLE IF NOT EXISTS apierr (doc TEXT NOT NULL, t REAL NOT NULL, model TEXT NOT NULL, status INTEGER, cls TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS lastreq (doc TEXT PRIMARY KEY, model TEXT NOT NULL)',
)


# 4: the package rename. `plans`/`arts` rows hold absolute paths under the old package
# dir, so the first start after the move must rebuild the usage rollups too.
_SCHEMA_VERSION = '4'  # Rebuild cached synthetic usage rows from the source (adds the artifact rollup).
# `plans` is ADDITIVE: created by _SCHEMA's CREATE TABLE IF NOT EXISTS on an existing
# cache, and filled for transcripts already swept by the one-time _backfill_plans pass,
# so adding it never forces a whole-store rebuild.
_TABLES = ('ucur', 'oversized', 'minute', 'tools', 'cmds', 'spans', 'imgs',
           'usage_latest', 'usage_prices', 'arts', 'plans', 'apierr', 'lastreq')


def _ensure_schema(db):
    row = db.execute("SELECT value FROM cache_meta WHERE key='usage_schema_version'").fetchone()
    if row is None or row[0] != _SCHEMA_VERSION:
        for table in _TABLES:
            db.execute('DROP TABLE IF EXISTS ' + table)
        db.execute("INSERT OR REPLACE INTO cache_meta(key,value) VALUES('rebuilt_at', ?)", (str(time.time()),))
        db.execute("INSERT OR REPLACE INTO cache_meta(key,value) VALUES('usage_schema_version', ?)", (_SCHEMA_VERSION,))
        # The rebuilt cache has never been complete; an incomplete sweep is a first build again.
        db.execute("DELETE FROM cache_meta WHERE key='usage_ready_at'")
    for sql in _SCHEMA:
        db.execute(sql)


@contextlib.contextmanager
def _transaction():
    """Serialize in-process writers as well as cross-process recovery."""
    if not tindex.DB_LOCK.acquire(timeout=2):
        raise BlockingIOError('index writer busy')
    try:
        with _locked_transaction() as db:
            yield db
    finally:
        tindex.DB_LOCK.release()


@contextlib.contextmanager
def _locked_transaction():
    if sqlite3 is None:
        raise RuntimeError('sqlite unavailable')
    lock = tindex._lock_dbfile()
    if lock is None:
        raise tindex.NoFileLock(tindex.NO_FILE_LOCK)
    db = None
    try:
        db = sqlite3.connect(config.INDEX_DB, timeout=1)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('BEGIN IMMEDIATE')
        tindex.ensure_cache_meta(db)
        _ensure_schema(db)
        yield db
        db.commit()
    except sqlite3.Error as exc:
        if db is not None:
            db.close()
            db = None
        if tindex.is_corrupt(exc):
            try:
                tindex._quarantine(lock)
            except OSError:
                pass
        raise
    except BaseException:
        if db is not None:
            db.rollback()
        raise
    finally:
        if db is not None:
            db.close()
        if lock is not None:
            os.close(lock[0])


def _rates(model, speed):
    if not util.real_model(model):
        return {'valid': False, 'regular': None, 'long': None}
    regular = None if speed not in (None, 'standard') else util._price_for(model)
    version = util.model_version(util._COST_CTX_TAG_RE.sub('', model))
    long = util.PRICE_HAIKU55_LONG if regular and version == ('haiku', (5, 5)) else None
    return {'valid': True, 'regular': regular, 'long': long}


def _stored_rates(db, doc, mid, model, speed, mode):
    row = db.execute('SELECT rates_json FROM usage_prices WHERE doc=? AND mid=? AND model=? AND speed=? AND mode=?',
                     (doc, mid, model, speed, mode)).fetchone()
    if row:
        return json.loads(row[0])
    rates = _rates(model, speed) if mode == 'priced' else {'valid': False, 'regular': None, 'long': None}
    rates['mode'] = mode
    db.execute('INSERT INTO usage_prices(doc,mid,model,speed,mode,rates_json) VALUES(?,?,?,?,?,?)',
               (doc, mid, model, speed, mode, json.dumps(rates)))
    return rates


def _cost(counts, rates):
    if not rates['valid']:
        return -1, 0.0
    price = rates['regular']
    if price is None:
        return 0, 0.0
    if rates['long'] is not None and sum(counts[:4]) > 100000:
        price = rates['long']
    return 1, sum(n * p for n, p in zip(counts, price)) / 1e6


def _row(db, doc, minute, model, who):
    db.execute('INSERT OR IGNORE INTO minute(doc,minute,model,who) VALUES(?,?,?,?)', (doc, minute, model, who))


def _adjust_cost(db, doc, minute, model, who, priced, usd, direction):
    _row(db, doc, minute, model, who)
    db.execute('UPDATE minute SET usd=usd+?, priced=priced+?, unpriced=unpriced+? WHERE doc=? AND minute=? AND model=? AND who=?',
               (direction * usd if priced == 1 else 0, direction if priced == 1 else 0,
                direction if priced == 0 else 0, doc, minute, model, who))


def _apply_usage(db, doc, mid, timestamp, model, who, usage, speed=None, cost_mode='priced'):
    """Keep first token counts and replace the last cost for this message ID."""
    if not isinstance(usage, dict):
        return
    model = model if isinstance(model, str) else ''
    speed = 'standard' if speed in (None, 'standard') else 'fast'
    model_key = model + ' (fast)' if speed != 'standard' else model
    minute = int(timestamp // 60) * 60
    counts = util.cost_usage(usage)
    details = usage.get('output_tokens_details') or {}
    thinking = details.get('thinking_tokens') if isinstance(details, dict) else 0
    thinking = int(thinking) if isinstance(thinking, (int, float)) and not isinstance(thinking, bool) and thinking > 0 else 0
    signature = json.dumps([model, speed, cost_mode, *counts], separators=(',', ':'))
    old = db.execute('SELECT minute,model,who,signature,rates_json,priced,usd FROM usage_latest WHERE doc=? AND mid=?',
                     (doc, mid)).fetchone()
    if old and old[3] == signature and (old[0], old[1], old[2]) == (minute, model_key, who):
        return
    if old:
        _adjust_cost(db, doc, old[0], old[1], old[2], old[5], old[6], -1)
        old_base = old[1][:-7] if old[1].endswith(' (fast)') else old[1]
        old_speed = 'fast' if old[1].endswith(' (fast)') else 'standard'
        previous_rates = json.loads(old[4])
        same_price_source = ((old_base, old_speed) == (model, 'fast' if speed != 'standard' else 'standard')
                             and previous_rates.get('mode', 'priced') == cost_mode)
        rates = previous_rates if same_price_source else _stored_rates(db, doc, mid, model, speed, cost_mode)
    else:
        rates = _stored_rates(db, doc, mid, model, speed, cost_mode)
        _row(db, doc, minute, model_key, who)
        raw_created = usage.get('cache_creation_input_tokens')
        raw_created = int(raw_created) if isinstance(raw_created, (int, float)) and not isinstance(raw_created, bool) and raw_created > 0 else 0
        db.execute('UPDATE minute SET uncached=uncached+?,cw5m=cw5m+?,cw1h=cw1h+?,cache_created_total=cache_created_total+?,cread=cread+?,out=out+?,think=think+? WHERE doc=? AND minute=? AND model=? AND who=?',
                   (counts[0], counts[1], counts[2], raw_created, counts[3], counts[4], thinking, doc, minute, model_key, who))
    rates['mode'] = cost_mode
    priced, usd = _cost(counts, rates)
    _adjust_cost(db, doc, minute, model_key, who, priced, usd, 1)
    db.execute('INSERT OR REPLACE INTO usage_latest(doc,mid,minute,model,who,signature,rates_json,priced,usd) VALUES(?,?,?,?,?,?,?,?,?)',
               (doc, mid, minute, model_key, who, signature, json.dumps(rates), priced, usd))


_STATE = {'state': 'idle', 'docs': 0, 'oversized': 0, 'built_pct': 0, 'reason': '', 'swept_at': None}
ARTS_SEQ = 0   # bumps whenever a sweep inserted or updated an `arts` row (the events counter)
PLANS_SEQ = 0  # bumps whenever a sweep inserted or updated a `plans` row (the events counter)
APERR_SEQ = 0  # bumps whenever a sweep inserted a counted `apierr` row (drives the model-sources wake)
_APERR_RETENTION_S = 7 * 24 * 3600
_SWEEP_LOCK = threading.Lock()
_START_LOCK = threading.Lock()
_STARTED = False
_NEXT = 0
_LAST_BYTES = 0   # bytes the last sweep consumed of its budget, for the sweep log line
_SWEEP_LOG = util.SweepLog('usage')


def _cursor_crc(path, offset, n):
    if not n:
        return 0, 0
    with open(path, 'rb') as f:
        head = f.read(n)
        f.seek(offset - n)
        tail = f.read(n)
    if len(head) != n or len(tail) != n:
        raise OSError('usage cursor boundary changed')
    return zlib.crc32(head), zlib.crc32(tail)


def _clear_doc(db, doc, preserve_prices=False):
    global PLANS_SEQ
    for table in ('minute', 'tools', 'cmds', 'spans', 'imgs', 'usage_latest', 'oversized', 'ucur', 'arts', 'plans',
                  'apierr', 'lastreq'):
        cur = db.execute('DELETE FROM %s WHERE doc=?' % table, (doc,))
        if table == 'plans' and cur.rowcount:
            PLANS_SEQ += 1
    if not preserve_prices:
        db.execute('DELETE FROM usage_prices WHERE doc=?', (doc,))


def _apply_plan(db, doc, path, at):
    """Record one repo-plan write. Idempotent: an older write never moves `at` back."""
    global PLANS_SEQ
    if not isinstance(path, str) or not path or not os.path.isabs(path) \
            or len(path) > 1024 or not path.endswith('.md'):
        return
    at = _time(at)
    old = db.execute('SELECT at FROM plans WHERE doc=? AND path=?', (doc, path)).fetchone()
    if old and old[0] >= at:
        return
    db.execute('INSERT INTO plans(doc,path,at) VALUES(?,?,?) '
               'ON CONFLICT(doc,path) DO UPDATE SET at=MAX(at,excluded.at)', (doc, path, at))
    PLANS_SEQ += 1


def _time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and value not in (float('inf'), float('-inf')):
        return float(value)
    return 0.0


def _apply_events(db, doc, sid, who, events):
    global ARTS_SEQ, APERR_SEQ
    health = config.model_health()
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get('kind')
        if kind == 'identity':
            value = event.get('sid')
            if isinstance(value, str) and value:
                sid = value
        elif kind == 'usage':
            _apply_usage(db, doc, str(event.get('mid') or ''), _time(event.get('time')),
                         event.get('model') or '', who, event.get('usage'), event.get('speed'),
                         event.get('cost_mode') or 'priced')
            # P1: a later successful response for the last requested model clears its prior
            # error rows. The request model comes from the durable `lastreq` row, so this also
            # holds when the request and its success landed in different sweeps.
            if health:
                row = db.execute('SELECT model FROM lastreq WHERE doc=?', (doc,)).fetchone()
                if row and row[0]:
                    db.execute('DELETE FROM apierr WHERE doc=? AND model=?', (doc, row[0]))
        elif kind == 'lastreq':
            if health and isinstance(event.get('model'), str) and event.get('model'):
                db.execute('INSERT INTO lastreq(doc,model) VALUES(?,?) '
                           'ON CONFLICT(doc) DO UPDATE SET model=excluded.model',
                           (doc, event.get('model')))
        elif kind == 'apierr':
            if health:
                cls = event.get('cls')
                if cls in ('rate_limited', 'key_rejected'):
                    continue               # never count: throttling and bad keys aren't routability
                at = _time(event.get('time'))
                model = event.get('model') if isinstance(event.get('model'), str) else ''
                status = event.get('status')
                db.execute('INSERT INTO apierr(doc,t,model,status,cls) VALUES(?,?,?,?,?)',
                           (doc, at, model, status, cls))
                APERR_SEQ += 1
        elif kind == 'billing':
            minute = int(_time(event.get('time')) // 60) * 60
            model = event.get('model') if isinstance(event.get('model'), str) else ''
            usd = _time(event.get('usd'))
            _row(db, doc, minute, model, who)
            db.execute('UPDATE minute SET usd=usd+?,priced=priced+1 WHERE doc=? AND minute=? AND model=? AND who=?',
                       (usd, doc, minute, model, who))
        elif kind == 'tool':
            name = event.get('name')
            server = event.get('server') or ''
            if isinstance(name, str) and isinstance(server, str):
                at = _time(event.get('time'))
                db.execute('INSERT INTO tools(doc,t,name,server,n,last_t) VALUES(?,?,?,?,1,?) '
                           'ON CONFLICT(doc,t,name,server) DO UPDATE SET n=n+1,last_t=MAX(last_t,excluded.last_t)',
                           (doc, at, name, server, at))
        elif kind == 'command':
            db.execute('INSERT INTO cmds(doc,t,dur_ms,head,err) VALUES(?,?,?,?,?)',
                       (doc, _time(event.get('time')), event.get('dur_ms'), event.get('head'), int(bool(event.get('err')))))
            db.execute('DELETE FROM cmds WHERE doc=? AND rowid IN '
                       '(SELECT rowid FROM cmds WHERE doc=? ORDER BY t DESC, rowid DESC LIMIT -1 OFFSET 5000)', (doc, doc))
        elif kind == 'span':
            db.execute('INSERT INTO spans(doc,t0,t1,who) VALUES(?,?,?,?)',
                       (doc, _time(event.get('t0')), _time(event.get('t1')), who))
        elif kind == 'image':
            db.execute('INSERT INTO imgs(doc,t,media,ref) VALUES(?,?,?,?)',
                       (doc, _time(event.get('time')), event.get('media'), json.dumps(event.get('ref'))))
        elif kind == 'oversized':
            db.execute('INSERT OR REPLACE INTO oversized(doc,sid,offset,size) VALUES(?,?,?,?)',
                       (doc, sid, int(event['offset']), int(event['size'])))
        elif kind == 'artifact':
            slug = event.get('slug')
            url = event.get('url') if isinstance(event.get('url'), str) else ''
            if not isinstance(slug, str) or not slug or not url.startswith('https://claude.ai/'):
                continue
            at = event.get('at')
            at = _time(at if isinstance(at, (int, float)) and not isinstance(at, bool) else event.get('time'))
            title = event.get('title') if isinstance(event.get('title'), str) else ''
            title = ' '.join(title.split())[:200]
            old = db.execute('SELECT at,title,url FROM arts WHERE doc=? AND slug=?', (doc, slug)).fetchone()
            if old and (at or 0) < old[0]:
                continue                     # an older copy never overwrites the newer one
            title = title or (old[1] if old else '')
            url = url or (old[2] if old else '')
            db.execute('INSERT OR REPLACE INTO arts(doc,slug,title,url,at) VALUES(?,?,?,?,?)',
                       (doc, slug, title, url, at or 0.0))
            ARTS_SEQ += 1
        elif kind == 'plan':
            _apply_plan(db, doc, event.get('path'), event.get('time'))
    return sid


def _plan_line(raw, pending):
    """Cheap prefilter for the one-time backfill: only a line that can carry a repo-plan
    tool_use, or a tool_result that closes one already pending, is parsed."""
    if b'.md' in raw and (b'"Write"' in raw or b'"Edit"' in raw
                          or b'"MultiEdit"' in raw or b'"Bash"' in raw):
        return True
    uses = pending.get('uses') if isinstance(pending, dict) else None
    return bool(uses) and b'"tool_result"' in raw and \
        any(isinstance(v, dict) and v.get('plan') for v in uses.values())


def _backfill_plans(db, max_bytes, deadline, record_budget=None):
    """One-time pass: fill the `plans` rollup for transcripts the live sweep already read,
    within this sweep's own byte/time budget. Cursor in cache_meta."""
    if max_bytes < (1 << 20):
        return 0                         # too little left to advance a cursor safely
    docs = db.execute('SELECT doc, sid, provider, path, offset FROM ucur ORDER BY doc').fetchall()
    if not docs:
        db.execute("INSERT OR REPLACE INTO cache_meta(key,value) VALUES('plans_backfill_done','1')")
        return 0
    from .providers import claude as _claude
    blobs = getattr(_claude, '_BLOB_TYPES', ())
    meta = dict(db.execute("SELECT key,value FROM cache_meta WHERE key IN "
                           "('plans_backfill_doc','plans_backfill_off','plans_backfill_done')"))
    if meta.get('plans_backfill_done') == '1':
        return 0                         # already complete: never re-read the corpus
    start_doc = meta.get('plans_backfill_doc')
    off = int(meta.get('plans_backfill_off') or 0)
    at = next((i for i, r in enumerate(docs) if r[0] == start_doc), 0)
    used = 0
    while at < len(docs):
        doc, sid, provider, path, end = docs[at]
        if provider != '':               # only Claude transcripts carry repo-plan writes
            at += 1
            off = 0
            continue
        if off >= end:
            at += 1
            off = 0
            continue
        if used >= max_bytes or time.monotonic() >= deadline:
            break
        pos = off
        pending = {}
        number = 0
        try:
            fh = open(path, 'rb')
        except OSError:
            at += 1
            off = 0
            continue
        try:
            # Re-read a small window before the cursor so a tool_use whose tool_result
            # straddles a sweep boundary is still paired (re-emits are idempotent).
            scan_from = max(0, off - (128 << 10)) if off else 0
            lines = util.complete_lines(fh, scan_from, end, chunk=1 << 20)
            while True:
                try:
                    raw, pos = next(lines)
                except StopIteration:
                    break
                used += len(raw) + 1
                if record_budget is not None and len(raw) + 1 > record_budget:
                    number += 1
                    if used >= max_bytes or time.monotonic() >= deadline:
                        break
                    continue
                if _plan_line(raw, pending):
                    try:
                        row = json.loads(raw.decode('utf-8'))
                    except (ValueError, UnicodeError):
                        row = None
                    if isinstance(row, dict) and row.get('type') not in blobs:
                        for ev in _claude._usage_line_events(row, number, pos, pending):
                            if ev.get('kind') == 'plan':
                                _apply_plan(db, doc, ev.get('path'), ev.get('time'))
                number += 1
                if used >= max_bytes or time.monotonic() >= deadline:
                    break
        finally:
            fh.close()
        off = max(off, pos)              # the look-back window never moves the cursor back
        if off >= end:
            at += 1
            if at >= len(docs):
                break                    # last document done: keep the cursor at its end
            off = 0
        else:
            break                            # budget/deadline hit mid-document
    if at < len(docs):
        db.execute("INSERT OR REPLACE INTO cache_meta(key,value) VALUES('plans_backfill_doc',?)",
                   (docs[at][0],))
        db.execute("INSERT OR REPLACE INTO cache_meta(key,value) VALUES('plans_backfill_off',?)",
                   (str(off),))
    else:
        db.execute("INSERT OR REPLACE INTO cache_meta(key,value) VALUES('plans_backfill_done','1')")
    return used


def sweep(budget_bytes=50 << 20, budget_s=2.0):
    """Accumulate one bounded pass; SQLite tables are independent of FTS."""
    global _NEXT, _LAST_BYTES
    if sqlite3 is None:
        _STATE.update(state='unavailable', reason='sqlite unavailable')
        return dict(_STATE)
    if not _SWEEP_LOCK.acquire(blocking=False):
        # ponytail: only the worker thread sweeps today, so this keeps the last _LAST_BYTES; move the reset above if a second caller appears.
        return dict(_STATE)
    _LAST_BYTES = 0
    try:
        from . import registry
        budget = remaining = max(0, min(int(budget_bytes), 50 << 20))
        window = min(128, budget // 16)
        record_budget = max(1, budget - 4 * window)
        deadline = time.monotonic() + max(0, min(float(budget_s), 2.0))
        docs = []
        for provider in registry.PROVIDERS:
            rows = provider.usage_docs()
            if rows is not None:
                docs.extend((provider, *row) for row in rows)
        if len({row[1] for row in docs}) != len(docs):
            _STATE.update(state='unavailable', reason='duplicate document ids')
            return dict(_STATE)
        at = _NEXT % len(docs) if docs else 0
        if docs:
            docs = docs[at:] + docs[:at]
        next_at = None
        incomplete = False
        pre = APERR_SEQ
        with _transaction() as db:
            current = {row[1] for row in docs}
            # Preserve old path-matched cursors until each bounded migration runs.
            legacy = {(provider, path, who): doc for doc, provider, path, who in
                      db.execute('SELECT doc,provider,path,who FROM ucur')}
            keep = {legacy.get((p.prefix, path, who)) for p, doc, sid, path, who in docs}
            for (doc,) in db.execute('SELECT doc FROM ucur UNION SELECT doc FROM usage_prices').fetchall():
                if doc not in current and doc not in keep:
                    _clear_doc(db, doc)
            for position, (provider, doc, sid, path, who) in enumerate(docs):
                if time.monotonic() >= deadline or remaining <= 0:
                    incomplete = True
                    if next_at is None:
                        next_at = (at + position) % len(docs)
                    break
                db.execute('SAVEPOINT usage_doc')
                try:
                    st = os.stat(path)
                    previous = legacy.get((provider.prefix, path, who))
                    if previous and previous != doc and previous not in current:
                        for table in _TABLES:
                            db.execute('UPDATE OR IGNORE %s SET doc=? WHERE doc=?' % table, (doc, previous))
                        _clear_doc(db, previous)
                    old = db.execute('SELECT path,dev,ino,size,mtime_ns,offset,pending_json,hash_n,head_crc,tail_crc,ctime_ns FROM ucur WHERE doc=?', (doc,)).fetchone()
                    if old and old[:5] == (path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) and old[10] == st.st_ctime_ns and old[5] >= st.st_size:
                        if 'skip_start' in json.loads(old[6]):
                            incomplete = True
                        continue
                    rewrite = bool(old and (old[0] != path or old[1:3] != (st.st_dev, st.st_ino)
                                   or st.st_size < old[5] or st.st_mtime_ns < old[4]
                                   or (old[3] == st.st_size and (old[4] != st.st_mtime_ns or old[10] != st.st_ctime_ns))
                                   or (getattr(provider, 'usage_rewrites', False) and old[3:5] != (st.st_size, st.st_mtime_ns))))
                    if old and not rewrite and old[5]:
                        n = old[7]
                        if not n:
                            rewrite = True  # no trustworthy saved boundary: rebuild safely
                        elif remaining < 2 * n:
                            incomplete = True
                            if next_at is None:
                                next_at = (at + position) % len(docs)
                            continue
                        else:
                            remaining -= 2 * n
                            rewrite = _cursor_crc(path, old[5], n) != (old[8], old[9])
                    if rewrite:
                        _clear_doc(db, doc, preserve_prices=True)
                    offset = 0 if rewrite or not old else old[5]
                    pending = {} if rewrite or not old else json.loads(old[6])
                    reserve = min(remaining, 2 * window)
                    amount = min(max(0, remaining - reserve), record_budget, max(0, st.st_size - offset))
                    if not amount and st.st_size > offset:
                        incomplete = True
                        if next_at is None:
                            next_at = (at + position) % len(docs)
                        continue
                    remaining -= amount  # failed reads still consume the sweep budget
                    new_offset, pending, events, restart = provider.usage_events(
                        path, offset, pending, max_bytes=amount, deadline=deadline, record_budget=record_budget)
                    if restart:
                        _clear_doc(db, doc, preserve_prices=True)
                        incomplete = True
                        continue
                    jump = new_offset - offset
                    if new_offset < offset or new_offset > st.st_size or (jump > amount and not getattr(provider, 'usage_rewrites', False)):
                        incomplete = True
                        continue
                    n = min(window, new_offset)
                    remaining -= 2 * n
                    head_crc, tail_crc = _cursor_crc(path, new_offset, n)
                    sid = _apply_events(db, doc, sid, who, events)
                    db.execute('INSERT OR REPLACE INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json,hash_n,head_crc,tail_crc,ctime_ns) '
                               'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                               (doc, sid, provider.prefix, who, path, st.st_dev, st.st_ino, st.st_size,
                                st.st_mtime_ns, new_offset, json.dumps(pending, separators=(',', ':')),
                                n, head_crc, tail_crc, st.st_ctime_ns))
                    if new_offset < st.st_size or 'skip_start' in pending:
                        incomplete = True
                        if next_at is None:
                            next_at = (at + position) % len(docs)
                except (OSError, ValueError, TypeError, KeyError):
                    db.execute('ROLLBACK TO usage_doc')
                    incomplete = True
                finally:
                    db.execute('RELEASE usage_doc')
            if next_at is not None:
                _NEXT = next_at
            try:
                remaining -= _backfill_plans(db, max(0, remaining), deadline, record_budget)
            except Exception:
                pass  # best-effort backfill: the live sweep already covers new lines
            skipped = db.execute('SELECT COUNT(*) FROM oversized').fetchone()[0]
            cursors = db.execute('SELECT size,offset,pending_json FROM ucur').fetchall()
            count = len(cursors)
            done = sum(offset >= size and 'skip_start' not in json.loads(pending)
                       for size, offset, pending in cursors)
            # Same split as the index: after a first complete build, an incomplete sweep
            # (a live transcript mid-write, a deadline) is catching up, not building.
            ready_before = db.execute("SELECT 1 FROM cache_meta WHERE key='usage_ready_at'").fetchone() is not None
            if not incomplete:
                db.execute("INSERT OR IGNORE INTO cache_meta(key,value) VALUES('usage_ready_at', ?)", (str(time.time()),))
            # Retention runs after the doc loop so a row inserted this sweep with an old
            # `t` (a re-emitted historical error) is removed in the same commit.
            db.execute('DELETE FROM apierr WHERE t < ?', (time.time() - _APERR_RETENTION_S,))
        if APERR_SEQ != pre:
            # A sweep that recorded new error rows only sets the model-sources wake event;
            # the thread (P2/P4) decides whether anything needs doing.
            m = sys.modules.get("bob.models")
            if m is not None:
                m.sources_wake("apierr")
        pct = round(100 * done / len(docs)) if docs else 100
        if incomplete:
            pct = min(pct, 99)
        _LAST_BYTES = budget - max(0, remaining)
        state = 'ready' if not incomplete else ('stale' if ready_before else 'building')
        _STATE.update(state=state, docs=count, oversized=skipped,
                      built_pct=pct, reason='', swept_at=time.time())
    except tindex.NoFileLock:
        _STATE.update(state='unavailable', reason=tindex.NO_FILE_LOCK)
    except BlockingIOError:
        _STATE.update(state='busy', reason='busy')
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        _STATE.update(state='unavailable', reason=type(exc).__name__)
    finally:
        _SWEEP_LOCK.release()
    return dict(_STATE)


def status():
    """The cache's last sweep result, for setup health; never opens the database."""
    if tindex.fcntl is None:
        return dict(_STATE, state='unavailable', reason=tindex.NO_FILE_LOCK)
    return dict(_STATE)


def rollups(since, until):
    """Read the available rollups without creating a database or schema."""
    result = {'minutes': [], 'tools': [], 'commands': [], 'spans': [], 'images': [],
              'oversized': 0, 'rebuilt_at': None, 'built_pct': _STATE['built_pct'], 'note': '', 'sources': {}, 'series': []}
    if tindex.fcntl is None or _STATE.get('reason') == tindex.NO_FILE_LOCK:
        result['note'] = 'Usage cache unavailable: ' + tindex.NO_FILE_LOCK + '.'
        return result
    if sqlite3 is None or not os.path.isfile(config.INDEX_DB) or os.path.islink(config.INDEX_DB):
        result['note'] = 'Usage cache is not available.'
        return result
    from urllib.parse import quote
    try:
        db = sqlite3.connect('file:' + quote(os.path.abspath(config.INDEX_DB)) + '?mode=ro', uri=True, timeout=1)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN')  # one snapshot across the schema check and all rollups
            version = db.execute("SELECT value FROM cache_meta WHERE key='usage_schema_version'").fetchone()
            if version is None or version[0] != _SCHEMA_VERSION:
                raise ValueError('stale usage schema')
            def rows(sql, args):
                return [dict(row) for row in db.execute(sql, args)]
            result['minutes'] = rows('SELECT u.sid,m.* FROM minute m JOIN ucur u ON u.doc=m.doc '
                                     'WHERE m.minute>=? AND m.minute<=?', (since, until))
            result['tools'] = rows('SELECT u.sid,t.name,t.server,SUM(t.n) AS n,MAX(t.last_t) AS last_t '
                                   'FROM tools t JOIN ucur u ON u.doc=t.doc WHERE t.t>=? AND t.t<=? '
                                   'GROUP BY u.sid,t.name,t.server', (since, until))
            result['commands'] = rows('SELECT u.sid,c.t,c.dur_ms,c.head,c.err FROM cmds c JOIN ucur u ON u.doc=c.doc '
                                      'WHERE c.t>=? AND c.t<=?', (since, until))
            result['spans'] = rows('SELECT u.sid,s.t0,s.t1,s.who FROM spans s JOIN ucur u ON u.doc=s.doc '
                                   'WHERE s.t1>=? AND s.t0<=?', (since, until))
            result['images'] = rows('SELECT u.sid,i.t,i.media,i.ref FROM imgs i JOIN ucur u ON u.doc=i.doc '
                                    'WHERE i.t>=? AND i.t<=?', (since, until))
            result['oversized'] = db.execute('SELECT COUNT(*) FROM oversized').fetchone()[0]
            result['sources'] = {row['sid']: {'provider': row['provider'], 'path': row['path']}
                                 for row in db.execute("SELECT sid,provider,path FROM ucur WHERE who=''")}
            result['series'] = [(row['model'], row['who']) for row in
                                db.execute('SELECT DISTINCT model,who FROM minute ORDER BY model,who')]
            marker = db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone()
            result['rebuilt_at'] = float(marker[0]) if marker else None
        finally:
            db.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        result.update(minutes=[], tools=[], commands=[], spans=[], images=[], sources={}, series=[],
                      oversized=0, rebuilt_at=None, note='Usage cache is not ready.')
    return result


def _arts_iso(epoch):
    """Epoch seconds -> the detail shape's ISO-8601 UTC `at` string."""
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(epoch, _dt.timezone.utc).isoformat().replace('+00:00', 'Z')
    except (OverflowError, OSError, ValueError):
        return ''


def _read_snapshot(sql, args=()):
    """Run one read-only query against the cache; None when it is missing or stale."""
    if sqlite3 is None or not os.path.isfile(config.INDEX_DB) or os.path.islink(config.INDEX_DB):
        return None
    from urllib.parse import quote
    try:
        db = sqlite3.connect('file:' + quote(os.path.abspath(config.INDEX_DB)) + '?mode=ro', uri=True, timeout=1)
        try:
            version = db.execute("SELECT value FROM cache_meta WHERE key='usage_schema_version'").fetchone()
            if version is None or version[0] != _SCHEMA_VERSION:
                return None
            return db.execute(sql, args).fetchall()
        finally:
            db.close()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return None


def artifacts_by_session(limit_per=20):
    """{sid: [artifact entry, newest first]} plus {sid: total}, read-only. `({}, {})` when
    the cache is missing or stale. Entries share the detail shape {slug, title, url, at}."""
    rows = _read_snapshot(
        'SELECT u.sid, a.slug, a.title, a.url, MAX(a.at) AS at FROM arts a '
        'JOIN ucur u ON u.doc=a.doc GROUP BY u.sid,a.slug')
    if not rows:
        return {}, {}
    by_session, totals = {}, {}
    for sid, slug, title, url, at in rows:
        if not isinstance(sid, str) or not sid or not isinstance(slug, str) or not slug:
            continue
        if not isinstance(url, str) or not url.startswith('https://claude.ai/'):
            continue
        totals[sid] = totals.get(sid, 0) + 1
        by_session.setdefault(sid, []).append(
            {'slug': slug, 'title': title if isinstance(title, str) else '', 'url': url, 'at': _arts_iso(at)})
    for sid, entries in by_session.items():
        entries.sort(key=lambda e: e['at'] or '', reverse=True)
        del entries[limit_per:]
    return by_session, totals


def plan_paths_by_session():
    """{sid: [(absolute repo-plan path, last write epoch)]}, read-only. `{}` when the
    cache is missing or stale."""
    rows = _read_snapshot('SELECT u.sid, p.path, MAX(p.at) AS at FROM plans p '
                          'JOIN ucur u ON u.doc=p.doc GROUP BY u.sid, p.path')
    out = {}
    for sid, path, at in rows or []:
        if not isinstance(sid, str) or not sid or not isinstance(path, str) or not path:
            continue
        out.setdefault(sid, []).append((path, _time(at)))
    return out


def artifact_count():
    """Every distinct artifact slug in the rollup (one artifact edited across sessions
    counts once); 0 when the cache is missing/stale."""
    rows = _read_snapshot('SELECT COUNT(*) FROM (SELECT DISTINCT a.slug FROM arts a '
                          'JOIN ucur u ON u.doc=a.doc)')
    return int(rows[0][0]) if rows else 0


def api_errors(since):
    """The error rollup the model-health seam (P2) reads: every counted `apierr` row at or
    after `since` as `{t, model, status, cls, sid}` (the session whose transcript holds it), plus the largest `t` (a memo key for the
    consumer). Read-only and contentless — never a message. `([], 0.0)` when the cache is
    missing or stale."""
    rows = _read_snapshot('SELECT a.t, a.model, a.status, a.cls, u.sid FROM apierr a '
                          'LEFT JOIN ucur u ON u.doc=a.doc WHERE a.t>=? ORDER BY a.t', (since,))
    if not rows:
        return [], 0.0
    out = []
    max_t = 0.0
    for t, model, status, cls, sid in rows:
        t = _time(t)
        max_t = max(max_t, t)
        out.append({'t': t, 'model': model if isinstance(model, str) else '',
                    'status': status, 'cls': cls if isinstance(cls, str) else '',
                    'sid': sid if isinstance(sid, str) else ''})
    return out, max_t


def start():
    """Start at most one background accumulator in this process."""
    global _STARTED
    if sqlite3 is None:
        return False
    with _START_LOCK:
        if _STARTED:
            return False
        _STARTED = True
    def run():
        while True:
            started = time.monotonic()
            try:
                sweep()
            except Exception as exc:
                _STATE.update(state='unavailable', reason=type(exc).__name__)
            try:
                _SWEEP_LOG.after(dict(_STATE), started, nbytes=_LAST_BYTES)
            except Exception:
                pass  # a logging bug must never stop the worker
            time.sleep(30)
    try:
        threading.Thread(target=run, name='usage-acc', daemon=True).start()
    except RuntimeError:
        with _START_LOCK:
            _STARTED = False
        return False
    return True

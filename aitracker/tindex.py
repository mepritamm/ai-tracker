"""Private, rebuildable contentless search index.

Providers enumerate documents and extract within a byte budget. Search uses FTS
candidates plus a direct scan of changed, unindexed and ambiguous documents;
it falls back to a full scan when the index or candidate coverage is unsafe.
"""
import contextlib
from collections import Counter
import os
import stat
import threading
import time

try:
    import sqlite3
except ImportError:  # Python builds without sqlite must keep searching by scan.
    sqlite3 = None

try:
    import fcntl
except ImportError:
    fcntl = None

from . import config, util
from .providers.base import DirectScanRequired

SCHEMA = 1
_DIRECT_SCAN_CAP = 2000  # same bound as providers' indexed candidate scans
NO_FILE_LOCK = 'no file locking on this platform'


class NoFileLock(OSError):
    pass


_INTERVAL = 30
_LOCK = threading.Lock()
DB_LOCK = threading.Lock()
_STARTED = False
_PROBE = None
_STATE = {"state": "idle", "docs": 0, "total": 0, "pending": 0, "bytes_indexed": 0, "built_pct": 0,
          "reason": "not built", "swept_at": None}
_SEARCH = threading.local()
_SWEEP_LOG = util.SweepLog('index')


@contextlib.contextmanager
def search_report():
    """Capture one request's index usage without crossing request threads."""
    previous = getattr(_SEARCH, 'report', None)
    report = {'used': False, 'scan': False, 'truncated': False}
    _SEARCH.report = report
    try:
        yield report
    finally:
        _SEARCH.report = previous


def note_search(used, truncated=False):
    report = getattr(_SEARCH, 'report', None)
    if report is not None:
        report['used'] = report['used'] or used
        report['scan'] = report['scan'] or not used
        report['truncated'] = report['truncated'] or truncated


def available():
    global _PROBE
    if _PROBE is None:
        if sqlite3 is None:
            _PROBE = (False, "sqlite unavailable")
        else:
            try:
                with sqlite3.connect(":memory:") as db:
                    # contentless_delete permits removal without retaining source text.
                    db.execute("CREATE VIRTUAL TABLE f USING fts5(body, content='', contentless_delete=1, tokenize='trigram remove_diacritics 1')")
                _PROBE = (True, "")
            except sqlite3.Error:
                _PROBE = (False, "fts5 trigram or contentless deletion unavailable")
    return _PROBE


def ensure_cache_meta(db):
    """Mark cache initialization, including rebuilds that leave no quarantine file."""
    db.execute('CREATE TABLE IF NOT EXISTS cache_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    # An empty cache cannot distinguish first use from deletion; mark both honestly.
    db.execute("INSERT OR IGNORE INTO cache_meta(key,value) VALUES('rebuilt_at', ?)", (str(time.time()),))


def _writer():
    path = config.INDEX_DB
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    db = sqlite3.connect(path, timeout=1)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        ensure_cache_meta(db)
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version != SCHEMA:
            db.execute('DROP TABLE IF EXISTS fts')
            db.execute('DROP TABLE IF EXISTS chunk')
            db.execute('DROP TABLE IF EXISTS docs')
            # The rebuilt index has never been complete; a cut-short sweep is a first build again.
            db.execute("DELETE FROM cache_meta WHERE key='index_ready_at'")
        db.execute('CREATE TABLE IF NOT EXISTS docs (id INTEGER PRIMARY KEY, provider TEXT NOT NULL, sid TEXT NOT NULL UNIQUE, path TEXT NOT NULL, ino INTEGER NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, offset INTEGER NOT NULL, complete INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS chunk (rowid INTEGER PRIMARY KEY, doc INTEGER NOT NULL)')
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(body, content='', contentless_delete=1, tokenize='trigram remove_diacritics 1')")
        db.execute('PRAGMA user_version=%d' % SCHEMA)
        db.commit()
        return db
    except BaseException:
        db.close()
        raise


def is_corrupt(exc):
    """Classify SQLite corruption on both pre-3.11 and newer Python."""
    code = getattr(exc, 'sqlite_errorcode', None)
    if code is not None:
        return code & 0xff in (11, 26)
    message = str(exc).lower()
    return 'malformed' in message or 'not a database' in message


def _lock_dbfile():
    """Serialize tracker writers on the parent directory, without an extra file.

    Locking the database file itself conflicts with SQLite's locks on macOS.
    """
    if fcntl is None:
        return None
    directory = os.path.dirname(os.path.abspath(config.INDEX_DB))
    lockfd = os.open(directory, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        fcntl.flock(lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fd = os.open(config.INDEX_DB, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise OSError('index is not a regular file')
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        return lockfd, info.st_dev, info.st_ino
    except BaseException:
        os.close(lockfd)
        raise


def _quarantine(lock):
    """Quarantine only the corrupt file identified under the directory lock."""
    if lock is None:
        return False
    path = config.INDEX_DB
    current = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(current.st_mode) or (current.st_dev, current.st_ino) != lock[1:]:
        return False
    for suffix in ('.bad', '-wal', '-shm'):
        if os.path.islink(path + suffix):
            return False
    for suffix in ('-wal', '-shm'):
        try:
            os.unlink(path + suffix)
        except FileNotFoundError:
            pass
    os.replace(path, path + '.bad')
    return True


def _remove_chunks(db, doc):
    db.execute('DELETE FROM fts WHERE rowid IN (SELECT rowid FROM chunk WHERE doc=?)', (doc,))
    db.execute('DELETE FROM chunk WHERE doc=?', (doc,))


def _providers():
    from . import registry
    return registry.PROVIDERS


def _readiness(rows_by_provider, enumerated, ambiguous, ready_before):
    """Ready means every known document is complete as of the last sweep that touched it.

    rows_by_provider: {prefix: {sid: complete}} for every provider that counts this sweep;
    enumerated: {prefix: set(unique sid)} for the providers listed this sweep; ambiguous: the
    number of duplicate ids (always scanned, so always done). A provider in rows_by_provider but
    not in enumerated was never reached: its document set is known only from its existing rows,
    which count only once the index has been ready before. Returns
    (state, done, total, pending, built_pct).
    """
    done = total = ambiguous
    pending = 0
    unreached = False
    for prefix, rows in rows_by_provider.items():
        if prefix in enumerated:
            sids = enumerated[prefix]
            values = [rows.get(sid) for sid in sids]
        else:
            unreached = True
            if not ready_before:
                continue
            values = list(rows.values())
        for complete in values:
            total += 1
            if complete:
                done += 1
            else:
                pending += 1
    if unreached and not ready_before:
        state = 'building'
    elif pending == 0:
        state = 'ready'
    elif ready_before:
        state = 'stale'
    else:
        state = 'building'
    pct = round(100 * done / total) if total else (0 if state == 'building' else 100)
    if state != 'ready':
        pct = min(pct, 99)
    return state, done, total, pending, pct


def sweep(budget_bytes=50 << 20, budget_s=2.0):
    """Index one bounded pass. This is called by the worker, never a handler."""
    ok, reason = available()
    if not ok:
        _STATE.update(state='unavailable', reason=reason)
        return status()
    if not _LOCK.acquire(blocking=False):
        return status()
    db = None
    fd = None
    db_locked = False
    try:
        db_locked = DB_LOCK.acquire(timeout=2)
        if not db_locked:
            raise BlockingIOError('index writer busy')
        deadline = time.monotonic() + min(2.0, max(0, budget_s))
        budget = remaining = max(0, min(int(budget_bytes), 50 << 20))
        fd = _lock_dbfile()
        if fd is None:
            raise NoFileLock(NO_FILE_LOCK)
        db = _writer()
        counted = []  # providers whose documents count toward readiness
        enumerated = {}
        ambiguous = 0
        providers = list(_providers())
        for index, provider in enumerate(providers):
            if time.monotonic() >= deadline:
                counted.extend(providers[index:])  # unreached: known only by their existing rows
                break
            docs = provider.index_docs()
            if docs is None:
                continue
            docs = list(docs)
            counts = Counter(sid for sid, _ in docs)
            current = {sid for sid in counts if counts[sid] == 1}
            counted.append(provider)
            enumerated[provider.prefix] = current
            ambiguous += sum(n for n in counts.values() if n > 1)
            for doc_id, sid in db.execute('SELECT id,sid FROM docs WHERE provider=?', (provider.prefix,)).fetchall():
                if sid not in current:
                    _remove_chunks(db, doc_id)
                    db.execute('DELETE FROM docs WHERE id=?', (doc_id,))
            for sid, path in docs:
                if counts[sid] > 1:
                    continue  # ambiguous IDs are always scanned, never indexed
                if time.monotonic() >= deadline or remaining <= 0:
                    continue
                try:
                    st = os.stat(path)
                    old = db.execute('SELECT id,path,ino,size,mtime_ns,offset,complete FROM docs WHERE sid=? AND provider=?', (sid, provider.prefix)).fetchone()
                    if old and old[1:5] == (path, st.st_ino, st.st_size, st.st_mtime_ns) and old[6]:
                        continue
                    restart = bool(old and (old[6] == 2 or old[1] != path or old[2] != st.st_ino or st.st_size < old[5] or
                                            (old[3] == st.st_size and old[4] != st.st_mtime_ns)))
                    offset = 0 if restart or not old else old[5]
                    amount = min(remaining, max(0, st.st_size - offset))
                    if not amount and st.st_size:
                        continue
                    remaining -= amount  # failed extracts also consumed the read budget
                    forced_scan = False
                    try:
                        new_offset, texts, provider_restart = provider.index_text(path, offset, st.st_ino, amount, deadline)
                    except DirectScanRequired:
                        # Keep the path-derived ID so the matcher can read the file
                        # and emit the actual session ID without losing coverage.
                        new_offset, texts, provider_restart, forced_scan = offset, [], False, True
                    except (ValueError, TypeError):
                        # A document the provider can't parse would stay pending forever and hold
                        # the first build at "building"; if the file is stable, scan it directly
                        # instead. One that changed during the read is mid-write: retry it.
                        now = os.stat(path)
                        if (now.st_ino, now.st_size, now.st_mtime_ns) != (st.st_ino, st.st_size, st.st_mtime_ns):
                            continue
                        new_offset, texts, provider_restart, forced_scan = offset, [], False, True
                    if provider_restart:
                        if old:
                            _remove_chunks(db, old[0])
                            db.execute('DELETE FROM docs WHERE id=?', (old[0],))
                        continue
                    if new_offset < offset or new_offset - offset > amount:
                        continue
                    end = os.stat(path)
                    stable = (st.st_ino, st.st_size, st.st_mtime_ns) == (end.st_ino, end.st_size, end.st_mtime_ns)
                    # An unkeyable document or one that cannot fit in a sweep
                    # must not stall its provider: scan it directly at query time.
                    skipped = stable and (forced_scan or
                                          (amount > 0 and new_offset == offset and st.st_size - offset >= budget))
                    if skipped:
                        new_offset, texts = st.st_size, []
                    complete = 2 if skipped else int(stable and new_offset == st.st_size)
                    if old:
                        doc_id = old[0]
                        if restart or skipped:
                            _remove_chunks(db, doc_id)
                        db.execute('UPDATE docs SET path=?,ino=?,size=?,mtime_ns=?,offset=?,complete=? WHERE id=?',
                                   (path, st.st_ino, st.st_size, st.st_mtime_ns, new_offset, int(complete), doc_id))
                    else:
                        cur = db.execute('INSERT INTO docs(provider,sid,path,ino,size,mtime_ns,offset,complete) VALUES(?,?,?,?,?,?,?,?)',
                                         (provider.prefix, sid, path, st.st_ino, st.st_size, st.st_mtime_ns, new_offset, int(complete)))
                        doc_id = cur.lastrowid
                    for text in texts:
                        if isinstance(text, str) and text:
                            row = db.execute('INSERT INTO chunk(doc) VALUES(?)', (doc_id,)).lastrowid
                            db.execute('INSERT INTO fts(rowid,body) VALUES(?,?)', (row, text.lower()))
                except (OSError, ValueError, TypeError):
                    continue
        # Count from the docs table, not from what this sweep happened to reach before its
        # deadline or byte budget ran out: an unvisited complete row is still complete.
        rows_by_provider = {
            p.prefix: dict(db.execute('SELECT sid, complete FROM docs WHERE provider=?', (p.prefix,)).fetchall())
            for p in counted}
        ready_before = db.execute("SELECT 1 FROM cache_meta WHERE key='index_ready_at'").fetchone() is not None
        state, done, total, pending, pct = _readiness(rows_by_provider, enumerated, ambiguous, ready_before)
        if state == 'ready':
            db.execute("INSERT OR IGNORE INTO cache_meta(key,value) VALUES('index_ready_at', ?)", (str(time.time()),))
        db.commit()
        indexed_bytes = db.execute('SELECT COALESCE(SUM(offset), 0) FROM docs WHERE complete != 2').fetchone()[0]
        _STATE.update(state=state, docs=done, total=total, pending=pending,
                      bytes_indexed=indexed_bytes, built_pct=pct, reason='', swept_at=time.time())
    except sqlite3.Error as exc:
        if db is not None:
            db.close()
            db = None
        try:
            recovered = is_corrupt(exc) and _quarantine(fd)
        except OSError:
            recovered = False
        if recovered:
            _STATE.update(state='building', docs=0, total=0, pending=0, built_pct=0, swept_at=None,
                          reason='corrupt index quarantined')
        else:
            _STATE.update(state='unavailable', reason=type(exc).__name__)
    except NoFileLock:
        _STATE.update(state='unavailable', reason=NO_FILE_LOCK)
    except BlockingIOError:
        _STATE.update(state='busy', reason='busy')
    except (OSError, ValueError, TypeError) as exc:
        _STATE.update(state='unavailable', reason=type(exc).__name__)
    finally:
        if db is not None:
            db.close()
        if fd is not None:
            os.close(fd[0])
        if db_locked:
            DB_LOCK.release()
        _LOCK.release()
    return status()


def shortlist(provider, terms):
    """Return safe candidate ids, or None when a complete index cannot be proved."""
    if fcntl is None or _STATE.get('reason') == NO_FILE_LOCK:
        return None
    if not available()[0] or not terms or any(len(t) < 3 or not t.isascii() for t in terms):
        return None
    p = next((p for p in _providers() if p.prefix == provider), None)
    if p is None:
        return None
    try:
        paths = p.index_docs()
        if paths is None:
            return None
        paths = list(paths)
        counts = Counter(sid for sid, _ in paths)
        duplicates = {sid for sid in counts if counts[sid] > 1}
        from urllib.parse import quote
        db = sqlite3.connect('file:' + quote(os.path.abspath(config.INDEX_DB)) + '?mode=ro', uri=True, timeout=1)
        try:
            if db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA:
                return None
            indexed = {sid: (path, ino, size, mt, complete) for sid, path, ino, size, mt, complete in
                       db.execute('SELECT sid,path,ino,size,mtime_ns,complete FROM docs WHERE provider=?', (provider,))}
            skipped = set(duplicates)
            stale = set()
            for sid, path in paths:
                if sid in duplicates:
                    continue
                st = os.stat(path)
                if indexed.get(sid) != (path, st.st_ino, st.st_size, st.st_mtime_ns, 1):
                    # Includes unindexed, partially indexed and always-scan files.
                    stale.add(sid)
                    if len(stale) > _DIRECT_SCAN_CAP:
                        return None
            skipped.update(stale)
            result = None
            for term in terms:
                phrase = '"' + term.replace('"', '""') + '"'
                ids = {r[0] for r in db.execute('SELECT DISTINCT docs.sid FROM fts JOIN chunk ON chunk.rowid=fts.rowid JOIN docs ON docs.id=chunk.doc WHERE fts MATCH ? AND docs.provider=?', (phrase, provider))}
                result = ids if result is None else result & ids
            report = getattr(_SEARCH, 'report', None)
            if skipped and report is not None:
                report['hybrid'] = True
            return ((result or set()) & set(counts)) | skipped
        finally:
            db.close()
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def status():
    if fcntl is None:
        return dict(_STATE, state='unavailable', reason=NO_FILE_LOCK)
    return dict(_STATE)


def start():
    global _STARTED
    if _STARTED or fcntl is None or not available()[0]:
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
                _SWEEP_LOG.after(status(), started)
            except Exception:
                pass  # a logging bug must never stop the worker
            time.sleep(_INTERVAL)

    threading.Thread(target=run, name='tindex', daemon=True).start()
    return True

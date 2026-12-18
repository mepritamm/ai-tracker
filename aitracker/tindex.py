"""Private, rebuildable contentless search index.

Providers opt in by enumerating documents without reading their contents and by
extracting at most the supplied byte budget per call. Search remains a scan
until every document for that provider has been indexed and is still current.
"""
import os
import threading
import time

try:
    import sqlite3
except ImportError:  # Python builds without sqlite must keep searching by scan.
    sqlite3 = None

from . import config

SCHEMA = 1
_INTERVAL = 30
_LOCK = threading.Lock()
_STARTED = False
_PROBE = None
_STATE = {"state": "idle", "docs": 0, "bytes_indexed": 0, "built_pct": 0, "reason": "not built"}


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


def _writer():
    path = config.INDEX_DB
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    db = sqlite3.connect(path, timeout=1)
    db.execute('PRAGMA journal_mode=WAL')
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version != SCHEMA:
        db.execute('DROP TABLE IF EXISTS fts')
        db.execute('DROP TABLE IF EXISTS chunk')
        db.execute('DROP TABLE IF EXISTS docs')
    db.execute('CREATE TABLE IF NOT EXISTS docs (id INTEGER PRIMARY KEY, provider TEXT NOT NULL, sid TEXT NOT NULL UNIQUE, path TEXT NOT NULL, ino INTEGER NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, offset INTEGER NOT NULL, complete INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS chunk (rowid INTEGER PRIMARY KEY, doc INTEGER NOT NULL)')
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(body, content='', contentless_delete=1, tokenize='trigram remove_diacritics 1')")
    db.execute('PRAGMA user_version=%d' % SCHEMA)
    db.commit()
    return db


def _remove_chunks(db, doc):
    db.execute('DELETE FROM fts WHERE rowid IN (SELECT rowid FROM chunk WHERE doc=?)', (doc,))
    db.execute('DELETE FROM chunk WHERE doc=?', (doc,))


def _providers():
    from . import registry
    return registry.PROVIDERS


def sweep(budget_bytes=50 << 20, budget_s=2.0):
    """Index one bounded pass. This is called by the worker, never a handler."""
    ok, reason = available()
    if not ok:
        _STATE.update(state='unavailable', reason=reason)
        return status()
    if not _LOCK.acquire(blocking=False):
        return status()
    db = None
    try:
        deadline = time.monotonic() + min(2.0, max(0, budget_s))
        remaining = max(0, min(int(budget_bytes), 50 << 20))
        db = _writer()
        done = total = consumed = 0
        for provider in _providers():
            if time.monotonic() >= deadline:
                break
            docs = provider.index_docs()
            if docs is None:
                continue
            docs = list(docs)
            if len({sid for sid, _ in docs}) != len(docs):
                continue
            current = {sid for sid, _ in docs}
            for doc_id, sid in db.execute('SELECT id,sid FROM docs WHERE provider=?', (provider.prefix,)).fetchall():
                if sid not in current:
                    _remove_chunks(db, doc_id)
                    db.execute('DELETE FROM docs WHERE id=?', (doc_id,))
            for sid, path in docs:
                total += 1
                if time.monotonic() >= deadline or remaining <= 0:
                    continue
                try:
                    st = os.stat(path)
                    old = db.execute('SELECT id,path,ino,size,mtime_ns,offset,complete FROM docs WHERE sid=? AND provider=?', (sid, provider.prefix)).fetchone()
                    if old and old[1:5] == (path, st.st_ino, st.st_size, st.st_mtime_ns) and old[6]:
                        done += 1
                        continue
                    restart = bool(old and (old[1] != path or old[2] != st.st_ino or st.st_size < old[5] or
                                            (old[3] == st.st_size and old[4] != st.st_mtime_ns)))
                    offset = 0 if restart or not old else old[5]
                    amount = min(remaining, max(0, st.st_size - offset))
                    if not amount and st.st_size:
                        continue
                    new_offset, texts, provider_restart = provider.index_text(path, offset, st.st_ino, amount, deadline)
                    remaining -= amount  # charge even an incomplete line or a failed parse
                    consumed += amount
                    if provider_restart:
                        if old:
                            _remove_chunks(db, old[0])
                            db.execute('DELETE FROM docs WHERE id=?', (old[0],))
                        continue
                    if new_offset < offset or new_offset - offset > amount:
                        continue
                    end = os.stat(path)
                    stable = (st.st_ino, st.st_size, st.st_mtime_ns) == (end.st_ino, end.st_size, end.st_mtime_ns)
                    complete = stable and new_offset == st.st_size
                    if old:
                        doc_id = old[0]
                        if restart:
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
                    if complete:
                        done += 1
                except (OSError, ValueError, TypeError):
                    continue
        db.commit()
        _STATE.update(state='ready' if done == total else 'building', docs=done,
                      bytes_indexed=consumed, built_pct=round(100 * done / total) if total else 100,
                      reason='')
    except (OSError, sqlite3.Error) as exc:
        _STATE.update(state='unavailable', reason=type(exc).__name__)
    finally:
        if db is not None:
            db.close()
        _LOCK.release()
    return status()


def shortlist(provider, terms):
    """Return safe candidate ids, or None when a complete index cannot be proved."""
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
        if len({sid for sid, _ in paths}) != len(paths):
            return None
        from urllib.parse import quote
        db = sqlite3.connect('file:' + quote(os.path.abspath(config.INDEX_DB)) + '?mode=ro', uri=True, timeout=1)
        try:
            if db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA:
                return None
            indexed = {sid: (path, ino, size, mt, complete) for sid, path, ino, size, mt, complete in
                       db.execute('SELECT sid,path,ino,size,mtime_ns,complete FROM docs WHERE provider=?', (provider,))}
            if set(indexed) != {sid for sid, _ in paths}:
                return None
            for sid, path in paths:
                st = os.stat(path)
                if indexed[sid] != (path, st.st_ino, st.st_size, st.st_mtime_ns, 1):
                    return None
            result = None
            for term in terms:
                phrase = '"' + term.replace('"', '""') + '"'
                ids = {r[0] for r in db.execute('SELECT DISTINCT docs.sid FROM fts JOIN chunk ON chunk.rowid=fts.rowid JOIN docs ON docs.id=chunk.doc WHERE fts MATCH ? AND docs.provider=?', (phrase, provider))}
                result = ids if result is None else result & ids
            return result or set()
        finally:
            db.close()
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def status():
    return dict(_STATE)


def start():
    global _STARTED
    if _STARTED or not available()[0]:
        return False
    _STARTED = True

    def run():
        while True:
            sweep()
            time.sleep(_INTERVAL)

    threading.Thread(target=run, name='tindex', daemon=True).start()
    return True

"""Deep-link policy: the error-code registry, the shell-path view list, and the
app-owned record of link failures.

This is the ONE definition of the error codes and the shell roots. server.py
serves the SPA shell for SHELL_ROOTS and page.py substitutes both into the page,
so the client never keeps a copy (rule 5).

No path, cwd, link token or transcript text is ever stored here or in
`deeplink_errors.json` (the rule-6 data note): a record holds a code, a route
kind, the view and resolver names, a count, first/last times and at most five
session ids.
"""
import html
import re
import time

from . import config
from .store import _load_json, _update_json, record_deeplink_error

# First path segment of every real-path view URL. The server serves the SPA
# shell for these; the client router owns everything below the root.
SHELL_ROOTS = ("board", "sessions", "session", "insights", "plans", "config",
               "help", "flags", "terminals", "term", "new", "pending", "search")

# Route kinds accepted by POST /api/deeplink-error. These name the route table's
# kinds, not URLs: a record says WHERE resolution failed without saying what was
# linked (no path, no token).
KINDS = ("route", "view", "session", "panel", "diff", "file", "plan", "rev",
         "item", "cmd", "output", "agent", "shell", "msg", "prompt", "task", "image", "diagram",
         "artifacts", "agents", "lineage", "cost", "rename", "model", "effort",
         "run", "config", "flags", "terminals", "term", "tty", "job",
         "new", "folder", "pending", "pending.item", "help", "section", "artifact")

CODES = {
    "DL-ROUTE": "This page does not exist.",
    "DL-ESCAPE": "This link is malformed.",
    "DL-TOKEN": "This link's reference is malformed.",
    "DL-SESSION": "That session was not found; it may have been pruned.",
    "DL-FILE": "That file is no longer part of this session.",
    "DL-PLAN": "That plan is no longer part of this session.",
    "DL-REV": "That plan revision was not found.",
    "DL-ITEM": "That item is no longer part of this session.",
    "DL-MOVED": "That prompt or task has moved.",
    "DL-ENDED": "That terminal or job has ended.",
    "DL-PENDING": "That pending item has been cleared.",
    "DL-SECTION": "That Config section does not exist.",
    "DL-AMBIGUOUS": "This link matches more than one item.",
}

REF_RE = re.compile(r"^[0-9a-f]{16}$")
_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,40}$")
_SID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_HEX_RUN_RE = re.compile(r"[0-9a-f]{16}")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
# Provider id namespaces whose own ids legitimately contain a long hex run
# (Auggie uuids, Augment workspace hashes). They are ids, not link tokens.
_PROVIDER_SID_PREFIXES = ("auggie:", "augment-vscode:", "augment-cursor:")


def is_shell_path(raw):
    """True when the RAW request target's first segment is a known view root.

    Deliberately no urlsplit and no percent-decode: urlsplit would treat a
    leading `//host/` as a netloc, and decoding here would let an encoded
    separator change the route. A leading `//`, any `..` segment, or an empty
    first segment fails; a trailing slash is fine.
    """
    if not isinstance(raw, str) or not raw.startswith("/") or raw.startswith("//"):
        return False
    path = raw.split("?", 1)[0].split("#", 1)[0]
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        return False
    segs = path.split("/")
    if len(segs) < 2 or not segs[1] or any(s == ".." for s in segs):
        return False
    return segs[1] in SHELL_ROOTS


def error_page(code):
    """The small server-built page for an unknown non-API path (status 404).

    It never reflects the requested path: nothing from the URL reaches the HTML,
    so a crafted path cannot inject markup or leak a filesystem location.
    """
    code = code if code in CODES else "DL-ROUTE"
    msg = html.escape(CODES[code], quote=True)
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%s · AI Session Tracker</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#0c0f15;color:#e6edf3;font:15px/1.5 system-ui,-apple-system,sans-serif}
main{max-width:30rem;padding:2rem;text-align:center}
code{display:inline-block;padding:.2rem .55rem;border:1px solid #2c333f;border-radius:.4rem;
background:#0e121a;color:#f85149;font-weight:700;letter-spacing:.03em}
p{color:#8b98a8}a{color:#4c8dff}
</style></head><body><main>
<code>%s</code>
<p>%s</p>
<p><a href="/">Back to the tracker</a></p>
</main></body></html>""" % (code, code, msg)


def _ref_shaped(value):
    """True when a name/sid carries a 16-hex ref run but is not itself a ref.

    A link token with a suffix (``abcdef0123456789x``) must not reach the record
    as a view/resolver/sid. UUIDs and the provider id namespaces that legitimately
    embed a long hex run are ids, not tokens.
    """
    if _UUID_RE.fullmatch(value) or value.startswith(_PROVIDER_SID_PREFIXES):
        return False
    return bool(_HEX_RUN_RE.search(value.lower()))


def _name(value, what):
    if not isinstance(value, str) or not _NAME_RE.fullmatch(value) or REF_RE.fullmatch(value) \
            or _ref_shaped(value):
        raise ValueError("bad %s" % what)
    return value


def _sid(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not _SID_RE.fullmatch(value) or REF_RE.fullmatch(value) \
            or _ref_shaped(value):
        raise ValueError("bad sid")
    return value


def validate(code, kind, sid, view, resolver):
    """(code, kind, sid, view, resolver) or ValueError. No path/token is accepted."""
    if code not in CODES:
        raise ValueError("bad code")
    if kind not in KINDS:
        raise ValueError("bad kind")
    return code, kind, _sid(sid), _name(view, "view"), _name(resolver, "resolver")


def record_error(code, kind, sid, view, resolver, now=None):
    """Validate and record one link failure. Returns the stored record.

    Deduped by code|kind|view|resolver; count/first/last and at most five session
    ids. The store writer evicts the oldest `last` beyond config.DEEPLINK_MAX_ERRORS.
    """
    code, kind, sid, view, resolver = validate(code, kind, sid, view, resolver)
    rec = {"code": code, "kind": kind, "sid": sid, "view": view,
           "resolver": resolver, "at": int(time.time() if now is None else now)}
    return record_deeplink_error(rec)


def list_errors():
    """Every stored record, newest `last` first (local-only route reads this)."""
    data = _load_json(config.DEEPLINK_ERRORS_FILE, {})
    rows = data.get("errors") if isinstance(data, dict) else None
    if not isinstance(rows, dict):
        return {"errors": [], "total": 0}
    out = [r for r in rows.values() if isinstance(r, dict)]
    out.sort(key=lambda r: r.get("last") or 0, reverse=True)
    return {"errors": out, "total": len(out)}


def clear_errors():
    """Empty the record file (local-only route)."""
    def mutate(d):
        d["errors"] = {}
    _update_json(config.DEEPLINK_ERRORS_FILE, mutate)
    return {"ok": True}
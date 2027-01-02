import os
import glob
import bisect
import collections
import functools
import itertools
import re
import shlex
import sys
import threading
from . import config
import time

from .providers.claude import ClaudeProvider, job_short, job_settings_path, _live_workers, find_session, _continued_in, _job_fields, _session_meta, _mtime0, list_sessions, list_mtimes, last_fs_count, DEFAULT_LIST_LIMIT
from .providers.auggie import AuggieProvider
from .providers.base import Provider
from .providers.augment_ext import AugmentVscodeProvider, AugmentCursorProvider
# NOTE: one line, no parenthesised continuation — scripts/bundle.py strips imports
# line-by-line (`^(import |from )`), so a wrapped import leaves its tail behind and
# `make bundle` emits a file that won't parse.
from .store import paused_sids, notes_for, load_prompts
from .store import load_hidden, load_pins, load_notes, load_flags, load_forks, resolve_fork_child, fork_parent_of, load_model_keep, load_titles, load_title_sync, load_seen
from .gateway import add_session_flags, gateway_of, model_meta, or_launcher, wrap_launcher
from .util import annotate_liveness, model_version, model_label, cost_summary, now_phrase, safe_path_component, path_ref, permission_question_remote, text_has, THINKING_REF_RE
from .overview import empty_heartbeat, headline, list_headline
from . import plans


PROVIDERS = [ClaudeProvider(), AuggieProvider(),
             AugmentVscodeProvider(), AugmentCursorProvider()]


def _label_rows(rows, claude_ids, models, recs):
    """The single place a shared list row gets `resumable` and `wrapper`.

    Claude is the only provider with native resume and a model-wrapper label;
    every other provider's row is honestly False/None. Both the poll
    (all_sessions) and the paged older feed (list_page) call this, so the two
    paths cannot drift.
    """
    for r in rows:
        sid = r.get("id", "")
        if sid in claude_ids:
            r["resumable"] = True
            try:
                r["wrapper"] = (models.wrapper_label(sid, r.get("model"), r.get("mtime", 0),
                                                     recs.get(sid))
                                if models is not None else None)
            except Exception:
                # A label failure must not sink the whole list (the old
                # provider loop swallowed it); the row just gets no label.
                r["wrapper"] = None
        else:
            r["resumable"] = False
            r["wrapper"] = None
    return rows


def _enrich(rows, include_hidden):
    """Everything the shared list adds after the provider loop.

    The hidden filter, live state (seen/pins/notes/flags), fork lineage, plan
    status and the per-row headline fields. The final pinned/mtime sort stays
    in all_sessions; the paged older feed keeps its own recency order.
    """
    if not include_hidden:
        hidden = load_hidden()
        if hidden:
            rows = [s for s in rows if s.get("id") not in hidden]
    seen = load_seen()                           # one read for the shared list
    pins = set(load_pins())                       # user-pinned ids, read live
    notes = load_notes()                          # per-session note stacks, read live
    open_flags = {}                               # session id -> unresolved 🚩 count, read live
    flag_text = {}                                # session id -> most recent unresolved flag's
                                                    # note text, or absent -> None on the shape below.
                                                    # flags.json is append-only (server.py's POST
                                                    # /api/flags always appends), so a forward scan
                                                    # that overwrites on every hit lands on the LATEST
                                                    # unresolved flag for that session, same one
                                                    # `open_flags`'s count is already tallying.
    for f in load_flags():
        if not f.get("resolved"):
            sid_f = f.get("session", "")
            open_flags[sid_f] = open_flags.get(sid_f, 0) + 1
            flag_text[sid_f] = f.get("note", "")
    # Fork lineage (shared seam — every provider inherits this from one implementation).
    # resolve_fork_child() fast-paths to "" for any sid that isn't a recorded fork parent
    # (a single dict lookup, cheap even across ~200 sessions on every poll); it only does
    # real work — and only ONCE, memoized after — for a genuine parent. Non-Claude
    # providers (Auggie, Augment ext) have no fork concept and no ids ever recorded here,
    # so they get "" for both through this exact same loop, no per-provider branch.
    #
    # The record map is loaded ONCE for the whole listing and handed to both loops.
    # It used to be re-read from disk inside each of them — 2 x N file reads of the
    # same small file per poll (measured: 1900 of one real /api/list's 3963 total
    # open() calls, ~40% of its warm cost, on an endpoint the SPA polls every few
    # seconds). Nothing about the ANSWERS changes; only the number of reads does.
    forks = load_forks()
    continued_as = {}                              # parent sid -> child sid, for sids in `out`
    for s in rows:
        child = resolve_fork_child(s.get("id", ""), forks)
        if child:
            continued_as[s["id"]] = child
    # child sid -> parent sid. Deliberately NOT a `{c: p for p, c in continued_as.items()}`
    # reversal: that dict is built above in `out`'s (provider-list) order, which need not
    # agree with fork_parent_of's own insertion-order first-match scan over forks.json
    # (store.py:356-358) if a child were ever claimed by two parents at once -- store.py's
    # creation-time-ordering fix makes that unreachable in practice, but this must not be
    # silently order-dependent if it ever happens again. Calling fork_parent_of() directly
    # keeps the two in agreement BY CONSTRUCTION (same function, same answer) instead of
    # risking a second, independently-ordered derivation.
    #
    # Re-read before the reverse pass: resolve_fork_child WRITES when it first resolves
    # a parent, so a fork that resolved in the loop above is not in the map loaded before
    # it. Without this, the child would render with a dangling "forked from" until the
    # next poll. Thanks to load_forks' mtime/inode memo this is a single stat() — free —
    # in the overwhelmingly common case where nothing above wrote anything.
    forks = load_forks()
    continued_from = {}
    for s in rows:
        sid = s.get("id", "")
        parent = fork_parent_of(sid, forks)
        if parent:
            continued_from[sid] = parent
    # Plan view (plan §3.2): one index scan for the whole listing, then the cheap
    # per-row status/unread shape. A failure here must not sink the list.
    try:
        plan_idx = plans.index()
    except Exception:
        plan_idx = {}
    mode = config.HEADER_LINE
    for s in rows:
        sid = s.get("id", "")
        s.setdefault("wrapper", None)
        s.setdefault("turn_end", None)
        mark = seen.get(sid)
        mark = mark if isinstance(mark, dict) else {}
        at = mark.get("at", seen.get("since", 0))
        at = at if isinstance(at, (int, float)) else 0
        end = None if mark and s.get("turn_end_is_mtime") else s["turn_end"]
        s["unread"] = bool(mark.get("manual") or (isinstance(end, (int, float)) and end > at))
        # Plan view: `plan` is None for every provider with no plan file (Auggie,
        # Augment ext, Claude without one), set once here at the seam. The awaiting
        # now_line never overwrites a wait/permission line the row already shows.
        s["plan"] = plans.row(sid, plan_idx,
                                   0 if mark.get("manual") else at,
                                   s.get("last_reply_at"),
                                   s.get("tail_first_at"), s.get("last_edit_at"))
        if s["plan"] and s["plan"]["status"] == "awaiting" \
                and not (s.get("now_line") or "").startswith("⧖"):
            s["now_line"] = "⧖ plan awaiting your review"
        s["pinned"] = sid in pins
        s["gateway"] = gateway_of(s.get("model"))
        s["model_label"] = model_label(s.get("model"))
        visible_notes = notes_for(sid, s.get("cwd") or "", time.time(), stacks=notes)
        s["note_count"] = sum(n["scope"] == "session" for n in visible_notes)
        s["scoped_notes"] = sum(n["scope"] != "session" for n in visible_notes)
        s["note_total"] = len(visible_notes)
        s["open_flags"] = open_flags.get(sid, 0)  # 🚩 badge + the cross-session flag list
        s["flag_text"] = flag_text.get(sid)       # the badge's text, or None when open_flags is 0
        s["continued_as"] = continued_as.get(sid, "")      # "" unless this session was forked
        s["continued_from"] = continued_from.get(sid, "")  # "" unless this session IS a fork
        # Board "failing" tile signal (ext_cr_board.js's sessionState()) — every provider
        # now sets this itself (claude.py/auggie.py off a cheap already-loaded/tail-read
        # signal, augment_ext.py an honest None), but the seam guarantees the key exists
        # for EVERY session regardless, same defensive pattern as the fields above.
        s.setdefault("fail_cmd", None)
        # A background shell still running, like `bg`/agents above -- guaranteed for every
        # provider (Claude's list_sessions/claude.py sets a real count; Auggie and the
        # Augment-ext providers have no shell concept and never set it, so this is the seam's
        # honest 0, never omitted).
        s.setdefault("shells_running", 0)
        # `needs` = the blocked-job question, "" unless a provider sets it.
        s.setdefault("needs", "")
        # Agent-map entry count: in-transcript agent files + distinct SDK child sessions. Providers
        # without the concept (Auggie) get an honest 0.
        s.setdefault("agent_files_n", 0)
        s.setdefault("agent_sessions_n", 0)
        s["agent_map_n"] = s["agent_files_n"] + s["agent_sessions_n"]
        # The headline the detail header shows (job summary / narration, config HEADER_LINE), from the
        # row's cheap facts. A live row's now_line that merely repeats the headline's narration is
        # blanked so a tile never says the same sentence twice (structural phrases stay). Raw inputs
        # are then dropped so the wire doesn't carry the same text twice.
        lt = s.get("last_text") or ""
        s["headline"] = list_headline(s, mode)
        if s["headline"] and s["headline"]["source"] == "narration" and lt and s.get("now_line") == now_phrase(lt):
            s["now_line"] = ""
        s.pop("job", None)
        s.pop("last_text", None)
    return rows


def all_sessions(include_hidden=True, limit=None):
    """Every available provider's sessions, pinned first then newest-first.
    include_hidden=False drops ids the user removed (only /api/list asks for that).
    limit is passed to each provider's list() so a caller that wants to page past
    Claude's default 200-row window can; None keeps each provider's own default.
    """
    rows = []
    claude_ids = set()
    for p in PROVIDERS:
        try:
            if p.available():
                prows = p.list(limit) if limit is not None else p.list()
                if not p.prefix:
                    claude_ids.update(r.get("id", "") for r in prows)
                rows += prows
        except Exception:
            pass  # one broken provider must not sink the whole list
    _m = _models()
    try:
        recs = _m._sessions() if _m is not None else {}
    except Exception:
        recs = {}
    _label_rows(rows, claude_ids, _m, recs)
    out = _enrich(rows, include_hidden)
    out.sort(key=lambda s: (not s.get("pinned"), -s.get("mtime", 0)))   # pinned first, then newest
    return out


def list_page(offset=0, limit=24):
    """One page of the OLDER feed: Claude rows past the poll's 200-row window.

    The poll is Claude's first DEFAULT_LIST_LIMIT transcript files plus every
    other provider's full list. Only Claude can have an older set (the other
    providers ignore `limit`), so this pages `fs[200:]` and never re-serves a
    row the poll already carries. The older set is ordered by the row mtime
    (_mtime_bg_n, the value the row itself carries), then sliced by
    offset/limit. `total` is the size of that older set, so a client can show
    "polled + total" as the corpus count.

    Returns {"rows", "total", "next"}: `next` is the offset to request after
    this page, or None when the page reached the end. limit <= 0 returns an
    empty page and next=None (no self-offset loop).
    """
    try:
        offset = int(offset)
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 24
    offset = max(0, offset)
    limit = max(0, limit)
    hidden = set(load_hidden())
    older = [(sid, mt) for sid, mt in list_mtimes(skip=DEFAULT_LIST_LIMIT)
             if sid not in hidden]
    older.sort(key=lambda sm: -sm[1])          # stable: file order breaks ties
    total = len(older)
    page_ids = [sid for sid, _mt in older[offset:offset + limit]] if limit else []
    rows = []
    if page_ids:
        found = list_sessions(skip=DEFAULT_LIST_LIMIT, only=set(page_ids))
        by_id = {r.get("id"): r for r in found}
        rows = [by_id[sid] for sid in page_ids if sid in by_id]
    _m = _models()
    try:
        recs = _m._sessions() if _m is not None else {}
    except Exception:
        recs = {}
    _label_rows(rows, set(page_ids), _m, recs)
    rows = _enrich(rows, False)
    nxt = offset + len(page_ids)
    return {"rows": rows, "total": total,
            "next": nxt if page_ids and nxt < total else None}


_NEWEST_MODELS_TTL = 60   # ponytail: recompute ceiling for newest_models() below
_newest_models_cache = {"at": 0.0, "val": {}}


def all_cwds():
    """Every working directory any available provider has seen: p.cwds() if defined, else the cwd of each listed row."""
    out = set()
    for p in PROVIDERS:
        try:
            if p.available():
                fn = getattr(p, "cwds", None)
                out |= set(fn()) if fn else {r["cwd"] for r in p.list() if r.get("cwd")}
        except Exception:
            pass  # one broken provider must not sink discovery
    return out


def other_sessions():
    """Session-list rows of every available non-Claude provider that carry an id and a cwd."""
    out = []
    for p in PROVIDERS:
        try:
            if p.prefix != "" and p.available():
                out += [r for r in p.list() if r.get("id") and r.get("cwd")]
        except Exception:
            pass  # one broken provider must not sink the scan
    return out


def newest_models():
    """{family: model_id} -- the single newest-VERSION real model id seen across every
    provider's session-list `model` field (opus/sonnet/haiku/fable). Feeds parse_any()'s
    meta.model_update nudge. all_sessions() has no cache of its own beyond each provider's
    own per-file/mtime memo, and this would otherwise re-scan every session's model on
    every ~2s detail poll of every open session -- memoized for _NEWEST_MODELS_TTL seconds
    instead."""
    now = time.time()
    if now - _newest_models_cache["at"] < _NEWEST_MODELS_TTL:
        return _newest_models_cache["val"]
    best = {}          # family -> (version tuple, model id) -- keep the id alongside the
    for s in all_sessions():          # version so the winning RAW id (not just its family/
        mv = model_version(s.get("model"))    # version) is what gets reported and compared.
        if mv is None:
            continue
        family, version = mv
        cur = best.get(family)
        if cur is None or version > cur[0]:
            best[family] = (version, s["model"])
    val = {family: mid for family, (_, mid) in best.items()}
    _newest_models_cache["at"] = now
    _newest_models_cache["val"] = val
    return val


def plan_events(sid):
    """(events, backups) for the plan revision route, through the provider seam."""
    p = provider_for(sid)
    try:
        return p.plan_events(sid) if p else ([], [])
    except Exception:
        return [], []


def provider_for(sid):
    """The provider that owns a namespaced session id (longest prefix wins;
    the unprefixed provider is the fallback)."""
    for p in sorted(PROVIDERS, key=lambda x: len(x.prefix), reverse=True):
        if p.prefix and sid.startswith(p.prefix):
            return p
    for p in PROVIDERS:  # default: the unprefixed provider (Claude)
        if p.prefix == "":
            return p
    return None


_LINEAGE_SCAN_LIMIT = 2000


@functools.lru_cache(maxsize=4096)
def _lineage_continued(path, size, mtime_ns):
    return _continued_in(path)


def lineage(sid):
    """Read recorded fork and daemon-continuation relationships, without resolving or writing forks.

    Walk the connected component in both directions, up to 20 edges from the
    requested session. Other providers have no recorded lineage and return one node.
    """
    if not isinstance(sid, str) or not sid:
        return None
    hidden = set(load_hidden())
    if sid in hidden:
        return None
    provider = provider_for(sid)
    if provider is None:
        return None
    if provider.prefix:
        data = provider.parse(sid)
        if not data:
            return None
        meta = data.get('meta') or {}
        return {'nodes': [{'id': sid, 'title': meta.get('title') or sid,
                           'mtime': data.get('mtime', 0), 'rel': 'current'}], 'edges': [],
                'truncated': False, 'note': 'No fork or continuation data recorded for this provider.'}
    current_path = find_session(sid) if safe_path_component(sid) else None
    if not current_path:
        return None

    paths = {sid: current_path}
    transcripts = list(itertools.islice(glob.iglob(os.path.join(config.PROJECTS, '*', '*.jsonl')), _LINEAGE_SCAN_LIMIT + 1))
    jobs = list(itertools.islice(glob.iglob(os.path.join(config.JOBS_DIR, '*', 'state.json')), _LINEAGE_SCAN_LIMIT + 1))
    scan_truncated = len(transcripts) > _LINEAGE_SCAN_LIMIT or len(jobs) > _LINEAGE_SCAN_LIMIT
    for path in transcripts[:_LINEAGE_SCAN_LIMIT]:
        key = os.path.basename(path)[:-6]
        if safe_path_component(key) and key not in hidden:
            paths.setdefault(key, path)
    edges = set()
    def add(a, b, kind):
        if isinstance(a, str) and isinstance(b, str) and a not in hidden and b not in hidden and safe_path_component(a) and safe_path_component(b):
            edges.add((a, b, kind))
    for parent, record in load_forks().items():
        if isinstance(record, dict):
            add(parent, record.get('child'), 'fork')
    for key, path in paths.items():
        try:
            st = os.stat(path)
            add(key, _lineage_continued(path, st.st_size, st.st_mtime_ns), 'continued')
        except OSError:
            continue
    for path in jobs[:_LINEAGE_SCAN_LIMIT]:
        short = os.path.basename(os.path.dirname(path))
        if len(short) < 4 or len(short) > 64 or any(c not in '0123456789abcdef' for c in short):
            continue
        try:
            fields = _job_fields(path) or {}
        except (OSError, ValueError, TypeError):
            continue
        add(fields.get('moved_from'), fields.get('session_id'), 'continued')
    adjacency = {}
    for a, b, kind in sorted(edges):
        adjacency.setdefault(a, set()).add(b)
        adjacency.setdefault(b, set()).add(a)
    distance = {sid: 0}
    todo = collections.deque([sid])
    truncated = scan_truncated
    while todo:
        current = todo.popleft()
        for other in sorted(adjacency.get(current, ())):
            if other in distance:
                continue
            if distance[current] >= 20 or len(distance) >= 2000:
                truncated = True
                continue
            distance[other] = distance[current] + 1
            todo.append(other)
    titles = load_titles()
    nodes = []
    for key in distance:
        path = paths.get(key)
        try:
            parsed_title = _session_meta(path).get('title') if path else ''
        except (OSError, ValueError, TypeError, AttributeError):
            parsed_title = ''
        title = titles.get(key) or parsed_title or key
        nodes.append({'id': key, 'title': title, 'mtime': _mtime0(path) if path else 0,
                      'rel': 'current' if key == sid else 'related'})
    return {'nodes': nodes, 'edges': [{'from': a, 'to': b, 'kind': kind} for a, b, kind in sorted(edges)
                                    if a in distance and b in distance], 'truncated': truncated}


def _models():
    """The models module, or None in the standalone bundle (an expression, not an import statement, so
    scripts/bundle.py leaves it alone and it just raises there -- the same idiom as _attached_pty)."""
    try:
        return __import__("%s.models" % __package__, fromlist=["models"])
    except Exception:
        return None


def resume_cmd(sid, model, info=None):
    """Show the same resolved wrapper that the resume path uses, or None when unavailable."""
    m = _models()
    if m is None:
        if gateway_of(model) == "openrouter":
            lau, _err = or_launcher()
            return shlex.join(add_session_flags(wrap_launcher(lau) + ["--resume", sid], True, True)) if lau else None
        return _plain_resume(sid)
    try:
        if info is None:
            argv, _ = m.resume_plan(sid, model=model, preview=True)
        else:
            argv = m._resume_from_info(sid, info, m.mix_record(sid), preview=True)
        return shlex.join(argv)
    except Exception:
        return None


def _plain_resume(sid):
    return shlex.join(add_session_flags(["claude", "--resume", sid], False))


def resume_cmd_or_plain(sid, model):
    """resume_cmd, or plain `claude --resume <sid>` only for a session with NO picker launch record. A recorded one whose
    wrapper is unusable gets "" (show nothing): it must never silently resume on plain claude."""
    cmd = resume_cmd(sid, model)
    if cmd:
        return cmd
    m = _models()
    if m is not None and m.wrapper_for(sid, model) is not None:
        return ""
    return _plain_resume(sid)


def _mcp_route_safe(sid):
    """Reject recorded custom-endpoint or malformed route evidence; missing routes alone are neutral."""
    try:
        c = __import__("%s.providers.claude" % __package__, fromlist=["claude"])
        path = c.find_session(sid)
        if not path:
            return True
        first, seen, first_valid = c._head_route(path)
        tail = c._tail_scan(path)
        if (seen and not first_valid) or tail.get("route_latest_invalid"):
            return False
        latest = tail.get("route")
        return not any(r and r.get("provider") == "customEndpoint" for r in (first, latest))
    except Exception:
        return False


def mcp_reload_hint(sid, meta):
    """Server-owned reload policy; only a verified plain daemon job is stoppable."""
    cmd = meta.get("resume_cmd") or ""
    model = _models()
    picker = model is not None and model.mix_record(sid) is not None
    desktop = meta.get("entrypoint") == "claude-desktop"
    short = job_short(sid)
    worker = _live_workers().get(short) if short else None
    is_job = bool(worker and worker.get("sessionId") == sid)
    wrapper = meta.get("wrapper") or (model.wrapper_for(sid, meta.get("model")) if model else None)
    wrapper_safe = wrapper is None or (not wrapper.get("error") and wrapper.get("kind") == "plain")
    allowed = (is_job and not desktop and model is not None and not picker and
               meta.get("gateway") == "anthropic" and wrapper_safe and _mcp_route_safe(sid))
    kind = "desktop" if desktop else "job" if is_job else "interactive"
    if desktop:
        commands = []
    elif is_job:
        cmd = cmd or resume_cmd_or_plain(sid, meta.get("model"))
        commands = ["claude stop " + short] + ([cmd] if cmd else [])
    else:
        commands = ["/exit"] + ([cmd] if cmd else [])
    result = {"kind": kind, "allowed": allowed, "commands": commands}
    if allowed:
        result["short"] = short
    if desktop:
        result["note"] = "Restart this conversation in the Claude app to reload MCP."
    elif not cmd:
        result["note"] = "The original resume launcher is unavailable; restore it before resuming."
    return result


def term_home(sid, meta=None):
    """(raw run dir, branch) the owning provider recorded for a session, or ("", ""). The one
    seam placement goes through; `meta` (when the caller IS parse_any) is never re-parsed."""
    p = provider_for(sid)
    try:
        return p.term_home(sid, meta) if p else ("", "")
    except Exception:
        return "", ""


def parse_any(sid):
    """Route a namespaced session id to the provider that owns it."""
    p = provider_for(sid)
    d = p.parse(sid) if p else None
    if d is None:
        return None
    d["id"] = sid   # the namespaced id the caller asked for: the client refuses a payload whose id isn't the session on screen
    # Same two keys as all_sessions() above (shared seam, one implementation — Auggie/
    # Augment ext ids never appear in forks.json, so they get "" here too, same as there).
    # Deliberately NOT shipping a title for the other end: that would mean parsing the
    # OTHER session on every ~2s poll of THIS session's detail view — exactly the cost
    # store.resolve_fork_child's memoization exists to avoid, and it doesn't generalize
    # across providers anyway. The client already holds every session's title from its
    # own periodic session-list poll (all_sessions() above carries continued_as/
    # continued_from too), so shipping the id here is enough for it to render the link
    # with no extra round trip.
    d["continued_as"] = resolve_fork_child(sid)
    d["continued_from"] = fork_parent_of(sid)
    # Plan view: every provider's detail carries the key; only Claude fills it.
    d.setdefault("plan", None)
    # Links-panel liveness: mark each `files` entry with `alive` (local path still on
    # disk, or unconditionally True for a remote URL) and de-dupe by normalized path --
    # see util.annotate_liveness for why this lives HERE (the one seam both providers'
    # detail dicts and both UIs — classic dashboard and control room — pass through)
    # rather than inside each provider's own parse(). This does NOT drop anything and
    # does NOT touch counts.created/counts.edited: `files` stays the session's complete,
    # honest history (a file created then later cleaned up still counts as created) --
    # only the control room's Links panel (ext_cr_detail.js's deriveLinks) reads `alive`
    # to skip dead rows; the Files panel still shows every entry. Pass the session's own
    # cwd (when the provider recorded one) so a relative `path` -- Claude stores the
    # model's raw file_path with no cwd anchoring, unlike Auggie -- can be judged
    # against the right root instead of left unresolved (see util.annotate_liveness).
    if d.get("files"):
        meta = d.get("meta") or {}
        d["files"] = annotate_liveness(d["files"], meta.get("cwd"), meta.get("first_cwd"))
        # Deep-link refs are stamped HERE, at the one seam every provider's detail
        # dict passes through, so a third provider (Augment VS Code/Cursor) gets the
        # same openable Files rows as Claude and Auggie. Salted with the REQUESTED sid
        # — the same value resolve_ref() and the router use — never the provider's own
        # id spelling. `path` itself is untouched (display/back-compat).
        for f in d["files"]:
            if isinstance(f, dict) and isinstance(f.get("path"), str):
                f["ref"] = path_ref(sid, "file", f["path"])
    # Board "failing" tile signal (ext_cr_board.js's sessionState()) — the SAME field name
    # as all_sessions()'s list dict, so the client derives "failing" off one field regardless
    # of which view it's looking at. Claude/Auggie's parse() now sets this themselves (off
    # their own full-transcript scan, filtered the same way _tail_scan/_auggie_fail_cmd
    # filter the list-level derivation); this setdefault is the same defensive seam
    # guarantee as all_sessions()'s (line ~89 above) for any provider that doesn't (Augment
    # ext honestly has no Bash-equivalent concept, so it never will) — the key always exists.
    d.setdefault("fail_cmd", None)
    d.setdefault("images", [])  # shared detail shape, including providers with no image support
    d.setdefault("heartbeat", empty_heartbeat())   # same seam guarantee: the key always exists
    # parse_error: honest "a line/record in this session's transcript failed to parse"
    # signal (design_handoff_control_room/04's "Something broke" degraded state) — each
    # provider computes its OWN raw fact (Claude off parse_session's per-line JSONL loop,
    # Auggie off its task-storage sub-file reads, augment_ext honestly None since it has no
    # chat transcript to parse at all), same shared-key contract as fail_cmd right above:
    # this setdefault is the seam's defensive guarantee that the key ALWAYS exists even for
    # a provider that never sets it, not a second implementation of the check itself.
    d.setdefault("parse_error", None)
    d.setdefault("cost", cost_summary({}, {}, [], note="No per-turn usage recorded for this source."))
    if d["continued_from"]:   # a fork copies its parent's history, so its transcript $ includes it
        d["cost"]["note"] = ((d["cost"].get("note") or "") + " Includes history copied from the session it continues.").strip()
    d.setdefault("job", None)   # Auggie/Augment ext: no background-job concept -> honest None
    d.setdefault("mcp", None)   # other providers do not expose Claude MCP configuration
    d["headline"] = headline(d, config.HEADER_LINE)   # the detail header's one line (server owns the policy)
    # pinned/open_flags/note_count: same shared seam as all_sessions() above, same store.py
    # helpers, one implementation for every provider. Without this the detail header (pinned
    # pill, 🚩 count) has nothing to read and hides — these three small JSON files are already
    # read live on every /api/list poll at this same ~2s cadence, so reading them again here for
    # ONE session's detail view is not a measurable added cost.
    d["pinned"] = sid in set(load_pins())
    d["notes"] = notes_for(sid, (d.get("meta") or {}).get("cwd") or "", time.time())
    d["note_count"] = sum(n["scope"] == "session" for n in d["notes"])
    d["scoped_notes"] = sum(n["scope"] != "session" for n in d["notes"])
    d["note_total"] = len(d["notes"])
    open_flags = [f for f in load_flags() if f.get("session") == sid and not f.get("resolved")]
    d["open_flags"] = len(open_flags)
    d["flag_text"] = open_flags[-1].get("note") if open_flags else None  # latest unresolved
                                    # flag's text (flags.json is append-only, see all_sessions()
                                    # above), or an honest None when there's nothing open to show.
    # term_attached / term_tty: whether a live Claude CLI is the foreground process of any
    # OPEN terminal this dashboard has running against `sid` right now, and — if so — the
    # id of that terminal (term_vt's `Pty.id`, the same `tty` value every /api/term/* route
    # takes) so the client can actually TARGET it: /api/term/inject to drive model/effort
    # controls, /api/term/close to stop it, /api/term/attached to poll it directly. Both
    # come from ONE lookup (`_attached_pty` below) — term_attached is just `pty is not None`
    # — reusing term_vt's existing `/api/term/attached` answer (_foreground_is_claude)
    # instead of a second implementation. See that route for the tcgetpgrp/ps mechanics and
    # its fail-closed (None/False on any doubt) policy, which both inherit unchanged.
    # Threaded into the SAME detail dict the client already polls every ~2s, rather than a
    # new per-panel route (a hard non-negotiable here).
    _pty = _attached_pty(sid)
    if _pty is not None and d.get("push_when") in ("turn", "wake"):
        d["push_when"] = "term"
    d["note_hold"] = _note_hold(sid)
    notes = d.get("notes") or []
    d["note_queue"] = {"paused": sid in paused_sids(),
                       "typing": next((n.get("id") for n in notes if n.get("scope") == "session" and "sending" in n), None)}
    d["term_attached"] = _pty is not None
    # ALWAYS present, honest None when nothing is attached — never omitted (an omitted key
    # is what made term_attached itself dead code twice in this codebase before it landed
    # on the shared detail dict).
    d["term_tty"] = _pty.id if _pty is not None else None
    # Model-update nudge: server owns the policy (conventions rule 5), the client only
    # renders it. meta.model_label is always present when meta is a dict (possibly "" for
    # an unknown/never-set model); meta.model_update is a dict {id, label, current_label}
    # only when a STRICTLY newer same-family model exists AND the user hasn't already
    # chosen to keep the current one (store.save_model_keep -- comparing against the
    # NEWEST id, not just "any keep ever recorded", so a later, even-newer model still
    # nudges). Every provider flows through this one seam (registry.parse_any), so this
    # covers Claude/Auggie/Augment alike -- a meta with no `model` (Auggie/Augment often
    # have none) just gets model_label="" and model_update=None, no crash.
    meta = d.get("meta")
    if isinstance(meta, dict):
        meta["model_label"] = model_label(meta.get("model"))
        raw, _br = term_home(sid, meta)          # `meta=` so the tail-less fallback never re-enters parse_any
        try:
            from . import term_gate
            meta["term_home"] = term_gate.terminal_dir(raw or meta.get("cwd") or "")[1] or ""
            meta["term_home_note"] = term_gate.home_note(sid, meta.get("cwd") or "", meta)
        except Exception:
            meta["term_home"], meta["term_home_note"] = "", ""
        meta["model_update"] = None
        meta.update(model_meta(meta.get("model")))   # gateway/model_ladder/model_hints/model_slot
        meta["wrapper"] = None
        meta["job_gateway"] = None
        meta["wrapper_silent_gateway"] = False
        if p is not None and p.prefix == "":   # Claude sessions only (the unprefixed provider)
            _m = _models()      # Claude-only: the picker has no Auggie role slots (a stated decision)
            w = _m.wrapper_for(sid, meta.get("model")) if _m is not None else None
            meta["wrapper"] = _m.public_wrapper(w) if _m is not None else None
            if _m is not None:
                _m.remember_wrapper(sid, meta["wrapper"])
            meta["wrapper_silent_gateway"] = bool((w or {}).get("silent_gateway"))
            meta["resume_cmd"] = resume_cmd(sid, meta.get("model"), info=w)
            job = d.get("job") or {}
            short = job_short(sid) if job else ""
            if short and job.get("state") in ("stopped", "failed") and _m is not None:
                settings_path = job_settings_path(short)
                entry = _m.wrapper_for_settings_path(settings_path)
                if entry:
                    command = _m.respawn_cmd(entry, short, meta.get("cwd") or "")
                    meta["job_gateway"] = {"wrapper": entry.get("name") or os.path.basename(entry["path"]),
                                           "commands": ([command] if command else []) + ["claude rm " + short]}
                elif not settings_path and job.get("state") == "failed" and (job.get("detail") or "").startswith("No LLM gateway"):
                    name = (meta["wrapper"] or {}).get("name")
                    if name:
                        meta["job_gateway"] = {"resume_on": name, "commands": ["claude rm " + short],
                                               "note": "Its background run failed before background gateways were fixed; Resume continues the conversation on " + name + "."}
            meta["mix"] = _m.session_mix(sid) if _m is not None else None
            if isinstance(d.get("mcp"), dict):
                try:
                    ac = __import__("%s.agent_cli" % __package__, fromlist=["agent_cli"])
                    d["mcp"]["reload_status"] = ac.mcp_reload_status(sid)
                except (ImportError, AttributeError):
                    d["mcp"]["reload_status"] = None
                status = d["mcp"]["reload_status"] or {}
                if d["mcp"].get("stale") or status.get("step") == "failed":
                    d["mcp"]["reload"] = mcp_reload_hint(sid, meta)
        cur = model_version(meta.get("model"))
        if cur and meta.get("gateway") != "openrouter":   # nudge is Anthropic-family logic
            family, cur_ver = cur
            newest_id = newest_models().get(family)
            newest_ver = model_version(newest_id) if newest_id else None
            if newest_ver and newest_ver[1] > cur_ver and load_model_keep().get(sid) != newest_id:
                meta["model_update"] = {
                    "id": newest_id,
                    "label": model_label(newest_id),
                    "current_label": model_label(meta.get("model")),
                }
        # title_claude / title_local_only: renaming a session in Bob (POST
        # /api/title) best-effort syncs the real Claude session by typing `/rename` into
        # an attached terminal (server._sync_title_to_claude) -- but that only works while
        # a terminal with `claude` in its foreground is open, so the client needs an
        # honest signal for "this title only exists in Bob" (design_handoff's
        # rename contract). title_claude is Claude's OWN name straight off its log
        # (meta.customTitle, set by a `/rename` line; else meta.aiTitle) -- "" for a
        # provider with no such concept (Auggie/Augment). title_local_only is True only
        # when ALL of: a Bob override is in effect (store.load_titles), it differs
        # from Claude's own customTitle, AND no successful sync was ever recorded for
        # EXACTLY that override (store.load_title_sync -- comparing against the CURRENT
        # override, not "was any sync ever recorded", so a later un-synced rename still
        # reports true even after an earlier one synced fine).
        meta["title_claude"] = meta.get("customTitle") or meta.get("aiTitle") or ""
        override = load_titles().get(sid)
        meta["title_local_only"] = bool(
            override and override != meta.get("customTitle")
            and load_title_sync().get(sid) != override
        )
    return d


def _note_hold(sid):
    try:
        worker = __import__("%s.term_notes" % __package__, fromlist=["term_notes"])
        return worker.hold_reason(sid)
    except Exception:
        return None


def _attached_pty(sid):
    """The term_vt `Pty` object with a live Claude CLI in its foreground, for any currently-
    open terminal opened against session `sid` — or None for no open terminal, an
    unattached shell, or if term_vt couldn't be imported at all. Never raises (this runs on
    every ~2s detail poll). The single shared lookup behind both `term_attached` (just
    `pty is not None`) and `term_tty` (`pty.id`) in parse_any() above, so there is exactly
    one definition of "attached" between the two, not a boolean and an id computed two
    different ways.

    Imported via __import__("%s.term_vt" % __package__, ...) rather than an ordinary
    package-relative import statement — same effect inside the real package
    (__package__ == "bob"), but this
    is an *expression*, not a `from `/`import ` statement, so scripts/bundle.py's
    strip_module() (which only drops top-level `import `/`from ` lines) leaves it alone and
    it survives into dist/bob.py as ordinary code instead of a relative import a
    flattened single-file script can't resolve. There, __package__ is None (the same
    guarded-import idiom server.py's terminal-tier loader relies on — see bundle.py), so the
    lookup fails and the except below returns None: an honest "no terminal tier" instead of
    a crash, with no bundler-side special case needed."""
    try:
        term_vt = __import__("%s.term_vt" % __package__, fromlist=["term_vt"])
    except Exception:
        return None
    try:
        with term_vt._LOCK:
            ptys = list(term_vt._session_ptys(sid))
        for p in ptys:
            if term_vt._foreground_is_claude(p.fd):
                return p
        return None
    except Exception:
        return None


DRILLS = ("output", "diff", "shell", "agent", "image", "thinking")
_SCAN_SLOTS = threading.BoundedSemaphore(2)
SCAN_SECONDS = 0.8


class SearchQueryError(ValueError):
    """Deliberate validation failure, not an exception from reading a provider."""


SCAN_CURSOR_RE = re.compile(r"[^:/]*:[0-9]{1,20}(?:s|h[0-9]{1,10})?:[0-9]{1,10}(?::[0-9a-f]{16})?")


def drill(sid, kind, arg, full=False, **page):
    """One drill-down view (output/diff/shell/agent) on ONE session, routed to the
    owning provider. This is the seam the /api/output|diff|shell|agent routes call —
    they must never reach into a single provider's session lookup, or every
    namespaced id 404s. None => the session doesn't exist (checked via exists()
    BEFORE calling the drill method, so a bogus id can't reach a provider's empty
    default and read back as 200)."""
    if kind not in DRILLS or (kind == "thinking" and not full):
        return None
    p = provider_for(sid)
    if not p:
        return None
    try:
        if not p.exists(sid):
            return None
        if kind == "thinking":
            if not _SCAN_SLOTS.acquire(blocking=False):
                return {"busy": True}
            try:
                return p.thinking_block(sid, *arg)
            finally:
                _SCAN_SLOTS.release()
        method = getattr(p, kind)
        if full and kind in ("output", "agent", "diff") and getattr(type(p), kind) is not getattr(Provider, kind):
            return method(sid, arg, full=True, **page)
        return method(sid, arg)
    except Exception:
        return None   # one broken session must not close the socket mid-poll


def resolve_ref(sid, kind, ref):
    """Resolve an opaque deep-link ref against ONE session's own items.

    Returns (value, None) on a unique match, else (None, error code). The ref is
    recomputed from each candidate path with the same session-salted path_ref,
    so there is no reverse map and no disk lookup outside that session. A 64-bit
    collision inside one session is DL-AMBIGUOUS, never guessed. Only `file` has
    a server caller; plan refs are resolved client-side from the plan shape.
    """
    if not isinstance(ref, str) or not re.fullmatch(r"[0-9a-f]{16}", ref):
        return None, "DL-TOKEN"
    if kind == "file":
        try:
            detail = parse_any(sid)
        except Exception:
            detail = None
        if not detail:
            return None, "DL-SESSION"
        values = [f.get("path") for f in (detail.get("files") or [])
                  if isinstance(f, dict) and isinstance(f.get("path"), str)]
        missing = "DL-FILE"
    else:
        return None, "DL-TOKEN"
    hits = [v for v in values if path_ref(sid, kind, v) == ref]
    if not hits:
        return None, missing
    if len(set(hits)) > 1:
        return None, "DL-AMBIGUOUS"
    return hits[0], None


def search_all(q):
    """Merge every provider's search hits and rank them together: title matches
    first, then hits in the user's own prompt, then by recency — across sources."""
    out = []
    for p in PROVIDERS:
        try:
            if p.available():
                out += p.search(q)
        except Exception:
            index = sys.modules.get('bob.tindex')
            if index is not None:
                index.note_search(False)
    out.sort(key=lambda r: (not r.get("titleMatch"), not r.get("inQuery"), -r.get("mtime", 0)))
    hidden = load_hidden()
    for r in out:
        r["hidden"] = r.get("id") in hidden
    return out


_SEARCH_LOCK = threading.Lock()
_SEARCH_RUNS = {}   # exact query text -> the run in flight; never a cache of finished runs


def search_shared(q):
    """search_all(q) as (hits, index report or None), run once for identical queries in flight.
    The first caller runs it; callers that arrive before it finishes get its result, or its
    error. The query is the whole key: search_all takes nothing else from the request.
    Callers share the returned objects, so they must not change them."""
    with _SEARCH_LOCK:
        run = _SEARCH_RUNS.get(q)
        leader = run is None
        if leader:
            run = _SEARCH_RUNS[q] = {"done": threading.Event(), "result": None, "error": None}
    if not leader:
        run["done"].wait()
        if run["error"] is not None:
            raise RuntimeError("the shared search failed") from run["error"]
        return run["result"]
    try:
        index = sys.modules.get('bob.tindex')
        if index is None:
            run["result"] = search_all(q), None
        else:
            with index.search_report() as report:   # per-thread, so waiters need the leader's copy
                hits = search_all(q)
            run["result"] = hits, report
        return run["result"]
    except BaseException as e:
        run["error"] = e
        raise
    finally:
        with _SEARCH_LOCK:
            del _SEARCH_RUNS[q]    # before waking anyone: a later request must start a fresh run
        run["done"].set()


# in-session search: scan ONE opened session's own content. Operates on the shared
# detail shape (the dict both parsers emit), so Claude and Auggie are covered by one
# implementation — no per-provider fork. Every item already carries full text, so the
# client opens a hit with the existing modals (openText/openDiff/openCmd) — no indices.
_SEARCH_KINDS = (   # (result kind, detail-dict key, field holding the searchable text)
    ("narration", "narrative", "text"),
    ("prompt",    "requests",  "text"),
    ("file",      "files",     "path"),
    ("command",   "commands",  "cmd"),
    ("todo",      "todos",     "content"),
)


def _snip(s, terms, width=160, source_offsets=False):
    """A ~one-line window around the first matched term, newlines flattened."""
    low = s.lower()
    hits = [low.find(t) for t in terms if low.find(t) >= 0]
    pos = min(hits) if hits else 0
    if source_offsets and len(low) != len(s):
        # Only owner snippets opt in; preserve remote and cross-session snippets.
        for original, ch in enumerate(s):
            pos -= len(ch.lower())
            if pos < 0:
                pos = original
                break
    start = max(0, pos - 30)
    out = " ".join(s[start:start + width].split())
    return ("…" if start else "") + out + ("…" if start + width < len(s) else "")


def _marks(snippet, terms, source_offsets=False):
    """Sorted, merged [start, end) Unicode code-point offsets in a snippet."""
    text = snippet or ""
    spans = []
    if source_offsets:
        low = text.lower()
        boundaries = (list(itertools.accumulate((len(c.lower()) for c in text), initial=0))
                      if len(low) != len(text) else None)
        for term in filter(None, terms):
            end = 0
            while (start := low.find(term, end)) >= 0:
                end = start + len(term)
                spans.append([bisect.bisect_right(boundaries, start) - 1,
                              bisect.bisect_left(boundaries, end)] if boundaries else [start, end])
    else:
        for term in filter(None, terms):
            spans.extend([m.start(), m.end()] for m in re.finditer(re.escape(term), text, re.IGNORECASE))
    spans.sort()
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def search_detail_legacy(d, q):
    """Filter a parsed detail dict `d` for q (keyword AND, case-insensitive) across
    its narration, prompts, files, commands and todos. Pure — the testable seam."""
    ql = (q or "").strip().lower()
    if not ql:
        return {"q": q or "", "total": 0, "hits": []}
    terms = ql.split()
    hits = []
    for kind, key, field in _SEARCH_KINDS:
        for x in (d.get(key) or []):
            s = x.get(field) or ""
            if s and all(t in s.lower() for t in terms):
                hits.append({"kind": kind, "t": x.get("t"), "text": s, "snippet": _snip(s, terms)})
    return {"q": q or "", "total": len(hits), "hits": hits}


_REMOTE_STRIP = {"narrative": {"id"}, "requests": {"id"},
                 "decisions": {"id", "pending_commands", "pending_more"}}


def remote_detail(d):
    """Preserve the old remote shapes without mutating the shared parse result."""
    detail = dict(d)
    auggie = (d.get("meta") or {}).get("source") == "auggie"
    fields = dict(_REMOTE_STRIP, agents={"id", "result"}) if auggie else _REMOTE_STRIP
    for field, strip in fields.items():
        if field not in d:
            continue
        detail[field] = []
        for row in d[field] or []:
            public = {k: v for k, v in row.items() if k not in strip}
            if field == "decisions" and row.get("kind") == "permission" and row.get("questions"):
                public["questions"] = [dict(q) for q in row["questions"]]
                public["tool"], public["agent"] = getattr(row, "remote", ("", "", ""))[:2]
                public["questions"][0]["q"] = permission_question_remote(row)
            detail[field].append(public)
    return detail


def _search_text(*parts):
    return "\n".join(str(part) for part in parts if part is not None and part != "")


def _detail_items(d):
    for kind, field, key in _SEARCH_KINDS:
        rows = d.get(field) or []
        for i, row in enumerate(rows):
            rec = {"kind": kind, "t": row.get("t"), "text": row.get(key) or "",
                   "id": row.get("id") or row.get("ref") or f"@{field}:{i}",
                   "idx": len(rows) - i - 1 if kind == "narration" else i}
            if kind in ("narration", "prompt"):
                rec["key"] = row.get("id") or ""
                agent = row.get("from_agent") or {}
                if agent.get("aid"):
                    rec["agent"] = agent["aid"]
            if kind == "todo":
                rec["text"] = _search_text(rec["text"], row.get("desc") or row.get("description"))
            if kind == "file" and row.get("ref"):
                rec["route"] = {"name": "session.diff", "value": row["ref"], "sid": d.get("id")}
            yield rec
    for i, row in enumerate(d.get("decisions") or []):
        text = []
        for question in row.get("questions") or []:
            text.extend((question.get("header"), question.get("q"), *(question.get("options") or [])))
        text.extend(cmd.get("cmd") for cmd in row.get("pending_commands") or [])
        yield {"kind": "decision", "text": _search_text(*text, row.get("answer")),
               "t": row.get("t"), "id": row.get("id") or f"@decisions:{i}", "decision": row}
    for field, kind, keys in (
        ("agents", "agent", ("desc", "prompt")), ("agents_bg", "agent", ("desc", "task")),
        ("shells", "shell", ("cmd", "desc", "last")), ("artifacts", "artifact", ("title", "url")),
        ("notes", "note", ("text",)), ("images", "image", ("media", "bytes", "from")),
    ):
        for i, row in enumerate(d.get(field) or []):
            if not isinstance(row, dict):
                if kind != "note" or not isinstance(row, str):
                    continue
                row = {"text": row}
            rec = {"kind": kind, "text": _search_text(*(row.get(k) for k in keys)),
                   "t": row.get("t") or row.get("ts"),
                   "id": (f"@{field}:{row['id']}" if kind == "agent" and row.get("id") else
                          row.get("id") or row.get("ref") or row.get("slug") or f"@{field}:{i}")}
            if kind == "agent" and row.get("aid"):
                rec["agent"] = row["aid"]
            if kind in ("shell", "image", "artifact"):
                value = {"shell": row.get("id"), "image": row.get("ref"), "artifact": row.get("slug")}[kind]
                if value:
                    rec["route"] = {"name": "session.artifacts" if kind == "artifact" else "session." + kind, "value": value, "sid": d.get("id")}
            yield rec
    plan = d.get("plan") or {}
    if plan.get("body"):
        yield {"kind": "plan", "text": plan["body"], "t": plan.get("t"), "id": plan.get("ref") or "@plan",
               "route": {"name": "session.plan", "sid": d.get("id"), "value": plan.get("ref")}}


def _session_hit(item, terms, keep_text):
    text = item["text"]
    snip = _snip(text, terms, width=158, source_offsets=True)  # leave room for both ellipses
    hit = {k: v for k, v in item.items() if k != "text"}
    hit.update(label=item["kind"], snippet=snip, marks=_marks(snip, terms, source_offsets=True),
               dup=f"{item['kind']}:{item['id']}")
    if keep_text:
        hit["text"] = text
    return hit


def search_detail(d, q):
    terms = (q or "").lower().split()
    hits = [_session_hit(item, terms, True) for item in _detail_items(d)
            if item["text"] and text_has(item["text"], terms)] if terms else []
    return {"q": q or "", "total": len(hits), "hits": hits}


def search_session(sid, q, local=False):
    d = (parse_any(sid) or {}) if (q or "").strip() else {}
    if not local:
        return search_detail_legacy(remote_detail(d), q)
    p = provider_for(sid)
    warm = getattr(p, "remember_search_shells", None)
    if warm and d:
        warm(sid, d)
    result = search_detail(d, q)
    result["deep"] = bool(p and p.deep_search)
    if p and not p.deep_search:
        label = {"auggie:": "Auggie", "augment-vscode:": "Augment VS Code",
                 "augment-cursor:": "Cursor"}.get(p.prefix, "this provider's")
        result["notice"] = (f"For {label} sessions, search covers what the session view shows. "
                            "Command output and tool calls aren't searched.")
    return result


def scan_session(sid, q, cursor=""):
    """One nonblocking process-wide slot for one provider slice."""
    p = provider_for(sid)
    if not p or not p.deep_search:
        raise SearchQueryError("Full search is not available for this provider")
    if cursor and (len(cursor) > 256 or not SCAN_CURSOR_RE.fullmatch(cursor)):
        raise SearchQueryError("Invalid search cursor")
    terms = (q or "").lower().split()
    if not terms:
        return {"items": [], "cursor": "", "share": 1.0, "skipped": 0, "missed": 0, "thinking_hidden": 0}
    if not _SCAN_SLOTS.acquire(blocking=False):
        return {"busy": True}
    try:
        result = p.scan_items(sid, terms, cursor, time.monotonic() + SCAN_SECONDS)
        result["items"] = [_session_hit(item, terms, item.get("keep_text", False)) for item in result["items"]]
        for hit in result["items"]:
            hit.pop("keep_text", None)
        return result
    finally:
        _SCAN_SLOTS.release()


SEARCH_TYPES = ("session", "plan", "artifact", "prompt")


def _search_hit(typ, ident, title, snippet, terms, mtime, project, open_target, open_args,
                hidden=False):
    """One unified search hit. Every type carries the same shape so the shared
    results page renders a session, a plan, an artifact and a prompt with one
    row builder."""
    return {
        "type": typ,
        "id": ident,
        "title": title or "",
        "snippet": snippet or "",
        "marks": _marks(snippet or "", terms),
        "mtime": mtime or 0,
        "project": project or "",
        "hidden": bool(hidden),
        "open": {"target": open_target, "args": open_args},
    }


# One computed search per (query, prompt-visibility) for a short window. The
# session scan is the expensive part and search_shared only coalesces callers
# that overlap in flight; a user paging through one query would otherwise
# re-scan it for every page. `type`/`offset`/`limit` are applied after this.
_RANKED_TTL = 30.0
_RANKED_MAX = 16
_RANKED_MEMO = {}


def _collect_ranked(ql, session_hits, include_prompts):
    """Build the full ranked list and per-type counts for one query.

    Sessions come from search_shared() (via the caller); plans, artifacts and
    prompts are filtered here with the SAME keyword-AND semantics so all four
    types agree. Snippets are built from the same combined text the filter
    uses, so every mark lands on a real match.
    """
    terms = ql.lower().split()
    counts = {t: 0 for t in SEARCH_TYPES}
    if not isinstance(session_hits, list):
        session_hits = []
    ranked = []   # (not titleMatch, not inQuery, -mtime, hit) -- same order as search_all
    for h in session_hits:
        snip = h.get("snippet") or ""
        hit = _search_hit("session", h.get("id") or "", h.get("title") or "",
                          snip, terms, h.get("mtime") or 0, h.get("project") or "",
                          "session", {"id": h.get("id") or ""},
                          hidden=bool(h.get("hidden")))
        ranked.append((not h.get("titleMatch"), not h.get("inQuery"),
                       -(h.get("mtime") or 0), hit))
    counts["session"] = len(session_hits)

    try:
        plan_res = plans.list_plans(q="", limit=10 ** 9)
        plan_rows = plan_res.get("plans") or []
        if not isinstance(plan_rows, list):
            plan_rows = []
    except Exception:
        plan_rows = []
    plan_n = 0
    for row in plan_rows:
        body = ""
        try:
            body = plans.read_body(row.get("path")) or ""
        except Exception:
            body = ""
        combined = (row.get("title") or "") + " " + body
        if not all(t in combined.lower() for t in terms):
            continue
        plan_n += 1
        snip = _snip(combined, terms)
        hit = _search_hit("plan", row.get("sid") or "", row.get("title") or "",
                          snip, terms, row.get("updated_at") or 0, row.get("project") or "",
                          "plans", {"tab": "plans", "q": row.get("title") or ql})
        title_l = (row.get("title") or "").lower()
        ranked.append((not all(t in title_l for t in terms), True,
                       -(row.get("updated_at") or 0), hit))
    counts["plan"] = plan_n

    try:
        art_res = plans.list_artifacts(q="", limit=10 ** 9)
        art_rows = art_res.get("artifacts") or []
        if not isinstance(art_rows, list):
            art_rows = []
    except Exception:
        art_rows = []
    art_n = 0
    for row in art_rows:
        titles = [a.get("title") or "" for a in (row.get("artifacts") or []) if isinstance(a, dict)]
        combined = (row.get("title") or "") + " " + " ".join(titles)
        if not all(t in combined.lower() for t in terms):
            continue
        art_n += 1
        snip = _snip(combined, terms)
        first_title = next((t for t in titles if t), "")
        hit = _search_hit("artifact", row.get("sid") or "", row.get("title") or "",
                          snip, terms, row.get("updated_at") or 0, row.get("project") or "",
                          "plans", {"tab": "artifacts",
                                    "q": row.get("title") or first_title or ql})
        title_l = (row.get("title") or "").lower()
        ranked.append((not all(t in title_l for t in terms), True,
                       -(row.get("updated_at") or 0), hit))
    counts["artifact"] = art_n

    prompt_hits = []
    prompt_rows = []
    if include_prompts:
        try:
            prompt_rows = load_prompts()
        except Exception:
            prompt_rows = []
        if not isinstance(prompt_rows, list):
            prompt_rows = []
    for row in prompt_rows:
        if not isinstance(row, dict):
            continue
        name, body = row.get("name") or "", row.get("body") or ""
        hay = (name + " " + body).lower()
        if not all(t in hay for t in terms):
            continue
        text = body if body and all(t in body.lower() for t in terms) else name
        snip = _snip(text, terms) if text else ""
        hit = _search_hit("prompt", name, name, snip, terms,
                          row.get("last") or 0, "", "config", {"section": "Server"})
        prompt_hits.append(hit)
        title_l = name.lower()
        ranked.append((not all(t in title_l for t in terms), True,
                       -(row.get("last") or 0), hit))
    counts["prompt"] = len(prompt_hits)
    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    return ranked, counts


def _ranked_for(ql, include_prompts=True):
    """(ranked, counts, report) for one query, memoized for _RANKED_TTL."""
    key = (ql, bool(include_prompts))
    now = time.time()
    hit = _RANKED_MEMO.get(key)
    if hit is not None and now - hit[0] < _RANKED_TTL:
        return hit[1], hit[2], hit[3]
    session_hits, report = search_shared(ql)
    ranked, counts = _collect_ranked(ql, session_hits, include_prompts)
    if len(_RANKED_MEMO) >= _RANKED_MAX:
        oldest = min(_RANKED_MEMO.items(), key=lambda kv: kv[1][0])[0]
        _RANKED_MEMO.pop(oldest, None)
    _RANKED_MEMO[key] = (now, ranked, counts, report)
    return ranked, counts, report


def _search_everything(q, type="", offset=0, limit=50, session_hits=None,
                       include_prompts=True):
    """Internal search: returns (public result, index report or None)."""
    ql = (q or "").strip()
    terms = ql.lower().split()
    try:
        offset = max(0, int(offset))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError):
        limit = 50
    counts = {t: 0 for t in SEARCH_TYPES}
    if not terms:
        return {"q": q or "", "total": 0, "counts": counts, "hits": [],
                "truncated": False}, None
    if session_hits is None:
        ranked, counts, report = _ranked_for(ql, include_prompts)
    else:
        # The test seam: caller already ran the session search; bypass the memo.
        ranked, counts = _collect_ranked(ql, session_hits, include_prompts)
        report = None
    if type:
        ranked = [r for r in ranked if r[3]["type"] == type] if type in counts else []
    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    hits = [r[3] for r in ranked]
    total = len(hits)
    page = hits[offset:offset + limit] if limit else []
    return {"q": q or "", "total": total, "counts": counts, "hits": page,
            "truncated": offset + len(page) < total}, report


def search_everything(q, type="", offset=0, limit=50, session_hits=None,
                      include_prompts=True):
    """One typed search across sessions, plans, artifacts and prompts.

    `counts` always covers every type; `type` filters only `hits` (and `total`,
    which is the filtered hit count used for paging). Sessions come from
    search_shared() so the existing single-flight/tindex path is reused; the
    full ranked result is memoized briefly so paging one query does not rescan.
    include_prompts=False is the read-only caller: prompt names/bodies are not
    read at all and counts["prompt"] stays 0.
    """
    result, _report = _search_everything(q, type, offset, limit,
                                         session_hits=session_hits,
                                         include_prompts=include_prompts)
    return result

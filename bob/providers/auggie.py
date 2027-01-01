import glob, json, os, re, sys, time
from ..config import NARRATION_CAP
from .. import config
from ..util import _dur, _names, _short_title, _first_line, _window, _iso_epoch, _ts_epoch, _git_branch, cmd_kind, TEST_RE, COMMIT_MSG_RE, collect_prs, note_pr_states, prs_sorted, pr_worked, push_when, PR_CREATE_RE, unified, safe_path_component, path_ref, context_window, todo_summary, todo_times_approximate, now_phrase, usage_identifier, usage_number, cost_add, cost_summary, is_bob_line
from ..util import usage_mix_new, usage_mix_add, usage_mix_result, context_series, image_metadata, image_decode, image_safe_path, IMAGE_RECORD_LIMIT
from ..overview import build_overview, build_heartbeat, empty_heartbeat
from ..store import load_titles, load_tasks, load_notes
from .base import Provider, DirectScanRequired


def _augment_dirs():
    """Auggie's indexed workspace roots, longest (most specific) first."""
    try:
        with open(os.path.join(config.AUGMENT_DIR, "settings.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        return sorted([d for d in (s.get("indexingAllowDirs") or []) if isinstance(d, str)],
                      key=len, reverse=True)
    except (OSError, ValueError):
        return []


def _augment_cwd():
    dirs = _augment_dirs()
    return dirs[0] if dirs else ""


def _auggie_ide_cwd(d):
    """Auggie records the session's real working dir in each request's IDE state
    node — the analog of Claude's per-session `cwd`. Take the most recent one."""
    cwd = ""
    for m in d.get("chatHistory") or []:
        for rn in (m.get("exchange") or {}).get("request_nodes") or []:
            ide = rn.get("ide_state_node") if isinstance(rn, dict) else None
            if not isinstance(ide, dict):
                continue
            term = ide.get("current_terminal") or {}
            c = (term.get("current_working_directory")
                 or ide.get("repository_root") or ide.get("folder_root"))
            if isinstance(c, str) and c:
                cwd = c   # latest exchange wins
    return cwd


def _auggie_cwd(file_paths):
    """Fallback when a session has no IDE-state cwd: pick the indexed root that
    contains this session's changed files, else the default indexed root."""
    dirs = _augment_dirs()
    for fp in file_paths:
        for d in dirs:
            if isinstance(fp, str) and (fp == d or fp.startswith(d + os.sep)):
                return d
    return dirs[0] if dirs else ""


_ASTATE = {"COMPLETE": "completed", "COMPLETED": "completed", "DONE": "completed",
           "IN_PROGRESS": "in_progress", "STARTED": "in_progress"}


def _auggie_all():
    """(uuid -> task dict for every task file (roots + sub-tasks), with _mtime; count of
    task files that existed but failed to parse). Auggie's equivalent of a truncated Claude
    JSONL line: this reads a whole JSON file per task, so a corrupt one used to just vanish
    from the todo tree with no trace -- `failed` lets parse_auggie (the detail path, via
    _auggie_todos_for below) report that honestly instead."""
    m = {}
    failed = 0
    for f in glob.glob(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks", "*")):
        try:
            with open(f, encoding="utf-8") as fh:
                t = json.load(fh)
        except (OSError, ValueError):
            failed += 1
            continue
        if isinstance(t, dict) and t.get("uuid"):
            t["_mtime"] = os.path.getmtime(f)
            m[t["uuid"]] = t
    return m, failed


def _auggie_resolve(root, get, seen=None):
    """A root's subTasks are UUID references to other task files — flatten them
    (depth-first, cycle-safe) into todo dicts. `get(uuid)` fetches one task dict
    (or None); the two callers below differ only in how they fetch — a preloaded
    map for the full detail parse vs. a direct per-uuid file read for the list
    view — so this tree-walk/normalize logic exists exactly once."""
    seen = seen if seen is not None else set()
    out = []
    for ref in root.get("subTasks") or []:
        if not isinstance(ref, str) or ref in seen:
            continue
        seen.add(ref)
        st = get(ref)
        if not st:
            continue
        name = st.get("name") or st.get("description") or ""
        out.append({"content": name,
                    "status": _ASTATE.get((st.get("state") or "").upper(), "pending"),
                    "activeForm": name,
                    # No EXACT started_at/ended_at here (unlike Claude): the task-storage
                    # file's own "lastUpdated" is a single last-write instant, not a start/end
                    # pair, and the update_tasks/add_tasks tool calls in the session's own
                    # chatHistory key each task by a short per-call id that does NOT match this
                    # file's uuid (confirmed against a real session: update_tasks used ids like
                    # "63a4cp3bxdwD2oqwQ1pWLZ" while task-storage files are named by uuid) — so
                    # there is no reliable ID join back to THIS todo. Default to null, same shape
                    # as Claude's todos; parse_auggie (the detail path, via _auggie_todos_for)
                    # backfills these APPROXIMATELY by NAME afterward, off its own single
                    # chatHistory pass — see _TASK_LINE_RE above and the join loop right after
                    # `todos = _auggie_todos_for(...)` in parse_auggie. The list path
                    # (_auggie_todos_for_list) does not, so these two stay null there.
                    "started_at": None, "ended_at": None})
        out.extend(_auggie_resolve(st, get, seen))
    return out


def _load_task_file(uuid):
    """One task-storage file by its uuid (== its filename, confirmed against real
    files on disk). Used for the list-time cheap path below — NOT _auggie_all()'s
    glob-everything, which is fine once per detail parse but far too much (223
    files on this machine) to redo per session on every /api/list poll."""
    if not uuid:
        return None
    try:
        with open(os.path.join(config.AUGMENT_DIR, "task-storage", "tasks", uuid), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


_AUGGIE_LIST_CACHE = {}


def _auggie_first_request(chat):
    for m in chat or []:
        r = (m.get("exchange") or {}).get("request_message")
        if isinstance(r, str) and r.strip() and not r.lstrip().startswith("<") and not is_bob_line(r):
            return " ".join(r.split())[:200]
    return ""


def _auggie_last_narration(chat):
    """Most recent assistant reply text in the transcript — cheap because list_auggie()'s
    cache-miss path already loads the FULL session JSON (unlike Claude, which only tails),
    so this reads no extra bytes; it just picks the last non-empty response_text out of what
    is already in memory. Feeds the session-list `now_line` field's narration fallback —
    parity with Claude's tail-derived last_text (see providers/claude.py's _tail_scan)."""
    for m in reversed(chat or []):
        if not isinstance(m, dict):
            continue
        ex = m.get("exchange")
        resp = ex.get("response_text") if isinstance(ex, dict) else None
        if isinstance(resp, str) and resp.strip():
            return resp.strip()[:200]
    return ""


def _auggie_current_model(chat):
    """Latest model_id off this session's chatHistory -- scans backward for the last exchange
    that actually carries one (a later exchange can be a bare pending request with no
    model_id yet), same "what's true right now" framing as now_line/last_text (a session can
    switch models mid-run, same as Claude). Shared by list_auggie's session-LIST `model` field
    and parse_auggie's detail `meta.model` so there is exactly one derivation, not two."""
    for m in reversed(chat or []):
        if not isinstance(m, dict):
            continue
        ex = m.get("exchange")
        mid = ex.get("model_id") if isinstance(ex, dict) else None
        if isinstance(mid, str) and mid:
            return mid
    return ""


# Fixed prefixes Auggie's OWN pre-exec guards write into a launch-process tool_result's
# `content` when they refuse to run a command at all -- the Auggie equivalent of Claude's
# `_BASH_REFUSAL_PREFIXES` (providers/claude.py), same reasoning: a command Auggie itself
# never ran can't be what broke the user's work. Confirmed against every launch-process
# is_error result on this machine's real corpus (reports/drift/): the one framework-refusal
# pattern found there is a pre-exec shell-syntax guard; "Tool use rejected with user
# message:" (an explicit user rejection, seen on other Auggie tool types in this same
# corpus) is included defensively even though it wasn't observed on launch-process here.
_AUGGIE_REFUSAL_PREFIXES = (
    "Error: Backticks are not allowed in shell commands",  # pre-exec shell-syntax guard
    "Tool use rejected with user message:",                 # explicit user rejection
)


def _auggie_is_real_launch_error(text):
    """True iff a launch-process tool_result's content (already known `is_error`)
    reflects the command actually RUNNING and exiting nonzero -- not one of Auggie's
    own never-ran-at-all refusals (see `_AUGGIE_REFUSAL_PREFIXES` above). Non-string/
    empty content (Auggie's tool_result_node doesn't always carry `content` at all)
    can't be classified either way -- treated as real (True) so an is_error result is
    never silently hidden just because its content couldn't be read.

    # ponytail: textual match on Auggie's own fixed refusal strings, same ceiling as
    # Claude's _is_real_bash_error -- if a future Auggie version rewords one, this
    # silently stops catching it. Upgrade path: re-grep a fresh ~/.augment/sessions/
    # *.json corpus for launch-process is_error content and extend the tuple above.
    """
    if not isinstance(text, str) or not text:
        return True
    return not text.startswith(_AUGGIE_REFUSAL_PREFIXES)


def _auggie_fail_cmd(chat):
    """Board "failing" tile signal (~ Claude's _tail_scan `fail_cmd`) — zero extra I/O:
    list_auggie()'s cache-miss path already loads the FULL session JSON (see
    _auggie_last_narration above), so this just reads what's already in memory. Tracks
    each `launch-process` (~Bash) tool_use's id -> command text as it's seen, then the
    matching tool_result_node's `is_error` (Auggie DOES store exit status — same join
    parse_auggie's `errors_by_id` does over the whole file, per _auggie_todos_for's
    sibling comment above) decides pass/fail. Auggie files a tool result under the
    NEXT exchange's request_nodes (see the module note near errors_by_id below), so
    results are seen strictly after their call in this single forward pass. Latest REAL
    launch-process result wins — a later PASS clears an earlier FAIL, same "what's
    true right now" rule as _auggie_current_model — so this is None unless the most
    recently completed command actually RAN and errored (see _auggie_is_real_launch_error:
    a command Auggie's own guard refused to run at all is not a real failure)."""
    bash_cmds = {}   # tool_use_id -> command text[:60]
    fail_cmd = None
    for m in chat or []:
        ex = m.get("exchange") or {}
        for rn in ex.get("request_nodes") or []:
            trn = rn.get("tool_result_node") if isinstance(rn, dict) else None
            if not isinstance(trn, dict):
                continue
            tid = trn.get("tool_use_id")
            if tid in bash_cmds:
                if trn.get("is_error"):
                    content = trn.get("content")
                    text = content if isinstance(content, str) else (json.dumps(content) if content else "")
                    if _auggie_is_real_launch_error(text):
                        fail_cmd = bash_cmds[tid]
                    # else: Auggie's own pre-exec guard blocked it -- not a real failure
                else:
                    fail_cmd = None
        for rn in ex.get("response_nodes") or []:
            call = rn.get("tool_use")
            if isinstance(call, dict) and call.get("tool_name") == "launch-process":
                c = _tool_input(call).get("command")
                if isinstance(c, str) and c and call.get("tool_use_id"):
                    bash_cmds[call["tool_use_id"]] = c[:60]
    return fail_cmd


def _auggie_state(chat):
    """(waiting, ended) for the sidebar — parity with Claude's _tail_fields. `waiting`:
    an ask-user is still unanswered. `ended`: the last exchange finished with an assistant
    response (Auggie's 'completed last run'). Answers to ask-user arrive as a later
    exchange's request_nodes tool_result_node."""
    open_asks, last_resp = set(), False
    for m in chat or []:
        ex = m.get("exchange") or {}
        for rn in ex.get("request_nodes") or []:
            trn = rn.get("tool_result_node") if isinstance(rn, dict) else None
            if isinstance(trn, dict):
                open_asks.discard(trn.get("tool_use_id"))     # the user answered -> closed
        for rn in ex.get("response_nodes") or []:
            call = rn.get("tool_use")
            if isinstance(call, dict) and call.get("tool_name") == "ask-user":
                open_asks.add(call.get("tool_use_id"))
        resp = ex.get("response_text")
        last_resp = isinstance(resp, str) and bool(resp.strip())
    waiting = bool(open_asks)
    return waiting, (not waiting) and last_resp


def _auggie_todos_for(root_uuid):
    """(todos, parse_error) -- parse_error is parse_auggie's detail-dict signal (same
    contract as Claude's, see providers/claude.py's parse_session), None unless at least
    one task-storage file existed but failed to parse. No exact "line" for a family of
    separate files, so `line` stays None; `parsed_before` is how many todos were still
    recovered despite the failure -- everything _auggie_resolve could reach stays shown,
    unchanged, same as Claude's per-line skip."""
    if not root_uuid:
        return [], None
    allmap, failed = _auggie_all()
    root = allmap.get(root_uuid)
    todos = _auggie_resolve(root, allmap.get) if root else []
    parse_error = {"line": None, "parsed_before": len(todos)} if failed else None
    return todos, parse_error


# Fallback for the gap _auggie_resolve documents above: add_tasks/update_tasks key each
# task by a short per-call id (e.g. "63a4cp3bxdwD2oqwQ1pWLZ") that does NOT match the
# task-storage file's uuid, so there is no reliable ID join for started_at/ended_at. But
# every add_tasks/update_tasks tool_result_node echoes that id alongside the task's own
# NAME text ("[x] UUID:<id> NAME:<name> DESCRIPTION:…" — confirmed against real sessions),
# and update_tasks' own tool_use input carries (id, state) transitions in that SAME id
# space — both collected in parse_auggie's own single chatHistory pass below, right beside
# everything else it already reads off request_nodes/response_nodes (no second traversal).
# A todo (built from task-storage, which carries the real "name" text too — confirmed
# identical, character for character, on this machine) is matched back by NORMALISED NAME,
# not id, same conservative rule as _auggie_resolve's: refuse to guess whenever a name
# doesn't pin down exactly one chat-side id.
_TASK_LINE_RE = re.compile(r"^\[.\]\s*UUID:(\S+)\s+NAME:(.*?)\s+DESCRIPTION:", re.M)


def _norm_task_name(s):
    """trim + collapse whitespace + casefold — the normalisation the name join uses on
    both sides (a todo's content and a chatHistory task's NAME)."""
    return " ".join((s or "").split()).casefold()


def _auggie_todos_for_list(root_uuid):
    """List-time equivalent of _auggie_todos_for: reads only the task files this
    session's own tree references (root + descendants, by direct uuid path) —
    bounded by that session's todo count, not by every task file on disk."""
    if not root_uuid:
        return []
    root = _load_task_file(root_uuid)
    return _auggie_resolve(root, _load_task_file) if root else []


_AUGGIE_BILL_CACHE = {}   # (path, mtime, since) -> (usd, sessions, unpriced)


def month_cost(since):
    """Local Auggie cost since epoch `since` -> {"usd","sessions","unpriced","sources"}. Reads only the legacy
    ~/.augment/sessions/*.json (shape confirmed from real files); the sessions-v2 layout has no confirmed
    shape yet, so it is NOT read. A file whose mtime is before `since` is never opened. Each billed exchange
    counts when its own `finishedAt` >= since (else the file's `modified` decides); the session-level sub-agent
    cost counts when `modified` >= since. A non-numeric billed value adds 0 and is counted in `unpriced`."""
    usd, sessions, unpriced = 0.0, 0, 0
    for f in glob.glob(os.path.join(config.AUGGIE_SESSIONS, "*.json")):
        try:
            mt = os.path.getmtime(f)
        except OSError:
            continue
        if mt < since:
            continue
        key = (f, mt, since)
        hit = _AUGGIE_BILL_CACHE.get(key)
        if hit is None:
            try:
                with open(f, encoding="utf-8") as fh:
                    d = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(d, dict):
                continue
            fmod = _iso_epoch(d.get("modified")) or mt
            u, n_un, hit_any = 0.0, 0, False
            for m in d.get("chatHistory") or []:
                if not isinstance(m, dict):
                    continue
                ts = _ts_epoch(m.get("finishedAt")) if m.get("finishedAt") else 0.0
                if (ts or fmod) < since:
                    continue
                for rn in (m.get("exchange") or {}).get("response_nodes") or []:
                    bm = rn.get("billing_metadata") if isinstance(rn, dict) else None
                    if not isinstance(bm, dict):
                        continue
                    try:
                        v = float(bm.get("cost_usd") or 0)
                        if v != v or v in (float("inf"), float("-inf")):
                            raise ValueError
                        u += v
                        hit_any = True
                    except (TypeError, ValueError):
                        n_un += 1
            if fmod >= since:
                sub = _sub_agent_usd(d)
                if sub:
                    u += sub
                    hit_any = True
            hit = (u, 1 if hit_any else 0, n_un)
            if len(_AUGGIE_BILL_CACHE) > 4000:
                _AUGGIE_BILL_CACHE.clear()
            _AUGGIE_BILL_CACHE[key] = hit
        usd += hit[0]
        sessions += hit[1]
        unpriced += hit[2]
    return {"usd": usd, "sessions": sessions, "unpriced": unpriced, "sources": ["~/.augment/sessions"]}


def _auggie_turn_end(history):
    if not isinstance(history, list) or not history or not isinstance(history[-1], dict):
        return None
    last = history[-1]
    return (_ts_epoch(last.get("finishedAt")) or None) if last.get("completed") is True else None


def list_auggie():
    """Auggie CLI sessions live at ~/.augment/sessions/<id>.json (the local transcripts)."""
    titles = load_titles()
    default_cwd = _augment_cwd()
    out = []
    for f in glob.glob(os.path.join(config.AUGGIE_SESSIONS, "*.json")):
        try:
            mt = os.path.getmtime(f)
        except OSError:
            continue
        hit = _AUGGIE_LIST_CACHE.get(f)
        if hit and hit[0] == mt:
            e = hit[1]
        else:
            try:
                with open(f, encoding="utf-8") as fh:
                    d = json.load(fh)
            except (OSError, ValueError):
                continue
            sid = d.get("sessionId") or os.path.basename(f)[:-5]
            req = _auggie_first_request(d.get("chatHistory"))
            waiting, ended = _auggie_state(d.get("chatHistory"))
            e = {"sid": sid,
                 "title": d.get("customTitle") or (_short_title(req) if req else "Auggie session"),
                 "prompt": req,
                 "cwd": _auggie_ide_cwd(d),   # real per-session working dir (like Claude)
                 "waiting": waiting, "ended": ended, "turn_end": _auggie_turn_end(d.get("chatHistory")),
                 "root": d.get("rootTaskUuid"),
                 # narration fallback for now_line -- free here, see _auggie_last_narration
                 "last_text": _auggie_last_narration(d.get("chatHistory")),
                 "model": _auggie_current_model(d.get("chatHistory")),
                 # board "failing" tile signal -- free here too, see _auggie_fail_cmd
                 "fail_cmd": _auggie_fail_cmd(d.get("chatHistory")),
                 "mtime": _iso_epoch(d.get("modified")) or mt}
            _AUGGIE_LIST_CACHE[f] = (mt, e)
        gid = "auggie:" + e["sid"]
        cwd = e.get("cwd") or default_cwd
        # Recomputed every call (not cached alongside `e`): a task's status can change without
        # touching this session's own file, so gating it on the session file's mtime would go stale.
        # _auggie_todos_for_list only reads this session's own task-tree files, so it's still cheap.
        todo_total, todo_done, todo_current, todo_current_index = todo_summary(_auggie_todos_for_list(e.get("root")))
        # now_line: parity with Claude's (providers/claude.py, list_sessions) -- LIVE only
        # (inside LIVE_WINDOW, not ended), same priority (waiting > in-progress todo >
        # narration), off data already in hand: `todo_current` just computed above, and
        # e["waiting"]/e["last_text"] cached alongside everything else in _AUGGIE_LIST_CACHE
        # (no extra file access -- the whole session JSON was already loaded to build `e`).
        # No background-agent concept for Auggie (see the "bg": 0 field below), so that
        # branch is skipped entirely rather than faked.
        now_line = ""
        if (time.time() - e["mtime"]) < config.LIVE_WINDOW and not e.get("ended"):
            if e.get("waiting"):
                now_line = "⧖ waiting for your answer"
            elif todo_current:
                now_line = "▶ " + now_phrase(todo_current)
            elif e.get("last_text"):
                now_line = now_phrase(e["last_text"])
        out.append({
            "id": gid, "project": os.path.basename(cwd) if cwd else "Augment", "cwd": cwd,
            "title": titles.get(gid) or e["title"],
            "prompt": e["prompt"], "source": "auggie", "mtime": e["mtime"],
            "agent": False, "group": "", "groupLabel": "", "parentId": "", "bg": 0, "first": 0, "agent_files_n": 0,   # Auggie has no background-agent/SDK model
            "shells_running": 0,   # Auggie has no background-shell concept either -- honest 0, not omitted
            "waiting": e.get("waiting", False), "ended": e.get("ended", False), "turn_end": e.get("turn_end"),
            "todo_total": todo_total, "todo_done": todo_done, "todo_current": todo_current,
            "todo_current_index": todo_current_index,
            "pr_num": None, "pr_url": None, "pr_repo": None, "pr_state": "",  # Auggie has no PR extraction
            "now_line": now_line,
            "model": e.get("model") or "",
            # board "failing" tile signal (ext_cr_board.js's sessionState()) — honestly
            # None when nothing failed, never omitted. See _auggie_fail_cmd.
            "fail_cmd": e.get("fail_cmd"),
            "last_text": e.get("last_text") or "",   # newest narration (seam -> headline, then dropped)
        })
    return out


def _tool_input(call):
    """A tool_use's input_json — Auggie writes it as a JSON *string* in real logs
    (a dict in older ones / fixtures). Always hand back a dict."""
    inp = call.get("input_json")
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            inp = {}
    return inp if isinstance(inp, dict) else {}


def _edit_pairs(inp):
    """The (old, new) string pairs of one str-replace-editor call, in order.
    Auggie numbers multi-edits `old_str_1/new_str_1 … old_str_N/new_str_N`; some
    calls use the unnumbered `old_str/new_str`, and `command:"insert"` supplies
    only `new_str_N` (an insertion — nothing removed)."""
    pairs = []
    if "old_str" in inp or "new_str" in inp:
        pairs.append((inp.get("old_str") or "", inp.get("new_str") or ""))
    n = 1
    while ("old_str_%d" % n) in inp or ("new_str_%d" % n) in inp:
        pairs.append((inp.get("old_str_%d" % n) or "", inp.get("new_str_%d" % n) or ""))
        n += 1
    return pairs


def _abs(p, cwd):
    """Auggie logs most edit paths RELATIVE to the session's cwd (397 of 427
    str-replace-editor calls on this machine). Anchor them so the Files panel and
    its /api/file full-text lookup point at a real path, like Claude's absolute ones."""
    if not p:
        return p
    return p if os.path.isabs(p) else (os.path.join(cwd, p) if cwd else p)


def _touch(files, path, ts, created=False):
    """Record one edit on the shared files entry ({path, ops, created, last}) —
    the same shape parse_session() builds for Claude, so one renderer serves both."""
    e = files.setdefault(path, {"path": path, "ops": 0, "created": created})
    e["ops"] += 1
    e["last"] = ts
    if created:
        e["created"] = True
    return e


def _safe_session_id(session_id):
    """Thin alias for the shared seam sanitiser (bob.util.safe_path_component)
    — kept so the existing call sites/tests in this module read naturally. The real
    logic (and its rationale) lives at the seam so every provider shares one
    implementation instead of forking it."""
    return safe_path_component(session_id)


def _load_auggie(session_id):
    """(session dict, path). (None, None) means no such session file exists at all
    (bad/unsafe id, or nothing on disk for it) -- parse_auggie's genuinely-missing
    case. (None, f) with f the real path means the file EXISTS but failed to parse
    (corrupt/truncated JSON) -- parse_auggie's degraded case (see FIX 2): the two
    are deliberately distinguishable by whether the second element is None, not
    just whether the first is."""
    session_id = _safe_session_id(session_id)
    if session_id is None:
        return None, None
    f = os.path.join(config.AUGGIE_SESSIONS, session_id + ".json")
    if not os.path.isfile(f):
        return None, None
    try:
        with open(f, encoding="utf-8") as fh:
            return json.load(fh), f
    except (OSError, ValueError):
        return None, f


def _auggie_results(d):
    """tool_use_id -> tool_result_node. Auggie files every tool result under the
    NEXT exchange's `request_nodes`, and every one of them carries `is_error` and
    the verbatim `content` — the join that gives commands their ok flag and their
    output (Claude's `errors_by_id` equivalent)."""
    out = {}
    for m in d.get("chatHistory") or []:
        for rn in (m.get("exchange") or {}).get("request_nodes") or []:
            trn = rn.get("tool_result_node") if isinstance(rn, dict) else None
            if isinstance(trn, dict) and trn.get("tool_use_id"):
                out[trn["tool_use_id"]] = trn
    return out


def _degraded_auggie_detail(session_id, f):
    """Minimal but VALID detail dict for a session whose file exists on disk but
    failed to parse (see FIX 2): every key the shared shape requires, honest
    empty lists/zeros, and `parse_error` populated so the client's existing
    degraded banner fires -- same {"line", "parsed_before"} contract as every
    other provider's parse_error (see _auggie_todos_for above). `line` is always
    None here (a whole-file JSON parse failure has no single line to point at,
    unlike a truncated JSONL line); `parsed_before` is 0 because nothing at all
    could be recovered from an unparseable file. Only reached from parse_auggie
    when `_load_auggie` reports the file EXISTS (f is not None) -- a session id
    with no file at all still returns None outright, unchanged."""
    gid = "auggie:" + session_id
    title = load_titles().get(gid) or "Auggie session (unreadable)"
    try:
        mt = os.path.getmtime(f)
    except OSError:
        mt = time.time()
    return {
        "meta": {"cwd": "", "title": title, "source": "auggie", "entrypoint": "auggie",
                 "gitBranch": "", "model": ""},
        "todos": [],
        "todo_times_approximate": todo_times_approximate("auggie"),
        "files": [], "reads": [], "commands": [], "commits": [], "tests": [],
        "requests": [], "agents": [], "agents_bg": [], "agent_sessions": [], "shells": [],
        "decisions": [], "waiting": False,
        "fail_cmd": None,
        "parse_error": {"line": None, "parsed_before": 0},
        "artifacts": [],
        "images": [],
        "prs": [],
        "narrative": [],
        "message": "This session's file exists but could not be read (corrupt or truncated JSON).",
        "tokens": {"in": 0, "out": 0},
        "usage_mix": usage_mix_result(usage_mix_new(), 'auggie'),
        "heartbeat": empty_heartbeat("Session file unreadable — nothing to chart."),
        "context": context_window(None, None),
        "context_series": [],
        "counts": {"done": 0, "todos": 0, "created": 0, "edited": 0,
                   "read": 0, "commits": 0, "tests": 0,
                   "tests_failed": 0, "errors": 0, "agents": 0, "searches": 0},
        "overview": {
            "where": "Augment", "goal": "", "now": "", "now_kind": "",
            "sofar": "Session file could not be read.",
            "commits": [],
        },
        "mtime": mt,
        "now": time.time(),
        "notes": load_notes().get(gid, []),
        "push_when": push_when(False, 0, 0),
    }


def _sub_agent_usd(d):
    v = d.get("subAgentCostUsd")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _recorded(cost_tok, rec_usd, n_billed, d):
    """The `recorded` arg for cost_summary: None when nothing was recorded at all (no $ chip);
    main $ None when there was usage but no parseable billing (unpriced, never $0)."""
    sub = _sub_agent_usd(d)
    if not (cost_tok or n_billed or sub):
        return None
    return (rec_usd if n_billed else None, sub if (sub or n_billed) else None)


def parse_auggie(session_id):
    d, f = _load_auggie(session_id)
    if d is None:
        if f is None:
            return None   # genuinely no such session -- no file at all
        return _degraded_auggie_detail(os.path.basename(f)[:-5], f)  # exists, unreadable
    images = []
    try:
        image_file_ok = os.path.getsize(f) <= IMAGE_RECORD_LIMIT
    except OSError:
        image_file_ok = False
    requests, narrative, files, cmds, reads, commits = [], [], {}, [], {}, []
    agents = []       # sub-agent-* dispatches (~ Claude's Task) — {id, t, type, desc, result}
    errors_by_id = {} # tool_use_id -> True, from tool_result_node.is_error (~ Claude's map)
    results_text = {} # tool_use_id -> verbatim tool_result content. Used to give a sub-agent dispatch
                        # row the result its own click-through popup shows: Auggie keeps no separate
                        # transcript for a sub-agent (D4b), so the tool_result is all there is.
    bash_cmd_text = {} # tool_use_id -> command text[:60], launch-process calls seen so far -- the
                        # SAME id->text tracking _auggie_fail_cmd keeps, kept here over the whole
                        # session (this function already walks it in full) so the detail dict's
                        # `fail_cmd` (below) is the whole-transcript version of the same field
    fail_cmd = None     # detail dict's `fail_cmd` -- same field, same filter
                        # (_auggie_is_real_launch_error) as list_auggie()'s _auggie_fail_cmd
    ide_cwd = _auggie_ide_cwd(d)   # needed inside the loop to anchor relative edit paths
    asks = {}         # tool_use_id -> ask-user decision {t, open, answer, questions} (parity with Claude)
    prs = {}          # url -> entry : PR/MR links touched this session (parity with Claude)
    pr_states = {}    # num -> "merged"/"closed" : state signals seen in logs (overlaid at the end)
    pr_creates = []   # exchange indices where a PR-create ran — Auggie logs no output URL, so we
    pr_first_ex = {}  # url -> exchange it first appeared in → attribute "created" by order, below
    name_to_ids = {}  # normalised task NAME -> set of chat-side task ids seen with that name —
                       # from add_tasks/update_tasks tool_result_node text (see _TASK_LINE_RE above)
    task_times = {}   # chat-side task id -> {"started","ended"} (ISO), from update_tasks' own
                       # tool_use input — the name-matched fallback for started_at/ended_at (~ Claude's task_times)
    tok_in = tok_out = 0
    mix = usage_mix_new()
    cost_tok, rec_usd, n_billed = {}, 0.0, 0   # cost: priced token acc (savings/breakdown) + what Augment BILLED
    hb_turns, hb_calls = [], []   # heartbeat inputs: one turn per token_usage block, one call per tool_use
    ctx_current = ctx_limit = None  # LATEST turn's occupancy + the session's own context-window size
    ctx_points = []
    def _cprs(text, narr=False):  # collect PRs + note which exchange each URL first showed up in
        before = set(prs)
        collect_prs(prs, text, ts, narr=narr)
        note_pr_states(pr_states, text)               # `gh pr merge/close N`, merge-commit lines
        for u in prs:
            if u not in before:
                pr_first_ex.setdefault(u, i)
    for i, m in enumerate(d.get("chatHistory") or []):
        ex = m.get("exchange") or {}
        ts = m.get("finishedAt")
        for j, node in enumerate(ex.get("request_nodes") or []):
            image = node.get("image_node") if isinstance(node, dict) else None
            if image_file_ok and isinstance(image, dict):
                item = image_metadata(f"{i}:{j}", ts, image.get("format"), image.get("image_data"), "user")
                if item is not None: images.append(item)
        for rn in ex.get("request_nodes") or []:              # every tool RESULT lands here
            trn = rn.get("tool_result_node") if isinstance(rn, dict) else None
            if not isinstance(trn, dict):
                continue
            if trn.get("is_error"):                           # Auggie DOES store exit status
                errors_by_id[trn.get("tool_use_id")] = True
            _tid = trn.get("tool_use_id")
            if _tid:                                          # the raw result, for a sub-agent's row
                _c = trn.get("content")
                results_text[_tid] = _c if isinstance(_c, str) else (json.dumps(_c) if _c else "")
            if _tid in bash_cmd_text:                         # latest REAL launch-process result wins
                if trn.get("is_error"):
                    _c = trn.get("content")
                    _text = _c if isinstance(_c, str) else (json.dumps(_c) if _c else "")
                    if _auggie_is_real_launch_error(_text):
                        fail_cmd = bash_cmd_text[_tid]
                    # else: Auggie's own pre-exec guard blocked it -- not a real failure
                else:
                    fail_cmd = None
            if trn.get("tool_use_id") in asks:                # the user's answer to a prior ask-user
                c = trn.get("content") or ""
                asks[trn["tool_use_id"]]["answer"] = re.sub(r"^User responded:\s*", "", c).strip()[:2000]
                asks[trn["tool_use_id"]]["open"] = False
            content = trn.get("content")                      # add_tasks/update_tasks echo id<->NAME here
            if isinstance(content, str) and "UUID:" in content:
                for tid, tname in _TASK_LINE_RE.findall(content):
                    n = _norm_task_name(tname)
                    if n:
                        name_to_ids.setdefault(n, set()).add(tid)
        for rn in ex.get("response_nodes") or []:
            bm = rn.get("billing_metadata")         # billed $ sits on a DIFFERENT node than token_usage
            if isinstance(bm, dict):
                try:
                    rec_usd += float(bm.get("cost_usd") or 0)
                    n_billed += 1
                except (TypeError, ValueError):
                    pass                            # a non-numeric string contributes 0, never raises
            tu = rn.get("token_usage")
            if isinstance(tu, dict):                # tokens: mirror Claude (input + cache)
                usage_mix_add(mix, tu, 'auggie')
                cost_add(cost_tok, ex.get("model_id") or "", tu)
                tok_in += ((tu.get("input_tokens") or 0) + (tu.get("cache_read_input_tokens") or 0)
                           + (tu.get("cache_creation_input_tokens") or 0))
                tok_out += tu.get("output_tokens") or 0
                hb_turns.append((_ts_epoch(ts), ex.get("model_id") or "", tu.get("output_tokens") or 0,
                                 (tu.get("input_tokens") or 0) + (tu.get("cache_creation_input_tokens") or 0),
                                 tu.get("cache_read_input_tokens") or 0, ""))
                # this turn's occupancy (last one wins) + Auggie's own stated context-window
                # size, when present — unlike Claude's JSONL, Auggie's token_usage carries
                # max_context_tokens, so a real limit/pct is honestly derivable here.
                ctx_current = ((tu.get("input_tokens") or 0) + (tu.get("cache_read_input_tokens") or 0)
                               + (tu.get("cache_creation_input_tokens") or 0))
                ep = _ts_epoch(ts)
                if ep:
                    ctx_points.append((ep, ctx_current))
                mct = tu.get("max_context_tokens")
                if isinstance(mct, (int, float)) and mct > 0:
                    ctx_limit = mct
            call = rn.get("tool_use")               # commands/reads, from Auggie's tools
            if isinstance(call, dict):
                inp = _tool_input(call)
                name = call.get("tool_name")
                if name:
                    hb_calls.append((_ts_epoch(ts), name, ""))
                if name and "create_pull_request" in name:   # MCP PR creation in this exchange
                    pr_creates.append(i)
                if name and "merge_pull_request" in name:     # MCP merge → that PR is merged
                    pn = inp.get("pullNumber") or inp.get("pull_number")
                    if pn:
                        pr_states[str(pn)] = "merged"
                if name == "launch-process" and inp.get("command"):   # ~ Claude's Bash
                    c = inp["command"]
                    k = cmd_kind(c)
                    cmds.append({"id": call.get("tool_use_id"), "t": ts, "cmd": c[:200],
                                 "kind": k})    # `ok` joined from tool_result_node.is_error below
                    if call.get("tool_use_id"):
                        bash_cmd_text[call["tool_use_id"]] = c[:60]  # for fail_cmd above
                    if PR_CREATE_RE.search(c):
                        pr_creates.append(i)
                    _cprs(c)                              # a command's PR ref alone isn't "worked on"
                    if k == "commit":
                        mm = COMMIT_MSG_RE.search(c)
                        commits.append({"t": ts, "msg": (mm.group(2) if mm else c)[:120]})
                elif name == "save-file" and inp.get("path"):          # ~ Claude's Write
                    _touch(files, _abs(inp["path"], ide_cwd), ts, created=True)
                elif name == "str-replace-editor" and inp.get("path"):  # ~ Claude's Edit/MultiEdit
                    _touch(files, _abs(inp["path"], ide_cwd), ts)
                elif name == "remove-files":                            # deleted files are touched files
                    for p in inp.get("file_paths") or []:
                        if isinstance(p, str) and p:
                            _touch(files, _abs(p, ide_cwd), ts)
                elif name and name.startswith("sub-agent-"):   # ~ Claude's Task
                    agents.append({"id": call.get("tool_use_id"), "t": ts,
                                   "type": (name[len("sub-agent-"):] or "agent"),
                                   "desc": (inp.get("name") or inp.get("instruction") or "")[:80],
                                   # a dispatch record only -- no separate transcript to read a
                                   # model off, and its own input carries no model key either
                                   # (confirmed against real sessions) -- honestly "".
                                   "model": "", "result": ""})
                elif name == "view" and inp.get("path") and inp.get("type") != "directory":
                    reads[_abs(inp["path"], ide_cwd)] = ts   # ~ Claude's Read, anchored like `files`
                elif name == "ask-user":              # Auggie's user-question tool (~ Claude's AskUserQuestion)
                    opts = [o[:120] for o in (inp.get("suggested_responses") or []) if isinstance(o, str)]
                    asks[call.get("tool_use_id")] = {"id": call.get("tool_use_id"), "t": ts,
                                                     "open": True, "answer": "",
                                                     "questions": [{"q": (inp.get("question") or "")[:500],
                                                                    "header": "", "options": opts}]}
                elif name == "update_tasks":           # ~ Claude's TaskUpdate -- state transitions, by chat-side id
                    for tsk in (inp.get("tasks") or []):
                        if not isinstance(tsk, dict):
                            continue
                        tid = tsk.get("task_id")
                        stnorm = _ASTATE.get((tsk.get("state") or "").upper())
                        if not tid or not stnorm:
                            continue
                        tt = task_times.setdefault(tid, {"started": None, "ended": None})
                        if stnorm == "in_progress" and tt["started"] is None:
                            tt["started"] = ts             # first activation only
                        elif stnorm == "completed":
                            tt["ended"] = ts                # latest completion wins
        # The exchange's own id, +":p" (prompt) / ":r" (reply). This is the record's key,
        # not its position: the list is paged and new replies shift positions (A2). A log
        # with no request_id (none on this machine, 345/345 had one) gets "" rather than
        # a fake id, so the client falls back to the index.
        rid = ex.get("request_id")
        rid = rid if isinstance(rid, str) else ""
        r = ex.get("request_message")
        if isinstance(r, str) and r.strip() and not r.lstrip().startswith("<"):
            requests.append({"t": ts, "text": " ".join(r.split())[:300],
                             "id": (rid + ":p") if rid else ""})
            _cprs(r)
        resp = ex.get("response_text")
        if isinstance(resp, str) and resp.strip():
            narrative.append({"t": ts, "text": resp.strip()[:NARRATION_CAP],
                              "id": (rid + ":r") if rid else ""})
            _cprs(resp, narr=True)                        # PR the assistant narrates about (shown if same-repo)
    # give each sub-agent dispatch row the tool_result it produced. It lives in a later
    # exchange, so it is attached after the walk; the row's popup shows this because
    # Auggie keeps no per-sub-agent transcript (D4b: pass 1 only).
    for a in agents:
        a["result"] = (results_text.get(a.get("id") or "") or "")[:20000]
    # annotate commands with pass/fail from the error map — same join as Claude's
    for c in cmds:
        c["ok"] = not errors_by_id.get(c["id"], False)
    # a created PR's URL only appears in a later narration line — so tie each
    # `gh pr create` to the first new PR URL at or after its exchange.
    for cx in sorted(pr_creates):
        cand = sorted((u for u, fx in pr_first_ex.items() if fx >= cx and not prs[u]["created"]),
                      key=lambda u: pr_first_ex[u])
        if cand:
            prs[cand[0]]["created"] = True
    cwd = ide_cwd or _auggie_cwd(list(files.keys()))   # real cwd, like Claude's
    branch = _git_branch(cwd)
    tests = [c for c in cmds if c["kind"] == "test"]
    todos, parse_error = _auggie_todos_for(d.get("rootTaskUuid"))
    # Approximate per-todo timings, joined by NAME (not id — see the comment above
    # _TASK_LINE_RE) against name_to_ids/task_times, both collected in the single
    # chatHistory pass above — mirrors parse_session()'s own todos/task_times join exactly,
    # except a name matching zero or MORE THAN ONE chat-side id is ambiguous and is left
    # None,None (the default _auggie_resolve already set), same as data that would put
    # ended_at before started_at (never trusted — distrust both rather than show a
    # contradictory timeline).
    for t in todos:
        ids = name_to_ids.get(_norm_task_name(t.get("content")))
        if not ids or len(ids) != 1:
            continue
        tt = task_times.get(next(iter(ids)))
        if not tt:
            continue
        started = _ts_epoch(tt["started"]) if tt["started"] and t.get("status") in ("in_progress", "completed") else None
        ended = _ts_epoch(tt["ended"]) if tt["ended"] and t.get("status") == "completed" else None
        if started is not None and ended is not None and ended < started:
            continue          # contradictory transitions -> distrust both, stay None
        t["started_at"], t["ended_at"] = started, ended
    done = sum(1 for x in todos if x["status"] == "completed")
    ip = next((x for x in todos if x["status"] == "in_progress"), None)
    gid = "auggie:" + session_id
    title = (load_titles().get(gid) or d.get("customTitle")
             or (_short_title(requests[0]["text"]) if requests else "Auggie session"))
    latest = narrative[-1]["text"] if narrative else ""
    so = []
    if files:
        so.append("touched %d file(s)" % len(files))
    if cmds:
        so.append("ran %d command(s)" % len(cmds))
    if agents:
        so.append("dispatched %d sub-agent(s)" % len(agents))   # same line Claude's overview builds
    if todos:
        so.append("%d/%d tasks done" % (done, len(todos)))
    if requests:
        so.append("%d exchange(s)" % len(requests))
    return {
        "meta": {"cwd": cwd, "title": title, "source": "auggie", "entrypoint": "auggie",
                 "gitBranch": branch,
                 "model": _auggie_current_model(d.get("chatHistory")),
                 # SAME derivation as list_auggie()'s list-dict `ended` (both call
                 # _auggie_state on this session's own chatHistory) -- so the detail view's
                 # working/landed predicate (ext_cr_detail.js's detailIsWorking()) can read
                 # a real, provider-parity `ended` instead of falling back to a todo-derived
                 # guess. Not reusing the `waiting`/`asks` values computed above: those are a
                 # deeper full-transcript pass (parity with Claude's decisions panel), while
                 # `ended` here intentionally matches the SAME rule the board/rail already show
                 # for this session, not a second, independently-invented one.
                 "ended": _auggie_state(d.get("chatHistory"))[1]},
                 # no "effort" key here: Auggie logs have no reasoning-effort concept
                 # (unlike model, which Auggie has but may be empty) — omit rather than fake
        "todos": todos,
        # todo timings above (when not None) came from a NAME match, not an exact id join
        # like Claude's — the UI uses this to mark the progress spine approximate.
        "todo_times_approximate": todo_times_approximate("auggie"),
        # Deep links: same shared ref as Claude's files[] (both providers, one shape).
        "files": [dict(f, ref=path_ref(AuggieProvider.prefix + session_id, "file", f.get("path") or ""))
                  for f in sorted(files.values(), key=lambda x: x.get("last") or "", reverse=True)],
        "reads": [{"path": p, "t": t} for p, t in
                  sorted(reads.items(), key=lambda kv: kv[1] or "", reverse=True)],
        "commands": cmds[-60:][::-1],
        "commits": commits[::-1],
        "tests": tests[::-1],
        "requests": requests, "agents": agents[::-1], "agents_bg": [], "agent_sessions": [], "shells": [],
        # open decisions first, then most-recent — parity with Claude's AskUserQuestion panel
        "decisions": sorted(asks.values(), key=lambda a: (a["open"], a["t"] or ""), reverse=True),
        "waiting": any(a["open"] for a in asks.values()),   # unanswered ask-user -> blocked on the user, not idle
        # board "failing" tile signal, SAME field name as Claude's detail dict and as
        # list_auggie()'s list dict (see _auggie_fail_cmd) -- off the whole session here
        # instead of a tail (Auggie has no tail-only fast path; this function always reads
        # the full session). Honestly None when nothing really failed, never omitted.
        "fail_cmd": fail_cmd,
        # Degraded-transcript signal, SAME field/shape contract as Claude's detail dict (see
        # parse_session's parse_error) -- off _auggie_todos_for above (task-storage files are
        # this provider's "whole JSON file per record"; a corrupt one is the analogue of a
        # truncated JSONL line). Honestly None when every task file this session's tree
        # touches parsed cleanly.
        "parse_error": parse_error,

        "images": images,
        "artifacts": [],
        "prs": [p for p in prs_sorted(prs, pr_states) if pr_worked(p, cwd)],   # created or worked-on, not prompt-only references
        "narrative": narrative[::-1],   # full, newest-first; /api/session pages it, /api/narration serves the tail
        "message": latest[:2000],
        "tokens": {"in": tok_in, "out": tok_out},
        "usage_mix": usage_mix_result(mix, 'auggie'),
        # what Augment BILLED (~1.3x Anthropic list price) + the sub-agents' own recorded total;
        # cache savings stay at Anthropic list price (cost_summary).
        "cost": cost_summary(cost_tok, {}, [], recorded=_recorded(cost_tok, rec_usd, n_billed, d),
                             note="Billed by Augment (about 1.3\u00d7 Anthropic list price). Cache savings are at Anthropic list price."),
        "heartbeat": build_heartbeat(hb_turns, hb_calls, None, None,
                                     "Auggie logs no per-tool timing — tools ranked by calls."),
        "context": context_window(ctx_current, ctx_limit),
        "context_series": context_series(ctx_points),
        "counts": {"done": done, "todos": len(todos),
                   "created": sum(1 for x in files.values() if x.get("created")),
                   "edited": sum(1 for x in files.values() if not x.get("created")),
                   "read": len(reads), "commits": len(commits), "tests": len(tests),
                   "tests_failed": sum(1 for t in tests if not t["ok"]),
                   "errors": sum(1 for c in cmds if not c["ok"]),
                   "agents": len(agents), "searches": 0},
        "overview": {
            "where": os.path.basename(cwd) if cwd else "Augment",
            "goal": requests[-1]["text"] if requests else "",
            "now": ("▶ " + ip["content"]) if ip else (_first_line(latest) if latest else title),
            "now_kind": "todo" if ip else ("narration" if latest else ""),   # panel the "now" click jumps to
            "sofar": "; ".join(so).capitalize() if so else "No activity recorded yet.",
            "commits": [cm["msg"] for cm in commits[:6]],
        },
        "mtime": _iso_epoch(d.get("modified")) or os.path.getmtime(f),
        "now": time.time(),
        "notes": load_notes().get("auggie:" + session_id, []),
        # ponytail: auggie has no hook of any kind (--queue needs --print), so nothing drains the
        # queue. Push still queues; pass True here the day a drain exists.
        "push_when": push_when(False, 0, 0),
    }


def _score_segments(segs, terms, ql):
    """Count keyword hits across (text, is_user) segments; require every term.
    Returns (count, snippet, hit_in_user_prompt) — snippet prefers a user hit."""
    count = 0
    user_snip = any_snip = None
    seen = set()
    for text, is_user in segs:
        tl = text.lower()
        hit = [t for t in terms if t in tl]
        if not hit:
            continue
        for t in hit:
            count += tl.count(t)
            seen.add(t)
        w = _window(text, ql if ql in tl else hit[0])
        if is_user and user_snip is None:
            user_snip = w
        elif any_snip is None:
            any_snip = w
    if seen < set(terms):          # not every word appeared in real content
        return 0, "", False
    return count, (user_snip or any_snip or ""), (user_snip is not None)


def search_auggie(q, limit=500):
    """Auggie counterpart of search_sessions — scans each session's chatHistory
    (user prompts + assistant replies), returning the SAME result shape so
    search_all can rank Claude and Auggie hits together."""
    ql = q.lower().strip()
    if not ql:
        return []
    terms = ql.split()
    titles = load_titles()
    default_cwd = _augment_cwd()
    fs = glob.glob(os.path.join(config.AUGGIE_SESSIONS, "*.json"))
    def mtime(path):
        try:
            return os.path.getmtime(path)
        except OSError:
            return 0
    fs.sort(key=mtime, reverse=True)
    ix = sys.modules.get('bob.tindex')
    candidates = ix.shortlist('auggie:', terms) if ix else None
    if candidates is None:
        if ix:
            ix.note_search(False)
        fs = fs[:limit]
    else:
        fallback_title = all(t in 'auggie session' for t in terms)
        selected = []
        for f in fs:
            gid = 'auggie:' + os.path.basename(f)[:-5]
            title = titles.get(gid) or ''
            if gid in candidates or fallback_title or all(t in title.lower() for t in terms):
                selected.append(f)
        ix.note_search(True, len(selected) > 2000)
        fs = selected[:2000]
    out = []
    for f in fs:
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        sid = d.get("sessionId") or os.path.basename(f)[:-5]
        gid = "auggie:" + sid
        title = (titles.get(gid) or d.get("customTitle")
                 or _short_title(_auggie_first_request(d.get("chatHistory"))) or "Auggie session")
        segs = []  # (text, is_user)
        for m in d.get("chatHistory") or []:
            ex = m.get("exchange") or {}
            r = ex.get("request_message")
            if isinstance(r, str) and r.strip() and not r.lstrip().startswith("<"):
                segs.append((r, True))
            resp = ex.get("response_text")
            if isinstance(resp, str) and resp.strip():
                segs.append((resp, False))
        title_match = all(t in (title or "").lower() for t in terms)
        count, snippet, in_query = _score_segments(segs, terms, ql)
        if not count and not title_match:
            continue
        cwd = _auggie_ide_cwd(d) or default_cwd    # per-session folder, like list/detail
        out.append({
            "id": gid, "project": os.path.basename(cwd) if cwd else "Augment", "title": title,
            "agent": False,
            "matches": count, "snippet": snippet, "inQuery": in_query,
            "titleMatch": title_match,
            "mtime": _iso_epoch(d.get("modified")) or os.path.getmtime(f),
        })
    return out


def command_output(session_id, cmd_id, full=False):
    """Fetched on click: the full command for `cmd_id` and its captured output.
    Auggie keeps the command on the tool_use and the verbatim result text on the
    matching tool_result_node — the same join that gives a command its ok flag.

    `full=True` is the caller-local click-through path (D4b): the same call, under
    the wider limits a local caller may open (input ≤ 65,536, output ≤ 200,000)
    rather than today's display caps (4,000 / 20,000). Auggie has no scanner, so
    this is the only way a local caller sees a long call whole."""
    d, _ = _load_auggie(session_id)
    if d is None:
        return None
    cmd = ""
    for m in d.get("chatHistory") or []:
        for rn in (m.get("exchange") or {}).get("response_nodes") or []:
            call = rn.get("tool_use") if isinstance(rn, dict) else None
            if isinstance(call, dict) and call.get("tool_use_id") == cmd_id:
                cmd = _tool_input(call).get("command") or ""
    trn = _auggie_results(d).get(cmd_id) or {}
    in_cap, out_cap = (65536, 200000) if full else (4000, 20000)
    return {"cmd": cmd[:in_cap], "out": (trn.get("content") or "")[:out_cap],
            "ok": not trn.get("is_error")}


def file_diffs(session_id, target, full=False):
    """Reconstruct every edit to `target`, oldest-first. The tool inputs ARE the
    diff, exactly as for Claude: save-file = full content written (a creation),
    str-replace-editor = the old/new string pairs it swapped.

    `full=True` is the caller-local click-through path: each operation then carries
    its tool-call `id` (A2, local callers only). `full=False` keeps today's shape —
    {ts, kind, diff} and no id — so a remote/legacy caller is answered exactly as
    before."""
    d, _ = _load_auggie(session_id)
    if d is None:
        return None
    cwd = _auggie_ide_cwd(d)
    ops = []
    for m in d.get("chatHistory") or []:
        ts = m.get("finishedAt")
        for rn in (m.get("exchange") or {}).get("response_nodes") or []:
            call = rn.get("tool_use") if isinstance(rn, dict) else None
            if not isinstance(call, dict):
                continue
            name, inp = call.get("tool_name"), _tool_input(call)
            if name == "save-file" and _abs(inp.get("path") or "", cwd) == target:
                op = {"ts": ts, "kind": "created", "diff": unified("", inp.get("file_content") or "")}
                if full:
                    op["id"] = call.get("tool_use_id")
                ops.append(op)
            elif name == "str-replace-editor" and _abs(inp.get("path") or "", cwd) == target:
                parts = [unified(o, n) for o, n in _edit_pairs(inp)]
                op = {"ts": ts, "kind": "edited", "diff": "\n".join(p for p in parts if p)}
                if full:
                    op["id"] = call.get("tool_use_id")
                ops.append(op)
    return ops


def _usage_events_auggie(path, offset, max_bytes, deadline, record_budget):
    """Extract numeric usage and metadata from one rewritten Auggie document."""
    if offset:
        return 0, {}, [], True
    size = os.stat(path).st_size
    if size > record_budget:
        # Auggie stores one whole JSON document rather than newline-delimited records.
        return size, {}, [{'kind': 'oversized', 'offset': 0, 'size': size}], False
    if size > max_bytes or (deadline is not None and time.monotonic() >= deadline):
        return 0, {}, [], False
    with open(path, 'rb') as fh:
        data = fh.read(max_bytes)
    doc = json.loads(data)
    if not isinstance(doc, dict):
        raise ValueError('not a session object')
    actual = usage_identifier(doc.get('sessionId'))
    actual = actual if actual and safe_path_component(actual) else usage_identifier(os.path.basename(path)[:-5])
    events = [{'kind': 'identity', 'sid': 'auggie:' + actual}]
    uses = {}
    for exchange_no, row in enumerate(doc.get('chatHistory') or []):
        if deadline is not None and time.monotonic() >= deadline:
            return 0, {}, [], False
        if not isinstance(row, dict):
            raise ValueError('malformed exchange')
        ex = row.get('exchange') or {}
        if not isinstance(ex, dict):
            raise ValueError('malformed exchange')
        end = _ts_epoch(row.get('finishedAt'))
        nodes = (ex.get('request_nodes') or []) + (ex.get('response_nodes') or [])
        starts = [n.get('timestamp_ms') / 1000 for n in nodes if isinstance(n, dict)
                  and isinstance(n.get('timestamp_ms'), (int, float)) and not isinstance(n.get('timestamp_ms'), bool)]
        if starts and end:
            events.append({'kind': 'span', 't0': min(starts), 't1': end})
        for node_no, node in enumerate(ex.get('request_nodes') or []):
            if not isinstance(node, dict):
                continue
            image = node.get('image_node')
            if isinstance(image, dict):
                media = image.get('format')
                media = media if media in ('png', 'jpeg', 'jpg', 'gif', 'webp') else ''
                events.append({'kind': 'image', 'time': end, 'media': media, 'ref': [exchange_no, node_no]})
            result = node.get('tool_result_node')
            if not isinstance(result, dict):
                continue
            prior = uses.pop(usage_identifier(result.get('tool_use_id')), None)
            if prior is None:
                continue
            duration = result.get('duration_ms')
            if not isinstance(duration, (int, float)) or isinstance(duration, bool):
                duration = (end - prior['time']) * 1000 if end and prior['time'] else None
            events.append({'kind': 'command', 'time': prior['time'], 'dur_ms': duration,
                           'head': prior['head'],
                           'err': bool(result.get('is_error') and _auggie_is_real_launch_error(result.get('content')))})
        for node_no, node in enumerate(ex.get('response_nodes') or []):
            if not isinstance(node, dict):
                continue
            token = node.get('token_usage')
            if isinstance(token, dict):
                safe = {key: usage_number(token.get(key)) for key in ('input_tokens', 'output_tokens',
                        'cache_creation_input_tokens', 'cache_read_input_tokens')}
                events.append({'kind': 'usage', 'mid': '%d:%d' % (exchange_no, node_no), 'time': end,
                               'model': usage_identifier(ex.get('model_id')), 'speed': None, 'usage': safe, 'cost_mode': 'none'})
            billing = node.get('billing_metadata')
            if isinstance(billing, dict):
                try:
                    usd = float(billing.get('cost_usd') or 0)
                    if usd != usd or usd in (float('inf'), float('-inf')):
                        raise ValueError('invalid billed cost')
                    events.append({'kind': 'billing', 'time': end, 'model': usage_identifier(ex.get('model_id')), 'usd': usd})
                except (TypeError, ValueError):
                    pass
            call = node.get('tool_use')
            if isinstance(call, dict) and call.get('tool_name'):
                name = usage_identifier(call['tool_name'])
                if not name:
                    continue
                start_ms = call.get('started_at_ms')
                at = start_ms / 1000 if isinstance(start_ms, (int, float)) and not isinstance(start_ms, bool) else end
                events.append({'kind': 'tool', 'name': name, 'server': 'auggie', 'time': at})
                identifier = usage_identifier(call.get('tool_use_id'))
                if name == 'launch-process' and identifier:
                    command = _tool_input(call).get('command')
                    uses[identifier] = {'time': at, 'head': cmd_kind(command if isinstance(command, str) else '')}
    return size, {}, events, False


def _auggie_image(sid, ref):
    match = re.fullmatch(r"(0|[1-9][0-9]{0,8}):(0|[1-9][0-9]{0,8})", ref or "")
    sid = _safe_session_id(sid)
    if not match or sid is None:
        return None
    path = os.path.join(config.AUGGIE_SESSIONS, sid + ".json")
    if not image_safe_path(path, config.AUGGIE_SESSIONS):
        return None
    try:
        with open(path, "rb") as fh:
            raw = fh.read(IMAGE_RECORD_LIMIT + 1)
        if len(raw) > IMAGE_RECORD_LIMIT: return None
        row = json.loads(raw)["chatHistory"][int(match[1])]
        node = row["exchange"]["request_nodes"][int(match[2])]["image_node"]
        return image_decode(node.get("format"), node.get("image_data"))
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


class AuggieProvider(Provider):
    prefix = "auggie:"
    usage_rewrites = True
    # Pass 1 only (D4b): Auggie keeps ONE JSON document per session, so a bounded,
    # resumable byte scanner would be a second design for a single provider. It keeps
    # base.scan_items (no override) and answers the deep route with this False, so the
    # page shows its pass-1 answer plus the provider notice instead of a scanner.
    deep_search = False
    agent_cli = {"id": "auggie", "label": "Auggie", "bin": "auggie",
                 "version": ["--version"], "doctor": None, "update": ["upgrade", "--skip-confirmation"],
                 "update_timeout": 300, "restarts_sessions": False}

    def available(self):
        return os.path.isdir(config.AUGGIE_SESSIONS)

    def list(self, limit=None):
        return list_auggie()   # small local store: the whole list is always cheap

    def parse(self, sid):
        return parse_auggie(sid[len(self.prefix):])

    def image(self, sid, ref):
        return _auggie_image(sid[len(self.prefix):], ref)

    def search(self, q):
        return search_auggie(q)

    def index_docs(self):
        return [(self.prefix + os.path.basename(path)[:-5], path)
                for path in glob.glob(os.path.join(config.AUGGIE_SESSIONS, "*.json"))]

    def index_text(self, path, offset, ino, max_bytes, deadline):
        # Auggie rewrites its whole JSON document, rather than appending lines.
        if offset:
            return 0, [], True
        size = os.stat(path).st_size
        if size > max_bytes:
            return 0, [], False
        with open(path, "rb") as fh:
            data = fh.read(max_bytes)
        doc = json.loads(data)
        if not isinstance(doc, dict):
            raise ValueError("not a session object")
        name = os.path.basename(path)[:-5]
        if doc.get("sessionId") and doc["sessionId"] != name:
            raise DirectScanRequired("session id differs from file name")
        texts = [doc.get("customTitle") or ""]
        for row in doc.get("chatHistory") or []:
            if time.monotonic() >= deadline:
                return 0, [], False
            if not isinstance(row, dict):
                raise ValueError("malformed exchange")
            exchange = row.get("exchange") or {}
            if not isinstance(exchange, dict):
                raise ValueError("malformed exchange")
            request = exchange.get("request_message")
            if isinstance(request, str) and request.strip() and not request.lstrip().startswith("<"):
                texts.append(request)
            response = exchange.get("response_text")
            if isinstance(response, str) and response.strip():
                texts.append(response)
        return len(data), texts, False

    def usage_docs(self):
        return [(sid, sid, path, '') for sid, path in self.index_docs()]

    def usage_events(self, path, offset, pending, max_bytes=50 << 20, deadline=None, record_budget=50 << 20):
        return _usage_events_auggie(path, offset, max_bytes, deadline, record_budget)

    def exists(self, sid):
        # cheap: a sanitised file-existence check, not a full JSON parse
        session_id = _safe_session_id(sid[len(self.prefix):])
        return bool(session_id) and os.path.isfile(
            os.path.join(config.AUGGIE_SESSIONS, session_id + ".json"))

    # drill-downs — reached through registry.drill(), like Claude's
    def output(self, sid, cmd_id, full=False):
        return command_output(sid[len(self.prefix):], cmd_id, full=full)

    def diff(self, sid, target, full=False):
        return file_diffs(sid[len(self.prefix):], target, full=full)

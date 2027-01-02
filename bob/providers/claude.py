import hashlib
import calendar, glob, json, os, re, subprocess, sys, threading, time
import stat
from collections import Counter
from ..config import EDIT_TOOLS, NARRATION_CAP
from .. import config
from .. import plans
from ..util import file_pass, _dur, _names, _short_title, _first_line, _window, _iso_epoch, _ts_epoch, _git_branch, cmd_kind, TEST_RE, COMMIT_MSG_RE, collect_prs, ART_TOOL_RE, collect_artifacts, artifact_entries, _art_put, artifacts_sorted, note_pr_states, prs_sorted, pr_worked, pr_summary, push_when, PR_CREATE_RE, unified as _unified, safe_path_component, path_ref, context_window, todo_summary, todo_times_approximate, now_phrase, Fold, fold_full, file_fold, fold_last_event, complete_lines, usage_identifier, usage_number, real_model, api_error_class, model_label, cost_add, cost_summary, _cost_merge, _acc_usd, is_bob_line, strip_line_prefix
from ..util import usage_mix_new, usage_mix_add, usage_mix_merge, usage_mix_result, context_series, image_metadata, image_decode, image_safe_path, IMAGE_RECORD_LIMIT, PENDING_CMD_MAX, permission_decision, text_has, THINKING_REF_RE
from ..overview import build_overview, build_heartbeat
from ..store import load_titles, load_tasks, load_notes, _TSTATUS, load_ledger
from .base import Provider

# TaskCreate's tool_result is a plain confirmation string, e.g. "Task #7 created
# successfully: <subject>" -- confirmed against real transcripts. The number is the
# SAME ordinal load_tasks() reads off the task-store file's own stem (store.py's
# load_tasks docstring: taskId "20" <-> "20.json"), so it's the exact join key for
# reconstructing todos when ~/.claude/tasks/<sid>/*.json has been pruned.
_TASK_CREATE_ID_RE = re.compile(r"Task #(\d+) created successfully")

# The /api/list poll's historical Claude window. The paged route (/api/list/page)
# reads only the complement, so the two routes share this one number.
DEFAULT_LIST_LIMIT = 200
_LAST_FS_COUNT = 0


def _project_files(pattern="*.jsonl"):
    """Every transcript path, one per real file.

    After the checkout-folder rename ``~/.claude/projects`` holds the real slug
    directory under its new name and the old name as a symlink to it. A plain glob
    would list every session twice; dedupe by realpath so the real directory wins
    (the first spelling glob returns) and a session is never shown twice.
    """
    seen = set()
    out = []
    paths = glob.glob(os.path.join(config.PROJECTS, "*", pattern))
    # The real directory wins over the old-name symlink, whatever order the
    # filesystem returns them in.
    paths.sort(key=lambda p: os.path.islink(os.path.dirname(p)))
    for path in paths:
        try:
            key = os.path.realpath(path)
        except OSError:
            key = path
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


_MCP_TYPES = ("stdio", "http", "sse", "ws", "sse-ide", "ws-ide")
_MCP_AUTH_STUBS = ("authenticate", "complete_authentication")
_MCP_CFG_MAX = 8 << 20
_MCPJSON_MAX = 256 << 10


def _mcp_norm(name):
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def _mcp_entries(servers, scope):
    if not isinstance(servers, dict):
        return []
    out = []
    for name, spec in servers.items():
        if not isinstance(name, str) or not name or len(name) > 120 or not isinstance(spec, dict):
            continue
        typ = spec.get("type")
        if not isinstance(typ, str) or typ not in _MCP_TYPES:
            typ = "stdio" if "command" in spec else "?"
        out.append({"name": name, "scope": scope, "type": typ})
        if len(out) == 200:
            break
    return out


def _mcp_json(path, limit):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return {}
            data = f.read(limit + 1)
        if len(data) > limit:
            return {}
        obj = json.loads(data)
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _mcp_names(value):
    return [v for v in value if isinstance(v, str) and 0 < len(v) <= 120][:200] if isinstance(value, list) else []


def _mcp_cfg_pass(path):
    obj = _mcp_json(path, _MCP_CFG_MAX)
    projects = obj.get("projects")
    result = {"user": _mcp_entries(obj.get("mcpServers"), "user"), "projects": {}}
    if isinstance(projects, dict):
        for cwd, p in projects.items():
            if not isinstance(cwd, str) or not isinstance(p, dict):
                continue
            if not any(k in p for k in ("mcpServers", "disabledMcpServers", "enabledMcpjsonServers", "disabledMcpjsonServers", "enableAllProjectMcpServers")):
                continue
            result["projects"][cwd] = {"servers": _mcp_entries(p.get("mcpServers"), "local"),
                "disabled": _mcp_names(p.get("disabledMcpServers")),
                "json_on": _mcp_names(p.get("enabledMcpjsonServers")),
                "json_off": _mcp_names(p.get("disabledMcpjsonServers")),
                "json_all": p.get("enableAllProjectMcpServers") is True}
    return result


def _mcpjson_pass(path):
    return _mcp_entries(_mcp_json(path, _MCPJSON_MAX).get("mcpServers"), "project")


def mcp_configured(cwd):
    try:
        cfg = file_pass("claude.mcp-config", config.CLAUDE_JSON, _mcp_cfg_pass)
    except (OSError, ValueError):
        cfg = {}
    project = cfg.get("projects", {}).get(cwd, {})
    try:
        entries = file_pass("claude.mcp-project", os.path.join(cwd, ".mcp.json"), _mcpjson_pass) if cwd else []
    except (OSError, ValueError):
        entries = []
    allowed, denied = set(project.get("json_on", [])), set(project.get("json_off", []))
    selected = [e for e in entries if (project.get("json_all") or e["name"] in allowed) and e["name"] not in denied]
    disabled = set(project.get("disabled", []))
    effective = {}
    for e in cfg.get("user", []) + selected + project.get("servers", []):
        effective[e["name"]] = e
    return [e for name, e in effective.items() if name not in disabled]


def mcp_state(seen, hs, entrypoint):
    configured = mcp_configured(seen["cwd0"])
    names = set(seen["names"])
    configured_names = sorted((_mcp_norm(e["name"]) for e in configured), key=len, reverse=True)
    tools_by_server = {}
    for tool_name in seen.get("tools", set()):
        name = next((n for n in configured_names if tool_name.startswith("mcp__" + n + "__")), None)
        name = name or tool_name[5:].split("__", 1)[0]
        names.add(name)
        tools_by_server.setdefault(name, set()).add(tool_name)
    loaded = sorted(names) if names else None
    missing = [e["name"] for e in configured if loaded is not None and _mcp_norm(e["name"]) not in names]
    judged = entrypoint in ("cli", "claude-vscode")
    stale = bool(hs and missing) if judged and loaded is not None and seen.get("delta") else (False if not judged else None)
    label = "MCP servers configured but not loaded in this session: " + ", ".join(missing) if judged and hs and missing else ""
    rows, count, chip, summary = None, 0, "", ""
    if judged and loaded is not None:
        entries = {_mcp_norm(e["name"]): e for e in configured}
        raw, connected = seen.get("raw", {}), seen.get("connected", set())
        problem, gone = seen.get("problem", {}), seen.get("gone", set())
        rank = {"active": 0, "pending": 1, "needs-auth": 2, "failed": 3, "disconnected": 4, "not-loaded": 5}
        notes = {"active": "", "pending": "still connecting when last seen", "needs-auth": "needs sign-in (/mcp)",
                 "failed": "failed to start", "disconnected": "disconnected during the session"}
        rows = []
        missing_norms = {_mcp_norm(n) for n in missing}
        for norm in names | missing_norms:
            entry = entries.get(norm, {})
            tools = tools_by_server.get(norm, set())
            live = tools - gone
            if any(t.rsplit("__", 1)[-1] not in _MCP_AUTH_STUBS for t in live):
                status = "active"
            elif norm in problem:
                status = problem[norm]
            elif live:
                status = "needs-auth"
            elif norm in connected:
                status = "active"
            elif norm in missing_norms:
                status = "not-loaded"
            else:
                status = "disconnected"
            scope = entry.get("scope") or ("claude.ai" if norm.startswith("claude_ai_") else "plugin" if norm.startswith("plugin_") else "other")
            note = notes.get(status, "configured after this session started — Reload MCP loads it" if stale else "configured, not loaded in this session")
            rows.append({"name": entry.get("name", raw.get(norm, norm)), "scope": scope,
                         "type": entry.get("type", ""), "status": status, "note": note})
        rows.sort(key=lambda row: (rank[row["status"]], row["name"].casefold()))
        rows = rows[:200]
        count = sum(row["status"] == "active" for row in rows)
        chip = "MCP " + str(count) + (" +" + str(len(missing)) if stale else "")
        parts = [str(count) + " active"]
        if missing: parts.append(str(len(missing)) + " configured but not loaded")
        for status, text in (("pending", "connecting"), ("needs-auth", "needs sign-in"), ("failed", "failed"), ("disconnected", "disconnected")):
            n = sum(row["status"] == status for row in rows)
            if n: parts.append(str(n) + " " + text)
        summary = " · ".join(parts)
    return {"configured": configured, "loaded": loaded, "missing": missing,
            "stale": stale, "label": label, "started": hs or None, "reload": None,
            "servers": rows, "count": count, "chip": chip, "summary": summary}


def _mcp_evidence(o, seen):
    if not seen["cwd0"] and isinstance(o.get("cwd"), str):
        seen["cwd0"] = o["cwd"]
    def server(name):
        if isinstance(name, str) and name:
            name = name[:120]
            norm = _mcp_norm(name)
            seen["names"].add(norm)
            seen.setdefault("raw", {}).setdefault(norm, name)
            return norm
    def tool(name):
        if isinstance(name, str) and name.startswith("mcp__") and "__" in name[5:]:
            seen.setdefault("tools", set()).add(name)
    def items(value):
        return value if isinstance(value, list) else []
    a = o.get("attachment")
    if isinstance(a, dict):
        if a.get("type") == "deferred_tools_delta":
            seen["delta"] = True
            gone = seen.setdefault("gone", set())
            for name in items(a.get("removedNames")):
                if isinstance(name, str) and name.startswith("mcp__"):
                    gone.add(name)
            for name in items(a.get("addedNames")) + items(a.get("readdedNames")):
                tool(name)
                if isinstance(name, str):
                    gone.discard(name)
            for key, status in (("pendingMcpServers", "pending"), ("needsAuthMcpServers", "needs-auth"), ("failedMcpServers", "failed")):
                if isinstance(a.get(key), list):
                    problem = seen.setdefault("problem", {})
                    for norm in [n for n, value in problem.items() if value == status]:
                        del problem[norm]
                    for item in a[key]:
                        norm = server(item.get("name") if isinstance(item, dict) else item)
                        if norm:
                            problem[norm] = status
        elif a.get("type") == "mcp_instructions_delta":
            for name in items(a.get("removedNames")):
                if isinstance(name, str) and name:
                    seen.setdefault("connected", set()).discard(_mcp_norm(name[:120]))
            for name in items(a.get("addedNames")):
                norm = server(name)
                if norm:
                    seen.setdefault("connected", set()).add(norm)
    shape = o.get("shape")
    if o.get("type") == "api-request-shape" and isinstance(shape, dict):
        for item in items(shape.get("tools")):
            if isinstance(item, dict):
                tool(item.get("name"))
    msg = o.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("content"), list):
        for item in msg["content"]:
            if isinstance(item, dict) and item.get("type") == "tool_use":
                tool(item.get("name"))


# Fixed prefixes/substrings Claude Code's OWN permission system, worktree-isolation guard,
# blocked-command guard, auto-mode classifier, and reject-this-tool-use flow write into a
# Bash tool_result's `content` when it refuses to run a command at all -- confirmed against
# every is_error Bash tool_result on this machine's real corpus (~950 sessions, reports/
# drift/): measured 116/957 real sessions carrying a fail_cmd before this filter, and EVERY
# ONE of them was one of these refusals, never a real command failure (the single most
# common by a wide margin: an unrelated automated bot's Bash calls denied under "don't ask"
# mode, printf'ing a JSON verdict it never got to write). A command Claude Code itself
# refused to run can't be what broke the user's work, so it must not set fail_cmd.
_BASH_REFUSAL_PREFIXES = (
    "Permission to use Bash",                    # "...has been denied because Claude Code is
                                                  # running in don't ask mode" / "...with command
                                                  # X\n...has been denied" -- never ran
    "This session is isolated in the worktree",  # bg-isolation guard -- never ran
    "Permission for this action was denied by the Claude Code auto mode classifier",
    "The user doesn't want to proceed with this tool use.",  # explicit user rejection
    "<tool_use_error>Blocked:",                  # command-blocking guard (e.g. a bare `sleep`)
    "<tool_use_error>Cancelled:",                # a parallel sibling call errored; this one
                                                  # was never actually run
)
# Model name varies ("claude-sonnet-5[1m]", "claude-opus-4-8", ...) so this can't be a
# fixed prefix -- matched as a substring instead: "<model> is temporarily unavailable, so
# auto mode cannot determine the safety of <Tool> right now" -- the auto-mode classifier
# itself is down, so the command was never even evaluated, let alone run.
_BASH_REFUSAL_SUBSTRING = "auto mode cannot determine the safety of"


def _is_real_bash_error(text):
    """True iff a Bash tool_result's content (already known `is_error`) reflects the
    command actually RUNNING and exiting nonzero -- not one of Claude Code's own
    never-ran-at-all refusals (see `_BASH_REFUSAL_PREFIXES` above). Non-string/empty
    content can't be classified either way -- treated as real (True) so an is_error
    result is never silently hidden just because its content couldn't be read.

    # ponytail: this is a textual match on Claude Code's own fixed refusal strings, not
    # a session-log field -- if a future Claude Code version rewords one of them, this
    # silently stops catching it (fail_cmd goes noisy again, never wrong the other way).
    # No structural field distinguishing "the command ran" from "the framework refused
    # it" was found on this corpus (checked: tool_use's own `caller` field is always
    # {"type": "direct"}, no hook/system variant appears in ~30k real tool_use blocks).
    # Upgrade path: re-grep a fresh corpus's is_error Bash content for new refusal
    # wording and add it to `_BASH_REFUSAL_PREFIXES`/`_BASH_REFUSAL_SUBSTRING` above.
    """
    if not isinstance(text, str) or not text:
        return True
    if text.startswith(_BASH_REFUSAL_PREFIXES):
        return False
    return _BASH_REFUSAL_SUBSTRING not in text


def find_session(sid):
    sid = sid.strip().replace(".jsonl", "")
    # sid is URL-sourced and lands straight in a glob.glob() pattern below — unlike a
    # plain path join, glob also honours `*`/`?`/`[...]`, so an unsanitised sid can
    # both traverse (`../../etc/passwd`) AND disclose an arbitrary sibling session
    # (sid="*" matches literally any session in any project dir). Real Claude
    # session ids are bare uuids, so this rejects nothing legitimate.
    sid = safe_path_component(sid)
    if sid is None:
        return None
    hits = _project_files(sid + ".jsonl")
    return hits[0] if hits else None


def _mtime0(f):
    """getmtime that survives a file deleted between a glob and its use (0.0 = oldest)."""
    try:
        return os.path.getmtime(f)
    except OSError:
        return 0.0


_META_CACHE = {}

# Wall-clock budget for _fill_pr() calls in one list_sessions() poll — see the call site.
# Time-boxed rather than count-boxed so a run of small transcripts drains more of the
# backlog in one poll while a few p95-sized (~6.6MB, ~28ms) ones still bail out in time.
_PR_SCAN_BUDGET_SECS = 0.05


_ROUTE_PROVIDERS = frozenset(("anthropic", "customEndpoint", "unrecorded"))
_ROUTE_CREDS = frozenset(("login", "token", "unrecorded"))
_ROUTE_HEAD_LIMIT = 1 << 20
_ROUTE_HEAD = {}  # realpath -> (inode, size, offset, route, seen, first_valid, found_object)
_ROUTE_LOCK = threading.Lock()
_MODEL_MEMO = {}
_MODEL_LOCK = threading.Lock()


def _route_pair(obj):
    if not isinstance(obj, dict) or obj.get("type") != "api-request-route":
        return None
    provider, credential = obj.get("provider"), obj.get("credential")
    if not isinstance(provider, str) or not isinstance(credential, str) or provider not in _ROUTE_PROVIDERS or credential not in _ROUTE_CREDS:
        return None
    return {"provider": provider, "credential": credential}


def _head_route(path):
    """Return the first route if allowlisted, plus whether a marker was seen in the bounded head."""
    try:
        st = os.stat(path)
        rp = os.path.realpath(path)
        with _ROUTE_LOCK:
            ent = _ROUTE_HEAD.get(rp)
            if not ent or ent[0] != st.st_ino or st.st_size < ent[1]:
                ent = (st.st_ino, 0, 0, None, False, False, False)
            inode, old_size, pos, route, seen, first_valid, found_object = ent
            if not found_object and pos < min(st.st_size, _ROUTE_HEAD_LIMIT):
                with open(path, "rb") as f:
                    f.seek(pos)
                    while f.tell() < min(st.st_size, _ROUTE_HEAD_LIMIT):
                        start = f.tell()
                        line = f.readline(_ROUTE_HEAD_LIMIT - start)
                        if not line.endswith(b"\n") and f.tell() < st.st_size:
                            pos = start
                            break
                        pos = f.tell()
                        if b'api-request-route' not in line:
                            continue
                        try:
                            obj = json.loads(line)
                        except (ValueError, UnicodeError):
                            seen = True  # an unparseable route marker cannot establish route absence
                            continue
                        if isinstance(obj, dict) and obj.get("type") == "api-request-route":
                            pair = _route_pair(obj)
                            if not seen:
                                first_valid = bool(pair)
                            seen = found_object = True
                            route = dict(pair, offset=start) if pair else None
                            break
            if rp not in _ROUTE_HEAD and len(_ROUTE_HEAD) >= 1024:
                _ROUTE_HEAD.pop(next(iter(_ROUTE_HEAD)))
            _ROUTE_HEAD[rp] = (inode, st.st_size, pos, route, seen, first_valid, found_object)
            return (dict(route) if route else None), seen, first_valid
    except OSError:
        return None, False, False


def first_route(path):
    return _head_route(path)[0]


def route_absence_proven(path):
    """Only claim absence when complete head lines overlap the tail and neither saw a route."""
    try:
        route, seen, _ = _head_route(path)
        tail = _tail_scan(path)
        st = os.stat(path)
        with _ROUTE_LOCK:
            ent = _ROUTE_HEAD.get(os.path.realpath(path))
        if not ent or ent[0] != st.st_ino or ent[1] != st.st_size:
            return False
        end = ent[2]
        covered = end == st.st_size or end > max(0, st.st_size - 96000)
        return bool(covered and not route and not seen and not tail.get("route_seen"))
    except OSError:
        return False


def session_models(path):
    """Distinct request model names from the transcript and its subagents, capped at 64."""
    paths = [path] + sorted(glob.glob(os.path.join(os.path.splitext(path)[0], "subagents", "*.jsonl")))
    try:
        sig = tuple((p, os.stat(p).st_mtime_ns, os.stat(p).st_size) for p in paths)
    except OSError:
        return set()
    with _MODEL_LOCK:
        ent = _MODEL_MEMO.get(path)
        if ent and ent[0] == sig:
            return set(ent[1])
    found = set()
    for p in paths:
        try:
            with open(p, "rb") as f:
                for line in f:
                    if b'api-request' not in line:
                        continue
                    try:
                        o = json.loads(line)
                        params = o.get("params") if isinstance(o, dict) and o.get("type") == "api-request" else None
                        model = params.get("model") if isinstance(params, dict) else None
                        if isinstance(model, str) and model:
                            found.add(model)
                    except (ValueError, UnicodeError):
                        continue
                    if len(found) >= 64:
                        break
        except OSError:
            continue
        if len(found) >= 64:
            break
    with _MODEL_LOCK:
        if path not in _MODEL_MEMO and len(_MODEL_MEMO) >= 256:
            _MODEL_MEMO.pop(next(iter(_MODEL_MEMO)))
        _MODEL_MEMO[path] = (sig, frozenset(found))
    return found


_TAIL_MEMO = {}              # realpath -> (mtime_ns, size, nbytes, _tail_scan_raw result); one entry per file
_TAIL_MEMO_LOCK = threading.Lock()
_TAIL_MEMO_MAX = 256


def _tail_scan(path, nbytes=96000):
    """Memoized `_tail_scan_raw`: an UNCHANGED transcript (same realpath, mtime_ns, size) is never
    reopened -- placement/`parse_any` call this on every poll. A stat is the only I/O on a hit.
    One entry per realpath (replaced when the file changes); callers get an independent copy."""
    try:
        st = os.stat(path)
        rp = os.path.realpath(path)
        sig = (st.st_mtime_ns, st.st_size, nbytes)
    except OSError:
        return _tail_scan_raw(path, nbytes)
    with _TAIL_MEMO_LOCK:
        ent = _TAIL_MEMO.get(rp)
    if ent is not None and ent[:3] == sig:
        hit = ent[3]
    else:
        hit = _tail_scan_raw(path, nbytes)
        with _TAIL_MEMO_LOCK:
            if rp not in _TAIL_MEMO and len(_TAIL_MEMO) >= _TAIL_MEMO_MAX:
                _TAIL_MEMO.pop(next(iter(_TAIL_MEMO)))
            _TAIL_MEMO[rp] = sig + (hit,)
    return {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v) for k, v in hit.items()}


def _tail_scan_raw(path, nbytes=96000):
    """aiTitle/customTitle/entrypoint live on metadata lines written as the
    session evolves — read the tail to get the current values cheaply. The same
    pass yields the session's end-state for the sidebar: `waiting` (an
    AskUserQuestion is still unanswered) and `ended` (the last real turn was the
    assistant finishing — 'completed last run'). A waiting question always sits at
    the tail, so the 96 KB window sees it; a giant single turn is the only miss.

    Also harvests `last_text` — the most recent assistant narration snippet seen in
    this SAME bounded tail (capped short) — so the session-list `now_line` field
    (list_sessions, below) can derive a "what is it doing" phrase for a LIVE session
    with zero extra file access: this tail read already happens for every session to
    get waiting/ended, so folding the extra bookkeeping in here costs nothing beyond
    a few string ops per line. Returns a dict (not a tuple) so future fields can be
    added here without breaking `_tail_fields`'s existing positional callers below.

    Also harvests `model` — the LATEST `message.model` seen in this same bounded tail
    (last value wins, so a mid-session /model switch shows the CURRENT model, matching
    `last_text`/`now_line`'s "what's true right now" framing, not the session's first
    model). "<synthetic>" is a real value seen in the wild on synthetic/compaction
    messages, not a genuine model id — skipped so it never overwrites a real one and
    never surfaces alone. Honestly "" when no real model appears in the tail at all
    (e.g. a session with no assistant turn yet).

    Also harvests `fail_cmd` — the board's "failing" tile signal, off this SAME bounded
    tail (zero extra I/O): a Bash `tool_use` seen in the tail records its id -> command
    text; the matching `tool_result`'s `is_error` flag AND its content (checked below,
    is_error is the same join parse_session's `errors_by_id` does over the WHOLE file —
    content is the new part, see `_is_real_bash_error`) decide pass/fail. Latest REAL
    Bash result in the tail wins — a later PASS clears an earlier FAIL, same "what's
    true right now" rule as model/last_text — so `fail_cmd` is None unless the most
    recently completed Bash command in this tail actually ran and errored (a command
    Claude Code itself refused to run — a permission denial, a worktree guard, a user
    rejection — is not a real failure and is skipped; see `_is_real_bash_error`). A
    giant single command's tool_use can in principle fall outside the 96 KB window
    while its result is inside (same known limitation as the waiting-question miss
    above); that just means the id is unmatched and this stays honestly None, never
    a guess.

    Also harvests `shells_running` — the session-list "a background shell is still going"
    signal, off this SAME bounded tail (zero extra I/O): a Bash `run_in_background` tool_use
    seen in the tail records its id; the matching tool_result (same `SHELL_RE` that
    `parse_shells` uses, below) resolves that id to the harness' shell id; a
    `<task-notification>` seen anywhere in this tail (same `TASKDONE_RE` harvest
    `parse_shells` does, matched on the RAW line text so it's caught even inside the
    `queue-operation` JSON wrapper, not just the `type: user` echo) marks a shell id done.
    `shells_running` is the count of launches in this tail whose resolved shell id was never
    marked done here. KNOWN LIMITATION: a shell launched before this 96 KB tail window began
    (so its launch+result pair, or a still-earlier `<task-notification>` for it, falls
    outside `lines`) is invisible to this count even if it is still running right now — this
    UNDERCOUNTS, on purpose: the failure mode this leaves is "we missed a shell" (self-heals
    the moment fresh activity pulls the launch back into the tail), never "this session
    reads as working forever" from a shell that isn't really running."""
    ai = custom = entry = None
    last_text = ""
    model = ""
    turn_end = None
    bash_cmds = {}   # tool_use_id -> command text[:60], Bash calls seen in this tail
    fail_cmd = None
    open_asks, last = set(), ""
    turn, turn_seen_prompt, turn_read_failed = "", False, False
    shell_launches = {}   # tool_use_id -> True, Bash run_in_background calls seen in this tail
    shell_ids = {}        # tool_use_id -> harness shell id, from that launch's matching tool_result
    shell_done = set()    # harness shell/task ids marked done via <task-notification> in this tail
    # Plan view (plan §3.2): the newest prompt the user TYPED in this tail, the tail's first
    # timestamp (so a list row can say "unknown" when the window doesn't reach back to a
    # reply), and the newest non-plan Write/Edit (the "being built" signal). Bob notes
    # and subagent hand-backs are not replies — plans.is_human_reply is the one test.
    last_reply = None
    tail_first = None
    last_edit = None
    cwd = branch = ""     # latest cwd / gitBranch in this tail ("HEAD" = detached = no branch)
    cwd_hist = []         # every cwd seen, oldest first (deduped + reversed below)
    wt, wt_seen = None, False   # latest `worktree-state` worktreeSession; null clears it
    route, route_seen, route_latest_invalid = None, False, False
    try:
        sz = os.path.getsize(path)
        with open(path, "rb") as fh:
            if sz > nbytes:
                fh.seek(sz - nbytes)
            raw_tail = fh.read()
            turn_read_failed = bool(raw_tail) and not raw_tail.endswith(b"\n")
            lines = raw_tail.decode("utf-8", "ignore").splitlines()
        if sz > nbytes and lines:
            lines = lines[1:]  # drop the partial first line from mid-file seek
        for line in lines:
            if "<task-notification>" in line:   # raw-text check: matches inside the
                shell_done.update(TASKDONE_RE.findall(line))  # queue-operation JSON wrapper too
            try:
                o = json.loads(line)
            except ValueError:
                turn_read_failed = True
                if "api-request-route" in line:
                    route_seen = route_latest_invalid = True
                continue
            if tail_first is None:
                _t0 = o.get("timestamp")
                if isinstance(_t0, str) and _t0:
                    tail_first = _ts_epoch(_t0) or None
            if o.get("type") == "system" and o.get("subtype") == "turn_duration":
                turn_end = _ts_epoch(o.get("timestamp")) or turn_end
            if o.get("type") == "api-request-route":
                route_seen = True
                pair = _route_pair(o)
                route_latest_invalid = pair is None
                route = pair
            ai = o.get("aiTitle", ai)
            custom = o.get("customTitle", custom)
            entry = o.get("entrypoint", entry)
            if isinstance(o.get("cwd"), str) and o["cwd"]:
                cwd = o["cwd"]
                if not cwd_hist or cwd_hist[-1] != cwd:
                    cwd_hist.append(cwd)
            if isinstance(o.get("gitBranch"), str) and o["gitBranch"]:
                branch = "" if o["gitBranch"] == "HEAD" else o["gitBranch"]
            if o.get("type") == "worktree-state":
                ws = o.get("worktreeSession")
                wt, wt_seen = (ws if isinstance(ws, dict) else None), True
            if o.get("type") == "system" and o.get("subtype") == "compact_boundary":
                turn, turn_seen_prompt = "", False
            q = _queued_prompt(o)
            if q and not is_bob_line(q) and _prompt_kept(q) and plans.is_human_reply(q):
                _ep = _ts_epoch(o.get("timestamp"))
                if _ep > 0:
                    last_reply = max(last_reply or 0.0, _ep)
            m = o.get("message")
            if not isinstance(m, dict):
                continue
            c = m.get("content")
            if o.get("type") == "assistant":
                if turn_seen_prompt:
                    uid = o.get("uuid")
                    turn = uid if isinstance(uid, str) and uid else None
                mv = real_model(m.get("model"))
                if mv:
                    model = mv
                blocks = c if isinstance(c, list) else []
                has_tool = False
                for b in blocks:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "tool_use":
                        has_tool = True
                        if b.get("name") == "AskUserQuestion" and b.get("id"):
                            open_asks.add(b["id"])          # opened; a matching tool_result answers it
                        elif b.get("name") == "Bash" and b.get("id"):
                            inp = b.get("input") or {}
                            cmdtxt = inp.get("command")
                            if isinstance(cmdtxt, str) and cmdtxt:
                                bash_cmds[b["id"]] = cmdtxt[:60]
                            if inp.get("run_in_background"):
                                shell_launches[b["id"]] = True
                        elif b.get("name") in ("Write", "Edit", "MultiEdit"):
                            fp = (b.get("input") or {}).get("file_path")
                            if isinstance(fp, str) and not plans.is_plan_target(
                                    plans.resolve_target(fp, o.get("cwd")) or fp):
                                _ep = _ts_epoch(o.get("timestamp"))
                                if _ep > 0:
                                    last_edit = max(last_edit or 0.0, _ep)
                    elif bt == "text":
                        t = (b.get("text") or "").strip()
                        if t and not t.startswith("<"):     # skip command/system echoes
                            last_text = t[:200]             # most recent assistant narration in this tail
                last = "assistant_tool" if has_tool else "assistant_text"
            elif m.get("role") == "user":
                if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                    for b in c:                              # the user's answer closes the question
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            tid = b.get("tool_use_id")
                            open_asks.discard(tid)
                            if tid in bash_cmds:              # latest REAL Bash result in the tail wins
                                if b.get("is_error"):
                                    cc = b.get("content")
                                    rtext = cc if isinstance(cc, str) else (json.dumps(cc) if cc else "")
                                    if _is_real_bash_error(rtext):
                                        fail_cmd = bash_cmds[tid]
                                    # else: Claude Code's own guard refused the command before it
                                    # ever ran -- not a real failure, leave fail_cmd as it was (see
                                    # _is_real_bash_error)
                                else:
                                    fail_cmd = None
                            if tid in shell_launches and tid not in shell_ids:
                                mt = SHELL_RE.search(_result_text(b.get("content")))
                                if mt:
                                    shell_ids[tid] = mt.group(1)
                    last = "tool_result"
                elif o.get("isMeta"):
                    pass                                     # injected system text (task-notification, skill reload) — not a turn
                else:
                    s = c.strip() if isinstance(c, str) else "\n".join(
                        b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text").strip() if isinstance(c, list) else ""
                    if s and not s.startswith("<"):
                        last = "user_prompt"                 # user typed; assistant hasn't answered -> working
                    if s:
                        disp = _slash_prompt(s) if s.startswith("<") and "<command-name>" in s else s
                        if disp and _prompt_kept(disp) and plans.is_human_reply(disp):
                            _ep = _ts_epoch(o.get("timestamp"))
                            if _ep > 0:
                                last_reply = max(last_reply or 0.0, _ep)
                    if o.get("type") == "user" and s and (not s.startswith("<") or _slash_prompt(s)):
                        turn_seen_prompt, turn = True, None
    except OSError:
        turn_read_failed = True
    waiting = bool(open_asks)
    ended = (not waiting) and last == "assistant_text"
    # See the docstring's `shells_running` section for the undercount-on-purpose rationale.
    shells_running = sum(1 for sid in shell_ids.values() if sid not in shell_done)
    cwds = []
    for d in reversed(cwd_hist):                 # newest first, distinct, capped
        if d not in cwds:
            cwds.append(d)
    return {"ai": ai, "custom": custom, "entry": entry, "waiting": waiting, "ended": ended,
            "last_text": last_text, "model": model, "fail_cmd": fail_cmd, "turn_end": turn_end,
            "shells_running": shells_running, "last": last, "turn": turn, "turn_read_failed": turn_read_failed,
            "cwd": cwd, "cwds": cwds[:16], "wt": wt, "wt_seen": wt_seen, "gitBranch": branch,
            "route": route, "route_seen": route_seen, "route_latest_invalid": route_latest_invalid,
            "last_reply": last_reply, "tail_first": tail_first, "last_edit": last_edit}


def _tail_fields(path, nbytes=96000):
    """Back-compat positional shape over _tail_scan (ai, custom, entry, waiting, ended) —
    kept because both _session_meta (below, now calls _tail_scan directly for last_text
    too) and the existing test suite unpack/slice this exact 5-tuple."""
    s = _tail_scan(path, nbytes)
    return s["ai"], s["custom"], s["entry"], s["waiting"], s["ended"]


_WT_CACHE = {}   # realpath -> ((st_mtime_ns, st_size), [(worktreePath, entered)]); unbounded here, pruned to the
                 # files that exist by pending.session_evidence(full=True)


def worktree_states(path):
    """[(worktreePath, entered)] first-seen order, one per distinct path, over the WHOLE file:
    raw-bytes prefilter b'"worktree-state"', json.loads only on hit lines; worktreeSession null or
    non-dict skipped; entered = bool(enteredExisting), and False if ANY record for that path is a
    create. Memoised on (st_mtime_ns, st_size); [] on OSError."""
    try:
        st = os.stat(path)
        rp = os.path.realpath(path)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    ent = _WT_CACHE.get(rp)
    if ent is not None and ent[0] == sig:
        return list(ent[1])
    seen = {}
    try:
        with open(path, "rb") as fh:
            for line in fh:
                if b'"worktree-state"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                ws = o.get("worktreeSession") if isinstance(o, dict) else None
                if not isinstance(ws, dict) or not isinstance(ws.get("worktreePath"), str) or not ws["worktreePath"]:
                    continue
                p = ws["worktreePath"]
                seen[p] = seen.get(p, True) and bool(ws.get("enteredExisting"))
    except OSError:
        return []
    res = list(seen.items())
    _WT_CACHE[rp] = (sig, res)
    return list(res)


def _session_meta(path):
    """cwd + best title (custom > ai > opening prompt) + entrypoint + sessionKind, cached by mtime."""
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return {"cwd": "", "title": "", "source": "", "prompt": "", "first": 0, "waiting": False, "ended": False, "sessionKind": None,
                "pr_num": None, "pr_url": None, "pr_repo": None, "pr_state": "", "last_text": "", "model": "", "fail_cmd": None,
                "shells_running": 0, "last_reply": None, "tail_first": None, "last_edit": None}
    hit = _META_CACHE.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    cwd = prompt = entry_head = first_ts = ""
    session_kind = None
    try:
        with open(path, encoding="utf-8") as fh:
            for i, line in enumerate(fh):
                if i > 40:
                    break
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not cwd and o.get("cwd"):
                    cwd = o["cwd"]
                if not entry_head and o.get("entrypoint"):
                    entry_head = o["entrypoint"]
                if session_kind is None and o.get("sessionKind"):
                    session_kind = o["sessionKind"]
                if not first_ts and o.get("timestamp"):
                    first_ts = o["timestamp"]          # session start — used to attribute agents to their live orchestrator
                if not prompt:
                    m = o.get("message")
                    if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
                        s = " ".join(m["content"].split())
                        if s and not s.startswith("<") and not s.startswith("Caveat:") and not is_bob_line(s):
                            prompt = s[:140]
    except (OSError, UnicodeError):
        pass
    ts = _tail_scan(path)
    meta = {
        "cwd": cwd,
        "title": ts["custom"] or ts["ai"] or _short_title(prompt),
        "prompt": prompt,
        "source": ts["entry"] or entry_head or "",
        "first": _ts_epoch(first_ts),   # sub-second so same-second orchestrator/agent starts still order
        "waiting": ts["waiting"],       # an AskUserQuestion is unanswered -> sidebar ⏳
        "ended": ts["ended"],           # last real turn was the assistant finishing -> sidebar ✅ (completed)
        "turn_end": ts.get("turn_end"),
        "sessionKind": session_kind,    # "bg" for real background agents (claude --bg)
        # Most recent assistant narration text seen in the SAME bounded tail read above (no
        # extra file access) -- the session-list `now_line` field's narration fallback when
        # this session is LIVE (see list_sessions). Never shown for an idle/ended session.
        "last_text": ts["last_text"],
        # Current model (latest wins, "<synthetic>" skipped) from the SAME bounded tail --
        # the session-list `model` field, unconditional (unlike now_line, shown for idle and
        # ended sessions too -- see list_sessions).
        "model": ts["model"],
        # Board "failing" tile signal -- the most recently completed Bash command's name
        # in this SAME bounded tail if it errored, else honestly None. See _tail_scan's
        # docstring for the join and its "latest wins" semantics.
        "fail_cmd": ts["fail_cmd"],
        # Board/rail/sidebar "a background shell is still going" signal, off this SAME
        # bounded tail read -- see _tail_scan's `shells_running` docstring section for the
        # launch/task-notification join and its deliberate undercount-on-purpose bias.
        "shells_running": ts["shells_running"],
        # Plan view (plan §3.2): newest typed prompt, tail-window start, and newest
        # non-plan write in this SAME bounded tail -- the list row's plan status inputs.
        "last_reply": ts.get("last_reply"),
        "tail_first": ts.get("tail_first"),
        "last_edit": ts.get("last_edit"),
        # PR data is the expensive half — a full-file scan (collect_prs et al, ~1ms median but
        # ~28ms at the p95 file size) that this cheap 40-line/tail-only pass must not eat. Only
        # an ENDED session can ever render as a Landed tile (ext_cr_board.js's sessionState()),
        # so a session still mid-conversation gets these nailed to "none" for good — no scan,
        # no pending, no reconsideration until it changes again. An ended session gets this
        # placeholder plus `_pr_pending`; list_sessions() resolves it (budgeted, and only for
        # sessions still inside LIVE_WINDOW — the only ones a Landed tile could ever be) by
        # mutating this SAME cached dict in place, so the answer sticks at this mtime with no
        # second cache write.
        "pr_num": None, "pr_url": None, "pr_repo": None, "pr_state": "",
    }
    if ts["ended"]:
        meta["_pr_pending"] = True
    _META_CACHE[path] = (mt, meta)
    return meta


def _scan_created_prs(path):
    """Full-file scan for PRs THIS session created (`gh pr create` / GitHub MCP
    create_pull_request) — the same tracking parse_session's detail path does (matching a
    `gh pr create` Bash call or an MCP create_pull_request tool_use to ITS OWN tool_result,
    the only way to know a URL came from a creation rather than merely being mentioned), via
    the same primitives (collect_prs/note_pr_states/PR_CREATE_RE) — just narrower: skips
    narration/files/todos/agents, everything parse_session's detail dict needs beyond PRs.
    Malformed/unreadable input yields no PR, same as a session that genuinely created none."""
    prs, pr_states, pr_create_ids = {}, {}, set()
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                m = o.get("message")
                if not isinstance(m, dict):
                    continue
                content = m.get("content")
                if not isinstance(content, list):
                    continue
                ts = o.get("timestamp", "")
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "tool_use":
                        name, inp, bid = b.get("name"), b.get("input") or {}, b.get("id")
                        if name == "Bash":
                            c = inp.get("command", "")
                            if PR_CREATE_RE.search(c):       # its result URL is a created PR
                                pr_create_ids.add(bid)
                            note_pr_states(pr_states, c)     # `gh pr merge/close N`
                        elif name and "create_pull_request" in name:   # GitHub MCP
                            pr_create_ids.add(bid)
                        elif name and "merge_pull_request" in name:
                            pn = inp.get("pullNumber") or inp.get("pull_number")
                            if pn:
                                pr_states[str(pn)] = "merged"
                    elif bt == "tool_result":
                        rid = b.get("tool_use_id")
                        cc = b.get("content")               # command output: gh prints the PR URL here
                        rtext = cc if isinstance(cc, str) else (json.dumps(cc) if cc else "")
                        collect_prs(prs, rtext, ts, rid in pr_create_ids)
                        note_pr_states(pr_states, rtext)     # git-log "Merge pull request #N" etc.
    except OSError:
        pass
    return prs, pr_states


def _fill_pr(meta, path):
    """The expensive half of an ended session's PR data — deferred out of _session_meta (see
    its `_pr_pending` placeholder) so list_sessions() can budget how many of these run per
    poll, instead of a burst of sessions finishing together stalling the whole poll behind
    their full-file scans. Mutates `meta` in place; _META_CACHE stores this exact dict object,
    so the resolution persists at this mtime without a second cache write."""
    prs, pr_states = _scan_created_prs(path)
    meta["pr_num"], meta["pr_url"], meta["pr_repo"], meta["pr_state"] = pr_summary(prs, pr_states)
    meta["_pr_pending"] = False


def _is_bg_agent(sm):
    """True when a session's OWN TRANSCRIPT claims to be a background agent -- either a
    real `claude --bg` agent (sessionKind == "bg") or an SDK-spawned one (source ==
    "sdk-cli"). Drives ONLY the sidebar's 🤖 badge (list_sessions/search_sessions,
    below) -- a session that WAS a background agent should stay badged as one forever,
    which is exactly why this is transcript-based rather than live: a finished agent's
    transcript still says so long after `claude` itself has forgotten it.

    Do NOT reuse this to decide whether `claude --resume <sid>` needs --fork-session.
    It used to be reused for exactly that (via a since-removed ClaudeProvider.is_bg_agent
    / registry.is_bg_agent seam) and that was WRONG: this field stays true long after
    `claude agents --json` has stopped listing the session as forkable, so using it to
    fork pre-emptively handed the user a COPY under a new session id when a plain resume
    would have reopened their real conversation. See term_gate.resume_argv's docstring
    for what that decision relies on now instead."""
    return sm.get("sessionKind") == "bg" or sm.get("source") == "sdk-cli"


_WT_MARKER = os.sep + ".claude" + os.sep + "worktrees" + os.sep


def _agent_group(cwd, source):
    """An SDK-spawned session (entrypoint=sdk-cli) is a background *agent* session; the
    sidebar folds these under a collapsible per-repo group instead of listing each flat.
    Returns (groupKey, groupLabel): the repo it belongs under. Worktree agents ->
    the repo root (path before /.claude/worktrees/); temp cc-agentic sandboxes ->
    a shared 'sandbox' bucket; any other sdk-cli -> its own cwd. Non-agents -> ('','')."""
    if source != "sdk-cli":
        return "", ""
    cwd = cwd or ""
    if _WT_MARKER in cwd:
        repo = cwd.split(_WT_MARKER, 1)[0]
        return repo, (os.path.basename(repo) or repo)
    if "cc-agentic-" in cwd or "/T/" in cwd:              # ephemeral SDK sandbox
        return "sandbox", "sandbox"
    return cwd or "sandbox", (os.path.basename(cwd) or "sandbox")


def _worktree_name(cwd):
    """The worktree folder name for a worktree agent session, else ''."""
    return cwd.split(_WT_MARKER, 1)[1].split(os.sep)[0] if cwd and _WT_MARKER in cwd else ""


def _pick_parent(agent_first, humans):
    """Attribute an agent to its originating session: of the human sessions sharing its dir,
    the one whose start-time is the latest <= the agent's start (the orchestrator that was
    live when the agent spawned — correct across resume chains). Falls back to the earliest
    KNOWN-start human when the agent predates them all. humans: [(id, first_epoch), ...].
    Ties break by id, so the result is independent of the order humans are fed in — the
    sidebar (mtime order) and the detail panel (glob order) can't disagree. A first==0
    (start not yet written) is treated as unknown, never as 'earliest'."""
    if not humans:
        return ""
    real = [h for h in humans if h[1]]                       # humans with a parsed start
    if agent_first:
        prev = [h for h in real if h[1] <= agent_first]
        if prev:
            return max(prev, key=lambda h: (h[1], h[0]))[0]  # latest start; id tie-break => order-independent
    pool = real or humans
    return min(pool, key=lambda h: (h[1] or 0, h[0]))[0]     # earliest known start; id tie-break


def _same_dir_sessions(projdir):
    """(humans, agents) whose session file lives in this project dir. An orchestrator and the
    agents it spawned share the dir (the SDK writes each agent transcript beside the parent),
    even when their cwd *fields* differ — a repo-root orchestrator's file still lands in the
    worktree's project dir. humans=[(id, first)], agents=[(id, path, meta)]."""
    humans, agents = [], []
    for f in glob.glob(os.path.join(projdir, "*.jsonl")):
        sm = _session_meta(f)
        fid = os.path.basename(f)[:-6]
        if sm["source"] == "sdk-cli":
            agents.append((fid, f, sm))
        else:
            humans.append((fid, sm["first"]))
    return humans, agents


def newest_session_in_cwd(cwd, after_ts, exclude=()):
    """The freshest human session id whose log lives under `cwd` and STARTED (not merely
    was last modified) after `after_ts` — the join a polling route uses to notice "a new
    Claude session just showed up in this terminal's directory" (e.g. after a resume
    spawns a fresh transcript) without the caller having to know which project-dir file
    it landed in.

    The match is on `sm["first"]` — the session's own start time (a sub-second epoch
    float, same field `_same_dir_sessions`/`_pick_parent` above use to order sessions;
    see `_ts_epoch` in util.py) — NOT on `os.path.getmtime`. mtime is last-*modified*: a
    session created well before `after_ts` but still being appended to has an mtime of
    right now, so an mtime-only test would wrongly report it as the session THIS
    terminal just spawned — a false positive that would put the wrong name on a
    dashboard row. mtime is kept as a cheap pre-filter only, to skip obviously-old files
    without paying for `_session_meta` on every one: a session that started after
    `after_ts` necessarily also has mtime > `after_ts`, so this narrowing is safe and
    never drops a real match. A session whose start is unknown/unparseable
    (`sm["first"] == 0`, the same "not yet written" sentinel `_pick_parent` treats as
    unknown rather than 'earliest') is excluded, never guessed at — a wrong name is
    worse than no rename, and the caller falls back gracefully to the existing name
    when this returns "". Deliberately excludes anything in `exclude` (the caller's own
    id / ones it has already claimed) and any sdk-cli background-agent transcript (see
    _same_dir_sessions above — an agent must never be mistaken for the human session a
    terminal is polling for). Cheap on repeat calls since _session_meta is
    mtime-cached. Survivors are ranked by start time (greatest = newest), ties broken
    by id, same idiom as _pick_parent, so the answer doesn't depend on glob order.
    Never raises -- a bad/vanished file just doesn't win, same guarding style as
    _session_meta/_tail_scan; the caller is a poll loop that can't afford an
    exception."""
    try:
        best_id, best_first = "", -1.0
        for f in _project_files():
            try:
                mt = os.path.getmtime(f)
            except OSError:
                continue
            if mt <= after_ts:
                continue                                # cheap pre-filter: start time <= mtime always
            sm = _session_meta(f)
            if sm["cwd"] != cwd or sm["source"] == "sdk-cli":
                continue
            first = sm["first"]
            if not first or first <= after_ts:
                continue                                # unknown/unparseable start, or started too early
            fid = os.path.basename(f)[:-6]
            if fid in exclude:
                continue
            if first > best_first or (first == best_first and fid > best_id):
                best_id, best_first = fid, first
        return best_id
    except OSError:
        return ""


def _child_key(fid, sm):
    """Group key collapsing re-runs of the SAME agent session: its first prompt (else title, else id).
    Shared by child_agent_sessions (the panel) and list_sessions (agent_sessions_n) so counts agree."""
    return sm["prompt"] or sm["title"] or fid


def child_agent_sessions(sid, projdir):
    """The agent (sdk-cli) sessions this session originated — same project dir, and this session
    won the _pick_parent attribution. Surfaced in the parent's background-agents panel to jump
    straight into an agent. Scans just this one dir (agents live beside their orchestrator), so
    it uses the SAME candidate set list_sessions does — the two views can't disagree."""
    humans, agents = _same_dir_sessions(projdir)
    if not agents:
        return []
    titles = load_titles()
    # Collapse re-runs of the SAME agent: an orchestrator re-spawns a finding many times (one sdk-cli
    # session each), which inflated the count. Group by task (the agent's first prompt) so each distinct
    # agent is one entry — representative = the most recent run (the open target) — with runs=N executions.
    groups = {}
    for fid, f, sm in agents:
        if _pick_parent(sm["first"], humans) != sid:
            continue
        mt = _active_mtime(f)
        running = (time.time() - mt) < config.LIVE_WINDOW
        key = _child_key(fid, sm)
        g = groups.get(key)
        if g is None:
            groups[key] = {"id": fid, "title": titles.get(fid) or sm["title"], "wt": _worktree_name(sm["cwd"]),
                           "running": running, "mtime": mt, "runs": 1,
                           "model": sm.get("model") or "", "model_label": model_label(sm.get("model") or "")}
        else:
            g["runs"] += 1
            g["running"] = g["running"] or running
            if mt >= g["mtime"]:                       # newest run represents the group
                g["mtime"] = mt; g["id"] = fid; g["title"] = titles.get(fid) or sm["title"]
                g["model"] = sm.get("model") or ""; g["model_label"] = model_label(g["model"])
    out = sorted(groups.values(), key=lambda r: r["mtime"], reverse=True)
    return out


def _pid_alive(pid):
    """True iff `pid` is a real positive int naming a live process. bool/str/float/<=0 are never
    alive (os.kill(0|-n, 0) would signal a whole process group)."""
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError, OverflowError, OSError):
        return False
    return True


def _live_workers():
    """short -> worker dict for workers alive under a live supervisor. Roster holds secrets: only
    pid/sessionId/replPid are read, nothing logged. {} on any missing/unparseable/wrong shape."""
    try:
        with open(config.DAEMON_ROSTER) as fh:
            ro = json.load(fh)
        if not isinstance(ro, dict) or not isinstance(ro.get("workers"), dict):
            return {}
        if not _pid_alive(ro.get("supervisorPid")):
            return {}
        return {k: w for k, w in ro["workers"].items()
                if isinstance(k, str) and isinstance(w, dict) and _pid_alive(w.get("pid"))}
    except Exception:
        return {}


def _live_daemon_shorts():
    """Set of daemon job shorts whose worker is alive under a live supervisor, from the roster.
    The roster holds secrets (ptyAuth/rvAuth/sockets): only pids are read, nothing is logged.
    Strict: missing/unparseable/wrong-shaped roster or a dead supervisor -> empty set.
    Residual: a recycled pid reads as alive."""
    return set(_live_workers())


def daemon_repl_pid(sid):
    """pid of the live Claude-daemon REPL hosting session `sid` (its tools are its children), or 0."""
    for w in _live_workers().values():
        if w.get("sessionId") == sid:
            rp = w.get("replPid")
            return rp if _pid_alive(rp) else 0
    return 0


def job_inflight(sid):
    """# of background tasks the LIVE Claude-daemon job running session `sid` still has in flight
    (state.json inFlight.tasks - drainableMonitors; an artifact watch is drainable and never counts;
    `queued` is never counted). Counts only when inFlight.kinds contains `local_agent`: background
    shells and monitors are left to the `ps` child check (their stale counts never self-heal here).
    Only a job whose roster worker is alive is read -- a dead job's state.json keeps a stale
    inFlight. 0 on any missing/odd shape. Never raises."""
    try:
        for short, w in _live_workers().items():
            if w.get("sessionId") != sid or not safe_path_component(short):
                continue
            with open(os.path.join(config.JOBS_DIR, short, "state.json")) as fh:
                st = json.load(fh)
            inf = st.get("inFlight") if isinstance(st, dict) else None
            if not isinstance(inf, dict):
                return 0
            n, d = inf.get("tasks"), inf.get("drainableMonitors") or 0
            if type(n) is not int or type(d) is not int:
                return 0
            k = inf.get("kinds")
            if not isinstance(k, list) or "local_agent" not in k:
                return 0
            return max(0, n - d)
        return 0
    except Exception:
        return 0


def _ps_lstart(pid):
    """`ps -o lstart=` for `pid`, whitespace-normalised, "" on any failure. Run with LC_ALL=C TZ=UTC:
    the CLI writes `procStart` that way, and the machine's own zone would never match it."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True,
                             text=True, timeout=2, env=dict(os.environ, LC_ALL="C", TZ="UTC"))
        return " ".join((out.stdout or "").split())
    except Exception:
        return ""


def repl_is_local(pid):
    """True when process `pid` hosts its conversation itself: LIVE_SESSIONS_DIR/<pid>.json says kind
    "interactive" and no parkedJobId. A thin client, `claude attach` and `claude agents` have no file,
    and a parked TUI has parkedJobId: their work lives in a daemon job, so closing them stops nothing.
    An unreadable file (mid-write) answers True: one extra touch beats closing a working Claude."""
    try:
        with open(os.path.join(config.LIVE_SESSIONS_DIR, "%d.json" % pid)) as fh:
            d = json.load(fh)
    except FileNotFoundError:
        return False
    except Exception:
        return True
    return isinstance(d, dict) and d.get("kind") == "interactive" and not d.get("parkedJobId")


def parked_job_id(pid, label):
    """The job's session id when process `pid` is a PARKED TUI (Left arrow at an empty prompt: the
    conversation moved to a daemon job, the TUI is just a client) running session `label` whose job
    is live, else "". Reads only pid/kind/sessionId/parkedJobId/procStart from
    LIVE_SESSIONS_DIR/<pid>.json. procStart must equal the process's real start time (a recycled pid
    never matches; a missing procStart is "" -- fail closed). The file KEEPS parkedJobId after the
    user returns to the prompt: both states are clients of the live job. Never raises."""
    try:
        if type(pid) is not int or pid <= 0 or not isinstance(label, str) or not label:
            return ""
        with open(os.path.join(config.LIVE_SESSIONS_DIR, "%d.json" % pid)) as fh:
            d = json.load(fh)
        if not isinstance(d, dict) or d.get("pid") != pid or d.get("kind") != "interactive" \
                or d.get("sessionId") != label:
            return ""
        short = d.get("parkedJobId")
        if not isinstance(short, str) or safe_path_component(short) is None:
            return ""
        started = d.get("procStart")
        if not isinstance(started, str) or " ".join(started.split()) != _ps_lstart(pid):
            return ""
        w = _live_workers().get(short)
        job = w.get("sessionId") if isinstance(w, dict) else None
        if not isinstance(job, str) or safe_path_component(job) is None or not _pid_alive(w.get("replPid")):
            return ""
        return job
    except Exception:
        return ""


_CONTINUED_MARK = b'"type":"continued-in"'


def _continued_in(path):
    """The job J when this transcript's newest conversational record is a `continued-in` marker
    (written when the TUI is parked: the conversation moved to daemon job J), else "". Mirrors the
    CLI's own tail read: a later user/assistant line voids the marker. 96 KB tail. Never raises."""
    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, 2)
            fh.seek(max(0, size - 98304))
            tail = fh.read()
        if _CONTINUED_MARK not in tail:
            return ""
        for raw in reversed(tail.split(b"\n")):
            if _CONTINUED_MARK in raw:
                try:
                    j = json.loads(raw).get("continuedInSessionId")
                except (ValueError, AttributeError):
                    return ""
                return j if isinstance(j, str) and safe_path_component(j) else ""
            if b'"type":"user"' in raw or b'"type":"assistant"' in raw:
                return ""
        return ""
    except Exception:
        return ""


def background_id(sid):
    """`sid` when a live daemon REPL hosts it, else the ONE job it continued in (one hop) when that is
    hosted, else "". Never raises."""
    try:
        if daemon_repl_pid(sid) > 0:
            return sid
        path = find_session(sid)
        j = _continued_in(path) if path else ""
        return j if j and daemon_repl_pid(j) > 0 else ""
    except Exception:
        return ""


_JOB_RE = re.compile(r"[0-9a-f]{4,64}")


def live_job_short(sid):
    """The validated roster directory of the live daemon REPL for sid, else ''."""
    if not isinstance(sid, str) or not sid or not safe_path_component(sid):
        return ""
    try:
        for short, worker in _live_workers().items():
            if isinstance(short, str) and _JOB_RE.fullmatch(short) and isinstance(worker, dict) \
                    and worker.get("sessionId") == sid and _pid_alive(worker.get("replPid")):
                return short
    except Exception:
        pass
    return ""


def _has_turns(path):
    """Whether the first MiB has a user or assistant transcript record."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(1 << 20)
        for line in data.splitlines():
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("type") in ("user", "assistant"):
                    return True
            except (ValueError, UnicodeError):
                continue
    except (OSError, TypeError, ValueError):
        pass
    return False


def resume_target(sid):
    """Resolve one handoff, preferring a live daemon; never infer identity from a label."""
    direct = {"action": "resume", "sid": sid, "short": "", "why": "direct"}
    try:
        if not isinstance(sid, str) or not safe_path_component(sid):
            return direct
        short = live_job_short(sid)
        if short:
            return {"action": "attach", "sid": sid, "short": short, "why": "live-job"}
        path = find_session(sid)
        job = _continued_in(path) if path else ""
        if job:
            short = live_job_short(job)
            if short:
                return {"action": "attach", "sid": job, "short": short, "why": "live-job"}
            job_path = find_session(job)
            if job_path and _has_turns(job_path):
                hit = _job_hit(job, exact=True) or _job_hit(job)
                job_id = hit[0] if hit and _JOB_RE.fullmatch(hit[0]) and hit[1].get("session_id") == job else ""
                return {"action": "resume", "sid": job, "short": "", "why": "job-conversation",
                        "from": sid, "job_short": job_id}
            return {"action": "resume", "sid": sid, "short": "", "why": "original"}
        if not path:
            # _job_hit also matches resumeSessionId, which is not the job's identity.
            for short in sorted(os.listdir(config.JOBS_DIR)):
                if not _JOB_RE.fullmatch(short):
                    continue
                try:
                    fields = file_pass("claude.jobstate", os.path.join(config.JOBS_DIR, short, "state.json"), _job_fields)
                except Exception:
                    continue
                if fields and fields.get("session_id") == sid:
                    old = fields.get("moved_from")
                    if old and find_session(old):
                        return {"action": "resume", "sid": old, "short": "", "why": "moved-from",
                                "from": sid, "job_short": short}
    except Exception:
        pass
    return direct


def session_state(sid, status=None):
    """THE busy signal: "busy" | "waiting" | "idle" | "". A non-empty pid-file `status` decides:
    idle -> idle, waiting -> waiting, anything else (busy, shell, unseen) -> busy. Otherwise the
    transcript tail decides; no transcript -> "". Never raises."""
    try:
        if isinstance(status, str) and status:
            return "idle" if status == "idle" else "waiting" if status == "waiting" else "busy"
        path = find_session(sid)
        if path is None:
            return ""
        t = _tail_scan(path)
        if t.get("waiting"):
            return "waiting"
        if t.get("last") in ("assistant_tool", "tool_result", "user_prompt"):
            return "busy"
        return "idle"
    except Exception:
        return ""


_PIDFILE_FIELDS = ("pid", "procStart", "sessionId", "kind", "entrypoint", "jobId",
                   "parkedJobId", "version", "status", "cwd")
_IDENTITY_FIELDS = ("pid", "procStart", "sessionId", "kind", "jobId", "parkedJobId")


def _pidfile(path, fields=_PIDFILE_FIELDS):
    """Return only requested pid-file fields; never retain the rest of the record."""
    try:
        with open(path) as fh:
            raw = json.load(fh)
        return {k: raw.get(k) for k in fields} if isinstance(raw, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


_WAIT_FIELDS = ("pid", "procStart", "sessionId", "status", "waitingFor", "statusUpdatedAt")
_NOT_PERMISSION = {"AskUserQuestion", "Agent", "Task"}
PENDING_AGENT_FILES = 32
_PENDING_TAIL_MAX = 4 << 20


def live_waits():
    """Validated pid-file waits, retaining only the known permission marker."""
    out = {}
    for fn in glob.glob(os.path.join(config.LIVE_SESSIONS_DIR, "*.json")):
        try:
            d = _pidfile(fn, _WAIT_FIELDS)
            if not d or d["status"] != "waiting":
                continue
            pid, sid, start = d["pid"], d["sessionId"], d["procStart"]
            if (type(pid) is not int or pid <= 0 or os.path.basename(fn) != str(pid) + ".json"
                    or not isinstance(sid, str) or not safe_path_component(sid)
                    or not isinstance(start, str) or not start.strip() or not _pid_alive(pid)
                    or " ".join(start.split()) != _ps_lstart(pid)):
                continue
            kind = "permission prompt" if d["waitingFor"] == "permission prompt" else "other"
            if kind == "other" and out.get(sid, {}).get("for") == "permission prompt":
                continue
            updated = d["statusUpdatedAt"]
            out[sid] = {"for": kind,
                        "since": updated / 1000 if type(updated) is int and updated > 0 else None,
                        "pid": pid}
        except Exception:
            continue
    return out


def _open_calls_raw(path, nbytes, legacy=False):
    """Open calls and proof of coverage in one bounded transcript tail."""
    calls, prompt, said = {}, None, ""
    with open(path, "rb") as fh:
        size = fh.seek(0, 2)
        fh.seek(max(0, size - nbytes))
        raw = fh.read(nbytes)
    lines = raw.splitlines(keepends=not legacy)
    covered = size <= nbytes
    if not covered and lines:
        lines = lines[1:]
    for line in lines:
        if not legacy and not line.endswith(b"\n"):
            covered = False
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            covered = False
            continue
        if not legacy and not isinstance(row, dict):
            covered = False
        if not isinstance(row, dict) or row.get("type") not in ("user", "assistant"):
            continue
        msg = row.get("message")
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        blocks = content if isinstance(content, list) else []
        stamp = row.get("timestamp")
        stamp = stamp if isinstance(stamp, str) else ""
        if row["type"] == "user":
            results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
            if results:
                for b in results:
                    tid = b.get("tool_use_id")
                    if isinstance(tid, str):
                        calls.pop(tid, None)
            elif not row.get("isMeta"):
                text = content if isinstance(content, str) else "\n".join(
                    b.get("text", "") for b in blocks if isinstance(b, dict)
                    and b.get("type") == "text" and isinstance(b.get("text"), str))
                text = text.strip()
                if text and (not text.startswith("<") or _slash_prompt(text)):
                    calls.clear()
                    prompt = _ts_epoch(stamp) or None
                    covered, said = True, ""
            continue
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                said = b["text"][:600]
            if b.get("type") != "tool_use":
                continue
            tid, tool = b.get("id"), b.get("name")
            if not isinstance(tid, str) or not tid or not isinstance(tool, str) or not tool:
                continue
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            desc = inp.get("description")
            cmd = inp.get("command") if tool == "Bash" else None
            cmd = cmd if isinstance(cmd, str) else ""
            file = inp.get("file_path") if tool in ("Read", "Edit", "Write", "NotebookEdit", "MultiEdit") else None
            calls[tid] = {"id": tid, "tool": tool, "t": stamp,
                          "desc": desc[:200] if isinstance(desc, str) else "",
                          "cmd": cmd[:300 if legacy else PENDING_CMD_MAX], "cmd_len": len(cmd), "cmd_lines": len(cmd.splitlines()),
                          "said": said if tool == "Bash" else "",
                          "file": file[:300] if isinstance(file, str) else ""}
    return {"calls": list(calls.values()), "prompt": prompt, "covered": covered, "whole": size <= nbytes}


def _open_calls(path, nbytes=96000, legacy=False):
    if legacy:
        try:
            return file_pass("claude.opencalls.legacy", path, lambda p: _open_calls_raw(p, nbytes, True))
        except (OSError, ValueError, TypeError):
            return {"calls": [], "prompt": None}

    def read_windows(p):
        window = nbytes
        while True:
            result = _open_calls_raw(p, window)
            if result["covered"] or result["whole"] or window >= _PENDING_TAIL_MAX:
                return result
            window = min(window * 4, _PENDING_TAIL_MAX)

    return file_pass("claude.opencalls.%d" % nbytes, path, read_windows)


def _pending_agent_files(path):
    """Pending-only traversal: unlike glob, an unreadable subtree is not empty."""
    base = path[:-6] if path.endswith(".jsonl") else path
    try:
        if not stat.S_ISDIR(os.lstat(base).st_mode):
            return [], False
    except FileNotFoundError:
        return [], True
    except OSError:
        return [], False
    boundary = os.path.realpath(base) + os.sep
    dirs, files, covered = [base], [], True
    while dirs:
        directory = dirs.pop()
        try:
            if not (os.path.realpath(directory) + os.sep).startswith(boundary):
                covered = False
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        dirs.append(entry.path)
                    elif entry.name.startswith("agent-") and entry.name.endswith(".jsonl"):
                        if entry.is_file(follow_symlinks=False):
                            files.append(entry.path)
                        else:
                            covered = False
        except OSError:
            covered = False
    return files, covered


def _permission_meta(path):
    try:
        with open(path[:-6] + ".meta.json", encoding="utf-8") as fh:
            meta = json.load(fh)
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _eligible_calls(candidates, prompt, wait, covered, legacy=False):
    eligible = []
    for call, label, sub in candidates:
        if call["tool"] in _NOT_PERMISSION:
            continue
        stamp = _ts_epoch(call["t"])
        if stamp and wait.get("since") and stamp > wait["since"] + 2:
            continue
        if sub and prompt and stamp and stamp < prompt:
            continue
        # Only the legacy view allowed an undated subagent call without a main prompt.
        if sub and not stamp and (prompt or not legacy):
            label = None
        eligible.append(dict(call, agent=label, sure=covered and label is not None))
    return eligible


def pending_calls(sid, path, wait):
    """Eligible permission calls, and whether coverage extends to the whole session."""
    try:
        main = _open_calls(path)
    except (OSError, ValueError, TypeError):
        main = {"calls": [], "prompt": None, "covered": False}
    prompt, covered = main["prompt"], main["covered"]
    candidates = [(c, "", False) for c in main["calls"]]
    files, enumerated = _pending_agent_files(path)
    covered = covered and enumerated
    recent = []
    for af in files:
        try:
            mtime = os.stat(af).st_mtime
        except OSError:
            mtime = None
            covered = False  # A failed stat isn't proof the file is old.
        if prompt and mtime is not None and mtime < prompt - 2:
            continue
        recent.append((mtime or 0, af))
    reads = 0
    for _, af in sorted(recent, key=lambda item: item[0], reverse=True):
        meta = _permission_meta(af)
        if meta.get("finished") is True:
            continue
        if reads == PENDING_AGENT_FILES:
            covered = False
            break
        reads += 1
        try:
            agent = _open_calls(af)
        except (OSError, ValueError, TypeError):
            covered = False
            continue
        covered = covered and agent["covered"]
        label = meta.get("description")
        label = label[:80] if isinstance(label, str) else ""
        candidates.extend((c, label, True) for c in agent["calls"])
    return _eligible_calls(candidates, prompt, wait, covered), covered


def _named_permission(calls):
    return (calls[0] if len(calls) == 1 and calls[0]["sure"] else None), len(calls)


def pending_permission(sid, path, wait, legacy=False):
    """Attribute one eligible call; the list and remote projection keep the old inventory."""
    if not legacy:
        calls, _ = pending_calls(sid, path, wait)
        return _named_permission(calls)
    try:
        main = _open_calls(path, legacy=True)
        candidates = [(c, "", False) for c in main["calls"]]
        subagents = os.path.join(os.path.dirname(path), sid, "subagents", "agent-*.jsonl")
        for af in sorted(glob.glob(subagents), key=_mtime0, reverse=True)[:32]:
            meta = _permission_meta(af)
            if meta.get("finished") is True:
                continue
            label = meta.get("description")
            label = label[:80] if isinstance(label, str) else ""
            candidates.extend((c, label, True) for c in _open_calls(af, legacy=True)["calls"])
        return _named_permission(_eligible_calls(candidates, main["prompt"], wait, True, legacy=True))
    except Exception:
        return None, 0


def live_identities(extra_pids=()):
    """Read pid-file identities and pane ttys against one validated process snapshot."""
    try:
        files = []
        for path in sorted(glob.glob(os.path.join(config.LIVE_SESSIONS_DIR, "*.json"))):
            d = _pidfile(path, _IDENTITY_FIELDS)
            if not d:
                continue
            pid = d["pid"]
            if type(pid) is not int or pid <= 0 or os.path.basename(path) != str(pid) + ".json" \
                    or not _pid_alive(pid):
                continue
            files.append(d)
        extras = {pid for pid in extra_pids if type(pid) is int and pid > 0}
        pids = extras | {d["pid"] for d in files}
        if not pids:
            return [], {}
        result = subprocess.run(["ps", "-o", "pid=,pgid=,tty=,lstart=", "-p",
                                 ",".join(str(pid) for pid in sorted(pids))],
                                capture_output=True, text=True, timeout=2,
                                env=dict(os.environ, LC_ALL="C", TZ="UTC"))
        if result.returncode != 0:
            return [], {}
        procs = {}
        for line in (result.stdout or "").splitlines():
            parts = line.split(None, 3)
            if len(parts) != 4:
                continue
            try:
                pid, pgid = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            if pid not in pids or pgid <= 0 or parts[2] in ("?", "??", "-"):
                continue
            procs[pid] = (pgid, parts[2], " ".join(parts[3].split()))
        entries = []
        for d in files:
            pid, sid, start = d["pid"], d["sessionId"], d["procStart"]
            proc = procs.get(pid)
            if not proc or not isinstance(start, str) or not start.strip() \
                    or " ".join(start.split()) != proc[2] or not isinstance(sid, str) \
                    or not safe_path_component(sid):
                continue
            entries.append({"pid": pid, "pgid": proc[0], "tty": proc[1], "sid": sid,
                            "kind": d["kind"] if isinstance(d["kind"], str) else "",
                            "parked": bool(d["parkedJobId"]), "proc_start": proc[2]})
        return entries, {pid: procs[pid][1] for pid in extras if pid in procs}
    except Exception:
        return [], {}


def running_sessions():
    """Live Claude processes from LIVE_SESSIONS_DIR/*.json: [{id,pid,version,kind,entrypoint,job,host,
    state,status_raw,cwd,title,model}]. Reads only pid/procStart/sessionId/kind/entrypoint/jobId/
    parkedJobId/version/status/cwd. An entry needs an int pid that is alive AND a procStart equal to the
    process's real start time (fail closed, like parked_job_id). Never raises."""
    out = []
    try:
        names = sorted(glob.glob(os.path.join(config.LIVE_SESSIONS_DIR, "*.json")))
    except Exception:
        return out
    for fn in names:
        try:
            d = _pidfile(fn)
            if d is None:
                continue
            pid = d["pid"]
            if type(pid) is not int or pid <= 0 or not _pid_alive(pid):
                continue
            started = d["procStart"]
            if not isinstance(started, str) or " ".join(started.split()) != _ps_lstart(pid):
                continue
            sid = d["sessionId"]
            if not isinstance(sid, str) or not sid:
                continue
            kind = d["kind"] if isinstance(d["kind"], str) else ""
            entry = d["entrypoint"] if isinstance(d["entrypoint"], str) else ""
            job = d["jobId"] or d["parkedJobId"] or ""
            job = job if isinstance(job, str) and _JOB_RE.fullmatch(job) else ""
            host = "daemon" if kind == "bg" or d["parkedJobId"] else "desktop" if entry == "claude-desktop" else "tui"
            status = d["status"] if isinstance(d["status"], str) else None
            path = find_session(sid)
            model = ""
            if path:
                try:
                    model = _session_meta(path).get("model") or ""
                except Exception:
                    model = ""
            out.append({"id": sid, "pid": pid, "procStart": " ".join(started.split()), "version": d["version"] if isinstance(d["version"], str) else "",
                        "kind": kind, "entrypoint": entry, "job": job, "host": host,
                        "state": session_state(sid, status), "status_raw": status,
                        "cwd": d["cwd"] if isinstance(d["cwd"], str) else "",
                        "title": session_label(sid), "model": model})
        except Exception:
            continue
    return out


def transcript_size(sid):
    """Byte size of a session's transcript, 0 when there is none. Never raises."""
    try:
        path = find_session(sid)
        return os.path.getsize(path) if path else 0
    except Exception:
        return 0


def user_line_has(sid, text, since=0):
    """True when a user line after byte offset `since` (last 96 KB at most) contains `text` (raw
    substring check, like _CONTINUED_MARK). Never raises."""
    try:
        path = find_session(sid)
        if not path or not isinstance(text, str) or not text:
            return False
        needle = json.dumps(text)[1:-1].encode()
        with open(path, "rb") as fh:
            size = fh.seek(0, 2)
            fh.seek(max(int(since or 0), size - 98304, 0))
            tail = fh.read()
        return any(b'"type":"user"' in ln and needle in ln for ln in tail.split(b"\n"))
    except Exception:
        return False



def turn_id(sid):
    """Newest answered real user turn's assistant uuid; None if unanswered.

    No prompt in the bounded tail returns '' even if assistant records remain;
    compact_boundary starts a fresh window. A missing transcript also returns ''.
    """
    path = find_session(sid)
    if not path:
        return ''
    result = _tail_scan(path)
    return None if result.get('turn_read_failed') else result.get('turn', '')


def first_prompt_after(sid, since):
    """First real user prompt after byte offset, or None if no complete prompt."""
    try:
        path = find_session(sid)
        if not path:
            return None
        offset = max(0, int(since))
        with open(path, 'rb') as fh:
            if offset:
                fh.seek(offset - 1)
                preceding = fh.read(1)
                if not preceding:
                    return None
            else:
                preceding = b'\n'
            data = fh.read(98304)
        if preceding != b'\n':
            nl = data.find(b'\n')
            if nl < 0:
                return None
            data = data[nl + 1:]
        for raw in data.splitlines(keepends=True):
            if not raw.endswith(b'\n'):
                return None
            try:
                record = json.loads(raw)
            except (ValueError, UnicodeError):
                return None
            if record.get('type') != 'user' or record.get('isMeta'):
                continue
            message = record.get('message')
            if not isinstance(message, dict) or message.get('role') != 'user':
                continue
            content = message.get('content')
            if isinstance(content, list):
                if any(isinstance(item, dict) and item.get('type') == 'tool_result' for item in content):
                    continue
                content = '\n'.join(item.get('text', '') for item in content
                                    if isinstance(item, dict) and item.get('type') == 'text')
            text = content.strip() if isinstance(content, str) else ''
            if text.startswith('<'):
                text = _slash_prompt(text)
            if text:
                return text
    except (OSError, TypeError, ValueError, AttributeError):
        pass
    return None


def session_label(sid):
    """A session's title for a banner: its rename, else its transcript's title, else "". Never raises."""
    try:
        t = load_titles().get(sid)
        if t:
            return str(t)
        path = find_session(sid)
        return (_session_meta(path).get("title") or "") if path else ""
    except Exception:
        return ""


def _blocked_jobs():
    """session id -> question text for LIVE Claude Code background jobs whose state.json says
    "blocked" (Needs input). Both sessionId and resumeSessionId map, as either may be the
    transcript's id. Only shorts in the live roster are read; stale blocked jobs are ignored."""
    out = {}
    for short in _live_daemon_shorts():
        if not safe_path_component(short):
            continue
        try:
            with open(os.path.join(config.JOBS_DIR, short, "state.json")) as fh:
                st = json.load(fh)
            if st.get("state") != "blocked":
                continue
            if st.get("daemonShort") not in (None, short):
                continue
            n = st.get("needs")
            if isinstance(n, dict):
                n = n.get("question")
            needs = n.strip() if isinstance(n, str) and n.strip() else "needs your input"
            for k in ("sessionId", "resumeSessionId"):
                if st.get(k):
                    out[st[k]] = needs
        except Exception:
            continue
    return out


BAND_LABEL = {"done": "Completed", "blocked": "Needs input", "working": "Working"}


def _job_fields(path):
    """Pure fn of one state.json (cached via util.file_pass): only the fields the header needs."""
    with open(path) as fh:
        st = json.load(fh)
    if not isinstance(st, dict):
        return None
    n = st.get("needs")
    if isinstance(n, dict):
        n = n.get("question")
    res = (st.get("output") or {}).get("result") if isinstance(st.get("output"), dict) else None
    s = lambda v: v.strip() if isinstance(v, str) and v.strip() else ""
    flags, settings = st.get("respawnFlags"), ""
    if isinstance(flags, list):
        try:
            candidate = flags[flags.index("--settings") + 1]
            if isinstance(candidate, str) and os.path.isabs(candidate) and candidate.endswith(".json"):
                settings = candidate
        except (ValueError, IndexError):
            pass
    moved = st.get("movedFromSessionId")
    moved = moved if isinstance(moved, str) and re.fullmatch(
        r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", moved) else ""
    return {"ids": [x for x in (st.get("sessionId"), st.get("resumeSessionId")) if isinstance(x, str) and x],
            "session_id": st.get("sessionId"), "moved_from": moved, "settings": settings,
            "state": s(st.get("state")), "tempo": s(st.get("tempo")), "detail": s(st.get("detail"))[:400],
            "needs": s(n)[:400], "result": s(res)[:400], "updated": s(st.get("updatedAt"))}


def job_settings_path(short):
    """The settings path of a validated job directory, for wrapper comparison only."""
    if not isinstance(short, str) or not _JOB_RE.fullmatch(short):
        return ""
    try:
        fields = _job_fields(os.path.join(config.JOBS_DIR, short, "state.json"))
        return fields.get("settings", "") if fields else ""
    except Exception:
        return ""


def _job_band(f):
    """Claude Code's job-list group, minus the two inputs that aren't on disk ("Ready for review"
    needs live GitHub PR checks; the live worker's busy/waiting status). Never returns "review"."""
    if f["state"] in ("done", "failed", "stopped") and f["tempo"] != "active":
        return "done"
    return "blocked" if f["tempo"] == "blocked" else "working"


def _job_shape(short, f, live):
    """The header job shape for one parsed state.json (f = _job_fields) found under dir `short`.
    A non-"done" band whose job dir isn't live loses its pill; text always stays."""
    band = _job_band(f)
    label = BAND_LABEL[band]
    if band != "done" and short not in live:
        band = label = None
    elif f["state"] in ("failed", "stopped"):
        label += " \u00b7 " + f["state"]
    return {"band": band, "label": label, "detail": f["detail"], "needs": f["needs"],
            "result": f["result"], "state": f["state"], "updated": f["updated"] or None}


def _job_hit(sid, exact=False):
    """Find the job state naming sid; exact restricts it to the job's own sessionId."""
    if not isinstance(sid, str) or not sid:
        return None
    root = config.JOBS_DIR
    hit = None

    def read(short):
        if not safe_path_component(short) or (exact and not _JOB_RE.fullmatch(short)):
            return None
        try:
            f = file_pass("claude.jobstate", os.path.join(root, short, "state.json"), _job_fields)
        except Exception:
            return None
        return f if f and (f.get("session_id") == sid if exact else sid in f["ids"]) else None

    f = read(sid[:8])
    if f:
        hit = (sid[:8], f)
    else:
        try:
            names = sorted(os.listdir(root))
        except OSError:
            names = []
        for short in names:
            if short == sid[:8]:
                continue
            f = read(short)
            if f:
                hit = (short, f)
                break
    return hit


def job_short(sid):
    hit = _job_hit(sid)
    return hit[0] if hit and re.fullmatch(r"[0-9a-f]{4,64}", hit[0]) else ""


def job_for(sid, live):
    """Return the matching job's header shape, or None."""
    hit = _job_hit(sid)
    return _job_shape(*hit, live) if hit else None


def job_index(live):
    """{session id: job shape} for EVERY job, from ONE listdir of JOBS_DIR. Same file_pass cache and
    the same precedence as job_for: the job whose dir == sid[:8] wins, else the first dir in sorted
    order whose sessionId/resumeSessionId is sid. For the session LIST, where a per-row
    job_for() miss (a full scan) would cost ~5 ms x every non-job row. Never raises."""
    root, hits = config.JOBS_DIR, {}
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return {}
    for short in names:
        if not safe_path_component(short):
            continue
        try:
            f = file_pass("claude.jobstate", os.path.join(root, short, "state.json"), _job_fields)
        except Exception:       # e.g. RecursionError on a deep-nested file must not drop every row
            continue
        for sid in (f or {}).get("ids", ()):
            if sid not in hits or sid[:8] == short:      # direct dir beats an earlier resume match
                hits[sid] = (short, f)
    return {sid: _job_shape(short, f, live) for sid, (short, f) in hits.items()}


def _session_files():
    """Every Claude transcript path, newest file-mtime first. The one glob.

    Shared by the poll (list_sessions), the paged older feed (list_mtimes) and
    the wrapper-label cache's cwds scan so they can never disagree about which
    files exist or in what order.
    """
    fs = _project_files()
    fs.sort(key=_mtime0, reverse=True)
    return fs


def list_mtimes(skip=0):
    """(sid, row mtime) for fs[skip:], in the poll's file order.

    The row mtime is _mtime_bg_n (it folds in background-agent activity), the
    same value list_sessions() puts on the row -- so the paged feed sorts on
    the number the row actually carries, not the file-mtime ordering key.
    """
    return [(os.path.basename(f)[:-6], _mtime_bg_n(f)[0])
            for f in _session_files()[skip:]]


def last_fs_count():
    """Transcript count from the most recent list_sessions() call (0 before one)."""
    return _LAST_FS_COUNT


def list_sessions(limit=DEFAULT_LIST_LIMIT, skip=0, only=None):
    global _LAST_FS_COUNT
    fs = _session_files()
    _LAST_FS_COUNT = len(fs)
    if only is None:
        if limit is None:
            limit = DEFAULT_LIST_LIMIT
        selected = fs[skip:skip + max(0, limit)] if limit > 0 else []
    else:
        # Paged older feed: locate only the requested ids, skipping non-matches
        # before any per-row work; stop as soon as every id is found.
        wanted = set(only)
        selected = []
        for f in fs[skip:]:
            if not wanted:
                break
            sid = os.path.basename(f)[:-6]
            if sid in wanted:
                selected.append(f)
                wanted.discard(sid)
    titles = load_titles()
    blocked = _blocked_jobs()
    waits = live_waits()
    jobs = job_index(_live_daemon_shorts())
    metas = {f: _session_meta(f) for f in fs}   # cached; cheap on repeat
    # candidate orchestrators per project dir, over ALL sessions (not just the top-N shown) so the
    # sidebar nesting and each session's agent_sessions panel attribute from the identical set.
    humans_by_dir = {}
    for f in fs:
        sm = metas[f]
        if sm["source"] != "sdk-cli":
            humans_by_dir.setdefault(os.path.dirname(f), []).append((os.path.basename(f)[:-6], sm["first"]))
    # ponytail: ceiling = the same-dir _pick_parent heuristic; costs one _pick_parent per sdk-cli file
    # per list call (over ALL fs, so a child outside the `limit` window still counts for its parent).
    parent_of, child_keys = {}, {}
    for f in fs:
        sm = metas[f]
        if sm["source"] != "sdk-cli":
            continue
        cands = humans_by_dir.get(os.path.dirname(f))   # a repo-root orchestrator's file lives here too
        p = _pick_parent(sm["first"], cands) if cands else ""
        parent_of[f] = p
        if p:
            child_keys.setdefault((os.path.dirname(f), p), set()).add(_child_key(os.path.basename(f)[:-6], sm))
    out = []
    # Budget for _fill_pr() below: wall-clock, not a file count, so a run of small transcripts
    # drains more of the pending backlog in one poll while a few p95-sized (~28ms) ones still
    # bail out in time — any left over just retry next poll (see _pr_pending in _session_meta).
    pr_deadline = time.time() + _PR_SCAN_BUDGET_SECS
    for f in selected:
        sm = metas[f]
        sid = os.path.basename(f)[:-6]
        gkey, glabel = _agent_group(sm["cwd"], sm["source"])
        parent = parent_of.get(f, "")
        mt, bg, agent_files_n = _mtime_bg_n(f)
        # Only a session both ENDED and still inside LIVE_WINDOW can ever render as a Landed
        # tile (ext_cr_board.js's sessionState()) — an idle session's PR data would never be
        # shown, so it's left pending indefinitely rather than spending a scan on it. Bounded
        # by pr_deadline so a batch of sessions finishing together can't stall this poll.
        if sm.get("_pr_pending") and (time.time() - mt) < config.LIVE_WINDOW and time.time() < pr_deadline:
            _fill_pr(sm, f)
        # load_tasks() is a listdir + a handful of small JSON reads under ~/.claude/tasks/<sid>/
        # (0 cost via a single failed listdir for the many sessions with no task store at all;
        # measured ~5 files/session, ~170 total across this machine's whole history) — cheap
        # enough for every /api/list poll, unlike a full parse_session() re-read of the jsonl.
        # Sessions that predate the task store (still in-transcript TodoWrite-only) get 0/0/None
        # here: that would need a full transcript parse to recover, which the list path must not do.
        todo_total, todo_done, todo_current, todo_current_index = todo_summary(load_tasks(sid))
        # now_line: a short "what is it doing right now" phrase for the board tile — LIVE
        # sessions only; everything else gets "" for free, no extra file access. Priority
        # mirrors overview.py's build_overview (running agents > in-progress todo > latest
        # narration), computed entirely off data this poll already loaded: `bg` (the same
        # _mtime_and_bg call above), `todo_current` (the same load_tasks() call above), and
        # sm["waiting"]/sm["last_text"] (the same bounded tail read _session_meta already
        # did for waiting/ended — see _tail_scan). Unlike build_overview, a running
        # background agent here can't afford its `lead` detail (that needs a full
        # parse_agents() scan of the agent transcripts — the expensive read this field must
        # not trigger), so it's just a count.
        #
        # BUG FIX: the `bg` branch used to sit BEHIND `not sm["ended"]` in the outer gate,
        # making it unreachable for exactly the sessions it exists to describe. `ended` is
        # computed by _tail_scan from the MAIN transcript alone (see _tail_scan's own
        # docstring) — it says nothing about background agents. `mt` (this session's
        # liveness mtime, from _mtime_and_bg just above) DOES fold in background-agent
        # activity, so a session whose foreground turn already closed with assistant text
        # (ended=True) can still be live (mt fresh) with agents actively running (bg>0).
        # That combination made the outer gate's `not sm["ended"]` false, so `bg` was never
        # even inspected — measured in production as `now_line: ''` on a session with
        # `bg: 3`. Only the `bg` check itself now sits outside the `not ended` guard; the
        # waiting/todo/last-text branches stay gated on `not ended` exactly as before (a
        # session with running background agents but no fresh foreground turn should say
        # what its agents are doing, not resurface a stale waiting/todo/narration line from
        # before its foreground turn closed).
        # shells_running rides the SAME bounded tail read as waiting/ended/bg above (see
        # _tail_scan's docstring) -- a background shell still going is surfaced the same
        # way a background agent already is (owner ruling: "those need to behave in the
        # similar fashion like the agents"), both in now_line just below and in the shared
        # list dict every provider carries (registry.py's all_sessions() setdefaults it to
        # 0 for any provider, like Auggie, with no shell concept).
        shells_running = sm.get("shells_running", 0)
        now_line = ""
        if (time.time() - mt) < config.LIVE_WINDOW:
            if not sm["ended"] and sm["waiting"]:
                now_line = "⧖ waiting for your answer"
            elif bg and shells_running:
                now_line = "⚙ %d background agent%s · %d shell%s" % (
                    bg, "" if bg == 1 else "s", shells_running, "" if shells_running == 1 else "s")
            elif bg:
                now_line = "⚙ %d background agent%s" % (bg, "" if bg == 1 else "s")
            elif shells_running:
                now_line = "⚙ %d background shell%s" % (shells_running, "" if shells_running == 1 else "s")
            elif not sm["ended"] and todo_current:
                now_line = "▶ " + now_phrase(todo_current)
            elif not sm["ended"] and sm.get("last_text"):
                now_line = now_phrase(sm["last_text"])
        job_waiting = sid in blocked
        wait = waits.get(sid)
        needs = ""
        if wait and wait["for"] == "permission prompt":
            call, _ = pending_permission(sid, f, wait, True)
            needs = "permission: " + now_phrase(call["desc"] or call["cmd"][:300] or call["tool"]) if call else "permission prompt"
            now_line = "⧖ " + needs
        if job_waiting:     # blocked job's question takes precedence
            needs = now_phrase(blocked[sid])
            now_line = "⧖ " + needs
        out.append({
            "id": sid,
            "project": os.path.basename(sm["cwd"]) if sm["cwd"] else os.path.basename(os.path.dirname(f)),
            "cwd": sm["cwd"],
            "title": titles.get(sid) or sm["title"],
            "prompt": sm["prompt"],
            "source": sm["source"],
            "agent": _is_bg_agent(sm),               # background-agent session -> 🤖
            "group": gkey, "groupLabel": glabel,     # fallback bucket (repo/sandbox) for orphan agents
            "parentId": parent,                      # the originating session it nests under; "" -> bucket
            "bg": bg,                                # in-transcript background agents live now -> 🤖 sidebar badge
            # ALL in-transcript agent files (live or not) -> the agent-map entry on board/rail. Distinct
            # from the heartbeat's `agents_n`; SDK-only child sessions have no agent files, so no button.
            "agent_files_n": agent_files_n,
            "agent_sessions_n": len(child_keys.get((os.path.dirname(f), sid), ())),   # distinct SDK child sessions (re-runs collapsed)
            "shells_running": shells_running,        # background shell(s) still going -> same treatment as bg
            "waiting": sm["waiting"] or job_waiting or bool(wait),  # unanswered question or validated live wait
            "ended": sm["ended"],                    # last turn was the assistant finishing -> ✅ completed
            "turn_end": sm.get("turn_end") or (_mtime0(f) if sm["ended"] else None),
            "turn_end_is_mtime": not bool(sm.get("turn_end")),
            "mtime": mt,  # counts background-agent activity too
            "todo_total": todo_total, "todo_done": todo_done, "todo_current": todo_current,
            "todo_current_index": todo_current_index,
            # the ONE representative PR this session created (util.pr_summary) — None/""
            # while unresolved (_pr_pending) or genuinely absent; a board tile only ever
            # wants "PR number if any", never the broader referenced-or-narrated set the
            # detail dict's `prs` field carries (see pr_worked).
            "pr_num": sm.get("pr_num"), "pr_url": sm.get("pr_url"),
            "pr_repo": sm.get("pr_repo"), "pr_state": sm.get("pr_state") or "",
            # short "what's happening now" phrase for the board tile — "" unless LIVE (see above)
            "now_line": now_line,
            # the blocked job's question (same phrase as the "⧖" now_line), "" for any other
            # session -- the awaiting board tile shows it in place of the first prompt.
            "needs": needs,
            # current model id (e.g. "claude-opus-5") off the same bounded tail read —
            # unconditional, not gated on liveness: "" only when the tail truly has no signal.
            "model": sm.get("model") or "",
            # board "failing" tile signal (ext_cr_board.js's sessionState()) — the failing
            # Bash command's name, off the SAME bounded tail read as waiting/ended/model
            # above (zero extra I/O); honestly None when nothing failed, never omitted.
            "fail_cmd": sm.get("fail_cmd"),
            "job": jobs.get(sid),                    # header job shape or None (seam -> headline, then dropped)
            "last_text": sm.get("last_text") or "",  # newest tail narration (same cached tail read)
            # Plan view (plan §3.2): the list-row plan status inputs, all off the same
            # bounded tail read -- newest typed reply, tail start, newest non-plan write.
            "last_reply_at": sm.get("last_reply"),
            "tail_first_at": sm.get("tail_first"),
            "last_edit_at": sm.get("last_edit"),
        })
    return out


def _searchable_texts(o):
    """Yield (text, is_user_query) for the *real* content of a session line —
    user prompts, assistant replies, and tool inputs. Excludes system reminders,
    command wrappers, attachments, and tool output — the injected boilerplate
    (skill/tool lists) that otherwise made common words match nearly every session."""
    if o.get("type") in _BLOB_TYPES:
        return
    report = _agent_report(o)
    if report:
        aid, _, _, text, via, _, desc = report
        if (via != "notification" or (aid and desc)) and isinstance(text, str) and text.strip() and not _HANDBACK_POINTER_RE.search(text):
            yield (text, False)
        return
    r = o.get("toolUseResult")
    result = _agent_result_report(r) if o.get("type") == "user" and isinstance(r, dict) and r.get("agentId") else ""
    if result:
        yield (result, False)
        return
    q = _queued_prompt(o)
    if q:
        if not q.startswith("<") and not q.startswith("Caveat:"):
            yield (q, True)
        return
    m = o.get("message")
    if not isinstance(m, dict):
        return
    role = m.get("role")
    is_assistant = o.get("type") == "assistant"   # reliable regardless of message.role
    c = m.get("content")
    if isinstance(c, str):
        s = c.lstrip()
        if role == "user" and not s.startswith("<") and not s.startswith("Caveat:"):
            yield (c, True)
    elif isinstance(c, list):
        for b in c:
            if not isinstance(b, dict):
                continue
            ty = b.get("type")
            if ty == "text":
                txt = b.get("text") or ""
                # only the assistant's own replies — a user-role list carries injected
                # skill/tool/attachment text, not conversation (would pollute search).
                if is_assistant and not txt.lstrip().startswith("<"):
                    yield (txt, False)
            elif ty == "tool_use":
                inp = b.get("input") or {}
                for k in ("command", "file_path", "notebook_path", "pattern",
                          "path", "url", "query", "prompt", "description"):
                    v = inp.get(k)
                    if isinstance(v, str):
                        yield (v, False)


def _match_terms(data, needles):
    """Count real-content matches for each needle in one pass over a session; return
    [(count, best_snippet, hit_in_user_query)] in needle order. A line counts for a
    needle only when both its raw text and one of its searchable texts hold it, so
    boilerplate-only files score 0."""
    counts = [0] * len(needles)
    user_snips, any_snips = [None] * len(needles), [None] * len(needles)
    for line in data.splitlines():
        ll = line.lower()
        hit = [i for i, n in enumerate(needles) if n in ll]
        if not hit:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict):     # not a transcript record; the index skips it too
            continue
        for text, is_user in _searchable_texts(o):
            tl = text.lower()
            for i in hit:
                n = needles[i]
                c = tl.count(n)
                if not c:
                    continue
                counts[i] += c
                if is_user and user_snips[i] is None:
                    user_snips[i] = _window(text, n)
                elif any_snips[i] is None:
                    any_snips[i] = _window(text, n)
    return [(c, u or a or "", u is not None) for c, u, a in zip(counts, user_snips, any_snips)]


def _match_content(data, ql):
    """_match_terms for a single needle."""
    return _match_terms(data, [ql])[0]


def _planned_bytes(path, rp):
    """The bytes of rp's lines plus everything from rp.tail_from to EOF, in file order.
    ValueError when the file is not the one the plan describes."""
    fd = os.open(path, os.O_RDONLY)
    try:
        st = os.fstat(fd)               # the open file, not the path: it may have been replaced
        if (st.st_ino != rp.ino or st.st_size < max(rp.size, rp.tail_from)
                or (st.st_size == rp.size and st.st_mtime_ns != rp.mtime_ns)):
            raise ValueError("file replaced, truncated or rewritten")   # larger is an append: read the tail
        runs, end = [], None            # adjacent lines share one read: (start, [line length, …])
        for pos, length in rp.lines:
            if pos != end:
                runs.append((pos, []))
            runs[-1][1].append(length)
            end = pos + length
        runs.append((rp.tail_from, None))
        parts = []
        for start, lengths in runs:
            size = st.st_size - start if lengths is None else sum(lengths)
            lead = 1 if start else 0    # also read the byte before: it must end the previous line
            data = os.pread(fd, size + lead, start - lead)
            if len(data) != size + lead or (lead and data[:1] != b"\n"):
                raise ValueError("position off a line boundary")
            data = data[lead:]
            at = 0
            for length in lengths or ():
                if data.find(b"\n", at) != at + length - 1:
                    raise ValueError("position off a line boundary")
                at += length
            parts.append(data)
        return b"".join(parts)
    finally:
        os.close(fd)


def _search_data(path, rp):
    """The text search scores: the whole file, or with a read plan only the indexed lines
    that hold a query term plus the unindexed tail. Any doubt about the plan reads it all."""
    if rp is not None:
        try:
            return _planned_bytes(path, rp).decode("utf-8", errors="ignore")
        except (OSError, ValueError) as exc:
            print("search: position guard failed sid=%s (%s)" % (os.path.basename(path)[:8], type(exc).__name__), file=sys.stderr)
    with open(path, encoding="utf-8", errors="ignore") as fh:
        return fh.read()


def search_sessions(q, limit=500):
    """Search sessions for q (case-insensitive) in real conversation content —
    user prompts, replies, tool inputs — not the injected skill/tool boilerplate.
    Newest-first with a snippet, match count, and whether it hit a user prompt."""
    ql = q.lower().strip()
    if not ql:
        return []
    terms = ql.split()                       # keyword search: every word must be present
    titles = load_titles()
    fs = _project_files()
    fs.sort(key=_mtime0, reverse=True)
    counts = Counter(os.path.basename(f) for f in fs)
    def with_duplicates(paths, cap):
        return [f for i, f in enumerate(paths) if i < cap or counts[os.path.basename(f)] > 1]
    ix = sys.modules.get('bob.tindex')
    plan = ix.plan('', terms) if ix else None
    candidates, reads = plan if plan else (None, {})
    if candidates is None:
        if ix:
            ix.note_search(False)
        fs = with_duplicates(fs, limit)
    else:
        selected = []
        for f in fs:
            sid = os.path.basename(f)[:-6]
            if sid in candidates:
                selected.append(f)
            else:
                title = titles.get(sid) or _session_meta(f).get('title') or ''
                if all(t in title.lower() for t in terms):
                    selected.append(f)
        ix.note_search(True, len(selected) > 2000)
        fs = with_duplicates(selected, 2000)
    out = []
    for f in fs:
        sid = os.path.basename(f)[:-6]
        try:
            data = _search_data(f, reads.get(sid))
        except OSError:
            continue
        dl = data.lower()
        sm = _session_meta(f)
        title = titles.get(sid) or sm["title"]
        tl = (title or "").lower()
        title_match = all(t in tl for t in terms)          # all words in the title
        if not title_match and not all(t in dl for t in terms):  # fast reject
            continue
        # count matches per word in *real* content (excludes boilerplate); require all words
        phrase = ql in dl                                  # exact phrase present -> nicer snippet
        scored = _match_terms(data, terms + ([ql] if phrase and len(terms) > 1 else []))
        per = scored[:len(terms)]
        real_all = all(c > 0 for c, _, _ in per)
        if not real_all and not title_match:
            continue
        count = sum(c for c, _, _ in per)
        in_query = any(iq for _, _, iq in per)
        snippet = next((s for _, s, _ in per if s), "")
        if phrase:
            _, ph_snip, ph_iq = scored[-1]                 # one word: the phrase is that word
            snippet = ph_snip or snippet
            in_query = in_query or ph_iq
        out.append({
            "id": sid,
            "project": os.path.basename(sm["cwd"]) if sm["cwd"] else os.path.basename(os.path.dirname(f)),
            "title": title,
            "agent": _is_bg_agent(sm),               # 🤖 marker in search results too
            "matches": count,
            "snippet": snippet,
            "inQuery": in_query,
            "titleMatch": title_match,
            "mtime": _mtime0(f),
        })
    # rank: title matches first, then hits in the user's own prompt, then the rest
    # (stable sort preserves the newest-first order within each group)
    out.sort(key=lambda r: (not r["titleMatch"], not r["inQuery"]))
    return out


def _agent_files(path):
    # background agents (Task/Workflow) write to <session-id>/**/agent-*.jsonl
    base = path[:-6] if path.endswith(".jsonl") else path
    return glob.glob(os.path.join(base, "**", "agent-*.jsonl"), recursive=True)


_AGENT_MSG_TOOLS = {"SubagentHandback": "handback", "SendMessage": "send"}
_HANDBACK_POINTER_RE = re.compile(r"report was delivered to you as a message from", re.I)
_TOOL_LABEL_KEYS = ("description", "command", "file_path", "notebook_path", "pattern",
                    "url", "query", "subject", "skill", "prompt")


def _tool_label(name, inp):
    inp = inp if isinstance(inp, dict) else {}
    detail = next((inp[k].strip() for k in _TOOL_LABEL_KEYS
                   if isinstance(inp.get(k), str) and inp[k].strip()), "")
    return _first_line(name + (" · " + detail if detail else ""), 160)


def _agent_blocks(o, tool_id=None):
    """Assistant blocks only: exclude prompts, tool results and request replays."""
    if not isinstance(o, dict) or o.get("type") != "assistant":
        return
    msg = o.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict) or (tool_id is not None and block.get("id") != tool_id):
            continue
        kind, text = block.get("type"), block.get("text")
        if kind == "text" and isinstance(text, str) and text.strip() and not text.lstrip().startswith("<"):
            yield o.get("timestamp"), "text", text.strip()
        elif kind == "tool_use":
            name, inp = block.get("name"), block.get("input")
            inp = inp if isinstance(inp, dict) else {}
            if isinstance(name, str) and name in _AGENT_MSG_TOOLS:
                text = inp.get("message")
                if isinstance(text, str) and text.strip():
                    yield o.get("timestamp"), _AGENT_MSG_TOOLS[name], text.strip()
            elif isinstance(name, str) and name:
                yield o.get("timestamp"), "tool", (name, inp)


def _agent_report(o):
    """Extract a delivered peer hand-back or task notification, never a replay."""
    if not isinstance(o, dict) or o.get("type") in _BLOB_TYPES:
        return None
    attachment = o.get("attachment") if o.get("type") == "attachment" else None
    if isinstance(attachment, dict) and attachment.get("type") == "queued_command":
        origin = attachment.get("origin")
        content = attachment.get("prompt") if attachment.get("commandMode") == "task-notification" else None
        ts = o.get("timestamp") or attachment.get("timestamp")
    elif o.get("type") == "user":
        origin = o.get("origin")
        msg = o.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        ts = o.get("timestamp")
    else:
        return None
    if isinstance(origin, dict) and origin.get("kind") == "peer" and origin.get("handback"):
        aid = origin.get("senderTaskId") or origin.get("from") or ""
        report = origin.get("handbackReportText")
        if not isinstance(report, str) or not report.strip():
            body = origin.get("body")
            report = re.sub(r"^\s*\[Subagent hand-back\][^\n]*\n?", "", body).strip() if isinstance(body, str) else ""
        return (aid, origin.get("name"), origin.get("handbackToolUseId"), report, "handback", ts, "")
    if isinstance(content, str) and content.lstrip().startswith("<task-notification>"):
        def tag(name):
            match = re.search(r"<" + name + r">(.*?)</" + name + r">", content, re.S)
            return match.group(1).strip() if match else ""
        match = re.match(r'Agent "([^"]+)"', tag("summary"))
        return (tag("task-id"), "", tag("tool-use-id"), tag("result"), "notification", ts,
                match.group(1) if match else "")
    return None


def _agent_report_key(aid, text):
    # The harness may wrap (and neutralize tags in) the same delivered report.
    prefix = "[harness: subagent output matched instruction-shaped pattern(s):"
    if text.startswith(prefix) and "\n\n" in text:
        text = text.split("\n\n", 1)[1].replace("<\\", "<")
    return (aid, text.strip())


def _agent_result_report(result):
    """Extract completed agent result text; never index a pointer or other tool output."""
    if not isinstance(result, dict) or result.get("status") != "completed":
        return ""
    report = result.get("handbackReport")
    if isinstance(report, dict):
        report = report.get("text")
    if not isinstance(report, str) or not report.strip():
        blocks = result.get("content")
        report = "\n\n".join(x.get("text", "") for x in blocks if isinstance(x, dict)
                            and x.get("type") == "text" and isinstance(x.get("text"), str)) if isinstance(blocks, list) else ""
    return report if report.strip() and not _HANDBACK_POINTER_RE.search(report) else ""


def _queued_prompt(o):
    """Text of a prompt the user typed while Claude was busy, or "". Claude Code logs it as
    {"type":"attachment","attachment":{"type":"queued_command","commandMode":"prompt",
    "origin":{"kind":"human"},"prompt":str|[blocks]}} with NO `message` key. Task-notification
    and peer (subagent/cross-session) queued commands are not user prompts."""
    a = o.get("attachment") if o.get("type") == "attachment" else None
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") != "prompt":
        return ""
    if (a.get("origin") or {}).get("kind", "human") != "human":   # missing origin = older CLI, treated as human
        return ""
    p = a.get("prompt")
    if isinstance(p, list):
        p = "\n".join(b.get("text", "") for b in p if isinstance(b, dict) and b.get("type") == "text")
    return p.strip() if isinstance(p, str) else ""


def _prompt_kept(s):
    """The one prompt filter shared by both prompt branches of _transcript_pass."""
    return bool(s) and not s.startswith("<") and not s.startswith("Caveat:") \
        and not s.startswith("[Request interrupted")


_CMD_NAME_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
_CMD_ARGS_RE = re.compile(r"<command-args>\s*(.*?)\s*</command-args>", re.S)

def _slash_prompt(s):
    """A slash-command invocation is logged as a `<command-name>/foo</command-name> …
    <command-args>bar</command-args>` wrapper string. Render it back to the `/foo bar` the
    user actually typed so it shows as a prompt — the alternative (drop everything starting
    with `<`) silently swallowed every slash command. Non-command `<...>` noise
    (task-notification, system-reminder) has no <command-name> and returns ""."""
    m = _CMD_NAME_RE.search(s)
    if not m:
        return ""
    name = m.group(1).strip()
    a = _CMD_ARGS_RE.search(s)
    args = a.group(1).strip() if a else ""
    return (name + (" " + args if args else "")).strip()


def _active_mtime(path):
    """Newest activity across the main file AND any background-agent files —
    this is what tells us a session is live even when only sub-agents are working."""
    m = 0.0
    try:
        m = os.path.getmtime(path)
    except OSError:
        pass
    for af in _agent_files(path):
        try:
            m = max(m, os.path.getmtime(af))
        except OSError:
            pass
    return m


def session_last_active(sid):
    """Newest write across the session's transcript and its agent files (= the list's mtime), or 0.0."""
    try:
        path = find_session(sid)
        return _active_mtime(path) if path else 0.0
    except Exception:
        return 0.0


def _mtime_bg_n(path):
    """(_active_mtime, # background-agent files live right now, # agent files in all). One
    glob+stat pass so the sidebar can badge a session with running in-transcript agents — those
    spawn no separate agent session, so parentId nesting never surfaces them — and the board/rail
    can offer the agent map when there is anything to map."""
    m = os.path.getmtime(path) if os.path.exists(path) else 0.0
    now, bg, n = time.time(), 0, 0
    for af in _agent_files(path):
        try:
            amt = os.path.getmtime(af)
        except OSError:
            continue
        n += 1
        m = max(m, amt)
        if now - amt < config.LIVE_WINDOW:
            bg += 1
    return m, bg, n


def _mtime_and_bg(path):
    """(_active_mtime, # background-agent files live right now) -- the 2-tuple view of _mtime_bg_n."""
    m, bg, _n = _mtime_bg_n(path)
    return m, bg


def _ctx_occupancy(u):
    """Context a turn carries: input + cache-creation + cache-read off one usage block (each
    `or 0` -- a null is not a number). The ONE definition, shared by the root session's
    context.current and each agent's ctx_tok so the two can't drift."""
    return ((u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
            + (u.get("cache_read_input_tokens") or 0))


def _hb_usage(u):
    """(out, fresh, cache) off one usage block; `or 0` on every field (a null is not a number)."""
    return (u.get("output_tokens") or 0,
            (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
            u.get("cache_read_input_tokens") or 0)


def _hb_agent_line(hb, aid, o, m, c, seen_mid, use_t):
    """Feed one agent-transcript line into the heartbeat accumulators (who=aid)."""
    u = m.get("usage")
    mid = m.get("id")
    ep = None
    if u and not (mid and mid in seen_mid):
        if mid:
            seen_mid.add(mid)
        ep = _ts_epoch(o.get("timestamp"))
        hb["turns"].append((ep, real_model(m.get("model")) or "") + _hb_usage(u) + (aid,))
    if isinstance(c, list):
        for b in c:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "tool_use" and b.get("name"):
                if ep is None:
                    ep = _ts_epoch(o.get("timestamp"))
                hb["calls"].append((ep, b["name"], aid))
                use_t[b.get("id")] = (b["name"], ep)
            elif bt == "tool_result" and b.get("tool_use_id") in use_t:
                nm, e0 = use_t.pop(b["tool_use_id"])
                if ep is None:
                    ep = _ts_epoch(o.get("timestamp"))
                if e0 > 0 and ep > 0:
                    hb["iv"].setdefault(nm, []).append((e0, ep))


_AGENT_CACHE = {}              # agent-file path -> (key, entry); entries are treated as FROZEN
_AGENT_CACHE_LOCK = threading.Lock()   # ThreadingHTTPServer: guards get/set/evict ONLY, never a parse
_AGENT_CACHE_MAX = 2000


def _agent_cache_on():
    """Late-bound kill-switch: BOB_NO_AGENT_CACHE=1 re-parses every agent file every call."""
    return not config.env("NO_AGENT_CACHE")


def _cost_acc(cost_last):
    """{message.id: (model, speed, usage)} -> a cost acc (util.cost_add), last usage per id."""
    acc = {}
    for m_, sp_, u_ in cost_last.values():
        cost_add(acc, m_, u_, sp_)
    return acc


def _agent_file_lines(fh):
    """Yield seekable line offsets without caching transcript message bodies."""
    while True:
        offset = fh.tell()
        line = fh.readline()
        if not line:
            return
        yield offset, line


def _agent_file_pass(af, mt):
    """One agent transcript -> a self-contained entry holding ONLY that file's data (never
    anything cross-file or time-derived), so it can be cached by (mtime, size, sidecar mtime)
    and merged later. Heartbeat parts are ALWAYS collected (a caller with no `hb` still warms
    the cache for the one that has it). Returns None if the file can't be read."""
    task = last_text = ""
    doing, n_msgs = None, 0
    model = ""    # this agent's own current model -- may differ from its parent's (own separate transcript)
    last_ts = None
    tools = 0
    art_ids = set()   # tool_use_ids of artifact-publish MCP calls in THIS agent
    pr_ids = set()    # tool_use_ids of `gh pr create`/MCP-create in THIS agent → its result URL = created
    aid = os.path.basename(af)[6:-6]
    seen_mid, use_t = set(), {}       # heartbeat: per-file usage dedup + tool_use id -> (name, epoch)
    cost_last = {}                    # message.id -> (model, speed, usage): LAST line wins (cost)
    mix = usage_mix_new()
    hbl = {"turns": [], "calls": [], "iv": {}, "labels": {}}
    files, prs, pst, spawned = {}, {}, {}, {}
    arts = {}
    plan_events = []   # plan writes in THIS agent transcript (plan view)
    plan_errs = set()  # tool_use ids whose tool_result errored: those writes never landed
    deliveries, handbacks, successful = [], {}, set()
    segs, seg_start, last_msg_ep = [], None, 0.0
    first_ts = stop_ts = None
    n_stop, stop_after, ctx_tok, ctx_peak = 0, False, None, None
    bg = _bg_acc()
    try:
        with open(af, encoding="utf-8") as fh:
            for offset, line in _agent_file_lines(fh):
                try:
                    o = json.loads(line)
                except ValueError:
                    o = None
                _bg_line(bg, line, o)       # this file's background shells / completions / stops
                if not isinstance(o, dict) or o.get("type") in _BLOB_TYPES:
                    continue
                if _agent_report(o):
                    deliveries.append(offset)
                for bt, kind, value in _agent_blocks(o):
                    if kind == "tool":
                        label = _tool_label(*value)
                    else:
                        n_msgs += 1
                        last_text = value
                        label = _first_line(value, 160)
                    doing = {"t": bt, "kind": kind, "label": label}
                if o.get("timestamp"):
                    last_ts = o["timestamp"]
                att = o.get("attachment")
                if isinstance(att, dict) and att.get("hookEvent") == "SubagentStop":
                    # the user's own hook rows: no `message` key, timestamps can be out of order, so
                    # "ended" is FILE ORDER (a stop group after the last message), never a time compare.
                    n_stop += 1
                    stop_after = True
                    stop_ts = o.get("timestamp") or last_ts
                    if seg_start is not None:
                        segs.append((seg_start, max(_ts_epoch(stop_ts) or last_msg_ep, seg_start)))
                        seg_start = None
                    continue
                m = o.get("message")
                if not isinstance(m, dict):
                    continue
                stop_after = False
                mts = o.get("timestamp")
                if mts and first_ts is None:
                    first_ts = mts
                ep = _ts_epoch(mts) if mts else 0.0
                if ep > 0:
                    last_msg_ep = ep
                    if seg_start is None:
                        seg_start = ep
                if m.get("usage"):
                    ctx_tok = _ctx_occupancy(m["usage"])
                    ctx_peak = ctx_tok if ctx_peak is None else max(ctx_peak, ctx_tok)
                    cost_last[m.get("id") or ("_%d" % len(cost_last))] = (m.get("model"), m["usage"].get("speed"), m["usage"])
                mv = real_model(m.get("model"))   # same "latest wins, skip the synthetic sentinel" rule as _tail_scan
                if mv:
                    model = mv
                c = m.get("content")
                if m.get("usage") and not (m.get("id") and m["id"] in seen_mid):
                    usage_mix_add(mix, m["usage"])
                _hb_agent_line(hbl, aid, o, m, c, seen_mid, use_t)
                if not task and m.get("role") == "user" and isinstance(c, str):
                    s = " ".join(c.split())
                    if s and not s.startswith("<"):
                        task = s[:160]
                if isinstance(c, list):
                    for b in c:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "tool_use":
                            tools += 1
                            nm = b.get("name")
                            if o.get("type") == "assistant" and nm == "SubagentHandback" and b.get("id"):
                                inp = b.get("input")
                                text = inp.get("message") if isinstance(inp, dict) else None
                                if isinstance(text, str) and text.strip():
                                    handbacks[b["id"]] = offset
                            if nm in ("Agent", "Task") and b.get("id"):
                                spawned[b["id"]] = aid        # a child's sidecar toolUseId points here
                            if nm == "Write" or nm in EDIT_TOOLS:   # agents write files too
                                finp = b.get("input") or {}
                                fp = finp.get("file_path") or finp.get("notebook_path")
                                if fp and isinstance(fp, str):
                                    fe = files.setdefault(
                                        fp, {"path": fp, "ops": 0, "created": False, "agent": True})
                                    fe["ops"] += 1
                                    if last_ts:
                                        fe["last"] = last_ts
                                    if nm == "Write":
                                        fe["created"] = True
                                pev = plans.plan_event(
                                    "Write" if nm == "Write" else
                                    "MultiEdit" if nm == "MultiEdit" else
                                    "Edit" if nm == "Edit" else "NotebookEdit",
                                    finp, last_ts, by="agent", agent=aid, cwd=o.get("cwd"))
                                if pev:
                                    pev["id"] = b.get("id")
                                    plan_events.append(pev)
                            elif nm == "Bash":                      # agents open PRs too
                                ac = (b.get("input") or {}).get("command", "")
                                pev = plans.plan_event("Bash", {"command": ac}, last_ts,
                                                       by="agent", agent=aid, cwd=o.get("cwd"))
                                if pev:
                                    pev["id"] = b.get("id")
                                    plan_events.append(pev)
                                if PR_CREATE_RE.search(ac):
                                    pr_ids.add(b.get("id"))
                                collect_prs(prs, ac, last_ts)
                                note_pr_states(pst, ac)
                            elif nm and "create_pull_request" in nm:   # GitHub MCP create in a subagent
                                pr_ids.add(b.get("id"))
                            elif nm and ART_TOOL_RE.match(nm):
                                art_ids.add(b.get("id"))
                            elif nm and "merge_pull_request" in nm:
                                pn = (b.get("input") or {}).get("pullNumber") or (b.get("input") or {}).get("pull_number")
                                if pn:
                                    pst[str(pn)] = "merged"
                        elif b.get("type") == "tool_result":         # a `gh pr create` result carries the new URL
                            if b.get("is_error"):
                                plan_errs.add(b.get("tool_use_id"))
                            cc = b.get("content")
                            if o.get("type") == "user" and b.get("tool_use_id") in handbacks and not b.get("is_error"):
                                payload = cc if isinstance(cc, str) else "".join(
                                    x.get("text", "") for x in cc if isinstance(x, dict) and isinstance(x.get("text"), str)
                                ) if isinstance(cc, list) else ""
                                try:
                                    outcome = json.loads(payload)
                                except (ValueError, TypeError):
                                    outcome = None
                                if isinstance(outcome, dict) and outcome.get("success") is True:
                                    successful.add(b["tool_use_id"])
                            rtext = cc if isinstance(cc, str) else (json.dumps(cc) if cc else "")
                            if b.get("tool_use_id") in art_ids and not b.get("is_error"):
                                collect_artifacts(arts, cc, last_ts)
                            collect_prs(prs, rtext, last_ts, b.get("tool_use_id") in pr_ids)
                            note_pr_states(pst, rtext)
    except OSError:
        return None
    try:
        with open(af[:-6] + ".meta.json", encoding="utf-8") as fh:
            sc = json.load(fh)
    except (OSError, ValueError):
        sc = {}
    if not isinstance(sc, dict):
        sc = {}
    s_str = lambda k: sc.get(k) if isinstance(sc.get(k), str) else ""
    wf = next((p for p in af.split(os.sep) if p.startswith("wf_")), "")
    hbl["labels"][aid] = (" ".join(task.split())[:60] or "agent " + aid[:7], model)
    sd = sc.get("spawnDepth")
    bg.pop("_pend", None)
    return {
        "bg": bg,
        "mt": mt, "aid": aid, "hb": hbl, "cost": _cost_acc(cost_last), "mix": mix, "files": files, "prs": prs, "pst": pst, "spawned": spawned, "arts": arts,
        "segs": segs, "open_start": seg_start, "last_msg_ep": last_msg_ep,
        "n_stop": n_stop, "stop_after": stop_after, "stop_ts": stop_ts, "last_ts": last_ts,
        "finished": sc.get("finished") is True, "tuid": s_str("toolUseId"),
        "path": af, "deliveries": deliveries,
        "plan_events": [e for e in plan_events if e.get("id") not in plan_errs],
        "handbacks": [(handbacks[k], k) for k in handbacks if k in successful],
        "sdepth": sd if isinstance(sd, int) and not isinstance(sd, bool) and sd > 0 else 0,
        "row": {
            "id": aid[:10],      # short id (aid is the full id, for the detail endpoint)
            "aid": aid,
            "wf": wf,
            "task": task,
            "last": _first_line(last_text) if last_text else "",
            "doing": doing,
            "n_msgs": n_msgs,
            "ts": last_ts,
            "tools": tools,
            # this agent's OWN current model -- its own separate transcript, so it can (and
            # does, in the wild) differ from its parent session's model. "" if this agent's
            # transcript has no assistant turn with a real model id yet.
            "model": model,
            "desc": s_str("description") or task[:80],
            "type": s_str("agentType"),
            "model_req": s_str("model"),       # the alias the parent asked for (sidecar), e.g. "opus"
            "model_label": model_label(model or s_str("model")),
            "ctx_tok": ctx_tok,
            "ctx_peak": ctx_peak,
            "started": first_ts,
        },
    }


def _agent_entry(af):
    """(mtime, entry|None) for one agent file, from the cache when (mtime_ns, size, sidecar mtime_ns)
    match. (None, None) when it can't be stat'ed; an unreadable file still reports its mtime so the
    caller can advance `newest` (matches parse_session's own file-mtime based value)."""
    try:
        st = os.stat(af)
    except OSError:
        return None, None
    try:
        sst = os.stat(af[:-6] + ".meta.json")
        sk = (sst.st_mtime_ns, sst.st_size)
    except OSError:
        sk = (0, 0)
    key = (st.st_mtime_ns, st.st_size, sk)
    use = _agent_cache_on()
    if use:
        with _AGENT_CACHE_LOCK:
            hit = _AGENT_CACHE.get(af)
        if hit and hit[0] == key:
            return st.st_mtime, hit[1]
    e = _agent_file_pass(af, st.st_mtime)
    if e is not None and use:
        with _AGENT_CACHE_LOCK:
            _AGENT_CACHE.pop(af, None)               # re-insert at the NEWEST position
            _AGENT_CACHE[af] = (key, e)
            if len(_AGENT_CACHE) > _AGENT_CACHE_MAX:
                for k in list(_AGENT_CACHE)[:len(_AGENT_CACHE) // 2]:   # oldest half, off a snapshot
                    _AGENT_CACHE.pop(k, None)
    return st.st_mtime, e


def parse_agents(path, hb=None, cost=None, hs=None, open_by=None, arts=None, reports=None, mix=None,
                 plan_events=None):
    """Parse background-agent transcripts: what each one is, doing, and whether it's live.
    Also harvests PRs the agents generated (a `gh pr create`/MCP in a subagent) + their state,
    so a PR opened by a background agent is attributed to the session — not lost with the subagent.
    `hb` (optional out-param, a dict with turns/calls/iv/labels) is filled for the heartbeat from
    the SAME per-file pass — no extra file read; the return value is unchanged in shape.
    `cost` (optional out-param, {"tok": acc, "per": []}) gets each agent's priced usage the same way.
    `hs` = the hosting process's start epoch (None/0.0 = pre-v2 mtime rules). With hs > 0 an agent is
    "running" while it is not TaskStopped, its last message is newer than its latest <task-notification>
    and than a sync spawn return, and it is not from before the host started; "waiting" = not running but
    owning an open shell (`open_by`: aid -> [shell ids]); else "done".
    Each file is parsed once into a cached entry (see _agent_file_pass); this merges the entries in
    sorted-path order into FRESH accumulators, so the cached entries are never mutated and the
    result is identical to a cold parse. Cross-file / time-derived fields (parent, depth, running,
    state, dur_s) are resolved here, from `now`, never cached."""
    agent_files = {}      # path -> file entry : edits made by background agents (worktrees etc.)
    agent_prs = {}        # url -> entry : PRs an agent created/worked (merged into the session's prs)
    agent_pr_states = {}  # num -> state : merge/close signals seen in agent transcripts
    newest = 0.0
    now = time.time()
    entries, spawned = [], {}
    for af in sorted(_agent_files(path)):
        mt, e = _agent_entry(af)
        if mt is None:
            continue
        newest = max(newest, mt)
        if e is None:
            continue
        entries.append(e)
        if mix is not None:
            usage_mix_merge(mix, e['mix'])
        spawned.update(e["spawned"])
        if cost is not None:
            _cost_merge(cost["tok"], e["cost"])
            cost["per"].append((e["aid"], e["row"]["desc"], _acc_usd(e["cost"])))
        if plan_events is not None:
            # cached entries are frozen: copy, then label with the agent's short label
            label = (e.get("hb") or {}).get("labels", {}).get(e["aid"], ("", ""))[0]
            for pev in e.get("plan_events") or []:
                pev = dict(pev)
                pev["by"] = "agent"
                pev["agent"] = label or e["aid"]
                plan_events.append(pev)
        if hb is not None:
            h = e["hb"]
            hb["turns"].extend(h["turns"])
            hb["calls"].extend(h["calls"])
            for nm, iv in h["iv"].items():
                hb["iv"].setdefault(nm, []).extend(iv)
            hb["labels"].update(h["labels"])
        for fp, fe in e["files"].items():
            cur = agent_files.get(fp)
            if cur is None:
                agent_files[fp] = dict(fe)
                continue
            cur["ops"] += fe["ops"]
            cur["created"] = cur["created"] or fe["created"]
            if "last" in fe:                  # the LATER-sorted file's value wins (not max)
                cur["last"] = fe["last"]
        if arts is not None:                  # out-param: artifacts agents published (see collect_artifacts)
            for ae in e.get("arts", {}).values():
                _art_put(arts, ae)
        for url, pe in e["prs"].items():
            cur = agent_prs.get(url)
            if cur is None:
                agent_prs[url] = dict(pe)
                continue
            cur["created"] = cur["created"] or pe["created"]
            cur["narr"] = cur["narr"] or pe["narr"]
            if pe["t"] and (not cur["t"] or pe["t"] > cur["t"]):
                cur["t"] = pe["t"]
        for n, stt in e["pst"].items():
            if stt == "merged" or agent_pr_states.get(n) != "merged":   # merged wins over closed
                agent_pr_states[n] = stt
    aids = {e["aid"] for e in entries}
    parents = {}
    for e in entries:
        p = spawned.get(e["tuid"], "") if e["tuid"] else ""
        parents[e["aid"]] = p if p in aids and p != e["aid"] else ""
    open_by = open_by or {}
    if hs:
        try:
            mb = file_pass("claude.shells", path, _shells_pass)   # main transcript's own accumulator
        except (OSError, UnicodeError):
            mb = _bg_acc()
        accs = [mb] + [e["bg"] for e in entries]
        stopped_u = set().union(*(a["stopped"] for a in accs))    # FRESH containers: never mutate a cached acc
        nts_u, ret_u = {}, {}
        for a in accs:
            for src, dst in ((a["nts"], nts_u), (a["ret"], ret_u)):
                for k, v in src.items():
                    dst[k] = max(dst.get(k, 0.0), v)
    out = []
    for e in entries:
        aid = e["aid"]
        row = dict(e["row"])
        if hs:
            lm = e["last_msg_ep"]
            running = (aid not in stopped_u and lm > max(nts_u.get(aid, 0.0), ret_u.get(e["tuid"], 0.0))
                       and lm >= hs - 1)
            waiting = not running and aid in open_by
        else:
            running, waiting = (now - e["mt"]) < config.LIVE_WINDOW, False
        if hs and (running or waiting):
            done, ended = False, None
        elif e["stop_after"]:
            done, ended = True, e["stop_ts"]
        elif not e["n_stop"] and e["finished"]:
            done, ended = True, e["last_ts"]
        else:
            done, ended = not running, None
        end_ep = e["last_msg_ep"] if done or waiting else now
        dur = sum(b - a for a, b in e["segs"])
        if e["open_start"] is not None:
            dur += max(0.0, end_ep - e["open_start"])
        depth = e["sdepth"]
        if not depth:
            depth, seen, p = 1, {aid}, parents[aid]
            while p and p not in seen:
                depth += 1
                seen.add(p)
                p = parents.get(p, "")
        row.update({"running": running, "parent": parents[aid], "depth": depth, "ended": ended,
                    "dur_s": int(round(dur)), "state": "waiting" if waiting else ("done" if done else "running"),
                    "waiting_on": list(open_by.get(aid, ())) if waiting else []})
        out.append(row)
    if reports is not None:
        rows = {row["aid"]: row for row in out}
        nested, fallback = [], []
        for e in entries:
            row = rows[e["aid"]]
            if not e["deliveries"] and (row["state"] != "done" or not e["handbacks"]):
                continue
            try:
                with open(e["path"], encoding="utf-8") as fh:
                    for offset in e["deliveries"]:
                        fh.seek(offset)
                        delivery = _agent_report(json.loads(fh.readline()))
                        if not delivery:
                            continue
                        aid, name, tid, text, via, ts, desc = delivery
                        child = rows.get(aid) if isinstance(aid, str) else None
                        if isinstance(aid, str) and aid and (via != "notification" or child or desc):
                            nested.append((ts, text, aid, name or (child or {}).get("type", ""),
                                           desc or (child or {}).get("desc", ""), via))
                    if row["state"] == "done":
                        for offset, tid in e["handbacks"]:
                            fh.seek(offset)
                            for ts, kind, text in _agent_blocks(json.loads(fh.readline()), tool_id=tid):
                                if kind == "handback":
                                    fallback.append((ts, text, e["aid"], row["type"], row["desc"], "handback"))
            except (OSError, ValueError):
                continue
        reports.extend(nested)
        reports.extend(fallback)  # successful tool results only; parent copies take precedence
    for e in agent_prs.values():
        e["agent"] = True     # generated by a background agent — badge it in the panel
    # A peer-relative comparison is not a context-window capacity estimate.
    peaks = [r['ctx_peak'] for r in out if isinstance(r.get('ctx_peak'), (int, float))
             and not isinstance(r['ctx_peak'], bool) and r['ctx_peak'] >= 0]
    largest = max(peaks, default=0)
    for row in out:
        peak = row.get('ctx_peak')
        row['ctx_peak_relative'] = (round(100 * peak / largest, 2)
                                    if len(out) > 1 and len(peaks) > 1 and largest
                                    and isinstance(peak, (int, float)) and not isinstance(peak, bool)
                                    and peak >= 0 else None)
    out.sort(key=lambda a: (not a["running"], a["ts"] or ""), reverse=False)
    return out, newest, agent_files, agent_prs, agent_pr_states


def file_diffs(path, target, full=False):
    """Reconstruct every Write/Edit to `target`, in order — from the main transcript
    AND the session's background-agent transcripts (so agent edits are diffable too).
    The tool inputs ARE the diff: Write=full content, Edit=old/new strings."""
    ops = []
    for src in [path] + _agent_files(path):
        try:
            fh = open(src, encoding="utf-8")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                ts = o.get("timestamp")
                m = o.get("message")
                content = m.get("content") if isinstance(m, dict) else None
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    inp = b.get("input") or {}
                    if (inp.get("file_path") or inp.get("notebook_path")) != target:
                        continue
                    name = b.get("name")
                    if name == "Write":
                        ops.append({"ts": ts, "kind": "created", "diff": _unified("", inp.get("content", ""))})
                    elif name == "Edit":
                        ops.append({"ts": ts, "kind": "edited",
                                    "diff": _unified(inp.get("old_string", ""), inp.get("new_string", ""))})
                    elif name == "MultiEdit":
                        parts = [_unified(e.get("old_string", ""), e.get("new_string", ""))
                                 for e in inp.get("edits", []) if isinstance(e, dict)]
                        ops.append({"ts": ts, "kind": "edited", "diff": "\n".join(p for p in parts if p)})
                    elif name == "NotebookEdit":
                        ops.append({"ts": ts, "kind": "edited", "diff": _unified("", inp.get("new_source", ""))})
                    if full and (name == "Write" or name in EDIT_TOOLS) and ops:
                        ops[-1]["id"] = b.get("id") or ""
    ops.sort(key=lambda o: o.get("ts") or "")       # interleave main + agent edits chronologically
    return ops


def _result_text(c):
    """Flatten a tool_result's content (str or list of blocks) to plain text."""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        out = []
        for b in c:
            if isinstance(b, str):
                out.append(b)
            elif isinstance(b, dict) and b.get("type") == "text":
                out.append(b.get("text", ""))
        return "\n".join(out)
    return ""


def command_output(path, cmd_id, full=False):
    """Fetched on click: the full command for `cmd_id` and its captured output."""
    if full:
        return _full_call(path, cmd_id)
    cmd, out, ok = "", "", True
    try:
        fh = open(path, encoding="utf-8")
    except OSError:
        return {"cmd": "", "out": "", "ok": True}
    with fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            m = o.get("message")
            content = m.get("content") if isinstance(m, dict) else None
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and b.get("id") == cmd_id:
                    cmd = (b.get("input") or {}).get("command", "")
                elif b.get("type") == "tool_result" and b.get("tool_use_id") == cmd_id:
                    out = _result_text(b.get("content"))
                    ok = not b.get("is_error")
    return {"cmd": cmd[:4000], "out": out[:20000], "ok": ok}



def _full_call_input(inp, tool):
    cmd = inp.get("command")
    cmd = cmd if isinstance(cmd, str) else ""
    if tool == "Bash" and cmd:
        # Keep ordinary input intact; when it will not fit, preserve Bash's
        # literal script ahead of ancillary flags the script viewer never reads.
        script = cmd[:PENDING_CMD_MAX]
        if len(cmd) <= PENDING_CMD_MAX and len(json.dumps(inp, ensure_ascii=False)) <= PENDING_CMD_MAX:
            return inp, script, len(cmd)
        return {"command": script}, script, len(cmd)
    encoded = json.dumps(inp, indent=2, ensure_ascii=False)
    if len(encoded) <= PENDING_CMD_MAX:
        return inp, cmd, len(encoded)
    # Keep a JSON object for the shared popup; choose the longest prefix whose
    # serialized preview, including escaping and its wrapper, fits the same cap.
    lo, hi = 0, PENDING_CMD_MAX
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(json.dumps({"preview": encoded[:mid]}, indent=2, ensure_ascii=False)) <= PENDING_CMD_MAX:
            lo = mid
        else:
            hi = mid - 1
    return {"preview": encoded[:lo]}, cmd[:PENDING_CMD_MAX], len(encoded)


def _full_call(path, cmd_id):
    empty = {"cmd": "", "out": "", "ok": True, "tool": "", "input": {},
             "done": False, "cmd_len": 0, "out_len": 0}
    fallback = empty
    for src in [path, *_search_agent_paths(path).values()]:
        result = dict(empty)
        try:
            with open(src, encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    for o, block in _search_blocks(_scan_json(raw)):
                        if block.get("type") == "tool_use" and block.get("id") == cmd_id:
                            inp = block.get("input") or {}
                            if not isinstance(inp, dict):
                                inp = {}
                            tool = block.get("name") or ""
                            bounded, cmd, length = _full_call_input(inp, tool)
                            result.update(tool=tool, input=bounded, cmd=cmd, cmd_len=length)
                        elif block.get("type") == "tool_result" and block.get("tool_use_id") == cmd_id:
                            out = _result_text(block.get("content"))
                            result.update(out=out[:200000], out_len=len(out), done=True,
                                          ok=not block.get("is_error"))
                            if result["tool"]:
                                break
                    if result["tool"] and result["done"]:
                        break
        except OSError:
            continue
        if result["tool"]:
            return result
        if result["done"] and not fallback["done"]:
            fallback = result
    return fallback


# Bundle flattens both providers into one namespace; capture Claude's bindings
# before Auggie's same-named public helpers are defined there.
_claude_command_output = command_output
_claude_file_diffs = file_diffs


SHELL_RE = re.compile(r"running in background with ID:\s*(\S+?)\.\s*"
                      r"Output is being written to:\s*(\S+\.output)")


TASKDONE_RE = re.compile(r"<task-id>([^<]+)</task-id>")

# Harness sentences for a Bash call that became a background task without `run_in_background`
# (line-anchored so output that merely QUOTES one mid-line is never a shell), and the output path.
BG_LINE_RE = re.compile(r"^Command (?:running in background with ID: |did not complete within its \d+s timeout and was moved to the background \(ID: |was moved to the background \(ID: |was manually backgrounded by user with ID: )([A-Za-z0-9]+)", re.M)
_OUT_RE = re.compile(r"Output is being written to:\s*(\S+\.output)")
_BLOB_TYPES = ("api-request-blob", "api-request-shape")


def _bg_acc():
    return {"shells": {}, "done": set(), "stopped": set(), "nts": {}, "ret": {}, "_pend": {}}


def _bg_line(acc, line, o):
    """Feed one transcript row (raw `line`, parsed `o`) into a per-file background-shell accumulator.
    A shell exists only once its tool_result resolves an id: the structured toolUseResult.backgroundTaskId
    when the row has a dict one, else (explicit run_in_background, or no dict at all) the harness text.
    Also: `nts` = task-id -> epoch of its latest <task-notification> (timestamped, non-queue-`remove`
    rows only) and `ret` = Agent/Task spawn tool_use id -> epoch of a result that is NOT async_launched
    (the sync agent returned or failed); parse_agents compares both with the agent's last message."""
    if "<task-notification>" in line:
        ids = TASKDONE_RE.findall(line)
        acc["done"].update(ids)
        if isinstance(o, dict) and o.get("operation") != "remove":
            ep = _ts_epoch(o.get("timestamp"))
            if ep > 0:
                for i in ids:
                    acc["nts"][i] = max(acc["nts"].get(i, 0.0), ep)
    if not isinstance(o, dict) or o.get("type") in _BLOB_TYPES:
        return
    m = o.get("message")
    content = m.get("content") if isinstance(m, dict) else None
    if not isinstance(content, list):
        return
    pend = acc["_pend"]
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "tool_use":
            inp = b.get("input") or {}
            if b.get("name") == "Bash":
                pend[b.get("id")] = ("bg" if inp.get("run_in_background") else "fg",
                                     {"cmd": inp.get("command", "")[:4000], "desc": inp.get("description", "") or "",
                                      "ts": o.get("timestamp")})
            elif b.get("name") == "TaskStop":
                pend[b.get("id")] = ("stop", inp.get("task_id"))
            elif b.get("name") in ("Agent", "Task"):
                pend[b.get("id")] = ("agent", None)
        elif b.get("type") == "tool_result" and b.get("tool_use_id") in pend:
            tuid = b["tool_use_id"]
            kind, info = pend[tuid] if pend[tuid][0] == "agent" else pend.pop(tuid)
            if kind == "stop":
                if not b.get("is_error") and isinstance(info, str) and info:
                    acc["stopped"].add(info)
                continue
            tur = o.get("toolUseResult")
            if kind == "agent":
                if (tur.get("status") if isinstance(tur, dict) else None) != "async_launched":
                    acc["ret"][tuid] = max(acc["ret"].get(tuid, 0.0), _ts_epoch(o.get("timestamp")))
                continue
            txt = _result_text(b.get("content"))
            tid = tur.get("backgroundTaskId") if isinstance(tur, dict) else None
            if not (isinstance(tid, str) and tid):
                tid = None
                if kind == "bg" or tur is None:
                    mt = (SHELL_RE.search(txt) if kind == "bg" else None) or BG_LINE_RE.search(txt)
                    tid = mt.group(1) if mt else None
            if tid:
                outs = _OUT_RE.findall(txt)
                out = next((p for p in outs if p.endswith("/" + tid + ".output")), outs[-1] if outs else "")
                acc["shells"].setdefault(tuid, dict(info, id=tid, out=out))


def _shells_pass(path):
    """Scan half of parse_shells: a pure function of the transcript's bytes (cached by file_pass)."""
    acc = _bg_acc()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                o = None
            _bg_line(acc, line, o)
    acc.pop("_pend")
    return acc


def _host_start(sid):
    """Epoch start of the live process hosting session `sid` (min over its live <pid>.json files);
    None = no live host (everything closed); 0.0 = unknown (dir unreadable / procStart unparseable:
    no bound). A procStart from before this boot is a stale file with a reused pid. Never raises."""
    try:
        names = os.listdir(config.LIVE_SESSIONS_DIR)
    except OSError:
        return 0.0
    try:
        boot = time.time() - time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    except Exception:
        boot = 0.0
    best = None
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(config.LIVE_SESSIONS_DIR, n)) as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("sessionId") != sid or not _pid_alive(d.get("pid")):
            continue
        try:
            ps = calendar.timegm(time.strptime(" ".join(d["procStart"].split()), "%a %b %d %H:%M:%S %Y"))
        except Exception:
            return 0.0
        if ps < boot - 60:
            continue
        best = ps if best is None else min(best, ps)
    return best


def _bg_tasks(path, host_start=0.0):
    """Every background shell of the session (main + sidecars), each {id,agent,cmd,desc,ts,out,running}.
    Open = no notification and no successful TaskStop (of it or its owner agent) anywhere in the
    session, and launched after the live host started (None host = closed, 0.0 = unbounded)."""
    accs = [("", file_pass("claude.shells", path, _shells_pass))]
    for af in sorted(_agent_files(path)):
        e = _agent_entry(af)[1]
        if e is not None:
            accs.append((e["aid"], e["bg"]))
    done = set().union(*(a["done"] for _, a in accs))
    stopped = set().union(*(a["stopped"] for _, a in accs))
    out = []
    for aid, a in accs:
        for info in a["shells"].values():
            running = (info["id"] not in done and info["id"] not in stopped and aid not in stopped
                       and host_start is not None
                       and (host_start == 0.0 or _ts_epoch(info["ts"]) >= host_start - 1))
            out.append(dict(info, agent=aid, running=running))
    return out


def _last_line(p, n=4096):
    """Last non-blank line (<=200 chars) of the final `n` bytes of file `p`; "" if unreadable."""
    if not p:
        return ""
    try:
        with open(p, "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - n))
            lines = [l for l in fh.read().decode("utf-8", "ignore").splitlines() if l.strip()]
    except OSError:
        return ""
    return lines[-1][:200] if lines else ""


def parse_shells(path, host_start=0.0, tasks=None):
    """Background shells of the session (main + sidecars): a Bash call whose result resolved a
    background shell id and its live .output file. A shell is running until a <task-notification>
    for its id appears (the harness' completion signal) — the .output file's mtime
    is NOT reliable, since commands often redirect their output to their own log."""
    if tasks is None:
        try:
            tasks = _bg_tasks(path, host_start)
        except OSError:
            return []
    out = [{"id": t["id"], "cmd": t["cmd"], "desc": t["desc"], "ts": t["ts"], "running": t["running"],
            "last": _last_line(t["out"]), "out": t["out"], "agent": t["agent"]} for t in tasks]
    out.sort(key=lambda s: (not s["running"], s["ts"] or ""))
    return out


ASSIGN_RE = re.compile(r'(\w+)=("?)(/[^"\s]+)\2')


REDIR_RE = re.compile(r'(?:&>|\d*>>?|>)\s*("?)(\$\{?\w+\}?|/[^"\s]+)\1')


def _redirect_log(cmd):
    """Best-effort: many bg commands send output to their own log via `> "$LOG"`
    (with `LOG=/abs/path`) instead of the harness .output file. Resolve that path
    so we can still show output."""
    vars = {m.group(1): m.group(3) for m in ASSIGN_RE.finditer(cmd)}
    for m in REDIR_RE.finditer(cmd):
        tok = m.group(2)
        p = vars.get(tok.strip("${}")) if tok.startswith("$") else tok
        if p and os.path.isabs(p) and os.path.exists(p):
            return p
    return ""


def _read_tail(p, n=40000):
    try:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            return fh.read()[-n:]
    except OSError:
        return ""


def shell_output(path, shell_id):
    """Fetched on click: the launching command + the tail of its output — the
    harness .output file, or the command's own redirect target if that's empty."""
    sh = next((s for s in parse_shells(path, _host_start(os.path.basename(path)[:-6])) if s["id"] == shell_id), None)
    if not sh:
        return {"cmd": "", "out": "", "running": False}
    out = _read_tail(sh["out"]) if sh["out"] and os.path.exists(sh["out"]) else ""
    if not out.strip():
        log = _redirect_log(sh["cmd"])
        if log:
            out = _read_tail(log)
    return {"cmd": sh["cmd"], "out": out, "running": sh["running"]}


SCAN_LINE_MAX = 8 << 20
SCAN_CHUNK = 1 << 20
SCAN_HITS = 200
AGENT_FULL_BYTES = 4 << 20
AGENT_FULL_STEPS = 3000
AGENT_STEP_CHARS = 40000
THINKING_CHARS = 120000
_THINKING_READ_AHEAD = 4 << 20
_SEARCH_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def _scan_json(raw):
    try:
        row = json.loads(raw)
        return row if isinstance(row, dict) else {}
    except (ValueError, RecursionError):
        return {}


def _search_blocks(row):
    if row.get("type") not in ("assistant", "user") or row.get("isMeta"):
        return
    msg = row.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                yield row, block


def _search_prompt(row):
    if row.get("type") == "attachment" and not row.get("isMeta"):
        queued = _queued_prompt(row)
        return _scan_text(queued) if is_bob_line(queued) or _prompt_kept(queued) else ""
    if row.get("type") != "user" or row.get("isMeta"):
        return ""
    msg = row.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return ""
        content = _result_text(content)
    if not isinstance(content, str):
        return ""
    text = content.strip()
    if text.startswith("<") and "<command-name>" in text:
        text = _slash_prompt(text)
    return _SEARCH_REMINDER.sub("\n", text) if _prompt_kept(text) else ""


def _scan_text(value):
    if not isinstance(value, str) or value.lstrip().startswith("Base directory for this skill:"):
        return ""
    return _SEARCH_REMINDER.sub("\n", value).strip()


def _search_record_key(row, offset):
    return row.get("uuid") or f"record:{offset}"


def _reply_text(block):
    text = block.get("text") if isinstance(block, dict) and block.get("type") == "text" else None
    return text.strip() if isinstance(text, str) and not text.lstrip().startswith("<") else ""


def _reply_key(key, index, first_text):
    return key if first_text else f"{key}:text:{index}"


def _step_id(row, block, offset):
    return (block.get("id") if block.get("type") == "tool_use" else None) or _search_record_key(row, offset)


def _agent_steps(row, offset, after=-1):
    t = row.get("timestamp")
    prompt = _search_prompt(row)
    if prompt and after < 0:
        yield {"id": _step_id(row, {}, offset), "t": t, "kind": "prompt", "tool": "",
               "text": prompt[:AGENT_STEP_CHARS]}
    if row.get("type") != "assistant":
        return
    msg = row.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    first_text = True
    for index, block in enumerate(content if isinstance(content, list) else []):
        if not isinstance(block, dict):
            continue
        step_id = _step_id(row, block, offset)
        if (reply := _reply_text(block)):
            if index > after and (text := _scan_text(reply)):
                yield {"id": _reply_key(step_id, index, first_text), "t": t, "kind": "text", "tool": "",
                       "text": text[:AGENT_STEP_CHARS]}
            first_text = False
        elif block.get("type") == "tool_use" and index > after:
            tool = block.get("name") or ""
            yield {"id": step_id, "t": t, "kind": "tool", "tool": tool,
                   "label": _tool_label(tool, block.get("input"))}


def _byte_lines(fh):
    while True:
        offset = fh.tell()
        line = fh.readline()
        if not line:
            return
        yield offset, line


def _agent_page(steps, start, at, overhead=0):
    try:
        start = min(len(steps), max(0, int(start)))
    except (ValueError, TypeError):
        start = 0
    target = next((i for i, step in enumerate(steps) if at and step["id"] == at), None)
    budget = max(0, AGENT_FULL_BYTES - overhead - 256)
    # Size the wire representation, including escape expansion and array separators.
    def page_end(first):
        used = 0
        for i in range(first, min(len(steps), first + AGENT_FULL_STEPS)):
            used += len(json.dumps(steps[i])) + 2
            if used > budget and i > first:
                return i
        return min(len(steps), first + AGENT_FULL_STEPS)
    if target is not None:
        start = 0
        while (end := page_end(start)) <= target:
            start = end
    end = page_end(start)
    return {"steps": steps[start:end], "from": start, "next": end if end < len(steps) else None,
            "steps_total": len(steps)}


def _search_inputs(value):
    if isinstance(value, str):
        yield _scan_text(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _search_inputs(v)
    elif isinstance(value, list):
        for v in value:
            yield from _search_inputs(v)
    elif value is not None:
        yield str(value)


def _scan_line(o, aid, offset=0, sid=""):
    """Return searchable fields only, and a count of unreadable thinking blocks."""
    kind = o.get("type")
    if o.get("isMeta") or kind not in ("assistant", "user", "attachment"):
        return [], 0
    out, hidden = [], 0
    t, key = o.get("timestamp"), _search_record_key(o, offset)

    def add(item_kind, text, ident=None, source_agent=aid, record_key=key, **extra):
        if text:
            out.append(dict(kind=item_kind, text=text, t=t, key=record_key, agent=source_agent,
                            id=ident or (f"{aid}:{record_key}" if aid else record_key), **extra))

    if kind == "attachment":
        # Use the same admitted envelopes as the detail producer, not arbitrary attachment text.
        queued = _queued_prompt(o)
        if queued:
            if aid or len(queued) > 8000:
                add("prompt", _search_prompt(o), keep_text=True, step=key if aid else "")
        elif not aid and (delivery := _agent_report(o)):
            agent, _, _, text, via, t, _ = delivery
            if via == "handback" and isinstance(text, str) and not _HANDBACK_POINTER_RE.search(text):
                text = _scan_text(text)
                if len(text) > NARRATION_CAP:
                    add("narration", text, ident=key, source_agent=agent if isinstance(agent, str) else "",
                        keep_text=True)
        return out, hidden

    prompt = _search_prompt(o)
    if prompt and (aid or len(prompt) > 8000):
        add("prompt", prompt, keep_text=True, step=key if aid else "")
    msg = o.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    first_text = True
    for i, b in enumerate(content if isinstance(content, list) else []):
        if not isinstance(b, dict):
            continue
        bt = b.get("type")
        if kind == "assistant" and bt in ("thinking", "redacted_thinking"):
            text = b.get("thinking") if bt == "thinking" else None
            if isinstance(text, str) and text.strip():
                add("thinking", text, ident=f"{aid}:{key}:{i}", ref=f"{aid}:{offset}:{i}")
            else:
                hidden += 1
        elif kind == "assistant" and bt == "text":
            raw = _reply_text(b)
            if not raw:
                continue
            reply = _reply_key(key, i, first_text)
            first_text = False
            text = _scan_text(raw)
            if aid or len(raw) > NARRATION_CAP:
                add("narration", text, record_key=reply, keep_text=True, step=reply if aid else "")
        elif kind == "assistant" and bt == "tool_use":
            name, inp = b.get("name") or "", b.get("input") or {}
            if not isinstance(inp, dict):
                continue
            call = b.get("id") or ""
            ident = call or f"{aid}:{key}:{i}"
            step = _step_id(o, b, offset) if aid else ""
            if name == "Bash":
                add("command", _scan_text(inp.get("command")), ident=ident, step=step)
            elif name in EDIT_TOOLS or name == "Write":
                target = inp.get("file_path") or inp.get("notebook_path")
                route = ({"name": "session.diff", "value": path_ref(sid, "file", target), "sid": sid}
                         if sid and isinstance(target, str) else None)
                add("edit" if route else "tool", "\n".join(_search_inputs(inp)),
                    ident=ident, step=step, route=route)
            else:
                add("read" if name == "Read" else "tool", "\n".join([name, *_search_inputs(inp)]),
                    ident=ident, step=step)
        elif kind == "user" and bt == "tool_result":
            add("output", _scan_text(_result_text(b.get("content"))),
                ident=f"{aid}:{key}:{i}", step=b.get("tool_use_id") or "")
    return out, hidden


def _search_agent_paths(path):
    base = os.path.realpath(path[:-6]) + os.sep
    paths = {}
    for af in sorted(_agent_files(path), key=lambda p: (os.path.basename(p), p)):
        aid = os.path.basename(af)[6:-6]
        if ":" not in aid and os.path.realpath(af).startswith(base):
            paths.setdefault(aid, af)
    return paths


def _shell_search_tail(path):
    if not path:
        return ""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return ""
            f.seek(max(0, st.st_size - 4 * 40000))
            return f.read(4 * 40000).decode("utf-8", "ignore")[-40000:]
    except OSError:
        return ""


_SEARCH_SHELLS = {}  # bounded, in-process inventory; no transcript contents kept beyond shell selectors
_SEARCH_SHELLS_LOCK = threading.Lock()


def _search_shell_inventory(path, sources, end, parsed=None, stamp=None):
    """Reuse pass 1's inventory, or build it a slice at a time for a cold deep request."""
    with _SEARCH_SHELLS_LOCK:
        if parsed is not None:
            entry = {"rows": parsed, "stamp": stamp}
            _SEARCH_SHELLS.pop(path, None)
            _SEARCH_SHELLS[path] = entry
            if len(_SEARCH_SHELLS) > 32:
                _SEARCH_SHELLS.pop(next(iter(_SEARCH_SHELLS)))
            return parsed
        entry = _SEARCH_SHELLS.get(path)
        if entry is None or (stamp is not None and entry.get("stamp") != stamp):
            entry = {"lock": threading.Lock(), "stamp": stamp, "row_index": 0, "pos": 0, "skip": False,
                     "sources": tuple(sources.items()), "acc": _bg_acc(), "out": []}
            _SEARCH_SHELLS[path] = entry
            if len(_SEARCH_SHELLS) > 32:
                _SEARCH_SHELLS.pop(next(iter(_SEARCH_SHELLS)))
        if "rows" in entry:
            return entry["rows"]
    lock = entry["lock"]
    if not lock.acquire(blocking=False):
        return None
    try:
        if "rows" in entry:
            return entry["rows"]
        while entry["row_index"] < len(entry["sources"]):
            aid, src = entry["sources"][entry["row_index"]]
            try:
                with open(src, "rb") as fh:
                    fh.seek(entry["pos"])
                    while True:
                        if time.monotonic() >= end:
                            return None
                        skip = entry["skip"]
                        raw = fh.readline(SCAN_CHUNK if skip else SCAN_LINE_MAX + 1)
                        entry["pos"] = fh.tell()
                        if not raw:
                            break
                        if skip or len(raw) > SCAN_LINE_MAX:
                            entry["skip"] = not raw.endswith(b"\n")
                            continue
                        if not raw.endswith(b"\n"):
                            break
                        # _bg_line handles only shell launch/result evidence. A complete
                        # row is passed through the same reducer the existing Shells panel uses.
                        line = raw.decode("utf-8", "replace")
                        _bg_line(entry["acc"], line, _scan_json(line))
            except OSError:
                pass
            entry["out"].extend(dict(info, agent=aid) for info in entry["acc"]["shells"].values())
            entry.update(pos=0, skip=False, row_index=entry["row_index"] + 1, acc=_bg_acc())
        entry["rows"] = sorted(entry.pop("out"), key=lambda sh: sh.get("ts") or "")
        entry.pop("acc", None)
        return entry["rows"]
    finally:
        lock.release()


# Continuations keep only file metadata, never transcript bodies. A new token
# per slice preserves the prior snapshot if the browser retries a request.
_SCAN_PROGRESS = {}
_SCAN_PROGRESS_LOCK = threading.Lock()


def _scan_items(path, sid, terms, cursor="", deadline=None):
    items = []
    result = {"items": items, "cursor": "", "share": 1.0, "skipped": 0, "missed": 0,
              "thinking_hidden": 0}
    if not path:
        return result
    end = deadline if deadline is not None else time.monotonic() + 0.8
    aid, raw_offset, count, *tokens = cursor.split(":") if cursor else ("", "0", "0")
    raw_pos, _, raw_hits = raw_offset.partition("h")
    offset = int(raw_pos.rstrip("s"))
    skipping = raw_pos.endswith("s")
    hit_offset = int(raw_hits or 0)
    finished = int(count)
    scope = (path, tuple(terms))
    with _SCAN_PROGRESS_LOCK:
        saved = _SCAN_PROGRESS.get(tokens[0]) if tokens else None
        known = saved and saved[0] == scope
        completed, changed, active = (dict(saved[1]), set(saved[2]), saved[3]) if known else ({}, set(), None)
    lost = bool(tokens and not known)
    sources = {"": path, **_search_agent_paths(path)}
    stats = {name: st for name, src in sources.items() if (st := _scan_stat(src)) is not None}
    sizes = {name: st[0] for name, st in stats.items()}
    stamp = tuple(stats.items())
    active_changed = active and (aid not in stats or sources[aid] != active[0] or
                                stats[aid][2] != active[1][2] or sizes[aid] < offset or
                                (sizes[aid] == active[1][0] and stats[aid] != active[1]))
    if active_changed:
        changed.add(aid)
    if not cursor:
        with _SEARCH_SHELLS_LOCK:
            if path in _SEARCH_SHELLS and _SEARCH_SHELLS[path].get("stamp") != stamp:
                _SEARCH_SHELLS.pop(path)
    total = sum(sizes.values()) or 1
    ascii_terms = [term.encode("ascii") for term in terms] if all(t.isascii() for t in terms) else []

    def paused(name, pos, skip=False, hits_done=0):
        done = sum(size for n, size in sizes.items() if n < name) + (pos if name != "~shells" else 0)
        token = os.urandom(8).hex()
        current = (sources[name], stats[name]) if name in stats else None
        with _SCAN_PROGRESS_LOCK:
            _SCAN_PROGRESS[token] = (scope, completed, changed | ({None} if lost else set()), current)
            if len(_SCAN_PROGRESS) > 64:
                _SCAN_PROGRESS.pop(next(iter(_SCAN_PROGRESS)))
        suffix = "s" if skip else f"h{hits_done}" if hits_done else ""
        result.update(cursor=f"{name}:{pos}{suffix}:{finished}:{token}", share=min(0.99, done / total))
        return result

    # Files newly visible before the cursor cannot be visited by this pass.
    if known:
        changed.update(name for name in sources if name < aid and name not in completed)
    for name, source in sources.items():
        if aid == "~shells" or name < aid or (name == aid and active_changed):
            continue
        pos, skip, hits_done = (offset, skipping, hit_offset) if name == aid else (0, False, 0)
        try:
            with open(source, "rb") as f:
                f.seek(min(pos, sizes.get(name, pos)))
                while True:
                    pos = f.tell()
                    if time.monotonic() >= end or len(items) >= SCAN_HITS:
                        return paused(name, pos, skip, hits_done)
                    raw = f.readline(SCAN_CHUNK if skip else SCAN_LINE_MAX + 1)
                    if not raw:
                        break
                    eol = raw.endswith(b"\n")
                    if skip or len(raw) > SCAN_LINE_MAX:
                        if not skip:
                            result["skipped"] += 1
                        skip = not eol
                        continue
                    if not eol:
                        break  # a partially written last record belongs to the next search
                    if (ascii_terms and raw.isascii() and b"\\" not in raw and
                            b'"thinking"' not in raw and b'"redacted_thinking"' not in raw):
                        low = raw.lower()
                        if any(term not in low for term in ascii_terms):
                            hits_done = 0
                            continue
                    rows, hidden = _scan_line(_scan_json(raw), name, pos, sid)
                    hits = [row for row in rows if text_has(row["text"], terms)]
                    stop = hits_done + SCAN_HITS - len(items)
                    if not hits_done:
                        result["thinking_hidden"] += hidden
                    items.extend(hits[hits_done:stop])
                    if stop < len(hits):
                        return paused(name, pos, hits_done=stop)
                    hits_done = 0
                st = os.fstat(f.fileno())
                if st.st_size != f.tell():
                    changed.add(name)
                completed[name] = (source, (st.st_size, st.st_mtime_ns, st.st_ino))
            if name:
                finished += 1
        except OSError:
            changed.add(name)
    shell_offset = offset if aid == "~shells" else 0
    if time.monotonic() >= end or len(items) >= SCAN_HITS:
        return paused("~shells", shell_offset)
    shells = _search_shell_inventory(path, sources, end, stamp=stamp if aid != "~shells" else None)
    if shells is None:
        return paused("~shells", shell_offset)
    for i in range(shell_offset, len(shells)):
        sh = shells[i]
        if time.monotonic() >= end or len(items) >= SCAN_HITS:
            return paused("~shells", i)
        text = _shell_search_tail(sh.get("out"))
        if text and text_has(text, terms):
            items.append({"kind": "shell", "text": text, "t": sh.get("ts"), "id": sh["id"],
                          "route": {"name": "session.shell", "value": sh["id"], "sid": sid}})
    latest = {"": path, **_search_agent_paths(path)}
    changed.update(name for name, record in completed.items()
                   if name not in latest or (latest[name], _scan_stat(latest[name])) != record)
    if not cursor or known:
        changed.update(latest.keys() - completed.keys())
    else:  # Old bookmark/expired cursor cannot prove what it has passed.
        result["missed"] = max(int(lost), len(latest) - 1 - finished)
    result["missed"] += len(changed)
    return result


def _scan_stat(path):
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns, st.st_ino
    except OSError:
        return None


def _thinking_reply(row, offset, aid, after=-1):
    if aid:
        steps = _agent_steps(row, offset, after)
        step = next((s for s in steps if after < 0 or s["kind"] == "text"), None)
        if step:
            return {"agent": aid, "step": step["id"], "t": step["t"]}
    elif row.get("type") == "assistant":
        msg = row.get("message")
        blocks = msg.get("content") if isinstance(msg, dict) else None
        first_text = True
        for i, block in enumerate(blocks if isinstance(blocks, list) else []):
            if _reply_text(block):
                if i > after:
                    return {"kind": "narration", "key": _reply_key(_search_record_key(row, offset), i, first_text),
                            "t": row.get("timestamp")}
                first_text = False
    return None


def thinking_block(path, ref, key):
    if not key or not isinstance(ref, str) or len(ref) > 256 or not THINKING_REF_RE.fullmatch(ref):
        return None
    aid, raw_offset, block_index = ref.split(":")
    index = int(block_index)
    src = _search_agent_paths(path).get(aid) if aid else path
    if not src:
        return None
    end = time.monotonic() + 0.8
    try:
        with open(src, "rb") as fh:
            offset = int(raw_offset)
            fh.seek(offset)
            row = _scan_json(fh.readline(SCAN_LINE_MAX + 1))
            if _search_record_key(row, offset) != key:
                fh.seek(0)
                while time.monotonic() < end:
                    offset = fh.tell()
                    raw = fh.readline(SCAN_LINE_MAX + 1)
                    if not raw:
                        return None
                    row = _scan_json(raw)
                    if row.get("uuid") == key:
                        break
                else:
                    return None
            msg = row.get("message")
            blocks = msg.get("content") if isinstance(msg, dict) else None
            if row.get("type") != "assistant" or not isinstance(blocks, list) or index >= len(blocks):
                return None
            block = blocks[index]
            text = block.get("thinking") if isinstance(block, dict) and block.get("type") == "thinking" else None
            if not isinstance(text, str) or not text.strip():
                return None
            t = row.get("timestamp")
            goto = _thinking_reply(row, offset, aid, after=index)
            remaining = _THINKING_READ_AHEAD
            while not goto and remaining > 0 and time.monotonic() < end:
                pos = fh.tell()
                raw = fh.readline(remaining)
                remaining -= len(raw)
                if not raw or not raw.endswith(b"\n"):
                    break
                later = _scan_json(raw)
                if not aid and _search_prompt(later):
                    break
                goto = _thinking_reply(later, pos, aid)
            if not goto and not aid:
                goto = {"kind": "prompt", "t": t}
            label = aid
            if aid:
                try:
                    fd = os.open(src[:-6] + ".meta.json", os.O_RDONLY | os.O_NONBLOCK |
                                 getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as meta:
                        if stat.S_ISREG(os.fstat(meta.fileno()).st_mode):
                            desc = _scan_json(meta.read(65536)).get("description")
                            if isinstance(desc, str) and desc:
                                label = desc[:80]
                except OSError:
                    pass
            return {"text": text[:THINKING_CHARS], "t": t, "agent": aid,
                    "agent_name": label, "len": len(text), "goto": goto}
    except (OSError, ValueError, OverflowError):
        return None


def agent_detail(path, aid, full=False, start=0, at=""):
    """Fetched on click: a background agent's full narration, tool count, state."""
    for af in _agent_files(path):
        if os.path.basename(af)[6:-6] != aid:  # strip "agent-"/".jsonl"
            continue
        task, texts, tools, messages, activity, report, last_text = "", [], 0, [], [], "", ""
        report_pos = last_text_pos = -1
        steps = []
        try:
            with (open(af, "rb") if full else open(af, encoding="utf-8")) as fh:
                for offset, line in (_byte_lines(fh) if full else ((0, line) for line in fh)):
                    o = _scan_json(line)
                    if not isinstance(o, dict) or o.get("type") in _BLOB_TYPES:
                        continue
                    if full:
                        steps.extend(_agent_steps(o, offset))
                    m = o.get("message")
                    if not isinstance(m, dict):
                        continue
                    c = m.get("content")
                    if m.get("role") == "user" and isinstance(c, str) and not task:
                        s = c.strip()
                        if s and not s.startswith("<"):
                            task = s[:8000]
                    if o.get("type") == "assistant" and isinstance(c, list):
                        tools += sum(1 for b in c if isinstance(b, dict) and b.get("type") == "tool_use")
                    for ts, kind, value in _agent_blocks(o):
                        if kind == "tool":
                            activity.append({"t": ts, "tool": value[0], "label": _tool_label(*value)})
                        else:
                            texts.append(value)
                            messages.append({"t": ts, "kind": kind,
                                             "text": value[:NARRATION_CAP if kind == "handback" else 8000]})
                            if kind == "handback":
                                report = value[:NARRATION_CAP]
                                report_pos = len(messages) - 1
                            elif kind == "text":
                                last_text = value[:NARRATION_CAP]
                                last_text_pos = len(messages) - 1
        except OSError:
            break
        mt, entry = _agent_entry(af)
        running = bool(mt is not None and (time.time() - mt) < config.LIVE_WINDOW and not
                       (entry and (entry["stop_after"] or (not entry["n_stop"] and entry["finished"]))))
        final_report = report or (last_text if not running else "")
        pos = report_pos if report else (last_text_pos if final_report else -1)
        first = max(0, len(messages) - 50)
        report_index = pos - first if pos >= first else -1
        j = "\n\n".join(texts)
        result = {"task": task, "narration": j[:NARRATION_CAP], "tail": j[-4000:], "tools": tools,
                  "running": running, "messages": messages[-50:], "report_index": report_index,
                  "report": final_report, "activity": activity[-30:]}
        if len(messages) > 50:
            result["messages_total"] = len(messages)
        if full:
            overhead = len(json.dumps(result))
            # Full panes render steps, not the legacy messages. Keep the old fields on
            # ordinary pages, but leave room for a step even with a huge legacy tail.
            if overhead > AGENT_FULL_BYTES // 2:
                result.update(messages=[], report_index=-1)
                overhead = len(json.dumps(result))
            result.update(_agent_page(steps, start, at, overhead=overhead))
        return result
    return {"task": "", "narration": "", "tail": "", "tools": 0, "running": False,
            "messages": [], "report": "", "report_index": -1, "activity": []}


# The names that cross the split (derived with an `ast` walk: free in the assembly half, bound in
# the pass half; `todos` is bound in both, the pass value survives when neither branch rebinds it).
_PASS_NAMES = ("agents", "arts", "asks", "cmds", "commits", "cost_state", "cost_tok", "context_series", "ctx_current", "fail_cmd", "files", "hb_calls",
               "hb_desc", "hb_iv", "hb_turns", "meta", "mcp_seen", "mix", "n_search", "narrative", "parse_error", "report_seen",
               "pr_states", "prs", "reads", "requests", "t_first", "t_last", "task_defs",
               "task_order", "task_status", "task_times", "tests", "text_last", "todos", "tok_in",
               "tok_out", "images", "plan_events", "plan_backups")


def _tp_init():
    images = []
    image_offset = 0
    mcp_seen = {"names": set(), "tools": set(), "delta": False, "cwd0": "",
                "raw": {}, "connected": set(), "problem": {}, "gone": set()}
    todos = []
    task_times = {}        # taskId (str, == the task-store file's stem) -> {"started": ts, "ended": ts}
                            # filled from TaskUpdate tool calls below — the transcript is already
                            # being walked line-by-line for everything else, so this costs nothing
                            # extra to collect. Confirmed against a real transcript: TaskUpdate's
                            # own `input.taskId` is the exact string load_tasks() now stamps as
                            # each todo's "id" (both trace back to the task-store file's stem, e.g.
                            # taskId "20" <-> 20.json). "started" = first time it went in_progress,
                            # "ended" = last time it went completed.
    task_creates = {}       # tool_use_id -> {"content","activeForm","desc"} awaiting its assigned id
                            # (only known once its tool_result names "Task #N")
    task_order = []         # ids in creation order — transcript-reconstructed todo list, used only
                            # when the task store (~/.claude/tasks/<sid>/*.json) has been pruned
    task_defs = {}          # id -> {"content","activeForm","desc"}, resolved from task_creates
    task_status = {}        # id -> latest normalized status, from TaskUpdate ("last update wins")
    files = {}            # path -> {ops, last, created}
    plan_events = []      # plan writes (Write/Edit/MultiEdit/Bash) for the plan view
    plan_backups = []     # file-history backups named for a plan path
    reads = {}            # path -> last ts
    cmds = []             # bash commands, each {id, t, cmd, kind}
    commits = []          # {t, msg}
    requests = []         # user asks {t, text}
    agents = []           # {t, type, desc}
    errors_by_id = {}     # tool_use_id -> True
    bash_cmd_text = {}    # tool_use_id -> command text[:60], Bash calls seen so far -- the SAME
                           # id->text tracking _tail_scan keeps over its 96KB tail, kept here over
                           # the WHOLE file so the detail dict's `fail_cmd` (below) reflects the
                           # true latest real failure, not just what the cheap list-level tail saw
    fail_cmd = None        # detail dict's `fail_cmd` -- same field, same filter (_is_real_bash_error)
                           # as the list's, just over the full transcript instead of a 96KB tail
    arts = {}             # slug -> {slug,title,url,at} : artifacts published this session
    art_ids = set()       # tool_use_ids of artifact-publish MCP calls
    prs = {}              # url -> {url, repo, num, created, state, t} : PRs touched this session
    pr_states = {}        # num -> "merged"/"closed" : state signals seen in logs (overlaid at the end)
    pr_create_ids = set() # tool_use_ids of `gh pr create` Bash calls (their result URL = created)
    asks = {}             # tool_use_id -> AskUserQuestion decision {t, open, answer, questions}
    narrative = []       # Claude's own text, in order: the blow-by-blow
    meta = {}
    text_last = ""
    tok_in = tok_out = 0
    mix = usage_mix_new()
    ctx_points = []
    ctx_current = None    # occupancy off the LATEST usage block only — not summed, unlike tok_in/out
    # Claude Code logs one assistant message as several JSONL lines (one per content block),
    # EACH carrying the whole message's usage block -> summing per line overcounts 2-4x. Add a
    # message's usage once per message.id (id-less lines still sum). Gates ONLY the usage add.
    seen_mid = set()
    cost_last = {}    # message.id -> (model, speed, usage): LAST line wins (cost; `tokens` keeps first-seen)
    cost_state = None  # Claude Code's own exit-time cost line, valid only if written after the last usage
    hb_desc = {}   # agentId -> Agent-call description (from toolUseResult)
    agent_desc, report_seen = {}, set()


    hb_turns, hb_calls, hb_iv, use_t = [], [], {}, {}   # heartbeat inputs (see overview.build_heartbeat)
    n_search = 0
    t_first = t_last = None
    # Board/detail "the transcript quietly lied" gap: a truncated or corrupted JSONL line
    # used to just `continue` here with no record left anywhere that anything was lost -- a
    # session cut off mid-write rendered identically to one that finished cleanly. Track the
    # FIRST bad line (later ones are the same story, not new information) plus how many
    # records parsed cleanly before it, so the detail dict can say so honestly. This must
    # not change what gets skipped/kept -- see parse_error's own comment at the result dict
    # below for the exact shape and the doc copy it exists to support.
    parse_error = None
    parse_ok_count = 0
    line_no = 0
    return locals()


def _tp_add_agent_report(st, ts, text, aid, name, desc, via, record_id=""):
    narrative, report_seen = st["narrative"], st["report_seen"]
    if not isinstance(text, str) or not text.strip() or _HANDBACK_POINTER_RE.search(text):
        return
    text = text.strip()
    aid = aid if isinstance(aid, str) else ""
    key = _agent_report_key(aid, text)
    if key in report_seen:
        return
    report_seen.add(key)
    narrative.append({"t": ts, "text": text[:NARRATION_CAP], "id": record_id or f"a:{aid}:{ts}",
                      "from_agent": {"aid": aid, "name": name if isinstance(name, str) else "",
                                     "desc": desc if isinstance(desc, str) else "", "via": via}})



_TP_STATE_KEYS = ('agent_desc', 'agents', 'art_ids', 'arts', 'asks', 'bash_cmd_text', 'cmds', 'commits', 'cost_last', 'cost_state', 'ctx_current', 'ctx_points', 'errors_by_id', 'fail_cmd', 'files', 'hb_calls', 'hb_desc', 'hb_iv', 'hb_turns', 'mcp_seen', 'meta', 'mix', 'n_search', 'narrative', 'parse_error', 'parse_ok_count', 'pr_create_ids', 'pr_states', 'prs', 'reads', 'report_seen', 'requests', 'seen_mid', 't_first', 't_last', 'task_creates', 'task_defs', 'task_order', 'task_status', 'task_times', 'text_last', 'todos', 'tok_in', 'tok_out', 'use_t')


def _tp_step(state, raw, line_no):
    image_offset = state["image_offset"]
    state["image_offset"] += len(raw) + 1
    agent_desc, agents, art_ids, arts, asks, bash_cmd_text, cmds, commits, cost_last, cost_state, ctx_current, ctx_points, errors_by_id, fail_cmd, files, hb_calls, hb_desc, hb_iv, hb_turns, mcp_seen, meta, mix, n_search, narrative, parse_error, parse_ok_count, pr_create_ids, pr_states, prs, reads, report_seen, requests, seen_mid, t_first, t_last, task_creates, task_defs, task_order, task_status, task_times, text_last, todos, tok_in, tok_out, use_t = (state[k] for k in _TP_STATE_KEYS)
    def add_agent_report(ts, text, aid, name, desc, via):
        _tp_add_agent_report(state, ts, text, aid, name, desc, via, record_id)
    try:
        try:
            line = raw.decode('utf-8')
        except UnicodeDecodeError:
            if parse_error is None:
                parse_error = {"line": line_no, "parsed_before": parse_ok_count}
            return
        line = line.strip()
        if not line:
            return
        try:
            o = json.loads(line)
        except ValueError:
            if parse_error is None:
                parse_error = {"line": line_no, "parsed_before": parse_ok_count}
            return
        parse_ok_count += 1
        if len(raw) + 1 <= IMAGE_RECORD_LIMIT and isinstance(o, dict):
            state["images"].extend(_image_refs(o, image_offset))
        _mcp_evidence(o, mcp_seen)
        ts = o.get("timestamp")
        record_id = _search_record_key(o, image_offset)
        if ts:
            t_first = t_first or ts
            t_last = ts
        if isinstance(o.get("cwd"), str) and o["cwd"] and not meta.get("first_cwd"):
            meta["first_cwd"] = o["cwd"]
        for k in ("cwd", "gitBranch", "version", "sessionId",
                  "entrypoint", "aiTitle", "customTitle"):
            if o.get(k):
                meta[k] = o[k]  # last value wins
        if o.get("type") in ("file-history-snapshot", "file-history-delta"):
            state["plan_backups"].extend(plans.backup_events(o, cwd=meta.get("cwd")))
            return
        r_ = o.get("toolUseResult")
        if isinstance(r_, dict) and r_.get("agentId") and r_.get("description"):
            hb_desc[r_["agentId"]] = r_["description"]   # the Agent call's short label (heartbeat by_agent)
        if o.get("type") == "cost-state":
            tc_ = o.get("totalCostUSD")
            cost_state = {"usd": tc_ if isinstance(tc_, (int, float)) and not isinstance(tc_, bool) else None,
                          "unknown": bool(o.get("hasUnknownModelCost"))}
        q = _queued_prompt(o)
        if q:
            if is_bob_line(q):
                requests.append({"t": ts, "id": record_id, "text": q[:8000], "from_tracker": True})
            elif _prompt_kept(q):
                requests.append({"t": ts, "id": record_id, "text": q[:8000]})
                collect_prs(prs, q, ts)
            return
        delivered = _agent_report(o)
        if delivered:
            aid, name, tid, report, via, report_ts, desc = delivered
            aid = aid if isinstance(aid, str) else ""
            tid = tid if isinstance(tid, str) else ""
            if via != "notification" or (aid and (aid in hb_desc or desc)):
                add_agent_report(report_ts, report, aid, name,
                                 desc or agent_desc.get(tid) or hb_desc.get(aid, ""), via)
            return
        msg = o.get("message")
        if not isinstance(msg, dict):
            return
        u = msg.get("usage") or {}
        mid = msg.get("id")
        if u:
            cost_last[mid or ("_%d" % line_no)] = (msg.get("model"), u.get("speed"), u)
            cost_state = None
        ep = None     # this line's epoch, computed at most once and only when something needs it
        if u and not (mid and mid in seen_mid):
            if mid:
                seen_mid.add(mid)
            usage_mix_add(mix, u)
            tok_in += ((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                       + (u.get("cache_creation_input_tokens") or 0))
            tok_out += u.get("output_tokens") or 0
            ep = _ts_epoch(ts)
            if ep and real_model(msg.get('model')):
                state['ctx_points'].append((ep, _ctx_occupancy(u)))
            hb_turns.append((ep, real_model(msg.get("model")) or "") + _hb_usage(u) + ("",))
        if u:  # a real usage block (not the {} default) -> this turn's occupancy; last one wins
            ctx_current = _ctx_occupancy(u)
        mv = real_model(msg.get("model"))   # latest real model wins; a client-side error's
        if mv:                              # "<synthetic>" sentinel never overwrites (real_model)
            meta["model"] = mv
        if o.get("effort"):  # top-level sibling of "message", not nested in it; last value wins
            meta["effort"] = o["effort"]
        content = msg.get("content")
        # user prompts arrive as a plain string, OR — when the message carries an
        # image/paste/slash-command — as a LIST of blocks (text + maybe image).
        # Skill/command expansions are separate user messages tagged isMeta; tool
        # returns are tool_result blocks. Capture the real typed text from either
        # shape; let tool_result lists fall through to the block loop below.
        if msg.get("role") == "user":
            is_toolresult = isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
            if not is_toolresult:
                # isMeta tags injected system text — skill reloads, /context output,
                # command re-invocations — in EITHER string or list shape; never a prompt.
                if o.get("isMeta"):
                    s = ""
                elif isinstance(content, str):
                    s = content.strip()
                elif isinstance(content, list):
                    s = "\n".join(b.get("text", "") for b in content
                                  if isinstance(b, dict) and b.get("type") == "text").strip()
                else:
                    s = ""
                if s.startswith("<") and "<command-name>" in s:   # slash command -> the "/foo args" typed
                    s = _slash_prompt(s)
                if is_bob_line(s):
                    requests.append({"t": ts, "id": record_id, "text": s[:8000], "from_tracker": True})
                elif _prompt_kept(s):
                    requests.append({"t": ts, "id": record_id, "text": s[:8000]})  # full prompt; list clamps preview
                    collect_prs(prs, s, ts)                        # a PR pasted into a prompt counts
                return
        if not isinstance(content, list):
            return
        first_text = True
        for index, b in enumerate(content):
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            # narration is the ASSISTANT's own words only — a user-role list carries
            # injected skill/command/tool text ("Base directory for this skill: …"),
            # which is not conversation and must not leak into the Narration panel.
            if bt == "text" and b.get("text", "").strip() and o.get("type") == "assistant":
                txt = b["text"].strip()
                if not txt.startswith("<"):  # skip command/system echoes
                    text_last = txt
                    narrative.append({"t": ts, "id": _reply_key(record_id, index, first_text),
                                      "text": txt[:NARRATION_CAP]})
                    first_text = False
                    collect_prs(prs, txt, ts, narr=True)      # PR links Claude prints in its narration
            elif bt == "tool_result":
                rid = b.get("tool_use_id")
                if o.get("type") == "user" and rid in agent_desc and isinstance(r_, dict) and r_.get("status") == "completed":
                    report = _agent_result_report(r_)
                    aid = r_.get("agentId") or ""
                    add_agent_report(ts, report, aid, r_.get("agentType"), agent_desc[rid] or hb_desc.get(aid, ""), "result")
                if rid in use_t:                               # heartbeat: tool busy interval
                    nm, e0 = use_t.pop(rid)
                    if ep is None:
                        ep = _ts_epoch(ts)
                    if e0 > 0 and ep > 0:
                        hb_iv.setdefault(nm, []).append((e0, ep))
                if b.get("is_error"):
                    errors_by_id[rid] = True
                cc = b.get("content")                          # command output: gh prints the PR URL here
                rtext = cc if isinstance(cc, str) else (json.dumps(cc) if cc else "")
                if rid in bash_cmd_text:                       # latest REAL Bash result wins, whole-file version
                    if b.get("is_error"):
                        if _is_real_bash_error(rtext):
                            fail_cmd = bash_cmd_text[rid]
                        # else: Claude Code's own guard refused it -- not a real failure, see
                        # _is_real_bash_error; leave fail_cmd as it was
                    else:
                        fail_cmd = None
                if rid in asks and o.get("type") not in _BLOB_TYPES:  # the user's answer to an AskUserQuestion
                    if b.get("is_error"):                      # declined / interrupted: never show tool boilerplate
                        m = re.search(r"the user said:\s*(.*?)(?:\n\s*\n|$)", rtext, re.S)
                        asks[rid]["answer"] = (
                            "Declined" + (" \u2014 " + m.group(1).strip()[:500] if m and m.group(1).strip() else "")
                            if rtext.startswith("The user doesn't want to proceed") else "No answer recorded")
                        asks[rid]["open"] = False
                    else:
                        a = re.sub(r"^(?:Your questions have been answered:|The user answered:)\s*", "", rtext)
                        a = re.sub(r"\.?\s*(?:You can now continue with these answers in mind\.|Read the answers carefully\b.*)\s*$",
                                   "", a, flags=re.S).strip()
                        asks[rid]["answer"] = a[:2000]
                        asks[rid]["open"] = False
                        tur = o.get("toolUseResult")
                        ans = tur.get("answers") if isinstance(tur, dict) else None
                        ann = tur.get("annotations") if isinstance(tur, dict) else None
                        by_q = {str(k)[:500]: v for k, v in ans.items()} if isinstance(ans, dict) else {}
                        for q in asks[rid]["questions"]:
                            v = by_q.get(q["q"])
                            if isinstance(v, list):
                                v = ", ".join(str(x) for x in v)           # multiSelect
                            if isinstance(v, str) and v:
                                n = (ann.get(q["q"]) if isinstance(ann, dict) else None) or {}
                                n = n.get("notes") if isinstance(n, dict) else None
                                if isinstance(n, str) and n.strip():
                                    v = v + " \u2014 notes: " + n.strip()[:300]  # the user's own note
                                q["answer"] = v[:500]
                        got = [q["answer"] for q in asks[rid]["questions"] if q.get("answer")]
                        if got:                                        # show the answers, not the raw "q"="a" pair
                            asks[rid]["answer"] = "; ".join(got)[:2000]
                if rid in task_creates:                    # resolve the id TaskCreate's own input never carries
                    d = task_creates.pop(rid, None)
                    m = _TASK_CREATE_ID_RE.search(rtext)
                    if m and d and m.group(1) not in task_defs:
                        task_defs[m.group(1)] = d
                        task_order.append(m.group(1))
                if rid in art_ids and not b.get("is_error"):
                    collect_artifacts(arts, b.get("content"), ts)
                collect_prs(prs, rtext, ts, rid in pr_create_ids)
                note_pr_states(pr_states, rtext)          # git-log "Merge pull request #N" etc.
            elif bt == "tool_use":
                name = b.get("name")
                inp = b.get("input") or {}
                bid = b.get("id")
                if name:                                      # heartbeat: one call + its start time
                    if ep is None:
                        ep = _ts_epoch(ts)
                    hb_calls.append((ep, name, ""))
                    use_t[bid] = (name, ep)
                if name and "create_pull_request" in name:   # GitHub MCP: result URL is a created PR
                    pr_create_ids.add(bid)
                if name and ART_TOOL_RE.match(name):
                    art_ids.add(bid)
                if name and "merge_pull_request" in name:     # GitHub MCP merge → that PR is merged
                    pn = inp.get("pullNumber") or inp.get("pull_number")
                    if pn:
                        pr_states[str(pn)] = "merged"
                if name == "TodoWrite":
                    todos = inp.get("todos", todos)
                elif name == "TaskCreate":
                    # the assigned id isn't in this input at all — only in the tool_result
                    # ("Task #N created successfully"), resolved in the tool_result branch above
                    subj = inp.get("subject") or inp.get("content")
                    af = inp.get("activeForm")
                    desc = inp.get("description")
                    subj = subj[:2000] if isinstance(subj, str) else ""
                    if subj:  # a create with no usable subject can't be replayed as a todo
                        task_creates[bid] = {
                            "content": subj,
                            "activeForm": af[:2000] if isinstance(af, str) else "",
                            "desc": desc[:4000] if isinstance(desc, str) else "",
                        }
                elif name == "TaskUpdate":
                    tid, st = str(inp.get("taskId") or ""), (inp.get("status") or "").lower()
                    norm = _TSTATUS.get(st)
                    if tid and norm:
                        task_status[tid] = norm            # last TaskUpdate wins — reconstructed-todo status
                    if tid and st in ("in_progress", "completed"):
                        tt = task_times.setdefault(tid, {"started": None, "ended": None})
                        if st == "in_progress" and tt["started"] is None:
                            tt["started"] = ts             # first activation only
                        elif st == "completed":
                            tt["ended"] = ts               # latest completion wins
                elif name == "Write":
                    # isinstance guard on every file_path below: `inp` is model-authored
                    # JSON, so a malformed `file_path` can be a list/dict. These paths are
                    # used as DICT KEYS, and an unhashable one raised TypeError all the way
                    # out to a 500 on /api/session. Drop the malformed entry at ingestion --
                    # the trust boundary -- rather than letting it poison the shared shape.
                    fp = inp.get("file_path")
                    if fp and isinstance(fp, str):
                        e = files.setdefault(fp, {"path": fp, "ops": 0, "created": True})
                        e["ops"] += 1; e["last"] = ts; e["created"] = True
                    pev = plans.plan_event("Write", inp, ts, cwd=o.get("cwd")) \
                        if o.get("type") not in _BLOB_TYPES else None
                    if pev:
                        pev["id"] = bid
                        state["plan_events"].append(pev)
                elif name in EDIT_TOOLS:
                    fp = inp.get("file_path") or inp.get("notebook_path")
                    if fp and isinstance(fp, str):
                        e = files.setdefault(fp, {"path": fp, "ops": 0, "created": False})
                        e["ops"] += 1; e["last"] = ts
                    pev = plans.plan_event(name if name in ("Edit", "MultiEdit") else "Edit",
                                           inp, ts, cwd=o.get("cwd")) \
                        if o.get("type") not in _BLOB_TYPES else None
                    if pev:
                        pev["id"] = bid
                        state["plan_events"].append(pev)
                elif name == "Read":
                    fp = inp.get("file_path")
                    if fp and isinstance(fp, str):
                        reads[fp] = ts
                elif name == "Bash":
                    c = inp.get("command", "")
                    k = cmd_kind(c)
                    cmds.append({"id": bid, "t": ts, "cmd": c[:200], "kind": k})
                    if c:
                        bash_cmd_text[bid] = c[:60]  # for fail_cmd above, same [:60] as _tail_scan's
                    pev = plans.plan_event("Bash", inp, ts, cwd=o.get("cwd")) \
                        if o.get("type") not in _BLOB_TYPES else None
                    if pev:
                        pev["id"] = bid
                        state["plan_events"].append(pev)
                    if PR_CREATE_RE.search(c):       # its result URL is a created PR
                        pr_create_ids.add(bid)
                    collect_prs(prs, c, ts)                    # a command's PR ref alone isn't "worked on"
                    note_pr_states(pr_states, c)               # `gh pr merge/close N`
                    if k == "commit":
                        m = COMMIT_MSG_RE.search(c)
                        commits.append({"t": ts, "msg": (m.group(2) if m else c)[:120]})
                elif name in ("Grep", "Glob"):
                    n_search += 1
                elif name in ("Task", "Agent"):    # the tool was renamed Task -> Agent; both occur in logs
                    if o.get("type") == "assistant" and bid:
                        agent_desc[bid] = inp.get("description") or ""
                    agents.append({"t": ts, "type": inp.get("subagent_type") or "agent",
                                   "desc": (inp.get("description") or "")[:80],
                                   "tool": name,
                                   # this is a DISPATCH record (the Agent/Task tool_use itself),
                                   # with no linkage to whichever transcript file the
                                   # spawned subagent actually wrote (unlike agents_bg,
                                   # which parses that file directly). Its input can carry a
                                   # requested model ALIAS ("opus"), not a resolved model id --
                                   # so `model` stays honestly "", never a guess (the agents_bg
                                   # rows carry model_req / model_label for that).
                                   "model": ""})
                elif name == "AskUserQuestion" and o.get("type") not in _BLOB_TYPES:                # a decision the session asked the user for
                    qs = [{"q": (q.get("question") or "")[:500], "header": (q.get("header") or "")[:40],
                           "options": [(o.get("label") or "")[:120] for o in (q.get("options") or [])
                                       if isinstance(o, dict)]}
                          for q in (inp.get("questions") or []) if isinstance(q, dict)]
                    asks[bid] = {"id": bid, "t": ts, "open": True, "answer": "", "questions": qs}
    finally:
        current = locals()
        state.update({k: current[k] for k in _TP_STATE_KEYS})
        state["line_no"] = line_no


def _tp_finish(st):
    for cmd in st["cmds"]:
        cmd["ok"] = not st["errors_by_id"].get(cmd["id"], False)
    st["tests"] = [cmd for cmd in st["cmds"] if cmd["kind"] == "test"]
    st["cost_tok"] = _cost_acc(st["cost_last"])
    st["context_series"] = context_series(st["ctx_points"])
    out = {k: st[k] for k in _PASS_NAMES}
    # A plan write whose tool_result errored (rejected, or an Edit that failed) never reached disk.
    errs = st["errors_by_id"]
    out["plan_events"] = [e for e in st["plan_events"] if not errs.get(e.get("id"))]
    return out


_TP_FOLD = Fold(_tp_init, _tp_step, _tp_finish)


def _transcript_pass(path):
    return fold_full(path, _TP_FOLD)


def _profiled_transcript(path):
    if not config.BOB_PROFILE_PASS:
        return file_fold("claude.transcript.v2", path, _TP_FOLD)
    start = time.perf_counter()
    try:
        return file_fold("claude.transcript.v2", path, _TP_FOLD)
    finally:
        mode = fold_last_event() or 'unknown'
        count = int(mode == 'full')
        elapsed_ms = (time.perf_counter() - start) * 1000
        print("transcript-pass runs=%d mode=%s elapsed_ms=%.1f" % (count, mode, elapsed_ms), file=sys.stderr)


def parse_session(path):
    _p = _profiled_transcript(path)
    (agents, arts, asks, cmds, commits, cost_state, cost_tok, context_series, ctx_current, fail_cmd, files, hb_calls, hb_desc, hb_iv, hb_turns,
     meta, mcp_seen, mix, n_search, narrative, parse_error, report_seen, pr_states, prs, reads, requests, t_first, t_last,
     task_defs, task_order, task_status, task_times, tests, text_last, todos, tok_in, tok_out, images, \
        plan_events, plan_backups) = (_p[k] for k in _PASS_NAMES)
    # The cached pass is shared: never mutate it. The detail owns its own lists.
    plan_events = list(plan_events)
    plan_backups = list(plan_backups)
    sid = meta.get("sessionId") or os.path.basename(path)[:-6]
    # Ledger is advisory and live, not part of the cached transcript pass. Avoid
    # assigning a provenance when duplicate text makes a hash match ambiguous.
    requests = [dict(r) for r in requests]
    ledger = load_ledger()
    for request in requests:
        if not request.get("from_tracker"):
            continue
        text = strip_line_prefix(request.get("text", "")) or ""
        # Stop-hook notes carry a queue-count suffix; it was not part of the
        # original note hashed in the ledger. Consider both interpretations and
        # only report provenance when exactly one ledger entry matches.
        variants = {text, re.sub(r" \(\d+ more queued\)$", "", text)}
        matches = [r for r in ledger if r.get("sid") == sid and any(
            r.get("sha") == hashlib.sha1(v.encode("utf-8")).hexdigest()[:16]
            and r.get("head") == v[:120] for v in variants)]
        if len(matches) == 1:
            request["via"] = matches[0].get("via")
            request["at"] = matches[0].get("at")
    tasks = load_tasks(sid)  # newer sessions use the task store, not in-transcript TodoWrite
    # Reconstructed from the TaskCreate/TaskUpdate calls just walked above — the fallback for
    # when the task store has been pruned (Claude Code deletes ~/.claude/tasks/<sid>/*.json
    # after ~2 days) or is only partially populated. `id` matches the store's own file-stem
    # convention exactly (TaskUpdate's own taskId == the ordinal in "Task #N created
    # successfully", which is the same ordinal the store stamps as <n>.json), so the
    # started_at/ended_at join a few lines down (keyed on todo["id"]) works unchanged
    # whichever source `todos` ends up from.
    recon = [{"content": task_defs[tid]["content"],
              "status": task_status.get(tid, "pending"),
              "activeForm": task_defs[tid]["activeForm"] or task_defs[tid]["content"],
              "desc": task_defs[tid]["desc"],
              "id": tid}
             for tid in task_order if tid in task_defs]
    if len(recon) > len(tasks):
        todos = recon
    elif tasks:
        todos = tasks
    # A malformed TodoWrite can set `todos` to a non-list (seen: the string "[]") or a
    # list with stray non-dict entries; keep only dict todos so one bad session can't
    # crash the parse (which closed the socket -> a 502 through a tunnel on every poll).
    todos = [t for t in todos if isinstance(t, dict)] if isinstance(todos, list) else []
    # Time-proportional progress-spine segments (per todo): started_at/ended_at, epoch seconds,
    # from the TaskUpdate transitions collected above -- joined by the task-store id load_tasks()
    # now stamps on each todo. Claude Code prunes ~/.claude/tasks/<sid>/*.json after roughly two
    # days, so load_tasks() returns nothing for most older sessions -- both the todo list and its
    # timings go empty then, even though the transcript still has the full TaskCreate/TaskUpdate
    # history; this code path keys off the task store, not the transcript. ended_at is only
    # trusted while the todo's OWN current status still says completed, so a task that was
    # reopened after an earlier completion can't show a stale "ended" time for work that isn't
    # actually done.
    for t in todos:
        tt = task_times.get(t.get("id") or "")
        t["started_at"] = _ts_epoch(tt["started"]) if tt and tt["started"] and t.get("status") in ("in_progress", "completed") else None
        t["ended_at"] = _ts_epoch(tt["ended"]) if tt and tt["ended"] and t.get("status") == "completed" else None
    done_todos = [t for t in todos if t.get("status") == "completed"]
    hb_ag = {"turns": hb_turns, "calls": hb_calls, "iv": hb_iv, "labels": {}}   # parse_agents appends who=aid rows
    agent_cost = {"tok": {}, "per": []}
    hs = _host_start(os.path.basename(path)[:-6])
    try:
        bg_tasks = _bg_tasks(path, hs)
    except (OSError, UnicodeError):
        bg_tasks = []
    open_by = {}
    for t in bg_tasks:
        if t["running"] and t["agent"]:
            open_by.setdefault(t["agent"], []).append(t["id"])
    agent_reports = []
    agent_plan_events = []
    agents_bg, newest_agent, agent_files, agent_prs, agent_pr_states = parse_agents(
        path, hb_ag, agent_cost, hs, open_by, arts, agent_reports, mix,
        plan_events=agent_plan_events)
    plan_events.extend(agent_plan_events)
    plan_events.sort(key=lambda e: _ts_epoch(e.get("t")) or 0)
    # The parent pass is cached: merge into fresh collections and deduplicate by full text.
    narrative = list(narrative)
    seen = set(report_seen)
    for ts, text, aid, name, desc, via in agent_reports:
        if not isinstance(text, str) or not text.strip() or _HANDBACK_POINTER_RE.search(text):
            continue
        key = _agent_report_key(aid, text)
        if key in seen:
            continue
        seen.add(key)
        entry = {"t": ts, "text": text.strip()[:NARRATION_CAP], "id": f"a:{aid}:{ts}",
                 "from_agent": {"aid": aid, "name": name or "", "desc": desc or "", "via": via}}
        ep = _ts_epoch(ts) if ts else 0
        pos = next((i for i, n in enumerate(narrative) if ep and n.get("t") and _ts_epoch(n["t"]) > ep), len(narrative))
        narrative.insert(pos, entry)
    for aid_, d_ in hb_desc.items():   # prefer the short Agent description over the prompt-prefix label
        if aid_ in hb_ag["labels"] and " ".join(d_.split()):
            hb_ag["labels"][aid_] = (" ".join(d_.split())[:60], hb_ag["labels"][aid_][1])
    # merge PRs a background agent generated into the session's prs (created stickies, agent-flagged),
    # so a PR opened by a subagent shows in the panel instead of vanishing with the subagent.
    for url, ae in agent_prs.items():
        e = prs.get(url)
        if not e:
            prs[url] = ae
            continue
        if ae["created"]:
            e["created"] = True
        if ae.get("narr"):
            e["narr"] = True
        e["agent"] = True
        if ae["t"] and (not e["t"] or ae["t"] > e["t"]):
            e["t"] = ae["t"]
    for n, stt in agent_pr_states.items():
        if pr_states.get(n) != "merged":   # a main-session "merged" wins; else take the agent's signal
            pr_states[n] = stt
    # merge background-agent file edits into the shared files shape so they show in
    # the Files panel (and the counts) — e.g. an agent editing inside a worktree.
    for fp, ae in agent_files.items():
        e = files.setdefault(fp, {"path": fp, "ops": 0, "created": ae["created"]})
        e["ops"] += ae["ops"]
        if ae.get("last") and (not e.get("last") or ae["last"] > e["last"]):
            e["last"] = ae["last"]
        if ae["created"]:
            e["created"] = True
        e["agent"] = True     # a background agent created/updated it — mark it even if the main session also touched it
    shells = parse_shells(path, hs, bg_tasks)
    meta["title"] = (load_titles().get(sid) or meta.get("customTitle") or meta.get("aiTitle")
                     or next((_short_title(r["text"]) for r in requests if not r.get("from_tracker")), ""))
    # Anti-drift: the detail view's "is this session working" glow must agree with the
    # board/rail's, which reads list_sessions()'s `ended` (sidebar ✅). That field comes
    # from _session_meta -> _tail_scan's tail-based rule (last real turn was the assistant
    # finishing, and no question is left open) -- reuse that SAME cached-by-mtime call here
    # instead of a second, divergent guess (the client used to infer it from todo status,
    # which is wrong for both a live session with no todos and an ended one with a stale
    # in_progress todo). Never throws: _session_meta/_tail_scan both guard OSError and
    # always return a bool.
    meta["ended"] = _session_meta(path)["ended"]
    st = os.stat(path)
    job_blocked = _blocked_jobs()
    wait = live_waits().get(sid)
    decisions = list(asks.values())
    if wait and wait["for"] == "permission prompt":
        from datetime import datetime, timezone
        try:
            t = datetime.fromtimestamp(wait["since"], timezone.utc).isoformat() if wait["since"] else ""
        except (OverflowError, OSError, ValueError):
            t = ""
        calls, _ = pending_calls(sid, path, wait)
        call, n = _named_permission(calls)
        dec = permission_decision(t, call, n, calls, legacy=pending_permission(sid, path, wait, True))
        dec["id"] = call["id"] if call else ""
        decisions.append(dec)
    result = {
        "meta": meta,
        "todos": todos,
        # Claude's started_at/ended_at above come from an exact taskId join (task-store
        # file stem == TaskUpdate's own taskId) -- authoritative, unlike Auggie/Augment's
        # name-matched approximation. Always a bool, even with no todos at all, so the UI
        # never has to special-case a provider to know whether to show an "approximate" label.
        "todo_times_approximate": todo_times_approximate("claude"),
        # Deep links: an opaque, session-salted ref per file, never the path in a URL.
        "files": [dict(f, ref=path_ref(sid, "file", f.get("path") or ""))
                  for f in sorted(files.values(), key=lambda x: x.get("last") or "", reverse=True)],
        "reads": [{"path": p, "t": t} for p, t in
                  sorted(reads.items(), key=lambda kv: kv[1] or "", reverse=True)],
        "commands": cmds[-60:][::-1],
        "commits": commits[::-1],
        "tests": tests[::-1],
        "requests": requests,
        "agents": agents[::-1],
        "agents_bg": agents_bg,
        "agent_sessions": child_agent_sessions(os.path.basename(path)[:-6], os.path.dirname(path)),  # agents this session originated — click to open
        "shells": shells,
        # open decisions first, then most-recent — so a pending question is at the top
        "decisions": sorted(decisions, key=lambda a: (a["open"], a["t"] or ""), reverse=True),
        "waiting": any(a["open"] for a in asks.values()) or sid in job_blocked or bool(wait),
        # board "failing" tile signal (ext_cr_board.js's sessionState()), SAME field name as
        # the list dict (see list_sessions/registry.all_sessions) so board and detail derive
        # "failing" off one field -- off the WHOLE transcript here instead of just the tail,
        # same filter (_is_real_bash_error) as the list-level derivation. Honestly None when
        # nothing really failed, never omitted.
        "fail_cmd": fail_cmd,
        # Degraded-transcript signal (design_handoff_control_room/04, "Something broke":
        # "Couldn't read this session — The transcript exists but a line failed to parse.
        # Everything before it is shown."). None when every line in the main transcript
        # parsed cleanly; otherwise {"line": <1-based line number of the FIRST bad line>,
        # "parsed_before": <records successfully parsed before it>} -- parsing itself is
        # UNCHANGED (still skips the bad line and keeps every good record, before AND
        # after it), this only reports that it happened. Honestly None, never omitted --
        # same always-present rule as fail_cmd above.
        "parse_error": parse_error,
        "images": images,
        "artifacts": artifacts_sorted(arts),
        "prs": [p for p in prs_sorted(prs, pr_states) if pr_worked(p, meta.get("cwd"))],   # created or worked-on, not prompt-only references
        "narrative": narrative[::-1],   # full, newest-first; /api/session pages it, /api/narration serves the tail
        "message": text_last[:2000],
        "tokens": {"in": tok_in, "out": tok_out},
        # the background job (~/.claude/jobs/<sid8>/state.json) this session is, or None; see job_for
        "job": job_for(sid, _live_daemon_shorts()),
        "mcp": mcp_state(mcp_seen, hs, meta.get("entrypoint")),
        # $ burned: main transcript + its background agents (list-price recompute), plus Claude Code's own
        # exit-time figure when one trails the last usage line. See util.cost_summary for the shape.
        "cost": cost_summary(cost_tok, agent_cost["tok"], agent_cost["per"], reported=cost_state),
        "usage_mix": usage_mix_result(mix),
        # current context occupancy (this turn), not cumulative — Claude's JSONL usage
        # blocks never state a context-window size, so `limit`/`pct` stay honestly None.
        "context": context_window(ctx_current, None),
        "context_series": context_series,
        "counts": {
            "done": len(done_todos), "todos": len(todos),
            "created": sum(1 for f in files.values() if f.get("created")),
            "edited": sum(1 for f in files.values() if not f.get("created")),
            "read": len(reads), "commits": len(commits),
            "tests": len(tests), "tests_failed": sum(1 for t in tests if not t["ok"]),
            "errors": sum(1 for c in cmds if not c["ok"]),
            "agents": len(agents), "searches": n_search,
        },
        "mtime": max(st.st_mtime, newest_agent),  # background agents keep it "live"
        "now": time.time(),
        "notes": load_notes().get(os.path.basename(path)[:-6], []),
        # Claude Code's hooks can drain /api/notes/next — at a turn end while it's live, at the
        # next prompt/resume once it's idle. Which one is the server's call, not the client's.
        "push_when": push_when(True, max(st.st_mtime, newest_agent), time.time()),
    }
    # Plan view: the file on disk is the body (a plan edited outside the session wins);
    # the transcript/backups explain its revisions. Built before the overview so the
    # "Now: plan awaiting your review" line sees the same server-owned status.
    result["plan"] = plans.build(sid, plan_events, plan_backups, requests, result["files"])
    result["overview"] = build_overview(result, todos, result["files"], cmds, commits,
                                         tests, agents, requests, narrative, agents_bg,
                                         time.time() - result["mtime"], t_first, t_last,
                                         plan=result["plan"])
    if sid in job_blocked:     # the detail banner reads overview.now; show the job's question, not the last narration
        result["overview"]["now"] = "⧖ " + now_phrase(job_blocked[sid])
    result["heartbeat"] = build_heartbeat(hb_turns, hb_calls, hb_iv, hb_ag["labels"])
    return result


def _usage_line_events(row, line_no, line_start, pending):
    """Extract only usage, tool, duration and image metadata from one record."""
    events = []
    epoch = _ts_epoch(row.get('timestamp'))
    # P1: remember the last requested model so a following isApiErrorMessage line can be
    # attributed to it, and hand the request itself to the durable `lastreq` rollup.
    if row.get('type') == 'api-request':
        params = row.get('params') if isinstance(row, dict) else None
        model = params.get('model') if isinstance(params, dict) else None
        if isinstance(model, str) and config.MIX_ID_RE.match(model):
            pending['last_model'] = model
            events.append({'kind': 'lastreq', 'time': epoch, 'model': model})
        return events
    if row.get('isApiErrorMessage') is True:
        ap = row.get('apiErrorParams')
        text = (ap.get('server_message') if isinstance(ap, dict) else None) or ''
        cls = api_error_class(row.get('apiErrorStatus'), row.get('error'), text)
        # `text` is read only to classify and is deliberately dropped here: never stored or
        # logged. `status` stays raw (an int, or None for a connection failure).
        events.append({'kind': 'apierr', 'time': epoch,
                       'model': pending.get('last_model') or '',
                       'status': row.get('apiErrorStatus'), 'cls': cls})
    msg = row.get('message')
    if row.get('type') == 'system' and row.get('subtype') == 'turn_duration':
        duration = row.get('durationMs')
        if epoch and isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
            events.append({'kind': 'span', 't0': epoch - duration / 1000, 't1': epoch})
    if not isinstance(msg, dict):
        return events
    usage = msg.get('usage')
    if isinstance(usage, dict) and usage and real_model(msg.get('model')):
        safe = {key: usage_number(usage.get(key)) for key in ('input_tokens', 'output_tokens',
                'cache_creation_input_tokens', 'cache_read_input_tokens')}
        cache = usage.get('cache_creation')
        if isinstance(cache, dict):
            safe['cache_creation'] = {key: usage_number(cache.get(key)) for key in
                                      ('ephemeral_5m_input_tokens', 'ephemeral_1h_input_tokens')}
        details = usage.get('output_tokens_details')
        if isinstance(details, dict):
            safe['output_tokens_details'] = {'thinking_tokens': usage_number(details.get('thinking_tokens'))}
        mid = usage_identifier(msg.get('id')) or '_%d' % line_no
        speed = usage.get('speed')
        speed = 'standard' if speed in (None, 'standard') else 'fast'
        events.append({'kind': 'usage', 'mid': mid, 'time': epoch,
                       'model': usage_identifier(msg.get('model')), 'speed': speed, 'usage': safe})
    content = msg.get('content')
    if not isinstance(content, list):
        return events
    uses = pending.setdefault('uses', {})
    for index, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        typ = block.get('type')
        if typ == 'image':
            source = block.get('source') or {}
            media = source.get('media_type') if isinstance(source, dict) else None
            media = media if media in ('image/png', 'image/jpeg', 'image/gif', 'image/webp') else ''
            events.append({'kind': 'image', 'time': epoch, 'media': media, 'ref': [line_start, index]})
        elif typ == 'tool_use' and block.get('name'):
            name = usage_identifier(block['name'])
            if not name:
                continue
            server = name.split('__', 2)[1] if name.startswith('mcp__') and len(name.split('__', 2)) == 3 else ''
            events.append({'kind': 'tool', 'name': name, 'server': server, 'time': epoch})
            inp = block.get('input') or {}
            identifier = usage_identifier(block.get('id'))
            if identifier and ART_TOOL_RE.match(name):
                uses[identifier] = {'time': epoch, 'art': 1}
            elif name == 'Bash' and isinstance(inp, dict) and identifier:
                command = inp.get('command')
                start = {'time': epoch, 'head': cmd_kind(command if isinstance(command, str) else '')}
                tp = plans.plan_target('Bash', inp, row.get('cwd'))
                if tp:
                    start['plan'] = tp
                uses[identifier] = start
            elif name in ('Write', 'Edit', 'MultiEdit') and isinstance(inp, dict) and identifier:
                tp = plans.plan_target(name, inp, row.get('cwd'))
                if tp:
                    uses[identifier] = {'time': epoch, 'plan': tp}
        elif typ == 'tool_result':
            start = uses.pop(usage_identifier(block.get('tool_use_id')), None)
            if start is not None:
                if start.get('plan') and not block.get('is_error'):
                    events.append({'kind': 'plan', 'path': start['plan'], 'time': start['time']})
                if start.get('art'):
                    if not block.get('is_error'):
                        for entry in artifact_entries(block.get('content'), epoch):
                            events.append({'kind': 'artifact', 'time': start['time'],
                                           'slug': entry['slug'], 'title': entry['title'],
                                           'url': entry['url'], 'at': entry['at']})
                    continue
                if 'head' not in start:
                    continue
                content_text = block.get('content')
                text = content_text if isinstance(content_text, str) else (json.dumps(content_text) if content_text else '')
                duration = (epoch - start['time']) * 1000 if epoch and start['time'] else None
                events.append({'kind': 'command', 'time': start['time'], 'dur_ms': duration,
                               'head': start['head'], 'err': bool(block.get('is_error') and _is_real_bash_error(text))})
    return events


def _usage_events_claude(path, offset, pending, max_bytes, deadline, record_budget):
    """Advance over complete lines, or skip an oversized one by offsets only."""
    st = os.stat(path)
    if st.st_size < offset:
        return 0, {}, [], True
    pending = dict(pending or {})
    pending['uses'] = dict(pending.get('uses') or {})
    number = int(pending.get('line_no') or 0)
    remaining = max(0, int(max_bytes))
    deadline = deadline if deadline is not None else time.monotonic() + 2
    events = []
    with open(path, 'rb') as fh:
        if 'skip_start' in pending:
            fh.seek(offset)
            while remaining > 0 and offset < st.st_size and time.monotonic() < deadline:
                part = fh.read(min(remaining, st.st_size - offset, 1 << 20))
                if not part:
                    break
                remaining -= len(part)
                end = part.find(b'\n')
                if end < 0:
                    offset += len(part)
                    continue
                offset += end + 1
                origin = pending.pop('skip_start')
                events.append({'kind': 'oversized', 'offset': origin, 'size': offset - origin})
                number += 1
                break
            if 'skip_start' in pending:
                pending['line_no'] = number
                return offset, pending, events, False
        start = committed = offset
        lines = complete_lines(fh, start, min(st.st_size, start + remaining))
        fragment = None
        while True:
            try:
                raw, end = next(lines)
            except StopIteration as stop:
                fragment = stop.value
                break
            if time.monotonic() >= deadline:
                break
            number += 1
            try:
                row = json.loads(raw.decode('utf-8'))
                if isinstance(row, dict) and row.get('type') not in _BLOB_TYPES:
                    events.extend(_usage_line_events(row, number, committed, pending))
            except (ValueError, UnicodeError):
                pass
            committed = end
        if fragment and len(fragment) >= record_budget and st.st_size - committed > record_budget:
            pending['skip_start'] = committed
            committed += len(fragment)
        pending['line_no'] = number
        return committed, pending, events, False


def _image_refs(row, offset):
    message = row.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    refs = []
    def add(block, ref, origin):
        if not isinstance(block, dict) or block.get("type") != "image":
            return
        source = block.get("source")
        if not isinstance(source, dict) or source.get("type") != "base64":
            return
        item = image_metadata(str(offset) + ":" + ref, row.get("timestamp"),
                              source.get("media_type"), source.get("data"), origin)
        if item is not None:
            refs.append(item)
    for i, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        if row.get("type") == "user":
            add(block, str(i), "user")
        if block.get("type") == "tool_result" and isinstance(block.get("content"), list):
            for j, child in enumerate(block["content"]):
                add(child, str(i) + "." + str(j), "tool")
    return refs

def _image_at(path, ref):
    match = re.fullmatch(r"(0|[1-9][0-9]{0,18}):(0|[1-9][0-9]{0,8})(?:\.(0|[1-9][0-9]{0,8}))?", ref or "")
    if not match or not image_safe_path(path, config.PROJECTS):
        return None
    try:
        offset, i = int(match[1]), int(match[2])
        with open(path, "rb") as fh:
            if offset:
                fh.seek(offset - 1)
                if fh.read(1) != b"\n":
                    return None
            fh.seek(offset)
            line = fh.readline(IMAGE_RECORD_LIMIT + 1)
        if not line or len(line.removesuffix(b'\n')) + 1 > IMAGE_RECORD_LIMIT:
            return None
        row = json.loads(line)
        content = row["message"]["content"]
        block = content[i]
        if match[3] is not None:
            if block.get("type") != "tool_result": return None
            block = block["content"][int(match[3])]
        elif row.get("type") != "user":
            return None
        if not isinstance(block, dict) or block.get("type") != "image": return None
        source = block.get("source")
        if not isinstance(source, dict) or source.get("type") != "base64": return None
        return image_decode(source.get("media_type"), source.get("data"))
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


class ClaudeProvider(Provider):
    prefix = ""
    deep_search = True
    agent_cli = {"id": "claude", "label": "Claude Code", "bin": "claude",
                 "version": ["--version"], "doctor": ["doctor"], "update": ["update"],
                 "update_timeout": 600, "restarts_sessions": True}

    def running(self):
        return running_sessions()

    def available(self):
        return os.path.isdir(config.PROJECTS)

    def list(self, limit=None):
        # The list route's poll stays at the historical 200-row window; the paged
        # route passes its own limit so older sessions can be reached. An explicit
        # 0 is a real zero (list_page's empty-page contract), not "use the default".
        return list_sessions(limit=DEFAULT_LIST_LIMIT if limit is None
                             else max(0, limit))

    def cwds(self):
        # first cwd of EVERY transcript (no 200-row limit); _session_meta is mtime-cached
        fs = _project_files()
        return {_session_meta(f).get("cwd") or "" for f in fs} - {""}

    def parse(self, sid):
        path = find_session(sid)
        return parse_session(path) if path else None

    def pending_call(self, sid, call_id):
        wait = live_waits().get(sid)
        if not wait or wait["for"] != "permission prompt":
            return None
        path = find_session(sid)
        if not path:
            return None
        calls, _ = pending_calls(sid, path, wait)
        return next((c for c in calls if c["id"] == call_id), None)

    def plan_events(self, sid):
        # plan §3.2: the cached main-transcript pass plus the subagent transcripts.
        path = find_session(sid)
        if not path:
            return [], []
        p = _profiled_transcript(path)
        events = list(p.get("plan_events") or [])
        backups = list(p.get("plan_backups") or [])
        agent_events = []
        try:
            parse_agents(path, plan_events=agent_events)
        except Exception:
            agent_events = []
        events.extend(agent_events)
        events.sort(key=lambda e: _ts_epoch(e.get("t")) or 0)
        return events, backups

    def image(self, sid, ref):
        path = find_session(sid)
        return _image_at(path, ref) if path else None

    def search(self, q):
        return search_sessions(q)

    def index_docs(self):
        return [(os.path.basename(path)[:-6], path)
                for path in _project_files()]

    def index_text(self, path, offset, ino, max_bytes, deadline):
        with open(path, "rb") as fh:
            current = os.fstat(fh.fileno())
            if (ino and current.st_ino != ino) or current.st_size < offset:
                return 0, [], True
            fh.seek(offset)
            data = fh.read(max_bytes)
        # The last incomplete record must be re-read on the next sweep.
        end = data.rfind(b"\n") + 1
        pos, texts = 0, []
        for line in data[:end].splitlines(keepends=True):
            start = offset + pos                 # before pos moves on: where this line begins
            if time.monotonic() >= deadline:
                break
            pos += len(line)
            try:
                row = json.loads(line.decode("utf-8", errors="ignore"))
                if isinstance(row, dict):
                    texts.extend((text, start, len(line)) for text, _ in _searchable_texts(row))
            except (ValueError, UnicodeDecodeError):
                continue
        return offset + pos, texts, False

    def usage_docs(self):
        docs = []
        for sid, path in self.index_docs():
            docs.append((os.path.abspath(path), sid, path, ''))
            for agent in _agent_files(path):
                name = os.path.basename(agent)
                aid = name[6:-6] if name.startswith('agent-') and name.endswith('.jsonl') else name
                docs.append((os.path.abspath(agent), sid, agent, aid))
        return docs

    def usage_events(self, path, offset, pending, max_bytes=50 << 20, deadline=None, record_budget=50 << 20):
        return _usage_events_claude(path, offset, pending, max_bytes, deadline, record_budget)

    def term_home(self, sid, meta=None):
        from .. import term_gate          # late: term_gate imports registry lazily
        return term_gate.recorded_run_dir(sid, meta)

    def exists(self, sid):
        # cheap: just the file lookup, not a full parse
        return find_session(sid) is not None

    # drill-downs — same lookup as parse(), reached through registry.drill()
    def output(self, sid, cmd_id, full=False):
        path = find_session(sid)
        return _claude_command_output(path, cmd_id, full=full) if path else None

    def diff(self, sid, target, full=False):
        path = find_session(sid)
        return _claude_file_diffs(path, target, full=full) if path else None

    def shell(self, sid, shell_id):
        path = find_session(sid)
        return shell_output(path, shell_id) if path else None

    def agent(self, sid, aid, full=False, start=0, at=""):
        path = find_session(sid)
        return agent_detail(path, aid, full=full, start=start, at=at) if path else None

    def remember_search_shells(self, sid, detail):
        path = find_session(sid)
        if path:
            sources = {"": path, **_search_agent_paths(path)}
            stamp = tuple((name, st) for name, src in sources.items() if (st := _scan_stat(src)) is not None)
            rows = sorted(detail.get("shells") or [], key=lambda sh: sh.get("ts") or "")
            _search_shell_inventory(path, sources, None, stamp=stamp, parsed=rows)

    def scan_items(self, sid, terms, cursor="", deadline=None):
        return _scan_items(find_session(sid), sid, terms, cursor, deadline)

    def thinking_block(self, sid, ref, key):
        path = find_session(sid)
        return thinking_block(path, ref, key) if path else None

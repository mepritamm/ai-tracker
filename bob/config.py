import os
import re
import stat
import sys


PROJECTS = os.path.expanduser("~/.claude/projects")
CLAUDE_JSON = os.path.expanduser("~/.claude.json")


_HERE = os.path.dirname(os.path.abspath(__file__))

# Env var names: BOB_* is current; TRACKER_* is the deprecated legacy prefix kept as a
# fallback for one release (README/CHANGELOG say so). Every package read goes through
# env() so a user who still exports TRACKER_* keeps working.
ENV_PREFIX = "BOB_"
LEGACY_ENV_PREFIX = "TRACKER_"


def env(name, default=None):
    """Read BOB_<name>, falling back to the legacy TRACKER_<name> when BOB_<name> is unset.

    Unset means absent: BOB_X="" is a value and wins over TRACKER_X. The Makefile's
    ${BOB_AUTH:-$TRACKER_AUTH} and hooks/drain-notes.py's `or` treat an empty value as
    unset instead; that shell/CLI difference is intentional, not an env() contract.
    """
    val = os.environ.get(ENV_PREFIX + name)
    if val is not None:
        return val
    return os.environ.get(LEGACY_ENV_PREFIX + name, default)


def _env_initial(name):
    """The value a BOB_<name>/TRACKER_<name> pair had when this process started."""
    val = os.environ.get(ENV_PREFIX + name)
    if val is None:
        val = os.environ.get(LEGACY_ENV_PREFIX + name)
    return val


INDEX_DB = os.path.join(_HERE, "index.db")  # rebuildable search and usage cache

FLAGS_FILE = os.path.join(_HERE, "flags.json")
AUTO_MODE_TRUST_FILE = os.path.join(_HERE, "auto_mode_trust.json")   # user-written, gitignored: extra auto-mode trust entries
GATEWAY_SETTINGS_DIR = os.path.join(_HERE, "gateway-settings")


TITLES_FILE = os.path.join(_HERE, "titles.json")


# Pending-work worker (bob/pending.py): report, audit log, per-user lock, scratch root.
PENDING_FILE = os.path.join(_HERE, "pending.json")
PENDING_LOG = os.path.join(_HERE, "pending.log")
# HOME-derived (not gettempdir(), which differs under launchd) so every caller agrees.
PENDING_LOCK = os.path.join(os.path.expanduser("~"), ".bob-pending.lock")
SCRATCH_ROOT = "/tmp/claude-%d" % os.getuid() if hasattr(os, "getuid") else None


# {session_id: title} -- the title (already truncated to 120 chars, exactly what was
# written into TITLES_FILE) that was last successfully synced into the REAL Claude
# session via a `/rename` typed into an attached terminal (server._sync_title_to_claude).
# Read live via store._load_json, same idiom as every other app-owned file here.
# registry.parse_any() compares this against the CURRENT Bob override (not just "was
# ANY sync ever recorded") so a later, un-synced override still reports title_local_only.
TITLE_SYNC_FILE = os.path.join(_HERE, "title_sync.json")


PINS_FILE = os.path.join(_HERE, "pins.json")
HIDDEN_FILE = os.path.join(_HERE, "hidden.json")   # {session_id: hidden_at_epoch}; app-owned, read live


NOTES_FILE = os.path.join(_HERE, "notes.json")
NOTE_QUEUE_FILE = os.path.join(_HERE, "note_queue.json")
PROMPTS_FILE = os.path.join(_HERE, "prompts.json")
SEEN_FILE = os.path.join(_HERE, "seen.json")
# Deep-link failures (code/kind/view/resolver counts, never a path or token) --
# app-owned, gitignored. Written through store.record_deeplink_error (the
# /api/deeplink-error route, the server's own DL-ROUTE page and bad-ref records)
# and store.clear_deeplink_errors, plus fix-flags' resolve.py clear-links under
# the same .lock flock. See the rule-6 data note.
DEEPLINK_ERRORS_FILE = os.path.join(_HERE, "deeplink_errors.json")
DEEPLINK_MAX_ERRORS = 200   # keys in deeplink_errors.json; oldest `last` evicted
DEEPLINK_MAX_SIDS = 5       # session ids remembered per record


# {session_id: model_id} -- the newest-per-family model id the user deliberately chose to
# keep dismissing the "a newer model has landed" nudge for (registry.newest_models() /
# parse_any()'s meta.model_update). Same shape/idiom as PINS_FILE etc.: app-owned, read
# live via store._load_json/_save_json.
MODEL_KEEP_FILE = os.path.join(_HERE, "model_keep.json")


# Fork lineage (a `claude --resume` retried with `--fork-session` because the CLI refused
# to resume a session it considers a background agent). Keyed by the PARENT session id ->
# {"at": unix-time-of-fork, "cwd": …, "child": resolved child id or "", "abandoned": bool,
#  "parent_uuids": [...], "parent_dir": …, "pre_existing": [...], "parent_ct": float|None}.
# There is no on-disk fork lineage from Claude Code itself (parentSessionId/forkedFrom don't
# exist — verified against a real transcript), so this file IS the only record linking the
# two: parent_uuids is the parent's own early-message uuid fingerprint, pre_existing is the
# exact SET of session ids already present in parent_dir at fork time (a candidate in that
# set can never be the child — the fact that replaced three rounds of a broken timestamp-
# ordering heuristic), and parent_ct is the parent transcript's own creation time (a belt-
# and-braces "child can't predate its parent" floor). All captured once, at fork time, by
# store.record_fork, and matched against candidates by store.resolve_fork_child. See
# store.py's "fork lineage" section for the full rationale. A sibling lock file (FORKS_FILE +
# ".lock") serializes concurrent read-modify-write access — see store._update_forks.
FORKS_FILE = os.path.join(_HERE, "forks.json")

# {"<session id>": entry} -- the merged "Resume all prior terminals" history of every Bob run from this
# checkout. Written only by term_vt.remember_terminals through store._update_json; read live.
LAST_TERMS_FILE = os.path.join(_HERE, "last_terms.json")

# {"at": unix, "outcome": "ok|failed|closed|timeout", "ok_at": unix} -- the outcome of the last Config login
# terminal. Written only by term_vt via store.record_login; read live (GET /api/claude/auth).
LAST_LOGIN_FILE = os.path.join(_HERE, "last_login.json")

# {"v", "swept": {...}} -- the rename sweep's report + cumulative counters. Written only by
# rename_sweep through store._update_json; app-owned, gitignored, deliberately NOT in
# _STATE_FILES (a fresh install must not migrate or carry it).
RENAME_SWEEP_FILE = os.path.join(_HERE, "rename_sweep.json")

# {"v", "state", "from", "to", ...} -- the checkout folder rename ledger. Written only by
# folder_rename through store._update_json; app-owned, gitignored, deliberately NOT in
# _STATE_FILES (a fresh install must not migrate or carry it).
FOLDER_RENAME_FILE = os.path.join(_HERE, "folder_rename.json")

# Model picker (models.py). MIX_FILE = {"sessions": {sid: {wrapper, roles, ...}}, "created": {...}}: the launch
# record that keeps a session's wrapper + role models across resume; written only by models.py through
# store._update_json, read live. WRAPPER_BIN_DIR / WRAPPER_CONFIG_ROOT are where a Bob-created wrapper and its
# config dir go -- late-bound (config.NAME) so tests repoint them.
MIX_FILE = os.path.join(_HERE, "mix.json")
WRAPPER_BIN_DIR = os.path.join(os.path.expanduser("~"), ".local", "bin")
WRAPPER_CONFIG_ROOT = os.path.join(os.path.expanduser("~"), ".config")
# The fixed role table's ids and the model-id grammar: ONE copy, shared by models.py and the MIX_ROLES validator.
MIX_ROLE_IDS = ("main", "opus", "implementer", "reviewer", "cheap")
MIX_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}(/[a-z0-9][a-z0-9._-]{0,63})?(:[a-z]{1,16})?$")
# OpenRouter: ONE host constant (the key's workspace may only permit the US region). accounts.py and models.py derive from it.
OPENROUTER_API = "https://us.openrouter.ai/api/v1"


# Where the server is actually listening, written at startup. `run()` falls back to the next
# free port when 8790 is taken, so anything outside the browser (the notes drain hook) has to
# be told the real one rather than assume the default.
PORT_FILE = os.path.join(_HERE, "port")


# A credential for local, non-browser callers (the notes drain hook), written at startup only
# when BOB_AUTH is set. Hooks are spawned by the AI tool, not by your shell, so they never
# inherit BOB_AUTH — without this the drain just gets a 401 and silently delivers nothing.
TOKEN_FILE = os.path.join(_HERE, "token")


AUGMENT_DIR = os.path.expanduser("~/.augment")


TASKS_DIR = os.path.expanduser("~/.claude/tasks")
JOBS_DIR = os.path.expanduser("~/.claude/jobs")
DAEMON_ROSTER = os.path.expanduser("~/.claude/daemon/roster.json")
LIVE_SESSIONS_DIR = os.path.expanduser("~/.claude/sessions")   # <pid>.json per live Claude TUI (parkedJobId, procStart)


EDIT_TOOLS = {"Edit", "MultiEdit", "NotebookEdit"}


NARRATION_CAP = 40000


NARR_PAGE = 60          # narration entries per /api/session page + per /api/narration fetch


# Plan view (Claude Code's "plan for review" files). Read-only; late-bound via config
# so tests can repoint them. See bob/plans.py and the conventions data note.
CLAUDE_HOME = os.path.expanduser("~/.claude")   # repo plans under it are refused
PLANS = os.path.expanduser("~/.claude/plans")
FILE_HISTORY = os.path.expanduser("~/.claude/file-history")
PLAN_MAX_BYTES = 262144          # body cap (256 KiB)
PLAN_MAX_REVISIONS = 40          # revision strip keeps the newest
PLAN_REPO_MAX = 2000             # most repo-plan paths index() will stat per call
PLAN_DIFF_LINES = 400            # one revision's unified diff
PLANS_PAGE = 100                 # /api/plans page size
PLAN_ARTIFACTS_ROW = 20          # artifacts listed per session row in /api/artifacts


AUGGIE_SESSIONS = os.path.join(AUGMENT_DIR, "sessions")

# The CLI's per-subscription model catalog cache. Env-overridable for tests and non-mac hosts
# (BOB_MODEL_CATALOG_DIR / legacy TRACKER_MODEL_CATALOG_DIR), like AUGMENT_DIR; read at call time
# by models.cli_catalog() and events._catalog_stamp_now(), never copied at import.
MODEL_CATALOG_DIR = env("MODEL_CATALOG_DIR", os.path.expanduser("~/.claude/cache/model-catalog"))


def model_health():
    """Model health (the api-error rollup and the wrapper-Test probes) is ON by default. Set
    BOB_MODEL_HEALTH=0 to turn both off — the switch is read at call time, never copied at
    import, and is env-only (there is no config.json override, like MODEL_CATALOG_DIR)."""
    return env("MODEL_HEALTH", "") != "0"


def model_auto_apply():
    """Auto-apply (heal + upgrade of role models within their own source, with Revert) is ON by
    default. config.json > BOB_MODEL_AUTO_APPLY > on; the switch is read at call time (every
    model-sources wake) and is config.json-overridable, unlike MODEL_CATALOG_DIR/MODEL_HEALTH."""
    return MODEL_AUTO_APPLY


def model_proxy_autocycle():
    """Automatic proxy restart (P4) is ON by default: when the api-error rollup shows ≥2 no_healthy
    errors within 10 minutes for an explicit model_name while a mix wrapper's proxy is stale or down,
    the model-sources thread asks for a proxy cycle. BOB_PROXY_AUTOCYCLE=0 turns it off — env-only,
    read at call time, like MODEL_CATALOG_DIR/MODEL_HEALTH. A current (running, not re-aliasing)
    proxy is never restarted for no_healthy."""
    return env("PROXY_AUTOCYCLE", "") != "0"


# Augment VSCode / Cursor extension state — one dir per workspace, containing
# `Augment.vscode-augment/augment-user-assets/{task-storage,agent-edits}/…`.
# macOS paths; overridable via env for tests / non-mac hosts. Empty = provider disabled.
VSCODE_WS_ROOT = env(
    "VSCODE_WS_ROOT",
    os.path.expanduser("~/Library/Application Support/Code/User/workspaceStorage"),
)


CURSOR_WS_ROOT = env(
    "CURSOR_WS_ROOT",
    os.path.expanduser("~/Library/Application Support/Cursor/User/workspaceStorage"),
)


# HTTP Basic Auth for the whole server. Empty = off (default; localhost dev unaffected).
# Set BOB_AUTH="user:pass" to require a login on every route — the one gate that covers
# every access path (localhost, LAN, Tailscale, ngrok), so remote viewers must authenticate.
#
# DELIBERATELY env-only, forever: this is a plain module constant, not one of the
# config.json-overridable settings below, and it is NOT in EDITABLE/VALIDATORS — POST
# /api/config rejects "BOB_AUTH" outright (server.py checks against config.EDITABLE).
# Writing a password typed into a web form into a plaintext JSON file on disk, on a server
# that may be reachable over a tunnel, is a real security regression, not a convenience —
# the Config dialog only ever shows "set" / "not set" for this row, same as before.
#
# Narrow exception (user-requested 2026-11-18: "enter key in the config ... never display or show the
# existing key"): OPENROUTER_API_KEY -- and only it, joining the TUNNEL_PASS precedent -- may be typed into
# Config and stored in config.json. It is in SECRET_EDITABLE, never in EDITABLE, so GET /api/config
# (reachable read-only through a tunnel) never carries it. Only POST /api/config's secret branch writes
# it, from a local caller; that write creates config.json's temp file at 0600, and store._save_json keeps
# that exact mode on every later write. No route returns it: the only status is "set"/"not set" from the
# local-only /api/usage/openrouter?peek=1, and /api/file refuses config.json for every caller. It never enters
# os.environ, the launchd plist, an argv or a log; a wrapper it launches via OR_KEY_CMD may put it in that
# wrapper's own process env (see the model-picker launch exception). BOB_AUTH stays env-only. Saving it may restart the wrapper
# proxies, as the model-picker wrappers exception in .claude/rules/conventions.md allows.
AUTH = env("AUTH", "")
# Opt-in diagnostics: emit only transcript-pass counts and elapsed times, not IDs or paths.
BOB_PROFILE_PASS = env("PROFILE_PASS") == "1"


# Give each terminal tab its own "t<tty>.localhost" hostname so Chrome allocates it a separate
# per-host connection-pool budget, instead of every tab sharing localhost's 6-connection limit
# (which stalls the whole dashboard once a few terminal tabs are open). Env-only, like AUTH
# above: it is a behavior switch that only takes effect on restart, not a live-editable setting,
# so it is deliberately NOT in EDITABLE/VALIDATORS below. Set BOB_TERM_TAB_HOSTS=0 to disable.
TERM_TAB_HOSTS = env("TERM_TAB_HOSTS", "1") != "0"


# The address the server is actually bound to, written by server.run() once the real bind host
# is known (default here is the loopback fallback for anything that reads this before run() has
# executed, e.g. tests, or a caller that imports the package without ever serving). term_gate
# reads this — not a request's peer address — to decide whether BOB_AUTH is required: a
# tunnel terminates locally, so a request that arrived through `make tunnel` still shows up with
# a loopback peer address even though the tunnel makes the server reachable from anywhere.
BIND_HOST = "127.0.0.1"
# The port run() was ASKED for (not the one bind() got) and whether this process is the launchd
# service (`--service`). The /api/service route bakes BIND_PORT and defers self-bootout on SERVICE.
BIND_PORT = 8790
SERVICE = False


# =============================================================================
# Runtime settings editable from the browser — config.json overrides
# =============================================================================
#
# The product owner asked for a Config dialog that can actually WRITE settings, not just
# display them. Precedence for every key below: config.json (if the key is present there)
# > environment variable (if set) > built-in default.
#
# Ownership split (per CLAUDE.md/conventions.md — store.py belongs to another agent): this
# module holds the PATH constant, the allowlist, the validators and the pure resolve
# functions, but NEVER touches store.py or the filesystem itself — config.json is read/
# written by server.py, which already imports store's `_load_json`/`_save_json` at its own
# top level (same as every other app-owned file: flags.json/titles.json/pins.json/
# notes.json). server.py loads the current config.json dict once per request and hands it
# to the functions below as an explicit `overrides` argument — config.py stays a plain,
# dependency-free module (only `os`), which matters for two concrete reasons:
#   1. `make bundle` flattens the whole package into one standalone file and asserts the
#      result contains no leftover relative-import lines (tests/test_integration.py). A
#      relative import anywhere in this file — even indented, inside a function body,
#      where bundle.py's strip-top-level-imports regex can't reach it — would survive
#      into dist/bob.py and break it.
#   2. tests/test_term_vt.py's `test_max_terms_env_parsing_and_clamp` execs this file's
#      SOURCE into a bare namespace with no package context ("config.py imports nothing but
#      os" is a load-bearing assumption stated right there) to unit-test MAX_TERMS's
#      env-parsing in isolation. A relative import at this module's top level would break
#      under that legitimate technique too.
#   3. (bonus, not the reason above but confirmed while investigating both) a top-level
#      importing store here is also a genuine, order-dependent circular import:
#      store.py's own top level imports config right back, so whichever of the two
#      modules some caller happens to import FIRST decides whether the cycle resolves —
#      reproduced directly: importing `bob.store` before `bob.config` raises
#      "cannot import name ... from partially initialized module" the instant config.py
#      tries to pull a name from store at ITS top level.
#
# LIVE_WINDOW, TERM_RENDERER, MAX_TERMS, TERMINAL and GATEWAY stay ordinary, freely-reassignable
# module globals — NOT a PEP 562 dynamic attribute. That design was tried and reverted:
# this codebase's existing test suite has ~15 files that repoint these directly
# (`config.TERMINAL = True`, `config.MAX_TERMS = 3`, `config.TERM_RENDERER = "grid"`) and
# restore them in tearDown — the same idiom this file's own BIND_HOST already uses — and
# the instant any of them does a plain assignment, normal attribute lookup would win over a
# module `__getattr__` for the rest of the process, permanently shadowing the dynamic
# resolver. Repointing the plain global directly (via `apply_overrides` below, called by
# server.py) is exactly what those tests already do by hand, so every EXISTING call site
# that reads `config.TERMINAL` / `config.TERM_RENDERER` / `config.MAX_TERMS`
# (term_gate.py, term_vt.py — both read the attribute fresh on every call, confirmed by
# reading them) sees a browser-made change on its very next read, with zero changes to
# those two files.
#
# Every LIVE_WINDOW consumer reads `config.LIVE_WINDOW` at call time, so a browser change applies on the
# next request; the SPA's `LIVE` is substituted into the page by `page.build_page()` on every page load.

# Dashboard list poll and recovery policy, served to the browser by page.build_page().
LIST_POLL_MS = 5000
LIST_GAP_MS = 3 * LIST_POLL_MS
LIST_STREAM_POLL_MS = 15000
HIDDEN_RECOVERY_MS = 60000
LIST_FAILURE_COUNT = 2
LIST_SLOW_START_MS = 20000
#
# TERM_APP / TERM_ALLOW are a different shape again: term_launch.py / term_run.py read
# `os.environ.get("BOB_TERM_APP"/"BOB_TERM_ALLOW", ...)` directly on every call —
# never through config.py at all. The only way to make a config.json override reach them
# without editing those two files is to mirror the resolved value straight into os.environ
# (see `resolve_term_app`/`resolve_term_allow` below) the moment it's resolved — os.environ
# .get() then sees it on the very next call, because those two functions already re-read
# os.environ every time.
#
# PORT / HOST are recorded here (and validated/writable via POST /api/config) for a single
# source of truth and for display, but rebinding a LIVE listening socket is out of scope (the
# task explicitly says so) — they only take effect on the next process start, and even then
# only if that start also has the env var set: cli.py's own startup path reads `PORT`/`HOST`
# from os.environ directly and is not touched by this change (out of this feature's file
# scope).
#
# BOB_AUTH (config.AUTH, above) is DELIBERATELY EXCLUDED from all of this — see the
# comment beside it.

CONFIG_FILE = os.path.join(_HERE, "config.json")

# The one true list of writable keys -- POST /api/config (server.py) validates against
# VALIDATORS (below) using exactly this key set, and GET /api/config reports exactly these.
# BOB_AUTH is deliberately not a member.
EDITABLE = ("LIVE_WINDOW", "TERM_RENDERER", "MAX_TERMS", "TERMINAL",
            "TERM_APP", "TERM_ALLOW", "PORT", "HOST", "ICON_STYLE", "ICON_SCALE",
            "TERM_IDLE_TTL_MIN", "SNAPSHOT_TTL_MIN", "BOARD_INITIAL", "BOARD_PAGE",
            "GATEWAY", "OPENROUTER_LAUNCHER", "OPENROUTER_SLOTS_FILE", "HEADER_LINE",
            "PENDING_INTERVAL", "PENDING_CLEAN", "TERM_THEME", "MIX_WRAPPER", "MIX_MODELS", "MIX_ROLES", "EXPLAIN_WRAPPER", "EXPLAIN_MODEL", "BYPASS_PERMISSIONS", "EXTERNAL_TERMINAL", "NOTIFY_CMD", "NOTIFY_MIN_TURN", "UI_VIEW",
            "MODEL_AUTO_APPLY")

# Typed-in secrets: written by POST /api/config's separate branch (local callers only), NEVER published by
# GET /api/config and never in EDITABLE (see the exception beside AUTH).
SECRET_EDITABLE = ("OPENROUTER_API_KEY",)
# Settings that only this machine may change (POST /api/config), and that Setup and Help
# treats as local-only. One shared list so the route and the help state cannot drift.
EXPLAIN_KEYS = ("EXPLAIN_WRAPPER", "EXPLAIN_MODEL")
LOCAL_ONLY_KEYS = frozenset({"NOTIFY_CMD", "NOTIFY_MIN_TURN", "BYPASS_PERMISSIONS",
                             "EXTERNAL_TERMINAL", *EXPLAIN_KEYS})
_OR_KEY_RE = re.compile(r"[A-Za-z0-9_.\-]{16,256}")


def _v_or_key(v):
    """"" clears; otherwise 16-256 safe chars; no whitespace/CR/LF (blocks header injection)."""
    if not isinstance(v, str):
        return False, None
    v = v.strip()
    return (True, v) if v == "" or _OR_KEY_RE.fullmatch(v) else (False, None)


SECRET_VALIDATORS = {"OPENROUTER_API_KEY": _v_or_key}

# Keys that only bind at process startup -- the dialog labels these "takes effect on
# restart" and never claims a live apply for them.
# TERMINAL joins PORT/HOST here per doc 04's Config table ("Terminal enabled | toggle |
# BOB_TERMINAL | yes") -- the one row in that table marked Restart=yes besides
# Auth/Port/Host. Note this is a UI/doc contract, not a claim that the attribute
# resolution above is non-live (it is: term_gate.py rereads config.TERMINAL on every
# request, per the comment above) -- the restart note is what the product spec calls for
# on this row regardless.
RESTART_REQUIRED = frozenset({"PORT", "HOST", "TERMINAL"})


def _v_bool(v):
    return (True, bool(v)) if isinstance(v, bool) else (False, None)


def _v_int(lo, hi):
    def fn(v):
        # bool is a subclass of int in Python -- exclude it explicitly, or True/False would
        # silently pass as 1/0.
        if isinstance(v, bool) or not isinstance(v, int):
            return False, None
        return (True, v) if lo <= v <= hi else (False, None)
    return fn


def _v_enum(choices):
    def fn(v):
        return (True, v) if v in choices else (False, None)
    return fn


_INTERVAL_RE = re.compile(r"^\s*(\d{1,3})\s*(d|w|mo|m)\s*$", re.I)   # m == mo == MONTH (30d), never minutes
_UNIT_S = {"d": 86400, "w": 7 * 86400, "m": 30 * 86400, "mo": 30 * 86400}
_INTERVAL_MAX = 366 * 86400


def interval_seconds(s):
    """"90d"->7776000, "2w"->1209600, "3m"/"3M"/"3mo"->7776000 (month = 30d); "off"/"0" and
    anything invalid -> None. Range is not checked here (see _v_interval)."""
    if not isinstance(s, str):
        return None
    m = _INTERVAL_RE.match(s)
    if not m:
        return None
    return int(m.group(1)) * _UNIT_S[m.group(2).lower()]


def _v_interval(v):
    """str only (bool/int rejected). "off"/"0" -> (True, "off"); 1d <= secs <= 366d -> (True,
    normalised "<n><unit>" lower-case); else (False, None)."""
    if not isinstance(v, str):
        return False, None
    if v.strip().lower() in ("off", "0"):
        return True, "off"
    secs = interval_seconds(v)
    if secs is None or not (86400 <= secs <= _INTERVAL_MAX):
        return False, None
    m = _INTERVAL_RE.match(v)
    return True, "%d%s" % (int(m.group(1)), m.group(2).lower())


def _v_mix_roles(v):
    """`role=id` lines (blank lines ok; `role=` = the wrapper's own default): role in MIX_ROLE_IDS, id matches MIX_ID_RE."""
    if not isinstance(v, str) or len(v) > 1024:
        return False, None
    for line in v.splitlines():
        line = line.strip()
        if not line:
            continue
        role, eq, mid = line.partition("=")
        if not eq or role.strip() not in MIX_ROLE_IDS or (mid.strip() and not MIX_ID_RE.match(mid.strip())):
            return False, None
    return True, v


def _v_str(max_len):
    def fn(v):
        return (True, v) if isinstance(v, str) and len(v) <= max_len else (False, None)
    return fn


def _v_model_id(value):
    if isinstance(value, str) and len(value) <= 200 and (not value or MIX_ID_RE.fullmatch(value)):
        return True, value
    return False, None


def _v_notify_cmd(value):
    if not isinstance(value, list) or len(value) > 9:
        return False, None
    if not value:
        return True, []
    if any(not isinstance(s, str) or not 1 <= len(s) <= 200 or not s.isprintable() for s in value):
        return False, None
    exe = value[0]
    if not os.path.isabs(exe) or not os.path.isfile(exe) or not os.access(exe, os.X_OK):
        return False, None
    return True, list(value)


# server.py's POST /api/config handler validates the incoming {key, value} against this
# BEFORE writing config.json -- a bad or out-of-range value is rejected with 400 and never
# reaches disk. Each validator takes the raw JSON value and returns (ok, coerced).
VALIDATORS = {
    "LIVE_WINDOW":   _v_int(5, 24 * 3600),      # 5s .. 24h -- a threshold of 0 or negative is nonsensical
    "TERM_RENDERER": _v_enum(("grid", "xterm")),
    "MAX_TERMS":     _v_int(1, 64),             # same clamp term_vt.py has always enforced
    "TERMINAL":      _v_bool,
    "NOTIFY_CMD": _v_notify_cmd,
    "NOTIFY_MIN_TURN": _v_int(30, 3600),
    "BYPASS_PERMISSIONS": _v_bool,  # offer bypass in Shift+Tab for sessions Bob opens; read per launch
    "EXTERNAL_TERMINAL": _v_bool,
    "TERM_IDLE_TTL_MIN": _v_int(1, 1440),   # minutes; 1 min .. 24h
    "SNAPSHOT_TTL_MIN": _v_int(1, 1440),    # minutes; 1 min .. 24h
    "BOARD_INITIAL": _v_int(3, 60),         # tiles on the board's first paint
    "BOARD_PAGE": _v_int(8, 100),           # tiles added per scroll step
    "TERM_APP":      _v_enum(("Terminal", "iTerm")),
    "TERM_ALLOW":    _v_str(4000),              # one argv prefix per line; a generous cap, not a real limit
    "PORT":          _v_int(1, 65535),
    "HOST":          _v_str(255),
    "ICON_STYLE":    _v_enum(("icons", "emoji", "text")),
    "TERM_THEME":    _v_enum(("black", "app")),  # terminal colours; read at page build
    "HEADER_LINE":   _v_enum(("summary", "narration")),  # the session line (header, board, rails); read live per request
    "GATEWAY":       _v_enum(("anthropic", "openrouter")),  # launcher for NEW sessions only; resumes keep their own
    "OPENROUTER_LAUNCHER":   _v_str(1024),      # empty string clears (= not configured)
    "OPENROUTER_SLOTS_FILE": _v_str(1024),
    "MIX_WRAPPER":   _v_str(1024),      # default launcher in the picker; selects among scanned wrappers only
    "MIX_MODELS":    _v_str(4000),      # user-added model ids, one per line
    "MIX_ROLES":     _v_mix_roles,      # role defaults, `role=id` per line
    "EXPLAIN_WRAPPER": _v_str(1024),    # selects among scanned wrappers only
    "EXPLAIN_MODEL": _v_model_id,
    # Percent int, not a float: it fits the existing _v_int validator and the existing
    # integer slider control in the Config dialog with zero new machinery. 75..200% covers
    # "a bit smaller" to "twice as big" without letting a typo shrink icons to nothing or
    # blow up the layout.
    "ICON_SCALE":    _v_int(75, 200),
    "PENDING_INTERVAL": _v_interval,        # "90d" / "2w" / "3m" (m = month) / "off"; read per tick
    "PENDING_CLEAN": _v_enum(("off", "dry-run", "safe")),
    "MODEL_AUTO_APPLY": _v_bool,  # heal/upgrade role picks within their own source, with Revert; read per wake
    "UI_VIEW":       _v_enum(("cr", "classic")),  # which view the page opens in; baked into the page at build
}

# The real env var name backing each key, where one exists (LIVE_WINDOW never had one).
_ENV_NAME = {
    "TERM_RENDERER": "BOB_TERM_RENDERER",
    "MAX_TERMS": "BOB_MAX_TERMS",
    "TERM_IDLE_TTL_MIN": "BOB_TERM_IDLE_TTL_MIN",
    "SNAPSHOT_TTL_MIN": "BOB_SNAPSHOT_TTL_MIN",
    "BOARD_INITIAL": "BOB_BOARD_INITIAL",
    "BOARD_PAGE": "BOB_BOARD_PAGE",
    "TERMINAL": "BOB_TERMINAL",
    "TERM_APP": "BOB_TERM_APP",
    "TERM_ALLOW": "BOB_TERM_ALLOW",
    "PORT": "PORT",
    "HOST": "HOST",
    "PENDING_INTERVAL": "BOB_PENDING_INTERVAL",
    "PENDING_CLEAN": "BOB_PENDING_CLEAN",
}

# TERM_APP/TERM_ALLOW's *real* env var, captured ONCE at this module's own first import --
# i.e. the value the process actually started with, before this feature ever mutates
# os.environ to mirror an override into it (see resolve_term_app/resolve_term_allow below).
# Restoring THIS when an override is cleared (rather than just deleting the key) means a
# user who genuinely launched with `BOB_TERM_APP=iTerm make serve` doesn't lose that
# when a browser override is cleared -- only this feature's own mutation is undone.
_ORIG_ENVIRON = {name: _env_initial(name) for name in ("TERM_APP", "TERM_ALLOW")}


def _env_backed(key, valid, default, overrides):
    """Effective value for a setting whose ONLY real consumer(s) read os.environ directly
    (TERM_APP -> term_launch.py, TERM_ALLOW -> term_run.py -- neither goes through config.py).
    Resolves config.json > env > default same as everything else, AND mirrors the winning
    value into os.environ so the next call those two files make already sees it -- see the
    big module comment above for why this is the only lever available without editing them.
    `valid`: a tuple of acceptable values, or None for "any string is fine" (TERM_ALLOW).
    `overrides`: the CALLER's already-loaded config.json dict (see the module comment for
    why this function never loads it itself)."""
    env_name = _ENV_NAME[key]
    d = overrides
    if key in d and (valid is None or d[key] in valid):
        val = d[key]
        os.environ[env_name] = str(val)
        return val
    # no override (or an invalid one) -- fall back to the env var this PROCESS actually
    # started with, not to whatever a previous call here may have mutated os.environ to.
    orig = _ORIG_ENVIRON.get(key)
    val = orig if orig is not None else default
    if valid is not None and val not in valid:
        val = default
    if orig is None:
        os.environ.pop(env_name, None)
    else:
        os.environ[env_name] = orig
    return val


def resolve_terminal(overrides):
    """Terminal features (Tiers 1-3) are ON by default. Set BOB_TERMINAL=0 to disable
    them. They turn Bob from a read-only viewer into something that can start
    processes. `HOST=0.0.0.0 make serve` (see cli.py's HOST env var) is a supported,
    documented way to reach this server from a LAN or over Tailscale — it is not just a
    `make tunnel` thing. Exposing the terminal that way with no BOB_AUTH would hand an
    unauthenticated, unrestricted shell to anyone who can reach the box, so
    term_gate.allowed() additionally requires BOB_AUTH whenever config.BIND_HOST is not
    loopback. A loopback-only `make serve` (the default) needs no BOB_AUTH, and `make
    tunnel` already requires BOB_AUTH on its own regardless. See term_gate.allowed() for
    the exact gate logic. Now config.json-overridable: config.json > BOB_TERMINAL > on."""
    if "TERMINAL" in overrides and isinstance(overrides["TERMINAL"], bool):
        return overrides["TERMINAL"]
    return env("TERMINAL", "") != "0"


def resolve_term_renderer(overrides):
    """TWO renderer implementations exist for the in-browser terminal (Tier 3): "grid" is
    term_vt.Screen, a server-side VT100 emulator streaming parsed rows over SSE to a
    hand-written JS painter; "xterm" (default) hands the PTY's raw bytes straight to a
    vendored xterm.js in the browser. This is a DELIBERATE exception to conventions rule 4
    ("land a capability at the shared seam, never two forked implementations") -- see the
    big comment above term_vt.raw_stream() (search "BOB_TERM_RENDERER switch" in
    term_vt.py) for why the user chose "both, switchable" instead of a straight replacement,
    and for exactly what each path does and does not support. Server-owned (conventions rule
    5): the client learns this from POST /api/term/pty's response or GET
    /api/term/renderer, never decides it locally. Default "xterm" -- it beats grid on wide
    characters (CJK/emoji -- the grid emulator treats every codepoint as one column), true
    colour and native VT fidelity, and the user has accepted its gaps (no repaint on
    attach/reconnect, no server-backed scrollback/badge/scrollbar, no mid-session server
    notices on the raw path). An unrecognised env value is a DIFFERENT question from
    "unset": it's user/env error, not a preference, so it deliberately falls back to "grid"
    -- the safer renderer -- rather than to the now-riskier default; this is a decision, not
    an accident. Now config.json-overridable: a browser-set override is validated against
    the same ("grid","xterm") set and takes top priority; the env-invalid-falls-back-to-
    "grid" behaviour is preserved exactly for the no-override case, unchanged from the
    original."""
    if "TERM_RENDERER" in overrides and overrides["TERM_RENDERER"] in ("grid", "xterm"):
        return overrides["TERM_RENDERER"]
    v = env("TERM_RENDERER", "xterm")
    return v if v in ("grid", "xterm") else "grid"


def resolve_max_terms(overrides):
    """How many in-browser terminals (Tier 3 PTYs) may run at once. Each pins a forked child
    process, a reader thread and a Screen grid, so the cap is real -- but the whole point of
    this app is watching SEVERAL concurrent AI sessions, so 12 was well under what the
    machine can hold and well under what the user actually runs. Clamped to [1, 64] so a
    typo can't uncap the box. The other half of this is reclaim: POST /api/term/close lets
    the user free a slot instead of waiting out the idle TTL (TERM_IDLE_TTL_MIN), and the 429 body lists
    what is holding the slots -- see term_vt.open_pty. Now config.json-overridable -- same
    [1, 64] clamp applies to a browser-set override too (server.py's validator also enforces
    this range before it's ever written, so a bad value never reaches this function)."""
    if "MAX_TERMS" in overrides:
        try:
            return max(1, min(64, int(overrides["MAX_TERMS"])))
        except (TypeError, ValueError):
            pass
    try:
        return max(1, min(64, int(env("MAX_TERMS", 12))))
    except (TypeError, ValueError):
        return 12


def resolve_live_window(overrides):
    """LIVE_WINDOW never had an env var backing it -- config.json > built-in default (300s).
    See the module comment above for which consumers actually see this live vs. which
    snapshotted the old plain constant at their own import time."""
    if "LIVE_WINDOW" in overrides:
        try:
            return max(5, int(overrides["LIVE_WINDOW"]))
        except (TypeError, ValueError):
            pass
    return 300


def resolve_term_app(overrides):
    return _env_backed("TERM_APP", ("Terminal", "iTerm"), "Terminal", overrides)


def resolve_term_allow(overrides):
    return _env_backed("TERM_ALLOW", None, "", overrides)


def resolve_port(overrides):
    if "PORT" in overrides:
        try:
            return int(overrides["PORT"])
        except (TypeError, ValueError):
            pass
    try:
        return int(os.environ.get("PORT", 8790))
    except (TypeError, ValueError):
        return 8790


def resolve_host(overrides):
    if "HOST" in overrides and isinstance(overrides["HOST"], str) and overrides["HOST"]:
        return overrides["HOST"]
    return os.environ.get("HOST", "127.0.0.1") or "127.0.0.1"


def resolve_icon_style(overrides):
    """How the SPA renders UI icons: "icons" (the sprite -- see the icon-conversion work),
    "emoji" (the old glyphs), or "text" (a plain-text fallback). No env var backs this --
    config.json > built-in default, same as LIVE_WINDOW. Default "icons" is deliberately
    what the app already renders today, so an unconfigured install's appearance doesn't
    change under this feature."""
    if "ICON_STYLE" in overrides and overrides["ICON_STYLE"] in ("icons", "emoji", "text"):
        return overrides["ICON_STYLE"]
    return "icons"


def resolve_header_line(overrides):
    """What the detail header's one line shows: "summary" (a background job's own one-line
    status from ~/.claude/jobs, falling back to narration when the session has no job) or
    "narration" (the latest narration message, always). config.json > built-in "summary"."""
    v = overrides.get("HEADER_LINE")
    return v if v in ("summary", "narration") else "summary"


def resolve_bypass_permissions(overrides):
    """Whether Claude sessions Bob opens, resumes or shows offer bypass in Shift+Tab
    (never started in bypass). config.json > built-in True; a non-bool is ignored."""
    v = overrides.get("BYPASS_PERMISSIONS")
    return v if isinstance(v, bool) else True


def resolve_notify_cmd(overrides):
    ok, value = _v_notify_cmd(overrides.get("NOTIFY_CMD"))
    return value if ok else []


def resolve_notify_min_turn(overrides):
    ok, value = _v_int(30, 3600)(overrides.get("NOTIFY_MIN_TURN"))
    return value if ok else 120


def resolve_external_terminal(overrides):
    """Whether external Terminal/iTerm launch is enabled; config.json > built-in False."""
    v = overrides.get("EXTERNAL_TERMINAL")
    return v if isinstance(v, bool) else False


def resolve_term_theme(overrides):
    """Terminal colours: "black" (default; every terminal, whatever the app theme) or "app"
    (follow the app's light/dark). No env var -- config.json > built-in "black"."""
    v = overrides.get("TERM_THEME")
    return v if v in ("black", "app") else "black"


def resolve_ui_view(overrides):
    """Which view the page opens in: "cr" (the Control Room, default) or "classic". No env
    var -- config.json > built-in "cr". Server-wide (a phone on the tunnel switches the
    desktop too), baked into the page at build like TERM_THEME."""
    v = overrides.get("UI_VIEW")
    return v if v in ("cr", "classic") else "cr"


def resolve_model_auto_apply(overrides):
    """Auto-apply role-model heal/upgrade (within each role's own source, with Revert) is ON by
    default. config.json > env BOB_MODEL_AUTO_APPLY > True; a non-bool is ignored."""
    v = overrides.get("MODEL_AUTO_APPLY")
    if isinstance(v, bool):
        return v
    return env("MODEL_AUTO_APPLY", "") != "0"


def resolve_pending_interval(overrides):
    """config.json > env BOB_PENDING_INTERVAL (through _v_interval) > "90d"."""
    for raw in (overrides.get("PENDING_INTERVAL"), env("PENDING_INTERVAL")):
        ok, val = _v_interval(raw)
        if ok:
            return val
    return "90d"


def resolve_pending_clean(overrides):
    """config.json > env BOB_PENDING_CLEAN > "dry-run" (invalid values fall through)."""
    for raw in (overrides.get("PENDING_CLEAN"), env("PENDING_CLEAN")):
        if raw in ("off", "dry-run", "safe"):
            return raw
    return "dry-run"


def resolve_gateway(overrides):
    """Which launcher a NEW Claude session uses: "anthropic" (`claude`) or "openrouter" (the
    configured OpenRouter launcher). Resumes follow the session's own recorded gateway
    regardless of this setting. No env var -- config.json > built-in default "anthropic",
    which keeps an unconfigured install unchanged."""
    if "GATEWAY" in overrides and overrides["GATEWAY"] in ("anthropic", "openrouter"):
        return overrides["GATEWAY"]
    return "anthropic"


def resolve_openrouter_launcher(overrides):
    """Command or path of the OpenRouter launcher (a wrapper that exports OpenRouter env vars and
    execs `claude`). No env var -- config.json only; built-in default is EMPTY = not configured."""
    v = overrides.get("OPENROUTER_LAUNCHER")
    return v.strip() if isinstance(v, str) else ""


def _resolve_board_int(key, env_suffix, default, lo, hi, overrides):
    """config.json > env > built-in default for the board paging sizes.

    Both keys are plain module attributes (repointed by apply_overrides), so the
    server reads the live value on every request — a Config edit reaches the next
    /api/list poll without a restart, like SNAPSHOT_TTL_MIN.
    """
    if key in overrides:
        try:
            return max(lo, min(hi, int(overrides[key])))
        except (TypeError, ValueError):
            pass
    try:
        return max(lo, min(hi, int(env(env_suffix, default))))
    except (TypeError, ValueError):
        return default


def resolve_board_initial(overrides):
    """Tiles on the board's first paint (3..60). config.json > BOB_BOARD_INITIAL > 8."""
    return _resolve_board_int("BOARD_INITIAL", "BOARD_INITIAL", 8, 3, 60, overrides)


def resolve_board_page(overrides):
    """Tiles added per scroll step (8..100). config.json > BOB_BOARD_PAGE > 24."""
    return _resolve_board_int("BOARD_PAGE", "BOARD_PAGE", 24, 8, 100, overrides)


def _resolve_mix_str(key, overrides):
    v = overrides.get(key)
    return v if isinstance(v, str) else ""


def resolve_mix_wrapper(overrides):
    """Default launcher in the model picker ("" = today's behaviour). config.json only; it only SELECTS among the
    wrappers models.py scanned -- it never adds a path to the scan."""
    return _resolve_mix_str("MIX_WRAPPER", overrides).strip()


def resolve_mix_models(overrides):
    """User-added model ids, one per line (a `/` = OpenRouter). config.json only; default empty."""
    return _resolve_mix_str("MIX_MODELS", overrides)


def resolve_mix_roles(overrides):
    """Role defaults for the picker, `role=id` per line. config.json only; default empty."""
    return _resolve_mix_str("MIX_ROLES", overrides)


def resolve_explain_wrapper(overrides):
    return _resolve_mix_str("EXPLAIN_WRAPPER", overrides).strip()


def resolve_explain_model(overrides):
    return _resolve_mix_str("EXPLAIN_MODEL", overrides)


def resolve_openrouter_slots_file(overrides):
    """Path of the OpenRouter slot file (`OR_MODEL_HIGH/MID/LOW=` lines). config.json only;
    built-in default is EMPTY = no slot hints."""
    v = overrides.get("OPENROUTER_SLOTS_FILE")
    return v.strip() if isinstance(v, str) else ""


def resolve_icon_scale(overrides):
    """Icon size as an integer percent of the sprite's native size (75..200). No env var --
    config.json > built-in default. Default 100 is exactly today's size, so an unconfigured
    install's appearance doesn't change under this feature."""
    if "ICON_SCALE" in overrides:
        try:
            v = int(overrides["ICON_SCALE"])
            if 75 <= v <= 200:
                return v
        except (TypeError, ValueError):
            pass
    return 100


def resolve_term_idle_ttl_min(overrides):
    """Minutes a terminal with no input and no counted output survives before it is closed (an open pane alone does not keep it).
    config.json > BOB_TERM_IDLE_TTL_MIN > 30; clamped to [1, 1440]."""
    if "TERM_IDLE_TTL_MIN" in overrides:
        try:
            return max(1, min(1440, int(overrides["TERM_IDLE_TTL_MIN"])))
        except (TypeError, ValueError):
            pass
    try:
        return max(1, min(1440, int(env("TERM_IDLE_TTL_MIN", 30))))
    except (TypeError, ValueError):
        return 30


def resolve_snapshot_ttl_min(overrides):
    """Minutes a cached session snapshot may be shown (labelled) after a switch, and how long a view
    whose polls fail stays up. config.json > BOB_SNAPSHOT_TTL_MIN > 30; clamped to [1, 1440]."""
    if "SNAPSHOT_TTL_MIN" in overrides:
        try:
            return max(1, min(1440, int(overrides["SNAPSHOT_TTL_MIN"])))
        except (TypeError, ValueError):
            pass
    try:
        return max(1, min(1440, int(env("SNAPSHOT_TTL_MIN", 30))))
    except (TypeError, ValueError):
        return 30


_RESOLVERS = {
    "LIVE_WINDOW": resolve_live_window,
    "TERM_RENDERER": resolve_term_renderer,
    "MAX_TERMS": resolve_max_terms,
    "TERM_IDLE_TTL_MIN": resolve_term_idle_ttl_min,
    "SNAPSHOT_TTL_MIN": resolve_snapshot_ttl_min,
    "BOARD_INITIAL": resolve_board_initial,
    "BOARD_PAGE": resolve_board_page,
    "TERMINAL": resolve_terminal,
    "TERM_APP": resolve_term_app,
    "TERM_ALLOW": resolve_term_allow,
    "PORT": resolve_port,
    "HOST": resolve_host,
    "ICON_STYLE": resolve_icon_style,
    "ICON_SCALE": resolve_icon_scale,
    "GATEWAY": resolve_gateway,
    "HEADER_LINE": resolve_header_line,
    "NOTIFY_CMD": resolve_notify_cmd,
    "NOTIFY_MIN_TURN": resolve_notify_min_turn,
    "BYPASS_PERMISSIONS": resolve_bypass_permissions,
    "EXTERNAL_TERMINAL": resolve_external_terminal,
    "TERM_THEME": resolve_term_theme,
    "OPENROUTER_LAUNCHER": resolve_openrouter_launcher,
    "OPENROUTER_SLOTS_FILE": resolve_openrouter_slots_file,
    "MIX_WRAPPER": resolve_mix_wrapper,
    "MIX_MODELS": resolve_mix_models,
    "MIX_ROLES": resolve_mix_roles,
    "EXPLAIN_WRAPPER": resolve_explain_wrapper,
    "EXPLAIN_MODEL": resolve_explain_model,
    "PENDING_INTERVAL": resolve_pending_interval,
    "PENDING_CLEAN": resolve_pending_clean,
    "UI_VIEW": resolve_ui_view,
    "MODEL_AUTO_APPLY": resolve_model_auto_apply,
}

# The seven keys that ALSO exist as a plain, freely-reassignable module attribute (see the
# big module comment above for why these specifically, and why a PEP 562 dynamic
# attribute was reverted in favour of this).
_PLAIN_ATTR_KEYS = ("LIVE_WINDOW", "TERM_RENDERER", "MAX_TERMS", "TERMINAL",
                    "TERM_IDLE_TTL_MIN", "SNAPSHOT_TTL_MIN", "BOARD_INITIAL", "BOARD_PAGE",
                    "GATEWAY", "OPENROUTER_LAUNCHER",
                    "OPENROUTER_SLOTS_FILE", "HEADER_LINE", "PENDING_INTERVAL", "PENDING_CLEAN",
                    "TERM_THEME", "MIX_WRAPPER", "MIX_MODELS", "MIX_ROLES", *EXPLAIN_KEYS, "BYPASS_PERMISSIONS", "EXTERNAL_TERMINAL",
                    "NOTIFY_CMD", "NOTIFY_MIN_TURN", "UI_VIEW", "MODEL_AUTO_APPLY")

# Seeded here from env/default ONLY (an explicit `{}`, never a file read) -- this module has
# no filesystem access of its own (see the big comment above), so at its own import time
# there is no config.json to consult yet regardless. A pre-existing config.json override is
# folded in by `apply_overrides()` below, called by server.py once at real startup and again
# on every GET/POST /api/config.
LIVE_WINDOW = resolve_live_window({})
TERM_RENDERER = resolve_term_renderer({})
MAX_TERMS = resolve_max_terms({})
TERMINAL = resolve_terminal({})
TERM_IDLE_TTL_MIN = resolve_term_idle_ttl_min({})
SNAPSHOT_TTL_MIN = resolve_snapshot_ttl_min({})
BOARD_INITIAL = resolve_board_initial({})
BOARD_PAGE = resolve_board_page({})
GATEWAY = resolve_gateway({})
HEADER_LINE = resolve_header_line({})
TERM_THEME = resolve_term_theme({})
OPENROUTER_LAUNCHER = resolve_openrouter_launcher({})
OPENROUTER_SLOTS_FILE = resolve_openrouter_slots_file({})
PENDING_INTERVAL = resolve_pending_interval({})
PENDING_CLEAN = resolve_pending_clean({})
MIX_WRAPPER = resolve_mix_wrapper({})
MIX_MODELS = resolve_mix_models({})
MIX_ROLES = resolve_mix_roles({})
EXPLAIN_WRAPPER = resolve_explain_wrapper({})
EXPLAIN_MODEL = resolve_explain_model({})
BYPASS_PERMISSIONS = resolve_bypass_permissions({})
EXTERNAL_TERMINAL = resolve_external_terminal({})
NOTIFY_CMD = resolve_notify_cmd({})
NOTIFY_MIN_TURN = resolve_notify_min_turn({})
UI_VIEW = resolve_ui_view({})
MODEL_AUTO_APPLY = resolve_model_auto_apply({})


def apply_overrides(overrides):
    """Given the CURRENT config.json content (`overrides` -- the caller, server.py, reads it
    via store._load_json(CONFIG_FILE, {}); config.py never touches store, see the module
    comment above), repoint the plain LIVE_WINDOW/TERM_RENDERER/MAX_TERMS/TERMINAL/GATEWAY/OPENROUTER_* globals
    and refresh the TERM_APP/TERM_ALLOW os.environ mirror. Called by server.py at real
    startup (run()) and at the top of every GET/POST /api/config, so both a browser-made
    change and a hand-edited config.json apply immediately, no restart, without this module
    ever reading the file itself."""
    for key in _PLAIN_ATTR_KEYS:
        globals()[key] = _RESOLVERS[key](overrides)
    resolve_term_app(overrides)     # side effect only here: mirrors into os.environ
    resolve_term_allow(overrides)   # ditto


def get(key, overrides):
    """Effective value of an EDITABLE key, given the config.json content the CALLER already
    loaded (`overrides`). LIVE_WINDOW/TERM_RENDERER/MAX_TERMS/TERMINAL/GATEWAY/OPENROUTER_* read the plain module
    attribute directly (globals()[key]) -- exactly what term_gate.py/term_vt.py already do
    -- so this reports precisely what those call sites would see, including a value a test
    repointed directly for its own purposes. TERM_APP/TERM_ALLOW/PORT/HOST have no such
    attribute and are resolved fresh from `overrides` instead."""
    if key in _PLAIN_ATTR_KEYS:
        return globals()[key]
    return _RESOLVERS[key](overrides)


def default_of(key):
    """The built-in/environment default of an EDITABLE key, with no config.json override.

    Setup and Help compares the live value against this to say "already the default" rather
    than pretending an untouched setting is an achievement. Only call for keys in
    EDITABLE (every one has a resolver -- the drift test pins that).
    """
    return _RESOLVERS[key]({})


def snapshot(overrides):
    """Every editable key's current effective value, whether config.json currently overrides
    it, and whether it needs a restart to apply -- the whole body of GET /api/config
    (server.py, which loads `overrides` once via store._load_json and should call
    apply_overrides(overrides) first -- see that function's docstring)."""
    return {
        key: {
            "value": get(key, overrides),
            "overridden": key in overrides,
            "restart": key in RESTART_REQUIRED,
        }
        for key in EDITABLE
    }


# =============================================================================
# Tunnel management (Config dialog "Tunnel" section)
# =============================================================================
#
# Investigation first (per the task this section came from): grepping the whole tree for
# tunnel/cloudflare/tailscale/ngrok turns up plenty of talk about the tunnel (term_gate.py,
# term_vt.py, term_launch.py, docs/remote-access.md, this file's own AUTH/BIND_HOST
# comments) but no STORED tunnel URL anywhere -- because there is nowhere for one to live.
# `make tunnel` (see the Makefile) shells out to `cloudflared tunnel --url
# http://localhost:$(TUNNEL_PORT)`, which mints a brand-new random
# `https://<word>-<word>.trycloudflare.com` address on every single run and prints it to a
# log file the Makefile then greps -- this Python process never sees that URL, has no way
# to ask cloudflared for it, and it changes on every restart regardless. So TUNNEL_URL below
# is plain user-entered data, no different in kind from a note or a title: the user tells
# the app what its own address currently is, purely so the Config dialog can display it and
# build the share URL. There is no resolver chain (env > default) for it the way PORT/HOST
# have one -- config.json is the only source, default "".
#
# TUNNEL_USER/TUNNEL_PASS are deliberately NOT a second credential concept. `make tunnel`
# refuses to start without BOB_AUTH ("the tunnel URL is public" -- see the Makefile), so
# the tunnel's login already IS BOB_AUTH, "user:pass" split on the first colon (see AUTH
# above). These two keys let the browser stage an edit to that credential's constituent
# parts and have it persist across dialog close/reopen, WITHOUT touching the live
# config.AUTH global -- AUTH stays env-only, forever, exactly as its own comment says.
# Editing here only stages a value; it takes effect the next time the process starts, when
# the user runs the restart command this feature hands them (which passes the edited value
# as BOB_AUTH on the command line -- see tunnel_restart_command below). Precedence when
# no override is staged: fall back to splitting the CURRENT config.AUTH, so the dialog's
# first paint shows "what's actually active" rather than blank fields next to a padlock
# that's already unlocked.
#
# Kept OUT of EDITABLE/VALIDATORS/_RESOLVERS above and given their own dedicated routes in
# server.py (GET /api/tunnel, GET /api/tunnel/reveal, POST /api/tunnel) rather than folding
# into the general POST /api/config -- so a credential can never be read back through the
# general config snapshot route (GET /api/config), only through the one deliberate reveal
# endpoint. tests/test_selfcheck.py already asserts `"BOB_AUTH" not in config.EDITABLE`;
# this feature does not touch that tuple at all, so that invariant is untouched.
#
# UPDATE (tunnel switch): bob/tunnel.py can now mint a real cloudflared tunnel from
# THIS process (no restart) and writes the live URL into this very TUNNEL_URL key itself --
# so it's no longer *only* user-entered data, it's also app-written whenever a tunnel is
# actually running (still user-editable as a manual fallback when the feature is off; the
# comment above about "no resolver chain, config.json is the only source" still holds). A
# companion key, TUNNEL_ON (child process should be alive across restarts), is intentionally
# left OUT of TUNNEL_EDITABLE below -- it is only ever flipped by tunnel.start()/stop()/
# autostart(), never by this general POST /api/tunnel route, so a client can't fake "on"
# without an actual cloudflared child existing. See server.py's POST /api/tunnel/ctl and
# tunnel.py's module docstring for the rest of the design.

TUNNEL_EDITABLE = ("TUNNEL_URL", "TUNNEL_USER", "TUNNEL_PASS", "TUNNEL_READONLY")


def _v_tunnel_url(v):
    if not isinstance(v, str) or len(v) > 2000:
        return False, None
    if v == "" or v.startswith("http://") or v.startswith("https://"):
        return True, v
    return False, None


def _v_tunnel_user(v):
    # No ':' -- that's the user/pass separator in the "user:pass" HTTP Basic credential
    # (see AUTH above); a username containing one would make the round trip through
    # BOB_AUTH="user:pass" ambiguous on the way back out. This is the "malformed
    # user:pass" rejection the feature's own tests pin down.
    if not isinstance(v, str) or len(v) > 200 or ":" in v:
        return False, None
    return True, v


TUNNEL_VALIDATORS = {
    "TUNNEL_URL": _v_tunnel_url,
    "TUNNEL_USER": _v_tunnel_user,
    "TUNNEL_PASS": _v_str(500),
    "TUNNEL_READONLY": _v_bool,
}


def resolve_tunnel_url(overrides):
    v = overrides.get("TUNNEL_URL")
    return v if isinstance(v, str) else ""


def resolve_tunnel_user(overrides):
    if "TUNNEL_USER" in overrides and isinstance(overrides["TUNNEL_USER"], str):
        return overrides["TUNNEL_USER"]
    return AUTH.split(":", 1)[0] if AUTH else ""


def resolve_tunnel_pass(overrides):
    if "TUNNEL_PASS" in overrides and isinstance(overrides["TUNNEL_PASS"], str):
        return overrides["TUNNEL_PASS"]
    return AUTH.split(":", 1)[1] if ":" in AUTH else ""


def tunnel_readonly_env():
    """Is the BOB_TUNNEL_READONLY env floor set? (1/true/yes/on, case-insensitive.)"""
    return env("TUNNEL_READONLY", "").strip().lower() in ("1", "true", "yes", "on")


def resolve_tunnel_readonly(overrides):
    """Tunnel read-only mode. The env var is a floor (cannot be switched off from config);
    otherwise the TUNNEL_READONLY override applies. Fails closed: a non-bool value or a
    non-dict `overrides` means read-only."""
    if tunnel_readonly_env():
        return True
    if not isinstance(overrides, dict):
        return True
    if "TUNNEL_READONLY" in overrides:
        v = overrides["TUNNEL_READONLY"]
        return v if isinstance(v, bool) else True
    return False


def tunnel_public(overrides):
    """The Config dialog's default, no-secrets-in-the-response read (GET /api/tunnel): the
    URL (not sensitive) plus only WHETHER a user/password are set -- never the values
    themselves, and never fabricated when unset. See tunnel_reveal for the one deliberate
    route that returns the raw credential."""
    return {
        "url": resolve_tunnel_url(overrides),
        "user_set": bool(resolve_tunnel_user(overrides)),
        "pass_set": bool(resolve_tunnel_pass(overrides)),
        "auth_set": bool(AUTH),
        "readonly": resolve_tunnel_readonly(overrides),
        "readonly_env": tunnel_readonly_env(),
    }


# Safe-without-encoding characters for a URL userinfo component (RFC 3986 unreserved set).
_USERINFO_SAFE = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"


def _pct_encode(s):
    """Percent-encode `s` for safe use inside a URL userinfo component. config.py imports
    nothing but os (see the big module comment up top -- an earlier attempt to add a second
    import here broke both `make bundle`'s self-containment check and a test that execs this
    file's source into a bare namespace), so this hand-rolls the dozen lines
    urllib.parse.quote would otherwise cover rather than adding an import just for it."""
    out = []
    for ch in s:
        if ch in _USERINFO_SAFE:
            out.append(ch)
        else:
            for b in ch.encode("utf-8"):
                out.append("%%%02X" % b)
    return "".join(out)


def share_url(url, user, password):
    """The standard `https://user:pass@host/...` userinfo form -- never a query string,
    which is where credentials leak into server logs and browser history most readily.
    Strips any userinfo already present in `url` (a user who pasted one in by hand) before
    adding the real one -- only within the authority part of the URL, so a literal '@'
    further into the path is left alone. Returns "" when there is no URL to build on."""
    if not url:
        return ""
    sep = "://"
    i = url.find(sep)
    if i == -1:
        scheme, rest = "https://", url
    else:
        scheme, rest = url[:i + len(sep)], url[i + len(sep):]
    slash = rest.find("/")
    if slash == -1:
        authority, tail = rest, ""
    else:
        authority, tail = rest[:slash], rest[slash:]
    at = authority.find("@")
    if at != -1:
        authority = authority[at + 1:]
    userinfo = _pct_encode(user or "")
    if password:
        userinfo += ":" + _pct_encode(password)
    if not userinfo:
        return scheme + authority + tail
    return scheme + userinfo + "@" + authority + tail


def _shq(s):
    """POSIX single-quote shell-escaping -- safe for any byte a credential might contain
    (unlike double quotes, which still let $ and backticks expand inside them)."""
    return "'" + s.replace("'", "'\\''") + "'"


def tunnel_restart_command(user, password):
    """The exact command the Makefile's `tunnel` target expects (see Makefile: it refuses to
    start without BOB_AUTH set in the environment -- "the tunnel URL is public" -- then
    runs `PORT=$(TUNNEL_PORT) HOST=127.0.0.1 nohup python3 -m bob` plus cloudflared).
    This is the common case -- a user working with `make`/`make tunnel` -- not a hand-rolled
    invocation; the Config dialog's own footnote next to this states that plainly rather
    than silently assuming it."""
    return "BOB_AUTH=%s make tunnel" % _shq(user + ":" + password)


def tunnel_reveal(overrides):
    """The ONE deliberate route allowed to return the raw credential (server.py's GET
    /api/tunnel/reveal) -- reached only by an explicit user action (the dialog's Show
    button), never the default read. Bundles the restart command and share URL alongside it
    since both already embed the same raw values and there is no secrecy tier below "the
    user asked to see it"."""
    user = resolve_tunnel_user(overrides)
    pw = resolve_tunnel_pass(overrides)
    url = resolve_tunnel_url(overrides)
    return {
        "user": user,
        "pass": pw,
        "restart_cmd": tunnel_restart_command(user, pw),
        "share_url": share_url(url, user, pw),
    }


# App-owned state that lives beside the package (config.py's *_FILE constants, their lock
# siblings and the port/token/drain files). `--migrate-state` moves these from the pre-rename
# <repo>/aitracker/ into this package dir. The rebuildable index.db* cache is deliberately
# not moved: a schema bump rebuilds it, and renaming a live WAL db under an open connection
# corrupts the split. The old cache is left where it is.
_STATE_FILES = (
    "flags.json", "flags.json.lock",
    "titles.json", "titles.json.lock",
    "title_sync.json", "title_sync.json.lock",
    "pins.json", "pins.json.lock",
    "hidden.json", "hidden.json.lock",
    "notes.json", "notes.json.lock",
    "note_queue.json", "note_queue.json.lock",
    "prompts.json", "prompts.json.lock",
    "seen.json", "seen.json.lock",
    "deeplink_errors.json", "deeplink_errors.json.lock",
    "model_keep.json", "model_keep.json.lock",
    "forks.json", "forks.json.lock",
    "last_terms.json", "last_terms.json.lock",
    "last_login.json", "last_login.json.lock",
    "mix.json", "mix.json.lock",
    "auto_mode_trust.json", "auto_mode_trust.json.lock",
    "config.json", "config.json.lock",
    "port", "token", "drain.log",
    "pending.json", "pending.json.lock", "pending.log",
)


_MIGRATED_MARKER = ".bob-migrated"


def legacy_package_dir():
    """The pre-rename package dir (<repo>/aitracker), a sibling of this one."""
    return os.path.join(os.path.dirname(_HERE), "aitracker")


def _real_legacy_dir():
    """The legacy dir when it is a real directory (never a symlink) and not this package;
    None otherwise. The one precondition every migration path shares."""
    old = legacy_package_dir()
    if os.path.abspath(old) == os.path.abspath(_HERE):
        return None
    if os.path.islink(old) or not os.path.isdir(old):
        return None
    return old


def legacy_state_pending():
    """True only when a package checkout's pre-rename dir still holds app-owned state to move:
    an app-owned state file or a real (non-symlink) gateway-settings/ directory. The
    rebuildable index.db* cache is deliberately not a trigger: a kept cache is terminal (it
    moves only as a passenger of a run that real state triggered). Pure lstats — no socket,
    no side effect. False for the bundle, a missing/symlinked old dir, and for the tracked
    alias files + .bob-migrated marker + gateway-settings symlink that a finished migration
    leaves behind."""
    if not os.path.isfile(os.path.join(_HERE, "__init__.py")):
        return False                       # the standalone bundle: no package state to migrate
    old = _real_legacy_dir()
    if old is None:
        return False
    for name in _STATE_FILES:
        if name.endswith(".lock"):
            continue                      # a stale lock is not state to move
        if os.path.lexists(os.path.join(old, name)):
            return True
    gs = os.path.join(old, "gateway-settings")
    return os.path.isdir(gs) and not os.path.islink(gs)


def _listening_state_port(old):
    """The port named by <old>/port or <_HERE>/port when something is accepting loopback
    connections on it, else None. A loaded Bob (old or new) means the state must not move."""
    import socket
    for d in (old, _HERE):
        try:
            with open(os.path.join(d, "port")) as f:
                port = int(f.read().strip())
        except (OSError, TypeError, ValueError):
            continue
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return port
        except OSError:
            continue
    return None


def _legacy_has_extra(old):
    """True when the old dir holds more than the tracked stand-in files."""
    try:
        names = set(os.listdir(old))
    except OSError:
        return False
    return bool(names - {"__init__.py", "__main__.py", "__pycache__",
                         _MIGRATED_MARKER})


def _write_migrated_marker(old):
    """Drop the empty marker that records "this old dir belongs to a pre-rename install".
    Written before the first move, so a crash mid-loop still leaves it; the symlink repair
    below runs only while it exists. O_EXCL: an existing marker is left alone."""
    try:
        fd = os.open(os.path.join(old, _MIGRATED_MARKER),
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    except OSError:
        pass


def _move_index_cache(old, rows):
    """The startup run only (Decision 1): move the rebuildable index.db* cache as one unit.
    All three files or none: a destination that exists, a non-empty old WAL (a live writer's
    split), or a non-regular source keeps the whole set where it is. Rows name the outcome."""
    names = ("index.db", "index.db-wal", "index.db-shm")
    srcs = {n: os.path.join(old, n) for n in names}
    dsts = {n: os.path.join(_HERE, n) for n in names}
    present = [n for n in names if os.path.lexists(srcs[n])]
    if not present:
        return
    wal = srcs["index.db-wal"]
    try:
        wal_busy = (os.path.isfile(wal) and not os.path.islink(wal)
                    and os.path.getsize(wal) > 0)
    except OSError:
        wal_busy = True
    if any(os.path.lexists(dsts[n]) for n in names):
        rows.append(("index.db", "kept (destination exists)"))
    elif wal_busy:
        rows.append(("index.db", "kept (old WAL is non-empty)"))
    elif any(os.path.islink(srcs[n]) or not os.path.isfile(srcs[n]) for n in present):
        rows.append(("index.db", "kept (not a regular file)"))
    else:
        for name in present:          # index.db first, then its WAL/SHM siblings
            os.replace(srcs[name], dsts[name])
            rows.append((name, "moved"))


def migrate_state(include_index=False):
    """Move app-owned state from <repo>/aitracker/ into this package dir.

    Reached by the CLI (`python3 -m bob --migrate-state`) and by server.run() at first start.
    Never overwrites an existing destination, never follows a symlink, and keeps each file's
    mode (config.json stays 0600). A run that moves anything first writes the empty
    .bob-migrated marker. gateway-settings/ moves as a whole directory with os.replace (modes
    kept, no copying) and the old path is left as a relative symlink to the new one, because
    background jobs' respawnFlags still name the old absolute path; a missing symlink is
    repaired only while the marker exists. include_index=True (the startup run) also moves the
    rebuildable index.db* cache as one unit, and only with an empty WAL and absent
    destinations. Refuses, moving nothing, while either package dir's port file names a live
    listener. A file whose destination already exists is left in place, and one stderr line
    names every such file (never its contents) and points at this CLI for the manual merge.
    Returns a list of (name, action) rows; an absent old dir, or a non-package (bundle)
    layout, is a no-op.
    """
    old = legacy_package_dir()
    rows = []
    if not os.path.isfile(os.path.join(_HERE, "__init__.py")):
        return rows                       # the standalone bundle: no package state to migrate
    old = _real_legacy_dir()
    if old is None:
        return rows
    busy = _listening_state_port(old)
    if busy is not None:
        return [("all", "refused: a Bob server is still running on :%d; stop it first" % busy)]
    if legacy_state_pending():
        _write_migrated_marker(old)
    for name in _STATE_FILES:
        src = os.path.join(old, name)
        dst = os.path.join(_HERE, name)
        if not os.path.lexists(src):
            continue
        if os.path.lexists(dst):
            if name.endswith(".lock"):
                try:
                    st = os.lstat(src)
                    if (stat.S_ISREG(st.st_mode) and not os.path.islink(src)
                            and st.st_size == 0):
                        os.unlink(src)
                        rows.append((name, "removed (stale lock)"))
                        continue
                except OSError:
                    pass
            rows.append((name, "kept (destination exists)"))
            continue
        if os.path.islink(src) or not os.path.isfile(src):
            rows.append((name, "skipped (not a regular file)"))
            continue
        os.replace(src, dst)          # same filesystem: atomic, mode preserved
        rows.append((name, "moved"))
    if include_index:
        _move_index_cache(old, rows)
    src = os.path.join(old, "gateway-settings")
    dst = GATEWAY_SETTINGS_DIR
    rel = os.path.join(os.pardir, os.path.basename(_HERE), "gateway-settings")
    if os.path.lexists(src) and not os.path.islink(src) and os.path.isdir(src):
        if os.path.lexists(dst):
            rows.append(("gateway-settings", "kept (destination exists)"))
        else:
            os.replace(src, dst)      # the directory itself: modes kept, nothing copied
            os.symlink(rel, src)
            rows.append(("gateway-settings", "moved; old path symlinked"))
    elif (not os.path.lexists(src) and os.path.isdir(dst) and not os.path.islink(dst)
          and (os.path.lexists(os.path.join(old, _MIGRATED_MARKER))
               or _legacy_has_extra(old))):
        # a previous run moved the dir but died before linking it (or the link was removed).
        # Only a dir that already went through the migration gets the link: a fresh clone's
        # tracked aitracker/ alias must not grow one just because bob/gateway-settings exists.
        # A pre-marker CLI migration left other state behind, which counts as migrated too.
        os.symlink(rel, src)
        rows.append(("gateway-settings", "old path symlinked"))
    kept = [name for name, action in rows
            if action == "kept (destination exists)"
            and not name.endswith(".lock")
            and not name.startswith("index.db")]
    if kept:
        # Never overwrite a user-authored file, but never let the split be silent either:
        # one line names the files (never their contents) and the manual merge path.
        print("bob: state left in %s because %s already has: %s — merge by hand with "
              "`python3 -m bob --migrate-state`" % (old, _HERE, ", ".join(kept)),
              file=sys.stderr, flush=True)
    return rows

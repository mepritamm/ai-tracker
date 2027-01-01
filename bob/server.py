import datetime, json, os, re, sys, errno, socket, threading, webbrowser, base64, hmac, hashlib, time, traceback, signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from . import config, store                # paths and AUTH are referenced live
from .store import sweep_sending
from . import tunnel                       # runtime tunnel switch -- see tunnel.py's module docstring
from . import tindex                       # indexed search; standalone bundle falls back to scanning
from . import usage_acc                    # bounded background usage rollups
from . import insights                     # cross-session rollup summaries
from .retention import claude_retention
from .config import NARR_PAGE
from .util import is_loopback_host, origin_matches_host, TRACKER_LINE_PREFIX, main_repo_root
from .page import build_page
from .gateway import openrouter_configured, openrouter_enabled, claude_auth_status
from .accounts import claude_usage, openrouter_usage, openrouter_models, openrouter_peek, auggie_auth_status, auggie_usage, usage_invalidate
from .registry import all_sessions, parse_any, search_shared, search_session, drill, resolve_ref, _attached_pty, provider_for, lineage, plan_events, list_page, search_everything, _search_everything, remote_detail, scan_session, SearchQueryError, THINKING_REF_RE
# CODES is imported UNALIASED on purpose: scripts/bundle.py flattens modules into one
# namespace and drops import lines, so an `as` alias would not exist in dist/bob.py.
from .deeplink import CODES, SHELL_ROOTS, is_shell_path, error_page, record_error, list_errors, clear_errors
from .providers import claude as claude_provider
from .providers.claude import ClaudeProvider, last_fs_count, DEFAULT_LIST_LIMIT
from .pending import start_worker, load_report, item_detail, run_async
from .schedule import sched_install, sched_uninstall, sched_status, autoinstall_once, _optout_path
from .schedule import svc_install, svc_uninstall, svc_status, svc_baked, svc_spawn_deferred, SVC_WAIT, SVC_GRACE
from .update import update_status, update_fetch, update_apply, start_restart, _APPLY
from .agent_cli import agent_job_header, agent_status, agent_plan_upgrade, agent_start, agent_job_running, agent_plan_resume_all, agent_start_resume_all, mcp_reload_start
from .store import set_hidden, load_flags, save_flags, load_titles, load_pins, load_notes, save_notes, save_model_keep, load_title_sync, save_title_sync, _load_json, _save_json, _update_json, load_last_login, secure_config_file
# TITLES_FILE/PINS_FILE (below) are referenced live as config.TITLES_FILE/config.PINS_FILE at
# their write sites, never imported by name -- a copied name freezes the value at import
# time, so a caller that repoints config.TITLES_FILE (e.g. a test's temp-dir override) would
# be silently ignored. store.py and the providers already follow this "config.NAME, not a
# copied import" rule (see CLAUDE.md); this file used to be the one exception for exactly
# these two paths -- FLAGS_FILE/NOTES_FILE were never actually at risk here since their real
# write path (store.save_flags()/save_notes()) already reads config.FLAGS_FILE/config.NOTES_FILE
# live on its own, but TITLES_FILE/PINS_FILE had no such protection.

# ponytail: route seam for optional feature modules (the terminal tiers). A module registers its
# own routes here on import instead of server.py forking a per-feature elif chain. See the loader
# at the bottom of this file.
EXTRA_GET = {}    # path -> fn(handler, parsed_url)
EXTRA_POST = {}   # path -> fn(handler, parsed_url, body)
LAST_LIST_POLL = 0.0  # latest dashboard list poll, including read-only visitors

# --- login gate: a styled login page + a signed-cookie session (routes accept the cookie OR HTTP Basic,
# so curl -u still works). TWO credentials now, resolved per request by Handler._cred(): a request
# that demonstrably arrived through cloudflared (Cf-Connecting-Ip/Cf-Ray -- tunnel.via_tunnel()) is
# judged against the staged tunnel.cred(); every direct loopback/LAN request still uses config.AUTH
# (BOB_AUTH), exactly as before. Both compared in constant time; _sign/_make_token/_token_ok take
# the key explicitly (not a hardcoded config.AUTH) so either credential can sign/verify a cookie. ---
_COOKIE_TTL = 43200  # 12h

def _sign(msg, key):
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()

def _make_token(key, ttl=_COOKIE_TTL):
    exp = str(int(time.time()) + ttl)
    return exp + "." + _sign(exp, key)

def _token_ok(tok, key):
    try:
        exp, sig = tok.split(".", 1)
    except ValueError:
        return False
    if not hmac.compare_digest(sig, _sign(exp, key)):   # constant-time — a forged/edited cookie fails
        return False
    try:
        return int(exp) > int(time.time())          # not expired
    except ValueError:
        return False

# theme tokens duplicated here (the login page is server-rendered, outside the SPA's app.css) so it's
# fully legible in Light too. Keep in sync with web/app.css :root / html.light.
_LOGIN_CSS = """:root{--app:#0c0f15;--card:#0e121a;--line:#1c2330;--line3:#2c333f;--text:#e6edf3;--muted:#8b98a8;--dim:#6b7585;--blue:#4c8dff;--red:#f85149;--ring1:#4c8dff;--ring2:#29d398}
html.light{--app:#f4efe3;--card:#fbf8f0;--line:#e3d9c4;--line3:#d8ccae;--text:#2b2820;--muted:#6f6754;--dim:#958c76;--blue:#2f6bd8;--red:#c53d2c;--ring1:#2f6bd8;--ring2:#1f9d6b}
*{box-sizing:border-box}html,body{height:100%;margin:0;background:var(--app);color:var(--text);font-family:'Source Sans 3',system-ui,sans-serif;display:flex;align-items:center;justify-content:center}
.lw{width:min(92vw,400px);padding:20px}
.lc{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:30px 26px 24px;box-shadow:0 14px 44px rgba(0,0,0,.35);text-align:center}
.lt{font-size:19px;font-weight:700;margin:12px 0 3px}.ls{font-size:12.5px;color:var(--muted);margin-bottom:22px}
.lf{text-align:left;margin-bottom:13px}.lf label{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.5px;color:var(--dim);margin-bottom:5px}
.lf input{width:100%;background:var(--app);border:1px solid var(--line3);color:var(--text);border-radius:9px;padding:11px 12px;font-size:14px;outline:none}
.lf input:focus{border-color:var(--blue)}
.lb{width:100%;margin-top:6px;min-height:46px;padding:12px;border:0;border-radius:10px;background:linear-gradient(90deg,var(--ring1),var(--ring2));color:#fff;font-weight:700;font-size:14px;cursor:pointer}
.lb:active{opacity:.9}.le{color:var(--red);font-size:12.5px;min-height:17px;margin-top:9px}
.lfoot{margin-top:16px;font-size:11px;color:var(--dim);line-height:1.5}"""

_LOGO = ("<svg viewBox='0 0 32 32' xmlns='http://www.w3.org/2000/svg' width=42 height=42>"
  "<rect x='2.5' y='2.5' width='27' height='27' rx='8' fill='#11161f' stroke='#f5b443' stroke-width='2'/>"
  "<path d='M6.5 18h3.6l2-5.6 3 10 2.2-6.3 1.5 1.9H25' fill='none' stroke='#f5b443' stroke-width='2.3' stroke-linecap='round' stroke-linejoin='round'/>"
  "<circle cx='23.4' cy='9' r='3' fill='#29d398'/></svg>")

def login_page():
    return ("<!doctype html><html><head><meta charset=utf-8>"
      "<meta name=viewport content='width=device-width,initial-scale=1'>"
      "<title>Bob - The Builder — Sign in</title><meta name=theme-color content='#0c0f15'>"
      "<script>try{if(localStorage.theme==='light')document.documentElement.classList.add('light')}catch(e){}</script>"
      "<style>" + _LOGIN_CSS + "</style></head><body>"
      "<div class=lw><form class=lc onsubmit='return doLogin(event)'>" + _LOGO +
      "<div class=lt>Bob - The Builder</div><div class=ls>Private dashboard · protected access</div>"
      "<div class=lf><label>Username</label><input id=lu autocomplete=username autofocus></div>"
      "<div class=lf><label>Password</label><input id=lp type=password autocomplete=current-password></div>"
      "<button class=lb type=submit><svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true' focusable='false' style='width:1em;height:1em;vertical-align:-0.15em'><path d='M5 11h14v9H5z'/><path d='M8 11V7a4 4 0 0 1 7.5-2'/></svg> Unlock dashboard</button>"
      "<div class=le id=lerr></div>"
      "<div class=lfoot>HTTP Basic via <code>BOB_AUTH</code> · constant-time · read-only</div>"
      "</form></div>"
      "<script>async function doLogin(e){e.preventDefault();"
      "var r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},"
      "body:JSON.stringify({user:document.getElementById('lu').value,pass:document.getElementById('lp').value})});"
      "if(r.ok){location.reload()}else{document.getElementById('lerr').textContent='Incorrect username or password'}"
      "return false}</script></body></html>")


def _term_count():
    """Live terminal count for the sidebar's "Manage terminals" badge, or None when the count
    would be meaningless to show.

    Folded into /api/list's response the SAME way the server clock is (see the X-Server-Now
    comment at the /api/list route below): a response header, not a body reshape, so the sidebar
    gets this on its EXISTING poll instead of a second timer hitting GET /api/term/list every
    tick (a 403 on every one of those wherever the feature is off, purely for cosmetics — the
    gap this closes).

    Degrades to None -- the caller omits the header entirely -- in exactly the states where the
    Manage terminals panel itself would 403 on open: BOB_TERMINAL=0, or reachable beyond
    loopback without BOB_AUTH configured (term_gate.allowed() is the SAME check GET
    /api/term/list's own term_gate.guard() makes; conventions rule 5 -- server decides, client
    only renders what it's given, never re-derives the gate itself).

    term_vt/term_gate are optional modules while the terminal tiers are built in parallel (see
    the loader at the bottom of this file) -- this file doesn't own them, so it only calls the
    accessor they already export (term_vt._live_count()) rather than reaching into their
    internals. Deliberately does NOT import them here: the loader below already imports both,
    unconditionally, at server startup, so by request time they're either sitting in sys.modules
    (real bug inside one of them would already have crashed the loader, not this function) or
    they were never there to begin with -- a parallel-dev worktree missing the module, or the
    flattened `make bundle` standalone script, which regex-strips that loader entirely and ships
    without the terminal feature (see scripts/bundle.py's comment on it). A plain sys.modules
    lookup handles every one of those states as the same "not available -> None" outcome, with
    no import attempt of its own -- which also means this function carries none of the
    package-relative-import text the bundler has to special-case for the loader below (that
    string-replace already asserts nothing ELSE in this file needs the same treatment)."""
    term_gate = sys.modules.get("bob.term_gate")
    term_vt = sys.modules.get("bob.term_vt")
    if term_gate is None or term_vt is None:
        return None
    if not term_gate.allowed():
        return None
    # _live_count() iterates the module-global PTYS dict; open_pty()/_reap() mutate it from other
    # request threads (ThreadingHTTPServer), so the iteration must run under term_vt._LOCK -- the
    # same discipline _live_list()'s docstring states and the one pre-existing caller (the 429
    # path above open_pty(), term_vt.py ~2079-2081) already follows. Skipped: the _reap() sibling
    # call that path also makes under the lock. This is a read-only display count on a 5s poll,
    # not a slot-allocation decision, so a pty that finished moments ago and hasn't been reaped
    # yet is an acceptable staleness -- and it's already excluded from the number regardless,
    # since _live_count()'s own `if not p.done` filter drops it whether or not it's still resident
    # in PTYS. Reaping here would just do another route's cleanup work on every poll tick for no
    # change in the reported value.
    with term_vt._LOCK:
        return term_vt._live_count()


_RENAME_SANITIZE_RE = re.compile(r"[\r\n\t\x00-\x1f\x7f\x85\u2028\u2029]+")


def _sanitize_rename_text(t):
    """Collapse every run of \\r/\\t/\\n or any other control byte (<0x20, plus DEL) into a
    single space and strip -- this string is typed into a live pty via term_vt.inject()
    (POST /api/title's best-effort Claude-session sync), so a raw newline must never reach
    it: that would submit the line early or inject extra keystrokes the user never asked
    for. Ordinary spaces are left alone."""
    return _RENAME_SANITIZE_RE.sub(" ", t).strip()


class _RenameSyncCapture:
    """Minimal handler-like shim so term_vt.inject()/term_gate.guard() -- which only ever
    call `handler._json(obj, code, headers)` and read `handler.headers` -- can run headless,
    capturing their result instead of writing to a real HTTP response. POST /api/title's own
    response is already in flight on the REAL handler by the time this sync runs; a second
    write to that same socket would corrupt it."""
    def __init__(self):
        self.result = None
        self.headers = {}

    def _json(self, obj, code=200, headers=None):
        self.result = obj


def _sync_title_to_claude(sid, title):
    """Best-effort sync of a Bob rename into the REAL Claude session, by typing Claude
    Code's own `/rename <title>` slash command into whatever terminal currently has this
    session's `claude` CLI in its foreground. Hard rule (CLAUDE.md): this NEVER writes to
    ~/.claude/** itself -- the only sync path is this injected slash command, same as a
    human typing it. Returns False, never raises, for every case sync isn't possible: no
    open terminal for `sid`, the foreground process isn't `claude`, the terminal tier
    module isn't loaded (bundler / parallel-dev worktree), or the injection itself
    failed/timed out.

    Reuses -- does not reimplement -- the exact two primitives the model/effort switchers
    already drive from the client: `registry._attached_pty(sid)` (the SAME tty lookup +
    foreground-Claude check behind meta.term_tty/term_attached) and `term_vt.inject()`
    (the SAME primitive behind POST /api/term/inject)."""
    try:
        pty = _attached_pty(sid)
        if pty is None:
            return False
        term_vt = sys.modules.get("bob.term_vt")
        if term_vt is None:
            return False
        cap = _RenameSyncCapture()
        text = "/rename " + _sanitize_rename_text(title)
        term_vt.inject(cap, None, {"tty": pty.id, "session": sid, "text": text, "submit": True, "clear_first": True})
        return isinstance(cap.result, dict) and cap.result.get("ok") is True
    except Exception:
        return False


# --- caller identity (moved here from term_launch.py so the read-only gate and the terminal route
# share one definition, at module level: scripts/bundle.py strips only top-level imports and does
# not bundle term_launch, so a late/relative import here would raise in dist/bob.py).
# Headers that only ever appear when something forwarded the request on the caller's behalf.
# cloudflared (`make tunnel`) sets CF-Connecting-IP / CF-Ray / X-Forwarded-For; nginx, Caddy and
# ngrok set the X-Forwarded-* / Forwarded family. WHY sniff headers at all: the peer address
# does not distinguish a local user from the public internet, because a tunnel terminates on
# this machine and connects to the server over loopback. Any of these present => not local.
_PROXY_HEADERS = ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded",
                  "CF-Connecting-IP", "CF-Ray", "X-Real-IP")
_NOT_LOCAL = "; this opens a terminal on Bob's own Mac"


def _proxy_header(handler):
    """Name of the first proxy fingerprint header present, or "" -- see _PROXY_HEADERS."""
    for h in _PROXY_HEADERS:
        if handler.headers.get(h, ""):
            return h
    return ""


def _local_caller(handler):
    """(ok, error). Belt: no proxy fingerprint. Braces: the peer address is still loopback.
    Neither is sufficient alone: a tunnel terminates on loopback, while a forwarding
    intermediary that hides its headers can make a remote caller look local. A direct
    LAN peer is rejected. This check is best effort, not a guarantee; authentication is
    still required where the protected feature needs it. See term_launch.py's module
    docstring for what this does NOT promise."""
    hdr = _proxy_header(handler)
    if hdr:
        return False, "refused: request appears to be proxied (%s)%s" % (hdr, _NOT_LOCAL)
    if not origin_matches_host(handler.headers):   # CSRF: a cross-site page's fetch carries its own Origin
        return False, "refused: cross-origin request%s" % _NOT_LOCAL
    peer = handler.client_address[0]
    if peer != "127.0.0.1":
        return False, "refused: caller is not on this machine (%s)%s" % (peer, _NOT_LOCAL)
    # DNS-rebinding guard, same policy as term_gate.guard: with no login configured a rebinding
    # page reaches us from loopback with an attacker Host. With BOB_AUTH set the login cookie
    # is the protection and tunnel/LAN Hosts are legitimate, so the check does not apply.
    if not config.AUTH and not is_loopback_host(handler.headers.get("Host", "")):
        return False, "refused: Host is not loopback%s" % _NOT_LOCAL
    return True, ""


def _owner_caller(handler):
    """Local caller plus a loopback Host, even when a login is configured."""
    ok, err = _local_caller(handler)
    if not ok:
        return ok, err
    if not is_loopback_host(handler.headers.get("Host", "")):
        return False, "refused: Host is not loopback%s" % _NOT_LOCAL
    return True, ""


def _mask_explain_config(handler, snap):
    if not _owner_caller(handler)[0]:
        for key in config.EXPLAIN_KEYS:
            snap[key].update(value="", overridden=False)


_USAGE_GET = ("/api/usage/claude", "/api/usage/openrouter", "/api/models/openrouter", "/api/models/sources",
              "/api/models/proxy-check", "/api/usage/auggie", "/api/auggie/auth")


def _is_config_file(fp):
    """True when fp is config.json (samefile: symlinks and case-insensitive disks included)."""
    try:
        return os.path.exists(config.CONFIG_FILE) and os.path.samefile(fp, config.CONFIG_FILE)
    except OSError:
        return False


def _same_site(handler):
    """Browsers send Sec-Fetch-Site; CLI callers send none (treated as same-origin), the SPA sends same-origin."""
    return handler.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")


_CLAUDE_AUTH_KEYS = ("available", "logged_in", "auth_method", "subscription", "label", "error")

_STARTED = "%.6f" % time.time()   # per-process; an in-place restart re-imports this, so open tabs see it change
_PAGE_LOCK = threading.Lock()
_PAGE_KEY = None
_PAGE_BODY = b""
_PAGE_HASH = ""


def _page_response():
    """Cache the exact served bytes and digest; rebuild when a page-baked setting changes."""
    global _PAGE_KEY, _PAGE_BODY, _PAGE_HASH
    key = (config.LIVE_WINDOW, config.TERM_THEME, config.TERM_TAB_HOSTS, bool(config.AUTH),
           config.LIST_POLL_MS, config.LIST_GAP_MS, config.LIST_STREAM_POLL_MS, config.HIDDEN_RECOVERY_MS,
           config.LIST_FAILURE_COUNT, config.LIST_SLOW_START_MS, config.UI_VIEW)
    with _PAGE_LOCK:
        if _PAGE_KEY != key:
            body = build_page().encode()
            _PAGE_BODY, _PAGE_HASH = body, hashlib.blake2b(body).hexdigest()
            _PAGE_KEY = key
        return _PAGE_BODY, _PAGE_HASH


def _run_jobs():
    """Open term_run jobs (optional module: absent from the bundle). Already included in update's `terminals`."""
    m = sys.modules.get("bob.term_run")
    try:
        return int(m._live_count()) if m is not None else 0
    except Exception:
        return 0


def _update_body(st):
    """update_status()/update_fetch() body plus the run-job part of its `terminals` total."""
    st = dict(st)
    st["run_jobs"] = _run_jobs()
    return st


def _sched_body(rc=None):
    st = sched_status()
    st["supported"] = sys.platform in ("darwin", "win32")
    st["opted_out"] = os.path.exists(_optout_path())
    if rc:
        st["error"] = ("scheduler is not available here (no OS scheduler, or a linked worktree checkout)"
                       if rc == 2 else "scheduler install failed")
    return st


def _health_module():
    if 'bob' not in sys.modules:
        return None  # the standalone bundle has no package
    try:
        return __import__('bob.health', fromlist=['health'])
    except ModuleNotFoundError as e:
        if e.name in ('bob.health', 'bob.tindex'):
            return None
        raise


def _help_module():
    if 'bob' not in sys.modules:
        return None
    try:
        return __import__('bob.help_content', fromlist=['help_content'])
    except ModuleNotFoundError as e:
        if e.name == 'bob.help_content':
            return None
        raise


def _help_state_module():
    if 'bob' not in sys.modules:
        return None
    try:
        return __import__('bob.help_state', fromlist=['help_state'])
    except ModuleNotFoundError as e:
        if e.name == 'bob.help_state':
            return None
        raise


def _svc_body(this_port, rc=None):
    """svc_status() plus what only the server knows; the client renders these strings and flags verbatim."""
    st = svc_status()
    health = _health_module()
    if health is not None:
        health.note_service(st)
    st["self"] = bool(config.SERVICE)
    st["this_port"] = this_port
    st["install_port"] = st["port"] if st["installed"] and st["port"] else config.BIND_PORT
    st["started_at"] = _STARTED
    st["waiting"] = bool(st["loaded"] and st["pid"] and not config.SERVICE and st["port"] == this_port)
    if rc == 2:
        st["error"] = st["reason"] or "the background service cannot be installed here"
    elif rc == 1:
        st["error"] = "launchctl bootstrap failed; see ~/Library/Logs/bob-server.log"
    return st


def _autoinstall_thread(reregistered=False, done=None):
    try:
        r = autoinstall_once()
        if r.get("action") != "skipped":
            print("bob: scheduled scan %s (%s)" % (r.get("action"), r.get("reason")), flush=True)
    except BaseException as e:      # never stop the server over the scheduler
        print("bob: scheduled-scan auto-install failed: %s" % e, flush=True)
    if done is not None:
        done.set()


def _note_watch(state, detail):
    """Report a watch that cannot run (off / unsupported) to Setup."""
    health = _health_module()
    if health is None:
        return
    try:
        health.note_service_watch({
            "com.bob.pending": {"ok": True, "state": state, "detail": detail},
            "com.bob.server": {"ok": True, "state": state, "detail": detail},
        })
    except BaseException:
        pass


def _service_watch_thread(reregistered=False, autoinstall=None):
    """The background job watch, on its own thread (the scheduler opt-out must
    not silence the server watch)."""
    schedule = sys.modules.get("bob.schedule")
    if schedule is None:                 # the standalone bundle has no scheduler
        return
    if config.env("SERVICE_WATCH") == "0":
        _note_watch("off", "service watch is off")
        return
    if sys.platform != "darwin":
        _note_watch("not supported", "service watch needs macOS")
        return
    try:
        refusal = schedule._svc_refusal(config.BIND_HOST or "127.0.0.1")
    except Exception:
        refusal = ""
    if refusal:
        _note_watch("not supported", refusal)
        return
    if autoinstall is not None:
        try:
            autoinstall.wait(60)
        except Exception:
            pass
    time.sleep(120)
    first = True
    while True:
        schedule = sys.modules.get("bob.schedule")
        if schedule is not None:
            try:
                schedule.watch_once(reregistered=reregistered if first else False)
            except BaseException as e:
                print("bob: service-watch failed: %s" % type(e).__name__, flush=True)
        first = False
        time.sleep(schedule.SERVICE_WATCH_INTERVAL if schedule is not None else 1800)


def _load_config_strict():
    """config.json as a dict, {} when the file does not exist. Unlike store._load_json (lenient:
    corrupt/non-dict -> default) this RAISES on an unreadable, unparseable or non-dict file, so
    the read-only gate can fail closed instead of silently reading "not read-only"."""
    try:
        with open(config.CONFIG_FILE) as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(d, dict):
        raise ValueError("config.json is not an object")
    return d


# Read-only (tunnel) mode: GET paths a remote caller may still reach. Exact allow-list -- anything
# else (incl. /api/file, /api/tunnel/reveal, /api/term/*, and any future route) is refused.
_RO_GET_ALLOW = frozenset((
    "/", "/api/list", "/api/list/page", "/api/session", "/api/lineage", "/api/narration", "/api/search", "/api/search/all", "/api/session_search", "/api/insights",
    "/api/diff", "/api/output", "/api/shell", "/api/agent", "/api/image", "/api/flags", "/api/tunnel",
    "/api/config", "/api/events", "/api/retention", "/api/help", "/api/help/state",
    "/api/plans", "/api/plan", "/api/artifacts", "/api/plans/counts",
    "/vendor/xterm.js", "/vendor/xterm.css", "/vendor/addon-fit.js", "/vendor/mermaid.min.js",
))
_RO_BODY = {"error": "read-only: this Bob dashboard is shared view-only", "readonly": True}
_IMAGE_READS = threading.BoundedSemaphore(2)


def _record_link_failure(code, kind, sid, view, resolver):
    """Best-effort server-side link-failure record (rule-6 data note).

    The server records two kinds of failure itself: an unknown page path
    (DL-ROUTE) and a bad ref on /api/diff or /api/file. The dedupe key is
    code|kind|view|resolver and holds no path, token or caller data, so junk
    URLs collapse into one counted entry. Never breaks the response: an invalid
    sid is retried as empty, and any store error is swallowed.
    """
    try:
        record_error(code, kind, sid, view, resolver)
    except Exception:
        try:
            record_error(code, kind, "", view, resolver)
        except Exception:
            pass


def _note_scope(sid, scope):
    if not isinstance(sid, str) or not sid or sid.startswith("scope:") or scope not in ("session", "repo", "global"):
        return None, ""
    try:
        detail = parse_any(sid)
        cwd = (detail.get("meta") or {}).get("cwd") or "" if detail else ""
    except Exception:
        cwd = ""
    if scope == "global":
        return "scope:global", cwd
    if scope == "repo":
        repo = main_repo_root(cwd)
        return ("scope:repo:" + repo, cwd) if repo else (None, cwd)
    return sid, cwd


def _note_expiry(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid expiry")
    day = datetime.date.fromisoformat(value)
    delta = (day - datetime.date.today()).days
    if not 0 <= delta <= 365:
        raise ValueError("expiry out of range")
    end = day + datetime.timedelta(days=1)
    return time.mktime((end.year, end.month, end.day, 0, 0, 0, -1, -1, -1)) - 0.000001


class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200, headers=None, etag=False):
        body = json.dumps(obj).encode()
        headers = dict(headers or {})
        if etag and code == 200 and self.command == 'GET':
            stable = {k: v for k, v in obj.items() if k != 'now'} if isinstance(obj, dict) else obj
            digest = hashlib.blake2b(json.dumps(stable, sort_keys=True).encode(), digest_size=12).hexdigest()
            tag = 'W/"%s"' % digest
            headers['ETag'] = tag
            headers.setdefault('X-Server-Now', str(obj.get('now', time.time()) if isinstance(obj, dict) else time.time()))
            if self.headers.get('If-None-Match') == tag:
                code, body = 304, b''
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")   # transcripts must not sit in a browser or proxy cache
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # client closed the connection (normal: a newer 2s poll superseded
            # this one, or the tab closed). Nothing to send; don't crash.
            pass

    def _send_html(self, body, page_hash=None, head_only=False):
        """The one HTML response shape (shell, login, deep-link error page)."""
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if page_hash:
                self.send_header("X-Page-Hash", page_hash)
                self.send_header("Server-Timing", 'pagehash;desc="%s"' % page_hash)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _serve_deeplink_error(self, code, status=404):
        """Unknown non-API path: a real 404 page carrying the registered code.

        The requested path is never reflected into the HTML (no XSS, no path
        disclosure); the code is the engineer's handle on the record. The hit is
        recorded server-side (GET only) with constant key fields, so every junk
        URL collapses into one counted entry.
        """
        if code == "DL-ROUTE" and self.command == "GET":
            _record_link_failure("DL-ROUTE", "route", "", "route", "route")
        body = error_page(code).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _deeplink_api_error(self, code, sid="", resolver=""):
        """A ref resolution failure: the code the client renders, no path/token.

        Also recorded server-side (any caller who can reach the route) with the
        resolver name only — never the ref or the resolved path.
        """
        if resolver:
            _record_link_failure(code, "file", sid, "session.detail", resolver)
        status = 400 if code == "DL-TOKEN" else 404
        return self._json({"error": CODES.get(code, "link error"),
                           "code": code, "id": sid}, status)

    def do_HEAD(self):
        p = urlparse(self.path)
        if p.path == "/api/image":
            return self.do_GET()
        if p.path == "/" or is_shell_path(self.path):
            if not self._authok():
                return self._send_html(login_page().encode(), head_only=True)
            ro = self._readonly()
            if ro and p.path not in _RO_GET_ALLOW and not is_shell_path(self.path):
                return self._json(_RO_BODY, 403)
            body, page_hash = _page_response()
            return self._send_html(body, page_hash, head_only=True)
        # HEAD mirrors GET for page-shaped paths: an unknown one is the same
        # 404 DL-ROUTE page (headers only), not a 405. /api/* and /vendor/* keep
        # the pre-existing 405.
        if not (p.path == "/api" or p.path.startswith("/api/")
                or p.path == "/vendor" or p.path.startswith("/vendor/")):
            if not self._authok():
                return self._send_html(login_page().encode(), head_only=True)
            self._serve_deeplink_error("DL-ROUTE", 404)
            return
        self.send_error(405)

    def _readonly(self):
        """Is THIS request subject to tunnel read-only mode? Never for a local caller; for any
        non-local one (proxy header OR non-loopback peer) it is config.resolve_tunnel_readonly
        over a STRICT config read. Fails closed: any error while deciding means read-only."""
        try:
            if _local_caller(self)[0]:
                return False
        except Exception:
            pass
        try:
            return bool(config.resolve_tunnel_readonly(_load_config_strict()))
        except Exception:
            return True

    def _cookie_token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "ai_auth":
                return v
        return ""

    def _cred(self):
        """Which credential THIS request is judged against. A request that demonstrably
        arrived through cloudflared (tunnel.via_tunnel()) is judged against the tunnel's own
        staged tunnel.cred(); everything else (loopback/LAN, unchanged) uses config.AUTH.
        A tunnel and BOB_AUTH are two DIFFERENT credentials on purpose — see config.py's
        "Tunnel management" comment."""
        if tunnel.via_tunnel(self.headers):
            return tunnel.cred()
        return config.AUTH

    def _tunnel_route_ok(self):
        """Gate for the two routes that can reveal tunnel credentials. With a credential in force
        for this request (BOB_AUTH, or the tunnel's own) nothing changes -- the login is the
        protection. With none, the DNS-rebinding + CSRF check applies: loopback Host, same Origin."""
        if self._cred():
            return True
        return is_loopback_host(self.headers.get("Host", "")) and origin_matches_host(self.headers)

    def _authok(self):
        """True if the request may proceed: no auth configured, a valid signed cookie, or valid HTTP
        Basic (so curl -u keeps working). No side effects — the caller renders the response."""
        cred = self._cred()
        if not cred:
            # A DIRECT request with no BOB_AUTH: unchanged "auth disabled" behaviour.
            # A TUNNEL request with no TUNNEL_USER/TUNNEL_PASS staged: the opposite -- refuse.
            # start()/autostart() already run ensure_creds() first so this shouldn't normally
            # be reachable, but a dashboard must never be silently open to the internet.
            return not tunnel.via_tunnel(self.headers)
        tok = self._cookie_token()
        if tok and _token_ok(tok, cred):
            return True
        got = self.headers.get("Authorization", "")
        if got.startswith("Basic "):
            try:
                dec = base64.b64decode(got[6:]).decode("utf-8", "replace")
            except Exception:
                dec = ""
            if hmac.compare_digest(dec, cred):   # constant-time — don't leak length/prefix via ==
                return True
        return False

    def _serve_login(self):
        body = login_page().encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _do_login(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or "{}")
        except (ValueError, TypeError):
            body = {}
        cred = self._cred()   # tunnel credential when arriving via cloudflared, else config.AUTH
        creds = (body.get("user") or "") + ":" + (body.get("pass") or "")
        if not cred or not hmac.compare_digest(creds, cred):
            return self._json({"ok": False}, 401)
        out = b'{"ok":true}'
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie",
                             "ai_auth=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (_make_token(cred), _COOKIE_TTL))
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        p = urlparse(self.path)
        if not self._authok():
            # HTML routes -> styled login page; API -> 401 (the SPA's polls carry the cookie once in)
            return self._json({"error": "auth required"}, 401) if p.path.startswith("/api") else self._serve_login()
        if p.path == "/api/thinking":
            ok, err = _owner_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
        ro = self._readonly()
        shell = is_shell_path(self.path)
        # Page-shaped non-API paths fall through to the same DL-ROUTE 404 page
        # for every caller (it reveals nothing); only /api/* and /vendor/* stay
        # behind the read-only allow-list.
        page_like = not (p.path == "/api" or p.path.startswith("/api/")
                         or p.path == "/vendor" or p.path.startswith("/vendor/"))
        if ro and p.path not in _RO_GET_ALLOW and not shell and not page_like:
            return self._json(_RO_BODY, 403)
        if p.path == "/" or shell:
            body, page_hash = _page_response()
            # The whole SPA is inlined here and rebuilt at each server start, so a
            # restart bakes a new page. no-store => every reload fetches the current
            # page. A real-path deep link gets the same bytes as "/".
            self._send_html(body, page_hash)
        elif p.path == "/api/prompts":
            self._json({"prompts": store.load_prompts()})
        elif p.path == "/api/list":
            global LAST_LIST_POLL
            LAST_LIST_POLL = time.time()
            # Liveness is one clock: /api/session already ships a `now` field (each
            # provider's parse() stamps time.time()) and the detail pane renders live/done
            # off it. /api/list has no per-item slot for that (it's a bare array, one entry
            # per session, no "endpoint-level" field) so the server's clock rides an HTTP
            # header instead of reshaping the body into {"sessions": [...], "now": ...} --
            # that would force every consumer (the SPA's fetch, every existing /api/list
            # test) to unwrap an object for a value that's about the RESPONSE, not any one
            # session. The sidebar reads this header and uses it for every now-s.mtime<LIVE
            # check, so it can never compute liveness from a different clock than the detail
            # pane does (see .claude/rules/conventions.md rule 5 -- server owns policy, client renders it).
            # X-Term-Count rides the same header-not-body trick, for the same reason -- see
            # _term_count()'s docstring above for why a header, and why it degrades to None/omitted.
            headers = {"X-Server-Now": str(time.time()), "X-Server-Started": _STARTED,
                       "X-Page-Hash": _page_response()[1]}
            # served live (read at request time), so a Config edit reaches every open page on its next list poll
            headers["X-Snapshot-TTL"] = str(config.SNAPSHOT_TTL_MIN)
            headers["X-Board-Initial"] = str(config.BOARD_INITIAL)
            headers["X-Board-Page"] = str(config.BOARD_PAGE)
            if ro:
                headers["X-Read-Only"] = "1"    # the SPA hides write controls; the 403s are the real gate
            else:
                tc = _term_count()
                if tc is not None:
                    headers["X-Term-Count"] = str(tc)
            ajh = agent_job_header()            # a background agent job (the alias proxy_cycle) the SPA may not have started
            if ajh:
                headers["X-Agent-Job"] = ajh
            rows = all_sessions(include_hidden=False)
            # The older feed exists only when Claude has transcripts past the
            # poll's 200-row window. The client starts at offset=0 of that
            # older set (not at the polled length, which is not a prefix of the
            # older order). A hidden-only tail can make one empty page; that is
            # harmless, so the header follows the raw file count.
            if (ClaudeProvider().available()
                    and last_fs_count() > DEFAULT_LIST_LIMIT):
                headers["X-List-More"] = "1"
            events = sys.modules.get('bob.events')
            if events is not None:
                events.remember(rows)
            self._json(rows, headers=headers, etag=True)
        elif p.path == "/api/list/page":
            # Paged board scroll: recent-first rows beyond /api/list's 200-row
            # poll window. `limit` is clamped to the server-owned BOARD_PAGE so a
            # caller cannot ask for an unbounded slice.
            qs = parse_qs(p.query, keep_blank_values=True)

            def _int_arg(name, default):
                try:
                    return int(qs.get(name, [default])[0])
                except (TypeError, ValueError):
                    return default

            offset = max(0, _int_arg("offset", 0))
            limit = _int_arg("limit", config.BOARD_PAGE)
            limit = max(1, min(config.BOARD_PAGE, limit))
            self._json(list_page(offset, limit))
        elif p.path == "/api/retention":
            result = claude_retention()
            health = _health_module()
            if health is not None:
                health.note_retention(result)
            self._json(result)
        elif p.path == "/api/health":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            health = _health_module()
            if health is None:
                return self._json({"error": "health checks are unavailable in this build"}, 404)
            self._json(health.checks())
        elif p.path == "/api/help":
            help_content = _help_module()
            if help_content is None:
                return self._json({"error": "Setup and Help is unavailable in this build"}, 404)
            self._json(help_content.manifest(local=_local_caller(self)[0]), etag=True)
        elif p.path == "/api/help/state":
            help_state = _help_state_module()
            if help_state is None:
                return self._json({"error": "Setup and Help is unavailable in this build"}, 404)
            state = help_state.state(_local_caller(self)[0], ro)
            _mask_explain_config(self, state["cfg"])
            self._json(state)
        elif p.path == "/api/flags":
            self._json(load_flags(), etag=True)
        elif p.path in ("/api/pending", "/api/pending/item"):
            # worktree paths / diffs: this machine only (never in _RO_GET_ALLOW; tunnel callers are refused here too)
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if p.path == "/api/pending":
                return self._json(load_report())
            d = item_detail(parse_qs(p.query).get("id", [""])[0])
            self._json(d if d is not None else {"error": "unknown item"}, 200 if d is not None else 404)
        elif p.path == "/api/agents":
            # agent CLI versions / session paths: this machine only (never in _RO_GET_ALLOW)
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            result = agent_status()
            health = _health_module()
            if health is not None:
                health.note_agent_status(result)
            return self._json(result)
        elif p.path in ("/api/update", "/api/scheduler", "/api/service"):
            # checkout path / git state / scheduler + service jobs: this machine only (never in _RO_GET_ALLOW)
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if p.path == "/api/service":
                return self._json(_svc_body(self.server.server_address[1]))
            return self._json(_update_body(update_status()) if p.path == "/api/update" else _sched_body())
        elif p.path == "/api/claude/auth":
            # the machine's Claude Code login state: this machine only (never in _RO_GET_ALLOW)
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            st = claude_auth_status(fresh=parse_qs(p.query).get("fresh") == ["1"])
            # belt: whitelist the non-identifying keys, so email/org/ids can never reach the wire
            body = {k: st.get(k) for k in _CLAUDE_AUTH_KEYS if k in st}
            body["last_login"] = load_last_login()      # when the last Config login ended + how (never an identity)
            return self._json(body)
        elif p.path == "/api/models":
            # Model picker catalog (wrapper paths and the model ids this machine can launch): same-site, never in
            # _RO_GET_ALLOW. The wrapper scan runs on a background thread -- this returns the last result.
            if not _same_site(self):
                return self._json({"error": "refused: cross-site request%s" % _NOT_LOCAL}, 403)
            models = sys.modules.get("bob.models")        # loaded by the terminal-tier loader; absent from the bundle
            if models is None:
                return self._json({"error": "the model picker is not part of this build"}, 404)
            return self._json(models.api_models(parse_qs(p.query).get("refresh") == ["1"]))
        elif p.path in _USAGE_GET:
            # Config -> Usage / Server: this machine only AND same-site (a cross-site <img> must not be able to
            # trigger a `claude -p /usage` run or an openrouter.ai fetch); never in _RO_GET_ALLOW.
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if not _same_site(self):
                return self._json({"error": "refused: cross-site request%s" % _NOT_LOCAL}, 403)
            qs = parse_qs(p.query)
            fresh = qs.get("fresh") == ["1"]
            if p.path == "/api/usage/claude":
                return self._json(claude_usage(fresh))
            if p.path == "/api/usage/openrouter":
                return self._json(openrouter_peek() if qs.get("peek") == ["1"] else openrouter_usage(fresh))
            if p.path == "/api/models/openrouter":
                return self._json(openrouter_models(fresh))
            if p.path == "/api/models/sources":
                models = sys.modules.get("bob.models")   # absent from the bundle, like GET /api/models
                if models is None:
                    return self._json({"error": "the model picker is not part of this build"}, 404)
                return self._json(models.model_sources(fresh))
            if p.path == "/api/models/proxy-check":
                models = sys.modules.get("bob.models")
                if models is None:
                    return self._json({"error": "the model picker is not part of this build"}, 404)
                wrapper = (qs.get("wrapper") or [""])[0]
                try:
                    body = models.proxy_check_status(wrapper)
                except models.ModelError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json(body)
            if p.path == "/api/usage/auggie":
                return self._json(auggie_usage())
            return self._json(auggie_auth_status(fresh))
        elif p.path == "/api/config":
            # The Config dialog's live read: every config.json-overridable setting's current
            # effective value (config.json > env > default -- see config.py's big module
            # comment), whether config.json currently overrides it, and whether it needs a
            # restart to apply. Read live, no caching -- this is a small dict, not a hot
            # path. config.py holds no filesystem access of its own (see its module
            # comment); this route loads config.json via the SAME store._load_json already
            # imported for flags/titles/pins/notes, then applies it (so the plain
            # LIVE_WINDOW/TERM_RENDERER/MAX_TERMS/TERMINAL globals reflect a hand-edited
            # config.json too, not just a browser-made change) before reporting it.
            overrides = _load_json(config.CONFIG_FILE, {})
            config.apply_overrides(overrides)
            snap = config.snapshot(overrides)
            if self._readonly() or not _local_caller(self)[0]:
                snap["NOTIFY_CMD"]["value"] = []
            _mask_explain_config(self, snap)
            # AUTH_SET: the Server tab's "Auth" row (readonlyField in ext_cr_dialogs.js)
            # reads this to show honestly whether BOB_AUTH is currently configured --
            # never the value itself, same "set"/"not set" contract that row has always had.
            snap["AUTH_SET"] = bool(config.AUTH)
            snap["OPENROUTER_CONFIGURED"] = openrouter_configured()   # server-owned: the Config dialog never re-derives it
            snap["OPENROUTER_ENABLED"] = openrouter_enabled()         # no key saved: Models tab + OpenRouter gateway hidden
            self._json(snap)
        elif p.path == "/api/tunnel":
            # Config dialog's Tunnel section, default read: URL (not sensitive) plus only
            # WHETHER a user/password are staged -- never the raw values -- merged with the
            # LIVE child-process status (on/pid/started/expires/error/cloudflared/
            # autostarted) from tunnel.py. Never leaks a raw credential: tunnel.status() has
            # no such key either. See config.py's "Tunnel management" section and
            # tunnel.py's module docstring for the full design rationale.
            overrides = _load_json(config.CONFIG_FILE, {})
            d = {**config.tunnel_public(overrides), **tunnel.status()}
            try:   # same strict, fail-closed read the gate uses -- a corrupt config.json must not report false
                d["readonly"] = config.resolve_tunnel_readonly(_load_config_strict())
            except Exception:
                d["readonly"] = True
            self._json(d)
        elif p.path == "/api/tunnel/reveal":
            # The ONE route allowed to return the raw tunnel credential -- reached only by
            # the dialog's explicit "Show" action, already gated by the same _authok() check
            # every other route in do_GET goes through (see the top of this method) -- an
            # unauthenticated caller never reaches this line at all.
            if not self._tunnel_route_ok():
                return self._json({"error": "refused: not a same-origin loopback request"}, 403)
            overrides = _load_json(config.CONFIG_FILE, {})
            self._json(config.tunnel_reveal(overrides))
        elif p.path == "/api/insights":
            qs = parse_qs(p.query, keep_blank_values=True)
            try:
                days = int(qs.get('days', ['7'])[0])
                tz = int(qs.get('tz', ['0'])[0])
                result = insights.build(days, tz, day=qs.get('day', [None])[0])
            except (ValueError, OverflowError):
                return self._json({'error': 'days must be 1..90 and tz must be -840..840 minutes'}, 400)
            self._json(result)
        elif p.path == "/api/search":
            query = parse_qs(p.query).get("q", [""])[0]
            hits, report = search_shared(query)
            if report is None:
                self._json(hits, headers={'X-Search-Index': 'scan:unavailable'})
            else:
                index_status = ('used:hybrid' if report.get('hybrid') else 'used') if report['used'] and not report['scan'] else 'scan:incomplete'
                headers = {'X-Search-Index': index_status}
                if report['truncated']:
                    headers['X-Search-Truncated'] = '1'
                self._json(hits, headers=headers)
        elif p.path == "/api/search/all":
            # One typed results page over sessions, plans, artifacts and prompts.
            # Sessions go through search_shared so the single-flight/tindex report
            # is the same one /api/search would have produced; the report rides
            # X-Search-Index / X-Search-Truncated. The body's `truncated` is the
            # paging flag (more hits after this page), not the index state.
            qs = parse_qs(p.query, keep_blank_values=True)
            query = qs.get("q", [""])[0]
            typ = qs.get("type", [""])[0]
            try:
                offset = max(0, int(qs.get("offset", ["0"])[0]))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = max(0, int(qs.get("limit", ["50"])[0]))
            except (TypeError, ValueError):
                limit = 50
            # One computed search per query: the registry memoizes the ranked
            # list, so `type`/`offset`/`limit` are applied after the scan.
            # Read-only callers never see prompt names/bodies (the /api/prompts
            # route is not in _RO_GET_ALLOW either).
            limit = max(1, min(200, limit))
            result, report = _search_everything(query, typ, offset, limit,
                                                include_prompts=not ro)
            if report is None:
                headers = {"X-Search-Index": "scan:unavailable"}
            else:
                index_status = ('used:hybrid' if report.get('hybrid') else 'used') if report['used'] and not report['scan'] else 'scan:incomplete'
                headers = {"X-Search-Index": index_status}
                if report.get("truncated"):
                    headers["X-Search-Truncated"] = "1"
            self._json(result, headers=headers)
        elif p.path == "/api/image":
            if not _IMAGE_READS.acquire(blocking=False):
                return self._json({"error": "image service busy"}, 503)
            try:
                qs = parse_qs(p.query)
                result = drill(qs.get("id", [""])[0], "image", qs.get("ref", [""])[0])
                if result is None:
                    return self._json({"error": "image not found"}, 404)
                if result.get("status") == 415:
                    return self._json({"error": "unsupported image type"}, 415)
                body = result["data"]
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", result["media"])
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Disposition", "inline")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            finally:
                _IMAGE_READS.release()
        elif p.path == "/api/diff":
            qs = parse_qs(p.query)
            sid = qs.get("id", [""])[0]
            ref = qs.get("ref", [""])[0]
            # No filesystem path is accepted in a URL any more: the only
            # selector is the session-salted opaque ref.
            fp, err = resolve_ref(sid, "file", ref)
            if err:
                return self._deeplink_api_error(err, sid, "diff")
            ops = drill(sid, "diff", fp, full=_owner_caller(self)[0])          # provider seam, not one source's lookup
            if ops is None:
                self._json({"error": "session not found", "id": sid}, 404)
                return
            self._json({"file": fp, "ops": ops})
        elif p.path == "/api/file":
            # ponytail: local single-user tool — reads the file at the given path
            # (paths come from the session's own edits) with a size cap.
            if not self._tunnel_route_ok():   # DNS-rebinding page: config.json may hold a typed key
                return self._json({"error": "refused: Host is not loopback or cross-origin", "content": ""}, 403)
            qs = parse_qs(p.query)
            sid = qs.get("id", [""])[0]
            ref = qs.get("ref", [""])[0]
            # Same contract as /api/diff: no raw path parameter exists.
            fp, err = resolve_ref(sid, "file", ref)
            if err:
                return self._deeplink_api_error(err, sid, "file")
            try:
                if not fp or not os.path.isfile(fp):
                    self._json({"error": "not found", "content": ""}, 404)
                elif _is_config_file(fp):
                    self._json({"error": "refused: config.json holds credentials", "content": ""}, 403)
                elif os.path.getsize(fp) > 500_000:
                    self._json({"error": "file too large to render", "content": ""})
                else:
                    with open(fp, encoding="utf-8", errors="replace") as fh:
                        self._json({"path": fp, "content": fh.read()})
            except OSError as e:
                self._json({"error": str(e), "content": ""}, 500)
        elif p.path == "/api/output":
            qs = parse_qs(p.query)
            sid, cid = qs.get("id", [""])[0], qs.get("cmd", [""])[0]
            d = drill(sid, "output", cid, full=_owner_caller(self)[0])
            if d is None:
                self._json({"error": "session not found", "id": sid}, 404)
                return
            self._json(d)
        elif p.path == "/api/shell":
            qs = parse_qs(p.query)
            sid, shid = qs.get("id", [""])[0], qs.get("shell", [""])[0]
            d = drill(sid, "shell", shid)
            if d is None:
                self._json({"error": "session not found", "id": sid}, 404)
                return
            self._json(d)
        elif p.path == "/api/agent":
            qs = parse_qs(p.query)
            sid, aid = qs.get("id", [""])[0], qs.get("agent", [""])[0]
            full = _owner_caller(self)[0] and qs.get("full", [""])[0] == "1"
            d = drill(sid, "agent", aid, full=full, start=qs.get("from", ["0"])[0],
                      at=qs.get("at", [""])[0])
            if d is None:
                self._json({"error": "session not found", "id": sid}, 404)
                return
            self._json(d)
        elif p.path == "/api/session/wrapper":
            if not _same_site(self):
                return self._json({"error": "cross-site request"}, 403)
            sid = parse_qs(p.query).get("id", [""])[0]
            try:
                models = sys.modules.get("bob.models")
                if models is None:
                    return self._json({"wrapper": None, "recreate": "", "choices": []})
                provider = provider_for(sid)
                rt = claude_provider.resume_target(sid)
                target = rt.get("sid") or sid
                w = models.wrapper_for(target) if provider and provider.prefix == "" else None
                choices = [models.plain_entry()] + models.discover()
                if rt.get("action") == "attach":
                    mk, mn = "", "This session is running in a background job"
                else:
                    mk, mn = models.repick_kind(w)
                self._json({"wrapper": models.public_wrapper(w), "recreate": (w or {}).get("recreate", ""),
                            "silent_gateway": bool((w or {}).get("silent_gateway")),
                            "record": models.session_mix(target),
                            "models_kind": mk, "models_note": mn,
                            **(models.resume_defaults(w, target) if rt.get("action") != "attach"
                               else {"default_blocked": {}, "defaults_pending": False}),
                            "choices": [{k: e.get(k, "") for k in ("path", "name", "kind", "label")} for e in choices]})
            except Exception as e:
                traceback.print_exc()
                self._json({"error": str(e)}, 500)
        elif p.path == "/api/lineage":
            sid = parse_qs(p.query).get("id", [""])[0]
            try:
                data = lineage(sid)
            except Exception:
                traceback.print_exc()
                return self._json({"error": "Could not load lineage"}, 500)
            return self._json(data if data else {"error": "session not found", "id": sid},
                              200 if data else 404, etag=True)
        elif p.path == "/api/session":
            sid = parse_qs(p.query).get("id", [""])[0]
            try:
                data = parse_any(sid)          # routes to the owning provider
            except Exception as e:
                # A malformed session must not crash the handler: an unhandled
                # exception closes the socket with no response, which a tunnel
                # (cloudflared) reports to the browser as 502 on every 2s poll.
                # Degrade to a clean JSON 500; keep the trace in the server log.
                traceback.print_exc()
                self._json({"error": str(e)}, 500)
                return
            if data:
                data = dict(data) if _owner_caller(self)[0] else remote_detail(data)
                # narration is unbounded; ship only the newest page here (the 2s
                # poll's payload) — older entries come from /api/narration on scroll.
                full = data.get("narrative") or []
                data["narrative_total"] = len(full)
                data["narrative"] = full[:NARR_PAGE]
            self._json(data if data else {"error": "session not found", "id": sid},
                       200 if data else 404, etag=True)
        elif p.path == "/api/narration":
            # paginated tail of a session's narration (newest-first). Lets the
            # client load older entries on demand without capping history.
            qs = parse_qs(p.query)
            sid = qs.get("id", [""])[0]
            try:
                off = max(0, int(qs.get("offset", ["0"])[0]))
                lim = min(200, max(1, int(qs.get("limit", [str(NARR_PAGE)])[0])))
            except ValueError:
                off, lim = 0, NARR_PAGE
            try:
                data = parse_any(sid)
            except Exception as e:
                traceback.print_exc()
                self._json({"error": str(e)}, 500)
                return
            if not data:
                self._json({"error": "session not found", "id": sid}, 404)
                return
            if not _owner_caller(self)[0]:
                data = remote_detail(data)
            full = data.get("narrative") or []
            self._json({"items": full[off:off + lim], "total": len(full), "offset": off})
        elif p.path == "/api/session_search":
            qs = parse_qs(p.query)
            sid, q = qs.get("id", [""])[0], qs.get("q", [""])[0]
            local = _owner_caller(self)[0]
            try:
                if local and qs.get("deep", [""])[0] == "1":
                    self._json(scan_session(sid, q, qs.get("cursor", [""])[0]))
                else:
                    self._json(search_session(sid, q, local=local))
            except SearchQueryError as e:
                self._json({"error": str(e)}, 400 if local else 500)
            except Exception as e:
                traceback.print_exc()
                self._json({"error": "Couldn't search this session" if local else str(e)}, 500)
        elif p.path == "/api/thinking":
            qs = parse_qs(p.query)
            sid, ref, key = (qs.get(k, [""])[0] for k in ("id", "ref", "key"))
            if len(ref) > 256 or not THINKING_REF_RE.fullmatch(ref) or not key:
                return self._json({"error": "Invalid thinking reference"}, 400)
            result = drill(sid, "thinking", (ref, key), full=True)
            if result is None:
                return self._json({"error": "That thinking block is no longer in this session's log."}, 404)
            self._json(result)
        elif p.path == "/api/deeplink-errors":
            # Local only, and never in _RO_GET_ALLOW: a tunnel/read-only or
            # proxied caller must not read the engineer's link-failure log.
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            self._json(list_errors())
        elif p.path in EXTRA_GET:
            EXTRA_GET[p.path](self, p)
        elif p.path == "/api" or p.path.startswith("/api/") \
                or p.path == "/vendor" or p.path.startswith("/vendor/"):
            # API and vendored assets keep the plain 404; only page-shaped paths
            # get the DL-ROUTE error page.
            self.send_error(404)
        else:
            self._serve_deeplink_error("DL-ROUTE", 404)

    def do_POST(self):
        p = urlparse(self.path)
        if not origin_matches_host(self.headers):      # CSRF, every POST incl. /login; absent Origin (CLI) passes
            return self._json({"error": "refused: cross-origin request"}, 403)
        if p.path == "/login":          # the only route reachable while unauthenticated
            return self._do_login()
        if not self._authok():
            return self._json({"error": "auth required"}, 401)
        if self._readonly():            # deny-all, before the body is even parsed
            return self._json(_RO_BODY, 403)
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or "{}")
        except (ValueError, TypeError):
            self._json({"error": "bad body"}, 400)
            return
        if p.path == "/api/deeplink-error":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if not isinstance(body, dict):
                return self._json({"error": "bad body: expected a JSON object"}, 400)
            try:
                rec = record_error(body.get("code"), body.get("kind"), body.get("sid"),
                                   body.get("view"), body.get("resolver"))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            return self._json({"ok": True, "record": rec})
        if p.path == "/api/deeplink-errors/clear":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            return self._json(clear_errors())
        if p.path == "/api/seen":
            if not isinstance(body, dict) or not isinstance(body.get("session"), str) or not body["session"] or len(body["session"]) > 300 or not isinstance(body.get("read"), bool):
                return self._json({"error": "session and boolean read required"}, 400)
            sid = body["session"]
            if body["read"]:
                store.mark_seen(sid)
            else:
                store.mark_unread(sid)
            return self._json({"ok": True})
        if p.path == "/api/title":
            sid, t = body.get("session", ""), _sanitize_rename_text(body.get("title") or "")  # stored == what Claude gets
            titles = load_titles()
            synced = False
            if t:
                titles[sid] = t[:120]
                _save_json(config.TITLES_FILE, titles)
                synced = _sync_title_to_claude(sid, titles[sid])
                if synced:
                    save_title_sync(sid, titles[sid])
            else:
                titles.pop(sid, None)  # empty = clear override, fall back to auto
                _save_json(config.TITLES_FILE, titles)
                sync = load_title_sync()
                if sid in sync:
                    sync.pop(sid, None)
                    _save_json(config.TITLE_SYNC_FILE, sync)
            self._json({"ok": True, "synced": synced})
            return
        if p.path in ("/api/update/fetch", "/api/update/apply", "/api/scheduler", "/api/service"):
            # acts on the checkout / OS scheduler: this machine only; takes no value that reaches git or a shell
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if p.path == "/api/update/fetch":
                return self._json(_update_body(update_fetch()))
            if p.path == "/api/service":
                act = body.get("action")
                if act not in ("install", "reinstall", "uninstall"):
                    return self._json({"error": "action must be install, reinstall or uninstall"}, 400)
                if act == "uninstall":
                    rc = svc_uninstall()
                else:   # reinstall keeps the installed PORT/HOST; install uses what this server was asked for
                    port, host = (svc_baked() if act == "reinstall" else None) or (config.BIND_PORT, config.BIND_HOST)
                    rc = svc_install(port, host)
                if rc != 3:
                    return self._json(_svc_body(self.server.server_address[1], rc))
                try:
                    self._json({"deferred": act, "self": True}, 202)
                finally:           # the 202 is flushed before launchd SIGTERMs this process
                    svc_spawn_deferred(act != "uninstall")
                return
            if p.path == "/api/scheduler":
                act = body.get("action")
                if act not in ("install", "uninstall"):
                    return self._json({"error": "action must be install or uninstall"}, 400)
                rc = sched_install() if act == "install" else sched_uninstall()
                return self._json(_sched_body(rc))
            code, out = update_apply(body.get("confirm_terminals") is True)
            if code == 409 and out.get("needs_confirm"):
                out = _update_body(out)
            try:
                self._json(out, code)
            finally:               # a failed write must not strand the held apply + pending locks
                if code == 202:    # response is flushed; the locks stay held for the restart
                    start_restart(self.server.server_address[1])
            return
        if p.path == "/api/pending/run":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            run_async("dry-run")        # list-only, off the request thread; False = a scan is already running
            return self._json({"running": True}, 202)
        if p.path == "/api/session/mcp-reload":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if not isinstance(body, dict):
                return self._json({"error": "bad body: expected a JSON object"}, 400)
            code, out = mcp_reload_start(body.get("session"), body.get("confirm"))
            return self._json(out, code)
        if p.path == "/api/agents/run":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if not isinstance(body, dict):                # do_POST accepts any JSON value
                return self._json({"error": "bad body: expected a JSON object"}, 400)
            agent, action, confirm = body.get("agent"), body.get("action"), body.get("confirm")
            if (action == "upgrade" and confirm is None and isinstance(agent, str)
                    and not agent_job_running() and not _APPLY.locked()):   # busy -> agent_start's 409, never a stale preview
                plan = agent_plan_upgrade(agent)          # None for an unknown agent -> falls to agent_start's 400
                if plan is not None:
                    return self._json(plan, 409)
            code, out = agent_start(agent, action, confirm)
            return self._json(out, code)
        if p.path == "/api/terminals/resume-all":
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            if not isinstance(body, dict):
                return self._json({"error": "bad body: expected a JSON object"}, 400)
            code, out = (agent_plan_resume_all() if body.get("confirm") is None
                         else agent_start_resume_all(body.get("confirm")))
            return self._json(out, code)
        if p.path == "/api/models/wrapper":
            # Config -> Models buttons (sync aliases, create/recreate a wrapper, install LiteLLM): this machine only,
            # never on a launch/poll/page load; the body picks one action from a fixed set and never supplies argv.
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            models = sys.modules.get("bob.models")        # absent from the bundle, like GET /api/models
            if models is None:
                return self._json({"error": "the model picker is not part of this build"}, 404)
            code, out = models.api_wrapper_action(body)
            return self._json(out, code)
        if p.path == "/api/models/upgrades":
            # Config -> Models' auto-apply banner: revert one applied heal/upgrade or dismiss the banner.
            # This machine only, never a poll/page load; the body names only an action and an upgrade id.
            ok, err = _local_caller(self)
            if not ok:
                return self._json({"error": err}, 403)
            models = sys.modules.get("bob.models")        # absent from the bundle, like GET /api/models
            if models is None:
                return self._json({"error": "the model picker is not part of this build"}, 404)
            code, out = models.api_upgrade_action(body)
            return self._json(out, code)
        if p.path == "/api/session/models":
            # Resume dialog's Models section: save role picks onto the session's record, then the ordinary resume
            # path re-applies them. Same gate as /api/term/pty (resume works from a phone/tablet over the tunnel
            # with auth); the body names only a session, a scanned wrapper and role ids.
            tg = sys.modules.get("bob.term_gate")
            m = sys.modules.get("bob.models")
            if tg is None or m is None:
                return self._json({"error": "the model picker is not part of this build"}, 404)
            if not tg.guard(self):
                return
            code, out = m.api_session_models(body)
            return self._json(out, code)
        if p.path == "/api/config":
            # Writes a runtime setting into config.json (see config.py's big module comment
            # for the precedence/liveness contract). ALLOWLIST-ONLY: `key` must be a member of
            # config.EDITABLE (BOB_AUTH is deliberately never in it -- writing a password
            # typed into a web form into a plaintext file on a server that may be tunneled is a
            # real security regression, not a convenience; that row stays "set"/"not set" only,
            # same as before this feature). Every accepted key is additionally type/range
            # checked by config.VALIDATORS before anything touches disk -- a bad value is
            # rejected with 400 and never reaches config.json.
            key = body.get("key")
            if isinstance(key, str) and key in config.SECRET_EDITABLE:
                # Typed-in secret (see config.py's OPENROUTER_API_KEY exception): local callers only, never
                # echoed, never in EDITABLE/GET /api/config. The temp file is 0600 before it holds the key.
                ok, err = _local_caller(self)
                if not ok:
                    return self._json({"error": err}, 403)
                ok, v = config.SECRET_VALIDATORS[key](body.get("value"))
                if not ok:
                    return self._json({"error": "invalid value for %s" % key}, 400)   # never echoes the value
                overrides = _load_json(config.CONFIG_FILE, {})
                if v:
                    overrides[key] = v
                else:
                    overrides.pop(key, None)
                _save_json(config.CONFIG_FILE, overrides, mode=0o600)
                try:
                    os.chmod(config.CONFIG_FILE, 0o600)
                except OSError:
                    pass
                usage_invalidate("openrouter")
                restarting, restart_error = [], ""
                models = sys.modules.get("bob.models")       # absent from the bundle
                if models is not None:
                    models.stamp_key_change()                      # a proxy started before now holds the old key
                    if v and body.get("restart_proxies") is True:  # the SPA sends it only after its confirm popup
                        try:
                            restarting = models.restart_running_proxies()
                        except models.ModelError as e:
                            restart_error = str(e)                 # say so: the popup promised a restart
                return self._json({"ok": True, "key": key, "set": bool(v), "file": config.CONFIG_FILE,   # path, never the value
                                   "restarting": restarting, "restart_error": restart_error})
            if not isinstance(key, str) or key not in config.EDITABLE:
                self._json({"error": "unknown config key", "key": key}, 400)
                return
            if key in config.EXPLAIN_KEYS and not _owner_caller(self)[0]:
                return self._json({"error": "The Explain model can only be changed from this machine"}, 403)
            if key in config.LOCAL_ONLY_KEYS and not _local_caller(self)[0]:
                if key in config.LOCAL_ONLY_KEYS - {"BYPASS_PERMISSIONS", "EXTERNAL_TERMINAL"}:
                    msg = "notify settings can only be changed from this machine"
                else:
                    label = "bypass permissions" if key == "BYPASS_PERMISSIONS" else "external terminal launch"
                    msg = label + " can only be changed from this machine"
                return self._json({"error": msg}, 403)
            if "value" not in body:
                self._json({"error": "value required"}, 400)
                return
            validator = config.VALIDATORS[key]
            ok, coerced = validator(body.get("value"))
            if not ok:
                self._json({"error": "invalid value for %s" % key}, 400)
                return
            if key == "MIX_ROLES":                      # server owns policy: a blocked, removed or unroutable id is refused
                m = sys.modules.get("bob.models")
                bad = m.role_save_refusals(coerced) if m is not None else []
                if bad:
                    self._json({"error": "%s = %s: %s" % (m.role_label(bad[0][0]), bad[0][1], bad[0][2])}, 400)
                    return
            # config.py holds no filesystem access of its own (see its module comment) --
            # read-modify-write config.json right here, the SAME shape as every other
            # app-owned write in this handler (load, mutate, _save_json), then apply the
            # new value immediately so it's live in this process before the response goes
            # out (config.apply_overrides repoints the plain LIVE_WINDOW/TERM_RENDERER/
            # MAX_TERMS/TERMINAL globals and refreshes the TERM_APP/TERM_ALLOW os.environ
            # mirror -- see that function's docstring).
            if key == "PENDING_CLEAN" and coerced == "safe":
                ok, err = _local_caller(self)
                if not ok:
                    return self._json({"error": "safe delete can only be enabled from this machine"}, 403)
            if "expect" in body:
                # Compare-and-set: Setup and Help sends the value it previewed, so an
                # Undo in one tab cannot overwrite a change made in another tab. The
                # compare and the write share one flock (store._update_json), so two
                # concurrent tabs cannot both pass the compare.
                ok_exp, expected = validator(body.get("expect"))
                if not ok_exp:
                    return self._json({"error": "invalid expected value for %s" % key}, 400)
                outcome = {}

                def _cas(overrides):
                    config.apply_overrides(overrides)
                    current = config.get(key, overrides)
                    if current != expected:
                        outcome["current"] = current
                        return False
                    overrides[key] = coerced
                    outcome["overrides"] = overrides
                    return True

                _update_json(config.CONFIG_FILE, _cas)
                if "overrides" not in outcome:
                    current = outcome.get("current")
                    if key == "NOTIFY_CMD" and (self._readonly() or not _local_caller(self)[0]):
                        current = []
                    return self._json({"error": "changed", "key": key, "current": current}, 409)
                config.apply_overrides(outcome["overrides"])
                self._json({"ok": True, "key": key,
                            "value": config.get(key, outcome["overrides"]),
                            "restart": key in config.RESTART_REQUIRED})
                return
            overrides = _load_json(config.CONFIG_FILE, {})
            overrides[key] = coerced
            _save_json(config.CONFIG_FILE, overrides)
            config.apply_overrides(overrides)
            self._json({"ok": True, "key": key, "value": config.get(key, overrides),
                        "restart": key in config.RESTART_REQUIRED})
            return
        if p.path == "/api/tunnel":
            # Writes one Tunnel-section field into config.json. ALLOWLIST-ONLY, same shape
            # as POST /api/config above but a SEPARATE allowlist (config.TUNNEL_EDITABLE,
            # never config.EDITABLE) -- TUNNEL_USER/TUNNEL_PASS can hold a live credential,
            # so they get their own gate rather than folding into the general config route.
            key = body.get("key")
            if not isinstance(key, str) or key not in config.TUNNEL_EDITABLE:
                self._json({"error": "unknown tunnel key", "key": key}, 400)
                return
            if "value" not in body:
                self._json({"error": "value required"}, 400)
                return
            validator = config.TUNNEL_VALIDATORS[key]
            ok, coerced = validator(body.get("value"))
            if not ok:
                self._json({"error": "invalid value for %s" % key}, 400)
                return
            overrides = _load_json(config.CONFIG_FILE, {})
            overrides[key] = coerced
            _save_json(config.CONFIG_FILE, overrides)
            # config.json can now hold a credential (TUNNEL_USER/TUNNEL_PASS) -- lock it to
            # owner-only read/write the moment that becomes true. Applied unconditionally on
            # every write through this route, not just USER/PASS ones, so a URL-only edit
            # re-asserts the same tight mode instead of silently leaving it at whatever a
            # PREVIOUS credential write set (a mode can only be tightened here, never loosened
            # by this route). Best-effort: a chmod failure must not lose the write itself.
            try:
                os.chmod(config.CONFIG_FILE, 0o600)
            except OSError:
                pass
            # Never echo the credential back in the response -- only TUNNEL_URL (not
            # sensitive) is safe to confirm this way; USER/PASS get "ok": true and nothing
            # else (the client already knows what it just sent).
            resp = {"ok": True, "key": key, "restart": key in ("TUNNEL_USER", "TUNNEL_PASS")}
            if key == "TUNNEL_URL":
                resp["value"] = coerced
            elif key == "TUNNEL_READONLY":
                # the EFFECTIVE value (the env floor may override what was just saved) + a lock flag
                resp["value"] = config.resolve_tunnel_readonly(overrides)
                resp["locked"] = config.tunnel_readonly_env()
            self._json(resp)
            return
        if p.path == "/api/tunnel/ctl":
            # Runtime tunnel switch (the Config dialog's Tunnel toggle/rotate buttons):
            # start/stop/rotate a cloudflared quick tunnel from THIS already-running
            # process, no restart needed. See bob/tunnel.py's module docstring for the
            # child-process lifecycle. Reports the SAME merged shape GET /api/tunnel does
            # (config.tunnel_public() + tunnel.status()) so the dialog can render off either
            # response uniformly, plus -- ONLY when a credential was just (re)generated --
            # the one-time user/pass/share_url the browser could otherwise never learn.
            if not self._tunnel_route_ok():
                return self._json({"error": "refused: not a same-origin loopback request"}, 403)
            action = body.get("action")
            if action not in ("start", "stop", "rotate", "rotate_creds"):
                self._json({"error": "unknown action"}, 400)
                return
            port = self.server.server_address[1]   # the port THIS server actually bound
            generated = False
            gen_user = gen_pass = None
            if action == "start":
                gen_user, gen_pass, generated = tunnel.ensure_creds()
                tunnel.start(port, config.BIND_HOST)
            elif action == "stop":
                tunnel.stop()
            elif action == "rotate":
                # Same generated-creds disclosure as "start": rotate() calls ensure_creds()
                # internally too, but that call is invisible to this route -- without calling
                # it here as well, a rotate that happened to be the FIRST thing to ever mint
                # creds would silently hide the one-time user/pass from the browser.
                gen_user, gen_pass, generated = tunnel.ensure_creds()
                tunnel.rotate(port, config.BIND_HOST)
            elif action == "rotate_creds":
                gen_user, gen_pass = tunnel.rotate_creds()
                generated = True
            overrides = _load_json(config.CONFIG_FILE, {})
            resp = {**config.tunnel_public(overrides), **tunnel.status()}
            if generated:
                resp["user"] = gen_user
                resp["pass"] = gen_pass
                resp["share_url"] = config.share_url(resp["url"], gen_user, gen_pass)
                resp["generated"] = True
            self._json(resp)
            return
        if p.path == "/api/pin":
            sid = body.get("session", "")
            pins = load_pins()
            if body.get("pinned") and sid and sid not in pins:
                pins.append(sid)
            elif not body.get("pinned") and sid in pins:
                pins.remove(sid)
            _save_json(config.PINS_FILE, pins)
            self._json({"ok": True})
            return
        if p.path == "/api/hide":
            # Remove from dashboard: app-owned hidden.json only, never a session log (rule 6).
            sid = body.get("session")
            if not isinstance(sid, str) or not sid or len(sid) > 512:
                return self._json({"error": "session required"}, 400)
            set_hidden(sid, bool(body.get("hidden")))
            self._json({"ok": True})
            return
        if p.path == "/api/model-keep":
            # "Keep current" for the model-update nudge (registry.parse_any()'s
            # meta.model_update) -- the user dismissed the offer to switch session `id`
            # to the newer `model` id. Recorded against that exact newer id (not just a
            # bool), so an EVEN NEWER model that lands later still nudges -- see
            # store.save_model_keep.
            sid = body.get("id")
            mid = body.get("model")
            if not isinstance(sid, str) or not sid or not isinstance(mid, str) or not mid:
                self._json({"error": "session and model required"}, 400)
                return
            save_model_keep(sid, mid)
            self._json({"ok": True})
            return
        flags = load_flags()
        if p.path == "/api/flags":
            note = (body.get("note") or "").strip()
            if not note:
                self._json({"error": "empty note"}, 400)
                return
            flag = {
                "id": int(time.time() * 1000),
                "session": body.get("session", ""),
                "project": body.get("project", ""),
                "note": note[:1000],
                "context": (body.get("context") or "")[:500],
                "ts": time.time(),
                "resolved": False,
            }
            flags.append(flag)
            save_flags(flags)
            self._json(flag, 201)
        elif p.path == "/api/flags/resolve":
            for f in flags:
                if f["id"] == body.get("id"):
                    f["resolved"] = not f.get("resolved", False)
            save_flags(flags)
            self._json({"ok": True})
        elif p.path == "/api/flags/delete":
            save_flags([f for f in flags if f["id"] != body.get("id")])
            self._json({"ok": True})
        elif p.path == "/api/prompts":
            action, name = body.get("action"), body.get("name")
            try:
                if action == "save":
                    store.save_prompt(name, body.get("body"))
                elif action == "delete":
                    if not store.delete_prompt(name):
                        return self._json({"error": "prompt not found"}, 404)
                elif action == "use":
                    if not store.use_prompt(name, time.time()):
                        return self._json({"error": "prompt not found"}, 404)
                else:
                    return self._json({"error": "invalid action"}, 400)
            except ValueError:
                return self._json({"error": "invalid prompt or unavailable library"}, 400)
            except OSError:
                return self._json({"error": "prompt library unavailable"}, 503)
            self._json({"ok": True, "prompts": store.load_prompts()})
        elif p.path == "/api/notes":
            sid, scope = body.get("session", ""), body.get("scope", "session")
            raw_text = body.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            key, cwd = _note_scope(sid, scope)
            if not key or not text:
                self._json({"error": "valid session, scope and text required"}, 400)
                return
            if scope != "session" and body.get("pushed") is True:
                self._json({"error": "scoped notes are reminders"}, 400)
                return
            try:
                expires = _note_expiry(body.get("expires"))
            except (ValueError, OverflowError, OSError):
                self._json({"error": "invalid expiry"}, 400)
                return
            store.add_note(key, text[:2000], body.get("pushed") is True, expires=expires)
            self._json({"ok": True, "notes": store.notes_for(sid, cwd, time.time())})
        elif p.path in ("/api/notes/push", "/api/notes/delete"):
            sid, idx, note_id = body.get("session", ""), body.get("index"), body.get("id")
            scope = body.get("scope", "session")
            key, cwd = _note_scope(sid, scope)
            if not key or (scope != "session" and p.path.endswith("push")):
                self._json({"error": "scoped notes are reminders" if key else "invalid scope"}, 400)
                return
            if scope != "session" and not note_id:
                self._json({"error": "scoped note id required"}, 400)
                return
            if "id" in body and (not isinstance(note_id, str) or not store.NOTE_ID_RE.fullmatch(note_id)):
                self._json({"error": "invalid note id"}, 400)
                return
            if not sid or (idx is None and note_id is None):
                self._json({"error": "session and index required"}, 400)
                return
            edit = store.toggle_note_pushed if p.path.endswith("/push") else store.delete_note
            _stack, error = edit(key, idx, body.get("text"), body.get("pushed"), note_id=note_id)
            stack = store.notes_for(sid, cwd, time.time())
            if error == "changed":
                self._json({"error": "notes changed", "notes": stack}, 409)
            elif error == "typing":
                self._json({"error": "too late: being typed", "notes": stack}, 409)
            elif error == "range" and p.path.endswith("/push"):
                self._json({"error": "session and index required"}, 400)
            else:
                self._json({"ok": True, "notes": stack})
        elif p.path in ("/api/notes/pause", "/api/notes/move", "/api/notes/send-now"):
            sid = body.get("session")
            if not isinstance(sid, str) or not sid:
                self._json({"error": "session required"}, 400)
                return
            if p.path == "/api/notes/pause":
                paused = body.get("paused")
                if not isinstance(paused, bool):
                    self._json({"error": "paused must be boolean"}, 400)
                    return
                try:
                    store.set_paused(sid, paused, time.time())
                except (OSError, ValueError):
                    self._json({"error": "queue state unavailable"}, 503)
                    return
                self._json({"ok": True, "paused": sid in store.paused_sids()})
                return
            note_id = body.get("id")
            if not isinstance(note_id, str) or not store.NOTE_ID_RE.fullmatch(note_id):
                self._json({"error": "invalid note id"}, 400)
                return
            scope = body.get("scope", "session")
            key, cwd = _note_scope(sid, scope)
            if not key or (scope != "session" and p.path.endswith("send-now")):
                self._json({"error": "scoped notes are reminders" if key else "invalid scope"}, 400)
                return
            if p.path == "/api/notes/move":
                _stack, error = store.move_note(key, note_id, body.get("to"))
            else:
                _stack, error = store.send_now_note(key, note_id)
            stack = store.notes_for(sid, cwd, time.time())
            if error == "typing":
                self._json({"error": "too late: being typed", "notes": stack}, 409)
            elif error == "changed":
                self._json({"error": "notes changed", "notes": stack}, 409)
            elif error == "range":
                self._json({"error": "invalid destination", "notes": stack}, 400)
            else:
                self._json({"ok": True, "notes": stack})
        elif p.path == "/api/notes/next":
            sid, now = body.get("session", ""), time.time()
            pt = _attached_pty(sid) if body.get("event") == "Stop" else None
            tn = sys.modules.get("bob.term_notes")
            tv = sys.modules.get("bob.term_vt")
            accept = None
            if pt is not None and tn is not None and tv is not None:
                width = tv.note_width(pt)  # before the notes flock
                accept = lambda n: not tn.typeable(n['text'], width)
            record, remaining = store.pop_next_note_record(sid, now, record=False, include_remaining=True, accept=accept)
            note = record.get("text") if record else None
            result = {"note": note, "prefixed": TRACKER_LINE_PREFIX + note if note else None,
                      "remaining": remaining}
            if pt is not None and accept is not None and record is None:
                result['owner'] = 'term'
            self._json(result)
            try:
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            if record:
                store.record_delivery(sid, record["id"], note, "hook", now, blocking=False)
        elif p.path in EXTRA_POST:
            EXTRA_POST[p.path](self, p, body)
        else:
            self.send_error(404)

    def log_message(self, *a):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True  # don't let in-flight polls block Ctrl-C

    def handle_error(self, request, client_address):
        # a client hanging up mid-response is expected with 2s polling — stay quiet
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


def _port_busy(host, port):
    try:
        socket.create_connection((host, port), timeout=1).close()
        return True
    except ConnectionRefusedError:
        return False
    except OSError:      # reset (full backlog: a stopped/wedged holder), timeout, ...: still held
        return True


def bind(host="127.0.0.1", port=8790, tries=20, strict=False, wait=5.0, grace=3.0):
    """Bind to `port`, or the next free port after it (up to `tries`).
    Returns the listening Server — read its real port off server_address.
    strict (the launchd `--service`): never move to another port. Wait while it is busy; once it frees
    after a wait, exit 75 so launchd respawns a fresh process on the CURRENT checkout code; otherwise
    stay quiet for `grace` first so a shell server that is starting right now wins the port."""
    if strict:
        waited = False
        while True:
            if _port_busy(host, port):
                if not waited:
                    print("bob: port %d is busy; service mode waits for it" % port, flush=True)
                waited = True
                time.sleep(wait)
                continue
            if waited:
                print("bob: port %d is free; restarting to take it over" % port, flush=True)
                raise SystemExit(75)
            time.sleep(grace)
            if _port_busy(host, port):
                waited = True
                continue
            try:
                return Server((host, port), Handler)
            except OSError as e:
                if e.errno != errno.EADDRINUSE:
                    raise
                time.sleep(wait)     # bound-but-not-listening holder: retry, never exit 75 on it
    for p in range(port, port + tries):
        try:
            return Server((host, p), Handler)
        except OSError as e:
            if e.errno == errno.EADDRINUSE and p < port + tries - 1:
                continue
            raise


_LOCAL_TTL = 30 * 86400   # ponytail: long-lived because it's rewritten at every startup and a
                          # Bob can run for weeks; the ceiling is that a leaked token file is
                          # good for a month — narrow it if this ever leaves the local disk.


def publish_endpoint(actual):
    """Tell local, non-browser callers (the notes drain hook) how to reach us: the port we
    actually got — bind() walks past a busy 8790 — and, when a login is configured, a signed
    token they can present. A hook is spawned by the AI tool, so it inherits neither the URL
    nor BOB_AUTH; without both it silently 401s and delivers nothing.

    Loopback is deliberately NOT treated as trusted instead: a tunnel terminates locally, so
    remote requests also arrive from 127.0.0.1.

    Best-effort throughout — a read-only install must still serve."""
    try:
        with open(config.PORT_FILE, "w") as fh:
            fh.write(str(actual))
    except OSError:
        pass
    try:
        if config.AUTH:
            fd = os.open(config.TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                # A local hook always talks to this process directly (never through
                # cloudflared), so it is always judged against config.AUTH -- pass it
                # explicitly now that _make_token takes its signing key as an argument.
                fh.write(_make_token(config.AUTH, _LOCAL_TTL))
        elif os.path.exists(config.TOKEN_FILE):
            os.remove(config.TOKEN_FILE)      # login turned off — don't leave a live credential
    except OSError:
        pass


def _on_sigterm(signum, frame):
    """`make stop` (and any other plain `kill`) sends SIGTERM, and Python runs NO atexit
    handlers on an unhandled signal -- only on a normal interpreter exit or an explicit
    sys.exit()/SystemExit. Without this, tunnel.py's `atexit.register(_on_exit)` (which
    SIGTERMs cloudflared's own process group) never fires and a live tunnel is orphaned,
    still publicly reachable after the dashboard itself is gone. `raise SystemExit(0)` is
    what turns this into a normal exit, so the atexit hook still runs on top of this explicit
    stop() -- belt and braces, and stop() is idempotent either way. `keep_on=True`: this is
    the SERVER PROCESS exiting, not the user switching the tunnel off, so TUNNEL_ON survives
    in config.json and the next `make serve` re-mints the tunnel (see tunnel.stop()'s
    docstring). Module-level (not a closure) so a test can call it directly. SIGINT is left
    alone: serve_forever() already raises KeyboardInterrupt on it, which is handled the
    normal way."""
    tunnel.stop(keep_on=True)
    raise SystemExit(0)


MIGRATE_LOCK_WAIT = 150   # s to wait for a pre-rename pending scan (its own bound is 120 s + slack)
_MIGRATION_MOVED_INDEX = False   # A1: this start's migration moved aitracker/index.db -> bob/index.db


def _run_state_migration():
    """config.migrate_state(include_index=True) under the app-owned bob/migrate.lock, so two
    Bobs starting together don't interleave moves. Returns the rows, or None when another
    process holds the lock (skip this start). Platforms without fcntl (Windows) run unlocked:
    the migration is idempotent and the old image's own pending lock is the cross-process
    guard there."""
    try:
        import fcntl
    except ImportError:
        return config.migrate_state(include_index=True)
    try:
        fd = os.open(os.path.join(config._HERE, "migrate.lock"),
                     os.O_WRONLY | os.O_CREAT, 0o600)
        fh = os.fdopen(fd, "w")
    except OSError:
        return config.migrate_state(include_index=True)
    with fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        try:
            return config.migrate_state(include_index=True)
        finally:
            try:
                fcntl.flock(fh, fcntl.LOCK_UN)
            except OSError:
                pass


def _auto_migrate_state():
    """First start after the rename: move <repo>/aitracker/ state into bob/ before config.json
    is applied or anything binds. Never raises; a refusal (a live old port, a pre-rename pending
    scan still running after MIGRATE_LOCK_WAIT) is logged and retried at the next start."""
    global _MIGRATION_MOVED_INDEX
    _MIGRATION_MOVED_INDEX = False
    try:
        if not config.legacy_state_pending():
            return "none"
        schedule = sys.modules.get("bob.schedule")     # bundler-safe lookup, same style as bob.models
        if schedule is None or schedule._under_test():
            return "none"
        lock = os.path.join(os.path.expanduser("~"), ".ai-tracker-pending.lock")
        if os.path.exists(lock):
            # An old-code pending run still in memory holds this flock; its state files are
            # mid-read. Opened read-only and never created. Poll for the old scan's own bound
            # before deferring; any other error: proceed.
            try:
                import fcntl
                with open(lock) as fh:
                    deadline = time.monotonic() + MIGRATE_LOCK_WAIT
                    while True:
                        try:
                            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except OSError:
                            if time.monotonic() >= deadline:
                                print("bob: state migration deferred: a pre-rename pending scan "
                                      "is still running", file=sys.stderr, flush=True)
                                return "deferred"
                            time.sleep(1)
                    fcntl.flock(fh, fcntl.LOCK_UN)
            except (OSError, ImportError):
                pass
        rows = _run_state_migration()
        if rows is None:
            return "busy"               # another Bob is migrating; skip this start
        if any(name == "index.db" and action == "moved" for name, action in rows):
            _MIGRATION_MOVED_INDEX = True
        for name, action in rows:
            print("bob: state %-24s %s" % (name, action), file=sys.stderr, flush=True)
        if any(name in ("config.json", "mix.json") and action == "moved"
               for name, action in rows):
            m = sys.modules.get("bob.models")     # bundler-safe lookup, same style as bob.tindex
            if m is not None:
                for row in m._upgrade_created():
                    print("bob: wrapper %s %s" % (
                        row.get("path"),
                        "re-baked" if row.get("ok") else "skipped: %s" % row.get("error")),
                        file=sys.stderr, flush=True)
        if any(action.startswith("refused:") for _name, action in rows):
            return "refused"
        return "migrated"
    except Exception as e:
        print("bob: state migration failed: %s: %s" % (type(e).__name__, e),
              file=sys.stderr, flush=True)
        return "failed"


def _auto_reregister_service(port, host):
    """First service start after the rename: move the legacy com.aitracker.server LaunchAgent
    onto com.bob.server. Never raises; a refusal leaves the legacy job running through the
    aitracker alias and is retried at the next start."""
    try:
        schedule = sys.modules.get("bob.schedule")     # bundler-safe lookup, same style as bob.models
        if schedule is None:
            return {"action": "skipped", "reason": "no schedule module"}
        result = schedule.reregister_legacy_service(port, host)
        action = result.get("action")
        if action == "reregistered":
            print("bob: service re-registered as com.bob.server", flush=True)
        elif action == "failed":
            print("bob: service re-registration failed: %s" % result.get("reason"),
                  file=sys.stderr, flush=True)
        else:
            # Silence on a normal start (nothing to re-register). Only a real refusal —
            # a legacy plist exists but this checkout may not install — is worth a line.
            reason = result.get("reason") or ""
            if reason and reason == schedule._svc_refusal(host):
                print("bob: service re-registration skipped: %s" % reason, flush=True)
    except Exception as e:
        print("bob: service re-registration failed: %s: %s" % (type(e).__name__, e),
              file=sys.stderr, flush=True)


def run(host="127.0.0.1", port=8790, open_browser=True, service=False):
    # FIRST, before any thread or subprocess: an in-place exec (the in-app Update) keeps this PID, so the
    # children the previous image left are ours and nobody else waits on them. Wait on them by name.
    tv = sys.modules.get("bob.term_vt")     # literal module name (the bundler forbids package-relative lookups here)
    if tv is not None:
        tv.adopt_inherited(float(_STARTED))       # via the module attribute, so tests/__init__.py's stub applies
    config.SERVICE = service
    config.BIND_HOST = host    # term_gate reads this to know whether we're loopback-only
    config.BIND_PORT = port
    if service:     # dashboard terminals inherit this, so a CLI install run inside one knows it must defer
        os.environ["BOB_SERVICE_PID"] = str(os.getpid())
    # The checkout folder rename runs before migration and the bind: this image may be
    # the first start of the new code, and the old image cannot know the new path. It
    # re-execs from the new path; the second image re-runs this hook as a no-op.
    fr = sys.modules.get("bob.folder_rename")     # bundler-safe lookup; the bundle has none
    if fr is not None:
        fr.run_at_start(service)
    # Both bridges run before config.json is applied and before the bind. The old image's
    # listening socket died at exec, so the port guard sees a genuinely free port.
    migrate_status = _auto_migrate_state()
    rereg = None
    if service:
        rereg = _auto_reregister_service(port, host)
    # Fold in any config.json overrides left over from a previous run (LIVE_WINDOW/
    # TERM_RENDERER/MAX_TERMS/TERMINAL are plain module globals seeded from env/default at
    # config.py's own import time -- see its module comment -- so a pre-existing config.json
    # override needs this explicit apply at real startup to take effect immediately rather
    # than waiting for someone to open the Config dialog first).
    secure_config_file()    # chmod 600 config.json on every start (make serve and launchd both come through run())
    config.apply_overrides(_load_json(config.CONFIG_FILE, {}))
    _page_response()  # bake and hash the page after startup configuration is applied
    signal.signal(signal.SIGTERM, _on_sigterm)
    srv = bind(host, port, strict=service, wait=SVC_WAIT, grace=SVC_GRACE)
    actual = srv.server_address[1]
    publish_endpoint(actual)
    start_worker()
    sweep_sending(time.time())
    tn = sys.modules.get("bob.term_notes")
    if tn is not None:
        tn.start()
    ix = sys.modules.get("bob.tindex")
    if ix is not None:
        ix.start()
    usage = sys.modules.get("bob.usage_acc")
    if usage is not None:
        usage.start()
    tv = sys.modules.get("bob.term_vt")     # literal module name (the bundler forbids package-relative lookups here)
    if tv is not None:
        tv.start_remember()                        # via the module attribute, so tests/__init__.py's stub applies
    notify = sys.modules.get("bob.notify")
    if notify is not None:
        notify.start()
    autoinstall = None
    autoinstall_done = None
    if config.env("SCHEDULER_AUTOINSTALL") != "0":
        autoinstall_done = threading.Event()
        autoinstall = threading.Thread(
            target=_autoinstall_thread,
            args=(bool(rereg and rereg.get("action") == "reregistered"), autoinstall_done),
            name="sched-autoinstall", daemon=True)
        autoinstall.start()
    if sys.modules.get("bob.schedule") is not None:
        threading.Thread(
            target=_service_watch_thread,
            args=(bool(rereg and rereg.get("action") == "reregistered"), autoinstall_done),
            name="service-watch", daemon=True).start()
    rs = sys.modules.get("bob.rename_sweep")     # bundler-safe lookup; the bundle has no sweep
    if rs is not None:
        threading.Thread(
            target=rs.run_at_start,
            kwargs={"reregistered": bool(rereg and rereg.get("action") == "reregistered"),
                    "migration": migrate_status, "autoinstall": autoinstall_done,
                    "migration_moved_index": _MIGRATION_MOVED_INDEX},
            name="rename-sweep", daemon=True).start()
    if service:
        print("tunnel autostart skipped in service mode", flush=True)
    else:
        tunnel.autostart(actual, host)   # config.json TUNNEL_ON=true from a previous run -> bring it back up
    if tunnel.status()["on"]:
        print("Tunnel restored from last run (TUNNEL_ON in config.json) — flip it off in "
              "Config → Tunnel if you didn't mean that")
    url = f"http://localhost:{actual}"
    if actual != port:
        print(f"Starting Bob on http://localhost:{actual} ({port}-{actual-1} were busy)")
    else:
        print(f"Starting Bob on http://localhost:{actual}")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    srv.serve_forever()


# ponytail: optional feature modules register their own routes into EXTRA_GET/EXTRA_POST on
# import. Listed by name (not globbed) so a stray file can't mount a route. A module that isn't
# present yet is skipped -- that's what lets the three terminal tiers be built in parallel.
# Ceiling: only a genuinely-absent module is swallowed; a real ImportError inside one still raises.
def _term_modules():
    # the term modules import `pty` at top level, which Windows lacks (re-raised below otherwise)
    return ("events", "explain") if os.name == "nt" else (
        "term_launch", "term_run", "term_vt", "term_notes", "events", "notify", "explain")


for _m in _term_modules():
    try:
        __import__("%s.%s" % (__package__, _m))
    except ModuleNotFoundError as e:
        if e.name != "%s.%s" % (__package__, _m):
            raise

# Plan view: read-only routes (plan §3.2). Imported here, after EXTRA_GET exists,
# because registry/providers import plans lazily and plans.register() needs the table.
from .plans import register as _plans_register
_plans_register(EXTRA_GET, all_sessions, parse_any, plan_events)

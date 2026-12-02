"""Model picker: which wrapper and which role models a NEW Claude Code session launches with, and the record that
makes every later resume re-apply them. Stdlib only; the terminal tier (term_vt/term_gate/registry) calls in.

Trust model (conventions rule 6): the request names a wrapper (matched exactly against the server's own scan, or
`claude`) and role ids (keys from ROLES, values matching ID_RE); it never supplies argv, env names or paths. Role env
goes INSIDE argv as `env [-u VAR]... [VAR=id]... <wrapper> ...`, so one argv shape works for a command typed into a
folder shell, a dedicated pty and an external-terminal script. Catalog membership is a UI constraint, not an allowlist:
ID_RE is the argv safety and the OpenRouter workspace guardrail is the org policy."""
import os, re, shutil, stat, sys, threading, time, uuid

from . import config, gateway, store

# (role id, label, env var for a Claude-env wrapper). The request only ever names a role id.
ROLES = (
    ("main",        "Main / planner",                       "ANTHROPIC_MODEL"),
    ("opus",        "Opus tier (plan · research · review)", "ANTHROPIC_DEFAULT_OPUS_MODEL"),
    ("implementer", "Implementer (sonnet tier)",            "ANTHROPIC_DEFAULT_SONNET_MODEL"),
    ("reviewer",    "Reviewer (fable tier)",                "ANTHROPIC_DEFAULT_FABLE_MODEL"),
    ("cheap",       "Cheap (haiku tier)",                   "ANTHROPIC_DEFAULT_HAIKU_MODEL"),
)
ROLE_IDS = tuple(r[0] for r in ROLES)
assert ROLE_IDS == config.MIX_ROLE_IDS
# Per wrapper kind: role -> env vars it is written to. `claude`/`mix` use the Claude env; `or-lib` (a wrapper that
# sources the OpenRouter plugin's lib.sh) reads its own OR_* knobs (caller env wins there) -- nothing is rewritten.
CLAUDE_ENV = {r: (v,) for r, _l, v in ROLES}
KIND_ENV = {
    "plain": CLAUDE_ENV,
    "mix": CLAUDE_ENV,
    "or-lib": {"main": ("OR_START_MODEL",), "opus": ("OR_MODEL_HIGH",),
               "implementer": ("OR_MODEL_MID", "OR_MODEL_SUBAGENT"), "reviewer": ("ANTHROPIC_DEFAULT_FABLE_MODEL",),
               "cheap": ("OR_MODEL_LOW",)},
}
# PLAIN must never inherit a mix proxy's routing from the tracker's own environment.
PLAIN_UNSET = ("ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AUTH_TOKEN")
ANTHROPIC_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")
ID_RE = config.MIX_ID_RE
PLAIN = "claude"          # the pseudo-wrapper: plain claude, Anthropic ids only
ENV_BIN = "/usr/bin/env"


class ModelError(gateway.GatewayError):
    """A subclass, so every existing GatewayError catch (-> HTTP 400) already covers it; str(e) is the reason."""

    def __init__(self, msg, recreate=""):
        super().__init__(msg)
        self.recreate = recreate


# ---------------------------------------------------------------- catalog / defaults
def _lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def user_models():
    """config.MIX_MODELS lines that match ID_RE, deduped, in order."""
    out = []
    for l in _lines(config.MIX_MODELS):
        if ID_RE.match(l) and l not in out:
            out.append(l)
    return out


def role_defaults():
    """{role: id} from config.MIX_ROLES; an unknown role or a bad id is dropped, `role=` (blank) means the wrapper's own."""
    out = {}
    for l in _lines(config.MIX_ROLES):
        role, _eq, mid = l.partition("=")
        role, mid = role.strip(), mid.strip()
        if role in ROLE_IDS and (not mid or ID_RE.match(mid)):
            out[role] = mid
    return out


def catalog(wrappers=None):
    """[{id, provider, sources}]: built-in Claude ids, the plugin slot file's ids, ids already routed by a scanned
    wrapper's proxy config (their upstream OpenRouter ids), and user-added ids. The provider is the id's spelling
    (`vendor/model` = OpenRouter) -- a wrapper-local alias such as `or-high` is NOT a catalog id; it is offered per
    wrapper (entry["aliases"])."""
    seen = {}

    def add(mid, src):
        if mid and ID_RE.match(mid):
            e = seen.setdefault(mid, {"id": mid, "provider": gateway.gateway_of(mid), "sources": []})
            if src not in e["sources"]:
                e["sources"].append(src)
    for m in ANTHROPIC_MODELS:
        add(m, "builtin")
    for m in gateway.slots().values():
        add(m, "slots")
    for w in wrappers or ():
        for a in w.get("aliases") or ():
            up = a.get("upstream") or ""
            if "/" in up and a.get("provider", gateway.OPENROUTER) == gateway.OPENROUTER:
                add(up, "wrapper:" + (w.get("name") or ""))
    for m in user_models():
        add(m, "user")
    return list(seen.values())


# ---------------------------------------------------------------- the env prefix
def role_vars(kind):
    """Every env var the role table of `kind` can set, in ROLES order, deduped."""
    table, out = KIND_ENV.get(kind) or CLAUDE_ENV, []
    for r in ROLE_IDS:
        for v in table.get(r, ()):
            if v not in out:
                out.append(v)
    return out


def env_prefix(roles, kind="mix", plain=False):
    """[/usr/bin/env, (-u VAR)..., VAR=id...]: every role var NOT picked is unset (so the tracker's own inherited
    env can never override "the wrapper's default"), every picked role sets its vars; PLAIN also unsets the routing
    vars. Pure and always an env prefix, so a launch and a resume build the identical shape."""
    table = KIND_ENV.get(kind) or CLAUDE_ENV
    sets = []
    for r in ROLE_IDS:
        mid = (roles or {}).get(r)
        if mid:
            for v in table.get(r, ()):
                sets.append((v, mid))
    picked = {v for v, _m in sets}
    unset = [v for v in role_vars(kind) if v not in picked]
    if plain:
        unset += [v for v in PLAIN_UNSET if v not in unset]
    argv = [ENV_BIN]
    for v in unset:
        argv += ["-u", v]
    return argv + ["%s=%s" % kv for kv in sets]


# ---------------------------------------------------------------- the launch record (aitracker/mix.json)
def record_session(sid, wrapper, roles, cwd="", parent=""):
    """Remember what `sid` was launched with. `parent` = the first session id of the pane that this one inherits
    from (/clear, fork). No pruning: an old entry is two short lines, and dropping one would silently resume that
    session on plain claude."""
    if not sid:
        return
    rec = {"wrapper": wrapper, "roles": {r: m for r, m in (roles or {}).items() if r in ROLE_IDS and m},
           "cwd": cwd or "", "at": int(time.time())}
    if parent and parent != sid:
        rec["parent"] = parent

    def mut(d):
        s = d.setdefault("sessions", {})
        if not isinstance(s, dict):
            s = d["sessions"] = {}
        if sid in s:
            return False
        s[sid] = rec
    store._update_json(config.MIX_FILE, mut)


def _sessions():
    d = store._load_json(config.MIX_FILE, {})
    s = d.get("sessions") if isinstance(d, dict) else None
    return s if isinstance(s, dict) else {}


def mix_record(sid):
    """The raw launch record for `sid`, or None. Never raises."""
    try:
        r = _sessions().get(sid)
        return r if isinstance(r, dict) else None
    except Exception:
        return None


def session_mix(sid):
    """{wrapper, name, roles} for a session's detail meta; None when `sid` was not launched with the picker
    (every Auggie id, every plain session)."""
    r = mix_record(sid)
    if not r or not isinstance(r.get("wrapper"), str):
        return None
    return {"wrapper": r["wrapper"], "name": os.path.basename(r["wrapper"]),
            "roles": r["roles"] if isinstance(r.get("roles"), dict) else {}}


def pane_mix(sid):
    """{wrapper, roles, sid} to hang on a pane that runs `sid` (copied to every id the pane later runs), or None."""
    r = mix_record(sid)
    if not r or not isinstance(r.get("wrapper"), str) or not isinstance(r.get("roles"), dict):
        return None
    return {"wrapper": r["wrapper"], "roles": dict(r["roles"]), "sid": sid}


def resume_argv_for(sid):
    """`[env ..., <wrapper>, --resume, sid]` for a session launched through the picker; None when it was not (the
    caller keeps today's launcher choice). Re-applies the RECORDED ids (checked against ID_RE only: the catalog may
    have moved on). Raises ModelError -- never degrades to plain claude -- for a corrupt record or an unusable wrapper;
    `.recreate` carries the wrapper path the user can offer to rebuild."""
    rec = mix_record(sid)
    if rec is None:
        return None
    wrapper, roles = rec.get("wrapper"), rec.get("roles")
    if not isinstance(wrapper, str) or not isinstance(roles, dict):
        raise ModelError("the launch record for this session is corrupt")
    clean = {}
    for r, m in roles.items():
        if r not in ROLE_IDS or not isinstance(m, str) or not ID_RE.match(m):
            raise ModelError("the launch record for this session is corrupt")
        clean[r] = m
    if wrapper == PLAIN:
        return env_prefix(clean, "plain", plain=True) + [PLAIN, "--resume", sid]
    if _read_wrapper(wrapper) is None and not os.path.exists(wrapper):
        raise ModelError("wrapper %s is missing; Recreate it in Config → Models" % wrapper, recreate=wrapper)
    entry = wrapper_entry(wrapper)
    if entry is None:
        raise ModelError("%s is no longer a recognised Claude wrapper" % wrapper)
    return env_prefix(clean, entry["kind"]) + [wrapper, "--resume", sid]


# ---------------------------------------------------------------- wrappers: scan and classify
SCAN_TTL, SCAN_MAX_FILES, WRAPPER_MAX_BYTES = 60, 4000, 64 * 1024
_SKIP_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/System", "/usr/libexec")
_EXEC_RE = re.compile(r'(\bexec\b[^\n]*\bclaude\b|\bclaude\s+"\$@"|"?\$\{?claude_bin\b)')
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+$")           # `=`/whitespace in a path would break `env` (L1)
_CFG_DIR_RE = re.compile(r'\$\{?HOME\}?/\.config/([A-Za-z0-9._-]+)')
_PORT_RE = re.compile(r'PORT="?\$\{[A-Z_]+:-(\d{2,5})\}"?')
_SCAN = {"at": 0.0, "list": [], "thread": None}
_SCAN_LOCK = threading.Lock()


def _reset_scan():
    with _SCAN_LOCK:
        _SCAN.update(at=0.0, list=[], thread=None)


def plain_entry():
    """The pseudo-wrapper for plain `claude`: Anthropic ids only, every role pickable."""
    return {"path": PLAIN, "name": PLAIN, "kind": "plain", "created": False, "uses_litellm": False,
            "roles": {r: "overridable" for r in ROLE_IDS}, "pickable": list(ROLE_IDS),
            "providers": [gateway.ANTHROPIC], "config_dir": None, "aliases": [], "port": None,
            "proxy_in_pane": False}


def _role_state(text, var):
    """overridable (`VAR="${VAR:-x}"`), hard (assigned something else), or absent, for one env var."""
    state = "absent"
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for m in re.finditer(r'(?<![\w$])%s=(.*)' % re.escape(var), line):
            rest = m.group(1).lstrip('"')
            if rest.startswith("${%s:-" % var) or rest.startswith("${%s:=" % var):
                state = "overridable" if state != "hard" else state
            else:
                state = "hard"
    return state


def _parse_aliases(path):
    """[{name, provider, upstream}] from a LiteLLM yaml's model_list; [] when unreadable. A tiny line scan, not a YAML
    parser: provider comes from the entry's api_base host (openrouter.ai = openrouter), never from the id's spelling."""
    try:
        if os.path.getsize(path) > 256 * 1024:
            return []
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out, cur, in_list = [], None, False

    def flush():
        if cur and cur.get("name") and "*" not in cur["name"] and ID_RE.match(cur["name"]):
            m = cur.get("model") or cur["name"]
            up = m[len("anthropic/"):] if m.startswith("anthropic/") else m
            host = re.sub(r"^https?://", "", cur.get("api_base") or "").split("/")[0].split(":")[0]
            out.append({"name": cur["name"], "upstream": up if ID_RE.match(up) else "",
                        "provider": gateway.OPENROUTER if host.endswith("openrouter.ai") else gateway.ANTHROPIC})
    for raw in lines:
        s = raw.split("#", 1)[0].rstrip()
        if not s.strip():
            continue
        if re.match(r"^model_list:\s*$", s):
            in_list = True
            continue
        if in_list and not s.startswith((" ", "\t", "-")):
            break                                              # the next top-level key ends the list
        if not in_list:
            continue
        m = re.match(r'^\s*-\s*model_name:\s*["\']?([^"\'\s]+)', s)
        if m:
            flush()
            cur = {"name": m.group(1)}
            continue
        if cur is not None:
            for key in ("model", "api_base"):
                mm = re.search(r'(?<![\w])%s:\s*["\']?([^"\'\s,}]+)' % key, s)
                if mm:
                    cur[key] = mm.group(1)
    flush()
    return out


def classify(path, text):
    """The picker's view of one wrapper script, or None when it is not a Claude-launching wrapper. Pure apart from the
    yaml read and the mix.json `created` lookup. `kind`: `mix` (LiteLLM proxy; roles are `${VAR:-default}` or absent),
    `or-lib` (sources the OpenRouter plugin's lib.sh; picked through its own OR_* knobs), `fixed` (hard-set roles or
    an unknown shape: launched as-is, roles read-only)."""
    name = os.path.basename(path)
    if name == PLAIN or not _SAFE_NAME_RE.match(name) or not _SAFE_NAME_RE.match(path.replace(os.sep, "_")):
        return None
    or_lib = bool(re.search(r"^\s*or_models\b", text, re.M))
    if not ((or_lib or "ANTHROPIC_BASE_URL" in text) and _EXEC_RE.search(text)):
        return None
    uses_litellm = "litellm" in text.lower()
    roles = {r: _role_state(text, CLAUDE_ENV[r][0]) for r in ROLE_IDS}
    if or_lib:
        kind, roles = "or-lib", {r: "overridable" for r in ROLE_IDS}
    elif "hard" in roles.values() or not uses_litellm:
        kind = "fixed"
    else:
        kind = "mix"
        if re.search(r"(^|\s)--model\b", text):               # an explicit --model makes the main model read-only
            roles["main"] = "hard"
    pickable = [r for r in ROLE_IDS if roles[r] in ("overridable", "absent")] if kind in ("mix", "or-lib") else []
    cm = _CFG_DIR_RE.search(text)
    cdir = os.path.join(config.WRAPPER_CONFIG_ROOT, cm.group(1)) if (kind == "mix" and cm) else None
    pm = _PORT_RE.search(text)
    try:
        d = store._load_json(config.MIX_FILE, {})
        created = path in (d.get("created") or {}) if isinstance(d, dict) else False
    except Exception:
        created = False
    return {"path": path, "name": name, "kind": kind, "created": created, "uses_litellm": uses_litellm,
            "roles": roles, "pickable": pickable,
            "providers": {"mix": [gateway.ANTHROPIC, gateway.OPENROUTER], "or-lib": [gateway.OPENROUTER]}.get(kind, []),
            "config_dir": cdir, "aliases": _parse_aliases(os.path.join(cdir, "litellm.yaml")) if cdir else [],
            "port": int(pm.group(1)) if pm else None,
            "proxy_in_pane": uses_litellm and "nohup" in text and "setsid" not in text}


def _read_wrapper(path):
    """The text of an executable regular `#!` script under the size cap, else None. stat first: a big file is never read."""
    try:
        st = os.stat(path)
        if not (os.path.isfile(path) and st.st_mode & 0o111 and os.access(path, os.X_OK)) or st.st_size > WRAPPER_MAX_BYTES:
            return None
        with open(path, "rb") as f:
            raw = f.read(WRAPPER_MAX_BYTES + 1)
        if not raw.startswith(b"#!") or len(raw) > WRAPPER_MAX_BYTES:
            return None
        return raw.decode("utf-8")
    except (OSError, ValueError):
        return None


def wrapper_entry(path):
    """Re-classify ONE exact path (no directory walk): PLAIN's synthetic entry, or the scanned shape of `path` now."""
    if path == PLAIN:
        return plain_entry()
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    text = _read_wrapper(path)
    return classify(path, text) if text is not None else None


def _scan_dirs():
    out = []
    for d in [x for x in os.environ.get("PATH", "").split(os.pathsep) if x] + [config.WRAPPER_BIN_DIR]:
        d = os.path.abspath(os.path.expanduser(d))
        if d not in out and not any(d == s or d.startswith(s + os.sep) for s in _SKIP_DIRS):
            out.append(d)
    return out


def _scan():
    found, seen, n = [], set(), 0
    for d in _scan_dirs():
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                n += 1
                if n > SCAN_MAX_FILES:
                    return found
                if e.name in seen:
                    continue
                try:
                    if not e.is_file():
                        continue
                except OSError:
                    continue
                p = os.path.join(d, e.name)
                text = _read_wrapper(p)
                w = classify(p, text) if text is not None else None
                if w:
                    seen.add(e.name)
                    found.append(w)
    return found


def _scan_job():
    res = []
    try:
        res = _scan()
    except Exception:
        pass
    with _SCAN_LOCK:
        _SCAN.update(at=time.time(), list=res)


def discover(refresh=False, wait=False):
    """The scanned wrappers (cached SCAN_TTL). The walk runs on a background thread, never the request thread; this
    returns the last result (possibly stale or empty while `scanning()`); `wait` joins it (tests, the CLI). Never raises."""
    with _SCAN_LOCK:
        th = _SCAN["thread"]
        if (refresh or time.time() - _SCAN["at"] > SCAN_TTL) and not (th and th.is_alive()):
            th = _SCAN["thread"] = threading.Thread(target=_scan_job, name="models-scan", daemon=True)
            th.start()
    if wait and th:
        th.join(30)
    with _SCAN_LOCK:
        return list(_SCAN["list"])


def scanning():
    with _SCAN_LOCK:
        th = _SCAN["thread"]
        return bool(th and th.is_alive())


def default_wrapper(wrappers):
    """config.MIX_WRAPPER resolved against the scan: PLAIN, or the matching scanned path, else "" (today's behaviour).
    It only SELECTS among scanned entries -- a configured path that was never scanned is ignored."""
    raw = os.path.expanduser((config.MIX_WRAPPER or "").strip())
    if raw == PLAIN:
        return PLAIN
    for w in wrappers:
        if raw and (raw == w["path"] or raw == w["name"]):
            return w["path"]
    return ""


def _cached():
    with _SCAN_LOCK:
        return list(_SCAN["list"])


# ---------------------------------------------------------------- launch
def validate(wrapper, roles):
    """(entry, clean_roles) for a launch request, or ModelError(reason). The wrapper must be `claude` or a path the
    last scan returned, re-classified NOW (one stat+read; no directory walk on the launch path). Every role must be
    pickable on that wrapper, match ID_RE and be servable by it; blank = the wrapper's own default."""
    if not isinstance(wrapper, str):
        raise ModelError("a wrapper is required")
    if roles is None:
        roles = {}
    if not isinstance(roles, dict):
        raise ModelError("roles must be an object")
    if wrapper == PLAIN:
        entry = plain_entry()
    else:
        if wrapper not in {w["path"] for w in _cached()}:
            raise ModelError("unknown wrapper %r (not found by the scan; Refresh in Config → Models)" % wrapper[:200])
        entry = wrapper_entry(wrapper)
        if entry is None:
            raise ModelError("%s is no longer a recognised Claude wrapper" % wrapper)
    cat = {c["id"]: c for c in catalog(_cached())}
    names = {a["name"] for a in entry["aliases"]}
    clean = {}
    for role, mid in roles.items():
        if role not in ROLE_IDS:
            raise ModelError("unknown role %r" % str(role)[:40])
        if mid in ("", None):
            continue
        if not isinstance(mid, str) or not ID_RE.match(mid):
            raise ModelError("%r is not a valid model id" % str(mid)[:80])
        if role not in entry["pickable"]:
            raise ModelError("%s cannot pick the %s role" % (entry["name"], role))
        kind, c = entry["kind"], cat.get(mid)
        if kind == "plain":
            ok = bool(c and c["provider"] == gateway.ANTHROPIC and mid.startswith("claude-"))
        elif kind == "mix":
            ok = mid in names or bool(c and c["provider"] == gateway.ANTHROPIC and mid.startswith("claude-"))
            if not ok and c and c["provider"] == gateway.OPENROUTER:
                raise ModelError("%s is not in %s's proxy — Sync models in Config → Models" % (mid, entry["name"]))
        else:                                                       # or-lib
            ok = bool(c and c["provider"] == gateway.OPENROUTER)
        if not ok:
            raise ModelError("%s is not available on %s" % (mid, entry["name"]))
        clean[role] = mid
    return entry, clean


def launch_argv(body):
    """None when the request has no wrapper and no roles (the caller keeps today's launcher path); else
    (argv, sid, mix) with argv = env prefix + [wrapper, --session-id, sid]. Raises ModelError. The launch record is NOT
    written here: the caller records it once the pty/shell has actually taken the line (`record_session`)."""
    wrapper, roles = body.get("wrapper"), body.get("roles")
    if wrapper in (None, "") and roles in (None, {}):
        return None
    if wrapper in (None, ""):
        raise ModelError("a wrapper is required to pick roles")
    entry, clean = validate(wrapper, roles)
    sid = str(uuid.uuid4())
    argv = env_prefix(clean, entry["kind"], plain=entry["kind"] == "plain") + [entry["path"], "--session-id", sid]
    return argv, sid, {"wrapper": entry["path"], "roles": clean, "sid": sid}


# ---------------------------------------------------------------- one proxy start at a time (H3b)
GATE_CAP, GATE_POLL = 90.0, 0.5
_GATES, _GATES_LOCK = {}, threading.Lock()


def _port_ready(port):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(port)), 0.5):
            return True
    except (OSError, TypeError, ValueError):
        return False


class Gate:
    """Held from the start of a launch until the wrapper's own proxy answers on its loopback port (or GATE_CAP), so two
    launches of one LiteLLM wrapper never race its pid file (claude-mix would refuse every later start)."""

    def __init__(self, lock, port):
        self._lock, self._port, self._done = lock, port, False

    def release(self):
        if not self._done:
            self._done = True
            self._lock.release()

    def handoff(self):
        """The launch is over (spawned, typed, or refused): release once the proxy is up. Never blocks."""
        if self._done:
            return
        threading.Thread(target=self._wait, name="models-gate", daemon=True).start()

    def _wait(self):
        end = time.time() + (GATE_CAP if self._port else 3.0)       # no known port: a short fixed hold
        try:
            while time.time() < end and not (self._port and _port_ready(self._port)):
                time.sleep(GATE_POLL)
        finally:
            self.release()


def spawn_gate(path):
    """A Gate for a LiteLLM wrapper (blocks, bounded, behind an earlier launch of the same wrapper); None for plain
    claude or a wrapper without a proxy. On timeout the launch proceeds ungated rather than hanging."""
    if not isinstance(path, str) or path == PLAIN:
        return None
    entry = wrapper_entry(path)
    if not entry or not entry["uses_litellm"]:
        return None
    with _GATES_LOCK:
        lock = _GATES.setdefault(path, threading.Lock())
    if not lock.acquire(timeout=GATE_CAP + 5):
        return None
    return Gate(lock, entry["port"])


def live_count(path):
    """Tracker panes currently running `path` (exact wrapper, so claude-mix2 is not claude-mix). Never raises."""
    tv = sys.modules.get("aitracker.term_vt")
    try:
        return tv._wrapper_live_count(path) if tv is not None else 0
    except Exception:
        return 0


def live_panes(path):
    """[{id, title}] of the tracker panes running `path` (names them in the alias-sync warning). Never raises."""
    tv = sys.modules.get("aitracker.term_vt")
    try:
        return tv._wrapper_live(path) if tv is not None else []
    except Exception:
        return []


# ---------------------------------------------------------------- S5: alias sync (explicit button only, fenced block)
FENCE_BEGIN = "# >>> ai-tracker aliases (managed; edit in the tracker) >>>"
FENCE_END = "# <<< ai-tracker aliases <<<"
OR_API_BASE = "https://us.openrouter.ai/api"
YAML_MAX = 256 * 1024
_YAML_LOCK = threading.Lock()
_MODEL_NAME_RE = re.compile(r'^\s*-\s*model_name:\s*["\']?([^"\'\s]+)')


def _fence_split(lines):
    """(before, after) around the managed block with the block removed; (lines, None) when there is none. ModelError
    for an unterminated or duplicated fence."""
    b = [i for i, l in enumerate(lines) if l.strip() == FENCE_BEGIN]
    e = [i for i, l in enumerate(lines) if l.strip() == FENCE_END]
    if not b and not e:
        return lines, None
    if len(b) != 1 or len(e) != 1 or e[0] < b[0]:
        raise ModelError("the managed alias block in litellm.yaml is damaged; fix or remove it by hand")
    return lines[:b[0]], lines[e[0] + 1:]


def sync_aliases(path):
    """Rewrite ONLY the fenced block of a scanned LiteLLM wrapper's litellm.yaml so every OpenRouter id in the catalog
    is a `model_name` routed to the OpenRouter US endpoint. Explicit button only (A4): adding an id never calls this.
    Atomic replace; refuses a symlinked/oversized/ambiguous file; skips ids already defined outside the fence (a
    duplicate model_name would load-balance two deployments); keeps a one-time .ai-tracker.bak for a yaml the tracker
    did not create. -> {written, aliases, live_sessions, live}."""
    wr = _cached()
    if not isinstance(path, str) or path not in {w["path"] for w in wr}:
        raise ModelError("unknown wrapper (not found by the scan; Refresh in Config → Models)")
    entry = wrapper_entry(path)
    if entry is None or entry["kind"] != "mix" or not entry["config_dir"]:
        raise ModelError("%s has no LiteLLM config the tracker can sync" % os.path.basename(path))
    yp = os.path.join(entry["config_dir"], "litellm.yaml")
    res = {"written": False}
    with _YAML_LOCK:
        try:
            st = os.lstat(yp)
        except OSError:
            raise ModelError("%s not found" % yp)
        if not stat.S_ISREG(st.st_mode):
            raise ModelError("%s is not a regular file" % yp)
        if st.st_size > YAML_MAX:
            raise ModelError("%s is too large to edit" % yp)
        with open(yp, encoding="utf-8") as f:
            text = f.read()
        before, after = _fence_split(text.splitlines(keepends=True))
        rest = before + (after or [])
        top = [i for i, l in enumerate(rest) if l.rstrip() == "model_list:"]
        if len(top) != 1 or any(l.startswith("model_list:") and l.rstrip() != "model_list:" for l in rest):
            raise ModelError("litellm.yaml needs exactly one block-style `model_list:` line")
        names = {m.group(1) for l in rest for m in [_MODEL_NAME_RE.match(l.split("#", 1)[0])] if m}
        want = [c["id"] for c in catalog(wr) if c["provider"] == gateway.OPENROUTER and c["id"] not in names]
        item = next((l for l in rest[top[0] + 1:] if l.lstrip().startswith("- ")), "  - ")
        ind = item[:len(item) - len(item.lstrip())]
        block = []
        if want:
            block = [ind + FENCE_BEGIN + "\n"]
            for mid in want:
                block.append('%s- model_name: "%s"\n%s  litellm_params: { model: "anthropic/%s", api_base: "%s", '
                             'api_key: "os.environ/OPENROUTER_API_KEY" }\n' % (ind, mid, ind, mid, OR_API_BASE))
            block.append(ind + FENCE_END + "\n")
        head = rest[:top[0] + 1]
        new = "".join(head) + "".join(block) + "".join(rest[top[0] + 1:])
        res["aliases"] = want
        if new != text:
            bak = yp + ".ai-tracker.bak"
            if not entry["created"] and not os.path.lexists(bak):
                shutil.copy2(yp, bak)
            mode = stat.S_IMODE(st.st_mode)
            tmp = "%s.tmp-%d" % (yp, os.getpid())
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(new)
                os.chmod(tmp, mode)
                now = os.lstat(yp)                                  # changed under us: never clobber it
                if (now.st_mtime_ns, now.st_size) != (st.st_mtime_ns, st.st_size):
                    raise ModelError("litellm.yaml changed while syncing; try again")
                os.replace(tmp, yp)
            except OSError as e:
                raise ModelError("cannot write litellm.yaml: %s" % (e.strerror or e))
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            res["written"] = True
    live = live_panes(path)
    res.update(live_sessions=len(live), live=live)
    return res


def api_wrapper_action(body):
    """POST /api/models/wrapper dispatcher over a FIXED action set -> (http status, body). The caller has already
    required a local, writable, same-site request; the body never carries argv, env names, yaml text or other paths."""
    if not isinstance(body, dict):
        return 400, {"error": "bad body: expected a JSON object"}
    act = body.get("action")
    try:
        if act == "sync":
            return 200, dict(sync_aliases(body.get("path")), ok=True)
    except ModelError as e:
        return 400, {"error": str(e)}
    return 400, {"error": "unknown action"}


def api_models(refresh=False):
    """The GET /api/models body: roles, catalog, defaults, wrappers (PLAIN first). No secret and no wrapper source."""
    wr = discover(refresh)
    return {"roles": [{"id": i, "label": l, "env": v} for i, l, v in ROLES],
            "catalog": catalog(wr),
            "defaults": {"wrapper": default_wrapper(wr), "roles": role_defaults()},
            "wrappers": [plain_entry()] + [dict(w, live_sessions=live_count(w["path"])) for w in wr],
            "scanning": scanning()}

"""Model picker: which wrapper and which role models a NEW Claude Code session launches with, and the record that
makes every later resume re-apply them. Stdlib only; the terminal tier (term_vt/term_gate/registry) calls in.

Trust model (conventions rule 6): the request names a wrapper (matched exactly against the server's own scan, or
`claude`) and role ids (keys from ROLES, values matching ID_RE); it never supplies argv, env names or paths. Role env
goes INSIDE argv as `env [-u VAR]... [VAR=id]... <wrapper> ...`, so one argv shape works for a command typed into a
folder shell, a dedicated pty and an external-terminal script. Catalog membership is a UI constraint, not an allowlist:
ID_RE is the argv safety and the OpenRouter workspace guardrail is the org policy."""
import os, re, shlex, threading, time, uuid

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
            if "/" in up:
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

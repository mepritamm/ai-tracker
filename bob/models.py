"""Model picker: which wrapper and which role models a NEW Claude Code session launches with, and the record that
makes every later resume re-apply them. Stdlib only; the terminal tier (term_vt/term_gate/registry) calls in.

Trust model (conventions rule 6): the request names a wrapper (matched exactly against the server's own scan, or
`claude`) and role ids (keys from ROLES, values matching ID_RE); it never supplies argv, env names or paths. Role env
goes INSIDE argv as `env [-u VAR]... [VAR=id]... <wrapper> ...`, so one argv shape works for a command typed into a
folder shell, a dedicated pty and an external-terminal script. Catalog membership is a UI constraint, not an allowlist:
ID_RE is the argv safety and the OpenRouter workspace guardrail is the org policy."""
import collections, hashlib, hmac, http.client, json, os, re, shlex, shutil, signal, socket, stat, sys, threading, time, uuid

from . import accounts, config, gateway, store, update, util

# (role id, label, env var for a Claude-env wrapper). The request only ever names a role id.
ROLES = (
    ("main",        "Supervisor",  "ANTHROPIC_MODEL"),
    ("opus",        "Opus-tier",   "ANTHROPIC_DEFAULT_OPUS_MODEL"),
    ("implementer", "Sonnet-tier", "ANTHROPIC_DEFAULT_SONNET_MODEL"),
    ("reviewer",    "Fable-tier",  "ANTHROPIC_DEFAULT_FABLE_MODEL"),
    ("cheap",       "Haiku-tier",  "ANTHROPIC_DEFAULT_HAIKU_MODEL"),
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
# PLAIN must never inherit a mix proxy's routing from Bob's own environment.
PLAIN_UNSET = ("ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AUTH_TOKEN")
ANTHROPIC_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")
ID_RE = config.MIX_ID_RE
PLAIN = "claude"          # the pseudo-wrapper: plain claude, Anthropic ids only
ENV_BIN = "/usr/bin/env"
TIERS = ("fable", "opus", "sonnet", "haiku")
ROLE_TIER = {"main": None, "opus": "opus", "implementer": "sonnet", "cheap": "haiku", "reviewer": "fable"}
TIER_LABEL = {"fable": "Fable-tier", "opus": "Opus-tier", "sonnet": "Sonnet-tier", "haiku": "Haiku-tier"}
ROLE_DISPLAY = ("main", "opus", "implementer", "cheap", "reviewer")
TIER_UNCLASSIFIED_IN_EVERY_TIER = False
# D2‴: an OpenRouter id is offered only once the key's own /models/user listing has loaded and lists it. False
# restores fail-open (unlisted ids offered while the listing is unknown) without touching the no-key hide or the
# removed-model refusal. Tests of the older fail-open behaviour set it False.
KEY_LISTING_REQUIRED = True
REMOVED = "removed from your OpenRouter key"
DEFAULT_OFF_KEY = "wrapper default is not on your OpenRouter key \u2014 pick a model"
RESUME_PICK_HINT = " \u2014 choose one in Resume on… \u2192 Models"
LOADING = "your OpenRouter key's model list isn't loaded yet"


def _or_enabled():
    """THE no-key policy seam (gateway.openrouter_enabled): False hides every OpenRouter wrapper, id and mapping."""
    return gateway.openrouter_enabled()


def role_label(role):
    return next((label for rid, label, _ in ROLES if rid == role), role)


def tier_of(mid, or_tiers=None):
    """'fable'|'opus'|'sonnet'|'haiku'|None -- ONE policy for catalog, servable_by_role and validate. A Claude id
    (claude-<class>-*, anthropic/claude-<class>-*) is its class; any other id takes the class the cached OpenRouter
    key listing gave it (capability, accounts._acct_orm_classify); else None (not tiered). Never price, never a name
    guess."""
    if not isinstance(mid, str):
        return None
    family = util.model_version(mid) or (accounts._acct_family(mid),)
    if family[0]:
        return family[0]
    if or_tiers is None:
        or_tiers = accounts.openrouter_tiers()
    return or_tiers.get(mid)


def friendly_name(mid):
    """'claude opus 5.6' for a Claude id of any spelling (claude-opus-5-6, anthropic/claude-opus-5.6), else the id
    unchanged. The user-facing name, never a value: ids stay as values everywhere."""
    v = util.claude_version(mid)
    if v:
        family, nums = v
        return "claude %s %s" % (family, ".".join(str(n) for n in nums))
    return mid


def display_label(mid, source):
    """'<friendly name> - <subscription>' for a model the user reads: a Claude id becomes 'claude opus 5.6' on the
    Claude and Auggie subscriptions, while an OpenRouter id keeps its id (e.g. 'anthropic/claude-opus-5-6 -
    openrouter'). The subscription label is 'claude subscription', 'openrouter', or 'augment subscription'."""
    label = {"claude": "claude subscription", "openrouter": "openrouter",
             "auggie": "augment subscription"}.get(source, source or "")
    name = mid if source == "openrouter" else friendly_name(mid)
    return name if not label else "%s - %s" % (name, label)


def role_hint(role, anchors=None, enabled=True):
    plain = ", ".join(CLAUDE_ENV[role])
    tier = ROLE_TIER[role]
    if not enabled:                                  # no OpenRouter key: plain claude only, no OpenRouter rule
        return "Sets %s (plain claude). %s." % (plain, "claude-%s-* models" % tier if tier else "Any Claude model")
    plugin = ", ".join(KIND_ENV["or-lib"][role])
    rule = (accounts._acct_tier_rules(accounts.openrouter_anchors() if anchors is None else anchors).get(tier)
            if tier else "Any model, grouped by tier")
    return "Sets %s (plain claude and LiteLLM) · %s (OpenRouter-plugin). %s." % (plain, plugin, rule)


def _role_default(text, var):
    """The wrapper's own default id for `var` (`VAR="${VAR:-id}"`, `${VAR:=id}` or a hard `VAR=id`), else None."""
    found = None
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for m in re.finditer(r"\$\{%s:=([^}]*)\}" % re.escape(var), line):     # `: "${VAR:=id}"` assigns too
            cand = m.group(1).strip('"\'')
            if cand and ID_RE.match(cand):
                found = cand
        for m in re.finditer(r'(?<![\w$])%s=(.*)' % re.escape(var), line):
            rest = m.group(1).strip().strip('"\'')
            d = re.match(r"\$\{%s:[-=]([^}]*)\}" % re.escape(var), rest)
            cand = (d.group(1) if d else rest.split()[0] if rest.split() else "").strip('"\'').rstrip(";")
            if cand and ID_RE.match(cand):
                found = cand
    return found


def current_mapping(wrappers=None):
    """{role: [ids]} the user's CURRENT mapping (saved picker defaults, then every scanned wrapper's own defaults), in
    that order. These are authoritative: always offered under their role and never rejected for their tier. An alias
    (`or-high`) is pinned as itself, not its upstream. Past launches are history (resume re-applies them), not a
    mapping."""
    out = {r: [] for r in ROLE_IDS}

    def add(role, mid):
        if role in out and isinstance(mid, str) and mid and ID_RE.match(mid) and mid not in out[role]:
            out[role].append(mid)
    for role, mid in role_defaults().items():
        add(role, mid)
    for w in (_cached() if wrappers is None else wrappers):
        for role, mid in (w.get("role_defaults") or {}).items():
            add(role, mid)
    return out


def _pinned(role, mid, mapping=None):
    return mid in (current_mapping() if mapping is None else mapping).get(role, ())


def _a(word):
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


def _tier_mismatch(role, tier):
    wanted = ROLE_TIER.get(role)
    if wanted and tier and wanted != tier:
        return "not %s model (it is %s)" % (_a(TIER_LABEL[wanted]), TIER_LABEL[tier])
    return ""


class ModelError(gateway.GatewayError):
    """A subclass, so every existing GatewayError catch (-> HTTP 400) already covers it; str(e) is the reason."""

    def __init__(self, msg, recreate=""):
        super().__init__(msg)
        self.recreate = recreate


class GatewayMismatch(ModelError):
    status = 409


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


def blocked_new_roles(text):
    """[(role, id, reason)] for ids in a MIX_ROLES save `text` that are blocked now AND differ from the saved value for that
    role (a default that became blocked after it was saved stays editable around). Grammar is config._v_mix_roles's job."""
    saved = role_defaults()
    cat = {c["id"]: c for c in catalog(_cached())}
    out = []
    for l in _lines(text):                       # a save IS the user mapping a model: never refused for its tier
        role, _eq, mid = l.partition("=")
        role, mid = role.strip(), mid.strip()
        c = cat.get(mid)
        if role in ROLE_IDS and mid and c and (c.get("blocked") or c.get("pending")) and saved.get(role) != mid:
            out.append((role, mid, c.get("blocked_reason") or (LOADING if c.get("pending") else "blocked")))
    return out


def role_save_refusals(text):
    """[(role, id, reason)] a MIX_ROLES save must refuse (server.py returns 400): the blocked/pending ids
    `blocked_new_roles` finds, plus an id the health rollup marks removed or unroutable. A wrong-tier or off-wrapper
    mapping still saves — decision 8 heals it with a banner + Revert — only a model that is gone or provably
    unroutable is refused at the save."""
    out = list(blocked_new_roles(text))
    seen = {(r, m) for r, m, _ in out}
    flat = _id_health_map({c["id"]: c for c in catalog(_cached())})
    for l in _lines(text):
        role, _eq, mid = l.partition("=")
        role, mid = role.strip(), mid.strip()
        if role not in ROLE_IDS or not mid or (role, mid) in seen:
            continue
        h = flat.get(mid) or {}
        if h.get("state") == "removed":
            out.append((role, mid, "removed from your key"))
        elif h.get("state") == "unroutable":
            out.append((role, mid, "unroutable: " + mid))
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
    cc = cli_catalog()
    claude_ids = []
    if cc is not None:
        for row in cc.get("rows") or ():
            claude_ids.append(row["id"])
        for tier in ("opus", "sonnet", "haiku", "fable"):
            for d in (cc.get("latest") or {}, cc.get("gateway") or {}):
                mid = d.get(tier)
                if mid:
                    claude_ids.append(mid)
    else:
        claude_ids = list(ANTHROPIC_MODELS)
    for m in claude_ids:
        add(m, "claude")
    for m in gateway.slots().values():
        add(m, "slots")
    for w in wrappers or ():
        for a in w.get("aliases") or ():
            up = a.get("upstream") or ""
            if "/" in up and a.get("provider", gateway.OPENROUTER) == gateway.OPENROUTER:
                add(up, "wrapper:" + (w.get("name") or ""))
    for m in user_models():
        add(m, "user")
    listed, known = _listing()
    for m in sorted(listed):
        add(m, "key")
    with _BLOCKED_LOCK:
        seen_blocked = dict(_BLOCKED_SEEN)
    or_tiers = accounts.openrouter_tiers()
    for mid, e in seen.items():
        e["tier"] = tier_of(mid, or_tiers)
        e["blocked"], e["blocked_reason"], e["pending"] = False, "", False
        if e["provider"] != gateway.OPENROUTER:
            continue                                 # Anthropic ids are never blocked
        if known and mid not in listed:
            e["blocked"], e["blocked_reason"] = True, REMOVED + " (not in its model list)"
        elif mid in seen_blocked:
            e["blocked"] = True
            e["blocked_reason"] = "blocked by OpenRouter guardrail (seen %s)" % time.strftime("%H:%M", time.localtime(seen_blocked[mid]))
        elif not known and KEY_LISTING_REQUIRED:
            e["pending"] = True                      # not offered until the key's listing loads (D2‴)
    return list(seen.values())


_BLOCKED_SEEN, _BLOCKED_LOCK = {}, threading.Lock()   # id -> epoch of a guardrail 404 a real test/probe saw (cleared when the listing changes)


def _listing():
    """(set of ids the key lists, known). Unknown (cold, no key, failed) means NOTHING is judged blocked."""
    try:
        from . import accounts
        ids, known = accounts.openrouter_listed()
    except Exception:
        return set(), False
    return set(ids), known


def _alias_state(a, cmap):
    """'ok' | 'blocked' | 'pending' for a wrapper alias: an Anthropic-routed alias is always ok; an OpenRouter one is
    judged by its upstream's catalog entry (no upstream or none in the catalog: blocked once the listing is known, else
    pending)."""
    if a.get("provider", gateway.OPENROUTER) == gateway.ANTHROPIC:
        return "ok"
    up = a.get("upstream") or ""
    c = cmap.get(up) if up else None
    if not c:
        if _listing()[1]:
            return "blocked"
        return "pending" if KEY_LISTING_REQUIRED else "ok"
    if c.get("blocked"):
        return "blocked"
    return "pending" if c.get("pending") else "ok"


def route_source(entry, mid):
    """"claude" | "openrouter" | None — which subscription an id on `entry` is served through. Derived from the
    alias/catch-all data `_parse_aliases` recorded, never a stored per-(wrapper,id) table: plain -> claude, or-lib ->
    openrouter; mix -> the entry whose model_name is `mid`, else the `anthropic/*` catch-all (so a blank role resolves
    to the script default's route, and a not-yet-synced Claude id is still claude). None means "cannot tell" and that
    role is never auto-applied, healed or cross-source fallen back."""
    kind = (entry or {}).get("kind")
    if kind == "plain":
        return "claude"
    if kind == "or-lib":
        return "openrouter"
    if kind != "mix":
        return None
    if mid:
        a = next((x for x in entry.get("aliases") or () if x.get("name") == mid), None)
        if a is not None:
            return a.get("route")
    ca = entry.get("catch_all")
    return ca.get("route") if ca else None


def _or_alias_ids(wr, names_outside=()):
    """THE alias policy: every OpenRouter catalog id that is not blocked and not already defined outside the fence."""
    return [c["id"] for c in catalog(wr) if c["provider"] == gateway.OPENROUTER and not c.get("blocked")
            and c["id"] not in names_outside]


# ---------------------------------------------------------------- the resolution seam (P2): health, heal, fall back
_HR_BAD = ("not_found", "guardrail", "permission")          # per-id, count to two in 24 h -> unroutable
_HR_NEUTRAL = ("no_healthy", "not_aliased", "conn_refused")  # proxy-side signals: proxy_stale / suspect, never a block
_MODEL_HEALTH_MEMO = [None, None]                            # (key, {(wrapper, id): {...}})


class Resolved(object):
    """What `resolve_roles` decided: effective ids per role, one row per role, whether a saved
    unroutable pick still blocks, and the launch notices for healed/broken roles."""
    __slots__ = ("roles", "rows", "blocking", "notices")

    def __init__(self, roles, rows, blocking, notices):
        self.roles, self.rows, self.blocking, self.notices = roles, rows, blocking, notices


def _apierr_rollup():
    """The P1 rollup for the last 24 h as {model: [rows]} and its reader's max_t. Never raises."""
    try:
        from . import usage_acc
        rows, max_t = usage_acc.api_errors(int(time.time()) - 24 * 3600)
    except Exception:
        return {}, 0.0
    out = {}
    for r in rows or ():
        m = r.get("model")
        if isinstance(m, str) and m:
            out.setdefault(m, []).append(r)
    return out, max_t


def _mix_mtime():
    try:
        return os.stat(config.MIX_FILE).st_mtime_ns
    except OSError:
        return None


def _health_key(cmap):
    fp = "|".join("%s:%s:%s" % (mid, c.get("blocked"), c.get("pending")) for mid, c in sorted(cmap.items()))
    with _SCAN_LOCK:
        sig = _SCAN.get("sig")
    return (sig, fp, _mix_mtime())


def model_health(cmap=None):
    """{(wrapper, id): {state, cls, at, via, bad}} for every wrapper x id the seam may be asked about. States: ok |
    removed | unroutable | proxy_stale | suspect | pending. Inputs: the catalog (removed / listing-pending), mix.json
    Test `probes`, the `usage_acc` 24 h error rollup, and `_BLOCKED_SEEN` (already folded into `cmap`'s blocked). `bad`
    counts recent not_found/guardrail/permission + no_healthy/not_aliased/conn_refused signals so a fallback can skip
    a candidate with even one. Memoised on the scan signature, the catalog fingerprint and mix.json's mtime (apierr
    changes wake the model-sources thread and move max_t, which the rollup read reflects each call)."""
    if not config.model_health():
        return {}
    if cmap is None:
        cmap = {c["id"]: c for c in catalog(_cached())}
    rollup, _max_t = _apierr_rollup()
    key = (_health_key(cmap), _max_t)
    if _MODEL_HEALTH_MEMO[0] == key:
        return _MODEL_HEALTH_MEMO[1]
    d = store._load_json(config.MIX_FILE, {}) or {}
    probes = d.get("probes") if isinstance(d.get("probes"), dict) else {}
    now = time.time()
    out = {}
    for w in [plain_entry()] + _cached():
        path = w["path"]
        ids = set(a["name"] for a in w.get("aliases") or ())
        ids |= set(v for v in (w.get("role_defaults") or {}).values() if v)
        ids |= set(v for v in role_defaults().values() if v)
        ids |= set(rollup.keys())
        for mid in ids:
            out[(path, mid)] = _health_state(path, mid, w, cmap, probes, rollup, now)
    _MODEL_HEALTH_MEMO[0] = key
    _MODEL_HEALTH_MEMO[1] = out
    return out


def _health_state(path, mid, w, cmap, probes, rollup, now):
    c = cmap.get(mid)
    if c and c.get("pending"):
        return {"state": "pending", "cls": None, "at": 0, "via": "listing", "bad": 0}
    if c and c.get("blocked"):
        return {"state": "removed", "cls": None, "at": 0, "via": "catalog", "bad": 0}
    rows = [r for r in (rollup.get(mid) or ()) if isinstance(r, dict)]
    wp = probes.get(path) if isinstance(probes.get(path), dict) else {}
    probe_bad = 1 if isinstance(wp.get(mid), dict) and wp.get(mid).get("cls") in _HR_BAD else 0
    bad_rows = [r for r in rows if r.get("cls") in (_HR_BAD + _HR_NEUTRAL)]
    bad = len(bad_rows) + probe_bad
    cls = at = None
    via = None
    if probe_bad:
        cls, at, via = wp[mid].get("cls"), wp[mid].get("at") or 0, "probe"
    for r in rows:
        if r.get("cls") in _HR_BAD:
            cls, at, via = r.get("cls"), r.get("t") or 0, "apierr"
    if not bad:
        return {"state": "ok", "cls": None, "at": 0, "via": None, "bad": 0}
    n_bad = len([r for r in rows if r.get("cls") in _HR_BAD]) + probe_bad
    if n_bad >= 2:
        return {"state": "unroutable", "cls": cls or "not_found", "at": at or 0, "via": via or "apierr", "bad": bad}
    n_nh = len([r for r in rows if r.get("cls") == "no_healthy" and (now - (r.get("t") or 0)) < 600])
    ps = proxy_status(w) or {}
    if n_nh >= 2 and ps.get("running") and not ps.get("aliases_pending"):
        return {"state": "suspect", "cls": "no_healthy", "at": at or 0, "via": "apierr", "bad": bad}
    if any(r.get("cls") in _HR_NEUTRAL for r in rows) and (not ps.get("running") or ps.get("aliases_pending")):
        return {"state": "proxy_stale", "cls": cls or "no_healthy", "at": at or 0, "via": "apierr", "bad": bad}
    return {"state": "ok", "cls": cls, "at": at or 0, "via": via, "bad": bad}


def _is_healthy(h):
    """A candidate is eligible as a fallback when it has no recent bad signal and isn't removed."""
    return (not h) or (h.get("state") not in ("removed", "unroutable", "proxy_stale", "suspect") and h.get("bad", 0) == 0)


_H_SEVERITY = {"ok": 0, "pending": 1, "suspect": 2, "proxy_stale": 3, "unroutable": 4, "removed": 5}


def _id_health_map(cmap):
    """{id: {state, via, cls}} folded from model_health's (wrapper, id) map, worst state wins — the flat verdict the
    SPA annotates catalog rows and role options with, free of any wrapper context."""
    out = {}
    for (_w, mid), h in model_health(cmap).items():
        cur = out.get(mid)
        if cur is None or _H_SEVERITY.get(h.get("state"), 0) > _H_SEVERITY.get(cur.get("state"), 0):
            out[mid] = {"state": h.get("state") or "ok", "via": h.get("via"), "cls": h.get("cls"), "at": h.get("at") or 0}
    return out


def fallback_for(entry, role, bad_id, cmap, health=None):
    """The same-tier, same-source replacement for `bad_id` on `entry`, or None. Same tier means the role's tier (for the
    Supervisor, whose tier is unset, the current id's tier), never the bad id's tier re-read. Candidates, in order: the
    user's other mapping for the role, the wrapper's own healthy default, then the cheapest healthy servable id of that
    source (OpenRouter: in-price, score breaking ties; Claude: the catalog `latest[tier]`)."""
    if health is None:
        health = model_health(cmap)
    src = route_source(entry, bad_id)
    want_tier = ROLE_TIER.get(role) if ROLE_TIER.get(role) is not None else tier_of(bad_id)

    def ok(cand):
        if not cand or not ID_RE.match(cand) or cand == bad_id:
            return False
        if route_source(entry, cand) != src:
            return False
        ct = tier_of(cand)
        if want_tier and ct is not None and ct != want_tier:
            return False
        if not _is_healthy(health.get((entry["path"], cand))):
            return False
        return True

    for cand in current_mapping().get(role, ()):
        if ok(cand):
            return cand
    own = (entry.get("role_defaults") or {}).get(role)
    if ok(own):
        return own
    if src == "claude":
        cat = cli_catalog() or {}
        latest = cat.get("latest") or {}
        if want_tier and ok(latest.get(want_tier)):
            return latest[want_tier]
        for t in TIERS:
            cand = latest.get(t)
            if cand and ok(cand):
                return cand
        return None
    try:
        from . import accounts
        prices = accounts.openrouter_prices()
    except Exception:
        prices = {}
    best = None
    for cand in _servable(entry, cmap):
        if not ok(cand):
            continue
        pin = (prices.get(cand) or (None, None))[0]
        key = (pin if pin is not None else float("inf"), cand)
        if best is None or key < best[0]:
            best = (key, cand)
    return best[1] if best else None


def _explicit_name(entry, mid):
    return mid in {a["name"] for a in entry.get("aliases") or ()}


def resolve_roles(entry, roles, *, saved=False, cmap=None, live=None):
    """Resolve `roles` (a pick may be blank = the wrapper's own default) to effective ids, one row per role, and the
    launch notices for healed roles. `saved` (a session record) still blocks on unroutable; a broken role without a
    same-source fallback refuses. `live` is a proxy `_check` result (ok ids) — an explicit model_name missing from a
    fresh ok set is proxy_stale and takes its fallback with a notice, never a block. Returns Resolved."""
    if cmap is None:
        cmap = {c["id"]: c for c in catalog(_cached())}
    health = model_health(cmap)
    ps = proxy_status(entry) if entry.get("kind") == "mix" else None
    out, rows, notices = {}, [], []
    blocking = False
    for role in (roles or {}):
        if role not in entry.get("pickable", ()):
            continue
        picked = (roles or {}).get(role)
        picked = picked if isinstance(picked, str) else ""
        own = (entry.get("role_defaults") or {}).get(role)
        if not picked:                                          # blank role: the auto-applied id is the new default
            auto = _auto_roles().get(entry.get("path") or "", {}).get(role)
            if auto and ID_RE.match(auto):
                own = auto
        target = picked or own or ""
        if not target:
            rows.append({"picked": "", "effective": "", "source": route_source(entry, ""), "tier": None,
                         "tier_ok": True, "state": None, "reason": "", "fallback": None, "heal": None, "choices": []})
            continue
        h = health.get((entry["path"], target)) or {"state": "ok", "cls": None, "at": 0, "via": None, "bad": 0}
        state, cls, at, via = h["state"], h.get("cls"), h.get("at") or 0, h.get("via")
        src = route_source(entry, target)
        tier = tier_of(target)
        tier_ok = tier is None or ROLE_TIER.get(role) in (None, tier)
        # live proxy verdict: only an explicit model_name missing from a fresh ok set, while the aliases aren't pending.
        if (entry.get("kind") == "mix" and live and live.get("state") == "ok" and ps
                and not ps.get("aliases_pending") and _explicit_name(entry, target)
                and target not in (live.get("ids") or ())):
            state, cls, at, via = "proxy_stale", None, live.get("at") or 0, "proxy"
        fallback = None
        effective = target
        reason = ""
        if state in ("unroutable", "proxy_stale", "removed"):
            fallback = fallback_for(entry, role, target, cmap, health)
            if fallback:
                if saved:
                    blocking = True
                    reason = "%s = %s is %s" % (role_label(role), target,
                                                "removed from your key" if state == "removed" else state)
                else:
                    effective, reason = fallback, ""
                    notices.append("%s: %s is %s; using %s." % (role_label(role), target, state, fallback))
            else:
                if saved:
                    blocking = True
                    reason = "%s = %s is %s and no same-source fallback exists" % (role_label(role), target, state)
                else:
                    blocking = True
                    reason = "%s = %s is %s; no healthy %s fallback on this wrapper" % (
                        role_label(role), target, state, src or "same-source")
        elif not tier_ok and tier is not None:
            fallback = fallback_for(entry, role, target, cmap, health)
            if fallback and not saved:
                effective, notices = fallback, notices + ["%s: %s is a %s model; using %s." % (
                    role_label(role), target, TIER_LABEL[tier], fallback)]
        out[role] = effective
        rows.append({"picked": picked, "effective": effective, "source": src, "tier": tier, "tier_ok": tier_ok,
                     "state": state, "cls": cls, "at": at, "via": via, "reason": reason, "fallback": fallback,
                     "heal": fallback if effective != target else None, "choices": []})
    return Resolved(out, rows, blocking, notices)


# ---------------------------------------------------------------- live proxy check (P2; decision 9, E5)
_PROXY_LOCK = threading.Lock()
_PROXY_CHECK = {}     # path -> {state, at, ids, started_at, event}
_PROXY_LAST = {}      # path -> (state, frozenset(ids)) fingerprint for the models bump


def _proxy_public(rec):
    return {"state": rec.get("state"), "at": rec.get("at"), "ids": rec.get("ids"),
            "started_at": rec.get("started_at")}


def _proxy_finish(path, rec, state, ids=None):
    with _PROXY_LOCK:
        rec["state"], rec["at"], rec["ids"] = state, time.time(), ids
        rec["event"].set()
        fp = (state, frozenset(ids) if ids is not None else None)
        if _PROXY_LAST.get(path) != fp:
            _PROXY_LAST[path] = fp
            changed = True
        else:
            changed = False
    if changed:
        _models_bump("proxy")


def _proxy_job(entry, rec):
    path = entry["path"]
    try:
        if not (proxy_status(entry) or {}).get("running"):
            _proxy_finish(path, rec, "down")
            return
        master = _read_master(entry["config_dir"])
        code, obj = _proxy_call(entry["port"], "GET", "/v1/models", master, timeout=5)
        if code == 200:
            _proxy_finish(path, rec, "ok", {m.get("id") for m in obj.get("data") or ()
                                            if isinstance(m, dict) and m.get("id")})
        elif code is None:
            _proxy_finish(path, rec, "down")
        else:
            _proxy_finish(path, rec, "failed")
    except Exception:
        _proxy_finish(path, rec, "failed")


def _check_start_locked(entry):
    """Caller holds _PROXY_LOCK. Return the wrapper's record, starting a fresh check when none is running and the last
    result is stale (>= 60 s or a different proxy start); None when a thread cannot start. The Event is created before
    the thread, so a waiter can never miss the wake."""
    path = entry["path"]
    ps = proxy_status(entry) or {}
    started_at = ps.get("started_at")
    cur = _PROXY_CHECK.get(path)
    if cur and cur.get("state") == "running":
        return cur
    if cur and cur.get("started_at") == started_at and (time.time() - cur.get("at", 0)) < 60:
        return cur
    rec = {"state": "running", "at": time.time(), "ids": None, "started_at": started_at,
           "event": threading.Event()}
    _PROXY_CHECK[path] = rec
    th = threading.Thread(target=_proxy_job, args=(entry, rec), name="proxy-check", daemon=True)
    try:
        th.start()
    except Exception:
        _PROXY_CHECK.pop(path, None)
        return None
    return rec


def proxy_check_start(entry):
    """True when a check just started for a scanned mix wrapper (the SPA's one-shot trigger). Never on a poll."""
    if entry is None or entry.get("kind") != "mix" or not isinstance(entry.get("port"), int):
        return False
    with _PROXY_LOCK:
        rec = _check_start_locked(entry)
    return rec is not None and rec.get("state") == "running"


def _peek_check(entry):
    """The cached check result without starting one (read-only): valid only when fresher than 60 s and the same proxy
    start. Used by `api_models()` and `respawn_cmd`, which must never kick off a loopback call."""
    if entry is None or entry.get("kind") != "mix":
        return None
    with _PROXY_LOCK:
        rec = _PROXY_CHECK.get(entry["path"])
    if not rec or rec.get("state") == "running":
        return None
    ps = proxy_status(entry) or {}
    if rec.get("started_at") == ps.get("started_at") and (time.time() - rec.get("at", 0)) < 60:
        return _proxy_public(rec)
    return None


def proxy_check_result(entry, wait=0.0):
    """The cached check result for a mix wrapper, or None. wait=0 only reads the cache (never starts a check); a
    positive wait starts one when the cache is stale in flight and awaits it at most min(wait, 2) s. Never the key,
    never a socket here (the job owns the loopback call)."""
    if entry is None or entry.get("kind") != "mix":
        return None
    if not (wait and wait > 0):
        return _peek_check(entry)
    with _PROXY_LOCK:
        rec = _check_start_locked(entry)
    if rec is None:
        return None
    if rec.get("state") != "running":
        return _proxy_public(rec)
    rec.get("event").wait(min(wait, 2.0))
    with _PROXY_LOCK:
        rec2 = _PROXY_CHECK.get(entry["path"])
    if rec2 is not None and rec2.get("state") != "running":
        return _proxy_public(rec2)
    return None


def proxy_check_status(wrapper):
    """GET /api/models/proxy-check: `wrapper` must be a path this server's own scan returned with kind mix (else
    ModelError -> 400). Starts a check at most and returns {state, at} only — never the returned id set."""
    if not isinstance(wrapper, str) or wrapper not in {w["path"] for w in _cached()}:
        raise ModelError("unknown wrapper (not found by the scan; Refresh in Config → Models)")
    entry = wrapper_entry(wrapper)
    if entry is None or entry["kind"] != "mix":
        raise ModelError("the live proxy check needs a mix wrapper")
    proxy_check_start(entry)
    with _PROXY_LOCK:
        rec = _PROXY_CHECK.get(wrapper)
    if rec is None:
        return {"state": "down", "at": int(time.time())}
    return {"state": rec.get("state"), "at": int(rec.get("at") or time.time())}





# ---------------------------------------------------------------- the env prefix
def role_vars(kind):
    """Every env var the role table of `kind` can set, in ROLES order, deduped."""
    table, out = KIND_ENV.get(kind) or CLAUDE_ENV, []
    for r in ROLE_IDS:
        for v in table.get(r, ()):
            if v not in out:
                out.append(v)
    return out


def env_prefix(roles, kind="mix", plain=False, auto_model=""):
    """[/usr/bin/env, (-u VAR)..., (-u OPENROUTER_API_KEY OR_KEY_CMD=cmd), VAR=id...]: env(1) stops reading options at
    the first NAME=VALUE, so every `-u` (the key pair's included) precedes every assignment. Every role var NOT picked is unset (so Bob's own inherited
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
    if not auto_model:                             # an inherited classifier model must not leak into a launch that sets none
        unset.append(AUTO_MODE_ENV)
    argv = [ENV_BIN]
    for v in unset:
        argv += ["-u", v]
    if kind in ("or-lib", "mix"):
        from . import gateway                      # the saved key reaches only wrappers that read OR_KEY_CMD
        argv += gateway.or_key_env()               # [-u OPENROUTER_API_KEY, OR_KEY_CMD=cmd]: its -u must precede every VAR=id
    argv += ["%s=%s" % kv for kv in sets]
    if auto_model:
        argv.append("%s=%s" % (AUTO_MODE_ENV, auto_model))
    return argv


AUTO_MODE_ENV = "CLAUDE_CODE_AUTO_MODE_MODEL"
AUTO_MODE_MODELS = ("claude-sonnet-5", "claude-haiku-5-5")   # fixed table: ids the auto-mode classifier does not ignore


def _auto_model(entry):
    """The classifier model for a `mix` wrapper: the first AUTO_MODE_MODELS id served as an EXACT litellm model_name
    (never a wildcard), else "". Never for plain or or-lib."""
    if not entry or entry.get("kind") != "mix":
        return ""
    names = {a.get("name") for a in entry.get("aliases") or []}
    return next((m for m in AUTO_MODE_MODELS if m in names), "")


# ---------------------------------------------------------------- the launch record (bob/mix.json)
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


def save_session_roles(sid, wrapper, roles):
    """Replace `sid`'s record with the user's resume-time picks (wrapper + roles), keeping its `cwd`/`parent`/`at`
    and stamping `repicked`. Unlike `record_session` (first-write-wins, which `_propagate_mix` relies on), this is the
    deliberate re-pick: the one write a resume makes to an existing record. Validates exactly like a launch pick."""
    entry, clean = validate(wrapper, roles, resume=True)
    now = int(time.time())

    def mut(d):
        s = d.setdefault("sessions", {})
        if not isinstance(s, dict):
            s = d["sessions"] = {}
        old = s.get(sid)
        if isinstance(old, dict):
            rec = dict(old, wrapper=entry["path"], roles=clean, repicked=now)
        else:
            rec = {"wrapper": entry["path"], "roles": clean, "cwd": "", "at": now, "repicked": now}
        s[sid] = rec
    store._update_json(config.MIX_FILE, mut)
    return {"wrapper": entry["path"], "roles": clean}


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
    roles = r["roles"] if isinstance(r.get("roles"), dict) else {}
    return {"wrapper": r["wrapper"], "name": os.path.basename(r["wrapper"]),
            "roles": roles, "labels": {role: role_label(role) for role in roles}}


def pane_mix(sid):
    """{wrapper, roles, sid} to hang on a pane that runs `sid` (copied to every id the pane later runs), or None."""
    r = mix_record(sid)
    if not r or not isinstance(r.get("wrapper"), str) or not isinstance(r.get("roles"), dict):
        return None
    return {"wrapper": r["wrapper"], "roles": dict(r["roles"]), "sid": sid}


def _rec_roles(rec):
    wrapper, roles = rec.get("wrapper"), rec.get("roles")
    if not isinstance(wrapper, str) or not isinstance(roles, dict):
        raise ModelError("the launch record for this session is corrupt")
    clean = {}
    for r, m in roles.items():
        if r not in ROLE_IDS or not isinstance(m, str) or not ID_RE.match(m):
            raise ModelError("the launch record for this session is corrupt")
        clean[r] = m
    return clean


def _settings_args(entry):
    own = entry.get("own_settings", True)
    if entry.get("kind") != "mix" or own:
        return own, None
    settings = gateway_settings_path(entry)
    if settings is None and entry.get("bg_parity") == "wrapper":
        return True, None  # let the wrapper add its own gateway settings
    return False, settings


def _resume_roles(entry, rec):
    """The record's roles apply only to the wrapper that was recorded; every other resume starts blank."""
    return _rec_roles(rec) if rec and rec.get("wrapper") == entry["path"] else {}


def _resume_argv(sid, entry, rec):
    roles = _resume_roles(entry, rec)
    bad = unpicked_blocked_defaults(entry, roles)
    if bad:
        role, label = next(iter(bad.items()))
        raise ModelError("%s: %s%s" % (role_label(role), label, RESUME_PICK_HINT))
    live = proxy_check_result(entry, wait=2.0) if entry["kind"] == "mix" else None
    res = resolve_roles(entry, roles, saved=True, live=live)
    if res.blocking:
        row = next((r for r in res.rows if r.get("reason")), None)
        if row and row.get("fallback"):
            raise ModelError("%s — use %s instead%s" % (row["reason"], row["fallback"], RESUME_PICK_HINT))
        raise ModelError("%s%s" % ((row["reason"] if row else "no healthy model for this session"), RESUME_PICK_HINT))
    roles = res.roles
    path, kind = entry["path"], entry["kind"]
    if kind == "plain":
        argv = (env_prefix(roles, "plain", plain=True) if roles else []) + [PLAIN, "--resume", sid]
    elif kind == "or-lib" and path == gateway.or_launcher()[0] and not roles:
        argv = gateway.wrap_launcher(path) + ["--resume", sid]
    else:
        argv = env_prefix(roles, kind, auto_model=_auto_model(entry)) + [path, "--resume", sid]
    own, settings = _settings_args(entry)
    return gateway.add_session_flags(argv, kind != "plain", own, settings=settings)


def resume_argv_for(sid):
    """Resume a picker record with its saved roles, preserving the legacy direct-call contract."""
    rec = mix_record(sid)
    if rec is None:
        return None
    clean = _rec_roles(rec)
    wrapper = rec["wrapper"]
    if wrapper != PLAIN and _read_wrapper(wrapper) is None and not os.path.exists(wrapper):
        raise ModelError("wrapper %s is missing; Recreate it in Config → Models" % wrapper, recreate=wrapper)
    entry = wrapper_entry(wrapper)
    if entry is None:
        raise ModelError("%s is no longer a recognised Claude wrapper" % wrapper)
    bad = unpicked_blocked_defaults(entry, clean)
    if bad:
        role, label = next(iter(bad.items()))
        raise ModelError("%s: %s%s" % (role_label(role), label, RESUME_PICK_HINT))
    live = proxy_check_result(entry, wait=2.0) if entry["kind"] == "mix" else None
    res = resolve_roles(entry, clean, saved=True, live=live)
    if res.blocking:
        row = next((r for r in res.rows if r.get("reason")), None)
        if row and row.get("fallback"):
            raise ModelError("%s — use %s instead%s" % (row["reason"], row["fallback"], RESUME_PICK_HINT))
        raise ModelError("%s%s" % ((row["reason"] if row else "no healthy model for this session"), RESUME_PICK_HINT))
    clean = res.roles
    argv = env_prefix(clean, entry["kind"], plain=wrapper == PLAIN, auto_model=_auto_model(entry)) + [wrapper, "--resume", sid]
    own, settings = _settings_args(entry)
    return gateway.add_session_flags(argv, entry["kind"] != "plain", own, settings=settings)


# ---------------------------------------------------------------- wrappers: scan and classify
SCAN_TTL, SCAN_MAX_FILES, WRAPPER_MAX_BYTES = 60, 4000, 64 * 1024
_SKIP_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/System", "/usr/libexec")
_EXEC_RE = re.compile(r'(\bexec\b[^\n]*\bclaude\b|\bclaude\s+(?:"\$@"|--settings(?:\s|=)|\$\{GWARGS\[@\])|"?\$\{?claude_bin\b)')
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+$")           # `=`/whitespace in a path would break `env` (L1)
_CFG_DIR_RE = re.compile(r'\$\{?HOME\}?/\.config/([A-Za-z0-9._-]+)')
_OWN_SETTINGS_RE = re.compile(r"""(^|[\s("'])--settings\b""", re.M)
GATEWAY_SENTINEL = "gateway-settings-if-absent"
_BETAS_RE = re.compile(r'CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS="\$\{CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS:-([01])\}"')
_PORT_RE = re.compile(r'PORT="?\$\{[A-Z_]+:-(\d{2,5})\}"?')
_SCAN = {"at": 0.0, "list": [], "thread": None, "sig": None}
_SCAN_LOCK = threading.Lock()


def _reset_scan():
    with _SCAN_LOCK:
        _SCAN.update(at=0.0, list=[], thread=None, sig=None)


def plain_entry():
    """The pseudo-wrapper for plain `claude`: Anthropic ids only, every role pickable."""
    return {"path": PLAIN, "name": PLAIN, "label": "claude (Anthropic, per-role models)", "kind": "plain", "created": False, "uses_litellm": False,
            "roles": {r: "overridable" for r in ROLE_IDS}, "pickable": list(ROLE_IDS),
            "providers": [gateway.ANTHROPIC], "config_dir": None, "aliases": [], "port": None,
            "proxy_in_pane": False, "own_settings": False, "catch_all": None}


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
    """(aliases, catch_all) from a LiteLLM yaml's model_list; ([], None) when unreadable. A tiny line scan, not a
    YAML parser. Each alias `{name, provider, upstream, has_key, route}`: `provider` is the entry's api_base host
    (openrouter.ai = openrouter), `has_key` is whether an api_key line is present (a bool, never the value), and
    `route` is the class that host+model+key imply -- claude (anthropic/<id>, no api_base, no key), openrouter
    (api_base host *.openrouter.ai), else None (never a key, header or URL stored). The `anthropic/*` catch-all is
    returned separately, not as an alias, so consumers keep iterating explicit model_names only."""
    out, catch_all = [], None

    def entry_of(cur):
        name = cur.get("name")
        if not name:
            return None
        m = cur.get("model") or name
        up = m[len("anthropic/"):] if m.startswith("anthropic/") else m
        host = re.sub(r"^https?://", "", cur.get("api_base") or "").split("/")[0].split(":")[0]
        has_key = bool(cur.get("api_key"))
        is_openrouter = host == "openrouter.ai" or host.endswith(".openrouter.ai")
        provider = gateway.OPENROUTER if is_openrouter else gateway.ANTHROPIC
        if is_openrouter:
            route = "openrouter"
        elif m.startswith("anthropic/") and not cur.get("api_base") and not has_key:
            route = "claude"
        else:
            route = None
        return {"name": name, "upstream": up if ID_RE.match(up) else "",
                "provider": provider, "has_key": has_key, "route": route}

    try:
        if os.path.getsize(path) > 256 * 1024:
            return out, catch_all
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return out, catch_all
    cur, in_list = None, False

    def flush():
        nonlocal catch_all
        if cur is None:
            return
        e = entry_of(cur)
        if e is None:
            return
        if e["name"] == "anthropic/*":
            catch_all = e
        elif "*" not in e["name"] and ID_RE.match(e["name"]):
            out.append(e)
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
            for key in ("model", "api_base", "api_key"):
                mm = re.search(r'(?<![\w])%s:\s*["\']?([^"\'\s,}]+)' % key, s)
                if mm:
                    cur[key] = mm.group(1)
    flush()
    return out, catch_all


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
    own = {}                                                  # the wrapper's own default per role (current mapping)
    for r in ROLE_IDS:
        mid = next((d for d in (_role_default(text, v) for v in (KIND_ENV.get(kind) or CLAUDE_ENV)[r]) if d), None)
        if mid:
            own[r] = mid
    betas = _BETAS_RE.search(text)
    aliases, catch_all = (_parse_aliases(os.path.join(cdir, "litellm.yaml")) if cdir else ([], None))
    return {"path": path, "name": name, "kind": kind, "created": created, "uses_litellm": uses_litellm,
            "roles": roles, "pickable": pickable,
            "role_defaults": own,
            "providers": {"mix": [gateway.ANTHROPIC, gateway.OPENROUTER], "or-lib": [gateway.OPENROUTER]}.get(kind, []),
            "config_dir": cdir, "aliases": aliases, "catch_all": catch_all,
            "port": int(pm.group(1)) if pm else None,
            "proxy_in_pane": uses_litellm and "nohup" in text and "setsid" not in text and "set -m" not in text,
            "own_settings": bool(_OWN_SETTINGS_RE.search(text)) and GATEWAY_SENTINEL not in text,
            "betas_default": betas.group(1) if betas else None,
            "bg_parity": ("wrapper" if GATEWAY_SENTINEL in text else "tracker") if kind == "mix" else None}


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


def passes_own_settings(path):
    """True when the wrapper script passes its own `--settings` to claude (Bob's --settings would replace it,
    last wins). True also when unreadable: never risk dropping a wrapper's settings."""
    text = _read_wrapper(path) if isinstance(path, str) and path else None
    return True if text is None else bool(_OWN_SETTINGS_RE.search(text)) and GATEWAY_SENTINEL not in text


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
                if e.name in seen or e.name.endswith(".ai-tracker.bak"):
                    continue                       # models.upgrade's one-time copy of a created wrapper: never a launcher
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
    sig = hashlib.sha1(json.dumps(sorted(
        (w["path"], w.get("kind"), w.get("port"),
         sorted(a.get("name", "") for a in w.get("aliases", []) if isinstance(a, dict)))
        for w in res)).encode()).hexdigest()
    with _SCAN_LOCK:
        _SCAN.update(at=time.time(), list=res, sig=sig)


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


def default_wrapper(wrappers, raw=None):
    """config.MIX_WRAPPER resolved against the scan: PLAIN, or the matching scanned path, else "" (today's behaviour).
    It only SELECTS among scanned entries -- a configured path that was never scanned is ignored."""
    raw = os.path.expanduser(((config.MIX_WRAPPER if raw is None else raw) or "").strip())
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
def _serves(kind, names, mid, c):
    """Can a wrapper of `kind` (with proxy alias `names`) serve model id `mid` (catalog entry `c`)? ONE policy for
    validate() and the picker's per-wrapper `servable` list. A blocked or pending id is served by nobody."""
    if c and (c.get("blocked") or c.get("pending")):
        return False
    if kind == "plain":
        return bool(c and c["provider"] == gateway.ANTHROPIC and mid.startswith("claude-"))
    if kind == "mix":
        return mid in names or bool(c and c["provider"] == gateway.ANTHROPIC and mid.startswith("claude-"))
    if kind == "or-lib":
        return bool(c and c["provider"] == gateway.OPENROUTER)
    return False


def _servable(entry, cmap):
    names = [a["name"] for a in entry["aliases"]]
    ids = ([a["name"] for a in entry["aliases"] if not (cmap.get(a["name"]) or {}).get("blocked")
            and _alias_state(a, cmap) == "ok"] if entry["kind"] == "mix" else [])
    # One of THIS wrapper's aliases is judged only by its alias state, never re-admitted as a catalog id.
    bad = ({a["name"] for a in entry["aliases"] if _alias_state(a, cmap) != "ok"} if entry["kind"] == "mix" else set())
    return ids + [i for i, c in cmap.items() if i not in ids and i not in bad and _serves(entry["kind"], set(names), i, c)]


def _default_states(entry, cmap):
    """{role: (state, label)} for every pickable role of a mix wrapper with its own default, state in
    {"ok", "blocked", "pending"}: a blank role launches on that default. Non-mix -> {}."""
    out = {}
    if entry.get("kind") != "mix":
        return out
    aliases = {a["name"]: a for a in entry.get("aliases") or ()}
    for role in entry.get("pickable") or ():
        own = (entry.get("role_defaults") or {}).get(role)
        if not own:
            continue
        a, c = aliases.get(own), cmap.get(own)
        if a is not None:
            state = _alias_state(a, cmap)
            up = a.get("upstream") or "an unknown model"
            label = "%s (%s \u2192 %s)" % (DEFAULT_OFF_KEY, own, up)
        else:
            state = "blocked" if c and c.get("blocked") else "pending" if c and c.get("pending") else "ok"
            label = "%s (%s)" % (DEFAULT_OFF_KEY, own)
        out[role] = (state, label)
    return out


def blocked_defaults(entry, cmap):
    """{role: label} of a mix wrapper's pickable roles whose OWN default (used when the role is left blank) routes to an
    OpenRouter model the key no longer lists. A pending (listing not loaded) default is the current mapping: allowed."""
    return {r: label for r, (state, label) in _default_states(entry, cmap).items() if state == "blocked"}


def unpicked_blocked_defaults(entry, roles, cmap=None):
    """THE effective-defaults check (launch, re-pick save, every resume): {role: label} of `entry`'s roles left blank in
    `roles` whose own wrapper default routes to a model the key no longer lists. Pending (listing cold) is allowed."""
    if entry.get("kind") != "mix":
        return {}
    if cmap is None:
        cmap = {c["id"]: c for c in catalog(_cached())}
    return {r: label for r, label in blocked_defaults(entry, cmap).items() if not (roles or {}).get(r)}


def _servable_tiers(entry, cmap, or_tiers):
    aliases = {a["name"]: a for a in entry.get("aliases", ())}
    out = {}
    for mid in _servable(entry, cmap):
        alias = aliases.get(mid)
        out[mid] = (tier_of(mid, or_tiers) if not alias or mid.startswith("claude-")
                    else tier_of(alias.get("upstream", ""), or_tiers))
    return out


def _servable_by_role(entry, servable, tiers, pinned=None):
    """{role: [ids]}: the ids this wrapper serves that the user already mapped to that role (first, in mapping order;
    whatever their tier), then the ids of the role's tier. Supervisor: everything. A role the wrapper can't pick: []."""
    pinned = pinned or {}
    out = {}
    for role in ROLE_IDS:
        if role not in entry.get("pickable", ()):
            out[role] = []
            continue
        mine = [mid for mid in pinned.get(role, ()) if mid in servable]
        out[role] = mine + [mid for mid in servable if mid not in mine and (
            ROLE_TIER[role] is None or tiers.get(mid) == ROLE_TIER[role]
            or (TIER_UNCLASSIFIED_IN_EVERY_TIER and tiers.get(mid) is None))]
    return out


def validate(wrapper, roles, check_defaults=True, *, resume=False, live=None):
    """Validate a scanned wrapper and roles; resume skips only the new-launch saved-key requirement."""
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
    if not resume and entry["kind"] != "plain" and not _or_enabled():
        raise ModelError("OpenRouter is off — save your OpenRouter key in Config → Server to launch %s" % entry["name"])
    cat = {c["id"]: c for c in catalog(_cached())}
    names = {a["name"] for a in entry["aliases"]}
    mapping = None
    clean = {}
    for role, mid in roles.items():
        if role not in ROLE_IDS:
            raise ModelError("unknown role %r" % str(role)[:40])
        if mid in ("", None):
            continue
        if not isinstance(mid, str) or not ID_RE.match(mid):
            raise ModelError("%r is not a valid model id" % str(mid)[:80])
        if role not in entry["pickable"]:
            raise ModelError("%s cannot pick the %s role" % (entry["name"], role_label(role)))
        c = cat.get(mid)
        if c and c.get("blocked"):
            raise ModelError("%s is blocked: %s" % (mid, c["blocked_reason"]))
        alias = next((a for a in entry["aliases"] if a["name"] == mid), None)
        st = _alias_state(alias, cat) if alias and entry["kind"] == "mix" else "ok"
        if st == "blocked":
            raise ModelError("%s routes to %s, which was %s" % (mid, alias.get("upstream") or "an unknown model", REMOVED))
        if (c and c.get("pending")) or st == "pending":
            if mapping is None:
                mapping = current_mapping(_cached() + [entry])
            if not _pinned(role, mid, mapping):  # a saved mapping still launches while the key's listing loads
                raise ModelError("%s: your OpenRouter key's model list isn't loaded yet — open Config → Models or "
                                 "try again in a moment" % mid)
            c = dict(c, pending=False) if c else c
        ok = _serves(entry["kind"], names, mid, c)
        if not ok and entry["kind"] == "mix" and c and c["provider"] == gateway.OPENROUTER:
            raise ModelError("%s is not in %s's proxy — Sync models in Config → Models" % (mid, entry["name"]))
        if not ok:
            raise ModelError("%s is not available on %s" % (mid, entry["name"]))
        classified = mid if not alias or mid.startswith("claude-") else alias.get("upstream", "")
        reason = _tier_mismatch(role, tier_of(classified))
        if reason:
            if mapping is None:                  # only computed on a mismatch: the common launch stays one read
                mapping = current_mapping(_cached() + [entry])
            if not _pinned(role, mid, mapping):  # the user's existing mapping always stands
                raise ModelError("%s is %s" % (mid, reason))
        clean[role] = mid
    if check_defaults:
        for role, label in unpicked_blocked_defaults(entry, clean, cat).items():
            raise ModelError("%s: %s" % (role_label(role), label))
    if clean:
        res = resolve_roles(entry, clean, saved=False, cmap=cat, live=live)
        if res.blocking:
            first = next((r for r in res.rows if r.get("reason")), None)
            raise ModelError(first["reason"] if first else "no healthy model for this pick")
        clean = res.roles
    return entry, clean


_LIVE_PORT_LOCK = threading.Lock()
_LIVE_PORT_CACHE = {}  # (pid, verified process start) -> (last attempt, matched port or None)


def _live_port(pid, proc_start):
    """Read only an established loopback peer matching a scanned mix port."""
    from .providers import claude
    if type(pid) is not int or not proc_start:
        return None
    with _LIVE_PORT_LOCK:
        ports = {w.get("port") for w in _cached() if w.get("kind") == "mix" and w.get("port")}
        if not ports or claude._ps_lstart(pid) != proc_start:
            return None
        key, now = (pid, proc_start), time.monotonic()
        old = _LIVE_PORT_CACHE.get(key)
        if old and (old[1] is not None or now - old[0] < 30):
            return old[1] if old[1] in ports else None
        rc, out, _ = update._run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:ESTABLISHED", "-Fn"], 3,
                                 cwd=os.path.expanduser("~"))
        port = None
        if rc == 0:
            for line in out.decode("utf-8", "replace").splitlines():
                if not line.startswith("n") or "->" not in line:
                    continue
                peer = line.rsplit("->", 1)[-1]
                m = re.fullmatch(r"(?:127\.0\.0\.1|\[::1\]):(\d+)", peer)
                if m and int(m.group(1)) in ports:
                    port = int(m.group(1))
                    break
        _LIVE_PORT_CACHE[key] = (now, port)
        return port


def _route_class(route):
    if not route:
        return ""
    provider, credential = route.get("provider"), route.get("credential")
    if provider == "anthropic":
        return "plain"
    if provider == "customEndpoint" and credential == "login":
        return "mix"
    if provider == "customEndpoint" and credential == "token":
        return "or-lib"
    return ""


def public_wrapper(info):
    if not info:
        return None
    return {k: info.get(k, "") for k in ("name", "path", "kind", "source", "confidence", "note", "error")}


def _wrapper_info(entry, source, confidence, note, error=""):
    return {"name": entry.get("name", ""), "path": entry.get("path", ""), "kind": entry.get("kind", ""),
            "source": source, "confidence": confidence, "note": note, "error": error}


def _alias_pick(candidates, path):
    from .providers import claude
    names = claude.session_models(path) if path else set()
    hits = [w for w in candidates if names.intersection(a.get("name") for a in w.get("aliases", []) if isinstance(a, dict))]
    return hits[0] if len(hits) == 1 else None


def _live_pick(candidates, sid):
    from .providers import claude
    for row in claude.running_sessions():
        if row.get("id") == sid:
            port = _live_port(row.get("pid"), row.get("procStart"))
            hit = next((w for w in candidates if w.get("port") == port and port is not None), None)
            if hit:
                return hit
    return None


def wrapper_for(sid, model=None):
    """Resolve the launch wrapper from bounded transcript evidence, without writing state."""
    from .providers import claude
    try:
        path, rec = claude.find_session(sid), mix_record(sid)
        if not path and rec is None:
            return None
        head, seen, first_valid = claude._head_route(path) if path else (None, False, False)
        tail = claude._tail_scan(path) if path else {}
        route = head if _route_class(head) else tail.get("route")
        cls = _route_class(route)
        source = "route" if route is head and head else "route-late" if route else "model"
        recorded = rec.get("wrapper") if rec else None
        if isinstance(recorded, str) and recorded != PLAIN and cls != "plain" and _read_wrapper(recorded) is None and not os.path.exists(recorded):
            info = _wrapper_info({"name": os.path.basename(recorded), "path": recorded}, source, "exact",
                                 "Launch wrapper is missing; pick another wrapper when resuming.",
                                 "wrapper %s is missing; Recreate it in Config → Models or pick another wrapper" % os.path.basename(recorded))
            info["recreate"] = recorded
            return info
        wrappers = discover()
        cands = sorted((w for w in wrappers if w.get("kind") == cls), key=lambda w: (w.get("port") or 65536, w["path"]))
        note = "Identified from the session route."
        gateway_guess = False
        if cls == "plain":
            entry, confidence = plain_entry(), "exact"
        elif cls in ("mix", "or-lib"):
            if not cands:
                return _wrapper_info({}, source, "guess", "Pick a wrapper when you resume.",
                                     "no %s is installed" % ("LiteLLM wrapper" if cls == "mix" else "OpenRouter launcher"))
            entry, confidence = None, "inferred"
            if isinstance(recorded, str):
                entry = next((w for w in cands if w["path"] == recorded), None)
                if entry:
                    source, confidence, note = "route", "exact", "Identified by the route and launch record."
            if entry is None and cls == "or-lib":
                entry = next((w for w in cands if w["path"] == gateway.or_launcher()[0]), None)
            if entry is None and len(cands) == 1:
                entry = cands[0]
            if entry is None and cls == "mix":
                if route is head and first_valid:
                    entry = _live_pick(cands, sid)
                    if entry:
                        source, confidence, note = "live", "exact", "Identified from the live loopback connection."
                if not entry:
                    entry = _alias_pick(cands, path)
                    if entry:
                        source, confidence, note = "alias", "inferred", "Inferred from a unique model alias."
            if entry is None:
                default = default_wrapper(wrappers)
                entry = next((w for w in cands if w["path"] == default), None)
                source = "default" if entry else "port-order"
                entry, confidence = entry or cands[0], "guess"
        else:
            mixes = sorted((w for w in wrappers if w.get("kind") == "mix"), key=lambda w: (w.get("port") or 65536, w["path"]))
            entry = _live_pick(mixes, sid) if mixes and path and claude.route_absence_proven(path) else None
            if entry:
                source, confidence, note = "live", "exact", "Identified from the live loopback connection."
            else:
                entry = _alias_pick(mixes, path)
                if entry:
                    source, confidence, note = "alias", "inferred", "Inferred from a unique model alias."
                else:
                    from . import term_gate
                    try:
                        launcher = gateway.launcher(gateway.gateway_of(model or term_gate.session_model(sid)))
                    except gateway.GatewayError as exc:
                        return _wrapper_info({}, "model", "guess", "Pick a wrapper when you resume.", str(exc))
                    entry = plain_entry() if launcher == PLAIN else (wrapper_entry(launcher) or {"path": launcher, "name": os.path.basename(launcher), "kind": "or-lib"})
                    gateway_guess = bool(launcher != PLAIN and path and claude.route_absence_proven(path))
                    source, confidence, note = "model", "guess", "Guessed from the session's model."
        if source == "route-late" and confidence == "exact":
            confidence = "inferred"
        latest = _route_class(tail.get("route"))
        if head and _route_class(head) and latest and latest != _route_class(head):
            note += " Last resumed on %s." % {"plain": "plain claude", "mix": "a LiteLLM wrapper", "or-lib": "an OpenRouter launcher"}[latest]
        if isinstance(recorded, str) and recorded != entry.get("path"):
            note += " Launch record names %s." % os.path.basename(recorded)
        if confidence == "guess" and not gateway_guess:
            note += " Pick the wrapper when you resume."
        info = _wrapper_info(entry, source, confidence, note)
        info["silent_gateway"] = gateway_guess
        return info
    except Exception:
        return _wrapper_info({}, "model", "guess", "Pick a wrapper when you resume.", "Unable to determine the session wrapper")


# List labels are resolved off the request thread. Detail remains authoritative for resume.
WL_MAX, WL_BATCH, WL_RETRY_S, WL_SEED_S = 1024, 32, 60, 30
_WL = collections.OrderedDict()       # sid -> resolved public value and its inputs
_WL_Q = collections.OrderedDict()     # sid -> (model, input key)
_WL_ACTIVE = {}                       # sid -> (input key, unique worker token)
_WL_LOCK = threading.Lock()
_WL_THREAD = {"t": None}


def _wl_key(mtime, model, rec):
    return (int(mtime or 0), model or "", json.dumps(rec, sort_keys=True) if rec else "",
            _SCAN.get("sig"), config.MIX_WRAPPER or "", config.OPENROUTER_LAUNCHER or "")


def _wl_start_locked():
    if _WL_THREAD["t"] is None:
        thread = threading.Thread(target=_wl_worker, name="wrapper-label", daemon=True)
        _WL_THREAD["t"] = thread
        try:
            thread.start()
        except Exception:
            _WL_THREAD["t"] = None
            raise


def wrapper_label(sid, model, mtime, rec):
    """Return a resolved public label without resolving or reading files on the list thread."""
    try:
        if not sid:
            return None
        key, now = _wl_key(mtime, model, rec), time.time()
        with _WL_LOCK:
            entry = _WL.get(sid)
            if entry:
                _WL.move_to_end(sid)
                if entry["key"] is None and now - entry["at"] <= WL_SEED_S:
                    entry["key"] = key
                if entry["key"] == key and now < entry["until"]:
                    _WL_Q.pop(sid, None)
                    if _WL_ACTIVE.get(sid, (key,))[0] != key:
                        _WL_ACTIVE.pop(sid, None)
                    return entry["pub"]
            if _WL_ACTIVE.get(sid, (None,))[0] == key:
                _WL_Q.pop(sid, None)  # the caller returned to the in-flight input
            else:
                _WL_Q[sid] = (model, key)
                _WL_Q.move_to_end(sid)
                while len(_WL_Q) > WL_MAX:
                    _WL_Q.popitem(last=False)
            if _WL_Q:
                _wl_start_locked()
            return entry["pub"] if entry else None
    except Exception:
        return None


def remember_wrapper(sid, pub):
    """Seed a fresh detail result, so the next list can adopt it without another resolve."""
    if not sid:
        return
    try:
        now = time.time()
        pub = public_wrapper(pub)
        until = float("inf") if pub is None or pub.get("confidence") == "exact" else now + WL_RETRY_S
        with _WL_LOCK:
            _WL_ACTIVE.pop(sid, None)  # an older in-flight result cannot overwrite the seed
            _WL_Q.pop(sid, None)
            _WL[sid] = {"key": None, "pub": pub, "until": until, "at": now}
            _WL.move_to_end(sid)
            while len(_WL) > WL_MAX:
                _WL.popitem(last=False)
    except Exception:
        pass


def _wl_worker():
    while True:
        with _WL_LOCK:
            if not _WL_Q:
                _WL_THREAD["t"] = None
                return
            batch = []
            for _ in range(min(WL_BATCH, len(_WL_Q))):
                sid, (model, key) = _WL_Q.popitem(last=False)
                token = object()
                _WL_ACTIVE[sid] = (key, token)
                batch.append((sid, model, key, token))
        for sid, model, key, token in batch:
            try:
                pub = public_wrapper(wrapper_for(sid, model))
                now = time.time()
                until = float("inf") if pub is None or pub.get("confidence") == "exact" else now + WL_RETRY_S
                with _WL_LOCK:
                    if _WL_ACTIVE.get(sid) == (key, token):
                        _WL_ACTIVE.pop(sid, None)
                        if sid not in _WL_Q:
                            _WL[sid] = {"key": key, "pub": pub, "until": until, "at": now}
                            _WL.move_to_end(sid)
                            while len(_WL) > WL_MAX:
                                _WL.popitem(last=False)
            except Exception:
                with _WL_LOCK:
                    if _WL_ACTIVE.get(sid) == (key, token):
                        _WL_ACTIVE.pop(sid, None)


def _wl_drain():
    """Test hook: finish any worker, then resolve any remaining queued labels synchronously."""
    with _WL_LOCK:
        thread = _WL_THREAD["t"]
    if thread and thread is not threading.current_thread():
        thread.join()
    _wl_worker()


def _resume_from_info(sid, info, rec, gateway_path=None):
    if gateway_path is not None:
        if not isinstance(gateway_path, str):
            raise ModelError("resume_gateway_path must be a string")
        if not info or not info.get("silent_gateway"):
            current = (info or {}).get("path") or "unavailable"
            raise GatewayMismatch("The displayed gateway %s no longer matches the resolved wrapper %s" % (gateway_path, current))
        current = gateway.launcher(gateway.OPENROUTER)
        if current != gateway_path:
            raise GatewayMismatch("The displayed gateway %s no longer matches the resolved launcher %s" % (gateway_path, current))
        return gateway.add_session_flags(gateway.wrap_launcher(current) + ["--resume", sid], True, passes_own_settings(current))
    if info is None:
        return gateway.add_session_flags([PLAIN, "--resume", sid], False)
    if info.get("error"):
        raise ModelError(info["error"], recreate=info.get("recreate", ""))
    path = info["path"]
    if info.get("silent_gateway"):
        launcher = gateway.launcher(gateway.OPENROUTER)
        return gateway.add_session_flags(gateway.wrap_launcher(launcher) + ["--resume", sid], True, passes_own_settings(launcher))
    if info.get("source") == "model" and path != PLAIN and not (rec and rec.get("wrapper") == path):
        launcher = gateway.launcher(gateway.OPENROUTER)
        if launcher != path:
            raise ModelError("the configured OpenRouter launcher changed; resume again")
        return gateway.add_session_flags(gateway.wrap_launcher(launcher) + ["--resume", sid], True, passes_own_settings(launcher))
    entry = wrapper_entry(path)
    if entry is None:
        raise ModelError("%s is no longer a recognised Claude wrapper" % path)
    return _resume_argv(sid, entry, rec)


def resume_plan(sid, model=None, choice=None, gateway_path=None):
    rec = mix_record(sid)
    if choice is not None:
        if not isinstance(choice, str):
            raise ModelError("resume_wrapper must be a string")
        entry, _ = validate(choice, {}, check_defaults=False, resume=True)
        info = _wrapper_info(entry, "chosen", "exact", "Selected for this resume.")
    else:
        info = wrapper_for(sid, model)
    return _resume_from_info(sid, info, rec, gateway_path=gateway_path), info


def repick_kind(info):
    """(kind, note) for a resume-time model re-pick. `kind` is the wrapper class the session's route puts it in, or
    empty when picks cannot be saved for it: no resolved wrapper, a guessed Gateway=OpenRouter launcher, a missing
    launch wrapper, or a wrapper kind with no role env table. Server-owned policy (conventions rule 5): the SPA only
    compares a chosen wrapper's `kind` to this."""
    if not info:
        return "", "Unable to determine this session's wrapper"
    if info.get("silent_gateway"):
        return "", "This session's wrapper was guessed; models can't be saved"
    if info.get("error"):
        return "", ("Recreate the wrapper first" if info.get("recreate") else str(info["error"]))
    if info.get("source") == "model" and (info.get("path") or "") != PLAIN:
        return "", "This session's wrapper is guessed; models can't be saved"
    kind = info.get("kind") or ""
    if kind not in KIND_ENV:
        return "", "This session's wrapper cannot pick models"
    return kind, ("Switching models re-reads the whole conversation uncached on the next turn; "
                  "a smaller-context model may not fit a long session.")


def resume_defaults(info, sid):
    """{"default_blocked": {role: label}, "defaults_pending": bool} for resuming `sid` on the resolved wrapper `info`:
    the roles the resume would leave on the wrapper's own default (record roles count only when the record names this
    wrapper) — exactly what _resume_argv refuses on. Mix wrappers only; anything else is empty. Never raises."""
    out = {"default_blocked": {}, "defaults_pending": False}
    if not info or info.get("error") or info.get("silent_gateway") or info.get("kind") != "mix":
        return out
    entry = wrapper_entry(info.get("path") or "")
    if entry is None:
        return out
    try:
        roles = _resume_roles(entry, mix_record(sid))
    except ModelError:
        return out
    cmap = {c["id"]: c for c in catalog(_cached())}
    st = _default_states(entry, cmap)
    out["default_blocked"] = {r: label for r, (state, label) in st.items() if state == "blocked" and not roles.get(r)}
    out["defaults_pending"] = any(state == "pending" and not roles.get(r) for r, (state, _l) in st.items())
    return out


def _default_launch():
    """(wrapper, roles, notices) from config.MIX_WRAPPER/MIX_ROLES for a launch that named neither, else
    (None, None, []). PLAIN with no roles is today's launcher. A configured default the wrapper cannot serve is
    dropped with a notice, never fatal; a blocked/removed default takes its same-source fallback with a notice, and
    refuses when no fallback exists; a servable role whose id is unhealthy takes its same-source fallback with a
    notice; a broken role with no fallback refuses, naming it."""
    wrapper = default_wrapper(_cached())
    if not wrapper:
        return None, None, []
    entry = wrapper_entry(wrapper)
    if entry is None:
        return None, None, []
    picks = role_defaults()
    if wrapper == PLAIN and not picks:
        return None, None, []
    if entry["kind"] != "plain" and not _or_enabled():
        return None, None, []                     # no key: today's launcher
    cmap = {c["id"]: c for c in catalog(_cached())}
    names = {a["name"] for a in entry.get("aliases") or ()}
    kept = {}
    extra_notices = []
    for role, mid in picks.items():
        if not mid:
            continue
        c = cmap.get(mid)
        alias = next((a for a in entry.get("aliases") or () if a["name"] == mid), None)
        st = _alias_state(alias, cmap) if alias and entry["kind"] == "mix" else "ok"
        if (c and c.get("blocked")) or st == "blocked":
            kept[role] = mid                     # removed/alias-blocked: resolve_roles heals it with a notice (or blocks)
            continue
        if (c and c.get("pending")) or st == "pending":
            c = dict(c, pending=False) if c else c   # a pending pick still launches while the listing loads
        if not _serves(entry["kind"], names, mid, c):
            extra_notices.append("%s: %s is not servable on this wrapper; using the wrapper default." % (role_label(role), mid))
            continue
        kept[role] = mid
    live = proxy_check_result(entry, wait=2.0) if entry["kind"] == "mix" else None
    res = resolve_roles(entry, kept, saved=False, live=live)
    if res.blocking:
        first = next((r for r in res.rows if r.get("reason")), None)
        raise ModelError(first["reason"] if first else "no healthy model for the configured defaults")
    return wrapper, res.roles, res.notices + extra_notices


def launch_argv(body):
    """None when the request has no wrapper and no roles (the caller keeps today's launcher path); else
    (argv, sid, mix) with argv = env prefix + [wrapper, --session-id, sid]. Raises ModelError. The launch record is NOT
    written here: the caller records it once the pty/shell has actually taken the line (`record_session`)."""
    wrapper, roles = body.get("wrapper"), body.get("roles")
    notices = []
    if wrapper is None and roles in (None, {}):
        # No say from the client: the configured default (MIX_WRAPPER + MIX_ROLES) applies. `wrapper: ""` is the
        # explicit opt-out below; an unusable default falls back to today's launcher rather than refusing every launch.
        wrapper, roles, notices = _default_launch()
    if wrapper in (None, "") and roles in (None, {}):
        return None
    if wrapper in (None, ""):
        raise ModelError("a wrapper is required to pick roles")
    lev = wrapper_entry(wrapper) if isinstance(wrapper, str) else None
    live = proxy_check_result(lev, wait=2.0) if (lev and lev["kind"] == "mix") else None
    entry, clean = validate(wrapper, roles, live=live)
    sid = str(uuid.uuid4())
    own, settings = _settings_args(entry)
    argv = gateway.add_session_flags(
        env_prefix(clean, entry["kind"], plain=entry["kind"] == "plain", auto_model=_auto_model(entry)) + [entry["path"], "--session-id", sid],
        entry["kind"] != "plain", own, settings=settings)
    mix = {"wrapper": entry["path"], "roles": clean, "sid": sid}
    if notices:
        mix["notices"] = notices
    return argv, sid, mix


# ---------------------------------------------------------------- auto-sync (listing thread) and the proxy cycle request
CYCLE_MIN_INTERVAL, CYCLE_MAX_TRIES, CYCLE_RETRY_S = 600, 20, 30
_AUTO_THREAD, _AUTO_LOCK, _LAST_IDS_HASH = None, threading.Lock(), [None]
_CYCLE_LAST, _CYCLE_PENDING, _CYCLE_LOCK, _CYCLE_THREAD = {}, {}, threading.Lock(), None


def _auto_on():
    """BOB_MIX_AUTO_SYNC=0 switches off both the automatic sync and the proxy cycle it can start."""
    return config.env("MIX_AUTO_SYNC", "1") != "0"


def _hash(items):
    return hashlib.sha256("\n".join(sorted(items)).encode()).hexdigest()


def _synced():
    d = store._load_json(config.MIX_FILE, {}).get("synced")
    return d if isinstance(d, dict) else {}


def _record_auto(path, state, error=""):
    def mut(d):
        a = d.setdefault("auto_sync", {})
        if not isinstance(a, dict):
            a = d["auto_sync"] = {}
        a[path] = {"state": state, "at": int(time.time()), "error": error}
    store._update_json(config.MIX_FILE, mut)


def _cycle_record(path, error):
    _record_auto(path, "error", error)


def auto_sync_one(path, reason, cycle=False):
    """One wrapper's automatic alias sync (the listing thread, create, upgrade): sync_aliases with every one of its
    refusals, the outcome recorded in mix.json `auto_sync` and the synced listing/alias hashes written BEFORE any proxy
    cycle is requested. A write that changed the wrapper's alias set while its proxy is running asks for a cycle, but only
    the listing thread passes cycle=True (rule 6: never from a request handler). Never raises."""
    try:
        res = sync_aliases(path)
    except ModelError as e:
        _record_auto(path, "error", str(e))
        return {"error": str(e)}
    except Exception:
        _record_auto(path, "error", "internal error")
        return {"error": "internal error"}
    ah, lh = _hash(res.get("aliases") or []), _listing_hash(_listing()[0])
    prev = (_synced().get(path) or {}).get("aliases")

    def mut(d):
        sy = d.setdefault("synced", {})
        if not isinstance(sy, dict):
            sy = d["synced"] = {}
        sy[path] = {"listing": lh, "aliases": ah}
    store._update_json(config.MIX_FILE, mut)
    _record_auto(path, "ok")
    try:
        e = wrapper_entry(path)
        if cycle and _auto_on() and res.get("written") and prev != ah and e and isinstance(e.get("port"), int) and _port_ready(e["port"]):
            request_proxy_cycle(path, "aliases")
    except Exception:
        pass
    return res


def _listing_hash(ids):
    with _BLOCKED_LOCK:
        seen = list(_BLOCKED_SEEN)
    return _hash(ids) + "|" + _hash(seen)


def on_listing(ids):
    """Called by accounts' listing producer after a SUCCESSFUL listing: only hashes and, when a scanned LiteLLM wrapper
    has not been synced to this listing, starts ONE daemon thread. Never writes on the caller's thread; never raises."""
    global _AUTO_THREAD
    try:
        ih = _hash(ids)
        if _LAST_IDS_HASH[0] is not None and _LAST_IDS_HASH[0] != ih:
            with _BLOCKED_LOCK:
                _BLOCKED_SEEN.clear()                      # a changed listing may mean the guardrail moved
        _LAST_IDS_HASH[0] = ih
        if not _auto_on() or not ids:
            return
        lh = _listing_hash(ids)
        sy = _synced()
        todo = [w["path"] for w in _cached() if w["kind"] == "mix" and w.get("config_dir")
                and (sy.get(w["path"]) or {}).get("listing") != lh]
        if not todo:
            return
        with _AUTO_LOCK:
            if _AUTO_THREAD is not None and _AUTO_THREAD.is_alive():
                return
            _AUTO_THREAD = threading.Thread(target=lambda: [auto_sync_one(p, "listing", cycle=True) for p in todo],
                                            name="auto-sync", daemon=True)
            _AUTO_THREAD.start()
    except Exception:
        pass


_LAST_LISTING_STAMP = [None]


def on_listing_done(body):
    """Called by accounts' listing producer after EVERY stored result (ok or failure; `on_listing` only gets the
    good ones). Bumps the `models` push counter only when the stored (state, ids) actually changed; a repeat does
    nothing. `models` is absent from a bare error body, so ids is empty there and an error→ok or ok→error flips the
    stamp. Never raises."""
    try:
        if not isinstance(body, dict):
            return
        ids = tuple(r.get("id") for r in (body.get("models") or ()) if isinstance(r, dict) and r.get("id"))
        stamp = (body.get("state"), ids)
        if _LAST_LISTING_STAMP[0] != stamp:
            _LAST_LISTING_STAMP[0] = stamp
            _models_bump("listing")
    except Exception:
        pass


def _models_bump(reason):
    """Ask events.py to move its `models` counter (the page refetches models views when it changes). A no-op in the
    single-file bundle, which carries neither events.py nor this module. `reason` is for the P1/P3 callers' logs."""
    ev = sys.modules.get("bob.events")
    if ev is not None and ev.bump_models is not None:
        ev.bump_models()


def _cycle_now():
    return time.time()


def _cycle_try(path, reason):
    from . import agent_cli
    code, _body = agent_cli._agent_launch("litellm", "proxy_cycle", agent_cli._agent_job_proxy_cycle, (path, reason))
    return code


def _cycle_ensure_thread():
    global _CYCLE_THREAD
    with _CYCLE_LOCK:
        if _CYCLE_THREAD is not None and _CYCLE_THREAD.is_alive():
            return

        def loop():
            while True:
                _cycle_drain()
                with _CYCLE_LOCK:
                    if not _CYCLE_PENDING:
                        return
                time.sleep(CYCLE_RETRY_S)
        _CYCLE_THREAD = threading.Thread(target=loop, name="proxy-cycle", daemon=True)
        _CYCLE_THREAD.start()


def request_proxy_cycle(path, reason):
    """Ask the agent-CLI `proxy_cycle` job to stop the wrapper's Bob terminals, restart its proxy and resume them. At most
    once per wrapper per CYCLE_MIN_INTERVAL (a second request inside the window is parked and coalesced to the window's end);
    a busy agent job slot parks the request and retries it every CYCLE_RETRY_S, CYCLE_MAX_TRIES times. Only ever called
    from the auto-sync thread. -> "started" | "deferred"."""
    now = _cycle_now()
    with _CYCLE_LOCK:
        last = _CYCLE_LAST.get(path)
        if path in _CYCLE_PENDING:                       # already parked: coalesce, never run ahead of the drain
            park = True
        elif last is not None and now - last < CYCLE_MIN_INTERVAL:
            _CYCLE_PENDING.setdefault(path, {"reason": reason, "due": last + CYCLE_MIN_INTERVAL, "tries": 0})
            park = True
        else:
            park = False
    if park:
        _cycle_ensure_thread()
        return "deferred"
    if _cycle_try(path, reason) == 202:
        with _CYCLE_LOCK:
            _CYCLE_LAST[path] = now
        return "started"
    with _CYCLE_LOCK:
        _CYCLE_PENDING.setdefault(path, {"reason": reason, "due": now, "tries": 1})
    _cycle_ensure_thread()
    return "deferred"


def _cycle_drain():
    now = _cycle_now()
    with _CYCLE_LOCK:
        items = list(_CYCLE_PENDING.items())
    for path, it in items:
        if it["due"] > now:
            continue
        with _CYCLE_LOCK:
            last = _CYCLE_LAST.get(path)
        if last is not None and now - last < CYCLE_MIN_INTERVAL:
            it["due"] = last + CYCLE_MIN_INTERVAL        # a cycle ran meanwhile: wait out the window
            continue
        code = _cycle_try(path, it["reason"])
        gave_up = False
        with _CYCLE_LOCK:
            if code == 202:
                _CYCLE_PENDING.pop(path, None)
                _CYCLE_LAST[path] = now
            else:
                it["tries"] += 1
                if it["tries"] >= CYCLE_MAX_TRIES:
                    _CYCLE_PENDING.pop(path, None)
                    gave_up = True
        if gave_up:
            _cycle_record(path, "proxy restart deferred — agent job busy")


# ---------------------------------------------------------------- Config -> Models Test (free checks, then a confirmed real test)
TEST_MAX_IDS, TEST_BUDGET_S, TEST_ID_S, TEST_REPEAT_S = 40, 180, 20, 30
TEST_TOKENS = {"in": 20, "out": 8}
HINT_SHELL = ("Launches from your own shell still use the key your launcher script reads (for example a macOS Keychain "
              "item), not the one saved here; update it there too.")
_TEST, _TEST_LOCK, _TEST_THREAD, _TEST_LAST_REAL = {}, threading.Lock(), None, {}


def _read_master(config_dir):
    p = os.path.join(config_dir, "master.key")
    try:
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return ""
        with open(p) as f:
            return f.read().strip()
    except OSError:
        return ""


# These files hold a copy of the proxy master key. Only the path is ever returned or passed in argv.
_GATEWAY_LOCK = threading.Lock()
_GATEWAY_MEMO = {}


def gateway_settings_file(entry):
    """The stable per-wrapper settings path; computing it does not read or write a file."""
    path = entry.get("path")
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    digest = hashlib.sha256(os.path.abspath(path).encode()).hexdigest()[:8]
    return os.path.join(config.GATEWAY_SETTINGS_DIR, os.path.basename(path) + "-" + digest + ".json")


def _gateway_stat(path):
    try:
        st = os.lstat(path)
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode)
    except OSError:
        return None


def gateway_settings_path(entry):
    """Create or refresh the private settings file for a mix wrapper; fall back to inline trust on failure."""
    if entry.get("kind") != "mix" or not entry.get("config_dir"):
        return None
    port = entry.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        return None
    dest = gateway_settings_file(entry)
    if not dest:
        return None
    directory = config.GATEWAY_SETTINGS_DIR
    tmp = None
    with _GATEWAY_LOCK:
        try:
            master_path = os.path.join(entry["config_dir"], "master.key")
            inputs = (entry["path"], entry["config_dir"], port, entry.get("betas_default"),
                      _gateway_stat(master_path), config.AUTO_MODE_TRUST_FILE, _gateway_stat(config.AUTO_MODE_TRUST_FILE))
            directory_stat = _gateway_stat(directory)
            target_stat = _gateway_stat(dest)
            if (directory_stat and stat.S_ISDIR(directory_stat[-1])
                    and stat.S_IMODE(directory_stat[-1]) == 0o700 and target_stat
                    and stat.S_ISREG(target_stat[-1]) and stat.S_IMODE(target_stat[-1]) == 0o600
                    and _GATEWAY_MEMO.get(dest) == (inputs, target_stat)):
                return dest
            master = _read_master(entry["config_dir"])
            if not master:
                return None
            os.makedirs(directory, mode=0o700, exist_ok=True)
            ds = os.lstat(directory)
            if not stat.S_ISDIR(ds.st_mode) or stat.S_ISLNK(ds.st_mode):
                return None
            if stat.S_IMODE(ds.st_mode) != 0o700:
                os.chmod(directory, 0o700)
            target_stat = _gateway_stat(dest)
            if target_stat and not stat.S_ISREG(target_stat[-1]):
                return None
            settings = gateway.auto_mode_dict()
            settings["env"] = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:%d" % port,
                               "ANTHROPIC_CUSTOM_HEADERS": "x-litellm-api-key: Bearer " + master}
            if entry.get("betas_default") in ("0", "1"):
                settings["env"]["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"] = entry["betas_default"]
            data = json.dumps(settings, separators=(",", ":")).encode("utf-8")
            if target_stat and stat.S_IMODE(target_stat[-1]) == 0o600:
                fd = os.open(dest, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as f:
                    if f.read(len(data) + 1) == data:
                        _GATEWAY_MEMO[dest] = (inputs, _gateway_stat(dest))
                        return dest
            tmp = os.path.join(directory, "." + os.path.basename(dest) + "." + uuid.uuid4().hex)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(data)
            if os.path.islink(dest):
                return None
            os.replace(tmp, dest)
            tmp = None
            _GATEWAY_MEMO[dest] = (inputs, _gateway_stat(dest))
            return dest
        except (OSError, ValueError, TypeError, KeyError):
            return None
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def _legacy_gateway_settings_path(path, entry):
    """True for a pre-rename gateway-settings path a job's respawnFlags may still name.

    The package dir (aitracker -> bob) and the repo dir (ai-tracker -> bob) each moved, and
    a job's recorded path is a string from when it started. Match the same per-wrapper
    filename (it carries the wrapper-path hash) under either old package-dir name, in any
    checkout or sibling clone; the state migration leaves the old package dir as a symlink
    to the new one, so every such path resolves to the same file.
    """
    cur = gateway_settings_file(entry)
    if not cur or os.path.basename(path) != os.path.basename(cur):
        return False
    parent = os.path.basename(os.path.dirname(path))
    grand = os.path.basename(os.path.dirname(os.path.dirname(path)))
    return parent == "gateway-settings" and grand in ("aitracker", "bob")


def wrapper_for_settings_path(path):
    """Match only paths belonging to scanned wrappers, without opening either settings file."""
    if not isinstance(path, str):
        return None
    for entry in discover():
        if entry.get("kind") != "mix":
            continue
        cfg = entry.get("config_dir")
        if (path == gateway_settings_file(entry)
                or _legacy_gateway_settings_path(path, entry)
                or (cfg and path == os.path.join(cfg, "gateway-settings.json"))):
            return entry
    return None


def respawn_cmd(entry, short, cwd):
    """A copyable wrapper respawn command, only for a validated job directory name. The wrapper's own role defaults are
    resolved through the seam so a broken default resumes on its fallback; a broken default with no same-source fallback
    gives no command ("") rather than one that would fail."""
    if (not isinstance(short, str) or not re.fullmatch(r"[0-9a-f]{4,64}", short)
            or not isinstance(cwd, str) or not os.path.isabs(cwd)):
        return ""
    live = proxy_check_result(entry, wait=0.0)
    res = resolve_roles(entry, {r: "" for r in entry.get("pickable", ())}, saved=False, live=live)
    if res.blocking:
        return ""
    return "cd " + shlex.quote(cwd) + " && " + shlex.join(env_prefix(res.roles, entry["kind"]) + [entry["path"], "respawn", short])


def _proxy_call(port, method, path, master, body=None, timeout=TEST_ID_S):
    """One loopback call to a wrapper's proxy -> (status | None, parsed json | {}). The master key only goes in the header."""
    try:
        c = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
        try:
            h = {"x-litellm-api-key": "Bearer " + master, "anthropic-version": "2023-06-01"}
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                h["Content-Type"] = "application/json"
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            raw = r.read(16384)
        finally:
            c.close()
    except (OSError, http.client.HTTPException, ValueError):
        return None, {}
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        obj = {}
    return r.status, obj if isinstance(obj, dict) else {}


def _sanitise(msg, secrets):
    msg = msg if isinstance(msg, str) else ""
    for sec in secrets:
        if sec:
            msg = msg.replace(sec, "…")
    return "".join(c for c in msg if c.isprintable())[:200].strip()


def _test_rows(entry, served=None):
    """Per-model free-check rows for `entry`: servable ∪ blocked ids, each {id, alias, listed, blocked, ok}. None = n/a."""
    cat = catalog(_cached())
    cmap = {c["id"]: c for c in cat}
    ids = list(_servable(entry, cmap)) + [c["id"] for c in cat if c.get("blocked") and entry["kind"] != "plain"]
    listed, known = _listing()
    names = {a["name"] for a in entry.get("aliases") or ()}
    rows = []
    for i in dict.fromkeys(ids):
        c = cmap.get(i) or {}
        alias = None if entry["kind"] != "mix" else (i in names and (served is None or i in served))
        lst = (i in listed) if known and "/" in i else None
        blk = c.get("blocked_reason", "") if c.get("blocked") else ""
        rows.append({"id": i, "alias": alias, "listed": lst, "blocked": blk, "ok": alias is not False and lst is not False and not blk})
    return rows


def _test_estimate(entry, rows=None):
    """The cost estimate for a real test: every row that passed, priced from the key listing ((20*in + 8*out)/1e6 USD).
    Subscription (claude-*) aliases are listed as skipped. Local only: no network."""
    rows = _test_rows(entry) if rows is None else rows
    try:
        from . import accounts
        prices = accounts.openrouter_prices()
    except Exception:
        prices = {}
    est, skipped = [], []
    for r in rows:
        if not r["ok"]:
            continue
        if "/" in r["id"]:
            pin, pout = prices.get(r["id"], (None, None))
            usd = None if pin is None or pout is None else (TEST_TOKENS["in"] * pin + TEST_TOKENS["out"] * pout) / 1e6
            est.append({"id": r["id"], "in_per_m": pin, "out_per_m": pout, "usd": usd})
        elif r["id"].startswith("claude-"):
            skipped.append({"id": r["id"], "reason": "uses your Claude login — not tested"})
    return {"rows": est[:TEST_MAX_IDS], "total_usd": sum(e["usd"] or 0 for e in est[:TEST_MAX_IDS]), "tokens": dict(TEST_TOKENS),
            "skipped": skipped, "unpriced": [e["id"] for e in est[:TEST_MAX_IDS] if e["usd"] is None], "capped": len(est) > TEST_MAX_IDS}


def _set_test(path, **kw):
    with _TEST_LOCK:
        _TEST[path] = dict(_TEST.get(path) or {}, **kw, at=int(time.time()))


def _chk(cid, label, state, detail=""):
    return {"id": cid, "label": label, "state": state, "detail": detail}


def _test_checks_job(entry):
    """Phase 1: free checks only. Never a billable request: the key check is the existing GET /key, the alias check is the
    proxy's GET /v1/models (a free listing, NOT /health)."""
    path = entry["path"]
    try:
        from . import accounts
        checks, hint = [], False
        u = accounts.openrouter_usage(fresh=True)
        end = time.time() + 20
        while u.get("refreshing") and time.time() < end:
            time.sleep(0.5)
            u = accounts.openrouter_usage()
        st = u.get("state")
        checks.append(_chk("key_valid", "Saved OpenRouter key is accepted", "ok" if st == "ok" else "fail",
                           "" if st == "ok" else (u.get("error") or "key state: %s" % st)))
        hint = st == "rejected"
        checks.append(_chk("listing", "Key's model list loaded", "ok" if _listing()[1] else "warn",
                           "" if _listing()[1] else "not loaded yet; open Config → Models and retry"))
        served = None
        if entry["kind"] == "mix":
            ps = proxy_status(entry) or {}
            checks.append(_chk("proxy_running", "Proxy is running", "ok" if ps.get("running") else "fail",
                               "" if ps.get("running") else "start a session on this wrapper, or Restart proxy"))
            checks.append(_chk("key_fresh", "Proxy has the current key", "fail" if ps.get("stale_key") else "ok",
                               "the proxy started before the key changed; Restart proxy" if ps.get("stale_key") else ""))
            checks.append(_chk("aliases_synced", "Proxy has the current aliases", "fail" if ps.get("aliases_pending") else "ok",
                               "aliases changed since the proxy started; Restart proxy" if ps.get("aliases_pending") else ""))
            hint = hint or bool(ps.get("stale_key"))
            master = _read_master(entry["config_dir"])
            code, obj = (_proxy_call(entry["port"], "GET", "/v1/models", master, timeout=10) if ps.get("running") and master else (None, {}))
            if code == 200:
                served = {m.get("id") for m in obj.get("data") or () if isinstance(m, dict)}
            checks.append(_chk("aliases_loaded", "Proxy lists the aliases", "ok" if served is not None else "fail",
                               "%d models" % len(served) if served is not None else "could not read the proxy's /v1/models"))
        if hint and (entry["kind"] == "or-lib" or not entry.get("created")):
            checks.append(_chk("hint", "Shell launches", "info", HINT_SHELL))
        rows = _test_rows(entry, served)
        _set_test(entry["path"], phase="checks", state="done", checks=checks, rows=rows, estimate=_test_estimate(entry, rows))
    except Exception as e:
        _set_test(path, phase="checks", state="error", error=_sanitise(str(e), ()))


def _record_probe(entry, results):
    """P1: a real Test that returned not_found/guardrail/permission records a probe in
    mix.json `probes` (7-day retention; a later success for that id clears it). Gated on
    BOB_MODEL_HEALTH; the wrapper is keyed by path exactly like mix.json's other records."""
    if not config.model_health() or not results:
        return
    path = entry["path"]
    bad = ("not_found", "guardrail", "permission")
    write = {mid: r.get("cls") for mid, r in results.items()
             if isinstance(r, dict) and r.get("cls") in bad}
    clear = [mid for mid, r in results.items()
             if isinstance(r, dict) and r.get("state") == "ok"]
    if not write and not clear:
        return
    changed = [False]
    now = int(time.time())

    def mut(d):
        probes = d.get("probes")
        if not isinstance(probes, dict):
            probes = d.setdefault("probes", {})
        wp = probes.get(path)
        if not isinstance(wp, dict):
            wp = probes[path] = {}
        cutoff = now - 7 * 24 * 3600
        for mid, cls in write.items():
            old = wp.get(mid)
            if isinstance(old, dict) and old.get("cls") == cls:
                continue
            wp[mid] = {"cls": cls, "at": now}
            changed[0] = True
        for mid in clear:
            if mid in wp:
                del wp[mid]
                changed[0] = True
        for mid in [m for m, r in list(wp.items())
                    if not (isinstance(r, dict) and isinstance(r.get("at"), (int, float))
                            and r.get("at") >= cutoff)]:
            del wp[mid]
            changed[0] = True
        return changed[0]

    store._update_json(config.MIX_FILE, mut)
    if changed[0]:
        _models_bump("probe")


def _classify(status, msg):
    """The UI-facing Test state, mapped from `util.api_error_class` so the rollup (P1) and
    the Test agree on what each failure class means. A plain 404 (not_found), a guardrail
    (blocked) and a bad key keep their existing UI states unchanged."""
    if status == 200:
        return "ok"
    cls = util.api_error_class(status, None, msg)
    if cls == "key_rejected":
        return "key_rejected"
    if cls in ("no_healthy", "not_aliased"):
        return "not_aliased"
    if cls == "guardrail":
        return "blocked"
    return "error"


def _test_real_job(entry, ids):
    """Phase 2 (after the user confirmed the cost): one 8-token request per id, one at a time, within a budget."""
    from . import accounts
    path = entry["path"]
    results, end = {}, time.time() + TEST_BUDGET_S
    master = _read_master(entry["config_dir"]) if entry["kind"] == "mix" else ""
    secrets = (master, gateway._saved_or_key())
    try:
        with _TEST_LOCK:
            have = bool((_TEST.get(path) or {}).get("rows"))
        if not have:
            _set_test(path, rows=_test_rows(entry))
        for mid in ids:
            if time.time() >= end:
                results[mid] = {"state": "skipped", "detail": "time budget used up"}
            elif entry["kind"] == "mix":
                code, obj = _proxy_call(entry["port"], "POST", "/v1/messages", master,
                                        {"model": mid, "max_tokens": 8, "messages": [{"role": "user", "content": "ping"}]})
                msg = _sanitise(((obj.get("error") or {}) if isinstance(obj.get("error"), dict) else {}).get("message", ""), secrets)
                results[mid] = {"state": "error" if code is None else _classify(code, msg),
                                "detail": msg if code != 200 else "",
                                "cls": util.api_error_class(code, None, msg)}
            else:
                code, msg = accounts.openrouter_probe(mid)
                msg = _sanitise(msg, secrets)
                results[mid] = {"state": "error" if code is None else _classify(code, msg),
                                "detail": msg if code != 200 else "",
                                "cls": util.api_error_class(code, None, msg)}
            if results[mid]["state"] == "blocked":
                with _BLOCKED_LOCK:
                    _BLOCKED_SEEN[mid] = time.time()      # unselectable from now on (cleared when the listing changes)
            with _TEST_LOCK:
                rows = [dict(r, real=results[r["id"]]) if r["id"] in results else r for r in (_TEST.get(path) or {}).get("rows") or ()]
            _set_test(path, rows=rows)
        _record_probe(entry, results)
        with _TEST_LOCK:
            checks = list((_TEST.get(path) or {}).get("checks") or ())
        if any(r["state"] == "key_rejected" for r in results.values()) and not any(c["id"] == "hint" for c in checks) \
                and (entry["kind"] == "or-lib" or not entry.get("created")):
            checks.append(_chk("hint", "Shell launches", "info", HINT_SHELL))
        _set_test(path, phase="real", state="done", checks=checks)
    except Exception as e:
        _set_test(path, phase="real", state="error", error=_sanitise(str(e), secrets))


def start_wrapper_test(body):
    """POST /api/models/wrapper {action:"test", path, [real], [confirm]} -> (202, {...}). Free checks always; `real` needs a
    saved key, then a NeedsConfirm carrying the server-recomputed cost estimate, and only `confirm` sends anything."""
    global _TEST_THREAD
    path = body.get("path")
    if not isinstance(path, str) or path not in {w["path"] for w in _cached()}:
        raise ModelError("unknown wrapper (not found by the scan; Refresh in Config → Models)")
    entry = wrapper_entry(path)
    if entry is None or entry["kind"] not in ("mix", "or-lib"):
        raise ModelError("%s has no Test" % os.path.basename(path))
    if entry["kind"] == "mix" and (not entry.get("config_dir") or not isinstance(entry.get("port"), int)):
        raise ModelError("%s has no LiteLLM proxy Bob can test" % entry["name"])
    real = body.get("real") is True
    ids = []
    if real:
        if not gateway._saved_or_key():
            raise ModelError("save your OpenRouter key in Bob first (Config → Server)")
        est = _test_estimate(entry)
        if not est["rows"]:
            raise ModelError("no model passed the free checks; run Test first")
        ids = [r["id"] for r in est["rows"]]
        if body.get("confirm") is not True:
            raise NeedsConfirm("A real test sends one 8-token request to each of %d model(s) through %s; estimated cost about "
                               "$%.4f." % (len(ids), entry["name"], est["total_usd"]), "confirm", estimate=est)
        last = _TEST_LAST_REAL.get(path)
        if last is not None and time.time() - last < TEST_REPEAT_S:
            raise ModelError("%s was tested a moment ago; wait %d s" % (entry["name"], int(TEST_REPEAT_S - (time.time() - last)) + 1))
    with _TEST_LOCK:
        if _TEST_THREAD is not None and _TEST_THREAD.is_alive():
            raise ModelError("a wrapper test is already running")
        if real:
            _TEST_LAST_REAL[path] = time.time()
        _TEST[path] = dict(_TEST.get(path) or {}, phase="real" if real else "checks", state="running", at=int(time.time()))
        _TEST_THREAD = threading.Thread(target=(_test_real_job if real else _test_checks_job),
                                        args=(entry, ids) if real else (entry,), name="wrapper-test", daemon=True)
        _TEST_THREAD.start()
    return 202, {"ok": True, "testing": entry["name"], "real": real}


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


# ---------------------------------------------------------------- proxy status and restart (key change, manual button)
_RESTART, _RESTART_LOCK, _RESTART_THREAD = {}, threading.Lock(), None   # path -> {state, detail, at}; one job at a time


def stamp_key_change():
    """mix.json.key_at: when the OpenRouter key last changed (a proxy started before that holds the old key)."""
    store._update_json(config.MIX_FILE, lambda d: d.__setitem__("key_at", time.time()))


def _mtime(p):
    try:
        return os.stat(p).st_mtime
    except OSError:
        return 0.0


def proxy_status(entry):
    """{running, started_at, stale_key, aliases_pending, live, restart} for a mix wrapper with a config dir and port, else None.
    No secret, no socket beyond the loopback connect _port_ready makes."""
    if entry.get("kind") != "mix" or not entry.get("config_dir") or not isinstance(entry.get("port"), int):
        return None
    cd = entry["config_dir"]
    started = _mtime(os.path.join(cd, "litellm.pid"))
    running = _port_ready(entry["port"])
    key_at = store._load_json(config.MIX_FILE, {}).get("key_at")
    key_at = key_at if isinstance(key_at, (int, float)) and not isinstance(key_at, bool) else 0
    up = (_created().get(entry["path"]) or {}).get("upgraded_at")     # an upgrade replaced the key source: the old proxy holds the dead key
    key_at = max(key_at, up) if isinstance(up, (int, float)) and not isinstance(up, bool) else key_at
    with _RESTART_LOCK:
        rs = dict(_RESTART.get(entry["path"]) or {})
    return {"running": running, "started_at": started, "stale_key": bool(running and key_at and key_at > started),
            "aliases_pending": bool(running and started and _mtime(os.path.join(cd, "litellm.yaml")) > started),
            "live": live_panes(entry["path"]), "restart": rs or None}


def _mix_proxy_entry(path):
    if not isinstance(path, str) or path not in {w["path"] for w in _cached()}:
        raise ModelError("unknown wrapper (not found by the scan; Refresh in Config → Models)")
    e = wrapper_entry(path)
    if e is None or e["kind"] != "mix" or not e.get("config_dir") or not isinstance(e.get("port"), int):
        raise ModelError("%s has no LiteLLM proxy Bob can restart" % os.path.basename(path))
    return e


def _read_pid(p):
    try:
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 32:
            return None
        with open(p) as f:
            t = f.read().strip()
        return int(t) if t.isdigit() and int(t) > 1 else None
    except (OSError, ValueError):
        return None


def restart_proxy(path):
    """Restart a scanned mix wrapper's LiteLLM proxy with Bob's key. SIGTERM (then, after 10 s, SIGKILL) goes ONLY to
    the pid in <config_dir>/litellm.pid, and only after lsof (the sole listener on the wrapper's port) and ps (this
    user's, command has `litellm`) agree it is that proxy; otherwise ModelError naming `<wrapper> --stop`. The wrapper's
    own code then starts the new proxy (`env -u OPENROUTER_API_KEY OR_KEY_CMD=... <wrapper> --version`). -> {state, detail}."""
    from . import update
    _mix_proxy_entry(path)                                     # an unscanned / non-mix path is refused outright
    with _GATES_LOCK:                                          # one launch-or-restart of a wrapper at a time (the launch Gate)
        lock = _GATES.setdefault(path, threading.Lock())
    if not lock.acquire(timeout=GATE_CAP + 5):
        raise ModelError("a launch or restart of %s is in progress; try again" % os.path.basename(path))
    try:
        e, pid = _restart_target(path)
        port, hint = e["port"], "stop it by hand with `%s --stop`" % path
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as ex:
            raise ModelError("cannot stop the proxy: %s; %s" % (ex.strerror or ex, hint))
        for stage in (0, 1):                                   # wait on the PID (a re-bound port must not fool us)
            for _ in range(20 if stage == 0 else 10):
                if not _is_proxy_pid(pid):
                    break
                time.sleep(0.5)
            else:
                if stage == 0 and _is_proxy_pid(pid):          # still this user's litellm: only then SIGKILL
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                continue
            break
        if _is_proxy_pid(pid) or _port_ready(port):
            return {"state": "error", "detail": "the old proxy did not stop or its port was taken; %s" % hint}
        rc, _o, err = update._run([ENV_BIN] + gateway.or_key_env() + [path, "--version"], 150, env=_clean_env(), cwd=os.path.expanduser("~"))
        if _port_ready(port):
            return {"state": "ok", "detail": ""}
        why = "timed out" if rc is None else "exit %s" % rc
        return {"state": "error", "detail": "the proxy did not come back on port %d (%s); see %s" % (
            port, why, os.path.join(e["config_dir"], "litellm.log"))}
    finally:
        lock.release()


def _is_proxy_pid(pid):
    """True while `pid` is this user's process whose command has `litellm` (ps agrees; a gone or reused pid is False)."""
    from . import update
    _rc, out, _err = update._run(["ps", "-o", "uid=,command=", "-p", str(pid)], 10)
    parts = (out or b"").decode("utf-8", "replace").strip().split(None, 1)
    return len(parts) == 2 and parts[0] == str(os.getuid()) and "litellm" in parts[1]


def _restart_target(path):
    """The checks a restart needs, with no side effect: -> (entry, pid) or ModelError. No saved key, no pidfile, pid not the
    sole listener on the port, or not this user's litellm all refuse BEFORE any signal (or any terminal is stopped)."""
    from . import update
    e = _mix_proxy_entry(path)
    port, hint = e["port"], "stop it by hand with `%s --stop`" % path
    if not gateway.or_key_env():
        raise ModelError("save your OpenRouter key in Bob first (Config -> Server)")
    pid = _read_pid(os.path.join(e["config_dir"], "litellm.pid"))
    if pid is None:
        raise ModelError("%s has no usable litellm.pid; %s" % (e["name"], hint))
    rc, out, _err = update._run(["lsof", "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN", "-t"], 10)
    if (out or b"").decode("utf-8", "replace").split() != [str(pid)]:
        raise ModelError("pid %d is not the only listener on port %d; %s" % (pid, port, hint))
    if not _is_proxy_pid(pid):
        raise ModelError("pid %d is not your litellm; %s" % (pid, hint))
    return e, pid


def _set_restart(path, state, detail=""):
    with _RESTART_LOCK:
        _RESTART[path] = {"state": state, "detail": detail, "at": int(time.time())}


def _restart_job(paths):
    for p in paths:
        try:
            out = restart_proxy(p)
            _set_restart(p, out["state"], out["detail"])
        except ModelError as e:
            _set_restart(p, "error", str(e))
        except Exception:
            _set_restart(p, "error", "internal error")


def start_proxy_restart(paths):
    """Restart `paths` sequentially on ONE background thread (never in a request handler); -> their names."""
    global _RESTART_THREAD
    entries = [_mix_proxy_entry(p) for p in paths]
    with _RESTART_LOCK:
        if _RESTART_THREAD is not None and _RESTART_THREAD.is_alive():
            raise ModelError("a proxy restart is already running")
        for e in entries:
            _RESTART[e["path"]] = {"state": "restarting", "detail": "", "at": int(time.time())}
        _RESTART_THREAD = threading.Thread(target=_restart_job, args=([e["path"] for e in entries],), daemon=True)
        _RESTART_THREAD.start()
    return [e["name"] for e in entries]


def restart_running_proxies():
    """Every scanned mix wrapper whose proxy is running right now, restarted one after another. -> names ([] if none)."""
    paths = [w["path"] for w in _cached() if w["kind"] == "mix" and w.get("config_dir") and isinstance(w.get("port"), int)
             and _port_ready(w["port"])]
    return start_proxy_restart(paths) if paths else []


class Gate:
    """Held from the start of a launch until the wrapper's own proxy answers on its loopback port (or GATE_CAP), so two
    launches of one LiteLLM wrapper never race its pid file (claude-mix would refuse every later start)."""

    def __init__(self, lock, port):
        self._lock, self._port, self._done = lock, port, False
        self.launched = False       # set once the wrapper was actually spawned or typed; a refused launch releases at once

    def release(self):
        if not self._done:
            self._done = True
            self._lock.release()

    def handoff(self):
        """The wrapper was started: release once the proxy is up (or at GATE_CAP). Never blocks. A launch that never
        started anything calls release() instead."""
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
    """Bob panes currently running `path` (exact wrapper, so claude-mix2 is not claude-mix). Never raises."""
    tv = sys.modules.get("bob.term_vt")
    try:
        return tv._wrapper_live_count(path) if tv is not None else 0
    except Exception:
        return 0


def live_panes(path):
    """[{id, title}] of the Bob panes running `path` (names them in the alias-sync warning). Never raises."""
    tv = sys.modules.get("bob.term_vt")
    try:
        return tv._wrapper_live(path) if tv is not None else []
    except Exception:
        return []


# ---------------------------------------------------------------- S5: alias sync (explicit button only, fenced block)
# Stable on-disk contract with every user's litellm.yaml: keep the original fence markers
# verbatim (allowlisted). Renaming them would orphan an existing managed
# block and make sync_aliases insert a duplicate one.
FENCE_BEGIN = "# >>> ai-tracker aliases (managed; edit in the tracker) >>>"
FENCE_END = "# <<< ai-tracker aliases <<<"
OR_API_BASE = config.OPENROUTER_API[:-3]   # ".../api" (drops "/v1")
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


def _alias_block(ids, ind="  ", claude_ids=()):
    """The fenced yaml lines for `ids` (OpenRouter ids) followed by `claude_ids` (Claude-subscription ids written
    key-less: no api_base, no api_key, so Claude Code's OAuth token is forwarded). [] when both are empty."""
    if not ids and not claude_ids:
        return []
    out = [ind + FENCE_BEGIN + "\n"]
    for mid in ids:
        out.append('%s- model_name: "%s"\n%s  litellm_params: { model: "anthropic/%s", api_base: "%s", '
                   'api_key: "os.environ/OPENROUTER_API_KEY" }\n' % (ind, mid, ind, mid, OR_API_BASE))
    for mid in claude_ids:
        out.append('%s- model_name: "%s"\n%s  litellm_params: { model: "anthropic/%s" }\n' % (ind, mid, ind, mid))
    return out + [ind + FENCE_END + "\n"]


def sync_aliases(path):
    """Rewrite ONLY the fenced block of a scanned LiteLLM wrapper's litellm.yaml so every OpenRouter id in the catalog
    is a `model_name` routed to the OpenRouter US endpoint. Explicit button only (A4): adding an id never calls this.
    Atomic replace; refuses a symlinked/oversized/ambiguous file; skips ids already defined outside the fence (a
    duplicate model_name would load-balance two deployments); keeps a one-time .ai-tracker.bak for a yaml Bob
    did not create. -> {written, aliases, live_sessions, live}."""
    wr = _cached()
    if not isinstance(path, str) or path not in {w["path"] for w in wr}:
        raise ModelError("unknown wrapper (not found by the scan; Refresh in Config → Models)")
    entry = wrapper_entry(path)
    if entry is None or entry["kind"] != "mix" or not entry["config_dir"]:
        raise ModelError("%s has no LiteLLM config Bob can sync" % os.path.basename(path))
    if KEY_LISTING_REQUIRED and not _listing()[1]:     # never shrink the fence to the unknown-listing catalog
        raise ModelError("Your OpenRouter key's model list isn't loaded yet — the alias block is left as it is")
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
        if gateway._saved_or_key() and not _listing()[1]:
            from . import accounts
            st, err = accounts.openrouter_listing_state()
            if st in ("loading", "ok"):
                raise ModelError("the OpenRouter model listing is still loading; retry in a few seconds")
            raise ModelError("the OpenRouter model listing failed: %s; fix it in Config -> Server, then retry" % (err or st))
        want = _or_alias_ids(wr, names)
        claude_ids = (_claude_alias_ids(entry, names)
                      if (_keyless_claude_route(entry) and hooks_or_only(entry["config_dir"])) else [])
        item = next((l for l in rest[top[0] + 1:] if l.lstrip().startswith("- ")), "  - ")
        ind = item[:len(item) - len(item.lstrip())]
        block = _alias_block(want, ind, claude_ids)
        head = rest[:top[0] + 1]
        new = "".join(head) + "".join(block) + "".join(rest[top[0] + 1:])
        res["aliases"] = list(want) + list(claude_ids)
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


# ---------------------------------------------------------------- S6: create / recreate a managed wrapper, LiteLLM install
NAME_RE = re.compile(r"^claude-[a-z0-9-]{1,32}$")
LITELLM_SPEC = "litellm[proxy]==1.110.2"
PORT_LO, PORT_HI = 4010, 4099
TEMPLATE_VERSION = 3
CONFIRM_TTL = 600

GATEWAY_SNIPPET = r'''# Background parity: daemon workers don't inherit this script's env, so hand them the gateway through a
# session --settings FILE (argv and ~/.claude/jobs keep only its path). Skipped when the caller passes its own
# --settings (bob passes a superset file).   # gateway-settings-if-absent
GW="$D/gateway-settings.json"; GWARGS=(); gw=1
for a in "$@"; do case "$a" in --settings|--settings=*) gw=0; break;; esac; done
if [ "$gw" = 1 ]; then
  ( umask 077; printf '{"env":{"ANTHROPIC_BASE_URL":"http://127.0.0.1:%s","ANTHROPIC_CUSTOM_HEADERS":"x-litellm-api-key: Bearer %s","CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS":"%s"}}\n' \
      "$PORT" "$(cat "$D/master.key")" "${CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS:-1}" >"$GW.$$" && mv -f "$GW.$$" "$GW" ) && GWARGS=(--settings "$GW") || rm -f "$GW.$$" || :
fi'''
GATEWAY_SNIPPET_FOR_USER = GATEWAY_SNIPPET + '\n\nand change the last line from `claude "$@"` to `claude ${GWARGS[@]+"${GWARGS[@]}"} "$@"`.'

# The wrapper Bob writes. Differences from a hand-made claude-mix, all deliberate: (H1) the proxy is started in
# its own process group (bash `set -m` in a subshell that exits; parent launchd; nohup), so it is neither in the pane's process group nor a child of Claude (which
# `term_vt._claude_work_children` would count as tool work); (H3a) a mkdir lock makes concurrent launches start one
# proxy; (A5, template 2) the OpenRouter key is read by running ${OR_KEY_CMD:-<Bob's key command>}: a fixed
# command that prints the key saved in Bob's config.json -- the file holds that command (a path), never the key.
WRAPPER_TEMPLATE = r"""#!/usr/bin/env bash
# @NAME@ -- managed by bob (wrapper template 3). One Claude Code session: subscription Claude models plus
# OpenRouter models through a local LiteLLM proxy. The proxy starts detached from the terminal, so closing a pane never
# stops it for the other sessions, and only one launcher starts it at a time. The OpenRouter key comes from
# $OR_KEY_CMD (Bob sets it) or, from a plain shell, Bob's saved key; save one in Config > Server.
set -euo pipefail
D="$HOME/.config/@NAME@"; PID="$D/litellm.pid"; LOG="$D/litellm.log"; PORT="${CLAUDE_WRAPPER_PORT:-@PORT@}"; LOCK="$D/start.lock"; held=0
LITELLM="$HOME/.local/bin/litellm"; [ -x "$LITELLM" ] || LITELLM=$(command -v litellm || true)
stop() {
  if [ -f "$PID" ]; then kill "$(cat "$PID")" 2>/dev/null || true; rm -f "$PID"; echo "@NAME@: proxy stopped"; else echo "@NAME@: no pidfile"; fi
}
[ "${1:-}" = "--stop" ] && { stop; exit 0; }
release() { if [ "$held" = 1 ]; then rm -rf "$LOCK"; held=0; fi; }
trap release EXIT
[ -d "$D" ] || { echo "@NAME@: $D is missing; Recreate it in Bob (Config > Models)" >&2; exit 1; }
{ [ -n "$LITELLM" ] && [ -x "$LITELLM" ]; } || { echo "@NAME@: LiteLLM is not installed (Bob's Config > Models installs it)" >&2; exit 1; }
acquire() {
  local i lp
  for i in $(seq 1 240); do
    if mkdir "$LOCK" 2>/dev/null; then echo $$ >"$LOCK/pid"; held=1; return 0; fi
    lp=$(cat "$LOCK/pid" 2>/dev/null || true)
    if [ -n "$lp" ] && ! kill -0 "$lp" 2>/dev/null; then rm -rf "$LOCK"; fi
    sleep 0.5
  done
  return 1
}
acquire || { echo "@NAME@: another launcher holds $LOCK" >&2; exit 1; }
[ -f "$D/master.key" ] || ( umask 077; printf 'sk-%s' "$(openssl rand -hex 24)" >"$D/master.key" )
listener() { lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1; }
owned() { [ -f "$PID" ] && p=$(cat "$PID") && kill -0 "$p" 2>/dev/null && [ "$(listener)" = "$p" ]; }
need_start=1
if [ -n "$(listener)" ]; then
  if owned; then
    if [ "$D/litellm.yaml" -nt "$PID" ] || [ "$D/hooks.py" -nt "$PID" ]; then
      echo "@NAME@: config changed, restarting proxy" >&2; stop >&2
      for _ in $(seq 1 20); do [ -z "$(listener)" ] && break; sleep 0.5; done
    else need_start=0; fi
  else
    echo "@NAME@: port $PORT is held by a process that is not this launcher's proxy; refusing (set CLAUDE_WRAPPER_PORT or stop it)" >&2; exit 1
  fi
fi
if [ "$need_start" = 1 ]; then
  [ -z "$(listener)" ] || { echo "@NAME@: port $PORT still busy; refusing" >&2; exit 1; }
  KEYCMD_DEFAULT=@KEYCMD@
  key=$(sh -c "${OR_KEY_CMD:-$KEYCMD_DEFAULT}" 2>/dev/null) || key=""
  [ -n "$key" ] || { echo "@NAME@: no OpenRouter key: save one in Bob (Config > Server)" >&2; exit 1; }
  # Corporate TLS inspection: python's CA store lacks the org root; export the macOS system roots (public certs) once.
  [ -s "$D/ca-bundle.pem" ] || { command -v security >/dev/null 2>&1 && security find-certificate -a -p /Library/Keychains/System.keychain /System/Library/Keychains/SystemRootCertificates.keychain >"$D/ca-bundle.pem" 2>/dev/null; chmod 600 "$D/ca-bundle.pem" 2>/dev/null; true; }
  CA=(); if [ -s "$D/ca-bundle.pem" ]; then CA=(SSL_CERT_FILE="$D/ca-bundle.pem" REQUESTS_CA_BUNDLE="$D/ca-bundle.pem"); fi
  ( set -m; export OPENROUTER_API_KEY="$key"; nohup env LITELLM_LOG=INFO ${CA[@]+"${CA[@]}"} LITELLM_MASTER_KEY="$(cat "$D/master.key")" "$LITELLM" --config "$D/litellm.yaml" --host 127.0.0.1 --port "$PORT" </dev/null >"$LOG" 2>&1 & echo $! >"$PID" )
  chmod 600 "$PID"
  for _ in $(seq 1 180); do
    curl -fs "http://127.0.0.1:$PORT/health/readiness" >/dev/null 2>&1 && break
    kill -0 "$(cat "$PID")" 2>/dev/null || { echo "@NAME@: proxy died, see $LOG" >&2; exit 1; }
    sleep 0.5
  done
  curl -fs "http://127.0.0.1:$PORT/health/readiness" >/dev/null || { echo "@NAME@: proxy not ready, see $LOG" >&2; exit 1; }
fi
release
# LiteLLM requires a master key; Claude Code sends it in x-litellm-api-key (its own OAuth token stays in Authorization).
export ANTHROPIC_CUSTOM_HEADERS="x-litellm-api-key: Bearer $(cat "$D/master.key")"
@GATEWAY_SNIPPET@
# Role -> tier defaults (caller env wins): main model only; the tiers stay on Claude unless Bob's picker sets them.
exec env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u OPENROUTER_API_KEY -u CLAUDE_CODE_SUBAGENT_MODEL \
  ANTHROPIC_BASE_URL="http://127.0.0.1:$PORT" \
  CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS="${CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS:-1}" \
  ANTHROPIC_MODEL="${ANTHROPIC_MODEL:-claude-opus-5-5}" \
  claude ${GWARGS[@]+"${GWARGS[@]}"} "$@"
"""
YAML_TEMPLATE = r"""# @NAME@ LiteLLM config (bob wrapper template 2). No secrets here: the OpenRouter key comes from env OPENROUTER_API_KEY at proxy start.
model_list:
  # Subscription Claude: NO api_key -> Claude Code's OAuth token (Authorization header) is forwarded.
  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }
  - model_name: claude-sonnet-5-5
    litellm_params: { model: anthropic/claude-sonnet-5-5 }
  - model_name: claude-haiku-5-5
    litellm_params: { model: anthropic/claude-haiku-5-5 }
  - model_name: claude-fable-5-2
    litellm_params: { model: anthropic/claude-fable-5-2 }
  - model_name: "anthropic/*"   # catch-all for other Claude ids Claude Code sends
    litellm_params: { model: "anthropic/*" }
@ALIASES@litellm_settings:
  drop_params: true
  callbacks: hooks.proxy_handler_instance
"""
# The reviewed hook, byte for byte: drops client credentials on OpenRouter deployments and fails closed without a key.
HOOKS_PY = r'''# Enforce at the DEPLOYMENT (after routing, incl. fallbacks/retries), keyed on the upstream host, fail closed.
import os
from urllib.parse import urlsplit
from litellm.integrations.custom_logger import CustomLogger
OR_HOSTS = tuple(h.strip().lower() for h in os.environ.get("CLAUDE_MIX_OR_HOSTS", "openrouter.ai").split(",") if h.strip())
_DROP_HDR = frozenset(("authorization", "x-api-key", "cookie", "x-litellm-api-key", "proxy-authorization"))

def _is_or_base(api_base):
    loc = urlsplit(str(api_base or "")).netloc.lower()
    return any(loc == h or loc.endswith("." + h) for h in OR_HOSTS)

def _strip(h):
    if isinstance(h, dict):
        for k in [k for k in h if str(k).lower() in _DROP_HDR]:
            h.pop(k)
        for k in [k for k in h if str(k).lower() == "anthropic-beta"]:   # drop only the oauth capability token
            v = ",".join(t for t in str(h[k]).split(",") if "oauth" not in t.lower())
            if v.strip(): h[k] = v
            else: h.pop(k)

class DropClientAuthForOR(CustomLogger):
    async def async_pre_call_deployment_hook(self, kwargs, call_type):
        if not _is_or_base(kwargs.get("api_base")):
            return None
        key = os.environ.get("OPENROUTER_API_KEY", "")
        if not key.startswith("sk-or-"):
            raise RuntimeError("claude-mix: OpenRouter key missing; refusing to call OpenRouter")
        kwargs["api_key"] = key                      # never a client-supplied body api_key
        for k in ("extra_headers", "headers"):
            _strip(kwargs.get(k))
        psh = kwargs.get("provider_specific_header")
        for e in (psh if isinstance(psh, list) else [psh]):
            if isinstance(e, dict):
                _strip(e.get("extra_headers"))
        for c in ("litellm_metadata", "metadata", "proxy_server_request"):
            _strip((kwargs.get(c) or {}).get("headers"))
        md = kwargs.get("metadata")
        if isinstance(md, dict):
            md.pop("user_id", None)
        return kwargs

proxy_handler_instance = DropClientAuthForOR()
'''


class NeedsConfirm(ModelError):
    """HTTP 409: the action needs the user's explicit OK first. `.payload` = {notice, needs, [token]}."""

    def __init__(self, notice, needs, **extra):
        super().__init__(notice)
        self.payload = dict({"notice": notice, "needs": needs}, **extra)


_SECRET = os.urandom(32)


def _token(path, exp):
    return "%d.%s" % (exp, hmac.new(_SECRET, ("recreate|%s|%d" % (path, exp)).encode(), "sha256").hexdigest())


_USED, _USED_LOCK = {}, threading.Lock()


def _consume_token(tok):
    """One-shot: True the first time a token is presented, False afterwards (entries are pruned once expired)."""
    now = time.time()
    with _USED_LOCK:
        for k in [k for k, exp in _USED.items() if exp < now]:
            del _USED[k]
        if tok in _USED:
            return False
        try:
            _USED[tok] = int(str(tok).split(".", 1)[0])
        except ValueError:
            return False
        return True


def _token_ok(path, tok):
    try:
        exp = int(str(tok).split(".", 1)[0])
    except ValueError:
        return False
    return exp >= time.time() and hmac.compare_digest(str(tok), _token(path, exp))


def _created():
    d = store._load_json(config.MIX_FILE, {})
    c = d.get("created") if isinstance(d, dict) else None
    return c if isinstance(c, dict) else {}


def _excl_write(path, data, mode):
    """Create `path` exclusively, never following a symlink (a planted dangling one fails), with exactly `mode`."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.fchmod(fd, mode)
        f.write(data)


def _name_free(name):
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ModelError("a wrapper name looks like claude-<letters, digits, dashes> (up to 32)")
    if (os.path.lexists(os.path.join(config.WRAPPER_BIN_DIR, name))
            or os.path.lexists(os.path.join(config.WRAPPER_CONFIG_ROOT, name)) or shutil.which(name)):
        raise ModelError("%s already exists (a wrapper, a config folder or a command on PATH)" % name)


def _free_port():
    """The lowest port in 4010-4099 no scanned or created wrapper claims and that a loopback bind finds free (the bind
    probe opens a socket and closes it at once; it sends nothing)."""
    claimed = {w["port"] for w in _cached() if w.get("port")}
    claimed |= {r.get("port") for r in _created().values() if isinstance(r, dict)}
    for p in range(PORT_LO, PORT_HI + 1):
        if p in claimed:
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
            except OSError:
                continue
        return p
    raise ModelError("no free port in %d-%d" % (PORT_LO, PORT_HI))


def _render_wrapper(name, port, keycmd):
    return WRAPPER_TEMPLATE.replace("@KEYCMD@", shlex.quote(keycmd)).replace("@NAME@", name).replace("@PORT@", str(port)).replace("@GATEWAY_SNIPPET@", GATEWAY_SNIPPET)


def _write_files(name, port, missing_ok):
    """yaml, hooks, then the executable LAST (a half-made create is never classifiable). `missing_ok` (recreate) keeps a
    yaml/hooks that already exist -- the user's own config survives -- but never overwrites the wrapper itself."""
    keycmd = gateway.or_key_cmd()
    if not keycmd:
        raise ModelError("save your OpenRouter key in Bob first (Config → Server): a created wrapper reads it from there")
    root = config.WRAPPER_CONFIG_ROOT
    cfg, binp = os.path.join(root, name), os.path.join(config.WRAPPER_BIN_DIR, name)
    ids = _or_alias_ids(_cached())
    plan = [(os.path.join(cfg, "litellm.yaml"),
             YAML_TEMPLATE.replace("@NAME@", name).replace("@ALIASES@", "".join(_alias_block(ids))), 0o600),
            (os.path.join(cfg, "hooks.py"), HOOKS_PY, 0o600),
            (binp, _render_wrapper(name, port, keycmd), 0o755)]
    made, written = False, []
    try:
        os.makedirs(root, exist_ok=True)
        os.makedirs(config.WRAPPER_BIN_DIR, exist_ok=True)
        try:
            os.mkdir(cfg, 0o700)
            made = True
        except FileExistsError:
            if not missing_ok or os.path.islink(cfg) or not os.path.isdir(cfg):
                raise ModelError("%s already exists" % cfg)
        for p, data, mode in plan:
            try:
                _excl_write(p, data, mode)
                written.append(p)
            except FileExistsError:
                if p == binp or not missing_ok:
                    raise
    except (OSError, ModelError) as e:
        for p in written:
            try:
                os.unlink(p)
            except OSError:
                pass
        if made:
            try:
                os.rmdir(cfg)
            except OSError:
                pass
        if isinstance(e, ModelError):
            raise
        raise ModelError("cannot create the wrapper: %s" % (e.strerror or e))
    return binp, cfg


def _sha256_file(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def _check_created_bin(path, rec):
    """The in-place-write guard for a Bob-created wrapper: a regular, non-symlink file of ours
    and, when the record has a sha256, unchanged since Bob wrote it."""
    try:
        st = os.lstat(path)
    except OSError:
        raise ModelError("%s not found" % path)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        raise ModelError("%s is not a regular file of yours" % path)
    if rec.get("sha256") and rec["sha256"] != _sha256_file(path):
        raise ModelError("%s was edited since Bob wrote it; not overwriting" % os.path.basename(path))


def _record_created(path, cfg, port, **extra):
    extra.setdefault("sha256", _sha256_file(path))

    def mut(d):
        c = d.setdefault("created", {})
        if not isinstance(c, dict):
            c = d["created"] = {}
        c[path] = dict({"config_dir": cfg, "port": port, "template": TEMPLATE_VERSION, "at": int(time.time())}, **extra)
    store._update_json(config.MIX_FILE, mut)


def create_wrapper(name, confirm_litellm=False):
    """Write a Bob-managed wrapper `name` (bin + ~/.config/<name>/{litellm.yaml,hooks.py}) from the templates, on its
    own free port; record it in mix.json. LiteLLM missing -> NeedsConfirm first; confirmed -> the install runs in the
    background. Nothing is overwritten and no symlink is followed."""
    _name_free(name)
    st = litellm_status()
    if not st["installed"]:
        _litellm_gate(confirm_litellm)
    port = _free_port()
    binp, cfg = _write_files(name, port, missing_ok=False)
    _record_created(binp, cfg, port)
    if not st["installed"]:
        _start_install()
    discover(refresh=True, wait=True)                        # rescan so the new wrapper is launchable (and syncable)
    if _listing()[1]:
        auto_sync_one(binp, "create")                        # the listing is known: bring its aliases in line at once
    return {"ok": True, "path": binp, "name": name, "port": port, "config_dir": cfg, "litellm": litellm_status()}


def upgrade_wrapper(path):
    """Regenerate a Bob-CREATED wrapper from the current template, in place (user decision 2026-12-11: "Yes, with
    backup"). Only a path in mix.json.created whose record is older than TEMPLATE_VERSION; the bin must be a regular,
    non-symlink file of ours and, when the record has a sha256, unchanged since. A one-time <bin>.ai-tracker.bak keeps the
    old file; litellm.yaml, hooks.py and master.key are never touched. Then one alias sync (its refusal is reported, not raised)."""
    rec = _created().get(path) if isinstance(path, str) else None
    if not isinstance(rec, dict):
        raise ModelError("only a wrapper Bob created can be upgraded")
    if int(rec.get("template") or 1) >= TEMPLATE_VERSION:
        raise ModelError("%s is already on the current template" % os.path.basename(path))
    _check_created_bin(path, rec)
    keycmd = gateway.or_key_cmd()
    if not keycmd:
        raise ModelError("save your OpenRouter key in Bob first (Config → Server)")
    port = rec.get("port") if isinstance(rec.get("port"), int) else None
    if port is None:
        raise ModelError("the record for %s has no port" % os.path.basename(path))
    data = _render_wrapper(os.path.basename(path), port, keycmd)
    bak = path + ".ai-tracker.bak"
    tmp = "%s.tmp-%d" % (path, os.getpid())
    try:
        if not os.path.lexists(bak):
            with open(path, "rb") as src:
                _excl_write(bak, src.read().decode("utf-8", "replace"), 0o755)
        _excl_write(tmp, data, 0o755)
        os.replace(tmp, path)
    except OSError as e:
        raise ModelError("cannot upgrade the wrapper: %s" % (e.strerror or e))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass

    def mut(d):
        c = d["created"][path]
        c.update(template=TEMPLATE_VERSION, sha256=hashlib.sha256(data.encode()).hexdigest(), upgraded_at=int(time.time()))
    store._update_json(config.MIX_FILE, mut)
    discover(refresh=True, wait=True)
    out = {"ok": True, "path": path, "name": os.path.basename(path), "backup": bak}
    r = auto_sync_one(path, "upgrade")
    out["sync"] = {"error": r["error"]} if "error" in r else {"written": bool(r.get("written"))}
    return out


def _upgrade_created():
    """Re-bake every wrapper in mix.json `created` with the current @KEYCMD@.

    The state migration calls this after the package dir moves: a created wrapper bakes
    `gateway.or_key_cmd()` (which names config.CONFIG_FILE) at creation time, so every
    wrapper must be regenerated, not just one. A one-time <bin>.ai-tracker.bak keeps the
    previous file; litellm.yaml, hooks.py and master.key are never touched. Returns
    [{path, ok, error?}] and never raises.
    """
    out = []
    keycmd = gateway.or_key_cmd()
    for path, rec in list(_created().items()):
        row = {"path": path, "ok": False}
        try:
            if not isinstance(rec, dict):
                raise ModelError("bad created record")
            if not keycmd:
                raise ModelError("save your OpenRouter key in Bob first (Config → Server)")
            port = rec.get("port") if isinstance(rec.get("port"), int) else None
            if port is None:
                raise ModelError("the record has no port")
            _check_created_bin(path, rec)
            data = _render_wrapper(os.path.basename(path), port, keycmd)
            try:
                with open(path, "rb") as f:
                    same = f.read() == data.encode()
            except OSError:
                same = False
            if same:
                # the wrapper bytes are already current: no file write (a repeat run is a no-op),
                # but the record still names the current template.
                def mut_same(d, p=path, data=data):
                    c = (d.get("created") or {}).get(p)
                    if isinstance(c, dict):
                        c.update(template=TEMPLATE_VERSION,
                                 sha256=hashlib.sha256(data.encode()).hexdigest(),
                                 upgraded_at=int(time.time()))
                store._update_json(config.MIX_FILE, mut_same)
                row["ok"] = True
                out.append(row)
                continue
            bak = path + ".ai-tracker.bak"
            tmp = "%s.tmp-%d" % (path, os.getpid())
            try:
                if not os.path.lexists(bak):
                    with open(path, "rb") as src:
                        _excl_write(bak, src.read().decode("utf-8", "replace"), 0o755)
                _excl_write(tmp, data, 0o755)
                os.replace(tmp, path)
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

            def mut(d, p=path, data=data):
                c = (d.get("created") or {}).get(p)
                if isinstance(c, dict):
                    c.update(template=TEMPLATE_VERSION,
                             sha256=hashlib.sha256(data.encode()).hexdigest(),
                             upgraded_at=int(time.time()))
            store._update_json(config.MIX_FILE, mut)
            row["ok"] = True
        except Exception as e:
            row["error"] = str(e)
        out.append(row)
    return out


def recreate_wrapper(path, confirm=False, token=""):
    """Rebuild a MISSING wrapper at `path` from the template (the resume 400's `recreate=<path>`). Only a path in the
    bin dir that Bob created, or that a recorded launch used (a user's own wrapper that disappeared -- that one
    needs the user's confirm: NeedsConfirm with a one-shot token). Existing yaml/hooks/master.key are kept."""
    base = os.path.abspath(config.WRAPPER_BIN_DIR)
    if not isinstance(path, str) or os.path.abspath(path) != path or os.path.dirname(path) != base:
        raise ModelError("a wrapper can only be recreated inside %s" % base)
    name = os.path.basename(path)
    if not NAME_RE.match(name):
        raise ModelError("%s is not a claude-<name> wrapper" % name)
    rec = _created().get(path)
    recorded = any(isinstance(r, dict) and r.get("wrapper") == path for r in store._load_json(config.MIX_FILE, {}).get("sessions", {}).values())
    if not isinstance(rec, dict) and not recorded:
        raise ModelError("%s is neither a Bob-created wrapper nor one a recorded launch used" % name)
    if os.path.lexists(path) or shutil.which(name):
        raise ModelError("%s already exists" % name)
    if not isinstance(rec, dict):
        if not confirm and not token:
            raise NeedsConfirm("%s is your own wrapper and it is missing. Bob can build a Bob-managed wrapper "
                               "at the same path from its template (your existing ~/.config/%s files are kept; it "
                               "reads the OpenRouter key you saved in Bob (Config -> Server)). Nothing "
                               "else changes." % (name, name),
                               "confirm", token=_token(path, int(time.time()) + CONFIRM_TTL))
        if not (confirm and _token_ok(path, token)):
            raise ModelError("the confirmation is missing or expired; ask again")
        if not _consume_token(token):
            raise ModelError("the confirmation was already used; ask again")
    port = rec.get("port") if isinstance(rec, dict) and isinstance(rec.get("port"), int) else _free_port()
    binp, cfg = _write_files(name, port, missing_ok=True)
    _record_created(binp, cfg, port, recreated=True)
    discover(refresh=True)
    return {"ok": True, "path": binp, "name": name, "port": port, "config_dir": cfg, "litellm": litellm_status()}


def managed_name(entry):
    """A free Bob-managed name for a copy of `entry` (claude-mix -> claude-mix1), or ""."""
    for i in range(1, 10):
        cand = "%s%d" % (entry["name"], i)
        try:
            _name_free(cand)
            return cand
        except ModelError:
            continue
    return ""


# ---- LiteLLM install (only after an explicit notice/confirm, only in a background thread)
_JOB = {"state": "idle", "detail": ""}
_JOB_LOCK = threading.Lock()
_JOB_THREAD = None
# Strip both the current and the deprecated legacy auth name from every child env.
_ENV_DENY = ("OPENROUTER_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "BOB_AUTH", "TRACKER_AUTH")


def _clean_env():
    """os.environ minus credentials the install never needs (explicit list, so UV_*/proxy/cert vars survive)."""
    return {k: v for k, v in os.environ.items()
            if k not in _ENV_DENY and not k.startswith("ANTHROPIC_") and not k.endswith("_API_KEY")}


def litellm_status():
    p = os.path.expanduser("~/.local/bin/litellm")
    path = p if os.path.isfile(p) and os.access(p, os.X_OK) else (shutil.which("litellm") or "")
    with _JOB_LOCK:
        job = dict(_JOB)
    return {"installed": bool(path), "path": path, "version": _litellm_version(path), "job": job}


_DIST_RE = re.compile(r"^litellm-([0-9][A-Za-z0-9.+!_-]*)\.dist-info$")


def _litellm_version(path):
    """Read-only: from the resolved binary, walk up (<=4 levels) to a uv tool dir (holds uv-receipt.toml) and take the
    version from the `litellm-<ver>.dist-info` DIRECTORY NAME under its real site-packages. Nothing is opened or run."""
    if not path:
        return None
    try:
        d = os.path.dirname(os.path.realpath(path))
        for _ in range(4):
            if os.path.isfile(os.path.join(d, "uv-receipt.toml")) and not os.path.islink(os.path.join(d, "uv-receipt.toml")):
                break
            d = os.path.dirname(d)
        else:
            return None
        lib = os.path.join(d, "lib")
        for py in sorted(os.listdir(lib)):
            sp = os.path.join(lib, py, "site-packages")
            if py.startswith("python") and os.path.isdir(sp) and not os.path.islink(sp) and not os.path.islink(os.path.join(lib, py)):
                for n in os.listdir(sp):
                    m = _DIST_RE.match(n)
                    if m and os.path.isdir(os.path.join(sp, n)) and not os.path.islink(os.path.join(sp, n)):
                        return m.group(1)
    except OSError:
        pass
    return None


def _litellm_gate(confirm):
    uv = shutil.which("uv")
    if not uv:
        raise ModelError("LiteLLM is not installed and `uv` was not found on PATH; install uv, then try again")
    if not confirm:
        raise NeedsConfirm("LiteLLM is not installed. Continuing will run `uv tool install %s` once in the background "
                           "(uv downloads it with your own package-index settings; nothing else is installed)." % LITELLM_SPEC,
                           "confirm_litellm")
    return uv


def _install_job(uv):
    try:
        rc, out, err = update._run([uv, "tool", "install", LITELLM_SPEC], 900, env=_clean_env(),
                                   cwd=os.path.expanduser("~"))
        tail = " ".join((err or out or b"").decode("utf-8", "replace").split())[-400:]
        res = ("done", "") if rc == 0 else ("failed", tail or "uv exited %s" % rc)
    except Exception as e:                                   # never let the worker die silently
        res = ("failed", str(e)[:400])
    with _JOB_LOCK:
        _JOB.update(state=res[0], detail=res[1])


def _start_install():
    global _JOB_THREAD
    uv = shutil.which("uv")
    with _JOB_LOCK:
        if _JOB["state"] == "running" or not uv:
            return
        _JOB.update(state="running", detail="")
        _JOB_THREAD = threading.Thread(target=_install_job, args=(uv,), name="models-litellm-install", daemon=True)
        _JOB_THREAD.start()


def start_litellm_install(confirm=False):
    if litellm_status()["installed"]:
        return 200, {"ok": True, "litellm": litellm_status(), "already": True}
    _litellm_gate(confirm)
    _start_install()
    return 200, {"ok": True, "litellm": litellm_status()}


_KEYSRC_RE = re.compile(r'^\s*\.\s+("[A-Za-z0-9_${}:/.-]*lib\.sh")\s*(?:#.*)?$', re.M)
_HOME_RE = re.compile(r"\$\{HOME\}|\$HOME")
_DEF_RE = re.compile(r"\$\{(\w+):-([^${}]*)\}")


def _resolve_source(quoted):
    """The file a `. "<path>"` line sources, resolved with $HOME / ${HOME} and ${VAR:-default} only (a set env var
    wins, as in bash); None when anything else would need expanding."""
    home = os.environ.get("HOME") or ""
    text = _HOME_RE.sub(lambda m: home, quoted.strip('"'))
    text = _DEF_RE.sub(lambda m: os.environ.get(m.group(1)) or m.group(2), text)
    return None if "$" in text else text


def _safe_file(path):
    """A regular file we own that no group/other can write -- the only thing a created wrapper may be told to source."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o022


def key_source_line():
    """`. "<script>"`: the line the user's own scanned wrappers use to source their OpenRouter key script (it defines
    `or_key`), or "". Only a double-quoted path of plain characters (no `$(`, backtick, space or `~`) is accepted, and
    only when the wrapper and the sourced file are regular files owned by this user that group/other cannot write;
    wrappers in WRAPPER_BIN_DIR are preferred. Bob never holds, reads or writes the key itself -- a created
    wrapper sources the same script at run time (A5)."""
    base = os.path.abspath(config.WRAPPER_BIN_DIR)
    for w in sorted(_cached(), key=lambda w: os.path.dirname(w["path"]) != base):
        text = _read_wrapper(w["path"])
        m = _KEYSRC_RE.search(text or "")
        if not (m and "or_key" in text and _safe_file(w["path"])):
            continue
        target = _resolve_source(m.group(1))
        if target and os.path.isabs(target) and _safe_file(target):
            return ". " + m.group(1)
    return ""


def or_key_source():
    """True when a scanned wrapper shows where the OpenRouter key script is (Create needs it). Presence only."""
    return bool(key_source_line())


def api_wrapper_action(body):
    """POST /api/models/wrapper dispatcher over a FIXED action set -> (http status, body). The caller has already
    required a local, writable, same-site request; the body never carries argv, env names, yaml text or other paths."""
    if not isinstance(body, dict):
        return 400, {"error": "bad body: expected a JSON object"}
    act = body.get("action")
    try:
        if act == "sync":
            return 200, dict(sync_aliases(body.get("path")), ok=True)
        if act == "sync_all":
            return 200, sync_all_sources()
        if act == "create":
            return 200, create_wrapper(body.get("name"), body.get("confirm_litellm") is True)
        if act == "test":
            return start_wrapper_test(body)
        if act == "restart_proxy":
            e = _mix_proxy_entry(body.get("path"))
            live = live_panes(e["path"])
            if live and body.get("confirm") is not True:
                raise NeedsConfirm("Restarting %s's LiteLLM proxy interrupts %d live Bob pane(s) for a few seconds: %s." % (
                    e["name"], len(live), ", ".join(str(x.get("title") or x.get("id")) for x in live)), "confirm")
            return 202, {"ok": True, "restarting": start_proxy_restart([e["path"]])}
        if act == "upgrade":
            return 200, upgrade_wrapper(body.get("path"))
        if act == "recreate":
            return 200, recreate_wrapper(body.get("path"), body.get("confirm") is True, body.get("token") or "")
        if act == "install_litellm":
            return start_litellm_install(body.get("confirm_litellm") is True)
    except NeedsConfirm as e:
        return 409, e.payload
    except ModelError as e:
        return 400, {"error": str(e)}
    return 400, {"error": "unknown action"}


def api_session_models(body):
    """POST /api/session/models -> (http status, body): save the resume dialog's role picks onto the session's
    mix.json record, then the caller resumes exactly as before. The request names only a session id, a scanned
    wrapper and role ids; it never supplies argv, env names or paths. The caller has already applied
    `term_gate.guard` (the same gate as `/api/term/pty`)."""
    from . import registry
    from .providers import claude
    if not isinstance(body, dict):
        return 400, {"error": "bad body: expected a JSON object"}
    sid = body.get("id")
    if not isinstance(sid, str) or not claude.safe_path_component(sid):
        return 400, {"error": "a valid session id is required"}
    provider = registry.provider_for(sid)
    if provider is None or provider.prefix != "":
        return 400, {"error": "only Claude sessions have model picks"}
    wrapper, roles = body.get("wrapper"), body.get("roles")
    if not isinstance(wrapper, str):
        return 400, {"error": "a wrapper is required"}
    if not isinstance(roles, dict):
        return 400, {"error": "roles must be an object"}
    rt = claude.resume_target(sid)
    if rt.get("action") == "attach":
        return 409, {"error": "This session is running in a background job; stop it first, then change its models."}
    target = rt.get("sid") or sid
    kind, note = repick_kind(wrapper_for(target))
    if not kind:
        return 400, {"error": note}
    try:
        entry, _clean = validate(wrapper, roles, resume=True)
        if entry["kind"] != kind:
            return 400, {"error": "Models can be saved only on a %s wrapper for this session; pick another wrapper "
                                 "without Models for a one-off switch." % kind}
        out = save_session_roles(target, wrapper, roles)
    except ModelError as e:
        return 400, {"error": str(e)}
    live = False
    tv = sys.modules.get("bob.term_vt")
    if tv is not None:
        try:
            with tv._LOCK:
                live = tv._session_pty(target) is not None
        except Exception:
            live = False
    out = dict(out, sid=target, live_pane=live)
    return 200, out


def _missing_wrappers(present):
    """Wrapper paths mix.json remembers (Bob-created, or a recorded launch) that are gone from the bin dir, in the
    shape Recreate needs. Only paths recreate_wrapper would accept; never one the scan listed or that is on PATH."""
    base = os.path.abspath(config.WRAPPER_BIN_DIR)
    created = _created()
    paths = list(created) + [r.get("wrapper") for r in _sessions().values() if isinstance(r, dict)]
    out, seen = [], set(present)
    for p in paths:
        if (not isinstance(p, str) or p in seen or os.path.abspath(p) != p or os.path.dirname(p) != base
                or not NAME_RE.match(os.path.basename(p)) or os.path.lexists(p) or shutil.which(os.path.basename(p))):
            continue
        seen.add(p)
        out.append({"path": p, "name": os.path.basename(p), "kind": "missing", "missing": True, "servable": [], "live_sessions": 0,
                    "recreatable": "auto" if isinstance(created.get(p), dict) else "confirm"})
    return out


def _role_conflicts(wrappers, cmap):
    """{wrapper path: [{role, id, reason, choices, tier, tier_ok, state, fallback}]}: configured MIX_ROLES defaults the
    wrapper can't serve, that rolled up as unroutable, or that sit outside the role's tier (decision 8: a wrong-tier or
    unroutable mapping is auto-replaced, so it is reported now instead of the former "never a tier conflict"). The SPA
    only renders this and asks; nothing is replaced silently."""
    health = model_health(cmap)
    out = {}
    or_tiers = accounts.openrouter_tiers()
    for w in wrappers:
        rows = []
        sv = w.get("servable") or []
        aliases = w.get("aliases") or ()
        for role, mid in role_defaults().items():
            if not mid or role not in (w.get("pickable") or ()):
                continue
            c = cmap.get(mid)
            pending = (c and c.get("pending")) or any(a["name"] == mid and _alias_state(a, cmap) == "pending"
                                                      for a in aliases)
            if pending:
                continue                         # the key's listing isn't loaded yet: the saved default still launches
            tier = tier_of(mid, or_tiers)
            tier_ok = tier is None or ROLE_TIER.get(role) in (None, tier)
            h = health.get((w["path"], mid)) or {}
            state = h.get("state")
            if mid in sv and tier_ok and state not in ("unroutable", "removed", "proxy_stale"):
                continue
            if mid not in sv:
                reason = c["blocked_reason"] if c and c.get("blocked") else "not available on %s" % w.get("name", "")
            elif state == "unroutable":
                reason = "unroutable: %s" % mid
            elif state == "removed":
                reason = "removed from your key"
            elif state == "proxy_stale":
                reason = "the proxy is out of date or down"
            elif not tier_ok and tier is not None:
                reason = "not a %s model (it is %s)" % (TIER_LABEL[ROLE_TIER[role]], TIER_LABEL[tier])
            else:
                reason = "not healthy on %s" % w.get("name", "")
            choices = [i for i in (w.get("servable_by_role") or {}).get(role, []) if not (cmap.get(i) or {}).get("blocked")]
            rows.append({"role": role, "label": role_label(role), "id": mid,
                         "id_label": display_label(mid, route_source(w, mid)),
                         "reason": reason, "tier": tier, "tier_ok": tier_ok, "state": state,
                         "fallback": fallback_for(w, role, mid, cmap, health),
                         "choices": choices,
                         "choices_labels": [display_label(i, route_source(w, i)) for i in choices]})
        if rows:
            out[w["path"]] = rows
    return out


def _listing_label(enabled, st):
    """The server's one line about the key's listing for the picker ("" when nothing needs saying)."""
    if not enabled or (st["known"] and not st["stale"]):
        return ""
    if st["known"]:
        return "Your OpenRouter key's model list is from %s ago \u2014 the last refresh failed (%s)" % (
            accounts._acct_age(time.time() - st["at"]) if st["at"] else "a while", st["error"] or "error")
    if st["state"] in ("error", "rejected"):
        return ("Your OpenRouter key's model list couldn't be loaded (%s) \u2014 no OpenRouter model is offered until it "
                "loads" % (st["error"] or st["state"]))
    return "Loading your OpenRouter key's models\u2026"


def api_models(refresh=False):
    """The GET /api/models body: roles, catalog, defaults, wrappers (PLAIN first), and what Create needs (uv, LiteLLM,
    the key source's presence). No secret and no wrapper source."""
    en = _or_enabled()
    st = accounts.openrouter_listing_status()
    wr = discover(refresh)
    cat = catalog(wr)
    if not en:                                       # no OpenRouter key: plain claude and Anthropic ids only
        wr, cat = [], [c for c in cat if c["provider"] == gateway.ANTHROPIC]
    cmap = {c["id"]: c for c in cat}
    for c in cat:
        c["label"] = display_label(c["id"], "claude" if c["provider"] == gateway.ANTHROPIC else "openrouter")
    ws, created = [], _created()
    auto = store._load_json(config.MIX_FILE, {}).get("auto_sync")
    auto = auto if isinstance(auto, dict) else {}
    blocked = [{"id": c["id"], "reason": c["blocked_reason"], "tier": c["tier"]} for c in cat if c.get("blocked")]
    or_tiers = accounts.openrouter_tiers()
    mapping = current_mapping(wr)
    health = model_health(cmap)
    # Blocked ids per role (shown disabled with their reason): the role's tier, plus any id the user mapped to it.
    blocked_by_role = {r: [b for b in blocked if ROLE_TIER[r] is None or b["tier"] == ROLE_TIER[r] or b["id"] in mapping[r]]
                       for r in ROLE_IDS}

    def with_tiers(entry):
        sv = _servable(entry, cmap)
        tiers = _servable_tiers(entry, cmap, or_tiers)
        by_role = _servable_by_role(entry, sv, tiers, mapping)
        pinned = {r: [m for m in by_role[r] if m in mapping[r]] for r in ROLE_IDS}
        return dict(entry, servable=sv, servable_tier=tiers, servable_by_role=by_role, pinned=pinned,
                    default_blocked=blocked_defaults(entry, cmap))

    def alias_blocked(entry):
        """{role: rows} of this mix wrapper's aliases whose OpenRouter upstream the key no longer lists (same role
        filter as blocked_by_role: the upstream's tier, Supervisor all, plus roles the alias is mapped to)."""
        out = {r: [] for r in ROLE_IDS}
        if entry["kind"] != "mix":
            return out
        for a in entry.get("aliases") or ():
            if _alias_state(a, cmap) != "blocked":
                continue
            up = a.get("upstream") or ""
            row = {"id": a["name"], "reason": "routes to %s — %s" % (up or "an unknown model", REMOVED),
                   "tier": tier_of(up, or_tiers) if up else None}
            for r in ROLE_IDS:
                if ROLE_TIER[r] is None or row["tier"] == ROLE_TIER[r] or a["name"] in mapping[r]:
                    out[r].append(row)
        return out

    for w in wr:
        w = with_tiers(dict(w, live_sessions=live_count(w["path"])))
        w["blocked"] = blocked if w["kind"] != "plain" else []
        ab = alias_blocked(w)
        w["blocked_by_role"] = ({r: blocked_by_role[r] + ab[r] for r in ROLE_IDS} if w["kind"] != "plain"
                                else {r: [] for r in ROLE_IDS})
        w["proxy"] = proxy_status(w)
        saved = role_defaults()
        w["role_health"] = {}
        w["role_sources"] = {}
        for role in ROLE_IDS:
            mid = saved.get(role) or (w.get("role_defaults") or {}).get(role)
            w["role_sources"][role] = route_source(w, mid or "")
            if mid:
                t = tier_of(mid, or_tiers)
                h = health.get((w["path"], mid)) or {}
                w["role_health"][role] = {"picked": mid, "label": display_label(mid, w["role_sources"][role]),
                                          "state": h.get("state") or "ok", "via": h.get("via"),
                                          "cls": h.get("cls"), "tier": t,
                                          "tier_ok": t is None or ROLE_TIER.get(role) in (None, t)}
        if w.get("bg_parity") == "tracker" and not w.get("created"):
            w["bg_parity_snippet"] = GATEWAY_SNIPPET_FOR_USER
        w["auto_sync"] = auto.get(w["path"]) if w["kind"] == "mix" else None
        with _TEST_LOCK:
            w["test"] = dict(_TEST[w["path"]]) if w["path"] in _TEST else None
        rec = created.get(w["path"])
        w["upgradable"] = isinstance(rec, dict) and int(rec.get("template") or 1) < TEMPLATE_VERSION
        if w.get("proxy_in_pane"):
            w["managed_name"] = managed_name(w)             # A6: the one-click managed copy's name
        ws.append(w)
    allw = [dict(with_tiers(plain_entry()), blocked_by_role={r: [] for r in ROLE_IDS})] + ws
    anchors = accounts.openrouter_anchors()
    if en:
        defaults = {"wrapper": default_wrapper(wr), "roles": role_defaults()}
    else:
        defaults = {"wrapper": PLAIN if default_wrapper([]) == PLAIN else "",
                    "roles": {r: m for r, m in role_defaults().items() if m in cmap}}   # Anthropic catalog only
    defaults["picker_wrapper"] = PLAIN           # the New-session picker starts on plain claude (user decision, R3 B1)
    return {"roles": [{"id": i, "label": role_label(i), "env": CLAUDE_ENV[i][0],
                       "tier": ROLE_TIER[i], "hint": role_hint(i, anchors, en)} for i in ROLE_DISPLAY],
            "tier_labels": dict(TIER_LABEL, unclassified=accounts._ACCT_TIERS[-1][1]),
            "labels": {"mapped": "your mapping", "none_in_tier": "No model of this tier on this wrapper \u2014 see \u24d8",
                       "removed": REMOVED},
            "openrouter": {"enabled": en, "known": st["known"], "label": _listing_label(en, st)},
            "blocked_by_role": blocked_by_role,
            "catalog": cat, "role_conflicts": _role_conflicts(allw, cmap) if en else {},
            "health": _id_health_map(cmap) if en else {},
            "defaults": defaults,
            "wrappers": allw + (_missing_wrappers([w["path"] for w in ws]) if en else []),
            "scanning": scanning(), "uv": bool(shutil.which("uv")), "litellm": litellm_status(),
            "or_key_source": or_key_source(), "create_ready": bool(gateway._saved_or_key()),
            "key_set": bool(gateway._saved_or_key()), "listing_known": _listing()[1],
            "model_auto_apply": config.model_auto_apply(), "upgrades": upgrade_state()}


# --------------------------------------------------------------------------------- auto-apply (P3): heal, then
# upgrade, within each role's own source, on the model-sources thread. Never a request handler, never a test run,
# never while MODEL_AUTO_APPLY is off; the only writes are MIX_ROLES (config.json, validated) and mix.json
# auto_roles + upgrades. A reverted or failed (role, from) pair is never re-applied.
_UP_CAP = 50
_CC_CAT_IDS_RE = re.compile(r'^claude-[a-z]+-[0-9][0-9a-z-]*$')


def upgrade_state():
    """mix.json `upgrades` -> {seq, seen, items}; defaults when absent. Never writes, never a secret."""
    d = (store._load_json(config.MIX_FILE, {}) or {})
    up = d.get("upgrades") if isinstance(d, dict) else None
    if not isinstance(up, dict):
        return {"seq": 0, "seen": 0, "items": []}
    items = up.get("items") if isinstance(up.get("items"), list) else []
    out = []
    for i in items:
        if isinstance(i, dict):
            i = dict(i)
            i["from_label"] = display_label(i.get("from", ""), i.get("source"))
            i["to_label"] = display_label(i.get("to", ""), i.get("source"))
            out.append(i)
    return {"seq": int(up.get("seq") or 0), "seen": int(up.get("seen") or 0), "items": out}


def _auto_roles():
    d = store._load_json(config.MIX_FILE, {}) or {}
    ar = d.get("auto_roles")
    return ar if isinstance(ar, dict) else {}


def _up_pinned_pairs():
    """{(role, from_id)} pairs a revert or a failure already pinned -- never auto-re-applied."""
    return {(i.get("role"), i.get("from")) for i in upgrade_state()["items"]
            if i.get("state") in ("reverted", "failed")}


def hooks_or_only(config_dir):
    """True when <config_dir>/hooks.py strips client credentials ONLY for OpenRouter deployments -- the literal
    `_is_or_base(` guards the strip (E0). A regular non-symlink file ≤ 64 KiB, stat first; a miss or unreadable
    file is False. Never reads a key, header or URL."""
    if not isinstance(config_dir, str) or not config_dir:
        return False
    path = os.path.join(config_dir, "hooks.py")
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
            return False
        with open(path, "rb") as f:
            raw = f.read(65536 + 1)
    except OSError:
        return False
    if len(raw) > 65536:
        return False
    return "_is_or_base(" in raw.decode("utf-8", "replace")


def _keyless_claude_route(entry):
    """True when the wrapper's yaml already routes a `claude-*` id outside the fence key-less: exactly
    `{ model: anthropic/<id> }` (no api_key, no api_base -- the route `_parse_aliases` recorded)."""
    return any((a.get("route") == "claude" and _CC_CAT_IDS_RE.match(a.get("name") or ""))
               for a in (entry or {}).get("aliases") or ())


def _claude_alias_ids(entry, names_outside):
    """The Claude-subscription ids the E4 sync adds inside the fence: cli_catalog()'s latest (main) ids and its
    catalog rows (overflow), each matching the concrete `claude-<fam>-<n>` grammar, not api_retired and not an
    existing model_name outside the fence. Deduped, order-stable."""
    cat = cli_catalog() or {}
    succ = cat.get("successors") or {}
    ids, seen = [], set()

    def add(mid):
        if (isinstance(mid, str) and _CC_CAT_IDS_RE.match(mid)
                and not bool((succ.get(mid) or {}).get("api_retired"))
                and mid not in names_outside and mid not in seen):
            seen.add(mid)
            ids.append(mid)
    for tier in TIERS:
        add((cat.get("latest") or {}).get(tier))
    for r in cat.get("rows") or ():
        if isinstance(r, dict):
            add(r.get("id"))
    return ids


def _or_latest_target(fam):
    """The concrete id the key listing's `~anthropic/<fam>-latest` alias points at, only when that target is itself
    in the key's list. The `~` id is never returned. None when the alias is absent, unlisted or unknown."""
    alias = "~anthropic/claude-%s-latest" % fam
    try:
        body = accounts.openrouter_models() or {}
        listed, target = set(), None
        for m in body.get("models") or ():
            if not isinstance(m, dict):
                continue
            i = m.get("id")
            if isinstance(i, str) and ID_RE.match(i):
                listed.add(i)
            if i == alias:
                t = m.get("alias_of")
                if isinstance(t, str) and ID_RE.match(t):
                    target = t
        return target if (target and target in listed) else None
    except Exception:
        return None


def newest_for(entry, role, current):
    """The strictly-newer, same-family id for `current` within its own source, or None. Claude -> the catalog's
    `latest[tier]`; OpenRouter -> the target of the family's `~anthropic/claude-<fam>-latest` alias (never the `~`
    id itself). A non-Anthropic vendor id, an unversioned id and a new family are never offered as an upgrade."""
    src = route_source(entry, current)
    if not src or not isinstance(current, str) or not ID_RE.match(current):
        return None
    cur = util.claude_version(current)
    if cur is None:
        return None
    fam = cur[0]
    if src == "claude":
        want_tier = ROLE_TIER.get(role) if ROLE_TIER.get(role) is not None else tier_of(current)
        cand = (cli_catalog() or {}).get("latest", {}).get(want_tier) if want_tier else None
        v = util.claude_version(cand) if isinstance(cand, str) else None
        return cand if (v and v[0] == fam and v > cur) else None
    if src != "openrouter":
        return None
    target = _or_latest_target(fam)
    v = util.claude_version(target) if target else None
    return target if (v and v[0] == fam and v > cur) else None


def heal_for(entry, role, current):
    """A saved id that is unroutable or sits in another tier than its role gets `fallback_for` (same role tier, same
    source). e.g. `amazon/ergo-*` under `implementer` -> the cheapest healthy sonnet-tier OpenRouter id. One-shot in
    the sense that a revert pins the user's id (recorded by `apply_upgrades`)."""
    cmap = {c["id"]: c for c in catalog(_cached())}
    return fallback_for(entry, role, current, cmap)


def _applyable(entry, role, cur, mid, cmap, health):
    """The new id is within the role's own source and tier, servable and healthy, and (for a mix wrapper) an explicit
    model_name while the proxy isn't mid re-alias."""
    if not mid or not ID_RE.match(mid) or mid == cur:
        return False
    if route_source(entry, mid) != route_source(entry, cur):
        return False
    want_tier = ROLE_TIER.get(role) if ROLE_TIER.get(role) is not None else tier_of(cur)
    got_tier = tier_of(mid)
    if want_tier and got_tier is not None and got_tier != want_tier:
        return False
    if not _is_healthy(health.get((entry["path"], mid))):
        return False
    if entry.get("kind") == "mix":
        if not _explicit_name(entry, mid):
            return False
        ps = proxy_status(entry) or {}
        if ps.get("aliases_pending"):
            return False
    return True


def _rewrite_mix_roles(text):
    """Rewrite MIX_ROLES in config.json (validated) and keep the in-process attr the callers read consistent."""
    ok, clean = config._v_mix_roles(text)
    if not ok:
        return False
    config.MIX_ROLES = clean
    def mut(d):
        if d.get("MIX_ROLES") == clean:
            return False
        d["MIX_ROLES"] = clean
        return True
    try:
        store._update_json(config.CONFIG_FILE, mut)
    except Exception:
        pass
    return True


def _up_record(entry, kind, role, src, cur, target, reason):
    """Append one applied item (cap 50), bump seq, and set auto_roles[path][role]. Returns True when seq moved."""
    path = entry["path"]
    now = int(time.time())
    changed = [False]

    def mut(d):
        up = d.setdefault("upgrades", {})
        if not isinstance(up, dict):
            up = d["upgrades"] = {}
        items = [i for i in up.get("items", []) if isinstance(i, dict)]
        items.append({"id": "%d-%d" % (now, len(items)), "kind": kind, "scope": path, "role": role,
                      "source": src, "from": cur, "to": target, "reason": reason, "at": now, "state": "applied"})
        up["items"] = items[-_UP_CAP:]
        up["seq"] = int(up.get("seq") or 0) + 1
        ar = d.setdefault("auto_roles", {})
        if not isinstance(ar, dict):
            ar = d["auto_roles"] = {}
        ar.setdefault(path, {})[role] = target
        changed[0] = True
        return True
    store._update_json(config.MIX_FILE, mut)
    return changed[0]


def apply_upgrades():
    """One auto-apply pass, on the model-sources thread: heal then upgrade each saved MIX_ROLES role and each blank
    role whose wrapper default is a versioned id, within the role's own source, only to an id the seam judges
    servable + healthy (and, for a mix wrapper, present in its yaml while the proxy isn't re-aliasing). Heals first,
    then upgrades; a reverted or failed pair is never re-applied. Writes MIX_ROLES + mix.json auto_roles/upgrades
    and bumps `models` once when anything actually applied. Never a request handler or a test run."""
    if not config.model_auto_apply():
        return
    try:
        wrappers = _cached()
        cmap = {c["id"]: c for c in catalog(wrappers)}
        health = model_health(cmap)
        saved = role_defaults()
        pinned = _up_pinned_pairs()
        dw = default_wrapper(wrappers)          # the configured MIX_WRAPPER entry (PLAIN, a scanned path, or "")
        entries = [plain_entry()] + wrappers
        changed = False
        out_roles = dict(saved)
        for w in entries:
            entry = wrapper_entry(w["path"]) or w if w["path"] != PLAIN else w
            if entry.get("kind") not in ("mix", "or-lib", "plain"):
                continue
            configured = entry["path"] == dw
            own = entry.get("role_defaults") or {}
            for role in entry.get("pickable", ()):
                cur = (saved.get(role) if configured else "") or own.get(role) or ""
                if not cur or (role, cur) in pinned:
                    continue
                if entry.get("kind") == "plain" and util.claude_version(cur) is None:
                    continue
                src = route_source(entry, cur)
                if not src:
                    continue
                h = health.get((entry["path"], cur)) or {"state": "ok", "cls": None, "bad": 0}
                tier = tier_of(cur)
                tier_bad = tier is not None and ROLE_TIER.get(role) not in (None, tier)
                kind, target, reason = None, None, ""
                if h.get("state") in ("unroutable", "removed", "suspect", "proxy_stale") or tier_bad:
                    kind, target, reason = "heal", fallback_for(entry, role, cur, cmap, health), (
                        "healed: %s (was %s)" % (h.get("state") if not tier_bad else "a " + tier + "-tier model", cur))
                else:
                    up = newest_for(entry, role, cur)
                    if up:
                        kind, target, reason = "upgrade", up, "newer %s model in your subscription" % src
                if not kind or not target:
                    continue
                if not _applyable(entry, role, cur, target, cmap, health):
                    continue
                if _up_record(entry, kind, role, src, cur, target, reason):
                    changed = True
                if configured and role in saved:
                    out_roles[role] = target
        if out_roles != saved:
            _rewrite_mix_roles("".join("%s=%s\n" % (r, m) for r, m in out_roles.items()))
        if changed:
            _models_bump("apply")
    except Exception:
        pass


def _first_bad(mid):
    """The FIRST not_found/guardrail/permission signal for `mid` (from the 24 h api-error rollup or a wrapper-Test
    probe), or None. One bad signal is enough: a revert fires on the first such error, not the unroutable threshold."""
    rollup, _ = _apierr_rollup()
    for r in rollup.get(mid) or ():
        if isinstance(r, dict) and r.get("cls") in _HR_BAD:
            return r.get("cls")
    d = (store._load_json(config.MIX_FILE, {}) or {})
    probes = d.get("probes") if isinstance(d.get("probes"), dict) else {}
    for wp in probes.values():
        if isinstance(wp, dict) and isinstance(wp.get(mid), dict) and wp[mid].get("cls") in _HR_BAD:
            return wp[mid].get("cls")
    return None


def _revert_on_failure():
    """Runs after `apply_upgrades` on the same apierr/probe wake: the first bad error recorded for an auto-applied id
    restores its `from` (or the next fallback for a heal), marks the item failed, and the pair is pinned."""
    if not config.model_auto_apply():
        return
    try:
        st = upgrade_state()
        for item in st["items"]:
            if item.get("state") != "applied":
                continue
            to = item.get("to")
            if not to or not _first_bad(to):
                continue
            restore = item.get("from")
            if item.get("kind") == "heal":
                entry = wrapper_entry(item.get("scope")) if isinstance(item.get("scope"), str) else None
                if entry is not None:
                    nxt = fallback_for(entry, item.get("role"), item.get("from"),
                                       {c["id"]: c for c in catalog(_cached())})
                    if nxt and nxt != to:
                        restore = nxt
            saved = role_defaults()
            if item.get("role") in saved and saved[item.get("role")] == to and restore:
                _rewrite_mix_roles("".join("%s=%s\n" % (r, m if m != to else restore) for r, m in saved.items()))
            rid = item.get("id")

            def mut(d):
                up = d.setdefault("upgrades", {})
                if not isinstance(up, dict):
                    return False
                hit = False
                for i in up.get("items", []):
                    if isinstance(i, dict) and i.get("id") == rid and i.get("state") == "applied":
                        i["state"] = "failed"
                        hit = True
                if not hit:
                    return False
                ar = d.get("auto_roles")
                if isinstance(ar, dict) and isinstance(ar.get(item.get("scope")), dict):
                    ar[item["scope"]].pop(item.get("role"), None)
                return True
            store._update_json(config.MIX_FILE, mut)
    except Exception:
        pass


def api_upgrade_action(body):
    """POST /api/models/upgrades -> (status, body): revert one applied item (restore its `from` for that role and pin
    the pair) or dismiss (seen = seq). Local, writable, same-site caller already enforced. Never a secret."""
    if not isinstance(body, dict):
        return 400, {"error": "bad body: expected a JSON object"}
    act = body.get("action")
    st = upgrade_state()
    if act == "dismiss":
        def seen_mut(d):
            up = d.setdefault("upgrades", {})
            if not isinstance(up, dict):
                up = d["upgrades"] = {}
            if up.get("seen") == st["seq"]:
                return False
            up["seen"] = st["seq"]
            return True
        store._update_json(config.MIX_FILE, seen_mut)
        _models_bump("dismiss")
        return 200, {"ok": True, "seen": st["seq"]}
    if act == "revert":
        rid = body.get("id")
        item = next((i for i in st["items"] if i.get("id") == rid), None)
        if item is None:
            return 400, {"error": "unknown upgrade id"}
        if item.get("state") != "applied":
            return 400, {"error": "that change is not applied"}
        role, frm = item.get("role"), item.get("from")
        saved = role_defaults()
        if role in saved and saved[role] == item.get("to"):
            _rewrite_mix_roles("".join("%s=%s\n" % (r, m if m != item.get("to") else frm)
                                       for r, m in saved.items()))
        def revert_mut(d):
            up = d.setdefault("upgrades", {})
            items = [i for i in up.get("items", []) if isinstance(i, dict)]
            hit = False
            for i in items:
                if i.get("id") == rid and i.get("state") == "applied":
                    i["state"] = "reverted"
                    hit = True
            if not hit:
                return False
            ar = d.get("auto_roles")
            if isinstance(ar, dict) and isinstance(ar.get(item.get("scope")), dict):
                ar[item["scope"]].pop(role, None)
            return True
        if store._update_json(config.MIX_FILE, revert_mut):
            _models_bump("revert")
            return 200, {"ok": True, "reverted": rid}
    return 400, {"error": "unknown action"}


def sync_all_sources():
    """The one Config -> Models Sync: refresh every source, then publish the aliases (OpenRouter + Claude, E4) into
    every scanned mix wrapper. Returns the model_sources body plus a per-wrapper result; a wrapper's refusal is
    reported per-wrapper, never fatal. The proxy restart stays on the wrapper's next launch (no cycle here)."""
    sources = model_sources(True)
    per = {}
    for w in _cached():
        if w.get("kind") == "mix" and w.get("config_dir"):
            try:
                per[w["path"]] = sync_aliases(w["path"])
            except ModelError as err:
                per[w["path"]] = {"error": str(err)}
    _models_bump("sync")
    return {"ok": True, "sources": sources["sources"], "wrappers": per}


# --------------------------------------------------------------------------------- per-subscription catalog (P0)
# One registry over the three model sources (Claude subscription, OpenRouter key, Auggie); each listing's rows are
# tagged `source`. Pushed to the page via events.bump_models on a real change -- never polled by the client.

def auggie_model():
    """The one model Auggie keeps (~/.augment/settings.json `model`), or None. E0-bounded: one stat + one
    ≤1 MiB read, `model` only, no socket, no write."""
    path = os.path.join(config.AUGMENT_DIR, "settings.json")
    try:
        if os.lstat(path).st_size > 1024 * 1024:
            return None
        with open(path, "rb") as f:
            raw = f.read(1024 * 1024 + 1)
    except OSError:
        return None
    if len(raw) > 1024 * 1024:
        return None
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    m = d.get("model")
    return m if isinstance(m, str) and ID_RE.match(m) else None


def _stat_ns(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def _catalog_stamp():
    """(dir mtime_ns, ((name, mtime_ns, size) of each *-cc.json / *-ccd.json)) -- one scandir, stat only."""
    try:
        files = []
        with os.scandir(config.MODEL_CATALOG_DIR) as it:
            for e in it:
                if e.is_file() and (e.name.endswith("-cc.json") or e.name.endswith("-ccd.json")):
                    st = e.stat()
                    files.append((e.name, st.st_mtime_ns, st.st_size))
        return (_stat_ns(config.MODEL_CATALOG_DIR), tuple(sorted(files)))
    except OSError:
        return (None, ())


_CATALOG_MEMO = [None, None]          # (stamp, result); result None means a real miss


def _read_catalog_file(name):
    """Regular non-symlink ≤256 KiB catalog file -> dict or None. Never *.badges.json / published-floor.json
    (callers only pass *-cc.json / *-ccd.json names)."""
    path = os.path.join(config.MODEL_CATALOG_DIR, name)
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > 262144:
        return None
    try:
        with open(path, "rb") as f:
            raw = f.read(262144 + 1)
    except OSError:
        return None
    if len(raw) > 262144:
        return None
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _catalog_label(at_ms):
    if not isinstance(at_ms, (int, float)):
        return ""
    try:
        return "as of " + time.strftime("%b %d %Y", time.gmtime(at_ms / 1000.0))
    except (ValueError, OSError, OverflowError):
        return ""


def _parse_cli_catalog():
    """The newest regular *-cc.json's config: latest/gateway per tier, its models[], and its paired *-ccd.json
    successor map (api_retired = removed). None when nothing parses (caller falls back to ANTHROPIC_MODELS)."""
    try:
        entries = [e.name for e in os.scandir(config.MODEL_CATALOG_DIR) if e.is_file() and e.name.endswith("-cc.json")]
    except OSError:
        return None
    best = None
    for name in entries:
        d = _read_catalog_file(name)
        if not d:
            continue
        fetched = d.get("fetchedAt")
        if not isinstance(fetched, (int, float)):
            continue
        if best is None or fetched > best[0]:
            best = (fetched, name, d)
    if best is None:
        return None
    fetched, name, d = best
    ccat = d.get("catalog") if isinstance(d.get("catalog"), dict) else {}
    cfg = ccat.get("config") if isinstance(ccat.get("config"), dict) else {}
    pat = cfg.get("provider_alias_targets") if isinstance(cfg.get("provider_alias_targets"), dict) else {}
    models = cfg.get("models") if isinstance(cfg.get("models"), list) else []
    latest, gateway, rows, seen = {}, {}, [], set()
    for m in models:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        if not isinstance(mid, str) or not ID_RE.match(mid) or mid in seen:
            continue
        seen.add(mid)
        section = m.get("section")
        nm = m.get("name")
        rows.append({"id": mid, "name": nm if isinstance(nm, str) and nm else mid,
                     "section": section if isinstance(section, str) else None})
    for tier in ("opus", "sonnet", "haiku", "fable"):
        t = pat.get(tier)
        if not isinstance(t, dict):
            continue
        dflt = t.get("default")
        if isinstance(dflt, str) and ID_RE.match(dflt):
            latest[tier] = dflt
        pp = t.get("per_provider") if isinstance(t.get("per_provider"), dict) else {}
        gw = pp.get("gateway")
        if isinstance(gw, str) and ID_RE.match(gw):
            gateway[tier] = gw
    successors = {}
    ccd = _read_catalog_file(name[:-len("-cc.json")] + "-ccd.json")
    if ccd:
        ccat = ccd.get("catalog") if isinstance(ccd.get("catalog"), dict) else {}
        cfg = ccat.get("config") if isinstance(ccat.get("config"), dict) else {}
        succ = cfg.get("model_successors") if isinstance(cfg.get("model_successors"), dict) else {}
        for mid, s in succ.items():
            if isinstance(mid, str) and isinstance(s, dict):
                successors[mid] = {"model": s.get("model") if isinstance(s.get("model"), str) else None,
                                   "moves_sessions": s.get("moves_sessions") is True,
                                   "api_retired": s.get("api_retired") is True}
    account = name[:-len("-cc.json")].rsplit("-", 1)[0]
    return {"latest": latest, "gateway": gateway, "rows": rows, "successors": successors,
            "at": fetched, "account": account, "label": _catalog_label(fetched)}


def cli_catalog():
    """Parse the per-subscription Claude catalog (E0 bounds: no process, no socket, only *-cc.json/*-ccd.json).
    Memoised on a stat stamp: a changed stamp re-parses and wakes the model-sources thread; an unchanged stamp
    returns the memo. None means a real miss -- callers fall back to ANTHROPIC_MODELS."""
    stamp = _catalog_stamp()
    if _CATALOG_MEMO[0] == stamp:
        return _CATALOG_MEMO[1]
    result = _parse_cli_catalog()
    _CATALOG_MEMO[0], _CATALOG_MEMO[1] = stamp, result
    if result is not None:
        sources_wake("catalog")
    return result


_SOURCES_WAKE = threading.Event()
_SOURCES_THREAD = [None]


def sources_wake(reason):
    """Wakes the model-sources thread (idempotent; the Event is cleared before each pass so a wake during a pass
    re-arms). Never raises; cheap enough to call once per real change, never per sweep or per check."""
    try:
        _SOURCES_WAKE.set()
    except Exception:
        pass


def _under_test():
    """The model-sources thread must not auto-apply during a test run (E1: "never a test run"); the functions
    themselves stay directly callable so the P3 tests exercise them without the background thread racing them."""
    return "unittest" in sys.modules


def _sources_pass():
    """One model-sources pass: P3's auto-apply (heal/upgrade, then revert-on-first-failure) and P4's proxy
    auto-cycle. Driven purely by wakes, never a timer. The thread skips its pass under a test run."""
    if _under_test():
        return
    apply_upgrades()
    _revert_on_failure()
    _autocycle_pass()


_AUTOCYCLE_MIN, _AUTOCYCLE_MAX, _AUTOCYCLE_WINDOW = 600, 3, 24 * 3600


def _cycles():
    """mix.json `cycles` -> {path: [ts, ...]}, the P4 auto-restart rate-limit ledger. Never writes, never a secret."""
    d = store._load_json(config.MIX_FILE, {}) or {}
    c = d.get("cycles")
    return c if isinstance(c, dict) else {}


def _autocycle_allowed(path):
    """True when the auto-restart rate limit (1/600 s, 3/24 h per wrapper) still allows a cycle for `path`."""
    ts = [t for t in (_cycles().get(path) or ()) if isinstance(t, (int, float)) and not isinstance(t, bool)]
    now = time.time()
    recent = [t for t in ts if now - t < _AUTOCYCLE_WINDOW]
    if len(recent) >= _AUTOCYCLE_MAX:
        return False
    if recent and now - max(recent) < _AUTOCYCLE_MIN:
        return False
    return True


def _autocycle_record(path):
    """Append one auto-restart timestamp for `path` (pruned to the 24 h window). Never raises."""
    def mut(d):
        c = d.setdefault("cycles", {})
        if not isinstance(c, dict):
            c = d["cycles"] = {}
        now = time.time()
        ts = [t for t in (c.get(path) or ()) if isinstance(t, (int, float)) and not isinstance(t, bool)]
        ts = [t for t in ts if now - t < _AUTOCYCLE_WINDOW]
        ts.append(now)
        c[path] = ts
    store._update_json(config.MIX_FILE, mut)


def _autocycle_pass():
    """P4: on an apierr wake, ask for a proxy cycle when the rollup shows ≥2 no_healthy errors within 10 minutes
    for an id that is an explicit `model_name` of a scanned mix wrapper whose proxy is stale or down (not running,
    or re-aliasing). A current proxy is never restarted for no_healthy (that is the P1 suspect path). Rate-limited
    to 1/600 s and 3/24 h per wrapper in mix.json `cycles`; BOB_PROXY_AUTOCYCLE=0 switches it off. Never a request
    handler or a test run (the thread skips its pass under a test run; this function stays directly callable)."""
    if not config.model_proxy_autocycle():
        return
    try:
        rollup, _ = _apierr_rollup()
        now = time.time()
        for w in _cached():
            if w.get("kind") != "mix":
                continue
            entry = wrapper_entry(w["path"]) or w
            if entry.get("kind") != "mix" or not entry.get("config_dir") or not isinstance(entry.get("port"), int):
                continue
            names = {a["name"] for a in entry.get("aliases") or ()}
            hit = any(
                len([r for r in (rollup.get(mid) or ()) if isinstance(r, dict)
                     and r.get("cls") == "no_healthy" and (now - (r.get("t") or 0)) < 600]) >= 2
                for mid in names)
            if not hit:
                continue
            ps = proxy_status(entry) or {}
            if ps.get("running") and not ps.get("aliases_pending"):
                continue                                   # a current proxy is never restarted for no_healthy
            if not _autocycle_allowed(w["path"]):
                continue
            request_proxy_cycle(w["path"], "no_healthy")
            _autocycle_record(w["path"])
    except Exception:
        pass


def _sources_loop():
    while True:
        _SOURCES_WAKE.wait()        # no timeout: change-driven, never a poll
        _SOURCES_WAKE.clear()       # clear BEFORE the pass, so a wake during the pass runs another
        try:
            _sources_pass()
        except Exception:
            pass


def _start_sources_thread():
    thr = _SOURCES_THREAD[0]
    if thr is not None and thr.is_alive():
        return False
    thr = threading.Thread(target=_sources_loop, name="model-sources", daemon=True)
    _SOURCES_THREAD[0] = thr
    thr.start()
    return True


class Source:
    def __init__(self, name, label, available, listing):
        self.name, self.label, self.available = name, label, available
        self.listing = listing


def _claude_listing(fresh):
    cat = cli_catalog()
    if cat is None:
        return {"state": "empty", "at": 0, "stale": False, "error": "", "label": "",
                "rows": [{"id": mid, "name": mid, "section": None, "source": "claude"} for mid in ANTHROPIC_MODELS]}
    at = int(cat["at"]) // 1000 if isinstance(cat["at"], (int, float)) else 0
    return {"state": "ok", "at": at, "stale": False, "error": "",
            "label": cat["label"], "account": cat.get("account"), "latest": cat["latest"],
            "gateway": cat["gateway"], "successors": cat["successors"],
            "rows": [dict(r, source="claude") for r in cat["rows"]]}


def _openrouter_listing(fresh):
    body = accounts.openrouter_models(fresh)
    rows = [dict(m, source="openrouter") for m in (body.get("models") or ()) if isinstance(m, dict)]
    out = {"state": str(body.get("state") or "loading"), "at": int(body.get("at") or 0),
           "stale": bool(body.get("stale")), "error": str(body.get("error") or ""), "rows": rows}
    for k in ("host", "total", "skipped", "truncated", "tiering", "scores", "tiers", "metrics",
              "refreshing", "key_set", "retry_in"):
        if k in body:
            out[k] = body[k]
    return out


def _auggie_listing(fresh):
    m = auggie_model()
    note = "Auggie keeps no model list"
    if m is None:
        return {"state": "none", "at": 0, "stale": False, "error": "", "note": note, "rows": []}
    return {"state": "ok", "at": 0, "stale": False, "error": "", "note": note,
            "rows": [{"id": m, "name": m, "source": "auggie"}]}


SOURCES = (
    Source("claude", "Claude subscription", lambda: os.path.isdir(config.MODEL_CATALOG_DIR), _claude_listing),
    Source("openrouter", "OpenRouter key", lambda: True, _openrouter_listing),
    Source("auggie", "Auggie", lambda: os.path.isdir(config.AUGMENT_DIR), _auggie_listing),
)


def model_sources(fresh=False):
    """GET /api/models/sources body: one listing per subscription, every row tagged `source`. Never a secret."""
    out = []
    for src in SOURCES:
        listing = src.listing(bool(fresh))
        for row in listing.get("rows") or ():
            row["label"] = display_label(row.get("id", ""), row.get("source"))
        out.append({"name": src.name, "label": src.label, "available": bool(src.available()),
                    "listing": listing})
    return {"sources": out}


_start_sources_thread()     # the change-driven thread is live whenever the model picker is built (bundle: absent)
sources_wake("start")       # server start: one wake, so a queued change is never missed

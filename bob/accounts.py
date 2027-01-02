"""Account-level usage for Config -> Usage: Claude plan limits (`claude -p /usage`), Auggie auth status and
local month cost, and OpenRouter key usage (`GET /api/v1/key`). Every external run lives in a background
thread behind the `_Bg` cache, so no request handler ever blocks on one. The exceptions this module relies on
are written out in .claude/rules/conventions.md rule 6 (Claude plan usage, OpenRouter key usage, Auggie login).

Bundle note: scripts/bundle.py flattens every module into one namespace, so top-level names here are
unique (`_acct_*`, `usage_*`) and server.py imports them by name (never `accounts.X`)."""
import datetime, json, os, re, ssl, sys, threading, time, urllib.error, urllib.parse, urllib.request
from . import config
from .update import _run
from .gateway import _saved_or_key, claude_auth_cached, claude_auth_status, or_launcher, openrouter_configured
from .agent_cli import _agent_spec
from .providers.auggie import month_cost
from .store import _load_json

_ACCT_OR_URL = config.OPENROUTER_API + "/key"
_ACCT_OR_MAX = 65536
_ACCT_CLAUDE_ARGV = ["-p", "/usage", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
                     "--settings", '{"disableAllHooks":true}', "--strict-mcp-config"]
_ACCT_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_ACCT_STATE = {"or_n": 0, "orm_n": 0}


def _acct_now():
    return time.monotonic()


class _Bg:
    """Background single-flight cache. get() never blocks: it returns the last body (or a loading placeholder)
    with refreshing/stale/at, and starts at most one thread. Every finished run (ok or not) stamps _t; a failure
    with no earlier good body stores the error body. A run's result is dropped if invalidate() ran meanwhile.
    producer() -> (body: dict, ok: bool, hold: float seconds before a retry after a failure)."""

    def __init__(self, ttl, floor, producer, placeholder, on_ok=None, on_done=None):
        self.ttl, self.floor, self.producer, self.placeholder = ttl, floor, producer, placeholder
        self.on_ok = on_ok                  # on_ok(body): after a good result is STORED and was not invalidated
        self.on_done = on_done              # on_done(body): after EVERY stored result, ok or failure
        self._lock = threading.Lock()
        self._gen = 0
        self._th = None
        self._reset()

    def _reset(self):
        self.body, self.good, self.ran, self.ok_last = None, False, False, True
        self.hold, self.t, self.running = 0.0, 0.0, False

    def invalidate(self):
        with self._lock:
            self._gen += 1
            running = self.running      # owned by get()/_work() under this lock; never infer it from is_alive()
            self._reset()
            self.running = running

    def get(self, fresh=False):
        with self._lock:
            age = _acct_now() - self.t
            if self.running:
                due = False
            elif not self.ran:
                due = True
            elif self.ok_last:
                due = age >= self.ttl or (fresh and age >= self.floor)
            else:
                due = age >= self.hold      # `fresh` never overrides a failure hold
            if due:
                self.running = True
                self._th = threading.Thread(target=self._work, args=(self._gen,), daemon=True)
                self._th.start()
            out = dict(self.body if self.body is not None else self.placeholder)
            out["refreshing"] = self.running
            out.setdefault("stale", False)
            out.setdefault("at", 0)
            return out

    def _work(self, gen):
        try:
            body, ok, hold = self.producer()
        except Exception:
            body, ok, hold = {"state": "error", "error": "internal error"}, False, 60.0
        fire = None
        fire_done = None
        with self._lock:
            self.running = False
            if gen != self._gen:
                return                      # invalidated mid-run: drop the result
            self.t, self.ran, self.ok_last, self.hold = _acct_now(), True, ok, hold
            at = int(time.time())
            if ok:
                self.body, self.good = dict(body, at=at, stale=False), True
                fire = self.on_ok
            elif self.good and self.body is not None:
                self.body = dict(self.body, stale=True, error=body.get("error", ""))
            else:
                self.body = dict(body, at=at, stale=False)
            fire_done = self.on_done
        if fire:
            try:
                fire(self.body)
            except Exception:
                pass
        if fire_done:
            try:
                fire_done(self.body)
            except Exception:
                pass


# --------------------------------------------------------------------------------------------- Claude /usage
_ACCT_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T[0-9:.]{5,16}(Z|[+-]\d{2}:?\d{2})?")
_ACCT_SEVERITIES = ("normal", "warning", "critical")


def _acct_name(v):
    if not isinstance(v, str):
        return ""
    return "".join(c for c in v if c.isprintable()).strip()[:40]


def _acct_num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf") else None


def _acct_parse_usage_report(ur, sub):
    """-> (limits, credits). Built from named fields only: nothing else of `usage_report` is forwarded.
    credits comes from rate_limits.extra_usage (see _acct_credits)."""
    limits = []
    rl = ur.get("rate_limits")
    for row in ((rl.get("limits") if isinstance(rl, dict) else None) or []):
        if not isinstance(row, dict):
            continue
        kind = row.get("kind") if isinstance(row.get("kind"), str) and re.fullmatch(r"[A-Za-z0-9_]{1,40}", row.get("kind")) else "limit"
        scope = row.get("scope") if isinstance(row.get("scope"), dict) else {}
        name = ""
        for k in ("model", "surface"):
            part = scope.get(k)
            if isinstance(part, dict) and _acct_name(part.get("display_name")):
                name = _acct_name(part.get("display_name"))
                break
        if kind == "session":
            label = "Current session"
        elif kind == "weekly_all":
            label = "Current week (all models)"
        elif kind == "weekly_scoped":
            label = "Current week (%s)" % name if name else "Current week"
        else:
            label = kind.replace("_", " ").capitalize() + (" (%s)" % name if name else "")
        pct = _acct_num(row.get("percent"))
        pct = round(pct) if pct is not None and 0 <= pct <= 100 else None
        ra = row.get("resets_at")
        ra = ra if isinstance(ra, str) and _acct_iso(ra) else None
        sev = row.get("severity") if row.get("severity") in _ACCT_SEVERITIES else "normal"
        limits.append({"kind": kind, "label": label, "percent": pct, "resets_at": ra, "severity": sev,
                       "active": row.get("is_active") is True})
    return limits, _acct_credits(rl.get("extra_usage") if isinstance(rl, dict) else None, sub)


def _acct_money(minor, cur):
    """Minor units (cents for USD) -> text. USD is "$12.34"; any other currency "12.34 EUR"."""
    return "$%.2f" % (minor / 100) if cur == "USD" else "%.2f %s" % (minor / 100, cur)


def _acct_credits(eu, sub):
    """The usage-credits block, only when extra_usage.is_enabled is exactly True (probed shape:
    usage_report.rate_limits.extra_usage = {is_enabled, monthly_limit, used_credits, utilization, currency}).
    A null monthly_limit (team/enterprise) is never rendered as "Unlimited"."""
    if not isinstance(eu, dict) or eu.get("is_enabled") is not True:
        return None
    used = _acct_num(eu.get("used_credits"))
    if used is None or used < 0:
        return None
    cur = eu.get("currency") if isinstance(eu.get("currency"), str) and re.fullmatch(r"[A-Z]{3}", eu.get("currency")) else "USD"
    lim = _acct_num(eu.get("monthly_limit"))
    util = _acct_num(eu.get("utilization"))
    util = round(util, 1) if util is not None and 0 <= util <= 100 else None
    text = ("%s spent of %s this month" % (_acct_money(used, cur), _acct_money(lim, cur)) if lim is not None and lim >= 0
            else "%s spent this month · no monthly limit of its own" % _acct_money(used, cur))
    return {"used_minor": used, "limit_minor": lim, "utilization": util, "currency": cur, "text": text,
            "note": "your organisation's limits apply" if sub in ("team", "enterprise") else ""}


def _acct_iso(s):
    return len(s) <= 40 and bool(_ACCT_ISO_RE.fullmatch(s))


def _acct_claude_body(state, error="", message="", limits=None, credits=None, account=""):
    return {"state": state, "error": error, "message": message, "limits": limits or [], "credits": credits,
            "account": account}


def _acct_claude_producer():
    spec = _agent_spec("claude")
    exe = spec.get("path") if spec else None
    if not exe:
        return _acct_claude_body("unavailable", "claude not found on the server's PATH (Config → Agents shows the same); "
                                 "reinstall the service from a shell where it is on PATH"), False, 60.0
    if exe == or_launcher()[0]:
        return _acct_claude_body("unavailable", "claude on PATH is the OpenRouter launcher"), False, 60.0
    rc, out, err = _run([exe] + _ACCT_CLAUDE_ARGV, 150, cwd=os.path.expanduser("~"))
    if rc is None:
        return _acct_claude_body("error", "claude /usage timed out after 150 s" if err == b"timeout"
                                 else "claude couldn't be started"), False, 60.0
    st = claude_auth_status() or {}     # this background thread, gateway's 60 s cache: label and plan of the same login
    account = st.get("label", "")
    report, is_err = None, False
    for line in (out or b"").decode("utf-8", "replace").splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict):
            continue
        if o.get("type") == "result" and o.get("is_error") is True:
            is_err = True
        if report is None and o.get("type") == "assistant" and "usage_report" in o:
            report = o.get("usage_report")
    if rc != 0 or is_err:
        return _acct_claude_body("error", "claude /usage failed"), False, 60.0
    if report is None:
        return _acct_claude_body("no_report", message="Claude Code returned no plan usage for this login (API key, "
                                 "OpenRouter, setup-token or usage-based billing logins don't report it).", account=account), True, 0.0
    if not isinstance(report, dict):
        return _acct_claude_body("error", "unrecognised usage report"), False, 60.0
    sub = st.get("subscription", "")
    limits, credits = _acct_parse_usage_report(report, sub)
    msg = "" if limits or credits else "No plan limits reported for this login."
    return _acct_claude_body("ok", limits=limits, credits=credits, message=msg, account=account), True, 0.0


_CLAUDE = _Bg(300, 60, _acct_claude_producer, dict(_acct_claude_body("loading"), account=""))


def claude_usage(fresh=False):
    out = _CLAUDE.get(fresh)
    if not out.get("account"):
        out["account"] = (claude_auth_cached() or {}).get("label", "")   # never runs `claude auth status` here
    return out


# ------------------------------------------------------------------------------------------------ OpenRouter
class _AcctNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None                         # a 3xx raises HTTPError: the Authorization header never follows


def _acct_open():
    return urllib.request.build_opener(_AcctNoRedirect)


def _acct_or_key():
    """The saved key (gateway._saved_or_key: one validator), or ""."""
    return _saved_or_key()


def _acct_usd(v):
    v = _acct_num(v)
    return "—" if v is None else "$%.2f" % v


def _acct_parse_or_key(d):
    data = d.get("data") if isinstance(d, dict) else None
    if not isinstance(data, dict):
        return None
    rows = [{"label": lab, "text": _acct_usd(data.get(k))} for k, lab in
            (("usage_daily", "Today (UTC)"), ("usage_weekly", "This week (UTC, from Monday)"),
             ("usage_monthly", "This month (UTC)"), ("usage", "All time")) if k in data]
    lim = data.get("limit", "absent")
    limit_text = "" if lim == "absent" else ("No limit on this key" if lim is None else "Limit " + _acct_usd(lim))
    rem = _acct_num(data.get("limit_remaining"))
    lr = data.get("limit_reset")
    ft = data.get("is_free_tier")
    return {"rows": rows, "limit_text": limit_text, "remaining_text": "" if rem is None else "Remaining " + _acct_usd(rem),
            "limit_reset": lr if isinstance(lr, str) and re.fullmatch(r"[a-z_]{1,16}", lr) else None,
            "free_tier": ft if isinstance(ft, bool) else None}


def _acct_or_body(state, error="", parsed=None, retry_in=0):
    p = parsed or {"rows": [], "limit_text": "", "remaining_text": "", "limit_reset": None, "free_tier": None}
    return dict(p, key_set=True, state=state, error=error, retry_in=retry_in)


def _acct_or_fail(error, state="error"):
    _ACCT_STATE["or_n"] += 1
    hold = min(30.0 * 2 ** (_ACCT_STATE["or_n"] - 1), 900.0)
    return _acct_or_body(state, error, retry_in=int(hold)), False, hold


def _acct_or_http_error(e):
    """(state, error) for an OpenRouter HTTPError. 401/403 surface the server's own error.message (a region
    guardrail 403 names the permitted host); the body read is capped at 4 KiB and the text is sanitised."""
    if e.code in (401, 403):
        msg = ""
        try:
            m = json.loads(e.read(4096).decode("utf-8", "replace")).get("error", {}).get("message")
            if isinstance(m, str):
                msg = "".join(c for c in m if c.isprintable())[:200].strip()
        except Exception:
            pass
        return "rejected", msg or "OpenRouter rejected the saved key"
    return "error", "OpenRouter returned an error (HTTP %d)" % e.code


def _acct_or_producer():
    key = _acct_or_key()
    if not key:
        return dict(_acct_or_body("not_set"), key_set=False), True, 0.0
    req = urllib.request.Request(_ACCT_OR_URL, headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                                                        "User-Agent": "bob"})
    try:
        resp = _acct_open().open(req, timeout=10)
        try:
            raw = resp.read(_ACCT_OR_MAX + 1)
        finally:
            resp.close()
    except urllib.error.HTTPError as e:
        state, msg = _acct_or_http_error(e)
        try:
            e.close()
        except Exception:
            pass
        if state == "rejected":
            return _acct_or_body("rejected", msg), False, float("inf")
        return _acct_or_fail(msg)
    except Exception as e:
        reason = getattr(e, "reason", None)
        if isinstance(e, ssl.SSLCertVerificationError) or isinstance(reason, ssl.SSLCertVerificationError):
            return _acct_or_fail("TLS certificate check failed — this Python has no CA bundle")
        return _acct_or_fail("couldn't reach openrouter.ai")
    if len(raw) > _ACCT_OR_MAX:
        return _acct_or_fail("OpenRouter response too large")
    try:
        parsed = _acct_parse_or_key(json.loads(raw.decode("utf-8", "replace")))
    except ValueError:
        parsed = None
    if parsed is None:
        return _acct_or_fail("unrecognised OpenRouter response")
    _ACCT_STATE["or_n"] = 0
    return _acct_or_body("ok", parsed=parsed), True, 0.0


_OR = _Bg(300, 30, _acct_or_producer, dict(_acct_or_body("loading")))


def openrouter_usage(fresh=False):
    if not _acct_or_key():
        out = dict(_acct_or_body("not_set"), key_set=False, refreshing=False, stale=False, at=0)   # no network
    else:
        out = _OR.get(fresh)
    out["launcher_configured"] = openrouter_configured()
    return out


# ------------------------------------------------------------------ OpenRouter model listing (Config -> Models)
_ACCT_ORM_URL = config.OPENROUTER_API + "/models/user"
_ACCT_ORM_PAGE = 1000                  # documented max limit
_ACCT_ORM_PAGES = 5                    # hard cap: 5000 models
_ACCT_ORM_MAX = 4 * 1024 * 1024        # bytes per page
_ACCT_TIERS = (("fable", "Fable-tier", "reviewer"),       # (tier, label, suggested MIX role id); top-down
               ("opus", "Opus-tier", "opus"),
               ("sonnet", "Sonnet-tier", "implementer"),
               ("haiku", "Haiku-tier", "cheap"),
               ("unclassified", "Not scored by OpenRouter", ""))   # listing group for tier None; never a real tier
_ACCT_CLASSES = tuple(t[0] for t in _ACCT_TIERS[:-1])
# OpenRouter's Claude Code guide maps each Claude class to `~anthropic/claude-<class>-latest`; an
# `anthropic/claude-<class>-*` id is that class. The ONLY documented class assignment (reports/openrouter-tier-research.md).
_ACCT_FAMILY_RE = re.compile(r"^~?anthropic/claude-(%s)-" % "|".join(_ACCT_CLASSES))
_ACCT_ORM_PARAMS = ("tools", "reasoning", "include_reasoning", "structured_outputs", "response_format", "tool_choice")


def _acct_family(model_id):
    """The Claude class of an `anthropic/claude-<class>-*` (or `~anthropic/claude-<class>-latest`) id, else None."""
    m = _ACCT_FAMILY_RE.match(str(model_id).split(":", 1)[0].lower())
    return m.group(1) if m else None


# The score chain, top-down (D1‴): a row is compared with the Claude anchors on the FIRST of these it has a value for
# and that at least two classes carry -- never one index against another. (row key, basis, label shown to the user)
_ACCT_METRICS = (("eng", "engineering", "Artificial Analysis Engineering Index"),
                 ("intel", "intelligence", "Artificial Analysis Intelligence Index"),
                 ("da_code", "design-arena", "Design Arena code ELO"))
_ACCT_METRIC_KEYS = tuple(m[0] for m in _ACCT_METRICS)


def _acct_orm_anchors(rows):
    """{metric: {class: {id, value, out_per_m}}}: per metric, the CURRENT Claude model of each class (the row the
    `~anthropic/claude-<class>-latest` alias targets) when it carries that metric, else the highest-valued non-alias
    `anthropic/claude-<class>-*` row on THAT metric. Read from the rows every time -- never a stored number. The first
    row of an id wins (the producer passes the public rows first, then the key's)."""
    by_id = {}
    for r in rows:
        by_id.setdefault(r["id"], r)
    out = {k: {} for k in _ACCT_METRIC_KEYS}
    for c in _ACCT_CLASSES:
        alias = by_id.get("~anthropic/claude-%s-latest" % c)
        a = by_id.get(alias.get("alias_of")) if alias and alias.get("alias_of") else None
        for k in _ACCT_METRIC_KEYS:
            pick = a if a and a.get(k) is not None else None
            if pick is None:
                fam = [r for r in rows if r.get(k) is not None and not r["id"].startswith("~") and _acct_family(r["id"]) == c]
                pick = max(fam, key=lambda r: (r[k], r["id"])) if fam else None
            if pick:
                out[k][c] = {"id": pick["id"], "value": pick[k], "out_per_m": pick.get("out_per_m")}
    return out


def _acct_has_anchors(anchors):
    """True when at least one metric has anchors on two classes (the only way a non-Claude row can be tiered)."""
    return any(len((anchors or {}).get(k) or {}) >= 2 for k in _ACCT_METRIC_KEYS)


def _acct_log_gap(p, q):
    """Price distance on a log scale, as the ratio max/min (monotonic in |log p - log q|); None when unpriced."""
    return max(p, q) / min(p, q) if p and q and p > 0 and q > 0 else None


def _acct_score_src(r, by_id):
    """(the row whose scores rate `r`, via): `r` itself when it has any score, else the row its `~...-latest` alias
    targets (one hop), else (None, "")."""
    if any(r.get(k) is not None for k in _ACCT_METRIC_KEYS):
        return r, ""
    t = by_id.get(r.get("alias_of")) if r.get("alias_of") else None
    if t is not None and any(t.get(k) is not None for k in _ACCT_METRIC_KEYS):
        return t, "+alias"
    return None, ""


def _acct_score(r, by_id, anchors):
    """(metric key, basis, value, class) for a scored row, or None: the FIRST metric of _ACCT_METRICS the score source
    has AND at least two classes are anchored on; nearest anchor on that metric, exact tie -> nearest anchor price (log
    ratio), still tied or unpriced -> the lower class. Price never classifies on its own."""
    src, via = _acct_score_src(r, by_id)
    if src is None:
        return None
    for k, basis, _label in _ACCT_METRICS:
        v, an = src.get(k), anchors.get(k) or {}
        if v is None or len(an) < 2:
            continue
        gaps = {c: abs(v - a["value"]) for c, a in an.items()}
        best = min(gaps.values())
        tied = [c for c in _ACCT_CLASSES if gaps.get(c) == best]          # top-down order
        tier, price = tied[-1], ""                                         # still tied or unpriced: the lower class
        if len(tied) > 1:
            lg = {c: _acct_log_gap(r.get("out_per_m"), an[c].get("out_per_m")) for c in tied}
            known = [g for g in lg.values() if g is not None]
            if len(known) == len(tied) and known.count(min(known)) == 1:
                tier, price = min(tied, key=lambda c: lg[c]), "+price"
        return k, basis + via + price, v, tier
    return None


def _acct_orm_classify(rows, anchor_rows=None, by_id=None):
    """Fill every row's (tier, basis, score) from OpenRouter's own signals and return the anchors. Order: an Anthropic
    class id -> (class, family), as models.tier_of; no `tools` parameter -> (None, no-tools); a score on the chain
    (_acct_score) -> that class; a score but no metric with two anchors -> (None, no-anchors); else (None, unscored).
    Anchors come from `anchor_rows` (public rows then the key's) when given; `by_id` resolves alias targets."""
    anchors = _acct_orm_anchors(anchor_rows if anchor_rows is not None else rows)
    if by_id is None:
        by_id = {r["id"]: r for r in rows}
    for r in rows:
        r["score"] = None
        fam = _acct_family(r["id"])
        if fam:
            r["tier"], r["basis"] = fam, "family"
        elif "tools" not in (r.get("params") or ()):
            r["tier"], r["basis"] = None, "no-tools"
        else:
            got = _acct_score(r, by_id, anchors)
            if got:
                _k, r["basis"], r["score"], r["tier"] = got
            else:
                r["tier"] = None
                r["basis"] = "no-anchors" if _acct_score_src(r, by_id)[0] is not None else "unscored"
    return anchors


def _acct_tier_rules(anchors=None):
    """{tier: the rule text the hint shows}, composed from the anchors (never typed twice)."""
    anchors = anchors or {}
    out = {}
    for c, label, _role in _ACCT_TIERS[:-1]:
        name = "Claude " + c.capitalize()
        head = "claude-%s-* and anthropic/claude-%s-* models" % (c, c)
        used = [(lab, (anchors.get(k) or {}).get(c)) for k, _b, lab in _ACCT_METRICS if len(anchors.get(k) or {}) >= 2]
        used = ["%s (%s, %g)" % (lab, a["id"], a["value"]) for lab, a in used if a]
        if used:
            mid = ("other tool-calling models placed with the Claude class whose score is nearest on the same index: "
                   "%s's %s; a ~…-latest alias takes its target's score; scores come from OpenRouter's public listing, "
                   "joined onto the models your key lists; models with none of these are not tiered"
                   % (name, ", else ".join(used)))
        else:
            mid = "no %s score in your OpenRouter listing yet, so no other model is tiered here" % name
        out[c] = "%s; %s; plus any model you mapped here" % (head, mid)
    out["unclassified"] = ("OpenRouter lists no Artificial Analysis Engineering Index, Intelligence Index or Design Arena "
                           "code ELO (or no tool calling) for these: not tiered; shown under Supervisor and wherever you "
                           "mapped them")
    return out


def _acct_orm_per_m(v):
    try:
        f = float(v) * 1e6
    except (TypeError, ValueError):
        return None
    return round(f, 4) if f == f and f != float("inf") and f >= 0 else None


def _acct_orm_int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _acct_orm_index(v):
    """An Artificial Analysis index: a finite number (not bool) in 0..100, else None (NaN/inf fail the range check)."""
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100 else None


def _acct_orm_elo(bm):
    """The Design Arena ELO of the `models`/`codecategories` entry of `benchmarks`, else None (at most 64 entries read;
    a finite non-bool number with 0 < elo < 10000)."""
    da = bm.get("design_arena") if isinstance(bm, dict) else None
    if not isinstance(da, list):
        return None
    for e in da[:64]:
        if isinstance(e, dict) and e.get("arena") == "models" and e.get("category") == "codecategories":
            v = e.get("elo")
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 10000:
                return float(v)
    return None


def _acct_orm_row(m):
    """One raw model object -> the trimmed row (S5 shape), or None when malformed. Never keeps descriptions."""
    if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"]:
        return None
    mid = m["id"]
    pr = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
    tp = m.get("top_provider") if isinstance(m.get("top_provider"), dict) else {}
    ar = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
    pin, pout = _acct_orm_per_m(pr.get("prompt")), _acct_orm_per_m(pr.get("completion"))
    bm = m.get("benchmarks") if isinstance(m.get("benchmarks"), dict) else {}
    aa = bm.get("artificial_analysis") if isinstance(bm.get("artificial_analysis"), dict) else {}
    intel = _acct_orm_index(aa.get("intelligence_index"))
    at = m.get("alias_target") if isinstance(m.get("alias_target"), dict) else {}
    alias_of = at.get("slug") if isinstance(at.get("slug"), str) and config.MIX_ID_RE.match(at["slug"]) else None
    sp = m.get("supported_parameters")
    sp = sp if isinstance(sp, list) else []
    name = m.get("name") if isinstance(m.get("name"), str) else mid
    mod = ar.get("modality") if isinstance(ar.get("modality"), str) else ""
    clean = lambda t, n: "".join(c for c in t if c.isprintable())[:n]
    return {"id": mid, "name": clean(name, 80), "tier": None, "basis": "",      # _acct_orm_classify fills both
            "eng": _acct_orm_index(aa.get("engineering_index")), "intel": intel, "da_code": _acct_orm_elo(bm),
            "score": None, "alias_of": alias_of,
            "free": mid.endswith(":free") or (pout == 0 and pin in (0, None)),
            "id_ok": bool(config.MIX_ID_RE.match(mid)),
            "context": _acct_orm_int(m.get("context_length")), "max_output": _acct_orm_int(tp.get("max_completion_tokens")),
            "in_per_m": pin, "out_per_m": pout,
            "params": [x for x in _ACCT_ORM_PARAMS if x in sp], "modality": clean(mod, 40)}


def _acct_orm_sort(rows):
    order = {t[0]: i for i, t in enumerate(_ACCT_TIERS)}
    morder = {b: i for i, (_k, b, _l) in enumerate(_ACCT_METRICS)}
    rows.sort(key=lambda r: (order[r["tier"] or "unclassified"], morder.get((r.get("basis") or "").split("+")[0], len(morder)),
                             r.get("score") is None, -(r.get("score") or 0),
                             r["out_per_m"] is None, -(r["out_per_m"] or 0), r["id"]))
    return rows


def _acct_age(seconds):
    """'3 min' | '2 h' | '1 d': a server-side age for a label (the SPA never computes one)."""
    s = max(0, int(seconds or 0))
    if s < 3600:
        return "%d min" % max(1, s // 60)
    if s < 86400:
        return "%d h" % (s // 3600)
    return "%d d" % (s // 86400)


def _acct_scores_label(meta):
    if not meta or not meta.get("state"):
        return ""
    age = _acct_age(time.time() - meta["at"]) if meta.get("at") else ""
    if meta["state"] == "ok":
        return "Scores from OpenRouter's public listing (sent without your key), updated %s ago" % age
    if meta.get("at"):
        return "Scores from OpenRouter's public listing, %s old — last refresh failed: %s" % (age, meta.get("error") or "")
    return "OpenRouter's public score listing couldn't be read (%s), so only Claude models are tiered" % (meta.get("error") or "")


def _acct_orm_body(state, error="", rows=None, total=0, skipped=0, truncated=False, retry_in=0, key_set=True,
                   anchors=None, scores=None):
    rules = _acct_tier_rules(anchors)
    scores = dict(scores or {}, label=_acct_scores_label(scores))
    return {"key_set": key_set, "state": state, "error": error, "retry_in": retry_in,
            "host": urllib.parse.urlsplit(_ACCT_ORM_URL).hostname, "source": "models/user",
            "total": total, "skipped": skipped, "truncated": truncated,
            "tiers": [{"id": t, "label": lab, "role": role, "rule": rules[t]} for t, lab, role in _ACCT_TIERS],
            "anchors": anchors or {}, "models": rows or [],
            "metrics": [{"key": k, "basis": b, "label": lab} for k, b, lab in _ACCT_METRICS], "scores": scores,
            "tiering": ("OpenRouter's listing for your key has no Claude scores, so no other model is tiered"
                        if state == "ok" and not _acct_has_anchors(anchors) else "")}


# ---------------------------------------- OpenRouter PUBLIC score listing (keyless; scores only, joined onto key rows)
# conventions rule 6, "OpenRouter public score listing": the global host (the only listing with OpenRouter's documented
# `~anthropic/claude-<class>-latest` class map), NO Authorization header, run only by _acct_orm_producer.
_ACCT_PUB_URL = "https://openrouter.ai/api/v1/models"
_ACCT_PUB_PAGE = 1000
_ACCT_PUB_PAGES = 2                    # hard cap: 2000 models
_ACCT_PUB_MAX = 4 * 1024 * 1024        # bytes per page
_ACCT_PUB_TIMEOUT = 20
_ACCT_PUB_TTL = 3600.0
_ACCT_PUB_LOCK = threading.Lock()
_ACCT_PUB = {}


def _acct_pub_reset():
    with _ACCT_PUB_LOCK:
        _ACCT_PUB.clear()
        _ACCT_PUB.update(rows=None, ok_t=0.0, at=0, next_t=0.0, n=0, error="", state="")


_acct_pub_reset()


def _acct_pub_row(m):
    """From one public model object keep ONLY {id, eng, intel, da_code, alias_of, out_per_m}; None when the id is bad or
    nothing scores it (bounds memory: an unscored public row is useless). No name, description or other field."""
    if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"]:
        return None
    bm = m.get("benchmarks") if isinstance(m.get("benchmarks"), dict) else {}
    aa = bm.get("artificial_analysis") if isinstance(bm.get("artificial_analysis"), dict) else {}
    at = m.get("alias_target") if isinstance(m.get("alias_target"), dict) else {}
    pr = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
    r = {"id": m["id"][:200], "eng": _acct_orm_index(aa.get("engineering_index")),
         "intel": _acct_orm_index(aa.get("intelligence_index")), "da_code": _acct_orm_elo(bm),
         "alias_of": at.get("slug") if isinstance(at.get("slug"), str) and config.MIX_ID_RE.match(at["slug"]) else None,
         "out_per_m": _acct_orm_per_m(pr.get("completion"))}
    if r["eng"] is None and r["intel"] is None and r["da_code"] is None and r["alias_of"] is None:
        return None
    return r


def _acct_pub_fetch():
    """-> ({id: row}, "") or (None, error). Pages by a computed offset (links.next never followed), no key sent."""
    out, n, pages, total = {}, 0, 0, 0
    while True:
        url = "%s?limit=%d&offset=%d" % (_ACCT_PUB_URL, _ACCT_PUB_PAGE, n)   # constant + ints only
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "bob"})
        try:
            resp = _acct_open().open(req, timeout=_ACCT_PUB_TIMEOUT)
            try:
                raw = resp.read(_ACCT_PUB_MAX + 1)
            finally:
                resp.close()
        except urllib.error.HTTPError as e:
            code = e.code
            try:
                e.close()
            except Exception:
                pass
            return None, "OpenRouter's public listing returned HTTP %d" % code      # the body is never read
        except Exception as e:
            reason = getattr(e, "reason", None)
            if isinstance(e, ssl.SSLCertVerificationError) or isinstance(reason, ssl.SSLCertVerificationError):
                return None, "TLS certificate check failed \u2014 this Python has no CA bundle"
            return None, "couldn't reach openrouter.ai"
        if len(raw) > _ACCT_PUB_MAX:
            return None, "OpenRouter public listing too large"
        try:
            d = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            d = None
        data = d.get("data") if isinstance(d, dict) else None
        if not isinstance(data, list):
            return None, "unrecognised OpenRouter public listing"
        pages += 1
        tc = d.get("total_count")
        total = tc if isinstance(tc, int) and not isinstance(tc, bool) and tc >= 0 else n + len(data)
        for m in data:
            r = _acct_pub_row(m)
            if r is not None:
                out.setdefault(r["id"], r)
        n += len(data)
        if len(data) < _ACCT_PUB_PAGE or n >= total or pages >= _ACCT_PUB_PAGES:
            return out, ""


def _acct_pub_scores(now):
    """(rows_by_id or None, meta) -- ONLY from _acct_orm_producer (its _Bg thread, a key saved, its pages done). Fetches
    when the stored scores are missing or older than _ACCT_PUB_TTL and no failure hold is running; a failure keeps the
    last good scores and backs off 30 s doubling to 15 min on its own counter. meta = {state, at, error}."""
    with _ACCT_PUB_LOCK:
        due = (_ACCT_PUB["rows"] is None or now - _ACCT_PUB["ok_t"] >= _ACCT_PUB_TTL) and now >= _ACCT_PUB["next_t"]
    if due:
        rows, err = _acct_pub_fetch()
        with _ACCT_PUB_LOCK:
            if rows is not None:
                _ACCT_PUB.update(rows=rows, ok_t=now, at=int(time.time()), n=0, error="", state="ok", next_t=0.0)
            else:
                _ACCT_PUB["n"] += 1
                _ACCT_PUB.update(next_t=now + min(30.0 * 2 ** (_ACCT_PUB["n"] - 1), 900.0), error=err, state="error")
    with _ACCT_PUB_LOCK:
        return _ACCT_PUB["rows"], {"state": _ACCT_PUB["state"], "at": _ACCT_PUB["at"], "error": _ACCT_PUB["error"]}


def _acct_join_scores(rows, pub):
    """Fill each KEY row's missing scores/alias from the public row of the same id. Never adds a row."""
    for r in rows:
        p = pub.get(r["id"])
        if not p:
            continue
        for k in _ACCT_METRIC_KEYS:
            if r.get(k) is None:
                r[k] = p.get(k)
        if not r.get("alias_of") and p.get("alias_of"):
            r["alias_of"], r["_alias_pub"] = p["alias_of"], True    # classification only: never returned (rule 6)


def _acct_orm_fail(error):
    _ACCT_STATE["orm_n"] += 1
    hold = min(30.0 * 2 ** (_ACCT_STATE["orm_n"] - 1), 900.0)
    return _acct_orm_body("error", error, retry_in=int(hold)), False, hold


def _acct_orm_producer():
    key = _acct_or_key()
    if not key:
        return _acct_orm_body("not_set", key_set=False), True, 0.0
    rows, raw_n, skipped, total, pages = [], 0, 0, 0, 0
    while True:
        url = "%s?limit=%d&offset=%d" % (_ACCT_ORM_URL, _ACCT_ORM_PAGE, raw_n)   # constant + ints only; links.next is never followed
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                                                   "User-Agent": "bob"})
        try:
            resp = _acct_open().open(req, timeout=20)
            try:
                raw = resp.read(_ACCT_ORM_MAX + 1)
            finally:
                resp.close()
        except urllib.error.HTTPError as e:
            state, msg = _acct_or_http_error(e)
            try:
                e.close()
            except Exception:
                pass
            if state == "rejected":
                return _acct_orm_body("rejected", msg), False, float("inf")
            return _acct_orm_fail(msg)
        except Exception as e:
            reason = getattr(e, "reason", None)
            if isinstance(e, ssl.SSLCertVerificationError) or isinstance(reason, ssl.SSLCertVerificationError):
                return _acct_orm_fail("TLS certificate check failed \u2014 this Python has no CA bundle")
            return _acct_orm_fail("couldn't reach openrouter.ai")
        if len(raw) > _ACCT_ORM_MAX:
            return _acct_orm_fail("OpenRouter listing too large")
        try:
            d = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            d = None
        data = d.get("data") if isinstance(d, dict) else None
        if not isinstance(data, list):
            return _acct_orm_fail("unrecognised OpenRouter response")
        pages += 1
        tc = d.get("total_count")
        total = tc if isinstance(tc, int) and not isinstance(tc, bool) and tc >= 0 else max(total, raw_n + len(data))
        for m in data:
            r = _acct_orm_row(m)
            if r is None:
                skipped += 1
            else:
                rows.append(r)
        raw_n += len(data)
        if len(data) < _ACCT_ORM_PAGE or raw_n >= total:      # a short page is the last one
            break
        if pages >= _ACCT_ORM_PAGES:
            break
    _ACCT_STATE["orm_n"] = 0
    truncated = raw_n < total        # also a short page that says more rows exist
    # keyless public scores; a failure never fails the key listing. Re-check the key: never while no key is saved.
    pub, meta = _acct_pub_scores(_acct_now()) if _acct_or_key() else (None, {})
    if pub:
        _acct_join_scores(rows, pub)
    by_id = dict(pub or {})
    by_id.update({r["id"]: r for r in rows})      # key rows win
    anchors = _acct_orm_classify(rows, (list(pub.values()) + rows) if pub else rows, by_id)
    for r in rows:
        if r.pop("_alias_pub", False):            # a public alias_target the key's own listing lacks
            r["alias_of"] = None
    body = _acct_orm_body("ok", rows=_acct_orm_sort(rows), total=total, skipped=skipped, truncated=truncated,
                          anchors=anchors, scores=meta)
    return body, True, 0.0


def _acct_orm_notify(body):
    """After _Bg stored the listing (so the auto-sync thread reads THIS one): hash it, maybe start one thread."""
    m = sys.modules.get("bob.models")            # the model picker is absent from the bundle; no import cycle
    if m is not None:
        m.on_listing([r["id"] for r in body["models"]])


def _acct_orm_done(body):
    """After _Bg stored ANY result (ok or failure): let the model picker bump its `models` push counter when the
    stored (state, ids) changed. `models` is absent from a bare error body, so ids is empty there."""
    m = sys.modules.get("bob.models")
    if m is not None:
        m.on_listing_done(body)


_ORM = _Bg(3600, 30, _acct_orm_producer, _acct_orm_body("loading"), on_ok=_acct_orm_notify, on_done=_acct_orm_done)


def openrouter_models(fresh=False):
    """The route body: only the key's own model ids (the public anchors stay in the cache for openrouter_anchors()),
    and the scores label aged at READ time."""
    if not _acct_or_key():
        out = dict(_acct_orm_body("not_set", key_set=False), refreshing=False, stale=False, at=0)   # no network
    else:
        out = _ORM.get(fresh)                     # a fresh dict: the cached body is untouched
    out.pop("anchors", None)
    sc = out.get("scores")
    if isinstance(sc, dict):
        out["scores"] = dict(sc, label=_acct_scores_label(sc))
    return out


def openrouter_listed():
    """(ids, known, complete) from the CACHED key listing -- never calls get(), never opens a socket. known is False until
    one listing succeeded (and again after a key change drops the cache). Only a complete listing (not stale, not
    truncated) can say that an id is NOT on the key."""
    with _ORM._lock:
        b = _ORM.body if _ORM.good else None
    if not isinstance(b, dict) or b.get("state") != "ok":
        return [], False, False
    return ([r["id"] for r in b.get("models") or () if isinstance(r, dict) and r.get("id")], True,
            not b.get("stale") and not b.get("truncated"))


def openrouter_tiers():
    """Classifications from the last successful cached listing; never starts a request."""
    with _ORM._lock:
        b = _ORM.body if _ORM.good else None
    if not isinstance(b, dict) or b.get("state") != "ok":
        return {}
    return {r["id"]: r["tier"] for r in b.get("models") or ()
            if isinstance(r, dict) and r.get("id") and r.get("tier") in _ACCT_CLASSES}


def openrouter_anchors():
    """{metric: {class: {id, value, out_per_m}}} of the last successful cached listing (the hint text's source); no socket."""
    with _ORM._lock:
        b = _ORM.body if _ORM.good else None
    if not isinstance(b, dict) or b.get("state") != "ok" or not isinstance(b.get("anchors"), dict):
        return {}
    return b["anchors"]


def openrouter_listing_state():
    """(state, error) of the cached key listing: ("loading", "") until a run finished, else the last run's own state
    ("ok", "rejected", "error", ...) and message. No socket, never calls get()."""
    with _ORM._lock:
        b = _ORM.body if _ORM.body is not None else _ORM.placeholder
        running = _ORM.running
    if running or not isinstance(b, dict):
        return "loading", ""
    return str(b.get("state") or "loading"), str(b.get("error") or "")


def openrouter_listing_status():
    """{known, state, error, at, stale} of the cached key listing in one locked read; no socket, never calls get()."""
    with _ORM._lock:
        b, good, running = _ORM.body, _ORM.good, _ORM.running
    if good and isinstance(b, dict) and b.get("state") == "ok":
        stale = bool(b.get("stale"))
        return {"known": True, "state": "ok", "error": str(b.get("error") or "") if stale else "",
                "at": int(b.get("at") or 0), "stale": stale}
    if running or not isinstance(b, dict):
        return {"known": False, "state": "loading", "error": "", "at": 0, "stale": False}
    return {"known": False, "state": str(b.get("state") or "loading"), "error": str(b.get("error") or ""),
            "at": int(b.get("at") or 0), "stale": False}


def openrouter_prices():
    """{id: (in_per_m, out_per_m)} from the CACHED key listing (no socket); {} while unknown."""
    with _ORM._lock:
        b = _ORM.body if _ORM.good else None
    if not isinstance(b, dict) or b.get("state") != "ok":
        return {}
    return {r["id"]: (r.get("in_per_m"), r.get("out_per_m")) for r in b.get("models") or () if isinstance(r, dict) and r.get("id")}


_ACCT_OR_MSG_URL = config.OPENROUTER_API + "/messages"
_ACCT_OR_PROBE_MAX = 16384


def openrouter_probe(mid):
    """ONE billable 8-token request: POST https://us.openrouter.ai/api/v1/messages for model `mid` with the saved key.
    Only models.py's confirmed wrapper-Test thread calls it. Constant URL, Bearer key, no redirects, 20 s timeout, at most
    16 KiB read. -> (http status | None, sanitised error message). ValueError for an id that is not a model id."""
    if not isinstance(mid, str) or not config.MIX_ID_RE.match(mid):
        raise ValueError("not a model id")
    key = _acct_or_key()
    if not key:
        return None, "no OpenRouter key saved"
    body = json.dumps({"model": mid, "max_tokens": 8, "messages": [{"role": "user", "content": "ping"}]}).encode()
    req = urllib.request.Request(_ACCT_OR_MSG_URL, data=body, method="POST",
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                          "anthropic-version": "2023-06-01", "Accept": "application/json",
                                          "User-Agent": "bob"})
    try:
        resp = _acct_open().open(req, timeout=20)
        try:
            raw, status = resp.read(_ACCT_OR_PROBE_MAX), getattr(resp, "status", 200)
        finally:
            resp.close()
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = e.read(_ACCT_OR_PROBE_MAX)
            e.close()
        except Exception:
            raw = b""
    except Exception:
        return None, "couldn't reach openrouter.ai"
    msg = ""
    try:
        m = (json.loads(raw.decode("utf-8", "replace")).get("error") or {}).get("message")
        msg = m if isinstance(m, str) else ""
    except Exception:
        pass
    return status, "".join(c for c in msg.replace(key, "…") if c.isprintable())[:200]


def openrouter_peek():
    """Config read only: never touches _OR and never opens a socket."""
    return {"key_set": bool(_acct_or_key()), "launcher_configured": openrouter_configured(), "file": config.CONFIG_FILE}


# -------------------------------------------------------------------------------------------------- Auggie
_AUGGIE_AUTH_KEYS = ("available", "logged_in", "label", "error", "refreshing")


def _acct_aug_body(available=True, logged_in=False, label="", error=""):
    return {"available": available, "logged_in": logged_in, "label": label, "error": error}


def _acct_auggie_producer():
    spec = _agent_spec("auggie")
    exe = spec.get("path") if spec else None
    if not exe:
        return _acct_aug_body(False, error="auggie not found on the server's PATH (Config → Agents shows the same)"), False, 5.0
    rc, out, err = _run([exe, "auth", "status"], 20, cwd=os.path.expanduser("~"))
    if rc is None:
        return _acct_aug_body(error="auggie auth status timed out after 20 s" if err == b"timeout"
                              else "auggie couldn't be started"), False, 5.0
    lines = [l.strip() for l in (out or b"").decode("utf-8", "replace").splitlines()]
    if rc == 0 and "Logged in." in lines:
        return _acct_aug_body(logged_in=True, label="Logged in · Augment (account name isn't reported by auggie)"), True, 0.0
    if rc == 1 and "Not logged in." in lines:
        return _acct_aug_body(label="Not logged in"), True, 0.0
    return _acct_aug_body(error="couldn't read auggie auth status"), False, 5.0


_AUG = _Bg(60, 5, _acct_auggie_producer, _acct_aug_body(label="Checking…"))


def auggie_auth_status(fresh=False):
    d = _AUG.get(fresh)
    return {k: d.get(k) for k in _AUGGIE_AUTH_KEYS}


def auggie_usage():
    """Calendar month to date (UTC), local session cost only: synchronous, local reads."""
    now = datetime.datetime.now(datetime.timezone.utc)
    since = datetime.datetime(now.year, now.month, 1, tzinfo=datetime.timezone.utc).timestamp()
    out = {"available": os.path.isdir(config.AUGGIE_SESSIONS), "label": "Local session cost, not account balance",
           "window": "This month (UTC, from %s 1)" % _ACCT_MONTHS[now.month - 1], "cost_text": "", "sessions": 0, "note": ""}
    if not out["available"]:
        out["note"] = "No ~/.augment/sessions folder found."
        return out
    mc = month_cost(since)
    out["cost_text"] = "$%.2f" % mc["usd"]
    out["sessions"] = mc["sessions"]
    note = "Auggie CLI sessions read from %s; sub-agent cost counts in the month the session was last active" % ", ".join(mc["sources"])
    if mc["unpriced"]:
        note += "; %d billed entr%s had no readable price" % (mc["unpriced"], "y" if mc["unpriced"] == 1 else "ies")
    out["note"] = note + ". Sessions from Auggie 1.3+ (~/.augment/sessions-v2) aren't read yet."
    return out


def usage_invalidate(name):
    """Drop a cached result (login or key change): 'claude', 'openrouter' or 'auggie_auth'."""
    if name == "openrouter":
        _ACCT_STATE["or_n"] = _ACCT_STATE["orm_n"] = 0
        _ORM.invalidate()
    {"claude": _CLAUDE, "openrouter": _OR, "auggie_auth": _AUG}[name].invalidate()

"""Live Setup and Help state.

Every step is judged from what this machine actually has: the same config snapshot
GET /api/config serves, the cached health checks, provider availability, the tunnel
status and the update status. It runs no process, opens no socket and writes nothing.

Statuses: done, default, todo, optional, blocked, unknown (check on this machine),
info. A step is never done because somebody opened a page. Non-local callers get no
local facts: health, login, key, tunnel, update and local-only settings become
``unknown`` with a "check on this machine" hint, and NOTIFY_CMD is blanked.
"""
from . import config, store

LOCAL_CHECKS = frozenset({"health", "or_key", "tunnel_on", "tunnel_cred", "update_ok"})
LOCAL_CFG_CHECKS = frozenset({"cfg_eq", "cfg_set", "cfg_any"})


def _overrides():
    data = store._load_json(config.CONFIG_FILE, {})
    return data if isinstance(data, dict) else {}


def _snapshot():
    from . import tunnel
    try:
        overrides = tunnel.update_config(lambda _d: False, apply=True)   # read and apply under the writers' lock
    except (OSError, ValueError):                                        # unreadable: tolerated, nothing applied
        overrides = _overrides()
    snap = config.snapshot(overrides)
    for key in snap:
        snap[key]["default"] = config.default_of(key)
    return snap, overrides


def _health_rows():
    try:
        from . import health
        return {row.get("id"): row for row in health.checks() if isinstance(row, dict)}
    except Exception:
        return {}


def _providers_any():
    try:
        from .registry import PROVIDERS
        return any(bool(p.available()) for p in PROVIDERS)
    except Exception:
        return False


def _tunnel():
    try:
        from . import tunnel
        return tunnel.status()
    except Exception:
        return {}


def _tunnel_cred(overrides):
    try:
        return bool(config.resolve_tunnel_user(overrides)) and bool(config.resolve_tunnel_pass(overrides))
    except Exception:
        return False


def _update():
    try:
        from . import update
        return update.update_status()
    except Exception:
        return {}


def _events_cfg_version():
    try:
        from . import events
        return events.cfg_version()
    except Exception:
        return 0


def _cfg_value(snap, key):
    entry = snap.get(key)
    return (entry.get("value"), entry.get("default")) if isinstance(entry, dict) else (None, None)


def _cfg_check(kind, key, target, snap):
    value, default = _cfg_value(snap, key)
    if kind == "cfg_any":
        ok = bool(value)
    elif kind == "cfg_set":
        ok = value not in (None, "", [], {})
    else:  # cfg_eq
        ok = value == target
    if not ok:
        return "todo", value, default
    return ("default" if value == default else "done"), value, default


def _health_check(row):
    if not isinstance(row, dict):
        return "unknown", "Not checked yet. Open Config."
    ok = row.get("ok")
    detail = row.get("detail") or row.get("title") or ""
    if ok is None:
        return "unknown", detail
    return ("done" if ok else "todo"), detail


def _step_state(guide, step, cfg, local, health_rows, overrides):
    check = step.get("check")
    entry = {"status": "info", "detail": "", "needs": list(step.get("needs") or [])}
    if check is None:
        entry["detail"] = step.get("summary") or ""
        return entry
    kind = check[0]
    if kind in LOCAL_CHECKS and not local:
        entry.update(status="unknown", detail=config_local_hint())
        return entry
    if kind in LOCAL_CFG_CHECKS:
        key = check[1]
        if not local and key in config.LOCAL_ONLY_KEYS:
            entry.update(status="unknown", detail=config_local_hint())
            return entry
        target = check[2] if len(check) > 2 else None
        status, value, default = _cfg_check(kind, key, target, cfg)
        entry.update(status=status, value=value, default=default,
                     detail="%s is %s" % (key, "set" if status in ("done", "default") else "not set"))
        return entry
    if kind == "always":
        entry.update(status="done", detail="Ready.")
        return entry
    if kind == "providers_any":
        found = _providers_any()
        entry.update(status="done" if found else "todo",
                     detail="Session logs found." if found else "No session logs found yet.")
        return entry
    if kind == "health":
        status, detail = _health_check(health_rows.get(check[1]))
        entry.update(status=status, detail=detail)
        return entry
    if kind == "or_key":
        try:
            from .accounts import openrouter_peek
            key_set = bool(openrouter_peek().get("key_set"))
        except Exception:
            key_set = False
        entry.update(status="done" if key_set else "todo",
                     detail="An OpenRouter key is saved." if key_set else "No OpenRouter key is saved.")
        return entry
    if kind == "tunnel_on":
        st = _tunnel()
        on = bool(st.get("on"))
        entry.update(status="done" if on else "todo",
                     detail=("Tunnel is on: %s" % st.get("url")) if on and st.get("url")
                     else ("Tunnel is on." if on else "Tunnel is off."))
        return entry
    if kind == "tunnel_cred":
        ok = _tunnel_cred(overrides)
        entry.update(status="done" if ok else "todo",
                     detail="Tunnel credentials are staged." if ok else "No tunnel credential is staged.")
        return entry
    if kind == "update_ok":
        st = _update()
        if not st:
            entry.update(status="unknown", detail=config_local_hint())
            return entry
        if st.get("kind") != "git":
            entry.update(status="info", detail=st.get("reason") or "No in-app update for this build.")
            return entry
        behind = st.get("behind") or 0
        ok = behind == 0 and not st.get("dirty")
        entry.update(status="done" if ok else "todo",
                     detail=st.get("reason") or ("Up to date." if ok else "An update is available."))
        return entry
    if kind == "mix_roles":
        key = check[1]
        value, default = _cfg_value(cfg, key)
        if value in (None, "", [], {}):
            entry.update(status="todo", value=value, default=default, detail="%s is not set" % key)
            return entry
        if not local:                                  # only this machine can read the rollup
            entry.update(status="done", value=value, default=default, detail="%s is set" % key)
            return entry
        bad = []
        try:
            from . import models
            bad = models.role_save_refusals(value) if models is not None else []
        except Exception:
            pass
        if bad:
            role, mid, why = bad[0]
            try:
                from . import models
                rlabel = models.role_label(role)
            except Exception:
                rlabel = role
            entry.update(status="todo", value=value, default=default,
                         detail="%s = %s: %s" % (rlabel, mid, why))
            entry["_failing"] = True                      # a broken mapping is red, not "optional"
        else:
            entry.update(status="done" if value != default else "default", value=value, default=default,
                         detail="%s is set" % key)
        return entry
    entry.update(status="unknown", detail="Unknown check.")
    return entry


def config_local_hint():
    return "Only from the machine running Bob"


def _guide_counts(steps):
    done = sum(1 for s in steps if s["status"] in ("done", "default"))
    optional_open = sum(1 for s in steps
                        if s.get("_optional") and s["status"] not in ("done", "default"))
    return {"done": done, "total": len(steps), "optional_open": optional_open}


def _next_steps(guides, steps):
    ordered = []
    for guide in sorted(guides, key=lambda g: g.get("rank", 0)):
        for step in guide.get("steps", []):
            sid = "%s.%s" % (guide["id"], step["id"])
            ordered.append((guide, step, steps.get(sid, {})))
    picked = []

    def add(guide, step, why):
        sid = "%s.%s" % (guide["id"], step["id"])
        if any(p["step"] == sid for p in picked):
            return
        picked.append({"step": sid, "why": why})

    # 1. failing health checks (including optional ones: a red check is still red).
    for guide, step, st in ordered:
        check = step.get("check") or ()
        if check and check[0] == "health" and st.get("status") in ("todo", "optional"):
            add(guide, step, step.get("why") or ("Health check: %s" % step.get("title", "")))
    # 2. the first required to-dos in guide order, then optional ones.
    for want_optional in (False, True):
        for guide, step, st in ordered:
            if bool(step.get("optional")) != want_optional:
                continue
            wanted = "optional" if want_optional else "todo"
            if st.get("status") == wanted:
                add(guide, step, step.get("why") or ("%s: %s" % (guide.get("title", ""),
                                                                 step.get("title", ""))))
    return picked[:5]


def state(handler_local, readonly, now=None):
    """The live state payload. ``now`` is accepted for callers/tests that pin time."""
    local = bool(handler_local)
    cfg, overrides = _snapshot()
    if not local:
        # Same policy as GET /api/config: the command itself is never sent off-box.
        cfg["NOTIFY_CMD"]["value"] = []
    health_rows = _health_rows() if local else {}
    steps = {}
    for guide in sorted(GUIDES_SORTED, key=lambda g: g.get("rank", 0)):
        for step in guide.get("steps", []):
            sid = "%s.%s" % (guide["id"], step["id"])
            entry = _step_state(guide, step, cfg, local, health_rows, overrides)
            entry["_optional"] = bool(step.get("optional"))
            steps[sid] = entry
    # A need that is not done/default blocks the step. A local-only unknown on a
    # non-local viewer is "check on this machine", not a false "cannot start".
    for guide in GUIDES_SORTED:
        for step in guide.get("steps", []):
            sid = "%s.%s" % (guide["id"], step["id"])
            entry = steps[sid]
            needs = entry.get("needs") or []
            unmet = [n for n in needs if steps.get(n, {}).get("status") not in ("done", "default")]
            if not unmet:
                continue
            if not local and any(steps.get(n, {}).get("status") == "unknown" for n in unmet):
                entry["status"] = "unknown"
                entry["detail"] = config_local_hint()
            else:
                entry["status"] = "blocked"
                entry["detail"] = "Cannot start yet: finish %s first." % ", ".join(unmet)
    for guide in GUIDES_SORTED:
        for step in guide.get("steps", []):
            entry = steps["%s.%s" % (guide["id"], step["id"])]
            if step.get("optional") and entry["status"] == "todo" and not entry.get("_failing"):
                entry["status"] = "optional"
    guides = {}
    for guide in GUIDES_SORTED:
        rows = []
        for step in guide.get("steps", []):
            row = steps["%s.%s" % (guide["id"], step["id"])]
            rows.append(row)
        guides[guide["id"]] = _guide_counts(rows)
    for entry in steps.values():
        entry.pop("_optional", None)
        entry.pop("_failing", None)
    return {
        "viewer": {"local": local, "readonly": bool(readonly),
                   "terminal": bool(config.TERMINAL)},
        "cfg_version": _events_cfg_version(),
        # The write UI needs the same two sets the POST /api/config route enforces:
        # local-only keys (LOCAL_ONLY_KEYS plus the secret branch) and the keys whose
        # value must never be echoed. Both are policy, so they are served, never
        # re-derived in JS.
        "local_only_keys": sorted(config.LOCAL_ONLY_KEYS | set(config.SECRET_EDITABLE)),
        "secret_keys": sorted(config.SECRET_EDITABLE),
        "cfg": cfg,
        "steps": steps,
        "guides": guides,
        "next": _next_steps(GUIDES_SORTED, steps),
    }


def _sorted_guides():
    from . import help_content
    return sorted(help_content.GUIDES, key=lambda g: g.get("rank", 0))


GUIDES_SORTED = _sorted_guides()
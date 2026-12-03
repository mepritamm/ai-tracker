// Model picker UI (GET /api/models, POST /api/models/wrapper). Server owns policy: every wrapper, role, model id
// and "which ids this wrapper can serve" (`servable`) rendered here comes from the server -- nothing is hard-coded.
// Loaded before ext_vt.js and ext_cr_dialogs.js use it (lazily, at click time, via window.ExtModels).
(function () {
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;       // server strings are always textContent, never innerHTML
    return e;
  }

  var cache = null, cacheAt = 0;
  function load(cb, force, rescan) {       // rescan: GET /api/models?refresh=1 (the server restarts its wrapper scan)
    if (!force && cache && Date.now() - cacheAt < 5000) { cb(cache); return; }
    fetch(rescan ? "/api/models?refresh=1" : "/api/models").then(function (r) { return r.json().then(function (j) { return r.ok ? j : { error: j.error || "unavailable" }; }); })
      .then(function (j) { if (!j.error && !j.scanning) { cache = j; cacheAt = Date.now(); } cb(j); })
      .catch(function () { cb({ error: "couldn't reach the server" }); });
  }

  // While the server reports scanning:true, re-run repaint() (which must refetch) every 1.5 s, at most 20 times
  // (~30 s), and only while isOpen() holds. Idempotent per data object; stops on its own once scanning is false.
  var scanTries = 0, scanTimer = null;
  function watchScan(d, isOpen, repaint) {
    if (!d || !d.scanning) { scanTries = 0; return; }
    if (scanTries >= 20 || !isOpen()) return;
    clearTimeout(scanTimer);
    scanTries++;
    scanTimer = setTimeout(function () { if (isOpen()) repaint(); }, 1500);
  }

  // POST one fixed action ({action: sync|create|recreate|install_litellm, ...}); cb(httpStatus, body).
  function act(body, cb) {
    fetch("/api/models/wrapper", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { cache = null; cb(r.status, j); }); })
      .catch(function () { cb(0, { error: "couldn't reach the server" }); });
  }

  function opt(value, label) { var o = el("option", null, label); o.value = value; return o; }
  function byPath(d, p) { return (d.wrappers || []).filter(function (w) { return w.path === p; })[0]; }

  // ---- the new-session dialog's collapsed "Models" section. get() -> null (collapsed: the launch request
  // carries no wrapper, so the server applies its configured default) or {wrapper, roles} exactly as displayed.
  function mount(host) {
    var det = el("details", "mixsec");
    det.appendChild(el("summary", null, "Models"));
    var inner = el("div", "mixbody", "loading…");
    det.appendChild(inner);
    host.appendChild(det);
    var data = null, wsel = null, rsel = {};

    function fillRoles(prefill) {
      var w = byPath(data, wsel.value), rows = inner.querySelector(".mixroles");
      rows.textContent = "";
      var defs = (data.defaults && data.defaults.roles) || {};
      (data.roles || []).forEach(function (r) {
        var row = el("label", "mixrow"), s = el("select");
        row.appendChild(el("span", "mixrole", r.label || r.id));
        s.appendChild(opt("", "wrapper default"));
        var state = w ? (w.roles || {})[r.id] : null;
        var can = !!w && (w.pickable || []).indexOf(r.id) >= 0;
        (can ? w.servable || [] : []).forEach(function (m) { s.appendChild(opt(m, m)); });
        if (can && prefill && defs[r.id] && (w.servable || []).indexOf(defs[r.id]) >= 0) s.value = defs[r.id];
        s.disabled = !can;
        rsel[r.id] = s;
        row.appendChild(s);
        if (w && !can) row.appendChild(el("span", "mixnote", state === "hard" ? "set by the wrapper" : "fixed"));
        rows.appendChild(row);
      });
    }

    function build(d) {
      data = d;
      inner.textContent = "";
      if (d.error) { inner.textContent = d.error; return; }
      watchScan(d, function () { return det.open && det.isConnected !== false; }, function () { load(build, true); });
      var row = el("label", "mixrow");
      row.appendChild(el("span", "mixrole", "Wrapper"));
      wsel = el("select");
      wsel.appendChild(opt("", "plain claude (no wrapper)"));
      (d.wrappers || []).filter(function (w) { return !w.missing; }).forEach(function (w) { wsel.appendChild(opt(w.path, w.label || w.name)); });
      wsel.value = (d.defaults && d.defaults.wrapper) || "";
      wsel.addEventListener("change", function () { fillRoles(true); });
      row.appendChild(wsel);
      inner.appendChild(row);
      inner.appendChild(el("div", "mixroles"));
      fillRoles(true);
    }

    det.addEventListener("toggle", function () { if (det.open && !data) load(build); });
    return {
      get: function () {
        if (!det.open || !data || data.error || !wsel) return null;      // what the open section shows is what launches
        if (!wsel.value) return { wrapper: "", roles: {} };           // explicit opt-out of the server-side default
        var roles = {};
        Object.keys(rsel).forEach(function (k) { if (rsel[k].value) roles[k] = rsel[k].value; });
        return { wrapper: wsel.value, roles: roles };
      },
    };
  }

  // ---- a resume that 400'd with `recreate: <path>` (its wrapper is missing): confirm, rebuild, then retry.
  function confirmRecreate(body, retry, stillCurrent) {
    var path = body && typeof body.recreate === "string" ? body.recreate : "";
    if (!path) return false;
    var go = function (extra) {
      act(Object.assign({ action: "recreate", path: path }, extra || {}), function (st, j) {
        if (st === 409 && j.token) {
          var ok = false;
          try { ok = window.confirm((j.notice || "Recreate the missing wrapper?") + "\n\nRecreate it now?"); } catch (e) {}
          if (ok) go({ confirm: true, token: j.token });
        } else if (st === 200) {
          if (!stillCurrent || stillCurrent()) retry();
        } else {
          try { alert(j.error || "couldn't recreate the wrapper"); } catch (e) {}
        }
      });
    };
    var text = (body.error || "") + "\n\nRebuild the wrapper " + path + " from the tracker's template?";
    var yes = false;
    try { yes = window.confirm(text); } catch (e) {}
    if (yes) go();
    return true;
  }

  // ---- Config -> Models panels (default/role/model rows live in ext_cr_dialogs.js on its serverRow).
  // Each returns an element; repaint() re-fetches and redraws the whole section. Everything shown is server data.
  function runner(wrap, repaint) {
    function run(btn, status, body, after) {
      btn.disabled = true; status.textContent = "working…";
      act(body, function (st, j) {
        btn.disabled = false;
        if (st === 409 && j.needs) {
          var ok = false;
          try { ok = window.confirm(j.notice || "Please confirm."); } catch (e) {}
          if (ok) { var b2 = Object.assign({}, body); b2[j.needs] = true; if (j.token) b2.token = j.token; run(btn, status, b2, after); }
          else status.textContent = "cancelled";
          return;
        }
        status.textContent = st === 200 ? (after ? after(j) : "done") : (j.error || "failed");
        if (st === 200) repaint();
      });
    }
    function line(label, btnText, onClick, disabled) {
      var row = el("div", "mixrow"), b = el("button", "mini", btnText), s = el("span", "mixnote");
      if (label != null) row.appendChild(el("span", "mixrole", label));
      row.appendChild(b); row.appendChild(s);
      b.disabled = !!disabled;
      b.addEventListener("click", function () { onClick(b, s); });
      wrap.appendChild(row);
      return row;
    }
    return { run: run, line: line };
  }

  // 1. Wrappers: every scanned wrapper with kind, path, status and its actions; Create wrapper; Rescan.
  function wrappers(d, repaint, rescan) {
    var wrap = el("div", "mixactions mixwrappers"), r = runner(wrap, repaint);
    function note(t) { var n = el("div", "mixnote", t); wrap.appendChild(n); return n; }
    var list = (d.wrappers || []).filter(function (w) { return w.kind !== "plain"; });
    if (!list.length) note("No wrappers found" + (d.scanning ? " yet; the scan is still running." : "."));
    list.forEach(function (w) {
      var status = w.missing ? "missing (" + (w.recreatable === "auto" ? "tracker-made, recreates without a prompt" : "your own wrapper, needs your confirm") + ")" : w.proxy_in_pane ? "proxy runs inside the terminal pane" : "installed";
      var card = el("div", "mixwrapper");
      var head = el("div", "mixrow");
      head.appendChild(el("span", "mixrole", w.name));
      head.appendChild(el("span", "mixnote", w.kind + " · " + status + (w.live_sessions > 0 ? " · " + w.live_sessions + " live session(s)" : "")));
      card.appendChild(head);
      card.appendChild(el("div", "mixnote mixpath", w.path));
      wrap.appendChild(card);
      var sub = runner(card, repaint);
      if (w.kind === "mix") {
        sub.line(null, "Sync models", function (b, s) {
          if (w.live_sessions > 0) {
            var ok = false;
            try { ok = window.confirm(w.live_sessions + " live session(s) use " + w.name + ". Sync rewrites its alias block; the shared proxy restarts on the next launch of " + w.name + ", and those sessions lose it for a few seconds then. Continue?"); } catch (e) {}
            if (!ok) return;
          }
          sub.run(b, s, { action: "sync", path: w.path }, function (j) { return "synced" + (j.live_sessions ? " (" + j.live_sessions + " live)" : ""); });
        });
      }
      if (w.proxy_in_pane && w.managed_name) {
        sub.line(null, "Create managed copy (" + w.managed_name + ")", function (b, s) { sub.run(b, s, { action: "create", name: w.managed_name }); });
        card.appendChild(el("div", "mixnote", w.name + " starts its proxy inside the terminal pane, so closing that pane stops the proxy for every session using it. A managed copy runs its proxy detached."));
      }
      if (w.missing) sub.line(null, "Recreate", function (b, s) { confirmRecreate({ recreate: w.path, error: w.name + " is missing." }, repaint); });
    });
    var crow = el("div", "mixrow"), inp = el("input"), cb = el("button", "mini", "Create wrapper"), cs = el("span", "mixnote");
    inp.placeholder = "name, e.g. claude-mine"; inp.autocomplete = "off";
    crow.appendChild(el("span", "mixrole", "New wrapper")); crow.appendChild(inp); crow.appendChild(cb); crow.appendChild(cs);
    cb.disabled = d.or_key_source === false;
    cb.addEventListener("click", function () { r.run(cb, cs, { action: "create", name: inp.value.trim() }); });
    wrap.appendChild(crow);
    if (d.or_key_source === false) note("Create needs an existing wrapper that shows where the OpenRouter key comes from; none was found.");
    var rrow = el("div", "mixrow"), rb = el("button", "mini", "Rescan"), rs = el("span", "mixnote");
    rrow.appendChild(rb); rrow.appendChild(rs);
    rb.addEventListener("click", function () { rb.disabled = true; rs.textContent = "scanning…"; rescan(); });
    wrap.appendChild(rrow);
    return wrap;
  }

  // 3b. read-only catalog: per wrapper, the ids the server says it can serve.
  function catalog(d) {
    var wrap = el("div", "mixactions mixcatalog");
    var list = (d.wrappers || []).filter(function (w) { return !w.missing; });
    if (!list.length) wrap.appendChild(el("div", "mixnote", "No catalog."));
    list.forEach(function (w) {
      var ids = w.servable || [], row = el("div", "mixrow");
      row.appendChild(el("span", "mixrole", w.name));
      row.appendChild(el("span", "mixnote", ids.length ? ids.join(", ") : "none"));
      wrap.appendChild(row);
    });
    return wrap;
  }

  // 4. LiteLLM: presence, version when the server reports one, Install (the 409 notice is the confirm), job status.
  function litellm(d, repaint) {
    var wrap = el("div", "mixactions mixlitellm"), r = runner(wrap, repaint);
    var ll = d.litellm || {}, job = ll.job || {};
    var row = r.line("LiteLLM", "Install LiteLLM", function (b, s) {
      r.run(b, s, { action: "install_litellm" });       // the server's 409 notice names the exact command; run() confirms it
    }, ll.installed || d.uv === false || job.state === "running");
    row.appendChild(el("span", "mixnote", ll.installed ? "installed" + (ll.version ? " " + ll.version : "") + (ll.path ? " (" + ll.path + ")" : "") : d.uv === false ? "uv not found" : "not installed"));
    if (job.state && job.state !== "idle") row.appendChild(el("span", "mixnote", "install: " + job.state + (job.detail ? " — " + job.detail : "")));
    return wrap;
  }

  window.ExtModels = { load: load, act: act, mount: mount, watchScan: watchScan, confirmRecreate: confirmRecreate, wrappers: wrappers, catalog: catalog, litellm: litellm };
})();

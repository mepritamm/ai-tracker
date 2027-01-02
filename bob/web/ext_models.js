// Model picker UI (GET /api/models, POST /api/models/wrapper). Server owns policy: every wrapper, role, model id
// and "which ids this wrapper can serve" (`servable`) rendered here comes from the server -- nothing is hard-coded.
// Loaded before ext_vt.js and ext_cr_dialogs.js use it (lazily, at click time, via window.ExtModels).
(function () {
  function el(tag, cls, text) {
    // UI.h is the shared DOM builder; the fallback keeps this file usable in
    // the standalone harnesses that load it without ui.js.
    if (typeof window !== 'undefined' && window.UI && typeof window.UI.h === 'function') {
      var attrs = {};
      if (cls) attrs.class = cls;
      if (text != null) attrs.text = text;        // server strings stay textContent, never innerHTML
      return window.UI.h(tag, attrs);
    }
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function chip(text) {
    if (typeof window !== 'undefined' && window.UI && typeof window.UI.chip === 'function') {
      return window.UI.chip(text, {kind: 'badge', tone: 'model'});
    }
    return el('span', 'mixchip', text);
  }

  function button(text, onClick, kind) {
    var b;
    if (typeof window !== 'undefined' && window.UI && typeof window.UI.button === 'function') b = window.UI.button(text, {kind: kind || 'outline', size: 'sm'});
    else { b = el('button', 'mini', text); b.type = 'button'; }
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }

  function picker(name) {                 // a select on the shared field style; `name` when no <label> wraps it
    var s = el('select', 'ui-input');
    if (name) s.setAttribute('aria-label', name);
    return s;
  }

  var cache = null, cacheAt = 0, saving = false;
  // The backend-push seam (P0): the Control Room's one /api/events listener tells us when a model source changed.
  // It reaches this shared module through a document CustomEvent (the same seam ext_plans.js uses), never a direct
  // ExtModels call, so the shared->cr identifier ratchet stays flat.
  var _streamOpen = false;
  var _onModels = [];               // {host, fn} of still-open models surfaces; a disconnected host is dropped
  function streamOpen() { return _streamOpen; }
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('bob:models:stream', function (ev) { _streamOpen = !!(ev && ev.detail && ev.detail.open); });
    document.addEventListener('bob:models:changed', function (ev) {
      cache = null; cacheAt = 0;
      var n = ev && ev.detail && ev.detail.n;
      var keep = [];
      _onModels.forEach(function (h) {
        if (h.host && h.host.isConnected !== false) { keep.push(h); try { h.fn(n); } catch (e) {} }
      });
      _onModels = keep;
    });
  }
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

  // THE OpenRouter-listing warm-up (launch picker, resume dialog, resume pre-check): resolves true once
  // GET /api/models/openrouter reports state ok; false at once unless d.openrouter is {enabled, !known}; false on
  // error/rejected/not_set, after 20 reads 1.5 s apart, or when isOpen() turns false. The first read is unconditional.
  function warmListing(d, isOpen) {
    var o = (d && d.openrouter) || {};
    if (!o.enabled || o.known) return Promise.resolve(false);
    return new Promise(function (resolve) {
      var warm = function (n) {
        fetch("/api/models/openrouter").then(function (r) { return r.json(); }).then(function (j) {
          if (j && j.state === "ok") { resolve(true); return; }
          if (j && (j.state === "loading" || j.refreshing) && n < 20) {
            if (streamOpen()) { resolve(false); return; }   // pushed change will repaint; no client poll while open
            setTimeout(function () { if (isOpen()) warm(n + 1); else resolve(false); }, 1500);
            return;
          }
          resolve(false);                               // error / rejected / not_set: the server label explains
        }).catch(function () { resolve(false); });
      };
      warm(1);
    });
  }

  // Render the server's listing label into host and start ONE warm chain per st ({warmed:false}); reload() on ok.
  function listingNote(host, d, st, isOpen, reload) {
    var o = (d && d.openrouter) || {};
    if (o.label) host.appendChild(el("div", "mixnote", o.label));
    if (o.enabled && !o.known && !st.warmed) {
      st.warmed = true;
      warmListing(d, isOpen).then(function (ok) { if (ok) reload(); });
    }
  }

  // POST one fixed action ({action: sync|create|recreate|install_litellm, ...}); cb(httpStatus, body).
  function act(body, cb) {
    fetch("/api/models/wrapper", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { cache = null; cb(r.status, j); }); })
      .catch(function () { cb(0, { error: "couldn't reach the server" }); });
  }

  function opt(value, label) { var o = el("option", null, label); o.value = value; return o; }
  function byPath(d, p) { return (d.wrappers || []).filter(function (w) { return w.path === p; })[0]; }

  // Ask the server to (re)check a mix wrapper's proxy's live id set. One-shot, fire-and-forget: the result reaches any
  // open picker through the models push, and a failed or slow call is simply absent. Never from load()/a poll.
  function fireProxyCheck(wrapperPath) {
    if (!wrapperPath) return;
    try { fetch('/api/models/proxy-check?wrapper=' + encodeURIComponent(wrapperPath)).catch(function () {}); } catch (e) {}
  }

  // A warm reload repaints the role rows; keep the user's in-progress pick for each role when the new options still
  // serve it, falling back to the caller's preset (saved record / server defaults) otherwise. Shared by both pickers.
  function keepPicks(rsel, preset) {
    var out = {}, k;
    for (k in preset || {}) out[k] = preset[k];
    Object.keys(rsel || {}).forEach(function (role) {
      var s = rsel[role];
      var v = s && typeof s === "object" && "value" in s ? s.value : s;
      if (v) out[role] = v;
    });
    return out;
  }

  // The exact-resume pre-check can wait on the OpenRouter listing before any dialog exists. Show that wait on the
  // control that started the resume (the element focused when resumeChoice was entered), then restore it.
  function resumeControl() {
    var c = typeof document !== "undefined" && document.activeElement;
    var tag = c && (c.tagName || c.tag || "").toLowerCase();
    return c && typeof c.disabled === "boolean" && (tag === "button" || tag === "a") ? c : null;
  }
  function setBusy(c, on) {
    if (!c) return;
    if (on) {
      if (c._mixBusy) return;
      c._mixBusy = {disabled: c.disabled, text: c.textContent,
                    nodes: c.childNodes ? Array.prototype.slice.call(c.childNodes) : null};
      c.disabled = true;
      c.textContent = "Checking models…";
    } else {
      var b = c._mixBusy;
      if (!b) return;
      c._mixBusy = null;
      if (b.nodes) { c.textContent = ""; b.nodes.forEach(function (n) { c.appendChild(n); }); }
      else c.textContent = b.text;
      c.disabled = b.disabled;
    }
  }
  function hint(text) {
    var d = el("details", "mixhint"), s = el("summary", null, "ⓘ");
    s.setAttribute("aria-label", "How this is mapped"); s.title = "How this is mapped";
    d.appendChild(s); d.appendChild(el("div", "mixnote", text || ""));
    return d;
  }

  // ---- role rows shared by the new-session picker and the resume dialog. `preset` pre-selects ids that are in
  // that role's offered list; the server owns every label/id (nothing is hard-coded here). `saved` = {roles, say(id, why)}:
  // a saved pick this wrapper can't offer is never dropped silently, its row says so while nothing else is picked.
  function roleRows(rows, data, w, preset, saved) {
    var rsel = {};
    rows.textContent = "";
    (data.roles || []).forEach(function (r) {
      var row = el("label", "mixrow"), s = picker();
      var label = el("span", "mixrole", r.label || r.id); label.appendChild(hint(r.hint)); row.appendChild(label);
      var offKey = w && (w.default_blocked || {})[r.id];      // server label: blank here would launch an off-key model
      s.appendChild(opt("", offKey ? "wrapper default \u2014 " + offKey : "wrapper default"));
      var state = w ? (w.roles || {})[r.id] : null;
      var can = !!w && (w.pickable || []).indexOf(r.id) >= 0;
      var ids = can ? (w.servable_by_role || {})[r.id] || [] : [];
      var mapped = ((w && w.pinned) || {})[r.id] || [], mark = (data.labels || {}).mapped;   // the user's existing mapping (server-owned)
      var labelOf = {};
      (data.catalog || []).forEach(function (c) { labelOf[c.id] = c.label || c.id; });       // server-owned display label
      var mopt = function (m) { var t = labelOf[m] || m; return opt(m, mapped.indexOf(m) >= 0 && mark ? t + " \u2014 " + mark : t); };
      if (r.tier == null) {
        Object.keys(data.tier_labels || {}).forEach(function (tier) {
          var group = el("optgroup"), matching = ids.filter(function (m) { return ((w.servable_tier || {})[m] || "unclassified") === tier; });
          if (!matching.length) return;
          group.label = data.tier_labels[tier]; matching.forEach(function (m) { group.appendChild(mopt(m)); }); s.appendChild(group);
        });
      } else ids.forEach(function (m) { s.appendChild(mopt(m)); });
      if (can && r.tier != null && !ids.length && (data.labels || {}).none_in_tier) { var none = opt("", data.labels.none_in_tier); none.disabled = true; s.appendChild(none); }
      (can ? (w.blocked_by_role || {})[r.id] || [] : []).forEach(function (b) { var o = opt(b.id, b.id + " \u2014 blocked: " + b.reason); o.disabled = true; s.appendChild(o); });
      if (can && preset && preset[r.id] && ids.indexOf(preset[r.id]) >= 0) s.value = preset[r.id];
      s.disabled = !can;
      s.mixOffered = ids;
      rsel[r.id] = s;
      row.appendChild(s);
      if (w && !can) row.appendChild(el("span", "mixnote", state === "hard" ? "set by the wrapper" : "fixed"));
      rows.appendChild(row);
      var was = can && saved && (saved.roles || {})[r.id];
      if (was && ids.indexOf(was) < 0) {
        var bad = ((w.blocked_by_role || {})[r.id] || []).filter(function (b) { return b.id === was; })[0];
        var lost = el("div", "mixnote", saved.say(was, bad ? bad.reason : "not offered on this wrapper", offKey));
        lost.hidden = !!s.value;
        s.addEventListener("change", function () { lost.hidden = !!s.value; });
        rows.appendChild(lost);
      }
    });
    return rsel;
  }

  // ---- the new-session dialog's collapsed "Models" section. get() -> null (collapsed: the launch request
  // carries no wrapper, so the server applies its configured default) or {wrapper, roles} exactly as displayed.
  function mount(host) {
    var det = el("details", "mixsec");
    det.appendChild(el("summary", null, "Models"));
    var inner = el("div", "mixbody", "loading…");
    det.appendChild(inner);
    host.appendChild(det);
    var data = null, wsel = null, rsel = {}, wst = {warmed: false};

    function fillRoles(prefill, keep) {
      var defs = (data.defaults && data.defaults.roles) || {};
      var preset = prefill ? defs : {};
      rsel = roleRows(inner.querySelector(".mixroles"), data, byPath(data, wsel.value), keep ? keepPicks(rsel, preset) : preset,
                      { roles: preset, say: function (id, why, offKey) { return "Saved pick " + id + " is not used here: " + why + ". " + (offKey ? "Instead, " + offKey + "." : "This launch uses the wrapper default."); } });
    }

    function build(d) {
      data = d;
      inner.textContent = "";
      if (d.error) { inner.textContent = d.error; return; }
      watchScan(d, function () { return det.open && det.isConnected !== false; }, function () { load(build, true); });
      var row = el("label", "mixrow");
      row.appendChild(el("span", "mixrole", "Wrapper"));
      wsel = picker();
      wsel.appendChild(opt("", "plain claude (no wrapper)"));
      (d.wrappers || []).filter(function (w) { return !w.missing; }).forEach(function (w) { wsel.appendChild(opt(w.path, w.label || w.name)); });
      wsel.value = (d.defaults && d.defaults.picker_wrapper) || "";     // server-provided: plain claude
      wsel.addEventListener("change", function () {
        fillRoles(true);
        var mw = byPath(data, wsel.value);
        if (mw && mw.kind === 'mix') fireProxyCheck(mw.path);
      });
      row.appendChild(wsel);
      inner.appendChild(row);
      inner.appendChild(el("div", "mixroles"));
      fillRoles(true, true);                       // a warm/scan reload keeps the user's picks
      var mw0 = byPath(data, wsel.value);
      if (mw0 && mw0.kind === 'mix') fireProxyCheck(mw0.path);
      // server-owned: enabled/known/label, never re-derived here
      listingNote(inner, d, wst, function () { return det.open && det.isConnected !== false; },
                  function () { load(build, true); });
    }

    det.addEventListener("toggle", function () { if (det.open && !data) load(build); });
    _onModels.push({ host: det, fn: function () { if (det.isConnected !== false && det.open && data) load(build, true); } });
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
    var text = (body.error || "") + "\n\nRebuild the wrapper " + path + " from Bob's template?";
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
        var good = st === 200 || st === 202;
        status.textContent = good ? (after ? after(j) : "done") : (j.error || "failed");
        if (good) repaint();
      });
    }
    function line(label, btnText, onClick, disabled) {
      var row = el("div", "mixrow"), b = button(btnText), s = el("span", "mixnote");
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
  var wrapTimer = null, wrapStart = 0;
  function pollBusy(wrap, d, repaint) {      // while a Test or a proxy restart is running server-side: repaint every 3 s, bounded
    var busy = (d.wrappers || []).some(function (w) {
      return (w.test && w.test.state === "running") || (w.proxy && w.proxy.restart && w.proxy.restart.state === "restarting");
    });
    clearTimeout(wrapTimer);
    if (!busy) { wrapStart = 0; return; }
    if (!wrapStart) wrapStart = Date.now();
    if (Date.now() - wrapStart > 300000) return;      // covers the server's 180 s test budget and two 90 s proxy restarts
    wrapTimer = setTimeout(function () { if (wrap.isConnected !== false) repaint(); }, 3000);
  }
  function fmtUsd(x) { return "$" + (+x || 0).toFixed(4); }
  // The Test result of one wrapper (server fields only): the free checks, then the estimate + the confirmed real test.
  function testBlock(card, w, sub) {
    var t = w.test;
    if (!t) return;
    var box = el("div", "mixtest");
    if (t.state === "running") box.appendChild(el("div", "mixnote", (t.phase === "real" ? "real test" : "checks") + " running\u2026"));
    if (t.state === "error") box.appendChild(el("div", "mixnote", "test failed: " + (t.error || "")));
    (t.checks || []).forEach(function (c) {
      box.appendChild(el("div", "mixnote mixchk is-" + c.state, (c.state === "ok" ? "\u2713 " : c.state === "fail" ? "\u2717 " : "\u2022 ") + c.label + (c.detail ? " \u2014 " + c.detail : "")));
    });
    (t.rows || []).forEach(function (r) {
      var why = [];
      if (r.alias === false) why.push("no alias in the proxy");
      if (r.listed === false) why.push("not in your key's list");
      if (r.blocked) why.push("blocked: " + r.blocked);
      if (r.real) why.push("real: " + r.real.state + (r.real.detail ? " (" + r.real.detail + ")" : ""));
      if (why.length) box.appendChild(el("div", "mixnote", r.id + " \u2014 " + why.join("; ")));
    });
    var est = t.estimate;
    if (t.state === "done" && t.phase === "checks" && est && (est.rows || []).length) {
      var n = est.rows.length, b = button("Run real test on " + n + " model" + (n === 1 ? "" : "s") + " \u2014 est. " + fmtUsd(est.total_usd)), s = el("span", "mixnote");
      b.addEventListener("click", function () { sub.run(b, s, { action: "test", path: w.path, real: true }, function () { return "running\u2026"; }); });
      box.appendChild(b); box.appendChild(s);
      if ((est.unpriced || []).length) box.appendChild(el("div", "mixnote", "price unknown for " + est.unpriced.join(", ")));
      (est.skipped || []).forEach(function (k) { box.appendChild(el("div", "mixnote", k.id + " \u2014 " + k.reason)); });
    }
    card.appendChild(box);
  }
  // The server's background-parity snippet is shell lines plus one trailing
  // instruction ("change the last line from ... to ..."). The shell belongs in a
  // scrollable code box; the instruction belongs beside it as its own step. The
  // Copy button still copies the server's whole string byte-for-byte.
  function splitBgSnippet(text) {
    var marker = "\n\nand change the last line from `";
    var at = text.indexOf(marker);
    if (at < 0) return null;
    var m = /^([\s\S]*?)` to `([\s\S]*?)`\.\s*$/.exec(text.slice(at + marker.length));
    if (!m) return null;
    return { code: text.slice(0, at), from: m[1], to: m[2] };
  }

  function copySnippet(text, btn) {
    function done() {
      if (btn.classList && btn.classList.add) btn.classList.add("ok");
      var label = btn.querySelector ? btn.querySelector(".ui-btn__label") : null;
      if (label) {
        var old = label.textContent;
        label.textContent = "Copied";
        setTimeout(function () { label.textContent = old; if (btn.classList && btn.classList.remove) btn.classList.remove("ok"); }, 1200);
      }
    }
    if (typeof copyText === "function") { copyText(text, done); return; }
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      }
    } catch (e) {}
  }

  function snippetCopyButton(text) {
    var b;
    if (typeof window !== "undefined" && window.UI && typeof window.UI.button === "function") {
      b = window.UI.button("Copy", { kind: "ghost", size: "sm", icon: "copy", class: "mixbg-copy" });
    } else {
      b = el("button", "mixbg-copy", "Copy");
      b.type = "button";
    }
    b.addEventListener("click", function () { copySnippet(text, b); });
    return b;
  }

  function bgParityBlock(w) {
    var full = String(w.bg_parity_snippet || "");
    var parts = splitBgSnippet(full);
    var wrap = el("div", "mixbg");
    wrap.appendChild(el("div", "mixbg-title", "Make " + w.name + " work in the background"));
    wrap.appendChild(el("div", "mixnote", "Background sessions work when Bob launches " + w.name + ". To make a hand-typed " + w.name + " work in the background too, add these lines after its ANTHROPIC_CUSTOM_HEADERS export. Bob never edits your wrapper."));
    var det = el("details", "mixbg-details");
    det.appendChild(el("summary", "mixbg-summary", "Show the lines to add"));
    var body = el("div", "mixbg-body");
    var head = el("div", "mixbg-head");
    head.appendChild(el("span", "mixbg-head-label", "Lines to add"));
    head.appendChild(snippetCopyButton(full));
    body.appendChild(head);
    var box = el("div", "mixbg-code"), pre = el("pre", "mixbg-pre");
    pre.appendChild(el("code", "", parts ? parts.code : full));
    box.appendChild(pre);
    body.appendChild(box);
    if (parts) {
      var step = el("div", "mixbg-step");
      step.appendChild(el("span", null, "Then change the last line from "));
      step.appendChild(el("code", "mixbg-inline", parts.from));
      step.appendChild(el("span", null, " to "));
      step.appendChild(el("code", "mixbg-inline", parts.to));
      step.appendChild(el("span", null, "."));
      body.appendChild(step);
    }
    det.appendChild(body);
    wrap.appendChild(det);
    return wrap;
  }

  function wrappers(d, repaint, rescan) {
    var wrap = el("div", "mixactions mixwrappers"), r = runner(wrap, repaint);
    function note(t) { var n = el("div", "mixnote", t); wrap.appendChild(n); return n; }
    var list = (d.wrappers || []).filter(function (w) { return w.kind !== "plain"; });
    if (!list.length) note("No wrappers found" + (d.scanning ? " yet; the scan is still running." : "."));
    list.forEach(function (w) {
      var status = w.missing ? "missing (" + (w.recreatable === "auto" ? "Bob-made, recreates without a prompt" : "your own wrapper, needs your confirm") + ")" : w.proxy_in_pane ? "proxy runs inside the terminal pane" : "installed";
      var card = el("div", "mixwrapper");
      var head = el("div", "mixrow");
      head.appendChild(el("span", "mixrole", w.name));
      head.appendChild(el("span", "mixnote", w.kind + " · " + status + (w.live_sessions > 0 ? " · " + w.live_sessions + " live session(s)" : "")));
      card.appendChild(head);
      card.appendChild(el("div", "mixnote mixpath", w.path));
      if (w.bg_parity === "tracker" && w.bg_parity_snippet) {
        card.appendChild(bgParityBlock(w));
      }
      wrap.appendChild(card);
      var sub = runner(card, repaint);
      var px = w.proxy;
      if (px && px.stale_key) card.appendChild(el("div", "mixnote", "This proxy started before the key changed, so it still has the old key. Restart proxy loads the new one."));
      if (px && px.aliases_pending) card.appendChild(el("div", "mixnote", "Its aliases changed after the proxy started. Restart proxy loads them."));
      var job = (px && px.restart) || {}, moving = job.state === "restarting";
      if (job.state) card.appendChild(el("div", "mixnote", (job.start && moving ? "starting proxy\u2026" : (job.start ? "proxy start: " : "proxy restart: ") + job.state) + (job.detail ? " \u2014 " + job.detail : "")));
      if (w.auto_sync && w.auto_sync.state === "error") card.appendChild(el("div", "mixnote", "automatic alias sync did not run: " + (w.auto_sync.error || "")));
      if (w.upgradable) {
        sub.line(null, "Upgrade", function (b, s) { sub.run(b, s, { action: "upgrade", path: w.path }, function (j) { return "upgraded" + (j.sync && j.sync.error ? " (alias sync: " + j.sync.error + ")" : ""); }); });
        card.appendChild(el("div", "mixnote", "Rewrites this Bob-made wrapper to the current template (a .ai-tracker.bak copy is kept; its config, hooks and master key are untouched)."));
      }
      if (px && px.running) {
        sub.line(null, "Restart proxy", function (b, s) {
          var live = px.live || [];
          if (live.length || w.live_sessions > 0) {
            var ok = false;
            try { ok = window.confirm("Restarting " + w.name + "'s proxy cuts " + (live.length || w.live_sessions) + " live Bob pane(s)" + (live.length ? " (" + live.map(function (x) { return x.title || x.id; }).join(", ") + ")" : "") + " off it for a few seconds. Continue?"); } catch (e) {}
            if (!ok) return;
          }
          sub.run(b, s, { action: "restart_proxy", path: w.path, confirm: true }, function () { return "restarting\u2026"; });
        });
      }
      if (px && !px.running) {
        sub.line(null, "Start proxy", function (b, s) { sub.run(b, s, { action: "start_proxy", path: w.path }, function () { return "starting\u2026"; }); }, moving);
      }
      if (w.kind === "mix" || w.kind === "or-lib") {
        sub.line(null, "Test", function (b, s) { sub.run(b, s, { action: "test", path: w.path }, function () { return "running checks\u2026"; }); });
        testBlock(card, w, sub);
      }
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
    var crow = el("div", "mixrow"), inp = el("input", "ui-input"), cb = button("Create wrapper"), cs = el("span", "mixnote");
    inp.placeholder = "name, e.g. claude-mine"; inp.autocomplete = "off"; inp.setAttribute("aria-label", "New wrapper name");
    crow.appendChild(el("span", "mixrole", "New wrapper")); crow.appendChild(inp); crow.appendChild(cb); crow.appendChild(cs);
    cb.disabled = d.create_ready === false;
    cb.addEventListener("click", function () { r.run(cb, cs, { action: "create", name: inp.value.trim() }); });
    wrap.appendChild(crow);
    if (d.create_ready === false) note("Create needs your OpenRouter key saved in Config \u2192 Server: a created wrapper reads it from there.");
    pollBusy(wrap, d, repaint);
    var rrow = el("div", "mixrow"), rb = button("Rescan"), rs = el("span", "mixnote");
    rrow.appendChild(rb); rrow.appendChild(rs);
    rb.addEventListener("click", function () { rb.disabled = true; rs.textContent = "scanning…"; rescan(); });
    wrap.appendChild(rrow);
    return wrap;
  }

  // 3b. read-only catalog: per wrapper, the ids the server says it can serve.
  function catalog(d, onChanged) {
    var box = el("div", "mixactions");
    // What an older version changed by itself (server text). Read-only: the one button only forgets the list.
    var past = d.legacy_changes || [];
    if (past.length) {
      var banner = el("div", "mixactions mixupgrades");
      banner.appendChild(el("div", "mixnote", "Model changes an earlier version of Bob made by itself:"));
      past.forEach(function (i) { banner.appendChild(el("div", "mixnote", i.text)); });
      var dis = button("Dismiss all", function () {
        dis.disabled = true;
        postUpgrade({ action: "dismiss" }, function (ok) { if (ok && onChanged) onChanged(); else dis.disabled = false; });
      });
      banner.appendChild(dis);
      box.appendChild(banner);
    }
    var wrap = el("details", "mixactions mixcatalog");
    wrap.appendChild(el("summary", null, "Show catalog"));
    var list = (d.wrappers || []).filter(function (w) { return !w.missing; });
    if (!list.length) wrap.appendChild(el("div", "mixnote", "No catalog."));
    list.forEach(function (w) {
      var ids = w.servable || [], row = el("div", "mixrow");
      row.appendChild(el("span", "mixrole", w.name));
      row.appendChild(el("span", "mixnote", ids.length ? ids.join(", ") : "none"));
      wrap.appendChild(row);
      (w.blocked || []).forEach(function (b) { wrap.appendChild(el("div", "mixnote", b.id + " \u2014 blocked: " + b.reason)); });
    });
    box.appendChild(wrap);
    return box;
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

  // 5. OpenRouter model listing (GET /api/models/openrouter). Tiers, labels, prices, sort and `id_ok` are the server's;
  // this only renders them. ctx = {catalog, roles, roleDefaults, modelsText(), setModels(text, cb), setRole(role, id, cb),
  // isOpen(), repaint()}. Add/Remove/Set role save through ctx (the existing POST /api/config path).
  function fmtN(n) { return n == null ? "?" : n >= 1e6 ? +(n / 1e6).toFixed(2) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n); }
  function fmtP(x) { return x == null ? "?" : "$" + x.toFixed(2); }
  var orBusy = false, orTimer = null;     // one save in flight (F2); one poll timer across repaints (F6)
  function orListing(d, ctx) {
    var wrap = el("div", "mixactions mixorlist"), top = el("div", "mixrow"), status = el("span", "mixnote");
    var filt = el("input"), listBox = el("div", "mixorgroups");
    filt.placeholder = "filter by id or name"; filt.autocomplete = "off";
    top.appendChild(filt); top.appendChild(status);
    wrap.appendChild(top); wrap.appendChild(listBox);
    var data = null, tries = 0, gaveUp = false;
    clearTimeout(orTimer);
    var servable = {};
    (d.wrappers || []).forEach(function (w) { (w.servable || []).forEach(function (m) { servable[m] = 1; }); });
    function lines(t) { return String(t || "").split("\n").map(function (x) { return x.trim(); }).filter(Boolean); }
    function userIds() { return lines(ctx.modelsText && ctx.modelsText()); }
    function cfgUnknown() { return !ctx.modelsText || ctx.modelsText() === null; }   // never write MIX_MODELS from an unknown base (F1)
    function inCatalog(id) { return (ctx.catalog || []).some(function (c) { return c.id === id; }); }
    function note(t) { listBox.appendChild(el("div", "mixnote", t)); }
    function fetchIt(fresh) {
      clearTimeout(orTimer); gaveUp = false;
      fetch("/api/models/openrouter" + (fresh ? "?fresh=1" : "")).then(function (r) { return r.json().then(function (j) { return r.ok ? j : { state: "error", error: j.error || "unavailable" }; }); })
        .catch(function () { return { state: "error", error: "couldn't reach the server" }; })
        .then(function (j) {
          data = j; paint();
          if (j.refreshing && ctx.isOpen && ctx.isOpen() && wrap.isConnected) {
            if (!streamOpen()) {   // stream open: one fetch, then a pushed models change repaints; the poll stays for a closed stream
              if (tries < 30) { tries++; orTimer = setTimeout(function () { if (wrap.isConnected && ctx.isOpen()) fetchIt(false); }, 2000); }
              else { gaveUp = true; paint(); }
            }
          }
        });
    }
    function save(btn, st, fn, id) {
      if (orBusy) return;
      orBusy = true; wrap.classList.add("is-busy"); btn.disabled = true; st.textContent = "saving…";
      fn(function (ok, resp) {
        orBusy = false; wrap.classList.remove("is-busy"); btn.disabled = false;
        if (ok) { st.textContent = id && !servable[id] ? "saved — press Sync models on the wrapper (Config → Models → Wrappers) to serve it" : "saved"; if (ctx.repaint) ctx.repaint(); }
        else st.textContent = (resp && resp.error) || "failed";
      });
    }
    function modelRow(m, tier, metrics) {
      var row = el("div", "mixorrow"), head = el("div", "mixrow");
      head.appendChild(el("code", "mixorid", m.id));
      if (m.name && m.name !== m.id) head.appendChild(el("span", "mixnote", m.name));
      if (m.free) head.appendChild(chip("free"));
      var bl = (ctx.catalog || []).filter(function (c) { return c.id === m.id && c.blocked; })[0];
      if (bl) head.appendChild(chip("blocked: " + bl.blocked_reason));
      if (m.basis) head.appendChild(chip(m.basis));
      row.appendChild(head);
      row.appendChild(el("div", "mixnote", "ctx " + fmtN(m.context) + " · out " + fmtN(m.max_output) + " · " + fmtP(m.in_per_m) + " / " + fmtP(m.out_per_m) + " per M" + (metrics || []).map(function (x) { return m[x.key] != null ? " · " + x.label + " " + m[x.key] : ""; }).join("") + ((m.params || []).length ? " · " + m.params.join(" ") : "")));
      if (m.id_ok) {
        var act = el("div", "mixrow"), st = el("span", "mixnote");
        var mine = userIds().indexOf(m.id) >= 0, unk = cfgUnknown();
        if (unk) {
          var nb = el("button", "mini", "Add to catalog"); nb.disabled = true;
          act.appendChild(nb); act.appendChild(el("span", "mixnote", "settings not loaded — reopen Config"));
        } else if (mine) {
          var rm = el("button", "mini", "Remove");
          rm.addEventListener("click", function () { save(rm, st, function (cb) { ctx.setModels(userIds().filter(function (x) { return x !== m.id; }).join("\n"), cb); }); });
          act.appendChild(rm);
        } else if (inCatalog(m.id)) {
          act.appendChild(el("span", "mixnote", "in catalog"));
        } else {
          var add = el("button", "mini", "Add to catalog");
          add.addEventListener("click", function () { save(add, st, function (cb) { ctx.setModels(userIds().concat([m.id]).join("\n"), cb); }, m.id); });
          act.appendChild(add);
        }
        var sel = el("select");
        (ctx.roles || []).forEach(function (r) { sel.appendChild(opt(r.id, r.label || r.id)); });
        var held = Object.keys(ctx.roleDefaults || {}).filter(function (k) { return ctx.roleDefaults[k] === m.id; })[0];
        sel.value = held || (tier && tier.role) || sel.value;
        var sb = el("button", "mini", "Set role");
        sb.addEventListener("click", function () {
          var role = sel.value;
          save(sb, st, function (cb) { ctx.setRole(role, m.id, cb); }, m.id);
        });
        act.appendChild(sel); act.appendChild(sb); act.appendChild(st);
        var picked = userIds().indexOf(m.id) >= 0 || Object.keys(ctx.roleDefaults || {}).some(function (k) { return ctx.roleDefaults[k] === m.id; });
        if (picked && !servable[m.id]) act.appendChild(el("span", "mixnote", "not served yet — press Sync models on the wrapper"));
        row.appendChild(act);
      } else row.appendChild(el("div", "mixnote", "id not usable as a catalog id"));
      return row;
    }
    function paint() {
      listBox.textContent = "";
      var j = data || {};
      status.textContent = gaveUp ? "still loading — press Sync models to retry" : j.refreshing ? "loading…" : "";
      if (!data || j.state === "loading") { note("loading…"); return; }
      if (j.state === "not_set") { note("Save an OpenRouter key in Config → Server first"); return; }
      if (j.state === "rejected" || j.state === "error") {
        note((j.error || "failed") + (j.retry_in ? " — retry in " + j.retry_in + "s" : ""));
        if (!(j.models || []).length) return;
      }
      if (j.stale) note("showing the last listing" + (j.error ? " — " + j.error : ""));
      note((j.host || "") + (j.total != null ? " · " + j.total + " models" : "") + (j.skipped ? " · " + j.skipped + " skipped" : "") + (j.truncated ? " · truncated" : ""));
      if (j.tiering) note(j.tiering);
      if (j.scores && j.scores.label) note(j.scores.label);
      var q = filt.value.trim().toLowerCase(), any = false;
      (j.tiers || []).forEach(function (t) {
        var ms = (j.models || []).filter(function (m) { return (m.tier || "unclassified") === t.id && (!q || (m.id + " " + (m.name || "")).toLowerCase().indexOf(q) >= 0); });
        if (!ms.length) return;
        any = true;
        var g = el("details", "mixorgroup"); g.open = true;
        var summary = el("summary", null, t.label + " (" + ms.length + ")");
        g.appendChild(summary);
        if (t.rule) g.appendChild(hint(t.rule));
        ms.forEach(function (m) { g.appendChild(modelRow(m, t, j.metrics)); });
        listBox.appendChild(g);
      });
      if (!any) note(q ? "No model matches the filter." : "No models.");
    }
    filt.addEventListener("input", paint);
    paint();
    fetchIt(false);
    _onModels.push({ host: wrap, fn: function () { if (wrap.isConnected !== false && ctx.isOpen && ctx.isOpen()) fetchIt(false); } });
    return wrap;
  }

  // ---- per-subscription model catalog (P0): one group per source. The OpenRouter group IS the existing
  // `orListing` panel (its tiers, metrics, Add-to-catalog and Set-role), so there is one row renderer, not two;
  // Claude and Auggie are read-only rows (the catalog you already subscribe to / the one model Auggie keeps).
  function sourceListing(d, ctx) {
    var wrap = el("div", "mixactions mixorlist"), top = el("div", "mixrow");
    var rb = el("button", "mini", "Sync models"), status = el("span", "mixnote"), listBox = el("div", "mixorgroups");
    top.appendChild(rb); top.appendChild(status);
    wrap.appendChild(top); wrap.appendChild(listBox);
    var data = null;
    function note(t) { listBox.appendChild(el("div", "mixnote", t)); }
    function infoRow(m) {
      var row = el("div", "mixorrow"), head = el("div", "mixrow");
      head.appendChild(el("code", "mixorid", m.id));
      if (m.name && m.name !== m.id) head.appendChild(el("span", "mixnote", m.name));
      head.appendChild(chip(m.source));
      row.appendChild(head);
      return row;
    }
    function paint() {
      listBox.textContent = "";
      var j = data || {};
      if (j.error) { note(j.error); return; }
      var srcs = (j.sources || []).filter(function (s) { return s.name !== "openrouter"; });
      srcs.forEach(function (s) {
        var st = (s && s.listing) || {};
        var sub = s.label + (st.state && st.state !== "ok" ? " \u2014 " + st.state : "") +
                  (st.label ? " \u00b7 " + st.label : "");
        var g = el("details", "mixorgroup"); g.open = true;
        g.appendChild(el("summary", null, sub));
        if (st.error) g.appendChild(el("div", "mixnote", st.error));
        if (st.note) g.appendChild(el("div", "mixnote", st.note));
        (st.rows || []).forEach(function (m) { g.appendChild(infoRow(m)); });
        listBox.appendChild(g);
      });
      // The OpenRouter group is the full panel (tiers, warm-up, Add to catalog, Set role), appended last.
      listBox.appendChild(orListing(d, ctx));
    }
    function fetchData(fresh) {                // read-only refresh of every source (never syncs aliases)
      fetch("/api/models/sources" + (fresh ? "?fresh=1" : "")).then(function (r) { return r.json().then(function (j) { return r.ok ? j : { error: j.error || "unavailable" }; }); })
        .catch(function () { return { error: "couldn't reach the server" }; })
        .then(function (j) { data = j; paint(); });
    }
    function syncAll() {
      rb.disabled = true; status.textContent = "syncing\u2026";
      fetch("/api/models/wrapper", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "sync_all" }) })
        .then(function (r) { return r.json().then(function (j) { return r.ok ? j : { error: (j && j.error) || "unavailable" }; }); })
        .catch(function () { return { error: "couldn't reach the server" }; })
        .then(function (j) { data = j; status.textContent = ""; rb.disabled = false; paint(); });
    }
    rb.addEventListener("click", syncAll);
    _onModels.push({ host: wrap, fn: function () { if (wrap.isConnected !== false && ctx.isOpen && ctx.isOpen()) fetchData(false); } });
    fetchData(false);
    return wrap;
  }

  // ---- Dismiss all for the past-changes list: POST /api/models/upgrades (this machine, local), never /api/config.
  function postUpgrade(body, cb) {
    fetch("/api/models/upgrades", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { cb(r.ok, j); }); })
      .catch(function () { cb(false, { error: "couldn't reach the server" }); });
  }

  // ---- default-wrapper replacement flow. conf = the server's role_conflicts[path]: [{role, id, reason, choices}].
  // Nothing is replaced silently: the user picks (or leaves a role on the wrapper's own default), Cancel posts nothing.
  // What the server says happens to a saved default: with a fallback a launch still runs, on that model, for that run.
  function conflictText(c) {
    var id = c.id_label || c.id;
    if (!c.fallback) return "can't run " + id + " (" + c.reason + ")";
    return id + " is " + (c.state === "removed" ? "removed from your key" : c.reason) + "; launches use " + c.fallback + " for that run";
  }
  function askReplacements(conf, wname, cb) {
    var box = el("div"), sels = {}, picks = null, layer = null, ov = null;
    box.appendChild(el("div", "mixnote", conf.some(function (c) { return c.fallback; }) ?
      "Replace these saved defaults for " + wname + "? Cancel keeps them." : wname + " can't run these defaults. Pick a replacement for each:"));
    conf.forEach(function (c) {
      var row = el("label", "mixrow"), sl = picker();
      row.appendChild(el("span", "mixrole", (c.label || c.role) + ": " + conflictText(c)));
      sl.appendChild(opt("", "leave on the wrapper's own default"));
      (c.choices || []).forEach(function (m, idx) { sl.appendChild(opt(m, (c.choices_labels || [])[idx] || m)); });
      sels[c.role] = sl; row.appendChild(sl); box.appendChild(row);
    });
    function close() { if (layer) { layer.close(); return; } if (ov.parentNode) ov.parentNode.removeChild(ov); cb(picks); }
    var sv = button("Save", function () { picks = {}; Object.keys(sels).forEach(function (k) { picks[k] = sels[k].value; }); close(); }, "solid");
    var cn = button("Cancel", function () { close(); }, "ghost");
    if (window.UI && window.UI.modals) {          // the shared stack: Escape, a click outside and Cancel all answer null
      layer = window.UI.modals.open({ title: "Replace saved defaults", body: box, actions: [cn, sv], onClose: function () { cb(picks); } });
      if (layer.el.setAttribute) layer.el.setAttribute("aria-label", "Replace saved defaults");
      if (conf.length) sels[conf[0].role].focus();
      return layer.el;
    }
    ov = el("div", "mixdlg"); box.className = "mixdlgbox";
    box.appendChild(sv); box.appendChild(cn); ov.appendChild(box);
    document.body.appendChild(ov);
    return ov;
  }
  // ---- role saves. MIX_ROLES is one text holding every role, so a save edits only the named lines of the text the
  // page was served (blank roles and ids this page can't show stay) and sends that text as `expect`.
  function patchRoles(raw, changes) {
    var done = {}, out = [];
    function line(k) { if (changes[k] && !done[k]) out.push(k + "=" + changes[k]); done[k] = 1; }
    String(raw || "").split("\n").forEach(function (l) {
      var k = l.split("=")[0].trim();
      if (Object.prototype.hasOwnProperty.call(changes, k)) line(k); else out.push(l);
    });
    while (out.length && !out[out.length - 1].trim()) out.pop();
    Object.keys(changes).forEach(function (k) { if (!done[k]) line(k); });
    return out.join("\n");
  }
  function parseRoles(text) {
    var out = {};
    String(text || "").split("\n").forEach(function (l) {
      var i = l.indexOf("="), k = l.slice(0, i).trim(), v = l.slice(i + 1).trim();
      if (i > 0 && v) out[k] = v;
    });
    return out;
  }
  var ROLES_CHANGED = "These roles changed in another tab. Check and save again.";
  var heldRoles = null;                 // the change a conflict refused: kept selected until a save succeeds
  function pendingRoles() { return heldRoles; }
  function saveRoles(d, changes, post, done) {
    var def = d.defaults || (d.defaults = {}), raw = def.roles_raw || "", next = patchRoles(raw, changes);
    post("MIX_ROLES", next, function (ok, resp) {
      if (ok) {
        heldRoles = null;
        def.roles_raw = resp && typeof resp.value === "string" ? resp.value : next;
        def.roles = parseRoles(def.roles_raw);
      } else if (resp && resp.error === "changed") {
        heldRoles = Object.assign({}, changes);
        if (typeof resp.current === "string") { def.roles_raw = resp.current; def.roles = parseRoles(resp.current); }
        resp = { error: ROLES_CHANGED, conflict: true };
      }
      done(ok, resp);
    }, raw);
  }
  // MIX_WRAPPER first, then the picked roles; post(key, value, cb(ok, resp), expect) is the config write.
  function saveWrapperAndRoles(d, path, picks, post, done) {
    post("MIX_WRAPPER", path, function (ok, resp) {
      if (!ok) { done(false, resp); return; }
      saveRoles(d, picks || {}, post, done);
    });
  }
  // ---- one-run fallback notices. The server picks the fallback and the reason; this only shows them. Nothing saved
  // changes unless "Use this from now on" is pressed, which saves where the pick lives (`saved_in`).
  function postExpect(key, value, cb, expect) {
    fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: key, value: value, expect: expect }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { cb(r.ok, j); }); })
      .catch(function () { cb(false, { error: "couldn't reach the server" }); });
  }
  var PICK_MOVED = "That pick has changed since. Start again to check it.";
  function useFromNowOn(n, sid, done) {
    if (n.saved_in === "bob") {                     // Bob's saved picks: that one role, compare-and-set
      load(function (d) {
        if (!d || d.error) { done((d && d.error) || "failed"); return; }
        if (parseRoles((d.defaults || {}).roles_raw)[n.role] !== n.picked) { done(PICK_MOVED); return; }
        var ch = {}; ch[n.role] = n.used;
        saveRoles(d, ch, postExpect, function (ok, r) { done(ok ? "Saved." : (r && r.error) || "failed", ok); });
      }, true);
      return;
    }
    fetch("/api/session/wrapper?id=" + encodeURIComponent(sid)).then(function (r) { return r.json(); }).then(function (data) {
      var rec = data && data.record;
      if (!rec || rec.wrapper !== n.wrapper || (rec.roles || {})[n.role] !== n.picked) { done(PICK_MOVED); return; }
      var roles = Object.assign({}, rec.roles); roles[n.role] = n.used;
      return fetch("/api/session/models", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: sid, wrapper: n.wrapper, roles: roles }) }).then(function (r) {
          return r.json().catch(function () { return {}; }).then(function (j) { done(r.ok ? "Saved." : (j.error || "failed"), r.ok); });
        });
    }).catch(function () { done("couldn't reach the server"); });
  }
  // One grouped block for a launch or a job: a line per distinct fallback. `onEmpty` (launch notices) gives every line
  // its own Dismiss and is called once the last line is gone.
  function noticeBlock(list, sid, onEmpty) {
    var box = el("div", "mixnotices"), seen = {};
    (list || []).forEach(function (n) {
      var s = n.sid || sid || "", key = [n.wrapper, n.role, n.picked, n.used, n.saved_in, n.saved_in === "session" ? s : ""].join("|");
      if (seen[key]) return;
      seen[key] = 1;
      var text = n.label + ": " + n.picked + " \u2014 " + n.reason + "." + (n.used ? " Using " + n.used + " for this run only." : "");
      var status = el("span", "mixnote"), acts = [];
      if (n.used && (n.saved_in === "bob" || (n.saved_in === "session" && s))) {
        var b = button("Use this from now on", function () {
          b.disabled = true;
          useFromNowOn(n, s, function (msg, ok) { status.textContent = msg; if (!ok) b.disabled = false; });
        });
        acts = [b, status];
      } else if (n.used && n.saved_in === "wrapper") {
        acts = [el("span", "mixnote", "Saved in the wrapper\u2019s own file: " + n.picked + ".")];
      }
      var line;
      if (onEmpty) acts.push(button("Dismiss", function () { box.removeChild(line); if (!box.children.length) onEmpty(); }));
      if (window.UI && typeof window.UI.banner === "function") line = window.UI.banner({ kind: "warn", class: "mixnotice", text: text, actions: acts });
      else { line = el("div", "mixrow"); line.appendChild(el("span", "mixnote", text)); acts.forEach(function (a) { line.appendChild(a); }); }
      box.appendChild(line);
    });
    return box;
  }
  var shownNotices = null;        // the block on screen: the same answer handled twice shows once
  function launchNotices(body, sid) {
    var list = body && body.notices;
    if (!list || !list.length) return null;
    var key = JSON.stringify([body.tty || "", body.session || sid || "", list]);
    if (shownNotices && shownNotices.key === key) return shownNotices.box;
    var box = noticeBlock(list, body.session || sid, function () { shownNotices = null; if (box.parentNode) box.parentNode.removeChild(box); });
    box.setAttribute("role", "status");
    ((document.getElementById && document.getElementById("toasts")) || document.body).appendChild(box);
    shownNotices = { key: key, box: box };
    return box;
  }

  // A notice with a Fix button when the CURRENT default wrapper holds a role it can't serve; null when it is fine.
  function fixNotice(d, post, done) {
    var cur = d.defaults && d.defaults.wrapper, conf = cur && d.role_conflicts && d.role_conflicts[cur];
    if (!conf || !conf.length) return null;
    var row = el("div", "mixrow"), b = button("Fix");
    row.appendChild(el("span", "mixnote", "Default wrapper, saved roles: " + conf.map(function (c) { return (c.label || c.role) + ": " + conflictText(c) + "."; }).join(" ")));
    row.appendChild(b);
    b.addEventListener("click", function () {
      askReplacements(conf, byPath(d, cur) ? byPath(d, cur).name : "the default wrapper", function (picks) {
        if (picks) saveRoles(d, picks, post, done);
      });
    });
    return row;
  }

  // Role-defaults select options [value, label, disabled?], scoped to the selected wrapper when one is chosen: servable
  // ids, blocked ids (disabled, with the server's reason), and a current default no wrapper serves yet. Every option
  // carries its tier label and, from the rollup, its state — unroutable or removed ids are offered disabled.
  function roleDefaultOptions(d, role, wPath) {
    var all = {}, mapped = {}, mark = (d.labels || {}).mapped;
    var w = wPath ? byPath(d, wPath) : null;
    var health = (w && w.health) || {};                 // that wrapper's own verdicts, never another's
    (d.wrappers || []).forEach(function (x) {
      if (w && x.path !== w.path) return;
      ((x.servable_by_role || {})[role.id] || []).forEach(function (m) { all[m] = 1; });
      (((x.pinned || {})[role.id]) || []).forEach(function (m) { mapped[m] = 1; });
    });
    var cur = ((d.defaults && d.defaults.roles) || {})[role.id];
    var mk = function (m) {
      var h = health[m] || {};
      var tag = (w && (w.servable_tier || {})[m]) || h.tier;
      var label = m;
      if (tag && d.tier_labels && d.tier_labels[tag]) label += " \u2014 " + d.tier_labels[tag];
      if (mapped[m] && mark) label += " \u2014 " + mark;
      if (h.state === 'unroutable') return [m, label + " \u2014 unroutable", true];
      if (h.state === 'removed') return [m, label + " \u2014 removed from key", true];
      return [m, label];
    };
    var ids = Object.keys(all).map(mk);
    var blkr = (w ? (w.blocked_by_role || {})[role.id] : (d.blocked_by_role || {})[role.id]) || [];
    blkr.forEach(function (b) { ids.push([b.id, b.id + " \u2014 blocked: " + b.reason, true]); });
    if (cur && !all[cur] && !ids.some(function (o) { return o[0] === cur; })) {
      ids.push([cur, cur + " (not served yet \u2014 wrapper's Sync models)"]);
    }
    return ids;
  }

  // Only an on-screen detail heading can attest to the path the user saw.
  function shownHeadChip(sid) {
    var chips = document.querySelectorAll ? document.querySelectorAll('.wrapchip[data-wrap-head="1"]') : [];
    for (var i = 0; i < chips.length; i++) {
      var chip = chips[i];
      if (!chip.hidden && chip.offsetParent !== null && chip.dataset && chip.dataset.sessionId === sid) return chip;
    }
    return null;
  }

  // Resuming an exact wrapper whose own model is off the key: ask first, name the stand-in the server picked for this
  // run. Resolves "resume", "models" (open the resume dialog on its Models section) or null (Escape, close: start nothing).
  function confirmStandIn(data) {
    return new Promise(function (resolve) {
      var answer = null, fb = data.default_fallbacks || {}, lines = {}, none = false, body = el('div');
      Object.keys(Object.assign({}, data.default_blocked, fb)).forEach(function (role) {
        var f = fb[role], t, off = !f || !f.from ? "" : f.why ? "Your saved model " + f.from + " can't run now (" + f.why + ")" : f.from + " is not on your OpenRouter key";
        if (!f || !f.from) t = "A model this wrapper uses by default is not on your OpenRouter key. Bob uses a stand-in for this run if it has one.";
        else if (!f.to) { none = true; t = off + ", and Bob has no stand-in for it."; }
        else t = off + ". " + f.to + " will be used for this run" + (f.tier_unknown ? " (its tier is unknown)." : ".");
        if (!lines[t]) { lines[t] = 1; body.appendChild(el('p', 'mixconfirm', t)); }
      });
      if (!none) body.appendChild(el('p', 'mixnote', 'Your saved models stay as they are.'));
      function pick(v) { return function () { answer = v; layer.close(); }; }
      var models = button('Select models', pick('models')), go = none ? null : button('Just resume', pick('resume'), 'solid');
      var title = none ? 'This session needs another model' : 'Resume with another model?';
      var layer = window.UI.modals.open({ title: title, size: 'sm', body: body, actions: [button('Cancel', pick(null), 'ghost'), models, go],
                                          onClose: function () { resolve(answer); } });
      if (layer.el && layer.el.setAttribute) layer.el.setAttribute('aria-label', title);
      (go || models).focus();
    });
  }

  function resumeChoice(sid, force, rechecked) {
    var ctl = rechecked ? null : resumeControl();   // captured before the first await: the control the user activated
    return fetch('/api/session/wrapper?id=' + encodeURIComponent(sid)).then(function (r) {
      if (!r.ok) return null;
      return r.json();
    }).catch(function () { return null; }).then(function (data) {
      var w = data && data.wrapper;
      var chip = shownHeadChip(sid);
      if (chip && chip.dataset.silentGateway === '1') {
        return { resume_gateway_path: chip.dataset.wrapperPath };
      }
      if (!w) return undefined;
      if (w.kind === 'mix') fireProxyCheck(w.path);
      if (data.silent_gateway) return { resume_gateway_path: w.path };
      var shown = chip ? chip.dataset.wrapperPath : '';
      if (shown && shown !== w.path) force = true;
      var blocked = data.default_blocked && Object.keys(data.default_blocked).length > 0;
      if (!force && w.confidence === 'exact' && !w.error && !blocked) {
        if (data.defaults_pending && !rechecked) {
          setBusy(ctl, true);
          return warmListing({openrouter: {enabled: true, known: false}}, function () { return true; })
            .then(function (ok) {
              setBusy(ctl, false);                    // restored before it proceeds or opens the dialog
              return ok ? resumeChoice(sid, force, true) : w.path;   // fail-open = launch parity
            });
        }
        return w.path;
      }
      if (!force && w.confidence === 'exact' && !w.error && window.UI && window.UI.modals) {     // only `blocked` is left
        return confirmStandIn(data).then(function (a) { return a === 'resume' ? w.path : a === 'models' ? resumeDialog(true) : null; });
      }
      return resumeDialog(blocked && !!data.models_kind);

      function resumeDialog(modelsFirst) { return new Promise(function (resolve) {
        var previous = document.activeElement, backdrop = el('div', 'mixresume-backdrop');
        var dialog = el('div', 'mixresume'); dialog.setAttribute('role', 'dialog'); dialog.setAttribute('aria-modal', 'true');
        dialog.setAttribute('aria-label', 'Resume on which wrapper?');
        dialog.appendChild(el('h3', null, 'Resume on which wrapper?'));
        dialog.appendChild(el('p', 'mixnote', w.note || ''));
        if (w.error) dialog.appendChild(el('p', 'mixresume-error', w.error));
        var select = picker('Wrapper'); select.id = 'mixresumewrap';
        var placeholder = opt('', '— pick a wrapper —'); placeholder.disabled = true; select.appendChild(placeholder);
        (data.choices || []).forEach(function (c) {
          var suffix = c.path === w.path && w.confidence !== 'exact' ? ' — ' + w.confidence : '';
          select.appendChild(opt(c.path, (c.label || c.name) + suffix));
        });
        select.value = w.path || ''; dialog.appendChild(select);
        var sec = el('details', 'mixsec mixresume-models');
        sec.appendChild(el('summary', null, 'Models'));
        var mbody = el('div', 'mixbody'), mrows = el('div', 'mixroles');
        mbody.appendChild(mrows); sec.appendChild(mbody); dialog.appendChild(sec);
        var err = el('p', 'mixresume-error'), saved = el('p', 'mixnote');
        err.hidden = saved.hidden = true;
        dialog.appendChild(err); dialog.appendChild(saved);
        var mdata = null, rsel = {}, rowShown = false, wst = {warmed: false};
        function reloadModels() { load(function (d) { mdata = d; paintModels(); }, true); }
        function modelsOpen() { return sec.open && backdrop.isConnected !== false; }
        _onModels.push({ host: backdrop, fn: function () { if (backdrop.isConnected !== false && modelsOpen() && mdata) reloadModels(); } });
        function paintModels() {
          var prev = keepPicks(rsel, {});             // the user's in-progress picks, before the repaint
          mrows.textContent = '';
          rsel = {}; rowShown = false;
          err.hidden = true;
          if (!mdata || mdata.error) {
            mrows.appendChild(el('div', 'mixnote', (mdata && mdata.error) || 'loading...'));
            return;
          }
          listingNote(mrows, mdata, wst, modelsOpen, reloadModels);
          var choice = (data.choices || []).filter(function (c) { return c.path === select.value; })[0];
          if (!choice || !data.models_kind || choice.kind !== data.models_kind) {
            mrows.appendChild(el('div', 'mixnote', data.models_note || "Models can't be changed on this wrapper for this session"));
            return;
          }
          var rec = data.record;
          var preset = rec && rec.wrapper === select.value ? rec.roles : {};
          rsel = roleRows(mrows, mdata, byPath(mdata, select.value), keepPicks(prev, preset),
            { roles: preset, say: function (id, why) { return "Saved pick " + id + " can't run now: " + why + ". It stays saved unless you pick another; Bob uses a stand-in for this run if it has one."; } });
          // roleRows repaints its rows; re-append the server listing label after them (the warm already started above)
          listingNote(mrows, mdata, wst, modelsOpen, reloadModels);
          rowShown = !!byPath(mdata, select.value);
          if (data.models_note) mrows.appendChild(el('div', 'mixnote', data.models_note));
        }
        function openModels() {
          if (!sec.open) return;
          load(function (d) { mdata = d; paintModels(); });
        }
        sec.addEventListener('toggle', openModels);
        if (modelsFirst) { sec.open = true; openModels(); }
        var buttons = el('div', 'mixresume-actions');
        if (data.recreate) {
          var recreate = button('Recreate ' + (w.name || 'wrapper'));
          recreate.onclick = function () { confirmRecreate({recreate: data.recreate, error: w.error}, function () { close(); resumeChoice(sid, true).then(resolve); }); };
          buttons.appendChild(recreate);
        }
        var cancel = button('Cancel', null, 'ghost'), ok = button('Resume', null, 'solid');
        ok.disabled = !select.value;
        select.onchange = function () { ok.disabled = saving || !select.value; if (sec.open && mdata) paintModels(); };
        function close() { backdrop.remove(); document.removeEventListener('keydown', key, true); if (previous && previous.focus) previous.focus(); }
        function finish(value) { close(); resolve(value); }
        function key(e) {
          if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); finish(null); }
          if (e.key === 'Tab') {
            var items = Array.from(dialog.querySelectorAll('select, button:not([disabled])'));
            if (items.length && e.shiftKey && document.activeElement === items[0]) { e.preventDefault(); items[items.length - 1].focus(); }
            else if (items.length && !e.shiftKey && document.activeElement === items[items.length - 1]) { e.preventDefault(); items[0].focus(); }
          }
        }
        function saveThenFinish() {
          var wrapper = select.value;
          if (!sec.open || !rowShown) { finish(wrapper); return; }
          var roles = {};
          Object.keys(rsel).forEach(function (k) { if (rsel[k].value) roles[k] = rsel[k].value; });
          // A recorded pick this dialog can't offer stays recorded, and an unchanged dialog writes nothing. A role this
          // wrapper no longer lets anyone pick is left out of both: the server refuses it.
          var rec = data.record, same = !!rec && rec.wrapper === wrapper, kept = {};
          Object.keys((same && rec.roles) || {}).forEach(function (k) {
            var s = rsel[k], id = rec.roles[k];
            if (!s || s.disabled || !id) return;
            kept[k] = id;
            if (!s.value && s.mixOffered.indexOf(id) < 0) roles[k] = id;
          });
          var unchanged = Object.keys(roles).length === Object.keys(kept).length && Object.keys(kept).every(function (k) { return roles[k] === kept[k]; });
          if (unchanged && (same || (!rec && wrapper === w.path))) { finish(wrapper); return; }
          saving = true;
          ok.disabled = true;
          fetch('/api/session/models', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                        body: JSON.stringify({id: sid, wrapper: wrapper, roles: roles})})
            .then(function (r) {
              return r.json().catch(function () { return {}; }).then(function (j) { return {status: r.status, body: j}; });
            })
            .then(function (res) {
              saving = false;
              ok.disabled = false;
              if (res.status < 200 || res.status >= 300) {
                err.textContent = (res.body && res.body.error) || 'could not save the models';
                err.hidden = false;
                return;
              }
              if (res.body && res.body.live_pane) {
                saved.textContent = 'Saved. This session is open in a terminal now; the new models apply the next time it starts.';
                saved.hidden = false;
                ok.textContent = 'Continue';
                ok.onclick = function () { finish(wrapper); };
                return;
              }
              finish(wrapper);
            })
            .catch(function () {
              saving = false;
              ok.disabled = false;
              err.textContent = "couldn't reach the server";
              err.hidden = false;
            });
        }
        cancel.onclick = function () { finish(null); }; ok.onclick = saveThenFinish;
        document.addEventListener('keydown', key, true); buttons.appendChild(cancel); buttons.appendChild(ok); dialog.appendChild(buttons); backdrop.appendChild(dialog); document.body.appendChild(backdrop); select.focus();
      }); }
    });
  }

  window.ExtModels = { hint: hint, resumeChoice: resumeChoice, roleDefaultOptions: roleDefaultOptions, askReplacements: askReplacements, roleSaves: { save: saveRoles, held: pendingRoles }, fallbacks: { block: noticeBlock, show: launchNotices }, saveWrapperAndRoles: saveWrapperAndRoles, fixNotice: fixNotice, load: load, act: act, mount: mount, watchScan: watchScan, confirmRecreate: confirmRecreate, wrappers: wrappers, catalog: catalog, litellm: litellm, orListing: orListing, sourceListing: sourceListing, streamOpen: streamOpen };
})();

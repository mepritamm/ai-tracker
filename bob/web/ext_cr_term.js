// cr_term.js — Control Room skin for the terminal surface (doc 05-terminal-and-dialogs.md).
//
// This is NEW CHROME over the EXISTING terminal subsystem (bob/web/ext_vt.js,
// bob/web/ext_launch.js, bob/term_vt.py, bob/term_launch.py). It must not
// duplicate that subsystem's transport (the SSE/raw-byte stream), resize logic (computeColsRows,
// the ResizeObserver dance) or buffer handling (the grid model / xterm.js Terminal instance) —
// see this file's own ExtVT `mountInto` seam comment below for that shared core. Everything
// else here talks to server endpoints ext_vt.js/ext_launch.js
// ALREADY call directly from client code (POST /api/term/pty, /api/term/open, /api/term/close,
// /api/term/inject, GET /api/term/list, /api/term/cwds, /api/term/attached, GET /api/session) —
// using a public REST route directly is not "duplicating ext_vt.js", it's the same pattern
// ext_launch.js itself already uses for its own picker and native-launch buttons.
//
// window.CR.term is built once via mount(rootEl, ctx) and stays inert until open(sessionId, opts)
// is called — that is the ONLY place the lazy xterm.js load may be triggered, and even then only
// indirectly, through whatever ext_vt.js does internally (see _attachEngine below). Nothing here
// ever inserts a <script src="/vendor/xterm.js"> tag itself.
(function () {
  window.CR = window.CR || {};

  // ===== CLI ladders — these are the CLI's own slash-command vocabulary, owned by ext_vt.js and
  // exported as window.ExtVT.MODEL_LADDER/EFFORT_LADDER for exactly this reason; read LAZILY
  // because page.py inlines this file before ext_vt.js, so window.ExtVT is undefined at
  // module-eval time; an empty array degrades to an empty picker rather than throwing if
  // ext_vt.js is absent.
  function modelLadder() { return (window.ExtVT && window.ExtVT.MODEL_LADDER) || []; }
  function effortLadder() { return (window.ExtVT && window.ExtVT.EFFORT_LADDER) || []; }

  // FIX 4: this used to redeclare its own esc() here, byte-for-byte identical to app.js's
  // top-level `esc()` (app.js:7) — a pure duplicate, not even the quote-escaping variant
  // ext_cr_detail.js's version adds. Removed: with no local shadow, the bare `esc(...)`
  // calls below (lines ~874, 884, both plain text nodes, no attribute interpolation)
  // resolve to app.js's own global, reachable by name like any other app.js top-level
  // declaration.
  function fmtTok(n) {
    // FIX 3: doc 05's status-bar section shows raw comma-grouped digits ("128,412"), never an
    // abbreviated "128.4k" — the doc's point is a real number. toLocaleString comma-groups without
    // pulling in a dependency. The "never invent a %" behaviour this doc also calls out lives
    // entirely in _syncStatusBar's own st.ctx.pct !== null gate, untouched by this change.
    n = n || 0;
    return Math.round(n).toLocaleString("en-US");
  }
  function localOnly() {
    return trackerIsLocal();   // app.js: the one cosmetic hostname check
  }
  function isClaudeId(sid) {
    return termResumable(sid);   // app.js: server flag first, id rule as fallback
  }
  function j(r) {
    return r.json().catch(function () { return {}; }).then(function (body) {
      return { ok: r.ok, status: r.status, j: body };
    });
  }
  function post(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  // CR5: build a terminal action button on the shared UI.button primitive. The
  // data-action attribute keeps the one delegated _wireStaticHandlers() dispatch
  // (and the source-level wiring tests) intact; `cls` carries only the layout /
  // touch-target hooks the terminal CSS still owns.
  function mkAction(label, action, opts) {
    opts = opts || {};
    var btn = UI.button(label, {
      kind: opts.kind || "ghost",
      size: opts.size || "md",
      icon: opts.icon,
    });
    btn.setAttribute("data-action", action);
    if (opts.cls) btn.className = UI.cx(btn.className, opts.cls);
    if (opts.disabled) btn.disabled = true;
    return btn;
  }

  var root = null;      // rootEl passed to mount()
  var ctx = null;
  var el = {};           // DOM refs, filled by _build()
  var pollTimer = null;
  var pollGen = 0;       // supersede guard — same idiom as ext_vt.js's own openGen

  // A6/A7 fix: this overlay's .cr-term-shell carries role="dialog" (see _build below) but,
  // unlike every dialog CR.dialogs.open() builds, had neither a focus trap nor opener
  // restore — broken for keyboard/screen-reader users. `_opener` mirrors dialogs.js's own
  // `entry.opener` (the element focused right before the overlay opens, refocused on
  // close); `_untrap` is the cleanup fn CR.dialogs.trapFocus() returns, reusing THE SAME
  // trap implementation every other dialog in this app already gets rather than forking a
  // second one here.
  var _opener = null;
  var _untrap = null;

  // ===== module state — everything the chrome renders from ================================
  var st = {
    open: false,
    sessionId: null,
    mode: null,          // "cwd" | "resume" — how the CURRENT inline pane was opened
    tty: null,
    renderer: "xterm",   // server-owned default; the FIRST attach response is the real source
    forked: false,
    notice: null,
    engineHandle: null,  // whatever _attachEngine() returned, or null while degraded
    attached: false,     // is a Claude CLI foreground on this pty right now
    loginOk: false,      // server's login_ok (Anthropic launcher, not attach pane)
    model: null,
    modelLabel: null,    // server's meta.model_label — display string, prefer over `model`
    modelUpdate: null,   // server's meta.model_update — {id,label,current_label} | null
    gateway: null,       // server's meta.gateway — "openrouter" disables the client-side slot fallback
    modelSlot: null,     // server's meta.model_slot — authoritative current /model slot (gateway-aware)
    modelLadder: null,   // server's meta.model_ladder — slots /model accepts on this gateway
    modelHints: null,    // server's meta.model_hints — slot -> real model id
    effort: null,
    ctx: null,           // {current, limit, pct} | null — readContextUsage() shape
    cumulative: 0,
    running: [],         // GET /api/term/list terminals[]
    maxRunning: null,
    cwd: null,
    resumeCmd: null,
  };

  // ===== tiny non-blocking toast — replaces the old code's alert()s (rule 10 forbids alert) ===
  var toastTimer = null;
  function showToast(msg) {
    // The toast node lives inside the terminal overlay: with that closed it has no box, so say it on the page instead.
    if (!st.open && window.UI && typeof window.UI.toast === "function") { window.UI.toast(msg); return; }
    if (!el.toast) return;
    el.toast.textContent = msg;
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.toast.hidden = true; }, 4000);
  }

  // ===== build DOM once ======================================================================
  function _build() {
    var overlay = document.createElement("div");
    overlay.className = "cr-term-overlay";

    var shell = document.createElement("div");
    shell.className = "cr-term-shell";
    shell.setAttribute("role", "dialog");
    shell.setAttribute("aria-label", "Terminal");
    overlay.appendChild(shell);

    // ---- head: eyebrow + cwd + resume cmd | Config Setup and Help close ----
    var head = document.createElement("div");
    head.className = "cr-term-head";
    head.innerHTML =
      '<div class="cr-term-head-info">' +
        '<div class="cr-term-eyebrow">Terminal</div>' +
        '<div class="cr-term-cwd" data-el="cwd"></div>' +
        '<div class="cr-term-resumecmd" data-el="resumecmd" hidden></div>' +
        '<div class="cr-term-homenote" data-el="homenote" hidden></div>' +
      '</div>' +
      // The Close button stays a literal button with its own cr-term-close class
      // (never Kill's): test_cr_dialog_theme_and_close_label pins that markup,
      // and it is the one header control the UI primitives do not own.
      '<div class="cr-term-head-actions">' +
        '<button type="button" class="cr-term-close" data-action="close" title="Close — detaches, does not kill" aria-label="Close terminal — detaches, does not kill"><span class="cr-emo tn-emo" aria-hidden="true">' + ico('close') + '</span>Close</button>' +
      '</div>';
    var headActions = head.querySelector(".cr-term-head-actions");
    headActions.insertBefore(
      mkAction("Setup and Help", "help", { icon: "help", size: "sm", cls: "cr-term-headpill" }),
      headActions.firstChild);
    headActions.insertBefore(
      mkAction("Config", "config", { icon: "gear", size: "sm", cls: "cr-term-headpill" }),
      headActions.firstChild);
    shell.appendChild(head);

    // ---- control bar — every button from doc 05's table, nothing dropped ----
    var bar = document.createElement("div");
    bar.className = "cr-term-controlbar";
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "Terminal controls");
    bar.innerHTML =
      // Split button (termSplit, app.js) is mounted into this group right after the innerHTML.
      '<div class="cr-term-group" data-group="primary"></div>' +
      '<div class="cr-term-divider"></div>' +
      '<div class="cr-term-group" data-group="windows"></div>' +
      '<div class="cr-term-divider"></div>' +
      '<div class="cr-term-group" data-group="manage">' +
        // test_lineage.py pins this literal toolbar entry; keep it as a
        // UI-classed button rather than a UI.button() node.
        '<button type="button" class="ui-btn ui-button" data-kind="ghost" data-action="lineage">Lineage</button>' +
      '</div>' +
      '<div class="cr-term-right">' +
        '<button type="button" class="ui-btn ui-button cr-term-themebtn" data-kind="ghost" data-action="theme">' +
          '<span class="cr-emo tn-emo" aria-hidden="true">' + ico('sun') + '</span>' +
          '<span class="ui-btn__label">Theme</span></button>' +
      '</div>';
    var windowsGroup = bar.querySelector('[data-group="windows"]');
    windowsGroup.appendChild(mkAction("New tab", "new-tab", { icon: "expand", disabled: true }));
    windowsGroup.appendChild(mkAction("New terminal", "new-terminal", { icon: "plus" }));
    windowsGroup.appendChild(mkAction("New Claude session", "new-claude", { icon: "plus" }));
    windowsGroup.appendChild(mkAction("Compose", "compose", {}));
    var manageGroup = bar.querySelector('[data-group="manage"]');
    var manageBtn = mkAction("Manage terminals", "manage", { icon: "menu", cls: "cr-term-btn-manage" });
    var badge = document.createElement("span");
    badge.className = "cr-term-badge";
    badge.setAttribute("data-el", "badge");
    badge.hidden = true;
    badge.textContent = "0";
    manageBtn.appendChild(badge);
    manageGroup.appendChild(manageBtn);
    var rendererSeg = UI.seg(
      [{ value: "xterm", label: "xterm.js" }, { value: "grid", label: "grid" }],
      { value: st.renderer, class: "cr-term-seg", onChange: function (v) { _setRenderer(v); } }
    );
    rendererSeg.setAttribute("aria-label", "Renderer");
    bar.querySelector(".cr-term-right").insertBefore(
      rendererSeg, bar.querySelector(".cr-term-themebtn"));
    shell.appendChild(bar);

    // ---- fork / notice banner (conditional) — owned by the MOUNT POINT, per doc 05's
    // "Behaviour that must survive the redesign": a renderer switch must leave it on screen. ----
    var notice = UI.banner({
      kind: "warn",
      text: " ",
      class: "cr-term-notice",
      actions: [{
        label: "See lineage",
        kind: "ghost",
        onClick: function () { _openLineageDialog(); },
      }],
    });
    notice.hidden = true;
    shell.appendChild(notice);

    // ---- PTY pane — dark in both themes (PP3) ----
    // data-force-theme re-resolves the semantic tokens to their dark values for
    // this subtree (tokens.css owns the scope), so the pane and status bar read
    // the same dark tokens as the rest of the app instead of a frozen palette.
    var frame = document.createElement("div");
    frame.className = "cr-term-paneframe";
    frame.setAttribute("data-force-theme", "dark");
    var pane = document.createElement("div");
    pane.className = "cr-term-pane";
    pane.setAttribute("data-force-theme", "dark");
    pane.innerHTML =
      '<div class="cr-term-pane-placeholder" data-el="placeholder">No terminal open yet.</div>' +
      '<div class="cr-term-pane-blank" data-el="blank" hidden>' +
        'Switched to xterm.js — this pane goes blank until the next write; it has no server-side ' +
        'scrollback to repaint from.</div>';
    frame.appendChild(pane);
    shell.appendChild(frame);

    // ---- status bar ----
    var status = document.createElement("div");
    status.className = "cr-term-statusbar";
    status.hidden = true;
    status.setAttribute("data-force-theme", "dark");
    // The /login pill stays a literal <button> (test_cr_term_login_pill.py pins
    // its markup); it wears the ui-chip class contract. Model/effort are built
    // with UI.chip and inserted ahead of it.
    status.innerHTML =
      '<div class="cr-term-ctxreadout" data-el="ctxreadout"></div>' +
      '<div class="cr-term-status-right">' +
        '<button type="button" class="ui-chip cr-term-pill cr-term-pill-login" data-kind="filter" data-tone="model" data-action="login" hidden data-el="loginpill" title="Types /login into Claude Code. Use when Claude is idle at its prompt. Signs in for every Claude Code session on this machine — choosing a different login method signs out the existing claude.ai login.">/login</button>' +
      '</div>';
    var statusRight = status.querySelector(".cr-term-status-right");
    var modelPill = UI.chip("model", {
      kind: "filter", tone: "model", class: "cr-term-pill cr-term-pill-model",
    });
    modelPill.setAttribute("data-action", "model");
    modelPill.setAttribute("data-el", "modelpill");
    modelPill.hidden = true;
    var effortPill = UI.chip("effort", {
      kind: "filter", tone: "model", class: "cr-term-pill",
    });
    effortPill.setAttribute("data-action", "effort");
    effortPill.setAttribute("data-el", "effortpill");
    effortPill.hidden = true;
    statusRight.insertBefore(effortPill, statusRight.firstChild);
    statusRight.insertBefore(modelPill, statusRight.firstChild);
    statusRight.appendChild(mkAction("Copy", "copy", {
      icon: "copy", size: "sm", cls: "cr-term-iconbtn",
    }));
    statusRight.appendChild(mkAction("Kill", "kill", {
      icon: "stop", kind: "danger", size: "sm", cls: "cr-term-iconbtn cr-term-kill",
    }));
    shell.appendChild(status);

    // ---- footnote + dialog triggers ----
    // NOTE: doc 05's layout diagram lists a bottom "footnote + dialog triggers" row distinct
    // from the header's Config/Help pills. Read as a small, DYNAMIC behavioural disclaimer (the
    // renderer-parity caveats doc 05's last section calls out: wide-character width / true colour
    // for xterm vs. server-backed scrollback for grid) rather than a second copy of Config/Help.
    var foot = document.createElement("div");
    foot.className = "cr-term-foot";
    foot.innerHTML = '<span class="cr-term-footnote" data-el="footnote"></span>';
    shell.appendChild(foot);

    var toast = document.createElement("div");
    toast.className = "cr-term-toast";
    toast.hidden = true;
    frame.appendChild(toast);

    overlay.addEventListener("click", function (ev) { if (ev.target === overlay) close(); });
    document.addEventListener("keydown", function (ev) {
      // A UI.modals layer above this overlay (the resume confirmation) owns the Escape, whichever listener runs first.
      if (ev.defaultPrevented || (window.UI && UI.modals && UI.modals.front())) return;
      if (ev.key === "Escape" && overlay.classList.contains("is-open")) close();
    });

    root.appendChild(overlay);

    el = {
      overlay: overlay, shell: shell,
      cwd: head.querySelector('[data-el="cwd"]'),
      resumecmd: head.querySelector('[data-el="resumecmd"]'),
      homenote: head.querySelector('[data-el="homenote"]'),
      split: null,
      newTab: bar.querySelector('[data-action="new-tab"]'),
      newTerminal: bar.querySelector('[data-action="new-terminal"]'),
      newClaude: bar.querySelector('[data-action="new-claude"]'),
      manageBtn: bar.querySelector('[data-action="manage"]'),
      badge: bar.querySelector('[data-el="badge"]'),
      rendererSeg: bar.querySelector(".cr-term-seg"),
      themeBtn: bar.querySelector('[data-action="theme"]'),
      notice: notice,
      noticeText: notice.querySelector(".ui-banner__text"),
      pane: pane,
      placeholder: pane.querySelector('[data-el="placeholder"]'),
      blank: pane.querySelector('[data-el="blank"]'),
      status: status,
      ctxreadout: status.querySelector('[data-el="ctxreadout"]'),
      modelPill: modelPill,
      effortPill: effortPill,
      loginPill: status.querySelector('[data-el="loginpill"]'),
      copyBtn: status.querySelector('[data-action="copy"]'),
      killBtn: status.querySelector('[data-action="kill"]'),
      footnote: foot.querySelector('[data-el="footnote"]'),
      toast: toast,
    };

    // Split button (termSplit, app.js). Its buttons carry no data-action, so _wireStaticHandlers never
    // double-wires them; the shared document-level listeners handle keys/outside presses.
    var ts = termSplit({
      key: "cr-term", primaryCls: "ui-btn ui-button", caretCls: "ui-btn ui-button",
      resumable: false,
      titles: { resume: "Resume this session in a terminal right here (claude --resume)",
                open: "Open a terminal right here, cd'd to this session's folder" },
    });
    // UI.button's variant attributes are data-*; termSplit only takes class
    // strings, so set the solid variant on its three button nodes directly.
    ts._ts.res.setAttribute("data-kind", "solid");
    ts._ts.open.setAttribute("data-kind", "solid");
    ts._ts.caret.setAttribute("data-kind", "solid");
    bar.querySelector('[data-group="primary"]').appendChild(ts);
    termSplitOn(ts, {
      resume: function () { _openInline(st.sessionId, "resume"); },
      resumeOn: function () { _openInline(st.sessionId, "resume", true); },
      open: function () { _openInline(st.sessionId, "cwd"); },
      external: function () { _openExternal(isClaudeId(st.sessionId) ? "resume" : "cwd"); },
    });
    el.split = ts;

    _wireStaticHandlers();
  }

  function _wireStaticHandlers() {
    el.overlay.querySelectorAll("[data-action]").forEach(function (btn) {
      btn.addEventListener("click", function () { _onAction(btn.getAttribute("data-action")); });
    });
  }

  function _onAction(action) {
    switch (action) {
      case "close": close(); return;
      case "config": ctx.dialog("config", {}); return;
      // The overlay is modal: open Setup and Help in the named second tab so
      // the terminal stays exactly where it is (decision 11).
      case "help": ctx.emit("open:help", { topic: "concept:terminal", newTab: true }); return;
      case "new-tab": _openNewTab(); return;
      case "new-terminal": _openDirectoryPicker("cwd"); return;
      case "new-claude": _openDirectoryPicker("new"); return;
      case "manage": _openManageDialog(); return;
      case "compose": {
        var sid = window.ExtVT && st.tty ? window.ExtVT.ttySession(st.tty) : null;
        if (!sid) { showToast("No session is attached to this terminal"); return; }
        if (window.ComposeCard) window.ComposeCard.open(el.pane, {sid:sid, tid:st.tty});
        return;
      }
      case "theme": _cycleTheme(); return;
      case "model": _openModelDialog(); return;
      case "effort": _openEffortDialog(); return;
      case "login": _injectSlash("/login", "Couldn't start login"); return;
      case "copy": _copyPane(); return;
      case "kill": _killCurrent(); return;
      case "lineage": _openLineageDialog(); return;
    }
  }

  // ===== the seam this module relies on — window.ExtVT.mountInto(container, target, opts) =====
  // (doc 05; ext_vt.js's own `mountInto` header comment carries the full contract). It renders a
  // live terminal INSIDE `.cr-term-pane` instead of ext_vt.js's own body-level "vtmodal" overlay,
  // and hands back a handle synchronously:
  //
  //   window.ExtVT.mountInto(container, target, opts) -> {
  //     tty, renderer,              // "grid" | "xterm" — filled in once resolution finishes; see
  //                                 // _openInline's own onForked comment for why nothing here may
  //                                 // read these synchronously
  //     forked, notice,             // the same {forked, notice} fields POST /api/term/pty returns
  //     setRenderer(next),          // switches the live renderer in place (repaint-vs-blank
  //                                 // caveat from doc 05's last section is the engine's to honour)
  //     setTheme({background, foreground, cursor}),   // drives THIS mount's colours — see FIX 1's
  //                                 // _applyDarkTheme below for how this file uses it to force
  //                                 // the PTY pane dark in both app themes
  //     copyBuffer(),               // -> string; the ⧉ Copy button's action (_copyPane below)
  //     focus(), destroy(),
  //     onStatus(cb), onNotice(cb), onForked(cb),
  //   }
  //   `target` is `{session, mode}` to dedupe-or-spawn exactly like openVT() already does, or
  //   `{tty}` to attach to an EXISTING pty without spawning ("peek", done in-place instead of in a
  //   new tab) — nothing in this file calls the {tty} form today; _peekTerminal below still opens
  //   a new tab.
  //
  // `_attachEngine` still guards on `window.ExtVT && typeof mountInto === "function"` rather than
  // calling it unconditionally — not because the seam might be missing (ext_vt.js's own IIFE
  // always assigns it, unconditionally, at the bottom of that file) but as a defensive fallback
  // for the one failure mode that could actually leave it undefined: a throw earlier in the same
  // concatenated <script> tag (page.py inlines every ext_*.js into ONE tag; an exception in any
  // one of them aborts every script after it). See _openInline's own fallback branch below for
  // what happens in that case.
  function _attachEngine(container, target, opts) {
    if (window.ExtVT && typeof window.ExtVT.mountInto === "function") {
      return window.ExtVT.mountInto(container, target, opts);
    }
    return null;
  }

  // ===== force the PTY pane dark in both app themes (doc 05 "Layout", PP3) ==================
  // The pane root carries data-force-theme="dark", so the semantic tokens (and
  // the --term-* terminal tokens S6 adds) resolve to their dark values there.
  // The engine's own theme is read back off the pane at apply time — never a
  // second, literal palette in this file. The semantic fallbacks keep the pane
  // usable if the terminal token set is absent.
  function _paneToken(name) {
    try {
      if (!el.pane || typeof window.getComputedStyle !== "function") return "";
      var v = window.getComputedStyle(el.pane).getPropertyValue(name);
      return v ? String(v).trim() : "";
    } catch (e) { return ""; }
  }
  function _paneTheme() {
    return {
      background: _paneToken("--term-bg") || _paneToken("--surface-inverse"),
      foreground: _paneToken("--term-fg") || _paneToken("--text-primary"),
      cursor: _paneToken("--term-cursor") || _paneToken("--text-thinking"),
    };
  }
  function _applyDarkTheme(handle) {
    if (handle && typeof handle.setTheme === "function") handle.setTheme(_paneTheme());
  }

  // ===== open / close ========================================================================
  function open(sessionId, opts) {
    opts = opts || {};
    if (!root) return;
    st.open = true;
    st.sessionId = sessionId;
    el.overlay.classList.add("is-open");
    // Opener capture + focus trap — same mechanism CR.dialogs.open() uses (see
    // ext_cr_dialogs.js's `trapFocus`/`entry.opener`, exported for exactly this reuse).
    _opener = document.activeElement;
    if (window.CR && window.CR.dialogs && typeof window.CR.dialogs.trapFocus === "function") {
      _untrap = window.CR.dialogs.trapFocus(el.shell);
    }
    _resetPaneChrome();
    _loadHeaderInfo(sessionId);
    _refreshRunningList();
    _startPoll();
    var mode = opts.mode || "cwd";
    if (mode === "resume" || mode === "cwd") {
      _openInline(sessionId, mode, !!opts.forceWrapper);
    }
    // Move focus into the dialog — first focusable control, else the shell itself (same
    // fallback dialogs.js's own open() uses; FOCUSABLE selector matches it verbatim).
    var focusable = el.shell.querySelector(
      'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])'
    );
    if (focusable) {
      focusable.focus({ preventScroll: true });
    } else {
      el.shell.setAttribute("tabindex", "-1");
      el.shell.focus({ preventScroll: true });
    }
  }

  function close() {
    st.open = false;
    termSplitClose();
    el.overlay.classList.remove("is-open");
    _stopPoll();
    engineGen++;   // supersede guard: no in-flight _openInline resolution may touch state after this
    if (st.engineHandle && typeof st.engineHandle.destroy === "function") {
      // Detaches only — per doc 05 "Closing a dialog detaches, it does not kill." The pty (if
      // any) keeps running server-side; only ✕ Kill (below) actually ends it.
      st.engineHandle.destroy();
    }
    st.engineHandle = null;
    st.tty = null;
    st.mode = null;
    _resetPaneChrome();
    if (typeof _untrap === "function") { _untrap(); }
    _untrap = null;
    if (_opener && typeof _opener.focus === "function") {
      try { _opener.focus({ preventScroll: true }); } catch (e) {}
    }
    _opener = null;
    if (ctx && typeof ctx.emit === "function") ctx.emit("cr:term-closed", { sessionId: st.sessionId });
  }

  function _resetPaneChrome() {
    el.placeholder.hidden = false;
    el.placeholder.textContent = "No terminal open yet.";
    el.blank.hidden = true;
    el.notice.hidden = true;
    el.status.hidden = true;
    el.newTab.disabled = true;
    st.forked = false;
    st.notice = null;
    st.attached = false;
    st.loginOk = false;
    st.model = null;
    st.modelLabel = null;
    st.modelUpdate = null;
    st.gateway = null;
    st.modelSlot = null;
    st.modelLadder = null;
    st.modelHints = null;
    st.effort = null;
    st.ctx = null;
    st.cumulative = 0;
    _syncStatusBar();
  }

  // ===== "Open terminal here" / "Resume terminal here" — inline, dedupe-on-session+mode ======
  //
  // mountInto() returns its handle SYNCHRONOUSLY, but resolving which tty to attach to is a
  // network round trip (a list scan, or a spawn) — tty/renderer/forked/notice start out null/
  // false and are filled in on the SAME object once that resolves (ext_vt.js's own mountInto()
  // header comment). Reading them right after the call — the bug this replaces — always saw the
  // pre-resolution values, so the pane stayed blank forever.
  //
  // ext_vt.js's finish()/fail() give exactly one reliable "done" signal: finish() ALWAYS calls
  // fireForked() (whether forked is true or false) after tty/renderer/notice are set on the
  // handle; fail() never does. So onForked doubles as "resolution succeeded, safe to read the
  // handle now" — there is no separate onReady/onError in the contract, and none is needed.
  // onStatus fires the whole time, including a failure's message (fail()'s only path out is
  // fireStatus), so a failed resolve just leaves the placeholder showing that reason instead of
  // blanking out. Once attached, a LATER status change (e.g. a dropped/reconnecting SSE stream)
  // is surfaced as a toast instead of silently overwriting the (now hidden) placeholder text.
  // onNotice is a running stream, not a one-shot — it stays subscribed for the pane's lifetime.
  var engineGen = 0;   // supersede guard: a stale handle's async callbacks must not touch state
                        // for whatever session/mode is open NOW — same idiom as pollGen above.
  function _openInline(sid, mode) {
    if (!sid) return;
    var force = arguments[2], p = arguments[3];
    if (mode === 'resume' && window.ExtModels && arguments.length < 4) {
      window.ExtModels.resumeChoice(sid, !!force).then(function (choice) {
        if (choice !== null && st.sessionId === sid && st.open) _openInline(sid, mode, force, choice);
      });
      return;
    }
    // Destroy any previous inline engine BEFORE attaching a new one. Calling _openInline again
    // without going through close() first — e.g. "Open terminal here" then "Resume terminal
    // here" on the SAME overlay, both routed here directly by _onAction — used to leak the old
    // handle's live pty/xterm instance and SSE stream instead of tearing it down.
    if (st.engineHandle && typeof st.engineHandle.destroy === "function") st.engineHandle.destroy();
    st.engineHandle = null;
    st.tty = null;
    st.mode = mode;
    var gen = ++engineGen;
    el.placeholder.hidden = false;
    el.placeholder.textContent = "connecting…";
    el.status.hidden = true;
    el.newTab.disabled = true;
    // FIX 1: theme is applied via handle.setTheme() below once the handle resolves (onForked) —
    // mountInto() ignores an opts.theme key, so none is passed here.
    var target = { session: sid, mode: mode };
    if (typeof p === 'string') target.resume_wrapper = p;
    else if (p && typeof p.resume_gateway_path === 'string') target.resume_gateway_path = p.resume_gateway_path;
    var handle = _attachEngine(el.pane, target, {});
    if (handle) {
      st.engineHandle = handle;
      // Loading state: the placeholder stays up (whatever text onStatus reports) until onForked
      // says the resolve finished — never read handle.tty/renderer/forked synchronously here.
      if (typeof handle.onStatus === "function") {
        handle.onStatus(function (text) {
          if (gen !== engineGen) return;
          if (st.tty) { showToast(text); return; }   // already attached — a later status is a
                                                       // reconnect, not "still connecting"
          // FIX 2: mountInto()'s fail() path (ext_vt.js) forwards only res.j.error as a plain
          // string — never the HTTP status or the `terminals` list the 429 body actually carries
          // (term_vt.py open_pty) — so this is the one structured signal available caller-side
          // without editing ext_vt.js. The text matched is the server's own stable message, not a
          // guessed heuristic: term_vt.py's open_pty returns exactly
          // "too many running terminals (max %d)" at 429, and fail() passes it through verbatim.
          if (typeof text === "string" && text.indexOf("too many running terminals") === 0) {
            el.placeholder.textContent = text;
            _openCapDialog(function () { _openInline(sid, mode); });
            return;
          }
          el.placeholder.textContent = text;
        });
      }
      if (typeof handle.onNotice === "function") {
        handle.onNotice(function (n) {
          if (gen !== engineGen) return;
          st.notice = (n && n.text) || null;
          _syncNotice();
        });
      }
      if (typeof handle.onForked === "function") {
        handle.onForked(function () {
          if (gen !== engineGen) return;
          el.placeholder.hidden = true;
          st.tty = handle.tty || null;
          st.renderer = handle.renderer === "grid" ? "grid" : "xterm";
          st.forked = !!handle.forked;
          st.notice = handle.notice || null;
          _syncRendererSeg();
          _syncNotice();
          el.status.hidden = false;
          el.newTab.disabled = !st.tty;
          _applyDarkTheme(handle);   // FIX 1: doc 05 — the PTY pane stays dark in both app themes
        });
      }
      return;
    }
    // Fallback: this file's _attachEngine() couldn't find window.ExtVT.mountInto — see that
    // function's own comment for the one real way that happens (a script-load failure earlier in
    // the same concatenated <script> tag), since mountInto itself always ships in ext_vt.js.
    // Delegate to the classic, fully-working floating terminal so the feature is not dead even
    // then.
    el.placeholder.hidden = false;
    el.placeholder.textContent =
      "This build's terminal engine isn't wired into the new chrome yet — opening the classic " +
      "terminal window instead.";
    if (window.ExtVT && typeof window.ExtVT.open === "function") {
      window.ExtVT.open(sid, mode);
    } else {
      showToast("In-browser terminal unavailable.");
    }
  }

  // ===== External terminal / External resume — POST /api/term/open, exactly ext_launch.js =====
  function _openExternal(mode, extra) {
    if (!st.sessionId) return;
    var sidAtClick = st.sessionId, picked = arguments[2];
    if (mode === 'resume' && !picked && window.ExtModels) {
      window.ExtModels.resumeChoice(sidAtClick, false).then(function (p) {
        if (p !== null && st.sessionId === sidAtClick) _openExternal(mode, Object.assign({}, extra || {}, typeof p === 'string' ? { resume_wrapper: p } : (p || {})), true);
      });
      return;
    }
    var body = { session: sidAtClick, mode: mode };
    if (extra) for (var k in extra) body[k] = extra[k];
    post("/api/term/open", body).then(j).then(function (res) {
      if (res.status === 409 && res.j && res.j.recreate && window.ExtVT && window.ExtVT.confirmRecreate) {   // E1 (lazy: ext_vt.js loads last)
        window.ExtVT.confirmRecreate(res.j, function (x) { _openExternal(mode, Object.assign({}, extra || {}, x), true); },
          function () { return st.sessionId === sidAtClick; });
        return;
      }
      if (res.status === 400 && res.j && typeof res.j.recreate === "string" && window.ExtModels &&   // resume whose picker wrapper is missing
          window.ExtModels.confirmRecreate(res.j, function () { _openExternal(mode, extra, true); },
            function () { return st.sessionId === sidAtClick; })) return;
      if (res.ok && window.ExtModels && window.ExtModels.fallbacks) window.ExtModels.fallbacks.show(res.j, sidAtClick);
      if (!res.ok || (res.j && res.j.error)) {
        if (res.status === 403) { termExtDeny(); _syncControlVisibility(); }
        showToast((res.j && res.j.error) || "Failed to open terminal.");
        return;
      }
      showToast((mode === "resume" ? "Resuming in terminal" : "Terminal opened") + " — this machine only");
    }).catch(function (e) { showToast("Failed to open terminal: " + e); });
  }

  // ===== ⤢ New tab — same query-string scheme ext_vt.js's own openNewTab()/peekTerm() build ===
  function _openNewTab() {
    if (!st.tty) return;
    // F9: per-tab hostname via ext_vt.js's termTabOrigin -- NOT location.origin -- so this tab
    // gets its own Chrome per-host connection budget. Same helper as ext_vt.js, no second copy.
    var url = (window.ExtVT && window.ExtVT.termTabOrigin ? window.ExtVT.termTabOrigin(st.tty) : location.origin) + "/?tty=" + encodeURIComponent(st.tty) +
      "&sid=" + encodeURIComponent((window.ExtVT && window.ExtVT.ttySession(st.tty) !== null) ? window.ExtVT.ttySession(st.tty) : (st.sessionId || "")) +
      "&mode=" + encodeURIComponent(st.mode || "") +
      "&renderer=" + encodeURIComponent(st.renderer || "grid") +
      "&forked=" + (st.forked ? "1" : "0") +
      (st.notice ? "&notice=" + encodeURIComponent(st.notice) : "");
    var w = window.open(url, "_blank");
    if (!w) showToast("Popup blocked — allow popups for this page to open a new tab.");
  }

  // ===== + New terminal / + New Claude session — directory picker dialog, then open a tab =====
  function _pickerRoute(mode, opts) {
    return {
      route: (opts && opts.route) || { name: mode === "new" ? "new" : "new.folder" },
      parent: (opts && opts.parent) || { name: "board" },
      routePush: opts && opts.routePush,
    };
  }
  function _openDirectoryPicker(mode, opts) {
    var rt = _pickerRoute(mode, opts);
    ctx.dialog("directory-picker", {
      mode: mode,
      title: (mode === "new" ? "New Claude session" : "New terminal") + " — choose a directory",
      loading: true,
      route: rt.route, parent: rt.parent, routePush: rt.routePush,
      // RETURN the promise: the picker keeps itself open and disabled until the spawn settles,
      // and can only do that if it gets something to await (see renderDirectoryPicker's submit()).
      onPick: function (path, mix) { return _pickDirectory(path, mode, mix); },
    });
    fetch("/api/term/cwds").then(j).then(function (res) {
      var note = null;
      if (!res.ok) {
        note = res.status === 404
          ? "recent directories aren't available on this server yet — type a path below"
          : "couldn't load recent directories — type a path below";
      }
      ctx.dialog("directory-picker", {
        mode: mode,
        title: (mode === "new" ? "New Claude session" : "New terminal") + " — choose a directory",
        cwds: (res.j && res.j.cwds) || [],
        note: note,
        route: rt.route, parent: rt.parent, routePush: rt.routePush,
        // RETURN the promise: the picker keeps itself open and disabled until the spawn settles,
      // and can only do that if it gets something to await (see renderDirectoryPicker's submit()).
      onPick: function (path, mix) { return _pickDirectory(path, mode, mix); },
      });
    }).catch(function () {
      ctx.dialog("directory-picker", {
        mode: mode,
        title: (mode === "new" ? "New Claude session" : "New terminal") + " — choose a directory",
        cwds: [],
        note: "couldn't load recent directories — type a path below",
        route: rt.route, parent: rt.parent, routePush: rt.routePush,
        // RETURN the promise: the picker keeps itself open and disabled until the spawn settles,
      // and can only do that if it gets something to await (see renderDirectoryPicker's submit()).
      onPick: function (path, mix) { return _pickDirectory(path, mode, mix); },
      });
    });
  }
  function _pickDirectory(raw, mode, mix) {
    var path = (raw == null ? "" : String(raw)).trim();
    // Reject rather than return undefined: an undefined return makes the picker fall back to its
    // close-immediately path, which would tear the dialog down the moment the user pressed Start
    // on an EMPTY field — exactly when they most need it to stay put.
    // Every rejection carries the message the picker shows inline.
    if (!path) return Promise.reject(new Error("Choose or type a directory first."));
    function again() { _pickDirectory(path, mode, mix).catch(function (e) { showToast(e.message); }); }   // the picker is gone by then
    var body = { cwd: path, cols: 100, rows: 30, mode: mode };
    var mx = mix ? mix() : null;      // the Models section, exactly as displayed (null while collapsed)
    if (mx) { body.wrapper = mx.wrapper; body.roles = mx.roles; }
    return post("/api/term/pty", body).then(j).then(function (res) {
      if (res.status === 400 && res.j && typeof res.j.recreate === "string" && window.ExtModels &&   // picker wrapper missing
          window.ExtModels.confirmRecreate(res.j, again)) return;
      if (res.j && res.j.tty && window.ExtVT) window.ExtVT.bindTty(res.j.tty, "");   // session-less shell
      if (res.ok && window.ExtModels && window.ExtModels.fallbacks) window.ExtModels.fallbacks.show(res.j);
      if (!res.ok || !res.j || !res.j.tty) {
        // FIX 2: 429 is the server's real structured cap-reached signal — term_vt.py's open_pty
        // returns {error, terminals} at status 429 when config.MAX_TERMS is hit — not a guessed
        // string match (this call hits /api/term/pty directly, so the status code is right here).
        if (res.status === 429) {
          _openCapDialog(again);
          return;
        }
        // Same wording as ext_launch.js's picker, deliberately: both halves of these messages are
        // load-bearing. "on this server" says the gap is per-deployment rather than permanent, and
        // the 403 names the two env vars that actually fix it — the Control Room used to drop both,
        // leaving an operator with a dead end instead of the remedy.
        var refused = new Error((res.j && res.j.error) ||
          (res.status === 404 ? "Opening a terminal at a chosen directory isn’t available on this server yet." :
           res.status === 403 ? "In-browser terminal is disabled — set BOB_TERMINAL=1 and BOB_AUTH."
                              : "Failed to open a terminal there."));
        refused.said = true;
        throw refused;
      }
      showToast((mode === "new" ? "Starting a new Claude session" : "Terminal opened") + " — " + path);
      // F9: per-tab hostname via ext_vt.js's termTabOrigin -- see _openNewTab's comment above.
      var url = (window.ExtVT && window.ExtVT.termTabOrigin ? window.ExtVT.termTabOrigin(res.j.tty) : location.origin) + "/?tty=" + encodeURIComponent(res.j.tty) +
        "&mode=" + encodeURIComponent(mode) +
        "&renderer=" + encodeURIComponent(res.j.renderer || "grid") +
        "&forked=" + (res.j.forked ? "1" : "0") +
        (res.j.notice ? "&notice=" + encodeURIComponent(res.j.notice) : "");
      var w = window.open(url, "_blank");
      if (!w) showToast("Popup blocked — allow popups for this page to open a new tab.");
    }).catch(function (e) { throw e && e.said ? e : new Error("Failed to reach the server: " + e); });
  }

  // ===== FIX 2: cap-reached dialog — doc 05, "Cap reached": "killing one immediately opens the
  // terminal you asked for." Reuses the SAME "manage-terminals" dialog and {terminals, max, onPeek,
  // onKill, onCloseAll, error} payload contract ☰ Manage terminals already uses below (renderManage-
  // Terminals derives its own "N of max running — free a slot" header purely from
  // terminals.length >= max — see that function's own comment — so no separate "atCap" flag needs
  // threading through here). The one difference: this onKill also closes the dialog and replays
  // `retry` — the original action the user asked for — once the kill confirms, instead of just
  // refreshing the list in place.
  // Bumped every time a cap dialog opens, so a kill-then-retry timer left over from an EARLIER
  // cap dialog is dropped instead of replaying a request the user has since abandoned.
  var _capGen = 0;

  function _openCapDialog(retry) {
    _capGen++;
    fetch("/api/term/list").then(j).then(function (res) {
      if (!res.ok) {
        ctx.dialog("manage-terminals", {
          error: (res.j && res.j.error) ||
            (res.status === 403 ? "in-browser terminal is disabled" :
             res.status === 404 ? "managing terminals isn't available on this server yet" :
             "couldn't list the running terminals"),
        });
        return;
      }
      st.running = (res.j && res.j.terminals) || [];
      if (window.ExtVT) window.ExtVT.bindRows(st.running);
      st.maxRunning = res.j && res.j.max;
      _syncBadge();
      ctx.dialog("manage-terminals", {
        terminals: st.running,
        max: st.maxRunning,
        route: { name: "terminals" }, parent: { name: "board" },
        onPeek: _peekTerminal,
        onKill: function (t) {
          return _killTerminal(t).then(function () {
            if (window.CR.dialogs && typeof window.CR.dialogs.close === "function") window.CR.dialogs.close();
            // The slot frees when the READER THREAD notices EOF, not when the close response
            // lands — retrying immediately re-POSTs /api/term/pty against a cap that is still
            // full and bounces the user straight back into this same dialog. Wait the shared
            // reap-settle beat (ext_vt.js's own renderCapBlock does exactly this), and re-check
            // the generation first: a retry that fires after the user has moved on and opened
            // something else would hijack whatever they opened instead.
            var vt = _vt();
            var gen = _capGen;
            setTimeout(function () {
              if (gen !== _capGen) return;
              if (typeof retry === "function") retry();
            }, (vt && vt.REAP_SETTLE_MS) || 0);
          }).catch(function (e) {
            // "On no -> nothing": _killTerminal tags a declined busy-confirm so this doesn't
            // report a failure the user never actually hit.
            if (e && e.cancelled) return;
            showToast("Failed to kill terminal.");
          });
        },
        onCloseAll: _closeAllTerminals,
      });
    }).catch(function (e) {
      ctx.dialog("manage-terminals", { error: "failed to reach the server: " + e });
    });
  }

  // ===== ☰ Manage terminals — dialog owned by CR.dialogs; this file supplies data + actions ===
  function _openManageDialog(opts) {
    var rt = {
      route: (opts && opts.route) || { name: "terminals" },
      parent: (opts && opts.parent) || { name: "board" },
      routePush: opts && opts.routePush,
    };
    fetch("/api/term/list").then(j).then(function (res) {
      if (!res.ok) {
        ctx.dialog("manage-terminals", {
          error: (res.j && res.j.error) ||
            (res.status === 403 ? "in-browser terminal is disabled" :
             res.status === 404 ? "managing terminals isn't available on this server yet" :
             "couldn't list the running terminals"),
          route: rt.route, parent: rt.parent, routePush: rt.routePush,
        });
        return;
      }
      st.running = (res.j && res.j.terminals) || [];
      if (window.ExtVT) window.ExtVT.bindRows(st.running);
      st.maxRunning = res.j && res.j.max;
      _syncBadge();
      ctx.dialog("manage-terminals", {
        terminals: st.running,
        max: st.maxRunning,
        route: rt.route, parent: rt.parent, routePush: rt.routePush,
        onPeek: _peekTerminal,
        // NOT the bare _killTerminal: that only refreshes st.running and the badge, so the killed
        // row stayed visibly in the OPEN dialog until it was closed and reopened, and a failed
        // kill reported nothing at all. Same discipline as the dashboard's closeOneFromManager —
        // toast the outcome, then repaint after the reap-settle beat.
        onKill: function (t) {
          return _killTerminal(t).then(function () {
            showToast("Terminal closed — " + (t.cmd || t.tty));
            _repaintManage();
          }).catch(function (e) {
            // "On no -> nothing": _killTerminal tags a declined busy-confirm so this doesn't
            // report a failure the user never actually hit.
            if (e && e.cancelled) return;
            showToast("Couldn’t close that terminal — " + e);
          });
        },
        onCloseAll: _closeAllTerminals,
        onRefresh: _repaintManage,
      });
    }).catch(function (e) {
      ctx.dialog("manage-terminals", { error: "failed to reach the server: " + e,
        route: rt.route, parent: rt.parent, routePush: rt.routePush });
    });
  }
  // ===== every terminal ACTION below runs on window.ExtVT.term ==============================
  // The shared terminal-action seam in ext_vt.js — the same one the dashboard's own manager runs
  // on. This file owns Control Room CHROME and nothing else: the peek URL, the SIGKILL call, the
  // kill sequencing and the reap-settle beat are not its to re-implement. Each of these used to
  // be a retyped copy, and every copy had drifted from the original it was copied from.
  function _vt() { return (window.ExtVT && window.ExtVT.term) || null; }

  function _peekTerminal(t) {
    var vt = _vt();
    if (!vt) { showToast("Terminal support isn’t loaded on this page."); return; }
    var w = window.open(vt.peekUrl(t), "_blank");
    if (!w) showToast("Popup blocked — allow popups for this page to open a new tab.");
  }

  // Names the session running in a busy terminal's foreground, for _confirmBusyClose's wording
  // below -- the SAME `sessions[]` lookup ext_vt.js's `_confirmFgLabel` (~ext_vt.js:3105) and
  // ext_cr_dialogs.js's `sessionTitleFor` already do. Kept as its own small copy rather than a
  // call into either of those, for the reason `_confirmFgLabel`'s own comment gives: this file
  // only reaches ext_vt.js through the vt.* seam (see _vt() below), never its internals, and
  // ext_cr_dialogs.js's copy is a sibling module this one talks to only via the dialog payload
  // contract, not a function it may call directly.
  function _fgLabel(fg) {
    if (!fg || !fg.session) return "something";
    var list = (typeof sessions !== "undefined" && sessions) || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i] && list[i].id === fg.session) return list[i].title || list[i].project || fg.session.slice(0, 8);
    }
    return fg.session.slice(0, 8);
  }

  // Per-terminal busy confirm for THIS file's own close paths (server contract: POST
  // /api/term/close may answer 409 {busy:true, fg} when the folder terminal being closed has
  // something running in its foreground -- closing it anyway kills that too; vt.closeTty throws
  // this as a distinguishable {busy, fg} rejection rather than a flat HTTP error, see its own
  // comment in ext_vt.js). The dashboard's twin is ext_vt.js's `_armBusyConfirm`/`_confirmFgLabel`
  // pair, but this file only reaches ext_vt.js through the vt.* seam (closeTty/killSeries/
  // peekUrl/REAP_SETTLE_MS -- see _vt()'s own comment above), never its internals, so it grows
  // its own copy of the idiom instead of calling in. Appended into `host` (reusing the exact
  // `.cr-inline-confirm`/`.cr-btn-solid`/`.cr-btn-danger`/`.cr-btn-quiet` markup the "Close all"
  // two-step confirm already renders in ext_cr_dialogs.js's renderManageTerminals) rather than a
  // new modal shell. `host` defaults to the manage-terminals dialog's own body -- the caller this
  // was written for (the row's kill button / the sweep's confirm button, both from the manage
  // dialog) -- but `_killCurrent` below passes the attached pane's own status bar instead, since
  // there's no manage dialog open when killing straight from the pane's ■ Kill button.
  // ponytail: one shared banner at the bottom of `host`, not pinned under the one busy row the way
  // the dashboard does it -- the caller (the row's kill button, the sweep's own confirm button, or
  // _killCurrent's status bar) already disables every OTHER button in the panel for exactly the
  // span this confirm is up, so a single banner reads the same for a much smaller diff. Resolves
  // false (does nothing) if `host` (or the default manage dialog) isn't on screen to append into.
  function _confirmBusyClose(t, fg, host) {
    return new Promise(function (resolve) {
      var body = host;
      if (!body) {
        var panel = document.querySelector('[data-cr-dialog="manage-terminals"]');
        body = panel && panel.querySelector(".cr-dialog-body");
      }
      if (!body) { resolve(false); return; }
      var row = document.createElement("div");
      row.className = "cr-inline-confirm";
      var msg = document.createElement("span");
      msg.textContent = _fgLabel(fg) + " is running in this terminal — close anyway? "
        + "This kills the shell and the session process.";
      var yes = document.createElement("button");
      yes.type = "button";
      yes.className = "cr-btn cr-btn-solid cr-btn-danger";
      yes.textContent = "Close anyway";
      var no = document.createElement("button");
      no.type = "button";
      no.className = "cr-btn cr-btn-quiet";
      no.textContent = "Cancel";
      function settle(v) { row.remove(); resolve(v); }
      yes.onclick = function () { settle(true); };
      no.onclick = function () { settle(false); };
      row.appendChild(msg);
      row.appendChild(yes);
      row.appendChild(no);
      body.appendChild(row);
      try { yes.focus(); } catch (e) {}
    });
  }

  function _killTerminal(t) {
    var vt = _vt();
    if (!vt) return Promise.reject(new Error("terminal support not loaded"));
    // vt.closeTty already throws on a non-2xx, so the caller's .catch sees a real failure rather
    // than a resolved promise carrying an error response.
    return vt.closeTty(t.tty, false, (t.fg && t.fg.session) || t.session).then(function (r) {
      _refreshRunningList();
      return r;
    }).catch(function (e) {
      if (!e || !e.busy) throw e;
      // Ask, then re-POST with force:true on yes -- same contract vt.closeTty documents.
      return _confirmBusyClose(t, e.fg).then(function (proceed) {
        if (!proceed) {
          // "On no -> nothing": tagged so onKill's own .catch below can tell a change of mind
          // apart from a real failure and skip the toast it would otherwise show.
          var declined = new Error("cancelled");
          declined.cancelled = true;
          throw declined;
        }
        return vt.closeTty(t.tty, true, (t.fg && t.fg.session) || t.session).then(function (r) {
          _refreshRunningList();
          return r;
        });
      });
    });
  }

  function _closeAllTerminals(terminals) {
    var vt = _vt();
    if (!vt) { showToast("Terminal support isn’t loaded on this page."); return Promise.resolve(); }
    var total = (terminals || []).length;
    // Sequential via the shared killSeries, not this file's old Promise.all: it resolves with the
    // FAILURE COUNT, so a partial failure is reported instead of silently swallowed by the
    // per-request `.catch(function () {})` that used to sit here.
    // `_confirmBusyClose` is killSeries's own `confirmBusy(t, fg)` hook (ext_vt.js's `closeAll`
    // wires its dashboard twin the same way): a busy terminal never just aborts or silently fails
    // the sweep -- it counts as a failure only if the user declines, and the sweep always moves
    // on to the next terminal regardless of the answer.
    return vt.killSeries(terminals, _confirmBusyClose).then(function (failures) {
      if (failures) showToast("Some terminals could not be closed — " + failures + " of " + total + " failed");
      else showToast("Closed all terminals — " + total + " killed");
      _repaintManage();
    });
  }

  // A pty leaves GET /api/term/list when the reader thread notices EOF, NOT when
  // POST /api/term/close returns — so repainting on the response alone redraws a row for a
  // terminal that is already dead. ext_vt.js owns that beat (REAP_SETTLE_MS); this reads it
  // rather than picking a second number. Re-opening is the repaint path: CR.dialogs.open()
  // dedupes a same-name topmost dialog into its own update(), so this refreshes the list in
  // place instead of stacking a second copy.
  function _repaintManage() {
    var vt = _vt();
    setTimeout(function () {
      // Only repaint if the manage dialog is STILL the one on screen. The user can dismiss it
      // inside the settle window, and open()'s same-name dedupe only folds into update() while
      // this dialog is topmost — otherwise it PUSHES A NEW ONE, re-opening the dialog they just
      // closed. A stale row until the next open is a far smaller sin than that.
      var d = window.CR && window.CR.dialogs;
      if (!d || typeof d.topName !== "function" || d.topName() !== "manage-terminals") return;
      _openManageDialog();
    }, (vt && vt.REAP_SETTLE_MS) || 0);
  }
  function _refreshRunningList() {
    fetch("/api/term/list").then(j).then(function (res) {
      if (!res.ok) return;
      st.running = (res.j && res.j.terminals) || [];
      if (window.ExtVT) window.ExtVT.bindRows(st.running);
      st.maxRunning = res.j && res.j.max;
      _syncBadge();
    }).catch(function () {});
  }
  function _syncBadge() {
    if (!el.badge) return;
    var n = st.running.length;
    el.badge.hidden = n === 0;
    el.badge.textContent = String(n);
  }

  // ===== renderer segmented control =========================================================
  function _setRenderer(next) {
    if (next === st.renderer) return;
    st.renderer = next;
    _syncRendererSeg();
    if (st.engineHandle && typeof st.engineHandle.setRenderer === "function") {
      st.engineHandle.setRenderer(next);
      _applyDarkTheme(st.engineHandle);   // FIX 1: setRenderer() rebuilds the engine — reapply
    }
    // Doc 05: "Switching TO xterm shows a blank pane until the next write — say so in the UI, do
    // not fake a repaint." Grid, conversely, repaints in full immediately.
    // NOTE (FIX 5): ideally this clears itself once the pty actually writes fresh output, but the
    // mountInto handle's callback contract (onStatus/onNotice/onForked — see the seam comment
    // above _attachEngine) has no "output/activity" signal, only status-text/notice/resolution
    // events — so there is no way to detect that moment without editing ext_vt.js. It stays
    // cleared only by _resetPaneChrome() or another manual renderer switch, same as before.
    el.blank.hidden = next !== "xterm";
    _updateFootnote();
  }
  function _syncRendererSeg() {
    if (!el.rendererSeg) return;
    el.rendererSeg.querySelectorAll("[data-value]").forEach(function (btn) {
      var active = btn.getAttribute("data-value") === st.renderer;
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  // ===== theme — CR's own Light/Dark, duplicated here per doc 05 (the terminal overlay covers
  // the top bar). The PTY pane itself never light-themes regardless of this toggle — see FIX 1's
  // _applyDarkTheme above for how the live engine is kept forced-dark via handle.setTheme(). =====
  function _cycleTheme() {
    if (!ctx || !ctx.theme) return;
    var cur = ctx.theme.get ? ctx.theme.get() : "dark";
    ctx.theme.set(cur === "light" ? "dark" : "light");
  }
  function _syncThemeBtn() {
    if (!el.themeBtn || !ctx || !ctx.theme) return;
    var cur = ctx.theme.get ? ctx.theme.get() : "dark";
    var icon = el.themeBtn.querySelector(".cr-emo");
    if (icon) icon.innerHTML = cur === "light" ? ico('moon') : ico('sun');
  }

  // ===== model / effort — dialogs own the picker UI; this file performs the actual inject,
  // via the SAME public route ContextBar._pickModel/_pickEffort already use directly. ========
  function _openModelDialog() {
    ctx.dialog("model", {
      current: st.modelSlot || (st.gateway === "openrouter" ? null : st.model),
      currentLabel: st.modelLabel,
      update: st.modelUpdate,
      sessionId: st.sessionId,
      ladder: st.modelLadder || modelLadder(),
      hints: st.modelHints,
      route: st.sessionId ? { name: "session.model", sid: st.sessionId } : null,
      parent: st.sessionId ? { name: "session", sid: st.sessionId } : { name: "board" },
      onPick: function (name) { _injectSlash("/model " + name, "Couldn't switch model"); },
    });
  }
  function _openEffortDialog() {
    ctx.dialog("effort", {
      current: st.effort,
      ladder: effortLadder(),
      route: st.sessionId ? { name: "session.effort", sid: st.sessionId } : null,
      parent: st.sessionId ? { name: "session", sid: st.sessionId } : { name: "board" },
      onPick: function (level) { _injectSlash("/effort " + level, "Couldn't switch effort"); },
    });
  }
  function _injectSlash(text, failLabel) {
    if (!st.tty) { showToast(failLabel + ": no terminal attached"); return; }
    post("/api/term/inject", window.ExtVT.ttyBody(st.tty, { text: text, submit: true, clear_first: true, require_claude: true }))
      .then(j).then(function (res) {
        if (res.ok && res.j && res.j.ok === true) return;
        var reason = (res.j && (res.j.error || res.j.reason)) ||
          (res.status === 404 ? "that route isn't available in this build yet" :
           res.status === 400 ? "the terminal rejected that request" :
           "the terminal didn't confirm it");
        showToast(failLabel + " — " + reason);
      }).catch(function () { showToast("Couldn't reach the server — the command wasn't sent"); });
  }

  // ===== ⧉ Copy — uses the mounted engine's real handle.copyBuffer() (see the seam comment above
  // _attachEngine) when one is attached. The selection-only fallback below is for the one case
  // where there is no engine handle at all — the classic-overlay fallback path in _openInline
  // above, which never returns a handle to this file. ==========================================
  // FIX 1: _writeClipboard()/_fallbackWriteClipboard() below reuse app.js's own
  // fallbackCopy(el, done) (app.js ~1704 — the SAME Selection+execCommand fallback
  // copyModal()/copyCode() use) instead of the bare navigator.clipboard.writeText() this
  // used to call directly, which had no fallback at all when the Clipboard API was
  // missing/denied (an insecure context, an old browser, a permission prompt dismissed).
  // fallbackCopy() Range-selects an existing DOM node's contents, and this file only ever
  // has a plain string (a copyBuffer() result or a getSelection() string) — not a node —
  // so a throwaway off-screen node carries the text into that same shared call rather
  // than reimplementing the textarea+execCommand dance a second time.
  function _fallbackWriteClipboard(text) {
    return new Promise(function (resolve, reject) {
      if (typeof fallbackCopy !== "function") { reject(new Error("no fallback available")); return; }
      var el = document.createElement("div");
      el.textContent = text;
      el.style.position = "fixed"; el.style.opacity = "0"; el.style.pointerEvents = "none";
      document.body.appendChild(el);
      fallbackCopy(el, resolve);
      document.body.removeChild(el);
    });
  }
  function _writeClipboard(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).catch(function () { return _fallbackWriteClipboard(text); });
    }
    return _fallbackWriteClipboard(text);
  }
  function _copyPane() {
    if (st.engineHandle && typeof st.engineHandle.copyBuffer === "function") {
      Promise.resolve(st.engineHandle.copyBuffer()).then(function (text) {
        if (text) return _writeClipboard(text);
      }).then(function () { showToast("Copied."); }).catch(function () { showToast("Couldn't copy."); });
      return;
    }
    var sel = window.getSelection ? window.getSelection().toString() : "";
    if (!sel) { showToast("Nothing selected to copy."); return; }
    _writeClipboard(sel).then(function () { showToast("Copied selection."); })
      .catch(function () { showToast("Couldn't copy."); });
  }

  // ===== ■ Kill — POST /api/term/close, the same SIGKILL-the-process-group route the manage
  // panel's ✕ uses. This is a REAL kill, unlike closing the terminal screen (close(), above). ===
  function _killCurrent() {
    if (!st.tty) { showToast("No terminal attached."); return; }
    var tty = st.tty;
    // the same POST /api/term/close the dashboard's manager uses — via the shared seam, never a
    // second hand-rolled copy.
    var vt = _vt();
    if (!vt) { showToast("Terminal support isn’t loaded on this page."); return; }
    function doClose(force) {
      return vt.closeTty(tty, force).then(function (r) {
        if (!r.ok) { showToast("Failed to kill terminal."); return; }
        showToast("Terminal killed.");
        close();
      });
    }
    doClose().catch(function (e) {
      if (!e || !e.busy) { showToast("Failed to reach the server: " + e); return; }
      // Same busy-confirm idiom _killTerminal uses below, but with nowhere to put it — this is
      // the attached pane's own ■ Kill button, not a row inside the manage-terminals dialog — so
      // it's appended into el.status, the status bar that holds that button, instead.
      _confirmBusyClose(null, e.fg, el.status).then(function (proceed) {
        if (!proceed) return;
        return doClose(true).catch(function (e2) { showToast("Failed to reach the server: " + e2); });
      });
    });
  }

  // The server provides the complete connected lineage, not just one fork hop.
  function _openLineageDialog() {
    if (!st.sessionId) return;
    var sid = st.sessionId;
    fetch("/api/lineage?id=" + encodeURIComponent(sid)).then(function (r) {
      if (!r.ok) throw new Error('request failed');
      return r.json();
    }).then(function (d) {
      if (!d || d.error || st.sessionId !== sid) return;
      if (ctx && typeof ctx.dialog === 'function') ctx.dialog("fork-lineage", {
        sid: sid, lineage: d,
        onOpen: function (targetSid) { if (ctx && typeof ctx.go === 'function') ctx.go("detail", targetSid); },
        route: { name: "session.lineage", sid: sid },
        parent: { name: "session", sid: sid },
      });
    }).catch(function (e) {
      showToast("Couldn’t load session lineage — " + e);
    });
  }

  // ===== header info: cwd + resume command, from the session-detail dict =====================
  function _loadHeaderInfo(sid) {
    fetch("/api/session?id=" + encodeURIComponent(sid)).then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || d.error || st.sessionId !== sid) return;
        var m = d.meta || {};
        st.cwd = m.cwd || m.project || null;
        el.cwd.textContent = st.cwd || "";
        // server-owned note, rendered verbatim (textContent); empty -> hidden
        var hn = typeof m.term_home_note === "string" ? m.term_home_note : "";
        if (el.homenote) {               // optional: never let the note break the rest of the header
          el.homenote.textContent = hn;
          el.homenote.hidden = !hn;
        }
        var resumable = isClaudeId(sid);
        if (resumable) {
          // server owns the launcher name; an explicit null (OpenRouter unconfigured) means "none to show"
          if ("resume_cmd" in m) { st.resumeCmd = m.resume_cmd; } else { st.resumeCmd = "claude --resume " + sid; }
          el.resumecmd.textContent = st.resumeCmd || "";
          el.resumecmd.hidden = !st.resumeCmd;
        } else {
          el.resumecmd.hidden = true;
        }
        _syncControlVisibility();
      }).catch(function () {});
  }
  function _syncControlVisibility() {
    var ext = termExtAllowed();   // null until the single shared probe answers: external stays hidden meanwhile
    _syncSplit(ext === true);
    if (ext === null) termExtProbe().then(_syncControlVisibility);
  }
  // Attached terminal: only the two "here" buttons hide (here:false) -- External stays reachable and the
  // caret carries the "External" label (termSplitSet's solo mode).
  function _syncSplit(ext) {
    if (!el.split) return;
    termSplitSet(el.split, { resumable: isClaudeId(st.sessionId), here: !st.attached,
      ext: ext === undefined ? termExtAllowed() === true : ext });
  }

  // ===== status bar readout ==================================================================
  function _readContextUsage(d) {
    var c = d && d.context;
    if (!c || typeof c.current !== "number" || !(c.current >= 0)) return null;
    var limit = (typeof c.limit === "number" && c.limit > 0) ? c.limit : null;
    var pct = (typeof c.pct === "number") ? c.pct : null;
    return { current: c.current, limit: limit, pct: pct };
  }
  function _applySessionData(d) {
    var meta = (d && d.meta) || {};
    // ext_vt.js owns this matcher and exports it precisely so a second copy can't drift.
    var matchLadderModel = (window.ExtVT && window.ExtVT._matchLadderModel) || function (raw) { return raw; };
    st.model = matchLadderModel(meta.model);
    // model-update-nudge: server-owned fields, read straight off the polled meta — no
    // re-derivation here, same as the ladder-match above is a heuristic FALLBACK for `model`.
    st.modelLabel = meta.model_label || null;
    st.modelUpdate = meta.model_update || null;
    st.gateway = meta.gateway || null;
    st.modelSlot = meta.model_slot || null;
    st.modelLadder = meta.model_ladder || null;
    st.modelHints = meta.model_hints || null;
    st.effort = (typeof meta.effort === "string" && meta.effort) ? meta.effort : null;
    st.ctx = _readContextUsage(d);
    st.cumulative = (d && d.tokens) ? ((d.tokens.in | 0) + (d.tokens.out | 0)) : 0;
    _syncStatusBar();
  }
  function _syncStatusBar() {
    // Model/effort only ever appear while a Claude CLI is actually foreground on this pty
    // (doc 05: "A slash command must never land on a bash prompt.") — never derived from `mode`.
    el.modelPill.hidden = !st.attached;
    el.effortPill.hidden = !st.attached;
    el.loginPill.hidden = !st.loginOk;   // server-owned `login_ok`; render only
    // Hide "Open terminal here" / "Resume terminal here" once a terminal is actually attached
    _syncSplit();
    if (st.attached) {
      // model-update-nudge: prefer the server's display label; the ladder match (st.model)
      // stays the fallback (and still drives the picker's highlight — see _openModelDialog).
      el.modelPill.textContent = "model · " + (st.modelLabel || st.model || "—") + (st.modelUpdate ? " ↑" : "");
      el.modelPill.title = st.modelUpdate ? (st.modelUpdate.label + " available") : "";
      el.modelPill.classList.toggle("has-update", !!st.modelUpdate);
      el.effortPill.textContent = "effort · " + (st.effort || "—");
    }
    var html = "";
    if (st.ctx) {
      html += '<span class="cr-term-ctxused">context ' + esc(fmtTok(st.ctx.current)) + "</span>";
      // Doc 05: "A percentage bar appears beside the context number ONLY when the tool records a
      // context limit." Claude never does, so this stays hidden for every Claude session today.
      if (st.ctx.pct !== null) {
        var pct = Math.max(0, Math.min(100, st.ctx.pct));
        html += '<span class="cr-term-ctxbarwrap"><span class="cr-term-ctxbarfill" style="width:' +
          pct + '%"></span></span><span>' + Math.round(st.ctx.pct) + "%</span>";
      }
    }
    if (st.cumulative > 0) {
      html += '<span class="cr-term-ctxcum">cumulative ' + esc(fmtTok(st.cumulative)) + "</span>";
    }
    el.ctxreadout.innerHTML = html;
    var hasAnything = st.attached || !!st.ctx || st.cumulative > 0;
    el.status.hidden = !(st.tty && hasAnything);
  }

  // ===== notice banner ========================================================================
  function _syncNotice() {
    el.notice.hidden = !st.notice;
    if (st.notice) el.noticeText.textContent = st.notice;
  }

  // ===== footnote — dynamic renderer-parity disclaimer, per doc 05's closing section ==========
  function _updateFootnote() {
    if (!el.footnote) return;
    if (st.renderer === "xterm") {
      el.footnote.textContent =
        "xterm.js — correct wide-character width and true colour; no server-backed scrollback.";
    } else {
      el.footnote.textContent =
        "Built-in grid — repaints in full on attach, server-backed scrollback; no true colour.";
    }
  }

  // ===== polling — mirrors ContextBar.start()'s own cadence/endpoints (2s, folded into ONE
  // timer), only while a terminal screen is actually open. This is the same "extra round trip
  // while a panel is active" precedent ext_vt.js's own ContextBar already established; it is not
  // a NEW per-panel poll on top of the app's main /api/session cycle. =========================
  function _startPoll() {
    _stopPoll();
    var gen = ++pollGen;
    function tick() {
      if (gen !== pollGen || !st.open || !st.sessionId) return;
      fetch("/api/session?id=" + encodeURIComponent(st.sessionId))
        .then(function (r) { return r.json(); })
        .then(function (d) { if (gen === pollGen && d && !d.error) _applySessionData(d); })
        .catch(function () {});
      if (st.tty) {
        fetch("/api/term/attached?" + window.ExtVT.ttyQuery(st.tty))
          .then(function (r) { return r.ok ? r.json() : { claude_attached: false }; })
          .then(function (jj) {
            if (gen !== pollGen) return;
            var wasAttached = st.attached;
            st.attached = !!(jj && jj.claude_attached);
            if (!wasAttached && st.attached && window.ExtVT && typeof window.ExtVT.ttySession === "function" && window.ExtVT.ttySession(st.tty) === st.sessionId && typeof window.scheduleSeen === "function") {
              var seenSid = st.sessionId;
              window.scheduleSeen(seenSid, function () { return st.open && st.attached && st.sessionId === seenSid && window.ExtVT.ttySession(st.tty) === seenSid; });
            }
            st.loginOk = !!(jj && jj.login_ok);
            _syncStatusBar();
          }).catch(function () { if (gen === pollGen) { st.attached = false; st.loginOk = false; _syncStatusBar(); } });
      }
      _refreshRunningList();
    }
    tick();
    pollTimer = setInterval(tick, 2000);
  }
  function _stopPoll() {
    pollGen++;
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  // ===== theme-change reactivity (ctx event bus, per shared contract) ========================
  // Internal bus event is 'theme:changed' (matches cr_board.js's listener) — the
  // document-level 'themechange' CustomEvent is a SEPARATE, classic-facing signal
  // (ext_vt.js depends on it) that ext_cr_boot.js still dispatches alongside this.
  function _wireThemeReactivity() {
    if (ctx && typeof ctx.on === "function") {
      ctx.on("theme:changed", _syncThemeBtn);
    }
  }

  // Close (detach, not kill — same as the ✕ button) when the whole Control Room UI is left for
  // classic — otherwise this overlay's inline engine keeps its SSE stream open indefinitely
  // after the user has navigated away from the new UI entirely.
  function _wireLifecycle() {
    if (ctx && typeof ctx.on === "function") {
      ctx.on("ui:modeChanged", function (payload) {
        if (payload && payload.mode !== "next" && st.open) close();
      });
    }
  }

  // ===== public module surface ===============================================================
  window.CR.term = {
    mount: function (rootEl, ctxIn) {
      root = rootEl;
      ctx = ctxIn;
      _build();
      _updateFootnote();
      _syncThemeBtn();
      _wireThemeReactivity();
      _wireLifecycle();
    },
    open: open,
    close: close,
    // Public entry points for the board's "Terminals" nav item and "+ New session" action
    // (cr_board.js emits 'nav:terminals' / 'session:new'; ext_cr_boot.js bridges those bus
    // events to these two methods). Thin wrappers over the same private handlers the
    // toolbar's own ☰/+ buttons already call.
    openManage: function (opts) { _openManageDialog(opts); },
    openPicker: function (mode, opts) { _openDirectoryPicker(mode === "new" ? "new" : "cwd", opts); },
    // Cheap, idempotent — called on the host's 2s poll. NOTE: the exact shape of the host-level
    // `state` object isn't specified by the shared contract beyond "cheap, idempotent"; this
    // module treats it defensively as an OPTIONAL supplement (e.g. a fresh session-list array for
    // label lookups elsewhere) and never lets its absence break anything, since this file already
    // runs its own terminal-scoped poll (see _startPoll) for everything it strictly needs.
    update: function (state) {
      if (!st.open) return;
      if (state && Array.isArray(state.sessions)) {
        // no-op placeholder: nothing in this module currently needs the session list directly,
        // but the hook is honoured so a future dialog payload (e.g. resolving a peeked terminal's
        // session title) can read it without a new contract change.
      }
    },
  };
})();

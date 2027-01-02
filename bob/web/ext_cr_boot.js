// ext_cr_boot.js — Control Room bootstrap: opt-in entry, UI-mode switch, theme
// resolution, the ctx surface every CR.* module receives, and data plumbing.
//
// Concatenated into the SAME top-level <script> as app.js and every other
// web/ext_*.js (see bob/page.py's build_page(): app.js first, then every
// ext_*.css/js sorted by filename, glued into one <style>/<script>). That means:
//   - `cur`, `sessions`, `listNow`, `termCount`, `flags`, `soundOn`, `$`, `esc`,
//     `ago`, `md`, `pick`, `track`, `poll`, `loadSide`, `toggleSound`,
//     `resolveFlag`/`delFlag`/`flagAction`, `EXT`, `SIDE_EXT` are app.js's REAL
//     globals, reachable here via the shared script scope — not a guess at
//     their shape (same note ext_launch.js/ext_run.js/ext_vt.js already carry).
//   - Everything below lives in an IIFE so a bare `const`/`let` here can't
//     collide with app.js's or another ext_*.js's top-level bindings.
//   - page.py globs files alphabetically: ext_cr_board.js sorts BEFORE this
//     file, but ext_cr_boot.js sorts BEFORE ext_cr_detail.js / ext_cr_dialogs.js
//     / ext_cr_term.js. So this file cannot assume any window.CR.* module is
//     attached yet at its own top-level execution time, in EITHER direction.
//     Fix: every module-touching action (mounting, wiring) is deferred with
//     `setTimeout(fn, 0)`, which always runs after the entire concatenated
//     <script> — every sibling file included — has finished executing.
//
// Recon note: the sibling view/dialog/terminal modules already exist on disk
// (as cr_board.js / cr_dialogs.js / cr_term.js / cr.css, pending the
// orchestrator's rename to ext_cr_*) and were read before writing this file,
// so the ctx surface below is wired to the REAL events/methods those files
// already call — not just the abstract contract in this task's brief. See the
// end-of-task report for the concrete list of mismatches found between them.

window.CR = window.CR || {};

(function () {
  'use strict';

  // ----------------------------------------------------------------------
  // Tiny event bus — ctx.on / ctx.emit
  // ----------------------------------------------------------------------
  var bus = {};
  var currentJob = null;  // Track running command job id for cr:stop
  function on(name, fn) {
    if (typeof fn !== 'function') return;
    (bus[name] = bus[name] || []).push(fn);
  }
  function emit(name, payload) {
    var fns = bus[name];
    if (!fns) return;
    fns.slice().forEach(function (fn) {
      try { fn(payload); } catch (e) { console.error('[CR] listener for', name, 'threw', e); }
    });
  }

  // ----------------------------------------------------------------------
  // Glyphs — Icon drawings now live once as <symbol id="i-*"> entries in
  // index.html's shared SVG sprite (the same sprite that already holds
  // #brandMark). Both the control room and classic dashboard draw from one
  // set, so they cannot drift. Stroke and fill come from the symbol,
  // colour from currentColor.
  // ----------------------------------------------------------------------
  function icon(name) {
    // ponytail: no class here on purpose. The pre-sprite icon() emitted a bare
    // <svg>, and every call site's layout was tuned against that; `.cr .cr-glyph`
    // sets display:block, which would silently turn inline icons into block ones.
    // Style-aware (app.js's ICON_STYLE, via its window.icoChar(name) accessor): "icons" keeps the
    // bare <svg> byte-identical to what this always emitted; "emoji"/"text" swaps in a glyph span
    // instead, tagged with data-ico so refreshIcons() below can find and re-swap it later.
    var g = (typeof window.icoChar === 'function') ? window.icoChar(name) : null;
    if (g) return '<span class="ico-glyph" data-ico="' + name + '" aria-hidden="true">' + g + '</span>';
    return '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
      '<use href="#i-' + name + '"/></svg>';
  }
  // Re-render every icon already on the page under `root` (control room builds its DOM once and
  // keeps it) after an iconstylechange. Two shapes to find: a previously-swapped glyph span
  // (tagged data-ico above) and this file's own untagged icons-style <svg> — untagged is the
  // "icons" style's byte-identical contract above, so its NAME is read back off the <use href>
  // instead of a data attribute.
  function refreshIcons(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll('span.ico-glyph[data-ico]').forEach(function (el) {
      var name = el.getAttribute('data-ico');
      if (name) { try { el.outerHTML = icon(name); } catch (e) {} }
    });
    root.querySelectorAll('svg[focusable="false"] > use[href^="#i-"]').forEach(function (u) {
      var svg = u.parentNode;
      var href = u.getAttribute('href') || '';
      if (!svg || svg.hasAttribute('data-ico')) return;
      try { svg.outerHTML = icon(href.slice(3)); } catch (e) {}
    });
  }
  document.addEventListener('iconstylechange', function () {
    if (!mounted) return;
    var root = document.getElementById('nextRoot');
    if (root) refreshIcons(root);
  });

  // ----------------------------------------------------------------------
  // Theme resolution (01-foundations.md "Theme resolution (decision 3)")
  // localStorage key/values match the doc EXACTLY: 'tracker.theme' =
  // 'auto' | 'light' | 'dark' (default 'auto'). NOTE: the task brief that
  // commissioned this file described the key as tracker.theme with values
  // light|dark|"system"; 01-foundations.md's own fenced code block (and the
  // sibling cr.css already on disk, which documents the same reasoning)
  // names the third value 'auto', not 'system' — reproducing the doc + the
  // real token file over the paraphrase, per this project's own
  // "where they disagree, the doc wins" rule.
  // ----------------------------------------------------------------------
  function getThemePref() {
    return (window.UI && UI.theme) ? UI.theme.current() : 'auto';
  }
  function setThemePref(v) {
    if (v !== 'light' && v !== 'dark' && v !== 'auto') v = 'auto';
    if (window.UI && UI.theme) UI.theme.apply(v, 'cr');
    emit('theme:changed', { theme: resolveTheme() });
  }
  function resolveTheme() {
    return (window.UI && UI.theme) ? UI.theme.resolved() : 'light';
  }

  // UI.theme (ui.js) owns the document-level work: data-theme, meta#themecolor,
  // persistence and the document 'themechange' event. CR's own entry point
  // only re-emits the internal bus event the board/detail/term modules use.
  function applyTheme() {
    if (window.UI && UI.theme) UI.theme.apply(getThemePref(), 'cr');
    emit('theme:changed', { theme: resolveTheme() });
  }

  // A theme change made in classic (or by UI.theme's own auto/OS listener)
  // reaches the CR bus here. CR-originated changes already emitted above.
  document.addEventListener('themechange', function (e) {
    if (e && e.detail && e.detail.source === 'cr') return;
    var t = e && e.detail && e.detail.theme;
    if (t !== 'light' && t !== 'dark') return;
    emit('theme:changed', { theme: t });
  });

  // ----------------------------------------------------------------------
  // UI-mode switch (02-shell-and-board.md "Mode switching")
  // UI.view (ui.js) owns the document-level work: html[data-view], the
  // data-region toggles and the 'ui:view' event. The choice itself is
  // server-owned (config.UI_VIEW); CR only reacts to that event to
  // mount/refresh itself.
  // No reload: both roots stay in the DOM, `hidden` toggles which is shown —
  // a reload would drop the terminal's open PTY streams.
  // ----------------------------------------------------------------------
  function getUiMode() {
    if (window.UI && UI.view && typeof UI.view.current === 'function') {
      return UI.view.current() === 'cr' ? 'next' : 'classic';
    }
    // The view is server-owned (config.UI_VIEW), baked into html[data-view];
    // localStorage['tracker.ui'] is no longer read (migrated to the server key).
    var d = document.documentElement;
    return (d && d.getAttribute && d.getAttribute('data-view') === 'cr') ? 'next' : 'classic';
  }
  // UI.view.set() announces the switch with a document event. In a real
  // browser that dispatch is synchronous; in the standalone harnesses
  // document.dispatchEvent is a no-op, so every boot entry point calls
  // setView() which also invokes the handler directly. The mode guard makes
  // the real-browser double call (event + direct) idempotent.
  var _lastViewMode = null;
  function onUiView(e) {
    var mode = e && e.detail && e.detail.mode === 'cr' ? 'cr' : 'classic';
    if (mode === _lastViewMode) return;
    _lastViewMode = mode;
    if (mode === 'cr') {
      // Shared overlays (#msgmodal/#diffmodal) are host chrome, not classic
      // regions, so the region toggle leaves them alone. Close a modal left
      // open in classic via the classic UI's own closers.
      if (typeof closeMsg === 'function') closeMsg();
      if (typeof closeDiff === 'function') closeDiff();
      ensureMounted();
      applyTheme();
      // "immediately triggers a data refresh rather than waiting for the next
      // poll tick" — reuse app.js's OWN fetch functions (same pollBusy/sideBusy
      // guards) instead of a second fetch loop; see the data-plumbing note below.
      if (typeof loadSide === 'function') loadSide();
      if (typeof cur !== 'undefined' && cur && typeof poll === 'function') poll();
      showView(state.view);
    }
    // CR's internal bus keeps its pre-S4 names ('next'|'classic');
    // ext_cr_term.js's ui:modeChanged consumer keys off 'next'.
    emit('ui:modeChanged', { mode: mode === 'cr' ? 'next' : 'classic' });
  }
  document.addEventListener('ui:view', onUiView);

  function setView(mode) {
    mode = mode === 'cr' ? 'cr' : 'classic';
    if (window.UI && UI.view && typeof UI.view.set === 'function') UI.view.set(mode);
    onUiView({ detail: { mode: mode } });
  }

  // ----------------------------------------------------------------------
  // View containers + navigation — ctx.go('board' | 'detail', sessionId)
  // ----------------------------------------------------------------------
  var state = { view: 'board', sid: '' };
  var els = {};
  // Last non-Help view, so Back from a #help route returns where the user was
  // (the previous hash is a real history entry — plan §4.3).
  var lastNonHelpView = 'board';

  // STRUCTURAL FIX (app shell disappearing in detail): `els.shell` is the ONE
  // element handed to CR.board.mount() — board now builds the rail + top bar
  // (persistent, never hidden) plus all three content slots inside it. This
  // file no longer builds #cr-view-board/#cr-view-detail itself; it fetches
  // the real slot nodes back from CR.board.viewSlots() in ensureMounted()
  // below, once board has actually mounted. `els.shell` carries the `cr-view`
  // class so it gets the SAME flex:1 sizing (ext_cr_boot.css) the old
  // top-level view slots relied on — board.mount() only adds its OWN
  // `tracker-next cr-app` classes on top, it never clears existing ones.
  function buildRoots() {
    var root = document.getElementById('nextRoot');
    if (!root || els.shell) return;
    els.shell = document.createElement('div');
    els.shell.id = 'cr-shell';
    els.shell.className = 'cr-view';
    els.dialogsRoot = document.createElement('div');
    els.dialogsRoot.id = 'cr-dialogs-root';
    els.termRoot = document.createElement('div');
    els.termRoot.id = 'cr-term-root';
    root.appendChild(els.shell);
    root.appendChild(els.dialogsRoot);
    root.appendChild(els.termRoot);
  }

  // Unchanged logic — still just toggles `hidden` on the two/three view slots
  // for the current view. What changed is WHICH elements els.viewBoard /
  // els.viewSessions / els.viewDetail refer to: they're now the inner content
  // slots CR.board built inside the persistent shell (see ensureMounted),
  // never the shell itself — so the rail + top bar are never touched here.
  function slotForView(view) {
    return view === 'board' ? els.viewBoard
      : view === 'sessions' ? els.viewSessions
      : view === 'detail' ? els.viewDetail
      : view === 'insights' ? els.viewInsights : els.viewHelp;
  }

  function hintView(view) {
    if (window.CR && CR.help && typeof CR.help.hint === 'function') {
      try { CR.help.hint(view, slotForView(view)); } catch (e) {}
    }
  }

  function rehintCurrent() { hintView(state.view); }

  function showView(view) {
    view = (view === 'detail') ? 'detail'
      : (view === 'sessions') ? 'sessions'
      : (view === 'insights') ? 'insights'
      : (view === 'help') ? 'help'
      : (view === 'plans') ? 'plans' : 'board';
    state.view = view;
    if (view !== 'help') lastNonHelpView = view;
    if (els.viewBoard) els.viewBoard.hidden = (view !== 'board');
    if (els.viewSessions) els.viewSessions.hidden = (view !== 'sessions');
    if (els.viewDetail) els.viewDetail.hidden = (view !== 'detail');
    if (els.viewInsights) els.viewInsights.hidden = (view !== 'insights');
    if (els.viewHelp) els.viewHelp.hidden = (view !== 'help');
    if (els.viewPlans) els.viewPlans.hidden = (view !== 'plans');
    // First-visit hints are P4. The manifest may still be loading on the
    // first showView, so register a one-shot re-hint that HELP.setData runs
    // when /api/help arrives; the landing view gets its hint without a
    // second navigation.
    hintView(view);
    if (window.CR && CR.help) CR.help.onData = rehintCurrent;
    // The URL follows the view. Router-driven renders are suppressed, so this
    // only fires for real navigation (a click, UI.nav, a view switch).
    if (window.UI && UI.route && typeof UI.route.sync === 'function') {
      var route = null;
      if (view === 'board') route = { name: 'board' };
      else if (view === 'sessions') {
        var q = '';
        try { q = (typeof uiState !== 'undefined' && uiState.get) ? (uiState.get('query', '') || '') : ''; } catch (e) {}
        route = { name: 'sessions' };
        if (q) route.q = q;
      } else if (view === 'detail') {
        if (state.sid) route = { name: 'session', sid: state.sid };
      } else if (view === 'insights') route = { name: 'insights' };
      else if (view === 'plans') {
        var tab = 'plans';
        try { tab = (typeof uiState !== 'undefined' && uiState.get) ? (uiState.get('plansTab', 'plans') || 'plans') : 'plans'; } catch (e2) {}
        route = { name: tab === 'artifacts' ? 'plans.artifacts' : 'plans' };
      } else if (view === 'help') route = { name: 'help' };
      if (route) UI.route.sync(route);
    }
  }

  // A sessions search is a filter: it replaces the current entry rather than
  // adding one per keystroke-settled query. Other views keep their own URL.
  try {
    if (typeof uiState !== 'undefined' && uiState && typeof uiState.subscribe === 'function') {
      uiState.subscribe(function (key, value) {
        if (key !== 'query' || state.view !== 'sessions') return;
        if (!(window.UI && UI.route && typeof UI.route.sync === 'function')) return;
        var route = { name: 'sessions' };
        if (value) route.q = value;
        UI.route.sync(route, { replace: true });
      });
    }
  } catch (e) {}

  function go(view, sessionId) {
    if (sessionId) {
      state.sid = sessionId;
      // Reuses app.js's own pick(): sets #sid, restarts the shared 2s poll
      // (`track()`), persists localStorage.sid — the SAME session tracking
      // classic uses, so switching UI mode never loses "what am I looking at".
      if (typeof pick === 'function') pick(sessionId);
      emit('session:selected', { id: sessionId });
    }
    showView(view);
    if (typeof window.scheduleSeen === 'function') {
      var visibleSid = view === 'detail' ? state.sid : null;
      window.scheduleSeen(visibleSid, function () { return getUiMode() === 'next' && state.view === 'detail' && state.sid === visibleSid; });
    }
    if (view === 'insights' && window.CR.insights && typeof window.CR.insights.load === 'function') window.CR.insights.load();
    if (view === 'plans' && window.CR.plans && typeof window.CR.plans.load === 'function') window.CR.plans.load();
    if (view === 'help') {
      if (window.CR && CR.help && typeof CR.help.load === 'function') CR.help.load();
      if (window.CR && CR.help && typeof CR.help.route === 'function') CR.help.route();
    } else if (view === 'board' || view === 'sessions') {
      if (typeof loadSide === 'function') loadSide();
    } else if (state.sid && typeof poll === 'function') {
      poll();
    }
    emit('view:changed', { view: view, id: state.sid });
  }

  // ----------------------------------------------------------------------
  // ctx.terminals.count() — REQUIRED by cr_board.js's Terminals pill (its own
  // comment: "ctx has no terminal-count accessor ... left blank rather than
  // fabricated"). `open` rides the EXISTING X-Server-Now-style header
  // (X-Term-Count, already parsed into app.js's `termCount` global on every
  // 5s /api/list poll — zero extra cost). `total` is config.MAX_TERMS, which
  // has no header exposure; the only place it's served is GET /api/term/list's
  // body (an EXISTING endpoint ext_vt.js/ext_launch.js/cr_term.js already
  // call the same way). NOTE: this is the one deliberate exception to "no new
  // round-trips" in this file — a SINGLE one-time fetch of an existing route
  // to learn a static config value, cached forever after, never a poll.
  // ----------------------------------------------------------------------
  var termsMax = null;
  // Fix 2e — Config's "Terminal enabled" row hardcoded `restartFlag(true)`, showing a
  // confident "on" no matter the real BOB_TERMINAL value. There is no dedicated
  // route for this, but term_gate.guard() (the SAME gate GET /api/term/list already runs
  // first) 403s with a distinguishable error when config.TERMINAL is off ("...unset
  // BOB_TERMINAL or set it to anything other than 0" — term_gate.py) versus when
  // terminal IS enabled but this server needs BOB_AUTH to use it off-loopback
  // ("...needs BOB_AUTH"). So this SAME one-shot probe also resolves terminalEnabled:
  // true on 200, false when the error names BOB_TERMINAL, else 'unknown' (a network
  // failure, an auth-gate 403, or anything not confidently one of the first two) — never
  // a guessed true/false. No new request is added; this reuses the max-terms probe.
  var termEnabled = null; // null (not yet resolved) | true | false | 'unknown'
  function fetchTermsMax() {
    if (termsMax !== null || typeof fetch !== 'function') return;
    fetch('/api/term/list').then(function (r) {
      return r.json().catch(function () { return null; }).then(function (j) { return { ok: r.ok, j: j }; });
    }).then(function (res) {
      if (res.ok && res.j) {
        if (typeof res.j.max === 'number') termsMax = res.j.max;
        termEnabled = true;
      } else {
        var errText = (res.j && res.j.error) || '';
        termEnabled = /BOB_TERMINAL/.test(errText) ? false : 'unknown';
      }
    }).catch(function () { termEnabled = 'unknown'; });
  }

  // ----------------------------------------------------------------------
  // Fix 2b — Config's "Poll interval" row (1s / 2s / 5s) wrote `cr.pollIntervalMs`
  // but nothing read it. This is the SAME `poll()`/`timer` loop app.js's track()
  // already runs for the open session's /api/session detail poll (2s default) — the
  // project's hard rule keeps 2s the default, so readPollMs() falls back to it for
  // anything unset or outside the doc's allowed values. Re-arming the existing
  // `timer` at the chosen cadence (instead of adding a second loop) keeps one
  // interval alive. Both list and detail slow down while the update stream is open.
  // ----------------------------------------------------------------------
  function readPollMs() {
    var v;
    try { v = JSON.parse(localStorage.getItem('cr.pollIntervalMs') || 'null'); } catch (e) { v = null; }
    return (v === 1000 || v === 5000) ? v : 2000;
  }
  function applyPollPref() {
    if (typeof timer === 'undefined' || !timer || !cur || typeof poll !== 'function') return;
    clearInterval(timer);
    timer = setInterval(poll, eventStreamOpen ? LIST_STREAM_POLL_MS : readPollMs());
  }
  function applyStreamIntervals() {
    applyPollPref();
    if (typeof sideTimer !== 'undefined' && sideTimer && typeof sideTick === 'function') {
      clearInterval(sideTimer);
      lastListTick = Date.now();
      sideTimer = setInterval(sideTick, eventStreamOpen ? LIST_STREAM_POLL_MS : LIST_POLL_MS);
    }
  }
  var events = null;
  var cfgSeen = null;
  var listSeen = null, modelsSeen = null;
  function eventVisibility() {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
      if (events) { events.close(); events = null; }
      if (eventStreamOpen) { eventStreamOpen = false; applyStreamIntervals(); }
      if (typeof document !== 'undefined' && document.dispatchEvent) document.dispatchEvent(new CustomEvent('bob:models:stream', { detail: { open: false } }));
      return;
    }
    if (events || typeof EventSource === 'undefined') return;
    try {
      var source = events = new EventSource('/api/events');
      source.onopen = function () {
        if (events !== source) return;
        eventStreamOpen = true;
        applyStreamIntervals();
        loadSide();
        if (cur) poll();
        if (typeof document !== 'undefined' && document.dispatchEvent) document.dispatchEvent(new CustomEvent('bob:models:stream', { detail: { open: true } }));
      };
      source.addEventListener('v', function (ev) {
        if (events !== source) return;
        // One payload drives the sidebar/detail polls (when `list` moves), the config
        // readers (when `cfg` moves) and the model picker (when `models` moves) -- each
        // gated on its own counter, so a change never forces an unrelated refetch.
        var data = null;
        try { data = JSON.parse(ev && ev.data); } catch (e) { data = null; }
        var listMoved = false, modelsMoved = false, cfgMoved = false;
        if (data && typeof data === 'object') {
          if (typeof data.list === 'number') {
            if (listSeen !== null && data.list !== listSeen) listMoved = true;
            listSeen = data.list;
          }
          if (typeof data.cfg === 'number') {
            if (cfgSeen !== null && data.cfg !== cfgSeen) cfgMoved = true;
            cfgSeen = data.cfg;
          }
          if (typeof data.models === 'number') {
            if (modelsSeen !== null && data.models !== modelsSeen) modelsMoved = true;
            modelsSeen = data.models;
          }
        }
        if (cfgMoved) {
          emit('config:changed', { cfg: cfgSeen });
          if (typeof window.explainTargetRefresh === 'function') window.explainTargetRefresh();
        }
        // The Plans index refreshes from this same stream (no second EventSource / poller):
        // ext_plans.js listens for `events:v` and reads the payload's `plans` counter and `sessions`.
        emit('events:v', data);
        // Only a moved list (or an unparseable payload, as before) refetches the sidebar/detail.
        if (listMoved || data === null) {
          loadSide();
          if (cur) poll();
        }
        if (modelsMoved) {
          if (typeof document !== 'undefined' && document.dispatchEvent) document.dispatchEvent(new CustomEvent('bob:models:changed', { detail: { n: data.models } }));
        }
      });
      source.onerror = function () {
        if (events !== source || !eventStreamOpen) return;
        eventStreamOpen = false;
        applyStreamIntervals();
        if (typeof document !== 'undefined' && document.dispatchEvent) document.dispatchEvent(new CustomEvent('bob:models:stream', { detail: { open: false } }));
      };
    } catch (e) { events = null; eventStreamOpen = false; }
  }
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', eventVisibility);
  eventVisibility();
  // track() (app.js) always re-arms `timer` at its own hardcoded 2000ms — reused
  // as-is (not forked) and just re-applied afterward, so a chosen cadence survives a
  // session switch instead of resetting to the default every time you pick a session.
  var _origTrack = (typeof track === 'function') ? track : null;
  if (_origTrack) {
    track = function () {
      _origTrack();
      applyPollPref();
    };
  }
  on('cr:pref', function (payload) {
    if (payload && payload.key === 'cr.pollIntervalMs') applyPollPref();
  });

  // ----------------------------------------------------------------------
  // ctx.dialog(name, payload) — cr_term.js calls this as a plain ctx method
  // (`ctx.dialog("config", {})`); cr_dialogs.js listens for it as a BUS event
  // (`ctx.on('dialog:open', ...)`). Bridge both: the method just emits.
  // ----------------------------------------------------------------------
  function dialog(name, payload) {
    emit('dialog:open', { name: name, data: payload });
  }

  // ----------------------------------------------------------------------
  // ctx.fmt — thin formatting reuse, never a re-derived threshold (LIVE stays
  // server-owned; this only reuses app.js's existing "N ago" string builder).
  // ----------------------------------------------------------------------
  var fmt = {
    relTime: function (sec) {
      return (typeof ago === 'function') ? ago(sec) : Math.max(0, Math.round(sec)) + 's ago';
    }
  };
  // ctx.markdown — dialogs.js's own comment names this as a REQUIRED ADDITION
  // ("ctx.markdown(text) -> HTMLElement ... every consumer should call the
  // SAME implementation rather than fork a second one"); it is not actually
  // called anywhere yet, but wiring it now means the detail module (doc 03,
  // not yet on disk) gets it for free instead of a second markdown-lite fork.
  // Reuses app.js's OWN `md()` (the narration/prompt renderer), not a new one.
  function markdown(text) {
    var d = document.createElement('div');
    d.innerHTML = (typeof md === 'function') ? md(text || '') : esc(text || '');
    return d;
  }

  // ----------------------------------------------------------------------
  // The ctx object every CR.* module's mount(rootEl, ctx) receives.
  // ----------------------------------------------------------------------
  var ctx = {
    on: on,
    emit: emit,
    go: go,
    // `resolved` reuses boot.js's OWN resolveTheme() (live matchMedia read,
    // never a stale snapshot) — cr_board.js's theme control calls this rather
    // than forking a second resolution formula (see the report).
    theme: { get: getThemePref, set: setThemePref, resolved: resolveTheme },
    icon: icon,
    // Server-decided read-only view (app.js's trackerReadOnly, from /api/list's X-Read-Only header).
    readOnly: function () { return typeof trackerReadOnly !== 'undefined' && !!trackerReadOnly; },
    dialog: dialog,
    markdown: markdown,
    fmt: fmt,
    terminals: {
      count: function () {
        return {
          open: (typeof termCount === 'number') ? termCount : 0,
          total: (termsMax !== null) ? termsMax : (typeof sessions !== 'undefined' ? sessions.length : 0)
        };
      }
    }
  };

  // ----------------------------------------------------------------------
  // Cross-module bridge events. These are the ACTUAL events cr_board.js /
  // cr_term.js emit (verified by reading both files, not guessed from the
  // abstract brief) that nothing else in the codebase currently handles.
  // ----------------------------------------------------------------------
  // (The "back to classic" handler was removed with the "Classic dashboard"
  // topbar button — the view is now picked in Config → Interface → View.)
  // A view switch made in another tab re-reads /api/config and applies UI_VIEW.
  on('config:changed', function () { applyServerUiView(); });

  // Setup and Help (decision 4). The screen lives in ext_zzz_help.js; if that
  // file failed to load, say so rather than leaving the entry dead.
  function helpLoadFailed() {
    var msg = { title: 'Setup and Help failed to load' };
    try { if (window.UI && UI.toast) { UI.toast(msg); return; } } catch (e) {}
    try { if (typeof window.toast === 'function') { window.toast(msg); return; } } catch (e) {}
  }
  function helpOpen(payload) {
    if (window.CR && CR.help && typeof CR.help.open === 'function') CR.help.open(payload || {});
    else helpLoadFailed();
  }
  on('open:help', helpOpen);

  // `?` context: the Config section when Config is topmost, the terminal
  // concept when the terminal overlay is open, else the current view.
  function configTopmost() {
    return !!(window.CR && CR.dialogs && typeof CR.dialogs.topName === 'function' &&
      CR.dialogs.topName() === 'config');
  }
  function configHelpTopic() {
    var panel = document.querySelector ? document.querySelector('.cr-dialog-config') : null;
    var topic = panel && panel.getAttribute ? panel.getAttribute('data-help-topic') : null;
    return topic || 'config:interface';
  }
  function terminalOverlayOpen() {
    return !!(document.querySelector && document.querySelector('.cr-term-overlay.is-open'));
  }
  function currentHelpTopic() {
    if (configTopmost()) return configHelpTopic();
    if (terminalOverlayOpen()) return 'concept:terminal';
    return 'view:' + (state.view || 'board');
  }
  function helpOpensInSecondTab() {
    return configTopmost() || terminalOverlayOpen();
  }
  function helpTypingTarget(e) {
    var t = e && e.target;
    if (!t) return false;
    if (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable) return true;
    try { if (t.closest && t.closest('.xterm, #cr-term-root')) return true; } catch (err) {}
    var root = document.getElementById ? document.getElementById('cr-term-root') : null;
    return !!(root && root.contains && t !== root && root.contains(t));
  }
  // The one global `?` binding (the board's old board-only one is deleted).
  document.addEventListener('keydown', function (e) {
    if (e.key !== '?') return;
    if (helpTypingTarget(e)) return;
    if (getUiMode() !== 'next') return;
    e.preventDefault();
    var payload = { topic: currentHelpTopic() };
    if (helpOpensInSecondTab()) payload.newTab = true;
    helpOpen(payload);
  });
  // Fix 2e: Config's payload contract (cr_dialogs.js's own doc-comment on renderConfig)
  // says the caller supplies `payload.server` from data it already has — this used to
  // pass {} always, so every server-backed row silently fell to its hardcoded fallback.
  // Only pass what this file has genuinely already learned (via fetchTermsMax's single
  // /api/term/list probe); every other field is left undefined on purpose so its row
  // renders its own honest fallback instead of a second guess made here.
  on('open:config', function (p) {
    var payload = { server: { terminalEnabled: termEnabled, maxTerms: termsMax } };
    if (p && p.section) payload.section = p.section;
    if (p && p.show) payload.show = String(p.show);
    payload.route = { name: 'config', section: payload.section || 'Interface', show: payload.show || '' };
    payload.parent = { name: 'board' };
    dialog('config', payload);
  });

  on('open:flags', function () {
    var payload = buildFlagsPayload();
    payload.route = { name: 'flags' };
    payload.parent = { name: 'board' };
    dialog('flags', payload);
  });

  on('toggle:notifications', function () {
    // Reuses the SAME `soundOff` localStorage key + toggleSound()/checkCompletions()
    // machinery classic's bell already drives — one notification setting for the
    // whole app, not a second parallel on/off no code actually reads.
    if (typeof toggleSound === 'function') {
      toggleSound();
      emit('notify', { text: 'Notification sound: ' + (typeof soundOn !== 'undefined' && soundOn ? 'on' : 'off') });
    }
  });

  on('terminal:open', function (payload) {
    var id = payload && payload.id;
    if (id && window.CR.term && typeof window.CR.term.open === 'function') {
      window.CR.term.open(id, { mode: 'cwd' });
    } else {
      emit('notify', { text: 'Terminal isn’t available right now.' });
    }
  });

  on('nav:terminals', function () {
    // cr_term.js exports openManage() on CR.term for exactly this bridge (see
    // ext_cr_term.js's public module surface) — guarded in case term failed to
    // mount, so this degrades honestly instead of throwing.
    var term = window.CR.term;
    if (term && typeof term.openManage === 'function') { term.openManage(); }
    else { emit('notify', { text: 'Managing terminals from here isn’t wired up yet.' }); }
  });

  on('session:new', function () {
    // cr_term.js exports openPicker(mode) on CR.term for exactly this bridge
    // (see ext_cr_term.js's public module surface).
    var term = window.CR.term;
    if (term && typeof term.openPicker === 'function') { term.openPicker('new'); }
    else { emit('notify', { text: 'Starting a new session from here isn’t wired up yet — use the classic dashboard’s "+ New Claude session" for now.' }); }
  });

  // ----------------------------------------------------------------------
  // Drill-down pop-outs — cr_detail.js opens 'file-diff'/'command-output'/
  // 'agent-transcript'/'shell-tail' with only an id (no content); cr_dialogs.js
  // renders a loading state and emits 'cr:drill-request' ({kind, sessionId,
  // arg}) asking someone to fetch the real content and re-open the SAME dialog
  // name (its open() upgrades a same-name dialog in place via the builder's
  // own `update`). This is the "someone" — using the EXISTING drill routes,
  // no new endpoints. Response shapes reverse-engineered from app.js's own
  // classic modals (openDiff/openCmd/openShell/openAgent), which already
  // consume these same routes successfully.
  // ----------------------------------------------------------------------
  var DRILL_DIALOG_NAME = { diff: 'file-diff', output: 'command-output', agent: 'agent-transcript', shell: 'shell-tail' };
  var DRILL_URL = {
    diff: function (sid, arg) { return '/api/diff?id=' + encodeURIComponent(sid) + '&ref=' + encodeURIComponent(arg || ''); },
    output: function (sid, arg) { return '/api/output?id=' + encodeURIComponent(sid) + '&cmd=' + encodeURIComponent(arg || ''); },
    agent: function (sid, arg, payload) {
      var params = '';
      if (payload.full) {
        params += '&full=1';
        if (payload.from != null) params += '&from=' + encodeURIComponent(payload.from);
        if (payload.at != null) params += '&at=' + encodeURIComponent(payload.at);
      }
      return '/api/agent?id=' + encodeURIComponent(sid) + '&agent=' + encodeURIComponent(arg || '') + params;
    },
    shell: function (sid, arg) { return '/api/shell?id=' + encodeURIComponent(sid) + '&shell=' + encodeURIComponent(arg || ''); },
  };
  // Turns one edit-op's unified-diff text (op.diff, e.g. "+foo\n-bar\n baz") into
  // the {type:'add'|'del'|null, no, text}[] shape cr_dialogs.js's diffLineRow()
  // renders. Hunk/file headers (@@, +++, ---) are dropped, matching app.js's own
  // _afterLines() filter for the same raw text.
  function parseDiffOpLines(diffText) {
    var out = [];
    (diffText || '').split('\n').forEach(function (l) {
      if (/^(@@|\+\+\+|---)/.test(l)) return;
      var type = null, text = l;
      if (l.charAt(0) === '+') { type = 'add'; text = l.slice(1); }
      else if (l.charAt(0) === '-') { type = 'del'; text = l.slice(1); }
      else if (l.charAt(0) === ' ') { text = l.slice(1); }
      out.push({ type: type, no: out.length + 1, text: text });
    });
    return out;
  }
  var matchedEditSeq = 0;
  on('cr:drill-request', drillRequest);
  function drillRequest(payload) {
    var kind = payload && payload.kind;
    var name = DRILL_DIALOG_NAME[kind];
    var urlFn = DRILL_URL[kind];
    if (!name || !urlFn || typeof fetch !== 'function') return;
    var sid = payload.sessionId, arg = payload.arg;
    // A drill request for any session other than the one selected is stale (switched away).
    if (typeof cur !== 'undefined' && sid !== cur) return;
    // The agent map asks via reply:'agent-map' and gets its answer through CR.dialogs.update, never a new dialog.
    var toMap = payload.reply === 'agent-map';
    var options = payload.routeOptions || {};
    var routeAtStart = payload.operation && UI.route.current();
    var editSeq = payload.operation && ++matchedEditSeq;
    function out(x) {
      if (payload.operation) {
        if (editSeq !== matchedEditSeq || !UI.route.same(routeAtStart, UI.route.current())) return;
        if (x.error) { UI.toast(x.error); return; }
      }
      if (toMap) {
        if (window.CR && window.CR.dialogs && typeof window.CR.dialogs.update === 'function') {
          window.CR.dialogs.update(Object.assign({ kind: 'agent-detail', sid: sid, aid: arg, seq: payload.seq }, x));
        }
        return;
      }
      dialog(name, Object.assign({ sessionId: sid }, options, x));
    }
    return sessJSON(urlFn(sid, arg, payload)).then(function (d) {
      if (d === STALE) return;
      if (!d || d.error) { out({ error: (d && d.error) || 'not found', code: d && d.code }); return; }
      if (toMap) { out({ detail: d }); return; }
      if (kind === 'diff') {
        var ops = d.ops || [];
        var op = payload.operation ? ops.find(function (row) { return row.id === payload.operation; }) : ops[ops.length - 1];
        if (!op && payload.operation) {
          out({ error: 'That edit is no longer in this session’s log.' });
          return;
        }
        var lines = op ? parseDiffOpLines(op.diff) : [];
        var adds = 0, dels = 0;
        lines.forEach(function (l) { if (l.type === 'add') adds++; else if (l.type === 'del') dels++; });
        // The recorded op is only the edit's snippet. Fetch the real file too so the
        // pop-out can anchor the after-text and offer GitHub-style up/down context
        // expansion, exactly like classic openDiff (app.js). The file is a bonus:
        // a tunnel 403 / error / stale selection still opens the diff, without bars.
        var diffPayload = {
          path: d.file || payload.path || '', lines: lines, additions: adds, deletions: dels,
          diff: op ? op.diff : '', fileText: null,
        };
        function openDiffPopout(ft) {
          var p = {}; for (var k in diffPayload) p[k] = diffPayload[k];
          p.fileText = ft;
          out(p);
        }
        try {
          sessJSON('/api/file?id=' + encodeURIComponent(sid) + '&ref=' + encodeURIComponent(arg || '')).then(function (r) {
            if (r === STALE) return;
            openDiffPopout(r && !r.error ? (r.content || '') : null);
          }).catch(function () { openDiffPopout(null); });
        } catch (e) { openDiffPopout(null); }
      } else if (kind === 'output' || kind === 'shell') {
        dialog(name, { text: d.out || '(no output captured)', sessionId: sid });
      } else { // agent
        dialog(name, { text: d.narration || '(no narration recorded)', sessionId: sid });
      }
    }).catch(function () {
      out({ error: 'couldn’t reach the server' });
    });
  }

  // ----------------------------------------------------------------------
  // Rename — the ONLY write cr_dialogs.js's rename dialog performs is emitting
  // 'cr:rename' on the bus (per its own "NOTE" comment); this bridges it to the
  // EXISTING POST /api/title route, the same one classic's renameSession()
  // already uses, then refreshes via the shared poll loops (no second fetch
  // loop introduced).
  // ----------------------------------------------------------------------
  on('cr:rename', function (payload) {
    var sid = payload && payload.sessionId;
    if (!sid || typeof fetch !== 'function') return;
    fetch('/api/title', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session: sid, title: payload.title || '' }),
    }).then(function (r) {
      var ok = r.ok;
      return r.json().catch(function () { return {}; }).then(function (body) {
        return { ok: ok, body: body || {} };
      });
    }).then(function (res) {
      var ok = res.ok;
      // title-local-only nudge: `synced` (server-owned) says whether /rename was
      // typed into the attached Claude CLI. When it wasn't, the note that
      // meta.title_local_only drives (ext_cr_detail.js's paintTitleNote) already
      // says so on the next poll -- no extra toast needed for that case.
      var synced = ok && res.body && res.body.synced === true;
      emit('notify', { text: ok ? (synced ? 'Renamed — and synced to Claude too.' : 'Renamed.') : 'Couldn’t rename that session.' });
      if (typeof loadSide === 'function') loadSide();
      if (ok && typeof cur !== 'undefined' && sid === cur && typeof poll === 'function') poll();
    }).catch(function () {
      emit('notify', { text: 'Couldn’t reach the server — the rename wasn’t saved.' });
    });
  });

  // ----------------------------------------------------------------------
  // Detail-view actions — cr_detail.js only ever emits an intent + a payload,
  // never touches fetch()/DOM itself (its own contract rule); this is where
  // each of those intents meets an EXISTING route or classic helper, per the
  // same "server owns the write, this file bridges it" pattern as cr:rename
  // and cr:drill-request above. No second poll loop: every branch refreshes
  // through loadSide()/poll(), the same two loops app.js already runs.
  // ----------------------------------------------------------------------

  // Pin / unpin from the detail view — cr_detail.js's own "toggle-pin" click
  // case already flips its local session.pinned optimistically (its own
  // paintPinButton) and never calls fetch() itself (this file's own
  // "cr_detail.js only ever emits an intent" contract, same as cr:rename just
  // above); this bridges it to the SAME POST /api/pin route classic's
  // togglePin() (app.js) and the rail's toggleSessionPin() (ext_cr_board.js,
  // not ours to edit) already write through -- a third caller of one route,
  // not a second pin store. loadSide() refreshes the sidebar's own pinned
  // section and (via SIDE_EXT.push) the rail; poll() refreshes this exact
  // session's own detail dict so a failed write self-corrects on the header
  // instead of leaving the optimistic flip stuck.
  on('cr:pin-toggle', function (payload) {
    var sid = payload && payload.sessionId;
    if (!sid || typeof fetch !== 'function') return;
    var pinned = !!(payload && payload.pinned);
    fetch('/api/pin', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session: sid, pinned: pinned }),
    }).then(function (r) { return r.ok; }).then(function (ok) {
      emit('notify', { text: ok ? (pinned ? 'Pinned.' : 'Unpinned.') : 'Couldn’t update the pin.' });
      if (typeof loadSide === 'function') loadSide();
      if (ok && typeof cur !== 'undefined' && sid === cur && typeof poll === 'function') poll();
    }).catch(function () {
      emit('notify', { text: 'Couldn’t reach the server — the pin wasn’t saved.' });
    });
  });

  // Flag an issue — same POST /api/flags body shape as classic's addFlag(),
  // just sourced from the payload's sessionId instead of the global `cur`
  // (the detail view can flag a session that isn't the currently-tracked
  // one). `project` is looked up from the SAME `sessions` list addFlag()
  // reads from, not re-derived.
  on('cr:flag-create', function (payload) {
    var sid = payload && payload.sessionId;
    var note = ((payload && payload.note) || '').trim();
    if (!sid || !note || typeof fetch !== 'function') return;
    var sess = (typeof sessions !== 'undefined' && Array.isArray(sessions)) ? sessions : [];
    var s = null;
    for (var i = 0; i < sess.length; i++) { if (sess[i].id === sid) { s = sess[i]; break; } }
    fetch('/api/flags', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session: sid, project: (s && s.project) || '', note: note, context: payload.context || '' }),
    }).then(function (r) { return r.ok; }).then(function (ok) {
      emit('notify', { text: ok ? 'Flag added.' : 'Couldn’t add that flag.' });
      if (typeof loadFlags === 'function') loadFlags();
    }).catch(function () {
      emit('notify', { text: 'Couldn’t reach the server — the flag wasn’t saved.' });
    });
  });

  // Queue a note — same POST /api/notes body shape as classic's addNote();
  // the payload always carries fresh text (never an index into an existing
  // queued note), so this is the create route, not /api/notes/push.
  on('cr:note-push', function (payload) {
    var sid = payload && payload.sessionId;
    var text = ((payload && payload.text) || '').trim();
    if (!sid || !text || typeof fetch !== 'function') return;
    return fetch('/api/notes', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session: sid, text: text, scope: payload.scope || 'session', expires: payload.expires || '', pushed: !payload.scope || payload.scope === 'session' }),
    }).then(function (r) { return r.ok; }).then(function (ok) {
      emit('cr:note-result', {sessionId:sid, composer:payload.composer, text:text, ok:ok});
      emit('notify', { text: ok ? (payload.scope && payload.scope !== 'session' ? 'Reminder saved.' : 'Note queued.') : 'Couldn’t add that note.' });
      if (typeof loadSide === 'function') loadSide();
      if (ok && typeof cur !== 'undefined' && sid === cur && typeof poll === 'function') poll();
    }).catch(function () {
      emit('cr:note-result', {sessionId:sid, composer:payload.composer, text:text, ok:false});
      emit('notify', { text: 'Couldn’t reach the server — the note wasn’t saved.' });
    });
  });

  // Remove a queued note — same POST /api/notes/delete body shape as
  // classic's removeNote().
  on('cr:note-remove', function (payload) {
    var sid = payload && payload.sessionId;
    var idx = payload && payload.index;
    if (!sid || typeof idx !== 'number' || typeof fetch !== 'function') return;
    fetch('/api/notes/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session: sid, id: payload.id || null, scope: payload.scope || 'session', index: idx, text: payload.text, pushed: !!payload.pushed }),
    }).then(function (r) { return { ok: r.ok, moved: r.status === 409 }; }).then(function (res) {
      var ok = res.ok;
      emit('notify', { text: ok ? 'Note removed.' : res.moved ? 'Notes changed — list refreshed' : 'Couldn’t remove that note.' });
      if (res.moved && typeof cur !== 'undefined' && sid === cur && typeof poll === 'function') poll();
      if (typeof loadSide === 'function') loadSide();
      if (ok && typeof cur !== 'undefined' && sid === cur && typeof poll === 'function') poll();
    }).catch(function () {
      emit('notify', { text: 'Couldn’t reach the server — the note wasn’t removed.' });
    });
  });

  [['cr:note-pause','/api/notes/pause'],['cr:note-move','/api/notes/move'],
   ['cr:note-now','/api/notes/send-now'],['cr:note-cancel','/api/notes/push']].forEach(function(pair){
    on(pair[0],function(payload){
      if(!payload||!payload.sessionId||typeof fetch!=='function')return;
      var body={session:payload.sessionId};
      if(pair[0]==='cr:note-pause')body.paused=payload.paused;
      else {body.id=payload.id;if(pair[0]==='cr:note-move')body.to=payload.to;if(pair[0]==='cr:note-cancel')body.pushed=true;}
      fetch(pair[1],{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
        .then(function(r){return r.json().then(function(j){return {ok:r.ok,data:j};});})
        .then(function(r){if(!r.ok)emit('notify',{text:r.data.error||'Could not update queue'});if(typeof cur!=='undefined'&&cur===payload.sessionId&&typeof poll==='function')poll();})
        .catch(function(){emit('notify',{text:'Could not update queue'});});
    });
  });

  // Run a command — the SAME POST /api/term/run + GET /api/term/stream (SSE)
  // pair ext_run.js's own embedded runner already drives from the classic
  // sidebar; this is not a second implementation of that runner, just a second
  // CALLER of the same route. cr_detail.js's "Run a command" panel has no
  // output pane of its own (a REQUIRED ADDITION, not invented here — see the
  // report), so progress/result surfaces through the existing toast/notify
  // path instead of a fabricated inline stream view.
  on('cr:run-command', function (payload) {
    var sid = payload && payload.sessionId;
    var argv = ((payload && payload.argv) || '').trim();
    if (!sid || !argv || typeof fetch !== 'function') return;
    var tok = (typeof sessToken === 'function') ? sessToken() : null;
    fetch('/api/term/run', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session: sid, cmd: argv }),
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { return { ok: r.ok, status: r.status, j: j }; });
    }).then(function (res) {
      if (!res.ok || !res.j || !res.j.job) {
        emit('notify', {
          text: (res.j && res.j.error) ||
            (res.status === 404 ? 'Running commands isn’t available on this server.' :
              res.status === 403 ? 'Running commands is disabled.' : 'Couldn’t start that command.')
        });
        return;
      }
      if (tok && typeof sessCurrent === 'function' && !sessCurrent(tok)) {
        emit('notify', { text: 'Started in previous session' });
        return;
      }
      emit('notify', { text: 'Running: ' + argv });
      currentJob = res.j.job;
      dialog('run-output', { sessionId: sid, cmd: argv, jobId: res.j.job,
        route: { name: 'session.run', sid: sid, value: String(res.j.job) },
        parent: { name: 'session', sid: sid } });
      if (typeof EventSource !== 'function') return;
      var es = new EventSource('/api/term/stream?job=' + encodeURIComponent(res.j.job));
      es.addEventListener('end', function (ev) {
        var d = {};
        try { d = JSON.parse(ev.data); } catch (e) {}
        es.close();
        currentJob = null;
        emit('notify', { text: argv + (d.rc === 0 ? ' — done' : ' — exit ' + d.rc) });
        if (typeof cur !== 'undefined' && sid === cur && typeof poll === 'function') poll();
      });
      es.onerror = function () { es.close(); currentJob = null; };
    }).catch(function () {
      emit('notify', { text: 'Couldn’t reach the server to run that command.' });
    });
  });

  // Resume this session in a terminal — the SAME window.CR.term.open(id, opts)
  // entry point 'terminal:open' already bridges to above, just with mode
  // 'resume' instead of 'cwd' (open()'s own opts.mode branch already handles
  // both — see ext_cr_term.js).
  on('session:resume', function (payload) {
    var id = payload && payload.id;
    if (id && window.CR.term && typeof window.CR.term.open === 'function') {
      window.CR.term.open(id, payload.forceWrapper ? { mode: 'resume', forceWrapper: true } : { mode: 'resume' });
    } else {
      emit('notify', { text: 'Terminal isn’t available right now.' });
    }
  });

  // Open externally — the SAME POST /api/term/open route (and the SAME
  // request shape) ext_launch.js's own openTerm()/ext_cr_term.js's own
  // _openExternal() already call for their "↗ External …" buttons — not a
  // new endpoint, just a third caller of an existing one. Resume when the
  // session is Claude's own (termResumable in app.js),
  // otherwise a plain cwd shell.
  // POST /api/term/open, used by openExternal. Resolves
  // { ok, status, j } (j = {} when the body isn't JSON); rejects on network failure.
  function postTermOpen(id, mode, extra) {
    var body = { session: id, mode: mode };
    if (extra) for (var k in extra) body[k] = extra[k];
    return fetch('/api/term/open', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { return { ok: r.ok, status: r.status, j: j }; });
    });
  }

  on('session:openExternal', async function (payload) {
    var id = payload && payload.id;
    if (!id || typeof fetch !== 'function') return;
    var resumable = termResumable(id);
    var p = resumable && window.ExtModels ? await window.ExtModels.resumeChoice(id, false) : undefined;
    if (p === null) return;
    var extra = typeof p === 'string' ? { resume_wrapper: p } : (p || {});
    postTermOpen(id, resumable ? 'resume' : 'cwd', extra).then(function (res) {
      if (res.ok && window.ExtModels && window.ExtModels.fallbacks) window.ExtModels.fallbacks.show(res.j, id);
      if (res.status === 403) termExtDeny();
      if (res.status === 409 && res.j && res.j.recreate && window.ExtVT && window.ExtVT.confirmRecreate) {   // E1 (lazy: ext_vt.js loads last)
        window.ExtVT.confirmRecreate(res.j, function (x) {
          postTermOpen(id, resumable ? 'resume' : 'cwd', Object.assign({}, extra, x)).then(function (r2) {
            if (r2.status === 403) termExtDeny();
            emit('notify', { text: (r2.ok && !(r2.j && r2.j.error)) ? 'Opened in an external window — this machine only.'
              : ((r2.j && r2.j.error) || 'Couldn’t open an external terminal.') });
          });
        }, function () { return true; });
        return;
      }
      if (!res.ok || (res.j && res.j.error)) {
        emit('notify', { text: (res.j && res.j.error) || 'Couldn’t open an external terminal.' });
        return;
      }
      emit('notify', { text: (resumable ? 'Resuming' : 'Terminal opened') + ' in an external window — this machine only.' });
    }).catch(function () {
      emit('notify', { text: 'Couldn’t reach the server to open an external terminal.' });
    });
  });

  window.CR.openConfigSection = function (section, opts) {
    setView('cr');
    var payload = { section: section };
    if (opts && opts.show) payload.show = String(opts.show);
    if (opts && opts.openCatalog) payload.openCatalog = true;
    if (opts && opts.route) payload.route = opts.route;
    if (opts && opts.parent) payload.parent = opts.parent;
    if (opts && opts.routePush !== undefined) payload.routePush = opts.routePush;
    dialog('config', payload);
  };
  window.CR.openInsights = function () { setView('cr'); go('insights'); };
  window.CR.openPlans = function () { setView('cr'); go('plans'); };
  window.CR.openSession = function (id) { if (getUiMode() === 'next') go('detail', id); else if (typeof pick === 'function') pick(id); };

  // Terminal model/effort controls from the detail view — REQUIRED ADDITION,
  // not wired here: cr_term.js's own model/effort switch (_openModelDialog/
  // _openEffortDialog) only knows about whichever pty its OWN overlay
  // currently has open (st.tty/st.sessionId), and nothing in the shared
  // session-detail dict says whether some OTHER, already-attached terminal
  // exists for this session id to target instead. There is no existing route
  // that answers "find the terminal attached to session X" — attached-ness is
  // only checked by tty (GET /api/term/attached?tty=), and a tty id is never
  // part of the session detail dict. Until that seam exists, this stays an
  // honest no-op notice rather than a fabricated lookup. (In practice this is
  // unreachable today: cr_detail.js's renderTerminalPanel keeps the whole
  // panel hidden — `session.term_attached` is never set anywhere in the
  // codebase — so the button this would fire from is never on screen.)
  on('cr:term-controls-request', function () {
    emit('notify', { text: 'Model/effort switching needs an already-open terminal for this session — there’s no way to find one from here yet.' });
  });

  // cr:model-pick / cr:effort-pick — the Defect 3 re-grep turned these up: cr_dialogs.js's own
  // model/effort picker (ctx.dialog("model"|"effort", …)) falls back to emitting these on the bus
  // ONLY when its payload carries no `onPick` (see cr_dialogs.js's renderLadderPicker "pick()").
  // Today nothing calls it that way — cr_term.js's _openModelDialog/_openEffortDialog are the only
  // callers of ctx.dialog("model"|"effort", …), and both always supply a real onPick — so this is
  // unreachable in practice, exactly like cr:term-controls-request just above. Wired to the same
  // honest notice anyway, for the same reason: a currently-dead branch is still a REAL bus event
  // with no listener, and closing that gap costs nothing once the pattern already exists.
  on('cr:model-pick', function () {
    emit('notify', { text: 'Switching the model needs an already-open terminal for this session — there’s no way to find one from here yet.' });
  });
  on('cr:effort-pick', function () {
    emit('notify', { text: 'Switching effort needs an already-open terminal for this session — there’s no way to find one from here yet.' });
  });

  // Stop — stops the currently-running command (via the same /api/term/kill
  // endpoint ext_run.js's stop() already uses). Mirrors ext_run.js's behaviour:
  // only executes if a job is actually running; silently returns otherwise.
  on('cr:stop', function (payload) {
    if (!currentJob) return;
    fetch('/api/term/kill', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job: currentJob })
    }).catch(function () { });
  });

  // ----------------------------------------------------------------------
  // Cross-session flags payload — adapts app.js's OWN `flags`/`sessions`
  // globals (already kept fresh every 5s by loadSide()'s trailing
  // loadFlags() call) into cr_dialogs.js's renderFlagsList(payload) shape:
  // {flags:[{id, session, sessionTitle, text, resolved}], onOpen, onResolve,
  // onReopen, onDelete}. Deliberately calls the lower-level `flagAction(path,
  // id)` for resolve/delete rather than classic's `delFlag()` — that one
  // wraps a native confirm(), which this task's hard rules forbid adding and
  // which would look completely out of place popping over the new UI.
  // ----------------------------------------------------------------------
  function buildFlagsPayload() {
    var list = (typeof flags !== 'undefined' && Array.isArray(flags)) ? flags : [];
    var sess = (typeof sessions !== 'undefined' && Array.isArray(sessions)) ? sessions : [];
    return {
      flags: list.map(function (f) {
        var s = null;
        for (var i = 0; i < sess.length; i++) { if (sess[i].id === f.session) { s = sess[i]; break; } }
        return {
          id: f.id,
          session: f.session,
          sessionTitle: (s && (s.title || s.project)) || f.project || (f.session || '').slice(0, 8),
          text: f.note,
          resolved: f.resolved
        };
      }),
      onOpen: function (f) { go('detail', f.session); },
      onResolve: function (f) { if (typeof flagAction === 'function') flagAction('/api/flags/resolve', f.id); },
      onReopen: function (f) { if (typeof flagAction === 'function') flagAction('/api/flags/resolve', f.id); },
      onDelete: function (f) { if (typeof flagAction === 'function') flagAction('/api/flags/delete', f.id); }
    };
  }

  // ----------------------------------------------------------------------
  // Mounting — LAZY, on first entry into 'next' mode (not at page load).
  //
  // NOTE: cr_board.js's bindKeyboard() attaches a `document`-level keydown
  // listener the moment CR.board.mount() runs, and that listener is gated
  // only on `root.isConnected` — never on whether #nextRoot is actually
  // visible or which UI mode is active. Mounting eagerly at page load would
  // mean j/k/t/?/Ctrl+K get captured (silently, against an invisible board)
  // even for a user who never opens Control Room at all. Lazy mount confines
  // that exposure to "has opened Control Room at least once this page load" —
  // it does not fully fix it (there's no unmount path back to classic-only
  // capture), which is flagged in the report as cr_board.js's gap, not
  // patched here since that file is out of this task's scope.
  // ----------------------------------------------------------------------
  var mounted = false;
  function placeholder(rootEl, label) {
    if (!rootEl) return;
    var box = document.createElement('div');
    box.className = 'cr-placeholder';
    box.textContent = 'The ' + label + ' view isn’t available in this build yet.';
    rootEl.appendChild(box);
  }
  function safeMount(name, rootEl) {
    var mod = window.CR && window.CR[name];
    if (mod && typeof mod.mount === 'function') {
      try { mod.mount(rootEl, ctx); return; } catch (e) { console.error('[CR] mount', name, 'threw', e); }
    }
    placeholder(rootEl, name);
  }
  function ensureMounted() {
    if (mounted) return;
    mounted = true;
    buildRoots();
    safeMount('dialogs', els.dialogsRoot);
    safeMount('term', els.termRoot);
    // board.mount() builds the persistent rail/top bar AND all three content
    // slots inside els.shell (see ext_cr_board.js's buildShell()). Fetch the
    // real slot nodes back out via viewSlots() — same "expose internals for
    // the bootstrap" pattern boardTiles()/sessionState() already use, not a
    // new mount contract.
    safeMount('board', els.shell);
    var slots = (window.CR.board && typeof window.CR.board.viewSlots === 'function') ? window.CR.board.viewSlots() : null;
    els.viewBoard = slots && slots.board;
    els.viewSessions = slots && slots.sessions;
    els.viewDetail = slots && slots.detail;
    els.viewInsights = slots && slots.insights;
    els.viewHelp = slots && slots.help;
    els.viewPlans = slots && slots.plans;
    if (els.viewInsights && window.CR.insights && typeof window.CR.insights.mount === 'function') window.CR.insights.mount(els.viewInsights, ctx);
    if (els.viewPlans && window.CR.plans && typeof window.CR.plans.mount === 'function') window.CR.plans.mount(els.viewPlans, ctx);
    if (!els.viewHelp) {
      // Board failed to build its slot: give Help an honest bare slot rather
      // than losing the view entirely.
      els.viewHelp = document.createElement('div');
      els.viewHelp.id = 'cr-view-help';
      els.viewHelp.className = 'cr-view';
      els.viewHelp.hidden = (state.view !== 'help');
      if (els.shell) els.shell.appendChild(els.viewHelp);
    }
    safeMount('help', els.viewHelp);
    // HELP.load() resolves after this synchronous mount; once it does,
    // setData re-hints the view that was shown while the manifest was loading.
    if (window.CR && CR.help) CR.help.onData = rehintCurrent;
    if (!els.viewDetail) {
      // CR.board is missing or its own mount() threw before building the view
      // slots — fall back to a bare slot inside the shell so CR.detail still
      // has somewhere honest to mount, instead of silently losing the detail
      // view entirely.
      els.viewDetail = document.createElement('div');
      els.viewDetail.id = 'cr-view-detail';
      els.viewDetail.className = 'cr-view';
      els.viewDetail.hidden = (state.view !== 'detail');
      if (els.shell) els.shell.appendChild(els.viewDetail);
    }
    safeMount('detail', els.viewDetail);
    fetchTermsMax();
    applyPollPref(); // pick up a previously-chosen cadence for a `timer` that predates this mount
  }

  // ----------------------------------------------------------------------
  // Data plumbing — reuse app.js's OWN poll loops instead of a second one.
  //
  // NOTE (deliberate reinterpretation of the brief): app.js already exposes
  // exactly the extension seam this task's "no new round-trips" rule wants —
  // EXT (pushed fn(d), called at the end of every 2s render(d)) and SIDE_EXT
  // (pushed fn(), called at the end of every 5s loadSide()) — the SAME hooks
  // ext_launch.js/ext_run.js/ext_vt.js already use. Pushing into them means
  // CR.board/CR.detail get updated on the classic poll's own results with
  // ZERO extra fetches, rather than a parallel loop that merely matches
  // cadence while doubling requests. This also trivially satisfies "only
  // poll for whichever UI mode is visible": there is only ever one loop.
  // ----------------------------------------------------------------------
  if (typeof SIDE_EXT !== 'undefined' && SIDE_EXT && SIDE_EXT.push) {
    SIDE_EXT.push(function () {
      if (getUiMode() !== 'next' || !mounted) return;
      var now = (typeof listNow === 'number') ? listNow : Date.now() / 1000;
      var list = (typeof sessions !== 'undefined' && Array.isArray(sessions)) ? sessions : [];
      if (window.CR.board && typeof window.CR.board.update === 'function') {
        try { window.CR.board.update({ sessions: list, now: now, pending: (typeof pendingCache !== 'undefined') ? pendingCache : null }); } catch (e) { console.error('[CR] board.update threw', e); }
      }
      if (window.CR.dialogs && typeof window.CR.dialogs.update === 'function') {
        // kind:'poll' tags this as the generic poll broadcast (not a dialog's own
        // re-open with a richer payload) — CR.dialogs.update()'s seam refuses to
        // forward a poll-tagged payload to any dialog that hasn't opted in via
        // `wantsPoll: true` (today: only the flags dialog), so a dialog that never
        // asked for poll data can no longer have its real payload clobbered by it.
        try { window.CR.dialogs.update({ kind: 'poll', flags: buildFlagsPayload().flags, sessions: list, now: now }); } catch (e) { console.error('[CR] dialogs.update threw', e); }
      }
      if (window.CR.term && typeof window.CR.term.update === 'function') {
        try { window.CR.term.update({ sessions: list }); } catch (e) { console.error('[CR] term.update threw', e); }
      }
    });
  }
  // A9 fix (control-room-drift-analysis.md finding A9): the back-line hint "N of M
  // needing attention · j/k to move between them" (doc 03) is real code in
  // ext_cr_detail.js's renderBackline() — it already reads `state.triage.index`/
  // `.total` — but nothing ever supplied `state.triage`, so it stayed permanently
  // hidden. `sessions`/`listNow` are the SAME top-level globals this file already
  // reads elsewhere (buildFlagsPayload, the ctx.terminals.count fallback), kept
  // fresh by app.js's own 5s loadSide() poll — no new round-trip. The ranking is
  // CR.board's own public `boardTiles(sessions, now)` (the exact list "needing
  // attention" ranks over, idle sessions already excluded), the SAME public surface
  // ext_cr_detail.js's own stepSession() (j/k navigation) already calls for the
  // identical purpose — not a second ranking invented here.
  function computeTriage(d) {
    if (!window.CR.board || typeof window.CR.board.boardTiles !== 'function') return null;
    var list = (typeof sessions !== 'undefined' && Array.isArray(sessions)) ? sessions : [];
    if (!list.length) return null;
    var nowSec = (typeof listNow === 'number') ? listNow : Math.floor(Date.now() / 1000);
    var tiles = window.CR.board.boardTiles(list, nowSec).filter(function (t) { return t.kind === 'session'; });
    if (!tiles.length) return null;
    var sid = (d.meta && d.meta.sessionId) || d.id;
    var idx = -1;
    tiles.forEach(function (t, i) { if (t.session.id === sid) idx = i; });
    if (idx < 0) return null; // this session isn't in the triage-ranked set (e.g. idle) — honestly hidden, not fabricated
    return { index: idx + 1, total: tiles.length };
  }
  if (typeof EXT !== 'undefined' && EXT && EXT.push) {
    EXT.push(function (d) {
      if (getUiMode() !== 'next' || !mounted) return;
      if (!d || d.error) return;
      var tickSid = (typeof cur !== 'undefined' && cur) || (d.meta && d.meta.sessionId) || d.id;
      if (window.CR.detail && typeof window.CR.detail.update === 'function') {
        try { window.CR.detail.update({ session: d, sid: tickSid, refreshing: (typeof sessRefreshing !== 'undefined' && sessRefreshing), snapLabel: (typeof sessSnapLabel !== 'undefined' ? sessSnapLabel : ""), now: d.now, triage: computeTriage(d) }); } catch (e) { console.error('[CR] detail.update threw', e); }
      }
      if (window.CR.dialogs && typeof window.CR.dialogs.update === 'function') {
        try { window.CR.dialogs.update({ kind: 'session', sid: tickSid, session: d }); } catch (e) { console.error('[CR] dialogs.update threw', e); }
      }
    });
  }
  // A failed switch to an uncached session: app.js dispatches ONE DOM event (no registry).
  document.addEventListener('tracker:session-error', function (e) {
    var dt = (e && e.detail) || {};
    if (dt.cached) {
      if (window.CR.detail && typeof window.CR.detail.stale === 'function') {
        try { window.CR.detail.stale(dt.id, dt.snapLabel); } catch (err) { console.error('[CR] detail.stale threw', err); }
      }
      return;
    }
    if (window.CR.detail && typeof window.CR.detail.error === 'function') {
      try { window.CR.detail.error(dt.id, dt.error); } catch (err) { console.error('[CR] detail.error threw', err); }
    }
  });
  // Session isolation: app.js's resetSession() runs this registry on a REAL selection change. Keep
  // state.sid in step, close session-bound dialogs, and tell every CR module (detail, run) to drop
  // its per-session state via 'session:reset'.
  if (typeof onSessionReset === 'function') {
    onSessionReset(function (next, prev) {
      matchedEditSeq++;
      state.sid = next || null;
      if (window.CR.dialogs && typeof window.CR.dialogs.closeSession === 'function') {
        try { window.CR.dialogs.closeSession(next); } catch (e) { console.error('[CR] dialogs.closeSession threw', e); }
      }
      emit('session:reset', { id: next, prev: prev });
    });
  }

  // ----------------------------------------------------------------------
  // Completion notifications — REUSE app.js's real detector, don't fork one.
  //
  // BUG (reported with a screenshot, fixed here): the previous version of
  // this block built its OWN completion detector — watching `ended` flip
  // false->true across EVERY session in the /api/list payload (~950 sessions
  // on a real machine), with a baseline (`_completionInited`) that only ever
  // ran ONCE, on the very first tick, and was never reset. Any session id not
  // in that one-time snapshot forever reads as `was === false` — so a
  // machine with hundreds of already-finished sessions kept re-announcing
  // them, with sound, on every later poll. Deleted entirely, along with
  // `_priorEnded`/`_completionInited`/checkSessionCompletions()/
  // fireCompletionNotice() and their SIDE_EXT registration.
  //
  // The CORRECT existing pattern is app.js's own checkCompletions(d) (~line
  // 1156 there): it watches exactly ONE session — `cur`, the one actually
  // open — and only ITS `agents_bg`/`shells`, keyed by "a:"+id / "s:"+id,
  // firing only on that item's running -> not-running transition, and it
  // silently re-baselines (no notify) on a session switch OR the very first
  // poll: `if(notifSession!==cur||notifRunning===null){...return;}`. Verified
  // by reading it, not assumed: poll() (app.js) already calls it — `render(d)
  // ... checkCompletions(d)` — on EVERY 2s tick, unconditionally, regardless
  // of which UI mode is visible. So the detection itself is not missing for
  // Control Room; it already runs.
  //
  // checkCompletions() is deliberately NOT called a second time from here.
  // poll()'s own order is `render(d)` (which drives EXT — this file's own
  // detail-update hook above) THEN `checkCompletions(d)`. Calling it again
  // from an EXT hook would run BEFORE app.js's real call for the same tick,
  // racing ahead of (and corrupting) `notifRunning`'s baseline, and would
  // double-fire notifyDone() outright once both calls have run a few ticks.
  //
  // notifyDone(title,sub) is the ONE place a real completion actually
  // surfaces — checkCompletions() calls nothing else. It already beeps
  // (gated on soundOn) and, only while the tab is hidden, raises a desktop
  // Notification (also gated on soundOn) — both exactly as classic does,
  // unchanged, and already firing regardless of UI mode. Its own toast()
  // goes through UI.toast into the shared toast host, which is host chrome
  // now (visible in both views), so no CR-specific toast is needed. The one
  // CR-only extra left is the notification nudge.
  var _origNotifyDone = (typeof notifyDone === 'function') ? notifyDone : null;
  if (_origNotifyDone) {
    notifyDone = function (title, sub) {
      _origNotifyDone(title, sub);   // unchanged: shared toast + soundOn-gated beep/Notification
      if (getUiMode() !== 'next' || !mounted) return;
      if (window.CR.dialogs && typeof window.CR.dialogs.showNudgeIfNeeded === 'function') {
        window.CR.dialogs.showNudgeIfNeeded();
      }
    };
  }

  // ----------------------------------------------------------------------
  // Keyboard.
  //
  // NOTE: cr_board.js binds ⌘K/Ctrl+K (focus rail search), j/k (tile focus),
  // t (open terminal for the focused tile), and Escape (clear the active
  // triage filter) globally on `document` inside its own mount(). `?` moved
  // here, once, because Setup and Help is reachable from every view, not just
  // the board — see the one global keydown above. Dialog Escape routing stays
  // with cr_dialogs.js / ui.js.
  // ----------------------------------------------------------------------

  // ----------------------------------------------------------------------
  // The classic entry button + first-run panel (02-shell-and-board.md
  // "The opt-in entry"). Copy reproduced verbatim from the doc.
  // ----------------------------------------------------------------------
  var frScrim = null;
  function buildFirstRun() {
    if (frScrim) return;
    frScrim = document.createElement('div');
    // `tracker-next` directly on this element: it is appended to <body>,
    // not inside #nextRoot (which is still hidden here — classic mode
    // hasn't switched yet), so it needs its own token scope rather than
    // inheriting one from a hidden ancestor. Dark values come from
    // `:root[data-theme="dark"]` now, so no per-element theme class is
    // needed. Deliberately NO data-region: it is an overlay, not a view
    // root — setView('cr') would otherwise re-show it after Skip (its
    // visibility is hideFirstRun()'s).
    frScrim.className = 'cr-scrim tracker-next';
    frScrim.hidden = true;
    frScrim.innerHTML =
      '<div class="cr-firstrun" role="dialog" aria-modal="true" aria-labelledby="crFrHeading">' +
        '<div class="cr-firstrun-preview" aria-hidden="true">' +
          '<div class="cr-firstrun-tiles">' +
            '<div class="cr-firstrun-tile is-wide"></div>' +
            '<div class="cr-firstrun-tile"></div>' +
            '<div class="cr-firstrun-tile"></div>' +
            '<div class="cr-firstrun-tile"></div>' +
          '</div>' +
        '</div>' +
        '<div class="cr-firstrun-copy">' +
          '<h2 id="crFrHeading">A board that answers one question first: who needs you?</h2>' +
          '<p>Same data, same 2-second poll, same read-only promise. Sessions become tiles ranked by their claim on your attention, and the session view keeps a collapsed rail so switching stays one click.</p>' +
          '<ul class="cr-firstrun-checks">' +
            '<li>' + icon('check') + '<span>Every panel you use today is still here — nothing was removed.</span></li>' +
            '<li>' + icon('check') + '<span>Follows your system theme, and you can flip it any time.</span></li>' +
            '<li>' + icon('check') + '<span>Switch back any time in Config → Interface → View.</span></li>' +
          '</ul>' +
          '<div class="cr-firstrun-actions">' +
            '<button type="button" class="cr-firstrun-open" id="crFrOpen">Open the board</button>' +
            '<button type="button" class="cr-firstrun-skip" id="crFrSkip">Not now</button>' +
          '</div>' +
          '<p class="cr-firstrun-foot">Pick the view in Config → Interface → View.</p>' +
        '</div>' +
      '</div>';
    document.body.appendChild(frScrim);
    frScrim.addEventListener('click', function (e) { if (e.target === frScrim) hideFirstRun(); });
    document.getElementById('crFrOpen').addEventListener('click', function () { hideFirstRun(); chooseView('cr'); });
    document.getElementById('crFrSkip').addEventListener('click', function () { hideFirstRun(); });
  }
  function hideFirstRun() { if (frScrim) frScrim.hidden = true; }
  function markSeen() { try { localStorage.setItem('tracker.next.seen', '1'); } catch (e) {} }
  function seenFirstRun() { try { return localStorage.getItem('tracker.next.seen') === '1'; } catch (e) { return false; } }

  // The classic header's entry buttons carry data-nav (index.html); UI.view
  // binds their clicks to UI.nav. CR registers the two targets here.
  function firstRun() {
    if (seenFirstRun()) { chooseView('cr'); return; }
    buildFirstRun();
    markSeen(); // "Show once" (doc) — never reappears after the first click, either button.
    frScrim.hidden = false;
  }

  // ----------------------------------------------------------------------
  // Cross-view navigation targets (UI.nav). One handler per target; the
  // shared modules call UI.nav.open(...) and never reach into a view.
  // ----------------------------------------------------------------------
  function registerNav() {
    if (!(window.UI && UI.nav && typeof UI.nav.on === 'function')) return;
    UI.nav.on('insights', function () {
      if (typeof window.CR.openInsights === 'function') window.CR.openInsights();
    });
    UI.nav.on('plans', function (args) {
      if (args && args.tab && window.CR.plans && typeof window.CR.plans.showTab === 'function') {
        // A typed search hit opens the list filtered to that hit's title; the
        // keyword-AND query itself need not appear as one substring.
        window.CR.plans.showTab(args.tab, { q: args.q });
      }
      if (typeof window.CR.openPlans === 'function') window.CR.openPlans();
    });
    UI.nav.on('first-run', firstRun);
    UI.nav.on('session', function (args) {
      // args.panel (optional) names a detail panel to bring into view once it renders.
      if (args && args.panel && window.CR && CR.detail && typeof CR.detail.revealPanel === 'function') {
        CR.detail.revealPanel(args.id, args.panel);
      }
      if (window.CR && typeof window.CR.openSession === 'function') window.CR.openSession(args && args.id);
      // The panel is a section change: it gets its own URL after the session
      // route openSession just wrote.
      if (args && args.panel && window.UI && UI.route && typeof UI.route.sync === 'function') {
        UI.route.sync({ name: 'session.panel', sid: args.id, panel: args.panel });
      }
      return true;
    });
    UI.nav.on('session:item', function (args) {
      if (!args || !args.route) return false;
      openSessionDialog(args.route, { push: true, focus: args.focus, at: args.at, key: args.key,
        agentRow: args.agentRow, id: args.id || args.route.id });
      return true;
    });
    UI.nav.on('session:message', function (args) {
      if (!args || !args.sid || typeof cur === 'undefined' || args.sid !== cur) return false;
      if (getUiMode() === 'next') {
        return state.view === 'detail' && !!(CR.detail && CR.detail.revealEntry(args.sid, args.goto));
      }
      return typeof revealMessage === 'function' && revealMessage(args.goto);
    });
    UI.nav.on('config', function (args) {
      if (window.CR && typeof window.CR.openConfigSection === 'function') {
        window.CR.openConfigSection(args && args.section, { show: args && args.show });
      }
    });
    UI.nav.on('detail:stale', function (args) {
      if (window.CR && CR.detail && typeof CR.detail.stale === 'function') {
        CR.detail.stale(args && args.id, args && args.label);
      }
    });
    UI.nav.on('model-update-notice', function (args) {
      args = args || {};
      if (window.CR && CR.dialogs && typeof CR.dialogs.modelUpdateNotice === 'function') {
        return CR.dialogs.modelUpdateNotice(args.update, args.sessionId, args.onSwitch);
      }
      return undefined;
    });
  }

  // ----------------------------------------------------------------------
  // Page-load-only routes: a #config or #help link opens the Control Room for
  // that page load only (classic has no Help). The old `?ui=` query override is
  // gone -- the view is server-owned (config.UI_VIEW) and picked in
  // Config -> Interface -> View.
  // ----------------------------------------------------------------------
  function applyQueryOverride() {
    try {
      // Decision 7: the classic UI has no Help. A #help link opened while
      // classic is selected lands in the Control Room's Setup and Help.
      if (/^#help(\/|$)/.test(String(location.hash || ''))) {
        setView('cr');
      }
    } catch (e) {}
  }

  // ----------------------------------------------------------------------
  // Hash routes for Setup and Help, plus `#config/<Section>?show=<anchor>`
  // (P8). The Config route opens the dialog on that section and, only when
  // `show` is present, rings the one matching control. Anything else is left
  // to the app's existing session-hash behaviour.
  // ----------------------------------------------------------------------
  function parseConfigHash(hash) {
    var m = /^#config(?:\/([^?]*))?(?:\?(.*))?$/.exec(String(hash || ''));
    if (!m) return null;
    var section = m[1] || '';
    var show = '';
    try { section = decodeURIComponent(section); } catch (e) {}
    String(m[2] || '').split('&').forEach(function (pair) {
      if (!pair) return;
      var i = pair.indexOf('=');
      var k = i < 0 ? pair : pair.slice(0, i);
      if (k !== 'show') return;
      show = i < 0 ? '' : pair.slice(i + 1);
      try { show = decodeURIComponent(show); } catch (e2) {}
    });
    return { section: section || 'Interface', show: show };
  }

  function routeFromHashLegacy(hash) {
    var cfgRoute = parseConfigHash(hash);
    if (cfgRoute) {
      if (getUiMode() !== 'next') {
        setView('cr');
      } else if (!mounted) {
        ensureMounted();
      }
      if (window.CR && typeof window.CR.openConfigSection === 'function') {
        window.CR.openConfigSection(cfgRoute.section, { show: cfgRoute.show });
      }
      return true;
    }
    if (/^#help(\/|$)/.test(hash)) {
      if (getUiMode() !== 'next') {
        setView('cr');
      } else if (!mounted) {
        ensureMounted();
      }
      if (state.view !== 'help') showView('help');
      if (window.CR && CR.help) {
        if (typeof CR.help.load === 'function') CR.help.load();
        if (typeof CR.help.route === 'function') CR.help.route();
      }
      return true;
    }
    if (state.view === 'help') go(lastNonHelpView || 'board');
    return false;
  }

  function routeFromHash() {
    var hash = String((window.location && window.location.hash) || '');
    var migrated = null;
    if (window.UI && UI.route && typeof UI.route.fromHash === 'function') {
      migrated = UI.route.fromHash(hash);
    }
    if (migrated && migrated.name !== 'error' && window.UI && UI.route &&
        typeof UI.route.suppress === 'function') {
      // Move a legacy hash link onto its real path (replace, never a new
      // entry) and run the old handler for this page load. Both are inside
      // suppress(), so the fallback's own view writes cannot overwrite the
      // migrated URL (e.g. showView('help') after a #help/topic link).
      var result;
      UI.route.suppress(function () {
        UI.route.replace(migrated);
        result = routeFromHashLegacy(hash);
      });
      return result;
    }
    return routeFromHashLegacy(hash);
  }
  try { window.addEventListener('hashchange', routeFromHash); } catch (e) {}

  // ----------------------------------------------------------------------
  // Real-path router (UI.route in ui.js). The router owns parse/format/history;
  // this is the one renderer that maps a route onto the existing views. Deep
  // links to a view only the Control Room has switch to it for this page load,
  // exactly like the old #help/#config links did; a bare "/" stays in whatever
  // UI_VIEW the server selected. Dialog routes (leg 3) are parsed but not
  // rendered here.
  // ----------------------------------------------------------------------
  function clearRouteNotices() {
    try {
      var nodes = document.querySelectorAll('[data-route-notice]');
      for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        if (n.parentNode) n.parentNode.removeChild(n);
        else if (typeof n.remove === 'function') n.remove();
      }
    } catch (e) {}
  }
  function mountRouteNotice(host, code, back) {
    if (!host || !(window.UI && UI.route && typeof UI.route.mountError === 'function')) return null;
    return UI.route.mountError(host, code, back);
  }
  function reportRoute(code, kind, opts) {
    if (window.UI && UI.route && typeof UI.route.report === 'function') UI.route.report(code, kind, opts);
  }
  function routeUrl(route) {
    return (window.UI && UI.route && typeof UI.route.format === 'function') ? UI.route.format(route) : '';
  }

  // ---- dialog deep links (leg 3) ------------------------------------------
  // A dialog route draws its parent view first, then opens the dialog with
  // routePush:false so the deep-linked URL is kept. Failures show the
  // server-registered code (DEEPLINK.codes) in a dialog over the parent, keep
  // the URL, and report once. Text is only ever set through textContent.
  function waitForRoute(pred, fn, left) {
    if (left === undefined) left = 60;
    var ok = false;
    try { ok = !!pred(); } catch (e) { ok = false; }
    if (ok) { fn(true); return; }
    if (left <= 0) { fn(false); return; }
    setTimeout(function () { waitForRoute(pred, fn, left - 1); }, 50);
  }
  function sessionData(sid) {
    try {
      return (typeof lastData !== 'undefined' && lastData && lastData.id === sid) ? lastData : null;
    } catch (e) { return null; }
  }
  function openSessionParent(sid) {
    var apply = function () {
      if (getUiMode() === 'next') { ensureMounted(); go('detail', sid); }
      else if (typeof pick === 'function') pick(sid);
    };
    // The deep link already owns the URL; the parent's own navigation writes
    // must not collapse it to /session/<sid>.
    if (window.UI && UI.route && typeof UI.route.suppress === 'function') UI.route.suppress(apply);
    else apply();
  }
  function parseIndex(value) {
    var s = String(value === undefined || value === null ? '' : value);
    if (!/^\d+$/.test(s)) return null;
    var n = parseInt(s, 10);
    return isFinite(n) && n >= 0 ? n : null;
  }
  function dialogError(code, kind, opts) {
    opts = opts || {};
    var parent = opts.parent || { name: 'board' };
    var back = opts.back || { label: opts.backLabel || 'this session', route: parent };
    if (window.UI && UI.route && typeof UI.route.errorState === 'function' &&
        window.UI.modals && typeof UI.modals.open === 'function') {
      UI.modals.open({
        title: opts.title || 'Not found',
        body: UI.route.errorState(code, back),
        size: 'md',
        route: opts.route || null,
        parent: parent,
        routePush: false
      });
    } else {
      mountRouteNotice(opts.host || els.viewBoard || document.body, code, back);
    }
    reportRoute(code, kind, {
      sid: opts.sid || '',
      view: opts.view || 'session.dialog',
      resolver: opts.resolver || kind
    });
  }
  function resolveNarrationIndex(sid, idx) {
    // `idx` is chronological (0 = oldest) in the FULL narration, while the
    // server's pages are newest-first. Convert once, then page until that
    // newest-first position is loaded.
    var items = [];
    var total = 0;
    try {
      var d = sessionData(sid);
      if (d && Array.isArray(d.narrative)) items = d.narrative.slice();
      total = d && d.narrative_total != null ? d.narrative_total : items.length;
    } catch (e) {}
    var want = total - 1 - idx;
    if (want < 0) return Promise.resolve(null);
    function more() {
      if (want < items.length) return Promise.resolve({ item: items[want], index: want });
      var req;
      if (typeof sessJSON === 'function') {
        req = sessJSON('/api/narration?id=' + encodeURIComponent(sid) + '&offset=' + items.length + '&limit=60');
      } else {
        req = fetch('/api/narration' + '?id=' + encodeURIComponent(sid) + '&offset=' + items.length + '&limit=60',
            { credentials: 'same-origin' })
          .then(function (r) { return r.ok ? r.json() : null; });
      }
      return req.then(function (j) {
          if (typeof STALE !== 'undefined' && j === STALE) return null;
          var page = (j && j.items) || [];
          if (!page.length) return null;
          items = items.concat(page);
          return more();
        }).catch(function () { return null; });
    }
    return Promise.resolve(more());
  }
  function diagramEntriesFor(d) {
    var out = [];
    try {
      var all = (window.CR && CR.detail && CR.detail._internal && CR.detail._internal.mergeTimeline)
        ? CR.detail._internal.mergeTimeline(d) : [];
      var extract = (window.CR && CR.detail && CR.detail._internal && CR.detail._internal.extractDiagram);
      all.forEach(function (e) {
        if (e.kind !== 'narration' || !extract) return;
        var dg = extract(e.text);
        if (dg) out.push({ key: e.key, t: e.t, family: dg.family, nodes: dg.nodes, src: dg.src });
      });
      out.sort(function (a, b) { return a.t - b.t; });
    } catch (e) {}
    return out;
  }
  function openDiagramAt(sid, idx, route, parent, routePush) {
    var entries = diagramEntriesFor(sessionData(sid) || {});
    var entry = entries[idx];
    if (!entry) {
      dialogError('DL-ITEM', 'diagram', { sid: sid, route: route, parent: parent,
        title: 'Diagram', view: 'session.dialog', resolver: 'diagram' });
      return;
    }
    setView('cr');
    ensureMounted();
    function step(i) {
      return function () {
        // Prev/Next/Latest are steps inside one dialog: replace its entry so a
        // single Close returns to the session, not through every diagram.
        UI.route.go({ name: 'session.diagram', sid: sid, value: String(i) },
          { replace: true, keepLayer: true });
      };
    }
    CR.dialogs.open('narration-diagram', {
      sessionId: sid,
      time: entry.t ? new Date(entry.t).toLocaleTimeString() : '',
      nodes: entry.nodes,
      family: entry.family,
      src: entry.src,
      route: route,
      parent: parent,
      routePush: routePush,
      onPrev: idx > 0 ? step(idx - 1) : null,
      onNext: idx < entries.length - 1 ? step(idx + 1) : null,
      onLatest: entries.length ? step(entries.length - 1) : null
    });
  }
  // Merge a row the search widget fetched from /api/agent into the session data
  // WITHOUT touching lastData: a clone with its own agents_bg array, and only when
  // no row with that aid is already there. Every other case returns `d` unchanged.
  function withAgentRow(d, row) {
    if (!d || !row || !row.aid) return d;
    var rows = Array.isArray(d.agents_bg) ? d.agents_bg : [];
    for (var i = 0; i < rows.length; i++) {
      if (rows[i] && rows[i].aid === row.aid) return d;
    }
    var copy = {};
    for (var k in d) if (Object.prototype.hasOwnProperty.call(d, k)) copy[k] = d[k];
    copy.agents_bg = rows.concat([row]);
    return copy;
  }
  function openSessionDialog(route, opts) {
    opts = opts || {};
    var routePush = !!opts.push;
    var sid = route.sid || '';
    var parent = { name: 'session', sid: sid };
    var crOnly = {
      'session.agents': 1, 'session.diagram': 1, 'session.lineage': 1,
      'session.rename': 1, 'session.model': 1, 'session.effort': 1, 'session.run': 1
    };
    var selectView = function () { if (crOnly[route.name]) setView('cr'); };
    // Mounting Control Room can paint its previous screen. It must not push
    // that screen between the opener's history entry and this dialog.
    if (window.UI && UI.route && typeof UI.route.suppress === 'function') UI.route.suppress(selectView);
    else selectView();
    openSessionParent(sid);
    waitForRoute(function () { return !!sessionData(sid); }, function (ok) {
      var d = sessionData(sid);
      if (!ok || !d) {
        dialogError('DL-SESSION', 'session', {
          sid: sid, route: route, parent: { name: 'sessions' },
          back: { label: 'sessions', route: { name: 'sessions' } },
          view: 'sessions', resolver: 'session'
        });
        return;
      }
      var mode = getUiMode();
      var idx, hits, item, meta;
      function err(code, kind, title, resolver) {
        dialogError(code, kind, {
          sid: sid, route: route, parent: parent, title: title || 'Not found',
          view: 'session.dialog', resolver: resolver || kind
        });
      }
      switch (route.name) {
        case 'session.diff': {
          var ref = route.value || '';
          if (!/^[0-9a-f]{16}$/.test(ref)) return err('DL-TOKEN', 'diff', 'Diff', 'diff');
          hits = (d.files || []).filter(function (f) { return f.ref === ref; });
          if (hits.length > 1) return err('DL-AMBIGUOUS', 'diff', 'Diff', 'diff');
          if (!hits.length) return err('DL-FILE', 'diff', 'Diff', 'diff');
          if (mode === 'next') {
            if (opts.id) {
              drillRequest({ kind: 'diff', sessionId: sid, arg: ref, path: hits[0].path,
                operation: opts.id, routeOptions: { route: route, parent: parent, routePush: routePush } });
            } else {
              CR.dialogs.open('file-diff', { sessionId: sid, ref: ref, path: hits[0].path,
                route: route, parent: parent, routePush: routePush });
            }
          } else {
            openDiff((d.files || []).indexOf(hits[0]), { route: route, parent: parent, routePush: routePush, operation: opts.id });
          }
          return;
        }
        case 'session.cmd': {
          var cmdId = route.value || '';
          if (!cmdId) return err('DL-TOKEN', 'cmd', 'Command', 'cmd');
          hits = (d.commands || []).filter(function (c) { return String(c.id) === cmdId; });
          if (!hits.length) return err('DL-ITEM', 'cmd', 'Command', 'cmd');
          if (mode === 'next') {
            CR.dialogs.open('command-output', { sessionId: sid, cmdId: cmdId,
              route: route, parent: parent, routePush: routePush });
          } else {
            openCmd((d.commands || []).indexOf(hits[0]), { route: route, parent: parent, routePush: routePush });
          }
          return;
        }
        case 'session.agent': {
          var aid = route.value || '';
          if (!aid) return err('DL-TOKEN', 'agent', 'Agent', 'agent');
          hits = (d.agents_bg || []).filter(function (a) { return String(a.aid || a.id) === aid; });
          if (!hits.length) return err('DL-ITEM', 'agent', 'Agent', 'agent');
          if (mode === 'next') {
            CR.dialogs.open('agent-transcript', { sessionId: sid, agentId: aid,
              route: route, parent: parent, routePush: routePush });
          } else {
            openAgent((d.agents_bg || []).indexOf(hits[0]), false, { route: route, parent: parent, routePush: routePush });
          }
          return;
        }
        case 'session.shell': {
          var shid = route.value || '';
          if (!shid) return err('DL-TOKEN', 'shell', 'Shell', 'shell');
          hits = (d.shells || []).filter(function (s) { return String(s.id || s.cmd) === shid; });
          if (!hits.length) return err('DL-ITEM', 'shell', 'Shell', 'shell');
          if (mode === 'next') {
            CR.dialogs.open('shell-tail', { sessionId: sid, shellId: shid,
              route: route, parent: parent, routePush: routePush });
          } else {
            openShell((d.shells || []).indexOf(hits[0]), false, { route: route, parent: parent, routePush: routePush });
          }
          return;
        }
        case 'session.msg': {
          var key = route.value || '';
          var m = /^n(\d+)$/.exec(key);
          if (!m) return err('DL-TOKEN', 'msg', 'Narration', 'msg');
          idx = parseInt(m[1], 10);
          resolveNarrationIndex(sid, idx).then(function (found) {
            if (!found || !found.item) {
              err('DL-ITEM', 'msg', 'Narration', 'msg');
              return;
            }
            var n = found.item;
            if (typeof curModal !== 'undefined') curModal = null;
            openText(n.from_agent ? 'Message from ' + (n.from_agent.name || 'agent') : 'Narration',
              n.t ? tago(n.t) : '', n.text || '', { route: route, parent: parent, routePush: routePush,
                goto: { sid: sid, kind: 'narration', key: n.id || key, t: n.t } });
          });
          return;
        }
        case 'session.prompt': {
          // Route index is chronological (0 = oldest) into d.requests; the
          // classic list is newest-first, so map back to its display index.
          idx = parseIndex(route.value);
          if (idx === null) return err('DL-TOKEN', 'prompt', 'Prompt', 'prompt');
          var reqs = d.requests || [];
          var reqDisp = reqs.length - 1 - idx;
          if (idx < 0 || idx >= reqs.length || reqDisp < 0) {
            openMoved('prompt', idx, reqs[idx]);
            return;
          }
          openReq(reqDisp, { route: route, parent: parent, routePush: routePush });
          return;
        }
        case 'session.task': {
          // Route index is into the UNSORTED d.todos array.
          idx = parseIndex(route.value);
          if (idx === null) return err('DL-TOKEN', 'task', 'Task', 'task');
          var rawTodos = d.todos || [];
          var todo = rawTodos[idx];
          var todoDisp = curTodos.indexOf(todo);
          if (idx < 0 || idx >= rawTodos.length || todoDisp < 0) {
            openMoved('task', idx, todo);
            return;
          }
          openTodo(todoDisp, { route: route, parent: parent, routePush: routePush });
          return;
        }
        case 'session.plan': {
          var pref = route.value || '';
          if (!/^[0-9a-f]{16}$/.test(pref)) return err('DL-TOKEN', 'plan', 'Plan', 'plan');
          var plan = d.plan;
          if (!plan || plan.ref !== pref) return err('DL-PLAN', 'plan', 'Plan', 'plan');
          var rev = route.rev ? parseIndex(route.rev) : 0;
          var revs = (window.PlanReader && PlanReader.revisions) ? PlanReader.revisions(plan) : [];
          if (route.rev && rev !== 0 && (rev === null || !revs.some(function (r) { return r && r.n === rev; }))) {
            if (window.PlanReader && PlanReader.openWide) {
              PlanReader.openWide(0, { sid: sid, plan: plan, owner: 'deeplink',
                route: route, parent: parent, routePush: routePush, errorCode: 'DL-REV' });
            }
            reportRoute('DL-REV', 'plan', { sid: sid, view: 'session.dialog', resolver: 'plan' });
            return;
          }
          if (window.PlanReader && PlanReader.openWide) {
            PlanReader.openWide(rev, { sid: sid, plan: plan, owner: 'deeplink',
              route: route, parent: parent, routePush: routePush });
          }
          return;
        }
        case 'session.artifacts': {
          var arts = d.artifacts || [];
          if (!arts.length) return err('DL-ITEM', 'artifacts', 'Artifacts', 'artifacts');
          openArtifacts(arts, { route: route, parent: parent, routePush: routePush, forceList: true });
          return;
        }
        case 'session.agents': {
          var agentData = withAgentRow(d, opts.agentRow);
          var hasAgents = (agentData.agents_bg && agentData.agents_bg.length) ||
            (agentData.agent_sessions && agentData.agent_sessions.length);
          if (!hasAgents) return err('DL-ITEM', 'agents', 'Agent map', 'agents');
          setView('cr');
          ensureMounted();
          CR.dialogs.open('agent-map', {
            sessionId: sid, session: agentData, focus: opts.focus || '', at: opts.at, key: opts.key,
            onOpenSession: function (id) { go('detail', id); },
            route: route, parent: parent, routePush: routePush
          });
          return;
        }
        case 'session.diagram': {
          idx = parseIndex(route.value);
          if (idx === null) return err('DL-TOKEN', 'diagram', 'Diagram', 'diagram');
          openDiagramAt(sid, idx, route, parent, routePush);
          return;
        }
        case 'session.lineage': {
          fetch('/api/lineage?id=' + encodeURIComponent(sid), { credentials: 'same-origin' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (graph) {
              if (!graph || graph.error) {
                err('DL-ITEM', 'lineage', 'Fork lineage', 'lineage');
                return;
              }
              setView('cr');
              ensureMounted();
              CR.dialogs.open('fork-lineage', {
                sid: sid, lineage: graph,
                onOpen: function (target) { go('detail', target); },
                route: route, parent: parent, routePush: routePush
              });
            }).catch(function () {
              err('DL-ITEM', 'lineage', 'Fork lineage', 'lineage');
            });
          return;
        }
        case 'session.image': {
          var val = route.value || '';
          if (!val) return err('DL-TOKEN', 'image', 'Image', 'image');
          var imgs = d.images || [];
          hits = imgs.filter(function (im) { return String(im.ref) === val; });
          if (!hits.length) {
            var prefix = String(val).split(':')[0];
            hits = imgs.filter(function (im) { return String(im.ref).split(':')[0] === prefix; });
          }
          if (hits.length > 1) return err('DL-AMBIGUOUS', 'image', 'Image', 'image');
          if (!hits.length) return err('DL-ITEM', 'image', 'Image', 'image');
          item = hits[0];
          openImageLightbox('/api/image?id=' + encodeURIComponent(sid) + '&ref=' + encodeURIComponent(item.ref),
            imgs.indexOf(item) + 1, item.ref, { route: route, parent: parent, routePush: routePush });
          return;
        }
        case 'session.cost': {
          if (!d.cost) return err('DL-ITEM', 'cost', 'Cost', 'cost');
          openCostModal(d.cost, d.usage_mix, { route: route, parent: parent, routePush: routePush });
          return;
        }
        case 'session.rename': {
          setView('cr');
          ensureMounted();
          CR.dialogs.open('rename', {
            sessionId: sid,
            currentTitle: (d.meta && d.meta.title) || '',
            readOnly: (typeof trackerReadOnly !== 'undefined' && !!trackerReadOnly),
            route: route, parent: parent, routePush: routePush
          });
          return;
        }
        case 'session.model': {
          setView('cr');
          ensureMounted();
          meta = d.meta || {};
          CR.dialogs.open('model', {
            current: meta.model_slot || null,
            currentLabel: meta.model_label || null,
            update: meta.model_update || null,
            sessionId: sid,
            ladder: meta.model_ladder || (window.ExtVT && window.ExtVT.MODEL_LADDER) || ['haiku', 'sonnet', 'opus', 'fable'],
            hints: meta.model_hints || null,
            route: route, parent: parent, routePush: routePush
          });
          return;
        }
        case 'session.effort': {
          setView('cr');
          ensureMounted();
          meta = d.meta || {};
          CR.dialogs.open('effort', {
            current: meta.effort || null,
            ladder: (window.ExtVT && window.ExtVT.EFFORT_LADDER) || ['low', 'medium', 'high', 'xhigh', 'max'],
            route: route, parent: parent, routePush: routePush
          });
          return;
        }
        case 'session.run': {
          if (!route.value) return err('DL-TOKEN', 'run', 'Command', 'run');
          setView('cr');
          ensureMounted();
          CR.dialogs.open('run-output', {
            sessionId: sid, cmd: '', jobId: route.value,
            route: route, parent: parent, routePush: routePush
          });
          return;
        }
        default:
          return;
      }
    });
  }
  function openBoardForGlobal() {
    var apply = function () {
      setView('cr');
      ensureMounted();
      go('board');
    };
    // Keep a global dialog's deep-linked URL: go('board') would sync /board.
    if (window.UI && UI.route && typeof UI.route.suppress === 'function') UI.route.suppress(apply);
    else apply();
  }
  function openFlagsRoute() {
    openBoardForGlobal();
    var open = function () {
      var payload = buildFlagsPayload();
      payload.route = { name: 'flags' };
      payload.parent = { name: 'board' };
      payload.routePush = false;
      dialog('flags', payload);
    };
    if (typeof loadFlags === 'function') Promise.resolve(loadFlags()).then(open, open);
    else open();
  }
  function openTerminalsRoute() {
    openBoardForGlobal();
    if (window.CR && CR.term && typeof CR.term.openManage === 'function') {
      CR.term.openManage({ route: { name: 'terminals' }, parent: { name: 'board' }, routePush: false });
    }
  }
  function openTermRoute(route) {
    openBoardForGlobal();
    var tty = route.tty || '';
    var fail = function () {
      dialogError('DL-ENDED', 'term', {
        route: { name: 'term', tty: tty }, parent: { name: 'board' }, title: 'Terminal',
        back: { label: 'terminals', route: { name: 'terminals' } },
        view: 'terminals', resolver: 'tty'
      });
    };
    if (!tty) { fail(); return; }
    fetch('/api/term/list', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        var terms = (j && j.terminals) || [];
        var hit = null;
        for (var i = 0; i < terms.length; i++) {
          if (String(terms[i].tty) === String(tty)) { hit = terms[i]; break; }
        }
        if (!hit) { fail(); return; }
        if (window.CR && CR.term && typeof CR.term.openManage === 'function') {
          CR.term.openManage({ route: { name: 'term', tty: tty }, parent: { name: 'board' }, routePush: false });
        }
      }).catch(fail);
  }
  function openNewRoute(route) {
    openBoardForGlobal();
    var isFolder = route.name === 'new.folder';
    var opts = {
      route: { name: isFolder ? 'new.folder' : 'new' },
      parent: { name: 'board' },
      routePush: false
    };
    if (getUiMode() === 'next' && window.CR && CR.term && typeof CR.term.openPicker === 'function') {
      CR.term.openPicker(isFolder ? 'cwd' : 'new', opts);
      return;
    }
    if (window.ExtLaunch && typeof window.ExtLaunch.openPicker === 'function') {
      window.ExtLaunch.openPicker(isFolder ? 'cwd' : 'new', opts);
      return;
    }
    if (window.CR && CR.term && typeof CR.term.openPicker === 'function') {
      CR.term.openPicker(isFolder ? 'cwd' : 'new', opts);
    }
  }
  function openPendingRoute(route) {
    openBoardForGlobal();
    var item = route.name === 'pending.item';
    var opts = item
      ? { route: { name: 'pending.item', id: route.id || '' }, parent: { name: 'pending' }, routePush: false }
      : { route: { name: 'pending' }, parent: { name: 'board' }, routePush: false };
    var open = function () {
      if (item) {
        if (typeof openPendingItem === 'function') openPendingItem(route.id || '', opts);
        return;
      }
      if (typeof openPendingList !== 'function') return;
      if (!pendingCache) {
        dialogError('DL-PENDING', 'pending', {
          route: { name: 'pending' }, parent: { name: 'board' }, title: 'Pending work',
          back: { label: 'board', route: { name: 'board' } },
          view: 'pending', resolver: 'pending'
        });
        return;
      }
      openPendingList(pendingCache, opts);
    };
    if (typeof loadPending === 'function') Promise.resolve(loadPending()).then(open, open);
    else open();
  }
  function renderRoute(route) {
    if (!route) return;
    clearRouteNotices();
    // A routed dialog belongs to the URL that opened it. Leaving that URL
    // (Back/Forward, or a different dialog route) closes it silently; the
    // route render below draws the new parent/dialog. A route that is being
    // opened right now has already updated its layer's route, so same() holds
    // and the dialog stays.
    try {
      var frontLayer = (window.UI && UI.modals && typeof UI.modals.front === 'function')
        ? UI.modals.front() : null;
      if (frontLayer && !frontLayer.route && typeof UI.modals.topRouted === 'function') {
        var routed = UI.modals.topRouted();
        if (routed && routed.route.name === 'session.agents') frontLayer = routed;
      }
      if (frontLayer && frontLayer.route && window.UI && UI.route &&
          typeof UI.route.same === 'function') {
        if (UI.route.same(frontLayer.route, route)) return; // already showing it
        if (typeof UI.modals.closeAll === 'function') UI.modals.closeAll({ silent: true });
      }
    } catch (e) {}
    if (route.name === 'error') {
      setView('cr');
      ensureMounted();
      go('board');
      mountRouteNotice(els.viewBoard, route.code || 'DL-ROUTE',
        { label: 'board', route: { name: 'board' } });
      reportRoute(route.code || 'DL-ROUTE', 'route', { view: 'board', resolver: 'route' });
      return;
    }
    if (route.name === 'board') {
      if (route.root) {
        // Bare "/": the server-selected UI mode owns the page, and app.js's
        // start() restores localStorage.sid.
        if (getUiMode() === 'next') { ensureMounted(); go('board'); }
        return;
      }
      setView('cr');
      ensureMounted();
      go('board');
      return;
    }
    if (route.name === 'sessions') {
      setView('cr');
      ensureMounted();
      if (route.q) { try { uiState.set('query', route.q); } catch (e) {} }
      go('sessions');
      return;
    }
    if (route.name === 'session' || route.name.indexOf('session.') === 0) {
      var sid = route.sid || '';
      var token = route;
      var check = (window.UI && UI.route && typeof UI.route.checkSession === 'function')
        ? UI.route.checkSession(sid) : Promise.resolve(true);
      Promise.resolve(check).then(function (ok) {
        // The URL may have moved while the existence check was in flight.
        if (window.UI && UI.route && typeof UI.route.same === 'function' &&
            !UI.route.same(UI.route.current(), token)) return;
        // The async continuation is still part of the router's render: keep the
        // deep-linked URL (a panel route must not collapse to its session).
        var apply = function () {
          if (!ok) {
            setView('cr');
            ensureMounted();
            go('sessions');
            mountRouteNotice(els.viewSessions, 'DL-SESSION',
              { label: 'sessions', route: { name: 'sessions' } });
            reportRoute('DL-SESSION', 'session',
              { sid: sid, view: 'sessions', resolver: 'session' });
            return;
          }
          if (route.name === 'session.panel') {
            setView('cr');
            ensureMounted();
            if (!(window.UI && UI.route && UI.route.validPanel(route.panel))) {
              go('detail', sid);
              mountRouteNotice(els.viewDetail, 'DL-ROUTE',
                { label: 'this session', route: { name: 'session', sid: sid } });
              reportRoute('DL-ROUTE', 'panel',
                { sid: sid, view: 'session.detail', resolver: 'panel' });
              return;
            }
            if (window.CR && CR.detail && typeof CR.detail.revealPanel === 'function') {
              CR.detail.revealPanel(sid, route.panel);
            }
            go('detail', sid);
            return;
          }
          if (route.name !== 'session') {
            openSessionDialog(route);
            return;
          }
          if (getUiMode() === 'next') {
            ensureMounted();
            go('detail', sid);
          } else if (typeof pick === 'function') {
            pick(sid);
          }
        };
        if (window.UI && UI.route && typeof UI.route.suppress === 'function') UI.route.suppress(apply);
        else apply();
      });
      return;
    }
    if (route.name === 'insights') {
      setView('cr');
      ensureMounted();
      go('insights');
      return;
    }
    if (route.name === 'plans' || route.name === 'plans.artifacts') {
      setView('cr');
      ensureMounted();
      if (window.CR && CR.plans && typeof CR.plans.showTab === 'function') {
        CR.plans.showTab(route.name === 'plans.artifacts' ? 'artifacts' : 'plans');
      }
      go('plans');
      return;
    }
    if (route.name === 'config' || route.name === 'config.catalog') {
      setView('cr');
      ensureMounted();
      // Config is a dialog over the board; the deep-linked /config/... URL must
      // survive drawing that parent.
      if (window.UI && UI.route && typeof UI.route.suppress === 'function') {
        UI.route.suppress(function () { go('board'); });
      } else {
        go('board');
      }
      // Login is not routable (it opens a terminal); the plan maps it to the
      // Config Server section with the login button highlighted.
      var show = route.show || '';
      if (show === 'claude-login') show = 'blk:claude-login';
      if (route.name === 'config.catalog') {
        if (window.CR && typeof window.CR.openConfigSection === 'function') {
          window.CR.openConfigSection('Models', {
            openCatalog: true,
            route: { name: 'config', section: 'Models' },
            parent: { name: 'board' },
            routePush: false
          });
        }
        return;
      }
      var section = route.section || 'Interface';
      var valid = !(window.UI && UI.route && typeof UI.route.validSection === 'function') ||
        UI.route.validSection(section);
      if (!valid) {
        if (window.CR && typeof window.CR.openConfigSection === 'function') {
          window.CR.openConfigSection('Interface', {
            show: show,
            route: { name: 'config', section: 'Interface', show: show },
            parent: { name: 'board' },
            routePush: false
          });
        }
        var panel = (window.CR && CR.dialogs && typeof CR.dialogs.topPanel === 'function')
          ? CR.dialogs.topPanel() : null;
        mountRouteNotice(panel, 'DL-SECTION',
          { label: 'Config', route: { name: 'config', section: 'Interface' } });
        reportRoute('DL-SECTION', 'section', { view: 'config', resolver: 'section' });
        return;
      }
      if (window.CR && typeof window.CR.openConfigSection === 'function') {
        window.CR.openConfigSection(section, {
          show: show,
          route: { name: 'config', section: section, show: show },
          parent: { name: 'board' },
          routePush: false
        });
      }
      return;
    }
    if (route.name === 'flags') {
      openFlagsRoute();
      return;
    }
    if (route.name === 'terminals') {
      openTerminalsRoute();
      return;
    }
    if (route.name === 'term') {
      openTermRoute(route);
      return;
    }
    if (route.name === 'new' || route.name === 'new.folder') {
      openNewRoute(route);
      return;
    }
    if (route.name === 'pending' || route.name === 'pending.item') {
      openPendingRoute(route);
      return;
    }
    if (route.name === 'search') {
      setView('cr');
      ensureMounted();
      // The shared all-types results page. Its own open() syncs the URL; the
      // router's dispatch is suppressed, so a deep link keeps its q/type.
      if (window.UI && UI.nav && typeof UI.nav.open === 'function') {
        UI.nav.open('search', { q: route.q || '', type: route.type || '' });
      }
      return;
    }
    if (route.view === 'help') {
      setView('cr');
      ensureMounted();
      go('help');
      if (window.CR && CR.help && typeof CR.help.route === 'function') CR.help.route();
      return;
    }
    // Global/dialog routes (flags, terminals, term, new, pending, session
    // dialogs) are parsed here and rendered by leg 3.
  }

  // Exposed for the Node harness: drive the router/view without a real
  // browser's hashchange and layout.
  window.CR.boot = {
    showView: showView,
    go: go,
    ensureMounted: ensureMounted,
    renderRoute: renderRoute,
    openSessionDialog: openSessionDialog,
    routeFromHash: routeFromHash,
    parseConfigHash: parseConfigHash,
    applyQueryOverride: applyQueryOverride,
    currentHelpTopic: currentHelpTopic,
    helpOpensInSecondTab: helpOpensInSecondTab,
    // Exposed for the Node harness: drive the server-view follow and the
    // localStorage migration without a real browser's boot timer.
    migrateUiView: migrateUiView,
    applyServerUiView: applyServerUiView
  };

  // ----------------------------------------------------------------------
  // One-shot migration: the per-browser localStorage['tracker.ui'] choice moves
  // to the server's UI_VIEW key. If the key exists and the server value is not
  // overridden and differs, POST it and apply it; then remove the key (kept only
  // when the request failed on the network). Earlier browsers lose their
  // per-browser choice; the first one to load sets the server value.
  // ----------------------------------------------------------------------
  function migrateUiView() {
    var stored = null;
    try { stored = localStorage.getItem('tracker.ui'); } catch (e) {}
    if (stored !== 'next' && stored !== 'classic') return;
    var want = stored === 'next' ? 'cr' : 'classic';
    fetch('/api/config').then(function (r) { return r.json(); }).then(function (cfg) {
      var meta = cfg && cfg.UI_VIEW;
      if (!meta) return;
      if (meta.overridden) { try { localStorage.removeItem('tracker.ui'); } catch (e) {} return; }
      if (meta.value === want) { try { localStorage.removeItem('tracker.ui'); } catch (e) {} return; }
      fetch('/api/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({key: 'UI_VIEW', value: want})
      }).then(function (r2) {
        // Apply on THIS load: don't wait for the SSE, whose first event is
        // swallowed (cfgSeen starts null), so relying on it would leave the tab
        // in the Control Room until a reload. Remove the key on ANY HTTP answer
        // (success, or a read-only 403) so a refusal can't re-POST every load;
        // keep it only on a network error, where a retry is worthwhile.
        if (r2.ok) {
          try { localStorage.removeItem('tracker.ui'); } catch (e) {}
          lastServerView = want;
          setView(want);
        } else {
          try { localStorage.removeItem('tracker.ui'); } catch (e) {}
        }
      }).catch(function () { /* keep the key */ });
    }).catch(function () { /* keep the key */ });
  }

  // A view switch made in another tab (config:changed) re-reads /api/config and
  // applies the new UI_VIEW here, so every tab follows the server-owned choice.
  //
  // `config:changed` fires for EVERY config.json change, not just UI_VIEW, so we
  // act only when the server's view value itself differs from the one we last
  // saw. Otherwise a `#config`, `#help` or Insights visit -- which opens the
  // Control Room for this page load only -- would be undone mid-edit by any
  // unrelated setting save. lastServerView holds the last SERVER value (the
  // data-view baked at page load), never a page-load-only local switch.
  var lastServerView = document.documentElement.getAttribute('data-view');
  function applyServerUiView() {
    fetch('/api/config').then(function (r) { return r.json(); }).then(function (cfg) {
      var meta = cfg && cfg.UI_VIEW;
      if (!meta) return;
      var mode = meta.value === 'classic' ? 'classic' : 'cr';
      if (mode === lastServerView) return;
      lastServerView = mode;
      if (window.UI && UI.view && typeof UI.view.set === 'function') UI.view.set(mode);
    }).catch(function () {});
  }

  // ----------------------------------------------------------------------
  // Init — deferred past the end of the whole concatenated <script> (see the
  // file-order note at the top) so every sibling ext_cr_*.js has already run.
  // ----------------------------------------------------------------------
  function init() {
    buildRoots();
    registerNav();
    migrateUiView();
    if (getUiMode() === 'next') setView('cr'); // mounts, themes, refreshes, shows
    if (window.UI && UI.route && typeof UI.route.start === 'function') {
      // One renderer, one popstate listener (inside UI.route). start() also
      // migrates #help/#config to real paths before the first route render.
      UI.route.on(renderRoute);
      UI.route.start();
    } else {
      applyQueryOverride();
      routeFromHash(); // a #help link opened in classic lands in Setup and Help
    }
  }
  setTimeout(init, 0);
})();

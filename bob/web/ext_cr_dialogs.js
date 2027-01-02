/* cr_dialogs.js — Control Room dialog system: the modal host, Help, Config, the
 * file-diff/output/text pop-out, the narration-diagram pop-out, the cross-session
 * flag list, the terminals-at-cap dialog, toast notifications + the desktop-permission
 * nudge, and the three shared state components (emptyState/errorState/degraded) that
 * sibling modules (board, detail, terminal) reuse instead of forking their own.
 *
 * Doc: design_handoff_control_room/04-coverage-and-help.md (source of truth for every
 * string, colour and layout below). NO FETCHING, with ONE narrow exception: every dialog
 * is fed by the payload its opener passes to CR.dialogs.open(name, payload) and none of
 * them call fetch() — except the Config dialog's Board/Terminal/Server rows, which are now
 * real, writable server settings (POST /api/config) and so read their own live state via
 * GET /api/config the moment they open, entirely inside renderConfig()/its own helpers
 * (fetchServerConfig/postConfigValue below). Every other dialog in this file is still fed
 * purely by its opener's payload.
 *
 * NOTE: foundations doc 01 writes tokens as `--surface-raised` etc. The shared contract
 * for this build renames that layer `--ads-*` (confirmed against the prototype's own
 * `.ads-label` / `--ads-line-default` naming, which this file's author independently
 * grepped for — never read as a design source). Every colour/shadow/font rule below
 * reads `var(--ads-<name>, <doc-01 light value>)` — the fallback keeps this module
 * legible before bob/web/cr.css finishes defining the real tokens, it is not a
 * substitute for them.
 */
(function () {
  'use strict';
  window.CR = window.CR || {};

  var _ctx = null;
  var _root = null;      // the `.cr` root element passed to mount()
  var _layer = null;     // dialog-layer host, appended once inside _root
  var _toastHost = null;
  var _stack = [];        // [{name, el, backdrop, opener, trapCleanup, onClose}]
  var _idSeq = 0;
  var _cfgChannel = null;
  // A models push (alias sync, a listing change, an auto-applied role, a revert) re-renders the Models section, so
  // the banner and the role defaults stay current without a client poll. The listener is bound ONCE here at module
  // scope and calls the repaint pointer `modelsSection()` sets — never re-registered per render (the old per-render
  // registration leaked exponentially: every dispatch doubled the listener count, each doing a full DOM rebuild).
  var _modelsRepaint = null;
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('bob:models:changed', function () {
      if (typeof _modelsRepaint === 'function') _modelsRepaint();
    });
  }
  // The Config section names are UI structure (not server policy); the deep-link
  // router reads this one list to validate /config/<Section> instead of keeping
  // a second copy that could drift.
  var CONFIG_SECTIONS = ['Interface', 'Board', 'Terminal', 'Agents', 'Usage', 'Models', 'Notifications', 'Server', 'Tunnel', 'Data files'];

  // ---------------------------------------------------------------------------
  // Shared UI adapters (S3/CR4)
  //
  // ui.js is loaded before this file in the real page, so the production path
  // delegates the DOM builder, icons, the modal host and the toast host to the
  // shared primitives. The legacy implementations below are kept as a fallback
  // for the standalone harnesses that load this file on its own (no ui.js), and
  // for the CR-specific chrome UI.modals does not model (glyph/title/context
  // header, per-dialog Escape hooks, session-scoped teardown).
  // ---------------------------------------------------------------------------

  function uiModals() {
    try {
      if (typeof window !== 'undefined' && window.UI && window.UI.modals &&
          typeof window.UI.modals.open === 'function') return window.UI.modals;
    } catch (e) {}
    return null;
  }

  function uiToast() {
    try {
      if (typeof window !== 'undefined' && window.UI && typeof window.UI.toast === 'function') return window.UI.toast;
    } catch (e) {}
    return null;
  }

  // ---------------------------------------------------------------------------
  // small utilities
  // ---------------------------------------------------------------------------

  function h(tag, attrs, children) {
    if (typeof window !== 'undefined' && window.UI && typeof window.UI.h === 'function') {
      return window.UI.h.apply(window.UI, arguments);
    }
    var el = document.createElement(tag);
    attrs = attrs || {};
    for (var k in attrs) {
      if (!Object.prototype.hasOwnProperty.call(attrs, k)) continue;
      var v = attrs[k];
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'html') el.innerHTML = v;
      else if (k === 'text') el.textContent = v;
      else if (k.indexOf('on') === 0 && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (k === 'aria-hidden' || k.indexOf('aria-') === 0 || k.indexOf('data-') === 0 || k === 'role' || k === 'for' || k === 'tabindex') el.setAttribute(k, v);
      else el.setAttribute(k, v);
    }
    (children || []).forEach(function (c) {
      if (c == null) return;
      el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return el;
  }

  // FIX 4: this used to redeclare its own esc() here — an exact second copy of
  // ext_cr_detail.js's, itself a copy of app.js's global `esc()` (app.js:7) plus quote
  // escaping. The only call site below (a plain digit count, ~line 700) doesn't
  // interpolate into an HTML attribute, so nothing here actually needs the quote
  // handling — this file now falls through to app.js's own top-level `esc()`, reachable
  // by bare name like every other app.js top-level declaration (no local shadow left to
  // block it). ext_cr_detail.js keeps the one quote-escaping esc() Control Room still
  // needs (its attribute-interpolation call sites genuinely require it); REQUIRED
  // ADDITION: app.js's `esc()` should absorb `"`/`'` escaping so even that copy can go.

  // Strips terminal escape sequences for the plain-text `renderRunOutput` pane below.
  // This is NOT ext_run.js's ansiHtml() (SGR -> <span class="aNN">, HTML-escaped) — that
  // renderer earns real colour by building markup, which this pane deliberately does not
  // do (textContent only, per this pass's brief). Dropping the codes instead of leaving
  // them as literal garbage bytes is the cheaper honest middle ground: plain, readable
  // text, still zero HTML risk since nothing here is ever parsed as markup.
  function stripAnsi(s) {
    return (s || '')
      .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '')   // OSC ... BEL/ST
      .replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, '')               // CSI (incl. SGR colour)
      .replace(/\x1b[@-Z\\-_]/g, '')                        // two-char escapes
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, '');        // stray control bytes (keep \r\n)
  }

  function icon(name, cls) {
    if (typeof window !== 'undefined' && window.UI && typeof window.UI.icon === 'function') {
      return window.UI.icon(name, { class: 'cr-glyph' + (cls ? ' ' + cls : ''), cls: cls || '' });
    }
    if (_ctx && typeof _ctx.icon === 'function') {
      // ctx.icon(name) returns an SVG STRING, not a DOM node (see ext_cr_boot.js's
      // icon()) — wrap it to get a real element, matching cr_board.js's icon().
      var svg = _ctx.icon(name);
      if (svg) {
        var wrap = document.createElement('span');
        wrap.innerHTML = svg;
        var node = wrap.firstElementChild;
        if (node) { if (cls) node.classList.add(cls); return node; }
      }
    }
    return fallbackGlyph(name, cls);
  }

  // FIX 5: this table used to carry all 13 of ext_cr_boot.js's GLYPHS entries (pixel-
  // identical, verified by reading that file) just to add one extra key, 'close', that
  // boot's table lacks. icon() above already tries ctx.icon(name) — backed by boot's
  // table — FIRST for every name, so the duplicated entries were only ever reached as a
  // fallback for 'close' itself, or in the (untested-in-practice) case ctx is missing
  // entirely, in which case nothing beyond 'close' had a real local path to fall to
  // anyway. Trimmed to the one key this file actually owns. REQUIRED ADDITION: boot's
  // GLYPHS/icon() should absorb 'close' so this fallback table can go away completely.
  var GLYPH_PATHS = {
    close: 'M6 6l12 12M18 6L6 18'
  };
  function fallbackGlyph(name, cls) {
    var d = GLYPH_PATHS[name] || GLYPH_PATHS.close;
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('class', 'cr-glyph' + (cls ? ' ' + cls : ''));
    var p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', d);
    p.setAttribute('fill', 'none');
    p.setAttribute('stroke', 'currentColor');
    p.setAttribute('stroke-width', '1.75');
    p.setAttribute('stroke-linecap', 'round');
    p.setAttribute('stroke-linejoin', 'round');
    svg.appendChild(p);
    return svg;
  }

  function copyBtn(getText) {
    var btn = h('button', { class: 'cr-copybtn', type: 'button', 'aria-label': 'Copy' },
      [icon('panel'), h('span', { text: 'Copy' })]);
    btn.addEventListener('click', function () {
      var text = getText();
      var done = function () {
        btn.classList.add('is-done');
        btn.querySelector('span').textContent = 'Copied';
        setTimeout(function () {
          btn.classList.remove('is-done');
          btn.querySelector('span').textContent = 'Copy';
        }, 1400);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, done);
      } else {
        var ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        try { document.execCommand('copy'); } catch (e) {}
        document.body.removeChild(ta);
        done();
      }
    });
    return btn;
  }

  function glyph(name, cls, label) {
    var span = h('span', { class: 'cr-emo tn-emo' + (cls ? ' ' + cls : ''), 'aria-hidden': 'true', title: label || null });
    var iconEl = icon(name);
    if (iconEl) span.appendChild(iconEl);
    return span;
  }

  // ---------------------------------------------------------------------------
  // shared state components — exported so board/detail/terminal reuse rather than fork
  // ---------------------------------------------------------------------------

  // CR.dialogs.emptyState({title, body, icon}) -> HTMLElement
  // Doc 04 "Two different empties" — the "nothing yet" case: dashed --ads-line-default box.
  function emptyState(opts) {
    opts = opts || {};
    return h('div', { class: 'cr-state cr-state-empty', role: 'note' }, [
      h('div', { class: 'cr-state-title' }, [opts.title || 'Nothing here yet']),
      h('div', { class: 'cr-state-body' }, [opts.body || 'It will fill in as it works.']),
    ]);
  }

  // CR.dialogs.errorState({title, body}) -> HTMLElement
  // Doc 04 "Two different empties" — the "something broke" case: --ads-surface-failed + line-failed.
  function errorState(opts) {
    opts = opts || {};
    return h('div', { class: 'cr-state cr-state-error', role: 'alert' }, [
      h('div', { class: 'cr-state-title' }, [glyph('alert', 'tn-emo-f'), ' ', opts.title || "Couldn't read this"]),
      h('div', { class: 'cr-state-body' }, [opts.body || 'Everything before the failure is shown.']),
    ]);
  }

  // CR.dialogs.degraded({panelLabel, providerLabel, pill, message, readable, footer}) -> HTMLElement
  // Doc 04 "Degraded provider" card — an explanation, not an empty panel.
  function degraded(opts) {
    opts = opts || {};
    var panelLabel = opts.panelLabel || 'NARRATION';
    var providerLabel = opts.providerLabel || '';
    var pill = opts.pill || 'NOT ON DISK';
    var message = opts.message ||
      "This tool's chat transcript isn't stored anywhere Bob can read. Bob " +
      "is stdlib-only, so it can't decode a proprietary/binary store.";
    var readable = opts.readable ||
      'What IS readable is shown in full: todos and files touched. Nothing is being hidden ' +
      'or approximated.';
    var footer = opts.footer || 'Empty because it cannot exist — not because something broke.';
    return h('div', { class: 'cr-degraded', role: 'note' }, [
      h('div', { class: 'cr-degraded-head' }, [
        h('span', { class: 'cr-degraded-label' }, [panelLabel]),
        h('span', { class: 'cr-degraded-provider' }, [providerLabel]),
      ]),
      h('div', { class: 'cr-degraded-rule' }),
      h('div', { class: 'cr-degraded-pill' }, [pill]),
      h('div', { class: 'cr-degraded-msg' }, [message]),
      h('div', { class: 'cr-degraded-readable' }, [readable]),
      h('div', { class: 'cr-degraded-footer' }, [footer]),
    ]);
  }

  // A dashed, dismissible "turn on desktop alerts" row. Callers (board's top bar owns
  // placement) mount the returned element wherever they like; shown once, ever, unless
  // localStorage is cleared. Never call this on first paint — wait for the first
  // notify-worthy event.
  function notificationNudge() {
    if (localStorage.getItem('cr.notif.nudgeDismissed') === '1') return null;
    if (!('Notification' in window) || Notification.permission !== 'default') return null;
    var row = h('div', { class: 'cr-nudge', role: 'note' }, [
      glyph('bell', 'tn-emo'),
      h('span', { class: 'cr-nudge-text' }, [
        'Desktop alerts are off. Turn them on to hear about finished agents while this tab is in the background.',
      ]),
      h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Allow' }),
      h('button', { class: 'cr-nudge-x', type: 'button', 'aria-label': 'Dismiss', html: '&times;' }),
    ]);
    row.querySelector('.cr-btn').addEventListener('click', function () {
      Notification.requestPermission().then(function () {
        localStorage.setItem('cr.notif.nudgeDismissed', '1');
        row.remove();
      });
    });
    row.querySelector('.cr-nudge-x').addEventListener('click', function () {
      localStorage.setItem('cr.notif.nudgeDismissed', '1');
      row.remove();
    });
    return row;
  }

  // CR.dialogs.showNudgeIfNeeded() — Fix 1c: notificationNudge() was fully built to
  // spec but had ZERO call sites, so it never appeared. This mounts it (floating,
  // bottom-left, clear of the toast stack at bottom-right) the first time this module
  // is asked to — the
  // caller (ext_cr_boot.js) calls it right when it has a real notify-worthy event
  // (a session landing), satisfying "never on first paint". Idempotent per page life:
  // notificationNudge() itself already returns null once dismissed/granted/denied, and
  // _nudgeAttempted stops this from re-querying/re-inserting on every later completion.
  var _nudgeAttempted = false;
  function showNudgeIfNeeded() {
    if (_nudgeAttempted || !_root) return;
    _nudgeAttempted = true;
    var el = notificationNudge();
    if (!el) return;
    el.classList.add('cr-nudge-float');
    _root.appendChild(el);
  }

  // ---------------------------------------------------------------------------
  // toast notifications (capability #51) — a stack in the corner, plus a real
  // Notification() when the tab is backgrounded.
  // ---------------------------------------------------------------------------

  // toast(opts) — opts is EITHER a bare string (used as the title) OR an object.
  // NOTE (Fix 1a — payload contract): ext_cr_boot.js's ~20 confirmation emitters
  // (rename/note/flag/etc.) call `ctx.emit('notify', {text: "..."})`; this function
  // used to read only `opts.title`/`opts.meta`, so every one of those rendered as a
  // blank-bodied generic "Finished" toast. `opts.text` is now accepted as an alias for
  // `opts.title` — the ONE shape going forward is {title, meta} (meta optional, mono
  // submeta line per doc 04's Toast spec), with `text` kept only for that existing
  // caller population and a bare string tolerated too.
  function toast(opts) {
    if (typeof opts === 'string') opts = { title: opts };
    opts = opts || {};
    var shared = uiToast();
    if (shared) {
      // CR4: the shared toast owns the stack, timing and a11y. CR's extra
      // payload shapes map onto it: `text` is the notify-bus alias for title,
      // `meta` the sub-line, `duration` the lifetime, and an action/onClick
      // becomes the toast's action button.
      var sharedOpts = { sub: opts.meta, kind: opts.kind || 'info', ms: opts.duration || 8000 };
      if (opts.actionLabel && typeof opts.onAction === 'function') {
        sharedOpts.action = { label: opts.actionLabel, onClick: opts.onAction };
      } else if (typeof opts.onClick === 'function') {
        sharedOpts.action = { label: opts.actionLabel || 'Open', onClick: opts.onClick };
      }
      shared(opts.title || opts.text || 'Finished', sharedOpts);
      return function () {};
    }
    if (!_toastHost) return;
    var title = opts.title || opts.text || 'Finished';
    var dismissed = false;
    var timer = null;
    var el = h('div', { class: 'cr-toast', role: 'status' }, [
      glyph(opts.icon || 'check', opts.iconClass || 'tn-emo-d'),
      h('div', { class: 'cr-toast-body' }, [
        h('div', { class: 'cr-toast-title' }, [title]),
        opts.meta ? h('div', { class: 'cr-toast-meta' }, [opts.meta]) : null,
      ]),
      opts.actionLabel ? h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: opts.actionLabel }) : null,
      h('button', { class: 'cr-toast-x', type: 'button', 'aria-label': 'Dismiss', html: '&times;' }),
    ]);
    function dismiss() { if (dismissed) return; dismissed = true; clearTimeout(timer); el.remove(); }
    var actionBtn = el.querySelector('.cr-btn');
    if (actionBtn) actionBtn.addEventListener('click', function (e) { e.stopPropagation(); if (opts.onAction) opts.onAction(); dismiss(); });
    el.querySelector('.cr-toast-x').addEventListener('click', function (e) { e.stopPropagation(); dismiss(); });
    // opts.onClick — a click anywhere else on the toast body (not the action/dismiss
    // buttons, which stop propagation above). Used by checkTunnelOnBoot() below to jump
    // straight to Config's Tunnel tab from the "tunnel restored" toast; generic to any
    // future caller that wants a clickable toast.
    if (typeof opts.onClick === 'function') {
      el.classList.add('cr-toast-clickable');
      el.addEventListener('click', function () { opts.onClick(); dismiss(); });
    }
    function arm() { timer = setTimeout(dismiss, opts.duration || 8000); }
    function disarm() { clearTimeout(timer); }
    el.addEventListener('mouseenter', disarm);
    el.addEventListener('mouseleave', function () { if (!document.hidden) arm(); });
    el.addEventListener('focusin', disarm);
    el.addEventListener('focusout', function () { if (!document.hidden) arm(); });
    _toastHost.appendChild(el);
    if (!document.hidden) arm(); // "never auto-dismiss while [the tab is] focused" — see NOTE below

    // FIX 3 (real bug, reported twice): this used to also raise `new Notification(...)`
    // here whenever the tab was hidden (soundOn-gated as of FIX 2 above) — but this
    // function is the SAME toast() called for every routine confirmation on the bus
    // (rename/note/flag/run-command/etc., ~20 call sites in ext_cr_boot.js), not just
    // real completions. A desktop Notification carries the OS's own notification sound
    // by default, so backgrounding the tab and, say, renaming a session or resolving a
    // flag popped an audible alert — exactly the "sound every time" complaint, and
    // exactly the classic dashboard's app.js toast() (~app.js:1139) never does this: it
    // is purely a visual banner, full stop. The ONE place a real completion is allowed
    // to raise a desktop Notification is app.js's own notifyDone() (app.js ~1152,
    // soundOn-gated, called unchanged via ext_cr_boot.js's wrapper for every genuine
    // running->done transition) — already independent of this function entirely, so
    // deleting this block loses no real-completion alert, only the spurious ones this
    // function was never supposed to raise.
    return dismiss;
  }
  // NOTE: doc 04 reads "Auto-dismiss 8s; pause on hover; never auto-dismiss while
  // focused." The most consistent reading with "Desktop notification — only when the
  // tab is backgrounded" (the very next bullet) is PAGE focus, not element focus — a
  // toast should sit still while you're actively looking at the tab. Implemented that
  // way: the arm()/disarm() pair above also keys off document.hidden.

  // ---------------------------------------------------------------------------
  // focus trap + dialog host
  // ---------------------------------------------------------------------------

  var FOCUSABLE = 'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])';

  function trapFocus(container) {
    function within(list) { return Array.prototype.slice.call(container.querySelectorAll(FOCUSABLE)).filter(function (n) { return n.offsetParent !== null || n === document.activeElement; }); }
    function onKeydown(e) {
      if (e.key !== 'Tab') return;
      var f = within();
      if (!f.length) { e.preventDefault(); return; }
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
    container.addEventListener('keydown', onKeydown);
    return function () { container.removeEventListener('keydown', onKeydown); };
  }

  function topEntry() { return _stack[_stack.length - 1] || null; }

  function onDocKeydown(e) {
    if (e.key !== 'Escape') return;
    var top = topEntry();
    if (!top) return;
    if (typeof top.onEscape === 'function' && top.onEscape() === true) { e.preventDefault(); return; }
    e.preventDefault();
    close();
  }

  // A config write happened in this tab or another one. Re-read the open Config
  // dialog's live values (not the whole page) so a second tab cannot keep
  // showing a stale setting. Help's own state route refreshes separately.
  function configChanged() {
    _stack.slice().forEach(function (entry) {
      if (entry && entry.name === 'config' && typeof entry.update === 'function') {
        try { entry.update({ configChanged: true }); } catch (e) {}
      }
    });
  }

  // CR.dialogs.mount(rootEl, ctx)
  function mount(rootEl, ctx) {
    _ctx = ctx;
    _root = rootEl;
    _layer = h('div', { class: 'cr-dialog-layer', 'aria-hidden': 'true' });
    _toastHost = h('div', { class: 'cr-toast-host', 'aria-live': 'polite' });
    _root.appendChild(_layer);
    _root.appendChild(_toastHost);
    // UI.modals installs the one document Escape router in the real page.
    // The legacy router is only for standalone harnesses that load this file
    // without ui.js (and for the extracted-function tests).
    if (!uiModals()) document.addEventListener('keydown', onDocKeydown);
    if (ctx && typeof ctx.on === 'function') {
      // Shared bus convention (documented in the handoff report): any module can raise
      // a toast without depending on this module directly by emitting 'notify'.
      ctx.on('notify', function (payload) { toast(payload || {}); });
      ctx.on('dialog:open', function (payload) { open((payload && payload.name) || '', payload && payload.data); });
      ctx.on('dialog:close', function () { close(); });
    }
    checkTunnelOnBoot();
    if (ctx && typeof ctx.on === 'function') {
      ctx.on('config:changed', configChanged);
    }
    // Setup and Help posts "state changed, re-read" on this channel after a
    // config write; an open Config dialog re-reads its own live values.
    try {
      if (!_cfgChannel && typeof BroadcastChannel === 'function') {
        _cfgChannel = new BroadcastChannel('bob-help');
        if (typeof _cfgChannel.unref === 'function') _cfgChannel.unref();
        _cfgChannel.onmessage = function (ev) {
          var d = ev && ev.data !== undefined ? ev.data : ev;
          if (d === 'state changed' || (d && d.type === 'state changed')) configChanged();
        };
      }
    } catch (e) {}
  }

  // Boot-time "tunnel restored" popup. A tunnel can survive a server restart
  // (cloudflared child kept running, or reattached) -- GET /api/tunnel's `autostarted`
  // flag distinguishes that from a tunnel THIS page session just started by flipping the
  // switch. Shown once per boot per tab (sessionStorage, keyed by the tunnel's own
  // `started` epoch so a genuinely NEW tunnel after a later restart warns again even in
  // the same tab). Every storage access is try/caught -- a private window or blocked
  // site data must not break page load over a nice-to-have popup.
  function checkTunnelOnBoot() {
    fetchTunnelPublic(function (t) {
      if (!t || !t.on || !t.autostarted) return;
      var key = 'cr-tunnel-warned';
      var already = null;
      try { already = sessionStorage.getItem(key); } catch (e) {}
      if (already === String(t.started)) return;
      toast({
        title: 'Tunnel restored — this dashboard is reachable from the internet',
        meta: t.url || 'connecting…',
        icon: 'alert', iconClass: 'tn-emo-a',
        duration: 12000,
        onClick: function () { open('config', { section: 'Tunnel' }); },
      });
      try { sessionStorage.setItem(key, String(t.started)); } catch (e) {}
    });
  }

  function buildChrome(name, title, emo, contextStr, wide, emoCls) {
    var titleId = 'cr-dlg-title-' + (++_idSeq);
    var backdrop = h('div', { class: 'cr-backdrop' });
    var panel = h('div', {
      class: 'cr-dialog' + (wide ? ' cr-dialog-wide' : ''),
      role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId,
      'data-cr-dialog': name,
    });
    var head = h('div', { class: 'cr-dialog-head' }, [
      h('div', { class: 'cr-dialog-heading' }, [
        // emo: an icon NAME (see the sprite symbol list); emoCls: role-tint
        // class for it (e.g. 'tn-emo-f' for the flags dialog) — defaults to
        // the base tint when omitted.
        emo ? glyph(emo, emoCls || null) : null,
        h('h2', { id: titleId, class: 'cr-dialog-title' }, [title]),
      ]),
      h('div', { class: 'cr-dialog-context' }, [contextStr || '']),
      h('button', { class: 'cr-dialog-close', type: 'button', 'aria-label': 'Close (Esc)' }, [icon('close')]),
    ]);
    var body = h('div', { class: 'cr-dialog-body' });
    panel.appendChild(head);
    panel.appendChild(body);
    head.querySelector('.cr-dialog-close').addEventListener('click', close);
    backdrop.addEventListener('mousedown', function (e) { if (e.target === backdrop) close(); });
    return { backdrop: backdrop, panel: panel, body: body };
  }

  // CR4: host a CR dialog in the shared UI.modals stack via its adopt path.
  // The CR wrap becomes UI's scrim (`.ui-scrim`), and the builder's own
  // `.cr-dialog` panel becomes UI's `.modal` layer element — so every builder
  // keeps a live `chrome.panel` (isConnected, title/context updates, terminal
  // focus) while UI owns stacking, Escape, focus trap and scroll lock.
  // `entry.rawClose` bypasses the agent-map Escape hook; the wrapped
  // `layer.close` is what UI's Escape router calls, so the hook still gets
  // first refusal (close the slide-over pane, not the dialog).
  function openHosted(modals, name, payload, built, opener) {
    var wrap = h('div', { class: 'cr-dialog-wrap' });
    var panel = built.panel;
    if (panel && panel.classList && panel.classList.add) panel.classList.add('modal');
    if (wrap.appendChild) wrap.appendChild(panel);
    if (_layer && _layer.appendChild) _layer.appendChild(wrap);
    var entry = {
      name: name, wrap: wrap, panel: panel, opener: opener, update: built.update,
      wantsPoll: !!built.wantsPoll,
      sid: (payload && payload.sessionId) || '',
      wantsSession: !!built.wantsSession,
      onEscape: built.onEscape, onClose: built.onClose,
      route: (payload && payload.route) || null,
      parent: (payload && payload.parent) || null,
      hosted: true,
    };
    var layer = modals.open({
      adopt: wrap,
      route: entry.route,
      parent: entry.parent,
      routePush: payload && payload.routePush,
      onClose: function () {
        var i = _stack.indexOf(entry);
        if (i >= 0) _stack.splice(i, 1);
        if (wrap && typeof wrap.remove === 'function') wrap.remove();
        if (typeof entry.onClose === 'function') { try { entry.onClose(); } catch (e) {} }
        if (!_stack.length && _layer) _layer.setAttribute('aria-hidden', 'true');
        if (entry.opener && typeof entry.opener.focus === 'function') {
          try { entry.opener.focus({ preventScroll: true }); } catch (e2) {}
        }
        if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('dialog:closed', { name: entry.name });
      },
    });
    entry.layer = layer;
    entry.rawClose = layer.close;
    layer.close = function () {
      if (typeof entry.onEscape === 'function' && entry.onEscape({ silent: !!layer._silent }) === true) return;
      entry.rawClose();
    };
    // A scrim click is a plain dismiss (the old .cr-backdrop called close()
    // directly), not an Escape: bypass the onEscape hook.
    if (wrap && typeof wrap.addEventListener === 'function') {
      wrap.addEventListener('click', function (e) {
        if (!e || e.target !== wrap) return;
        if (typeof e.stopImmediatePropagation === 'function') e.stopImmediatePropagation();
        entry.rawClose();
      }, true);
    }
    if (_layer && _layer.setAttribute) _layer.setAttribute('aria-hidden', 'false');
    _stack.push(entry);
    if (typeof built.onPanel === 'function') built.onPanel(panel);
    var f = panel && panel.querySelector ? panel.querySelector(FOCUSABLE) : null;
    try { (f || panel).focus({ preventScroll: true }); } catch (e3) {}
    if (!f && panel && panel.setAttribute) panel.setAttribute('tabindex', '-1');
    if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('dialog:opened', { name: name });
  }

  // CR.dialogs.open(name, payload)
  //
  // Ground-truth check against the sibling modules already on disk (cr_detail.js,
  // cr_term.js) found several dialogs opened MORE THAN ONCE for the same name in
  // quick succession, with progressively richer payloads — e.g. "directory-picker"
  // opens immediately with {loading:true}, then again once GET /api/term/cwds
  // resolves; "manage-terminals" opens with an empty list then again with real
  // data or an error. Re-opening the same name while it's already the topmost
  // dialog updates it in place (via the builder's own `update`) instead of
  // stacking a second copy on top of itself.
  function open(name, payload) {
    // Config is a global dialog; its section is a real-path route. A caller that
    // already supplied a route (a deep link) keeps it; otherwise the section is
    // the route, so closing the dialog returns to the board.
    if (name === 'config' && window.UI && UI.route) {
      var cfgRoute = {
        name: 'config',
        section: (payload && payload.section) || 'Interface',
        show: (payload && payload.show) || ''
      };
      var routed = window.UI.modals && typeof window.UI.modals.open === 'function';
      if (routed) {
        payload = Object.assign({}, payload, {
          route: (payload && payload.route) || cfgRoute,
          parent: (payload && payload.parent) || { name: 'board' }
        });
      } else if (typeof UI.route.sync === 'function') {
        // Standalone harness without UI.modals: keep the old URL sync.
        UI.route.sync(cfgRoute, { replace: !!cfgRoute.show });
      }
    }
    var top = topEntry();
    if (top && top.name === name && typeof top.update === 'function') {
      if (payload && payload.sessionId) top.sid = payload.sessionId;
      if (payload && payload.route && window.UI && UI.route) {
        var sameTop = !!(top.route && typeof UI.route.same === 'function' && UI.route.same(top.route, payload.route));
        top.route = payload.route;
        top.parent = payload.parent || top.parent;
        if (top.layer) top.layer.route = payload.route;
        // A richer payload for the same open dialog replaces its entry; it is
        // not a new history stop.
        if (!sameTop && payload.routePush !== false && typeof UI.route.sync === 'function') {
          UI.route.sync(payload.route, { replace: true, layerId: top.layer && top.layer._dlk });
        }
      }
      top.update(payload || {});
      return;
    }
    var builder = REGISTRY[name];
    if (!builder) { return; }
    var opener = document.activeElement;
    var built = builder(payload || {});
    if (!built) return;
    var sharedModals = null;
    try {
      if (typeof window !== 'undefined' && window.UI && window.UI.modals &&
          typeof window.UI.modals.open === 'function') sharedModals = window.UI.modals;
    } catch (e) {}
    if (sharedModals) { openHosted(sharedModals, name, payload || {}, built, opener); return; }
    var wrap = h('div', { class: 'cr-dialog-wrap' }, [built.backdrop, built.panel]);
    _layer.appendChild(wrap);
    _layer.setAttribute('aria-hidden', 'false');
    var untrap = trapFocus(built.panel);
    // wantsPoll: an opt-in flag a dialog's builder sets on the object it returns
    // (alongside backdrop/panel/update) to declare "feed me the poll broadcast".
    // update() below refuses to forward a poll-tagged payload to any dialog that
    // didn't opt in — see update()'s own comment for why this lives at the seam.
    var entry = { name: name, wrap: wrap, panel: built.panel, opener: opener, untrap: untrap, update: built.update, wantsPoll: !!built.wantsPoll,
      sid: (payload && payload.sessionId) || '',   // '' = session-less (flags, help, config...)
      wantsSession: !!built.wantsSession, onEscape: built.onEscape, onClose: built.onClose };
    _stack.push(entry);
    if (typeof built.onPanel === 'function') built.onPanel(built.panel);
    // Focus the first focusable control, else the panel itself.
    var f = built.panel.querySelector(FOCUSABLE);
    (f || built.panel).focus({ preventScroll: true });
    if (!f) built.panel.setAttribute('tabindex', '-1');
    if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('dialog:opened', { name: name });
  }

  // CR.dialogs.close() — closes the topmost dialog only. The hosted path goes
  // through UI.modals (rawClose bypasses the agent-map Escape hook, matching
  // the old direct close()); UI's onClose does the shared teardown.
  function close() {
    var entry = topEntry();
    if (!entry) return;
    if (entry.hosted) { entry.rawClose(); return; }
    _stack.pop();
    entry.untrap();
    entry.wrap.remove();
    if (typeof entry.onClose === 'function') { try { entry.onClose(); } catch (e) {} }
    if (!_stack.length) _layer.setAttribute('aria-hidden', 'true');
    if (entry.opener && typeof entry.opener.focus === 'function') {
      try { entry.opener.focus({ preventScroll: true }); } catch (e) {}
    }
    if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('dialog:closed', { name: entry.name });
  }

  // CR.dialogs.closeSession(keepSid) — session switch: tear down every dialog bound to a session
  // other than keepSid (same teardown as close()). Session-less dialogs (sid '') stay open.
  function closeSession(keepSid) {
    if (!_layer) return;
    // Iterate a copy: the hosted onClose splices the live stack.
    _stack.slice().forEach(function (entry) {
      if (!entry.sid || entry.sid === keepSid) return;
      if (entry.hosted) { entry.rawClose(); return; }
      var i = _stack.indexOf(entry);
      if (i >= 0) _stack.splice(i, 1);
      entry.untrap();
      entry.wrap.remove();
      if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('dialog:closed', { name: entry.name });
    });
    if (!_stack.length) _layer.setAttribute('aria-hidden', 'true');
  }

  // CR.dialogs.update(state) — forwarded to the topmost dialog's own updater, if any.
  //
  // SEAM FIX: this is the ONLY caller ext_cr_boot.js's SIDE_EXT poll hook uses (it
  // broadcasts {kind:'poll', flags, sessions, now} on every ~5s poll tick so the
  // Flags dialog stays live without a second fetch loop) — and it used to forward
  // that blob to WHICHEVER dialog happened to be topmost, unconditionally. A dialog
  // that never asked for poll data (e.g. the directory picker, mid "+ New terminal"
  // flow) would have its real payload clobbered the moment a poll tick landed while
  // it was on screen. Fixing this per-dialog (as manage-terminals's own `update`
  // closure below does, belt-and-braces) only protects the dialogs someone
  // remembered to guard — the next dialog anyone adds inherits the bug by default.
  // Fixing it HERE instead flips that default: a poll-tagged payload is refused
  // unless the dialog's own builder opted in (`wantsPoll: true` on the object it
  // returns from open()/REGISTRY[name](...) — see renderFlagsList, the one real
  // consumer). Every other update() caller (a dialog's own re-open with a richer
  // payload, via open()'s same-name dedupe path above) never carries `kind:'poll'`
  // and is unaffected.
  function update(state) {
    var top = topEntry();
    if (!top || typeof top.update !== 'function') return;
    if (state && state.kind === 'poll' && !top.wantsPoll) return;
    if (state && (state.kind === 'session' || state.kind === 'agent-detail') && !top.wantsSession) return;
    top.update(state);
  }

  // ---------------------------------------------------------------------------
  // Help dialog
  // ---------------------------------------------------------------------------

  // Providers actually registered in bob/registry.py (4, matching "4 tools" in
  // the stat block) and where each is known — from the project README — to degrade.
  //
  // Fix 3: each entry now also carries `ids` — the REAL source/provider identifier(s)
  // a session can carry (bob/web/app.js's own SRC map: "auggie", "augment-vscode",
  // "augment-cursor", plus Claude's own cli/claude-desktop/sdk-cli/claude-vscode/"" —
  // registry.py's unprefixed provider is the fallback). The audit's "live path silently
  // skipped Auggie" finding was a caller pattern-matching a display NAME (or a fuzzy
  // /augment/i.test() that a literal "auggie" string never trips, so it fell through to
  // a default) instead of the real value — providerNoteFor() below is the single correct
  // lookup so every consumer (this dialog's Per-tool tab, ext_cr_detail.js's degraded()
  // callers) shares one answer instead of re-deriving it.
  var PROVIDER_NOTES = [
    { name: 'Claude Code', ids: ['', 'cli', 'claude-desktop', 'sdk-cli', 'claude-vscode'], ok: 'Full support, incl. background agents & shells and PR attribution.' },
    { name: 'Auggie', ids: ['auggie'], ok: 'Full narration/todos/files/commands.', degraded: 'No background-work model — capability 48 shows empty-because-it-cannot-exist, not broken.' },
    { name: 'Augment (VS Code)', ids: ['augment-vscode'], degraded: 'Chat transcript lives in a per-workspace LevelDB Bob cannot decode — narration degrades honestly; todos and files still read in full.' },
    { name: 'Augment (Cursor)', ids: ['augment-cursor'], degraded: 'Same LevelDB limitation as Augment (VS Code).' },
  ];

  // CR.dialogs.providerNoteFor(source) -> the matching PROVIDER_NOTES entry, or null if
  // `source` isn't one of the four known providers. `source` is the session's real
  // meta.source/source value (case-insensitive) — never a display name.
  function providerNoteFor(source) {
    var key = String(source == null ? '' : source).toLowerCase();
    for (var i = 0; i < PROVIDER_NOTES.length; i++) {
      if (PROVIDER_NOTES[i].ids.indexOf(key) !== -1) return PROVIDER_NOTES[i];
    }
    return null;
  }

  // ---------------------------------------------------------------------------
  // Config dialog — real parameters only (bob/config.py)
  // ---------------------------------------------------------------------------

  var CFG_PREF_KEYS = {
    theme: null, // routed through ctx.theme, not localStorage, to avoid a second source of truth
    // Fix 2a: the rail's REAL key is 'tracker.rail.mode' (a raw string
    // 'auto'|'open'|'collapsed' — see readRailPref/writeRailPref below), not a JSON
    // boolean under 'cr.railOpen'. Reset to defaults must clear the key the rail
    // actually reads, or it silently resets everything EXCEPT the rail. The two dead
    // predecessors are listed after it so a stray value from an earlier build still
    // gets cleared.
    railMode: 'tracker.rail.mode',
    railLegacy: 'tracker.rail',
    railOpen: 'cr.railOpen',
    cardsFolded: 'cr.cardsFolded',
    progressView: 'cr.progressView',
    // Board tiles is no longer a browser preference: config.BOARD_INITIAL is
    // the server-owned first-screen size (served on /api/list as
    // X-Board-Initial). The old `cr.boardTileCount` key is intentionally NOT
    // listed here — renderConfig removes any stored value once on open.
    pollMs: 'cr.pollIntervalMs',
    desktopNotif: 'cr.notif.enabled',
    sound: 'cr.notif.sound',
    helpSkips: 'cr.help.skips',
    helpLast: 'cr.help.last',
    helpHints: 'cr.help.hints',
  };

  // Env-var chip text for each server config.json key (config.py's EDITABLE/VALIDATORS
  // universe, plus AUTH which is displayed but never posted) — purely cosmetic labelling,
  // matches the exact env var name each key falls back to per config.py's own _ENV_NAME.
  var _ENVCHIP = {
    LIVE_WINDOW: null,   // never had an env var of its own — config.json > built-in default
    HEADER_LINE: null,   // ditto
    NOTIFY_CMD: null,
    NOTIFY_MIN_TURN: null,
    BYPASS_PERMISSIONS: null,   // no env var -- config.json > built-in default
    EXTERNAL_TERMINAL: null,
    TERM_THEME: null,    // no env var -- config.json > built-in default
    UI_VIEW: null,      // no env var -- config.json > built-in default
    ICON_STYLE: null,    // ditto — no env var, config.json > built-in default
    ICON_SCALE: null,    // ditto — no env var, config.json > built-in default
    TERM_RENDERER: 'BOB_TERM_RENDERER',
    MAX_TERMS: 'BOB_MAX_TERMS',
    TERM_IDLE_TTL_MIN: 'BOB_TERM_IDLE_TTL_MIN',
    SNAPSHOT_TTL_MIN: 'BOB_SNAPSHOT_TTL_MIN',
    BOARD_INITIAL: 'BOB_BOARD_INITIAL',
    BOARD_PAGE: 'BOB_BOARD_PAGE',
    PENDING_INTERVAL: 'BOB_PENDING_INTERVAL',
    PENDING_CLEAN: 'BOB_PENDING_CLEAN',
    TERMINAL: 'BOB_TERMINAL',
    TERM_APP: 'BOB_TERM_APP',
    GATEWAY: null,       // ditto — no env var, config.json > built-in default
    OPENROUTER_LAUNCHER: null,
    OPENROUTER_SLOTS_FILE: null,
    TERM_ALLOW: 'BOB_TERM_ALLOW',
    PORT: 'PORT',
    HOST: 'HOST',
  };

  function readPref(key, dflt) {
    try {
      var raw = localStorage.getItem(key);
      if (raw == null) return dflt;
      return JSON.parse(raw);
    } catch (e) { return dflt; }
  }
  function writePref(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {}
    if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('cr:pref', { key: key, value: val });
  }

  // Fix 2a — the session rail (ext_cr_board.js) reads/writes the RAW STRING key
  // 'tracker.rail.mode' (never JSON, never a boolean). Config must write that SAME
  // key/vocabulary, not a parallel 'cr.railOpen' boolean nothing reads.
  // The vocabulary is TRI-state — 'auto' | 'open' | 'collapsed', default 'auto'
  // — and must stay in lockstep with applyRailMode() in ext_cr_board.js. 'auto'
  // defers to the view/breakpoint rules (collapsed in the detail view and on the
  // board at 1025-1279px, open otherwise); 'open'/'collapsed' are an explicit
  // user choice that overrides them. Two-stating it here would silently destroy
  // 'auto' the first time anyone touched this row.
  function readRailPref() {
    try {
      var v = localStorage.getItem('tracker.rail.mode');
      return (v === 'open' || v === 'collapsed') ? v : 'auto';
    } catch (e) { return 'auto'; }
  }
  function writeRailPref(mode) {
    if (mode !== 'open' && mode !== 'collapsed') mode = 'auto';
    try { localStorage.setItem('tracker.rail.mode', mode); } catch (e) {}
    if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('cr:pref', { key: 'tracker.rail.mode', value: mode });
  }


  function cfgRow(label, envVar, sub, control, restart) {
    // `control` may be a single element or an array (e.g. [control, statusBadge()]) --
    // [].concat() flattens either shape into a flat child list without treating a bare
    // DOM node as iterable.
    return h('div', { class: 'cr-cfg-row' }, [
      h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, [label, envVar ? h('code', { class: 'cr-envchip' }, [envVar]) : null]),
        h('div', { class: 'cr-cfg-row-sub' }, [
          sub,
          restart ? h('span', { class: 'cr-restart-note' }, ['Takes effect on restart']) : null,
        ]),
      ]),
      h('div', { class: 'cr-cfg-row-control' }, [].concat(control)),
    ]);
  }

  function segmented(options, value, onChange) {
    var wrap = h('div', { class: 'cr-segmented', role: 'radiogroup' });
    options.forEach(function (opt) {
      var btn = h('button', {
        class: 'cr-seg-btn' + (opt[0] === value ? ' is-active' : ''),
        type: 'button', role: 'radio', 'aria-checked': opt[0] === value ? 'true' : 'false', text: opt[1],
      });
      btn.addEventListener('click', function () {
        Array.prototype.forEach.call(wrap.children, function (b) { b.classList.remove('is-active'); b.setAttribute('aria-checked', 'false'); });
        btn.classList.add('is-active'); btn.setAttribute('aria-checked', 'true');
        onChange(opt[0]);
      });
      wrap.appendChild(btn);
    });
    return wrap;
  }

  function toggleCtl(value, onChange) {
    var btn = h('button', { class: 'cr-toggle' + (value ? ' is-on' : ''), type: 'button', role: 'switch', 'aria-checked': value ? 'true' : 'false' }, [h('span', { class: 'cr-toggle-knob' })]);
    btn.addEventListener('click', function () {
      var v = !btn.classList.contains('is-on');
      btn.classList.toggle('is-on', v);
      btn.setAttribute('aria-checked', v ? 'true' : 'false');
      onChange(v);
    });
    return btn;
  }

  function sliderCtl(min, max, value, onChange, suffix) {
    var out = h('span', { class: 'cr-slider-val cr-mono' }, [String(value) + (suffix || '')]);
    var input = h('input', { class: 'cr-slider', type: 'range', min: min, max: max, value: value });
    input.addEventListener('input', function () {
      out.textContent = input.value + (suffix || '');
      onChange(Number(input.value));
    });
    return h('div', { class: 'cr-slider-wrap' }, [input, out]);
  }

  function readonlyField(text) {
    return h('span', { class: 'cr-readonly cr-mono' }, [text]);
  }

  // ---------------------------------------------------------------------------
  // Config dialog: server-backed controls (POST /api/config). This is the ONE
  // exception to this module's own "no fetch()" rule stated at the top of the file —
  // that rule predates a write route existing at all (Fix 2f's own comment below
  // verified there was NO /api/config route when it was written). A dialog that can
  // now WRITE a server setting has to read the value it's editing live too, both to
  // show the real current state on open and to reflect what the server actually
  // accepted after a save (never just echo back what the user typed) -- kept
  // entirely local to renderConfig()/its helpers, every other dialog in this file
  // is still fed purely by its opener's payload.
  // ---------------------------------------------------------------------------

  function fetchServerConfig(cb) {
    fetch('/api/config').then(function (r) { return r.json(); })
      .then(function (d) { cb(d || {}); })
      .catch(function () { cb(null); });
  }

  function postConfigValue(key, value, cb, expect) {
    var body = { key: key, value: value };
    if (expect !== undefined) body.expect = expect;     // compare-and-set (role saves)
    fetch('/api/config', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(function (r) {
      return r.json().then(function (d) {
        if (r.ok && window.CR && window.CR.help && typeof window.CR.help.signal === 'function') {
          // Other tabs re-read Setup and Help; this tab's own row already updated.
          window.CR.help.signal([key]);
        }
        cb(r.ok, d);
      });
    }).catch(function (e) { cb(false, { error: String((e && e.message) || e) }); });
  }

  // The Model catalog's "Set role": that one role, compare-and-set on the saved text.
  function setCatalogRole(d, ctx, role, id, cb) {
    var changes = {}; changes[role] = id;
    window.ExtModels.roleSaves.save(d, changes, postConfigValue, function (ok, resp) {
      ctx.roleDefaults = (d.defaults && d.defaults.roles) || {};
      cb(ok, resp);
    });
  }

  // Tunnel section (bob/config.py's "Tunnel management" -- see its module comment for
  // the full design). Three routes, deliberately separate from the config.json ones above:
  // GET /api/tunnel never carries the raw user/pass, only whether each is set -- so a plain
  // dialog-open fetch (same "read live the moment it opens" pattern as fetchServerConfig)
  // can't leak a credential just by happening. The raw value only ever comes back from GET
  // /api/tunnel/reveal, called exactly once per explicit "Show" click (see renderConfig's
  // Tunnel section below) -- never on open, never cached past that click.
  function fetchTunnelPublic(cb) {
    fetch('/api/tunnel').then(function (r) { return r.json(); })
      .then(function (d) { cb(d || null); })
      .catch(function () { cb(null); });
  }

  function fetchTunnelReveal(cb) {
    fetch('/api/tunnel/reveal').then(function (r) { return r.json(); })
      .then(function (d) { cb(d || null); })
      .catch(function () { cb(null); });
  }

  function postTunnelValue(key, value, cb) {
    fetch('/api/tunnel', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: key, value: value }),
    }).then(function (r) { return r.json().then(function (d) { cb(r.ok, d); }); })
      .catch(function (e) { cb(false, { error: String((e && e.message) || e) }); });
  }

  // POST /api/tunnel/ctl {action: 'start'|'stop'|'rotate'|'rotate_creds'} -- the tunnel
  // switch, "Rotate URL" and "Rotate credentials" all funnel through this one call. The
  // response is the SAME merged status dict GET /api/tunnel returns (on/url/pid/started/
  // expires/error/cloudflared/autostarted), plus (rotate_creds always, start when creds
  // were blank and got auto-generated) user/pass/share_url/generated:true -- callers
  // assign the response straight onto the local `tunnel` snapshot.
  function postTunnelCtl(action, cb) {
    fetch('/api/tunnel/ctl', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: action }),
    }).then(function (r) { return r.json().then(function (d) { cb(r.ok, d); }); })
      .catch(function (e) { cb(false, { error: String((e && e.message) || e) }); });
  }

  // Renders the Tunnel switch row's status text, persistently (no fade-out timer, unlike
  // showStatus() above -- this reflects the tunnel's actual current state, not a transient
  // save confirmation). Priority: an explicit error from the last ctl call always wins;
  // else a missing `cloudflared` binary is surfaced proactively (the toggle stays usable --
  // the server itself returns the same message once you try); else "connecting…" while
  // `on` but no `url` yet; else, once a url exists, the local HH:MM `expires` reads until.
  function paintTunnelStatus(el, t) {
    t = t || {};
    var text = '', failed = false;
    if (t.error) { text = t.error; failed = true; }
    else if (t.cloudflared === false) { text = 'cloudflared not found — brew install cloudflared'; failed = true; }
    else if (t.on && !t.url) { text = 'connecting…'; }
    else if (t.url) {
      var exp = t.expires ? new Date(t.expires * 1000) : null;
      text = exp
        ? ('open until ' + ('0' + exp.getHours()).slice(-2) + ':' + ('0' + exp.getMinutes()).slice(-2))
        : 'open';
    }
    el.textContent = text;
    el.classList.toggle('is-failed', failed);
    el.classList.toggle('is-info', !failed && !!text);
  }

  // The Tunnel switch (Config → Tunnel, and Setup and Help's "Start the tunnel"
  // step): one shared implementation, so the disclosure, the switch and the
  // decision-10 confirm are the same on both surfaces. Config passes its live
  // `tunnel` snapshot through get/set and keeps its own poll/reveal; Help lets
  // the block own a small snapshot and polls it while connecting.
  function tunnelSwitchBlock(opts) {
    if (crReadOnly()) return null;
    opts = opts || {};
    var externalGet = typeof opts.get === 'function' ? opts.get : null;
    var set = typeof opts.set === 'function' ? opts.set : null;
    var onChange = typeof opts.onChange === 'function' ? opts.onChange : null;
    var onReveal = typeof opts.onReveal === 'function' ? opts.onReveal : null;
    var own = { t: {} };
    function get() { return externalGet ? (externalGet() || {}) : own.t; }
    function put(t) { if (set) set(t || {}); else own.t = t || {}; }
    var wrap = h('div', {
      class: 'cr-tunnel-switch-block',
      'data-help-anchor': 'blk:tunnel',
      'data-help-label': 'Tunnel'
    });
    var statusEl = h('span', { class: 'cr-cfg-status cr-tunnel-status' });
    var toggle = toggleCtl(!!get().on, function (v) { toggleTunnel(v); });
    toggle.setAttribute('aria-label', 'Tunnel');
    function paint() {
      var t = get();
      paintTunnelStatus(statusEl, t);
      toggle.classList.toggle('is-on', !!t.on);
      toggle.setAttribute('aria-checked', t.on ? 'true' : 'false');
    }
    function poll(triesLeft) {
      if (triesLeft <= 0) return;
      setTimeout(function () {
        if (wrap.isConnected === false) return;
        crCall('/api/tunnel').then(function (r) {
          if (!r.ok) return;
          var t = r.body || {};
          put(t); paint();
          if (t.on && !t.url && !t.error) poll(triesLeft - 1);
        });
      }, 1500);
    }
    function toggleTunnel(v) {
      // Decision 10: the confirm names the effect. Cancel restores the switch
      // to the server's state and calls no route.
      var text = v
        ? 'Start the tunnel?\n\nStarts a Cloudflare quick tunnel from this server (needs `cloudflared`). ' +
          'Auto-closes after 12 h; every start mints a new address.'
        : 'Stop the tunnel?\n\nThe public address stops working and anyone using it is disconnected.';
      var ok = false;
      try { ok = window.confirm(text); } catch (e) {}
      if (!ok) { paint(); return; }
      postTunnelCtl(v ? 'start' : 'stop', function (ok, resp) {
        if (resp && ('on' in resp)) put(resp);   // only a real status dict replaces state
        else { var t = get(); t.error = (resp && resp.error) || 'request failed'; put(t); }
        if (resp && resp.generated && onReveal) {
          fetchTunnelReveal(function (rev) { if (rev) onReveal(rev); paint(); });
        }
        paint();
        if (onChange) onChange();
        if (v && get().on && !get().url && !get().error) {
          if (typeof opts.poll === 'function') opts.poll();
          else poll(40);
        }
      });
    }
    wrap.appendChild(h('p', { class: 'cr-help-note cr-tunnel-disclosure' }, [
      'Stored in plain text on this machine (', h('code', {}, ['config.json']),
      ', permissions locked to you only) — the share URL below carries it too. Treat both like a password.',
    ]));
    wrap.appendChild(cfgRow('Tunnel', null,
      'Starts a Cloudflare quick tunnel from this server (needs `cloudflared`). Auto-closes after 12 h; every start mints a new address.',
      [toggle, statusEl]));
    if (externalGet) paint();
    else crCall('/api/tunnel').then(function (r) { if (r.ok) { put(r.body); paint(); } });
    return wrap;
  }

  // A visible, honest saved/failed state next to the control it belongs to -- mirrors
  // this file's existing Copy/Copied transient-state pattern (see copyBtn above).
  function statusBadge() {
    return h('span', { class: 'cr-cfg-status', 'aria-live': 'polite' });
  }
  function showStatus(el, ok, msg) {
    clearTimeout(el._crStatusT);
    el.textContent = ok ? 'Saved' : ('Failed' + (msg ? ' — ' + msg : ''));
    el.classList.toggle('is-saved', ok);
    el.classList.toggle('is-failed', !ok);
    el._crStatusT = setTimeout(function () {
      el.textContent = '';
      el.classList.remove('is-saved', 'is-failed');
    }, ok ? 1800 : 5000);
  }

  // A slider whose LABEL updates continuously while dragging (so the number tracks the
  // thumb) but whose onCommit only fires once the drag/keystroke is committed ('change') --
  // unlike sliderCtl (used for pure client-side prefs), this one is meant to sit in front
  // of a POST /api/config call and must not fire one per drag tick.
  function sliderCtlCommit(min, max, value, onCommit, suffix) {
    var out = h('span', { class: 'cr-slider-val cr-mono' }, [String(value) + (suffix || '')]);
    var input = h('input', { class: 'cr-slider', type: 'range', min: min, max: max, value: value });
    input.addEventListener('input', function () { out.textContent = input.value + (suffix || ''); });
    input.addEventListener('change', function () { onCommit(Number(input.value)); });
    return h('div', { class: 'cr-slider-wrap' }, [input, out]);
  }

  // Same shape as sliderCtlCommit (label tracks the thumb, onCommit fires once on
  // 'change') but also takes `onInput`, fired on every 'input' tick while dragging --
  // for a control that needs an instant, non-persisted visual preview during the drag
  // itself (icon-size live preview) on top of the debounced server commit on release.
  // sliderCtlCommit is left untouched above; MAX_TERMS keeps using that one as-is.
  function sliderCtlLive(min, max, value, onCommit, onInput, suffix) {
    var out = h('span', { class: 'cr-slider-val cr-mono' }, [String(value) + (suffix || '')]);
    var input = h('input', { class: 'cr-slider', type: 'range', min: min, max: max, value: value });
    input.addEventListener('input', function () {
      out.textContent = input.value + (suffix || '');
      onInput(Number(input.value));
    });
    input.addEventListener('change', function () { onCommit(Number(input.value)); });
    return h('div', { class: 'cr-slider-wrap' }, [input, out]);
  }

  function textFieldCtl(value, onCommit, opts) {
    opts = opts || {};
    var inp = h('input', {
      class: 'cr-textfield cr-cfg-textfield', type: opts.type || 'text',
      min: opts.min != null ? opts.min : null, max: opts.max != null ? opts.max : null,
    });
    inp.value = value == null ? '' : String(value);
    inp.addEventListener('change', function () {
      onCommit(opts.type === 'number' ? Number(inp.value) : inp.value);
    });
    return inp;
  }

  function textareaCtl(value, onCommit, placeholder) {
    var ta = h('textarea', { class: 'cr-textfield cr-cfg-textarea cr-mono', rows: 4, placeholder: placeholder || '' });
    ta.value = value || '';
    ta.addEventListener('change', function () { onCommit(ta.value); });
    return ta;
  }

  // Config's payload contract (documented in the handoff report): the caller (bootstrap)
  // supplies `payload.server` with values it already had lying around (GET /api/term/list's
  // maxTerms/terminalEnabled) — used here ONLY as an instant, no-flash first paint. The
  // real, current, WRITABLE state for every config.json-backed row comes from GET
  // /api/config, fetched the moment this dialog opens (see the "one exception to no
  // fetch()" note above fetchServerConfig) and merged over the payload defaults the instant
  // it lands — `srv` below is reassigned in place, never a fresh object, so closures that
  // already captured it keep seeing the latest merge.
  // ---------------------------------------------------------------------------
  // Settings -> Board "Scheduled scan" and Server "Update" blocks. Each is a self-contained
  // widget: it fetches its own status, repaints itself, and is hidden (null) for read-only
  // visitors -- the server's 403 is the real gate. Server owns policy (can_update/reason).
  // ---------------------------------------------------------------------------
  function crReadOnly() {
    return !!(_ctx && typeof _ctx.readOnly === 'function' && _ctx.readOnly());
  }

  // Resolves {ok, status, body}; never rejects.
  function crCall(url, method, body) {
    var opt = { method: method || 'GET' };
    if (body !== undefined) {
      opt.headers = { 'Content-Type': 'application/json' };
      opt.body = JSON.stringify(body);
    }
    return fetch(url, opt).then(function (r) {
      return r.json().then(function (d) { return { ok: !!r.ok, status: r.status, body: d || {} }; },
        function () { return { ok: !!r.ok, status: r.status, body: {} }; });
    }).catch(function (e) { return { ok: false, status: 0, body: { error: String((e && e.message) || e) } }; });
  }

  function crBtn(text, onClick, extra) {
    var b = h('button', { class: 'cr-btn cr-btn-quiet' + (extra ? ' ' + extra : ''), type: 'button', text: text });
    b.addEventListener('click', onClick);
    return b;
  }

  function schedulerText(st) {
    if (st.root && !st.root_exists) return 'Points at a missing checkout (' + st.root + ')';
    if (st.installed) {
      return 'Scheduled (' + (st.kind || 'scheduler') + ')' +
        (st.last_exit != null ? ' · last exit ' + st.last_exit : '') +
        (st.root ? ' · runs from ' + st.root : '');
    }
    if (st.opted_out) return 'Turned off (you unscheduled it)';
    return 'Not scheduled';
  }

  function schedulerBlock() {
    if (crReadOnly()) return null;
    var wrap = h('div', { class: 'cr-cfg-row cr-sched-block' });
    var st = null, err = '', busy = false;
    function paint() {
      var unsup = !!(st && st.supported === false);
      var ctl = h('div', { class: 'cr-cfg-row-control' });
      if (st && !busy && !unsup) {
        if (st.installed) {
          ctl.appendChild(crBtn('Reschedule', function () { act('install'); }));
          ctl.appendChild(crBtn('Unschedule', function () { act('uninstall'); }, 'cr-btn-danger'));
        } else {
          ctl.appendChild(crBtn('Schedule', function () { act('install'); }));
        }
      }
      if (st && !busy) ctl.appendChild(crBtn('Scan now', scanNow));
      wrap.innerHTML = '';
      wrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, ['Scheduled scan']),
        h('div', { class: 'cr-cfg-row-sub cr-sched-status' }, [err || (unsup ? 'Scheduled scans are not available on this platform.' : st ? schedulerText(st) : 'Loading…')]),
      ]));
      wrap.appendChild(ctl);
    }
    function scanNow() {
      crCall('/api/pending/run', 'POST', {}).then(function (r) {
        if (!r.ok) { err = (r.body && r.body.error) || 'scan refused'; paint(); return; }
        if (typeof window.loadPending === 'function') window.loadPending();
      });
    }
    function act(action) {
      busy = true; err = ''; paint();
      crCall('/api/scheduler', 'POST', { action: action }).then(function (r) {
        busy = false;
        if (r.ok && r.body && !r.body.error) st = r.body; else err = (r.body && r.body.error) || 'request failed';
        paint();
      });
    }
    paint();
    crCall('/api/scheduler').then(function (r) {
      if (r.ok) st = r.body; else err = (r.body && r.body.error) || 'request failed';
      paint();
    });
    return wrap;
  }

  function updateBlock(opts) {
    if (crReadOnly()) return null;
    opts = opts || {};
    var onChange = typeof opts.onChange === 'function' ? opts.onChange : null;
    var wrap = h('div', {
      class: 'cr-cfg-row cr-update-block',
      'data-help-anchor': 'blk:update',
      'data-help-label': 'Update'
    });
    var st = null, msg = '', confirmText = '', busy = false, restarting = false, recover = '';
    function fireChange() { if (onChange) onChange(); }
    function age(t) {
      if (!t) return 'never fetched';
      var d = Math.max(0, Math.round(Date.now() / 1000 - t));
      return d < 60 ? 'just now' : d < 3600 ? Math.round(d / 60) + ' min ago' : d < 86400 ? Math.round(d / 3600) + ' h ago' : Math.round(d / 86400) + ' d ago';
    }
    function paint() {
      var lines = [], ctl = h('div', { class: 'cr-cfg-row-control' });
      if (!st) {
        lines.push(msg || 'Loading…');
      } else if (st.kind !== 'git') {
        lines.push('Version ' + (st.version || '?') + ' — not a git checkout, so it cannot update itself.');
        if (st.reason) lines.push(st.reason);
      } else {
        lines.push((st.branch || '(detached)') + ' @ ' + String(st.head || '').slice(0, 7) + (st.head_subject ? ' — ' + st.head_subject : ''));
        lines.push((st.behind || 0) + ' behind ' + (st.upstream || 'its upstream') + (st.ahead ? ', ' + st.ahead + ' ahead' : '') + ' (checked ' + age(st.fetched_at) + ')');
        lines.push(st.dirty && st.dirty.length ? 'Local changes: ' + st.dirty.join(', ') : 'No local changes');
        if (!st.can_update && st.reason) lines.push(st.reason);
        if (st.restart_error) lines.push('Restart failed: ' + st.restart_error + ' — run make stop && make serve.');
        if (!restarting && !confirmText) {
          var check = crBtn('Check for updates', function () { post('/api/update/fetch'); });
          var go = crBtn('Update and restart', startApply, 'cr-update-go');
          if (!st.can_update || busy) go.setAttribute('disabled', 'disabled');
          if (busy) check.setAttribute('disabled', 'disabled');
          ctl.appendChild(check); ctl.appendChild(go);
        }
      }
      if (msg && st) lines.push(msg);
      wrap.innerHTML = '';
      wrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, ['Update']),
        h('div', { class: 'cr-cfg-row-sub cr-update-status' }, lines.map(function (l) { return h('div', {}, [l]); })),
      ]));
      wrap.appendChild(ctl);
      if (confirmText) {
        wrap.appendChild(h('div', { class: 'cr-update-confirm', role: 'alertdialog' }, [
          h('div', { class: 'cr-update-confirm-text' }, [confirmText]),
          h('div', { class: 'cr-confirm-actions' }, [
            crBtn('Update anyway', function () { confirmText = ''; applyNow(true); }, 'cr-btn-danger cr-update-yes'),
            crBtn('Cancel', function () { confirmText = ''; paint(); }, 'cr-update-no'),
          ]),
        ]));
      }
    }
    function load() {
      crCall('/api/update').then(function (r) {
        if (r.ok) st = r.body; else msg = (r.body && r.body.error) || 'request failed';
        paint();
      });
    }
    function post(url) {
      busy = true; msg = ''; paint();
      crCall(url, 'POST', {}).then(function (r) {
        busy = false;
        if (r.ok && !r.body.error) { st = r.body; fireChange(); }
        else msg = (r.body && r.body.error) || 'request failed';
        paint();
      });
    }
    function startApply() {
      applyNow(false);   // the server's 409 needs_confirm carries the live terminal count
    }
    function applyNow(confirmed) {
      busy = true; msg = ''; paint();
      crCall('/api/update/apply', 'POST', { confirm_terminals: confirmed }).then(function (r) {
        busy = false;
        if (r.status === 202 || (r.ok && r.body.restarting)) {
          restarting = true; recover = r.body.recover || '';
          msg = 'Restarting…'; fireChange(); paint(); waitForRestart(Date.now(), st && st.started_at);
        } else if (r.status === 409 && r.body.needs_confirm && !confirmed) {
          confirmText = r.body.error || 'Open terminals will close.'; paint();
        } else { msg = (r.body && r.body.error) || 'request failed'; paint(); }
      });
    }
    function waitForRestart(t0, started) {
      setTimeout(function () {
        if (wrap.isConnected === false) return;
        crCall('/api/update').then(function (r) {
          if (r.ok && r.body.restart_error) { restarting = false; st = r.body; msg = ''; paint(); return; }
          if (r.ok && r.body.started_at !== started) { window.location.reload(); return; }
          if (Date.now() - t0 >= 60000) { msg = 'The dashboard did not come back. ' + recover; paint(); return; }
          waitForRestart(t0, started);
        });
      }, 1000);
    }
    paint(); load();
    return wrap;
  }

  // Background service (macOS LaunchAgent): Install / Reinstall / Uninstall. All wording that depends on
  // server state (port, error, waiting, self) is decided by /api/service; this only renders it.
  function serviceBlock(opts) {
    if (crReadOnly()) return null;
    opts = opts || {};
    var onChange = typeof opts.onChange === 'function' ? opts.onChange : null;
    var wrap = h('div', {
      class: 'cr-cfg-row cr-svc-block',
      'data-help-anchor': 'blk:service',
      'data-help-label': 'Background service'
    });
    var st = null, msg = '', busy = false, waiting = false;
    function fireChange() { if (onChange) onChange(); }
    // Decision 10: install/reinstall/uninstall confirm in the shared block, so
    // Config and Setup and Help both name the effect before launchd is touched.
    function confirmAction(action) {
      var port = st ? (st.port || st.install_port) : '';
      var text = action === 'install'
        ? 'Install the background service?\n\nInstall runs this dashboard from launchd at login on port ' +
          port + ', with no shell; it takes over when you stop make serve.'
        : action === 'reinstall'
          ? 'Reinstall the background service?\n\nReinstall replaces the LaunchAgent and restarts the background service on port ' +
            port + '.'
          : 'Uninstall the background service?\n\nThis dashboard will no longer start at login' +
            (st && st.self ? ', and this service process will stop.' : '.');
      var ok = false;
      try { ok = window.confirm(text); } catch (e) {}
      return ok;
    }
    function lines() {
      if (!st) return [msg || 'Loading…'];
      if (st.supported === false) return ['The background service is macOS-only.'];
      var out = [], p = ':' + (st.port || st.install_port);
      if (!st.installed && st.loaded) {
        out.push('Running (pid ' + st.pid + ') but its plist is gone');
      } else if (!st.installed) {
        out.push(!st.can_install ? (st.reason || 'Not available here.') :
          'Not installed. Install runs this dashboard from launchd at login on port ' + st.install_port +
          ', with no shell; it takes over when you stop make serve.');
      } else {
        if (st.self) out.push('Running as the service (pid ' + st.pid + ') on ' + p);
        else if (st.waiting) out.push('Installed, waiting for ' + p + ' (this shell server holds it; stop it and the service takes over)');
        else if (st.loaded && st.pid) out.push('Running (pid ' + st.pid + ') on ' + p);
        else out.push('Installed, not running' + (st.last_exit != null ? ' · last exit ' + st.last_exit : ''));
        if (st.python_exists === false) out.push('Python at ' + st.python + ' is gone. Reinstall.');
        if (st.root_exists === false) out.push('Points at a missing checkout (' + st.root + ')');
        if (!st.can_install && st.reason) out.push(st.reason);
      }
      if (st.error) out.push(st.error);
      return out;
    }
    function paint() {
      var ctl = h('div', { class: 'cr-cfg-row-control' });
      if (st && !busy && !waiting && st.supported !== false) {
        if (st.installed || st.loaded) {
          if (st.installed && st.can_install) ctl.appendChild(crBtn('Reinstall', function () { act('reinstall'); }));
          ctl.appendChild(crBtn('Uninstall', function () { act('uninstall'); }, 'cr-btn-danger'));
        } else if (st.can_install) {
          ctl.appendChild(crBtn('Install', function () { act('install'); }));
        }
      }
      var ls = lines();
      if (msg && st) ls.push(msg);
      wrap.innerHTML = '';
      wrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, ['Background service']),
        h('div', { class: 'cr-cfg-row-sub cr-svc-status' }, ls.map(function (l) { return h('div', {}, [l]); })),
      ]));
      wrap.appendChild(ctl);
    }
    function act(action) {
      if (!confirmAction(action)) return;
      busy = true; msg = ''; paint();
      crCall('/api/service', 'POST', { action: action }).then(function (r) {
        busy = false;
        if (r.status === 202 && r.body && r.body.deferred) {
          fireChange();
          if (r.body.deferred === 'uninstall') {
            msg = 'Uninstalled. This dashboard was the service and is stopping. Start one with make serve.';
            waiting = true; paint();
          } else {
            msg = 'Restarting the service…'; waiting = true; paint(); waitForService(Date.now(), st && st.started_at);
          }
          return;
        }
        if (r.ok) { st = r.body; fireChange(); }
        else msg = (r.body && r.body.error) || 'request failed';   // a 200 body carries its own error line
        paint();
      });
    }
    function waitForService(t0, started) {
      setTimeout(function () {
        if (wrap.isConnected === false) return;
        crCall('/api/service').then(function (r) {   // failed fetches during the restart gap are expected
          if (r.ok && r.body.started_at !== started) { window.location.reload(); return; }
          if (Date.now() - t0 >= 60000) { waiting = false; msg = 'The service did not come back. Run make service-install in a terminal.'; paint(); return; }
          waitForService(t0, started);
        });
      }, 1000);
    }
    paint();
    crCall('/api/service').then(function (r) {
      if (r.ok) st = r.body; else msg = (r.body && r.body.error) || 'request failed';
      paint();
    });
    return wrap;
  }

  // Agents (Config): every sentence is server-written (agent_cli.py); the JS owns only button labels.
  var _agentJobTimer = null, _agentToasted = null, _agentWatchId = null;
  var _agentJobDone = null;
  function _agentFireDone(j) { var cb = _agentJobDone; _agentJobDone = null; if (cb) cb(j); }
  function agentWatchJob(id, onDone) {
    if (_agentJobTimer) {
      if (onDone && _agentWatchId === id) _agentJobDone = onDone;
      if (_agentWatchId === id) return;
      clearInterval(_agentJobTimer); _agentJobTimer = null;
      _agentFireDone(null);
    }
    if (onDone) _agentJobDone = onDone;
    _agentWatchId = id;
    _agentJobTimer = setInterval(function () {
      crCall('/api/agents').then(function (r) {
        if (_agentWatchId !== id) return;
        if (!r.ok) return;
        var j = r.body.job;
        if (!j || j.id !== id) { clearInterval(_agentJobTimer); _agentJobTimer = null; _agentFireDone(null); return; }
        if (j.state === 'running') return;
        clearInterval(_agentJobTimer); _agentJobTimer = null;
        if (_agentToasted !== j.id) { _agentToasted = j.id; toast({ title: j.summary, duration: 30000 }); }
        _agentFireDone(j);
      });
    }, 2000);
  }

  // A background agent job this page did not start (the alias proxy_cycle, announced by /api/list's X-Agent-Job header):
  // toast the server's job.step at once (it names the wrapper and the terminals about to close), then watch it to its summary.
  function agentAnnounceJob(id, n) {
    crCall('/api/agents').then(function (r) {
      var j = r.ok && r.body ? r.body.job : null;
      if (!j || j.id !== id) return;
      // the job is published before its notice step is set: ask again until it is (the toast must precede the stops)
      if (j.state === 'running' && !j.step && (n || 0) < 10) { setTimeout(function () { agentAnnounceJob(id, (n || 0) + 1); }, 1000); return; }
      if (j.state === 'running' && j.step) toast({ title: j.step, duration: 30000 });
      agentWatchJob(id);
    });
  }
  window.agentAnnounceJob = agentAnnounceJob;

  // Resume all prior terminals: one widget, two hosts (Config -> Agents, Manage terminals). Every
  // sentence comes from the server's plan; the JS owns the button labels only.
  function resumeAllWidget(hooks) {
    hooks = hooks || {};
    var rp = null, busy = false, err = '', locked = false, boxes = [], confirmBtn = null;
    var btn = crBtn('Resume all prior terminals', ask, 'cr-resume-all');
    var panel = h('div', { class: 'cr-update-confirm cr-resume-all-confirm', role: 'alertdialog' });
    panel.hidden = true;
    function ticked() { return boxes.filter(function (b) { return b.cb.checked; }); }
    function paintBtn() {
      if (busy || locked) btn.setAttribute('disabled', 'disabled'); else btn.removeAttribute('disabled');
    }
    function paintConfirm() {
      if (!confirmBtn) return;
      var n = ticked().length;
      confirmBtn.textContent = 'Resume ' + n + ' ticked';
      if (n) confirmBtn.removeAttribute('disabled'); else confirmBtn.setAttribute('disabled', 'disabled');
    }
    function line(text) { return h('div', { class: 'cr-cfg-row-sub' }, [text]); }
    function paint() {
      paintBtn();
      panel.innerHTML = '';
      boxes = []; confirmBtn = null;
      panel.className = 'cr-update-confirm cr-resume-all-confirm';
      panel.hidden = !(rp || err);
      var e = err || (rp && rp.error);
      if (e) panel.appendChild(line(e));
      if (!rp) return;
      if (rp.message) panel.appendChild(h('div', { class: 'cr-update-confirm-text' }, [rp.message]));
      if (rp.pick) panel.appendChild(line(rp.pick));
      var list = h('div', { class: 'cr-resume-all-list' });
      (rp.open || []).forEach(function (s) {
        var cb = h('input', { type: 'checkbox' });
        cb.checked = !!s.checked;
        cb.addEventListener('change', paintConfirm);
        boxes.push({ cb: cb, sid: s.session });
        list.appendChild(h('label', { class: 'cr-resume-all-row' }, [cb, h('span', { class: 'cr-resume-all-row-text' }, [
          h('span', { class: 'cr-resume-all-row-title' }, [s.title || s.session || '']),
          h('span', { class: 'cr-resume-all-row-meta' }, [[cwdTail(s.cwd), timeAgo(s.seen)].filter(Boolean).join(' · ')])])]));
      });
      if (boxes.length) panel.appendChild(list);
      if (rp.already) panel.appendChild(line(rp.already));
      (rp.cannot || []).forEach(function (c) {
        panel.appendChild(line([c.title, c.reason].filter(Boolean).join(' · ')));
        (c.command || []).forEach(function (cmd) { panel.appendChild(h('div', {}, [h('code', {}, [cmd])])); });
      });
      if (rp.note) panel.appendChild(h('div', { class: 'cr-resume-all-note' }, [rp.note]));
      var actions = h('div', { class: 'cr-confirm-actions' });
      if ((rp.open || []).length) {
        confirmBtn = crBtn('Resume 0 ticked', go, 'cr-btn-danger');
        actions.appendChild(confirmBtn);
        paintConfirm();
      }
      actions.appendChild(crBtn('Cancel', function () { rp = null; err = ''; paint(); }));
      panel.appendChild(actions);
    }
    function ask() {
      err = ''; busy = true; paint();
      crCall('/api/terminals/resume-all', 'POST', {}).then(function (r) {
        if (r.status === 409 && r.body && r.body.needs_confirm) rp = r.body;
        else err = (r.body && r.body.error) || 'request failed';
        busy = false; paint();
      });
    }
    function go() {
      if (busy) return;
      var ids = ticked().map(function (b) { return b.sid; });
      var seen = boxes.map(function (b) { return b.sid; });   // the rows the user saw: their ticks survive a stale list
      rp = null; busy = true; paint();
      crCall('/api/terminals/resume-all', 'POST', { confirm: ids }).then(function (r) {
        if (r.status === 202 && r.body && r.body.job) {
          if (hooks.onStarted) hooks.onStarted(r.body.job);
          agentWatchJob(r.body.job.id, function () { busy = false; paint(); if (hooks.onDone) hooks.onDone(); });
          return;
        }
        busy = false;
        if (r.status === 409 && r.body && r.body.needs_confirm) {
          rp = r.body;
          (rp.open || []).forEach(function (s) { if (seen.indexOf(s.session) >= 0) s.checked = ids.indexOf(s.session) >= 0; });
        } else err = (r.body && r.body.error) || 'request failed';
        paint();
      });
    }
    paint();
    return { btn: btn, panel: panel, lock: function (on) { locked = !!on; paintBtn(); } };
  }

  function agentsBlock() {
    if (crReadOnly()) return null;
    var wrap = h('div', { class: 'cr-agents-block' });
    var st = null, msg = '', plan = null, pending = false, poll = null;
    var ra = resumeAllWidget({ onStarted: function (job) { st = st || {}; st.job = job; paint(); load(false); },
      onDone: function () { load(false); } });
    function cmdLines(cmds) {
      return (cmds || []).map(function (c) { return h('div', {}, [h('code', {}, [c])]); });
    }
    function confirmBox() {
      var kids = [h('div', { class: 'cr-update-confirm-text' }, [plan.message || ''])];
      (plan.stop || []).forEach(function (c) {
        kids.push(h('div', { class: 'cr-cfg-row-sub' }, [
          [c.title, c.cwd, c.version, c.version_text, c.state_text, c.relabelled_text, c.dup_text].filter(Boolean).join(' · ')]));
      });
      (plan.cannot_stop || []).forEach(function (c) {
        kids.push(h('div', { class: 'cr-cfg-row-sub' }, [[c.title, c.reason].filter(Boolean).join(' · ')]));
        cmdLines(c.command).forEach(function (l) { kids.push(l); });
      });
      (plan.outside || []).forEach(function (o) {
        kids.push(h('div', { class: 'cr-cfg-row-sub' }, [
          [o.title, o.version, o.out_of_date_text, o.how].filter(Boolean).join(' · ')]));
        cmdLines(o.command).forEach(function (l) { kids.push(l); });
      });
      if (plan.note) kids.push(h('div', { class: 'cr-cfg-row-sub' }, [plan.note]));
      var agent = plan.agent;
      kids.push(crBtn('Upgrade and restart these', function () {
        var confirm = (plan.stop || []).map(function (c) { return { tty: c.tty, session: c.session }; });
        plan = null; run(agent, 'upgrade', confirm);
      }, 'cr-btn-danger'));
      kids.push(crBtn('Cancel', function () { plan = null; paint(); }));
      return h('div', { class: 'cr-update-confirm cr-agents-confirm', role: 'alertdialog' }, kids);
    }
    function jobView(job) {
      var kids = [];
      if (job.state === 'running') {
        kids.push(h('div', { class: 'cr-cfg-row-sub' }, [job.step || '']));
      } else {
        kids.push(h('div', { class: 'cr-cfg-row-name' }, [job.summary || '']));
        if (job.output) kids.push(h('pre', {}, [job.output]));
        (job.items || []).forEach(function (i) {
          kids.push(h('div', { class: 'cr-cfg-row-sub' }, [[i.title, i.detail].filter(Boolean).join(' — ')]));
        });
        var said = [];      // one grouped notice for the job, not one per item
        (job.items || []).forEach(function (i) { (i.notices || []).forEach(function (n) { said.push(Object.assign({ sid: i.target }, n)); }); });
        if (said.length && window.ExtModels && window.ExtModels.fallbacks) kids.push(window.ExtModels.fallbacks.block(said));
        (job.outside || []).forEach(function (o) {
          kids.push(h('div', { class: 'cr-cfg-row-sub' }, [[o.title, o.version, o.out_of_date_text, o.how].filter(Boolean).join(' · ')]));
          cmdLines(o.command).forEach(function (l) { kids.push(l); });
        });
      }
      return h('div', { class: 'cr-agents-job' }, kids);
    }
    function paint() {
      var job = st && st.job, running = !!(job && job.state === 'running') || pending;
      wrap.innerHTML = '';
      if (!st) wrap.appendChild(h('div', { class: 'cr-cfg-row-sub' }, [msg || 'Loading…']));
      (st ? st.agents || [] : []).forEach(function (a) {
        var ctl = h('div', { class: 'cr-cfg-row-control' });
        if (a.can_doctor) {
          var d = crBtn('Doctor', function () { run(a.id, 'doctor'); });
          if (running) d.setAttribute('disabled', 'disabled');
          ctl.appendChild(d);
        }
        if (a.can_upgrade) {
          var u = crBtn('Upgrade', function () { run(a.id, 'upgrade'); });
          if (running || !a.installed) u.setAttribute('disabled', 'disabled');
          ctl.appendChild(u);
        }
        if (a.can_resume_all) { ra.lock(running); ctl.appendChild(ra.btn); }
        var sub = [h('div', {}, [a.error ? a.error : a.installed ? a.installed : a.checking ? 'checking…' : ''])];
        if (a.note) sub.push(h('div', {}, [a.note]));
        var agentRow = h('div', { class: 'cr-cfg-row cr-agent-row' }, [
          h('div', { class: 'cr-cfg-row-label' }, [
            h('div', { class: 'cr-cfg-row-name' }, [a.label || a.id]),
            h('div', { class: 'cr-cfg-row-sub' }, sub),
          ]),
          ctl,
        ]);
        // P8: the Agents guide steps point at the one row for that CLI.
        if (a.id === 'claude') {
          agentRow.setAttribute('data-help-anchor', 'blk:agent-claude');
          agentRow.setAttribute('data-help-label', 'Claude Code');
        } else if (a.id === 'auggie') {
          agentRow.setAttribute('data-help-anchor', 'blk:agent-auggie');
          agentRow.setAttribute('data-help-label', 'Auggie');
        }
        wrap.appendChild(agentRow);
      });
      if (msg && st) wrap.appendChild(h('div', { class: 'cr-cfg-row-sub' }, [msg]));
      if (st && (st.agents || []).some(function (a) { return a.can_resume_all; })) wrap.appendChild(ra.panel);
      if (plan) wrap.appendChild(confirmBox());
      if (job) wrap.appendChild(jobView(job));
    }
    function load(first) {
      crCall('/api/agents').then(function (r) {
        if (r.ok) {
          st = r.body;
          if (first && st.job && st.job.state === 'running') agentWatchJob(st.job.id);
        } else msg = (r.body && r.body.error) || 'request failed';
        paint();
        var again = (st && st.job && st.job.state === 'running') || (st && (st.agents || []).some(function (a) { return a.checking; }));
        if (again && !poll) {
          poll = setTimeout(function () { poll = null; if (wrap.isConnected !== false) load(false); }, 2000);
        }
      });
    }
    function run(agent, action, confirm) {
      pending = true; msg = ''; paint();
      var body = { agent: agent, action: action };
      if (confirm !== undefined) body.confirm = confirm;
      crCall('/api/agents/run', 'POST', body).then(function (r) {
        pending = false;
        if (r.status === 202 && r.body.job) {
          st = st || {}; st.job = r.body.job; agentWatchJob(r.body.job.id);
          paint(); load(false); return;
        }
        if (r.status === 409 && r.body.needs_confirm) { plan = r.body; paint(); return; }
        msg = (r.body && r.body.error) || 'request failed';
        paint();
      });
    }
    paint(); load(true);
    return wrap;
  }

  // Settings > Server "Claude Code login (/login)". Status comes from GET /api/claude/auth (fetched
  // only when this block is built, that is, when the Server tab renders; never polled). The buttons open
  // a terminal in ~ running `claude auth login` (or `--console`) through the normal launch path (ExtLaunch.openAt).
  function claudeLoginBlock(opts) {
    if (crReadOnly()) return null;
    opts = opts || {};
    var onChange = typeof opts.onChange === 'function' ? opts.onChange : null;
    var wrap = h('div', {
      class: 'cr-cfg-row cr-claude-login-block',
      'data-help-anchor': 'blk:claude-login',
      'data-help-label': 'Claude Code login'
    });
    var loginSt = null, msg = '', denied = false, busy = false, clickAt = null;
    function fireChange() { if (onChange) onChange(); }
    function paint() {
      var status = denied ? 'Login status is shown on this machine only' : (msg || (loginSt ? (loginSt.error || loginSt.label || '') : 'Loading…'));
      wrap.innerHTML = '';
      wrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, ['Claude Code login (/login)']),
        h('div', { class: 'cr-cfg-row-sub cr-claude-login-status' }, [status]),
        h('div', { class: 'cr-cfg-row-sub cr-claude-login-warn' }, ['Signs in for every Claude Code session on this machine. Log in uses your Claude subscription; Console uses Anthropic Console API billing, and switching method replaces the current login. Opens `claude auth login` in a terminal over this page; nothing of it is kept once it ends.']),
      ].concat(loginSt && loginSt.last_login ? [h('div', { class: 'cr-cfg-row-sub cr-claude-login-last' }, [lastLoginText(loginSt.last_login)])] : [])));
      var ctl = h('div', { class: 'cr-cfg-row-control' });
      var b = crBtn(loginSt && loginSt.logged_in ? 'Switch account' : 'Log in', function () { login('claudeai'); });
      var bc = crBtn('Log in with Console (API)', function () { login('console'); });
      if (busy) { b.setAttribute('disabled', 'disabled'); bc.setAttribute('disabled', 'disabled'); }
      ctl.appendChild(b); ctl.appendChild(bc);
      wrap.appendChild(ctl);
    }
    function lastLoginText(ll) {
      return 'Last login: ' + (ll.ok_at ? timeAgo(ll.ok_at) : 'never') +
        (ll.outcome !== 'ok' ? ' · last attempt ' + timeAgo(ll.at) + ': ' + ll.label : '');
    }
    function load(fresh, announce) {
      crCall('/api/claude/auth' + (fresh ? '?fresh=1' : '')).then(function (r) {
        denied = r.status === 403;
        if (r.ok) { loginSt = r.body; msg = ''; } else if (!denied) msg = (r.body && r.body.error) || 'request failed';
        paint();
        var ll = r.ok && r.body && r.body.last_login;
        if (announce && ll && ll.at !== clickAt) {
          if (ll.outcome === 'ok' && r.body.logged_in) toast({ title: 'Logged in', meta: r.body.label || '' });
          else toast({ title: ll.label });
        }
      });
    }
    function login(method) {
      // Decision 10: the shared block confirms the machine-wide effect, in Config
      // and in Setup and Help, before a login terminal opens.
      var text = (method === 'console'
        ? 'Log in with Anthropic Console API billing?\n\n'
        : 'Log in to Claude Code?\n\n') +
        'Signs in for every Claude Code session on this machine. Log in uses your Claude subscription; ' +
        'Console uses Anthropic Console API billing, and switching method replaces the current login.';
      var ok = false;
      try { ok = window.confirm(text); } catch (e) {}
      if (!ok) return;
      var L = window.ExtLaunch;
      if (!L || typeof L.openAt !== 'function') { msg = 'Log in failed: terminals are unavailable in this build'; paint(); return; }
      clickAt = loginSt && loginSt.last_login ? loginSt.last_login.at : 0;
      busy = true; msg = ''; paint();
      var pr, inline = !!(window.ExtVT && typeof window.ExtVT.mountInto === 'function');
      var prompt = method === 'console' ? '/login --console' : '/login';
      try { pr = L.openAt('~', 'new', prompt, inline ? { gateway: 'anthropic', tab: false } : { gateway: 'anthropic' }); } catch (e) { pr = { ok: false, error: String(e) }; }
      Promise.resolve(pr).then(function (x) {
        if (x && x.ok && inline && x.tty) {
          try {
            open('claude-login', { tty: x.tty, renderer: x.renderer, onDone: function (ended) {
              busy = false; load(true, ended); fireChange();
            } });
          } catch (e) {
            crCall('/api/term/close', 'POST', window.ExtVT.ttyBody(x.tty, {}, ''));
            busy = false; msg = 'Log in failed: ' + e; paint();
          }
          return;
        }
        busy = false;
        msg = x && x.ok === false ? 'Log in failed: ' + (x.error || 'unknown error') : '';
        if (x && x.ok) fireChange();
        paint();
      }, function (e) { busy = false; msg = 'Log in failed: ' + e; paint(); });
    }
    // Coming back from the login tab refocuses this tab: re-read the status (the server floors the rate).
    function onFocus() {
      if (wrap.isConnected === false) { window.removeEventListener('focus', onFocus); return; }
      load(true);
    }
    if (typeof window.addEventListener === 'function') window.addEventListener('focus', onFocus);
    paint(); load(false);
    return wrap;
  }

  // Config > Usage (display only): one card per account source. Each card has its own route, so one slow
  // source never holds the others; a `refreshing` body is re-polled every 3 s (at most 60 tries) until the
  // card leaves the DOM. The server owns every label and amount; only the two timestamps are formatted here.
  function usageWhen(sec) {
    var d = new Date(sec * 1000);
    return typeof d.toLocaleString === 'function' ? d.toLocaleString() : String(d);
  }
  function usageBar(pct, sev) {
    var p = typeof pct === 'number' ? Math.max(0, Math.min(100, pct)) : 0;
    return h('div', { class: 'cr-usage-bar is-' + (sev || 'normal') }, [
      h('div', { class: 'cr-usage-fill', style: 'width:' + p + '%' }, []),
    ]);
  }
  function usageCard(title, url, accountOf, fill) {
    var card = h('div', { class: 'cr-cfg-row cr-usage-card' });
    var us = null, msg = '', denied = false, tries = 0;
    function paint() {
      card.innerHTML = '';
      var meta = [];
      var who = us && accountOf ? accountOf(us) : '';
      if (who) meta.push(who);
      if (us && us.at) meta.push('as of ' + usageWhen(us.at) + (us.stale ? ' (last known)' : ''));
      var head = [h('div', { class: 'cr-cfg-row-name' }, [title])];
      if (meta.length) head.push(h('div', { class: 'cr-cfg-row-sub cr-usage-meta' }, [meta.join(' · ')]));
      var box = h('div', { class: 'cr-usage-body' });
      if (denied) box.appendChild(h('div', { class: 'cr-cfg-row-sub' }, ['Usage is shown on this machine only']));
      else if (!us) box.appendChild(h('div', { class: 'cr-cfg-row-sub' }, [msg || 'Loading…']));
      else {
        fill(us, box);
        if (us.refreshing) box.appendChild(h('div', { class: 'cr-cfg-row-sub cr-usage-refreshing' }, ['Refreshing…']));
      }
      card.appendChild(h('div', { class: 'cr-cfg-row-label' }, head.concat([box])));
      var ctl = h('div', { class: 'cr-cfg-row-control' });
      ctl.appendChild(crBtn('Refresh', function () { tries = 0; load(true); }));
      card.appendChild(ctl);
    }
    function load(fresh) {
      crCall(url + (fresh ? (url.indexOf('?') >= 0 ? '&' : '?') + 'fresh=1' : '')).then(function (r) {
        denied = r.status === 403;
        if (r.ok) { us = r.body; msg = ''; } else if (!denied) msg = (r.body && r.body.error) || 'request failed';
        paint();
        if (r.ok && us && us.refreshing && ++tries <= 60 && card.isConnected !== false) {
          setTimeout(function () { if (card.isConnected !== false) load(false); }, 3000);
        }
      });
    }
    paint(); load(false);
    return card;
  }
  function usageLine(box, text, cls) { if (text) box.appendChild(h('div', { class: 'cr-cfg-row-sub' + (cls ? ' ' + cls : '') }, [text])); }
  function usageBlock() {
    if (crReadOnly()) return null;
    var wrap = h('div', { class: 'cr-usage-block' });
    wrap.appendChild(usageCard('Claude Code plan usage', '/api/usage/claude', function (s) { return s.account; }, function (s, box) {
      (s.limits || []).forEach(function (l) {
        var t = (typeof l.percent === 'number' ? l.percent + '% used' : 'usage unknown') + (l.resets_at ? ' · resets ' + usageWhen(Date.parse(l.resets_at) / 1000) : '');
        box.appendChild(h('div', { class: 'cr-usage-row' }, [
          h('div', { class: 'cr-usage-label' }, [l.label + (l.active ? ' ' : ''), l.active ? h('span', { class: 'cr-usage-active' }, ['active']) : null]),
          usageBar(l.percent, l.severity),
          h('div', { class: 'cr-cfg-row-sub' }, [t]),
        ]));
      });
      if (s.credits) {
        box.appendChild(h('div', { class: 'cr-usage-credits' }, [
          h('div', { class: 'cr-usage-label' }, [s.credits.text]),
          typeof s.credits.utilization === 'number' ? usageBar(s.credits.utilization, 'normal') : null,
          s.credits.note ? h('div', { class: 'cr-cfg-row-sub' }, [s.credits.note]) : null,
        ]));
      }
      if (!(s.limits || []).length && !s.credits) usageLine(box, s.error || s.message || '');
      else if (s.error) usageLine(box, s.error);
    }));
    wrap.appendChild(usageCard('OpenRouter key', '/api/usage/openrouter', null, function (s, box) {
      if (s.state === 'not_set') return usageLine(box, 'No OpenRouter key saved — add it in Config → Server');
      if (s.state === 'rejected') return usageLine(box, 'OpenRouter rejected the saved key — replace it in Config → Server');
      (s.rows || []).forEach(function (r) { usageLine(box, r.label + ': ' + r.text); });
      usageLine(box, s.limit_text); usageLine(box, s.remaining_text);
      if (s.free_tier === true) usageLine(box, 'Free tier');
      if (s.state === 'error' || s.error) usageLine(box, s.error);
    }));
    wrap.appendChild(usageCard('Auggie', '/api/usage/auggie', null, function (s, box) {
      box.appendChild(h('div', { class: 'cr-usage-label' }, [s.label || '']));
      usageLine(box, s.window);
      usageLine(box, s.cost_text ? s.cost_text + ' · ' + s.sessions + ' session' + (s.sessions === 1 ? '' : 's') : '');
      usageLine(box, s.note);
    }));
    return wrap;
  }

  // Settings > Server "Auggie login": status from GET /api/auggie/auth (polled while `refreshing`); the buttons
  // open a terminal in ~ running `auggie auth login --headless` (server-side constant) via ExtLaunch.openAt.
  function auggieLoginBlock() {
    if (crReadOnly()) return null;
    var wrap = h('div', {
      class: 'cr-cfg-row cr-auggie-login-block',
      'data-help-anchor': 'blk:auggie-login',
      'data-help-label': 'Auggie login'
    });
    var us = null, msg = '', denied = false, busy = false, tries = 0;
    function paint() {
      var status = denied ? 'Login status is shown on this machine only' : (msg || (us ? (us.error || us.label || '') : 'Loading…'));
      wrap.innerHTML = '';
      wrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, ['Auggie login']),
        h('div', { class: 'cr-cfg-row-sub cr-auggie-login-status' }, [status]),
        h('div', { class: 'cr-cfg-row-sub' }, ['Opens `auggie auth login --headless` in a terminal over this page and signs in every Auggie session on this machine. Switching asks you to confirm in the terminal (y), then opens your browser.']),
      ]));
      var ctl = h('div', { class: 'cr-cfg-row-control' });
      var b = crBtn(us && us.logged_in ? 'Switch account' : 'Log in', login);
      if (busy) b.setAttribute('disabled', 'disabled');
      ctl.appendChild(b);
      wrap.appendChild(ctl);
    }
    function load(fresh, announce) {
      crCall('/api/auggie/auth' + (fresh ? '?fresh=1' : '')).then(function (r) {
        denied = r.status === 403;
        if (r.ok) { us = r.body; msg = ''; } else if (!denied) msg = (r.body && r.body.error) || 'request failed';
        paint();
        if (r.ok && us && us.refreshing && ++tries <= 60 && wrap.isConnected !== false) {
          setTimeout(function () { if (wrap.isConnected !== false) load(false, announce); }, 3000);
        } else if (announce && r.ok && us) toast({ title: 'Auggie: ' + (us.error || us.label || '') });
      });
    }
    function login() {
      var L = window.ExtLaunch;
      if (!L || typeof L.openAt !== 'function') { msg = 'Log in failed: terminals are unavailable in this build'; paint(); return; }
      busy = true; msg = ''; tries = 0; paint();
      var pr, inline = !!(window.ExtVT && typeof window.ExtVT.mountInto === 'function');
      try { pr = L.openAt('~', 'new', 'auggie auth login', inline ? { gateway: 'anthropic', tab: false } : { gateway: 'anthropic' }); } catch (e) { pr = { ok: false, error: String(e) }; }
      Promise.resolve(pr).then(function (x) {
        if (x && x.ok && inline && x.tty) {
          try {
            open('claude-login', { tty: x.tty, renderer: x.renderer, title: 'Auggie login', onDone: function (ended) { busy = false; tries = 0; load(true, ended); } });
          } catch (e) {
            crCall('/api/term/close', 'POST', window.ExtVT.ttyBody(x.tty, {}, ''));
            busy = false; msg = 'Log in failed: ' + e; paint();
          }
          return;
        }
        busy = false;
        msg = x && x.ok === false ? 'Log in failed: ' + (x.error || 'unknown error') : '';
        paint();
      }, function (e) { busy = false; msg = 'Log in failed: ' + e; paint(); });
    }
    function onFocus() {
      if (wrap.isConnected === false) { window.removeEventListener('focus', onFocus); return; }
      tries = 0; load(true);
    }
    if (typeof window.addEventListener === 'function') window.addEventListener('focus', onFocus);
    paint(); load(false);
    return wrap;
  }

  // Settings > Server "OpenRouter API key": write-only. Status ("set"/"not set") comes from the config-only
  // ?peek=1 read (never a network call to openrouter.ai). The typed value is cleared from the input after every
  // save attempt that is not a 400, and is never filled from any response.
  function openrouterKeyBlock(onSaved) {
    if (crReadOnly()) return null;
    var wrap = h('div', {
      class: 'cr-cfg-row cr-or-key-block',
      'data-help-anchor': 'blk:openrouter-key',
      'data-help-label': 'OpenRouter API key'
    });
    var peek = null, msg = '', denied = false, editing = false, input = null;
    function paint() {
      wrap.innerHTML = '';
      var status = denied ? 'Key status is shown on this machine only' : (msg || (peek ? 'API key: ' + (peek.key_set ? 'set' : 'not set') : 'Loading…'));
      var sub = peek && peek.file ? 'Saved to ' + peek.file + ' (owner-only), the config of the checkout this dashboard runs from. Never shown again. Every wrapper Bob launches or restarts reads it from there.' : '';
      wrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
        h('div', { class: 'cr-cfg-row-name' }, ['OpenRouter API key']),
        h('div', { class: 'cr-cfg-row-sub cr-or-key-status' }, [status]),
        sub ? h('div', { class: 'cr-cfg-row-sub' }, [sub]) : null,
      ]));
      var ctl = h('div', { class: 'cr-cfg-row-control' });
      if (editing) {
        input = h('input', { type: 'password', autocomplete: 'new-password', spellcheck: 'false', class: 'cr-or-key-input', placeholder: 'sk-or-…' });
        ctl.appendChild(input);
        ctl.appendChild(crBtn('Save', function () {
          if (!input.value.trim()) { msg = 'Paste a key first (Clear removes the saved key)'; paint(); return; }
          save(input.value);
        }));
        ctl.appendChild(crBtn('Cancel', function () { editing = false; msg = ''; paint(); }));
      } else if (!denied) {
        ctl.appendChild(crBtn(peek && peek.key_set ? 'Replace' : 'Set', function () { editing = true; msg = ''; paint(); }));
        if (peek && peek.key_set) ctl.appendChild(crBtn('Test key', testKey));
        if (peek && peek.key_set) ctl.appendChild(crBtn('Clear', function () {
          if (typeof window.confirm === 'function' && !window.confirm('Remove the saved OpenRouter key?')) return;
          save('');
        }));
      }
      wrap.appendChild(ctl);
    }
    function load() {
      crCall('/api/usage/openrouter?peek=1').then(function (r) {
        denied = r.status === 403;
        if (r.ok) { peek = r.body; } else if (!denied) msg = (r.body && r.body.error) || 'request failed';
        paint();
      });
    }
    // Test key: GET /api/usage/openrouter?fresh=1 (the bounded /key call), polled while the server says refreshing.
    function testKey() {
      var tries = 0;
      msg = 'Testing the saved key\u2026'; paint();
      (function go(fresh) {
        crCall('/api/usage/openrouter' + (fresh ? '?fresh=1' : '')).then(function (r) {
          if (!r.ok) { msg = (r.body && r.body.error) || 'request failed'; paint(); return; }
          var b = r.body || {};
          if (b.refreshing && tries++ < 20) { setTimeout(function () { go(false); }, 1500); return; }
          msg = b.state === 'ok'
            ? 'Key works \u00b7 ' + [b.remaining_text, b.limit_text].filter(Boolean).join(' / ') + (b.at ? ' \u00b7 checked ' + usageWhen(b.at) : '')
            : b.state === 'rejected' ? 'OpenRouter rejected this key: ' + (b.error || '')
            : (b.error || 'test failed') + (b.retry_in ? ' (retry in ' + b.retry_in + ' s)' : '');
          paint();
        });
      })(true);
    }
    // Saving a key reboots every running wrapper proxy (they hold the old one): name each, with its port and live Bob
    // panes, from GET /api/models; OK sends restart_proxies, Cancel saves nothing. No running proxy = no popup.
    function restartPopup(models) {
      var ws = (models && models.wrappers) || [], names = [], orLive = 0;
      ws.forEach(function (w) {
        if (w.kind === 'mix' && w.proxy && w.proxy.running) {
          var live = w.proxy.live || [];
          names.push(w.name + ' (port ' + w.port + (live.length ? '; ' + live.length + ' live Bob pane' + (live.length === 1 ? '' : 's') + ': ' + live.map(function (x) { return x.title || x.id; }).join(', ') : '') + ')');
        } else if (w.kind === 'or-lib' && w.live_sessions > 0) orLive += w.live_sessions;
      });
      if (!names.length) return '';
      return 'Saving this key reboots the LiteLLM proxy for the running proxies: ' + names.join(', ') + '. Those sessions lose the proxy for a few seconds.'
        + (orLive ? ' ' + orLive + ' live session' + (orLive === 1 ? '' : 's') + ' on an OpenRouter launcher keep the old key until relaunched.' : '') + ' Continue?';
    }
    function save(value) {
      if (!value) { doSave(value, false); return; }
      crCall('/api/models').then(function (m) {
        var text = m && m.ok ? restartPopup(m.body) : '';
        if (!text) { doSave(value, false); return; }
        var ok = false;
        try { ok = window.confirm(text); } catch (e) {}
        if (!ok) { msg = 'Not saved.'; paint(); return; }          // Cancel saves nothing; the typed value stays for another try
        doSave(value, true);
      });
    }
    function doSave(value, restart) {
      var body = { key: 'OPENROUTER_API_KEY', value: value };
      if (restart) body.restart_proxies = true;
      crCall('/api/config', 'POST', body).then(function (r) {
        if (r.ok) {
          editing = false; msg = restart && r.body && (r.body.restarting || []).length ? 'Saved. Restarting: ' + r.body.restarting.join(', ') + '\u2026' : '';
          if (r.body && r.body.restart_error) msg = 'Saved. ' + r.body.restart_error + ' \u2014 press Restart proxy in Config \u2192 Models.';
          if (input) input.value = ''; input = null; load();
          if (typeof onSaved === 'function') onSaved();
          return;
        }
        if (input) input.value = '';
        if (r.status === 400) { msg = (r.body && r.body.error) || 'invalid key'; paint(); return; }
        msg = (r.body && r.body.error) || 'request failed'; editing = false; paint();
      });
    }
    paint(); load();
    return wrap;
  }

  // Config -> Models -> Model catalog. Its body is ExtModels.sourceListing: every model source — your Claude
  // subscription, your OpenRouter key and Auggie — grouped by source, refreshed together and pushed to the page.
  function renderModelCatalog(payload) {
    var chrome = buildChrome('model-catalog', 'Model catalog', 'gear', 'All sources', true);
    function paint(p) {
      var EM = window.ExtModels;
      chrome.body.innerHTML = '';
      if (!EM || !p || !p.d || !p.ctx) { chrome.body.appendChild(h('p', { class: 'cr-help-note' }, ['The model catalog is not available in this build.'])); return; }
      chrome.body.appendChild(h('p', { class: 'cr-help-note', text: 'Sync models pulls every source — your OpenRouter key, your Claude subscription and Auggie — and pushes changes to the page. Add to catalog and Set role save your Models settings.' }));
      chrome.body.appendChild(EM.sourceListing(p.d, Object.assign({}, p.ctx, { isOpen: function () { return chrome.panel.isConnected; } })));
    }
    paint(payload);
    return { backdrop: chrome.backdrop, panel: chrome.panel, update: paint };
  }

  // Claude login modal: the `claude auth login` pty (opened by claudeLoginBlock) mounted inline over Config.
  // Polls the existing GET /api/term/attached: 404 = the pty is gone (`claude auth login` exits when it
  // finishes, or the window was closed) -> close. Esc closes the modal even while the terminal has focus (capture-phase listener below).
  function renderClaudeLogin(payload) {
    var tty = payload.tty;
    var chrome = buildChrome('claude-login', payload.title || 'Claude Code login', 'gear', '~', true);
    chrome.panel.classList.add('cr-dialog-login');
    var mountedPanel = chrome.panel;
    // Capture phase: runs before the terminal's own keydown handler, which would send Esc to claude.
    // Attached through onPanel so the same handler lands on the UI.modals host
    // when the dialog is hosted (the builder's panel is the adopted layer).
    function onPanel(panel) {
      mountedPanel = panel;
      panel.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape' || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey) return;
        e.preventDefault(); e.stopPropagation();
        var t = topEntry(); if (t && t.panel === mountedPanel) close();
      }, true);
    }
    var statusEl = h('div', { class: 'cr-claude-login-status' }, ['Complete the login in the terminal below. Closing this window ends this terminal.']);
    var connEl = h('div', { class: 'cr-claude-login-conn' });
    var termEl = h('div', { class: 'cr-login-term' });
    chrome.body.appendChild(statusEl); chrome.body.appendChild(connEl); chrome.body.appendChild(termEl);
    var handle = null, polling = true, gone = false, timer = null, blips = 0;
    function inTerm() { var a = document.activeElement; return !!(a && typeof termEl.contains === 'function' && termEl.contains(a)); }
    function stopPoll() { polling = false; clearTimeout(timer); timer = null; }
    function teardown() { stopPoll(); if (handle) { handle.destroy(); handle = null; } }
    function focusTerm(n) { if (!handle || inTerm()) return; handle.focus(); if (n > 0) setTimeout(function () { focusTerm(n - 1); }, 100); }
    handle = window.ExtVT.mountInto(termEl, { tty: tty }, { renderer: payload.renderer });
    handle.onStatus(function (s) { connEl.textContent = (s === 'connected' || s === 'connecting…') ? '' : s; });
    handle.onNotice(function (n) { if (n && n.text) statusEl.textContent = n.text; });
    handle.onForked(function () { focusTerm(30); });
    function poll() {
      if (!polling) return;
      crCall('/api/term/attached?' + window.ExtVT.ttyQuery(tty)).then(function (r) {
        if (!polling) return;
        if (r.status === 404) {
          gone = true; teardown();
          var t = topEntry();
          if (t && t.panel === mountedPanel) close();
          else statusEl.textContent = 'This login terminal has ended. Close this window.';
          return;
        }
        if (r.ok) { blips = 0; timer = setTimeout(poll, 2000); return; }
        if (r.status === 0 && ++blips < 5) { timer = setTimeout(poll, 2000); return; }   // transient blip, capped
        stopPoll(); connEl.textContent = (r.body && r.body.error) || ('login status unavailable (' + r.status + ')');
      });
    }
    timer = setTimeout(poll, 2000);
    function onClose() {
      var wasGone = gone; teardown();
      var fin = function () { if (payload.onDone) payload.onDone(wasGone); };   // after the close POST settles: the outcome is recorded by then
      if (wasGone) fin();
      else Promise.resolve(crCall('/api/term/close', 'POST', window.ExtVT.ttyBody(tty, {}, ''))).then(fin, fin);
    }
    return { backdrop: chrome.backdrop, panel: chrome.panel, onClose: onClose, onPanel: onPanel };
  }

  function quickPromptsBlock() {
    var box=h('div',{class:'cr-cfg-prompts'}), list=h('div',{}), status=h('p',{'aria-live':'polite'});
    var name=h('input',{type:'text',maxlength:'32','aria-label':'Prompt name',placeholder:'name'});
    var body=h('textarea',{maxlength:'4000','aria-label':'Prompt body',placeholder:'Prompt text'});
    var save=h('button',{type:'button',text:'Save prompt'});
    box.appendChild(h('h3',{text:'Quick prompts'}));box.appendChild(name);box.appendChild(body);box.appendChild(save);box.appendChild(status);box.appendChild(list);
    async function change(action, promptName, promptBody) {
      var response=await fetch('/api/prompts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action,name:promptName,body:promptBody})});
      if(!response.ok){var e=await response.json().catch(function(){return {};});throw new Error(e.error||'Prompt update failed');}
      return response.json();
    }
    async function refresh() {
      try {
        var response=await fetch('/api/prompts');if(!response.ok)throw new Error('Prompt library unavailable');
        var data=await response.json();list.innerHTML='';
        (Array.isArray(data.prompts)?data.prompts:[]).forEach(function(item){
          var edit=h('button',{type:'button',text:'Edit'}),remove=h('button',{type:'button',text:'Delete'});
          edit.addEventListener('click',function(){name.value=item.name;body.value=item.body;});
          remove.addEventListener('click',async function(){try{await change('delete',item.name);status.textContent='Deleted';await refresh();}catch(e){status.textContent=e.message;}});
          list.appendChild(h('div',{},[h('span',{text:item.name}),edit,remove]));
        });
      } catch(e){status.textContent=e.message;}
    }
    save.addEventListener('click',async function(){
      try{await change('save',name.value,body.value);name.value='';body.value='';status.textContent='Saved';await refresh();}
      catch(e){status.textContent=e.message;}
    });
    refresh();return box;
  }
  // quick-prompts-config end

  function renderConfig(payload) {
    var srv = (payload && payload.server) || {};
    // One-shot cleanup of the retired browser-only board-tiles preference. The
    // count is server-owned now (config.BOARD_INITIAL); a stored value is
    // ignored and dropped, never migrated.
    try { localStorage.removeItem('cr.boardTileCount'); } catch (e) {}
    var retentionPromise = null;
    // Header subtitle: 5c gives Config the real server address (its mock shows
    // "localhost:8790") — not "bob". The honest source for that on THIS page
    // is the page's own location, not a guessed/invented config field or a request:
    // this dialog is always served BY Bob, the app it's showing settings for, so
    // location.host already IS that address.
    var subtitle = (window.location && window.location.host) || '';
    var chrome = buildChrome('config', 'Config', 'gear', subtitle, true);
    chrome.panel.classList.add('cr-dialog-config');

    var sections = ['Interface', 'Board', 'Terminal', 'Agents', 'Usage', 'Models','Notifications', 'Server', 'Tunnel', 'Data files'];
    var nav = h('div', { class: 'cr-cfg-nav' });
    var body = h('div', { class: 'cr-cfg-body' });
    // `payload.section` lets a caller open Config straight onto a given tab -- the boot-
    // time "tunnel restored" toast (see checkTunnelOnBoot()) uses this to land on Tunnel
    // instead of the default Interface tab. Every other existing caller omits `section`
    // and gets the unchanged default.
    var active = (payload && payload.section) || 'Interface';
    var hiddenSection = null;   // requested section hidden by server policy (Models without a key)
    var wantModels = active === 'Models';   // Models is hidden until GET /api/config says a key is saved (fail closed)
    var mdlData = null, mdlBusy = false, mdlTimer = null, mdlRescan = false, mdlCatRefresh = false, mdlFocusHeld = false;   // Config -> Models: the last GET /api/models body
    // Config -> Models is rebuilt on every reload (an action, a server push, a poll), so the control that had keyboard
    // focus is remembered by its card or row plus its name, and focused again. mdlSeen is the last one focused: a
    // button disabled by its own click has already lost focus when the reload comes.
    var mdlSeen = null, mdlKeep = null;
    function mdlControls() { return Array.prototype.slice.call(body.querySelectorAll('button, select, input, textarea, summary')); }
    function mdlKey(n) {
      if (active !== 'Models' || !n || n === body || !body.contains(n)) return null;
      var card = n.closest('.mixwrapper'), row = n.closest('[data-help-anchor]'), lab = n.closest('label');
      var role = lab && lab.querySelector('.mixrole');
      return { scope: card ? 'card:' + card.querySelector('.mixpath').textContent : row ? row.getAttribute('data-help-anchor') : '',
               name: n.tagName + ':' + (n.getAttribute('aria-label') || (role ? role.textContent : n.tagName === 'SELECT' ? '' : n.textContent)),
               at: mdlControls().indexOf(n) };
    }
    body.addEventListener('focusin', function (e) { mdlSeen = mdlKey(e.target); });
    body.addEventListener('focusout', function (e) { if (!e.target.disabled && e.target.isConnected) mdlSeen = null; });
    function mdlReload() {
      mdlKeep = mdlKey(document.activeElement) || mdlSeen || mdlKeep;
      mdlData = null;
      if (active === 'Models') renderSection();
    }
    function mdlRefocus() {        // the same control, else one in its card or row, else the next one down
      var k = mdlKeep, now = document.activeElement;
      mdlKeep = null;
      if (!k || (now && now !== document.body && document.body.contains(now))) return;     // never taken from where the user is
      var all = mdlControls(), keys = all.map(mdlKey);
      var off = function (n) { return Math.abs(all.indexOf(n) - k.at); };
      var near = all.filter(function (n, i) { return keys[i].scope === k.scope; }).sort(function (a, b) { return off(a) - off(b); });
      near = near.filter(function (n) { return mdlKey(n).name === k.name; }).concat(k.scope ? near : [], all.slice(Math.max(0, k.at)));
      for (var i = 0; i < near.length; i++) {
        if (near[i].disabled) continue;
        near[i].focus({ preventScroll: true });
        if (document.activeElement === near[i]) return;
      }
    }
    var orNote = null;   // the OpenRouter 'launcher not configured' note, toggled in place
    // Tunnel section's own state -- local to THIS renderConfig() call, so it starts fresh
    // every time the dialog opens. `tunnel` is the masked snapshot (GET /api/tunnel, now
    // also carrying on/pid/started/expires/error/cloudflared/autostarted -- see
    // postTunnelCtl's comment); `tunnelRevealed` is null until "Show" is clicked (or a
    // rotate response asks for a fresh reveal) and is never written back to anything that
    // outlives this dialog instance -- closing/reopening always starts masked again,
    // satisfying "the revealed value must not persist across dialog close/reopen" (the
    // security requirement this feature was built under).
    var tunnel = {};
    var tunnelRevealed = null;
    // One-shot "Rotated — old logins are signed out" note, shown for exactly the render
    // right after a rotate_creds round trip lands, then cleared so it doesn't linger on
    // every later re-render of this section (e.g. the live GET /api/tunnel poll below).
    var tunnelJustRotated = false;
    // Last failed read-only toggle's error. Kept in section state (not on the status element) so the
    // renderSection() that follows the POST rebuilds the row with it instead of wiping it.
    var roError = null;
    // Deep-link error records (Config → Data files). Local-only route: a tunnel
    // or read-only caller gets a 403 and the block says so, never a fake empty.
    var linkErrors = { loaded: false, denied: false, rows: [], clearError: '' };

    // --- P8: "Show me" -----------------------------------------------------
    // A `#config/<Section>?show=<anchor>` link opens Config and, only because
    // the URL asked, rings the one control named by the anchor. It never runs
    // the control. Esc or any click dismisses it; the retry covers sections
    // whose rows arrive from an async read (Agents, Models, Tunnel).
    var showMeState = null;
    function findHelpAnchor(root, anchor) {
      // Walk the tree instead of an attribute selector so the Node DOM shim
      // and older browsers behave exactly like a real querySelectorAll.
      var found = null;
      (function walk(node) {
        if (found || !node) return;
        var kids = node.childNodes || node._children || [];
        for (var i = 0; i < kids.length; i++) {
          var c = kids[i];
          if (c && c.getAttribute && c.getAttribute('data-help-anchor') === anchor) {
            found = c;
            return;
          }
          walk(c);
          if (found) return;
        }
      })(root);
      return found;
    }
    function inConfigPanel(node) {
      while (node) {
        if (node === chrome.panel) return true;
        node = node.parentNode;
      }
      return false;
    }
    function clearShowMeVisual() {
      var st = showMeState;
      if (!st) return;
      if (st.target && st.target.classList) st.target.classList.remove('cr-showme-target');
      (st.path || []).forEach(function (n) {
        if (n && n.classList) n.classList.remove('cr-showme-path');
      });
      if (st.tag && st.tag.parentNode) st.tag.parentNode.removeChild(st.tag);
      chrome.panel.classList.remove('cr-showme-active');
      st.target = null;
      st.path = [];
      st.tag = null;
    }
    function positionShowMeTag() {
      var st = showMeState;
      if (!st || !st.tag || !st.target) return;
      var r = null, pr = null;
      try { r = st.target.getBoundingClientRect ? st.target.getBoundingClientRect() : null; } catch (e) {}
      try { pr = chrome.panel.getBoundingClientRect ? chrome.panel.getBoundingClientRect() : null; } catch (e2) {}
      if (r && pr && typeof r.left === 'number' && typeof pr.left === 'number') {
        st.tag.style.left = Math.max(8, r.left - pr.left) + 'px';
        st.tag.style.top = Math.max(8, r.top - pr.top - 34) + 'px';
      }
    }
    function dismissShowMe() {
      var st = showMeState;
      if (!st) return;
      clearShowMeVisual();
      st.anchor = '';
      if (st.timer) { clearInterval(st.timer); st.timer = null; }
      if (st.click) {
        try { document.removeEventListener('click', st.click, true); } catch (e) {}
        st.click = null;
      }
    }
    function applyShowMe() {
      var st = showMeState;
      if (!st || !st.anchor) return;
      st.tries = (st.tries || 0) + 1;
      // Async Config sections get a bounded chance to render their anchors.
      if (st.tries > 60 && !st.target) { dismissShowMe(); return; }
      var target = findHelpAnchor(chrome.panel, st.anchor);
      if (!target) return;
      if (st.target === target && inConfigPanel(target)) { positionShowMeTag(); return; }
      clearShowMeVisual();
      st.target = target;
      target.classList.add('cr-showme-target');
      var bodyEl = null, n = target;
      while (n && n !== chrome.panel) {
        if (n.classList && n.classList.contains('cr-cfg-body')) { bodyEl = n; break; }
        n = n.parentNode;
      }
      if (bodyEl) {
        var child = target;
        while (child && child.parentNode !== bodyEl) child = child.parentNode;
        if (child && child.classList) {
          child.classList.add('cr-showme-path');
          st.path.push(child);
        }
      }
      chrome.panel.classList.add('cr-showme-active');
      var tag = h('div', { class: 'cr-showme-tag' }, [
        h('span', { class: 'cr-showme-tag-label' }, [
          'Here: ' + (target.getAttribute('data-help-label') || 'this control')
        ]),
        h('kbd', { class: 'cr-showme-tag-key' }, ['Esc'])
      ]);
      chrome.panel.appendChild(tag);
      st.tag = tag;
      try { target.scrollIntoView({ block: 'center' }); }
      catch (e3) { try { target.scrollIntoView(); } catch (e4) {} }
      positionShowMeTag();
    }
    function showMe(anchor) {
      if (!anchor) return false;
      if (showMeState) dismissShowMe();
      showMeState = { anchor: String(anchor), target: null, tag: null, path: [], timer: null,
                      click: null, tries: 0 };
      applyShowMe();
      showMeState.timer = setInterval(applyShowMe, 250);
      // Node's timers keep the event loop alive; browsers have no unref.
      if (showMeState.timer && typeof showMeState.timer.unref === 'function') {
        showMeState.timer.unref();
      }
      var onClick = function () { dismissShowMe(); };
      showMeState.click = onClick;
      // Not the click that opened this route/tab.
      setTimeout(function () {
        if (showMeState && showMeState.click === onClick) {
          try { document.addEventListener('click', onClick, true); } catch (e) {}
        }
      }, 0);
      return true;
    }

    // Polls GET /api/tunnel every 1500ms (cap ~40 tries) while a just-started/rotated
    // tunnel is still connecting (`on` but no `url` yet) -- stops the moment a url lands,
    // an error is reported, or the tunnel is no longer on. Guards every step on
    // chrome.panel.isConnected so a closed dialog's stale timer never touches a detached
    // render or a DOM that isn't there anymore.
    function pollTunnel(triesLeft) {
      if (triesLeft <= 0 || !chrome.panel.isConnected) return;
      setTimeout(function () {
        if (!chrome.panel.isConnected) return;
        fetchTunnelPublic(function (t) {
          if (!t || !chrome.panel.isConnected) return;
          tunnel = t;
          if (active === 'Tunnel') renderSection();
          if (t.on && !t.url && !t.error) pollTunnel(triesLeft - 1);
        });
      }, 1500);
    }

    // A generic editable row for a server config.json key: renders whatever `ctlFn(value,
    // onCommit)` builds, POSTs on commit, shows an honest Saved/Failed badge, and rolls the
    // control back to the server's last-known-good value on failure (never leaves the UI
    // showing a value the server rejected as if it had been accepted).
    // `onFail`, if given, runs BEFORE the section re-render on a rejected save -- for a
    // row whose control has side effects beyond its own DOM (icon style/size apply live
    // to the whole page instantly, not just to this control), the re-render alone snaps
    // the control back but leaves that outside effect showing the rejected value. Optional
    // and additive: existing callers that don't pass it behave exactly as before.
    function serverRow(label, key, sub, ctlFn, onFail) {
      var meta = srv.cfg && srv.cfg[key];
      var value = meta ? meta.value : undefined;
      var status = statusBadge();
      if (srv.lastFail && srv.lastFail.key === key) {
        showStatus(status, false, srv.lastFail.msg);
        srv.lastFail = null;
      }
      var restart = (meta && meta.restart) || false;
      var ctl = ctlFn(value, function (newVal, done, write) {
        (write || function (cb) { postConfigValue(key, newVal, cb); })(function (ok, resp) {
          if (ok) {
            if (srv.cfg && srv.cfg[key]) srv.cfg[key].value = resp.value;
            showStatus(status, true);
            // UI_VIEW is server-owned and this row is its only in-dialog commit:
            // apply the saved value to this tab (the view modules listen for the
            // document-level ui:view event UI.view.set dispatches).
            if (key === 'UI_VIEW' && window.UI && UI.view && typeof UI.view.set === 'function') {
              UI.view.set(resp.value === 'classic' ? 'classic' : 'cr');
            }
            if (key === 'EXTERNAL_TERMINAL' && typeof window.termExtReset === 'function') window.termExtReset();
            // OPENROUTER_CONFIGURED is server-judged and depends only on the launcher: re-read it
            // (never derive it here) and toggle the note in place, so focus and the Saved badge survive.
            if (key === 'OPENROUTER_LAUNCHER') {
              fetchServerConfig(function (cfg) {
                if (!cfg || !('OPENROUTER_CONFIGURED' in cfg)) return;   // error body on non-OK
                srv.cfg = cfg;
                if (orNote) orNote.hidden = cfg.OPENROUTER_CONFIGURED !== false;
              });
            }
          } else {
            srv.lastFail = {key: key, msg: (resp && resp.error) || 'request failed'};
            if (typeof onFail === 'function') onFail();
            // A read-only refusal still switches this tab (as chooseView does),
            // and the section re-render below must keep the picked value rather
            // than snapping back to the old server one.
            if (key === 'UI_VIEW' && window.UI) {
              var picked = newVal === 'classic' ? 'classic' : 'cr';
              if (srv.cfg && srv.cfg[key]) srv.cfg[key].value = picked;
              if (UI.view && typeof UI.view.set === 'function') UI.view.set(picked);
              if (UI.toast) UI.toast({title: 'View not saved', body: (resp && resp.error) || 'This view is read-only here.'});
            }
            renderSection();   // snap every control in this section back to last-known-good
          }
          // Optional completion hook, so a caller can chain a second save (and
          // only then refresh) without guessing when the first was acknowledged.
          if (typeof done === 'function') done(ok, resp);
        });
      });
      var row = cfgRow(label, _ENVCHIP[key] || null, sub, [ctl, status], restart);
      // P8: "Go do it" / "Show me" resolves `cfg:KEY` to this row. The
      // anchor is set here, once, so every serverRow is reachable and the
      // drift test can prove each guide anchor names a real row.
      row.setAttribute('data-help-anchor', 'cfg:' + key);
      row.setAttribute('data-help-label', label);
      return row;
    }

    // Config -> Models: rows on serverRow for the saved defaults (MIX_WRAPPER / MIX_ROLES / MIX_MODELS), then
    // ExtModels panels for wrappers / catalog / LiteLLM. Everything shown is what GET /api/models sent.
    function modelsSection() {
      var EM = window.ExtModels;
      function say(t) { body.appendChild(h('p', { class: 'cr-help-note' }, [t])); }
      if (!EM) { say('The model picker is not available in this build.'); return; }
      var d = mdlData;
      if (!d) {
        say('Loading…');
        if (!mdlBusy) {
          mdlBusy = true;
          EM.load(function (r) { mdlBusy = false; mdlData = r || { error: 'unavailable' };
            if (r && r.openrouter && r.openrouter.enabled) fetch('/api/models/openrouter').catch(function () {});
            if (active === 'Models') renderSection(); }, true, mdlRescan);
          mdlRescan = false;
        }
        return;
      }
      if (d.error) { mdlCatRefresh = false; say(d.error); return; }
      // server still scanning: re-poll (bounded) until it says otherwise, repainting from fresh data
      EM.watchScan(d, function () { return active === 'Models' && chrome.panel.isConnected; }, mdlReload);
      var opts = function (sel, cur, blank, ids) {
        sel.appendChild(h('option', { value: '', text: blank }));
        ids.forEach(function (x) {
          var o = h('option', { value: x[0], text: x[1] });
          if (x[2]) o.disabled = true;
          sel.appendChild(o);
        });
        sel.value = cur || '';
        return sel;
      };
      function sec(t, sub) {
        body.appendChild(h('h3', { class: 'cr-serif-h3 mixhead', text: t }));
        if (sub) body.appendChild(h('p', { class: 'cr-help-note', text: sub }));
      }
      var repaint = function (focusHeld) { if (focusHeld === true) mdlFocusHeld = true; mdlReload(); };
      // a models push (alias sync, a listing change, an auto-applied role, a revert) re-renders the section, so the
      // banner and the role defaults stay current without a client poll. The listener itself is bound once at module
      // scope; here we only (re)point it at this render's repaint, so re-rendering never re-registers it.
      _modelsRepaint = function () { if (active === 'Models' && chrome.panel.isConnected) mdlReload(); };
      sec('Wrappers', 'Launchers the scan found. Sync models publishes the catalog into a wrapper’s alias block.');
      var wrapEl = EM.wrappers(d, repaint, function () { mdlRescan = true; repaint(); });
      if (wrapEl && wrapEl.setAttribute) {
        wrapEl.setAttribute('data-help-anchor', 'blk:wrappers');
        wrapEl.setAttribute('data-help-label', 'Model wrappers');
      }
      body.appendChild(wrapEl);
      sec('Defaults');
      body.appendChild(serverRow('Default wrapper', 'MIX_WRAPPER',
        'Used when New Claude session → Models is left closed (the open picker starts on plain claude). Only wrappers the scan found can be chosen.',
        function (value, onCommit) {
          var sel = opts(h('select', { class: 'cr-textfield' }), d.defaults && d.defaults.wrapper, 'plain claude (no wrapper)',
            (d.wrappers || []).filter(function (w) { return w.kind !== 'plain' && !w.missing; }).map(function (w) { return [w.path, w.label || w.name]; }));
          sel.addEventListener('change', function () {
            var cf = (d.role_conflicts || {})[sel.value] || [];
            if (!cf.length) { onCommit(sel.value); return; }
            var nm = (d.wrappers || []).filter(function (w) { return w.path === sel.value; })[0];
            // the server says this wrapper can't run some saved defaults: ask for replacements, never swap silently
            EM.askReplacements(cf, nm ? (nm.label || nm.name) : sel.value, function (picks) {
              if (!picks) { sel.value = (d.defaults && d.defaults.wrapper) || ''; return; }   // Cancel keeps the old wrapper
              EM.saveWrapperAndRoles(d, sel.value, picks, postConfigValue, function (ok, resp) {
                if (!ok) { sel.value = (d.defaults && d.defaults.wrapper) || ''; }
                repaint();
              });
            });
          });
          return sel;
        }));
      var fxn = EM.fixNotice(d, postConfigValue, function () { repaint(); });
      if (fxn) body.appendChild(fxn);
      var rolesRow = serverRow('Role defaults', 'MIX_ROLES',
        'Preselected model per role; a role the chosen wrapper cannot serve is left on its own default.',
        function (value, onCommit) {
          var cur = (d.defaults && d.defaults.roles) || {}, held = EM.roleSaves.held() || {};
          var wrap = h('div', { class: 'mixactions' });
          // one change per save: never rebuilt from the selects, which don't show every saved role
          function commit(changes) {
            var all = Object.assign({}, EM.roleSaves.held() || {}, changes), wasHeld = !!EM.roleSaves.held();
            onCommit(null, function (ok, resp) { if (resp && resp.conflict) repaint(true); else if (ok && wasHeld) repaint(); },
              function (cb) { EM.roleSaves.save(d, all, postConfigValue, cb); });
          }
          (d.roles || []).forEach(function (r) {
            var sel = opts(h('select', { class: 'cr-textfield' }), Object.prototype.hasOwnProperty.call(held, r.id) ? held[r.id] : cur[r.id],
              'wrapper default', EM.roleDefaultOptions(d, r, (d.defaults && d.defaults.wrapper) || ''));
            sel.addEventListener('change', function () { var c = {}; c[r.id] = sel.value; commit(c); });
            var lab = h('span', { class: 'mixrole', text: r.label || r.id });
            lab.appendChild(EM.hint(r.hint));
            wrap.appendChild(h('label', { class: 'mixrow' }, [lab, sel]));
          });
          if (EM.roleSaves.held()) {
            var again = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Save' });
            again.addEventListener('click', function () { commit({}); });
            wrap.appendChild(h('div', { class: 'mixrow', role: 'alert' }, [
              h('span', { class: 'mixnote', text: 'These roles changed in another tab. Check and save again.' }), again]));
          }
          return wrap;
        });
      body.appendChild(rolesRow);
      var heldSave = mdlFocusHeld && rolesRow.querySelector('[role="alert"] button');
      mdlFocusHeld = false;
      if (heldSave) heldSave.focus();      // the repaint after a conflict destroyed the select that had focus
      sec('Models');
      body.appendChild(serverRow('Extra model ids', 'MIX_MODELS',
        'One id per line, added to the catalog. Adding an id never edits a wrapper: use Sync models above to publish it.',
        function (value, onCommit) { return textareaCtl(value || '', function (t) { onCommit(t); }, 'vendor/model'); }));
      body.appendChild(EM.catalog(d, function () { repaint(); }));
      sec('LiteLLM');
      var llEl = EM.litellm(d, repaint);
      if (llEl && llEl.setAttribute) {
        llEl.setAttribute('data-help-anchor', 'blk:litellm');
        llEl.setAttribute('data-help-label', 'LiteLLM');
      }
      body.appendChild(llEl);
      function saveMix(key, text, cb) {
        postConfigValue(key, text, function (ok, resp) {
          if (ok && srv.cfg && srv.cfg[key]) srv.cfg[key].value = resp.value;
          cb(ok, resp);
        });
      }
      function catalogCtx() {
        return {
          catalog: d.catalog || [], roles: d.roles || [], roleDefaults: (d.defaults && d.defaults.roles) || {},
          modelsText: function () { var m = srv.cfg && srv.cfg.MIX_MODELS; return m ? (m.value || '') : null; },
          setModels: function (t, cb) { saveMix('MIX_MODELS', t, cb); },
          setRole: function (role, id, cb) { setCatalogRole(d, this, role, id, cb); },
          repaint: function () { mdlCatRefresh = true; repaint(); },
        };
      }
      var mcb = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Model catalog' });
      mcb.addEventListener('click', function () {
        open('model-catalog', { d: d, ctx: catalogCtx(),
          route: { name: 'config.catalog' }, parent: { name: 'config', section: 'Models' } });
      });
      var catRow = cfgRow('Model catalog', null, 'Browse your OpenRouter key\u2019s models with their details, add them to the catalog and set a role for each.', [mcb]);
      // P8: the guide step points at the Models section's own catalog entry.
      // The Sync models button lives one dialog deeper, so Show me stops here
      // rather than opening anything by itself.
      catRow.setAttribute('data-help-anchor', 'blk:model-sync');
      catRow.setAttribute('data-help-label', 'Model catalog');
      body.appendChild(catRow);
      // after a save from the catalog, refresh it in place with the reloaded /api/models body (open() on the topmost
      // same name calls update()); only the catalog's own repaint sets the flag, so the 3 s job repaint never wipes it
      if (mdlCatRefresh) { mdlCatRefresh = false; if (topEntry() && topEntry().name === 'model-catalog') open('model-catalog', { d: d, ctx: catalogCtx(), route: { name: 'config.catalog' }, parent: { name: 'config', section: 'Models' }, routePush: false }); }
      if (d.litellm && d.litellm.job && d.litellm.job.state === 'running') {
        clearTimeout(mdlTimer);
        mdlTimer = setTimeout(function () { if (active === 'Models' && chrome.panel.isConnected) mdlReload(); }, 3000);
      }
      mdlRefocus();
    }

    // Config -> Agents: the Explain model (B4). Two serverRows, so each key keeps its own
    // cfg: anchor and Saved badge; the line under them is the server's own verdict (never
    // re-derived here), and the Explain buttons repaint through explainTargetRefresh().
    function explainModelBlock() {
      var EM = window.ExtModels;
      var wrap = h('div', { class: 'cr-explain-block' });
      var rows = h('div', {});
      var note = h('p', { class: 'cr-help-note', 'aria-live': 'polite' });
      var picked = { d: null, wrapper: 'claude', model: '' };
      var pending = '', modelSel = null;
      wrap.appendChild(h('h3', { class: 'cr-serif-h3 mixhead', text: 'Explain' }));
      wrap.appendChild(rows);
      wrap.appendChild(note);
      note.textContent = 'Loading…';
      if (!EM) { note.textContent = 'The model picker is not available in this build.'; return wrap; }

      function onlyNotice() {
        rows.innerHTML = '';
        note.textContent = 'Choose the Explain model on the machine running Bob.';
      }
      function labelOf(path) {
        var list = (picked.d && picked.d.wrappers) || [];
        for (var i = 0; i < list.length; i++) {
          if (list[i].path === path) return list[i].label || list[i].name || path;
        }
        return path;
      }
      function modelOptions(path) {
        return EM.roleDefaultOptions ? (EM.roleDefaultOptions(picked.d, { id: 'main' }, path) || []) : [];
      }
      function idsFor(path) {
        return modelOptions(path).map(function (x) { return x[0]; });
      }
      function showTarget(t) {
        if (!t) { note.textContent = 'Couldn\u2019t read the Explain model.'; return; }
        note.textContent = t.ok
          ? 'Explain uses ' + t.label + '. Scripts go to ' + t.recipient + '.'
          : (t.error || 'Bob couldn\u2019t verify the Explain model.');
      }
      function loadTarget() {
        crCall('/api/session/explain/target').then(function (r) {
          if (r.status === 403) { onlyNotice(); return; }            // the server is the guard; this is the text
          if (r.status === 404) { note.textContent = 'Explain is not available in this build.'; return; }
          showTarget(r.ok ? (r.body || {}) : null);
        });
      }
      function afterSave() {
        try { if (typeof window.explainTargetRefresh === 'function') window.explainTargetRefresh(); } catch (e) {}
        setTimeout(loadTarget, 0);      // the POST is handled before this read; the retry covers a slow answer
        setTimeout(loadTarget, 600);
      }
      function fillModels(path, model) {
        picked.model = model || '';
        if (!modelSel) return;
        modelSel.innerHTML = '';
        modelSel.appendChild(h('option', { value: '', text: path === 'claude' ? 'current Haiku (default)' : 'Choose a model' }));
        var seen = false;
        modelOptions(path).forEach(function (x) {
          var o = h('option', { value: x[0], text: x[1] });
          if (x[2]) o.disabled = true;
          if (x[0] === picked.model) seen = true;
          modelSel.appendChild(o);
        });
        if (picked.model && !seen) {
          var gone = h('option', { value: picked.model, text: picked.model + ' (not available)' });
          gone.disabled = true;
          modelSel.appendChild(gone);
        }
        modelSel.value = picked.model;
      }
      function build() {
        rows.innerHTML = '';
        modelSel = null;
        picked.wrapper = (srv.cfg && srv.cfg.EXPLAIN_WRAPPER && srv.cfg.EXPLAIN_WRAPPER.value) || 'claude';
        if (picked.wrapper === '') picked.wrapper = 'claude';
        if (picked.wrapper !== 'claude') {   // the setting may hold a wrapper's name; the row works in paths
          var ws = (picked.d && picked.d.wrappers) || [];
          for (var wi = 0; wi < ws.length; wi++) {
            if (ws[wi].path === picked.wrapper || ws[wi].name === picked.wrapper) { picked.wrapper = ws[wi].path; break; }
          }
        }
        picked.model = (srv.cfg && srv.cfg.EXPLAIN_MODEL && srv.cfg.EXPLAIN_MODEL.value) || '';
        rows.appendChild(serverRow('Explain model', 'EXPLAIN_WRAPPER',
          'Where Explain sends a waiting command\u2019s script: plain Claude, the OpenRouter launcher, or a LiteLLM wrapper whose proxy is running.',
          function (value, onCommit) {
            var cur = (value && value !== 'claude') ? value : 'claude';
            var sel = h('select', { class: 'cr-textfield', 'aria-label': 'Explain model' });
            sel.appendChild(h('option', { value: 'claude', text: 'plain claude (Anthropic, per-role models)' }));
            var found = cur === 'claude';
            ((picked.d && picked.d.wrappers) || []).forEach(function (w) {
              if (!w || (w.kind !== 'mix' && w.kind !== 'or-lib') || w.missing) return;
              if (!w.pickable || w.pickable.indexOf('main') < 0) return;   // a hard main role can't be picked
              if (w.path === cur || w.name === cur) { found = true; cur = w.path; }
              sel.appendChild(h('option', { value: w.path, text: w.label || w.name || w.path }));
            });
            if (!found) {
              var stale = h('option', { value: cur, text: cur + ' (not found)' });
              stale.disabled = true;
              sel.appendChild(stale);
            }
            sel.value = cur;
            sel.addEventListener('change', function () {
              var w = sel.value, ids = idsFor(w);
              pending = '';
              if (w !== 'claude' && (!picked.model || ids.indexOf(picked.model) < 0)) {
                pending = w;                 // ask for a model before saving the wrapper
                fillModels(w, '');
                note.textContent = 'Choose a model for ' + labelOf(w) + ' before saving — Explain will send scripts to it.';
                return;
              }
              fillModels(w, picked.model);
              picked.wrapper = w;
              if (w === 'claude' && picked.model && ids.indexOf(picked.model) < 0) {
                picked.model = '';           // plain serves Claude ids only; blank means the current Haiku
                // Wrapper first, then the model, then the refresh — each only once the
                // previous save is acknowledged (review C4).
                onCommit('', function (ok) {
                  if (!ok) return;
                  postConfigValue('EXPLAIN_MODEL', '', function (ok2) {
                    if (ok2 && srv.cfg && srv.cfg.EXPLAIN_MODEL) srv.cfg.EXPLAIN_MODEL.value = '';
                    afterSave();
                  });
                });
              } else onCommit(w === 'claude' ? '' : w, function (ok) { if (ok) afterSave(); });
            });
            return sel;
          }));
        rows.appendChild(serverRow('Explain model id', 'EXPLAIN_MODEL',
          'The model that writes the summary. Only models the chosen subscription can serve are offered; an unroutable one is disabled.',
          function (value, onCommit) {
            modelSel = h('select', { class: 'cr-textfield', 'aria-label': 'Explain model id' });
            fillModels(pending || picked.wrapper, pending ? '' : (value || ''));
            modelSel.addEventListener('change', function () {
              var id = modelSel.value;
              if (!id && (pending || picked.wrapper !== 'claude')) {
                note.textContent = 'Choose a model for this subscription — Explain needs one.';
                return;
              }
              // A blank plain model is the current Haiku: persist it explicitly so the
              // saved setting matches what this row says (review C4).
              picked.model = id;
              if (pending) {
                var w = pending; pending = '';
                postConfigValue('EXPLAIN_WRAPPER', w, function (ok, resp) {
                  if (!ok) { note.textContent = (resp && resp.error) || 'Could not save the Explain model.'; return; }
                  picked.wrapper = w;
                  if (srv.cfg && srv.cfg.EXPLAIN_WRAPPER) srv.cfg.EXPLAIN_WRAPPER.value = w;
                  onCommit(id, function (ok2) { if (ok2) afterSave(); });  // EXPLAIN_WRAPPER first, then EXPLAIN_MODEL
                });
                return;
              }
              note.textContent = id ? '' : (picked.wrapper === 'claude' ? 'Explain will use the current Haiku model.' : '');
              onCommit(id, function (ok) { if (ok) afterSave(); });
            });
            return modelSel;
          }));
      }
      crCall('/api/session/explain/target').then(function (r) {
        if (r.status === 403) { onlyNotice(); return; }
        if (r.status === 404) { note.textContent = 'Explain is not available in this build.'; return; }
        showTarget(r.ok ? (r.body || {}) : null);
        EM.load(function (d) {
          picked.d = d || {};
          if (picked.d.error) { note.textContent = picked.d.error; return; }
          build();
        });
      });
      return wrap;
    }

    function renderSection() {
      body.innerHTML = '';
      // Re-read on every entry to Data files; a previous visit's rows are stale.
      if (active !== 'Data files' && linkErrors.loaded) {
        linkErrors.loaded = false;
        linkErrors.denied = false;
        linkErrors.rows = [];
        linkErrors.clearError = '';
      }
      // Setup and Help context: the panel names the topic for `?`, and each
      // section header carries its own ? icon (plan §4.1, decision 4/11).
      var helpSlug = String(active).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
      chrome.panel.setAttribute('data-help-topic', 'config:' + helpSlug);
      body.appendChild(h('div', { class: 'cr-cfg-section-head' }, [
        h('h3', { class: 'cr-cfg-section-title', text: active }),
        h('button', {
          type: 'button', class: 'cr-cfg-help',
          'aria-label': 'Setup and Help for ' + active,
          title: 'Setup and Help for ' + active,
          onclick: function () {
            if (_ctx && _ctx.emit) _ctx.emit('open:help', { topic: 'config:' + helpSlug, newTab: true });
          }
        }, [glyph('help', '')])
      ]));
      if (active !== 'Models') mdlData = null;     // re-fetch every time the tab is entered
      Array.prototype.forEach.call(nav.children, function (b) { b.classList.toggle('is-active', b.textContent === active); });
      if (active === 'Interface') {
        var themeVal = (_ctx && _ctx.theme && _ctx.theme.get) ? _ctx.theme.get() : 'auto';
        body.appendChild(cfgRow('Theme', null, 'Follows prefers-color-scheme unless overridden.',
          segmented([['auto', 'Auto'], ['light', 'Light'], ['dark', 'Dark']], themeVal, function (v) {
            if (_ctx && _ctx.theme && _ctx.theme.set) _ctx.theme.set(v);
          })));
        // View picker: server-owned (config.UI_VIEW), so a switch here applies
        // everywhere (a phone on the tunnel switches the desktop too). The
        // commit goes through serverRow ALONE: its ok branch applies the value
        // and its fail (read-only) branch applies it to this tab and says why —
        // see serverRow below. Calling chooseView() here as well would POST the
        // key a second time and then snap the control back on a refusal.
        body.appendChild(serverRow('View', 'UI_VIEW',
          'Which view the app opens in: the Control Room or the classic dashboard. Server-wide.',
          function (value, onCommit) {
            return segmented([['cr', 'Control Room'], ['classic', 'Classic']], value || 'cr', function (v) {
              onCommit(v);
            });
          }));
        // Palette picker: lists the shared registry (UI.palettes). The
        // `classic` entry is a global [data-palette] block that applies to
        // both views; `tracker` is the default and removes the attribute.
        var paletteApi = (window.UI && window.UI.palette) ? window.UI.palette : null;
        var palettes = (window.UI && window.UI.palettes) || [];
        if (paletteApi && palettes.length) {
          var paletteVal = (typeof paletteApi.current === 'function') ? paletteApi.current() : 'tracker';
          body.appendChild(cfgRow('Palette', null, 'Colour palette for both views.',
            segmented(palettes.map(function (p) { return [p.id, p.name || p.id]; }), paletteVal, function (v) {
              if (typeof paletteApi.apply === 'function') paletteApi.apply(v);
            })));
        }
        // Re-applies the last server-known-good icon style/scale -- used to snap the
        // LIVE preview (applyIconStyle, applied instantly by the two rows below, ahead
        // of any server round-trip) back if a save is rejected. serverRow's own
        // renderSection() already rebuilds the controls themselves; this covers the
        // page-wide visual effect those controls also trigger, which a DOM re-render
        // alone doesn't touch.
        function revertIconPreview() {
          if (typeof window.applyIconStyle !== 'function') return;
          var styleVal = (srv.cfg && srv.cfg.ICON_STYLE) ? srv.cfg.ICON_STYLE.value : 'icons';
          var scaleVal = (srv.cfg && srv.cfg.ICON_SCALE) ? srv.cfg.ICON_SCALE.value : 100;
          window.applyIconStyle(styleVal || 'icons', scaleVal != null ? scaleVal : 100);
        }
        body.appendChild(serverRow('Icon style', 'ICON_STYLE',
          'Icons draws the built-in symbol set; Emoji uses colour emoji; Text uses plain typographic glyphs.',
          function (value, onCommit) {
            return segmented([['icons', 'Icons'], ['emoji', 'Emoji'], ['text', 'Text']], value || 'icons', function (v) {
              if (typeof window.applyIconStyle === 'function') {
                var scaleVal = (srv.cfg && srv.cfg.ICON_SCALE) ? srv.cfg.ICON_SCALE.value : 100;
                window.applyIconStyle(v, scaleVal != null ? scaleVal : 100);
              }
              onCommit(v);
            });
          }, revertIconPreview));
        body.appendChild(serverRow('Icon size', 'ICON_SCALE',
          'Scales icons/emoji across the app. Drag for a live preview; releases the slider to save.',
          function (value, onCommit) {
            return sliderCtlLive(75, 200, value != null ? value : 100, onCommit, function (v) {
              if (typeof window.applyIconStyle === 'function') {
                var styleVal = (srv.cfg && srv.cfg.ICON_STYLE) ? srv.cfg.ICON_STYLE.value : 'icons';
                window.applyIconStyle(styleVal || 'icons', v);
              }
            }, '%');
          }, revertIconPreview));
        // Tri-state, drawn with the same `segmented` control as Theme above: a
        // two-state switch cannot express 'auto' and would collapse it away on
        // first touch, leaving no way back to the default.
        body.appendChild(cfgRow('Session rail', null, 'Auto collapses it inside a session and on narrow screens; Open and Collapsed override that.',
          segmented([['auto', 'Auto'], ['open', 'Open'], ['collapsed', 'Collapsed']], readRailPref(), function (v) { writeRailPref(v); })));
        body.appendChild(cfgRow('Cards start folded', null, 'Every detail-view panel starts collapsed except the Conversation timeline.',
          toggleCtl(readPref(CFG_PREF_KEYS.cardsFolded, true), function (v) { writePref(CFG_PREF_KEYS.cardsFolded, v); })));
        body.appendChild(cfgRow('Progress view', null, 'Which progress panel leads the detail view\'s left column, above State: Heartbeat (where tokens and tool time went) or Progress spine (the task plan over time).',
          segmented([['heartbeat', 'Heartbeat'], ['spine', 'Progress spine']], readPref(CFG_PREF_KEYS.progressView, 'heartbeat'), function (v) { writePref(CFG_PREF_KEYS.progressView, v); })));
        // Fix (drift 4): 5c draws this as ONE row — "Desktop notifications + sound" —
        // not two separate toggles. Combined here, but both underlying preferences
        // still get set on every flip: `desktopNotif` (this dialog's own pref, read by
        // the permission-nudge logic) AND the REAL sound switch. That real switch is
        // `soundOn`/`toggleSound()` (app.js globals, same `soundOff` localStorage key
        // the classic bell and ext_cr_boot.js's `toggle:notifications` handler already
        // share) -- NOT the disconnected `cr.notif.sound` pref this row used to write
        // only to itself, which nothing else ever read. That was a real gap, not a
        // deliberate second source of truth: fixed by routing through the same global
        // toggleSound() so this control now drives the one real sound switch the rest
        // of the app already has, instead of a shadow copy of it.
        body.appendChild(cfgRow('Desktop notifications + sound', null, 'Only while the tab is in the background.',
          toggleCtl(
            (typeof soundOn !== 'undefined') ? soundOn : readPref(CFG_PREF_KEYS.sound, true),
            function (v) {
              writePref(CFG_PREF_KEYS.desktopNotif, v);
              writePref(CFG_PREF_KEYS.sound, v);
              if (typeof soundOn !== 'undefined' && soundOn !== v && typeof toggleSound === 'function') toggleSound();
            }
          )));
      } else if (active === 'Board') {
        // Server-owned first-screen size (config.BOARD_INITIAL, 3–60). The board
        // reads it from /api/list's X-Board-Initial header; scrolling loads the
        // rest a BOARD_PAGE at a time, so this is no longer a hard cap.
        body.appendChild(serverRow('Board tiles', 'BOARD_INITIAL',
          'How many session tiles the board shows first. More load as you scroll.',
          function (value, onCommit) {
            return sliderCtlCommit(3, 60, value != null ? value : 8, onCommit);
          }));
        // Fix 2b — this is the SAME poll() /api/session timer app.js's track() already
        // runs (2s by default, and the project's hard rule keeps that the default) —
        // ext_cr_boot.js re-arms that one timer at the chosen cadence instead of adding a
        // second loop. It does not touch the separate 5s /api/list (board/rail) poll.
        body.appendChild(cfgRow('Poll interval', null, 'How often the open session’s detail view re-polls the server. (The board/rail list poll stays fixed at 5s.)',
          segmented([[1000, '1s'], [2000, '2s'], [5000, '5s']], readPref(CFG_PREF_KEYS.pollMs, 2000), function (v) { writePref(CFG_PREF_KEYS.pollMs, v); })));
        body.appendChild(serverRow('Live window', 'LIVE_WINDOW',
          'How long a session with no new activity still counts as "live" before it shows as done. Applies to the server at once; open pages pick it up on reload.',
          function (value, onCommit) {
            return sliderCtlCommit(30, 1800, value != null ? value : 300, onCommit, 's');
          }));
        body.appendChild(serverRow('Header line', 'HEADER_LINE',
          'What the session\'s one-line status shows, in the header, on board cards and in both session lists: a background job\'s one-line status (falls back to the latest narration when the session isn\'t a job), or always the latest narration.',
          function (value, onCommit) {
            return segmented([['summary', 'Job summary'], ['narration', 'Narration']], value || 'summary', onCommit);
          }));
        body.appendChild(serverRow('Session snapshot TTL', 'SNAPSHOT_TTL_MIN',
          'How old a cached session may be and still show, labelled, while it refreshes after a switch — and how long a page whose updates are failing stays up before it says so. The slider covers 5–240; env BOB_SNAPSHOT_TTL_MIN or config.json accept 1–1440.',
          function (value, onCommit) { return sliderCtlCommit(5, 240, value != null ? value : 30, onCommit, ' min'); }));
        body.appendChild(serverRow('Pending-work scan', 'PENDING_INTERVAL',
          'Scan every <interval>, e.g. 7d, 2w, 3m, or off. m means months. Default 90d. A change applies within an hour.',
          function (value, onCommit) {
            return textFieldCtl(value != null && value !== '' ? value : '90d', function (v) { onCommit(String(v).trim()); });
          }));
        body.appendChild(serverRow('Pending-work cleanup', 'PENDING_CLEAN',
          'What a scan does with what it finds. Off: no cleanup. List only: reports what it would delete and deletes nothing. Safe delete: removes merged, clean, idle worktrees and finished sessions\' scratch folders. Turning on Safe delete is only accepted from this machine.',
          function (value, onCommit) {
            return segmented([['off', 'Off'], ['dry-run', 'List only'], ['safe', 'Safe delete']], value || 'dry-run', onCommit);
          }));
        var schedEl = schedulerBlock();
        if (schedEl) body.appendChild(schedEl);
      } else if (active === 'Terminal') {
        function revertTermTheme() {
          if (typeof window.applyTermTheme !== 'function') return;
          window.applyTermTheme((srv.cfg && srv.cfg.TERM_THEME && srv.cfg.TERM_THEME.value) || 'black');
        }
        body.appendChild(serverRow('Terminal colours', 'TERM_THEME',
          'Black: every terminal (pop-up, full tab, Control Room pane, login window) stays black in light and dark theme. Follow app theme: terminals use the app\'s light/dark colours; the Control Room pane stays dark. A full-tab terminal\'s own button flips that tab only, until reload.',
          function (value, onCommit) {
            return segmented([['black', 'Black'], ['app', 'Follow app theme']], value || 'black', function (v) {
              if (typeof window.applyTermTheme === 'function') window.applyTermTheme(v);   // live preview
              onCommit(v);
            });
          }, revertTermTheme));
        body.appendChild(serverRow('Terminal renderer', 'TERM_RENDERER',
          'Default for newly-opened terminals — already switchable live per-terminal from its own toolbar.',
          function (value, onCommit) {
            return segmented([['xterm', 'xterm'], ['grid', 'grid']], value || 'xterm', onCommit);
          }));
        body.appendChild(serverRow('Max terminals', 'MAX_TERMS', 'Clamped to 1–64.',
          function (value, onCommit) {
            return sliderCtlCommit(1, 64, value != null ? value : 12, onCommit, '');
          }));
        body.appendChild(serverRow('Idle terminal TTL', 'TERM_IDLE_TTL_MIN',
          'A terminal nobody types into, and whose program prints nothing that counts, is closed after this many minutes, even while a pane shows it. An open but untouched pane does not keep it alive: a Claude waiting on you, or an unsent draft, is closed after the TTL too (a working or recently live Claude is still held; the session can be resumed). The slider covers 5–240; env BOB_TERM_IDLE_TTL_MIN or config.json accept 1–1440. Output counts as activity for a program or a local Claude, but not for a Claude client or the agents board, which close even while their spinners move. A Claude is kept open while its tool or background shells run, and while its transcript was written within the larger of LIVE_WINDOW and this TTL, whether by another terminal or by this pane\'s own Claude.',
          function (value, onCommit) {
            return sliderCtlCommit(5, 240, value != null ? value : 30, onCommit, ' min');
          }));
        body.appendChild(serverRow('Terminal enabled', 'TERMINAL',
          'The kill-switch. ON means Bob can start real shell processes on this machine, not just read logs — turn it OFF if you only want the read-only dashboard.',
          function (value, onCommit) {
            return toggleCtl(value !== false, onCommit);
          }));
        body.appendChild(serverRow('Offer bypass permissions', 'BYPASS_PERMISSIONS',
          'ON: Claude sessions Bob opens or resumes get --allow-dangerously-skip-permissions, so "bypass permissions" is one of the modes in Shift+Tab (a session never starts in it). OFF: sessions Bob opens or resumes from now on do not offer it, and the copy-paste resume commands leave it out. Takes effect on the next launch or resume; a session already running keeps the modes it started with. Can be changed only from this machine.',
          function (value, onCommit) {
            return toggleCtl(value !== false, onCommit);
          }));
        body.appendChild(serverRow('External terminal launch', 'EXTERNAL_TERMINAL',
          'Off by default. ON: the Resume ▾ menu offers Resume externally ↗ / Open externally ↗ (and ⌥-click), which open your macOS Terminal or iTerm on this machine. OFF: those items are hidden and the server refuses the launch. Can be changed only from this machine.',
          function (value, onCommit) { return toggleCtl(value === true, onCommit); }));
        body.appendChild(serverRow('External terminal app', 'TERM_APP', 'Terminal or iTerm, used when External terminal launch is on.',
          function (value, onCommit) {
            return segmented([['Terminal', 'Terminal'], ['iTerm', 'iTerm']], value || 'Terminal', onCommit);
          }));
        // No OpenRouter key saved (server flag): the gateway choice and the OpenRouter launcher rows are hidden, and the
        // server runs every new session on Anthropic whatever GATEWAY says.
        if (orEnabled()) {
        body.appendChild(serverRow('Model gateway', 'GATEWAY',
          'Where new Claude sessions are sent: Anthropic directly, or OpenRouter via the OpenRouter launcher command. Resumed sessions always reopen on the gateway they ran on.',
          function (value, onCommit) {
            return segmented([['anthropic', 'Anthropic'], ['openrouter', 'OpenRouter']], value || 'anthropic', onCommit);
          }));
        // server-owned flag (never re-derived here): shown only when the server says the launcher isn't usable
        orNote = h('p', { class: 'cr-help-note' }, ['OpenRouter: launcher not configured']);
        orNote.hidden = !(srv.cfg && srv.cfg.OPENROUTER_CONFIGURED === false);
        body.appendChild(orNote);
        body.appendChild(serverRow('OpenRouter launcher', 'OPENROUTER_LAUNCHER',
          'Command or path of a wrapper that exports OpenRouter env vars and execs claude. Needed for the OpenRouter gateway (new and resumed sessions). Empty = not configured.',
          function (value, onCommit) { return textFieldCtl(value || '', function (v) { onCommit(String(v).trim()); }); }));
        body.appendChild(serverRow('OpenRouter slot file', 'OPENROUTER_SLOTS_FILE',
          'Path to an env file with OR_MODEL_HIGH / OR_MODEL_MID / OR_MODEL_LOW lines; shows which model each /model slot maps to. Empty = no hints.',
          function (value, onCommit) { return textFieldCtl(value || '', function (v) { onCommit(String(v).trim()); }); }));
        } else orNote = null;
        body.appendChild(serverRow('Command allowlist', 'TERM_ALLOW',
          'One argv prefix per line; replaces the default set outright. Leave empty to use the built-in default set.',
          function (value, onCommit) {
            return textareaCtl(value || '', function (text) { onCommit(text); }, 'default set (leave empty)');
          }));
      } else if (active === 'Models') {
        modelsSection();
      } else if (active === 'Agents') {
        var agEl = agentsBlock(); if (agEl) body.appendChild(agEl);
        body.appendChild(explainModelBlock());
      } else if (active === 'Usage') {
        var usEl = usageBlock(); if (usEl) body.appendChild(usEl);
        else body.appendChild(h('p', { class: 'cr-help-note' }, ['Usage is shown on this machine only.']));
      } else if (active === 'Notifications') {
        // Fix (drift 4): this tab used to carry its own second copy of the two toggles
        // now combined into the Interface tab's single "Desktop notifications + sound"
        // row -- a real, functioning duplicate control, not just repeated copy. Removed
        // rather than mirrored; the tab itself stays (5c's own Config nav still lists
        // it) since nothing here calls for deleting the nav entry, only the duplication.
        body.appendChild(h('p', { class: 'cr-help-note' }, [
          'Desktop notifications + sound now lives on the Interface tab — one row, one setting.',
        ]));
      } else if (active === 'Server') {
        body.appendChild(quickPromptsBlock());
        body.appendChild(serverRow('Notify command', 'NOTIFY_CMD',
          'Runs on this machine when a long Claude turn ends and no dashboard is open. Tokens: {title} {project} {minutes}. Example: ["/usr/bin/osascript","-e","on run argv","-e","display notification (item 1 of argv) with title \\\"Claude done\\\"","-e","end run","{title}"] . Empty list disables it. Command arguments are visible in Config; do not put secrets in them. Title and project come from the matching running Claude session when available; otherwise the title is Claude session and the project comes from the pid file. Turn endings use pid-file status. Ambiguous duplicate pid files are skipped. Auggie is not supported; turns already busy at startup are timed from the first observation.',
          function (value, onCommit) {
            return textFieldCtl(JSON.stringify(value || []), function (text) {
              try { onCommit(JSON.parse(text)); } catch (_) { onCommit(text); }
            });
          }));
        body.appendChild(serverRow('Notify minimum turn', 'NOTIFY_MIN_TURN', 'Minimum turn duration, in seconds (30–3600).',
          function (value, onCommit) { return textFieldCtl(value == null ? 120 : value, onCommit, {type: 'number', min: 30, max: 3600}); }));
        var notifyStatus = h('span', { class: 'cr-cfg-status', 'aria-live': 'polite' });
        var notifyTest = crBtn('Test', function () {
          crCall('/api/notify/status').then(function (before) {
            if (!before.ok) { notifyStatus.textContent = (before.body && before.body.error) || 'Status unavailable'; return; }
            return crCall('/api/notify/test', 'POST', {}).then(function (r) {
              if (!r.ok) { notifyStatus.textContent = (r.body && r.body.error) || 'Test failed'; return; }
              notifyStatus.textContent = 'Queued';
              setTimeout(function () {
                crCall('/api/notify/status').then(function (after) {
                  if (!after.ok) { notifyStatus.textContent = (after.body && after.body.error) || 'Status unavailable'; return; }
                  var last = after.body.last || {};
                  notifyStatus.textContent = last.at > ((before.body.last || {}).at || 0) && String(last.reason || '').indexOf('test: ') === 0
                    ? 'rc ' + (last.rc == null ? 'unavailable' : last.rc) + ' · ' + last.reason
                    : 'Pending or rate limited';
                });
              }, 3000);
            });
          });
        });
        body.appendChild(cfgRow('Test notify command', null, 'Run the saved command once on this machine, even while this dashboard is open.', [notifyTest, notifyStatus]));
        body.appendChild(cfgRow('Auth', 'BOB_AUTH',
          'Never displayed — only whether it is set. Env-only, deliberately not editable here: writing a password typed into a browser into a plaintext file on a server that may be tunneled is a real security regression, not a convenience. Set BOB_AUTH and restart to change it.',
          readonlyField(srv.authSet ? 'set' : 'not set'), true));
        // Doc 04 (§ Config → Server) specs Port/Host as "mono fields, read-only display" —
        // no POST /api/config path for either. Rebinding a live listening socket's bind
        // host/port from a dashboard field is a write surface the spec never sanctioned,
        // so these render via the same readonlyField() helper the Auth row above uses,
        // never textFieldCtl()/serverRow() (which would wire them to postConfigValue()).
        body.appendChild(cfgRow('Port', 'PORT', 'Rebinding a live listening socket isn’t attempted — this reflects what the server is running with now.',
          readonlyField(String((srv.cfg && srv.cfg.PORT && srv.cfg.PORT.value != null) ? srv.cfg.PORT.value : 8790)), true));
        body.appendChild(cfgRow('Host', 'HOST', 'Same as Port — read-only.',
          readonlyField(String((srv.cfg && srv.cfg.HOST && srv.cfg.HOST.value) || '127.0.0.1')), true));
        var retentionText = h('p', { class: 'cr-help-note', text: 'Loading transcript retention…' });
        var retentionCopy = copyBtn(function () { return '"cleanupPeriodDays": ' + (retentionText.dataset.days || '30'); });
        retentionCopy.disabled = true;
        body.appendChild(cfgRow('Transcript retention', null, '', [retentionText, retentionCopy]));
        if (!retentionPromise) retentionPromise = fetch('/api/retention').then(function (r) {
          if (!r.ok) throw new Error('retention unavailable');
          return r.json();
        });
        retentionPromise.then(function (status) {
          retentionText.textContent = status.summary || 'Transcript retention unknown.';
          if (typeof status.days === 'number') {
            retentionText.dataset.days = String(status.days);
            retentionCopy.disabled = false;
          }
        }, function () { retentionText.textContent = 'Transcript retention unavailable.'; });
        var loginEl = claudeLoginBlock();
        if (loginEl) body.appendChild(loginEl);
        var augEl = auggieLoginBlock();
        if (augEl) body.appendChild(augEl);
        var orKeyEl = openrouterKeyBlock(function () {     // saving/clearing the key shows/hides the Models tab live
          fetchServerConfig(function (cfg) {          // rebuild only the nav: re-rendering Server would wipe the save's status
            if (!cfg) return;
            srv.cfg = cfg;
            var was = active;
            buildNav();
            if (active !== was) renderSection();
          });
        });
        if (orKeyEl) body.appendChild(orKeyEl);
        var updEl = updateBlock();
        if (updEl) body.appendChild(updEl);
        var svcEl = serviceBlock();
        if (svcEl) body.appendChild(svcEl);
      } else if (active === 'Tunnel') {
        // The switch + disclosure are the shared block, so Setup and Help mounts
        // exactly this control (and its decision-10 confirm) rather than a copy.
        var tunnelCtl = tunnelSwitchBlock({
          get: function () { return tunnel; },
          set: function (t) { tunnel = t; },
          onReveal: function (rev) { tunnelRevealed = rev; if (active === 'Tunnel') renderSection(); },
          onChange: function () { if (active === 'Tunnel') renderSection(); },
          poll: function () { pollTunnel(40); },
        });
        if (tunnelCtl) body.appendChild(tunnelCtl);

        // --- Read-only for remote visitors (server-decided; the server 403s writes, this
        // is only the switch). Locked on when BOB_TUNNEL_READONLY is set in the env.
        var roLocked = !!tunnel.readonly_env;
        var roStatusEl = h('span', { class: 'cr-cfg-status cr-readonly-status' });
        roStatusEl.textContent = roLocked ? 'Locked on by BOB_TUNNEL_READONLY' : (roError || '');
        var roToggle = toggleCtl(roLocked || !!tunnel.readonly, function (v) {
          if (v && !window.confirm('Visitors from outside this Mac — including this device if it is remote — will be view-only. Turn it off from the Mac itself.')) {
            roToggle.classList.remove('is-on'); roToggle.setAttribute('aria-checked', 'false');
            return;
          }
          postTunnelValue('TUNNEL_READONLY', v, function (ok, resp) {
            if (ok) { roError = null; tunnel.readonly = !!resp.value; if (resp.locked) tunnel.readonly_env = true; }
            else roError = (resp && resp.error) || 'request failed';
            if (active === 'Tunnel') renderSection();
          });
        });
        roToggle.setAttribute('aria-label', 'Read-only for remote visitors');
        if (roLocked) { roToggle.disabled = true; roToggle.classList.add('is-on'); roToggle.setAttribute('aria-checked', 'true'); }
        var roRow = cfgRow('Read-only for remote visitors', null,
          'Remote visitors (tunnel, Tailscale/LAN) can look but not change anything or open terminals. This Mac’s localhost is unaffected. Applies live.',
          [roToggle, roStatusEl]);
        roRow.setAttribute('data-help-anchor', 'blk:tunnel-start');
        roRow.setAttribute('data-help-label', 'Read-only for remote visitors');
        body.appendChild(roRow);

        // --- Tunnel URL: a live read-only address (+ Copy/Rotate) while the tunnel is up
        // or coming up; the old editable paste field (the manual `make tunnel` flow still
        // exists) when it's off.
        if (tunnel.on || tunnel.url) {
          var rotateUrlBtn = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Rotate URL' });
          rotateUrlBtn.disabled = !tunnel.url;
          rotateUrlBtn.addEventListener('click', function () {
            postTunnelCtl('rotate', function (ok, resp) {
              if (resp && ('on' in resp)) tunnel = resp;   // only a real status dict replaces state
              else tunnel.error = (resp && resp.error) || 'request failed';   // an error body must not wipe on/url
              renderSection();
              if (tunnel.on && !tunnel.url && !tunnel.error) pollTunnel(40);
            });
          });
          var urlCopyBtn = copyBtn(function () { return tunnel.url || ''; });
          if (!tunnel.url) urlCopyBtn.disabled = true;
          body.appendChild(cfgRow('Tunnel URL', null,
            'Public address for this dashboard while the tunnel is on — every "Rotate URL" mints a new one.',
            h('div', { class: 'cr-tunnel-cmdrow' }, [
              h('code', { class: 'cr-mono cr-tunnel-cmd' }, [tunnel.url || 'connecting…']),
              urlCopyBtn,
              rotateUrlBtn,
            ])));
        } else {
          body.appendChild(cfgRow('Tunnel URL', null,
            'Not discoverable from here — a Cloudflare quick tunnel (`make tunnel`) mints a new address every run. Paste the one it printed.',
            (function () {
              var status = statusBadge();
              var ctl = textFieldCtl(tunnel.url || '', function (v) {
                postTunnelValue('TUNNEL_URL', v, function (ok, resp) {
                  if (ok) { tunnel.url = resp.value; if (tunnelRevealed) tunnelRevealed = null; showStatus(status, true); renderSection(); }
                  else { showStatus(status, false, (resp && resp.error) || 'request failed'); renderSection(); }
                });
              }, { type: 'text' });
              ctl.classList.add('cr-cfg-textfield-wide');
              return [ctl, status];
            })()));
        }

        var shown = !!tunnelRevealed;
        function maskedRow(label, key, sub, anchor) {
          var setFlag = key === 'user' ? tunnel.user_set : tunnel.pass_set;
          var row;
          if (!shown) {
            row = cfgRow(label, null, sub, readonlyField(setFlag ? '••••••••' : 'not set'), true);
          } else {
          var status = statusBadge();
          var ctl = textFieldCtl(tunnelRevealed[key] || '', function (v) {
            postTunnelValue(key === 'user' ? 'TUNNEL_USER' : 'TUNNEL_PASS', v, function (ok, resp) {
              if (ok) {
                tunnelRevealed[key] = v;
                if (key === 'user') tunnel.user_set = !!v; else tunnel.pass_set = !!v;
                // the restart command / share URL below embed this value -- keep them
                // in sync with what was just saved, not the pre-edit reveal snapshot.
                tunnelRevealed.restart_cmd = (resp && resp.restart_cmd) || tunnelRevealed.restart_cmd;
                // Credentials now apply LIVE to tunnel traffic (no restart needed for
                // that) -- the stale "restart required to apply" message this used to
                // show would directly contradict the sub-text below.
                showStatus(status, true);
                renderSection();
              } else {
                showStatus(status, false, (resp && resp.error) || 'request failed');
              }
            });
          }, { type: 'text' });
          row = cfgRow(label, null, sub, [ctl, status], true);
          }
          if (anchor) {
            row.setAttribute('data-help-anchor', anchor);
            row.setAttribute('data-help-label', 'Tunnel ' + label.toLowerCase());
          }
          return row;
        }
        body.appendChild(maskedRow('Username', 'user', 'Applies live to traffic arriving through the tunnel — no restart.', 'blk:tunnel-cred'));
        body.appendChild(maskedRow('Password', 'pass', 'Applies live to traffic arriving through the tunnel — no restart.'));

        var showBtn = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: shown ? 'Hide' : 'Show' });
        showBtn.addEventListener('click', function () {
          if (tunnelRevealed) { tunnelRevealed = null; renderSection(); return; }
          fetchTunnelReveal(function (rev) {
            if (!rev) return;
            tunnelRevealed = rev;
            renderSection();
          });
        });
        var rotateCredsBtn = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Rotate credentials' });
        rotateCredsBtn.addEventListener('click', function () {
          postTunnelCtl('rotate_creds', function (ok, resp) {
            if (resp && ('on' in resp)) tunnel = resp;   // only a real status dict replaces state
            else tunnel.error = (resp && resp.error) || 'request failed';   // an error body must not wipe on/url
            // Simplest path to fresh values everywhere they're shown: re-fetch the
            // reveal (same route "Show" already uses) rather than hand-assembling the
            // four fields from two different responses.
            fetchTunnelReveal(function (rev) {
              if (rev) tunnelRevealed = rev;
              tunnelJustRotated = true;
              renderSection();
            });
          });
        });
        body.appendChild(h('div', { class: 'cr-tunnel-showrow' }, [rotateCredsBtn, showBtn]));
        if (tunnelJustRotated) {
          body.appendChild(h('p', { class: 'cr-help-note' }, ['Rotated — old logins are signed out.']));
          tunnelJustRotated = false; // one-shot: shown for this render only
        }

        // Both blocks below embed the raw credential (the restart command needs it to be
        // useful; the share URL IS it, in userinfo form) -- gated behind the SAME reveal
        // action as the fields above, never computed or shown before "Show" is clicked.
        if (tunnelRevealed) {
          body.appendChild(h('div', { class: 'cr-tunnel-block' }, [
            h('div', { class: 'cr-tunnel-block-label' }, ['Restart command — required for a new username/password to take effect']),
            h('div', { class: 'cr-tunnel-cmdrow' }, [
              h('code', { class: 'cr-mono cr-tunnel-cmd' }, [tunnelRevealed.restart_cmd || '']),
              copyBtn(function () { return tunnelRevealed.restart_cmd || ''; }),
            ]),
            h('div', { class: 'cr-tunnel-block-note' }, [
              'Started the server directly instead of via ', h('code', {}, ['make tunnel']), '? The equivalent is ',
              h('code', {}, ['BOB_AUTH="user:pass" python3 -m bob']), '.',
            ]),
          ]));
          body.appendChild(h('div', { class: 'cr-tunnel-block' }, [
            h('div', { class: 'cr-tunnel-block-label' }, ['Share URL — for your own notes; the credential rides in the URL’s user:pass@host form, never a query string']),
            h('div', { class: 'cr-tunnel-cmdrow' }, [
              h('code', { class: 'cr-mono cr-tunnel-cmd' }, [tunnelRevealed.share_url || '(set a Tunnel URL above first)']),
              copyBtn(function () { return tunnelRevealed.share_url || ''; }),
            ]),
          ]));
        }
      } else if (active === 'Data files') {
        var df = srv.dataFiles || {};
        ['flags', 'titles', 'pins', 'notes'].forEach(function (k) {
          body.appendChild(cfgRow(k[0].toUpperCase() + k.slice(1), null, 'Read live — edits outside the app are picked up on the next poll.',
            readonlyField(df[k] || (k + '.json'))));
        });
        var leWrap = h('div', { class: 'cr-cfg-row' });
        leWrap.appendChild(h('div', { class: 'cr-cfg-row-label' }, [
          h('div', { class: 'cr-cfg-row-name' }, ['Link errors']),
          h('div', { class: 'cr-cfg-row-sub' }, ['Failed deep links recorded by this server (code, where, count, last seen). Local only.']),
        ]));
        var leCtl = h('div', { class: 'cr-cfg-row-control' });
        if (!linkErrors.loaded) {
          linkErrors.loaded = true;
          leCtl.appendChild(h('div', { class: 'cr-help-note', text: 'Loading…' }));
          crCall('/api/deeplink-errors').then(function (r) {
            linkErrors.denied = !r.ok;
            linkErrors.rows = (r.ok && r.body && r.body.errors) || [];
            if (active === 'Data files') renderSection();
          });
        } else if (linkErrors.denied) {
          leCtl.appendChild(h('div', { class: 'cr-help-note', text: 'Not available from this page (local callers only).' }));
        } else if (!linkErrors.rows.length) {
          leCtl.appendChild(h('div', { class: 'cr-help-note', text: 'No link errors recorded.' }));
        } else {
          var leList = h('div', { class: 'cr-flag-list' });
          linkErrors.rows.forEach(function (row) {
            var when = row.last ? new Date(row.last * 1000).toLocaleString() : '';
            leList.appendChild(h('div', { class: 'cr-flag-row' }, [
              h('span', { class: 'cr-mono', text: row.code || '' }),
              h('span', { text: ' ' + [row.kind, row.view, row.resolver].filter(Boolean).join(' · ') }),
              h('span', { class: 'cr-help-note', text: ' ×' + (row.count || 1) + (when ? ' · ' + when : '') }),
            ]));
          });
          leCtl.appendChild(leList);
          leCtl.appendChild(crBtn('Clear', function () {
            crCall('/api/deeplink-errors/clear', 'POST', {}).then(function (r) {
              if (!r.ok) {
                linkErrors.clearError = 'Could not clear link errors (' +
                  ((r.body && r.body.error) || ('HTTP ' + r.status)) + ').';
                renderSection();
                return;
              }
              linkErrors.clearError = '';
              linkErrors.rows = [];
              renderSection();
            });
          }));
        }
        if (linkErrors.clearError) {
          leCtl.appendChild(h('div', { class: 'cr-help-note', role: 'alert', text: linkErrors.clearError }));
        }
        leWrap.appendChild(leCtl);
        body.appendChild(leWrap);
      }
      // A requested section the server hides (Models without a key) is a stale
      // section, not a silent fallback: say so and move the URL to Interface.
      if (hiddenSection) {
        hiddenSection = null;
        active = 'Interface';
        syncActiveRoute();
        if (window.UI && UI.route) {
          if (typeof UI.route.mountError === 'function') {
            UI.route.mountError(body, 'DL-SECTION', {
              label: 'Config', route: { name: 'config', section: 'Interface' }
            });
          }
          if (typeof UI.route.report === 'function') {
            UI.route.report('DL-SECTION', 'section', { view: 'config', resolver: 'section' });
          }
        }
      }
      // A section re-render replaces the anchored node; re-apply the ring.
      if (showMeState && showMeState.anchor) applyShowMe();
    }
    // Server-owned flag only (GET /api/config OPENROUTER_ENABLED): never re-derived from the key status here.
    function orEnabled() { return !!(srv.cfg && srv.cfg.OPENROUTER_ENABLED === true); }
    function sectionRoute() {
      return { name: 'config', section: active };
    }
    // The URL and the open layer follow the visible section. Replace, not push:
    // switching tabs is one dialog, not a stack of history entries.
    function syncActiveRoute() {
      var route = sectionRoute();
      var top = typeof topEntry === 'function' ? topEntry() : null;
      if (top && top.name === 'config') {
        top.route = route;
        top.parent = top.parent || { name: 'board' };
        if (top.layer) top.layer.route = route;
      }
      if (!(window.UI && UI.route && typeof UI.route.sync === 'function')) return;
      var token = top && top.layer && top.layer._dlk;
      // During a router dispatch sync is suppressed; defer the URL correction
      // so a hidden/stale section still lands on its real path.
      if (typeof UI.route.isRouting === 'function' && UI.route.isRouting()) {
        setTimeout(function () { UI.route.sync(route, { replace: true, layerId: token }); }, 0);
      } else {
        UI.route.sync(route, { replace: true, layerId: token });
      }
    }
    function buildNav() {
      nav.innerHTML = '';
      var visible = sections.filter(function (s) { return s !== 'Models' || orEnabled(); });
      if (wantModels && orEnabled()) { active = 'Models'; wantModels = false; }
      if (visible.indexOf(active) < 0) {
        // Models is hidden until GET /api/config answers. On the first render
        // that answer is not here yet, so keep the requested section and let
        // refreshFromServer() decide; only a loaded config can make it stale.
        if (active === 'Models' && !srv.cfg) {
          // leave active as requested
        } else {
          hiddenSection = active;
          active = 'Interface';
        }
      }
      visible.forEach(function (s) {
        var btn = h('button', { class: 'cr-cfg-nav-btn' + (s === active ? ' is-active' : ''), type: 'button', text: s });
        btn.addEventListener('click', function () {
          active = s;
          syncActiveRoute();
          renderSection();
        });
        nav.appendChild(btn);
      });
    }
    buildNav();
    renderSection();

    // The live read: merges GET /api/config's per-key {value, overridden, restart} onto
    // `srv.cfg` and re-renders whichever section is showing once it lands. A failed fetch
    // (offline, a 401 race) leaves `srv.cfg` unset -- serverRow's controls then render with
    // `value` undefined, which every ctlFn above already treats as "use the built-in
    // default", same honest degrade this dialog already used before this feature existed.
    function refreshFromServer() {
      fetchServerConfig(function (cfg) {
        if (!cfg) return;
        srv.cfg = cfg;
        srv.authSet = !!cfg.AUTH_SET;
        buildNav();
        renderSection();
      });
    }
    refreshFromServer();
    // Tunnel section's own live read -- see fetchTunnelPublic's comment for why this is
    // the masked snapshot only, never the raw credential.
    fetchTunnelPublic(function (t) {
      if (!t) return;
      tunnel = t;
      if (active === 'Tunnel') renderSection();
    });

    var main = h('div', { class: 'cr-cfg-main' }, [nav, body]);
    chrome.body.appendChild(main);
    chrome.body.appendChild(h('div', { class: 'cr-cfg-footer' }, [
      // Rows without an env-var chip are plain browser preferences — saved to this browser
      // the moment you change them. Rows WITH an env-var chip are now REAL server settings
      // (config.json > env var > built-in default — see config.py): a change here saves
      // immediately and, for everything except Port/Host, applies live, no restart. Auth
      // stays the one exception — env-only, never writable from here (see its own row).
      h('p', { class: 'cr-cfg-footer-note' }, [
        'Rows without an env-var chip are plain browser preferences — saved to this browser the moment you change them. Rows with an env-var chip are real server settings: saving writes ',
        h('code', {}, ['config.json']),
        ' and applies immediately — except Port and Host, which only take effect on the next ',
        h('code', {}, ['make serve']),
        '. The Server tab’s Auth row stays env-only and is never writable from here — the Tunnel tab is the one deliberate exception: its username/password apply live to traffic arriving through the tunnel — no restart (see its own disclosure line).',
      ]),
      h('div', { class: 'cr-cfg-actions' }, [
        h('button', {
          // "Reset to defaults" clears only the browser preferences it always has (there is
          // no bulk-clear route for server keys — each is reset individually via its own
          // control if you dial it back to the built-in value shown when unoverridden).
          class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Reset to defaults', onclick: function () {
            Object.keys(CFG_PREF_KEYS).forEach(function (k) { var key = CFG_PREF_KEYS[k]; if (key) { try { localStorage.removeItem(key); } catch (e) {} } });
            renderSection();
          },
        }),
        h('button', { class: 'cr-btn cr-btn-solid', type: 'button', text: 'Apply', onclick: close }),
      ]),
    ]));
    // `payload.show` is the opt-in Show me request from `#config/<Section>?show=…`.
    // Nothing is highlighted without it.
    if (payload && payload.show) showMe(String(payload.show));
    function openCatalogRoute() {
      var d = mdlData || {};
      var ctx = {
        catalog: d.catalog || [], roles: d.roles || [],
        roleDefaults: (d.defaults && d.defaults.roles) || {},
        modelsText: function () { var m = srv.cfg && srv.cfg.MIX_MODELS; return m ? (m.value || '') : null; },
        setModels: function (t, cb) {
          postConfigValue('MIX_MODELS', t, function (ok, resp) {
            if (ok && srv.cfg && srv.cfg.MIX_MODELS) srv.cfg.MIX_MODELS.value = resp.value;
            cb(ok, resp);
          });
        },
        setRole: function (role, id, cb) { setCatalogRole(d, this, role, id, cb); },
        repaint: function () { mdlCatRefresh = true; if (active === 'Models') renderSection(); },
      };
      open('model-catalog', { d: d, ctx: ctx,
        route: { name: 'config.catalog' }, parent: { name: 'config', section: 'Models' },
        routePush: false });
    }
    if (payload && payload.openCatalog) {
      // Deep link /config/Models/catalog: Config is the parent, so open the
      // catalog after Config itself is on the modal stack.
      setTimeout(function () {
        if (!topEntry() || topEntry().name !== 'config') return;
        if (!mdlData && window.ExtModels && typeof window.ExtModels.load === 'function') {
          window.ExtModels.load(function (r) { mdlData = r || {}; openCatalogRoute(); }, true, false);
        } else {
          openCatalogRoute();
        }
      }, 0);
    }
    return {
      backdrop: chrome.backdrop,
      panel: chrome.panel,
      // Esc first leaves Show me, then a second Esc closes the dialog.
      onEscape: function () {
        if (showMeState && showMeState.anchor) { dismissShowMe(); return true; }
        return false;
      },
      onClose: function () { dismissShowMe(); },
      // A config write in another tab (or the same tab's Help) refreshes this
      // dialog's live values without closing it. A repeated #config/... route
      // also reuses the open dialog: change section and re-run Show me.
      update: function (p) {
        if (!p) return;
        if (p.configChanged) refreshFromServer();
        if (p.section) {
          active = p.section;
          wantModels = active === 'Models';
          buildNav();
          syncActiveRoute();
          renderSection();
        }
        if (p.show) showMe(String(p.show));
        else if (p.section) dismissShowMe();
      }
    };
  }

  // ---------------------------------------------------------------------------
  // File-diff / command-output / narration-text pop-out (one component, three modes)
  // ---------------------------------------------------------------------------

  function diffLineRow(line) {
    var cls = 'cr-diffline';
    var prefix = ' ';
    if (line.type === 'add') { cls += ' is-add'; prefix = '+'; }
    else if (line.type === 'del') { cls += ' is-del'; prefix = '−'; }
    return h('div', { class: cls }, [
      h('span', { class: 'cr-diffline-no' }, [line.no != null ? String(line.no) : '']),
      h('span', { class: 'cr-diffline-prefix' }, [prefix]),
      h('span', { class: 'cr-diffline-text' }, [line.text || '']),
    ]);
  }

  // The recorded diff is one edit's snippet; anchor its after-text in the real file
  // (fetched by ext_cr_boot.js's drill handler) so the pop-out can reveal the true
  // surrounding lines GitHub-style, exactly like classic renderOpDiff. Pure (no DOM)
  // so tests can run it in Node: keep braces out of string and regex literals here,
  // because the tests brace-match this function out of the assembled page.
  function diffPopoutRows(payload, st) {
    var fileLines = payload.fileText != null ? String(payload.fileText).split('\n') : [];
    var after = _afterLines({ diff: payload.diff || '' });
    var at = _anchorIdx(after, fileLines);
    if (at < 0) return { anchored: false, rows: payload.lines || [] };
    var w = _ctxWindow(at, after.length, fileLines.length, st);
    var rows = [];
    if (w.upStart > 0) rows.push({ bar: 'up', n: w.upStart, hd: _hunkHeader(payload.diff || '', w) });
    for (var i = w.upStart; i < at; i++) rows.push({ type: null, no: i + 1, text: fileLines[i] });
    // Number context/add rows from the trimmed after-lines, not a free counter
    // over payload.lines: parseDiffOpLines keeps the trailing "" a \n-terminated
    // diff produces, while _afterLines strips it, so a raw counter runs one row
    // past after.length (phantom blank row + duplicate number on the next line).
    var ai = 0;
    (payload.lines || []).forEach(function (l) {
      if (l.type === 'del') { rows.push({ type: 'del', no: null, text: l.text }); return; }
      if (ai >= after.length) return;
      rows.push({ type: l.type, no: at + ai + 1, text: l.text });
      ai += 1;
    });
    for (var j = w.end; j < w.downEnd; j++) rows.push({ type: null, no: j + 1, text: fileLines[j] });
    if (w.downEnd < fileLines.length) rows.push({ bar: 'down', n: fileLines.length - w.downEnd });
    return { anchored: true, total: fileLines.length, rows: rows };
  }

  function renderDiffPopout(payload) {
    payload = payload || {};
    var mode = payload.mode || 'diff'; // 'diff' | 'output' | 'text'
    var title = mode === 'diff' ? (payload.path || 'diff') : mode === 'output' ? (payload.title || 'output') : (payload.title || 'narration');
    var chrome = buildChrome('diff', title, null, payload.contextStr || '', true);
    chrome.panel.classList.add('cr-dialog-popout');

    var toolbar = h('div', { class: 'cr-popout-toolbar' });
    if (mode === 'diff') {
      var base = (payload.path || '').split('/');
      toolbar.appendChild(h('span', { class: 'cr-popout-path cr-mono' }, [
        base.slice(0, -1).join('/') + (base.length > 1 ? '/' : ''), h('strong', {}, [base[base.length - 1] || '']),
      ]));
      toolbar.appendChild(h('span', { class: 'cr-popout-stat cr-mono cr-plus' }, ['+' + (payload.additions || 0)]));
      toolbar.appendChild(h('span', { class: 'cr-popout-stat cr-mono cr-minus' }, ['−' + (payload.deletions || 0)]));
    }
    var viewMode = 'diff'; // vs 'rendered'
    var st = { up: 0, down: 0 };   // context-expansion state for this pop-out
    var body = h('div', { class: 'cr-popout-body cr-mono' });
    function paintBody() {
      body.innerHTML = '';
      if (mode === 'diff' && viewMode === 'diff') {
        var model = diffPopoutRows(payload, st);
        model.rows.forEach(function (r) {
          if (r.bar) {
            var tmp = document.createElement('div');
            tmp.innerHTML = diffExpBarHTML(r.bar, r.n, r.hd || '');
            var bar = tmp.firstElementChild;
            bar.onclick = function () { st[r.bar] += 20; paintBody(); };
            bar.onkeydown = function (e) {
              if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); bar.onclick(); }
            };
            body.appendChild(bar);
            return;
          }
          body.appendChild(diffLineRow(r));
        });
      } else if (mode === 'diff' && viewMode === 'rendered') {
        // "Rendered" needs to be faithful for a .md file's diff — full document markup
        // (headings/lists/tables/fences), not just inline spans — so this calls app.js's
        // OWN block-level renderer, `mdBlock` (global — app.js is concatenated ahead of
        // every ext_cr_*.js file into one <script> tag by page.py's build_page(), the
        // same reachable-global pattern ext_cr_detail.js's mdHtml() already relies on).
        // This used to fall back to this module's own local markdown-lite fork (since
        // deleted) that silently dropped italics/links/headings/lists/tables/fences —
        // same text, worse rendering, purely because of which dialog showed it.
        // The whole current file is the document; when it can't be read (tunnel 403),
        // fall back to the edit's after-text, then to the raw snippet lines — the same
        // order classic renderMdView uses (curDiffText, then reconstructAfter).
        var rendered;
        if (typeof payload.fileText === 'string' && payload.fileText) {
          rendered = mdBlock(payload.fileText, false, true);
        } else {
          var afterText = reconstructAfter([{ diff: payload.diff || '' }]);
          rendered = afterText
            ? mdBlock(afterText, false, true)
            : mdBlock((payload.lines || []).map(function (l) { return l.text; }).join('\n'), false, true);
        }
        var pre = h('div', { class: 'cr-rendered-md' });
        pre.innerHTML = rendered;
        body.appendChild(pre);
      } else if (mode === 'output') {
        var pre2 = h('pre', { class: 'cr-outputtext' }, [payload.text || '']);
        body.appendChild(pre2);
      } else {
        // 'text' mode is the narration/prompt full-text pop-out (capability 27/34) —
        // the same document-shaped, potentially multi-paragraph content app.js's own
        // openText() renders with mdBlock() (app.js ~1690). Same renderer, same reason.
        var textWrap = h('div', { class: 'cr-rendered-md' });
        textWrap.innerHTML = mdBlock(payload.text || '');
        body.appendChild(textWrap);
      }
    }
    if (mode === 'diff') {
      toolbar.appendChild(segmented([['diff', 'Diff'], ['rendered', 'Rendered']], viewMode, function (v) { viewMode = v; paintBody(); }));
    }
    if (mode === 'diff') {
      // Expansion needs the edit anchored in the current file; when it isn't (no file,
      // or the after-text is ambiguous) the bars never appear and this stays disabled.
      var canExpand = diffPopoutRows(payload, st).anchored;
      var allExpanded = false;
      var expandBtn = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Expand all', onclick: function () {
        var model = diffPopoutRows(payload, st);
        if (!model.anchored) return;
        if (allExpanded) { st.up = 0; st.down = 0; allExpanded = false; expandBtn.textContent = 'Expand all'; }
        else { st.up = model.total; st.down = model.total; allExpanded = true; expandBtn.textContent = 'Collapse'; }
        paintBody();
      } });
      if (!canExpand) {
        expandBtn.disabled = true;
        expandBtn.title = 'the edit could not be located in the current file';
      }
      toolbar.appendChild(expandBtn);
    }
    toolbar.appendChild(h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'New tab', onclick: function () {
      if (payload.onNewTab) { payload.onNewTab(); return; }
      // Copy whatever is on screen — rendered markdown in Rendered mode, the expanded
      // diff in Diff mode — with the page's own styles (popOutEl re-creates the CR
      // scope wrapper so the .cr rules still apply in the new tab).
      popOutEl(title, body);
    } }));
    if (payload.index != null && payload.total != null) {
      toolbar.appendChild(h('span', { class: 'cr-popout-nav cr-mono' }, [
        h('button', { class: 'cr-navbtn', type: 'button', 'aria-label': 'Previous', onclick: function () { if (payload.onPrev) payload.onPrev(); } }, [icon('chevron', 'cr-rot-180')]),
        '‹ ' + payload.index + ' of ' + payload.total + ' ›',
        h('button', { class: 'cr-navbtn', type: 'button', 'aria-label': 'Next', onclick: function () { if (payload.onNext) payload.onNext(); } }, [icon('chevron')]),
      ]));
    }
    chrome.body.appendChild(toolbar);
    chrome.body.appendChild(body);
    paintBody();
    return { backdrop: chrome.backdrop, panel: chrome.panel };
  }

  // ---------------------------------------------------------------------------
  // Live "Run a command" output pop-out (doc 04 capability #54 — "Command runner
  // + constraint stated", Evidence column). Was toast-only: the panel started a
  // job over POST /api/term/run and reported "Running: <cmd>" / "<cmd> — done"
  // via ctx.emit('notify', ...) with no way to see what the command actually
  // printed. This is the missing output pane, sharing the SAME pop-out chrome
  // and .cr-popout-body/.cr-outputtext styling as the file-diff/command-output
  // pop-out above (doc 04: "The same pop-out serves command output and full
  // narration text; only the toolbar differs") rather than a new modal shape.
  //
  // NO NEW ENDPOINT, NO NEW STREAM. This attaches its OWN EventSource straight
  // to the EXISTING GET /api/term/stream?job=<id> route (bob/term_run.py)
  // that a run already opens — term_run.py's stream() explicitly supports
  // multiple simultaneous viewers of one job (job.viewers is a refcount; the
  // child is killed only once the LAST viewer disconnects, so a second reader
  // here cannot end the job early for anyone else watching, and starts no
  // second child process). This is a second VIEWER of one stream, not a second
  // stream, and not a per-panel poll — the SSE connection itself pushes.
  //
  // payload: {sessionId, cmd, cwd, jobId} — jobId is the id POST /api/term/run
  // already returned to whoever started the job.
  //
  // REQUIRED ADDITION (outside this file's ownership for this pass — cr_boot.js
  // is not in this task's file list): cr_boot.js's own `on('cr:run-command', …)`
  // handler (the sole caller of POST /api/term/run) needs ONE new line, right
  // after it sets `currentJob = res.j.job;`:
  //   ctx.dialog('run-output', { sessionId: sid, cmd: argv, jobId: res.j.job });
  // Nothing else there needs to change — this dialog reads the job's output and
  // its `end` event (rc/truncated) directly off its own stream connection, so
  // cr_boot.js's existing toast-only notify()s can stay exactly as they are (a
  // toast AND a pane are not mutually exclusive). Verified by hand: opening this
  // dialog directly with a real job id (started via a raw POST /api/term/run)
  // renders the live output; see the module report for the exact command run.
  function renderRunOutput(payload) {
    payload = payload || {};
    var cmd = payload.cmd || '';
    var jobId = payload.jobId || null;
    var chrome = buildChrome('run-output', cmd || 'command', null, payload.cwd || '', true);
    chrome.panel.classList.add('cr-dialog-popout');

    var stateEl = h('span', { class: 'cr-runstate cr-mono' }, ['starting…']);
    var killBtn = h('button', { class: 'cr-btn cr-btn-quiet cr-btn-danger', type: 'button' },
      [icon('stop'), ' Kill']);
    var toolbar = h('div', { class: 'cr-popout-toolbar' }, [
      h('span', { class: 'cr-popout-path cr-mono' }, [cmd]),
      stateEl,
      killBtn,
      h('button', {
        class: 'cr-btn cr-btn-quiet', type: 'button', text: 'New tab',
        onclick: function () {
          var w = window.open('', '_blank');
          if (w) {
            w.document.title = cmd || 'command output';
            w.document.body.style.cssText = 'font-family:monospace;white-space:pre-wrap;padding:16px';
            w.document.body.textContent = buf;
          }
        },
      }),
    ]);

    // The pane scrolls INSIDE .cr-popout-body (max-height:60vh; overflow:auto,
    // already defined for the diff/output pop-out above) — never the page body.
    var pre = h('pre', { class: 'cr-outputtext cr-popout-body' });
    var empty = h('div', { class: 'cr-runoutput-empty' }, ['No output yet.']);

    var buf = '';
    var es = null;
    var ended = false;
    // "Preserve scroll position sensibly across updates": stick to the bottom
    // only while the viewer was already at (or near) the bottom; a reader who
    // has scrolled up to read earlier output is left alone by later writes.
    var stickBottom = true;
    pre.addEventListener('scroll', function () {
      stickBottom = (pre.scrollHeight - pre.scrollTop - pre.clientHeight) < 24;
    });

    function setState(text, cls) {
      stateEl.textContent = text;               // textContent only — never HTML
      stateEl.className = 'cr-runstate cr-mono' + (cls ? ' ' + cls : '');
    }
    function paint() {
      empty.hidden = !!buf;
      pre.hidden = !buf;
      if (buf) {
        pre.textContent = buf;                   // textContent — output is untrusted text
        if (stickBottom) pre.scrollTop = pre.scrollHeight;
      }
    }

    function attach(jid) {
      if (es) { try { es.close(); } catch (e) {} es = null; }
      ended = false;
      killBtn.disabled = !jid;
      if (!jid) { setState('failed to start', 'is-fail'); return; }
      setState('running', 'is-run');
      es = new EventSource('/api/term/stream?job=' + encodeURIComponent(jid));
      es.onmessage = function (ev) {
        try {
          var d = JSON.parse(ev.data);
          if (d && typeof d.b === 'string') { buf += stripAnsi(d.b); paint(); }
        } catch (e) {}
      };
      es.addEventListener('end', function (ev) {
        var d = {};
        try { d = JSON.parse(ev.data); } catch (e) {}
        ended = true;
        if (es) { try { es.close(); } catch (e) {} es = null; }
        if (d.truncated) buf += '\n… output truncated';
        var rc = d.rc;
        if (rc === 0) setState('finished — exit 0', 'is-ok');
        else if (typeof rc === 'number') setState('finished — exit ' + rc, 'is-fail');
        else setState('failed', 'is-fail');
        killBtn.disabled = true;
        paint();
      });
      es.onerror = function () {
        if (ended) return;
        setState('connection lost', 'is-fail');
        // A deep-linked job that no longer exists (reaped, or the server
        // restarted) answers 404 and the EventSource closes without one byte.
        // Show the registered code in the dialog, keep the URL, report once.
        if (!buf && es && es.readyState === 2 && payload.route &&
            window.UI && UI.route && typeof UI.route.errorState === 'function') {
          chrome.body.innerHTML = '';
          chrome.body.appendChild(UI.route.errorState('DL-ENDED', {
            label: 'this session',
            route: { name: 'session', sid: payload.sessionId || '' }
          }));
          if (typeof UI.route.report === 'function') {
            UI.route.report('DL-ENDED', 'run', {
              sid: payload.sessionId || '', view: 'session.dialog', resolver: 'run'
            });
          }
        }
      };
    }
    killBtn.addEventListener('click', function () {
      if (!jobId || killBtn.disabled) return;
      fetch('/api/term/kill', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job: jobId }),
      }).catch(function () {});
    });

    paint();
    attach(jobId);
    chrome.body.appendChild(toolbar);
    chrome.body.appendChild(empty);
    chrome.body.appendChild(pre);

    // No per-dialog destroy hook exists in this module's own close()/_stack
    // (see that function above — it only removes the wrap element), so this
    // watches THIS module's own `_layer` (same closure, not a new mechanism)
    // for the panel's removal to stop the EventSource instead of leaking it.
    // Closing the dialog only detaches this VIEWER — same "detach, don't kill"
    // rule doc 05 states for the terminal — it does not touch the job itself.
    var mo = new MutationObserver(function () {
      if (!document.body.contains(chrome.panel)) {
        if (es) { try { es.close(); } catch (e) {} es = null; }
        mo.disconnect();
      }
    });
    if (_layer) mo.observe(_layer, { childList: true });

    return {
      backdrop: chrome.backdrop, panel: chrome.panel,
      // Re-opening with a fresh jobId (another "run" click while this pop-out
      // is already the topmost dialog) attaches to the new job instead of
      // stacking a second copy — same convention open()'s own dedupe uses.
      update: function (next) {
        next = next || {};
        if (next.cmd) { cmd = next.cmd; toolbar.querySelector('.cr-popout-path').textContent = cmd; }
        if (next.jobId && next.jobId !== jobId) { jobId = next.jobId; buf = ''; paint(); attach(jobId); }
      },
    };
  }

  // ---------------------------------------------------------------------------
  // Narration pop-out with a rendered diagram
  // ---------------------------------------------------------------------------

  // payload: {time, nodes:[{label, active}], edges:[[fromIdx,toIdx]], family, onPrev, onNext, onLatest}
  function renderNarrationDiagram(payload) {
    payload = payload || {};
    var chrome = buildChrome('narration-diagram', (payload.time || '') + ' · narration', null, '', true);
    chrome.panel.classList.add('cr-dialog-popout');
    var toolbar = h('div', { class: 'cr-popout-toolbar' }, [
      h('button', { class: 'cr-navbtn', type: 'button', 'aria-label': 'Previous', onclick: function () { if (payload.onPrev) payload.onPrev(); } }, [icon('chevron', 'cr-rot-180')]),
      h('button', { class: 'cr-navbtn', type: 'button', 'aria-label': 'Next', onclick: function () { if (payload.onNext) payload.onNext(); } }, [icon('chevron')]),
      h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Jump to latest', onclick: function () { if (payload.onLatest) payload.onLatest(); } }),
    ]);
    var card = h('div', { class: 'cr-diagram-card' });
    var nodes = Array.isArray(payload.nodes) ? payload.nodes : [];
    // Fix 4: a missing/short `nodes` array degrades to an honest empty state instead of
    // an empty (and confusing-looking) diagram card — nothing here can throw either way,
    // since a node missing `.label` already renders as a blank pill (h()'s child-append
    // skips a null/undefined child), but zero nodes deserves a real message.
    if (!nodes.length) {
      card.appendChild(emptyState({ title: 'No narration steps to diagram', body: 'This entry has nothing to draw yet.' }));
    } else {
      var row = h('div', { class: 'cr-diagram-row' });
      nodes.forEach(function (n) {
        n = n || {};
        row.appendChild(h('span', { class: 'cr-diagram-pill' + (n.active ? ' is-active' : '') }, [n.label || '']));
      });
      card.appendChild(row);
    }
    var caption = h('div', { class: 'cr-diagram-caption' }, [
      (payload.family || 'stateDiagram-v2') + ' · drawn locally in plain SVG, no mermaid.js',
    ]);
    chrome.body.appendChild(toolbar);
    chrome.body.appendChild(card);
    chrome.body.appendChild(h('div', { class: 'cr-divider' }));
    chrome.body.appendChild(caption);
    return { backdrop: chrome.backdrop, panel: chrome.panel };
  }

  // ---------------------------------------------------------------------------
  // Cross-session flag list
  // ---------------------------------------------------------------------------

  // payload: {flags:[{id, session, sessionTitle, text, resolved}], onOpen, onResolve, onReopen, onDelete}
  function renderFlagsList(payload) {
    payload = payload || {};
    var chrome = buildChrome('flags', 'Flags', 'flag', (payload.flags || []).length + ' total', false, 'tn-emo-f');
    var list = h('div', { class: 'cr-flag-list' });
    function paint() {
      list.innerHTML = '';
      var flags = payload.flags || [];
      if (!flags.length) { list.appendChild(emptyState({ title: 'No flags raised', body: 'Flag anything from a session’s header to see it here.' })); return; }
      flags.forEach(function (f) {
        var row = h('div', { class: 'cr-flag-row' + (f.resolved ? ' is-resolved' : '') }, [
          h('button', { class: 'cr-flag-session', type: 'button', onclick: function () { if (payload.onOpen) payload.onOpen(f); } }, [f.sessionTitle || f.session]),
          h('div', { class: 'cr-flag-text' }, [f.text]),
          h('div', { class: 'cr-flag-actions' }, [
            f.resolved
              ? h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Reopen', onclick: function () { if (payload.onReopen) payload.onReopen(f); paint(); } })
              : h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Resolve', onclick: function () { if (payload.onResolve) payload.onResolve(f); paint(); } }),
            h('button', { class: 'cr-btn cr-btn-quiet cr-btn-danger', type: 'button', text: 'Delete', onclick: function () { if (payload.onDelete) payload.onDelete(f); paint(); } }),
          ]),
        ]);
        list.appendChild(row);
      });
    }
    paint();
    chrome.body.appendChild(list);
    // wantsPoll: true — this is the one dialog that legitimately consumes the
    // {kind:'poll', flags, sessions, now} broadcast ext_cr_boot.js's SIDE_EXT hook
    // sends on every poll tick (see CR.dialogs.update()'s own comment for why the
    // opt-in lives here instead of every OTHER dialog needing to guard itself).
    return { backdrop: chrome.backdrop, panel: chrome.panel, wantsPoll: true, update: function (state) { if (state && state.flags) { payload.flags = state.flags; paint(); } } };
  }

  // ---------------------------------------------------------------------------
  // Manage terminals / terminals-at-the-cap (doc 04's "Terminals at the cap" spec)
  //
  // Ground truth: cr_term.js's real "☰ Manage terminals" button and its cap-hit
  // path both call `ctx.dialog("manage-terminals", {...})` — NOT the "terminals-
  // cap" name this file originally guessed from the doc's section title alone.
  // It calls with the RAW `/api/term/list` shape ({tty, cmd, cwd, started,
  // session, mode} per row, config.py/term_vt.py), not the {title, project, age}
  // shape this file assumed — so title/project/age are derived here instead.
  // It's also opened multiple times in a row (loading -> data, or -> error) for
  // the SAME name, which open()'s same-name update path (above) now folds into
  // one dialog rather than stacking duplicates.
  // ---------------------------------------------------------------------------

  function timeAgo(unixSeconds) {
    if (!unixSeconds) return '';
    var s = Math.max(0, Math.floor(Date.now() / 1000 - unixSeconds));
    if (s < 60) return s + 's';
    var m = Math.floor(s / 60);
    if (m < 60) return m + 'm';
    var hr = Math.floor(m / 60);
    if (hr < 24) return hr + 'h';
    return Math.floor(hr / 24) + 'd';
  }
  function cwdTail(cwd) {
    if (!cwd) return '';
    var parts = String(cwd).replace(/\/+$/, '').split('/');
    return parts[parts.length - 1] || String(cwd);
  }

  // FIX 2: resolve a session id to its human title, the SAME pattern ext_vt.js's
  // buildTermRow (~line 2500) and ext_cr_boot.js's buildFlagsPayload (~line 792) already
  // use -- `sessions` is app.js's own global array (concatenated into the same top-level
  // <script>, kept fresh by its 2s poll), looked up by id, falling back to title||project.
  // The server's terminal rows never carry a `title` (only the raw `session` uuid), so
  // every caller that wants a human name resolves it client-side against this same list
  // rather than inventing a second lookup.
  function sessionTitleFor(sid) {
    if (!sid) return null;
    var list = (typeof sessions !== 'undefined' && sessions) || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i] && list[i].id === sid) return list[i].title || list[i].project || null;
    }
    return null;
  }

  // payload: {terminals:[{tty,cmd,cwd,started,session,mode}], max, onPeek(t), onKill(t), onCloseAll(), error}
  function renderManageTerminals(payload) {
    payload = payload || {};
    var chrome = buildChrome('manage-terminals', 'Manage terminals', null, '', false);
    var titleEl = chrome.panel.querySelector('.cr-dialog-title');
    var ra = null;
    function raParts() {
      if (!payload.onRefresh || crReadOnly()) return null;
      if (!ra) ra = resumeAllWidget({ onDone: function () { if (payload.onRefresh) payload.onRefresh(); } });
      return ra;
    }
    function paint() {
      chrome.body.innerHTML = '';
      if (payload.error) {
        chrome.body.appendChild(errorState({ title: "Couldn't list terminals", body: payload.error }));
        return;
      }
      var terms = payload.terminals || [];
      // FIX: the cap is the SERVER's number (conventions rule 5) — read straight off the
      // response, never substituted. `payload.max || terms.length` fabricated one whenever the
      // server sent none, which rendered "1 of 1 running — free a slot": a cap the server never
      // claimed, painting the panel with the red at-cap treatment and telling the user to free a
      // slot that was not in fact full. Omit the "of N" entirely instead of guessing it, exactly
      // as ext_vt.js's renderManagerBody does.
      var max = payload.max;
      var atCap = !!(max && terms.length >= max);
      var count = terms.length + (max ? ' of ' + max : '') + ' running';
      chrome.panel.classList.toggle('cr-dialog-cap', atCap);
      titleEl.textContent = atCap ? (count + ' — free a slot') : ('Manage terminals — ' + count);
      if (!terms.length) {
        chrome.body.appendChild(emptyState({ title: 'No terminals running', body: 'Open one from the top bar’s + New terminal / + New Claude session.' }));
        var r0 = raParts();
        if (r0) { chrome.body.appendChild(h('div', { class: 'cr-cfg-footer' }, [r0.btn])); chrome.body.appendChild(r0.panel); }
        return;
      }
      var list = h('div', { class: 'cr-termcap-list' });
      // Same whole-panel latch discipline as the dashboard manager's `_latchManager` (ext_vt.js):
      // one destructive click at a time, so a double-tap can't fire two kills against a list that
      // is about to be redrawn under it.
      var rowBtns = [];
      function latch(on) { rowBtns.forEach(function (b) { b.disabled = !!on; }); }
      terms.forEach(function (t) {
        // FIX 2: t.title never arrives from the server (term_vt.py's terminal rows carry
        // only the raw `session` uuid) -- resolve a human name via sessionTitleFor(), same
        // as ext_vt.js/ext_cr_boot.js, and fall back to a truncated id rather than the full
        // 36-char uuid (never "undefined": t.session is "" for a plain shell, never unset).
        // The server-supplied t.suffix ("", "-terminal", "-resume", "-new") distinguishes how
        // the terminal was launched and is appended to the title.
        var identity = (!t.folder && t.session) ? (sessionTitleFor(t.session) || t.session.slice(0, 8)) : null;
        // Folder shells (`folder`/`fg`) and overflow ptys get no label of their own: title by the
        // session they run (`t.session`, else the foreground session `t.fg` names), else cwd/tty.
        if ((t.folder || !identity) && t.fg && t.fg.session) identity = sessionTitleFor(t.fg.session) || t.fg.session.slice(0, 8);
        var titleText = (identity || cwdTail(t.cwd) || t.tty) + (t.suffix || '');
        var titleChildren = [titleText];
        var peekBtn = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'peek', onclick: function () { if (payload.onPeek) payload.onPeek(t); } });
        var killBtn = h('button', { class: 'cr-btn cr-btn-quiet cr-btn-danger', type: 'button', onclick: function () {
          if (!payload.onKill) return;
          latch(true);
          // onKill resolves once the server has confirmed the SIGKILL; releasing the latch on
          // BOTH settle paths means a failed kill re-enables the panel instead of leaving every
          // button dead until the dialog is reopened.
          var p = payload.onKill(t);
          if (p && typeof p.then === 'function') p.then(function () { latch(false); }, function () { latch(false); });
          else latch(false);
        } }, [icon('close'), ' kill']);
        rowBtns.push(peekBtn, killBtn);
        list.appendChild(h('div', { class: 'cr-termcap-row' }, [
          h('div', {}, [
            h('div', { class: 'cr-termcap-title' }, titleChildren),
            h('div', { class: 'cr-termcap-meta cr-mono' }, [cwdTail(t.cwd) + ' · ' + timeAgo(t.started)]),
          ]),
          peekBtn,
          killBtn,
        ]));
      });
      chrome.body.appendChild(list);
      // `armed` is ExtVT's arm-guard predicate, installed the moment the confirm is revealed and
      // dropped on every repaint (paint() rebuilds this row hidden, so the panel can never come
      // back already armed — the same disarm-on-every-redraw rule the dashboard manager states).
      var armed = null;
      var confirmBtn = h('button', {
        class: 'cr-btn cr-btn-solid cr-btn-danger', type: 'button',
        text: 'Yes, kill all ' + terms.length,
        onclick: function () {
          // THE data-loss guard. Without it the second click of a double-click on "Close all"
          // lands on this button — revealed synchronously inside the first click's own handler,
          // in the box that button just vacated — and kills every terminal with the warning never
          // displayed for a single frame.
          if (armed && armed()) return;
          // FIX — THE DEAD BUTTON: this was `payload.onCloseAll()` with NO ARGUMENTS, while
          // ext_cr_term.js's `_closeAllTerminals(terminals)` iterates `(terminals || [])`. The
          // list was always undefined, so it mapped over an empty array, resolved immediately and
          // killed NOTHING — "Close all" was a silent no-op in the Control Room while the
          // dashboard's equivalent worked. Pass the list the rows were actually drawn from.
          if (!payload.onCloseAll) return;
          // The arm guard only covers the first ~500ms after arming. killSeries is SEQUENTIAL —
          // one HTTP round trip per terminal — so a real close-all over several terminals
          // routinely OUTLASTS that window, after which this still-visible button would happily
          // fire a second kill sweep across a half-drained list. The guard stops the double-click;
          // the latch stops the long-running overlap. Both are needed, they cover different spans.
          latch(true);
          var p = payload.onCloseAll(terms);
          if (p && typeof p.then === 'function') p.then(function () { latch(false); }, function () { latch(false); });
          else latch(false);
        },
      });
      // Latched with the rest of the panel, so the sweep disables the button that started it.
      rowBtns.push(confirmBtn);
      // The keyboard twin of the same hazard: a HELD Enter auto-repeats keydown at ~30ms once the
      // OS repeat delay elapses, and each repeat activates the focused button — so the timing
      // guard alone would only postpone the kill past the arm delay, not prevent it. A repeat is
      // never a deliberate second decision, so it never activates this button at all.
      if (confirmBtn.addEventListener) {
        confirmBtn.addEventListener('keydown', function (ev) { if (ev.repeat) ev.preventDefault(); });
      }
      var confirmRow = h('div', { class: 'cr-inline-confirm', hidden: true }, [
        h('span', {}, ['Kill every running terminal? This kills ' + terms.length + ' running terminal'
          + (terms.length === 1 ? '' : 's') + ', including any Claude session inside them. It cannot be undone.']),
        confirmBtn,
        // Guarded too, so an accidental double-click doesn't silently DISARM the panel either —
        // the second click is swallowed whole and the user is left looking at the warning they
        // were meant to read, which is the entire point of the two-step.
        h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Cancel', onclick: function () {
          if (armed && armed()) return;
          confirmRow.hidden = true; closeAllBtn.hidden = false;
        } }),
      ]);
      var closeAllBtn = h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Close all', onclick: function () {
        closeAllBtn.hidden = true;
        confirmRow.hidden = false;
        armed = (window.ExtVT && window.ExtVT.term) ? window.ExtVT.term.armGuard() : null;
        // Revealing the warning leaves keyboard focus on a button that just went hidden, dropping
        // a keyboard user to <body> and losing their place. Put it on the control the warning is
        // asking about — safe ONLY because of the two guards above.
        try { if (confirmBtn.focus) confirmBtn.focus(); } catch (e) {}
      } });
      var r1 = raParts();
      var foot = [h('p', { class: 'cr-cfg-footer-note' }, ['Closing this dialog detaches; the kill button stops it.'])];
      if (r1) foot.push(r1.btn);
      foot.push(closeAllBtn, confirmRow);
      chrome.body.appendChild(h('div', { class: 'cr-cfg-footer' }, foot));
      if (r1) chrome.body.appendChild(r1.panel);
    }
    paint();
    // FIX: CR.dialogs.update(state) (dialogs.js's generic forwarder) hands its state blob
    // to WHICHEVER dialog is topmost, unconditionally — it's ext_cr_boot.js's SIDE_EXT hook
    // broadcasting {flags, sessions, now} on every poll round so the flags dialog stays live.
    // This dialog's own re-open calls (_openManageDialog/_openCapDialog in ext_cr_term.js)
    // always carry `terminals` (or `error`); the broadcast carries neither. A blind
    // `payload = p || {}` replace was clobbering a real {terminals,max,...} payload with the
    // broadcast's unrelated shape on the very next poll, so `terms.length`/`max` both read 0
    // and the dialog fell to the empty state a couple seconds after opening. Ignore any update
    // that isn't actually meant for this dialog instead of accepting whatever lands on top.
    return {
      backdrop: chrome.backdrop, panel: chrome.panel,
      update: function (p) {
        p = p || {};
        if (!('terminals' in p) && !('error' in p)) return;
        payload = p;
        paint();
      },
    };
  }

  // ---------------------------------------------------------------------------
  // Directory picker — cr_term.js's "+ New terminal" / "+ New Claude session".
  // Opened first with {loading:true}, then again with {cwds, note} once GET
  // /api/term/cwds resolves — folded via the same-name update path.
  // payload: {mode, title, loading, cwds:[{path,label,mtime},...], note, onPick(path)}
  // FIX 1: GET /api/term/cwds (term_vt.py's term_cwds()) returns OBJECTS shaped
  // {path, label, mtime} -- `label` is the project/basename to display, `path` is the
  // absolute directory to actually POST as `cwd`. Confirmed against term_vt.py:2469
  // (`out = [{"path": p, "label": label_for[p], "mtime": m} ...]`).
  // ---------------------------------------------------------------------------

  function renderDirectoryPicker(payload) {
    payload = payload || {};
    var chrome = buildChrome('directory-picker', payload.title || 'Choose a directory', null, '', false);
    var titleEl = chrome.panel.querySelector('.cr-dialog-title');
    // FIX: this picker used to `close()` SYNCHRONOUSLY, before onPick's POST /api/term/pty had
    // resolved — so a second click (or a double-tap) fired a second spawn against a cap the first
    // one was still consuming, and the modal was gone before the outcome was known. The dashboard's
    // own picker (ext_launch.js's showPickerBusy) disables the control and waits. Do the same:
    // one in-flight spawn at a time, close only once it settles. onPick returning a non-promise
    // (an older caller) keeps the previous close-immediately behaviour.
    //
    // `busy` lives OUT HERE, not inside paint(), and that placement is the whole fix. This dialog
    // re-opens ITSELF: _openDirectoryPicker shows it with {loading:true} and then again with the
    // cwds list once GET /api/term/cwds resolves — and that second open runs update() -> paint().
    // A busy flag scoped to paint() would be wiped by the dialog's own load sequence, handing back
    // a fresh enabled Start button while the first POST was still in flight. Since the text field
    // and Start button render even while loading, that race is reachable by simply typing a path
    // and hitting Start before the directory list arrives.
    var busy = false;
    // The controls the CURRENT paint owns. `release()` must re-enable THESE, not the nodes the
    // click happened to start on: a repaint can land between submit and settle (the loading ->
    // cwds re-open does exactly that), and a release aimed at the old, detached button would
    // clear `busy` while leaving the live Start button disabled and reading "Opening…" forever,
    // with no further repaint to reconcile it — a dead dialog until it is closed and reopened.
    var pickBtns = [];
    var goBtn = null;
    var failed = '', failEl = null;      // why the last Start was refused; survives a repaint like `busy`
    function showFailure(t) { failed = t; if (failEl) { failEl.textContent = t; failEl.hidden = !t; } }
    // The SAME ExtModels "Models" section the classic picker mounts (no fork). Mounted ONCE here, outside paint(), so the
    // user's choices survive the loading -> cwds repaint; paint() only re-attaches the host.
    var mixHost = null, mixGet = null;
    if (payload.mode === 'new' && window.ExtModels) {
      mixHost = h('div', {});
      mixGet = window.ExtModels.mount(mixHost).get;
    }
    function paint() {
      titleEl.textContent = payload.title || 'Choose a directory';
      chrome.body.innerHTML = '';
      pickBtns = [];
      function submit(path, btn) {
        if (busy || !payload.onPick) return;
        var p = payload.onPick(path, mixGet);
        if (!p || typeof p.then !== 'function') { close(); return; }
        busy = true;
        showFailure('');
        if (btn) { btn.disabled = true; btn.textContent = 'Opening…'; }
        p.then(function () { close(); }, release);
      }
      if (payload.loading) chrome.body.appendChild(emptyState({ title: 'Loading recent directories…', body: '' }));
      if (payload.note) chrome.body.appendChild(h('p', { class: 'cr-help-note' }, [payload.note]));
      var cwds = payload.cwds || [];
      if (cwds.length) {
        var list = h('div', { class: 'cr-flag-list' });
        cwds.forEach(function (entry) {
          var path = (entry && entry.path) || '';
          if (!path) return;
          var label = (entry && entry.label) || path;
          var rowBtn = h('button', {
            // `text:` assigns via el.textContent (h()'s own DOM-property path, line ~48) --
            // never innerHTML -- so an untrusted label/path can't break markup here.
            class: 'cr-btn cr-btn-quiet cr-fullrow', type: 'button', text: label,
            title: path,
            onclick: function () { submit(path, rowBtn); },
          });
          pickBtns.push(rowBtn);
          list.appendChild(rowBtn);
        });
        chrome.body.appendChild(list);
      } else if (!payload.loading && !payload.note) {
        // Honest empty state (doc 04's "two different empties" -- "nothing yet" case)
        // instead of silently showing only the free-text field with no explanation.
        chrome.body.appendChild(emptyState({ title: 'No recent directories', body: 'Type a path below to start.' }));
      }
      if (mixHost) chrome.body.appendChild(mixHost);
      var input = h('input', { class: 'cr-textfield', type: 'text', placeholder: '/path/to/project' });
      var go = h('button', {
        class: 'cr-btn cr-btn-solid', type: 'button', text: 'Start',
        onclick: function () { submit(input.value.trim(), go); },
      });
      pickBtns.push(go);
      goBtn = go;
      chrome.body.appendChild(h('div', { class: 'cr-textfield-row' }, [input, go]));
      failEl = h('p', { class: 'mixresume-error', role: 'alert' });
      chrome.body.appendChild(failEl);
      showFailure(failed);
      // A spawn started before this repaint is STILL in flight — carry its disabled state onto the
      // freshly built controls, or the repaint itself becomes the double-submit.
      if (busy) {
        pickBtns.forEach(function (b) { b.disabled = true; });
        go.textContent = 'Opening…';
      }
    }

    // Always reconciles whichever controls are on screen NOW.
    function release(err) {
      busy = false;
      showFailure((err && err.message) || 'Failed to open a terminal there.');
      pickBtns.forEach(function (b) { b.disabled = false; });
      if (goBtn) goBtn.textContent = 'Start';
    }
    paint();
    return { backdrop: chrome.backdrop, panel: chrome.panel, update: function (p) { payload = p || {}; paint(); } };
  }

  // ---------------------------------------------------------------------------
  // Model / effort switchers (capability #55).
  //
  // Two call shapes exist in the sibling modules today: cr_term.js's own toolbar
  // calls `ctx.dialog("model"|"effort", {current, ladder, onPick})` — everything
  // this dialog needs. cr_detail.js's Evidence-panel mirror calls
  // `ctx.dialog("modelSwitcher"|"effortPicker", {sessionId})` — no ladder, no
  // onPick, because picking a model/effort means POSTing /api/term/inject, which
  // only cr_term.js is wired to do. Per "NO FETCHING", this dialog cannot make
  // that call itself, so the sessionId-only shape falls back to emitting
  // 'cr:model-pick' / 'cr:effort-pick' on the bus — see REQUIRED ADDITION in the
  // report: something needs to listen and perform the actual inject.
  // ---------------------------------------------------------------------------

  var DEFAULT_EFFORT_LADDER = ['low', 'medium', 'high', 'xhigh', 'max']; // README.md:95 — the CLI's own set

  // POST /api/model-keep {id: sessionId, model: update.id} -> {ok:true} — same fetch/JSON/auth
  // shape as postConfigValue/postTunnelValue above (this file's one carved-out exception to its
  // own "no fetch()" rule, now shared by the model-update nudge below).
  function postModelKeep(sessionId, modelId, cb) {
    fetch('/api/model-keep', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: sessionId, model: modelId }),
    }).then(function (r) { return r.json().then(function (d) { cb(r.ok, d); }); })
      .catch(function (e) { cb(false, { error: String((e && e.message) || e) }); });
  }

  // Shared "a newer model is available" nudge — one banner, built once here, used both above
  // the model ladder picker's rows (renderLadderPicker below) and as the first row of
  // ext_vt.js's own inline model dropdown (ContextBar._syncModelUpdateNotice), instead of two
  // forked copies of the same markup/behaviour. `update` is the session detail's own
  // meta.model_update ({id,label,current_label}); `sessionId` is the session the Keep POST
  // targets; `onSwitch(update.id)` lets each caller decide how the actual switch is sent (the
  // ladder picker's own onPick vs ext_vt.js's _pickModel) — this function never types a slash
  // command itself. Returns null when there's nothing to show. On a successful Keep the notice
  // removes itself from wherever it was appended; the caller's next poll simply stops re-adding
  // it once the server answers model_update: null.
  function modelUpdateNotice(update, sessionId, onSwitch) {
    if (!update || !update.id) return null;
    var notice = h('div', { class: 'cr-model-update-notice' });
    notice.appendChild(h('p', { class: 'cr-model-update-text' }, [
      h('strong', {}, [update.label || update.id]), ' is available — this session is on ',
      h('strong', {}, [update.current_label || 'an older version']), '.',
    ]));
    var switchBtn = h('button', {
      class: 'cr-btn cr-btn-solid', type: 'button', text: 'Switch to ' + (update.label || update.id),
      onclick: function () { if (onSwitch) onSwitch(update.id); },
    });
    var keepBtn = h('button', {
      class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Keep ' + (update.current_label || 'current'),
      onclick: function () {
        keepBtn.disabled = true; switchBtn.disabled = true;
        postModelKeep(sessionId, update.id, function (ok) {
          if (ok && notice.parentNode) { notice.parentNode.removeChild(notice); return; }
          keepBtn.disabled = false; switchBtn.disabled = false;
        });
      },
    });
    notice.appendChild(h('div', { class: 'cr-model-update-actions' }, [switchBtn, keepBtn]));
    return notice;
  }

  function renderLadderPicker(kind) {
    return function (payload) {
      payload = payload || {};
      var ladder = payload.ladder || (kind === 'effort' ? DEFAULT_EFFORT_LADDER : null);
      // FIX (model-update-nudge): the header used to always show the raw `current` value
      // (the ladder-matched short name, or "<synthetic>" per the reported screenshot) —
      // `currentLabel` (server's meta.model_label) is the honest display string when the
      // caller has one; `current` still drives the ladder row highlight below, unchanged.
      var headerCtx = (kind === 'model' && payload.currentLabel) ? payload.currentLabel : (payload.current || '');
      var chrome = buildChrome(kind, kind === 'effort' ? 'Effort' : 'Model', null, headerCtx, false);
      function pick(val) {
        if (payload.onPick) { payload.onPick(val); close(); return; }
        if (_ctx && typeof _ctx.emit === 'function') {
          _ctx.emit(kind === 'effort' ? 'cr:effort-pick' : 'cr:model-pick', { sessionId: payload.sessionId, value: val });
        }
        close();
      }
      if (kind === 'model' && payload.update) {
        var notice = modelUpdateNotice(payload.update, payload.sessionId, function (id) { pick(id); });
        if (notice) chrome.body.appendChild(notice);
      }
      if (ladder) {
        var list = h('div', { class: 'cr-flag-list' });
        ladder.forEach(function (v) {
          list.appendChild(h('button', {
            class: 'cr-btn cr-fullrow' + (v === payload.current ? ' cr-btn-solid' : ' cr-btn-quiet'),
            type: 'button', text: (kind === 'model' && payload.hints && payload.hints[v]) ? v + ' \u2192 ' + payload.hints[v] : v,
            onclick: function () { pick(v); },
          }));
        });
        chrome.body.appendChild(list);
      } else {
        var input = h('input', { class: 'cr-textfield', type: 'text', placeholder: 'model name' });
        chrome.body.appendChild(h('div', { class: 'cr-textfield-row' }, [
          input,
          h('button', { class: 'cr-btn cr-btn-solid', type: 'button', text: 'Switch', onclick: function () { if (input.value.trim()) pick(input.value.trim()); } }),
        ]));
        chrome.body.appendChild(h('p', { class: 'cr-help-note' }, ['No fixed model list is known client-side — type the exact name /model accepts.']));
      }
      return { backdrop: chrome.backdrop, panel: chrome.panel };
    };
  }

  // ---------------------------------------------------------------------------
  // Fork lineage (capability #52) — cr_term.js's real payload: {sid, continuedAs,
  // continuedFrom, onOpen(targetSid)}, read off the shared session-detail dict's
  // continued_as/continued_from fields (registry.py — every provider).
  // ---------------------------------------------------------------------------

  function renderForkLineage(payload) {
    payload = payload || {};
    var chrome = buildChrome('fork-lineage', 'Fork lineage', 'branch', payload.sid || '', false);
    var body = chrome.body;
    var graph = payload.lineage || {}, nodes = graph.nodes || [], edges = graph.edges || [];
    var byId = Object.create(null), incoming = Object.create(null), children = Object.create(null);
    nodes.forEach(function (n) { byId[n.id] = n; incoming[n.id] = 0; children[n.id] = []; });
    edges.forEach(function (e) {
      if (!byId[e.from] || !byId[e.to]) return;
      children[e.from].push(e); incoming[e.to]++;
    });
    var list = h('div', { class: 'cr-lineage-tree', role: 'list', 'aria-label': 'Session lineage' });
    body.appendChild(list);
    var seen = Object.create(null);
    function row(id, depth, relation) {
      var n = byId[id], repeat = !!seen[id];
      var line = h('div', { class: 'cr-lineage-row' + (id === payload.sid ? ' is-current' : ''), role: 'listitem' });
      line.style.paddingLeft = (depth * 20) + 'px';
      if (depth) {
        var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('viewBox', '0 0 16 20'); svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('class', 'cr-lineage-connector');
        // One identity hue per lane (depth), wrapping at the five --flow-* tokens.
        svg.style.color = 'var(--flow-' + ((depth - 1) % 5 + 1) + ')';
        var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M2 0 V10 H15'); path.setAttribute('fill', 'none');
        path.setAttribute('stroke', 'currentColor'); svg.appendChild(path); line.appendChild(svg);
      }
      var label = n.title || id;
      if (id === payload.sid) line.appendChild(h('strong', { text: label + ' (current)' }));
      else line.appendChild(h('button', { class: 'cr-link cr-linklike', type: 'button', text: label,
        onclick: function () { if (typeof payload.onOpen === 'function') payload.onOpen(id); close(); } }));
      if (relation) line.appendChild(h('span', { class: 'cr-lineage-relation', text: relation === 'fork' ? 'Fork' : 'Continuation' }));
      if (repeat) line.appendChild(h('span', { class: 'cr-lineage-relation', text: 'Already shown' }));
      list.appendChild(line);
      if (repeat) return;
      seen[id] = true;
      children[id].forEach(function (e) { row(e.to, depth + 1, e.kind); });
    }
    nodes.forEach(function (n) { if (!incoming[n.id] && !seen[n.id]) row(n.id, 0, ''); });
    nodes.forEach(function (n) { if (!seen[n.id]) row(n.id, 0, ''); });
    if (graph.note) body.appendChild(h('p', { class: 'cr-help-note', text: graph.note }));
    if (graph.truncated) body.appendChild(h('p', { class: 'cr-help-note', text: 'Lineage is limited to nearby sessions.' }));
    return { backdrop: chrome.backdrop, panel: chrome.panel };
  }

  // ---------------------------------------------------------------------------
  // Rename session (capability #11) — cr_detail.js payload: {sessionId, currentTitle}.
  // POST /api/title already exists (server.py) but per "NO FETCHING" this dialog
  // emits 'cr:rename' on the bus rather than writing it itself — see the report.
  // ---------------------------------------------------------------------------

  function renderRenameSession(payload) {
    payload = payload || {};
    var chrome = buildChrome('rename', 'Rename session', 'edit', payload.sessionId || '', false);
    var input = h('input', { class: 'cr-textfield', type: 'text', value: payload.currentTitle || '' });
    if (payload.readOnly) input.setAttribute('disabled', 'disabled');
    chrome.body.appendChild(input);
    var saveBtn = h('button', {
      class: 'cr-btn cr-btn-solid', type: 'button', text: 'Save',
      onclick: function () {
        if (payload.readOnly) return;
        var title = input.value.trim();
        if (_ctx && typeof _ctx.emit === 'function') _ctx.emit('cr:rename', { sessionId: payload.sessionId, title: title });
        close();
      },
    });
    if (payload.readOnly) {
      saveBtn.setAttribute('disabled', 'disabled');
      chrome.body.appendChild(h('p', { class: 'cr-help-note', text: 'This page is read-only — renaming is not available here.' }));
    }
    chrome.body.appendChild(h('div', { class: 'cr-cfg-actions', style: 'margin-top:12px' }, [
      h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', text: 'Cancel', onclick: close }),
      saveBtn,
    ]));
    return { backdrop: chrome.backdrop, panel: chrome.panel };
  }

  // ---------------------------------------------------------------------------
  // Drill-down pop-outs opened with only an id — cr_detail.js's real payloads for
  // fileDiff/commandOutput/agentTranscript/shellTail are {sessionId, path|cmdId|
  // agentId|shellId} with NO content. registry.py's own drill() vocabulary
  // ("output","diff","shell","agent") names exactly what each needs fetched from
  // /api/diff | /api/output | /api/shell | /api/agent — routes that already
  // exist. Per "NO FETCHING" this module cannot call them itself, so it renders a
  // loading placeholder and asks for the content over the bus as 'cr:drill-
  // request'; whoever owns the fetch re-opens the SAME dialog name with the
  // content filled in ({lines,...} for diff, {text} for the rest), which
  // open()'s same-name update path upgrades in place. See REQUIRED ADDITION.
  // ---------------------------------------------------------------------------

  // diff travels as an opaque ref (never the file path); the path stays in the
  // payload only for display. output/agent/shell ids are already opaque.
  var DRILL_ID_KEY = { diff: 'ref', output: 'cmdId', agent: 'agentId', shell: 'shellId' };
  var DRILL_TITLE = { diff: 'diff', output: 'output', agent: 'agent transcript', shell: 'shell' };

  function renderDrillPopout(kind) {
    return function (payload) {
      payload = payload || {};
      var hasContent = kind === 'diff' ? Array.isArray(payload.lines) : (typeof payload.text === 'string');
      if (hasContent) {
        var mode = kind === 'diff' ? 'diff' : 'output';
        var merged = {}; for (var k in payload) merged[k] = payload[k]; merged.mode = mode;
        return renderDiffPopout(merged);
      }
      var idVal = payload[DRILL_ID_KEY[kind]] || '';
      var label = kind === 'diff' ? (payload.path || '') : idVal;
      var chrome = buildChrome(kind, DRILL_TITLE[kind] + (label ? ': ' + label : ''), null, payload.sessionId || '', true);
      chrome.panel.classList.add('cr-dialog-popout');
      chrome.body.appendChild(emptyState({
        title: 'Loading ' + DRILL_TITLE[kind] + '…',
        body: 'Fetching the content for this pop-out.',
      }));
      if (_ctx && typeof _ctx.emit === 'function') {
        _ctx.emit('cr:drill-request', {
          kind: kind, sessionId: payload.sessionId, arg: idVal,
          path: payload.path || ''
        });
      }
      return {
        backdrop: chrome.backdrop, panel: chrome.panel,
        update: function (richer) {
          richer = richer || {};
          if (richer.error) {
            var oldBodyErr = chrome.panel.querySelector('.cr-dialog-body');
            oldBodyErr.innerHTML = '';
            if (richer.code && window.UI && UI.route && typeof UI.route.errorState === 'function') {
              oldBodyErr.appendChild(UI.route.errorState(richer.code, {
                label: 'this session',
                route: { name: 'session', sid: payload.sessionId || '' }
              }));
              if (typeof UI.route.report === 'function') {
                UI.route.report(richer.code, kind, {
                  sid: payload.sessionId || '', view: 'session.dialog', resolver: kind
                });
              }
            } else {
              oldBodyErr.appendChild(errorState({
                title: "Couldn't load this " + DRILL_TITLE[kind],
                body: String(richer.error),
              }));
            }
            return;
          }
          var richHas = kind === 'diff' ? Array.isArray(richer.lines) : (typeof richer.text === 'string');
          if (!richHas) return;
          var mode2 = kind === 'diff' ? 'diff' : 'output';
          var merged2 = {}; for (var k2 in richer) merged2[k2] = richer[k2]; merged2.mode = mode2;
          var rebuilt = renderDiffPopout(merged2);
          var newBody = rebuilt.panel.querySelector('.cr-dialog-body');
          var oldBody = chrome.panel.querySelector('.cr-dialog-body');
          oldBody.innerHTML = '';
          while (newBody.firstChild) oldBody.appendChild(newBody.firstChild);
        },
      };
    };
  }

  // ---------------------------------------------------------------------------
  // Agent map — the whole subagent tree of one session in one dialog. Server owns every
  // label/state/threshold (model_label, state, ctx_tok, dur_s, parent); this only lays
  // them out. The model/pane/fetch functions are pure (no DOM) so tests can run them in
  // node. Hoisted function declarations on purpose: REGISTRY below is evaluated at load.
  // ---------------------------------------------------------------------------

  function amapFmtK(n) {
    try {
      var f = window.CR && window.CR.detail && window.CR.detail.fmt && window.CR.detail.fmt.k;
      if (typeof f === 'function') return String(f(n));
    } catch (e) {}
    n = Number(n) || 0;
    return n >= 1000 ? (Math.round(n / 100) / 10) + 'k' : String(n);
  }

  function amapFmtDur(sec) {
    try {
      var f = window.CR && window.CR.detail && window.CR.detail.fmt && window.CR.detail.fmt.durMs;
      if (typeof f === 'function') return String(f(sec * 1000));
    } catch (e) {}
    sec = Math.max(0, Math.round(Number(sec) || 0));
    return sec >= 60 ? Math.floor(sec / 60) + 'm ' + (sec % 60) + 's' : sec + 's';
  }

  function agentMapModel(session, opts) {
    opts = opts || {};
    session = session || {};
    var meta = session.meta || {};
    var rows = session.agents_bg || [];
    var sess = session.agent_sessions || [];
    var root = {
      title: meta.title || meta.customTitle || meta.aiTitle || 'session',
      model_label: meta.model_label || meta.model || '',
      ctx: (session.context && session.context.current) || 0,
    };
    var counts = { total: rows.length, running: 0, waiting: 0, byFamily: {} };
    var byKey = {}, all = [];
    rows.forEach(function (a, i) {
      var n = { children: [], level: 0, dimmed: false };
      for (var k in a) { if (Object.prototype.hasOwnProperty.call(a, k)) n[k] = a[k]; }
      n.key = String(a.aid || a.id || ('#' + i));
      all.push(n);
      if (a.aid && !byKey[a.aid]) byKey[a.aid] = n;
      if (a.id && !byKey[a.id]) byKey[a.id] = n;
      if (a.state === 'running') counts.running++; else if (a.state === 'waiting') counts.waiting++;
      var fam = String(a.model_label || '').trim().split(/\s+/)[0].toLowerCase();
      if (fam) counts.byFamily[fam] = (counts.byFamily[fam] || 0) + 1;
    });
    all.forEach(function (n) {
      var p = n.parent ? byKey[n.parent] : null;
      n.up = (p && p !== n) ? p : null;   // unknown parent (orphan) => root level
    });
    all.forEach(function (n) {           // cycle guard: a loop anywhere up the chain => root level
      var seen = {}, c = n;
      while (c) { if (seen[c.key]) { n.up = null; break; } seen[c.key] = 1; c = c.up; }
    });
    var hide = opts.hideFinished == null ? counts.running + counts.waiting > 0 : !!opts.hideFinished;
    var show = {}, forced = {};
    function showUp(n) { for (var c = n; c && !show[c.key]; c = c.up) show[c.key] = true; }
    [opts.focus, opts.selected].forEach(function (f) {
      var n = f ? byKey[f] : null;
      if (n) { for (var c = n; c; c = c.up) forced[c.key] = true; showUp(n); }
    });
    all.forEach(function (n) { if (n.state === 'running' || n.state === 'waiting') showUp(n); });
    var hidden = 0;
    all.forEach(function (n) {
      n.visible = !hide || !!show[n.key];
      if (!n.visible) hidden++;
      else n.dimmed = hide && n.state !== 'running' && n.state !== 'waiting' && !forced[n.key];
    });
    var roots = [];
    all.forEach(function (n) {
      if (!n.visible) return;
      var p = n.up;
      while (p && !p.visible) p = p.up;
      if (p) p.children.push(n); else roots.push(n);
    });
    (function lvl(list, d) { list.forEach(function (n) { n.level = d; lvl(n.children, d + 1); }); })(roots, 0);
    var visSessions = sess.filter(function (s) { return !hide || s.running; });
    var hiddenAll = hidden + (sess.length - visSessions.length);
    return {
      root: root, nodes: roots, sessions: visSessions, counts: counts, hiddenCount: hiddenAll,
      flags: {
        hideFinished: hide,
        hiding: hide && hiddenAll > 0,
        emptyVisible: roots.length + visSessions.length === 0 && rows.length + sess.length > 0,
        none: rows.length + sess.length === 0,
      },
    };
  }

  function agentMapSubtitle(m) {
    var c = m.counts, parts = [c.total + ' agent' + (c.total === 1 ? '' : 's'), c.running + ' running'];
    if (c.waiting) parts.push(c.waiting + ' waiting');
    Object.keys(c.byFamily).sort(function (a, b) { return c.byFamily[b] - c.byFamily[a] || (a < b ? -1 : 1); })
      .forEach(function (f) { parts.push(c.byFamily[f] + ' ' + f); });
    parts.push('click an agent for details');
    return parts.join(' · ');
  }

  function amapNowLine(node) {
    node = node || {};
    if ((node.state === 'running' || node.state === 'waiting') && node.doing && node.doing.label)
      return { label: node.doing.label, kind: 'doing' };
    return { label: node.last || '', kind: node.last ? 'last' : '' };
  }

  function agentPaneModel(node, detail) {
    node = node || {};
    var facts = [];
    if (node.model_label) facts.push(['Model', node.model_label]);
    if (node.type) facts.push(['Type', node.type]);
    if (node.state) facts.push(['State', node.state]);
    if (node.dur_s != null) facts.push(['Duration', amapFmtDur(node.dur_s)]);
    if (node.ctx_tok != null) facts.push(['Context', amapFmtK(node.ctx_tok) + ' tokens']);
    if (node.tools != null) facts.push(['Tool calls', String(node.tools)]);
    var tail = detail && typeof detail.tail === 'string' ? detail.tail : '';
    if (tail.length > 2000) {
      var s = tail.slice(-1990), i = s.indexOf('\n\n');
      tail = '…\n' + (i >= 0 ? s.slice(i + 2) : s);
    }
    return {
      title: node.desc || node.task || node.aid || 'agent',
      facts: facts,
      prompt: (detail && detail.task) || node.task || '',
      lastOutput: tail,
      doing: (node.state === 'running' || node.state === 'waiting') && node.doing ? node.doing.label || '' : '',
      report: (detail && detail.report) || '',
      reportIndex: detail && Number.isInteger(detail.report_index) ? detail.report_index : -1,
      messages: (detail && detail.messages) || [],
      activity: (detail && detail.activity) || [],
      messagesTotal: detail ? (detail.messages_total || (detail.messages || []).length) : (node.n_msgs || 0),
      emptyText: (node.state === 'waiting' || (node.state !== 'running' && !(detail && detail.running))) ? 'No text output' : '(no output yet)',
      error: detail && detail.error ? String(detail.error) : '',
      loading: !detail,
      actions: [{ id: 'transcript', label: 'Full transcript' }],
    };
  }

  function amapFocusKey(el) {
    if (!el || !el.getAttribute) return null;
    var names = [['data-aid', 'aid'], ['data-sid', 'sid'], ['data-act', 'act']];
    for (var i = 0; i < names.length; i++) {
      var v = el.getAttribute(names[i][0]);
      if (v != null) return names[i][1] + ':' + v;
    }
    return null;
  }

  function paneNeedsFetch(sel, node, cache, inflight, nowMs) {
    if (!sel || !node) return false;
    var f = inflight && inflight[sel];
    if (f && nowMs - f.at < 10000) return false;
    var c = cache && cache[sel];
    if (!c) return true;
    if (c.detail && c.detail.error) return nowMs - c.at >= 10000;
    return c.ts !== node.ts && (node.state !== 'running' || nowMs - c.at >= 6000);
  }

  function renderAgentMap(payload) {
    payload = payload || {};
    var sid = payload.sessionId || '';
    var session = payload.session || null;
    var hideOverride = null;
    var sel = null, here = null, paneOpen = false, closed = false;
    var cache = {}, inflight = {}, seqs = {}, pages = {};
    var model = null, byAid = {}, paneKey = null, hit = null, pendingFocus = null;

    var chrome = buildChrome('agent-map', 'Agent map', 'agent', '', true);
    chrome.panel.classList.add('cr-dialog-map');
    chrome.panel.setAttribute('tabindex', '-1');
    var rootEl = h('div', { class: 'cr-amap-root' });
    var treeEl = h('div', { class: 'cr-amap-tree' });
    var paneEl = h('div', { class: 'cr-amap-pane', hidden: 'hidden' });
    var grid = h('div', { class: 'cr-amap' }, [rootEl, treeEl, paneEl]);
    chrome.body.appendChild(grid);

    function chip(label) { return label ? h('span', { class: 'cr-amap-chip' }, [label]) : null; }

    function focusNode(aid, scroll) {
      var els = treeEl.querySelectorAll('[data-aid]');
      for (var i = 0; i < els.length; i++) {
        if (els[i].getAttribute('data-aid') === aid) {
          els[i].focus({ preventScroll: true });
          if (scroll && els[i].scrollIntoView) els[i].scrollIntoView({ block: 'nearest' });
          return;
        }
      }
    }

    function focusByKey(host, key) {
      if (!key) return;
      var els = host.querySelectorAll('[data-aid],[data-sid],[data-act]');
      for (var i = 0; i < els.length; i++) {
        if (amapFocusKey(els[i]) === key) { els[i].focus({ preventScroll: true }); return; }
      }
      chrome.panel.focus({ preventScroll: true });
    }

    function activeKeyIn(host) {
      var a = document.activeElement;
      return a && host.contains(a) ? amapFocusKey(a) : null;
    }

    function paneKeyNow() {
      var n = sel ? byAid[sel] : null, c = sel ? cache[sel] : null;
      return sel ? [sel, c ? c.seq : 0, n ? n.ts : '', n ? n.state : '', n && n.doing ? n.doing.label : ''].join('|') : '';
    }

    function mapButton(label, act, click) {
      var btn = window.UI && typeof window.UI.button === 'function'
        ? window.UI.button(label, { kind: 'ghost', onClick: click })
        : h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', onclick: click }, [label]);
      btn.setAttribute('data-act', act);
      return btn;
    }

    function selectNode(aid, at, key) {
      sel = aid; here = null; paneOpen = true;
      hit = at || key ? { at: at, key: key || '', scroll: !!(at && at.step) } : null;
      paintMap(); paintPane();
      if (at && at.step && hit.scroll) requestPage({ at: at.step });
      else maybeFetch();
      if (window.matchMedia && window.matchMedia('(max-width: 720px)').matches) {
        var back = paneEl.querySelector('[data-act]');
        if (back) back.focus();
      } else focusNode(aid, true);
    }

    function nodeEl(n) {
      var run = n.state === 'running', wait = n.state === 'waiting';
      var key = n.aid || n.key;
      var line = amapNowLine(n);
      var meta = [];
      if (n.dur_s != null) meta.push(amapFmtDur(n.dur_s));
      if (n.ctx_tok != null) meta.push(amapFmtK(n.ctx_tok) + ' tokens');
      if (wait && n.waiting_on && n.waiting_on.length) meta.push('waiting on shell' + (n.waiting_on.length > 1 ? 's ' : ' ') + n.waiting_on.join(', '));
      var btn = h('button', {
        class: 'cr-amap-btn' + (sel === key ? ' is-sel' : '') + (here === key ? ' is-here' : ''),
        type: 'button', 'data-aid': key, 'aria-current': here === key ? 'true' : null,
        onclick: function () { selectNode(key); },
      }, [
        h('span', { class: 'cr-amap-dot ' + (run ? 'is-running' : wait ? 'is-waiting' : 'is-done'), 'aria-hidden': 'true' }),
        h('span', { class: 'cr-amap-copy' }, [
          h('span', { class: 'cr-amap-desc' }, [n.desc || n.task || key]),
          line.label ? h('span', { class: 'cr-amap-now', title: line.label }, [line.label]) : null,
        ]),
        chip(n.model_label),
        h('span', { class: 'cr-amap-meta cr-mono' }, [meta.join(' · ')]),
      ]);
      var li = h('li', { class: 'cr-amap-node' + (n.dimmed ? ' is-dimmed' : '') + (run ? ' is-running' : ''), style: '--amap-depth:' + n.level }, [btn]);
      if (n.children.length) li.appendChild(h('ul', { class: 'cr-amap-list' }, n.children.map(nodeEl)));
      return li;
    }

    function paintMap() {
      model = agentMapModel(session, { hideFinished: hideOverride, focus: here, selected: sel });
      byAid = {};
      (function idx(list) { list.forEach(function (n) { byAid[n.aid || n.key] = n; idx(n.children); }); })(model.nodes);
      var prevFocus = activeKeyIn(treeEl);
      var scroll = treeEl.scrollTop;
      chrome.panel.querySelector('.cr-dialog-context').textContent = session ? agentMapSubtitle(model) : '';
      rootEl.innerHTML = ''; treeEl.innerHTML = '';
      if (!session) {
        treeEl.appendChild(emptyState({ title: 'Loading agents…', body: 'Waiting for the first session update.' }));
        return;
      }
      rootEl.appendChild(h('div', { class: 'cr-amap-rootcard', onclick: function () { if (sel) closePane(); } }, [
        h('div', { class: 'cr-amap-roottitle' }, [model.root.title]),
        h('div', { class: 'cr-amap-rootmeta cr-mono' }, [
          [model.root.model_label, model.root.ctx ? amapFmtK(model.root.ctx) + ' tokens in context' : ''].filter(Boolean).join(' · '),
        ]),
      ]));
      var f = model.flags;
      if (f.none) {
        var src = session.meta && (session.meta.source || session.meta.entrypoint);
        var note = providerNoteFor(src);
        treeEl.appendChild(note && note.name === 'Auggie' && note.degraded
          ? degraded({ panelLabel: 'AGENT MAP', providerLabel: note.name, message: note.degraded,
              readable: 'What IS readable is shown in full: todos, files, and commands for this session.',
              footer: 'Empty because it cannot exist, not because something broke.' })
          : emptyState({ title: 'No subagents in this session', body: "If this provider doesn't record subagents, none will appear here." }));
        return;
      }
      treeEl.appendChild(h('div', { class: 'cr-amap-bar' }, [
        h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', 'data-act': 'toggle-finished', 'aria-pressed': f.hideFinished ? 'true' : 'false',
          onclick: function () { hideOverride = !model.flags.hideFinished; paintMap(); } },
          [f.hideFinished ? 'Show finished' : 'Hide finished']),
      ]));
      if (f.emptyVisible) {
        treeEl.appendChild(h('div', { class: 'cr-amap-empty' }, [
          'No agents running · ' + model.hiddenCount + ' finished hidden · ',
          h('button', { class: 'cr-btn cr-btn-quiet', type: 'button', 'data-act': 'show-finished', onclick: function () { hideOverride = false; paintMap(); } }, ['Show finished']),
        ]));
      } else if (f.hiding) {
        treeEl.appendChild(h('div', { class: 'cr-amap-hint' }, [model.hiddenCount + ' finished hidden']));
      }
      if (model.nodes.length) treeEl.appendChild(h('ul', { class: 'cr-amap-list cr-amap-top' }, model.nodes.map(nodeEl)));
      if (model.sessions.length) {
        treeEl.appendChild(h('div', { class: 'cr-amap-grouphead' }, ['Agent sessions']));
        treeEl.appendChild(h('ul', { class: 'cr-amap-list cr-amap-top' }, model.sessions.map(function (s) {
          return h('li', { class: 'cr-amap-node' }, [h('button', {
            class: 'cr-amap-btn', type: 'button', 'data-sid': s.id,
            onclick: function () { if (typeof payload.onOpenSession === 'function') payload.onOpenSession(s.id); close(); },
          }, [
            h('span', { class: 'cr-amap-dot ' + (s.running ? 'is-running' : 'is-done'), 'aria-hidden': 'true' }),
            h('span', { class: 'cr-amap-desc' }, [s.title || s.id]),
            s.runs > 1 ? h('span', { class: 'cr-amap-meta cr-mono' }, ['×' + s.runs]) : null,
            chip(s.model_label),
          ])]);
        })));
      }
      treeEl.scrollTop = scroll;
      focusByKey(treeEl, prevFocus);
    }

    function paintPane() {
      paneKey = paneKeyNow();
      var node = sel ? byAid[sel] : null;
      var prevFocus = activeKeyIn(paneEl);
      var paneTop = paneEl.scrollTop, textTops = [];
      Array.prototype.forEach.call(paneEl.querySelectorAll('.cr-amap-text'), function (t) { textTops.push(t.scrollTop); });
      paneEl.innerHTML = '';
      paintPaneBody(node);
      paneEl.scrollTop = paneTop;
      Array.prototype.forEach.call(paneEl.querySelectorAll('.cr-amap-text'), function (t, i) { if (textTops[i] != null) t.scrollTop = textTops[i]; });
      focusByKey(paneEl, prevFocus);
      var matched = hit && hit.scroll && paneEl.querySelector('.is-match');
      if (matched && matched.scrollIntoView) {
        hit.scroll = false;
        matched.scrollIntoView({ block: 'nearest' });
      }
    }

    function paintPaneBody(node) {
      if (!paneOpen || !sel) {
        paneEl.setAttribute('hidden', 'hidden'); paneEl.removeAttribute('data-key');
        grid.classList.remove('has-pane'); return;
      }
      paneEl.removeAttribute('hidden'); grid.classList.add('has-pane');
      if (hit && hit.key) paneEl.setAttribute('data-key', hit.key);
      else paneEl.removeAttribute('data-key');
      if (!node) { paneEl.appendChild(emptyState({ title: 'Agent not shown', body: 'It is hidden by the current filter.' })); return; }
      var c = cache[sel];
      var detail = c && c.detail;
      var pm = agentPaneModel(node, detail);
      paneEl.appendChild(h('div', { class: 'cr-amap-panehead' }, [
        h('strong', {}, [pm.title]),
        mapButton('‹ Back to agents', 'pane-close', closePane),
      ]));
      var goto = reportLocation();
      if (goto && window.UI && window.UI.nav && window.UI.nav.has('session:message')) {
        paneEl.appendChild(mapButton('Go to message', 'go-to-message', function () {
          close();
          window.UI.nav.open('session:message', { sid: sid, goto: goto });
        }));
      }
      paneEl.appendChild(h('dl', { class: 'cr-amap-facts' }, pm.facts.reduce(function (acc, kv) {
        acc.push(h('dt', {}, [kv[0]])); acc.push(h('dd', {}, [kv[1]])); return acc;
      }, [])));
      function markdown(text, cls) {
        var el = h('div', { class: cls });
        el.innerHTML = mdBlock(text);
        return el;
      }
      if (pm.doing) {
        paneEl.appendChild(h('div', { class: 'cr-amap-label' }, ['Now']));
        paneEl.appendChild(h('div', { class: 'cr-amap-act' }, [pm.doing]));
      }
      if (pm.error) paneEl.appendChild(h('div', { class: 'cr-amap-hint', role: 'alert' }, ["Couldn't load: " + pm.error]));
      else if (pm.loading) {
        if (pm.messagesTotal) paneEl.appendChild(h('div', { class: 'cr-amap-label' }, ['Messages · ' + pm.messagesTotal]));
        paneEl.appendChild(h('div', { class: 'cr-amap-hint' }, ['Loading…']));
      }
      else {
        if (pm.report) {
          paneEl.appendChild(h('div', { class: 'cr-amap-label' }, ['Final report']));
          paneEl.appendChild(markdown(pm.report, 'cr-amap-text'));
          if (!goto && Array.isArray(detail.steps)) paneEl.appendChild(h('div', { class: 'cr-amap-hint' }, [
            'No location in the main conversation is known for this report.',
          ]));
        }
        if (Array.isArray(detail.steps)) {
          paintSteps(detail, markdown);
        } else {
          paneEl.appendChild(h('div', { class: 'cr-amap-hint' }, ["Searching everything in a session works only on the machine running Bob."]));
          paintPreview(pm, markdown);
        }
      }
      if (pm.prompt) {
        var prompt = h('details', {});
        prompt.appendChild(h('summary', { class: 'cr-amap-label' }, ['Prompt']));
        prompt.appendChild(h('pre', { class: 'cr-outputtext cr-amap-text' }, [pm.prompt]));
        paneEl.appendChild(prompt);
      }
      if (!detail || !Array.isArray(detail.steps)) pm.actions.forEach(function (act) {
        paneEl.appendChild(h('button', { class: 'cr-btn', type: 'button', 'data-act': act.id, onclick: function () {
          open('agent-transcript', { sessionId: sid, agentId: sel });
        } }, [act.label]));
      });
    }

    function paintPreview(pm, markdown) {
      if (pm.messages.length) {
        paneEl.appendChild(h('div', { class: 'cr-amap-label' }, [pm.messages.length < pm.messagesTotal
          ? 'Messages · showing last ' + pm.messages.length + ' of ' + pm.messagesTotal : 'Messages · ' + pm.messagesTotal]));
        pm.messages.forEach(function (msg, i) {
          if (i === pm.reportIndex) return;
          var box = h('div', { class: 'cr-amap-msg' });
          box.appendChild(h('span', { class: 'cr-amap-msg-badge' }, [msg.kind === 'handback' ? 'report' : msg.kind === 'send' ? 'message' : 'text']));
          if (msg.t) box.appendChild(h('span', { class: 'cr-amap-msg-badge' }, [msg.t]));
          box.appendChild(markdown(msg.text || '', 'cr-amap-text'));
          paneEl.appendChild(box);
        });
      }
      if (pm.activity.length) {
        paneEl.appendChild(h('div', { class: 'cr-amap-label' }, ['Recent activity']));
        pm.activity.slice(-10).reverse().forEach(function (act) {
          paneEl.appendChild(h('div', { class: 'cr-amap-act' }, [act.label || act.tool || '']));
        });
      }
      if (!pm.report && !pm.messages.length && !pm.activity.length)
        paneEl.appendChild(h('div', { class: 'cr-amap-hint' }, [pm.emptyText]));
    }

    function reportLocation() {
      // The authoritative id decides it; never another message from the same agent. A
      // report older than the loaded narration page is not locatable from here, so
      // the pane says so instead of jumping to the wrong row (review C3 / B1).
      var key = hit && hit.key;
      var t = hit && hit.at && hit.at.t ? String(hit.at.t) : '';
      var rows = session && session.narrative || [];
      var timeMatch = null;
      for (var i = rows.length - 1; i >= 0; i--) {
        var row = rows[i];
        if (!row.from_agent || row.from_agent.aid !== sel || !row.id) continue;
        if (key && row.id === key) return { kind: 'narration', key: row.id, t: row.t };
        // With no id, a time is used only when it names this agent's own delivered
        // report (a hand-back time), never a mere neighbour in the list.
        if (!key && t && row.t === t) { timeMatch = row; break; }
      }
      // A synthesized narration id can name a delivered report outside the loaded page.
      if (key && key.indexOf('a:' + sel + ':') === 0) return { kind: 'narration', key: key };
      return timeMatch ? { kind: 'narration', key: timeMatch.id, t: timeMatch.t } : null;
    }

    function paintSteps(detail, markdown) {
      var steps = detail.steps, start = detail.from || 0, next = detail.next;
      var total = detail.steps_total, position = hit && hit.at;
      paneEl.appendChild(h('div', { class: 'cr-amap-label' }, ['Transcript']));
      if (!steps.length) paneEl.appendChild(h('div', { class: 'cr-amap-hint' }, ['No transcript steps']));
      if (start || next != null) {
        var pager = h('div', { class: 'cr-amap-pager' }, [
          h('span', { class: 'cr-amap-hint', role: 'status' }, ['Showing steps ' + (start + 1) + ' to ' + (start + steps.length) + ' of ' + total]),
        ]);
        if (start) pager.appendChild(mapButton('Load earlier', 'load-earlier', function () {
          var known = pages[sel] && pages[sel][start];
          requestPage({ from: known == null ? Math.max(0, start - Math.max(1, steps.length)) : known,
            before: start, overlap: new Set(steps.map(function (step) { return step.id; })) });
        }));
        if (next != null) pager.appendChild(mapButton('Load later', 'load-later', function () { requestPage({ from: next }); }));
        paneEl.appendChild(pager);
      }
      steps.forEach(function (step) {
        var match = position && position.step != null && String(position.step) === String(step.id);
        var box = h('div', { class: 'cr-amap-msg' + (match ? ' is-match' : ''), 'data-step': step.id });
        if (step.kind === 'tool') {
          box.appendChild(mapButton(step.label || step.tool || 'Tool call', 'step:' + step.id, function () {
            openCall(step.id, { sid: sid, title: step.tool || 'Tool call', t: step.t, full: true, route: null });
          }));
          if (match && position.snippet) box.appendChild(h('div', { class: 'cr-amap-matchline' }, [
            markedSnippet(position.snippet, position.marks),
          ]));
        } else {
          box.appendChild(h('span', { class: 'cr-amap-msg-badge' }, [step.kind === 'prompt' ? 'Prompt' : 'Message']));
          box.appendChild(markdown(step.text || '', 'cr-amap-text'));
        }
        if (step.t) box.appendChild(h('span', { class: 'cr-amap-msg-badge' }, [step.t]));
        paneEl.appendChild(box);
      });
    }

    function closePane() {
      here = sel;
      paneOpen = false; sel = null; hit = null;
      if (here) hideOverride = false;
      paintMap(); paintPane();
      if (here) focusNode(here, true);
    }

    function requestPage(page) {
      var node = sel && byAid[sel];
      if (!node || closed || !_ctx || typeof _ctx.emit !== 'function') return;
      var seq = seqs[sel] = (seqs[sel] || 0) + 1;
      inflight[sel] = { at: Date.now(), seq: seq, ts: node.ts, page: page };
      var req = { kind: 'agent', sessionId: sid, arg: sel, reply: 'agent-map', seq: seq, full: true };
      if (page.at != null) req.at = page.at;
      if (page.from != null) req.from = page.from;
      _ctx.emit('cr:drill-request', req);
    }

    function maybeFetch() {
      var node = sel && byAid[sel];
      if (!paneNeedsFetch(sel, node, cache, inflight, Date.now())) return;
      var c = cache[sel], f = inflight[sel];
      requestPage(f ? f.page : c ? c.page : {});
    }

    function receivePage(aid, detail, page) {
      if (!Array.isArray(detail.steps)) return detail;
      if (page.before != null) {
        var end = Math.min(detail.steps.length, page.before - detail.from);
        var overlap = detail.steps.findIndex(function (step) { return page.overlap.has(step.id); });
        if (overlap >= 0) end = Math.min(end, overlap);
        if (end < detail.steps.length) detail = Object.assign({}, detail, {
          steps: detail.steps.slice(0, Math.max(0, end)), next: detail.from + Math.max(0, end),
        });
      }
      if (detail.next != null && detail.next > detail.from) {
        (pages[aid] || (pages[aid] = {}))[detail.next] = detail.from;
      }
      return detail;
    }

    function applySession(state) {
      if (closed) return;
      state = state || {};
      if (state.kind === 'agent-detail') {
        if (state.sid !== sid) return;
        var aid = state.aid;
        var f = inflight[aid];
        if (!f || f.seq !== state.seq) return;
        delete inflight[aid];
        var detail = state.error ? { error: String(state.error) } : state.detail;
        if (detail) {
          detail = receivePage(aid, detail, f.page);
          var page = Array.isArray(detail.steps) ? Object.assign({}, f.page, { from: detail.from, at: null }) : f.page;
          cache[aid] = { ts: f.ts, at: Date.now(), seq: f.seq, detail: detail, page: page };
        }
        if (aid === sel) paintPane();
        return;
      }
      var incoming = state.session;
      var incomingSid = state.kind === 'session' ? state.sid : state.sessionId;
      if (incoming && incomingSid && incomingSid !== sid) { close(); return; }
      if (incoming) session = incoming;
      if (state.focus) {
        hideOverride = false;
        pendingFocus = { aid: state.focus, at: state.at, key: state.key };
      }
      paintMap();
      if (pendingFocus && session) {
        var focus = pendingFocus;
        pendingFocus = null;
        setTimeout(function () { if (!closed) selectNode(focus.aid, focus.at, focus.key); }, 0);
        return;
      }
      if (paneKeyNow() !== paneKey) paintPane();
      maybeFetch();
    }

    function onEscape(ctx) {
      if ((ctx && ctx.silent) || !paneOpen) return false;
      closePane();
      return true;
    }

    applySession({ kind: 'session', sid: sid, session: session, focus: payload.focus, at: payload.at, key: payload.key });
    return { backdrop: chrome.backdrop, panel: chrome.panel, update: applySession, wantsSession: true,
      onEscape: onEscape, onClose: function () { closed = true; } };
  }

  // ---------------------------------------------------------------------------
  // registry + public API
  // ---------------------------------------------------------------------------

  var REGISTRY = {
    'claude-login': renderClaudeLogin,
    'model-catalog': renderModelCatalog,
    config: renderConfig,
    flags: renderFlagsList,
    'manage-terminals': renderManageTerminals,
    'terminals-cap': renderManageTerminals, // alias: doc 04's own section title for this dialog
    'directory-picker': renderDirectoryPicker,
    model: renderLadderPicker('model'),
    effort: renderLadderPicker('effort'),
    'fork-lineage': renderForkLineage,
    rename: renderRenameSession,
    'file-diff': renderDrillPopout('diff'),
    'command-output': renderDrillPopout('output'),
    'agent-transcript': renderDrillPopout('agent'),
    'shell-tail': renderDrillPopout('shell'),
    diff: renderDiffPopout,       // generic rich pop-out for a caller that already holds full content
    'run-output': renderRunOutput, // live "Run a command" pane (doc 04 #54) — see REQUIRED ADDITION above
    'narration-diagram': renderNarrationDiagram,
    'agent-map': renderAgentMap,
  };

  window.CR.configSections = CONFIG_SECTIONS;
  window.CR.dialogs = {
    mount: mount,
    open: open,
    configSections: CONFIG_SECTIONS,
    close: close,
    closeSession: closeSession,
    update: update,
    emptyState: emptyState,
    errorState: errorState,
    degraded: degraded,
    toast: toast,
    notificationNudge: notificationNudge,
    showNudgeIfNeeded: showNudgeIfNeeded,
    // providerNoteFor stays: it is the provider-degradation lookup the detail
    // view uses. The rest of the Help dialog's data and builders moved to
    // help_content.py / ext_zzz_help.js (Setup and Help).
    providerNoteFor: providerNoteFor,
    // Setup and Help mounts Config's own blocks instead of copying them.
    // wrappers/litellm are the ExtModels exports (ext_models.js), not this
    // module's; every BLOCK_IDS member is one or the other.
    blocks: {
      openrouterKey: openrouterKeyBlock,
      service: serviceBlock,
      update: updateBlock,
      claudeLogin: claudeLoginBlock,
      tunnel: tunnelSwitchBlock
    },
    // Re-read the open Config dialog after a config write in any tab.
    configChanged: configChanged,
    amapNowLine: amapNowLine,
    // Exposed so a role="dialog" surface built outside this module's own open()/close()
    // (currently: ext_cr_term.js's terminal overlay) can wire the SAME Tab-cycling focus
    // trap every dialog built via open() already gets — instead of forking a second
    // implementation. Returns the untrap cleanup fn, exactly like the internal call site
    // above (open()) uses it.
    trapFocus: trapFocus,
    // Exposed read-only so a dialog that REPAINTS ITSELF ON A TIMER can check it is still the one
    // on screen before re-opening. ext_cr_term.js's _repaintManage waits out the pty reap (a
    // killed pty leaves GET /api/term/list only when the reader thread notices EOF) and then
    // re-lists; without this it would re-open a dialog the user dismissed during that window,
    // because open()'s same-name dedupe only applies while the dialog is still topmost.
    topName: function () { var t = topEntry(); return t ? t.name : null; },
    // The topmost dialog's panel, for tests and the P8 Show me harness.
    topPanel: function () { var t = topEntry(); return t ? t.panel : null; },
    // Exposed so ext_vt.js's own inline model dropdown (ContextBar, a second surface that
    // predates this dialog and is NOT built via open()/REGISTRY) can render the SAME
    // model-update nudge banner instead of forking a second copy — see modelUpdateNotice's
    // own comment above. Loaded lazily by name (window.CR.dialogs.modelUpdateNotice), never
    // called at ext_vt.js's own load time, per this file's load-order guarantee (ext_cr_dialogs
    // sorts before ext_vt — page.py's read_ext()) but also as a defensive habit.
    modelUpdateNotice: modelUpdateNotice
  };
})();

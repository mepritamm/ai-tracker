// Cross-session Plans index (control room "Plans" pill).
//
// The server owns status, status labels, counts, the project list and paging
// (/api/plans); this view only renders what it is sent. It never derives a
// status or a count from timestamps. Live refresh rides the existing
// /api/events stream: ext_cr_boot.js emits `events:v` with the stream's payload.
// While this view is visible it refreshes only when the server's `plans`
// counter moved or a listed session changed, and it patches rows in place
// (the open preview, the loaded pages and the scroll position stay).
//
// Paging (decision 14): the first load is 100 rows; an IntersectionObserver on
// row 70 of the loaded set fetches the next 100 (offset = the server's
// next_offset), with a "loading next 100" row while it is in flight.
//
// Row click (decision 18): expand the plan inline, wide and scrollable from
// the top, with an Open session button (UI.nav 'session', which opens the
// detail view at the session's Plan panel) and the control room's Resume split.
// One row open at a time; a second click (or Enter/Space on the row) closes it.
// Chips and buttons are UI.* primitives; the status chip, revision strip and
// diff are the shared PlanReader (shared.js).
window.CR = window.CR || {};
window.CR.plans = (function () {
  'use strict';

  var PAGE = 100;
  var TRIGGER_ROW = 70; // row 70 of each loaded hundred fetches the next page
  var root = null, ctx = null;
  var rows = [];
  var bySid = {};
  var rowNodes = {};
  var planCounts = { awaiting: 0, replied: 0, building: 0, unknown: 0, all: 0 };
  var projects = [];
  var serverNow = 0;
  var nextOffset = null;
  var pageLoading = false;
  var pageSerial = 0;
  var filterGen = 0;      // bumps on every filter reset; a refresh from an older one is dropped
  var refreshSerial = 0;
  var lastPlansV = null;  // the /api/events `plans` counter last seen
  var previewSerial = 0;
  var viewActive = false;
  var openSid = null;
  var rowObserver = null;
  var sentinel = null;
  var searchTimer = null;
  var mounted = false;
  var filters = { status: '', project: '', q: '', from: '', to: '' };
  var els = {};

  function h(tag, attrs, children) {
    if (window.UI && typeof window.UI.h === 'function') return window.UI.h(tag, attrs, children);
    var node = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (k) {
      if (k === 'class') node.className = attrs[k];
      else if (k === 'html') node.innerHTML = attrs[k];
      else if (k.slice(0, 2) === 'on' && typeof attrs[k] === 'function') {
        node.addEventListener(k.slice(2), attrs[k]);
      } else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) {
        node.setAttribute(k, attrs[k]);
      }
    });
    (children || []).forEach(function (c) {
      if (c == null) return;
      node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return node;
  }

  function clear(node) {
    if (!node) return;
    // innerHTML = '' clears children in a browser and in the test DOM shim;
    // textContent does not resync the shim's child list.
    node.innerHTML = '';
  }

  function nowSec() {
    return serverNow || (Date.now() / 1000);
  }

  function relTime(seconds) {
    try {
      if (ctx && ctx.fmt && typeof ctx.fmt.relTime === 'function') return ctx.fmt.relTime(seconds);
    } catch (e) {}
    var s = Math.max(0, Math.round(Number(seconds) || 0));
    if (s < 60) return s + 's ago';
    if (s < 3600) return Math.floor(s / 60) + 'm ago';
    if (s < 86400) return Math.floor(s / 3600) + 'h ago';
    return Math.floor(s / 86400) + 'd ago';
  }

  function rowStatusChip(status, label) {
    return window.PlanReader.statusChip({ status: status, status_label: label });
  }

  // The control room's own Resume handler set (CR.detail, shared with the
  // detail header), so a Resume here is the Resume you get in the session.
  function resumeSplit(sid, keyPrefix) {
    if (typeof termSplit !== 'function' || typeof termSplitOn !== 'function') return null;
    if (!window.CR.detail || typeof window.CR.detail.resumeHandlers !== 'function') return null;
    var resumable = true;
    try {
      if (typeof termResumable === 'function') resumable = termResumable(sid);
    } catch (e) { resumable = true; }
    var split;
    try {
      // The split widget only adds layout classes; appearance comes from the
      // caller's primaryCls/caretCls. Use the control room's own button class
      // (the same one the detail header and Plan for review panel pass), never
      // an invented name with no CSS — that renders a native, unthemed button.
      split = termSplit({
        key: keyPrefix + sid,
        primaryCls: 'crd-btn crd-btn-solid',
        caretCls: 'crd-btn crd-btn-solid',
        resumable: resumable,
        titles: { resume: 'Resume this session to answer', open: 'Open a terminal to answer' }
      });
      termSplitOn(split, window.CR.detail.resumeHandlers(ctx, sid));
    } catch (e) {
      return null;
    }
    return split;
  }

  function stop(e) { if (e && e.stopPropagation) e.stopPropagation(); }

  function renderChips() {
    if (!els.chips) return;
    clear(els.chips);
    // Chip labels are the view's own short UI words; the row status text
    // comes from the server's status_label, never from here.
    var defs = [
      ['awaiting', 'Awaiting'],
      ['replied', 'Replied'],
      ['building', 'Building'],
      ['', 'All']
    ];
    defs.forEach(function (d) {
      var key = d[0] || 'all';
      var n = planCounts[key] || 0;
      var btn = UI.chip(d[1] + ' ' + n, {
        kind: 'filter',
        class: 'cr-plans-chip',
        pressed: filters.status === d[0],
        onClick: function () {
          try { filters.status = d[0]; load(true); } catch (e) {}
        }
      });
      btn.setAttribute('data-status', key);
      els.chips.appendChild(btn);
    });
  }

  function renderProjects() {
    if (!els.project) return;
    var current = filters.project;
    clear(els.project);
    els.project.appendChild(h('option', { value: '' }, ['All projects']));
    (projects || []).forEach(function (name) {
      els.project.appendChild(h('option', { value: name }, [name]));
    });
    els.project.value = current;
  }

  function rowNode(p) {
    var item = h('div', { class: 'cr-plans-item', 'data-sid': p.sid });
    var row = h('div', {
      class: 'cr-plans-row' + (p.status === 'awaiting' ? ' cr-plans-row--awaiting' : ''),
      role: 'listitem',
      tabindex: '0',
      'aria-expanded': 'false'
    });
    row.appendChild(rowStatusChip(p.status, p.status_label));
    row.appendChild(h('span', { class: 'cr-plans-row-title' }, [p.title || '(untitled plan)']));
    row.appendChild(h('span', { class: 'cr-plans-row-project' }, [p.project || '']));
    var when = h('span', { class: 'cr-plans-row-time' }, [relTime(nowSec() - (p.updated_at || 0))]);
    if (p.updated_at) UI.tooltip(when, new Date(p.updated_at * 1000).toLocaleString());
    row.appendChild(when);
    if (p.status === 'awaiting') {
      var split = resumeSplit(p.sid, 'plans-row:');
      if (split) {
        var wrap = h('span', { class: 'cr-plans-row-resume' }, [split]);
        wrap.addEventListener('click', stop);
        row.appendChild(wrap);
      }
    }
    row.appendChild(h('span', { class: 'cr-plans-caret', 'aria-hidden': 'true' }, ['›']));
    var preview = h('div', { class: 'cr-plans-preview' });
    preview.hidden = true;
    item.appendChild(row);
    item.appendChild(preview);
    row.addEventListener('click', function (e) {
      try {
        if (e && e.target && typeof e.target.closest === 'function' && e.target.closest('.tsplit')) return;
        toggleRow(p.sid);
      } catch (err) {}
    });
    row.addEventListener('keydown', function (e) {
      try {
        if (e && (e.key === 'Enter' || e.key === ' ')) {
          if (e.preventDefault) e.preventDefault();
          toggleRow(p.sid);
        }
      } catch (err) {}
    });
    rowNodes[p.sid] = { item: item, row: row, preview: preview };
    return item;
  }

  function findRowNode(sid) {
    if (rowNodes[sid]) return rowNodes[sid];
    if (!els.list || typeof els.list.querySelectorAll !== 'function') return null;
    var nodes = els.list.querySelectorAll('.cr-plans-item');
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].getAttribute && nodes[i].getAttribute('data-sid') === sid) return rowNodes[sid] || null;
    }
    return null;
  }

  function appendRows(list) {
    if (!els.list) return;
    (list || []).forEach(function (p) {
      els.list.appendChild(rowNode(p));
    });
  }

  function showLoadingRow(initial) {
    if (!els.list) return;
    hideLoadingRow();
    els.more = h('div', { class: 'cr-plans-more', role: 'status' },
      [initial ? 'Loading plans…' : 'loading next 100']);
    els.list.appendChild(els.more);
  }

  function hideLoadingRow() {
    if (els.more && els.more.parentNode) els.more.parentNode.removeChild(els.more);
    els.more = null;
  }

  function renderEmpty(text) {
    if (!els.list) return;
    hideLoadingRow();
    clear(els.list);
    rowNodes = {};
    els.list.appendChild(h('div', { class: 'cr-plans-empty' }, [text]));
  }

  function armObserver() {
    if (typeof IntersectionObserver !== 'function' || !els.list) return;
    // The view slot is the one page-level scroller (ext_plans.css), so row 70
    // is observed against it, never against the inner list. The rootMargin is
    // the sticky filter bar's height, so the sentinel fires as it clears the
    // bar rather than behind it.
    var slot = els.scroller || els.list;
    var margin = (els.head && els.head.offsetHeight ? Math.round(els.head.offsetHeight) : 0) + 'px';
    if (rowObserver) {
      try { rowObserver.disconnect(); } catch (e) {}
      rowObserver = null;
    }
    try {
      rowObserver = new IntersectionObserver(function (entries) {
        try {
          (entries || []).forEach(function (en) {
            if (en && en.isIntersecting && nextOffset != null && !pageLoading) load(false);
          });
        } catch (e) {}
      }, { root: slot, rootMargin: margin, threshold: 0 });
    } catch (e) {
      rowObserver = null;
      return;
    }
    if (sentinel) {
      try { rowObserver.unobserve(sentinel); } catch (e) {}
      sentinel = null;
    }
    if (nextOffset == null) return;
    var idx = rows.length - (PAGE - TRIGGER_ROW) - 1;
    if (idx < 0) return;
    var nodes = els.list.querySelectorAll('.cr-plans-row');
    var target = nodes[idx];
    if (target) {
      sentinel = target;
      try { rowObserver.observe(target); } catch (e) {}
    }
  }

  function closePreview() {
    previewSerial++;
    if (openSid && rowNodes[openSid]) {
      var n = rowNodes[openSid];
      n.preview.hidden = true;
      clear(n.preview);
      n.row.classList.remove('cr-plans-row--open');
      n.row.setAttribute('aria-expanded', 'false');
    }
    openSid = null;
  }

  function toggleRow(sid) {
    if (openSid === sid) { closePreview(); return; }
    closePreview();
    var nodes = findRowNode(sid);
    if (!nodes) return;
    openSid = sid;
    nodes.row.classList.add('cr-plans-row--open');
    nodes.row.setAttribute('aria-expanded', 'true');
    nodes.preview.hidden = false;
    clear(nodes.preview);
    nodes.preview.appendChild(h('div', { class: 'cr-plans-loading' }, ['Loading plan…']));
    var token = ++previewSerial;
    fetch('/api/plan?id=' + encodeURIComponent(sid))
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (data) {
        if (token !== previewSerial || openSid !== sid) return;
        renderPreview(nodes, data && data.plan);
      })
      .catch(function () {
        if (token !== previewSerial || openSid !== sid) return;
        clear(nodes.preview);
        nodes.preview.appendChild(h('div', { class: 'cr-plans-empty' }, ['Plan unavailable.']));
      });
  }

  // Keep the expanded row's top just under the sticky filter bar: the preview
  // flows in the page (it is not a second scroller), so the reader starts at
  // the plan's first line.
  function scrollToRowTop(nodes) {
    var slot = els.scroller;
    if (!slot || !nodes || !nodes.item) return;
    var headH = (els.head && els.head.offsetHeight) || 0;
    try {
      if (typeof nodes.item.getBoundingClientRect === 'function' &&
          typeof slot.getBoundingClientRect === 'function' &&
          typeof slot.scrollTop === 'number') {
        var delta = nodes.item.getBoundingClientRect().top -
          slot.getBoundingClientRect().top - headH;
        slot.scrollTop = Math.max(0, (slot.scrollTop || 0) + delta);
        return;
      }
      if (typeof nodes.item.offsetTop === 'number' && typeof slot.scrollTop === 'number') {
        slot.scrollTop = Math.max(0, nodes.item.offsetTop - headH);
      }
    } catch (e) {}
  }

  function renderPreview(nodes, plan) {
    clear(nodes.preview);
    if (!plan) {
      nodes.preview.appendChild(h('div', { class: 'cr-plans-empty' }, ['Plan unavailable.']));
      return;
    }
    var head = h('div', { class: 'cr-plans-preview-head' });
    head.appendChild(rowStatusChip(plan.status, plan.status_label));
    head.appendChild(h('span', { class: 'cr-plans-preview-title' }, [plan.title || '(untitled plan)']));
    nodes.preview.appendChild(head);
    if (plan.edited_outside) {
      nodes.preview.appendChild(h('div', { class: 'planflag' },
        ['edited outside the session' + (plan.edited_outside_at
          ? ' (' + relTime(nowSec() - plan.edited_outside_at) + ')' : '')]));
    }
    var body = h('div', { class: 'plan-body cr-plans-preview-body' });
    var text = plan.body == null ? '' : String(plan.body);
    try {
      body.innerHTML = (typeof mdBlock === 'function') ? mdBlock(text) : UI.esc(text);
    } catch (e) {
      body.textContent = text;
    }
    nodes.preview.appendChild(body);

    if (window.PlanReader.revisions(plan).length) {
      var strip = h('div', { class: 'planrevs', role: 'group', 'aria-label': 'Plan revisions' });
      var diff = h('pre', { class: 'plandiff cr-plans-rev-body' });
      diff.hidden = true;
      window.PlanReader.renderRevisions(plan, plan.sid || openSid, nowSec(), {
        el: strip,
        onPick: function (n) {
          try { showRevision(plan, n, diff); } catch (err) {}
        }
      });
      nodes.preview.appendChild(strip);
      nodes.preview.appendChild(diff);
    }

    var actions = h('div', { class: 'cr-plans-preview-actions' });
    var split = resumeSplit(plan.sid || openSid, 'plans-preview:');
    if (split) actions.appendChild(split);
    actions.appendChild(UI.button('Open session', {
      kind: 'solid', size: 'sm', class: 'cr-plans-open-session',
      onClick: function (e) {
        try { stop(e); openSession(plan.sid || openSid); } catch (err) {}
      }
    }));
    nodes.preview.appendChild(actions);
    if (plan.path) {
      nodes.preview.appendChild(h('div', { class: 'planfile' },
        [h('span', { class: 'planpath' }, [plan.path])]));
    }
    scrollToRowTop(nodes);
  }

  function showRevision(plan, n, diff) {
    var sid = plan.sid || openSid;
    var token = ++previewSerial;
    window.PlanReader.fetchRevision(sid, n, plan.updated_at, true)
      .then(function (data) {
        if (token !== previewSerial) return;
        diff.hidden = false;
        if (!data || data.error) { diff.textContent = 'Revision unavailable.'; return; }
        diff.textContent = data.diff || data.body || 'No body for this revision.';
      });
  }

  // Cross-view navigation goes through UI.nav only: the 'session' target opens
  // the detail view and brings its Plan for review panel into view.
  function openSession(sid) {
    if (sid) UI.nav.open('session', { id: sid, panel: 'agentplan' });
  }

  function plansUrl(offset) {
    return '/api/plans?offset=' + encodeURIComponent(offset) + '&limit=' + PAGE +
      (filters.status ? '&status=' + encodeURIComponent(filters.status) : '') +
      (filters.project ? '&project=' + encodeURIComponent(filters.project) : '') +
      (filters.q ? '&q=' + encodeURIComponent(filters.q) : '') +
      (filters.from ? '&from=' + encodeURIComponent(filters.from) : '') +
      (filters.to ? '&to=' + encodeURIComponent(filters.to) : '');
  }

  // Live refresh: refetch offset 0 and patch it into what is loaded. Known rows are
  // updated in place (the open one keeps its preview), new ones are prepended; later
  // pages, next_offset and the scroll position are left alone.
  function refreshRows() {
    if (!root || !els.list) return;
    var token = ++refreshSerial;
    var gen = filterGen;
    fetch(plansUrl(0))
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (data) {
        if (token !== refreshSerial || gen !== filterGen) return;
        if (!data || !Array.isArray(data.plans)) return;
        serverNow = Number(data.now) || serverNow;
        planCounts = data.counts || planCounts;
        projects = Array.isArray(data.projects) ? data.projects : projects;
        var list = els.list;
        var scrollEl = els.scroller || list;
        var top = scrollEl.scrollTop || 0, height = scrollEl.scrollHeight || 0;
        var fresh = [];
        data.plans.forEach(function (p) {
          if (!p || !p.sid) return;
          if (!bySid[p.sid]) { fresh.push(p); return; }
          bySid[p.sid] = p;
          for (var i = 0; i < rows.length; i++) if (rows[i].sid === p.sid) { rows[i] = p; break; }
          var old = rowNodes[p.sid];
          if (!old || !old.item || !old.item.parentNode) return;
          var item = rowNode(p);
          if (p.sid === openSid) {
            // Keep the open preview: swap only the row line.
            var row = rowNodes[p.sid].row;
            row.classList.add('cr-plans-row--open');
            row.setAttribute('aria-expanded', 'true');
            old.item.replaceChild(row, old.row);
            rowNodes[p.sid] = { item: old.item, row: row, preview: old.preview };
          } else {
            old.item.parentNode.replaceChild(item, old.item);
          }
        });
        if (fresh.length) {
          if (!rows.length) clear(list);
          var first = list.firstChild || null;
          fresh.forEach(function (p) {
            bySid[p.sid] = p;
            list.insertBefore(rowNode(p), first);
          });
          rows = fresh.concat(rows);
        }
        renderChips();
        renderProjects();
        if (top > 0) scrollEl.scrollTop = top + Math.max(0, (scrollEl.scrollHeight || 0) - height);
      })
      .catch(function () {});
  }

  function onEvents(data) {
    var pv = data && data.plans;
    var plansMoved = pv == null || pv !== lastPlansV;
    if (pv != null) lastPlansV = pv;
    if (!viewActive) return;
    var listed = !!(data && Array.isArray(data.sessions) &&
      data.sessions.some(function (sid) { return !!bySid[sid]; }));
    if (plansMoved || listed) refreshRows();
  }

  function load(reset) {
    if (!root) return;
    if (reset !== false) reset = true;
    if (reset) {
      // Invalidate any in-flight page; a filter change starts a fresh list.
      pageSerial++;
      filterGen++;
      pageLoading = false;
      rows = [];
      bySid = {};
      rowNodes = {};
      nextOffset = null;
      closePreview();
      if (rowObserver) {
        try { rowObserver.disconnect(); } catch (e) {}
        rowObserver = null;
      }
      sentinel = null;
      if (els.list) clear(els.list);
    }
    if (pageLoading) return;
    if (!reset && nextOffset == null) return;
    var offset = reset ? 0 : nextOffset;
    var token = ++pageSerial;
    pageLoading = true;
    showLoadingRow(reset);
    fetch(plansUrl(offset))
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (data) {
        if (token !== pageSerial) return;
        pageLoading = false;
        hideLoadingRow();
        if (!data || !Array.isArray(data.plans)) {
          if (reset) renderEmpty('Plans unavailable.');
          return;
        }
        serverNow = Number(data.now) || serverNow;
        planCounts = data.counts || planCounts;
        projects = Array.isArray(data.projects) ? data.projects : projects;
        nextOffset = (data.next_offset == null ? null : data.next_offset);
        var added = [];
        data.plans.forEach(function (p) {
          if (!p || !p.sid || bySid[p.sid]) return;
          bySid[p.sid] = p;
          rows.push(p);
          added.push(p);
        });
        renderChips();
        renderProjects();
        if (reset && els.list) clear(els.list);
        appendRows(added);
        if (!rows.length) renderEmpty('No plans match.');
        armObserver();
      })
      .catch(function () {
        if (token !== pageSerial) return;
        pageLoading = false;
        hideLoadingRow();
        if (reset) renderEmpty('Plans unavailable.');
      });
  }

  function build() {
    if (!root) return;
    clear(root);
    rowNodes = {};
    var page = h('div', { class: 'cr-plans' });
    var head = h('div', { class: 'cr-plans-head' });
    els.head = head;
    head.appendChild(h('h1', { class: 'cr-plans-heading' }, ['Plans']));
    var bar = h('div', { class: 'cr-plans-filters' });

    els.chips = h('div', { class: 'cr-plans-chips', role: 'group', 'aria-label': 'Plan status' });
    bar.appendChild(els.chips);

    var projectLabel = h('label', { class: 'cr-plans-field' }, ['Project ']);
    els.project = h('select', { class: 'cr-plans-select', 'aria-label': 'Project' });
    els.project.addEventListener('change', function () {
      try { filters.project = els.project.value || ''; load(true); } catch (e) {}
    });
    projectLabel.appendChild(els.project);
    bar.appendChild(projectLabel);

    var searchLabel = h('label', { class: 'cr-plans-field cr-plans-field--search' }, ['Search ']);
    els.search = UI.input({
      kind: 'search', class: 'cr-plans-search', placeholder: 'Search plans…',
      ariaLabel: 'Search plans', value: filters.q,
      onInput: function (typed) {
        try {
          var value = els.search && els.search.value != null ? els.search.value : typed;
          if (searchTimer) clearTimeout(searchTimer);
          searchTimer = setTimeout(function () { filters.q = value; load(true); }, 250);
        } catch (e) {}
      }
    });
    searchLabel.appendChild(els.search);
    bar.appendChild(searchLabel);

    var fromLabel = h('label', { class: 'cr-plans-field' }, ['From ']);
    els.from = h('input', { type: 'date', class: 'cr-plans-date', 'aria-label': 'From date', value: filters.from });
    els.from.addEventListener('change', function () {
      try { filters.from = els.from.value || ''; load(true); } catch (e) {}
    });
    fromLabel.appendChild(els.from);
    bar.appendChild(fromLabel);

    var toLabel = h('label', { class: 'cr-plans-field' }, ['To ']);
    els.to = h('input', { type: 'date', class: 'cr-plans-date', 'aria-label': 'To date', value: filters.to });
    els.to.addEventListener('change', function () {
      try { filters.to = els.to.value || ''; load(true); } catch (e) {}
    });
    toLabel.appendChild(els.to);
    bar.appendChild(toLabel);

    head.appendChild(bar);
    page.appendChild(head);
    els.list = h('div', { class: 'cr-plans-list', role: 'list', 'aria-label': 'Plans' });
    page.appendChild(els.list);
    root.appendChild(page);
    renderChips();
    renderProjects();
  }

  function mount(node, context) {
    root = node;
    els.scroller = node; // the view slot is the one page-level scroller
    ctx = context || null;
    build();
    if (mounted) return;
    mounted = true;
    if (ctx && typeof ctx.on === 'function') {
      ctx.on('view:changed', function (p) {
        try {
          viewActive = !!(p && p.view === 'plans');
          if (!viewActive) closePreview();
        } catch (e) {}
      });
      ctx.on('events:v', function (data) {
        try { onEvents(data); } catch (e) {}
      });
    }
  }

  return { mount: mount, load: load, openSession: openSession };
})();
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
// the top, with an Open session button (detail view, scrolled to the session's
// Plan panel) and the shared Resume split. One row open at a time; Esc or a
// second click closes it.
window.CR = window.CR || {};
window.CR.plans = (function () {
  'use strict';

  var PAGE = 100;
  var TRIGGER_ROW = 70; // row 70 of each loaded hundred fetches the next page
  var root = null, ctx = null;
  var rows = [];
  var bySid = {};
  var rowNodes = {};
  var counts = { awaiting: 0, replied: 0, building: 0, unknown: 0, all: 0 };
  var projects = [];
  var serverNow = 0;
  var nextOffset = null;
  var loading = false;
  var serial = 0;
  var filterGen = 0;      // bumps on every filter reset; a refresh from an older one is dropped
  var refreshSerial = 0;
  var lastPlansV = null;  // the /api/events `plans` counter last seen
  var previewSerial = 0;
  var active = false;
  var openSid = null;
  var observer = null;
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

  function statusChip(status, label) {
    return h('span', { class: 'planchip', 'data-status': status || 'unknown' }, [label || '—']);
  }

  function resumeSplit(sid, keyPrefix) {
    if (typeof termSplit !== 'function' || typeof termSplitOn !== 'function') return null;
    if (!window.ExtLaunch || typeof window.ExtLaunch.resumeHandlers !== 'function') return null;
    var resumable = true;
    try {
      if (typeof termResumable === 'function') resumable = termResumable(sid);
    } catch (e) { resumable = true; }
    var split;
    try {
      split = termSplit({
        key: keyPrefix + sid,
        primaryCls: 'cr-plans-resume-btn',
        caretCls: 'cr-plans-resume-btn',
        resumable: resumable,
        titles: { resume: 'Resume this session to answer', open: 'Open a terminal to answer' }
      });
      termSplitOn(split, window.ExtLaunch.resumeHandlers(sid));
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
      var n = counts[key] || 0;
      var btn = h('button', {
        type: 'button',
        class: 'cr-plans-chip' + (filters.status === d[0] ? ' cr-plans-chip--active' : ''),
        'data-status': key,
        'aria-pressed': filters.status === d[0] ? 'true' : 'false'
      }, [d[1] + ' ' + n]);
      btn.addEventListener('click', function () {
        try { filters.status = d[0]; load(true); } catch (e) {}
      });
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
    row.appendChild(statusChip(p.status, p.status_label));
    row.appendChild(h('span', { class: 'cr-plans-row-title' }, [p.title || '(untitled plan)']));
    row.appendChild(h('span', { class: 'cr-plans-row-project' }, [p.project || '']));
    row.appendChild(h('span', {
      class: 'cr-plans-row-time',
      title: p.updated_at ? new Date(p.updated_at * 1000).toLocaleString() : ''
    }, [relTime(nowSec() - (p.updated_at || 0))]));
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
    if (!observer) {
      try {
        observer = new IntersectionObserver(function (entries) {
          try {
            (entries || []).forEach(function (en) {
              if (en && en.isIntersecting && nextOffset != null && !loading) load(false);
            });
          } catch (e) {}
        }, { root: els.list, rootMargin: '0px', threshold: 0 });
      } catch (e) {
        observer = null;
        return;
      }
    }
    if (sentinel) {
      try { observer.unobserve(sentinel); } catch (e) {}
      sentinel = null;
    }
    if (nextOffset == null) return;
    var idx = rows.length - (PAGE - TRIGGER_ROW) - 1;
    if (idx < 0) return;
    var nodes = els.list.querySelectorAll('.cr-plans-row');
    var target = nodes[idx];
    if (target) {
      sentinel = target;
      try { observer.observe(target); } catch (e) {}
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

  function renderPreview(nodes, plan) {
    clear(nodes.preview);
    if (!plan) {
      nodes.preview.appendChild(h('div', { class: 'cr-plans-empty' }, ['Plan unavailable.']));
      return;
    }
    var head = h('div', { class: 'cr-plans-preview-head' });
    head.appendChild(statusChip(plan.status, plan.status_label));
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
      body.innerHTML = (typeof mdBlock === 'function') ? mdBlock(text) : text;
    } catch (e) {
      body.textContent = text;
    }
    body.scrollTop = 0;
    nodes.preview.appendChild(body);

    var revs = Array.isArray(plan.revisions) ? plan.revisions : [];
    if (revs.length) {
      var strip = h('div', { class: 'planrevs' });
      strip.appendChild(h('span', { class: 'revlbl' }, ['Revisions']));
      var diff = h('pre', { class: 'plandiff cr-plans-rev-body' });
      diff.hidden = true;
      revs.forEach(function (r) {
        var b = h('button', {
          type: 'button',
          class: 'planrev' + (r.by === 'outside' ? ' outside' : ''),
          'data-rev': String(r.n)
        }, ['v' + r.n + ' ' + (r.tool || '')]);
        b.addEventListener('click', function (e) {
          try { stop(e); showRevision(plan, r.n, diff, strip); } catch (err) {}
        });
        strip.appendChild(b);
      });
      nodes.preview.appendChild(strip);
      nodes.preview.appendChild(diff);
    }

    var actions = h('div', { class: 'cr-plans-preview-actions' });
    var split = resumeSplit(plan.sid || openSid, 'plans-preview:');
    if (split) actions.appendChild(split);
    var open = h('button', { type: 'button', class: 'cr-plans-open-session' }, ['Open session']);
    open.addEventListener('click', function (e) {
      try { stop(e); openSession(plan.sid || openSid); } catch (err) {}
    });
    actions.appendChild(open);
    nodes.preview.appendChild(actions);
    if (plan.path) {
      nodes.preview.appendChild(h('div', { class: 'planfile' },
        [h('span', { class: 'planpath' }, [plan.path])]));
    }
  }

  function showRevision(plan, n, diff, strip) {
    var sid = plan.sid || openSid;
    var token = ++previewSerial;
    fetch('/api/plan?id=' + encodeURIComponent(sid) + '&rev=' + encodeURIComponent(n))
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (data) {
        if (token !== previewSerial) return;
        if (!data) { diff.hidden = false; diff.textContent = 'Revision unavailable.'; return; }
        diff.hidden = false;
        diff.textContent = data.diff || data.body || 'No body for this revision.';
        Array.prototype.forEach.call(strip.querySelectorAll('.planrev'), function (b) {
          b.classList.toggle('sel', b.getAttribute('data-rev') === String(n));
        });
      })
      .catch(function () {
        if (token !== previewSerial) return;
        diff.hidden = false;
        diff.textContent = 'Revision unavailable.';
      });
  }

  function openSession(sid) {
    if (ctx && typeof ctx.go === 'function') ctx.go('detail', sid);
    // The detail view renders after its fetch; wait briefly for the Plan panel
    // (the control-room agentplan panel) and scroll it into view. Bounded, one
    // shot per click — not a poller.
    var tries = 0;
    function findPlanPanel() {
      var host = null, panel = null;
      try { host = document.getElementById('cr-view-detail'); } catch (e) { host = null; }
      if (host && typeof host.querySelector === 'function') {
        try { panel = host.querySelector('[data-panel="agentplan"]'); } catch (e) { panel = null; }
      }
      if (!panel && typeof document.querySelector === 'function') {
        try { panel = document.querySelector('#cr-view-detail [data-panel="agentplan"]'); } catch (e) { panel = null; }
      }
      if (panel && typeof panel.scrollIntoView === 'function') {
        try { panel.scrollIntoView({ block: 'start' }); } catch (e) {}
        return;
      }
      if (++tries < 30) {
        try { setTimeout(findPlanPanel, 100); } catch (e) {}
      }
    }
    findPlanPanel();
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
        counts = data.counts || counts;
        projects = Array.isArray(data.projects) ? data.projects : projects;
        var list = els.list;
        var top = list.scrollTop || 0, height = list.scrollHeight || 0;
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
        if (top > 0) list.scrollTop = top + Math.max(0, (list.scrollHeight || 0) - height);
      })
      .catch(function () {});
  }

  function onEvents(data) {
    var pv = data && data.plans;
    var plansMoved = pv == null || pv !== lastPlansV;
    if (pv != null) lastPlansV = pv;
    if (!active) return;
    var listed = !!(data && Array.isArray(data.sessions) &&
      data.sessions.some(function (sid) { return !!bySid[sid]; }));
    if (plansMoved || listed) refreshRows();
  }

  function load(reset) {
    if (!root) return;
    if (reset !== false) reset = true;
    if (reset) {
      // Invalidate any in-flight page; a filter change starts a fresh list.
      serial++;
      filterGen++;
      loading = false;
      rows = [];
      bySid = {};
      rowNodes = {};
      nextOffset = null;
      closePreview();
      if (observer) {
        try { observer.disconnect(); } catch (e) {}
        observer = null;
      }
      sentinel = null;
      if (els.list) clear(els.list);
    }
    if (loading) return;
    if (!reset && nextOffset == null) return;
    var offset = reset ? 0 : nextOffset;
    var token = ++serial;
    loading = true;
    showLoadingRow(reset);
    fetch(plansUrl(offset))
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (data) {
        if (token !== serial) return;
        loading = false;
        hideLoadingRow();
        if (!data || !Array.isArray(data.plans)) {
          if (reset) renderEmpty('Plans unavailable.');
          return;
        }
        serverNow = Number(data.now) || serverNow;
        counts = data.counts || counts;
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
        if (token !== serial) return;
        loading = false;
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
    els.search = h('input', {
      type: 'search', class: 'cr-plans-search', placeholder: 'Search plans…',
      'aria-label': 'Search plans', value: filters.q
    });
    els.search.addEventListener('input', function () {
      try {
        var value = els.search.value;
        if (searchTimer) clearTimeout(searchTimer);
        searchTimer = setTimeout(function () { filters.q = value; load(true); }, 250);
      } catch (e) {}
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
    ctx = context || null;
    build();
    if (mounted) return;
    mounted = true;
    if (ctx && typeof ctx.on === 'function') {
      ctx.on('view:changed', function (p) {
        try {
          active = !!(p && p.view === 'plans');
          if (!active) closePreview();
        } catch (e) {}
      });
      ctx.on('events:v', function (data) {
        try { onEvents(data); } catch (e) {}
      });
    }
    if (typeof document !== 'undefined' && document.addEventListener) {
      document.addEventListener('keydown', function (e) {
        try {
          if (e && e.key === 'Escape' && openSid) closePreview();
        } catch (err) {}
      });
    }
  }

  return { mount: mount, load: load, openSession: openSession };
})();
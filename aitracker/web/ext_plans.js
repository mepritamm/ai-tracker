// Cross-session Plans view (control room "Plans" pill): two tabs, Plans and
// Artifacts, over one index implementation (makeIndex).
//
// The server owns status, status labels, counts, the project list, paging and
// totals (/api/plans, /api/artifacts, /api/plans/counts); this view only
// renders what it is sent. It never derives a status or a count from
// timestamps or from /api/list rows. Live refresh rides the existing
// /api/events stream: ext_cr_boot.js emits `events:v` with the stream's
// payload; each tab refreshes only when the server counter it reads moved (or
// a listed session changed), and only while that tab is shown.
//
// Paging (decision 14): the first load is 100 rows; an IntersectionObserver on
// row 70 of the loaded set fetches the next 100 (offset = the server's
// next_offset), with a "loading next 100" row while it is in flight.
//
// Row click (decision 18): expand inline, with an Open session button (UI.nav
// 'session') and the control room's Resume split. The Plans tab preview shows
// the plan and, under it, the shared PlanReader artifacts section; the
// Artifacts tab preview shows the session's artifact list with Open and Copy.
// One row open at a time; a second click (or Enter/Space on the row) closes it.
// Chips and buttons are UI.* primitives; the status chip, revision strip and
// diff are the shared PlanReader (shared.js).
window.CR = window.CR || {};
window.CR.plans = (function () {
  'use strict';

  var PAGE = 100;
  var TRIGGER_ROW = 70; // row 70 of each loaded hundred fetches the next page
  var TABS = [
    { id: 'plans', url: '/api/plans', listKey: 'plans' },
    { id: 'artifacts', url: '/api/artifacts', listKey: 'artifacts' }
  ];

  var root = null, ctx = null;
  var els = {};
  var planIndices = {};
  var activeTab = 'plans';
  var tabTotals = null;
  var mounted = false;
  var viewActive = false;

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

  // Cross-view navigation goes through UI.nav only.
  function openSession(sid, hasPlan) {
    if (!sid) return;
    if (hasPlan === false) { UI.nav.open('session', { id: sid }); return; }
    UI.nav.open('session', { id: sid, panel: 'agentplan' });
  }

  // Keep the expanded row's top just under the sticky filter bar: the preview
  // flows in the page (it is not a second scroller), so the reader starts at
  // the plan's (or list's) first line.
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

  function newestArtifact(row) {
    var list = (row && Array.isArray(row.artifacts)) ? row.artifacts : [];
    return list.length ? list[0] : null;
  }

  // ---- one index (the Plans tab and the Artifacts tab are two instances) ----
  function makeIndex(cfg) {
    var index = {
      rows: [], bySid: {}, rowNodes: {},
      counts: cfg.id === 'plans' ? { awaiting: 0, replied: 0, building: 0, unknown: 0, all: 0 } : null,
      projects: [], serverNow: 0, nextOffset: null, note: '',
      pageLoading: false, pageSerial: 0,
      filterGen: 0,       // bumps on every filter reset; an older refresh is dropped
      refreshSerial: 0,
      lastEventsV: null,  // this tab's /api/events counter last seen
      previewSerial: 0,
      openSid: null,
      loaded: false,
      rowObserver: null, sentinel: null,
      searchTimer: null,
      visible: false,
      filters: { status: '', project: '', q: '', from: '', to: '' },
      els: {}
    };

    function nowSec() {
      return index.serverNow || (Date.now() / 1000);
    }

    function renderChips() {
      if (!index.els.chips) return;
      clear(index.els.chips);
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
        var n = index.counts[key] || 0;
        var btn = UI.chip(d[1] + ' ' + n, {
          kind: 'filter',
          class: 'cr-plans-chip',
          pressed: index.filters.status === d[0],
          onClick: function () {
            try { index.filters.status = d[0]; load(true); } catch (e) {}
          }
        });
        btn.setAttribute('data-status', key);
        index.els.chips.appendChild(btn);
      });
    }

    function renderProjects() {
      if (!index.els.project) return;
      var current = index.filters.project;
      clear(index.els.project);
      index.els.project.appendChild(h('option', { value: '' }, ['All projects']));
      (index.projects || []).forEach(function (name) {
        index.els.project.appendChild(h('option', { value: name }, [name]));
      });
      index.els.project.value = current;
    }

    function planRowNode(p) {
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
      return wireRow(item, row, p.sid);
    }

    function artifactRowNode(p) {
      var item = h('div', { class: 'cr-plans-item', 'data-sid': p.sid });
      var row = h('div', {
        class: 'cr-plans-row',
        role: 'listitem',
        tabindex: '0',
        'aria-expanded': 'false'
      });
      row.appendChild(UI.chip((p.artifacts_n || 0) + ' artifacts',
        { tone: 'scope', class: 'cr-plans-artn' }));
      row.appendChild(h('span', { class: 'cr-plans-row-title' }, [p.title || '(untitled session)']));
      row.appendChild(h('span', { class: 'cr-plans-row-project' }, [p.project || '']));
      var newest = newestArtifact(p);
      if (newest) {
        row.appendChild(h('span', { class: 'cr-plans-row-art' },
          [newest.title || newest.slug || newest.url]));
      }
      if (p.has_plan) row.appendChild(UI.chip('Plan', { tone: 'meta', class: 'cr-plans-hasplan' }));
      if (p.live) row.appendChild(UI.dot('working', { class: 'cr-plans-live', pulse: true }));
      var when = h('span', { class: 'cr-plans-row-time' }, [relTime(nowSec() - (p.updated_at || 0))]);
      if (p.updated_at) UI.tooltip(when, new Date(p.updated_at * 1000).toLocaleString());
      row.appendChild(when);
      row.appendChild(h('span', { class: 'cr-plans-caret', 'aria-hidden': 'true' }, ['›']));
      return wireRow(item, row, p.sid);
    }

    function wireRow(item, row, sid) {
      var preview = h('div', { class: 'cr-plans-preview' });
      preview.hidden = true;
      item.appendChild(row);
      item.appendChild(preview);
      row.addEventListener('click', function (e) {
        try {
          if (e && e.target && typeof e.target.closest === 'function' && e.target.closest('.tsplit')) return;
          toggleRow(sid);
        } catch (err) {}
      });
      row.addEventListener('keydown', function (e) {
        try {
          if (e && (e.key === 'Enter' || e.key === ' ')) {
            if (e.preventDefault) e.preventDefault();
            toggleRow(sid);
          }
        } catch (err) {}
      });
      index.rowNodes[sid] = { item: item, row: row, preview: preview };
      return item;
    }

    function findRowNode(sid) {
      if (index.rowNodes[sid]) return index.rowNodes[sid];
      return null;
    }

    function appendRows(list) {
      if (!index.els.list) return;
      (list || []).forEach(function (p) {
        index.els.list.appendChild(rowNode(p));
      });
    }

    function showLoadingRow(initial) {
      if (!index.els.list) return;
      hideLoadingRow();
      index.els.more = h('div', { class: 'cr-plans-more', role: 'status' },
        [initial ? (cfg.id === 'plans' ? 'Loading plans…' : 'Loading artifacts…') : 'loading next 100']);
      index.els.list.appendChild(index.els.more);
    }

    function hideLoadingRow() {
      if (index.els.more && index.els.more.parentNode) {
        index.els.more.parentNode.removeChild(index.els.more);
      }
      index.els.more = null;
    }

    function renderEmpty(text, note) {
      if (!index.els.list) return;
      hideLoadingRow();
      clear(index.els.list);
      index.rowNodes = {};
      var node = h('div', { class: 'cr-plans-empty' }, [text]);
      if (note) node.appendChild(h('div', { class: 'cr-plans-note' }, [note]));
      index.els.list.appendChild(node);
    }

    function armObserver() {
      if (typeof IntersectionObserver !== 'function' || !index.els.list) return;
      // The view slot is the one page-level scroller (ext_plans.css), so row 70
      // is observed against it, never against the inner list. The rootMargin is
      // the sticky filter bar's height, so the sentinel fires as it clears the
      // bar rather than behind it.
      var slot = els.scroller || index.els.list;
      var margin = (els.head && els.head.offsetHeight ? Math.round(els.head.offsetHeight) : 0) + 'px';
      if (index.rowObserver) {
        try { index.rowObserver.disconnect(); } catch (e) {}
        index.rowObserver = null;
      }
      try {
        index.rowObserver = new IntersectionObserver(function (entries) {
          try {
            (entries || []).forEach(function (en) {
              if (en && en.isIntersecting && index.nextOffset != null && !index.pageLoading) load(false);
            });
          } catch (e) {}
        }, { root: slot, rootMargin: margin, threshold: 0 });
      } catch (e) {
        index.rowObserver = null;
        return;
      }
      if (index.sentinel) {
        try { index.rowObserver.unobserve(index.sentinel); } catch (e) {}
        index.sentinel = null;
      }
      if (!index.visible || index.nextOffset == null) return;
      var rows = index.rows;
      var idx = rows.length - (PAGE - TRIGGER_ROW) - 1;
      if (idx < 0) return;
      var nodes = index.els.list.querySelectorAll('.cr-plans-row');
      var target = nodes[idx];
      if (target) {
        index.sentinel = target;
        try { index.rowObserver.observe(target); } catch (e) {}
      }
    }

    function closePreview() {
      index.previewSerial++;
      if (index.openSid && index.rowNodes[index.openSid]) {
        var n = index.rowNodes[index.openSid];
        n.preview.hidden = true;
        clear(n.preview);
        n.row.classList.remove('cr-plans-row--open');
        n.row.setAttribute('aria-expanded', 'false');
      }
      index.openSid = null;
    }

    function toggleRow(sid) {
      if (index.openSid === sid) { closePreview(); return; }
      closePreview();
      var nodes = findRowNode(sid);
      if (!nodes) return;
      index.openSid = sid;
      nodes.row.classList.add('cr-plans-row--open');
      nodes.row.setAttribute('aria-expanded', 'true');
      nodes.preview.hidden = false;
      clear(nodes.preview);
      nodes.preview.appendChild(h('div', { class: 'cr-plans-loading' },
        [cfg.id === 'plans' ? 'Loading plan…' : 'Loading artifacts…']));
      var token = ++index.previewSerial;
      if (cfg.id === 'artifacts') {
        cfg.renderPreview(nodes, index.bySid[sid]);
        return;
      }
      fetch('/api/plan?id=' + encodeURIComponent(sid))
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .then(function (data) {
          if (token !== index.previewSerial || index.openSid !== sid) return;
          cfg.renderPreview(nodes, data || {});
        })
        .catch(function () {
          if (token !== index.previewSerial || index.openSid !== sid) return;
          clear(nodes.preview);
          nodes.preview.appendChild(h('div', { class: 'cr-plans-empty' }, ['Plan unavailable.']));
        });
    }

    function renderPlanPreview(nodes, data) {
      var plan = data && data.plan;
      var arts = (data && Array.isArray(data.artifacts)) ? data.artifacts : [];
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
        window.PlanReader.renderRevisions(plan, plan.sid || index.openSid, nowSec(), {
          el: strip,
          onPick: function (n) {
            try { showRevision(plan, n, diff); } catch (err) {}
          }
        });
        nodes.preview.appendChild(strip);
        nodes.preview.appendChild(diff);
      }

      // The shared "Artifacts (N)" section under the plan (decision 3), with
      // each artifact's Open link and Copy-link button.
      var artsNode = window.PlanReader.artifactList(arts, { now: nowSec(), label: 'Plan artifacts' });
      if (artsNode) nodes.preview.appendChild(artsNode);

      var actions = h('div', { class: 'cr-plans-preview-actions' });
      var split = resumeSplit(plan.sid || index.openSid, 'plans-preview:');
      if (split) actions.appendChild(split);
      actions.appendChild(UI.button('Open session', {
        kind: 'solid', size: 'sm', class: 'cr-plans-open-session',
        onClick: function (e) {
          try { stop(e); openSession(plan.sid || index.openSid, true); } catch (err) {}
        }
      }));
      nodes.preview.appendChild(actions);
      if (plan.path) {
        nodes.preview.appendChild(h('div', { class: 'planfile' },
          [h('span', { class: 'planpath' }, [plan.path])]));
      }
      scrollToRowTop(nodes);
    }

    function renderArtifactsPreview(nodes, row) {
      clear(nodes.preview);
      if (!row) {
        nodes.preview.appendChild(h('div', { class: 'cr-plans-empty' }, ['Session unavailable.']));
        return;
      }
      var head = h('div', { class: 'cr-plans-preview-head' });
      head.appendChild(h('span', { class: 'cr-plans-preview-title' },
        [row.title || '(untitled session)']));
      if (row.project) {
        head.appendChild(UI.chip(row.project, { tone: 'meta', class: 'cr-plans-preview-project' }));
      }
      head.appendChild(UI.chip((row.artifacts_n || 0) + ' artifacts',
        { tone: 'scope', class: 'cr-plans-preview-n' }));
      nodes.preview.appendChild(head);

      var list = (row.artifacts || []);
      var artsNode = window.PlanReader.artifactList(list, {
        now: nowSec(), all: true, label: 'Session artifacts'
      });
      if (artsNode) nodes.preview.appendChild(artsNode);
      else {
        nodes.preview.appendChild(h('div', { class: 'cr-plans-empty' }, ['No artifacts for this session.']));
      }

      var actions = h('div', { class: 'cr-plans-preview-actions' });
      var split = resumeSplit(row.sid, 'plans-preview:');
      if (split) actions.appendChild(split);
      actions.appendChild(UI.button('Open session', {
        kind: 'solid', size: 'sm', class: 'cr-plans-open-session',
        onClick: function (e) {
          try { stop(e); openSession(row.sid, !!row.has_plan); } catch (err) {}
        }
      }));
      nodes.preview.appendChild(actions);
      scrollToRowTop(nodes);
    }

    function showRevision(plan, n, diff) {
      var sid = plan.sid || index.openSid;
      var token = ++index.previewSerial;
      window.PlanReader.fetchRevision(sid, n, plan.updated_at, true)
        .then(function (data) {
          if (token !== index.previewSerial) return;
          diff.hidden = false;
          if (!data || data.error) { diff.textContent = 'Revision unavailable.'; return; }
          diff.textContent = data.diff || data.body || 'No body for this revision.';
        });
    }

    function rowNode(p) {
      return cfg.id === 'plans' ? planRowNode(p) : artifactRowNode(p);
    }

    cfg.renderPreview = cfg.id === 'plans' ? renderPlanPreview : renderArtifactsPreview;

    function url(offset) {
      return cfg.url + '?offset=' + encodeURIComponent(offset) + '&limit=' + PAGE +
        (cfg.id === 'plans' && index.filters.status
          ? '&status=' + encodeURIComponent(index.filters.status) : '') +
        (index.filters.project ? '&project=' + encodeURIComponent(index.filters.project) : '') +
        (index.filters.q ? '&q=' + encodeURIComponent(index.filters.q) : '') +
        (index.filters.from ? '&from=' + encodeURIComponent(index.filters.from) : '') +
        (index.filters.to ? '&to=' + encodeURIComponent(index.filters.to) : '');
    }

    // Live refresh: refetch offset 0 and patch it into what is loaded. Known rows
    // are updated in place (the open one keeps its preview), new ones are
    // prepended; later pages, next_offset and the scroll position are left alone.
    function refreshRows() {
      if (!index.visible || !index.els.list) return;
      var token = ++index.refreshSerial;
      var gen = index.filterGen;
      fetch(url(0))
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .then(function (data) {
          if (token !== index.refreshSerial || gen !== index.filterGen) return;
          var list = data && Array.isArray(data[cfg.listKey]) ? data[cfg.listKey] : null;
          if (!list) return;
          index.serverNow = Number(data.now) || index.serverNow;
          index.counts = data.counts || index.counts;
          index.projects = Array.isArray(data.projects) ? data.projects : index.projects;
          index.note = data.note || '';
          applyTotals(data.totals);
          var host = index.els.list;
          var scrollEl = els.scroller || host;
          var top = scrollEl.scrollTop || 0, height = scrollEl.scrollHeight || 0;
          var fresh = [];
          list.forEach(function (p) {
            if (!p || !p.sid) return;
            if (!index.bySid[p.sid]) { fresh.push(p); return; }
            index.bySid[p.sid] = p;
            for (var i = 0; i < index.rows.length; i++) if (index.rows[i].sid === p.sid) { index.rows[i] = p; break; }
            var old = index.rowNodes[p.sid];
            if (!old || !old.item || !old.item.parentNode) return;
            var item = rowNode(p);
            if (p.sid === index.openSid) {
              // Keep the open preview: swap only the row line.
              var row = index.rowNodes[p.sid].row;
              row.classList.add('cr-plans-row--open');
              row.setAttribute('aria-expanded', 'true');
              old.item.replaceChild(row, old.row);
              index.rowNodes[p.sid] = { item: old.item, row: row, preview: old.preview };
            } else {
              old.item.parentNode.replaceChild(item, old.item);
            }
          });
          if (fresh.length) {
            if (!index.rows.length) clear(host);
            var first = host.firstChild || null;
            fresh.forEach(function (p) {
              index.bySid[p.sid] = p;
              host.insertBefore(rowNode(p), first);
            });
            index.rows = fresh.concat(index.rows);
          }
          renderChips();
          renderProjects();
          if (top > 0) scrollEl.scrollTop = top + Math.max(0, (scrollEl.scrollHeight || 0) - height);
          armObserver(); // rows were replaced in place; re-target the row-70 sentinel
        })
        .catch(function () {});
    }

    function onEvents(data) {
      var ev = data && data[cfg.id];
      var moved = ev != null && ev !== index.lastEventsV;
      if (ev != null) index.lastEventsV = ev;
      if (!viewActive || !index.visible) return;
      var listed = !!(data && Array.isArray(data.sessions) &&
        data.sessions.some(function (sid) { return !!index.bySid[sid]; }));
      if (moved || listed) refreshRows();
    }

    function load(reset) {
      if (!root) return;
      if (reset !== false) reset = true;
      if (reset) {
        // Invalidate any in-flight page; a filter change starts a fresh list.
        index.pageSerial++;
        index.filterGen++;
        index.pageLoading = false;
        index.rows = [];
        index.bySid = {};
        index.rowNodes = {};
        index.nextOffset = null;
        closePreview();
        if (index.rowObserver) {
          try { index.rowObserver.disconnect(); } catch (e) {}
          index.rowObserver = null;
        }
        index.sentinel = null;
        if (index.els.list) clear(index.els.list);
      }
      if (index.pageLoading) return;
      if (!reset && index.nextOffset == null) return;
      var offset = reset ? 0 : index.nextOffset;
      var token = ++index.pageSerial;
      index.pageLoading = true;
      showLoadingRow(reset);
      fetch(url(offset))
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .then(function (data) {
          if (token !== index.pageSerial) return;
          index.pageLoading = false;
          hideLoadingRow();
          var list = data && Array.isArray(data[cfg.listKey]) ? data[cfg.listKey] : null;
          if (!list) {
            if (reset) renderEmpty(cfg.id === 'plans' ? 'Plans unavailable.' : 'Artifacts unavailable.');
            return;
          }
          index.serverNow = Number(data.now) || index.serverNow;
          index.counts = data.counts || index.counts;
          index.projects = Array.isArray(data.projects) ? data.projects : index.projects;
          index.note = data.note || '';
          applyTotals(data.totals);
          index.nextOffset = (data.next_offset == null ? null : data.next_offset);
          index.loaded = true;
          var added = [];
          list.forEach(function (p) {
            if (!p || !p.sid || index.bySid[p.sid]) return;
            index.bySid[p.sid] = p;
            index.rows.push(p);
            added.push(p);
          });
          renderChips();
          renderProjects();
          if (reset && index.els.list) clear(index.els.list);
          appendRows(added);
          if (!index.rows.length) {
            renderEmpty(cfg.id === 'plans' ? 'No plans match.' : 'No artifacts yet.',
              cfg.id === 'artifacts' ? index.note : '');
          }
          armObserver();
        })
        .catch(function () {
          if (token !== index.pageSerial) return;
          index.pageLoading = false;
          hideLoadingRow();
          if (reset) renderEmpty(cfg.id === 'plans' ? 'Plans unavailable.' : 'Artifacts unavailable.');
        });
    }

    function buildFilters() {
      var bar = h('div', { class: 'cr-plans-filters' });
      index.els.bar = bar;
      if (cfg.id === 'plans') {
        index.els.chips = h('div', { class: 'cr-plans-chips', role: 'group', 'aria-label': 'Plan status' });
        bar.appendChild(index.els.chips);
      }

      var projectLabel = h('label', { class: 'cr-plans-field' }, ['Project ']);
      index.els.project = h('select', { class: 'cr-plans-select', 'aria-label': 'Project' });
      index.els.project.addEventListener('change', function () {
        try { index.filters.project = index.els.project.value || ''; load(true); } catch (e) {}
      });
      projectLabel.appendChild(index.els.project);
      bar.appendChild(projectLabel);

      var searchLabel = h('label', { class: 'cr-plans-field cr-plans-field--search' }, ['Search ']);
      index.els.search = UI.input({
        kind: 'search', class: 'cr-plans-search',
        placeholder: cfg.id === 'plans' ? 'Search plans…' : 'Search artifacts…',
        ariaLabel: cfg.id === 'plans' ? 'Search plans' : 'Search artifacts',
        value: index.filters.q,
        onInput: function (typed) {
          try {
            var value = index.els.search && index.els.search.value != null ? index.els.search.value : typed;
            if (index.searchTimer) clearTimeout(index.searchTimer);
            index.searchTimer = setTimeout(function () { index.filters.q = value; load(true); }, 250);
          } catch (e) {}
        }
      });
      // The inline Plans/Artifacts filter stays as it is; this opens the
      // shared all-types results page for the same query (ext_search.js).
      function seeAllResults() {
        var q = index.els.search && index.els.search.value != null
          ? String(index.els.search.value).trim() : '';
        if (!q || !window.UI || !UI.nav || typeof UI.nav.open !== 'function') return;
        UI.nav.open('search', { q: q });
      }
      index.els.search.addEventListener('keydown', function (e) {
        if (e.isComposing) return;
        if (e.key !== 'Enter') return;
        e.preventDefault();
        seeAllResults();
      });
      searchLabel.appendChild(index.els.search);
      bar.appendChild(searchLabel);
      bar.appendChild(UI.button('See all results', {
        kind: 'ghost', size: 'sm', class: 'cr-plans-allsearch', onClick: seeAllResults
      }));

      var fromLabel = h('label', { class: 'cr-plans-field' }, ['From ']);
      index.els.from = h('input', { type: 'date', class: 'cr-plans-date', 'aria-label': 'From date', value: index.filters.from });
      index.els.from.addEventListener('change', function () {
        try { index.filters.from = index.els.from.value || ''; load(true); } catch (e) {}
      });
      fromLabel.appendChild(index.els.from);
      bar.appendChild(fromLabel);

      var toLabel = h('label', { class: 'cr-plans-field' }, ['To ']);
      index.els.to = h('input', { type: 'date', class: 'cr-plans-date', 'aria-label': 'To date', value: index.filters.to });
      index.els.to.addEventListener('change', function () {
        try { index.filters.to = index.els.to.value || ''; load(true); } catch (e) {}
      });
      toLabel.appendChild(index.els.to);
      bar.appendChild(toLabel);
    }

    function mount(panel) {
      if (!panel || index.mounted) return;
      index.mounted = true;
      buildFilters();
      index.els.list = h('div', {
        class: 'cr-plans-list', role: 'list',
        'aria-label': cfg.id === 'plans' ? 'Plans' : 'Artifacts'
      });
      panel.appendChild(index.els.list);
      renderChips();
      renderProjects();
    }

    return {
      cfg: cfg,
      mount: mount,
      load: load,
      refreshRows: refreshRows,
      onEvents: onEvents,
      setVisible: function (on) {
        index.visible = !!on;
        if (on) {
          armObserver();
          // Each tab owns its scroll offset. Assigning an out-of-range value is
          // clamped by the browser to this slot's height, so the first show of a
          // tab lands at the top.
          if (els.scroller) els.scroller.scrollTop = index._scroll || 0;
        } else {
          if (els.scroller) index._scroll = els.scroller.scrollTop || 0;
          closePreview();
        }
      },
      filterNode: function () { return index.els.bar; },
      // A typed search hit lands on a filtered list: set this index's q,
      // mirror it into the built search box and reload. Kept on the public
      // wrapper so showTab never reaches into the private index.
      setQuery: function (q) {
        index.filters.q = String(q);
        if (index.els.search) index.els.search.value = index.filters.q;
        load(true);
      },
      mounted: function () { return index.mounted; },
      hasRows: function () { return index.rows.length > 0; },
      hasLoaded: function () { return index.loaded; },
      closePreview: closePreview
    };
  }

  // ---- tab bar + totals (one source: the routes' own `totals`) ----
  function tabLabel(cfg) {
    var t = tabTotals || {};
    if (cfg.id === 'plans') {
      return 'Plans' + (t.plans != null ? ' ' + t.plans : '');
    }
    var n = (t.artifacts != null) ? t.artifacts : '';
    var lbl = 'Artifacts' + (n !== '' ? ' ' + n : '');
    if (t.artifacts_ready === false) lbl += ' (indexing)';
    return lbl;
  }

  function renderTabs() {
    if (!els.tabs) return;
    clear(els.tabs);
    var items = TABS.map(function (cfg) { return { value: cfg.id, label: tabLabel(cfg) }; });
    els.tabs.appendChild(UI.seg(items, {
      role: 'tabs', size: 'sm', value: activeTab,
      onChange: function (v) { showTab(v); }
    }));
  }

  function applyTotals(totals) {
    if (!totals) return;
    tabTotals = totals;
    renderTabs();
  }

  function restoreTab() {
    try {
      if (typeof uiState !== 'undefined' && uiState && uiState.get) {
        var v = uiState.get('plansTab');
        if (v === 'artifacts' || v === 'plans') return v;
      }
    } catch (e) {}
    return 'plans';
  }

  function showTab(tab, opts) {
    if (tab !== 'plans' && tab !== 'artifacts') return;
    activeTab = tab;
    if (window.UI && UI.route && typeof UI.route.sync === 'function') {
      UI.route.sync({ name: tab === 'artifacts' ? 'plans.artifacts' : 'plans' });
    }
    try {
      if (typeof uiState !== 'undefined' && uiState && uiState.set) uiState.set('plansTab', tab);
    } catch (e) {}
    renderTabs();
    // Each tab owns its scroll offset: save the outgoing tab while its panel is
    // still shown, restore the incoming one after its panel is shown.
    TABS.forEach(function (cfg) {
      var idx = planIndices[cfg.id];
      if (cfg.id !== tab && idx) idx.setVisible(false);
    });
    TABS.forEach(function (cfg) {
      var panel = els.panels && els.panels[cfg.id];
      if (panel) panel.hidden = (cfg.id !== tab);
      var idx = planIndices[cfg.id];
      if (cfg.id === tab && idx) idx.setVisible(true);
    });
    var index = planIndices[tab];
    if (!index) return;
    index.mount(els.panels[tab]);
    if (els.filterHost) {
      clear(els.filterHost);
      if (index.filterNode()) els.filterHost.appendChild(index.filterNode());
    }
    if (opts && opts.q != null) {
      // A search hit lands on a filtered list: set the tab's q, mirror it into
      // the built search box, and reload. One-arg callers keep the old
      // load-once behavior.
      if (typeof index.setQuery === 'function') index.setQuery(String(opts.q));
      return;
    }
    if (!index.hasLoaded()) index.load(true);
    else index.refreshRows();
  }

  function build() {
    if (!root) return;
    clear(root);
    var page = h('div', { class: 'cr-plans' });
    var head = h('div', { class: 'cr-plans-head' });
    els.head = head;
    head.appendChild(h('h1', { class: 'cr-plans-heading' }, ['Plans']));
    els.tabs = h('div', { class: 'cr-plans-tabs' });
    head.appendChild(els.tabs);
    els.filterHost = h('div', { class: 'cr-plans-filterhost' });
    head.appendChild(els.filterHost);
    page.appendChild(head);

    els.panels = {};
    TABS.forEach(function (cfg) {
      var panel = h('div', { class: 'cr-plans-panel', 'data-tab': cfg.id });
      panel.hidden = true;
      els.panels[cfg.id] = panel;
      page.appendChild(panel);
    });
    root.appendChild(page);
    renderTabs();
  }

  function onEvents(data) {
    if (!viewActive) return;
    TABS.forEach(function (cfg) {
      var index = planIndices[cfg.id];
      if (index) index.onEvents(data);
    });
  }

  function load(reset) {
    var index = planIndices[activeTab];
    if (index) index.load(reset);
  }

  function mount(node, context) {
    root = node;
    els.scroller = node; // the view slot is the one page-level scroller
    ctx = context || null;
    build();
    planIndices.plans = makeIndex(TABS[0]);
    planIndices.artifacts = makeIndex(TABS[1]);
    showTab(restoreTab());
    if (mounted) return;
    mounted = true;
    if (ctx && typeof ctx.on === 'function') {
      ctx.on('view:changed', function (p) {
        try {
          viewActive = !!(p && p.view === 'plans');
          if (viewActive) {
            var index = planIndices[activeTab];
            if (index) index.refreshRows();
          } else {
            TABS.forEach(function (cfg) {
              var idx = planIndices[cfg.id];
              if (idx) idx.closePreview();
            });
          }
        } catch (e) {}
      });
      ctx.on('events:v', function (data) {
        try { onEvents(data); } catch (e) {}
      });
    }
  }

  return { mount: mount, load: load, openSession: openSession, showTab: showTab };
})();

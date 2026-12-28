// Shared all-types search results page (Control Room + classic).
//
// One implementation for both views. It mounts itself in the host region
// (#search-root) — never inside either view's tree — and registers the
// UI.nav 'search' target. Every search box keeps its inline behaviour and
// additionally opens this page with UI.nav.open('search', {q, type}); a hit
// opens through the existing 'session' / 'plans' / 'config' nav handlers.
// The server owns matching: hits carry `marks` (offsets into `snippet`), so
// this file never re-derives a match.
(function () {
  'use strict';

  var HOST_ID = 'search-root';
  var PAGE = 50;
  var TYPE_ORDER = ['session', 'plan', 'artifact', 'prompt'];
  var TYPE_LABEL = {
    session: 'Sessions', plan: 'Plans', artifact: 'Artifacts', prompt: 'Prompts'
  };

  var state = {
    q: '', type: '', offset: 0, total: 0, counts: {}, hits: [],
    loading: false, done: false, error: '', seq: 0, indexScan: false
  };
  var els = {};
  var searchMounted = false;
  var searchLayer = null;
  var observer = null;

  // The URL is router-owned. Opening the page is a history entry; query/type
  // changes replace it, so a typing run never spams Back. Router-driven opens
  // are dispatched suppressed, so their sync is a no-op and the deep-linked
  // q/type survives.
  function currentRoute() {
    var route = { name: 'search' };
    if (state.q) route.q = state.q;
    if (state.type) route.type = state.type;
    return route;
  }

  function syncRoute(replace) {
    if (!(window.UI && UI.route && typeof UI.route.sync === 'function')) return;
    var route = currentRoute();
    // Keep the open layer's route current, and keep its history token when the
    // query/type replaces the entry.
    if (searchLayer) searchLayer.route = route;
    UI.route.sync(route, {
      replace: !!replace,
      layerId: searchLayer && searchLayer._dlk
    });
  }

  function syncDraftRoute() {
    // The input stays a draft until Enter/Search (state.q is deliberately not
    // written here); only the URL follows the keystrokes, with replaceState.
    if (!(window.UI && UI.route && typeof UI.route.sync === 'function')) return;
    var route = { name: 'search' };
    var q = els.input ? (els.input.value || '') : state.q;
    if (q) route.q = q;
    if (state.type) route.type = state.type;
    if (searchLayer) searchLayer.route = route;
    UI.route.sync(route, {
      replace: true,
      layerId: searchLayer && searchLayer._dlk
    });
  }

  function h(tag, attrs, children) {
    if (window.UI && typeof window.UI.h === 'function') return window.UI.h(tag, attrs, children);
    var el = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (k) {
      if (k === 'class') el.className = attrs[k];
      else if (k === 'html') el.innerHTML = attrs[k];
      else if (k.slice(0, 2) === 'on' && typeof attrs[k] === 'function') {
        el.addEventListener(k.slice(2), attrs[k]);
      } else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) {
        el.setAttribute(k, attrs[k]);
      }
    });
    (children || []).forEach(function (c) {
      if (c == null) return;
      el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return el;
  }

  function relTime(mtime) {
    var then = Number(mtime) || 0;
    if (!then) return '';
    var s = Math.max(0, Math.floor(Date.now() / 1000 - then));
    if (s < 60) return s + 's ago';
    if (s < 3600) return Math.floor(s / 60) + 'm ago';
    if (s < 86400) return Math.floor(s / 3600) + 'h ago';
    return Math.floor(s / 86400) + 'd ago';
  }

  // Build the snippet from the server's [start,end] offsets. The server's
  // offsets are Unicode CODE POINTS (registry._marks matches the original
  // string, never a lower() copy), so index an Array.from() code-point array
  // here too -- a UTF-16 slice would land two units off after one astral
  // character (e.g. "🚩 plan"). Ranges are clamped, sorted and merged so a
  // malformed/overlapping set can never split a surrogate pair or drop text.
  function markedSnippet(text, marks) {
    var src = String(text || '');
    var cps = Array.from(src);
    var ranges = (Array.isArray(marks) ? marks : []).map(function (r) {
      var a = Math.max(0, Math.min(cps.length, Number(r && r[0]) || 0));
      var b = Math.max(0, Math.min(cps.length, Number(r && r[1]) || 0));
      return [Math.min(a, b), Math.max(a, b)];
    }).filter(function (r) { return r[1] > r[0]; })
      .sort(function (a, b) { return a[0] - b[0]; });
    var merged = [];
    ranges.forEach(function (r) {
      var last = merged[merged.length - 1];
      if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
      else merged.push([r[0], r[1]]);
    });
    var wrap = h('span', { class: 'ext-search-snippet' });
    var pos = 0;
    merged.forEach(function (r) {
      if (r[0] > pos) wrap.appendChild(document.createTextNode(cps.slice(pos, r[0]).join('')));
      wrap.appendChild(h('mark', { class: 'ext-search-mark' }, [cps.slice(r[0], r[1]).join('')]));
      pos = r[1];
    });
    if (pos < cps.length) wrap.appendChild(document.createTextNode(cps.slice(pos).join('')));
    return wrap;
  }

  function openHit(hit) {
    var target = hit && hit.open && hit.open.target;
    var args = (hit && hit.open && hit.open.args) || {};
    close();
    if (!target || !window.UI || !UI.nav || typeof UI.nav.open !== 'function') return;
    UI.nav.open(target, args);
  }

  function hitRow(hit) {
    var label = TYPE_LABEL[hit.type] || hit.type || 'Result';
    var badge = window.UI && typeof UI.chip === 'function'
      ? UI.chip(label, { kind: 'badge', tone: 'meta', class: 'ext-search-badge' })
      : h('span', { class: 'ext-search-badge' }, [label]);
    var title = h('a', {
      class: 'ext-search-hit-link', href: '#',
      onclick: function (e) { if (e && e.preventDefault) e.preventDefault(); openHit(hit); }
    }, [hit.title || hit.id || '(untitled)']);
    var metaBits = [];
    if (hit.project) metaBits.push(String(hit.project));
    var ago = relTime(hit.mtime);
    if (ago) metaBits.push(ago);
    var top = [badge, title];
    if (hit.hidden) {
      // A removed session stays in the result set (the inline search shows it
      // too); it is marked, never filtered out.
      top.push(window.UI && typeof UI.chip === 'function'
        ? UI.chip('removed', { kind: 'badge', tone: 'meta', class: 'ext-search-removed' })
        : h('span', { class: 'ext-search-removed' }, ['removed']));
    }
    var body = h('div', { class: 'ext-search-hit-body' }, [
      h('div', { class: 'ext-search-hit-top' }, top),
      metaBits.length ? h('div', { class: 'ext-search-meta' }, [metaBits.join(' · ')]) : null,
      markedSnippet(hit.snippet, hit.marks)
    ]);
    if (window.UI && typeof UI.card === 'function') {
      var card = UI.card({ kind: 'panel', density: 'compact', class: 'ext-search-hit', body: body });
      card.setAttribute('role', 'listitem');
      return card;
    }
    return h('section', {
      class: 'ext-search-hit ui-card', 'data-kind': 'panel', role: 'listitem'
    }, [body]);
  }

  function chipRow() {
    var counts = state.counts || {};
    var all = TYPE_ORDER.reduce(function (n, t) { return n + (Number(counts[t]) || 0); }, 0);
    var row = h('div', { class: 'ext-search-chips', role: 'group', 'aria-label': 'Result types' });
    function add(type, label, count) {
      var active = (state.type || '') === type;
      var text = label + ' (' + count + ')';
      var chip = (window.UI && typeof UI.chip === 'function')
        ? UI.chip(text, {
            kind: 'filter', tone: 'meta', class: 'ext-search-chip', pressed: active,
            onClick: function () { setType(type); }
          })
        : h('button', { type: 'button', class: 'ext-search-chip', 'aria-pressed': active ? 'true' : 'false',
            onclick: function () { setType(type); } }, [text]);
      chip.setAttribute('data-type', type || 'all');
      row.appendChild(chip);
    }
    add('', 'All', all);
    TYPE_ORDER.forEach(function (t) {
      var n = Number(counts[t]) || 0;
      // A zero-count type is noise (and read-only callers have prompts hidden
      // entirely) -- except the type the user is currently narrowing to.
      if (!n && (state.type || '') !== t) return;
      add(t, TYPE_LABEL[t], n);
    });
    return row;
  }

  function setType(type) {
    // Chips re-run the current box contents, so a query typed since the last
    // search is never lost by narrowing to a type.
    state.q = els.input ? (els.input.value || '') : state.q;
    state.type = type || '';
    state.done = false;
    syncRoute(true);
    run(true);
  }

  function render() {
    if (!searchMounted) return;
    var chips = chipRow();
    els.chips.innerHTML = '';
    els.chips.appendChild(chips);

    els.list.innerHTML = '';
    state.hits.forEach(function (hit) { els.list.appendChild(hitRow(hit)); });

    var status = '';
    if (!state.q) status = 'Type a search above.';
    else if (state.error) status = state.error;
    else if (state.loading && !state.hits.length) status = 'Searching…';
    else if (!state.hits.length) status = 'No results for “' + state.q + '”.';
    else {
      status = state.total + (state.total === 1 ? ' result' : ' results');
      if (state.type) status += ' in ' + (TYPE_LABEL[state.type] || state.type);
      if (state.done && state.hits.length >= state.total) status += ' — end of results';
    }
    if (state.indexScan && state.q) {
      status += (status ? ' — ' : '') + 'More results — refine your search.';
    }
    els.status.textContent = status;
    armObserver();
  }

  function loadMore() {
    if (state.loading || state.done || !state.q) return;
    // state.offset is the raw server cursor maintained by run(); do not reset
    // it to the deduped row count or a repeated page would loop forever.
    run(false);
  }

  function armObserver() {
    if (!els.sentinel || typeof IntersectionObserver !== 'function') return;
    if (observer) { try { observer.disconnect(); } catch (e) {} observer = null; }
    var more = !!state.q && !state.done && !state.loading && state.hits.length > 0;
    els.sentinel.hidden = !more;
    if (!more) return;
    try {
      observer = new IntersectionObserver(function (entries) {
        (entries || []).forEach(function (en) { if (en && en.isIntersecting) loadMore(); });
      }, { root: els.scroll || null, rootMargin: '200px', threshold: 0 });
      observer.observe(els.sentinel);
    } catch (e) { observer = null; }
  }

  function run(reset) {
    if (reset) {
      state.offset = 0;
      state.hits = [];
      state.total = 0;
      state.counts = {};
      state.done = false;
      state.error = '';
      state.indexScan = false;
    }
    if (!state.q) {
      state.loading = false;
      state.counts = {};
      state.done = true;
      render();
      return;
    }
    var seq = ++state.seq;
    state.loading = true;
    render();
    var url = '/api/search/all?q=' + encodeURIComponent(state.q) +
      '&type=' + encodeURIComponent(state.type || '') +
      '&offset=' + encodeURIComponent(state.offset) + '&limit=' + PAGE;
    fetch(url)
      .then(function (r) {
        if (!r || !r.ok) throw new Error('search failed');
        var indexState = null;
        try {
          indexState = r.headers && typeof r.headers.get === 'function'
            ? r.headers.get('X-Search-Index') : null;
        } catch (e) { indexState = null; }
        return r.json().then(function (data) { return { data: data, index: indexState }; });
      })
      .then(function (res) {
        if (seq !== state.seq) return;
        var data = res.data;
        if (res.index && String(res.index).indexOf('scan:') === 0) state.indexScan = true;
        var hits = data && Array.isArray(data.hits) ? data.hits : [];
        state.counts = (data && data.counts) || {};
        state.total = data && typeof data.total === 'number' ? data.total : hits.length;
        if (reset) {
          state.hits = hits;
          state.offset = hits.length;
        } else {
          // Append only unseen rows, but advance the cursor by the RAW page
          // size: a repeated page must still move the offset forward.
          var seen = {};
          state.hits.forEach(function (hit) { seen[hit.type + ':' + hit.id] = true; });
          var fresh = hits.filter(function (hit) {
            var key = hit.type + ':' + hit.id;
            if (seen[key]) return false;
            seen[key] = true;
            return true;
          });
          state.hits = state.hits.concat(fresh);
          state.offset += hits.length;
        }
        state.done = !(data && data.truncated) || !hits.length || state.hits.length >= state.total;
        state.loading = false;
        render();
      })
      .catch(function () {
        if (seq !== state.seq) return;
        state.loading = false;
        state.error = 'Search unavailable.';
        state.done = true;
        render();
      });
  }

  function build() {
    var host = document.getElementById(HOST_ID);
    if (!host) return false;
    host.className = 'ext-search';
    host.setAttribute('role', 'region');
    host.setAttribute('aria-label', 'Search results');

    els.scroll = host;
    var panel = h('div', { class: 'ext-search-panel' });
    var head = h('div', { class: 'ext-search-head' });
    els.input = window.UI && typeof UI.input === 'function'
      ? UI.input({
          kind: 'search', class: 'ext-search-input',
          placeholder: 'Search sessions, plans, artifacts, prompts…',
          ariaLabel: 'Search everything',
          value: state.q
        })
      : h('input', { type: 'search', class: 'ext-search-input', 'aria-label': 'Search everything' });
    // The box is a DRAFT until Enter/Search: writing state.q on every
    // keystroke let a load-more page the new text at the old query's offset.
    els.input.addEventListener('keydown', function (e) {
      if (e.isComposing) return;
      if (e.key !== 'Enter') return;
      e.preventDefault();
      state.q = els.input.value || '';
      syncRoute(true);
      run(true);
    });
    // Keep the URL on the draft query without touching state.q: the results
    // stay on the submitted query (see the keydown note above).
    els.input.addEventListener('input', function () { syncDraftRoute(); });
    var form = h('div', { class: 'ext-search-form', role: 'search' }, [
      els.input,
      window.UI && typeof UI.button === 'function'
        ? UI.button('Search', { kind: 'solid', size: 'md', onClick: function () {
            state.q = els.input.value || '';
            syncRoute(true);
            run(true);
          } })
        : h('button', { type: 'button', onclick: function () {
            state.q = els.input.value || '';
            syncRoute(true);
            run(true);
          } }, ['Search'])
    ]);
    head.appendChild(form);
    head.appendChild(
      window.UI && typeof UI.button === 'function'
        ? UI.button('Close', { kind: 'ghost', size: 'md', icon: 'close', class: 'ext-search-close', onClick: close })
        : h('button', { type: 'button', class: 'ext-search-close', onclick: close }, ['Close'])
    );
    panel.appendChild(head);
    els.chips = h('div', { class: 'ext-search-chiprow' });
    panel.appendChild(els.chips);
    els.status = h('div', { class: 'ext-search-status', role: 'status', 'aria-live': 'polite' });
    panel.appendChild(els.status);
    els.list = h('div', { class: 'ext-search-results', role: 'list' });
    panel.appendChild(els.list);
    els.sentinel = h('div', { class: 'ext-search-sentinel', 'aria-hidden': 'true' });
    panel.appendChild(els.sentinel);
    host.appendChild(panel);
    searchMounted = true;
    return true;
  }

  function hideHost() {
    var host = document.getElementById(HOST_ID);
    if (host) host.hidden = true;
  }

  function open(args) {
    if (!searchMounted && !build()) return;
    args = args || {};
    state.q = String(args.q == null ? '' : args.q).trim();
    state.type = args.type ? String(args.type) : '';
    if (els.input) els.input.value = state.q;
    var host = document.getElementById(HOST_ID);
    if (host && window.UI && UI.modals && typeof UI.modals.open === 'function') {
      if (searchLayer) {
        // Already open: bring it to the front instead of stacking a second
        // layer over the same adopted host.
        if (typeof searchLayer.raise === 'function') searchLayer.raise();
      } else {
        // Adopt the host while it is still hidden: the modal layer unhides it
        // and captures previousHidden/previousFocus, traps Tab and routes
        // Escape through the one shared modal key handler.
        searchLayer = UI.modals.open({
          adopt: host,
          size: 'full',
          route: currentRoute(),
          parent: { name: 'board' },
          // A user-opened search adds the entry; a router-driven open keeps
          // the deep-linked URL.
          routePush: (window.UI && UI.route && UI.route.isRouting && UI.route.isRouting())
            ? false : undefined,
          onClose: function () {
            searchLayer = null;
            hideHost();
          }
        });
      }
    } else if (host) {
      host.hidden = false;   // no UI.modals: keep the plain show/hide fallback
    }
    run(true);
    // The open above already pushed (or kept) the route; this only refreshes
    // the entry when an already-open search gets a new query/type.
    syncRoute(true);
    try { if (els.input && els.input.focus) els.input.focus(); } catch (e) {}
  }

  function close() {
    if (searchLayer && typeof searchLayer.close === 'function') {
      var openLayer = searchLayer;
      searchLayer = null;
      openLayer.close();
    } else {
      hideHost();
    }
    if (observer) { try { observer.disconnect(); } catch (e) {} observer = null; }
  }

  if (window.UI && UI.nav && typeof UI.nav.on === 'function') {
    UI.nav.on('search', open);
  }
})();
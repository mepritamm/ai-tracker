// Session search results widget (both views).
//
// One widget renders the in-session search results for Classic and Control
// Room. The server owns matching and returns `marks` offsets into `snippet`;
// this file never re-derives a match. Pass 1 (the parsed session) shows at
// once; pass 2 (the raw log) streams below it for a local caller on Claude.
//
// markedSnippet is top-level on purpose: the all-types results page
// (ext_search.js) calls the same copy, so the code-point-safe highlighting has
// one implementation.

// Build a snippet from the server's [start,end] offsets. The offsets are
// Unicode CODE POINTS, so index an Array.from() array; a UTF-16 slice would
// land two units off after one astral character. Ranges are clamped, sorted
// and merged so a malformed set can never split a surrogate pair.
function markedSnippet(text, marks){
  var src = String(text == null ? '' : text);
  var cps = Array.from(src);
  var ranges = (Array.isArray(marks) ? marks : []).map(function(r){
    var a = Math.max(0, Math.min(cps.length, Number(r && r[0]) || 0));
    var b = Math.max(0, Math.min(cps.length, Number(r && r[1]) || 0));
    return [Math.min(a, b), Math.max(a, b)];
  }).filter(function(r){ return r[1] > r[0]; }).sort(function(a, b){ return a[0] - b[0]; });
  var merged = [];
  ranges.forEach(function(r){
    var last = merged[merged.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([r[0], r[1]]);
  });
  var wrap = document.createElement('span');
  wrap.className = 'ss-snippet ext-search-snippet';
  var pos = 0;
  merged.forEach(function(r){
    if (r[0] > pos) wrap.appendChild(document.createTextNode(cps.slice(pos, r[0]).join('')));
    var mark = document.createElement('mark');
    mark.className = 'ss-mark ext-search-mark';
    mark.appendChild(document.createTextNode(cps.slice(r[0], r[1]).join('')));
    wrap.appendChild(mark);
    pos = r[1];
  });
  if (pos < cps.length) wrap.appendChild(document.createTextNode(cps.slice(pos).join('')));
  return wrap;
}

(function(){
  'use strict';

  var ROW_STEP = 40;
  var SLICE_PAUSE = 1000;
  var DEBOUNCE_MS = 180;
  var BUSY_RETRY_MS = 400;

  var REMOTE_NOTICE = 'Searching everything in a session works only on the machine running Bob.';
  var THINK_NOTE = 'Claude\u2019s reasoning in this turn. Bob shows it only here.';
  var SLICE_FAIL_TEXT = 'Couldn\u2019t search the rest of this session';

  var CALL_KINDS = { command: 1, output: 1, read: 1, tool: 1 };
  var KIND_LABEL = {
    narration: 'narration', prompt: 'prompt', file: 'file', command: 'command',
    output: 'output', read: 'read', tool: 'tool', todo: 'todo', question: 'question',
    note: 'note', image: 'image', plan: 'plan', artifact: 'artifact', shell: 'shell',
    thinking: 'thinking'
  };

  function newState(gen){
    return {
      host: null, view: null, sid: '', q: '', gen: gen, timer: 0,
      rows: [], shown: ROW_STEP, pass1Total: 0, pass1Rows: 0, scanTotal: 0,
      skipped: 0, missed: 0, thinkingHidden: 0, share: 0,
      deep: null, isRemote: false, notice: '', loading: false, scanning: false,
      paused: false, continued: false, scanError: false, failed: false, cursor: '',
      records: new Map(), waiters: [], els: {}, opening: 0
    };
  }
  var state = newState(0), parked = null;

  function byId(id){
    try { return document && document.getElementById ? document.getElementById(id) : null; }
    catch(e){ return null; }
  }

  function mk(tag, cls, text){
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  }

  function mkButton(label, cls, onClick){
    var b;
    if (window.UI && typeof UI.button === 'function') {
      b = UI.button(label || '', { class: cls, onClick: onClick });
    } else {
      b = mk('button', cls, label || '');
      b.type = 'button';
      if (onClick) b.addEventListener('click', onClick);
    }
    return b;
  }

  function clear(node){
    while (node && node.children && node.children.length) node.removeChild(node.children[0]);
  }

  function num(v, dflt){
    var n = Number(v);
    return isFinite(n) ? n : (dflt == null ? 0 : dflt);
  }

  function numFmt(n){
    n = Math.round(num(n, 0));
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function encode(v){ return encodeURIComponent(String(v == null ? '' : v)); }

  function tagoOrEmpty(t){
    if (t == null || t === '') return '';
    try { return typeof tago === 'function' ? String(tago(t) || '') : ''; }
    catch(e){ return ''; }
  }

  function detail(){
    try {
      if (state.view && typeof state.view.detail === 'function') return state.view.detail() || {};
    } catch(e){}
    return {};
  }

  function agentListed(aid){
    var d = detail(), lists = [d.agents_bg || [], d.agent_sessions || []];
    for (var i = 0; i < lists.length; i++) {
      var list = lists[i];
      for (var j = 0; j < list.length; j++) {
        var a = list[j] || {};
        if (String(a.aid != null ? a.aid : (a.id != null ? a.id : '')) === String(aid)) return true;
      }
    }
    return false;
  }

  function normalise(row){
    row = row || {};
    var kind = String(row.kind || 'result');
    return {
      kind: kind,
      label: row.label || KIND_LABEL[kind] || kind,
      t: row.t || '',
      snippet: row.snippet || '',
      marks: Array.isArray(row.marks) ? row.marks : [],
      text: row.text || '',
      key: row.key || '',
      id: row.id || '',
      agent: row.agent || '',
      step: row.step || '',
      route: row.route || null,
      ref: row.ref || '',
      decision: row.decision || null
    };
  }

  function addRows(rows, p2){
    (rows || []).forEach(function(r){
      var key = r.id && JSON.stringify([r.kind, r.id]);
      var prev = key && state.records.get(key);
      if (prev) {
        // Keep the original position and focusable button; a full projection can
        // improve the preview without taking away the earlier opener's text.
        if (r.text.length > prev.text.length || (!prev.text && r.snippet.length > prev.snippet.length)) {
          var button = (state.els.buttons || [])[prev._index];
          ['label','text','t','key','step','route','ref','decision'].forEach(function(k){
            if (r[k]) prev[k] = r[k];
          });
          if (r.snippet) { prev.snippet = r.snippet; prev.marks = r.marks; }
          if (button) fillRow(button, prev);
        }
        return;
      }
      if (key) state.records.set(key, r);
      r._p2 = !!p2;
      r._index = state.rows.length;
      state.rows.push(r);
      if (p2) state.scanTotal++;
    });
  }

  function resetResults(){
    state.rows = [];
    state.shown = ROW_STEP;
    state.pass1Total = 0;
    state.pass1Rows = 0;
    state.scanTotal = 0;
    state.skipped = 0;
    state.missed = 0;
    state.thinkingHidden = 0;
    state.share = 0;
    state.deep = null;
    state.isRemote = false;
    state.notice = '';
    state.loading = false;
    state.scanning = false;
    state.paused = false;
    state.continued = false;
    state.scanError = false;
    state.failed = false;
    state.cursor = '';
    state.records.clear();
    clear(state.els.list);
    state.els.painted = 0;
    state.els.separator = false;
    state.els.buttons = [];
  }

  function settle(){
    var w = state.waiters;
    state.waiters = [];
    w.forEach(function(fn){ try { fn(); } catch(e){} });
  }

  function providerNotice(){
    var d = detail();
    var name = (d.meta && (d.meta.provider || d.meta.source)) || d.provider || '';
    name = String(name || 'This tool');
    return 'For ' + name + ' sessions, search covers what the session view shows. ' +
      'Command output and tool calls aren\u2019t searched.';
  }

  // ---- render ---------------------------------------------------------

  function rowElement(row, idx){
    var b = mkButton('', 'ss-row', function(){ open(idx); });
    b.setAttribute('role', 'listitem');
    b.setAttribute('data-kind', 'ghost');
    fillRow(b, row);
    return b;
  }

  function fillRow(b, row){
    clear(b);
    b.appendChild(mk('span', 'ss-kind', row.label || row.kind || 'result'));
    var when = tagoOrEmpty(row.t);
    if (when) b.appendChild(mk('span', 'ss-when', when));
    b.appendChild(markedSnippet(row.snippet || row.text || '', row.marks));
    if (row.agent) b.appendChild(mk('span', 'ss-agent', 'agent ' + row.agent));
  }

  function skippedText(){
    var n = state.skipped;
    return numFmt(n) + ' very long ' + (n === 1 ? 'entry' : 'entries') + ' ' +
      (n === 1 ? 'wasn\u2019t' : 'weren\u2019t') + ' searched.';
  }
  function thinkingText(){
    var n = state.thinkingHidden;
    if (n === 1) {
      return '1 thinking block in this session has no readable text ' +
        '(Claude Code stored only a signature, or redacted it). It can\u2019t be searched.';
    }
    return numFmt(n) + ' thinking blocks in this session have no readable text ' +
      '(Claude Code stored only a signature, or redacted them). They can\u2019t be searched.';
  }

  function paint(){
    var e = state.els;
    if (!e || !e.list) return;
    var shown = Math.min(state.shown, state.rows.length);
    // Results only append within a query. Keep the original triggers connected
    // so the modal can return focus even while more slices are being painted.
    for (var i = e.painted || 0; i < shown; i++) {
      var row = state.rows[i];
      if (row._p2 && !e.separator) {
        e.list.appendChild(mk('div', 'ss-sep', 'Commands, outputs and agents'));
        e.separator = true;
      }
      var button = rowElement(row, i);
      e.buttons[i] = button;
      e.list.appendChild(button);
    }
    e.painted = shown;

    var status = '';
    if (state.loading && !state.rows.length) status = 'Searching\u2026';
    else if (state.scanning) status = 'Searching the full log\u2026 ' + Math.round(num(state.share) * 100) + '%';
    if (e.status) {
      e.status.textContent = status;
      e.status.hidden = !status;
    }

    var total = state.rows.length;
    clear(e.more);
    if (e.more) {
      if (state.rows.length > state.shown) {
        e.more.appendChild(mkButton('Show ' + ROW_STEP + ' more', 'ss-more', function(){
          state.shown += ROW_STEP;
          paint();
        }));
        e.more.appendChild(mk('span', 'ss-count', numFmt(shown) + ' of ' + numFmt(total)));
        e.more.hidden = false;
      } else {
        e.more.hidden = true;
      }
    }

    clear(e.notice);
    if (e.notice) {
      var lines = [];
      if (state.isRemote) lines.push(REMOTE_NOTICE);
      else if (state.notice) lines.push(state.notice);
      if (state.failed) lines.push('Couldn\u2019t search this session.');
      if (state.scanError) lines.push(SLICE_FAIL_TEXT);
      if (state.skipped > 0) lines.push(skippedText());
      if (state.missed > 0) lines.push('This session changed while searching. Search again to include the changes.');
      if (state.thinkingHidden > 0) lines.push(thinkingText());
      if (state.pass1Rows < state.pass1Total) lines.push(numFmt(state.pass1Rows) + ' of ' + numFmt(state.pass1Total) + ' quick results available.');
      if (state.paused) lines.push('Found ' + numFmt(total) + ' results so far. Add a word to narrow, or keep searching.');
      lines.forEach(function(t){ e.notice.appendChild(mk('p', 'ss-notice-line', t)); });
      if (state.failed) {
        e.notice.appendChild(mkButton('Try again', 'ss-retry', function(){
          state.failed = false;
          pass1(state.gen);
        }));
      } else if (state.scanError) {
        e.notice.appendChild(mkButton('Try again', 'ss-retry', function(){
          scan(state.gen, state.cursor);
        }));
      } else if (state.paused) {
        e.notice.appendChild(mkButton('Keep searching', 'ss-keep', resume));
      }
      e.notice.hidden = !lines.length;
    }
  }

  function build(){
    var host = state.host;
    if (!host) return;
    clear(host);
    var root = mk('div', 'ss');
    var status = mk('div', 'ss-status');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    var list = mk('div', 'ss-results');
    list.setAttribute('role', 'list');
    var more = mk('div', 'ss-morebar');
    var notice = mk('div', 'ss-notice');
    notice.setAttribute('role', 'status');
    notice.setAttribute('aria-live', 'polite');
    root.appendChild(status);
    root.appendChild(list);
    root.appendChild(more);
    root.appendChild(notice);
    host.appendChild(root);
    state.els = { root: root, status: status, list: list, more: more, notice: notice, buttons: [] };
  }

  // ---- run pipeline ---------------------------------------------------

  function fetchJSON(url){
    return fetch(url, { credentials: 'same-origin' }).then(function(r){
      if (!r || !r.ok) throw new Error('request failed');
      return r.json();
    });
  }

  function pass1(gen){
    if (gen !== state.gen) return;
    fetchJSON('/api/session_search?id=' + encode(state.sid) + '&q=' + encode(state.q))
      .then(function(data){
        if (gen !== state.gen) return;
        state.loading = false;
        if (!data || typeof data !== 'object') throw new Error('bad answer');
        var hits = Array.isArray(data.hits) ? data.hits : [];
        state.rows = [];
        addRows(hits.map(normalise), false);
        state.pass1Total = num(data.total, hits.length);
        state.pass1Rows = hits.length;
        if (!Object.prototype.hasOwnProperty.call(data, 'deep')) {
          state.isRemote = true;
          paint();
          settle();
          return;
        }
        state.deep = !!data.deep;
        if (!state.deep) {
          state.notice = String(data.notice || providerNotice());
          paint();
          settle();
          return;
        }
        paint();
        scan(gen, '');
      })
      .catch(function(){
        if (gen !== state.gen) return;
        state.loading = false;
        state.failed = true;
        paint();
        settle();
      });
  }

  function scan(gen, cursor){
    if (gen !== state.gen) return;
    state.scanning = true;
    state.scanError = false;
    paint();
    fetchJSON('/api/session_search?id=' + encode(state.sid) + '&q=' + encode(state.q) +
              '&deep=1&cursor=' + encode(cursor))
      .then(function(data){
        if (gen !== state.gen) return;
        if (data && data.busy === true) {
          setTimeout(function(){ if (gen === state.gen) scan(gen, cursor); }, BUSY_RETRY_MS);
          return;
        }
        if (data && data.error) throw new Error(String(data.error));
        var items = (data && Array.isArray(data.items)) ? data.items : [];
        addRows(items.map(function(r){ return normalise(r); }), true);
        if (data && typeof data.share === 'number') state.share = data.share;
        state.skipped += num(data && data.skipped, 0);
        state.thinkingHidden += num(data && data.thinking_hidden, 0);
        state.missed = num(data && data.missed, state.missed);
        state.cursor = (data && data.cursor) ? String(data.cursor) : '';
        if (!state.continued && state.scanTotal >= SLICE_PAUSE && state.cursor) {
          state.scanning = false;
          state.paused = true;
          paint();
          settle();
          return;
        }
        if (state.cursor) {
          setTimeout(function(){ scan(gen, state.cursor); }, 0);
          return;
        }
        state.scanning = false;
        paint();
        settle();
      })
      .catch(function(){
        if (gen !== state.gen) return;
        state.scanning = false;
        state.scanError = true;
        paint();
        settle();
      });
  }

  function resume(){
    if (!state.paused) return;
    state.paused = false;
    state.continued = true;
    scan(state.gen, state.cursor);
  }

  function run(sid, q){
    clearTimeout(state.timer);
    settle();
    var gen = ++state.gen;
    var done = new Promise(function(res){ state.waiters.push(res); });
    state.sid = String(sid == null ? '' : sid);
    state.q = String(q == null ? '' : q).trim();
    resetResults();
    if (!state.q) {
      paint();
      settle();
      return Promise.resolve();
    }
    state.loading = true;
    paint();
    state.timer = setTimeout(function(){ pass1(gen); }, DEBOUNCE_MS);
    return done;
  }

  function reset(){
    clearTimeout(state.timer);
    state.gen++;
    resetResults();
    settle();
    paint();
  }

  // ---- openers --------------------------------------------------------

  function canRoute(){
    return window.UI && UI.nav && typeof UI.nav.open === 'function' &&
      typeof UI.nav.has === 'function' && UI.nav.has('session:item');
  }

  function legacyMatch(row, rows, field){
    // Remote search rows have no ids. Only a unique match can identify a file
    // or command; identical commands at the same time cannot be disambiguated.
    var matches = (rows || []).filter(function(r){
      return r && r[field] === row.text && (!row.t || r.t === row.t);
    });
    return matches.length === 1 ? matches[0] : null;
  }

  function destination(row, d){
    if (row.kind === 'thinking') return {kind:'thinking'};
    if (row.agent && canRoute() && !row._agentMissing) return {kind:'agent'};
    if (row.route && canRoute()) return {kind:'route'};
    if (CALL_KINDS[row.kind] && callId(row) && !row.agent) return {kind:'call'};
    if (!row.id && !row.key && !row.route && !row.agent && state.view) {
      if (row.kind === 'file' && typeof state.view.openFile === 'function') {
        var file = legacyMatch(row, d.files, 'path');
        if (file) return {kind:'file', item:file};
      }
      if (row.kind === 'command' && typeof state.view.openCommand === 'function') {
        var cmd = legacyMatch(row, d.commands, 'cmd');
        if (cmd) return {kind:'legacyCommand', item:cmd};
      }
    }
    return {kind:'text'};
  }

  function callId(row){
    if (row.kind === 'output' && row.step) return row.step;
    // Quick projections without a record id carry a synthetic identity for
    // dedupe, but that identity cannot be used to open a real record.
    return String(row.id).startsWith('@') ? '' : row.id;
  }

  function gotoOf(row){
    var kind = row.kind === 'output' ? 'command' : row.kind;
    var id = callId(row);
    var key = kind === 'command' ? id : row.key || id;
    var timeline = ['prompt','narration','command','decision','permission','question'].includes(kind);
    if (row.agent || (!row.t && !(timeline && key))) return null;
    return { kind: kind, key: key || '', id: id || '', t: row.t || '', sid: state.sid };
  }

  function popupRow(row, note){
    var text = row.text || row.snippet || '';
    if (row.decision && typeof decisionMd === 'function') {
      try { text = decisionMd(row.decision) || text; } catch(e){}
    }
    if (note) text = text ? (text + '\n\n' + note) : note;
    if (typeof openText === 'function') {
      openText(row.label || row.kind || 'Result', tagoOrEmpty(row.t), text, { goto: row.kind === 'thinking' ? null : gotoOf(row) });
    }
  }

  function openAgent(row, fresh){
    if (UI.view && UI.view.current() === 'classic' && UI.route && UI.route.rememberView) {
      UI.route.rememberView();
    }
    UI.nav.open('session:item', {
      route: { name: 'session.agents', sid: state.sid, value: row.agent },
      focus: row.agent,
      at: { step: row.step, snippet: row.snippet, marks: row.marks },
      key: row.key || '', agentRow: fresh
    });
  }

  function openRoute(row){
    var route = { name: row.route.name, sid: state.sid, value: row.route.value };
    if (row.id) route.id = row.id;
    UI.nav.open('session:item', { route: route });
  }

  async function findAgent(row, current){
    try {
      // The last session poll may predate the agent. A full response with a
      // steps list confirms the transcript; the provider's empty response has none.
      var r = await fetch('/api/agent?id=' + encode(state.sid) + '&agent=' + encode(row.agent) +
        '&full=1&at=' + encode(row.step), {credentials:'same-origin'});
      var d = r.ok ? await r.json() : null;
      if (!current()) return;
      if (d && Array.isArray(d.steps)) {
        openAgent(row, {aid:row.agent, desc:d.task || 'Agent', running:d.running});
        return;
      }
      if (r.status !== 404 && (!d || d.error || !Array.isArray(d.messages))) throw new Error('agent lookup failed');
      row._agentMissing = true;
      openPopup(row, 'This agent’s transcript is no longer on disk.');
    } catch(e) {
      if (current()) openPopup(row, 'Couldn’t load this agent’s transcript.');
    }
  }

  function openCallRow(row){
    var id = callId(row);
    if (typeof openCall !== 'function' || !id) { popupRow(row, ''); return; }
    openCall(id, {
      sid: state.sid,
      title: row.label || 'Command',
      when: tagoOrEmpty(row.t),
      cmd: row.text,
      row: row,
      full: true,
      goto: gotoOf(row)
    });
  }

  function owningPrompt(when){
    var at = typeof when === 'number' ? when : Date.parse(when), best = -Infinity, found = null;
    (detail().requests || []).forEach(function(r){
      var t = typeof r.t === 'number' ? r.t : Date.parse(r.t);
      if (t <= at && t >= best) { best = t; found = r; }
    });
    return found;
  }

  function openThinking(row, current){
    var sid = state.sid, ref = row.ref || '', key = row.key || '';
    current = current || function(){ return true; };
    var failed = function(msg){ if (current()) popupRow(row, msg || ''); };
    if (typeof fetch !== 'function') { failed(''); return; }
    var tries = 0;
    function load(){
      if (!current()) return;
      fetch('/api/thinking?id=' + encode(sid) + '&ref=' + encode(ref) + '&key=' + encode(key),
            { credentials: 'same-origin' })
        .then(function(r){
          if (!r || !r.ok) {
            var st = r && r.status;
            if (st === 403) throw new Error(REMOTE_NOTICE);
            if (st === 404) throw new Error('That thinking block is no longer in this session\u2019s log.');
            throw new Error('Couldn\u2019t load this thinking block.');
          }
          return r.json();
        })
        .then(function(d){
          if (!current()) return;
          if (d && d.busy === true) {
            // Both scan slots are in use. Retry rather than open an empty popup.
            tries++;
            if (tries <= 5) {
              try {
                if (window.UI && typeof UI.toast === 'function') UI.toast('Thinking is busy; retrying\u2026');
              } catch(e){}
              setTimeout(load, 300 * tries);
              return;
            }
            throw new Error('Thinking is busy right now. Try again in a moment.');
          }
          if (!d) throw new Error('Couldn\u2019t load this thinking block.');
          var text = String(d.text || '');
          var title = 'Claude\u2019s thinking';
          var when = tagoOrEmpty(d.t);
          var goto = null;
          if (d.goto) {
            if (d.goto.agent || d.goto.step != null) {
              var aid = d.goto.agent || d.agent || '';
              goto = { kind: 'agent', agent: aid, focus: aid, step: d.goto.step,
                       key: d.goto.key || '', sid: sid };
            } else if (d.goto.kind === 'prompt' && !d.goto.key && !d.goto.id) {
              var prompt = owningPrompt(d.goto.t || d.t);
              if (prompt) goto = {kind:'prompt', key:prompt.id || '', t:prompt.t, sid:sid, fallback:true};
            } else {
              goto = { kind: d.goto.kind || 'narration', key: d.goto.key || d.goto.id || '',
                       t: d.goto.t || d.t, sid: sid };
            }
          }
          if (typeof openText === 'function') openText(title, when, '', { goto: goto });

          var whenEl = byId('msgwhen');
          if (whenEl && window.UI && typeof UI.chip === 'function') {
            try { whenEl.appendChild(UI.chip('Thinking', { kind: 'badge', tone: 'meta' })); } catch(e){}
          }
          if (whenEl) {
            var who = d.agent ? (d.agent_name || d.agent) : 'main conversation';
            try { whenEl.appendChild(mk('span', 'ss-think-who', who)); } catch(e){}
          }

          var body = byId('msgbody');
          if (body) {
            var escFn = typeof esc === 'function' ? esc : function(s){ return String(s); };
            body.className = 'msgbody mdmode';
            var over = '';
            if (typeof d.len === 'number' && d.len > text.length) {
              over = 'Showing the first ' + numFmt(text.length) + ' of ' + numFmt(d.len) + ' characters.';
            }
            body.innerHTML = '<div class="ss-think-pre">' + escFn(text) + '</div>' +
              (over ? '<p class="ss-think-note">' + escFn(over) + '</p>' : '') +
              '<p class="ss-think-note">' + escFn(THINK_NOTE) + '</p>';
          }
        })
        .catch(function(err){ failed(err && err.message ? err.message : ''); });
    }
    load();
  }

  function setPopupNav(open, i, n){
    if (typeof _setNav === 'function') _setNav(open, i, n);
  }

  function openPopup(row, note){
    var d = detail(), gen = state.gen;
    var entries = state.rows.map(function(r){ return {row:r, dest:destination(r, d)}; })
      .filter(function(e){ return e.row === row || !['route','agent','file'].includes(e.dest.kind); });
    function step(i){
      if (gen !== state.gen || !entries[i]) return;
      var ticket = ++state.opening, entry = entries[i], dest = entry.dest;
      var current = function(){ return gen === state.gen && ticket === state.opening; };
      if (entry.row === row && note) popupRow(row, note);
      else if (dest.kind === 'thinking') openThinking(entry.row, current);
      else if (dest.kind === 'call') openCallRow(entry.row);
      else if (dest.kind === 'legacyCommand') state.view.openCommand(dest.item);
      else popupRow(entry.row, entry.row._agentMissing ? 'This agent’s transcript is no longer on disk.' : '');
      // Some Classic openers install their own list navigation. Install this
      // search snapshot afterwards so Next stays within the search results.
      setPopupNav(step, i, entries.length);
    }
    step(entries.findIndex(function(e){ return e.row === row; }));
  }

  function open(i){
    var row = state.rows[i];
    if (!row) return;
    var gen = state.gen, ticket = ++state.opening;
    var dest = destination(row, detail());
    setPopupNav(null, 0, 0);
    var button = (state.els.buttons || [])[i];
    if (button) button.focus({preventScroll:true});
    if (dest.kind === 'agent') {
      if (agentListed(row.agent)) openAgent(row);
      else findAgent(row, function(){ return gen === state.gen && ticket === state.opening; });
    } else if (dest.kind === 'route') openRoute(row);
    else if (dest.kind === 'file') state.view.openFile(dest.item);
    else openPopup(row);
  }

  // ---- public surface -------------------------------------------------

  // Detach one inactive search without losing its progressively loaded rows.
  // Changing the generation prevents a late response from writing to the new host.
  function park(host){
    if (!host || host !== state.host) return;
    clearTimeout(state.timer);
    settle();
    parked = state;
    clear(host);
    state = newState(state.gen + 1);
  }

  function restore(host, sid, q){
    if (!parked || parked.host !== host) return false;
    var saved = parked;
    parked = null;
    if (!saved.q || saved.sid !== sid || saved.q !== q) return false;
    saved.gen = state.gen + 1;
    state = saved;
    host.appendChild(state.els.root);
    if (state.loading) pass1(state.gen);
    else if (state.scanning) scan(state.gen, state.cursor);
    return true;
  }

  function mount(host, view){
    if (!host) return;
    if (parked && parked.host === host) parked = null;
    state.host = host;
    state.view = view || null;
    try {
      if (host.classList && typeof host.classList.add === 'function') host.classList.add('ss-host');
    } catch(e){}
    state.els = {};
    build();
    paint();
  }

  window.SessionSearch = {
    mount: mount,
    run: run,
    open: open,
    reset: reset,
    park: park,
    restore: restore,
    openThinking: openThinking
  };
})();

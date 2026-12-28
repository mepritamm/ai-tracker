// Cross-session usage is calculated by the server; this view only draws it.
window.CR = window.CR || {};
window.CR.insights = (function () {
  'use strict';
  var root, ctx, serial = 0, days = 7, day = '';
  var NS = 'http://www.w3.org/2000/svg';
  function el(tag, text) {
    if (window.UI && typeof window.UI.h === 'function') return window.UI.h(tag, {}, text == null ? [] : [String(text)]);
    var n = document.createElement(tag); if (text != null) n.textContent = String(text); return n;
  }
  function svg(tag) { return document.createElementNS(NS, tag); }
  function title(node, text) { var t = svg('title'); t.textContent = text; node.appendChild(t); }
  function chart(label, height) { var s = svg('svg'); s.setAttribute('viewBox', '0 0 600 ' + Math.max(height, 28)); s.setAttribute('role', 'img'); s.setAttribute('aria-label', label); s.classList.add('insights-chart'); return s; }
  // One shared series ramp for both views (tokens.css): --series-1..8, then
  // --series-other for the ninth-and-later fold. No private insight palette.
  function seriesFill(slot) {
    return (slot === 'other' || slot == null || slot >= 8)
      ? 'var(--series-other)'
      : 'var(--series-' + (slot + 1) + ')';
  }
  function rect(s, x, y, w, h, label, slot) {
    var r = svg('rect'); r.setAttribute('x', x); r.setAttribute('y', y); r.setAttribute('width', Math.max(0, w)); r.setAttribute('height', h);
    r.setAttribute('rx', '2'); r.setAttribute('fill', slot == null ? 'currentColor' : seriesFill(slot));
    title(r, label); s.appendChild(r); return r;
  }
  function table(headers, rows) {
    var t = el('table'), tr = el('tr'), head = el('thead'), body = el('tbody');
    headers.forEach(function (x) { tr.appendChild(el('th', x)); }); head.appendChild(tr); t.appendChild(head);
    rows.forEach(function (row) { var r = el('tr'); row.forEach(function (x) { r.appendChild(el('td', x)); }); body.appendChild(r); });
    t.appendChild(body); return t;
  }
  function section(name) {
    var s = el('section');
    s.className = 'insights-panel ui-card';
    s.setAttribute('data-kind', 'panel');
    s.setAttribute('data-density', 'comfortable');
    s.appendChild(el('h2', name));
    return s;
  }
  // Window picker: the shared segmented control (tabs role) when the
  // primitive layer is present; a plain select in isolated harnesses.
  function windowControl() {
    var values = [1, 2, 7, 30, 90];
    if (window.UI && typeof window.UI.seg === 'function') {
      return window.UI.seg(values.map(function (n) {
        return { value: n, label: n + (n === 1 ? ' day' : ' days') };
      }), {
        role: 'tabs',
        value: days,
        class: 'insights-window',
        onChange: function (v) { days = Number(v); day = ''; load(); }
      });
    }
    var label = el('label', 'Window '), select = el('select'); select.setAttribute('aria-label', 'Usage window');
    values.forEach(function (n) { var option = el('option', n + (n === 1 ? ' day' : ' days')); option.value = n; if (n === days) option.selected = true; select.appendChild(option); });
    select.addEventListener('change', function () { days = Number(select.value); day = ''; load(); }); label.appendChild(select);
    return label;
  }
  function money(n) { return '$' + Number(n || 0).toFixed(4); }
  function seriesName(x) { return x.model + (x.who ? ' (sub-agent)' : ''); }
  function draw(data) {
    if (!root) return;
    root.replaceChildren();
    var page = el('div'); page.className = 'insights-page'; root.appendChild(page);
    page.appendChild(el('h1', 'Insights'));
    var controls = el('div'); controls.className = 'insights-controls';
    controls.appendChild(windowControl());
    var dayLabel = el('label', 'Timeline day '), dayInput = el('input'); dayInput.type = 'date'; dayInput.value = data.day || ''; if (data.day_min) dayInput.min = data.day_min; if (data.day_max) dayInput.max = data.day_max;
    dayInput.addEventListener('change', function () { day = dayInput.value; load(); }); dayLabel.appendChild(dayInput); controls.appendChild(dayLabel); page.appendChild(controls);
    if (data.note) page.appendChild(el('p', data.note));
    if (data.ready === false) return;
    page.appendChild(el('p', 'Cache built: ' + (data.built_pct || 0) + '%; oversized records skipped (whole cache): ' + (data.oversized || 0) + '.'));
    var spend = section('Spend over time'); spend.appendChild(el('p', 'Total ' + money(data.spend.total) + (data.spend.unpriced ? ' (partial; ' + data.spend.unpriced + ' unpriced records)' : '') + ' - priced when recorded.'));
    if (data.spend.caveat) spend.appendChild(el('p', data.spend.caveat));
    var buckets = data.spend.buckets || [], legend = data.spend.legend || [], names = legend.map(seriesName), max = Math.max.apply(null, [0].concat(buckets.map(function (b) { return b.total; })));
    if (buckets.length) {
      var graph = chart('Spend by ' + data.spend.bucket_size, buckets.length * 22);
      var rows = [];
      buckets.forEach(function (bucket, i) {
        var x = 0; bucket.series.forEach(function (item) {
          var ix = names.indexOf(seriesName(item)); if (ix < 0) ix = 'other';
          var width = max ? item.usd * 600 / max : 0;
          rect(graph, x, i * 22, width, 16, bucket.label + ' ' + seriesName(item) + ': ' + money(item.usd), ix); x += width;
          rows.push([bucket.label, seriesName(item), money(item.usd)]);
        });
      }); spend.appendChild(graph);
      var legendEl = el('div'); legendEl.className = 'insights-legend';
      names.forEach(function (name, i) { var item = el('span'), mark = el('span'); mark.className = 'insights-swatch'; mark.style.background = seriesFill(i); item.appendChild(mark); item.appendChild(document.createTextNode(name)); legendEl.appendChild(item); });
      spend.appendChild(legendEl);
      spend.appendChild(table(['Period', 'Model', 'Cost'], rows));
    } else spend.appendChild(el('p', 'No recorded spend in this window.'));
    page.appendChild(spend);
    var tools = section('Tool distribution'), items = data.tools.items || [];
    if (items.length) {
      var toolGraph = chart('Tool calls', Math.min(items.length, 40) * 20), maxCalls = Math.max.apply(null, items.map(function (r) { return r.count; }));
      items.slice(0, 40).forEach(function (r, i) { rect(toolGraph, 0, i * 20, maxCalls ? 600 * r.count / maxCalls : 0, 14, r.server + ' / ' + r.name + ': ' + r.count, null); });
      tools.appendChild(toolGraph);
    }
    tools.appendChild(table(['Server', 'Tool', 'Calls'], items.map(function (r) { return [r.server, r.name, r.count]; })));
    tools.appendChild(el('p', 'Configured servers with no calls: ' + ((data.tools.dead_weight || []).join(', ') || 'none'))); page.appendChild(tools);
    var commands = section('Command failures and timing');
    var commandRows = data.commands || [];
    if (commandRows.length) {
      var commandGraph = chart('Command failures', Math.min(commandRows.length, 40) * 20), maxFailures = Math.max.apply(null, commandRows.map(function (r) { return r.failures; }));
      commandRows.slice(0, 40).forEach(function (r, i) { rect(commandGraph, 0, i * 20, maxFailures ? 600 * r.failures / maxFailures : 0, 14, r.head + ': ' + r.failures + ' failures', null); });
      commands.appendChild(commandGraph);
    }
    commands.appendChild(table(['Command', 'Calls', 'Failures', 'p50 ms', 'p95 ms'], commandRows.map(function (r) {
      return [r.head, r.count, r.failures, r.p50_ms == null ? 'Not reported' : r.p50_ms, r.p95_ms == null ? 'Not reported' : r.p95_ms];
    }))); page.appendChild(commands);
    var timeline = section('Agent day timeline'), lanes = data.timeline || [], timelineChart = chart('Session activity', lanes.length * 28), timelineRows = [];
    lanes.forEach(function (lane, i) {
      lane.spans.forEach(function (span) {
        var start = (span.t0 - data.day_start) / (data.day_end - data.day_start) * 600;
        var width = (span.t1 - span.t0) / (data.day_end - data.day_start) * 600;
        var r = rect(timelineChart, start, i * 28 + (span.who ? 12 : 2), width, 8, lane.sid + (span.who ? ' sub-agent ' + span.who : ' session'), null);
        r.addEventListener('click', function () { if (ctx && typeof ctx.go === 'function') ctx.go('detail', lane.sid); });
        timelineRows.push([lane.sid, span.who || 'Session', new Date(span.t0 * 1000).toLocaleTimeString(), new Date(span.t1 * 1000).toLocaleTimeString()]);
      });
    });
    if (lanes.length) { timeline.appendChild(timelineChart); timeline.appendChild(el('p', 'Day axis: 00:00 to 24:00')); }
    else timeline.appendChild(el('p', 'No recorded activity on this day.'));
    var tt = table(['Session', 'Lane', 'Start', 'End'], timelineRows);
    Array.from(tt.querySelectorAll('tbody tr')).forEach(function (row, i) { var id = timelineRows[i][0], button = el('button', id); button.type = 'button'; button.addEventListener('click', function () { if (ctx && typeof ctx.go === 'function') ctx.go('detail', id); }); row.firstChild.replaceChildren(button); });
    timeline.appendChild(tt); page.appendChild(timeline);
  }
  function load() {
    if (!root) return;
    var token = ++serial, url = '/api/insights?days=' + days + '&tz=' + new Date().getTimezoneOffset() + (day ? '&day=' + encodeURIComponent(day) : '');
    root.textContent = 'Loading Insights...';
    fetch(url).then(function (r) { if (!r.ok) throw new Error('request failed'); return r.json(); }).then(function (data) { if (token === serial) draw(data); }).catch(function () { if (token === serial) root.textContent = 'Insights unavailable.'; });
  }
  return { mount: function (node, context) { root = node; ctx = context; }, load: load, draw: draw };
})();

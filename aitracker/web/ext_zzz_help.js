// ext_zzz_help.js — Setup and Help, the fifth Control Room view (id `help`).
//
// Sorts after every other ext_* file on purpose: a load-time throw here can
// kill nothing that comes after it. The file is an IIFE, touches no DOM at
// load, and wraps its whole body so a failure leaves window.CR.help unset —
// boot's top-bar entry and `?` then say "Setup and Help failed to load"
// instead of doing nothing (plan §6.1).
//
// Content and done-ness are server-owned: GET /api/help (help_content.py)
// and GET /api/help/state (help_state.py). This file only renders them.
(function () {
  'use strict';
  try {
    window.CR = window.CR || {};

    // One top-level binding, so the UI-module identifier ratchet sees one
    // name from this file. Helpers hang off HELP as anonymous functions.
    var HELP = {
      manifest: null,
      state: null,
      slot: null,
      ctx: null,
      returnView: 'board'
    };

    HELP.STATUS_WORDS = {
      done: 'Done',
      default: 'Already set (default)',
      todo: 'To do',
      optional: 'Optional',
      blocked: 'Cannot start yet',
      unknown: 'Check on this machine',
      info: 'Info'
    };

    HELP.h = function (tag, attrs, kids) {
      var el = document.createElement(tag);
      if (attrs) {
        Object.keys(attrs).forEach(function (k) {
          var v = attrs[k];
          if (v == null || v === false) return;
          if (k === 'class') el.className = v;
          else if (k === 'text') el.textContent = String(v);
          else if (k === 'hidden') el.hidden = !!v;
          else if (k === 'onclick' && typeof v === 'function') el.addEventListener('click', v);
          else el.setAttribute(k, v === true ? '' : String(v));
        });
      }
      (kids || []).forEach(function (c) {
        if (c == null || c === false) return;
        if (typeof c === 'string' || typeof c === 'number') {
          el.appendChild(document.createTextNode(String(c)));
        } else {
          el.appendChild(c);
        }
      });
      return el;
    };

    HELP.clear = function (node) {
      if (!node) return;
      // Real DOM has firstChild; the Node test shim only has _children.
      while (node.firstChild || (node._children && node._children.length)) {
        node.removeChild(node.firstChild || node._children[0]);
      }
    };

    HELP.fmt = function (value) {
      if (value === true) return 'on';
      if (value === false) return 'off';
      if (value == null || value === '') return '—';
      if (Array.isArray(value)) return value.length ? value.join(' ') : '—';
      if (typeof value === 'object') {
        try { return JSON.stringify(value); } catch (e) { return String(value); }
      }
      return String(value);
    };

    HELP.statusWord = function (status) {
      return HELP.STATUS_WORDS[status] || HELP.STATUS_WORDS.info;
    };

    // Status chips ride UI.chip's semantic state tone. The cr-help-chip--
    // classes stay as test/behaviour hooks; their CSS moved to ui.css.
    HELP.STATUS_STATE = {
      done: 'done',
      default: 'pending',
      todo: 'awaiting',
      optional: 'pending',
      blocked: 'failed',
      unknown: 'idle',
      info: 'idle'
    };

    HELP.statusChip = function (status) {
      var key = status || 'info';
      return UI.chip(HELP.statusWord(status), {
        kind: 'badge',
        tone: 'state',
        state: HELP.STATUS_STATE[key] || 'idle',
        class: 'cr-help-chip cr-help-chip--' + key
      });
    };

    // --- Edit this topic (P5) -------------------------------------------------
    // The server owns the allowlist and the limits; this UI only renders them.
    HELP.editHint = null;

    HELP.viewerCanEdit = function () {
      var v = HELP.state && HELP.state.viewer;
      return !!(v && v.local && !v.readonly);
    };

    HELP.editRecord = function (target) {
      var edits = (HELP.manifest && HELP.manifest.edits) || {};
      return edits[target] || null;
    };

    HELP.editableFields = function (kind) {
      var table = (HELP.manifest && HELP.manifest.editable) || {};
      var fallback = {
        topic: ['title', 'summary', 'body'], guide: ['title', 'summary'],
        step: ['title', 'body'], hint: ['text']
      };
      return (table[kind] || fallback[kind] || []).slice();
    };

    HELP.fieldMax = function (field) {
      var table = (HELP.manifest && HELP.manifest.field_max) || {};
      var fallback = { title: 120, summary: 400, body: 20000, text: 160 };
      return table[field] || fallback[field] || 20000;
    };

    HELP.editedChip = function (target) {
      var rec = HELP.editRecord(target);
      if (!rec) return null;
      var chip = UI.chip(rec.builtin_changed ? 'Edited · built-in text changed since' : 'Edited', {
        kind: 'badge',
        tone: 'unread',
        class: 'cr-help-chip--edited'
      });
      chip.setAttribute('data-edited', target);
      return chip;
    };

    HELP.compareBlock = function (target) {
      var rec = HELP.editRecord(target);
      if (!rec || !rec.builtin_changed) return null;
      var builtin = rec.builtin || {};
      var fields = Object.keys(builtin);
      if (!fields.length) return null;
      return HELP.h('details', { class: 'cr-help-compare' }, [
        HELP.h('summary', {}, ['Compare']),
        HELP.h('div', { class: 'cr-help-compare-body' }, fields.map(function (field) {
          return HELP.h('div', { class: 'cr-help-compare-field', 'data-field': field }, [
            HELP.h('div', { class: 'cr-help-compare-label' }, [field]),
            HELP.h('pre', { class: 'cr-help-compare-text' }, [String(builtin[field])])
          ]);
        }))
      ]);
    };

    HELP.editButton = function (target, onClick) {
      if (!HELP.viewerCanEdit()) return null;
      var btn = UI.button('Edit', {
        kind: 'outline', size: 'sm', class: 'cr-help-edit', onClick: onClick
      });
      btn.setAttribute('data-edit-target', target);
      return btn;
    };

    HELP.showFormError = function (node, message) {
      HELP.clear(node);
      node.appendChild(document.createTextNode(String(message)));
      node.hidden = false;
    };

    HELP.editInput = function (field, value) {
      var max = HELP.fieldMax(field);
      var isBody = field === 'body';
      var input = HELP.h(isBody ? 'textarea' : 'input', {
        class: 'cr-help-edit-input',
        'data-field': field,
        'aria-label': field,
        maxlength: max,
        rows: isBody ? 14 : null
      });
      input.value = value == null ? '' : String(value);
      var counter = HELP.h('span', { class: 'cr-help-edit-count' }, [
        input.value.length + ' / ' + max
      ]);
      input.addEventListener('input', function () {
        if (input.value.length > max) input.value = input.value.slice(0, max);
        HELP.clear(counter);
        counter.appendChild(document.createTextNode(input.value.length + ' / ' + max));
      });
      return HELP.h('label', { class: 'cr-help-edit-field' }, [
        HELP.h('span', { class: 'cr-help-edit-label' }, [field]),
        input,
        counter
      ]);
    };

    HELP.postOverride = function (payload) {
      return window.fetch('/api/help/override', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      }).then(function (r) {
        return r.json().then(function (body) {
          return { status: r.status, body: body };
        });
      });
    };

    HELP.applyOverrideResponse = function (target, body) {
      var manifest = HELP.manifest;
      if (!manifest || !body || !body.item) return;
      var kind = target.split(':')[0];
      var ident = target.slice(kind.length + 1);
      var item = body.item;
      if (kind === 'topic') {
        manifest.topics = (manifest.topics || []).map(function (t) {
          return t.id === ident ? item : t;
        });
      } else if (kind === 'guide') {
        manifest.guides = (manifest.guides || []).map(function (g) {
          return g.id === ident ? item : g;
        });
      } else if (kind === 'step') {
        var dot = ident.indexOf('.');
        var gid = ident.slice(0, dot);
        var sid = ident.slice(dot + 1);
        (manifest.guides || []).forEach(function (g) {
          if (g.id !== gid) return;
          g.steps = (g.steps || []).map(function (s) {
            return s.id === sid ? item : s;
          });
        });
      } else if (kind === 'hint') {
        manifest.hints = manifest.hints || {};
        manifest.hints[ident] = item.text;
      }
      manifest.edits = manifest.edits || {};
      if (body.edits) manifest.edits[target] = body.edits;
      else delete manifest.edits[target];
      if (body.version) manifest.version = body.version;
    };

    HELP.saveFields = function (target, values, original, done) {
      var fields = HELP.editableFields(target.split(':')[0]);
      var changed = fields.filter(function (field) {
        var before = original[field] == null ? '' : String(original[field]);
        var after = values[field] == null ? '' : String(values[field]);
        return before !== after;
      });
      if (!changed.length) { done(null); return; }
      var failure = null;
      var chain = Promise.resolve();
      changed.forEach(function (field) {
        chain = chain.then(function () {
          if (failure) return null;
          return HELP.postOverride({
            target: target, field: field, value: values[field]
          }).then(function (res) {
            if (res.status !== 200 || !res.body || !res.body.ok || res.body.error) {
              failure = (res.body && res.body.error) || 'Save failed';
              return;
            }
            HELP.applyOverrideResponse(target, res.body);
          }, function () { failure = 'Save failed'; });
        });
      });
      chain.then(function () { done(failure); });
    };

    HELP.resetTarget = function (target, done) {
      HELP.postOverride({ target: target, reset: true }).then(function (res) {
        if (res.status !== 200 || !res.body || !res.body.ok || res.body.error) {
          done((res.body && res.body.error) || 'Reset failed');
          return;
        }
        HELP.applyOverrideResponse(target, res.body);
        done(null);
      }, function () { done('Reset failed'); });
    };

    HELP.editForm = function (target, kind, item, opts) {
      opts = opts || {};
      var fields = HELP.editableFields(kind);
      var original = {};
      fields.forEach(function (field) { original[field] = item[field]; });
      var form = HELP.h('form', { class: 'cr-help-editform', 'data-target': target });
      var error = HELP.h('div', {
        class: 'cr-help-edit-error', role: 'alert', hidden: true
      });
      var inputs = {};
      fields.forEach(function (field) {
        var row = HELP.editInput(field, item[field]);
        inputs[field] = row.querySelectorAll('.cr-help-edit-input')[0];
        form.appendChild(row);
      });
      var actions = HELP.h('div', { class: 'cr-help-edit-actions' }, [
        UI.button('Save', { kind: 'solid', size: 'sm', class: 'cr-help-save' }),
        UI.button('Cancel', { kind: 'outline', size: 'sm', class: 'cr-help-cancel' })
      ]);
      if (HELP.editRecord(target)) {
        actions.appendChild(UI.button('Reset to built-in', {
          kind: 'outline', size: 'sm', class: 'cr-help-reset'
        }));
      }
      form.appendChild(error);
      form.appendChild(actions);
      function doSave() {
        var values = {};
        fields.forEach(function (field) { values[field] = inputs[field].value; });
        HELP.saveFields(target, values, original, function (failure) {
          if (failure) { HELP.showFormError(error, failure); return; }
          if (opts.onDone) opts.onDone();
        });
      }
      form.addEventListener('submit', function (e) {
        if (e && e.preventDefault) e.preventDefault();
        doSave();
      });
      var save = actions.querySelectorAll('.cr-help-save')[0];
      save.addEventListener('click', doSave);
      var cancel = actions.querySelectorAll('.cr-help-cancel')[0];
      cancel.addEventListener('click', function () {
        if (opts.onCancel) opts.onCancel();
      });
      var reset = actions.querySelectorAll('.cr-help-reset')[0];
      if (reset) {
        reset.addEventListener('click', function () {
          if (!window.confirm(
            'Replace your text with the built-in text? Your edit is removed.'
          )) return;
          HELP.resetTarget(target, function (failure) {
            if (failure) { HELP.showFormError(error, failure); return; }
            if (opts.onDone) opts.onDone();
          });
        });
      }
      return form;
    };

    HELP.topic = function (id) {
      var topics = (HELP.manifest && HELP.manifest.topics) || [];
      for (var i = 0; i < topics.length; i++) if (topics[i].id === id) return topics[i];
      return null;
    };

    HELP.guide = function (id) {
      var guides = (HELP.manifest && HELP.manifest.guides) || [];
      for (var i = 0; i < guides.length; i++) if (guides[i].id === id) return guides[i];
      return null;
    };

    HELP.guides = function () {
      var guides = ((HELP.manifest && HELP.manifest.guides) || []).slice();
      guides.sort(function (a, b) { return (a.rank || 0) - (b.rank || 0); });
      return guides;
    };

    HELP.stepState = function (gid, sid) {
      var key = gid + '.' + sid;
      var steps = (HELP.state && HELP.state.steps) || {};
      return steps[key] || { status: 'unknown', detail: '', needs: [] };
    };

    HELP.guideCounts = function (guide) {
      var fromServer = HELP.state && HELP.state.guides && HELP.state.guides[guide.id];
      if (fromServer) return fromServer;
      var done = 0;
      (guide.steps || []).forEach(function (step) {
        var st = HELP.stepState(guide.id, step.id).status;
        if (st === 'done' || st === 'default') done++;
      });
      return { done: done, total: (guide.steps || []).length, optional_open: 0 };
    };

    HELP.firstOpenStep = function (guide) {
      var steps = guide.steps || [];
      for (var i = 0; i < steps.length; i++) {
        var st = HELP.stepState(guide.id, steps[i].id).status;
        if (st !== 'done' && st !== 'default') return steps[i].id;
      }
      return steps.length ? steps[0].id : '';
    };

    HELP.stepById = function (guide, sid) {
      var steps = guide.steps || [];
      for (var i = 0; i < steps.length; i++) if (steps[i].id === sid) return steps[i];
      return null;
    };

    HELP.humanKey = function (key) {
      var words = String(key || '').toLowerCase().split('_').filter(Boolean);
      if (!words.length) return String(key || '');
      words[0] = words[0].charAt(0).toUpperCase() + words[0].slice(1);
      return words.join(' ');
    };

    HELP.sameValue = function (a, b) {
      if (a === b) return true;
      try { return JSON.stringify(a) === JSON.stringify(b); } catch (e) { return false; }
    };

    HELP.topicForSetting = function (manifest, key) {
      var topics = (manifest && manifest.topics) || [];
      for (var i = 0; i < topics.length; i++) {
        if ((topics[i].settings || []).indexOf(key) >= 0) return topics[i];
      }
      return null;
    };

    HELP.stepsForAction = function (manifest, actionId) {
      var out = [];
      ((manifest && manifest.guides) || []).forEach(function (g) {
        (g.steps || []).forEach(function (s, idx) {
          if (s.action === actionId) out.push({ guide: g, step: s, index: idx });
        });
      });
      return out;
    };

    HELP.actionTitle = function (id, action, uses) {
      if (uses.length) return uses[0].step.title;
      if (action && action.key) {
        var label = HELP.humanKey(action.key);
        if (action.kind === 'cfg') {
          return action.value != null ? label + ' = ' + HELP.fmt(action.value) : 'Set ' + label;
        }
        return label;
      }
      return String(id || '').replace(/^(cfg|block|secret):/, '').replace(/[=:]/g, ' ');
    };

    // --- Go do it in the app / Show me (P8) -----------------------------------
    // Steps with no inline write hand off to the exact Config section in one
    // reused named tab. The `show` query is the opt-in Show me: the app tab
    // rings that one control and never runs it.
    HELP.BLOCK_GOTO = {
      service: ['Server', 'blk:service'],
      update: ['Server', 'blk:update'],
      tunnel: ['Tunnel', 'blk:tunnel'],
      wrappers: ['Models', 'blk:wrappers'],
      litellm: ['Models', 'blk:litellm'],
      claudeLogin: ['Server', 'blk:claude-login'],
      openrouterKey: ['Server', 'blk:openrouter-key']
    };
    HELP.blockGoto = function (blockId) {
      return HELP.BLOCK_GOTO[blockId] || null;
    };
    HELP.gotoHref = function (goto) {
      if (!goto || !goto[0]) return '';
      var href = '#config/' + goto[0];
      if (goto[1]) href += '?show=' + goto[1];
      return href;
    };
    HELP.goDoIt = function (goto) {
      var href = HELP.gotoHref(goto);
      if (!href) return false;
      try { window.open(href, 'aitracker-app'); } catch (e) {}
      return true;
    };
    HELP.gotoCard = function (goto, opts) {
      opts = opts || {};
      var href = HELP.gotoHref(goto);
      if (!href) return null;
      var go = UI.button('Go do it in the app', {
        kind: 'solid', size: 'sm', icon: 'external', class: 'cr-help-go'
      });
      go.setAttribute('data-goto-section', goto[0]);
      go.setAttribute('data-goto-anchor', goto[1] || '');
      go.addEventListener('click', function () { HELP.goDoIt(goto); });
      var kids = [
        HELP.h('p', { class: 'cr-help-action-preview' }, [
          'Opens Config → ' + goto[0] + '. This guide keeps watching the server.'
        ]),
        HELP.h('div', { class: 'cr-help-do-actions' }, [go])
      ];
      if (opts.wait) {
        kids.push(HELP.h('div', { class: 'cr-help-wait' }, [
          'Waiting for the change… checks when you come back to this tab.'
        ]));
      }
      return UI.card({
        kind: 'panel', density: 'compact', class: 'cr-help-go-card', body: kids
      });
    };

    // One index for both search surfaces (the Setup and Help screen and ⌘K).
    // The manifest is server-owned; cfg is /api/help/state's snapshot of every
    // EDITABLE key, so the JS never decides which settings exist or their value.
    HELP.buildIndex = function (manifest, cfg, extra) {
      manifest = manifest && typeof manifest === 'object' ? manifest : {};
      cfg = cfg && typeof cfg === 'object' ? cfg : {};
      extra = extra || {};
      var edits = extra.edits || manifest.edits || {};
      var entries = [];
      function isEdited(target) {
        var e = edits[target];
        return !!(e && e.fields && e.fields.length);
      }
      function add(entry) {
        if (entry.text == null) {
          entry.text = [entry.title, entry.summary, entry.body, entry.key, entry.valueText]
            .filter(function (v) { return v != null && v !== ''; }).join(' ');
        }
        entries.push(entry);
      }

      (manifest.topics || []).forEach(function (t) {
        add({
          kind: 'Topic', id: t.id, title: t.title || t.id,
          summary: t.summary || '',
          body: [t.body || '', (t.settings || []).join(' '), (t.see || []).join(' ')].join(' '),
          href: '#help/topic/' + t.id,
          edited: isEdited('topic:' + t.id)
        });
      });
      (manifest.guides || []).forEach(function (g) {
        add({
          kind: 'Guide', id: g.id, title: g.title || g.id,
          summary: g.summary || '',
          body: (g.steps || []).map(function (s) { return s.title; }).join(' '),
          href: '#help/guide/' + g.id,
          edited: isEdited('guide:' + g.id)
        });
        (g.steps || []).forEach(function (s, idx) {
          add({
            kind: 'Step', id: g.id + '.' + s.id,
            title: s.title || s.id,
            summary: g.title + ' · Step ' + (idx + 1) + ' of ' + g.steps.length,
            body: [s.body || '', s.summary || '', g.summary || ''].join(' '),
            href: '#help/guide/' + g.id + '/' + s.id,
            guide: g.id, step: s.id,
            edited: isEdited('step:' + g.id + '.' + s.id)
          });
        });
      });
      Object.keys(cfg).forEach(function (key) {
        var entry = cfg[key];
        if (!entry || typeof entry !== 'object') return;
        var topic = HELP.topicForSetting(manifest, key);
        var section = '';
        if (topic) {
          var parts = String(topic.title || '').split(' — ');
          section = parts.length > 1 ? parts.slice(1).join(' — ') : topic.title;
        }
        var valueText = HELP.fmt(entry.value);
        var defaultText = HELP.fmt(entry.default);
        add({
          kind: 'Setting', id: 'cfg:' + key, key: key,
          title: HELP.humanKey(key),
          summary: section ? 'Config › ' + section : 'Config',
          body: [key, HELP.humanKey(key), valueText, defaultText, section].join(' '),
          value: entry.value, valueText: valueText,
          default: entry.default, defaultText: defaultText,
          modified: !HELP.sameValue(entry.value, entry.default),
          href: topic ? '#help/topic/' + topic.id : '#help',
          action: topic ? { kind: 'config', section: section, topic: topic.id } : null
        });
      });
      var actions = manifest.actions || {};
      Object.keys(actions).forEach(function (id) {
        var action = actions[id] || {};
        var uses = HELP.stepsForAction(manifest, id);
        var title = HELP.actionTitle(id, action, uses);
        var summary = action.kind === 'cfg'
          ? action.key + (action.value != null ? ' → ' + HELP.fmt(action.value)
            : action.input ? ' → a value you choose' : '')
          : 'Runs the same action as Config';
        var first = uses[0];
        add({
          kind: 'Action', id: id, title: title,
          summary: summary,
          body: [id, action.key || '', HELP.fmt(action.value), title,
                 uses.map(function (u) { return u.step.title; }).join(' ')].join(' '),
          value: action.value, key: action.key || '',
          href: first ? '#help/guide/' + first.guide.id + '/' + first.step.id : '#help',
          action: first ? { kind: 'step', guide: first.guide.id, step: first.step.id } : null,
          edited: first ? isEdited('step:' + first.guide.id + '.' + first.step.id) : false
        });
      });
      var ref = manifest.reference || {};
      (ref.shortcuts || []).forEach(function (row, idx) {
        var keys = String(row[0] == null ? '' : row[0]);
        var desc = String(row[1] == null ? '' : row[1]);
        add({
          kind: 'Shortcut', id: 'shortcut:' + idx, title: desc,
          summary: keys, body: keys + ' ' + desc, value: keys,
          href: '#help/topic/ref:keyboard'
        });
      });
      (ref.capabilities || []).forEach(function (row, idx) {
        var label = String(row[1] == null ? '' : row[1]);
        var where = String(row[2] == null ? '' : row[2]);
        add({
          kind: 'Capability', id: 'capability:' + (row[0] == null ? idx : row[0]),
          title: label, summary: 'Capability coverage', body: label + ' ' + where,
          where: where, href: '#help/topic/ref:coverage'
        });
      });
      var hints = manifest.hints || {};
      Object.keys(hints).forEach(function (key) {
        add({
          kind: 'Hint', id: 'hint:' + key,
          title: 'Page hint: ' + key,
          summary: 'First-visit hint', body: String(hints[key] || ''),
          href: '#help/topic/view:' + key,
          edited: isEdited('hint:' + key)
        });
      });
      return entries;
    };

    // Pure search over buildIndex entries. `opts.kinds` restricts kinds; the
    // `?`/`>` prefixes are parsed here so the help screen and ⌘K agree. AND
    // matching: every token must appear. `@modified` / `@edited` are filters.
    HELP.search = function (entries, q, opts) {
      if (typeof entries === 'string') {
        if (q && typeof q === 'object') opts = q;
        q = entries;
        entries = null;
      }
      if (!Array.isArray(entries)) {
        return HELP.query(q, opts);
      }
      opts = opts || {};
      var raw = String(q == null ? '' : q).trim();
      var mode = '';
      if (raw.charAt(0) === '?') { mode = 'help'; raw = raw.slice(1).trim(); }
      else if (raw.charAt(0) === '>') { mode = 'settings'; raw = raw.slice(1).trim(); }
      var tokens = raw ? raw.split(/\s+/) : [];
      var wantModified = false, wantEdited = false;
      tokens = tokens.filter(function (t) {
        if (t === '@modified') { wantModified = true; return false; }
        if (t === '@edited') { wantEdited = true; return false; }
        return true;
      });
      var allowed = opts.kinds || null;
      if (mode === 'settings') allowed = ['Setting', 'Action'];
      var limit = opts.limit == null ? 30 : opts.limit;
      var upper = tokens.filter(function (t) { return /^[A-Z_]{3,}$/.test(t); });
      var full = tokens.join(' ').toLowerCase();
      var scored = [];
      entries.forEach(function (entry, idx) {
        if (allowed && allowed.indexOf(entry.kind) < 0) return;
        if (wantModified && !(entry.kind === 'Setting' && entry.modified)) return;
        if (wantEdited && !entry.edited) return;
        var title = String(entry.title || '').toLowerCase();
        var key = String(entry.key || '').toLowerCase();
        var summary = String(entry.summary || '').toLowerCase();
        var body = String(entry.body != null ? entry.body : entry.text || '').toLowerCase();
        var valueText = String(entry.valueText || '').toLowerCase();
        var hay = [title, key, summary, body, valueText].join(' ');
        var lower = tokens.map(function (t) { return t.toLowerCase(); });
        for (var i = 0; i < lower.length; i++) {
          if (hay.indexOf(lower[i]) < 0) return; // AND
        }
        var score = 1;
        if (lower.length) {
          var words = title.split(/[^a-z0-9]+/);
          var wordPrefix = lower.every(function (t) {
            return words.some(function (w) { return w.indexOf(t) === 0; });
          });
          var allTitle = lower.every(function (t) { return title.indexOf(t) >= 0; });
          var allSummary = lower.every(function (t) { return summary.indexOf(t) >= 0; });
          if (title === full || key === full) score = 100;
          else if (title.indexOf(full) === 0 || key.indexOf(full) === 0) score = 60;
          else if (wordPrefix) score = 40;
          else if (allTitle) score = 30;
          else if (allSummary) score = 15;
          else score = 5;
          if (upper.length && entry.kind === 'Setting') score += 25;
        }
        scored.push({ entry: entry, score: score, idx: idx });
      });
      scored.sort(function (a, b) { return b.score - a.score || a.idx - b.idx; });
      return scored.slice(0, limit).map(function (row) { return row.entry; });
    };

    // Live index for the ⌘K palette and the search screen.
    HELP.query = function (q, opts) {
      var manifest = HELP.manifest || {};
      var cfg = (HELP.state && HELP.state.cfg) || {};
      return HELP.search(
        HELP.buildIndex(manifest, cfg, { edits: manifest.edits || {}, state: HELP.state }),
        q, opts
      );
    };

    // Escape-first markdown-lite: every character is a text node unless it is
    // one of the three constructs below. No innerHTML, so an edited topic
    // cannot inject markup; links are limited to the app's own hash routes.
    HELP.mdLite = function (text) {
      var root = HELP.h('div', { class: 'cr-help-md' });

      function inline(s) {
        var span = HELP.h('span');
        var re = /(`[^`]*`)|(\[([^\]]*)\]\(([^)\s]+)\))/g;
        var last = 0;
        var m;
        while ((m = re.exec(s))) {
          if (m.index > last) span.appendChild(document.createTextNode(s.slice(last, m.index)));
          if (m[1]) {
            span.appendChild(HELP.h('code', { class: 'cr-help-code' }, [m[1].slice(1, -1)]));
          } else {
            var label = m[3];
            var href = m[4];
            if (/^#help(\/|$)/.test(href) || /^#config(\/|$)/.test(href)) {
              span.appendChild(HELP.h('a', { class: 'cr-help-link', href: href }, [label]));
            } else {
              // External link in edited prose: keep the words, drop the link.
              span.appendChild(document.createTextNode(label));
            }
          }
          last = m.index + m[0].length;
        }
        if (last < s.length) span.appendChild(document.createTextNode(s.slice(last)));
        return span;
      }

      var lines = String(text == null ? '' : text).replace(/\r\n?/g, '\n').split('\n');
      var i = 0;
      while (i < lines.length) {
        var line = lines[i];
        if (/^```/.test(line)) {
          var buf = [];
          i++;
          while (i < lines.length && !/^```/.test(lines[i])) { buf.push(lines[i]); i++; }
          i++;
          root.appendChild(HELP.h('pre', { class: 'cr-help-pre' }, [
            HELP.h('code', {}, [buf.join('\n')])
          ]));
          continue;
        }
        if (/^\s*[-*]\s+/.test(line)) {
          var items = [];
          while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
            items.push(HELP.h('li', {}, [inline(lines[i].replace(/^\s*[-*]\s+/, ''))]));
            i++;
          }
          root.appendChild(HELP.h('ul', { class: 'cr-help-list' }, items));
          continue;
        }
        if (!line.trim()) { i++; continue; }
        var para = [line];
        i++;
        while (i < lines.length && lines[i].trim() &&
               !/^\s*[-*]\s+/.test(lines[i]) && !/^```/.test(lines[i])) {
          para.push(lines[i]);
          i++;
        }
        root.appendChild(HELP.h('p', {}, [inline(para.join(' '))]));
      }
      return root;
    };

    HELP.navLink = function (href, label, active, extra) {
      var kids = [label];
      if (extra) kids.push(extra);
      return HELP.h('a', {
        class: 'cr-help-nav-link' + (active ? ' is-active' : ''),
        href: href,
        'aria-current': active ? 'page' : null
      }, kids);
    };

    HELP.navGroup = function (label, links) {
      if (!links.length) return null;
      return HELP.h('div', { class: 'cr-help-nav-group' }, [
        HELP.h('div', { class: 'cr-help-nav-label' }, [label])
      ].concat(links));
    };

    HELP.searchForm = function (q) {
      var input = HELP.h('input', {
        type: 'search', class: 'cr-help-search-input',
        placeholder: 'Search help, settings, shortcuts…',
        'aria-label': 'Search Setup and Help'
      });
      input.value = q == null ? '' : String(q);
      var form = HELP.h('form', { class: 'cr-help-search', role: 'search' }, [
        input,
        HELP.h('span', { class: 'cr-help-search-hints' }, ['? help · > settings'])
      ]);
      form.addEventListener('submit', function (e) {
        if (e && e.preventDefault) e.preventDefault();
        var value = input.value || '';
        try { window.location.hash = '#help/search?q=' + encodeURIComponent(value); } catch (err) {}
        HELP.route();
      });
      return form;
    };

    HELP.renderNav = function (current) {
      var nav = HELP.h('nav', { class: 'cr-help-nav', 'aria-label': 'Help navigation' });
      var close = UI.button('Close', {
        kind: 'ghost', size: 'sm', icon: 'close', class: 'cr-help-navclose'
      });
      close.setAttribute('aria-label', 'Close Help navigation');
      close.addEventListener('click', function () {
        var screen = nav.parentNode;
        if (!screen || !screen.classList) return;
        screen.classList.remove('is-nav-open');
        var toggle = screen.querySelectorAll('.cr-help-navtoggle')[0];
        if (toggle) toggle.setAttribute('aria-expanded', 'false');
      });
      nav.appendChild(close);
      nav.appendChild(HELP.searchForm(current && current.kind === 'search' ? current.q : ''));
      var topics = (HELP.manifest && HELP.manifest.topics) || [];
      var groups = {};
      topics.forEach(function (t) {
        (groups[t.group] = groups[t.group] || []).push(t);
      });
      function topicLinks(names) {
        var out = [];
        names.forEach(function (name) {
          (groups[name] || []).forEach(function (t) {
            out.push(HELP.navLink('#help/topic/' + t.id, t.title,
              current && current.kind === 'topic' && current.id === t.id));
          });
        });
        return out;
      }
      var start = HELP.navGroup('Start', topicLinks(['Start']));
      if (start) nav.appendChild(start);

      var guideLinks = HELP.guides().map(function (g) {
        var counts = HELP.guideCounts(g);
        var badge = HELP.h('span', { class: 'cr-help-nav-count' },
          [counts.done + '/' + counts.total]);
        return HELP.navLink('#help/guide/' + g.id, g.title,
          current && current.kind === 'guide' && current.id === g.id, badge);
      });
      var guides = HELP.navGroup('Guides', guideLinks);
      if (guides) nav.appendChild(guides);

      ['Views', 'Config', 'Concepts', 'Reference'].forEach(function (name) {
        var group = HELP.navGroup(name, topicLinks([name]));
        if (group) nav.appendChild(group);
      });
      return nav;
    };

    HELP.renderReference = function (name, into) {
      var ref = (HELP.manifest && HELP.manifest.reference) || {};
      if (name === 'capabilities') {
        var caps = ref.capabilities || [];
        var providers = ref.providers || [];
        into.appendChild(HELP.h('div', { class: 'cr-help-stats' }, [
          HELP.h('div', { class: 'cr-help-stat' }, [
            HELP.h('div', { class: 'cr-help-stat-num' }, [String(caps.length)]),
            HELP.h('div', { class: 'cr-help-stat-label' }, ['capabilities'])
          ]),
          HELP.h('div', { class: 'cr-help-stat' }, [
            HELP.h('div', { class: 'cr-help-stat-num' }, [String(providers.length)]),
            HELP.h('div', { class: 'cr-help-stat-label' }, ['tools'])
          ]),
          HELP.h('div', { class: 'cr-help-stat' }, [
            HELP.h('div', { class: 'cr-help-stat-num' }, ['0']),
            HELP.h('div', { class: 'cr-help-stat-label' }, ['bytes leaving'])
          ])
        ]));
        var table = HELP.h('table', { class: 'cr-help-table' }, [
          HELP.h('thead', {}, [HELP.h('tr', {}, [
            HELP.h('th', {}, ['#']), HELP.h('th', {}, ['Capability']), HELP.h('th', {}, ['Where'])
          ])])
        ]);
        var tbody = HELP.h('tbody');
        caps.forEach(function (row) {
          tbody.appendChild(HELP.h('tr', {}, [
            HELP.h('td', {}, [String(row[0])]),
            HELP.h('td', {}, [row[1]]),
            HELP.h('td', { class: 'cr-help-mono' }, [row[2]])
          ]));
        });
        table.appendChild(tbody);
        into.appendChild(table);
        return;
      }
      if (name === 'providers') {
        (ref.providers || []).forEach(function (p) {
          into.appendChild(HELP.h('div', {
            class: 'cr-help-provider' + (p.degraded ? ' is-degraded' : '')
          }, [
            HELP.h('div', { class: 'cr-help-provider-name' }, [p.name]),
            p.ok ? HELP.h('div', { class: 'cr-help-provider-note' }, [p.ok]) : null,
            p.degraded ? HELP.h('div', { class: 'cr-help-provider-note' }, [p.degraded]) : null
          ]));
        });
        return;
      }
      var rows = ref[name] || [];
      var table2 = HELP.h('table', { class: 'cr-help-table' });
      var body = HELP.h('tbody');
      rows.forEach(function (row) {
        var cells = Array.isArray(row) ? row : [row];
        body.appendChild(HELP.h('tr', {}, cells.map(function (cell, idx) {
          return HELP.h('td', { class: idx === 0 ? 'cr-help-mono' : null }, [String(cell)]);
        })));
      });
      table2.appendChild(body);
      into.appendChild(table2);
    };

    HELP.settingsTable = function (topic) {
      var keys = topic.settings || [];
      if (!keys.length) return null;
      var cfg = (HELP.state && HELP.state.cfg) || {};
      var table = HELP.h('table', { class: 'cr-help-table cr-help-settings' }, [
        HELP.h('thead', {}, [HELP.h('tr', {}, [
          HELP.h('th', {}, ['Setting']), HELP.h('th', {}, ['Key']),
          HELP.h('th', {}, ['Current']), HELP.h('th', {}, ['Default']), HELP.h('th', {}, [''])
        ])])
      ]);
      var body = HELP.h('tbody');
      keys.forEach(function (key) {
        var entry = cfg[key];
        var value = entry ? entry.value : undefined;
        var def = entry ? entry.default : undefined;
        var changed = entry && value !== def;
        var stateCell = entry
          ? (changed
              ? UI.chip('Changed from default', {
                  kind: 'badge', tone: 'state', state: 'pending',
                  class: 'cr-help-chip cr-help-chip--default'
                })
              : HELP.statusChip('default'))
          : HELP.h('span', { class: 'cr-help-muted' }, ['—']);
        body.appendChild(HELP.h('tr', { class: changed ? 'is-changed' : null }, [
          HELP.h('td', {}, [key.replace(/_/g, ' ').toLowerCase()]),
          HELP.h('td', { class: 'cr-help-mono' }, [key]),
          HELP.h('td', { class: 'cr-help-mono' }, [HELP.fmt(value)]),
          HELP.h('td', { class: 'cr-help-mono' }, [HELP.fmt(def)]),
          HELP.h('td', {}, [stateCell])
        ]));
      });
      table.appendChild(body);
      return table;
    };

    HELP.seeAlso = function (topic) {
      var refs = topic.see || [];
      if (!refs.length) return null;
      var chips = refs.map(function (ref) {
        var label = ref;
        var href = '';
        if (ref.indexOf('guide:') === 0) {
          var g = HELP.guide(ref.slice(6));
          if (!g) return null;
          label = 'Guide: ' + g.title;
          href = '#help/guide/' + g.id;
        } else if (ref.indexOf('view:') === 0 || ref.indexOf('config:') === 0 ||
                   ref.indexOf('concept:') === 0 || ref.indexOf('ref:') === 0) {
          var t = HELP.topic(ref);
          if (!t) return null;
          label = t.title;
          href = '#help/topic/' + ref;
        } else {
          return null;
        }
        return HELP.h('a', { class: 'cr-help-see', href: href }, [label]);
      }).filter(Boolean);
      if (!chips.length) return null;
      return HELP.h('div', { class: 'cr-help-see-row' }, chips);
    };

    HELP.renderTopic = function (id, opts) {
      opts = opts || {};
      var topic = HELP.topic(id);
      if (!topic) { HELP.renderHome(); return; }
      var target = 'topic:' + id;
      var editing = !!opts.edit && HELP.viewerCanEdit();
      var main = HELP.h('div', { class: 'cr-help-main' }, [
        HELP.h('div', { class: 'cr-help-crumbs' }, [
          HELP.h('a', { href: '#help', class: 'cr-help-link' }, ['Help']),
          ' › ' + (topic.group || '') + ' › ' + topic.title
        ])
      ]);
      var head = HELP.h('div', { class: 'cr-help-head' }, [
        HELP.h('h1', { class: 'cr-help-title' }, [topic.title])
      ]);
      var chip = HELP.editedChip(target);
      if (chip) head.appendChild(chip);
      var edit = HELP.editButton(target, function () {
        try { window.location.hash = '#help/topic/' + id + '?edit=1'; } catch (e) {}
        HELP.route();
      });
      if (edit && !editing) head.appendChild(edit);
      main.appendChild(head);
      if (editing) {
        main.appendChild(HELP.editForm(target, 'topic', topic, {
          onDone: function () {
            try { window.location.hash = '#help/topic/' + id; } catch (e) {}
            HELP.route();
          },
          onCancel: function () {
            try { window.location.hash = '#help/topic/' + id; } catch (e) {}
            HELP.route();
          }
        }));
      } else {
        main.appendChild(HELP.h('p', { class: 'cr-help-summary' }, [topic.summary || '']));
        main.appendChild(HELP.mdLite(topic.body || ''));
      }
      var compare = HELP.compareBlock(target);
      if (compare) main.appendChild(compare);
      if (topic.render) HELP.renderReference(topic.render, main);
      var settings = HELP.settingsTable(topic);
      if (settings) {
        main.appendChild(HELP.h('h2', { class: 'cr-help-h2' }, ['Settings on this page']));
        main.appendChild(settings);
      }
      if (topic.keys && topic.keys.length) {
        main.appendChild(HELP.h('h2', { class: 'cr-help-h2' }, ['Keys']));
        main.appendChild(HELP.h('div', { class: 'cr-help-keys' }, topic.keys.map(function (k) {
          return HELP.h('kbd', { class: 'cr-help-kbd' }, [k]);
        })));
      }
      var see = HELP.seeAlso(topic);
      if (see) {
        main.appendChild(HELP.h('h2', { class: 'cr-help-h2' }, ['See also']));
        main.appendChild(see);
      }
      var aside = HELP.h('aside', { class: 'cr-help-aside', 'aria-label': 'On this page' }, [
        HELP.h('div', { class: 'cr-help-aside-label' }, ['On this page']),
        HELP.h('div', { class: 'cr-help-aside-note' }, [
          'Values on this page are read from this machine.'
        ])
      ]);
      HELP.frame(HELP.renderNav({ kind: 'topic', id: id }), main, aside);
    };

    HELP.renderRail = function (guide, currentSid) {
      var list = HELP.h('ol', { class: 'cr-help-steps' });
      (guide.steps || []).forEach(function (step, idx) {
        var st = HELP.stepState(guide.id, step.id);
        var isCurrent = step.id === currentSid;
        var label = HELP.h('span', { class: 'cr-help-step-title' }, [
          (idx + 1) + '. ' + step.title
        ]);
        var chip = HELP.statusChip(st.status);
        var node;
        if (st.status === 'blocked') {
          // A blocked step is not a link: there is nowhere useful to go yet.
          node = HELP.h('span', {
            class: 'cr-help-step is-blocked',
            'aria-current': isCurrent ? 'step' : null
          }, [label, chip]);
        } else {
          node = HELP.h('a', {
            class: 'cr-help-step' + (isCurrent ? ' is-current' : ''),
            href: '#help/guide/' + guide.id + '/' + step.id,
            'aria-current': isCurrent ? 'step' : null
          }, [label, chip]);
        }
        if (isCurrent) {
          node.appendChild(HELP.h('span', { class: 'cr-help-here' }, ['You are here']));
        }
        list.appendChild(HELP.h('li', {}, [node]));
      });
      var counts = HELP.guideCounts(guide);
      return HELP.h('nav', { class: 'cr-help-rail', 'aria-label': 'Steps in this guide' }, [
        list,
        HELP.h('div', { class: 'cr-help-rail-foot' }, [
          counts.done + ' of ' + counts.total + ' done · ticks update live'
        ])
      ]);
    };

    // --- Do it here: the write side (P6) ---------------------------------------
    // Every write goes through POST /api/config with the value the card previewed
    // as `expect`, so a change made in another tab is a 409, never an overwrite.
    HELP.conflicts = {};
    HELP.actionErrors = {};
    HELP.pendingApply = {};
    HELP.undo = null;
    HELP.agentRuns = {};
    // A launched-Claude marker is browser state; it must not outlive the
    // session it describes. 30 minutes is a generous upper bound, and the
    // step's own status clears it sooner when the work is done.
    HELP.AGENT_RUN_TTL = 30 * 60 * 1000;

    HELP.viewer = function () {
      return (HELP.state && HELP.state.viewer) || {};
    };

    HELP.localOnlyKeys = function () {
      var served = HELP.state && HELP.state.local_only_keys;
      if (Array.isArray(served)) return served;
      // Fallback for an older state payload; the server owns this list.
      return ['NOTIFY_CMD', 'NOTIFY_MIN_TURN', 'BYPASS_PERMISSIONS',
        'EXTERNAL_TERMINAL', 'OPENROUTER_API_KEY'];
    };

    HELP.secretKeys = function () {
      var served = HELP.state && HELP.state.secret_keys;
      return Array.isArray(served) ? served : ['OPENROUTER_API_KEY'];
    };

    HELP.localOnly = function (key) {
      return HELP.localOnlyKeys().indexOf(key) >= 0;
    };

    HELP.isSecret = function (key) {
      return HELP.secretKeys().indexOf(key) >= 0;
    };

    HELP.canWriteKey = function (key) {
      var v = HELP.viewer();
      if (!v || v.readonly) return false;
      if (HELP.localOnly(key) && !v.local) return false;
      return true;
    };

    HELP.canAskClaude = function () {
      var v = HELP.viewer();
      return !!(v && v.local && v.terminal && !v.readonly);
    };

    HELP.currentValue = function (key) {
      var cfg = (HELP.state && HELP.state.cfg) || {};
      var entry = cfg[key];
      return entry ? entry.value : undefined;
    };

    HELP.masked = function (key, value) {
      return HELP.isSecret(key) ? '••••••••' : HELP.fmt(value);
    };

    HELP.actionNeedsConfirm = function (action) {
      return !!action && (action.risk === 'restart' || action.risk === 'policy');
    };

    HELP.effectText = function (action) {
      if (action && action.consequence) return action.consequence;
      if (action && action.risk === 'restart') {
        return 'Takes effect after the tracker restarts.';
      }
      if (action && action.risk === 'policy') {
        return 'This changes what the tracker does on this machine.';
      }
      return 'Reversible.';
    };

    HELP.confirmText = function (action, value) {
      var title = (action && action.confirm) ||
        (action && action.risk === 'restart' ? 'Apply this change?' : 'Change this setting?');
      return title + '\n\n' + action.key + ': ' + HELP.masked(action.key, HELP.currentValue(action.key)) +
        ' → ' + HELP.masked(action.key, value) + '\n' + HELP.effectText(action);
    };

    HELP.rawInputFor = function (action, value) {
      if (action.input === 'argv') {
        try { return JSON.stringify(value == null ? [] : value); } catch (e) { return '[]'; }
      }
      if (action.input === 'int') return value == null ? '' : String(value);
      if (value == null) return '';
      return String(value);
    };

    HELP.readActionInput = function (action, raw) {
      if (!action.input) return action.value;
      if (raw == null) raw = '';
      if (action.input === 'int') {
        if (String(raw).trim() === '') throw new Error('Enter a number.');
        var n = Number(raw);
        if (!isFinite(n) || Math.floor(n) !== n) throw new Error('Enter a whole number.');
        return n;
      }
      if (action.input === 'argv') {
        var parsed = JSON.parse(String(raw));
        if (!Array.isArray(parsed)) throw new Error('Enter a JSON argv list.');
        return parsed;
      }
      if (action.input === 'str' || action.input === 'interval') return String(raw).trim();
      return String(raw);
    };

    HELP.inputControl = function (action, current, newSpan, actionId) {
      var raw = HELP.rawInputFor(action, current);
      var el;
      if (action.input === 'argv' || action.input === 'roles' || action.input === 'lines') {
        el = HELP.h('textarea', {
          class: 'cr-help-input cr-help-mono', rows: action.input === 'argv' ? 3 : 4,
          'data-action-input': actionId || '', 'aria-label': action.key
        });
        el.value = raw;
      } else {
        el = HELP.h('input', {
          class: 'cr-help-input',
          type: action.input === 'int' ? 'number' : 'text',
          value: raw,
          'data-action-input': actionId || '',
          'aria-label': action.key
        });
      }
      el.addEventListener('input', function () {
        var shown;
        try { shown = HELP.masked(action.key, HELP.readActionInput(action, el.value)); }
        catch (e) { shown = 'invalid value'; }
        newSpan.textContent = shown;
      });
      return el;
    };

    HELP.actionCard = function (step) {
      var action = step.action && HELP.manifest && HELP.manifest.actions
        ? HELP.manifest.actions[step.action] : null;
      if (!action) return null;
      if (action.kind === 'cfg') return HELP.cfgActionCard(step, action);
      return HELP.blockActionCard(step, action);
    };

    HELP.cfgActionCard = function (step, action) {
      var current = HELP.currentValue(action.key);
      var can = HELP.canWriteKey(action.key);
      var v = HELP.viewer();
      var newSpan = HELP.h('span', { class: 'cr-help-new' }, [
        action.input ? HELP.masked(action.key, current) : HELP.masked(action.key, action.value)
      ]);
      var preview = HELP.h('div', { class: 'cr-help-action-preview' }, [
        HELP.h('span', { class: 'cr-help-mono' }, [action.key + ': ']),
        HELP.h('span', { class: 'cr-help-old' }, [HELP.masked(action.key, current)]),
        ' → ',
        newSpan
      ]);
      var badges = [];
      if (action.risk === 'restart' || (HELP.state && HELP.state.cfg &&
          HELP.state.cfg[action.key] && HELP.state.cfg[action.key].restart)) {
        badges.push(HELP.h('span', { class: 'cr-help-badge' }, ['Restart needed']));
      }
      if (HELP.localOnly(action.key)) {
        badges.push(HELP.h('span', { class: 'cr-help-badge' }, ['Only from this machine']));
      }
      if (!can) badges.push(HELP.h('span', { class: 'cr-help-badge' }, ['View-only']));
      var kids = [
        HELP.h('div', { class: 'cr-help-do-label' }, ['Do it here']),
        preview,
        HELP.h('div', { class: 'cr-help-action-effect' }, [HELP.effectText(action)]),
        badges.length ? HELP.h('div', { class: 'cr-help-badges' }, badges) : null
      ];
      var inputEl = null;
      if (can) {
        if (action.input) {
          inputEl = HELP.inputControl(action, current, newSpan, step.action);
          kids.push(inputEl);
        }
        var apply = UI.button(action.risk === 'restart' ? 'Apply and restart later' : 'Apply', {
          kind: 'solid', size: 'sm', class: 'cr-help-apply'
        });
        apply.setAttribute('data-action-apply', step.action);
        apply.addEventListener('click', function () {
          if (HELP.pendingApply[step.action]) return;
          apply.disabled = true;
          Promise.resolve(
            HELP.runAction(step.action, action.input && inputEl ? inputEl.value : undefined)
          ).then(function () { apply.disabled = false; });
        });
        var actions = [apply];
        var topic = HELP.topicForSetting(HELP.manifest || {}, action.key);
        if (topic && HELP.ctx && typeof HELP.ctx.emit === 'function') {
          var show = UI.button('Show in Config', {
            kind: 'outline', size: 'sm', icon: 'external', class: 'cr-help-show-config'
          });
          show.addEventListener('click', function () {
            HELP.ctx.emit('open:config', { section: topic.title });
          });
          actions.push(show);
        }
        kids.push(HELP.h('div', { class: 'cr-help-do-actions' }, actions));
      } else {
        kids.push(HELP.h('p', { class: 'cr-help-muted cr-help-viewonly' }, [
          v && v.readonly
            ? 'View-only: open this on the machine running the tracker.'
            : 'Only from the machine running the tracker.'
        ]));
      }
      var conflict = HELP.conflicts[step.action];
      if (conflict) {
        var refresh = UI.button('Refresh', {
          kind: 'outline', size: 'sm', class: 'cr-help-refresh'
        });
        refresh.addEventListener('click', function () {
          delete HELP.conflicts[step.action];
          HELP.refreshState(true);
        });
        kids.push(HELP.h('div', { class: 'cr-help-conflict', role: 'alert' }, [
          'Changed in another tab — now ' + HELP.masked(action.key, conflict.current) +
          '. Nothing was overwritten. ',
          refresh
        ]));
      }
      var err = HELP.actionErrors[step.action];
      if (err) {
        kids.push(HELP.h('div', { class: 'cr-help-action-error', role: 'alert' }, [err]));
      }
      kids.push(HELP.h('div', { class: 'cr-help-muted' }, [
        'Writes the same setting Config writes. Checked against the current value first.'
      ]));
      return HELP.h('div', {
        class: 'cr-help-do', 'data-action-card': step.action
      }, kids);
    };

    // P7: the action blocks are Config's own factories, mounted here. The
    // onChange callback re-reads /api/help/state and signals the other tab,
    // exactly like a P6 config write.
    HELP.blockChanged = function (action) {
      HELP.signal(['block:' + action.block]);
      HELP.refreshState(true);
    };

    HELP.mountModelsBlock = function (id, onChange) {
      var EM = window.ExtModels;
      if (!EM) return null;
      var host = HELP.h('div', { class: 'cr-help-extmodels' });
      var data = null, rescan = false;
      function paint() {
        HELP.clear(host);
        if (!data) {
          host.appendChild(HELP.h('div', { class: 'cr-help-muted' }, ['Loading…']));
          EM.load(function (r) { data = r || { error: 'unavailable' }; paint(); }, true, rescan);
          rescan = false;
          return;
        }
        if (data.error) {
          host.appendChild(HELP.h('div', { class: 'cr-help-action-error', role: 'alert' }, [data.error]));
          return;
        }
        var scanRepaint = function () { data = null; paint(); };
        var actionRepaint = function () { onChange(); data = null; paint(); };
        try {
          EM.watchScan(data, function () { return host.isConnected !== false; }, scanRepaint);
          host.appendChild(id === 'wrappers'
            ? EM.wrappers(data, actionRepaint, function () { rescan = true; scanRepaint(); })
            : EM.litellm(data, actionRepaint));
        } catch (e) {
          host.appendChild(HELP.h('div', { class: 'cr-help-action-error', role: 'alert' }, [
            'The control could not be shown here. Open it in Config.'
          ]));
        }
      }
      paint();
      return host;
    };

    HELP.mountBlock = function (action) {
      var id = action.block;
      var changed = function () { HELP.blockChanged(action); };
      if (id === 'wrappers' || id === 'litellm') return HELP.mountModelsBlock(id, changed);
      var blocks = window.CR && window.CR.dialogs && window.CR.dialogs.blocks;
      if (!blocks || typeof blocks[id] !== 'function') return null;
      if (id === 'openrouterKey') return blocks.openrouterKey(changed);
      return blocks[id]({ onChange: changed });
    };

    HELP.blockActionCard = function (step, action) {
      var kids = [
        HELP.h('div', { class: 'cr-help-do-label' }, ['Do it here'])
      ];
      var v = HELP.viewer();
      var can = !v.readonly;
      if (action.local_only && !v.local) can = false;
      if (action.needs_terminal && !v.terminal) can = false;
      if (action.block === 'openrouterKey') {
        can = can && HELP.canWriteKey('OPENROUTER_API_KEY');
        var keySet = HELP.stepState('openrouter', 'key').status === 'done';
        kids.push(HELP.h('div', { class: 'cr-help-action-preview' }, [
          HELP.h('span', { class: 'cr-help-mono' }, ['OPENROUTER_API_KEY: ']),
          HELP.h('span', { class: 'cr-help-old' }, [keySet ? '••••••••' : '—']),
          ' → ',
          HELP.h('span', { class: 'cr-help-new' }, ['••••••••'])
        ]));
      } else {
        kids.push(HELP.h('div', { class: 'cr-help-action-preview' }, [
          'Runs the same action as Config.'
        ]));
      }
      var mounted = null;
      if (can) {
        try { mounted = HELP.mountBlock(action); } catch (e) { mounted = null; }
      }
      if (mounted) {
        kids.push(HELP.h('div', {
          class: 'cr-help-block', 'data-block': action.block
        }, [mounted]));
      } else {
        kids.push(HELP.h('p', { class: 'cr-help-muted cr-help-viewonly' }, [
          can ? 'This control is unavailable in this build.'
            : v.readonly
              ? 'View-only: open this on the machine running the tracker.'
              : action.needs_terminal && !v.terminal
                ? 'Needs browser terminals on the machine running the tracker.'
                : 'Only from the machine running the tracker.'
        ]));
        var section = {
          service: 'Server', update: 'Server', tunnel: 'Tunnel',
          wrappers: 'Models', litellm: 'Models', claudeLogin: 'Agents',
          openrouterKey: 'Server'
        }[action.block] || 'Server';
        if (can) {
          // Fallback when the block cannot mount: the same control in Config,
          // with the same opt-in Show me ring.
          var goto = HELP.blockGoto(action.block) || [section, ''];
          var go = UI.button('Go do it in the app', {
            kind: 'solid', size: 'sm', icon: 'external', class: 'cr-help-go'
          });
          go.setAttribute('data-goto-section', goto[0]);
          go.setAttribute('data-goto-anchor', goto[1] || '');
          go.addEventListener('click', function () { HELP.goDoIt(goto); });
          kids.push(HELP.h('div', { class: 'cr-help-do-actions' }, [go]));
        }
      }
      return HELP.h('div', {
        class: 'cr-help-do', 'data-action-card': step.action
      }, kids);
    };

    HELP.writeCfg = function (key, value, expect, opts) {
      opts = opts || {};
      var payload = {
        key: key, value: value,
        expect: expect === undefined ? null : expect
      };
      return fetch('/api/config', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      }).then(function (r) {
        return r.json().then(function (d) { return { status: r.status, body: d || {} }; },
          function () { return { status: r.status, body: {} }; });
      }).then(function (res) {
        var id = opts.actionId || key;
        if (res.status === 409) {
          HELP.conflicts[id] = { current: res.body.current };
          delete HELP.actionErrors[id];
          if (HELP.slot) HELP.route();
          return false;
        }
        if (res.status < 200 || res.status >= 300) {
          HELP.actionErrors[id] = (res.body && res.body.error) || 'request failed';
          if (HELP.slot) HELP.route();
          return false;
        }
        var newValue = res.body && Object.prototype.hasOwnProperty.call(res.body, 'value')
          ? res.body.value : value;
        delete HELP.conflicts[id];
        delete HELP.actionErrors[id];
        if (opts.undo) {
          HELP.undo = null;
        } else if (opts.risk === 'reversible') {
          HELP.undo = {
            key: key, old: expect, new: newValue, actionId: id,
            expires: Date.now() + 10000
          };
        }
        HELP.signal([key]);
        HELP.refreshState(true);
        HELP.mountUndoBar();
        return true;
      }).catch(function (e) {
        HELP.actionErrors[opts.actionId || key] = String((e && e.message) || e);
        if (HELP.slot) HELP.route();
        return false;
      });
    };

    HELP.findActionInput = function (actionId) {
      if (!HELP.slot || !HELP.slot.querySelectorAll) return null;
      var nodes = HELP.slot.querySelectorAll('.cr-help-input');
      for (var i = 0; i < nodes.length; i++) {
        if (nodes[i].getAttribute && nodes[i].getAttribute('data-action-input') === actionId) {
          return nodes[i];
        }
      }
      return null;
    };

    HELP.runAction = function (actionId, rawInput) {
      var action = HELP.manifest && HELP.manifest.actions
        ? HELP.manifest.actions[actionId] : null;
      if (!action || action.kind !== 'cfg') return Promise.resolve(false);
      if (HELP.pendingApply[actionId]) return Promise.resolve(false);
      if (!HELP.canWriteKey(action.key)) {
        HELP.actionErrors[actionId] = 'Only from the machine running the tracker.';
        if (HELP.slot) HELP.route();
        return Promise.resolve(false);
      }
      if (action.input && rawInput === undefined) {
        var node = HELP.findActionInput(actionId);
        rawInput = node ? node.value : '';
      }
      var value;
      try {
        value = HELP.readActionInput(action, rawInput);
      } catch (e) {
        HELP.actionErrors[actionId] = String((e && e.message) || e);
        if (HELP.slot) HELP.route();
        return Promise.resolve(false);
      }
      if (HELP.actionNeedsConfirm(action)) {
        var ok = false;
        try { ok = window.confirm(HELP.confirmText(action, value)); } catch (e2) {}
        if (!ok) return Promise.resolve(false);
      }
      HELP.pendingApply[actionId] = true;
      var write;
      try {
        write = HELP.writeCfg(action.key, value, HELP.currentValue(action.key), {
          actionId: actionId, risk: action.risk
        });
      } catch (e) {
        HELP.pendingApply[actionId] = false;
        throw e;
      }
      return Promise.resolve(write).then(function (ok) {
        HELP.pendingApply[actionId] = false;
        return ok;
      }, function () {
        HELP.pendingApply[actionId] = false;
        return false;
      });
    };

    HELP.undoLast = function () {
      var u = HELP.undo;
      if (!u) return Promise.resolve(false);
      HELP.undo = null;
      HELP.mountUndoBar();
      return HELP.writeCfg(u.key, u.old, u.new, {
        actionId: u.actionId, risk: 'none', undo: true
      });
    };

    HELP.mountUndoBar = function () {
      // UI.toast owns the live region and the 10s timer. Keep the help hooks
      // and the explicit dismiss control the old hand-built bar had.
      if (HELP._undoToast) {
        try { HELP._undoToast(); } catch (e) {}
        HELP._undoToast = null;
      }
      var u = HELP.undo;
      if (!u) return;
      if (u.expires && Date.now() > u.expires) { HELP.undo = null; return; }
      HELP._undoToast = UI.toast(
        u.key + ' ' + HELP.masked(u.key, u.old) + ' → ' + HELP.masked(u.key, u.new),
        {
          kind: 'info',
          ms: 10000,
          action: { label: 'Undo', onClick: function () { HELP.undoLast(); } }
        }
      );
      var host = null;
      try { host = document.getElementById ? document.getElementById('toasts') : null; } catch (e2) {}
      if (!host && document.querySelector) host = document.querySelector('.ui-toasts');
      var el = host && host.lastChild;
      if (el && el.classList) {
        el.classList.add('cr-help-undo');
        var actionSlot = el.querySelectorAll ? el.querySelectorAll('.ui-toast__action')[0] : null;
        var actionBtn = actionSlot && (actionSlot.firstChild ||
          (actionSlot._children && actionSlot._children[0]));
        if (actionBtn && actionBtn.classList) actionBtn.classList.add('cr-help-undo-btn');
        var close = UI.button('', {
          kind: 'icon', size: 'sm', icon: 'close',
          class: 'cr-help-undo-close', title: 'Dismiss'
        });
        close.setAttribute('aria-label', 'Dismiss');
        close.addEventListener('click', function () {
          HELP.undo = null;
          HELP.mountUndoBar();
        });
        el.appendChild(close);
      }
      if (!HELP._undoTimer) {
        HELP._undoTimer = setTimeout(function () {
          HELP._undoTimer = null;
          if (HELP.undo && HELP.undo.expires && Date.now() > HELP.undo.expires) {
            HELP.undo = null;
          }
          HELP.mountUndoBar();
        }, 10000);
      }
    };

    // --- Cross-tab sync -------------------------------------------------------
    HELP.sync = {
      started: false,
      channel: null,
      channelName: 'aitracker-help',
      start: function () {
        if (HELP.sync.started) return;
        HELP.sync.started = true;
        try {
          if (typeof BroadcastChannel === 'function') {
            var ch = new BroadcastChannel(HELP.sync.channelName);
            ch.onmessage = function (ev) { HELP.sync.onMessage(ev); };
            // Node's BroadcastChannel keeps the event loop alive; browsers
            // have no unref. The test harness must be able to exit.
            if (typeof ch.unref === 'function') ch.unref();
            HELP.sync.channel = ch;
          }
        } catch (e) {}
        try {
          if (typeof document !== 'undefined' && document.addEventListener) {
            document.addEventListener('visibilitychange', HELP.sync.onVisibility);
          }
        } catch (e2) {}
        if (HELP.ctx && typeof HELP.ctx.on === 'function') {
          HELP.ctx.on('config:changed', function () { HELP.sync.onConfig(); });
        }
      },
      onMessage: function (ev) {
        var d = ev && ev.data !== undefined ? ev.data : ev;
        if (d === 'state changed' || (d && d.type === 'state changed')) {
          HELP.refreshState(true);
        }
      },
      onVisibility: function () {
        try {
          if (document.visibilityState !== 'hidden') HELP.refreshState(false);
        } catch (e) {}
      },
      onConfig: function () { HELP.refreshState(true); }
    };

    HELP.signal = function (keys) {
      HELP.sync.start();
      var msg = {
        type: 'state changed',
        text: 'state changed, re-read',
        keys: keys || []
      };
      try {
        if (HELP.sync.channel) HELP.sync.channel.postMessage(msg);
      } catch (e) {}
    };

    HELP._stateReq = null;
    HELP._stateQueued = false;
    HELP._stateAt = 0;
    HELP.refreshState = function (force) {
      if (typeof fetch !== 'function') return Promise.resolve(false);
      if (HELP._stateReq) {
        HELP._stateQueued = true;
        return HELP._stateReq;
      }
      var now = Date.now();
      if (!force && HELP._stateAt && now - HELP._stateAt < 1000) {
        return Promise.resolve(false);
      }
      var req = fetch('/api/help/state').then(function (r) {
        return r.json();
      }).then(function (state) {
        if (state && typeof state === 'object') {
          HELP.state = state;
          HELP._stateAt = Date.now();
          if (HELP.slot) HELP.route();
        }
        return true;
      }).catch(function () { return false; });
      HELP._stateReq = req;
      req.then(function () {
        HELP._stateReq = null;
        if (HELP._stateQueued) {
          HELP._stateQueued = false;
          HELP.refreshState(true);
        }
      });
      return req;
    };

    // --- Ask Claude to set this up -------------------------------------------
    HELP.askClaude = function (agentId) {
      if (!HELP.canAskClaude()) return Promise.resolve(false);
      var agent = HELP.manifest && HELP.manifest.agents
        ? HELP.manifest.agents[agentId] : null;
      if (!agent || !agent.prompt) return Promise.resolve(false);
      var text = 'Ask Claude to set this up?\n\n' +
        'Opens a new Claude session in a tracker terminal, in your home folder (~).\n' +
        'Claude asks before every edit and command — normal permissions, never bypass at start.\n\n' +
        'Prompt:\n' + agent.prompt;
      var ok = false;
      try { ok = window.confirm(text); } catch (e) {}
      if (!ok) return Promise.resolve(false);
      var L = window.ExtLaunch;
      if (!L || typeof L.openAt !== 'function') {
        HELP.actionErrors['agent:' + agentId] = 'Terminals are unavailable in this build.';
        if (HELP.slot) HELP.route();
        return Promise.resolve(false);
      }
      var result;
      try {
        result = L.openAt('~', 'new', agent.prompt, {});
      } catch (e2) {
        result = { ok: false, error: String((e2 && e2.message) || e2) };
      }
      return Promise.resolve(result).then(function (res) {
        if (res && res.ok) {
          var run = { at: Date.now(), tty: res.tty || '',
                      expires: Date.now() + HELP.AGENT_RUN_TTL };
          HELP.agentRuns[agentId] = run;
          try {
            if (window.sessionStorage) {
              window.sessionStorage.setItem('cr.help.agent.' + agentId, JSON.stringify(run));
            }
          } catch (e3) {}
          delete HELP.actionErrors['agent:' + agentId];
          HELP.refreshState(true);
        } else {
          HELP.actionErrors['agent:' + agentId] =
            (res && res.error) || 'Could not open a terminal.';
        }
        if (HELP.slot) HELP.route();
        return !!(res && res.ok);
      });
    };

    HELP.clearAgentRun = function (agentId) {
      delete HELP.agentRuns[agentId];
      try {
        if (window.sessionStorage) {
          window.sessionStorage.removeItem('cr.help.agent.' + agentId);
        }
      } catch (e) {}
    };

    HELP.agentRun = function (agentId) {
      var run = HELP.agentRuns[agentId] || null;
      if (!run) {
        try {
          var raw = window.sessionStorage
            ? window.sessionStorage.getItem('cr.help.agent.' + agentId) : null;
          if (raw) run = JSON.parse(raw);
        } catch (e) {}
      }
      if (!run) return null;
      var at = Number(run.at) || 0;
      var expires = Number(run.expires) || (at ? at + HELP.AGENT_RUN_TTL : 0);
      if (!expires || expires <= Date.now()) {
        HELP.clearAgentRun(agentId);
        return null;
      }
      return run;
    };

    HELP.askClaudeButton = function (step, guide) {
      if (!step || !step.agent) return null;
      if (!HELP.canAskClaude()) return null;
      var agent = HELP.manifest && HELP.manifest.agents
        ? HELP.manifest.agents[step.agent] : null;
      if (!agent) return null;
      var btn = UI.button('Ask Claude to set this up', {
        kind: 'outline', size: 'sm', class: 'cr-help-ask'
      });
      btn.setAttribute('data-agent', step.agent);
      btn.addEventListener('click', function () { HELP.askClaude(step.agent); });
      var kids = [btn];
      var run = HELP.agentRun(step.agent);
      if (run) {
        var sid = guide && step ? guide.id + '.' + step.id : '';
        var entry = sid && HELP.state && HELP.state.steps
          ? HELP.state.steps[sid] : null;
        var status = entry && entry.status;
        if (status === 'done' || status === 'default') {
          HELP.clearAgentRun(step.agent);
          run = null;
        }
      }
      if (run) {
        kids.push(HELP.h('span', { class: 'cr-help-agent-status' }, [
          'Claude is working on this' + (run.tty ? ' · terminal ' + run.tty : '')
        ]));
      }
      var err = HELP.actionErrors['agent:' + step.agent];
      if (err) {
        kids.push(HELP.h('span', { class: 'cr-help-action-error', role: 'alert' }, [err]));
      }
      return HELP.h('div', { class: 'cr-help-ask-row' }, kids);
    };

    HELP.renderGuide = function (gid, sid, opts) {
      opts = opts || {};
      var guide = HELP.guide(gid);
      if (!guide) { HELP.renderHome(); return; }
      var currentSid = HELP.stepById(guide, sid) ? sid : HELP.firstOpenStep(guide);
      var step = HELP.stepById(guide, currentSid) || (guide.steps || [])[0];
      if (!step) { HELP.renderHome(); return; }
      var steps = guide.steps || [];
      var idx = steps.indexOf(step);
      var st = HELP.stepState(guide.id, step.id);
      var guideTarget = 'guide:' + guide.id;
      var stepTarget = 'step:' + guide.id + '.' + step.id;
      var editGuide = (opts.edit === '1' || opts.edit === true) && HELP.viewerCanEdit();
      var editStep = opts.edit === 'step' && HELP.viewerCanEdit();
      var stepHash = '#help/guide/' + guide.id + '/' + step.id;

      var stepbar = UI.button(
        'Step ' + (idx + 1) + ' of ' + steps.length + ' · ' + step.title + ' ▾',
        { kind: 'ghost', class: 'cr-help-stepbar' }
      );
      stepbar.setAttribute('aria-expanded', 'false');
      stepbar.setAttribute('aria-label', 'Show steps in this guide');
      stepbar.addEventListener('click', function () {
        var screen = stepbar.parentNode;
        while (screen && !(screen.classList &&
               screen.classList.contains('cr-help-screen'))) {
          screen = screen.parentNode;
        }
        if (!screen) return;
        var open = !screen.classList.contains('is-steps-open');
        screen.classList.remove('is-nav-open');
        if (open) screen.classList.add('is-steps-open');
        else screen.classList.remove('is-steps-open');
        stepbar.setAttribute('aria-expanded', open ? 'true' : 'false');
        var toggle = screen.querySelectorAll('.cr-help-navtoggle')[0];
        if (toggle) toggle.setAttribute('aria-expanded', 'false');
      });

      var guideHead = HELP.h('div', { class: 'cr-help-head' }, [
        HELP.h('h1', { class: 'cr-help-title' }, [guide.title])
      ]);
      var guideChip = HELP.editedChip(guideTarget);
      if (guideChip) guideHead.appendChild(guideChip);
      var guideEdit = HELP.editButton(guideTarget, function () {
        try { window.location.hash = stepHash + '?edit=1'; } catch (e) {}
        HELP.route();
      });
      if (guideEdit && !editGuide) guideHead.appendChild(guideEdit);

      var stepHead = HELP.h('div', { class: 'cr-help-head cr-help-step-head' }, [
        HELP.h('h2', { class: 'cr-help-h2 cr-help-step-heading' }, [
          'Step ' + (idx + 1) + ' of ' + steps.length + ' — ' + step.title
        ])
      ]);
      var stepChip = HELP.editedChip(stepTarget);
      if (stepChip) stepHead.appendChild(stepChip);
      var stepEdit = HELP.editButton(stepTarget, function () {
        try { window.location.hash = stepHash + '?edit=step'; } catch (e) {}
        HELP.route();
      });
      if (stepEdit && !editStep) stepHead.appendChild(stepEdit);

      var main = HELP.h('div', { class: 'cr-help-main' }, [
        stepbar,
        HELP.h('div', { class: 'cr-help-eyebrow' }, [
          'GUIDE · ' + steps.length + ' STEPS'
        ]),
        guideHead
      ]);
      if (editGuide) {
        main.appendChild(HELP.editForm(guideTarget, 'guide', guide, {
          onDone: function () {
            try { window.location.hash = stepHash; } catch (e) {}
            HELP.route();
          },
          onCancel: function () {
            try { window.location.hash = stepHash; } catch (e) {}
            HELP.route();
          }
        }));
      } else {
        main.appendChild(HELP.h('p', { class: 'cr-help-summary' }, [guide.summary || '']));
        var guideCompare = HELP.compareBlock(guideTarget);
        if (guideCompare) main.appendChild(guideCompare);
      }
      main.appendChild(stepHead);
      main.appendChild(HELP.h('div', { class: 'cr-help-step-status' }, [
        HELP.statusChip(st.status)
      ]));
      if (editStep) {
        main.appendChild(HELP.editForm(stepTarget, 'step', step, {
          onDone: function () {
            try { window.location.hash = stepHash; } catch (e) {}
            HELP.route();
          },
          onCancel: function () {
            try { window.location.hash = stepHash; } catch (e) {}
            HELP.route();
          }
        }));
      } else {
        main.appendChild(HELP.mdLite(step.body || step.summary || ''));
        var stepCompare = HELP.compareBlock(stepTarget);
        if (stepCompare) main.appendChild(stepCompare);
      }
      if (st.status === 'blocked') {
        main.appendChild(HELP.h('p', { class: 'cr-help-blocked-note' }, [
          'Cannot start yet: finish ' + (st.needs || []).join(', ') + ' first.'
        ]));
      }
      // A blocked step has no usable write: its prerequisite must be finished first.
      // (The rail already renders it as a non-link.)
      var card = st.status === 'blocked' ? null : HELP.actionCard(step);
      if (card) main.appendChild(card);
      // A blocked step is never clickable, so it gets no hand-off either.
      var goCard = st.status === 'blocked' ? null : HELP.gotoCard(step.goto, {
        wait: st.status !== 'done' && st.status !== 'default'
      });
      if (goCard) main.appendChild(goCard);
      var ask = HELP.askClaudeButton(step, guide);
      if (ask) main.appendChild(ask);

      var foot = HELP.h('div', { class: 'cr-help-prevnext' });
      if (idx > 0) {
        foot.appendChild(HELP.h('a', {
          class: 'cr-help-link', href: '#help/guide/' + guide.id + '/' + steps[idx - 1].id
        }, ['‹ Previous: ' + steps[idx - 1].title]));
      }
      if (idx < steps.length - 1) {
        foot.appendChild(HELP.h('a', {
          class: 'cr-help-link cr-help-next', href: '#help/guide/' + guide.id + '/' + steps[idx + 1].id
        }, ['Next: ' + steps[idx + 1].title + ' ›']));
      }
      main.appendChild(foot);

      HELP.frame(HELP.renderNav({ kind: 'guide', id: guide.id }), main,
        HELP.renderRail(guide, currentSid));
    };

    HELP.healthRows = function () {
      var rows = [];
      HELP.guides().forEach(function (guide) {
        (guide.steps || []).forEach(function (step) {
          var check = step.check;
          if (!check || check[0] !== 'health') return;
          var st = HELP.stepState(guide.id, step.id);
          rows.push({ title: step.title, status: st.status });
        });
      });
      return rows;
    };

    HELP.resultMeta = function (entry) {
      if (entry.kind === 'Setting') {
        return entry.key + ' = ' + entry.valueText +
          (entry.modified ? ' · Changed from default' : '');
      }
      if (entry.kind === 'Step') {
        var st = HELP.stepState(entry.guide, entry.step);
        return entry.summary + ' · ' + HELP.statusWord(st.status);
      }
      if (entry.kind === 'Shortcut') return entry.value || entry.summary || '';
      if (entry.kind === 'Capability') return entry.where || entry.summary || '';
      return entry.summary || '';
    };

    HELP.openEntry = function (entry) {
      if (!entry) return false;
      if (entry.action && entry.action.kind === 'config' && HELP.ctx &&
          typeof HELP.ctx.emit === 'function') {
        HELP.ctx.emit('open:config', { section: entry.action.section });
        return true;
      }
      if (!entry.href) return false;
      try { window.location.hash = entry.href; } catch (e) {}
      HELP.route();
      return true;
    };

    HELP.renderSearch = function (q) {
      q = q == null ? '' : String(q);
      var entries = HELP.buildIndex(
        HELP.manifest || {}, (HELP.state && HELP.state.cfg) || {},
        { edits: (HELP.manifest && HELP.manifest.edits) || {}, state: HELP.state }
      );
      var results = HELP.search(entries, q, {});
      var list = HELP.h('div', { class: 'cr-help-results' });
      if (!results.length) {
        list.appendChild(HELP.h('p', { class: 'cr-help-muted' }, [
          q ? 'No help matches “' + q + '”.' : 'Type to search Setup and Help.'
        ]));
      }
      results.forEach(function (entry) {
        var link = HELP.h('a', {
          class: 'cr-help-result',
          href: entry.href || '#help',
          'data-kind': entry.kind
        }, [
          HELP.h('span', { class: 'cr-help-kind cr-help-kind--' + entry.kind.toLowerCase() }, [
            entry.kind.toUpperCase()
          ]),
          HELP.h('span', { class: 'cr-help-result-title' }, [entry.title]),
          HELP.h('span', { class: 'cr-help-result-meta' }, [HELP.resultMeta(entry)])
        ]);
        link.addEventListener('click', function (e) {
          if (entry.action && entry.action.kind === 'config' && HELP.ctx &&
              typeof HELP.ctx.emit === 'function') {
            if (e && e.preventDefault) e.preventDefault();
            HELP.openEntry(entry);
          }
        });
        list.appendChild(link);
      });
      var main = HELP.h('div', { class: 'cr-help-main' }, [
        HELP.h('div', { class: 'cr-help-eyebrow' }, ['SEARCH']),
        HELP.h('h1', { class: 'cr-help-title' }, ['Search Setup and Help']),
        HELP.searchForm(q),
        HELP.h('p', { class: 'cr-help-muted' }, [
          results.length + (results.length === 30 ? '+ results' : ' results')
        ]),
        list
      ]);
      HELP.frame(HELP.renderNav({ kind: 'search', q: q }), main,
        HELP.h('aside', { class: 'cr-help-aside', 'aria-label': 'Search tips' }, [
          HELP.h('div', { class: 'cr-help-aside-label' }, ['Search tips']),
          HELP.h('div', { class: 'cr-help-aside-note' }, [
            'Prefix with ? for help only, > for settings and actions. ' +
            '@modified shows changed settings; @edited shows edited help text.'
          ])
        ]));
    };

    HELP.pageHintsSection = function () {
      var hints = (HELP.manifest && HELP.manifest.hints) || {};
      var keys = Object.keys(hints);
      if (!keys.length) return null;
      var pref = HELP.hintsPref();
      var toggle = UI.button('Show first-visit hints: ' + (pref.off ? 'Off' : 'On'), {
        kind: 'ghost', size: 'sm', class: 'cr-help-toggle cr-help-hints-toggle'
      });
      toggle.setAttribute('role', 'switch');
      toggle.setAttribute('aria-checked', String(!pref.off));
      toggle.setAttribute('aria-label', 'Show first-visit hints');
      toggle.addEventListener('click', function () {
        var p = HELP.hintsPref();
        p.off = !p.off;
        HELP.setHintsPref(p);
        HELP.removeAllHints();
        HELP.renderHome();
      });
      var again = UI.button('Show hints again', {
        kind: 'outline', size: 'sm', class: 'cr-help-hints-again'
      });
      again.addEventListener('click', function () {
        var p = HELP.hintsPref();
        p.off = false;
        p.dismissed = [];
        HELP.setHintsPref(p);
        HELP.renderHome();
      });
      var rows = keys.map(function (key) {
        var target = 'hint:' + key;
        var editing = HELP.editHint === key && HELP.viewerCanEdit();
        var kids = [HELP.h('span', { class: 'cr-help-hint-view' }, [key])];
        if (editing) {
          kids.push(HELP.editForm(target, 'hint', { id: key, text: hints[key] }, {
            onDone: function () { HELP.editHint = null; HELP.renderHome(); },
            onCancel: function () { HELP.editHint = null; HELP.renderHome(); }
          }));
        } else {
          kids.push(HELP.h('span', { class: 'cr-help-hint-text' }, [String(hints[key])]));
          var chip = HELP.editedChip(target);
          if (chip) kids.push(chip);
          var edit = HELP.editButton(target, function () {
            HELP.editHint = key;
            HELP.renderHome();
          });
          if (edit) kids.push(edit);
          var compare = HELP.compareBlock(target);
          if (compare) kids.push(compare);
        }
        return HELP.h('div', {
          class: 'cr-help-hint-row' + (editing ? ' is-editing' : ''),
          'data-hint': key
        }, kids);
      });
      return HELP.h('section', { class: 'cr-help-hints' }, [
        HELP.h('h2', { class: 'cr-help-h2' }, ['Page hints']),
        HELP.h('div', { class: 'cr-help-hints-ctl' }, [
          toggle, again
        ]),
        HELP.h('div', { class: 'cr-help-hints-list' }, rows)
      ]);
    };

    HELP.renderHome = function () {
      var next = (HELP.state && HELP.state.next) || [];
      var nextCards = next.slice(0, 3).map(function (item, idx) {
        var dot = item.step.indexOf('.');
        var gid = dot < 0 ? item.step : item.step.slice(0, dot);
        var sid = dot < 0 ? '' : item.step.slice(dot + 1);
        var guide = HELP.guide(gid);
        var step = guide && HELP.stepById(guide, sid);
        if (!guide || !step) return null;
        return HELP.h('div', {
          class: 'cr-help-next-card' + (idx === 0 ? ' is-primary' : '')
        }, [
          HELP.h('div', { class: 'cr-help-next-title' }, [step.title]),
          HELP.h('div', { class: 'cr-help-next-why' }, [item.why || '']),
          HELP.h('a', {
            class: 'ui-btn ui-button',
            'data-kind': idx === 0 ? 'solid' : 'outline',
            'data-size': 'md',
            style: 'text-decoration:none',
            href: '#help/guide/' + gid + '/' + sid
          }, [idx === 0 ? 'Start this step' : 'Open step'])
        ]);
      }).filter(Boolean);

      var guideCards = HELP.guides().map(function (guide) {
        var counts = HELP.guideCounts(guide);
        var blocked = (guide.steps || []).some(function (step) {
          return HELP.stepState(guide.id, step.id).status === 'blocked';
        });
        var nextStep = HELP.stepById(guide, HELP.firstOpenStep(guide));
        var pct = counts.total ? Math.round((counts.done / counts.total) * 100) : 0;
        var body = [
          HELP.h('div', { class: 'cr-help-guide-title' }, [guide.title]),
          HELP.h('div', { class: 'cr-help-guide-summary' }, [guide.summary || '']),
          HELP.h('div', { class: 'cr-help-progress' }, [
            HELP.h('span', { class: 'cr-help-progress-fill', style: 'width:' + pct + '%' }, [])
          ]),
          HELP.h('div', { class: 'cr-help-guide-foot' }, [
            counts.done + ' of ' + counts.total +
            (nextStep && counts.done < counts.total ? ' · next: ' + nextStep.title : '')
          ])
        ];
        if (blocked) {
          body.push(HELP.h('div', { class: 'cr-help-blocked-note' }, [
            'Cannot start yet — a prerequisite is not done.'
          ]));
          return HELP.h('div', { class: 'cr-help-guide-card is-blocked' }, body);
        }
        return HELP.h('a', {
          class: 'cr-help-guide-card', href: '#help/guide/' + guide.id
        }, body);
      });

      var main = HELP.h('div', { class: 'cr-help-main' }, [
        HELP.h('div', { class: 'cr-help-eyebrow' }, ['HELP CENTER']),
        HELP.h('h1', { class: 'cr-help-title' }, ['Learn ai-tracker by setting it up']),
        HELP.h('p', { class: 'cr-help-summary' }, [
          "Ticks come from this machine's real state, not from pages you opened."
        ]),
        HELP.h('h2', { class: 'cr-help-h2' }, ['Next for you']),
        HELP.h('div', { class: 'cr-help-next' }, nextCards.length ? nextCards : [
          HELP.h('div', { class: 'cr-help-next-card' }, [
            HELP.h('div', { class: 'cr-help-next-title' }, ['Nothing is waiting on this machine.']),
            HELP.h('div', { class: 'cr-help-next-why' }, ['Every required step is done or already the default.'])
          ])
        ]),
        HELP.h('h2', { class: 'cr-help-h2' }, ['Guides']),
        HELP.h('div', { class: 'cr-help-guides' }, guideCards)
      ]);
      var pageHints = HELP.pageHintsSection();
      if (pageHints) main.appendChild(pageHints);

      var health = HELP.healthRows();
      var asideKids = [HELP.h('div', { class: 'cr-help-aside-label' }, ['Your setup at a glance'])];
      if (health.length) {
        health.forEach(function (row) {
          asideKids.push(HELP.h('div', { class: 'cr-help-glance-row' }, [
            HELP.h('span', {}, [row.title]), HELP.statusChip(row.status)
          ]));
        });
      } else {
        asideKids.push(HELP.h('div', { class: 'cr-help-aside-note' }, [
          'Open a guide to see live checks.'
        ]));
      }
      asideKids.push(HELP.h('a', { class: 'cr-help-link', href: '#help/guide/first-run' }, [
        'Open the full checklist'
      ]));
      HELP.frame(HELP.renderNav({ kind: 'home' }), main,
        HELP.h('aside', { class: 'cr-help-aside', 'aria-label': 'Your setup at a glance' }, asideKids));
    };

    HELP.frame = function (nav, main, aside) {
      if (!HELP.slot) return;
      HELP.clear(HELP.slot);
      var screen = HELP.h('div', { class: 'cr-help-screen' });
      var navToggle = UI.button('Help', {
        kind: 'ghost', size: 'sm', icon: 'menu', class: 'cr-help-navtoggle'
      });
      navToggle.setAttribute('aria-expanded', 'false');
      navToggle.setAttribute('aria-label', 'Open Help navigation');
      var scrim = HELP.h('div', { class: 'cr-help-scrim' });
      function closeDrawers() {
        screen.classList.remove('is-nav-open');
        screen.classList.remove('is-steps-open');
        navToggle.setAttribute('aria-expanded', 'false');
        var bar = screen.querySelectorAll('.cr-help-stepbar')[0];
        if (bar) bar.setAttribute('aria-expanded', 'false');
      }
      navToggle.addEventListener('click', function () {
        var open = !screen.classList.contains('is-nav-open');
        closeDrawers();
        if (open) {
          screen.classList.add('is-nav-open');
          navToggle.setAttribute('aria-expanded', 'true');
        }
      });
      scrim.addEventListener('click', closeDrawers);
      nav.addEventListener('click', function (e) {
        var t = e && e.target;
        if (t && t.tagName === 'A') closeDrawers();
      });
      // Phone: the nav is a drawer, so search sits above the content instead.
      var mobileSearch = HELP.h('div', { class: 'cr-help-mobilesearch' }, [
        HELP.searchForm('')
      ]);
      if (main.firstChild) main.insertBefore(mobileSearch, main.firstChild);
      else main.appendChild(mobileSearch);
      screen.appendChild(navToggle);
      screen.appendChild(nav);
      screen.appendChild(main);
      if (aside) screen.appendChild(aside);
      screen.appendChild(scrim);
      HELP.slot.appendChild(screen);
      // The help view's own first-visit hint lives above the screen, and a
      // showView('help') call runs before route() replaces the slot content.
      HELP.hint('help', HELP.slot);
      HELP.mountUndoBar();
    };

    HELP.removeHintsIn = function (slot) {
      if (!slot || typeof slot.querySelectorAll !== 'function') return;
      var old = slot.querySelectorAll('.cr-hint');
      for (var i = 0; i < old.length; i++) {
        if (old[i].parentNode) old[i].parentNode.removeChild(old[i]);
        else if (typeof old[i].remove === 'function') old[i].remove();
      }
    };

    HELP.removeAllHints = function () {
      if (typeof document === 'undefined' || !document.querySelectorAll) return;
      var old = document.querySelectorAll('.cr-hint');
      for (var i = 0; i < old.length; i++) {
        if (old[i].parentNode) old[i].parentNode.removeChild(old[i]);
        else if (typeof old[i].remove === 'function') old[i].remove();
      }
    };

    HELP.hintsPref = function () {
      var raw = null;
      try { raw = window.localStorage ? window.localStorage.getItem('cr.help.hints') : null; } catch (e) {}
      var parsed = {};
      try { parsed = raw ? JSON.parse(raw) : {}; } catch (e) { parsed = {}; }
      if (!parsed || typeof parsed !== 'object') parsed = {};
      return {
        off: !!parsed.off,
        dismissed: Array.isArray(parsed.dismissed) ? parsed.dismissed.filter(function (v) {
          return typeof v === 'string';
        }) : []
      };
    };

    HELP.setHintsPref = function (pref) {
      pref = pref || {};
      var clean = {
        off: !!pref.off,
        dismissed: Array.isArray(pref.dismissed) ? pref.dismissed.filter(function (v) {
          return typeof v === 'string';
        }) : []
      };
      try {
        if (window.localStorage) {
          window.localStorage.setItem('cr.help.hints', JSON.stringify(clean));
        }
      } catch (e) {}
      return clean;
    };

    // One first-visit strip per view. Text comes from the server's merged
    // manifest (edits included); only the dismissal is browser state.
    HELP.hint = function (view, slot) {
      HELP.removeHintsIn(slot);
      if (!slot || !HELP.manifest || !HELP.manifest.hints) return;
      var text = HELP.manifest.hints[view];
      if (!text) return;
      var pref = HELP.hintsPref();
      if (pref.off || pref.dismissed.indexOf(view) >= 0) return;
      var node = HELP.h('div', {
        class: 'cr-hint', role: 'note', 'data-view': view
      }, [
        HELP.h('span', { class: 'cr-hint-text' }, [String(text) + ' ']),
        HELP.h('a', { class: 'cr-help-link cr-hint-more', href: '#help/topic/view:' + view }, [
          'Learn more'
        ]),
        UI.button('Got it', { kind: 'ghost', size: 'sm', class: 'cr-hint-got' })
      ]);
      var got = node.querySelectorAll('.cr-hint-got')[0];
      got.addEventListener('click', function () {
        var p = HELP.hintsPref();
        if (p.dismissed.indexOf(view) < 0) p.dismissed.push(view);
        HELP.setHintsPref(p);
        if (node.parentNode) node.parentNode.removeChild(node);
      });
      if (slot.firstChild) slot.insertBefore(node, slot.firstChild);
      else slot.appendChild(node);
    };

    HELP.parseHelpHash = function (hash) {
      var h = String(hash || '');
      if (h === '#help') return { kind: 'home' };
      var m = /^#help\/([a-z]+)(?:\/([^?]*))?(?:\?(.*))?$/.exec(h);
      if (!m) return null;
      var kind = m[1];
      var rest = m[2] || '';
      var query = m[3] || '';
      var editMatch = /(?:^|&)edit(?:=([^&]*))?(?:&|$)/.exec(query);
      var edit = editMatch ? (editMatch[1] || '1') : '';
      if (kind === 'search') {
        var qm = /(?:^|&)q=([^&]*)/.exec(query);
        var q = '';
        if (qm) {
          // A hand-edited/truncated hash can carry a bad percent escape; treat
          // it as an empty query instead of letting URIError blank the view.
          try { q = decodeURIComponent(qm[1].replace(/\+/g, ' ')); } catch (e) { q = ''; }
        }
        return { kind: 'search', q: q };
      }
      if (kind === 'topic') {
        if (!/^[a-z0-9:.-]+$/.test(rest)) return null;
        return { kind: 'topic', id: rest, edit: edit };
      }
      if (kind === 'guide') {
        var parts = rest.split('/');
        if (!parts[0] || parts.length > 2) return null;
        if (!/^[a-z0-9:.-]+$/.test(parts[0])) return null;
        if (parts.length === 2 && !/^[a-z0-9:.-]+$/.test(parts[1])) return null;
        return { kind: 'guide', id: parts[0], step: parts[1] || '', edit: edit };
      }
      return null;
    };

    HELP.helpHref = function (route) {
      if (!route) return '#help';
      if (route.topic) return '#help/topic/' + route.topic;
      if (route.guide) return '#help/guide/' + route.guide + (route.step ? '/' + route.step : '');
      if (route.q != null) return '#help/search?q=' + encodeURIComponent(route.q);
      return '#help';
    };

    HELP.open = function (p) {
      p = p || {};
      var href = HELP.helpHref(p);
      if (p.newTab) {
        try { window.open(href, 'aitracker-help'); } catch (e) {}
        return;
      }
      try { window.location.hash = href; } catch (e) {}
      HELP.route();
    };

    HELP.route = function () {
      if (!HELP.slot) return false;
      var r = HELP.parseHelpHash(window.location && window.location.hash);
      if (!r) { HELP.renderHome(); return true; }
      if (r.kind === 'home') HELP.renderHome();
      else if (r.kind === 'topic') {
        if (HELP.topic(r.id)) HELP.renderTopic(r.id, { edit: r.edit });
        else HELP.renderHome();
      } else if (r.kind === 'guide') {
        if (HELP.guide(r.id)) HELP.renderGuide(r.id, r.step, { edit: r.edit });
        else HELP.renderHome();
      } else if (r.kind === 'search') {
        HELP.renderSearch(r.q);
      }
      return true;
    };

    HELP.setData = function (manifest, state) {
      HELP.manifest = manifest || null;
      HELP.state = state || null;
      if (HELP.slot) HELP.route();
      if (typeof HELP.onData === 'function') {
        try { HELP.onData(); } catch (e) {}
      }
    };

    HELP.load = function () {
      if (typeof fetch !== 'function') return;
      var get = function (url) {
        return fetch(url).then(function (r) { return r.json(); });
      };
      try {
        Promise.all([get('/api/help'), get('/api/help/state')]).then(function (res) {
          HELP.setData(res[0], res[1]);
        }).catch(function () {});
      } catch (e) {}
    };

    HELP.mount = function (slot, ctx) {
      HELP.slot = slot;
      HELP.ctx = ctx || null;
      HELP.sync.start();
      if (!HELP.manifest) HELP.load();
      else HELP.route();
      try { window.addEventListener('hashchange', HELP.route); } catch (e) {}
    };

    window.CR.help = HELP;
  } catch (e) {
    try { console.error('[CR] Setup and Help failed to load', e); } catch (_) {}
  }
})();
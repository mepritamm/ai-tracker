// Control Room — shell, top bar, session rail, triage strip, 8-tile board.
// Source of truth: design_handoff_control_room/02-shell-and-board.md.
//
// Session-list shape consumed here (verified against the real code, not
// guessed — see the exact key list in the module doc-comment at the bottom
// of this file's report). The live list arrives through
// CR.board.update(state) where state = { sessions, now }; the only fetches
// here are the older-page loader (/api/list/page) and the shared search
// (/api/search), both server-owned shapes.

window.CR = window.CR || {};

(function () {
  'use strict';

  // Mirrors config.LIVE_WINDOW (server) / LIVE (app.js) — same constant, same
  // meaning, per CLAUDE.md's "Liveness is one constant" rule. app.js's `LIVE`
  // IS reachable here: page.py concatenates every web/*.js file into ONE
  // <script> tag, app.js first (page.py: read("app.js") + read_ext(".js")),
  // so its top-level server-served `LIVE` (page.py) sits in the same script-level scope
  // this IIFE closes over — verified by reading page.py, not assumed (an
  // earlier version of this comment claimed app.js wasn't reachable; that was
  // false). Derived from it with a safe literal fallback only for the
  // (currently never-exercised) case this file is ever loaded standalone.
  var LIVE_WINDOW = (typeof LIVE !== 'undefined') ? LIVE : 300;

  // Sort rank for the board — doc 02 "Sort order" gives awaiting/flagged/working/
  // landed/idle verbatim but is silent on 'failing' (01-foundations.md's state
  // table names six states; doc 02's own RANK object only ever had five). Slotted
  // between flagged and working: 01's table lists Failing right after Flagged, and
  // both are "something is actively wrong" states that outrank plain 'working' —
  // awaiting/flagged keep their original 0/1 values (no reshuffle above 'failing'),
  // working/landed/idle each shift down by one to make room.
  var RANK = { awaiting: 0, flagged: 1, failing: 2, working: 3, landed: 4, idle: 5 };
  function noteTotal(s) { return s.note_total == null ? (s.note_count || 0) : s.note_total; }

  // ----------------------------------------------------------------------
  // Pure derivations — no DOM, no ctx. Easy to unit-test in isolation.
  // ----------------------------------------------------------------------

  // NOTE: the session-list dict has no `state` field. Verified shape (list
  // dict): registry.all_sessions() (aitracker/registry.py:14-76) yields each
  // provider's list() dict plus pinned/note_count/open_flags/continued_as/
  // continued_from (registry.py:68-74); providers/claude.py's list_sessions()
  // (providers/claude.py:246-284) emits id/project/cwd/title/prompt/source/
  // agent/group/groupLabel/parentId/bg/waiting/ended/mtime; providers/
  // auggie.py's list() (providers/auggie.py:160-168) emits the same key set.
  // `state` here is derived from waiting/open_flags/fail_cmd/mtime+ended, mirroring
  // the precedence app.js's own sidebar already uses (waiting > done-if-live
  // > live > idle — aitracker/web/app.js:817-820), with open_flags slotted
  // into RANK's 'flagged' step. The doc's state vocabulary (01-foundations.md)
  // also names a sixth state, "Failing" (a command/test returned non-zero) —
  // that signal is computed today ONLY inside a session's parsed *detail* dict
  // (parse_session()'s `counts.errors`/`counts.tests_failed`, providers/claude.py),
  // never emitted into the list-endpoint shape (list_sessions()) this module is
  // fed, so this board has no live source for it yet (a REQUIRED ADDITION: thread
  // a `fail_cmd` string — the failing command's name, ''/absent when nothing is
  // failing — into the list dict the same way `open_flags`/`pr_num`/`note_count`
  // already are). Wired defensively ahead of that addition, same pattern this file
  // already uses for pr_num et al: the check below is a no-op today (no provider
  // ever sets `fail_cmd`) and lights up the instant one does, with zero risk to
  // any session that doesn't carry the field.
  // BUG FIX: `s.ended` (both providers/claude.py and providers/auggie.py) is computed
  // from the MAIN transcript alone — true the instant the foreground turn closes with
  // assistant text, even while background agents the session spawned are still running.
  // `s.bg` (providers/claude.py's _mtime_and_bg — Auggie has no background-agent concept
  // and always emits `bg: 0`, so this reduces to the original `!s.ended` check there,
  // unaffected) counts those live background agents. A session is genuinely still
  // WORKING whenever either half is true: its own foreground turn hasn't finished, OR
  // it has background agents active right now. This is the ONE place that test is made —
  // sessionState() and triageCounts() below both call it, so the board's WORKING count,
  // its tile state, the rail dot colour and the orb pip can never disagree on it again
  // (the bug this fixes: a session with ended:true, bg:3, fresh mtime counted as
  // WORKING==0 and rendered as a 'landed' tile with an empty now_line).
  // PARITY FIX: delegates to app.js's `isSessionWorking()` (defined once, globally --
  // app.js is concatenated ahead of every ext_cr_*.js by page.py's build_page()) rather
  // than keeping its own copy of the formula. Two copies of this exact predicate is what
  // let classic's sidebar and this board disagree in the first place (classic never got
  // the bg-aware fix); a shared global is the actual fix for the parity requirement.
  function isWorking(s, live) {
    if (typeof isSessionWorking === 'function') return isSessionWorking(s, live);
    return !!live && (!s.ended || !!s.bg || !!s.shells_running);
  }

  function sessionState(s, now) {
    var live = (now - (s.mtime || 0)) < LIVE_WINDOW;
    if (s.waiting) return 'awaiting';
    if (s.open_flags) return 'flagged';
    if (live && s.fail_cmd) return 'failing';
    if (isWorking(s, live)) return 'working';
    if (live && s.ended) return 'landed';
    return 'idle';
  }

  // Rail ordering — doc 02 "Ordering (decision 2)", reproduced verbatim.
  function railOrder(sessions) {
    function byRecency(a, b) { return b.mtime - a.mtime; }
    var pinned = sessions.filter(function (s) { return s.pinned; }).sort(byRecency);
    var unpinned = sessions.filter(function (s) { return !s.pinned; }).sort(byRecency);
    return { pinned: pinned, unpinned: unpinned };
  }

  // ----------------------------------------------------------------------
  // Rail group-by (decision 2) — a layer ON TOP of railOrder()/railRow(), never
  // a fork of either. Pinned sessions always lead, in their own untouched
  // "📌 Pinned" section (railOrder's own `pinned` bucket, rendered exactly as
  // before by renderSessionRows) — grouping only ever subdivides the UNPINNED
  // bucket, so "pinned leads regardless of grouping" holds by construction in
  // every mode, including 'none'. Persisted the same way cr.sessionsPageSize
  // is: a JSON-encoded value under its own key.
  var RAIL_GROUP_MODES = ['directory', 'activeness', '24h', '7d', '30d', 'none'];
  var RAIL_GROUP_LABELS = {
    directory: 'Directory', activeness: 'Activeness',
    '24h': 'Last 24 hours', '7d': 'Last 7 days', '30d': 'Last 30 days', none: 'None'
  };
  function railGroupMode() {
    var raw = null;
    try { raw = JSON.parse(localStorage.getItem('cr.railGroupBy')); } catch (e) { raw = null; }
    return (typeof raw === 'string' && RAIL_GROUP_MODES.indexOf(raw) >= 0) ? raw : 'none';
  }
  function persistRailGroupMode(mode) {
    if (RAIL_GROUP_MODES.indexOf(mode) < 0) mode = 'none';
    try { localStorage.setItem('cr.railGroupBy', JSON.stringify(mode)); } catch (e) {}
    return mode;
  }

  // 'activeness' reuses sessionState() — the ONE state derivation — never a
  // second one; ordered by the same attention-priority the board itself uses
  // (RANK), plus idle last (the rail, unlike the board, does show idle rows).
  // ADVERSARIAL REVIEW FIX: sessionState() can return SIX states -- it returns
  // 'failing' whenever a live session has `fail_cmd` (see sessionState below) --
  // but this list only ever named five. groupUnpinnedSessions() filters its
  // buckets THROUGH this list, so under group-by "activeness" every failing
  // session was dropped from the rail entirely: the one session you most need to
  // see rendered nowhere at all. Ordered to match RANK above, which already
  // slots failing between flagged and working.
  var ACTIVENESS_GROUP_ORDER = ['awaiting', 'flagged', 'failing', 'working', 'landed', 'idle'];
  var ACTIVENESS_GROUP_LABEL = {
    awaiting: 'Waiting on you', flagged: 'Flagged', failing: 'Failing', working: 'Working',
    landed: 'Landed', idle: 'Idle'
  };

  // Splits an already-ordered (newest-first) array of unpinned sessions into
  // named buckets for the chosen mode, preserving each session's relative
  // order within its bucket — the recency ordering railOrder() already
  // established is inherited, never re-sorted. Returns
  // [{ label, sessions }, …], empty buckets omitted; mode 'none' returns the
  // whole array as one label-less bucket (renderSessionRows keeps its
  // original unlabeled-flat rendering in that case).
  function groupUnpinnedSessions(sessions, now, mode) {
    if (mode === 'none' || !mode) return [{ label: null, sessions: sessions }];
    if (mode === 'activeness') {
      var buckets = {};
      sessions.forEach(function (s) {
        var k = sessionState(s, now);
        (buckets[k] = buckets[k] || []).push(s);
      });
      return ACTIVENESS_GROUP_ORDER
        .filter(function (k) { return buckets[k] && buckets[k].length; })
        .map(function (k) { return { label: ACTIVENESS_GROUP_LABEL[k], sessions: buckets[k] }; });
    }
    if (mode === 'directory') {
      var order = [], byDir = {};
      sessions.forEach(function (s) {
        var k = s.cwd || '';
        if (!byDir[k]) { byDir[k] = { label: shortDir(k) || '(no directory)', sessions: [], mtime: 0 }; order.push(k); }
        byDir[k].sessions.push(s);
        byDir[k].mtime = Math.max(byDir[k].mtime, s.mtime || 0);
      });
      order.sort(function (a, b) { return byDir[b].mtime - byDir[a].mtime; });   // freshest directory first
      return order.map(function (k) { return { label: byDir[k].label, sessions: byDir[k].sessions }; });
    }
    // Time-recency modes ('24h' | '7d' | '30d'): each mode's own window is the
    // single split point — "sessions touched within this window" vs. "older
    // than it" — rather than a fixed calendar breakdown, since the owner's
    // six options name three different WINDOW SIZES to group by, not one
    // shared bucket set.
    var span = mode === '24h' ? 86400 : (mode === '7d' ? 7 * 86400 : 30 * 86400);
    var windowLabel = mode === '24h' ? 'Last 24 hours' : (mode === '7d' ? 'Last 7 days' : 'Last 30 days');
    var olderLabel = mode === '24h' ? 'Older than 24 hours' : (mode === '7d' ? 'Older than 7 days' : 'Older than 30 days');
    var recent = [], older = [];
    sessions.forEach(function (s) { ((now - (s.mtime || 0)) < span ? recent : older).push(s); });
    var out = [];
    if (recent.length) out.push({ label: windowLabel, sessions: recent });
    if (older.length) out.push({ label: olderLabel, sessions: older });
    return out;
  }

  // THE ONE "is this session represented by an agent-group bucket" test.
  // DEFECT 1: `agent: true` alone is NOT enough — providers/claude.py's
  // _is_bg_agent() (:370) returns true for sessionKind == "bg" OR source ==
  // "sdk-cli", while _agent_group() (:382) only ever buckets sdk-cli sessions
  // and returns ("","") for everything else. So a plain `claude --bg` agent is
  // `agent: true, group: ""` — it belongs to NO bucket and must therefore be
  // rendered as an ordinary row/tile. boardTiles() already had this predicate
  // inline (its own comment records the live-verified "950 sessions, 1 working,
  // 0 tiles" symptom); the rail's three call sites each still used a bare
  // `!s.agent`, so an ungrouped agent session appeared in neither the flat rows
  // nor the buckets and vanished from the rail, the collapsed orbs and the
  // Sessions-destination count. Hoisted here so every consumer asks the SAME
  // question — a second copy of this predicate is exactly what caused the bug.
  function isGroupedAgent(s) { return !!(s.agent && s.group); }

  // NOTE: doc 02 says "Agent-group tiles span 2 columns and sit last" and its
  // tile-anatomy table lists an "Agent group" row, but boardTiles' own
  // pseudocode never shows how groups are built — it only sorts/caps plain
  // sessions. Reading taken here (same bucketing key app.js's sidebar
  // already uses for its "🤖 Agents · <repo>" row, app.js:750): sessions
  // with `agent === true` are pulled out of individual ranking and folded
  // into one tile per `group` bucket (repo/sandbox), counted only while at
  // least one session in the bucket is non-idle, then appended after the
  // individually-ranked tiles, before the board tile cap (boardTileCap()) is applied.
  function agentGroups(sessions, now) {
    var buckets = {};
    var order = [];
    sessions.forEach(function (s) {
      if (!isGroupedAgent(s)) return;
      if (sessionState(s, now) === 'idle') return;
      var b = buckets[s.group];
      if (!b) {
        b = { kind: 'agent-group', group: s.group, label: s.groupLabel || s.group,
              sessions: [], mtime: 0, pinned: false };
        buckets[s.group] = b;
        order.push(b);
      }
      b.sessions.push(s);
      b.mtime = Math.max(b.mtime, s.mtime || 0);
      b.pinned = b.pinned || !!s.pinned;
    });
    order.sort(function (a, b) { return b.mtime - a.mtime; });
    return order;
  }

  // GAP CLOSE (rail parity, requirement/task 2): classic's collapseAgents()
  // (app.js) folds re-runs of the SAME agent task (same prompt, falling back
  // to title/id) into one row, newest run's fields winning, with `_runs`
  // counting how many were folded — otherwise a task re-executed a dozen
  // times floods an expanded "🤖 Agents · <repo>" bucket with a dozen
  // near-identical rows instead of one. Ported here (rail's agent-bucket
  // expansion, below, had no equivalent — every run rendered its own row)
  // rather than shared, since app.js is out of this file's ownership for this
  // task; same Object.assign-style semantics (a plain-object copy stands in
  // for the spread/Map original, order preserved via a parallel array since
  // insertion order on string keys is reliable here).
  function collapseAgentRuns(arr) {
    var by = {}, order = [];
    arr.forEach(function (s) {
      var key = s.prompt || s.title || s.id;
      var g = by[key];
      if (!g) {
        g = {};
        Object.keys(s).forEach(function (k) { g[k] = s[k]; });
        g._runs = 1;
        by[key] = g;
        order.push(g);
      } else {
        var runs = g._runs + 1;
        if ((s.mtime || 0) >= (g.mtime || 0)) { Object.keys(s).forEach(function (k) { g[k] = s[k]; }); }
        g._runs = runs;
      }
    });
    return order;
  }

  // The board's first-screen size is SERVER policy now: config.BOARD_INITIAL,
  // served on /api/list as X-Board-Initial and parsed into app.js's
  // `boardInitial` window property. The old per-browser board-tiles slider is
  // gone — it was a second source of truth, so two browsers could show two
  // different boards for the same server. Read fresh on every call (never
  // cached at mount), so a Config change lands on the next poll re-render.
  // Fallback 8 only when the header has not arrived (or this file runs alone).
  function boardInitialCount() {
    var raw = (typeof window !== 'undefined') ? window.boardInitial : null;
    var n = (typeof raw === 'number') ? raw : parseInt(raw, 10);
    return (isFinite(n) && n > 0) ? Math.round(n) : 8;
  }
  // The scroll step is the same server-owned shape: config.BOARD_PAGE, served
  // as X-Board-Page into app.js's `boardPage` window property.
  function boardPageStep() {
    var raw = (typeof window !== 'undefined') ? window.boardPage : null;
    var n = (typeof raw === 'number') ? raw : parseInt(raw, 10);
    return (isFinite(n) && n > 0) ? Math.round(n) : 24;
  }
  // Does Claude have rows past the poll's 200-row window? app.js parses
  // X-List-More into window.boardHasMore. Undefined (this file alone, or an
  // old server) means "try once": the first empty page then exhausts the feed.
  function boardHasMoreRows() {
    var raw = (typeof window !== 'undefined') ? window.boardHasMore : undefined;
    return raw === undefined ? true : !!raw;
  }
  // Kept as the name boardTiles() and the tests use for the first-screen cap.
  function boardTileCap() { return boardInitialCount(); }

  // Sessions destination, requirement 1: which session (if any) the tab should
  // seed the detail view with. "Last-opened" reuses the SAME `sid`/localStorage
  // tracking app.js's own pick()/track() already maintain (the live `cur` global
  // when reachable, falling back to the persisted localStorage key of the same
  // name) — not a second, parallel "last opened" concept. It only counts if that
  // session is still among the ones we currently know about (it may have aged out
  // of the 200-cap /api/list window, or the underlying log may be gone). Absent
  // that, "most-recently-active" means the newest-mtime session whose
  // sessionState() isn't 'idle' — i.e. genuinely live/waiting/flagged/just-landed,
  // not merely "exists somewhere in history". Returns null when neither exists,
  // which is requirement 2's "nothing opened yet / nothing active".
  function seedSessionId(sessions, now) {
    var lastSid = (typeof cur !== 'undefined' && cur) ? cur : null;
    if (!lastSid) {
      try { lastSid = localStorage.getItem('sid') || null; } catch (e) { lastSid = null; }
    }
    // CROSS-VIEW STATE: uiState 'sid' as a further fallback — honours a selection made in the
    // OTHER view (or another browser tab) that hasn't yet reached `cur`/the legacy localStorage
    // key above. In practice both already mirror this most of the time: ext_cr_boot.js's go()
    // calls app.js's pick(id), whose track() does `localStorage.setItem("sid",cur)` immediately
    // followed by `uiState.set('sid',cur)` — this is only a further safety net, and the legacy
    // key above is untouched, still checked FIRST, exactly as before.
    if (!lastSid && typeof uiState !== 'undefined') {
      try { lastSid = uiState.get('sid', null) || null; } catch (e) { lastSid = null; }
    }
    if (lastSid && sessions.some(function (s) { return s.id === lastSid; })) return lastSid;
    var active = sessions
      .filter(function (s) { return sessionState(s, now) !== 'idle'; })
      .sort(function (a, b) { return (b.mtime || 0) - (a.mtime || 0); });
    var seeded = active.length ? active[0].id : null;
    // Mirror a freshly-derived "most-recently-active" seed (no prior selection anywhere) into
    // uiState too, so the other view's next read honours it — the same mirror classic's own
    // track()/pick() does for a user-driven pick, just for this auto-seeded case.
    if (seeded && typeof uiState !== 'undefined') { try { uiState.set('sid', seeded); } catch (e) {} }
    return seeded;
  }

  // Module-level tile-match predicate — the ONE implementation of "does this
  // tile belong to triage bucket `key`", extracted from the old in-closure
  // passesFilter() so boardTiles() can filter the FULL session set, idle
  // included, BEFORE capping (see below) — passesFilter used to run AFTER
  // boardTiles' own cap, which is the second root cause this file fixes.
  // `now` is always supplied by the caller (boardTiles has it in hand), so
  // unlike old passesFilter there is no lastState fallback to carry. Keeps
  // every branch passesFilter had, in particular the agent-group branch
  // reading `t.sessions` (plural) and the pinned/flagged special cases —
  // those were bug fixes and must not regress.
  function tileMatches(t, key, now) {
    if (!key) return true;
    // PINNED (owner addition): not a per-tile `state` value, so it needs its
    // own branch, same shape as the 'flagged' special-case below. An
    // agent-group tile has no `.session` (it aggregates several), but DOES
    // carry its own `.pinned` (agentGroups() ORs every member's pinned flag
    // onto the group) — read straight off `t` for a group, off `t.session`
    // for an individual session tile.
    if (key === 'pinned') return t.kind === 'session' ? !!t.session.pinned : !!t.pinned;
    // A group passes when ANY member session matches, which is the same
    // question the strip's own count asked (agent-group tile aggregates
    // several sessions under `.sessions`, plural — see agentGroups()).
    if (t.kind !== 'session') {
      return (t.sessions || []).some(function (m) {
        return key === 'flagged' ? !!m.open_flags : sessionState(m, now) === key;
      });
    }
    if (key === 'flagged') return !!t.session.open_flags;
    return t.state === key;
  }

  // THE RULE (doc 02 "Sort order — this is the design"; README decision 2),
  // as amended by the owner (supersedes doc 02's "idle sessions never get a
  // tile", AND its "pinned group on top, unpinned below"): the first screen is
  // boardTileCap() tiles — config.BOARD_INITIAL, default 8, server-owned —
  // ordered by attention rank first (waiting-on-you outranks everything,
  // including recency), then by most recent activity, full stop; agent-group
  // tiles sit last. Scrolling appends further rows in pure recency order
  // (renderBoard's feed), so the cap is a first-screen size, not a wall.
  // Pinned is a marker and a triage filter only, not a board sort key
  // (see the sort comparator below for why).
  //
  // Two callers, two shapes of the same rule:
  //   - No `filterKey` (the default board view): idle sessions are NOT
  //     excluded any more — RANK already puts 'idle' last (5), so the
  //     existing sort alone puts every non-idle session ahead of every idle
  //     one, and the cap slice below naturally BACKFILLS with the
  //     most-recently-modified idle sessions once live/working/etc. run out.
  //     This is what makes the board non-empty when all 957 sessions are
  //     idle — the bug this fixes (previously: `.filter(state !== 'idle')`
  //     dropped every session before the sort even ran).
  //   - A `filterKey` (a triage-cell click): tileMatches() runs over the
  //     FULL individual+group tile set — idle included — BEFORE the cap is
  //     applied, so a filter like 'pinned' can surface idle-only matches
  //     (previously: the cap was applied first, so a filtered view could only
  //     ever show matches that happened to survive the unfiltered top-N —
  //     with idle sessions excluded outright, that top-N was empty).
  //
  // Returned value is a plain Array (so existing callers' `.filter()`/
  // `.length`/`[i]` usage — ext_cr_boot.js's computeTriage(), this file's own
  // keyboard 't' handler — keep working unchanged with a 2-arg call) with one
  // extra property, `.total`: the count BEFORE the cap slice (matched count
  // when filtered, else the full session count) — smaller diff than
  // switching every caller to a `{tiles, total}` shape, and enough for
  // renderCapFooter() to report the cap-footer honestly per view.
  //
  // `showAll` (TASK: cap + show-all toggle) lifts the boardTileCap() slice below. It is an
  // explicit 4th argument, never read from uiState internally here, by design: the two
  // pre-existing 2-arg callers — ext_cr_boot.js's computeTriage() (the "N of M needing
  // attention" backline hint) and ext_cr_detail.js's stepSession() (j/k session navigation) —
  // rank across the WHOLE board regardless of which triage tab (if any) is selected on
  // screen; they are not "rendering the active tab", so tying them to that tab's show-all
  // toggle would make their ranking/position silently balloon (or jump) whenever the user
  // happened to have show-all on for an unrelated tab. Only callers that actually render the
  // board GRID for the current tab — renderBoard(), and the 't' keyboard handler mirroring
  // what's on screen — pass this explicitly (both read uiState.get('showAll', false)
  // themselves). Passing no 4th argument (or a falsy one) reproduces the exact pre-existing
  // capped behaviour.
  function boardTiles(sessions, now, filterKey, showAll) {
    var individual = sessions
      // Exclude only agents that a group tile will actually represent (agent:true
      // WITH a non-empty `group` — a real `claude --bg` agent whose session isn't
      // sdk-cli-sourced gets group:"" from providers/claude.py's _agent_group(),
      // since that helper only buckets sdk-cli sessions). The bug this predicate
      // fixes: a naive `!s.agent` here would drop every agent session from
      // `individual`, and agentGroups() below independently skips anything with
      // no `group` key (`if (!s.agent || !s.group) return;`) — so a plain `!s.agent`
      // filter would strand agent:true/group:"" sessions in neither path, vanishing
      // from the board entirely (live-verified once: 950 sessions, 1 working, 0
      // tiles). Chosen fix here is "include individually when non-idle": this
      // exact `!(s.agent && s.group)` predicate keeps an ungrouped agent session
      // in `individual` (only agent+group together are excluded), so it gets
      // ranked and tiled exactly like any other session — smaller diff than
      // building a second "(no group)" bucket path through agentGroups().
      .filter(function (s) { return !isGroupedAgent(s); })
      .map(function (s) { return { kind: 'session', session: s, state: sessionState(s, now) }; })
      .sort(function (a, b) {
        // OWNER RULING (supersedes doc 02's "pinned group on top, unpinned below"):
        // order by ATTENTION, then purely by RECENT ACTIVITY. Pinned is no longer a
        // sort key on the board — it stays a marker (the pin glyph and the blue
        // --state-pinned accent) and a triage filter, but it no longer hoists a
        // session above more recent work.
        //
        // Why it changed: pinned outranked recency at EVERY rank, and since almost
        // every session derives to 'idle' most of the time, the tiebreak that
        // actually decided the board was `pinned` — four pinned sessions aged 22h /
        // 3d / 7d / 8d sat above a session touched 8 MINUTES ago. The board reads as
        // "what happened most recently", so an unlabelled hoist above it reads as a
        // sorting bug rather than a feature. The rail keeps its pinned section
        // because that one is CAPTIONED ("Pinned — N · newest first"), so it explains
        // itself; this hoist never did.
        return (RANK[a.state] - RANK[b.state]) ||                                   // claim on attention first
               (b.session.mtime - a.session.mtime);                                 // then recency, full stop
      });
    var groups = agentGroups(sessions, now);
    var all = individual.concat(groups);
    var matched = filterKey ? all.filter(function (t) { return tileMatches(t, filterKey, now); }) : all;
    // HARD CAP — applied AFTER the filter, not before — UNLESS showAll lifts it for this call
    // (see the comment on this function's signature for exactly which callers may do that).
    var tiles = showAll ? matched.slice() : matched.slice(0, boardTileCap());
    tiles.total = filterKey ? matched.length : sessions.length;   // unaffected by showAll — always the true pre-cap count
    if (tiles.length && tiles[0].kind === 'session' && tiles[0].state === 'awaiting') {
      tiles[0].hero = true;   // single highest-ranked awaiting tile spans 2 columns
    }
    return tiles;
  }

  // Triage-strip counts. NOTE: these read the raw fields directly rather
  // than the single derived `state` above, because the four counts are not
  // mutually exclusive the way a per-tile state is — a session can be both
  // "working" and "flagged" at once, and the strip's copy ("Flagged") never
  // says these subtract from each other. PINNED (owner addition, not in doc
  // 02's three-cell table) counts every pinned session regardless of
  // liveness/state, same as the other three counting across ALL sessions —
  // not just what the 8-tile board happens to show.
  function triageCounts(sessions, now) {
    var awaiting = 0, working = 0, flagged = 0, pinned = 0;
    sessions.forEach(function (s) {
      var live = (now - (s.mtime || 0)) < LIVE_WINDOW;
      if (s.waiting) awaiting++;
      else if (isWorking(s, live)) working++;
      if (s.open_flags) flagged++;
      if (s.pinned) pinned++;
    });
    return { awaiting: awaiting, working: working, flagged: flagged, pinned: pinned };
  }

  // NOTE: the list-endpoint shape carries one mtime per session (its latest
  // activity), not a per-minute event log, so a true events/min histogram
  // isn't derivable from this data. Approximation taken: bucket every
  // session's mtime into 18 bins across the last hour (200s/bin) and count
  // sessions landing in each bin — "activity" reads as "how many sessions
  // touched in this window", the closest honest proxy available without a
  // REQUIRED ADDITION to the list endpoint.
  function activityHistogram(sessions, now) {
    var BINS = 18, SPAN = 3600, bins = new Array(BINS).fill(0);
    sessions.forEach(function (s) {
      var age = now - (s.mtime || 0);
      if (age < 0 || age >= SPAN) return;
      var idx = BINS - 1 - Math.floor(age / (SPAN / BINS));
      if (idx >= 0 && idx < BINS) bins[idx]++;
    });
    var peak = bins.reduce(function (m, v) { return Math.max(m, v); }, 0);
    return { bins: bins, peak: peak };
  }

  function ago(seconds) {
    seconds = Math.max(0, Math.floor(seconds));
    if (seconds < 60) return 'just now';
    var m = Math.floor(seconds / 60);
    if (m < 60) return m + 'm';
    var h = Math.floor(m / 60);
    if (h < 24) return h + 'h';
    return Math.floor(h / 24) + 'd';
  }

  // "tool" (as in "age · tool" / "project · tool") isn't a field the list
  // dict carries; the nearest available signal is `source`. This used to
  // maintain its own 4-entry SOURCE_LABEL map — a second, incomplete copy of
  // app.js's real one (SRC/srcLabel, app.js:818-819, all 7 known source ids:
  // '', 'cli', 'claude-desktop', 'sdk-cli', 'claude-vscode', 'auggie',
  // 'augment-vscode', 'augment-cursor') — so claude-desktop/sdk-cli/
  // claude-vscode sessions rendered their raw internal id on their tile.
  // `srcText` IS reachable here: page.py concatenates every web/*.js file
  // into ONE <script> tag, app.js first (page.py: read("app.js") +
  // read_ext(".js")), so its top-level `const srcText` sits in the same
  // script-level scope this IIFE closes over — verified by reading page.py.
  //
  // FIX (raw HTML leaking into the rail/tiles): this used to call srcLabel()
  // — app.js's HTML-bearing map (`ico(name)+" "+text`) — and strip the icon
  // off with a `^\S+\s*` regex. That only removes the icon tag's FIRST
  // whitespace-free token (`<svg`/`<span`), so the tag's OWN attributes
  // rendered as literal text (e.g. "class="ico ico-glyph" aria-hidden=...").
  // Fixed at the shared seam instead of patching the regex: app.js now
  // exports `srcText`, a plain-TEXT map with no markup at all, so there is
  // nothing to strip.
  //
  // Round-5 drift (decision 4b): 5a's own board tiles render this label as an
  // all-lowercase, no-parens literal ("2m · claude cli"), never the Title-
  // Case + icon-glyph form app.js's SRC map uses for the classic dashboard —
  // grep-verified against the prototype HTML itself (30 hits for "claude
  // cli", 4 for "auggie cli", 6 for "augment vs code", 6 for "augment
  // cursor", all lowercase, all inline text, never CSS text-transform). Kept
  // as a TRANSFORM applied over the real map's output, not a second
  // hand-written table: lowercase srcText's word, drop parens, then two small
  // CONTENT-driven (never source-id-keyed) fixups — a bare vendor-less word
  // gets a "claude " prefix (every Claude-family SRC_TEXT label omits the
  // vendor, since SRC_TEXT is this app's own map and Claude is its default/
  // implied vendor; Auggie/Augment already spell theirs), and the one vendor
  // word with no surface of its own ("auggie") gets " cli" appended. ''
  // falls back to the 'cli' entry (srcText('') itself resolves to '' —
  // SRC_TEXT has no '' key, only 'cli').
  function toolLabel(source) {
    if (typeof srcText !== 'function') return source || 'unknown';
    var label = srcText(source || 'cli').toLowerCase().replace(/[()]/g, '');
    if (!label) return source || 'unknown';
    if (label.indexOf('aug') !== 0) label = 'claude ' + label;
    else if (label === 'auggie') label += ' cli';
    return label;
  }

  // The ONE shortening rule for a raw model id (e.g. "claude-opus-4-8" ->
  // "opus 4.8", "claude-opus-5" -> "opus 5", "claude-sonnet-4-5-20250929" ->
  // "sonnet 4.5" -- the trailing 8-digit date stamp some historical ids carry
  // is dropped, never shown). Used by every call site that renders a model
  // (tiles/rail rows here, detail header/agents panel in ext_cr_detail.js via
  // window.CR.board.modelShort below) so there is exactly one mapping, per the
  // owner's standing "never fork an implementation" policy. An id with no
  // recognised family (sonnet/opus/haiku) passes through UNCHANGED -- an
  // unfamiliar future model id must stay visible, never get blanked. Falsy
  // input -> '' (the caller's job to render nothing for that).
  function modelShort(m) {
    if (!m) return '';
    var fam = /sonnet|opus|haiku/i.exec(m);
    if (!fam) return m;
    var rest = m.slice(fam.index + fam[0].length);
    var ver = [];
    var re = /^-(\d{1,2})(?=-|$)/;
    var mm;
    while ((mm = re.exec(rest))) { ver.push(mm[1]); rest = rest.slice(mm[0].length); }
    return fam[0].toLowerCase() + (ver.length ? ' ' + ver.join('.') : '');
  }

  // Decisions 1 & 3: the meaningful TAIL of a long cwd path -- last two path
  // segments, "…/" -prefixed when more was cut -- rather than the head. A
  // repo's basename alone (`project`) can't tell two worktrees of the same
  // repo apart (see providers/claude.py's own worktree bucketing, which keys
  // off the full cwd for exactly this reason), but the full absolute path is
  // usually too long for a compact rail row or tile title. The full path
  // always still rides along in the row's/tile's own `title` tooltip.
  function shortDir(cwd) {
    if (!cwd) return '';
    var parts = String(cwd).replace(/\/+$/, '').split('/').filter(Boolean);
    if (!parts.length) return '';
    var tail = parts.slice(-2).join('/');
    return (parts.length > 2 ? '…/' : '') + tail;
  }

  function initials(s) {
    var t = (s.title || s.project || s.id || '?').trim();
    var parts = t.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
    return t.slice(0, 2).toUpperCase();
  }

  // For a value that ends up inside MARKUP (an innerHTML/`html:` attr). Currently
  // unreferenced: DEFECT 5 removed this file's only call site, which was escaping a
  // value bound for a TEXT node (h() -> document.createTextNode), where escaping is
  // always wrong. Kept, not deleted, so the next markup-bound interpolation has the
  // right helper to hand rather than reaching for a raw template string.
  function esc(s) {
    if (window.UI && typeof window.UI.esc === 'function') return window.UI.esc(s);
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // ----------------------------------------------------------------------
  // Module state (per-mount closure)
  // ----------------------------------------------------------------------

  function createBoard() {
    var root, ctx;
    var els = {};
    // 'auto' | 'open' | 'collapsed'. 'auto' (the default) defers to the
    // view/breakpoint rules in applyRailMode(); 'open'/'collapsed' are an
    // EXPLICIT user toggle and beat those rules. Before this tri-state the
    // mode was only 'open'|'collapsed' and applyRailMode() OR-ed the forced
    // conditions on top, so a click in the detail view (or on the board at
    // 1024-1279px) was written to localStorage and then silently discarded --
    // a visible button, correctly labelled, that did nothing.
    // NOTE the key is 'tracker.rail.mode', not the older 'tracker.rail'. The old
    // key's vocabulary was 'open'|'collapsed' with 'open' as the literal default,
    // so a stored 'open' was indistinguishable from 'never chose' -- and the dead
    // toggle wrote one on every frustrated click. Reading those values as an
    // EXPLICIT 'open' here would hand existing users a 300px rail in the detail
    // view they never asked for. A new key starts everyone at 'auto', which is
    // byte-for-byte the old default behaviour. The stale key is left alone.
    var railMode = (localStorage.getItem('tracker.rail.mode') || 'auto');
    var railOverlayOpen = false;      // < 1024px only: the rail as a slide-in overlay drawer
    // CROSS-VIEW STATE (the user's ruling: "any activity on each view must be shared across
    // the entire app end to end"). activeFilter/searchQuery/railLiveOnly used to be private to
    // this module; they now mirror window.uiState's 'filter'/'query'/'liveOnly' fields — the
    // SAME fields classic (app.js) reads/writes, not a parallel set (classic's own `liveOnly`
    // and this file's old `railLiveOnly` used to be two variables for one concept; now one).
    // Read the initial value from uiState here (this module-init code runs once, after app.js
    // has already parsed localStorage into uiState — page.py concatenates app.js first). Every
    // write from here on goes THROUGH uiState.set() (setFilter/toggleRailLiveOnly/the search
    // input's oninput, below); the uiState.subscribe() call in mount() keeps these thin local
    // mirrors in sync with a change made in the OTHER view or another browser tab. They stay
    // plain vars, so existing readers stay in sync through the shared subscriber.
    var activeFilter = uiState.get('filter', null);   // 'awaiting' | 'working' | 'flagged' | 'pinned' | null
    var searchQuery = uiState.get('query', '') || '';
    var railLiveOnly = !!uiState.get('liveOnly', false);
    var focusedTileId = null;         // preserved across update() re-renders
    var selectedSessionId = null;     // fallback only -- see selectedId() below
    // GAP CLOSE ("shared information across all the views ... any selection in
    // this current view lands to the other view"): the control room kept its own
    // `selectedSessionId` cache, initialised to null and written ONLY by its own
    // openSession()/'session:selected' path. Classic's pick() (app.js) never
    // touched it, so a session selected in the classic dashboard highlighted
    // NOTHING here after switching views, and on a fresh load the rail showed no
    // selection at all even though localStorage already remembered one.
    //
    // Both views already WRITE one place: classic's pick() sets `cur` AND
    // localStorage 'sid', and this file's openSession() routes through
    // ctx.go('detail', id), which calls that same pick() (ext_cr_boot.js). So the
    // shared store existed the whole time -- the rail just wasn't reading it.
    // This reads it, newest-writer-wins, instead of keeping a second copy that
    // goes stale the moment the other view changes the selection.
    // The `selectedSessionId` fallback survives for the case where app.js's
    // globals aren't present (an isolated harness), so this never renders
    // selection-blind under test.
    var RAIL_LIMIT_STEP = 25;
    var railLimit = RAIL_LIMIT_STEP;
    function selectedId() {
      if (typeof cur !== 'undefined' && cur) return cur;
      try { var v = localStorage.getItem('sid'); if (v) return v; } catch (e) {}
      return selectedSessionId || '';
    }
    var lastState = { sessions: [], now: Math.floor(Date.now() / 1000) };

    // GAP CLOSE (rail parity, requirement: "session markers/pinned and other pieces of
    // information must be same in both the UIs"): classic's `.sitem.hasagents` (app.css)
    // puts an amber border on a PARENT row that spawned agent children — computed there
    // from `kids[s.id]`, itself keyed by each agent session's own `parentId` (app.js,
    // `_pick_parent` in providers/claude.py). The rail groups every agent session under a
    // collapsible "Agents · <label>" bucket (renderSessionRows' agentBuckets, keyed by
    // `s.group` — the repo/sandbox, NOT any one parent) rather than nesting them inline, so
    // there is no per-row "these are MY kids" list to reuse directly. But the underlying
    // FACT — did session X specifically originate one or more agent sessions — is still
    // exactly `s.agent && s.parentId` on the full session list, same field classic reads;
    // that fact is independent of how/where the children are displayed. Recomputed once per
    // render (renderRail/renderSessionsView, the only two entry points that see the full
    // unfiltered `state.sessions`) into this plain-object id set, then read by railRow()
    // below — a module-level var, same pattern as `selectedSessionId` just above, rather
    // than threading a new parameter through every railRow() call site.
    var railAgentParentIds = {};
    // GAP CLOSE ("the sessions view ... the data in the default/dashboard view is
    // much richer"): this used to record a bare `true` per parent, which was
    // enough to draw a border but not to say HOW MANY agents a session spawned.
    // Classic's sidebar row carries that count inline (app.js sessionRow's
    // `kidchip`: "3 live / 5 agents"), and it was the one field of classic's row
    // the rail had no equivalent for. Now counts total and live per parent; the
    // map stays truthy per parent, so `hasAgentChildren` below is unaffected.
    // Both callers (the rail and the Sessions destination) pass `now`, which is
    // already in scope at each -- the live share is a live-window comparison,
    // the same LIVE_WINDOW every other liveness check in this file uses.
    function computeAgentParentIds(sessions, now) {
      var ids = {};
      (sessions || []).forEach(function (s) {
        if (!s.agent || !s.parentId) return;
        var e = ids[s.parentId] || (ids[s.parentId] = { n: 0, live: 0 });
        e.n++;
        if ((now - (s.mtime || 0)) < LIVE_WINDOW) e.live++;
      });
      return ids;
    }

    // -- Cross-view UI-state helpers (uiState 'groupsOpen' / 'scroll') -------

    // Which agent-group bucket (by `group` key) the RAIL renders expanded. uiState's
    // 'groupsOpen' is a shared ARRAY — classic can have several sidebar groups open at once,
    // keyed by the exact same `s.group` string (app.js renderSide()'s `buckets[s.group]`, same
    // key space this file's own agentBuckets[s.group] uses). The rail only ever shows ONE
    // bucket expanded at a time, so it reads membership in that shared array rather than owning
    // a second, incompatible single-value notion of "open" — toggling only adds/removes THIS
    // group's own id (see the 'rail:expandAgents' handler in mount()), so collapsing it here can
    // never silently close a group the OTHER view opened.
    function isRailGroupOpen(g) {
      var arr = uiState.get('groupsOpen', []);
      return Array.isArray(arr) && arr.indexOf(g) !== -1;
    }
    // Scroll position, per pane, mirrored into uiState's 'scroll' field (keyed by pane name) —
    // same pattern as app.js's _sidebarScroll()/_saveSidebarScroll() for its one 'slist' pane,
    // generalised to this file's three scrolling panes ('board'/'rail'/'sessions'). Prefer the
    // live DOM value (already correct for a same-render poll) and fall back to what was last
    // persisted (covers a view switch, or this view being hidden/reshown, or a page reload).
    // DEFECT 4 (falsy-zero scroll lock): this used to read
    // `if (liveEl && liveEl.scrollTop) return liveEl.scrollTop;` — a GENUINE
    // scrollTop of 0 is falsy, so scrolling a pane back to the top fell through
    // to the stored value and 0 could never be persisted: the pane snapped back
    // to its last non-zero offset on the very next 2s poll, forever (measured:
    // scroll to 500 -> 500, scroll to 0 -> still 500, poll after poll). All
    // three panes ('rail', 'sessions', 'board') go through this one helper.
    // The real question is "is this pane RENDERED right now", not "is its offset
    // truthy" — a display:none pane (the rail while the Sessions destination is
    // showing; a hidden view slot) reports scrollTop 0 for a reason that has
    // nothing to do with where the user left it, and clobbering the stored value
    // with that 0 is the case the old truthiness test was accidentally covering.
    // `clientHeight > 0` is that test: zero for a display:none element, non-zero
    // for any laid-out scroll container. The stored fallback is likewise read
    // with an explicit type check rather than `st[pane] || 0`, for the same
    // "0 is a real value" reason.
    // app.js's `_sidebarScroll()` (app.js:992) is the CLASSIC-side counterpart of
    // this helper and carries the identical defect shape; it is fixed there, not
    // duplicated here (app.js is not this file's to edit).
    function paneScroll(pane, liveEl) {
      if (liveEl && liveEl.clientHeight > 0 && typeof liveEl.scrollTop === 'number') return liveEl.scrollTop;
      var st = uiState.get('scroll', {}) || {};
      var v = st[pane];
      return (typeof v === 'number' && isFinite(v)) ? v : 0;
    }
    function savePaneScroll(pane, v) {
      var st = uiState.get('scroll', {}) || {};
      if (st[pane] === v) return;   // uiState.set() would no-op anyway; skip the object rebuild
      var next = {};
      Object.keys(st).forEach(function (k) { next[k] = st[k]; });
      next[pane] = v;
      uiState.set('scroll', next);
    }
    // STRUCTURAL FIX: the rail + top bar are now mounted once (see buildShell()
    // below) and persist across every view; only the content region swaps. These
    // two track WHICH view is currently showing, fed by boot.js's own
    // 'view:changed' bus event (mount()'s ctx.on below) — never re-derived from
    // DOM visibility, since after this fix the DOM visibility of the persistent
    // rail/topbar no longer changes at all.
    var currentView = 'board';        // 'board' | 'sessions' | 'insights' | 'plans' | 'detail' — drives the rail's
                                       // forced 56px orb mode in detail (doc 03 decision 1)
    var lastTopLevelView = 'board';   // 'board' | 'sessions' | 'insights' | 'plans' — which destination pill stays
                                       // active while drilled into 'detail' (requirement 4)

    // -- Sessions destination: pagination + cross-stack search state --------
    // cr.sessionsPageSize — JSON-encoded int, same convention as the other
    // per-browser view prefs. 10/25/50 only; anything else falls back to 25.
    function readSessionsPageSize() {
      var raw = null;
      try { raw = JSON.parse(localStorage.getItem('cr.sessionsPageSize')); } catch (e) { raw = null; }
      return (raw === 10 || raw === 25 || raw === 50) ? raw : 25;
    }
    var sessionsPageSize = readSessionsPageSize();
    var sessionsPage = 0;              // 0-indexed; reset on a fresh Sessions-tab landing,
                                        // a page-size change, or a new committed search query —
                                        // never merely by a poll re-render (see update()).
    // One server search feeds the header and the Sessions result list; the rail is not filtered.
    var topSearchOpen = false, topSearchActive = -1, topSearchActions = [];
    var sessionsSearchQuery = '';      // '' -> browsing; non-empty -> the last COMMITTED query
    var sessionsSearchResults = null;  // null (nothing resolved yet for this query) | Array of
                                        // /api/search hits, server-ranked, used AS-IS (never re-sorted)
    var sessionsSearchLoading = false;
    var sessionsSearchTruncated = false;
    var removedStack = [];   // ids this page removed, newest LAST (pop() = newest); page-lifetime only
    var sessionsSearchSeq = 0;         // request-sequence guard: a slow response for an older
                                        // query can never overwrite a newer one's results
    var sessionsSearchDebounce = null;

    // -- Infinite board/Sessions paging (server-owned first screen + step) ---
    // The /api/list poll is capped at 200 rows; anything older is fetched from
    // /api/list/page in recency order and kept in this page-lifetime map. The
    // map is the ONE dedupe point: a row already seen (polled or fetched) is
    // never appended twice, even as new polls reshuffle the 200-row window.
    var boardShown = 0;              // 0 = first screen only (BOARD_INITIAL)
    var boardExtra = [];             // fetched rows, recency order
    var boardExtraIds = {};          // page-lifetime dedupe map
    var boardExtraNext = null;       // server offset for the next page, null = none
    var boardExtraStarted = false;   // true once we've asked /api/list/page
    var boardExtraLoading = false;
    var boardTotal = null;           // server's true total, once a page returns
    var boardExhausted = false;      // no more rows to reveal or fetch
    var sessionsExhausted = false;   // Sessions-specific end of the feed
    var boardLastPolled = -1;        // last /api/list row count, to reset the feed
    var boardObserver = null;
    var sessionsObserver = null;

    // -- small DOM helpers ------------------------------------------------

    // Model marker chip: the server's display label (registry.py model_label -- server owns
    // the label, so no JS re-derivation), raw id in the tooltip; null when unknown.
    // Built on the shared UI.chip primitive (tone=model); the cr-model-chip class
    // stays as the layout hook both views already style.
    function modelChip(s) {
      if (!s || !s.model_label) return null;
      if (window.UI && typeof window.UI.chip === 'function') {
        return window.UI.chip(s.model_label, {
          kind: 'badge', tone: 'model', class: 'cr-model-chip', title: s.model || null
        });
      }
      return h('span', { class: 'cr-model-chip', title: s.model || null }, [s.model_label]);
    }

    function wrapChip(s) {
      return window.wrapperChipEl ? window.wrapperChipEl(s && s.wrapper) : null;
    }

    // Shared DOM builder. UI.h is the one primitive; the local fallback keeps
    // isolated harnesses (which load this file without ui.js) working.
    function h(tag, attrs, children) {
      if (window.UI && typeof window.UI.h === 'function') return window.UI.h(tag, attrs, children);
      var el = document.createElement(tag);
      attrs = attrs || {};
      Object.keys(attrs).forEach(function (k) {
        if (k === 'class') el.className = attrs[k];
        else if (k === 'html') el.innerHTML = attrs[k];
        else if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), attrs[k]);
        else if (attrs[k] !== null && attrs[k] !== undefined) el.setAttribute(k, attrs[k]);
      });
      (children || []).forEach(function (c) {
        if (c == null) return;
        el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
      });
      return el;
    }

    // Shared status dot. UI.dot owns the state colour and the one ui-pulse
    // animation; the cr-* class stays as the layout/state hook the board CSS
    // and the existing selectors use.
    function dotEl(state, cls, pulse) {
      if (window.UI && typeof window.UI.dot === 'function') {
        return window.UI.dot(state, { class: cls, pulse: !!pulse });
      }
      return h('span', {
        class: ('ui-dot ' + (cls || '')).replace(/\s+$/, ''),
        'data-state': state || 'idle',
        'data-pulse': pulse ? 'true' : 'false'
      });
    }

    function icon(name, fallbackPath) {
      if (window.UI && typeof window.UI.icon === 'function') {
        var shared = window.UI.icon(name);
        if (shared) return shared;
      }
      if (ctx && typeof ctx.icon === 'function') {
        var svg = ctx.icon(name);
        if (svg) {
          var wrap = document.createElement('span');
          wrap.innerHTML = svg;
          return wrap.firstElementChild || wrap;
        }
      }
      // Minimal inline fallback so the shell still renders if ctx.icon is
      // missing a glyph — not a substitute for the real glyph set.
      var svgEl = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svgEl.setAttribute('viewBox', '0 0 24 24');
      svgEl.setAttribute('fill', 'none');
      svgEl.setAttribute('stroke', 'currentColor');
      svgEl.setAttribute('stroke-width', '2');
      svgEl.innerHTML = fallbackPath || '<circle cx="12" cy="12" r="8"/>';
      return svgEl;
    }

    // The rail's brand mark is the PRODUCT logo -- the #brandMark symbol defined
    // once in index.html and shared with the classic dashboard. It used to be
    // icon('spark'), which drew a generic outlined sparkle: a stand-in, not the
    // logo. Colours come from tokens on .cr-rail-brand, so it tints per theme.
    function brandMark() {
      var wrap = document.createElement('span');
      wrap.innerHTML = '<svg viewBox="0 0 32 32" aria-hidden="true" focusable="false">'
        + '<use href="#brandMark"/></svg>';
      return wrap.firstElementChild;
    }

    function glyph(name, cls, label) {
      return h('span', { class: 'tn-emo' + (cls ? ' ' + cls : ''), 'aria-hidden': 'true', title: label || null },
        [icon(name)]);
    }

    // -- shell (built once) ------------------------------------------------

    // STRUCTURAL FIX (the app-shell-disappears-in-detail bug): previously this
    // function built the rail AND the top bar AND the triage+board grid all as
    // children of `root`, and `root` itself was the element boot.js's showView()
    // hid/showed per view — so navigating into a session hid the rail and top
    // bar along with the board. Now `root` is the PERSISTENT shell (never
    // hidden); the rail (els.rail) and top bar (els.topbar) are built once here
    // and never touched by view switching. Only the three children of
    // els.content — els.viewBoard / els.viewSessions / els.viewDetail — toggle
    // `hidden`, exactly like the old top-level #cr-view-board/#cr-view-detail
    // slots did (same `.cr-view`/[hidden] CSS contract from ext_cr_boot.css,
    // just one level deeper in the DOM).
    function buildShell() {
      // BUG FIX (theme shadowing): this used to also add `tracker-next` here
      // ("defensively", per this file's old header comment) — but `root` (the
      // `#cr-shell` element boot.js hands in) is always a DESCENDANT of
      // #nextRoot, which already carries `tracker-next` (dark mode is
      // :root[data-theme="dark"] since S7). ext_cr.css's `.tracker-next { ... }`
      // rule is unconditional: any element that ALSO carries the bare class
      // re-declares every light-theme custom property directly on itself,
      // shadowing the dark values it would otherwise inherit from #nextRoot —
      // regardless of that element's own ancestry. That is exactly what made
      // `#cr-shell` (and everything under it: rail, top bar, board) render
      // light while `#nextRoot` correctly resolved dark. `.tracker-next .cr-app`
      // below (a descendant selector, not `.tracker-next.cr-app` — see
      // ext_cr_board.css) still matches this element via its #nextRoot
      // ancestor, so `cr-app` alone is enough for this file's own selectors.
      root.classList.add('cr-app');
      root.innerHTML = '';

      els.rail = h('aside', { class: 'cr-rail', role: 'complementary', 'aria-label': 'All sessions' });
      els.main = h('div', { class: 'cr-main' });
      els.topbar = h('header', { class: 'cr-topbar' });

      // The swappable content region + its three slots. Board and Sessions are
      // built inline here (both reuse this module's own rail-ordering/rendering
      // code — see renderSessionRows below); Detail is left an EMPTY slot for
      // CR.detail.mount() to fill, exactly as boot.js used to hand it the whole
      // top-level #cr-view-detail before this fix.
      els.content = h('div', { class: 'cr-content' });
      els.viewBoard = h('div', { class: 'cr-view cr-view--board', id: 'cr-view-board' });
      els.viewSessions = h('div', { class: 'cr-view cr-sessions-view', id: 'cr-view-sessions' });
      els.viewDetail = h('div', { class: 'cr-view', id: 'cr-view-detail' });
      els.viewInsights = h('div', { class: 'cr-view', id: 'cr-view-insights' });
      // Setup and Help is the fifth view (route/view id stays `help`).
      els.viewHelp = h('div', { class: 'cr-view', id: 'cr-view-help' });
      els.viewPlans = h('div', { class: 'cr-view', id: 'cr-view-plans' });
      els.viewInsights.hidden = true;
      els.viewHelp.hidden = true;
      els.viewPlans.hidden = true;
      els.viewSessions.hidden = true;
      els.viewDetail.hidden = true;

      els.triage = h('div', { class: 'cr-triage' });
      els.boardScroll = h('div', { class: 'cr-board-scroll' });
      els.board = h('div', { class: 'cr-board', role: 'list', 'aria-label': 'Sessions needing attention' });
      els.capfooter = h('div', { class: 'cr-capfooter' });
      // Infinite-scroll sentinel: observed against els.boardScroll. It is a
      // permanent sibling of the grid (renderBoard only clears the grid), so
      // the observer survives poll re-renders.
      els.boardSentinel = h('div', { class: 'cr-board-sentinel', 'aria-hidden': 'true' });
      els.boardScroll.appendChild(els.board);
      els.boardScroll.appendChild(els.boardSentinel);
      els.boardScroll.appendChild(els.capfooter);
      els.viewBoard.appendChild(els.triage);
      els.viewBoard.appendChild(els.boardScroll);

      // NOTE: 02-shell-and-board.md never defines what the "Sessions" top-bar
      // destination shows — the doc's only uses of the word "Sessions" are the
      // rail's own "Sessions — N · newest first" group header and the generic
      // "session" prose, never a screen spec. Per the owner's instruction, this
      // is NOT a new design: it is the minimal honest version — the same
      // session list the rail shows, reusing the rail's OWN ordering/grouping
      // (railOrder/agentGroups, via renderSessionRows below) rather than a
      // second implementation.
      els.sessionsHeader = h('div', { class: 'cr-sessions-header' }, ['All sessions']);

      els.sessionsList = h('div', { class: 'cr-sessions-list' });
      // Appended to the list by renderSessionsView after each render; observed
      // against the list itself (the scroll container) to pull older pages.
      els.sessionsSentinel = h('div', { class: 'cr-sessions-sentinel', 'aria-hidden': 'true' });

      // Pagination (requirement 4): a page-size selector (10/25/50, persisted)
      // plus next/previous — shared between the browse list and search results
      // (requirement 5's "paginate search results the same way").
      els.sessionsPageLabel = h('span', { class: 'cr-sessions-pager-label' }, ['']);
      els.sessionsPageSizeSelect = h('select', {
        class: 'cr-sessions-pagesize', 'aria-label': 'Sessions per page',
        onchange: function (e) { setSessionsPageSize(parseInt(e.target.value, 10)); }
      }, [10, 25, 50].map(function (n) { return h('option', { value: String(n) }, [n + ' / page']); }));
      els.sessionsPrev = h('button', {
        type: 'button', class: 'cr-sessions-pager-btn',
        onclick: function () { changeSessionsPage(-1); }
      }, ['‹ Prev']);
      els.sessionsNext = h('button', {
        type: 'button', class: 'cr-sessions-pager-btn',
        onclick: function () { changeSessionsPage(1); }
      }, ['Next ›']);
      els.sessionsPager = h('div', { class: 'cr-sessions-pager' },
        [els.sessionsPageLabel, els.sessionsPageSizeSelect, els.sessionsPrev, els.sessionsNext]);

      els.viewSessions.appendChild(els.sessionsHeader);
      els.viewSessions.appendChild(els.sessionsList);
      els.viewSessions.appendChild(els.sessionsPager);

      els.content.appendChild(els.viewBoard);
      els.content.appendChild(els.viewSessions);
      els.content.appendChild(els.viewDetail);
      els.content.appendChild(els.viewInsights);
      els.content.appendChild(els.viewHelp);
      els.content.appendChild(els.viewPlans);

      els.main.appendChild(els.topbar);
      els.main.appendChild(els.content);

      root.appendChild(els.rail);
      root.appendChild(els.main);
      if (typeof window.updateSetupHealth === 'function') window.updateSetupHealth();

      // < 1024px only (see the media query in the CSS): a scrim behind the
      // overlay-open rail, in front of the board. Created once; visibility
      // is a class toggle, kept in lockstep with cr-rail--overlay-open.
      els.railScrim = h('div', { class: 'cr-rail-scrim', onclick: closeRailOverlay });
      root.appendChild(els.railScrim);

      buildRailShell();
      buildTopBar();
      buildTriageShell();
      applyRailMode();
      bindUndoKey();
      bindSearchKey();
      bindKeyboard();
      bindResize();
    }

    // -- rail ---------------------------------------------------------------

    function buildRailShell() {
      els.rail.innerHTML = '';

      var header = h('div', { class: 'cr-rail-header' }, [
        h('span', { class: 'cr-rail-brand', title: 'AI Session Tracker' }, [brandMark()]),
        h('div', { class: 'cr-rail-title-group' }, [
          h('span', { class: 'cr-rail-label' }, ['All sessions']),
        ]),
        // GAP CLOSE (rail parity): a real <button> now (was a bare <span>) so
        // it can toggle railLiveOnly, mirroring classic's clickable "N live"
        // pill (app.js `livecount`) — title/aria-label are set live in
        // renderRail() since the label depends on the current toggle state.
        (els.railCount = h('button', { class: 'cr-rail-count', type: 'button', onclick: toggleRailLiveOnly }, ['0'])),
        (els.railChevron = h('button', {
          class: 'cr-rail-chevron', type: 'button',
          title: 'Collapse session rail', 'aria-label': 'Collapse session rail',
          onclick: toggleRail
        }, [icon('chevron', '<path d="M15 6l-6 6 6 6"/>')])),
      ]);
      els.rail.appendChild(header);

      // The collapsed rail hides its live-only control, so expose a clearable
      // indicator when that filter is active. Search does not filter this rail.
      els.railFilterChip = h('button', {
        class: 'cr-rail-filterchip', type: 'button', onclick: clearRailFilters
      }, ['']);
      els.rail.appendChild(els.railFilterChip);

      // Decision 2: the rail's group-by control. Persists via cr.railGroupBy
      // (railGroupMode()/persistRailGroupMode() above); renderSessionRows()
      // reads the persisted mode fresh on every render, so this select is the
      // only piece of UI needed — no extra state threaded through here.
      els.railGroupWrap = h('div', { class: 'cr-rail-groupby' }, [
        h('label', { for: 'cr-rail-groupby-select', class: 'cr-rail-groupby-label' }, ['Group by']),
        (els.railGroupSelect = h('select', {
          id: 'cr-rail-groupby-select', class: 'cr-rail-groupby-select', 'aria-label': 'Group sessions by',
          onchange: function (e) {
            persistRailGroupMode(e.target.value);
            renderRail(lastState);
            if (currentView === 'sessions') renderSessionsView(lastState);
          }
        }, RAIL_GROUP_MODES.map(function (m) { return h('option', { value: m }, [RAIL_GROUP_LABELS[m]]); }))),
      ]);
      els.railGroupSelect.value = railGroupMode();
      els.rail.appendChild(els.railGroupWrap);

      els.railList = h('div', { class: 'cr-rail-list' });
      els.rail.appendChild(els.railList);

      els.railFooter = h('div', { class: 'cr-rail-footer' }, ['scroll · 0 more']);
      els.rail.appendChild(els.railFooter);
    }

    function toggleRail() {
      // Requirement 2: the rail is unconditionally hidden while the Sessions
      // tab is showing its no-seed browse list — there is nothing to toggle.
      if (currentView === 'sessions') return;
      // Below 1024px the rail isn't in-flow (open vs collapsed doesn't
      // apply — doc 02's breakpoint table has it "hidden; rail becomes an
      // overlay"), so the same toggle drives the overlay drawer instead.
      // Threshold is `< 1024` (not `<= 1024`) so it agrees with the CSS's
      // `max-width: 1023px` rail-overlay tier — 1024px itself belongs to
      // the wider "2 columns, docked/collapsed rail" tier per the doc.
      if (window.innerWidth < 1024) {
        if (railOverlayOpen) closeRailOverlay(); else openRailOverlay();
        return;
      }
      // Flip against what is ACTUALLY on screen, not against the stored mode:
      // under 'auto' the two disagree (detail view and the 1024-1279px tier are
      // collapsed while railMode still reads 'auto'/'open'), and flipping the
      // stored value there produced a no-op first click.
      railMode = els.rail.classList.contains('cr-rail--collapsed') ? 'open' : 'collapsed';
      localStorage.setItem('tracker.rail.mode', railMode);
      applyRailMode();
    }

    function railOverlayLabels() {
      var label = railOverlayOpen ? 'Close session rail' : 'Open session rail';
      [els.railChevron, els.railToggleTop].forEach(function (btn) {
        if (!btn) return;
        btn.setAttribute('title', label);
        btn.setAttribute('aria-label', label);
      });
    }

    function openRailOverlay() {
      railOverlayOpen = true;
      els.rail.classList.add('cr-rail--overlay-open');
      if (els.railScrim) els.railScrim.classList.add('cr-rail-scrim--visible');
      railOverlayLabels();
    }

    // Closes the mobile overlay drawer. Called on: the toggle (chevron / top-bar
    // button), the scrim click, Escape (bindKeyboard), selecting a session
    // (openSession), and a resize back to >= 1024px (bindResize) — safe to call
    // when already closed.
    function closeRailOverlay() {
      railOverlayOpen = false;
      els.rail.classList.remove('cr-rail--overlay-open');
      if (els.railScrim) els.railScrim.classList.remove('cr-rail-scrim--visible');
      railOverlayLabels();
    }

    function applyRailMode() {
      // Doc 03 "The collapsed orb rail" / README decision 1: in the detail view
      // the rail defaults to the collapsed 56px orb rail (under 'auto' mode);
      // explicit toggles override it, regardless of the board's own
      // open/collapsed preference or breakpoint. `.cr-rail--detail` (56px, see
      // ext_cr_board.css) wins over `.cr-rail--collapsed` (48px, doc 02's rail
      // table — the board's own collapse-toggle width, left as-is) where both.
      var isDetail = (currentView === 'detail');
      // Requirement 2: no last-opened/active session -> the Sessions tab shows
      // the browse list and the rail is hidden outright (not merely collapsed
      // to the 48/56px orb strip — genuinely not present). This is the ONLY
      // view where the rail disappears; board and detail always show it.
      var hideRail = (currentView === 'sessions');
      els.rail.classList.toggle('cr-rail--hidden', hideRail);
      if (els.railToggleTop) els.railToggleTop.hidden = hideRail;
      // Lower bound is `>= 1024` (not `>= 1025`) so this in-flow "collapsed
      // icon rail" tier (1024-1279, doc 02's breakpoint table) sits directly
      // against the `< 1024` rail-overlay tier above with no gap and no
      // overlap — 1024px itself is docked/collapsed, not overlay, per the
      // doc's own table (a prior "BLOCKER 4" pass had shifted this to
      // `>= 1025` to match the CSS's now-superseded `<=1024` overlay
      // boundary; the owner's docs-win ruling supersedes that).
      // The detail view and the 1024-1279px tier collapse the rail BY DEFAULT,
      // but an explicit toggle overrides them -- otherwise the control is dead.
      var autoCollapsed = isDetail || (window.innerWidth < 1280 && window.innerWidth >= 1024);
      var collapsed = (railMode === 'auto') ? autoCollapsed : (railMode === 'collapsed');
      els.rail.classList.toggle('cr-rail--collapsed', collapsed);
      // 56px orb styling is the COLLAPSED detail rail; once the user expands it
      // explicitly the full 300px row rail must win, so --detail comes off too.
      els.rail.classList.toggle('cr-rail--detail', isDetail && collapsed);
      var label = collapsed ? 'Expand session rail' : 'Collapse session rail';
      els.railChevron.setAttribute('title', label);
      els.railChevron.setAttribute('aria-label', label);
      if (els.railToggleTop) {
        els.railToggleTop.setAttribute('title', label);
        els.railToggleTop.setAttribute('aria-label', label);
      }
      if (!hideRail) renderRail(lastState);
    }

    function bindResize() {
      window.addEventListener('resize', function () {
        var underlay = window.innerWidth < 1024;
        if (!underlay) closeRailOverlay();   // resizing back to >= 1024px cleans up the overlay + scrim
        applyRailMode();
      });
    }

    // GAP CLOSE (rail parity, owner ruling): this used to `return` on the FIRST
    // truthy of flags/bg/age, so a flagged row silently LOST its age and a row
    // with background agents lost it too -- the classic sidebar (app.js
    // sessionRow) shows the flag badge, the agent chip AND the age together.
    // Doc 02's "one trailing slot" row anatomy is superseded by the owner's
    // "absolute feature parity with the old default view, including the
    // information present in there". Returns the parts joined, never one.
    function railRowMeta(s, now) {
      // Resolved with the icon conversion: the glyphs are ELEMENTS now, so this
      // builds an ARRAY and concat()s -- never .join(), which would stringify a
      // glyph span into "[object HTMLSpanElement]" (the exact trap the icon
      // branch's own merge notes call out).
      // GAP CLOSE ("all the markers in place"): the flag and note counts moved
      // OUT of this meta line and onto the title line as real badges, matching
      // classic's own anatomy (app.js sessionRow puts flagBadge/noteBadge in
      // `.srow1`, and only the bg "N running" chip in `.smeta`). Printing them
      // in both places would double-report the same count on every flagged row.
      var groups = [];
      groups.push([ago(now - (s.mtime || 0))]);
      // classic's own bgchip wording -- `${ico('agent')} ${s.bg} running` -- so
      // the two views describe background agents with the same words, not "3"
      // here and "3 running" there.
      // "make those markers clickable ... such that one can track the agent live":
      // the background-agent chip opens the session that owns those agents, where
      // the agents panel lives.
      // ponytail: opens the session, it does not deep-link to the agents panel --
      // the detail module registers no bus listeners at all (only its own
      // in-view [data-act="focus-agents"] pill), so scrolling straight to that
      // panel from here would mean adding cross-module focus plumbing. Add that
      // if landing on the session top proves to be a nuisance.
      if (s.bg) groups.push([h('button', {
        class: 'cr-rail-badge cr-rail-badge--bg', type: 'button',
        title: s.bg + ' background agent' + (s.bg === 1 ? '' : 's') + ' running now \u2014 Open agent map',
        'aria-label': s.bg + ' background agents running, Open agent map',
        onclick: function (e) { e.stopPropagation(); openMap(ctx, s); },
      }, [glyph('agent', ''), ' ' + s.bg + ' running'])]);
      // background SHELLS running now -- same badge idiom as the agent chip just above
      // (owner ruling: shells must surface "in the similar fashion like the agents").
      // `glyph('keyboard', ...)` is the SAME icon app.js's detail-drawer bgchip already
      // uses for shells, so this doesn't invent a new glyph.
      if (s.shells_running) groups.push([h('button', {
        class: 'cr-rail-badge cr-rail-badge--bg', type: 'button',
        title: s.shells_running + ' background shell' + (s.shells_running === 1 ? '' : 's') + ' running now \u2014 click to open the session',
        'aria-label': s.shells_running + ' background shells running, open the session',
        onclick: function (e) { e.stopPropagation(); openSession(s.id); },
      }, [glyph('keyboard', ''), ' ' + s.shells_running + ' running'])]);
      var out = [];
      groups.forEach(function (g, i) {
        if (i) out.push(' · ');
        out = out.concat(g);
      });
      return out;
    }

    // BUG FIX: todoTicks() (the full tick bar) was only ever called from the board
    // tile builder — rail rows showed no progress at all despite todo_total/todo_done
    // being on every session in the list dict. Rail rows are tight (title, directory,
    // model already ride these three lines), so this is a compact "N/M" rather than
    // the tick bar; the current in-progress todo's text rides the row's existing
    // `title` tooltip instead of taking more row space.
    function railTodoLabel(s) {
      if (typeof s.todo_total !== 'number' || !s.todo_total) return '';
      return (s.todo_done || 0) + '/' + s.todo_total;
    }

    // The Sessions destination is a full-width list, not the tight rail, so it has
    // room for the SAME widget the board tiles draw. It therefore calls todoTicks()
    // rather than growing a third rendering of "how far along is this session"
    // (the rail's compact N/M above is already the second) -- conventions rule 4:
    // land a capability on the shared renderer, never fork it per view.
    //
    // The background-agent count gets its words back here too. The rail shows a
    // bare glyph + number because it has no room; in this list "7 background
    // agents" is what the board tile says, so both destinations now read alike.
    function railRichProgress(s) {
      var bits = [];
      if (s.bg) {
        bits.push(h('div', { class: 'cr-rail-bg' },
          [glyph('agent', ''),
           ' ' + s.bg + ' background agent' + (s.bg === 1 ? '' : 's')]));
      }
      // Same treatment for background shells -- the board tile's own now_line already
      // says "N background shell(s)" (providers/claude.py's list_sessions) when a
      // session has no agents but a shell running; this line matches that wording here.
      if (s.shells_running) {
        bits.push(h('div', { class: 'cr-rail-bg' },
          [glyph('keyboard', ''),
           ' ' + s.shells_running + ' background shell' + (s.shells_running === 1 ? '' : 's')]));
      }
      var ticks = todoTicks(s);   // null when the session recorded no todos
      if (ticks) bits.push(ticks);
      return bits.length ? h('div', { class: 'cr-rail-progress' }, bits) : null;
    }

    // Shared by the rail's own full-row mode AND the Sessions destination
    // (renderSessionsView below) — the owner's instruction is that both render
    // from the SAME ordering/grouping code, not a second copy. Appends group
    // headers + rows + folded agent-group rows into `container`, using the
    // exact same railOrder()/railRow()/agent-bucket logic the rail always had.
    //
    // `opts` (optional) = { page, pageSize } — the Sessions destination's own
    // pagination window over the pinned+unpinned individual sessions (requirement
    // 4). The rail's own unpaginated call (renderRail below) omits it entirely,
    // so its behaviour — and the ordering it produces — is byte-for-byte
    // unchanged from before pagination existed. The folded agent-group rows are
    // deliberately NOT paginated (there are only ever a handful of groups, one
    // per project/sandbox) — they're appended once, on the last page, same as
    // the rail always showed them after every individual session.
    //
    // Returns { total, shown }: `total` is the full pinned+unpinned individual
    // count (unaffected by the page window — the rail's "scroll · N more"
    // footer and the Sessions pager both need the UNWINDOWED total), `shown` is
    // how many individual rows this call actually rendered.
    function renderSessionRows(container, sessions, now, opts) {
      // Passed straight through to every railRow() below: the Sessions destination
      // asks for rich rows; the rail does not.
      var rowOpts = (opts && opts.rich) ? { rich: true } : null;
      // TWO fixes meet on this line, from two sessions; both are load-bearing.
      //
      // (1) The predicate was `!s.agent`, which is NOT the complement of the
      // agent-bucket pass below (`isGroupedAgent`, i.e. `s.agent && s.group`) — an
      // `agent: true, group: ""` session (a plain `claude --bg` agent) matched
      // NEITHER and disappeared from the rail, the collapsed orbs and the Sessions
      // count entirely, while the board and classic both listed it. Both halves now
      // key off the same isGroupedAgent() predicate, so every session lands in
      // exactly one path.
      //
      // (2) The second argument used to be `opts ? '' : undefined` — i.e. "any
      // caller passing opts wants no search filter". That was only ever true of the
      // Sessions pager, which always sets pageSize; keying off pageSize lets the
      // rail pass a limit (it no longer calls this with no opts at all) WITHOUT
      // silently losing its own search box.
      var filtered = sessions.filter(function (s) { return !isGroupedAgent(s); });
      var order = railOrder(filtered);
      var flat = order.pinned.concat(order.unpinned);   // pinned-first, newest-first within each
      var agentBuckets = {};
      sessions.filter(isGroupedAgent).forEach(function (s) {
        var b = agentBuckets[s.group] || (agentBuckets[s.group] = { label: s.groupLabel || s.group, n: 0, live: 0, mtime: 0, sessions: [] });
        b.n++;
        if ((now - (s.mtime || 0)) < LIVE_WINDOW) b.live++;
        b.mtime = Math.max(b.mtime, s.mtime || 0);
        b.sessions.push(s);
      });

      var windowed = flat, isLastPage = true;
      if (opts && opts.pageSize) {
        var startIdx = (opts.page || 0) * opts.pageSize;
        windowed = flat.slice(startIdx, startIdx + opts.pageSize);
        isLastPage = (startIdx + opts.pageSize) >= flat.length;
      } else if (opts && opts.limit) {
        // GAP CLOSE ("show less session in the control-view session rail"): the
        // rail rendered every session it was handed -- 800+ rows, and with the
        // taller row this pass introduces that is far worse, not better. Caps the
        // UNPINNED rows only: pinned sessions are pinned precisely so they stay
        // visible, so they never fall off the cap (this is also classic's own
        // shape -- a PINNED section, then a bounded RECENT one).
        windowed = order.pinned.concat(order.unpinned.slice(0, opts.limit));
      }
      var pinnedShown = windowed.filter(function (s) { return s.pinned; });
      var unpinnedShown = windowed.filter(function (s) { return !s.pinned; });

      if (pinnedShown.length) {
        container.appendChild(h('div', { class: 'cr-rail-group-header' },
          [glyph('pin'), 'Pinned — ' + pinnedShown.length + ' · newest first']));
        pinnedShown.forEach(function (s) { container.appendChild(railRow(s, now, rowOpts)); });
      }
      // ADVERSARIAL REVIEW FIX: `!opts` used to be true for the rail, which passed
      // no opts at all -- so the "Sessions - N - newest first" header always
      // rendered. Passing `{limit}` made `opts` truthy and silently suppressed
      // that header whenever every session happened to be pinned. `opts.limit`
      // restores it for the rail without giving the Sessions pager (pageSize) a
      // header it never had.
      if (unpinnedShown.length || !opts || opts.limit) {
        // Decision 2: pinned already led above, untouched by any mode — this
        // is the "layer on top" of the SAME unpinnedShown rows/order. Mode
        // 'none' renders byte-for-byte what this always rendered (a single
        // "Sessions — N · newest first" header); every other mode replaces
        // that one header with one per sub-group, in groupUnpinnedSessions()'s
        // order, each still just railRow() calls over the SAME rows.
        var groupMode = railGroupMode();
        // DEFECT 9: the rail's own search had no empty state — a query that
        // matched nothing rendered the bare header "Sessions — 0 · newest first"
        // and no explanation. The Sessions destination already answers this
        // exact question (renderSessionsView: `No sessions match “…”.` in a
        // `.cr-sessions-empty`), so the same copy and the same markup idiom are
        // reused here rather than a second one invented. Rail-only: the Sessions
        // destination's browse mode passes qOverride '' and does its own empty
        // state for the search path.
        //
        // The rail test was `!opts` until the rail started passing `{limit}` —
        // the SAME trap the group-header comment above describes, and it silently
        // disabled this empty state the moment opts became truthy. The rail is
        // identified by `opts.limit`, the Sessions pager by `opts.pageSize`.
        if (groupMode === 'none') {
          container.appendChild(h('div', { class: 'cr-rail-group-header' },
            ['Sessions — ' + unpinnedShown.length + ' · newest first']));
          unpinnedShown.forEach(function (s) { container.appendChild(railRow(s, now, rowOpts)); });
        } else {
          groupUnpinnedSessions(unpinnedShown, now, groupMode).forEach(function (g) {
            container.appendChild(h('div', { class: 'cr-rail-group-header' },
              [g.label + ' — ' + g.sessions.length]));
            g.sessions.forEach(function (s) { container.appendChild(railRow(s, now, rowOpts)); });
          });
        }
      }

      // DEFECT 7: the rail's "N more" footer used to be
      // `baseSessions.length - shown`, i.e. it counted every session the CURRENT
      // filters had already thrown away — a search matching nothing rendered zero
      // rows under "scroll · 954 more", pointing at content that does not exist.
      // What is genuinely hidden from THIS view is: the sessions outside the page
      // window (Sessions destination only), plus the members of agent buckets that
      // are currently collapsed. Counted here, where that is actually known.
      var agentHidden = 0;
      if (!opts || isLastPage) {
        Object.keys(agentBuckets).forEach(function (g) {
          var b = agentBuckets[g];
          var isOpen = isRailGroupOpen(g);
          if (!isOpen) agentHidden += b.n;
          container.appendChild(h('div', {
            class: 'cr-rail-agentrow' + (isOpen ? ' cr-rail-agentrow--open' : ''),
            tabindex: '0', role: 'button', 'aria-expanded': isOpen ? 'true' : 'false',
            title: 'Agents · ' + b.label, 'aria-label': 'Agents · ' + b.label,
            onclick: function () { ctx && ctx.emit && ctx.emit('rail:expandAgents', { group: g }); },
            onkeydown: function (e) { if (e.key === 'Enter') ctx && ctx.emit && ctx.emit('rail:expandAgents', { group: g }); }
            // DEFECT 5: this label used to be wrapped in esc(). It is passed to h()
            // as a STRING child, and h() puts a string child through
            // document.createTextNode() — a text node needs NO HTML escaping, so
            // esc() only ever double-escaped: a real repo directory named "R&D"
            // (_agent_group() returns os.path.basename(repo)) rendered as "R&amp;D",
            // while the title/aria-label on this very element used the raw label,
            // so tooltip and visible text disagreed. This was the file's only esc()
            // call site.
          }, [glyph('agent', '', null), 'Agents · ' + b.label + (b.live ? ' (' + b.live + ' live)' : ''),
              h('span', { class: 'cr-rail-agentchevron' }, [icon('chevron', '<path d="M9 6l6 6-6 6"/>')])]));
          if (isOpen) {
            collapseAgentRuns(b.sessions).sort(function (a, c) { return (c.mtime || 0) - (a.mtime || 0); })
              .forEach(function (s) { container.appendChild(railRow(s, now, rowOpts)); });
          }
        });
      } else {
        // Not the last page: no agent rows were rendered at all, so every member
        // of every bucket is hidden from this view.
        Object.keys(agentBuckets).forEach(function (g) { agentHidden += agentBuckets[g].n; });
      }

      return {
        total: flat.length,
        shown: windowed.length,
        // DEFECT 7 — what this view is genuinely NOT showing right now.
        hidden: (flat.length - windowed.length) + agentHidden
      };
    }

    function renderRail(state) {
      if (!els.railList) return;
      var sessions = state.sessions || [], now = state.now;
      railAgentParentIds = computeAgentParentIds(sessions, now);
      // GAP CLOSE (rail parity): classic's "N live ✕" pill (app.js's
      // `livecount`) filters the WHOLE sidebar to live sessions on click; the
      // rail's count was display-only. Isolated to this file's two rail-only
      // call sites below (renderSessionRows' OTHER caller, the Sessions
      // destination at line ~1085ish, is untouched — the owner's instruction
      // is not to alter that view) — `baseSessions` stands in for `sessions`
      // in both branches, same as classic's own `shown=liveOnly?...:sessions`.
      var baseSessions = railLiveOnly
        ? sessions.filter(function (s) { return (now - (s.mtime || 0)) < LIVE_WINDOW; })
        : sessions;
      // innerHTML is safe here: the only interpolated value is a NUMBER (a count),
      // never a session-derived string. The clear-the-filter affordance is an icon.
      if (railLiveOnly) els.railCount.innerHTML = baseSessions.length + ' live ' + ico('close');
      else els.railCount.textContent = String(sessions.length);
      els.railCount.classList.toggle('cr-rail-count--on', railLiveOnly);
      var railCountLabel = railLiveOnly ? 'Showing live only — click to show all' : 'Click to show live sessions only';
      els.railCount.title = railCountLabel;
      els.railCount.setAttribute('aria-label', railCountLabel);

      var scrollTop = paneScroll('rail', els.railList);
      var activeEl = document.activeElement;
      // DEFECT 8: renderRail() clears and rebuilds every row on every 2s poll, but
      // only the SEARCH INPUT's focus was ever restored — a rail row (they all carry
      // tabindex="0") lost keyboard focus to document.body twice a minute, so the
      // rail could not be driven from the keyboard at all. Snapshot the focused
      // row's session id and restore it after the rebuild, the same way the board
      // already does with `focusedTileId` (renderBoard) — that existing pattern,
      // not a second one. Rows are the focusable element themselves and carry
      // `data-id`, so no ancestor walk is needed.
      // ponytail: the rebuild itself is the real ceiling here — 957 sessions
      // measured at ~87ms per update() with ~3,800 addEventListener calls recreated
      // per poll (h() attaches one listener per `on*` attr, 4 per row). Fixing that
      // needs row diffing/virtualisation or delegated listeners on `.cr-rail-list`,
      // which is a restructure of this render path and explicitly out of scope for
      // this pass.
      var focusedRowId = (activeEl && typeof activeEl.getAttribute === 'function')
        ? activeEl.getAttribute('data-id') : null;

      var collapsed = els.rail.classList.contains('cr-rail--collapsed');
      els.railList.innerHTML = '';

      // Everything the CURRENT filters admit — the honest denominator for "what is
      // hidden", as opposed to `baseSessions.length`, which still counts rows the
      // search already threw away (2 sessions + a query matching nothing rendered 0
      // rows under "scroll · 2 more", pointing at content that does not exist).
      var matching = baseSessions.length;
      var shown, hiddenN;
      if (collapsed) {
        // DEFECT 1: `!s.agent` here lost `agent:true, group:""` sessions from the
        // collapsed orbs exactly as it did from the expanded rows — the collapsed
        // rail has no agent buckets at all, so such a session had nowhere else to go.
        var filtered = baseSessions.filter(function (s) { return !isGroupedAgent(s); });
        var order = railOrder(filtered);
        renderCollapsedOrbs(order, now);
        shown = order.pinned.length + order.unpinned.length;
        // Collapsed renders orbs for non-agent sessions only, so everything else
        // genuinely is not on screen -- the footer's own label already says
        // "expand the rail to see them". Counted off `matching`, NOT
        // baseSessions.length: a session the search excluded is not "more to see",
        // and counting it made an empty filtered rail claim N were hidden.
        hiddenN = matching - shown;
      } else {
        var res = renderSessionRows(els.railList, baseSessions, now, { limit: railLimit });
        shown = res.shown;
        // ADVERSARIAL REVIEW FIX: this used to be `baseSessions.length - shown`,
        // which subtracted two DIFFERENT populations. `shown` counts only the
        // non-agent, search-surviving rows the cap let through, while
        // baseSessions counts every session including agent ones (which are
        // already on screen inside their "Agents" buckets) and search-filtered
        // ones (which the user deliberately excluded). On this machine's real
        // data -- 957 sessions, 141 of them agents -- the footer therefore read
        // "141 hidden" FOREVER: clicking "Show more" until every row was
        // rendered never reached zero, so the button never turned back into
        // plain text and the "all shown" branch was unreachable. Worse, a search
        // matching nothing produced an empty rail still claiming N hidden.
        // `res.total` is flat.length -- the same filtered, non-agent population
        // `res.shown` is drawn from -- so this now counts exactly what clicking
        // the button would actually reveal, and reaches 0.
        hiddenN = res.total - res.shown;
      }

      // FIX (collapsed rail alignment, 48px column): the expanded footer's
      // "scroll · N more" wraps at 48px wide (no room for the phrase) and
      // clips to "scrol . N more" -- collapsed gets a compact "+N" instead,
      // with the full sentence kept in `title` so nothing is lost, just
      // reflowed. The expanded form is untouched.
      // NOTE (merge reconciliation): the other side of this merge deliberately
      // counted a session folded into an agent GROUP row as "more", on the
      // reading that "more" means "not shown as its own row". That reading is
      // kept for the COLLAPSED footer (which is a label, not a control). The
      // EXPANDED footer is now a "Show N more" BUTTON, and a button whose count
      // includes rows clicking can never reveal is a button that never finishes:
      // with 141 agent sessions on this machine it read "141 hidden" forever and
      // the "all shown" state was unreachable. So the expanded count is drawn
      // from the same population the button acts on (see renderSessionRows'
      // res.total/res.shown above). Both branches now discount search-filtered
      // rows, which neither did before.
      var moreN = Math.max(0, hiddenN);
      if (collapsed) {
        // Collapsing must also DROP the expanded footer's show-more affordance:
        // renderRail() reuses one footer element across both modes, so without
        // this the click handler and role/tabindex set by the expanded branch
        // below survive into the 48px orb rail, where "+N" is a label, not a
        // button.
        els.railFooter.classList.remove('cr-rail-footer--more');
        els.railFooter.removeAttribute('role');
        els.railFooter.removeAttribute('tabindex');
        els.railFooter.onclick = null;
        els.railFooter.onkeydown = null;
        els.railFooter.textContent = '+' + moreN;
        els.railFooter.title = moreN + ' more session' + (moreN === 1 ? '' : 's') + ' — expand the rail to see them';
      } else if (moreN > 0) {
        // GAP CLOSE ("show less session in the control-view session rail"): the
        // footer used to be inert text telling you to scroll through all 800.
        // Now the cap's escape hatch -- one click reveals the next page, so
        // "fewer by default" never becomes "unreachable".
        var step = Math.min(RAIL_LIMIT_STEP, moreN);
        els.railFooter.textContent = 'Show ' + step + ' more · ' + moreN + ' hidden';
        els.railFooter.title = 'Showing the newest ' + railLimit +
          ' sessions (pinned always shown) — click to show ' + step + ' more';
        els.railFooter.classList.add('cr-rail-footer--more');
        els.railFooter.setAttribute('role', 'button');
        els.railFooter.setAttribute('tabindex', '0');
        els.railFooter.onclick = function () { railLimit += RAIL_LIMIT_STEP; renderRail(lastState); };
        els.railFooter.onkeydown = function (e) {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); railLimit += RAIL_LIMIT_STEP; renderRail(lastState); }
        };
      } else {
        els.railFooter.textContent = shown + ' session' + (shown === 1 ? '' : 's') + ' · all shown';
        els.railFooter.removeAttribute('title');
        els.railFooter.classList.remove('cr-rail-footer--more');
        els.railFooter.removeAttribute('role');
        els.railFooter.removeAttribute('tabindex');
        els.railFooter.onclick = null;
        els.railFooter.onkeydown = null;
      }

      // DEFECT 6: the one always-visible affordance for the collapsed rail's
      // otherwise invisible filters. CSS gates it on `.cr-rail--collapsed`, so this
      // toggle is a no-op for the expanded rail (whose search box and "N live" pill
      // are both on screen and already say the same thing).
      if (els.railFilterChip) {
        var filterActive = !!railLiveOnly;
        els.railFilterChip.classList.toggle('cr-rail-filterchip--on', filterActive);
        if (filterActive) {
          var bits = [];
          if (railLiveOnly) bits.push('live only');
          // innerHTML is safe here: both interpolated values are NUMBERS (counts);
          // the query itself only ever reaches the title/aria-label, via
          // setAttribute/`.title`, never markup. Same pattern as els.railCount above.
          els.railFilterChip.innerHTML = shown + ' of ' + sessions.length + ' ' + ico('close');
          var chipLabel = 'Filtered: ' + bits.join(' · ') + ' — click to clear';
          els.railFilterChip.title = chipLabel;
          els.railFilterChip.setAttribute('aria-label', chipLabel);
        } else {
          els.railFilterChip.textContent = '';
          els.railFilterChip.removeAttribute('title');
          els.railFilterChip.removeAttribute('aria-label');
        }
      }

      els.railList.scrollTop = scrollTop;
      savePaneScroll('rail', scrollTop);
      if (focusedRowId) {
        // DEFECT 8 — restore keyboard focus onto the same session's row. Matched by
        // walking `.cr-rail-row` (a class selector the rail already renders) rather
        // than an attribute selector, so no id needs quoting/escaping to be found.
        var railRows = els.railList.querySelectorAll('.cr-rail-row');
        for (var ri = 0; ri < railRows.length; ri++) {
          if (railRows[ri].getAttribute('data-id') === focusedRowId) { railRows[ri].focus(); break; }
        }
      }
    }

    function toggleRailLiveOnly() {
      // Write THROUGH uiState — the same 'liveOnly' field classic's "N live" pill uses. The
      // 'liveOnly' subscriber (mount()) mirrors railLiveOnly back and re-renders the rail.
      uiState.set('liveOnly', !railLiveOnly);
    }

    // The collapsed chip clears the shared live-only filter, not the search query.
    function clearRailFilters() {
      if (railLiveOnly) uiState.set('liveOnly', false);
    }

    // ------------------------------------------------------------------
    // Sessions destination: cross-stack search (requirement 5).
    //
    // list_sessions(limit=200) never sends the browser more than 200 sessions
    // per provider — measured on this machine: 378 real Claude sessions, so
    // client-side filtering over the loaded `sessions` array would silently
    // miss roughly a third of the history. GET /api/search?q= (registry.
    // search_all -> search_sessions(q, limit=500) per provider) is the
    // existing server-side mechanism that actually covers the whole stack, so
    // this calls that — no new endpoint, no client-side re-filtering of it.
    // ------------------------------------------------------------------

    // A raw hit from /api/search only carries {id, project, title, agent,
    // matches, snippet, inQuery, titleMatch, mtime} — not the full list-dict
    // shape railRow()/sessionState() read (waiting/ended/open_flags/pinned/
    // cwd/source/…). Where the hit's id happens to still be in the locally
    // loaded `sessions` list (true for the large majority — recent/relevant
    // hits are exactly what's likely to be in the 200-cap window), borrow the
    // real fields from there so the row's dot colour / pin marker / flags are
    // accurate; otherwise degrade honestly (no fabricated state) rather than
    // guessing. This is decoration only — it never changes which hits came
    // back or their order.
    function decorateSearchHits(hits, sessions) {
      var byId = {};
      (sessions || []).forEach(function (s) { byId[s.id] = s; });
      return hits.map(function (hit) {
        var known = byId[hit.id];
        return {
          id: hit.id,
          title: hit.title,
          project: hit.project,
          agent: hit.agent,
          mtime: hit.mtime,
          snippet: hit.snippet,
          pinned: known ? !!known.pinned : false,
          waiting: known ? known.waiting : false,
          open_flags: known ? known.open_flags : 0,
          ended: known ? known.ended : false,
          bg: known ? known.bg : '',
          cwd: known ? known.cwd : '',
          source: known ? known.source : '',
          wrapper: known ? (known.wrapper || null) : null,
          hidden: !!hit.hidden && !known,
        };
      });
    }

    // Debounced so typing doesn't fire a request per keystroke; `sessionsSearchSeq`
    // is the stale-response guard — a slow response for an older query can never
    // overwrite a newer one's results, because it's only applied if its own
    // sequence number is still the latest one issued. SEAM: this is now the ONE
    // place a search request is ever issued — driven by the uiState 'query'
    // subscriber (mount()) for every write, from any of the three boxes (classic's,
    // the rail's, this destination's own), not just this destination's input.
    // Clearing the query resolves immediately (no visible lag on the common "hit
    // Escape / clear" path); a real query still waits out the debounce.
    function scheduleSessionsSearch(raw) {
      clearTimeout(sessionsSearchDebounce);
      var seq = ++sessionsSearchSeq; // invalidate a pending response even during the debounce or on clear
      if (!(raw || '').trim()) { commitSessionsSearch(raw, seq); return; }
      sessionsSearchDebounce = setTimeout(function () { commitSessionsSearch(raw, seq); }, 300);
    }
    function commitSessionsSearch(raw, seq) {
      var q = (raw || '').trim();
      sessionsSearchQuery = q;
      sessionsSearchResults = null;
      sessionsSearchTruncated = false;
      sessionsPage = 0;
      if (!q) {
        sessionsSearchLoading = false;
        renderSessionsView(lastState);
        renderTopSearch();
        return;
      }
      sessionsSearchLoading = true;
      renderSessionsView(lastState);
      renderTopSearch();
      if (typeof fetch !== 'function') { sessionsSearchLoading = false; renderTopSearch(); return; }
      fetch('/api/search?q=' + encodeURIComponent(q)).then(function (r) {
        var truncated = !!(r.headers && r.headers.get('X-Search-Truncated') === '1');
        return Promise.resolve(r.json()).then(function (hits) { return {hits: hits, truncated: truncated}; });
      }).then(function (result) {
        if (seq !== sessionsSearchSeq) return;
        sessionsSearchResults = Array.isArray(result.hits) ? result.hits : [];
        sessionsSearchTruncated = result.truncated;
        sessionsSearchLoading = false;
        renderSessionsView(lastState);
        renderTopSearch();
      }).catch(function () {
        if (seq !== sessionsSearchSeq) return;
        sessionsSearchResults = [];
        sessionsSearchLoading = false;
        renderSessionsView(lastState);
        renderTopSearch();
      });
    }

    // ------------------------------------------------------------------
    // Sessions destination: pagination (requirement 4). Paginates the browse
    // list the SAME way as search results, per the owner's decision.
    // ------------------------------------------------------------------
    function sessionsTotalCount(sessions) {
      if (sessionsSearchQuery) return (sessionsSearchResults || []).length;
      // DEFECT 1: must use the SAME predicate renderSessionRows() renders with,
      // or the Sessions destination's pager reports a total that disagrees with
      // the rows below it for every `agent:true, group:""` session.
      return sessions.filter(function (s) { return !isGroupedAgent(s); }).length;
    }
    function changeSessionsPage(delta) {
      sessionsPage = Math.max(0, sessionsPage + delta);
      renderSessionsView(lastState);
    }
    function setSessionsPageSize(n) {
      if (n !== 10 && n !== 25 && n !== 50) n = 25;
      sessionsPageSize = n;
      sessionsPage = 0;
      try { localStorage.setItem('cr.sessionsPageSize', JSON.stringify(n)); } catch (e) {}
      renderSessionsView(lastState);
    }
    function updateSessionsPagerUI(total) {
      if (!els.sessionsPageLabel) return;
      var maxPage = Math.max(0, Math.ceil(total / sessionsPageSize) - 1);
      var start = total ? (sessionsPage * sessionsPageSize + 1) : 0;
      var end = Math.min(total, (sessionsPage + 1) * sessionsPageSize);
      els.sessionsPageLabel.textContent = total ? (start + '–' + end + ' of ' + total) : '0 of 0';
      els.sessionsPageSizeSelect.value = String(sessionsPageSize);
      els.sessionsPrev.disabled = (sessionsPage <= 0);
      els.sessionsNext.disabled = (sessionsPage >= maxPage);
    }

    // The Sessions destination's content (requirement 3/4/5): browsing reuses
    // renderSessionRows (same ordering/grouping the rail always used, no second
    // implementation), paginated; searching renders the server's ranked hits
    // AS-IS (no railOrder() re-sort — burying an exact match under unrelated
    // pinned sessions would defeat the point of search), also paginated.
    // Mirrors renderRail's own scroll-position preservation across polls. Only
    // ever touches els.sessionsList's contents — never rebuilds the search
    // input/pager controls themselves, so typing focus survives a poll re-render.
    function renderSessionsView(state) {
      if (!els.sessionsList) return;
      els.sessionsHeader.innerHTML = '';
      els.sessionsHeader.appendChild(document.createTextNode(sessionsSearchQuery ? 'Results for “' + sessionsSearchQuery + '”' : 'All sessions'));
      if (sessionsSearchQuery) {
        els.sessionsHeader.appendChild(h('button', {type: 'button', onclick: function () { uiState.set('query', ''); }}, ['Clear']));
        // The Sessions search stays as it is; this is the way out to the
        // shared all-types results page for the same query.
        var seeAll = function () {
          if (window.UI && UI.nav && typeof UI.nav.open === 'function') {
            UI.nav.open('search', { q: sessionsSearchQuery });
          }
        };
        var allBtn = (window.UI && typeof UI.button === 'function')
          ? UI.button('See all results', { kind: 'ghost', size: 'sm', class: 'cr-sessions-all', onClick: seeAll })
          : h('button', { type: 'button', class: 'cr-sessions-all', onclick: seeAll }, ['See all results']);
        els.sessionsHeader.appendChild(allBtn);
      }
      // Browsing reads the polled window plus every older page fetched so far;
      // search results stay the server's ranked hits, unchanged.
      var sessions = sessionsWithExtras(state.sessions || []), now = state.now;
      railAgentParentIds = computeAgentParentIds(sessions, now);
      var totalCount = sessionsTotalCount(sessions);
      var maxPage = Math.max(0, Math.ceil(totalCount / sessionsPageSize) - 1);
      if (sessionsPage > maxPage) sessionsPage = maxPage;   // clamp BEFORE rendering/slicing

      var scrollTop = paneScroll('sessions', els.sessionsList);
      els.sessionsList.innerHTML = '';

      if (sessionsSearchQuery) {
        var hits = decorateSearchHits(sessionsSearchResults || [], sessions);
        var start = sessionsPage * sessionsPageSize;
        var page = hits.slice(start, start + sessionsPageSize);
        if (sessionsSearchLoading && !hits.length) {
          els.sessionsList.appendChild(h('div', { class: 'cr-sessions-empty' }, ['Searching…']));
        } else if (!page.length) {
          els.sessionsList.appendChild(h('div', { class: 'cr-sessions-empty' },
            ['No sessions match “' + sessionsSearchQuery + '”.']));
        } else {
          page.forEach(function (s) { els.sessionsList.appendChild(railRow(s, now, { rich: true })); });
        }
        if (sessionsSearchTruncated) els.sessionsList.appendChild(h('div', {class: 'cr-sessions-empty'}, ['More results — refine your search.']));
      } else {
        renderSessionRows(els.sessionsList, sessions, now,
          { page: sessionsPage, pageSize: sessionsPageSize, rich: true });
        // The shared older-page loader: only when the pager is on its last
        // page, so ordinary page turns never fire a request.
        els.sessionsList.appendChild(els.sessionsSentinel);
      }

      els.sessionsList.scrollTop = scrollTop;
      savePaneScroll('sessions', scrollTop);
      updateSessionsPagerUI(totalCount);
      armSessionsSentinel();
    }

    // Requirement 1/2 — deciding what the Sessions pill actually opens. Sets
    // `lastTopLevelView` itself (rather than waiting on the 'view:changed'
    // handler below, which only tracks it for 'board'/'sessions' navigations)
    // so the Sessions pill reads as active even when this routes straight into
    // the detail view, per requirement 4's "the pill you drilled in from stays
    // active" rule.
    function openSessionsDestination() {
      lastTopLevelView = 'sessions';
      updateDestinationActive();
      var seed = seedSessionId(lastState.sessions || [], lastState.now);
      if (seed) {
        openSession(seed);   // ctx.go('detail', seed) — rail stays present (56px detail orb mode)
      } else {
        sessionsPage = 0;    // a fresh landing on the browse list always starts at page 1
        if (ctx && ctx.go) ctx.go('sessions');
      }
    }

    function renderCollapsedOrbs(order, now) {
      order.pinned.forEach(function (s) { els.railList.appendChild(railOrb(s, now)); });
      if (order.pinned.length && order.unpinned.length) {
        els.railList.appendChild(h('div', { class: 'cr-orb-divider' }));
      }
      order.unpinned.forEach(function (s) { els.railList.appendChild(railOrb(s, now)); });
    }

    // BUG FIX: the prototype colour-codes all FIVE states on both rail rows
    // and collapsed orbs (01-foundations.md's state vocabulary) — this used to
    // cover only waiting/live/flagged, with no landed colour anywhere and no
    // flagged colour on rail rows at all. One mapping shared by railRow() and
    // pipClassFor() below, both built on top of the single sessionState()
    // derivation — never a second state derivation. 'idle' maps to '' because
    // both .cr-rail-dot and .cr-orb-pip already default to --state-idle grey.
    // 'failing' — the sixth state sessionState() can return — had NO entry here,
    // so stateDotClass('failing') returned '' and both the rail dot and the
    // collapsed orb pip fell back to `--state-idle` grey. A live session with a
    // failing command therefore rendered a byte-identical dot to an idle one,
    // while the board painted the same session red with "fail: <cmd>" at the same
    // instant — refuting this map's own claim that the row and the orb "never
    // disagree on a session's colour". The dot is the ONLY state signal the
    // collapsed orb mode has at all, so there it was the whole signal. Uses the
    // existing --state-failed token (defined in BOTH palettes in ext_cr.css),
    // never a new one. (Found independently by two sessions; one fix.)
    var STATE_DOT_CLASS = {
      awaiting: 'is-waiting', working: 'is-live', flagged: 'is-flagged',
      failing: 'is-failing', landed: 'is-landed', idle: ''
    };
    function stateDotClass(state) { return STATE_DOT_CLASS[state] || ''; }

    function pipClassFor(s, now) {
      return stateDotClass(sessionState(s, now));
    }

    // Doc 03 "The collapsed orb rail": "Every orb needs `title` and `aria-label`
    // = '<title> — <state word>', e.g. 'Terminal renderer switch — waiting on
    // you'. Initials alone are not an accessible name." Lower-case, matching the
    // doc's own example exactly — a DIFFERENT casing from the tile head's
    // capitalized stateWord() (tile anatomy is a separate context). FIX: the
    // previous label omitted the state word entirely (title + "(pinned)" only),
    // which an earlier audit flagged — that suffix is dropped here since the
    // doc's format has no room for it and the state word is what's required.
    var ORB_STATE_WORD = { awaiting: 'waiting on you', flagged: 'flagged', working: 'working', failing: 'failing', landed: 'landed', idle: 'idle' };
    function orbStateWord(state) { return ORB_STATE_WORD[state] || state; }

    function railOrb(s, now) {
      var title = s.title || s.project || s.id;
      var label = title + ' — ' + orbStateWord(sessionState(s, now));
      return h('button', {
        class: 'cr-orb' + (s.id === selectedId() ? ' cr-orb--selected' : ''),
        type: 'button', title: label, 'aria-label': label,
        onclick: function () { openSession(s.id); }
      }, [
        initials(s),
        dotEl(sessionState(s, now), 'cr-orb-pip ' + pipClassFor(s, now)),
      ]);
    }

    // `opts.rich` is set only by the Sessions destination (renderSessionsView /
    // renderSessionRows below). The rail passes nothing and is untouched -- its
    // rows are three tight lines already.
    function railRow(s, now, opts) {
      var rich = !!(opts && opts.rich);
      // BUG FIX: dotClass used to only distinguish is-waiting/is-live/default —
      // no flagged, no landed colour. Reuses sessionState() (the single state
      // derivation) and the same STATE_DOT_CLASS map pipClassFor() uses, so the
      // rail row and the collapsed orb never disagree on a session's colour.
      var state = sessionState(s, now);
      var dotClass = stateDotClass(state);
      var name = s.title || s.project || s.id.slice(0, 8);
      // Decision 1: the folder the session runs from, as the meaningful TAIL
      // of `cwd` (shortDir(), shared with the tile title below) — never the
      // full path inline, which would blow past a compact row. The FULL path
      // still rides in the row's own `title` tooltip attribute (titleAttr,
      // unchanged, already carries `s.cwd` in full).
      var dir = shortDir(s.cwd || '');
      // Model rides the SAME line as the directory (both are subordinate,
      // both already truncate with an ellipsis at this row width) rather than
      // a new element — a short form here, e.g. "opus 4.8", with the raw id
      // only in the row's full tooltip (titleAttr below), per the "rail rows
      // are tight" instruction.
      // Model marker: the server's model_label as a small chip (modelChip) at the
      // end of the dir line, not text-joined into it.
      var dirLine = dir;
      // `s.snippet` only exists on a decorated search-hit object (never on a
      // real list-dict session) — falls back to the prompt/title tooltip
      // exactly as before whenever it's absent, so this is purely additive.
      // in rich mode the tick bar carries this, so the compact N/M would be a
      // duplicate of the same number on the same row
      var todoLabel = rich ? '' : railTodoLabel(s);
      // GAP CLOSE (rail parity, owner ruling): the classic sidebar's meta line is
      // `project · source · age` (app.js sessionRow's `bits`), and its row carries a
      // waiting/done status badge. The rail had NONE of the three. Mirrored here
      // field-for-field, reusing what already exists rather than re-deriving:
      //   - project: classic shows s.project when a custom title replaced it,
      //     else the short id -- the exact same ternary, not an approximation.
      //   - source: this file's OWN toolLabel() (used by the tiles already),
      //     which wraps app.js's srcLabel/SRC map. Never a second copy of it.
      //   - status: app.js's own end-state rule verbatim -- "waiting on your
      //     answer" wins even while still live, and "done" is gated to the live
      //     window so stale idle sessions don't flood the rail with checkmarks.
      // Both `waiting` and `ended` ride the SHARED list dict (claude.py and
      // auggie.py both emit them), so this lights up for both providers.
      var projLabel = s.title ? (s.project || '') : (s.id || '').slice(0, 8);
      var srcLabelText = toolLabel(s.source);
      var isLiveRow = (now - (s.mtime || 0)) < LIVE_WINDOW;
      // Icon conversion: no literal emoji here -- the badge renders through the
      // shared sprite (glyph/'hourglass'/'check'), same as every other icon in
      // this file, so it follows ICON_STYLE (icons/emoji/text) like the rest.
      // BUG FIX: gated with `!isWorking(s, isLiveRow)` (the SAME shared predicate
      // sessionState()/triageCounts() use) so a session whose background agents are
      // still running never gets the "done" checkmark here -- unlike app.js's classic
      // sidebar, which pairs its own (unmodified) ended-only "done" badge with a
      // separate always-shown `bgchip` ("N running"), the rail row has no such second
      // badge, so `done` here must be the one place that already accounts for `bg`.
      // DEFECT 2 (second half): this used to read `s.waiting ? 'waiting' : (s.ended
      // && isLiveRow && !isWorking(...) ? 'done' : '')` — a live session with
      // `ended: true` AND a failing command got a green ✓ "done" badge while the
      // board, from the SAME sessionState(), showed it red with "fail: <cmd>". The
      // badge is now derived from `state` (already computed at the top of this
      // function) rather than from a second, independent read of the raw fields, so
      // it can never disagree with the dot beside it or with the board. Note
      // `state === 'awaiting'` is exactly the old `s.waiting` test (sessionState's
      // first branch), and 'failing' outranks the ended/live "done" check the same
      // way it does in sessionState's own precedence.
      var statusKind = (state === 'awaiting') ? 'waiting'
        : (state === 'failing') ? 'failing'
        : ((s.ended && isLiveRow && !isWorking(s, isLiveRow)) ? 'done' : '');
      // GAP CLOSE: flag_text rides the row's existing tooltip too — same reasoning as
      // tileHead() above. '' when null/absent, so an unflagged row's tooltip is
      // byte-for-byte unchanged.
      // GAP CLOSE (rail parity, requirement/task 2): the classic sidebar shows
      // a visible 📝N note badge on every row (app.js's sessionRow()); doc 02's
      // own row anatomy caps trailing metadata at ONE slot ("age, or 🚩 count,
      // or agent count") with no room for a second badge, so the note count
      // rides the tooltip instead of a new visible element — reachable, same
      // as flag_text already was, without widening the row or adding a second
      // always-on badge doc 02 never specified.
      var titleAttr = (s.prompt || s.snippet || s.title || '(no prompt)') + '\n' + (s.cwd || '') +
        (s.model ? '\nModel: ' + s.model : '') +
        (todoLabel ? '\n' + (s.todo_done || 0) + ' of ' + s.todo_total + ' todos done' +
          (s.todo_current ? ' — in progress: ' + s.todo_current : '') : '') +
        (s.flag_text ? '\nFlags: ' + s.flag_text : '') +
        (noteTotal(s) ? '\nNotes: ' + noteTotal(s) + ' note' + (noteTotal(s) === 1 ? '' : 's') : '');
      // Colour never carries meaning alone: the state word (and, for a pinned
      // session, "(pinned)") rides along in aria-label (title keeps the fuller
      // prompt/cwd/snippet tooltip it already had).
      var label = name + (s.pinned ? ' (pinned)' : '') + (dir ? ', ' + dir : '') + ' — ' + orbStateWord(state) +
        (todoLabel ? ', ' + todoLabel + ' todos' : '');
      // Search-result rows (requirement 5's ordering note): the server's
      // ranking is used AS-IS — pinned and agent states are shown via dot
      // colour and UI elements, not as inline prefixes, to keep the title
      // clean and avoid duplicate visual indicators.
      var displayName = name;
      // GAP CLOSE (rail parity, this pass): classic's row is a single element
      // that carries FOUR state modifier classes straight off the session --
      // `.sitem.pinned` (amber fill), `.sitem.waiting`/`.sitem.done`/
      // `.sitem.flagged` (a coloured left border, `.waiting` also fills amber)
      // -- so the row itself reads as pinned/waiting/done/flagged at a glance,
      // not just via a small dot or a text badge buried in the meta line. The
      // rail row had none of these; only the dot colour and the (easy-to-miss
      // at this size) status text carried the signal. Ported onto
      // `.cr-rail-row` as `--pinned`/`--waiting`/`--done`/`--flagged`, styled
      // in ext_cr_board.css with the control room's own state tokens
      // (--surface-awaiting/--line-awaiting etc.), not app.css's hex values --
      // same INFORMATION, the control room's own visual language. Classic's
      // `.sitem.agentrow .nm{color:gold}` + its `ico('agent')` name prefix are
      // ported the same way, below, onto the title span.
      // classic's `.sitem.hasagents` equivalent — see railAgentParentIds' own
      // comment above for what "has agent children" means once the rail's
      // grouped-bucket display replaces classic's inline nesting. `!s.agent`
      // guards against a nested agent-of-an-agent, which _pick_parent()
      // (providers/claude.py) can never actually produce, but which classic
      // itself also excludes by construction (nesting is human-parent only).
      var kids = (!s.agent && railAgentParentIds[s.id]) || null;
      var hasAgentChildren = !!kids;
      var kidChip = kids ? [' \u00b7 ', h('span', {
        class: 'cr-rail-badge cr-rail-badge--kids',
        title: kids.n + ' agent session' + (kids.n === 1 ? '' : 's') + ' this one spawned' +
          (kids.live ? ', ' + kids.live + ' live now' : ''),
      }, [glyph('agent', ''), ' ' + (kids.live ? kids.live + ' live / ' : '') +
          kids.n + ' agent' + (kids.n === 1 ? '' : 's')])] : [];
      var rowMods = (s.pinned ? ' cr-rail-row--pinned' : '')
        + (s.agent ? ' cr-rail-row--agent' : '')
        + (hasAgentChildren ? ' cr-rail-row--hasagents' : '')
        + (statusKind === 'waiting' ? ' cr-rail-row--waiting' : '')
        // DEFECT 2: a failing row now reads as failing on the ROW too (the same
        // --line-failed token the board's own failing tile uses), not just on the dot.
        + (statusKind === 'failing' ? ' cr-rail-row--failing' : '')
        + (statusKind === 'done' ? ' cr-rail-row--done' : '')
        + (s.open_flags ? ' cr-rail-row--flagged' : '');
      // classic prefixes the agent icon onto the NAME itself (app.js
      // sessionRow: `s.agent?ico('agent')+' ':''`) for any row that IS an
      // agent session -- these rows only ever reach railRow() via an
      // expanded "Agents · <group>" bucket (renderSessionRows above), never
      // the flat pinned/unpinned list, but the marker belongs on the row
      // regardless of which caller renders it.
      var titleChildren = s.agent ? [glyph('agent', ''), ' ' + displayName] : [displayName];
      // GAP CLOSE (rail parity): the classic sidebar's own meta line reads
      // `[Agent ·] project · source · age` -- the "Agent" chip only rides
      // the FIRST slot ahead of everything else. Mirrors that ordering by
      // unshifting it onto the meta concat chain below, rather than a new
      // element the row anatomy doesn't have room for.
      var agentChip = s.agent ? [glyph('agent', ''), ' Agent · '] : [];
      // GAP CLOSE (rail parity): the classic sidebar's row carries an inline
      // pin toggle (pin icon, togglePin()) and rename control (edit icon,
      // renameSession()) — the rail only ever DISPLAYED pinned state (the dot
      // colour + aria-label above), with no way to pin/unpin or rename a
      // session anywhere in this UI. Mirrors classic exactly: same
      // `stopPropagation` (so clicking either button opens nothing), same
      // title/on-state semantics.
      // GAP CLOSE ("get the similar information like what we have in the existing
      // session with all the markers in place (agent, pin marker, flag and
      // others)"): classic's row carries a visible flag badge and note badge on
      // its title line (app.js sessionRow's flagBadge/noteBadge). The rail only
      // ever put these counts in the meta text and the tooltip, so a flagged
      // session read identically to a clean one at a glance.
      // ...and they are BUTTONS, not spans ("also make those markers clickable").
      // The flag badge opens the flags dialog through boot's already-registered
      // 'open:flags' listener (ext_cr_boot.js), which builds the payload via its
      // own buildFlagsPayload() -- never a second copy of that payload built
      // here. Same `stopPropagation` recipe the pin/rename buttons below use, so
      // clicking a badge does not also open the session behind it.
      var flagBadge = s.open_flags ? h('button', {
        class: 'cr-rail-badge cr-rail-badge--flag', type: 'button',
        title: s.open_flags + ' open flag' + (s.open_flags === 1 ? '' : 's') +
          (s.flag_text ? ' \u2014 ' + s.flag_text : '') + ' \u2014 click to review',
        'aria-label': s.open_flags + ' open flag' + (s.open_flags === 1 ? '' : 's') + ', review flags',
        onclick: function (e) {
          e.stopPropagation();
          if (ctx && typeof ctx.emit === 'function') ctx.emit('open:flags', {});
        },
      }, [glyph('flag', ''), ' ' + s.open_flags]) : null;
      // Notes live in the session's own detail view, so the note badge opens it.
      var noteBadge = noteTotal(s) ? h('button', {
        class: 'cr-rail-badge cr-rail-badge--note', type: 'button',
        title: noteTotal(s) + ' note' + (noteTotal(s) === 1 ? '' : 's') + ' \u2014 click to open the session',
        'aria-label': noteTotal(s) + ' note' + (noteTotal(s) === 1 ? '' : 's') + ', open the session',
        onclick: function (e) { e.stopPropagation(); openSession(s.id); },
      }, [glyph('note', ''), ' ' + noteTotal(s)]) : null;
      // Agent map shortcut: only when the session has agent files AND no running-agent chip
      // (that chip already carries the agent glyph and opens the map).
      var mapBtn = (s.agent_map_n > 0 && !s.bg) ? h('button', {
        class: 'cr-rail-map', type: 'button',
        title: 'Open agent map', 'aria-label': 'Open agent map (' + s.agent_map_n + ' agent' + (s.agent_map_n === 1 ? '' : 's') + ')',
        onclick: function (e) { e.stopPropagation(); openMap(ctx, s); }
      }, [glyph('agent', '')]) : null;
      var actions = h('div', { class: 'cr-rail-actions' }, [
        mapBtn,
        !isReadOnly() ? h('button', { class: 'cr-rail-rename', type: 'button', title: 'Mark unread', 'aria-label': 'Mark unread',
          onclick: function (e) { if (typeof window.markSessionUnread === 'function') window.markSessionUnread(e, s.id); }
        }, [glyph('note', '')]) : null,
        h('button', {
          class: 'cr-rail-pin' + (s.pinned ? ' cr-rail-pin--on' : ''), type: 'button',
          title: s.pinned ? 'Unpin' : 'Pin to top', 'aria-label': s.pinned ? 'Unpin' : 'Pin to top',
          onclick: function (e) { e.stopPropagation(); toggleSessionPin(s.id); }
        }, [glyph('pin', '')]),
        h('button', {
          class: 'cr-rail-rename', type: 'button',
          title: 'Rename', 'aria-label': 'Rename this session',
          onclick: function (e) {
            e.stopPropagation();
            if (ctx && typeof ctx.dialog === 'function') ctx.dialog('rename', { sessionId: s.id, currentTitle: s.title || '',
              route: { name: 'session.rename', sid: s.id }, parent: { name: 'session', sid: s.id } });
          }
        }, [glyph('edit', '')]),
        (rich && !isReadOnly()) ? removeBtn(s, 'cr-rail-remove') : null,
      ]);
      return h('div', {
        class: 'cr-rail-row' + (s.id === selectedId() ? ' cr-rail-row--selected' : '') +
          (rich ? ' cr-rail-row--rich' : '') + rowMods,
        tabindex: '0', role: 'button', title: titleAttr, 'aria-label': label, 'data-id': s.id,
        onclick: function () { openSession(s.id); },
        onkeydown: function (e) { if (e.key === 'Enter' && e.target === e.currentTarget) openSession(s.id); }
      }, [
        // GAP CLOSE ("the current/existing dashboard view is much cleaner,
        // increase the height and try to get the similar information"): this row
        // was ONE horizontal flex line -- dot, titlewrap, status, meta, actions
        // all on the same axis. `.cr-rail-meta` is `flex: 0 0 auto` (it never
        // shrinks), so the moment the project and source labels joined it, the
        // meta text claimed most of a ~290px rail and `.cr-rail-titlewrap`
        // (flex:1) collapsed to a couple of characters -- session titles
        // rendered as "A", "f.", "V", or vanished entirely. Restacked into the
        // classic sidebar's own two-block anatomy (app.js sessionRow: `.srow1`
        // carrying dot/title/badges/actions, then `.smeta` wrapping underneath),
        // so the title always gets the full row width and the metadata wraps
        // instead of competing with it. Same fields as before -- nothing was
        // dropped, only re-laid out.
        h('div', { class: 'cr-rail-r1' }, [
          dotClass ? dotEl(state, 'cr-rail-dot ' + dotClass) : h('span', { class: 'cr-rail-dot' }),
          s.unread ? h('span', { class: 'unread-mark', title: 'Unread', 'aria-label': 'Unread' }) : null,
          h('span', { class: 'cr-rail-title' + (s.agent ? ' cr-rail-title--agent' : '') }, titleChildren),
          // The badge has a THIRD kind, 'failing'. Without it a live session whose
          // last command failed fell into the else-branch and reported "done" with
          // a green check, while the board painted the same session red and said
          // "fail: <cmd>" at the same instant. Glyph is the one the board's failing
          // tile already uses (stateIcon('failing') -> 'x') and the tooltip is the
          // board's own stateWord('failing', s), so the two views phrase the one
          // fact identically rather than inventing a second wording.
          statusKind ? h('span', {
            class: 'cr-rail-status cr-rail-status--' + statusKind,
            title: statusKind === 'waiting'
              ? 'waiting for your answer \u2014 respond in the session'
              : (statusKind === 'failing' ? stateWord('failing', s) : 'completed its last run'),
          }, [glyph(statusKind === 'waiting' ? 'hourglass' : (statusKind === 'failing' ? 'x' : 'check'), ''),
              ' ' + (statusKind === 'waiting' ? 'answer' : (statusKind === 'failing' ? 'fail' : 'done'))]) : null,
          flagBadge,
          noteBadge,
          // classic keeps its re-run badge on the title line too
          // (app.js: `.agentbadge.runs`), not buried in the meta text.
          s._runs > 1 ? h('span', {
            class: 'cr-rail-badge cr-rail-badge--runs',
            title: 'ran ' + s._runs + '\u00d7 \u2014 collapsed; opens the latest',
          }, ['\u00d7' + s._runs]) : null,
          actions,
        ]),
        headlineEl(s.headline, 'cr-rail-hl'),
        h('span', { class: 'cr-rail-meta' },
          // The project name and source label are the classic sidebar's own meta
          // line (app.js sessionRow's `bits`); `agentChip` leads, matching
          // classic's own "Agent \u00b7 " lead-in.
          agentChip
            .concat(todoLabel ? [todoLabel + ' \u00b7 '] : [])
            .concat(projLabel ? [projLabel + ' \u00b7 '] : [])
            .concat(srcLabelText ? [srcLabelText + ' \u00b7 '] : [])
            .concat(railRowMeta(s, now))
            // classic's own `kidchip` -- the count of agent sessions THIS one
            // spawned, with the live share ahead of it. The rail buckets agent
            // sessions under collapsible "Agents" headers rather than nesting
            // them under the parent, so without this the parent row said nothing
            // at all about how many it owns. Reaches the Sessions destination
            // too: that view renders through this same railRow().
            // ponytail: display only -- clicking it cannot expand that session's
            // bucket, because the bucket is keyed by GROUP, not by parent id, and
            // railAgentParentIds has no group key to hand it. Wire it up if
            // jumping to the bucket turns out to be what people reach for.
            .concat(kidChip)),
        // The directory/model line keeps its own row beneath the meta line --
        // it is control-room-only detail classic never had, and stacking it
        // here is what stops it competing with the title for width.
        (dirLine || s.model_label || s.wrapper) ? h('span', { class: 'cr-rail-dir' }, [dirLine, modelChip(s), wrapChip(s)]) : null,
        rich ? railRichProgress(s) : null,
      ]);
    }

    // GAP CLOSE (rail parity): classic's togglePin() (app.js) POSTs the
    // existing /api/pin route directly from its sidebar module — no bus
    // event/bridge exists for it (unlike cr:rename, which cr_dialogs.js +
    // ext_cr_boot.js already wire end-to-end). Adding a NEW 'cr:pin-toggle'
    // bridge would mean editing ext_cr_boot.js, which is outside this file's
    // ownership for this task — so this calls the SAME already-shipped
    // /api/pin route directly, exactly like this file already does for
    // /api/search (see doSearch below); optimistic local update + re-render
    // (rail/board/triage all read `pinned` off the same session objects) so
    // the toggle reflects immediately rather than waiting on the next 2s poll.
    function toggleSessionPin(id) {
      var s = null;
      (lastState.sessions || []).some(function (x) { if (x.id === id) { s = x; return true; } return false; });
      if (!s || typeof fetch !== 'function') return;
      var next = !s.pinned;
      fetch('/api/pin', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session: id, pinned: next }),
      }).then(function (r) { return r.ok; }).then(function (ok) {
        if (!ok) return;
        s.pinned = next;
        renderRail(lastState);
        renderBoard(lastState);
        renderTriage(lastState);
      });
    }

    // -- remove / restore (sticky; POST /api/hide, server owns hidden.json) ------
    function postHidden(id, hidden) {
      if (typeof fetch !== 'function') return Promise.resolve(false);
      return fetch('/api/hide', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session: id, hidden: hidden }),
      }).then(function (r) { return r.ok; }, function () { return false; }).then(function (ok) {
        if (!ok) {
          ctx && ctx.emit && ctx.emit('notify', { title: 'Couldn\u2019t update the session.', icon: 'alert', iconClass: 'tn-emo-a' });
          return false;
        }
        // Flip the SOURCE search array; decorateSearchHits rebuilds copies every render.
        (sessionsSearchResults || []).forEach(function (r) { if (r.id === id) r.hidden = hidden; });
        if (hidden) { if (removedStack.indexOf(id) < 0) removedStack.push(id); }
        else removedStack = removedStack.filter(function (x) { return x !== id; });
        update(lastState);   // update() filters by removedStack and re-renders rail/triage/board/sessions
        if (typeof loadSide === 'function') loadSide();   // refresh app.js `sessions` too (best effort)
        return true;
      });
    }
    function removeSession(s) {
      postHidden(s.id, true).then(function (ok) {
        if (!ok) return;
        ctx && ctx.emit && ctx.emit('notify', {
          title: 'Session removed \u00b7 \u2318Z / Ctrl+Z to undo',
          actionLabel: 'Undo',
          onAction: function () { postHidden(s.id, false); },
        });
      });
    }
    function undoLastRemove() {          // returns true iff it acted
      var id = removedStack.pop();
      if (!id) return false;
      postHidden(id, false).then(function (ok) { if (!ok) removedStack.push(id); });
      return true;
    }
    function isReadOnly() { return !!(ctx && typeof ctx.readOnly === 'function' && ctx.readOnly()); }
    function removeBtn(s, cls) {
      var restore = !!s.hidden;
      var label = restore ? 'Restore to dashboard' : 'Remove from dashboard (log is kept)';
      return h('button', {
        class: cls, type: 'button', 'data-act': restore ? 'restore' : 'remove',
        title: label, 'aria-label': label,
        onclick: function (e) { e.stopPropagation(); if (restore) postHidden(s.id, false); else removeSession(s); }
      }, [glyph(restore ? 'return' : 'x', '')]);
    }
    // Never steal Cmd/Ctrl+Z from a text field or a terminal: in a PTY, Ctrl+Z is SIGTSTP.
    var UNDO_BLOCK_SEL = '#cr-term-root, #vtmodal, #vtmgrmodal, .vtpane, .xterm';
    function isUndoBlockedTarget(t) {
      if (!t) return false;
      var tag = t.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t.isContentEditable) return true;
      return !!(typeof t.closest === 'function' && t.closest(UNDO_BLOCK_SEL));
    }
    function bindUndoKey() {
      document.addEventListener('keydown', function (e) {
        if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.repeat) return;
        if (e.key !== 'z' && e.key !== 'Z') return;
        if (!root || !root.isConnected) return;
        var nr = document.getElementById('nextRoot');
        if (nr && nr.hidden) return;                 // Control Room not the visible mode
        if (document.querySelector('.cr-dialog-layer[aria-hidden="false"]')) return;   // a CR dialog is open
        if (isUndoBlockedTarget(e.target)) return;
        if (!undoLastRemove()) return;               // empty stack: browser default passes through
        e.preventDefault();
      });
    }

    // Opens the session, then its agent map (the map fills in on the next poll tick).
    function openMap(ctxArg, s) {
      openSession(s.id);
      if (ctxArg && typeof ctxArg.dialog === 'function') {
        ctxArg.dialog('agent-map', {
          sessionId: s.id, session: null,
          onOpenSession: function (id) { if (ctxArg && typeof ctxArg.go === 'function') ctxArg.go('detail', id); },
          route: { name: 'session.agents', sid: s.id },
          parent: { name: 'session', sid: s.id }
        });
      }
    }

    function openSession(id) {
      closeRailOverlay();   // selecting a session closes the mobile overlay drawer, if open
      selectedSessionId = id;
      if (ctx && typeof ctx.go === 'function') ctx.go('detail', id);
    }

    // Header search and navigation use the same session-selection seam as the rail.
    function closeSearchLayers() {
      if (document.querySelector('.cr-dialog-layer[aria-hidden="false"]') && ctx && ctx.emit) ctx.emit('dialog:close');
      if (document.querySelector('.cr-term-overlay.is-open') && window.CR && window.CR.term && window.CR.term.close) window.CR.term.close();
    }
    function positionTopSearch() {
      if (!topSearchOpen || !els.topSearchInput || !els.topSearchPop || typeof els.topSearchInput.getBoundingClientRect !== 'function') return;
      var r = els.topSearchInput.getBoundingClientRect();
      var width = Math.min(Math.max(r.width || 0, 320), (window.innerWidth || 1024) - 16);
      els.topSearchPop.style.left = Math.max(8, Math.min(r.left, (window.innerWidth || 1024) - width - 8)) + 'px';
      els.topSearchPop.style.top = (r.bottom + 4) + 'px';
      els.topSearchPop.style.width = width + 'px';
    }
    function closeTopSearch() {
      topSearchOpen = false;
      if (!els.topSearchPop) return;
      els.topSearchPop.hidden = true;
      els.topSearchInput.setAttribute('aria-expanded', 'false');
      els.topSearch.classList.remove('cr-topsearch--float', 'is-open');
    }
    function openTopSearch() {
      topSearchOpen = true;
      els.topSearch.classList.add('is-open');
      els.topSearch.classList.toggle('cr-topsearch--float', !!document.querySelector('.cr-term-overlay.is-open, .cr-dialog-layer[aria-hidden="false"]'));
      renderTopSearch();
    }
    function markTerms(text, query) {
      var wrap = h('span'), original = String(text || ''), lower = original.toLowerCase();
      var terms = query.toLowerCase().split(/\s+/).filter(Boolean), pos = 0;
      while (pos < original.length) {
        var at = -1, len = 0;
        terms.forEach(function (term) { var i = lower.indexOf(term, pos); if (i >= 0 && (at < 0 || i < at)) { at = i; len = term.length; } });
        if (at < 0) { wrap.appendChild(document.createTextNode(original.slice(pos))); break; }
        if (at > pos) wrap.appendChild(document.createTextNode(original.slice(pos, at)));
        wrap.appendChild(h('mark', { class: 'cr-topsearch-mark' }, [original.slice(at, at + len)]));
        pos = at + len;
      }
      return wrap;
    }
    // One search: the Setup and Help index is served by CR.help (built from
    // GET /api/help + /api/help/state). The palette never re-derives content.
    function helpSearchRows(q) {
      if (!(window.CR && CR.help && typeof CR.help.search === 'function')) return [];
      try { return CR.help.search(q, { limit: 8 }) || []; } catch (e) { return []; }
    }
    function helpResultMeta(entry) {
      if (entry.kind === 'Setting') {
        return entry.key + ' = ' + entry.valueText +
          (entry.modified ? ' · Changed from default' : '');
      }
      if (entry.kind === 'Shortcut') return entry.value || entry.summary || '';
      if (entry.kind === 'Capability') return entry.where || entry.summary || '';
      return entry.summary || '';
    }
    function openHelpEntry(entry) {
      if (!entry) return;
      if (entry.action && entry.action.kind === 'config' && ctx && typeof ctx.emit === 'function') {
        ctx.emit('open:config', { section: entry.action.section });
        return;
      }
      if (!entry.href) return;
      if (window.UI && UI.route && typeof UI.route.goHref === 'function' && UI.route.goHref(entry.href)) {
        return;
      }
      if (window.CR && CR.help && typeof CR.help.route === 'function') CR.help.route();
    }
    function paletteRows(query) {
      var views = [
        {label: 'Board', run: function () { if (ctx && ctx.go) ctx.go('board'); }},
        {label: 'Sessions', run: function () { if (ctx && ctx.go) ctx.go('sessions'); }},
        {label: 'Insights', run: function () { if (ctx && ctx.go) ctx.go('insights'); }},
        {label: 'Plans', run: function () { if (ctx && ctx.go) ctx.go('plans'); }},
        {label: 'Terminals', run: function () { if (ctx && ctx.emit) ctx.emit('nav:terminals'); }},
        {label: 'Config', run: function () { if (ctx && ctx.emit) ctx.emit('open:config'); }}
      ];
      return views.filter(function (v) { return v.label.toLowerCase().indexOf(query.toLowerCase()) >= 0; });
    }
    function runTopSearchAction(index) {
      var action = topSearchActions[index];
      if (!action) return;
      closeTopSearch();
      closeSearchLayers();
      action();
    }
    function renderTopSearch() {
      if (!els.topSearchPop || !topSearchOpen) return;
      var pop = els.topSearchPop, q = String(searchQuery || '').trim();
      pop.innerHTML = '';
      topSearchActions = [];
      // `?` limits the palette to help; `>` to settings + actions. Both are
      // answered by CR.help.search, so sessions and views step aside.
      var prefix = q.charAt(0);
      var helpOnly = prefix === '?';
      var settingsOnly = prefix === '>';
      var limited = helpOnly || settingsOnly;
      var views = limited ? [] : paletteRows(q);
      if (views.length) pop.appendChild(h('div', {class: 'cr-topsearch-heading'}, ['Views']));
      views.forEach(function (view) {
        var idx = topSearchActions.push(view.run) - 1;
        pop.appendChild(h('button', {type: 'button', role: 'option', class: 'cr-topsearch-view',
          'aria-selected': String(idx === topSearchActive), onclick: function () { runTopSearchAction(idx); }}, [view.label]));
      });
      if (q && !limited) {
        var matching = sessionsSearchQuery === q;
        var hits = matching && sessionsSearchResults ? decorateSearchHits(sessionsSearchResults, lastState.sessions || []) : [];
        if (!matching || (sessionsSearchLoading && !hits.length)) {
          pop.appendChild(h('div', {class: 'cr-topsearch-empty'}, ['Searching…']));
        } else if (!hits.length) {
          pop.appendChild(h('div', {class: 'cr-topsearch-empty'}, ['No sessions match “' + q + '”.']));
        } else {
          pop.appendChild(h('div', {class: 'cr-topsearch-heading'}, ['Sessions']));
          hits.slice(0, 8).forEach(function (hit) {
            var idx = topSearchActions.push(function () { openSession(hit.id); }) - 1;
            var meta = [hit.project || '', hit.source ? toolLabel(hit.source) : 'source unavailable', ago((lastState.now || 0) - (hit.mtime || 0))].filter(Boolean).join(' · ');
            pop.appendChild(h('button', {type: 'button', role: 'option', class: 'cr-topsearch-hit', 'data-id': hit.id,
              'aria-selected': String(idx === topSearchActive), onclick: function () { runTopSearchAction(idx); }}, [
              markTerms(hit.title || hit.project || hit.id, q), h('small', {}, [meta]), markTerms(hit.snippet || '', q)
            ]));
          });
          var allIdx = topSearchActions.push(function () { sessionsPage = 0; if (ctx && ctx.go) ctx.go('sessions'); }) - 1;
          pop.appendChild(h('button', {type: 'button', role: 'option', class: 'cr-topsearch-all',
            'aria-selected': String(allIdx === topSearchActive), onclick: function () { runTopSearchAction(allIdx); }}, ['See all ' + hits.length + ' results →']));
        }
        if (matching && sessionsSearchTruncated) pop.appendChild(h('div', {class: 'cr-topsearch-empty'}, ['More results — refine your search.']));
        // The sessions row above keeps its old behaviour; this second row is
        // the way to the shared all-types page for the same query.
        var allTypesIdx = topSearchActions.push(function () {
          if (window.UI && UI.nav && typeof UI.nav.open === 'function') UI.nav.open('search', { q: q });
        }) - 1;
        pop.appendChild(h('button', {type: 'button', role: 'option',
          class: 'cr-topsearch-all cr-topsearch-alltypes',
          'aria-selected': String(allTypesIdx === topSearchActive),
          onclick: function () { runTopSearchAction(allTypesIdx); }}, ['All types →']));
      }
      if (q) {
        var helpRows = helpSearchRows(q);
        if (helpRows.length) {
          pop.appendChild(h('div', {class: 'cr-topsearch-heading'}, ['Setup and Help']));
          helpRows.forEach(function (entry) {
            var idx = topSearchActions.push(function () { openHelpEntry(entry); }) - 1;
            pop.appendChild(h('button', {type: 'button', role: 'option',
              class: 'cr-topsearch-hit cr-topsearch-help', 'data-kind': entry.kind,
              'aria-selected': String(idx === topSearchActive),
              onclick: function () { runTopSearchAction(idx); }}, [
              h('span', {class: 'cr-topsearch-kind'}, [entry.kind.toUpperCase()]),
              h('span', {class: 'cr-topsearch-help-title'}, [entry.title]),
              h('small', {class: 'cr-topsearch-help-meta'}, [helpResultMeta(entry)])
            ]));
          });
        } else if (limited) {
          pop.appendChild(h('div', {class: 'cr-topsearch-empty'}, [
            'No help matches “' + q.slice(1) + '”.'
          ]));
        }
      }
      if (topSearchActive >= topSearchActions.length) topSearchActive = topSearchActions.length - 1;
      pop.hidden = false;
      els.topSearchInput.setAttribute('aria-expanded', 'true');
      positionTopSearch();
    }
    function topSearchKey(e) {
      if (e.key === 'Escape') {
        e.preventDefault(); e.stopPropagation();
        uiState.set('query', ''); closeTopSearch(); els.topSearchInput.blur();
      } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (!topSearchOpen) openTopSearch();
        if (topSearchActions.length) topSearchActive = e.key === 'ArrowDown' ? Math.min(topSearchActions.length - 1, topSearchActive + 1) : Math.max(0, topSearchActive - 1);
        renderTopSearch();
      } else if (e.key === 'Enter' && topSearchOpen && topSearchActions.length) {
        e.preventDefault(); runTopSearchAction(topSearchActive < 0 ? 0 : topSearchActive);
      }
    }
    function bindSearchKey() {
      document.addEventListener('keydown', function (e) {
        if (!root || !root.isConnected || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey || (e.key !== 'k' && e.key !== 'K')) return;
        var nr = document.getElementById('nextRoot');
        if (!nr || nr.hidden) return;
        if (!e.metaKey && e.ctrlKey && e.target && typeof e.target.closest === 'function' && e.target.closest(UNDO_BLOCK_SEL)) return;
        e.preventDefault();
        if (e.stopPropagation) e.stopPropagation();
        openTopSearch(); els.topSearchInput.focus(); positionTopSearch();
      }, true);
      document.addEventListener('mousedown', function (e) {
        if (topSearchOpen && els.topSearch && !els.topSearch.contains(e.target)) closeTopSearch();
      });
      window.addEventListener('resize', positionTopSearch);
      window.addEventListener('scroll', positionTopSearch, true);
    }

    // -- top bar --------------------------------------------------------

    // Requirement 4 (active-destination state): reflects `lastTopLevelView`
    // ('board' | 'sessions' | 'insights' | 'plans') rather than `currentView`, so the pill you drilled
    // in FROM stays active while a session's detail view is open — decision 1
    // is that the detail view is reachable "from anywhere," so it isn't itself
    // a fourth destination. Terminals isn't a content-swap view (see buildTopBar
    // above) so it's left out of this active-state bookkeeping.
    function updateDestinationActive() {
      [['board', els.pillBoard], ['sessions', els.pillSessions], ['insights', els.pillInsights], ['plans', els.pillPlans]].forEach(function (pair) {
        var key = pair[0], btn = pair[1];
        if (!btn) return;
        var isActive = (lastTopLevelView === key);
        btn.classList.toggle('cr-pill--active', isActive);
        if (isActive) btn.setAttribute('aria-current', 'page'); else btn.removeAttribute('aria-current');
      });
    }

    // ALERTS MUTE PARITY (test_cr_topbar_layout.py's TestAlertsMuteRealRender):
    // classic's own bell (app.css `.bell`, index.html's #i-bell/#i-bell-off
    // symbols, app.js's setBell()) already has the ONE mute setting for the
    // whole app -- `soundOn` (a top-level `let` in app.js, backed by the
    // `soundOff` localStorage key), reachable here as a bare identifier
    // because page.py concatenates app.js ahead of every ext_*.js into ONE
    // <script> tag (ext_cr_dialogs.js's own sound toggle already reads
    // soundOn/toggleSound the same way -- confirmed by grepping it). This
    // paints the control room's "Alerts" button to match that SAME state --
    // never a second on/off store. Called (1) once at build time below, (2)
    // synchronously right after the button's own click handler emits
    // 'toggle:notifications' (boot.js's listener runs synchronously, so the
    // flip is observable immediately), and (3) once per poll from update()
    // so a mute flip made elsewhere (Config's own toggle, classic's bell)
    // reaches this button within one tick.
    function paintBell() {
      if (!els.bell) return;
      var muted = (typeof soundOn !== 'undefined') && !soundOn;
      els.bell.classList.toggle('is-muted', muted);
      var label = muted ? 'Alerts (muted)' : 'Alerts';
      els.bell.setAttribute('title', label);
      els.bell.setAttribute('aria-label', label);
      // Swap the glyph wherever ctx.icon can resolve one (the sprite has
      // 'bell-off' -- index.html). Colour/opacity (CSS's .is-muted rule)
      // are never the ONLY signal: title/aria-label always change too.
      var iconWrap = els.bellGlyph && els.bellGlyph.firstElementChild;
      if (iconWrap && ctx && typeof ctx.icon === 'function') {
        var svg = ctx.icon(muted ? 'bell-off' : 'bell');
        if (svg) iconWrap.innerHTML = svg;
      }
    }

    // Shared button primitive for the top bar's icon controls. The cr-*
    // class stays as the layout hook; UI.button supplies the primitive
    // semantics (type, aria-pressed, focus ring).
    function topIconButton(opts, kids) {
      var btn;
      if (window.UI && typeof window.UI.button === 'function') {
        btn = window.UI.button('', {
          kind: 'icon', class: opts.class, title: opts.title, onClick: opts.onclick
        });
      } else {
        btn = h('button', {
          class: opts.class, type: 'button', title: opts.title,
          'aria-label': opts.ariaLabel, onclick: opts.onclick
        });
      }
      if (opts.ariaLabel) btn.setAttribute('aria-label', opts.ariaLabel);
      if (opts.attrs) Object.keys(opts.attrs).forEach(function (k) {
        btn.setAttribute(k, opts.attrs[k]);
      });
      (kids || []).forEach(function (k) { if (k) btn.appendChild(k); });
      return btn;
    }

    function buildTopBar() {
      els.topbar.innerHTML = '';

      // GAP CLOSE (visible top-bar labels, user's own words, twice: "Get the
      // text beside the symbols/icons/emojis such that it's easily readable
      // to everyone like previously"): this control already had a title/
      // aria-label ("Collapse session rail" / kept dynamic below by
      // toggleRail's own updates) -- the ask is a VISIBLE word, not an
      // accessible name. Reuses the exact `.cr-topbar-label` pattern Config/
      // Help/New session already use below, so the SAME responsive rules
      // (ext_cr_board.css, the 1280-1439px and <=480px tiers) apply to it
      // automatically once those rule lists are extended (see that file).
      els.railToggleTop = h('button', {
        class: 'cr-rail-toggle', type: 'button',
        title: 'Collapse session rail', 'aria-label': 'Collapse session rail',
        onclick: toggleRail
      }, [icon('panel', '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>'),
          h('span', { class: 'cr-topbar-label' }, ['Sessions'])]);
      els.topbar.appendChild(els.railToggleTop);

      // The "Classic dashboard" back button was removed: the view is now picked in
      // Config → Interface → View (server-owned config.UI_VIEW), so there is no
      // per-session "way back" button in the top bar.
      els.topbar.appendChild(h('span', { class: 'cr-divider' }));

      // Three destinations (requirement 3: Board, Sessions, Terminals — the
      // Sessions pill was previously missing entirely). Board and Sessions are
      // real content-region views (ctx.go swaps els.viewBoard/els.viewSessions,
      // same mechanism session navigation already uses); Terminals keeps its
      // existing behaviour (opens the terminals-manage overlay via cr_term.js,
      // not a content swap — that pattern predates this fix and isn't changed
      // here). Same pill markup/class for all three; only Board/Sessions get
      // the active/aria-current treatment, via updateDestinationActive below.
      els.pillBoard = h('button', {
        class: 'cr-pill', type: 'button',
        onclick: function () { ctx && ctx.go && ctx.go('board'); }
      }, ['Board']);
      els.pillSessions = h('button', {
        class: 'cr-pill', type: 'button',
        onclick: openSessionsDestination
      }, ['Sessions']);
      els.terminalsPill = h('button', {
        class: 'cr-pill', type: 'button',
        onclick: function () { ctx && ctx.emit && ctx.emit('nav:terminals'); }
      }, ['Terminals', h('span', { class: 'cr-pill-count' }, [''])]);
      els.pillInsights = h('button', {class: 'cr-pill', type: 'button', onclick: function () { if (ctx && ctx.go) ctx.go('insights'); }}, ['Insights']);
      // Plans: the cross-session plans + artifacts total, from the server
      // (/api/plans/counts). The number is never summed here; while the
      // artifact index is still building the pill shows the plans-only count
      // with an "indexing" marker (see refreshPlansCounts).
      els.pillPlansDot = h('span', { class: 'cr-pill-indexing' }, [UI.dot('working', { class: 'cr-pill-indexing-dot' })]);
      els.pillPlansDot.hidden = true;
      els.pillPlans = h('button', {
        class: 'cr-pill', type: 'button',
        onclick: function () { if (ctx && ctx.go) ctx.go('plans'); }
      }, ['Plans', els.pillPlansDot, h('span', { class: 'cr-pill-count' }, [''])]);
      var pills = h('div', { class: 'cr-dest-pills' }, [els.pillBoard, els.pillSessions, els.terminalsPill, els.pillInsights, els.pillPlans]);
      els.topbar.appendChild(pills);
      updateDestinationActive();

      els.topbar.appendChild(h('span', { class: 'cr-topbar-spacer' }));
      var topSearchAttrs = {id: 'cr-topsearch-input', role: 'combobox', 'aria-autocomplete': 'list',
        'aria-controls': 'cr-topsearch-list', 'aria-expanded': 'false', autocomplete: 'off'};
      if (window.UI && typeof window.UI.input === 'function') {
        els.topSearchInput = window.UI.input({
          kind: 'search', class: 'cr-topsearch-input', placeholder: 'Search sessions',
          ariaLabel: 'Search every session',
          onInput: function (value) { topSearchActive = -1; uiState.set('query', value); openTopSearch(); }
        });
        Object.keys(topSearchAttrs).forEach(function (k) {
          els.topSearchInput.setAttribute(k, topSearchAttrs[k]);
        });
        els.topSearchInput.addEventListener('focus', openTopSearch);
        els.topSearchInput.addEventListener('keydown', topSearchKey);
      } else {
        els.topSearchInput = h('input', {
          type: 'search', id: 'cr-topsearch-input', placeholder: 'Search sessions',
          'aria-label': 'Search every session', role: 'combobox', 'aria-autocomplete': 'list',
          'aria-controls': 'cr-topsearch-list', 'aria-expanded': 'false', autocomplete: 'off',
          onfocus: openTopSearch, onkeydown: topSearchKey,
          oninput: function (e) { topSearchActive = -1; uiState.set('query', e.target.value); openTopSearch(); }
        });
      }
      els.topSearchInput.value = searchQuery;
      els.topSearchPop = h('div', {class: 'cr-topsearch-pop', id: 'cr-topsearch-list', role: 'listbox'});
      els.topSearchPop.hidden = true;
      els.topSearch = h('div', {class: 'cr-topsearch', role: 'search'}, [
        h('button', {type: 'button', class: 'cr-topsearch-icon', 'aria-label': 'Open search',
          onclick: function () { openTopSearch(); els.topSearchInput.focus(); positionTopSearch(); }},
          [icon('search', '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>')]),
        els.topSearchInput, h('kbd', {}, ['⌘K']), els.topSearchPop
      ]);
      els.topbar.appendChild(els.topSearch);
      els.topbar.addEventListener('scroll', positionTopSearch);

      // GAP CLOSE (visible top-bar labels): read as a bare number before --
      // "🚩 0" has no noun. "Flags" rides a `.cr-topbar-label` span BETWEEN the
      // glyph and the count so `update()`'s `els.flagCountBtn.lastChild.
      // textContent = ' ' + flagTotal` (below) keeps updating the SAME last
      // child (the plain count text node) untouched -- the label is a new
      // MIDDLE child, never the thing that mutates.
      els.flagCountBtn = h('button', {
        class: 'cr-flagcount', type: 'button', title: 'Open the flag list', 'aria-label': 'Open the flag list',
        onclick: function () { ctx && ctx.emit && ctx.emit('open:flags'); }
      }, [glyph('flag', 'tn-emo-f'), h('span', { class: 'cr-topbar-label' }, ['Flags ']), '0']);
      // COUNT SLOT PARITY (test_cr_topbar_layout.py): Flags must render its
      // trailing count through the SAME `.cr-pill-count` slot the Terminals
      // pill uses (ext_cr_board.css .cr-pill-count / :empty), not the bare
      // digit text node the h() call above still seeds it with -- that
      // literal '0' text node is kept ONLY so the pinned source string in
      // test_cr_rail_toggle.py's test_flagcount_carries_a_flags_label_
      // before_the_count stays byte-for-byte intact. Swap it for a real
      // count-slot span right here, seeded with the same '0' digit (never
      // built empty, so ext_cr_board.css's `:empty { display: none; }` rule
      // never collapses it at construction time).
      els.flagCountBtn.removeChild(els.flagCountBtn.lastChild);
      els.flagCountBtn.appendChild(h('span', { class: 'cr-pill-count' }, ['0']));
      els.topbar.appendChild(els.flagCountBtn);

      // GAP CLOSE (visible top-bar labels): this control had no visible text
      // at all before -- title/aria-label carried "Notifications", but the
      // word itself never reached the screen. "Alerts" (shorter than
      // "Notifications") keeps the button compact next to Flags/Config/Help.
      // ALERTS MUTE PARITY (test_cr_topbar_layout.py): the button's own
      // glyph span is kept as `els.bellGlyph` so `paintBell()` (below) can
      // swap the icon markup inside it without rebuilding the button, and
      // the button itself is kept as `els.bell` so `paintBell()` can toggle
      // `.is-muted` and swap title/aria-label on it from anywhere (a click,
      // Config's own sound toggle, or the next poll).
      els.bellGlyph = glyph('bell', '');
      els.bell = h('button', {
        class: 'cr-bell', type: 'button', title: 'Notifications', 'aria-label': 'Notifications',
        onclick: function () { ctx && ctx.emit && ctx.emit('toggle:notifications'); paintBell(); }
      }, [els.bellGlyph, h('span', { class: 'cr-topbar-label' }, ['Alerts'])]);
      els.topbar.appendChild(els.bell);
      paintBell();

      // Refresh now: re-runs the shared loadSide()/poll() (app.js refreshNow) -- no fetch of its own.
      els.topbar.appendChild(topIconButton({
        class: 'cr-icon-btn cr-refresh', title: 'Refresh now (r)', ariaLabel: 'Refresh now',
        attrs: { 'data-refresh': '', 'aria-keyshortcuts': 'r' },
        onclick: function () { if (typeof refreshNow === 'function') refreshNow(); }
      }, [glyph('redo', ''), h('span', { class: 'cr-topbar-label' }, ['Refresh'])]));

      // BLOCKER 1: 'Config'/'Help' labels wrapped in `.cr-topbar-label` so the
      // phone-tier CSS can drop to icon-only — `title`/`aria-label` already
      // carry the full text so the accessible name is unaffected.
      els.topbar.appendChild(topIconButton({
        class: 'cr-icon-btn', title: 'Config', ariaLabel: 'Config',
        onclick: function () { ctx && ctx.emit && ctx.emit('open:config'); }
      }, [glyph('gear', ''), h('span', { class: 'cr-topbar-label' }, ['Config'])]));

      // Setup and Help (decision 4): the top-bar entry opens the whole screen.
      // The old Help dialog is retired; `?` opens the same screen in context.
      els.topbar.appendChild(topIconButton({
        class: 'cr-icon-btn cr-setup-help', title: 'Setup and Help', ariaLabel: 'Setup and Help',
        onclick: function () { ctx && ctx.emit && ctx.emit('open:help', {}); }
      }, [glyph('help', ''), h('span', { class: 'cr-topbar-label' }, ['Setup and Help'])]));

      buildThemeControl();

      // BLOCKER 1: 'New session' label wrapped in `.cr-topbar-label` so the
      // phone-tier CSS can drop to icon-only. `aria-label` is new — this
      // button previously had none, relying entirely on the (now hideable)
      // text node for its accessible name. `title` (doc 02: "icon-only
      // controls need a `title` and an `aria-label` sourced from the same
      // string") was missing entirely — added here, same text as aria-label.
      els.topbar.appendChild(h('button', {
        class: 'cr-newsession', type: 'button', title: 'New session', 'aria-label': 'New session',
        onclick: function () { ctx && ctx.emit && ctx.emit('session:new'); }
      }, [icon('spark', '<path d="M12 2l2 7h7l-5.5 4.5L17 21l-5-4-5 4 1.5-7.5L3 9h7z"/>'),
          h('span', { class: 'cr-topbar-label' }, ['New session'])]));
    }

    // BUG FIX (the "no way back to auto" complaint): AUTO used to render as a
    // static, unclickable <span> label — there was no control that ever set
    // the preference back to 'auto' directly. It is now a real third segment,
    // Auto · Light · Dark, in the SAME .cr-theme-seg/button/.is-on pattern the
    // Light/Dark pair already used — not a new pattern, just one more button
    // in the existing one. 01-foundations.md decision 3's own vocabulary
    // ('auto'|'light'|'dark') and its stated highlight rule are kept exactly:
    // while the preference is auto, Auto AND whichever side matches the
    // resolved theme both read "on" — this is deliberately not a
    // one-active-segment control.
    function buildThemeControl() {
      function pref() { return (ctx && ctx.theme && ctx.theme.get) ? ctx.theme.get() : 'auto'; }
      // BUG FIX: this used to snapshot `matchMedia(...).matches` ONCE at mount
      // time into a local `systemDark` var, so this control's own highlight
      // went stale the moment the OS scheme flipped while on auto — even
      // though #nextRoot's real data-theme value (driven by UI.theme.apply,
      // a live read) updated correctly. Delegating to
      // ctx.theme.resolved() (boot.js's real resolveTheme(), re-read fresh on
      // every call) means this button row can never disagree with the theme
      // actually applied to the page. The inline fallback below (same
      // formula) only matters if ctx wiring is ever missing entirely.
      function resolved() {
        if (ctx && ctx.theme && typeof ctx.theme.resolved === 'function') return ctx.theme.resolved();
        var p = pref();
        var sysDark = !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
        return (p === 'dark' || (p === 'auto' && sysDark)) ? 'dark' : 'light';
      }
      var wrap = h('div', { class: 'cr-theme' });
      var autoBtn, lightBtn, darkBtn, seg;
      if (window.UI && typeof window.UI.seg === 'function') {
        // Shared segmented control; .cr-theme-seg keeps the board's pill
        // geometry and the .is-on paint below keeps the auto/resolved rule.
        seg = window.UI.seg([
          { value: 'auto', label: 'Auto' },
          { value: 'light', label: 'Light' },
          { value: 'dark', label: 'Dark' }
        ], {
          size: 'sm', role: 'toggle', value: pref(), class: 'cr-theme-seg',
          onChange: function (v) { choose(v); }
        });
        var segKids = seg.children || [];
        autoBtn = segKids[0]; lightBtn = segKids[1]; darkBtn = segKids[2];
        if (autoBtn) autoBtn.title = 'Follow the system theme';
        if (lightBtn) lightBtn.title = 'Light theme';
        if (darkBtn) darkBtn.title = 'Dark theme';
      }
      // Isolated DOM harnesses may not expose UI.seg's child buttons; fall
      // back to the same three-button markup so the control still works.
      if (!autoBtn || !lightBtn || !darkBtn) {
        autoBtn = h('button', { type: 'button', title: 'Follow the system theme' }, ['Auto']);
        lightBtn = h('button', { type: 'button', title: 'Light theme' }, ['Light']);
        darkBtn = h('button', { type: 'button', title: 'Dark theme' }, ['Dark']);
        seg = h('div', { class: 'cr-theme-seg' }, [autoBtn, lightBtn, darkBtn]);
      }
      wrap.appendChild(seg);

      // Colour never carries meaning alone (01-foundations.md contrast
      // floor): `.is-on` (shared, unchanged CSS) paints a raised background +
      // shadow, not just a colour swap, and aria-pressed carries the same
      // state to assistive tech.
      function paint() {
        var r = resolved(), p = pref(), isAuto = (p === 'auto');
        autoBtn.classList.toggle('is-on', isAuto);
        autoBtn.setAttribute('aria-pressed', isAuto ? 'true' : 'false');
        lightBtn.classList.toggle('is-on', r === 'light');
        lightBtn.setAttribute('aria-pressed', r === 'light' ? 'true' : 'false');
        darkBtn.classList.toggle('is-on', r === 'dark');
        darkBtn.setAttribute('aria-pressed', r === 'dark' ? 'true' : 'false');
      }
      // Each segment now just sets its own value directly — Auto being a
      // real, always-present button makes the old "click the already-active
      // side again to fall back to auto" gesture unnecessary (and, with a
      // real Auto button now on screen, actually surprising: clicking Dark
      // while on Dark should stay Dark, not bounce to auto).
      function choose(v) {
        if (ctx && ctx.theme && ctx.theme.set) ctx.theme.set(v);
        paint();
      }
      autoBtn.addEventListener('click', function () { choose('auto'); });
      lightBtn.addEventListener('click', function () { choose('light'); });
      darkBtn.addEventListener('click', function () { choose('dark'); });
      paint();
      els.topbar.appendChild(wrap);
      els.themeRepaint = paint;
    }

    // -- triage strip -----------------------------------------------------

    function buildTriageShell() {
      els.triage.innerHTML = '';
      function cell(key, label) {
        var btn = h('button', {
          class: 'cr-triage-cell cr-triage-cell--' + key, type: 'button',
          onclick: function () { setFilter(key); }
        }, [
          h('span', { class: 'cr-triage-count' }, ['0']),
          h('span', { class: 'cr-triage-label' }, [label]),
        ]);
        els.triage.appendChild(btn);
        els['triageCell_' + key] = btn;
        els['triageCount_' + key] = btn.querySelector('.cr-triage-count');
        return btn;
      }
      cell('awaiting', 'WAITING ON YOU');
      cell('working', 'WORKING');
      cell('flagged', 'FLAGGED');
      cell('pinned', 'PINNED');

      els.histWrap = h('div', { class: 'cr-triage-hist' }, [
        (els.histBars = h('div', {
          class: 'cr-triage-hist-bars', role: 'img', 'aria-label': 'Activity, last hour: peak 0 events per minute'
        })),
        h('div', { class: 'cr-triage-hist-foot' }, [
          h('span', {}, ['Activity · last hour']),
          h('span', {}, ['events / min']),
        ]),
      ]);
      els.triage.appendChild(els.histWrap);
    }

    function setFilter(key) {
      var next = (activeFilter === key) ? null : key;
      // TASK 2 / the user's ruling: the show-all expansion lasts only "until you switch away"
      // — switching triage tabs (including clearing back to the unfiltered view) drops it.
      // uiState.set() no-ops when showAll is already false, so this is a real write (and
      // render) only on the rare tab-switch that happens while showAll was actually on.
      uiState.set('showAll', false);
      // Write THROUGH uiState — the 'filter' subscriber (mount()) mirrors activeFilter back
      // and re-renders the triage strip + board; no direct render call needed here.
      uiState.set('filter', next);
    }

    function renderTriage(state) {
      var sessions = state.sessions || [], now = state.now;
      var counts = triageCounts(sessions, now);
      ['awaiting', 'working', 'flagged', 'pinned'].forEach(function (key) {
        els['triageCount_' + key].textContent = String(counts[key]);
        els['triageCell_' + key].classList.toggle('cr-triage-cell--active', activeFilter === key);
        // TASK 2(b): a 0-count cell has nothing for a click to reveal — dim it so it
        // reads as inert. Still a real, focusable, clickable <button> (no `disabled`):
        // see ext_cr_board.css for the active-beats-empty specificity.
        els['triageCell_' + key].classList.toggle('cr-triage-cell--empty', counts[key] === 0);
      });

      var hist = activityHistogram(sessions, now);
      els.histBars.innerHTML = '';
      var n = hist.bins.length;
      // Round-5 drift (decision 4c): 5a's own histogram bands its LAST SIX
      // bars through a gradient, only the final bar glowing — replacing the
      // doc's simpler 3-tier-over-last-3 this used to implement. Bar count
      // (18, unchanged) and glow-on-last (unchanged) stand; only the colour
      // assignment for the last six changes.
      //
      // Extracted directly from the prototype HTML (grep-verified, not
      // guessed): its 15-bar board histogram colours its last six bars
      // stone-3(×1) -> wheat-3(×2) -> wheat-4(×2) -> wheat-5(×1, glowing),
      // with plain gray-3 on everything older. But `--ads-wheat-3` and
      // `--ads-wheat-4` are never actually DEFINED anywhere in that 617KB
      // file (only `--ads-gray-3`, `--ads-stone-3`, `--ads-wheat-5`, and
      // `--ads-wheat-8` are) — two of the five named bands are themselves
      // broken references in the source artboard, so they can't be copied
      // literally. This reproduces the INTENT (a 4-stop ramp from neutral to
      // the existing gold glow colour across the same 1-2-2-1 split over the
      // last six bars) using four tokens that already exist in this app's own
      // palette, per the "never raw hex where a token exists" rule:
      // --line-default (stone-3 analog) -> --line-strong (wheat-3 analog) ->
      // --line-agent (wheat-4 analog, still gold-family but distinct from the
      // final glow colour) -> --state-thinking (wheat-5, the pre-existing
      // final-bar colour+glow, unchanged from before this fix).
      // The bars are a UI.spark (bars) primitive; the recency ramp and the
      // 4..30px heights stay board-local (the spark's default series colours
      // and percentage heights are overridden per bar below).
      var barRoot = null;
      if (window.UI && typeof window.UI.spark === 'function') {
        barRoot = window.UI.spark(hist.bins, { kind: 'bars' });
        els.histBars.appendChild(barRoot);
      }
      hist.bins.forEach(function (v, i) {
        var fromEnd = n - 1 - i;   // 0 = last (newest) bar
        var h1 = 4 + (hist.peak ? Math.round((v / hist.peak) * 26) : 0);
        var bar;
        if (barRoot) {
          bar = barRoot.children[i];
          if (!bar) return;
          bar.className = (bar.className ? bar.className + ' ' : '') + 'cr-hist-bar';
          bar.style.height = h1 + 'px';
        } else {
          bar = h('span', { class: 'cr-hist-bar', style: 'height:' + h1 + 'px' });
          els.histBars.appendChild(bar);
        }
        if (fromEnd === 5) bar.style.background = 'var(--line-default)';
        else if (fromEnd === 4 || fromEnd === 3) bar.style.background = 'var(--line-strong)';
        else if (fromEnd === 2 || fromEnd === 1) bar.style.background = 'var(--line-agent)';
        else if (fromEnd === 0) bar.style.background = 'var(--state-thinking)';
        if (fromEnd === 0) bar.classList.add('is-glow');
      });
      els.histBars.setAttribute('aria-label', 'Activity, last hour: peak ' + hist.peak + ' events per minute');
    }

    // -- board --------------------------------------------------------------

    // TASK 2(a)/2(c): "0 waiting, click it, get the same generic 'Nothing
    // matches that filter right now.'" reads as a broken control, not a
    // correct empty triage bucket. One mapping, keyed by the same filter key
    // `tileMatches`/`setFilter` already use, serves BOTH the board's empty
    // state (renderBoard, below) and the cap footer's empty-filter sentence
    // (renderCapFooter, below) — one wording, two call sites, no if-ladder at
    // either. NOT reusing buildTriageShell's cell labels ('WAITING ON YOU' /
    // 'WORKING' / …): those are terse uppercase noun labels for the strip
    // itself, not sentences — forcing them into "Nothing is WAITING ON YOU
    // right now." would read worse, not DRYer, so this is a small dedicated
    // map next to them instead of a fork of the same string.
    var BOARD_EMPTY_COPY = {
      awaiting: 'Nothing is waiting on you right now.',
      working: 'Nothing is working right now.',
      flagged: 'No sessions have open flags.',
      pinned: 'No sessions are pinned.'
    };

    function tileId(t) { return t.kind === 'session' ? t.session.id : t.kind === 'pending' ? 'pending' : 'group:' + t.group; }

    // NOTE: the old in-closure passesFilter(t, now) is gone — its logic is now
    // the module-level tileMatches() above, which boardTiles() calls directly
    // BEFORE its cap slice (the actual bug fix: a filtered view used to filter
    // an already-capped list). There is exactly one implementation left.

    // The board's first screen is the attention-ranked boardTiles() order;
    // everything after it is one recency feed: the polled rows first (they
    // are already newest-first), then the /api/list/page rows fetched as the
    // user scrolls. Agent-group tiles are a first-screen concept, so the
    // recency feed is individual sessions only. `seen` is the one dedupe
    // point for this render; boardExtraIds is the page-lifetime one.
    function boardFeed(sessions, now) {
      var ranked = boardTiles(sessions, now, activeFilter, true);
      var initial = boardTileCap();
      var first = ranked.slice(0, initial);
      var seen = {};
      first.forEach(function (t) {
        if (t.kind === 'session') seen[t.session.id] = true;
        else if (t.sessions) t.sessions.forEach(function (s) { seen[s.id] = true; });
      });
      var rest = [];
      function consider(s) {
        if (!s || !s.id || seen[s.id] || removedStack.indexOf(s.id) >= 0) return;
        var tile = { kind: 'session', session: s, state: sessionState(s, now) };
        if (activeFilter && !tileMatches(tile, activeFilter, now)) return;
        seen[s.id] = true;
        rest.push(tile);
      }
      (sessions || []).filter(function (s) { return !isGroupedAgent(s); })
        .slice().sort(function (a, b) { return (b.mtime || 0) - (a.mtime || 0); })
        .forEach(consider);
      // A filtered view cannot ask the server for more matches (list_page has
      // no filter parameter), so it only pages the polled window.
      if (!activeFilter) boardExtra.forEach(consider);
      return { first: first, rest: rest, total: ranked.total, matched: ranked.length };
    }

    function visibleBoardTiles() {
      var feed = boardFeed(lastState.sessions || [], lastState.now);
      var initial = boardTileCap();
      var shownTarget = boardShown > 0 ? boardShown : initial;
      var restCount = Math.max(0, Math.min(feed.rest.length, shownTarget - initial));
      return feed.first.concat(feed.rest.slice(0, restCount));
    }

    // One loader for the board and the Sessions destination. The first call
    // starts at offset 0 of the server's OLDER set (Claude fs[200:] -- the
    // polled window is not a prefix of that set, so its length is not a
    // cursor); later calls follow the server's `next` offset. Rows are deduped
    // into the page-lifetime map, so a poll that reshuffles the 200-row window
    // can never append a duplicate.
    function ensureOlderRows(cb) {
      cb = cb || function () {};
      if (boardExtraLoading) return;
      if (boardExtraStarted && boardExtraNext == null) { cb(); return; }
      if (!boardExtraStarted && !boardHasMoreRows()) {
        // The server said there is no older set (X-List-More absent/0).
        boardExhausted = true;
        cb();
        return;
      }
      var offset = boardExtraStarted ? boardExtraNext : 0;
      if (offset == null) { cb(); return; }
      boardExtraLoading = true;
      fetch('/api/list/page?offset=' + encodeURIComponent(offset) + '&limit=' + boardPageStep())
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .then(function (data) {
          boardExtraLoading = false;
          boardExtraStarted = true;
          var rows = data && Array.isArray(data.rows) ? data.rows : [];
          if (data && typeof data.total === 'number') boardTotal = data.total;
          var added = 0;
          rows.forEach(function (s) {
            if (!s || !s.id || boardExtraIds[s.id]) return;
            boardExtraIds[s.id] = true;
            boardExtra.push(s);
            added++;
          });
          if (added) sessionsExhausted = false;
          boardExtraNext = (data && typeof data.next === 'number') ? data.next : null;
          if (boardExtraNext == null) boardExhausted = true;
          cb();
        })
        .catch(function () {
          boardExtraLoading = false;
          boardExtraStarted = true;
          boardExtraNext = null;
          boardExhausted = true;
          cb();
        });
    }

    function loadMoreBoard() {
      if (boardExtraLoading) return;
      var feed = boardFeed(lastState.sessions || [], lastState.now);
      var initial = boardTileCap();
      var shown = boardShown > 0 ? boardShown : initial;
      if (shown < initial + feed.rest.length) {
        boardShown = Math.min(initial + feed.rest.length, shown + boardPageStep());
        renderBoard(lastState);
        return;
      }
      if (activeFilter) { boardExhausted = true; renderBoard(lastState); return; }
      var before = feed.rest.length;
      ensureOlderRows(function () {
        var after = boardFeed(lastState.sessions || [], lastState.now);
        if (after.rest.length > before || boardExtraNext != null) {
          // New rows landed, or the server still has another page to walk.
          boardShown = shown + boardPageStep();
        } else {
          // No new rows and no next offset: the corpus is exhausted (the
          // boardTotal check alone would loop forever on deduped rows).
          boardExhausted = true;
        }
        renderBoard(lastState);
      });
    }

    function armBoardSentinel() {
      if (!els.boardSentinel || typeof IntersectionObserver !== 'function') return;
      if (boardObserver) { try { boardObserver.disconnect(); } catch (e) {} boardObserver = null; }
      els.boardSentinel.hidden = !!boardExhausted;
      if (boardExhausted) return;
      try {
        boardObserver = new IntersectionObserver(function (entries) {
          // The observer fires as soon as a freshly re-rendered sentinel is
          // observed; only a user who has actually scrolled may grow the board.
          (entries || []).forEach(function (en) {
            if (en && en.isIntersecting && els.boardScroll && els.boardScroll.scrollTop > 0) {
              loadMoreBoard();
            }
          });
        }, { root: els.boardScroll || null, rootMargin: '200px', threshold: 0 });
        boardObserver.observe(els.boardSentinel);
      } catch (e) { boardObserver = null; }
    }

    function maybeLoadMoreSessions() {
      if (sessionsSearchQuery || boardExtraLoading || sessionsExhausted) return;
      var total = sessionsTotalCount(sessionsWithExtras(lastState.sessions || []));
      var maxPage = Math.max(0, Math.ceil(total / sessionsPageSize) - 1);
      if (sessionsPage < maxPage) return;   // only at the end of the loaded list
      ensureOlderRows(function () {
        // Do NOT advance sessionsPage: the reader stays on the page they were
        // reading while the pager's page count grows by one.
        if (boardExtraNext == null) sessionsExhausted = true;
        renderSessionsView(lastState);
      });
    }

    function armSessionsSentinel() {
      if (!els.sessionsSentinel || typeof IntersectionObserver !== 'function') return;
      if (sessionsObserver) { try { sessionsObserver.disconnect(); } catch (e) {} sessionsObserver = null; }
      var show = !sessionsSearchQuery && !sessionsExhausted;
      els.sessionsSentinel.hidden = !show;
      if (!show) return;
      try {
        sessionsObserver = new IntersectionObserver(function (entries) {
          (entries || []).forEach(function (en) {
            if (!en || !en.isIntersecting) return;
            var el = els.sessionsList;
            // The observer re-fires on every poll render; only a scrolled list
            // (or one that does not overflow) may pull the next older page.
            if (el && (el.scrollTop > 0 || el.scrollHeight <= el.clientHeight)) {
              maybeLoadMoreSessions();
            }
          });
        }, { root: els.sessionsList || null, rootMargin: '200px', threshold: 0 });
        sessionsObserver.observe(els.sessionsSentinel);
      } catch (e) { sessionsObserver = null; }
    }

    function sessionsWithExtras(sessions) {
      var seen = {}, out = [];
      (sessions || []).forEach(function (s) {
        if (!s || !s.id || seen[s.id] || removedStack.indexOf(s.id) >= 0) return;
        seen[s.id] = true; out.push(s);
      });
      boardExtra.forEach(function (s) {
        if (!s || !s.id || seen[s.id] || removedStack.indexOf(s.id) >= 0) return;
        seen[s.id] = true; out.push(s);
      });
      return out;
    }

    function renderBoard(state) {
      var sessions = state.sessions || [], now = state.now;
      // The first screen keeps the attention RANK order; anything scrolled in
      // after it comes from the recency feed (see boardFeed).
      var feed = boardFeed(sessions, now);
      var initial = boardTileCap();
      var shownTarget = boardShown > 0 ? boardShown : initial;
      var restCount = Math.max(0, Math.min(feed.rest.length, shownTarget - initial));
      var tiles = feed.first.concat(feed.rest.slice(0, restCount));

      // A8: mirrors renderRail()'s / renderSessionsView()'s own scroll-position
      // preservation across a poll re-render — same pattern (snapshot scrollTop
      // of the actual overflow:auto container before clearing its content,
      // restore it after), not a second one. The board's scrolling element is
      // els.boardScroll (`.cr-board-scroll`, `overflow-y:auto` in
      // ext_cr_board.css) — a parent of els.board, the grid whose innerHTML
      // this function replaces — because els.board itself has no overflow of
      // its own. Doc 02's keyboard section calls re-render scroll/focus loss
      // "the single most likely regression."
      var scrollTop = paneScroll('board', els.boardScroll);

      var tsnap = termSplitSnapshot('board-hero:');
      els.board.innerHTML = '';
      // Pending-work card: prepended OUTSIDE boardTiles() so the cap and filters never see it.
      // Policy (show/title/summary) is the server's `card`; nothing is derived here.
      var pcard = state.pending && state.pending.card;
      if (pcard && pcard.show && !activeFilter) els.board.appendChild(pendingTile(pcard));
      if (!tiles.length) {
        // TASK 2(a): name the empty bucket instead of one generic sentence for every
        // filter — the no-filter copy ('Nothing needs you right now.') is untouched.
        var emptyCopy = activeFilter
          ? (BOARD_EMPTY_COPY[activeFilter] || 'Nothing matches that filter right now.')
          : 'Nothing needs you right now.';
        els.board.appendChild(h('div', { class: 'cr-board-empty' }, [emptyCopy]));
      } else {
        tiles.forEach(function (t) { els.board.appendChild(t.kind === 'session' ? sessionTile(t, now) : agentGroupTile(t, now)); });
      }

      if (focusedTileId) {
        var el = els.board.querySelector('[data-tile-id="' + cssEscape(focusedTileId) + '"]');
        if (el) el.focus();
      }
      termSplitRestore(tsnap);

      els.boardScroll.scrollTop = scrollTop;
      savePaneScroll('board', scrollTop);

      renderCapFooter(sessions, tiles, feed);
      armBoardSentinel();
    }

    function cssEscape(s) { return String(s).replace(/[^a-zA-Z0-9_-]/g, '\\$&'); }

    function tileBaseAttrs(t) {
      return {
        tabindex: '0', role: 'listitem', 'data-tile-id': tileId(t),
        onfocus: function () { focusedTileId = tileId(t); },
        onclick: function (e) {
          if (e.target.closest('button,a,input,select,textarea,[role=button],[role=menu]')) return;
          activateTile(t);
        },
        // Enter on a focused inner control (e.g. the Resume button) bubbles here; only the tile itself activates.
        onkeydown: function (e) { if (e.key === 'Enter' && e.target === e.currentTarget) activateTile(t); }
      };
    }

    // Single violet span2 tile for the shared pending-work card. The list modal is app.js's
    // openPendingList (guarded: absent in a build without it); it reads the report itself.
    function pendingTile(card) {
      var t = { kind: 'pending', card: card };
      var attrs = tileBaseAttrs(t);
      attrs.class = 'cr-tile cr-tile--pending cr-tile--span2 ui-card';
      attrs['data-kind'] = 'tile';
      attrs['data-density'] = 'compact';
      return h('div', attrs, [
        h('div', { class: 'cr-tile-title' }, [card.title || 'Pending work']),
        h('div', { class: 'cr-tile-line' }, [card.summary || '']),
        card.as_of ? h('div', { class: 'cr-tile-line' }, ['as of ' + card.as_of]) : null
      ]);
    }

    function activateTile(t) {
      if (t.kind === 'pending') {
        if (typeof openPendingList === 'function') openPendingList(typeof pendingCache !== 'undefined' ? pendingCache : null);
      } else if (t.kind === 'session') openSession(t.session.id);
      else ctx && ctx.emit && ctx.emit('rail:expandAgents', { group: t.group });
    }

    // BUG FIX: 01-foundations.md's state vocabulary (~line 169) bakes the flag
    // count into the word itself — "N flags open", singular "1 flag open" —
    // matching the exact pluralisation already used for the tile body line
    // (tileLine below). The static "Flagged" label carried no count.
    // 01-foundations.md's state table gives Failing's word as `"fail" + command
    // name` — rendered here as "fail: <command>" (colon-joined, matching the
    // "N flags open"/"Waiting on you · <age>" convention of always spelling the
    // dynamic part out in full, never a bare label). `s.fail_cmd` is the same
    // (currently unwired server-side, see sessionState()'s note) command-name
    // field that gates 'failing' in sessionState() in the first place, so this
    // branch is only ever reached when there's a real command name to show.
    function stateWord(state, s) {
      if (state === 'flagged') {
        var n = (s && s.open_flags) || 0;
        return n + ' flag' + (n === 1 ? '' : 's') + ' open';
      }
      if (state === 'failing') return 'fail: ' + (s && s.fail_cmd);
      return { awaiting: 'Waiting on you', working: 'Working', landed: 'Landed', idle: 'Idle' }[state] || state;
    }
    function stateIcon(state) {
      // Mirror ACTIVENESS_GROUP_ORDER's six states — sessionState() can return
      // 'idle' too, and an unmapped state used to fall through to ['', ''] which
      // rendered a dangling <use href="#i-"> on the tile.
      return { awaiting: ['hourglass', 'tn-emo-a'], working: ['working', ''], flagged: ['flag', 'tn-emo-f'], failing: ['x', 'tn-emo-f'], landed: ['check', 'tn-emo-d'], idle: ['clock', ''] }[state] || ['', ''];
    }

    function todoTicks(s) {
      // todo_total/todo_done/todo_current (the in-progress todo's TEXT) are
      // emitted by every provider's list() today — verified: providers/claude.py
      // (list_sessions()), providers/auggie.py (list_auggie()), providers/
      // augment_ext.py all call the same util.todo_summary(). todo_current_index
      // (0-based INT, or null when nothing is in progress) is that same
      // function's newest return value — the shared-seam field this fix
      // consumes for the current-tick highlight. Guarded below so a provider
      // that ever lacks it (or genuinely has nothing in progress) just renders
      // with no tick highlighted, never a crash.
      if (typeof s.todo_total !== 'number' || !s.todo_total) return null;
      var done = s.todo_done || 0, total = s.todo_total;
      var currentIndex = (typeof s.todo_current_index === 'number') ? s.todo_current_index : null;
      var currentLabel = s.todo_current || '';
      var ticks = h('div', {
        class: 'cr-tile-ticks', role: 'img',
        'aria-label': done + ' of ' + total + ' todos done',
        // NOTE: doc 02's todo-ticks section only specifies this count aria-label
        // ("7 of 11 todos done"); it never asks for the in-progress todo's own
        // text in the tile anatomy. Surfaced as a plain tooltip instead — it
        // doesn't touch the mandated aria-label, but the label text is free and
        // otherwise just gets dropped on the floor.
        title: currentLabel ? ('In progress: ' + currentLabel) : null
      });
      for (var i = 0; i < total; i++) {
        var cls = 'cr-tick';
        if (i < done) cls += ' cr-tick--done';
        else if (currentIndex !== null && i === currentIndex) cls += ' cr-tick--current';
        ticks.appendChild(h('span', { class: cls }));
      }
      return h('div', { class: 'cr-tile-todos' }, [ticks,
        h('span', { class: 'cr-tile-todocaption' }, [done + ' of ' + total])]);
    }

    // BUG FIX: pr_num/pr_url/pr_repo/pr_state (Claude-only today, empty for other
    // providers — registry.py's shared list dict) reached the SPA but had zero render
    // call sites. Doc 02's tile anatomy: a Landed tile shows "PR number if any" — quiet,
    // subordinate metadata, so a bare PR number (linked when pr_url exists), nothing at all
    // when pr_num is empty. Never a placeholder.
    //
    // Split pure decision (prInfo, exported below for tests/test_cr_logic.py) from DOM
    // building (tilePr) — same split boardTiles()/sessionTile() already use.
    function prInfo(s, state) {
      if (state !== 'landed' || !s.pr_num) return null;
      var label = '#' + s.pr_num;
      return {
        label: label,
        url: s.pr_url || null,
        title: (s.pr_repo ? s.pr_repo + ' ' : '') + label + (s.pr_state ? ' · ' + s.pr_state : '')
      };
    }
    function tilePr(s, state) {
      var info = prInfo(s, state);
      if (!info) return null;
      if (info.url) {
        return h('a', {
          class: 'cr-tile-pr', href: info.url, target: '_blank', rel: 'noopener', title: info.title,
          onclick: function (e) { e.stopPropagation(); }
        }, [info.label]);
      }
      return h('span', { class: 'cr-tile-pr', title: info.title }, [info.label]);
    }

    function tileHead(s, state, now) {
      var ew = stateIcon(state);
      // GAP CLOSE: flag_text (registry.py's list dict, s.flag_text) is the unresolved
      // flag's own text — the badge above already carries the COUNT (stateWord's "N
      // flags open"); the text rides the same `title` tooltip mechanism every other
      // tile/row metadatum already uses here (see attrs.title below, railRow's
      // titleAttr). null (no open flag) means no `title` attribute at all — h()
      // skips null/undefined attrs, so there's never a stray empty tooltip.
      // Extended (truncation follow-up) to 'failing': the tile's own text now
      // ellipsizes at width (ext_cr_board.css .cr-tile-state), so the full
      // fail_cmd string needs the same title-tooltip escape hatch flag_text
      // already had, or a long command name would be unrecoverably clipped.
      var flagTitle = (state === 'flagged' && s.flag_text) ? s.flag_text
        : (state === 'failing' && s.fail_cmd) ? stateWord(state, s) : null;
      var kids = [
        glyph(ew[0], ew[1]),
        h('span', { class: 'cr-tile-state', title: flagTitle }, [stateWord(state, s) + (state === 'awaiting' ? ' · ' + ago(now - (s.mtime || 0)) : '')]),
      ];
      if (s.unread) kids.push(h('span', { class: 'unread-mark', title: 'Unread', 'aria-label': 'Unread' }));
      if (s.pinned) kids.push(glyph('pin', '', 'Pinned'));
      var head = h('div', { class: 'cr-tile-head', 'data-state': state }, kids);
      if (state === 'working') {
        var dot = dotEl('working', 'cr-tile-dot is-working', true);
        head.insertBefore(dot, head.firstChild);
      }
      // NOTE: 01-foundations.md's state vocabulary bakes the age straight into the
      // "Waiting on you · <age>" word itself; 02's generic tile-anatomy trailing
      // "[age · tool]" would then repeat it for awaiting tiles specifically (the
      // bug this fixed — age was printed twice). The explicit per-state word text
      // wins: trailing meta drops the age for awaiting tiles and shows tool only,
      // every other state keeps the full "age · tool".
      var trailing = (state === 'awaiting') ? toolLabel(s.source)
        : (ago(now - (s.mtime || 0)) + ' · ' + toolLabel(s.source));
      head.appendChild(h('span', { class: 'cr-tile-meta' }, [trailing]));
      // Model marker: a small chip after the meta strip; absent when the model is unknown.
      var chip = modelChip(s);
      if (chip) head.appendChild(chip);   // appendChild(null) throws -- no model, no chip
      var wc = wrapChip(s);
      if (wc) head.appendChild(wc);
      return head;
    }

    // Decision 3 (revised): the session's NAME (unchanged fallback chain —
    // title -> project -> id fragment) plus the SPAWN DIRECTORY (shortDir() of
    // cwd, decisions 1/3 share the same helper), for every state except
    // 'awaiting' — the "waiting on you" hero/tile is left exactly as it was,
    // per the owner's explicit exception. Where there's no title, this falls
    // back honestly (project, then a short id fragment) rather than showing
    // nothing.
    function tileTitleText(s, state) {
      var name = s.title || s.project || (s.id ? s.id.slice(0, 8) : '(untitled)');
      if (state === 'awaiting') return name;
      var dir = shortDir(s.cwd || '');
      return dir ? (name + ' — ' + dir) : name;
    }

    // Decision 3 (revised): the tile's second line is `s.now_line` — a short
    // "what's happening right now" string a parallel change is adding to the
    // session-list shape — never the original prompt. This used to fall back
    // to `s.prompt` for every non-flagged state (see the removed NOTE that
    // used to sit here: "no live-narration line... prompt used as the best
    // available stand-in for the summary"); the owner explicitly does not
    // want that stand-in shown any more, so an empty/absent now_line now
    // means NO second line at all, never a silent fallback to the prompt.
    // Reconciled with the old flagged-only branch this replaces: flagged's
    // "N flag(s) open" text is already shown on the HEAD line (tileHead's own
    // stateWord()), so repeating it here was pure duplication — round-5's own
    // artboard confirms this: its flagged tile's head line already carries
    // "🚩 2 flags open · 6m" and its body line is a SEPARATE short status
    // phrase ("Pushed note stuck at 'queued'"), never a repeat of the flag
    // count. now_line covers exactly that role for every non-awaiting state,
    // flagged included.
    //
    // 'awaiting' (hero or plain) is untouched — the owner's explicit "leave
    // that state alone" exception — so it alone still shows the prompt.
    // Returns an ARRAY of elements (nulls allowed). With a server headline the headline leads and
    // today's structural line stays beneath it: the waiting question on an awaiting tile (unless
    // the headline already says it -- covers_needs), the live now_line otherwise (the server
    // already dropped a now_line that merely repeats the headline). No headline -> today's tile.
    function tileLine(s, state) {
      var hl = headlineEl(s.headline, 'cr-tile-line cr-tile-line--hl');
      // A plan awaiting review shows through the tile's tint (cr-tile--plan-awaiting) and the
      // server's now_line; the session's own question keeps this line.
      var nowLine = (typeof s.now_line === 'string') ? s.now_line.trim() : '';
      if (!hl) {
        if (state === 'awaiting') return [h('div', { class: 'cr-tile-line' }, [s.needs || s.prompt || nowLine])];
        // no now_line -> no second line at all, never s.prompt
        return [nowLine ? h('div', { class: 'cr-tile-line cr-tile-line--now' }, [nowLine]) : null];
      }
      var sub = (state === 'awaiting')
        ? ((s.needs && !s.headline.covers_needs) ? '⧖ ' + s.needs : '')
        : nowLine;
      return [hl, sub ? h('div', { class: 'cr-tile-line cr-tile-line--now' }, [sub]) : null];
    }

    // The server's headline as one element: pill (the detail header's own .crd-hl-band classes,
    // which apply under #nextRoot.cr) + inline md text with anchors unwrapped (a rail row / tile
    // is a single click+Enter target -- no inner tab stops). Renders; decides nothing. null -> null.
    function headlineEl(hl, cls) {
      if (!hl || !hl.text) return null;
      var pill = hl.label ? '<span class="crd-hl-band crd-hl-' + esc(hl.band || '') +
        (hl.state === 'failed' ? ' crd-hl-failed' : '') + '">' + esc(hl.label) + '</span> ' : '';
      var body = (typeof md === 'function' ? md(hl.text) : esc(hl.text)).replace(/<a href="[^"]*"[^>]*>([\s\S]*?)<\/a>(?:<button[^>]*\blnkcopy\b[^>]*>[^<]*<\/button>)?/g, '$1');
      return h('div', { class: cls, title: (hl.label ? hl.label + ' · ' : '') + hl.text, html: pill + body });
    }

    // Hero "Waiting on you" tile: the same Resume + caret split as the session header. Resume keeps
    // emitting 'session:resume' (in-app terminal); the caret menu adds Open terminal / Resume externally.
    function heroSplit(s, canResume) {
      var sp = termSplit({
        key: 'board-hero:' + s.id, primaryCls: 'cr-tile-action', caretCls: 'cr-tile-action', resumable: canResume,
        icons: { resume: icon('play', '<path d="M8 4.5l11.5 7.5L8 19.5z"/>') },
        titles: { resume: 'Resume this session to answer', open: 'Open a terminal to answer' }
      });
      function emit(name) {
        return function (e) {
          if (e && e.stopPropagation) e.stopPropagation();
          ctx && ctx.emit && ctx.emit(name, { id: s.id });
        };
      }
      var ext = termExtAllowed();
      termSplitSet(sp, { resumable: canResume, ext: ext === true });
      // Probe unresolved on first render: re-set the SAME node when it lands (no re-render needed).
      if (ext === null) termExtProbe().then(function () { termSplitSet(sp, { resumable: canResume, ext: termExtAllowed() === true }); });
      termSplitOn(sp, { resume: emit('session:resume'), resumeOn: function (e) { if (e && e.stopPropagation) e.stopPropagation(); ctx && ctx.emit && ctx.emit('session:resume', { id: s.id, forceWrapper: true }); }, open: emit('terminal:open'), external: emit('session:openExternal') });
      return sp;
    }

    function sessionTile(t, now) {
      var s = t.session, state = t.state;
      var cls = 'cr-tile cr-tile--' + state;
      if (s.plan && s.plan.status === 'awaiting') cls += ' cr-tile--plan-awaiting';
      // PINNED is orthogonal to `state` (a session is pinned AND working/idle/…), so it cannot
      // ride the state class above — it needs its own modifier. Without this the board had no
      // CSS hook for pinned at all: the pin glyph below is built with an empty class argument,
      // so a pinned tile was indistinguishable from an unpinned one while the triage cell and
      // the rail both marked it. Owner ruling: "the session markers/pinned … must be same in
      // both the UIs". Paired rule in ext_cr_board.css uses --state-pinned (both themes).
      if (s.pinned) cls += ' cr-tile--pinned';
      if (t.hero) cls += ' cr-tile--hero cr-tile--span2';
      // Doc 02 tile-anatomy table / 01-foundations.md ~line 271: EVERY 'Working'
      // tile gets the --line-agent border plus --glow-agent-soft + --shadow-raised
      // — unconditional, not gated on live background agents. (`.cr-tile--working`
      // in ext_cr_board.css now carries border+glow directly; the owner reversed
      // the prior "only when s.bg > 0" restriction that used to live here.)
      var attrs = tileBaseAttrs(t);
      attrs.class = cls + ' ui-card';
      attrs['data-kind'] = 'tile';
      attrs['data-density'] = 'compact';
      attrs.title = (s.prompt || s.title || '(no prompt)') + '\n' + (s.cwd || '') +
        (s.model ? '\nModel: ' + s.model : '');

      // Awaiting Claude tiles (server flag `resumable`) get Resume — the SAME 'session:resume'
      // (in-app terminal) the session header's Resume emits, so both behave alike; read-only
      // viewers get no write control at all. Other awaiting tiles keep the old button.
      var readOnly = !!(ctx && typeof ctx.readOnly === 'function' && ctx.readOnly());
      var canResume = state === 'awaiting' && !!s.resumable && !readOnly;
      var head = tileHead(s, state, now);
      if (canResume && !t.hero) {
        head.appendChild(h('button', {
          class: 'cr-tile-resume', type: 'button', 'data-act': 'resume',
          title: 'Resume this session to answer', 'aria-label': 'Resume this session to answer',
          onclick: function (e) { e.stopPropagation(); ctx && ctx.emit && ctx.emit('session:resume', { id: s.id }); }
        }, [icon('play', '<path d="M8 4.5l11.5 7.5L8 19.5z"/>')]));
      }
      if (s.agent_map_n > 0) {
        head.appendChild(h('button', {
          class: 'cr-tile-map', type: 'button', 'data-act': 'agent-map',
          title: 'Open agent map', 'aria-label': 'Open agent map (' + s.agent_map_n + ' agent' + (s.agent_map_n === 1 ? '' : 's') + ')',
          onclick: function (e) { e.stopPropagation(); openMap(ctx, s); }
        }, [glyph('agent', '')]));
      }
      if (!readOnly) {
        head.appendChild(h('button', { class: 'cr-tile-map', type: 'button', title: 'Mark unread', 'aria-label': 'Mark unread',
          onclick: function (e) { if (typeof window.markSessionUnread === 'function') window.markSessionUnread(e, s.id); }
        }, [glyph('note', '')]));
        head.appendChild(removeBtn(s, 'cr-tile-map cr-tile-remove'));
      }
      var body = [
        head,
        h('div', { class: 'cr-tile-title' }, [tileTitleText(s, state)]),
      ];
      // Doc 02 tile-anatomy table: EVERY tile gets a "project · tool" sub-line
      // (mono 10.5px, muted) between the title and the live/summary line — not
      // just the hero. The owner reversed the prior round-5 "hero only" drift
      // (which had cited the artboard's three-div markup over the doc); the
      // doc wins now, restored to all states.
      body.push(h('div', { class: 'cr-tile-sub' }, [(s.project || '') + ' · ' + toolLabel(s.source)]));
      tileLine(s, state).forEach(function (el) { if (el) body.push(el); });
      var ticks = todoTicks(s);
      if (ticks) body.push(ticks);
      var pr = tilePr(s, state);
      if (pr) body.push(pr);

      if (t.hero) {
        // Item 1: 5a's hero splits HORIZONTALLY — the main column (head/title/
        // sub/line/ticks/pr, `body` above) at `flex:1` beside a `flex:0 0 124px`
        // side rail, separated by a vertical border-left — not a vertical stack.
        // `body` is wrapped in its own `.cr-tile-main` column so `.cr-tile-inner`
        // itself can switch to a row flex (ext_cr_board.css) with the sidebar as
        // a true sibling column, matching 5a's own two-column markup exactly.
        var main = h('div', { class: 'cr-tile-main' }, body);
        // NOTE: files/failing counts the doc's hero side-rail calls for
        // aren't in the list dict either; only `note_count` is available.
        // Rendered honestly with what exists rather than fabricating the
        // other two counters — REQUIRED ADDITION in the report.
        var sidebar = h('div', { class: 'cr-tile-sidebar' }, [
          h('div', { class: 'cr-tile-counts' }, [glyph('note', 'tn-emo-n'), noteTotal(s) + ' notes']),
          readOnly ? null : heroSplit(s, canResume),
        ]);
        var inner = h('div', { class: 'cr-tile-inner' }, [main, sidebar]);
        return h('div', attrs, [inner]);
      }
      return h('div', attrs, body);
    }

    // BUG FIX: doc 02's tile-anatomy table gives the Agent group tile's extras
    // as "`▸` + 🤖 + \"expand\"" — chevron FIRST, then the emoji, no invented
    // "Agent group" head label (that string appears in neither the doc nor the
    // prototype). The title line is plain/secondary-coloured "Agents · <repo>"
    // with no duplicate 🤖 (the head already carries the one emoji), followed
    // by a real sentence describing the group — not "{n} running" — with
    // "expand" as its own trailing line.
    function agentGroupTile(t, now) {
      var attrs = tileBaseAttrs(t);
      attrs.class = 'cr-tile cr-tile--agentgroup ui-card';
      attrs['data-kind'] = 'tile';
      attrs['data-density'] = 'compact';
      attrs.title = 'Agents · ' + t.label;
      var total = t.sessions.length;
      var live = t.sessions.filter(function (s) { return sessionState(s, now) !== 'idle'; }).length;
      var sentence = total + ' background agent' + (total === 1 ? '' : 's') +
        ' running in ' + t.label + (live && live !== total ? ' (' + live + ' active now)' : '') + '.';
      return h('div', attrs, [
        h('div', { class: 'cr-tile-head' }, [
          icon('chevron', '<path d="M9 6l6 6-6 6"/>'),
          glyph('agent', ''),
        ]),
        h('div', { class: 'cr-tile-title cr-tile-title--agent' }, ['Agents · ' + t.label]),
        h('div', { class: 'cr-tile-line' }, [sentence]),
        h('div', { class: 'cr-tile-agentexpand' }, ['expand']),
      ]);
    }

    function renderCapFooter(sessions, tiles, feed) {
      els.capfooter.innerHTML = '';
      // Denominator honesty: unfiltered, the server's true total once a page
      // has reported it (else the polled window); filtered, the matched count
      // for this triage bucket. Never `sessions.length` for a filtered view.
      // boardTotal is the OLDER set's size (the poll is not part of it), so
      // the unfiltered denominator is the polled visible rows plus that.
      var total = activeFilter
        ? (feed ? feed.total : tiles.length)
        : (boardTotal != null ? sessions.length + boardTotal : sessions.length);
      var emptyFiltered = !!activeFilter && total === 0;
      var atEnd = boardExhausted || tiles.length >= total;
      if (emptyFiltered) {
        els.capfooter.appendChild(document.createTextNode(
          ' — ' + (BOARD_EMPTY_COPY[activeFilter] || 'Nothing matches that filter right now.') + ' — '));
      } else {
        els.capfooter.appendChild(h('span', { class: 'cr-capfooter-count' }, [tiles.length + ' of ' + total]));
        els.capfooter.appendChild(document.createTextNode(
          atEnd && tiles.length
            ? ' — End of the list. — '
            : ' — The board shows ' + boardTileCap() + ' tiles first, then loads more as you scroll — ranked by what needs attention first, then by most recent activity. — '));
      }
      // The rail is never filtered by the board's triage tabs, so the rest of
      // the corpus is still there to browse even when this bucket is empty.
      if (!emptyFiltered && !atEnd) {
        // A non-overflowing board never intersects the sentinel, so the
        // explicit control is what lets it grow on request.
        els.capfooter.appendChild(
          window.UI && typeof UI.button === 'function'
            ? UI.button('Show more', { kind: 'ghost', size: 'sm', onClick: loadMoreBoard })
            : h('button', { type: 'button', onclick: loadMoreBoard }, ['Show more'])
        );
      }
      els.capfooter.appendChild(h('button', {
        class: 'cr-capfooter-link', type: 'button',
        onclick: function () { els.rail.scrollIntoView({ block: 'nearest' }); }
      }, ['Scroll for the rest']));
    }

    // -- keyboard (doc 02 "Keyboard") ---------------------------------------

    function isTypingTarget(e) {
      var t = e.target;
      if (!t) return false;
      if (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable) return true;
      // The terminal's own input (xterm.js's helper textarea, or any future
      // renderer) lives inside #cr-term-root — never steal keys from it.
      var termRoot = document.getElementById('cr-term-root');
      return !!(termRoot && termRoot.contains(t));
    }

    // Gate on the new UI actually being the visible, active mode — not merely
    // "mounted" (root.isConnected is true forever once mount() has run once,
    // even after switching back to classic or navigating to the detail view).
    function isBoardActive() {
      var nextRoot = document.getElementById('nextRoot');
      if (!nextRoot || nextRoot.hidden) return false;
      // STRUCTURAL FIX: `root` is now the PERSISTENT shell (rail + top bar +
      // content), never hidden — checking `root.hidden` here would make j/k/t/
      // ⌘K fire even while the detail or sessions view is showing. The actual
      // "is the board grid the one visible" signal is els.viewBoard, the inner
      // content slot that still toggles `hidden` per view.
      if (!els.viewBoard || els.viewBoard.hidden) return false;
      return true;
    }

    function currentTileEls() { return Array.prototype.slice.call(els.board.querySelectorAll('[data-tile-id]')); }

    function bindKeyboard() {
      document.addEventListener('keydown', function (e) {
        if (!root.isConnected || !isBoardActive()) return;
        if (isTypingTarget(e)) return;
        // `?` is bound once, globally, in ext_cr_boot.js (it must work on
        // every view, not just the board). The board's old board-only branch
        // was removed so one key press cannot open Setup and Help twice.
        if (e.key === 'Escape') {
          if (railOverlayOpen) { closeRailOverlay(); return; }
          if (activeFilter) { setFilter(activeFilter); }
          return;
        }
        var tileEls = currentTileEls();
        if (!tileEls.length) return;
        var idx = tileEls.findIndex(function (el) { return el.getAttribute('data-tile-id') === focusedTileId; });
        if (e.key === 'j') {
          e.preventDefault();
          idx = (idx < 0) ? 0 : Math.min(tileEls.length - 1, idx + 1);
          tileEls[idx].focus();
        } else if (e.key === 'k') {
          e.preventDefault();
          idx = (idx < 0) ? 0 : Math.max(0, idx - 1);
          tileEls[idx].focus();
        } else if (e.key === 't') {
          if (ctx && ctx.readOnly && ctx.readOnly()) return;   // terminals are refused for read-only visitors
          if (idx >= 0) {
            e.preventDefault();
            // Resolve by id, not DOM index: the pending tile is prepended outside boardTiles(), so
            // DOM index and boardTiles index differ by one while it shows.
            // The tiles currently on screen: the first-screen RANK order plus
            // however much of the recency feed the user has scrolled in.
            var tiles = visibleBoardTiles();
            var t = tiles.filter(function (x) { return tileId(x) === focusedTileId; })[0];
            if (t && t.kind === 'session') ctx && ctx.emit && ctx.emit('terminal:open', { id: t.session.id });
          }
        }
      });
    }

    // -- public surface -------------------------------------------------

    function mount(rootEl, ctxArg) {
      root = rootEl;
      ctx = ctxArg;
      buildShell();
      refreshPlansCounts(null);
      if (ctx && typeof ctx.on === 'function') {
        ctx.on('session:selected', function (payload) {
          selectedSessionId = payload && payload.id;
          renderRail(lastState);
        });
        ctx.on('theme:changed', function () { els.themeRepaint && els.themeRepaint(); });
        // The Plans pill's total is server-owned and cheap; refetch it when the
        // stream's `plans` or `artifacts` counter moved (never per poll).
        ctx.on('events:v', function (data) { try { refreshPlansCounts(data); } catch (e) {} });
        // Config's "Session rail" row writes the SAME key this module owns. Without
        // this subscription railMode is a closure var read once at mount, so picking
        // a mode in Config moved nothing on screen and the next chevron click -- which
        // reads the rendered class, then writes -- silently overwrote the choice. That
        // is the same dead-control bug this whole change exists to remove, so the board
        // has to actually listen rather than assume it is the only writer.
        ctx.on('cr:pref', function (payload) {
          if (!payload) return;
          // Board tiles is a server key now (config.BOARD_INITIAL), so there is
          // no browser-pref write to react to; the next /api/list poll carries
          // the new X-Board-Initial header. The rail mode is still per-browser.
          if (payload.key !== 'tracker.rail.mode') return;
          var v = payload.value;
          railMode = (v === 'open' || v === 'collapsed') ? v : 'auto';
          applyRailMode();
        });
        // Clicking (or Enter-activating) an agent-group row/tile toggles that group's sessions
        // open inline in the rail. Write THROUGH uiState's shared 'groupsOpen' array — only
        // this group's own id is added/removed (see isRailGroupOpen()'s comment above for why
        // that's safe); the 'groupsOpen' subscriber (below) re-renders the rail.
        ctx.on('rail:expandAgents', function (payload) {
          var g = payload && payload.group;
          if (!g) return;
          var arr = uiState.get('groupsOpen', []);
          arr = (Array.isArray(arr) ? arr : []).slice();
          var idx = arr.indexOf(g);
          if (idx === -1) arr.push(g); else arr.splice(idx, 1);
          uiState.set('groupsOpen', arr);
        });
        // boot.js's own go()/showView() already emit this on every navigation
        // (board/sessions/detail); this is how the persistent rail/topbar learn
        // which content slot is now visible, WITHOUT ever being hidden themselves.
        ctx.on('view:changed', function (payload) {
          var view = (payload && payload.view) || 'board';
          currentView = view;
          if (view === 'board' || view === 'sessions' || view === 'insights' || view === 'plans') lastTopLevelView = view;
          updateDestinationActive();
          applyRailMode();   // recomputes the forced 56px orb rail for 'detail'
          if (view === 'sessions') renderSessionsView(lastState);
        });
      }
      // CROSS-VIEW SYNC (the user's ruling — see the module-state block above): a change to
      // any of these uiState fields made in the OTHER view, or in another browser tab (app.js's
      // 'storage' listener re-emits it here as a normal uiState.set), re-renders the control
      // room. Each branch first checks whether the mirrored value actually differs before
      // touching the DOM — uiState.set() already no-ops for an unchanged value (so OUR OWN
      // writes above don't bounce back into a redundant render via this same subscriber), and
      // this guard additionally keeps a genuinely-external no-op (e.g. another tab re-saving
      // the same query) from re-rendering here for nothing.
      uiState.subscribe(function (key, value) {
        if (key === 'filter') {
          if (activeFilter === (value || null)) return;
          activeFilter = value || null;
          // A filter change starts a fresh first screen; the recency feed is
          // rebuilt from the polled window (a filtered view cannot page the
          // server route).
          boardShown = 0;
          boardExhausted = false;
          renderTriage(lastState);
          renderBoard(lastState);
        } else if (key === 'query') {
          var q = value || '';
          if (searchQuery === q) return;
          searchQuery = q;
          if (els.topSearchInput && els.topSearchInput.value !== searchQuery) els.topSearchInput.value = searchQuery;
          topSearchActive = -1;
          scheduleSessionsSearch(searchQuery);
          renderTopSearch();
          if (currentView === 'sessions') renderSessionsView(lastState);
        } else if (key === 'liveOnly') {
          var lo = !!value;
          if (railLiveOnly === lo) return;
          railLiveOnly = lo;
          renderRail(lastState);
        } else if (key === 'groupsOpen') {
          renderRail(lastState);   // isRailGroupOpen() re-reads uiState directly — no local mirror to diff
        } else if (key === 'showAll') {
          // Legacy field, kept so an older caller's write still repaints. The
          // board no longer has a show-all toggle: the sentinel loads the rest.
          renderBoard(lastState);
        }
        // 'sid' and 'scroll' are read fresh at seed/render time (seedSessionId(), paneScroll())
        // rather than mirrored into a local var, so no branch is needed for them here.
      });
      if (searchQuery.trim()) scheduleSessionsSearch(searchQuery);
    }

    // Plans pill total (/api/plans/counts, decision 6): all plans + all
    // artifacts once the artifact index is ready; plans only, with an
    // "indexing" marker, while it is still building. The client never adds the
    // numbers or reduces /api/list rows.
    var plansTotals = null;
    var plansCountSerial = 0;
    var plansCountSeen = null;

    function paintPlansCounts() {
      if (!els.pillPlans) return;
      var t = plansTotals;
      if (!t) { els.pillPlans.lastChild.textContent = ""; return; }
      els.pillPlans.lastChild.textContent = String(t.total);
      var indexing = t.artifacts_ready === false;
      if (els.pillPlansDot) els.pillPlansDot.hidden = !indexing;
    }

    function refreshPlansCounts(data) {
      if (!els.pillPlans) return;
      if (data) {
        var moved = !plansCountSeen ||
          data.plans !== plansCountSeen.plans || data.artifacts !== plansCountSeen.artifacts;
        plansCountSeen = { plans: data.plans, artifacts: data.artifacts };
        if (!moved && plansTotals) return;
      }
      var token = ++plansCountSerial;
      fetch("/api/plans/counts")
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .then(function (t) {
          if (token !== plansCountSerial || !t) return;
          plansTotals = t;
          paintPlansCounts();
          try {
            UI.tooltip(els.pillPlans, t.artifacts_ready === false
              ? "Plans " + t.plans + " · artifacts still indexing (" + (t.built_pct || 0) + "%)"
              : "Plans " + t.plans + " · artifacts " + t.artifacts);
          } catch (e) {}
        })
        .catch(function () {});
    }

    function update(state) {
      lastState = state || { sessions: [], now: Math.floor(Date.now() / 1000) };
      // Client overlay: a poll already in flight may still carry a session this page just removed.
      if (removedStack.length) lastState = Object.assign({}, lastState, { sessions: (lastState.sessions || []).filter(function (x) { return removedStack.indexOf(x.id) < 0; }) });
      var sessions = lastState.sessions || [];
      // The polled window's length changed: a new session can push a Claude
      // row from rank 200 to 201 even while the corpus stays above the cap, so
      // re-arm the older feed on ANY change, not only a 200-boundary crossing.
      // Without this, an exhausted cursor never notices the new older row.
      if (sessions.length !== boardLastPolled) {
        boardExtraStarted = false;
        boardExtraNext = null;
        boardExhausted = sessionsExhausted = !boardHasMoreRows();
        boardLastPolled = sessions.length;
      }
      renderRail(lastState);
      renderTriage(lastState);
      renderBoard(lastState);
      if (currentView === 'sessions') renderSessionsView(lastState);

      var flagTotal = sessions.reduce(function (n, s) { return n + (s.open_flags || 0); }, 0);
      // No leading space: the `.cr-pill-count` slot's own padding is the
      // visual separation now (was a hand-written ' ' + flagTotal text node
      // before the count-slot fix).
      if (els.flagCountBtn) els.flagCountBtn.lastChild.textContent = String(flagTotal);

      // Plans pill: the server-owned plans + artifacts total (decision 6). The
      // number is fetched from /api/plans/counts on mount and again when the
      // `plans`/`artifacts` events counters move; it is never reduced from
      // /api/list rows here.
      if (els.pillPlans) paintPlansCounts();

      // ALERTS MUTE PARITY: repaint once per poll so a mute flip made
      // elsewhere (Config's own sound toggle, classic's bell) reaches this
      // button within one tick.
      paintBell();

      // REQUIRED ADDITION: ctx has no terminal-count accessor, so the
      // Terminals pill's "N of M" live count (doc 02 top-bar item 3) cannot
      // be rendered from {sessions, now} alone. Left blank rather than
      // fabricated; see report.
      if (els.terminalsPill && ctx && ctx.terminals && typeof ctx.terminals.count === 'function') {
        var tc = ctx.terminals.count();
        els.terminalsPill.lastChild.textContent = tc.open + ' of ' + tc.total;
      }
    }

    return {
      mount: mount,
      update: update,
      // Structural fix: board.mount(rootEl, ctx) now builds the PERSISTENT
      // shell (rail + top bar) plus all three content slots inside `rootEl`,
      // instead of building just the board's own view. boot.js needs the
      // detail slot's real DOM node to hand to CR.detail.mount() — this is
      // that accessor. Same "expose internals for the bootstrap" pattern as
      // boardTiles/sessionState below, not a new mount contract: mount(root,
      // ctx)/update(state) are unchanged.
      viewSlots: function () { return { board: els.viewBoard, sessions: els.viewSessions, detail: els.viewDetail, insights: els.viewInsights, help: els.viewHelp, plans: els.viewPlans }; },
      // exposed for tests / a bootstrap that wants the pure derivations directly
      boardTiles: boardTiles,
      boardInitialCount: boardInitialCount,
      boardPageStep: boardPageStep,
      boardFeed: boardFeed,
      visibleBoardTiles: visibleBoardTiles,
      ensureOlderRows: ensureOlderRows,
      loadMoreBoard: loadMoreBoard,
      sessionState: sessionState,
      railOrder: railOrder,
      agentGroups: agentGroups,
      triageCounts: triageCounts,
      activityHistogram: activityHistogram,
      // Bug 2 fix: pure decision behind the Landed tile's PR render — see prInfo()'s
      // definition above.
      prInfo: prInfo,
      // the ONE model-shortening helper (see its definition above) — exposed
      // so ext_cr_detail.js (loaded after this file) reuses it rather than
      // forking a second mapping.
      modelShort: modelShort,
      // exposed for tests (tests/test_cr_crossview.py): the cross-view uiState wiring —
      // setFilter's write-through + showAll reset, and the three thin local mirrors kept in
      // sync by the uiState.subscribe() call in mount() — has no other externally observable
      // surface under this file's minimal test-DOM stub (no click simulation, no tracked
      // classList). Same "expose internals for tests" pattern as boardTiles/sessionState
      // above, not a new public contract.
      setFilter: setFilter,
      isRailGroupOpen: isRailGroupOpen,
      getActiveFilter: function () { return activeFilter; },
      getRailLiveOnly: function () { return railLiveOnly; },
      getSearchQuery: function () { return searchQuery; },
      // Exported for the SAME reason modelShort is: the detail header needs the
      // source label and was re-deriving it with its own regexes (see the fix in
      // ext_cr_detail.js's sourceLabel()). One mapping, one exporter.
      toolLabel: toolLabel,
    };
  }

  window.CR.board = createBoard();
})();

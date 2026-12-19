"""Guarded delivery of queued notes into idle tracker-owned Claude terminals."""
import json
import os
import secrets
import sys
import threading
import time

from . import config, store, term_vt, util
from .providers import claude

NOTE_TICK = 3.0
NOTE_QUIET = 30.0
UNTYPEABLE = "can't verify on screen — non-ASCII or longer than one line; delivered by the hook on wake, or copy it"
CONFIRM_WAIT = 15.0
LATE_CONFIRM_WINDOW = 600.0
_ON = False
_HOLD = {}
_ARMED = {}
_LIVE = set()
_LOCK = threading.Lock()
_TICK_LOCK = threading.Lock()


def _hold(sid, reason):
    with _LOCK:
        if reason:
            _HOLD[sid] = reason
        else:
            _HOLD.pop(sid, None)


def hold_reason(sid):
    if sid in store.paused_sids() and any(n.get('pushed') for n in store.load_notes().get(sid, [])):
        return 'paused'
    with _LOCK:
        return _HOLD.get(sid)


def _eligible(notes, now, paused):
    return [n for n in notes if n.get('pushed') and not store._in_flight(n)
            and 'unconfirmed' not in n and not store._fresh_claim(n, now)
            and (not paused or n.get('now') is True)]


def typeable(text, width):
    return isinstance(text, str) and term_vt.note_line_typeable(util.TRACKER_LINE_PREFIX + text, width)


def _targets(now):
    targets = []
    paused = store.paused_sids()
    for sid, notes in store.load_notes().items():
        if sid.startswith("scope:") or not _eligible(notes, now, sid in paused):
            continue
        with term_vt._LOCK:
            ptys = list(term_vt._session_ptys(sid))
        pt = next((p for p in ptys if term_vt._foreground_is_claude(p.fd)), None)
        if pt is not None:
            targets.append((sid, pt))
    return targets


def _idle(sid, pt, states, now, turn):
    state = states.get(sid)
    if not state:
        return 'not running'
    if state.get('status_raw') != 'idle':
        return 'waiting on a question' if state.get('status_raw') == 'waiting' else 'working'
    if term_vt._claude_busy(pt):
        return 'working'
    if turn is None:
        return 'last prompt has no reply yet'
    notes = store.load_notes().get(sid, [])
    if any(store._in_flight(n) or ('unconfirmed' in n and n.get('turn') == turn) for n in notes):
        return 'previous note not confirmed'
    with pt.lock:
        box = term_vt._input_box_text(pt.screen)
    if box is None:
        return 'no input box on screen'
    if box:
        return 'draft in the input box'
    paused = sid in store.paused_sids()
    eligible = _eligible(notes, now, paused)
    if paused and not eligible:
        return 'paused'
    if eligible and not typeable(eligible[0].get('text'), term_vt.note_width(pt)):
        return UNTYPEABLE
    send_now = bool(eligible and eligible[0].get('now') is True)
    if not send_now and now - pt.last_key < NOTE_QUIET:
        return "you're typing in it"
    return None


def _seen(sid, text, offset):
    prompt = claude.first_prompt_after(sid, offset)
    return prompt is not None and prompt == util.TRACKER_LINE_PREFIX + text


def _late_confirm(now):
    for sid, notes in store.load_notes().items():
        for n in notes:
            stamp = n.get('unconfirmed')
            if not isinstance(stamp, (int, float)) or now - stamp > LATE_CONFIRM_WINDOW:
                continue
            if (isinstance(n.get('text'), str) and isinstance(n.get('sent_size'), int)
                    and isinstance(n.get('id'), str) and _seen(sid, n['text'], n['sent_size'])):
                if store.confirm_unconfirmed(sid, n['id'], stamp):
                    store.record_delivery(sid, n['id'], n['text'], "term", now)


def _deliver(sid, pt, state, turn, snapshot):
    token = secrets.token_hex(8)
    paused = sid in store.paused_sids()
    text = store.claim_next_note(sid, token, time.time(), turn=turn, only_now=paused)
    if text is None:
        return False
    # Selection can change after the sweep: never use another note's Send-now
    # marker to bypass the typing window for the one actually claimed.
    claimed = next((n for n in store.load_notes().get(sid, []) if n.get('claim') == token), None)
    if (not claimed or (claimed.get('now') is not True
                        and time.time() - pt.last_key < NOTE_QUIET)):
        store.release_claim(sid, token)
        _hold(sid, "you're typing in it" if claimed else 'note changed')
        return False
    with _LOCK:
        _LIVE.add(token)
    try:
        offset = claude.transcript_size(sid)
        line = util.TRACKER_LINE_PREFIX + text
        def mark():
            return store.mark_sending(sid, token, time.time(), offset, turn)
        def unmark():
            return store.unmark_sending(sid, token)
        def guard(ident):
            pid = ident[1]
            path = os.path.join(config.LIVE_SESSIONS_DIR, str(pid) + '.json')
            try:
                with open(path, 'rb') as f:
                    data = f.read(16385)
                if len(data) > 16384:
                    return False
                current = json.loads(data)
                started = current.get('procStart')
                return (pid == state.get('pid') == current.get('pid')
                        and current.get('sessionId') == sid and current.get('status') == 'idle'
                        and isinstance(started, str) and ' '.join(started.split()) == state.get('procStart')
                        and claude.turn_id(sid) == turn)
            except (OSError, ValueError, TypeError, AttributeError):
                return False
        result = term_vt.type_note(pt, sid, line, snapshot, mark, unmark, guard=guard)
        if not result['sent']:
            store.release_claim(sid, token)
            _hold(sid, result.get('reason'))
            return False
        deadline = time.monotonic() + CONFIRM_WAIT
        while not _seen(sid, text, offset) and time.monotonic() < deadline:
            time.sleep(.5)
        seen = _seen(sid, text, offset)
        finished = store.finish_claim(sid, token, seen, time.time())
        delivered = seen and finished
        if delivered:
            store.record_delivery(sid, claimed['id'], text, 'term', time.time())
        _hold(sid, None if delivered else 'sent · not confirmed')
        return delivered
    finally:
        with _LOCK:
            _LIVE.discard(token)


def tick(now=None):
    if not _TICK_LOCK.acquire(False):
        return 0
    try:
        now = time.time() if now is None else now
        with _LOCK:
            live = set(_LIVE)
        store.sweep_sending(now, live)
        _late_confirm(now)
        targets = _targets(now)
        active = {sid for sid, _ in targets}
        for sid in list(_ARMED):
            if sid not in active:
                _ARMED.pop(sid, None)
        with _LOCK:
            for sid in list(_HOLD):
                if sid not in active:
                    _HOLD.pop(sid, None)
        if not targets:
            return 0
        states = {row['id']: row for row in claude.running_sessions()}
        delivered = 0
        for sid, pt in targets:
            try:
                turn = claude.turn_id(sid)
                reason = _idle(sid, pt, states, now, turn)
                if reason:
                    _ARMED.pop(sid, None)
                    _hold(sid, reason)
                    continue
                snap = term_vt.input_snapshot(pt)
                candidate = (pt, snap, turn)
                if _ARMED.get(sid) != candidate:
                    _ARMED[sid] = candidate
                    _hold(sid, None)
                    continue
                _ARMED.pop(sid, None)
                delivered += bool(_deliver(sid, pt, states[sid], turn, snap))
            except Exception as e:
                print('ai-tracker: note delivery failed: %s' % type(e).__name__, file=sys.stderr)
        return delivered
    except Exception as e:
        print('ai-tracker: note sweep failed: %s' % type(e).__name__, file=sys.stderr)
        return 0
    finally:
        _TICK_LOCK.release()


def start():
    global _ON
    with _LOCK:
        if _ON:
            return False
        _ON = True
    def run():
        while True:
            tick()
            time.sleep(NOTE_TICK)
    threading.Thread(target=run, name='term-notes', daemon=True).start()
    return True

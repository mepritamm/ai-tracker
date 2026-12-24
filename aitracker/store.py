import glob, hashlib, json, os, re, secrets, stat, sys, time, uuid
try:
    import fcntl
except ImportError:   # Windows: the forks lock falls back to msvcrt.locking
    fcntl = None
    import msvcrt
from . import config
from .util import main_repo_root


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def secure_config_file():
    """config.json holds secrets (TUNNEL_PASS, OPENROUTER_API_KEY); an older install may be 0644. Called at every server start."""
    try:
        os.chmod(config.CONFIG_FILE, 0o600)
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"warning: could not chmod 600 {config.CONFIG_FILE}: {e.strerror}", file=sys.stderr, flush=True)


def _save_json(path, obj, mode=None):
    """Atomic write via a per-call UNIQUE temp name in the same directory. A
    fixed `path + ".tmp"` let concurrent writers step on each other's temp
    file -- of 10 threads calling this concurrently on the same path, 9 raised
    FileNotFoundError out of os.replace (the other 9's tmp file had already
    been renamed away by whichever writer got there first) and only 1 write
    survived. A unique name per call removes that race entirely; os.replace
    keeps the atomic swap-in property. This fixes every caller (flags/titles/
    pins/notes/forks), not just forks -- the weakness was in the shared helper.

    Mode: an existing file keeps its EXACT mode (a 0600 config.json stays 0600 through every writer); `mode=`
    forces one, applied to the temp file before it holds data. A new file keeps 0666 & ~umask."""
    d = os.path.dirname(path) or "."
    tmp = os.path.join(d, ".%s.%s.tmp" % (os.path.basename(path), uuid.uuid4().hex))
    if mode is None:
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except OSError:
            mode = None
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else mode)
    try:
        if mode is not None and hasattr(os, "fchmod"):
            os.fchmod(fd, mode)   # exact, not masked by the umask (no fchmod on Windows < 3.13)
        fh = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        os.unlink(tmp)
        raise
    with fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, path)


def load_titles():
    return _load_json(config.TITLES_FILE, {})


def load_title_sync():
    """{session_id: title} -- the title last successfully synced into the REAL Claude
    session via a `/rename` typed into an attached terminal (server._sync_title_to_claude).
    Read live, like titles.json itself."""
    d = _load_json(config.TITLE_SYNC_FILE, {})
    return d if isinstance(d, dict) else {}


def save_title_sync(sid, title):
    """Record that `sid`'s Claude session was successfully renamed to `title` (already the
    exact, truncated string written into titles.json) -- registry.parse_any() compares this
    against the CURRENT tracker override to decide meta.title_local_only."""
    sync = load_title_sync()
    sync[sid] = title
    _save_json(config.TITLE_SYNC_FILE, sync)


def load_pins():
    """Session ids the user pinned to the top of the list — read live, like titles."""
    p = _load_json(config.PINS_FILE, [])
    return p if isinstance(p, list) else []


def load_hidden():
    """{session_id: hidden_at_epoch} -- sessions the user removed from the dashboard. Read live.
    Sticky: membership alone hides; the timestamp is metadata. Never touches a transcript (rule 6)."""
    d = _load_json(config.HIDDEN_FILE, {})
    return d if isinstance(d, dict) else {}


def set_hidden(sid, hidden):
    """Add (stamped now) or drop one id under _update_json's flock, so concurrent POSTs
    never lose a write."""
    def mutate(d):
        if hidden:
            d[sid] = time.time()
        elif sid in d:
            d.pop(sid)
        else:
            return False      # already visible: skip the rewrite
    _update_json(config.HIDDEN_FILE, mutate)


_TSTATUS = {"completed": "completed", "complete": "completed", "done": "completed",
            "in_progress": "in_progress", "started": "in_progress", "pending": "pending"}


def load_tasks(sid):
    """Current tasks for a session from ~/.claude/tasks/<sid>/<n>.json — the
    TaskCreate/TaskUpdate store that replaced in-transcript TodoWrite. Files are
    updated in place, so this reflects live status. Sorted by numeric id."""
    d = os.path.join(config.TASKS_DIR, sid)
    try:
        files = [f for f in os.listdir(d) if f.endswith(".json")]
    except OSError:
        return []

    def key(f):
        try:
            return int(f[:-5])
        except ValueError:
            return 1 << 30
    out = []
    for f in sorted(files, key=key):
        try:
            t = json.load(open(os.path.join(d, f), encoding="utf-8"))
        except (OSError, ValueError):
            continue
        subj = isinstance(t, dict) and (t.get("subject") or t.get("content"))
        if not subj:
            continue
        out.append({"content": subj,
                    "status": _TSTATUS.get((t.get("status") or "").lower(), "pending"),
                    "activeForm": t.get("activeForm") or subj,
                    "desc": t.get("description") or "",
                    # the file's own stem == the taskId a TaskUpdate tool call names (confirmed
                    # against real ~/.claude/tasks/<sid>/<n>.json files: {"id": "20", ...} lives
                    # in "20.json"), so parse_session can join transcript-derived started_at/
                    # ended_at onto the matching todo by this id. Auggie has no equivalent join
                    # key (see providers/claude.py's timing comment), so this key is Claude-only.
                    "id": f[:-5]})
    return out


def load_flags():
    try:
        with open(config.FLAGS_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def save_flags(flags):
    # ponytail: full rewrite, no locking — fine for a single-user local tool.
    _save_json(config.FLAGS_FILE, flags)


NOTE_ID_RE = re.compile(r"^(?:[0-9a-f]{12}|i\d{1,4})$")
_REAL_NOTE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
CLAIM_TTL = 120.0


def load_notes():
    """Read note stacks without writing; legacy entries get temporary index ids."""
    d = _load_json(config.NOTES_FILE, {})
    if not isinstance(d, dict):
        return {}
    result = {}
    for sid, stack in d.items():
        if not isinstance(stack, list):
            continue
        seen = set()
        result[sid] = []
        for idx, raw in enumerate(stack):
            note = dict(raw) if isinstance(raw, dict) else {"text": raw, "pushed": False}
            note_id = note.get("id")
            if not isinstance(note_id, str) or not _REAL_NOTE_ID_RE.fullmatch(note_id) or note_id in seen:
                note["id"] = f"i{idx}"
            else:
                seen.add(note_id)
            result[sid].append(note)
    return result


def notes_for(sid, cwd, now, stacks=None):
    """Visible session, repository and global notes, tagged with their scope."""
    stacks = load_notes() if stacks is None else stacks
    repo = main_repo_root(cwd)
    keys = [(sid, "session")]
    if repo:
        keys.append(("scope:repo:" + repo, "repo"))
    keys.append(("scope:global", "global"))
    result = []
    for key, scope in keys:
        for note in stacks.get(key, []):
            expires = note.get("expires")
            if (isinstance(expires, (int, float)) and not isinstance(expires, bool) and expires < now
                    and "sending" not in note and "unconfirmed" not in note):
                continue
            view = dict(note, scope=scope)
            if isinstance(expires, (int, float)) and not isinstance(expires, bool):
                try:
                    view["expires_label"] = time.strftime("%d %b", time.localtime(expires))
                except (OverflowError, OSError, ValueError):
                    pass
            result.append(view)
    return result


def _expire_notes(data, now):
    changed = False
    for key, stack in list(data.items()):
        if not isinstance(stack, list):
            continue
        kept = [n for n in stack if not (isinstance(n, dict) and isinstance(n.get("expires"), (int, float))
                  and not isinstance(n.get("expires"), bool) and n["expires"] < now
                  and "sending" not in n and "unconfirmed" not in n)]
        if len(kept) != len(stack):
            changed = True
            if kept:
                data[key] = kept
            else:
                data.pop(key, None)
    return changed


def save_notes(notes):
    _save_json(config.NOTES_FILE, notes)


def _new_note_id(seen):
    note_id = secrets.token_hex(6)
    while note_id in seen:
        note_id = secrets.token_hex(6)
    return note_id


def _note_stack(d, sid):
    raw_stack = d.get(sid, [])
    if not isinstance(raw_stack, list):
        raw_stack = []
    stack, seen, minted = [], set(), False
    for raw in raw_stack:
        note = dict(raw) if isinstance(raw, dict) else {"text": raw, "pushed": False}
        note_id = note.get("id")
        if not isinstance(note_id, str) or not _REAL_NOTE_ID_RE.fullmatch(note_id) or note_id in seen:
            note_id = note["id"] = _new_note_id(seen)
            minted = True
        seen.add(note_id)
        stack.append(note)
    return stack, minted


def _update_notes(sid, fn):
    result = [None]
    def mutate(d):
        stack, minted = _note_stack(d, sid)
        result[0], changed = fn(stack)
        if not (changed or minted):
            return False
        if stack:
            d[sid] = stack
        else:
            d.pop(sid, None)
    _update_json(config.NOTES_FILE, mutate)
    return result[0]


def _fresh_claim(note, now):
    claimed = note.get("claimed_at")
    return (bool(note.get("claim")) and isinstance(claimed, (int, float))
            and not isinstance(claimed, bool) and claimed > now - CLAIM_TTL)


def _in_flight(note):
    return "sending" in note


def add_note(sid, text, pushed=False, expires=None):
    def mutate(stack):
        note = {"id": _new_note_id({n["id"] for n in stack}), "text": text, "pushed": bool(pushed)}
        if expires is not None:
            note["expires"] = expires
        stack.append(note)
        return stack, True
    return _update_notes(sid, mutate)


def _edit_note(sid, idx, want_text, want_pushed, delete, note_id=None):
    def mutate(stack):
        if note_id is not None:
            index = next ( (i for i, n in enumerate(stack) if n.get("id") == note_id), None )
            if index is None:
                return (stack, "changed"), False
        else:
            index = idx
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(stack):
                return (stack, "changed" if isinstance(want_text, str) else "range"), False
        note = stack[index]
        if ((note_id is None and isinstance(want_text, str) and note.get("text") != want_text) or
                (isinstance(want_pushed, bool) and bool(note.get("pushed")) != want_pushed)):
            return (stack, "changed"), False
        if _in_flight(note):
            return (stack, "typing"), False
        if delete:
            stack.pop(index)
        else:
            expires = note.get("expires")
            if ("unconfirmed" in note and not note.get("pushed")
                    and isinstance(expires, (int, float)) and not isinstance(expires, bool)
                    and expires < time.time()):
                note.pop("expires", None)
            note["pushed"] = not note.get("pushed", False)
            for key in ("claim", "claimed_at", "unconfirmed", "sent_size", "turn", "now"):
                note.pop(key, None)
        return (stack, None), True
    return _update_notes(sid, mutate)


def toggle_note_pushed(sid, idx=None, want_text=None, want_pushed=None, note_id=None):
    return _edit_note(sid, idx, want_text, want_pushed, False, note_id)


def delete_note(sid, idx=None, want_text=None, want_pushed=None, note_id=None):
    return _edit_note(sid, idx, want_text, want_pushed, True, note_id)


PROMPT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
PROMPT_LIMIT = 200


def _prompt_validate(name, body=None):
    if not isinstance(name, str) or not PROMPT_NAME_RE.fullmatch(name):
        raise ValueError("invalid prompt name")
    if body is not None and (not isinstance(body, str) or len(body) > 4000):
        raise ValueError("invalid prompt body")


def load_prompts():
    data = _load_json(config.PROMPTS_FILE, [])
    if not isinstance(data, list):
        return []
    rows = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            _prompt_validate(item.get("name"), item.get("body"))
            if not isinstance(item.get("body"), str):
                continue
        except ValueError:
            continue
        uses, last = item.get("uses"), item.get("last")
        row = dict(item)
        row["uses"] = uses if type(uses) is int and uses >= 0 else 0
        row["last"] = last if isinstance(last, (int, float)) and not isinstance(last, bool) else 0
        rows.append(row)
    return sorted(rows, key=lambda row: (-row["uses"], -row["last"], row["name"]))


def save_prompt(name, body):
    _prompt_validate(name, body)
    if not isinstance(body, str):
        raise ValueError("invalid prompt body")
    def mutate(data):
        current = next((r for r in data if isinstance(r, dict) and r.get("name") == name), None)
        if current is not None:
            current["body"] = body
        else:
            if len(data) >= PROMPT_LIMIT:
                raise ValueError("prompt library full")
            data.append({"name": name, "body": body, "uses": 0, "last": 0})
    _update_json(config.PROMPTS_FILE, mutate, strict=True, root_type=list)


def delete_prompt(name):
    _prompt_validate(name)
    changed = [False]
    def mutate(data):
        kept = [r for r in data if not isinstance(r, dict) or r.get("name") != name]
        changed[0] = len(kept) != len(data)
        if not changed[0]:
            return False
        data[:] = kept
    _update_json(config.PROMPTS_FILE, mutate, strict=True, root_type=list)
    return changed[0]


def use_prompt(name, now):
    _prompt_validate(name)
    changed = [False]
    def mutate(data):
        row = next((r for r in data if isinstance(r, dict) and r.get("name") == name), None)
        if row is None:
            return False
        uses = row.get("uses")
        row["uses"] = (uses if type(uses) is int and uses >= 0 else 0) + 1
        row["last"] = now
        changed[0] = True
    _update_json(config.PROMPTS_FILE, mutate, strict=True, root_type=list)
    return changed[0]


def ledger_row(sid, note_id, text, via, now):
    return {"sid": sid, "id": note_id, "sha": hashlib.sha1(text.encode("utf-8")).hexdigest()[:16],
            "head": text[:120], "at": now, "via": via}


def append_ledger(row, blocking=True):
    def mutate(data):
        rows = data.get("delivered")
        if rows is None and "delivered" not in data:
            rows = []
        elif not isinstance(rows, list):
            raise ValueError("invalid ledger state")
        data["delivered"] = (rows + [row])[-500:]
    _update_json(config.NOTE_QUEUE_FILE, mutate, strict=True, blocking=blocking)


def load_ledger():
    data = _load_json(config.NOTE_QUEUE_FILE, {})
    rows = data.get("delivered", []) if isinstance(data, dict) else []
    return [dict(r) for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def record_delivery(sid, note_id, text, via, now, blocking=True):
    try:
        append_ledger(ledger_row(sid, note_id, text, via, now), blocking=blocking)
    except Exception as e:
        print("ai-tracker: note ledger write failed: %s" % type(e).__name__, file=sys.stderr)


def paused_sids():
    data = _load_json(config.NOTE_QUEUE_FILE, {})
    paused = data.get("paused", {}) if isinstance(data, dict) else {}
    return dict(paused) if isinstance(paused, dict) else {}


def _queue_is_paused(sid):
    # Missing is unpaused; an unreadable or malformed existing file is unknown,
    # so refuse a non-Send-now write rather than silently crossing a pause.
    data = _load_json(config.NOTE_QUEUE_FILE, None)
    if data is None:
        try:
            os.stat(config.NOTE_QUEUE_FILE)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True
    if not isinstance(data, dict) or not isinstance(data.get("paused", {}), dict):
        return True
    return sid in data.get("paused", {})


def set_paused(sid, paused, now):
    changed = [False]
    def under_notes_lock(_):
        def mutate(data):
            states = data.get("paused")
            if states is None and "paused" not in data:
                states = data["paused"] = {}
            elif not isinstance(states, dict):
                raise ValueError("invalid paused queue state")
            if paused:
                if sid in states:
                    return False
                states[sid] = now
            else:
                if sid not in states:
                    return False
                states.pop(sid)
            changed[0] = True
        _update_json(config.NOTE_QUEUE_FILE, mutate, strict=True)
        return False
    _update_json(config.NOTES_FILE, under_notes_lock)
    return changed[0]


def _invalidate_unsent_claims(stack):
    for note in stack:
        if not _in_flight(note) and "unconfirmed" not in note:
            note.pop("claim", None)
            note.pop("claimed_at", None)


def move_note(sid, note_id, to):
    def mutate(stack):
        index = next((i for i, note in enumerate(stack) if note.get("id") == note_id), None)
        if index is None:
            return (stack, "changed"), False
        if type(to) is not int or not 0 <= to < len(stack):
            return (stack, "range"), False
        if _in_flight(stack[index]):
            return (stack, "typing"), False
        if index == to:
            return (stack, None), False
        _invalidate_unsent_claims(stack)
        stack.insert(to, stack.pop(index))
        return (stack, None), True
    return _update_notes(sid, mutate)


def send_now_note(sid, note_id):
    def mutate(stack):
        index = next((i for i, note in enumerate(stack) if note.get("id") == note_id), None)
        if index is None:
            return (stack, "changed"), False
        note = stack[index]
        if _in_flight(note):
            return (stack, "typing"), False
        if not note.get("pushed") or "unconfirmed" in note:
            return (stack, "changed"), False
        _invalidate_unsent_claims(stack)
        note["now"] = True
        stack.insert(0, stack.pop(index))
        return (stack, None), True
    return _update_notes(sid, mutate)


def claim_next_note(sid, token, now, turn=None, only_now=False):
    if isinstance(sid, str) and sid.startswith("scope:"):
        return None
    def mutate(stack):
        if turn is not None and any(
                _in_flight(note) or _fresh_claim(note, now)
                or ("unconfirmed" in note and note.get("turn") == turn)
                for note in stack):
            return None, False
        for note in stack:
            if (isinstance(note.get("text"), str) and note.get("text") and note.get("pushed")
                    and not _in_flight(note) and "unconfirmed" not in note
                    and not _fresh_claim(note, now) and (not only_now or note.get("now") is True)):
                note["claim"], note["claimed_at"] = token, now
                return note["text"], True
        return None, False
    return _update_notes(sid, mutate)


def mark_sending(sid, token, now, sent_size, turn):
    def mutate(stack):
        for note in stack:
            if (note.get("claim") == token and note.get("pushed")
                    and not _in_flight(note) and "unconfirmed" not in note
                    and (note.get("now") is True or not _queue_is_paused(sid))):
                note.update(sending=now, sent_size=sent_size, turn=turn)
                return True, True
        return False, False
    return _update_notes(sid, mutate)


def unmark_sending(sid, token):
    def mutate(stack):
        for note in stack:
            if note.get("claim") == token and _in_flight(note):
                for key in ("sending", "sent_size", "turn", "claim", "claimed_at"):
                    note.pop(key, None)
                return True, True
        return False, False
    return _update_notes(sid, mutate)


def finish_claim(sid, token, delivered, now):
    def mutate(stack):
        for i, note in enumerate(stack):
            if note.get("claim") == token:
                if delivered:
                    stack.pop(i)
                else:
                    for key in ("claim", "claimed_at", "sending"):
                        note.pop(key, None)
                    note["pushed"], note["unconfirmed"] = False, now
                return True, True
        return False, False
    return _update_notes(sid, mutate)


def release_claim(sid, token):
    def mutate(stack):
        for note in stack:
            if note.get("claim") == token and not _in_flight(note):
                note.pop("claim", None)
                note.pop("claimed_at", None)
                return True, True
        return False, False
    return _update_notes(sid, mutate)


def sweep_sending(now, live_tokens=frozenset()):
    result = []
    def mutate(d):
        changed = False
        for sid in list(d):
            stack, minted = _note_stack(d, sid)
            touched = False
            for note in stack:
                if _in_flight(note) and note.get("claim") not in live_tokens:
                    for key in ("claim", "claimed_at", "sending"):
                        note.pop(key, None)
                    note["pushed"], note["unconfirmed"] = False, now
                    result.append((sid, dict(note)))
                    touched = True
            if touched or minted:
                d[sid] = stack
                changed = True
        return changed
    _update_json(config.NOTES_FILE, mutate)
    return result


def confirm_unconfirmed(sid, note_id, want_unconfirmed):
    def mutate(stack):
        for i, note in enumerate(stack):
            if (note.get("id") == note_id and "unconfirmed" in note
                    and note["unconfirmed"] == want_unconfirmed and not note.get("pushed")
                    and not note.get("claim") and not _in_flight(note)):
                stack.pop(i)
                return True, True
        return False, False
    return _update_notes(sid, mutate)


def pop_next_note_record(sid, now, record=True, include_remaining=False, accept=None):
    if isinstance(sid, str) and sid.startswith("scope:"):
        return (None, 0) if include_remaining else None
    def mutate(stack):
        paused = _queue_is_paused(sid)
        if any(_in_flight(note) for note in stack):
            return ((None, 0) if include_remaining else None), False
        selected = None
        for i, note in enumerate(stack):
            if paused and note.get("now") is not True:
                continue
            if (isinstance(note.get("text"), str) and note.get("text") and note.get("pushed")
                    and not _in_flight(note) and "unconfirmed" not in note
                    and not _fresh_claim(note, now) and (accept is None or accept(note))):
                selected = dict(stack.pop(i))
                break
        remaining = sum(1 for n in stack if n.get("pushed") and not _in_flight(n)
                        and "unconfirmed" not in n and (not paused or n.get("now") is True))
        return ((selected, remaining) if include_remaining else selected), bool(selected)
    result = _update_notes(sid, mutate)
    note = result[0] if include_remaining else result
    if note and record:
        record_delivery(sid, note["id"], note["text"], "hook", now)
    return result


def pop_next_note(sid, now):
    note = pop_next_note_record(sid, now)
    return note.get("text") if note else None


def load_model_keep():
    """{session_id: model_id} -- the newest-per-family model id the user dismissed the
    model-update nudge for, per session (registry.parse_any()'s meta.model_update). Read
    live, like pins/notes."""
    d = _load_json(config.MODEL_KEEP_FILE, {})
    return d if isinstance(d, dict) else {}


def save_model_keep(sid, model_id):
    """Record that `sid` should stop nudging until an EVEN NEWER model than `model_id`
    lands (registry.parse_any() compares the stored value against the current newest id,
    not just "any update")."""
    keep = load_model_keep()
    keep[sid] = model_id
    _save_json(config.MODEL_KEEP_FILE, keep)


# --- fork lineage -----------------------------------------------------------
#
# When a `claude --resume <sid>` is refused (the CLI considers that session a
# background agent) and gets retried with `--fork-session`, the retry re-execs
# with the SAME sid and Claude Code never reports the new one — a fork is a full
# copy under a brand-new session id, and nothing on disk names the parent from
# the child's side: `parentUuid` is an intra-session message-chain pointer (each
# line's parentUuid == the previous line's uuid, same sessionId), not a fork
# pointer, and `parentSessionId`/`forkedFrom`/`originalSessionId` do not exist
# anywhere in the transcript format (verified against real transcripts).
#
# What DOES link them: a forked session is a logical copy of the parent's
# message chain, so parent and child share the SAME `uuid` values on their
# early messages (an empirical scan of 1686 real transcripts across 3 repos
# found 8 genuine fork pairs, sharing 14-508 early uuids each, zero false
# positives at a >=3-shared-uuid threshold). `uuid` is a random UUID4 per
# message, so an unrelated session cannot reproduce them by chance. This is
# NOT established: whether `--continue` or compaction can also duplicate
# uuids -- if that turns out to happen, the threshold may need revisiting.
# uuid-overlap is therefore the EXACT gate: a candidate that fails it is never
# eligible, no matter anything else about it.
#
# THREE ROUNDS of this resolver picked the child from among multiple
# uuid-passing candidates by ordering them on a timestamp (oldest mtime, then
# creation time with an "at - 5s" tolerance floor) and taking the first. All
# three were wrong, because a timestamp is a GUESS about which candidate is
# the child, never a fact:
#   - Round 1 (oldest mtime): an unrelated session in the same cwd, merely
#     touched again after the fork, outranked the real child and got
#     memoized as the wrong answer permanently.
#   - Round 2 (mtime among threshold-passers): a fork-of-a-fork (A forks to
#     B, B forks to C) transitively shares enough of A's early uuids for C to
#     also clear A's own gate, so resolving A's child has two candidates, B
#     and C -- and B staying active (appended to) after C is created gives B
#     a LATER mtime than C, so mtime picked the grandchild.
#   - Round 3 (creation-time ordering + an "at - 5s" floor): same
#     fork-of-a-fork shape, but resolving B's OWN child. A's early uuids are
#     a strict subset of B's (B is a copy of A's chain), so A clears B's
#     uuid gate too; the "at - 5s" floor was keyed to B's own fork-into-C
#     instant, so whenever B forked again within ~5s of B's own creation, A
#     also cleared the floor; A was created before C, so earliest-created
#     handed back A -- B's own GRANDPARENT, structurally impossible (A
#     predates B) yet returned. Reproduced on real files at gap=0.00s.
#
# THE FIX: replace the guess with an exact fact. At the moment a parent
# forks, `record_fork` snapshots the set of session ids that ALREADY EXIST in
# the parent's project directory (`pre_existing`, captured at the same
# instant as the uuid fingerprint, the one moment the parent's own transcript
# is guaranteed readable). A file present in that snapshot cannot be the
# child, full stop -- this is set MEMBERSHIP, not order, so it structurally
# excludes every failure above: ancestors, unrelated older sessions,
# touched-mtime files, and pre-fork siblings were all already present at
# snapshot time, whatever their timestamps say later. Eligibility is now:
# NOT in `pre_existing`, AND uuid-overlap >= UUID_MATCH_THRESHOLD -- both
# exact. A belt-and-braces creation-time floor (candidate ct >= the parent
# TRANSCRIPT's own ct, captured in the same snapshot) additionally rejects
# anything that would predate its own parent. Creation time now plays only
# ONE remaining role, and it is a stated POLICY choice, not a correctness
# claim: breaking a tie among multiple genuinely-new, uuid-passing candidates
# (e.g. the user forks the same parent twice in one window) -- earliest
# created wins, ties broken explicitly by session id. See _creation_time()
# and its use at the bottom of resolve_fork_child().
#
# TWO FOLLOW-ON HARDENINGS to that same snapshot:
#
# 1. "empty" vs "failed" must never collapse to the same value. A directory
#    listing can come back empty two ways -- genuinely empty (a legitimate,
#    USABLE snapshot: the fix above is still fully load-bearing), or the
#    `os.listdir()` call itself failing (EMFILE, an NFS hiccup, ...). The
#    latter is UNUSABLE: silently treating it as `[]` turns gate 1 into a
#    no-op and resolution falls straight back to the ordering heuristic that
#    broke rounds 1-3. `_list_jsonl_ids()` returns `None` -- never `[]` -- on
#    a failure (after a couple of cheap retries, since the failure this
#    guards against is transient), and `resolve_fork_child` refuses to
#    resolve at all when it sees that sentinel, staying unresolved and
#    retrying on the next poll rather than guessing. The failure is logged,
#    not swallowed, matching this codebase's `"[ai-tracker] <component>: ..."`
#    print style (term_vt.py uses it throughout).
#
# 2. The snapshot's WHOLE POINT is "what existed before the fork could
#    possibly have written its own transcript" -- so it must be captured
#    BEFORE that fork's `execvp`, not after. `capture_fork_snapshot()` is
#    the piece callers use to do that: term_vt._retry_with_fork calls it
#    immediately before `_fork_child()`, then hands the result to
#    `record_fork()` (see both functions' docstrings). Captured any later,
#    a fast-writing child could land IN its own snapshot and be permanently
#    excluded as "pre-existing" -- the snapshot would be exact but for the
#    wrong instant.
#
# Once a fork resolves (or is abandoned), `pre_existing` is dead weight --
# up to ~20KB per record for a directory with hundreds of sessions, kept
# forever for no reason once it has done its one job. Both `resolve_fork_
# child`'s memoizing branch and its give-up branch drop it from the record
# at that point.
#
# The search is intentionally NARROW: only the parent's own project
# directory (a fork keeps the terminal's cwd, so that's where the child is
# expected). There is no widen-to-every-project-dir fallback -- the snapshot
# is only meaningful for the one directory it was taken in, and a
# snapshot-less wide scan would just be the same guesswork that kept
# failing, at the cost of hundreds of extra glob() calls over a session. If
# the child never appears in the parent's own directory, resolution stays
# empty and the give-up window (GIVE_UP_SECS) eventually closes it out -- an
# honest "don't know" beats a confident wrong answer.


UUID_MATCH_THRESHOLD = 3   # verified zero-false-positive floor across 8 real fork pairs
                            # (14-508 shared early uuids observed per genuine pair)

GIVE_UP_SECS = 15 * 60     # a fork that hasn't written a matching transcript within 15 minutes
                            # of the retry is not coming (the real gap is sub-second — process
                            # spawn + first write). 15 minutes is generous slack for a slow disk
                            # or a loaded machine while still making sure an abandoned parent
                            # stops costing anything (a re-glob + re-open of every candidate on
                            # every ~2-5s poll) well within a normal session.


_FORKS_CACHE = (None, {})    # (identity key of the file we parsed, parsed dict)

_FORKS_ABSENT = object()     # sentinel identity key: "forks.json did not exist as of
                              # the last stat" — a stable, comparable value in its own
                              # right, so the no-file state memoizes too (see below),
                              # not just the file-exists state.


def _forks_key():
    """Identity of forks.json's current CONTENT: (inode, size, mtime_ns). The
    `_FORKS_ABSENT` sentinel when the file doesn't exist yet (the common case — most
    users never fork) — deliberately NOT `None`/`False`/some other falsy value that a
    caller might accidentally treat as "no key" and skip the memo for; `_load_forks`
    compares this by identity like any other key."""
    try:
        st = os.stat(config.FORKS_FILE)
    except OSError:
        return _FORKS_ABSENT
    return (config.FORKS_FILE, st.st_ino, st.st_size, st.st_mtime_ns)


def _load_forks():
    """The fork records, parsed. Memoized on forks.json's (inode, size, mtime_ns) —
    or, when the file doesn't exist, on the `_FORKS_ABSENT` sentinel — so the repeat
    reads that /api/list used to do are a single `stat` instead of an open+json.parse.
    That includes the common case of a user who has never forked: with no file on
    disk, repeat calls now cost one `os.stat` each instead of one `open()` that
    immediately raises FileNotFoundError and gets caught by `_load_json` — that used
    to run in full on every call because a bare `None` key was deliberately never
    trusted as a memo hit (see the prior revision of this docstring), which made the
    "most users never fork" case exactly the one the memo did NOT help.

    STALENESS THIS CAN INTRODUCE: none in practice, and by construction rather than by
    timing. There is no TTL here — the key is the file's own identity (or its
    confirmed absence), so the cache is invalidated by a real change on disk, not by a
    clock:
      - a WRITE always changes the inode AND the mtime (every writer goes through
        `_save_json`, which writes a NEW temp file and `os.replace`s it in), so the
        next reader's key differs and it re-parses;
      - forks.json APPEARING for the first time changes the key from `_FORKS_ABSENT`
        to a real (inode, size, mtime_ns) tuple, so that transition is caught on the
        very next call too — a newly created file is never stuck behind a stale
        "absent" memo;
      - `_update_forks` additionally bypasses this memo entirely (it re-reads under
        the flock), so the read-modify-write cycle never sees a cached dict.

    The only way to get a stale read is to rewrite forks.json IN PLACE, keeping the
    same inode and byte length, within the same nanosecond of mtime. Nothing does that.
    Deliberately NOT applied to flags/titles/pins/notes: those are read live by design
    and a late-appearing flag or rename is a regression, not an optimisation.

    The returned dict is SHARED — callers must treat it as read-only."""
    global _FORKS_CACHE
    key = _forks_key()
    if _FORKS_CACHE[0] == key:
        return _FORKS_CACHE[1]
    d = {} if key is _FORKS_ABSENT else _load_json(config.FORKS_FILE, {})
    if not isinstance(d, dict):
        d = {}
    _FORKS_CACHE = (key, d)
    return d


def load_forks():
    """Public read-only snapshot of the fork records — the seam `registry.all_sessions()`
    loads ONCE per /api/list and hands to `resolve_fork_child`/`fork_parent_of`, instead
    of each of them re-reading the file once per session (2 x N file reads per poll, on
    an endpoint the SPA polls every few seconds). Read-only: do not mutate the result."""
    return _load_forks()



def _lock_fh(fh, acquire, blocking=True):
    """Exclusive lock on fh's byte 0: fcntl.flock, or msvcrt.locking on Windows."""
    if fcntl is not None:
        mode = (fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB) if acquire else fcntl.LOCK_UN
        fcntl.flock(fh.fileno(), mode)
        return
    fh.seek(0)
    if acquire:
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
    else:
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

def _update_forks(mutate):
    """Read-modify-write forks.json under `_update_json`'s lock (see there for the why)."""
    return _update_json(config.FORKS_FILE, mutate)


def _update_json(path, mutate, strict=False, blocking=True, root_type=dict):
    """Read-modify-write a JSON file (forks.json, last_terms.json, ...) serialized behind an exclusive flock, so
    concurrent callers (record_fork for N different parents, resolve_fork_child
    memoizing a match or a give-up) don't lose each other's write. `_save_json`'s
    unique-temp-name fix only stops writers from clobbering each other's temp
    FILE; without this lock, two interleaved read/modify/write cycles can each
    read the same old dict and the later os.replace silently discards the
    earlier writer's change (observed: 10 concurrent record_fork calls for 10
    different parents, only some survived).

    `mutate(forks_dict)` mutates the dict in place; returning False skips the
    save (the various already-recorded/already-resolved no-op cases), so an
    unnecessary rewrite doesn't happen while holding the lock.

    flock on POSIX, msvcrt.locking (byte 0, blocking) where fcntl is absent."""
    lock_path = path + ".lock"
    lockfh = open(lock_path, "a")
    try:
        if blocking:
            _lock_fh(lockfh, True)
        else:
            _lock_fh(lockfh, True, blocking=False)
        try:
            # deliberately NOT _load_forks(): the whole point of holding the lock is to
            # read the true current on-disk state, and mutating a dict shared with
            # _load_forks' memo would leak this in-progress edit to every reader.
            missing = object()
            forks = _load_json(path, missing)
            if forks is missing:
                if strict:
                    try:
                        os.stat(path)
                    except FileNotFoundError:
                        pass
                    else:
                        raise ValueError("unreadable JSON state")
                forks = root_type()
            elif not isinstance(forks, root_type):
                if strict:
                    raise ValueError("invalid JSON state")
                forks = root_type()
            expired = _expire_notes(forks, time.time()) if path == config.NOTES_FILE else False
            changed = mutate(forks)
            if changed is not False or expired:
                _save_json(path, forks)
        finally:
            _lock_fh(lockfh, False)
    finally:
        lockfh.close()


def load_seen():
    data = _load_json(config.SEEN_FILE, {})
    if not isinstance(data, dict) or not isinstance(data.get("since"), (int, float)):
        def seed(current):
            if not isinstance(current.get("since"), (int, float)):
                current["since"] = time.time()
            else:
                return False
        try:
            _update_json(config.SEEN_FILE, seed)
            data = _load_json(config.SEEN_FILE, {})
        except OSError:
            data = dict(data) if isinstance(data, dict) else {}
            data['since'] = time.time()
    return data if isinstance(data, dict) else {}


def _mark_seen(sid, now, manual):
    def update(data):
        data[sid] = {"at": now, "manual": manual}
        if len(data) > 2000:
            def age(item):
                v = item[1]
                at = v.get("at", 0) if isinstance(v, dict) else 0
                return at if isinstance(at, (int, float)) else 0
            entries = [(key, value) for key, value in data.items() if key != "since"]
            for key, _ in sorted(entries, key=age)[:max(0, len(entries) - 2000)]:
                del data[key]
    _update_json(config.SEEN_FILE, update)


def mark_seen(sid, now=None):
    _mark_seen(sid, time.time() if now is None else now, False)


def mark_unread(sid, now=None):
    _mark_seen(sid, time.time() if now is None else now, True)


# The only thing a Config login leaves behind: when it ended and how (see term_vt._login_finished).
LOGIN_OUTCOMES = {"ok": "logged in", "failed": "login failed", "closed": "login cancelled",
                  "timeout": "login timed out"}


def record_login(outcome, now=None):
    """Stamp config.LAST_LOGIN_FILE with this login's outcome; `ok_at` moves only on "ok". False (nothing
    written) for an unknown outcome. Never raises."""
    if outcome not in LOGIN_OUTCOMES:
        return False
    t = int(time.time() if now is None else now)

    def mutate(d):
        d["at"], d["outcome"] = t, outcome
        if outcome == "ok":
            d["ok_at"] = t
    try:
        _update_json(config.LAST_LOGIN_FILE, mutate)
    except Exception:
        return False
    return True


def load_last_login():
    """{at, ok_at, outcome, label} from config.LAST_LOGIN_FILE, or None when absent or malformed."""
    d = _load_json(config.LAST_LOGIN_FILE, None)
    if not isinstance(d, dict) or d.get("outcome") not in LOGIN_OUTCOMES:
        return None
    at, ok = d.get("at"), d.get("ok_at")
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return None
    if ok is not None and (isinstance(ok, bool) or not isinstance(ok, (int, float))):
        return None
    return {"at": at, "ok_at": ok, "outcome": d["outcome"], "label": LOGIN_OUTCOMES[d["outcome"]]}


def _find_transcript(sid):
    """The one file config.PROJECTS/*/<sid>.jsonl for a KNOWN session id --
    globbing on the filename itself, not a scan of every file's contents."""
    matches = glob.glob(os.path.join(config.PROJECTS, "*", sid + ".jsonl"))
    return matches[0] if matches else ""


def _scan_early(path, max_lines=20):
    """One pass over the first ~max_lines JSON lines of a transcript: the cwd
    off the first line that has one, and the uuid of every line that has one.
    Bookkeeping lines (`type` of `mode` / `queue-operation` / `last-prompt`)
    carry no uuid, and not every line carries a cwd either -- lines missing a
    key are skipped rather than assumed to have it. Tolerates a malformed/
    truncated line (a transcript that's still being written)."""
    cwd = ""
    uuids = []
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for _ in range(max_lines):
                line = fh.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(o, dict):
                    continue
                if not cwd and o.get("cwd"):
                    cwd = o["cwd"]
                if o.get("uuid"):
                    uuids.append(o["uuid"])
    except OSError:
        pass
    return cwd, uuids


def _creation_time(path):
    """The best available CREATION time for `path`: `st_birthtime` where the platform
    provides it -- IT IS populated and meaningful on this machine's APFS volume; an
    empirical check found a real fork child's birthtime within 0.5s of its first
    post-fork message timestamp. `st_birthtime` doesn't exist on every platform's stat
    result (e.g. most Linux filesystems), so this falls back to `st_mtime` there. That
    fallback is WEAKER: mtime is last-MODIFIED, not created, so an unrelated or ancestor
    session that merely gets touched again after the fork instant can still sort ahead
    of the true child on such a platform -- there is simply no more accurate signal
    available there. A single `os.stat()` call feeds both, so this costs nothing extra
    over the old getmtime()-only version."""
    st = os.stat(path)
    bt = getattr(st, "st_birthtime", None)
    return bt if bt is not None else st.st_mtime


_LISTDIR_RETRIES = 3
"""How many times `_list_jsonl_ids` tries `os.listdir()` before giving up and
reporting failure. The failure this guards against (EMFILE, an NFS-style
hiccup) is transient, and the call is cheap, so a couple of immediate retries
clear it without perceptibly delaying record_fork's caller -- see the module
comment's "empty vs failed" section for why giving up must produce `None`,
never a silent `[]`."""

_LISTDIR_RETRY_DELAY = 0.05  # seconds between retries -- short enough that even
                              # all _LISTDIR_RETRIES of them together are imperceptible
                              # against a fork the user is actively watching land


def _list_jsonl_ids(dir_path):
    """The bare session ids (no `.jsonl`) of every transcript currently in
    `dir_path`, or `None` if the listing itself failed after retries -- the
    sentinel `record_fork`'s snapshot depends on to distinguish "genuinely
    empty directory" (a perfectly usable snapshot) from "couldn't find out"
    (not usable at all; see the module comment above). Never returns `[]` on
    a failure. Logs rather than swallowing the failure, once every attempt is
    exhausted, in this codebase's existing `"[ai-tracker] <component>: ..."`
    print style (term_vt.py uses it throughout)."""
    exc = None
    for attempt in range(_LISTDIR_RETRIES):
        try:
            return [f[:-len(".jsonl")] for f in os.listdir(dir_path) if f.endswith(".jsonl")]
        except OSError as e:
            exc = e
            if attempt + 1 < _LISTDIR_RETRIES:
                time.sleep(_LISTDIR_RETRY_DELAY)
    print("[ai-tracker] store: pre_existing snapshot listdir failed for %r after %d attempt(s): %r"
          % (dir_path, _LISTDIR_RETRIES, exc))
    return None


def capture_fork_snapshot(parent_sid):
    """Capture, right now, the THREE facts resolve_fork_child needs and can
    never safely reconstruct later (see the module comment above): the
    parent's own early-uuid fingerprint (`parent_uuids`), the parent
    transcript's own creation time (`parent_ct`, the belt-and-braces "a child
    cannot predate its parent" floor), and — the fix's core piece — the exact
    SET of session ids already sitting in the parent's project directory at
    this instant (`pre_existing`, via `_list_jsonl_ids` -- `None` if that
    listing itself failed, never a silent `[]`).

    MUST be called before the fork's own `execvp` wherever one is about to
    happen (see term_vt._retry_with_fork's call site comment): this is the
    one moment the parent's transcript is guaranteed to exist and be
    readable AND the one moment a "what already exists" snapshot can still
    distinguish a pre-fork sibling from the actual child -- captured any
    later, a fast-writing child could land IN this very snapshot and be
    permanently excluded as "pre-existing".

    Degrades safely when the parent transcript can't be found or read (a
    race with the file not being flushed yet, or something stranger): fields
    come back falsy/`None` rather than raising, and resolve_fork_child treats
    an empty fingerprint, or an unusable `pre_existing`, as "nothing safe to
    match against yet" and stays unresolved (never guesses) until the
    give-up window closes it out."""
    path = _find_transcript(parent_sid)
    _, parent_uuids = _scan_early(path) if path else ("", [])
    parent_dir = os.path.dirname(path) if path else ""
    pre_existing = _list_jsonl_ids(parent_dir) if parent_dir else None
    parent_ct = None
    if path:
        try:
            parent_ct = _creation_time(path)
        except OSError:
            parent_ct = None
    return {
        "parent_uuids": parent_uuids,
        "parent_dir": parent_dir,
        "pre_existing": pre_existing,
        "parent_ct": parent_ct,
    }


def record_fork(parent_sid, cwd, at, snapshot=None):
    """Record that `parent_sid` forked (via --fork-session) at unix time `at`,
    while the terminal's cwd was `cwd`. Idempotent — the retry path may call
    this more than once for the same parent (e.g. if the tracker restarts), so
    an existing record is left untouched rather than overwritten: that would
    either duplicate work or, worse, wipe out an already-fingerprinted or
    already-resolved record.

    `snapshot` has a three-way contract:
      - omitted (`None`): "no snapshot supplied, please self-capture" — this
        function calls `capture_fork_snapshot(parent_sid)` itself, synchronously,
        right here. Fine for a caller with no exec race to worry about (every
        direct `record_fork(sid, cwd, at)` call in this project's own test
        suite relies on this fallback for convenience) — but production's
        fork-retry path (term_vt._retry_with_fork) never relies on it, because
        self-capturing here would run AFTER the fork's own exec, reopening the
        exact pre-exec-vs-post-exec race the snapshot-before-exec design exists
        to close.
      - a dict: MUST be `capture_fork_snapshot(parent_sid)`'s return value,
        captured BEFORE the fork's own exec by the caller that knows when that
        is (term_vt._retry_with_fork does exactly this — see its call site
        comment). Used as given, never re-captured.
      - a dict with `pre_existing: None`: an explicit "the pre-exec capture
        failed" sentinel (also produced by term_vt._retry_with_fork, in its
        `except` branch). Still used as given — NOT treated as "omitted" — so
        `resolve_fork_child`'s refuse-gate (see its docstring) correctly leaves
        the fork unresolved instead of silently self-capturing post-exec."""
    def mutate(forks):
        if parent_sid in forks:
            return False
        snap = snapshot if snapshot is not None else capture_fork_snapshot(parent_sid)
        forks[parent_sid] = {
            "at": at,
            "cwd": cwd,
            "child": "",
            "abandoned": False,
            "parent_uuids": snap.get("parent_uuids") or [],
            "parent_dir": snap.get("parent_dir") or "",
            "pre_existing": snap.get("pre_existing"),   # None == unusable snapshot; [] == genuinely empty
            "parent_ct": snap.get("parent_ct"),
        }
    _update_forks(mutate)


def resolve_fork_child(parent_sid, forks=None):
    """The session id `parent_sid` forked into, or "" if it isn't a recorded
    fork parent at all, the fork hasn't matched anything yet, or resolution
    was abandoned (see GIVE_UP_SECS).

    FAST PATHS (single dict lookup, no filesystem I/O): not a recorded fork
    parent; already abandoned; already memoized.

    Otherwise a candidate must pass TWO EXACT gates (module comment above has
    the full rationale/evidence):
      1. NOT a member of `pre_existing` — the snapshot of session ids that
         already existed in the parent's directory at fork time. This is the
         fix: a file that was already there cannot be the child, whatever its
         timestamps say, so this alone rules out ancestors, unrelated older
         sessions, and touched-mtime files that fooled three prior rounds.
         `pre_existing` itself is a SENTINEL, not just a list: `None` means
         the snapshot's own `os.listdir()` failed at record time (see
         `_list_jsonl_ids`) and there is nothing safe to check membership
         against, so this function REFUSES to resolve at all in that case —
         stays unresolved and is retried on the next poll — rather than
         treating a failed listing as an empty one and letting gate 1 become
         a silent no-op (which is exactly what fell back to the ordering
         heuristic that broke rounds 1-3). A genuinely empty directory (`[]`,
         listdir succeeded and found nothing) is fully usable and does NOT
         trigger this refusal.
      2. UUID-overlap with the parent's fingerprint >= UUID_MATCH_THRESHOLD.
    Both are exact facts, never a guess. A belt-and-braces floor additionally
    requires the candidate's own creation time to be at-or-after the PARENT
    TRANSCRIPT's creation time (`parent_ct`) — a child cannot predate its
    parent. Among candidates that pass all of that, the one picked is the
    EARLIEST-CREATED (see _creation_time), tie-broken explicitly by session
    id — this ordering is now only a POLICY choice for a genuinely ambiguous
    case (the same parent forked twice in one window), never load-bearing for
    excluding an ancestor or a stranger; that job belongs to gate 1.

    The search is narrowed to the parent's own project directory (a fork
    keeps the terminal's cwd, so that's the expected location) and does NOT
    widen to every project directory — see the module comment for why a
    widen fallback was removed rather than fixed: the snapshot is only
    meaningful for the directory it was taken in. If the parent's own
    directory was never captured (or the child hasn't shown up there yet),
    resolution stays "" and is retried on the next poll until GIVE_UP_SECS.

    MEMOIZED once resolved (or abandoned): later calls are a single dict
    lookup, no re-scan. This is called once per session on every ~2s poll
    (registry.all_sessions()/parse_any()), so an unmemoized scan -- or a scan
    that never gives up on a parent that will never resolve -- would be a
    real performance bug.

    `forks` is an ALREADY-LOADED record map (see load_forks). A caller in a
    per-session loop passes it so the file is read once for the whole loop
    instead of once per session; omitting it reads (memoized) per call, which
    is right for the one-off callers like parse_any()."""
    forks = _load_forks() if forks is None else forks
    rec = forks.get(parent_sid)
    if not isinstance(rec, dict):
        return ""                        # not a fork parent — no I/O beyond the one read above
    if rec.get("abandoned"):
        return ""                        # gave up already — no I/O beyond the one read above
    child = rec.get("child")
    if child:
        return child                     # memoized — no filesystem scan

    at = rec.get("at", 0)
    if time.time() - at > GIVE_UP_SECS:
        def give_up(f):
            r = f.get(parent_sid)
            if not isinstance(r, dict) or r.get("child") or r.get("abandoned"):
                return False
            r["abandoned"] = True
            r.pop("pre_existing", None)   # dead weight once resolution has given up (defect 3)
        _update_forks(give_up)
        return ""

    parent_uuids = set(rec.get("parent_uuids") or [])
    if not parent_uuids:
        return ""   # no fingerprint captured at record time — nothing safe to match against yet

    parent_dir = rec.get("parent_dir") or ""
    if not parent_dir or not os.path.isdir(parent_dir):
        return ""   # nowhere safe to look yet — no widen fallback (see module comment); retried later

    pre_existing_field = rec.get("pre_existing")
    if pre_existing_field is None:
        return ""   # snapshot listdir failed at record time — unusable; never guess (see gate 1 above)
    pre_existing = set(pre_existing_field)
    parent_ct = rec.get("parent_ct")
    cwd = rec.get("cwd", "")

    candidates = []                      # (creation_time, sid, path) for every file that survives both gates
    for path in glob.glob(os.path.join(parent_dir, "*.jsonl")):
        sid = os.path.basename(path)[:-len(".jsonl")]
        if sid == parent_sid or sid in pre_existing:
            continue                     # gate 1 (exact): never the parent itself, never something that pre-dates the fork
        try:
            ct = _creation_time(path)
        except OSError:
            continue
        if parent_ct is not None and ct < parent_ct:
            continue                     # belt-and-braces: a child cannot be older than its own parent transcript
        candidates.append((ct, sid, path))
    # Earliest-created candidate first; ties broken EXPLICITLY by session id so the
    # answer is stable across runs rather than an unstated side effect of glob's
    # filesystem-dependent order. This ordering is a POLICY tie-break among candidates
    # that already cleared both exact gates -- see the module comment's fork-of-a-fork
    # example for why it is not, itself, what makes the answer correct.
    candidates.sort(key=lambda t: (t[0], t[1]))

    for _, sid, path in candidates:
        c_cwd, c_uuids = _scan_early(path)
        if cwd and c_cwd != cwd:
            continue                     # cheap prefilter (avoids the set-intersection below) — still not the decision
        if len(parent_uuids.intersection(c_uuids)) >= UUID_MATCH_THRESHOLD:
            def set_child(f, _sid=sid):
                r = f.get(parent_sid)
                if not isinstance(r, dict) or r.get("child"):
                    return False
                r["child"] = _sid
                r.pop("pre_existing", None)   # dead weight once resolved (defect 3) -- up to ~20KB/record
            _update_forks(set_child)
            return sid

    return ""                            # not written yet, or nothing matched — retried later (until give-up)


def fork_parent_of(child_sid, forks=None):
    """Reverse of resolve_fork_child: the recorded fork parent that has
    ALREADY resolved to this session id, or "". Only looks at what's already
    memoized in forks.json — it never itself triggers a directory scan, so
    it's as cheap as the (tiny) record is small.

    `forks` is the same already-loaded map resolve_fork_child takes, for the
    same reason: registry.all_sessions() calls this once per session and must
    not re-read the file each time."""
    for parent_sid, rec in (_load_forks() if forks is None else forks).items():
        if isinstance(rec, dict) and rec.get("child") == child_sid:
            return parent_sid
    return ""


# --- Setup and Help prose overrides -----------------------------------------
# App-owned, gitignored state: only the prose a local caller edited in Setup and Help,
# keyed by target -> field -> {text, at, base}. Checks, actions, prerequisites, setting
# keys and agent prompts never live here (help_content.EDITABLE_FIELDS is the allowlist
# both the route and the merge enforce). Read live; a malformed file reads as no edits.

class HelpOverridesFull(ValueError):
    """The override file hit its entry/byte cap; the route maps this to 413."""


def load_help_overrides():
    data = _load_json(config.HELP_OVERRIDES_FILE, {})
    return data if isinstance(data, dict) else {}


def set_help_override(target, field, value, base_hash, now):
    """Set one prose field under the file lock, enforcing the entry/byte caps."""
    help_content = __import__('aitracker.help_content', fromlist=['help_content'])

    def mutate(data):
        entries = data.get("entries")
        if not isinstance(entries, dict):
            entries = {}
            data["entries"] = entries
        item = entries.get(target)
        if item is None:
            if len(entries) >= help_content.OVERRIDES_MAX_ENTRIES:
                raise HelpOverridesFull("help edits are full (256 KiB)")
            item = {}
            entries[target] = item
        if not isinstance(item, dict):
            raise ValueError("invalid help override entry")
        item[field] = {"text": value, "at": now, "base": base_hash}
        data["version"] = 1
        if len(entries) > help_content.OVERRIDES_MAX_ENTRIES or \
                len(json.dumps(data, indent=2).encode("utf-8")) > help_content.OVERRIDES_MAX_BYTES:
            raise HelpOverridesFull("help edits are full (256 KiB)")
    _update_json(config.HELP_OVERRIDES_FILE, mutate, strict=True)


def reset_help_override(target, field=None):
    """Remove one field, or every field of one target ("Reset to built-in")."""
    def mutate(data):
        entries = data.get("entries")
        if not isinstance(entries, dict) or target not in entries:
            return False
        if field is None:
            del entries[target]
            return True
        item = entries.get(target)
        if not isinstance(item, dict) or field not in item:
            return False
        del item[field]
        if not item:
            del entries[target]
        return True
    _update_json(config.HELP_OVERRIDES_FILE, mutate, strict=True)

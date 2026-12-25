# Setup and Help — adversarial review, Scope A (server, checkpoint A)

Reviewed: `help_content.py`, `help_state.py`, the `/api/help`, `/api/help/state`, `/api/help/override`
routes, the `expect` CAS in `server.py`, `config.LOCAL_ONLY_KEYS`, the `cfg` counter in `events.py`,
`store.py`'s override helpers, and the five test modules. Assume-the-implementer-lied posture.
Verdict: the guard layering (local/readonly/secret blanking), the override allowlist and the drift
tests are all sound and would go red. Two real findings below.

## Findings

### 1. [medium] The `expect` compare-and-set is not atomic — a concurrent write still loses an update

- **Defect.** `POST /api/config` `{key, value, expect}` does its read → compare → write with the
  *unlocked* `_load_json` / `_save_json` pair under a `ThreadingHTTPServer`
  (`aitracker/server.py:1210` reads `config.CONFIG_FILE`, `1219–1230` compares `expect`, `1231–1234`
  writes with no lock). `store._save_json` (`store.py:29`) uses a unique temp name + `os.replace`,
  which is atomic *per write* but does not serialize the read-modify-write cycle — the exact race the
  flocked `store._update_json` (`store.py:882`, used correctly for `set_help_override`) exists to
  prevent. The route's own comment even recomments the overwrite ("so an Undo in one tab cannot
  overwrite a change made in another tab") — a guarantee the code does not deliver.
- **Repro.** Two tabs preview the same `MAX_TERMS = 5`, both send `expect: 5`; tab A sets `value: 7`,
  tab B sets `value: 9` (concurrently, or B striding A's window). Both threads read `{MAX_TERMS: 5}`,
  both pass `current == expected`, both write; the second `os.replace` wins and one edit is silently
  lost with two HTTP 200s and zero 409s. A 409 should have been returned to whichever wrote second.
- **Fix direction.** Make the read-compare-write atomic. Keep the `expect` semantics and the 409 →
  `current` contract unchanged; keep `_save_json`'s atomic-swap temp-name behaviour (other writers
  rely on it).
- **The way.** Move the CAS into the flocked helper: add a `mutate`-style callback to `store._update_json`
  (or a new `store._cas_json(path, key, coerced, expect_fn, apply_fn)`) so the compare (`current != expected`)
  happens *inside* the same `flock` critical section as the save, exactly as `set_help_override` already
  does. Have `server.py` call it instead of the inline `_load_json` / `_save_json` at lines 1210–1234.
- **Test.** A concurrency unit test: boot `Server` (as `test_config_cas.py` does), fire N (≥2) threads
  each POSTing `/api/config` with the same `expect` and a different `value` for the same key, then
  assert exactly one 200 and the rest 409 (or that the final stored value equals exactly one of the
  sent values and a 409 was produced for at least one loser). Goes red today (multiple 200s, last-write-wins).

### 2. [low] `/api/help` serves local filesystem paths to non-local / read-only viewers

- **Defect.** `GET /api/help` (`server.py:680–684`) returns the manifest to every caller with no local
  or read-only gate. The manifest's `agents` block (`help_content.py:1108–1109`) is built from
  `RENDERED_PROMPTS`, where `_render_prompt` (`help_content.py:903`) has already substituted
  `HOOK_PATH` (`help_content.py:35`, a `realpath` under the user's home: e.g.
  `/Users/<name>/Documents/Projects/AIengg/ai-tracker/hooks/drain-notes.py`) and `SETTINGS_PATH`
  (`help_content.py:36`, `~/.claude/settings.json` expanded). A tunnelled or LAN visitor with the
  auth token therefore learns the operator's username and checkout path — precisely what the
  `help_state` data note ("Its non-local answer carries no … local facts") was written to keep back,
  but that note only covers `/api/help/state`, not `/api/help`.
- **Repro.** `GET /api/help` with `CF-Connecting-IP` set (proxied visitor, no auth bypass needed —
  GET is not local-gated): the body contains `os.path.expanduser("~")`'s value and the repo path.
  Expected: those paths absent for a non-local caller, as they are in `/api/help/state`.
- **Fix direction.** Blank the local path material only for non-local/read-only callers, not the
  content itself: a local caller still sees the rendered prompts; the step/action/checks stay intact
  everywhere.
- **The way.** In `help_content.manifest()` (or the `/api/help` route), when the caller is not local,
  render `agents[].prompt` (and any other `{hook}`/`{settings}`-carrying reference text) with a neutral
  placeholder, or drop the `agents[].prompt` values the way `help_state.state()` blanks `NOTIFY_CMD`.
  Pass `_local_caller(self)[0]` into `manifest()` exactly as `help_state.state()` already receives it.
- **Test.** Extend `TestHelpRoutes` (`tests/test_help_state.py`): GET `/api/help` with a proxied header
  and assert `os.path.expanduser("~")` (and the `hooks/drain-notes.py` path) does not appear in the raw
  body, while a local GET still contains it. Red before the fix.

## Clean fix list

1. `store._update_json`-style flocked compare-and-set for `POST /api/config`'s `expect`
   (`server.py:1210–1234`) + the concurrency regression test.
2. Local-path blanking for non-local callers in the `/api/help` manifest (`help_content.py:903/1108`,
   `server.py:680`) + the proxied-GET leak test.

Not raised (considered, dismissed): the `NOTIFY_CMD` blanking at `server.py:1228–1229` is unreachable in
production (LOCAL_ONLY 403 fires first) but is harmless, tested defense-in-depth — leave it. The
override write path, the `cfg` SSE counter, `default_of`, and the drift tests are correct.
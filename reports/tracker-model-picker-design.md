# Tracker model picker — design (before the technical plan)

Status: **design for review**. No technical plan, no code yet. Built from three read-only exploration
legs against worktree HEAD `41bfce3` (fresh `personal/main`); all 26 handover seams verified unchanged.
Contract: `~/Documents/Projects/AIengg/openrouter-poc-context/tracker-model-picker-handover.md`.

Goal: pick a model per **role** (main/planner, implementer, reviewer, cheap) in the tracker — from
Anthropic (subscription) and/or OpenRouter (org allowlist) — and launch the session through `claude-mix`.

---

## 1. Today

```mermaid
flowchart LR
  subgraph SPA["Browser (SPA)"]
    D["New-session dialog<br/>ext_launch.js:300-340"]
    C["Config → Model gateway<br/>ext_cr_dialogs.js:2203"]
  end
  subgraph SRV["Tracker server"]
    PTY["POST /api/term/pty<br/>term_vt.open_pty :3157"]
    OPEN["POST /api/term/open<br/>term_launch.open_terminal :166"]
    RA["term_gate.resume_argv :752"]
    GW["gateway_of(last model) :17<br/>launcher(gw) :40"]
  end
  D -- "{gateway?}" --> PTY
  C -- "GATEWAY default" --> PTY
  PTY -- "new: [launcher(gw)]" --> CLI["claude  |  openrouter launcher"]
  OPEN --> RA --> GW --> CLI
```

- The only per-launch knob is `gateway`. **No model or role field exists anywhere** in the launch path.
- Resume ignores the request and Config: it re-derives the launcher from the session's last model id.
  A `claude-mix` session's main model is `claude-opus-5-5` (no `/`) → `gateway_of` says *anthropic* →
  **resumes on plain `claude` and silently loses the role mix.** This is the bug the design must close.

## 2. What claude-mix is (verified on disk)

`~/.local/bin/claude-mix` is a thin wrapper ending in `exec env … claude "$@"`. Roles are **env vars,
not flags**; a LiteLLM proxy on `127.0.0.1:4010` (`litellm.yaml`) serves the `or-*` aliases.
It writes **no marker file**, and no transcript on disk contains an `or-*` id or the word claude-mix.

## 3. Role → slot mapping (the core idea)

Claude Code already has one model slot per tier; `claude-mix` fills them. A "role" in the tracker is
just a friendly name for a slot.

```mermaid
flowchart LR
  R1["Main / planner"]  --> E1["ANTHROPIC_MODEL"]                 --> U1["the session itself"]
  R2["Implementer"]     --> E2["ANTHROPIC_DEFAULT_SONNET_MODEL"]  --> U2["model: sonnet agents<br/>(or-implementer)"]
  R3["Reviewer"]        --> E3["ANTHROPIC_DEFAULT_FABLE_MODEL"]   --> U3["model: fable agents<br/>(or-reviewer)"]
  R4["Cheap"]           --> E4["ANTHROPIC_DEFAULT_HAIKU_MODEL"]   --> U4["model: haiku agents<br/>(Explore, gate-runner, sweeper)"]
  X["model: opus agents<br/>(plan, research, adversarial review)"] -.-> E5["ANTHROPIC_DEFAULT_OPUS_MODEL<br/>not set by claude-mix today"]
```

The dotted line is why **decision 4** exists: rule 3's ALWAYS-`opus` legs land in a slot claude-mix
doesn't touch, so in a mix session they stay on Anthropic Opus unless the rule says otherwise.

## 4. Target components

```mermaid
flowchart LR
  subgraph SPA["Browser (SPA) — renders only"]
    CFG["Config → Models<br/>role defaults"]
    DLG["New-session dialog<br/>role pickers, prefilled from defaults"]
  end
  subgraph SRV["Tracker server — owns policy"]
    CAT["GET model catalog<br/>Anthropic ids + OpenRouter allowlist"]
    VAL["launch: validate every role id<br/>against the catalog"]
    TBL["fixed role→env table"]
    SC[("app-owned sidecar<br/>sessionId → launcher + roles")]
    RES["resume_argv:<br/>sidecar first, gateway_of second"]
  end
  subgraph MAC["This machine"]
    MIX["claude-mix<br/>(shutil.which)"] --> CL["claude CLI"]
    CL -- "claude-* ids" --> ANT["Anthropic (subscription)"]
    CL -- "or-* / OpenRouter ids" --> LL["LiteLLM :4010"] --> OR["OpenRouter"]
  end
  ALLOW[["org allowlist source<br/>(decision 2)"]] --> CAT
  CAT --> CFG & DLG
  DLG -- "roles{main,implementer,reviewer,cheap}" --> VAL --> TBL --> MIX
  VAL --> SC
  SC --> RES --> MIX
```

Principles carried from the repo rules:
- **Server owns policy** — the list of allowed models and the defaults come from the server; the SPA never
  hard-codes a model id.
- **Request never supplies argv.** argv is a fixed table (`[claude-mix, --session-id, <uuid>]`); the only
  request-derived values are role ids, and each must be a member of the server's catalog or the launch is
  refused (trust boundary).
- **One seam** — the sidecar lookup lives inside `resume_argv`, so every resume path (`/api/term/open`,
  `/api/term/pty`, `registry.resume_cmd`) inherits it.

## 5. New session — sequence

```mermaid
sequenceDiagram
  actor U as You
  participant S as SPA dialog
  participant T as Tracker server
  participant F as sidecar (app state)
  participant M as claude-mix → claude
  U->>S: New session, open "Models"
  S->>T: GET catalog
  T-->>S: allowed ids per provider + your saved defaults
  U->>S: pick main / implementer / reviewer / cheap
  S->>T: POST /api/term/pty {mode:new, roles:{…}}
  T->>T: every id ∈ catalog? else 400
  T->>T: sid = new uuid
  T->>F: record sid → {launcher: claude-mix, roles}
  T->>M: spawn [claude-mix, --session-id, sid] + role env
  M-->>U: session running in the tracker terminal
```

`--session-id` lets the tracker know the id *before* the session starts, so the sidecar is written up
front instead of scraped later from `~/.claude/sessions/<pid>.json` (the plan verifies the flag).

## 6. Resume — how a claude-mix session is recognised (decided)

```mermaid
flowchart TD
  A["Resume session sid"] --> B{"sid in tracker sidecar?"}
  B -- yes --> C{"saved role ids still allowed<br/>and claude-mix installed?"}
  C -- yes --> D["claude-mix --resume sid<br/>+ same role env"]
  C -- no --> E["refuse with a clear reason<br/>(never silently fall back)"]
  B -- no --> F["today's path: gateway_of(last model)<br/>→ claude | openrouter launcher"]
```

**Decision: a tracker-owned sidecar** (app state written via `store._update_json`, like
`last_terms.json`). Why: nothing on disk distinguishes a mix session — same main model id, no marker,
no `or-*` ids seen in transcripts. Only the tracker knows, at launch time, that it used claude-mix.
**Ceiling:** mix sessions started *outside* the tracker still resume on plain `claude` (same as today).
Upgrade path, only if needed: detect `or-*` model ids in the transcript, once a live run proves LiteLLM
echoes them.

## 7. The 4 decisions (from the handover) — my recommendation

| # | Decision | Options | Recommendation |
|---|---|---|---|
| 1 | Where you pick | Config defaults · New-session dialog · both | **Both, one component**: Config saves role defaults; the dialog shows them prefilled and collapsed ("Models ▸") so a normal launch stays one click. |
| 2 | Source of the OpenRouter model list | openrouter-poc plugin file · tracker `config.json` | **Plugin file**: it's the org allowlist already; copying it into `config.json` creates a second list that drifts. The tracker reads, never writes it. |
| 3 | Where claude-mix lives | `~/.local/bin` + `~/.config` (as now) · versioned in `scripts/` + Config install button | **Leave it where it is**; resolve with `shutil.which` like `agent_cli`, and show "claude-mix not found" in Config. An installer button is a new write path + rule-6 exception for no user gain today. |
| 4 | Rule-3 exception for claude-mix sessions | add a line in `~/.claude/rules/03-model-ladder.md` · don't | **Add one narrow line**: in a claude-mix session, `model:` names the *tier*; the model behind it is the one picked at launch. Your global rules file — your call. |

## 7a. Decisions — user answers, 2026-12-02 (these supersede the recommendations in §7)

| # | Question | User's answer (as given) | Design consequence |
|---|---|---|---|
| 1 | Where to pick | "Both (Recommended)" | Config role defaults + New-session dialog prefilled, collapsed. |
| 2 | OpenRouter list source | "1, add a small field, where the user can feed the models as well. and have a future capability gap where we can spawn the models dynamically from the OR API key itself, if possible" | Catalog = plugin allowlist file ∪ user-added ids (small Config field, stored in tracker config). **Future gap:** list models from the OpenRouter API with the saved key — needs a new outbound-network exception (today only `GET /api/v1/key` is allowed). |
| 3 | Where claude-mix lives | "1, if the wrapper is missing, I would expect the app to build that wrapper itself and install it for the user" | Stays in `~/.local/bin`; app installs it when missing → new rule-6 write exception. |
| 4 | Rule-3 / opus slot | "Expose an opus-tier role too" | **5 roles**: main, opus-tier (plan/research/review legs → `ANTHROPIC_DEFAULT_OPUS_MODEL`), implementer, reviewer, cheap. No rule-3 edit. |
| 5 | LiteLLM ids | "Verify first (Recommended)" | Read-only haiku check of claude-mix + litellm.yaml before the plan. |
| 6 | Auto-install scope | "2, notify the user that it will install LiteLLM" | App installs wrapper + litellm.yaml **and LiteLLM itself**, after a notice/confirm that it will install LiteLLM; tracker manages the proxy. Rule-6 exception covers the package install + proxy process. |
| 7 | Resume when saved models disallowed / claude-mix missing | "use the default ones which has been used for them to spawn up that agent." | Resume always re-applies the role models recorded at launch (sidecar), even if the allowlist changed; if claude-mix is missing, reinstall per #6 first. (Interpretation — confirm.) |
| 8 | Mix sessions started outside the tracker | "Accept + log a gap (Recommended)" | Tracker-only sidecar; **gap:** transcript-based detection once LiteLLM's id echo is proven. |

### Deliverable after ship — capability-gap handover (user, 2026-12-02)
> "for the capability gap, once all of these is implemented I would like to have the handover prompt and script for that. on top of this implementataion"

After this feature is implemented and pushed, produce — on top of the shipped code — a **handover file + paste-able
prompt + script** for each logged gap: (a) list OpenRouter models dynamically from the saved OR API key
(new outbound-network exception needed); (b) recognise claude-mix sessions started outside the tracker
(transcript `or-*` detection, once LiteLLM's id echo is proven). Status: **not discharged** until delivered.

### 7b. Consequence of §9 — catalog-wide aliases (proposed, awaiting sign-off)

LiteLLM has no OpenRouter pass-through, and the proxy is **shared and long-lived** (claude-mix restarts it
when `litellm.yaml` is newer). Rewriting the yaml per launch would restart it under every running mix
session. So: the tracker writes **one alias per catalog model** (allowlist ∪ user-added ids) into a
tracker-owned block of `litellm.yaml`; role env vars carry those alias names. The yaml changes only when the
**catalog** changes, never on an ordinary launch.

```mermaid
flowchart LR
  CAT["catalog changes<br/>(allowlist file or user-added id)"] --> GEN["tracker regenerates its alias block<br/>in litellm.yaml"]
  GEN --> Q{"any mix session live?"}
  Q -- no --> RS["proxy restarts on next claude-mix launch<br/>(existing mtime check)"]
  Q -- yes --> W["warn in Config: 'N mix sessions live —<br/>new models apply after they finish'"]
  L["ordinary launch"] --> ENV["role env = alias names<br/>(no yaml write, no restart)"]
```

## 8. Unknowns the technical plan must settle first

1. **Does LiteLLM accept any OpenRouter id, or only the `or-high/mid/low` aliases in `litellm.yaml`?**
   If aliases only, picking a model means rewriting the alias map (and restarting the proxy) instead of
   just setting env — this is the biggest shape question in the design.
2. **Do `claude-*` ids go direct to Anthropic or through the proxy** in a claude-mix session (and so use
   the subscription login either way)?
3. Whether `claude --session-id <uuid>` is honoured by the installed CLI version.
4. A new rule-6 (conventions.md) exception paragraph is likely needed: the tracker launching `claude-mix`
   with request-selected (catalog-validated) env values.

## 9. Verified unknowns (haiku, read-only)

Read-only check of `~/.local/bin/claude-mix`, `~/.config/claude-mix/{litellm.yaml,hooks.py,README.md,litellm.log}`. Nothing launched, no network.

1. **Fixed aliases only; no OpenRouter wildcard.** `litellm.yaml:4-11` has `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5` and `"anthropic/*"` (`litellm_params: { model: "anthropic/*" }`). `litellm.yaml:14-28` has `or-high` / `or-mid` / `or-low`, each pinned to `anthropic/<vendor>/<model>` with `api_base: https://us.openrouter.ai/api`. There is no `openrouter/*` or `*` route. The `anthropic/*` catch-all forwards to Anthropic (no `api_base`), so a client id like `anthropic/moonshotai/kimi-k3` would not reach OpenRouter. An arbitrary OR id needs a yaml edit. README.md:24 says model ids may change only to the org-allowed list.
2. **claude-* goes through the proxy.** `claude-mix:43` sets `ANTHROPIC_BASE_URL=http://127.0.0.1:$PORT`, so `claude-*` also hits LiteLLM. `litellm.yaml:3` says no `api_key` is set for those routes, so Claude Code's OAuth `Authorization` header is forwarded to Anthropic (subscription auth). `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are unset (`claude-mix:42`). The proxy master key goes in `x-litellm-api-key` via `ANTHROPIC_CUSTOM_HEADERS` (`claude-mix:40`). `hooks.py:6` strips `x-litellm-api-key` and `authorization` only for `*.openrouter.ai` upstreams (`hooks.py:10`), so claude-* keeps the OAuth token. Live behaviour not run, so not verified end to end.
3. **Caller values survive for all five role vars, but OPUS is not set by the wrapper.** `claude-mix:45-48` use `${VAR:-default}` for `ANTHROPIC_MODEL`, `_DEFAULT_SONNET_MODEL`, `_DEFAULT_FABLE_MODEL` and `_DEFAULT_HAIKU_MODEL`, so a non-empty caller value wins. No `ANTHROPIC_DEFAULT_OPUS_MODEL` line appears anywhere in the `exec env` (`claude-mix:42-49`), and the `exec env` only `-u`-unsets the four vars at `claude-mix:42`. A caller-set `ANTHROPIC_DEFAULT_OPUS_MODEL` therefore passes through unchanged. The wrapper comment at `claude-mix:41` says the opus tier is left unset on purpose.
4. **Yes.** `claude --help` lists `--session-id <uuid>` (line 225, "Use a specific session ID for the…") and `-r, --resume [value]` (line 210).
5. **uv tool, not a venv the wrapper builds.** `~/.local/bin/litellm` is a symlink to `~/.local/share/uv/tools/litellm/bin/litellm`, with `litellm v1.110.2` from `uv tool list`. The wrapper starts it with `nohup env … "$HOME/.local/bin/litellm" --config ~/.config/claude-mix/litellm.yaml --host 127.0.0.1 --port $PORT` (`claude-mix:30-37`). It runs in the background as a long-lived process. The PID goes to `~/.config/claude-mix/litellm.pid`, and output goes to `litellm.log`. Each launch reuses it if the PID owns the port, restarts it if `litellm.yaml` or `hooks.py` is newer, and refuses if another process holds the port. `--stop` kills it. Install/uninstall per README.md:39.

## 10. Wrapper survey (haiku, read-only)

**Launcher today (ai-tracker).** The config key is `OPENROUTER_LAUNCHER`, a config.json-only string (no env var); the built-in default is empty, meaning not configured. It is declared at `aitracker/config.py:344` and resolved by `resolve_openrouter_launcher` at `aitracker/config.py:562-566` (the `OPENROUTER_LAUNCHER` default is set at `config.py:662`). The gateway choice `GATEWAY` (`anthropic` default, or `openrouter`) is at `config.py:343` and `resolve_gateway` at `config.py:552-560`.
- Resolution (`aitracker/gateway.py:23-34`, `or_launcher()`): empty means "not configured". A value containing `/` is used as a path after `expanduser`. A bare name goes through `shutil.which`. It is usable only if it is an existing regular file with `os.X_OK`, returned as `abspath`. `launcher()` (`gateway.py:40-48`) raises `GatewayError` rather than falling back to plain `claude`. `openrouter_configured()` (`gateway.py:36-37`) feeds the server-judged `OPENROUTER_CONFIGURED` flag. There is no example default such as `claude-or`; the user sets it.
- Editable in Config: yes. The dialog row is `serverRow('OpenRouter launcher', 'OPENROUTER_LAUNCHER', ...)` at `aitracker/web/ext_cr_dialogs.js:2212-2214` (a text field, trimmed on commit). The `GATEWAY` segmented control is at `ext_cr_dialogs.js:2203-2206`. The "launcher not configured" note is at `ext_cr_dialogs.js:2208-2210`, driven by the server flag. `OPENROUTER_LAUNCHER` is re-read after save at `ext_cr_dialogs.js:2039-2041`. The row is labelled under "Terminal" in the gateway hint text (`gateway.py:24-28`).

**Wrappers found on this machine.** Searched every PATH dir plus `~/.local/bin` (`~/bin` does not exist) for names beginning `claude`, and content-scanned 292 small (<64 KiB) executables in the non-system PATH dirs (`/opt/homebrew/bin`, `/usr/local/bin`, pyenv shims, dotnet, docker, `~/.local/bin`, Python framework bins). `/usr/bin`, `/bin` and `/System` were not content-scanned.
- `~/.local/bin/claude`: symlink to `/Users/pritammondal/.local/share/claude/versions/2.1.334`, which is a Mach-O binary and is the real claude. Excluded from the wrapper list.
- `~/.local/bin/claude-or`: regular bash script (`/Users/pritammondal/.local/bin/claude-or`, 2436 bytes). Sources `${OPENROUTER_POC_DIR:-~/.config/openrouter-poc}/lib.sh`, which defines `or_key`, `or_claude_bin` and the `OR_*` defaults. It uses no proxy port; it calls `OR_BASE_URL`, which defaults to `https://us.openrouter.ai/api`. Env vars are hard-set via `export` (lines 15-22): `OPENROUTER_API_KEY`, `ANTHROPIC_BASE_URL=$OR_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY=""`, `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL` from `OR_M_{HIGH,MID,LOW}`, and `CLAUDE_CODE_SUBAGENT_MODEL`. Some are conditional: `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS` (unless `OR_DISABLE_BETAS=0`), `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, `CLAUDE_CODE_AUTO_MODE_MODEL`. Config dir: `~/.config/openrouter-poc/` (`env`, `key`, `settings.json`). Final line (line 39): `exec "$claude_bin" "${args[@]}" "$@"`, where `claude_bin` is `command -v claude` falling back to `~/.local/bin/claude`, and args begin with `--model "$OR_M_START"` plus `--settings` if present.
- `~/.local/bin/claude-mix`: regular bash script (3406 bytes), a LiteLLM proxy launcher. Port `${CLAUDE_MIX_PORT:-4010}` on 127.0.0.1. Config dir `~/.config/claude-mix/` (`litellm.yaml`, `master.key`, `ca-bundle.pem`, `hooks.py`, `litellm.pid`, `litellm.log`). It starts `~/.local/bin/litellm --config litellm.yaml` if the proxy is not up, and refuses a port held by a foreign process. It sources the same `openrouter-poc/lib.sh` for the key. Env (hard-set in the `exec env` block, lines 42-48): `ANTHROPIC_BASE_URL=http://127.0.0.1:$PORT`, `ANTHROPIC_CUSTOM_HEADERS` (master key), and `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_{SONNET,FABLE,HAIKU}_MODEL` as `${VAR:-default}` (defaults `claude-opus-5-5`, `or-high`, `or-mid`, `or-low`). It unsets `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENROUTER_API_KEY`, `CLAUDE_CODE_SUBAGENT_MODEL`. Final line (line 49): `claude "$@"`, a bare name resolved on PATH.
- Neither wrapper sets `OPENROUTER_LAUNCHER`. Neither is the configured launcher unless the user points the key at it.

**Proposed detection signature.** A file is a claude wrapper if all of these hold:
1. It is a text file, `grep -Iq .`, and under 64 KiB.
2. It is executable and its first line is `#!`.
3. It contains `ANTHROPIC_BASE_URL` (as `export ANTHROPIC_BASE_URL=` or `ANTHROPIC_BASE_URL=`).
4. It exec's claude: a line matching `^\s*(exec\s+.*\s)?"?\$?\{?[A-Za-z_]*claude[A-Za-z_}"]*"?` in the exec position, or simply `grep -Eq 'exec .*claude|^\s*claude "\$@"'`. This is the check that separates it from other tools.

Precise version: `grep -Iq '^#!' f && grep -q 'ANTHROPIC_BASE_URL' f && grep -Eq '(^|[[:space:]])(exec[[:space:]]+.*)?claude[[:space:]]+"\$@"|exec[[:space:]].*claude' f`. This matches both `claude-or` (line 39) and `claude-mix` (line 49, via the `claude "$@"` form). Known false positives: a helper that exports `ANTHROPIC_BASE_URL` for a non-claude tool and mentions `claude` only in a comment (the exec-line check excludes this unless it also exec's something named claude); a generic `ANTHROPIC_DEFAULT_` setter for the Python SDK without an exec of claude (the step-4 check excludes it); and a checked-in project script that runs `claude` with `ANTHROPIC_BASE_URL` set for a test (would match; acceptable). Name-only matching (`^claude`) would match the real `claude` symlink and anything named `claude-*`, so it needs the content check. Note the signature excludes the real binary by the `Mach-O` filetype check (`grep -I` fails on it).

## 11. Any wrapper, not just claude-mix (user, 2026-12-02 — proposed, awaiting sign-off)
> "the wrapper can be anything in any machine, it can be claude-mix or claude-or anything, the app should have the capbility to identify what wrapper it has and give the user to pick any existing wrapper or create a new one, 'claude-mix' or 'claude-mix1', etc."

Builds on what exists: `OPENROUTER_LAUNCHER` (config.py:344/562, resolved by gateway.or_launcher :23-34) is already a
one-wrapper setting. It becomes the **default wrapper** in a wrapper list — no second mechanism.

```mermaid
flowchart TD
  SCAN["Discover (on Config/dialog open, cached):<br/>PATH dirs + ~/.local/bin, text files < 64 KiB,<br/>§10 signature: shebang + ANTHROPIC_BASE_URL + exec … claude"] --> CLS{"classify by content"}
  CLS -- "litellm + roles as ${VAR:-…}" --> MIX["mix-kind (e.g. claude-mix)<br/>per-role picking ✔"]
  CLS -- "roles hard-set" --> FIX["fixed-kind (e.g. claude-or)<br/>launch as-is, roles shown read-only"]
  NEW["Create new wrapper:<br/>name ^claude-[a-z0-9-]{1,32}$, not on PATH"] --> GEN["write ~/.local/bin/&lt;name&gt; + ~/.config/&lt;name&gt;/litellm.yaml<br/>from repo template, own free port from 4010;<br/>install LiteLLM (uv tool) after notice if missing"]
  GEN --> MIX
  MIX & FIX --> PICK["New-session dialog: Anthropic (plain claude) | any wrapper<br/>default = Config's default wrapper"]
  PICK --> SC[("sidecar records wrapper path + roles")]
```

- **Tracker writes only what it created** (recorded in app state): created wrappers, their config dirs, and — only if
  you allow it (Q below) — a fenced alias block in a discovered mix-kind wrapper's `litellm.yaml`.
- Resume uses the wrapper path recorded in the sidecar; if a *tracker-created* wrapper is gone it is regenerated from
  the template; a *discovered* one that's gone → refuse with its path (we can't rebuild what we didn't write).
- Signature ceiling: a test script that execs claude with ANTHROPIC_BASE_URL set would be listed; a manual
  "Add wrapper path" covers anything the scan misses.

### 11a. Wrapper decisions — user answers, 2026-12-02 (supersede §11 where they differ)
| Question | User's answer (as given) | Consequence |
|---|---|---|
| Write alias block into a discovered wrapper's litellm.yaml? | "Yes, fenced block only (Recommended)" | Tracker writes/replaces only a marked `# ai-tracker aliases` block in that yaml. |
| Hard-set (fixed-kind) wrappers like claude-or | "1 and ask if the user wants to rewrite the hardset and get something which can be extended or picked" | Launchable, roles read-only, **plus** an offer (explicit confirm) to rewrite its hard-set model exports into overridable ones (`${VAR:-…}`), backup kept, so it becomes pickable. |
| Fold OPENROUTER_LAUNCHER into the wrapper list? | "Keep separate" | Gateway keeps `OPENROUTER_LAUNCHER`; the picker gets its **own** default-wrapper setting. |
| Sign-off | "1 and explain me the design and the plan in mermaids once done" | Design signed off → opus technical plan; present design + plan with mermaid diagrams. |

# Tracker model picker — technical plan (rule 8)

Status: **plan for sign-off**. Base: worktree `tracker-model-picker` @ `41bfce3` (= `personal/main`).
Inputs: `reports/tracker-model-picker-design.md` (signed; §7a/§11a win), the contract handover
`~/Documents/Projects/AIengg/openrouter-poc-context/tracker-model-picker-handover.md`, explore notes A/B/C.
Governing skill: `tracker-gap`. Land each capability at the shared seam, cover every launch and resume path,
and make sure every test goes red without its fix.

---

## 0. Facts re-verified for this plan (read-only, 2026-12-02)

| # | Fact | Evidence | Consequence |
|---|---|---|---|
| F1 | A new session's argv either gets **typed into a shared folder shell** (`shlex.join`) or is **exec'd in a dedicated pty**. There is no env parameter on either path. | `term_vt._inject_argv` :2078-2135, `_spawn_dedicated` :3595, `spawn` :1798 | Role env has to travel *inside argv*. Use the `/usr/bin/env K=V … <wrapper> …` prefix. One argv shape then works for both tiers and for `term_launch.build_script` (Tier 3). |
| F2 | Resume has one argv seam, `term_gate.resume_argv` :706-757 → `_launcher_for` :760-774. Callers: `term_vt._open_pty` :3341, `_resume_backstop` :2644, `term_launch.open_terminal` :228. The `resume_cmd` text string is built **separately** in `registry.resume_cmd` :202-208, which `agent_cli` :352 also uses. | grep | The sidecar lookup goes into `resume_argv` **and** `registry.resume_cmd`, both through one `models.resume_argv_for(sid)`. |
| F3 | When a pty closes, its **foreground process group** gets SIGKILL. | `Pty.kill` :1588-1634 | claude-mix starts LiteLLM with `nohup … &` from a non-interactive bash, so LiteLLM sits in the pane's process group. **Closing or idle-reaping the pane that started the proxy kills the proxy for every other mix session.** This is the riskiest spot (§3.7). |
| F4 | **No plugin allowlist file exists on this machine.** The installed openrouter-poc is 1.0.2 (cache and marketplace). The allowed list comes only from the network (`doctor.sh --models` → `GET $OR_BASE_URL/v1/models/user`). | `~/.claude/plugins/{cache,marketplaces}/a360-openrouter-poc/…`, doctor.sh:20 | The source in design decision 2 ("plugin allowlist file") cannot be read. v1 catalog: built-in Anthropic ids ∪ the OR ids the user already uses (slot file + mix wrappers' `litellm.yaml`) ∪ user-added ids. The plugin-file reader is left out (Open question Q1). |
| F5 | The user's `litellm.yaml` keeps the OR key out of the file (`api_key: os.environ/OPENROUTER_API_KEY` ×3). Its OR entries are `model: anthropic/<vendor>/<model>` with `api_base: https://us.openrouter.ai/api`. `hooks.py` is keyed on the upstream **host**, so new OR entries are covered automatically. | litellm.yaml:14-28, hooks.py:5-10 | The alias block reuses that exact entry shape, with `api_key` on every entry (README: count_tokens caveat). |
| F6 | LiteLLM install = uv tool with extras `[proxy]`, version 1.110.2. `uv` is at `~/.local/bin/uv`. | `uv-receipt.toml`, `which uv` | Install argv: `[<uv>, "tool", "install", "litellm[proxy]==1.110.2"]`. |
| F7 | `claude-or` hard-sets `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL="$OR_M_*"`, sets `CLAUDE_CODE_SUBAGENT_MODEL`, and passes `--model "$OR_M_START"`. | claude-or:19-21,39 | When the wrapper passes `--model`, the main role is read-only. The rewrite only touches `export VAR="…"` role lines. |
| F8 | Model ids seen in transcripts: `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-2` (plus older ones). | jsonl grep | Built-in Anthropic catalog. |

---

## 1. Contract

Copied verbatim from the handover:

> "Now I want to do all of this kind of customization right from the tracker app itself where I could simply select the model, be it from the Openrouter and or Anthropic."

Earlier asks this builds on (verbatim):
> "I need a single claude-code where I can run them all at once"
> "we are out of POC and we are going to use it fulltime and I want to use it where Opus plans and then implemnest and review them with the Openrouter models"

| Clause | Status at handover | Planned discharge |
|---|---|---|
| One Claude Code session mixing Anthropic + OpenRouter models | DISCHARGED outside the repo (`claude-mix`) | Kept. The tracker launches any mix-kind wrapper (S4) and can create one (S6). |
| Opus plans, OpenRouter implements + reviews | DISCHARGED via tier mapping | Kept. Five roles map 1:1 to the env slots (S1); the defaults reproduce today's claude-mix. |
| Select those models from the tracker app | **NOT DISCHARGED** | S1–S9: Config → Models defaults + New-session "Models ▸" picker. Catalog-validated launch, and a sidecar so resume keeps the roles. Proven by the tests in §3.6 and a live run (§3.8). |
| **Deliverable after ship** (user, design file): *"for the capability gap, once all of these is implemented I would like to have the handover prompt and script for that. on top of this implementataion"* | NOT DISCHARGED | After push (S10): one handover file, a paste-able prompt and a script for each of gap (a) and gap (b) in §5. They are written against the shipped SHAs. |

---

## 2. Design recap (mermaid)

### 2.1 Components

```mermaid
flowchart LR
  subgraph SPA["SPA (renders only)"]
    CFG["Config → Models<br/>defaults · wrappers · create · sync · rewrite"]
    DLG["New-session picker (ext_launch.js)<br/>Launcher + Models ▸ (5 roles)"]
  end
  subgraph SRV["Server (owns policy)"]
    API["GET /api/models<br/>POST /api/models/wrapper (local only)"]
    MOD["models.py<br/>ROLES table · catalog · discover/classify<br/>validate · launch_argv · sidecar · alias block<br/>create · rewrite · litellm install"]
    PTY["term_vt._open_pty mode=new<br/>{wrapper, roles}"]
    RA["term_gate.resume_argv<br/>registry.resume_cmd"]
    SC[("aitracker/mix.json<br/>sessions · created · rewritten")]
  end
  subgraph MAC["This machine"]
    W["~/.local/bin/&lt;wrapper&gt;"] --> CL["claude"]
    Y["~/.config/&lt;wrapper&gt;/litellm.yaml<br/># ai-tracker aliases block"]
    LL["LiteLLM (uv tool)"]
  end
  CFG & DLG --> API --> MOD
  DLG -- "POST /api/term/pty {mode:new, wrapper, roles}" --> PTY --> MOD
  MOD --> SC
  RA --> MOD
  MOD -- "env K=V … wrapper --session-id sid" --> W
  MOD -. "writes only on a local confirm" .-> Y & W & LL
```

### 2.2 New launch

```mermaid
sequenceDiagram
  actor U as You
  participant S as Picker (SPA)
  participant T as /api/term/pty
  participant M as models.py
  participant F as mix.json
  participant W as wrapper → claude
  U->>S: New session → Models ▸
  S->>T: GET /api/models
  T-->>S: roles, catalog, wrappers, defaults
  U->>S: pick launcher + role ids
  S->>T: POST {mode:new, cwd, wrapper, roles}
  T->>M: validate(wrapper, roles)
  alt wrapper unknown / role not pickable / id not in catalog / OR id not aliased
    M-->>T: GatewayError(reason)
    T-->>S: 400 {error}
  else ok
    M->>M: sid = uuid4()
    M->>F: sessions[sid] = {wrapper, roles, cwd, at}
    M-->>T: [/usr/bin/env, ROLE_ENV=id…, wrapper, --session-id, sid]
    T->>W: type into folder shell OR exec in dedicated pty
  end
```

### 2.3 Resume

```mermaid
flowchart TD
  A["resume sid<br/>(pty · Terminal.app · resume_cmd text · backstop · agent restart)"] --> B{"sid in mix.json?"}
  B -- no --> G["unchanged: gateway_of(last model) → claude | OPENROUTER_LAUNCHER"]
  B -- yes --> C{"recorded ids pass the id regex?"}
  C -- no --> X["GatewayError: corrupt record"]
  C -- yes --> D{"wrapper == claude, or file exists + X_OK?"}
  D -- yes --> R["env ROLE_ENV=recorded ids … wrapper --resume sid<br/>(no catalog re-check: decision 7)"]
  D -- "no, tracker-created" --> E1["GatewayError: 'wrapper missing — Recreate in Config → Models'"]
  D -- "no, discovered" --> E2["GatewayError: '&lt;path&gt; missing; not created by the tracker'"]
```

### 2.4 Wrapper discover / create / adopt / rewrite

```mermaid
flowchart TD
  S["discover(): PATH dirs + ~/.local/bin (skip /usr/bin,/bin,/usr/sbin,/sbin,/System)<br/>regular, X_OK, &lt;64 KiB, starts '#!', utf-8<br/>signature: ANTHROPIC_BASE_URL + exec…claude / claude &quot;$@&quot;<br/>+ MIX_WRAPPER + OPENROUTER_LAUNCHER + mix.json created — cached 60 s"] --> K{"classify per role var"}
  K -- "litellm in text, no hard-set role" --> MIX["kind=mix · providers anthropic+openrouter<br/>pickable = overridable ∪ absent (minus --model → main)"]
  K -- "any role hard-set" --> FIX["kind=fixed · launch as-is · roles read-only"]
  FIX -- "every hard line matches the rewrite regex" --> RW["Rewrite? (confirm)<br/>backup &lt;path&gt;.ai-tracker-bak-&lt;ts&gt;<br/>VAR=&quot;${VAR:-old}&quot;"] --> K
  MIX --> Y{"~/.config/&lt;name&gt;/litellm.yaml exists?"}
  Y -- yes --> AL["aliases = model_name list<br/>missing = catalog OR ids − aliases → 'Sync aliases' (confirm)<br/>writes only the fenced block"]
  Y -- no --> RO["only ids already in its yaml / none pickable for OR"]
  N["Create: name ^claude-[a-z0-9-]{1,32}$<br/>not on PATH, no ~/.config/&lt;name&gt;"] --> L{"litellm on PATH?"}
  L -- no --> NT["409 notice: 'will run uv tool install litellm[proxy]==1.110.2'"] -- confirm --> I["install job (background)"] --> G
  L -- yes --> G["write wrapper (0755) + litellm.yaml (0600) + hooks.py (0600)<br/>from models.py templates, own free port ≥4010<br/>record in mix.json.created"] --> MIX
```

---

## 3. Technical plan

### 3.1 Files (fewest files: one new module, one new test file, edits at existing seams)

| File | Change |
|---|---|
| **`aitracker/models.py`** (new) | Everything model-picker: role table, catalog, discover and classify, validate, argv build, sidecar, alias block, create, rewrite, LiteLLM install. Stdlib only. The templates are Python string constants, so `make bundle` keeps working. |
| `aitracker/config.py` | Keys `MIX_WRAPPER`, `MIX_MODELS`, `MIX_ROLES`, each wired into `EDITABLE`, `VALIDATORS`, `_RESOLVERS`, `_PLAIN_ATTR_KEYS` and a module global, the same way `OPENROUTER_LAUNCHER` is. Late-bound paths: `MIX_FILE`, `WRAPPER_BIN_DIR`, `WRAPPER_CONFIG_ROOT`. |
| `aitracker/term_gate.py` | `resume_argv`: `return models.resume_argv_for(sid) or [_launcher_for(sid), "--resume", sid]`, plus a docstring line. |
| `aitracker/registry.py` | `resume_cmd`: sidecar first (`shlex.join(models.resume_argv_for(sid))`). `ModelError` → `None`, matching today's "launcher not configured" result. `parse_any` meta at :324: `meta["mix"] = models.session_mix(sid)`. `ModelError` subclasses `gateway.GatewayError`, so the existing catches at term_vt :2645/:3342/:3362 and term_launch :229 map it to 400 with no new plumbing. |
| `aitracker/term_vt.py` | `_open_pty` `mode=="new"` :3346-3372: the `wrapper`/`roles` branch. `_term_title`/`_cmd_gateway`: skip a leading `/usr/bin/env K=V…` prefix through `_cmd_argv0`. |
| `aitracker/server.py` | `GET /api/models` (same-site), `POST /api/models/wrapper` (`_local_caller`). |
| `aitracker/web/ext_launch.js` | "Launcher + Models ▸" block inside the picker for `mode==="new"`; sends `wrapper`/`roles`. |
| `aitracker/web/ext_cr_dialogs.js` | Config → Models section: defaults (3 `serverRow`s) and a wrapper list with Create / Sync aliases / Rewrite / Recreate / Install LiteLLM. |
| `aitracker/web/app.js` | `modelChipHtml` caller: append `via <wrapper name>` when `meta.mix`. |
| `.gitignore` | `mix.json`, `mix.json.lock`. |
| `.claude/rules/conventions.md` | Rule-6 exception paragraphs (§4). |
| `tests/test_models.py` (new) | Unit and seam tests (§3.6). Page/route checks are added to the existing `tests/test_cr_routes.py`. |

### 3.2 `aitracker/models.py` — signatures

```python
ROLES = (  # fixed server table: (role id, label, env var). The request only ever names a role id.
    ("main",        "Main / planner",                       "ANTHROPIC_MODEL"),
    ("opus",        "Opus tier (plan · research · review)", "ANTHROPIC_DEFAULT_OPUS_MODEL"),
    ("implementer", "Implementer (sonnet tier)",            "ANTHROPIC_DEFAULT_SONNET_MODEL"),
    ("reviewer",    "Reviewer (fable tier)",                "ANTHROPIC_DEFAULT_FABLE_MODEL"),
    ("cheap",       "Cheap (haiku tier)",                   "ANTHROPIC_DEFAULT_HAIKU_MODEL"),
)
ANTHROPIC_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}(/[a-z0-9][a-z0-9._-]{0,63})?(:[a-z]{1,16})?$")
NAME_RE = re.compile(r"^claude-[a-z0-9-]{1,32}$")
LITELLM_SPEC, OR_API_BASE = "litellm[proxy]==1.110.2", "https://us.openrouter.ai/api"
FENCE_BEGIN, FENCE_END = "# >>> ai-tracker aliases (managed; edit in the tracker) >>>", "# <<< ai-tracker aliases <<<"
PLAIN = "claude"          # the pseudo-wrapper: plain claude, Anthropic ids only
ENV_BIN = "/usr/bin/env"
SCAN_TTL, SCAN_MAX_FILES, WRAPPER_MAX_BYTES = 60, 4000, 64 * 1024

class ModelError(gateway.GatewayError): ...   # subclass, so every existing GatewayError catch already maps it to 400

# --- catalog / defaults (pure apart from reading files) ---
def user_models() -> list[str]                 # config.MIX_MODELS lines that match ID_RE, deduped, in order
def role_defaults() -> dict[str, str]          # config.MIX_ROLES "role=id" lines; unknown role / bad id dropped; "" = wrapper default
def catalog(wrappers=None) -> list[dict]       # [{id, provider: anthropic|openrouter (gateway.gateway_of), sources:[builtin|slots|wrapper:<name>|user]}]

# --- wrappers ---
def discover(refresh=False) -> list[dict]      # cached SCAN_TTL; never raises
def classify(path, text) -> dict | None        # {path,name,kind:mix|fixed,created,uses_litellm,roles:{role: overridable|hard|unset|absent},
                                               #  pickable:[role…], providers:[…], rewritable, config_dir|None, aliases:[…], port|None}
def wrapper_entry(path) -> dict | None         # the scanned entry for an exact abs path (or PLAIN's synthetic entry)
def live_count(path) -> int                    # tracker ptys whose cmd contains path (term_vt.PTYS under _LOCK)

# --- launch / resume ---
def validate(wrapper, roles) -> tuple[dict, dict]   # -> (entry, clean_roles) or raise ModelError(reason)
def env_prefix(roles) -> list[str]             # [ENV_BIN, "VAR=id", …] in ROLES order; [] when roles empty
def launch_argv(body) -> tuple[list, str] | None    # None = body has no wrapper/roles -> caller keeps today's path;
                                               # else (argv, sid) after validate + record_session
def record_session(sid, entry, roles, cwd) -> None  # store._update_json(config.MIX_FILE, …); keeps newest 2000 by `at`
def session_mix(sid) -> dict | None            # {wrapper, name, roles} for meta; None if absent (all Auggie ids)
def resume_argv_for(sid) -> list | None        # §2.3; None = not a sidecar session; raises ModelError when unusable

# --- writes (local caller only; each documented in conventions rule 6) ---
def sync_aliases(path) -> dict                 # rewrite only the fenced block of ~/.config/<name>/litellm.yaml
def create_wrapper(name) -> dict               # bin + config dir from templates; free port; record created
def recreate_wrapper(path) -> dict             # only paths in mix.json.created whose files are gone
def rewrite_fixed(path) -> dict                # backup + ${VAR:-…} rewrite of hard-set role lines
def litellm_status() -> dict                   # {installed, path, job:{state,detail}}; shutil.which("litellm") or ~/.local/bin/litellm
def start_litellm_install() -> tuple[int, dict]  # background thread; update._run([uv,"tool","install",LITELLM_SPEC], 900, env=_clean_env(), cwd=~)
def _clean_env() -> dict                       # os.environ minus names matching KEY|TOKEN|SECRET|PASSWORD|AUTH (proxy/cert vars kept)
def api_models(refresh=False) -> dict          # GET body (§3.3)
def api_wrapper_action(body) -> tuple[int, dict]   # POST dispatcher over a fixed action set
```

Rules applied inside these functions:
- **validate**: the wrapper must be `PLAIN` or exactly the `path` of a `discover()` entry. Each role key must be a `ROLES` id and listed in `entry.pickable` (PLAIN: all five). Each non-empty id must pass `ID_RE` and be in `catalog()`. Its provider must be in `entry.providers` (PLAIN = anthropic only; a non-litellm wrapper = openrouter only). On a litellm wrapper, an OR id must also be in `entry.aliases`, otherwise the error is `"<id> is not in <name>'s proxy — Sync aliases in Config → Models"`. **Launch never writes the yaml** (§7b).
- **launch_argv** argv: `env_prefix(roles) + [PLAIN if PLAIN else entry.path, "--session-id", sid]`. `_with_prompt` is applied afterwards by the caller, as today.
- **resume_argv_for** argv: `env_prefix(recorded roles) + [wrapper, "--resume", sid]`. It re-checks the ids with `ID_RE` only, never the catalog (decision 7: re-apply what the session was launched with).
- **Alias block**: the existing block is removed between the fence lines. A new block is inserted on the line after the single column-0 `model_list:`, indented like that file's first `- ` item. Each entry looks like this:
  `  - model_name: "<id>"` / `    litellm_params: { model: "anthropic/<id>", api_base: "https://us.openrouter.ai/api", api_key: "os.environ/OPENROUTER_API_KEY" }`.
  The write is atomic (temp file in the same dir, file mode kept, `os.replace`). A one-time `litellm.yaml.ai-tracker.bak` is kept for a discovered (not created) yaml. It refuses when `model_list:` is missing or duplicated, or the file is over 256 KiB. It returns `{written, aliases, live_sessions}` so the SPA can warn "N mix sessions live — new models apply after they finish".
- **create_wrapper** template = today's claude-mix, parameterised by `D="$HOME/.config/<name>"` and `PORT="<port>"`, with one change: the proxy start is wrapped in `set -m … set +m` so LiteLLM gets its **own process group** (fix for F3). `hooks.py` is a byte-copy constant of the reviewed hook. The `litellm.yaml` template holds the claude-* routes, the `anthropic/*` catch-all, `litellm_settings`, and an aliases block filled from the current catalog. The tracker writes no key: `master.key` and `ca-bundle.pem` are made by the wrapper on its first run, as today. Port = the lowest port in 4010-4099 that no discovered or created wrapper claims and that a `127.0.0.1` bind probe finds free. Refusals: an existing bin file, an existing `~/.config/<name>`, a name already on PATH, or LiteLLM missing and not confirmed (409 with notice).
- **rewrite_fixed**: per line, regex `^(\s*export\s+)(ANTHROPIC_MODEL|ANTHROPIC_DEFAULT_(?:OPUS|SONNET|FABLE|HAIKU)_MODEL)="([^"$]*|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?)"\s*(#.*)?$` → `\1\2="${\2:-\3}"\4`. If any hard-set role line doesn't match, the whole rewrite is refused. Backup `<path>.ai-tracker-bak-<YYYYmmddHHMMSS>` (mode copied), atomic replace, recorded in `mix.json.rewritten`. Other lines are untouched.

### 3.3 Data / schema

**config.json keys** (all `_v_str`; content validated by the resolvers; launch re-validates):

| Key | Validator | Meaning | Built-in default |
|---|---|---|---|
| `MIX_WRAPPER` | `_v_str(1024)` | Default launcher in the picker: `""` = today's behaviour (GATEWAY), `"claude"` = plain, else a path/bare name resolved like `or_launcher` | `""` |
| `MIX_MODELS` | `_v_str(4000)` | User-added model ids, one per line (`/` = OpenRouter) | `""` |
| `MIX_ROLES` | `_v_mix_roles` (≤1024; every non-blank line `role=id\|role=`, role ∈ ROLES, id ∈ ID_RE) | Role defaults | `""`; the SPA then shows each wrapper's own default |

**Sidecar** `aitracker/mix.json` (app-owned, gitignored, `store._update_json`, read live):
```json
{"sessions": {"<uuid>": {"wrapper": "/Users/u/.local/bin/claude-mix", "roles": {"main": "claude-opus-5-5", "implementer": "moonshotai/kimi-k3"}, "cwd": "/repo", "at": 1764700000}},
 "created":  {"/Users/u/.local/bin/claude-mix2": {"config_dir": "/Users/u/.config/claude-mix2", "port": 4011, "template": 1, "at": 1764700000}},
 "rewritten": {"/Users/u/.local/bin/claude-or": {"backup": "/Users/u/.local/bin/claude-or.ai-tracker-bak-20261202T101500", "at": 1764700000}}}
```

**`GET /api/models`** (`?refresh=1` rescans): `{roles:[{id,label,env}], catalog:[{id,provider,sources}], defaults:{wrapper, roles}, wrappers:[classify()+{live_sessions, missing, aliases_missing}], litellm:{installed,path,job}, uv:bool, or_key_source:bool}`. `or_key_source` only reports whether `~/.config/openrouter-poc/lib.sh` exists. The response carries no secret.

**`POST /api/models/wrapper`** (`_local_caller` + not read-only): `{action:"create", name, confirm_litellm?}` · `{action:"sync", path}` · `{action:"rewrite", path, confirm:true}` · `{action:"recreate", path}` · `{action:"install_litellm", confirm:true}`. Responses: 200 `{ok, …}`, 400 `{error}`, 409 `{notice, needs:"confirm_litellm"|"confirm"}`, 403 for non-local callers.

**`POST /api/term/pty`** (mode `new`) gets optional `wrapper` (string) and `roles` (`{role: id}`). When both are absent the path is byte-identical to today's (login rows, Auggie and `gateway` keep working). When present they take precedence over `gateway`.

### 3.4 Sequencing (each slice is independently testable and green; order explained below)

```mermaid
flowchart LR
  S1["S1 core<br/>ROLES · ID_RE · config keys<br/>catalog · role_defaults · env_prefix<br/>sidecar read/write"] --> S2["S2 discover+classify<br/>GET /api/models (read-only)"]
  S2 --> S3["S3 RESUME seam<br/>resume_argv · resume_cmd<br/>meta.mix"]
  S3 --> S4["S4 LAUNCH<br/>_open_pty {wrapper,roles}<br/>--session-id · title prefix skip"]
  S4 --> S5["S5 alias sync<br/>fenced block write"]
  S5 --> S6["S6 create · recreate<br/>LiteLLM install (set -m template)"]
  S6 --> S7["S7 rewrite fixed-kind"]
  S4 --> S8["S8 SPA<br/>picker Models ▸ · Config → Models"]
  S7 --> S8
  S8 --> S9["S9 gate · live proof · review · branch-sync · push"]
  S9 --> S10["S10 post-ship gap handovers (a)(b)"]
```

Why this order:
- **S3 (resume) lands before S4 (launch).** Until resume reads the sidecar, every launched mix session would silently resume on plain `claude`, which is the bug this feature exists to close. S3 is testable with a hand-written `mix.json`.
- S2 comes before S4 because launch validation needs the scanned wrapper list.
- The writes (S5–S7) come after launch works with existing wrappers. The user's current `claude-mix` + `or-high/mid/low` is usable at S4, because the catalog includes its yaml's upstream ids. Those ids get aliases only once S5 syncs them; until then the launchable OR ids on claude-mix are the ones already present as `model_name`s.
- Each rule-6 exception paragraph (§4) lands **in the same commit** as the slice that adds its write or exec.
- S8 is last because it only renders server-owned shapes that already have tests.

### 3.5 Implementation notes per seam

- `term_vt._open_pty` `mode=="new"` (before the existing `gw` lines): `ml = models.launch_argv(body)` inside the same `try/except gateway.GatewayError → 400` used today. If `ml`: `argv, new_sid = ml` and skip the gateway/login rows. It is `_with_prompt(argv, lp)` either way. Login and Auggie prompts are checked **first**, so a login row never takes a wrapper.
- `term_vt._cmd_argv0(cmd)` (new, 6 lines): `_cmd_argv` with a leading `env`/`/usr/bin/env` and `K=V` tokens dropped. It is used by `_cmd_gateway` and `_term_title`. A mix pane's title becomes `<folder> - <wrapper name> - Claude Code` instead of "Terminal"; plain-claude-with-roles stays "Anthropic models". `_login_ok` keeps refusing a wrapper pane, because the gateway it returns isn't `anthropic`.
- `term_launch.build_script` (Tier 3) needs no change: it shlex-quotes whatever `resume_argv` returns, and the env prefix survives the `( … || … --fork-session)` chain. External-terminal **new** sessions don't take roles; that path has no picker today (§6 Q4).
- Fork backstop: `_resume_backstop` appends `--fork-session` to the same argv, so the roles survive. The fork's **new** id is never learned (existing limitation, see `resolve_spawned` docstring), so a forked mix session's *next* resume falls back to `gateway_of`. Logged in §5.

### 3.6 Tests (all in `tests/test_models.py` unless noted; red-without-fix stated)

Fixtures repoint `config.MIX_FILE`, `WRAPPER_BIN_DIR`, `WRAPPER_CONFIG_ROOT`, `os.environ["PATH"]` and `HOME` to a tempdir. They write stub wrappers (bash text) and a stub `litellm.yaml`, and patch `update._run`. No real `~/.local/bin`, no network.

| Slice | Test | Goes red without the fix because |
|---|---|---|
| S1 | `TestCore.test_env_prefix_fixed_table_order` | `env_prefix` missing, or it emits a var outside ROLES |
| S1 | `TestCore.test_id_re_rejects_injection` (`a"b`, `x\ny`, `a b`, `{}`, `../x`, 3 slashes) | yaml/argv injection slips through |
| S1 | `TestCore.test_catalog_union_and_provider` (builtin + slots file + wrapper yaml + MIX_MODELS) | a source is dropped, or the provider isn't taken from `gateway_of` |
| S1 | `TestCore.test_mix_roles_validator_rejects_unknown_role` (`tests/test_cr_routes.py`: POST /api/config) | a bad value reaches config.json |
| S2 | `TestDiscover.test_signature_matches_mix_and_or_not_real_claude` (stub claude-mix/claude-or text; a Mach-O-like binary named claude) | classification missing; binary listed |
| S2 | `TestDiscover.test_classify_roles_overridable_hard_unset_absent` (claude-mix → mix, all 5 pickable; claude-or → fixed, main not pickable because of `--model`) | wrong kind, or the read-only main gets picked |
| S2 | `TestDiscover.test_scan_cached_and_bounded` | rescans every call / unbounded walk |
| S2 | `test_cr_routes.test_models_route_shape_no_secrets` (no `sk-` string, no key value) | route missing or leaks key |
| **S3** | `TestResume.test_sidecar_session_resumes_through_wrapper_with_roles` (`claude-opus-5-5` transcript + mix.json record → `[/usr/bin/env, ANTHROPIC_MODEL=…, …, <wrapper>, --resume, sid]`) | **today returns `["claude","--resume",sid]`: the core bug** |
| S3 | `TestResume.test_no_sidecar_unchanged` (existing `TestResumeLauncher` cases still pass) | regression in today's path |
| S3 | `TestResume.test_missing_created_wrapper_raises_recreate_hint` / `test_missing_discovered_raises_path` | silent fallback to plain claude |
| S3 | `TestResume.test_resume_reapplies_recorded_ids_even_if_catalog_dropped_them` (decision 7) | resume re-validated against the catalog |
| S3 | `TestResume.test_resume_cmd_text_uses_sidecar` (registry) + `test_term_launch_script_carries_env_prefix` | `resume_cmd`/Tier 3 bypass the seam |
| S3 | `TestResume.test_meta_mix_present_for_sidecar_absent_for_auggie` | meta field only on one provider |
| **S4** | `TestLaunch.test_new_with_roles_argv_and_sidecar_written_before_spawn` (patch `spawn`/`_inject_argv`, assert argv + mix.json) | no wrapper/roles branch |
| S4 | `TestLaunch.test_rejects_unknown_wrapper_unpickable_role_offcatalog_unaliased_id` (4 subtests → 400, nothing spawned, no sidecar) | request-supplied values reach argv |
| S4 | `TestLaunch.test_body_without_wrapper_is_byte_identical_today` (gateway, login row, Auggie row) | regression |
| S4 | `TestLaunch.test_plain_claude_rejects_openrouter_id` | an OR id gets sent to Anthropic |
| S4 | `test_term_vt.test_title_and_gateway_skip_env_prefix` | title "Terminal" / wrong gateway |
| S5 | `TestAliases.test_sync_writes_only_fenced_block_idempotent` (bytes outside the fence unchanged; 2nd sync no-op) | yaml clobbered |
| S5 | `TestAliases.test_sync_refuses_flow_or_duplicate_model_list` | malformed yaml written |
| S5 | `TestAliases.test_block_entries_have_or_api_base_and_env_key` (each entry has `api_base` host `openrouter.ai` + `os.environ/OPENROUTER_API_KEY`) | an entry escapes the hook / count_tokens caveat |
| S5 | `test_cr_routes.test_wrapper_actions_refuse_non_local` (proxied/cross-origin/non-loopback → 403) | remote write path |
| S6 | `TestCreate.test_create_writes_three_files_modes_and_records` (0755/0600/0600, port free, `set -m` present, hooks bytes == constant) | template drift / proxy in pane group |
| S6 | `TestCreate.test_create_refuses_existing_name_onpath_bad_name` | overwrite |
| S6 | `TestCreate.test_litellm_missing_returns_409_then_installs_with_fixed_argv` (patched `_run` gets exactly `[uv,"tool","install","litellm[proxy]==1.110.2"]`; env has no `*KEY*`/`*TOKEN*`) | install without notice / credential env |
| S6 | `TestCreate.test_template_proxy_survives_pane_group_kill` (real pty: stub `litellm` sleeper; kill pane fg group; the stub's pgid differs and it is still alive) | **F3 regression** |
| S7 | `TestRewrite.test_rewrites_only_role_lines_with_backup` (claude-or fixture → `${VAR:-$OR_M_HIGH}`; other lines byte-equal; backup equals the original) | lines mangled / no backup |
| S7 | `TestRewrite.test_refuses_when_any_hard_line_unmatched` | partial rewrite |
| S8 | `test_cr_routes.test_page_has_models_picker_without_host_gating` | UI missing or host-gated |
| S8 | `test_cr_dialogs_config_exec.test_models_section_renders_server_catalog` (no hard-coded model id in `ext_*.js`: grep `claude-opus\|kimi` → 0) | client re-derives policy |

Gate: `unset TRACKER_AUTH; make check` → `selfcheck ok`. Run one module per process if the full gate gets OOM-killed (memory note). Every test is proven red by reverting its slice's hunk with a scoped Edit (never `git stash`).

### 3.7 Riskiest spot + fallback

**F3: proxy lifetime vs pane kill.** A wrapper started in a tracker pane launches LiteLLM inside that pane's foreground process group. `Pty.kill`'s `killpg(SIGKILL)` on close or idle-reap therefore takes the shared proxy down under every other live mix session. Until the next mix launch restarts it, their requests fail.
- *Fix for tracker-created wrappers:* `set -m` around the `nohup` start (own process group), proven by `test_template_proxy_survives_pane_group_kill`.
- *Discovered claude-mix (the user's file, not ours):* the tracker does not edit it. Config shows a one-line note ("this wrapper starts its proxy inside the pane; closing that pane stops the proxy for other sessions") whenever `uses_litellm` and no `set -m` is found. The note offers Create (a tracker-managed copy) as the fix.
- *Fallback if `set -m` misbehaves on macOS bash 3.2:* start the proxy through `python3 -c 'import os,sys;os.setsid();os.execvp(sys.argv[1],sys.argv[1:])' …` in the template. The test is unchanged.

Second risk: the **yaml edit restarts the shared proxy** (claude-mix's mtime check) on the next launch. Mitigations: launch never writes the yaml; Sync is an explicit button that shows the live-session count.

### 3.8 Live proof (S9, before review)
1. `make serve` restart.
2. `curl /api/models`: catalog holds the 4 builtin ids, the slot ids and the claude-mix yaml upstream ids. The `claude-mix` wrapper shows `kind=mix`; `claude-or` shows `kind=fixed, rewritable`.
3. A New session through the picker on claude-mix with implementer=`moonshotai/kimi-k3` after a Sync. Check `ps -Eww` on the claude pid for the env names (names only), and check `mix.json`.
4. Close the pane, then Resume from the sidebar. The argv starts with `/usr/bin/env … claude-mix --resume`.
5. The reviewer re-runs security capture tests **V1–V5** from `claude-mix-security-review.md` against an aliased OR id (required by the handover when routing changes).

---

## 4. Safety — draft conventions.md rule-6 exception paragraphs (land with their slice)

> *Exception (model picker launch, user-requested 2026-12-02: "select the model, be it from the Openrouter and or Anthropic"): `aitracker/models.py` builds — and `term_vt._open_pty` / `term_gate.resume_argv` / `registry.resume_cmd` / `term_launch.build_script` run or show — exactly the argv `[/usr/bin/env, <VAR>=<id>…, <wrapper>, --session-id <uuid4> | --resume <sid>]` plus the existing optional prompt. `<VAR>` comes only from the fixed `models.ROLES` table (`ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_{OPUS,SONNET,FABLE,HAIKU}_MODEL`). On a new launch each `<id>` must match `models.ID_RE` and be a member of the server's catalog for that wrapper (an OpenRouter id on a LiteLLM wrapper must also be one of its yaml `model_name`s). On resume each `<id>` is the value recorded at launch in the app-owned `aitracker/mix.json` and is re-checked against `ID_RE` only. `<wrapper>` is `claude` or the exact path of a wrapper the server's own scan returned (or the path recorded at launch); the request selects one and never supplies argv text. No credential is ever placed in argv or a pty's env by this path; the wrapper obtains its own keys.*

> *Exception (model picker wrappers, user-requested 2026-12-02: "if the wrapper is missing, I would expect the app to build that wrapper itself and install it for the user", "notify the user that it will install LiteLLM", "Yes, fenced block only", "ask if the user wants to rewrite the hardset"): `aitracker/models.py` — and only it, only from a local caller (`server._local_caller`, not read-only) pressing a Config → Models button, never on a launch, poll or page load — may (a) create `~/.local/bin/<name>` (0755) and `~/.config/<name>/{litellm.yaml,hooks.py}` (0600) from its built-in templates, for `<name>` matching `^claude-[a-z0-9-]{1,32}$` where none of these exist and `<name>` is not on PATH, and recreate them later only for paths recorded in `mix.json.created`; (b) replace only the text between its `# >>> ai-tracker aliases` / `# <<< ai-tracker aliases <<<` fence lines in `~/.config/<name>/litellm.yaml` of a scanned LiteLLM wrapper, atomically, keeping a one-time `litellm.yaml.ai-tracker.bak`; every entry it writes routes to `https://us.openrouter.ai/api` with `api_key: os.environ/OPENROUTER_API_KEY`; (c) after an explicit confirm, rewrite a scanned wrapper's hard-set `export <role var>="…"` lines to `"${VAR:-…}"`, after copying the original to `<path>.ai-tracker-bak-<timestamp>`, refusing the whole rewrite if any role line does not match its regex; (d) after the user confirmed a notice that it will install LiteLLM, run `<uv> tool install litellm[proxy]==1.110.2` (`<uv>` = `shutil.which("uv")`) once, in a background thread, through `update._run` (no shell, stdin closed, own process group, cwd `~`, 900 s timeout), with every environment variable whose name contains KEY, TOKEN, SECRET, PASSWORD or AUTH removed; uv contacts the package index with its own configuration and the tracker opens no socket for it. It never writes a key, `master.key`, `ca-bundle.pem` or any file outside those paths, never deletes a wrapper or config dir, never edits a wrapper it did not create except per (c), and never starts or stops the LiteLLM proxy (the wrapper does). Its only other write is the app-owned `aitracker/mix.json` (via `store._update_json`). No other outbound network call is allowed.*

Request-trust summary: the request supplies at most a wrapper path (matched exactly against the server's scan), role ids (keys from `ROLES`, values from the catalog), a new wrapper name (matched by `NAME_RE`) and a confirm flag. It never supplies argv, env names, file paths outside the scan, or yaml text.

---

## 5. Logged gaps (for the post-ship handover, S10)

| Gap | What | Needs |
|---|---|---|
| (a) | **Dynamic OR model listing from the saved key**: populate the OR catalog from `GET https://us.openrouter.ai/api/v1/models/user` (the same call `doctor.sh --models` makes) using `OPENROUTER_API_KEY` from config.json. | A new rule-6 outbound exception in `accounts.py`'s style (constant URL, background thread, 64 KiB cap, backoff, local same-site trigger). The catalog gets a `source: "openrouter-api"`. This also discharges design decision 2's intent, since no plugin allowlist file exists (F4). |
| (b) | **Recognise mix sessions started outside the tracker**: no sidecar today, so they resume on plain `claude`. Detection: an assistant/subagent record whose `message.model` is a `vendor/model` id (now that aliases = real OR ids) inside a session whose main model is `claude-*`. | One live run proving LiteLLM echoes the alias name into the transcript (explore-B §3b). Without it, nothing is built. |
| (c) | A forked mix session's child id is never learned (`resolve_spawned` docstring), so its next resume loses the roles. | Same root as existing fork lineage; low. |
| (d) | Discovered claude-mix starts its proxy in the pane's group (F3). | User opt-in Create of a tracker-managed copy, or a future "adopt" rewrite. |

S10 deliverable: for (a) and (b), a handover file + a paste-able prompt + a runnable read-only probe script (`scripts/gap-or-models-probe.sh`, `scripts/gap-mix-echo-probe.sh`). They are written after push against the shipped SHAs. Location: `reports/`.

---

## 6. Open questions / unverified

- **Q1 (overrule candidate):** design decision 2 named the "openrouter-poc plugin allowlist file", but it **does not exist** (F4). v1 replaces it with slots file ∪ mix-wrapper yaml ids ∪ user-added ids, and gap (a) becomes the real allowlist source. Alternative: hard-code the 11-model org list from the handover as a built-in constant. Not recommended: it puts org policy in code that drifts.
- **Q2 (overrule candidate):** Sync aliases is an **explicit button**, not automatic on a `MIX_MODELS` save. The reason is that a sync can restart the shared proxy under live sessions. Auto-sync on a local save is a one-line change if preferred.
- Q3: whether Claude Code accepts a `vendor/model` string (with `/`) in `ANTHROPIC_DEFAULT_*_MODEL` and sends it verbatim. This is expected because `or-*` names already work with an "unrecognized_model" warning, but it is unverified. The S9 live proof step 3 settles it. Fallback: alias name = `or--<vendor>--<model>`, a deterministic mapping inside `sync_aliases` and `env_prefix`.
- Q4: External-terminal (Tier 3) **new** sessions get no role picking; only the in-browser picker does. Resume on Tier 3 is covered.
- Q5: `uv tool install` behind corporate TLS. The user's earlier install worked, but the exact uv TLS settings are unknown. The proxy/cert env vars are kept, and an install failure shows uv's stderr tail.
- Q6: `claude-or` sets `CLAUDE_CODE_SUBAGENT_MODEL`, so after a rewrite the implementer/reviewer/cheap picks may be shadowed for agents that don't pick a model. Shown as a note on that wrapper. Not fixed.
- Q7: `/usr/bin/env` is assumed present (macOS, Linux). Windows is not a target for the terminal feature.
- Unverified until S9: the V1–V5 security captures with a new alias, and `set -m` behaviour under macOS bash 3.2 inside a tracker pty (the S6 test proves it).

---

## AMENDMENTS — authoritative (user-approved 2026-12-02). Where anything above conflicts, THIS wins.

Approved: "Approve, start implementing". Apply the critique's **Clean fix list** and **Reconciliation** table
(`reports/tracker-model-picker-critique.md`, end of file) together with these decisions:

| # | Decision (user answer) | Effect on the plan |
|---|---|---|
| A1 | "Drop S7, use OR_MODEL_* (Recommended)" | **S7 cut** (no rewrite, no backups, no `mix.json.rewritten`, no rule-6 rewrite clause). claude-or gets its own role→env table: `OR_START_MODEL`, `OR_MODEL_HIGH/MID/LOW/SUBAGENT` (lib.sh:6-28). Unknown hard-set wrappers: launch-only; log as gap. |
| A2 | "Recreate / offer managed (Recommended)" | Resume with missing wrapper: tracker-created → recreate from template, then resume; user's own (e.g. claude-mix) → confirm dialog offering a tracker-managed wrapper at that name, then resume. Never silent. |
| A3 | "1, for the API listing get me a handover prompt / script at the end where I could get that setup running separately in a different session" | v1 catalog = built-in Claude ids + plugin slots file + ids in each wrapper's yaml + user-added ids. **S10 deliverable:** handover file + paste-able prompt + script for (a) OpenRouter API model listing from the saved key, (b) outside-tracker mix-session detection — both built on the shipped code. |
| A4 | "Explicit button (Recommended)" | Alias sync only via Config "Sync models to <wrapper>", warning that names live mix sessions. Adding an id never writes yaml. |
| A5 | "openrouter-poc's own config (Recommended)" | Created wrappers read the OR key from openrouter-poc's config, exactly as claude-mix/claude-or do. The tracker's `OPENROUTER_API_KEY` never reaches a wrapper, argv, env, yaml or log; rule 6 unchanged on this. Test: template + launch argv contain no key and no tracker config.json reference. |
| A6 | "Warn + offer managed copy (Recommended)" | Config flags the pane-group proxy hazard on a discovered wrapper that `nohup`s its proxy; one-click "Create managed copy" (name e.g. claude-mix1) from the detaching template. The user's script is never edited. |
| A7 | "OR id, fallback if '/' fails (Recommended)" | Alias model_name = OpenRouter id. S9 live run must prove Claude Code accepts '/' in the role env; if not, switch to `or--vendor--model` before push. |
| A8 | Critique H1/H2/H3/M1/M2/M4/M5/M6/M8 + missed-by-both | Accepted as reconciled: pane-scoped mix record (`Pty.mix` copied to every sid the pane runs); template proxy detach (setsid/double-fork) + start lock; per-wrapper spawn lock until port-ready (bounded); `env -u` unpicked role vars and routing vars on PLAIN; per-wrapper model lists; resume-string callers go through the seam; bundle-safe module refs; background wrapper scan; `MIX_WRAPPER` selects only among scanned entries; rule-6 wording = `ID_RE` + OpenRouter workspace guardrail; picker is Claude-only (Auggie has no role slots) — stated. L1–L14 folded; L8 = no count-pruning. |

Slice order unchanged except S7 removed: S1 → S2 → S3 → S4 → S5 → S6 → S8 → S9 → S10.

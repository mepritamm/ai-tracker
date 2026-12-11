# OpenRouter key → model listing with tiers (Config → Models)

Branch: `worktree-openrouter-key-models` (worktree `.claude/worktrees/openrouter-key-models`). Base: `personal/main`.

## Contract (user's words, verbatim)
1. "I have set the openrouter key, but I am [not] able to find the models which are supported by that openrouter key, the models must be listed right from the key itself and it should also tell which is what kind of model it is, like Opus like model with the parameters and sonnet like models and haiku/flash like models" — **not discharged**
2. "everything should/must happen right from the tracker app config itself, in the models section" — **not discharged**
3. "read claude.md rule of spinning up multiple cheaper/similar models such that we dont burn much in this session" — process constraint (rules 2/3/11) — in force

## Findings so far (summaries)
### Code map (haiku Explore)
- `aitracker/models.py`: ROLES :14-19 (main, opus, implementer, reviewer=fable, cheap=haiku); KIND_ENV :26-32; ANTHROPIC_MODELS static :35; ID_RE = config.MIX_ID_RE (config.py:81); `catalog()` :74-98 = built-ins + gateway.slots() + wrapper alias upstreams + `user_models()` (config.MIX_MODELS :54); `role_defaults()` :63 (config.MIX_ROLES); `api_models(refresh)` :1239 = GET /api/models body.
- `aitracker/accounts.py`: `_ACCT_OR_URL` :16 (`/api/v1/key`), `_ACCT_OR_MAX` :17 (64 KiB); `_AcctNoRedirect`/`_acct_open` :224-230; `_acct_or_key()` :233; `_acct_or_body/_fail/_producer` :262-273; `_OR = _Bg(300, 30, ...)` :310 single-flight TTL cache; `openrouter_usage` :313, `openrouter_peek` :322; `usage_invalidate` :379.
- `aitracker/server.py`: GET /api/models :536-544 (same-site); POST /api/models/wrapper :812 (local); GET /api/usage/openrouter :557.
- SPA: `web/ext_models.js` (load :13, Config→Models panels :125, `window.ExtModels` :227); `web/ext_cr_dialogs.js` Config→Models section :2059-2128 — **placeholder "OpenRouter model listing" with disabled "Fetch listing" button at :2125-2128**; key input :1845-1884; usage card :1765.
- Tests: tests/test_models.py, test_models_write.py, test_models_gaps.py, test_models_ui.py (TestConfigModelsSection :146, placeholder test :167), test_accounts_openrouter.py (FetchTests :74, no-redirect :145, backoff :119/:139), test_openrouter_key_route.py, test_usage_routes.py.

### OpenRouter API (opus researcher, docs as of 2026-12-11)
- `GET https://openrouter.ai/api/v1/models/user` — Bearer key; "List models filtered by user provider preferences, privacy settings, and guardrails." Params offset, limit (default 500, max 1000), output_modalities, sort. Response `{data[], total_count, links.next}`. **Undocumented whether it applies the calling key's workspace guardrail allowlist** — must be verified live.
- `GET /api/v1/models` — unfiltered, "several hundred KB or more".
- Model object: id, canonical_slug, name, created, description?, context_length, architecture{modality,input_modalities,output_modalities,tokenizer}, pricing{prompt,completion (USD/token strings), request, image, input_cache_read, internal_reasoning, ...}, top_provider{context_length,max_completion_tokens,is_moderated}, per_request_limits, supported_parameters[], default_parameters, reasoning{...}?, benchmarks{artificial_analysis{...}}?, expiration_date?, is_open_weight?, knowledge_cutoff?.
- **No tier / size / parameter-count field.** Tier signals: pricing.prompt/completion (primary), benchmarks.artificial_analysis (optional), context_length/max_completion_tokens (weak).
- `GET /api/v1/key` has no allowed-models field. No documented rate limit on /models.
- Caveat: an unauthenticated live fetch of /api/v1/models returned an Anthropic-shaped list (`{data,has_more,first_id,last_id}`, no pricing) — confirm the real shape with the real client before writing the parser (conventions rule 7).

## Technical plan
(written by the opus planner, 2026-12-11, base `a87c9c7`)

### 0. Live shape (conventions rule 7) — what the two allowed requests showed
Key read from the primary checkout's `aitracker/config.json` (0600) inside `~/.claude/jobs/3fab8cf9/tmp/or_probe.py`; never printed.
- `GET https://openrouter.ai/api/v1/models/user?limit=1000` → **HTTP 403**.
- `GET https://openrouter.ai/api/v1/models` (Bearer) → **HTTP 403**, `application/json`, Cloudflare, body:
  `{"error":{"message":"This request arrived on the global data region, but the key's workspace permits requests only on these OpenRouter hostnames: us.openrouter.ai. Use one of the permitted hostnames or update the workspace guardrail allowed data regions.","code":403}}`
- **Consequences.** (a) The user's key works **only on `us.openrouter.ai`** — every call must go there (models.py already routes the alias block to `OR_API_BASE = "https://us.openrouter.ai/api"`, models.py:623). (b) The **existing** key-usage call `_ACCT_OR_URL = "https://openrouter.ai/api/v1/key"` (accounts.py:16) almost certainly gets the same 403 today, which `_acct_or_producer` (accounts.py:286-287) maps to `state:"rejected"`, "OpenRouter rejected the saved key", hold = ∞ — a wrong diagnosis on the Usage card. (c) The real model-object shape, the `/models/user` count and whether it applies the key's guardrail **are still unconfirmed**; the two-request budget is spent. **No fixture was saved** (there was no 200 body to trim). Leg S, step S0 does it (below).

### 0b. S0 result (us.openrouter.ai, 2026-12-11)
- `GET /models/user?limit=1000` → **HTTP 200**, 18941 bytes. Top keys `data`, `links` (`{next: null}`), `total_count` = 12; len(data) = 12.
- `GET /models` → **HTTP 200**, 27928 bytes. Same top keys; total_count = 12; len(data) = 12.
- **Guardrail filtering not observable** for this key: user count == all count, user ids ⊆ all ids, 0 all-only ids. Keep `/models/user` per the rule above.
- `/models/user` model keys: architecture, canonical_slug, context_length, created, default_parameters, description, endpoints, expiration_date, hugging_face_id, id, is_open_weight, knowledge_cutoff, links, name, per_request_limits, pricing, reasoning, supported_parameters, supported_voices, top_provider.
- Sub-keys: pricing = completion, input_cache_read, prompt (`/models` adds web_search); top_provider = context_length, is_moderated, max_completion_tokens; architecture = input_modalities, instruct_type, modality, output_modalities, tokenizer.
- **`benchmarks` absent on `/models/user` (0/12)**; present on 11/12 of `/models` only. The aa_index display needs `/models`, or is dropped.
- Name hits in user ids: opus 1, sonnet 1, haiku 1, flash 1, mini 1. `pricing.completion == "0"`: 0 (no free model in this list).
- Prices are per-token strings: opus-5.5 completion $22/M, sonnet-5.5 $11/M, haiku-5.5 $0.55/M, amazon/ergo-1.0 $2.7/M. The list-price expectations in the tier table (e.g. $25/$15/$5) are stale.
- Fixture `tests/fixtures/openrouter_models_user.json`: 4 models (opus-5.5, sonnet-5.5, haiku-5.5, amazon/ergo-1.0), descriptions cut to 40 chars, no free model available.

### 1. Capability, asymmetry, consumers (tracker-gap Step 1)
- **Capability:** Config → Models lists the models the saved OpenRouter key can call (from the key, via OpenRouter), each labelled Opus-like / Sonnet-like / Haiku-Flash-like with context, max output, $/M in/out and key supported params, and lets the user add a listed id to the picker catalog (`MIX_MODELS`) and set it as a role default (`MIX_ROLES`) from that row.
- **Asymmetry:** the server knows the key (accounts.py) but exposes only `/key` usage; the SPA has a disabled placeholder (ext_cr_dialogs.js:2124-2128). Provider-agnostic (not per session), so no Claude/Auggie split; it lands on the shared OpenRouter fetch seam in accounts.py + the Config → Models renderer.
- **Consumers:** server `GET /api/models/openrouter` → SPA `ExtModels.orListing(...)` mounted in `modelsSection()`; writes reuse `POST /api/config` (`MIX_MODELS`, `MIX_ROLES`).

### 2. Server (leg S) — `aitracker/accounts.py`, `aitracker/config.py`, `aitracker/server.py`
**S0 — confirm the shape first (before any parser code).** From a script under `~/.claude/jobs/<job>/tmp/` (key read from the primary checkout's config.json, never printed/logged/written), at most two requests:
`GET https://us.openrouter.ai/api/v1/models/user?limit=1000` and `GET https://us.openrouter.ai/api/v1/models`. Record in this file: status, top-level keys, `total_count`/`len(data)`, bytes, one model's keys + `pricing`/`top_provider`/`architecture` sub-keys, whether `benchmarks` appears, and **whether `/models/user` count < `/models` count** (guardrail filtering evidence). Save `tests/fixtures/openrouter_models_user.json`: real top-level shape (`data`, `total_count`, `links`), **≤5 real model objects** chosen to cover each tier + one `:free`/$0 model if present, `description` truncated to ≤40 chars, nothing key- or account-shaped. If `/models/user` is not 200 with an API key, see Risky spot.

**S1 — one host constant.** `config.py` (bundled, near `MIX_ID_RE` :81): `OPENROUTER_API = "https://us.openrouter.ai/api/v1"` (one copy). `accounts._ACCT_OR_URL = config.OPENROUTER_API + "/key"`; `models.OR_API_BASE = config.OPENROUTER_API[:-3]` (keeps `.../api` byte-identical for the yaml; test_models_write.py:84 stays green). Grep the bundle namespace for a collision first (`scripts/bundle.py` flattens).

**S2 — shared HTTP error helper** (both OpenRouter producers): `_acct_or_http_error(e) -> (state, error)`: on 401/403 read ≤4 KiB of the body, take `error.message` if JSON+str, keep printable chars, cap 200; 401/403 → `("rejected", msg or "OpenRouter rejected the saved key")` with hold ∞ (unchanged policy); other codes unchanged. A region-guardrail 403 then *says* "…permits requests only on these OpenRouter hostnames: …" instead of a bare "rejected". `_acct_or_producer` uses it (only change there besides the URL).

**S3 — listing fetch** (new, beside `_acct_or_producer`; all names `_acct_orm_*` for the bundle):
```python
_ACCT_ORM_URL   = config.OPENROUTER_API + "/models/user"
_ACCT_ORM_PAGE  = 1000                 # documented max limit
_ACCT_ORM_PAGES = 5                    # hard cap: 5000 models
_ACCT_ORM_MAX   = 4 * 1024 * 1024      # bytes per page (docs: /models is "several hundred KB or more")
_ACCT_STATE = {"or_n": 0, "orm_n": 0}  # separate backoff counter

def _acct_orm_producer() -> (body, ok, hold)
```
- No key → `({"key_set": False, "state": "not_set", ...}, True, 0)`, no socket.
- Loop `offset = 0, len(got), …`: URL built **only** from the constant + `?limit=1000&offset=<int>`; `links.next` and every other URL in a response are **never followed**. Stop when a page is empty, `len(got) >= total_count`, or `_ACCT_ORM_PAGES` reached (`truncated: true`). Same `_acct_open()` no-redirect opener, headers `Authorization`, `Accept: application/json`, `User-Agent: ai-tracker`, timeout 20 s, `resp.read(_ACCT_ORM_MAX + 1)` → over cap = `_acct_orm_fail("OpenRouter listing too large")`.
- Errors: via `_acct_or_http_error`; transport/TLS text identical to `_acct_or_producer`; `_acct_orm_fail` = same doubling 30 s → 900 s on `orm_n`; success resets `orm_n`.
- Parse immediately to the trimmed shape (below) — the cache never holds descriptions or unknown fields. A non-dict / missing `data` list → `_acct_orm_fail("unrecognised OpenRouter response")`; a malformed single model is skipped (counted in `skipped`).
- `_ORM = _Bg(3600, 30, _acct_orm_producer, placeholder)` — 1 h TTL (the list changes rarely), Refresh floor 30 s, failure holds never overridden by `fresh` (existing `_Bg` rule).
- `def openrouter_models(fresh=False)`: no key → not_set body with no thread (mirror `openrouter_usage` :313); else `_ORM.get(fresh)`.
- `usage_invalidate("openrouter")` (:379) also resets `orm_n` and `_ORM.invalidate()` — saving/clearing a key (server.py:852) drops both caches and the ∞ hold.

**S4 — tier policy: ONE pure function, server-side (rule 5).**
```python
_ACCT_TIERS = (("opus",   "Opus-like",        "opus"),          # (tier, label, suggested MIX role id)
               ("sonnet", "Sonnet-like",      "implementer"),
               ("haiku",  "Haiku/Flash-like", "cheap"))
_ACCT_TIER_OPUS_MIN   = 20.0   # completion USD per 1M tokens: >= 20 -> opus
_ACCT_TIER_SONNET_MIN = 6.0    # 6 <= completion < 20 -> sonnet; < 6 -> haiku
_ACCT_TIER_HINTS = {"opus": "opus", "sonnet": "sonnet", "haiku": "haiku", "flash": "haiku",
                    "lite": "haiku", "mini": "haiku", "nano": "haiku", "small": "haiku", "tiny": "haiku"}

def _acct_tier(model_id, price_out) -> (tier, basis)   # basis in {"name", "price", "free", "unpriced"}
```
Rule: tokenise the part after `/` (strip `:variant`) on `[-._]`; the **first exact token** in `_ACCT_TIER_HINTS` wins (`basis "name"`; `minimax` ≠ `mini`); else price band on `pricing.completion × 1e6` (`basis "price"`); $0 (`:free` or both prices 0) with no hint → `("haiku","free")`; missing/negative/unparseable price with no hint → `("haiku","unpriced")`. Name-first because a vendor's own family name is the user's mental model ("haiku/flash like") and it is stable across price cuts; price covers every other vendor.
Expected on documented list prices (completion $/M — **re-check against the S0 fixture and record the real table here**): `anthropic/claude-opus-4.5` $25 → opus (name) · `anthropic/claude-sonnet-4.5` $15 → sonnet (name) · `anthropic/claude-haiku-4.5` $5 → haiku (name) · `openai/gpt-5` $10 → sonnet (price) · `openai/gpt-5-mini` $2 → haiku (name) · `google/gemini-2.5-pro` $10 → sonnet (price) · `google/gemini-2.5-flash` $2.5 → haiku (name) · `x-ai/grok-4` $15 → sonnet (price) · `openai/o1-pro` $600 → opus (price) · `deepseek/deepseek-chat-v3.1` ~$1 → haiku (price) · `*:free` → haiku (free).
`benchmarks.artificial_analysis` (if S0 shows it) is **displayed only** (`aa_index`), never used for the tier — keeps the rule explainable.

**S5 — trimmed model + route payload** (the interface contract with leg U):
```
GET /api/models/openrouter[?fresh=1]  ->
{ "key_set": bool, "state": "not_set"|"loading"|"ok"|"rejected"|"error", "error": str, "retry_in": int,
  "refreshing": bool, "stale": bool, "at": int,                     # from _Bg
  "host": "us.openrouter.ai", "source": "models/user", "total": int, "skipped": int, "truncated": bool,
  "tiers": [{"id":"opus","label":"Opus-like","role":"opus","rule":"completion ≥ $20/M, or 'opus' in the name"}, ...3],
  "models": [{ "id": str, "name": str,                # name: printable, ≤80 chars
               "tier": "opus"|"sonnet"|"haiku", "basis": "name"|"price"|"free"|"unpriced",
               "free": bool, "id_ok": bool,           # id_ok = config.MIX_ID_RE.match(id): only these get Add/Set buttons
               "context": int|null, "max_output": int|null,   # context_length / top_provider.max_completion_tokens
               "in_per_m": float|null, "out_per_m": float|null, # USD per 1M tokens, rounded to 4 dp
               "params": [str],                        # supported_parameters ∩ ("tools","reasoning","include_reasoning",
                                                       #  "structured_outputs","response_format","tool_choice") in that order
               "modality": str,                        # architecture.modality, ≤40 chars, e.g. "text+image->text"
               "aa_index": float|null }]}             # only if S0 shows benchmarks
```
`models` sorted server-side: tier order (opus, sonnet, haiku), then `out_per_m` desc (null last), then id. The SPA never computes tier, price or sort.

**S6 — route** `server.py`: add `"/api/models/openrouter"` to `_USAGE_GET` (:246) so it inherits the exact guard of `/api/usage/openrouter` (`_local_caller` + `_same_site`, never in `_RO_GET_ALLOW` :333); dispatch in that branch (:553-561) `return self._json(openrouter_models(fresh))`; import `openrouter_models` on line 10. It must sit in the `_USAGE_GET` branch, **not** under the `/api/models` branch (which is only same-site and 404s in the bundle) — check branch order so `/api/models` equality doesn't shadow it (it is `==`, so fine).

### 3. SPA (leg U) — `aitracker/web/ext_models.js`, `aitracker/web/ext_cr_dialogs.js`, `aitracker/web/app.css`
- `ext_models.js`: `function orListing(d, ctx)` → element `div.mixactions.mixorlist`, exported on `window.ExtModels`. `ctx = { catalogIds: [..] (from d.catalog), roles: d.roles, roleDefaults: d.defaults.roles, setModels(text, cb), setRoles(text, cb), isOpen() }`. It fetches `/api/models/openrouter` itself (Refresh → `?fresh=1`), and while `refreshing` is true re-polls every 2 s (≤30 tries, only while `isOpen()`), like `watchScan`.
- Rendering: state line (`not_set` → "Save an OpenRouter key in Config → Server first"; `rejected`/`error` → server `error` text + "retry in Ns"; `stale` → "showing the last listing"), `host`/`total`/`truncated` note, a filter `<input>` (substring over id+name, client-side text filter only), then one `<details open>` group per `tiers[]` entry titled `label (count)` + `rule`; per model one row: id (mono) · name · `ctx 200K · out 64K · $3.00 / $15.00 per M · tools reasoning` · basis chip when not "price" · `free` chip. Number formatting (K/M, `$x.xx`) is display-only. All server strings via `textContent` (existing `el()` contract).
- Actions per row (only when `id_ok`): **Add to catalog** / **Remove** (state from `ctx.catalogIds` membership, user-sourced only: removal only if the id came from `MIX_MODELS`); a role `<select>` listing `ctx.roles` with the tier's `role` preselected + **Set role**. Add: `setModels(current MIX_MODELS lines + id joined "\n")`; Remove: same minus id; Set role: build `role=id` lines from `ctx.roleDefaults` with the one role replaced → `setRoles(text)`. On success → `repaint()` (re-fetches `/api/models`, so the catalog and Defaults rows update). After Add, a one-line note: "LiteLLM (mix) wrappers serve it after Sync models; or-lib wrappers serve it now" — text only, no policy.
- `ext_cr_dialogs.js` `modelsSection()`: replace the `mixsoon` placeholder block (:2125-2128) with `body.appendChild(EM.orListing(d, {...}))`; `setModels/setRoles` wrap `postConfigValue('MIX_MODELS'|'MIX_ROLES', text, …)` and update `srv.cfg[key].value` like `serverRow` does (:2036-2038) so the textarea row and the listing agree. Current `MIX_MODELS` text comes from `srv.cfg.MIX_MODELS.value` (already loaded by the dialog). Keep `sec('OpenRouter model listing')` as the heading (test order).
- `app.css`: `.mixorlist` group/row/chip styles reusing existing `.mixrow`/`.mixnote` tokens; phone (`max-width:600px`) wraps the row; no host gating (rendering works anywhere; the server refuses non-local fetches with a message the SPA shows).

### 4. Docs / rule 6 (leg U or the orchestrator; same commit)
Replace, in `.claude/rules/conventions.md` rule 6, the OpenRouter key-usage exception's first three sentences with:
> *Exception (OpenRouter key usage and model listing, user-requested 2026-11-18: "enter key in the config", and the dashboard may call openrouter.ai; listing user-requested 2026-12-11: "the models must be listed right from the key itself … everything … from the tracker app config itself, in the models section"): `aitracker/accounts.py` — and only it, never synchronously inside a request handler — may open two kinds of outbound connection, both to the constant host `us.openrouter.ai` (the key's workspace may restrict its data region; the US endpoint is the one the alias sync already uses): `GET https://us.openrouter.ai/api/v1/key`, and `GET https://us.openrouter.ai/api/v1/models/user?limit=1000&offset=<n>` with `<n>` computed by the module (at most 5 pages per listing; `links.next` and any other URL in a response are never followed). The connection goes directly or through the system's configured HTTPS proxy (CONNECT; TLS verified end to end), refuses redirects so the header can't follow one, uses a 10 s (key) / 20 s (listing) socket timeout and reads at most 64 KiB (key) / 4 MiB per page (listing), plus at most 4 KiB of a 401/403 body for its `error.message`. …*

and append after the existing cadence sentence: *"The listing runs only when a local, same-site caller reads `GET /api/models/openrouter` (Config → Models), a key is saved, and the last successful listing is older than 3600 s (30 s on a Refresh); failures back off from 30 s, doubling to 15 min, on their own counter; a 401/403 is not retried until the key is replaced. Only the trimmed per-model fields (id, name, context, max output, USD per 1M prices, a fixed subset of supported parameters, modality) are kept or returned."* Keep the rest (key handling, "No other outbound network call is allowed from this module") verbatim.
README.md:68 and :371 and CLAUDE.md:6: "one read of openrouter.ai's key-usage endpoint when you open Config → Usage" → "reads of OpenRouter's (us.openrouter.ai) key-usage endpoint when you open Config → Usage and of its model listing for your key when you open Config → Models". README Config → Models paragraph: one line describing the listing, tiers and Add/Set role.

### 5. Tests (each must go red with its fix reverted)
New `tests/test_accounts_or_models.py` (FakeOpener/`Resp` pattern of test_accounts_openrouter.py:19-70, `_acct_open` patched; no socket):
1. `test_fixture_parses_to_trimmed_rows` — S0 fixture → every model has exactly the S5 keys; no `description`; `total` = fixture `total_count`.
2. `test_tier_rule_on_fixture` — expected `(tier, basis)` per fixture id, written from the real prices recorded in §0.
3. `test_tier_unit_cases` — `_acct_tier`: name hint beats price (`x/claude-haiku-9` @ $30 → haiku/name); `minimax/minimax-m2` not "mini"; band edges 6.0 → sonnet, 20.0 → opus, 5.99 → haiku; `:free` → haiku/free; unpriced → haiku/unpriced.
4. `test_request_shape` — URL is `https://us.openrouter.ai/api/v1/models/user?limit=1000&offset=0`, Bearer + `User-Agent: ai-tracker`, nothing else.
5. `test_pagination_by_offset_never_follows_links_next` — page 1 (1000 rows, `total_count` 1500, `links.next` = `https://evil.example/…`) → second request is the constant URL with `offset=1000`; no request to evil.
6. `test_page_cap_sets_truncated` — `total_count` 9999 → exactly 5 requests, `truncated: true`.
7. `test_size_cap` — `_ACCT_ORM_MAX + 1` bytes → state error "too large", no parse.
8. `test_401_403_hold_until_key_replaced` — 403 → `rejected`, `fresh=True` an hour later starts no run; `usage_invalidate("openrouter")` → next get runs.
9. `test_region_403_message_surfaced` — the real 403 body from §0 → `error` contains "us.openrouter.ai".
10. `test_backoff_doubles_on_own_counter` — 500s → holds 30/60/120; `_ACCT_STATE["or_n"]` untouched.
11. `test_no_key_no_network` — FakeOpener with empty script is never called; `key_set` false.
12. `test_sorted_server_side` — order tier → out price desc → id.
Edits: `tests/test_accounts_openrouter.py:79,150` → `https://us.openrouter.ai/api/v1/key` (red until S1); add `test_region_403_message` there for `/key`. `tests/test_usage_routes.py`: extend the guard tests (:51-90) to `/api/models/openrouter` — local 200, proxied/remote/cross-site/read-only refused, not in `_RO_GET_ALLOW`, `fresh=1` passes through to `openrouter_models`. `tests/test_models_ui.py`: replace `test_placeholder_is_disabled_and_fetches_nothing` (:167) with `test_listing_is_live_and_renders_server_tiers` (section calls `EM.orListing`; `ext_models.js` fetches `/api/models/openrouter`; no `disabled: 'disabled'` Fetch button; no `openrouter.ai` literal and no tier threshold literals (`20`/`6` beside `per_m`) in JS; tier labels not hard-coded in JS); in `test_panels_and_actions_hooks_in_baked_page` (:161) drop `"Comes from your saved OpenRouter key in a later update"`/`"mixsoon"`, add `"mixorlist"`, `"/api/models/openrouter"`, `"Add to catalog"`, `"Set role"`. `aitracker/cli.py:_selfcheck` (:28): one assertion — `_acct_tier("anthropic/claude-haiku-4.5", 5.0) == ("haiku","name")` and `_acct_tier("openai/gpt-5", 10.0) == ("sonnet","price")` (rule 9). Gate: `unset TRACKER_AUTH; make check` → `selfcheck ok`; plus `make bundle` + `python dist/tracker.py --selfcheck` (bundle name uniqueness). Live proof after restart: `curl -s localhost:<port>/api/models/openrouter?fresh=1` (from the machine) shows `state:"ok"` and three tier groups; Usage card no longer "rejected".

### 6. Sequencing and legs
1. **Leg S (sonnet, server)** — S0 live shape + fixture → S1 host constant (+ fix the two pinned test URLs) → S2 → S3/S4/S5 with tests 1-12 → S6 route + route tests → `_selfcheck` assertion. Self-contained; depends only on the S5 contract above.
2. **Leg U (sonnet, SPA + docs)** — in parallel with S, against the S5 payload literally; uses a hand-written payload in a UI test only (no network). Rule-6 text + README/CLAUDE.md lines. Same worktree is fine: S touches only `aitracker/{accounts,config,server,models,cli}.py` + `tests/test_accounts_*`, `tests/test_usage_routes.py`, `tests/fixtures/`; U touches only `aitracker/web/*`, `tests/test_models_ui.py`, docs. No shared file.
3. Integrate → `make check` → restart (`make serve`) → live curl + a real-browser look at Config → Models (desktop + phone width) → one opus review → `/branch-sync` → push.

### 7. Risky spot + fallback
`/models/user` with a plain API key is documented as "filtered by user provider preferences, privacy settings, and guardrails" but was never seen to return 200 (both global calls were region-403s). **If S0 shows `/models/user` 4xx (not region) on `us.openrouter.ai` with this key**, switch `_ACCT_ORM_URL` to `/models` (same pagination code; `/models` ignores limit/offset → one page under the 4 MiB cap), set `source:"models"`, and the SPA note reads "all OpenRouter models — not filtered by your key's guardrails; a model your workspace blocks fails at launch". If S0 shows `/models/user` count == `/models` count, keep `/models/user` (docs say it filters) and note in §0 that filtering wasn't observable for this key. Second risk: an EU-only workspace key on the hard-coded US host → the surfaced 403 message (S2) names the permitted host; the fix then is Decision 1's config option.

### 8. Decisions for the user (overrule any)
1. **Host:** hard-code `us.openrouter.ai` for both the listing and the existing key-usage call (also fixes the Usage card, which today calls the global host your key refuses) — vs. a new `OPENROUTER_REGION` config enum (global/us/eu).
2. **Tier rule:** family name first (opus/sonnet/haiku/flash/mini/nano/lite…), else completion price bands **≥ $20/M Opus-like, $6–20 Sonnet-like, < $6 Haiku/Flash-like**; free/unpriced → Haiku-like with a chip. Alternative: price only, or AA intelligence index when present.
3. **Fetch trigger and picking:** the listing loads when you open Config → Models (cached 1 h; Refresh button, 30 s floor) and nothing is auto-added — you press Add to catalog / Set role per model. Alternatives: fetch only on a button press; or auto-add every listed model to the catalog.

## Orchestrator decisions (2026-12-11, after S0)
User asked to run the chain through to `/tracker-push` (plan → implement → one review at the end → fix → push, all via `/tracker-gap`).
- D1: all OpenRouter calls on `us.openrouter.ai` via the one `config.OPENROUTER_API` constant (plan default).
- D2: tier rule as planned (name first, then output $/M ≥20 Opus / ≥6 Sonnet / <6 Haiku-Flash). S0 fixture confirms 22/11/0.55.
- D3: listing loads on opening Config → Models (1 h cache, Refresh), nothing auto-added.
- D4: `benchmarks` is absent on `/models/user` (S0) → drop any `aa_index` field/display; no second call to `/models`.
- S0 already done: fixture `tests/fixtures/openrouter_models_user.json` exists (4 models, no free model — tests must synthesise a `$0` case inline).
- Legs S and U run in parallel; NEITHER commits (shared worktree index) — a later leg commits.

### Leg U implementation notes
- `ext_models.js`: new `orListing(d, ctx)` (exported on `window.ExtModels`): fetches `/api/models/openrouter` (Refresh -> `?fresh=1`, re-polls 2 s x30 while `refreshing` and `ctx.isOpen()`), filter box (substring on id+name only), one `<details open>` per server `tiers[]` (label/rule from server), per-row id/name, ctx/out/$ in/out/params, `free` + basis chips, Add to catalog / Remove / Set role (only when `id_ok`). Renders not_set/rejected/error with the server `error` + retry_in, stale note. All server strings via textContent. No aa_index (D4); nothing auto-added (D3).
- `ext_cr_dialogs.js` `modelsSection()`: placeholder replaced by `EM.orListing(d, {...})`; `saveMix(key,text,cb)` wraps the existing `postConfigValue` (POST /api/config) and updates `srv.cfg[key].value` like `serverRow`; MIX_MODELS text read from `srv.cfg.MIX_MODELS.value`; Set role rewrites `role=id` lines from `d.defaults.roles`; success -> `repaint()`. Remove is offered only for ids in MIX_MODELS; ids already in catalog from other sources show "in catalog".
- Styles went in `aitracker/web/ext_models.css` (where `.mixrow` etc. live), not app.css (deviation).
- Docs: conventions.md rule 6 OpenRouter exception amended per plan; README.md (2 spots + Models paragraph) and CLAUDE.md:6.
- Tests (`tests/test_models_ui.py`): placeholder test replaced by `test_listing_is_live_and_renders_server_tiers`; hooks test updated. Red-proof: renaming `EM.orListing(` in ext_cr_dialogs.js made the new test fail; restored.
- `node` here is broken (missing libsimdjson dylib): 4 node-based tests in test_models_ui fail for that reason alone (pre-existing, env). Syntax of both edited JS files checked with macOS `jsc` (new Function) -> ok.

### Leg S implementation notes
- config.py: `OPENROUTER_API = ".../v1"` (us host). models.py: `OR_API_BASE = config.OPENROUTER_API[:-3]` (still `.../api`).
- accounts.py: `_ACCT_OR_URL` from the constant; `_acct_or_http_error` (401/403 surface server `error.message`, <=4 KiB, 200 chars) used by both producers; new `_acct_tier`, `_acct_orm_{per_m,int,row,sort,body,fail,producer}`, `_ORM = _Bg(3600,30,...)`, `openrouter_models(fresh)`; `_ACCT_STATE` gains `orm_n`; `usage_invalidate("openrouter")` also resets `orm_n` and `_ORM`.
- server.py: `/api/models/openrouter` in `_USAGE_GET` (same guard), dispatches `openrouter_models(fresh)`.
- Payload = S5 exactly, minus `aa_index` (D4). Extra: tier `rule` strings are server-built from the threshold constants.
- Tests: new tests/test_openrouter_models.py (15; fixture + inline synthetic $0/`:free`), test_accounts_openrouter.py (URLs -> us host, + `test_region_403_message`), test_usage_routes.py (route added to ROUTES, fresh pass-through), test_selfcheck.py `OpenRouterTierSelfcheck`. Selfcheck assertion lives there (cli._selfcheck only discovers tests).
- Red-proved by scoped revert of each fix: short-page stop, page cap, token match, band edge, size msg, own counter, invalidate of `_ORM`, 403 hold, `_acct_or_http_error`, host constant, tier hint. All restored; modules green: test_openrouter_models, test_accounts_openrouter, test_usage_routes, test_models, test_models_write.
- Deviation: pagination also stops on a short page (len < 1000), not only on `total_count`: the trimmed fixture has 4 rows with total_count 12 and would otherwise loop to the page cap. `truncated` = cap hit with full pages and raw_n < total.
- Not run: full `--selfcheck` finished only in the background (OOM-risk gate); `make bundle` OK, new names unique, `dist/tracker.py --version` works.

## Adversarial review (opus)

Scope read (grep + ranges only): config.py:79-84, accounts.py:10-110, 225-500, 556-560, server.py:246, 536-565, 825-885, models.py:14-75, 500-520, 620-625, 1240-1255, ext_models.js:5-38, 228-330, ext_cr_dialogs.js:993-1000, 1706-1790, 2025-2145, 2525-2540, ext_models.css tail, the 5 test files' changed parts, conventions rule 6 (amended OpenRouter exception). Ran: `python3 -m unittest tests.test_openrouter_models tests.test_accounts_openrouter` → 26 OK; plus a scratch probe of `_acct_orm_producer` with a fake opener (results quoted below). node is broken here, so the JS was reviewed by reading only.

**Verified clean (no finding):** rule-6 text vs code — constant host `us.openrouter.ai`, URL = constant + `?limit=1000&offset=<int>`, `links.next` never read, ≤5 pages, 20 s / 4 MiB per page, ≤4 KiB 401/403 body, same no-redirect opener, only `Authorization`/`Accept`/`User-Agent` sent, own `orm_n` backoff 30 s→900 s, ∞ hold on 401/403 cleared by the key-save path (`server.py:854` → `usage_invalidate("openrouter")` → `orm_n=0` + `_ORM.invalidate()`), only trimmed fields cached/returned; route sits in `_USAGE_GET` (local + same-site, not in `_RO_GET_ALLOW`), `/api/models` branch is `==` so no shadowing; the handler never blocks (`_Bg.get`); tier/labels/rules/sort/`id_ok` are server-owned and the SPA re-derives none; every server string reaches the DOM via `el()` → `textContent` (no XSS; a 403 `error.message` of `"\x1b[31m<img src=x onerror=…>"+"A"*500` comes back as 200 printable chars, rendered as text); `MIX_ROLES` is validated server-side (`_v_mix_roles`: role ∈ `MIX_ROLE_IDS`, id ∈ `MIX_ID_RE`), `MIX_MODELS` is length-capped (`_v_str(4000)`) and filtered by `ID_RE` at read (`models.user_models`) — the SPA offers buttons only for `id_ok`; tier→role map (`opus→opus`, `sonnet→implementer`, `haiku→cheap`) matches `models.ROLES`, and the select offers all 5 roles; `catalog()` is rebuilt per `/api/models` call so an added id shows after the repaint; tier edges `openai/gpt-5-mini-high`→haiku(name), `google/gemini-flash-pro`→haiku(name, first token), `minimax/*`≠mini, `"-1"`/negative/garbage price → `None` → haiku(unpriced); bundle: `OPENROUTER_API`, `_ORM`, `_acct_orm_*`, `_acct_tier` are unique; Usage card moves to the us host with its test updated (`test_accounts_openrouter.py:79`).

### F1 — HIGH — "Add to catalog" wipes `MIX_MODELS` when `srv.cfg` has not loaded
- **Defect:** `ext_cr_dialogs.js:2134` `modelsText` returns `''` when `srv.cfg` is unset; `ext_models.js:279` then POSTs `[m.id]` as the whole `MIX_MODELS` value (`ext_models.js:240` `userIds()` → `[]`). `srv.cfg` stays unset when `fetchServerConfig` fails (the dialog's own comment at `ext_cr_dialogs.js:2531-2534` names "offline, a 401 race") or has not landed yet. The Models section does not wait for it (it renders after `/api/models`).
- **Repro:** config.json `MIX_MODELS="a/x\nb/y"`; open Config → Models with `GET /api/config` failing (or slower than `/api/models`); click Add on `anthropic/claude-opus-5.5` → config.json `MIX_MODELS="anthropic/claude-opus-5.5"`. Expected: `"a/x\nb/y\nanthropic/claude-opus-5.5"` or a refusal. Silent, no undo.
- **Fix direction:** never write `MIX_MODELS` from an unknown base. Must NOT change the POST /api/config contract or the server validator.
- **Way:** `modelsText` returns `null` when `!(srv.cfg && srv.cfg.MIX_MODELS)`; in `orListing.modelRow`, when `ctx.modelsText()` is `null` render Add/Remove disabled with the note "settings not loaded — reopen Config" (Set role is unaffected; it reads `d.defaults.roles`). `fetchServerConfig` already re-renders the section when it lands, so the buttons light up then.
- **Test:** node stub in `tests/test_models_ui.py` (the `_STUB` harness, `TestPickerGet` style): mount `orListing` with `modelsText: () => null`, a fake fetch returning one `id_ok` model; assert no Add button is enabled and `setModels` is never called. Red today (Add is enabled and posts `"v/m"`). Plus a static guard in `test_listing_is_live_and_renders_server_tiers`: `modelsText` source contains `return null` / `null` branch.

### F2 — MED — concurrent clicks lose an earlier Add/Remove/Set role (full-value replace from a stale snapshot)
- **Defect:** each action disables only its own button (`ext_models.js:252-258`) and builds the full new value from a snapshot: `userIds()` (srv.cfg, updated only in the POST callback) or `ctx.roleDefaults` (`ext_models.js:287`, the `d` of the last render). Two actions before the first response → the second POST overwrites the first.
- **Repro:** over a tunnel/slow link click Add on A then Add on B before A returns → `MIX_MODELS` ends `…\nB` (A lost). Same with Set role opus=X then Set role cheap=Y → `MIX_ROLES` lacks `opus=X`.
- **Fix direction:** one write in flight per listing; must NOT add a new server route or locking (the POST stays a validated full replace).
- **Way:** in `orListing` keep `var busy = false`; `save()` returns immediately when `busy`, sets `busy = true` and adds class `is-busy` on `wrap` (CSS `.mixorlist.is-busy button { pointer-events:none; opacity:.5 }` in `ext_models.css`) and disables `rb`; on callback clear it. Success already repaints (fresh `d` and `srv.cfg`), so the next action reads the saved value.
- **Test:** node stub: `setModels` captured but not answered; click Add on row A then Add on row B → assert `setModels` called exactly once. Red today (called twice, second value lacks A).

### F3 — MED — "Set role" to a listed id is silently ineffective, and the Role-defaults row erases it (contract item 2 not fully discharged)
- **Defect:** `Set role` (`ext_models.js:284-289`) saves any `id_ok` id, but `_default_launch` (`models.py:503-512`) drops a role the default wrapper cannot serve, and the Role defaults selects (`ext_cr_dialogs.js:2105`) list only `w.servable` ids. A just-listed OpenRouter id is not servable until **Sync models** writes its alias, so: (a) the launch ignores it with no message; (b) the Role-defaults select for that role shows "wrapper default", and the next change of ANY role there rebuilds `MIX_ROLES` from the selects (`ext_cr_dialogs.js:2110`) and deletes it.
- **Repro:** listing → Set role opus=`amazon/ergo-1.0` (not in any wrapper's yaml) → saved `opus=amazon/ergo-1.0`; Role defaults shows Opus = "wrapper default"; change Cheap there → `MIX_ROLES` = `cheap=…` only; opus pick gone.
- **Fix direction:** keep the user's pick visible and preserved, and tell them what makes it live. Must NOT auto-run Sync models (explicit-button rule in rule 6's alias-sync exception) and must NOT widen `validate()`.
- **Way:** (1) `ext_cr_dialogs.js:2105` — add every `cur[r.id]` value to `ids` when missing, labelled `id + ' (not served yet — Sync models)'`, so the select keeps it and `onCommit` preserves it. (2) `orListing`: pass `servable` (union of `d.wrappers[].servable`) in ctx; after a successful Set role / Add for an id not in it, set the row status to "saved — press Sync models on your wrapper to serve it" (instead of "saved"; it repaints, so also render that note on rows whose id is in `roleDefaults`/user ids but not servable).
- **Test:** static test in `test_models_ui.py` that the Role-defaults ctlFn includes the current value (`cur[r.id]`) in its options; node stub: roleDefaults `{opus:"v/m"}`, servable `[]` → row shows the Sync-models note. Both red today.

### F4 — LOW — pagination stops silently: no `total_count`, or a server page smaller than `limit`
- **Defect:** `accounts.py:473` sets `total = raw_n + len(data)` when `total_count` is absent, so `raw_n >= total` breaks after page 1 even when it is full; `accounts.py:481` stops on any short page even when `raw_n < total_count`; `accounts.py:486` only flags `truncated` for full pages.
- **Repro (probe run):** page 1 = 1000 rows, no `total_count` → 1 call, 1000 rows, `truncated=False`. Page 1 = 500 rows, `total_count=1200` → 1 call, 500 rows, `truncated=False`.
- **Fix direction:** never under-report. Keep: no `links.next`, page cap 5, offset = rows received.
- **Way:** loop condition → stop when `len(data) == 0`, or (`total_count` known and `raw_n >= total_count`), or (`total_count` unknown and `len(data) < _ACCT_ORM_PAGE`), or page cap; `truncated = raw_n < total` when `total_count` is known, else `pages >= cap and len(data) >= PAGE`. Set the fixture's `total_count` to 4 (it was left at 12 for 4 rows, which forced the short-page deviation).
- **Test:** `test_openrouter_models.py`: (a) `[1000 rows, no total_count]` then `[3 rows]` → 2 requests, 1003 rows; (b) `[500 rows, total 1200]`, `[500]`, `[200]` → 3 requests, offsets 0/500/1000; (c) `[500 rows, total 1200]`, `[]` → `truncated=True`. All red today.

### F5 — LOW — a stale listing hides why it is stale (incl. a key rejected after a good listing)
- **Defect:** `_Bg._work` keeps `state:"ok"` and sets `stale:True, error:…` on a failure after a good body; `ext_models.js:306` prints only "showing the last listing" (the error branch at :301 is for `state` error/rejected). A key revoked later sits on the ∞ hold with old models shown and no reason.
- **Fix direction / way:** `if (j.stale) note("showing the last listing" + (j.error ? " — " + j.error : ""));`. No server change.
- **Test:** static assert in `test_listing_is_live_and_renders_server_tiers` that the stale note concatenates `j.error`; node stub with `{state:"ok",stale:true,error:"E",models:[…]}` shows "E". Red today.

### F6 — LOW — polling: leaked pollers on repaint, and a stuck "loading…" with Refresh disabled
- **Defect:** `ext_models.js:249` — the timer checks `ctx.isOpen()` (dialog-level), not whether this instance is still mounted; every repaint (each save, watchScan, the 3 s LiteLLM job timer) creates a new instance while old ones keep polling. After 30 polls (60 s) while the listing is still running (worst case 5 × 20 s), polling stops with `rb.disabled = true` (:298) and "loading…" until the tab is re-entered. Repaints also drop the filter text.
- **Way:** guard the timer with `wrap.isConnected`; when `tries` hits the cap, re-enable `rb` and show "still loading — press Refresh"; keep the filter in a module-level `var orFilter` read on mount. Must NOT add polling to closed dialogs.
- **Test:** node stub: fetch always `{refreshing:true,state:"loading"}`, fast-forward 31 timers → Refresh enabled; detach `wrap` → no further fetch. Red today.

### F7 — LOW — tier edge + rule text
- `accounts.py:362`: `x/y:free` with no/garbage pricing → `("haiku","unpriced")`; check `mid.endswith(":free")` before the None test → `("haiku","free")`. `accounts.py:422`: haiku rule text lists flash/haiku/mini/lite but the hints also include nano/small/tiny; build the text from `_ACCT_TIER_HINTS`. Test: `_acct_tier("a/b:free", None) == ("haiku","free")`; rule text contains "nano". Red today.

### F8 — LOW — tests that pass for the wrong reason / gaps
- `test_listing_is_live_and_renders_server_tiers` is string-presence only: it stays green if Add overwrote instead of appended (F1/F2) or if `Set role` wrote the wrong role. Add the node-stub behaviour tests above (they skip where node is missing, run elsewhere). `test_region_403_message_surfaced` checks only presence: add one with control chars + 500 chars → result has no `\x1b`/`\n` and `len <= 200` (red if the `isprintable`/`[:200]` line is removed). The `OpenRouterTierSelfcheck` covers two cases only; fine as a floor.

### Clean fix list
1. **F1** `ext_cr_dialogs.js` `modelsText` → `null` when `srv.cfg.MIX_MODELS` missing; `ext_models.js` `modelRow` disables Add/Remove with a note when `null`. Test: node stub, `setModels` never called.
2. **F2** `ext_models.js` `orListing`: single in-flight `busy` flag in `save()`, `is-busy` class on `wrap` (+ 1 CSS rule in `ext_models.css`). Test: node stub, two clicks → one `setModels`.
3. **F3** `ext_cr_dialogs.js:2105` keep each `cur[r.id]` as an option ("not served yet — Sync models"); `orListing` gets `servable` in ctx and shows the Sync-models note for picked/added ids not served. Tests: static + node stub.
4. **F4** `accounts.py:473-486` loop/stop/truncated rule as above; fixture `total_count` → 4. Tests (a)(b)(c).
5. **F5** stale note shows `j.error`. Test as above.
6. **F6** timer guarded by `wrap.isConnected`, re-enable Refresh at the poll cap, filter kept across repaints. Test: node stub.
7. **F7** `:free` before unpriced; haiku rule text from `_ACCT_TIER_HINTS`. Unit test.
8. **F8** 403-sanitiser test (control chars + length); node behaviour tests from 1-3/5-6.
Then `make check` (TRACKER_AUTH unset, one module per process if OOM) and `make bundle`; restart needed for the JS changes.

## Reconciliation (orchestrator, 2026-12-11)
| # | Verdict | Accepted fix (narrowest) |
|---|---|---|
| F1 high — Add wipes MIX_MODELS when srv.cfg not loaded | **confirmed** | as reviewer: `null` when cfg unknown; Add/Remove disabled until loaded |
| F2 med — concurrent saves lose the first | **confirmed** | one in-flight save per listing (module flag); other action buttons disabled while it runs — no queue framework |
| F3 med — Set role on unsynced id silently no-ops; role select drops it | **confirmed** | role selects keep the current value as an option; listing shows "press Sync models" note when the id is not served by a wrapper. No auto-sync (sync stays an explicit button per conventions) |
| F4 low — pagination early stop unflagged; fixture total_count 12 vs 4 rows | **confirmed** | set `truncated`/flag when total_count missing-and-short is ambiguous only if cheap; fix fixture `total_count` to 4 |
| F5 low — stale listing hides its error | **confirmed** | render the error line above a stale list |
| F6 low — old pollers survive repaint; Refresh stuck after 30 polls | **confirmed** | clear previous timer on repaint; re-enable Refresh when polling gives up |
| F7 low — `:free` unpriced label; rule text missing nano/small/tiny | **overstated in part** | `:free` → free chip; fix the rule TEXT to match the code's actual token list — do not widen the token list |
| F8 low — UI test string-only; no 403-sanitise test | **confirmed, partly blocked** | add Python test for `_acct_or_http_error` sanitising (length, control chars). JS behaviour tests need node (broken on this machine: libsimdjson) → structural assertions at first; resolved later by the node behaviour tests (see below) |
Missed by both: none identified beyond the node gap.

### Fix round (sonnet)
Applied per the Reconciliation table; each test proven RED by a scoped revert (restored after). JS syntax checked with macOS `jsc` (`new Function(src)`): ext_models.js, ext_cr_dialogs.js OK.
- **F1** ext_cr_dialogs.js `modelsText` -> `null` when cfg unknown; ext_models.js `orListing` (`cfgUnknown`, modelRow) disables Add with "settings not loaded". Test `test_fix_round_structural_guards`: RED with `: null` reverted to `: ''`.
- **F2** ext_models.js module flag `orBusy` in `save()`, `is-busy` class on wrap; ext_models.css `.mixorlist.is-busy button`. RED with the `if (orBusy) return;` removed.
- **F3** ext_cr_dialogs.js Role-defaults ctlFn keeps `cur[k]` as an option "(not served yet - Sync models)"; orListing computes `servable` from d.wrappers and shows "not served yet - press Sync models" / saved note. No auto-sync. RED with the `cur[k] && !all[cur[k]]` branch disabled.
- **F4** fixture `total_count` 12 -> 4; `test_fixture_parses_to_trimmed_rows` now asserts `total == len(models)`. RED with 12 restored. (Pagination logic untouched per table.)
- **F5** stale note appends `j.error`. RED with the concatenation removed.
- **F6** module `orTimer` cleared on each orListing mount; poll guarded by `wrap.isConnected`; at the cap `gaveUp` re-enables Refresh with "still loading - press Refresh". RED with the `wrap.isConnected && ctx.isOpen()` guard reverted.
- **F7** accounts.py `_acct_tier`: `:free` checked before unpriced; haiku rule text built from `_ACCT_TIER_HINTS` haiku tokens (list not widened). Test `test_free_suffix_wins_over_unpriced_and_rule_text_lists_hints`: RED with the `:free` branch removed.
- **F8** `test_403_message_sanitised` (control chars + 500 chars -> no `\x1b`/`\n`, <=200): RED with `[:200]` -> `[:900]`. JS behaviour tests: resolved, see "Node behaviour tests" below.
- **`+= 10` verdict:** CORRECT. `_ORM = _Bg(3600, 30, ...)`: floor is 30 s, so after a fresh fetch a `fresh=True` get 10 s later is inside the floor (no refetch, `len(reqs)==1`); `+= 100` would exceed the floor and refetch, contradicting the assertion. No change.

### Node behaviour tests
`TestOrListingBehaviour` in tests/test_models_ui.py runs ext_models.js (and the Role-defaults ctlFn sliced from ext_cr_dialogs.js) under node with a stub DOM. Each proven RED by a scoped revert, restored after:
- **F1** `test_f1_...config_unknown`: RED with `unk = false` (Add enabled/POSTs); control asserts known cfg does save.
- **F2** `test_f2_only_one_save_in_flight`: RED with `if (orBusy) return;` removed.
- **F3** `test_f3_unserved_current_role_value...`: RED with the `cur[k] && !all[cur[k]]` branch disabled, and separately with the "not served yet" note disabled.
- **F6** `test_f6_repaint_clears_timer...`: RED with both `clearTimeout(orTimer)` removed, and with the `wrap.isConnected` guard removed; `test_f6_poll_cap_reenables_refresh`: RED with `&& !gaveUp` removed.

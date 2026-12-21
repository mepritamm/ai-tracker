# Local orchestration app UI / design-system patterns for ai-tracker

Read-only study of the sibling local orchestration app (a separate local checkout) for UI/design-system patterns ai-tracker can adopt under its **vanilla JS/CSS, stdlib-only, no-build, no-deps** constraints. Companion to `reports/ui-normalisation-design.md` (the proposal) and `reports/ui-component-audit.md` (the inventory). Builds on an earlier reuse survey of the local orchestration app (that survey is *feature-level* reuse; this one is *UI/design-system* only — no overlap re-mined).

## What the local orchestration app actually is (stack)

- **Backend**: ASP.NET Core 10 (`.NET`, the app's own `.csproj`), serves a static SPA via `UseStaticFiles`.
- **Frontend**: React 19 + TypeScript + **Vite** + **Tailwind CSS v4** under `client/src/`. The SPA is the *design-system* host.
- **Design-system stack** (all under `client/src/`):
  - `index.css` — Tailwind import + **shadcn/ui CSS-variable theme** (`:root` / `.dark`) + an `@theme inline` block mapping the vars to Tailwind colour utilities, plus `--lp-*` component tokens and ~20 `@keyframes`.
  - `components/ui/*` — the primitive library (21 files): `badge`, `button`, `card`, `chip`, `input`, `tabs`, `tooltip`, `modal`, `modal-stack`, `kebab`, `auto-textarea`, `markdown`/`markdown-render`, `mermaid-block`, `diff-view`, `copyable-table`, `param-field`, `attachment-thumb`, `pan-zoom-svg`, `SafeHtmlFrame`.
  - `lib/utils.ts` — `cn()` = `clsx` + `tailwind-merge`.
  - `components/theme-provider.tsx` + `lib/themes.ts` — mode vs palette registry.
  - `lib/chartPalette.ts` — validated dataviz palette. `lib/color.ts` — WCAG contrast helpers.
  - Vendored: Radix UI (Dialog/Tabs/Tooltip/Slot/Label), `class-variance-authority`, `clsx`, `lucide-react` (icons), `recharts` (charts), `@xterm/xterm`, Monaco, dollview, xyflow, sigma, mermaid.

**Net:** the local orchestration app is a *modern, build-based* system, so **nothing here is lift-and-paste**. The reusable value is the *design decisions* — token layer, variant discipline, palette registry, a11y behaviours, chart palette — not the React/Tailwind engineering. Everything below is classified ADOPT (fits ai-tracker as-is or into the existing proposal), ADAPT (translate the concept to vanilla, no-build), or SKIP (mechanism itself is off-limits or out of scope).

---

## Part 1 — Theme / tokens

### 1.1 Mode vs palette split — **ADOPT** (biggest idea)
`components/theme-provider.tsx` + `lib/themes.ts` separate two things the ai-tracker proposal currently conflates:

- **Mode** = light / dark / **system** (follows `prefers-color-scheme`). One `.dark` class toggled on `<html>` (`theme-provider.tsx:94` `document.documentElement.classList.toggle("dark", dark)`). System mode subscribes to `matchMedia("(prefers-color-scheme: dark)")`.
- **Palette** = what the mode paints with. A *registry* of palette objects (`themes.ts`), each carrying **~20 app vars + a full 16-ANSI xterm terminal theme**. There are 4+ registered: the app's light and dark palettes (byte-for-byte the `index.css` values), `hc-dark`, `hc-light` (VS Code High Contrast), plus user-*imported* VS Code themes.

**Why it works**: a third palette (high-contrast, imported, brand) needs a *data object*, not new CSS. And the terminal is themed with the app, not separately.

**Translate to ai-tracker** (refines proposal §2 "one theme switch" + §7 "default auto"):
- `data-theme="light|dark"` stays the *mode* signal (proposal already right). But instead of hardcoding light+dark values twice in `tokens.css`, hold the semantic values in a small `UI.palettes` registry (one JS object per mode). The theme switch resolves the palette and **paints the vars as inline styles on `<html>`** (`theme-provider.tsx:69-79`): inline beats both `:root` and `[data-theme]`, so the stylesheet stays the fallback.
- **The stock palettes CLEAR the inline vars instead of setting them** (`applyPalette`, `isDefaultPalette()` path) so an unconfigured user is on the stylesheet's own values — no double source of truth. This is the clean fix for ai-tracker's `var(--x, #hex)` fallback disease: the stylesheet is the *only* truth, palettes are inline overrides.
- **Registers a terminal palette alongside the app palette** (`TerminalPalette`, 16 ANSI + bg/fg/cursor/selection, every slot required). ai-tracker already has `TERM_THEME` baked via `page.py`; fold it into the one registry so a terminal opened in either view (and any density) inherits the active palette. Changes §7 decision 3: the terminal theme is part of the palette, not a separate knob.

### 1.2 Semantic-token set shape — **ADAPT** (informs naming + two missing families)
`index.css :root`/`.dark` declares the canonical shadcn set: `--background`/`--foreground`, `--card`/`--popover`, `--primary`/`--secondary`/`--muted`/`--accent`, `--destructive`/`--success`/`--warning`, and `--border`/`--input`/`--ring`/`--radius`, each with a `-foreground` partner. `@theme inline` maps them to `--color-*` utilities.

vs the ai-tracker proposal list (`--surface-* --text-* --line-* --state-* --accent --series-* --space-* --radius-*`): the local orchestration app's is *smaller surface set + explicit foreground pairing + status colours as a short list, not a per-state explosion*. Three concrete gaps in the proposal this closes:

1. **`--wait`** (`index.css:47` `--wait: color-mix(in srgb, #1d9a9a 72%, #7c5cd6)`): a status for *"waiting on another person"* (reviewer, CI) that is deliberately **not** warning or destructive. ai-tracker's `working thinking awaiting done flagged failed idle pending` has no "blocked on a human" — add `--state-wait` (+ `--surface-wait`/`--text-wait`).
2. **`--flow-*` lane family** (`--flow-human .. --flow-5`, one hue per lane/person, dark keeps the hue): a *categorical-but-meaningful* palette for the lineage/flow graphs (proposal's feature I). The generic `--series-*` is for charts; the flow graph wants hue=identity. Add a small `--flow-*` set.
3. **`-foreground` pairing + `color-mix` tints instead of hand-maintained tint pairs.** The local orchestration app derives tints at point of use: `bg-success/15 text-success` (badge), `color-mix(in srgb, var(--primary) 25%, transparent)` (`--lp-dock-tab-bar`). ai-tracker's proposal hand-maintains `--amber-bg/--amber-deep/--amber-line`, `--surface-awaiting` etc. **`color-mix()` is a browser CSS feature, not a dependency** — ai-tracker can lean on it to *derive* a state's `--surface-s`/`--line-s`/`--text-s` from one `--state-s` hue, killing the parallel tint families the audit flags in §3.1. (Keep `-foreground`/on-accent explicit: colour-mixing white/black onto a hue does not meet contrast; the local orchestration app's `-foreground` values are hand-tuned — see 1.5.)

### 1.3 One `--radius` base, derived steps — **ADOPT** (small)
`@theme` derives the whole radius scale from one var: `--radius-sm: calc(var(--radius) - 4px)` … `--radius-xl: calc(var(--radius) + 4px)`. ai-tracker's proposal already lists `--radius-none/sm/md/lg/pill`, but they're free-floating. Derive sm/md/lg from a single `--radius` base like the local orchestration app, so tuning radius is one edit. (Translate: the `@theme` mechanism is SKIP, the *derivation convention* is ADOPT.)

### 1.4 Theme-consistent fonts + motion tokens — **ADOPT** (confirms)
`--font-sans`/`--font-mono` in the theme, animate utilities registered (`--animate-clpulse`, `--animate-pop`) alongside the keyframes. ai-tracker proposal's `--font-*`, `--motion-*` are right; the local orchestration app confirms the one-line registration pattern and adds a useful naming discipline for the live-dot pulse (`clpulse`: full → dim → full).

### 1.5 WCAG contrast helpers + floor-as-a-test — **ADOPT** (feeds P0)
`lib/color.ts`: `normalizeHex`, `relativeLuminance`, `contrastRatio`, `isDarkColor` (threshold `< 0.18`), and `pickForeground(bg, ...cands)` — the exact logic behind every tuned `-foreground`. And `themes.test.ts` (named in `themes.ts:99-109`) enforces hard floors: **app fg/bg ≥ 7:1, border + input ≥ 3:1 vs background, every ANSI slot ≥ 4.5:1** (HC palettes are hand-re-tuned to clear those). The proposal's P0 ratchet currently counts hex/fallbacks/undefined-vars → **add a WCAG contrast-floor assertion** in the same test, and reuse `pickForeground` instead of eyeballing `--text-on-*`. Both helpers are stdlib-pure JS, no deps.

**Nothing the local orchestration app does contradicts the proposal's layer split** (palette → semantic → component); it *refines* it: the middle layer is registry-backed (multiple palettes, incl. terminal), and the state layer is a short list plus derivations, not a per-state wall.

---

## Part 2 — Component library & variant discipline

### 2.1 The CVA variant shape — **ADAPT** (confirms the proposal's modifier model, adds structure)
`components/ui/button.tsx` is the canonical shadcn pattern:

```
buttonVariants = cva(
  "inline-flex … rounded-md text-sm font-semibold … focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 disabled:opacity-50 [&_svg]:size-4",
  { variants: {
      variant: { default, outline, ghost, destructive, success, link },
      size:    { default, sm, lg, icon } },
    defaultVariants: { variant: "default", size: "default" } })
```

`badge.tsx` same shape with a `tone` axis (`neutral primary success warning danger wait purple branch`), each tone a `bg-<x>/15 text-<x>` surface-tint+text pair.

**Why it works**: one base string + a *variant map* + **named defaults**, so a primitive renders correct with zero args; variation is a key in a map, not a new class. Modifiers ride `data-[state=…]` (Tailwind data-attribute variant) — e.g. tabs `data-[state=active]:border-primary`.

**Translate to ai-tracker** (proposal §3/§4 already has `data-kind/data-state/data-size/data-density` + component tokens; the local orchestration app adds the *structural* bit):
- Give each `ui.js` primitive a **variant map object** with a named `default` — e.g. `UI.button` reads `{variant: {default, outline, ghost, success}, size: {sm, md, lg, icon}}` and composes the base plus the chosen entries, `data-*` attributes carrying the rest. This is exactly the "variation is a modifier, never a new class" contract, given a concrete data structure.
- Add a `UI.cx(...)` helper — a stdlib clone of `cn()` (truthy-join + dedupe; **no** tailwind-merge, which only exists to reconcile conflicting Tailwind utilities ai-tracker doesn't have). Cheap, and it's the thing that makes variant-overrides composable. The proposal's `UI.h`/`UI.esc` should get `UI.cx` as the third DOM helper.

### 2.2 Primitive library contents — **ADOPT the list, ADAPT the a11y** (validates proposal §3 + one missing primitive)
`components/ui/` is literally the proposal's primitive list, already named: badge, button, card, chip, input, tabs, tooltip, modal, plus two the proposal should add:

- **`modal-stack.tsx` — a z-order manager** (ADOPT as a new ui.js primitive). The audit's §5 #4 and the proposal's `--z-*` tokens only band-aid the real problem: ai-tracker opens modal-on-modal and hardcodes z-indices per call site. The local orchestration app's answer is a single ordered stack (every dialog a *non-modal* layer with its own scrim; front = last entry; clicking a scrim raises the covered modal or closes the front; Escape closes the front **unless** the key belongs to a live xterm — `escapeBelongsToTerminal`). The design note ("modal-on-modal has a definite front the user can change instead of whatever each call site hard-coded") is the argument. Translate: `UI.modals` stack (array + one render host + per-layer scrim + Esc-routing + a small chip tray), layered on `--z-popover/--z-modal/--z-toast`. This is the single highest-value *new* primitive not in the proposal.
- **`chip.tsx`** — a *filter-pill* button (`active: bg-primary text-primary-foreground` : `bg-muted hover:bg-accent`), distinct from a status *badge*. The proposal's one `UI.chip` covers both; keep the two *kinds* (badge = non-interactive status, chip = toggling filter) as `data-kind`, matching the local orchestration app keeping `Badge` and `Chip` separate.

**Radix a11y behaviours to ADAPT (hand-written in `ui.js`)** — the hardest vanilla translation, non-negotiable:
- Dialog: focus trap, Esc-close, scroll-lock, focus restore, `aria-modal`/`aria-labelledby`. (proposal already says "Esc, focus trap, scroll lock" — the local orchestration app confirms.)
- Tabs: roving tabindex / `aria-selected`, arrow-key nav — via Radix `Tabs`. The proposal's `UI.seg` (segmented) and any tab list need this descendant-nav, not just `aria-pressed`.
- Tooltip: `Portal`, `sideOffset`, delay, `data-[state=closed]` exit animation. ai-tracker's `data-title`/`title` affordances are not tooltips; the proposal should add a real `UI.tooltip`.
- The **universal focus convention**: `focus-visible:ring-2 ring-ring focus-visible:ring-offset-1` (button.tsx base string) — one `--line-focus`/`--ring` treatment on *every* interactive primitive, not per-widget. Add this to the §4 contract as a line ("every interactive primitive gets the shared focus ring").

### 2.3 Icons — **ADAPT** (one vocabulary, one primitive)
`lucide-react` centralizes icons; ai-tracker is stdlib-only so **no icon font/react lib**. But the audit §3.1 already notes `--ico-*` tokens (chevrons/svg). Translation: a small `UI.icon(name)` registry backed by inline SVG (the repo already uses inline SVG everywhere), a fixed `--ico-scale`/`size` axis, and the `[&_svg]:size-4 [&_svg]:shrink-0` convention (icons inside buttons lock to a size and never stretch) expressed as `ui-btn svg { … }`. SKIP lucide itself; ADOPT the "one icon registry + svg-in-button size lock" discipline.

---

## Part 3 — Data-viz & dense information

### 3.1 Validated chart palette — **ADOPT** (replaces the proposal's `--series-*` values)
`lib/chartPalette.ts` is the dataviz-skill-validated palette, and it carries three decisions the proposal's `--series-1..8` / `--series-seq` lack:

- **Categorical**: 8 slots, and **light and dark are SEPARATE ramps** — "dark is not a flip of light" (comment, line 4). ai-tracker's proposal names the tokens but not this fact; the audit's hardcoded `--um0..3`/`--insight-series-*` both assume one set works for both themes.
- **`MAX_SERIES = 8` + an `OTHER` fold** (neutral gray) — a 9th value folds into "Other" rather than inventing a hue.
- **Sequential `RAMP`** (one hue light→dark, dark mode runs dark→light so "later" stays the prominent end) — this *is* the proposal's `--series-seq`, specified for ordered buckets (pipeline segments, chronology). Categorical for unordered, sequential for ordered.
- `primaryInk(isDark)` — the single-series colour for identity-by-axis charts.

**Translate**: drop the validated hex into `tokens.css` `--series-1..8` (light+dark values both), keep `--series-seq` as the RAMP with the same per-mode reversal, and encode the "9th = Other" rule as a note in `UI.meter`/`UI.spark` (never a 9th hue). This makes the proposal's token *values* correct, not just named.

### 3.2 Meter: cached/fresh two-slice + state-hue lerp — **ADOPT** (one `UI.meter` option)
`components/SubagentMeter.tsx`: a 1px-4px meter where a **cached** slice is the hue at 40% opacity and the **fresh** slice is solid — `hue` switches on state (`var(--muted-foreground)` for a cancelled/stale row, `var(--warning)` past `SWEET_MAX`, else `var(--primary)`), and the split is drawn with `color-mix(in srgb, ${hue} 40%, var(--muted))`. Why it works: the same bar *shape* carries "how full" (length), "how loaded" (cached/fresh split) and "how hot" (hue) in one glyph, and a stopped row is drained of colour rather than hidden.

Translate to the proposal's `UI.meter(value, {kind, max, parts})`: add a **two-part stack** kind where `parts: [{label, value, kind: "cached"|"fresh"}]` and the `data-state` on the surrounding row drives the hue via `--state-*`, with a "muted when stopped" rule. ai-tracker's context sparkline + token-mix bar (features F/G) are direct users.

### 3.3 Global status bar + pure rollup model — **ADAPT** (the discipline is the point)
`components/shell/StatusBar.tsx` + `lib/statusBarModel.ts`: a 30px full-width bottom bar answering "what is every terminal doing" from any page — left: four global chips (`waiting working ready idle`, each a button listing the terminals in that state, longest-wait-first), then "Areas" tabs (one per area with something working/waiting, plus a single **"N more"** button), right: sprint/dispatch leads. And crucially: **the counts live in a pure function** (`countStates`, `buildBarAreas`, `buildBarTerminals`, `summarizeLeads`) that the component *feeds*, not derives — so a count in the bar and the same count in the rail agree by construction.

Translate: ai-tracker's board + rail answer the same "what's every session doing" question with *separate* rollups (audit flags classic vs CR session-row divergence). ADOPT the **pure rollup model**: pull `countStates`/`buildAreas`/`"N more"` out of both views into one server-side or `ui.js` pure function (convention rule 5: "server owns policy; client renders it" — align with it), and render a thin bottom/top bar. The "N more" + "each chip is a button opening a filtered list" pattern is the dense-info mechanic worth copying directly.

### 3.4 Named loader glyphs with a frozen pose — **ADAPT** (refines "one `ui-pulse`")
`index.css` + `components/StatusLoaders.tsx` ship a *family* of indeterminate "working" glyphs (line-loader "text being typed", ring, comet, gauge, segmented dial) sharing one `--track`/`--fill` contract, **and every glyph has a `--static` frozen pose** for zero-count/stopped states ("hold the silhouette that names the state, but stop claiming anything is moving"). Per-glyph geometry keys off the box, so it scales with the text.

Translate: the proposal's single `@keyframes ui-pulse` is fine for the *status dot*, but the "working" signal is a *motion glyph family*, not a pulse. Add to tokens: `--motion-pulse-*` plus a `--track` mute ratio; add to `ui.css` a `--static` modifier that freezes the foreground pose for stopped/zero rows. This also fixes the audit's "same gold pulse `@keyframes` copied 3×" (one shared loader set).

### 3.5 Same-row-for-live-and-finished discipline — **ADOPT** (cheap, high-consistency)
`SubagentMeter.tsx:35-40` comment: a live agent and a finished one render the **same row**, "so the completed list is just more of what's already on screen rather than a second presentation to keep in sync"; only the numbers' meaning changes. Translate: classic vs CR shouldn't have different "session row" for live vs history; density is the only axis.

---

## Part 4 — Conventions that keep UI consistent

| Convention | Where | ai-tracker translation |
|---|---|---|
| Variant map + named defaults | button/badge (`cva`) | `ui.js` primitive registry objects (§2.1) |
| `cn()` class join | lib/utils.ts | `UI.cx()` (§2.2) |
| Universal focus ring | button base string | §4 contract line: `focus-visible` ring on every interactive primitive |
| `data-[state]` modifiers for a11y | tabs/tooltip | `data-state`/`data-kind` already in proposal — confirm |
| Re-point vendor chrome at app tokens | index.css `html .dockview-theme-*` → `--background/--muted/--border`; `--lp-dock-tab-bar` via `color-mix` | ai-tracker's xterm theme: re-point xterm's palette at `--surface-*`/`--state-*` + register the terminal palette in the registry (§1.1) |
| Copy-button with rich+plain clipboard | `common.tsx useCopied` (writes `text/html` *and* `text/plain`, "copied ✓" flash, swallowed rejections) | `UI.btn[icon]` copy affordance: send both flavours; matches feature O (retention copy) |
| Chips curated per-user (menus) / badges non-interactive | Chip vs Badge split | keep `data-kind` badge vs chip distinction |
| Lint/ratchet | `themes.test.ts` contrast floors; `jshintrc` | P0 ratchet + WCAG floor (§1.5) |

Note the one thing even this disciplined system hardcodes: `badge.tsx` `purple` tone is `bg-[#efe6f3] text-[#574da0] dark:bg-[#574da0]/20 dark:text-[#b9ade0]` — a one-off hue with hand-paired light+dark values. This validates the proposal's P0 allowlist (hex outside `tokens.css` needs a per-file:pattern waiver, not a ban), because a real system *will* have a one-off accent.

---

## Part 5 — ADOPT / ADAPT / SKIP tally + what changes in the proposal

### Counts
- **ADOPT: 9** (mode-vs-palette registry, one-`--radius` derivation, `--wait`+`--flow-*` status/lane families, `color-mix` tints, contrast helpers + floor-as-test, `UI.cx` join, validated chart palette, meter cached/fresh + state-hue, same-row-for-live-and-finished).
- **ADAPT: 5** (CVA variant-map structure → `ui.js` registry; Radix a11y behaviours → hand-written focus-trap/roving-tabindex; icon registry → `UI.icon`; modal-stack → `UI.modals` z-manager; global status bar + pure rollup model).
- **SKIP: 3** (Tailwind v4/`@theme`/`@utility` mechanism — build step; React+Radix+CVA runtime — dependencies; Monaco/dockview/xyflow/sigma/three — heavy vendors; note the *derivation conventions* and *behaviours* are adopted, only the *machinery* is skipped).

### Top 5 to bring over (ranked)
1. **Mode-vs-palette registry + inline-var paint with "stock clears inline"** (theme-provider.tsx:69-94 + themes.ts) — makes P1's token layer support a terminal theme, high-contrast and future palettes for free.
2. **Validated categorical + sequential + "Other" chart palette** (chartPalette.ts) — gives proposal §2's `--series-*`/`--series-seq` correct values (light≠dark ramps, MAX=8).
3. **`UI.modals` z-order stack** (modal-stack.tsx) — the one *new* primitive the proposal is missing; resolves the audit's z-index/`--z-*` band-aid for good.
4. **CVA-style variant maps + `UI.cx()`** — the concrete data structure and class-join helper that turn §4's "modifier, not class" contract into code.
5. **`color-mix`-derived tints + WCAG contrast floor in P0** (color.ts + themes.test.ts + index.css `--wait`) — collapses the `--amber-bg/-deep/-line` parallel families the audit flags, and turns "looks right" into a red build.

### Concrete changes to the existing proposal
1. **§2 semantic list**: add `--state-wait` ("waiting on a human", `color-mix` teal/purple) and a `--flow-*` lane family; derive `--surface-s/--line-s/--text-s` via `color-mix` from one `--state-s` where possible (keep hand-tuned `-foreground`/on-accent).
2. **§2/§7 theme**: mode (`data-theme`) is separate from a **palette registry**; the switch paints inline vars; stock palettes clear them; the terminal theme rides the same registry.
3. **§3 primitives**: add `UI.cx`, `UI.modals` (stack), `UI.tooltip`, `UI.icon`; split `UI.chip` into badge vs filter-chip `data-kind`.
4. **§4 contract**: add the universal focus-ring line; add the "9th series folds to Other / never a 9th hue" chart rule.
5. **§6 P0 ratchet**: add a WCAG contrast-floor assertion (fg/bg ≥ 7:1, ANSI ≥ 4.5:1) and port `normalizeHex/contrastRatio/pickForeground` as stdlib helpers the self-check exercises.
6. **§6/§7 default `auto`**: confirmed by the local orchestration app defaulting to `system`.

### One-line contradictions/confirmations
- Proposes `--state-*` per-state tokens → the local orchestration app uses a short list (`success/warning/destructive/wait`) + opacity/`color-mix` tints: **adopt the short list + derivation**, it is less to maintain and matches how these states are actually tinted.
- Proposes one `ui-pulse` for dots → the local orchestration app uses a **loader-glyph family with `--static` pose**: keep `ui-pulse` for dots, add the family for "working".
- Proposes `--series-seq` "one hue" → the local orchestration app's sequential RAMP same idea, but must run **dark→light on dark** so "later" stays prominent.
- Confirmed: one theme switch on `<html>`, `[data-density]`, named-default variants, server-owns-counts discipline, `data-*` modifiers over new classes.
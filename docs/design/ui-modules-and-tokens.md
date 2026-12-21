# UI modules and the token layer

The front end is split into three layers, each owning its own styles and behaviour:

- **Shared** — the design-token layer, UI primitives, and widgets both views render.
- **Control Room** — the alternate UI's board, rail, detail, dialogs and terminal chrome.
- **Classic dashboard** — the original sidebar/detail view.

A file belongs to exactly one layer; the page is assembled from all three at serve time, so there is still no build step.

## Tokens: mode is separate from palette

One token file defines every raw colour value. A **mode** (light/dark) and a **palette** are independent axes: the mode is a root attribute, and a palette is a second root attribute that overrides the semantic colours for both views at once. The default palette is the Control Room look; the previous dashboard colours survive as a registered "classic" palette. State colours (waiting, working, done, flagged, failing), chart series and terminal colours are all semantic tokens, so both views resolve the same values instead of near-miss copies.

Components must not name raw hex values or the primitive palette layer; a ratchet test counts raw values outside the token layer and may only go down.

## Shared primitives and widgets

Primitives (buttons, chips, inputs, badges, the modal stack with focus trap/Escape/scrim, tooltips, tabs, meters, loaders) are defined once with no view logic. Widgets that both views render (session rows, links, todos, notes) live in the shared layer. Each view registers itself with a small view/navigation seam instead of reaching into the other's DOM.

## Rules that keep it honest

- The server owns policy; the page renders it. Thresholds, labels and ranking are not re-derived in the browser.
- Vendored assets load lazily, only when the feature that needs them activates.
- Contrast floors are checked per palette and mode; a new palette that fails contrast fails the gate.
- Known gap: a data-URI favicon cannot read CSS variables, so it keeps fixed colours.
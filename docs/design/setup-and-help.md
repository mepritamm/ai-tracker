# Setup and Help: design decisions

## The server owns content and done-state

Help prose and the rules for what counts as a finished step live in Python, not in the page. The screen fetches the content and a separate live-state answer, and renders both. A step is done because the server says so from its existing reads, never because a button was clicked. This keeps one source of truth, lets the same content serve search and hints, and lets non-local callers receive the prose with every path-bearing prompt and control removed.

## Config's blocks are mounted, not copied

A guide step that needs an action mounts the same block Config uses — service install, tunnel, update, wrappers, Claude login — instead of a second implementation. The block carries its own confirm, warning and caution text, so the guide and Config cannot drift. Service install, tunnel start and Claude login gained a confirm in the shared block, which means both surfaces got it at once. Read-only and tunnel visitors get a prose fallback, not a disabled control.

## Writes are compare-and-set

A setting changed from a guide step carries the value the caller last saw. The write is atomic under the store's lock: two tabs sharing one expectation produce exactly one save and one conflict, and the loser re-reads instead of overwriting. Undo writes the previous value the same way.

## Hand-off and cross-tab sync

Steps that cannot act inline hand off to the exact Config section through a deep link in one reused named tab. The link can name a control to highlight: the app tab rings it and never runs it. A state-change broadcast makes other tabs re-read the live state, so a step ticks off in the guide while the change is made in the app tab. `?` is one global binding: it opens in place on a normal view, and in a second tab when a Config dialog or the terminal overlay is open, so the modal keeps its place.

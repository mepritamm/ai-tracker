"""Pre-rename alias. `aitracker` is `bob` (renamed 2026-12). An install still on a pre-rename
version runs its in-app Update by (1) importing aitracker.server/.cli/.config/.page from the new
tree and (2) re-exec'ing `python -m aitracker`, and its launchd plists run `-m aitracker`. This
package makes those land on bob. It holds no state and is never imported by bob itself."""
import sys
import bob
from bob import __version__, cli, config, page, server   # the old pre-flight's whole surface
for _n in ("cli", "config", "page", "server"):
    sys.modules[__name__ + "." + _n] = getattr(bob, _n)
del _n
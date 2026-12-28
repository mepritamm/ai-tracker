# Deep links

Every view, panel and dialog in the tracker has its own real-path URL, so you can copy the address
from your browser into a new tab, a note or a chat and land in the same place. The browser's back and
forward buttons move through views and dialogs, and closing a dialog returns to the view it sits on.

## What has a URL

- Views: the board, the sessions list (with the current search), insights, plans and the artifacts
  list, the search page, and the whole terminal and pending surfaces.
- A session: `/session/<id>`, and each panel on it, for example `/session/<id>/panel/files`.
- Config sections and Setup and Help topics.
- Dialogs open on top of their view, so a link can point at one directly — a diff, a message, an
  agent, the plan reader, a prompt, a task, a terminal, and the rest.
- Old `#help` and `#config` links still work: they are rewritten to the path form when the page loads.

## Link tokens

A link never carries a file or plan location. Where a link names a file, a plan or a plan revision,
the URL holds a short server-issued code instead, so a link says which item is meant without saying
where it lives on disk. Those links resolve against this tracker's own session data; opening one on a
tracker that has never seen that session cannot resolve it and shows the matching error below.

## Broken and stale links

A link that no longer resolves keeps its URL and shows a registered `DL-` code with a plain message
and a way back to the parent view — a session that was pruned, a file that left the session, a
terminal that ended. An unknown path gets a short server-built error page that never echoes the
path back.

| Code | Meaning |
|---|---|
| `DL-ROUTE` | This page does not exist. |
| `DL-ESCAPE` | This link is malformed. |
| `DL-TOKEN` | This link's reference is malformed. |
| `DL-SESSION` | That session was not found; it may have been pruned. |
| `DL-FILE` | That file is no longer part of this session. |
| `DL-PLAN` | That plan is no longer part of this session. |
| `DL-REV` | That plan revision was not found. |
| `DL-ITEM` | That item is no longer part of this session. |
| `DL-MOVED` | That prompt or task has moved. |
| `DL-ENDED` | That terminal or job has ended. |
| `DL-PENDING` | That pending item has been cleared. |
| `DL-SECTION` | That Config section does not exist. |
| `DL-AMBIGUOUS` | This link matches more than one item. |

## Where failures are recorded

A link failure is recorded once, whether it was found in the page or by the server. Records are
deduplicated, capped, and hold no path and no token — only the code, where resolution failed, a count
and the times. They live in a local, git-ignored record and are seen in three places:

- **Config → Data files → Link errors** lists them and can clear them.
- **`/fix-flags`** lists the same records next to your flags, for investigating and fixing.
- The page and server themselves, at the moment of failure.

A read-only page or a load from outside the machine records nothing.

## Limits

- **Prompts and tasks are linked by position.** When the item at that position is no longer the one
  that was linked, the link shows `DL-MOVED` and whatever is at that position now, keeps its URL, and
  records the failure. It does not silently open a different prompt or task.
- **Action dialogs open their form only.** A rename, model or effort link, or the new-session link,
  opens the dialog with its controls; it never performs the action by itself.
- **Login dialogs link to Config → Server** with the login button highlighted. No login terminal is
  opened by a link.
- **A terminal or job link only views** an existing one; it does not start anything.

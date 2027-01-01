

class DirectScanRequired(ValueError):
    """A valid document's on-disk identity cannot safely key index postings."""


class Provider:
    prefix = ""              # id namespace ("" = default/Claude with bare ids)
    agent_cli = None         # optional {id,label,bin,version,doctor,update,update_timeout,restarts_sessions}
    deep_search = False

    def scan_items(self, sid, terms, cursor="", deadline=None):
        return {"items": [], "cursor": "", "share": 1.0, "skipped": 0, "missed": 0}

    def pending_call(self, sid, call_id):
        return None

    def thinking_block(self, sid, ref, key):
        return None

    def running(self):       # live agent processes: [{id,pid,version,kind,entrypoint,job,host,state,status_raw,cwd,title,model}]
        return []

    def available(self):     # is this tool's data present on the machine?
        return True

    def list(self, limit=None):  # -> [session summary dicts]; limit=None = provider default
        return []

    def parse(self, sid):    # full id -> detail dict (or None if not found)
        return None

    def plan_events(self, sid):  # (events, backups) for the plan view; Claude only
        return [], []

    def image(self, sid, ref):
        return None

    def search(self, q):     # -> [search result dicts] (optional)
        return []

    def index_docs(self):
        # None means this provider must keep scanning.
        return None

    def index_text(self, path, offset, ino, max_bytes, deadline):
        # -> (new_offset, items, restart). An item is the searchable text, or (text, pos, length)
        # with the absolute byte range of its source line, newline included. Positions are only for
        # append-only line logs; they let search re-read those lines instead of the whole file.
        raise NotImplementedError

    def usage_docs(self):
        return None

    def usage_events(self, path, offset, pending, max_bytes=50 << 20, deadline=None, record_budget=50 << 20):
        raise NotImplementedError

    def term_home(self, sid, meta=None):  # -> (raw run dir, branch) the terminal should resume in; ("", "") = none recorded
        return "", ""

    def exists(self, sid):   # does this session actually exist?
        # registry.drill() calls this BEFORE any drill-down method, so a bogus id
        # 404s instead of reaching the empty defaults below. The default here is
        # correct but not cheap (a full parse); a provider whose parse() does real
        # work should override with a lighter check (see ClaudeProvider.exists /
        # AuggieProvider.exists — a plain lookup/file-existence check).
        return self.parse(sid) is not None

    # --- drill-downs: the click-through views behind the detail panels. Routes reach
    # these through registry.drill(), never through one provider's own session lookup,
    # so a namespaced id can't fall off the seam. registry.drill() checks exists()
    # first and 404s when the session is bogus — so the defaults below are only ever
    # reached for a session that DOES exist, where they mean "the session exists,
    # this tool records nothing here" — an empty modal, not an error. ---

    def output(self, sid, cmd_id):        # a command's captured output
        return {"cmd": "", "out": "", "ok": True}

    def diff(self, sid, target):          # every edit to one file, oldest-first
        return []

    def shell(self, sid, shell_id):       # a background shell's tail
        return {"cmd": "", "out": "", "running": False}

    def agent(self, sid, aid):            # a background agent's transcript
        return {}

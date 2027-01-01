import collections, datetime, difflib, hashlib, json, os, pickle, re, subprocess, sys, threading, time, zlib
from urllib.parse import unquote, urlparse

from . import config

TRACKER_LINE_PREFIX = "[bob note] "                 # name kept (KEEP list, conventions.md queued-note text)
LEGACY_LINE_PREFIXES = ("[ai-tracker" " note] ",)   # typed by pre-rename installs; recognised, never typed
LINE_PREFIXES = (TRACKER_LINE_PREFIX,) + LEGACY_LINE_PREFIXES

def is_bob_line(text):
    return isinstance(text, str) and text.lstrip().startswith(LINE_PREFIXES)

def strip_line_prefix(text):
    """Text after Bob's note prefix (current or legacy), or None when it has none."""
    if not isinstance(text, str):
        return None
    s = text.lstrip()
    for p in LINE_PREFIXES:
        if s.startswith(p):
            return s[len(p):]
    return None


def usage_identifier(value):
    """Keep only bounded identifier-shaped metadata, never arbitrary text."""
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_./:+\[\]-]{1,256}', value) else ''


def path_ref(sid, kind, value):
    """Opaque, session-salted reference for a filesystem path (deep links).

    First 16 hex of sha256(sid NUL kind NUL value). The salt is the session id,
    so a ref means nothing outside its session. It is opaque, not secret: the sid
    rides in the same URL, so a caller who can guess a path can confirm it offline
    (it cannot be reversed into an unguessed path). The server resolves it by
    scanning that session's own items. os.fsencode keeps surrogate-escaped
    filesystem names hashable.
    """
    raw = str(sid).encode("utf-8", "surrogatepass") + b"\0" + str(kind).encode("ascii", "replace") \
        + b"\0" + os.fsencode(value if isinstance(value, str) else str(value))
    return hashlib.sha256(raw).hexdigest()[:16]


def usage_number(value):
    """Keep finite nonnegative numeric usage within SQLite integer range."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= (1 << 63) - 1 else 0


def context_series(points, limit=120):
    """Keep each time-ordered bucket's peak without inventing intermediate data."""
    if not points or limit < 1:
        return []
    points = sorted((t, v) for t, v in points if t and v is not None)
    n = len(points)
    if n <= limit:
        return [list(p) for p in points]
    buckets = [None] * limit
    for i, point in enumerate(points):
        k = i * limit // n
        if buckets[k] is None or point[1] > buckets[k][1]:
            buckets[k] = point
    return [list(point) for point in buckets if point is not None]


def usage_mix_new():
    """A mergeable usage mix; None means the component was not reported."""
    return {k: None for k in ('uncached_in', 'cache_read', 'cache_write_5m',
                              'cache_write_1h', 'cache_write_total', 'out_visible',
                              'out_thinking', 'out_total')}


def usage_mix_add(acc, usage, provider='claude'):
    """Accumulate one provider usage record, preserving unsupported splits."""
    if not isinstance(usage, dict) or not usage:
        return
    def number(v):
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= (1 << 63) - 1:
            return v
        return None
    cache = usage.get('cache_creation')
    cache = cache if isinstance(cache, dict) else {}
    detail = usage.get('output_tokens_details')
    detail = detail if isinstance(detail, dict) else {}
    output = number(usage.get('output_tokens'))
    thinking = number(detail.get('thinking_tokens')) if provider == 'claude' else None
    values = {'uncached_in': number(usage.get('input_tokens')),
              'cache_read': number(usage.get('cache_read_input_tokens')),
              'cache_write_total': number(usage.get('cache_creation_input_tokens')),
              'cache_write_5m': number(cache.get('ephemeral_5m_input_tokens')) if provider == 'claude' else None,
              'cache_write_1h': number(cache.get('ephemeral_1h_input_tokens')) if provider == 'claude' else None,
              'out_total': output, 'out_thinking': thinking,
              'out_visible': output - thinking if output is not None and thinking is not None and thinking <= output else None}
    # A component is only known when every usage record reports it.
    if '_seen' not in acc:
        acc.update(values)
        acc['_seen'] = True
    else:
        for key, value in values.items():
            acc[key] = acc[key] + value if acc[key] is not None and value is not None else None


def usage_mix_merge(acc, other):
    if not other.get('_seen'):
        return
    if not acc.get('_seen'):
        acc.update(other)
        return
    for key in usage_mix_new():
        acc[key] = acc[key] + other[key] if acc[key] is not None and other[key] is not None else None


def usage_mix_result(acc, provider='claude'):
    """Return display values and percentages; formatting never determines policy."""
    mix = {k: acc.get(k) for k in usage_mix_new()}
    denominator = [mix['uncached_in'], mix['cache_read'], mix['cache_write_total']]
    total = sum(denominator) if all(x is not None for x in denominator) else None
    mix['input_total'] = total
    mix['cache_hit_pct'] = round(100 * mix['cache_read'] / total, 1) if total else None
    def segments(rows, total):
        return [{'label': label, 'value': value,
                 'pct': round(100 * value / total, 2) if value is not None and total else None}
                for label, value in rows]
    if provider == 'auggie':
        inputs = [('Uncached input', mix['uncached_in']), ('Cache read', mix['cache_read']),
                  ('Cache write (split not reported by Auggie)', mix['cache_write_total'])]
    else:
        inputs = [('Uncached input', mix['uncached_in']), ('Cache read', mix['cache_read']),
                  ('Cache write 5m', mix['cache_write_5m']), ('Cache write 1h', mix['cache_write_1h'])]
    outputs = [('Visible output', mix['out_visible']), ('Thinking output', mix['out_thinking'])]
    mix['input_segments'] = segments(inputs, total)
    mix['output_segments'] = segments(outputs, mix['out_total'])
    mix['note'] = ('Cache-write duration and output thinking splits not reported by Auggie.'
                   if provider == 'auggie' else '')
    return mix


def safe_path_component(s):
    """Reject a URL-sourced id that could escape its intended directory once joined
    into a filesystem path (`../../etc/passwd`-style traversal, an absolute path or
    separator smuggled in, a NUL byte) — the id portion of a namespaced sid
    (`auggie:<id>`, `augment-vscode:<ws>:<uuid>`, a bare Claude session id, …) is
    untrusted, sourced straight from the URL. Also rejects glob metacharacters
    (`*?[]`): a provider that reaches its lookup via glob.glob() would otherwise
    honour them and disclose an arbitrary sibling session instead of 404ing. Every
    real id across every provider is a bare filename/uuid with no separators, dots-
    run, or glob syntax, so this rejects nothing legitimate. Returns the id
    unchanged if safe, else None — callers treat None as "not found", never raise.

    This is the shared seam: every provider must call this instead of writing its
    own copy — see bob/providers/auggie.py and augment_ext.py.
    """
    if not s or "\x00" in s:
        return None
    if "/" in s or "\\" in s or os.sep in s:
        return None
    if os.altsep and os.altsep in s:
        return None
    if ".." in s:
        return None
    if any(c in s for c in "*?[]"):
        return None
    return s


def _dur(a, b):
    if not (a and b):
        return ""
    try:
        import datetime as _dt
        fmt = "%Y-%m-%dT%H:%M:%S"
        s = (_dt.datetime.strptime(b[:19], fmt) - _dt.datetime.strptime(a[:19], fmt)).total_seconds()
    except ValueError:
        return ""
    if s < 60:
        return "%ds" % s
    if s < 3600:
        return "%dm" % (s // 60)
    return "%dh %dm" % (s // 3600, (s % 3600) // 60)


def _names(items, n=4):
    short = [os.path.basename(p) for p in items[:n]]
    extra = len(items) - n
    return ", ".join(short) + (" +%d more" % extra if extra > 0 else "")


_FILLER = re.compile(
    r"^(can|could|would|will)\s+(you|i|we)\b|"
    r"^(please|kindly|hey|hi|hello|so|ok|okay|now|also|just|lets|let's|"
    r"i\s+want\s+(you\s+)?to|i\s+would\s+like\s+(you\s+)?to|i'?d\s+like\s+(you\s+)?to|"
    r"help\s+me|we\s+need\s+to|i\s+need\s+(you\s+)?to)\b", re.I)


def _short_title(s, maxw=8, maxc=56):
    """Boil a long first prompt down to a short, title-like phrase."""
    s = " ".join((s or "").split())
    s = re.split(r"(?<=[.?!])\s", s)[0]          # first sentence only
    prev = None
    while prev != s:                              # peel leading filler ("Can you", "I want you to"…)
        prev = s
        s = _FILLER.sub("", s).strip(" ,:-")
    words = s.split()
    out = " ".join(words[:maxw])
    if len(out) > maxc:
        out = out[:maxc].rsplit(" ", 1)[0]
    if len(words) > maxw or len(out) < len(s):
        out = out.rstrip(" ,.;:") + "…"
    return (out[:1].upper() + out[1:]) if out else s[:maxc]


def _first_line(s, n=200):
    for ln in s.strip().splitlines():
        ln = ln.strip().lstrip("#").strip()
        if ln:
            return ln[:n]
    return ""


def _git_branch(cwd):
    """Current branch of the checkout at cwd — handles git worktrees, where `.git`
    is a file pointing at the real gitdir. Auggie doesn't record the branch (Claude
    does, in its JSONL), so we read it from the repo to reach parity."""
    if not cwd:
        return ""
    try:
        gitpath = os.path.join(cwd, ".git")
        if os.path.isfile(gitpath):                       # worktree: "gitdir: <path>"
            with open(gitpath, encoding="utf-8") as fh:
                line = fh.read().strip()
            head = os.path.join(line[7:].strip(), "HEAD") if line.startswith("gitdir:") else ""
        else:
            head = os.path.join(gitpath, "HEAD")
        with open(head, encoding="utf-8") as fh:
            ref = fh.read().strip()
        if ref.startswith("ref: refs/heads/"):
            return ref[len("ref: refs/heads/"):]
        return ref[:12]                                   # detached HEAD -> short sha
    except OSError:
        return ""


def git_worktree_root(path):
    """(root, wt_top) when `path` is inside a LINKED git worktree, else ("", ""). Pure file
    reads, never raises. A main checkout, plain dir, submodule or bare repo gives ("", "")."""
    try:
        d = os.path.realpath(path)
        while d and not os.path.lexists(os.path.join(d, ".git")):
            up = os.path.dirname(d)
            if up == d:
                return "", ""
            d = up
        dotgit = os.path.join(d, ".git")
        if not os.path.isfile(dotgit):
            return "", ""
        with open(dotgit, encoding="utf-8") as fh:
            line = fh.read().strip()
        if not line.startswith("gitdir:"):
            return "", ""
        g = os.path.normpath(os.path.join(d, line[7:].strip()))
        with open(os.path.join(g, "commondir"), encoding="utf-8") as fh:
            c = os.path.normpath(os.path.join(g, fh.read().strip()))
        if os.path.basename(c) != ".git" or not os.path.isdir(os.path.dirname(c)):
            return "", ""
        return os.path.realpath(os.path.dirname(c)), os.path.realpath(d)
    except (OSError, ValueError):
        return "", ""


_MAIN_REPO_MEMO = {}


def main_repo_root(cwd):
    """Resolve main checkout for a linked worktree, or its ordinary repo root."""
    if not isinstance(cwd, str) or not cwd or not os.path.isabs(cwd):
        return ""
    if cwd in _MAIN_REPO_MEMO:
        return _MAIN_REPO_MEMO[cwd]
    main, _ = git_worktree_root(cwd)
    if not main:
        try:
            d = os.path.realpath(cwd)
            while d and not os.path.lexists(os.path.join(d, ".git")):
                parent = os.path.dirname(d)
                if parent == d:
                    d = ""
                    break
                d = parent
            main = d
        except (OSError, ValueError):
            main = ""
    if len(_MAIN_REPO_MEMO) >= 1024:
        _MAIN_REPO_MEMO.pop(next(iter(_MAIN_REPO_MEMO)))
    _MAIN_REPO_MEMO[cwd] = main
    return main


def _lenient_real(p):
    """realpath of the longest EXISTING prefix of `p` plus the missing remainder, so a deleted
    path under a symlinked tmp root still compares equal to its realpath'd siblings."""
    p = os.path.normpath(p)
    rest = []
    while p and not os.path.lexists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        rest.append(os.path.basename(p))
        p = up
    return os.path.join(os.path.realpath(p), *reversed(rest))


def _admin_entries(root):
    """[(admin_dir G, worktree dir X)] for every `<root>/.git/worktrees/*/gitdir` whose content
    is `<X>/.git` (relative content resolved against G). Matched by CONTENT, never by basename:
    git appends digits on a name collision (`api`, `api1`). Pure reads, never raises."""
    out = []
    try:
        wdir = os.path.join(root, ".git", "worktrees")
        for name in sorted(os.listdir(wdir)):
            g = os.path.join(wdir, name)
            try:
                with open(os.path.join(g, "gitdir"), encoding="utf-8") as fh:
                    t = os.path.normpath(os.path.join(g, fh.read().strip()))
            except OSError:
                continue
            if os.path.basename(t) == ".git":
                out.append((g, _lenient_real(os.path.dirname(t))))
    except OSError:
        pass
    return out


def _admin_dir_for(root, path):
    """The admin dir `<root>/.git/worktrees/<n>` registered for worktree `path`, found by the
    `gitdir` file's content (review D2), or ""."""
    want = _lenient_real(path)
    for g, x in _admin_entries(root):
        if x == want:
            return g
    return ""


def deleted_worktree_root(raw):
    """The main-checkout root when `raw` is a MISSING path that was a linked worktree, else "".
    T = first ancestor of the nearest existing ancestor (inclusive) that has a `.git` entry; it
    must be a directory (a `.git` file is a linked worktree/submodule: not a deleted-worktree
    home). Root when (a) a surviving admin entry names `raw` or an ancestor of it, or (b) `raw`
    lies under `T/.claude/worktrees/`. Pure file reads, never raises."""
    try:
        if not raw or os.path.lexists(raw):
            return ""
        t = os.path.dirname(os.path.normpath(raw))
        while t and not os.path.isdir(t):
            up = os.path.dirname(t)
            if up == t:
                return ""
            t = up
        t = os.path.realpath(t)
        while not os.path.lexists(os.path.join(t, ".git")):
            up = os.path.dirname(t)
            if up == t:
                return ""
            t = up
        if not os.path.isdir(os.path.join(t, ".git")):
            return ""
        want = _lenient_real(raw)
        for _g, x in _admin_entries(t):
            if want == x or want.startswith(x.rstrip(os.sep) + os.sep):
                return t
        if want.startswith(os.path.join(t, ".claude", "worktrees") + os.sep):
            return t
    except (OSError, ValueError):
        pass
    return ""


def _iso_epoch(s):
    try:
        import datetime as _dt
        return _dt.datetime.strptime((s or "")[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=_dt.timezone.utc).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _ts_epoch(s):
    """ISO timestamp -> epoch keeping sub-second precision (unlike _iso_epoch, which floors to
    the second). Used to order sessions started in the same second when attributing agents."""
    try:
        import datetime as _dt
        return _dt.datetime.fromisoformat((s or "").replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _window(text, ql, pad=70):
    t = " ".join(text.split())
    i = t.lower().find(ql)
    if i < 0:
        return t[:160]
    s, e = max(0, i - pad), min(len(t), i + len(ql) + pad)
    return ("…" if s > 0 else "") + t[s:e] + ("…" if e < len(t) else "")


TEST_RE = re.compile(r"\b(pytest|jest|vitest|mocha|go test|cargo test|rspec|"
                     r"npm (run )?test|yarn test|pnpm test|mvn test|gradle test|"
                     r"phpunit|tox|nox|ctest|unittest)\b")

COMMIT_MSG_RE = re.compile(r"-m\s+(['\"])(.+?)\1", re.S)

# PR/MR links a session touched: GitHub /pull/N, Bitbucket /pull-requests/N,
# GitLab /merge_requests/N. Scanned out of assistant text + command output so the
# app can list them as clickable links (see collect_prs).
PR_URL_RE = re.compile(r"""https?://[^\s<>"'()\[\]]+?/(?:pull|pull-requests|merge_requests)/\d+""")
# Where a real command can START: line start, a separator (`;` `&` `|`), or an opener that begins a
# NESTED command — `$( … )` / a subshell / backtick, or a loop-or-conditional body (`do`/`then`/`else`).
# Anchoring here keeps a script that merely MENTIONS "gh pr create" from having its output mislabelled
# as a created PR, while still catching the real invocation the bare-line anchor missed:
# `url=$(gh pr create …)` inside a `for r in …; do … done` fan-out over sibling repos.
_CMD_START = r"(?:^|[\n;&|(`]|\b(?:do|then|else)\s)\s*"
# an ACTUAL `gh pr create` invocation (its result URL is a PR this session created).
PR_CREATE_RE = re.compile(_CMD_START + r"gh\s+pr\s+create\b")
# NUMBER-BEARING state signals only — so we never guess a PR's fate from a bare "merged" that might
# describe someone else's PR. A GitHub merge-commit subject (`Merge pull request #N from …`, seen in
# git-log output) or an explicit `gh pr merge/close N`. Number is captured; matched to a PR by num.
PR_MERGED_RE = re.compile(r"Merge pull request #(\d+)\b|" + _CMD_START + r"gh\s+pr\s+merge\s+#?(\d+)\b")
PR_CLOSED_RE = re.compile(_CMD_START + r"gh\s+pr\s+close\s+#?(\d+)\b")


def collect_prs(acc, text, ts, created=False, narr=False):
    """Merge PR/MR URLs found in `text` into acc (url -> entry). `created` = URL from a
    `gh pr create`/MCP result. `narr` = the assistant narrated about it (shown only if it's the
    session's own repo — see pr_worked; a cross-repo status-report mention doesn't count). A
    prompt-only reference passes neither flag → stays hidden. Dedupes by URL; flags are sticky;
    keeps the latest timestamp."""
    if not text:
        return
    for raw in PR_URL_RE.findall(text):
        url = raw.rstrip("/.,);]'\"")
        e = acc.get(url)
        if not e:
            m = re.search(r"([^/]+/[^/]+)/(?:pull|pull-requests|merge_requests)/(\d+)", url)
            e = acc[url] = {"url": url, "repo": m.group(1) if m else "",
                            "num": m.group(2) if m else "", "created": False, "narr": False,
                            "state": "", "t": ts}
        if created:
            e["created"] = True
        if narr:
            e["narr"] = True
        if ts and (not e["t"] or ts > e["t"]):
            e["t"] = ts


ART_TOOL_RE = re.compile(r"^mcp__[\w-]*artifacts__(publish_version|publish_files|edit_version|create_from_type)$")


def artifact_entries(content, ts):
    """The artifacts one successful publish tool_result names, newest first (the same shape
    the detail parse keeps). Wraps collect_artifacts in a fresh accumulator for a caller that
    has no per-session dict to merge into (the usage rollup's line emitter)."""
    acc = {}
    collect_artifacts(acc, content, ts)
    return artifacts_sorted(acc)


def _art_put(acc, e):
    """Merge one artifact {slug,title,url,at} into acc (slug -> entry). The latest `at` wins
    (ties go to the newer call); a later entry never blanks an earlier title or url."""
    slug = e.get("slug")
    if not slug or not isinstance(slug, str):
        return
    cur = acc.get(slug)
    if cur is None:
        acc[slug] = {"slug": slug, "title": e.get("title") or "", "url": e.get("url") or "", "at": e.get("at") or ""}
        return
    if (e.get("at") or "") >= (cur.get("at") or ""):
        cur["at"] = e.get("at") or cur["at"]
        cur["title"] = e.get("title") or cur["title"]
        cur["url"] = e.get("url") or cur["url"]


def collect_artifacts(acc, content, ts):
    """Harvest published artifacts from an artifacts-MCP tool_result `content` (str or list of
    text blocks whose text is JSON carrying slug/title/url). Entries without a claude.ai url
    are dropped by artifacts_sorted."""
    blocks = content if isinstance(content, list) else [content]
    for b in blocks:
        txt = b.get("text") if isinstance(b, dict) else b
        if not isinstance(txt, str) or "slug" not in txt:
            continue
        try:
            o = json.loads(txt)
        except ValueError:
            continue
        if isinstance(o, dict) and isinstance(o.get("slug"), str) and str(o.get("url") or "").startswith("https://claude.ai/"):
            _art_put(acc, {"slug": o["slug"], "title": " ".join(o["title"].split())[:200] if isinstance(o.get("title"), str) else "",
                           "url": o["url"], "at": ts or (o["updated_at"] if isinstance(o.get("updated_at"), str) else "")})


def artifacts_sorted(acc):
    return sorted((dict(e) for e in acc.values() if e.get("url")), key=lambda e: e.get("at") or "", reverse=True)


def note_pr_states(states, text):
    """Scan `text` for number-bearing merge/close signals and record num -> state in `states`.
    Merged wins over closed (a merged PR is also closed, but 'merged' is the meaningful state)."""
    if not text:
        return
    for a, b in PR_MERGED_RE.findall(text):
        n = a or b
        if n:
            states[n] = "merged"
    for n in PR_CLOSED_RE.findall(text):
        if n and states.get(n) != "merged":
            states[n] = "closed"


def pr_worked(e, cwd):
    """True if the session generated the PR, or narrated about it AND it lives in the session's
    own repo. Excludes cross-repo status-report mentions and prompt-only references."""
    if e["created"]:
        return True
    if not e.get("narr") or not cwd:
        return False
    name = (e["repo"] or "").rsplit("/", 1)[-1]
    return bool(name) and any(s == name or s.startswith(name + "-") for s in cwd.split("/"))


def _local_path(value, cwd=None):
    """The filesystem path a `files`-shape entry's `path` refers to, or None if it isn't
    one we can confidently judge. `http(s)://` is never local -- kept unconditionally by
    the caller, no existence check, no network request. A `file://` URI is resolved to
    the plain path it names. A leading `~` is expanded (os.path.expanduser) -- that one
    is unambiguous regardless of cwd. A RELATIVE path (Claude stores the model's raw
    `file_path` with no cwd anchoring -- providers/claude.py's Write/Edit handlers --
    unlike Auggie, which anchors via `_abs()` before this ever runs) is joined onto
    `cwd` when the caller has one (registry.parse_any() passes the session's own
    `meta.cwd`, which is strictly better than guessing); with no `cwd` available, an
    unanchored relative path cannot be judged one way or the other -- returning None
    here makes the caller treat it exactly like an http(s) link: kept, alive
    unconditionally, no existence check. Hiding a real link is worse than showing a
    stale one, so we never guess a relative path against the SERVER PROCESS's cwd."""
    if value.startswith(("http://", "https://")):
        return None
    if value.startswith("file://"):
        return unquote(urlparse(value).path) or None
    if value.startswith("~"):
        return os.path.expanduser(value)
    if not os.path.isabs(value):
        return os.path.join(cwd, value) if cwd else None
    return value


def display_path(path, cwd=None, home=None, root=None):
    """Anchor relative paths at cwd, then display relative to the stable root."""
    local = _local_path(path, cwd)
    if local is None or not os.path.isabs(local):
        name = path.split("?", 1)[0].split("#", 1)[0] if path.startswith(("http://", "https://")) else path
        return {"rel": path, "dir": None, "absolute": None,
                "ext": os.path.splitext(os.path.basename(name))[1][1:].lower()}
    local = os.path.normpath(local)
    absolute = local
    root = root or cwd
    root = os.path.normpath(root) if root and os.path.isabs(root) else None
    home = os.path.normpath(home if home is not None else os.path.expanduser("~"))
    if root and root != os.sep and (local == root or local.startswith(root.rstrip(os.sep) + os.sep)):
        rel = os.path.relpath(local, root)
    elif os.path.isabs(home) and (local == home or local.startswith(home.rstrip(os.sep) + os.sep)):
        rel = "~" + (local if home == os.sep else local[len(home):])
    else:
        rel = local
    return {"rel": rel, "dir": os.path.dirname(rel),
            "ext": os.path.splitext(os.path.basename(rel))[1][1:].lower(),
            "absolute": absolute}


def annotate_liveness(files, cwd=None, root=None):
    """Annotate one detail dict's `files` list ({path, ops, created, last, agent, ...})
    -- the same shape every provider (Claude, Auggie, the Augment ext bridge) builds --
    with a boolean `alive` marker and display fields, and de-dupe by the path's normalized form. Does NOT
    drop anything: a dead entry stays in the list with `alive: False` so the Files
    panel and `counts.created`/`counts.edited` keep reporting the session's true,
    complete history (a file created then later cleaned up is still a file the session
    created). `alive` is the one new fact layered on top, for a consumer that wants to
    hide/mute dead rows -- currently ext_cr_detail.js's deriveLinks(), which skips
    `alive === false` entries so the Links panel stops surfacing ephemeral subagent-
    transcript paths and deleted project files as if they were live.

    `cwd`, when given, is the session's own working directory (registry.parse_any()
    passes `d["meta"]["cwd"]`) -- used only to anchor a RELATIVE `path` before judging
    it (see _local_path). Without it, a relative path is left unjudged (treated as
    alive/unknown) rather than resolved against this SERVER PROCESS's cwd, which would
    be silently wrong in both directions.

    A `path` that isn't even a string (a malformed model-authored `file_path` -- a
    list, dict, or number -- reaching here through providers/claude.py's truthiness-
    only guard) is never local-or-remote-judged: it is passed through untouched and
    marked alive, the same treatment as an unresolvable link, rather than raising.

    Called from registry.parse_any(), NOT from inside each provider's own parse(): that
    is the one shared seam every provider's detail dict already passes through on its
    way out (continued_as/continued_from, term_attached, pinned, ... all get bolted on
    right there), and it's the one place BOTH the classic dashboard and the control
    room actually receive their data from (both poll the same /api/session route) --
    so annotating here reaches every provider and every view with no per-provider
    duplicate and no client change beyond deriveLinks() reading the new key. It
    deliberately does NOT run inside providers/claude.py's parse_session or
    providers/auggie.py's parse_auggie: their unit tests build synthetic transcripts
    that reference file paths which were never actually written to disk, and asserting
    on the raw shape there is the correct contract for what those tests are checking
    (did the transcript's Write/Edit calls get recorded at all) -- liveness is a
    presentation-layer concern layered on top in parse_any(), not a fact those parsers
    themselves should have an opinion on.

    Read-only and LOCAL-ONLY: os.path.exists on a path already known to live on this
    machine. Never a network call, and must never become one -- an http(s)/file(s) URL
    (a PR link, a link cited in narration) is never even considered a local path (see
    _local_path) and is marked alive unconditionally, no existence check, no socket.

    Performance: one os.path.exists per UNIQUE path, not per entry -- a session can
    carry on the order of 100 file entries with plenty of repeats across main-session
    and background-agent activity, and this runs on every ~2s detail poll. Also
    de-dupes by the path's normalized form: two entries that resolve to the same
    filesystem path collapse into one row (e.g. `./x` and `x`, or -- when `cwd` is
    given -- a `cwd`-relative path and its absolute equivalent), merging ops/last/
    created/agent onto the surviving entry -- most-recent `last` wins, sticky created/
    agent flags, same "sticky flag, latest timestamp" precedent as collect_prs()
    above. `alive` itself never needs merging: every duplicate of the same normalized
    path shares the same local-path answer by construction. A relative path with no
    `cwd` to anchor it is deduped only by its own literal (unresolved) text, same as
    an http(s) link -- it is never assumed to match some absolute path by guesswork.
    """
    exists_cache = {}
    merged = {}
    order = []
    for f in files:
        p = f.get("path")
        if not p:
            continue
        if not isinstance(p, str):
            # Not a string at all -- can't be local- or remote-judged. Pass through
            # untouched and call it alive rather than raising (see _local_path's
            # docstring on non-string `file_path` values). repr() gives a hashable,
            # deterministic dedupe key even when `p` itself (a list/dict) isn't hashable.
            alive = True
            key = ("_nonstr", repr(p))
        else:
            local = _local_path(p, cwd)
            if local is not None:
                alive = exists_cache.get(local)
                if alive is None:
                    alive = os.path.exists(local)
                    exists_cache[local] = alive
                key = os.path.normpath(local)
            else:
                alive = True  # not a local path (http/https/etc.), or an unanchored
                               # relative path we can't judge -- kept unconditionally,
                               # never probed; deduped by literal value
                key = p
        cur = merged.get(key)
        if cur is None:
            entry = dict(f)
            entry["alive"] = alive
            merged[key] = entry
            order.append(key)
        else:
            cur["ops"] = cur.get("ops", 0) + f.get("ops", 0)
            if f.get("last") and (not cur.get("last") or f["last"] > cur["last"]):
                cur["last"] = f["last"]
            if f.get("created"):
                cur["created"] = True
            if f.get("agent"):
                cur["agent"] = True
    for entry in merged.values():
        if isinstance(entry.get("path"), str):
            entry.update(display_path(entry["path"], cwd, root=root))
    return [merged[k] for k in order]


def prs_sorted(acc, states=None):
    """Created PRs first, then most-recently-seen — the shared shape's `prs` list. Overlays merged/
    closed state from `states` (num -> state) captured this session. ponytail: matched by num alone;
    two repos sharing a PR number in one session would collide — add repo to the key if that bites."""
    if states:
        for e in acc.values():
            st = states.get(e.get("num"))
            if st:
                e["state"] = st
    return sorted(acc.values(), key=lambda p: (p["created"], p["t"] or ""), reverse=True)


def pr_summary(prs, states=None):
    """(num, url, repo, state) for the session-LIST dict's one representative CREATED pull
    request — reuses prs_sorted's created-first/most-recent ordering and state overlay (the
    same primitives the detail path's `prs` panel is built from) rather than re-deriving
    either. Only entries with created=True count: a PR the session merely referenced or
    narrated about (pr_worked's broader detail-only semantics) must not light up a board
    tile. Returns (None, None, None, "") when the session created no PR, so the list dict's
    fields come back falsy rather than a stale or spurious entry. The one place this gets
    computed — same precedent as todo_summary below (total/done/current derived once, shared
    by every provider's list function)."""
    top = next((p for p in prs_sorted(prs, states) if p["created"]), None)
    if not top:
        return None, None, None, ""
    return top.get("num") or None, top.get("url") or None, top.get("repo") or None, top.get("state") or ""


def context_window(current, limit):
    """The shared `context` shape every provider emits: `current` is the context the
    model is CARRYING RIGHT NOW — input + cache-read + cache-creation tokens off the
    LATEST turn's usage block, the "am I about to run out" number. This is deliberately
    NOT the same as the session-cumulative `tokens` dict (which sums every turn's usage
    across the whole session and only grows). `limit` is the model/session's context-
    window size IF the provider's own logs state one — never guessed. `pct` is derived
    only when both are known; a provider whose transcript carries no limit (Claude's
    JSONL usage blocks don't) reports `limit`/`pct` as None rather than a fabricated
    denominator. Callers must treat None as "unknown", not zero.
    """
    pct = None
    if isinstance(current, (int, float)) and isinstance(limit, (int, float)) and limit > 0:
        pct = round(current * 100.0 / limit, 1)
    return {"current": current, "limit": limit, "pct": pct}


def push_when(has_drain, mtime, now):
    """When a ▶ pushed note will actually reach this session — the server owns this policy,
    the client only renders it. One helper, both providers.

    "turn" — the session is live, so its next turn-end hook delivers within seconds.
    "wake" — it's idle: no turn is in flight to end, so the note waits for the next prompt
             or resume. Real, but not imminent — the UI must not promise "this turn".
    "none" — the tool has no drain hook at all; the note queues but you deliver it by hand.
    """
    if not has_drain:
        return "none"
    return "turn" if (now - mtime) < config.LIVE_WINDOW else "wake"


def cmd_kind(c):
    if re.search(r"git\s+commit", c):
        return "commit"
    if TEST_RE.search(c):
        return "test"
    if re.search(r"\b(pip install|npm i\b|npm install|yarn add|pnpm add|poetry add|"
                 r"uv add|uv pip|brew install|apt-get|cargo add)\b", c):
        return "install"
    if re.search(r"\b(make|docker|build|compile|tsc|webpack|vite build)\b", c):
        return "build"
    if re.match(r"\s*git\b", c):
        return "git"
    return "cmd"


def todo_summary(todos):
    """(total, done, current-label-or-None, current-index-or-None) from a list of
    normalized todo dicts ({"content"/"activeForm"/"status"} — the shape both
    providers already emit: Claude's store.load_tasks() and Auggie's task-tree
    resolver). The one place this gets computed, so the session-list dict's
    todo_total/todo_done/todo_current/todo_current_index (registry.py's shared
    seam) aren't derived twice, once per provider. current_index is the same
    todo's 0-based position in `todos` that current was picked from (the FIRST
    in_progress one) — kept in lockstep so a tick-highlighter can point at the
    exact row the label came from."""
    total = len(todos)
    done = sum(1 for t in todos if t.get("status") == "completed")
    current_index = next((i for i, t in enumerate(todos) if t.get("status") == "in_progress"), None)
    cur = todos[current_index] if current_index is not None else None
    current = (cur.get("activeForm") or cur.get("content") or None) if cur else None
    return total, done, current, current_index


def now_phrase(s, maxc=60):
    """A short board-tile "now" phrase: one line, truncated with an ellipsis rather than
    wrapped. Shared by every provider's session-list `now_line` field (providers/claude.py,
    auggie.py, augment_ext.py) so the truncation rule lives in exactly one place, not
    forked per provider. `s` is already a short, pre-selected signal (an in-progress todo's
    label, or a tail-read narration snippet) -- this only bounds its on-screen length."""
    s = _first_line(s or "", 400)
    if len(s) > maxc:
        cut = s[:maxc].rsplit(" ", 1)[0].rstrip(" ,.;:-")
        s = (cut or s[:maxc]) + "…"
    return s


PENDING_CMD_MAX = 65536
PENDING_UNSURE = " Bob can't tell which of these is waiting. Some may already be running."


class _PermissionDecision(dict):
    # This sidecar is consumed only by the remote projection. JSON serializes
    # the public mapping, not the legacy inventory stored on the object.
    __slots__ = ("remote",)


def _permission_text(call, n, pending=None):
    if not call:
        q = "Claude Code is waiting on a permission prompt. The tool and reason are shown only in the session's own terminal."
        if n > 1:
            q += " %d calls are pending." % n
        if n and pending is not None:
            q += PENDING_UNSURE
        return q
    q = "Allow **%s**" % call.get("tool", "")
    if pending is None and call.get("cmd"):
        q += ": `%s`" % call["cmd"]
    elif pending and call.get("tool") == "Bash" and pending[0]["cmd"]:
        lines = pending[0]["lines"]
        q += " to run this %d-line script?" % lines if lines > 1 else " to run this command?"
    elif call.get("file"):
        q += " `%s`" % call["file"]
    if call.get("desc"):
        q += "\n\n" + call["desc"]
    if call.get("agent"):
        q += "\n\n_in subagent: %s_" % call["agent"]
    return q


def permission_decision(t, call=None, n=0, calls=(), legacy=None):
    """Transient open decision; the terminal alone knows the prompt's reason."""
    pending = []
    more = 0
    for item in calls or ((call,) if call else ()):
        if item.get("tool") != "Bash":
            continue
        if len(pending) == 8:
            more += 1
            continue
        cmd = item.get("cmd", "")
        pending.append({"id": item.get("id", ""), "cmd": cmd[:PENDING_CMD_MAX],
                        "len": item.get("cmd_len", len(cmd)),
                        "lines": item.get("cmd_lines", len(cmd.splitlines())),
                        "desc": item.get("desc", "")[:200], "agent": item.get("agent") or ""})
    dec = _PermissionDecision(kind="permission", open=True, t=t, answer="",
                              tool=call.get("tool", "") if call else "", agent=call.get("agent", "") if call else "",
                              questions=[{"q": _permission_text(call, n, pending), "header": "Permission", "options": []}],
                              pending_commands=pending, pending_more=more)
    old, count = legacy if legacy is not None else (None, 0)
    q = _permission_text(old, count)
    if call and call.get("tool") == "Bash" and len(pending) == 1 and pending[0]["cmd"]:
        script = md_fence(pending[0]["cmd"])
        if pending[0]["len"] > len(pending[0]["cmd"]):
            script += "\n\nScript cut at %d characters." % len(pending[0]["cmd"])
        if old and (old["tool"], old["id"]) == ("Bash", call.get("id")) and old.get("cmd"):
            prefix = "Allow **Bash**: `%s`" % old["cmd"]
            q = "Allow **Bash**:\n\n" + script + q[len(prefix):]
        elif not old and count == 0:
            q += "\n\n" + script
    dec.remote = (old.get("tool", "") if old else "", old.get("agent", "") if old else "", q)
    return dec


def md_fence(text):
    fence = "`" * max(3, 1 + max((len(run.group()) for run in re.finditer(r"`+", text)), default=0))
    return fence + "\n" + text + "\n" + fence


def permission_question_remote(dec):
    """Read the compatibility question computed by the permission producer."""
    return getattr(dec, "remote", ("", "", _permission_text(None, 0)))[2]


THINKING_REF_RE = re.compile(r"[^:/]*:[0-9]{1,20}:[0-9]{1,3}")


def text_has(text, terms):
    """Session search's case-insensitive AND over already normalized terms."""
    lowered = text.lower()
    return all(term in lowered for term in terms)


def todo_times_approximate(provider_type):
    """Whether this provider's todo start/end times are approximate (name-matched or unavailable)
    rather than exact. Always a bool on the detail dict, even with no todos at all, so the UI
    never has to special-case a provider.
    - "claude": False (exact ID join from task-store file stem == TaskUpdate's taskId)
    - "auggie": True (name-matched against chatHistory task ids from add_tasks/update_tasks echoes)
    - "augment": True (no timing source available; chat transcript in LevelDB unreadable stdlib-only)
    This is the ONE definition point shared by all providers; it lives here so the semantics
    stay consistent if the rule ever changes."""
    return provider_type != "claude"


def unified(old, new, cap=20000):
    """Unified diff between two strings, each capped to keep payloads sane.
    Shared by every provider that reconstructs an edit from the tool input it
    logged (Claude: Write/Edit/MultiEdit; Auggie: save-file/str-replace-editor)."""
    old, new = (old or "")[:cap], (new or "")[:cap]
    return "\n".join(difflib.unified_diff(
        old.splitlines(), new.splitlines(), "before", "after", lineterm=""))


# --- model ids -----------------------------------------------------------------------
# A Claude assistant message's `model` field takes several real shapes: the new form
# "claude-<family>-<version...>" (claude-opus-5-5), the legacy form
# "claude-<version...>-<family>-<date>" (claude-3-5-sonnet-20241022), a bare alias
# ("sonnet"/"opus"/"haiku"), a "[1m]"-tagged context-window variant (claude-opus-5[1m]),
# and the "<synthetic>" sentinel a client-side API error (rate limit, etc.) stamps on its
# own assistant message in place of a real model id. These three helpers are the one
# place that vocabulary is parsed, shared by providers/claude.py (list-tail scan,
# background-agent scan, detail parser) and registry.py (newest-per-family nudge).

_MODEL_FAMILIES = ("opus", "sonnet", "haiku", "fable")
_MODEL_BRACKET_RE = re.compile(r"\[[^\]]*\]$")   # trailing context-window tag, e.g. "[1m]"
_MODEL_DATE_RE = re.compile(r"-\d{8}$")          # trailing snapshot date, e.g. "-20241022"


def real_model(mv):
    """`mv` if it's a genuine model id (non-empty string, not the "<synthetic>" sentinel
    a client-side API error stamps on an assistant message), else "" -- the one check
    behind "latest real model wins, synthetic never overwrites" everywhere a transcript's
    `message.model` is read."""
    return mv if isinstance(mv, str) and mv and mv != "<synthetic>" else ""


def model_version(mid):
    """(family, version-tuple) parsed out of a raw Claude model id, or None when it
    isn't a real versioned model (a bare alias like "opus", "<synthetic>", or ""). Strips
    a trailing `[...]` context-window tag and a trailing 8-digit snapshot date first, then
    matches either "claude-<family>-<nums...>" (claude-opus-5-5) or the legacy
    "claude-<nums...>-<family>" (claude-3-5-sonnet-20241022). Version tuples compare
    element-wise like a plain tuple, so (5,) < (5,5) -- a shorter version is "older" than
    the same prefix with a point release appended."""
    if not isinstance(mid, str) or not mid:
        return None
    s = _MODEL_DATE_RE.sub("", _MODEL_BRACKET_RE.sub("", mid))
    parts = s.split("-")
    if len(parts) < 3 or parts[0] != "claude":
        return None
    parts = parts[1:]
    if parts[0] in _MODEL_FAMILIES:
        family, nums = parts[0], parts[1:]
    elif parts[-1] in _MODEL_FAMILIES:
        family, nums = parts[-1], parts[:-1]
    else:
        return None
    if not nums or not all(n.isdigit() for n in nums):
        return None
    return family, tuple(int(n) for n in nums)


def claude_version(mid):
    """`model_version` for a Claude id of any spelling: strips a `:variant` suffix, normalises the
    OpenRouter dot form `anthropic/claude-<fam>-<a>.<b>` (and the dashless `-<a>`) to the canonical
    `claude-<fam>-<a>-<b>`, then defers to `model_version`. A `~anthropic/claude-<fam>-latest` alias
    carries no concrete version and is None by contract. Families that model_version knows are
    unchanged; a non-Anthropic id falls through to None."""
    if not isinstance(mid, str) or not mid:
        return None
    s = mid.split(":", 1)[0].strip()
    if s.startswith("~"):
        return None                          # an alias target: no version to compare
    m = re.match(r"^anthropic/claude-([a-z]+)-(\d+)(?:\.(\d+))?$", s)
    if m:
        fam, a, b = m.group(1), m.group(2), m.group(3)
        s = "claude-%s-%s-%s" % (fam, a, b) if b else "claude-%s-%s" % (fam, a)
    return model_version(s)


# The fixed diagnostic classes a model-health pipeline distinguishes. `api_error_class` is the
# single classifier both the usage rollup (P1) and the wrapper-Test job share; callers read `msg`
# only to split the 400/404 sub-cases and must never store, log or return it.
API_ERROR_CLASSES = ("no_healthy", "not_aliased", "not_found", "guardrail", "conn_refused",
                     "key_rejected", "permission", "rate_limited", "other")


def api_error_class(status, etype, msg):
    """Classify one API failure into a fixed `API_ERROR_CLASSES` bucket.

    `status` is the HTTP status (int, numeric string, or None when the request never got a
    response). `etype` is the error kind and is reserved for future use, not consulted here.
    `msg` is the sanitised message, read transiently and never kept. Mapping: 400 "no healthy
    deployments" -> no_healthy, 400 "invalid model" -> not_aliased, 404 "guardrail"/"no
    endpoints" -> guardrail, other 404 -> not_found, 401 -> key_rejected, 403 -> permission,
    429 -> rate_limited, status None -> conn_refused, anything else -> other.
    """
    if isinstance(status, bool):
        code = None
    elif isinstance(status, int):
        code = status
    elif isinstance(status, str) and status.strip().isdigit():
        code = int(status.strip())
    else:
        code = None
    if code is None:
        return "conn_refused"
    if code == 401:
        return "key_rejected"
    if code == 403:
        return "permission"
    if code == 429:
        return "rate_limited"
    low = (msg or "").lower()
    if code == 400:
        if "no healthy deployments" in low:
            return "no_healthy"
        if "invalid model" in low:
            return "not_aliased"
        return "other"
    if code == 404:
        if "guardrail" in low or "no endpoints" in low:
            return "guardrail"
        return "not_found"
    return "other"


def model_label(mid):
    """Human-friendly label for a model id: "Opus 5.5", "Haiku 4.5", "Opus 5 (1M)" for a
    `[1m]` context-window tag, a bare alias title-cased ("opus" -> "Opus"), the id
    unchanged for anything else non-empty and unrecognized, and "" for "" / "<synthetic>"."""
    rm = real_model(mid)
    if not rm:
        return ""
    if "/" in rm:  # OpenRouter "vendor/model[:suffix]" id
        return rm.rsplit("/", 1)[1].split(":", 1)[0] + " (OpenRouter)"
    tag = ""
    m = _MODEL_BRACKET_RE.search(rm)
    if m:
        if m.group(0)[1:-1].strip().lower() == "1m":
            tag = " (1M)"
        rm = _MODEL_BRACKET_RE.sub("", rm)
    ctx = _COST_CTX_TAG_RE.search(rm)            # Auggie "-500k" context tag -> " (500k)"
    if ctx and model_version(rm[:ctx.start()]) is not None:
        tag, rm = " (%s)" % ctx.group(0)[1:], rm[:ctx.start()]
    if rm.lower() in _MODEL_FAMILIES:
        return rm[:1].upper() + rm[1:].lower() + tag
    mv = model_version(rm)
    if mv is None:
        return mid
    family, version = mv
    return "%s %s%s" % (family[:1].upper() + family[1:], ".".join(str(n) for n in version), tag)


# --- cost: one price table + one pricing function, shared by every provider -------------------
# $/MTok: (input, write_5m, write_1h, cache_read, output). Source: platform.claude.com/docs/en/
# about-claude/pricing, fetched 2026-11-13 -- standard tier, global geo. Cache-read is NOT a fixed
# 0.1x (Opus/Sonnet 5.5 0.05x, Fable 5.1 0.025x), so every column is explicit.
PRICE_TABLE = {
    ("opus", (5, 5)): (4, 5, 8, 0.20, 20),
    ("opus", (5,)): (5, 6.25, 10, 0.50, 25),
    ("opus", (4, 8)): (5, 6.25, 10, 0.50, 25), ("opus", (4, 7)): (5, 6.25, 10, 0.50, 25),
    ("opus", (4, 6)): (5, 6.25, 10, 0.50, 25), ("opus", (4, 5)): (5, 6.25, 10, 0.50, 25),
    ("sonnet", (5, 5)): (2, 2.50, 4, 0.10, 10), ("sonnet", (5,)): (2, 2.50, 4, 0.20, 10),
    ("sonnet", (4, 6)): (3, 3.75, 6, 0.30, 15), ("sonnet", (4, 5)): (3, 3.75, 6, 0.30, 15),
    ("haiku", (5, 5)): (0.10, 0.125, 0.20, 0.01, 0.50),
    ("haiku", (4, 5)): (1, 1.25, 2, 0.10, 5),
    ("fable", (5, 1)): (10, 12.50, 20, 0.25, 50),
}
PRICE_HAIKU55_LONG = (0.50, 0.625, 1, 0.05, 2.50)   # a request whose prompt (in+reads+writes) > 100,000
PRICE_BASIS = "API list price, USD, standard tier \u2014 not your plan's bill"
_COST_CTX_TAG_RE = re.compile(r"-\d+k$")           # Auggie context-size suffix, e.g. "-500k"


def _price_for(model):
    """The PRICE_TABLE row for a raw model id, or None (unknown / OpenRouter / bare alias).
    Retries once with a trailing "-500k"-style context tag stripped (Auggie's model_id)."""
    mv = model_version(model)
    if mv is None and isinstance(model, str):
        mv = model_version(_COST_CTX_TAG_RE.sub("", model))
    return PRICE_TABLE.get(mv) if mv else None


def cost_usage(u):
    """(in, w5m, w1h, read, out) ints off one usage block; the 5m/1h breakdown wins when
    non-zero, else the top-level cache_creation figure is charged as 5m (OpenRouter rows)."""
    def n(v):
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0
    cc = u.get("cache_creation")
    w5 = n(cc.get("ephemeral_5m_input_tokens")) if isinstance(cc, dict) else 0
    w1 = n(cc.get("ephemeral_1h_input_tokens")) if isinstance(cc, dict) else 0
    if w5 + w1 == 0:
        w5 = n(u.get("cache_creation_input_tokens"))
    return n(u.get("input_tokens")), w5, w1, n(u.get("cache_read_input_tokens")), n(u.get("output_tokens"))


def cost_add(acc, model, u, speed=None):
    """Fold ONE request into acc = {model_id: [in, w5m, w1h, read, out, usd|None, n_long]}.
    Haiku 5.5 is priced per request by its prompt size, so the $ is accumulated here per
    request, not derived from the totals later. An unknown model or a speed not in
    (None, "standard") -> usd None (unpriced, never $0); fast rows get their own "<id> (fast)" key."""
    if not real_model(model) or not isinstance(u, dict):
        return
    i, w5, w1, rd, o = cost_usage(u)
    fast = speed not in (None, "standard")
    p = None if fast else _price_for(model)
    key = model + " (fast)" if fast else model
    e = acc.get(key)
    if e is None:
        e = acc[key] = [0, 0, 0, 0, 0, 0.0, 0]
    for k, v in enumerate((i, w5, w1, rd, o)):
        e[k] += v
    if p is None:
        e[5] = None
        return
    long_ = model_version(_COST_CTX_TAG_RE.sub("", model)) == ("haiku", (5, 5)) and i + w5 + w1 + rd > 100000
    if long_:
        p = PRICE_HAIKU55_LONG
        e[6] += 1
    if e[5] is not None:
        e[5] += (i * p[0] + w5 * p[1] + w1 * p[2] + rd * p[3] + o * p[4]) / 1e6


def _cost_merge(dst, src):
    """Sum acc `src` into acc `dst` element-wise; usd stays None once either side is None."""
    for m, e in (src or {}).items():
        d = dst.get(m)
        if d is None:
            dst[m] = list(e)
            continue
        for k in (0, 1, 2, 3, 4, 6):
            d[k] += e[k]
        d[5] = None if d[5] is None or e[5] is None else d[5] + e[5]


def _acc_usd(acc):
    """Sum of the priced usd in an acc, None when nothing in it is priced."""
    v = [e[5] for e in (acc or {}).values() if e[5] is not None]
    return sum(v) if v else None


def cost_summary(main_acc, agent_acc, agent_costs, note=None, reported=None, recorded=None):
    """The detail dict's `cost`. Savings = read_tokens*(input-read) per model; write_premium =
    w5m*(w5m_price-input) + w1h*(w1h_price-input); net = gross - premium (all list price).
    `agent_costs` = [(aid, label, usd|None)]. `reported` = Claude's last cost-state
    {"usd","unknown"} or None. `recorded` = (main_usd, agents_usd) a provider BILLED (Auggie):
    it overrides main/agents/total and switches `basis`; savings stay list-price."""
    r4 = lambda v: None if v is None else round(v, 4)
    models, unpriced, gross, prem, reads = [], {}, 0.0, 0.0, 0
    for who, acc in (("main", main_acc or {}), ("agents", agent_acc or {})):
        for m, e in acc.items():
            models.append({"model": m, "label": model_label(m) or m, "who": who, "usd": r4(e[5]),
                           "in": e[0], "w5m": e[1], "w1h": e[2], "read": e[3], "out": e[4], "long": e[6]})
            if e[5] is None:
                u_ = unpriced.setdefault(m, 0)
                unpriced[m] = u_ + e[0] + e[1] + e[2] + e[3] + e[4]
            p = _price_for(m)
            if p:
                reads += e[3]
                gross += e[3] * (p[0] - p[3]) / 1e6
                prem += (e[1] * (p[1] - p[0]) + e[2] * (p[2] - p[0])) / 1e6
    models.sort(key=lambda r: (r["usd"] is None, -(r["usd"] or 0)))
    main_usd, agents_usd = _acc_usd(main_acc), _acc_usd(agent_acc)
    basis = PRICE_BASIS
    if recorded is not None:
        main_usd, agents_usd, basis = recorded[0], recorded[1], "Billed by Augment, USD"
    parts = [v for v in (main_usd, agents_usd) if v is not None]
    ag = sorted(agent_costs or [], key=lambda t: (t[2] is None, -(t[2] or 0)))[:10]
    rep = reported or {}
    return {"basis": basis, "total_usd": r4(sum(parts)) if parts else None,
            "main_usd": r4(main_usd), "agents_usd": r4(agents_usd),
            "reported_usd": r4(rep.get("usd")) if rep.get("usd") is not None else None,
            "reported_unknown": bool(rep.get("unknown")),
            "cache": {"read_tokens": reads, "saved_gross_usd": r4(gross), "write_premium_usd": r4(prem),
                      "saved_net_usd": r4(gross - prem)},
            "models": models,
            "agents": [{"aid": a, "label": l, "usd": r4(u)} for a, l, u in ag],
            "unpriced": [{"model": m, "tokens": t} for m, t in unpriced.items()],
            "note": note}


# A single line fold is shared by complete and incremental transcript readers.
Fold = collections.namedtuple('Fold', 'init step finish')


def complete_lines(fh, start, end, chunk=4 << 20):
    """Yield complete byte lines and end offsets; return the final fragment."""
    fh.seek(start)
    buf = bytearray()
    base = position = start
    while position < end:
        data = fh.read(min(chunk, end - position))
        if not data:
            break
        position += len(data)
        buf.extend(data)
        consumed = 0
        while True:
            newline = buf.find(b'\n', consumed)
            if newline < 0:
                break
            yield bytes(buf[consumed:newline]), base + newline + 1
            consumed = newline + 1
        if consumed:
            del buf[:consumed]
            base += consumed
    return bytes(buf)


def fold_full(path, fold):
    """Run a fresh fold over one pre-read snapshot, including the final fragment."""
    state = fold.init()
    line_no = 0
    with open(path, 'rb') as fh:
        lines = complete_lines(fh, 0, os.fstat(fh.fileno()).st_size)
        while True:
            try:
                raw, _offset = next(lines)
            except StopIteration as end:
                fragment = end.value
                break
            line_no += 1
            fold.step(state, raw, line_no)
        if fragment:
            fold.step(state, fragment, line_no + 1)
    return fold.finish(state)


# Incremental folds keep running state and the finished result as separate immutable blobs.
_FOLD_CACHE = {}
_FOLD_LOCK = threading.Lock()
_FOLD_CACHE_BYTES = 0
_FOLD_WARNED = set()
_FOLD_DISABLED = set()
_FOLD_LOGGED = set()
_FOLD_SAMPLED = set()
_FOLD_VERIFY_COUNT = 0
_FOLD_VERIFY_INFLIGHT = False
_FOLD_LAST = threading.local()
FOLD_CACHE_MAX_BYTES = 48 * 1024 * 1024
FOLD_ENTRY_MAX_BYTES = 8 * 1024 * 1024
FOLD_STATS = {'hit': 0, 'inc': 0, 'full': 0, 'verify': 0, 'mismatch': 0}


def fold_last_event():
    """The latest fold outcome in this request thread, for opt-in profiling."""
    return getattr(_FOLD_LAST, 'event', None)


_FOLD_LOG_KEYS = frozenset(('agents', 'arts', 'asks', 'cmds', 'commits', 'cost_state', 'cost_tok',
                            'ctx_current', 'fail_cmd', 'files', 'hb_calls', 'hb_desc', 'hb_iv', 'hb_turns',
                            'meta', 'mcp_seen', 'n_search', 'narrative', 'parse_error', 'report_seen',
                            'pr_states', 'prs', 'reads', 'requests', 't_first', 't_last', 'task_defs',
                            'task_order', 'task_status', 'task_times', 'tests', 'text_last', 'todos',
                            'tok_in', 'tok_out'))


def _fold_disable(kind, keys=None, reason=None):
    """Disable one fold kind; logs carry only fixed field names or exception class."""
    global _FOLD_CACHE_BYTES
    with _FOLD_LOCK:
        _FOLD_DISABLED.add(kind)
        FOLD_STATS['mismatch'] += 1
        for key in [key for key in _FOLD_CACHE if key[0] == kind]:
            _FOLD_CACHE_BYTES -= _FOLD_CACHE.pop(key)['bytes']
        log = kind not in _FOLD_LOGGED
        _FOLD_LOGGED.add(kind)
    if log:
        detail = ('reason=' + reason) if reason else ('keys=' + ','.join(keys or ['<other>']))
        print('fold mismatch kind=%s %s' % (kind, detail), file=sys.stderr)


def _fold_full_at(path, fold, end, identity):
    """Fold the same bounded snapshot; return None if it no longer exists."""
    with open(path, 'rb') as fh:
        st = os.fstat(fh.fileno())
        if (st.st_dev, st.st_ino) != identity or st.st_size < end:
            return None
        state = fold.init()
        number = 0
        lines = complete_lines(fh, 0, end)
        while True:
            try:
                raw, _offset = next(lines)
            except StopIteration as stop:
                fragment = stop.value
                break
            number += 1
            fold.step(state, raw, number)
        if fragment:
            fold.step(state, fragment, number + 1)
        return fold.finish(state)


def _fold_verify(kind, path, fold, end, identity, result):
    try:
        full = _fold_full_at(path, fold, end, identity)
    except Exception:
        return None
    if full is None:
        return None
    with _FOLD_LOCK:
        FOLD_STATS['verify'] += 1
    if full != result:
        if isinstance(full, dict) and isinstance(result, dict):
            changed = {k for k in set(full) | set(result) if full.get(k) != result.get(k)}
            safe = sorted(k for k in changed if isinstance(k, str) and k in _FOLD_LOG_KEYS)
            if len(safe) != len(changed):
                safe.append('<other>')
        else:
            safe = ['<other>']
        _fold_disable(kind, keys=safe)
    return full


def _fold_sample(kind, path, fold, end, identity, result_blob):
    global _FOLD_VERIFY_COUNT, _FOLD_VERIFY_INFLIGHT
    key = (kind, path)
    with _FOLD_LOCK:
        if key in _FOLD_SAMPLED or _FOLD_VERIFY_COUNT >= 8 or _FOLD_VERIFY_INFLIGHT:
            return
        _FOLD_SAMPLED.add(key)
        _FOLD_VERIFY_COUNT += 1
        _FOLD_VERIFY_INFLIGHT = True
    def run():
        global _FOLD_VERIFY_INFLIGHT
        try:
            _fold_verify(kind, path, fold, end, identity, pickle.loads(result_blob))
        finally:
            with _FOLD_LOCK:
                _FOLD_VERIFY_INFLIGHT = False
    try:
        threading.Thread(target=run, name='fold-verify', daemon=True).start()
    except Exception:
        with _FOLD_LOCK:
            _FOLD_VERIFY_INFLIGHT = False
        raise


def _fold_crc(fh, committed):
    size = min(256, committed)
    if not size:
        return 0, 0
    fh.seek(0)
    head = fh.read(size)
    fh.seek(committed - size)
    tail = fh.read(size)
    if len(head) != size or len(tail) != size or tail[-1:] != b'\n':
        raise OSError('fold boundary changed')
    return zlib.crc32(head), zlib.crc32(tail)


def _fold_stat(st):
    return (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)


def file_fold(kind, path, fold):
    """Return fresh folded data, advancing only over verified append-only bytes."""
    global _FOLD_CACHE_BYTES
    _FOLD_LAST.event = None
    _FOLD_LAST.in_advance = False
    with _FOLD_LOCK:
        disabled = kind in _FOLD_DISABLED
        if disabled:
            FOLD_STATS['full'] += 1
    if disabled:
        _FOLD_LAST.event = 'full'
        return fold_full(path, fold)
    try:
        return _file_fold(kind, path, fold)
    except Exception as exc:
        # A broken advance disables this kind and falls back without logging data.
        if _FOLD_LAST.in_advance:
            _fold_disable(kind, reason=type(exc).__name__)
        with _FOLD_LOCK:
            old = _FOLD_CACHE.pop((kind, path), None)
            if old is not None:
                _FOLD_CACHE_BYTES -= old['bytes']
            FOLD_STATS['full'] += 1
        _FOLD_LAST.event = 'full'
        return fold_full(path, fold)


def _file_fold(kind, path, fold):
    global _FOLD_CACHE_BYTES
    if not _pass_cache_on():
        with _FOLD_LOCK:
            FOLD_STATS['full'] += 1
        _FOLD_LAST.event = 'full'
        return fold_full(path, fold)
    st = os.stat(path)
    key = (kind, path)
    with _FOLD_LOCK:
        entry = _FOLD_CACHE.get(key)
        if entry is not None and entry['stat'] == _fold_stat(st):
            _FOLD_CACHE[key] = _FOLD_CACHE.pop(key)
            FOLD_STATS['hit'] += 1
            result_blob = entry['result']
        else:
            result_blob = None
    if result_blob is not None:
        _FOLD_LAST.event = 'hit'
        return pickle.loads(result_blob)
    with open(path, 'rb') as fh:
        opened = os.fstat(fh.fileno())
        if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
            with _FOLD_LOCK:
                FOLD_STATS['full'] += 1
            _FOLD_LAST.event = 'full'
            return fold_full(path, fold)
        advance = bool(config.env('FOLD') != '0' and entry
                       and (entry['dev'], entry['ino']) == (st.st_dev, st.st_ino)
                       and st.st_size >= entry['committed'] and st.st_mtime_ns >= entry['mtime'])
        if advance:
            try:
                advance = _fold_crc(fh, entry['committed']) == (entry['head_crc'], entry['tail_crc'])
            except OSError:
                advance = False
        state = pickle.loads(entry['state']) if advance else fold.init()
        committed = entry['committed'] if advance else 0
        line_no = entry['line_no'] if advance else 0
        lines = complete_lines(fh, committed, st.st_size)
        while True:
            try:
                raw, next_offset = next(lines)
            except StopIteration as end:
                fragment = end.value
                break
            line_no += 1
            _FOLD_LAST.in_advance = advance
            fold.step(state, raw, line_no)
            _FOLD_LAST.in_advance = False
            committed = next_offset
        state_blob = pickle.dumps(state, -1)
        result_state = pickle.loads(state_blob)
        _FOLD_LAST.in_advance = advance
        if fragment:
            fold.step(result_state, fragment, line_no + 1)
        result = fold.finish(result_state)
        _FOLD_LAST.in_advance = False
        result_blob = pickle.dumps(result, -1)
        head_crc, tail_crc = _fold_crc(fh, committed)
    size = len(state_blob) + len(result_blob)
    new = {'dev': st.st_dev, 'ino': st.st_ino, 'mtime': st.st_mtime_ns, 'stat': _fold_stat(st),
           'committed': committed, 'line_no': line_no, 'head_crc': head_crc, 'tail_crc': tail_crc,
           'state': state_blob, 'result': result_blob, 'bytes': size}
    with _FOLD_LOCK:
        FOLD_STATS['inc' if advance else 'full'] += 1
        current = _FOLD_CACHE.get(key)
        can_store = kind not in _FOLD_DISABLED and (current is None
                     or (current['dev'], current['ino']) != (st.st_dev, st.st_ino)
                     or current['committed'] <= committed)
        if can_store:
            if current is not None:
                _FOLD_CACHE_BYTES -= _FOLD_CACHE.pop(key)['bytes']
            if size <= FOLD_ENTRY_MAX_BYTES and size <= FOLD_CACHE_MAX_BYTES:
                while _FOLD_CACHE and _FOLD_CACHE_BYTES + size > FOLD_CACHE_MAX_BYTES:
                    oldest = next(iter(_FOLD_CACHE))
                    _FOLD_CACHE_BYTES -= _FOLD_CACHE.pop(oldest)['bytes']
                _FOLD_CACHE[key] = new
                _FOLD_CACHE_BYTES += size
            elif kind not in _FOLD_WARNED:
                _FOLD_WARNED.add(kind)
                print('fold entry exceeds cache cap kind=%s bytes=%d' % (kind, size), file=sys.stderr)
    _FOLD_LAST.event = 'inc' if advance else 'full'
    result = pickle.loads(result_blob)
    if advance:
        identity = (st.st_dev, st.st_ino)
        if config.env('FOLD_VERIFY') == '1':
            verified = _fold_verify(kind, path, fold, st.st_size, identity, result)
            if verified is not None and verified != result:
                _FOLD_LAST.event = 'full'
                return verified
        else:
            _fold_sample(kind, path, fold, st.st_size, identity, result_blob)
    with _FOLD_LOCK:
        disabled = kind in _FOLD_DISABLED
    if disabled:
        _FOLD_LAST.event = 'full'
        return fold_full(path, fold)
    return result


# --- pass cache: an in-process cache of the part of a parse that is a pure function of ONE file ---
_PASS_CACHE = {}                     # (kind, path) -> (stat key, pickled bytes); dict order = LRU
_PASS_CACHE_LOCK = threading.Lock()  # guards get/set/evict + the counter ONLY, never a parse or pickle
_PASS_CACHE_BYTES = 0
PASS_CACHE_MAX_BYTES = 32 * 1024 * 1024


def _pass_cache_on():
    """Late-bound kill-switch: BOB_NO_PASS_CACHE=1 runs every pass uncached."""
    return not config.env("NO_PASS_CACHE")


def file_pass(kind, path, fn):
    """fn(path) must be a pure function of this one file's bytes: no clock, no config, no other
    file. Returns a FRESH object every call (stored pickled), so callers may mutate it. Validated
    against os.stat on every call. Raises what os.stat raises."""
    global _PASS_CACHE_BYTES
    if not _pass_cache_on():
        return fn(path)
    st = os.stat(path)   # BEFORE reading: a write during fn leaves a key older than the data -> next call misses
    key = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
    ck = (kind, path)
    with _PASS_CACHE_LOCK:
        hit = _PASS_CACHE.get(ck)
        if hit is not None and hit[0] == key:
            _PASS_CACHE[ck] = _PASS_CACHE.pop(ck)   # touch LRU
            blob = hit[1]
        else:
            blob = None
    if blob is not None:
        return pickle.loads(blob)
    out = fn(path)
    try:
        blob = pickle.dumps(out, -1)
    except (pickle.PicklingError, TypeError, AttributeError, RecursionError):
        return out   # fail open: uncached
    with _PASS_CACHE_LOCK:
        old = _PASS_CACHE.pop(ck, None)
        if old is not None:
            _PASS_CACHE_BYTES -= len(old[1])
        _PASS_CACHE[ck] = (key, blob)
        _PASS_CACHE_BYTES += len(blob)
        while _PASS_CACHE_BYTES > PASS_CACHE_MAX_BYTES and _PASS_CACHE:
            _PASS_CACHE_BYTES -= len(_PASS_CACHE.pop(next(iter(_PASS_CACHE)))[1])
    return out


def origin_matches_host(headers):
    """CSRF guard: False only when an Origin header is present and its host:port differs from the
    request's Host (incl. `Origin: null`). An absent Origin is allowed -- browsers always send one
    on a cross-origin POST, so only non-browser clients omit it."""
    o = headers.get("Origin", "")
    if not o:
        return True
    u = urlparse(o)
    host = (headers.get("Host", "") or "").strip().lower()
    if u.netloc.lower() == host:
        return True
    # A TLS tunnel forwards `Host: name` (or `name:443`) while the browser's Origin is
    # `https://name`: compare with the scheme's default port made explicit on both sides.
    dflt = {"https": "443", "http": "80"}.get(u.scheme)
    if not dflt or not u.netloc:
        return False

    def norm(n):
        h, sep, p = n.rpartition(":")
        return n if (sep and p.isdigit() and not h.endswith(":")) else n + ":" + dflt
    return norm(u.netloc.lower()) == norm(host)


def is_loopback_host(host_header):
    """True only if an HTTP Host header names this machine: localhost, 127.0.0.0/8 or [::1],
    each with or without a port, case-insensitive. Anything else (a LAN/tunnel name, a
    rebinding hostname, empty, missing) is False."""
    import ipaddress
    h = (host_header or "").strip().lower()
    if not h:
        return False
    if h.startswith("["):
        end = h.find("]")
        if end < 0 or (h[end + 1:] and not re.fullmatch(r":\d{1,5}", h[end + 1:])):
            return False
        h = h[1:end]
    elif h.count(":") == 1:
        h, port = h.split(":")
        if not port.isdigit():
            return False
    elif h.count(":") > 1:
        return False        # bare IPv6 must be bracketed in a Host header
    if h == "localhost" or h.endswith(".localhost"):    # RFC 6761; the SPA uses t<tty>.localhost per terminal tab
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


# Image payloads never enter detail data or a cache; the drill decodes one block.
IMAGE_RECORD_LIMIT = 32 << 20
_IMAGE_MEDIA = {"image/png", "image/jpeg", "image/gif", "image/webp"}

def image_media(value):
    if type(value) is int:  # Auggie ImageFormat enum: PNG=1, JPEG=2, GIF=3, WEBP=4
        return {1: "image/png", 2: "image/jpeg", 3: "image/gif", 4: "image/webp"}.get(value, "")
    if isinstance(value, str):
        value = value.lower()
        return {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                "gif": "image/gif", "webp": "image/webp"}.get(value, value)
    return ""

def image_metadata(ref, timestamp, media, encoded, origin):
    if not isinstance(encoded, str) or len(encoded) > IMAGE_RECORD_LIMIT:
        return None
    return {"ref": ref, "t": timestamp, "media": image_media(media),
            "bytes": max(0, (len(encoded) * 3 // 4) - len(encoded) + len(encoded.rstrip("="))),
            "from": origin}

def image_decode(media, encoded):
    import base64, binascii
    media = image_media(media)
    if media not in _IMAGE_MEDIA:
        return {"status": 415}
    if not isinstance(encoded, str) or len(encoded) > IMAGE_RECORD_LIMIT:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    return {"media": media, "data": data}

def image_safe_path(path, root):
    # Session lookup supplies the path, never a path from the request.
    try:
        root = os.path.realpath(root)
        return os.path.commonpath((root, os.path.realpath(path))) == root and not os.path.islink(path)
    except (ValueError, OSError):
        return False


# --- Server log lines: a timestamp on every line, one rate-limited line per background sweep ---

def log_stamp(t=None):
    """Prefix for one server log line: local time to the second, then a space (same as pending._log)."""
    return time.strftime("%Y-%m-%dT%H:%M:%S ", time.localtime(t))


class _Stamped:
    """Line-stamping proxy for a text stream. Splits on "\\n" only (never str.splitlines, which also
    splits on \\r and friends and would stamp mid-line). Each thread assembles its own lines and the
    inner stream gets whole stamped lines, one write per call under one lock, so print()'s separate
    text and "\\n" writes from two threads never merge. Flushes the inner stream when a line
    completes, so the launchd log (a block-buffered file) shows a line when it happens; flush() also
    pushes out this thread's unterminated line. Known edge: a partial line a non-main thread never
    flushes is dropped at exit. Every other attribute (fileno, isatty, encoding, buffer) delegates."""

    def __init__(self, stream):
        # RLock: a signal handler that prints while the main thread is inside write() must not deadlock.
        self._s, self._tl, self._lock = stream, threading.local(), threading.RLock()

    def write(self, text):
        if not text:
            return 0
        tl = self._tl
        head, nl, tl.pend = (getattr(tl, "pend", "") + text).rpartition("\n")
        if nl:
            cont, tl.cont = getattr(tl, "cont", False), False
            out = "".join(("" if (i == 0 and cont) or not ln else log_stamp()) + ln + "\n"
                          for i, ln in enumerate(head.split("\n")))
            with self._lock:
                self._s.write(out)
                self._s.flush()
        return len(text)

    def flush(self):
        tl = self._tl
        pend = getattr(tl, "pend", "")
        with self._lock:
            if pend:
                self._s.write(("" if getattr(tl, "cont", False) else log_stamp()) + pend)
                tl.pend, tl.cont = "", True
            self._s.flush()

    def __getattr__(self, name):
        return getattr(self._s, name)


def stamp_streams():
    """Stamp every server log line. Idempotent; off when BOB_LOG_STAMP=0 (the test suite sets it,
    so in-process cli.main() calls don't wrap the test runner's streams). Returns True when wrapped."""
    if config.env("LOG_STAMP", "1") == "0":
        return False
    for name in ("stdout", "stderr"):
        cur = getattr(sys, name)
        if cur is not None and not isinstance(cur, _Stamped):
            setattr(sys, name, _Stamped(cur))
    return True


SWEEP_LOG_EVERY = 600.0   # while a worker is busy or making progress: at most one line per 10 min
SWEEP_LOG_GAP = 60.0      # never more than one line per worker per minute, even on state changes

_SWEEP_STOP = {"building": "budget", "stale": "budget", "ready": "done", "idle": "done", "busy": "lock-busy", "off": "off"}


def sweep_stop(state, reason=""):
    """Map a worker status to why the sweep stopped: budget | lock-busy | done | off | error:<reason>."""
    if state in _SWEEP_STOP:
        return _SWEEP_STOP[state]
    return "error:" + (re.sub(r"[^A-Za-z0-9_-]+", "-", str(reason or state or "")).strip("-")[:40] or "unknown")


class SweepLog:
    """One concise, rate-limited stderr line per background worker.

    Emits: the first sweep after start (proves the worker runs); a change of class (work =
    budget|lock-busy, done, off, each error:<x>) once `gap` has passed since the last line; otherwise
    at most every `every` while the class is work/error or the sweeps made progress; `force` emits
    regardless. An idle worker (done, no progress) is silent. Each line aggregates the sweeps since
    the previous line, so suppressed sweeps are not lost. Counts only: no ids, paths or text."""

    def __init__(self, worker, every=SWEEP_LOG_EVERY, gap=SWEEP_LOG_GAP, clock=time.monotonic):
        self.worker, self.every, self.gap, self.clock = worker, every, gap, clock
        self._last_at = self._last_cls = self._prev_bytes = self._prev_shape = None
        self._reset()

    def _reset(self):
        self._sweeps = self._busy = self._bytes = self._max_ms = 0
        self._progressed = False

    def note(self, stop, ms, progressed=False, force=False, nbytes=0, **fields):
        """Record one sweep; print and return the line when the policy says so, else None."""
        now = self.clock()
        ms = max(0, int(round(ms)))
        self._sweeps += 1
        self._busy += stop == "lock-busy"
        self._bytes += max(0, int(nbytes or 0))
        self._max_ms = max(self._max_ms, ms)
        self._progressed = self._progressed or bool(progressed)
        cls = "work" if stop in ("budget", "lock-busy") else stop
        if force or self._last_at is None:
            emit = True
        elif cls != self._last_cls:
            emit = now - self._last_at >= self.gap
        else:
            emit = now - self._last_at >= self.every and (
                cls == "work" or cls.startswith("error:") or self._progressed)
        if not emit:
            return None
        extra = "".join(" %s=%s" % (k, v) for k, v in fields.items())
        line = ("bob: sweep worker=%s stop=%s%s sweeps=%d busy=%d bytes=%d ms=%d max_ms=%d"
                % (self.worker, stop, extra, self._sweeps, self._busy, self._bytes, ms, self._max_ms))
        self._last_at, self._last_cls = now, cls
        self._reset()
        sys.stderr.write(line + "\n")   # one write: atomic even when the stamp wrapper is off
        sys.stderr.flush()
        return line

    def after(self, status, started, nbytes=None):
        """tindex/usage_acc: derive stop, ms and progress from a worker status dict. Bytes come from
        `nbytes`, else from the delta of status['bytes_indexed'] (clamped >= 0: the index's cumulative
        counter drops when documents are removed)."""
        st = status or {}
        if nbytes is None:
            cur = st.get("bytes_indexed") or 0
            nbytes = 0 if self._prev_bytes is None else max(0, cur - self._prev_bytes)
            self._prev_bytes = cur
        shape = (st.get("docs", 0), st.get("built_pct", 0))
        progressed = nbytes > 0 or (self._prev_shape is not None and shape != self._prev_shape)
        self._prev_shape = shape
        return self.note(sweep_stop(st.get("state"), st.get("reason")), (self.clock() - started) * 1000,
                         progressed=progressed, nbytes=nbytes, pct=shape[1], docs=shape[0])

#!/usr/bin/env python3
"""Flag helper for the fix-flags skill.

Usage:
  resolve.py list              # print open flags + recorded link errors
  resolve.py resolve <id>...   # mark flag id(s) resolved
  resolve.py links             # print recorded deep-link errors
  resolve.py clear-links       # clear the link-error records
  resolve.py selfcheck         # self-test

Locates flags.json from $FLAGS_FILE, then ./flags.json, then the
claude-tracker project root relative to this script. Link errors live in
bob/deeplink_errors.json, falling back to the pre-rename aitracker/ path
($DEEPLINK_ERRORS_FILE overrides).
"""
import json
import os
import sys


def flags_path():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.normpath(os.path.join(here, "..", "..", ".."))
    candidates = (
        os.environ.get("FLAGS_FILE"),
        os.path.join("bob", "flags.json"),
        os.path.join("aitracker", "flags.json"),
        "flags.json",
        os.path.join(root, "bob", "flags.json"),
        os.path.join(root, "aitracker", "flags.json"),
        os.path.join(root, "flags.json"),
    )
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return os.path.join("bob", "flags.json")


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def deeplink_path():
    # An explicit override is honoured even when the file does not exist yet:
    # list/links then print "no link errors" and clear-links does nothing rather
    # than falling through to (and possibly creating/clearing) the repo's file.
    env = os.environ.get("DEEPLINK_ERRORS_FILE")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = (
        os.path.join("bob", "deeplink_errors.json"),
        os.path.normpath(os.path.join(here, "..", "..", "..", "bob", "deeplink_errors.json")),
        os.path.join("aitracker", "deeplink_errors.json"),
        os.path.normpath(os.path.join(here, "..", "..", "..", "aitracker", "deeplink_errors.json")),
    )
    for p in candidates:
        if os.path.exists(p):
            return p
    return os.path.join("bob", "deeplink_errors.json")


def load_links(path):
    data = load(path)
    rows = data.get("errors") if isinstance(data, dict) else None
    if not isinstance(rows, dict):
        return []
    out = [r for r in rows.values() if isinstance(r, dict)]
    out.sort(key=lambda r: r.get("last") or 0, reverse=True)
    return out


def print_links(rows, path):
    if not rows:
        print("no link errors (%s)" % path)
        return
    print("%d link error(s) in %s:\n" % (len(rows), path))
    for r in rows:
        print("code:%s  kind:%s  view:%s  resolver:%s  count:%s" % (
            r.get("code"), r.get("kind"), r.get("view"),
            r.get("resolver"), r.get("count")))
        if r.get("sids"):
            print("  sessions:", ", ".join(str(s)[:8] for s in r["sids"]))
        print()


def save(path, flags):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(flags, fh, indent=2)
    os.replace(tmp, path)


def clear_links(path):
    """Empty the link-error file under the SAME flock the server's
    store._update_json takes (``<path>.lock``), so a concurrent record is not
    lost. A missing file is left missing — clear-links never creates one."""
    if not os.path.exists(path):
        return False
    try:
        import fcntl
    except ImportError:                       # Windows: no flock; best effort
        fcntl = None
    lockfh = open(path + ".lock", "a")
    try:
        if fcntl is not None:
            fcntl.flock(lockfh.fileno(), fcntl.LOCK_EX)
        save(path, {"errors": {}})
    finally:
        if fcntl is not None:
            fcntl.flock(lockfh.fileno(), fcntl.LOCK_UN)
        lockfh.close()
    return True


def main(argv):
    cmd = argv[0] if argv else "list"
    if cmd == "selfcheck":
        return _selfcheck()
    path = flags_path()
    flags = load(path)
    if cmd == "list":
        openf = [f for f in flags if not f.get("resolved")]
        if not openf:
            print("no open flags (%s)" % path)
            print_links(load_links(deeplink_path()), deeplink_path())
            return 0
        print("%d open flag(s) in %s:\n" % (len(openf), path))
        for f in openf:
            print("id:%s  session:%s" % (f.get("id"), str(f.get("session", ""))[:8]))
            print("  note:", (f.get("note") or "").strip())
            if f.get("context"):
                print("  context:", f["context"].strip())
            print()
        print_links(load_links(deeplink_path()), deeplink_path())
        return 0
    if cmd == "links":
        p = deeplink_path()
        print_links(load_links(p), p)
        return 0
    if cmd == "clear-links":
        p = deeplink_path()
        if clear_links(p):
            print("cleared link errors in %s" % p)
        else:
            print("no link errors (%s)" % p)
        return 0
    if cmd == "resolve":
        try:
            ids = {int(x) for x in argv[1:]}
        except ValueError:
            print("ids must be integers"); return 1
        if not ids:
            print("usage: resolve.py resolve <id>..."); return 1
        n = 0
        for f in flags:
            if f.get("id") in ids and not f.get("resolved"):
                f["resolved"] = True
                n += 1
        save(path, flags)
        print("resolved %d flag(s) in %s" % (n, path))
        return 0
    print("unknown command:", cmd)
    return 1


def _selfcheck_links():
    import tempfile
    import threading
    import time
    d = tempfile.mkdtemp()
    p = os.path.join(d, "deeplink_errors.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"errors": {"k": {"code": "DL-FILE"}}}, fh)
    os.environ["DEEPLINK_ERRORS_FILE"] = p
    try:
        import fcntl
    except ImportError:                       # Windows: no flock to contend
        fcntl = None
    if fcntl is not None:
        # Hold the store's lock: clear-links must wait for it, not race it.
        held = open(p + ".lock", "a")
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)

        def release():
            time.sleep(0.4)
            fcntl.flock(held.fileno(), fcntl.LOCK_UN)

        th = threading.Thread(target=release)
        t0 = time.time()
        th.start()
        assert main(["clear-links"]) == 0
        waited = time.time() - t0
        th.join()
        held.close()
        assert waited >= 0.3, "clear-links did not wait for the lock"
    else:
        assert main(["clear-links"]) == 0
    with open(p, encoding="utf-8") as fh:
        assert json.load(fh)["errors"] == {}
    # A missing file stays missing: no stray file, no crash.
    missing = os.path.join(d, "missing", "deeplink_errors.json")
    os.environ["DEEPLINK_ERRORS_FILE"] = missing
    assert main(["clear-links"]) == 0
    assert not os.path.exists(missing)
    os.environ.pop("DEEPLINK_ERRORS_FILE", None)
    print("resolve.py link selfcheck ok")
    return 0


def _selfcheck():
    import tempfile
    p = tempfile.mktemp(suffix=".json")
    save(p, [{"id": 1, "note": "x", "resolved": False},
             {"id": 2, "note": "y", "resolved": False}])
    assert sum(1 for f in load(p) if not f["resolved"]) == 2
    os.environ["FLAGS_FILE"] = p
    main(["resolve", "1"])
    fs = load(p)
    assert fs[0]["resolved"] is True and fs[1]["resolved"] is False, fs
    os.unlink(p)
    _selfcheck_links()
    print("resolve.py selfcheck ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Plan view: the server-side capability (plans.py + the Claude pass + the seam).

Covers plan §3.4's server tests: discovery, the one plan-write recogniser, the
file-history backups, the server-owned status (only prompts the user TYPED count
as replies), the detail/list seam, the paged /api/plans route and /api/plan.
The web/ source checks and the render-smoke fixture belong to the UI legs.
"""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import urlparse

from aitracker import config, plans, registry, store
from aitracker.providers import claude as C

SID = "11111111-2222-3333-4444-555555555555"
SID2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def iso(ep):
    return datetime.fromtimestamp(ep, timezone.utc).isoformat().replace("+00:00", "Z")


def tool_use(name, inp, ts, tid="t1", sid=SID):
    return {"type": "assistant", "timestamp": ts, "sessionId": sid,
            "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def user(text, ts, sid=SID):
    return {"type": "user", "timestamp": ts, "sessionId": sid,
            "message": {"role": "user", "content": text}}


def tool_error(tid, ts, sid=SID, text="The user doesn't want to proceed with this tool use."):
    return {"type": "user", "timestamp": ts, "sessionId": sid,
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tid, "is_error": True, "content": text}]}}


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return path


class _Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tracker-plans-")
        self.plans_dir = os.path.join(self.tmp, "plans")
        self.fh_dir = os.path.join(self.tmp, "file-history")
        self.projects = os.path.join(self.tmp, "projects")
        self.augment = os.path.join(self.tmp, "augment")
        for d in (self.plans_dir, self.fh_dir, self.projects,
                  os.path.join(self.augment, "sessions")):
            os.makedirs(d, exist_ok=True)
        self._saved = {k: getattr(config, k) for k in (
            "PLANS", "FILE_HISTORY", "PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS",
            "SEEN_FILE", "PINS_FILE", "NOTES_FILE", "FLAGS_FILE", "FORKS_FILE",
            "HIDDEN_FILE", "TITLES_FILE", "INDEX_DB")}
        config.PLANS = self.plans_dir
        config.FILE_HISTORY = self.fh_dir
        config.INDEX_DB = os.path.join(self.tmp, "index.db")
        config.PROJECTS = self.projects
        config.AUGMENT_DIR = self.augment
        config.AUGGIE_SESSIONS = os.path.join(self.augment, "sessions")
        config.SEEN_FILE = os.path.join(self.tmp, "seen.json")
        config.PINS_FILE = os.path.join(self.tmp, "pins.json")
        config.NOTES_FILE = os.path.join(self.tmp, "notes.json")
        config.FLAGS_FILE = os.path.join(self.tmp, "flags.json")
        config.FORKS_FILE = os.path.join(self.tmp, "forks.json")
        config.HIDDEN_FILE = os.path.join(self.tmp, "hidden.json")
        config.TITLES_FILE = os.path.join(self.tmp, "titles.json")
        plans._INDEX_MEMO["sig"] = None
        plans._INDEX_MEMO["val"] = {}
        plans._BODY_MEMO.clear()
        plans._REG.clear()
        C._META_CACHE.clear()
        C._TAIL_MEMO.clear()
        C._AGENT_CACHE.clear()

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(config, k, v)
        plans._INDEX_MEMO["sig"] = None
        plans._INDEX_MEMO["val"] = {}
        plans._BODY_MEMO.clear()
        plans._REG.clear()
        C._META_CACHE.clear()
        C._TAIL_MEMO.clear()
        C._AGENT_CACHE.clear()

    def plan_path(self, sid=SID, name="plan-for-review.md"):
        d = os.path.join(self.plans_dir, sid + "-drafts")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    def write_plan(self, body, sid=SID, name="plan-for-review.md", mtime=None):
        p = self.plan_path(sid, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(body)
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def transcript(self, rows, sid=SID):
        return write_jsonl(os.path.join(self.projects, "proj", sid + ".jsonl"), rows)

    def parse(self, path):
        with mock.patch.multiple(
                C, load_tasks=lambda *a: [], load_titles=lambda: {}, load_notes=lambda: {},
                load_ledger=lambda: [], _host_start=lambda *a: 0,
                _blocked_jobs=lambda: {}, live_waits=lambda: {}, job_for=lambda *a: None,
                mcp_state=lambda *a: {}, child_agent_sessions=lambda *a: [],
                parse_shells=lambda *a, **k: []):
            return C.parse_session(path)


class PlanIndexTests(_Env):
    def test_both_name_shapes_and_ignores(self):
        self.write_plan("# draft\n", SID)
        native = os.path.join(self.plans_dir, "jaunty-plotting-aurora-of-%s.md" % SID2)
        with open(native, "w") as fh:
            fh.write("# native\n")
        with open(os.path.join(self.plans_dir, "notes.txt"), "w") as fh:
            fh.write("x")
        os.makedirs(os.path.join(self.plans_dir, "not-a-uuid-drafts"))
        with open(os.path.join(self.plans_dir, "not-a-uuid-drafts", "x.md"), "w") as fh:
            fh.write("x")
        big = self.plan_path(SID2, "big.md")
        with open(big, "w") as fh:
            fh.write("x" * (300 * 1024))
        idx = plans.index()
        self.assertEqual(set(idx), {SID, SID2})
        self.assertEqual(idx[SID]["kind"], "draft")
        self.assertEqual(idx[SID2]["kind"], "native")
        self.assertEqual(idx[SID2]["path"], native)

    def test_symlinked_md_is_skipped(self):
        real = os.path.join(self.tmp, "real.md")
        with open(real, "w") as fh:
            fh.write("# real\n")
        d = os.path.join(self.plans_dir, SID + "-drafts")
        os.makedirs(d)
        try:
            os.symlink(real, os.path.join(d, "plan-for-review.md"))
        except OSError:
            self.skipTest("no symlinks")
        self.assertEqual(plans.index(), {})


class PlanEventTests(_Env):
    def test_write_edit_multiedit(self):
        p = self.plan_path()
        w = plans.plan_event("Write", {"file_path": p, "content": "# T\n"}, "t")
        self.assertEqual((w["tool"], w["body"], w["by"]), ("Write", "# T\n", "session"))
        e = plans.plan_event("Edit", {"file_path": p, "old_string": "a", "new_string": "b"}, "t")
        self.assertEqual((e["tool"], e["edits"]), ("Edit", [("a", "b")]))
        m = plans.plan_event("MultiEdit", {"file_path": p, "edits": [
            {"old_string": "a", "new_string": "b"}, {"old_string": "c", "new_string": "d"}]}, "t")
        self.assertEqual(m["edits"], [("a", "b"), ("c", "d")])

    def test_bash_heredoc_forms_and_tee(self):
        p = self.plan_path()
        for redir in ("cat > %s <<'EOF'", "cat > %s <<EOF", "tee %s <<'EOF'"):
            cmd = redir % p + "\n# T\nbody\nEOF"
            ev = plans.plan_event("Bash", {"command": cmd}, "t")
            self.assertIsNotNone(ev, redir)
            self.assertEqual(ev["body"], "# T\nbody\n")
        ev = plans.plan_event("Bash", {"command": "echo hi | tee %s" % p}, "t")
        self.assertIsNotNone(ev)
        self.assertIsNone(ev["body"])

    def test_non_plan_and_malformed(self):
        self.assertIsNone(plans.plan_event("Write", {"file_path": "/tmp/x.md", "content": "x"}, "t"))
        self.assertIsNone(plans.plan_event("Write", {"file_path": ["x"]}, "t"))
        self.assertIsNone(plans.plan_event("Bash", {"command": "echo hi > /tmp/x.md"}, "t"))
        self.assertIsNone(plans.plan_event("Read", {"file_path": self.plan_path()}, "t"))


class BackupTests(_Env):
    def test_snapshot_delta_and_null(self):
        p = self.plan_path()
        b = {"backupFileName": "609e1d9cc2c651d5@v2", "version": 2,
             "backupTime": "2026-12-22T06:58:31.477Z"}
        snap = {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {p: b}}}
        self.assertEqual(plans.backup_events(snap), [
            {"t": "2026-12-22T06:58:31.477Z", "path": p,
             "file": "609e1d9cc2c651d5@v2", "version": 2}])
        delta = {"type": "file-history-delta", "trackingPath": p, "backup": b}
        self.assertEqual(len(plans.backup_events(delta)), 1)
        null = {"type": "file-history-delta", "trackingPath": p,
                "backup": {"backupFileName": None, "version": 1}}
        self.assertEqual(plans.backup_events(null), [])
        bad = {"type": "file-history-delta", "trackingPath": p,
               "backup": {"backupFileName": "../x@v2", "version": 2}}
        self.assertEqual(plans.backup_events(bad), [])

    def test_read_backup_guards(self):
        d = os.path.join(self.fh_dir, SID)
        os.makedirs(d)
        name = "609e1d9cc2c651d5@v2"
        with open(os.path.join(d, name), "w") as fh:
            fh.write("backup body")
        self.assertEqual(plans.read_backup(SID, name), "backup body")
        self.assertIsNone(plans.read_backup(SID, "../x@v2"))
        self.assertIsNone(plans.read_backup("not-a-uuid", name))
        big = "0123456789abcdef@v9"
        with open(os.path.join(d, big), "w") as fh:
            fh.write("x" * (300 * 1024))
        self.assertIsNone(plans.read_backup(SID, big))
        real = os.path.join(self.tmp, "real-backup")
        with open(real, "w") as fh:
            fh.write("secret")
        link = "fedcba9876543210@v2"
        try:
            os.symlink(real, os.path.join(d, link))
        except OSError:
            self.skipTest("no symlinks")
        self.assertIsNone(plans.read_backup(SID, link))

    def test_symlinked_sid_dir_is_refused(self):
        real = os.path.join(self.tmp, "elsewhere")
        os.makedirs(real)
        name = "609e1d9cc2c651d5@v2"
        with open(os.path.join(real, name), "w") as fh:
            fh.write("outside body")
        try:
            os.symlink(real, os.path.join(self.fh_dir, SID))
        except OSError:
            self.skipTest("no symlinks")
        self.assertIsNone(plans.read_backup(SID, name))


class TailScanTests(_Env):
    def test_reply_window_and_last_edit(self):
        from aitracker.util import _ts_epoch
        base = time.time() - 100
        p = self.plan_path()
        rows = [user("typed", iso(base)),
                tool_use("Write", {"file_path": p, "content": "# P\n"}, iso(base + 10)),
                tool_use("Write", {"file_path": "/tmp/other.py", "content": "x"}, iso(base + 20)),
                user("Caveat: not a prompt", iso(base + 25)),
                user("[ai-tracker note] note", iso(base + 30)),
                user("Another Claude session sent a message: report", iso(base + 40))]
        ts = C._tail_scan(self.transcript(rows))
        self.assertEqual(ts["tail_first"], _ts_epoch(iso(base)))
        self.assertEqual(ts["last_reply"], _ts_epoch(iso(base)))
        self.assertEqual(ts["last_edit"], _ts_epoch(iso(base + 20)))


class RowTests(_Env):
    def test_row_statuses_and_unread(self):
        base = time.time() - 100
        self.write_plan("# P\n", mtime=base)
        idx = plans.index()
        r = plans.row(SID, idx, 0, base + 20, 0, base + 30)
        self.assertEqual(r["status"], "building")
        r = plans.row(SID, idx, 0, base + 20, 0, base + 10)
        self.assertEqual(r["status"], "replied")
        r = plans.row(SID, idx, 0, None, base + 20, None)
        self.assertEqual(r["status"], "unknown")
        r = plans.row(SID, idx, 0, None, base - 20, None)
        self.assertEqual(r["status"], "awaiting")
        self.assertTrue(r["unread"])
        self.assertFalse(plans.row(SID, idx, base + 10, None, base - 20, None)["unread"])


class StatusTests(_Env):
    def test_four_cases(self):
        self.assertEqual(plans.status(100, None, False)[0], "awaiting")
        self.assertEqual(plans.status(300, 200, False)[0], "awaiting")
        self.assertEqual(plans.status(100, 200, False)[0], "replied")
        self.assertEqual(plans.status(100, 200, True)[0], "building")
        self.assertEqual(plans.status(100, 200, False)[1], "You replied")

    def test_only_typed_prompts_are_replies(self):
        self.assertTrue(plans.is_human_reply({"text": "please continue"}))
        self.assertFalse(plans.is_human_reply({"text": "Another Claude session sent a message: hi"}))
        self.assertFalse(plans.is_human_reply({"text": "[ai-tracker note] hi"}))
        self.assertFalse(plans.is_human_reply({"text": "[ai-tracker note] hi", "from_tracker": True}))
        self.assertFalse(plans.is_human_reply({"text": "<task-notification>x"}))
        self.assertFalse(plans.is_human_reply("[ai-tracker note] hi"))
        self.assertFalse(plans.is_human_reply("Another Claude session sent a message: hi"))
        self.assertTrue(plans.is_human_reply("typed"))


class PlanBuildTests(_Env):
    def _base(self):
        return time.time() - 1000

    def test_write_reply_edit_is_awaiting_with_two_revisions(self):
        base = self._base()
        body1 = "# Plan\n\nstep one\n"
        body2 = "# Plan\n\nstep one\nstep two\n"
        p = self.write_plan(body2, mtime=base + 30)
        rows = [user("plan it", iso(base)),
                tool_use("Write", {"file_path": p, "content": body1}, iso(base + 10)),
                user("looks good", iso(base + 20)),
                tool_use("Edit", {"file_path": p, "old_string": "step one\n",
                                  "new_string": "step one\nstep two\n"}, iso(base + 30))]
        d = self.parse(self.transcript(rows))
        plan = d["plan"]
        self.assertIsNotNone(plan)
        self.assertEqual(len(plan["revisions"]), 2)
        self.assertEqual(plan["status"], "awaiting")
        self.assertEqual(plan["body"], body2)
        self.assertFalse(plan["edited_outside"])
        self.assertEqual([r["tool"] for r in plan["revisions"]], ["Write", "Edit"])

    def test_reply_then_non_plan_write_is_building(self):
        base = self._base()
        body = "# Plan\n"
        p = self.write_plan(body, mtime=base + 10)
        rows = [user("plan it", iso(base)),
                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10)),
                user("go", iso(base + 20)),
                tool_use("Write", {"file_path": "/tmp/other.py", "content": "x"}, iso(base + 30))]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertEqual(plan["status"], "building")

    def test_reply_only_is_replied(self):
        base = self._base()
        body = "# Plan\n"
        p = self.write_plan(body, mtime=base + 10)
        rows = [user("plan it", iso(base)),
                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10)),
                user("thanks", iso(base + 20))]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertEqual(plan["status"], "replied")

    def test_tracker_note_and_handback_do_not_count_as_reply(self):
        base = self._base()
        body = "# Plan\n"
        p = self.write_plan(body, mtime=base + 10)
        rows = [user("plan it", iso(base)),
                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10)),
                user("[ai-tracker note] queued note", iso(base + 20)),
                user("Another Claude session sent a message: report", iso(base + 30))]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertEqual(plan["status"], "awaiting")

    def test_backup_revision_only_when_new(self):
        base = self._base()
        body1 = "# Plan\n\nv1\n"
        body2 = "# Plan\n\nv2 from a hand edit\n"
        p = self.write_plan(body2, mtime=base + 40)
        bdir = os.path.join(self.fh_dir, SID)
        os.makedirs(bdir)
        name = "609e1d9cc2c651d5@v2"
        with open(os.path.join(bdir, name), "w") as fh:
            fh.write(body2)
        same = "0123456789abcdef@v2"
        with open(os.path.join(bdir, same), "w") as fh:
            fh.write(body1)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": body1}, iso(base + 10)),
                {"type": "file-history-snapshot", "timestamp": iso(base + 20),
                 "snapshot": {"trackedFileBackups": {
                     p: {"backupFileName": same, "version": 2, "backupTime": iso(base + 20)}}}},
                {"type": "file-history-delta", "timestamp": iso(base + 40),
                 "trackingPath": p,
                 "backup": {"backupFileName": name, "version": 2, "backupTime": iso(base + 40)}}]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertEqual([r["tool"] for r in plan["revisions"]], ["Write", "backup"])
        self.assertEqual(plan["revisions"][1]["by"], "outside")
        self.assertTrue(plan["revisions"][1]["has_body"])
        self.assertEqual(plan["body"], body2)

    def test_edited_outside_flag_and_file_wins(self):
        base = self._base()
        p = self.write_plan("# Hand edited\n", mtime=base + 50)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": "# Original\n"}, iso(base + 10))]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertTrue(plan["edited_outside"])
        self.assertEqual(plan["body"], "# Hand edited\n")
        self.assertEqual(plan["edited_outside_at"], base + 50)

    def test_subagent_heredoc_revision(self):
        base = self._base()
        body = "# From agent\n"
        p = self.write_plan(body, mtime=base + 20)
        main = self.transcript([user("go", iso(base))])
        agent_dir = os.path.join(self.projects, "proj", SID, "subagents")
        cmd = "cat > %s <<'EOF'\n%sEOF" % (p, body)
        write_jsonl(os.path.join(agent_dir, "agent-x.jsonl"), [
            {"type": "assistant", "timestamp": iso(base + 20),
             "message": {"role": "assistant", "content": [
                 {"type": "tool_use", "id": "b1", "name": "Bash",
                  "input": {"command": cmd}}]}}])
        plan = self.parse(main)["plan"]
        self.assertEqual(len(plan["revisions"]), 1)
        self.assertEqual(plan["revisions"][0]["by"], "agent")
        self.assertTrue(plan["revisions"][0]["has_body"])

    def test_ambiguous_edit_has_no_rebuilt_body(self):
        base = self._base()
        body1 = "# Plan\n\nrepeat\nrepeat\n"
        p = self.write_plan(body1, mtime=base + 20)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": body1}, iso(base + 10)),
                tool_use("Edit", {"file_path": p, "old_string": "repeat",
                                  "new_string": "x"}, iso(base + 20))]
        self.parse(self.transcript(rows))
        events, backups = C.ClaudeProvider().plan_events(SID)
        plan = plans.build(SID, events, backups, [], [])
        self.assertFalse(plan["revisions"][1]["has_body"])
        self.assertIsNone(plans.revision(SID, 2, events, backups)["body"])

    def test_same_body_with_normal_mtime_skew_is_not_outside(self):
        base = self._base()
        body = "# Plan\n"
        p = self.write_plan(body, mtime=base + 11.3)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10))]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertFalse(plan["edited_outside"])

    def test_revision_cap_keeps_newest_and_renumbers(self):
        base = self._base()
        bodies = ["# Plan\n\nv%d\n" % i for i in range(45)]
        p = self.write_plan(bodies[-1], mtime=base + 100)
        rows = [user("plan", iso(base))]
        for i, b in enumerate(bodies):
            rows.append(tool_use("Write", {"file_path": p, "content": b},
                                 iso(base + i + 1), tid="w%d" % i))
        self.parse(self.transcript(rows))
        events, backups = C.ClaudeProvider().plan_events(SID)
        plan = plans.build(SID, events, backups, [], [])
        self.assertEqual(len(plan["revisions"]), 40)
        self.assertEqual([r["n"] for r in plan["revisions"]], list(range(1, 41)))
        self.assertEqual(plan["revisions"][0]["t"], iso(base + 6))
        first = plans.revision(SID, 1, events, backups)
        last = plans.revision(SID, 40, events, backups)
        self.assertEqual(first["body"], bodies[5])
        self.assertEqual(last["body"], bodies[-1])
        self.assertIsNone(plans.revision(SID, 41, events, backups))

    def test_revision_cap_diffs_only_kept_revisions(self):
        base = self._base()
        bodies = ["# Plan\n\nv%d\n" % i for i in range(45)]
        p = self.write_plan(bodies[-1], mtime=base + 100)
        rows = [user("plan", iso(base))]
        for i, b in enumerate(bodies):
            rows.append(tool_use("Write", {"file_path": p, "content": b},
                                 iso(base + i + 1), tid="w%d" % i))
        self.parse(self.transcript(rows))
        events, backups = C.ClaudeProvider().plan_events(SID)
        calls = []
        real = plans._counts
        with mock.patch.object(plans, "_counts", lambda a, b: calls.append(1) or real(a, b)):
            plans.build(SID, events, backups, [], [])
        self.assertLessEqual(len(calls), config.PLAN_MAX_REVISIONS)

    def test_replace_all_edit_is_not_edited_outside(self):
        base = self._base()
        p = self.write_plan("# P\ny\ny\n", mtime=base + 21)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": "# P\nx\nx\n"}, iso(base + 10)),
                tool_use("Edit", {"file_path": p, "old_string": "x", "new_string": "y",
                                  "replace_all": True}, iso(base + 20), tid="e1")]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertFalse(plan["edited_outside"])

    def test_rejected_write_is_not_a_revision(self):
        base = self._base()
        body = "# Plan\n"
        p = self.write_plan(body, mtime=base + 10)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10)),
                tool_use("Write", {"file_path": p, "content": "# Rejected\n"},
                         iso(base + 20), tid="t2"),
                tool_error("t2", iso(base + 21))]
        plan = self.parse(self.transcript(rows))["plan"]
        self.assertEqual(len(plan["revisions"]), 1)
        self.assertFalse(plan["edited_outside"])

    def test_rejected_agent_write_is_not_a_revision(self):
        base = self._base()
        body = "# Plan\n"
        p = self.write_plan(body, mtime=base + 10)
        main = self.transcript([user("go", iso(base)),
                                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10))])
        agent_dir = os.path.join(self.projects, "proj", SID, "subagents")
        write_jsonl(os.path.join(agent_dir, "agent-x.jsonl"), [
            {"type": "assistant", "timestamp": iso(base + 20),
             "message": {"role": "assistant", "content": [
                 {"type": "tool_use", "id": "a1", "name": "Write",
                  "input": {"file_path": p, "content": "# Rejected\n"}}]}},
            tool_error("a1", iso(base + 21))])
        plan = self.parse(main)["plan"]
        self.assertEqual(len(plan["revisions"]), 1)
        self.assertFalse(plan["edited_outside"])

    def test_revision_body_rebuild_matches_file(self):
        base = self._base()
        body1 = "# Plan\n\nold line\n"
        body2 = "# Plan\n\nnew line\n"
        p = self.write_plan(body2, mtime=base + 20)
        rows = [user("plan", iso(base)),
                tool_use("Write", {"file_path": p, "content": body1}, iso(base + 10)),
                tool_use("Edit", {"file_path": p, "old_string": "old line",
                                  "new_string": "new line"}, iso(base + 20))]
        path = self.transcript(rows)
        self.parse(path)
        events, backups = C.ClaudeProvider().plan_events(SID)
        r = plans.revision(SID, 2, events, backups)
        self.assertEqual(r["body"], body2)
        self.assertIn("+new line", r["diff"])


class OverviewTests(_Env):
    def test_awaiting_plan_line_and_agents_win(self):
        from aitracker.overview import build_overview
        d = {"counts": {"todos": 0, "done": 0}, "meta": {}}
        plan = {"status": "awaiting", "title": "Fix the money formatter"}
        kw = dict(todos=[], files=[], cmds=[], commits=[], tests=[], agents=[], requests=[],
                  narrative=[], idle=0, t_first=None, t_last=None)
        ov = build_overview(d, agents_bg=[], plan=plan, **kw)
        self.assertEqual(ov["now_kind"], "plan")
        self.assertTrue(ov["now"].startswith("⧖ Plan awaiting your review — Fix the money formatter"))
        agents = [{"running": True, "doing": {"label": "working"}, "last": "", "task": ""}]
        ov2 = build_overview(d, agents_bg=agents, plan=plan, **kw)
        self.assertEqual(ov2["now_kind"], "agents")


class SeamTests(_Env):
    def _claude_with_plan(self, base):
        body = "# Seam plan\n"
        p = self.write_plan(body, mtime=base + 10)
        path = self.transcript([user("plan", iso(base)),
                                tool_use("Write", {"file_path": p, "content": body}, iso(base + 10))])
        return path

    def test_auggie_and_augment_plan_null(self):
        with open(os.path.join(config.AUGGIE_SESSIONS, "a1.json"), "w") as fh:
            json.dump({"sessionId": "a1", "chatHistory": [
                {"finishedAt": "2026-06-27T05:47:50Z",
                 "exchange": {"request_message": "hi", "response_text": "yo"}}]}, fh)
        self.assertIsNone(registry.parse_any("auggie:a1")["plan"])
        fake = mock.Mock()
        fake.prefix = "augment-vscode:"
        fake.parse.return_value = {"meta": {}}
        fake.term_home.return_value = ("", "")
        with mock.patch.object(registry, "PROVIDERS", [fake]):
            self.assertIsNone(registry.parse_any("augment-vscode:x")["plan"])

    def test_rows_carry_plan_and_unread_flips(self):
        base = time.time() - 100
        self._claude_with_plan(base)
        store.mark_unread(SID)
        with mock.patch.object(registry, "_models", lambda: None):
            rows = {r["id"]: r for r in registry.all_sessions()}
        row = rows[SID]
        self.assertIsNotNone(row["plan"])
        self.assertTrue(row["plan"]["unread"])
        store.mark_seen(SID, now=base + 20)
        with mock.patch.object(registry, "_models", lambda: None):
            rows = {r["id"]: r for r in registry.all_sessions()}
        self.assertFalse(rows[SID]["plan"]["unread"])
        store.mark_unread(SID)
        with mock.patch.object(registry, "_models", lambda: None):
            rows = {r["id"]: r for r in registry.all_sessions()}
        self.assertTrue(rows[SID]["plan"]["unread"])

    def test_awaiting_row_now_line_and_permission_wins(self):
        base = time.time() - 100
        self._claude_with_plan(base)
        with mock.patch.object(registry, "_models", lambda: None):
            rows = {r["id"]: r for r in registry.all_sessions()}
        self.assertEqual(rows[SID]["plan"]["status"], "awaiting")
        self.assertEqual(rows[SID]["now_line"], "⧖ plan awaiting your review")
        with mock.patch.object(C, "live_waits", lambda: {SID: {"for": "permission prompt", "since": 1}}), \
             mock.patch.object(C, "pending_permission",
                               lambda *a: ({"desc": "rm -rf x", "cmd": "rm -rf x", "tool": "Bash"}, 1)), \
             mock.patch.object(registry, "_models", lambda: None):
            rows = {r["id"]: r for r in registry.all_sessions()}
        self.assertTrue(rows[SID]["now_line"].startswith("⧖ permission:"))


class _Handler:
    def __init__(self):
        self.obj = None
        self.code = None

    def _json(self, obj, code=200, etag=False):
        self.obj, self.code = obj, code


class RouteTests(_Env):
    def test_registered_and_read_only(self):
        from aitracker import server
        self.assertIn("/api/plans", server.EXTRA_GET)
        self.assertIn("/api/plan", server.EXTRA_GET)
        self.assertIn("/api/plans", server._RO_GET_ALLOW)
        self.assertIn("/api/plan", server._RO_GET_ALLOW)

    def test_bad_id_and_missing_revision(self):
        h = _Handler()
        plans.get_plan(h, urlparse("/api/plan?id=../etc"))
        self.assertEqual(h.code, 400)
        h = _Handler()
        plans.get_plan(h, urlparse("/api/plan?id=%s&rev=9" % SID))
        self.assertEqual(h.code, 404)

    def test_plan_without_a_transcript_still_reads(self):
        self.write_plan("# Orphan plan\n")
        h = _Handler()
        plans.get_plan(h, urlparse("/api/plan?id=" + SID))
        self.assertEqual(h.code, 200)
        self.assertEqual(h.obj["plan"]["title"], "Orphan plan")

    def test_paging_over_250_plans(self):
        base = time.time() - 10000
        for i in range(250):
            sid = "%08d-2222-3333-4444-555555555555" % i
            p = self.write_plan("# P%d\n" % i, sid=sid, mtime=base + i)
            os.utime(p, (base + i, base + i))
        with mock.patch.object(registry, "all_sessions", lambda: []):
            h = _Handler()
            plans.get_plans(h, urlparse("/api/plans?limit=100"))
            self.assertEqual(h.code, 200)
            self.assertEqual(len(h.obj["plans"]), 100)
            self.assertEqual(h.obj["total"], 250)
            self.assertEqual(h.obj["next_offset"], 100)
            counts0 = h.obj["counts"]
            h2 = _Handler()
            plans.get_plans(h2, urlparse("/api/plans?limit=100&offset=200"))
            self.assertEqual(len(h2.obj["plans"]), 50)
            self.assertIsNone(h2.obj["next_offset"])
            self.assertEqual(h2.obj["counts"], counts0)
            h3 = _Handler()
            plans.get_plans(h3, urlparse("/api/plans?limit=500"))
            self.assertEqual(len(h3.obj["plans"]), 100)
            h4 = _Handler()
            plans.get_plans(h4, urlparse("/api/plans?limit=x"))
            self.assertEqual(len(h4.obj["plans"]), 100)

    def test_date_and_query_filters(self):
        base = time.time() - 100000
        p1 = self.write_plan("# Alpha money\n", sid=SID, mtime=base)
        os.utime(p1, (base, base))
        p2 = self.write_plan("# Beta other\n", sid=SID2, mtime=base + 10 * 86400)
        os.utime(p2, (base + 10 * 86400, base + 10 * 86400))
        with mock.patch.object(registry, "all_sessions", lambda: []):
            day = time.strftime("%Y-%m-%d", time.localtime(base))
            h = _Handler()
            plans.get_plans(h, urlparse("/api/plans?from=%s&to=%s" % (day, day)))
            self.assertEqual([r["sid"] for r in h.obj["plans"]], [SID])
            h2 = _Handler()
            plans.get_plans(h2, urlparse("/api/plans?q=money"))
            self.assertEqual([r["sid"] for r in h2.obj["plans"]], [SID])
            h3 = _Handler()
            plans.get_plans(h3, urlparse("/api/plans?q=zzz"))
            self.assertEqual(h3.obj["plans"], [])


class _FakeAcc:
    """Stand-in for usage_acc: the rollup the index reads, without a SQLite cache."""
    def __init__(self, by_session, totals=None, pct=100, state=None):
        self._by = by_session
        self._totals = totals or {sid: len(v) for sid, v in by_session.items()}
        self._pct = pct
        self._state = state or ("ready" if pct >= 100 else "building")

    def artifacts_by_session(self, limit_per=20):
        return ({sid: list(v)[:limit_per] for sid, v in self._by.items()}, dict(self._totals))

    def artifact_count(self):
        return sum(len(v) for v in self._by.values())

    def status(self):
        return {"built_pct": self._pct, "state": self._state}


def _art(slug, title, at):
    return {"slug": slug, "title": title, "url": "https://claude.ai/artifact/" + slug, "at": at}


NOW = time.time()
_A1 = iso(NOW - 100)
_A2 = iso(NOW - 5 * 86400)


class ArtifactIndexTests(_Env):
    def _fake(self, pct=100):
        """SID has a plan AND artifacts; SID2 has artifacts only."""
        return _FakeAcc({SID: [_art("a", "Plan page", _A1)],
                         SID2: [_art("b", "Only page", _A2)]}, pct=pct)

    def test_one_row_per_session_with_has_plan(self):
        self.write_plan("# The plan\n")
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake()), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            data = plans.list_artifacts()
        rows = {r["sid"]: r for r in data["artifacts"]}
        self.assertEqual({SID, SID2}, set(rows))
        self.assertTrue(rows[SID]["has_plan"])
        self.assertFalse(rows[SID2]["has_plan"])
        self.assertEqual(1, rows[SID]["artifacts_n"])
        # newest artifact first
        self.assertEqual([SID, SID2], [r["sid"] for r in data["artifacts"]])

    def test_list_plans_excludes_an_artifact_only_session(self):
        self.write_plan("# Only plan\n")
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake()), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            self.assertEqual(1, plans.list_plans()["total"])
            self.assertEqual(2, plans.list_artifacts()["total"])

    def test_paging_caps_at_100_and_returns_next_offset(self):
        by = {}
        for i in range(105):
            sid = "%08d-2222-3333-4444-555555555555" % i
            by[sid] = [_art("x%d" % i, "T%d" % i, iso(NOW - i))]
        with mock.patch.object(plans, "_usage_acc", lambda: _FakeAcc(by)), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            data = plans.list_artifacts(limit=100)
            self.assertEqual(100, len(data["artifacts"]))
            self.assertEqual(105, data["total"])
            self.assertEqual(100, data["next_offset"])
            page2 = plans.list_artifacts(offset=100)
            self.assertEqual(5, len(page2["artifacts"]))
            self.assertIsNone(page2["next_offset"])

    def test_query_project_and_date_filters(self):
        self.write_plan("# P\n")
        day = time.strftime("%Y-%m-%d", time.localtime(NOW - 100))
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake()), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            by_title = plans.list_artifacts(q="only page")
            self.assertEqual([SID2], [r["sid"] for r in by_title["artifacts"]])
            by_project = plans.list_artifacts(project="nope")
            self.assertEqual([], by_project["artifacts"])
            same_day = plans.list_artifacts(date_from=day, date_to=day)
            self.assertEqual([SID], [r["sid"] for r in same_day["artifacts"]])

    def test_note_while_index_is_building(self):
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake(pct=42)), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            self.assertIn("building, 42%", plans.list_artifacts()["note"])

    def test_counts_sums_plans_and_artifacts_when_ready(self):
        self.write_plan("# P\n")
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake()):
            c = plans.counts()
        self.assertEqual({"plans": 1, "artifacts": 2, "artifacts_ready": True,
                          "built_pct": 100, "total": 3}, c)

    def test_counts_plans_only_while_building(self):
        self.write_plan("# P\n")
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake(pct=10)):
            c = plans.counts()
        self.assertEqual((1, 1, False), (c["plans"], c["total"], c["artifacts_ready"]))

    def test_stale_capped_sweep_is_still_ready(self):
        # A live transcript keeps every sweep `incomplete`, so built_pct caps at
        # 99 and state is 'stale'. That is a completed first build, not a
        # still-building index — the pill must include the artifacts.
        self.write_plan("# P\n")
        acc = _FakeAcc({SID: [_art("a", "Plan page", _A1)]}, pct=99, state="stale")
        with mock.patch.object(plans, "_usage_acc", lambda: acc), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            c = plans.counts()
            note = plans.list_artifacts()["note"]
        self.assertTrue(c["artifacts_ready"])
        self.assertEqual(2, c["total"])          # 1 plan + 1 artifact
        self.assertEqual("", note)

    def test_totals_ride_both_routes(self):
        self.write_plan("# P\n")
        with mock.patch.object(plans, "_usage_acc", lambda: self._fake()), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            self.assertEqual(3, plans.list_plans()["totals"]["total"])
            self.assertEqual(3, plans.list_artifacts()["totals"]["total"])


class ArtifactRouteTests(_Env):
    def test_routes_registered_and_read_only(self):
        from aitracker import server
        for route in ("/api/artifacts", "/api/plans/counts"):
            self.assertIn(route, server.EXTRA_GET)
            self.assertIn(route, server._RO_GET_ALLOW)

    def test_get_artifacts_parses_and_clamps(self):
        by = {}
        for i in range(105):
            sid = "%08d-2222-3333-4444-555555555555" % i
            by[sid] = [_art("x%d" % i, "T%d" % i, iso(NOW - i))]
        with mock.patch.object(plans, "_usage_acc", lambda: _FakeAcc(by)), \
             mock.patch.object(registry, "all_sessions", lambda: []):
            h = _Handler()
            plans.get_artifacts(h, urlparse("/api/artifacts?limit=500"))
            self.assertEqual(h.code, 200)
            self.assertEqual(0, h.obj["offset"])
            self.assertEqual(100, len(h.obj["artifacts"]))
            h2 = _Handler()
            plans.get_artifacts(h2, urlparse("/api/artifacts?offset=x&limit=y"))
            self.assertEqual(0, h2.obj["offset"])

    def test_get_plans_counts(self):
        self.write_plan("# P\n")
        with mock.patch.object(plans, "_usage_acc", lambda: _FakeAcc({})):
            h = _Handler()
            plans.get_plans_counts(h, urlparse("/api/plans/counts"))
        self.assertEqual(200, h.code)
        self.assertEqual(1, h.obj["plans"])

    def test_get_plan_returns_the_artifact_list(self):
        arts = [{"slug": "s", "title": "T", "url": "https://claude.ai/artifact/s", "at": _A1}]
        with mock.patch.object(plans, "_parse_any", lambda sid: {"plan": {"title": "P"}, "artifacts": arts}):
            h = _Handler()
            plans.get_plan(h, urlparse("/api/plan?id=" + SID))
        self.assertEqual(200, h.code)
        self.assertEqual(arts, h.obj["artifacts"])

    def test_artifact_only_session_is_200_and_unknown_is_404(self):
        with mock.patch.object(plans, "_parse_any", lambda sid: None), \
             mock.patch.object(plans, "_usage_acc", lambda: _FakeAcc({SID2: [_art("b", "B", _A2)]})), \
             mock.patch.object(plans, "index", lambda: {}):
            h = _Handler()
            plans.get_plan(h, urlparse("/api/plan?id=" + SID2))
            self.assertEqual(200, h.code)
            self.assertIsNone(h.obj["plan"])
            self.assertEqual(1, len(h.obj["artifacts"]))
            h2 = _Handler()
            plans.get_plan(h2, urlparse("/api/plan?id=" + SID))
            self.assertEqual(404, h2.code)


if __name__ == "__main__":
    unittest.main()
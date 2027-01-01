#!/usr/bin/env python3
"""Files written by a session's BACKGROUND AGENTS (Task sub-agents, whose
transcripts live under <session>/**/agent-*.jsonl — e.g. an agent editing inside
a git worktree) must surface in the shared `files` shape, not just main-transcript
edits. They're tagged `agent` and remain diffable via file_diffs."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from bob.providers import claude
from tests import _remote_fixture as fixture

from bob.providers.claude import parse_session, file_diffs


def _write(path, lines):
    with open(path, "w") as fh:
        for o in lines:
            fh.write(json.dumps(o) + "\n")


class TestAgentFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.sid = "sess"
        self.main = os.path.join(self.dir, self.sid + ".jsonl")
        _write(self.main, [
            {"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "timestamp": "2026-07-13T10:00:00Z", "message": {"content": [
                {"type": "tool_use", "id": "m1", "name": "Write",
                 "input": {"file_path": "/x/main.py", "content": "print(1)\n"}}]}},
        ])
        adir = os.path.join(self.dir, self.sid, "subagents")
        os.makedirs(adir)
        _write(os.path.join(adir, "agent-aaa111.jsonl"), [
            {"type": "user", "message": {"role": "user", "content": "fix auth in the worktree"}},
            {"type": "assistant", "timestamp": "2026-07-13T10:05:00Z", "message": {"content": [
                {"type": "tool_use", "id": "a1", "name": "Edit",
                 "input": {"file_path": "/x/.worktrees/wt/auth.py",
                           "old_string": "allow_all", "new_string": "deny_by_default"}}]}},
            {"type": "assistant", "timestamp": "2026-07-13T10:06:00Z", "message": {"content": [
                {"type": "tool_use", "id": "a2", "name": "Write",
                 "input": {"file_path": "/x/.worktrees/wt/new.py", "content": "x=1\n"}}]}},
        ])

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_agent_edits_appear_in_files(self):
        d = parse_session(self.main)
        by = {f["path"]: f for f in d["files"]}
        self.assertIn("/x/main.py", by)                          # main-session file still there
        self.assertIn("/x/.worktrees/wt/auth.py", by)            # agent edit now surfaces
        self.assertIn("/x/.worktrees/wt/new.py", by)
        self.assertTrue(by["/x/.worktrees/wt/auth.py"]["agent"])  # tagged agent
        self.assertFalse(by["/x/main.py"].get("agent"))          # main file untagged
        self.assertTrue(by["/x/.worktrees/wt/new.py"]["created"])  # Write => created
        self.assertFalse(by["/x/.worktrees/wt/auth.py"]["created"])  # Edit => edited

    def test_counts_include_agent_files(self):
        c = parse_session(self.main)["counts"]
        self.assertEqual(c["created"], 2)   # main.py + agent new.py
        self.assertEqual(c["edited"], 1)    # agent auth.py

    def test_agent_file_is_diffable(self):
        ops = file_diffs(self.main, "/x/.worktrees/wt/auth.py")
        self.assertTrue(ops, "agent edit must be reconstructable from the agent transcript")
        self.assertIn("deny_by_default", ops[0]["diff"])


class TestAgentFull(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        built = fixture.build(root)
        self.main = built["path"]
        self.agent = os.path.join(os.path.splitext(self.main)[0], "subagents", "agent-abc.jsonl")

    def test_p27_plain_caps_while_full_returns_messages_and_steps(self):
        plain = claude.agent_detail(self.main, "abc")
        self.assertEqual(len(plain["messages"]), 50)
        full = claude.agent_detail(self.main, "abc", full=True)
        self.assertEqual({k: full[k] for k in plain}, plain)
        self.assertEqual([s["text"] for s in full["steps"] if s["kind"] == "text"],
                         [f"agent message {i:02d}" for i in range(60)])
        self.assertEqual(full["steps"][-1]["id"], "toolu-agent-read")

    def test_p28_full_call_finds_nested_agent_only(self):
        legacy = claude.command_output(self.main, "toolu-agent-read")
        self.assertEqual(legacy, {"cmd": "", "out": "", "ok": True})
        local = claude.command_output(self.main, "toolu-agent-read", full=True)
        self.assertEqual((local["tool"], local["done"], local["out"]),
                         ("Read", True, fixture.SECRETS["subagent_output"]))
        bash = claude.command_output(self.main, fixture._CMD_ID, full=True)
        self.assertEqual(bash["input"], {"command": "echo alpha-one", "description": "Alpha one"})

    def test_full_call_caps_non_shell_tool_input(self):
        marker = "z" * 66000 + " beyondcap"
        _write(self.main, [fixture._tool_use(1, "m", "Grep", {"pattern": marker}),
                           fixture._tool_result(2, "m", "found")])
        full = claude.command_output(self.main, "m", full=True)
        rendered = json.dumps(full["input"], indent=2, ensure_ascii=False)
        self.assertLessEqual(len(rendered), 65536)
        self.assertGreater(full["cmd_len"], len(rendered))
        self.assertNotIn("beyondcap", rendered)
        self.assertEqual(full["out"], "found")

    def test_p32_agent_page_respects_byte_budget_and_finds_target_step(self):
        rows = [dict(fixture._assistant_text(2, ("語" * 39999) + "x"), uuid=f"step-{i}") for i in range(25)]
        _write(self.agent, rows)
        with mock.patch.object(claude, "AGENT_FULL_BYTES", 1100000):
            seen = []
            start = 0
            while start is not None:
                page = claude.agent_detail(self.main, "abc", full=True, start=start)
                self.assertLess(len(json.dumps(page)), claude.AGENT_FULL_BYTES)
                self.assertEqual((page["from"], page["steps_total"]), (start, len(rows)))
                seen.extend(s["id"] for s in page["steps"])
                start = page["next"]
            self.assertEqual(seen, [r["uuid"] for r in rows])
            targeted = claude.agent_detail(self.main, "abc", full=True, at="step-7")
            self.assertIn("step-7", [s["id"] for s in targeted["steps"]])
            self.assertGreater(targeted["from"], 0)


if __name__ == "__main__":
    unittest.main()

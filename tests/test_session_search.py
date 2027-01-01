#!/usr/bin/env python3
"""In-session search — `search_detail` filters ONE session's parsed detail dict
(the shape BOTH providers emit) across narration/prompts/files/commands/todos.
Testing it on the shared shape covers Claude and Auggie in one place."""
import concurrent.futures
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from bob import registry
from bob.providers import claude
from tests import _remote_fixture as fixture
from tests.test_tunnel import _get

from bob.registry import search_detail

# a minimal detail dict in the shared shape (keys both parsers fill)
_D = {
    "narrative": [{"t": "2026-06-27T05:00:00Z", "text": "Refactoring the parser module"},
                  {"t": "2026-06-27T05:01:00Z", "text": "All tests green now"}],
    "requests":  [{"t": "2026-06-27T04:59:00Z", "text": "please refactor the parser"}],
    "files":     [{"path": "/repo/bob/parser.py", "last": "2026-06-27T05:00:30Z"}],
    "commands":  [{"cmd": "python -m pytest tests/", "ok": True, "kind": "test"}],
    "todos":     [{"content": "Refactor parser", "status": "completed"}],
}


class TestSearchDetail(unittest.TestCase):
    def test_empty_query_returns_nothing(self):
        for q in ("", "   ", None):
            r = search_detail(_D, q)
            self.assertEqual(r["hits"], [])
            self.assertEqual(r["total"], 0)

    def test_spans_every_kind(self):
        # "parser" appears in narration, prompt, file, and a todo — one query, all kinds
        kinds = {h["kind"] for h in search_detail(_D, "parser")["hits"]}
        self.assertEqual(kinds, {"narration", "prompt", "file", "todo"})

    def test_matches_command(self):
        hits = search_detail(_D, "pytest")["hits"]
        self.assertEqual([h["kind"] for h in hits], ["command"])
        self.assertEqual(hits[0]["text"], "python -m pytest tests/")

    def test_keyword_and_is_case_insensitive(self):
        # both words must be present in the SAME item; "tests green" only hits one narration line
        hits = search_detail(_D, "TESTS GREEN")["hits"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["kind"], "narration")

    def test_no_match_is_empty(self):
        self.assertEqual(search_detail(_D, "zzznotfound")["hits"], [])

    def test_hit_carries_full_text_and_snippet(self):
        h = search_detail(_D, "refactoring")["hits"][0]
        self.assertIn("text", h)          # full text → client opens the modal with it
        self.assertIn("refactor", h["snippet"].lower())

    def test_missing_keys_dont_crash(self):
        self.assertEqual(search_detail({}, "anything")["hits"], [])


class TestDeepSearch(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.built = fixture.build(self.root)
        self.enterContext(fixture.env(self.root))
        self.sid = self.built["sid"]
        self.path = Path(self.built["path"])
        self.agent = self.path.with_suffix("") / "subagents" / "agent-abc.jsonl"

    def write(self, rows, path=None):
        path = path or self.path
        fixture._write(path, [dict(row, uuid=row.get("uuid", f"record-{i}")) for i, row in enumerate(rows)])

    def scan(self, q, **kwargs):
        return registry.scan_session(self.sid, q, **kwargs)

    def test_p1_p5_p6_p7_p8_p9_p11_searches_past_display_caps(self):
        rows = [fixture._row("user", 0, "p" * 8001 + " tailprompt"),
                fixture._tool_use(1, "long", "Bash", {"command": "q" * 220 + " tailcommand"}),
                fixture._tool_result(2, "long", "o" * 21000 + " tailoutput"),
                fixture._tool_use(3, "grep", "Grep", {"pattern": "grepin"}),
                fixture._tool_result(4, "grep", "grepout"),
                fixture._tool_use(5, "mcp", "mcp__example__lookup", {"query": "mcpin"}),
                fixture._tool_result(6, "mcp", "mcpout"),
                fixture._tool_use(7, "read", "Read", {"file_path": "/x/a.txt"}),
                fixture._tool_result(8, "read", "readout"),
                fixture._tool_use(9, "older-edit", "Edit", {"file_path": "/x/a.txt", "new_string": "editneedle"})]
        rows.extend(fixture._tool_use(10, f"b{i}", "Bash", {"command": f"echo row{i}"}) for i in range(65))
        rows.append(fixture._tool_use(11, "later-edit", "Edit", {"file_path": "/x/a.txt", "new_string": "later"}))
        self.write(rows)
        for marker, kind, ident in [("tailprompt", "prompt", None), ("tailcommand", "command", "long"),
                                    ("tailoutput", "output", "long"), ("grepin", "tool", "grep"),
                                    ("grepout", "output", "grep"), ("mcpin", "tool", "mcp"),
                                    ("mcpout", "output", "mcp"), ("readout", "output", "read"),
                                    ("editneedle", "edit", "older-edit")]:
            with self.subTest(marker=marker):
                self.assertEqual(registry.search_session(self.sid, marker, local=True)["hits"], [])
                hits = self.scan(marker)["items"]
                self.assertEqual([h["kind"] for h in hits], [kind])
                if ident:
                    self.assertEqual(hits[0]["step" if kind == "output" else "id"], ident)
                self.assertTrue(hits[0]["marks"])
        hit, = self.scan("editneedle")["items"]
        self.assertEqual(hit["route"]["value"], registry.path_ref(self.sid, "file", "/x/a.txt"))
        self.assertEqual([op["id"] for op in claude.file_diffs(str(self.path), "/x/a.txt", full=True)],
                         ["older-edit", "later-edit"])

    def test_p2_p3_p4_p10_p12_p13_p14_p16_p17_p18_p19_p20_detail_inventory(self):
        detail = {"id": self.sid, "narrative": [{"text": f"reply {i}", "id": f"r{i}"} for i in range(90)],
                  "requests": [{"text": "compactionmarker", "id": "compacted"}],
                  "files": [{"path": "/x/filemarker", "ref": "file-ref"}],
                  "decisions": [{"id": "d1", "questions": [{"q": "questionmarker", "options": ["optionmarker"]}],
                                 "answer": "answermarker"},
                                {"id": "d2", "questions": [{"q": "permissionmarker"}],
                                 "pending_commands": [{"cmd": "scriptmarker"}]}],
                  "todos": [{"id": "todo1", "content": "todomarker", "desc": "taskdescmarker"}],
                  "agents_bg": [{"id": "abc", "aid": "abc", "task": "agenttaskmarker"}],
                  "shells": [{"id": "sh", "cmd": "shellmarker", "last": "shelllastmarker"}],
                  "plan": {"ref": "plan-ref", "body": "planmarker"},
                  "artifacts": [{"slug": "x", "title": "artifactmarker"}],
                  "notes": [{"id": "n1", "text": "notemarker"}],
                  "images": [{"ref": "0:0", "media": "image/png"}]}
        detail["narrative"].append({"text": "agentreportmarker", "id": "agent-result", "from_agent": {"aid": "abc"}})
        cases = [("reply 89", "narration"), ("compactionmarker", "prompt"), ("filemarker", "file"),
                 ("questionmarker optionmarker answermarker", "decision"), ("permissionmarker scriptmarker", "decision"),
                 ("todomarker taskdescmarker", "todo"), ("agenttaskmarker", "agent"),
                 ("agentreportmarker", "narration"), ("shellmarker shelllastmarker", "shell"),
                 ("planmarker", "plan"), ("artifactmarker", "artifact"), ("notemarker", "note"),
                 ("image/png", "image")]
        for q, kind in cases:
            with self.subTest(q=q):
                hit, = registry.search_detail(detail, q)["hits"]
                self.assertEqual(hit["kind"], kind)
                self.assertTrue(hit["marks"])
        self.assertEqual(registry.search_detail(detail, "agentreportmarker")["hits"][0]["agent"], "abc")

    def test_p15_p16_nested_agent_and_shell_output(self):
        nested = self.agent.parent / "wf_team"
        nested.mkdir()
        agent = nested / "agent-nested.jsonl"
        self.write([fixture._row("user", 1, "subprompt"), fixture._assistant_text(2, "subreply"),
                    fixture._tool_use(3, "nested-tool", "Grep", {"pattern": "subinput"}),
                    fixture._tool_result(4, "nested-tool", "subout")], agent)
        output = Path(self.root) / "synthetic.output"
        output.write_text("n" * 41000 + " shelloutputmarker")
        self.write([fixture._tool_use(0, "bg", "Bash", {"command": "echo bg", "run_in_background": True}),
                    fixture._tool_result(1, "bg", f"Command running in background with ID: synthetic. Output is being written to: {output}.")])
        for q in ("subprompt", "subreply", "subinput", "subout"):
            with self.subTest(q=q):
                hit, = self.scan(q)["items"]
                self.assertEqual(hit["agent"], "nested")
                self.assertTrue(hit["step"])
        hit, = self.scan("shelloutputmarker")["items"]
        self.assertEqual(hit["route"]["name"], "session.shell")

    def test_p21_and_p21abc_only_readable_thinking_is_searched(self):
        def blocks(i):
            return fixture._row("assistant", i, [{"type": "thinking", "thinking": "synthetic marker", "signature": "signatureonly"},
                {"type": "redacted_thinking", "data": "dataonly"}, {"type": "thinking", "thinking": ""}])
        self.write([fixture._row("user", 0, "<system-reminder>ignoredmarker</system-reminder>"),
                    {**fixture._assistant_text(1, "ignoredmarker"), "type": "api-request-blob"},
                    fixture._tool_result(2, "skill", "Base directory for this skill: ignoredmarker"), blocks(3)])
        self.write([blocks(5)], self.agent)
        hit = self.scan("synthetic marker")
        self.assertEqual([(h["kind"], h["agent"], h["key"]) for h in hit["items"]],
                         [("thinking", "", "record-3"), ("thinking", "abc", "record-0")])
        self.assertEqual(hit["thinking_hidden"], 4)
        for h in hit["items"]:
            aid, offset, i = h["ref"].split(":")
            self.assertEqual(i, "0")
            self.assertNotIn("text", h)
            data = (self.agent if aid else self.path).read_bytes()[int(offset):].split(b"\n", 1)[0]
            self.assertEqual(json.loads(data)["uuid"], h["key"])
        for q in ("ignoredmarker", "signatureonly", "dataonly"):
            self.assertEqual(self.scan(q)["items"], [])
        self.assertFalse(registry.search_session(self.sid, "synthetic marker", local=True)["hits"])

    def test_p22_p22b_p23_decoded_unicode_and_distinct_records(self):
        self.agent.unlink()
        data = [fixture._tool_result(1, "x", "K"), fixture._tool_result(2, "y", "K"),
                fixture._tool_result(3, "i", "İ"), fixture._tool_result(4, "a", "A/B"),
                fixture._tool_result(5, "c", r'CAFÉ "Q" \path'), fixture._tool_result(6, "noise", "nope")]
        raws = [json.dumps(r, ensure_ascii=(i == 1)) for i, r in enumerate(data)]
        raws[3] = raws[3].replace("A/B", r"A\/B")
        self.path.write_text("\n".join(raws) + "\n")
        for term, expected in [("k", ["x", "y"]), ("i", ["i"]), ("a/b", ["a"]),
                               (r'café "q" \path', ["c"])]:
            with self.subTest(term=term):
                hits = self.scan(term)["items"]
                self.assertEqual([h["step"] for h in hits], expected)
                self.assertEqual(len({h["id"] for h in hits}), len(expected))
        with mock.patch.object(claude, "_scan_json", wraps=claude._scan_json) as parse:
            self.scan("not-in-data")
            self.assertNotIn(raws[-1].encode() + b"\n", [call.args[0] for call in parse.call_args_list])

    def test_p24_p29_p30_slices_advance_without_losing_complete_rows(self):
        rows = [fixture._tool_result(1, "one", "hit one"), fixture._tool_result(2, "big", "n" * 1000),
                fixture._tool_result(3, "two", "hit two")]
        self.write(rows)
        with self.path.open("ab") as f:
            f.write(json.dumps(fixture._tool_result(4, "partial", "hit partial")).encode())
        with mock.patch.multiple(claude, SCAN_LINE_MAX=256, SCAN_CHUNK=128, SCAN_HITS=1):
            cursor = ""
            scanned, skipped = [], 0
            for _ in range(10):
                result = self.scan("hit", cursor=cursor)
                scanned.extend(h["step"] for h in result["items"])
                skipped += result["skipped"]
                cursor = result["cursor"]
                if not cursor:
                    break
            self.assertFalse(cursor)
            self.assertEqual((scanned, skipped), (["one", "two"], 1))
            with mock.patch.object(claude.time, "monotonic", side_effect=[0, 0, 1]):
                stopped = claude._scan_items(str(self.path), self.sid, ["nothing"], deadline=0.5)
            self.assertRegex(stopped["cursor"], r"^:[1-9][0-9]*s:0:[0-9a-f]{16}$")
            self.assertEqual(stopped["skipped"], 1)
        aa = self.agent.with_name("agent-aa.jsonl")
        self.write([fixture._assistant_text(5, "late agent")], aa)
        self.assertEqual(self.scan("late", cursor="abc:0:0")["missed"], 1)
        with self.assertRaisesRegex(ValueError, "cursor"):
            self.scan("hit", cursor="../x:0:0")

    def test_b2_identity_preserves_distinct_records_and_joins_command_passes(self):
        same = {"type": "text", "text": "same reply"}
        think = {"type": "thinking", "thinking": "same reply"}
        self.write([fixture._row("assistant", 1, [same, same, think]),
                    fixture._row("assistant", 1, [same]),
                    fixture._tool_use(2, "first", "Bash", {"command": "echo same reply"}),
                    fixture._tool_use(2, "second", "Bash", {"command": "echo same reply"}),
                    fixture._row("user", 3, [dict(type="tool_result", tool_use_id="first",
                                                 content="same reply")] * 2)])
        self.write([fixture._row("assistant", 1, [same, think])], self.agent)
        quick = registry.search_session(self.sid, "same reply", local=True)["hits"]
        deep = self.scan("same reply")["items"]
        for rows in (quick, deep):
            ids = [(h["kind"], h["id"]) for h in rows]
            self.assertTrue(all(i for _, i in ids))
            self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual({h["id"] for h in quick if h["kind"] == "command"}, {"first", "second"})
        self.assertEqual({h["id"] for h in deep if h["kind"] == "command"}, {"first", "second"})
        self.assertEqual([h["step"] for h in deep if h["kind"] == "output"], ["first", "first"])

    def test_b3_attachment_tails_are_searchable_with_the_same_identity(self):
        body = "shared-prefix " + "x" * (claude.NARRATION_CAP + 1)
        def attachment(origin, prompt):
            return {"type": "attachment", "timestamp": "2026-12-01T10:00:05Z",
                    "attachment": {"type": "queued_command", "commandMode": "prompt",
                                   "origin": origin, "prompt": prompt}}
        self.write([attachment({"kind": "human"}, [{"type": "text", "text": body + " humantail"}]),
                    attachment({"kind": "peer", "handback": True, "senderTaskId": "abc",
                                "handbackReportText": body + " peertail"}, ""),
                    attachment({"kind": "peer"}, body + " peermeta")])
        for term, kind, key, agent in [("humantail", "prompt", "record-0", ""),
                                       ("peertail", "narration", "record-1", "abc")]:
            with self.subTest(term=term):
                self.assertFalse(registry.search_session(self.sid, term, local=True)["hits"])
                hit, = self.scan(term)["items"]
                self.assertEqual((hit["kind"], hit["key"], hit["agent"]), (kind, key, agent))
                self.assertTrue(hit["id"])
                self.assertTrue(hit["text"].endswith(term))
        self.assertFalse(self.scan("peermeta")["items"])
        quick = registry.search_session(self.sid, "shared-prefix", local=True)["hits"]
        deep = self.scan("shared-prefix")["items"]
        self.assertEqual({(h["kind"], h["id"]) for h in quick},
                         {(h["kind"], h["id"]) for h in deep})

    def test_b5_passed_sources_that_change_are_counted(self):
        earlier = self.agent.with_name("agent-a.jsonl")
        self.write([fixture._tool_result(0, "main", "rescan marker")])
        self.write([fixture._tool_result(0, "first-agent", "rescan marker")], earlier)
        self.write([fixture._tool_result(0, "second-agent", "rescan marker")], self.agent)
        with mock.patch.object(claude, "SCAN_HITS", 1):
            cursor = ""
            for _ in range(8):
                result = self.scan("rescan marker", cursor=cursor)
                cursor = result["cursor"]
                if cursor.startswith("abc:"):
                    break
            self.assertTrue(cursor.startswith("abc:"), cursor)
            earlier.unlink()
            self.write([fixture._tool_result(0, "new-agent", "rescan marker")], earlier.with_name("agent-0.jsonl"))
            with self.path.open("ab") as f:
                f.write(json.dumps(fixture._tool_result(1, "append", "rescan marker")).encode() + b"\n")
            for _ in range(8):
                result = self.scan("rescan marker", cursor=cursor)
                cursor = result["cursor"]
                if not cursor:
                    break
            self.assertFalse(cursor)
            self.assertEqual(result["missed"], 3)  # grown, removed and new before the cursor
        self.assertEqual(len(self.scan("rescan marker")["items"]), 4)

        # Growth in the current file is read on its normal continuation.
        with mock.patch.object(claude, "SCAN_HITS", 1):
            result = self.scan("rescan marker")
            self.assertTrue(result["cursor"].startswith(":"))
            with self.path.open("ab") as f:
                f.write(json.dumps(fixture._tool_result(2, "append-current", "rescan marker")).encode() + b"\n")
            items = result["items"][:]
            for _ in range(8):
                if not result["cursor"]:
                    break
                result = self.scan("rescan marker", cursor=result["cursor"])
                items.extend(result["items"])
            self.assertEqual((result["missed"], result["cursor"]), (0, ""))
            self.assertEqual([h["step"] for h in items].count("append-current"), 1)

    def test_b7_single_record_crosses_the_hit_cap_without_byte_skip(self):
        self.agent.unlink()
        blocks = [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "cap match"}
                  for i in range(201)]
        self.write([fixture._row("user", 1, blocks)])
        first = self.scan("cap match")
        self.assertEqual((len(first["items"]), first["skipped"]), (200, 0))
        self.assertTrue(first["cursor"])
        second = self.scan("cap match", cursor=first["cursor"])
        self.assertEqual((len(second["items"]), second["skipped"], second["cursor"]), (1, 0, ""))
        self.assertEqual(len({h["id"] for r in (first, second) for h in r["items"]}), 201)

    def test_b9_lowercase_expansion_maps_to_original_code_points(self):
        for text, query, expected in [("İ" * 210 + " Yneedle " + "x" * 300, "yneedle", "Yneedle"),
                                      ("😀İ", "i\u0307", "İ")]:
            hit, = registry.search_detail({"narrative": [{"text": text}]}, query)["hits"]
            self.assertEqual([hit["snippet"][start:end] for start, end in hit["marks"]], [expected])

    def test_p25_two_slots_are_global_and_released_after_failure(self):
        entered = threading.Barrier(3)
        release = threading.Event()
        def scan(*args):
            entered.wait(5)
            release.wait(5)
            raise RuntimeError("intentional failure")
        with mock.patch.object(claude.ClaudeProvider, "scan_items", side_effect=scan):
            with concurrent.futures.ThreadPoolExecutor(2) as ex:
                one = ex.submit(registry.scan_session, "1111", "x")
                two = ex.submit(registry.scan_session, "2222", "x")
                try:
                    entered.wait(5)
                    self.assertEqual(registry.scan_session("3333", "x"), {"busy": True})
                finally:
                    release.set()
                for f in (one, two):
                    with self.assertRaisesRegex(RuntimeError, "intentional failure"):
                        f.result(5)
        self.assertNotIn("busy", self.scan("alpha"))

    def test_p25b_auggie_does_not_scan(self):
        d = registry.search_session("auggie:example", "alpha", local=True)
        self.assertEqual(d.get("deep"), False)
        self.assertIn("For Auggie sessions", d["notice"])
        with fixture.serving() as port:
            status, _, _ = _get(port, "/api/session_search?id=auggie:example&q=x&deep=1")
        self.assertEqual(status, 400)

    def test_p31_late_agent_report_does_not_move_record_key(self):
        rows = [fixture._assistant_text(1, "first reply"), fixture._assistant_text(3, "last reply")]
        self.write(rows)
        before = registry.search_session(self.sid, "reply", local=True)["hits"]
        original = claude.parse_agents
        def with_late_report(*args, **kwargs):
            result = original(*args, **kwargs)
            args[6].append(("2026-12-01T10:00:02.000Z", "late report", "abc", "", "", "handback"))
            return result
        with mock.patch.object(claude, "parse_agents", side_effect=with_late_report):
            after = registry.search_session(self.sid, "reply", local=True)["hits"]
        self.assertEqual([h["key"] for h in before], ["record-1", "record-0"])
        self.assertEqual([h["key"] for h in after], [h["key"] for h in before])
        self.assertNotEqual([h["idx"] for h in after], [h["idx"] for h in before])

    def test_b6_thinking_opens_the_exact_same_row_reply(self):
        row = fixture._row("assistant", 1, [
            {"type": "text", "text": "Earlier reply"},
            {"type": "thinking", "thinking": "thinking locator"},
            {"type": "tool_use", "name": "Grep", "id": "intervening-tool", "input": {}},
            {"type": "text", "text": "Same-row later reply"},
        ])
        self.write([row, fixture._assistant_text(2, "Wrong next row")])
        target, = registry.search_session(self.sid, "same-row", local=True)["hits"]
        hit, = self.scan("thinking locator")["items"]
        d = claude.thinking_block(str(self.path), hit["ref"], hit["key"])
        self.assertEqual(d["goto"], {"kind": "narration", "key": target["key"], "t": target["t"]})
        self.write([row, fixture._assistant_text(2, "Wrong next row")], self.agent)
        [agent_hit] = [h for h in self.scan("thinking locator")["items"] if h["agent"]]
        [agent_target] = [h for h in self.scan("same-row")["items"] if h["agent"]]
        d = claude.thinking_block(str(self.path), agent_hit["ref"], agent_hit["key"])
        self.assertEqual(d["goto"], {"agent": "abc", "step": agent_target["step"], "t": agent_target["t"]})

    def test_p33_p34_thinking_click_routes_caps_and_relocates_record(self):
        block = fixture._row("assistant", 1, [{"type": "thinking", "thinking": "seed " + "m" * 130000}])
        self.write([dict(block, uuid="thinking-key"), fixture._assistant_text(2, "visible")])
        hit, = [h for h in self.scan("seed")["items"] if not h.get("agent")]
        self.assertEqual(hit["ref"], ":0:0")
        with fixture.serving() as port:
            def get(ref=hit["ref"], key=hit["key"]):
                route = "/api/thinking?" + urlencode({"id": self.sid, "ref": ref, "key": key})
                status, body, _ = _get(port, route)
                return status, json.loads(body)
            status, d = get()
            self.assertEqual((status, d["len"], len(d["text"])), (200, 130005, 120000))
            self.assertEqual((d["goto"]["kind"], d["goto"]["key"]), ("narration", "record-1"))
            self.write([fixture._assistant_text(0, "inserted"), dict(block, uuid="thinking-key"),
                        fixture._row("user", 2, "next prompt")])
            status, d = get()
            self.assertEqual((status, d["goto"]["kind"], d["goto"]["t"]), (200, "prompt", block["timestamp"]))
            for ref in ("../x:0:0", "a:b:c", "unknown:0:0", ":99999999:0"):
                with self.subTest(ref=ref), mock.patch.object(claude, "open", wraps=open, create=True) as opened:
                    self.assertIn(get(ref, "gone")[0], (400, 404))
                    self.assertTrue(all(os.path.commonpath((self.root, str(c.args[0]))) == self.root
                                        for c in opened.call_args_list))
            self.write([fixture._assistant_text(2, "removed")])
            self.assertEqual(get(), (404, {"error": "That thinking block is no longer in this session's log."}))
        self.write([dict(block, uuid="agent-thought"), fixture._tool_use(2, "next-step", "Grep", {"pattern": "x"})], self.agent)
        d = claude.thinking_block(str(self.path), "abc:0:0", "agent-thought")
        step = claude.agent_detail(str(self.path), "abc", full=True, at="next-step")["steps"][0]
        self.assertEqual(d["goto"], {"agent": "abc", "step": step["id"], "t": step["t"]})


if __name__ == "__main__":
    unittest.main()

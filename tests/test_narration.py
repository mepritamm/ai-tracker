#!/usr/bin/env python3
"""Regression: injected skill/command/tool text lives in a USER-role message whose
content is a list of blocks (e.g. 'Base directory for this skill: …'). It must NOT
leak into the Narration panel (assistant-only) or into search."""
import json
import os
import tempfile
import unittest

from aitracker.providers.claude import (parse_session, _match_content, _match_terms, _searchable_texts,
                                         _window)

SKILL_TEXT = ("Base directory for this skill: /Users/x/.claude/skills/tracker-push\n\n"
              "# Ship ai-tracker to both remotes — a long injected skill definition.")


def _frozen_match_content(data, ql):
    """The per-needle scorer as it was before _match_terms. Never edit: it is the oracle."""
    count = 0
    user_snip = any_snip = None
    for line in data.splitlines():
        if ql not in line.lower():
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        for text, is_user in _searchable_texts(o):
            tl = text.lower()
            if ql not in tl:
                continue
            count += tl.count(ql)
            if is_user and user_snip is None:
                user_snip = _window(text, ql)
            elif any_snip is None:
                any_snip = _window(text, ql)
    return count, (user_snip or any_snip or ""), user_snip is not None


def _write(lines):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as fh:
        for o in lines:
            fh.write(json.dumps(o) + "\n")
    return path


def agent_report_rows():
    def spawn(tid, desc):
        return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid,
                "name": "Agent", "input": {"description": desc}}]}}
    def peer(aid, report=None, body="", tid="t1"):
        return {"type": "user", "isMeta": True, "origin": {"kind": "peer", "handback": True,
                "senderTaskId": aid, "name": "general-purpose", "handbackToolUseId": tid,
                "handbackReportText": report, "body": body}, "message": {"role": "user", "content": "peer notice"}}
    def note(aid, desc, text):
        return {"type": "user", "message": {"role": "user", "content":
                '<task-notification><task-id>%s</task-id><summary>%s</summary><result>%s</result></task-notification>' % (aid, desc, text)}}
    def result(aid, tid, text, handback=None):
        return {"type": "user", "toolUseResult": {"status": "completed", "agentId": aid,
                "agentType": "general-purpose", "handbackReport": handback,
                "content": [{"type": "text", "text": text}]}, "message": {"role": "user", "content":
                [{"type": "tool_result", "tool_use_id": tid, "content": text}]}}
    pointer = 'This agent\'s report was delivered to you as a message from "a"'
    return [
        {"type": "user", "cwd": "/x", "message": {"role": "user", "content": "request"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "own reply"}]}},
        spawn("t1", "first agent"), spawn("t2", "second agent"),
        peer("a", "alpha report"), peer("b", body="[Subagent hand-back]\nbeta report"),
        note("c", 'Agent "third agent" finished', "gamma report"),
        note("c", 'Agent "third agent" finished', pointer), note("shell", "Shell finished", "shell output"),
        result("d", "t2", "delta report"), result("e", "t2", pointer),
        {"type": "queue-operation", "operation": "enqueue", "content": "alpha report"},
        {"type": "api-request-blob", "origin": {"kind": "peer", "handback": True, "senderTaskId": "a", "handbackReportText": "alpha report"},
         "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "SubagentHandback", "input": {"message": "alpha report"}}]}},
    ]


class TestAgentReports(unittest.TestCase):
    def test_queued_agent_reports_and_resumed_dedup(self):
        def attachment(aid, text):
            return {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                    "timestamp": "2026-01-01T00:00:01Z", "origin": {"kind": "peer", "handback": True,
                    "senderTaskId": aid, "handbackReportText": text}}}
        note = {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "task-notification",
                "prompt": '<task-notification><task-id>b</task-id><summary>Agent "beta" finished</summary><result>notification text</result></task-notification>'}}
        rows = [attachment("a", "one"), attachment("a", "two"), attachment("a", "three"),
                attachment("a", "one"), note]
        p = _write(rows)
        self.addCleanup(os.unlink, p)
        reports = [n for n in parse_session(p)["narrative"] if n.get("from_agent")]
        self.assertEqual([n["text"] for n in reports], ["notification text", "three", "two", "one"])
        self.assertEqual([n["from_agent"]["via"] for n in reports], ["notification", "handback", "handback", "handback"])
        self.assertEqual(reports[-1]["t"], "2026-01-01T00:00:01Z")

    def test_resumed_reports_with_same_long_prefix_remain_distinct(self):
        prefix = "x" * 2000
        rows = [{"type": "user", "isMeta": True, "origin": {"kind": "peer", "handback": True,
                 "senderTaskId": "a", "handbackReportText": prefix + suffix},
                 "message": {"role": "user", "content": "notice"}} for suffix in ("one", "two", "three")]
        p = _write(rows); self.addCleanup(os.unlink, p)
        self.assertEqual([n["text"] for n in parse_session(p)["narrative"] if n.get("from_agent")],
                         [prefix + "three", prefix + "two", prefix + "one"])

    def test_dict_handback_result(self):
        rows = agent_report_rows()[:4]
        rows.append({"type": "user", "toolUseResult": {"status": "completed", "agentId": "a",
                     "handbackReport": {"text": "dict report", "toolUseId": "t1"},
                     "content": [{"type": "text", "text": "The report was delivered to you as a message from an agent"}]},
                     "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}})
        p = _write(rows); self.addCleanup(os.unlink, p)
        self.assertEqual([n["text"] for n in parse_session(p)["narrative"] if n.get("from_agent")], ["dict report"])

    def test_agent_result_without_id_keeps_narration_but_not_search(self):
        result = {"type": "user", "toolUseResult": {"status": "completed", "handbackReport": "unidentified report"},
                  "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}}
        p = _write(agent_report_rows()[:4] + [result]); self.addCleanup(os.unlink, p)
        self.assertEqual([n["text"] for n in parse_session(p)["narrative"] if n.get("from_agent")], ["unidentified report"])
        self.assertEqual(_match_content(json.dumps(result), "unidentified report")[0], 0)

    def test_report_search_is_not_user_prompt(self):
        rows = [{"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                 "origin": {"kind": "peer", "handback": True, "senderTaskId": "a", "handbackReportText": "attachmentuniqueword"}}},
                {"type": "user", "isMeta": True, "origin": {"kind": "peer", "handback": True,
                 "senderTaskId": "a", "handbackReportText": "peeruniqueword"},
                 "message": {"role": "user", "content": "peeruniqueword"}},
                {"type": "user", "toolUseResult": {"status": "completed", "agentId": "a", "handbackReport": {"text": "resultuniqueword"}},
                 "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}}]
        data = "\n".join(json.dumps(row) for row in rows)
        for word in ("attachmentuniqueword", "peeruniqueword", "resultuniqueword"):
            count, _, is_user = _match_content(data, word)
            self.assertEqual((count, is_user), (1, False), word)

    def test_agent_reports_land_in_narration(self):
        p = _write(agent_report_rows())
        self.addCleanup(os.unlink, p)
        d = parse_session(p)
        reports = {n["text"]: n["from_agent"] for n in d["narrative"] if n.get("from_agent")}
        self.assertEqual(set(reports), {"alpha report", "beta report", "gamma report", "delta report"})
        self.assertEqual(reports["alpha report"], {"aid": "a", "name": "general-purpose", "desc": "first agent", "via": "handback"})
        self.assertEqual(reports["beta report"]["via"], "handback")
        self.assertEqual(reports["gamma report"]["desc"], "third agent")
        self.assertEqual(reports["delta report"]["via"], "result")
        self.assertEqual([r["text"] for r in d["requests"]], ["request"])
        self.assertEqual(d["message"], "own reply")
        from aitracker.registry import search_detail
        self.assertEqual(search_detail(d, "gamma report")["total"], 1)

    def test_agent_report_dedup_and_resumed_agent(self):
        rows = agent_report_rows()[:4]
        rows += [{"type": "user", "isMeta": True, "origin": {"kind": "peer", "handback": True,
                   "senderTaskId": "a", "handbackReportText": text}, "message": {"role": "user", "content": "notice"}}
                 for text in ("same report", "new report")]
        rows += [{"type": "user", "toolUseResult": {"status": "completed", "agentId": "a", "handbackReport": "same report"},
                  "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}}]
        p = _write(rows)
        self.addCleanup(os.unlink, p)
        self.assertEqual([n["text"] for n in parse_session(p)["narrative"] if n.get("from_agent")], ["new report", "same report"])


class TestNarrationExcludesInjectedContent(unittest.TestCase):
    def setUp(self):
        # a real user prompt (string), an injected skill block (user + list),
        # and one genuine assistant reply.
        self.path = _write([
            {"type": "user", "cwd": "/x", "gitBranch": "main",
             "message": {"role": "user", "content": "do the tracker-push"}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "text", "text": SKILL_TEXT}]}},
            {"type": "assistant", "timestamp": "2026-06-22T10:00:00Z",
             "message": {"content": [
                 {"type": "text", "text": "On it — pushing to both remotes now."}]}},
        ])

    def tearDown(self):
        os.unlink(self.path)

    def test_skill_text_not_in_narration(self):
        d = parse_session(self.path)
        joined = " ".join(n["text"] for n in d["narrative"])
        self.assertNotIn("Base directory for this skill", joined)
        self.assertIn("pushing to both remotes", joined)          # the real reply is kept

    def test_skill_text_not_searchable(self):
        # the injected block must not be a searchable segment
        for line in open(self.path):
            o = json.loads(line)
            segs = list(_searchable_texts(o))
            self.assertFalse(any("Base directory for this skill" in t for t, _ in segs),
                             "skill injection leaked into search segments")

    def test_real_prompt_still_a_request(self):
        d = parse_session(self.path)
        self.assertIn("do the tracker-push", [r["text"] for r in d["requests"]])


class MatchTermsTest(unittest.TestCase):
    @staticmethod
    def user(text):
        return json.dumps({"type": "user", "message": {"role": "user", "content": text}}, ensure_ascii=False)

    @staticmethod
    def assistant(*blocks):
        return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}},
                          ensure_ascii=False)

    def setUp(self):
        self.data = "\n".join([
            self.assistant({"type": "text", "text": "Alpha from the assistant, omega alpha"},
                           {"type": "tool_use", "input": {"command": "echo alpha", "description": "say \"quoted\""}}),
            self.user("please run ALPHA omega now"),
            self.user("alpha again"),
            self.user("split\u2028alpha omega"),                       # raw U+2028 splits the record
            json.dumps({"type": "system", "message": {"role": "system", "content": "alpha boilerplate"}}),
            '{"type": "user", alpha broken json',
            '["alpha", "omega"]',                                      # valid JSON, not a record
        ])

    def test_match_terms_equals_match_content(self):
        needles = ["alpha", "omega", "alpha omega", "omega alpha", "quoted", '"quoted"', '\\"', "echo",
                   "split", "missing", "a", "boilerplate"]
        records = "\n".join(self.data.split("\n")[:-1])               # the old scorer raised on a non-record
        expected = [_frozen_match_content(records, n) for n in needles]
        self.assertEqual(expected, _match_terms(self.data, needles))
        self.assertEqual(expected, [_match_content(self.data, n) for n in needles])

    def test_match_terms_goldens(self):
        alpha, phrase, quoted, missing = _match_terms(self.data, ["alpha", "alpha omega", "quoted", "missing"])
        self.assertEqual((5, "please run ALPHA omega now", True), alpha)     # user prompt beats the earlier reply
        self.assertEqual((1, "please run ALPHA omega now", True), phrase)
        self.assertEqual((1, 'say "quoted"', False), quoted)
        self.assertEqual((0, "", False), missing)


if __name__ == "__main__":
    unittest.main()


class TestNarrationUnbounded(unittest.TestCase):
    """Providers emit the FULL narration (newest-first). Pagination — bounding the
    per-poll payload — is the route's job (see TestNarrationPagination), not a
    provider cap. Real sessions have hundreds of entries and none are dropped."""

    def _session(self, n_replies):
        lines = [{"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}}]
        for k in range(n_replies):
            lines.append({"type": "assistant", "timestamp": "2026-06-22T10:00:%02dZ" % (k % 60),
                          "message": {"content": [{"type": "text", "text": "reply number %d" % k}]}})
        return _write(lines)

    def test_all_kept_newest_first(self):
        p = self._session(200)
        d = parse_session(p); os.unlink(p)
        self.assertEqual(len(d["narrative"]), 200)               # uncapped
        self.assertEqual(d["narrative"][0]["text"], "reply number 199")   # newest first
        self.assertEqual(d["narrative"][-1]["text"], "reply number 0")    # oldest last


class TestQueuedPrompts(unittest.TestCase):
    """A prompt typed while Claude is busy is logged as a `type:attachment` /
    `queued_command` line with NO `message` key. It must reach requests and search."""

    def _att(self, ts, prompt, mode="prompt", kind="human"):
        return {"type": "attachment", "timestamp": ts, "uuid": "u-" + ts, "isSidechain": False,
                "attachment": {"type": "queued_command", "commandMode": mode,
                               "origin": {"kind": kind}, "humanTurn": kind == "human",
                               "prompt": prompt, "timestamp": ts,
                               "source_uuid": "s-" + ts, "delivery_id": "d-" + ts}}

    def setUp(self):
        self.t_only = "2026-06-22T10:00:01.000Z"
        self.path = _write([
            {"type": "user", "cwd": "/x", "timestamp": "2026-06-22T10:00:00.000Z",
             "message": {"role": "user", "content": "start the work"}},
            self._att(self.t_only, "QUEUED-ONLY also check the docs"),
            self._att("2026-06-22T10:00:02.000Z", "QUEUED-ECHO then run tests"),
            {"type": "user", "timestamp": "2026-06-22T10:00:03.000Z", "promptSource": "queued",
             "message": {"role": "user", "content": "QUEUED-ECHO then run tests"}},
            self._att("2026-06-22T10:00:04.000Z",
                      "<task-notification>\n<task-id>a1</task-id>\n</task-notification>",
                      mode="task-notification", kind="task-notification"),
            self._att("2026-06-22T10:00:05.000Z", "AGENT-DONE build finished", mode="task-notification"),
            self._att("2026-06-22T10:00:06.000Z", "PEER-HANDBACK report", kind="peer"),
            self._att("2026-06-22T10:00:06.500Z", "<local-command-stdout>FILTERED-WRAPPER</local-command-stdout>"),
            self._att("2026-06-22T10:00:07.000Z",
                      [{"type": "text", "text": "QUEUED-LIST look here"}, {"type": "image", "source": {}}]),
            {"type": "assistant", "timestamp": "2026-06-22T10:00:08.000Z",
             "message": {"content": [{"type": "text", "text": "ok"}]}},
        ])
        self.d = parse_session(self.path)
        self.texts = [r["text"] for r in self.d["requests"]]

    def tearDown(self):
        os.unlink(self.path)

    def test_queued_prompt_without_echo_is_a_request(self):
        self.assertEqual(self.texts.count("QUEUED-ONLY also check the docs"), 1)
        r = [r for r in self.d["requests"] if r["text"].startswith("QUEUED-ONLY")][0]
        self.assertEqual(r["t"], self.t_only)

    def test_same_text_queued_twice_is_two_requests(self):
        # an attachment prompt and a later identical promptSource=queued user line are two
        # genuine prompts (real logs never emit both shapes for one prompt): no text dedupe
        self.assertEqual(self.texts.count("QUEUED-ECHO then run tests"), 2)

    def test_task_notification_queued_is_not_a_request(self):
        for t in self.texts:
            for bad in ("task-notification", "AGENT-DONE", "PEER-HANDBACK", "FILTERED-WRAPPER"):
                self.assertNotIn(bad, t)

    def test_list_shaped_queued_prompt(self):
        self.assertIn("QUEUED-LIST look here", self.texts)

    def test_queued_prompt_is_searchable(self):
        res = _match_content(open(self.path).read(), "queued-only")
        self.assertEqual(res[0], 1)
        self.assertIs(res[2], True)

    def test_narrative_unchanged(self):
        self.assertEqual(len(self.d["narrative"]), 1)

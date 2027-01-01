"""Self-check suite for bob — the former in-file _selfcheck, as stdlib unittest.

Run: python -m unittest discover -s tests   (or: make check)
"""
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from bob import config, term_vt, tunnel
from bob.config import LIVE_WINDOW
from bob.util import _short_title, _window, _git_branch, push_when, path_ref
from bob.store import load_flags, save_flags, load_titles, load_tasks, load_notes, save_notes, _save_json
from bob.registry import parse_any, all_sessions
from bob.providers.claude import (
    parse_session, parse_agents, parse_shells, _match_content, _active_mtime,
    file_diffs, command_output, shell_output, agent_detail, _redirect_log,
    list_sessions, child_agent_sessions, _agent_group, _pick_parent, _mtime_and_bg, _tail_fields,
    _is_bg_agent, _tail_scan, first_route)
from bob.providers.auggie import (
    list_auggie, parse_auggie, search_auggie, _AUGGIE_LIST_CACHE, _auggie_state, _auggie_fail_cmd)
from bob.providers.augment_ext import AugmentVscodeProvider


def _run():
    import tempfile
    rows = [
        {"type": "user", "cwd": "/x/proj", "gitBranch": "main", "version": "1.0",
         "message": {"role": "user", "content": "build the thing"}},
        # a slash-command invocation is a <command-...> wrapper STRING → shows as the "/foo args" typed
        {"type": "user", "message": {"role": "user", "content":
            "<command-message>smasher-gap</command-message>\n<command-name>/smasher-gap</command-name>\n<command-args>fix the parser bug</command-args>"}},
        # non-command <...> noise (task-notification, system-reminder) has no <command-name> → excluded
        {"type": "user", "message": {"role": "user", "content":
            "<task-notification>\n<task-id>abc</task-id>\n</task-notification>"}},
        # a real typed prompt with a pasted image → content is a LIST of blocks; must be captured
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "image", "source": {}},
            {"type": "text", "text": "fix the parser"}]}},
        # a slash-command/skill expansion is a separate user message tagged isMeta → NOT a prompt
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": [
            {"type": "text", "text": "Base directory for this skill: /x/skills/foo"}]}},
        # isMeta system notices arrive as a plain STRING too (skill reload, /context) → NOT a prompt
        {"type": "user", "isMeta": True,
         "message": {"role": "user", "content": "Skill /foo is already loaded above; instructions unchanged."}},
        # "effort" is a TOP-LEVEL field of the record, a sibling of "message" -- never nested
        # inside it (confirmed against a real ~/.claude/projects/*/*.jsonl transcript).
        {"type": "assistant", "timestamp": "2026-06-22T10:00:00.000Z", "effort": "high",
         "message": {"usage": {"input_tokens": 100, "output_tokens": 20}, "model": "claude-opus-5-5",
                     "content": [
                         {"type": "text", "text": "starting"},
                         {"type": "tool_use", "name": "TodoWrite",
                          "input": {"todos": [
                              {"content": "a", "status": "completed", "activeForm": "doing a"},
                              {"content": "b", "status": "in_progress", "activeForm": "doing b"}]}},
                         {"type": "tool_use", "name": "Write", "input": {"file_path": "/x/proj/foo.py", "content": "line1\nline2\n"}},
                         {"type": "tool_use", "name": "Edit", "input": {"file_path": "/x/proj/foo.py", "old_string": "line1", "new_string": "LINE1"}},
                         {"type": "tool_use", "name": "Read", "input": {"file_path": "/x/proj/bar.py"}},
                         {"type": "tool_use", "id": "t1", "name": "Bash",
                          "input": {"command": "pytest -q"}},
                         {"type": "tool_use", "id": "t2", "name": "Bash",
                          "input": {"command": "git commit -m \"add foo\""}}]}},
        # a second assistant turn with a DIFFERENT top-level effort -- proves last-value-wins,
        # same as "model". Empty usage/content so it doesn't disturb any other assertion below.
        {"type": "assistant", "timestamp": "2026-06-22T10:00:05.000Z", "effort": "low",
         "message": {}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "boom"}]}},
        {"type": "api-request-route", "provider": "anthropic", "credential": "login"},
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
        f.write("garbage not json\n")  # must be skipped, not crash
        path = f.name
    assert first_route(path)["provider"] == "anthropic"
    d = parse_session(path)
    assert d['parse_error'] == {'line': len(rows) + 1, 'parsed_before': len(rows)}, d['parse_error']
    # cost: the fixture's one usage block, priced at opus-5-5 list (100 in * $4 + 20 out * $20, per MTok)
    assert abs(d["cost"]["total_usd"] - 0.0008) < 1e-9 and d["cost"]["agents_usd"] is None, d["cost"]
    df = file_diffs(path, "/x/proj/foo.py")  # before unlink — reads the file again
    co = command_output(path, "t1")
    os.unlink(path)
    c = d["counts"]
    assert len(d["todos"]) == 2 and c["done"] == 1, d["todos"]
    assert d["files"][0]["path"] == "/x/proj/foo.py" and d["files"][0]["ops"] == 2, d["files"]
    assert d["files"][0]["created"] is True, "Write should mark created"
    assert d["files"][0]["ref"] == path_ref(os.path.basename(path)[:-6], "file", "/x/proj/foo.py"), \
        "deep-link ref is session-salted and never the path"
    # per-file diffs reconstructed from the transcript (Write content, Edit old/new)
    assert len(df) == 2 and df[0]["kind"] == "created" and df[1]["kind"] == "edited", df
    assert "+line1" in df[0]["diff"], df[0]["diff"]
    assert "-line1" in df[1]["diff"] and "+LINE1" in df[1]["diff"], df[1]["diff"]
    # command output fetched on click: command text + its (failed) result output
    assert co["cmd"] == "pytest -q" and co["ok"] is False and "boom" in co["out"], co
    assert c["created"] == 1 and c["read"] == 1, c
    assert d["commits"][0]["msg"] == "add foo", d["commits"]
    assert c["tests"] == 1 and c["tests_failed"] == 1, "failed pytest via is_error link"
    # string prompt + slash-command + list-form prompt captured; task-notification, isMeta expansion, tool_result excluded
    assert [r["text"] for r in d["requests"]] == \
        ["build the thing", "/smasher-gap fix the parser bug", "fix the parser"], d["requests"]
    assert d["tokens"]["in"] == 100
    # context occupancy: the ONE usage block's input_tokens (no cache fields in this fixture) —
    # Claude's JSONL never states a context-window size, so limit/pct stay honestly None.
    assert d["context"] == {"current": 100, "limit": None, "pct": None}, d["context"]
    assert [n["text"] for n in d["narrative"]] == ["starting"], d["narrative"]
    ov = d["overview"]
    assert ov["goal"] == "fix the parser", ov  # goal = latest prompt (now incl. list-form)
    assert ov["now"] == "▶ doing b", ov
    assert "ouched 1 file(s) (foo.py)" in ov["sofar"], ov
    assert "ran 2 command(s)" in ov["sofar"] and "1 commit" in ov["sofar"], ov
    assert ov["commits"] == ["add foo"], ov
    assert d["meta"]["title"] == "Build the thing", d["meta"].get("title")
    # reasoning effort: last non-empty top-level "effort" wins, exactly like "model" —
    # the fixture's two assistant turns carry "high" then "low".
    assert d["meta"]["effort"] == "low", d["meta"].get("effort")

    # short-title derivation: strips filler, shortens, keeps it readable
    assert _short_title("Can you create a HTML tracker where I paste the session id and track it") \
        == "Create a HTML tracker where I paste the…", _short_title("Can you create a HTML tracker where I paste the session id and track it")
    assert _short_title("I want you to implement the create_contact tool") \
        == "Implement the create_contact tool", _short_title("I want you to implement the create_contact tool")

    # background-agent detection: agent files under <session-id>/ keep it "live"
    import tempfile as _tf
    sdir = _tf.mkdtemp()
    spath = os.path.join(sdir, "sess.jsonl")
    with open(spath, "w") as f:
        f.write(json.dumps({"type": "user", "cwd": "/x",
                            "message": {"role": "user", "content": "go"}}) + "\n")
    adir = os.path.join(sdir, "sess", "subagents", "workflows", "wf_abc123")
    os.makedirs(adir)
    with open(os.path.join(adir, "agent-deadbeef00.jsonl"), "w") as f:
        f.write(json.dumps({"type": "user", "timestamp": "2026-06-22T10:00:00Z",
                            "message": {"role": "user", "content": "Audit the auth module"}}) + "\n")
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:01:00Z",
                            "message": {"content": [
            {"type": "text", "text": "Scanning auth.py for issues"},
            {"type": "tool_use", "name": "Read", "input": {}},
            {"type": "tool_use", "name": "Edit",
             "input": {"file_path": "/x/.worktrees/wt/auth.py",
                       "old_string": "a", "new_string": "b"}}]}}) + "\n")
    ags, newest, afiles, aprs, apst = parse_agents(spath)
    assert len(ags) == 1 and ags[0]["task"] == "Audit the auth module", ags
    assert ags[0]["last"] == "Scanning auth.py for issues" and ags[0]["tools"] == 2, ags
    assert ags[0]["wf"] == "wf_abc123", ags
    assert "/x/.worktrees/wt/auth.py" in afiles, afiles         # agent file edit captured
    assert _active_mtime(spath) >= os.path.getmtime(spath)
    # a live in-transcript agent -> bg count so the sidebar can badge it (no separate agent session)
    mt_bg, bg_n = _mtime_and_bg(spath)
    assert bg_n == 1 and mt_bg == _active_mtime(spath), (bg_n, mt_bg)
    ds = parse_session(spath)
    # no assistant record in THIS session's own transcript carries "effort" at all (only its
    # subagent file does, and that's a separate transcript) -- absent, not a crash or a fake "".
    assert "effort" not in ds["meta"], ds["meta"]
    assert len(ds["agents_bg"]) == 1 and "background agent" in ds["overview"]["now"], ds["overview"]["now"]
    afile = next((x for x in ds["files"] if x["path"] == "/x/.worktrees/wt/auth.py"), None)
    assert afile and afile.get("agent"), "agent-edited file must surface in files, tagged"  # the gap
    # a file BOTH the main session and an agent touch must STILL carry the 🤖 marker
    # ("created OR updated by the agent") — not only files the main session never touched.
    with open(spath, "a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Write", "input": {"file_path": "/x/shared.py"}}]}}) + "\n")
    with open(os.path.join(adir, "agent-deadbeef00.jsonl"), "a") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:02:00Z", "message": {"content": [
            {"type": "tool_use", "name": "Edit",
             "input": {"file_path": "/x/shared.py", "old_string": "a", "new_string": "b"}}]}}) + "\n")
    shared = next((x for x in parse_session(spath)["files"] if x["path"] == "/x/shared.py"), None)
    assert shared and shared.get("agent"), "a file touched by BOTH main and an agent stays tagged 🤖"  # the fix

    # a PR a BACKGROUND AGENT opens (gh pr create in the subagent) is attributed to the session,
    # tagged 🤖, and its merge state surfaces — else agent-generated PRs vanish (the flagged gap).
    with open(os.path.join(adir, "agent-deadbeef00.jsonl"), "a") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:03:00Z", "message": {"content": [
            {"type": "tool_use", "id": "aprc", "name": "Bash", "input": {"command": "gh pr create --fill"}}]}}) + "\n")
        f.write(json.dumps({"type": "user", "timestamp": "2026-06-22T10:03:30Z", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "aprc",
             "content": "https://github.com/acme/app/pull/77"}]}}) + "\n")
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:04:00Z", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "x",
             "content": "abc Merge pull request #77 from acme/feat"}]}}) + "\n")
    apr = next((x for x in parse_session(spath)["prs"] if x["num"] == "77"), None)
    assert apr and apr["created"] and apr.get("agent"), "agent-opened PR must surface, tagged 🤖"  # the gap
    assert apr["state"] == "merged", "the agent PR's merge state must surface too"

    # published artifacts (artifacts-MCP tool_results) surface as detail["artifacts"]: main + subagent
    # transcripts, deduped by slug (latest title wins), newest first; errors / read-only tools excluded.
    adir2 = _tf.mkdtemp()
    apath = os.path.join(adir2, "arts.jsonl")
    def _art_res(tid, ts_, slug, title, url):
        return {"type": "user", "timestamp": ts_, "message": {"content": [{
            "type": "tool_result", "tool_use_id": tid,
            "content": [{"type": "text", "text": json.dumps({"slug": slug, "title": title, "url": url})}]}]}}
    def _art_use(tid, ts_, name):
        return {"type": "assistant", "timestamp": ts_, "message": {"content": [
            {"type": "tool_use", "id": tid, "name": name, "input": {}}]}}
    _pf = "mcp__claude-artifacts__publish_files"
    with open(apath, "w") as f:
        for o in (_art_use("a1", "2026-06-22T10:00:00Z", _pf),
                  _art_res("a1", "2026-06-22T10:00:01Z", "slug-a", "Old title", "https://claude.ai/artifact/aaa"),
                  _art_use("a2", "2026-06-22T10:05:00Z", _pf),
                  _art_res("a2", "2026-06-22T10:05:01Z", "slug-a", "New title", "https://claude.ai/artifact/aaa"),
                  _art_use("a3", "2026-06-22T10:06:00Z", _pf),
                  {"type": "user", "timestamp": "2026-06-22T10:06:01Z", "message": {"content": [{
                      "type": "tool_result", "tool_use_id": "a3", "is_error": True,
                      "content": [{"type": "text", "text": "Error: boom"}]}]}},
                  _art_use("a4", "2026-06-22T10:07:00Z", "mcp__claude-artifacts__read_artifact"),
                  _art_res("a4", "2026-06-22T10:07:01Z", "slug-r", "Read only", "https://claude.ai/artifact/rrr")):
            f.write(json.dumps(o) + "\n")
    asub = os.path.join(adir2, "arts", "subagents")
    os.makedirs(asub)
    with open(os.path.join(asub, "agent-art00001.jsonl"), "w") as f:
        for o in (_art_use("s1", "2026-06-22T10:09:00Z", _pf),
                  _art_res("s1", "2026-06-22T10:09:01Z", "slug-b", "Sub agent page", "https://claude.ai/artifact/bbb")):
            f.write(json.dumps(o) + "\n")
    for _n, _ts, _t in (("2", "2026-06-22T10:11:00Z", "D1"), ("3", "2026-06-22T10:12:00Z", "a\nb")):
        with open(os.path.join(asub, "agent-art0000%s.jsonl" % _n), "w") as f:       # one slug, two subagents
            for o in (_art_use("d" + _n, _ts, _pf), _art_res("d" + _n, _ts, "slug-d", _t, "https://claude.ai/artifact/ddd")):
                f.write(json.dumps(o) + "\n")
    with open(os.path.join(asub, "agent-art00004.jsonl"), "w") as f:                 # non-str updated_at, no timestamp
        f.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "e1", "content": [
            {"type": "text", "text": json.dumps({"slug": "slug-e", "title": "E", "url": "https://claude.ai/artifact/eee", "updated_at": 123})}]}]}}) + "\n")
    arts_out = parse_session(apath)["artifacts"]
    _bs = {a["slug"]: a for a in arts_out}
    assert [a["slug"] for a in arts_out].count("slug-d") == 1 and _bs["slug-d"]["title"] == "a b", arts_out   # F3 dedupe, F1 whitespace
    arts_out = [a for a in arts_out if a["slug"] in ("slug-b", "slug-a")]
    assert [a["slug"] for a in arts_out] == ["slug-b", "slug-a"], arts_out   # newest first, agent transcript scanned
    assert arts_out[1]["title"] == "New title" and arts_out[1]["url"] == "https://claude.ai/artifact/aaa", arts_out
    assert set(arts_out[0]) == {"slug", "title", "url", "at"}, arts_out

    # A successful edit_version result has the real publish shape: one text block
    # whose JSON carries top-level slug/title/url among many other keys. Keys from
    # a real result on disk; every value here invented.
    ev_payload = {"appliedOver": "1000-aaaa", "contract": "0.0.0", "favicon": "",
                  "folder_audience": "owner", "history": ["1001-bbbb", "1000-aaaa"],
                  "icon": "Shapes", "minContract": "0.0.0", "own_file_count": 1,
                  "preferredContract": "0.2.100", "read": "owner", "seq": 2,
                  "slug": "slug-ev", "title": "Edited page",
                  "updated_at": "2026-06-22T10:13:00Z",
                  "url": "https://claude.ai/artifact/eeee", "version": "1001-bbbb",
                  "wake": {"reason": "no_address", "state": "not_armed"}}
    with open(apath, "a") as f:
        for o in (_art_use("ev1", "2026-06-22T10:13:00Z", "mcp__claude-artifacts__edit_version"),
                  {"type": "user", "timestamp": "2026-06-22T10:13:01Z", "message": {"content": [{
                      "type": "tool_result", "tool_use_id": "ev1",
                      "content": [{"type": "text", "text": json.dumps(ev_payload)}]}]}}):
            f.write(json.dumps(o) + "\n")
    _ev = next(a for a in parse_session(apath)["artifacts"] if a["slug"] == "slug-ev")
    assert _ev["title"] == "Edited page" and _ev["url"] == "https://claude.ai/artifact/eeee", _ev

    # declare_capabilities creates no artifact, so a publish-shaped result from it
    # must not be counted as one.
    with open(apath, "a") as f:
        for o in (_art_use("dc1", "2026-06-22T10:14:00Z", "mcp__claude-artifacts__declare_capabilities"),
                  _art_res("dc1", "2026-06-22T10:14:01Z", "slug-dc", "Declared", "https://claude.ai/artifact/cap")):
            f.write(json.dumps(o) + "\n")
    assert not any(a["slug"] == "slug-dc" for a in parse_session(apath)["artifacts"])

    # heartbeat: a main transcript + an agent transcript, each with one message split over two
    # lines sharing a message.id (a usage block on both). Main row == `tokens`; the agent counts once.
    hdir = _tf.mkdtemp()
    hpath = os.path.join(hdir, "hbs.jsonl")
    _hu = {"input_tokens": 10, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 5,
           "output_tokens": 7}
    with open(hpath, "w") as f:
        for ts_, blk in (("2026-06-22T10:00:00Z", {"type": "text", "text": "hi"}),
                         ("2026-06-22T10:00:01Z", {"type": "tool_use", "id": "hb1", "name": "Bash",
                                                    "input": {"command": "ls"}})):
            f.write(json.dumps({"type": "assistant", "timestamp": ts_, "message": {
                "id": "m1", "usage": _hu, "model": "claude-opus-4-7", "content": [blk]}}) + "\n")
        f.write(json.dumps({"type": "user", "timestamp": "2026-06-22T10:00:05Z", "message": {
            "role": "user", "content": [{"type": "tool_result", "tool_use_id": "hb1", "content": "ok"}]}}) + "\n")
    hadir = os.path.join(hdir, "hbs", "subagents")
    os.makedirs(hadir)
    with open(os.path.join(hadir, "agent-hbagent01.jsonl"), "w") as f:
        f.write(json.dumps({"type": "user", "timestamp": "2026-06-22T10:00:02Z",
                            "message": {"role": "user", "content": "Check the thing"}}) + "\n")
        for ts_ in ("2026-06-22T10:00:03Z", "2026-06-22T10:00:04Z"):
            f.write(json.dumps({"type": "assistant", "timestamp": ts_, "message": {
                "id": "am1", "usage": _hu, "model": "claude-haiku-4-5",
                "content": [{"type": "text", "text": "working"}]}}) + "\n")
    hd = parse_session(hpath)
    hh = hd["heartbeat"]
    assert hd["tokens"] == {"in": 115, "out": 7}, hd["tokens"]
    mrow = next(r for r in hh["by_agent"]["rows"] if r["aid"] == "")
    assert (mrow["out"], mrow["fresh"] + mrow["cache"]) == (7, 115), mrow            # main row == tokens
    arow = next(r for r in hh["by_agent"]["rows"] if r["aid"] == "hbagent01")
    assert (arow["out"], arow["fresh"] + arow["cache"], arow["label"]) == (7, 115, "Check the thing"), arow
    assert hh["total"]["out"] == 14 and hh["agents_n"] == 1, hh["total"]
    # the Agent call's short description (toolUseResult on the main transcript) labels the row, not the prompt
    with open(hpath, "a") as f:
        f.write(json.dumps({"type": "user", "timestamp": "2026-06-22T10:00:06Z", "toolUseResult": {
            "agentId": "hbagent01", "description": "Plan review"}, "message": {
            "role": "user", "content": [{"type": "tool_result", "tool_use_id": "hb2", "content": "ok"}]}}) + "\n")
    arow2 = next(r for r in parse_session(hpath)["heartbeat"]["by_agent"]["rows"] if r["aid"] == "hbagent01")
    assert arow2["label"] == "Plan review", arow2
    assert hh["by_tool"]["rows"][0]["name"] == "Bash" and hh["by_tool"]["rows"][0]["busy_ms"] == 4000, hh["by_tool"]

    # live window: activity within 5 min counts as live; older does not
    af = os.path.join(adir, "agent-deadbeef00.jsonl")
    os.utime(af, (time.time() - 200, time.time() - 200))
    assert parse_agents(spath)[0][0]["running"] is True, "200s ago should still be live"
    os.utime(af, (time.time() - 400, time.time() - 400))
    assert parse_agents(spath)[0][0]["running"] is False, "400s ago should be stale"
    assert parse_agents(spath)[0][0]["aid"] == "deadbeef00", "agent detail id"
    # agent-map fields ride every row: no sidecar -> root (parent "", depth 1); stale + no stop marker -> done
    _r0 = parse_agents(spath)[0][0]
    assert _r0["parent"] == "" and _r0["depth"] == 1 and _r0["state"] == "done", _r0
    assert _r0["waiting_on"] == [], _r0

    # agent_detail returns the FULL prompt (multi-paragraph, un-truncated) — the card blurb
    # collapses to 160 chars, but the click-through detail must not lose the message.
    longtask = "Map the pipeline.\n\n" + "x" * 400 + "\n\nStop before any push."
    adir2 = os.path.join(sdir, "sess", "subagents", "workflows", "wf_full")
    os.makedirs(adir2)
    with open(os.path.join(adir2, "agent-cafebabe00.jsonl"), "w") as f:
        f.write(json.dumps({"type": "user", "timestamp": "2026-06-22T10:00:00Z",
                            "message": {"role": "user", "content": longtask}}) + "\n")
    det = agent_detail(spath, "cafebabe00")
    assert det["task"] == longtask, "detail task must be full & keep paragraph breaks"

    _live_dir0, config.LIVE_SESSIONS_DIR = config.LIVE_SESSIONS_DIR, os.path.join(sdir, "no-live-dir")  # unknown host = no gate
    # background shells: launch + result naming id/output file; live .output -> running
    outp = os.path.join(sdir, "srv.output")
    with open(outp, "w") as f:
        f.write("booting\nlistening on :8765\n")
    with open(spath, "a") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:01:00Z", "message": {"content": [
            {"type": "tool_use", "id": "bgL", "name": "Bash",
             "input": {"command": "python srv.py", "description": "Serve fixtures", "run_in_background": True}}]}}) + "\n")
        f.write(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "bgL",
             "content": "Command running in background with ID: abcd1234. Output is being written to: %s. You will be notified." % outp}]}}) + "\n")
    shls = parse_shells(spath)
    assert len(shls) == 1 and shls[0]["id"] == "abcd1234" and shls[0]["desc"] == "Serve fixtures", shls
    assert shls[0]["last"] == "listening on :8765" and shls[0]["running"] is True, shls
    so = shell_output(spath, "abcd1234")
    assert so["cmd"] == "python srv.py" and "listening on :8765" in so["out"] and so["running"] is True, so
    # running until a <task-notification> for that id arrives — NOT output-file mtime
    os.utime(outp, (time.time() - 400, time.time() - 400))
    assert parse_shells(spath)[0]["running"] is True, "stale output file alone must NOT mark it done"
    with open(spath, "a") as f:
        f.write(json.dumps({"type": "user", "message": {"role": "user",
                "content": "<task-notification>\n<task-id>abcd1234</task-id>\n</task-notification>"}}) + "\n")
    assert parse_shells(spath)[0]["running"] is False, "task-notification -> done"
    # a shell launched INSIDE a sub-agent is listed with its owner (default host_start = today's rule)
    sbg = os.path.join(adir, "agent-feed0000000.jsonl")
    with open(sbg, "w") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:02:00Z", "message": {"content": [
            {"type": "tool_use", "id": "bgS", "name": "Bash",
             "input": {"command": "sleep 99", "description": "Sidecar shell", "run_in_background": True}}]}}) + "\n")
        f.write(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "bgS",
             "content": "Command running in background with ID: sc99. Output is being written to: %s/sc99.output" % sdir}]}}) + "\n")
    sh2 = {s_["id"]: s_ for s_ in parse_shells(spath)}
    assert sh2["sc99"]["agent"] == "feed0000000" and sh2["sc99"]["running"] is True and sh2["abcd1234"]["agent"] == "", sh2

    # output fallback: command redirects to its own LOG, harness .output stays empty
    logf = os.path.join(sdir, "heal.log")
    with open(logf, "w") as f:
        f.write("driver started\nPASS 12/12\n")
    empty_out = os.path.join(sdir, "job2.output")
    open(empty_out, "w").close()  # harness file empty — output went to LOG
    assert _redirect_log('LOG=%s\npython x.py > "$LOG" 2>&1' % logf) == logf
    with open(spath, "a") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:02:00Z", "message": {"content": [
            {"type": "tool_use", "id": "bgL2", "name": "Bash",
             "input": {"command": 'LOG=%s\npython x.py > "$LOG" 2>&1' % logf, "run_in_background": True}}]}}) + "\n")
        f.write(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "bgL2",
             "content": "Command running in background with ID: ef567890. Output is being written to: %s." % empty_out}]}}) + "\n")
    so2 = shell_output(spath, "ef567890")
    assert "PASS 12/12" in so2["out"], so2  # fell back to the LOG file
    config.LIVE_SESSIONS_DIR = _live_dir0

    # search: matches real content, prefers user prompts, and ignores boilerplate
    w = _window("the quick brown fox jumps over", "brown", pad=5)
    assert "brown" in w and w.startswith("…") and w.endswith("…"), w
    data = "\n".join([
        json.dumps({"type": "user", "message": {"role": "user", "content": "fix the auth bug please"}}),
        json.dumps({"type": "user", "message": {"role": "user", "content": "<system-reminder>skills: bitbucket-automation, auth bug helper</system-reminder>"}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "the auth bug is in login"}]}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "grep auth bug"}}]}}),
    ])
    cnt, snip, inq = _match_content(data, "auth bug")
    assert cnt >= 2 and inq is True and "auth bug" in snip.lower(), (cnt, snip, inq)
    # a term that lives ONLY in the injected skill list must NOT match
    assert _match_content(data, "bitbucket-automation")[0] == 0, "boilerplate leaked into search"

    # background-agent detection: both real claude --bg (sessionKind:"bg") and SDK-spawned (sdk-cli)
    # should be flagged as agents and show the 🤖 badge
    assert _is_bg_agent({"sessionKind": "bg", "source": "cli"}), "real claude --bg sessions have sessionKind:bg"
    assert _is_bg_agent({"sessionKind": None, "source": "sdk-cli"}), "SDK-spawned sessions have source:sdk-cli"
    assert _is_bg_agent({"sessionKind": "bg", "source": "sdk-cli"}), "overlapping markers both true"
    assert not _is_bg_agent({"sessionKind": None, "source": "cli"}), "regular interactive sessions have neither"
    assert not _is_bg_agent({"sessionKind": None, "source": "claude-desktop"}), "desktop sessions are not agents"

    # background-agent (SDK) sessions nest under their ORIGINATING session — attributed by shared PROJECT
    # DIR (the SDK writes each agent transcript beside its orchestrator, even when their cwd fields differ)
    # and by who was live when the agent spawned (latest start <= agent start — handles resume chains).
    assert _agent_group("/repo/x/.claude/worktrees/wt-a", "sdk-cli") == ("/repo/x", "x")
    assert _agent_group("/repo/x", "cli") == ("", ""), "human sessions are never agents"
    assert _pick_parent(500, [("A", 100), ("B", 400), ("C", 900)]) == "B", "latest start <= agent"
    assert _pick_parent(50, [("A", 100), ("B", 400)]) == "A", "predates all -> earliest human"
    # order-independent on ties, so the sidebar (mtime order) and the detail panel (glob order) agree;
    # and a start-less session (first==0, its first line not yet written) is 'unknown', never 'earliest'
    assert _pick_parent(500, [("a", 100), ("b", 100)]) == _pick_parent(500, [("b", 100), ("a", 100)]), "tie must not depend on feed order"
    assert _pick_parent(100, [("hnew", 0.0), ("hreal", 500)]) == "hreal", "a first=0 session is not the earliest fallback"
    from bob.util import _ts_epoch, _iso_epoch as _ie
    assert _ts_epoch("2026-06-01T00:00:00.750Z") > _ts_epoch("2026-06-01T00:00:00.100Z"), "_ts_epoch keeps sub-second order"
    assert _ie("2026-06-01T00:00:00.750Z") == _ie("2026-06-01T00:00:00.100Z"), "_iso_epoch floors to the whole second"
    assert _ts_epoch("") == 0.0 and _ts_epoch("nonsense") == 0.0, "_ts_epoch tolerates junk"
    pdir = tempfile.mkdtemp(); config.PROJECTS = pdir
    WT = "/repo/x/.claude/worktrees/wt-a"
    d1 = os.path.join(pdir, "-repo-x--claude-worktrees-wt-a"); os.makedirs(d1)
    def _mk(dd, fn, cwd, ep, ts, content="go"):
        with open(os.path.join(dd, fn), "w") as f:
            f.write(json.dumps({"cwd": cwd, "entrypoint": ep, "timestamp": ts,
                                "message": {"role": "user", "content": content}}) + "\n")
    _mk(d1, "orchA.jsonl", WT, "cli", "2026-06-01T10:00:00Z", "start the run")   # first orchestrator
    _mk(d1, "orchB.jsonl", WT, "cli", "2026-06-01T12:00:00Z", "resume the run")  # resumed later, same dir
    _mk(d1, "ag_late.jsonl", WT, "sdk-cli", "2026-06-01T12:30:00Z", "finding 1")  # after orchB -> orchB
    _mk(d1, "ag_mid.jsonl",  WT, "sdk-cli", "2026-06-01T11:00:00Z", "finding 2")  # between A and B -> orchA
    # repo-root-orchestrator topology: the orchestrator's file is in the worktree dir but its cwd is the
    # REPO ROOT (not the worktree). Attribution must still find it — via the shared dir, not the cwd field.
    d3 = os.path.join(pdir, "-repo-x--claude-worktrees-wt-c"); os.makedirs(d3)
    _mk(d3, "orchR.jsonl", "/repo/x", "cli", "2026-06-01T08:00:00Z", "drive from the repo root")
    _mk(d3, "ag_root.jsonl", "/repo/x/.claude/worktrees/wt-c", "sdk-cli", "2026-06-01T08:30:00Z", "finding 3")
    d2 = os.path.join(pdir, "-repo-x--claude-worktrees-wt-b"); os.makedirs(d2)   # dir with agents but no human
    _mk(d2, "ag_orphan.jsonl", "/repo/x/.claude/worktrees/wt-b", "sdk-cli", "2026-06-01T09:00:00Z", "orphan")
    # real claude --bg background agents with sessionKind:"bg" should also be flagged as agent=True
    _mk(d1, "bg_real.jsonl", WT, "cli", "2026-06-01T14:00:00Z", "analyzing the code")
    with open(os.path.join(d1, "bg_real.jsonl"), "r") as f:
        bg_line = json.loads(f.readline())
    bg_line["sessionKind"] = "bg"
    with open(os.path.join(d1, "bg_real.jsonl"), "w") as f:
        f.write(json.dumps(bg_line) + "\n")

    with open(os.path.join(d3, "orchR.jsonl"), "a") as f:
        f.write(json.dumps({"type": "system", "subtype": "turn_duration", "timestamp": "2026-01-01T00:00:05Z"}) + "\n")
    ls = {s["id"]: s for s in list_sessions()}
    assert ls["ag_late"]["agent"] and ls["ag_late"]["parentId"] == "orchB", ls["ag_late"]
    assert ls["ag_mid"]["parentId"] == "orchA", ls["ag_mid"]
    assert ls["ag_root"]["parentId"] == "orchR", "repo-root orchestrator attributed via shared dir despite cwd mismatch"
    assert ls["ag_orphan"]["parentId"] == "" and ls["ag_orphan"]["group"] == "/repo/x", "no same-dir human -> bucket"
    assert not ls["orchR"]["agent"] and ls["orchR"]["parentId"] == "", ls["orchR"]
    assert ls["bg_real"]["agent"] and not ls["bg_real"]["parentId"], "real claude --bg sessions get agent=True and no parent"
    kb = child_agent_sessions("orchB", d1)           # detail uses the SAME dir-scoped set as the sidebar
    assert [k["id"] for k in kb] == ["ag_late"] and kb[0]["wt"] == "wt-a", kb
    assert kb[0]["runs"] == 1, kb                    # a single-run agent reports runs=1
    assert [k["id"] for k in child_agent_sessions("orchA", d1)] == ["ag_mid"], "each orchestrator gets its own agents"
    assert [k["id"] for k in child_agent_sessions("orchR", d3)] == ["ag_root"], "repo-root orchestrator surfaces its agent"
    for _o, _d in (("orchB", d1), ("orchA", d1), ("orchR", d3)):   # list count == panel count (same helper)
        assert ls[_o]["agent_sessions_n"] == len(child_agent_sessions(_o, _d)) == 1, (_o, ls[_o]["agent_sessions_n"])
    assert ls["ag_orphan"]["agent_sessions_n"] == 0, "an orphan agent has no children"

    # sidebar end-state (Claude): waiting = unanswered AskUserQuestion; ended = last real turn is assistant text
    d4 = os.path.join(pdir, "-repo-x-state"); os.makedirs(d4)   # PROJECTS/*/*.jsonl -> needs a subdir to be listed
    def _mklines(fn, rows):
        p = os.path.join(d4, fn + ".jsonl")
        with open(p, "w") as fh:
            for r in rows: fh.write(json.dumps(r) + "\n")
        return p
    UMSG = {"cwd": "/repo/x", "entrypoint": "cli", "timestamp": "2026-06-01T10:00:00Z",
            "type": "user", "message": {"role": "user", "content": "go"}}
    ASK = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "q1", "name": "AskUserQuestion", "input": {"questions": []}}]}}
    ANS = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "q1", "content": "picked A"}]}}
    TXT = {"type": "assistant", "message": {"content": [{"type": "text", "text": "all done ✅"}]}}
    assert _tail_fields(_mklines("s_wait", [UMSG, ASK]))[3:] == (True, False), "open question -> waiting, not ended"
    assert _tail_fields(_mklines("s_done", [UMSG, TXT]))[3:] == (False, True), "assistant finished -> ended"
    assert _tail_fields(_mklines("s_answered", [UMSG, ASK, ANS, TXT]))[3:] == (False, True), "answered then replied -> ended, not waiting"
    assert _tail_fields(_mklines("s_mid", [UMSG, ASK, ANS]))[3:] == (False, False), "stopped on a tool_result -> neither"
    # ignore a trailing task-notification (isMeta / <...> system text) — a completed session stays 'ended'
    NOTE = {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<task-notification>x</task-notification>"}}
    assert _tail_fields(_mklines("s_note", [UMSG, TXT, NOTE]))[3:] == (False, True), "trailing notification doesn't unset ended"
    ls2 = {s["id"]: s for s in list_sessions()}
    assert ls2["s_wait"]["waiting"] and not ls2["s_wait"]["ended"], ls2["s_wait"]   # wired onto the list dict
    assert ls2["s_done"]["ended"] and not ls2["s_done"]["waiting"], ls2["s_done"]
    # …and onto the DETAIL dict too, so the header can say "waiting on you" instead of "idle 26m ago"
    assert parse_session(_mklines("s_wait", [UMSG, ASK]))["waiting"] is True, "unanswered question -> detail waiting"
    assert parse_session(_mklines("s_answered", [UMSG, ASK, ANS, TXT]))["waiting"] is False, "answered -> not waiting"
    assert parse_session(_mklines("s_none", [UMSG, TXT]))["waiting"] is False, "no question at all -> not waiting"

    # sidebar end-state (Auggie): same capability off ask-user / response_text — parity with Claude
    def _ex(**kw): return {"exchange": kw}
    waiting_chat = [_ex(request_message="go", response_text="thinking",
                        response_nodes=[{"tool_use": {"tool_name": "ask-user", "tool_use_id": "a1"}}])]
    assert _auggie_state(waiting_chat) == (True, False), "open ask-user -> waiting"
    answered_chat = waiting_chat + [_ex(request_nodes=[{"tool_result_node": {"tool_use_id": "a1"}}],
                                        response_text="here you go")]
    assert _auggie_state(answered_chat) == (False, True), "answered ask-user then replied -> ended"
    assert _auggie_state([_ex(request_message="go", response_text="done")]) == (False, True), "plain reply -> ended"
    assert child_agent_sessions("ag_late", d1) == [], "an agent is not the orchestrator of its siblings"
    # re-runs of the SAME agent (identical task/first-prompt) collapse to ONE entry so the count isn't
    # inflated; the most-recently-active run represents the group (the open target) and runs=N counts them.
    _mk(d1, "ag_late2.jsonl", WT, "sdk-cli", "2026-06-01T13:00:00Z", "finding 1")  # re-run of ag_late's task
    _mk(d1, "ag_late3.jsonl", WT, "sdk-cli", "2026-06-01T12:45:00Z", "finding 1")  # a third run
    for fn, age in [("ag_late.jsonl", 300), ("ag_late3.jsonl", 200), ("ag_late2.jsonl", 100)]:
        os.utime(os.path.join(d1, fn), (time.time() - age, time.time() - age))     # ag_late2 = newest active
    dup = child_agent_sessions("orchB", d1)
    assert [k["id"] for k in dup] == ["ag_late2"], "same task collapses; the freshest run represents it"
    assert dup[0]["runs"] == 3, dup                     # three executions counted, one row

    # auggie (Augment CLI) sessions from ~/.augment/sessions + todos from task-storage
    config.AUGMENT_DIR = tempfile.mkdtemp()
    config.AUGGIE_SESSIONS = os.path.join(config.AUGMENT_DIR, "sessions")
    os.makedirs(config.AUGGIE_SESSIONS)
    atd = os.path.join(config.AUGMENT_DIR, "task-storage", "tasks")
    os.makedirs(atd)
    _AUGGIE_LIST_CACHE.clear()
    with open(os.path.join(config.AUGMENT_DIR, "settings.json"), "w") as fh:
        json.dump({"indexingAllowDirs": ["/x/myrepo", "/x"]}, fh)  # two roots; specific one wins

    def _wtask(u, **kw):
        with open(os.path.join(atd, u), "w") as fh:
            json.dump({"uuid": u, **kw}, fh)
    _wtask("root1", name="Current Task List", description="Root task for conversation Z", subTasks=["s1", "s2"])
    _wtask("s1", name="step one", state="COMPLETE", subTasks=[])
    _wtask("s2", name="step two", state="IN_PROGRESS", subTasks=[])
    with open(os.path.join(config.AUGGIE_SESSIONS, "sess1.json"), "w") as fh:
        json.dump({"sessionId": "sess1", "modified": "2026-06-27T05:48:03Z",
                   "customTitle": "List Home Dir", "rootTaskUuid": "root1",
                   "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z",
                                    "exchange": {"request_message": "list the dir",
                                                 "response_text": "I'll list it. " + "Z" * 2000,
                                                 "model_id": "claude-opus-4-7-500k",
                                                 "request_nodes": [{"ide_state_node": {"current_terminal": {
                                                     "current_working_directory": "/work/dw-stack"}}}],
                                                 "response_nodes": [
                                                     {"token_usage": {"input_tokens": 10, "output_tokens": 20,
                                                                      "cache_read_input_tokens": 100,
                                                                      "max_context_tokens": 550}},
                                                     {"billing_metadata": {"cost_usd": "1.5"}},
                                                     # input_json is a JSON *string* in every real log (0/3882
                                                     # nodes on this machine carry it as a dict) — these three
                                                     # match that real shape like the edit-tool nodes below do.
                                                     {"tool_use": {"tool_name": "launch-process", "tool_use_id": "c1",
                                                                   "input_json": json.dumps({"command": "git commit -m \"fix it\""})}},
                                                     {"tool_use": {"tool_name": "launch-process", "tool_use_id": "c2",
                                                                   "input_json": json.dumps({"command": "pytest -q"})}},
                                                     {"tool_use": {"tool_name": "view", "tool_use_id": "v1",
                                                                   "input_json": json.dumps({"path": "app.py", "type": "file"})}},
                                                     # the REAL edit shape: input_json is a JSON *string*,
                                                     # str-replace-editor paths are usually cwd-relative
                                                     {"tool_use": {"tool_name": "save-file", "tool_use_id": "w1",
                                                                   "input_json": json.dumps({"path": "/work/dw-stack/new.py",
                                                                                             "file_content": "hello\n"})}},
                                                     {"tool_use": {"tool_name": "str-replace-editor", "tool_use_id": "w2",
                                                                   "input_json": json.dumps({"command": "str_replace", "path": "app.py",
                                                                                             "old_str_1": "old", "new_str_1": "new"})}},
                                                     {"tool_use": {"tool_name": "sub-agent-explore", "tool_use_id": "sa1",
                                                                   "input_json": json.dumps({"action": "run", "name": "find the seam",
                                                                                             "instruction": "read it"})}}]}},
                                   # results arrive the NEXT exchange, keyed by tool_use_id, each with is_error
                                   {"finishedAt": "2026-06-27T05:48:10Z",
                                    "exchange": {"response_text": "done",
                                                 "request_nodes": [
                                                     {"tool_result_node": {"tool_use_id": "c1", "content": "ok", "is_error": False}},
                                                     {"tool_result_node": {"tool_use_id": "c2", "is_error": True,
                                                                           "content": "<return-code>\n1\n</return-code>\n1 failed"}}]}}]}, fh)
    al = list_auggie()
    assert len(al) == 1 and al[0]["id"] == "auggie:sess1", al
    seen_fixture = os.path.join(config.AUGGIE_SESSIONS, "completed.json")
    with open(seen_fixture, "w") as fh:
        json.dump({"sessionId": "completed", "chatHistory": [{"completed": True, "finishedAt": "2026-01-01T00:00:05Z", "exchange": {}}]}, fh)
    completed = {s["id"]: s for s in list_auggie()}["auggie:completed"]
    assert ls["orchR"]["turn_end"] == completed["turn_end"] == 1767225605, "both provider list shapes expose turn_end"
    os.unlink(seen_fixture)
    _AUGGIE_LIST_CACHE.clear()
    # real IDE cwd wins over the indexed-root/changed-file fallback (matches Claude's per-session cwd)
    assert al[0]["source"] == "auggie" and al[0]["project"] == "dw-stack" and al[0]["cwd"] == "/work/dw-stack", al
    # the todo summary rides the session-LIST shape too (todo_total/todo_done/todo_current) — a
    # compact progress tick for the sidebar, off root1/s1(completed)/s2(in_progress) above, without
    # a full detail parse. (Claude's half of this is asserted below, once the task store is set up.)
    assert (al[0]["todo_total"], al[0]["todo_done"], al[0]["todo_current"], al[0]["todo_current_index"]) == \
        (2, 1, "step two", 1), al[0]  # s2 is in_progress at index 1, not 0 -- pins the index, not just the label
    assert al[0]["title"] == "List Home Dir", al                       # customTitle wins
    pa = parse_auggie("sess1")
    assert not any(d.get("kind") == "permission" for d in pa.get("decisions", []))
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        f.write(json.dumps({"type": "user", "isMeta": True,
                            "origin": {"kind": "peer", "handback": True, "senderTaskId": "agent1",
                                       "handbackReportText": "selfcheck agent report"},
                            "message": {"role": "user", "content": "notice"}}) + "\n")
        f.write(json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                            "origin": {"kind": "peer", "handback": True, "senderTaskId": "agent2",
                                       "handbackReportText": "queued selfcheck report"}}}) + "\n")
        agent_report_path = f.name
    try:
        agent_reports = parse_session(agent_report_path)["narrative"]
        assert any(n.get("from_agent", {}).get("aid") == "agent1" for n in agent_reports)
        assert any(n.get("from_agent", {}).get("aid") == "agent2" and n["text"] == "queued selfcheck report" for n in agent_reports)
        assert all("from_agent" not in n for n in pa["narrative"])
    finally:
        os.unlink(agent_report_path)
    with tempfile.TemporaryDirectory() as report_dir:
        main = os.path.join(report_dir, "s.jsonl")
        sub = os.path.join(report_dir, "s", "subagents")
        os.makedirs(sub)
        with open(main, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "go"}}) + "\n")
        with open(os.path.join(sub, "agent-a.jsonl"), "w") as f:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "h",
                "name": "SubagentHandback", "input": {"message": "selfcheck fallback report"}}]}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "h",
                "content": [{"type": "text", "text": '{"success":true}'}]}]}}) + "\n")
        with open(os.path.join(sub, "agent-a.meta.json"), "w") as f:
            json.dump({"finished": True}, f)
        assert any(n.get("from_agent", {}).get("aid") == "a" and n["text"] == "selfcheck fallback report"
                   for n in parse_session(main)["narrative"])
    assert pa["cost"]["total_usd"] == 1.5 and pa["cost"]["basis"] == "Billed by Augment, USD", pa["cost"]   # billed $, not a recompute
    assert pa["artifacts"] == [], pa["artifacts"]                       # auggie: no artifacts, key still present
    assert pa and pa["counts"]["done"] == 1 and pa["counts"]["todos"] == 2, pa   # todos via rootTaskUuid
    assert [r["text"] for r in pa["requests"]] == ["list the dir"], pa["requests"]
    assert pa["shells"] == [] and pa["agents_bg"] == [], "auggie: no on-disk background shells/agents (degrades empty)"
    _narr = next((n for n in pa["narrative"] if "list it" in n["text"].lower()), None)
    assert _narr, pa["narrative"]
    assert len(_narr["text"]) > 2000, "narration must keep the full message, not cap at 900"
    assert pa["tokens"] == {"in": 110, "out": 20}, pa["tokens"]          # input + cache, like Claude
    ph = pa["heartbeat"]                                                   # Auggie fills the shared heartbeat too
    assert ph["total"]["out"] == 20 and ph["total"]["fresh"] + ph["total"]["cache"] == 110, ph["total"]
    assert all(r["busy_ms"] is None for r in ph["by_tool"]["rows"]) and ph["waiting_ms"] is None, ph["by_tool"]
    assert ph["note"] and "no per-tool timing" in ph["note"], ph["note"]
    # context occupancy + limit: Auggie's token_usage carries max_context_tokens (Claude's
    # doesn't), so a real percentage is honestly derivable here — 110/550 = 20.0%.
    assert pa["context"] == {"current": 110, "limit": 550, "pct": 20.0}, pa["context"]
    assert pa["meta"]["cwd"] == "/work/dw-stack", pa["meta"]["cwd"]      # real IDE cwd, like Claude
    # parity: commands (launch-process), reads (view), commits + tests — like Claude
    assert len(pa["commands"]) == 2 and pa["counts"]["read"] == 1, (pa["commands"], pa["counts"])
    assert pa["counts"]["commits"] == 1 and pa["counts"]["tests"] == 1, pa["counts"]
    assert pa["commits"] and pa["commits"][0]["msg"] == "fix it", pa["commits"]
    # `view`'s path is anchored to the cwd, like `files` — 13/85 real sessions carry both
    # relative and absolute read paths for the same tree, so an un-anchored `reads` entry
    # can double-count against `files` and the two panels visibly disagree on one file.
    assert pa["reads"][0]["path"] == "/work/dw-stack/app.py", pa["reads"]
    # parity: files, sub-agents and command exit status — the three Auggie used to drop.
    byf = {x["path"]: x for x in pa["files"]}
    assert byf["/work/dw-stack/new.py"]["created"], "save-file == Write -> created"      # (C)
    assert "/work/dw-stack/app.py" in byf, byf     # str-replace-editor path anchored to the cwd
    assert not byf["/work/dw-stack/app.py"]["created"], byf
    assert (pa["counts"]["created"], pa["counts"]["edited"]) == (1, 1), pa["counts"]
    assert [(a["type"], a["desc"]) for a in pa["agents"]] == [("explore", "find the seam")], pa["agents"]   # (B)
    assert pa["counts"]["agents"] == 1, pa["counts"]
    ok_by = {c["id"]: c["ok"] for c in pa["commands"]}                                    # (A)
    assert ok_by == {"c1": True, "c2": False}, "tool_result_node.is_error must reach the command"
    assert (pa["counts"]["errors"], pa["counts"]["tests_failed"]) == (1, 1), pa["counts"]
    # the drill-downs behind those panels, routed through the provider seam (not find_session)
    from bob.registry import drill
    assert drill("auggie:sess1", "output", "c2")["out"].endswith("1 failed"), "auggie command output"
    assert drill("auggie:sess1", "diff", "/work/dw-stack/app.py")[0]["kind"] == "edited"
    assert drill("auggie:sess1", "output", "nope") == {"cmd": "", "out": "", "ok": True}
    assert drill("auggie:missing", "output", "c1") is None, "unknown session -> the route 404s"
    assert drill("auggie:sess1", "shell", "x") == {"cmd": "", "out": "", "running": False}  # safe default
    assert "gitBranch" in pa["meta"], "auggie meta must carry gitBranch like Claude"
    # reasoning effort is a Claude-only concept -- Auggie degrades by OMITTING the key
    # entirely (unlike "model", which Auggie has but may report as ""), never faking a value.
    assert "effort" not in pa["meta"], "auggie meta must not fake a reasoning-effort field"
    assert pa["waiting"] is False, "no open ask-user -> not waiting"
    assert parse_auggie("missing") is None

    # detail-dict `waiting` spans BOTH providers — an unanswered ask-user must reach parse_auggie
    # the same way an unanswered AskUserQuestion reaches parse_session (one capability, one shape).
    with open(os.path.join(config.AUGGIE_SESSIONS, "sess_wait.json"), "w") as fh:
        json.dump({"sessionId": "sess_wait", "modified": "2026-06-27T05:48:03Z", "customTitle": "Blocked",
                   "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z",
                                    "exchange": {"request_message": "which one?", "response_text": "asking",
                                                 "response_nodes": [{"tool_use": {"tool_name": "ask-user",
                                                                     "tool_use_id": "w1"}}]}}]}, fh)
    assert parse_auggie("sess_wait")["waiting"] is True, "auggie: open ask-user -> detail waiting"
    _AUGGIE_LIST_CACHE.clear()

    # 🚩 open-flag counts land on the shared list dict in registry.all_sessions(), so BOTH
    # providers inherit the badge — a flag on a session you aren't viewing must still be findable.
    _flag_snap = config.FLAGS_FILE
    config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
    save_flags([{"id": 1, "session": "s_wait", "note": "open one", "resolved": False},
                {"id": 2, "session": "s_wait", "note": "another", "resolved": False},
                {"id": 3, "session": "s_wait", "note": "already handled", "resolved": True},
                {"id": 4, "session": "auggie:sess1", "note": "auggie gap", "resolved": False}])
    byid = {s["id"]: s for s in all_sessions()}
    assert byid["s_wait"]["open_flags"] == 2, byid["s_wait"]            # resolved ones don't count
    assert byid["auggie:sess1"]["open_flags"] == 1, byid["auggie:sess1"]  # namespaced id matches too
    assert byid["s_done"]["open_flags"] == 0, byid["s_done"]            # unflagged -> 0, never missing
    for _r in byid.values():     # list headline (board tile / both rails): present on EVERY provider's row, raw inputs dropped
        assert "headline" in _r and "job" not in _r and "last_text" not in _r, ("headline key / raw inputs", _r["id"])
        assert _r["headline"] is None or _r["headline"]["source"] in ("job", "narration"), _r["headline"]
    os.unlink(config.FLAGS_FILE)
    config.FLAGS_FILE = _flag_snap
    assert all_sessions()[0].get("open_flags") == 0, "no flags file -> every session still reports 0"
    _AUGGIE_LIST_CACHE.clear()

    # pinned/open_flags/note_count must ALSO reach the DETAIL dict (registry.parse_any), not just
    # the list (all_sessions above) -- same store.py helpers, same shared seam, one implementation
    # covering every provider (the detail header's pinned pill / 🚩 count silently hid without this).
    _pins_snap, _notes_snap, _flags_snap2 = config.PINS_FILE, config.NOTES_FILE, config.FLAGS_FILE
    config.PINS_FILE = tempfile.mktemp(suffix=".json")
    config.NOTES_FILE = tempfile.mktemp(suffix=".json")
    config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
    _save_json(config.PINS_FILE, ["s_wait", "auggie:sess1"])
    save_notes({"s_wait": [{"id": "aaaaaaaaaaaa", "text": "a note", "pushed": False}],
                "auggie:sess1": [{"id": "bbbbbbbbbbbb", "text": "another note", "pushed": False}]})
    save_flags([{"id": 1, "session": "s_wait", "note": "open one", "resolved": False},
                {"id": 2, "session": "auggie:sess1", "note": "auggie gap", "resolved": False},
                {"id": 3, "session": "auggie:sess1", "note": "old", "resolved": True}])
    dw = parse_any("s_wait")
    assert (dw["pinned"], dw["open_flags"], dw["note_count"]) == (True, 1, 1), dw
    assert dw["notes"][0]["id"] == "aaaaaaaaaaaa", dw["notes"]
    da = parse_any("auggie:sess1")
    assert (da["pinned"], da["open_flags"], da["note_count"]) == (True, 1, 1), da
    assert da["notes"][0]["id"] == "bbbbbbbbbbbb", da["notes"]
    assert "note_hold" in dw and "note_hold" in da, (dw.get("note_hold"), da.get("note_hold"))
    assert dw["note_queue"] == da["note_queue"] == {"paused": False, "typing": None}
    from bob.store import add_note
    add_note("scope:global", "global reminder", False)
    assert any(n.get("scope") == "global" for n in parse_any("s_wait")["notes"])
    assert any(n.get("scope") == "global" for n in parse_any("auggie:sess1")["notes"])
    from bob.store import save_prompt, load_prompts
    _prompt_snap = config.PROMPTS_FILE
    try:
        with tempfile.TemporaryDirectory() as _prompt_dir:
            config.PROMPTS_FILE = os.path.join(_prompt_dir, "prompts.json")
            save_prompt("con", "continue")
            assert load_prompts()[0]["body"] == "continue"
    finally:
        config.PROMPTS_FILE = _prompt_snap
    from bob.util import TRACKER_LINE_PREFIX, LEGACY_LINE_PREFIXES
    from bob.providers.auggie import _auggie_first_request
    _note_path = _mklines("s_delivered_note", [{"type": "user", "message": {"role": "user", "content": TRACKER_LINE_PREFIX + "queued"}}])
    assert parse_session(_note_path)["requests"][-1].get("from_tracker") is True
    assert _auggie_first_request([{"exchange": {"request_message": TRACKER_LINE_PREFIX + "queued"}}]) == ""
    _legacy_path = _mklines("s_legacy_note", [{"type": "user", "message": {"role": "user", "content": LEGACY_LINE_PREFIXES[0] + "queued"}}])
    assert parse_session(_legacy_path)["requests"][-1].get("from_tracker") is True
    assert _auggie_first_request([{"exchange": {"request_message": LEGACY_LINE_PREFIXES[0] + "queued"}}]) == ""
    os.unlink(config.PINS_FILE); os.unlink(config.NOTES_FILE); os.unlink(config.FLAGS_FILE)
    config.PINS_FILE, config.NOTES_FILE, config.FLAGS_FILE = _pins_snap, _notes_snap, _flags_snap2
    _AUGGIE_LIST_CACHE.clear()

    # _git_branch reads a normal repo and a worktree (Auggie's git branch source)
    gdir = tempfile.mkdtemp()
    os.makedirs(os.path.join(gdir, ".git"))
    with open(os.path.join(gdir, ".git", "HEAD"), "w") as fh:
        fh.write("ref: refs/heads/feat/x\n")
    assert _git_branch(gdir) == "feat/x", _git_branch(gdir)
    wt = tempfile.mkdtemp()
    real = os.path.join(gdir, ".git", "worktrees", "wt")
    os.makedirs(real)
    with open(os.path.join(real, "HEAD"), "w") as fh:
        fh.write("ref: refs/heads/wt-branch\n")
    with open(os.path.join(wt, ".git"), "w") as fh:
        fh.write("gitdir: " + real + "\n")
    assert _git_branch(wt) == "wt-branch", _git_branch(wt)

    # provider registry routes ids to the owning adapter
    assert parse_any("auggie:sess1")["meta"]["source"] == "auggie", "auggie prefix must route to Auggie"
    assert parse_any("auggie:sess1")["mcp"] is None, "Auggie must expose unsupported MCP state as None"
    assert parse_any("auggie:missing") is None
    # the shared seam stamps the namespaced id it was asked for (client refuses a payload whose id isn't the session on screen)
    assert parse_any("auggie:sess1")["id"] == "auggie:sess1", "Auggie detail must carry its auggie:-prefixed id"
    assert parse_any("s_wait")["id"] == "s_wait", "Claude detail must carry the bare id it was asked for"
    assert parse_any("no-such-claude-session-id") is None, "bare id must route to the Claude provider"

    # search reaches Auggie too (it was Claude-only): match the transcript + title
    byq = search_auggie("list the dir")            # in the user's request_message
    hit = [r for r in byq if r["id"] == "auggie:sess1"]
    assert hit and hit[0]["inQuery"] is True, ("auggie search must hit the transcript", byq)
    assert hit[0]["project"] == "dw-stack", hit[0]["project"]   # search project = real IDE cwd too
    byt = search_auggie("home dir")                # both words in customTitle "List Home Dir"
    assert any(r["id"] == "auggie:sess1" and r["titleMatch"] for r in byt), byt
    assert search_auggie("zzznotfoundzzz") == []

    # task store (TaskCreate/TaskUpdate) — replaced in-transcript TodoWrite
    config.TASKS_DIR = tempfile.mkdtemp()
    tdir = os.path.join(config.TASKS_DIR, "sess-x")
    os.makedirs(tdir)
    open(os.path.join(tdir, ".lock"), "w").close()  # must be skipped
    json.dump({"id": "2", "subject": "Second", "status": "in_progress", "description": "do it"},
              open(os.path.join(tdir, "2.json"), "w"))
    json.dump({"id": "1", "subject": "First", "status": "completed"},
              open(os.path.join(tdir, "1.json"), "w"))
    tl = load_tasks("sess-x")
    assert [t["content"] for t in tl] == ["First", "Second"], tl  # numeric-id order
    assert tl[0]["status"] == "completed" and tl[1]["status"] == "in_progress", tl
    assert tl[1]["desc"] == "do it", tl
    assert load_tasks("missing") == []
    # ...and it rides the session-LIST shape too (todo_total/todo_done/todo_current), read via the
    # SAME cheap load_tasks() call above — not a full transcript re-parse — for a sidebar progress
    # tick. (Auggie's half of this capability is asserted above, off root1/s1/s2.)
    d5 = os.path.join(pdir, "-x-sess-x"); os.makedirs(d5)
    _mk(d5, "sess-x.jsonl", "/x", "cli", "2026-06-01T09:00:00Z", "do the thing")
    lst = {s["id"]: s for s in list_sessions()}
    assert (lst["sess-x"]["todo_total"], lst["sess-x"]["todo_done"], lst["sess-x"]["todo_current"], lst["sess-x"]["todo_current_index"]) == \
        (2, 1, "Second", 1), lst["sess-x"]  # Second is in_progress at index 1, not 0

    # time-proportional progress-spine segments: started_at/ended_at per todo (epoch seconds),
    # reconstructed from TaskUpdate tool calls already being walked in parse_session's one
    # transcript pass — no extra file I/O. Joined onto load_tasks()'s todos above (sess-x's
    # "1.json"/"2.json") by taskId <-> the task-store file's own stem, confirmed against a real
    # ~/.claude/tasks/<sid>/<n>.json + its owning transcript on this machine.
    with open(os.path.join(d5, "sess-x.jsonl"), "a") as fh:
        for r in [
            {"type": "assistant", "timestamp": "2026-06-01T09:10:00.000Z", "message": {"content": [
                {"type": "tool_use", "name": "TaskUpdate", "input": {"taskId": "1", "status": "in_progress"}}]}},
            {"type": "assistant", "timestamp": "2026-06-01T09:20:00.000Z", "message": {"content": [
                {"type": "tool_use", "name": "TaskUpdate", "input": {"taskId": "1", "status": "completed"}}]}},
            {"type": "assistant", "timestamp": "2026-06-01T09:25:00.000Z", "message": {"content": [
                {"type": "tool_use", "name": "TaskUpdate", "input": {"taskId": "2", "status": "in_progress"}}]}},
        ]:
            fh.write(json.dumps(r) + "\n")
    dtb = parse_session(os.path.join(d5, "sess-x.jsonl"))
    by_id = {t["id"]: t for t in dtb["todos"]}
    assert by_id["1"]["status"] == "completed", by_id["1"]
    assert by_id["1"]["started_at"] == _ts_epoch("2026-06-01T09:10:00.000Z"), by_id["1"]
    assert by_id["1"]["ended_at"] == _ts_epoch("2026-06-01T09:20:00.000Z"), by_id["1"]
    assert by_id["2"]["status"] == "in_progress", by_id["2"]
    assert by_id["2"]["started_at"] == _ts_epoch("2026-06-01T09:25:00.000Z"), by_id["2"]
    assert by_id["2"]["ended_at"] is None, "still in_progress -> no fabricated ended_at"
    # Auggie/Augment-ext have no reliable join key for this (their in-session task ids don't
    # match the task-storage file's uuid — see auggie.py's _auggie_resolve) -- they emit the
    # SAME two keys, honestly null, never a guess. (`pa` == parse_auggie("sess1") from above.)
    assert all(t["started_at"] is None and t["ended_at"] is None for t in pa["todos"]), pa["todos"]

    # task store PRUNED (Claude Code deletes ~/.claude/tasks/<sid>/*.json after ~2 days): the
    # transcript's own TaskCreate/TaskUpdate history must be replayed instead of coming back
    # empty. sess-recon gets no directory at all under config.TASKS_DIR (load_tasks -> []),
    # so parse_session has nothing but the transcript to work with.
    d6 = os.path.join(pdir, "-x-sess-recon"); os.makedirs(d6)
    _mk(d6, "sess-recon.jsonl", "/x", "cli", "2026-06-01T09:00:00Z", "do three things")
    with open(os.path.join(d6, "sess-recon.jsonl"), "a") as fh:
        for r in [
            {"type": "assistant", "timestamp": "2026-06-01T09:01:00.000Z", "message": {"content": [
                {"type": "tool_use", "id": "tc1", "name": "TaskCreate",
                 "input": {"subject": "First reconstructed", "description": "do it"}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tc1",
                 "content": "Task #1 created successfully: First reconstructed"}]}},
            {"type": "assistant", "timestamp": "2026-06-01T09:02:00.000Z", "message": {"content": [
                {"type": "tool_use", "id": "tc2", "name": "TaskCreate",
                 "input": {"subject": "Second reconstructed"}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tc2",
                 "content": "Task #2 created successfully: Second reconstructed"}]}},
            {"type": "assistant", "timestamp": "2026-06-01T09:03:00.000Z", "message": {"content": [
                {"type": "tool_use", "id": "tc3", "name": "TaskCreate",
                 "input": {"subject": "Third reconstructed"}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tc3",
                 "content": "Task #3 created successfully: Third reconstructed"}]}},
            {"type": "assistant", "timestamp": "2026-06-01T09:10:00.000Z", "message": {"content": [
                {"type": "tool_use", "name": "TaskUpdate", "input": {"taskId": "1", "status": "in_progress"}}]}},
            {"type": "assistant", "timestamp": "2026-06-01T09:20:00.000Z", "message": {"content": [
                {"type": "tool_use", "name": "TaskUpdate", "input": {"taskId": "1", "status": "completed"}}]}},
            # task 2 goes in_progress and stays there (never completed) -- lands at index 1, not 0
            {"type": "assistant", "timestamp": "2026-06-01T09:25:00.000Z", "message": {"content": [
                {"type": "tool_use", "name": "TaskUpdate", "input": {"taskId": "2", "status": "in_progress"}}]}},
            # task 3 never updated at all -- stays "pending"
        ]:
            fh.write(json.dumps(r) + "\n")
    assert load_tasks("sess-recon") == [], "no task-store dir at all -- the pruned-history case"
    drec = parse_session(os.path.join(d6, "sess-recon.jsonl"))
    assert [t["content"] for t in drec["todos"]] == \
        ["First reconstructed", "Second reconstructed", "Third reconstructed"], drec["todos"]
    assert [t["status"] for t in drec["todos"]] == ["completed", "in_progress", "pending"], drec["todos"]
    assert drec["counts"]["todos"] == 3 and drec["counts"]["done"] == 1, drec["counts"]
    by_rid = {t["id"]: t for t in drec["todos"]}
    assert by_rid["1"]["desc"] == "do it", by_rid["1"]
    assert by_rid["1"]["started_at"] == _ts_epoch("2026-06-01T09:10:00.000Z"), by_rid["1"]
    assert by_rid["1"]["ended_at"] == _ts_epoch("2026-06-01T09:20:00.000Z"), by_rid["1"]
    assert by_rid["2"]["started_at"] == _ts_epoch("2026-06-01T09:25:00.000Z"), by_rid["2"]
    assert by_rid["2"]["ended_at"] is None, "still in_progress -> no fabricated ended_at"
    assert by_rid["3"]["started_at"] is None and by_rid["3"]["ended_at"] is None, "never touched"
    # ...but the session-LIST surface (/api/list) does NOT recover this: it reads load_tasks()
    # only, never a transcript, on purpose (950 sessions polled every ~5s -- a per-session
    # transcript read there would be the slow-dashboard regression, not a fix).
    lst6 = {s["id"]: s for s in list_sessions()}
    assert (lst6["sess-recon"]["todo_total"], lst6["sess-recon"]["todo_done"]) == (0, 0), \
        lst6["sess-recon"]  # deliberately NOT reconstructed -- see the comment above

    # Augment-ext (VSCode/Cursor extension) rides the SAME todo_total/todo_done/todo_current
    # session-list capability as Claude/Auggie above, off its own task-storage subTasks tree --
    # and, like Auggie, has no reliable join key for started_at/ended_at, so both come back
    # honestly None rather than a guess (see augment_ext.py's _resolve_subtasks).
    from bob.providers.augment_ext import AugmentVscodeProvider
    config.VSCODE_WS_ROOT = tempfile.mkdtemp()
    ext_ws = os.path.join(config.VSCODE_WS_ROOT, "wshash-ext")
    ext_tasks = os.path.join(ext_ws, "Augment.vscode-augment", "augment-user-assets", "task-storage", "tasks")
    os.makedirs(ext_tasks)
    with open(os.path.join(ext_ws, "workspace.json"), "w") as fh:
        json.dump({"folder": "file:///x/ext-proj"}, fh)
    def _etask(u, **kw):
        with open(os.path.join(ext_tasks, u + ".json"), "w") as fh:
            json.dump({"uuid": u, **kw}, fh)
    _etask("root", name="Current Task List", subTasks=["a", "b"])
    _etask("a", name="add helper", state="COMPLETE")
    _etask("b", name="wire tests", state="IN_PROGRESS")
    ep = AugmentVscodeProvider()
    erows = {r["id"]: r for r in ep.list()}
    eroot = erows["augment-vscode:wshash-ext:root"]
    assert (eroot["todo_total"], eroot["todo_done"], eroot["todo_current"], eroot["todo_current_index"]) == \
        (2, 1, "wire tests", 1), eroot  # "wire tests" (b) is in_progress at index 1, not 0
    ed = ep.parse("augment-vscode:wshash-ext:root")
    assert ed["todos"] and all(t["started_at"] is None and t["ended_at"] is None for t in ed["todos"]), ed["todos"]

    # flags persistence round-trip
    config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
    assert load_flags() == []  # missing file -> empty
    save_flags([{"id": 1, "session": "s", "note": "gap here", "resolved": False}])
    fl = load_flags()
    assert fl[0]["note"] == "gap here" and fl[0]["resolved"] is False
    fl[0]["resolved"] = True
    save_flags(fl)
    assert load_flags()[0]["resolved"] is True
    os.unlink(config.FLAGS_FILE)

    # user title override round-trip
    config.TITLES_FILE = tempfile.mktemp(suffix=".json")
    assert load_titles() == {}
    _save_json(config.TITLES_FILE, {"sess-1": "My Custom Name"})
    assert load_titles()["sess-1"] == "My Custom Name"
    os.unlink(config.TITLES_FILE)

    # notes stack round-trip
    config.NOTES_FILE = tempfile.mktemp(suffix=".json")
    assert load_notes() == {}                                         # missing file -> empty dict
    save_notes({"sess-a": [{"text": "plan step 1", "pushed": False},
                           {"text": "plan step 2", "pushed": False}]})
    ns = load_notes()
    assert [n["text"] for n in ns["sess-a"]] == ["plan step 1", "plan step 2"], ns
    ns["sess-a"].pop(0)                                               # remove first note
    save_notes(ns)
    assert [n["text"] for n in load_notes()["sess-a"]] == ["plan step 2"]
    # bare strings are the pre-push on-disk format — they must upgrade, not crash
    _save_json(config.NOTES_FILE, {"sess-b": ["written by an older build"]})
    assert load_notes()["sess-b"] == [{"id": "i0", "text": "written by an older build", "pushed": False}]
    os.unlink(config.NOTES_FILE)

    # parse_session includes notes key
    config.NOTES_FILE = tempfile.mktemp(suffix=".json")
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        f.write(json.dumps({"type": "user", "cwd": "/x", "message": {"role": "user", "content": "go"}}) + "\n")
        note_sid = os.path.basename(f.name)[:-6]
        note_path = f.name
    save_notes({note_sid: [{"text": "remember this", "pushed": True}]})
    dn = parse_session(note_path)
    os.unlink(note_path)
    os.unlink(config.NOTES_FILE)
    assert [n["text"] for n in dn["notes"]] == ["remember this"], dn.get("notes")
    assert dn["notes"][0]["pushed"] is True, "queued state must reach the client"
    # `push_when` spans BOTH providers — the client renders the server's answer, never guesses it.
    # The fixture jsonl was written just now, so Claude's session is live -> delivered this turn.
    assert dn["push_when"] == "turn", dn.get("push_when")
    assert pa["push_when"] == "none", "auggie: no hook at all -> push queues but can't deliver"
    # …and the same helper says "wake" once that session goes quiet, which is what stops the UI
    # promising "this turn" to a session with no turn in flight.
    assert push_when(True, 0, LIVE_WINDOW) == "wake", "idle claude session -> lands on wake"
    assert push_when(True, 1, LIVE_WINDOW) == "turn", "just inside the live window -> this turn"
    assert push_when(False, LIVE_WINDOW, LIVE_WINDOW) == "none", "no drain beats liveness"

    # Auggie: approximate per-todo timings recovered by NAME, not id -- add_tasks/update_tasks
    # key a task by a short per-call id that does NOT match the task-storage file's uuid (see
    # _auggie_resolve's docstring), so a todo's timing is recovered by matching its NAME back to
    # that chat-side id space via every add_tasks/update_tasks tool_result_node's echoed
    # "UUID:<id> NAME:<name> DESCRIPTION:…" text. A name pinning down exactly one chat-side id
    # gets real timings from that id's update_tasks transitions; a name that collides across TWO
    # different chat-side ids ("Dup Task" below, from two unrelated tasks that happen to share a
    # title) is ambiguous and MUST come back null rather than guessing either one's timing.
    _wtask("root2", name="Current Task List", description="Root task for conversation Y",
           subTasks=["tu1", "tdup"])
    _wtask("tu1", name="Unique Task", state="COMPLETE", subTasks=[])
    _wtask("tdup", name="Dup Task", state="COMPLETE", subTasks=[])

    def _utcall(cid, task_id, state):
        return {"tool_use": {"tool_name": "update_tasks", "tool_use_id": cid,
                             "input_json": json.dumps({"tasks": [{"task_id": task_id, "state": state}]})}}

    def _utresult(cid, task_id, name, marker):
        return {"tool_result_node": {"tool_use_id": cid,
                "content": ("Task list updated successfully. Created: 0, Updated: 1, Deleted: 0.\n\n"
                            "# Task Changes\n\n## Updated Tasks\n\n%s UUID:%s NAME:%s DESCRIPTION:desc"
                            % (marker, task_id, name))}}
    T1, T2, T3, T4 = ("2026-07-01T10:00:00.000Z", "2026-07-01T10:05:00.000Z",
                      "2026-07-01T10:10:00.000Z", "2026-07-01T10:15:00.000Z")
    chat2 = [
        {"finishedAt": T1, "exchange": {"response_nodes": [_utcall("ut1", "u1chat", "IN_PROGRESS")]}},
        {"finishedAt": T1, "exchange": {"request_nodes": [_utresult("ut1", "u1chat", "Unique Task", "[/]")]}},
        {"finishedAt": T2, "exchange": {"response_nodes": [_utcall("ut2", "u1chat", "COMPLETE")]}},
        {"finishedAt": T2, "exchange": {"request_nodes": [_utresult("ut2", "u1chat", "Unique Task", "[x]")]}},
        {"finishedAt": T3, "exchange": {"response_nodes": [_utcall("ut3", "dupA", "COMPLETE")]}},
        {"finishedAt": T3, "exchange": {"request_nodes": [_utresult("ut3", "dupA", "Dup Task", "[x]")]}},
        {"finishedAt": T4, "exchange": {"response_nodes": [_utcall("ut4", "dupB", "COMPLETE")]}},
        {"finishedAt": T4, "exchange": {"request_nodes": [_utresult("ut4", "dupB", "Dup Task", "[x]")]}},
    ]
    with open(os.path.join(config.AUGGIE_SESSIONS, "sess2.json"), "w") as fh:
        json.dump({"sessionId": "sess2", "modified": "2026-07-01T10:20:00Z",
                   "customTitle": "Timings test", "rootTaskUuid": "root2",
                   "chatHistory": chat2}, fh)
    pa2 = parse_auggie("sess2")
    assert pa2["todo_times_approximate"] is True, "Auggie's name-matched timings must be flagged approximate"
    by_content = {t["content"]: t for t in pa2["todos"]}
    assert by_content["Unique Task"]["started_at"] == _ts_epoch(T1), by_content["Unique Task"]
    assert by_content["Unique Task"]["ended_at"] == _ts_epoch(T2), by_content["Unique Task"]
    assert by_content["Dup Task"]["started_at"] is None and by_content["Dup Task"]["ended_at"] is None, \
        "a name colliding across two different chat-side ids must stay null, never a guess: %r" % by_content["Dup Task"]

    # PR data on the session-LIST dict (control-room board tile "PR number if any"): only a
    # `gh pr create` the session itself ran counts -- a PR merely mentioned in narration must
    # not light up a tile. Cached in _META_CACHE alongside the rest of the session's meta and
    # resolved via claude.py's _fill_pr (both fixtures below are ended AND freshly-written, so
    # their mtime is "now" -- inside LIVE_WINDOW, the only sessions a Landed tile could ever be).
    dpr = os.path.join(pdir, "-repo-x-pr"); os.makedirs(dpr)
    def _mkpr(fn, rows):
        p = os.path.join(dpr, fn + ".jsonl")
        with open(p, "w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return p
    def _prhead(cwd):
        return {"cwd": cwd, "entrypoint": "cli", "timestamp": "2026-08-01T09:00:00Z",
                "type": "user", "message": {"role": "user", "content": "ship it"}}
    PR_CREATE_CALL = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "gh pr create --fill"}}]}}
    PR_CREATE_RESULT = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "c1",
         "content": "https://github.com/acme/widget/pull/101 created"}]}}
    PR_DONE = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Opened the PR, all done."}]}}
    _mkpr("sess_pr_created", [_prhead("/repo/x/pr"), PR_CREATE_CALL, PR_CREATE_RESULT, PR_DONE])
    # a PR only NARRATED about (never created) must not surface -- the list-path scan never
    # calls collect_prs on plain assistant text at all, matching parse_session's own
    # created=False default for narration (see collect_prs's narr-only calls at claude.py:900).
    PR_MENTION = {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "see https://github.com/acme/other/pull/55 for context"}]}}
    _mkpr("sess_pr_mentioned", [_prhead("/repo/x/pr2"), PR_MENTION, PR_DONE])
    ls3 = {s["id"]: s for s in list_sessions()}
    assert ls3["sess_pr_created"]["pr_num"] == "101", ls3["sess_pr_created"]
    assert ls3["sess_pr_created"]["pr_url"] == "https://github.com/acme/widget/pull/101", ls3["sess_pr_created"]
    assert not ls3["sess_pr_mentioned"]["pr_num"] and not ls3["sess_pr_mentioned"]["pr_url"], \
        "a PR only narrated about, never created, must not surface on the list dict: %r" % ls3["sess_pr_mentioned"]

    # config.json override precedence for the browser-editable runtime settings (Config
    # dialog -> POST /api/config -> server.py, which writes config.json; config.py itself
    # never touches the file, see its module comment -- these resolve functions are pure,
    # taking the already-loaded overrides dict as an argument). MAX_TERMS has all three
    # layers (an env var AND a built-in default), so one key pins down the whole chain:
    # config.json > env var > built-in default.
    os.environ["BOB_MAX_TERMS"] = "20"
    try:
        assert config.resolve_max_terms({}) == 20, "env var must beat the built-in default"
        assert config.resolve_max_terms({"MAX_TERMS": 30}) == 30, "config.json override must beat the env var"
    finally:
        del os.environ["BOB_MAX_TERMS"]
    assert config.resolve_max_terms({}) == 12, "built-in default once neither override nor env is set"
    # The allowlist: POST /api/config's real gate is `key not in config.EDITABLE`
    # (server.py) -- a bogus key must never validate, and BOB_AUTH must never be a
    # member on purpose (writing a password from a browser into a plaintext file is a
    # security regression, not a convenience -- see config.py's AUTH comment).
    assert "MAX_TERMS" in config.EDITABLE
    assert "BYPASS_PERMISSIONS" in config.EDITABLE and config.resolve_bypass_permissions({"BYPASS_PERMISSIONS": False}) is False and config.resolve_bypass_permissions({"BYPASS_PERMISSIONS": "off"}) is True
    assert "TERM_IDLE_TTL_MIN" in config.EDITABLE and "TERM_IDLE_TTL_MIN" not in config.RESTART_REQUIRED
    _ttl_env0 = os.environ.get("BOB_TERM_IDLE_TTL_MIN")
    os.environ["BOB_TERM_IDLE_TTL_MIN"] = "10"
    try:
        assert config.resolve_term_idle_ttl_min({}) == 10, "env beats default"
        assert config.resolve_term_idle_ttl_min({"TERM_IDLE_TTL_MIN": 99}) == 99, "config.json beats env"
        assert config.resolve_term_idle_ttl_min({"TERM_IDLE_TTL_MIN": 99999}) == 1440, "clamped high"
        assert config.resolve_term_idle_ttl_min({"TERM_IDLE_TTL_MIN": 0}) == 1, "clamped low"
        os.environ["BOB_TERM_IDLE_TTL_MIN"] = "junk"
        assert config.resolve_term_idle_ttl_min({}) == 30, "garbage env falls back to default"
        del os.environ["BOB_TERM_IDLE_TTL_MIN"]
        assert config.resolve_term_idle_ttl_min({}) == 30, "built-in default is 30 minutes"
    finally:
        if _ttl_env0 is None:
            os.environ.pop("BOB_TERM_IDLE_TTL_MIN", None)
        else:
            os.environ["BOB_TERM_IDLE_TTL_MIN"] = _ttl_env0
    assert "SNAPSHOT_TTL_MIN" in config.EDITABLE and "SNAPSHOT_TTL_MIN" not in config.RESTART_REQUIRED
    assert all(k in config.EDITABLE and k not in config.RESTART_REQUIRED for k in ("PENDING_INTERVAL", "PENDING_CLEAN"))
    assert "TERM_THEME" in config.EDITABLE and "TERM_THEME" not in config.RESTART_REQUIRED and config.resolve_term_theme({}) == "black" and config.VALIDATORS["TERM_THEME"]("light") == (False, None)
    assert config.interval_seconds("3m") == 7776000
    _snap_env0 = os.environ.get("BOB_SNAPSHOT_TTL_MIN")
    os.environ["BOB_SNAPSHOT_TTL_MIN"] = "10"
    try:
        assert config.resolve_snapshot_ttl_min({}) == 10, "env beats default"
        assert config.resolve_snapshot_ttl_min({"SNAPSHOT_TTL_MIN": 99}) == 99, "config.json beats env"
        assert config.resolve_snapshot_ttl_min({"SNAPSHOT_TTL_MIN": 99999}) == 1440, "clamped high"
        assert config.resolve_snapshot_ttl_min({"SNAPSHOT_TTL_MIN": 0}) == 1, "clamped low"
        os.environ["BOB_SNAPSHOT_TTL_MIN"] = "junk"
        assert config.resolve_snapshot_ttl_min({}) == 30, "garbage env falls back to default"
        del os.environ["BOB_SNAPSHOT_TTL_MIN"]
        assert config.resolve_snapshot_ttl_min({}) == 30, "built-in default is 30 minutes"
    finally:
        if _snap_env0 is None:
            os.environ.pop("BOB_SNAPSHOT_TTL_MIN", None)
        else:
            os.environ["BOB_SNAPSHOT_TTL_MIN"] = _snap_env0
    with mock.patch.object(term_vt.subprocess, "run", return_value=mock.Mock(returncode=0,
            stdout=" 100 1 100\n 200 100 200\n 201 100 100\n 300 999 300\n")):
        assert term_vt._claude_work_children(100) == [200], "only own-group-escaping tool shells are work"
    # idle TTL ignores viewers: a displayed pty still idles out; a live HOLD still defers it
    _q = term_vt.Pty(); _q.viewers = 1; _q.live_hold = 0.0
    _q.last_active = time.time() - config.TERM_IDLE_TTL_MIN * 60 - 5
    assert term_vt._idle_due(_q, time.time()), "a terminal a pane merely displays must still idle out"
    _q.live_hold = time.time() + 60
    assert not term_vt._idle_due(_q, time.time()), "a _session_live HOLD still defers the reap"
    _q.live_hold = 0.0; _q.login = "claudeai"
    assert not term_vt._idle_due(_q, time.time()), "a login pty is bounded by LOGIN_WATCH_MAX, not the idle TTL"
    # idle TTL vs a session live elsewhere: a Claude pty whose transcript was just written is held
    _p = term_vt.Pty()
    _p.mode, _p.session = "resume", "S"
    assert term_vt._pty_session_ids(_p) == ("S",), "a resume pty runs its own session"
    _p.fd, _p.screen = 0, object()
    with mock.patch("bob.providers.claude.session_last_active", create=True, return_value=time.time()), \
         mock.patch.object(term_vt, "_foreground_is_claude", return_value=True):
        assert term_vt._session_live(_p, time.time()), "a live-elsewhere session must hold off the idle reap"
        _p.forked = True
        assert not term_vt._session_live(_p, time.time()), "a forked copy must not borrow its parent's liveness"
    # taking over an unwatched daemon-client pane: only an exact `claude attach <short>` qualifies
    for _args, _want in (("/x/.local/bin/claude attach ab12cd34", "ab12cd34"),
                         ("claude --resume ab12cd34", ""), ("claude attach ab12cd34 5", "")):
        with mock.patch.object(term_vt.subprocess, "run", return_value=mock.Mock(stdout=_args + "\n")):
            assert term_vt._thin_client_short(1) == _want, "thin-client detection: %r" % _args
    assert "BOB_AUTH" not in config.EDITABLE, "BOB_AUTH must never be browser-writable"
    assert "NOT_A_REAL_KEY" not in config.EDITABLE, "a non-allowlisted key must never validate"
    # Same invariant, one level down: TUNNEL_ON (child-process-alive) must never be flippable
    # through the general-purpose POST /api/tunnel route (config.TUNNEL_EDITABLE) -- only
    # tunnel.start()/stop()/autostart() may set it, so a client can never fake "on" without
    # an actual cloudflared child (see tunnel.py's module docstring and config.py's Tunnel
    # management section).
    assert "TUNNEL_ON" not in config.TUNNEL_EDITABLE, "TUNNEL_ON must never be browser-writable"
    # tunnel.via_tunnel() is the one thing that decides which credential (TUNNEL_USER/PASS
    # vs BOB_AUTH) a request is judged against (server.py's Handler._cred()) -- it must
    # key off cloudflared's own Cf-Connecting-Ip/Cf-Ray headers, never assume "via tunnel" by
    # default, since that would apply the WRONG credential to a plain loopback/LAN request.
    assert tunnel.via_tunnel({"Cf-Connecting-Ip": "1.2.3.4"}) is True, \
        "a request carrying Cf-Connecting-Ip must be recognised as arriving via the tunnel"
    assert tunnel.via_tunnel({}) is False, \
        "a request with neither cloudflared header must never be treated as via-tunnel"

    # --- needs-input-waiting: shared-shape fields, blocked-job waiting, read-only predicate ---
    # (1) every all_sessions() row carries bool `resumable` + str `needs`, set at the registry
    # seam: resumable only for the unprefixed (Claude) provider; `needs` "" unless a job blocks.
    _nw_save = (config.PROJECTS, config.AUGMENT_DIR, config.AUGGIE_SESSIONS,
                config.JOBS_DIR, config.DAEMON_ROSTER)
    try:
        _nw_p = tempfile.mkdtemp(); _nw_a = tempfile.mkdtemp(); _nw_j = tempfile.mkdtemp()
        config.PROJECTS = _nw_p; config.AUGMENT_DIR = _nw_a
        config.AUGGIE_SESSIONS = os.path.join(_nw_a, "sessions"); os.makedirs(config.AUGGIE_SESSIONS)
        config.JOBS_DIR = _nw_j
        config.DAEMON_ROSTER = os.path.join(_nw_j, "no-roster.json")      # absent -> no live shorts
        _AUGGIE_LIST_CACHE.clear()
        _nwd = os.path.join(_nw_p, "-repo-nw"); os.makedirs(_nwd)
        with open(os.path.join(_nwd, "nwsess.jsonl"), "w") as fh:
            fh.write(json.dumps({"cwd": "/repo/nw", "entrypoint": "cli", "timestamp": "2026-06-01T10:00:00Z",
                                 "message": {"role": "user", "content": "do it"}}) + "\n")
        with open(os.path.join(config.AUGGIE_SESSIONS, "nwaug.json"), "w") as fh:
            json.dump({"sessionId": "nwaug", "modified": "2026-06-27T05:48:03Z", "customTitle": "aug",
                       "chatHistory": []}, fh)
        _nw_rows = all_sessions()
        _nw_by = {r["id"]: r for r in _nw_rows}
        assert "nwsess" in _nw_by and "auggie:nwaug" in _nw_by, sorted(_nw_by)
        for r in _nw_rows:
            assert isinstance(r.get("resumable"), bool), ("resumable must be a bool on every row", r["id"])
            assert isinstance(r.get("needs"), str), ("needs must be a str on every row", r["id"])
        assert _nw_by["nwsess"]["resumable"] is True, "a Claude row is natively resumable"
        assert _nw_by["auggie:nwaug"]["resumable"] is False, "an Auggie row is not"
        assert _nw_by["nwsess"]["needs"] == "" and _nw_by["auggie:nwaug"]["needs"] == "", "needs defaults to ''"

        # (2) a blocked daemon job marks its Claude session waiting + needs=question, only while
        # its short is in the live roster (supervisor + worker pid = this process).
        os.makedirs(os.path.join(_nw_j, "nwjob"))
        with open(os.path.join(_nw_j, "nwjob", "state.json"), "w") as fh:
            json.dump({"state": "blocked", "sessionId": "nwsess", "daemonShort": "nwjob",
                       "needs": "Approve the deploy?"}, fh)
        _nw_ro = os.path.join(_nw_j, "roster.json")
        with open(_nw_ro, "w") as fh:
            json.dump({"supervisorPid": os.getpid(), "workers": {"nwjob": {"pid": os.getpid()}}}, fh)
        config.DAEMON_ROSTER = _nw_ro
        _nw_r = {r["id"]: r for r in all_sessions()}["nwsess"]
        assert _nw_r["waiting"] is True, "a live blocked job must mark its session waiting"
        assert "Approve the deploy?" in _nw_r["needs"], _nw_r["needs"]
        with open(_nw_ro, "w") as fh:
            json.dump({"supervisorPid": os.getpid(), "workers": {}}, fh)   # job absent from roster
        _nw_r = {r["id"]: r for r in all_sessions()}["nwsess"]
        assert _nw_r["waiting"] is False and _nw_r["needs"] == "", "a stale (non-roster) blocked job is ignored"

        # (2b) job_inflight: a live job's in-flight tasks minus drainable monitors (idle-TTL guard)
        from bob.providers import claude as _nw_cl
        with open(os.path.join(_nw_j, "nwjob", "state.json"), "w") as fh:
            json.dump({"sessionId": "nwsess", "inFlight": {"tasks": 2, "drainableMonitors": 1, "kinds": ["local_agent"]}}, fh)
        with open(_nw_ro, "w") as fh:
            json.dump({"supervisorPid": os.getpid(), "workers": {"nwjob": {"pid": os.getpid(), "sessionId": "nwsess"}}}, fh)
        assert _nw_cl.job_inflight("nwsess") == 1, "live job: tasks - drainableMonitors"
        assert _nw_cl.job_inflight("auggie:nwaug") == 0, "no Claude job for an Auggie id"
    finally:
        (config.PROJECTS, config.AUGMENT_DIR, config.AUGGIE_SESSIONS,
         config.JOBS_DIR, config.DAEMON_ROSTER) = _nw_save
        _AUGGIE_LIST_CACHE.clear()

    # (3) tunnel read-only predicate (no server in _run(), so predicate level): fails closed, and
    # _local_caller distinguishes a tunnel/LAN caller from true loopback.
    _nw_env = os.environ.pop("BOB_TUNNEL_READONLY", None)
    try:
        assert config.resolve_tunnel_readonly({}) is False, "read-only is off by default"
        assert config.resolve_tunnel_readonly({"TUNNEL_READONLY": "true"}) is True, "non-bool fails closed"
        assert config.resolve_tunnel_readonly([]) is True, "non-dict overrides fail closed"
        from bob import server as _nw_srv

        class _NwH:
            def __init__(self, ip, headers=None):
                self.client_address = (ip, 1)
                self.headers = dict(headers or {})
        assert _nw_srv._local_caller(_NwH("127.0.0.1", {"CF-Connecting-IP": "1.2.3.4"}))[0] is False, \
            "a Cf-Connecting-Ip request is never local"
        assert _nw_srv._local_caller(_NwH("192.168.1.9"))[0] is False, "a LAN peer is never local"
        _nw_auth = config.AUTH
        config.AUTH = ""   # the Host (DNS-rebinding) check only applies with auth off
        try:
            assert _nw_srv._local_caller(_NwH("127.0.0.1", {"Host": "localhost:8790"}))[0] is True, \
                "loopback with no proxy header is local"
            assert _nw_srv._local_caller(_NwH("127.0.0.1"))[0] is False, \
                "auth off: a loopback peer with no Host header is refused (DNS-rebinding guard)"
            assert _nw_srv._local_caller(_NwH("127.0.0.1", {"Host": "evil.example"}))[0] is False, \
                "auth off: a loopback peer with a non-loopback Host is refused"
        finally:
            config.AUTH = _nw_auth
    finally:
        if _nw_env is not None:
            os.environ["BOB_TUNNEL_READONLY"] = _nw_env

    # session-LIST `now_line` (a short "what's it doing right now" board-tile phrase) and
    # `model` (its current model id) -- both ride the SAME bounded tail read _tail_scan
    # already does for waiting/ended (providers/claude.py), cached in the same mtime-keyed
    # _META_CACHE entry as pr_num/pr_url/etc, no second read or cache. `now_line` is
    # LIVE-gated (idle/ended sessions get "" for free); `model` is NOT -- a session still
    # reports its last known model whether live or idle.
    NOW_TXT = {"type": "assistant", "message": {"model": "claude-opus-9-test", "content": [
        {"type": "text", "text": "Working through the retry-backoff edge cases in the client now"}]}}
    NOW_TOOL = {"type": "assistant", "message": {"model": "claude-opus-9-test", "content": [
        {"type": "tool_use", "id": "nt1", "name": "Bash", "input": {"command": "pytest -q"}}]}}
    p_now_live = _mklines("s_now_live", [UMSG, NOW_TXT, NOW_TOOL])
    p_now_idle = _mklines("s_now_idle", [UMSG, NOW_TXT, NOW_TOOL])
    os.utime(p_now_live, (time.time(), time.time()))
    os.utime(p_now_idle, (time.time() - LIVE_WINDOW - 100, time.time() - LIVE_WINDOW - 100))
    ls_now = {s["id"]: s for s in list_sessions()}
    assert ls_now["s_now_live"]["now_line"].startswith("Working through the retry-backoff"), \
        "live session, last block a tool_use (not ended) -> narration fallback surfaces: %r" % ls_now["s_now_live"]
    assert ls_now["s_now_live"]["model"] == "claude-opus-9-test", ls_now["s_now_live"]
    assert ls_now["s_now_idle"]["now_line"] == "", \
        "idle session must get \"\" even with the exact same narration sitting in its tail"
    assert ls_now["s_now_idle"]["model"] == "claude-opus-9-test", \
        "model is NOT liveness-gated -- an idle session still reports its last known model: %r" % ls_now["s_now_idle"]

    # same two fields on Auggie's session-LIST dict -- one shared shape, not a second mechanism.
    with open(os.path.join(config.AUGGIE_SESSIONS, "sess_now.json"), "w") as fh:
        json.dump({"sessionId": "sess_now", "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "chatHistory": [
                       {"finishedAt": "2026-06-27T05:47:50Z",
                        "exchange": {"request_message": "start", "response_text": "Refactoring the retry queue now",
                                     "model_id": "claude-sonnet-9-test"}},
                       # a later, still-pending exchange with no model_id yet -- must not blank out
                       # the last KNOWN model (see _auggie_current_model's backward scan)
                       {"finishedAt": "2026-06-27T05:48:00Z", "exchange": {"request_message": "continue"}},
                   ]}, fh)
    _AUGGIE_LIST_CACHE.clear()
    al_now = {s["id"]: s for s in list_auggie()}
    assert al_now["auggie:sess_now"]["now_line"] == "Refactoring the retry queue now", al_now["auggie:sess_now"]
    assert al_now["auggie:sess_now"]["model"] == "claude-sonnet-9-test", al_now["auggie:sess_now"]

    # Augment-ext (VSCode/Cursor extension): no chat transcript at all -> `model` is honestly
    # "" always; `now_line` still works off the todo tree alone (see augment_ext.py's _list).
    ext_ws2 = os.path.join(config.VSCODE_WS_ROOT, "wshash-now")
    ext_tasks2 = os.path.join(ext_ws2, "Augment.vscode-augment", "augment-user-assets", "task-storage", "tasks")
    os.makedirs(ext_tasks2)
    with open(os.path.join(ext_ws2, "workspace.json"), "w") as fh:
        json.dump({"folder": "file:///x/now-proj"}, fh)
    with open(os.path.join(ext_tasks2, "root.json"), "w") as fh:
        json.dump({"uuid": "root", "name": "Current Task List", "subTasks": ["t1"]}, fh)
    with open(os.path.join(ext_tasks2, "t1.json"), "w") as fh:
        json.dump({"uuid": "t1", "name": "wire up retries", "state": "IN_PROGRESS"}, fh)
    now_ep = AugmentVscodeProvider()
    now_erow = next(r for r in now_ep.list() if r["id"] == "augment-vscode:wshash-now:root")
    assert now_erow["now_line"] == "▶ wire up retries", now_erow
    assert now_erow["model"] == "", "augment-ext has no chat transcript -- model must be \"\", never a guess"

    # ---- fail_cmd: board "failing" tile signal -- session-LIST dict only, every provider ----
    # Claude: providers/claude.py's _tail_scan tracks a Bash tool_use's id -> command text, then
    # a later tool_result's is_error flag decides pass/fail; "latest wins", like model/last_text.
    FAIL_BASH = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "fb1", "name": "Bash", "input": {"command": "pytest -q --maxfail=1"}}]}}
    def _fail_result(is_error):
        return {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "fb1", "is_error": is_error, "content": "x"}]}}
    fc_dir = tempfile.mkdtemp()
    def _fc_write(fn, rows):
        p = os.path.join(fc_dir, fn)
        with open(p, "w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return p
    p_failed = _fc_write("failed.jsonl", [FAIL_BASH, _fail_result(True)])
    p_passed = _fc_write("passed.jsonl", [FAIL_BASH, _fail_result(False)])
    p_norun = _fc_write("norun.jsonl", [{"type": "user", "message": {"role": "user", "content": "hi"}}])
    assert _tail_scan(p_failed)["fail_cmd"] == "pytest -q --maxfail=1", _tail_scan(p_failed)
    assert _tail_scan(p_passed)["fail_cmd"] is None, "a later PASS clears an earlier FAIL"
    assert _tail_scan(p_norun)["fail_cmd"] is None, "no Bash tool_use at all -> honestly None, not a crash"
    # EDGE CASE: a truncated/malformed trailing line must not blow up the tail scan, and a
    # valid Bash failure seen before the garbage still counts.
    p_trunc = _fc_write("trunc.jsonl", [])
    with open(p_trunc, "w") as fh:
        fh.write(json.dumps(FAIL_BASH) + "\n")
        fh.write(json.dumps(_fail_result(True)) + "\n")
        fh.write('{"type": "user", "message": {"content": [{"type": "tool_resu\n')   # cut mid-line
    assert _tail_scan(p_trunc)["fail_cmd"] == "pytest -q --maxfail=1", _tail_scan(p_trunc)

    # wired onto the real session-LIST dict (list_sessions()), not just _tail_scan in isolation
    dfc = os.path.join(pdir, "-x-failcmd"); os.makedirs(dfc)
    _mk(dfc, "s_fail.jsonl", "/x", "cli", "2026-06-02T09:00:00Z", "run the suite")
    with open(os.path.join(dfc, "s_fail.jsonl"), "a") as fh:
        fh.write(json.dumps(FAIL_BASH) + "\n")
        fh.write(json.dumps(_fail_result(True)) + "\n")
    _mk(dfc, "s_pass.jsonl", "/x", "cli", "2026-06-02T09:00:00Z", "run the suite")
    with open(os.path.join(dfc, "s_pass.jsonl"), "a") as fh:
        fh.write(json.dumps(FAIL_BASH) + "\n")
        fh.write(json.dumps(_fail_result(False)) + "\n")
    # EDGE CASE: no "cwd" field on any line -- must not crash, must fall back to "".
    with open(os.path.join(dfc, "s_nocwd.jsonl"), "w") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": "go, no cwd anywhere"}}) + "\n")
    ls_fc = {s["id"]: s for s in list_sessions()}
    assert ls_fc["s_fail"]["fail_cmd"] == "pytest -q --maxfail=1", ls_fc["s_fail"]
    assert ls_fc["s_fail"]["todo_total"] == 0, "the new field coexists fine with a session that has no todos"
    assert "fail_cmd" in ls_fc["s_pass"] and ls_fc["s_pass"]["fail_cmd"] is None, ls_fc["s_pass"]
    assert ls_fc["s_nocwd"]["cwd"] == "", "missing cwd field -> empty string, not a crash"
    assert "fail_cmd" in ls_fc["s_nocwd"] and ls_fc["s_nocwd"]["fail_cmd"] is None, ls_fc["s_nocwd"]

    # Auggie: same signal off launch-process tool_use / tool_result_node pairs (zero extra I/O --
    # the chatHistory is already loaded), same "latest wins" rule.
    assert _auggie_fail_cmd(None) is None, "no chatHistory at all -> honestly None"
    assert _auggie_fail_cmd([]) is None
    err_chat = [
        {"exchange": {"response_nodes": [{"tool_use": {"tool_name": "launch-process", "tool_use_id": "lp1",
                                                         "input_json": json.dumps({"command": "npm test"})}}]}},
        {"exchange": {"request_nodes": [{"tool_result_node": {"tool_use_id": "lp1", "is_error": True}}]}},
    ]
    assert _auggie_fail_cmd(err_chat) == "npm test", _auggie_fail_cmd(err_chat)
    ok_chat = [
        {"exchange": {"response_nodes": [{"tool_use": {"tool_name": "launch-process", "tool_use_id": "lp2",
                                                         "input_json": json.dumps({"command": "npm test"})}}]}},
        {"exchange": {"request_nodes": [{"tool_result_node": {"tool_use_id": "lp2", "is_error": False}}]}},
    ]
    assert _auggie_fail_cmd(ok_chat) is None
    # EDGE CASE: a launch-process call with no matching result at all (still running) -> None.
    pending_chat = [
        {"exchange": {"response_nodes": [{"tool_use": {"tool_name": "launch-process", "tool_use_id": "lp3",
                                                         "input_json": json.dumps({"command": "npm test"})}}]}},
    ]
    assert _auggie_fail_cmd(pending_chat) is None
    # already wired onto sess1's real fixture above (c1 "git commit" ok, c2 "pytest -q" errored,
    # request_nodes processed in that order) -- the LATEST result (c2, failed) wins.
    assert al[0]["fail_cmd"] == "pytest -q", al[0]
    # EDGE CASE: an Auggie session lacking the field entirely (no "chatHistory" key at all in
    # the on-disk JSON, not merely an empty list) -- must not crash, must come back None.
    with open(os.path.join(config.AUGGIE_SESSIONS, "sess_nofield.json"), "w") as fh:
        json.dump({"sessionId": "sess_nofield", "modified": "2026-06-27T05:48:03Z"}, fh)
    _AUGGIE_LIST_CACHE.clear()
    al_nf = {s["id"]: s for s in list_auggie()}
    assert al_nf["auggie:sess_nofield"]["fail_cmd"] is None, al_nf["auggie:sess_nofield"]
    _AUGGIE_LIST_CACHE.clear()

    # Augment-ext (VSCode/Cursor extension): no command/tool-result stream at all -> honestly
    # None, always -- never a guess, never omitted (augment_ext.py's _list()).
    assert now_erow["fail_cmd"] is None and "fail_cmd" in now_erow, now_erow

    # registry.all_sessions() guarantees the key on EVERY session regardless of provider
    # (registry.py:89's setdefault) -- spot-check across every source populated above.
    by_all = {s["id"]: s for s in all_sessions()}
    for _sid in ("s_fail", "s_pass", "auggie:sess1", "augment-vscode:wshash-now:root"):
        assert "fail_cmd" in by_all[_sid], "%s missing fail_cmd on the list dict" % _sid
    assert by_all["s_fail"]["fail_cmd"] == "pytest -q --maxfail=1", by_all["s_fail"]

    # a provider that FORGETS to set fail_cmd at all must still get it defaulted to None by the
    # shared seam's setdefault -- never a KeyError reaching the client.
    class _NoFailCmdProvider:
        prefix = "nofc:"
        def available(self):
            return True
        def list(self):
            return [{"id": "nofc:x", "mtime": time.time()}]   # no "fail_cmd" key at all
    import bob.registry as _registry_mod
    _orig_providers = _registry_mod.PROVIDERS
    _registry_mod.PROVIDERS = _orig_providers + [_NoFailCmdProvider()]
    try:
        row = next(s for s in all_sessions() if s["id"] == "nofc:x")
        assert row["fail_cmd"] is None, "setdefault must backfill a missing fail_cmd as None: %r" % row
    finally:
        _registry_mod.PROVIDERS = _orig_providers

    # ---- flag_text: the flag badge's text -- list dict AND detail dict, both providers ----
    config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
    save_flags([
        {"id": 1, "session": "s_wait", "note": "first note", "resolved": False},
        {"id": 2, "session": "s_wait", "note": "latest note wins", "resolved": False},
        {"id": 3, "session": "auggie:sess1", "note": "auggie flag text", "resolved": False},
        {"id": 4, "session": "s_done", "note": "resolved, must not count", "resolved": True},
    ])
    by_ft = {s["id"]: s for s in all_sessions()}
    assert by_ft["s_wait"]["flag_text"] == "latest note wins", by_ft["s_wait"]   # append-only -> last unresolved wins
    assert by_ft["auggie:sess1"]["flag_text"] == "auggie flag text", by_ft["auggie:sess1"]
    assert by_ft["s_done"]["flag_text"] is None, "no OPEN flag -> None, never omitted or stale"
    assert "flag_text" in by_ft["augment-vscode:wshash-now:root"], "key always present, even unflagged"
    assert by_ft["augment-vscode:wshash-now:root"]["flag_text"] is None

    dft_wait = parse_any("s_wait")
    assert dft_wait["flag_text"] == "latest note wins", dft_wait["flag_text"]
    dft_auggie = parse_any("auggie:sess1")
    assert dft_auggie["flag_text"] == "auggie flag text", dft_auggie["flag_text"]
    dft_done = parse_any("s_done")
    # header line: both providers carry `headline` + `cost` from the shared seam (default mode "summary";
    # neither fixture is a background job, so both fall back to their newest narration)
    for _hd in (dft_wait, dft_auggie):
        assert _hd["headline"]["mode"] == "summary" and _hd["headline"]["source"] in ("narration", "none"), _hd["headline"]
        assert "total_usd" in _hd["cost"] and _hd["job"] is None
    assert dft_auggie["headline"]["source"] == "narration" and dft_auggie["headline"]["text"], dft_auggie["headline"]
    assert dft_done["flag_text"] is None, "detail dict: no open flag -> honestly None"
    os.unlink(config.FLAGS_FILE)

    # ---- term_attached (detail dict only) + pinned (detail dict, true AND false) ----
    _pins_snap3 = config.PINS_FILE
    config.PINS_FILE = tempfile.mktemp(suffix=".json")
    _save_json(config.PINS_FILE, [])   # nothing pinned yet
    assert parse_any("s_done")["term_attached"] is False, "no open terminal at all -> not attached"
    assert parse_any("auggie:sess1")["term_attached"] is False
    assert parse_any("s_done")["pinned"] is False, "not in pins.json -> False, never merely absent"

    _ptys_snapshot = dict(term_vt.PTYS)
    term_vt.PTYS.clear()
    try:
        pt = term_vt.Pty(tid="fake-term-1")
        pt.session = "s_done"
        pt.exact_sid = "s_done"  # Bob-issued session identity
        pt.mode = "resume"   # _attached_pty = the pty RUNNING the session (a dedicated resume pty)
        pt.done = False
        term_vt.PTYS[pt.id] = pt
        with mock.patch("bob.term_vt._foreground_is_claude", return_value=True):
            assert parse_any("s_done")["term_attached"] is True, \
                "an open pty for this session with claude in the foreground -> attached"
        with mock.patch("bob.term_vt._foreground_is_claude", return_value=False):
            assert parse_any("s_done")["term_attached"] is False, \
                "an open pty exists but claude isn't the foreground process -> not attached"
        # a FINISHED pty (done=True) for this session must not count as attached
        pt.done = True
        with mock.patch("bob.term_vt._foreground_is_claude", return_value=True):
            assert parse_any("s_done")["term_attached"] is False, "a done pty must not count as attached"
        # a live pty against a DIFFERENT session must not leak onto this one (both providers)
        pt2 = term_vt.Pty(tid="fake-term-2")
        pt2.session = "auggie:sess1"
        pt2.exact_sid = "auggie:sess1"
        pt2.mode = "resume"   # _attached_pty = the pty RUNNING the session (a dedicated resume pty)
        pt2.done = False
        term_vt.PTYS[pt2.id] = pt2
        with mock.patch("bob.term_vt._foreground_is_claude", return_value=True):
            assert parse_any("s_done")["term_attached"] is False, "another session's pty must not attach here"
            assert parse_any("auggie:sess1")["term_attached"] is True, "...but it does attach to ITS OWN session"
    finally:
        term_vt.PTYS.clear()
        term_vt.PTYS.update(_ptys_snapshot)

    _save_json(config.PINS_FILE, ["s_done", "auggie:sess1"])
    assert parse_any("s_done")["pinned"] is True, "pinned session -> detail dict must say so"
    assert parse_any("auggie:sess1")["pinned"] is True
    assert parse_any("s_wait")["pinned"] is False, "un-pinned session -> False, not merely absent"
    os.unlink(config.PINS_FILE)
    config.PINS_FILE = _pins_snap3

    # ---- brand mark ---------------------------------------------------------------
    # The logo is ONE shared #brandMark symbol (index.html) that both dashboards
    # <use>; its colours come from --brand-plate/--brand-dot + currentColor, set per
    # theme by each shell. Before this, the control-room rail drew a generic outlined
    # sparkle and the classic mark hardcoded the dark-theme palette (broken in light).
    import bob as _ait
    _WEB = os.path.join(os.path.dirname(_ait.__file__), "web")
    def _read(n):
        with open(os.path.join(_WEB, n), encoding="utf-8") as _fh:
            return _fh.read()
    _idx, _appcss = _read("index.html"), _read("app.css")
    _brdjs, _brdcss = _read("ext_cr_board.js"), _read("ext_cr_board.css")

    assert _idx.count("id=brandMark") == 1, "brand symbol must be defined exactly once -- shared seam, not forked"
    # fallbacks matter: a consumer that forgets the tokens must degrade to the
    # outline form, not an opaque black plate.
    for _tok in ("var(--brand-plate, transparent)", "var(--brand-dot, currentColor)", "currentColor"):
        assert _tok in _idx, "the brand symbol must take %s from the theme, not a literal" % _tok

    # ...scoped to the MARK itself: unrelated chrome (the agent/shell count badges) is
    # free to use a literal hex, but the logo must take every colour from a token.
    import re as _re
    _sprite = _idx.split("<svg class=brandsprite", 1)[1].split("</svg>", 1)[0]
    _logospan = _re.search(r"<span class=logo\b.*?</span>", _idx, _re.S).group(0)
    for _where, _frag in (("brand symbol", _sprite), ("classic logo span", _logospan)):
        for _hex in ("#f5b443", "#29d398", "#11161f"):
            assert _hex not in _frag, "%s must not hardcode the dark-theme hex %s" % (_where, _hex)

    # both shells render the same symbol ...
    assert 'use href="#brandMark"' in _idx, "classic sidebar logo must <use> the shared symbol"
    assert 'use href="#brandMark"' in _brdjs, "control-room rail must <use> the shared symbol"
    _railline = next(l for l in _brdjs.splitlines() if "class: 'cr-rail-brand'" in l)
    assert "icon('spark'" not in _railline, "the rail brand must be the product mark, not the generic spark glyph"

    # ... and each defines the tint tokens for its own theme scope
    for _name, _css in (("app.css", _appcss), ("ext_cr_board.css", _brdcss)):
        for _v in ("--brand-plate", "--brand-dot"):
            assert _v in _css, "%s must define %s so the mark tints in both themes" % (_name, _v)

    # ---- OpenRouter gateway: gateway_of / launcher / slots / model_meta / label / config /
    # resume_argv / parse_any meta. Hermetic: the launcher + slot file are temp files, config attrs and
    # os.environ are restored in finally. Both OpenRouter settings are empty by default.
    from bob import gateway as _gw, registry as _reg, term_gate as _tg
    from bob import util as _ut
    assert _gw.gateway_of("openai/gpt-6.1-sol") == "openrouter"
    assert _gw.gateway_of("claude-opus-5-5") == "anthropic" and _gw.gateway_of("opus") == "anthropic"
    assert _gw.gateway_of(None) == "" and _gw.gateway_of("") == "" and _gw.gateway_of("<synthetic>") == ""
    assert _ut.model_label("openai/gpt-6.1-sol") == "gpt-6.1-sol (OpenRouter)"
    assert _ut.model_version("openai/gpt-6.1-sol") is None, "an OpenRouter id has no Anthropic family version"

    _or_keys = ("OR_MODEL_HIGH", "OR_MODEL_MID", "OR_MODEL_LOW")
    _or_saved = {k: os.environ.get(k) for k in _or_keys}
    _cfg_saved = {a: getattr(config, a) for a in ("GATEWAY", "OPENROUTER_LAUNCHER", "OPENROUTER_SLOTS_FILE", "PROJECTS")}
    _or_tmp = tempfile.mkdtemp()
    try:
        for k in _or_keys:
            os.environ.pop(k, None)
        _launch = os.path.join(_or_tmp, "or-launch")
        with open(_launch, "w") as _f:
            _f.write("#!/bin/sh\nexec claude \"$@\"\n")
        os.chmod(_launch, 0o755)
        _slots = os.path.join(_or_tmp, "slots.env")

        # unconfigured (the default): launcher refuses, slots are empty, no silent fallback to `claude`
        config.OPENROUTER_LAUNCHER = config.OPENROUTER_SLOTS_FILE = ""
        assert _gw.launcher("anthropic") == "claude", "anthropic sessions launch via bare `claude`"
        try:
            _gw.launcher("openrouter"); assert False, "an unconfigured OpenRouter launcher must raise"
        except _gw.GatewayError as _e:
            assert "not configured" in str(_e)
        assert _gw.slots() == {} and not _gw.openrouter_configured()
        config.OPENROUTER_LAUNCHER = _launch
        assert _gw.launcher("openrouter") == _launch and _gw.openrouter_configured()

        # slots: file-backed, MID<-HIGH, LOW<-MID, quotes + trailing comment stripped
        config.OPENROUTER_SLOTS_FILE = _slots
        assert _gw.slots() == {}, "a missing slot file is an empty file"
        with open(_slots, "w") as _f:
            _f.write('OR_MODEL_HIGH="openai/gpt-6.1-sol"   # comment\nOR_MODEL_LOW="x/low:floor"\n')
        assert _gw.slots() == {"opus": "openai/gpt-6.1-sol", "sonnet": "openai/gpt-6.1-sol",
                               "haiku": "x/low:floor"}, "file values parsed, quotes+trailing comment stripped"
        os.environ["OR_MODEL_MID"] = "y/mid"                 # process env beats the file
        os.environ["OR_MODEL_HIGH"] = "z/env-high"
        assert _gw.slots()["opus"] == "z/env-high" and _gw.slots()["sonnet"] == "y/mid"
        os.environ.pop("OR_MODEL_MID"); os.environ.pop("OR_MODEL_HIGH")
        os.environ["OR_MODEL_MID"] = "y/mid"                 # distinct MID so HIGH is unambiguous below
        _ma = _gw.model_meta("claude-opus-5-5")
        assert _ma == {"gateway": "anthropic", "model_ladder": ["haiku", "sonnet", "opus", "fable"],
                       "model_hints": {}, "model_slot": None}, _ma
        _mo = _gw.model_meta("openai/gpt-6.1-sol")
        assert _mo["gateway"] == "openrouter" and _mo["model_ladder"] == ["haiku", "sonnet", "opus"]
        assert _mo["model_hints"] == _gw.slots() and _mo["model_slot"] == "opus", _mo
        assert _mo["openrouter_configured"] is True
        assert _gw.model_meta("x/low")["model_slot"] == "haiku", "':floor' suffix ignored when matching a slot"
        assert _gw.model_meta("nobody/else")["model_slot"] is None

        # parse_any: meta gains the gateway keys; an OpenRouter session never gets a model_update
        class _FakeProv:
            def __init__(self, model, prefix=""): self._m = model; self.prefix = prefix
            def parse(self, sid): return {"id": sid, "meta": {"model": self._m}}
        _real_pf = _reg.provider_for
        try:
            _reg.provider_for = lambda sid: _FakeProv("openai/gpt-6.1-sol")
            _pm = _reg.parse_any("claude:zz-or-test")["meta"]
            assert _pm["gateway"] == "openrouter" and _pm["model_slot"] == "opus"
            assert _pm["model_ladder"] == ["haiku", "sonnet", "opus"] and _pm["model_update"] is None
            assert _pm["model_label"] == "gpt-6.1-sol (OpenRouter)"
        finally:
            _reg.provider_for = _real_pf

        # config: GATEWAY is editable, validated, and applied to the plain module global
        assert "GATEWAY" in config.EDITABLE and "OPENROUTER_LAUNCHER" in config.EDITABLE
        _vg = config.VALIDATORS["GATEWAY"]
        assert _vg("anthropic")[0] and _vg("openrouter")[0] and not _vg("bedrock")[0] and not _vg("")[0]
        try:
            config.apply_overrides({"GATEWAY": "openrouter"})
            assert config.GATEWAY == "openrouter"
        finally:
            config.apply_overrides({})
        assert config.GATEWAY == "anthropic"
        config.OPENROUTER_LAUNCHER, config.OPENROUTER_SLOTS_FILE = _launch, _slots   # apply_overrides reset them

        # resume_argv: argv[0] follows the session's OWN latest model (read from its transcript
        # tail), not config.GATEWAY; an unconfigured OpenRouter launcher raises, never `claude`
        config.PROJECTS = os.path.join(_or_tmp, "projects")
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        def _transcript(sid, *models):
            with open(os.path.join(config.PROJECTS, "proj", sid + ".jsonl"), "w") as _f:
                for m in models:
                    _f.write(json.dumps({"type": "assistant", "message": {"model": m, "role": "assistant",
                                         "content": [{"type": "text", "text": "hi"}]}}) + "\n")
        _transcript("s-a", "claude-opus-5-5")
        _transcript("s-o", "openai/gpt-6.1-sol")
        _transcript("s-switch", "openai/gpt-6.1-sol", "claude-opus-5-5")
        import shlex
        from bob import gateway as _gw
        assert _tg.resume_argv("s-a") == ["claude", "--resume", "s-a", _gw.ALLOW_BYPASS]
        assert _tg.resume_argv("s-a")[-1] == _gw.ALLOW_BYPASS, "every resume carries the allow-bypass flag"
        assert _tg.resume_argv("s-o") == [_launch, "--resume", "s-o", _gw.ALLOW_BYPASS, "--settings", _gw.auto_mode_settings()], \
            "an OpenRouter session resumes via the launcher, flag + trust settings exactly once"
        assert _tg.resume_argv("s-switch")[0] == "claude", "the LATEST model decides"
        assert _tg.resume_argv("unknown")[0] == "claude", "unknown session falls back to claude"
        config.OPENROUTER_LAUNCHER = ""
        assert _tg.resume_argv("s-a")[0] == "claude", "anthropic resume is unaffected by the OpenRouter setting"
        try:
            _tg.resume_argv("s-o"); assert False, "unconfigured launcher must refuse an OpenRouter resume"
        except _gw.GatewayError:
            pass
        config.OPENROUTER_LAUNCHER = _launch

        os.environ.pop("OR_MODEL_MID", None)
        # F3: undecodable bytes in the env file never raise
        with open(_slots, "wb") as _f:
            _f.write(b'OR_MODEL_HIGH="a/b"\n\xe9\n')
        assert _gw.slots()["opus"] == "a/b", "a stray non-UTF-8 byte must not break slots()"
        # F4a: a SET-but-empty env var beats the file, and with no HIGH there are no slots
        with open(_slots, "w") as _f:
            _f.write('OR_MODEL_HIGH="from/file"\n')
        os.environ["OR_MODEL_HIGH"] = ""
        assert _gw.slots() == {}, "empty env var overrides the file; nothing resolves, nothing is invented"
        os.environ.pop("OR_MODEL_HIGH")
        # F4b: ALL whitespace stripped, not just the ends
        with open(_slots, "w") as _f:
            _f.write('OR_MODEL_HIGH="openai/ gpt-6.1-sol"\n')
        assert _gw.slots()["opus"] == "openai/gpt-6.1-sol", "inner whitespace stripped"
        # F4c: a model matching several slots is ambiguous -> no slot claimed
        with open(_slots, "w") as _f:
            _f.write('OR_MODEL_HIGH="m/one"\nOR_MODEL_MID="m/one"\nOR_MODEL_LOW="m/two"\n')
        assert _gw.model_meta("m/one")["model_slot"] is None, "matches opus AND sonnet -> ambiguous -> None"
        assert _gw.model_meta("m/two")["model_slot"] == "haiku", "a unique match still names its slot"

        # F5: server-owned resume command string (unprefixed provider only; None when unconfigured)
        _transcript("zz-or", "openai/gpt-6.1-sol")
        _transcript("zz-an", "claude-opus-5-5")
        try:
            _reg.provider_for = lambda sid: _FakeProv("openai/gpt-6.1-sol")
            assert _reg.parse_any("zz-or")["meta"]["resume_cmd"] == shlex.join([_launch, "--resume", "zz-or", _gw.ALLOW_BYPASS, "--settings", _gw.auto_mode_settings()])
            config.OPENROUTER_LAUNCHER = ""
            assert _reg.parse_any("zz-or")["meta"]["resume_cmd"] is None, "unconfigured -> no command to offer"
            _reg.provider_for = lambda sid: _FakeProv("claude-opus-5-5")
            assert _reg.parse_any("zz-an")["meta"]["resume_cmd"] == "claude --resume zz-an " + _gw.ALLOW_BYPASS
            _reg.provider_for = lambda sid: _FakeProv("claude-opus-5-5", prefix="auggie:")
            assert "resume_cmd" not in _reg.parse_any("auggie:zz")["meta"], "non-Claude sessions get no resume_cmd"
        finally:
            _reg.provider_for = _real_pf
    finally:
        for k, v in _or_saved.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        for a, v in _cfg_saved.items():
            setattr(config, a, v)
        import shutil as _sh
        _sh.rmtree(_or_tmp, ignore_errors=True)

    from bob import agent_cli as _ac
    from bob.registry import PROVIDERS as _AP
    _ad = {p.agent_cli["id"]: p.agent_cli for p in _AP if p.agent_cli}
    assert (_ad["claude"]["update"] == ["update"] and _ad["auggie"]["update"] == ["upgrade", "--skip-confirmation"]
            and _ac.agent_parse_version("2.1.211 (Claude Code)") == "2.1.211"
            and _ac.agent_parse_version("0.36.0 (commit x)") == "0.36.0"
            and "will be stopped" in _ac._agent_message(["A"], True)
            and _ac.AGENT_RESUME_PROMPT in _ac._agent_message(["A"], True)
            and "not restarted by Bob" in _ac._agent_message([], False)
            and _ac._agent_was_busy("waiting", 0) and not _ac._agent_was_busy("idle", 0)
            and __import__("bob.providers.claude", fromlist=["x"]).session_state("x", "shell") == "busy"), \
        "agent upgrade: descriptors / version parser / warning text / busy rule"

    from bob import term_vt as _tv
    _E = {"cwd": "/x", "title": "", "seen": 1, "cols": 80, "rows": 24}
    _rd = {"a": dict(_E)}
    assert _tv._merge_terms(_rd, {}) is False and _rd == {"a": _E}, "resume-all: an empty tick never rewrites the history"
    assert _tv._merge_terms(_rd, {"b": dict(_E, seen=2)}) and set(_rd) == {"a", "b"}, "resume-all: closed sessions stay listed"
    assert _tv._ra_need(["/a", "/a", "/b"], {"/a"}) == 2, "resume-all: an idle folder shell is reused once"

    print("selfcheck ok")


_ANCH = (("fable", 65, 50.0), ("opus", 59, 20.0), ("sonnet", 55, 15.0), ("haiku", 37, 5.0))


class PermissionWaitTests(unittest.TestCase):
    def setUp(self):
        from bob.providers import claude
        self.claude = claude
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = self.temp.name
        self.project = os.path.join(root, 'projects', 'proj')
        self.sessions = os.path.join(root, 'sessions')
        os.makedirs(self.project)
        os.makedirs(self.sessions)
        self.sid = 'permission-test'
        self.path = os.path.join(self.project, self.sid + '.jsonl')
        self.pid = os.getpid()
        self.pidfile = os.path.join(self.sessions, str(self.pid) + '.json')
        for name, value in [('PROJECTS', os.path.join(root, 'projects')), ('LIVE_SESSIONS_DIR', self.sessions),
                            ('JOBS_DIR', os.path.join(root, 'jobs')), ('TASKS_DIR', os.path.join(root, 'tasks'))]:
            p = mock.patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name, value in [('_ps_lstart', 'START'), ('_blocked_jobs', {}), ('_live_daemon_shorts', set())]:
            p = mock.patch.object(claude, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.stamp = '2026-12-21T10:00:00Z'
        self.epoch = 1797847200
        self.prompt = {'type': 'user', 'timestamp': self.stamp, 'cwd': '/x/proj',
                       'message': {'role': 'user', 'content': 'go'}}
        self.call = self.tool('Bash', 'one', {'command': 'echo safe', 'description': 'Run command'})
        self.write_rows(self.path, [self.prompt, self.call])
        self.write_pid()

    def write_rows(self, path, rows):
        with open(path, 'w') as f:
            for row in rows:
                f.write(json.dumps(row) + '\n')

    def tool(self, name, ident, inp, stamp=None, typ='assistant'):
        return {'type': typ, 'timestamp': stamp or self.stamp,
                'message': {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': ident,
                                                             'name': name, 'input': inp}]}}

    def write_pid(self, **kw):
        d = {'pid': self.pid, 'procStart': 'START', 'sessionId': self.sid, 'status': 'waiting',
             'waitingFor': 'permission prompt', 'statusUpdatedAt': self.epoch * 1000}
        d.update(kw)
        with open(self.pidfile, 'w') as f:
            json.dump(d, f)

    def subagent(self, rows, finished=False, name='agent-abc.jsonl', mtime=None):
        path = os.path.join(self.project, self.sid, 'subagents', name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.write_rows(path, rows)
        with open(path[:-6] + '.meta.json', 'w') as f:
            json.dump({'description': 'Research agent', 'finished': finished}, f)
        stamp = self.epoch + 1 if mtime is None else mtime
        os.utime(path, (stamp, stamp))
        return path

    def named_call(self):
        return self.claude.pending_permission(self.sid, self.path, self.claude.live_waits()[self.sid])

    def pending_decision(self):
        return self.views()[2][0]

    def assert_remote_generic(self, decision, count=1):
        expected = ('Claude Code is waiting on a permission prompt. '
                    "The tool and reason are shown only in the session's own terminal.")
        if count > 1:
            expected += ' %d calls are pending.' % count
        self.assert_remote_question(decision, expected)

    def assert_remote_question(self, decision, expected='Allow **Bash**: `echo safe`\n\nRun command'):
        from bob.util import permission_question_remote
        self.assertEqual(permission_question_remote(decision), expected)

    def views(self):
        row = next(x for x in self.claude.list_sessions() if x['id'] == self.sid)
        detail = self.claude.parse_session(self.path)
        return row, detail, [x for x in detail['decisions'] if x.get('kind') == 'permission']

    def test_live_permission_list_and_detail(self):
        row, detail, decisions = self.views()
        self.assertTrue(row['waiting'] and detail['waiting'])
        self.assertIn('Run command', row['needs'])
        self.assertEqual(decisions[0]['tool'], 'Bash')
        self.assertEqual(decisions[0]['pending_commands'][0]['cmd'], 'echo safe')
        self.assertNotIn('echo safe', decisions[0]['questions'][0]['q'])

    def test_pending_full_script(self):
        cmd = '\n'.join(['echo ' + 'a' * 56] * 74)
        self.write_rows(self.path, [self.prompt, self.tool('Bash', 'one', {'command': cmd})])
        d = self.pending_decision()
        self.assertEqual(d['pending_commands'][0],
                         dict(id='one', cmd=cmd, len=len(cmd), lines=74, desc='', agent=''))
        self.assertEqual(d['questions'][0]['q'], 'Allow **Bash** to run this 74-line script?')

    def test_pending_script_original_size(self):
        self.write_rows(self.path, [self.prompt, self.tool('Bash', 'one', {'command': 'x' * 80000})])
        command, = self.pending_decision()['pending_commands']
        self.assertEqual((len(command['cmd']), command['len'], command['lines']), (65536, 80000, 1))

    def test_pending_script_from_subagent(self):
        cmd = '\n'.join(['echo ' + 'a' * 56] * 74)
        self.write_rows(self.path, [self.prompt])
        self.subagent([self.prompt, self.tool('Bash', 'one', {'command': cmd})])
        command, = self.pending_decision()['pending_commands']
        self.assertEqual((command['cmd'], command['lines'], command['agent']), (cmd, 74, 'Research agent'))

    def test_pending_large_line_and_already_covered_tail(self):
        self.write_rows(self.path, [self.prompt, self.tool('Bash', 'one', {'command': 'x' * 500000})])
        command, = self.pending_decision()['pending_commands']
        self.assertEqual((len(command['cmd']), command['len']), (65536, 500000))

        self.write_rows(self.path, [{'type': 'padding', 'x': 'x' * 500000}, self.prompt, self.call])
        with mock.patch('builtins.open', wraps=open) as opened:
            call, n = self.named_call()
        self.assertEqual((call['id'], n), ('one', 1))
        self.assertEqual(sum(c.args == (self.path, 'rb') for c in opened.call_args_list), 1)

    def test_pending_expands_past_complete_rows_and_keeps_uncertainty(self):
        big = self.tool('Bash', 'big', {'command': 'x' * 500000})
        closed = self.tool('Bash', 'closed', {'command': 'echo done'})
        result = {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 'closed', 'content': 'ok'}]}}
        self.write_rows(self.path, [self.prompt, big, self.call, closed, result])
        self.assertEqual(self.named_call(), (None, 2))
        d = self.pending_decision()
        self.assertEqual([c['id'] for c in d['pending_commands']], ['big', 'one'])
        self.assertIn("can't tell which", d['questions'][0]['q'])
        self.assert_remote_question(d)

        big['message']['content'][0]['input']['command'] = 'x' * (5 << 20)
        self.write_rows(self.path, [self.prompt, big, self.call, closed, result])
        self.assertEqual(self.named_call(), (None, 1))
        d = self.pending_decision()
        self.assertEqual([c['id'] for c in d['pending_commands']], ['one'])
        self.assertIn("can't tell which", d['questions'][0]['q'])
        self.assert_remote_question(d)

    def test_pending_coverage_requires_every_agent(self):
        self.subagent([self.prompt, {'type': 'padding', 'x': 'x' * (5 << 20)}, {'type': 'progress'}])
        self.assertEqual(self.named_call(), (None, 1))
        d = self.pending_decision()
        self.assertEqual([c['id'] for c in d['pending_commands']], ['one'])
        self.assertIn("can't tell which", d['questions'][0]['q'])
        self.assert_remote_question(d)

    def test_pending_coverage_includes_nested_agents(self):
        self.subagent([self.tool('Bash', 'nested', {'command': 'echo nested'})], name='wf/agent-x.jsonl')
        self.assertEqual(self.named_call(), (None, 2))
        d = self.pending_decision()
        self.assertEqual([c['id'] for c in d['pending_commands']], ['one', 'nested'])
        self.assert_remote_question(d)

    def test_a5_partial_or_failed_enumeration_is_not_coverage(self):
        with open(self.path, "a") as f:
            f.write('{"type":"assistant"')
        with self.subTest("unfinished row"):
            self.assertEqual(self.named_call(), (None, 1))
            self.assert_remote_question(self.pending_decision())
        second = self.tool('Bash', 'two', {'command': 'echo second'})
        self.write_rows(self.path, [self.prompt, self.call, second])
        self.assertEqual(self.named_call(), (None, 2))
        self.assert_remote_generic(self.pending_decision(), 2)
        self.write_rows(self.path, [self.prompt, self.call])
        sub = self.subagent([], name="wf/agent-a.jsonl")
        scandir = os.scandir
        def unreadable(path):
            if os.fspath(path) == os.path.dirname(sub):
                raise PermissionError("synthetic permission denied")
            return scandir(path)
        with self.subTest("failed traversal"), mock.patch("os.scandir", side_effect=unreadable):
            self.assertEqual(self.named_call(), (None, 1))
            self.assert_remote_question(self.pending_decision())

    def test_pending_agent_file_cap_is_not_coverage(self):
        for i in range(32):
            self.subagent([self.prompt], name=f'agent-{i}.jsonl')
        call, n = self.named_call()
        self.assertEqual((call['id'], n), ('one', 1))
        self.subagent([self.prompt], name='agent-extra.jsonl')
        self.assertEqual(self.named_call(), (None, 1))

    def test_pending_does_not_open_old_agent_files_or_meta(self):
        for i in range(200):
            rows = [self.tool('Bash', 'old', {'command': 'echo old'}, stamp='2026-12-20T10:00:00Z')] if i == 0 else []
            self.subagent(rows, name=f'agent-{i}.jsonl', mtime=self.epoch - 3)
        with mock.patch('builtins.open', wraps=open) as opened:
            call, n = self.named_call()
        self.assertEqual((call['id'], n), ('one', 1))
        self.assertFalse(any('agent-' in os.fspath(c.args[0]) for c in opened.call_args_list))

    def test_pending_agent_stat_error_is_not_an_old_file(self):
        af = self.subagent([self.prompt])
        stat, real_open = os.stat, open

        def fail_stat(path, *a, **kw):
            if path == af:
                raise PermissionError(af)
            return stat(path, *a, **kw)

        def fail_open(path, *a, **kw):
            if path == af:
                raise PermissionError(af)
            return real_open(path, *a, **kw)

        with mock.patch('os.stat', side_effect=fail_stat), mock.patch('builtins.open', side_effect=fail_open):
            self.assertEqual(self.named_call(), (None, 1))

    def test_pending_nested_only_without_description_is_explainable(self):
        self.write_rows(self.path, [self.prompt])
        cmd = 'echo nested\n' * 74
        self.subagent([self.tool('Bash', 'nested', {'command': cmd})], name='wf/agent-x.jsonl')
        d = self.pending_decision()
        self.assertEqual(d['tool'], 'Bash')
        self.assertEqual(d['pending_commands'][0]['cmd'], cmd)
        call = self.claude.ClaudeProvider().pending_call(self.sid, 'nested')
        self.assertEqual((call['cmd'], call['desc']), (cmd, ''))
        self.write_pid(status='busy')
        self.assertIsNone(self.claude.ClaudeProvider().pending_call(self.sid, 'nested'))

    def test_pending_parallel_bash_scripts_and_cap(self):
        calls = [self.call, self.tool('Bash', 'two', {'command': 'echo two'})]
        self.write_rows(self.path, [self.prompt, *calls])
        d = self.pending_decision()
        self.assertEqual(d['tool'], '')
        self.assertEqual([c['cmd'] for c in d['pending_commands']], ['echo safe', 'echo two'])
        self.assertIn("can't tell which", d['questions'][0]['q'])
        self.assert_remote_generic(d, 2)

        calls = [self.tool('Bash', str(i), {'command': f'echo {i}'}) for i in range(10)]
        self.write_rows(self.path, [self.prompt, *calls])
        d = self.pending_decision()
        self.assertEqual([c['id'] for c in d['pending_commands']], list(map(str, range(8))))
        self.assertEqual(d['pending_more'], 2)

    def test_pending_remote_script_uses_literal_fence(self):
        from bob.util import md_fence, permission_question_remote
        cmd = "echo '```'\r\n# comment\r\n"
        self.write_rows(self.path, [self.prompt])
        self.subagent([self.tool('Bash', 'one', {'command': cmd, 'description': 'Run script'})])
        self.assertEqual(md_fence(cmd), '````\n' + cmd + '\n````')
        self.assertEqual(permission_question_remote(self.pending_decision()),
                         'Allow **Bash**:\n\n' + md_fence(cmd) + '\n\nRun script\n\n_in subagent: Research agent_')

    def test_c2_remote_script_reports_its_character_cap(self):
        from bob.util import PENDING_CMD_MAX, permission_question_remote
        cmd = 'x' * (PENDING_CMD_MAX + 7)
        self.write_rows(self.path, [self.prompt, self.tool('Bash', 'one', {'command': cmd})])
        self.assertIn(f'cut at {PENDING_CMD_MAX} characters', permission_question_remote(self.pending_decision()))

    def test_pending_public_fields_do_not_leak_agent_context(self):
        marker = 'fixture-private-assistant-text'
        # The pre-existing agent status exposes the first line, not the whole block.
        said = 'Fixture progress\n' + marker
        cmd = ' ' * 310 + 'echo fixture-script-tail\n' + 'echo x\n' * 74
        self.write_rows(self.path, [self.prompt])
        call = self.tool('Bash', 'one', {'command': cmd})
        call['message']['content'].insert(0, {'type': 'text', 'text': said})
        self.subagent([call])
        row, detail, decisions = self.views()
        self.assertLess(len(row['needs']), 80)
        self.assertNotIn('fixture-script-tail', json.dumps(row))
        self.assertEqual(set(decisions[0]['pending_commands'][0]), {'id', 'cmd', 'len', 'lines', 'desc', 'agent'})
        data = json.dumps([row, detail])
        for private in ('"said"', '"sure"', marker):
            self.assertNotIn(private, data)
        self.assertEqual(self.claude.ClaudeProvider().pending_call(self.sid, 'one')['said'], said)

    def test_pending_non_bash_has_no_scripts(self):
        self.write_rows(self.path, [self.prompt, self.tool('Edit', 'edit', {'file_path': '/x'})])
        d = self.pending_decision()
        self.assertEqual(d['pending_commands'], [])
        self.assertEqual(d['questions'][0]['q'], 'Allow **Edit** `/x`')

    def test_running_without_marker_is_not_waiting(self):
        self.write_pid(status='busy')
        row, detail, decisions = self.views()
        self.assertFalse(row['waiting'] or detail['waiting'])
        self.assertEqual(decisions, [])

    def test_parallel_calls_are_generic(self):
        self.subagent([self.tool('Edit', 'two', {'file_path': '/x'})])
        row, detail, decisions = self.views()
        self.assertTrue(row['waiting'] and detail['waiting'])
        self.assertEqual(decisions[0]['tool'], '')
        self.assertIn('2 calls are pending', decisions[0]['questions'][0]['q'])

    def test_closed_result_is_generic(self):
        result = {'type': 'user', 'message': {'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': 'one', 'content': 'ok'}]}}
        self.write_rows(self.path, [self.prompt, self.call, result])
        row, detail, decisions = self.views()
        self.assertTrue(row['waiting'] and detail['waiting'])
        self.assertEqual(decisions[0]['tool'], '')
        self.write_pid(status='busy')
        self.assertEqual(self.views()[2], [])

    def test_dead_reused_and_mismatched_pid(self):
        with mock.patch.object(self.claude, '_pid_alive', return_value=False):
            self.assertEqual(self.claude.live_waits(), {})
        self.write_pid(procStart='OTHER')
        self.assertEqual(self.claude.live_waits(), {})
        self.write_pid(pid=self.pid + 1)
        with mock.patch.object(self.claude, '_pid_alive', return_value=True):
            self.assertEqual(self.claude.live_waits(), {})

    def test_subagent_blob_and_finished(self):
        blob = self.tool('Edit', 'echo', {'file_path': '/blob'}, typ='api-request-blob')
        self.write_rows(self.path, [self.prompt, blob])
        self.subagent([self.call])
        decision = self.views()[2][0]
        self.assertEqual((decision['tool'], decision['agent']), ('Bash', 'Research agent'))
        self.subagent([self.call], finished=True)
        self.assertEqual(self.views()[2][0]['tool'], '')

    def test_other_wait_is_redacted_and_late_call_is_generic(self):
        self.write_pid(waitingFor='PRIVATE OTHER')
        row, detail, decisions = self.views()
        self.assertTrue(row['waiting'] and detail['waiting'])
        self.assertEqual(decisions, [])
        self.assertNotIn('PRIVATE OTHER', json.dumps([row, detail]))
        self.write_pid()
        self.write_rows(self.path, [self.prompt, self.tool('Bash', 'late', {'command': 'x'},
                                                           stamp='2026-12-21T10:00:03Z')])
        self.assertEqual(self.views()[2][0]['tool'], '')

    def test_mcp_inputs_are_not_copied(self):
        self.write_rows(self.path, [self.prompt, self.tool('mcp__example', 'm', {'token': 'fixture-secret'})])
        row, detail, decisions = self.views()
        self.assertEqual(decisions[0]['tool'], 'mcp__example')
        self.assertNotIn('fixture-secret', json.dumps([row, detail]))

    def test_main_prompt_excludes_older_subagent_calls(self):
        newer = dict(self.prompt, timestamp='2026-12-21T10:00:10Z')
        self.write_pid(statusUpdatedAt=(self.epoch + 15) * 1000)
        self.write_rows(self.path, [self.prompt, newer])
        self.subagent([self.call])
        self.assertEqual(self.views()[2][0]['tool'], '')

    def test_auggie_does_not_get_claude_permission(self):
        root = os.path.join(self.temp.name, 'augment')
        folder = os.path.join(root, 'sessions')
        os.makedirs(folder)
        with open(os.path.join(folder, 'aug.json'), 'w') as f:
            json.dump({'sessionId': 'aug', 'chatHistory': []}, f)
        with mock.patch.object(config, 'AUGMENT_DIR', root), mock.patch.object(config, 'AUGGIE_SESSIONS', folder):
            detail = parse_auggie('aug')
        self.assertIsNotNone(detail)
        self.assertFalse(any(d.get('kind') == 'permission' for d in detail.get('decisions', [])))

    def test_permission_wait_wins_over_other_pid_for_same_session(self):
        other = os.path.join(self.sessions, str(self.pid + 1) + '.json')
        with open(other, 'w') as f:
            json.dump({'pid': self.pid + 1, 'procStart': 'START', 'sessionId': self.sid,
                       'status': 'waiting', 'waitingFor': 'other'}, f)
        with mock.patch.object(self.claude, '_pid_alive', return_value=True), \
             mock.patch.object(self.claude.glob, 'glob', return_value=[self.pidfile, other]):
            self.assertEqual(self.claude.live_waits()[self.sid]['for'], 'permission prompt')

    def test_nonwaiting_files_skip_ps(self):
        self.write_pid(status='busy')
        with mock.patch.object(self.claude, '_ps_lstart') as ps:
            self.assertEqual(self.claude.live_waits(), {})
            ps.assert_not_called()


class ParserSelfcheckCoverage(unittest.TestCase):
    def test_builtin_selfcheck_rejects_each_provider_parser_regression(self):
        import contextlib
        import io
        from bob import cli
        from bob.providers import claude, auggie
        for provider, function in ((claude, 'parse_session'), (auggie, 'parse_auggie')):
            original = getattr(provider, function)
            for field in ('context_series', 'usage_mix'):
                with self.subTest(provider=provider.__name__, field=field):
                    def broken(*args, **kwargs):
                        result = original(*args, **kwargs)
                        if isinstance(result, dict) and field in result:
                            result[field] = [] if field == 'context_series' else {}
                        return result
                    output = io.StringIO()
                    with mock.patch.object(provider, function, side_effect=broken), \
                         mock.patch.object(unittest.TestLoader, 'discover', return_value=unittest.TestSuite()), \
                         contextlib.redirect_stderr(output), contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaises(SystemExit) as status:
                            cli._selfcheck()
                    self.assertEqual(status.exception.code, 1)
                    self.assertIn('test_' + field + '_providers', output.getvalue())


class DeepLinkRefTests(unittest.TestCase):
    """Opaque path refs: round-trip, stale, malformed, and a forced collision."""

    def test_round_trip(self):
        from bob import registry
        files = [{"path": "/x/a.py"}, {"path": "/x/b.py"}]
        with mock.patch.object(registry, "parse_any", return_value={"files": files}):
            ref = path_ref("sid", "file", "/x/a.py")
            self.assertRegex(ref, r"^[0-9a-f]{16}$")
            self.assertEqual(registry.resolve_ref("sid", "file", ref), ("/x/a.py", None))

    def test_forged_malformed_and_ambiguous(self):
        from bob import registry
        files = [{"path": "/x/a.py"}, {"path": "/x/b.py"}]
        with mock.patch.object(registry, "parse_any", return_value={"files": files}):
            self.assertEqual(registry.resolve_ref("sid", "file", "0" * 16), (None, "DL-FILE"))
            self.assertEqual(registry.resolve_ref("sid", "file", "xyz"), (None, "DL-TOKEN"))
        with mock.patch.object(registry, "parse_any", return_value={"files": files}), \
             mock.patch.object(registry, "path_ref", return_value="0" * 16):
            self.assertEqual(registry.resolve_ref("sid", "file", "0" * 16),
                             (None, "DL-AMBIGUOUS"))


class OpenRouterTierSelfcheck(unittest.TestCase):
    def test_tier_policy(self):
        from bob.accounts import _acct_orm_classify, _acct_orm_row

        def row(mid, intel, price, alias=None):
            m = {"id": mid, "supported_parameters": ["tools"], "pricing": {"completion": str(price / 1e6)}}
            if intel is not None:
                m["benchmarks"] = {"artificial_analysis": {"intelligence_index": intel}}
            if alias:
                m["alias_target"] = {"slug": alias}
            return _acct_orm_row(m)
        rows = [row("~anthropic/claude-%s-latest" % c, None, p, "anthropic/claude-%s-x" % c) for c, _i, p in _ANCH]
        rows += [row("anthropic/claude-%s-x" % c, i, p) for c, i, p in _ANCH]
        rows += [row("openai/gpt-6.1-terra", 51, 10.0), row("x/astra", None, 40.0)]
        _acct_orm_classify(rows)
        got = {r["id"]: r["tier"] for r in rows}            # capability from the listing; price alone never tiers
        self.assertEqual((got["openai/gpt-6.1-terra"], got["x/astra"]), ("sonnet", None))
        from bob import models
        self.assertEqual(models.tier_of("claude-fable-5-2"), "fable")
        # Revision 3: a KEY row with no benchmarks is scored from the keyless public listing (joined by id), on the
        # engineering index first; a ~-latest alias takes its target's tier. The public-only row never joins the key's.
        from bob.accounts import _acct_join_scores, _acct_pub_row
        pub = {}
        for c, eng, p in (("fable", 73, 50.0), ("opus", 65, 20.0), ("sonnet", 59, 15.0), ("haiku", 43, 5.0)):
            for m in ({"id": "~anthropic/claude-%s-latest" % c, "alias_target": {"slug": "anthropic/claude-%s-y" % c}},
                      {"id": "anthropic/claude-%s-y" % c, "benchmarks": {"artificial_analysis": {"engineering_index": eng}},
                       "pricing": {"completion": str(p / 1e6)}}):
                pub[m["id"]] = _acct_pub_row(m)
        pub["openai/gpt-6.3-astra"] = _acct_pub_row({"id": "openai/gpt-6.3-astra", "benchmarks": {
            "artificial_analysis": {"engineering_index": 68, "intelligence_index": 64}}})
        keyrows = [row("openai/gpt-6.3-astra", None, 40.0), row("~openai/astra-latest", None, 40.0, "openai/gpt-6.3-astra")]
        _acct_join_scores(keyrows, pub)
        by_id = dict(pub, **{r["id"]: r for r in keyrows})
        _acct_orm_classify(keyrows, list(pub.values()) + keyrows, by_id)
        self.assertEqual([(r["id"], r["tier"]) for r in keyrows],
                         [("openai/gpt-6.3-astra", "opus"), ("~openai/astra-latest", "opus")])


class RenameSweepSelfCheck(unittest.TestCase):
    def test_one_orphan_legacy_pyc_is_one_auto_item(self):
        from bob import rename_sweep
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "ai-tracker")
            pkg = os.path.join(repo, "bob")
            legacy = os.path.join(repo, "aitracker")
            home = os.path.join(tmp, "home")
            agents = os.path.join(home, "Library", "LaunchAgents")
            logs = os.path.join(home, "Library", "Logs")
            tdir = os.path.join(tmp, "t")
            for d in (pkg, legacy, agents, logs, tdir):
                os.makedirs(d, exist_ok=True)
            with open(os.path.join(pkg, "__init__.py"), "w"):
                pass
            with open(os.path.join(legacy, "__init__.py"), "w"):
                pass
            os.makedirs(os.path.join(legacy, "__pycache__"))
            for name in ("__init__.cpython-311.pyc",
                         "__main__.cpython-311.pyc",
                         "server.cpython-311.pyc"):
                with open(os.path.join(legacy, "__pycache__", name), "w"):
                    pass
            roots = rename_sweep.Roots(
                repo, pkg, legacy, home, agents, logs, tdir, os.getuid(),
                tmp_root=os.path.join(tmp, "tmproot"),
                uv_tools=os.path.join(tmp, "uv"),
                localappdata=os.path.join(tmp, "local"),
                report_file=os.path.join(pkg, "rename_sweep.json"))
            with mock.patch("bob.models._cached", lambda: []):
                report = rename_sweep.check(roots)
        autos = [i for i in report["items"] if i.get("cls") == "auto"]
        self.assertEqual(len(autos), 1, autos)
        self.assertTrue(autos[0]["id"].startswith("pyc:"), autos[0])
        self.assertTrue(autos[0]["id"].endswith("server.cpython-311.pyc"), autos[0])

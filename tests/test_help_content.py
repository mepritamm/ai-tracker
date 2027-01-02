"""Drift tests for bob/help_content.py (Setup and Help, checkpoint A / P1).

These import the BUILT-IN content literals directly. They pin the content against the
real surfaces it documents: the Control Room views, the Config section list, the
writable config keys, the health checks and the terminal launch guard.
"""
import os
import re
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from bob import config
from bob import help_content
from bob import term_vt


def _read(*parts):
    with open(os.path.join(_ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def _topic_ids():
    return {t["id"] for t in help_content.TOPICS}


def _step_ids():
    return {"%s.%s" % (g["id"], s["id"]) for g in help_content.GUIDES for s in g["steps"]}


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class HelpContentTests(unittest.TestCase):

    def test_every_view_has_topic_and_hint(self):
        """Every view showView can render has a view:<v> topic and a one-line hint."""
        src = _read("bob", "web", "ext_cr_boot.js")
        start = src.index("function showView(view)")
        end = src.index("\n  function ", start)
        body = src[start:end]
        views = set(re.findall(r"view\s*[!=]==\s*'([a-z]+)'", body))
        self.assertGreaterEqual(len(views), 4, "showView must name at least 4 views")
        topics = _topic_ids()
        for view in sorted(views):
            self.assertIn("view:" + view, topics)
            self.assertIn(view, help_content.HINTS)
            hint = help_content.HINTS[view]
            self.assertLessEqual(len(hint), 140)
            self.assertNotIn("\n", hint)
        # One hint per Control Room view; "help" is the fifth view (P3 adds it to
        # showView, until then it is already a topic and a hint).
        self.assertEqual(set(help_content.HINTS), views | {"help"})

    def test_session_detail_help_tracks_the_left_column_placement(self):
        """F1.9 / m4: the detail help text must follow the layout -- the progress
        panel LEADS the left column (above State), it is no longer a band row.
        Without this, a revert of the help text would pass every help test."""
        body = next(t["body"] for t in help_content.TOPICS if t["id"] == "view:detail")
        self.assertIn("left column leads with the collapsed Heartbeat", body)
        # Follow-up 2: the overview now rides inline on the title row, no longer a
        # band row; the help text must say so.
        self.assertIn("inline on the title row", body)
        self.assertNotIn("collapsed rows under them", body)
        # Follow-up 3 (m1): the two columns split about 40/60 and shrink TOGETHER;
        # the 320px floor is only a guard that never takes effect (two columns
        # imply a >1024px container, where the side column is >=~384px). The help
        # must not claim the left column "gives up space first".
        self.assertNotIn("gives up space first", body)
        self.assertIn("320px", body)
        self.assertIn("40/60", body)

    def test_session_detail_help_covers_script_search_and_goto(self):
        """H1: the detail help names the full script, Explain and its model, the search
        coverage, Claude's thinking, Go to message and Back to agents. Reverting the help
        text turns this red."""
        body = next(t["body"] for t in help_content.TOPICS if t["id"] == "view:detail")
        for phrase in ("shows its script in full up to 65,536 characters", "Explain", "Explain model",
                       "the first 65,536 characters and says how much was cut",
                       "for the machine's owner only", "Explain is refused",
                       "Search covers everything in the session", "Claude's thinking",
                       "only on the machine running Bob",
                       "For Auggie sessions, search covers what the session view shows",
                       "Go to message", "Back to agents"):
            self.assertIn(phrase, body, "view:detail help is missing %r" % phrase)

    def test_every_config_section_has_topic(self):
        """Every Config section in ext_cr_dialogs.js has a config:<slug> topic."""
        src = _read("bob", "web", "ext_cr_dialogs.js")
        m = re.search(r"var sections\s*=\s*\[([^\]]*)\]", src)
        self.assertIsNotNone(m, "Config sections list not found")
        sections = re.findall(r"'([^']+)'", m.group(1))
        self.assertGreaterEqual(len(sections), 10)
        topics = _topic_ids()
        for name in sections:
            self.assertIn("config:" + _slug(name), topics, "no topic for Config section %r" % name)

    def test_models_topic_mentions_the_sources_and_the_push(self):
        """P0: the Models topic names every model source and the backend push refresh."""
        topic = next(t for t in help_content.TOPICS if t["id"] == "config:models")
        body = (topic.get("summary") or "") + " " + (topic.get("body") or "")
        self.assertIn("source", body)
        self.assertIn("OpenRouter key", body)
        self.assertIn("Claude subscription", body)
        self.assertIn("Auggie", body)
        self.assertIn("pushed to the page", body)
        self.assertIn("BOB_MODEL_CATALOG_DIR", body)

    def test_models_topic_mentions_the_health_switch(self):
        """P1: the Models topic documents the api-error rollup and its BOB_MODEL_HEALTH switch."""
        topic = next(t for t in help_content.TOPICS if t["id"] == "config:models")
        body = (topic.get("summary") or "") + " " + (topic.get("body") or "")
        self.assertIn("BOB_MODEL_HEALTH", body)
        self.assertIn("failed API request", body)

    def test_models_topic_mentions_the_resolution_seam(self):
        """P2: a broken role falls back within its source, and a mix wrapper's proxy is checked live."""
        topic = next(t for t in help_content.TOPICS if t["id"] == "config:models")
        body = (topic.get("summary") or "") + " " + (topic.get("body") or "")
        self.assertIn("fallback", body)
        self.assertIn("proxy", body)
        self.assertIn("unroutable", body)

    def test_models_topic_says_bob_never_rewrites_a_pick(self):
        """D0: no auto-apply switch is left to name; the past-changes list and the one-Sync publish are."""
        topic = next(t for t in help_content.TOPICS if t["id"] == "config:models")
        body = (topic.get("summary") or "") + " " + (topic.get("body") or "")
        self.assertNotIn("MODEL_AUTO_APPLY", body + " ".join(topic.get("settings") or ()))
        self.assertNotIn("Auto-apply", body)
        self.assertIn("never changes a saved model", body)
        self.assertIn("Dismiss all", body)
        self.assertIn("publishes them into every wrapper", body)

    def test_models_topic_mentions_the_auto_restart(self):
        """P4: the Models topic documents the automatic proxy restart and its BOB_PROXY_AUTOCYCLE switch."""
        topic = next(t for t in help_content.TOPICS if t["id"] == "config:models")
        body = (topic.get("summary") or "") + " " + (topic.get("body") or "")
        self.assertIn("BOB_PROXY_AUTOCYCLE", body)
        self.assertIn("restarts a mix wrapper", body)

    def test_every_editable_key_is_documented(self):
        """Every writable key is named by a topic's settings (or explicitly exempt)."""
        documented = set()
        for topic in help_content.TOPICS:
            documented.update(topic.get("settings") or ())
        known = set(config.EDITABLE) | set(config.SECRET_EDITABLE) | set(config.TUNNEL_EDITABLE)
        required = known - set(help_content.HELP_EXEMPT)
        self.assertEqual(required - documented, set(), "editable keys missing from topics")
        self.assertEqual(documented - known, set(), "topics document unknown setting keys")

    def test_every_health_check_is_bound(self):
        """Every health.checks() id is read by a guide step, and no step invents one."""
        src = _read("bob", "health.py")
        health_ids = set(re.findall(r"_item\('([a-z0-9-]+)'", src))
        loop = re.search(r"for aid, label in \(([^\n]*)\):", src)
        self.assertIsNotNone(loop, "agent version loop not found in health.py")
        for aid in re.findall(r"\(\s*'([a-z]+)'\s*,\s*'[^']*'\s*\)", loop.group(1)):
            health_ids.add(aid + "-version")
        health_ids.update(re.findall(r"_progress_row\('([a-z0-9-]+)'", src))
        self.assertIn("claude-version", health_ids)
        self.assertIn("auggie-version", health_ids)
        bound = set()
        for guide in help_content.GUIDES:
            for step in guide["steps"]:
                check = step.get("check")
                if check and check[0] == "health":
                    bound.add(check[1])
        self.assertEqual(health_ids - bound, set(), "health checks no guide step reads")
        self.assertEqual(bound - health_ids, set(), "guide steps read unknown health checks")

    def test_actions_valid(self):
        """cfg actions name writable keys and pass their validators; block actions resolve."""
        for action_id, action in help_content.ACTIONS.items():
            self.assertIn(action["kind"], ("cfg", "block"), action_id)
            if action["kind"] == "cfg":
                key = action["key"]
                self.assertTrue(key in config.EDITABLE or key in config.SECRET_EDITABLE,
                                "%s writes non-writable key %s" % (action_id, key))
                self.assertIn(action.get("risk"), ("reversible", "restart", "policy"), action_id)
                if "value" in action:
                    validators = (config.VALIDATORS if key in config.EDITABLE
                                  else config.SECRET_VALIDATORS)
                    ok, _coerced = validators[key](action["value"])
                    self.assertTrue(ok, "%s fixed value fails its validator" % action_id)
                if key in config.RESTART_REQUIRED:
                    self.assertEqual(action.get("risk"), "restart", action_id)
            else:
                self.assertIn(action["block"], help_content.BLOCK_IDS, action_id)

    def test_block_ids_exported(self):
        """Every BLOCK_IDS member is mounted from CR.dialogs.blocks or ExtModels.

        P7's whole point is that Help mounts Config's own factories: a block id
        with no export would silently fall back to "Open Config" in a step.
        """
        dialogs = _read("bob", "web", "ext_cr_dialogs.js")
        m = re.search(r"blocks:\s*\{(.*?)\n\s*\},", dialogs, re.S)
        self.assertIsNotNone(m, "CR.dialogs.blocks literal not found")
        exported = set(re.findall(r"(\w+)\s*:", m.group(1)))
        models = _read("bob", "web", "ext_models.js")
        em = re.search(r"window\.ExtModels\s*=\s*\{(.*?)\};", models, re.S)
        self.assertIsNotNone(em, "window.ExtModels export not found")
        exported.update(re.findall(r"(\w+)\s*:", em.group(1)))
        self.assertEqual(set(help_content.BLOCK_IDS) - exported, set())

    def test_goto_anchors_name_real_config_controls(self):
        """P8: every Go do it / Show me target resolves to a Config control.

        `cfg:KEY` targets are the rows `serverRow(..., 'KEY', ...)` builds;
        `blk:*` targets must be a literal `data-help-anchor` in the web source.
        Renaming either side turns this red.
        """
        src = _read("bob", "web", "ext_cr_dialogs.js")
        m = re.search(r"var sections\s*=\s*\[([^\]]*)\]", src)
        self.assertIsNotNone(m, "Config sections list not found")
        sections = set(re.findall(r"'([^']+)'", m.group(1)))
        web_dir = os.path.join(_ROOT, "bob", "web")
        web = {}
        for name in os.listdir(web_dir):
            if name.endswith(".js"):
                web[name] = _read("bob", "web", name)
        seen = set()
        for guide in help_content.GUIDES:
            for step in guide["steps"]:
                goto = step.get("goto")
                if not goto:
                    continue
                where = "%s.%s" % (guide["id"], step["id"])
                self.assertEqual(len(goto), 2, where)
                section, anchor = goto
                self.assertIn(section, sections, "%s opens unknown section %r" % (where, section))
                seen.add(anchor)
                if anchor.startswith("cfg:"):
                    key = anchor[4:]
                    self.assertRegex(
                        src, r"serverRow\([^\n]*['\"]%s['\"]" % re.escape(key),
                        "%s anchor %s has no serverRow" % (where, anchor))
                else:
                    hits = [name for name, text in web.items()
                            if "data-help-anchor" in text
                            and ("'" + anchor + "'" in text or '"' + anchor + '"' in text)]
                    self.assertTrue(hits, "%s anchor %s is not a data-help-anchor" % (where, anchor))
        self.assertTrue(seen, "no guide step uses goto")

    def test_needs_and_see_resolve(self):
        """Prerequisites name real guide.steps; see-also links name real topics/guides."""
        steps = _step_ids()
        topics = _topic_ids()
        for guide in help_content.GUIDES:
            for step in guide["steps"]:
                for need in step.get("needs") or ():
                    self.assertIn(need, steps, "%s.%s needs %s" % (guide["id"], step["id"], need))
                if step.get("topic"):
                    self.assertIn(step["topic"], topics)
        for topic in help_content.TOPICS:
            for ref in topic.get("see") or ():
                self.assertTrue(ref in topics or help_content.builtin_item(ref) is not None,
                                "%s see %s" % (topic["id"], ref))

    def test_ids_unique_well_formed(self):
        """Topic/guide/step/hint ids are unique and match the hash-route id grammar."""
        topic_ids = [t["id"] for t in help_content.TOPICS]
        guide_ids = [g["id"] for g in help_content.GUIDES]
        step_ids = ["%s.%s" % (g["id"], s["id"]) for g in help_content.GUIDES for s in g["steps"]]
        hint_ids = list(help_content.HINTS)
        all_ids = topic_ids + guide_ids + step_ids + hint_ids
        self.assertEqual(len(all_ids), len(set(all_ids)), "duplicate help ids")
        for ident in all_ids:
            self.assertRegex(ident, r"^[a-z0-9:.-]+$")
        for kind, idents in (("topic", topic_ids), ("guide", guide_ids),
                             ("step", step_ids), ("hint", hint_ids)):
            for ident in idents:
                self.assertIsNotNone(help_content.builtin_item(help_content.target_of(kind, ident)),
                                     "%s:%s does not resolve" % (kind, ident))

    def test_check_kinds_closed(self):
        """Steps may only use the closed set of check kinds help_state evaluates."""
        self.assertEqual(set(help_content.CHECK_KINDS), {
            "always", "providers_any", "cfg_eq", "cfg_set", "cfg_any", "health",
            "or_key", "tunnel_on", "tunnel_cred", "update_ok", "mix_roles",
        })
        for guide in help_content.GUIDES:
            for step in guide["steps"]:
                check = step.get("check")
                if check is None:
                    continue
                self.assertIsInstance(check, tuple, "%s.%s" % (guide["id"], step["id"]))
                self.assertTrue(check, "%s.%s" % (guide["id"], step["id"]))
                self.assertIn(check[0], help_content.CHECK_KINDS)
                for arg in check[1:]:
                    self.assertIsInstance(arg, (str, int, float, bool, type(None)))

    def test_agent_prompts_pass_pty_guard(self):
        """Every rendered prompt is accepted by term_vt._with_prompt as one argument."""
        self.assertEqual(len(help_content.RENDERED_PROMPTS), len(help_content.AGENT_PROMPTS))
        for agent_id, prompt in help_content.RENDERED_PROMPTS.items():
            self.assertEqual(term_vt._with_prompt(["claude"], prompt), ["claude", prompt],
                             "%s prompt rejected by the pty guard" % agent_id)
            self.assertNotIn("{hook}", prompt)
            self.assertNotIn("{settings}", prompt)

    def test_agent_prompts_are_not_login_rows(self):
        """No agent prompt is a login selector row (those map to a fixed argv)."""
        for agent_id, prompt in help_content.RENDERED_PROMPTS.items():
            self.assertNotIn(prompt.strip(), term_vt.LOGIN_ARGV, agent_id)
            self.assertNotEqual(prompt.strip(), "auggie auth login", agent_id)

    def test_every_agent_is_used(self):
        """Every fixed prompt is offered by a step, and every step's agent resolves."""
        used = set()
        for guide in help_content.GUIDES:
            for step in guide["steps"]:
                if step.get("agent"):
                    used.add(step["agent"])
                    self.assertIn(step["agent"], help_content.AGENT_PROMPTS)
        self.assertEqual(used, set(help_content.AGENT_PROMPTS),
                         "agent prompts no step offers: %s" % (set(help_content.AGENT_PROMPTS) - used))

    def test_reference_capabilities(self):
        """The moved capability table keeps all 61 rows and their shape."""
        self.assertGreaterEqual(set(help_content.REFERENCE),
                                {"capabilities", "providers", "shortcuts", "terminal", "states"})
        caps = help_content.REFERENCE["capabilities"]
        self.assertEqual(len(caps), 61)
        for row in caps:
            self.assertIsInstance(row, list)
            self.assertEqual(len(row), 3)
            self.assertIs(type(row[0]), int)
            self.assertIsInstance(row[1], str)
            self.assertIsInstance(row[2], str)
            self.assertTrue(row[1] and row[2])
        ids = [row[0] for row in caps]
        self.assertEqual(len(set(ids)), 61)
        self.assertEqual(sorted(ids), list(range(1, 62)))


if __name__ == "__main__":
    unittest.main()

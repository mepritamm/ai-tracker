"""Server-owned tier classification and picker/launch contract; the user's existing mapping always stands."""
from unittest import mock

from aitracker import accounts, config, models
from tests.test_models import _Wrappers, MIX_TEXT, YAML_TEXT

PRO = "deepseek/deepseek-v4-pro-0813"          # capability-tiered haiku by OpenRouter's listing
FLASH = "deepseek/deepseek-v4.1-flash-1017"
TIER_YAML = YAML_TEXT.replace("litellm_settings:", """  - model_name: or-mid
    litellm_params:
      model: anthropic/%s
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: %s
    litellm_params:
      model: anthropic/%s
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
litellm_settings:""" % (FLASH, PRO, PRO))


class _Tiers(_Wrappers):
    def setUp(self):
        super().setUp()
        for name, value in (("openrouter_tiers", {}), ("openrouter_anchors", {})):
            p = mock.patch.object(accounts, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def mix(self):
        self.yaml("claude-mix", TIER_YAML)
        path = self.wrapper("claude-mix", MIX_TEXT)
        entry = models.wrapper_entry(path)
        models._SCAN["list"] = [entry]
        return path, entry

    def api(self, wrappers):
        with mock.patch.object(models, "discover", return_value=wrappers):
            return models.api_models()


class TestModelTiers(_Tiers):
    def test_tier_of(self):
        for family in ("opus", "sonnet", "haiku", "fable"):
            self.assertEqual(models.tier_of("claude-%s-5-5" % family), family)
        self.assertEqual(models.tier_of("anthropic/claude-sonnet-5.5"), "sonnet")       # OpenRouter's documented family
        self.assertIsNone(models.tier_of("moonshotai/kimi-k3"))                         # not listed: not tiered
        self.assertIsNone(models.tier_of("v/fable-x"))                                  # no name guessing
        with mock.patch.object(accounts, "openrouter_tiers", return_value={"vendor/unknown": "fable"}):
            self.assertEqual(models.tier_of("vendor/unknown"), "fable")

    def test_roles_and_plain_lists(self):
        config.MIX_WRAPPER = "claude"
        config.MIX_ROLES = "implementer=claude-sonnet-5-5"
        data = self.api([])
        self.assertEqual([r["label"] for r in data["roles"]], ["Supervisor", "Opus-tier", "Sonnet-tier", "Haiku-tier", "Fable-tier"])
        self.assertEqual(sorted(r["env"] for r in data["roles"]), sorted(v[0] for v in models.CLAUDE_ENV.values()))
        for role in data["roles"]:
            self.assertIn(role["env"], role["hint"])
            self.assertIn("tier", role)
        self.assertEqual(data["labels"]["mapped"], "your mapping")
        self.assertEqual(data["tier_labels"]["unclassified"], "Not scored by OpenRouter")
        plain = data["wrappers"][0]
        for role, family in [("opus", "opus"), ("implementer", "sonnet"), ("cheap", "haiku"), ("reviewer", "fable")]:
            self.assertEqual(plain["servable_by_role"][role], [next(i for i in models.ANTHROPIC_MODELS if family in i)])
        self.assertEqual(plain["servable_by_role"]["main"], list(models.ANTHROPIC_MODELS))
        self.assertEqual(plain["pinned"]["implementer"], ["claude-sonnet-5-5"])
        with self.assertRaisesRegex(models.ModelError, "Sonnet-tier.*Opus-tier"):        # not mapped: still refused
            models.validate("claude", {"implementer": "claude-opus-5-5"})
        models.record_session("tier-session", "claude", {"cheap": "claude-haiku-5-5"}, "")
        self.assertEqual(models.session_mix("tier-session")["labels"], {"cheap": "Haiku-tier"})

    def test_unclassified_alias_is_supervisor_only_until_tiered(self):
        path, entry = self.mix()
        cats = {c["id"]: c for c in models.catalog([entry])}
        sv = models._servable(entry, cats)
        by = models._servable_by_role(entry, sv, models._servable_tiers(entry, cats, {}))
        self.assertIn("or-high", by["main"])
        self.assertNotIn("or-high", by["opus"])
        models.validate(path, {"implementer": "or-high"})                             # unknown tier: never refused
        by = models._servable_by_role(entry, sv, models._servable_tiers(entry, cats, {"moonshotai/kimi-k3": "sonnet"}))
        self.assertIn("or-high", by["implementer"])
        self.assertNotIn("or-high", by["opus"])

    def test_existing_mapping_with_mismatched_tier_stands(self):
        """A saved default and the wrapper's own default are the user's mapping: offered under that role and never
        refused for their (capability) tier, while an unmapped cross-tier pick is still refused. A past launch is
        history: it pins nothing, but Resume still re-applies it."""
        path, entry = self.mix()
        config.MIX_WRAPPER = path
        config.MIX_ROLES = "reviewer=" + PRO                                         # a deepseek model as Fable-tier
        with mock.patch.object(accounts, "openrouter_tiers", return_value={PRO: "haiku", FLASH: "haiku"}):
            data = self.api([entry])
            w = [x for x in data["wrappers"] if x["path"] == path][0]
            self.assertIn(PRO, w["servable_by_role"]["reviewer"])                     # pinned
            self.assertIn(PRO, w["servable_by_role"]["cheap"])                        # and its own class
            self.assertNotIn(PRO, w["servable_by_role"]["opus"])
            self.assertEqual(w["pinned"]["reviewer"][:2], [PRO, "or-mid"])            # saved default, then the wrapper's
            self.assertIn("or-mid", w["servable_by_role"]["cheap"])
            self.assertNotIn("or-mid", w["servable_by_role"]["opus"])
            self.assertEqual(models.validate(path, {"reviewer": PRO})[1], {"reviewer": PRO})
            self.assertEqual(models.validate(path, {"reviewer": "or-mid"})[1], {"reviewer": "or-mid"})
            self.assertFalse([r for r in data["role_conflicts"].get(path, []) if r["role"] == "reviewer"])
            self.assertEqual(models._default_launch(), (path, {"reviewer": PRO}))
            self.assertEqual(models.blocked_new_roles("opus=" + PRO), [])                # a save is a mapping: not refused
            with self.assertRaisesRegex(models.ModelError, "is not an Opus-tier model"):  # mapped as Fable-tier, not Opus-tier
                models.validate(path, {"opus": PRO})
            with self.assertRaisesRegex(models.ModelError, "Opus-tier"):
                models.validate(path, {"opus": "or-mid"})
            models.record_session("old", path, {"opus": PRO}, "")                     # a past launch is history, not a mapping
            w = [x for x in self.api([entry])["wrappers"] if x["path"] == path][0]
            self.assertNotIn(PRO, w["servable_by_role"]["opus"])
            with self.assertRaisesRegex(models.ModelError, "Opus-tier"):
                models.validate(path, {"opus": PRO})
            argv = models.resume_argv_for("old")                                      # ... which Resume still re-applies
            self.assertEqual(argv[-3:], [path, "--resume", "old"])
            self.assertTrue(any(PRO in a for a in argv))

    def test_blocked_by_role_follows_tier_and_mapping(self):
        """Blocked ids per role are server policy: the role's tier plus any id mapped to that role (disabled in the UI)."""
        path, entry = self.mix()
        config.MIX_ROLES = "reviewer=" + PRO
        with mock.patch.object(accounts, "openrouter_tiers", return_value={PRO: "haiku"}), \
                mock.patch.object(models, "_listing", return_value=(set(), True)):   # known listing without PRO: blocked
            data = self.api([entry])
            with self.assertRaisesRegex(models.ModelError, "blocked"):             # validate's refusal unchanged
                models.validate(path, {"reviewer": PRO})
        w = [x for x in data["wrappers"] if x["path"] == path][0]
        ids = lambda rows: [b["id"] for b in rows]
        self.assertIn(PRO, ids(w["blocked_by_role"]["reviewer"]))                   # mapped there: shown (disabled)
        self.assertIn(PRO, ids(w["blocked_by_role"]["cheap"]))                      # its own tier
        self.assertIn(PRO, ids(w["blocked_by_role"]["main"]))                       # Supervisor: every blocked id
        self.assertNotIn(PRO, ids(w["blocked_by_role"]["opus"]))
        self.assertEqual(data["blocked_by_role"]["reviewer"], w["blocked_by_role"]["reviewer"])
        self.assertEqual(data["wrappers"][0]["blocked_by_role"]["reviewer"], [])    # plain claude: nothing blocked
        self.assertNotIn(PRO, w["servable_by_role"]["reviewer"])                    # blocked is never offered enabled

    def test_empty_tier_label_is_served(self):
        self.assertIn("No model of this tier", self.api([])["labels"]["none_in_tier"])

    def test_wrapper_own_defaults_are_read(self):
        _path, entry = self.mix()
        self.assertEqual(entry["role_defaults"], {"main": "claude-opus-5-5", "implementer": "or-high",
                                                  "reviewer": "or-mid", "cheap": "or-low"})
        self.assertIsNone(models._role_default('X="$OTHER"\n# Y=a/b\n', "X"))
        self.assertEqual(models._role_default('export X=a/b\n', "X"), "a/b")
        self.assertEqual(models._role_default(': "${X:=openai/x}"\n', "X"), "openai/x")
        self.assertEqual(models._role_default('if true; then X=a/b; fi\n', "X"), "a/b")


class TestTiersFromTheCachedListing(_Wrappers):
    """Unmocked: the cached key listing (accounts._ORM) -> openrouter_tiers/anchors -> api_models()."""

    def setUp(self):
        super().setUp()
        from tests.test_openrouter_models import fixture_rows
        rows = fixture_rows()
        anchors = accounts._acct_orm_classify(rows)
        with accounts._ORM._lock:
            saved = (accounts._ORM.body, accounts._ORM.good)
            accounts._ORM.body, accounts._ORM.good = accounts._acct_orm_body("ok", rows=rows, anchors=anchors), True

        def restore():
            with accounts._ORM._lock:
                accounts._ORM.body, accounts._ORM.good = saved
        self.addCleanup(restore)

    def test_alias_tiered_from_the_cached_listing(self):
        self.yaml("claude-mix", YAML_TEXT.replace("  - model_name: or-local", """  - model_name: or-terra
    litellm_params:
      model: anthropic/openai/gpt-6.1-terra
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: or-local"""))
        path = self.wrapper("claude-mix", MIX_TEXT)
        entry = models.wrapper_entry(path)
        models._SCAN["list"] = [entry]
        with mock.patch.object(models, "discover", return_value=[entry]):
            data = models.api_models()
        w = [x for x in data["wrappers"] if x["path"] == path][0]
        self.assertIn("or-terra", w["servable_by_role"]["implementer"])              # tiered sonnet by the listing
        self.assertNotIn("or-terra", w["servable_by_role"]["opus"])
        hint = [r for r in data["roles"] if r["id"] == "implementer"][0]["hint"]
        self.assertIn("anthropic/claude-sonnet-5.5", hint)                         # the listing's sonnet anchor
        self.assertEqual({c["id"]: c["tier"] for c in data["catalog"]}["openai/gpt-6.1-terra"], "sonnet")

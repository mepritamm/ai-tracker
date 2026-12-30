"""Server-owned tier classification and picker/launch contract; the user's existing mapping always stands."""
from unittest import mock

from bob import accounts, config, gateway, models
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
        self.assertEqual([r["id"] for r in data["roles"]], list(models.ROLE_DISPLAY))   # the client offers every one of these
        self.assertEqual(set(models.ROLE_DISPLAY), set(models.ROLE_IDS))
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
        """A saved default and the wrapper's own default are the user's mapping: offered under that role, but a
        wrong-tier saved mapping is healed to that role's tier (decision 8), while an unmapped cross-tier pick is
        still refused. A past launch is history: it pins nothing, but Resume still re-applies it."""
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
            self.assertEqual(models.validate(path, {"reviewer": PRO})[1], {"reviewer": "or-mid"})   # wrong-tier: healed
            self.assertEqual(models.validate(path, {"reviewer": "or-mid"})[1], {"reviewer": "or-mid"})
            self.assertTrue([r for r in data["role_conflicts"].get(path, []) if r["role"] == "reviewer"])
            wrapper, roles, notices = models._default_launch()
            self.assertEqual((wrapper, roles), (path, {"reviewer": "or-mid"}))
            self.assertTrue(any("or-mid" in n for n in notices))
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
            self.assertEqual(argv[argv.index(path):argv.index(path) + 3], [path, "--resume", "old"])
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
        # the wrapper adds its own aliases whose upstream the key no longer lists (or-mid -> FLASH, mapped as reviewer)
        self.assertEqual(data["blocked_by_role"]["reviewer"], [b for b in w["blocked_by_role"]["reviewer"] if not b["reason"].startswith("routes to")])
        self.assertIn("or-mid", ids(w["blocked_by_role"]["reviewer"]))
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


# ------------------------------------------------------------------ D2''': key-only, live (Revision 3)
import json, os, tempfile, unittest                                              # noqa: E402

from bob import gateway                                                    # noqa: E402
from tests.test_accounts_openrouter import KEY                                   # noqa: E402
from tests.test_openrouter_models import RoutedOpener, raw_model, pub_model, public_body   # noqa: E402

TERRA, ASTRA, LUNA_PRO = "openai/gpt-6.1-terra", "openai/gpt-6.3-astra", "openai/gpt-6-luna-pro"
# The live key's shape (fix round 2026-12-15): 3 Claude 5.5 rows + 9 others, NO benchmarks in the key's own listing.
KEY12 = [raw_model(m, None, p) for m, p in (
    ("anthropic/claude-opus-5.5", 22.0), ("anthropic/claude-sonnet-5.5", 15.0), ("anthropic/claude-haiku-5.5", 5.0),
    (ASTRA, 40.0), ("google/gemini-4-neon", 12.0), ("openai/gpt-6.2-sol", 14.0), (TERRA, 10.0),
    ("deepseek/deepseek-v4-pro", 2.0), ("amazon/ergo-1.0", 3.0), ("openai/gpt-6-luna", 1.0), (LUNA_PRO, 4.0),
    ("deepseek/deepseek-v4.1-flash", 0.5))]
PUB_EXTRA = [pub_model(ASTRA, 68, 64, None, 40.0), pub_model("google/gemini-4-neon", 67, 62, None, 12.0),
             pub_model("openai/gpt-6.2-sol", 61, 57, None, 14.0), pub_model(TERRA, 55, 51, None, 10.0),
             pub_model("deepseek/deepseek-v4-pro", 29, 30, None, 2.0), pub_model("amazon/ergo-1.0", 43, 40, None, 3.0),
             pub_model("openai/gpt-6-luna", 33, 31, None, 1.0), pub_model("x/public-only", 80, 70, None, 30.0)]
LIVE_YAML = YAML_TEXT.replace("  - model_name: or-local", """  - model_name: or-terra
    litellm_params:
      model: anthropic/%s
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: %s
    litellm_params:
      model: anthropic/%s
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: or-astra
    litellm_params:
      model: anthropic/%s
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: or-bare
    litellm_params:
      model: anthropic/kimi-bare
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: or-local""" % (TERRA, TERRA, TERRA, ASTRA))


class TestKeyListingRequiredDefault(unittest.TestCase):
    def test_key_listing_required_by_default(self):
        self.assertIs(models.KEY_LISTING_REQUIRED, True)


class _KeyOnly(_Wrappers):
    """Unmocked below the opener: a saved key, the real _or_enabled, the real cached listing (accounts._ORM)."""

    def setUp(self):
        super().setUp()
        self.cfg_file = os.path.join(self.tmp, "config.json")
        self.save_key(KEY)
        for p in (mock.patch.object(config, "CONFIG_FILE", self.cfg_file),
                  mock.patch.object(models, "KEY_LISTING_REQUIRED", True),
                  mock.patch.object(models, "_or_enabled", side_effect=gateway.openrouter_enabled),
                  mock.patch.object(models, "on_listing")):                   # no auto-sync thread from _Bg's on_ok
            p.start()
            self.addCleanup(p.stop)
        accounts.usage_invalidate("openrouter")
        accounts._acct_pub_reset()
        self.addCleanup(accounts.usage_invalidate, "openrouter")
        self.addCleanup(accounts._acct_pub_reset)

    def save_key(self, key):
        with open(self.cfg_file, "w") as fh:
            json.dump({"OPENROUTER_API_KEY": key} if key else {}, fh)

    def listing(self, key_models, extra=PUB_EXTRA):
        o = RoutedOpener([{"data": key_models, "total_count": len(key_models)}], [public_body(extra)])
        with mock.patch.object(accounts, "_acct_open", return_value=o):
            accounts._ORM._work(accounts._ORM._gen)
        return o

    def mix(self):
        self.yaml("claude-mix", LIVE_YAML)
        path = self.wrapper("claude-mix", MIX_TEXT)
        entry = models.wrapper_entry(path)
        models._SCAN["list"] = [entry]
        return path, entry

    def api(self, entry):
        with mock.patch.object(models, "discover", return_value=[entry] if entry else []):
            return models.api_models()

    @staticmethod
    def wr(data, path):
        return [w for w in data["wrappers"] if w["path"] == path][0]

    @staticmethod
    def offered(data):
        return {m for w in data["wrappers"] for ids in (w.get("servable_by_role") or {}).values() for m in ids}


class TestKeyOnlyCatalog(_KeyOnly):
    def test_end_to_end_key_plus_public_into_api_models(self):
        path, entry = self.mix()
        o = self.listing(KEY12)
        self.assertEqual(len(o.pub_reqs), 1)
        self.assertIsNone(o.pub_reqs[0][0].get_header("Authorization"))
        data = self.api(entry)
        w = self.wr(data, path)
        self.assertIn("or-terra", w["servable_by_role"]["implementer"])               # terra eng 55 -> Sonnet-tier
        self.assertIn("or-astra", w["servable_by_role"]["opus"])                      # astra eng 68 -> Opus-tier
        self.assertNotIn("or-astra", w["servable_by_role"]["reviewer"])
        tiers = {c["id"]: c["tier"] for c in data["catalog"]}
        self.assertEqual((tiers[TERRA], tiers[ASTRA], tiers[LUNA_PRO]), ("sonnet", "opus", None))
        self.assertNotIn("x/public-only", tiers)
        self.assertNotIn("x/public-only", self.offered(data))
        self.assertEqual(data["openrouter"], {"enabled": True, "known": True, "label": ""})
        self.assertIn("or-bare", [b["id"] for b in w["blocked_by_role"]["main"]])     # an upstream the key can't list
        self.assertTrue(all("/" not in m or m in {r["id"] for r in KEY12} for m in self.offered(data)))

    def test_removed_from_key_disappears_and_is_labelled(self):
        path, entry = self.mix()
        config.MIX_ROLES = "implementer=" + TERRA
        self.listing(KEY12)
        w = self.wr(self.api(entry), path)
        self.assertIn(TERRA, w["servable_by_role"]["implementer"])
        self.assertIn("or-terra", w["servable_by_role"]["implementer"])
        models.record_session("old", path, {"implementer": TERRA}, "")
        self.listing([m for m in KEY12 if m["id"] != TERRA])                          # tomorrow: terra left the key
        data = self.api(entry)
        w = self.wr(data, path)
        self.assertNotIn(TERRA, self.offered(data))
        self.assertNotIn("or-terra", self.offered(data))
        rows = {b["id"]: b["reason"] for b in w["blocked_by_role"]["implementer"]}
        self.assertIn("removed from your OpenRouter key", rows[TERRA])
        rows = {b["id"]: b["reason"] for b in w["blocked_by_role"]["main"]}           # Supervisor: every blocked row
        self.assertIn("routes to %s — removed from your OpenRouter key" % TERRA, rows["or-terra"])
        with self.assertRaisesRegex(models.ModelError, "is blocked: removed from your OpenRouter key"):
            models.validate(path, {"implementer": TERRA})                          # pinned, but removed: refused
        with self.assertRaisesRegex(models.ModelError, "routes to %s" % TERRA):
            models.validate(path, {"opus": "or-terra"})
        with self.assertRaisesRegex(models.ModelError, "removed from your key.*or-high"):
            models.resume_argv_for("old")                                      # resume refuses a removed pick, naming the fallback

    def test_never_loaded_offers_no_openrouter_ids(self):
        path, entry = self.mix()
        config.MIX_WRAPPER, config.MIX_MODELS = path, "x/other"
        config.MIX_ROLES = "implementer=" + TERRA
        data = self.api(entry)
        offered = self.offered(data)
        self.assertFalse([m for m in offered if "/" in m], offered)
        self.assertFalse({"or-terra", "or-astra", "or-high", "or-bare"} & offered)   # or-bare: upstream in no catalog
        self.assertIn("claude-opus-5-5", self.wr(data, path)["servable_by_role"]["opus"])   # Anthropic pass-through
        self.assertEqual(data["openrouter"]["label"], "Loading your OpenRouter key's models…")
        self.assertFalse(data["role_conflicts"])                                  # a pinned default is not a conflict
        with self.assertRaisesRegex(models.ModelError, "isn't loaded yet"):
            models.validate(path, {"main": "x/other"})
        self.assertEqual(models.validate(path, {"implementer": TERRA})[1], {"implementer": TERRA})
        self.assertEqual(models._default_launch(), (path, {"implementer": TERRA}, []))

    def test_first_failure_label_and_later_failure_keeps_last_good(self):
        path, entry = self.mix()
        with accounts._ORM._lock:
            accounts._ORM.body, accounts._ORM.good, accounts._ORM.ran = accounts._acct_orm_body("error", "boom"), False, True
        data = self.api(entry)
        self.assertIn("couldn't be loaded (boom)", data["openrouter"]["label"])
        self.assertFalse([m for m in self.offered(data) if "/" in m])
        self.listing(KEY12)
        with accounts._ORM._lock:
            accounts._ORM.body = dict(accounts._ORM.body, stale=True, error="boom2")
        data = self.api(entry)
        self.assertIn("or-terra", self.offered(data))
        self.assertRegex(data["openrouter"]["label"], r"from \d+ min ago — the last refresh failed \(boom2\)")

    def test_no_key_hides_openrouter(self):
        path, entry = self.mix()
        self.save_key("")
        config.MIX_WRAPPER = path
        config.MIX_ROLES = "opus=claude-opus-5-5\nimplementer=" + TERRA + "\ncheap=or-high"   # or-high: a mix alias (B6)
        o = RoutedOpener([{"data": KEY12}], [public_body(PUB_EXTRA)])
        with mock.patch.object(accounts, "_acct_open", return_value=o):
            data = self.api(entry)
        self.assertEqual((o.reqs, o.pub_reqs), ([], []))                          # no OpenRouter host is contacted
        self.assertIs(data["openrouter"]["enabled"], False)
        self.assertEqual([w["path"] for w in data["wrappers"]], ["claude"])
        self.assertEqual({c["provider"] for c in data["catalog"]}, {"anthropic"})
        self.assertEqual(data["defaults"], {"wrapper": "", "picker_wrapper": "claude", "roles": {"opus": "claude-opus-5-5"}})
        self.assertEqual((data["role_conflicts"], data["blocked_by_role"]["main"]), ({}, []))
        self.assertFalse([r for r in data["roles"] if "OR_MODEL" in r["hint"] or "OpenRouter" in r["hint"]])
        with self.assertRaisesRegex(models.ModelError, "save your OpenRouter key"):
            models.validate(path, {})
        self.assertEqual(models._default_launch(), (None, None, []))                   # never a mix wrapper ...
        self.assertEqual(models.validate("claude", {"opus": "claude-opus-5-5"})[1], {"opus": "claude-opus-5-5"})  # plain works

    def test_no_key_resume_pick_of_scanned_mix_is_accepted(self):
        path, _ = self.mix()
        self.save_key("")
        argv, info = models.resume_plan("resume-no-key", choice=path)
        self.assertEqual(info["path"], path)
        pos = argv.index("--resume")
        self.assertEqual(argv[pos - 1:pos + 2], [path, "--resume", "resume-no-key"])
        self.assertIn(gateway.ALLOW_BYPASS, argv)

    def test_no_key_new_launch_of_same_mix_is_rejected(self):
        path, _ = self.mix()
        self.save_key("")
        with self.assertRaisesRegex(models.ModelError, "save your OpenRouter key"):
            models.launch_argv({"wrapper": path, "roles": {}})

    def test_blank_role_with_off_key_wrapper_default_is_refused(self):           # R3 review B1 (user decision)
        path, entry = self.mix()                       # MIX_TEXT: Sonnet-tier defaults to or-high -> kimi-k3
        config.MIX_WRAPPER = path
        self.listing(KEY12)                            # kimi-k3 is not on the key
        with self.assertRaisesRegex(models.ModelError, r"Sonnet-tier: wrapper default is not on your OpenRouter key "
                                                       r"— pick a model \(or-high → moonshotai/kimi-k3\)"):
            models.validate(path, {})
        self.assertEqual(models.validate(path, {"implementer": "or-terra"})[1], {"implementer": "or-terra"})
        data = self.api(entry)
        w = self.wr(data, path)
        self.assertEqual(set(w["default_blocked"]), {"implementer"})
        self.assertIn("wrapper default is not on your OpenRouter key", w["default_blocked"]["implementer"])
        self.assertEqual(self.wr(data, "claude")["default_blocked"], {})
        self.assertEqual(data["defaults"]["picker_wrapper"], "claude")           # the picker starts on plain claude
        self.assertEqual(data["defaults"]["wrapper"], path)                      # the saved default is unchanged
        self.assertEqual(models._default_launch(), (path, {}, []))                 # unusable default: the mix wrapper, no roles
        config.MIX_ROLES = "implementer=" + TERRA
        self.assertEqual(models._default_launch(), (path, {"implementer": TERRA}, []))
        models.record_session("old", path, {}, "")
        with self.assertRaisesRegex(models.ModelError, "Sonnet-tier: wrapper default is not on your OpenRouter key"):
            models.resume_argv_for("old")                                      # the same blank role is now refused

    def test_resume_refuses_blank_role_on_blocked_wrapper_default(self):
        path, entry = self.mix()                       # MIX_TEXT: Sonnet-tier defaults to or-high -> kimi-k3
        self.listing(KEY12)                            # kimi-k3 is not on the key
        models.record_session("old", path, {}, "")
        for call in (lambda: models.resume_plan("old", choice=path),
                     lambda: models.resume_argv_for("old")):
            with self.assertRaisesRegex(models.ModelError, "Sonnet-tier: wrapper default is not on your OpenRouter key"
                                                           ".*Resume on… → Models"):
                call()

    def test_resume_with_picked_role_keeps_argv_shape(self):
        path, entry = self.mix()
        models.record_session("old", path, {"implementer": TERRA}, "")
        argv, info = models.resume_plan("old", choice=path)
        self.assertEqual(info["path"], path)
        self.assertEqual(argv, [models.ENV_BIN, "-u", "ANTHROPIC_MODEL", "-u", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                                "-u", "ANTHROPIC_DEFAULT_FABLE_MODEL", "-u", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                                "-u", models.AUTO_MODE_ENV, "-u", "OPENROUTER_API_KEY",
                                "OR_KEY_CMD=" + gateway.or_key_cmd(),
                                "ANTHROPIC_DEFAULT_SONNET_MODEL=" + TERRA, path, "--resume", "old",
                                gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])

    def test_repick_save_refuses_blank_blocked_default(self):
        path, entry = self.mix()
        self.listing(KEY12)
        with self.assertRaisesRegex(models.ModelError, "Sonnet-tier: wrapper default is not on your OpenRouter key"):
            models.save_session_roles("s", path, {"main": TERRA})
        self.assertEqual(models.save_session_roles("s", path, {"main": TERRA, "implementer": TERRA})["roles"],
                         {"main": TERRA, "implementer": TERRA})

    def test_resume_defaults_cold_pending_then_warm_blocked(self):
        path, entry = self.mix()
        models.record_session("old", path, {}, "")
        info = {"path": path, "kind": "mix", "error": "", "silent_gateway": False}
        self.assertEqual(models.resume_defaults(info, "old"),
                         {"default_blocked": {}, "defaults_pending": True})
        argv = models._resume_argv("old", entry, models.mix_record("old"))
        self.assertEqual(argv[argv.index("--resume"):argv.index("--resume") + 2], ["--resume", "old"])
        self.assertIn(gateway.ALLOW_BYPASS, argv)
        self.listing(KEY12)
        got = models.resume_defaults(info, "old")
        self.assertEqual(set(got["default_blocked"]), {"implementer"})
        self.assertIn("wrapper default is not on your OpenRouter key", got["default_blocked"]["implementer"])
        self.assertIs(got["defaults_pending"], False)
        for other in ({"path": path, "kind": "or-lib"}, {"path": "claude", "kind": "plain"}):
            self.assertEqual(models.resume_defaults(other, "old"),
                             {"default_blocked": {}, "defaults_pending": False})

    def test_pending_wrapper_default_still_launches(self):                       # R3 review B1: not loaded = allowed
        path, entry = self.mix()
        self.assertEqual(models.validate(path, {}), (models.wrapper_entry(path), {}))

    def test_save_while_loading_refuses_new_ids_keeps_saved(self):               # R3 review B3
        self.mix()
        config.MIX_MODELS = "x/never-listed"
        config.MIX_ROLES = "implementer=" + TERRA
        self.assertEqual(models.blocked_new_roles("implementer=" + TERRA), [])
        got = models.blocked_new_roles("implementer=x/never-listed")
        self.assertEqual([(r, m) for r, m, _ in got], [("implementer", "x/never-listed")])
        self.assertIn("isn't loaded yet", got[0][2])

    def test_or_routed_builtin_name_follows_its_alias(self):                     # R3 review B4
        yaml = LIVE_YAML.replace("""  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }""", """  - model_name: claude-opus-5-5
    litellm_params:
      model: anthropic/anthropic/claude-opus-5.9
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY""")
        self.assertNotEqual(yaml, LIVE_YAML)
        self.yaml("claude-mix", yaml)
        path = self.wrapper("claude-mix", MIX_TEXT)
        entry = models.wrapper_entry(path)
        models._SCAN["list"] = [entry]
        w = self.wr(self.api(entry), path)                       # listing unknown: the alias is pending, not offered
        self.assertNotIn("claude-opus-5-5", w["servable_by_role"]["opus"])
        self.listing(KEY12)
        w = self.wr(self.api(entry), path)
        self.assertNotIn("claude-opus-5-5", w["servable_by_role"]["opus"])
        self.assertIn("claude-opus-5-5", [b["id"] for b in w["blocked_by_role"]["main"]])
        with self.assertRaisesRegex(models.ModelError, "routes to anthropic/claude-opus-5.9"):
            models.validate(path, {"opus": "claude-opus-5-5"})

    def test_sync_refused_while_listing_unknown(self):
        path, entry = self.mix()
        yp = os.path.join(entry["config_dir"], "litellm.yaml")
        with open(yp, "rb") as fh:
            before = fh.read()
        with self.assertRaisesRegex(models.ModelError, "isn't loaded yet"):
            models.sync_aliases(path)
        with open(yp, "rb") as fh:
            self.assertEqual(fh.read(), before)

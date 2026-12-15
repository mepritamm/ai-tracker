"""accounts: OpenRouter /models/user listing + tier policy. The network is a fake opener; no socket is opened."""
import io
import json
import os
import unittest
import urllib.error

from aitracker import accounts
from tests.test_accounts_openrouter import Base, KEY, FakeOpener

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "openrouter_models_user.json")
URL0 = "https://us.openrouter.ai/api/v1/models/user?limit=1000&offset=0"
ROW_KEYS = {"id", "name", "tier", "basis", "intel", "alias_of", "free", "id_ok", "context", "max_output", "in_per_m", "out_per_m", "params", "modality"}


def fixture():
    with open(FIX) as fh:
        return json.load(fh)


def raw_model(mid, intel, out_per_m, tools=True, alias=None):
    m = {"id": mid, "pricing": {"prompt": "0", "completion": None if out_per_m is None else "%.10f" % (out_per_m / 1e6)},
         "supported_parameters": ["tools", "tool_choice"] if tools else ["temperature"]}
    if intel is not None:
        m["benchmarks"] = {"artificial_analysis": {"intelligence_index": intel}}
    if alias:
        m["alias_target"] = {"slug": alias, "name": alias}
    return m


def raw_fixture(opus_alias="anthropic/claude-opus-5.5"):
    """The live listing's shape (2026-12-15, reports/openrouter-tier-research.md): the four ~-latest aliases + targets."""
    out = []
    for c, target, intel, price in (("fable", "anthropic/claude-fable-5.2", 65, 50.0), ("opus", opus_alias, 59, 20.0),
                                    ("sonnet", "anthropic/claude-sonnet-5.5", 55, 15.0), ("haiku", "anthropic/claude-haiku-5.5", 37, 5.0)):
        out.append(raw_model("~anthropic/claude-%s-latest" % c, None, price, alias=target))
        if target == "anthropic/claude-opus-5.5" or c != "opus":
            out.append(raw_model(target, intel, price))
    out += [raw_model("anthropic/claude-opus-5.5", 59, 20.0)] if opus_alias != "anthropic/claude-opus-5.5" else []
    out += [raw_model("openai/gpt-6.1-terra", 51, 10.0), raw_model("deepseek/deepseek-v4.1-flash-1017", 32, 1.0),
            raw_model("moonshotai/kimi-k3", 17, 2.0), raw_model("x/top", 70, 30.0), raw_model("x/astra", None, 40.0),
            raw_model("x/notools", 60, 10.0, tools=False), raw_model("anthropic/claude-opus-4.8", None, 75.0),
            raw_model("anthropic/claude-mythos-5.2", None, 60.0)]
    return out


def fixture_rows(opus_alias="anthropic/claude-opus-5.5"):
    return [accounts._acct_orm_row(m) for m in raw_fixture(opus_alias)]


def orow(mid, intel, out_per_m):
    return accounts._acct_orm_row(raw_model(mid, intel, out_per_m))


def classify_fixture(extra=None, alias="anthropic/claude-opus-5.5"):
    rows = fixture_rows(alias) + ([extra] if extra else [])
    return rows, accounts._acct_orm_classify(rows)


def raw(i, price="0.000001"):
    return {"id": "v/m-%d" % i, "name": "M%d" % i, "pricing": {"prompt": price, "completion": price}}


class ListingTests(Base):
    def produce(self):
        return accounts._acct_orm_producer()

    def get(self, fresh=False):
        accounts.openrouter_models(fresh)
        if accounts._ORM._th:
            accounts._ORM._th.join(5)
        return accounts.openrouter_models(False)

    def test_fixture_parses_to_trimmed_rows(self):
        fx = fixture()
        self.opener(fx)
        b, ok, _ = self.produce()
        self.assertTrue(ok)
        self.assertEqual((b["state"], b["total"], b["skipped"], b["truncated"]), ("ok", fx["total_count"], 0, False))
        self.assertEqual(len(b["models"]), len(fx["data"]))
        self.assertEqual(b["total"], len(b["models"]))
        for r in b["models"]:
            self.assertEqual(set(r), ROW_KEYS)
        self.assertNotIn("description", json.dumps(b))
        self.assertNotIn("aa_index", json.dumps(b))
        self.assertEqual(b["host"], "us.openrouter.ai")
        self.assertEqual([t["id"] for t in b["tiers"]], ["fable", "opus", "sonnet", "haiku", "unclassified"])

    def test_tier_rule_on_fixture(self):
        self.opener(fixture())
        b, _, _ = self.produce()
        got = {r["id"]: (r["tier"], r["basis"]) for r in b["models"]}
        self.assertEqual(got, {"anthropic/claude-opus-5.5": ("opus", "family"), "anthropic/claude-sonnet-5.5": ("sonnet", "family"),
                               "anthropic/claude-haiku-5.5": ("haiku", "family"), "amazon/ergo-1.0": (None, "no-anchors")})
        o = [r for r in b["models"] if r["tier"] == "opus"][0]
        self.assertEqual((o["out_per_m"], o["in_per_m"], o["context"], o["max_output"], o["id_ok"]), (22.0, 4.4, 1000000, 128000, True))
        self.assertIn("tools", o["params"])

    def test_tier_unit_cases(self):
        rows, anchors = classify_fixture()
        got = {r["id"]: (r["tier"], r["basis"]) for r in rows}
        self.assertEqual({c: a["intel"] for c, a in anchors.items()}, {"fable": 65, "opus": 59, "sonnet": 55, "haiku": 37})
        self.assertEqual(anchors["opus"]["id"], "anthropic/claude-opus-5.5")          # the alias's target, not the max
        self.assertEqual(got["openai/gpt-6.1-terra"], ("sonnet", "intelligence"))
        self.assertEqual(got["deepseek/deepseek-v4.1-flash-1017"], ("haiku", "intelligence"))
        self.assertEqual(got["moonshotai/kimi-k3"], ("haiku", "intelligence"))
        self.assertEqual(got["x/top"], ("fable", "intelligence"))
        self.assertEqual(got["x/astra"], (None, "unscored"))                    # $40/M, no index: price never classifies
        self.assertEqual(got["x/notools"], (None, "no-tools"))
        self.assertEqual(got["anthropic/claude-opus-4.8"], ("opus", "family"))
        self.assertEqual(got["anthropic/claude-mythos-5.2"], (None, "unscored"))
        self.assertEqual(got["~anthropic/claude-sonnet-latest"], ("sonnet", "family"))
        rows = fixture_rows()                                                       # family wins over the tools gate,
        [r for r in rows if r["id"] == "anthropic/claude-opus-4.8"][0]["params"] = []  # as models.tier_of
        accounts._acct_orm_classify(rows)
        self.assertEqual([(r["tier"], r["basis"]) for r in rows if r["id"] == "anthropic/claude-opus-4.8"], [("opus", "family")])

    def test_exact_tie_breaks_on_price_then_lower_class(self):
        for price, want in ((40.0, ("fable", "intelligence+price")), (20.0, ("opus", "intelligence+price")),
                            (None, ("opus", "intelligence"))):
            rows, _ = classify_fixture(orow("x/tie", 62, price))
            self.assertEqual([(r["tier"], r["basis"]) for r in rows if r["id"] == "x/tie"], [want], price)

    def test_anchors_come_from_the_listing(self):
        base = {r["id"]: r for r in classify_fixture()[0]}
        self.assertEqual(base["openai/gpt-6.1-terra"]["tier"], "sonnet")
        rows, anchors = classify_fixture(orow("anthropic/claude-opus-9", 52, 20.0),       # opus alias now targets a 52
                                         alias="anthropic/claude-opus-9")
        self.assertEqual(anchors["opus"]["intel"], 52)
        self.assertEqual({r["id"]: r["tier"] for r in rows}["openai/gpt-6.1-terra"], "opus")

    def test_anchor_fallbacks(self):
        rows = [r for r in fixture_rows() if not r["id"].startswith("~")]           # no alias rows: max of the family
        anchors = accounts._acct_orm_classify(rows)
        self.assertEqual({c: a["intel"] for c, a in anchors.items()}, {"fable": 65, "opus": 59, "sonnet": 55, "haiku": 37})
        one = [orow("anthropic/claude-opus-5.5", 59, 20.0), orow("openai/gpt-6.1-terra", 51, 10.0), orow("x/astra", None, 40.0)]
        self.assertEqual(len(accounts._acct_orm_classify(one)), 1)
        self.assertEqual([(r["tier"], r["basis"]) for r in one[1:]], [(None, "no-anchors"), (None, "no-anchors")])

    def test_row_keeps_intel_and_alias_slug(self):
        r = accounts._acct_orm_row({"id": "~anthropic/claude-opus-latest", "alias_target": {"slug": "anthropic/claude-opus-5.5"},
                                    "benchmarks": {"artificial_analysis": {"intelligence_index": 59, "engineering_index": 60}}})
        self.assertEqual((r["intel"], r["alias_of"]), (59, "anthropic/claude-opus-5.5"))
        for bad in ("59", True, float("nan"), 101, -1, None):
            r = accounts._acct_orm_row({"id": "a/b", "benchmarks": {"artificial_analysis": {"intelligence_index": bad}}})
            self.assertIsNone(r["intel"], bad)
        for slug in ("bad slug!", 7, None):
            self.assertIsNone(accounts._acct_orm_row({"id": "a/b", "alias_target": {"slug": slug}})["alias_of"], slug)

    def test_free_model_row(self):
        r = accounts._acct_orm_row({"id": "v/m:free", "pricing": {"prompt": "0", "completion": "0"}})
        self.assertEqual((r["tier"], r["free"], r["name"]), (None, True, "v/m:free"))   # tiered by the whole listing
        self.assertIsNone(accounts._acct_orm_row({"name": "no id"}))
        self.assertIsNone(accounts._acct_orm_row("x"))

    def test_request_shape(self):
        o = self.opener(fixture())
        self.produce()
        self.assertEqual(len(o.reqs), 1)
        req, timeout = o.reqs[0]
        self.assertEqual(req.full_url, URL0)
        self.assertEqual(timeout, 20)
        self.assertEqual(req.get_header("Authorization"), "Bearer " + KEY)
        self.assertEqual(req.get_header("User-agent"), "ai-tracker")
        self.assertEqual(set(k.lower() for k in req.headers), {"authorization", "accept", "user-agent"})

    def test_pagination_by_offset_never_follows_links_next(self):
        p1 = {"data": [raw(i) for i in range(1000)], "total_count": 1500, "links": {"next": "https://evil.example/x"}}
        p2 = {"data": [raw(i) for i in range(1000, 1500)], "total_count": 1500, "links": {"next": "https://evil.example/y"}}
        o = self.opener(p1, p2)
        b, ok, _ = self.produce()
        self.assertEqual([r[0].full_url for r in o.reqs],
                         [URL0, "https://us.openrouter.ai/api/v1/models/user?limit=1000&offset=1000"])
        self.assertEqual((ok, len(b["models"]), b["truncated"]), (True, 1500, False))

    def test_page_cap_sets_truncated(self):
        page = {"data": [raw(i) for i in range(1000)], "total_count": 9999, "links": {"next": None}}
        o = self.opener(page)
        b, _, _ = self.produce()
        self.assertEqual(len(o.reqs), accounts._ACCT_ORM_PAGES)
        self.assertEqual((b["truncated"], b["total"], b["state"]), (True, 9999, "ok"))

    def test_size_cap(self):
        self.opener(b"x" * (accounts._ACCT_ORM_MAX + 1))
        b, ok, _ = self.produce()
        self.assertEqual((b["state"], ok), ("error", False))
        self.assertIn("too large", b["error"])

    def test_unrecognised_and_skipped(self):
        self.opener({"nope": 1})
        b, ok, _ = self.produce()
        self.assertEqual((b["state"], ok), ("error", False))
        self.opener({"data": [raw(1), {"name": "bad"}, 7], "total_count": 3})
        b, ok, _ = self.produce()
        self.assertEqual((ok, len(b["models"]), b["skipped"]), (True, 1, 2))

    def _403(self, text=None):
        body = json.dumps({"error": {"message": text, "code": 403}}).encode() if text else b"{}"
        return urllib.error.HTTPError(accounts._ACCT_ORM_URL, 403, "Forbidden", {}, io.BytesIO(body))

    def test_401_403_hold_until_key_replaced(self):
        o = self.opener(self._403())
        self.assertEqual(self.get()["state"], "rejected")
        self.now[0] += 3600
        self.assertEqual(self.get(fresh=True)["state"], "rejected")
        self.assertEqual(len(o.reqs), 1)
        accounts.usage_invalidate("openrouter")
        o2 = self.opener(fixture())
        self.assertEqual(self.get()["state"], "ok")
        self.assertEqual(len(o2.reqs), 1)

    def test_region_403_message_surfaced(self):
        self.opener(self._403("This request arrived on the global data region, but the key's workspace permits requests only on these OpenRouter hostnames: us.openrouter.ai."))
        b, ok, _ = self.produce()
        self.assertEqual((b["state"], ok), ("rejected", False))
        self.assertIn("us.openrouter.ai", b["error"])

    def test_backoff_doubles_on_own_counter(self):
        self.opener(urllib.error.HTTPError(accounts._ACCT_ORM_URL, 500, "x", {}, io.BytesIO(b"")))
        holds = [self.produce()[2] for _ in range(3)]
        self.assertEqual(holds, [30.0, 60.0, 120.0])
        self.assertEqual(accounts._ACCT_STATE["or_n"], 0)
        self.assertEqual(accounts._ACCT_STATE["orm_n"], 3)

    def test_no_key_no_network(self):
        with open(self.cfg, "w") as fh:
            json.dump({}, fh)
        o = self.opener(fixture())
        b = accounts.openrouter_models(True)
        self.assertEqual((b["key_set"], b["state"], b["models"]), (False, "not_set", []))
        self.assertEqual(o.reqs, [])
        self.assertEqual(self.produce()[0]["state"], "not_set")
        self.assertEqual(o.reqs, [])

    def test_sorted_server_side(self):
        self.opener({"data": raw_fixture() + [raw_model("a/zz", None, 9.0), raw_model("a/aa", None, 9.0),
                                              raw_model("x/nt", 40, 1.0, tools=False)], "total_count": 99})
        b, _, _ = self.produce()
        ids = [r["id"] for r in b["models"]]
        tiers = [r["tier"] or "unclassified" for r in b["models"]]
        order = [t["id"] for t in b["tiers"]]
        self.assertEqual(tiers, sorted(tiers, key=order.index))                    # grouped top-down, unscored last
        self.assertEqual(ids[-2:], ["a/aa", "a/zz"])                               # unscored, no price tie-break: id
        self.assertLess(ids.index("x/top"), ids.index("anthropic/claude-fable-5.2"))  # highest index first in a group
        self.assertEqual({c: a["intel"] for c, a in b["anchors"].items()}, {"fable": 65, "opus": 59, "sonnet": 55, "haiku": 37})
        self.assertEqual(accounts.openrouter_tiers(), {})                          # not cached here: no socket, {}

    def test_rule_text_comes_from_the_anchors(self):
        rules = {t["id"]: t["rule"] for t in accounts._acct_orm_body("loading")["tiers"]}
        self.assertIn("no Claude Opus score", rules["opus"])
        self.assertNotRegex(" ".join(rules.values()), r"\$\d|completion|price")
        anchors = accounts._acct_orm_classify(fixture_rows())
        rules = accounts._acct_tier_rules(anchors)
        self.assertIn("anthropic/claude-opus-5.5, 59", rules["opus"])
        self.assertIn("mapped", rules["opus"])
        self.assertIn("Intelligence Index", rules["unclassified"])

    def test_tiering_note_when_listing_has_no_claude_scores(self):
        self.assertIn("no Claude scores", accounts._acct_orm_body("ok", anchors={})["tiering"])
        two = {"opus": {"id": "a", "intel": 59, "out_per_m": 1}, "sonnet": {"id": "b", "intel": 55, "out_per_m": 1}}
        self.assertEqual(accounts._acct_orm_body("ok", anchors=two)["tiering"], "")
        self.assertEqual(accounts._acct_orm_body("loading")["tiering"], "")       # only judged on a real listing

    def test_403_message_sanitised(self):
        self.opener(self._403("\x1b[31mbad\nline" + "A" * 500))
        b, _, _ = self.produce()
        self.assertNotIn("\x1b", b["error"])
        self.assertNotIn("\n", b["error"])
        self.assertLessEqual(len(b["error"]), 200)

    def test_cache_ttl_and_invalidate_resets(self):
        o = self.opener(fixture())
        self.assertEqual(self.get()["state"], "ok")
        self.now[0] += 10
        self.get(fresh=True)
        self.assertEqual(len(o.reqs), 1)
        accounts._ACCT_STATE["orm_n"] = 4
        accounts.usage_invalidate("openrouter")
        self.assertEqual(accounts._ACCT_STATE["orm_n"], 0)


if __name__ == "__main__":
    unittest.main()

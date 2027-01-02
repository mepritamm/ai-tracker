"""accounts: OpenRouter /models/user listing + tier policy. The network is a fake opener; no socket is opened."""
import io
import json
import os
import unittest
import urllib.error
from unittest import mock

from bob import accounts
from tests.test_accounts_openrouter import Base, KEY, FakeOpener, Resp

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "openrouter_models_user.json")
URL0 = "https://us.openrouter.ai/api/v1/models/user?limit=1000&offset=0"
PUB0 = "https://openrouter.ai/api/v1/models?limit=1000&offset=0"
ROW_KEYS = {"id", "name", "tier", "basis", "eng", "intel", "da_code", "score", "alias_of", "free", "id_ok", "context",
            "max_output", "in_per_m", "out_per_m", "params", "modality"}
# The public listing's Claude anchors (2026-12-15, plan F.0): class -> (target id, eng, intel, Design Arena code ELO, $/M out)
PUB_ANCHORS = (("fable", "anthropic/claude-fable-5.2", 73, 65, 1462, 50.0), ("opus", "anthropic/claude-opus-5.5", 65, 59, 1440, 20.0),
               ("sonnet", "anthropic/claude-sonnet-5.5", 59, 55, 1416, 15.0), ("haiku", "anthropic/claude-haiku-5.5", 43, 37, 1337, 5.0))


class RoutedOpener:
    """Serves the KEY listing (us.openrouter.ai, scripted like FakeOpener; recorded in .reqs) and the PUBLIC listing
    (openrouter.ai; its own script, recorded in .pub_reqs) separately. Default public body: an empty listing."""

    def __init__(self, script, pub=None):
        self.key = FakeOpener(script)
        self.pub = list(pub) if pub else [{"data": [], "total_count": 0}]
        self.reqs, self.pub_reqs = self.key.reqs, []

    def open(self, req, timeout=None):
        if req.full_url.startswith(accounts._ACCT_PUB_URL + "?"):
            self.pub_reqs.append((req, timeout))
            x = self.pub.pop(0) if len(self.pub) > 1 else self.pub[0]
            if isinstance(x, BaseException):
                raise x
            return Resp(json.dumps(x).encode() if not isinstance(x, bytes) else x)
        return self.key.open(req, timeout)


def pub_model(mid, eng=None, intel=None, da=None, out_per_m=None, alias=None, name="PUBLIC-NAME"):
    m = {"id": mid, "name": name, "description": "PUBLIC-DESCRIPTION", "pricing": {"prompt": "0", "completion":
         None if out_per_m is None else "%.10f" % (out_per_m / 1e6)}, "supported_parameters": ["tools"]}
    aa = {k: v for k, v in (("engineering_index", eng), ("intelligence_index", intel)) if v is not None}
    bm = {}
    if aa:
        bm["artificial_analysis"] = aa
    if da is not None:
        bm["design_arena"] = [{"arena": "models", "category": "codecategories", "elo": da}]
    if bm:
        m["benchmarks"] = bm
    if alias:
        m["alias_target"] = {"slug": alias}
    return m


def public_body(extra=()):
    """The public listing's four ~-latest aliases + their targets (F.0 values), plus `extra` models."""
    data = []
    for c, target, eng, intel, da, price in PUB_ANCHORS:
        data.append(pub_model("~anthropic/claude-%s-latest" % c, alias=target))
        data.append(pub_model(target, eng, intel, da, price))
    return {"data": data + list(extra), "total_count": len(data) + len(extra)}


def fixture():
    with open(FIX) as fh:
        return json.load(fh)


def raw_model(mid, intel, out_per_m, tools=True, alias=None, eng=None, da=None):
    m = {"id": mid, "pricing": {"prompt": "0", "completion": None if out_per_m is None else "%.10f" % (out_per_m / 1e6)},
         "supported_parameters": ["tools", "tool_choice"] if tools else ["temperature"]}
    aa = {k: v for k, v in (("intelligence_index", intel), ("engineering_index", eng)) if v is not None}
    if aa:
        m["benchmarks"] = {"artificial_analysis": aa}
    if da is not None:
        m.setdefault("benchmarks", {})["design_arena"] = [{"arena": "models", "category": "codecategories", "elo": da}]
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


def eng_rows():
    """Anchor rows with all three scores (the public F.0 values) and their ~-latest aliases, as key-listing rows."""
    out = []
    for c, target, eng, intel, da, price in PUB_ANCHORS:
        out.append(accounts._acct_orm_row(raw_model("~anthropic/claude-%s-latest" % c, None, price, alias=target)))
        out.append(accounts._acct_orm_row(raw_model(target, intel, price, eng=eng, da=da)))
    return out


def tier(rows, mid):
    return [(r["tier"], r["basis"]) for r in rows if r["id"] == mid][0]


def raw(i, price="0.000001"):
    return {"id": "v/m-%d" % i, "name": "M%d" % i, "pricing": {"prompt": price, "completion": price}}


class _ListingBase(Base):
    def setUp(self):
        super().setUp()
        accounts._acct_pub_reset()
        self.addCleanup(accounts._acct_pub_reset)

    def opener(self, *script, pub=None):
        o = RoutedOpener(list(script), pub)
        p = mock.patch.object(accounts, "_acct_open", return_value=o)
        p.start()
        self.addCleanup(p.stop)
        return o

    def produce(self):
        return accounts._acct_orm_producer()

    def get(self, fresh=False):
        accounts.openrouter_models(fresh)
        if accounts._ORM._th:
            accounts._ORM._th.join(5)
        return accounts.openrouter_models(False)


class ListingTests(_ListingBase):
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
                               "anthropic/claude-haiku-5.5": ("haiku", "family"), "amazon/ergo-1.0": (None, "unscored")})
        o = [r for r in b["models"] if r["tier"] == "opus"][0]
        self.assertEqual((o["out_per_m"], o["in_per_m"], o["context"], o["max_output"], o["id_ok"]), (22.0, 4.4, 1000000, 128000, True))
        self.assertIn("tools", o["params"])

    def test_tier_unit_cases(self):
        rows, anchors = classify_fixture()
        got = {r["id"]: (r["tier"], r["basis"]) for r in rows}
        self.assertEqual({c: a["value"] for c, a in anchors["intel"].items()}, {"fable": 65, "opus": 59, "sonnet": 55, "haiku": 37})
        self.assertEqual(anchors["intel"]["opus"]["id"], "anthropic/claude-opus-5.5")  # the alias's target, not the max
        self.assertEqual((anchors["eng"], anchors["da_code"]), ({}, {}))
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
        # re-based on the engineering index (eng 51 sits exactly between haiku 43 and sonnet 59)
        for price, want in ((14.0, ("sonnet", "engineering+price")), (0.6, ("haiku", "engineering+price")),
                            (None, ("haiku", "engineering"))):
            rows = eng_rows() + [accounts._acct_orm_row(raw_model("x/tie", None, price, eng=51))]
            accounts._acct_orm_classify(rows)
            self.assertEqual([(r["tier"], r["basis"]) for r in rows if r["id"] == "x/tie"], [want], price)

    def test_anchors_come_from_the_listing(self):
        base = {r["id"]: r for r in classify_fixture()[0]}
        self.assertEqual(base["openai/gpt-6.1-terra"]["tier"], "sonnet")
        rows, anchors = classify_fixture(orow("anthropic/claude-opus-9", 52, 20.0),       # opus alias now targets a 52
                                         alias="anthropic/claude-opus-9")
        self.assertEqual(anchors["intel"]["opus"]["value"], 52)
        self.assertEqual({r["id"]: r["tier"] for r in rows}["openai/gpt-6.1-terra"], "opus")

    def test_anchor_fallbacks(self):
        rows = [r for r in fixture_rows() if not r["id"].startswith("~")]           # no alias rows: max of the family
        anchors = accounts._acct_orm_classify(rows)
        self.assertEqual({c: a["value"] for c, a in anchors["intel"].items()}, {"fable": 65, "opus": 59, "sonnet": 55, "haiku": 37})
        one = [orow("anthropic/claude-opus-5.5", 59, 20.0), orow("openai/gpt-6.1-terra", 51, 10.0), orow("x/astra", None, 40.0)]
        self.assertEqual(len(accounts._acct_orm_classify(one)["intel"]), 1)
        self.assertEqual([(r["tier"], r["basis"]) for r in one[1:]], [(None, "no-anchors"), (None, "unscored")])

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
        self.assertEqual(req.get_header("User-agent"), "bob")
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

    def test_short_page_below_total_is_truncated(self):
        self.opener({"data": [raw_model("v/m%d" % i, None, 1.0) for i in range(300)], "total_count": 700})
        b = self.get()
        self.assertEqual((len(b["models"]), b["truncated"]), (300, True))
        self.assertEqual(accounts.openrouter_listed()[1:], (True, False))      # known, not complete: nothing is "removed"

    def test_sorted_server_side(self):
        self.opener({"data": raw_fixture() + [raw_model("a/zz", None, 9.0), raw_model("a/aa", None, 9.0),
                                              raw_model("x/nt", 40, 1.0, tools=False)], "total_count": 99})
        b, _, _ = self.produce()
        ids = [r["id"] for r in b["models"]]
        tiers = [r["tier"] or "unclassified" for r in b["models"]]
        order = [t["id"] for t in b["tiers"]]
        self.assertEqual(tiers, sorted(tiers, key=order.index))                    # grouped top-down, unscored last
        self.assertEqual(ids[-3:], ["a/aa", "a/zz", "x/nt"])                       # not tiered: by price, then id
        self.assertLess(ids.index("x/top"), ids.index("anthropic/claude-fable-5.2"))  # highest index first in a group
        self.assertEqual({c: a["value"] for c, a in b["anchors"]["intel"].items()}, {"fable": 65, "opus": 59, "sonnet": 55, "haiku": 37})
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
        two = {"intel": {"opus": {"id": "a", "value": 59, "out_per_m": 1}, "sonnet": {"id": "b", "value": 55, "out_per_m": 1}}}
        self.assertEqual(accounts._acct_orm_body("ok", anchors=two)["tiering"], "")
        split = {"eng": {"opus": {"id": "a", "value": 65, "out_per_m": 1}}, "intel": {"sonnet": {"id": "b", "value": 55, "out_per_m": 1}}}
        self.assertIn("no Claude scores", accounts._acct_orm_body("ok", anchors=split)["tiering"])   # one anchor per metric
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


class ScoreChainTests(_ListingBase):
    """D1''': engineering index first, then intelligence, then Design Arena code ELO; each metric against the SAME
    metric on the Claude anchors; a ~-latest alias takes its target's score."""

    def classify(self, *extra):
        rows = eng_rows() + [accounts._acct_orm_row(m) for m in extra]
        return rows, accounts._acct_orm_classify(rows)

    def test_engineering_first(self):
        rows, _ = self.classify(raw_model("openai/gpt-6.3-astra", 64, 40.0, eng=68))
        self.assertEqual(tier(rows, "openai/gpt-6.3-astra"), ("opus", "engineering"))      # intel first would say fable
        self.assertEqual([r["score"] for r in rows if r["id"] == "openai/gpt-6.3-astra"], [68])

    def test_intelligence_fallback(self):
        rows, _ = self.classify(raw_model("x/i", 51, 9.0))
        self.assertEqual(tier(rows, "x/i"), ("sonnet", "intelligence"))

    def test_design_arena_fallback(self):
        rows, _ = self.classify(raw_model("x/d1", None, 1.0, da=1352), raw_model("x/d2", None, 1.0, da=1450))
        self.assertEqual(tier(rows, "x/d1"), ("haiku", "design-arena"))
        self.assertEqual(tier(rows, "x/d2"), ("opus", "design-arena"))

    def test_alias_inherits_target_score(self):
        rows, _ = self.classify(raw_model("openai/gpt-terra", None, 9.0, eng=55),
                                raw_model("~openai/gpt-terra-latest", None, 9.0, alias="openai/gpt-terra"),
                                raw_model("~openai/gone-latest", None, 9.0, alias="openai/gone"))
        self.assertEqual(tier(rows, "~openai/gpt-terra-latest"), ("sonnet", "engineering+alias"))
        self.assertEqual(tier(rows, "~openai/gone-latest"), (None, "unscored"))

    def test_metric_needs_two_anchors_on_the_same_index(self):
        rows = eng_rows()
        for r in rows:
            r["eng"] = r["da_code"] = None                      # anchors carry only the intelligence index
        rows += [accounts._acct_orm_row(raw_model("x/both", 51, 9.0, eng=70)),
                 accounts._acct_orm_row(raw_model("x/engonly", None, 9.0, eng=70))]
        accounts._acct_orm_classify(rows)
        self.assertEqual(tier(rows, "x/both"), ("sonnet", "intelligence"))   # never eng 70 against intel anchors
        self.assertEqual(tier(rows, "x/engonly"), (None, "no-anchors"))

    def test_anchor_value_per_metric_falls_back_to_family(self):
        rows = eng_rows()
        for r in rows:
            if r["id"] == "anthropic/claude-opus-5.5":
                r["eng"] = None                                 # the alias target lacks eng ...
        rows.append(accounts._acct_orm_row(raw_model("anthropic/claude-opus-4.9", None, 20.0, eng=66)))
        anchors = accounts._acct_orm_classify(rows)
        self.assertEqual((anchors["eng"]["opus"]["id"], anchors["eng"]["opus"]["value"]), ("anthropic/claude-opus-4.9", 66))
        self.assertEqual(anchors["intel"]["opus"]["id"], "anthropic/claude-opus-5.5")   # ... per metric, not one row

    def test_row_keeps_eng_and_design_arena_code_elo(self):
        r = accounts._acct_orm_row(raw_model("a/b", 50, 1.0, eng=60, da=1400))
        self.assertEqual((r["eng"], r["intel"], r["da_code"], r["score"]), (60, 50, 1400, None))
        for bad in (float("nan"), "x", 150, True):
            self.assertIsNone(accounts._acct_orm_row(raw_model("a/b", None, 1.0, eng=bad))["eng"], bad)
        for da in ([{"arena": "agents", "category": "codecategories", "elo": 1400}],
                   [{"arena": "models", "category": "website", "elo": 1400}],
                   [{"arena": "models", "category": "codecategories", "elo": 0}],
                   [{"arena": "models", "category": "codecategories", "elo": 1e9}],
                   {"arena": "models"}, "x"):
            self.assertIsNone(accounts._acct_orm_row({"id": "a/b", "benchmarks": {"design_arena": da}})["da_code"], da)
        ok = [{"arena": "models", "category": "codecategories", "elo": "x"},
              {"arena": "models", "category": "codecategories", "elo": 1352}]
        self.assertEqual(accounts._acct_orm_row({"id": "a/b", "benchmarks": {"design_arena": ok}})["da_code"], 1352)

    def test_rule_text_names_every_index(self):
        anchors = accounts._acct_orm_classify(eng_rows())
        rules = accounts._acct_tier_rules(anchors)
        for lab, val in (("Engineering Index", "65"), ("Intelligence Index", "59"), ("Design Arena code ELO", "1440")):
            self.assertIn(lab, rules["opus"])
            self.assertIn("anthropic/claude-opus-5.5, %s" % val, rules["opus"])
        self.assertIn("alias takes its target's score", rules["opus"])
        self.assertIn("public listing", rules["opus"])
        self.assertNotRegex(" ".join(rules.values()), r"\$\d|completion|price")
        for lab in ("Engineering Index", "Intelligence Index", "Design Arena code ELO"):
            self.assertIn(lab, rules["unclassified"])
        body = accounts._acct_orm_body("ok", anchors=anchors)
        self.assertEqual([m["key"] for m in body["metrics"]], ["eng", "intel", "da_code"])
        self.assertEqual(body["tiering"], "")


KEY_LIKE = [raw_model("openai/gpt-6.1-terra", None, 10.0), raw_model("anthropic/claude-opus-5.5", None, 20.0)]


class PublicScoreTests(_ListingBase):
    """Join public scores: the key's /models/user decides WHICH models appear; the keyless public listing only scores
    them (and supplies the Claude anchors)."""

    def run_producer(self, key_models=KEY_LIKE, pub=None):
        o = self.opener({"data": key_models, "total_count": len(key_models)},
                        pub=pub or [public_body([pub_model("openai/gpt-6.1-terra", 55, 50, 1400, 10.0),
                                                 pub_model("x/public-only", 70, 60, 1450, 30.0)])])
        b, ok, _ = self.produce()
        return o, b, ok

    def test_public_request_shape(self):
        o, b, ok = self.run_producer()
        self.assertTrue(ok)
        self.assertEqual(len(o.pub_reqs), 1)
        req, timeout = o.pub_reqs[0]
        self.assertEqual(req.full_url, PUB0)
        self.assertIsNone(req.get_header("Authorization"))                       # the key is never sent
        self.assertEqual(req.get_header("User-agent"), "bob")
        self.assertEqual(set(k.lower() for k in req.headers), {"accept", "user-agent"})
        self.assertEqual(timeout, 20)
        self.assertEqual([r[0].full_url for r in o.reqs], [URL0])                  # one key page, then the public one

    def test_public_scores_join_key_rows_only(self):
        _o, b, _ok = self.run_producer()
        self.assertEqual(sorted(r["id"] for r in b["models"]), sorted(m["id"] for m in KEY_LIKE))
        got = {r["id"]: (r["tier"], r["basis"]) for r in b["models"]}
        self.assertEqual(got["openai/gpt-6.1-terra"], ("sonnet", "engineering"))
        self.assertNotIn("x/public-only", json.dumps(b["models"]))
        self.assertNotIn("PUBLIC-NAME", json.dumps(b))
        self.assertNotIn("PUBLIC-DESCRIPTION", json.dumps(b))
        self.assertEqual(b["scores"]["state"], "ok")
        self.assertIn("sent without your key", b["scores"]["label"])
        with accounts._ORM._lock:
            accounts._ORM.body, accounts._ORM.good = b, True
        self.assertNotIn("x/public-only", accounts.openrouter_tiers())
        self.assertNotIn("x/public-only", accounts.openrouter_listed()[0])
        self.assertEqual(accounts.openrouter_tiers()["openai/gpt-6.1-terra"], "sonnet")

    def test_fable_anchor_from_public_when_key_lacks_fable(self):
        _o, b, _ok = self.run_producer([raw_model("x/strong", None, 30.0)],
                                       pub=[public_body([pub_model("x/strong", 72, 60, None, 30.0)])])
        self.assertEqual({r["id"]: r["tier"] for r in b["models"]}, {"x/strong": "fable"})
        self.assertEqual(b["anchors"]["eng"]["fable"]["id"], "anthropic/claude-fable-5.2")

    def test_route_returns_only_the_keys_ids(self):              # review A1: anchors stay in the cache, not the route
        self.opener({"data": [raw_model("x/strong", None, 30.0)], "total_count": 1},
                    pub=[public_body([pub_model("x/strong", 72, 60, None, 30.0)])])
        b = self.get(True)
        self.assertEqual([r["id"] for r in b["models"]], ["x/strong"])
        self.assertNotIn("anchors", b)
        self.assertNotIn("anthropic/claude-fable-5.2", json.dumps({k: v for k, v in b.items() if k != "tiers"}))
        self.assertIn("anthropic/claude-fable-5.2", json.dumps(b["tiers"]))      # an anchor id only in rule text
        self.assertEqual(accounts.openrouter_anchors()["eng"]["fable"]["id"], "anthropic/claude-fable-5.2")

    def test_public_alias_is_not_returned_on_a_key_row(self):    # review A1 (secondary)
        self.opener({"data": [raw_model("~x/foo-latest", None, 3.0)], "total_count": 1},
                    pub=[public_body([pub_model("~x/foo-latest", alias="x/unlisted")])])
        b = self.get(True)
        self.assertEqual([(r["id"], r["alias_of"]) for r in b["models"]], [("~x/foo-latest", None)])
        self.assertNotIn("x/unlisted", json.dumps(b))
        self.assertNotIn("_alias_pub", json.dumps(b))

    def test_scores_label_age_at_read_time(self):                # review A2: the server ages the label per read
        self.opener({"data": KEY_LIKE, "total_count": len(KEY_LIKE)}, pub=[public_body()])
        self.get(True)
        with mock.patch.object(accounts.time, "time", return_value=accounts._ACCT_PUB["at"] + 7200):
            b = accounts.openrouter_models(False)
        self.assertIn("updated 2 h ago", b["scores"]["label"])

    def test_no_public_read_after_the_key_was_cleared(self):     # review A3: never while no key is saved
        o = self.opener({"data": KEY_LIKE, "total_count": len(KEY_LIKE)}, pub=[public_body()])
        with mock.patch.object(accounts, "_acct_or_key", side_effect=[KEY, "", "", ""]):
            self.produce()
        self.assertEqual(len(o.pub_reqs), 0)

    def test_public_cadence_ttl(self):
        o = self.opener({"data": KEY_LIKE, "total_count": 2}, pub=[public_body()])
        self.produce()
        self.now[0] += 1800
        self.produce()
        self.assertEqual(len(o.pub_reqs), 1)                                    # inside the hour: stored scores
        self.now[0] += 1801
        self.produce()
        self.assertEqual(len(o.pub_reqs), 2)

    def test_public_failure_keeps_last_good_scores_and_backs_off(self):
        e500 = lambda: urllib.error.HTTPError(accounts._ACCT_PUB_URL, 500, "x", {}, io.BytesIO(b"secret body"))
        terra = pub_model("openai/gpt-6.1-terra", 55, 50, None, 10.0)
        o = self.opener({"data": KEY_LIKE, "total_count": 2}, pub=[public_body([terra]), e500(), e500(), e500()])
        self.produce()
        self.now[0] += 3601
        b, ok, _ = self.produce()
        self.assertTrue(ok)
        self.assertEqual({r["id"]: r["tier"] for r in b["models"]}["openai/gpt-6.1-terra"], "sonnet")
        self.assertEqual(b["scores"]["state"], "error")
        self.assertIn("HTTP 500", b["scores"]["label"])
        self.assertIn("old", b["scores"]["label"])
        self.assertNotIn("secret body", json.dumps(b))
        n = len(o.pub_reqs)
        self.now[0] += 10
        self.produce()
        self.assertEqual(len(o.pub_reqs), n)                                     # 30 s hold
        self.now[0] += 21
        self.produce()
        self.assertEqual(len(o.pub_reqs), n + 1)
        self.now[0] += 31
        self.produce()
        self.assertEqual(len(o.pub_reqs), n + 1)                                 # second failure: 60 s hold
        self.now[0] += 30
        self.produce()
        self.assertEqual(len(o.pub_reqs), n + 2)
        self.assertEqual(accounts._ACCT_STATE["orm_n"], 0)                        # its own counter
        self.assertEqual(accounts._ACCT_PUB["n"], 3)

    def test_public_first_failure_no_scores_falls_back(self):
        e403 = urllib.error.HTTPError(accounts._ACCT_PUB_URL, 403, "Forbidden", {}, io.BytesIO(b"{}"))
        o = self.opener({"data": KEY_LIKE, "total_count": 2}, pub=[e403])
        b, ok, _ = self.produce()
        self.assertEqual((b["state"], ok), ("ok", True))                         # the key listing still succeeds
        self.assertIn("no Claude scores", b["tiering"])
        self.assertEqual({r["id"]: r["basis"] for r in b["models"]}["openai/gpt-6.1-terra"], "unscored")
        self.assertIn("couldn't be read (OpenRouter's public listing returned HTTP 403)", b["scores"]["label"])

    def test_public_size_page_caps_and_links_next(self):
        o = self.opener({"data": KEY_LIKE, "total_count": 2}, pub=[b"x" * (accounts._ACCT_PUB_MAX + 1)])
        b, _ok, _ = self.produce()
        self.assertEqual(b["scores"]["state"], "error")
        self.assertIn("too large", b["scores"]["error"])
        accounts._acct_pub_reset()
        page = {"data": [pub_model("v/m-%d" % i, 50) for i in range(1000)], "total_count": 5000,
                "links": {"next": "https://evil.example/x"}}
        o = self.opener({"data": KEY_LIKE, "total_count": 2}, pub=[page])
        self.produce()
        self.assertEqual([r[0].full_url for r in o.pub_reqs],
                         [PUB0, "https://openrouter.ai/api/v1/models?limit=1000&offset=1000"])  # 2-page cap, no links.next

    def test_no_key_no_public_request(self):
        with open(self.cfg, "w") as fh:
            json.dump({}, fh)
        o = self.opener({"data": KEY_LIKE, "total_count": 2}, pub=[public_body()])
        accounts.openrouter_models(True)
        self.produce()
        self.assertEqual((o.reqs, o.pub_reqs), ([], []))

    def test_public_row_keeps_only_allowed_fields(self):
        m = dict(pub_model("a/b", 60, 50, 1400, 3.0, alias="a/c"), context_length=5, top_provider={"x": 1})
        self.assertEqual(set(accounts._acct_pub_row(m)), {"id", "eng", "intel", "da_code", "alias_of", "out_per_m"})
        self.assertEqual(accounts._acct_pub_row(m)["out_per_m"], 3.0)
        self.assertIsNone(accounts._acct_pub_row(pub_model("a/unscored")))      # nothing to score with: not kept

    def test_listing_status(self):
        st = accounts.openrouter_listing_status()
        self.assertEqual((st["known"], st["state"]), (False, "loading"))
        _o, b, _ok = self.run_producer()
        with accounts._ORM._lock:
            accounts._ORM.body, accounts._ORM.good = dict(b, at=100, stale=True, error="boom"), True
        st = accounts.openrouter_listing_status()
        self.assertEqual((st["known"], st["stale"], st["error"], st["at"]), (True, True, "boom", 100))


if __name__ == "__main__":
    unittest.main()

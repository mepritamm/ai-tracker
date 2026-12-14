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
ROW_KEYS = {"id", "name", "tier", "basis", "free", "id_ok", "context", "max_output", "in_per_m", "out_per_m", "params", "modality"}


def fixture():
    with open(FIX) as fh:
        return json.load(fh)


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
        self.assertEqual([t["id"] for t in b["tiers"]], ["fable", "opus", "sonnet", "haiku"])

    def test_tier_rule_on_fixture(self):
        self.opener(fixture())
        b, _, _ = self.produce()
        got = {r["id"]: (r["tier"], r["basis"]) for r in b["models"]}
        self.assertEqual(got, {"anthropic/claude-opus-5.5": ("opus", "name"), "anthropic/claude-sonnet-5.5": ("sonnet", "name"),
                               "anthropic/claude-haiku-5.5": ("haiku", "name"), "amazon/ergo-1.0": ("haiku", "price")})
        o = [r for r in b["models"] if r["tier"] == "opus"][0]
        self.assertEqual((o["out_per_m"], o["in_per_m"], o["context"], o["max_output"], o["id_ok"]), (22.0, 4.4, 1000000, 128000, True))
        self.assertIn("tools", o["params"])

    def test_tier_unit_cases(self):
        t = accounts._acct_tier
        self.assertEqual(t("a/b", 40.0), ("fable", "price"))
        self.assertEqual(t("a/b", 39.99), ("opus", "price"))
        self.assertEqual(t("v/fable-x", 1.0), ("fable", "name"))
        self.assertEqual(t("x/claude-haiku-9", 30.0), ("haiku", "name"))
        self.assertEqual(t("minimax/minimax-m2", 1.0), ("haiku", "price"))      # "minimax" is not "mini"
        self.assertEqual(t("minimax/minimax-m2", 7.0), ("sonnet", "price"))
        self.assertEqual((t("a/b", 6.0), t("a/b", 20.0), t("a/b", 5.99)),
                         (("sonnet", "price"), ("opus", "price"), ("haiku", "price")))
        self.assertEqual(t("a/b:free", 0.0), ("haiku", "free"))
        self.assertEqual(t("a/b", 0.0), ("haiku", "free"))
        self.assertEqual(t("a/b", None), ("haiku", "unpriced"))
        self.assertEqual(t("openai/gpt-5-mini", 2.0), ("haiku", "name"))

    def test_free_model_row(self):
        r = accounts._acct_orm_row({"id": "v/m:free", "pricing": {"prompt": "0", "completion": "0"}})
        self.assertEqual((r["tier"], r["basis"], r["free"], r["name"]), ("haiku", "free", True, "v/m:free"))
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
        mk = lambda i, p: {"id": i, "pricing": {"prompt": "0", "completion": p}}
        self.opener({"data": [mk("a/x", "0.000001"), mk("a/opus-b", "0.00003"), mk("a/opus-a", "0.00003"),
                              mk("a/sonnet-1", "0.000015"), mk("a/zz", "0.000002"), mk("a/nop", "bad"), mk("a/hh", "0.000003")],
                      "total_count": 7})
        b, _, _ = self.produce()
        self.assertEqual([r["id"] for r in b["models"]],
                         ["a/opus-a", "a/opus-b", "a/sonnet-1", "a/hh", "a/zz", "a/x", "a/nop"])

    def test_free_suffix_wins_over_unpriced_and_rule_text_lists_hints(self):
        self.assertEqual(accounts._acct_tier("a/b:free", None), ("haiku", "free"))
        self.assertEqual(accounts._acct_tier("a/b", None), ("haiku", "unpriced"))
        rule = [t for t in accounts._acct_orm_body("loading")["tiers"] if t["id"] == "haiku"][0]["rule"]
        for tok in ("flash", "haiku", "mini", "lite", "nano", "small", "tiny"):
            self.assertIn(tok, rule)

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

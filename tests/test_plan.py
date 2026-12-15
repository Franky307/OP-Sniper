import json
import os
import unittest
from pathlib import Path

from opsniper import appdata, cardmarket, db, displays, engine, ingest, match, plan, prize, products
from opsniper.config import Settings, WatchItem
from opsniper.fmt import cardmarket_search_url

from fixtures import FakeClient
from test_cardmarket import FakeCardmarketWithSingles
from test_displays import NOW
from test_pipeline import day, prices_for

ROOT = Path(__file__).resolve().parent.parent


class MatchTests(unittest.TestCase):
    def test_choose_version_by_price(self):
        versions = [{"name": "Shanks (OP01-120)", "trend": 0.5}, {"name": "Shanks (OP01-120)", "trend": 25.0},
                    {"name": "Shanks (OP01-120)", "trend": 180.0}]
        version, confidence = match.choose_version(versions, 170.0)
        self.assertEqual((version["trend"], confidence), (180.0, "sicher"))
        self.assertEqual(match.choose_version(versions, 2000.0), (None, "unklar"))
        self.assertEqual(match.choose_version(versions[:1], None)[1], "sicher")

    def test_search_by_exact_code(self):
        url = cardmarket_search_url("Shanks (Championship 2026) [Top 8]", "OP01-120")
        self.assertTrue(url.endswith("searchString=OP01-120"))
        self.assertTrue(cardmarket_search_url("Event Pack").endswith("searchString=Event%20Pack"))

    def test_product_names_match_across_sites(self):
        self.assertGreaterEqual(match.similarity("Premium Card Collection - Best Selection Vol.3",
                                                 "Premium Card Collection -Best Selection Vol. 3-"), 0.99)
        self.assertLess(match.similarity("Premium Card Collection - Best Selection Vol.3",
                                         "Premium Card Collection - Best Selection Vol.4"), 0.8)
        self.assertIsNotNone(match.best_match("1st Anniversary Set (English Version)", [(1, "1st Anniversary Set")]))


class PlanTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.settings = Settings()
        self.watch = [WatchItem(name="Luffy P-001", product_id=450300, target_eur=120.0, tier1=True),
                      WatchItem(name="Luffy Manga", product_id=600001)]
        client = FakeClient()
        for n in range(21):
            client.set_day(f"s{n}", prices_for(n))
            ingest.sync(self.conn, client, self.settings, self.watch, day(n))
        self.analysis = engine.analyse(self.conn, self.settings, self.watch, day(20), usd_to_eur=0.9)
        self.prize_settings = prize.load_prize_settings(ROOT / "config.toml")
        self.cards, _ = prize.radar(self.conn, prize.load_catalog(ROOT / "prize_cards.toml"), self.prize_settings,
                                    day(20), spike_7d=self.settings.spike_7d, min_history_days=14)
        cm = displays.connect(":memory:")
        self.addCleanup(cm.close)
        cardmarket.sync(cm, FakeCardmarketWithSingles(), now=NOW)
        self.by_number = cardmarket.singles_by_number(cm)

    def plans(self):
        settings = plan.load_plan_settings(ROOT / "config.toml")
        chase = plan.chase_cards(self.conn, day(20), 0.9, self.by_number, settings, 14, self.settings.spike_7d)
        return plan.card_plans(self.conn, self.cards, self.analysis.watch, self.by_number, 0.9,
                               self.settings.spike_7d, settings, chase, today=day(20))

    def test_must_and_nice_with_targets_and_exact_names(self):
        plans = self.plans()
        must = {p["tcg_name"]: p for p in plans["must"]}
        shanks = must["Shanks (Championship 2026) [Top 8]"]
        self.assertEqual(shanks["title"], "Shanks (P-100)")  # exact Cardmarket name
        self.assertEqual(shanks["cardmarket"]["versions"], 2)
        # Cardmarket mixes all languages in one product: its prices are only information (the expensive version,
        # not the 1,50 € one); every calculation uses the English TCGplayer price (140 USD * 0.9)
        self.assertEqual(shanks["cardmarket"]["low_all_languages"], 110.0)
        self.assertIsNone(shanks["cardmarket"]["low_eur"])
        self.assertEqual((shanks["price_now_eur"], shanks["price_source"]), (126.0, "TCGplayer"))
        ref = shanks["reference_eur"]
        self.assertTrue(ref * 0.9 - 0.01 <= shanks["target_eur"] <= ref * 0.95 + 0.01, shanks["target_eur"])
        self.assertIn(shanks["analysis"]["action"], ("buy", "offer", "watch"))
        self.assertIn(shanks["analysis"]["potential_label"], ("hoch", "mittel", "niedrig"))
        self.assertEqual(len(shanks["analysis"]["chart"]), 13)
        self.assertTrue(shanks["links"]["Cardmarket"].endswith("searchString=P-100"))
        luffy = must["Monkey.D.Luffy (Super Pre-Release) [Participant]"]
        self.assertEqual(luffy["target_eur"], 120.0)
        self.assertTrue(any(p["tcg_name"] == "Monkey.D.Luffy (Manga)" for p in plans["nice"]))
        scores = [p["score"] for p in plans["must"]]
        self.assertEqual(scores, sorted(scores, reverse=True))  # ordered by priority
        for tier in plans.values():
            for p in tier:
                self.assertTrue(p["strategy"])
        json.dumps(plans)

    def test_current_prize_cards_are_must_have(self):
        plans = self.plans()
        current = {p["tcg_name"] for p in plans["must"] + plans["nice"] if p["kind"] == "prize" and p["current"]}
        self.assertIn("Shanks (Championship 2026) [Top 8]", current)
        must_names = {p["tcg_name"] for p in plans["must"]}
        self.assertTrue(current <= must_names)
        for p in plans["nice"]:
            if p["kind"] == "prize":
                self.assertFalse(p["current"])

    def test_promo_sets_and_releases(self):
        promos = [{"id_product": 1, "name": "Premium Card Collection - Best Selection Vol.3", "date_added": "2025-04-01",
                   "low": 24.0, "trend": 30.0},
                  {"id_product": 2, "name": "Treasure Boosters Set", "date_added": "2024-08-30", "low": 95.0, "trend": 95.0}]
        result = plan.promo_plans(self.conn, promos, [], 0.9, {"Premium Card Collection": 25.0}, day(20))
        self.assertEqual(result[0]["name"], "Premium Card Collection - Best Selection Vol.3")
        self.assertEqual(result[0]["status"], "buy")
        self.assertEqual(result[1]["status"], "watch")
        self.assertIn("searchString=Premium%20Card%20Collection", result[0]["links"]["Cardmarket"])

        calendar = plan.load_calendar(ROOT / "calendar.toml")
        auto = [{"name": "Extra Booster East Blue Booster Box", "release": "2027-01-29", "image": "https://img/eb06.jpg",
                 "presale": True, "first_seen": "2026-12-10", "tcg_market_eur": 110.0, "tcg_low_eur": 99.0,
                 "cm_low_eur": None, "cm_trend_eur": None, "cm_name": None, "source": "TCGplayer", "tcg_url": None},
                {"name": "Brand New Gift Collection 2027", "release": None, "image": None, "presale": False,
                 "first_seen": "2026-12-12", "tcg_market_eur": None, "tcg_low_eur": None, "cm_low_eur": None,
                 "cm_trend_eur": None, "cm_name": None, "source": "Cardmarket", "tcg_url": None}]
        payload = appdata.releases_payload(auto, calendar, "2026-12-13")
        releases = payload["releases"]
        eb06 = next(r for r in releases if "EAST BLUE" in r["name"])
        self.assertEqual(eb06["image"], "https://img/eb06.jpg")  # picture from TCGplayer merged into the calendar
        self.assertEqual(eb06["status"], "preorder")  # TCGplayer presale with a price
        self.assertEqual(eb06["lowest_eur"], 99.0)
        self.assertIn("eBay günstigste", eb06["links"])
        new = next(r for r in releases if r["name"] == "Brand New Gift Collection 2027")
        self.assertEqual(new["status"], "announced")
        self.assertEqual(releases, sorted(releases, key=lambda r: (-r["score"], r.get("release") or "9999")))
        self.assertTrue(payload["feed"])
        json.dumps(payload)
        past = appdata.releases_payload([], calendar, "2027-12-31")["releases"]
        self.assertNotIn("Extra Booster -EAST BLUE- [EB-06]", [e["name"] for e in past])

    def test_shops_sorted_by_price(self):
        cal = [{"name": "Test Premium Set", "kind": "Premium", "release": "2027-05-01", "preorder_start": "2026-12-01",
                "shops": [{"name": "B", "price_eur": 129.0, "url": "https://b"}, {"name": "A", "price_eur": 109.0, "url": "https://a"}]}]
        r = appdata.releases_payload([], cal, "2026-12-13")["releases"][0]
        self.assertEqual([s["name"] for s in r["shops"]], ["A", "B"])
        self.assertEqual((r["status"], r["lowest_eur"]), ("preorder", 109.0))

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
        return plan.card_plans(self.conn, self.cards, self.analysis.watch, self.by_number, 0.9,
                               self.prize_settings, self.settings.spike_7d)

    def test_must_and_nice_with_targets_and_exact_names(self):
        plans = self.plans()
        must = {p["tcg_name"]: p for p in plans["must"]}
        shanks = must["Shanks (Championship 2026) [Top 8]"]
        self.assertEqual(shanks["title"], "Shanks (P-100)")  # exact Cardmarket name
        self.assertEqual(shanks["cardmarket"]["versions"], 2)
        self.assertEqual(shanks["price_now_eur"], 110.0)  # the expensive version, not the 1,50 € one
        self.assertAlmostEqual(shanks["target_eur"], 135.0 * (1 - self.prize_settings.discount_4), places=2)
        self.assertEqual(shanks["status"], "buy")
        self.assertTrue(shanks["links"]["Cardmarket"].endswith("searchString=P-100"))
        luffy = must["Monkey.D.Luffy (Super Pre-Release) [Participant]"]
        self.assertEqual(luffy["target_eur"], 120.0)
        self.assertIn("Luffy Manga", [w.name for w in self.watch])
        self.assertTrue(any(p["tcg_name"] == "Monkey.D.Luffy (Manga)" for p in plans["nice"]))
        for tier in plans.values():
            for p in tier:
                self.assertTrue(p["strategy"])
        json.dumps(plans)

    def test_products_and_calendar(self):
        promos = [{"id_product": 1, "name": "Premium Card Collection - Best Selection Vol.3", "date_added": "2025-04-01",
                   "low": 24.0, "trend": 30.0},
                  {"id_product": 2, "name": "Treasure Boosters Set", "date_added": "2024-08-30", "low": 90.0, "trend": 95.0}]
        calendar = plan.load_calendar(ROOT / "calendar.toml")
        info = plan.product_plans(self.conn, promos, [], 0.9, {"Premium Card Collection": 25.0}, day(20), calendar)
        first = info["promos"][0]
        self.assertEqual(first["name"], "Premium Card Collection - Best Selection Vol.3")
        self.assertEqual(first["status"], "buy")  # 24 € is close to 22,50 € retail price
        self.assertIn("searchString=Premium%20Card%20Collection", first["links"]["Cardmarket"])
        self.assertTrue(all(e["name"] for e in info["calendar"]))
        names = [e["name"] for e in info["calendar"]]
        self.assertIn("4th Anniversary Set (Englisch)", names)
        json.dumps(info)
        past = plan.product_plans(self.conn, [], [], 0.9, {}, "2027-12-31", calendar)["calendar"]
        self.assertNotIn("Extra Booster -EAST BLUE- [EB-06]", [e["name"] for e in past])

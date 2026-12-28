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


class EnglishPriceTests(unittest.TestCase):
    """The cheapest Cardmarket offer of all languages is a lower bound for the English price."""

    def test_floor_only_for_sure_matches_and_only_upwards(self):
        by_number = {"OP15-092": [{"id_product": 11, "name": "Luffy (OP15-092)", "low": 790.0, "trend": 850.0},
                                  {"id_product": 12, "name": "Luffy (OP15-092)", "low": 2.0, "trend": 3.0}]}
        cm = match.cardmarket_card("OP15-092", 700.0, by_number)
        self.assertEqual((cm["confidence"], cm["floor_eur"], cm["id_product"]), ("sicher", 790.0, 11))
        self.assertEqual(match.english_now(700.0, cm), (790.0, match.FLOOR_SOURCE))  # 700 EUR does not exist here
        self.assertEqual(match.english_now(810.0, cm), (810.0, "TCGplayer"))  # cheaper offers are other languages
        self.assertEqual(match.english_now(None, None), (None, "TCGplayer"))
        unsure = match.cardmarket_card("OP15-092", 400.0, by_number)  # nearest version is twice the price
        self.assertEqual((unsure["confidence"], unsure["floor_eur"]), ("wahrscheinlich", None))
        self.assertEqual(match.english_now(400.0, unsure), (400.0, "TCGplayer"))

    def test_no_alert_for_a_price_that_does_not_exist_in_europe(self):
        from types import SimpleNamespace
        from opsniper import cli
        plans = {1: {"price_source": match.FLOOR_SOURCE, "price_now_eur": 790.0, "target_eur": 619.0},
                 2: {"price_source": match.FLOOR_SOURCE, "price_now_eur": 39.98, "target_eur": 40.12},
                 3: {"price_source": "TCGplayer", "price_now_eur": 90.0, "target_eur": 80.0}}
        analysis = SimpleNamespace(extra={"plans": plans})
        self.assertEqual([cli._dearer_in_europe(analysis, i) for i in (1, 2, 3, 4)], [True, False, False, False])


class OtherDisplayTests(unittest.TestCase):
    GROUPS = [{"name": "OP02: Paramount War Release Event Cards", "abbreviation": "OP02 PRE"},
              {"name": "OP02: Paramount War", "abbreviation": "OP02"},
              {"name": "OP07: 500 Years in the Future", "abbreviation": "OP07"},
              {"name": "EB03: Extra Booster One Piece Heroines Edition", "abbreviation": "EB03"},
              {"name": "EB05: Extra Booster One Piece Heroines Edition Vol. 2", "abbreviation": "EB05"},
              {"name": "PRB02: Premium Booster -The Best- Vol. 2", "abbreviation": "PRB02"},
              {"name": "OP15-EB04: Adventure on Kami's Island", "abbreviation": "OP15-EB04"}]

    def test_cardmarket_box_finds_its_set(self):
        def abbr(name):
            g = plan._set_group(self.GROUPS, name)
            return g["abbreviation"] if g else None
        self.assertEqual(abbr("Paramount War Booster Box"), "OP02")  # never the release event group
        self.assertEqual(abbr("500 Years into the Future Booster Box"), "OP07")
        self.assertEqual(abbr("Heroines Edition Booster Box"), "EB03")
        self.assertEqual(abbr("Heroines Edition Vol.2 Booster Box"), "EB05")
        self.assertEqual(abbr("The Best Vol.2 Booster Box"), "PRB02")
        self.assertEqual(abbr("Adventure on Kami\u2019s Island Booster Box"), "OP15-EB04")
        self.assertIsNone(abbr("Special Card Set Vol.1 Booster Display"))

    def test_other_boxes_become_nice_to_have_displays(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO groups (group_id, name, abbreviation, published_on) "
                     "VALUES (17698, 'OP02: Paramount War', 'OP02', '2023-03-10T00:00:00')")
        boxes = [{"name": "Paramount War Booster Box", "low": 280.0, "trend": 350.0},
                 {"name": "Special Card Set Vol.1 Booster Display", "low": 2499.0, "trend": None},
                 {"name": "OP19 Booster Box", "low": 159.0, "trend": 178.0}]
        out = plan.other_display_plans(conn, boxes, 0.9, "2026-12-15", must_codes={"OP19"})
        by_name = {d["name"]: d for d in out}
        self.assertEqual(sorted(by_name), ["OP-02 Paramount War", "Special Card Set Vol.1"])
        war = by_name["OP-02 Paramount War"]
        self.assertEqual((war["tier"], war["code"], war["cm_name"]), ("nice", "OP02", "Paramount War Booster Box"))
        self.assertEqual(war["target_eur"], 297.5)  # Cardmarket trend minus 15 %
        self.assertIsNone(by_name["Special Card Set Vol.1"]["target_eur"])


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

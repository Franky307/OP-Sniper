"""Must-have / nice-to-have rules, buying time, display plans, the app's own choices and the search index."""
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from opsniper import appdata, cardindex, db, displays, plan, prize, wishlist
from opsniper.config import WatchItem

import test_plan
from test_pipeline import day

ROOT = test_plan.ROOT


def _db_with_sets():
    """Three sets with booster boxes and a chase card history of 30 days."""
    conn = db.connect(":memory:")
    groups = [(1, "OP05: Awakening of the New Era", "OP05", "2023-12-08T00:00:00"),
              (2, "OP11: A Fist of Divine Speed", "OP11", "2025-06-06T00:00:00"),
              (3, "OP19: Come In, World Release Event Cards", "OP19 RE", "2027-02-27T00:00:00"),
              (4, "OP19: Come In, World", "OP19", "2027-03-05T00:00:00")]
    conn.executemany("INSERT INTO groups (group_id, name, abbreviation, published_on) VALUES (?, ?, ?, ?)", groups)
    products = [(10, 1, "Awakening of the New Era - Booster Box", None, None),
                (11, 1, "Awakening of the New Era - Booster Box Case", None, None),
                (20, 2, "Double Pack Set Volume 7 Display", None, None),
                (21, 2, "A Fist of Divine Speed Booster Box", None, None),
                (40, 4, "Come In, World Booster Box", None, None),
                (100, 1, "Monkey.D.Luffy (Manga)", "OP05-119", "SEC"),
                (101, 1, "Shanks (Alternate Art)", "OP05-120", "SR"),
                (102, 2, "Nami (SP)", "OP11-050", "SR"),
                (103, 2, "Plain Common", "OP11-001", "C")]
    conn.executemany("INSERT INTO products (product_id, group_id, name, number, rarity, url, image_url) "
                     "VALUES (?, ?, ?, ?, ?, 'https://tcg/' || ?, 'https://img/' || ?)",
                     [(pid, gid, name, number, rarity, pid, pid) for pid, gid, name, number, rarity in products])
    start = date(2026, 11, 13)
    for n in range(31):
        d = (start + timedelta(days=n)).isoformat()
        rows = [(10, 800.0), (21, 400.0), (100, 1000.0), (101, 300.0 if n < 30 else 240.0), (102, 60.0), (103, 6.0)]
        conn.executemany("INSERT INTO prices (product_id, sub_type, day, market, low, mid) VALUES (?, 'Normal', ?, ?, ?, ?)",
                         [(pid, d, m, m, m) for pid, m in rows])
    conn.commit()
    return conn, (start + timedelta(days=30)).isoformat()


class TimingTests(unittest.TestCase):
    def test_prize_card_waits_for_the_end_of_the_distribution(self):
        settings = prize.PrizeSettings()
        early = plan.prize_timing("watch", "Ausgabe läuft", "2026-12-01", "Top 16", False, "2026-12-13", settings)
        self.assertEqual(early["date"], "2027-01-26")  # 8 weeks after the first listing
        self.assertEqual(early["when"], "Ab 26.01.2027")
        peak = plan.prize_timing("watch", "Angebotsspitze", "2026-10-01", "Top 16", False, "2026-12-13", settings)
        self.assertEqual(peak["when"], "Jetzt bis 21.01.2027")
        late = plan.prize_timing("watch", "Etabliert", "2025-01-01", "Store-Sieger", True, "2026-12-13", settings)
        self.assertEqual(late["when"], "Unter Ziel")
        self.assertIn("erneut aus", late["why"])
        self.assertEqual(plan.prize_timing("buy", "Etabliert", None, "Top 64", False, "2026-12-13", settings)["when"], "Jetzt")
        self.assertEqual(plan.prize_timing("wait", "Etabliert", None, "Top 64", False, "2026-12-13", settings)["when"], "Warten")
        self.assertEqual(plan.prize_timing("watch", "Etabliert", None, "Champion", False, "2026-12-13", settings)["when"],
                         "Unter Ziel")

    def test_chase_cards_of_new_sets_not_at_release(self):
        self.assertEqual(plan.set_timing("watch", "2026-12-05", "2026-12-13")["when"], "Ab 26.12.2026")
        self.assertEqual(plan.set_timing("watch", "2026-11-01", "2026-12-13")["when"], "Jetzt bis 27.12.2026")
        self.assertEqual(plan.set_timing("watch", "2025-01-01", "2026-12-13")["when"], "Unter Ziel")
        self.assertEqual(plan.set_timing("skip", None, "2026-12-13")["when"], "Nicht kaufen")

    def test_display_timing(self):
        self.assertEqual(plan.display_timing("2027-03-05", "2026-12-13")["when"], "Vorbestellen zum UVP")
        self.assertEqual(plan.display_timing("2026-12-05", "2026-12-13")["when"], "Ab 26.12.2026")
        self.assertEqual(plan.display_timing("2026-11-20", "2026-12-13")["when"], "Jetzt bis 15.01.2027")
        self.assertEqual(plan.display_timing("2023-12-08", "2026-12-13")["when"], "Unter Ziel")
        self.assertEqual(plan.display_timing(None, "2026-12-13", 300.0, watch_only=True)["when"], "Sofort")

    def test_release_timing(self):
        self.assertEqual(plan.release_timing({"status": "preorder"}, "2026-12-13")["when"], "Jetzt vorbestellen")
        item = {"status": "announced", "preorder_start": "2027-01-10", "release": "2027-03-05"}
        self.assertEqual(plan.release_timing(item, "2026-12-13")["when"], "Vorbestellen ab 10.01.2027")
        self.assertEqual(plan.release_timing({"status": "announced", "release": "2027-03-05"}, "2026-12-13")["when"],
                         "Vorbestellstart offen")


class PrizeDetectTests(unittest.TestCase):
    def test_finalist_and_participation(self):
        self.assertEqual(prize.detect("Dracule Mihawk (Regionals Finalist Card Set 26-27)").placement, "Finalist")
        self.assertIsNone(prize.detect("Nico Robin (Store Championship 2023 Participation Pack Vol.1)"))
        self.assertEqual(prize.detect("Girl (OP14 Release Event Winner)").placement, "Store-Sieger")


class ScoreTests(unittest.TestCase):
    def test_valuable_cards_rank_higher_with_the_same_discount(self):
        cheap = plan._score("prize", "must", "buy", 2, 0.2, price=9.0)
        dear = plan._score("prize", "must", "buy", 2, 0.2, price=300.0)
        self.assertGreater(dear, cheap)
        self.assertLessEqual(plan._score("prize", "must", "buy", 5, 0.9, price=10000.0), 94)
        near = plan._score("prize", "must", "watch", 2, 0.0, closeness=0.9)
        far = plan._score("prize", "must", "watch", 2, 0.0, closeness=0.1)
        self.assertGreater(near, far)
        self.assertLess(near, cheap)


class ListsWithFixtureTests(unittest.TestCase):
    """Uses the 21-day fixture of the plan tests (Shanks Top 8 prize card, Luffy manga, watchlist)."""

    setUp = test_plan.PlanTests.setUp

    def _plans(self, overrides=None, cards=None):
        settings = plan.load_plan_settings(ROOT / "config.toml")
        chase = plan.chase_cards(self.conn, day(20), 0.9, self.by_number, settings, 14, self.settings.spike_7d)
        return plan.card_plans(self.conn, cards if cards is not None else self.cards, self.analysis.watch,
                               self.by_number, 0.9, self.settings.spike_7d, settings, chase, today=day(20),
                               overrides=overrides, prize_settings=self.prize_settings)

    def test_every_card_has_timing_and_low90(self):
        plans = self._plans()
        for pl in plans["must"] + plans["nice"]:
            self.assertTrue(pl["timing"]["when"] and pl["timing"]["why"])
            self.assertIn("product_id", pl)
        shanks = next(p for p in plans["must"] if p["tcg_name"] == "Shanks (Championship 2026) [Top 8]")
        # lowest price of 90 days on the Cardmarket level: trend 135 EUR times TCGplayer low / median
        self.assertLess(shanks["low90_eur"], shanks["reference_eur"])
        self.assertEqual(shanks["reachable"], shanks["low90_eur"] <= shanks["target_eur"])

    def test_choice_from_the_app_moves_a_prize_card(self):
        shanks_id = 500001
        plans = self._plans(overrides={shanks_id: "nice"})
        self.assertIn(shanks_id, [p["product_id"] for p in plans["nice"]])
        self.assertNotIn(shanks_id, [p["product_id"] for p in plans["must"]])

    def test_current_finalist_must_have_old_cards_nice(self):
        card = self.cards[0]
        finalist = type(card)(**{**card.__dict__, "entry": prize.PrizeEntry(name="x", event="Regionals 26-27",
                                                                             placement="Finalist"),
                                 "product_name": "Nami (Regionals Finalist Card Set 26-27)"})
        self.assertIn(card.product_id, [p["product_id"] for p in self._plans(cards=[finalist])["must"]])
        old = type(card)(**{**card.__dict__, "product_name": "Nami (Championship 2023) [Top 8]"})
        plans = self._plans(cards=[old])
        self.assertIn(card.product_id, [p["product_id"] for p in plans["nice"]])
        plans = self._plans(cards=[old], overrides={card.product_id: "must"})
        self.assertIn(card.product_id, [p["product_id"] for p in plans["must"]])


class ArtAndDisplayTests(unittest.TestCase):
    def setUp(self):
        self.conn, self.today = _db_with_sets()
        self.addCleanup(self.conn.close)
        self.settings = plan.PlanSettings()

    def test_art_cards_manga_first_and_chase_dips_are_must_have(self):
        rows = plan._chase_rows(self.conn, self.today, 1.0, {}, self.settings, 14)
        chase = plan.chase_cards(self.conn, self.today, 1.0, {}, self.settings, 14, rows=rows)
        art = plan.art_cards(self.conn, self.today, 1.0, {}, self.settings, 14, rows=rows)
        self.assertEqual([c["product_id"] for c in chase], [101])  # Shanks fell 20 % under its median
        self.assertEqual([a["product_id"] for a in art][:2], [100, 102])  # manga before SP
        plans = plan.card_plans(self.conn, [], [], {}, 1.0, 0.3, self.settings, chase, today=self.today, art=art)
        self.assertEqual(plans["must"], [])  # chase cards below market price are nice-to-have by default
        self.assertEqual({p["product_id"] for p in plans["nice"]}, {100, 101, 102})
        self.settings.chase_tier = "must"
        chase = plan.chase_cards(self.conn, self.today, 1.0, {}, self.settings, 14, rows=rows)
        plans = plan.card_plans(self.conn, [], [], {}, 1.0, 0.3, self.settings, chase, today=self.today, art=art)
        self.assertEqual([p["product_id"] for p in plans["must"]], [101])
        luffy = next(p for p in plans["nice"] if p["product_id"] == 100)
        self.assertEqual(luffy["set_release"], "2023-12-08")
        # steady at 1000: buy price 950 (support capped 5 % under market), 1000 is within 10 % -> make an offer
        self.assertEqual((luffy["target_eur"], luffy["analysis"]["action"]), (950.0, "offer"))
        self.assertEqual(luffy["timing"]["when"], "Preisvorschlag")

    def test_display_plans_find_set_box_release_and_timing(self):
        searches = [displays.DisplaySearch(name="OP-05 Awakening of the New Era", query="x"),
                    displays.DisplaySearch(name="OP-11 A Fist of Divine Speed", query="x"),
                    displays.DisplaySearch(name="OP-19 Come In, World", query="x"),
                    displays.DisplaySearch(name="4th Anniversary Set (Englisch)", query="x", max_price_eur=300.0,
                                           alert_existing=True)]
        out = {d["name"]: d for d in plan.display_plans(self.conn, searches, 1.0, self.today)}
        op05 = out["OP-05 Awakening of the New Era"]
        self.assertEqual((op05["code"], op05["release"], op05["tcg_name"]),
                         ("OP05", "2023-12-08", "Awakening of the New Era - Booster Box"))
        self.assertEqual(op05["tcg_market_eur"], 800.0)
        self.assertEqual(out["OP-11 A Fist of Divine Speed"]["tcg_name"], "A Fist of Divine Speed Booster Box")
        op19 = out["OP-19 Come In, World"]
        self.assertEqual(op19["release"], "2027-03-05")  # the set, not the release event cards
        self.assertEqual(op19["timing"]["when"], "Vorbestellen zum UVP")
        self.assertEqual(out["4th Anniversary Set (Englisch)"]["timing"]["when"], "Sofort")

    def test_card_index(self):
        index = cardindex.build(self.conn, self.today, 0.5, {})
        self.assertEqual(index["fields"][0], "id")
        rows = {r[0]: dict(zip(index["fields"], r)) for r in index["cards"]}
        self.assertEqual(set(rows), {100, 101, 102, 103})  # singles only, no boxes
        shanks = rows[101]
        self.assertEqual(shanks["now_eur"], 120.0)  # 240 USD * 0.5
        self.assertEqual(shanks["ref_eur"], 150.0)  # 30-day median 300 USD * 0.5
        self.assertEqual(shanks["low90_eur"], 120.0)
        self.assertEqual((shanks["code"], shanks["set"], shanks["release"]), ("OP05-120", "OP05", "2023-12-08"))
        json.dumps(index)


class ReleaseFreshnessTests(unittest.TestCase):
    def test_products_seen_since_the_start_of_the_history_are_not_new(self):
        conn, today = _db_with_sets()
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO products (product_id, group_id, name) VALUES (50, 1, 'Premium Card Collection Old')")
        conn.execute("INSERT INTO prices (product_id, sub_type, day, market) VALUES (50, 'Normal', '2026-11-13', 30.0)")
        conn.execute("INSERT INTO products (product_id, group_id, name) VALUES (51, 1, 'Premium Card Collection New')")
        conn.execute("INSERT INTO prices (product_id, sub_type, day, market) VALUES (51, 'Normal', '2026-12-10', 30.0)")
        names = [r["name"] for r in plan.auto_releases(conn, [], 1.0, today, plan.PlanSettings())]
        self.assertIn("Premium Card Collection New", names)
        self.assertNotIn("Premium Card Collection Old", names)


class ReleaseStatusTests(unittest.TestCase):
    def test_cardmarket_only_listing_is_not_a_preorder(self):
        listed = plan.merge_releases([{"name": "Mini Case Set - Luffy", "release": None, "source": "Cardmarket",
                                       "cm_low_eur": 2.5, "first_seen": "2026-12-10"}], [], "2026-12-13")[0]
        self.assertEqual((listed["status"], listed["timing"]["when"]), ("listed", "Preis abwarten"))
        self.assertLess(listed["score"], 70)
        calendar = [{"name": "Premium Card Collection X", "kind": "Premium", "release": "2027-02-01",
                     "shops": [{"name": "Shop", "price_eur": 35.0, "url": "https://shop.example/x"}]}]
        preorder = plan.merge_releases([], calendar, "2026-12-13")[0]
        self.assertEqual((preorder["status"], preorder["score"]), ("preorder", 88))
        self.assertEqual(preorder["timing"]["when"], "Jetzt vorbestellen")


class PromoTests(unittest.TestCase):
    def test_promo_target_and_excluded_accessories(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        promos = [{"name": "Premium Card Collection - Best Selection Vol.5", "low": 32.0, "trend": 40.0,
                   "date_added": "2025-01-01"},
                  {"name": "Sound Loader Volume 3 Luffy Edition", "low": 20.0, "trend": 25.0, "date_added": "2025-01-01"}]
        out = plan.promo_plans(conn, promos, [], 0.9, {}, "2026-12-13", exclude=["sound loader"])
        self.assertEqual([p["name"] for p in out], ["Premium Card Collection - Best Selection Vol.5"])
        self.assertEqual(out[0]["target_eur"], 36.0)  # 90 % of the market price
        self.assertEqual((out[0]["status"], out[0]["timing"]["when"]), ("buy", "Jetzt"))

    def test_far_below_the_usual_price_is_checked_first(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)

        def action(low, msrp=None):
            promos = [{"name": "Premium Card Collection - Best Selection Vol.5", "low": low, "trend": 40.0, "date_added": "2025-01-01"}]
            out = plan.promo_plans(conn, promos, [], 1.0, {"Best Selection": msrp} if msrp else {}, "2026-12-13")[0]
            return out["analysis"]["action"]
        self.assertEqual(action(31.0), "buy")
        self.assertEqual(action(28.0), "check")  # 70 % of the usual price: something is probably missing
        self.assertEqual(action(28.0, msrp=30.0), "buy")  # a shop that sells at retail price
        self.assertEqual(action(12.0, msrp=30.0), "check")


class WishlistTests(unittest.TestCase):
    def test_load_merge_and_broken_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wishlist.json"
            self.assertEqual(wishlist.load(path), {})
            path.write_text("{kaputt", encoding="utf-8")
            self.assertEqual(wishlist.load(path), {})
            path.write_text(json.dumps({"version": 1, "cards": {
                "100": {"list": "must", "name": "Luffy", "number": "OP05-119"},
                "200": {"list": "nice", "name": "Nami"},
                "300": {"list": "maybe"}, "abc": {"list": "must"}}}), encoding="utf-8")
            entries = wishlist.load(path)
        self.assertEqual(set(entries), {100, 200})
        self.assertEqual(wishlist.overrides(entries), {100: "must", 200: "nice"})
        existing = [WatchItem(name="Nami aus watchlist.toml", product_id=200, tier1=True, target_eur=50.0)]
        merged = wishlist.merge_watchlist(existing, entries)
        self.assertEqual(len(merged), 2)
        nami = next(w for w in merged if w.product_id == 200)
        self.assertEqual((nami.tier1, nami.target_eur, nami.source), (False, 50.0, ""))  # keeps its settings
        luffy = next(w for w in merged if w.product_id == 100)
        self.assertEqual((luffy.tier1, luffy.source), (True, "app"))

    def test_repo_wishlist_file_is_valid(self):
        data = json.loads((ROOT / "wishlist.json").read_text(encoding="utf-8"))
        self.assertIn("cards", data)


class DisplayPayloadTargetTests(unittest.TestCase):
    def test_payload_has_target_and_shipping(self):
        conn = displays.connect(":memory:")
        self.addCleanup(conn.close)
        settings, _ = displays.load(ROOT / "displays.toml")
        search = displays.DisplaySearch(name="4th", query="x", max_price_eur=300.0)
        payload = appdata.displays_payload(conn, settings, [], {}, searches=[search])
        self.assertEqual(payload["displays"][0]["target_eur"], 300.0)
        self.assertEqual(payload["cm_shipping_eur"], settings.cardmarket_shipping_eur)


if __name__ == "__main__":
    unittest.main()

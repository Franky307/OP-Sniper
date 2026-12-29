import json
import os
import unittest
from datetime import timedelta
from pathlib import Path

from opsniper import appdata, cardmarket, db, displays, engine, ingest, outcomes, plan, prize, products
from opsniper.config import Purchase, Settings, WatchItem

from fixtures import FakeClient
from test_cardmarket import FakeCardmarket
from test_displays import MARKET, NOW, FakeEbay, item
from test_pipeline import day, prices_for

ROOT = Path(__file__).resolve().parent.parent


def build_daily(conn, settings, watchlist, purchases):
    analysis = engine.analyse(conn, settings, watchlist, day(20), usd_to_eur=0.9)
    stats = outcomes.alert_stats(conn, analysis.day)
    bought = outcomes.purchase_status(conn, purchases, 0.9, analysis.day, spike=settings.spike_7d)
    prize_settings = prize.load_prize_settings(ROOT / "config.toml")
    cards, unmatched = prize.radar(conn, prize.load_catalog(ROOT / "prize_cards.toml"), prize_settings, analysis.day,
                                   spike_7d=settings.spike_7d, min_history_days=settings.min_history_days)
    unmatched = prize.missing(conn, unmatched, analysis.day)
    collections, sealed, summary = products.analyse(conn, products.load_product_settings(ROOT / "config.toml"),
                                                    analysis.day, settings.min_history_days)
    plan_settings = plan.load_plan_settings(ROOT / "config.toml")
    chase = plan.chase_cards(conn, analysis.day, 0.9, {}, plan_settings, settings.min_history_days, settings.spike_7d)
    plans = plan.card_plans(conn, cards, analysis.watch, {}, 0.9, settings.spike_7d, plan_settings, chase)
    return appdata.daily_payload(analysis, stats, bought, cards, unmatched, collections, sealed, summary, settings,
                                 plans=plans, promos=[], releases=plan.auto_releases(conn, [], 0.9, analysis.day,
                                                                                     plan_settings))


class DailyPayloadTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.settings = Settings()
        self.watchlist = [WatchItem(name="Luffy P-001", product_id=450300, target_eur=120.0, tier1=True)]
        client = FakeClient()
        for n in range(21):
            client.set_day(f"stamp-{n}", prices_for(n))
            ingest.sync(self.conn, client, self.settings, self.watchlist, day(n))
        self.purchases = [Purchase(product_id=500002, date=day(0), price_eur=40.0)]

    def test_payload_is_json_and_feed_is_ranked(self):
        payload = build_daily(self.conn, self.settings, self.watchlist, self.purchases)
        json.dumps(payload)  # must be serialisable
        self.assertEqual(payload["day"], day(20))
        feed = sorted(payload["feed"], key=lambda e: -e["score"])
        self.assertEqual(feed[0]["kind"], "sell")  # the spiking card I own comes first
        luffy = next(e for e in feed if e["kind"] == "watch")
        self.assertEqual(luffy["label"], "Must-have: Watchlist")
        self.assertAlmostEqual(luffy["price_eur"], 117.0)
        self.assertEqual(luffy["target_eur"], 120.0)
        self.assertTrue(any(s["name"].startswith("Nami") for s in payload["spikes"]))
        self.assertTrue(payload["purchases"][0]["sell_signal"])
        prize_titles = [p["tcg_name"] for p in payload["plans"]["must"] if p["kind"] == "prize"]
        self.assertIn("Shanks (Championship 2026) [Top 8]", prize_titles)

    def test_spiking_card_is_never_a_buy_in_feed(self):
        payload = build_daily(self.conn, self.settings, self.watchlist, [])
        self.assertFalse(any(e["title"].startswith("Nami") for e in payload["feed"]))
        nami = [p for p in payload["plans"]["must"] + payload["plans"]["nice"] if p["tcg_name"].startswith("Nami")]
        self.assertTrue(all(p["status"] != "buy" for p in nami))


class DisplaysPayloadTests(unittest.TestCase):
    def setUp(self):
        self.conn = displays.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.settings = displays.DisplaySettings()

    def test_boxes_hits_and_feed(self):
        cardmarket.sync(self.conn, FakeCardmarket(), now=NOW)
        search = displays.DisplaySearch(name="OP-16", query="q", cardmarket="The Time of Battle Booster Box")
        refs = {"OP-16": cardmarket.reference_for(self.conn, search.cardmarket, today="2026-12-12")}
        fake = FakeEbay()
        displays.run(self.conn, self.settings, [search], fake, now=NOW, refs=refs)
        fake.fixed = MARKET + [item("cheap", "One Piece OP-16 Display Englisch", 150.0)]
        fake.auctions = [item("old", "One Piece OP-16 Display English", 1.0, buying=("AUCTION",),
                              end=NOW + timedelta(minutes=20), bid=120.0, bids=3)]
        hits, stats = displays.run(self.conn, self.settings, [search], fake, now=NOW, refs=refs)
        for hit in hits:
            displays.store_hit(self.conn, hit, NOW)
        payload = appdata.displays_payload(self.conn, self.settings, stats, refs, now=NOW)
        json.dumps(payload)
        self.assertEqual(payload["guide_day"], "2026-12-12")
        self.assertEqual([b["name"] for b in payload["boxes"] if b["deal"]], ["The Dominance of God Booster Box"])
        self.assertEqual({h["kind"] for h in payload["hits"]}, {"fixed", "auction"})
        self.assertEqual(payload["displays"][0]["cm_trend_eur"], 210.0)
        self.assertTrue(all(e["score"] >= 50 for e in payload["feed"]))
        self.assertTrue(any(e["kind"] == "ebay" and e["score"] >= 80 for e in payload["feed"]))
        later = appdata.displays_payload(self.conn, self.settings, stats, refs, now=NOW + timedelta(hours=1))
        self.assertEqual({h["kind"] for h in later["hits"]}, {"fixed"})  # the auction has ended

    def test_without_ebay_still_lists_configured_displays(self):
        cardmarket.sync(self.conn, FakeCardmarket(), now=NOW)
        refs = {"OP-16": cardmarket.reference_for(self.conn, "The Time of Battle Booster Box", today="2026-12-12")}
        searches = [displays.DisplaySearch(name="OP-16", query="One Piece OP16 Display", set_name="Time of Battle"),
                    displays.DisplaySearch(name="OP-20", query="One Piece OP20 Display", set_name="Unknown")]
        payload = appdata.displays_payload(self.conn, self.settings, [], refs, now=NOW, searches=searches)
        self.assertEqual([d["name"] for d in payload["displays"]], ["OP-16", "OP-20"])
        # buy limit without eBay: Cardmarket trend 210 minus 15 % (178.50) is below cheapest offer + shipping (213)
        self.assertEqual(payload["displays"][0]["limit_eur"], 178.5)
        self.assertEqual(payload["displays"][0]["cm_name"], "The Time of Battle Booster Box")
        self.assertIsNone(payload["displays"][1]["limit_eur"])


if __name__ == "__main__":
    unittest.main()


class FeedDedupeTests(DailyPayloadTests):
    def test_card_appears_once_in_feed(self):
        payload = build_daily(self.conn, self.settings, self.watchlist, [])
        titles = [e["title"] for e in payload["feed"]]
        self.assertEqual(len(titles), len(set(titles)))

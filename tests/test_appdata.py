import json
import os
import unittest
from datetime import timedelta
from pathlib import Path

from opsniper import appdata, cardmarket, db, displays, engine, ingest, outcomes, prize, products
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
    collections, sealed, summary = products.analyse(conn, products.load_product_settings(ROOT / "config.toml"),
                                                    analysis.day, settings.min_history_days)
    return appdata.daily_payload(analysis, stats, bought, cards, unmatched, collections, sealed, summary, settings)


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

    def test_payload_is_json_and_feed_follows_priorities(self):
        payload = build_daily(self.conn, self.settings, self.watchlist, self.purchases)
        json.dumps(payload)  # must be serialisable
        self.assertEqual(payload["day"], day(20))
        prios = {entry["prio"] for entry in payload["feed"]}
        self.assertIn(3, prios)  # Luffy hit its target
        self.assertIn(0, prios)  # the spiking card I own: sell signal
        luffy = next(e for e in payload["feed"] if e["kind"] == "watch")
        self.assertEqual(luffy["group"], "Watchlist und Chase-Karten")
        self.assertAlmostEqual(luffy["price_eur"], 117.0)
        self.assertTrue(any(s["name"].startswith("Nami") for s in payload["spikes"]))
        self.assertTrue(payload["purchases"][0]["sell_signal"])

    def test_spiking_card_is_never_a_buy_in_feed(self):
        payload = build_daily(self.conn, self.settings, self.watchlist, [])
        buys = [e for e in payload["feed"] if e["prio"] in (1, 2, 3, 5)]
        self.assertFalse(any(e["title"].startswith("Nami") for e in buys))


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
        self.assertTrue(all(e["prio"] == 5 for e in payload["feed"]))
        later = appdata.displays_payload(self.conn, self.settings, stats, refs, now=NOW + timedelta(hours=1))
        self.assertEqual({h["kind"] for h in later["hits"]}, {"fixed"})  # the auction has ended

    def test_without_ebay_still_lists_configured_displays(self):
        cardmarket.sync(self.conn, FakeCardmarket(), now=NOW)
        refs = {"OP-16": cardmarket.reference_for(self.conn, "The Time of Battle Booster Box", today="2026-12-12")}
        payload = appdata.displays_payload(self.conn, self.settings, [], refs, now=NOW)
        self.assertEqual(payload["displays"][0]["name"], "OP-16")
        self.assertIsNone(payload["displays"][0]["limit_eur"])


if __name__ == "__main__":
    unittest.main()


class FeedDedupeTests(DailyPayloadTests):
    def test_card_appears_once_in_feed(self):
        payload = build_daily(self.conn, self.settings, self.watchlist, [])
        titles = [e["title"] for e in payload["feed"]]
        self.assertEqual(len(titles), len(set(titles)))

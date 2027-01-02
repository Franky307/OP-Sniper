import argparse
import contextlib
import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from opsniper import cardmarket, cli, displays, notify
from test_displays import FakeEbay, MARKET, NOW, item

CATALOG = {
    "version": 1, "createdAt": "2026-12-11T13:23:25+0100",
    "products": [
        {"idProduct": 910146, "name": "The Dominance of God Booster Box", "idCategory": 1624,
         "categoryName": "One Piece Booster Boxes", "idExpansion": 6772, "dateAdded": "2026-09-18 12:17:11"},
        {"idProduct": 927047, "name": "The Dominance of God Booster Box (Asia Region Legal)", "idCategory": 1624,
         "categoryName": "One Piece Booster Boxes", "idExpansion": 6987, "dateAdded": "2026-11-30 09:04:56"},
        {"idProduct": 910145, "name": "The Dominance of God Booster Box Case", "idCategory": 1624,
         "categoryName": "One Piece Booster Boxes", "idExpansion": 6772, "dateAdded": "2026-09-18 12:16:51"},
        {"idProduct": 867938, "name": "The Time of Battle Booster Box", "idCategory": 1624,
         "categoryName": "One Piece Booster Boxes", "idExpansion": 6457, "dateAdded": "2026-01-23 14:06:50"},
        {"idProduct": 500001, "name": "The Time of Battle Booster", "idCategory": 1622,
         "categoryName": "One Piece Booster", "idExpansion": 6457, "dateAdded": "2026-01-23 14:00:00"},
    ],
}


def guide(created, prices):
    return {"version": 1, "createdAt": created,
            "priceGuides": [{"idProduct": pid, "idCategory": 1624, "avg": None, "low": low, "trend": trend,
                             "avg1": None, "avg7": None, "avg30": None} for pid, low, trend in prices]
            + [{"idProduct": 690368, "idCategory": 1621, "low": 1, "trend": 3.37}]}  # a single card


class FakeCardmarket:
    def __init__(self, created="2026-12-12T02:42:35+0100", prices=None):
        self.created = created
        self.prices = prices if prices is not None else [
            (910146, 240.0, 300.0), (927047, 150.0, 170.0), (910145, 2800.0, 3200.0),
            (867938, 205.0, 210.0), (500001, 9.0, 10.0)]
        self.guide_calls = 0
        self.catalog_calls = 0

    def price_guide(self):
        self.guide_calls += 1
        return guide(self.created, self.prices)

    def products(self):
        self.catalog_calls += 1
        return CATALOG


class CardmarketTests(unittest.TestCase):
    def setUp(self):
        self.conn = displays.connect(":memory:")
        self.addCleanup(self.conn.close)

    def test_sync_stores_only_sealed_and_runs_once_a_day(self):
        client = FakeCardmarket()
        result = cardmarket.sync(self.conn, client, now=NOW)
        self.assertEqual((result.status, result.guide_day, result.prices), ("new", "2026-12-12", 5))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM cm_prices WHERE id_product = 690368").fetchone())
        again = cardmarket.sync(self.conn, client, now=NOW + timedelta(hours=3))
        self.assertEqual(again.status, "skipped")
        self.assertEqual(client.guide_calls, 1)

    def test_unchanged_guide_is_rechecked_later_not_every_run(self):
        client = FakeCardmarket(created="2026-12-11T02:42:35+0100")
        cardmarket.sync(self.conn, client, now=NOW - timedelta(days=1))
        early = datetime(2026, 12, 12, 0, 30, tzinfo=timezone.utc)
        self.assertEqual(cardmarket.sync(self.conn, client, now=early).status, "unchanged")
        self.assertEqual(cardmarket.sync(self.conn, client, now=early + timedelta(minutes=30)).status, "skipped")
        self.assertEqual(client.catalog_calls, 1)

    def test_early_run_only_loads_and_the_next_one_reports_once(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = argparse.Namespace(displays=str(Path(tmp.name) / "none.toml"), load_only=True,
                                  displays_db=str(Path(tmp.name) / "displays.sqlite"))
        sent = []
        with mock.patch.object(cardmarket, "CardmarketClient", FakeCardmarket), mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(notify, "deliver", side_effect=lambda m: sent.append(len(m)) or [False] * len(m)), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.cmd_displays(args)
            self.assertEqual(sent, [])  # early in the morning: no message
            args.load_only = False
            cli.cmd_displays(args)
            cli.cmd_displays(args)
            self.assertEqual(sent, [1, 1])  # not delivered: tried again
            notify.deliver.side_effect = lambda m: sent.append(len(m)) or [True] * len(m)
            cli.cmd_displays(args)
            cli.cmd_displays(args)
        self.assertEqual(sent, [1, 1, 1, 0])

    def test_english_box_filter(self):
        self.assertTrue(cardmarket.is_eu_english_box("The Time of Battle Booster Box", 1624))
        self.assertFalse(cardmarket.is_eu_english_box("The Dominance of God Booster Box (Asia Region Legal)", 1624))
        self.assertFalse(cardmarket.is_eu_english_box("The Dominance of God Booster Box Case", 1624))
        self.assertFalse(cardmarket.is_eu_english_box("Romance Dawn Booster Box (Non-English)", 1624))
        self.assertFalse(cardmarket.is_eu_english_box("The Time of Battle Booster", 1622))

    def test_radar_reports_box_below_trend_once(self):
        cardmarket.sync(self.conn, FakeCardmarket(), now=NOW)
        deals = cardmarket.radar(self.conn, "2026-12-12")
        self.assertEqual([d.ref.name for d in deals], ["The Dominance of God Booster Box"])
        self.assertAlmostEqual(deals[0].discount, 0.2)
        self.assertIn("Cardmarket", notify.cardmarket_deal_text(deals[0]))
        cardmarket.remember(self.conn, deals[0])
        self.assertEqual(cardmarket.radar(self.conn, "2026-12-12"), [])

    def test_find_and_suggestions(self):
        cardmarket.sync(self.conn, FakeCardmarket(), now=NOW)
        self.assertIsNotNone(cardmarket.find(self.conn, "the time of battle booster box"))
        self.assertIsNone(cardmarket.find(self.conn, "Time of Battle Display"))
        self.assertEqual(cardmarket.suggestions(self.conn, "Time of Battle Display")[0], "The Time of Battle Booster Box")
        ref = cardmarket.reference_for(self.conn, "The Time of Battle Booster Box", today="2026-12-12")
        self.assertEqual((ref.low, ref.trend), (205.0, 210.0))
        self.assertIsNone(cardmarket.reference_for(self.conn, "The Time of Battle Booster Box", today="2026-12-20"))


class EbayAgainstCardmarketTests(unittest.TestCase):
    """eBay is usually 50 to 100 euros above Cardmarket: the eBay median must not be the reference."""

    def setUp(self):
        self.conn = displays.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.settings = displays.DisplaySettings()
        self.search = displays.DisplaySearch(name="OP-16", query="q", cardmarket="The Time of Battle Booster Box")
        self.ref = cardmarket.Reference(867938, "The Time of Battle Booster Box", "2026-12-12", low=150.0, trend=160.0)
        self.fake = FakeEbay()  # eBay offers around 205 to 210 euros
        displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW, refs={"OP-16": self.ref})

    def test_line_uses_cardmarket(self):
        line, basis = displays._line(self.search, 207.0, self.ref, self.settings)
        self.assertEqual(basis, "cardmarket")
        self.assertAlmostEqual(line, 136.0)  # min(160 * 0.85, 150 + 8)

    def test_offer_below_ebay_median_but_above_cardmarket_is_ignored(self):
        self.fake.fixed = MARKET + [item("ebaycheap", "One Piece OP-16 Display Englisch", 170.0)]
        hits, stats = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW,
                                   refs={"OP-16": self.ref})
        self.assertEqual(hits, [])
        self.assertEqual(stats[0].basis, "cardmarket")

    def test_offer_below_cardmarket_is_reported(self):
        self.fake.fixed = MARKET + [item("real", "One Piece OP-16 Display Englisch", 125.0)]
        hits, _ = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW, refs={"OP-16": self.ref})
        self.assertEqual([h.listing.item_id for h in hits], ["real"])
        self.assertIn("Cardmarket-Trend", hits[0].reason)
        text = notify.display_alert_text(hits[0])
        self.assertIn("Cardmarket-Trend", text)

    def test_no_ebay_median_fallback_when_cardmarket_price_missing(self):
        self.assertEqual(displays._line(self.search, 207.0, None, self.settings), (None, ""))
        plain = displays.DisplaySearch(name="X", query="q")
        self.assertEqual(displays._line(plain, 200.0, None, self.settings)[1], "ebay")

    def test_asia_listings_are_excluded(self):
        listing = displays.parse(item("x", "One Piece OP-16 Display English Asia", 100.0))
        self.assertFalse(displays.relevant(listing, self.search))


if __name__ == "__main__":
    unittest.main()


SINGLES = {"version": 1, "createdAt": "2026-12-12T02:40:00+0100", "products": [
    {"idProduct": 1, "name": "Shanks (P-100)", "idCategory": 1621, "idExpansion": 9},
    {"idProduct": 2, "name": "Shanks (P-100)", "idCategory": 1621, "idExpansion": 9},
    {"idProduct": 3, "name": "Monkey.D.Luffy (P-001)", "idCategory": 1621, "idExpansion": 9},
    {"idProduct": 4, "name": "Nami (P-101)", "idCategory": 1621, "idExpansion": 9},
]}
SINGLE_PRICES = [(1, 1.5, 2.0), (2, 110.0, 135.0), (3, 108.0, 125.0), (4, 30.0, 35.0)]


class FakeCardmarketWithSingles(FakeCardmarket):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.prices = self.prices + SINGLE_PRICES

    def singles(self):
        return SINGLES


class SinglesTests(unittest.TestCase):
    def test_singles_stored_by_code(self):
        conn = displays.connect(":memory:")
        self.addCleanup(conn.close)
        cardmarket.sync(conn, FakeCardmarketWithSingles(), now=NOW)
        by_number = cardmarket.singles_by_number(conn)
        self.assertEqual(sorted(by_number), ["P-001", "P-100", "P-101"])
        self.assertEqual(len(by_number["P-100"]), 2)
        self.assertEqual(by_number["P-001"][0]["trend"], 125.0)


class FindBoxTests(unittest.TestCase):
    def test_find_box_by_set_name(self):
        conn = displays.connect(":memory:")
        self.addCleanup(conn.close)
        cardmarket.sync(conn, FakeCardmarket(), now=NOW)
        self.assertEqual(cardmarket.find_box(conn, "The Dominance of God")["name"], "The Dominance of God Booster Box")
        self.assertEqual(cardmarket.find_box(conn, "Time of Battle")["name"], "The Time of Battle Booster Box")
        self.assertIsNone(cardmarket.find_box(conn, "Come In, World"))  # not listed yet

    def test_box_by_code_and_the_other_boxes(self):
        conn = displays.connect(":memory:")
        self.addCleanup(conn.close)
        catalog = dict(CATALOG, products=CATALOG["products"] + [
            {"idProduct": 800010, "name": "OP19 Booster Box", "idCategory": 1624,
             "categoryName": "One Piece Booster Boxes", "idExpansion": 6010, "dateAdded": "2026-09-18 10:00:00"}])
        client = FakeCardmarket()
        client.products = lambda: catalog
        cardmarket.sync(conn, client, now=NOW)
        # Cardmarket lists new sets by code until the English name is out
        self.assertEqual(cardmarket.box_for(conn, None, "Come In, World", "OP-19 Come In, World")["id_product"], 800010)
        self.assertIsNone(cardmarket.find_box_by_code(conn, "OP-1"))  # OP-1 is not OP19
        self.assertEqual(cardmarket.box_for(conn, None, "The Dominance of God", "OP-18 x")["id_product"], 910146)
        others = cardmarket.other_boxes(conn, {910146, 800010})
        self.assertEqual([b["name"] for b in others], ["The Time of Battle Booster Box"])  # no Asia box, no case
        self.assertIn("trend", others[0])

    def test_find_box_keeps_volumes_apart(self):
        conn = displays.connect(":memory:")
        self.addCleanup(conn.close)
        catalog = dict(CATALOG, products=CATALOG["products"] + [
            {"idProduct": 800001, "name": "One Piece Card The Best Booster Box", "idCategory": 1624,
             "categoryName": "One Piece Booster Boxes", "idExpansion": 6001, "dateAdded": "2024-11-08 10:00:00"},
            {"idProduct": 800002, "name": "One Piece Card The Best Vol. 2 Booster Box", "idCategory": 1624,
             "categoryName": "One Piece Booster Boxes", "idExpansion": 6002, "dateAdded": "2025-11-07 10:00:00"},
            {"idProduct": 800003, "name": "Anime 25th Collection Booster Box", "idCategory": 1624,
             "categoryName": "One Piece Booster Boxes", "idExpansion": 6003, "dateAdded": "2025-05-09 10:00:00"},
        ])
        client = FakeCardmarket()
        client.products = lambda: catalog
        cardmarket.sync(conn, client, now=NOW)
        self.assertEqual(cardmarket.find_box(conn, "One Piece Card The Best")["id_product"], 800001)
        self.assertEqual(cardmarket.find_box(conn, "One Piece Card The Best Vol. 1")["id_product"], 800001)
        self.assertEqual(cardmarket.find_box(conn, "The Best Vol. 2")["id_product"], 800002)
        self.assertEqual(cardmarket.find_box(conn, "Anime 25th Collection")["id_product"], 800003)

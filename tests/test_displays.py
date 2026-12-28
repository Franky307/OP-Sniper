import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from opsniper import displays, notify

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def item(item_id, title, price, shipping=5.0, buying=("FIXED_PRICE",), country="DE", score=500, percent="99.8",
         end=None, bid=None, bids=0):
    data = {
        "itemId": item_id, "title": title, "itemWebUrl": f"https://www.ebay.de/itm/{item_id}",
        "price": {"value": f"{price:.2f}", "currency": "EUR"}, "buyingOptions": list(buying),
        "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": f"{shipping:.2f}", "currency": "EUR"}}],
        "itemLocation": {"country": country},
        "seller": {"username": "x", "feedbackScore": score, "feedbackPercentage": percent},
    }
    if end:
        data["itemEndDate"] = end.isoformat().replace("+00:00", "Z")
    if bid is not None:
        data["currentBidPrice"] = {"value": f"{bid:.2f}", "currency": "EUR"}
        data["bidCount"] = bids
    return data


MARKET = [item(f"m{i}", f"One Piece OP-16 Booster Display Englisch {i}", 200.0 + i) for i in range(6)]


class FakeEbay:
    def __init__(self):
        self.fixed = list(MARKET)
        self.auctions = []

    def __call__(self, query, buying, max_price, sort):
        return self.fixed if buying == "FIXED_PRICE" else self.auctions


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.conn = displays.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.settings = displays.DisplaySettings()
        self.search = displays.DisplaySearch(name="OP-16", query="One Piece OP16 Display")
        self.fake = FakeEbay()
        # first run = baseline, no alerts
        hits, stats = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW)
        self.assertEqual(hits, [])
        self.assertTrue(stats[0].baseline)

    def test_config_file_loads(self):
        settings, searches = displays.load(ROOT / "displays.toml")
        self.assertEqual(settings.marketplace, "EBAY_DE")
        self.assertGreaterEqual(len(searches), 5)

    def test_filters_language_and_junk(self):
        def listing(title):
            return displays.parse(item("x", title, 100.0))
        self.assertTrue(displays.relevant(listing("One Piece OP-16 Display Englisch"), self.search))
        self.assertFalse(displays.relevant(listing("One Piece OP-16 Display Japanisch"), self.search))
        self.assertFalse(displays.relevant(listing("One Piece OP16 Display JP sealed"), self.search))
        self.assertFalse(displays.relevant(listing("One Piece OP-16 Booster Case 12 Displays"), self.search))
        self.assertFalse(displays.relevant(listing("One Piece OP-16 1x Booster aus Display"), self.search))
        self.assertTrue(displays.relevant(listing("One Piece OP-16 Display mit 24 Booster Packs EN"), self.search))

    def test_cheap_new_offer_is_reported_once(self):
        self.fake.fixed = MARKET + [item("cheap", "One Piece OP-16 Booster Display EN", 160.0)]
        hits, stats = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW)
        self.assertEqual([h.listing.item_id for h in hits], ["cheap"])
        self.assertEqual(hits[0].kind, "fixed")
        self.assertAlmostEqual(stats[0].median, 207.0)  # 165 plus 205 to 210
        self.assertIn("unter dem eBay-Median", hits[0].reason)
        text = notify.display_alert_text(hits[0])
        self.assertIn("Zum Angebot", text)
        displays.remember(self.conn, hits[0], "2026-12-12")
        again, _ = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW)
        self.assertEqual(again, [])

    def test_fixed_price_limit_triggers_even_without_big_discount(self):
        search = displays.DisplaySearch(name="OP-16", query="q", max_price_eur=200.0)
        self.fake.fixed = MARKET + [item("ok", "One Piece OP-16 Display Englisch", 194.0)]
        hits, _ = displays.run(self.conn, self.settings, [search], self.fake, now=NOW)
        self.assertEqual([h.listing.item_id for h in hits], ["ok"])

    def test_auction_ending_soon_below_line(self):
        self.fake.auctions = [
            item("a1", "One Piece OP-16 Display English", 1.0, buying=("AUCTION",), end=NOW + timedelta(minutes=25), bid=150.0, bids=7),
            item("a2", "One Piece OP-16 Display English", 1.0, buying=("AUCTION",), end=NOW + timedelta(hours=5), bid=120.0, bids=2),
            item("a3", "One Piece OP-16 Display English", 1.0, buying=("AUCTION",), end=NOW + timedelta(minutes=10), bid=199.0, bids=20),
        ]
        hits, _ = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW)
        self.assertEqual([h.listing.item_id for h in hits], ["a1"])
        self.assertEqual(hits[0].minutes_left, 25)

    def test_best_offer_close_to_line(self):
        self.fake.fixed = MARKET + [item("bo", "One Piece OP-16 Display EN", 180.0, buying=("FIXED_PRICE", "BEST_OFFER"))]
        hits, _ = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW)
        self.assertEqual([h.kind for h in hits], ["offer"])

    def test_offer_text_is_checked_before_reporting(self):
        def text(description, language="Englisch"):
            return {"title": "One Piece OP-16 Display", "description": f"<p>{description}</p>",
                    "localizedAspects": [{"name": "Sprache", "value": language}]}
        texts = {"empty": text("Verkaufe die leere Box als Deko."), "japan": text("Neu und versiegelt", "Japanisch"),
                 "ok": text("Neu und versiegelt")}
        read = []

        def get(item_id):
            read.append(item_id)
            return texts.get(item_id) or text("Neu")
        self.fake.fixed = MARKET + [item("empty", "One Piece OP-16 Display", 20.0), item("japan", "One Piece OP-16 Display", 90.0),
                                    item("ok", "One Piece OP-16 Display", 150.0)]
        hits, stats = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW, read=get)
        self.assertEqual([h.listing.item_id for h in hits], ["ok"])
        self.assertIn("Beschreibung geprüft: Englisch, versiegelt", hits[0].reason)
        self.assertFalse(any("Sprache im Titel" in w for w in hits[0].warnings))  # the item specifics say English
        self.assertEqual((stats[0].cheapest, stats[0].offers[0]["total_eur"]), (155.0, 155.0))
        count = len(read)
        displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW, read=get)
        self.assertEqual(len(read), count)  # every offer is read only once

    def test_warnings(self):
        self.fake.fixed = MARKET + [item("w", "One Piece OP-16 Display 36 Booster", 80.0, country="CN", score=2, percent="90.0")]
        hits, _ = displays.run(self.conn, self.settings, [self.search], self.fake, now=NOW)
        warnings = " | ".join(hits[0].warnings)
        for expected in ("Sprache", "Packzahl", "Bewertungen", "positiv", "Versand aus CN", "Auffällig billig"):
            self.assertIn(expected, warnings)


if __name__ == "__main__":
    unittest.main()


class AnniversaryTests(unittest.TestCase):
    """Watch item with a fixed price limit: English 4th Anniversary Set up to 300 euros."""

    def setUp(self):
        self.conn = displays.connect(":memory:")
        self.addCleanup(self.conn.close)
        _, searches = displays.load(ROOT / "displays.toml")
        self.search = next(s for s in searches if s.name.startswith("4th Anniversary"))

    def listing(self, title):
        return displays.parse(item("x", title, 250.0))

    def test_filter_keeps_english_version_with_japanese_in_name(self):
        self.assertTrue(displays.relevant(self.listing("One Piece Card Game Japanese 4th Anniversary Set - EN"), self.search))
        self.assertTrue(displays.relevant(self.listing("ONE PIECE 4th Anniversary Set Englisch OVP"), self.search))
        self.assertFalse(displays.relevant(self.listing("One Piece 4th Anniversary Set Japanese Box Bandai JP"), self.search))
        self.assertFalse(displays.relevant(self.listing("One Piece 3rd Anniversary Set English"), self.search))
        self.assertFalse(displays.relevant(self.listing("One Piece 4th Anniversary Set Simplified Chinese"), self.search))

    def test_existing_offers_under_limit_are_reported_on_first_run(self):
        fake = FakeEbay()
        fake.fixed = [item("a1", "One Piece Japanese 4th Anniversary Set - EN", 260.0),
                      item("a2", "One Piece 4th Anniversary Set English sealed", 420.0)]
        hits, stats = displays.run(self.conn, displays.DisplaySettings(), [self.search], fake, now=NOW)
        self.assertTrue(stats[0].baseline)
        self.assertEqual([h.listing.item_id for h in hits], ["a1"])
        self.assertIn("Höchstpreis", hits[0].reason)

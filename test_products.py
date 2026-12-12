import unittest
from datetime import date, timedelta

from opsniper import db, outcomes, products
from opsniper.config import Purchase

TODAY = date(2026, 12, 12)


def add(conn, pid, name, number, prices, end=TODAY):
    db.upsert_product(conn, {"product_id": pid, "group_id": 1, "name": name, "clean_name": name, "number": number,
                             "rarity": None, "url": None, "image_url": None})
    start = end - timedelta(days=len(prices) - 1)
    for i, price in enumerate(prices):
        db.insert_price(conn, (start + timedelta(days=i)).isoformat(),
                        {"productId": pid, "marketPrice": price, "subTypeName": "Normal"})


class ProductTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.upsert_group(self.conn, {"groupId": 1, "name": "One Piece Promotion Cards", "abbreviation": "PR",
                                    "publishedOn": "2022-09-30T00:00:00", "modifiedOn": "x"})
        add(self.conn, 1, "Old Card", "OP01-001", [10.0] * 200)  # defines the start of the data
        for pid, price in ((11, 40.0), (12, 30.0), (13, 20.0)):
            add(self.conn, pid, f"Card {pid} (Premium Card Collection -Best Selection Vol. 5-)", f"P-{pid}", [price] * 100)
        add(self.conn, 21, "Luffy (Premium Card Collection -Best Selection Vol. 9-)", "P-021", [60.0] * 3)
        add(self.conn, 31, "Extra Booster: East Blue Booster Box", None, [120.0] * 7 + [110.0] * 100 + [100.0])
        add(self.conn, 32, "Premium Booster -The Best- Vol. 3 Booster Box", None, [300.0] * 2)
        self.conn.commit()
        self.collections, self.sealed, self.summary = products.analyse(
            self.conn, products.ProductSettings(), TODAY.isoformat())

    def test_labels_and_sealed_detection(self):
        self.assertEqual(products.collection_label("Nami (Event Pack Vol. 9)"), "Event Pack Vol. 9")
        self.assertIsNone(products.collection_label("Nami (Treasure Cup 2026)"))
        self.assertTrue(products.is_sealed("Romance Dawn Booster Box", None))
        self.assertFalse(products.is_sealed("Romance Dawn Booster Box", "OP01-001"))
        self.assertFalse(products.is_sealed("Showcase Promo", None))

    def test_collection_value_against_msrp(self):
        vol5 = next(c for c in self.collections if "Vol. 5" in c.label)
        self.assertEqual(vol5.cards, 3)
        self.assertAlmostEqual(vol5.value_usd, 90.0)
        self.assertAlmostEqual(vol5.ratio, 3.6)
        self.assertFalse(vol5.is_new)
        self.assertAlmostEqual(self.summary["msrp_ratio_median"], 3.6)

    def test_new_collection_detected(self):
        vol9 = next(c for c in self.collections if "Vol. 9" in c.label)
        self.assertTrue(vol9.is_new)

    def test_sealed_release_dip_and_new_product(self):
        box = next(s for s in self.sealed if s.product_id == 31)
        self.assertAlmostEqual(box.first_price_usd, 120.0)
        self.assertTrue(box.buy_signal)
        self.assertTrue(box.advice.startswith("Kaufsignal"))
        new_box = next(s for s in self.sealed if s.product_id == 32)
        self.assertTrue(new_box.is_new)
        self.assertFalse(new_box.buy_signal)
        self.assertIn("Noch im Druck", new_box.advice)


class SellSignalTests(unittest.TestCase):
    def test_spike_and_doubling(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        add(conn, 1, "Luffy (Manga)", "OP05-119", [100.0] * 30 + [140.0] * 3)
        add(conn, 2, "Zoro", "OP01-025", [50.0] * 40)
        add(conn, 3, "Nami", "OP01-016", [210.0] * 40)
        buys = [Purchase(product_id=1, date="2026-11-01", price_eur=90.0),
                Purchase(product_id=2, date="2025-01-01", price_eur=40.0),
                Purchase(product_id=3, date="2025-01-01", price_eur=100.0)]
        status = {s.product_id: s for s in outcomes.purchase_status(conn, buys, 1.0, TODAY.isoformat())}
        self.assertTrue(status[1].sell_signal)
        self.assertIn("Preissprung", status[1].sell_advice)
        self.assertIn("Haltedauer unter einem Jahr", status[1].sell_advice)
        self.assertFalse(status[2].sell_signal)
        self.assertTrue(status[3].sell_signal)  # +110 % over the purchase price
        self.assertNotIn("Haltedauer", status[3].sell_advice)


if __name__ == "__main__":
    unittest.main()

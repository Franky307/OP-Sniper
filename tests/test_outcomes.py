import sqlite3
import unittest
from datetime import date, timedelta

from opsniper import db, outcomes
from opsniper.config import Purchase, load_purchases

from fixtures import PROMO_GROUP


class OutcomeTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.upsert_group(self.conn, PROMO_GROUP)
        db.upsert_product(self.conn, {"product_id": 1, "group_id": 17675, "name": "Luffy (Manga)", "clean_name": "",
                                      "number": "X", "rarity": "SR", "url": None, "image_url": None})
        start = date(2026, 1, 1)
        for d in range(120):
            day = (start + timedelta(days=d)).isoformat()
            db.insert_price(self.conn, day, {"productId": 1, "marketPrice": 100.0 + d, "subTypeName": "Normal"})
        db.record_alert(self.conn, "2026-01-01", 1, "Normal", "scanner", 50, 100.0)
        db.record_alert(self.conn, "2026-04-20", 1, "Normal", "watch", 60, 209.0)  # too recent for 30 days
        self.conn.commit()

    def test_alert_stats(self):
        stats = {(s.kind, s.horizon_days): s for s in outcomes.alert_stats(self.conn, "2026-04-30")}
        scanner30 = stats[("scanner", 30)]
        self.assertEqual(scanner30.count, 1)
        self.assertAlmostEqual(scanner30.avg_return, 0.30)
        self.assertEqual(stats[("scanner", 90)].count, 1)
        self.assertEqual(stats[("watch", 30)].count, 0)

    def test_purchase_status(self):
        buys = [Purchase(product_id=1, date="2026-02-01", price_eur=90.0, quantity=2)]
        status = outcomes.purchase_status(self.conn, buys, usd_to_eur=0.5, today="2026-04-30")[0]
        self.assertEqual(status.name, "Luffy (Manga)")
        self.assertAlmostEqual(status.paid_eur, 180.0)
        self.assertAlmostEqual(status.value_eur, 219.0)  # last price 219 $ * 0.5 * 2
        self.assertEqual(status.one_year_on, "2027-02-02")

    def test_load_purchases_accepts_toml_dates(self):
        import tempfile
        from pathlib import Path
        path = Path(tempfile.mkdtemp()) / "purchases.toml"
        path.write_text('[[buy]]\nproduct_id = 1\ndate = 2026-02-01\nprice_eur = 90.0\n', encoding="utf-8")
        self.assertEqual(load_purchases(path)[0].date, "2026-02-01")

    def test_v1_database_is_migrated(self):
        old = sqlite3.connect(":memory:")
        old.executescript("""
            CREATE TABLE prices (day TEXT, product_id INTEGER, sub_type TEXT, market REAL, low REAL, mid REAL,
                                 high REAL, PRIMARY KEY (day, product_id, sub_type));
            INSERT INTO prices VALUES ('2026-01-01', 1, 'Normal', 10, 9, 11, 30);
        """)
        db._migrate_v1_prices(old)
        old.row_factory = sqlite3.Row
        columns = [r[1] for r in old.execute("PRAGMA table_info(prices)")]
        self.assertNotIn("high", columns)
        self.assertEqual(old.execute("SELECT market FROM prices").fetchone()[0], 10)
        old.close()


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from datetime import date, timedelta

from opsniper import backtest, db, engine, ingest, notify, report
from opsniper.config import Settings, WatchItem

from fixtures import FakeClient, price

START = date(2026, 11, 1)


def day(n: int) -> str:
    return (START + timedelta(days=n)).isoformat()


def prices_for(n: int) -> dict:
    """20 calm days, then on day 20: Shanks (tier1) drops 30 %, Nami spikes, Luffy hits its target."""
    shanks = 200.0 if n < 20 else 140.0
    nami = 50.0 if n < 15 else 50.0 + (n - 14) * 6  # +72 % by day 20
    luffy = 180.0 if n < 20 else 130.0
    return {
        17675: [
            price(450300, luffy),
            price(455816, 40.0),
            price(500001, shanks, low=135.0),
            price(500002, nami),
            price(500003, 2.0),  # below min_track_usd, must not be stored
        ],
        24946: [price(600001, 90.0)],
    }


class PipelineTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("TELEGRAM_CHAT_ID", None)
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.client = FakeClient()
        self.settings = Settings()
        self.watchlist = [
            WatchItem(name="Luffy P-001", product_id=450300, target_eur=120.0, tier1=True),
            WatchItem(name="Luffy Manga EB06", number="EB06-001", name_contains="Manga"),
            WatchItem(name="Gibt es nicht", product_id=999999),
        ]
        for n in range(21):
            self.client.set_day(f"stamp-{n}", prices_for(n))
            ingest.sync(self.conn, self.client, self.settings, self.watchlist, day(n))

    def test_sync_stores_only_relevant_prices(self):
        stored = {row["product_id"] for row in self.conn.execute("SELECT DISTINCT product_id FROM prices")}
        self.assertNotIn(500003, stored)
        self.assertIn(450300, stored)
        self.assertEqual(self.conn.execute("SELECT COUNT(DISTINCT day) FROM prices").fetchone()[0], 21)

    def test_sync_skips_when_nothing_new(self):
        result = ingest.sync(self.conn, self.client, self.settings, self.watchlist, day(20))
        self.assertTrue(result.skipped)

    def test_products_only_refetched_when_group_changes(self):
        before = self.client.requests_made
        self.client.set_day("stamp-new", prices_for(20))
        ingest.sync(self.conn, self.client, self.settings, self.watchlist, day(21))
        # last_updated + groups + 2x prices, no product requests
        self.assertEqual(self.client.requests_made - before, 4)

    def test_analysis_finds_watch_scanner_and_spike(self):
        analysis = engine.analyse(self.conn, self.settings, self.watchlist, day(20), usd_to_eur=0.9)
        luffy = next(ev for ev in analysis.watch if ev.card.product_id == 450300)
        self.assertTrue(luffy.target_hit)  # 130 $ * 0.9 = 117 € <= 120 €
        self.assertGreaterEqual(luffy.score, self.settings.watch_alert_threshold)

        self.assertTrue(any(ev.card.product_id == 600001 for ev in analysis.watch))  # matched by number
        self.assertEqual([item.name for item in analysis.unmatched_watch], ["Gibt es nicht"])

        scanner_ids = [ev.card.product_id for ev in analysis.scanner]
        self.assertIn(500001, scanner_ids)  # tier1 + 30 % below median
        self.assertNotIn(500002, scanner_ids)  # spiking card is never a buy signal
        self.assertTrue(any(ev.card.product_id == 500002 for ev in analysis.spikes))

    def test_alerts_are_not_repeated(self):
        analysis = engine.analyse(self.conn, self.settings, self.watchlist, day(20), usd_to_eur=0.9)
        first = engine.select_alerts(self.conn, analysis, self.settings)
        self.assertTrue(first)
        engine.remember_alerts(self.conn, analysis.day, first)
        second = engine.select_alerts(self.conn, analysis, self.settings)
        self.assertEqual(second, [])

    def test_report_and_alert_text(self):
        analysis = engine.analyse(self.conn, self.settings, self.watchlist, day(20), usd_to_eur=0.9)
        text = report.render(analysis)
        self.assertIn("## Watchlist", text)
        self.assertIn("Shanks (Championship 2026) [Top 8]", text)
        self.assertIn("Gibt es nicht", text)
        kind, ev = engine.select_alerts(self.conn, analysis, self.settings)[0]
        message = notify.alert_text(kind, ev, analysis.usd_to_eur)
        self.assertIn("Kauf-Score", message)
        self.assertIn("cardmarket.com/de/OnePiece/Products/Search", message)
        self.assertNotIn("<script", message)

    def test_backtest_runs(self):
        result = backtest.run(self.conn, self.settings, horizon_days=5)
        self.assertGreater(result.days_tested, 0)


if __name__ == "__main__":
    unittest.main()

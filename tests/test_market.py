"""Market analysis: metrics, index, potential, recommendation, record and evaluation, price paths."""
import unittest
from datetime import date, timedelta

from opsniper import db, market, prize


def days_back(n: int, end: str = "2026-12-13") -> str:
    return (date.fromisoformat(end) - timedelta(days=n)).isoformat()


def points(prices: list[float], end: str = "2026-12-13") -> list[tuple[str, float]]:
    """One price per day, the last one on `end`."""
    return [(days_back(len(prices) - 1 - i, end), p) for i, p in enumerate(prices)]


class MetricsTests(unittest.TestCase):
    def test_changes_support_and_weekly_prices(self):
        prices = [100.0] * 60 + [90.0] * 23 + [80.0] * 7  # 90 days
        m = market.metrics_from(1, points(prices), "2026-12-13")
        self.assertEqual(m.price, 80.0)
        self.assertAlmostEqual(m.change7, 80 / 90 - 1)
        self.assertAlmostEqual(m.change30, 80 / 100 - 1)
        self.assertEqual((m.low90, m.high90), (80.0, 100.0))
        self.assertEqual(len(m.weekly), 13)
        self.assertEqual(m.weekly[-1], 80.0)
        self.assertEqual(market.trend_label(m), "fällt")

    def test_no_current_price_and_spike(self):
        old = market.metrics_from(1, points([50.0] * 20, end="2026-11-01"), "2026-12-13")
        self.assertIsNone(old.price)
        self.assertEqual(market.trend_label(old), "keine Daten")
        spike = market.metrics_from(2, points([50.0] * 40 + [80.0]), "2026-12-13")
        self.assertEqual(market.trend_label(spike), "Preissprung")


class RecommendTests(unittest.TestCase):
    def m(self, prices):
        return market.metrics_from(1, points(prices), "2026-12-13")

    def test_actions(self):
        steady = self.m([100.0] * 90)
        self.assertEqual(market.recommend(steady, 100.0, 90.0)["action"], "buy")
        self.assertEqual(market.recommend(steady, 100.0, 100.0)["action"], "offer")  # buy price 95
        self.assertEqual(market.recommend(steady, 100.0, 120.0)["action"], "watch")
        self.assertEqual(market.recommend(steady, 100.0, 30.0)["action"], "check")  # suspiciously cheap
        self.assertEqual(market.recommend(steady, 100.0, 90.0, stop=True)["action"], "skip")
        spike = self.m([100.0] * 80 + [140.0])
        self.assertEqual(market.recommend(spike, 100.0, 90.0)["action"], "wait_spike")
        stale = market.recommend(steady, 100.0, 60.0, stale=True)
        self.assertEqual(stale["action"], "watch")  # no current price: check first
        self.assertIn("Kein aktueller Preis", stale["reasons"][0])

    def test_falling_knife_waits_until_the_price_settles(self):
        falling = self.m([100.0] * 60 + [85.0] * 23 + [70.0] * 7)
        rec = market.recommend(falling, 100.0, 70.0)
        self.assertEqual(rec["action"], "wait_fall")  # still -18 % this week
        settled = self.m([100.0] * 60 + [75.0] * 30)
        rec = market.recommend(settled, 100.0, 70.0)
        self.assertEqual(rec["action"], "buy")  # fell, but flat this week
        self.assertLessEqual(rec["buy_eur"], 90.0)

    def test_rising_card_with_potential_has_a_higher_buy_price(self):
        rising = self.m([80.0] * 60 + [100.0] * 30)
        self.assertEqual(market.recommend(rising, 100.0, 96.0, potential_score=70)["buy_eur"], 95.0)
        self.assertEqual(market.recommend(rising, 100.0, 96.0, potential_score=40)["buy_eur"], 90.0)

    def test_potential(self):
        steady = self.m([100.0] * 90)
        high = market.potential(steady, "prize", stars=5, top_character=True, us_premium=0.4)
        low = market.potential(steady, "prize", stars=1, reissued=True, stop=True)
        self.assertGreater(high["score"], low["score"])
        self.assertEqual(high["label"], "hoch")
        self.assertIn("beliebter Charakter", high["notes"])
        self.assertTrue(0 <= low["score"] <= 100)


class RecordAndIndexTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO groups (group_id, name, abbreviation, published_on) VALUES "
                          "(1, 'Promos', 'P', '2023-01-01'), (2, 'OP20', 'OP20', '2026-11-01')")
        rows = []
        for pid, name, number, group, start, prices in [
                (1, "Nami (Regionals Finalist Card Set 26-27)", "P-1", 1, "2026-10-01", [100.0] * 20 + [70.0] * 54),
                (2, "Zoro (Alternate Art)", "OP20-001", 2, "2026-11-01", [50.0] * 20 + [40.0] * 23),
                (3, "Plain", "OP20-002", 2, "2026-09-15", [10.0] * 90)] + [
                (10 + i, f"Card {i}", f"OP20-1{i:02d}", 2, "2026-09-15", [20.0 + i] * 90) for i in range(6)]:
            self.conn.execute("INSERT INTO products (product_id, group_id, name, number) VALUES (?, ?, ?, ?)",
                              (pid, group, name, number))
            for i, price in enumerate(prices):
                d = (date.fromisoformat(start) + timedelta(days=i)).isoformat()
                if d <= "2026-12-13":
                    rows.append((pid, d, price))
        self.conn.executemany("INSERT INTO prices (product_id, sub_type, day, market) VALUES (?, 'Normal', ?, ?)", rows)
        self.conn.commit()

    def test_index_and_movers(self):
        index = market.market_index(self.conn, "2026-12-13", prize.detect, ["alternate art"])
        self.assertEqual(index["all"]["n"], 9)
        self.assertEqual(index["all"]["change30"], 0.0)  # most cards are flat
        market.record_index(self.conn, "2026-12-13", index)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM market_index").fetchone()[0], 4)
        movers = market.movers(self.conn, "2026-12-13", 1.0)
        self.assertEqual(movers["down"][0]["product_id"], 2)

    def test_record_and_evaluate_after_30_days(self):
        plan_item = {"product_id": 2, "tier": "nice", "kind": "art", "price_now_eur": 50.0, "target_eur": 45.0,
                     "analysis": {"action": "watch", "potential": 40, "price_usd": 50.0}}
        market.record(self.conn, "2026-11-05", [plan_item])
        result = market.evaluate(self.conn, "2026-12-13")
        self.assertEqual(result["by_action"][0]["key"], "watch")
        self.assertAlmostEqual(result["by_action"][0]["avg"], -0.2)
        self.assertEqual(result["by_potential"][0]["name"], "niedrig")

    def test_price_path_after_first_listing(self):
        curve = market.curve_after(self.conn, "2026-12-13", {1: "2026-10-01"}, min_cards=1)
        self.assertEqual(curve["bottom_week"], 3)  # 100 for 20 days, then 70
        self.assertAlmostEqual(curve["bottom_change"], -0.3)
        info = market.insights(self.conn, "2026-12-13", prize.detect, ["alternate art"])
        self.assertEqual(info["prize"]["cards"], 1)
        self.assertEqual(info["sets"]["cards"], 1)  # Zoro, set released inside the history


if __name__ == "__main__":
    unittest.main()

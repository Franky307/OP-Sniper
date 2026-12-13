import unittest
from datetime import date, timedelta

from opsniper.config import Catalyst, Settings, WatchItem
from opsniper.signals import CardSnapshot, evaluate, median_before

TODAY = date(2026, 12, 20)


def history(prices: list[float], end: date = TODAY) -> list[tuple[str, float]]:
    start = end - timedelta(days=len(prices) - 1)
    return [((start + timedelta(days=i)).isoformat(), p) for i, p in enumerate(prices)]


def card(name="Nami (Event Pack)", market=100.0, low=95.0, prices=None, number="P-101") -> CardSnapshot:
    return CardSnapshot(
        product_id=1, sub_type="Normal", name=name, number=number, group_name="Promo", rarity="PR",
        url=None, market_usd=market, low_usd=low, history=prices or [],
    )


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()

    def test_median_excludes_today(self):
        median, n = median_before(history([100.0] * 20 + [50.0]), TODAY)
        self.assertEqual(median, 100.0)
        self.assertEqual(n, 20)

    def test_no_median_signal_before_min_history(self):
        ev = evaluate(card(market=60.0, prices=history([100.0] * 10 + [60.0])), self.settings, TODAY, 0.9)
        self.assertIsNone(ev.discount)
        self.assertEqual(ev.score, 0)

    def test_big_discount_scores_30(self):
        ev = evaluate(card(market=70.0, low=69.0, prices=history([100.0] * 20 + [70.0])), self.settings, TODAY, 0.9)
        self.assertAlmostEqual(ev.discount, 0.30)
        self.assertEqual(ev.score, 30)

    def test_small_discount_scores_20(self):
        ev = evaluate(card(market=82.0, low=80.0, prices=history([100.0] * 20 + [82.0])), self.settings, TODAY, 0.9)
        self.assertEqual(ev.score, 20)

    def test_tier1_by_keyword(self):
        ev = evaluate(card(name="Shanks (Championship 2026) [Top 8]"), self.settings, TODAY, 0.9)
        self.assertTrue(ev.tier1)
        self.assertEqual(ev.score, 15)

    def test_target_price_in_euro(self):
        watch = WatchItem(name="x", product_id=1, target_eur=100.0)
        hit = evaluate(card(market=110.0), self.settings, TODAY, 0.9, watch=watch)   # 99 € <= 100 €
        miss = evaluate(card(market=120.0), self.settings, TODAY, 0.9, watch=watch)  # 108 € > 100 €
        self.assertTrue(hit.target_hit)
        self.assertEqual(hit.score, 40)
        self.assertFalse(miss.target_hit)

    def test_listing_below_market(self):
        ev = evaluate(card(market=100.0, low=80.0), self.settings, TODAY, 0.9)
        self.assertEqual(ev.score, 10)

    def test_spike_penalty_and_warning(self):
        prices = history([100.0] * 13 + [100.0, 110.0, 120.0, 130.0, 135.0, 140.0, 140.0, 140.0])
        ev = evaluate(card(name="Shanks (Championship 2026)", market=140.0, low=138.0, prices=prices),
                      self.settings, TODAY, 0.9)
        self.assertGreaterEqual(ev.change7, 0.30)
        self.assertEqual(ev.score, 0)  # 15 for tier1 - 30 for spike, clamped at 0
        self.assertTrue(any("Preissprung" in w for w in ev.warnings))

    def test_reprint_is_buy_stop(self):
        settings = Settings(reprint_numbers=["p-101"])
        ev = evaluate(card(market=70.0, prices=history([100.0] * 20 + [70.0])), settings, TODAY, 0.9)
        self.assertTrue(ev.stop)
        self.assertEqual(ev.score, 0)

    def test_catalyst_window(self):
        settings = Settings(catalysts=[Catalyst("Film", (TODAY + timedelta(days=45)).isoformat(), ["Garp"])])
        hit = evaluate(card(name="Monkey.D.Garp (Manga)"), settings, TODAY, 0.9)
        miss = evaluate(card(name="Nami"), settings, TODAY, 0.9)
        self.assertIn("Film in 45 Tagen", hit.reasons)
        self.assertEqual(miss.score, 0)

    def test_watch_item_matching(self):
        by_number = WatchItem(name="Shanks", number="op01-120", name_contains="manga")
        self.assertTrue(by_number.matches({"product_id": 5, "number": "OP01-120", "name": "Shanks (Manga)"}))
        self.assertFalse(by_number.matches({"product_id": 5, "number": "OP01-120", "name": "Shanks"}))
        self.assertFalse(WatchItem(name="empty").matches({"product_id": 5, "number": "X", "name": "Y"}))


if __name__ == "__main__":
    unittest.main()

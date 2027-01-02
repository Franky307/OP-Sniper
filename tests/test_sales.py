"""Only real sales count as a price. Until 0.26 an asking price stood in for a missing market price: Luffy OP15-119 got a
buy price of 12,754 EUR from a single offer in the USA, while the card cost 2,900 EUR on Cardmarket."""
import unittest
from datetime import date, timedelta

from opsniper import checks, db, engine, features, outcomes, plan, priority, prize, products
from opsniper.config import Purchase, Settings, WatchItem

TODAY = date(2027, 1, 1)
DAY = TODAY.isoformat()
NEVER, RARE, TRADED, CONTENT = 1, 2, 3, 4  # never sold, last sold 40 days ago, sold every day, content of a product


class SalesTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.upsert_group(self.conn, {"groupId": 1, "name": "One Piece Promotion Cards", "abbreviation": "PR",
                                    "publishedOn": "2022-09-30T00:00:00", "modifiedOn": "x"})
        self.card(9, "Old Card", "OP01-001", 200, lambda ago: (10.0, 11.0))  # start of the data
        self.card(NEVER, "Luffy (CS26-27 Regionals Season 2) [Top 8]", "OP15-119", 40, lambda ago: (None, 15000.0))
        self.card(RARE, "Zoro (CS26-27 Regionals Season 2) [Top 16]", "OP09-076", 80,
                  lambda ago: (100.0 if ago >= 40 else None, 800.0))
        self.card(TRADED, "Nami (CS26-27 Regionals Season 2) [Top 32]", "P-112", 80, lambda ago: (50.0 + ago % 3, 60.0))
        self.card(CONTENT, "Koby (Premium Card Collection -Best Selection Vol. 9-)", "P-009", 30, lambda ago: (None, 900.0))
        self.conn.commit()
        self.settings = Settings()

    def card(self, pid, name, number, days, price):
        db.upsert_product(self.conn, {"product_id": pid, "group_id": 1, "name": name, "clean_name": name, "number": number,
                                      "rarity": "PR", "url": None, "image_url": None})
        for ago in range(days):
            market, ask = price(ago)
            db.insert_price(self.conn, (TODAY - timedelta(days=ago)).isoformat(),
                            {"productId": pid, "marketPrice": market, "lowPrice": ask, "midPrice": ask, "subTypeName": "Foil"})

    def plans(self):
        cards, _ = prize.radar(self.conn, [], prize.PrizeSettings(), DAY)
        plans = plan.card_plans(self.conn, cards, [], {}, 0.9, 0.3, plan.PlanSettings(), today=DAY)
        return plans, {p["product_id"]: p for tier in plans.values() for p in tier}

    def test_snapshot_keeps_sale_and_offer_apart(self):
        cards = {s.product_id: s for s in engine.load_snapshots(self.conn, DAY)}
        self.assertEqual((cards[NEVER].market_usd, cards[NEVER].ask_usd, cards[NEVER].history), (None, 15000.0, []))
        self.assertEqual((cards[RARE].market_usd, cards[RARE].sold_on, cards[RARE].ask_usd),
                         (100.0, (TODAY - timedelta(days=40)).isoformat(), 800.0))
        self.assertEqual((cards[TRADED].market_usd, cards[TRADED].sold_on, cards[TRADED].ask_usd), (50.0, None, None))

    def test_no_signals_without_a_current_sale(self):
        watch = [WatchItem(name="Zoro", product_id=RARE, target_eur=500.0)]
        analysis = engine.analyse(self.conn, self.settings, watch, DAY, 0.9)
        self.assertFalse(analysis.watch[0].target_hit)
        self.assertIn("Kein aktueller Marktpreis", analysis.watch[0].warnings)
        self.assertFalse({NEVER, RARE} & {e.card.product_id for e in analysis.scanner + analysis.spikes + analysis.biggest_drops})
        cards, _ = prize.radar(self.conn, [], prize.PrizeSettings(), DAY)
        self.assertEqual({c.product_id for c in cards}, {NEVER, RARE, TRADED})  # still listed
        self.assertFalse(any(c.buy_signal for c in cards))

    def test_buy_price_only_from_sales(self):
        _, by_id = self.plans()
        never, rare = by_id[NEVER], by_id[RARE]
        self.assertEqual((never["price_now_eur"], never["target_eur"], never["ask_eur"]), (None, None, 13500.0))
        self.assertIn("Kein Verkauf bekannt", never["analysis"]["reasons"][0])
        self.assertNotIn("Zielpreis", never["timing"]["why"])
        self.assertEqual((rare["price_now_eur"], rare["target_eur"], rare["analysis"]["action"]), (90.0, 81.0, "watch"))
        self.assertIn("verkauft am 22.11.", rare["price_source"])
        self.assertIn("Zuletzt am 22.11.2026 für 90 € verkauft", rare["analysis"]["reasons"][0])

    def test_checked_price_is_no_bargain_against_an_offer(self):
        plans, _ = self.plans()
        saved = {f"c{NEVER}": {"on": DAY, "price_eur": 2900.0, "none": False, "graded": [], "product_id": NEVER}}
        out = priority.build({"plans": plans}, {}, [], [], DAY, priority.PrioritySettings(), checks.English(saved, {}, DAY))
        entry = out["decisions"][f"c{NEVER}"]
        self.assertEqual((entry["price"], entry["target"], entry["action"]), (2900.0, None, "watch"))
        self.assertFalse([r for r in entry["reasons"] if "unter dem Kaufpreis" in r])

    def test_own_purchase_keeps_the_last_sale_price(self):
        bought = [Purchase(name="Zoro", product_id=RARE, sub_type="Foil", price_eur=80.0, date="2026-10-20")]
        status = outcomes.purchase_status(self.conn, bought, 0.9, DAY)[0]
        self.assertAlmostEqual(status.value_eur, 90.0)
        self.assertFalse(status.sell_signal)  # the offer for 800 is no reason to sell

    def test_content_value_and_training_ignore_offers(self):
        collections, _, _ = products.analyse(self.conn, products.ProductSettings(), DAY)
        box = next(c for c in collections if "Vol. 9" in c.label)
        self.assertEqual((box.cards, box.value_usd, box.ratio), (0, 0, None))
        series = {s.product_id: s for s in features.load_series(self.conn, min_price=30.0)}
        self.assertEqual(set(series), {RARE, TRADED})
        self.assertEqual(max(series[RARE].prices), 100.0)


if __name__ == "__main__":
    unittest.main()

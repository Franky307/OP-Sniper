import json
import tempfile
import unittest
from pathlib import Path

from opsniper import plan, priority, purchases_app

TODAY = "2026-12-14"


def card(pid, kind="prize", tier="must", price=50.0, target=60.0, action="buy", timing=None, **extra):
    pl = {"product_id": pid, "kind": kind, "tier": tier, "title": f"Card {pid}", "tcg_name": f"Card {pid}",
          "price_now_eur": price, "target_eur": target, "reference_eur": target / 0.9 if target else None,
          "below_market": extra.pop("below_market", 0.1), "status": "buy" if action == "buy" else "watch",
          "stars": extra.pop("stars", 3), "timing": timing or {"when": "Jetzt", "date": None},
          "analysis": {"action": action, "potential": extra.pop("potential", 50), "change30": extra.pop("change30", 0)}}
    pl.update(extra)
    return pl


def daily(must=(), nice=(), promos=(), display_plans=(), purchases=()):
    return {"plans": {"must": list(must), "nice": list(nice)}, "promos": list(promos),
            "display_plans": list(display_plans), "purchases": list(purchases)}


def run(d, displays=None, releases=None, app_purchases=(), **settings):
    return priority.build(d, displays, {"releases": list(releases or [])}, list(app_purchases), TODAY,
                          priority.PrioritySettings(**settings))


class TierRuleTests(unittest.TestCase):
    def test_big_and_small_tournaments(self):
        s = plan.PlanSettings()
        self.assertEqual(plan.prize_tier("Top 64", "Regionals 26-27 Season 2", True, s), "must")
        self.assertEqual(plan.prize_tier("Finalist", "Championship 26-27 Finals", True, s), "must")
        self.assertEqual(plan.prize_tier("Top 64", "Treasure Cup Dezember 2026", True, s), "must")
        self.assertEqual(plan.prize_tier("Store-Sieger", "OP16 Release Event Winner", True, s), "must")
        self.assertEqual(plan.prize_tier("Top 16", "Store Championship Top 16", True, s), "nice")
        self.assertEqual(plan.prize_tier("Finalist", "Pirates Party Finalist", True, s), "nice")
        self.assertEqual(plan.prize_tier("Champion", "Regionals 24-25", False, s), "nice")  # older card
        self.assertEqual(plan.event_size("Store Championship"), "small")
        self.assertEqual(plan.event_size("CS 26-27 Top Player Pack"), "big")


class CategoryTests(unittest.TestCase):
    def test_order_of_categories_follows_franky(self):
        s = priority.PrioritySettings()
        prize = priority.category({"kind": "prize", "tier": "must"}, s)
        anniversary = priority.category({"kind": "premium", "tier": "must", "name": "4th Anniversary Set"}, s)
        dip = priority.category({"kind": "chase", "tier": "nice", "dip": 0.3}, s)
        display = priority.category({"kind": "display", "tier": "must"}, s)
        self.assertEqual([prize, anniversary, dip, display], ["prize", "premium", "dip", "display"])
        order = [priority.CATEGORY_BASE[c] for c in ("prize", "premium", "dip", "display", "other")]
        self.assertEqual(order, sorted(order, reverse=True))
        # a chase card that only dipped a little is no "fell strongly"
        self.assertEqual(priority.category({"kind": "chase", "tier": "nice", "dip": 0.12}, s), "other")
        # an older champion card that fell 30 % in 30 days is
        self.assertEqual(priority.category({"kind": "prize", "tier": "nice", "placement": "Champion",
                                            "change30": -0.3}, s), "dip")

    def test_anniversary_gets_eight_more(self):
        today = TODAY
        base = {"kind": "premium", "tier": "must", "price": None, "target": None, "action": "watch"}
        plain, _ = priority.score({**base, "name": "Premium Card Collection"}, "premium", today, None)
        anniv, reasons = priority.score({**base, "name": "Japanese 4th Anniversary Set"}, "premium", today, None)
        self.assertEqual(anniv - plain, 8)
        self.assertTrue(any("Anniversary" in r for r in reasons))


class DecisionTests(unittest.TestCase):
    def test_now_watch_and_sorting(self):
        d = daily(must=[
            card(1, price=50, target=60),                                                   # buy now
            card(2, price=70, target=60, action="watch",
                 timing={"when": "Ab 05.01.2027", "date": "2027-01-05"}),                  # distribution running
            card(3, price=64, target=60, action="offer"),                                   # offer today
            card(4, price=70, target=60, action="skip"),                                    # reprint: hidden
        ], nice=[card(5, kind="art", tier="nice", price=70, target=60, action="watch")])   # just a list entry
        result = run(d)
        self.assertEqual(result["now"], ["c1"])
        self.assertEqual(result["watch"], ["c3", "c2"])  # by buying date
        dec = result["decisions"]
        self.assertEqual(dec["c2"]["buy_from"], "2027-01-05")
        self.assertEqual(dec["c4"]["state"], "hidden")
        self.assertEqual(dec["c5"]["state"], "list")
        self.assertTrue(dec["c1"]["reasons"][0].startswith("Turnierkarte in der Kaufphase"))

    def test_prize_before_premium_before_dip_before_display(self):
        d = daily(must=[card(1, price=50, target=55, stars=2)],
                  nice=[card(2, kind="chase", tier="nice", price=50, target=55, below_market=0.3)],
                  promos=[{"name": "Premium Card Collection X", "kind": "premium", "tier": "must", "low_eur": 50,
                           "target_eur": 55, "analysis": {"action": "buy", "potential": 50}, "timing": {}}],
                  display_plans=[{"name": "OP-11 Box", "code": "OP11", "release": "2024-01-01", "analysis": {}}])
        displays = {"cm_shipping_eur": 8, "displays": [{"name": "OP-11 Box", "cm_low_eur": 40, "target_eur": 55}]}
        result = run(d, displays)
        self.assertEqual(result["now"], ["c1", "pPremium Card Collection X", "c2", "dOP-11 Box"])

    def test_cap_and_budget_move_the_rest_to_watch(self):
        d = daily(must=[card(i, price=100, target=120) for i in range(1, 6)])
        capped = run(d, now_max=3)
        self.assertEqual(len(capped["now"]), 3)
        moved = [capped["decisions"][k] for k in capped["watch"]]
        self.assertTrue(all("besten 3" in x["note"] for x in moved))
        spent = [{"bought_on": "2026-12-02", "paid_eur": 150, "name": "Bought before"}]
        budget = run(daily(must=d["plans"]["must"], purchases=spent), budget_month_eur=400)
        self.assertEqual(len(budget["now"]), 2)  # 400 - 150 = 250 left: two cards for 100
        self.assertEqual(budget["budget"]["left_eur"], 250)
        self.assertIn("Monatsbudget", budget["decisions"][budget["watch"][0]]["note"])

    def test_bought_items_disappear(self):
        d = daily(must=[card(1), card(2)])
        result = run(d, app_purchases=[{"id": "a", "key": "c1", "product_id": 1, "bought_on": TODAY, "paid_eur": 50}])
        self.assertEqual(result["now"], ["c2"])
        self.assertEqual(result["decisions"]["c1"]["state"], "owned")
        self.assertEqual(result["budget"]["spent_eur"], 50)

    def test_purchase_counted_once_when_daily_run_already_has_it(self):
        d = daily(must=[card(1)], purchases=[{"id": "a", "product_id": 1, "bought_on": TODAY, "paid_eur": 50}])
        result = run(d, app_purchases=[{"id": "a", "key": "c1", "product_id": 1, "bought_on": TODAY, "paid_eur": 50}])
        self.assertEqual(result["budget"]["spent_eur"], 50)

    def test_us_presale_is_no_preorder_but_eu_shop_is(self):
        releases = [{"name": "Gift Collection 2027", "kind": "Premium", "status": "preorder", "lowest_eur": 90,
                     "release": "2027-03-01", "shops": []},
                    {"name": "Premium Card Collection Z", "kind": "Premium", "status": "preorder", "release": "2027-02-01",
                     "shops": [{"name": "Shop", "price_eur": 30, "url": "https://shop"}]},
                    {"name": "Anniversary Set Y", "kind": "Premium", "status": "announced", "release": "2027-07-02",
                     "preorder_start": "2027-01-10"},
                    {"name": "BCG Fest", "kind": "Event", "status": "event", "release": "2027-01-15"}]
        result = run(daily(), releases=releases)
        dec = result["decisions"]
        self.assertEqual(result["now"], ["rPremium Card Collection Z"])
        self.assertIn("USA", dec["rGift Collection 2027"]["when"])
        self.assertEqual(dec["rAnniversary Set Y"]["buy_from"], "2027-01-10")
        self.assertNotIn("rBCG Fest", dec)

    def test_display_uses_live_prices_and_release(self):
        d = daily(display_plans=[{"name": "EB-06 East Blue", "code": "EB06", "release": "2027-01-29", "analysis": {}},
                                 {"name": "OP-13 Box", "code": "OP13", "release": "2025-11-07", "analysis": {}}])
        displays = {"cm_shipping_eur": 8, "displays": [
            {"name": "OP-13 Box", "cm_low_eur": 300, "target_eur": 260, "limit_eur": 250, "ebay_cheapest_eur": 240}]}
        releases = [{"name": "Extra Booster -EAST BLUE- [EB-06]", "kind": "Booster", "status": "announced"}]
        result = run(d, displays, releases)
        dec = result["decisions"]
        self.assertEqual(result["now"], ["dOP-13 Box"])  # eBay under the limit
        self.assertEqual(dec["dEB-06 East Blue"]["buy_from"], "2027-02-19")  # 3 weeks after release
        self.assertNotIn("rExtra Booster -EAST BLUE- [EB-06]", dec)  # shown with the display

    def test_display_takes_the_release_with_code_and_shops(self):
        d = daily(display_plans=[{"name": "EB-06 East Blue", "code": "EB06", "set_name": "East Blue",
                                  "release": "2027-01-29", "analysis": {}}])
        releases = [{"name": "Extra Booster: East Blue Pack", "kind": "Booster", "status": "preorder", "lowest_eur": 27.9},
                    {"name": "Extra Booster -EAST BLUE- [EB-06]", "kind": "Booster", "status": "preorder",
                     "lowest_eur": 132.0, "shops": [{"name": "Laden", "url": "https://x", "price_eur": 132.0}]}]
        result = run(d, {"displays": []}, releases)
        dec = result["decisions"]
        self.assertEqual(result["now"], ["dEB-06 East Blue"])  # real pre-order at a shop
        self.assertEqual(dec["dEB-06 East Blue"]["price"], 132.0)
        self.assertFalse(any(k.startswith("r") for k in dec))  # neither the pack nor the calendar entry twice
        found = priority.releases_for("EB06", "East Blue", "EB-06 East Blue", releases)
        self.assertEqual(found[0]["name"], "Extra Booster -EAST BLUE- [EB-06]")

    def test_other_displays_are_nice_to_have_with_fresh_cardmarket_prices(self):
        d = daily(display_plans=[{"name": "OP-02 Paramount War", "code": "OP02", "tier": "nice",
                                  "cm_name": "Paramount War Booster Box", "cm_low_eur": 300.0, "cm_trend_eur": 350.0,
                                  "target_eur": 297.5, "discount": 0.15, "release": "2023-03-10", "analysis": {}}])
        boxes = {"cm_shipping_eur": 8, "displays": [],
                 "boxes": [{"name": "Paramount War Booster Box", "low_eur": 280.0, "trend_eur": 350.0}]}
        dec = run(d, boxes, [])["decisions"]["dOP-02 Paramount War"]
        self.assertEqual(dec["tier"], "nice")
        self.assertEqual(dec["price"], 288.0)  # 280 + 8 shipping, the newer price from the display run
        self.assertEqual((dec["state"], dec["target"]), ("now", 297.5))  # below 350 × 0.85 = 297.50
        self.assertEqual(dec["category"], "other")  # Must-have displays come first

    def test_urgency_raises_priority(self):
        early = card(1, timing={"when": "Jetzt bis 16.12.2026", "date": "2026-12-16"})
        late = card(2, timing={"when": "Jetzt bis 30.01.2027", "date": "2027-01-30"})
        result = run(daily(must=[late, early]))
        dec = result["decisions"]
        self.assertEqual(dec["c1"]["priority"] - dec["c2"]["priority"], 6)
        self.assertEqual(result["now"], ["c1", "c2"])


class AppPurchaseTests(unittest.TestCase):
    def test_load_ignores_broken_entries_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "purchases-app.json"
            path.write_text(json.dumps({"version": 1, "purchases": [
                {"id": "x", "key": "c1", "product_id": 1, "name": "A", "date": "2026-12-14", "price_eur": 40,
                 "quantity": 2},
                {"key": "dBox", "name": "Box", "date": "2026-12-13", "price_eur": "120.5"},
                {"key": "bad", "date": "kaputt", "price_eur": 1},
                {"key": "bad2", "date": "2026-12-01", "price_eur": "x"}]}), encoding="utf-8")
            rows = purchases_app.load(path)
            self.assertEqual([r["paid_eur"] for r in rows], [80.0, 120.5])
            self.assertIsNone(rows[1]["product_id"])
            self.assertEqual(purchases_app.to_purchases(rows)[0].key, "c1")
            path.write_text("{kaputt", encoding="utf-8")
            self.assertEqual(purchases_app.load(path), [])


class NewsTests(unittest.TestCase):
    def test_new_means_not_in_the_list_for_two_weeks(self):
        listed = run(daily(must=[card(1), card(2, price=40.0)]))
        fresh, seen = priority.news(listed, {"c1": "2026-11-20", "c2": "2026-12-08", "c9": "2026-12-10"}, TODAY)
        self.assertEqual([d["key"] for d in fresh], ["c1"])
        self.assertEqual(seen, {"c1": TODAY, "c2": TODAY, "c9": "2026-12-10"})
        self.assertEqual(priority.news(listed, seen, TODAY)[0], [])

    def test_own_must_have_comes_first_even_if_others_rank_higher(self):
        listed = run(daily(must=[card(i) for i in range(1, 12)] + [card(50, kind="own", stars=None)]))
        self.assertNotIn("c50", listed["now"])
        fresh, seen = priority.news(listed, {}, TODAY)
        self.assertEqual((fresh[0]["key"], len(fresh)), ("c50", 11))
        self.assertIn("c50", seen)

    def test_sales_and_preorders_have_their_own_messages(self):
        listed = run(daily(purchases=[{"product_id": 5, "name": "Shanks", "sell_signal": True, "value_eur": 90.0}]),
                     releases=[{"name": "OP-20 Display", "kind": "Display", "status": "preorder", "release": "2027-03-01",
                                "shops": [{"name": "Shop"}], "lowest_eur": 130.0}])
        self.assertEqual(len(listed["now"]), 2)
        self.assertEqual(priority.news(listed, {}, TODAY)[0], [])


if __name__ == "__main__":
    unittest.main()

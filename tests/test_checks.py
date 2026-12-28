import json
import tempfile
import unittest
from pathlib import Path

from opsniper import checks, priority

TODAY = "2026-12-28"


def card(pid, price, target, action="buy", tier="must", kind="prize", ref=None):
    return {"product_id": pid, "kind": kind, "tier": tier, "title": f"Card {pid}", "tcg_name": f"Card {pid}",
            "price_now_eur": price, "target_eur": target, "reference_eur": ref or round(target / 0.9, 2), "below_market": 0.1,
            "stars": 3, "timing": {"when": "Jetzt", "date": None},
            "analysis": {"action": action, "potential": 50, "change30": 0}}


def daily(must=(), nice=(), promos=(), display_plans=()):
    return {"plans": {"must": list(must), "nice": list(nice)}, "promos": list(promos), "display_plans": list(display_plans)}


def check(price=None, on="2026-12-27", pid=None, none=False, graded=()):
    return {"on": on, "price_eur": price, "none": none, "product_id": pid, "graded": list(graded)}


class LoadTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cm-check.json"
            path.write_text(text, encoding="utf-8")
            return checks.load(path)

    def test_reads_only_what_makes_sense(self):
        got = self.load(json.dumps({"version": 1, "checks": {
            "c1": {"on": "2026-12-28", "price_eur": 24.9, "offers": 12, "product_id": 1,
                   "graded": [{"grader": "PSA", "grade": "10", "price_eur": 120}, {"grader": "", "price_eur": 5}, "x"]},
            "c2": {"on": "gestern", "price_eur": 5}, "c3": "kaputt", "c4": {"on": "2026-12-28", "none": True}}}))
        self.assertEqual(sorted(got), ["c1", "c4"])
        self.assertEqual(got["c1"]["price_eur"], 24.9)
        self.assertEqual([g["grader"] for g in got["c1"]["graded"]], ["PSA"])
        self.assertTrue(got["c4"]["none"])

    def test_broken_or_missing_file_never_stops_the_build(self):
        self.assertEqual(self.load("{kaputt"), {})
        self.assertEqual(self.load("[1, 2]"), {})
        self.assertEqual(checks.load("/gibt/es/nicht.json"), {})


class PlanTests(unittest.TestCase):
    def plan(self, d, checked=None, offers=None, displays=None):
        english = checks.English(checked, offers, TODAY)
        return priority.build(d, displays, {}, [], TODAY, priority.PrioritySettings(), english)

    def test_checked_price_decides(self):
        d = daily([card(1, 40.0, 50.0), card(2, 90.0, 50.0, "watch"), card(3, 40.0, 50.0, "wait_fall"), card(4, 40.0, 50.0)])
        out = self.plan(d, {"c1": check(70.0), "c2": check(45.0), "c3": check(45.0), "c4": check(none=True)})
        self.assertEqual(out["now"], ["c2"])  # dearer than thought, cheap enough, still falling, no English offer
        self.assertEqual(out["decisions"]["c1"]["price"], 70.0)
        self.assertIn("Englisch geprüft am 27.12.", out["decisions"]["c1"]["english"])
        self.assertIsNone(out["decisions"]["c4"]["price"])

    def test_old_checks_do_not_count(self):
        out = self.plan(daily([card(1, 40.0, 50.0)]), {"c1": check(70.0, on="2026-12-15")})
        self.assertEqual(out["now"], ["c1"])

    def test_far_too_cheap_is_checked_first(self):
        out = self.plan(daily([card(1, 90.0, 50.0, "watch")]), {"c1": check(10.0)})
        self.assertEqual((out["now"], out["decisions"]["c1"]["when"]), ([], "Angebot genau prüfen"))

    def test_ebay_only_when_it_is_cheaper(self):
        d = daily([card(1, 60.0, 50.0, "watch"), card(2, 40.0, 50.0)])
        offers = {"raw": {"1": {"price_eur": 48.0, "checked_at": "2026-12-28T06:50:00+00:00"},
                          "2": {"price_eur": 65.0, "checked_at": "2026-12-28T06:50:00+00:00"}}}
        out = self.plan(d, None, offers)
        self.assertEqual(sorted(out["now"]), ["c1", "c2"])
        self.assertEqual((out["decisions"]["c1"]["price"], out["decisions"]["c2"]["price"]), (48.0, 40.0))
        old = {"raw": {"1": {"price_eur": 48.0, "checked_at": "2026-12-20T06:50:00+00:00"}}}
        self.assertEqual(self.plan(d, None, old)["now"], ["c2"])

    def test_display_far_below_trend_is_checked_first(self):
        plans = [{"name": "OP-13", "tier": "must", "timing": {}}]
        displays = {"cm_shipping_eur": 8, "displays": [{"name": "OP-13", "cm_low_eur": 100.0, "cm_trend_eur": 200.0, "target_eur": 170.0}]}
        out = self.plan(daily(display_plans=plans), None, None, displays)
        self.assertEqual((out["now"], out["decisions"]["dOP-13"]["when"]), ([], "Angebot genau prüfen"))
        out = self.plan(daily(display_plans=plans), {"dOP-13": check(100.0)}, None, displays)  # comments read: complete
        self.assertEqual(out["now"], ["dOP-13"])

    def test_display_with_checked_comments(self):
        plans = [{"name": "OP-13", "tier": "must", "timing": {}}]
        displays = {"cm_shipping_eur": 8, "displays": [{"name": "OP-13", "cm_low_eur": 100.0, "target_eur": 170.0}]}
        self.assertEqual(self.plan(daily(display_plans=plans), None, None, displays)["now"], ["dOP-13"])
        out = self.plan(daily(display_plans=plans), {"dOP-13": check(189.0)}, None, displays)  # the 100 EUR box was empty
        self.assertEqual((out["now"], out["decisions"]["dOP-13"]["price"]), ([], 197.0))

    def test_graded_cards(self):
        d = daily([card(1, 90.0, 80.0, "watch", ref=100.0)])
        graded = [{"grader": "PSA", "grade": "10", "label": "", "price_eur": 105.0, "on": "2026-12-28"},
                  {"grader": "BGS", "grade": "10", "label": "Black Label", "price_eur": 900.0, "on": "2026-12-28"}]
        offers = {"graded": [{"product_id": 1, "grader": "PSA", "grade": "10", "label": "", "price_eur": 140.0,
                              "checked_at": "2026-12-28T06:50:00+00:00"},
                             {"product_id": 99, "grader": "PSA", "grade": "10", "label": "", "price_eur": 1.0,
                              "checked_at": "2026-12-28T06:50:00+00:00"}]}
        out = self.plan(d, {"c1": check(pid=1, graded=graded)}, offers)
        self.assertEqual(out["now"], ["g1:PSA 10"])  # a 10 for 5 % more than the ungraded card
        self.assertEqual(out["decisions"]["g1:PSA 10"]["price"], 105.0)
        self.assertEqual(out["decisions"]["g1:PSA 10"]["category"], "graded")
        self.assertEqual(out["decisions"]["g1:BGS 10 Black Label"]["state"], "list")
        self.assertEqual(out["decisions"]["c1"]["state"], "watch")  # a check with graded offers only changes no price

    def test_no_alert_when_the_checked_price_is_too_high(self):
        from types import SimpleNamespace
        from opsniper import cli
        plans = {i: {"price_source": "TCGplayer", "price_now_eur": 40.0, "target_eur": 50.0} for i in (1, 2, 3)}
        english = checks.English({"c1": check(70.0), "c2": check(45.0)}, None, TODAY)
        analysis = SimpleNamespace(extra={"plans": plans, "english": english})
        self.assertEqual([cli._dearer_in_europe(analysis, i) for i in (1, 2, 3)], [True, False, False])


if __name__ == "__main__":
    unittest.main()

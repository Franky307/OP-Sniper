import json
import unittest
from datetime import datetime, timedelta, timezone

from opsniper import displays, ebay, offers, offertext

NOW = datetime(2026, 12, 28, 18, 0, tzinfo=timezone.utc)
FIELDS = ["id", "name", "code", "rarity", "set", "now_eur", "ref_eur", "low90_eur", "cm_name", "release"]


def index(*cards):
    return {"fields": FIELDS, "cards": [[i, name, code, "", group, ref, ref, None, "", None]
                                        for i, name, code, group, ref in cards]}


INDEX = index((1, "Shanks (Alternate Art)", "OP09-001", "OP09", 50.0), (2, "Shanks", "OP09-001", "OP09", 6.0),
              (3, "Shanks (Manga)", "OP09-001", "OP09", 900.0), (4, "Luffy (Winner Pack 2026 Vol. 2)", "P-106", "OP-PR", 16.0),
              (5, "Luffy (CS 26-27 Celebration Pack)", "P-106", "OP-PR", 180.0),
              (6, "Silvers Rayleigh (Parallel)", "OP08-118", "OP08", 60.0))


def plan(pid, name, code, ref, target, tier="must", action="watch"):
    return {"product_id": pid, "tcg_name": name, "code": code, "reference_eur": ref, "target_eur": target, "tier": tier,
            "analysis": {"action": action}}


DAILY = {"plans": {"must": [plan(1, "Shanks (Alternate Art)", "OP09-001", 50.0, 45.0)],
                   "nice": [plan(3, "Shanks (Manga)", "OP09-001", 900.0, 800.0, "nice")]},
         "promos": [{"name": "Premium Card Collection - Best Selection Vol.3", "tier": "must", "tcg_product_id": 90,
                     "trend_eur": 60.0, "target_eur": 54.0, "analysis": {"action": "watch"}},
                    {"name": "Learn Together Deck Set", "tier": "nice", "tcg_product_id": 91, "trend_eur": 20.0}]}


def summary(item_id, title, price, shipping=2.0):
    return {"itemId": item_id, "title": title, "itemWebUrl": f"https://www.ebay.de/itm/{item_id}",
            "price": {"value": f"{price:.2f}", "currency": "EUR"}, "buyingOptions": ["FIXED_PRICE"],
            "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": f"{shipping:.2f}", "currency": "EUR"}}],
            "itemLocation": {"country": "DE"}, "seller": {"username": "secret-name", "feedbackScore": 100}}


def full(title, language="Englisch", description="", descriptors=(), **extra):
    return {"title": title, "description": f"<p>{description}</p>",
            "localizedAspects": [{"name": "Sprache", "value": language}] if language else [],
            "conditionDescriptors": [{"name": n, "values": [{"content": c}]} for n, c in descriptors], **extra}


class FakeEbay:
    """Search results by kind and the full offers by item id."""

    def __init__(self):
        self.calls, self.raw, self.slabs, self.products, self.items, self.read = 0, [], [], [], {}, []

    def search_cards(self, query, graded=False, low_eur=None, high_eur=None, limit=100):
        self.calls += 1
        if graded:
            return self.slabs
        return [i for i in self.raw if low_eur <= float(i["price"]["value"]) <= high_eur]

    def search(self, query, buying, max_price, sort, limit=100, min_price_eur=0):
        self.calls += 1
        return [i for i in self.products if min_price_eur <= float(i["price"]["value"]) <= max_price]

    def item(self, item_id):
        self.calls += 1
        self.read.append(item_id)
        return self.items[item_id]


class VersionTests(unittest.TestCase):
    CARDS = offers.versions_by_code(INDEX)

    def test_titles_find_their_version_or_nothing(self):
        def pick(title, code="OP09-001"):
            return offers.assign(title, code, self.CARDS[code])
        self.assertEqual(pick("One Piece Shanks OP09-001 Alt Art English NM"), 1)
        self.assertEqual(pick("Shanks OP09 001 Parallel EN"), 1)
        self.assertEqual(pick("Shanks OP09-001 Leader Englisch"), 2)
        self.assertEqual(pick("Shanks OP09-001 Manga Super Alternate Art EN"), 3)
        self.assertIsNone(pick("Shanks OP09-001 SP Gold EN"))  # no such version known
        self.assertIsNone(pick("Shanks OP09-001 + Luffy OP05-119 EN"))  # two cards
        self.assertIsNone(pick("Shanks Alt Art EN"))  # no code
        self.assertEqual(pick("Luffy P-106 Winner Pack 2026 Vol.2 English", "P-106"), 4)
        self.assertEqual(pick("Luffy P-106 Celebration Pack EN", "P-106"), 5)
        self.assertIsNone(pick("Luffy P-106 Promo English", "P-106"))  # 16 or 180 EUR? not clear
        self.assertIsNone(pick("Luffy P-106 Winner Pack 2025 Vol.3 English", "P-106"))
        self.assertEqual(pick("Silvers Rayleigh OP08-118 Alternate Art EN", "OP08-118"), 6)

    def test_two_versions_with_very_different_prices_are_not_guessed(self):
        cards = [{"id": 1, "name": "Shanks (Parallel)", "price": 69.0}, {"id": 2, "name": "Shanks (Alternate Art)", "price": 12.0}]
        self.assertIsNone(offers.assign("Shanks OP01-120 Alt Art EN", "OP01-120", cards))
        cards[1]["price"] = 65.0
        self.assertEqual(offers.assign("Shanks OP01-120 Alt Art EN", "OP01-120", cards), 2)

    def test_codes(self):
        self.assertEqual(offers.card_codes("op05 119 / P-001, ST01-012"), {"OP05-119", "P-001", "ST01-012"})


class ItemTests(unittest.TestCase):
    def test_language_from_item_specifics_and_description(self):
        v = offertext.item_verdict(full("Shanks OP09-001 Alt Art", "Englisch"))
        self.assertEqual((v.language, v.usable), ("en", True))
        self.assertEqual(offertext.item_verdict(full("Shanks OP09-001 English", "Japanisch")).language, "mixed")
        self.assertEqual(offertext.item_verdict(full("Shanks OP09-001", "Deutsch")).language, "de")
        self.assertIsNone(offertext.item_verdict(full("Shanks OP09-001", None)).language)
        v = offertext.item_verdict(full("Display OP-13 English", description="Achtung: Es fehlen 2 Booster."), "sealed")
        self.assertEqual(v.issues, ["missing"])

    def test_grade_from_ebay_fields(self):
        fields = [("Professional Grader", "Professional Sports Authenticator (PSA)"), ("Grade", "10"), ("Certification Number", "81234567")]
        v = offertext.item_verdict(full("Luffy OP05-119 graded", descriptors=fields))
        self.assertEqual(v.graded.name, "PSA 10")
        fields = [("Professional Grader", "Beckett Grading Services (BGS)"), ("Grade", "10")]
        self.assertEqual(offertext.item_verdict(full("Luffy BGS Black Label", descriptors=fields)).graded.name, "BGS 10 Black Label")
        fields = [("Professional Grader", "PSA"), ("Grade", "9")]
        v = offertext.item_verdict(full("Luffy PSA 10", descriptors=fields))  # title and field differ
        self.assertEqual((v.graded, v.graded_unknown), (None, True))

    def test_worse_condition(self):
        v = offertext.item_verdict(full("Shanks OP09-001 English", descriptors=[("Card Condition", "Excellent")]))
        self.assertEqual(v.issues, ["condition"])
        v = offertext.item_verdict(full("Shanks OP09-001 English", descriptors=[("Card Condition", "Near mint or better")]))
        self.assertEqual(v.issues, [])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.ebay = FakeEbay()
        self.ebay.raw = [
            summary("a", "Shanks OP09-001 Alt Art Japanisch", 20.0),
            summary("b", "Shanks OP09-001 Alt Art", 30.0),  # description: Japanese
            summary("c", "Shanks OP09-001 Alternate Art English NM", 38.0),
            summary("d", "Shanks OP09-001 Alternate Art English", 41.0),
            summary("e", "Shanks OP09-001 Leader English", 25.0)]  # other version
        self.ebay.items = {"b": full("Shanks OP09-001 Alt Art", "Japanisch"), "c": full("Shanks", description="Kleiner Knick"),
                           "d": full("Shanks OP09-001 English", description="Direkt aus dem Booster gesleeved.")}

    def run_once(self, state=None, daily=DAILY, **settings):
        state = {} if state is None else state
        return offers.run(self.ebay, daily, INDEX, state, offers.OfferSettings(**settings), NOW), state

    def test_cheapest_offer_that_passes_every_check(self):
        payload, state = self.run_once()
        best = payload["raw"]["1"]
        self.assertEqual((best["price_eur"], best["offers"]), (43.0, 3))  # 41 + 2 shipping
        self.assertEqual([x["why"] for x in best["sorted_out"]], [["Japanisch"], ["beschädigt"]])
        self.assertIsNone(payload["raw"]["3"]["price_eur"])
        self.assertNotIn("secret-name", json.dumps([payload, state]))  # no seller data
        self.assertNotIn("item", best)
        # full offers are read once, not in every run
        read = len(self.ebay.read)
        self.run_once(state)
        self.assertEqual(len(self.ebay.read), read)

    def test_message_for_a_checked_offer_once(self):
        payload, state = self.run_once()
        texts = offers.messages(payload, DAILY, state)
        self.assertEqual(len(texts), 1)
        self.assertIn("43,00 € mit Versand, Kaufpreis 45,00 €", texts[0])
        self.assertEqual(offers.messages(payload, DAILY, state), [])
        falling = json.loads(json.dumps(DAILY))
        falling["plans"]["must"][0]["analysis"]["action"] = "wait_fall"
        self.assertEqual(offers.messages(payload, falling, {**state, "told": {}}), [])

    def test_premium_product_has_to_be_complete(self):
        self.ebay.products = [summary("p1", "One Piece Premium Card Collection Best Selection Vol. 3 English", 35.0),
                              summary("p2", "One Piece Premium Card Collection Best Selection Vol. 4 English OVP", 36.0),
                              summary("p3", "One Piece Premium Card Collection Best Selection Vol. 3 English OVP", 48.0)]
        self.ebay.items.update(p1=full("x", description="Die Karten fehlen, nur der Ordner"),
                               p3=full("One Piece Premium Card Collection", description="Neu, versiegelt und vollständig."))
        best = self.run_once()[0]["raw"]["90"]
        self.assertEqual((best["price_eur"], best["kind"]), (50.0, "sealed"))
        self.assertEqual(best["sorted_out"], [{"price_eur": 37.0, "why": ["unvollständig"]}])
        self.assertNotIn("91", self.run_once()[0]["raw"])  # nice-to-have products are not searched

    def test_graded_by_company_and_grade(self):
        psa = [("Professional Grader", "PSA"), ("Grade", "10")]
        self.ebay.slabs = [
            summary("g1", "Shanks OP09-001 Alt Art PSA 10 GEM MINT English", 110.0),
            summary("g2", "Shanks OP09-001 Alt Art PSA 10 English", 52.0),
            summary("g3", "Shanks OP09-001 Alt Art PSA 10 Japanese", 30.0),
            summary("g4", "Shanks OP09-001 Alt Art BGS 10 Black Label EN", 700.0),
            summary("g5", "Shanks OP09-001 PSA 10 EN", 20.0),  # base version: not in the lists
            summary("g6", "Shanks OP09-001 Alt Art PSA 10 candidate EN", 40.0)]
        self.ebay.items.update(g1=full("PSA 10", descriptors=psa), g2=full("PSA 10", descriptors=psa),
                               g4=full("BGS 10 Black Label"))
        payload, state = self.run_once()
        got = {(g["product_id"], g["grader"], g["grade"], g["label"]): (g["price_eur"], g["offers"]) for g in payload["graded"]}
        self.assertEqual(got, {(1, "PSA", "10", ""): (54.0, 2), (1, "BGS", "10", "Black Label"): (702.0, 1)})
        self.assertTrue(any("PSA 10" in t for t in offers.messages(payload, DAILY, state)))  # 54 EUR, ungraded 50 EUR

    def test_graded_buy_price(self):
        self.assertEqual(offers.graded_target("10", 100.0, None), 110.0)
        self.assertEqual(offers.graded_target("9", 100.0, None), 90.0)
        self.assertIsNone(offers.graded_target("7", 100.0, None))
        self.assertEqual(offers.graded_target("10", 100.0, 300.0), 255.0)

    def test_nice_to_have_once_a_day_and_call_limit(self):
        payload, state = self.run_once()
        self.assertEqual(payload["stats"]["checked"], 3)
        self.assertEqual(self.run_once(state)[0]["stats"]["checked"], 2)
        self.ebay.calls = 0
        payload, _ = self.run_once(max_calls=1)
        self.assertLessEqual(self.ebay.calls, 2)

    def test_stops_at_the_ebay_limit(self):
        def limit(*a, **k):
            raise ebay.EbayLimit("eBay-Suche fehlgeschlagen (429)")
        self.ebay.search_cards = limit
        payload, _ = self.run_once()
        self.assertTrue(payload["stats"]["limit"])
        self.assertEqual([r for r in payload["raw"].values() if r["kind"] == "card"], [])

    def test_old_results_disappear(self):
        _, state = self.run_once()
        later = NOW + timedelta(hours=40)
        self.ebay.search_cards = lambda *a, **k: (_ for _ in ()).throw(ebay.EbayError("kaputt"))
        payload = offers.run(self.ebay, DAILY, INDEX, state, offers.OfferSettings(), later)
        self.assertEqual({p for p, r in payload["raw"].items() if r["kind"] == "card"}, set())


class ClientTests(unittest.TestCase):
    def test_search_filters(self):
        client, urls = ebay.EbayClient("id", "secret"), []
        client._get = lambda url, what: urls.append(url) or {"itemSummaries": []}
        client.search_cards("one piece OP09-001", True, 10, 50)
        client.search_cards("one piece OP09-001")
        client.search("one piece op13 display", "AUCTION", 100.0, "endingSoonest")
        from urllib.parse import parse_qs, urlparse
        first, second, third = (parse_qs(urlparse(u).query) for u in urls)
        self.assertEqual(first["category_ids"], ["183454"])
        self.assertIn("conditionIds:{2750}", first["filter"][0])
        self.assertIn("price:[10.00..50.00],priceCurrency:EUR", first["filter"][0])
        self.assertIn("conditionIds:{4000}", second["filter"][0])
        self.assertNotIn("price:", second["filter"][0])
        self.assertEqual(third["filter"], ["buyingOptions:{AUCTION},conditions:{NEW},price:[0.00..100.00],priceCurrency:EUR"])
        client.item = ebay.EbayClient.item.__get__(client)
        client.item("v1|123|0")
        self.assertTrue(urls[-1].endswith("/item/v1%7C123%7C0"))


if __name__ == "__main__":
    unittest.main()

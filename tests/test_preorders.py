import unittest

from opsniper import preorders
from opsniper.preorders import PageCheck


def ld(availability, price="129.99"):
    return ('<html><script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
            f'"name":"EB-06 Display","offers":{{"@type":"Offer","price":"{price}","priceCurrency":"EUR",'
            f'"availability":"https://schema.org/{availability}"}}}}</script><body>Fußzeile: In den Warenkorb</body></html>')


class JudgeTest(unittest.TestCase):
    def test_structured_data_wins_over_footer_words(self):
        self.assertEqual(preorders.judge(ld("OutOfStock")).status, "closed")
        check = preorders.judge(ld("PreOrder"))
        self.assertEqual((check.status, check.price_eur, check.how), ("open", 129.99, "structured data"))
        self.assertEqual(preorders.judge(ld("InStock")).status, "open")

    def test_graph_and_german_price(self):
        page = ('<script type="application/ld+json">{"@graph":[{"@type":"Product","offers":[{"@type":"Offer",'
                '"price":"1.299,00","availability":"http://schema.org/PreOrder"}]}]}</script>')
        check = preorders.judge(page)
        self.assertEqual((check.status, check.price_eur), ("open", 1299.0))

    def test_button_text_fallback(self):
        self.assertEqual(preorders.judge("<button>Jetzt vorbestellen</button> 39,99 €").status, "open")
        self.assertEqual(preorders.judge("<span>Leider ausverkauft</span><button>In den Warenkorb</button>").status,
                         "closed")
        self.assertEqual(preorders.judge("<p>Bald mehr</p>").status, "unknown")

    def test_broken_json_is_ignored(self):
        page = '<script type="application/ld+json">{kaputt</script><button>Add to cart</button>'
        self.assertEqual(preorders.judge(page).status, "open")


class NoticeTest(unittest.TestCase):
    """Wording and page order as seen at the shops on 2026-12-15."""

    COMICPLANET = "<p>Benachrichtige mich, sobald der Artikel lieferbar ist.</p><button>Benachrichtigen</button>"

    def test_notify_form_beats_structured_data(self):
        check = preorders.judge(ld("InStock", "119.99") + self.COMICPLANET)
        self.assertEqual((check.status, check.how, check.price_eur), ("closed", "notice", 119.99))

    def test_orderable_page_stays_open(self):
        page = ld("InStock", "169.99") + "<p>Sofort verfügbar, Lieferzeit: 1-3 Werktage</p><button>In den Warenkorb</button>"
        self.assertEqual(preorders.judge(page).status, "open")
        # a help text about notifications is no "notify me" form
        faq = ld("InStock") + "<p>Du kannst dich bei ausverkauften Displays benachrichtigen lassen.</p>"
        self.assertEqual(preorders.judge(faq).status, "open")

    def test_related_products_give_neither_status_nor_price(self):
        related = ('<div><meta itemprop="price" content="17.00"><link itemprop="availability" '
                   'href="https://schema.org/InStock"></div>')
        main = '<meta itemprop="price" content="249.90">'
        form = "<p>Verfügbar ab: 02.07.2027</p><label>Benachrichtigen,\n wenn verfügbar</label><button>Benachrichtigung anfordern</button>"
        check = preorders.judge(main + form + related)
        self.assertEqual((check.status, check.how, check.price_eur), ("closed", "notice", 249.9))
        check = preorders.judge(main + '<button>In den Warenkorb</button>' + related)
        self.assertEqual((check.status, check.price_eur), ("open", 249.9))

    def test_price_of_related_json_ld_is_ignored(self):
        self.assertEqual(preorders.judge(ld("PreOrder", "119.99") + ld("InStock", "5.99")).price_eur, 119.99)

    def test_sale_start_text(self):
        self.assertEqual(preorders.judge(ld("InStock") + "<span>Verkauf startet bald</span>").status, "closed")

    def test_message_when_the_form_disappears(self):
        url = "https://a.example/op19"
        calendar = [{"name": "Booster Pack OP-19", "watch": [{"name": "Comicplanet", "url": url}]}]
        # state of the old version: the page was wrongly kept as "open"
        state = {"pages": {url: {"status": "open", "how": "structured data", "words": []}}, "shops": {}, "releases": {},
                 "reminded": {}, "started": "2026-12-15T16:30:00+00:00"}
        pages = [ld("InStock", "119.99") + self.COMICPLANET, ld("InStock", "119.99") + "<button>In den Warenkorb</button>"]
        corrected = preorders.check(calendar, [], state, fetch=lambda u: preorders.judge(pages[0]), today="2026-12-16")
        self.assertEqual((corrected.messages, state["pages"][url]["status"]), ([], "closed"))
        opened = preorders.check(calendar, [], state, fetch=lambda u: preorders.judge(pages[1]), today="2026-12-16")
        self.assertEqual(len(opened.messages), 1)
        self.assertIn("Vorbestellung offen: Booster Pack OP-19", opened.messages[0])
        self.assertIn("119,99 €", opened.messages[0])
        again = preorders.check(calendar, [], state, fetch=lambda u: preorders.judge(pages[1]), today="2026-12-16")
        self.assertEqual(again.messages, [])


class ShopifyTest(unittest.TestCase):
    def test_shop_answer_beats_notice(self):
        page = preorders.judge(ld("InStock") + "<p>Benachrichtigen, wenn verfügbar</p>")
        self.assertEqual(page.status, "closed")
        self.assertEqual(preorders.judge_shopify({"available": True}, page).status, "open")

    def test_shop_answer_wins(self):
        page = preorders.judge("<p>Coming Soon</p><button>Sold out</button>")
        self.assertEqual(page.status, "closed")
        result = preorders.judge_shopify({"available": True, "price": 2495}, page)
        self.assertEqual((result.status, result.how), ("open", "shop data"))
        self.assertTrue(preorders.opened({"status": "closed", "how": "shop data"}, result))
        self.assertIs(preorders.judge_shopify({"title": "x"}, page), page)

    def test_currency(self):
        page = ('<script type="application/ld+json">{"@type":"Product","offers":{"price":"24.95",'
                '"priceCurrency":"GBP","availability":"https://schema.org/PreOrder"}}</script>')
        check = preorders.judge(page)
        self.assertEqual((check.price_eur, check.currency), (24.95, "GBP"))
        self.assertEqual(preorders._money(24.95, "GBP"), "24,95 £")


class OpenedTest(unittest.TestCase):
    def test_button_text_needs_a_change(self):
        before = {"status": "open", "how": "button text", "words": ["in den warenkorb"]}
        same = PageCheck("open", None, "button text", ["in den warenkorb"])
        self.assertFalse(preorders.opened(before, same))  # footer word that was always there
        new_button = PageCheck("open", None, "button text", ["in den warenkorb", "vorbestellen"])
        self.assertTrue(preorders.opened(before, new_button))
        sold_out_gone = PageCheck("open", None, "button text", ["in den warenkorb"])
        self.assertTrue(preorders.opened({"status": "closed", "how": "button text",
                                          "words": ["ausverkauft", "in den warenkorb"]}, sold_out_gone))


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.calendar = [{"name": "Extra Booster EB-06", "watch": [{"name": "Shop A", "url": "https://a.example/eb06"}],
                          "shops": [{"name": "Shop B", "url": "https://b.example/eb06", "price_eur": 119.0}]}]
        self.pages = {"https://a.example/eb06": PageCheck("closed", 119.0, "structured data")}

    def fetch(self, url):
        return self.pages[url]

    def test_first_run_is_silent_then_reports_opening(self):
        state = preorders.load_state("/nonexistent/state.json")
        releases = [{"name": "Premium Card Collection vol.7", "status": "announced", "kind": "Premium"}]
        first = preorders.check(self.calendar, releases, state, fetch=self.fetch, today="2026-12-15")
        self.assertTrue(first.baseline)
        self.assertEqual(first.messages, [])
        self.assertEqual(state["pages"]["https://a.example/eb06"]["status"], "closed")

        again = preorders.check(self.calendar, releases, state, fetch=self.fetch, today="2026-12-15")
        self.assertEqual(again.messages, [])

        self.pages["https://a.example/eb06"] = PageCheck("open", 119.0, "structured data")
        self.calendar[0]["shops"].append({"name": "Shop C", "url": "https://c.example/eb06", "price_eur": 115.0})
        releases = [{"name": "Premium Card Collection vol.7", "status": "preorder", "kind": "Premium",
                     "release": "2026-12-25", "shops": [{"name": "Shop D", "url": "https://d.example", "price_eur": 30}]}]
        third = preorders.check(self.calendar, releases, state, fetch=self.fetch, today="2026-12-15")
        text = "\n".join(third.messages)
        self.assertEqual(len(third.messages), 3)
        self.assertIn("Vorbestellung offen: Extra Booster EB-06", text)
        self.assertIn("119,00 €", text)
        self.assertIn("Neu bestellbar", text)
        self.assertIn("Shop C", text)
        self.assertNotIn("Shop B", text)  # already known in the first run
        self.assertIn("Vorbestellung gestartet: Premium Card Collection vol.7", text)
        self.assertIn("25.12.2026", text)

        fourth = preorders.check(self.calendar, releases, state, fetch=self.fetch, today="2026-12-15")
        self.assertEqual(fourth.messages, [])  # every opening only once

    def test_error_keeps_last_state_and_reports_no_opening(self):
        state = preorders.load_state("/nonexistent/state.json")
        preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15")
        self.pages["https://a.example/eb06"] = PageCheck("error", how="HTTP 503")
        report = preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15")
        self.assertEqual(report.messages, [])
        self.assertEqual(state["pages"]["https://a.example/eb06"]["status"], "closed")
        self.assertEqual(state["pages"]["https://a.example/eb06"]["last_error"], "HTTP 503")

    def test_no_alert_after_errors_only(self):
        state = preorders.load_state("/nonexistent/state.json")
        self.pages["https://a.example/eb06"] = PageCheck("error", how="HTTP 503")
        preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15")
        preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15")
        self.pages["https://a.example/eb06"] = PageCheck("open", 119.0, "structured data")
        self.assertEqual(preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15").messages, [])

    def test_one_message_when_shop_and_release_change_together(self):
        state = preorders.load_state("/nonexistent/state.json")
        releases = [{"name": "Extra Booster EB-06", "status": "announced"}]
        preorders.check(self.calendar, releases, state, fetch=self.fetch, today="2026-12-15")
        self.calendar[0]["shops"].append({"name": "Shop C", "url": "https://c.example/eb06", "price_eur": 115.0})
        releases = [{"name": "Extra Booster EB-06", "status": "preorder"}]
        report = preorders.check(self.calendar, releases, state, fetch=self.fetch, today="2026-12-15")
        self.assertEqual(len(report.messages), 1)
        self.assertIn("Neu bestellbar", report.messages[0])

    def test_price_over_limit_is_flagged(self):
        self.calendar[0]["max_eur"] = 100
        state = preorders.load_state("/nonexistent/state.json")
        preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15")
        self.pages["https://a.example/eb06"] = PageCheck("open", 149.0, "structured data")
        report = preorders.check(self.calendar, [], state, fetch=self.fetch, today="2026-12-15")
        self.assertIn("über deiner Grenze", report.messages[0])

    def test_preorder_start_reminder_once(self):
        state = preorders.load_state("/nonexistent/state.json")
        releases = [{"name": "OP-15", "status": "announced", "preorder_start": "2026-12-20", "link": "https://x"}]
        preorders.check([], releases, state, fetch=self.fetch, today="2026-12-19")
        report = preorders.check([], releases, state, fetch=self.fetch, today="2026-12-20")
        self.assertEqual(len(report.messages), 1)
        self.assertIn("Heute startet die Vorbestellung: OP-15", report.messages[0])
        self.assertEqual(preorders.check([], releases, state, fetch=self.fetch, today="2026-12-20").messages, [])


class FetcherTest(unittest.TestCase):
    def test_never_reads_cardmarket_ebay_kleinanzeigen(self):
        fetcher = preorders.Fetcher(pause=0)
        for url in ("https://www.cardmarket.com/de/OnePiece/Products", "https://www.ebay.de/itm/1",
                    "https://www.kleinanzeigen.de/s-anzeige/1"):
            self.assertEqual(fetcher(url).status, "skipped")
        self.assertEqual(fetcher("ftp://x").status, "skipped")


if __name__ == "__main__":
    unittest.main()

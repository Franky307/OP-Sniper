import unittest
from datetime import date, timedelta
from pathlib import Path

from opsniper import db, prize

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 12)


def add_product(conn, pid, name, number):
    db.upsert_product(conn, {"product_id": pid, "group_id": 17675, "name": name, "clean_name": name,
                             "number": number, "rarity": "PR", "url": None, "image_url": None})


def add_series(conn, pid, prices, end=TODAY):
    start = end - timedelta(days=len(prices) - 1)
    for i, p in enumerate(prices):
        db.insert_price(conn, (start + timedelta(days=i)).isoformat(),
                        {"productId": pid, "marketPrice": p, "lowPrice": p * 0.95, "midPrice": p, "subTypeName": "Normal"})


def wobble(level, days):
    """A traded card: small daily changes around a level."""
    return [round(level * (1 + 0.01 * ((i % 5) - 2)), 2) for i in range(days)]


class PrizeRuleTests(unittest.TestCase):
    def setUp(self):
        self.settings = prize.PrizeSettings()

    def test_catalog_file_loads(self):
        entries = prize.load_catalog(ROOT / "prize_cards.toml")
        self.assertGreaterEqual(len(entries), 25)
        self.assertTrue(all(e.placement in prize.PLACEMENT_BASE for e in entries))
        self.assertEqual(len({(e.number, e.event) for e in entries}), len(entries))

    def test_detect_by_name(self):
        self.assertEqual(prize.detect("Nico Robin (CS26-27 Regionals Season 2) [Top 16]").placement, "Top 16")
        self.assertEqual(prize.detect("Nico Robin (CS26-27 Regionals Season 2) [Top 16]").event, "Regional")
        self.assertEqual(prize.detect("Roronoa Zoro (Serial Number)").placement, "Serial")
        self.assertEqual(prize.detect("Luffy (Championship 25-26) [Champion]").placement, "Champion")
        self.assertIsNone(prize.detect("Nami (Event Pack Vol. 9)"))
        self.assertEqual(prize.detect("Koby (Online Regional 2023) [Winner]").placement, "Regional-Sieger")
        self.assertEqual(prize.detect("Eustass\"Captain\"Kid (Store Championship Vol. 2 Winner)").placement, "Store-Sieger")
        self.assertIsNone(prize.detect("Koby (Online Regional 2023) [Participant]"))
        self.assertEqual(prize.detect("Monkey.D.Luffy (Store Championship Trophy Card)").placement, "Store-Sieger")

    def test_catalog_matching_with_excludes(self):
        entry = prize.PrizeEntry(name="Benn", event="TC", placement="Top 16", number="OP17-027",
                                 name_contains=["Treasure Cup"], name_excludes=["Store"])
        self.assertTrue(entry.matches("Benn.Beckman (Treasure Cup December 2026)", "OP17-027"))
        self.assertFalse(entry.matches("Benn.Beckman (Store Treasure Cup December 2026)", "OP17-027"))
        self.assertFalse(entry.matches("Benn.Beckman", "OP17-027"))

    def test_stars(self):
        top8 = prize.PrizeEntry(name="x", event="Regionals", placement="Top 8")
        self.assertEqual(prize.stars_for(top8, "Monkey.D.Luffy", 10, self.settings)[0], 5)
        reissued16 = prize.PrizeEntry(name="x", event="TC", placement="Top 16", reissued=True)
        self.assertEqual(prize.stars_for(reissued16, "Benn.Beckman", 10, self.settings)[0], 2)
        quiet64 = prize.PrizeEntry(name="x", event="TC", placement="Top 64", reissued=True)
        stars, notes = prize.stars_for(quiet64, "Garp", 0, self.settings)
        self.assertEqual(stars, 1)  # never below one star
        self.assertIn("wenig Handel", notes)

    def test_phase(self):
        self.assertEqual(prize.phase_for(3, False, self.settings), "Ausgabe läuft")
        self.assertEqual(prize.phase_for(10, False, self.settings), "Angebotsspitze")
        self.assertEqual(prize.phase_for(30, False, self.settings), "Etabliert")
        self.assertEqual(prize.phase_for(2, True, self.settings), "Etabliert")


class RadarTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.upsert_group(self.conn, {"groupId": 17675, "name": "One Piece Promotion Cards", "abbreviation": "OP-PR",
                                    "publishedOn": "2022-09-30T00:00:00", "modifiedOn": "x"})
        # Old card that defines the start of the data (so newer cards get a real phase).
        add_product(self.conn, 1, "Koby (Treasure Cup) [Top 64]", "OP02-098")
        add_series(self.conn, 1, wobble(40.0, 200))
        # Regionals Top 8 Luffy, listed for 5 weeks, now 20 % under its median -> buy signal, phase "Ausgabe läuft".
        add_product(self.conn, 2, "Monkey.D.Luffy (CS26-27 Regionals Season 2) [Top 8]", "OP15-119")
        add_series(self.conn, 2, wobble(500.0, 34) + [400.0])
        # Top 64 Luffy with a fresh 40 % spike -> wait.
        add_product(self.conn, 3, "Monkey.D.Luffy (Treasure Cup 2026)", "OP16-015")
        add_series(self.conn, 3, wobble(100.0, 30) + [140.0] * 5)
        # Expensive low-rated card, cheap relative to its median -> still no buy signal.
        add_product(self.conn, 4, "Nami (CS25-26 Regional Season 1)", "OP09-050")
        add_series(self.conn, 4, wobble(2400.0, 60) + [1500.0])
        # Normal print of the same number must not be treated as a prize card.
        add_product(self.conn, 5, "Monkey.D.Luffy", "OP15-119")
        add_series(self.conn, 5, wobble(3.0, 60))
        self.conn.commit()
        self.catalog = prize.load_catalog(ROOT / "prize_cards.toml")
        self.cards, self.unmatched = prize.radar(self.conn, self.catalog, prize.PrizeSettings(), TODAY.isoformat())
        self.by_id = {c.product_id: c for c in self.cards}

    def test_buy_signal_for_top8_in_snipe_window(self):
        luffy = self.by_id[2]
        self.assertEqual(luffy.stars, 5)
        self.assertEqual(luffy.phase, "Ausgabe läuft")
        self.assertTrue(luffy.buy_signal)
        self.assertTrue(luffy.advice.startswith("Kaufsignal"))
        self.assertEqual(self.cards[0].product_id, 2)  # buy signals first
        self.assertIn("eBay Auktionen", luffy.links)
        self.assertIn("LH_Auction=1", luffy.links["eBay Auktionen"])

    def test_spike_means_wait(self):
        self.assertFalse(self.by_id[3].buy_signal)
        self.assertTrue(self.by_id[3].advice.startswith("Warten"))

    def test_expensive_low_star_card_is_not_a_buy(self):
        nami = self.by_id[4]
        self.assertLessEqual(nami.stars, 2)
        self.assertFalse(nami.buy_signal)
        self.assertIn("Nicht zu diesem Preis", nami.advice)

    def test_normal_print_ignored_and_unmatched_listed(self):
        self.assertNotIn(5, self.by_id)
        self.assertIn("Benn.Beckman OP17-027", [e.name for e in self.unmatched])
        self.assertNotIn("Monkey.D.Luffy OP15-119", [e.name for e in self.unmatched])

    def test_missing_says_why(self):
        conn = db.connect(":memory:")
        conn.execute("INSERT INTO groups (group_id, name) VALUES (17675, ?)", (prize.PROMO_GROUP,))
        add_product(conn, 1, "Monkey.D.Luffy - EB04-061 [Serial Number]", "EB04-061")
        add_series(conn, 1, [100.0, 100.0], end=TODAY - timedelta(days=30))
        add_product(conn, 2, "Benn.Beckman (Store Treasure Cup 2026 December)", "OP17-027")
        add_product(conn, 3, "Dracule Mihawk (Treasure-Cup 12/2026)", "ST32-003")
        add_product(conn, 710742, "Monkey.D.Luffy (OP15-119)", "OP15-119")
        entries = {e.name: e for e in prize.load_catalog(ROOT / "prize_cards.toml")}
        names = ["Monkey.D.Luffy EB04-061 nummeriert", "Benn.Beckman OP17-027", "Monkey.D.Luffy OP15-119", "Dracule Mihawk ST32-003"]
        found = {m["name"]: m for m in prize.missing(conn, [entries[n] for n in names], TODAY.isoformat())}
        serial, beckman, luffy, mihawk = (found[n] for n in names)
        self.assertEqual((serial["status"], serial["last_day"], serial["low_usd"]), ("no_offer", "2026-11-12", 95.0))
        self.assertEqual((beckman["status"], beckman["similar"]), ("not_listed", []), "die Store-Version ist bekannt eine andere Karte")
        self.assertEqual((mihawk["status"], mihawk["similar"]), ("not_listed", ["Dracule Mihawk (Treasure-Cup 12/2026)"]))
        self.assertEqual((luffy["status"], luffy["last_day"]), ("no_offer", None))
        self.assertTrue(entries[names[2]].matches("Monkey.D.Luffy (OP15-119)", "OP15-119", 710742))
        self.assertFalse(entries[names[2]].matches("Monkey.D.Luffy (OP15-119)", "OP15-119", 685480), "die normale Karte aus dem Set")

    def test_old_card_is_established(self):
        self.assertEqual(self.by_id[1].phase, "Etabliert")


if __name__ == "__main__":
    unittest.main()

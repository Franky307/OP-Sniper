import sqlite3
import unittest
from datetime import date, timedelta
from unittest import mock

from opsniper import limitless, meta
from opsniper.config import Settings, WatchItem
from opsniper.signals import CardSnapshot, evaluate

TODAY = "2026-12-14"


def days_ago(n: int) -> str:
    return (date.fromisoformat(TODAY) - timedelta(days=n)).isoformat()


def standings(decks: list[tuple[str, str]], extra_players: int = 0) -> list[dict]:
    rows = [{"name": f"Player {i}", "player": f"p{i}", "country": "DE", "placing": i + 1,
             "deck": {"id": deck_id, "name": deck_name}} for i, (deck_id, deck_name) in enumerate(decks)]
    rows += [{"name": f"Late {i}", "placing": len(decks) + i + 1, "deck": {"id": "x", "name": "Other"}}
             for i in range(extra_players)]
    return rows


class FakeClient:
    def __init__(self, pages: list[list[dict]], standings_by_id: dict[str, list[dict]]):
        self.pages = pages
        self.standings_by_id = standings_by_id
        self.standing_calls = []

    def tournaments(self, page: int = 1, limit: int = 50):
        return self.pages[page - 1] if page <= len(self.pages) else []

    def standings(self, tournament_id: str):
        self.standing_calls.append(tournament_id)
        return self.standings_by_id.get(tournament_id, [])


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE products (product_id INTEGER PRIMARY KEY, number TEXT, name TEXT)")
    return conn


class LeaderCodeTests(unittest.TestCase):
    def test_code_from_deck_id_name_or_decklist(self):
        self.assertEqual(meta.leader_code({"deck": {"id": "op01-001", "name": "Zoro"}}), "OP01-001")
        self.assertEqual(meta.leader_code({"deck": {"id": "red-zoro", "name": "Zoro (ST01-001)"}}), "ST01-001")
        self.assertEqual(meta.leader_code({"deck": {"id": "imu"}, "decklist": {"leader": [{"id": "OP13-079"}]}}), "OP13-079")
        self.assertEqual(meta.leader_code({"deck": {"id": "P-117"}}), "P-117")
        self.assertIsNone(meta.leader_code({"deck": {"id": "imu", "name": "Imu"}}))


class SyncTests(unittest.TestCase):
    def test_sync_stores_decks_without_player_names_and_skips_small_running_and_old(self):
        pages = [[
            {"id": "live", "name": "Today", "date": TODAY + "T10:00:00.000Z", "players": 64},
            {"id": "big", "name": "Weekly", "date": days_ago(2) + "T18:00:00.000Z", "players": 32},
            {"id": "small", "name": "Tiny", "date": days_ago(3) + "T18:00:00.000Z", "players": 6},
            {"id": "old", "name": "Old", "date": days_ago(90) + "T18:00:00.000Z", "players": 128},
        ]]
        client = FakeClient(pages, {"big": standings([("OP01-001", "Zoro"), ("imu", "Imu")])})
        conn = connect()
        result = meta.sync(conn, client, TODAY, meta.MetaSettings())
        self.assertEqual((result["new"], result["decks"], result["small"]), (1, 2, 1))
        self.assertEqual(client.standing_calls, ["big"])
        stored = conn.execute("SELECT * FROM lt_decks").fetchall()
        self.assertEqual(stored, [("big", 1, "OP01-001", "Zoro", "OP01-001"), ("big", 2, "imu", "Imu", None)])
        self.assertNotIn("Player", repr(conn.execute("SELECT * FROM lt_tournaments").fetchall()))
        # second run: nothing new to load, the small tournament is remembered
        again = meta.sync(conn, client, TODAY, meta.MetaSettings())
        self.assertEqual((again["new"], again["small"]), (0, 0))
        self.assertEqual(client.standing_calls, ["big"])

    def test_sync_limits_requests_per_run(self):
        pages = [[{"id": f"t{i}", "date": days_ago(1 + i), "players": 20} for i in range(5)]]
        client = FakeClient(pages, {})
        result = meta.sync(connect(), client, TODAY, meta.MetaSettings(max_new_tournaments=2))
        self.assertEqual((result["new"], result["waiting"]), (2, 3))
        self.assertEqual(client.standing_calls, ["t0", "t1"])  # newest first


class ReportTests(unittest.TestCase):
    def fill(self, conn, tournaments):
        meta.ensure_schema(conn)
        for tid, day, players, decks in tournaments:
            conn.execute("INSERT INTO lt_tournaments (id, name, day, players) VALUES (?, ?, ?, ?)", (tid, tid, day, players))
            for placing, (deck_id, leader) in enumerate(decks, start=1):
                conn.execute("INSERT INTO lt_decks VALUES (?, ?, ?, ?, ?)", (tid, placing, deck_id, deck_id, leader))

    def test_rising_leader_and_top_cut(self):
        conn = connect()
        before = [("zoro", "OP01-001")] * 6 + [("imu", "OP13-079")] * 1 + [("other", None)] * 1
        now = [("zoro", "OP01-001")] * 3 + [("imu", "OP13-079")] * 4 + [("other", None)] * 1
        tournaments = [(f"b{i}", days_ago(20 + i), 32, before) for i in range(6)]
        tournaments += [(f"n{i}", days_ago(1 + i), 32, now) for i in range(6)]
        # placings below the top cut (32 players -> top 8) never count
        tournaments.append(("deep", days_ago(2), 32, [("x", None)] * 8 + [("imu", "OP13-079")] * 20))
        self.fill(conn, tournaments)
        report = meta.leader_report(conn, TODAY, meta.MetaSettings(min_decks=40))
        self.assertTrue(report["ready"])
        imu = next(x for x in report["leaders"] if x["key"] == "OP13-079")
        zoro = next(x for x in report["leaders"] if x["key"] == "OP01-001")
        self.assertTrue(imu["rising"])
        self.assertFalse(zoro["rising"])
        self.assertEqual(report["rising"], ["OP13-079"])
        self.assertAlmostEqual(imu["share_now"], 24 / 56, places=3)  # 6 tournaments × 4 plus "deep" top 8 (x only)
        self.assertEqual(len(imu["weekly"]), 8)

    def test_no_verdict_with_too_few_decks(self):
        conn = connect()
        self.fill(conn, [("b", days_ago(25), 32, [("zoro", "OP01-001")] * 8),
                         ("n", days_ago(3), 32, [("imu", "OP13-079")] * 8)])
        report = meta.leader_report(conn, TODAY, meta.MetaSettings(min_decks=40))
        self.assertFalse(report["ready"])
        self.assertEqual(report["rising"], [])

    def test_tournaments_on_or_after_the_day_are_ignored(self):
        conn = connect()
        self.fill(conn, [("future", TODAY, 32, [("imu", "OP13-079")] * 8)])
        self.assertEqual(meta.leader_report(conn, TODAY, meta.MetaSettings())["decks_now"], 0)

    def test_with_cards_adds_first_print(self):
        conn = connect()
        conn.executemany("INSERT INTO products VALUES (?, ?, ?)", [(900, "OP13-079", "Imu (Manga)"), (500, "OP13-079", "Imu")])
        report = meta.with_cards(conn, {"leaders": [{"leader": "OP13-079"}, {"leader": None}]})
        self.assertEqual(report["leaders"][0]["product_id"], 500)


class SignalTests(unittest.TestCase):
    def test_rising_leader_gives_ten_points_once(self):
        settings = Settings(meta_rising_numbers=["OP13-079"])
        card = CardSnapshot(product_id=1, sub_type="Normal", name="Imu", number="OP13-079", group_name="OP13",
                            rarity="L", url=None, market_usd=50.0, low_usd=49.0, history=[])
        ev = evaluate(card, settings, date(2026, 12, 14), 0.9)
        self.assertEqual(ev.score, 10)
        self.assertIn("Leader im Aufwind", " ".join(ev.reasons))
        manual = evaluate(card, settings, date(2026, 12, 14), 0.9, watch=WatchItem(name="Imu", meta_rising=True))
        self.assertEqual(sum("Aufwind" in r for r in manual.reasons), 1)


class ClientTests(unittest.TestCase):
    def test_rate_limit_stops_at_once(self):
        error = limitless.urllib.error.HTTPError("u", 429, "Too Many", {}, None)
        client = limitless.LimitlessClient(sleep_seconds=0, api_key="")
        with mock.patch.object(limitless.urllib.request, "urlopen", side_effect=error) as opened, \
                mock.patch.object(limitless.time, "sleep"):
            with self.assertRaises(limitless.LimitlessError):
                client.tournaments()
        self.assertEqual(opened.call_count, 1)

    def test_query_and_key_header(self):
        seen = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'[{"id": "a"}]'

        def fake_urlopen(request, timeout):
            seen["url"], seen["key"] = request.full_url, request.get_header("X-access-key")
            return Response()

        client = limitless.LimitlessClient(sleep_seconds=0, api_key="secret")
        with mock.patch.object(limitless.urllib.request, "urlopen", side_effect=fake_urlopen):
            self.assertEqual(client.tournaments(page=2), [{"id": "a"}])
        self.assertIn("game=OP", seen["url"])
        self.assertIn("page=2", seen["url"])
        self.assertEqual(seen["key"], "secret")


if __name__ == "__main__":
    unittest.main()


class HistoryTests(unittest.TestCase):
    def test_share_counts_only_tournaments_before_the_day(self):
        rows = [(days_ago(10), "OP13-079")] * 15 + [(days_ago(10), "OP01-001")] * 15 + [(TODAY, "OP13-079")] * 50
        history = meta.MetaHistory(rows, window_days=28, min_decks=20)
        self.assertAlmostEqual(history.share("op13-079", TODAY), 0.5)  # today's 50 decks are not seen yet
        self.assertEqual(history.share("EB01-001", TODAY), 0.0)
        self.assertTrue(history.share("OP13-079", days_ago(5)) == history.share("OP13-079", days_ago(5)))
        early = history.share("OP13-079", days_ago(20))  # no tournaments before this day: no data, not zero
        self.assertNotEqual(early, early)

    def test_feature_is_part_of_the_model_features(self):
        from opsniper import features
        self.assertIn("meta_share", features.FEATURES)
        history = meta.MetaHistory([(days_ago(3), "OP13-079")] * 30)
        days = [days_ago(i) for i in range(20, -1, -1)]
        row = features.compute(days, [10.0] * 21, 20, None, "Imu", "OP13", "Normal", None, [], number="OP13-079",
                               meta_history=history)
        self.assertEqual(row["meta_share"], 1.0)
        plain = features.compute(days, [10.0] * 21, 20, None, "Imu", "OP13", "Normal", None, [])
        self.assertNotEqual(plain["meta_share"], plain["meta_share"])  # NaN without tournament data

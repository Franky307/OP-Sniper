import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from opsniper import archive, db
from opsniper.config import Settings, WatchItem

from fixtures import PROMO_GROUP

try:
    import py7zr
except ImportError:  # pragma: no cover
    py7zr = None


def make_archive(directory: Path, day: str) -> Path:
    """Build a file shaped like a TCGCSV daily archive: <day>/<category>/<group>/prices, PPMd-compressed."""
    root = directory / f"src-{day}"
    for category, group, prices in (
        (68, 17675, [{"productId": 450300, "marketPrice": 150.0, "lowPrice": 140.0, "midPrice": 160.0,
                      "highPrice": 300.0, "directLowPrice": None, "subTypeName": "Normal"},
                     {"productId": 500003, "marketPrice": 1.0, "lowPrice": 0.5, "midPrice": 1.2,
                      "highPrice": 3.0, "directLowPrice": None, "subTypeName": "Normal"}]),
        (3, 3170, [{"productId": 1, "marketPrice": 999.0, "subTypeName": "Holofoil"}]),  # Pokémon: ignored
    ):
        folder = root / day / str(category) / str(group)
        folder.mkdir(parents=True)
        (folder / "prices").write_text(json.dumps({"success": True, "errors": [], "results": prices}))
    target = directory / f"prices-{day}.ppmd.7z"
    with py7zr.SevenZipFile(target, "w", filters=[{"id": py7zr.FILTER_PPMD, "order": 6, "mem": 24}]) as out:
        out.writeall(root / day, day)
    return target


@unittest.skipIf(py7zr is None, "py7zr not installed")
class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        db.upsert_group(self.conn, PROMO_GROUP)
        self.archives = {d: make_archive(self.tmp, d) for d in ("2024-02-08", "2024-02-09")}
        self.fetched = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fetch(self, day: str, workdir: Path) -> Path:
        self.fetched.append(day)
        if day not in self.archives:
            raise archive.ArchiveMissing(day)
        copy = workdir / self.archives[day].name
        shutil.copy(self.archives[day], copy)
        return copy

    def test_backfill_imports_only_one_piece_and_never_twice(self):
        settings = Settings()
        result = archive.backfill(self.conn, settings, [], start=date(2024, 2, 8), end=date(2024, 2, 10),
                                  max_days=10, fetch=self.fetch, log=lambda _: None)
        self.assertEqual(result.days_imported, 2)
        self.assertEqual(result.days_missing, 1)
        self.assertEqual(result.rows, 2)  # one card per day; the 1 $ card and Pokémon are skipped
        rows = self.conn.execute("SELECT product_id, day, market FROM prices ORDER BY day").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [(450300, "2024-02-08"), (450300, "2024-02-09")])

        self.fetched.clear()
        again = archive.backfill(self.conn, settings, [], start=date(2024, 2, 8), end=date(2024, 2, 10),
                                 max_days=10, fetch=self.fetch, log=lambda _: None)
        self.assertEqual(self.fetched, [])
        self.assertEqual(again.days_imported, 0)

    def test_watched_cheap_card_is_kept(self):
        watch = [WatchItem(name="cheap", product_id=500003)]
        result = archive.backfill(self.conn, Settings(), watch, start=date(2024, 2, 8), end=date(2024, 2, 8),
                                  max_days=1, fetch=self.fetch, log=lambda _: None)
        self.assertEqual(result.rows, 2)

    def test_max_days_and_newest_first(self):
        result = archive.backfill(self.conn, Settings(), [], start=date(2024, 2, 8), end=date(2024, 2, 9),
                                  max_days=1, fetch=self.fetch, log=lambda _: None)
        self.assertEqual(self.fetched, ["2024-02-09"])
        self.assertEqual(result.remaining, 1)


    def test_stops_at_once_when_rate_limited(self):
        def limited(day, workdir):
            self.fetched.append(day)
            raise archive.RateLimited("HTTP 429")
        result = archive.backfill(self.conn, Settings(), [], start=date(2024, 2, 8), end=date(2024, 2, 10),
                                  max_days=10, fetch=limited, log=lambda _: None)
        self.assertEqual(self.fetched, ["2024-02-10"])  # one request, then stop
        self.assertIn("429", result.stopped)
        self.assertEqual(result.remaining, 3)

    def test_stops_after_three_failures_in_a_row(self):
        def broken(day, workdir):
            self.fetched.append(day)
            raise OSError("timeout")
        start, end = date(2024, 2, 8), date(2024, 2, 20)
        result = archive.backfill(self.conn, Settings(), [], start=start, end=end, max_days=20, fetch=broken,
                                  log=lambda _: None)
        self.assertEqual(len(self.fetched), archive.MAX_FAILURES_IN_A_ROW)
        self.assertTrue(result.stopped)


if __name__ == "__main__":
    unittest.main()

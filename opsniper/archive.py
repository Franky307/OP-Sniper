"""One-time backfill from the TCGCSV price archive.

TCGCSV keeps one 7z file per day (PPMd-compressed, all games, about 2-4 MB) from 2024-02-08 on.
Archives never change, so each day is downloaded once and remembered in the table `archive_days`.
Only One Piece (category 68) is extracted. Needs the package py7zr (requirements-ml.txt).

Politeness: a pause of `PAUSE_SECONDS` between files, and the run stops at once when TCGCSV answers "Too Many
Requests" (429) or "Service Unavailable" (503), or after `MAX_FAILURES_IN_A_ROW` failed days. The rest follows in
the next run (the daily run imports a few days at a time, newest first).
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import db
from .config import Settings, WatchItem
from .tcgcsv import ONE_PIECE_CATEGORY_ID, USER_AGENT

ARCHIVE_URL = "https://tcgcsv.com/archive/tcgplayer/prices-{day}.ppmd.7z"
FIRST_ARCHIVE_DAY = date(2024, 2, 8)
PAUSE_SECONDS = 3.0
MAX_FAILURES_IN_A_ROW = 3


class ArchiveMissing(Exception):
    """The archive for this day does not exist (HTTP 404)."""


class RateLimited(Exception):
    """TCGCSV asks us to slow down (HTTP 429 or 503): stop and continue in a later run."""


@dataclass
class BackfillResult:
    days_imported: int = 0
    days_missing: int = 0
    days_failed: list[str] = field(default_factory=list)
    rows: int = 0
    remaining: int = 0
    stopped: str = ""  # why the run stopped early ("" = it did not)


def download(day: str, directory: Path, timeout: int = 120) -> Path:
    url = ARCHIVE_URL.format(day=day)
    target = directory / f"prices-{day}.ppmd.7z"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ArchiveMissing(day) from error
        if error.code in (429, 503):
            raise RateLimited(f"HTTP {error.code}") from error
        raise
    finally:
        time.sleep(PAUSE_SECONDS)
    return target


def extract_prices(archive_path: Path, day: str, category_id: int, out_dir: Path) -> list[Path]:
    import py7zr  # optional dependency, only needed for the backfill

    prefix = f"{day}/{category_id}/"
    with py7zr.SevenZipFile(archive_path, "r") as archive:
        names = [name for name in archive.getnames() if name.startswith(prefix) and name.endswith("/prices")]
        if not names:
            return []
        archive.extract(path=out_dir, targets=names)
    return [out_dir / name for name in names]


def read_prices(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return payload.get("results") or []
    return payload if isinstance(payload, list) else []


def days_to_import(conn, start: date, end: date) -> list[str]:
    days = []
    current = end
    while current >= start:  # newest first: recent history is the most useful
        day = current.isoformat()
        if not db.archive_day_done(conn, day):
            days.append(day)
        current -= timedelta(days=1)
    return days


def backfill(conn, settings: Settings, watchlist: list[WatchItem], start: date | None = None,
             end: date | None = None, max_days: int = 100, category_id: int = ONE_PIECE_CATEGORY_ID,
             fetch: Callable[[str, Path], Path] = download, log: Callable[[str], None] = print) -> BackfillResult:
    start = max(start or FIRST_ARCHIVE_DAY, FIRST_ARCHIVE_DAY)
    end = end or (datetime.now(timezone.utc).date() - timedelta(days=1))
    todo = days_to_import(conn, start, end)
    result = BackfillResult()
    failures_in_a_row = 0
    watched_ids = {item.product_id for item in watchlist if item.product_id is not None}
    for product in db.all_products(conn):
        if any(item.product_id is None and item.matches(dict(product)) for item in watchlist):
            watched_ids.add(product["product_id"])

    for day in todo[:max_days]:
        workdir = Path(tempfile.mkdtemp(prefix=f"opsniper-{day}-"))
        try:
            archive_path = fetch(day, workdir)
            rows = 0
            for prices_file in extract_prices(archive_path, day, category_id, workdir / "x"):
                for price in read_prices(prices_file):
                    reference = price.get("marketPrice") or price.get("midPrice") or price.get("lowPrice")
                    if price.get("productId") in watched_ids or (reference is not None and reference >= settings.min_track_usd):
                        db.insert_price(conn, day, price)
                        rows += 1
            db.mark_archive_day(conn, day, rows, datetime.now(timezone.utc).isoformat(timespec="seconds"))
            conn.commit()
            result.days_imported += 1
            result.rows += rows
            failures_in_a_row = 0
            log(f"{day}: {rows} Preise")
        except ArchiveMissing:
            db.mark_archive_day(conn, day, -1, datetime.now(timezone.utc).isoformat(timespec="seconds"))
            conn.commit()
            result.days_missing += 1
            failures_in_a_row = 0
            log(f"{day}: kein Archiv vorhanden")
        except RateLimited as error:
            result.stopped = f"TCGCSV bremst die Abrufe ({error})"
            log(f"{day}: {result.stopped}. Import pausiert, es geht beim nächsten Lauf weiter.")
            break
        except Exception as error:  # network hiccup or broken file: try again next run
            result.days_failed.append(day)
            failures_in_a_row += 1
            log(f"{day}: Fehler ({error}), wird beim nächsten Lauf wiederholt")
            if failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
                result.stopped = f"{failures_in_a_row} Fehler hintereinander"
                log(f"{result.stopped}: Import pausiert, es geht beim nächsten Lauf weiter.")
                break
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    result.remaining = len(todo) - result.days_imported - result.days_missing
    return result

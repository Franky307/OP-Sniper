"""Client for tcgcsv.com, a community-run nightly mirror of TCGplayer data.

House rules from https://tcgcsv.com/docs:
- data changes once a day, so sync at most once per 24 hours
- check last-updated.txt first and skip the sync if nothing changed
- store the data locally; never call TCGCSV from a user-facing app
- send a custom User-Agent, sleep ~100 ms between requests, stay far below 10,000 requests a day
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE_URL = "https://tcgcsv.com"
ONE_PIECE_CATEGORY_ID = 68
USER_AGENT = "op-sniper/1.0 (private One Piece TCG price tracker)"


class TcgCsvError(RuntimeError):
    pass


class TcgCsvClient:
    def __init__(self, sleep_seconds: float = 0.1, retries: int = 3, timeout: int = 60):
        self.sleep_seconds = sleep_seconds
        self.retries = retries
        self.timeout = timeout
        self.requests_made = 0

    def _get(self, path: str) -> bytes:
        url = BASE_URL + path
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read()
                self.requests_made += 1
                time.sleep(self.sleep_seconds)
                return body
            except (urllib.error.URLError, TimeoutError) as error:
                last_error = error
                time.sleep(2 ** attempt)
        raise TcgCsvError(f"Abruf fehlgeschlagen: {url}: {last_error}")

    def _results(self, path: str) -> list[dict]:
        payload = json.loads(self._get(path))
        if payload.get("success") is False:
            raise TcgCsvError(f"TCGCSV meldet Fehler für {path}: {payload.get('errors')}")
        return payload.get("results") or []

    def last_updated(self) -> str:
        return self._get("/last-updated.txt").decode("utf-8").strip()

    def groups(self, category_id: int = ONE_PIECE_CATEGORY_ID) -> list[dict]:
        return self._results(f"/tcgplayer/{category_id}/groups")

    def products(self, group_id: int, category_id: int = ONE_PIECE_CATEGORY_ID) -> list[dict]:
        return self._results(f"/tcgplayer/{category_id}/{group_id}/products")

    def prices(self, group_id: int, category_id: int = ONE_PIECE_CATEGORY_ID) -> list[dict]:
        return self._results(f"/tcgplayer/{category_id}/{group_id}/prices")


def fetch_usd_to_eur(timeout: int = 20) -> float | None:
    """Daily ECB reference rate. Returns EUR per 1 USD, or None if unavailable."""
    url = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError):
        return None
    marker = "currency='USD' rate='"
    start = text.find(marker)
    if start == -1:
        return None
    start += len(marker)
    end = text.find("'", start)
    try:
        usd_per_eur = float(text[start:end])
    except ValueError:
        return None
    return round(1.0 / usd_per_eur, 6) if usd_per_eur > 0 else None

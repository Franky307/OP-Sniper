"""Client for the public Limitless TCG API (play.limitlesstcg.com/api), game "OP" = One Piece Card Game.

Only tournament lists and standings with the deck of each placing are read. Player names are never stored.
Polite use: own User-Agent, a pause between requests, a small number of requests per day (see meta.sync).
An optional access key (env LIMITLESS_API_KEY) is sent as X-Access-Key if Limitless ever requires one.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://play.limitlesstcg.com/api"
GAME = "OP"
USER_AGENT = "op-sniper/1.0 (private One Piece TCG price tracker)"


class LimitlessError(RuntimeError):
    pass


class LimitlessClient:
    def __init__(self, sleep_seconds: float = 1.0, retries: int = 2, timeout: int = 30, api_key: str | None = None):
        self.sleep_seconds = sleep_seconds
        self.retries = retries
        self.timeout = timeout
        self.api_key = api_key if api_key is not None else os.environ.get("LIMITLESS_API_KEY", "").strip()
        self.requests_made = 0

    def _get(self, path: str, params: dict | None = None):
        url = BASE_URL + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.api_key:
            headers["X-Access-Key"] = self.api_key
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=self.timeout) as response:
                    body = response.read()
                self.requests_made += 1
                time.sleep(self.sleep_seconds)
                return json.loads(body)
            except urllib.error.HTTPError as error:
                self.requests_made += 1
                if error.code in (401, 403):
                    raise LimitlessError(f"Limitless verweigert den Zugriff ({error.code}): ggf. LIMITLESS_API_KEY setzen")
                if error.code == 429:
                    raise LimitlessError("Limitless bremst (429): für heute aufhören")
                last_error = error
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                last_error = error
            time.sleep(2 ** attempt)
        raise LimitlessError(f"Abruf fehlgeschlagen: {url}: {last_error}")

    def tournaments(self, page: int = 1, limit: int = 50) -> list[dict]:
        """Newest first: [{id, name, date, players, format, ...}]."""
        data = self._get("/tournaments", {"game": GAME, "limit": limit, "page": page})
        return data if isinstance(data, list) else []

    def standings(self, tournament_id: str) -> list[dict]:
        """[{placing, deck: {id, name}, decklist, ...}] – the caller keeps only placing and deck."""
        data = self._get(f"/tournaments/{urllib.parse.quote(str(tournament_id))}/standings")
        return data if isinstance(data, list) else []

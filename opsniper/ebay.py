"""Minimal client for the official eBay Browse API (item_summary/search and getItem).

Needs an application keyset from developer.ebay.com (free): client id ("App ID") and client secret ("Cert ID"),
passed as EBAY_CLIENT_ID / EBAY_CLIENT_SECRET. The app token comes from the client-credentials grant.
Only item ids, prices and what the text says about language and completeness are stored; no seller data is kept.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ITEM_URL = "https://api.ebay.com/buy/browse/v1/item/"
SCOPE = "https://api.ebay.com/oauth/api_scope"
SINGLE_CARDS = "183454"  # category "CCG Individual Cards"
GRADED, UNGRADED = "2750", "4000"  # condition ids of trading cards


class EbayError(RuntimeError):
    pass


class EbayLimit(EbayError):
    """Too many requests (HTTP 429): stop for this run."""


class EbayClient:
    def __init__(self, client_id: str, client_secret: str, marketplace: str = "EBAY_DE", timeout: int = 30):
        self.client_id = client_id
        self.client_secret = client_secret
        self.marketplace = marketplace
        self.timeout = timeout
        self._token: str | None = None
        self._token_expires = 0.0
        self.calls = 0

    @classmethod
    def from_env(cls, marketplace: str = "EBAY_DE") -> "EbayClient | None":
        client_id = os.environ.get("EBAY_CLIENT_ID", "").strip()
        client_secret = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            return None
        return cls(client_id, client_secret, marketplace)

    def _token_value(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": SCOPE}).encode()
        request = urllib.request.Request(TOKEN_URL, data=body, headers={
            "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise EbayError(f"eBay-Token fehlgeschlagen ({error.code}). Client-ID und Secret prüfen.") from error
        self._token = payload["access_token"]
        self._token_expires = time.time() + int(payload.get("expires_in", 7200))
        return self._token

    def login(self) -> None:
        """Get the app token now, so that wrong keys stop a run at once."""
        self._token_value()

    def _get(self, url: str, what: str) -> dict:
        request = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {self._token_value()}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            "X-EBAY-C-ENDUSERCTX": "contextualLocation=country%3DDE",
        })
        self.calls += 1
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            kind = EbayLimit if error.code == 429 else EbayError
            raise kind(f"{what} fehlgeschlagen ({error.code})") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise EbayError(f"{what} fehlgeschlagen ({error})") from error

    def _search(self, query: str, filters: list[str], sort: str, limit: int, **extra) -> list[dict]:
        params = urllib.parse.urlencode({"q": query, "filter": ",".join(filters), "sort": sort, "limit": limit, **extra})
        return self._get(f"{SEARCH_URL}?{params}", f"eBay-Suche für '{query}'").get("itemSummaries") or []

    def search(self, query: str, buying: str, max_price_eur: float | None, sort: str, limit: int = 100,
               min_price_eur: float = 0) -> list[dict]:
        """New products (displays, boxes, collections) in all categories. One `buying` option only: eBay takes several
        of them (with BEST_OFFER) only together with a single category."""
        filters = [f"buyingOptions:{{{buying}}}", "conditions:{NEW}"]
        if max_price_eur:
            filters += [f"price:[{min_price_eur:.2f}..{max_price_eur:.2f}]", "priceCurrency:EUR"]
        return self._search(query, filters, sort, limit)

    def search_cards(self, query: str, graded: bool = False, low_eur: float | None = None,
                     high_eur: float | None = None, limit: int = 100) -> list[dict]:
        """Single cards at a fixed price from the EU that ship to Germany, cheapest first."""
        filters = [f"conditionIds:{{{GRADED if graded else UNGRADED}}}", "buyingOptions:{FIXED_PRICE|BEST_OFFER}",
                   "deliveryCountry:DE", "itemLocationRegion:EUROPEAN_UNION"]
        if low_eur or high_eur:
            filters += [f"price:[{low_eur or 0:.2f}..{f'{high_eur:.2f}' if high_eur else ''}]", "priceCurrency:EUR"]
        return self._search(query, filters, "price", limit, category_ids=SINGLE_CARDS)

    def item(self, item_id: str) -> dict:
        """One offer with description, item specifics (language) and grading fields."""
        return self._get(ITEM_URL + urllib.parse.quote(item_id, safe=""), "eBay-Angebot lesen")

"""Minimal client for the official eBay Browse API (item_summary/search).

Needs an application keyset from developer.ebay.com (free): client id ("App ID") and client secret ("Cert ID"),
passed as EBAY_CLIENT_ID / EBAY_CLIENT_SECRET. The app token comes from the client-credentials grant.
Only item ids and prices are stored; no seller data is kept.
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
SCOPE = "https://api.ebay.com/oauth/api_scope"


class EbayError(RuntimeError):
    pass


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

    def search(self, query: str, buying: str, max_price_eur: float | None, sort: str, limit: int = 100) -> list[dict]:
        filters = [f"buyingOptions:{{{buying}}}", "conditions:{NEW}"]
        if max_price_eur:
            filters += [f"price:[0..{max_price_eur:.2f}]", "priceCurrency:EUR"]
        params = urllib.parse.urlencode({"q": query, "filter": ",".join(filters), "sort": sort, "limit": limit})
        request = urllib.request.Request(f"{SEARCH_URL}?{params}", headers={
            "Authorization": f"Bearer {self._token_value()}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            "X-EBAY-C-ENDUSERCTX": "contextualLocation=country%3DDE",
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise EbayError(f"eBay-Suche fehlgeschlagen ({error.code}) für '{query}'") from error
        self.calls += 1
        return payload.get("itemSummaries") or []

"""Search index of all single cards for the phone app (`app-cards.json`).

One compact row per card, so the app can search all of them offline:
    [product id, name, code, rarity, set code, price now (EUR), market price (EUR), lowest price 90 days (EUR),
     Cardmarket name, Cardmarket low, Cardmarket trend, set release]
"Price now" and "market price" are English prices from TCGplayer (market price, 30-day median). The Cardmarket
low and trend are kept for information only: Cardmarket mixes all languages of a card in one product. Prices are only known for cards the
daily run tracks (from `min_track_usd` upwards, plus watchlist and app cards). The picture URL follows from the id.
"""
from __future__ import annotations

import sqlite3
import statistics
from datetime import date, timedelta

from . import match

FIELDS = ["id", "name", "code", "rarity", "set", "now_eur", "ref_eur", "low90_eur", "cm_name", "cm_low_eur",
          "cm_trend_eur", "release"]
IMAGE_URL = "https://tcgplayer-cdn.tcgplayer.com/product/{id}_200w.jpg"


def _r(value: float | None) -> float | None:
    return round(value, 2) if value else None


def build(conn: sqlite3.Connection, day: str, rate: float, by_number: dict) -> dict:
    start30 = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
    start90 = (date.fromisoformat(day) - timedelta(days=90)).isoformat()
    today_prices: dict[int, float] = {}
    for r in conn.execute("SELECT product_id, MAX(market) AS market FROM prices WHERE day = ? AND market IS NOT NULL "
                          "GROUP BY product_id", (day,)):
        today_prices[r["product_id"]] = r["market"]
    history: dict[int, list[float]] = {}
    lows: dict[int, float] = {}
    for r in conn.execute("SELECT product_id, day, MAX(market) AS market FROM prices WHERE day >= ? "
                          "AND market IS NOT NULL GROUP BY product_id, day", (start90,)):
        lows[r["product_id"]] = min(lows.get(r["product_id"], r["market"]), r["market"])
        if start30 <= r["day"] < day:
            history.setdefault(r["product_id"], []).append(r["market"])
    rows = []
    for r in conn.execute(
            "SELECT p.product_id, p.name, p.number, p.rarity, p.released_on, g.abbreviation, g.published_on "
            "FROM products p LEFT JOIN groups g USING (group_id) WHERE p.number IS NOT NULL "
            "ORDER BY g.published_on DESC, p.number"):
        market = today_prices.get(r["product_id"])
        market_eur = market * rate if market else None
        cm = match.cardmarket_card(r["number"], market_eur, by_number)
        points = history.get(r["product_id"]) or []
        median_eur = statistics.median(points) * rate if len(points) >= 7 else None
        now = (cm and cm.get("low_eur")) or market_eur
        ref = (cm and (cm.get("trend_eur") or cm.get("avg30_eur"))) or median_eur or market_eur
        low90 = lows.get(r["product_id"])
        release = r["released_on"] or (r["published_on"] or "")[:10] or None
        rows.append([r["product_id"], r["name"], r["number"], r["rarity"] or "", r["abbreviation"] or "",
                     _r(now), _r(ref), _r(low90 * rate if low90 else None), cm["name"] if cm else "",
                     _r(cm.get("low_all_languages")) if cm else None, _r(cm.get("trend_all_languages")) if cm else None, release])
    return {"kind": "cards", "day": day, "usd_to_eur": rate, "fields": FIELDS, "image_url": IMAGE_URL,
            "cards": rows}

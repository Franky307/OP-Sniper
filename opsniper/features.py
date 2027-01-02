"""Features for the learning model.

The same function `compute` is used for training and for the daily prediction, so both always see
features built the same way.
"""
from __future__ import annotations

import bisect
import math
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

NAN = float("nan")

FEATURES = [
    "discount30",       # 1 - price / median of the 30 days before
    "change7",          # price change over 7 days
    "change30",         # price change over 30 days
    "vol30",            # standard deviation of daily changes, 30 days
    "drawdown90",       # 1 - price / highest price in 90 days
    "rise_from_min90",  # price / lowest price in 90 days - 1
    "listing_gap",      # 1 - cheapest listing / market price
    "log_price",
    "tier1",            # scarce version by name (prize card, manga, ...)
    "promo",            # from the promotion cards set
    "foil",
    "set_age_days",     # days since the set was published
    "days_observed",    # how many days of history exist
    "meta_share",       # share of this card's number as leader in the tournament top cut before the day (NaN = no data)
]


def _price_on_or_before(days: list[str], prices: list[float], day: str) -> float | None:
    index = bisect.bisect_right(days, day) - 1
    return prices[index] if index >= 0 else None


def _window(days: list[str], prices: list[float], start: str, end: str) -> list[float]:
    """Prices with start <= day < end."""
    lo = bisect.bisect_left(days, start)
    hi = bisect.bisect_left(days, end)
    return prices[lo:hi]


def compute(days: list[str], prices: list[float], i: int, low: float | None, name: str, group_name: str | None,
            sub_type: str, published_on: str | None, tier1_keywords: list[str], number: str | None = None,
            meta_history=None) -> dict[str, float]:
    """Features for the price at position i of a series (days ascending). `meta_history` (meta.MetaHistory) gives
    the tournament share of the card's number as leader, only from tournaments before the day."""
    today = date.fromisoformat(days[i])
    price = prices[i]
    iso = lambda d: d.isoformat()  # noqa: E731

    before30 = _window(days, prices, iso(today - timedelta(days=30)), days[i])
    median30 = statistics.median(before30) if len(before30) >= 10 else None
    p7 = _price_on_or_before(days, prices, iso(today - timedelta(days=7)))
    p30 = _price_on_or_before(days, prices, iso(today - timedelta(days=30)))
    last90 = _window(days, prices, iso(today - timedelta(days=90)), iso(today + timedelta(days=1)))

    returns = []
    window31 = _window(days, prices, iso(today - timedelta(days=30)), iso(today + timedelta(days=1)))
    for a, b in zip(window31, window31[1:]):
        if a:
            returns.append(b / a - 1)

    lowered = (name or "").lower()
    age = NAN
    if published_on:
        try:
            age = float((today - date.fromisoformat(published_on[:10])).days)
        except ValueError:
            pass

    return {
        "discount30": 1 - price / median30 if median30 else NAN,
        "change7": price / p7 - 1 if p7 else NAN,
        "change30": price / p30 - 1 if p30 else NAN,
        "vol30": statistics.pstdev(returns) if len(returns) >= 5 else NAN,
        "drawdown90": 1 - price / max(last90) if last90 else NAN,
        "rise_from_min90": price / min(last90) - 1 if last90 and min(last90) > 0 else NAN,
        "listing_gap": 1 - low / price if low and price else NAN,
        "log_price": math.log(price),
        "tier1": 1.0 if any(k.lower() in lowered for k in tier1_keywords) else 0.0,
        "promo": 1.0 if group_name and "promotion" in group_name.lower() else 0.0,
        "foil": 1.0 if (sub_type or "").lower() == "foil" else 0.0,
        "set_age_days": age,
        "days_observed": float(i + 1),
        "meta_share": meta_history.share(number, days[i]) if meta_history is not None and number else NAN,
    }


@dataclass
class Series:
    product_id: int
    sub_type: str
    name: str
    group_name: str | None
    published_on: str | None
    days: list[str]
    prices: list[float]
    lows: list[float | None]
    number: str | None = None


def load_series(conn: sqlite3.Connection, min_price: float = 0.0) -> list[Series]:
    """Price history per card for training: sales only, like `engine.load_snapshots`."""
    meta = {
        row["product_id"]: (row["name"], row["group_name"], row["published_on"], row["number"])
        for row in conn.execute(
            """SELECT p.product_id, p.name, g.name AS group_name, g.published_on, p.number
               FROM products p LEFT JOIN groups g ON g.group_id = p.group_id"""
        )
    }
    raw: dict[tuple[int, str], list[tuple[str, float, float | None]]] = defaultdict(list)
    for row in conn.execute(
        """SELECT product_id, sub_type, day, market AS price, low FROM prices
           WHERE (product_id, sub_type) IN (
               SELECT product_id, sub_type FROM prices GROUP BY product_id, sub_type HAVING MAX(market) >= ?)
           ORDER BY product_id, sub_type, day""",
        (min_price,),
    ):
        if row["price"] is not None and row["price"] > 0:
            raw[(row["product_id"], row["sub_type"])].append((row["day"], row["price"], row["low"]))
    series = []
    for (product_id, sub_type), values in raw.items():
        if max(v[1] for v in values) < min_price or product_id not in meta:
            continue
        name, group_name, published_on, number = meta[product_id]
        series.append(Series(product_id, sub_type, name, group_name, published_on,
                             [v[0] for v in values], [v[1] for v in values], [v[2] for v in values], number))
    return series


def training_rows(series_list: list[Series], tier1_keywords: list[str], min_price: float,
                  horizon_days: int = 30, label_up: float = 0.10, step_days: int = 7,
                  meta_history=None) -> list[dict]:
    """One row per card and sampled day: features, forward return and label (None if the future is unknown)."""
    rows = []
    for s in series_list:
        last_sampled: date | None = None
        for i, day in enumerate(s.days):
            price = s.prices[i]
            if price < min_price or i < 14:
                continue
            today = date.fromisoformat(day)
            if last_sampled is not None and (today - last_sampled).days < step_days:
                continue
            last_sampled = today
            target = (today + timedelta(days=horizon_days)).isoformat()
            j = bisect.bisect_left(s.days, target)
            forward = None
            if j < len(s.days) and (date.fromisoformat(s.days[j]) - today).days <= horizon_days + 5:
                forward = s.prices[j] / price - 1
            row = compute(s.days, s.prices, i, s.lows[i], s.name, s.group_name, s.sub_type, s.published_on,
                          tier1_keywords, number=s.number, meta_history=meta_history)
            row.update({
                "_day": day,
                "_product_id": s.product_id,
                "_sub_type": s.sub_type,
                "_forward": forward,
                "_label": None if forward is None else int(forward >= label_up),
            })
            rows.append(row)
    return rows

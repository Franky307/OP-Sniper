"""Erfolgskontrolle: how did past alerts and your own purchases turn out?"""
from __future__ import annotations

import bisect
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from .config import Purchase


@dataclass
class AlertStats:
    kind: str
    horizon_days: int
    count: int
    avg_return: float | None
    share_up: float | None


@dataclass
class PurchaseStatus:
    name: str
    product_id: int
    bought_on: str
    paid_eur: float
    value_eur: float | None
    change: float | None
    held_days: int
    one_year_on: str
    note: str
    product_id_sub: str = "Normal"
    change7: float | None = None
    sell_signal: bool = False
    sell_advice: str = ""
    id: str = ""
    key: str = ""
    quantity: int = 1


def _series(conn: sqlite3.Connection, product_id: int, sub_type: str) -> tuple[list[str], list[float]]:
    rows = conn.execute(
        """SELECT day, market AS price FROM prices
           WHERE product_id = ? AND sub_type = ? AND market IS NOT NULL ORDER BY day""",
        (product_id, sub_type),
    ).fetchall()
    return [r["day"] for r in rows], [r["price"] for r in rows]


def alert_stats(conn: sqlite3.Connection, today: str, horizons: tuple[int, ...] = (30, 90)) -> list[AlertStats]:
    results: dict[tuple[str, int], list[float]] = defaultdict(list)
    cache: dict[tuple[int, str], tuple[list[str], list[float]]] = {}
    end = date.fromisoformat(today)
    for alert in conn.execute("SELECT day, product_id, sub_type, kind, price_usd FROM alerts"):
        if not alert["price_usd"]:
            continue
        key = (alert["product_id"], alert["sub_type"])
        if key not in cache:
            cache[key] = _series(conn, *key)
        days, prices = cache[key]
        if alert["day"] not in days:  # came from an asking price: says nothing about the value
            continue
        for horizon in horizons:
            target = date.fromisoformat(alert["day"]) + timedelta(days=horizon)
            if target > end:
                continue
            index = bisect.bisect_left(days, target.isoformat())
            if index < len(days) and (date.fromisoformat(days[index]) - target).days <= 7:
                results[(alert["kind"], horizon)].append(prices[index] / alert["price_usd"] - 1)
    stats = []
    for kind in ("prize", "watch", "scanner", "sealed"):
        for horizon in horizons:
            values = results.get((kind, horizon), [])
            stats.append(AlertStats(
                kind, horizon, len(values),
                statistics.mean(values) if values else None,
                sum(1 for v in values if v > 0) / len(values) if values else None,
            ))
    return stats


def purchase_status(conn: sqlite3.Connection, purchases: list[Purchase], usd_to_eur: float,
                    today: str, spike: float = 0.30, double_gain: float = 1.0) -> list[PurchaseStatus]:
    names = {r["product_id"]: r["name"] for r in conn.execute("SELECT product_id, name FROM products")}
    end = date.fromisoformat(today)
    statuses = []
    for buy in purchases:
        days, prices = _series(conn, buy.product_id, buy.sub_type)
        value = prices[-1] * usd_to_eur * buy.quantity if prices else None
        paid = buy.price_eur * buy.quantity
        bought = date.fromisoformat(buy.date)
        change = (value / paid - 1) if value is not None and paid else None
        change7 = None
        if days:
            week_ago = (date.fromisoformat(days[-1]) - timedelta(days=7)).isoformat()
            index = bisect.bisect_right(days, week_ago) - 1
            if index >= 0 and prices[index]:
                change7 = prices[-1] / prices[index] - 1
        held = (end - bought).days
        reasons = []
        if change7 is not None and change7 >= spike:
            reasons.append(f"Preissprung +{change7 * 100:.0f} % in 7 Tagen: Verkauf prüfen")
        if change is not None and change >= double_gain:
            reasons.append(f"Wert +{change * 100:.0f} % über Kaufpreis: Teilverkauf prüfen")
        if reasons and held < 366:
            reasons.append("Haltedauer unter einem Jahr, steuerliche Frist beachten")
        statuses.append(PurchaseStatus(
            name=buy.name or names.get(buy.product_id, f"Produkt {buy.product_id}"),
            product_id=buy.product_id,
            bought_on=buy.date,
            paid_eur=paid,
            value_eur=value,
            change=change,
            held_days=held,
            one_year_on=(bought + timedelta(days=366)).isoformat(),
            note=buy.note,
            product_id_sub=buy.sub_type,
            change7=change7,
            sell_signal=bool(reasons) and not reasons[0].startswith("Haltedauer"),
            sell_advice="; ".join(reasons),
            id=getattr(buy, "id", ""),
            key=getattr(buy, "key", ""),
            quantity=buy.quantity,
        ))
    return statuses

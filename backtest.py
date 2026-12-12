"""Backtest: would the scanner's signals have paid off 30 days later?

Uses only the prices already stored in the database. Needs at least ~60 days of data
to say anything; with the TCGCSV price archive it could be backfilled (see CLAUDE.md, phase 4).
"""
from __future__ import annotations

import bisect
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from .config import Settings
from .signals import CardSnapshot, evaluate

BUCKETS = [(45, 59), (60, 74), (75, 100)]


@dataclass
class BacktestResult:
    days_tested: int
    signals: int
    rows: list[tuple[str, int, float | None, float | None]]  # bucket, count, avg return, share up


def run(conn: sqlite3.Connection, settings: Settings, horizon_days: int = 30) -> BacktestResult:
    series: dict[tuple[int, str], list[tuple[str, float, float | None]]] = defaultdict(list)
    names: dict[int, tuple[str, str | None, str | None]] = {}
    for row in conn.execute("SELECT product_id, name, number, rarity FROM products"):
        names[row["product_id"]] = (row["name"], row["number"], row["rarity"])
    for row in conn.execute(
        """SELECT product_id, sub_type, day, COALESCE(market, mid) AS price, low FROM prices
           WHERE (product_id, sub_type) IN (
               SELECT product_id, sub_type FROM prices GROUP BY product_id, sub_type
               HAVING MAX(COALESCE(market, mid)) >= ?)
           ORDER BY day""",
        (settings.scan_min_market_usd,),
    ):
        if row["price"] is not None:
            series[(row["product_id"], row["sub_type"])].append((row["day"], row["price"], row["low"]))

    all_days = sorted({entry[0] for values in series.values() for entry in values})
    if not all_days:
        return BacktestResult(0, 0, [])
    last_day = date.fromisoformat(all_days[-1])
    test_days = [d for d in all_days if date.fromisoformat(d) + timedelta(days=horizon_days) <= last_day]
    if len(test_days) > 120:
        test_days = test_days[::3]  # long histories: every third day is enough and keeps the run short

    day_lists = {key: [entry[0] for entry in values] for key, values in series.items()}
    returns: dict[tuple[int, int], list[float]] = defaultdict(list)
    last_signal: dict[tuple[int, str], date] = {}
    signals = 0
    for day in test_days:
        today = date.fromisoformat(day)
        target_day = (today + timedelta(days=horizon_days)).isoformat()
        for key, values in series.items():
            day_list = day_lists[key]
            index = bisect.bisect_right(day_list, day) - 1
            if index < 0 or values[index][0] != day:
                continue
            price = values[index][1]
            if price < settings.scan_min_market_usd:
                continue
            name, number, rarity = names.get(key[0], ("", None, None))
            snapshot = CardSnapshot(
                product_id=key[0], sub_type=key[1], name=name, number=number, group_name=None,
                rarity=rarity, url=None, market_usd=price, low_usd=values[index][2],
                history=[(entry[0], entry[1]) for entry in values[max(0, index - 45): index + 1]],
            )
            ev = evaluate(snapshot, settings, today, usd_to_eur=1.0)
            if ev.score < settings.scan_alert_threshold or ev.stop:
                continue
            previous = last_signal.get(key)
            if previous is not None and (today - previous).days < settings.realert_days:
                continue
            future_index = bisect.bisect_left(day_list, target_day)
            if future_index >= len(values):
                continue
            future_day = date.fromisoformat(values[future_index][0])
            if (future_day - today).days > horizon_days + 5:
                continue
            last_signal[key] = today
            signals += 1
            change = values[future_index][1] / price - 1
            for bucket in BUCKETS:
                if bucket[0] <= ev.score <= bucket[1]:
                    returns[bucket].append(change)

    rows = []
    for bucket in BUCKETS:
        values = returns.get(bucket, [])
        avg = statistics.mean(values) if values else None
        share_up = sum(1 for v in values if v > 0) / len(values) if values else None
        rows.append((f"{bucket[0]}–{bucket[1]}", len(values), avg, share_up))
    return BacktestResult(days_tested=len(test_days), signals=signals, rows=rows)

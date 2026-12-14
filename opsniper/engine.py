"""Turn stored prices into evaluations, alerts and report sections."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import db, features, meta
from . import model as model_lib
from .config import Settings, WatchItem
from .signals import CardSnapshot, Evaluation, evaluate


@dataclass
class Analysis:
    day: str
    usd_to_eur: float
    watch: list[Evaluation] = field(default_factory=list)
    unmatched_watch: list[WatchItem] = field(default_factory=list)
    scanner: list[Evaluation] = field(default_factory=list)
    spikes: list[Evaluation] = field(default_factory=list)
    biggest_drops: list[Evaluation] = field(default_factory=list)
    tracked_cards: int = 0
    history_days: int = 0
    model_meta: dict | None = None
    extra: dict = field(default_factory=dict)


def load_snapshots(conn: sqlite3.Connection, day: str, lookback_days: int = 95) -> list[CardSnapshot]:
    since = (date.fromisoformat(day) - timedelta(days=lookback_days)).isoformat()
    history: dict[tuple[int, str], list[tuple[str, float]]] = defaultdict(list)
    for row in conn.execute(
        """SELECT product_id, sub_type, day, COALESCE(market, mid) AS price FROM prices
           WHERE day >= ? AND day <= ? ORDER BY day""",
        (since, day),
    ):
        if row["price"] is not None:
            history[(row["product_id"], row["sub_type"])].append((row["day"], row["price"]))

    snapshots = []
    for row in db.priced_items_on(conn, day):
        key = (row["product_id"], row["sub_type"])
        snapshots.append(
            CardSnapshot(
                product_id=row["product_id"],
                sub_type=row["sub_type"],
                name=row["name"],
                number=row["number"],
                group_name=row["group_name"],
                rarity=row["rarity"],
                url=row["url"],
                market_usd=row["market"] if row["market"] is not None else row["mid"],
                low_usd=row["low"],
                history=history.get(key, []),
                group_published_on=row["published_on"],
            )
        )
    return snapshots


def model_probabilities(bundle: dict | None, snapshots: list[CardSnapshot], settings: Settings,
                        meta_history=None) -> dict:
    """Probability per (product_id, sub_type) from the learning model, if one is available."""
    if bundle is None or not snapshots:
        return {}
    keys, rows = [], []
    for s in snapshots:
        if len(s.history) < 15 or s.market_usd is None:
            continue
        days = [d for d, _ in s.history]
        prices = [p for _, p in s.history]
        rows.append(features.compute(days, prices, len(days) - 1, s.low_usd, s.name, s.group_name, s.sub_type,
                                     s.group_published_on, settings.tier1_keywords, number=s.number,
                                     meta_history=meta_history))
        keys.append((s.product_id, s.sub_type))
    return dict(zip(keys, model_lib.predict(bundle, rows)))


def analyse(conn: sqlite3.Connection, settings: Settings, watchlist: list[WatchItem], day: str,
            usd_to_eur: float, bundle: dict | None = None) -> Analysis:
    today = date.fromisoformat(day)
    analysis = Analysis(day=day, usd_to_eur=usd_to_eur, model_meta=bundle["meta"] if bundle else None)
    snapshots = load_snapshots(conn, day)
    analysis.tracked_cards = len(snapshots)
    row = conn.execute("SELECT COUNT(DISTINCT day) AS n FROM prices").fetchone()
    analysis.history_days = row["n"] if row else 0

    watch_pairs: list[tuple[WatchItem, CardSnapshot]] = []
    for item in watchlist:
        matches = [
            s for s in snapshots
            if item.matches({"product_id": s.product_id, "number": s.number, "name": s.name})
            and item.matches_sub_type(s.sub_type)
        ]
        if not matches:
            analysis.unmatched_watch.append(item)
        watch_pairs.extend((item, s) for s in matches)
    watched_keys = {(s.product_id, s.sub_type) for _, s in watch_pairs}
    candidates = [
        s for s in snapshots
        if (s.product_id, s.sub_type) not in watched_keys
        and s.market_usd is not None and s.market_usd >= settings.scan_min_market_usd
    ]

    history = meta.MetaHistory.load(conn) if bundle is not None else None
    probs = model_probabilities(bundle, [s for _, s in watch_pairs] + candidates, settings, meta_history=history)
    analysis.watch = [
        evaluate(s, settings, today, usd_to_eur, watch=item, model_prob=probs.get((s.product_id, s.sub_type)))
        for item, s in watch_pairs
    ]
    evaluated = [
        evaluate(s, settings, today, usd_to_eur, model_prob=probs.get((s.product_id, s.sub_type)))
        for s in candidates
    ]

    analysis.scanner = sorted(
        (ev for ev in evaluated if ev.score >= settings.scan_alert_threshold and not ev.stop),
        key=lambda ev: (-ev.score, -(ev.discount or 0)),
    )
    analysis.spikes = sorted(
        (ev for ev in evaluated + analysis.watch if ev.change7 is not None and ev.change7 >= settings.spike_7d),
        key=lambda ev: -(ev.change7 or 0),
    )[:15]
    analysis.biggest_drops = sorted(
        (ev for ev in evaluated if ev.tier1 and ev.discount is not None and ev.discount > 0),
        key=lambda ev: -(ev.discount or 0),
    )[:15]
    analysis.watch.sort(key=lambda ev: -ev.score)
    return analysis


def select_alerts(conn: sqlite3.Connection, analysis: Analysis, settings: Settings) -> list[tuple[str, Evaluation]]:
    """Pick what to send now, skipping repeats of recent alerts unless the price fell further."""
    candidates: list[tuple[str, Evaluation]] = []
    for ev in analysis.watch:
        if not ev.stop and ev.score >= settings.watch_alert_threshold:
            candidates.append(("watch", ev))
    for ev in analysis.scanner:
        candidates.append(("scanner", ev))

    chosen = []
    today = date.fromisoformat(analysis.day)
    for kind, ev in candidates:
        previous = db.last_alert(conn, ev.card.product_id, ev.card.sub_type, kind)
        if previous is not None:
            days_since = (today - date.fromisoformat(previous["day"])).days
            cheaper = ev.card.market_usd is not None and ev.card.market_usd <= previous["price_usd"] * 0.95
            if days_since < settings.realert_days and not cheaper:
                continue
        chosen.append((kind, ev))
        if len(chosen) >= settings.max_alerts_per_run:
            break
    return chosen


def remember_alerts(conn: sqlite3.Connection, day: str, alerts: list[tuple[str, Evaluation]]) -> None:
    for kind, ev in alerts:
        db.record_alert(conn, day, ev.card.product_id, ev.card.sub_type, kind, ev.score, ev.card.market_usd or 0.0)
    conn.commit()

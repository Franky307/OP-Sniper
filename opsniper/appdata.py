"""Data for the phone app (static page on GitHub Pages).

The daily run writes `app-daily.json`, the display sniper `app-displays.json`. The page merges both and shows
a feed sorted by the strategy's priorities, plus one tab per category. Prices go out in euros.

Feed priorities (lower = more important), matching the strategy ranking in CLAUDE.md:
  0  sell signals for own purchases (time-critical)
  1  tournament prize cards with a buy signal (real scarcity)
  2  new premium products: pre-order at retail price
  3  watchlist and chase cards at or below target
  5  displays and sealed below market (Cardmarket, eBay, fixed-limit watches)
Price spikes (rule 4) are warnings, not actions: they appear in the watchlist tab only.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cardmarket
from .fmt import cardmarket_search_url

GROUPS = {
    0: "Verkaufen prüfen",
    1: "Turnierkarten",
    2: "Premium zum UVP",
    3: "Watchlist und Chase-Karten",
    5: "Displays und Sealed",
}


def _eur(usd: float | None, rate: float) -> float | None:
    return round(usd * rate, 2) if usd is not None else None


def _r(value: float | None, digits: int = 3) -> float | None:
    return round(value, digits) if value is not None else None


def evaluation(ev, rate: float) -> dict:
    card = ev.card
    return {
        "name": card.name,
        "number": card.number,
        "set": card.group_name,
        "rarity": card.rarity,
        "sub_type": card.sub_type,
        "market_eur": _eur(card.market_usd, rate),
        "low_eur": _eur(card.low_usd, rate),
        "median30_eur": _eur(ev.median30_usd, rate),
        "discount": _r(ev.discount),
        "change7": _r(ev.change7),
        "score": ev.score,
        "reasons": list(ev.reasons),
        "warnings": list(ev.warnings),
        "stop": ev.stop,
        "target_hit": ev.target_hit,
        "target_eur": ev.watch.target_eur if ev.watch else None,
        "model_prob": _r(ev.model_prob, 2),
        "links": {"Cardmarket": cardmarket_search_url(card.name, card.number),
                  **({"TCGplayer": card.url} if card.url else {})},
    }


def prize_card(c, rate: float) -> dict:
    return {
        "name": c.product_name,
        "number": c.number,
        "event": c.entry.event,
        "placement": c.entry.placement,
        "stars": c.stars,
        "star_notes": list(c.star_notes),
        "phase": c.phase,
        "weeks_listed": c.weeks_listed,
        "market_eur": _eur(c.market_usd, rate),
        "median30_eur": _eur(c.median30_usd, rate),
        "discount": _r(c.discount),
        "change7": _r(c.change7),
        "signal": c.buy_signal,
        "advice": c.advice,
        "links": {"Cardmarket": cardmarket_search_url(c.product_name, c.number), **c.links,
                  **({"TCGplayer": c.url} if c.url else {})},
    }


def _feed_item(prio: int, kind: str, title: str, price_eur: float | None, detail: str, strength: float,
               reasons: list[str] | None = None, warnings: list[str] | None = None,
               links: dict | None = None, badge: str = "") -> dict:
    return {"prio": prio, "group": GROUPS[prio], "kind": kind, "title": title, "price_eur": price_eur,
            "detail": detail, "strength": round(strength, 3), "reasons": reasons or [], "warnings": warnings or [],
            "links": links or {}, "badge": badge}


def daily_payload(analysis, stats, bought, prize_cards, unmatched, collections, sealed, summary, settings,
                  generated_at: datetime | None = None, plans: dict | None = None, product_info: dict | None = None,
                  cardmarket_cards: int = 0) -> dict:
    rate = analysis.usd_to_eur
    generated_at = generated_at or datetime.now(timezone.utc)
    feed = []

    for p in bought:
        if p.sell_signal:
            feed.append(_feed_item(0, "sell", p.name, p.value_eur, p.sell_advice, (p.change or 0),
                                   links={"Cardmarket": cardmarket_search_url(p.name)},
                                   badge=f"{p.change * 100:+.0f} %" if p.change is not None else ""))

    prize_ids = {(c.product_id, c.sub_type) for c in prize_cards if c.buy_signal}
    for c in prize_cards:
        if c.buy_signal:
            feed.append(_feed_item(1, "prize", c.product_name, _eur(c.market_usd, rate), c.advice,
                                   c.stars * 10 + (c.discount or 0) * 10, reasons=list(c.star_notes),
                                   links=prize_card(c, rate)["links"], badge="★" * c.stars))

    for col in collections:
        if col.is_new:
            detail = "Neu aufgetaucht: zum UVP vorbestellen, nie beim Scalper."
            if col.ratio:
                detail += f" Inhalt aktuell rund das {col.ratio:.1f}-Fache des UVP.".replace(".", ",", 1)
            feed.append(_feed_item(2, "product", col.label, _eur(col.msrp_usd, rate), detail, col.ratio or 0,
                                   links={"Cardmarket": cardmarket_search_url(col.label)}))
    for s in sealed:
        if s.is_new:
            feed.append(_feed_item(2, "product", s.name, _eur(s.market_usd, rate),
                                   "Neues Sealed-Produkt: nur zum Ladenpreis kaufen.", 0,
                                   links={"Cardmarket": cardmarket_search_url(s.name)}))

    shown = set(prize_ids)  # a card appears once in the feed, in its most important group
    for ev in analysis.watch:
        key = (ev.card.product_id, ev.card.sub_type)
        if not ev.stop and ev.score >= settings.watch_alert_threshold and key not in shown:
            shown.add(key)
            e = evaluation(ev, rate)
            feed.append(_feed_item(3, "watch", ev.card.name, e["market_eur"],
                                   "Zielpreis erreicht" if ev.target_hit else "Watchlist-Karte mit Kaufsignal",
                                   ev.score, ev.reasons, ev.warnings, e["links"], badge=f"{ev.score} P."))
    for ev in analysis.scanner:
        key = (ev.card.product_id, ev.card.sub_type)
        if not ev.stop and ev.score >= settings.scan_alert_threshold and key not in shown:
            shown.add(key)
            e = evaluation(ev, rate)
            feed.append(_feed_item(3, "scanner", ev.card.name, e["market_eur"], "Scanner-Fund", ev.score - 5,
                                   ev.reasons, ev.warnings, e["links"], badge=f"{ev.score} P."))

    for s in sealed:
        if s.buy_signal:
            feed.append(_feed_item(5, "sealed", s.name, _eur(s.market_usd, rate), s.advice,
                                   (s.discount30 or 0) * 10, links={"Cardmarket": cardmarket_search_url(s.name)}))

    if plans:
        by_name = {pl["tcg_name"]: pl for tier in plans.values() for pl in tier}
        for entry in feed:
            pl = by_name.get(entry["title"])
            if pl:
                entry["tcg_name"] = entry["title"]
                entry["title"] = pl["title"]
                entry["image"] = pl.get("image")
                entry["target_eur"] = pl.get("target_eur")
                entry["links"] = {**entry["links"], **pl["links"]}

    meta = analysis.model_meta or {}
    metrics = meta.get("metrics") or {}
    return {
        "kind": "daily",
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "day": analysis.day,
        "usd_to_eur": rate,
        "tracked_cards": analysis.tracked_cards,
        "history_days": analysis.history_days,
        "thresholds": {"watch": settings.watch_alert_threshold, "scanner": settings.scan_alert_threshold},
        "model": {"active": bool(meta), "trained_at": (meta.get("trained_at") or "")[:10] or None,
                  "auc": _r(metrics.get("auc"), 2), "top10_hit_rate": _r(metrics.get("top10_hit_rate"), 2),
                  "base_rate": _r(metrics.get("base_rate"), 2)},
        "feed": feed,
        "plans": plans or {"must": [], "nice": []},
        "promos": (product_info or {}).get("promos", []),
        "calendar": (product_info or {}).get("calendar", []),
        "cardmarket_cards": cardmarket_cards,
        "prize_cards": [prize_card(c, rate) for c in prize_cards],
        "prize_unmatched": [e.name for e in unmatched],
        "watch": [evaluation(ev, rate) for ev in analysis.watch],
        "watch_unmatched": [w.name for w in analysis.unmatched_watch],
        "scanner": [evaluation(ev, rate) for ev in analysis.scanner[:30]],
        "spikes": [evaluation(ev, rate) for ev in analysis.spikes[:20]],
        "drops": [evaluation(ev, rate) for ev in analysis.biggest_drops[:20]],
        "collections": [{"label": c.label, "cards": c.cards, "value_eur": _eur(c.value_usd, rate),
                         "msrp_eur": _eur(c.msrp_usd, rate), "ratio": _r(c.ratio, 2), "first_seen": c.first_seen,
                         "is_new": c.is_new} for c in collections],
        "collections_summary": {k: _r(v, 2) if isinstance(v, float) else v for k, v in (summary or {}).items()},
        "sealed": [{"name": s.name, "set": s.group_name, "market_eur": _eur(s.market_usd, rate),
                    "first_price_eur": _eur(s.first_price_usd, rate), "weeks_listed": s.weeks_listed,
                    "change_since_start": _r(s.change_since_start), "discount30": _r(s.discount30),
                    "is_new": s.is_new, "signal": s.buy_signal, "advice": s.advice} for s in sealed],
        "purchases": [{"name": p.name, "bought_on": p.bought_on, "paid_eur": p.paid_eur, "value_eur": p.value_eur,
                       "change": _r(p.change), "held_days": p.held_days, "one_year_on": p.one_year_on,
                       "note": p.note, "sell_signal": p.sell_signal, "sell_advice": p.sell_advice}
                      for p in bought],
        "stats": [{"kind": s.kind, "horizon_days": s.horizon_days, "count": s.count,
                   "avg_return": _r(s.avg_return), "share_up": _r(s.share_up)} for s in stats],
    }


def displays_payload(conn: sqlite3.Connection, settings, stats, refs: dict, now: datetime | None = None,
                     hit_days: int = 7) -> dict:
    """Cardmarket box prices, per-display overview and recent eBay hits from the display database."""
    now = now or datetime.now(timezone.utc)
    guide_day = cardmarket.latest_day(conn)
    boxes = []
    if guide_day:
        for ref in cardmarket.boxes(conn, guide_day):
            gap = 1 - ref.low / ref.trend if ref.low and ref.trend else None
            boxes.append({"name": ref.name, "low_eur": ref.low, "trend_eur": ref.trend, "gap": _r(gap),
                          "deal": bool(gap is not None and gap >= settings.cardmarket_discount
                                       and (ref.trend or 0) >= settings.cardmarket_min_trend),
                          "link": cardmarket_search_url(ref.name)})

    overview = []
    for item in stats:
        ref = item.ref
        overview.append({"name": item.search.name, "ebay_listings": item.listings, "ebay_median_eur": item.median,
                         "ebay_cheapest_eur": item.cheapest, "cm_trend_eur": ref.trend if ref else None,
                         "cm_low_eur": ref.low if ref else None, "limit_eur": _r(item.line, 2), "basis": item.basis,
                         "note": item.search.note})
    if not overview:  # no eBay access yet: still show the configured displays with their Cardmarket prices
        for name, ref in refs.items():
            overview.append({"name": name, "ebay_listings": None, "ebay_median_eur": None, "ebay_cheapest_eur": None,
                             "cm_trend_eur": ref.trend, "cm_low_eur": ref.low, "limit_eur": None,
                             "basis": "cardmarket", "note": ""})

    since = (now - timedelta(days=hit_days)).isoformat(timespec="seconds")
    hits, feed = [], []
    for row in conn.execute("SELECT * FROM ebay_hits WHERE seen >= ? ORDER BY seen DESC", (since,)):
        if row["kind"] == "auction" and row["ends"] and row["ends"] < now.isoformat(timespec="seconds"):
            continue
        hit = {"display": row["search"], "kind": row["kind"], "title": row["title"], "url": row["url"],
               "total_eur": row["total"], "limit_eur": row["line"], "reason": row["reason"],
               "warnings": json.loads(row["warnings"] or "[]"), "seen": row["seen"], "ends": row["ends"]}
        hits.append(hit)
        label = {"fixed": "eBay Sofort-Kaufen", "auction": "eBay-Auktion", "offer": "eBay Preisvorschlag"}[row["kind"]]
        feed.append(_feed_item(5, "ebay", row["search"], row["total"], f"{label}: {row['reason']}",
                               (1 - row["total"] / row["line"]) * 10 if row["line"] else 0,
                               warnings=hit["warnings"], links={"Zum Angebot": row["url"]}))
    for box in boxes:
        if box["deal"]:
            feed.append(_feed_item(5, "cardmarket", box["name"], box["low_eur"],
                                   f"Cardmarket: günstigstes Angebot {box['gap'] * 100:.0f} % unter Trend "
                                   "(Stand der Nacht, ohne Versand)", box["gap"] * 10,
                                   links={"Cardmarket": box["link"]}))
    return {
        "kind": "displays",
        "generated_at": now.isoformat(timespec="seconds"),
        "guide_day": guide_day,
        "boxes": boxes,
        "displays": overview,
        "hits": hits,
        "feed": feed,
    }


def write(path: str | Path, payload: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return path

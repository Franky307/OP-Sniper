"""Data for the phone app (static page on GitHub Pages).

The daily run writes `app-daily.json`, the display sniper `app-displays.json`, and the app build merges the calendar
into `releases.json`. Every actionable entry carries a `score` (0 to 100): the app's first tab lists all of them in
one order, so the most important thing to buy or to know is always on top.

Rough score bands: 95 sell signal, 84 to 90 pre-order open, 70 to 94 must-have below market, 76 to 85 display deals,
60 to 66 releases soon or newly announced, 40 to 60 nice-to-have and other deals.
Price spikes are warnings, never buys: they appear in the watchlist tab only.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cardmarket, displays, plan
from .fmt import cardmarket_search_url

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


def _feed_item(score: int, kind: str, label: str, title: str, price_eur: float | None, detail: str,
               reasons: list[str] | None = None, warnings: list[str] | None = None, links: dict | None = None,
               badge: str = "", image: str | None = None, target_eur: float | None = None, copy: str | None = None,
               tier: str = "must") -> dict:
    return {"score": int(score), "kind": kind, "label": label, "title": title, "price_eur": price_eur,
            "detail": detail, "reasons": reasons or [], "warnings": warnings or [], "links": links or {},
            "badge": badge, "image": image, "target_eur": target_eur, "copy": copy, "tier": tier}


PLAN_LABELS = {"prize": "Turnierkarte", "chase": "Chase-Karte", "watch": "Watchlist", "own": "Deine Auswahl",
               "art": "Artwork", "special": "Besondere Promo"}


def daily_payload(analysis, stats, bought, prize_cards, unmatched, collections, sealed, summary, settings,
                  generated_at: datetime | None = None, plans: dict | None = None, promos: list | None = None,
                  releases: list | None = None, cardmarket_cards: int = 0,
                  display_plans: list | None = None, wishlist_choices: dict | None = None,
                  market_data: dict | None = None, meta_report: dict | None = None) -> dict:
    rate = analysis.usd_to_eur
    generated_at = generated_at or datetime.now(timezone.utc)
    plans = plans or {"must": [], "nice": []}
    feed = []

    for p in bought:
        if p.sell_signal:
            feed.append(_feed_item(95, "sell", "Verkaufen prüfen", p.name, p.value_eur, p.sell_advice,
                                   links={"Cardmarket": cardmarket_search_url(p.name)},
                                   badge=f"{p.change * 100:+.0f} %" if p.change is not None else ""))
    for tier in ("must", "nice"):
        for pl in plans.get(tier, []):
            if pl["status"] != "buy":
                continue
            label = ("Must-have: " if tier == "must" else "Nice-to-have: ") + PLAN_LABELS.get(pl["kind"], "Karte")
            below = f"{pl['below_market'] * 100:.0f} % unter Marktpreis" if pl.get("below_market") else "unter dem Ziel"
            feed.append(_feed_item(pl["score"], pl["kind"], label, pl["title"], pl["price_now_eur"], below,
                                   reasons=[x for x in [pl.get("event"), pl.get("placement")] if x] + pl["strategy"][:2],
                                   links=pl["links"], badge="★" * (pl["stars"] or 0), image=pl.get("image"),
                                   target_eur=pl.get("target_eur"), copy=pl.get("code"), tier=tier))
    for pr in promos or []:
        if pr["status"] == "buy":
            feed.append(_feed_item(pr["score"], "promo", "Must-have: Promo-Set", pr["name"], pr["low_eur"], pr["advice"],
                                   links=pr["links"], image=pr.get("image"), copy=pr["name"]))
    for s in sealed:
        if s.buy_signal:
            feed.append(_feed_item(50, "sealed", "Sealed", s.name, _eur(s.market_usd, rate), s.advice,
                                   links={"Cardmarket": cardmarket_search_url(s.name)}, tier="nice"))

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
        "repo": os.environ.get("GITHUB_REPOSITORY") or None,
        "feed": feed,
        "plans": plans,
        "display_plans": display_plans or [],
        "market": market_data or {},
        "meta": meta_report or {},
        "wishlist": {str(k): v for k, v in (wishlist_choices or {}).items()},
        "promos": promos or [],
        "releases_auto": releases or [],
        "cardmarket_cards": cardmarket_cards,
        "prize_missing": [{**{k: m[k] for k in ("name", "status", "last_day", "similar")},
                           "low_eur": _eur(m["low_usd"], rate)} for m in unmatched],
        "watch": [evaluation(ev, rate) for ev in analysis.watch],
        "watch_unmatched": [w.name for w in analysis.unmatched_watch],
        "scanner": [evaluation(ev, rate) for ev in analysis.scanner[:30]],
        "spikes": [evaluation(ev, rate) for ev in analysis.spikes[:20]],
        "purchases": [{"name": p.name, "product_id": p.product_id, "id": p.id or None, "key": p.key or None,
                       "quantity": p.quantity, "bought_on": p.bought_on, "paid_eur": p.paid_eur, "value_eur": p.value_eur,
                       "change": _r(p.change), "held_days": p.held_days, "one_year_on": p.one_year_on,
                       "note": p.note, "sell_signal": p.sell_signal, "sell_advice": p.sell_advice}
                      for p in bought],
        "stats": [{"kind": s.kind, "horizon_days": s.horizon_days, "count": s.count,
                   "avg_return": _r(s.avg_return), "share_up": _r(s.share_up)} for s in stats],
    }


def releases_payload(auto: list[dict], calendar: list[dict], today: str) -> dict:
    releases = plan.merge_releases(auto, calendar, today)
    feed = []
    for r in releases:
        if r["status"] in ("preorder", "soon") or (r["status"] == "announced" and r["score"] >= 60):
            dated = r.get("release") and plan.DATE_RE.fullmatch(r["release"])
            when = f"erscheint {datetime.fromisoformat(r['release']).strftime('%d.%m.%Y')}" if dated else "Termin offen"
            detail = {"preorder": "Vorbestellungen laufen", "soon": "Erscheint in den nächsten zwei Wochen",
                      "announced": "Neu angekündigt"}[r["status"]] + f", {when}"
            feed.append(_feed_item(r["score"], "release", "Release: " + r["status_label"], r["name"], r.get("lowest_eur"),
                                   detail, reasons=[x for x in [r.get("preorder"), r.get("price")] if x],
                                   links=r["links"], image=r.get("image")))
    return {"kind": "releases", "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "today": today, "releases": releases, "feed": feed}


def displays_payload(conn: sqlite3.Connection, settings, stats, refs: dict, now: datetime | None = None,
                     hit_days: int = 7, searches: list | None = None) -> dict:
    """Cardmarket box prices, per-display overview and recent eBay hits from the display database."""
    now = now or datetime.now(timezone.utc)
    guide_day = cardmarket.latest_day(conn)
    boxes = []
    if guide_day:
        added = {r[0]: (r[1] or "")[:10] for r in conn.execute("SELECT id_product, date_added FROM cm_products")}
        new_since = (now - timedelta(days=120)).date().isoformat()
        for ref in cardmarket.boxes(conn, guide_day):
            gap = 1 - ref.low / ref.trend if ref.low and ref.trend else None
            boxes.append({"name": ref.name, "id": ref.id_product, "low_eur": ref.low, "trend_eur": ref.trend, "gap": _r(gap),
                          "added": added.get(ref.id_product), "new": added.get(ref.id_product, "") >= new_since,
                          "deal": bool(gap is not None and gap >= settings.cardmarket_discount
                                       and (ref.trend or 0) >= settings.cardmarket_min_trend),
                          "link": cardmarket_search_url(ref.name)})

    def target(search, ref) -> float | None:
        """Target price incl. shipping for any offer: Cardmarket trend minus the display's discount, capped by
        `max_price_eur`. (The eBay buy limit is stricter: eBay must also beat the cheapest Cardmarket offer.)"""
        bounds = [x for x in [ref.trend * (1 - search.discount) if ref and ref.trend else None, search.max_price_eur] if x]
        return _r(min(bounds), 2) if bounds else None

    overview = []
    for item in stats:
        ref = item.ref
        overview.append({"name": item.search.name, "ebay_listings": item.listings, "ebay_median_eur": item.median,
                         "ebay_cheapest_eur": item.cheapest, "cm_trend_eur": ref.trend if ref else None,
                         "cm_low_eur": ref.low if ref else None, "cm_name": ref.name if ref else None,
                         "cm_id": ref.id_product if ref else None,
                         "limit_eur": _r(item.line, 2), "target_eur": target(item.search, ref), "basis": item.basis,
                         "max_price_eur": item.search.max_price_eur,
                         "note": item.search.note, "offers": item.offers})
    if not overview:  # no eBay access yet: still show the configured displays with Cardmarket prices and buy limit
        for search in searches or []:
            ref = refs.get(search.name)
            line, basis = displays._line(search, None, ref, settings)
            overview.append({"name": search.name, "ebay_listings": None, "ebay_median_eur": None,
                             "ebay_cheapest_eur": None, "cm_trend_eur": ref.trend if ref else None,
                             "cm_low_eur": ref.low if ref else None, "cm_name": ref.name if ref else None,
                             "cm_id": ref.id_product if ref else None,
                             "limit_eur": _r(line, 2), "target_eur": target(search, ref), "basis": basis,
                             "max_price_eur": search.max_price_eur,
                             "note": search.note, "offers": []})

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
        gap = (1 - row["total"] / row["line"]) if row["line"] else 0
        score = (84 if row["kind"] == "auction" else 80) + min(max(gap, 0), 0.2) * 25
        feed.append(_feed_item(score, "ebay", "Must-have: Display · " + label, row["search"], row["total"],
                               row["reason"], warnings=hit["warnings"], links={"Zum Angebot": row["url"]}))
    mine = {item["cm_name"] for item in overview if item.get("cm_name")}
    for box in boxes:
        if box["deal"]:
            own = box["name"] in mine
            feed.append(_feed_item((78 if own else 52) + min(box["gap"], 0.3) * 25, "cardmarket",
                                   ("Must-have: Display" if own else "Display") + " · Cardmarket", box["name"],
                                   box["low_eur"], f"Günstigstes Angebot {box['gap'] * 100:.0f} % unter Trend "
                                   "(Stand der Nacht, ohne Versand)", links={"Cardmarket": box["link"]},
                                   copy=box["name"], tier="must" if own else "nice"))
    return {
        "kind": "displays",
        "generated_at": now.isoformat(timespec="seconds"),
        "guide_day": guide_day,
        "cm_shipping_eur": settings.cardmarket_shipping_eur,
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

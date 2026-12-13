"""Buying plans for the phone app.

Cards are split into
- Must-have: prize cards with 4 or more stars (Top 8 and better, serial numbered, regional winners) and
  watchlist entries marked `tier1`,
- Nice-to-have: prize cards with 2 or 3 stars and the other watchlist entries.
One-star cards are left out: the strategy only buys them as rare bargains, the scanner still reports those.

Each card gets a target price in euros and a short buying strategy. The reference price is Cardmarket
(trend of the matching version) when known, otherwise the TCGplayer 30-day median converted to euros.

Products: all English promo products from Cardmarket with the lowest current price, linked to TCGplayer for
picture, release date and content value, plus a hand-kept calendar of upcoming releases (`calendar.toml`).
"""
from __future__ import annotations

import sqlite3
import tomllib
from datetime import date
from pathlib import Path

from . import match, prize
from .fmt import cardmarket_exact_url
from .products import is_sealed

MUST_STARS = 4
NICE_STARS = 2
WATCH_DISCOUNT = 0.15


def _images(conn: sqlite3.Connection, product_ids: list[int]) -> dict[int, dict]:
    if not product_ids:
        return {}
    marks = ",".join("?" * len(product_ids))
    rows = conn.execute(f"SELECT product_id, image_url, released_on FROM products WHERE product_id IN ({marks})",
                        product_ids)
    return {r["product_id"]: dict(r) for r in rows}


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _status(price: float | None, target: float | None, phase: str, spiking: bool, no_snipe: bool) -> tuple[str, str]:
    """(key, label) for the card's buying status."""
    if no_snipe:
        return "skip", "Nicht snipen"
    if spiking:
        return "wait", "Warten: Preissprung"
    if phase == "Ausgabe läuft":
        return "wait", "Warten: Ausgabe läuft"
    if price is not None and target is not None and price <= target:
        return "buy", "Kaufen"
    return "watch", "Beobachten"


def _strategy(kind: str, stars: int, phase: str, target: float | None, cm: dict | None, reissued: bool,
              spiking: bool, no_snipe: bool) -> list[str]:
    if no_snipe:
        return ["Champion- und Siegerkarten nicht snipen: viele Fälschungen. Nur über Auktionshäuser mit Echtheitsprüfung."]
    lines = []
    goal = f"{target:,.0f} €".replace(",", ".") if target else "deinen Zielpreis"
    if spiking:
        lines.append("Gerade Preissprung: nicht hinterherkaufen. Warten, bis der Preis wieder fällt.")
    if kind == "prize":
        if phase == "Ausgabe läuft":
            lines.append("Die Karte wird noch ausgegeben, bis etwa Woche 8 kommen weitere auf den Markt. Jetzt nur "
                         f"Schnäppchen unter {goal} mitnehmen, sonst warten.")
        elif phase == "Angebotsspitze":
            lines.append(f"Beste Zeit: Jetzt verkaufen viele Spieler. Aktiv suchen und bis {goal} kaufen.")
        else:
            lines.append(f"Etablierter Preis: Geduld. Nur kaufen, wenn ein Angebot unter {goal} auftaucht.")
        if reissued:
            lines.append("Bandai gibt sie erneut aus (Prize Wall oder Store-Events): der Preis kann weiter fallen.")
        if stars >= 5:
            lines.append("Sehr knapp: Nicht zu lange auf den perfekten Preis warten.")
    else:
        lines.append(f"Watchlist: kaufen bis {goal}. Neue Sets erst 3 bis 4 Wochen nach Release, nach dem Preisrückgang.")
    if cm:
        lines.append(f"Cardmarket: nach „{cm['code']}“ suchen ({cm['versions']} "
                     f"{'Version' if cm['versions'] == 1 else 'Versionen'}), Sprache Englisch, nach Preis "
                     "sortieren, Versand mitrechnen.")
    lines.append("eBay: Auktionen, die nachts oder unter der Woche enden, und Preisvorschlag knapp unter dem Ziel.")
    return lines


def _buy_now(status: str) -> list[str]:
    return ["Gerade unter dem Zielpreis: jetzt kaufen, gute Angebote sind schnell weg."] if status == "buy" else []


def card_plans(conn: sqlite3.Connection, prize_cards: list, watch_evals: list, by_number: dict, rate: float,
               prize_settings, spike: float) -> dict[str, list[dict]]:
    images = _images(conn, [c.product_id for c in prize_cards] + [ev.card.product_id for ev in watch_evals])
    plans: dict[str, list[dict]] = {"must": [], "nice": []}
    seen = set()

    for c in prize_cards:
        if c.stars < NICE_STARS:
            continue
        tier = "must" if c.stars >= MUST_STARS else "nice"
        market_eur = c.market_usd * rate if c.market_usd is not None else None
        cm = match.cardmarket_card(c.number, market_eur, by_number)
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or (c.median30_usd * rate if c.median30_usd else market_eur)
        target = ref * (1 - prize.required_discount(c.stars, prize_settings)) if ref else None
        price_now = (cm and cm["low_eur"]) or market_eur
        spiking = c.change7 is not None and c.change7 >= spike
        no_snipe = c.entry.placement in prize.TOP_PLACEMENTS
        status, label = _status(price_now, target, c.phase, spiking, no_snipe)
        info = images.get(c.product_id, {})
        plans[tier].append({
            "kind": "prize", "tier": tier, "title": cm["name"] if cm else c.product_name, "tcg_name": c.product_name,
            "code": c.number, "event": c.entry.event, "placement": c.entry.placement, "stars": c.stars,
            "phase": c.phase, "price_now_eur": _round(price_now), "price_source": "Cardmarket" if cm and cm["low_eur"] else "TCGplayer",
            "tcg_market_eur": _round(market_eur), "reference_eur": _round(ref), "target_eur": _round(target),
            "status": status, "status_label": label,
            "gap_eur": _round(price_now - target) if price_now is not None and target else None,
            "cardmarket": cm, "image": info.get("image_url"),
            "strategy": _buy_now(status) + _strategy("prize", c.stars, c.phase, target, cm, c.entry.reissued,
                                                    spiking, no_snipe),
            "links": {**c.links, **({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": c.url} if c.url else {})},
        })
        seen.add((c.product_id, c.sub_type))

    for ev in watch_evals:
        card = ev.card
        if (card.product_id, card.sub_type) in seen:
            continue
        tier = "must" if ev.watch and ev.watch.tier1 else "nice"
        market_eur = card.market_usd * rate if card.market_usd is not None else None
        cm = match.cardmarket_card(card.number, market_eur, by_number)
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or (ev.median30_usd * rate if ev.median30_usd else market_eur)
        target = ev.watch.target_eur if ev.watch and ev.watch.target_eur else (ref * (1 - WATCH_DISCOUNT) if ref else None)
        price_now = (cm and cm["low_eur"]) or market_eur
        spiking = ev.change7 is not None and ev.change7 >= spike
        status, label = _status(price_now, target, "", spiking, False)
        if ev.stop:
            status, label = "skip", "Kaufstopp"
        plans[tier].append({
            "kind": "watch", "tier": tier, "title": cm["name"] if cm else card.name, "tcg_name": card.name,
            "code": card.number, "event": card.group_name, "placement": None, "stars": None, "phase": None,
            "price_now_eur": _round(price_now), "price_source": "Cardmarket" if cm and cm["low_eur"] else "TCGplayer",
            "tcg_market_eur": _round(market_eur), "reference_eur": _round(ref), "target_eur": _round(target),
            "status": status, "status_label": label,
            "gap_eur": _round(price_now - target) if price_now is not None and target else None,
            "cardmarket": cm, "image": images.get(card.product_id, {}).get("image_url"),
            "strategy": _buy_now(status) + _strategy("watch", 0, "", target, cm, False, spiking, False)
                        + list(ev.warnings),
            "links": {**({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": card.url} if card.url else {})},
        })

    order = {"buy": 0, "watch": 1, "wait": 2, "skip": 3}
    for tier in plans:
        plans[tier].sort(key=lambda p: (order[p["status"]], -(p["stars"] or 0),
                                        p["gap_eur"] if p["gap_eur"] is not None else 1e9))
    return plans


def load_calendar(path: str | Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    entries = tomllib.loads(path.read_text(encoding="utf-8")).get("entry", [])
    return sorted(entries, key=lambda e: e.get("release") or e.get("date") or "9999")


def _sealed_candidates(conn: sqlite3.Connection, rate: float, day: str | None) -> list[dict]:
    rows = conn.execute(
        "SELECT p.product_id, p.name, p.number, p.image_url, p.released_on, p.presale, p.url, g.published_on, "
        "(SELECT market FROM prices x WHERE x.product_id = p.product_id ORDER BY day DESC LIMIT 1) AS market, "
        "(SELECT low FROM prices x WHERE x.product_id = p.product_id ORDER BY day DESC LIMIT 1) AS low "
        "FROM products p LEFT JOIN groups g USING (group_id)").fetchall()
    out = []
    for r in rows:
        if not is_sealed(r["name"] or "", r["number"]):
            continue
        item = dict(r)
        item["market_eur"] = _round(r["market"] * rate) if r["market"] else None
        item["low_eur"] = _round(r["low"] * rate) if r["low"] else None
        out.append(item)
    return out


def product_plans(conn: sqlite3.Connection, cm_promos: list[dict], collections: list, rate: float,
                  msrp_usd: dict, today: str, calendar: list[dict]) -> dict[str, list[dict]]:
    """Promo products with lowest price, release date, picture and a short strategy; plus the calendar."""
    sealed = _sealed_candidates(conn, rate, today)
    sealed_names = [(i, s["name"]) for i, s in enumerate(sealed)]
    col_names = [(i, c.label) for i, c in enumerate(collections)]
    promos = []
    for p in cm_promos:
        hit = match.best_match(p["name"], sealed_names)
        tcg = sealed[hit[0]] if hit else None
        col_hit = match.best_match(p["name"], col_names, threshold=0.5)
        col = collections[col_hit[0]] if col_hit else None
        msrp = next((v for k, v in msrp_usd.items() if k.lower() in p["name"].lower()), None)
        msrp_eur = msrp * rate if msrp else None
        released = (tcg or {}).get("released_on") or ((tcg or {}).get("published_on") or "")[:10] or None
        upcoming = bool(released and released > today) or bool(tcg and tcg.get("presale"))
        value_eur = col.value_usd * rate if col else None
        low = p.get("low")
        if upcoming:
            advice = "Erscheint noch: nur zum UVP vorbestellen, nie beim Scalper."
            status = "preorder"
        elif low and msrp_eur and low <= msrp_eur * 1.15:
            advice = "Nahe am UVP: guter Zeitpunkt, wenn du es haben willst."
            status = "buy"
        elif low and value_eur and value_eur >= low * 1.2:
            advice = f"Die Karten darin sind zusammen rund {value_eur:,.0f} € wert, mehr als der Preis.".replace(",", ".")
            status = "buy"
        elif low:
            advice = "Über UVP: Als versiegeltes Produkt nur mit Abschlag kaufen; einzelne Karten sind oft günstiger."
            status = "watch"
        else:
            advice = "Gerade kein Angebot auf Cardmarket."
            status = "watch"
        promos.append({
            "name": p["name"], "low_eur": low, "trend_eur": p.get("trend"), "msrp_eur": _round(msrp_eur),
            "content_value_eur": _round(value_eur), "released": released, "added": (p.get("date_added") or "")[:10],
            "upcoming": upcoming, "status": status, "advice": advice,
            "image": (tcg or {}).get("image_url"), "tcg_name": (tcg or {}).get("name"),
            "tcg_market_eur": (tcg or {}).get("market_eur"),
            "links": {"Cardmarket": cardmarket_exact_url(p["name"]),
                      **({"TCGplayer": tcg["url"]} if tcg and tcg.get("url") else {})},
        })
    order = {"preorder": 0, "buy": 1, "watch": 2}
    promos.sort(key=lambda x: (order[x["status"]], -int((x["added"] or "0").replace("-", "") or 0)))

    upcoming = []
    for entry in calendar:
        when = entry.get("release") or entry.get("date")
        if when and len(when) == 10 and when < today and not entry.get("keep"):
            continue
        hit = match.best_match(entry.get("name", ""), sealed_names, threshold=0.5)
        tcg = sealed[hit[0]] if hit else None
        upcoming.append({**entry, "image": entry.get("image") or (tcg or {}).get("image_url"),
                         "tcg_low_eur": (tcg or {}).get("low_eur")})
    return {"promos": promos, "calendar": upcoming}


def days_until(day: str | None, today: str) -> int | None:
    try:
        return (date.fromisoformat(day) - date.fromisoformat(today)).days
    except (TypeError, ValueError):
        return None

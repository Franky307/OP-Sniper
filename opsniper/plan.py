"""Buying plans for the phone app, ordered by priority.

Must-have (Franky's rules):
- every tournament prize card from Top 64 up to winner and champion, including winners of small tournaments,
- every chase card (alternate art, manga, SP, gold, secret rare ...) whose price drops below its market price,
- watchlist entries marked `tier1`,
- all English Bandai promo sets and the displays in `displays.toml` (handled in the product and display lists).
Nice-to-have: the other watchlist entries.

A card is a buy when its current price is at least `below_market` under the market price. The market price is the
Cardmarket trend of the matching version when known, otherwise the TCGplayer 30-day median in euros.

Every entry gets a `score` from 0 to 100; the app shows everything sorted by it, so the most important thing to
buy or to know is always on top.

Releases: new and upcoming sealed products found automatically on TCGplayer (presale, release date, picture)
and Cardmarket (new listings, lowest price), merged with the hand-kept `calendar.toml` (pre-order start, shops).
"""
from __future__ import annotations

import re
import sqlite3
import statistics
import tomllib
import urllib.parse
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from pathlib import Path

from . import match, prize
from .fmt import cardmarket_exact_url
from .products import is_sealed

RELEASE_WORDS = ("booster box", "display", "premium", "collection", "anniversary", "gift", "tin pack", "illustration box",
                 "double pack set", "card set", "special don", "storage box set", "extra booster")
RELEASE_EXCLUDE = ("case", "sleeved", "starter deck", "official card sleeves", "playmat only")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass
class PlanSettings:
    below_market: float = 0.10
    chase_min_eur: float = 20.0
    chase_markers: list[str] = field(default_factory=lambda: [
        "alternate art", "manga", "(sp)", "(gold)", "treasure rare", "parallel", "wanted poster", "super alternate"])
    chase_rarities: list[str] = field(default_factory=lambda: ["SEC"])
    chase_max: int = 40
    release_days: int = 120


def load_plan_settings(config_path: str | Path) -> PlanSettings:
    settings = PlanSettings()
    path = Path(config_path)
    if path.exists():
        allowed = {f.name for f in fields(PlanSettings)}
        for key, value in tomllib.loads(path.read_text(encoding="utf-8")).get("plan", {}).items():
            if key not in allowed:
                raise ValueError(f"Unbekannte Einstellung [plan] {key} in config.toml")
            setattr(settings, key, value)
    return settings


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _images(conn: sqlite3.Connection, product_ids: list[int]) -> dict[int, dict]:
    if not product_ids:
        return {}
    marks = ",".join("?" * len(product_ids))
    rows = conn.execute(f"SELECT product_id, image_url, released_on FROM products WHERE product_id IN ({marks})",
                        product_ids)
    return {r["product_id"]: dict(r) for r in rows}


def _money(value: float | None) -> str:
    return f"{value:,.0f} €".replace(",", ".") if value else "deinen Zielpreis"


def _score(kind: str, tier: str, status: str, stars: int, gap: float | None) -> int:
    base = {"prize": 70, "chase": 60, "watch": 64}.get(kind, 50) if tier == "must" else 40
    if status == "buy":
        return int(min(94, base + stars * 3 + min(max(gap or 0, 0), 0.4) * 50))
    if status == "watch":
        return max(1, base - 45)
    return max(1, base - 55)


def _tactics(cm: dict | None) -> list[str]:
    lines = []
    if cm:
        lines.append(f"Cardmarket: nach „{cm['code']}“ suchen ({cm['versions']} "
                     f"{'Version' if cm['versions'] == 1 else 'Versionen'}), Sprache Englisch, nach Preis sortieren, "
                     "Versand mitrechnen.")
    lines.append("eBay: Auktionen, die nachts oder unter der Woche enden, und Preisvorschlag knapp unter dem Ziel.")
    return lines


def _plan(kind: str, tier: str, title: str, tcg_name: str, code: str | None, image: str | None,
          price_now: float | None, price_source: str, tcg_market: float | None, ref: float | None, target: float | None,
          spiking: bool, cm: dict | None, strategy: list[str], links: dict, stars: int = 0, event: str | None = None,
          placement: str | None = None, phase: str | None = None, stop: bool = False) -> dict:
    if stop:
        status, label = "skip", "Kaufstopp"
    elif spiking:
        status, label = "wait", "Warten: Preissprung"
    elif price_now is not None and target is not None and price_now <= target:
        status, label = "buy", "Kaufen"
    else:
        status, label = "watch", "Beobachten"
    gap = (1 - price_now / ref) if price_now and ref else None
    lines = ["Gerade unter dem Marktpreis: jetzt kaufen, gute Angebote sind schnell weg."] if status == "buy" else []
    if spiking:
        lines.append("Gerade Preissprung: nicht hinterherkaufen. Warten, bis der Preis wieder fällt.")
    return {
        "kind": kind, "tier": tier, "title": title, "tcg_name": tcg_name, "code": code, "image": image,
        "event": event, "placement": placement, "stars": stars or None, "phase": phase,
        "price_now_eur": _round(price_now), "price_source": price_source, "tcg_market_eur": _round(tcg_market),
        "reference_eur": _round(ref), "target_eur": _round(target), "below_market": _round(gap),
        "gap_eur": _round(price_now - target) if price_now is not None and target else None,
        "status": status, "status_label": label, "score": _score(kind, tier, status, stars, gap),
        "cardmarket": cm, "strategy": lines + strategy + _tactics(cm), "links": links,
    }


def card_plans(conn: sqlite3.Connection, prize_cards: list, watch_evals: list, by_number: dict, rate: float,
               spike: float, settings: PlanSettings, chase: list[dict] | None = None) -> dict[str, list[dict]]:
    images = _images(conn, [c.product_id for c in prize_cards] + [ev.card.product_id for ev in watch_evals])
    plans: dict[str, list[dict]] = {"must": [], "nice": []}
    seen = set()
    keep = 1 - settings.below_market

    for c in prize_cards:
        market_eur = c.market_usd * rate if c.market_usd is not None else None
        cm = match.cardmarket_card(c.number, market_eur, by_number)
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or (c.median30_usd * rate if c.median30_usd else market_eur)
        price_now = (cm and cm["low_eur"]) or market_eur
        if c.phase == "Ausgabe läuft":
            strategy = ["Die Karte wird noch ausgegeben: bis etwa Woche 8 kommen weitere auf den Markt, der Preis "
                        "kann noch fallen."]
        elif c.phase == "Angebotsspitze":
            strategy = ["Angebotsspitze: Jetzt verkaufen viele Spieler, gute Zeit für Schnäppchen."]
        else:
            strategy = ["Etablierter Preis: Angebote unter dem Marktpreis sind selten, dann schnell sein."]
        if c.entry.reissued:
            strategy.append("Bandai gibt sie erneut aus (Prize Wall oder Store-Events): der Preis kann weiter fallen.")
        if c.entry.placement in prize.TOP_PLACEMENTS:
            strategy.append("Fälschungsrisiko bei Sieger- und Championkarten: nur mit Käuferschutz kaufen, Fotos von "
                            "Vorder- und Rückseite verlangen, Verkäuferbewertungen prüfen.")
        plans["must"].append(_plan(
            "prize", "must", cm["name"] if cm else c.product_name, c.product_name, c.number,
            images.get(c.product_id, {}).get("image_url"), price_now,
            "Cardmarket" if cm and cm["low_eur"] else "TCGplayer", market_eur, ref, ref * keep if ref else None,
            c.change7 is not None and c.change7 >= spike, cm, strategy,
            {**c.links, **({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": c.url} if c.url else {})},
            stars=c.stars, event=c.entry.event, placement=c.entry.placement, phase=c.phase))
        seen.add(c.product_id)

    for item in chase or []:
        if item["product_id"] in seen:
            continue
        seen.add(item["product_id"])
        plans["must"].append(item["plan"])

    for ev in watch_evals:
        card = ev.card
        if card.product_id in seen:
            continue
        tier = "must" if ev.watch and ev.watch.tier1 else "nice"
        market_eur = card.market_usd * rate if card.market_usd is not None else None
        cm = match.cardmarket_card(card.number, market_eur, by_number)
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or (ev.median30_usd * rate if ev.median30_usd else market_eur)
        target = ev.watch.target_eur if ev.watch and ev.watch.target_eur else (ref * keep if ref else None)
        price_now = (cm and cm["low_eur"]) or market_eur
        plans[tier].append(_plan(
            "watch", tier, cm["name"] if cm else card.name, card.name, card.number,
            images.get(card.product_id, {}).get("image_url"), price_now,
            "Cardmarket" if cm and cm["low_eur"] else "TCGplayer", market_eur, ref, target,
            ev.change7 is not None and ev.change7 >= spike, cm,
            [f"Watchlist: kaufen bis {_money(target)}. Neue Sets erst 3 bis 4 Wochen nach Release kaufen."]
            + list(ev.warnings),
            {**({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": card.url} if card.url else {})},
            event=card.group_name, stop=ev.stop))
        seen.add(card.product_id)

    for tier in plans:
        plans[tier].sort(key=lambda p: -p["score"])
    return plans


def chase_cards(conn: sqlite3.Connection, day: str, rate: float, by_number: dict, settings: PlanSettings,
                min_history_days: int = 14, spike: float = 0.30) -> list[dict]:
    """Chase cards (alternate art, manga, SP, gold, secret rare) whose price is below their market price."""
    rows = conn.execute(
        "SELECT p.product_id, p.sub_type, p.market, d.name, d.number, d.rarity, d.url, d.image_url, "
        "g.name AS group_name FROM prices p JOIN products d USING (product_id) LEFT JOIN groups g USING (group_id) "
        "WHERE p.day = ? AND d.number IS NOT NULL AND p.market IS NOT NULL AND p.market * ? >= ?",
        (day, rate, settings.chase_min_eur)).fetchall()
    markers = [m.lower() for m in settings.chase_markers]
    rarities = {r.upper() for r in settings.chase_rarities}
    candidates = [r for r in rows if (r["rarity"] or "").upper() in rarities
                  or any(m in (r["name"] or "").lower() for m in markers)]
    if not candidates:
        return []
    start = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
    week = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    history: dict[tuple, list] = {}
    ids = sorted({r["product_id"] for r in candidates})
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        marks = ",".join("?" * len(part))
        for h in conn.execute(f"SELECT product_id, sub_type, day, market FROM prices WHERE day >= ? AND day < ? "
                              f"AND product_id IN ({marks})", [start, day, *part]):
            history.setdefault((h["product_id"], h["sub_type"]), []).append((h["day"], h["market"]))
    out = []
    keep = 1 - settings.below_market
    for r in candidates:
        series = sorted(history.get((r["product_id"], r["sub_type"]), []))
        points = [m for _, m in series if m]
        if len(points) < min_history_days:
            continue
        median30 = statistics.median(points)
        week_ago = [m for d, m in series if d <= week and m]
        change7 = r["market"] / week_ago[-1] - 1 if week_ago else None
        if change7 is not None and change7 >= spike:
            continue
        market_eur = r["market"] * rate
        cm = match.cardmarket_card(r["number"], market_eur, by_number)
        tcg_dip = 1 - r["market"] / median30
        cm_dip = 1 - cm["avg7_eur"] / cm["avg30_eur"] if cm and cm.get("avg7_eur") and cm.get("avg30_eur") else None
        dip = max(tcg_dip, cm_dip or 0)
        if dip < settings.below_market:
            continue
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or median30 * rate
        price_now = (cm and cm["low_eur"]) or market_eur
        source = "Cardmarket-Verkäufe" if cm_dip is not None and cm_dip >= tcg_dip else "TCGplayer-Markt"
        plan = _plan("chase", "must", cm["name"] if cm else r["name"], r["name"], r["number"], r["image_url"],
                     price_now, "Cardmarket" if cm and cm["low_eur"] else "TCGplayer", market_eur, ref, ref * keep,
                     False, cm, [f"Chase-Karte {dip * 100:.0f} % unter ihrem üblichen Preis ({source})."],
                     {**({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": r["url"]} if r["url"] else {})},
                     event=r["group_name"])
        if plan["status"] != "buy":  # the price dipped even if the cheapest listing is not far below trend
            plan["status"], plan["status_label"] = "buy", "Kaufen"
            plan["score"] = _score("chase", "must", "buy", 0, dip)
            plan["strategy"].insert(0, "Gerade unter dem Marktpreis: jetzt kaufen, gute Angebote sind schnell weg.")
        out.append({"product_id": r["product_id"], "dip": dip, "plan": plan})
    out.sort(key=lambda x: -x["dip"])
    return out[:settings.chase_max]


def preorder_links(name: str) -> dict[str, str]:
    """Search pages to pre-order or buy; eBay sorted by lowest price including shipping."""
    q_op = urllib.parse.quote(name if "one piece" in name.lower() else f"One Piece {name}")
    return {
        "Cardmarket": cardmarket_exact_url(name),
        "idealo": f"https://www.idealo.de/preisvergleich/MainSearchProductCategory.html?q={q_op}",
        "eBay günstigste": f"https://www.ebay.de/sch/i.html?_nkw={q_op}&_sop=15",
        "Amazon": f"https://www.amazon.de/s?k={q_op}",
        "Galaxus": f"https://www.galaxus.de/de/search?q={q_op}",
    }


def _relevant_release(name: str) -> bool:
    lowered = (name or "").lower()
    return any(w in lowered for w in RELEASE_WORDS) and not any(w in lowered for w in RELEASE_EXCLUDE)


def auto_releases(conn: sqlite3.Connection, cm_new: list[dict], rate: float, today: str,
                  settings: PlanSettings) -> list[dict]:
    """New and upcoming sealed products from TCGplayer and Cardmarket, merged by name."""
    since = (date.fromisoformat(today) - timedelta(days=settings.release_days)).isoformat()
    recent = (date.fromisoformat(today) - timedelta(days=30)).isoformat()
    rows = conn.execute(
        "SELECT d.product_id, d.name, d.number, d.image_url, d.released_on, d.presale, d.url, g.published_on, "
        "(SELECT MIN(day) FROM prices x WHERE x.product_id = d.product_id) AS first_seen, "
        "(SELECT market FROM prices x WHERE x.product_id = d.product_id ORDER BY day DESC LIMIT 1) AS market, "
        "(SELECT low FROM prices x WHERE x.product_id = d.product_id ORDER BY day DESC LIMIT 1) AS low "
        "FROM products d LEFT JOIN groups g USING (group_id)").fetchall()
    releases = []
    for r in rows:
        if not is_sealed(r["name"] or "", r["number"]) or not _relevant_release(r["name"]):
            continue
        release = r["released_on"] or (r["published_on"] or "")[:10] or None
        fresh = (release and release >= recent) or bool(r["presale"]) or (r["first_seen"] and r["first_seen"] >= since)
        if not fresh:
            continue
        releases.append({
            "name": r["name"], "release": release, "image": r["image_url"], "presale": bool(r["presale"]),
            "first_seen": r["first_seen"], "tcg_market_eur": _round(r["market"] * rate) if r["market"] else None,
            "tcg_low_eur": _round(r["low"] * rate) if r["low"] else None, "cm_low_eur": None, "cm_trend_eur": None,
            "cm_name": None, "source": "TCGplayer", "tcg_url": r["url"],
        })
    names = [(i, x["name"]) for i, x in enumerate(releases)]
    for item in cm_new:
        if (item.get("date_added") or "")[:10] < since:
            continue
        hit = match.best_match(item["name"], names, threshold=0.6)
        if hit:
            target = releases[hit[0]]
        else:
            target = {"name": item["name"], "release": None, "image": None, "presale": False,
                      "first_seen": (item.get("date_added") or "")[:10], "tcg_market_eur": None, "tcg_low_eur": None,
                      "source": "Cardmarket", "tcg_url": None}
            releases.append(target)
        target.update({"cm_name": item["name"], "cm_low_eur": item.get("low"), "cm_trend_eur": item.get("trend")})
    return releases


def merge_releases(auto: list[dict], calendar: list[dict], today: str) -> list[dict]:
    """Hand-kept calendar entries (pre-order start, shops) with auto entries merged in, sorted by priority."""
    merged = []
    used = set()
    for entry in calendar:
        when = entry.get("release") or entry.get("date")
        if when and DATE_RE.fullmatch(when) and when < today and not entry.get("keep"):
            continue
        item = {**entry, "release": when, "kind": entry.get("kind", "Produkt"), "source": entry.get("source", "")}
        hit = match.best_match(entry.get("name", ""), [(i, a["name"]) for i, a in enumerate(auto) if i not in used],
                               threshold=0.5)
        if hit:
            used.add(hit[0])
            a = auto[hit[0]]
            for key in ("image", "tcg_market_eur", "tcg_low_eur", "cm_low_eur", "cm_trend_eur", "cm_name", "presale",
                        "first_seen", "tcg_url"):
                if item.get(key) in (None, ""):
                    item[key] = a.get(key)
            if not DATE_RE.fullmatch(item.get("release") or "") and a.get("release"):
                item["release"] = a["release"]
        merged.append(item)
    for i, a in enumerate(auto):
        if i not in used:
            merged.append({**a, "kind": "Display" if "booster box" in a["name"].lower() else "Promo-Set"})
    for item in merged:
        _finish_release(item, today)
    merged.sort(key=lambda x: (-x["score"], x.get("release") or "9999"))
    return merged


def _finish_release(item: dict, today: str) -> None:
    release = item.get("release")
    dated = bool(release and DATE_RE.fullmatch(release))
    days = (date.fromisoformat(release) - date.fromisoformat(today)).days if dated else None
    shops = sorted([s for s in item.get("shops") or [] if s.get("url")],
                   key=lambda s: s.get("price_eur") if s.get("price_eur") is not None else 1e9)
    item["shops"] = shops
    offers = [p for p in [item.get("cm_low_eur"), item.get("tcg_low_eur")] + [s.get("price_eur") for s in shops] if p]
    item["lowest_eur"] = min(offers) if offers else None
    start = item.get("preorder_start")
    open_now = bool(shops or item.get("cm_low_eur") or item.get("presale")) or bool(
        start and DATE_RE.fullmatch(start) and start <= today)
    fresh = (item.get("first_seen") or "") >= (date.fromisoformat(today) - timedelta(days=14)).isoformat()
    if item.get("kind") == "Event":
        status, score = "event", 55 if days is not None and 0 <= days <= 30 else 35
    elif days is not None and days < 0:
        status, score = "released", 45
    elif open_now:
        status, score = "preorder", 88 if item.get("kind") in ("Premium", "Promo-Set") else 84
    elif days is not None and days <= 14:
        status, score = "soon", 62
    else:
        status, score = "announced", 66 if fresh else 42
    item["status"], item["score"], item["days_until"] = status, score, days
    item["status_label"] = {"preorder": "Vorbestellen", "soon": "Erscheint bald", "announced": "Angekündigt",
                            "released": "Erschienen", "event": "Event"}[status]
    item["links"] = {**preorder_links(item.get("cm_name") or item["name"]),
                     **({"Bandai-Seite": item["link"]} if item.get("link") else {}),
                     **({"TCGplayer": item["tcg_url"]} if item.get("tcg_url") else {})}


def load_calendar(path: str | Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    return tomllib.loads(path.read_text(encoding="utf-8")).get("entry", [])


def _sealed_candidates(conn: sqlite3.Connection, rate: float) -> list[dict]:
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


def promo_plans(conn: sqlite3.Connection, cm_promos: list[dict], collections: list, rate: float,
                msrp_usd: dict, today: str) -> list[dict]:
    """All English promo sets (must-have) with lowest price, picture, release date and priority."""
    sealed = _sealed_candidates(conn, rate)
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
        low, trend = p.get("low"), p.get("trend")
        if upcoming:
            status, score, advice = "preorder", 86, "Erscheint noch: zum UVP vorbestellen, nie beim Scalper."
        elif low and msrp_eur and low <= msrp_eur * 1.15:
            status, score, advice = "buy", 76, "Nahe am UVP: jetzt kaufen."
        elif low and value_eur and value_eur >= low * 1.2:
            status, score = "buy", 74
            advice = f"Die Karten darin sind zusammen rund {_money(value_eur)} wert, mehr als der Preis."
        elif low and trend and low <= trend * 0.9:
            status, score = "buy", 70
            advice = f"Günstigstes Angebot {(1 - low / trend) * 100:.0f} % unter dem Marktpreis: jetzt kaufen."
        elif low:
            status, score, advice = "watch", 30, "Gerade zum Marktpreis: warten, bis ein Angebot darunter auftaucht."
        else:
            status, score, advice = "watch", 20, "Gerade kein Angebot auf Cardmarket."
        promos.append({
            "name": p["name"], "low_eur": low, "trend_eur": trend, "msrp_eur": _round(msrp_eur),
            "content_value_eur": _round(value_eur), "released": released, "added": (p.get("date_added") or "")[:10],
            "upcoming": upcoming, "status": status, "score": score, "advice": advice,
            "image": (tcg or {}).get("image_url"), "tcg_name": (tcg or {}).get("name"),
            "tcg_market_eur": (tcg or {}).get("market_eur"),
            "links": {"Cardmarket": cardmarket_exact_url(p["name"]),
                      **({"TCGplayer": tcg["url"]} if tcg and tcg.get("url") else {})},
        })
    promos.sort(key=lambda x: (-x["score"], -int((x["added"] or "0").replace("-", "") or 0)))
    return promos

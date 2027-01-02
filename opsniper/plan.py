"""Buying plans for the phone app, ordered by priority.

Must-have (Franky's rules):
- every tournament prize card from Top 64 up to winner and champion, including winners of small tournaments,
- every chase card (alternate art, manga, SP, gold, secret rare ...) whose price drops below its market price,
- watchlist entries marked `tier1`,
- all English Bandai promo sets and the displays in `displays.toml` (`display_plans`, prices from the display sniper),
- cards Franky put on his must-have list in the app (`wishlist.json`).
Nice-to-have: finalist card sets (`nice_placements`), chase cards with the coolest artworks (`art_cards`: manga, SP,
gold, alternate art ...), the other watchlist entries and cards put on the nice-to-have list in the app. A choice in
the app (`overrides`) always wins over these rules.

A card is a buy when its current price is at least `below_market` under the market price. The market price is the
Cardmarket trend of the matching version when known, otherwise the TCGplayer 30-day median in euros.
Every entry also gets `timing` (when to buy, e.g. after the tournament distribution of a prize card) and the lowest
price of the last 90 days, so the target price can be judged as realistic or not.

Every entry gets a `score` from 0 to 100; the app shows everything sorted by it, so the most important thing to
buy or to know is always on top.

Releases: new and upcoming sealed products found automatically on TCGplayer (presale, release date, picture)
and Cardmarket (new listings, lowest price), merged with the hand-kept `calendar.toml` (pre-order start, shops).
"""
from __future__ import annotations

import math
import re
import sqlite3
import statistics
import tomllib
import urllib.parse
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from . import cardmarket, market, match, prize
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
    chase_max: int = 150
    release_days: int = 120
    # must-have: current tournament cards with these placements (current = season, year or set within
    # `current_months`); older ones and other placements are nice-to-have
    must_placements: list[str] = field(default_factory=lambda: [
        "Top 64", "Top 32", "Top 16", "Top 8", "Top 4", "Finalist", "3rd Place", "2nd Place", "1st Place", "Champion",
        "Trophy", "Serial", "Regional-Sieger", "Finals-Sieger", "Store-Sieger"])
    current_months: int = 12
    # placements that are always nice-to-have
    nice_placements: list[str] = field(default_factory=list)
    # small tournaments (store, release event, pirates party ...): only the winner cards are must-have,
    # Top 64 and finalist cards are nice-to-have. Big tournaments: everything in `must_placements`.
    winner_placements: list[str] = field(default_factory=lambda: [
        "Champion", "1st Place", "Trophy", "Regional-Sieger", "Finals-Sieger", "Store-Sieger"])
    # special promo cards (P-...): from `promo_min_eur` in the lists, from `promo_must_eur` (rare) must-have
    promo_min_eur: float = 25.0
    promo_must_eur: float = 100.0
    # "fell strongly": at least this far under the usual price (chase, older tournament and special promo cards)
    dip_min: float = 0.20
    # "Jetzt kaufen": at most `now_max` entries whose buy window opens within `now_days`; optional monthly budget
    now_max: int = 10
    now_days: int = 7
    budget_month_eur: float = 0.0
    # nice-to-haves show up under "Unter Beobachtung" when their buy window opens within these days
    watch_nice_days: int = 30
    # chase cards below market price: "nice" keeps the must-have list short
    chase_tier: str = "nice"
    # important Bandai products for the must-have list: anniversary sets and premium promo products with good cards
    premium_words: list[str] = field(default_factory=lambda: [
        "anniversary set", "premium card collection", "premium collection", "gift collection", "treasure boosters set",
        "treasure chest", "admirable collection", "best selection", "special goods set"])
    premium_exclude: list[str] = field(default_factory=lambda: ["case", "playmat", "sleeve", "storage box"])
    premium_min_eur: float = 40.0
    # chase cards with cool artworks for the nice-to-have list
    art_max: int = 60
    # promo products that are no card sets
    promo_exclude: list[str] = field(default_factory=lambda: ["sound loader", "card sleeves", "binder"])


# Order of the nice-to-have artworks: manga first, then SP, gold and other special parallels
ART_RANK = {"manga": 3, "(sp)": 2, "(gold)": 2, "super alternate": 2, "treasure rare": 2, "alternate art": 1,
            "parallel": 1, "wanted poster": 1}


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


def _product_info(conn: sqlite3.Connection, product_ids: list[int]) -> dict[int, dict]:
    """Picture, release date of the product and release date of its set."""
    if not product_ids:
        return {}
    out = {}
    ids = sorted(set(product_ids))
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        marks = ",".join("?" * len(part))
        rows = conn.execute(f"SELECT p.product_id, p.image_url, p.released_on, g.published_on FROM products p "
                            f"LEFT JOIN groups g USING (group_id) WHERE p.product_id IN ({marks})", part)
        out.update({r["product_id"]: dict(r) for r in rows})
    return out


def _lows(conn: sqlite3.Connection, product_ids: list[int], since: str) -> dict[int, float]:
    """Lowest TCGplayer market price (USD) per product since `since`."""
    out: dict[int, float] = {}
    ids = sorted(set(product_ids))
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(f"SELECT product_id, MIN(market) AS low FROM prices WHERE day >= ? AND market IS NOT NULL "
                              f"AND product_id IN ({marks}) GROUP BY product_id", [since, *part]):
            out[r["product_id"]] = r["low"]
    return out


def _set_release(info: dict | None) -> str | None:
    info = info or {}
    value = info.get("released_on") or (info.get("published_on") or "")[:10]
    return value if value and DATE_RE.fullmatch(value) else None


def _de(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _plus(iso: str, days: int) -> str:
    return (date.fromisoformat(iso) + timedelta(days=days)).isoformat()


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _money(value: float | None) -> str:
    return f"{value:,.0f} €".replace(",", ".") if value else "deinen Zielpreis"


def _closeness(price: float | None, target: float | None) -> float:
    """1 at or under the target, 0 at twice the target or more."""
    if not price or not target:
        return 0.0
    return max(0.0, min(1.0, 2 - price / target))


def _value_bonus(price: float | None) -> float:
    """Up to 10 points for valuable cards: 10 EUR = 4, 100 EUR = 8, 300 EUR and more = 10."""
    return min(10.0, max(0.0, 4 * math.log10(price))) if price and price > 0 else 0.0


def _score(kind: str, tier: str, status: str, stars: int, gap: float | None, closeness: float = 0.0,
           price: float | None = None, potential: int | None = None) -> int:
    """Priority 0-100. A buy ranks higher the more stars, the further under the market price and the more valuable
    the card is, so a 300 EUR card 20 % under its price comes before a 9 EUR card with the same discount."""
    base = {"prize": 70, "chase": 60, "special": 62, "watch": 64, "own": 66, "premium": 66, "display": 68}.get(kind, 50) \
        if tier == "must" else 40
    bonus = (potential - 50) / 5 if potential is not None else 0.0  # potential 0-100: -10 to +10 points
    if status == "buy":
        return int(min(94, base + stars * 2 + min(max(gap or 0, 0), 0.4) * 30 + _value_bonus(price) + bonus))
    if status == "watch":
        return max(1, int((base - 45 if tier == "must" else base - 30) + 10 * closeness + bonus / 2))
    return max(1, base - 55)


def _rescore(pl: dict) -> None:
    pl["score"] = _score(pl["kind"], pl["tier"], pl["status"], pl["stars"] or 0, pl["below_market"],
                         _closeness(pl["price_now_eur"], pl["target_eur"]), pl["price_now_eur"],
                         (pl.get("analysis") or {}).get("potential"))


def _tactics(cm: dict | None) -> list[str]:
    lines = []
    if cm:
        lines.append(f"Cardmarket: nach „{cm['code']}“ suchen ({cm['versions']} "
                     f"{'Version' if cm['versions'] == 1 else 'Versionen'}), Sprache Englisch, nach Preis sortieren, "
                     "Versand mitrechnen.")
    lines.append("eBay: Auktionen, die nachts oder unter der Woche enden, und Preisvorschlag knapp unter dem Ziel.")
    return lines


def prize_timing(status: str, phase: str | None, first_seen: str | None, placement: str | None, reissued: bool,
                 today: str, prize_settings: prize.PrizeSettings) -> dict:
    """When to buy a prize card, from the tournament distribution (weeks since the first listing)."""
    if status == "skip":
        return {"when": "Nicht kaufen", "date": None, "why": "Kaufstopp."}
    if status == "wait":
        return {"when": "Warten", "date": None,
                "why": "Gerade Preissprung: nicht hinterherkaufen, warten bis der Preis zurückgeht."}
    if placement in prize.TOP_PLACEMENTS:
        why = ("Gibt es nur einmal pro Turnier, Nachschub kommt kaum. Jederzeit kaufen, wenn ein echtes Angebot unter "
               "dem Zielpreis auftaucht.")
        return {"when": "Jetzt" if status == "buy" else "Unter Ziel", "date": None, "why": why}
    when, day = "Unter Ziel", None
    if phase == "Ausgabe läuft" and first_seen:
        day = _plus(first_seen, prize_settings.snipe_weeks * 7)
        when = f"Ab {_de(day)}"
        why = (f"Wird gerade bei Turnieren ausgegeben: bis etwa {_de(day)} kommen weitere Karten auf den Markt und der "
               "Preis fällt meist. Vorher nur kaufen, wenn ein Angebot unter dem Zielpreis liegt. Neue Angebote kommen "
               "vor allem Sonntagabend und Montag nach Turnier-Wochenenden.")
    elif phase == "Angebotsspitze" and first_seen:
        day = _plus(first_seen, prize_settings.fair_price_weeks * 7)
        when = f"Jetzt bis {_de(day)}"
        why = (f"Angebotsspitze nach der Ausgabe: Viele Spieler verkaufen gerade. Bestes Zeitfenster bis etwa "
               f"{_de(day)}, danach wird die Karte meist knapper.")
    else:
        why = ("Ausgabe vorbei: Der Preis fällt nur noch selten. Kaufen, sobald ein Angebot unter dem Zielpreis "
               "auftaucht, die App zeigt es dann unter „Jetzt“.")
    if status == "buy":
        when = "Jetzt"
        if phase == "Ausgabe läuft" and day:
            why = (f"Liegt unter dem Zielpreis. Die Karte wird aber noch bis etwa {_de(day)} ausgegeben und kann "
                   "weiter fallen: ein Exemplar kaufen, für weitere auf die Zeit danach warten.")
        elif phase == "Angebotsspitze" and day:
            why = "Liegt unter dem Zielpreis, und gerade ist Angebotsspitze nach der Ausgabe: guter Zeitpunkt, jetzt kaufen."
        else:
            why = "Liegt unter dem Zielpreis. Die Ausgabe ist vorbei, so günstig wird es selten: jetzt kaufen."
    if reissued:
        why += " Bandai gibt sie erneut aus (Prize Wall oder Store-Events): Ziel nicht anheben, der Preis kann weiter fallen."
    return {"when": when, "date": day, "why": why}


def set_timing(status: str, release: str | None, today: str) -> dict:
    """When to buy a single card of a set: chase cards of new sets not at release, but 3 to 8 weeks later."""
    if status == "skip":
        return {"when": "Nicht kaufen", "date": None, "why": "Reprint angekündigt oder Kaufstopp."}
    if status == "wait":
        return {"when": "Warten", "date": None,
                "why": "Gerade Preissprung: nicht hinterherkaufen, warten bis der Preis zurückgeht."}
    when, day = "Unter Ziel", None
    age = (date.fromisoformat(today) - date.fromisoformat(release)).days if release else None
    if age is not None and age < 21:
        day = _plus(release, 21)
        when = f"Ab {_de(day)}"
        why = (f"Neues Set ({'erscheint' if age < 0 else 'seit'} {_de(release)}): Chase-Karten nicht zum Release kaufen. "
               f"3 bis 8 Wochen danach sind die Preise meist am tiefsten, also ab etwa {_de(day)}.")
    elif age is not None and age < 56:
        day = _plus(release, 56)
        when = f"Jetzt bis {_de(day)}"
        why = (f"Set seit {_de(release)} draußen: 3 bis 8 Wochen nach Release sind die Preise meist am tiefsten. "
               "Jetzt mit Zielpreis kaufen.")
    else:
        why = "Älteres Set: Kaufen, sobald ein Angebot unter dem Zielpreis auftaucht."
    if status == "buy":
        when = "Jetzt"
        why = ("Liegt unter dem Zielpreis, aber das Set ist noch neu: Die Preise können bis etwa "
               f"{_de(day)} weiter fallen. Nur kaufen, wenn du sie sicher willst." if age is not None and age < 21
               else "Liegt unter dem Zielpreis: jetzt kaufen, gute Angebote sind schnell weg.")
    return {"when": when, "date": day, "why": why}


def _plan(kind: str, tier: str, title: str, tcg_name: str, code: str | None, image: str | None,
          price_now: float | None, price_source: str, tcg_market: float | None, ref: float | None, target: float | None,
          spiking: bool, cm: dict | None, strategy: list[str], links: dict, stars: int = 0, event: str | None = None,
          placement: str | None = None, phase: str | None = None, stop: bool = False, product_id: int | None = None,
          low90: float | None = None, release: str | None = None) -> dict:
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
    pl = {
        "product_id": product_id, "kind": kind, "tier": tier, "title": title, "tcg_name": tcg_name, "code": code,
        "image": image, "event": event, "placement": placement, "stars": stars or None, "phase": phase,
        "set_release": release,
        "price_now_eur": _round(price_now), "price_source": price_source, "tcg_market_eur": _round(tcg_market),
        "reference_eur": _round(ref), "target_eur": _round(target), "below_market": _round(gap),
        "gap_eur": _round(price_now - target) if price_now is not None and target else None,
        "low90_eur": _round(low90), "reachable": (low90 <= target) if low90 is not None and target else None,
        "status": status, "status_label": label, "score": 0, "timing": None,
        "cardmarket": cm, "strategy": lines + strategy + _tactics(cm), "links": links,
    }
    _rescore(pl)
    return pl


def _retier(pl: dict, tier: str) -> dict:
    if pl["tier"] != tier:
        pl["tier"] = tier
        _rescore(pl)
    return pl


def set_dates(conn: sqlite3.Connection) -> dict[str, str]:
    """Release date per set code ("OP14" -> "2026-01-16") from the TCGplayer groups."""
    out = {}
    for r in conn.execute("SELECT abbreviation, published_on FROM groups WHERE abbreviation IS NOT NULL"):
        code = _compact(r["abbreviation"])[:4] if _compact(r["abbreviation"])[:2] in ("OP", "EB", "ST") else \
            _compact(r["abbreviation"])[:5]
        if r["published_on"] and code not in out:
            out[code] = r["published_on"][:10]
    return out


def is_current(name: str, event: str | None, first_seen: str | None, today: str, months: int,
               dates: dict[str, str], history_start: str | None) -> bool:
    """Current tournament card: its season, year or set lies within the last `months` months. Without a date in
    the name the first price counts, but only if it is newer than the start of our price history."""
    when = prize.event_date(f"{name} {event or ''}", dates)
    if when is None and first_seen and history_start and first_seen > _plus(history_start, 7):
        when = first_seen
    return bool(when) and when >= (date.fromisoformat(today) - timedelta(days=round(months * 30.4))).isoformat()


SMALL_EVENT_RE = re.compile(r"store|release event|pirates party|flagship|pre-?release|event pack|standard battle|"
                            r"tournament pack|online|weekly|sunday", re.IGNORECASE)
BIG_EVENT_RE = re.compile(r"regional|championship|finals|world|national|treasure cup|grand prix|bcg fest|"
                          r"top player pack|\bcs\s?\d", re.IGNORECASE)


def event_size(text: str | None) -> str:
    """ "big" for championship finals, regionals, treasure cups and the like, "small" for store-level events.
    Store events come first, so "Store Championship" is small. Unknown events count as small."""
    text = text or ""
    if SMALL_EVENT_RE.search(text):
        return "small"
    return "big" if BIG_EVENT_RE.search(text) else "small"


def prize_tier(placement: str | None, event_text: str, current: bool, settings: PlanSettings) -> str:
    """Franky's rule: current cards of big tournaments from Top 64 up to champion are must-have; of small tournaments
    only the winner cards. Older cards, Top 64 and finalist cards of small tournaments are nice-to-have."""
    if not current or placement in settings.nice_placements:
        return "nice"
    if placement in settings.winner_placements:
        return "must"
    if event_size(event_text) == "big" and placement in settings.must_placements:
        return "must"
    return "nice"


def card_plans(conn: sqlite3.Connection, prize_cards: list, watch_evals: list, by_number: dict, rate: float,
               spike: float, settings: PlanSettings, chase: list[dict] | None = None, today: str | None = None,
               overrides: dict[int, str] | None = None, art: list[dict] | None = None,
               prize_settings: prize.PrizeSettings | None = None, index: dict | None = None,
               specials: list[dict] | None = None) -> dict[str, list[dict]]:
    """Must-have and nice-to-have cards. `overrides` (product id -> "must"/"nice") are the choices from the app.
    Must-have: current tournament cards from Top 64 up to champion, 2nd and 3rd place, watchlist `tier1` and the
    app's must-haves. Everything else goes to nice-to-have. Every entry gets its market analysis."""
    today = today or date.today().isoformat()
    overrides = overrides or {}
    prize_settings = prize_settings or prize.PrizeSettings()
    ids = [c.product_id for c in prize_cards] + [ev.card.product_id for ev in watch_evals]
    info = _product_info(conn, ids)
    plans: dict[str, list[dict]] = {"must": [], "nice": []}
    seen = set()
    keep = 1 - settings.below_market
    dates = set_dates(conn)
    history_start = conn.execute("SELECT MIN(day) FROM prices").fetchone()[0]

    for c in prize_cards:
        if c.product_id in seen:
            continue
        current = is_current(c.product_name, c.entry.event, c.first_seen, today, settings.current_months, dates,
                             history_start)
        default = prize_tier(c.entry.placement, f"{c.entry.event} {c.product_name}", current, settings)
        tier = overrides.get(c.product_id) or default
        market_eur = c.market_usd * rate if c.market_usd is not None else None
        cm = match.cardmarket_card(c.number, market_eur, by_number)
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or (c.median30_usd * rate if c.median30_usd else market_eur)
        price_now, source = match.english_now(market_eur, cm)
        strategy = []
        if c.entry.placement in prize.TOP_PLACEMENTS:
            strategy.append("Fälschungsrisiko bei Sieger- und Championkarten: nur mit Käuferschutz kaufen, Fotos von "
                            "Vorder- und Rückseite verlangen, Verkäuferbewertungen prüfen.")
        if not current:
            strategy.append("Ältere Turnierkarte: Die Ausgabe ist vorbei, das Angebot wächst nicht mehr.")
        pl = _plan(
            "prize", tier, cm["name"] if cm else c.product_name, c.product_name, c.number,
            info.get(c.product_id, {}).get("image_url"), price_now, source, market_eur, ref,
            ref * keep if ref else None,
            c.change7 is not None and c.change7 >= spike, cm, strategy,
            {**c.links, **({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": c.url} if c.url else {})},
            stars=c.stars, event=c.entry.event, placement=c.entry.placement, phase=c.phase, product_id=c.product_id)
        pl["current"] = current
        pl["default_tier"] = default
        pl["event_size"] = event_size(f"{c.entry.event} {c.product_name}")
        pl["_prize"] = c
        _sales(pl, c, rate)
        plans[tier].append(pl)
        seen.add(c.product_id)

    for item in chase or []:
        if item["product_id"] in seen:
            continue
        seen.add(item["product_id"])
        tier = overrides.get(item["product_id"], settings.chase_tier)
        item["plan"]["default_tier"] = settings.chase_tier
        plans[tier].append(_retier(item["plan"], tier))

    for item in specials or []:
        if item["product_id"] in seen:
            continue
        seen.add(item["product_id"])
        tier = overrides.get(item["product_id"], item["tier"])
        item["plan"]["default_tier"] = item["tier"]
        plans[tier].append(_retier(item["plan"], tier))

    for ev in watch_evals:
        card = ev.card
        if card.product_id in seen:
            continue
        own = bool(ev.watch and ev.watch.source == "app")
        tier = overrides.get(card.product_id) or ("must" if ev.watch and ev.watch.tier1 else "nice")
        market_eur = card.market_usd * rate if card.market_usd is not None else None
        cm = match.cardmarket_card(card.number, market_eur, by_number)
        ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or (ev.median30_usd * rate if ev.median30_usd else market_eur)
        target = ev.watch.target_eur if ev.watch and ev.watch.target_eur else (ref * keep if ref else None)
        price_now, source = match.english_now(market_eur, cm)
        pl = _plan(
            "own" if own else "watch", tier, cm["name"] if cm else card.name, card.name, card.number,
            info.get(card.product_id, {}).get("image_url"), price_now, source, market_eur, ref, target,
            ev.change7 is not None and ev.change7 >= spike, cm,
            [("Deine Auswahl aus der Suche" if own else "Watchlist") + "."] + list(ev.warnings),
            {**({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": card.url} if card.url else {})},
            event=card.group_name, stop=ev.stop, product_id=card.product_id,
            release=_set_release(info.get(card.product_id)))
        pl["_fixed_target"] = bool(ev.watch and ev.watch.target_eur)
        _sales(pl, card, rate)
        plans[tier].append(pl)
        seen.add(card.product_id)

    added = 0
    for item in art or []:
        if item["product_id"] in seen or added >= settings.art_max:
            continue
        seen.add(item["product_id"])
        added += 1
        tier = overrides.get(item["product_id"], "nice")
        plans[tier].append(_retier(item["plan"], tier))

    analyse_plans(conn, plans["must"] + plans["nice"], today, rate, settings, spike, prize_settings, index)
    for tier in plans:
        plans[tier].sort(key=lambda p: (-p["score"], -(p["price_now_eur"] or 0)))
    return plans


def _sales(pl: dict, card, rate: float) -> None:
    """Marks a card without a market price today: day of the last sale and the cheapest offer in the USA."""
    pl["sold_on"] = card.sold_on
    pl["ask_eur"] = _round(card.ask_usd * rate) if card.ask_usd is not None else None
    if card.sold_on and pl["price_source"] == "TCGplayer":
        pl["price_source"] = f"TCGplayer, verkauft am {date.fromisoformat(card.sold_on).strftime('%d.%m.')}"


def _no_sales_reason(pl: dict) -> str | None:
    """Why there is no reliable buy price, for a card without a market price today."""
    ask = f"Das günstigste Angebot in den USA ist {_money(pl['ask_eur'])}" if pl.get("ask_eur") else None
    if pl.get("sold_on"):
        return (f"Zuletzt am {_de(pl['sold_on'])} für {_money(pl['tcg_market_eur'])} verkauft, seitdem nicht mehr. "
                + (f"{ask}. " if ask else "") + "Der Kaufpreis ist deshalb unsicher: erst Angebote vergleichen.")
    if ask:
        return (f"Kein Verkauf bekannt. {ask}, aber das ist ein Wunschpreis und kein Marktwert. Deshalb gibt es keinen "
                "Kaufpreis: Angebote auf Cardmarket und eBay vergleichen.")
    return None


def _without_target(why: str) -> str:
    """Timing text for a card without a buy price: the sentences about the target make no sense there."""
    kept = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ])", why) if "Zielpreis" not in s]
    return " ".join(kept + ["Ohne bekannte Verkäufe vor dem Kauf mehrere Angebote vergleichen."])


def _segment(pl: dict) -> str:
    return {"prize": "prize", "chase": "art", "art": "art"}.get(pl["kind"], "all")


def analyse_plans(conn: sqlite3.Connection, plans: list[dict], today: str, rate: float, settings: PlanSettings,
                  spike: float, prize_settings: prize.PrizeSettings, index: dict | None = None) -> None:
    """Market analysis for every card: potential, recommendation with buy price, chart, timing, priority."""
    ids = [p["product_id"] for p in plans if p.get("product_id")]
    stats = market.metrics(conn, today, ids)
    cm_hist = market.cm_stats(conn, today, ids)  # own Cardmarket history, once 30 days are collected
    index = index or {}
    for pl in plans:
        m = stats.get(pl.get("product_id"))
        c = pl.pop("_prize", None)
        fixed = pl.pop("_fixed_target", False)
        name = (pl.get("tcg_name") or "").lower()
        rank = max([v for k, v in ART_RANK.items() if k in name] or [0])
        top = any(ch.lower() in name for ch in prize_settings.top_characters)
        cm = pl.get("cardmarket")
        us_premium = (pl["tcg_market_eur"] / cm["trend_eur"] - 1) if cm and cm.get("trend_eur") and \
            pl.get("tcg_market_eur") else None
        age = (date.fromisoformat(today) - date.fromisoformat(pl["set_release"])).days if pl.get("set_release") else None
        seg = index.get(_segment(pl)) or index.get("all") or {}
        pot = market.potential(m, pl["kind"], stars=pl.get("stars") or 0, art_rank=rank, top_character=top,
                               reissued=bool(c and c.entry.reissued), stop=pl["status"] == "skip",
                               segment_change30=seg.get("change30"), us_premium=us_premium, age_days=age, spike=spike)
        distributing = pl.get("phase") == "Ausgabe läuft"
        stale = bool(m and m.days and m.price is None)
        rec = market.recommend(m, pl["reference_eur"], pl["price_now_eur"], settings.below_market, spike,
                               stop=pl["status"] == "skip", distributing=distributing, potential_score=pot["score"],
                               stale=stale)
        if pl.get("price_source") == match.FLOOR_SOURCE:
            us = f", in den USA {_money(pl['tcg_market_eur'])}" if pl.get("tcg_market_eur") else ""
            rec["reasons"] = [f"Auf Cardmarket gibt es in keiner Sprache ein Angebot unter {_money(pl['price_now_eur'])}"
                              f"{us}. Die englische Karte kostet in Europa also mindestens so viel."] + rec["reasons"]
        no_sales = _no_sales_reason(pl)
        if no_sales and rec["action"] == "watch":
            rec["reasons"] = [no_sales]
        if fixed and pl["target_eur"]:  # a fixed watchlist target wins over the analysis
            rec["buy_eur"] = pl["target_eur"]
            if rec["action"] in ("buy", "offer", "watch", "wait_fall") and pl["price_now_eur"] is not None:
                rec["action"] = "buy" if pl["price_now_eur"] <= pl["target_eur"] else (
                    "offer" if pl["price_now_eur"] <= pl["target_eur"] * 1.1 else rec["action"])
                rec["label"] = market.ACTIONS[rec["action"]]
        if pl["kind"] == "chase" and rec["action"] in ("watch", "offer") and pl["status"] == "buy" and not stale:
            rec["action"], rec["label"] = "buy", market.ACTIONS["buy"]  # its price dipped below the market price
        pl["target_eur"] = rec["buy_eur"] if rec["buy_eur"] is not None else pl["target_eur"]
        pl["status"] = market.STATUS_OF[rec["action"]]
        pl["status_label"] = rec["label"]
        price = pl["price_now_eur"]
        pl["gap_eur"] = _round(price - pl["target_eur"]) if price is not None and pl["target_eur"] else None
        hist = cm_hist.get(pl.get("product_id"))
        if hist and (pl.get("cardmarket") or {}).get("low_eur"):  # European low, only where it is English
            rec["low90_eur"] = hist["low90_eur"]
            rec["reasons"] = list(rec["reasons"]) + [f"Tiefster Cardmarket-Preis der letzten 90 Tage: "
                                                    f"{_money(hist['low90_eur'])} ({hist['days']} Tage eigene Daten)."]
        pl["low90_eur"] = rec["low90_eur"]
        pl["reachable"] = (rec["low90_eur"] <= pl["target_eur"]) if rec["low90_eur"] and pl["target_eur"] else None
        pl["analysis"] = {
            "action": rec["action"], "action_label": rec["label"], "buy_eur": rec["buy_eur"],
            "support_eur": rec["support_eur"], "low90_eur": rec["low90_eur"],
            "high90_eur": _round(pl["reference_eur"] * m.high90 / m.median30) if m and m.high90 and m.median30
            and pl["reference_eur"] else None,
            "potential": pot["score"], "potential_label": pot["label"], "potential_notes": pot["notes"],
            "trend": market.trend_label(m, spike), "change7": _round(m.change7) if m else None,
            "change30": _round(m.change30) if m else None, "change90": _round(m.change90) if m else None,
            "volatility": _round(m.volatility) if m else None, "days": m.days if m else 0,
            "us_premium": _round(us_premium), "reasons": rec["reasons"],
            "chart": market.chart(m, rate, pl["reference_eur"] if cm else None),
            "price_usd": m.price if m else None,
        }
        if pl["kind"] == "prize" and c is not None:
            pl["timing"] = prize_timing(pl["status"], c.phase, c.first_seen, c.entry.placement, c.entry.reissued,
                                        today, prize_settings)
        else:
            pl["timing"] = set_timing(pl["status"], pl.get("set_release"), today)
        if rec["action"] == "wait_fall" and pl["timing"]["when"] == "Unter Ziel":
            pl["timing"]["when"] = "Abwarten"
        if rec["action"] == "offer":
            pl["timing"]["when"] = "Preisvorschlag"
        if not pl["target_eur"] and rec["action"] == "watch":
            pl["timing"]["why"] = _without_target(pl["timing"]["why"])
        _rescore(pl)


def _chase_rows(conn: sqlite3.Connection, day: str, rate: float, by_number: dict, settings: PlanSettings,
                min_history_days: int, promos: bool = False) -> list[dict]:
    """Chase cards (alternate art, manga, SP, gold, secret rare) with their 30-day median and price dip.
    With `promos`: special promo cards (number P-...) from `promo_min_eur` instead, without prize cards."""
    rows = conn.execute(
        "SELECT p.product_id, p.sub_type, p.market, d.name, d.number, d.rarity, d.url, d.image_url, d.released_on, "
        "g.name AS group_name, g.published_on FROM prices p JOIN products d USING (product_id) "
        "LEFT JOIN groups g USING (group_id) "
        "WHERE p.day = ? AND d.number IS NOT NULL AND p.market IS NOT NULL AND p.market * ? >= ?",
        (day, rate, settings.chase_min_eur)).fetchall()
    markers = [m.lower() for m in settings.chase_markers]
    rarities = {r.upper() for r in settings.chase_rarities}
    if promos:
        candidates = [r for r in rows if (r["number"] or "").upper().startswith("P-")
                      and r["market"] * rate >= settings.promo_min_eur and prize.detect(r["name"] or "") is None]
    else:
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
    lows = _lows(conn, ids, (date.fromisoformat(day) - timedelta(days=90)).isoformat())
    out = []
    for r in candidates:
        series = sorted(history.get((r["product_id"], r["sub_type"]), []))
        points = [m for _, m in series if m]
        if len(points) < min_history_days:
            continue
        median30 = statistics.median(points)
        week_ago = [m for d, m in series if d <= week and m]
        change7 = r["market"] / week_ago[-1] - 1 if week_ago else None
        market_eur = r["market"] * rate
        cm = match.cardmarket_card(r["number"], market_eur, by_number)
        tcg_dip = 1 - r["market"] / median30
        cm_dip = 1 - cm["avg7_eur"] / cm["avg30_eur"] if cm and cm.get("avg7_eur") and cm.get("avg30_eur") else None
        name = (r["name"] or "").lower()
        out.append({"row": r, "median30": median30, "change7": change7, "market_eur": market_eur, "cm": cm,
                    "tcg_dip": tcg_dip, "cm_dip": cm_dip, "dip": max(tcg_dip, cm_dip or 0),
                    "rank": max([v for k, v in ART_RANK.items() if k in name] or [0]),
                    "low90": lows[r["product_id"]] * rate if lows.get(r["product_id"]) else None,
                    "release": _set_release(dict(r))})
    return out


def _chase_plan(x: dict, tier: str, kind: str, strategy: list[str], spiking: bool, rate: float,
                settings: PlanSettings, today: str) -> dict:
    r, cm = x["row"], x["cm"]
    ref = (cm and (cm["trend_eur"] or cm["avg30_eur"])) or x["median30"] * rate
    price_now, source = match.english_now(x["market_eur"], cm)
    plan = _plan(kind, tier, cm["name"] if cm else r["name"], r["name"], r["number"], r["image_url"],
                 price_now, source, x["market_eur"], ref,
                 ref * (1 - settings.below_market), spiking, cm, strategy,
                 {**({"Cardmarket": cm["url"]} if cm else {}), **({"TCGplayer": r["url"]} if r["url"] else {})},
                 event=r["group_name"], product_id=r["product_id"], low90=x["low90"], release=x["release"])
    return plan


def chase_cards(conn: sqlite3.Connection, day: str, rate: float, by_number: dict, settings: PlanSettings,
                min_history_days: int = 14, spike: float = 0.30, rows: list[dict] | None = None) -> list[dict]:
    """Chase cards whose price is below their market price (must-have)."""
    rows = rows if rows is not None else _chase_rows(conn, day, rate, by_number, settings, min_history_days)
    out = []
    for x in rows:
        if (x["change7"] is not None and x["change7"] >= spike) or x["dip"] < settings.below_market:
            continue
        source = "Cardmarket-Verkäufe" if x["cm_dip"] is not None and x["cm_dip"] >= x["tcg_dip"] else "TCGplayer-Markt"
        plan = _chase_plan(x, "must", "chase", [f"Chase-Karte {x['dip'] * 100:.0f} % unter ihrem üblichen Preis "
                                                f"({source})."], False, rate, settings, day)
        if plan["status"] != "buy" and plan["price_source"] == match.FLOOR_SOURCE:
            plan["strategy"].insert(1, "In Europa kommt der Rückgang noch nicht an: Dort ist die Karte teurer als in "
                                       "den USA.")
        elif plan["status"] != "buy":  # the price dipped even if the cheapest listing is not far below trend
            plan["status"], plan["status_label"] = "buy", "Kaufen"
            plan["score"] = _score("chase", "must", "buy", 0, x["dip"], price=plan["price_now_eur"])
            plan["strategy"].insert(0, "Gerade unter dem Marktpreis: jetzt kaufen, gute Angebote sind schnell weg.")
        plan["timing"] = set_timing(plan["status"], x["release"], day)
        out.append({"product_id": x["row"]["product_id"], "dip": x["dip"], "plan": plan})
    out.sort(key=lambda item: -item["dip"])
    return out[:settings.chase_max]


def art_cards(conn: sqlite3.Connection, day: str, rate: float, by_number: dict, settings: PlanSettings,
              min_history_days: int = 14, spike: float = 0.30, rows: list[dict] | None = None) -> list[dict]:
    """Chase cards with the coolest artworks for the nice-to-have list: manga first, then SP, gold and other
    parallels, each by price. Cards below market price are must-haves (`chase_cards`) and are skipped there."""
    rows = rows if rows is not None else _chase_rows(conn, day, rate, by_number, settings, min_history_days)
    out = []
    for x in sorted(rows, key=lambda item: (-item["rank"], -item["market_eur"])):
        if x["rank"] == 0:
            continue
        spiking = x["change7"] is not None and x["change7"] >= spike
        plan = _chase_plan(x, "nice", "art", ["Karte mit besonderem Artwork: nur mit Zielpreis kaufen."], spiking,
                           rate, settings, day)
        plan["timing"] = set_timing(plan["status"], x["release"], day)
        out.append({"product_id": x["row"]["product_id"], "rank": x["rank"], "plan": plan})
    return out


def special_promos(conn: sqlite3.Connection, day: str, rate: float, by_number: dict, settings: PlanSettings,
                   min_history_days: int = 14, spike: float = 0.30) -> list[dict]:
    """Special promo cards (P-...): must-have from `promo_must_eur` (rare by price), nice-to-have below."""
    out = []
    for x in _chase_rows(conn, day, rate, by_number, settings, min_history_days, promos=True):
        spiking = x["change7"] is not None and x["change7"] >= spike
        value = (x["cm"] and (x["cm"]["trend_eur"] or x["cm"]["avg30_eur"])) or x["market_eur"]
        tier = "must" if value >= settings.promo_must_eur else "nice"
        lines = [f"Besondere Promo-Karte mit begrenzter Ausgabe{' und hohem Wert: selten' if tier == 'must' else ''}."]
        if x["dip"] >= settings.dip_min:
            lines.append(f"Gerade {x['dip'] * 100:.0f} % unter ihrem üblichen Preis.")
        plan = _chase_plan(x, tier, "special", lines, spiking, rate, settings, day)
        plan["timing"] = set_timing(plan["status"], x["release"], day)
        out.append({"product_id": x["row"]["product_id"], "tier": tier, "plan": plan})
    out.sort(key=lambda item: -(item["plan"]["reference_eur"] or 0))
    return out


DISPLAY_CODE_RE = re.compile(r"^\s*(OP|EB|PRB|PEB|ST)\s*-?\s*(\d{1,2})\b", re.IGNORECASE)


def _compact(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def display_timing(release: str | None, today: str, max_price: float | None = None, watch_only: bool = False) -> dict:
    """When to buy a display: pre-order at retail price, otherwise 3 to 8 weeks after release; older sets any time
    below the buy limit."""
    if watch_only and max_price:
        return {"when": "Sofort", "date": None,
                "why": f"Jedes Angebot bis {_money(max_price)} inklusive Versand sofort kaufen, es wird kaum günstiger."}
    if not release:
        return {"when": "Unter Ziel", "date": None,
                "why": "Kaufen, sobald ein Angebot unter dem Zielpreis auftaucht."}
    age = (date.fromisoformat(today) - date.fromisoformat(release)).days
    if age < 0:
        day = _plus(release, 21)
        return {"when": "Vorbestellen zum UVP", "date": release,
                "why": f"Erscheint am {_de(release)}. Nur zum UVP vorbestellen, nie beim Scalper. Ohne Vorbestellung "
                       f"3 bis 8 Wochen nach Release kaufen, dann sind Displays oft am günstigsten (ab etwa {_de(day)})."}
    if age < 21:
        day = _plus(release, 21)
        return {"when": f"Ab {_de(day)}", "date": day,
                "why": f"Gerade erschienen ({_de(release)}): In den ersten Wochen fallen Displays oft noch. Ab etwa "
                       f"{_de(day)} unter dem Zielpreis kaufen."}
    if age < 56:
        day = _plus(release, 56)
        return {"when": f"Jetzt bis {_de(day)}", "date": day,
                "why": "3 bis 8 Wochen nach Release sind Displays oft am günstigsten: jetzt unter dem Zielpreis kaufen."}
    return {"when": "Unter Ziel", "date": None,
            "why": f"Älteres Set (seit {_de(release)}): Displays werden mit der Zeit seltener und eher teurer. Jedes "
                   "Angebot unter dem Zielpreis ist ein Kauf."}


def display_plans(conn: sqlite3.Connection, searches: list, rate: float, today: str,
                  calendar: list[dict] | None = None, index: dict | None = None, spike: float = 0.30,
                  cm_boxes: dict | None = None) -> list[dict]:
    """Release date, picture, TCGplayer price and buying time for every display in `displays.toml`. The prices and
    buy limit come from the display sniper (`app-displays.json`); the app joins both by name."""
    groups = conn.execute("SELECT group_id, name, abbreviation, published_on FROM groups").fetchall()
    sealed = None
    out = []
    for s in searches:
        m = DISPLAY_CODE_RE.match(s.name)
        code = f"{m.group(1).upper()}{int(m.group(2)):02d}" if m else None
        group = None
        if code:
            for g in groups:
                abbr = _compact(g["abbreviation"])
                if (abbr == code or (abbr.startswith(code) and not abbr[len(code):len(code) + 1].isdigit())) \
                        and "release event" not in (g["name"] or "").lower() and "RE" != abbr[len(code):]:
                    group = g
                    break
        box = None
        if group is not None:
            box = conn.execute(
                "SELECT p.product_id, p.name, p.image_url, p.url, p.released_on, "
                "(SELECT market FROM prices x WHERE x.product_id = p.product_id ORDER BY day DESC LIMIT 1) AS market "
                "FROM products p WHERE p.group_id = ? AND p.number IS NULL AND (lower(p.name) LIKE '%box%' "
                "OR lower(p.name) LIKE '%display%') AND lower(p.name) NOT LIKE '%case%' "
                "AND lower(p.name) NOT LIKE '%sleeved%' AND lower(p.name) NOT LIKE '%double pack%' "
                "ORDER BY CASE WHEN lower(p.name) LIKE '%booster box%' THEN 0 WHEN lower(p.name) LIKE '%box' THEN 1 "
                "ELSE 2 END, p.product_id LIMIT 1",
                (group["group_id"],)).fetchone()
        elif not code:
            if sealed is None:
                sealed = _sealed_candidates(conn, rate)
            hit = match.best_match(re.sub(r"\(.*?\)", "", s.name), [(i, x["name"]) for i, x in enumerate(sealed)],
                                   threshold=0.6)
            box = sealed[hit[0]] if hit else None
        release = (box["released_on"] if box and box["released_on"] else None) or \
                  ((group["published_on"] or "")[:10] if group is not None else None)
        if not release and calendar:
            hit = match.best_match(s.name, [(i, e.get("name", "")) for i, e in enumerate(calendar)], threshold=0.5)
            value = calendar[hit[0]].get("release") if hit else None
            release = value if value and DATE_RE.fullmatch(str(value)) else None
        box_market = box["market"] if box and box["market"] else None
        out.append({
            "name": s.name, "code": code, "set_name": getattr(s, "set_name", None), "release": release or None,
            "image": box["image_url"] if box else None, "tcg_name": box["name"] if box else None,
            "tcg_market_eur": _round(box_market * rate) if box_market else None, "tcg_url": box["url"] if box else None,
            "max_price_eur": s.max_price_eur, "note": s.note, "product_id": box["product_id"] if box else None,
            "timing": display_timing(release or None, today, s.max_price_eur, bool(getattr(s, "alert_existing", False))),
        })
    stats = market.metrics(conn, today, [d["product_id"] for d in out if d["product_id"]])
    seg = (index or {}).get("sealed") or {}
    for d in out:
        m = stats.get(d["product_id"])
        trend = (cm_boxes or {}).get(d["name"])
        age = (date.fromisoformat(today) - date.fromisoformat(d["release"])).days if d["release"] else None
        pot = market.potential(m, "display", age_days=age, segment_change30=seg.get("change30"), spike=spike)
        reasons = []
        if m and m.change30 is not None:
            reasons.append(f"Preis in 30 Tagen {m.change30 * 100:+.0f} % (TCGplayer, USA).")
        d["analysis"] = {"potential": pot["score"], "potential_label": pot["label"], "potential_notes": pot["notes"],
                         "trend": market.trend_label(m, spike), "change7": _round(m.change7) if m else None,
                         "change30": _round(m.change30) if m else None, "change90": _round(m.change90) if m else None,
                         "days": m.days if m else 0, "chart": market.chart(m, rate, trend), "reasons": reasons}
    return out


BOX_WORDS_RE = re.compile(r"\b(booster\s+(box|display)|display|box)\b", re.IGNORECASE)
GROUP_PREFIX_RE = re.compile(r"^.*?:\s*|\b(extra|premium)\s+booster\b|\bone piece\b|-", re.IGNORECASE)


def _set_group(groups: list, box_name: str):
    """TCGplayer set group of a Cardmarket box name ("Paramount War Booster Box" → "OP02: Paramount War").
    Most of the words have to match and the volume has to be the same, release event groups never count."""
    stop = {"the", "of", "a", "booster", "box", "display", "pre", "errata", "into", "in"}
    words = cardmarket._name_words(re.sub(r"\(.*?\)", "", box_name)) - stop
    volume = cardmarket._volume(words)
    words -= volume
    best, best_score = None, 0.0
    for g in groups:
        name = g["name"] or ""
        if re.search(r"release event|pre-release|cards$", name, re.IGNORECASE):
            continue
        g_words = cardmarket._name_words(GROUP_PREFIX_RE.sub(" ", name)) - stop
        g_volume = cardmarket._volume(g_words)
        g_words -= g_volume
        if not words or g_volume != volume:
            continue
        score = len(words & g_words) / max(len(words), len(g_words))
        if score > best_score:
            best, best_score = g, score
    return best if best_score >= 0.75 else None


def other_display_plans(conn: sqlite3.Connection, boxes: list[dict], rate: float, today: str,
                        calendar: list[dict] | None = None, index: dict | None = None, spike: float = 0.30,
                        discount: float = 0.15, must_codes: set[str] | None = None) -> list[dict]:
    """Every other English booster box on Cardmarket as Nice-to-have: same analysis as the displays in
    `displays.toml` (picture, release, TCGplayer curve, buying time), buy price = Cardmarket trend minus `discount`
    with shipping. No eBay search for these (only the displays in `displays.toml`)."""
    groups = conn.execute("SELECT group_id, name, abbreviation, published_on FROM groups").fetchall()
    searches, info, seen = [], {}, set()
    for b in boxes:
        clean = re.sub(r"\s+", " ", BOX_WORDS_RE.sub("", b["name"].replace("\u2019", "'"))).strip(" -")
        g = _set_group(groups, b["name"])
        m = DISPLAY_CODE_RE.match(g["abbreviation"] or "") if g is not None else DISPLAY_CODE_RE.match(clean)
        code = f"{m.group(1).upper()}-{int(m.group(2)):02d}" if m else None
        if code and code.replace("-", "") in (must_codes or set()):
            continue
        rest = DISPLAY_CODE_RE.sub("", clean).strip(" -")
        name = f"{code} {rest}".strip() if code else clean
        if name in seen:
            continue
        seen.add(name)
        searches.append(SimpleNamespace(name=name, set_name=None, max_price_eur=None, note=None,
                                        alert_existing=False))
        info[name] = b
    plans = display_plans(conn, searches, rate, today, calendar, index=index, spike=spike,
                          cm_boxes={n: b["trend"] for n, b in info.items() if b.get("trend")})
    for d in plans:
        b = info[d["name"]]
        d.update({"tier": "nice", "cm_name": b["name"], "cm_id": b.get("id_product"), "cm_low_eur": b.get("low"), "cm_trend_eur": b.get("trend"),
                  "target_eur": _round(b["trend"] * (1 - discount)) if b.get("trend") else None,
                  "discount": discount})
    return plans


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
    # The first price on record only means "new" after the start of the price history; before that, every
    # product looks new.
    start = conn.execute("SELECT MIN(day) AS d FROM prices").fetchone()["d"]
    if start:
        since = max(since, (date.fromisoformat(start) + timedelta(days=7)).isoformat())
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
    # already sold on Cardmarket, but no release date, pre-order or shop known: listed, not an open pre-order
    only_cardmarket = (item.get("source") == "Cardmarket" and item.get("cm_low_eur") and not shops
                       and not item.get("presale") and not item.get("preorder_start"))
    if item.get("kind") == "Event":
        status, score = "event", 55 if days is not None and 0 <= days <= 30 else 35
    elif days is not None and days < 0:
        status, score = "released", 45
    elif only_cardmarket:
        # newly listed on Cardmarket without a known release or pre-order: worth knowing, not the top priority
        status, score = "listed", 58 if fresh else 40
    elif open_now:
        status, score = "preorder", 88 if item.get("kind") in ("Premium", "Promo-Set") else 84
    elif days is not None and days <= 14:
        status, score = "soon", 62
    else:
        status, score = "announced", 66 if fresh else 42
    item["status"], item["score"], item["days_until"] = status, score, days
    item["status_label"] = {"preorder": "Vorbestellen", "soon": "Erscheint bald", "announced": "Angekündigt",
                            "released": "Erschienen", "event": "Event", "listed": "Neu auf Cardmarket"}[status]
    item["timing"] = release_timing(item, today)
    item["links"] = {**preorder_links(item.get("cm_name") or item["name"]),
                     **({"Bandai-Seite": item["link"]} if item.get("link") else {}),
                     **({"TCGplayer": item["tcg_url"]} if item.get("tcg_url") else {})}


def release_timing(item: dict, today: str) -> dict:
    """When to buy a new product: pre-order at retail price as soon as it opens."""
    start = item.get("preorder_start")
    release = item.get("release") if item.get("release") and DATE_RE.fullmatch(item["release"]) else None
    if item.get("status") == "event":
        return {"when": f"Am {_de(release)}" if release else "Termin offen", "date": release,
                "why": "Event: Promos und Preiskarten gibt es dort."}
    if item.get("status") == "preorder":
        return {"when": "Jetzt vorbestellen", "date": None,
                "why": "Vorbestellung läuft: nur zum UVP oder knapp darüber bestellen, nie beim Scalper. Günstigste "
                       "Shops stehen oben."}
    if start and DATE_RE.fullmatch(start):
        return {"when": f"Vorbestellen ab {_de(start)}", "date": start,
                "why": f"Vorbestellung startet am {_de(start)}: direkt am ersten Tag zum UVP bestellen, Premium-Produkte "
                       "sind oft nach Stunden weg."}
    if item.get("status") == "released":
        return display_timing(release, today)
    if item.get("status") == "listed":
        return {"when": "Preis abwarten", "date": None,
                "why": "Neu auf Cardmarket gelistet, Termin und UVP noch unbekannt. Die ersten Angebote sind oft zu "
                       "teuer: ein paar Tage warten und nie deutlich über UVP kaufen."}
    return {"when": "Vorbestellstart offen", "date": release,
            "why": "Vorbestellstart noch nicht bekannt. Die App trägt ihn ein, sobald ein Shop oder Bandai ihn nennt."
                   + (f" Erscheint am {_de(release)}." if release else "")}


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


def is_premium(name: str, price: float | None, settings: PlanSettings) -> bool:
    """Important Bandai product for the must-have list: anniversary set or premium promo product with good cards."""
    lowered = (name or "").lower()
    return (any(w in lowered for w in settings.premium_words) and not any(w in lowered for w in settings.premium_exclude)
            and (price or 0) >= settings.premium_min_eur)


def promo_plans(conn: sqlite3.Connection, cm_promos: list[dict], collections: list, rate: float,
                msrp_usd: dict, today: str, exclude: list[str] | None = None, settings: PlanSettings | None = None,
                index: dict | None = None, spike: float = 0.30,
                top_characters: list[str] | None = None) -> list[dict]:
    """All English promo sets with lowest price, target price, picture, release date, market analysis and priority.
    Anniversary sets and premium products with good cards are must-have (`tier`), the rest nice-to-have."""
    settings = settings or PlanSettings()
    exclude = [w.lower() for w in (exclude if exclude is not None else PlanSettings().promo_exclude)]
    cm_promos = [p for p in cm_promos if not any(w in (p.get("name") or "").lower() for w in exclude)]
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
        # buy below the highest of: retail price + 15 %, 90 % of the market price, card value / 1.2
        limits = [x for x in [msrp_eur * 1.15 if msrp_eur else None, trend * 0.9 if trend else None,
                              value_eur / 1.2 if value_eur else None] if x]
        target = max(limits) if limits else None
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
        if upcoming:
            timing = {"when": "Vorbestellen zum UVP", "date": released,
                      "why": "Erscheint noch: zum UVP vorbestellen, nie beim Scalper."}
        elif status == "buy":
            timing = {"when": "Jetzt", "date": None, "why": advice}
        else:
            timing = display_timing(released, today)
            timing["why"] = timing["why"].replace("Displays", "Promo-Sets")
        promos.append({
            "name": p["name"], "cm_id": p.get("id_product"), "low_eur": low, "trend_eur": trend, "msrp_eur": _round(msrp_eur),
            "target_eur": _round(target), "timing": timing,
            "content_value_eur": _round(value_eur), "released": released, "added": (p.get("date_added") or "")[:10],
            "upcoming": upcoming, "status": status, "score": score, "advice": advice,
            "image": (tcg or {}).get("image_url"), "tcg_name": (tcg or {}).get("name"),
            "tcg_market_eur": (tcg or {}).get("market_eur"), "tcg_product_id": (tcg or {}).get("product_id"),
            "links": {"Cardmarket": cardmarket_exact_url(p["name"]),
                      **({"TCGplayer": tcg["url"]} if tcg and tcg.get("url") else {})},
        })
    stats = market.metrics(conn, today, [x["tcg_product_id"] for x in promos if x["tcg_product_id"]])
    seg = (index or {}).get("sealed") or {}
    for x in promos:
        premium = is_premium(x["name"], max([v for v in (x["trend_eur"], x["low_eur"], x["content_value_eur"]) if v]
                                            or [0]), settings)
        x["tier"], x["kind"] = ("must", "premium") if premium else ("nice", "promo")
        m = stats.get(x["tcg_product_id"])
        top = any(ch.lower() in x["name"].lower() for ch in (top_characters or []))
        age = (date.fromisoformat(today) - date.fromisoformat(x["released"])).days if x["released"] else None
        pot = market.potential(m, "premium" if premium else "promo", top_character=top,
                               segment_change30=seg.get("change30"), age_days=age, spike=spike)
        at_retail = bool(x["msrp_eur"] and x["low_eur"] and x["low_eur"] >= x["msrp_eur"] * 0.9)  # a shop at retail price
        if x["status"] == "buy" and x["low_eur"] and x["trend_eur"] and not at_retail \
                and x["low_eur"] < x["trend_eur"] * market.CHECK_SEALED:
            action, label = "check", market.ACTIONS["check"]
            x["status"], x["score"] = "watch", 50
            x["advice"] = (f"Günstigstes Angebot nur {x['low_eur'] / x['trend_eur'] * 100:.0f} % vom üblichen Preis: Oft fehlt "
                           "etwas, die Packung ist leer oder geöffnet, oder es ist eine andere Sprache. Erst die Kommentare "
                           "auf Cardmarket lesen (Englisch-Check), dann entscheiden.")
            x["timing"] = {"when": "Erst prüfen", "date": None, "why": x["advice"]}
        elif x["status"] == "buy":
            action, label = "buy", market.ACTIONS["buy"]
        elif x["status"] == "preorder":
            action, label = "preorder", "Vorbestellen zum UVP"
        elif m and m.change7 is not None and m.change7 >= spike:
            action, label = "wait_spike", market.ACTIONS["wait_spike"]
        elif x["low_eur"] and x["target_eur"] and x["low_eur"] <= x["target_eur"] * 1.1:
            action, label = "offer", market.ACTIONS["offer"]
        elif m and m.change30 is not None and m.change30 <= -0.10:
            action, label = "wait_fall", market.ACTIONS["wait_fall"]
        else:
            action, label = "watch", market.ACTIONS["watch"]
        x["analysis"] = {
            "action": action, "action_label": label, "buy_eur": x["target_eur"], "potential": pot["score"],
            "potential_label": pot["label"], "potential_notes": pot["notes"], "trend": market.trend_label(m, spike),
            "change7": _round(m.change7) if m else None, "change30": _round(m.change30) if m else None,
            "change90": _round(m.change90) if m else None, "days": m.days if m else 0,
            "chart": market.chart(m, rate, x["trend_eur"]), "reasons": [x["advice"]],
        }
        if action == "offer":
            x["timing"] = {**x["timing"], "when": "Preisvorschlag"}
        elif action == "wait_fall":
            x["timing"] = {**x["timing"], "when": "Abwarten"}
        x["score"] = int(x["score"] + (pot["score"] - 50) / 10) if premium else min(60, int(x["score"] * 0.7))
    promos.sort(key=lambda x: (-x["score"], -int((x["added"] or "0").replace("-", "") or 0)))
    return promos


def promo_records(promos: list[dict], rate: float) -> list[dict]:
    """Promo and premium products in the form `market.record` stores, so their buy signals get the same
    success check as the cards (price 30 days later, via the matching TCGplayer product)."""
    out = []
    for x in promos:
        a = x.get("analysis") or {}
        if not x.get("tcg_product_id") or not x.get("tcg_market_eur") or not rate:
            continue
        out.append({"product_id": x["tcg_product_id"], "tier": x.get("tier"), "kind": x.get("kind"),
                    "price_now_eur": x.get("low_eur"), "target_eur": x.get("target_eur"),
                    "analysis": {"action": a.get("action"), "potential": a.get("potential"),
                                 "price_usd": x["tcg_market_eur"] / rate}})
    return out

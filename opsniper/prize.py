"""Preiskarten-Radar: tournament prize cards (Top 64 and better) with stars, phase and buying advice.

Stars (1-5), same rules as the strategy doc:
  base by placement: Top 4 / serial / regional winner / Top 8 = 4, Top 16 / finalist = 3, Top 32 / store winner = 2,
  Top 64 = 1
  +1 top character, -1 re-issued or broadly distributed (prize walls, store events), -1 little trading
Phase by weeks since the first price on record:
  0-8 weeks  "Ausgabe läuft"     -> snipe window
  8-16 weeks "Angebotsspitze"    -> fair early price
  later      "Etabliert"         -> only with a discount
A buy signal needs a minimum discount to the 30-day median that depends on the stars.
"""
from __future__ import annotations

import re
import sqlite3
import tomllib
import urllib.parse
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from pathlib import Path

from .engine import load_snapshots
from .fmt import cardmarket_search_url
from .signals import median_before, price_on_or_before

PLACEMENT_BASE = {"Top 4": 4, "Serial": 4, "Regional-Sieger": 4, "Finals-Sieger": 4, "Top 8": 4, "Top 16": 3,
                  "Finalist": 3, "Top 32": 2, "Store-Sieger": 2, "Top 64": 1}
TOP_PLACEMENTS = {"Champion", "1st Place", "2nd Place", "3rd Place", "Trophy"}  # auction-house cards, not for sniping


@dataclass
class PrizeSettings:
    top_characters: list[str] = field(default_factory=lambda: [
        "Luffy", "Zoro", "Ace", "Shanks", "Law", "Hancock", "Mihawk", "Nami", "Robin", "Yamato", "Sabo",
    ])
    min_price_changes_60d: int = 3
    snipe_weeks: int = 8
    fair_price_weeks: int = 16
    # minimum discount to the 30-day median for a buy signal, by stars
    discount_5: float = 0.05
    discount_4: float = 0.15
    discount_3: float = 0.25
    discount_low: float = 0.30
    expensive_low_star_usd: float = 1000.0
    alerts: bool = True


@dataclass
class PrizeEntry:
    name: str
    event: str
    placement: str
    number: str | None = None
    name_contains: list[str] = field(default_factory=list)
    name_excludes: list[str] = field(default_factory=list)
    reissued: bool = False
    search: str | None = None
    note: str = ""
    auto: bool = False
    product_id: int | None = None  # TCGplayer id, for prize cards listed under the plain card name

    def matches(self, product_name: str, product_number: str | None, product_id: int | None = None) -> bool:
        if self.product_id is not None and product_id == self.product_id:
            return True
        if self.number and (product_number or "").upper() != self.number.upper():
            return False
        lowered = (product_name or "").lower()
        if any(term.lower() not in lowered for term in self.name_contains):
            return False
        if any(term.lower() in lowered for term in self.name_excludes):
            return False
        return bool(self.number or self.name_contains)


@dataclass
class PrizeCard:
    entry: PrizeEntry
    product_id: int
    sub_type: str
    product_name: str
    number: str | None
    url: str | None
    market_usd: float | None
    median30_usd: float | None
    discount: float | None
    change7: float | None
    first_seen: str | None
    weeks_listed: int | None
    phase: str
    price_changes_60d: int
    stars: int
    star_notes: list[str]
    advice: str
    buy_signal: bool
    links: dict[str, str]
    sold_on: str | None = None  # day of the last sale when nothing was sold lately
    ask_usd: float | None = None  # cheapest offer when there is no market price today


def load_prize_settings(config_path: str | Path) -> PrizeSettings:
    settings = PrizeSettings()
    path = Path(config_path)
    if not path.exists():
        return settings
    data = tomllib.loads(path.read_text(encoding="utf-8")).get("prize", {})
    allowed = {f.name for f in fields(PrizeSettings)}
    for key, value in data.items():
        if key not in allowed:
            raise ValueError(f"Unbekannte Einstellung [prize] {key} in config.toml")
        setattr(settings, key, value)
    return settings


def load_catalog(path: str | Path) -> list[PrizeEntry]:
    path = Path(path)
    if not path.exists():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    allowed = {f.name for f in fields(PrizeEntry)}
    entries = []
    for raw in data.get("card", []):
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(f"Unbekannte Felder in prize_cards.toml bei '{raw.get('name')}': {sorted(unknown)}")
        raw = dict(raw)
        for key in ("name_contains", "name_excludes"):
            if isinstance(raw.get(key), str):
                raw[key] = [raw[key]]
        entries.append(PrizeEntry(**raw))
    return entries


_TOP_RE = re.compile(r"\btop\s*(4|8|16|32|64)\b", re.IGNORECASE)
# "Champion" as a word, so that "Championship" does not count as a first place
_TOP_PLACEMENT_RE = re.compile(r"\b(champion|1st place|2nd place|3rd place|trophy)\b", re.IGNORECASE)


def detect(product_name: str) -> PrizeEntry | None:
    """Recognise prize cards that are not in the catalogue by their TCGplayer name."""
    name = product_name or ""
    lowered = name.lower()
    if "particip" in lowered:
        return None  # participation cards and packs go to every player, they are no prize cards
    match = _TOP_RE.search(name)
    if match:
        placement = f"Top {match.group(1)}"
    elif "serial" in lowered:
        placement = "Serial"
    elif "store" in lowered and any(w in lowered for w in ("winner", "trophy", "champion")):
        placement = "Store-Sieger"  # store-level trophy and winner cards, one per store event
    elif _TOP_PLACEMENT_RE.search(name):
        word = _TOP_PLACEMENT_RE.search(name).group(1).lower()
        placement = next(w for w in ("Champion", "1st Place", "2nd Place", "3rd Place", "Trophy") if w.lower() == word)
    elif "finalist" in lowered:
        placement = "Finalist"  # finalist card sets go to the top cut (Top 32 at regionals)
    elif "top player pack" in lowered:
        placement = "Top 64"  # Top Player Packs go to the Top 64 of the championship finals
    elif "winner" in lowered and "participant" not in lowered:
        # one copy per event: rare at a regional or the championship finals, common at store level
        if "regional" in lowered:
            placement = "Regional-Sieger"
        elif re.search(r"\bcs\s?\d|championship \d{4}", lowered):
            placement = "Finals-Sieger"  # championship series winner card sets
        else:
            placement = "Store-Sieger"
    elif "treasure cup" in lowered:
        placement = "Top 64"  # treasure cup prize cards start at the Top 64
    else:
        return None
    event = next((e for e in ("Treasure Cup", "Regional", "Store Championship", "Championship", "Flagship")
                  if e.lower() in lowered), "Turnier")
    return PrizeEntry(name=name, event=event, placement=placement, auto=True)


_SEASON_RE = re.compile(r"\b(\d{2})\s?[-\u30fc]\s?(\d{2})\b")
_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_SET_RE = re.compile(r"\b(OP|EB|ST|PRB)\s?-?\s?(\d{2})\b", re.IGNORECASE)


def event_date(text: str, set_dates: dict[str, str] | None = None) -> str | None:
    """Rough date of a tournament card from its name or event: season "26-27" = end of the season (30.06.2027),
    a year = 1 September of that year, a set code ("OP14 Release Event") = release of that set."""
    season = _SEASON_RE.search(text or "")
    if season and int(season.group(2)) == int(season.group(1)) + 1:
        return f"20{season.group(2)}-06-30"
    year = _YEAR_RE.search(text or "")
    if year:
        return f"{year.group(1)}-09-01"
    code = _SET_RE.search(text or "")
    if code and set_dates:
        return set_dates.get(f"{code.group(1).upper()}{code.group(2)}")
    return None


def stars_for(entry: PrizeEntry, product_name: str, price_changes: int, settings: PrizeSettings) -> tuple[int, list[str]]:
    if entry.placement in TOP_PLACEMENTS:
        return 5, ["Spitzenplatzierung"]
    base = PLACEMENT_BASE.get(entry.placement, 2)
    notes = [entry.placement]
    stars = base
    if any(ch.lower() in (product_name or "").lower() for ch in settings.top_characters):
        stars += 1
        notes.append("Top-Charakter")
    if entry.reissued:
        stars -= 1
        notes.append("erneut ausgegeben")
    if price_changes < settings.min_price_changes_60d:
        stars -= 1
        notes.append("wenig Handel")
    return max(1, min(5, stars)), notes


def phase_for(weeks: int | None, established: bool, settings: PrizeSettings) -> str:
    if established or weeks is None:
        return "Etabliert"
    if weeks < settings.snipe_weeks:
        return "Ausgabe läuft"
    if weeks < settings.fair_price_weeks:
        return "Angebotsspitze"
    return "Etabliert"


def required_discount(stars: int, settings: PrizeSettings) -> float:
    if stars >= 5:
        return settings.discount_5
    if stars == 4:
        return settings.discount_4
    if stars == 3:
        return settings.discount_3
    return settings.discount_low


def advice_for(card_stars: int, phase: str, entry: PrizeEntry, market: float | None, discount: float | None,
               change7: float | None, buy_signal: bool, settings: PrizeSettings, spike: float) -> str:
    if entry.placement in TOP_PLACEMENTS:
        return "Nicht snipen: hohes Fälschungsrisiko, nur über Auktionshäuser mit Echtheitsprüfung"
    if change7 is not None and change7 >= spike:
        return "Warten: Preissprung in den letzten 7 Tagen"
    if card_stars <= 2 and market and market >= settings.expensive_low_star_usd:
        return "Nicht zu diesem Preis kaufen: teuer für die Bewertung"
    need = required_discount(card_stars, settings)
    if buy_signal:
        return f"Kaufsignal: {discount * 100:.0f} % unter dem 30-Tage-Median (nötig {need * 100:.0f} %)"
    if phase == "Ausgabe läuft":
        return "Snipe-Fenster: Auktionen und neue Angebote direkt nach Events prüfen"
    if phase == "Angebotsspitze":
        if card_stars >= 4:
            return "Fairer Frühpreis: Preisvorschlag 15–20 % unter Angebot"
        return f"Abwarten, kaufen erst ab {need * 100:.0f} % unter dem 30-Tage-Median"
    return f"Kaufen erst ab {need * 100:.0f} % unter dem 30-Tage-Median"


def ebay_links(entry: PrizeEntry, product_name: str, number: str | None) -> dict[str, str]:
    if entry.search:
        query = entry.search
    else:
        base = re.sub(r"\s*[\(\[].*?[\)\]]", "", product_name or "").strip()
        base = re.sub(r"\s*-\s*[A-Z]{2,3}\d{2}-\d{3}\b", "", base).strip()
        parts = ["One Piece", base, number or "", entry.event if entry.event != "Turnier" else ""]
        query = " ".join(p for p in parts if p)
    q = urllib.parse.quote(query)
    return {
        "eBay Auktionen": f"https://www.ebay.de/sch/i.html?_nkw={q}&LH_Auction=1&_sop=1",
        "eBay neu": f"https://www.ebay.de/sch/i.html?_nkw={q}&_sop=10",
    }


def radar(conn: sqlite3.Connection, catalog: list[PrizeEntry], settings: PrizeSettings, day: str,
          spike_7d: float = 0.30, min_history_days: int = 14) -> tuple[list[PrizeCard], list[PrizeEntry]]:
    """All prize cards priced on `day`, plus catalogue entries that matched no product."""
    today = date.fromisoformat(day)
    first_seen = {
        row["product_id"]: row["first_day"]
        for row in conn.execute("SELECT product_id, MIN(day) AS first_day FROM prices GROUP BY product_id")
    }
    row = conn.execute("SELECT MIN(day) AS d FROM prices").fetchone()
    data_start = date.fromisoformat(row["d"]) if row and row["d"] else today

    matched_entries: set[int] = set()
    cards: list[PrizeCard] = []
    for snap in load_snapshots(conn, day):
        entry = None
        for index, candidate in enumerate(catalog):
            if candidate.matches(snap.name, snap.number, snap.product_id):
                entry = candidate
                matched_entries.add(index)
                break
        if entry is None:
            entry = detect(snap.name)
        if entry is None or (snap.market_usd is None and snap.ask_usd is None):
            continue

        price = None if snap.sold_on else snap.market_usd  # signals only from today's market price
        median, covered = median_before(snap.history, today)
        if covered < min_history_days or price is None:
            median = None
        discount = (1 - price / median) if median else None
        week_ago = price_on_or_before(snap.history, today - timedelta(days=7))
        change7 = (price / week_ago - 1) if price and week_ago else None
        since = (today - timedelta(days=60)).isoformat()
        recent = [p for d, p in snap.history if d >= since]
        changes = sum(1 for a, b in zip(recent, recent[1:]) if a != b)

        first = first_seen.get(snap.product_id)
        weeks = (today - date.fromisoformat(first)).days // 7 if first else None
        established = first is not None and (date.fromisoformat(first) - data_start).days <= 3
        phase = phase_for(weeks, established, settings)

        stars, notes = stars_for(entry, snap.name, changes, settings)
        need = required_discount(stars, settings)
        spiking = change7 is not None and change7 >= spike_7d
        overpriced = stars <= 2 and price is not None and price >= settings.expensive_low_star_usd
        buy_signal = (
            discount is not None and discount >= need and not spiking and not overpriced
            and entry.placement not in TOP_PLACEMENTS
        )
        links = {"Cardmarket": cardmarket_search_url(snap.name, snap.number)}
        links.update(ebay_links(entry, snap.name, snap.number))
        cards.append(PrizeCard(
            entry=entry, product_id=snap.product_id, sub_type=snap.sub_type, product_name=snap.name,
            number=snap.number, url=snap.url, market_usd=snap.market_usd, median30_usd=median, discount=discount,
            change7=change7, first_seen=first, weeks_listed=weeks, phase=phase, price_changes_60d=changes,
            stars=stars, star_notes=notes,
            advice=advice_for(stars, phase, entry, price, discount, change7, buy_signal, settings, spike_7d),
            buy_signal=buy_signal, links=links, sold_on=snap.sold_on, ask_usd=snap.ask_usd,
        ))

    cards.sort(key=lambda c: (not c.buy_signal, -c.stars, -(c.discount or -1)))
    unmatched = [entry for index, entry in enumerate(catalog) if index not in matched_entries]
    return cards, unmatched


PROMO_GROUP = "One Piece Promotion Cards"


def missing(conn: sqlite3.Connection, unmatched: list[PrizeEntry], day: str) -> list[dict]:
    """Why a catalogue card has no price today: known but nobody offers it (`no_offer`, with the last asking price), or
    not listed yet (`not_listed`, with other promo versions of the same number: maybe the name is just different)."""
    out = []
    for entry in unmatched:
        rows = conn.execute(
            """SELECT p.product_id, p.name, p.number, g.name AS group_name FROM products p
               LEFT JOIN groups g ON g.group_id = p.group_id WHERE p.number = ? OR p.product_id = ?""",
            (entry.number, entry.product_id)).fetchall()
        known = [r["product_id"] for r in rows if entry.matches(r["name"], r["number"], r["product_id"])]
        item = {"name": entry.name, "event": entry.event, "status": "no_offer" if known else "not_listed",
                "last_day": None, "low_usd": None, "similar": []}
        if known:
            last = conn.execute(
                f"""SELECT day, low, COALESCE(market, mid) AS price FROM prices
                    WHERE product_id IN ({",".join("?" * len(known))}) AND day <= ? ORDER BY day DESC LIMIT 1""",
                (*known, day)).fetchone()
            if last:
                item["last_day"] = last["day"]
                item["low_usd"] = last["low"] if last["low"] is not None else last["price"]
        else:
            item["similar"] = sorted(r["name"] for r in rows if r["group_name"] == PROMO_GROUP
                                     and not any(t.lower() in r["name"].lower() for t in entry.name_excludes))
        out.append(item)
    return sorted(out, key=lambda i: i["status"])

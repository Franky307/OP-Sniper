"""Display-Sniper: booster displays below market price on eBay.

eBay prices are usually well above Cardmarket. So the reference price is Cardmarket whenever the display
has a `cardmarket` product name: an eBay offer must beat both the Cardmarket trend minus `discount` and the
cheapest Cardmarket offer plus shipping. Without a Cardmarket match the median of the eBay offers is used.

For every configured display the sniper reads the current eBay offers (official Browse API) and
- reports new Buy-It-Now offers below that line (or below your own maximum price),
- reports auctions that end soon while the current bid is still below that line,
- reports offers that accept a price proposal (best offer) and are close to the line.
Warnings: wrong language, wrong pack count, seller with little or bad feedback, shipping from outside the EU,
and offers so cheap that fraud is likely.
Before an offer is reported or shown as the cheapest, its full text is read once (`offertext.item_verdict`): empty or
opened boxes, missing parts and other languages are dropped.
"""
from __future__ import annotations

import json
import re
import sqlite3
import statistics
import tomllib
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import cardmarket
from .ebay import EbayError
from .fmt import eur
from .offertext import LANGUAGE_LABEL, item_verdict

EU_COUNTRIES = ["DE", "AT", "NL", "BE", "LU", "FR", "IT", "ES", "PT", "IE", "DK", "SE", "FI", "PL", "CZ", "SK",
                "SI", "HR", "HU", "RO", "BG", "GR", "CY", "MT", "EE", "LV", "LT"]
DEFAULT_EXCLUDE = [
    r"\bjap(an|anisch|anese)?\b", r"\bjp\b", r"\bkorea", r"\bchines", r"\bsimplified\b", r"\bdeutsch\b",
    r"\bgerman\b", r"\bfranz", r"\bfrench\b", r"\bleer\b", r"\bempty\b", r"\bsleeves?\b", r"\bplaymat\b",
    r"\bspielmatte\b", r"\bcase\b", r"\bproxy\b", r"\brepack", r"\bcustom\b", r"\bsingle\b", r"\beinzeln",
    r"\b1\s*x?\s*booster\b", r"\bnur\s+karton\b", r"\bbox\s+only\b", r"\basia",
]
LANGUAGE_RE = re.compile(r"\b(englisch|english|eng|en)\b", re.IGNORECASE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS ebay_seen (item_id TEXT PRIMARY KEY, search TEXT, first_seen TEXT, total REAL);
CREATE TABLE IF NOT EXISTS ebay_alerts (item_id TEXT, kind TEXT, day TEXT, PRIMARY KEY (item_id, kind));
CREATE TABLE IF NOT EXISTS ebay_hits (item_id TEXT, kind TEXT, search TEXT, title TEXT, url TEXT, total REAL,
                                      line REAL, reason TEXT, warnings TEXT, seen TEXT, ends TEXT,
                                      PRIMARY KEY (item_id, kind));
CREATE TABLE IF NOT EXISTS ebay_checked (item_id TEXT PRIMARY KEY, day TEXT, verdict TEXT);
CREATE TABLE IF NOT EXISTS ebay_medians (day TEXT, search TEXT, median REAL, listings INTEGER,
                                         PRIMARY KEY (day, search));
"""


@dataclass
class DisplaySearch:
    name: str
    query: str
    max_price_eur: float | None = None
    discount: float = 0.15
    must_contain: list[str] = field(default_factory=lambda: ["display", "booster box", "box"])
    must_contain_also: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    default_exclude: bool = True
    alert_existing: bool = False
    expected_packs: int | None = 24
    cardmarket: str | None = None
    set_name: str | None = None
    note: str = ""


@dataclass
class DisplaySettings:
    marketplace: str = "EBAY_DE"
    auction_window_min: int = 60
    min_listings_for_median: int = 5
    best_offer_margin: float = 0.10
    min_seller_feedback: int = 10
    min_seller_percent: float = 97.0
    suspicious_below_median: float = 0.5
    cardmarket_enabled: bool = True
    cardmarket_shipping_eur: float = 8.0
    cardmarket_radar: bool = True
    cardmarket_discount: float = 0.10
    cardmarket_min_trend: float = 40.0
    eu_countries: list[str] = field(default_factory=lambda: list(EU_COUNTRIES))


@dataclass
class Listing:
    item_id: str
    title: str
    url: str
    price_eur: float
    shipping_eur: float | None
    total_eur: float
    buying: list[str]
    end: datetime | None
    bids: int
    country: str | None
    seller_score: int | None
    seller_percent: float | None


@dataclass
class DisplayHit:
    search: DisplaySearch
    listing: Listing
    kind: str  # "fixed", "auction", "offer"
    median: float | None
    line: float | None
    reason: str
    warnings: list[str]
    minutes_left: int | None = None
    ref: cardmarket.Reference | None = None


@dataclass
class SearchStats:
    search: DisplaySearch
    listings: int
    median: float | None
    cheapest: float | None
    baseline: bool
    ref: cardmarket.Reference | None = None
    line: float | None = None
    basis: str = ""
    offers: list = field(default_factory=list)


def load(path: str | Path) -> tuple[DisplaySettings, list[DisplaySearch]]:
    path = Path(path)
    settings = DisplaySettings()
    if not path.exists():
        return settings, []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    allowed = {f.name for f in fields(DisplaySettings)}
    for key, value in data.get("settings", {}).items():
        if key not in allowed:
            raise ValueError(f"Unbekannte Einstellung [settings] {key} in displays.toml")
        setattr(settings, key, value)
    searches = []
    allowed = {f.name for f in fields(DisplaySearch)}
    for raw in data.get("display", []):
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(f"Unbekannte Felder in displays.toml bei '{raw.get('name')}': {sorted(unknown)}")
        item = DisplaySearch(**raw)
        if item.max_price_eur is not None and item.max_price_eur <= 0:
            item.max_price_eur = None
        searches.append(item)
    return settings, searches


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    cardmarket.connect(conn)
    return conn


def _money(value: dict | None) -> float | None:
    if not value or value.get("currency") != "EUR":
        return None
    try:
        return float(value["value"])
    except (KeyError, TypeError, ValueError):
        return None


def parse(item: dict) -> Listing | None:
    buying = item.get("buyingOptions") or []
    price = _money(item.get("currentBidPrice")) if "AUCTION" in buying and item.get("currentBidPrice") else None
    if price is None:
        price = _money(item.get("price"))
    if price is None:
        return None
    shipping = None
    options = item.get("shippingOptions") or []
    if options:
        if options[0].get("shippingCostType") != "CALCULATED":
            shipping = _money(options[0].get("shippingCost"))
    end = None
    if item.get("itemEndDate"):
        try:
            end = datetime.fromisoformat(item["itemEndDate"].replace("Z", "+00:00"))
        except ValueError:
            end = None
    seller = item.get("seller") or {}
    percent = seller.get("feedbackPercentage")
    return Listing(
        item_id=str(item.get("itemId")),
        title=item.get("title") or "",
        url=item.get("itemWebUrl") or "",
        price_eur=price,
        shipping_eur=shipping,
        total_eur=price + (shipping or 0.0),
        buying=buying,
        end=end,
        bids=int(item.get("bidCount") or 0),
        country=(item.get("itemLocation") or {}).get("country"),
        seller_score=seller.get("feedbackScore"),
        seller_percent=float(percent) if percent not in (None, "") else None,
    )


def relevant(listing: Listing, search: DisplaySearch) -> bool:
    """Title must contain one word of `must_contain` and, if given, one of `must_contain_also`.
    The title is padded with spaces so that words like " en " also match at its start or end."""
    title = f" {listing.title.lower()} "
    if not any(word.lower() in title for word in search.must_contain):
        return False
    if search.must_contain_also and not any(word.lower() in title for word in search.must_contain_also):
        return False
    patterns = (DEFAULT_EXCLUDE if search.default_exclude else []) + [re.escape(w.lower()) for w in search.exclude]
    return not any(re.search(pattern, title) for pattern in patterns)


def warnings_for(listing: Listing, search: DisplaySearch, median: float | None, settings: DisplaySettings) -> list[str]:
    """`median` is the reference price: Cardmarket trend if known, otherwise the eBay median."""
    out = []
    if not LANGUAGE_RE.search(listing.title):
        out.append("Sprache im Titel nicht genannt: vor dem Kauf nachfragen")
    if search.expected_packs and re.search(r"\b(36|30|18|12)\s*(booster|packs?)\b", listing.title.lower()):
        out.append(f"Packzahl passt nicht: diese Displays haben {search.expected_packs} Booster")
    if listing.seller_score is not None and listing.seller_score < settings.min_seller_feedback:
        out.append(f"Verkäufer mit nur {listing.seller_score} Bewertungen")
    if listing.seller_percent is not None and listing.seller_percent < settings.min_seller_percent:
        out.append(f"Verkäufer nur {listing.seller_percent:.1f} % positiv")
    if listing.country and listing.country not in settings.eu_countries:
        out.append(f"Versand aus {listing.country}: Zoll und Einfuhrumsatzsteuer möglich")
    if median and listing.total_eur < median * settings.suspicious_below_median:
        out.append("Auffällig billig: Fälschung oder Betrug möglich, nur mit eBay-Käuferschutz zahlen")
    if listing.shipping_eur is None:
        out.append("Versandkosten unbekannt")
    return out


def _line(search: DisplaySearch, median: float | None, ref: cardmarket.Reference | None,
          settings: DisplaySettings) -> tuple[float | None, str]:
    """Highest total price (incl. shipping) that still counts as a deal, and what it is based on."""
    bounds = []
    basis = ""
    if ref:
        parts = []
        if ref.trend:
            parts.append(ref.trend * (1 - search.discount))
        if ref.low:
            parts.append(ref.low + settings.cardmarket_shipping_eur)
        if parts:
            bounds.append(min(parts))
            basis = "cardmarket"
    if search.max_price_eur:
        bounds.append(search.max_price_eur)
        basis = basis or "max"
    if bounds:
        return min(bounds), basis
    # eBay prices sit well above Cardmarket. Fall back to the eBay median only for displays without a
    # Cardmarket product; if the Cardmarket price is missing for a while, wait instead of guessing.
    if median and not (search.cardmarket or search.set_name):
        return median * (1 - search.discount), "ebay"
    return None, ""


def _gap_text(total: float, median: float | None, ref: cardmarket.Reference | None, basis: str) -> str:
    if basis == "cardmarket" and ref:
        parts = []
        if ref.trend:
            parts.append(f"{(1 - total / ref.trend) * 100:.0f} % unter dem Cardmarket-Trend")
        if ref.low:
            parts.append(f"{eur(ref.low - total)} unter dem günstigsten Cardmarket-Angebot (ohne dessen Versand)")
        return ", ".join(parts)
    if basis == "ebay" and median:
        return f"{(1 - total / median) * 100:.0f} % unter dem eBay-Median"
    return "unter deinem Höchstpreis"


def _alerted(conn: sqlite3.Connection, item_id: str, kind: str) -> bool:
    return conn.execute("SELECT 1 FROM ebay_alerts WHERE item_id = ? AND kind = ?", (item_id, kind)).fetchone() is not None


MAX_READS = 6  # cheapest offers per display whose text is read in one run


def _text_check(conn: sqlite3.Connection, read: Callable[[str], dict] | None, item_id: str, name: str,
                today: str) -> dict | None:
    """What the full text of an offer says: {"ok", "why", "language", "good"}. Read once, then remembered."""
    row = conn.execute("SELECT verdict FROM ebay_checked WHERE item_id = ?", (item_id,)).fetchone()
    if row:
        return json.loads(row["verdict"])
    if read is None:
        return None
    try:
        v = item_verdict(read(item_id), "sealed", name)
    except EbayError:
        return None
    other = v.language not in (None, "en", "mixed")
    out = {"ok": not v.issues and not other, "why": v.problems, "language": v.language, "good": v.good}
    conn.execute("INSERT OR REPLACE INTO ebay_checked (item_id, day, verdict) VALUES (?, ?, ?)",
                 (item_id, today, json.dumps(out, ensure_ascii=False)))
    return out


def _add_text_check(hit: DisplayHit, check: dict) -> DisplayHit:
    if check["language"] == "en":
        hit.warnings = [w for w in hit.warnings if not w.startswith("Sprache im Titel")]
    elif check["language"] == "mixed":
        hit.warnings.append(f"Text: {LANGUAGE_LABEL['mixed']}, vor dem Kauf nachfragen")
    found = (["Englisch"] if check["language"] == "en" else []) + \
        [{"sealed": "versiegelt", "complete": "vollständig"}[g] for g in check["good"]]
    hit.reason += "; Beschreibung geprüft: " + (", ".join(found) if found else "keine fehlenden Teile genannt")
    return hit


def run(conn: sqlite3.Connection, settings: DisplaySettings, searches: list[DisplaySearch],
        fetch: Callable[[str, str, float | None, str], list[dict]], now: datetime | None = None,
        refs: dict[str, cardmarket.Reference] | None = None,
        read: Callable[[str], dict] | None = None) -> tuple[list[DisplayHit], list[SearchStats]]:
    """`fetch`: eBay search, `read`: one whole offer by its item id (description and item specifics)."""
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    hits: list[DisplayHit] = []
    stats: list[SearchStats] = []
    refs = refs or {}
    for search in searches:
        ref = refs.get(search.name)
        known = conn.execute("SELECT COUNT(*) FROM ebay_seen WHERE search = ?", (search.name,)).fetchone()[0]
        baseline = known == 0
        fixed = [l for l in (parse(i) for i in fetch(search.query, "FIXED_PRICE", None, "newlyListed")) if l]
        fixed = [l for l in fixed if relevant(l, search)]
        totals = [l.total_eur for l in fixed]
        median = statistics.median(totals) if len(totals) >= settings.min_listings_for_median else None
        line, basis = _line(search, median, ref, settings)
        ref_price = ref.trend if ref and ref.trend else median
        if median:
            conn.execute("INSERT OR REPLACE INTO ebay_medians (day, search, median, listings) VALUES (?, ?, ?, ?)",
                         (today, search.name, median, len(totals)))

        for listing in fixed:
            is_new = conn.execute("SELECT 1 FROM ebay_seen WHERE item_id = ?", (listing.item_id,)).fetchone() is None
            if is_new:
                conn.execute("INSERT INTO ebay_seen (item_id, search, first_seen, total) VALUES (?, ?, ?, ?)",
                             (listing.item_id, search.name, now.isoformat(timespec="seconds"), listing.total_eur))
            if (baseline and not search.alert_existing) or line is None:
                continue
            gap = _gap_text(listing.total_eur, median, ref, basis)
            if is_new and listing.total_eur <= line and not _alerted(conn, listing.item_id, "fixed"):
                hits.append(DisplayHit(search, listing, "fixed", median, line, f"Neues Sofort-Kaufen-Angebot, {gap}",
                                       warnings_for(listing, search, ref_price, settings), ref=ref))
            elif ("BEST_OFFER" in listing.buying and listing.total_eur <= line * (1 + settings.best_offer_margin)
                  and listing.total_eur > line and not _alerted(conn, listing.item_id, "offer")):
                hits.append(DisplayHit(search, listing, "offer", median, line,
                                       "Preisvorschlag möglich und nah an deiner Grenze: Angebot knapp darunter machen",
                                       warnings_for(listing, search, ref_price, settings), ref=ref))

        auctions = [l for l in (parse(i) for i in fetch(search.query, "AUCTION", None, "endingSoonest")) if l]
        for listing in auctions:
            if not relevant(listing, search) or listing.end is None or line is None:
                continue
            minutes = int((listing.end - now).total_seconds() // 60)
            if 0 <= minutes <= settings.auction_window_min and listing.total_eur <= line \
                    and not _alerted(conn, listing.item_id, "auction"):
                hits.append(DisplayHit(search, listing, "auction", median, line,
                                       f"Auktion endet in {minutes} Minuten, aktuell {listing.bids} Gebote",
                                       warnings_for(listing, search, ref_price, settings), minutes_left=minutes,
                                       ref=ref))

        cheapest = []  # the three cheapest whose text names nothing wrong
        for n, listing in enumerate(sorted(fixed, key=lambda l: l.total_eur)):
            check = _text_check(conn, read if n < MAX_READS else None, listing.item_id, search.name, today)
            if not check or check["ok"]:
                cheapest.append(listing)
            if len(cheapest) == 3:
                break
        offers = [{"title": l.title, "total_eur": round(l.total_eur, 2), "url": l.url} for l in cheapest]
        stats.append(SearchStats(search, len(fixed), median, cheapest[0].total_eur if cheapest else None, baseline,
                                 ref=ref, line=line, basis=basis, offers=offers))
    checked = []
    for hit in hits:
        check = _text_check(conn, read, hit.listing.item_id, hit.search.name, today)
        if check and not check["ok"]:
            print(f"{hit.search.name}: {eur(hit.listing.total_eur)} aussortiert ({', '.join(check['why'])})")
            continue
        checked.append(_add_text_check(hit, check) if check else hit)
    conn.execute("DELETE FROM ebay_checked WHERE day < ?", ((now - timedelta(days=60)).date().isoformat(),))
    conn.commit()
    return checked, stats


def remember(conn: sqlite3.Connection, hit: DisplayHit, day: str) -> None:
    conn.execute("INSERT OR REPLACE INTO ebay_alerts (item_id, kind, day) VALUES (?, ?, ?)",
                 (hit.listing.item_id, hit.kind, day))
    conn.commit()


def store_hit(conn: sqlite3.Connection, hit: DisplayHit, now: datetime) -> None:
    """Keep a hit for the phone app: listing data only (title, link, price), never seller data."""
    listing = hit.listing
    conn.execute(
        "INSERT OR REPLACE INTO ebay_hits (item_id, kind, search, title, url, total, line, reason, warnings, seen, ends) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (listing.item_id, hit.kind, hit.search.name, listing.title, listing.url, listing.total_eur, hit.line,
         hit.reason, json.dumps(hit.warnings, ensure_ascii=False), now.isoformat(timespec="seconds"),
         listing.end.isoformat(timespec="seconds") if listing.end else None))
    cutoff = (now - timedelta(days=30)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM ebay_hits WHERE seen < ?", (cutoff,))
    conn.commit()

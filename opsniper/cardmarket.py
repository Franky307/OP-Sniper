"""Cardmarket price guide for sealed One Piece products.

Cardmarket publishes a product catalog and a price guide per game as public files, once a day
(One Piece = game 18). No API account and no scraping: we download the two files at most once a day
and keep only non-single products (booster boxes, boosters, decks, promo products).

Fields per product: `low` (cheapest current offer, without shipping) and `trend` (Cardmarket's price
trend). For sealed products the 1/7/30-day averages are usually empty.
"""
from __future__ import annotations

import json
import re
import sqlite3
import statistics
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

BASE_URL = "https://downloads.s3.cardmarket.com/productCatalog"
ONE_PIECE_GAME = 18
BOOSTER_BOX_CATEGORY = 1624
PROMO_PRODUCT_CATEGORY = 1628
CODE_RE = re.compile(r"\(([A-Z]{1,5}\d{0,2}-\d{3})\)")
NOT_ENGLISH = re.compile(r"non-english|chinese|japanese|korean|asia region|\bempty\b", re.IGNORECASE)
ENGLISH_VERSION = re.compile(r"english version|\(english\)|\benglish edition\b|- en\b", re.IGNORECASE)


def is_english(name: str | None) -> bool:
    """English product. "4th Japanese Anniversary Set (English Version)" is English; "(Asia Region Legal)",
    "(Chinese Edition)" and "Non-English" are not."""
    name = name or ""
    if re.search(r"non-english|asia region|chinese edition|\bempty\b", name, re.IGNORECASE):
        return False
    return bool(ENGLISH_VERSION.search(name)) or not NOT_ENGLISH.search(name)
USER_AGENT = "op-sniper/0.6 (private collection tracker; daily download)"

NOT_EU_ENGLISH = re.compile(r"asia region|non-english|\bcase\b|sleeved|booster pack case", re.IGNORECASE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS cm_products (id_product INTEGER PRIMARY KEY, name TEXT, id_category INTEGER,
                                        category TEXT, id_expansion INTEGER, date_added TEXT);
CREATE TABLE IF NOT EXISTS cm_prices (day TEXT, id_product INTEGER, low REAL, trend REAL, avg7 REAL, avg30 REAL,
                                      PRIMARY KEY (id_product, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cm_singles (id_product INTEGER PRIMARY KEY, name TEXT, number TEXT, id_expansion INTEGER,
                                       low REAL, trend REAL, avg7 REAL, avg30 REAL, day TEXT);
CREATE INDEX IF NOT EXISTS idx_cm_singles_number ON cm_singles (number);
CREATE TABLE IF NOT EXISTS cm_alerts (id_product INTEGER PRIMARY KEY, day TEXT, low REAL);
"""


class CardmarketError(RuntimeError):
    pass


@dataclass
class Reference:
    id_product: int
    name: str
    day: str
    low: float | None
    trend: float | None


@dataclass
class SyncResult:
    status: str  # "new", "unchanged", "skipped"
    guide_day: str | None
    products: int = 0
    prices: int = 0


@dataclass
class Deal:
    ref: Reference
    discount: float
    median_low: float | None
    warnings: list[str]


class CardmarketClient:
    def __init__(self, game: int = ONE_PIECE_GAME, timeout: int = 60, retries: int = 3):
        self.game = game
        self.timeout = timeout
        self.retries = retries

    def _get(self, path: str) -> dict:
        url = f"{BASE_URL}/{path}"
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        last = None
        for attempt in range(self.retries):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read())
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
                last = error
                time.sleep(2 * (attempt + 1))
        raise CardmarketError(f"Cardmarket-Datei nicht erreichbar ({url}): {last}")

    def price_guide(self) -> dict:
        return self._get(f"priceGuide/price_guide_{self.game}.json")

    def products(self) -> dict:
        return self._get(f"productList/products_nonsingles_{self.game}.json")

    def singles(self) -> dict:
        return self._get(f"productList/products_singles_{self.game}.json")


def connect(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def guide_day(created_at: str) -> str:
    """'2026-12-11T02:42:35+0100' -> '2026-12-11' (date where Cardmarket published it)."""
    return datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%S%z").date().isoformat()


def _local_today(now: datetime) -> str:
    # Cardmarket publishes overnight in Central European time; UTC+1 is close enough for the daily check.
    return (now.astimezone(timezone.utc) + timedelta(hours=1)).date().isoformat()


def sync(conn: sqlite3.Connection, client, now: datetime | None = None, recheck_hours: float = 2.0,
         keep_days: int = 400) -> SyncResult:
    """Download the price guide once per day and store prices of non-single products."""
    connect(conn)
    now = now or datetime.now(timezone.utc)
    stored = _meta(conn, "cm_guide_created")
    stored_day = guide_day(stored) if stored else None
    if stored_day == _local_today(now):
        return SyncResult("skipped", stored_day)
    checked = _meta(conn, "cm_checked")
    if checked and now - datetime.fromisoformat(checked) < timedelta(hours=recheck_hours):
        return SyncResult("skipped", stored_day)

    guide = client.price_guide()
    _set_meta(conn, "cm_checked", now.isoformat(timespec="seconds"))
    created = guide.get("createdAt")
    if not created or created == stored:
        conn.commit()
        return SyncResult("unchanged", stored_day)

    catalog = client.products()
    products = catalog.get("products") or []
    conn.executemany(
        "INSERT OR REPLACE INTO cm_products (id_product, name, id_category, category, id_expansion, date_added) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(p["idProduct"], p.get("name"), p.get("idCategory"), p.get("categoryName"), p.get("idExpansion"),
          p.get("dateAdded")) for p in products if "idProduct" in p],
    )
    sealed = {p["idProduct"] for p in products if "idProduct" in p}
    day = guide_day(created)
    rows = [(day, g["idProduct"], g.get("low"), g.get("trend"), g.get("avg7"), g.get("avg30"))
            for g in guide.get("priceGuides") or [] if g.get("idProduct") in sealed]
    conn.executemany("INSERT OR REPLACE INTO cm_prices (day, id_product, low, trend, avg7, avg30) "
                     "VALUES (?, ?, ?, ?, ?, ?)", rows)
    _store_singles(conn, client, guide, day)
    cutoff = (date.fromisoformat(day) - timedelta(days=keep_days)).isoformat()
    conn.execute("DELETE FROM cm_prices WHERE day < ?", (cutoff,))
    _set_meta(conn, "cm_guide_created", created)
    conn.commit()
    return SyncResult("new", day, products=len(products), prices=len(rows))


def latest_day(conn: sqlite3.Connection) -> str | None:
    """Day of the newest stored price guide."""
    created = _meta(conn, "cm_guide_created")
    return guide_day(created) if created else None


def radar_due(conn: sqlite3.Connection) -> str | None:
    """Day of the stored price guide if the radar has not reported on it yet (the early run only loads the guide)."""
    day = latest_day(conn)
    return day if day and day != _meta(conn, "cm_radar_day") else None


def radar_done(conn: sqlite3.Connection, day: str) -> None:
    _set_meta(conn, "cm_radar_day", day)
    conn.commit()


def _store_singles(conn: sqlite3.Connection, client, guide: dict, day: str) -> int:
    """Latest Cardmarket prices of all single cards (no history: TCGplayer data has that)."""
    if not hasattr(client, "singles"):
        return 0
    catalog = client.singles().get("products") or []
    prices = {g["idProduct"]: g for g in guide.get("priceGuides") or [] if "idProduct" in g}
    rows = []
    for p in catalog:
        g = prices.get(p.get("idProduct"))
        if not g or (g.get("low") is None and g.get("trend") is None):
            continue
        code = CODE_RE.search(p.get("name") or "")
        rows.append((p["idProduct"], p.get("name"), code.group(1) if code else None, p.get("idExpansion"),
                     g.get("low"), g.get("trend"), g.get("avg7"), g.get("avg30"), day))
    conn.execute("DELETE FROM cm_singles")
    conn.executemany("INSERT INTO cm_singles (id_product, name, number, id_expansion, low, trend, avg7, avg30, day) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return len(rows)


def singles_by_number(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """Card code -> all Cardmarket versions of that card with their prices."""
    out: dict[str, list[dict]] = {}
    for row in conn.execute("SELECT * FROM cm_singles WHERE number IS NOT NULL ORDER BY id_product"):
        out.setdefault(row["number"], []).append(dict(row))
    return out


def promo_products(conn: sqlite3.Connection, day: str | None = None) -> list[dict]:
    """English Cardmarket promo products (collections, anniversary sets, gift boxes ...) with prices."""
    day = day or latest_day(conn)
    rows = conn.execute(
        "SELECT c.id_product, c.name, c.date_added, p.low, p.trend FROM cm_products c "
        "LEFT JOIN cm_prices p ON p.id_product = c.id_product AND p.day = ? "
        "WHERE c.id_category = ? ORDER BY c.date_added DESC", (day, PROMO_PRODUCT_CATEGORY)).fetchall()
    return [dict(r) for r in rows if is_english(r["name"])]


def new_products(conn: sqlite3.Connection, day: str | None = None) -> list[dict]:
    """English booster boxes and promo products with their date on Cardmarket and latest prices."""
    day = day or latest_day(conn)
    rows = conn.execute(
        "SELECT c.id_product, c.name, c.id_category, c.date_added, p.low, p.trend FROM cm_products c "
        "LEFT JOIN cm_prices p ON p.id_product = c.id_product AND p.day = ? "
        "WHERE c.id_category IN (?, ?) ORDER BY c.date_added DESC",
        (day, BOOSTER_BOX_CATEGORY, PROMO_PRODUCT_CATEGORY)).fetchall()
    out = []
    for r in rows:
        if r["id_category"] == BOOSTER_BOX_CATEGORY and not is_eu_english_box(r["name"], r["id_category"]):
            continue
        if not is_english(r["name"]):
            continue
        out.append(dict(r))
    return out


def is_eu_english_box(name: str, id_category: int | None) -> bool:
    return id_category == BOOSTER_BOX_CATEGORY and not NOT_EU_ENGLISH.search(name or "")


def _name_words(text: str) -> set[str]:
    """Lower-case words; "Vol. 2" becomes "vol2" so volumes can be compared."""
    text = re.sub(r"\bvol(?:ume)?\.?\s*(\d+)", r"vol\1", (text or "").lower().replace("\u2019", "'"))
    return set(re.findall(r"[a-z0-9']+", text))


def _volume(words: set[str]) -> set[str]:
    """Volume markers of a name; no marker counts as volume 1 ("The Best" = "The Best Vol. 1")."""
    return {w for w in words if re.fullmatch(r"vol\d+", w)} or {"vol1"}


def find_box(conn: sqlite3.Connection, set_name: str) -> sqlite3.Row | None:
    """English booster box of a set by its name ("Emperors in the New World"), newest first.
    The volume has to match, so "The Best" does not pick "The Best Vol. 2"."""
    connect(conn)
    stop = {"the", "of", "a", "booster", "box"}
    all_words = _name_words(set_name) - stop
    volume = _volume(all_words)
    words = all_words - volume
    for row in conn.execute("SELECT * FROM cm_products WHERE id_category = ? ORDER BY date_added DESC",
                            (BOOSTER_BOX_CATEGORY,)):
        name_words = _name_words(row["name"])
        if (words and is_eu_english_box(row["name"], row["id_category"]) and words <= name_words
                and _volume(name_words) == volume):
            return row
    return None


SET_CODE_RE = re.compile(r"^\s*(OP|EB|PRB|PEB|ST)\s*-?\s*(\d{1,2})\b", re.IGNORECASE)


def find_box_by_code(conn: sqlite3.Connection, code: str | None) -> sqlite3.Row | None:
    """English booster box whose name carries the set code ("OP19 Booster Box" for OP-19), newest first.
    Cardmarket names new sets like this until Bandai publishes the English set name."""
    m = SET_CODE_RE.match(code or "")
    if not m:
        return None
    pattern = re.compile(rf"(?<![A-Z]){m.group(1)}\s*-?\s*0*{int(m.group(2))}(?!\d)", re.IGNORECASE)
    for row in conn.execute("SELECT * FROM cm_products WHERE id_category = ? ORDER BY date_added DESC",
                            (BOOSTER_BOX_CATEGORY,)):
        if is_eu_english_box(row["name"], row["id_category"]) and pattern.search(row["name"] or ""):
            return row
    return None


def box_for(conn: sqlite3.Connection, cardmarket_name: str | None, set_name: str | None,
            display_name: str | None = None) -> sqlite3.Row | None:
    """The Cardmarket booster box of a display from `displays.toml`: exact Cardmarket name, else the set name,
    else the set code at the start of the display name ("OP-19 Come In, World" → "OP19 Booster Box")."""
    row = find(conn, cardmarket_name) if cardmarket_name else None
    if row is None and set_name:
        row = find_box(conn, set_name)
    if row is None and display_name:
        row = find_box_by_code(conn, display_name)
    return row


def other_boxes(conn: sqlite3.Connection, own_ids: set[int], day: str | None = None) -> list[dict]:
    """All English booster boxes that are not in `displays.toml`, with the latest prices (for Nice-to-have)."""
    day = day or latest_day(conn)
    rows = conn.execute(
        "SELECT c.id_product, c.name, c.id_category, c.date_added, p.low, p.trend FROM cm_products c "
        "LEFT JOIN cm_prices p ON p.id_product = c.id_product AND p.day = ? WHERE c.id_category = ? "
        "ORDER BY c.date_added DESC", (day, BOOSTER_BOX_CATEGORY)).fetchall()
    return [dict(r) for r in rows if r["id_product"] not in own_ids and is_eu_english_box(r["name"], r["id_category"])]


def find(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    connect(conn)
    return conn.execute("SELECT * FROM cm_products WHERE lower(name) = lower(?)", (name.strip(),)).fetchone()


def suggestions(conn: sqlite3.Connection, name: str, limit: int = 5) -> list[str]:
    words = [w for w in re.findall(r"[a-z0-9']+", name.lower()) if len(w) > 2 and w not in {"the", "booster", "box"}]
    if not words:
        return []
    rows = conn.execute("SELECT name, id_category FROM cm_products").fetchall()
    scored = []
    for row in rows:
        lower = (row["name"] or "").lower()
        score = sum(word in lower for word in words)
        if score:
            scored.append((-score, row["id_category"] != BOOSTER_BOX_CATEGORY, len(lower), row["name"]))
    return [item[3] for item in sorted(scored)[:limit]]


def latest(conn: sqlite3.Connection, id_product: int, max_age_days: int = 3,
           today: str | None = None) -> Reference | None:
    row = conn.execute(
        "SELECT p.day, p.low, p.trend, c.name FROM cm_prices p JOIN cm_products c USING (id_product) "
        "WHERE p.id_product = ? ORDER BY p.day DESC LIMIT 1", (id_product,)).fetchone()
    if row is None:
        return None
    today = today or datetime.now(timezone.utc).date().isoformat()
    if (date.fromisoformat(today) - date.fromisoformat(row["day"])).days > max_age_days:
        return None
    return Reference(id_product, row["name"], row["day"], row["low"], row["trend"])


def reference_for(conn: sqlite3.Connection, name: str, today: str | None = None) -> Reference | None:
    product = find(conn, name)
    return latest(conn, product["id_product"], today=today) if product else None


def median_low(conn: sqlite3.Connection, id_product: int, day: str, days: int = 30) -> float | None:
    start = (date.fromisoformat(day) - timedelta(days=days)).isoformat()
    values = [r[0] for r in conn.execute(
        "SELECT low FROM cm_prices WHERE id_product = ? AND day >= ? AND day < ? AND low IS NOT NULL",
        (id_product, start, day))]
    return statistics.median(values) if len(values) >= 5 else None


def boxes(conn: sqlite3.Connection, day: str) -> list[Reference]:
    rows = conn.execute(
        "SELECT p.id_product, p.day, p.low, p.trend, c.name, c.id_category FROM cm_prices p "
        "JOIN cm_products c USING (id_product) WHERE p.day = ? ORDER BY c.date_added DESC", (day,)).fetchall()
    return [Reference(r["id_product"], r["name"], r["day"], r["low"], r["trend"])
            for r in rows if is_eu_english_box(r["name"], r["id_category"])]


def radar(conn: sqlite3.Connection, day: str, discount: float = 0.10, min_trend: float = 40.0,
          suspicious: float = 0.5, realert_days: int = 7) -> list[Deal]:
    """English booster boxes whose cheapest Cardmarket offer is clearly below the trend price."""
    deals = []
    for ref in boxes(conn, day):
        if not ref.low or not ref.trend or ref.trend < min_trend:
            continue
        gap = 1 - ref.low / ref.trend
        if gap < discount:
            continue
        last = conn.execute("SELECT day, low FROM cm_alerts WHERE id_product = ?", (ref.id_product,)).fetchone()
        if last and last["low"] is not None and ref.low >= last["low"] * 0.98 \
                and (date.fromisoformat(day) - date.fromisoformat(last["day"])).days < realert_days:
            continue
        warnings = ["Preis ohne Versand; das Angebot kann seit der Nacht verkauft sein"]
        if ref.low < ref.trend * suspicious:
            warnings.append("Auffällig billig: Beschreibung, Sprache und Verkäuferbewertungen genau prüfen")
        deals.append(Deal(ref, gap, median_low(conn, ref.id_product, day), warnings))
    return deals


def remember(conn: sqlite3.Connection, deal: Deal) -> None:
    conn.execute("INSERT OR REPLACE INTO cm_alerts (id_product, day, low) VALUES (?, ?, ?)",
                 (deal.ref.id_product, deal.ref.day, deal.ref.low))
    conn.commit()


def search(conn: sqlite3.Connection, text: str, limit: int = 30) -> list[sqlite3.Row]:
    connect(conn)
    return conn.execute(
        "SELECT c.id_product, c.name, c.category, "
        "(SELECT low FROM cm_prices p WHERE p.id_product = c.id_product ORDER BY day DESC LIMIT 1) AS low, "
        "(SELECT trend FROM cm_prices p WHERE p.id_product = c.id_product ORDER BY day DESC LIMIT 1) AS trend "
        "FROM cm_products c WHERE lower(c.name) LIKE ? ORDER BY c.date_added DESC LIMIT ?",
        (f"%{text.lower()}%", limit)).fetchall()

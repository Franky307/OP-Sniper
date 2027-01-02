"""Produkt-Radar: what is inside a product worth, which new products appear, how sealed products behave.

1. Collections (Premium Card Collections, celebration packs, event packs, anniversary sets): the cards of one
   product carry its name in brackets, e.g. "Monkey.D.Luffy (Premium Card Collection -Best Selection Vol. 5-)".
   Summing their market prices gives the content value; against the MSRP this shows whether buying at MSRP pays.
2. New products: a collection or sealed product seen for the first time in the last days -> alert, so a
   pre-order at MSRP is not missed.
3. Sealed products (booster boxes, cases, premium boosters ...): price against its first recorded price and the
   30-day median. Products still in print rarely gain value, because Bandai reprints to demand.
"""
from __future__ import annotations

import re
import sqlite3
import statistics
import tomllib
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from pathlib import Path

from .signals import median_before

COLLECTION_RE = re.compile(
    r"\(([^()]*?(?:Premium Card Collection|Celebration Pack|Anniversary Set|Event Pack|Best Selection|"
    r"Winner Pack|Finalist Card Set|Champion Card Set|Top Player Pack)[^()]*?)\)",
    re.IGNORECASE,
)
SEALED_WORDS = ("booster box", "booster case", "case", "booster pack", "premium booster", "extra booster",
                "double pack", "starter deck", "gift collection", "tin", "bundle", "display",
                "premium card collection", "card collection", "anniversary set", "illustration box",
                "devil fruits collection", "storage box set", "gift box", "pack set", "playmat&card set")


@dataclass
class ProductSettings:
    msrp_usd: dict = field(default_factory=lambda: {"Premium Card Collection": 25.0})
    new_product_days: int = 7
    sealed_min_weeks_for_dip: int = 12
    sealed_dip: float = 0.10
    alerts: bool = True


@dataclass
class Collection:
    label: str
    cards: int
    value_usd: float
    msrp_usd: float | None
    ratio: float | None
    first_seen: str
    is_new: bool


@dataclass
class SealedProduct:
    product_id: int
    name: str
    group_name: str | None
    market_usd: float
    first_price_usd: float | None
    first_seen: str
    weeks_listed: int
    change_since_start: float | None
    discount30: float | None
    is_new: bool
    buy_signal: bool
    advice: str


def load_product_settings(config_path: str | Path) -> ProductSettings:
    settings = ProductSettings()
    path = Path(config_path)
    if not path.exists():
        return settings
    data = tomllib.loads(path.read_text(encoding="utf-8")).get("products", {})
    allowed = {f.name for f in fields(ProductSettings)}
    for key, value in data.items():
        if key not in allowed:
            raise ValueError(f"Unbekannte Einstellung [products] {key} in config.toml")
        setattr(settings, key, value)
    return settings


def collection_label(name: str) -> str | None:
    match = COLLECTION_RE.search(name or "")
    return match.group(1).strip() if match else None


def is_sealed(name: str, number: str | None) -> bool:
    if number:
        return False
    lowered = (name or "").lower()
    return any(re.search(rf"\b{re.escape(word)}\b", lowered) for word in SEALED_WORDS)


def _msrp_for(label: str, settings: ProductSettings) -> float | None:
    for pattern, value in settings.msrp_usd.items():
        if pattern.lower() in label.lower():
            return float(value)
    return None


def _latest_prices(conn: sqlite3.Connection, day: str):
    return conn.execute(
        """SELECT pr.product_id, MAX(pr.market) AS market, MAX(pr.mid) AS ask, p.name, p.number, g.name AS group_name
           FROM prices pr JOIN products p ON p.product_id = pr.product_id
           LEFT JOIN groups g ON g.group_id = p.group_id
           WHERE pr.day = ? GROUP BY pr.product_id""",
        (day,),
    ).fetchall()


def _last_sale(conn: sqlite3.Connection, product_id: int, day: str, days: int = 95) -> float | None:
    """Latest market price of the last `days` days. Asking prices say nothing about what the content is worth."""
    since = (date.fromisoformat(day) - timedelta(days=days)).isoformat()
    row = conn.execute("SELECT market FROM prices WHERE product_id = ? AND day >= ? AND day <= ? AND market IS NOT NULL "
                       "ORDER BY day DESC, market DESC LIMIT 1", (product_id, since, day)).fetchone()
    return row["market"] if row else None


def analyse(conn: sqlite3.Connection, settings: ProductSettings, day: str,
            min_history_days: int = 14) -> tuple[list[Collection], list[SealedProduct], dict]:
    today = date.fromisoformat(day)
    new_since = (today - timedelta(days=settings.new_product_days)).isoformat()
    first_seen = {r["product_id"]: r["d"] for r in conn.execute(
        "SELECT product_id, MIN(day) AS d FROM prices GROUP BY product_id")}
    row = conn.execute("SELECT MIN(day) AS d FROM prices").fetchone()
    data_start = row["d"] if row and row["d"] else day

    groups: dict[str, list[tuple[int, float | None]]] = {}
    sealed: list[SealedProduct] = []
    for r in _latest_prices(conn, day):
        sold = r["market"]  # signals only from sales; an offer still counts as "listed" (new products)
        if sold is None and r["ask"] is None:
            continue
        label = collection_label(r["name"])
        if label:
            groups.setdefault(label, []).append(
                (r["product_id"], sold if sold is not None else _last_sale(conn, r["product_id"], day)))
            continue
        if not is_sealed(r["name"], r["number"]):
            continue
        history = [(h["day"], h["price"]) for h in conn.execute(
            """SELECT day, MAX(market) AS price FROM prices
               WHERE product_id = ? AND market IS NOT NULL GROUP BY day ORDER BY day""",
            (r["product_id"],))]
        first = first_seen.get(r["product_id"], day)
        weeks = (today - date.fromisoformat(first)).days // 7
        start = history[0][0] if history else first
        first_week = [p for d, p in history if d <= (date.fromisoformat(start) + timedelta(days=6)).isoformat()]
        start_price = statistics.median(first_week) if first_week and first > data_start else None
        median, covered = median_before(history, today)
        discount = 1 - sold / median if sold is not None and median and covered >= min_history_days else None
        change = sold / start_price - 1 if sold is not None and start_price else None
        dip = (change is not None and change <= -settings.sealed_dip and weeks >= settings.sealed_min_weeks_for_dip)
        if dip:
            advice = f"Kaufsignal: {abs(change) * 100:.0f} % unter dem Startpreis, Release-Dip"
        elif weeks < 52:
            advice = "Noch im Druck: nicht auf Wertsteigerung setzen, nur zum Öffnen oder Spielen kaufen"
        else:
            advice = "Seit über einem Jahr gelistet: nur kaufen, wenn ausverkauft und kein Nachdruck angekündigt"
        sealed.append(SealedProduct(
            product_id=r["product_id"], name=r["name"], group_name=r["group_name"],
            market_usd=sold if sold is not None else r["ask"],
            first_price_usd=start_price, first_seen=first, weeks_listed=weeks, change_since_start=change,
            discount30=discount, is_new=first >= new_since and first > data_start, buy_signal=dip, advice=advice,
        ))

    collections = []
    for label, items in groups.items():
        prices = [price for _, price in items if price is not None]
        value = sum(prices)
        first = min(first_seen.get(pid, day) for pid, _ in items)
        msrp = _msrp_for(label, settings)
        collections.append(Collection(
            label=label, cards=len(prices), value_usd=value, msrp_usd=msrp,
            ratio=(value / msrp) if msrp and prices else None, first_seen=first,
            is_new=first >= new_since and first > data_start,
        ))
    collections.sort(key=lambda c: (-(c.ratio or 0), -c.value_usd))
    sealed.sort(key=lambda s: (not s.buy_signal, not s.is_new, -s.market_usd))

    ratios = [c.ratio for c in collections if c.ratio is not None and not c.is_new]
    summary = {
        "msrp_ratio_median": statistics.median(ratios) if ratios else None,
        "msrp_ratio_min": min(ratios) if ratios else None,
        "msrp_collections": len(ratios),
    }
    return collections, sealed, summary

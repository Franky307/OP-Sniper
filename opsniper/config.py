"""Load settings (config.toml) and the watchlist (watchlist.toml)."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from .model import ModelSettings

DEFAULT_TIER1_KEYWORDS = [
    "Manga",
    "Treasure Cup",
    "Championship",
    "Serial",
    "Winner",
    "Finalist",
    "Top 4",
    "Top 8",
    "Top 16",
    "Gold",
]


@dataclass
class Catalyst:
    name: str
    date: str  # ISO date, e.g. "2027-02-01"
    characters: list[str] = field(default_factory=list)


@dataclass
class WatchItem:
    name: str
    product_id: int | None = None
    number: str | None = None
    name_contains: str | None = None
    sub_type: str | None = None
    target_eur: float | None = None
    tier1: bool = False
    meta_rising: bool = False
    distribution_ended: bool = False
    reprint: bool = False
    note: str = ""
    source: str = ""  # "app": added in the phone app (wishlist.json)

    def matches(self, product: dict) -> bool:
        """True if a product row (dict with product_id, number, name) is this watch item."""
        if self.product_id is not None:
            return int(product["product_id"]) == int(self.product_id)
        if not (self.number or self.name_contains):
            return False
        if self.number and (product.get("number") or "").upper() != self.number.upper():
            return False
        if self.name_contains and self.name_contains.lower() not in (product.get("name") or "").lower():
            return False
        return True

    def matches_sub_type(self, sub_type: str) -> bool:
        return self.sub_type is None or self.sub_type.lower() == (sub_type or "").lower()


@dataclass
class Purchase:
    product_id: int | None
    date: str
    price_eur: float
    quantity: int = 1
    sub_type: str = "Normal"
    note: str = ""
    # set for purchases from the app's "Gekauft" button (purchases-app.json)
    id: str = ""
    key: str = ""
    name: str = ""


@dataclass
class Settings:
    # general
    min_track_usd: float = 5.0
    keep_days: int = 1500
    usd_to_eur_fallback: float = 0.86
    # scanner (automatic deal finder over all cards)
    scan_min_market_usd: float = 30.0
    scan_alert_threshold: int = 45
    max_alerts_per_run: int = 10
    # watchlist
    watch_alert_threshold: int = 40
    # signals
    min_history_days: int = 14
    discount_small: float = 0.15
    discount_big: float = 0.25
    listing_discount: float = 0.15
    spike_7d: float = 0.30
    realert_days: int = 7
    tier1_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_TIER1_KEYWORDS))
    reprint_numbers: list[str] = field(default_factory=list)
    catalysts: list[Catalyst] = field(default_factory=list)
    # set at run time from the tournament meta (meta.leader_report), not from config.toml
    meta_rising_numbers: list[str] = field(default_factory=list)
    model: ModelSettings = field(default_factory=ModelSettings)


_SECTION_KEYS = {
    "general": {
        "min_track_usd": "min_track_usd",
        "keep_days": "keep_days",
        "usd_to_eur_fallback": "usd_to_eur_fallback",
    },
    "scanner": {
        "min_market_usd": "scan_min_market_usd",
        "alert_threshold": "scan_alert_threshold",
        "max_alerts_per_run": "max_alerts_per_run",
    },
    "watchlist": {"alert_threshold": "watch_alert_threshold"},
    "signals": {
        "min_history_days": "min_history_days",
        "discount_small": "discount_small",
        "discount_big": "discount_big",
        "listing_discount": "listing_discount",
        "spike_7d": "spike_7d",
        "realert_days": "realert_days",
        "tier1_keywords": "tier1_keywords",
        "reprint_numbers": "reprint_numbers",
    },
}


def load_settings(path: str | Path) -> Settings:
    path = Path(path)
    settings = Settings()
    if not path.exists():
        return settings
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for section, mapping in _SECTION_KEYS.items():
        for key, attr in mapping.items():
            if key in data.get(section, {}):
                setattr(settings, attr, data[section][key])
    settings.catalysts = [
        Catalyst(name=c["name"], date=str(c["date"]), characters=list(c.get("characters", [])))
        for c in data.get("catalyst", [])
    ]
    model_keys = {f.name for f in fields(ModelSettings)}
    for key, value in data.get("model", {}).items():
        if key not in model_keys:
            raise ValueError(f"Unbekannte Einstellung [model] {key} in config.toml")
        setattr(settings.model, key, value)
    return settings


def load_purchases(path: str | Path) -> list[Purchase]:
    path = Path(path)
    if not path.exists():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    allowed = {f.name for f in fields(Purchase)}
    purchases = []
    for raw in data.get("buy", []):
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(f"Unbekannte Felder in purchases.toml: {sorted(unknown)}")
        raw = dict(raw)
        raw["date"] = str(raw["date"])
        purchases.append(Purchase(**raw))
    return purchases


def load_watchlist(path: str | Path) -> list[WatchItem]:
    path = Path(path)
    if not path.exists():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    items = []
    allowed = set(WatchItem.__dataclass_fields__)
    for raw in data.get("card", []):
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(f"Unbekannte Felder in watchlist.toml bei '{raw.get('name')}': {sorted(unknown)}")
        item = WatchItem(**raw)
        if item.target_eur is not None and item.target_eur <= 0:
            item.target_eur = None
        items.append(item)
    return items

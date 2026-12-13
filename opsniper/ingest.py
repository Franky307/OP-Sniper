"""Daily sync: TCGCSV -> SQLite."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from . import db
from .config import Settings, WatchItem
from .tcgcsv import ONE_PIECE_CATEGORY_ID


@dataclass
class SyncResult:
    skipped: bool
    groups: int = 0
    products_refreshed: int = 0
    prices_stored: int = 0
    requests: int = 0
    pruned: int = 0
    stamp: str = ""


def extended_value(product: dict, key: str) -> str | None:
    for entry in product.get("extendedData") or []:
        if entry.get("name") == key:
            return entry.get("value")
    return None


def product_row(product: dict) -> dict:
    return {
        "product_id": product["productId"],
        "group_id": product.get("groupId"),
        "name": product.get("name"),
        "clean_name": product.get("cleanName"),
        "number": extended_value(product, "Number"),
        "rarity": extended_value(product, "Rarity"),
        "url": product.get("url"),
        "image_url": product.get("imageUrl"),
        "released_on": ((product.get("presaleInfo") or {}).get("releasedOn") or "")[:10] or None,
        "presale": 1 if (product.get("presaleInfo") or {}).get("isPresale") else 0,
    }


def _reference_price(price: dict) -> float | None:
    for key in ("marketPrice", "midPrice", "lowPrice"):
        value = price.get(key)
        if value is not None:
            return float(value)
    return None


def sync(conn: sqlite3.Connection, client, settings: Settings, watchlist: list[WatchItem], today: str,
         force: bool = False, category_id: int = ONE_PIECE_CATEGORY_ID) -> SyncResult:
    stamp = client.last_updated()
    already_have_today = conn.execute("SELECT 1 FROM prices WHERE day = ? LIMIT 1", (today,)).fetchone()
    if not force and db.get_meta(conn, "tcgcsv_last_updated") == stamp and already_have_today:
        return SyncResult(skipped=True, stamp=stamp, requests=client.requests_made)

    result = SyncResult(skipped=False, stamp=stamp)
    watched_ids = {item.product_id for item in watchlist if item.product_id is not None}
    pattern_items = [item for item in watchlist if item.product_id is None]
    if pattern_items:
        # Products already known from earlier runs that match number/name watch items.
        for product in db.all_products(conn):
            if any(item.matches(dict(product)) for item in pattern_items):
                watched_ids.add(product["product_id"])

    for group in client.groups(category_id):
        group_id = group["groupId"]
        result.groups += 1
        # Products rarely change: only refetch when the group was modified or is new.
        needs_products = (
            db.group_modified_on(conn, group_id) != group.get("modifiedOn")
            or not db.group_has_products(conn, group_id)
        )
        db.upsert_group(conn, group)
        if needs_products:
            for product in client.products(group_id, category_id):
                row = product_row(product)
                db.upsert_product(conn, row)
                result.products_refreshed += 1
                # Watch items defined by number/name get tracked even when cheap.
                if any(item.matches(row) for item in pattern_items):
                    watched_ids.add(row["product_id"])
        for price in client.prices(group_id, category_id):
            reference = _reference_price(price)
            if price["productId"] in watched_ids or (reference is not None and reference >= settings.min_track_usd):
                db.insert_price(conn, today, price)
                result.prices_stored += 1

    result.pruned = db.prune_prices(conn, settings.keep_days, today)
    db.set_meta(conn, "tcgcsv_last_updated", stamp)
    db.set_meta(conn, "last_sync_day", today)
    conn.commit()
    result.requests = client.requests_made
    return result

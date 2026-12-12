"""Synthetic market for model tests: sudden dips tend to recover, sudden spikes tend to fade."""
from __future__ import annotations

import random
from datetime import date, timedelta

from opsniper import db


def build_market(conn, cards: int = 250, days: int = 420, start: date = date(2025, 1, 1), seed: int = 7) -> str:
    rng = random.Random(seed)
    db.upsert_group(conn, {"groupId": 1, "name": "One Piece Promotion Cards", "abbreviation": "OP-PR",
                           "publishedOn": "2022-09-30T00:00:00", "modifiedOn": "x"})
    db.upsert_group(conn, {"groupId": 2, "name": "Booster Set", "abbreviation": "OP-01",
                           "publishedOn": "2024-06-01T00:00:00", "modifiedOn": "x"})
    for pid in range(1, cards + 1):
        name = f"Card {pid}" + (" (Manga)" if pid % 5 == 0 else "")
        db.upsert_product(conn, {"product_id": pid, "group_id": 1 + pid % 2, "name": name, "clean_name": name,
                                 "number": f"X-{pid:03d}", "rarity": "SR", "url": None, "image_url": None})
        base = rng.uniform(40, 300)
        price = base
        for d in range(days):
            if rng.random() < 0.012:
                price *= rng.uniform(0.55, 0.75)   # sudden dip
            elif rng.random() < 0.006:
                price *= rng.uniform(1.35, 1.6)    # sudden spike
            price += (base - price) * 0.06         # pull back towards the fair price
            price *= 1 + rng.gauss(0, 0.012)
            day = (start + timedelta(days=d)).isoformat()
            db.insert_price(conn, day, {"productId": pid, "marketPrice": round(price, 2),
                                        "lowPrice": round(price * rng.uniform(0.85, 1.0), 2),
                                        "midPrice": round(price * 1.05, 2), "subTypeName": "Normal"})
    conn.commit()
    return (start + timedelta(days=days - 1)).isoformat()

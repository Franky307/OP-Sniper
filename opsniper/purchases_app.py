"""Purchases entered in the phone app with the "Gekauft" button (`purchases-app.json`, written by the app through
the GitHub API with Franky's token, like `wishlist.json`).

File: {"version": 1, "purchases": [{"id", "key", "product_id", "name", "date", "price_eur", "quantity", "note"}]}
- `key` is the app's row key (c<id>, d<name>, p<name>, r<name>), so also products without a TCGplayer id count.
- `price_eur` is the price per piece including shipping and fees.
A broken file means no app purchases: the daily run and the app build never stop because of it.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .config import Purchase


def _date(value) -> str | None:
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def load(path: str | Path) -> list[dict]:
    """Normalised app purchases: id, key, product_id, name, bought_on, price_eur, quantity, paid_eur, note."""
    p = Path(path)
    if not p.exists():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        print(f"{p} ist beschädigt: Käufe aus der App werden diesmal nicht berücksichtigt.")
        return []
    out = []
    for r in raw.get("purchases", []) if isinstance(raw, dict) else []:
        if not isinstance(r, dict):
            continue
        day = _date(r.get("date"))
        try:
            price = float(r.get("price_eur"))
            quantity = max(1, int(r.get("quantity") or 1))
        except (TypeError, ValueError):
            continue
        if not day or price < 0:
            continue
        pid = r.get("product_id")
        out.append({"id": str(r.get("id") or f"{day}-{r.get('key')}"), "key": r.get("key") or None,
                    "product_id": int(pid) if isinstance(pid, (int, float)) or str(pid or "").isdigit() else None,
                    "name": str(r.get("name") or ""), "bought_on": day, "price_eur": round(price, 2),
                    "quantity": quantity, "paid_eur": round(price * quantity, 2), "note": str(r.get("note") or ""),
                    "source": "app"})
    return out


def load_budget(path: str | Path) -> float | None:
    """Monthly budget set in the app (`budget_month_eur` in the file), None if not set there."""
    p = Path(path)
    try:
        value = json.loads(p.read_text(encoding="utf-8")).get("budget_month_eur") if p.exists() else None
        return float(value) if value is not None else None
    except (ValueError, OSError, AttributeError, TypeError):
        return None


def to_purchases(records: list[dict]) -> list[Purchase]:
    """App purchases as `Purchase` entries for the daily evaluation (value, change, sell signals)."""
    return [Purchase(product_id=r["product_id"], date=r["bought_on"], price_eur=r["price_eur"],
                     quantity=r["quantity"], note=r["note"], id=r["id"], key=r["key"] or "", name=r["name"])
            for r in records]

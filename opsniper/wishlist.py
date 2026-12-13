"""Cards Franky moved to his must-have or nice-to-have list in the phone app (`wishlist.json`).

The app writes the file through the GitHub API (with Franky's own token, stored only on his phone); the daily run
reads it. A card on the must-have list is watched like a `tier1` watchlist entry, one on the nice-to-have list like
a normal one, and the choice also moves prize and chase cards between the two lists.

Format (written by the app, read here):
    {"version": 1, "cards": {"<product id>": {"list": "must" | "nice", "name": "...", "number": "OP05-119",
                                               "added": "2026-12-13"}}}
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import WatchItem

LISTS = ("must", "nice")


def load(path: str | Path) -> dict[int, dict]:
    """Valid entries by product id; a missing or broken file means no choices (the daily run must not fail)."""
    path = Path(path)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"{path} ist kein gültiges JSON und wird ignoriert.")
        return {}
    out = {}
    for key, entry in ((data or {}).get("cards") or {}).items():
        try:
            product_id = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(entry, dict) and entry.get("list") in LISTS:
            out[product_id] = entry
    return out


def overrides(entries: dict[int, dict]) -> dict[int, str]:
    return {product_id: entry["list"] for product_id, entry in entries.items()}


def merge_watchlist(watchlist: list[WatchItem], entries: dict[int, dict]) -> list[WatchItem]:
    """Watchlist plus the app's cards. An existing watchlist entry for the same product keeps its settings but
    takes the list (must = tier1) from the app."""
    merged = list(watchlist)
    by_id = {int(w.product_id): w for w in watchlist if w.product_id is not None}
    for product_id, entry in entries.items():
        must = entry["list"] == "must"
        if product_id in by_id:
            by_id[product_id].tier1 = must
            continue
        merged.append(WatchItem(name=str(entry.get("name") or product_id), product_id=product_id, tier1=must,
                                source="app"))
    return merged

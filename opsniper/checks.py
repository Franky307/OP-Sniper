"""Checked English prices laid over the calculated ones when the app is built (`app-plan`).

Two sources:
- `cm-check.json`: Franky's "Englisch-Check" in the app. He opens the English offers on Cardmarket and enters the
  cheapest price, or pastes the offer list; the app reads language, missing parts and grading from the comments
  (`app/offertext.js`) and saves only prices, counts, grading company and grade. Written by the app through the GitHub API.
  File: {"version": 1, "checks": {"<row key>": {"on", "price_eur", "none", "condition", "offers", "rejected", "name",
  "product_id", "graded": [{"grader", "grade", "label", "price_eur", "offers", "on"}]}}}
- `app-offers.json`: checked eBay offers (`offers.py`).
A check counts for `CHECK_DAYS` days. A broken file means no checks: the app build never stops because of it.
The app does the same on the phone, so a new price counts at once (`englishOf`, `actionFor` in index.html).
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .market import SUSPICIOUS
from .offers import graded_target
from .offertext import RULES

CHECK_DAYS = 7
KEEP_ACTION = {"skip", "wait_spike", "wait_fall", "preorder", "upcoming", "sell"}  # the price alone does not change these


def _day(value) -> str | None:
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def _price(value) -> float | None:
    try:
        price = round(float(value), 2)
        return price if price > 0 else None
    except (TypeError, ValueError):
        return None


def load(path: str | Path) -> dict[str, dict]:
    """Row key → check, without anything that is not understood."""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8")).get("checks")
    except (ValueError, OSError, AttributeError):
        print(f"{p} ist beschädigt: geprüfte englische Preise werden diesmal nicht berücksichtigt.")
        return {}
    out = {}
    for key, c in raw.items() if isinstance(raw, dict) else []:
        if not isinstance(c, dict) or not _day(c.get("on")):
            continue
        graded = []
        for g in c.get("graded") or []:
            if isinstance(g, dict) and g.get("grader") and _price(g.get("price_eur")):
                graded.append({"grader": str(g["grader"]), "grade": str(g.get("grade") or ""), "label": str(g.get("label") or ""),
                               "price_eur": _price(g["price_eur"]), "offers": g.get("offers"),
                               "on": _day(g.get("on")) or _day(c["on"])})
        out[str(key)] = {"on": _day(c["on"]), "price_eur": _price(c.get("price_eur")), "none": bool(c.get("none")),
                         "product_id": c.get("product_id"), "name": c.get("name"), "offers": c.get("offers"),
                         "rejected": c.get("rejected"), "graded": graded}
    return out


def action_for(action: str, price: float | None, target: float | None, reference: float | None = None) -> str:
    """Recommendation for a checked price: same steps as `market.recommend`."""
    if action in KEEP_ACTION or not target:
        return action
    if price is None:
        return "watch"  # no English offer at the moment
    if reference and price < reference * SUSPICIOUS:
        return "check"
    if price <= target:
        return "buy"
    return "offer" if price <= target * 1.1 else "watch"


class English:
    """Checked English prices by row key and TCGplayer product id."""

    def __init__(self, checks: dict | None = None, offers: dict | None = None, today: str | None = None):
        self.checks, self.today = checks or {}, today or date.today().isoformat()
        self.raw = (offers or {}).get("raw") or {}
        self.graded = (offers or {}).get("graded") or []

    def _fresh(self, day: str | None, days: int = CHECK_DAYS) -> bool:
        # the phone writes its local day, which can be one ahead of UTC
        return bool(day) and -1 <= (date.fromisoformat(self.today) - date.fromisoformat(day)).days <= days

    def price(self, key: str, product_id=None) -> dict | None:
        """The checked price of a row: {"price", "none", "source", "by": "check" or "ebay"}."""
        out, c = None, self.checks.get(key)
        if c and self._fresh(c["on"]) and (c["price_eur"] or c["none"]):
            out = {"price": c["price_eur"], "none": c["none"] and not c["price_eur"], "by": "check",
                   "source": f"Cardmarket, Englisch geprüft am {date.fromisoformat(c['on']).strftime('%d.%m.')}"}
        r = self.raw.get(str(product_id)) if product_id else None
        if r and r.get("price_eur") and self._fresh(_day(r.get("checked_at")), 2):
            if out is None or out["none"] or r["price_eur"] < out["price"]:
                out = {"price": r["price_eur"], "none": False, "by": "ebay", "source": "eBay mit Versand, Englisch geprüft"}
        return out

    def apply(self, item: dict) -> dict:
        """Put the checked price into a priority entry (cards and promo products)."""
        found = self.price(item["key"], item.get("product_id"))
        if not found or (found["by"] == "ebay" and item.get("price") and found["price"] >= item["price"]):
            return item  # eBay is dearer than what we know: nothing changes
        item["price"], item["english"] = found["price"], found["source"]
        item["action"] = action_for(item["action"], found["price"], item.get("target"), item.get("reference"))
        if item.get("reference") and found["price"]:  # how far it fell in Europe, not in the USA
            item["dip"] = max(0.0, 1 - found["price"] / item["reference"])
        return item

    def graded_offers(self) -> list[dict]:
        """All graded offers, cheapest per product, company and grade: eBay and the ones entered in the app."""
        best: dict[tuple, dict] = {}
        rows = [{**g, "source": "ebay"} for g in self.graded if self._fresh(_day(g.get("checked_at")), 2)]
        for key, c in self.checks.items():
            rows += [{**g, "product_id": c["product_id"], "key": key, "source": "check"} for g in c["graded"]
                     if self._fresh(g["on"]) and c.get("product_id")]
        for g in rows:
            k = (g["product_id"], g["grader"], g["grade"], g["label"])
            if k not in best or g["price_eur"] < best[k]["price_eur"]:
                best[k] = g
        order = RULES["grader_order"]
        return sorted(best.values(), key=lambda g: (order.index(g["grader"]) if g["grader"] in order else len(order), g["grader"],
                                                    -float(g["grade"] or 0), g["price_eur"]))


def graded_key(product_id, g: dict) -> str:
    """Row key of a graded card in the app."""
    return f"g{product_id}:{g['grader']} {g['grade']} {g['label']}".strip()


def graded_items(cards: list[dict], english: English) -> list[dict]:
    """Priority entries for graded offers of the cards in the lists (`priority._card_items`)."""
    by_id = {c["product_id"]: c for c in cards if c.get("product_id")}
    out = []
    for g in english.graded_offers():
        card = by_id.get(g["product_id"])
        if not card:
            continue
        name = " ".join(x for x in (g["grader"], g["grade"].replace(".", ","), g["label"]) if x)
        target = graded_target(g["grade"] or "0", card.get("reference"), g.get("median_eur"))
        action = "skip" if card["action"] == "skip" else action_for("watch", g["price_eur"], target)
        out.append({**card, "key": graded_key(g["product_id"], g), "kind": "graded", "title": f"{card['title']} · {name}",
                    "name": f"{card['name']} {name}", "price": g["price_eur"], "target": target, "action": action, "timing": {},
                    "dip": None, "change30": None, "product_id": None, "card_id": g["product_id"], "grade": name})
    return out

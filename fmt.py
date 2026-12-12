"""Formatting helpers for German output."""
from __future__ import annotations

import re
import urllib.parse


def eur(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def usd(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:,.2f} $".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "–"
    text = f"{value * 100:+.0f} %" if signed else f"{value * 100:.0f} %"
    return text.replace("-", "−")


def cardmarket_search_url(name: str, number: str | None = None) -> str:
    """Cardmarket search link for a card (Cardmarket has no open API, so we link to the search)."""
    base_name = re.sub(r"\s*[\(\[].*?[\)\]]", "", name or "").strip()  # drop "(Manga)", "[Participant]", ...
    if number:
        base_name = re.sub(rf"\s*-\s*{re.escape(number)}\b", "", base_name, flags=re.IGNORECASE).strip()
    query = base_name or name or ""
    if number and number.lower() not in query.lower():
        query = f"{query} {number}".strip()
    return "https://www.cardmarket.com/de/OnePiece/Products/Search?searchString=" + urllib.parse.quote(query)

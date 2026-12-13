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
    """Cardmarket search link (Cardmarket has no open API).

    With a card code ("OP01-120") the search uses only the code: Cardmarket names every single
    "<Name> (<Code>)", so the result is just the versions of that one card instead of every card
    with the same character. Without a code the name is cleaned of TCGplayer extras.
    """
    if number:
        query = number.strip()
    else:
        query = re.sub(r"\s*[\(\[].*?[\)\]]", "", name or "").strip() or (name or "")
    return "https://www.cardmarket.com/de/OnePiece/Products/Search?searchString=" + urllib.parse.quote(query)


def cardmarket_exact_url(name: str) -> str:
    """Search for an exact Cardmarket product name (sealed and promo products)."""
    return "https://www.cardmarket.com/de/OnePiece/Products/Search?searchString=" + urllib.parse.quote(name or "")

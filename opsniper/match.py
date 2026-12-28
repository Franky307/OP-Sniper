"""Link TCGplayer products to Cardmarket products.

Cards: Cardmarket names every single "<Name> (<Code>)", and all versions of a card (normal, alternate art,
promo, prize card) share that name. We pick the version whose Cardmarket price is closest to the TCGplayer
price of the variant we track and say how sure the pick is.

Sealed and promo products: names differ slightly between the two sites ("Vol.3" vs "Vol. 3-"), so they are
compared as sets of normalised words.
"""
from __future__ import annotations

import math
import re

from .fmt import cardmarket_search_url

STOP_WORDS = {"one", "piece", "card", "game", "the", "of", "and", "english", "version", "en", "tcg", "set"}


def _ref(version: dict) -> float | None:
    for key in ("trend", "avg30", "low"):
        value = version.get(key)
        if value:
            return value
    return None


def choose_version(versions: list[dict], price_eur: float | None) -> tuple[dict | None, str]:
    """Return (version, confidence) with confidence "sicher", "wahrscheinlich" or "unklar"."""
    if not versions:
        return None, "unklar"
    if len(versions) == 1:
        return versions[0], "sicher"
    if not price_eur or price_eur <= 0:
        return None, "unklar"
    scored = sorted(((abs(math.log(_ref(v) / price_eur)), v) for v in versions if _ref(v)), key=lambda x: x[0])
    if not scored:
        return None, "unklar"
    best_distance, best = scored[0]
    second_distance = scored[1][0] if len(scored) > 1 else math.inf
    if best_distance <= math.log(1.6) and second_distance - best_distance >= math.log(1.5):
        return best, "sicher"
    if best_distance <= math.log(2.5):
        return best, "wahrscheinlich"
    return None, "unklar"


def cardmarket_card(number: str | None, price_eur: float | None, by_number: dict[str, list[dict]]) -> dict | None:
    """Exact Cardmarket name, number of versions and the prices of the most likely version.

    Cardmarket keeps all languages of a single card (English, Japanese, Chinese, French ...) in one product, and the
    public price file has no language. Its low and trend are therefore often far below the English price (in
    December 2026 the cheapest offer was under 60 % of the English price for a third of the cards). So these prices
    are only kept for information (`*_all_languages`); `low_eur`, `trend_eur`, `avg30_eur` and `avg7_eur` stay empty
    and every calculation uses TCGplayer, which lists English cards only. `floor_eur` is the one thing the mixed price
    does tell: the cheapest English offer can never be below the cheapest offer of all languages (`english_now`)."""
    if not number:
        return None
    versions = by_number.get(number.upper()) or []
    if not versions:
        return None
    version, confidence = choose_version(versions, price_eur)
    return {
        "name": versions[0]["name"],
        "code": number.upper(),
        "versions": len(versions),
        "confidence": confidence,
        "low_eur": None,
        "trend_eur": None,
        "avg30_eur": None,
        "avg7_eur": None,
        "id_product": version.get("id_product") if version else None,
        "floor_eur": version.get("low") if version and confidence == "sicher" else None,
        "low_all_languages": version.get("low") if version else None,
        "trend_all_languages": version.get("trend") if version else None,
        "url": cardmarket_search_url("", number.upper()),
    }


FLOOR_SOURCE = "Cardmarket, mindestens"


def english_now(market_eur: float | None, cm: dict | None) -> tuple[float | None, str]:
    """What the English card costs in Europe right now, as (price, source).

    TCGplayer lists English cards only, but in the US. On Cardmarket the cheapest offer counts all languages, so no
    English card is cheaper than that. If this lower bound is above the US price, the US price does not exist in
    Europe (December 2026: 9 of 24 "buy" signals were like that), and the lower bound is the better price."""
    floor = (cm or {}).get("floor_eur")
    if floor and (market_eur is None or floor > market_eur):
        return floor, FLOOR_SOURCE
    return market_eur, "TCGplayer"


def tokens(name: str) -> set[str]:
    text = (name or "").lower()
    text = re.sub(r"vol\.?\s*(\d+)", r"vol\1", text)
    text = re.sub(r"[^a-z0-9äöüß]+", " ", text)
    return {t for t in text.split() if t not in STOP_WORDS}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def best_match(name: str, candidates: list[tuple[object, str]], threshold: float = 0.6) -> tuple[object, float] | None:
    """Best (key, score) among (key, name) candidates, or None below the threshold."""
    best = None
    for key, candidate in candidates:
        score = similarity(name, candidate)
        if score >= threshold and (best is None or score > best[1]):
            best = (key, score)
    return best

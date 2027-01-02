"""Kauf-Score: the buying rules from the strategy doc, expressed as points.

Points (defaults, tune them with the backtest):
  +40  watchlist card at or below its target price
  +30  price at least 25 % below its 30-day median   (+20 from 15 %)
  +15  scarce version (tournament prize, manga, serial, ...)
  +10  cheapest listing at least 15 % below market price
  +10  watchlist flag: deck/leader on the rise
  +10  watchlist flag: promo distribution has ended
   +5  media catalyst (film, series) for this character in 30-90 days
  +15  learning model: probability of +10 % in 30 days at or above high_prob (-15 at or below low_prob)
  -30  price up 30 % or more within 7 days (spike: never buy blind into it)
  reprint announced -> buy stop, score 0
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from .config import Settings, WatchItem
from .fmt import eur, pct


@dataclass
class CardSnapshot:
    product_id: int
    sub_type: str
    name: str
    number: str | None
    group_name: str | None
    rarity: str | None
    url: str | None
    market_usd: float | None  # what buyers paid (TCGplayer market price), never an asking price
    low_usd: float | None
    history: list[tuple[str, float]] = field(default_factory=list)  # (ISO day, price), oldest first
    group_published_on: str | None = None
    sold_on: str | None = None  # set when `market_usd` is an older sale because nothing was sold lately
    ask_usd: float | None = None  # cheapest offer when there is no market price today


@dataclass
class Evaluation:
    card: CardSnapshot
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stop: bool = False
    tier1: bool = False
    target_hit: bool = False
    median30_usd: float | None = None
    discount: float | None = None
    change7: float | None = None
    model_prob: float | None = None
    watch: WatchItem | None = None


def price_on_or_before(history: list[tuple[str, float]], day: date) -> float | None:
    cutoff = day.isoformat()
    for entry_day, price in reversed(history):
        if entry_day <= cutoff:
            return price
    return None


def median_before(history: list[tuple[str, float]], today: date, days: int = 30) -> tuple[float | None, int]:
    """Median price over the `days` days before today (today excluded) and how many days it covers."""
    start = (today - timedelta(days=days)).isoformat()
    end = today.isoformat()
    window = [price for entry_day, price in history if start <= entry_day < end and price is not None]
    if not window:
        return None, 0
    return statistics.median(window), len(window)


def is_tier1(card: CardSnapshot, settings: Settings, watch: WatchItem | None) -> bool:
    if watch is not None and watch.tier1:
        return True
    name = (card.name or "").lower()
    return any(keyword.lower() in name for keyword in settings.tier1_keywords)


_pct = pct
_eur = eur


def evaluate(card: CardSnapshot, settings: Settings, today: date, usd_to_eur: float,
             watch: WatchItem | None = None, model_prob: float | None = None) -> Evaluation:
    ev = Evaluation(card=card, watch=watch, model_prob=model_prob)
    score = 0
    reprint_numbers = {number.upper() for number in settings.reprint_numbers}
    if (watch is not None and watch.reprint) or (card.number and card.number.upper() in reprint_numbers):
        ev.stop = True
        ev.warnings.append("Reprint angekündigt: Kaufstopp")
    price = card.market_usd
    if price is None or price <= 0 or card.sold_on:  # no signal from an old sale or an asking price
        ev.warnings.append("Kein aktueller Marktpreis")
        return ev

    ev.tier1 = is_tier1(card, settings, watch)
    if ev.tier1:
        score += 15
        ev.reasons.append("Knappe Version (Stufe 1)")

    if watch is not None and watch.target_eur:
        price_eur = price * usd_to_eur
        if price_eur <= watch.target_eur:
            score += 40
            ev.target_hit = True
            ev.reasons.append(f"Zielpreis erreicht: {_eur(price_eur)} ≤ {_eur(watch.target_eur)}")

    median, days_covered = median_before(card.history, today)
    if median and days_covered >= settings.min_history_days:
        ev.median30_usd = median
        ev.discount = 1 - price / median
        if ev.discount >= settings.discount_big:
            score += 30
            ev.reasons.append(f"{_pct(ev.discount)} unter dem 30-Tage-Median")
        elif ev.discount >= settings.discount_small:
            score += 20
            ev.reasons.append(f"{_pct(ev.discount)} unter dem 30-Tage-Median")

    if card.low_usd and card.low_usd <= price * (1 - settings.listing_discount):
        listing_gap = 1 - card.low_usd / price
        score += 10
        ev.reasons.append(f"Günstigstes Angebot {_pct(listing_gap)} unter Marktpreis (Zustand prüfen)")

    rising_leaders = {number.upper() for number in settings.meta_rising_numbers}
    if watch is not None and watch.meta_rising:
        score += 10
        ev.reasons.append("Deck oder Leader im Aufwind")
    elif card.number and card.number.upper() in rising_leaders:
        score += 10
        ev.reasons.append("Leader im Aufwind: gewinnt gerade deutlich öfter bei Turnieren")
    if watch is not None and watch.distribution_ended:
        score += 10
        ev.reasons.append("Ausgabephase der Promo beendet")

    name = (card.name or "").lower()
    for catalyst in settings.catalysts:
        days_until = (date.fromisoformat(catalyst.date) - today).days
        relevant = not catalyst.characters or any(ch.lower() in name for ch in catalyst.characters)
        if 30 <= days_until <= 90 and relevant:
            score += 5
            ev.reasons.append(f"{catalyst.name} in {days_until} Tagen")
            break

    if model_prob is not None:
        m = settings.model
        chance = f"{_pct(model_prob)} Chance auf +{_pct(m.label_up)} in {m.horizon_days} Tagen"
        if model_prob >= m.high_prob:
            score += 15
            ev.reasons.append(f"KI-Modell: {chance}")
        elif model_prob <= m.low_prob:
            score -= 15
            ev.warnings.append(f"KI-Modell skeptisch: nur {chance}")

    week_ago = price_on_or_before(card.history, today - timedelta(days=7))
    if week_ago:
        ev.change7 = price / week_ago - 1
        if ev.change7 >= settings.spike_7d:
            score -= 30
            ev.warnings.append(f"Preissprung +{_pct(ev.change7)} in 7 Tagen: Ursache prüfen, nicht blind kaufen")

    ev.score = 0 if ev.stop else max(0, min(100, score))
    return ev

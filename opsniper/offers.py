"""Offer check: English, complete offers and graded cards on eBay, for the cards and premium products in the lists.

Cardmarket gives programs neither the language flag nor the comments of an offer (no API access for new users, no
scraping, see CLAUDE.md). There Franky checks by hand with the "Englisch-Check" in the app (`checks.py`). eBay has an
official API, so here the app can read title, description and item specifics itself:

  raw     cheapest offer per card or premium product whose own text says "English" and names no missing part, damage,
          proxy ...; total price including shipping to Germany, only from the EU
  graded  cheapest English offer per card, grading company and grade ("PSA 10", "BGS 10 Black Label")

Every offer has to belong to the right version of the card (`assign`): many versions share one card code and cost
between 5 and 5,000 EUR. A title that does not say which version it is does not count.
Runs a few times a day (`offers.yml`) on the app data of the daily run, well below 5,000 calls a day, and writes
`app-offers.json` for the app and `offers-state.json` (item id, verdict, price; no seller data). The result never
goes into the learning model.
"""
from __future__ import annotations

import html
import json
import re
import statistics
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from .cardmarket import _name_words
from .displays import parse
from .ebay import EbayError, EbayLimit
from .fmt import eur
from .offertext import Grade, classify, fold, item_verdict


@dataclass
class OfferSettings:
    enabled: bool = True
    min_share: float = 0.35  # offers below 35 % of the market price are another language, a proxy or a mistake
    max_share: float = 1.30
    details_per_card: int = 4  # so many of the cheapest offers are read in full until one passes
    max_calls: int = 1200
    nice_every_hours: int = 20  # must-haves are checked in every run, nice-to-haves once a day
    keep_hours: int = 30
    graded_min_eur: float = 30.0
    graded_levels: int = 6  # so many grades per card are read in full
    max_messages: int = 5


def load_settings(path: str | Path) -> OfferSettings:
    p = Path(path)
    raw = tomllib.loads(p.read_text(encoding="utf-8")).get("offers", {}) if p.exists() else {}
    allowed = {f.name for f in fields(OfferSettings)}
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"Unbekannte Einstellung [offers] in {p}: {sorted(unknown)}")
    return OfferSettings(**raw)


# ---------- which version of the card is it? ----------

# Words that name a version. The hard ones have to be the same in the title and in the product name.
HARD = {
    "manga": r"\b(?:manga|comic)\b", "super": r"\bsuper (?:alt\w*|parallel)\b", "wanted": r"\bwanted\b", "sp": r"\bsp\b",
    "gold": r"\bgold\w*\b", "silver": r"\bsil(?:ver|ber)\w*\b", "signature": r"\bsignature\b",
    "serial": r"\bserial\w*\b|\bnumbered\b|\bnummeriert\w*\b", "reprint": r"\breprint\b",
    "anniversary": r"\banniversary\b|\banniv\b|\bjubilaeum\w*\b", "treasure": r"\btreasure ?cup\b",
    "regional": r"\bregional\w*\b", "winner": r"\bwinners?\b|\bsieger\w*\b|\bchampions?\b", "finalist": r"\bfinalists?\b",
    "participant": r"\bparticipa\w*\b|\bteilnehmer\w*\b", "trophy": r"\btrophy\b", "celebration": r"\bcelebration\b",
    "eventpack": r"\bevent pack\b", "tournament": r"\btournament pack\b", "topplayer": r"\btop player\b",
    "gift": r"\bgift collection\b", "binder": r"\bbinder\b", "textured": r"\btextured\b", "magazine": r"\bmagazine?\b",
    "judge": r"\bjudge\b", "deck": r"\bultra deck\b|\bstarter deck\b|\bluffy deck\b", "loader": r"\bsound loader\b",
    "promotion": r"\bpromotion pack\b",
}
# May be missing in the title, but must not stand there if the card is no such version.
SOFT = {"championship": r"\bchampionships?\b|\bcs ?(?:20)?\d\d\b|\bworlds?\b", "release": r"\brelease event\b|\bpre-?release\b",
        "premium": r"\bpremium card collection\b|\bbest selection\b", "store": r"\bstore (?:tournament|championship|treasure)\b"}
ALT = re.compile(r"\balt(?:ernat\w*)?[ -]?arts?\b|\balt\b|\baa\b|\bparallel\w*\b|\bfull ?art\b", re.ASCII)
_HARD = {k: re.compile(v, re.ASCII) for k, v in HARD.items()}
_SOFT = {k: re.compile(v, re.ASCII) for k, v in SOFT.items()}
TOP = re.compile(r"\btop ?(4|8|16|32|64|128)\b", re.ASCII)
RED = re.compile(r"\bred\b", re.ASCII)
CODE = re.compile(r"\b(OP|EB|PRB|PEB|ST|P)[- ]?(\d{1,2})?[- ]?(\d{3})\b", re.ASCII | re.IGNORECASE)
# Words that do not tell two versions apart (the rest is covered by the tags above).
WEAK = {"one", "piece", "card", "cards", "game", "the", "of", "a", "in", "and", "tcg", "set", "promo", "promotion", "booster",
        "extra", "version", "english", "japanese", "monkey", "d", "pack", "alternate", "alt", "art", "parallel", "manga", "super",
        "sp", "gold", "wanted", "poster", "rare"}


@dataclass(frozen=True)
class Version:
    hard: frozenset
    soft: frozenset
    alt: bool
    words: frozenset  # further words that tell versions apart
    numbers: tuple  # volumes, years, "2nd anniversary"
    own_name: frozenset = frozenset()  # tags from the card's name itself: "Silvers Rayleigh", "Golden Rifle"


def _words(text: str) -> set[str]:
    return {w for w in _name_words(fold(CODE.sub(" ", text))) - WEAK if not re.fullmatch(r"\d{3}", w)}


def _version(text: str, words: set[str]) -> Version:
    low = fold(text).lower()
    hard = {k for k, p in _HARD.items() if p.search(low)} | {f"top{n}" for n in TOP.findall(low)}
    if "super" in hard and RED.search(low):
        hard.add("red")
    if "manga" in hard:  # sellers also call manga rares "Super Alternate Art", and wanted posters "SP"
        hard.discard("super")
    if "wanted" in hard:
        hard.discard("sp")
    names = _name_words(fold(text))
    numbers = (frozenset(w for w in names if re.fullmatch(r"vol\d+", w)), frozenset(w for w in names if re.fullmatch(r"20[2-3]\d", w)),
               frozenset(re.findall(r"\b(\d)(?:st|nd|rd|th) anniv", low)))
    return Version(frozenset(hard), frozenset(k for k, p in _SOFT.items() if p.search(low)), bool(ALT.search(low)),
                   frozenset(words), numbers)


@lru_cache(maxsize=20000)
def version_of_product(name: str) -> Version:
    """Version of a TCGplayer card name: everything in brackets, "Luffy (Winner Pack 2026 Vol. 2) [Finalist]"."""
    inside = " ".join(a or b for a, b in re.findall(r"\(([^()]*)\)|\[([^\[\]]*)\]", name))
    own_name = _version(re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", name), set()).hard
    return replace(_version(inside, _words(inside)), own_name=own_name)


def card_codes(text: str) -> set[str]:
    """Card codes in a title, written the same way: "OP05 119", "op05-119" → "OP05-119"."""
    out = set()
    for prefix, group, number in CODE.findall(text):
        prefix = prefix.upper()
        if prefix == "P":
            if not group:
                out.add(f"P-{number}")
        elif group:
            out.add(f"{prefix}{int(group):02d}-{number}")
    return out


def fits(title: Version, own: Version) -> bool:
    if title.hard - (own.own_name - own.hard) != own.hard or title.soft - own.soft:
        return False
    if not own.hard:
        if title.alt != own.alt:  # "Manga", "SP" ... say enough without "Alt Art"
            return False
        if own.words and not own.alt and not own.words & title.words:  # a special version the title does not name
            return False
    return all(not a or not b or a & b for a, b in zip(title.numbers, own.numbers))


def assign(title: str, code: str, cards: list[dict]) -> int | None:
    """Product id of the version a title describes, None if it is not clear. `cards`: all versions with this code
    ({"id", "name", "set", "price"})."""
    if card_codes(title) != {code}:
        return None
    seen = _version(title, _words(title))
    options = [(len(own.words & seen.words) + (fold(c.get("set") or "-").lower() in seen.words), c) for c in cards
               for own in [version_of_product(c["name"])] if fits(seen, own)]
    if not options:
        return None
    best = max(points for points, _ in options)
    top = [c for points, c in options if points == best]
    if len(top) == 1:
        return top[0]["id"]
    prices = [c.get("price") for c in top]
    if all(prices) and max(prices) <= 1.25 * min(prices):  # two names for versions worth the same
        return min(top, key=lambda c: c["price"])["id"]
    return None


def versions_by_code(index: dict | None) -> dict[str, list[dict]]:
    """All cards of the search index (`app-cards.json`) by card code."""
    names = (index or {}).get("fields") or []
    out: dict[str, list[dict]] = defaultdict(list)
    for row in (index or {}).get("cards") or []:
        card = dict(zip(names, row))
        if card.get("code"):
            out[card["code"]].append({"id": card["id"], "name": card["name"], "set": card.get("set"),
                                      "price": card.get("ref_eur") or card.get("now_eur")})
    return out


# ---------- the check ----------

@dataclass
class Target:
    product_id: int
    name: str
    tier: str
    kind: str  # "card" or "sealed"
    ref_eur: float
    code: str | None = None
    target_eur: float | None = None
    action: str | None = None


def targets(daily: dict) -> list[Target]:
    """Cards of both lists and the must-have premium products, must-haves and expensive ones first."""
    out = {}
    plans = daily.get("plans") or {}
    for tier in ("must", "nice"):
        for p in plans.get(tier) or []:
            ref = p.get("reference_eur") or p.get("tcg_market_eur")
            if p.get("product_id") and p.get("code") and ref:
                out[p["product_id"]] = Target(p["product_id"], p.get("tcg_name") or p.get("title") or "", p.get("tier") or tier,
                                              "card", ref, p["code"], p.get("target_eur"), (p.get("analysis") or {}).get("action"))
    for x in daily.get("promos") or []:
        ref = x.get("trend_eur") or x.get("tcg_market_eur")
        if x.get("tier") == "must" and x.get("tcg_product_id") and ref and not x.get("upcoming"):
            out.setdefault(x["tcg_product_id"], Target(x["tcg_product_id"], x["name"], "must", "sealed", ref, None,
                                                       x.get("target_eur"), (x.get("analysis") or {}).get("action")))
    return sorted(out.values(), key=lambda t: (t.tier != "must", -t.ref_eur))


def _iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _age_hours(stamp: str | None, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat(stamp)).total_seconds() / 3600 if stamp else 1e9
    except ValueError:
        return 1e9


@dataclass
class Checker:
    client: object
    settings: OfferSettings
    state: dict
    now: datetime
    errors: list[str] = field(default_factory=list)

    def look(self, item_id: str, kind: str, name: str) -> dict | None:
        """Verdict on one offer from its full text; read once per offer."""
        items = self.state.setdefault("items", {})
        if item_id in items:
            items[item_id]["day"] = self.now.date().isoformat()
            return items[item_id]
        if self.client.calls >= self.settings.max_calls:
            return None
        try:
            v = item_verdict(self.client.item(item_id), kind, name)
        except EbayLimit:
            raise
        except EbayError as error:  # sold or removed in the meantime
            self.errors.append(str(error))
            return None
        why = v.problems or ([] if v.language == "en" else ["Sprache nicht angegeben"])
        items[item_id] = {"day": self.now.date().isoformat(), "ok": not why, "why": why, "raw": v.raw, "hints": v.hints,
                          "grade": [v.graded.grader, v.graded.grade, v.graded.label] if v.graded else None}
        return items[item_id]

    def raw(self, t: Target, versions: list[dict]) -> dict:
        """Cheapest checked offer for an ungraded card or a sealed product."""
        low, high = t.ref_eur * self.settings.min_share, t.ref_eur * self.settings.max_share
        if t.kind == "card":
            found = self.client.search_cards(f"one piece {t.code}", False, low, high)
        else:
            found = self.client.search(f"one piece {re.sub(r'[^A-Za-z0-9 ]+', ' ', t.name)}", "FIXED_PRICE", high, "price",
                                       min_price_eur=low)
        offers = []
        for item in found:
            listing = parse(item)
            if not listing or listing.shipping_eur is None or listing.total_eur < low:
                continue
            v = classify(listing.title, t.kind, "ebay", t.name)
            if not v.usable or not v.raw:
                continue
            if t.kind == "card" and assign(listing.title, t.code, versions) != t.product_id:
                continue
            if t.kind == "sealed" and not _same_product(listing.title, t.name):
                continue
            offers.append(listing)
        offers.sort(key=lambda x: x.total_eur)
        out = {"kind": t.kind, "checked_at": _iso(self.now), "offers": len(offers), "price_eur": None, "sorted_out": []}
        for listing in offers[:self.settings.details_per_card]:
            verdict = self.look(listing.item_id, t.kind, t.name)
            if verdict is None:
                continue
            if verdict["ok"] and verdict["raw"]:
                out.update(price_eur=round(listing.total_eur, 2), url=listing.url, title=listing.title, item=listing.item_id,
                           hints=verdict["hints"])
                break
            out["sorted_out"].append({"price_eur": round(listing.total_eur, 2), "why": verdict["why"] or ["gegradet"]})
        return out

    def graded(self, code: str, wanted: dict[int, Target], versions: list[dict]) -> list[dict]:
        """Graded offers of one card code: per version, company and grade the cheapest English one."""
        groups: dict[tuple, list] = defaultdict(list)
        for item in self.client.search_cards(f"one piece {code}", True, limit=200):
            listing = parse(item)
            if not listing or listing.shipping_eur is None:
                continue
            v = classify(listing.title, "card", "ebay")
            if not v.usable or not v.graded:
                continue
            pid = assign(listing.title, code, versions)
            if pid in wanted:
                groups[(pid, v.graded)].append(listing)
        out = []
        order = sorted(groups, key=lambda k: (-float(k[1].grade), k[1].grader))
        for pid, grade in order[:self.settings.graded_levels * max(1, len(wanted))]:
            listed = sorted(groups[(pid, grade)], key=lambda x: x.total_eur)
            for listing in listed[:2]:
                verdict = self.look(listing.item_id, "card", wanted[pid].name)
                if not verdict or not verdict["ok"] or verdict["grade"] != [grade.grader, grade.grade, grade.label]:
                    continue
                totals = [x.total_eur for x in listed]
                out.append({"product_id": pid, "grader": grade.grader, "grade": grade.grade, "label": grade.label,
                            "price_eur": round(listing.total_eur, 2), "url": listing.url, "title": listing.title,
                            "item": listing.item_id, "offers": len(listed), "checked_at": _iso(self.now),
                            "median_eur": round(statistics.median(totals), 2) if len(totals) >= 4 else None})
                break
        return out


def _same_product(title: str, name: str) -> bool:
    """All words of the product name are in the title ("Best Selection Vol.3" is not "Vol.4")."""
    drop = WEAK - {"set"} | {"box", "tin"}
    own = _name_words(fold(name)) - drop
    return bool(own) and own <= _name_words(fold(title))


GRADE10_PREMIUM = 0.10  # a 10 may cost so much more than the ungraded card
MEDIAN_DISCOUNT = 0.15


def graded_target(grade: str, ref_eur: float | None, median_eur: float | None) -> float | None:
    """Buy price for a graded card: a 10 for hardly more than the ungraded card, a 9 or 9.5 for less than it, or
    clearly below the other offers for the same grade. Same rule in the app (`gradedTarget`)."""
    bounds = []
    if ref_eur and float(grade) >= 9:
        bounds.append(ref_eur * (1 + GRADE10_PREMIUM if float(grade) == 10 else 0.9))
    if median_eur:
        bounds.append(median_eur * (1 - MEDIAN_DISCOUNT))
    return round(max(bounds), 2) if bounds else None


def run(client, daily: dict, index: dict | None, state: dict, settings: OfferSettings | None = None,
        now: datetime | None = None) -> dict:
    """One round. Changes `state`, returns the data for the app."""
    settings, now = settings or OfferSettings(), now or datetime.now(timezone.utc)
    versions, todo = versions_by_code(index), targets(daily)
    known = {t.product_id: t for t in todo}
    raw, graded, checked = (state.setdefault(k, {}) for k in ("raw", "graded", "checked"))
    checker = Checker(client, settings, state, now)
    due = [t for t in todo if t.tier == "must" or _age_hours((raw.get(str(t.product_id)) or {}).get("checked_at"), now)
           >= settings.nice_every_hours]
    codes: dict[str, dict[int, Target]] = {}
    for t in todo:
        if t.code and t.ref_eur >= settings.graded_min_eur:
            codes.setdefault(t.code, {})[t.product_id] = t
    limit = False
    try:
        for t in due:
            if client.calls >= settings.max_calls:
                break
            try:
                raw[str(t.product_id)] = checker.raw(t, versions.get(t.code or "", []))
            except EbayLimit:
                raise
            except EbayError as error:
                checker.errors.append(str(error))
        for code, wanted in codes.items():
            must = any(t.tier == "must" for t in wanted.values())
            if client.calls >= settings.max_calls:
                break
            if not must and _age_hours(checked.get(code), now) < settings.nice_every_hours:
                continue
            try:
                graded[code] = checker.graded(code, wanted, versions.get(code, []))
                checked[code] = _iso(now)
            except EbayLimit:
                raise
            except EbayError as error:
                checker.errors.append(str(error))
    except EbayLimit as error:
        limit = True
        checker.errors.append(str(error))
    # forget what is old or no longer in the lists
    for pid in [p for p, r in raw.items() if int(p) not in known or _age_hours(r.get("checked_at"), now) > settings.keep_hours]:
        del raw[pid]
    for code in [c for c in graded if c not in codes or _age_hours(checked.get(c), now) > settings.keep_hours]:
        graded.pop(code, None)
        checked.pop(code, None)
    oldest = (now - timedelta(days=21)).date().isoformat()
    state["items"] = {i: v for i, v in state.get("items", {}).items() if v["day"] >= oldest}
    return {"kind": "offers", "generated_at": _iso(now), "raw": {p: _public(r) for p, r in raw.items()},
            "graded": [_public(g) for rows in graded.values() for g in rows if g["product_id"] in known],
            "stats": {"calls": client.calls, "checked": len(due), "found": sum(1 for r in raw.values() if r.get("price_eur")),
                      "limit": limit, "errors": checker.errors[:5]}}


def _public(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "item"}


def messages(payload: dict, daily: dict, state: dict, settings: OfferSettings | None = None) -> list[str]:
    """Push/Telegram texts for checked offers at or below the buy price of a must-have; every offer once."""
    esc, settings = html.escape, settings or OfferSettings()
    known, told, out = {t.product_id: t for t in targets(daily)}, state.setdefault("told", {}), []
    today = str(payload.get("generated_at") or "")[:10]
    for pid, r in state.get("raw", {}).items():
        t = known.get(int(pid))
        if not t or t.tier != "must" or not r.get("price_eur") or not t.target_eur or r["price_eur"] > t.target_eur:
            continue
        if t.action in ("skip", "wait_spike", "wait_fall") or r.get("item") in told:
            continue
        out.append((t.target_eur - r["price_eur"], r["item"], f"<b>Geprüftes Angebot auf Englisch</b>\n{esc(t.name)}\n"
                    f"{eur(r['price_eur'])} mit Versand, Kaufpreis {eur(t.target_eur)}\n<a href=\"{esc(r['url'])}\">Zum Angebot</a>"))
    for rows in state.get("graded", {}).values():
        for g in rows:
            t = known.get(g["product_id"])
            limit = graded_target(g["grade"], t.ref_eur, g.get("median_eur")) if t else None
            if not t or t.tier != "must" or not limit or g["price_eur"] > limit or g.get("item") in told or t.action == "skip":
                continue
            grade = Grade(g["grader"], g["grade"], g["label"])
            out.append((limit - g["price_eur"], g["item"], f"<b>Gegradet zum guten Preis: {esc(grade.name)}</b>\n{esc(t.name)}\n"
                        f"{eur(g['price_eur'])} mit Versand, ungegradet {eur(t.ref_eur)}\n<a href=\"{esc(g['url'])}\">Zum Angebot</a>"))
    out.sort(key=lambda x: -x[0])
    for _, item, _text in out[:settings.max_messages]:
        told[item] = today
    oldest = (datetime.fromisoformat(today) - timedelta(days=30)).date().isoformat() if today else ""
    state["told"] = {k: v for k, v in told.items() if v >= oldest}
    return [text for *_, text in out[:settings.max_messages]]


def load_state(path: str | Path) -> dict:
    p = Path(path)
    try:
        state = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        state = {}
    return state if isinstance(state, dict) else {}


def save_state(path: str | Path, state: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"version": 1, **state}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

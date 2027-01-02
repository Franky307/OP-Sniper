"""Priority and buying time for everything in the app: "Jetzt kaufen" and "Unter Beobachtung" (Phase 18).

Runs when the app is built (`app-plan`), after every daily run, display run and calendar change, on the app data:
cards and promo products (`daily.json`), live display prices (`displays.json`), releases (`releases.json`) and
purchases. Every entry gets a decision with the same key the app uses for its rows (c<id>, d<name>, p<name>,
r<name>, s<id>).

Priority 0-100 = base of the category (Franky's order) + adjustments, each listed in `reasons`:
  tournament cards in their buy phase 80, premium products 68 (+8 anniversary), your own must-haves 64,
  fell strongly (chase, older tournament and special promo cards) 56, graded cards 50, displays 44, everything else 30;
  + deal (price under the buy price) up to ±6, how far under the usual price up to +10 (fell strongly),
  stars ±, potential ±5, value of the card up to +5, urgency (buy window closes in 3/7/14 days) +6/+4/+2,
  open pre-order of a premium product +4.
State:
  now    buy price reached or a real pre-order open, and the buy window opens within `now_days`; at most `now_max`
         entries and, with a monthly budget, only what still fits in it (the rest goes to "watch" with a note)
  watch  everything else that matters soon: all must-haves and nice-to-haves whose window opens within
         `watch_nice_days` or that are close to the buy price; sorted by buying date, must before nice, priority
  list   only in the must-have and nice-to-have lists
  hidden stop (reprint), events, already bought
Checked English prices (`checks.English`: "Englisch-Check" in the app, checked eBay offers) replace the calculated ones.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, timedelta

from . import checks
from .market import CHECK_SEALED

CATEGORY_BASE = {"sell": 100, "prize": 80, "premium": 68, "mine": 64, "dip": 56, "graded": 50, "display": 44, "other": 30}
CATEGORY_LABEL = {"sell": "Verkaufen prüfen", "prize": "Turnierkarte in der Kaufphase",
                  "premium": "Premium und Jubiläum", "mine": "Deine Must-have-Auswahl", "dip": "Stark gefallen",
                  "graded": "Gegradete Karte", "display": "Display", "other": "Weitere Gelegenheit"}
PREMIUM_RE = re.compile(r"anniversary|jubil|premium card collection|premium collection|premium bandai|special goods|"
                        r"gift collection|best selection|treasure|precious set|special set|card collection",
                        re.IGNORECASE)
ANNIVERSARY_RE = re.compile(r"anniversary|jubil", re.IGNORECASE)
BOOSTER_RE = re.compile(r"booster|display|box", re.IGNORECASE)
TOP_PLACEMENTS = {"Champion", "1st Place", "2nd Place", "3rd Place", "Trophy", "Regional-Sieger", "Finals-Sieger",
                  "Store-Sieger", "Serial", "Finalist", "Top 4", "Top 8", "Top 16", "Top 32", "Top 64"}
BUYING = ("buy", "preorder", "sell")
NEWS_DAYS = 14


@dataclass
class PrioritySettings:
    dip_min: float = 0.20
    now_max: int = 10
    now_days: int = 7
    budget_month_eur: float = 0.0
    watch_nice_days: int = 30
    watch_nice_max: int = 25
    watch_max: int = 200

    @classmethod
    def from_plan(cls, plan_settings) -> "PrioritySettings":
        return cls(**{k: getattr(plan_settings, k) for k in ("dip_min", "now_max", "now_days", "budget_month_eur",
                                                              "watch_nice_days") if hasattr(plan_settings, k)})


def _plus(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _de(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m.")


def _iso(value) -> str | None:
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _compact(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def _value_bonus(price: float | None) -> float:
    return min(10.0, max(0.0, 4 * math.log10(price))) if price and price > 0 else 0.0


# ---------- collecting the entries from the app data ----------

def _card_items(daily: dict) -> list[dict]:
    out = []
    plans = daily.get("plans") or {}
    for tier in ("must", "nice"):
        for pl in plans.get(tier, []):
            a = pl.get("analysis") or {}
            status_action = {"buy": "buy", "skip": "skip", "wait": "wait_spike"}.get(pl.get("status"), "watch")
            out.append({
                "key": f"c{pl['product_id']}" if pl.get("product_id") else f"c{pl.get('title')}",
                "kind": pl.get("kind"), "tier": pl.get("tier") or tier, "title": pl.get("title"),
                "name": f"{pl.get('tcg_name') or ''} {pl.get('title') or ''}", "price": pl.get("price_now_eur"),
                "target": pl.get("target_eur"), "action": a.get("action") or status_action,
                "reference": pl.get("reference_eur"),
                "timing": pl.get("timing") or {}, "stars": pl.get("stars") or 0, "potential": a.get("potential"),
                "dip": pl.get("below_market"), "change30": a.get("change30"), "current": pl.get("current"),
                "placement": pl.get("placement"), "phase": pl.get("phase"), "product_id": pl.get("product_id"),
                "release": pl.get("set_release"), "image": pl.get("image"),
            })
    return out


def _promo_items(daily: dict) -> list[dict]:
    out = []
    for x in daily.get("promos") or []:
        a = x.get("analysis") or {}
        out.append({
            "key": f"p{x['name']}", "kind": x.get("kind") or "promo", "tier": x.get("tier") or "nice",
            "title": x["name"], "name": x["name"], "price": x.get("low_eur"), "target": x.get("target_eur"),
            "reference": x.get("trend_eur"),
            "action": a.get("action") or ("preorder" if x.get("status") == "preorder" else "watch"),
            "timing": x.get("timing") or {}, "potential": a.get("potential"), "change30": a.get("change30"),
            "release": _iso(x.get("released")), "product_id": x.get("tcg_product_id"), "image": x.get("image"),
        })
    return out


def releases_for(code: str | None, set_name: str | None, title: str, releases: list[dict]) -> list[dict]:
    """All release entries of a display's set (calendar, TCGplayer box and packs, Cardmarket), best first: matched by
    code, then with shops to order from. Same rule as the app (`releasesFor`)."""
    key = _compact(code)
    found = []
    for r in releases:
        if r.get("kind") == "Event":
            continue
        name = _compact(r.get("name"))
        by_code = bool(key and key in name)
        by_set = bool(set_name and _compact(set_name) in name and re.search(r"BOX|DISPLAY|BOOSTER|PACK", name))
        if by_code or by_set or (not key and name == _compact(title)):
            found.append((-(2 * by_code + bool(r.get("shops"))), len(found), r))
    return [r for *_, r in sorted(found, key=lambda x: x[:2])]


def release_for(code: str | None, set_name: str | None, title: str, releases: list[dict]) -> dict | None:
    """The best release entry of a display (see `releases_for`)."""
    found = releases_for(code, set_name, title, releases)
    return found[0] if found else None


def _real_preorder(r: dict | None, today: str) -> bool:
    """A pre-order you can place in Europe now: a shop from the calendar or the official pre-order start reached."""
    if not r:
        return False
    start = _iso(r.get("preorder_start"))
    return bool(r.get("shops")) or bool(start and start <= today)


def nice_display_prices(p: dict, boxes: dict) -> dict:
    """Cardmarket prices of a Nice-to-have display: the newest from the display run (`boxes` in displays.json),
    else the ones from the daily run. Buy price = trend minus the discount, compared with shipping included."""
    b = boxes.get(p.get("cm_name"))
    low = b.get("low_eur") if b else p.get("cm_low_eur")
    trend = b.get("trend_eur") if b else p.get("cm_trend_eur")
    target = round(trend * (1 - (p.get("discount") or 0.15)), 2) if trend else p.get("target_eur")
    return {"cm_low_eur": low, "cm_trend_eur": trend, "cm_name": p.get("cm_name"), "target_eur": target}


def _display_items(daily: dict, displays: dict, releases: list[dict], today: str, used: set,
                   english: checks.English | None = None) -> list[dict]:
    over = {o["name"]: o for o in (displays or {}).get("displays", [])}
    plans = daily.get("display_plans") or [{"name": n, "timing": None} for n in over]
    ship = (displays or {}).get("cm_shipping_eur") or 8
    boxes = {b["name"]: b for b in (displays or {}).get("boxes", []) if b.get("name")}
    out = []
    for p in plans:
        o, a = over.get(p["name"], {}), p.get("analysis") or {}
        tier = p.get("tier") or "must"
        if tier == "nice":
            o = nice_display_prices(p, boxes)
        matches = releases_for(p.get("code"), p.get("set_name"), p["name"], releases)
        rel = matches[0] if matches else None
        used.update(r["name"] for r in matches)
        target = o.get("target_eur") or p.get("max_price_eur")
        limit = o.get("limit_eur")
        checked = english.price(f"d{p['name']}") if english else None
        cm_low = checked["price"] if checked else o.get("cm_low_eur")  # comments checked: complete and English
        cm_total = cm_low + ship if cm_low else None
        ebay = o.get("ebay_cheapest_eur")
        shop = rel.get("lowest_eur") if rel and rel.get("status") == "preorder" else None
        offers = [x for x in (cm_total, ebay, shop) if x]
        best = min(offers) if offers else None
        release = _iso(p.get("release"))
        if rel and rel.get("status") == "preorder" and _real_preorder(rel, today):
            action = "preorder"
        elif ebay and limit and ebay <= limit:
            action = "buy"
        elif cm_total and target and cm_total <= target:
            trend = o.get("cm_trend_eur")  # far too cheap and nobody read the comments yet: empty? opened? Japanese?
            action = "check" if not checked and trend and cm_low < trend * CHECK_SEALED else "buy"
        elif release and release > today:
            action = "upcoming"
        elif best and target and best <= target * 1.1:
            action = "offer"
        elif a.get("trend") == "fällt":
            action = "wait_fall"
        else:
            action = "watch"
        out.append({"key": f"d{p['name']}", "kind": "display", "tier": tier, "title": p["name"], "name": p["name"],
                    "price": best, "target": target, "action": action, "timing": p.get("timing") or {},
                    "potential": a.get("potential"), "change30": a.get("change30"), "release": release,
                    "preorder_start": _iso((rel or {}).get("preorder_start")), "product_id": p.get("product_id"),
                    "image": p.get("image") or (rel or {}).get("image")})
    return out


def release_tier(r: dict) -> str:
    name = (r.get("name") or "").lower()
    if re.search(r"display|premium|anniversary", r.get("kind") or "", re.IGNORECASE) or \
            re.search(r"booster box|anniversary|premium|booster pack -|extra booster|premium booster", name):
        return "must"
    return "nice"


def _release_items(releases: list[dict], today: str, used: set) -> list[dict]:
    out = []
    for r in releases:
        if r.get("kind") == "Event" or r["name"] in used or r.get("status") not in ("preorder", "soon", "announced",
                                                                                    "listed"):
            continue
        if r.get("status") == "preorder":
            action = "preorder" if _real_preorder(r, today) else "watch"
        else:
            action = "watch" if r.get("status") == "listed" else "upcoming"
        out.append({"key": f"r{r['name']}", "kind": "release", "release_kind": r.get("kind"), "tier": release_tier(r),
                    "title": r["name"], "name": r["name"], "price": r.get("lowest_eur"), "target": None,
                    "action": action, "timing": r.get("timing") or {}, "release": _iso(r.get("release")),
                    "preorder_start": _iso(r.get("preorder_start")), "presale_only": r.get("status") == "preorder"
                    and action == "watch", "image": r.get("image")})
    return out


def _sell_items(daily: dict) -> list[dict]:
    out = []
    for p in daily.get("purchases") or []:
        if p.get("sell_signal"):
            out.append({"key": f"s{p.get('product_id') or p.get('name')}", "kind": "sell", "tier": "must",
                        "title": p.get("name"), "name": p.get("name"), "price": p.get("value_eur"), "target": None,
                        "action": "sell", "timing": {"why": p.get("sell_advice")}, "product_id": p.get("product_id")})
    return out


def collect(daily: dict, displays: dict | None, releases: list[dict], today: str,
            english: checks.English | None = None) -> list[dict]:
    used: set = set()
    english = english or checks.English(today=today)
    cards, promos = _card_items(daily), _promo_items(daily)
    items = _sell_items(daily) + [english.apply(it) for it in cards]
    items += _display_items(daily, displays or {}, releases, today, used, english)
    items += [english.apply(it) for it in promos] + _release_items(releases, today, used)
    items += checks.graded_items(cards, english)
    seen, out = set(), []
    for it in items:
        if it["key"] not in seen:
            seen.add(it["key"])
            out.append(it)
    return out


# ---------- deciding ----------

def _strength(it: dict) -> float:
    """How strongly the value fell: under the usual price, or the drop of the last 30 days."""
    return max(it.get("dip") or 0.0, -(it.get("change30") or 0.0), 0.0)


def category(it: dict, settings: PrioritySettings) -> str:
    kind, tier, name = it["kind"], it.get("tier"), it.get("name") or ""
    strong = _strength(it) >= settings.dip_min
    if kind in ("sell", "graded"):
        return kind
    if kind == "prize":
        if tier == "must":
            return "prize"
        return "dip" if strong and it.get("placement") in TOP_PLACEMENTS else "other"
    if kind == "premium":
        return "premium"
    if kind == "promo":
        return "premium" if tier == "must" and PREMIUM_RE.search(name) else "other"
    if kind == "release":
        if tier == "must" and (PREMIUM_RE.search(name) or (it.get("release_kind") in ("Premium", "Promo-Set"))):
            return "premium"
        return "display" if tier == "must" and BOOSTER_RE.search(name) else "other"
    if kind == "display":
        return "display" if tier == "must" else "other"  # Nice-to-have displays: every other English box
    if kind in ("chase", "art"):
        return "dip" if strong else "other"
    if kind == "special":
        return "dip" if strong or tier == "must" else "other"
    if kind in ("own", "watch"):
        return "mine" if tier == "must" else "other"
    return "other"


def window(it: dict, today: str) -> tuple[str | None, str | None, str]:
    """(buy from, buy until, short text) for the entry."""
    action, timing = it["action"], it.get("timing") or {}
    when, day = timing.get("when") or "", _iso(timing.get("date"))
    until = day if when.startswith("Jetzt bis") and day and day >= today else None
    if action == "sell":
        return today, None, "Verkauf prüfen"
    if action == "buy":
        return today, until, "Jetzt kaufen" + (f", bis {_de(until)}" if until else "")
    if action == "preorder":
        return today, it.get("release") if it.get("release") and it["release"] > today else None, "Jetzt vorbestellen"
    if action == "offer":
        return today, until, "Preisvorschlag machen"
    if action == "check":
        return today, None, "Angebot genau prüfen"
    if action == "wait_fall":
        return _plus(today, 7), None, f"Fällt noch: am {_de(_plus(today, 7))} wieder prüfen"
    if action == "wait_spike":
        return _plus(today, 14), None, "Nach dem Preissprung abwarten"
    if it["kind"] == "release":
        start = it.get("preorder_start")
        if it.get("presale_only"):
            return today, None, "Vorverkauf läuft in den USA: EU-Händler zum UVP suchen"
        if start and start > today:
            return start, None, f"Vorbestellen ab {_de(start)}"
        if it.get("release"):
            return it["release"], None, f"Erscheint {_de(it['release'])}"
        return None, None, "Termin offen"
    if it["kind"] == "display" and action == "upcoming" and it.get("release"):
        start = it.get("preorder_start")
        if start and start > today:
            return start, None, f"Vorbestellen ab {_de(start)}"
        after = _plus(it["release"], 21)
        return after, None, f"Ab {_de(after)} (3 Wochen nach Release)"
    if when.startswith("Ab ") and day:
        return day, None, when
    if when.startswith("Jetzt bis") and day:
        rest = "Preis noch über Ziel" if it.get("target") else "Angebote vergleichen"
        return today, until, f"Kauffenster bis {_de(day)}, {rest}"
    return None, None, "Kaufen, sobald unter dem Kaufpreis" if it.get("target") else "Noch kein Kaufpreis: Angebote vergleichen"


def score(it: dict, cat: str, today: str, buy_until: str | None) -> tuple[int, list[str]]:
    base = CATEGORY_BASE[cat]
    points, reasons = float(base), [f"{CATEGORY_LABEL[cat]}: Grundwert {base}"]
    name = it.get("name") or ""

    def add(value: float, text: str) -> None:
        nonlocal points
        if abs(value) >= 0.5:
            points += value
            reasons.append(f"{text} ({value:+.0f})")

    if cat == "premium" and ANNIVERSARY_RE.search(name):
        add(8, "Anniversary-Produkt")
    price, target = it.get("price"), it.get("target")
    if price and target and cat != "sell":
        deal = max(-0.3, min(0.3, (target - price) / target))
        add(deal * 20, f"{abs(deal) * 100:.0f} % {'unter' if deal >= 0 else 'über'} dem Kaufpreis")
    if cat == "dip":
        strength = min(_strength(it), 0.5)
        add(strength * 20, f"{strength * 100:.0f} % unter dem üblichen Preis")
    if cat in ("dip", "graded") and it.get("tier") == "nice":
        add(-4, "Nice-to-have")
    if it.get("stars"):
        add((it["stars"] - 2) * 1.5, f"{it['stars']} von 5 Sternen")
    if it.get("potential") is not None:
        add((it["potential"] - 50) / 10, f"Potenzial {it['potential']}")
    if cat not in ("sell",):
        add(_value_bonus(price) / 2, "Wert der Karte" if it["kind"] not in ("display", "premium", "promo", "release")
            else "Wert des Produkts")
    if buy_until and cat != "sell":
        left = _days(today, buy_until)
        bonus = 6 if left <= 3 else 4 if left <= 7 else 2 if left <= 14 else 0
        add(bonus, f"Kauffenster endet am {_de(buy_until)}")
    if it["action"] == "preorder" and cat == "premium":
        add(4, "Vorbestellung offen: Premium-Produkte sind oft schnell weg")
    return int(max(1, min(99, round(points)))), reasons


def _owned(it: dict, owned_keys: set, owned_ids: set) -> bool:
    return it["key"] in owned_keys or (it.get("product_id") is not None and it["product_id"] in owned_ids
                                      and it["kind"] not in ("sell", "release", "display"))


def month_spent(purchases: list[dict], today: str) -> float:
    month = today[:7]
    return round(sum(p.get("paid_eur") or 0 for p in purchases if str(p.get("bought_on") or "")[:7] == month), 2)


def decide(items: list[dict], today: str, settings: PrioritySettings, purchases: list[dict] | None = None) -> dict:
    purchases = purchases or []
    owned_keys = {p["key"] for p in purchases if p.get("key")}
    owned_ids = {p["product_id"] for p in purchases if p.get("product_id")}
    decisions, now, watch = {}, [], []
    horizon, nice_horizon = _plus(today, settings.now_days), _plus(today, settings.watch_nice_days)
    for it in items:
        cat = category(it, settings)
        buy_from, buy_until, when = window(it, today)
        prio, reasons = score(it, cat, today, buy_until)
        if _owned(it, owned_keys, owned_ids):
            state = "owned"
        elif it["action"] == "skip":
            state = "hidden"
        elif it["action"] in BUYING and (buy_from is None or buy_from <= horizon):
            state = "now"
        elif it["kind"] == "graded":
            state = "list"  # its own place in the app, nothing to wait for
        elif it.get("tier") == "must" or it["action"] in ("offer", "check") or \
                (buy_from is not None and today < buy_from <= nice_horizon):
            state = "watch"
        else:
            state = "list"
        d = {"key": it["key"], "title": it.get("title"), "kind": it["kind"], "tier": it.get("tier"),
             "category": cat, "category_label": CATEGORY_LABEL[cat], "state": state, "action": it["action"], "priority": prio,
             "when": when, "buy_from": buy_from, "buy_until": buy_until, "price": it.get("price"),
             "target": it.get("target"), "reasons": reasons, "note": None, "image": it.get("image"),
             **({"english": it["english"]} if it.get("english") else {})}
        decisions[it["key"]] = d
        if state == "now":
            now.append(d)
        elif state == "watch":
            watch.append(d)

    # "Jetzt kaufen": best first, at most now_max, and with a monthly budget only what still fits
    spent = month_spent(purchases, today)
    budget = settings.budget_month_eur or 0.0
    left = round(budget - spent, 2) if budget else None
    planned, chosen = 0.0, []
    for d in sorted(now, key=lambda x: (-x["priority"], -(x["price"] or 0))):
        buying = [x for x in chosen if x["kind"] != "sell"]
        if d["kind"] != "sell" and len(buying) >= settings.now_max:
            d.update(state="watch", note=f"Weitere Kaufchance: „Jetzt kaufen“ zeigt die besten {settings.now_max}.")
            watch.append(d)
        elif d["kind"] != "sell" and left is not None and d["price"] and planned + d["price"] > left:
            d.update(state="watch", note=f"Passt nicht mehr ins Monatsbudget (noch {max(0.0, left - planned):.0f} € frei).")
            watch.append(d)
        else:
            chosen.append(d)
            if d["kind"] != "sell":
                planned += d["price"] or 0.0
    # nice-to-haves: only the most important ones, the rest stays in the nice-to-have list
    nice = sorted([d for d in watch if d["tier"] != "must" and not d["note"]], key=lambda x: -x["priority"])
    for d in nice[settings.watch_nice_max:]:
        d["state"] = "list"
    watch = [d for d in watch if d["state"] == "watch"]
    tier_rank = {"must": 0, "nice": 1}
    watch.sort(key=lambda x: (x["buy_from"] or "9999-12-31", tier_rank.get(x["tier"], 2), -x["priority"]))
    watch = watch[: settings.watch_max]
    for i, d in enumerate(chosen):
        d["rank"] = i + 1
    return {
        "today": today, "now": [d["key"] for d in chosen], "watch": [d["key"] for d in watch],
        "decisions": decisions,
        "budget": {"month": today[:7], "budget_eur": budget or None, "spent_eur": spent, "left_eur": left,
                   "planned_eur": round(planned, 2)},
        "settings": {"now_max": settings.now_max, "now_days": settings.now_days,
                     "watch_nice_days": settings.watch_nice_days, "dip_min": settings.dip_min},
    }


def build(daily: dict, displays: dict | None, releases_payload: dict | None, app_purchases: list[dict],
          today: str, settings: PrioritySettings, english: checks.English | None = None) -> dict:
    """The plan for the app: decisions for all entries plus the two lists."""
    releases = (releases_payload or {}).get("releases") or []
    items = collect(daily or {}, displays, releases, today, english)
    known = {p.get("id") for p in (daily or {}).get("purchases") or [] if p.get("id")}
    purchases = list((daily or {}).get("purchases") or []) + [p for p in app_purchases if p.get("id") not in known]
    return decide(items, today, settings, purchases)


def news(plan: dict, seen: dict, today: str) -> tuple[list[dict], dict]:
    """What is new to buy and the updated memory {key: last day it was one}: your own must-haves at their buy price first,
    even if ten others rank higher, then "Jetzt kaufen" from the top. New means: not there for NEWS_DAYS. Sales and
    pre-orders have their own messages."""
    seen = {key: day for key, day in seen.items() if _days(day, today) <= NEWS_DAYS}
    mine = [key for key, d in plan["decisions"].items() if d["category"] == "mine" and d["action"] == "buy"
            and d["state"] in ("now", "watch")]
    entries = [plan["decisions"][key] for key in dict.fromkeys(mine + plan["now"])]
    fresh = [d for d in entries if d["key"] not in seen and d["action"] not in ("sell", "preorder")]
    return fresh, {**seen, **{d["key"]: today for d in entries}}

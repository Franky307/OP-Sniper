"""Market analysis: how every card and product behaves, how much potential it has, when to buy and for how much.

Runs in every daily run and keeps a record, so the app gets better with every day of data:

- `metrics`: price history (TCGplayer market price, last 90 days) per product: trend over 7/30/90 days, support
  (20 % quantile of 90 days), high/low, volatility of daily moves, weekly prices for the chart.
- `market_index`: the same per market segment (prize cards, chase cards, sealed, all) as a yardstick. A card that
  rises while its segment falls has real demand (relative strength).
- `potential`: 0-100 from scarcity (placement, art, sealed age), popular character, trend, relative strength,
  stability, US premium over Cardmarket (Europe often follows) and reprint risk.
- `recommend`: action ("Jetzt kaufen", "Fast am Ziel", "Abwarten", "Beobachten", "Nicht kaufen") with a buy price.
  The levels come from Cardmarket when known; the shape of the history (support relative to the median) from
  TCGplayer, which has the longer history.
- `record` / `evaluate`: every recommendation is stored with its price; after 30 days the app shows how prices moved
  per action and per potential level, so the rules can be checked and tuned with real results.
- `curve_after`: typical price path after the first listing of prize cards and after the release of a set,
  measured from our own data (the base for "when to buy").
"""
from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

SEGMENTS = {"prize": "Turnierkarten", "art": "Chase-Karten", "sealed": "Displays und Sealed", "all": "Gesamtmarkt"}
ACTIONS = {"buy": "Jetzt kaufen", "offer": "Fast am Ziel", "wait_fall": "Abwarten: fällt noch",
           "wait_spike": "Abwarten: Preissprung", "watch": "Beobachten", "skip": "Nicht kaufen",
           "check": "Prüfen: auffällig billig"}
STATUS_OF = {"buy": "buy", "offer": "watch", "wait_fall": "watch", "wait_spike": "wait", "watch": "watch",
             "skip": "skip", "check": "watch"}
KIND_NAMES = {"prize": "Turnierkarten", "chase": "Chase-Karten", "art": "Artworks", "special": "Besondere Promos",
              "watch": "Watchlist", "own": "Deine Auswahl", "premium": "Premium-Produkte", "promo": "Promo- und Sealed-Produkte"}
SUSPICIOUS = 0.4  # an offer below 40 % of the market price is usually another language, damaged or incomplete
# Sealed products: the cheapest Cardmarket offer is usually 11 % below the trend (median of 103 products, December 2026).
# Below 75 % something is often missing, opened or in another language: read the comments first ("Englisch-Check").
CHECK_SEALED = 0.75
MIN_INDEX_USD = 3.0


@dataclass
class Metrics:
    product_id: int
    days: int = 0
    first_day: str | None = None
    price: float | None = None  # latest TCGplayer market price (USD)
    median30: float | None = None
    change7: float | None = None
    change30: float | None = None
    change90: float | None = None
    low90: float | None = None
    high90: float | None = None
    support: float | None = None  # 20 % quantile of the last 90 days
    volatility: float | None = None  # standard deviation of daily changes, last 30 days
    weekly: list = field(default_factory=list)  # 13 weekly prices, oldest first (USD, None = no price yet)


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS market_index (
            day TEXT NOT NULL, segment TEXT NOT NULL, n INTEGER, change7 REAL, change30 REAL, change90 REAL,
            PRIMARY KEY (day, segment));
        CREATE TABLE IF NOT EXISTS recommendations (
            day TEXT NOT NULL, product_id INTEGER NOT NULL, tier TEXT, kind TEXT, action TEXT, potential INTEGER,
            price_eur REAL, buy_eur REAL, price_usd REAL, PRIMARY KEY (day, product_id));
        CREATE TABLE IF NOT EXISTS cm_history (
            day TEXT NOT NULL, product_id INTEGER NOT NULL, low REAL, trend REAL, avg7 REAL, avg30 REAL,
            PRIMARY KEY (day, product_id));
    """)


def _minus(day: str, days: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


def _quantile(values: list[float], q: float) -> float:
    values = sorted(values)
    pos = (len(values) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def series(conn: sqlite3.Connection, day: str, product_ids: list[int] | None = None,
           days: int = 91) -> dict[int, list[tuple[str, float]]]:
    """Daily market price (highest version) per product for the last `days` days, oldest first."""
    start = _minus(day, days)
    out: dict[int, list[tuple[str, float]]] = {}
    base = ("SELECT product_id, day, MAX(market) AS market FROM prices WHERE day > ? AND day <= ? "
            "AND market IS NOT NULL")
    if product_ids is None:
        chunks = [None]
    else:
        ids = sorted(set(product_ids))
        chunks = [ids[i:i + 500] for i in range(0, len(ids), 500)]
    for part in chunks:
        if part is None:
            rows = conn.execute(base + " GROUP BY product_id, day ORDER BY day", (start, day))
        elif not part:
            continue
        else:
            marks = ",".join("?" * len(part))
            rows = conn.execute(base + f" AND product_id IN ({marks}) GROUP BY product_id, day ORDER BY day",
                                [start, day, *part])
        for r in rows:
            out.setdefault(r[0], []).append((r[1], r[2]))
    return out


def _at(points: list[tuple[str, float]], day: str, tolerance: int = 6) -> float | None:
    """Price on `day` or the last one before it (at most `tolerance` days earlier)."""
    found = None
    for d, price in points:
        if d > day:
            break
        found = (d, price)
    if found is None or found[0] < _minus(day, tolerance):
        return None
    return found[1]


def metrics_from(product_id: int, points: list[tuple[str, float]], day: str) -> Metrics:
    m = Metrics(product_id=product_id)
    if not points:
        return m
    m.days, m.first_day, m.price = len(points), points[0][0], points[-1][1]
    if points[-1][0] < _minus(day, 6):
        m.price = None  # no current price
    values = [p for _, p in points]
    last30 = [p for d, p in points if d > _minus(day, 30)]
    m.median30 = statistics.median(last30) if last30 else None
    m.low90, m.high90 = min(values), max(values)
    m.support = _quantile(values, 0.2) if len(values) >= 5 else None
    if m.price:
        for days, attr in ((7, "change7"), (30, "change30"), (90, "change90")):
            then = _at(points, _minus(day, days), tolerance=6 if days < 90 else 10)
            if then:
                setattr(m, attr, m.price / then - 1)
    moves = [b / a - 1 for (da, a), (db, b) in zip(points, points[1:]) if a and db > _minus(day, 30)]
    m.volatility = statistics.pstdev(moves) if len(moves) >= 5 else None
    m.weekly = [_at(points, _minus(day, 7 * w)) for w in range(12, -1, -1)]
    return m


def metrics(conn: sqlite3.Connection, day: str, product_ids: list[int]) -> dict[int, Metrics]:
    data = series(conn, day, product_ids)
    return {pid: metrics_from(pid, data.get(pid, []), day) for pid in set(product_ids)}


def trend_label(m: Metrics | None, spike: float = 0.30) -> str:
    if m is None or m.price is None:
        return "keine Daten"
    if m.change7 is not None and m.change7 >= spike:
        return "Preissprung"
    if m.change30 is None:
        return "zu wenig Daten"
    if m.change30 <= -0.10 and (m.change7 or 0) >= 0.05:
        return "erholt sich"
    if m.change30 >= 0.10:
        return "steigt"
    if m.change30 <= -0.10:
        return "fällt"
    return "stabil"


# --- market index ---------------------------------------------------------------------------------------------

def segment_of(name: str, number: str | None, prize_detect, chase_markers: list[str]) -> str | None:
    lowered = (name or "").lower()
    if prize_detect(name):
        return "prize"
    if number is None:
        return "sealed" if any(w in lowered for w in ("booster box", "display", "set", "collection", "pack")) else None
    if any(m in lowered for m in chase_markers):
        return "art"
    return None


def market_index(conn: sqlite3.Connection, day: str, prize_detect, chase_markers: list[str],
                 data: dict | None = None) -> dict:
    """Median 7/30/90-day change and a 12-week curve per segment, over all tracked products from 3 USD."""
    names = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT product_id, name, number FROM products")}
    data = data if data is not None else series(conn, day)
    groups: dict[str, list[list[tuple[str, float]]]] = {s: [] for s in SEGMENTS}
    for pid, points in data.items():
        if not points or points[-1][1] < MIN_INDEX_USD or points[-1][0] < _minus(day, 6):
            continue
        name, number = names.get(pid, ("", None))
        seg = segment_of(name, number, prize_detect, chase_markers)
        groups["all"].append(points)
        if seg:
            groups[seg].append(points)
    out = {}
    for seg, members in groups.items():
        changes = {}
        for days in (7, 30, 90):
            moves = []
            for points in members:
                then = _at(points, _minus(day, days), tolerance=6 if days < 90 else 10)
                if then:
                    moves.append(points[-1][1] / then - 1)
            changes[days] = (statistics.median(moves), len(moves)) if len(moves) >= 5 else (None, len(moves))
        curve = []
        weeks = 12
        while weeks > 1 and not any(_at(points, _minus(day, 7 * weeks)) for points in members[:200]):
            weeks -= 1
        for w in range(12, -1, -1):
            if w > weeks:
                curve.append(None)
                continue
            ratios = []
            for points in members:
                start, now = _at(points, _minus(day, 7 * weeks)), _at(points, _minus(day, 7 * w))
                if start and now:
                    ratios.append(now / start)
            curve.append(round(statistics.median(ratios) * 100, 1) if len(ratios) >= 5 else None)
        out[seg] = {"name": SEGMENTS[seg], "n": len(members), "change7": _r(changes[7][0], 4),
                    "change30": _r(changes[30][0], 4), "change90": _r(changes[90][0], 4), "curve": curve}
    return out


def record_index(conn: sqlite3.Connection, day: str, index: dict) -> None:
    ensure_tables(conn)
    conn.executemany("INSERT OR REPLACE INTO market_index VALUES (?, ?, ?, ?, ?, ?)",
                     [(day, seg, v["n"], v["change7"], v["change30"], v["change90"]) for seg, v in index.items()])
    conn.commit()


def _r(value: float | None, digits: int = 2) -> float | None:
    return round(value, digits) if value is not None else None


# --- potential and recommendation -------------------------------------------------------------------------------

def potential(m: Metrics | None, kind: str, stars: int = 0, art_rank: int = 0, top_character: bool = False,
              reissued: bool = False, stop: bool = False, segment_change30: float | None = None,
              us_premium: float | None = None, age_days: int | None = None, spike: float = 0.30) -> dict:
    """Potential 0-100 with the reasons behind it."""
    notes: list[str] = []
    if kind == "prize":
        scarcity = 6 * max(1, min(5, stars or 1))
        notes.append(f"{stars or 1} von 5 Sternen Knappheit")
    elif kind in ("art", "chase"):
        scarcity = {3: 24, 2: 18, 1: 12}.get(art_rank, 10)
        if art_rank == 3:
            notes.append("Manga-Rare: niedrigste Druckrate")
    elif kind == "special":
        scarcity = 20
        notes.append("Promo-Karte mit begrenzter Ausgabe")
    elif kind == "premium":
        scarcity = 22
        notes.append("Premium-Produkt von Bandai, meist nur eine Auflage")
    elif kind == "display":
        scarcity = 24 if age_days is not None and age_days > 365 else 14
        if age_days is not None and age_days > 365:
            notes.append("Set älter als ein Jahr: Displays werden knapper")
    else:
        scarcity = 10
    popularity = 15 if top_character else 5
    if top_character:
        notes.append("beliebter Charakter")
    trend = 12.5
    base_change = (m.change90 if m and m.change90 is not None else (m.change30 if m else None))
    if base_change is not None:
        trend = max(0.0, min(25.0, 12.5 + base_change * 41.7))  # -30 % = 0, +30 % = 25
        if base_change >= 0.10:
            notes.append(f"steigt seit {'90' if m.change90 is not None else '30'} Tagen ({base_change * 100:+.0f} %)")
        elif base_change <= -0.10:
            notes.append(f"fällt seit {'90' if m.change90 is not None else '30'} Tagen ({base_change * 100:+.0f} %)")
    strength = 7.5
    if m and m.change30 is not None and segment_change30 is not None:
        diff = m.change30 - segment_change30
        strength = max(0.0, min(15.0, 7.5 + diff * 37.5))  # -20 % = 0, +20 % = 15
        if diff >= 0.10:
            notes.append("stärker als der Markt")
        elif diff <= -0.10:
            notes.append("schwächer als der Markt")
    stability = 7.5
    if m and m.volatility is not None:
        stability = max(0.0, min(15.0, 15 - (m.volatility - 0.02) * 187.5))  # 2 % = 15, 10 % = 0
        if m.volatility >= 0.08:
            notes.append("starke Schwankungen")
    score = scarcity + popularity + trend + strength + stability
    if us_premium is not None and us_premium >= 0.25:
        score += 8
        notes.append(f"in den USA {us_premium * 100:.0f} % teurer: Europa zieht oft nach")
    if reissued:
        score -= 10
        notes.append("wird erneut ausgegeben")
    if m and m.change7 is not None and m.change7 >= spike:
        score -= 10
        notes.append("Preissprung: fällt oft zurück")
    if stop:
        score -= 30
        notes.append("Reprint oder Kaufstopp")
    if m is None or m.days < 14:
        notes.append("noch wenig Preisdaten")
    score = int(max(0, min(100, round(score))))
    label = "hoch" if score >= 70 else "mittel" if score >= 50 else "niedrig"
    return {"score": score, "label": label, "notes": notes}


def recommend(m: Metrics | None, fair: float | None, price_now: float | None, below_market: float = 0.10,
              spike: float = 0.30, stop: bool = False, distributing: bool = False,
              potential_score: int = 50, stale: bool = False) -> dict:
    """Action and buy price. `fair` and `price_now` in EUR (Cardmarket trend and cheapest offer when known)."""
    reasons: list[str] = []
    if not fair:
        return {"action": "watch", "label": ACTIONS["watch"], "buy_eur": None, "support_eur": None,
                "low90_eur": None, "reasons": ["Noch kein Marktpreis bekannt."]}
    target = fair * (1 - below_market)
    rel = (m.support / m.median30) if m and m.support and m.median30 else None
    support = fair * rel if rel else None
    low90 = fair * m.low90 / m.median30 if m and m.low90 and m.median30 else None
    change30 = m.change30 if m else None
    falling = change30 is not None and change30 <= -0.10
    rising = change30 is not None and change30 >= 0.10
    if falling or distributing:
        buy = min(target, support) if support else target
        reasons.append("Preis fällt noch: Kaufpreis an der Unterstützung der letzten 90 Tage."
                       if falling else "Karte wird noch ausgegeben: Kaufpreis an der Unterstützung.")
    elif rising and potential_score >= 60:
        buy = fair * 0.95
        reasons.append("Steigt und hat Potenzial: nicht zu gierig sein, bis 5 % unter Marktpreis kaufen.")
    else:
        buy = max(target, min(support, fair * 0.95)) if support else target
        reasons.append("Kaufpreis zwischen 10 % unter Marktpreis und der Unterstützung der letzten 90 Tage."
                       if support else "Kaufpreis 10 % unter Marktpreis.")
    still_falling = (falling or distributing) and m is not None and m.change7 is not None and m.change7 <= -0.05
    if stop:
        action = "skip"
        reasons.insert(0, "Reprint angekündigt oder Kaufstopp: nicht kaufen.")
    elif m and m.change7 is not None and m.change7 >= spike:
        action = "wait_spike"
        reasons.insert(0, f"Preissprung ({m.change7 * 100:+.0f} % in 7 Tagen): nicht hinterherkaufen.")
    elif stale:
        action = "watch"
        reasons.insert(0, "Kein aktueller Preis (letzte Notierung über eine Woche alt): erst auf Cardmarket prüfen.")
    elif price_now is not None and price_now < fair * SUSPICIOUS:
        action = "check"
        reasons.insert(0, "Angebot weniger als 40 % vom Marktpreis: meist andere Sprache, beschädigt oder unvollständig. "
                          "Genau prüfen, bevor du kaufst.")
    elif price_now is not None and price_now <= buy and still_falling:
        action = "wait_fall"
        reasons.insert(0, f"Schon unter dem Kaufpreis, fällt aber noch ({m.change7 * 100:+.0f} % in 7 Tagen): "
                          "warten, bis der Preis eine Woche lang nicht weiter fällt. Nicht ins fallende Messer greifen.")
    elif price_now is not None and price_now <= buy:
        action = "buy"
        if falling:
            reasons.insert(0, "Ist stark gefallen und hat sich diese Woche gefangen: guter Einstieg.")
    elif price_now is not None and price_now <= buy * 1.10:
        action = "offer"
        reasons.insert(0, "Fast am Ziel: Preisvorschlag oder Gebot knapp unter dem Kaufpreis machen.")
    elif falling:
        action = "wait_fall"
    else:
        action = "watch"
    return {"action": action, "label": ACTIONS[action], "buy_eur": _r(buy), "support_eur": _r(support),
            "low90_eur": _r(low90), "reasons": reasons}


def chart(m: Metrics | None, rate: float, fair: float | None = None) -> list:
    """13 weekly prices in EUR for the app's chart, scaled to the Cardmarket level when known."""
    if m is None or not m.weekly:
        return []
    scale = rate
    if fair and m.median30:
        scale = fair / m.median30
    return [round(p * scale, 2) if p else None for p in m.weekly]


# --- record and evaluate ---------------------------------------------------------------------------------------

def record(conn: sqlite3.Connection, day: str, plans: list[dict]) -> int:
    """Store today's recommendation for every list item (one row per product and day)."""
    ensure_tables(conn)
    rows = [(day, p["product_id"], p.get("tier"), p.get("kind"), (p.get("analysis") or {}).get("action"),
             (p.get("analysis") or {}).get("potential"), p.get("price_now_eur"), p.get("target_eur"),
             (p.get("analysis") or {}).get("price_usd"))
            for p in plans if p.get("product_id") and p.get("analysis")]
    conn.executemany("INSERT OR REPLACE INTO recommendations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    return len(rows)


def record_cardmarket(conn: sqlite3.Connection, day: str, plans: list[dict]) -> int:
    """Keep a Cardmarket price history for the list items (the public file only has today's prices)."""
    ensure_tables(conn)
    rows, mixed = [], []
    for p in plans:
        cm = p.get("cardmarket")
        if p.get("product_id") and cm and not cm.get("low_eur") and cm.get("low_all_languages") is not None:
            mixed.append((p["product_id"],))  # single card: Cardmarket mixes all languages, keep no history
        if p.get("product_id") and cm and (cm.get("low_eur") or cm.get("trend_eur")):
            rows.append((day, p["product_id"], cm.get("low_eur"), cm.get("trend_eur"), cm.get("avg7_eur"),
                         cm.get("avg30_eur")))
    conn.executemany("DELETE FROM cm_history WHERE product_id = ?", mixed)  # rows from before 0.18
    conn.executemany("INSERT OR REPLACE INTO cm_history VALUES (?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    return len(rows)


def evaluate(conn: sqlite3.Connection, day: str, horizon: int = 30) -> dict:
    """How prices moved `horizon` days after each recommendation, per action and per potential level."""
    ensure_tables(conn)
    cutoff = _minus(day, horizon)
    recs = conn.execute("SELECT day, product_id, action, potential, price_usd, kind FROM recommendations "
                        "WHERE day <= ? AND price_usd IS NOT NULL", (cutoff,)).fetchall()
    later = series(conn, day, [r[1] for r in recs], days=400) if recs else {}
    by_action: dict[str, list[float]] = {}
    by_potential: dict[str, list[float]] = {}
    by_kind: dict[str, list[float]] = {}  # buy signals per kind: cards, premium and promo products
    for rec_day, pid, action, pot, price, kind in recs:
        target = (date.fromisoformat(rec_day) + timedelta(days=horizon)).isoformat()
        future = _at(later.get(pid, []), target, tolerance=4)
        if not future or not price:
            continue
        ret = future / price - 1
        by_action.setdefault(action or "watch", []).append(ret)
        level = "hoch" if (pot or 0) >= 70 else "mittel" if (pot or 0) >= 50 else "niedrig"
        by_potential.setdefault(level, []).append(ret)
        if action == "buy":
            by_kind.setdefault(kind or "card", []).append(ret)

    def summary(groups: dict[str, list[float]], names: dict[str, str] | None = None) -> list[dict]:
        return [{"key": k, "name": (names or {}).get(k, k), "count": len(v), "avg": _r(statistics.mean(v), 4),
                 "share_up": _r(sum(1 for x in v if x > 0) / len(v), 4)} for k, v in sorted(groups.items()) if v]

    first = conn.execute("SELECT MIN(day) FROM recommendations").fetchone()[0]
    return {"horizon_days": horizon, "since": first, "ready_on": (date.fromisoformat(first) + timedelta(days=horizon)).isoformat()
            if first else None, "by_action": summary(by_action, ACTIONS), "by_potential": summary(by_potential),
            "by_kind": summary(by_kind, KIND_NAMES)}


def cm_stats(conn: sqlite3.Connection, day: str, product_ids: list[int], min_days: int = 30) -> dict[int, dict]:
    """Our own Cardmarket price history (`cm_history`, one row per day since the lists exist): lowest offer of the
    last 90 days and how many days we have. Only products with at least `min_days` days."""
    ensure_tables(conn)
    ids = sorted({i for i in product_ids if i})
    since = _minus(day, 90)
    out: dict[int, dict] = {}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        marks = ",".join("?" * len(part))
        for pid, days, low90 in conn.execute(
                f"SELECT product_id, COUNT(*), MIN(low) FROM cm_history WHERE day >= ? AND day <= ? AND low IS NOT NULL "
                f"AND product_id IN ({marks}) GROUP BY product_id", [since, day, *part]):
            if days >= min_days and low90:
                out[pid] = {"days": days, "low90_eur": _r(low90, 2)}
    return out


def rules_check(check: dict, below_market: float, min_count: int = 20) -> list[dict]:
    """Proposals to adjust the recommendation rules from `evaluate` (Phase 5, part 2). Nothing changes on its own:
    every proposal names the setting and the evidence, Franky decides. Needs `min_count` outcomes per group."""
    acts = {x["key"]: x for x in check.get("by_action", []) if x["count"] >= min_count}
    pots = {x["key"]: x for x in check.get("by_potential", []) if x["count"] >= min_count}
    out = []

    def pct(v: float) -> str:
        return f"{v * 100:+.0f} %"

    buy, watch, fall = acts.get("buy"), acts.get("watch"), acts.get("wait_fall")
    if buy and (buy["avg"] < 0 or buy["share_up"] < 0.45):
        new = round(below_market + 0.05, 2)
        out.append({"rule": "below_market", "severity": "change",
                    "title": "Kaufempfehlungen strenger machen",
                    "text": f"Nach „Jetzt kaufen“ lag der Preis 30 Tage später im Mittel bei {pct(buy['avg'])}, "
                            f"nur {buy['share_up'] * 100:.0f} % sind gestiegen ({buy['count']} Fälle). Vorschlag: erst "
                            f"ab {new * 100:.0f} % unter Marktpreis kaufen.",
                    "change": f"config.toml [plan] below_market = {new}"})
    if buy and watch and watch["avg"] > buy["avg"] + 0.03:
        out.append({"rule": "buy_vs_watch", "severity": "check",
                    "title": "Kaufsignal schlägt „Beobachten“ nicht",
                    "text": f"Karten mit „Beobachten“ entwickelten sich besser ({pct(watch['avg'])}) als mit "
                            f"„Jetzt kaufen“ ({pct(buy['avg'])}). Der Kaufpreis-Abschlag allein reicht nicht: "
                            "Potenzial und Trend stärker gewichten.",
                    "change": "Mit Claude die Empfehlungsregeln in market.recommend nachschärfen"})
    if fall and fall["avg"] > 0.05:
        out.append({"rule": "falling_knife", "severity": "check",
                    "title": "„Abwarten: fällt noch“ wartet zu lange",
                    "text": f"Karten mit „fällt noch“ lagen 30 Tage später im Mittel bei {pct(fall['avg'])} "
                            f"({fall['count']} Fälle): Das Warten hat Geld gekostet.",
                    "change": "Fallende Karten schon nach wenigen Tagen ohne neuen Tiefstand freigeben"})
    high, low = pots.get("hoch"), pots.get("niedrig")
    if high and low and high["avg"] <= low["avg"]:
        out.append({"rule": "potential", "severity": "check",
                    "title": "Potenzial sagt die Entwicklung nicht voraus",
                    "text": f"Hohes Potenzial: {pct(high['avg'])}, niedriges: {pct(low['avg'])}. Die Gewichte des "
                            "Potenzials passen noch nicht zum Markt.",
                    "change": "Mit Claude die Gewichte in market.potential anhand der Daten neu einstellen"})
    if not out and (buy or watch):
        out.append({"rule": "ok", "severity": "ok", "title": "Regeln bestätigt",
                    "text": "Die Empfehlungen haben sich bisher bewährt: Kaufempfehlungen entwickeln sich besser als der Rest.",
                    "change": None})
    return out


# --- what the data says about timing -----------------------------------------------------------------------------

def curve_after(conn: sqlite3.Connection, day: str, starts: dict[int, str], weeks: int = 16,
                min_cards: int = 5) -> dict:
    """Median price path after a start day (first listing or set release), relative to the first week.
    `starts`: product id -> start day. Only products whose start lies inside our price history count."""
    if not starts:
        return {"weeks": [], "median": [], "n": [], "bottom_week": None, "bottom_change": None, "cards": 0}
    data = series(conn, day, list(starts), days=weeks * 7 + 21)
    per_week: dict[int, list[float]] = {w: [] for w in range(weeks + 1)}
    for pid, start in starts.items():
        points = data.get(pid) or []
        base_points = [p for d, p in points if start <= d < (date.fromisoformat(start) + timedelta(days=7)).isoformat()]
        if not base_points:
            continue
        base = statistics.median(base_points)
        for w in range(1, weeks + 1):
            when = (date.fromisoformat(start) + timedelta(days=7 * w)).isoformat()
            if when > day:
                break
            price = _at(points, when, tolerance=4)
            if price:
                per_week[w].append(price / base - 1)
    weeks_out, median, counts = [0], [0.0], [len([1 for pid in starts if data.get(pid)])]
    for w in range(1, weeks + 1):
        if len(per_week[w]) >= min_cards:
            weeks_out.append(w)
            median.append(round(statistics.median(per_week[w]), 4))
            counts.append(len(per_week[w]))
    bottom = min(range(len(median)), key=lambda i: median[i]) if len(median) > 1 else None
    return {"weeks": weeks_out, "median": median, "n": counts,
            "bottom_week": weeks_out[bottom] if bottom else None,
            "bottom_change": median[bottom] if bottom else None, "cards": counts[0]}


def movers(conn: sqlite3.Connection, day: str, rate: float, data: dict | None = None, min_usd: float = 10.0,
           limit: int = 8) -> dict:
    """Biggest 30-day risers and fallers of the whole market (cards and products from `min_usd`)."""
    data = data if data is not None else series(conn, day)
    names = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT product_id, name, number FROM products")}
    moves = []
    for pid, points in data.items():
        if not points or points[-1][1] < min_usd or points[-1][0] < _minus(day, 6):
            continue
        then = _at(points, _minus(day, 30))
        if then:
            name, number = names.get(pid, (str(pid), None))
            moves.append({"product_id": pid, "name": name, "code": number, "price_eur": _r(points[-1][1] * rate),
                          "change30": _r(points[-1][1] / then - 1, 4)})
    moves.sort(key=lambda x: x["change30"])
    return {"up": list(reversed(moves[-limit:])), "down": moves[:limit], "count": len(moves)}


def insights(conn: sqlite3.Connection, day: str, prize_detect, chase_markers: list[str]) -> dict:
    """Typical price paths from our own data: prize cards after their first listing, chase cards and booster boxes
    after the release of their set. The longer the history (archive import), the more reliable."""
    start = conn.execute("SELECT MIN(day) FROM prices").fetchone()[0]
    if not start:
        return {}
    fresh_after = (date.fromisoformat(start) + timedelta(days=7)).isoformat()
    first = {r[0]: r[1] for r in conn.execute("SELECT product_id, MIN(day) FROM prices GROUP BY product_id")}
    prize_starts, set_starts, box_starts = {}, {}, {}
    for pid, name, number, published in conn.execute(
            "SELECT p.product_id, p.name, p.number, g.published_on FROM products p LEFT JOIN groups g USING (group_id)"):
        lowered = (name or "").lower()
        if prize_detect(name):
            if first.get(pid) and first[pid] > fresh_after:
                prize_starts[pid] = first[pid]
            continue
        release = (published or "")[:10]
        if not release or release <= fresh_after or release > day:
            continue
        if number is None and "booster box" in lowered and "case" not in lowered:
            box_starts[pid] = release
        elif number is not None and any(m in lowered for m in chase_markers):
            set_starts[pid] = release
    return {"history_start": start, "history_days": (date.fromisoformat(day) - date.fromisoformat(start)).days,
            "prize": curve_after(conn, day, prize_starts), "sets": curve_after(conn, day, set_starts),
            "boxes": curve_after(conn, day, box_starts, min_cards=2)}

"""Tournament meta from Limitless (Phase 2): which leaders win right now, and which are on the rise.

- `sync` loads finished One Piece tournaments of the last weeks and stores, per placing, only the deck
  (deck id, deck name, leader card code). No player names.
- `leader_report` counts the decks in the top cut (top 25 %, at least top 8) of the last `window_days` and compares
  them with the `compare_days` before. A leader is "rising" when its share grows clearly. Only tournaments before the
  evaluation day count (no look-ahead).
- Rising leaders give their leader cards the +10 of `meta_rising` in the buy score (signals.evaluate).
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, fields
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS lt_tournaments (
    id TEXT PRIMARY KEY,
    name TEXT,
    day TEXT NOT NULL,
    players INTEGER,
    format TEXT,
    fetched_on TEXT
);
CREATE TABLE IF NOT EXISTS lt_decks (
    tournament_id TEXT NOT NULL,
    placing INTEGER,
    deck_id TEXT,
    deck_name TEXT,
    leader TEXT
);
CREATE INDEX IF NOT EXISTS lt_decks_tournament ON lt_decks (tournament_id);
CREATE INDEX IF NOT EXISTS lt_tournaments_day ON lt_tournaments (day);
"""

LEADER_RE = re.compile(r"\b(?:(?:OP|ST|EB|PRB|PEB)\d{2}|P)-\d{3}\b", re.IGNORECASE)


@dataclass
class MetaSettings:
    enabled: bool = True
    min_players: int = 16          # smaller tournaments say little about the meta
    max_new_tournaments: int = 40  # standings requests per run (polite use of the API)
    lookback_days: int = 60        # only tournaments of the last N days are loaded
    top_share: float = 0.25        # top cut: best 25 % of the players, at least the top 8
    window_days: int = 14          # "now"
    compare_days: int = 28         # "before": the days before the window
    rising_ratio: float = 1.5      # share now at least 1.5 times the share before
    min_share: float = 0.03        # and at least 3 % of all top-cut decks
    min_decks: int = 40            # fewer top-cut decks in a period: no verdict


def load_meta_settings(config_path: str | Path) -> MetaSettings:
    settings = MetaSettings()
    path = Path(config_path)
    if not path.exists():
        return settings
    data = tomllib.loads(path.read_text(encoding="utf-8")).get("meta", {})
    allowed = {f.name for f in fields(MetaSettings)}
    for key, value in data.items():
        if key not in allowed:
            raise ValueError(f"Unbekannte Einstellung [meta] {key} in config.toml")
        setattr(settings, key, value)
    return settings


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _day(value) -> str | None:
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def leader_code(entry: dict) -> str | None:
    """Leader card code of a standings entry: from the deck id or name, else from decklist["leader"]."""
    deck = entry.get("deck") or {}
    if isinstance(deck, dict):
        for text in (deck.get("id"), deck.get("name")):
            match = LEADER_RE.search(str(text or ""))
            if match:
                return match.group(0).upper()
    decklist = entry.get("decklist")
    if isinstance(decklist, dict):
        for key in ("leader", "Leader", "leaders"):
            if key in decklist:
                match = LEADER_RE.search(json.dumps(decklist[key]))
                if match:
                    return match.group(0).upper()
    return None


def _deck_row(tournament_id: str, entry: dict) -> tuple | None:
    deck = entry.get("deck") if isinstance(entry.get("deck"), dict) else {}
    deck_id = str(deck.get("id") or "").strip() or None
    deck_name = str(deck.get("name") or "").strip() or None
    leader = leader_code(entry)
    if not (deck_id or deck_name or leader):
        return None
    placing = entry.get("placing")
    placing = int(placing) if isinstance(placing, (int, float)) or str(placing or "").isdigit() else None
    return (tournament_id, placing, deck_id, deck_name, leader)


def sync(conn: sqlite3.Connection, client, today: str, settings: MetaSettings, max_pages: int = 5) -> dict:
    """Load new finished tournaments (newest first) and their decks. Returns counts for the log."""
    ensure_schema(conn)
    known = {row[0] for row in conn.execute("SELECT id FROM lt_tournaments")}
    since = (date.fromisoformat(today) - timedelta(days=settings.lookback_days)).isoformat()
    candidates: list[tuple[str, dict, str]] = []
    small = 0
    for page in range(1, max_pages + 1):
        items = client.tournaments(page=page)
        if not items:
            break
        reached_old = False
        for t in items:
            tid, day = str(t.get("id") or ""), _day(t.get("date"))
            if not tid or not day:
                continue
            if day < since:
                reached_old = True
                continue
            if day >= today or tid in known:
                continue  # still running today, or already stored
            players = int(t.get("players") or 0)
            if players < settings.min_players:
                # remember small tournaments, so they are not looked at again
                conn.execute("INSERT OR IGNORE INTO lt_tournaments (id, name, day, players, format, fetched_on) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (tid, t.get("name"), day, players, t.get("format"), today))
                known.add(tid)
                small += 1
                continue
            candidates.append((tid, t, day))
        if reached_old:
            break
    conn.commit()
    candidates.sort(key=lambda c: c[2], reverse=True)
    fetched = decks = 0
    for tid, t, day in candidates[: settings.max_new_tournaments]:
        rows = [r for r in (_deck_row(tid, e) for e in client.standings(tid)) if r]
        conn.execute("INSERT OR REPLACE INTO lt_tournaments (id, name, day, players, format, fetched_on) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (tid, t.get("name"), day, int(t.get("players") or 0),
                                                   t.get("format"), today))
        conn.execute("DELETE FROM lt_decks WHERE tournament_id = ?", (tid,))
        conn.executemany("INSERT INTO lt_decks (tournament_id, placing, deck_id, deck_name, leader) "
                         "VALUES (?, ?, ?, ?, ?)", rows)
        conn.commit()
        fetched += 1
        decks += len(rows)
    return {"new": fetched, "decks": decks, "small": small, "waiting": max(0, len(candidates) - fetched)}


def _top_cut(players: int, share: float) -> int:
    return max(8, math.ceil((players or 0) * share))


def leader_report(conn: sqlite3.Connection, day: str, settings: MetaSettings, top: int = 15, weeks: int = 8) -> dict:
    """Shares of the leaders in the top cut, now against before, with a weekly curve. Uses tournaments before `day`."""
    ensure_schema(conn)
    end = date.fromisoformat(day)
    window_start = (end - timedelta(days=settings.window_days)).isoformat()
    compare_start = (end - timedelta(days=settings.window_days + settings.compare_days)).isoformat()
    first = min(compare_start, (end - timedelta(days=7 * weeks)).isoformat())
    rows = conn.execute(
        "SELECT t.id, t.day, t.players, d.placing, d.deck_id, d.deck_name, d.leader FROM lt_decks d "
        "JOIN lt_tournaments t ON t.id = d.tournament_id WHERE t.day >= ? AND t.day < ?", (first, day)).fetchall()
    now, before = Counter(), Counter()
    weekly = defaultdict(Counter)
    names = defaultdict(Counter)
    leaders = {}
    tournaments_now = set()
    for tid, t_day, players, placing, deck_id, deck_name, leader in rows:
        if placing is None or placing > _top_cut(players, settings.top_share):
            continue
        key = leader or deck_id or deck_name
        if deck_name:
            names[key][deck_name] += 1
        if leader:
            leaders[key] = leader
        if t_day >= window_start:
            now[key] += 1
            tournaments_now.add(tid)
        elif t_day >= compare_start:
            before[key] += 1
        week = min(weeks - 1, ((end - date.fromisoformat(t_day)).days - 1) // 7)
        weekly[weeks - 1 - week][key] += 1  # index 0 = oldest week
    total_now, total_before = sum(now.values()), sum(before.values())
    week_totals = [sum(weekly[i].values()) for i in range(weeks)]
    ready = total_now >= settings.min_decks and total_before >= settings.min_decks
    out = []
    for key in set(now) | set(before):
        share_now = now[key] / total_now if total_now else 0.0
        share_before = before[key] / total_before if total_before else 0.0
        if share_before > 0:
            grows = share_now >= share_before * settings.rising_ratio
        else:
            grows = share_now >= 2 * settings.min_share
        rising = bool(ready and share_now >= settings.min_share and grows)
        out.append({
            "key": key, "name": names[key].most_common(1)[0][0] if names[key] else key, "leader": leaders.get(key),
            "share_now": round(share_now, 4), "share_before": round(share_before, 4),
            "change": round(share_now - share_before, 4), "rising": rising, "decks_now": now[key],
            "weekly": [round(weekly[i][key] / week_totals[i], 4) if week_totals[i] else None for i in range(weeks)],
        })
    out.sort(key=lambda x: (-x["share_now"], -x["share_before"]))
    rising = [x for x in out if x["rising"]]
    return {
        "day": day, "ready": ready, "tournaments": len(tournaments_now), "decks_now": total_now,
        "decks_before": total_before, "window_days": settings.window_days, "compare_days": settings.compare_days,
        "leaders": out[:top], "rising": sorted({x["leader"] for x in rising if x["leader"]}),
        "rising_names": [x["name"] for x in rising],
    }


def with_cards(conn: sqlite3.Connection, report: dict) -> dict:
    """Adds the TCGplayer product id of each leader card (first print) for the picture in the app."""
    for item in report.get("leaders", []):
        if not item.get("leader"):
            continue
        row = conn.execute("SELECT MIN(product_id) FROM products WHERE UPPER(number) = ?", (item["leader"],)).fetchone()
        item["product_id"] = row[0] if row and row[0] else None
    return report


class MetaHistory:
    """Leader shares in the top cut over time, for the learning model (`features.compute`, feature `meta_share`).
    Leak-free: `share(code, day)` only counts tournaments strictly before `day`."""

    def __init__(self, rows: list[tuple[str, str]], window_days: int = 28, min_decks: int = 20):
        self.window_days = window_days
        self.min_decks = min_decks
        self.days = sorted(day for day, _ in rows)
        by_leader: dict[str, list[str]] = defaultdict(list)
        for day, leader in rows:
            if leader:
                by_leader[leader.upper()].append(day)
        self.by_leader = {k: sorted(v) for k, v in by_leader.items()}

    @classmethod
    def load(cls, conn: sqlite3.Connection, settings: MetaSettings | None = None) -> "MetaHistory":
        settings = settings or MetaSettings()
        ensure_schema(conn)
        rows = [(t_day, leader) for t_day, players, placing, leader in conn.execute(
                    "SELECT t.day, t.players, d.placing, d.leader FROM lt_decks d "
                    "JOIN lt_tournaments t ON t.id = d.tournament_id")
                if placing is not None and placing <= _top_cut(players, settings.top_share)]
        return cls(rows, window_days=settings.window_days + settings.compare_days)

    @staticmethod
    def _count(days: list[str], start: str, end: str) -> int:
        import bisect
        return bisect.bisect_left(days, end) - bisect.bisect_left(days, start)

    def share(self, code: str | None, day: str) -> float:
        """Share of the leader `code` among the top-cut decks of the `window_days` before `day`; NaN without data."""
        start = (date.fromisoformat(day[:10]) - timedelta(days=self.window_days)).isoformat()
        total = self._count(self.days, start, day[:10])
        if total < self.min_decks:
            return float("nan")
        if not code:
            return float("nan")
        return self._count(self.by_leader.get(code.upper(), []), start, day[:10]) / total

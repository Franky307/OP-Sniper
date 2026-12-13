"""SQLite storage: products, daily prices, sent alerts."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS groups (
    group_id INTEGER PRIMARY KEY,
    name TEXT,
    abbreviation TEXT,
    published_on TEXT,
    modified_on TEXT
);
CREATE TABLE IF NOT EXISTS products (
    product_id INTEGER PRIMARY KEY,
    group_id INTEGER,
    name TEXT,
    clean_name TEXT,
    number TEXT,
    rarity TEXT,
    url TEXT,
    image_url TEXT,
    released_on TEXT,
    presale INTEGER
);
CREATE TABLE IF NOT EXISTS prices (
    product_id INTEGER,
    sub_type TEXT,
    day TEXT,
    market REAL,
    low REAL,
    mid REAL,
    PRIMARY KEY (product_id, sub_type, day)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_prices_day ON prices (day);
CREATE TABLE IF NOT EXISTS archive_days (
    day TEXT PRIMARY KEY,
    rows INTEGER,
    imported_at TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    day TEXT,
    product_id INTEGER,
    sub_type TEXT,
    kind TEXT,
    score INTEGER,
    price_usd REAL,
    PRIMARY KEY (day, product_id, sub_type, kind)
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    _migrate_v1_prices(conn)
    conn.executescript(SCHEMA)
    _migrate_release_columns(conn)
    return conn


def _migrate_release_columns(conn: sqlite3.Connection) -> None:
    """Version 0.9 stores TCGplayer release dates; older databases get the columns and reload products once."""
    columns = [row[1] for row in conn.execute("PRAGMA table_info(products)")]
    if "released_on" in columns:
        return
    conn.execute("ALTER TABLE products ADD COLUMN released_on TEXT")
    conn.execute("ALTER TABLE products ADD COLUMN presale INTEGER")
    conn.execute("UPDATE groups SET modified_on = NULL")  # next sync fetches the products again
    conn.commit()


def _migrate_v1_prices(conn: sqlite3.Connection) -> None:
    """Version 0.1 stored prices with a rowid and a `high` column; move them to the compact table."""
    columns = [row[1] for row in conn.execute("PRAGMA table_info(prices)")]
    if "high" not in columns:
        return
    conn.executescript(
        """
        ALTER TABLE prices RENAME TO prices_v1;
        DROP INDEX IF EXISTS idx_prices_product;
        CREATE TABLE prices (
            product_id INTEGER, sub_type TEXT, day TEXT, market REAL, low REAL, mid REAL,
            PRIMARY KEY (product_id, sub_type, day)
        ) WITHOUT ROWID;
        INSERT OR REPLACE INTO prices (product_id, sub_type, day, market, low, mid)
            SELECT product_id, sub_type, day, market, low, mid FROM prices_v1;
        DROP TABLE prices_v1;
        """
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def upsert_group(conn: sqlite3.Connection, group: dict) -> None:
    conn.execute(
        """INSERT INTO groups (group_id, name, abbreviation, published_on, modified_on)
           VALUES (:groupId, :name, :abbreviation, :publishedOn, :modifiedOn)
           ON CONFLICT(group_id) DO UPDATE SET name = excluded.name, abbreviation = excluded.abbreviation,
               published_on = excluded.published_on, modified_on = excluded.modified_on""",
        {
            "groupId": group["groupId"],
            "name": group.get("name"),
            "abbreviation": group.get("abbreviation"),
            "publishedOn": group.get("publishedOn"),
            "modifiedOn": group.get("modifiedOn"),
        },
    )


def group_modified_on(conn: sqlite3.Connection, group_id: int) -> str | None:
    row = conn.execute("SELECT modified_on FROM groups WHERE group_id = ?", (group_id,)).fetchone()
    return row["modified_on"] if row else None


def group_has_products(conn: sqlite3.Connection, group_id: int) -> bool:
    return conn.execute("SELECT 1 FROM products WHERE group_id = ? LIMIT 1", (group_id,)).fetchone() is not None


def upsert_product(conn: sqlite3.Connection, product: dict) -> None:
    conn.execute(
        """INSERT INTO products (product_id, group_id, name, clean_name, number, rarity, url, image_url,
                                 released_on, presale)
           VALUES (:product_id, :group_id, :name, :clean_name, :number, :rarity, :url, :image_url,
                   :released_on, :presale)
           ON CONFLICT(product_id) DO UPDATE SET group_id = excluded.group_id, name = excluded.name,
               clean_name = excluded.clean_name, number = excluded.number, rarity = excluded.rarity,
               url = excluded.url, image_url = excluded.image_url, released_on = excluded.released_on,
               presale = excluded.presale""",
        {"released_on": None, "presale": None, **product},
    )


def insert_price(conn: sqlite3.Connection, day: str, price: dict) -> None:
    conn.execute(
        """INSERT INTO prices (product_id, sub_type, day, market, low, mid)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(product_id, sub_type, day) DO UPDATE SET market = excluded.market, low = excluded.low,
               mid = excluded.mid""",
        (
            price["productId"],
            price.get("subTypeName") or "Normal",
            day,
            price.get("marketPrice"),
            price.get("lowPrice"),
            price.get("midPrice"),
        ),
    )


def archive_day_done(conn: sqlite3.Connection, day: str) -> bool:
    return conn.execute("SELECT 1 FROM archive_days WHERE day = ?", (day,)).fetchone() is not None


def mark_archive_day(conn: sqlite3.Connection, day: str, rows: int, imported_at: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO archive_days (day, rows, imported_at) VALUES (?, ?, ?)",
        (day, rows, imported_at),
    )


def prune_prices(conn: sqlite3.Connection, keep_days: int, today: str) -> int:
    cursor = conn.execute("DELETE FROM prices WHERE day < date(?, ?)", (today, f"-{int(keep_days)} days"))
    return cursor.rowcount


def latest_price_day(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(day) AS day FROM prices").fetchone()
    return row["day"] if row else None


def all_products(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT p.*, g.name AS group_name FROM products p LEFT JOIN groups g ON g.group_id = p.group_id"""
    ).fetchall()


def search_products(conn: sqlite3.Connection, text: str, limit: int = 25) -> list[sqlite3.Row]:
    like = f"%{text}%"
    return conn.execute(
        """SELECT p.product_id, p.name, p.number, p.rarity, g.name AS group_name,
                  (SELECT market FROM prices pr WHERE pr.product_id = p.product_id ORDER BY day DESC LIMIT 1) AS market
           FROM products p LEFT JOIN groups g ON g.group_id = p.group_id
           WHERE p.name LIKE ? OR p.number LIKE ? OR g.name LIKE ?
           ORDER BY market DESC NULLS LAST LIMIT ?""",
        (like, like, like, limit),
    ).fetchall()


def price_history(conn: sqlite3.Connection, product_id: int, sub_type: str, since_day: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT day, market, low, mid FROM prices
           WHERE product_id = ? AND sub_type = ? AND day >= ? ORDER BY day""",
        (product_id, sub_type, since_day),
    ).fetchall()


def priced_items_on(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT pr.product_id, pr.sub_type, pr.market, pr.low, pr.mid,
                  p.name, p.number, p.rarity, p.url, g.name AS group_name, g.published_on
           FROM prices pr
           JOIN products p ON p.product_id = pr.product_id
           LEFT JOIN groups g ON g.group_id = p.group_id
           WHERE pr.day = ?""",
        (day,),
    ).fetchall()


def last_alert(conn: sqlite3.Connection, product_id: int, sub_type: str, kind: str) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT day, price_usd FROM alerts WHERE product_id = ? AND sub_type = ? AND kind = ?
           ORDER BY day DESC LIMIT 1""",
        (product_id, sub_type, kind),
    ).fetchone()


def record_alert(conn: sqlite3.Connection, day: str, product_id: int, sub_type: str, kind: str,
                 score: int, price_usd: float) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO alerts (day, product_id, sub_type, kind, score, price_usd)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (day, product_id, sub_type, kind, score, price_usd),
    )

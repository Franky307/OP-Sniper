"""Fake TCGCSV client with the same JSON shapes as tcgcsv.com (checked against the live API)."""
from __future__ import annotations

PROMO_GROUP = {
    "groupId": 17675,
    "name": "One Piece Promotion Cards",
    "abbreviation": "OP-PR",
    "isSupplemental": False,
    "publishedOn": "2022-09-30T00:00:00",
    "modifiedOn": "2026-11-30T18:46:11.453",
    "categoryId": 68,
}
EB06_GROUP = {
    "groupId": 24946,
    "name": "Extra Booster: East Blue",
    "abbreviation": "EB06",
    "isSupplemental": False,
    "publishedOn": "2027-01-29T00:00:00",
    "modifiedOn": "2026-12-01T13:42:51.537",
    "categoryId": 68,
}


def product(product_id: int, group_id: int, name: str, number: str, rarity: str = "PR") -> dict:
    return {
        "productId": product_id,
        "name": name,
        "cleanName": name.replace(".", "").replace("(", "").replace(")", ""),
        "imageUrl": f"https://tcgplayer-cdn.tcgplayer.com/product/{product_id}_200w.jpg",
        "categoryId": 68,
        "groupId": group_id,
        "url": f"https://www.tcgplayer.com/product/{product_id}",
        "modifiedOn": "2026-11-01T00:00:00",
        "imageCount": 1,
        "presaleInfo": {"isPresale": False, "releasedOn": None, "note": None},
        "extendedData": [
            {"name": "Rarity", "displayName": "Rarity", "value": rarity},
            {"name": "Number", "displayName": "Number", "value": number},
            {"name": "Color", "displayName": "Color", "value": "Red"},
        ],
    }


def price(product_id: int, market: float | None, low: float | None = None, sub_type: str = "Normal") -> dict:
    return {
        "productId": product_id,
        "lowPrice": low if low is not None else (round(market * 0.95, 2) if market else None),
        "midPrice": round(market * 1.1, 2) if market else None,
        "highPrice": round(market * 3, 2) if market else None,
        "marketPrice": market,
        "directLowPrice": None,
        "subTypeName": sub_type,
    }


class FakeClient:
    """Serves one 'day' of data; call set_day() before each sync."""

    def __init__(self):
        self.requests_made = 0
        self.stamp = "2026-12-01T20:00:00"
        self.groups_data = [PROMO_GROUP, EB06_GROUP]
        self.products_data = {
            17675: [
                product(450300, 17675, "Monkey.D.Luffy (Super Pre-Release) [Participant]", "P-001"),
                product(455816, 17675, "Roronoa Zoro - ST01-013 (Treasure Cup)", "ST01-013"),
                product(500001, 17675, "Shanks (Championship 2026) [Top 8]", "P-100"),
                product(500002, 17675, "Nami (Event Pack)", "P-101"),
                product(500003, 17675, "Cheap Promo", "P-102"),
            ],
            24946: [
                product(600001, 24946, "Monkey.D.Luffy (Manga)", "EB06-001", rarity="SEC"),
            ],
        }
        self.prices_data: dict[int, list[dict]] = {17675: [], 24946: []}

    def set_day(self, stamp: str, prices_by_group: dict[int, list[dict]]):
        self.stamp = stamp
        self.prices_data = prices_by_group

    def last_updated(self) -> str:
        self.requests_made += 1
        return self.stamp

    def groups(self, category_id: int = 68) -> list[dict]:
        self.requests_made += 1
        return self.groups_data

    def products(self, group_id: int, category_id: int = 68) -> list[dict]:
        self.requests_made += 1
        return self.products_data.get(group_id, [])

    def prices(self, group_id: int, category_id: int = 68) -> list[dict]:
        self.requests_made += 1
        return self.prices_data.get(group_id, [])

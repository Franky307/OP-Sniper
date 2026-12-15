"""Instant pre-order alerts: a push message as soon as a pre-order opens somewhere.

Runs every 15 minutes around the clock (workflow `preorders.yml`) and reports changes since the last run:

1. Shop pages to watch (`[[entry.watch]]` in calendar.toml, filled by the release calendar task with product pages
   that exist but cannot be ordered yet): the page is read and its availability judged, first from the shop's
   structured data (schema.org `offers.availability`, which most shops embed; Shopify shops also answer with their
   product JSON), otherwise from the button text
   ("In den Warenkorb", "Vorbestellen" against "Ausverkauft", "Benachrichtigen"). A "notify me as soon as it is
   available" form on the page beats structured data that claims "orderable" (some shops always claim that). When a
   page turns orderable, a message goes out at once with price and link.
2. Shops entered as orderable (`[[entry.shops]]`): a new one is reported once.
3. Release list (calendar plus TCGplayer and Cardmarket from the daily run): a product whose status turns to
   "pre-order" is reported once; on the day of `preorder_start` there is a reminder in the morning.

The first run only records the current state (no flood of messages). Cardmarket, eBay and Kleinanzeigen pages are
never fetched (house rules), robots.txt is respected, 2 seconds pause between pages, every page at most once per run.
State: `preorders-state.json` (release asset), no personal data.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

USER_AGENT = "Mozilla/5.0 (compatible; op-sniper/1.0; private pre-order watcher; +https://github.com/Franky307/OP-Sniper)"
NEVER_FETCH = ("cardmarket.com", "ebay.", "kleinanzeigen.de")
PAUSE_SECONDS = 2.0
OPEN_AVAILABILITY = ("instock", "preorder", "presale", "backorder", "limitedavailability", "onlineonly")
CLOSED_AVAILABILITY = ("outofstock", "soldout", "discontinued", "instoreonly")
OPEN_WORDS = ("in den warenkorb", "jetzt vorbestellen", "vorbestellen", "add to cart", "add to basket",
              "pre-order now", "preorder now", "pre order now", "jetzt kaufen", "buy now")
CLOSED_WORDS = ("ausverkauft", "sold out", "nicht verfügbar", "nicht lieferbar", "derzeit nicht", "out of stock",
                "coming soon", "benachrichtigen", "notify me", "email when available", "bald verfügbar",
                "demnächst verfügbar", "nicht mehr verfügbar")
# Texts of the form "tell me when this product can be ordered". Shops show it only as long as the product cannot be
# ordered, even if their structured data says "in stock" (Comicplanet) or contains only the offers of related products
# (KTCards, Card-Corner). Whole phrases on purpose: a single word also appears in help texts of orderable products.
NOTICE_WORDS = ("sobald der artikel lieferbar ist", "sobald der artikel wieder lieferbar ist",
                "sobald der artikel verfügbar ist", "sobald der artikel wieder verfügbar ist",
                "benachrichtigen, wenn verfügbar", "benachrichtigen wenn verfügbar", "benachrichtigung anfordern",
                "verkauf startet bald")
_SCRIPT_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
_MICRO_RE = re.compile(r'itemprop=["\']availability["\'][^>]*(?:href|content)=["\']([^"\']+)', re.I)
_PRICE_META_RE = re.compile(r'(?:itemprop=["\']price["\']|property=["\']product:price:amount["\'])[^>]*content=["\']([\d.,]+)', re.I)
_TAG_RE = re.compile(r"<script.*?</script>|<style.*?</style>|<[^>]+>", re.S | re.I)


@dataclass
class PageCheck:
    status: str  # "open", "closed", "unknown", "error", "skipped"
    price_eur: float | None = None
    how: str = ""  # "structured data", "shop data", "notice", "button text", reason for errors
    words: list[str] = field(default_factory=list)  # button and status words found on the page
    currency: str = "EUR"


RELIABLE = ("structured data", "shop data", "notice")


@dataclass
class Report:
    messages: list[str] = field(default_factory=list)
    checked: int = 0
    baseline: bool = False


def _price(value) -> float | None:
    try:
        text = str(value).strip().replace(" ", "").replace(" ", "")
        if "," in text and "." in text:
            text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
        else:
            text = text.replace(",", ".")
        number = float(text)
        return number if 0 < number < 100000 else None
    except (TypeError, ValueError):
        return None


def _offers(node) -> list[dict]:
    """All schema.org offers in a JSON-LD tree."""
    found = []
    if isinstance(node, list):
        for item in node:
            found += _offers(item)
    elif isinstance(node, dict):
        if "availability" in node or "@type" in node and "Offer" in str(node.get("@type")):
            found.append(node)
        for key in ("offers", "@graph", "mainEntity", "itemOffered", "hasVariant"):
            if key in node:
                found += _offers(node[key])
    return found


def judge(page: str) -> PageCheck:
    """Is the product on this page orderable? Structured data first (unless the page itself offers a "notify me when
    available" form), then the button text. The price is the one of the main product: shops put it before the prices
    of related products."""
    states, prices, currency = [], [], "EUR"
    for block in _SCRIPT_RE.findall(page or ""):
        try:
            data = json.loads(html.unescape(block.strip()))
        except ValueError:
            continue
        first_price = not prices  # later blocks may describe related products
        for offer in _offers(data):
            availability = str(offer.get("availability") or "").lower().rsplit("/", 1)[-1]
            if any(a == availability for a in OPEN_AVAILABILITY):
                states.append("open")
            elif any(a == availability for a in CLOSED_AVAILABILITY):
                states.append("closed")
            price = _price(offer.get("price") or offer.get("lowPrice"))
            if price and first_price:
                prices.append(price)
                currency = str(offer.get("priceCurrency") or currency).upper()[:3]
    for value in _MICRO_RE.findall(page or ""):
        availability = value.lower().rsplit("/", 1)[-1]
        states.append("open" if availability in OPEN_AVAILABILITY else "closed" if availability in CLOSED_AVAILABILITY
                      else "unknown")
    if not prices:
        prices = [p for p in (_price(v) for v in _PRICE_META_RE.findall(page or "")) if p][:1]
    price = min(prices) if prices else None
    text = re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", page or ""))).lower()
    notice = [w for w in NOTICE_WORDS if w in text]
    if "open" in states and not notice:
        return PageCheck("open", price, "structured data", currency=currency)
    if "closed" in states:
        return PageCheck("closed", price, "structured data", currency=currency)
    if notice:
        return PageCheck("closed", price, "notice", notice, currency)
    words = sorted({w for w in OPEN_WORDS + CLOSED_WORDS if w in text})
    if any(w in CLOSED_WORDS for w in words):
        return PageCheck("closed", price, "button text", words, currency)
    if words:
        return PageCheck("open", price, "button text", words, currency)
    return PageCheck("unknown", price, "no hint", currency=currency)


def judge_shopify(data: dict, page: PageCheck) -> PageCheck:
    """Shopify shops publish every product as JSON (`/products/<name>.js`): `available` is the shop's own answer."""
    if not isinstance(data, dict) or "available" not in data:
        return page
    return PageCheck("open" if data.get("available") else "closed", page.price_eur, "shop data", page.words,
                     page.currency)


def opened(before: dict, now: PageCheck) -> bool:
    """Did the page turn orderable since the last run? With structured data: its availability. With button text
    only (footers and other products also contain such words): an order word appeared that was not there before,
    or a "sold out" word disappeared while an order word is there."""
    if now.how in RELIABLE or before.get("how") in RELIABLE:
        return now.status == "open" and before.get("status") != "open"
    old = set(before.get("words") or [])
    new = set(now.words)
    order_now = {w for w in new if w in OPEN_WORDS}
    return bool(order_now - old) or bool(order_now and {w for w in old - new if w in CLOSED_WORDS})


class Fetcher:
    """Reads shop pages politely: robots.txt, own user agent, pause between pages, never Cardmarket/eBay/Kleinanzeigen."""

    def __init__(self, pause: float = PAUSE_SECONDS, timeout: int = 20):
        self.pause = pause
        self.timeout = timeout
        self.robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.first = True

    def allowed(self, url: str) -> bool:
        host = urlparse(url).netloc.lower()
        if any(b in host for b in NEVER_FETCH):
            return False
        base = f"{urlparse(url).scheme}://{host}"
        if base not in self.robots:
            parser = urllib.robotparser.RobotFileParser(base + "/robots.txt")
            try:
                request = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    parser.parse(response.read().decode("utf-8", "replace").splitlines())
            except (urllib.error.URLError, OSError, ValueError):
                parser = None  # no robots.txt: allowed
            self.robots[base] = parser
        parser = self.robots[base]
        return parser is None or parser.can_fetch(USER_AGENT, url)

    def __call__(self, url: str) -> PageCheck:
        if not url.startswith(("http://", "https://")):
            return PageCheck("skipped", how="keine Web-Adresse")
        if not self.allowed(url):
            return PageCheck("skipped", how="Seite darf nicht automatisch gelesen werden")
        if not self.first:
            time.sleep(self.pause)
        self.first = False
        try:
            page = self.get(url)
        except urllib.error.HTTPError as error:
            return PageCheck("error", how=f"HTTP {error.code}")
        except (urllib.error.URLError, OSError, ValueError) as error:
            return PageCheck("error", how=str(error)[:80])
        result = judge(page)
        if "cdn.shopify.com" in page and "/products/" in urlparse(url).path:
            js = url.split("?")[0].split("#")[0].rstrip("/") + ".js"
            if self.allowed(js):
                try:
                    time.sleep(self.pause / 2)
                    result = judge_shopify(json.loads(self.get(js)), result)
                except (urllib.error.URLError, OSError, ValueError):
                    pass
        return result

    def get(self, url: str) -> str:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "de,en;q=0.8"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return response.read(2_000_000).decode(response.headers.get_content_charset() or "utf-8", "replace")


def _money(value: float | None, currency: str = "EUR") -> str:
    if not value:
        return ""
    number = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{number} " + {"EUR": "€", "GBP": "£", "USD": "$"}.get(currency, currency)


def _de(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _link(url: str, text: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(text)}</a>'


def load_state(path: str | Path) -> dict:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        data = {}
    return {"pages": data.get("pages") or {}, "shops": data.get("shops") or {}, "releases": data.get("releases") or {},
            "reminded": data.get("reminded") or {}, "started": data.get("started")}


def save_state(path: str | Path, state: dict) -> None:
    Path(path).write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def check(calendar: list[dict], releases: list[dict], state: dict, fetch=None, today: str | None = None,
          max_pages: int = 40) -> Report:
    """Compare pages, shops and releases with the last run; the messages say what is new. Changes `state`."""
    today = today or datetime.now(timezone.utc).date().isoformat()
    fetch = fetch or Fetcher()
    report = Report(baseline=not state.get("started"))
    told = set()  # products already reported in this run (one message per product and cause)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # 1. shop pages that are not orderable yet
    pages = []
    for entry in calendar:
        for w in entry.get("watch") or []:
            if w.get("url"):
                pages.append((entry, w))
    for entry, w in pages[:max_pages]:
        url = w["url"]
        result = fetch(url)
        report.checked += 1
        before = state["pages"].get(url, {})
        if result.status in ("error", "skipped"):
            state["pages"][url] = {**before, "checked": now, "last_error": result.how}  # keep the last clear answer
            continue
        state["pages"][url] = {"status": result.status, "price": result.price_eur, "currency": result.currency,
                               "how": result.how, "words": result.words, "checked": now,
                               "changed": before.get("changed") if before.get("status") == result.status else now}
        if before.get("status") and opened(before, result) and not report.baseline:
            shop = w.get("name") or urlparse(url).netloc
            limit = entry.get("max_eur") or w.get("max_eur")
            over = limit and result.price_eur and result.currency == "EUR" and result.price_eur > limit
            lines = [f"<b>Vorbestellung offen: {html.escape(entry.get('name', ''))}</b>",
                     f"{html.escape(shop)}" + (f" für {_money(result.price_eur, result.currency)}"
                                               if result.price_eur else ""),
                     "Achtung: über deiner Grenze von " + _money(limit) + "." if over else
                     "Schnell sein: Premium-Produkte sind oft nach Stunden weg.",
                     "Erkannt an der Schaltfläche, bitte auf der Seite prüfen." if result.how == "button text" else "",
                     _link(url, "Zum Shop")]
            report.messages.append("\n".join(x for x in lines if x))
            told.add(entry.get("name"))

    # 2. shops newly entered as orderable
    for entry in calendar:
        for shop in entry.get("shops") or []:
            url = shop.get("url")
            if not url:
                continue
            key = f"{entry.get('name', '')}|{url}"
            if key not in state["shops"]:
                state["shops"][key] = {"seen": now, "price": shop.get("price_eur")}
                if not report.baseline:
                    lines = [f"<b>Neu bestellbar: {html.escape(entry.get('name', ''))}</b>",
                             html.escape(shop.get("name") or urlparse(url).netloc)
                             + (f" für {_money(shop.get('price_eur'))}" if shop.get("price_eur") else ""),
                             _link(url, "Zum Shop")]
                    report.messages.append("\n".join(lines))
                    told.add(entry.get("name"))

    # 3. releases turning to pre-order, and the day of a known pre-order start
    for item in releases:
        name = item.get("name") or ""
        if not name or item.get("kind") == "Event":
            continue
        status = item.get("status")
        before = state["releases"].get(name)
        state["releases"][name] = status
        if status == "preorder" and before not in (None, "preorder") and not report.baseline and name not in told:
            shops = item.get("shops") or []
            url = (shops[0].get("url") if shops else None) or item.get("link") or \
                (item.get("links") or {}).get("Cardmarket") or ""
            lines = [f"<b>Vorbestellung gestartet: {html.escape(name)}</b>",
                     (f"Günstigster Shop: {html.escape(shops[0].get('name', ''))} {_money(shops[0].get('price_eur'))}"
                      if shops else "Zuerst bei TCGplayer oder Cardmarket gelistet."),
                     f"Erscheint am {_de(item['release'])}." if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(item.get("release") or "")) else "",
                     _link(url, "Ansehen") if url else ""]
            report.messages.append("\n".join(x for x in lines if x))
        start = item.get("preorder_start")
        if start == today and state["reminded"].get(name) != today and not report.baseline:
            state["reminded"][name] = today
            lines = [f"<b>Heute startet die Vorbestellung: {html.escape(name)}</b>",
                     "Am besten gleich zum Start bestellen, nur zum UVP.",
                     _link(item.get("link") or "", "Ansehen") if item.get("link") else ""]
            report.messages.append("\n".join(x for x in lines if x))
        elif start == today:
            state["reminded"][name] = today

    state["started"] = state.get("started") or now
    state["last_run"] = now
    return report

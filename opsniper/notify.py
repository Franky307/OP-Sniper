"""Alerts as push messages in the phone app (Web Push) and/or Telegram. Without either they are printed."""
from __future__ import annotations

import base64
import html
import json
import re
import os
import urllib.error
import urllib.request

from .fmt import cardmarket_search_url, eur, pct, usd
from .cardmarket import Deal
from .displays import DisplayHit
from .outcomes import PurchaseStatus
from .prize import PrizeCard
from .products import Collection, SealedProduct
from .signals import Evaluation

KIND_LABEL = {"prize": "Preiskarte", "watch": "Watchlist", "scanner": "Scanner"}


def alert_text(kind: str, ev: Evaluation, usd_to_eur: float) -> str:
    card = ev.card
    esc = html.escape
    market = card.market_usd
    lines = [
        f"<b>{KIND_LABEL.get(kind, kind)} · Kauf-Score {ev.score}/100</b>",
        f"<b>{esc(card.name or '')}</b>" + (f" · {esc(card.number)}" if card.number else ""),
    ]
    if card.group_name:
        lines.append(esc(card.group_name) + (f" · {esc(card.sub_type)}" if card.sub_type != "Normal" else ""))
    lines.append(f"Marktpreis: {eur(market * usd_to_eur if market else None)} ({usd(market)})")
    if ev.median30_usd:
        lines.append(f"30-Tage-Median: {eur(ev.median30_usd * usd_to_eur)}")
    if card.low_usd:
        lines.append(f"Günstigstes US-Angebot: {eur(card.low_usd * usd_to_eur)}")
    if ev.change7 is not None:
        lines.append(f"7 Tage: {pct(ev.change7, signed=True)}")
    if ev.model_prob is not None and not any("KI-Modell" in text for text in ev.reasons + ev.warnings):
        lines.append(f"KI-Modell: {pct(ev.model_prob)} Chance auf deutlichen Anstieg")
    if ev.reasons:
        lines.append("")
        lines.extend(f"• {esc(reason)}" for reason in ev.reasons)
    if ev.warnings:
        lines.append("")
        lines.extend(f"⚠ {esc(warning)}" for warning in ev.warnings)
    if ev.watch is not None and ev.watch.note:
        lines.append(f"Notiz: {esc(ev.watch.note)}")
    links = [f'<a href="{esc(cardmarket_search_url(card.name, card.number))}">Cardmarket-Suche</a>']
    if card.url:
        links.append(f'<a href="{esc(card.url)}">TCGplayer</a>')
    lines.append("")
    lines.append(" · ".join(links))
    lines.append("Preise sind US-Marktpreise, umgerechnet. Vor dem Kauf Zustand und Cardmarket-Preis prüfen.")
    return "\n".join(lines)


def prize_alert_text(card: PrizeCard, usd_to_eur: float) -> str:
    esc = html.escape
    stars = "★" * card.stars + "☆" * (5 - card.stars)
    lines = [
        f"<b>Preiskarte · {stars}</b>",
        f"<b>{esc(card.product_name)}</b>" + (f" · {esc(card.number)}" if card.number else ""),
        f"{esc(card.entry.event)}, {esc(card.entry.placement)} · Phase: {esc(card.phase)}",
        f"Marktpreis: {eur(card.market_usd * usd_to_eur if card.market_usd else None)} ({usd(card.market_usd)})",
    ]
    if card.median30_usd:
        lines.append(f"30-Tage-Median: {eur(card.median30_usd * usd_to_eur)}")
    lines += ["", f"• {esc(card.advice)}", f"• Bewertung: {esc(', '.join(card.star_notes))}"]
    if card.entry.note:
        lines.append(f"⚠ {esc(card.entry.note)}")
    lines.append("")
    lines.append(" · ".join(f'<a href="{esc(url)}">{esc(name)}</a>' for name, url in card.links.items()))
    lines.append("Echtheit prüfen: ab etwa 300 € nur gegradet, Zertifikatsnummer beim Grader nachschlagen.")
    return "\n".join(lines)


def sell_alert_text(status: PurchaseStatus) -> str:
    esc = html.escape
    return "\n".join([
        "<b>Verkaufschance prüfen</b>",
        f"<b>{esc(status.name)}</b>",
        f"Gekauft am {status.bought_on} für {eur(status.paid_eur)}, heute {eur(status.value_eur)} "
        f"({pct(status.change, signed=True)})",
        "",
        f"• {esc(status.sell_advice)}",
        f"Über ein Jahr gehalten ab {status.one_year_on}.",
    ])


def new_collection_text(c: Collection, summary: dict, usd_to_eur: float) -> str:
    esc = html.escape
    lines = ["<b>Neues Produkt erkannt</b>", f"<b>{esc(c.label)}</b>",
             f"Karten mit Verkaufspreis: {c.cards}, Inhalt bisher {eur(c.value_usd * usd_to_eur)}" if c.cards
             else "Noch keine der Karten darin wurde verkauft."]
    if c.msrp_usd:
        lines.append(f"UVP {eur(c.msrp_usd * usd_to_eur)}")
    if summary.get("msrp_ratio_median"):
        ratio = f"{summary['msrp_ratio_median']:.1f}".replace(".", ",")
        lines.append(f"Ähnliche Produkte sind im Median das {ratio}-Fache ihres UVP wert. "
                     "Zum UVP vorbestellen, nie beim Scalper.")
    return "\n".join(lines)


def sealed_alert_text(item: SealedProduct, usd_to_eur: float) -> str:
    esc = html.escape
    title = "Neues Sealed-Produkt" if item.is_new and not item.buy_signal else "Sealed-Kaufsignal"
    lines = [f"<b>{title}</b>", f"<b>{esc(item.name)}</b>",
             f"Preis {eur(item.market_usd * usd_to_eur)}"
             + (f", Startpreis {eur(item.first_price_usd * usd_to_eur)}" if item.first_price_usd else ""),
             "", f"• {esc(item.advice)}"]
    return "\n".join(lines)


def display_alert_text(hit: DisplayHit) -> str:
    esc = html.escape
    listing = hit.listing
    label = {"fixed": "Sofort-Kaufen", "auction": "Auktion endet bald", "offer": "Preisvorschlag möglich"}[hit.kind]
    shipping = eur(listing.shipping_eur) if listing.shipping_eur is not None else "unbekannt"
    lines = [
        f"<b>Display-Sniper · {label}</b>",
        f"<b>{esc(hit.search.name)}</b>",
        esc(listing.title),
        f"Gesamt: {eur(listing.total_eur)} (Preis {eur(listing.price_eur)} + Versand {shipping})",
    ]
    if hit.ref:
        if hit.ref.trend:
            lines.append(f"Cardmarket-Trend: {eur(hit.ref.trend)}")
        if hit.ref.low:
            lines.append(f"Günstigstes auf Cardmarket: {eur(hit.ref.low)} + Versand")
    if hit.median:
        lines.append(f"eBay-Median: {eur(hit.median)}")
    if hit.line:
        lines.append(f"Deine Kaufgrenze: {eur(hit.line)}")
    lines += ["", f"• {esc(hit.reason)}"]
    lines += [f"⚠ {esc(w)}" for w in hit.warnings]
    if hit.search.note:
        lines.append(f"Notiz: {esc(hit.search.note)}")
    lines += ["", f'<a href="{esc(listing.url)}">Zum Angebot</a>',
              "Vor dem Kauf Folie, Sprache und Verkäufer prüfen; nur über eBay bezahlen."]
    return "\n".join(lines)


def cardmarket_deal_text(deal: Deal) -> str:
    esc = html.escape
    ref = deal.ref
    lines = [
        "<b>Cardmarket · Display unter Trend</b>",
        f"<b>{esc(ref.name)}</b>",
        f"Günstigstes Angebot: {eur(ref.low)} (ohne Versand)",
        f"Trend: {eur(ref.trend)}, also {deal.discount * 100:.0f} % darunter",
    ]
    if deal.median_low:
        lines.append(f"Üblich günstigstes Angebot (30 Tage): {eur(deal.median_low)}")
    lines += [f"⚠ {esc(w)}" for w in deal.warnings]
    lines += ["", f'<a href="{esc(cardmarket_search_url(ref.name))}">Auf Cardmarket ansehen</a>',
              "Dort nach Preis sortieren und die Sprache prüfen."]
    return "\n".join(lines)


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id

    @classmethod
    def from_env(cls) -> "TelegramNotifier | None":
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not token or not chat_id:
            return None
        return cls(token, chat_id)

    def send(self, text: str) -> bool:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        body = json.dumps(
            {
                "chat_id": self.chat_id,
                "text": text[:4096],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
        ).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read()).get("ok", False)
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"Telegram-Versand fehlgeschlagen: {error}")
            return False

    def send_all(self, messages: list[str]) -> list[bool]:
        return [self.send(m) for m in messages]


_TAG_RE = re.compile(r"<[^>]+>")
_HREF_RE = re.compile(r'<a href="([^"]+)"')


def _plain_lines(text: str) -> list[str]:
    """Lines of an alert text without markup, empty lines and lines that only hold links."""
    lines = [html.unescape(_TAG_RE.sub("", line)).strip() for line in text.splitlines()
             if not line.lstrip().startswith("<a ")]
    return [line for line in lines if line and not line.startswith(("Auf Cardmarket", "Dort nach Preis"))]


def push_payload(text: str, app_url: str | None = None) -> dict:
    """Title, short body and link for a push message from an alert text (Telegram HTML)."""
    link = _HREF_RE.search(text)
    lines = _plain_lines(text)
    title = lines[0] if lines else "OP Sniper"
    body = " · ".join(lines[1:4])
    return {"title": title[:80], "body": body[:240], "url": html.unescape(link.group(1)) if link else (app_url or "./")}


def news_text(entries: list[dict]) -> str:
    """What is new under "Jetzt kaufen" in the app, best first. Without a link, so a tap opens the app."""
    title = "Neue Kaufchance" if len(entries) == 1 else f"{len(entries)} neue Kaufchancen"
    return "\n".join([f"<b>{title}</b>"] + [
        html.escape(e["title"]) + (f" {eur(e['price'])}" if e.get("price") else "") for e in entries])


def bundle(messages: list[str]) -> str:
    """One message instead of many: how many, what about, and their names. Without a link, so a tap opens the app."""
    parts = [_plain_lines(m) for m in messages]
    titles = {p[0] for p in parts if p}
    title = f"{len(messages)} × {titles.pop()}" if len(titles) == 1 else f"{len(messages)} neue Meldungen"
    return "\n".join([f"<b>{html.escape(title)}</b>"] + [html.escape(p[1]) for p in parts if len(p) > 1])


def unseal(entry: dict, private_key: str) -> dict | None:
    """Push address of a phone, encrypted by the app for the push key pair (app/pushseal.js), because the logs of a
    public repository show repository variables in clear. None if it cannot be read."""
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        from py_vapid import Vapid
    except ImportError:
        print("Push-Abo nicht lesbar: Paket pywebpush fehlt (requirements-push.txt).")
        return None
    try:
        point, salt, iv, box = (base64.urlsafe_b64decode(x + "=" * (-len(x) % 4)) for x in entry["sealed"].split("."))
        phone = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
        shared = Vapid.from_string(private_key).private_key.exchange(ec.ECDH(), phone)
        key = HKDF(hashes.SHA256(), 32, salt, b"op-sniper push").derive(shared)
        return json.loads(AESGCM(key).decrypt(iv, box, None))
    except Exception:  # noqa: BLE001 - one unreadable entry must not stop the others
        print("Ein Push-Abo ist nicht lesbar: in der App unter Einstellungen Push aus- und wieder einschalten.")
        return None


MAX_SINGLE = 3  # more messages than this in one run reach the phone as a single one
# Contact address inside every signed push message. The library accepts https only as scheme and host, without a path.
PUSH_SUBJECT = "https://franky307.github.io"


class WebPushNotifier:
    """Push messages to the phone app (Web Push with VAPID). Subscriptions come from the repository variable
    PUSH_SUBSCRIPTIONS (written by the app), the private key from the secret WEBPUSH_PRIVATE_KEY."""

    def __init__(self, private_key: str, subscriptions: list[dict], subject: str = PUSH_SUBJECT):
        self.private_key = private_key
        self.subscriptions = subscriptions
        self.subject = subject

    @classmethod
    def from_env(cls) -> "WebPushNotifier | None":
        key = os.environ.get("WEBPUSH_PRIVATE_KEY", "").strip()
        try:
            subs = json.loads(os.environ.get("WEBPUSH_SUBSCRIPTIONS", "") or "[]")
        except ValueError:
            print("PUSH_SUBSCRIPTIONS ist kein gültiges JSON: keine Push-Nachrichten.")
            subs = []
        subs = [x for x in (subs if isinstance(subs, list) else []) if isinstance(x, dict)]
        if not key or not subs:
            return None
        subs = [unseal(x, key) if x.get("sealed") else x for x in subs]
        subs = [x for x in subs if x and x.get("endpoint")]
        if not subs:
            return None
        return cls(key, subs)

    def send(self, text: str) -> bool:
        try:
            from pywebpush import WebPushException, webpush
        except ImportError:
            print("Push-Nachricht nicht gesendet: Paket pywebpush fehlt (requirements-push.txt).")
            return False
        payload = json.dumps(push_payload(text), ensure_ascii=False)
        sent = False
        for sub in self.subscriptions:
            try:
                webpush(subscription_info={"endpoint": sub["endpoint"], "keys": sub.get("keys") or {}}, data=payload,
                        vapid_private_key=self.private_key, vapid_claims={"sub": self.subject}, ttl=86400,
                        timeout=20)
                sent = True
            except WebPushException as error:
                status = getattr(getattr(error, "response", None), "status_code", None)
                if status in (404, 410):
                    print("Ein Push-Abo ist abgelaufen: in der App unter Einstellungen neu aktivieren.")
                else:
                    print(f"Push-Versand fehlgeschlagen ({status}): {str(error)[:120]}")
            except Exception as error:  # noqa: BLE001 - one broken subscription must not stop the others
                print(f"Push-Versand fehlgeschlagen: {str(error)[:120]}")
        return sent


    def send_all(self, messages: list[str]) -> list[bool]:
        if len(messages) > MAX_SINGLE:
            return [self.send(bundle(messages))] * len(messages)
        return [self.send(m) for m in messages]


def channels(phone: bool = True) -> list:
    return [n for n in (WebPushNotifier.from_env() if phone else None, TelegramNotifier.from_env()) if n is not None]


def deliver(messages: list[str], phone: bool = True) -> list[bool]:
    """Send as push message to the app and/or via Telegram, whatever is set up; otherwise print.
    `phone=False` leaves out the app: the single signals of the daily run, which it gets as one message (`news_text`).
    Returns one success flag per message (True if at least one channel got it)."""
    notifiers = channels(phone)
    if not notifiers:
        for message in messages:
            print("----- Alert (weder Push noch Telegram eingerichtet) -----" if phone else "----- Signal -----")
            print(message)
        return [True] * len(messages)
    return [any(flags) for flags in zip(*[n.send_all(messages) for n in notifiers])]

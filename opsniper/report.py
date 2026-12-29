"""Daily Markdown report. The workflow publishes it as the notes of the GitHub release "data"."""
from __future__ import annotations

from pathlib import Path

from .engine import Analysis
from .fmt import cardmarket_search_url, eur, pct
from .outcomes import AlertStats, PurchaseStatus
from .prize import PrizeCard
from .products import Collection, SealedProduct
from .signals import Evaluation

KIND_LABEL = {"prize": "Preiskarten", "watch": "Watchlist", "scanner": "Scanner", "sealed": "Sealed"}


def _name_cell(ev: Evaluation) -> str:
    card = ev.card
    label = card.name or str(card.product_id)
    if card.number:
        label += f" ({card.number})"
    if card.sub_type and card.sub_type != "Normal":
        label += f", {card.sub_type}"
    return f"[{label}]({cardmarket_search_url(card.name, card.number)})"


def _table(rows: list[Evaluation], rate: float, with_reasons: bool = True) -> list[str]:
    lines = [
        "| Karte | Score | Preis | 30-Tage-Median | 7 Tage | KI | Gründe und Warnungen |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for ev in rows:
        notes = "; ".join(ev.reasons + [f"⚠ {w}" for w in ev.warnings]) if with_reasons else ""
        price = eur(ev.card.market_usd * rate) if ev.card.market_usd else "–"
        median = eur(ev.median30_usd * rate) if ev.median30_usd else "–"
        lines.append(
            f"| {_name_cell(ev)} | {ev.score} | {price} | {median} | {pct(ev.change7, signed=True)} | "
            f"{pct(ev.model_prob)} | {notes or '–'} |"
        )
    return lines


def _model_line(meta: dict | None) -> str:
    if not meta:
        return ("KI-Modell: noch nicht aktiv. Es wird trainiert, sobald genug Preis-Historie da ist "
                "(Archiv-Import, dann monatliches Training).")
    m = meta["metrics"]
    return (
        f"KI-Modell: aktiv, trainiert am {meta['trained_at'][:10]}. Im Test auf unbekannten Daten stiegen "
        f"{pct(m['top10_hit_rate'])} der 10 % stärksten Signale um mindestens +{pct(meta['label_up'])} "
        f"in {meta['horizon_days']} Tagen (alle Karten: {pct(m['base_rate'])}, AUC {f"{m['auc']:.2f}".replace('.', ',')})."
    )


def _prize_section(cards: list[PrizeCard], unmatched: list[dict], rate: float) -> list[str]:
    signals = sum(1 for c in cards if c.buy_signal)
    out = ["## Preiskarten-Radar (ab Top 64)", "",
           f"{len(cards)} Preiskarten mit Preis, davon {signals} mit Kaufsignal. Sterne: Platzierung, Charakter, "
           "Nachschub und Handel; Phase: Wochen seit der ersten Preisnotierung.", "",
           "| Karte | Event, Platz | Sterne | Preis | 30-Tage-Median | Phase | Empfehlung | Links |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for c in cards[:60]:
        label = c.product_name + (f" ({c.number})" if c.number else "")
        if c.entry.auto:
            label += " · automatisch erkannt"
        if c.entry.note:
            label += f" · {c.entry.note}"
        price = eur(c.market_usd * rate) if c.market_usd else "–"
        median = eur(c.median30_usd * rate) if c.median30_usd else "–"
        stars = "★" * c.stars + "☆" * (5 - c.stars)
        links = " · ".join(f"[{name}]({url})" for name, url in c.links.items())
        advice = ("**" + c.advice + "**") if c.buy_signal else c.advice
        out.append(f"| {label} | {c.entry.event}, {c.entry.placement} | {stars} | {price} | {median} | "
                   f"{c.phase} | {advice} | {links} |")
    if not cards:
        out.append("| Noch keine Preiskarten mit Preis gefunden. | | | | | | | |")
    if unmatched:
        for status, text in (("no_offer", "Preiskarten gerade ohne Angebot"), ("not_listed", "Noch nicht bei TCGplayer gelistet")):
            names = [m["name"] + (f" (ähnlich: {', '.join(m['similar'])})" if m["similar"] else "")
                     for m in unmatched if m["status"] == status]
            if names:
                out += ["", f"{text}: " + ", ".join(names)]
    out.append("")
    return out


def _products_section(collections: list[Collection], sealed: list[SealedProduct], summary: dict,
                      rate: float) -> list[str]:
    out = ["## Produkt-Inhaltswerte", ""]
    if summary.get("msrp_ratio_median"):
        median = f"{summary['msrp_ratio_median']:.1f}".replace(".", ",")
        lowest = f"{summary['msrp_ratio_min']:.1f}".replace(".", ",")
        out += [f"Produkte mit bekanntem UVP: {summary['msrp_collections']}. Ihr Inhalt war heute im Median das "
                f"{median}-Fache des UVP wert (niedrigster Wert {lowest}-fach). "
                "Neue Produkte dieser Art zum UVP vorbestellen.", ""]
    out += ["| Produkt | Karten mit Preis | Inhaltswert | UVP | Inhalt / UVP | Erste Notierung |",
            "| --- | --- | --- | --- | --- | --- |"]
    for c in collections[:30]:
        label = c.label + (" · **neu**" if c.is_new else "")
        out.append(f"| {label} | {c.cards} | {eur(c.value_usd * rate)} | {eur(c.msrp_usd * rate) if c.msrp_usd else '–'} | "
                   f"{f'{c.ratio:.1f}-fach'.replace('.', ',') if c.ratio else '–'} | {c.first_seen} |")
    if not collections:
        out.append("| Noch keine Produkte erkannt. | | | | | |")
    out += ["", "## Sealed-Produkte", "",
            "Noch gedruckte Produkte gewinnen selten an Wert, weil Bandai bei Nachfrage nachdruckt. "
            "Ein Kaufsignal gibt es erst, wenn der Preis nach mindestens 12 Wochen deutlich unter dem Startpreis liegt.", "",
            "| Produkt | Preis | Startpreis | Seit Start | 30-Tage-Abschlag | Wochen gelistet | Empfehlung |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
    for item in sealed[:30]:
        name = item.name + (" · **neu**" if item.is_new else "")
        advice = ("**" + item.advice + "**") if item.buy_signal else item.advice
        out.append(f"| {name} | {eur(item.market_usd * rate)} | "
                   f"{eur(item.first_price_usd * rate) if item.first_price_usd else '–'} | "
                   f"{pct(item.change_since_start, signed=True)} | {pct(item.discount30)} | {item.weeks_listed} | {advice} |")
    if not sealed:
        out.append("| Noch keine Sealed-Produkte mit Preis. | | | | | | |")
    out.append("")
    return out


def render(analysis: Analysis, alert_stats: list[AlertStats] | None = None,
           purchases: list[PurchaseStatus] | None = None, prize_cards: list[PrizeCard] | None = None,
           prize_unmatched: list[dict] | None = None, products: tuple | None = None) -> str:
    rate = analysis.usd_to_eur
    out = [
        f"# One Piece Sniper – Bericht vom {analysis.day}",
        "",
        f"{analysis.tracked_cards} Karten beobachtet, Preisdaten aus {analysis.history_days} Tagen. "
        f"Kurs: 1 $ = {f'{rate:.4f}'.replace('.', ',')} €. "
        "Preise sind US-Marktpreise (TCGplayer über TCGCSV), umgerechnet in Euro.",
        "",
        _model_line(analysis.model_meta),
        "",
    ]
    if analysis.history_days < 14:
        out += [
            "> Der 30-Tage-Vergleich startet erst nach 14 Tagen Daten. Bis dahin melden sich nur "
            "Watchlist-Karten mit erreichtem Zielpreis. Der Archiv-Import verkürzt das.",
            "",
        ]

    if purchases:
        total_paid = sum(p.paid_eur for p in purchases)
        total_value = sum(p.value_eur for p in purchases if p.value_eur is not None)
        out += ["## Deine Käufe", "",
                f"Bezahlt {eur(total_paid)}, aktueller Wert laut US-Markt {eur(total_value)}.", "",
                "| Karte | Gekauft | Bezahlt | Wert heute | Veränderung | 7 Tage | Gehalten | Über 1 Jahr gehalten ab | Signal |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for p in purchases:
            signal = ("**" + p.sell_advice + "**") if p.sell_signal else (p.sell_advice or "–")
            out.append(f"| {p.name} | {p.bought_on} | {eur(p.paid_eur)} | {eur(p.value_eur)} | "
                       f"{pct(p.change, signed=True)} | {pct(p.change7, signed=True)} | {p.held_days} Tage | "
                       f"{p.one_year_on} | {signal} |")
        out.append("")

    if prize_cards is not None:
        out += _prize_section(prize_cards, prize_unmatched or [], rate)

    out += ["## Watchlist", ""]
    out += _table(analysis.watch, rate) if analysis.watch else [
        "Noch keine Watchlist-Karte mit Preis. Trag Karten in `watchlist.toml` ein."]
    if analysis.unmatched_watch:
        out += ["", "Nicht gefunden (Nummer, Name oder ID prüfen): "
                + ", ".join(item.name for item in analysis.unmatched_watch)]
    out.append("")

    if products is not None:
        out += _products_section(*products, rate)

    out += ["## Kaufchancen aus dem Scanner", ""]
    out += _table(analysis.scanner[:25], rate) if analysis.scanner else ["Heute keine Karte über der Schwelle."]
    out.append("")

    out += ["## Knappe Karten mit den größten Abschlägen", ""]
    out += _table(analysis.biggest_drops, rate) if analysis.biggest_drops else ["Noch keine Daten."]
    out.append("")

    out += ["## Warnung: Preissprünge in 7 Tagen", "",
            "Nicht hineinkaufen. Bei eigenen Karten prüfen, ob sich ein Verkauf lohnt.", ""]
    out += _table(analysis.spikes, rate, with_reasons=False) if analysis.spikes else ["Keine."]
    out.append("")

    if alert_stats:
        out += ["## Erfolgskontrolle: Wie gut waren die Alerts?", "",
                "| Art | Nach | Alerts | Ø Preisänderung | Anteil gestiegen |",
                "| --- | --- | --- | --- | --- |"]
        for s in alert_stats:
            out.append(f"| {KIND_LABEL.get(s.kind, s.kind)} | {s.horizon_days} Tagen | {s.count} | "
                       f"{pct(s.avg_return, signed=True)} | {pct(s.share_up)} |")
        out.append("")
    return "\n".join(out)


def write(analysis: Analysis, directory: str | Path, alert_stats: list[AlertStats] | None = None,
          purchases: list[PurchaseStatus] | None = None, prize_cards: list[PrizeCard] | None = None,
          prize_unmatched: list[dict] | None = None, products: tuple | None = None) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "latest.md"
    path.write_text(render(analysis, alert_stats, purchases, prize_cards, prize_unmatched, products), encoding="utf-8")
    return path

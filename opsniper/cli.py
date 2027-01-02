"""Command line: python -m opsniper <command>."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tomllib
import zlib
from datetime import date, datetime, timezone
from pathlib import Path

from . import appdata, archive, backtest, cardindex, cardmarket, checks, db, displays, ebay, engine, features, ingest, limitless, market, match, meta, notify, offers, outcomes, plan, preorders, priority, prize, products, purchases_app, report, wishlist
from . import model as model_lib
from .config import load_purchases, load_settings, load_watchlist
from .fmt import eur, pct, usd
from .tcgcsv import TcgCsvClient, fetch_usd_to_eur


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _rate(conn, settings, refresh: bool) -> float:
    if refresh:
        rate = fetch_usd_to_eur()
        if rate:
            db.set_meta(conn, "usd_to_eur", str(rate))
            conn.commit()
            return rate
    stored = db.get_meta(conn, "usd_to_eur")
    return float(stored) if stored else settings.usd_to_eur_fallback


def _bundle(settings):
    if not settings.model.enabled:
        return None
    return model_lib.load(settings.model.path)


def _load(args):
    """Settings, watchlist (plus the cards chosen in the app, `wishlist.json`), purchases and database."""
    settings = load_settings(args.config)
    watchlist = wishlist.merge_watchlist(load_watchlist(args.watchlist), wishlist.load(args.wishlist))
    purchases = load_purchases(args.purchases) + purchases_app.to_purchases(purchases_app.load(args.purchases_app))
    return settings, watchlist, purchases, db.connect(args.db)


def _display_searches(path: str) -> list:
    try:
        return displays.load(path)[1] if Path(path).exists() else []
    except (ValueError, KeyError) as error:
        print(f"{path}: {error}")
        return []


def _cardmarket_data(displays_db: str, searches: list | None = None) -> tuple[dict, list[dict], list[dict], dict]:
    """Cardmarket single prices, promo products, new products and the trend of each display's booster box from
    the display database (read only)."""
    path = Path(displays_db)
    if not path.exists():
        return {}, [], [], {}, []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "cm_singles" not in tables:
            return {}, [], [], {}, []
        boxes, own_ids = {}, set()
        for s in searches or []:
            row = cardmarket.box_for(conn, getattr(s, "cardmarket", None), getattr(s, "set_name", None), s.name)
            if row is not None:
                own_ids.add(row["id_product"])
                price = conn.execute("SELECT trend FROM cm_prices WHERE id_product = ? ORDER BY day DESC LIMIT 1",
                                     (row["id_product"],)).fetchone()
                if price and price["trend"]:
                    boxes[s.name] = price["trend"]
        return (cardmarket.singles_by_number(conn), cardmarket.promo_products(conn), cardmarket.new_products(conn),
                boxes, cardmarket.other_boxes(conn, own_ids))
    except sqlite3.Error as error:
        print(f"Cardmarket-Daten nicht lesbar: {error}")
        return {}, [], [], {}, []
    finally:
        conn.close()


def _analyse_and_report(args, conn, settings, watchlist, purchases, refresh_rate: bool):
    day = db.latest_price_day(conn)
    if day is None:
        print("Noch keine Preisdaten. Zuerst `python -m opsniper sync` ausführen.")
        return None, []
    rate = _rate(conn, settings, refresh_rate)
    meta_settings = meta.load_meta_settings(args.config)
    meta_report = meta.with_cards(conn, meta.leader_report(conn, day, meta_settings)) if meta_settings.enabled else None
    settings.meta_rising_numbers = list((meta_report or {}).get("rising", []))
    analysis = engine.analyse(conn, settings, watchlist, day, rate, bundle=_bundle(settings))
    stats = outcomes.alert_stats(conn, day)
    bought = outcomes.purchase_status(conn, purchases, rate, day, spike=settings.spike_7d)
    prize_settings = prize.load_prize_settings(args.config)
    prize_cards, unmatched = prize.radar(conn, prize.load_catalog(args.prize_cards), prize_settings, day,
                                         spike_7d=settings.spike_7d, min_history_days=settings.min_history_days)
    unmatched = prize.missing(conn, unmatched, day)
    product_settings = products.load_product_settings(args.config)
    collections, sealed, summary = products.analyse(conn, product_settings, day, settings.min_history_days)
    path = report.write(analysis, args.reports, stats, bought, prize_cards, unmatched,
                        (collections, sealed, summary))
    print(f"Bericht: {path} ({len(prize_cards)} Preiskarten, {sum(c.buy_signal for c in prize_cards)} Kaufsignale, "
          f"{len(collections)} Produkte, {len(sealed)} Sealed)")
    searches = _display_searches(args.displays)
    by_number, cm_promos, cm_new, cm_boxes, other_boxes = _cardmarket_data(args.displays_db, searches)
    plan_settings = plan.load_plan_settings(args.config)
    markers = [m.lower() for m in plan_settings.chase_markers]
    all_prices = market.series(conn, day)
    index = market.market_index(conn, day, prize.detect, markers, data=all_prices)
    market.record_index(conn, day, index)
    chase_rows = plan._chase_rows(conn, day, rate, by_number, plan_settings, settings.min_history_days)
    chase = plan.chase_cards(conn, day, rate, by_number, plan_settings, settings.min_history_days, settings.spike_7d,
                             rows=chase_rows)
    art = plan.art_cards(conn, day, rate, by_number, plan_settings, settings.min_history_days, settings.spike_7d,
                         rows=chase_rows)
    specials = plan.special_promos(conn, day, rate, by_number, plan_settings, settings.min_history_days,
                                   settings.spike_7d)
    choices = wishlist.overrides(wishlist.load(args.wishlist))
    plans = plan.card_plans(conn, prize_cards, analysis.watch, by_number, rate, settings.spike_7d, plan_settings, chase,
                            today=day, overrides=choices, art=art, prize_settings=prize_settings, index=index,
                            specials=specials)
    promos = plan.promo_plans(conn, cm_promos, collections, rate, product_settings.msrp_usd, day,
                              exclude=plan_settings.promo_exclude, settings=plan_settings, index=index,
                              spike=settings.spike_7d, top_characters=prize_settings.top_characters)
    releases = plan.auto_releases(conn, cm_new, rate, day, plan_settings)
    calendar = plan.load_calendar(args.calendar)
    display_plans = plan.display_plans(conn, searches, rate, day, calendar, index=index,
                                       spike=settings.spike_7d, cm_boxes=cm_boxes)
    must_codes = {m.group(1).upper() + f"{int(m.group(2)):02d}" for m in
                  (plan.DISPLAY_CODE_RE.match(s.name) for s in searches) if m}
    display_plans += plan.other_display_plans(conn, other_boxes, rate, day, calendar, index=index,
                                              spike=settings.spike_7d, must_codes=must_codes)
    items = plans["must"] + plans["nice"]
    market.record(conn, day, items + plan.promo_records(promos, rate))
    market.record_cardmarket(conn, day, items)
    check = market.evaluate(conn, day)
    check["proposals"] = market.rules_check(check, plan_settings.below_market)
    market_data = {"index": index, "movers": market.movers(conn, day, rate, data=all_prices),
                   "check": check, "insights": market.insights(conn, day, prize.detect, markers)}
    app_path = appdata.write(Path(args.reports) / "app-daily.json",
                             appdata.daily_payload(analysis, stats, bought, prize_cards, unmatched, collections,
                                                   sealed, summary, settings, plans=plans, promos=promos,
                                                   releases=releases, display_plans=display_plans,
                                                   wishlist_choices=choices, market_data=market_data,
                                                   meta_report=meta_report,
                                                   cardmarket_cards=sum(len(v) for v in by_number.values())))
    index = cardindex.build(conn, day, rate, by_number)
    appdata.write(Path(args.reports) / "app-cards.json", index)
    print(f"App-Daten: {app_path} (Must-have {len(plans['must'])}, davon Chase {len(chase)}, "
          f"Nice-to-have {len(plans['nice'])}, Promo-Sets {len(promos)}, Displays {len(display_plans)}, "
          f"Releases {len(releases)}, Suchindex {len(index['cards'])} Karten)")
    analysis.extra = {
        "prize_cards": prize_cards if prize_settings.alerts else [],
        "purchases": bought,
        "collections": collections if product_settings.alerts else [],
        "sealed": sealed if product_settings.alerts else [],
        "summary": summary,
        "plans": {p["product_id"]: p for p in items if p.get("product_id")},
        "english": checks.English(checks.load(args.checks), None, analysis.day),
    }
    return analysis, analysis.extra["prize_cards"]


def _recent_alert(conn, product_id: int, sub_type: str, kind: str, today: date, days: int) -> bool:
    previous = db.last_alert(conn, product_id, sub_type, kind)
    return previous is not None and (today - date.fromisoformat(previous["day"])).days < days


def _other_alerts(conn, analysis, settings) -> list[tuple[str, int, str, float, str]]:
    """Sell, new-product and sealed alerts as (kind, product_id, sub_type, price_usd, text)."""
    today = date.fromisoformat(analysis.day)
    extra = analysis.extra
    out = []
    for status in extra["purchases"]:
        if status.sell_signal and not _recent_alert(conn, status.product_id, status.product_id_sub, "sell", today,
                                                    settings.realert_days):
            out.append(("sell", status.product_id, status.product_id_sub, 0.0, notify.sell_alert_text(status)))
    for c in extra["collections"]:
        key = -(zlib.crc32(c.label.encode("utf-8")) & 0x7FFFFFFF)
        if c.is_new and db.last_alert(conn, key, "Collection", "product") is None:
            out.append(("product", key, "Collection", c.value_usd,
                        notify.new_collection_text(c, extra["summary"], analysis.usd_to_eur)))
    for item in extra["sealed"]:
        if (item.buy_signal or item.is_new) and not _recent_alert(conn, item.product_id, "Sealed", "sealed", today,
                                                                  settings.realert_days):
            out.append(("sealed", item.product_id, "Sealed", item.market_usd,
                        notify.sealed_alert_text(item, analysis.usd_to_eur)))
    return out


def _dearer_in_europe(analysis, product_id: int) -> bool:
    """The US price looks like a buy, but the card costs more in Europe: no Cardmarket offer in any language is that
    cheap, or the English price checked in the app is above the buy price. No alert then."""
    pl = (analysis.extra.get("plans") or {}).get(product_id)
    if not pl or not pl.get("target_eur"):
        return False
    english = analysis.extra.get("english")
    checked = english.price(f"c{product_id}") if english else None
    if checked:
        return checked["none"] or checked["price"] > pl["target_eur"]
    return pl.get("price_source") == match.FLOOR_SOURCE and pl["price_now_eur"] > pl["target_eur"]


def _prize_alerts(conn, cards, analysis, settings) -> list:
    """Prize cards with a buy signal that were not reported in the last days (unless 5 % cheaper now)."""
    today = date.fromisoformat(analysis.day)
    chosen = []
    for card in cards:
        if not card.buy_signal or _dearer_in_europe(analysis, card.product_id):
            continue
        previous = db.last_alert(conn, card.product_id, card.sub_type, "prize")
        if previous is not None:
            days_since = (today - date.fromisoformat(previous["day"])).days
            if days_since < settings.realert_days and not (card.market_usd <= previous["price_usd"] * 0.95):
                continue
        chosen.append(card)
    return chosen[: settings.max_alerts_per_run]


def cmd_sync(args) -> int:
    settings, watchlist, _, conn = _load(args)
    result = ingest.sync(conn, TcgCsvClient(), settings, watchlist, _today(), force=args.force)
    if result.skipped:
        print(f"Keine neuen Daten (Stand {result.stamp}). Übersprungen.")
    else:
        print(f"Sync fertig: {result.groups} Sets, {result.products_refreshed} Produkte aktualisiert, "
              f"{result.prices_stored} Preise gespeichert, {result.requests} Abrufe, {result.pruned} alte Zeilen gelöscht.")
    return 0


def cmd_scan(args) -> int:
    settings, watchlist, purchases, conn = _load(args)
    analysis, prize_cards = _analyse_and_report(args, conn, settings, watchlist, purchases, refresh_rate=False)
    if analysis is None:
        return 1
    for card in _prize_alerts(conn, prize_cards, analysis, settings):
        print(notify.prize_alert_text(card, analysis.usd_to_eur))
        print()
    for kind, ev in engine.select_alerts(conn, analysis, settings):
        if not _dearer_in_europe(analysis, ev.card.product_id):
            print(notify.alert_text(kind, ev, analysis.usd_to_eur))
            print()
    for *_, text in _other_alerts(conn, analysis, settings):
        print(text)
        print()
    return 0


def _sync_meta(args, conn) -> None:
    """Tournament decks from Limitless (Phase 2). Trouble with this optional source never stops the daily run."""
    meta_settings = meta.load_meta_settings(args.config)
    if not meta_settings.enabled:
        return
    try:
        result = meta.sync(conn, limitless.LimitlessClient(), _today(), meta_settings)
    except Exception as error:  # noqa: BLE001 - optional data source, the run goes on without it
        print(f"Turnierdaten nicht geladen: {error}")
        return
    print(f"Turnierdaten: {result['new']} neue Turniere mit {result['decks']} Decks, {result['small']} kleine übersprungen"
          + (f", {result['waiting']} folgen beim nächsten Lauf." if result["waiting"] else "."))


def cmd_run(args) -> int:
    """Daily job: sync, analyse, write report, send alerts."""
    settings, watchlist, purchases, conn = _load(args)
    result = ingest.sync(conn, TcgCsvClient(), settings, watchlist, _today(), force=args.force)
    print("Sync übersprungen (keine neuen Daten)." if result.skipped else
          f"Sync: {result.prices_stored} Preise aus {result.groups} Sets, {result.requests} Abrufe.")
    _sync_meta(args, conn)
    analysis, prize_cards = _analyse_and_report(args, conn, settings, watchlist, purchases, refresh_rate=True)
    if analysis is None:
        return 1
    prize_alerts = _prize_alerts(conn, prize_cards, analysis, settings)
    prize_ids = {(c.product_id, c.sub_type) for c in prize_alerts}
    alerts = [(kind, ev) for kind, ev in engine.select_alerts(conn, analysis, settings)
              if (ev.card.product_id, ev.card.sub_type) not in prize_ids
              and not _dearer_in_europe(analysis, ev.card.product_id)]
    alerts = alerts[: max(0, settings.max_alerts_per_run - len(prize_alerts))]

    # Single signals are kept for the success check. The app only gets what is new under "Jetzt kaufen" (`_send_news`).
    prize_results = notify.deliver([notify.prize_alert_text(c, analysis.usd_to_eur) for c in prize_alerts], phone=False)
    for card, ok in zip(prize_alerts, prize_results):
        if ok:
            db.record_alert(conn, analysis.day, card.product_id, card.sub_type, "prize", card.stars,
                            card.market_usd or 0.0)
    conn.commit()
    results = notify.deliver([notify.alert_text(kind, ev, analysis.usd_to_eur) for kind, ev in alerts], phone=False)
    delivered = [alert for alert, ok in zip(alerts, results) if ok]
    engine.remember_alerts(conn, analysis.day, delivered)

    others = _other_alerts(conn, analysis, settings)
    other_results = [notify.deliver([text], phone=kind != "sealed")[0] for kind, *_, text in others]
    for (kind, product_id, sub_type, price, _), ok in zip(others, other_results):
        if ok:
            db.record_alert(conn, analysis.day, product_id, sub_type, kind, 0, price)
    conn.commit()
    print(f"Signale: {len(prize_alerts)} Preiskarten, {len(alerts)} aus Watchlist und Scanner, {len(others)} weitere.")
    _send_news(args, conn)
    return 0


def _send_news(args, conn) -> None:
    """One message per day at most: what is new under "Jetzt kaufen", from the same list as in the app."""
    if not notify.channels():
        print("Weder Push noch Telegram eingerichtet: keine Meldung zu neuen Kaufchancen.")
        return
    today, data = _today(), Path(args.displays_db).parent
    daily = _read_json(Path(args.reports) / "app-daily.json")
    releases = appdata.releases_payload(daily.get("releases_auto", []), plan.load_calendar(args.calendar), today)
    payload, _ = _app_plan(args, daily, _read_json(data / "app-displays.json"), releases,
                           _read_json(data / "app-offers.json"), today)
    fresh, seen = priority.news(payload, json.loads(db.get_meta(conn, "now_seen") or "{}"), today)
    if fresh and not notify.deliver([notify.news_text(fresh)])[0]:
        print(f"{len(fresh)} neue Kaufchancen nicht zugestellt: nächster Versuch beim nächsten Lauf.")
        return
    db.set_meta(conn, "now_seen", json.dumps(seen))
    conn.commit()
    print(f"Neu unter „Jetzt kaufen“ gemeldet: {len(fresh)}")


def cmd_backfill(args) -> int:
    try:
        import py7zr  # noqa: F401
    except ImportError:
        print("Für den Archiv-Import fehlt py7zr: pip install -r requirements-ml.txt")
        return 1
    settings, watchlist, _, conn = _load(args)
    if not db.all_products(conn):
        print("Erst einmal `python -m opsniper sync` ausführen, damit die Kartennamen bekannt sind.")
        return 1
    start = date.fromisoformat(args.start) if args.start else None
    end = date.fromisoformat(args.end) if args.end else None
    result = archive.backfill(conn, settings, watchlist, start=start, end=end, max_days=args.max_days)
    print(f"Archiv-Import: {result.days_imported} Tage, {result.rows} Preise, {result.days_missing} ohne Archiv, "
          f"{len(result.days_failed)} Fehler, {result.remaining} Tage noch offen.")
    if result.stopped:
        print(f"Archiv-Import pausiert: {result.stopped}.")
    return 0


def cmd_train(args) -> int:
    settings, _, _, conn = _load(args)
    if not model_lib.sklearn_available():
        print("Für das Training fehlt scikit-learn: pip install -r requirements-ml.txt")
        return 1
    m = settings.model
    series = features.load_series(conn, min_price=settings.scan_min_market_usd)
    rows = features.training_rows(series, settings.tier1_keywords, settings.scan_min_market_usd,
                                  horizon_days=m.horizon_days, label_up=m.label_up,
                                  meta_history=meta.MetaHistory.load(conn, meta.load_meta_settings(args.config)))
    try:
        challenger, metrics = model_lib.train(rows, m)
    except model_lib.NotEnoughData as error:
        message = f"<b>KI-Training übersprungen</b>\n{error}"
        print(message)
        if args.notify:
            notify.deliver([message])
        return 0
    champion = model_lib.load(m.path)
    promote, reason = model_lib.compare(challenger, champion, rows, m)
    if promote:
        model_lib.save(challenger, m.path)
    auc_text = f"{metrics['auc']:.3f}" if metrics.get("auc") is not None else "–"
    summary = (
        f"<b>KI-Training {'erfolgreich' if promote else 'ohne Wechsel'}</b>\n{reason}\n"
        f"Test {metrics['test_from']} bis {metrics['test_until']}: {metrics['rows']} Fälle, "
        f"AUC {auc_text}. Top 10 % der Signale: {pct(metrics['top10_hit_rate'])} gestiegen "
        f"(alle: {pct(metrics['base_rate'])}), Ø {pct(metrics['top10_avg_return'], signed=True)} "
        f"(alle: {pct(metrics['all_avg_return'], signed=True)})."
    )
    print(summary)
    if args.notify:
        notify.deliver([summary])
    return 0


def cmd_model_info(args) -> int:
    settings = load_settings(args.config)
    path = Path(settings.model.path).with_suffix(".json")
    if not path.exists():
        print("Noch kein Modell trainiert.")
        return 1
    print(json.dumps(json.loads(path.read_text(encoding="utf-8")), indent=2, ensure_ascii=False))
    return 0


def _cardmarket_refs(conn, settings, searches, today: str) -> dict:
    """Cardmarket reference prices per display; prints hints for names that are not found."""
    refs = {}
    for search in searches:
        if not (search.cardmarket or search.set_name):
            continue
        product = cardmarket.box_for(conn, search.cardmarket, search.set_name, search.name)
        if product is None:
            wanted = search.cardmarket or f"{search.set_name} Booster Box"
            hint = ", ".join(f'"{name}"' for name in cardmarket.suggestions(conn, wanted)) or "keine"
            print(f"{search.name}: Cardmarket-Produkt \"{wanted}\" (noch) nicht gefunden. Vorschläge: {hint}")
            continue
        ref = cardmarket.latest(conn, product["id_product"], today=today)
        if ref:
            refs[search.name] = ref
    return refs


def _summary(lines: list[str]) -> None:
    """Write a Markdown overview to the GitHub job summary when running in Actions."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def cmd_displays(args) -> int:
    """Display-Sniper: Cardmarket price guide as reference, eBay offers below it (official Browse API)."""
    settings, searches = displays.load(args.displays)
    conn = displays.connect(args.displays_db)
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    messages, deals, due = [], [], None

    if settings.cardmarket_enabled:
        try:
            result = cardmarket.sync(conn, cardmarket.CardmarketClient())
            if result.status == "new":
                print(f"Cardmarket-Preisliste vom {result.guide_day} geladen ({result.prices} Produkte).")
        except cardmarket.CardmarketError as error:
            print(f"{error} – nutze die zuletzt gespeicherten Cardmarket-Preise.")
        if args.load_only:  # early in the morning, for the daily run: no messages at night
            return 0
        due = cardmarket.radar_due(conn) if settings.cardmarket_radar else None
        if due:
            deals = cardmarket.radar(conn, due, settings.cardmarket_discount, settings.cardmarket_min_trend)
            messages += [notify.cardmarket_deal_text(deal) for deal in deals]
    refs = _cardmarket_refs(conn, settings, searches, today)

    hits, stats, calls = [], [], 0
    client = ebay.EbayClient.from_env(settings.marketplace) if searches else None
    if client is None and searches:
        print("EBAY_CLIENT_ID und EBAY_CLIENT_SECRET fehlen: nur Cardmarket-Radar. Anleitung in der README.")
    elif client is not None:
        def fetch(query, buying, max_price, sort):
            return client.search(query, buying, max_price, sort)
        try:
            hits, stats = displays.run(conn, settings, searches, fetch, refs=refs, read=client.item)
        except ebay.EbayError as error:
            print(error)
        calls = client.calls

    table = ["## Displays", "",
             "| Display | eBay-Median | Cardmarket-Trend | eBay gegen Cardmarket | Cardmarket günstigst | Kaufgrenze |",
             "|---|---|---|---|---|---|"]
    for item in stats:
        ref = item.ref
        trend = eur(ref.trend) if ref and ref.trend else "–"
        low = eur(ref.low) if ref and ref.low else "–"
        median = eur(item.median) if item.median else "–"
        line = eur(item.line) if item.line else "–"
        extra, diff = "", "–"
        if item.median and ref and ref.trend:
            gap = item.median - ref.trend
            diff = f"{'+' if gap >= 0 else '−'}{eur(abs(gap))}"
            extra = f", eBay {eur(abs(gap))} {'über' if gap >= 0 else 'unter'} Cardmarket"
        if item.line is None:
            extra += ", keine Kaufgrenze (Cardmarket-Preis fehlt, max_price_eur eintragen)"
        print(f"{item.search.name}: {item.listings} eBay-Angebote, eBay-Median {median}, Cardmarket-Trend {trend}, "
              f"Kaufgrenze {line}{extra}" + (" (Basislauf, noch keine Alerts)" if item.baseline else ""))
        table.append(f"| {item.search.name} | {median} | {trend} | {diff} | {low} | {line} |")
    if stats:
        _summary(table)

    for hit in hits:
        displays.store_hit(conn, hit, now)
    app_path = appdata.write(Path(args.displays_db).parent / "app-displays.json",
                             appdata.displays_payload(conn, settings, stats, refs, now=now, searches=searches))
    print(f"App-Daten: {app_path}")

    messages += [notify.display_alert_text(hit) for hit in hits]
    results = notify.deliver(messages)
    deal_results, hit_results = results[:len(deals)], results[len(deals):]
    for deal, ok in zip(deals, deal_results):
        if ok:
            cardmarket.remember(conn, deal)
    if due and all(deal_results):
        cardmarket.radar_done(conn, due)
    for hit, ok in zip(hits, hit_results):
        if ok:
            displays.remember(conn, hit, today)
    print(f"{len(deals)} Cardmarket-Alerts, {len(hits)} eBay-Alerts, {sum(results)} zugestellt, {calls} eBay-Abfragen.")
    return 0


def cmd_app_releases(args) -> int:
    """Merge the calendar with the automatically found releases for the phone app (runs when the app is built)."""
    daily = json.loads(Path(args.daily).read_text(encoding="utf-8")) if Path(args.daily).exists() else {}
    today = args.today or datetime.now(timezone.utc).date().isoformat()
    payload = appdata.releases_payload(daily.get("releases_auto", []), plan.load_calendar(args.calendar), today)
    appdata.write(args.out, payload)
    print(f"Releases: {len(payload['releases'])}, davon {sum(r['status'] == 'preorder' for r in payload['releases'])} "
          "zum Vorbestellen")
    return 0


def _app_plan(args, daily: dict, display_data: dict, releases: dict, offer_data: dict, today: str) -> tuple:
    """Priority and buying time for everything (plan, checked English prices): for the app and the daily message."""
    settings = priority.PrioritySettings.from_plan(plan.load_plan_settings(args.config))
    budget = purchases_app.load_budget(args.purchases_app)  # set in the app, wins over config.toml
    if budget is not None:
        settings.budget_month_eur = budget
    english = checks.English(checks.load(args.checks), offer_data, today)
    return priority.build(daily, display_data, releases, purchases_app.load(args.purchases_app), today, settings,
                          english), english


def cmd_app_plan(args) -> int:
    """Priority and buying time for everything in the app: "Jetzt kaufen" and "Unter Beobachtung"."""
    def read(path):
        p = Path(path)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    today = args.today or datetime.now(timezone.utc).date().isoformat()
    payload, english = _app_plan(args, read(args.daily), read(args.displays_json), read(args.releases),
                                 read(args.offers_json), today)
    appdata.write(args.out, payload)
    print(f"Plan: {len(payload['now'])} jetzt kaufen, {len(payload['watch'])} unter Beobachtung, "
          f"{len(payload['decisions'])} Einträge bewertet, {len(english.checks)} Englisch-Checks aus der App, "
          f"{sum(1 for r in english.raw.values() if r.get('price_eur'))} geprüfte eBay-Angebote")
    return 0


def _read_json(path: str) -> dict:
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def cmd_offers(args) -> int:
    """Offer check on eBay: cheapest English, complete offer and graded cards for the lists (`app-offers.json`)."""
    settings = offers.load_settings(args.config)
    client = ebay.EbayClient.from_env() if settings.enabled else None
    if client is None:
        print("EBAY_CLIENT_ID und EBAY_CLIENT_SECRET fehlen: kein automatischer Angebots-Check. Anleitung in der README.")
        return 0
    daily, index = _read_json(args.daily), _read_json(args.cards)
    if not daily.get("plans"):
        print("Noch keine Kartendaten: erst den täglichen Lauf starten.")
        return 0
    try:
        client.login()
    except ebay.EbayError as error:
        print(error)
        return 1
    state = offers.load_state(args.state)
    payload = offers.run(client, daily, index, state, settings)
    texts = offers.messages(payload, daily, state, settings)
    results = notify.deliver(texts) if texts else []
    offers.save_state(args.state, state)
    appdata.write(args.out, payload)
    stats = payload["stats"]
    print(f"Angebots-Check: {stats['checked']} Karten und Produkte geprüft, {stats['found']} mit gutem englischen Angebot, "
          f"{len(payload['graded'])} gegradete Angebote, {len(texts)} neue Meldungen ({sum(results)} zugestellt), "
          f"{stats['calls']} eBay-Abfragen." + (" eBay-Limit erreicht, der Rest folgt beim nächsten Lauf." if stats["limit"] else ""))
    for text in stats["errors"]:
        print(f"  {text}")
    return 0


def cmd_test_push(args) -> int:
    """Test message to every phone with push messages switched on in the app."""
    notifier = notify.WebPushNotifier.from_env()
    if notifier is None:
        print("Push nicht eingerichtet: Secret WEBPUSH_PRIVATE_KEY fehlt oder noch kein Handy in der App aktiviert "
              "(Repository-Variable PUSH_SUBSCRIPTIONS).")
        return 1
    ok = notifier.send("<b>OP Sniper: Test</b>\nPush-Nachrichten kommen an. So sehen Kaufchancen auf dem Handy aus.")
    print(f"Push an {len(notifier.subscriptions)} Gerät(e): {'gesendet' if ok else 'fehlgeschlagen'}")
    return 0 if ok else 1


def cmd_preorders(args) -> int:
    """Pre-order watcher: shop pages from calendar.toml and the release list, push message as soon as one opens."""
    today = args.today or datetime.now(timezone.utc).date().isoformat()
    calendar = plan.load_calendar(args.calendar)
    daily_path = Path(args.daily)
    try:
        daily = json.loads(daily_path.read_text(encoding="utf-8")) if daily_path.exists() else {}
    except ValueError:
        daily = {}
    releases = plan.merge_releases(daily.get("releases_auto", []), calendar, today)
    state = preorders.load_state(args.state)
    report = preorders.check(calendar, releases, state, today=today)
    results = notify.deliver(report.messages) if report.messages else []
    Path(args.state).parent.mkdir(parents=True, exist_ok=True)
    preorders.save_state(args.state, state)
    pages = state["pages"]
    open_pages = sum(1 for v in pages.values() if v.get("status") == "open")
    if report.baseline:
        print(f"Erster Lauf: {report.checked} Shop-Seiten und {len(releases)} Releases als Ausgangsstand gespeichert.")
    else:
        print(f"Vorbestellungen: {report.checked} Shop-Seiten geprüft ({open_pages} bestellbar), "
              f"{len(report.messages)} neue Meldungen.")
    for url, v in sorted(pages.items()):
        print(f"  {v.get('status', '?'):8} {url}" + (f"  ({v['last_error']})" if v.get("last_error") else ""))
    return 0 if all(results) else 1


def cmd_notify_text(args) -> int:
    """Send any text as push message and/or Telegram message (used by scripts/notify_failure.sh)."""
    results = notify.deliver([args.text])
    return 0 if all(results) else 1


def cmd_push_keys(args) -> int:
    """New VAPID key pair for push messages: public key into config.toml, private key into the GitHub secret."""
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
    private = b64(key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    public = b64(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    print("Neues Schlüsselpaar für Push-Nachrichten. Im Repository unter Settings › Secrets and variables › Actions:")
    print()
    print("1. Tab „Variables“ › New repository variable")
    print("   Name:  WEBPUSH_PUBLIC_KEY")
    print("   Wert: ", public)
    print()
    print("2. Tab „Secrets“ › New repository secret (geheim halten, nirgends sonst speichern)")
    print("   Name:  WEBPUSH_PRIVATE_KEY")
    print("   Wert: ", private)
    print()
    print("Danach in der App Push (neu) einschalten. Ein neues Schlüsselpaar macht alte Abos ungültig.")
    return 0


def cmd_app_config(args) -> int:
    """Small settings file for the app: public push key and which optional parts are set up."""
    data = tomllib.loads(Path(args.config).read_text(encoding="utf-8")) if Path(args.config).exists() else {}
    push = data.get("push", {})
    key = os.environ.get("WEBPUSH_PUBLIC_KEY", "").strip() or push.get("public_key") or None  # variable wins
    ready = {name: os.environ.get(var, "").strip().lower() == "true" for name, var in
             (("ebay", "EBAY_READY"), ("push", "PUSH_READY"))}  # only whether the secrets exist, never their content
    appdata.write(args.out, {"push_public_key": key, "setup": {**ready, "push": ready["push"] and bool(key)}})
    print(f"App-Einstellungen: {args.out}")
    return 0


def cmd_cm_search(args) -> int:
    """Find the exact Cardmarket product name for displays.toml."""
    conn = displays.connect(args.displays_db)
    rows = cardmarket.search(conn, args.text)
    if not rows:
        print("Nichts gefunden. Erst `python -m opsniper displays` laufen lassen, damit die Cardmarket-Liste geladen ist.")
        return 1
    for row in rows:
        print(f"{row['name']}  [{row['category']}]  günstigst {eur(row['low']) if row['low'] else '–'}, "
              f"Trend {eur(row['trend']) if row['trend'] else '–'}")
    print('\nIn displays.toml beim Display eintragen: cardmarket = "<Name>"')
    return 0


def cmd_search(args) -> int:
    conn = db.connect(args.db)
    rows = db.search_products(conn, args.text, limit=args.limit)
    if not rows:
        print("Nichts gefunden. Läuft der Sync schon? Sonst anders suchen (Name, Nummer oder Set).")
        return 1
    print(f"{'product_id':>10}  {'Nummer':<10} {'Markt':>10}  Name  [Set]")
    for row in rows:
        print(f"{row['product_id']:>10}  {(row['number'] or ''):<10} {usd(row['market']):>10}  "
              f"{row['name']}  [{row['group_name']}]")
    print("\nIn watchlist.toml eintragen, z. B.:\n[[card]]\nname = \"...\"\nproduct_id = <ID>\ntarget_eur = <Zielpreis>")
    return 0


def cmd_backtest(args) -> int:
    settings = load_settings(args.config)
    conn = db.connect(args.db)
    result = backtest.run(conn, settings, horizon_days=args.horizon)
    if result.days_tested == 0:
        print(f"Zu wenig Daten: Für einen Backtest braucht es mindestens {args.horizon + 14} Tage Preise.")
        return 1
    print(f"{result.days_tested} Tage getestet, {result.signals} Scanner-Signale (feste Punkte, ohne KI).")
    print(f"{'Score':<8} {'Signale':>8} {'Ø Rendite':>10} {'gestiegen':>10}")
    for bucket, count, avg, share_up in result.rows:
        print(f"{bucket:<8} {count:>8} {pct(avg, signed=True):>10} {pct(share_up):>10}")
    return 0


def cmd_test_telegram(args) -> int:
    notifier = notify.TelegramNotifier.from_env()
    if notifier is None:
        print("TELEGRAM_BOT_TOKEN und TELEGRAM_CHAT_ID sind nicht gesetzt.")
        return 1
    ok = notifier.send("<b>One Piece Sniper</b>\nTelegram ist eingerichtet. Ab jetzt kommen hier deine Kaufchancen an.")
    print("Testnachricht gesendet." if ok else "Senden fehlgeschlagen. Token und Chat-ID prüfen.")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opsniper", description="One Piece TCG Sniper: Preise, Signale, Alerts")
    parser.add_argument("--db", default="data/opsniper.sqlite")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--watchlist", default="watchlist.toml")
    parser.add_argument("--wishlist", default="wishlist.json", help="Must-have/Nice-to-have aus der App")
    parser.add_argument("--purchases", default="purchases.toml")
    parser.add_argument("--purchases-app", dest="purchases_app", default="purchases-app.json",
                        help="Käufe aus der App (Knopf „Gekauft“)")
    parser.add_argument("--checks", default="cm-check.json", help="Geprüfte englische Preise aus der App (Englisch-Check)")
    parser.add_argument("--prize-cards", dest="prize_cards", default="prize_cards.toml")
    parser.add_argument("--displays", default="displays.toml")
    parser.add_argument("--calendar", default="calendar.toml")
    parser.add_argument("--displays-db", dest="displays_db", default="data/displays.sqlite")
    parser.add_argument("--reports", default="reports")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="Täglicher Lauf: Sync, Analyse, Bericht, Alerts")
    p.add_argument("--force", action="store_true", help="Auch synchronisieren, wenn TCGCSV nichts Neues meldet")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("sync", help="Nur Preise laden")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_sync)
    p = sub.add_parser("scan", help="Analyse und Bericht ohne Versand")
    p.set_defaults(func=cmd_scan)
    p = sub.add_parser("backfill", help="Preis-Historie aus dem TCGCSV-Archiv nachladen (einmalig)")
    p.add_argument("--max-days", type=int, default=100, help="Höchstens so viele Tage pro Lauf")
    p.add_argument("--start", help="Frühester Tag, Standard 2024-02-08")
    p.add_argument("--end", help="Spätester Tag, Standard gestern")
    p.set_defaults(func=cmd_backfill)
    p = sub.add_parser("train", help="KI-Modell trainieren, testen und nur bei Verbesserung übernehmen")
    p.add_argument("--notify", action="store_true", help="Ergebnis per Telegram senden")
    p.set_defaults(func=cmd_train)
    p = sub.add_parser("model-info", help="Kennzahlen des aktiven KI-Modells anzeigen")
    p.set_defaults(func=cmd_model_info)
    p = sub.add_parser("displays", help="Display-Sniper: eBay nach Displays unter Marktpreis durchsuchen")
    p.add_argument("--load-only", action="store_true", help="nur die Cardmarket-Preisliste laden, ohne Meldungen")
    p.set_defaults(func=cmd_displays)
    p = sub.add_parser("app-releases", help="Kalender und gefundene Releases für die App zusammenführen")
    p.add_argument("--daily", default="_site/data/daily.json")
    p.add_argument("--out", default="_site/data/releases.json")
    p.add_argument("--today", default=None)
    p.set_defaults(func=cmd_app_releases)
    p = sub.add_parser("app-plan", help="Priorität und Kaufzeitpunkt für die App (Jetzt kaufen, Beobachtung)")
    p.add_argument("--daily", default="_site/data/daily.json")
    p.add_argument("--displays-json", dest="displays_json", default="_site/data/displays.json")
    p.add_argument("--releases", default="_site/data/releases.json")
    p.add_argument("--offers-json", dest="offers_json", default="_site/data/offers.json")
    p.add_argument("--out", default="_site/data/plan.json")
    p.add_argument("--today", default=None)
    p.set_defaults(func=cmd_app_plan)
    p = sub.add_parser("offers", help="Angebots-Check: englische, vollständige und gegradete Angebote auf eBay")
    p.add_argument("--daily", default="data/app-daily.json")
    p.add_argument("--cards", default="data/app-cards.json")
    p.add_argument("--state", default="data/offers-state.json")
    p.add_argument("--out", default="data/app-offers.json")
    p.set_defaults(func=cmd_offers)
    p = sub.add_parser("preorders", help="Vorbestellungs-Wächter: Shop-Seiten und Releases, Push sobald etwas öffnet")
    p.add_argument("--daily", default="data/app-daily.json")
    p.add_argument("--state", default="data/preorders-state.json")
    p.add_argument("--today")
    p.set_defaults(func=cmd_preorders)
    p = sub.add_parser("cm-search", help="Cardmarket-Produktnamen für displays.toml finden")
    p.add_argument("text")
    p.set_defaults(func=cmd_cm_search)
    p = sub.add_parser("search", help="Karte suchen, um ihre product_id zu finden")
    p.add_argument("text")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(func=cmd_search)
    p = sub.add_parser("backtest", help="Prüfen, ob die festen Scanner-Signale sich gelohnt hätten")
    p.add_argument("--horizon", type=int, default=30)
    p.set_defaults(func=cmd_backtest)
    p = sub.add_parser("test-telegram", help="Testnachricht an Telegram senden")
    p.set_defaults(func=cmd_test_telegram)
    p = sub.add_parser("test-push", help="Test-Push an alle Handys senden, die Push in der App aktiviert haben")
    p.set_defaults(func=cmd_test_push)
    p = sub.add_parser("notify-text", help="Beliebigen Text als Push und/oder Telegram senden")
    p.add_argument("text")
    p.set_defaults(func=cmd_notify_text)
    p = sub.add_parser("push-keys", help="Neues Schlüsselpaar für Push-Nachrichten erzeugen")
    p.set_defaults(func=cmd_push_keys)
    p = sub.add_parser("app-config", help="Einstellungen für die App schreiben (öffentlicher Push-Schlüssel)")
    p.add_argument("--out", default="_site/data/config.json")
    p.set_defaults(func=cmd_app_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

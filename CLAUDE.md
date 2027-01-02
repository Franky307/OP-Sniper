# One Piece Sniper – Projektanweisungen für Claude Code

## Worum es geht

Private App von Franky (Fachinformatiker Anwendungsentwicklung). Ziel: wertvolle **englische** One-Piece-TCG-Karten
(Turnier-Preiskarten, Premium-Promos, Manga-/Comic-Parallels) möglichst günstig kaufen, bevor sie teurer werden.
Die App meldet Kaufchancen per Telegram; gekauft wird von Hand, meist auf Cardmarket. Sie soll mit der Zeit
messbar besser werden: ein Lernmodell, das sich nur bei nachgewiesener Verbesserung ändert, und eine Erfolgskontrolle.

Benutzer-Texte (Alerts, Bericht, CLI-Ausgaben, README) sind **Deutsch**. Code, Kommentare und Bezeichner sind Englisch.

## Strategie, die der Code abbildet (Rangfolge, sicherste zuerst)

1. Echte Knappheit, die Bandai nicht nachdruckt: Turnier-Preiskarten, Erstdrucke, Manga-/Comic-Parallels beliebter Charaktere.
2. Premium-Produkte nur zum Originalpreis, nie über UVP vorbestellen.
3. Chase-Karten neuer Sets nicht zum Release kaufen, sondern mit Zielpreis.
4. Nie in einen Preissprung kaufen, dessen Ursache unbekannt ist (Aufkauf-Spikes fallen oft zurück).
5. Angekündigter Reprint = Kaufstopp.

Der Kauf-Score in `opsniper/signals.py` setzt das in Punkte um. Das KI-Modell gibt höchstens ±15 Punkte dazu;
die festen Regeln bleiben die wichtigste Absicherung und dürfen vom Modell nicht ausgehebelt werden
(Spike-Abzug und Reprint-Stopp gelten immer).

## Architektur

```
TCGCSV täglich ──► ingest.py ─┐
TCGCSV-Archiv ───► archive.py ─┴─► SQLite (data/opsniper.sqlite)
                                        │
                     features.py ──► model.py (Training, Test, Champion/Challenger)
                                        │
config.toml, watchlist.toml ──► engine.py + signals.py (Kauf-Score inkl. Modell)
purchases.toml ──► outcomes.py (Alert-Ergebnisse, eigene Käufe)
                                        │
                 notify.py (Telegram) · report.py (Bericht) · backtest.py (feste Punkte)
```

- `tcgcsv.py` – Client für tcgcsv.com, One Piece = Kategorie 68.
- `ingest.py` – täglicher Sync. Produkte nur neu laden, wenn sich `modifiedOn` der Gruppe ändert.
- `archive.py` – Import der Tagesarchive ab 2024-02-08 (7z, PPMd, py7zr). Jeder Tag steht danach in
  `archive_days` und wird nie erneut geladen. 3 s Pause zwischen Dateien; bei HTTP 429/503 oder 3 Fehlern in Folge
  sofort aufhören (`RateLimited`). Der tägliche Lauf lädt 40 Tage pro Lauf nach (newest first).
- `features.py` – **eine** Funktion `compute` für Training und Vorhersage. Nie eine zweite Variante bauen.
- `model.py` – HistGradientBoosting; Walk-forward-Test mit Sperrzeit (`horizon_days`) zwischen Training und Test;
  Übernahme nur, wenn der Herausforderer auf Daten nach dem Stichtag des Champions mindestens gleich gut ist und
  `min_auc` erreicht. Ändert sich `FEATURES`, lädt das alte Modell nicht mehr: dann `train` ausführen. `calibrate`
  korrigiert die Wahrscheinlichkeiten am Testzeitraum (roh etwa doppelt so hoch wie echt); `high_prob`/`low_prob` gelten für
  die korrigierten Werte. scikit-learn ist in `requirements-ml.txt` festgelegt, weil das gespeicherte Modell an der Version
  hängt: nach einer Änderung neu trainieren. Für den monatlichen Vergleich lernt das neue Rezept nur mit dem Wissen des
  alten Modells (bis zu dessen Stichtag); ist es dann mindestens gleich gut (`SAME_AUC`), kommt das Modell mit den neuesten
  Daten. Vorher trat ein fünf Monate älterer Stand an und verlor immer.
- `engine.py` – Watchlist-Abgleich, Scanner, Modell-Wahrscheinlichkeiten, Alert-Auswahl mit Wiederholungssperre.
- `prize.py` – Preiskarten-Radar: Katalog `prize_cards.toml` plus automatische Erkennung am Namen; Sterne nach
  Platzierung, Charakter, Nachschub (`reissued`) und Handel; Phase nach Wochen seit erster Notierung; Kaufsignal
  mit sternabhängigem Mindestabschlag; eBay- und Cardmarket-Links. `missing` sagt für Katalogkarten ohne Preis, warum:
  kein Angebot (mit letztem Angebotspreis) oder noch nicht bei TCGplayer gelistet (mit ähnlichen Einträgen). Regeln wie im Strategie-Dokument, Tab
  „Preiskarten ab Top 64“; bei Änderungen beide gleich halten.
- `products.py` – Produkt-Radar: Inhaltswert von Collections (Kartennamen mit Produkt in Klammern) gegen UVP,
  Erkennung neuer Produkte, Sealed-Produkte gegen Startpreis (Preis der ersten Woche) und 30-Tage-Median.
- `ebay.py` – Client für die offizielle eBay Browse API (App-Token per Client Credentials, Marktplatz EBAY_DE):
  `search` (neue Produkte), `search_cards` (Kategorie 183454, Zustand 4000 ungegradet / 2750 gegradet, EU, Versand nach
  DE), `item` (getItem: Beschreibung, Artikelmerkmale, Grading-Felder). HTTP 429 = `EbayLimit`, Lauf hört auf.
- `offertext.py` + `offer_rules.json` – was ein Angebotstext sagt: Sprache, fehlende Teile, geöffnet, Proxy, beschädigt,
  Grading (Anbieter, Note, Black Label/Pristine). **Dieselbe Regeldatei nutzt die App** (`app/offertext.js`, kopiert als
  `data/offer-rules.json`); beide Programme laufen über dieselben Fälle (`tests/offer_cases.json`,
  `tests/offertext_check.js` mit Node). Regeln nur in der JSON ändern, nur Muster, die Python und JavaScript gleich
  verstehen (ASCII, kein Lookbehind), und immer Fälle ergänzen. `item_verdict` bewertet ein ganzes eBay-Angebot.
- `offers.py` – Angebots-Check auf eBay (`offers.yml`, dreimal täglich): je Karte der Listen und je Must-have-Premium-
  Produkt das günstigste sicher englische, vollständige Angebot, dazu gegradete Karten je Anbieter und Note.
  `assign` ordnet einen Titel über Versionswörter der richtigen Karte zu; nicht eindeutig = kein Treffer (lieber ein
  Angebot verpassen als eine falsche Version melden). Ergebnis `app-offers.json`, Merkliste `offers-state.json`
  (Angebotsnummer, Prüfergebnis, keine Verkäuferdaten). eBay-Daten nie ins KI-Modell.
- `checks.py` – geprüfte englische Preise über die berechneten legen: Englisch-Check aus der App (`cm-check.json`, von
  der App über die GitHub-API geschrieben, gilt 7 Tage) und `app-offers.json`. Läuft beim App-Bau in `priority.collect`;
  dieselbe Regel in der App (`englishOf`, `actionFor`, `gradedTarget`), damit ein Check sofort zählt. Auch die täglichen
  Alerts beachten den Check (`cli._dearer_in_europe`).
- `cardmarket.py` – öffentliche Cardmarket-Dateien (Spiel 18): `products_nonsingles_18.json` und
  `price_guide_18.json` von downloads.s3.cardmarket.com. Höchstens einmal am Tag laden (bei unveränderter Datei
  frühestens nach 2 Stunden erneut), nur Nicht-Einzelkarten speichern. `low` = günstigstes Angebot ohne Versand,
  `trend`. Radar für englische Booster Boxes (ohne „Asia Region Legal“, „Non-English“, Cases, Sleeved).
- `displays.py` – Display-Sniper: Referenz ist Cardmarket (eBay liegt meist 50–100 € darüber). Kaufgrenze =
  min(Trend × (1 − discount), günstigstes Cardmarket-Angebot + Versand, max_price_eur); der eBay-Median ist nur
  Notlösung für Displays ohne `cardmarket`-Eintrag. Cardmarket-Box eines Displays: `cardmarket.box_for` (genauer
  Name, Set-Name, sonst Code wie „OP19 Booster Box“). Alle übrigen englischen Boxen (`cardmarket.other_boxes`) werden
  im täglichen Lauf zu Nice-to-have-Displays (`plan.other_display_plans`: TCGplayer-Set über `_set_group`, Name
  „OP-02 Paramount War“, `tier = "nice"`, Kaufpreis Trend × 0,85, nur Cardmarket, kein eBay). Alerts für neue Angebote unter Grenze, bald endende Auktionen und Preisvorschläge nahe der Grenze;
  Warnzeichen (Sprache, Packzahl, Verkäufer, Nicht-EU, auffällig billig). Eigene kleine Datenbank
  `data/displays.sqlite` (nur Angebotsnummer, Preis, Datum – keine Verkäuferdaten, wegen der eBay-Befreiung von
  den Kontolöschungs-Benachrichtigungen). Erster Lauf je Display ist ein Basislauf ohne Alerts.
- `appdata.py` – Daten für die Handy-App: `reports/app-daily.json` und `reports/app-cards.json` (täglicher Lauf) und
  `data/app-displays.json` (Display-Sniper), als Release-Assets gespeichert. Feed nach Priorität: 0 Verkaufen, 1 Turnierkarten, 2 Premium zum UVP,
  3 Watchlist/Chase, 5 Displays/Sealed; Preissprünge nur als Warnung. Jede Karte nur einmal im Feed.
- `app/` – statische Handy-App (PWA: `index.html`, `manifest.webmanifest`, `sw.js`, Icons, `fonts/` mit eigenen
  Schriften statt Google Fonts). `scripts/build_app.sh` und `app.yml` bauen sie nach jedem täglichen Lauf und Display-Lauf,
  `scripts/smoke_app.js` (Playwright) klickt sie hell und dunkel durch, erst dann geht sie auf GitHub Pages.
  Zeilen-Aufbau in `row()`: Kategorie mit Rang, Titel und Preis, `status` (Empfehlung, Kaufpreis), `meta` (ruhige Fakten).
  Aufbau seit 0.18: Tabs Heute (`renderPlan`, Kauffenster ≤ 14 Tage) | Sammlung (`renderCollection`: Must-have,
  Nice-to-have, Besitz; feste Bereiche `SECTIONS`, aufklappbar, Zustand in localStorage) | Kalender (`renderCalendar`)
  | Markt (nur Analyse) | Suche (mit Schnäppchen-Suchen). `allItems()` gibt jedem Eintrag `section` und `place`
  (`calendar`, solange `upcoming`, sonst `collection`): jedes Produkt hat genau einen Platz. Status nur als Farbe
  (`ACTION_CLS`). Displays übernehmen alle Releases ihres Sets (`releasesFor`, gleiche Regel in
  `priority.releases_for`). App-Symbol seit 0.20: Frankys eigenes Bild (28.12.2026) als PNG in allen Größen (`icon-96`
  für die Kopfzeile, `icon-maskable-512` ohne Goldrahmen, weil Android selbst zuschneidet); `badge-96.png` ist das
  einfarbige Steuerrad für die Statusleiste. Neue Icons immer unter neuer Adresse (`?v=…` im Manifest
  und beim `apple-touch-icon`): Chrome auf Android tauscht das Symbol nur, wenn sich das `icons`-Feld ändert.
  Warnung bei alten Daten (`staleNotices`). Nach Änderungen `APP_VERSION` und den Cache-Namen in `sw.js` erhöhen.
- Grading-Check der App (seit 0.21, reines JavaScript ohne Bibliotheken, nichts wird hochgeladen):
  - `app/cardscan.js` (`CardScan`): Bildauswertung auf `{width, height, data}`, läuft auch in Node. `findCard` (Untergrund
    als Ebene, Maske, dann `refine`: äußerste klare Kante je Seite in acht Teilen, Schatten über `darker`/`shadowBetween`
    abgetrennt, Format über ein Kameramodell geprüft), `snap` (von Hand gesetzte Ecken), `findFrame` (`borderEnd`: wo
    endet der einfarbige Rand; `frameLines`: gedruckte Linie), `centering`, `wear`/`wearLevels` (helle Stellen an Ecken
    und Kanten), Ansichten `borderView`, `edgeView`, `crop`, `contrastView`. Lieber `ok: false` (dann setzt Franky die
    Ecken) als ein falscher Umriss. Einheit nach dem Geradeziehen: Millimeter auf der Karte (63 × 88).
  - `app/grading.js` (`Grading`): Regeln von PSA, BGS (Teilnoten, Endnote, Black Label), CGC, PSA-Preise in Europa und der
    Rechner `worth`. Quellen im Kopf der Datei; bei neuen Preisen oder Regeln dort, in der README und im Test ändern.
  - `app/grader.js` (`Grader`): Oberfläche als Vollbild über der App (vier Schritte), nutzt die Helfer aus `index.html`.
    Gemerkte Ergebnisse nur als Werte in localStorage `opsniper.grader.v1`.
  - Tests: `tests/test_grader.py` startet `tests/grading_check.js` und `tests/cardscan_check.js` mit Node (gezeichnete
    Fotos mit bekannter Zentrierung); der App-Test geht den ganzen Ablauf mit einem gezeichneten Foto durch.
- `match.py` – TCGplayer ↔ Cardmarket: Karten über den Code („Name (Code)“), Version nach Preisnähe mit Angabe der
  Sicherheit; Produkte über normalisierte Wortmengen. **Seit 0.18 keine Cardmarket-Preise für Einzelkarten in
  Rechnungen:** die Preisliste mischt alle Sprachen (gemessen: Median 0,71 × englischer Preis). `cardmarket_card`
  liefert `low_eur`/`trend_eur` = None und nur `low_all_languages`/`trend_all_languages` als Info; Kaufpreis,
  Empfehlung, Potenzial und Priorität rechnen mit TCGplayer (nur Englisch). Einzige Ausnahme seit 0.20: `english_now`
  nimmt bei sicherer Zuordnung `floor_eur` (günstigstes Angebot aller Sprachen) als Untergrenze, weil keine englische
  Karte billiger sein kann (`FLOOR_SOURCE` „Cardmarket, mindestens“). Bei Produkten trennt Cardmarket die
  Sprachen im Namen (`cardmarket.is_english`).
- `plan.py` – Franky's Must-have-Regeln (seit 0.12): aktuelle Turnierkarten (`is_current`: Saison/Jahr/Set in den
  letzten `current_months`, `prize.event_date`) mit Platzierung aus `must_placements` (Top 64 bis Champion, 2./3. Platz,
  Finalist, Sieger, ohne Teilnehmerkarten), Premium- und Jubiläums-Produkte (`is_premium`), Displays aus `displays.toml`
  (`display_plans`: Set über den Code, Box, Release, Bild), Watchlist `tier1`. Alles andere ist Nice-to-have: ältere
  Turnierkarten, Chase-Karten unter Marktpreis (`chase_tier`), besondere Artworks (`art_cards`, `art_max`), übrige
  Promos und Watchlist. `analyse_plans` setzt Empfehlung, Kaufpreis (`target_eur`), Status und Potenzial aus `market.py`.
  Jeder Eintrag hat `timing` (Kaufzeitpunkt: Turnierkarten nach Ausgabe-Phase, Karten und Displays neuer Sets
  3–8 Wochen nach Release, neue Produkte zum UVP vorbestellen) und den Tiefstwert der letzten 90 Tage.
  Score für Käufe: Basis + Sterne + Abschlag + Wert der Karte (`_value_bonus`). Kauf, wenn günstigstes Angebot ≤ Marktpreis × (1 − `below_market`, Standard 0,10). Jeder Eintrag
  hat `score` (0–100); die App sortiert alles danach. Promo-Sets (Cardmarket 1628) mit Score; `auto_releases` findet
  neue Produkte bei TCGplayer (Presale, Datum, Bild) und Cardmarket (neue Listungen); `merge_releases` verbindet sie
  mit `calendar.toml` (Vorbestellstart, Shops) – das passiert beim App-Bau (`app-releases`), damit Kalender-Änderungen
  sofort sichtbar sind.
- Cardmarket-Einzelkarten: `cm_singles` (nur letzter Stand, kein Verlauf) im Display-DB; der tägliche Lauf liest sie
  nur (restore-displays, read-only). Cardmarket-Links suchen immer nach dem Kartencode.
- `limitless.py` + `meta.py` – Turnier-Meta (Phase 2): Limitless-API (Spiel „OP“), täglich höchstens 40 neue
  beendete Turniere ab 16 Spielern (`[meta]` in config.toml). Gespeichert nur Platzierung und Deck (`lt_tournaments`,
  `lt_decks`), keine Spielernamen. `leader_report`: Anteil je Leader im Top Cut (beste 25 %, mindestens Top 8),
  14 Tage gegen die 28 davor, nur Turniere vor dem Bewertungstag; „im Aufwind“ ab 1,5-fachem Anteil und 3 %.
  Aufwind-Leader setzen `Settings.meta_rising_numbers` → +10 im Kauf-Score für Karten mit der Leader-Nummer.
  Fehler der Quelle stoppen den täglichen Lauf nie. App: Markt › Turnier-Meta.
- `priority.py` – Priorität und Kaufzeitpunkt für alles (seit 0.15), läuft beim App-Bau (`app-plan` → `plan.json`) auf
  daily.json, displays.json, releases.json und den Käufen. Grundwert nach Frankys Reihenfolge (Turnierkarten in der
  Kaufphase 80, Premium 68 + 8 Anniversary, eigene Must-haves 64, stark gefallen 56, Displays 44, Rest 30) plus
  Zu- und Abschläge (Preis gegen Kaufpreis, Abschlag zum üblichen Preis, Sterne, Potenzial, Wert, Dringlichkeit).
  `now` = Kaufpreis erreicht oder echte EU-Vorbestellung, Fenster in `now_days`; höchstens `now_max`, mit
  Monatsbudget nur, was passt. `watch` nach Kaufdatum, Must vor Nice, Priorität. Jede Entscheidung hat `reasons`.
  Must-have-Regel Turnierkarten (`plan.prize_tier`, `event_size`): große Turniere Top 64 bis Champion, kleine nur
  Sieger; besondere Promos (P-…) ab `promo_must_eur` Must-have (`special_promos`).
- `purchases_app.py` – Käufe aus der App (Knopf „Gekauft“, `purchases-app.json`, auch `budget_month_eur`), fließen in
  den täglichen Lauf (Wert, Verkaufssignale) und in `plan.json` (gekauft = aus den Listen, Monatsbudget).
- `market.py` – Marktanalyse: Kennzahlen je Produkt aus 90 Tagen TCGplayer (Trend 7/30/90, Unterstützung = 20-%-Quantil,
  Hoch/Tief, Schwankung, Wochenpreise fürs Diagramm), Marktindex je Bereich (`market_index`), Potenzial 0–100
  (`potential`), Empfehlung mit Kaufpreis (`recommend`; Niveau von Cardmarket, Form der Kurve von TCGplayer; nicht ins
  fallende Messer; auffällig billig = prüfen; kein aktueller Preis = beobachten). Tägliche Tabellen `market_index`,
  `recommendations`, `cm_history`; `evaluate` (Kursentwicklung 30 Tage nach Empfehlung), `curve_after`/`insights`
  (Preisverlauf nach erster Notierung bzw. Set-Release), `movers`.
- `wishlist.py` – Frankys Auswahl aus der App (`wishlist.json`, schreibt die App über die GitHub-API mit seinem
  Token): Must-have = Watchlist `tier1`, Nice-to-have = Watchlist; die Wahl verschiebt auch Turnier- und Chase-Karten
  (`overrides`). Kaputte Datei = keine Auswahl, der Lauf darf nicht abbrechen.
- `cardindex.py` – Suchindex aller Einzelkarten für die App (`app-cards.json`, kompakte Zeilen, Bild-URL aus der Id).
- `outcomes.py` – zusätzlich Verkaufssignale für eigene Käufe (Spike, Verdopplung, Hinweis auf Ein-Jahres-Frist).
- `notify.py` – Meldungen gehen an alle eingerichteten Kanäle: Web Push in die App (`WebPushNotifier`, pywebpush,
  VAPID: öffentlicher Schlüssel in der Repository-Variable `WEBPUSH_PUBLIC_KEY` (oder `[push] public_key`), privater nur im Secret `WEBPUSH_PRIVATE_KEY`; Franky erzeugt das Paar selbst mit `push-keys`, Abos
  der Handys in der Repository-Variable `PUSH_SUBSCRIPTIONS`, geschrieben von der App mit dem Token) und/oder
  Telegram. `push_payload` macht aus dem Alert-HTML Titel, Text und Link (Tippen öffnet das Angebot).
  **Keine Flut:** Die App bekommt vom täglichen Lauf höchstens eine Sammelmeldung (`cli._send_news`, `priority.news`: neu unter
  „Jetzt kaufen“ seit 14 Tagen, eigene Must-haves zuerst, Merker `now_seen` in `meta`, nur nach erfolgreichem Versand
  gesetzt). Die Einzelsignale (Preiskarten, Scanner, Sealed) laufen mit `deliver(…, phone=False)` nur an Telegram oder ins
  Protokoll und bleiben für die Erfolgskontrolle gespeichert. Mehr als `MAX_SINGLE` Meldungen in einem Lauf werden eine.
  **Push-Abo nur verschlüsselt speichern** (`app/pushseal.js` und `notify.unseal`, seit 0.26): Protokolle eines öffentlichen
  Repositorys zeigen Repository-Variablen im Klartext. Absender (`PUSH_SUBJECT`) nur als Adresse ohne Pfad.
  Seit 0.22 erzeugt auch die App das Paar (`makeKeys`, gleiches Format): öffentlicher Teil per Token in die Variable, geheimer
  nur über die Zwischenablage ins Secret, nie speichern.
  Service Worker `app/sw.js` zeigt die Mitteilung. Befehle `test-push`, `notify-text`, `push-keys`, `app-config`;
  Workflow `push-test.yml`.
- `preorders.py` – Vorbestellungs-Wächter (Workflow `preorders.yml`, alle 10 Minuten rund um die Uhr, Stand im
  Release-Asset `preorders-state.json`): liest die Shop-Produktseiten aus `calendar.toml` (`[[entry.watch]]`, gepflegt
  von der Kalender-Aufgabe), erkennt „bestellbar“ an schema.org `offers.availability`, bei Shopify an
  `/products/<name>.js` (`available`), sonst an Schaltflächen-Wörtern (dann nur bei einer Änderung gegenüber dem
  letzten Lauf). Ein „Benachrichtige mich“-Formular (`NOTICE_WORDS`, ganze Sätze) schlägt die schema.org-Daten, weil
  Comicplanet, KTCards und Card-Corner dort immer „bestellbar“ zeigen (teils von ähnlichen Artikeln); Preis = erster
  Preis der Seite. Meldet per `notify.deliver` (Push und Telegram): Seite wird bestellbar, neuer Shop unter `shops`,
  Release wechselt auf Vorbestellung, Tag des `preorder_start`. Erster Lauf = Ausgangsstand ohne Meldungen.
  Nie Cardmarket, eBay, Kleinanzeigen; robots.txt beachten, 2 s Pause, eigener User-Agent.
- `scripts/notify_failure.sh` – Telegram-Nachricht, wenn ein Workflow fehlschlägt (nur beim Wechsel von OK auf Fehler;
  liest dafür den vorigen Lauf über die API). Steht als letzter Schritt in jedem Workflow. `app.yml` veröffentlicht
  bei einem GitHub-Aussetzer („No artifacts named github-pages“) nach 30 Sekunden ein zweites Mal.
- Speicher: Datenbank (gzip) und Modell liegen als Assets im GitHub-Release `data`; der Bericht ist die
  Release-Beschreibung (`scripts/storage.sh`). Grund: Git erlaubt keine Dateien über 100 MB.
- Workflows: `daily.yml` (täglich), `backfill.yml` (einmalig, blockweise mit Zwischenspeichern), `train.yml` (monatlich),
  `offers.yml` (dreimal täglich, eBay-Angebots-Check), `displays.yml` (alle 30 Minuten 06–22 UTC; Asset `displays.sqlite.gz`, ändert nie die Release-Beschreibung),
  `preorders.yml` (alle 10 Minuten, rund um die Uhr, eigener Concurrency-Bereich),
  `app.yml` (nach den beiden Läufen und bei Änderungen an `app/`, `calendar.toml`, `wishlist.json`; GitHub Pages,
  Quelle „GitHub Actions“).

## Regeln

- **TCGCSV-Hausregeln** einhalten: höchstens ein Sync pro Tag, zuerst `last-updated.txt` prüfen, eigener User-Agent,
  ~100 ms Pause zwischen Abrufen, weit unter 10.000 Abrufen pro Tag, Daten lokal speichern, nie aus einer
  Nutzer-App direkt abrufen. Archivdateien sind unveränderlich: jede nur einmal laden.
- **Cardmarket nicht scrapen.** Die API nimmt derzeit keine neuen Anträge an. Erlaubt sind nur die öffentlichen
  Tagesdateien (Preisliste, Produktkatalog), höchstens einmal am Tag. Sonst nur Links auf die Suche. Flagge und
  Kommentare der Angebote prüft Franky von Hand (Englisch-Check: Seite öffnen, Preis eintragen oder Liste kopieren).
- **eBay nur über die offizielle Browse API**, Kleinanzeigen gar nicht automatisiert abfragen (keine API).
  Standardlimit 5.000 Suchanfragen pro Tag. Keine Verkäufernamen oder anderen Nutzerdaten speichern. Das gilt auch
  für eingefügte Cardmarket-Listen: nur Preis, Anzahl und Noten speichern, nie Text oder Namen.
- **Preis = Verkauf.** `market` (TCGplayer-Marktpreis) ist ein echter Verkaufspreis, `mid` und `low` sind nur Angebote. Bei
  seltenen Karten liegt ein Angebot oft beim Vielfachen (Luffy OP15-119: 15.000 $ in den USA, 2.900 € auf Cardmarket). Nie
  `COALESCE(market, mid)` als Preis verwenden. Ohne heutigen Verkauf gilt der letzte aus 95 Tagen mit Datum (`sold_on`, keine
  Signale), sonst gibt es keinen Kaufpreis, nur das Angebot als Hinweis (`ask_usd`). Tests: `tests/test_sales.py`.
- **Kein Datenleck im Modell:** Merkmale dürfen nur Daten bis einschließlich des Bewertungstags nutzen. Tests in
  `tests/test_model.py` sichern Sperrzeit und Mindestqualität ab.
- Die Grundfunktion bleibt ohne Zusatzpakete lauffähig; scikit-learn und py7zr sind optional (`requirements-ml.txt`).
- Vor jedem Commit: `python -m unittest discover -s tests` muss grün sein. Neue Logik bekommt Tests.
- Geheimnisse (Telegram-Token, eBay-Schlüssel) nur über Umgebungsvariablen und GitHub-Secrets, nie ins Repo.

## Skills und Automatik für Claude Code

- `.claude/skills/`: `release-kalender` (Kalender pflegen, auch die tägliche geplante Aufgabe),
  `bandai-pruefen` (Phase 3: Reprints, beendete Ausgaben, Preislisten, Premium-Produkte von Bandai),
  `preiskarte-eintragen` (prize_cards.toml), `display-eintragen` (displays.toml), `version-ausliefern`
  (Tests, App-Prüfung im Handy-Format, Versionen, Doku, Commit, Push, App-Bau kontrollieren).
- `.claude/settings.json`: Hook vor jedem `git commit`, der die Tests startet und den Commit bei Fehlern stoppt.
- `scripts/build_app.sh` nutzt nur die REST-API (`gh api`), damit die App auch in Claude-Code-Sitzungen mit den
  echten Daten gebaut und angesehen werden kann.

## Befehle

```bash
python -m opsniper run | sync | scan | backfill | train | model-info | backtest | offers | search "<text>" | test-telegram
# Dateien: config.toml, watchlist.toml, purchases.toml, prize_cards.toml
python -m unittest discover -s tests
```

## Ausbaustufen

- [x] Phase 1: Watchlist, täglicher Preisimport, Scanner, Kauf-Score, Telegram, Bericht.
- [x] Phase 4: Archiv-Import, Backtest der festen Punkte.
- [x] Phase 6: Lernmodell mit Walk-forward-Test und Champion/Challenger, Erfolgskontrolle für Alerts und Käufe.
- [x] Phase 7: Preiskarten-Radar mit Katalog, Sternen, Phasen, Kaufsignalen und Alerts.
- [x] Phase 8: Produkt-Radar (Inhalt gegen UVP, neue Produkte), Sealed-Radar, Verkaufssignale.
- [x] Phase 10: Display-Sniper über die eBay Browse API (`displays`, `displays.toml`, `displays.yml`).
- [x] Phase 11: Cardmarket-Preisliste als Referenz für Displays, täglicher Cardmarket-Radar, `cm-search`.
- [x] Phase 12: Beobachtungs-Einträge mit fester Grenze (`alert_existing`, `must_contain_also`, `default_exclude`),
      Eintrag 4th Anniversary Set (Englisch) bis 300 €.
- [x] Phase 9 (0.17): UVP-Tabelle `[products.msrp_usd]` mit Bandai-Quellen je Eintrag (genaue Namen vor allgemeinen),
      Erfolgskontrolle der Kaufsignale je Art (`market.evaluate` → `by_kind`, Promo-/Premium-Produkte über
      `plan.promo_records`). Tabelle bei neuen Produkten weiter pflegen (Skill `bandai-pruefen`).
- [ ] Katalog aktuell halten: neue Treasure Cups, Regionals und Prize Walls von en.onepiece-cardgame.com eintragen;
      `reissued` setzen, sobald eine Karte in einer Prize Wall oder bei Store-Events auftaucht (Kandidat für Phase 3).
- [x] Phase 2 (Teil 1, 0.14): Limitless führt One Piece („OP“). Turniere und Decks laden, Leader-Anteile je Woche,
      `meta_rising` automatisch für Leader-Karten, Ansicht in der App.
- [x] Phase 2 (Teil 2, 0.17): Merkmal `meta_share` (Anteil der Kartennummer als Leader im Top Cut der 42 Tage vor dem
      Bewertungstag, `meta.MetaHistory`, NaN ohne Daten; Training ersetzt eine ganz leere Spalte durch 0).
      Offen: nach dem ersten echten Limitless-Lauf prüfen, ob der Leader-Code im Deck steht (sonst Zuordnung
      Deckname → Leader ergänzen); das Modell lernt das Merkmal erst, wenn Turnier-Historie gesammelt ist.
- [x] Phase 3: Bandai-Seiten überwachen. Skill `bandai-pruefen` (Reprints → `reprint_numbers`, Ende von
      Promo-Ausgaben → `distribution_ended`, Preislisten, Premium-Produkte) als wöchentliche geplante Claude-Aufgabe
      „OP Sniper – Bandai-Seiten wöchentlich prüfen“ (samstags 9:37 Uhr).
- [x] Phase 5 (Teil 1): Handy-App als PWA auf GitHub Pages mit Feed nach Priorität und Tabs je Kategorie.
- [x] Phase 13: Must-have/Nice-to-have mit Zielpreis und Strategie, genaue Cardmarket-Namen und Preise für Einzelkarten,
      Promo-Produkte mit günstigstem Preis, Kalender (`calendar.toml`), Bilder von TCGplayer.
- [x] Phase 14: Prioritäten-Score für alles, Must-have nach Frankys Regeln, Releases automatisch (TCGplayer, Cardmarket)
      plus Kalender mit Vorbestellstart und Shops, Displays per Set-Name (`set_name`).
- [x] Phase 15: Must-have mit allen Kategorien, Zielpreis, Tiefstwert 90 Tage und Kaufzeitpunkt; Nice-to-have mit
      Finalisten und Artworks; Suche über alle Karten mit Verschieben (`wishlist.json`, GitHub-Token in der App).
- [x] Phase 16: Marktanalyse mit Empfehlung, Kaufpreis, Potenzial und Preisdiagramm je Eintrag; Marktindex,
      Empfehlungs-Check, Datenerkenntnisse, Sammler-Tipps; Must-have auf Pflichtkäufe verschlankt.
- [x] Phase 17: Design 0.13 (klarere Zeilen, Icons, Dunkelmodus-Kontrast, Lade-Platzhalter), eigene Schriften,
      Warnung bei alten Daten und offline, App-Test vor dem Veröffentlichen, Telegram bei fehlgeschlagenen Läufen.
- [x] Phase 18 (0.15): Priorisierung „Jetzt kaufen“ / „Unter Beobachtung“ mit Begründung, neue Must-have-Regeln für
      Turnierkarten nach Turniergröße, besondere Promo-Karten, Knopf „Gekauft“, Monatsbudget.
- [x] Phase 19 (0.16): Push-Nachrichten direkt in der App (Web Push) statt Telegram, auch für fehlgeschlagene Läufe.
- [x] Phase 20 (0.18): nur englische Preise für Einzelkarten (TCGplayer), Vorbestellungs-Wächter mit Push
      (`preorders.py`, `preorders.yml`, `[[entry.watch]]`), App-Aufbau Heute | Sammlung | Kalender | Markt | Suche,
      neues Logo. 0.19: alle übrigen englischen Displays als Nice-to-have.
- [x] Phase 21 (0.20): Englisch-Check in der App (Preis eintragen oder Angebotsliste einfügen, Auswertung der
      Kommentare), Untergrenze aus Cardmarket gegen falsche Kaufsignale, „Erst prüfen“ für Produkte unter 75 % vom
      üblichen Preis (`market.CHECK_SEALED`), Sammlung › Gegradet nach Anbieter und Note, eBay-Angebots-Check
      (`offers.py`), Beschreibungsprüfung im Display-Sniper, Einrichtung in den Einstellungen, neues App-Symbol.
      Offen: Der eBay-Teil ist nur mit nachgebauten Antworten getestet. Nach dem Eintragen der Schlüssel den ersten Lauf
      prüfen (Feldnamen der Grading-Felder, Artikelmerkmal „Sprache“, Zahl der Abfragen). Das Einfügen einer echten
      Cardmarket-Liste mit Franky testen und bei Bedarf `parseOffers` anpassen.
- [x] Phase 22 (0.21): Grading-Check mit der Kamera (Zentrierung, Ecken, Kanten, Oberfläche; Note bei PSA, Teilnoten bei
      Beckett, Black Label, CGC) und Rechner, ob sich das Graden lohnt. Offen: nur an gezeichneten Fotos getestet. Mit
      Frankys ersten echten Fotos prüfen, ob Umriss und Rahmen auf One-Piece-Karten (Vorderseite, blaue und rote
      Rückseite) sicher gefunden werden, und die Schwellen in `wearLevels` an echten gegradeten Karten nachstellen.
- [x] 0.22 bis 0.24: Links zu Cardmarket und GitHub öffnen sich in der iPhone-App standardmäßig in der App (Franky findet
      das besser, 29.12.2026), wahlweise in Chrome (`googlechromes://`) oder Safari (`x-safari-https://`, von Apple nicht
      dokumentiert, ab iOS 17), siehe `BROWSERS`. Öffnet sich nichts, gilt beim nächsten Tippen der normale Weg.
      Offener Englisch-Check überlebt das Neuladen (`state.draft`), Token-Link mit ausgefüllten Rechten. Offen: am echten iPhone prüfen.
- [x] 0.26 (29.12.2026): KI-Modell zum ersten Mal trainiert und aktiv; Push-Versand repariert (Absenderadresse), eine
      Sammelmeldung am Tag statt bis zu 35 einzelner, Push-Abo verschlüsselt.
- [x] 0.27 (02.01.2027): Kaufpreise, Inhaltswerte, KI-Training und Verkaufssignale nur noch aus echten Verkäufen (vorher bei
      75 Karten aus Wunschpreisen); fairer Modellvergleich; Preise morgens gegen 7 Uhr (`displays --load-only` lädt vorher die
      Cardmarket-Liste ohne Meldungen). App-Bau: Ein scheiternder Klick-Test hält neue Daten nicht mehr auf
      (`smoke_app.js` Ergebnis 2, `scripts/same_code.sh`). Anlass: Ein gespeicherter Englisch-Check ließ den Test scheitern,
      die App stand vom 30.12. bis 02.01. still. Der Klick-Test muss mit Frankys gespeicherten Daten zurechtkommen.
- [x] Phase 5 (Teil 2, 0.17): `market.rules_check` macht aus `evaluate` Vorschläge mit Einstellung und Beleg (ab 20
      Fällen je Gruppe, nichts ändert sich von selbst; App: Markt › Überblick); eigener Cardmarket-Verlauf
      (`cm_history`, `market.cm_stats`) liefert ab 30 Tagen den echten 90-Tage-Tiefstwert.
- [ ] Modellgüte über die Zeit als Verlauf zeigen (je Training AUC und Trefferquote speichern).
- [x] Kalibrierung der Wahrscheinlichkeiten (29.12.2026), Schwellen 0,25 und 0,05 aus dem Test abgeleitet.
- [ ] Später: zweites Modell für Verlustrisiko (−15 % in 30 Tagen).

## Bekannte Grenzen

- Preise sind US-Marktpreise (TCGplayer), Kauf meist in Europa. Signale als Trend lesen, Preis mit dem
  Englisch-Check prüfen.
- `lowPrice` ist das günstigste Angebot über alle Zustände.
- Der 30-Tage-Median braucht mindestens 14 Tage Daten (`min_history_days`).
- Wie gut das Modell auf echten Daten ist, zeigt erst das erste Training nach dem Archiv-Import.

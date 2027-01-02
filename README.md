# One Piece Sniper

Findet One-Piece-Karten, die gerade günstig zu haben sind, schickt dir eine Nachricht aufs Handy und lernt mit der Zeit dazu.

- **Läuft jeden Morgen automatisch** auf GitHub Actions und speichert die Preise aller englischen One-Piece-Karten (TCGplayer-Marktpreise über [TCGCSV](https://tcgcsv.com)).
- **Scanner:** Meldet Karten ab 30 $, die deutlich unter ihrem 30-Tage-Median liegen. Knappe Versionen (Turnier-Preiskarten, Manga, Serial) bekommen Extrapunkte.
- **Watchlist:** Du trägst Zielpreise in Euro ein und bekommst eine Meldung, sobald eine Karte darunter fällt.
- **Preiskarten-Radar:** Bewertet alle Turnier-Preiskarten ab Top 64 mit 1 bis 5 Sternen, erkennt ihre Phase (Snipe-Fenster, fairer Frühpreis, etabliert) und meldet Kaufsignale mit Links zu Cardmarket und eBay.
- **Produkt-Radar:** Zeigt, wie viel der Inhalt von Premium Card Collections und Promo-Sets im Vergleich zum UVP wert ist, und meldet neue Produkte sofort, damit du zum UVP vorbestellen kannst.
- **Sealed-Radar:** Vergleicht Booster-Displays und andere Sealed-Produkte mit ihrem Startpreis und meldet einen Release-Dip.
- **Verkaufssignale:** Für Karten aus `purchases.toml` kommt eine Meldung bei einem Preissprung oder wenn sich der Wert verdoppelt hat.
- **Warnungen:** Preissprünge über 30 % in 7 Tagen und angekündigte Reprints blockieren ein Kaufsignal.
- **KI-Modell:** Lernt aus der Preis-Historie, wie wahrscheinlich eine Karte in 30 Tagen mindestens 10 % mehr wert ist. Es wird jeden Monat neu trainiert und nur übernommen, wenn es im Test besser ist.
- **Erfolgskontrolle:** Der Bericht zeigt, wie sich die Preise nach früheren Alerts entwickelt haben und wie deine eigenen Käufe laufen.

## Einrichtung

### 1. Privates Repository anlegen

Auf GitHub ein neues **privates** Repository anlegen, z. B. `op-sniper`. Dann im entpackten Ordner:

```bash
git init -b main
git add .
git commit -m "One Piece Sniper"
git remote add origin https://github.com/<dein-name>/op-sniper.git
git push -u origin main
```

Wenn du Version 0.1 schon eingerichtet hast: einfach alle Dateien ersetzen und pushen. Die Datenbank aus dem Branch `data` wird beim nächsten Lauf übernommen.

### 2. Push-Nachrichten in der App einrichten (statt Telegram)

Meldungen kommen direkt als Mitteilung von der Handy-App. Höchstens einmal am Tag eine Nachricht mit allem, was unter
„Jetzt kaufen“ neu ist (deine eigenen Must-haves zuerst). Vorbestellstarts, günstige Displays, Verkaufssignale und Fehler der
Läufe kommen einzeln, mehr als drei auf einmal als eine Nachricht. Einmalig:

1. **App installieren:** auf dem iPhone in Chrome oder Safari → Teilen → „Zum Home-Bildschirm“ (iOS 16.4 oder neuer), dann vom
   Home-Bildschirm öffnen.
2. **Token eintragen:** App → Zahnrad → „Auswahl speichern“. Der Link „Token-Seite auf GitHub öffnen“ füllt Name, Laufzeit
   (ein Jahr) und Rechte aus (*Contents* und *Variables: Read and write*). Von Hand wählen: *Only select repositories* →
   OP-Sniper. In den Variablen speichert die App das Push-Abo deines Handys (`PUSH_SUBSCRIPTIONS`), verschlüsselt, weil
   die Protokolle eines öffentlichen Repositorys Variablen lesbar anzeigen.
3. **Schlüssel erzeugen:** darunter bei „Push-Nachrichten“. Den öffentlichen Teil speichert die App selbst als Variable
   `WEBPUSH_PUBLIC_KEY`. Den geheimen kopierst du und legst ihn auf GitHub als Secret `WEBPUSH_PRIVATE_KEY` an (Link steht
   dabei), nirgends sonst. Am Rechner geht dasselbe mit `pip install cryptography` und `python -m opsniper push-keys`.
4. **Push einschalten** antippen und Mitteilungen erlauben.
5. **Testen:** Actions → **Push testen** → *Run workflow*. Nach ein paar Sekunden kommt die Test-Nachricht.

Tippen auf eine Meldung öffnet direkt das Angebot (z. B. die eBay-Auktion) oder die App. Telegram (Schritt 2b)
geht weiterhin zusätzlich, wenn du es eingerichtet hast.

### 2b. Telegram-Bot erstellen (optional)

1. In Telegram **@BotFather** öffnen, `/newbot` senden, Namen vergeben. Du bekommst einen **Token**.
2. Deinem neuen Bot eine beliebige Nachricht schicken.
3. Im Browser öffnen: `https://api.telegram.org/bot<TOKEN>/getUpdates`. Die Zahl bei `"chat":{"id": ...}` ist deine **Chat-ID**.

### 3. Token und Chat-ID als Secrets hinterlegen

Im Repository: **Settings → Secrets and variables → Actions → New repository secret**

- `TELEGRAM_BOT_TOKEN` = der Token von BotFather
- `TELEGRAM_CHAT_ID` = deine Chat-ID

### 4. Ersten Lauf starten

**Actions → Täglicher Sniper-Lauf → Run workflow**. Ab dann läuft er jeden Morgen von selbst, die neuen Preise sind meist gegen 7 Uhr da (Winterzeit).

### 5. Preis-Historie nachladen (einmalig)

**Actions → Archiv-Import (einmalig) → Run workflow**. Der Import lädt jeden Tag seit dem 8. Februar 2024 einmal herunter, neueste zuerst, mit 3 Sekunden Pause dazwischen. Antwortet TCGCSV mit „Too Many Requests“, hört er sofort auf. Den Rest lädt der tägliche Lauf nach und nach nach (40 Tage pro Lauf), du musst nichts weiter tun.

Bei privaten Repositories zählt diese Laufzeit gegen dein monatliches Actions-Kontingent.

### 6. KI-Modell trainieren

Nach dem Import: **Actions → KI-Training (monatlich) → Run workflow**. Das Ergebnis kommt per Telegram. Danach trainiert es sich jeden Monat am 2. neu.

## Wo du die Ergebnisse findest

- **Telegram:** Alerts mit Kauf-Score, Gründen, Warnungen und Link zur Cardmarket-Suche.
- **Bericht:** Im Repository unter **Releases → Sniper-Daten**. Die Release-Beschreibung ist der tägliche Bericht, lesbar auch in der GitHub-App.
- **Datenbank und Modell:** Als Dateien im selben Release (`opsniper.sqlite.gz`, `model.pkl`, `model.json`).

## Kauf-Score

| Signal | Punkte |
| --- | --- |
| Watchlist-Karte am oder unter Zielpreis | +40 |
| Mindestens 25 % unter dem 30-Tage-Median (ab 15 %: +20) | +30 |
| Knappe Version (Preiskarte, Manga, Serial, Top 8 ...) | +15 |
| KI-Modell: mindestens 25 % Chance auf +10 % in 30 Tagen (bis 5 %: −15; im Schnitt schaffen das rund 7 % der Karten) | +15 |
| Günstigstes Angebot mindestens 15 % unter Marktpreis | +10 |
| Watchlist-Flag: Deck im Aufwind | +10 |
| Watchlist-Flag: Promo wird nicht mehr ausgegeben | +10 |
| Film oder Serie zum Charakter in 30 bis 90 Tagen | +5 |
| Preis +30 % in 7 Tagen | −30 |
| Reprint angekündigt | Kaufstopp |

Meldung ab **40 Punkten** für Watchlist-Karten und ab **45 Punkten** im Scanner. Alle Werte stehen in `config.toml`.

## Preiskarten-Radar

Der Radar prüft jeden Tag alle Preiskarten aus `prize_cards.toml` und erkennt weitere am Namen („Top 16“, „Serial“, „Winner“, „Finalist“).

**Sterne (1 bis 5)**

| Merkmal | Sterne |
| --- | --- |
| Top 4, nummerierte Karte, Regional-Sieger oder Top 8 | 4 |
| Top 16 | 3 |
| Top 32 oder Store-Sieger | 2 |
| Top 64 | 1 |
| Top-Charakter (Luffy, Zoro, Ace, Shanks, Law, Hancock, Mihawk, Nami, Robin, Yamato, Sabo) | +1 |
| Nachweislich erneut ausgegeben (`reissued = true`) | −1 |
| Wenig Handel (unter 3 Preisänderungen in 60 Tagen) | −1 |

**Phase** nach Wochen seit der ersten Preisnotierung: bis 8 Wochen „Ausgabe läuft“ (Snipe-Fenster), bis 16 Wochen „Angebotsspitze“ (fairer Frühpreis), danach „Etabliert“.

**Kaufsignal**, wenn der Preis so weit unter dem 30-Tage-Median liegt: 5 Sterne 5 %, 4 Sterne 15 %, 3 Sterne 25 %, 1 bis 2 Sterne 30 %. Kein Signal bei einem Preissprung, bei Spitzenplatzierungen (Champion, Trophäen: hohes Fälschungsrisiko) und bei Karten mit 1 bis 2 Sternen über 1.000 $.

**eBay-Links:** Jede Karte hat Links zu Auktionen, die bald enden, und zu neuen Angeboten. Öffne sie in der eBay-App und speichere die Suche, dann meldet eBay neue Angebote selbst.

**Katalog pflegen:** Steht eine Karte im Bericht unter „nicht gefunden“, heißt sie bei TCGplayer anders. Dann `name_contains` in `prize_cards.toml` anpassen (mit `python -m opsniper search "<Nummer>"` den genauen Namen nachsehen). Neue Events trägst du dort ebenfalls ein.

## Produkt-, Sealed- und Verkaufs-Radar

- **Inhaltswert:** Alle Karten eines Produkts tragen dessen Namen in Klammern, z. B. „(Premium Card Collection -Best Selection Vol. 5-)“. Die App addiert ihre Marktpreise und vergleicht mit dem UVP aus `config.toml` (`[products] msrp_usd`).
- **Neue Produkte:** Taucht eine Collection oder ein Sealed-Produkt zum ersten Mal auf, kommt eine Nachricht mit dem bisherigen Verhältnis von Inhalt zu UVP ähnlicher Produkte.
- **Sealed:** Kaufsignal erst nach mindestens 12 Wochen und mindestens 10 % unter dem Startpreis (Preis der ersten Woche). Noch gedruckte Produkte steigen selten, weil Bandai bei Nachfrage nachdruckt.
- **Verkaufen:** Bei eigenen Käufen meldet die App einen Preissprung ab 30 % in 7 Tagen oder ein Plus ab 100 % über dem Kaufpreis und weist auf die Ein-Jahres-Frist hin.

## Wie das KI-Modell lernt

1. Aus der Preis-Historie entstehen pro Karte und Woche Merkmale (Abstand zum Median, Preissprünge, Schwankung, Abstand zum 90-Tage-Hoch und -Tief, knappe Version, Alter des Sets) und das Ergebnis 30 Tage später.
2. Das Modell lernt auf den älteren Daten und wird auf den letzten vier Monaten getestet, die es nie gesehen hat. Dazwischen liegen 30 Tage Abstand, damit kein Ergebnis aus dem Testzeitraum ins Training rutscht.
3. Ein neues Modell ersetzt das alte nur, wenn es auf neuen Daten mindestens so gut ist und eine Mindestqualität erreicht (AUC ab 0,55, und die stärksten Signale treffen öfter als der Durchschnitt). Sonst bleibt alles, wie es ist.
4. Die Wahrscheinlichkeiten werden am Testzeitraum korrigiert: Sagt die App 25 %, war das dort auch ungefähr so.
5. Ist kein Modell aktiv, arbeitet die App nur mit den festen Punkten.

Das Modell wirkt auf den Scanner und die Watchlist (höchstens ±15 Punkte), nicht auf die Rangfolge unter „Heute“.

Das Modell ist ein zusätzlicher Filter, keine Garantie. Die festen Regeln (keine Preissprünge kaufen, Reprint-Stopp, Zielpreise) bleiben die wichtigste Absicherung.

## Watchlist und Käufe pflegen

- `watchlist.toml`: Karten mit Zielpreis. Die beiden Einträge sind Beispiele.
- `purchases.toml`: deine Käufe mit Datum und Preis. Der Bericht zeigt Wert, Veränderung und ab wann du die Karte über ein Jahr hältst.

Die `product_id` einer Karte findest du lokal:

```bash
mkdir -p data
gh release download data --pattern opsniper.sqlite.gz --dir data && gunzip -f data/opsniper.sqlite.gz
python -m opsniper search "Shanks"
```

## Handy-App

Die App ist eine Webseite, die du wie eine App auf den Startbildschirm legst. Sie wird nach jedem täglichen Lauf und jedem Lauf des Display-Sniper neu gebaut und zeigt:

Jedes Produkt hat genau **einen** Platz: Was noch nicht erschienen ist, steht im Kalender; ab dem Release steht es
in der Sammlung. „Heute“ zeigt nur, was jetzt zu tun ist.

- **Heute:** „Jetzt kaufen“ in einer Reihenfolge (Nummer 1 zuerst), darunter „Erst prüfen“ (viel billiger als
  üblich, Kommentare lesen) und „Als Nächstes“ mit allem, dessen Kauffenster in den nächsten 14 Tagen öffnet. Oben
  das Monatsbudget.
- **Sammlung** mit Umschalter **Must-have | Nice-to-have | Gegradet | Besitz**. Must-have und Nice-to-have haben dieselben festen
  Bereiche in derselben Reihenfolge, jeder zum Auf- und Zuklappen mit Zähler wie „3 kaufen, 5 fast am Ziel von 24“
  (leere Bereiche fehlen, Bereiche mit Kaufchancen sind offen):
  - **Turnierkarten:** Must-have = aktuelle Karten von Top 64 bis Champion, 2. und 3. Platz, Finalisten, Sieger
    („aktuell“: Saison, Jahr oder Set in den letzten 12 Monaten, `current_months`; Teilnehmerkarten zählen nicht);
    ältere Turnierkarten sind Nice-to-have.
  - **Chase und Artworks:** Chase-Karten unter Marktpreis (`chase_tier`), besondere Artworks (Manga zuerst).
  - **Displays:** Must-have = die Displays aus `displays.toml` (Cardmarket und eBay, Preis mit Versand);
    Nice-to-have = alle übrigen englischen Booster-Displays auf Cardmarket, mit Bild, Release, Preisverlauf und
    Kaufpreis (Trend minus 15 % mit Versand). Für sie sucht die App nicht auf eBay; wer eins sicher will, trägt es
    in `displays.toml` ein, dann wandert es nach Must-have.
  - **Premium und Jubiläum:** Anniversary-Sets, Premium Card Collections und ähnliche Bandai-Produkte ab 40 €
    (`premium_words`, `premium_min_eur`).
  - **Promos:** Promo-Sets, besondere Promo-Karten und weitere Produkte.
  - **Deine Karten:** in der Suche einsortiert oder Watchlist-Karten mit `tier1 = true`.
  - **Gegradet:** gegradete Karten nach Anbieter (PSA, BGS Black Label, BGS, CGC, SGC, TAG, ACE, weitere) und Note,
    siehe „Gegradete Karten“. Oben startet der Grading-Check für deine eigenen Karten.
  - **Besitz:** deine Käufe mit Wertentwicklung und Verkaufssignal, darunter das Monatsbudget.
- **Kalender:** oben „Jetzt vorbestellen“, darunter alle kommenden Produkte und Events nach Monat. Der rote Zähler am
  Symbol zeigt offene Vorbestellungen.
- **Markt:** nur Analyse: Überblick (Index je Bereich, „Was die Daten sagen“, Empfehlungs-Check, Aufsteiger und
  Absteiger, Scanner, Preissprünge, Erfolgskontrolle der Meldungen), Turnier-Meta, Display-Markt und am Ende die
  Sammler-Tipps.
- **Suche:** alle Karten nach Name oder Code durchsuchen und mit einem Tipp in Must-have oder Nice-to-have schieben;
  darunter die Schnäppchen-Suchen (Kleinanzeigen, eBay).
- **Zahnrad oben:** Einrichtung (was noch fehlt: GitHub-Verbindung, eBay-Zugang, Push), Auswahl speichern,
  Push-Nachrichten und Systeminfos.

**Jede Zeile ist gleich aufgebaut:** oben Art und Code (z. B. „Turnierkarte, Top 64, OP13-067“), darunter Name und
Preis, darunter die Empfehlung mit Kaufpreis. Die Farbe sagt den Status: **grün** kaufen, **gelb** fast am Ziel oder
vorbestellen, **grau** beobachten oder abwarten, **rot** prüfen oder verkaufen.

**Jeder Eintrag hat eine Empfehlung aus der Marktanalyse:** „Jetzt kaufen“, „Fast am Ziel“ (Preisvorschlag machen), „Abwarten: fällt noch“, „Abwarten: Preissprung“, „Beobachten“, „Prüfen: auffällig billig“ oder „Nicht kaufen“, dazu:
- **Kaufpreis ca.:** zwischen 10 % unter dem Marktpreis und der Unterstützung der letzten 90 Tage; bei steigenden Karten mit Potenzial bis 5 % unter Marktpreis; fällt der Preis noch, an der Unterstützung. Bei Displays Cardmarket-Trend minus 15 % mit Versand, bei Premium-Produkten UVP plus 15 %, 90 % vom Marktpreis oder Wert der Karten darin.
- **Ohne Verkauf kein Kaufpreis:** Seltene Karten werden oft monatelang nicht verkauft. Dann gilt der letzte Verkauf aus 95 Tagen mit Datum. Gab es keinen, zeigt die App nur das günstigste Angebot als Hinweis, denn Wunschpreise liegen oft beim Vielfachen des echten Werts.
- **Potenzial (0–100):** Knappheit (Platzierung, Artwork, Alter des Sets), beliebter Charakter, Trend, Stärke gegenüber dem Markt, Schwankung, US-Aufschlag gegenüber Cardmarket, Reprint-Risiko.
- **Preisverlauf** der letzten 12 Wochen als Diagramm mit dem Kaufpreis als Linie, Trend 7/30/90 Tage, Hoch, Tief und Unterstützung.
- **Wann kaufen:** Turnierkarten nach der Ausgabe bei Turnieren, Karten und Displays neuer Sets 3 bis 8 Wochen nach Release, neue Produkte zum UVP vorbestellen. Fällt ein Preis noch, wartet die App, bis er eine Woche lang nicht weiter sinkt.
- **Links:** Cardmarket (Kartencode), TCGplayer, eBay und Kleinanzeigen (mit deutschen Namen wie Ruffy und Zorro, die private Verkäufer oft benutzen).

**Die Marktanalyse lernt mit:** Jeden Tag speichert die App den Marktindex je Bereich, ihre Empfehlungen und die Cardmarket-Preise der Listen-Karten. Nach 30 Tagen zeigt der Empfehlungs-Check, wie sich die Preise nach jeder Empfehlung und je Potenzial entwickelt haben. „Was die Daten sagen“ misst den typischen Preisverlauf nach der ersten Notierung einer Turnierkarte und nach dem Release eines Sets. Der tägliche Lauf lädt dafür nach und nach die Tagespreise seit Februar 2024 aus dem TCGCSV-Archiv nach, neueste zuerst; mit jedem Tag werden diese Werte aussagekräftiger.

**Deine Auswahl speichern:** Ohne Verbindung merkt sich die App deine Auswahl nur auf dem Handy. Unter dem **Zahnrad oben** trägst du einmal einen GitHub-Token ein, dann speichert sie die Auswahl in `wishlist.json` im Repository. Der tägliche Lauf beobachtet diese Karten dann wie Watchlist-Karten (mit Telegram-Meldung), und die Auswahl ist auf allen Geräten gleich. Token anlegen: GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token; Repository access „Only select repositories“ mit OP-Sniper; Permissions → Contents „Read and write“, sonst nichts. Der Token bleibt nur im Browser deines Handys.

**Neue Produkte erscheinen automatisch:** Sobald TCGplayer ein neues Produkt (auch im Vorverkauf) oder Cardmarket ein neues Display oder Promo-Set listet, steht es nach dem nächsten Lauf im Kalender, mit Bild und Erscheinungsdatum von TCGplayer und günstigstem Cardmarket-Preis. Vorbestellstart und Shop-Preise stehen in `calendar.toml`. Änderungen daran sind nach wenigen Minuten in der App.

**Genaue Namen:** Cardmarket nennt jede Karte „Name (Code)“, z. B. „Shanks (OP01-120)“. Die App zeigt diesen Namen, und der Cardmarket-Link sucht nur nach dem Code, also nur nach den Versionen genau dieser Karte. Gibt es mehrere Versionen (normal, Alt-Art, Preiskarte), nimmt die App die mit dem passenden Preis und zeigt, wie sicher die Zuordnung ist. Mit „kopieren“ landet der Code in der Zwischenablage. Preise von Cardmarket stammen aus der Tagesliste und sind ohne Versand.

**Nur englische Preise:** Cardmarket führt jede Einzelkarte als ein Produkt für alle Sprachen, und die Tagesliste hat kein Sprachfeld. Das günstigste Angebot ist deshalb oft eine japanische oder chinesische Karte (im Mittel etwa 30 % billiger als die englische, bei jeder dritten Karte mehr als 40 %). Damit Zielpreis, Preisentwicklung, Empfehlung und Priorität stimmen, rechnet die App bei Einzelkarten nur mit TCGplayer, das ausschließlich englische Karten listet (in Euro umgerechnet). Eines verrät die gemischte Liste aber doch: Unter dem günstigsten Angebot aller Sprachen gibt es auch keine englische Karte. Liegt diese Untergrenze über dem US-Preis (und ist die Version sicher zugeordnet), nimmt die App sie als Preis („Cardmarket, mindestens“). So steht nichts mehr unter „Jetzt kaufen“, das es in Europa zu diesem Preis gar nicht gibt. Bei Displays und Produkten hat jede Sprache ein eigenes Produkt („English Version“, „Asia Region Legal“, „Chinese Edition“), und die App nimmt nur die englischen.

### Englisch-Check: Sprache und Kommentare auf Cardmarket

Welche Flagge ein Angebot hat und was im Kommentar steht, gibt Cardmarket nicht an Programme heraus: Der offizielle Zugang nimmt keine neuen Anträge an, und die öffentliche Preisliste enthält beides nicht. Deshalb machst du diesen Schritt selbst, und die App nimmt dir die Auswertung ab. Bei jeder Karte und jedem Produkt gibt es den **Englisch-Check**:

1. **Englische Angebote öffnen:** Cardmarket öffnet sich beim richtigen Produkt, gefiltert auf Sprache Englisch und bei Karten ab Near Mint.
2. **Preis eintragen:** das günstigste Angebot, dessen Kommentar passt. Oder „Kein Angebot auf Englisch“.
3. **Angebotsliste einfügen (statt Schritt 2):** die Angebote auf der Seite markieren, kopieren und in der App einfügen. Sie liest alle Kommentare und sortiert aus: andere Sprache, leer oder nur Verpackung, Promo oder Teile fehlen, geöffnet, neu verschweißt, Proxy, beschädigt, signiert, schlechter als Near Mint. Übrig bleibt das günstigste passende Angebot. Gegradete Karten aus der Liste landen nach Anbieter und Note unter „Gegradet“. Kopiert der Browser die Flaggen mit, liest die App auch sie.

Der geprüfte Preis gilt 7 Tage und ersetzt überall den US-Preis: Empfehlung, Kaufpreis-Abstand, „Jetzt kaufen“ und Priorität. Gespeichert werden nur Preis, Anzahl und Noten (`cm-check.json`), keine Verkäufernamen und keine Kommentare. Ohne GitHub-Token bleibt der Check nur auf dem Handy.

**E-Mail-Alarm von Cardmarket:** Für Karten, auf die du wartest, kann Cardmarket selbst melden: Karte in eine Wants-Liste legen, Sprache Englisch, Mindestzustand Near Mint, Kaufpreis aus der App und „Email Alarm“ anhaken ([Hilfe von Cardmarket](https://help.cardmarket.com/en/add-cards-to-wants)). Die E-Mail kommt nur beim ersten passenden Angebot, danach neu anhaken. Die Schritte stehen auch im Englisch-Check.

**Erst prüfen:** Produkte und Displays, deren günstigstes Angebot unter 75 % vom üblichen Preis liegt, stehen nicht mehr unter „Jetzt kaufen“, sondern unter „Erst prüfen“. So billig ist meist nur, was unvollständig, geöffnet oder in einer anderen Sprache ist (üblich sind rund 11 % unter dem Trend). Nach dem Englisch-Check rückt es auf, wenn der Preis stimmt.

### Gegradete Karten

Unter Sammlung › Gegradet steht je Karte und Note das günstigste englische Angebot, geordnet nach Anbieter: PSA, BGS Black Label, BGS (Beckett), CGC, SGC, TAG, ACE und weitere. Die Angebote kommen aus dem Angebots-Check auf eBay (automatisch, braucht den eBay-Zugang) und aus deinem Englisch-Check (eingefügte Liste oder „Gegradete Karte eintragen“).

**Kaufpreis:** Note 10 bis 10 % über dem Marktpreis der ungegradeten Karte, Note 9 und 9,5 bis 10 % darunter. Gibt es mindestens vier Angebote in derselben Note, zählt auch 15 % unter dem mittleren Angebot. Vor dem Kauf immer die Zertifikatsnummer auf der Seite des Anbieters prüfen (Links stehen beim Angebot). Darunter unter „Selbst suchen“: deine wichtigsten Must-haves mit fertigen eBay-Suchen für PSA 10, BGS Black Label, BGS 9,5 und CGC 10.

**Bei Cardmarket angemeldet sein:** Auf dem iPhone öffnen sich Links zu Cardmarket direkt in der App, dort gilt eine eigene Anmeldung. Unter Zahnrad › Cardmarket-Anmeldung lassen sich Links zu Cardmarket und GitHub auf Chrome oder Safari (ab iOS 17) umstellen, dann gilt die Anmeldung aus diesem Browser. Auf Android öffnen sich die Links im Browser mit deiner Anmeldung. Die App selbst sieht deine Zugangsdaten nie.

Antippen klappt Details und Links auf.

### Grading-Check: eigene Karten vor dem Einsenden prüfen

Start unter Sammlung › Gegradet („Mit der Kamera prüfen“) oder in den Details jeder Karte („Für Grading prüfen“). Dann
steht der Wert der Karte schon im Rechner. Vier Schritte:

1. **Vorn und hinten fotografieren.** Karte ohne Hülle flach auf eine matte, dunkle Unterlage, Handy gerade darüber,
   gleichmäßiges Licht, kein Blitz. Die App findet die Karte im Foto, zieht sie gerade und misst.
2. **Zentrierung:** Je zwei Ränder stehen stark vergrößert nebeneinander, darüber das Verhältnis wie „53/47“ und was es
   bei PSA erlaubt. Sitzt eine Linie falsch, am Punkt zurechtziehen. Findet die App die Karte nicht sicher, setzt du die
   vier Ecken selbst (mit Lupe). Karten ohne Rand (Full Art) lassen sich vorn nicht messen, dann zählt die Rückseite.
3. **Ecken, Kanten, Oberfläche:** Ecken und Kanten erscheinen vergrößert. Helle Stellen auf dunklem Rand markiert die App
   und schlägt eine Stufe vor, du entscheidest. Die Oberfläche schaust du unter einer Lampe selbst an, ein Foto zeigt
   Kratzer nur zum Teil. Die Ansicht „Kontrast“ hebt feine Linien hervor.
4. **Ergebnis:** Note bei PSA mit Begründung je Kriterium, die vier Teilnoten bei Beckett, ob ein **Black Label** noch
   möglich ist (und woran es sonst scheitert), dazu CGC. Mit „Ergebnis merken“ bleibt es in der Liste.

Die Note ist eine **Obergrenze**: Ein Grader sieht unter Lupe und Lampe mehr als ein Handyfoto. Die Fotos bleiben auf dem
Handy, werden nicht hochgeladen und nicht gespeichert, gemerkt werden nur die Werte (auf diesem Handy).

| Note | Zentrierung vorn | hinten | Quelle |
|---|---|---|---|
| PSA 10 | 55/45 | 75/25 | [PSA](https://www.psacard.com/grades) |
| PSA 9 / 8 / 7 | 60/40, 65/35, 70/30 | 90/10 | übliche Werte, PSA nennt sie auf dieser Seite nicht |
| BGS 10 (Black Label: alle vier Teilnoten 10) | 50/50 | 60/40, sicher bis 55/45 | [Beckett](https://www.beckett.com/grading/scale) |
| CGC 10 / Pristine 10 | 55/45 / 50/50 | 75/25 | [CGC](https://www.cgccards.com/card-grading/grading-scale/) |

**Lohnt sich das Graden?** Der Rechner darunter vergleicht den Wert der ungegradeten Karte plus Kosten mit dem Preis als
PSA 10 und PSA 9 (Links zu verkauften eBay-Angeboten stehen dabei) und sagt, wie viele von 100 solchen Karten eine 10
werden müssten. Voreingestellt sind die Einführungspreise von PSA in Frankfurt (Value 34,99 € bis 450 € Wert, Standard
49,99 € bis 900 €, Priority 69,99 € bis 1.300 €, Express 199 € bis 2.200 €) plus 5 € Versandanteil, Stand Dezember 2026
([Übersicht](https://cards-center.eu/de/blogs/nachrichten/pokemon-karten-graden-psa-cgc-beckett)). Vor dem Einsenden beim
Anbieter nachsehen.

### Einrichten (einmalig)

1. Im Repository **Settings → Pages**, unter „Build and deployment“ bei **Source** „GitHub Actions“ wählen.
2. **Actions → App aktualisieren → Run workflow**. Danach steht unter Settings → Pages die Adresse, z. B. `https://<dein-name>.github.io/OP-Sniper/`.
3. Die Adresse auf dem Handy öffnen:
   - **iPhone (Chrome oder Safari):** Teilen → „Zum Home-Bildschirm“.
   - **Android (Chrome):** Menü (drei Punkte) → „App installieren“ oder „Zum Startbildschirm hinzufügen“.

Die App lädt beim Öffnen die neuesten Daten und zeigt ohne Netz den letzten Stand. Bei einem öffentlichen Repository ist auch die App-Seite öffentlich, also auch Watchlist, Käufe und deine Auswahl.

**Sicherheitsnetze:**
- Sind die Kartenpreise älter als 30 Stunden oder die Display-Preise tagsüber älter als 3 Stunden, zeigt „Heute“ oben eine gelbe Warnung. Ohne Netz steht dort „Offline“. So hältst du einen alten Stand nicht für aktuell.
- Schlägt ein Lauf auf GitHub fehl (täglicher Lauf, Display-Sniper, Training, Archiv-Import, App-Bau), kommt eine Nachricht (Push oder Telegram) mit Link zum Fehler. Nur beim ersten Fehlschlag, nicht bei jedem weiteren Versuch.
- Vor jeder Veröffentlichung klickt `app.yml` die fertige App einmal hell und dunkel durch (`scripts/smoke_app.js`). Bei einem Skriptfehler oder einem leeren Bereich wird nichts veröffentlicht, und dein Handy behält die letzte funktionierende Version.
- Die Schriften liegen in `app/fonts/` (SIL Open Font License). Die App lädt nichts von Google und funktioniert auch offline mit der richtigen Schrift.

## Priorität: Jetzt kaufen und Unter Beobachtung

Beim Bau der App bewertet `priority.py` jede Karte und jedes Produkt neu: nach jedem täglichen Lauf, jedem Lauf des
Display-Sniper, jeder Kalenderänderung und jedem Kauf. Daraus entstehen zwei Listen:

- **Jetzt kaufen:** was in den nächsten 7 Tagen gekauft werden sollte, höchstens 10 Einträge, das Wichtigste zuerst.
  Dafür muss der Preis am oder unter dem Kaufpreis liegen oder eine echte Vorbestellung offen sein (ein Shop aus
  `calendar.toml` oder der offizielle Vorbestellstart). Ein reiner US-Vorverkauf bei TCGplayer zählt nicht.
- **Unter Beobachtung:** alles, was bald dran ist, sortiert nach Kaufzeitpunkt, dann Must-have vor Nice-to-have, dann
  nach Priorität. Zum Beispiel Turnierkarten, deren Ausgabe noch läuft (ab dem Tag, an dem die Preise meist am tiefsten
  sind), Preisvorschläge, Vorbestellstarts, neue Sets ab 3 Wochen nach Release und Karten, die noch fallen.

**So entsteht die Priorität (0–100), antippen zeigt die Rechnung:**

| Gruppe | Grundwert |
|---|---|
| Turnierkarte in der Kaufphase (Must-have) | 80 |
| Premium Card Collections, Premium-Bandai-Sets, Special Goods, Gift Collections | 68 (Anniversary +8) |
| Deine eigenen Must-haves | 64 |
| Stark gefallen: Chase-Karten, ältere Champion- bis Top-64-Karten, besondere Promos (ab 20 % unter Normalpreis) | 56 |
| Gegradete Karten | 50 |
| Displays | 44 |
| Übrige Nice-to-haves | 30 |

Dazu kommen: Preis unter dem Kaufpreis (bis +6), Abschlag zum üblichen Preis (bis +10), Sterne, Potenzial (±5), Wert
(bis +5), Dringlichkeit (Kauffenster schließt in 3, 7 oder 14 Tagen: +6, +4, +2) und offene Vorbestellung (+4).

**Must-have bei Turnierkarten:** große Turniere (Championship/Finals, Regionals, Treasure Cup, CS) von Champion bis
Top 64 inklusive Finalist; kleine Turniere (Store, Release Event, Pirates Party …) nur die Sieger-Karten. Top 64 und
Finalist kleiner Turniere sind Nice-to-have, ältere Saisons auch. **Besondere Promo-Karten** (P-…) ab 100 € sind
Must-have, ab 25 € Nice-to-have.

**Gekauft:** Bei jedem Eintrag gibt es den Knopf „Gekauft“ (Preis inklusive Versand, Anzahl, Datum, Notiz). Mit
GitHub-Token landet der Kauf in `purchases-app.json`. Danach verschwindet der Eintrag aus beiden Listen, zählt fürs
Monatsbudget, steht unter Sammlung › Besitz und wird vom täglichen Lauf bewertet (Wert, Verkaufssignale). Ohne Token
bleibt er nur auf dem Handy. `purchases.toml` funktioniert weiter.

**Monatsbudget** (Sammlung › Besitz): Mit Budget rückt in „Jetzt kaufen“ nur nach, was nach Priorität noch in den Monat
passt. Der Rest steht unter Beobachtung mit „passt nicht ins Budget“. Ohne Budget zeigt die Liste die besten 10.

Einstellungen unter `[plan]` in `config.toml`: `now_max`, `now_days`, `budget_month_eur`, `dip_min`,
`watch_nice_days`, `promo_min_eur`, `promo_must_eur`, `winner_placements`.

## Vorbestellungs-Wächter (Push, sobald eine Vorbestellung öffnet)

Premium-Produkte und Anniversary-Sets sind oft nach Stunden weg. Deshalb prüft der Workflow „Vorbestellungs-Wächter“
rund um die Uhr alle 10 Minuten (GitHub startet geplante Läufe manchmal ein paar Minuten später):

- **Shop-Seiten unter Beobachtung** (`[[entry.watch]]` in `calendar.toml`): Produktseiten von Shops, die ein Produkt
  schon führen, aber noch nicht verkaufen. Die Kalender-Aufgabe trägt sie zweimal am Tag ein. Sobald eine Seite
  bestellbar wird, kommt sofort eine Push-Nachricht mit Shop, Preis und Link. Erkannt wird das an den Produktdaten,
  die fast alle Shops für Suchmaschinen einbauen (verfügbar, vorbestellbar, ausverkauft), bei Shopify-Shops an deren
  eigener Produktabfrage, sonst an der Schaltfläche („In den Warenkorb“, „Vorbestellen“ gegen „Ausverkauft“).
  Steht auf der Seite „Benachrichtige mich, sobald der Artikel lieferbar ist“ oder „Verkauf startet bald“, gilt sie
  als noch nicht bestellbar, auch wenn die Produktdaten etwas anderes sagen (Comicplanet, KTCards, Card-Corner).
- **Neue Shops im Kalender**, bei denen man jetzt bestellen kann.
- **Releases**, die auf „Vorbestellung“ wechseln (auch wenn TCGplayer oder Cardmarket ein Produkt zuerst listen).
- **Vorbestellstart heute** (`preorder_start`): Erinnerung am Morgen.

Der erste Lauf merkt sich nur den Ausgangsstand. Jede Öffnung wird einmal gemeldet; liegt der Preis über `max_eur`,
steht eine Warnung dabei. Der Wächter liest nur normale Shop-Seiten wie ein Besucher (robots.txt, Pause zwischen den
Seiten), nie Cardmarket, eBay oder Kleinanzeigen, und kauft nichts. Eine Seite selbst eintragen:

```toml
[[entry.watch]]
name = "Shopname"
url = "https://shop.example/produkt"
```

## Turnier-Meta (Limitless)

Der tägliche Lauf lädt die neuesten beendeten One-Piece-Turniere von [Limitless](https://play.limitlesstcg.com)
(ab 16 Spielern, höchstens 40 pro Tag) und speichert nur, welches Deck auf welchem Platz gelandet ist, keine Namen.
Daraus berechnet die App, welcher Leader wie oft im Top Cut steht (die besten 25 %, mindestens die Top 8):

- **Markt › Turnier-Meta** zeigt den Anteil je Leader in den letzten 14 Tagen, den Anteil davor und den Verlauf über 8 Wochen.
- **Im Aufwind** ist ein Leader, dessen Anteil mindestens auf das 1,5-Fache steigt und mindestens 3 % erreicht.
  Seine Leader-Karten (alle Versionen mit derselben Nummer, also auch Alt-Art und Manga) bekommen dann +10 Punkte im
  Kauf-Score. Das ersetzt `meta_rising` in der Watchlist nicht, sondern ergänzt es.
- Einstellungen unter `[meta]` in `config.toml`. Ist Limitless nicht erreichbar, läuft alles andere normal weiter.
- Das KI-Modell bekommt den Leader-Anteil als Merkmal (`meta_share`, nur aus Turnieren vor dem jeweiligen Tag).
  Solange noch keine Turnierdaten gesammelt sind, ignoriert das Training es einfach.

## Empfehlungs-Check und Regel-Vorschläge

Die App speichert jeden Tag ihre Empfehlungen und prüft 30 Tage später, wie sich die Preise entwickelt haben: je
Empfehlung, je Potenzial und für Kaufsignale je Art (Turnierkarten, Chase, Premium-Produkte, Promo- und
Sealed-Produkte). Ab 20 Fällen je Gruppe macht sie unter **Markt › Überblick** konkrete Vorschläge, zum Beispiel
„Kaufempfehlungen strenger machen: config.toml [plan] below_market = 0.15“, mit den Zahlen dazu. Geändert wird nichts
von selbst: Du entscheidest. Sobald 30 Tage eigener Cardmarket-Verlauf da sind, nimmt die App den echten
europäischen 90-Tage-Tiefstwert statt des umgerechneten US-Preises.

**UVP-Tabelle:** `[products.msrp_usd]` in `config.toml` enthält die UVP von Bandai je Produkt, jeweils mit Quelle.
Damit erkennt die App „nahe am UVP“ genauer (z. B. 29th Anniversary Edition 10 $, Ace & Sabo & Luffy 30 $).

## Display-Sniper (Cardmarket und eBay)

Englische Booster-Displays gibt es selten günstig, und eBay liegt meist 50 bis 100 Euro über Cardmarket. Deshalb ist **Cardmarket die Preisreferenz**. Cardmarket veröffentlicht jeden Morgen eine Preisliste für alle One-Piece-Produkte als frei zugängliche Datei (günstigstes Angebot und Trend). Die App lädt sie einmal am Tag. Dafür brauchst du kein Konto, und es wird nichts gescrapt.

**1. Cardmarket-Radar (läuft sofort, ohne Einrichtung):** Einmal am Morgen prüft die App alle englischen Displays auf Cardmarket. Liegt das günstigste Angebot mindestens 10 % unter dem Trend, kommt eine Nachricht mit Link. Die Preisliste entsteht nachts, das Angebot kann also schon verkauft sein.

**2. eBay-Sniper (braucht einen kostenlosen eBay-Entwicklerzugang):** Alle 30 Minuten zwischen 7 und 23:30 Uhr prüft die App die eBay.de-Angebote über die offizielle Schnittstelle (Browse API). Gemeldet wird nur, was **günstiger als Cardmarket** ist. Ein Angebot inklusive Versand muss beide Bedingungen erfüllen:

- mindestens 15 % unter dem Cardmarket-Trend,
- günstiger als das günstigste Cardmarket-Angebot plus 8 € Versand (`cardmarket_shipping_eur`).

Mit `max_price_eur` kannst du zusätzlich eine eigene Obergrenze setzen. Gemeldet werden neue Sofort-Kaufen-Angebote, Auktionen in ihrer letzten Stunde und Angebote mit „Preis vorschlagen“, die höchstens 10 % über der Grenze liegen.

Jeder eBay-Alert prüft Warnzeichen: Sprache nicht im Titel, falsche Packzahl (englische Displays haben 24 Booster; „36 Booster“ ist ein Warnzeichen), Verkäufer mit wenigen oder schlechten Bewertungen, Versand von außerhalb der EU (Zoll) und Preise unter der Hälfte des Cardmarket-Trends (Betrugsgefahr). Japanische, koreanische, chinesische, deutsche, französische und Asia-Displays, Cases, Sleeves und Einzelbooster werden aussortiert. Der erste Lauf je Display merkt sich nur die vorhandenen Angebote. Jedes Angebot wird höchstens einmal gemeldet.

Nach jedem Lauf steht unter Actions → „Display-Sniper“ eine Übersicht: eBay-Median, Cardmarket-Trend, Abstand zwischen beiden, günstigstes Cardmarket-Angebot und deine Kaufgrenze je Display.

**Beschreibung lesen:** Bevor ein Angebot gemeldet oder als günstigstes gezeigt wird, liest die App es einmal ganz (Beschreibung und Artikelmerkmale). Leere, geöffnete oder unvollständige Boxen und andere Sprachen fallen heraus, auch wenn der Titel nichts davon sagt.

### Angebots-Check: geprüfte englische und gegradete Karten

Dreimal am Tag (07:47, 13:47 und 19:47 Uhr Winterzeit, `offers.yml`) sucht die App zu jeder Karte der beiden Listen und zu den wichtigen Premium-Produkten auf eBay das günstigste Angebot, das sicher englisch und vollständig ist. Braucht denselben eBay-Zugang wie der Display-Sniper.

- **Richtige Version:** Viele Versionen teilen sich einen Kartencode und kosten zwischen 5 und 5.000 €. Der Titel muss die Version nennen (Manga, SP, Alt-Art, Winner Pack, Treasure Cup, Finalist …). Ist sie nicht eindeutig, zählt das Angebot nicht.
- **Sprache:** Titel, Artikelmerkmal „Sprache“ oder Beschreibung müssen Englisch sagen, und nichts davon darf eine andere Sprache nennen.
- **Vollständig und echt:** keine fehlenden Teile, kein Proxy, kein Knick, keine Sammel-Angebote; Beschreibungen ohne die Geschäftsbedingungen.
- **Gegradet:** eigene Suche in eBays Zustand „Bewertet“, Anbieter und Note aus eBays Feldern oder dem Titel. „PSA 10 Kandidat“ zählt nicht als gegradet.
- **Preis:** immer mit Versand nach Deutschland, nur aus der EU. Ist das Angebot günstiger als der bisherige Preis, rechnet die App damit. Liegt es bei einem Must-have am oder unter dem Kaufpreis, kommt eine Meldung mit Link, je Angebot einmal.

Must-haves prüft jeder Lauf, Nice-to-haves einmal am Tag. Einstellungen unter `[offers]` in `config.toml`.

### eBay-Zugang einrichten

1. Auf [developer.ebay.com](https://developer.ebay.com) mit deinem eBay-Konto beim Developers Program anmelden. Die Freigabe dauert etwa einen Werktag.
2. Unter „Application Keysets“ ein **Production**-Keyset anlegen.
3. eBay schaltet das Keyset erst frei, wenn du die Benachrichtigungen zu gelöschten eBay-Konten abonnierst oder dich davon befreien lässt. Unter „Alerts & Notifications“ → „Production“ → „Marketplace Account Deletion“ die Befreiung (Exemption) wählen, Grund „I do not persist eBay data“, und kurz beschreiben: privates Tool, liest nur öffentliche Angebote, speichert keine Daten von eBay-Nutzern. Die App speichert nur Angebotsdaten (Nummer, Titel, Preis, Datum, Prüfergebnis), keine Verkäuferdaten.
4. Im Repository unter Settings → Secrets and variables → Actions zwei Secrets anlegen:
   - `EBAY_CLIENT_ID` = App ID (Client ID) des Production-Keysets
   - `EBAY_CLIENT_SECRET` = Cert ID (Client Secret)
5. Unter Actions → „Display-Sniper“ und „Angebots-Check“ → „Run workflow“ einmal von Hand starten. In der App steht dann unter Zahnrad › Einrichtung „Fertig“.

Lehnt eBay die Suche mit einem Berechtigungsfehler ab, im Entwicklerforum nach Freigabe der Browse API fragen. Laut eBay-Support sind die meisten Browse-Methoden für alle offen.

### Displays pflegen

In `displays.toml` steht pro Display ein Eintrag mit Name, eBay-Suche und dem **exakten Cardmarket-Produktnamen** (`cardmarket`). Findet die App einen Namen nicht, schreibt sie Vorschläge ins Log. Selbst suchen:

```bash
gh release download data --pattern displays.sqlite.gz --dir data && gunzip -f data/displays.sqlite.gz
python -m opsniper cm-search "Battle"
```

Optional je Display:

- `max_price_eur`: eigene Obergrenze inklusive Versand, z. B. der Ladenpreis bei Release.
- `discount`: Abstand zum Cardmarket-Trend (Standard 0,15).
- `exclude`: zusätzliche Wörter, die im Titel nicht vorkommen dürfen.
- `expected_packs = 0` für Produkte ohne 24 Booster.
- `must_contain` / `must_contain_also`: Wörter, von denen der Titel je mindestens eines enthalten muss (z. B. Set-Name und „English“).
- `default_exclude = false`: Standard-Ausschlüsse abschalten, wenn ein Wort wie „Japanese“ zum offiziellen Namen gehört.
- `alert_existing = true`: auch beim ersten Lauf alle vorhandenen Angebote unter `max_price_eur` melden.

**Beispiel 4th Anniversary Set (Englisch):** Der Eintrag ist schon drin. Der Handel führt es als „Japanese 4th Anniversary Set - EN“ (Bandai 2873815, EAN 810199503820). Die App meldet jedes englische Angebot auf eBay bis 300 € inklusive Versand, auch Vorverkäufe, und schon beim ersten Lauf.

Fehlt der Cardmarket-Preis (neues Set noch nicht gelistet), meldet die App nur Angebote unter `max_price_eur`. Displays ohne `cardmarket`-Eintrag nutzen den eBay-Median als Notlösung.

### Kosten und Grenzen

- eBay erlaubt standardmäßig 5.000 Abfragen pro Tag. Der Display-Sniper braucht rund 1.000, der Angebots-Check höchstens 1.200 pro Lauf (meist nur der erste Lauf am Tag, danach wenige Hundert).
- Bei einem privaten Repository kosten die 34 Läufe pro Tag rund 1.050 der 2.000 freien Actions-Minuten im Monat. Für mehr Displays oder kürzere Abstände das Repository öffentlich machen (dann kostenlos; Secrets bleiben geheim, Berichte und Daten werden aber sichtbar) oder den Zeitplan in `.github/workflows/displays.yml` ändern.
- Die Cardmarket-Liste gibt es nur einmal am Tag. Einzelne Angebote auf Cardmarket kann die App nicht live verfolgen, denn Cardmarket nimmt keine neuen API-Anträge an.
- Neue eBay-Angebote erscheinen in der Schnittstelle teils erst nach einigen Minuten. Für die schnellsten Treffer zusätzlich in der eBay- und der Kleinanzeigen-App Suchen speichern und Benachrichtigungen einschalten.

## Befehle

```bash
python -m opsniper run            # täglicher Lauf: Sync, Analyse, Bericht, Alerts
python -m opsniper sync           # nur Preise laden
python -m opsniper scan           # Analyse und Bericht ohne Versand
python -m opsniper backfill       # Preis-Historie aus dem Archiv nachladen
python -m opsniper train          # KI-Modell trainieren und vergleichen
python -m opsniper model-info     # Kennzahlen des aktiven Modells
python -m opsniper backtest       # hätten sich die festen Signale gelohnt?
python -m opsniper displays       # Display-Sniper: Cardmarket-Radar und eBay (eBay braucht EBAY_CLIENT_ID/SECRET)
python -m opsniper offers         # Angebots-Check: englische, vollständige und gegradete Angebote auf eBay
python -m opsniper cm-search "Battle" # exakten Cardmarket-Produktnamen finden
python -m opsniper search "Luffy" # product_id finden
python -m opsniper test-telegram  # Testnachricht senden
python -m unittest discover -s tests
```

Für `backfill` und `train` vorher `pip install -r requirements-ml.txt`.

## Grenzen

- Die Kartenpreise sind **US-Marktpreise** von TCGplayer, umgerechnet mit dem EZB-Tageskurs. Cardmarket bietet keine offene API: Sprache (Flagge) und Kommentare der Angebote kann die App dort nicht selbst lesen. Vor dem Kauf den Englisch-Check machen.
- Die Auswertung von Kommentaren ist eine Wortsuche mit festen Regeln (`opsniper/offer_rules.json`), kein Verständnis des Textes. Bei teuren Käufen Kommentar und Fotos selbst ansehen.
- Das günstigste US-Angebot kann ein beschädigtes Exemplar sein.
- Der Grading-Check ist an gezeichneten Testfotos geprüft (Zentrierung meist auf einen halben Prozentpunkt genau, bei
  gewölbten Karten auf etwa zwei), nicht an vielen echten Karten. Die weißen und gelben Linien immer kurz ansehen.
- Die App liefert Signale, keine Garantie. Keine Anlageberatung.

---
name: release-kalender
description: Release-Kalender (calendar.toml) aktualisieren – neue englische One-Piece-Produkte, Vorbestellstarts, offizielle Preise und günstigste Vorbesteller aus Shops, die nach Deutschland liefern. Verwenden, wenn Franky nach neuen Produkten, Vorbestellungen, dem 4th Anniversary Set oder dem Kalender fragt. Läuft auch als tägliche geplante Aufgabe.
---

# Release-Kalender pflegen

## Ablauf

1. `calendar.toml` lesen: Felder stehen oben. `name` mit Code in eckigen Klammern wie bei Bandai,
   `kind` (Booster | Starter Deck | Premium | Promo-Set | Event), `release` oder `date` (JJJJ-MM-TT),
   `preorder_start`, `preorder` (Text), `price`, `contents`, `where`, `link`, `strategy`, `source` (Pflicht),
   `note`, `keep`, `[[entry.shops]]` mit `name`, `price_eur`, `url`.
2. **Offizielle Quellen** (nur lesen): en.onepiece-cardgame.com (Products, Events, News) und Premium Bandai.
   Produktseiten liefern Termin und UVP in US-Dollar.
3. **Shops**, die nach Deutschland liefern, und Preisvergleiche (idealo, Amazon.de). Cardmarket und
   Kleinanzeigen nie automatisiert abrufen, nur Links eintragen.
4. **Eintragen, nur mit Quelle:** neue Produkte als neuer `[[entry]]`, Termine und Preise aktualisieren,
   ausverkaufte Shops entfernen. Bestehende Einträge und Kommentare behalten. Nichts raten.
5. **Shops nur zum Ladenpreis.** Ein Eintrag unter `[[entry.shops]]` lässt die App „Jetzt vorbestellen“ zeigen.
   Deshalb nur Shops eintragen, bei denen man jetzt bestellen kann, zum UVP oder knapp darüber
   (Frankys Regel: nie über UVP vorbestellen). Angebote weit über UVP gehören als Hinweis in `preorder`,
   mit Stand-Datum.
6. **Tests beachten:** `tests/test_plan.py` liest die echte `calendar.toml` (EB-06-Eintrag mit „EAST BLUE“ im
   Namen, günstigstes Angebot 99 € aus dem Test). Nach der Änderung
   `python -c "import tomllib; tomllib.load(open('calendar.toml','rb'))"` und
   `python -m unittest discover -s tests`.
7. **Nur `calendar.toml` ändern.** Commit auf Deutsch, z. B. „Kalender: OP-20 Vorbestellung eingetragen“,
   vor dem Push `git fetch` und `git rebase origin/main` (andere Sitzungen pushen auch). Gibt es nichts Neues:
   nichts committen.

## Besonders wichtig

Das englische 4th Anniversary Set („Japanese 4th Anniversary Set - EN“, Bandai 2873815, EAN 810199503820):
jeden Shop melden, der es zum UVP oder bis höchstens 300 € inklusive Versand anbietet oder einen Vorverkauf
ankündigt. Solche Angebote stehen in der Antwort an Franky ganz oben.

## Ergebnis an Franky

Kurz auf Deutsch: Was ist neu (Produkt, Datum, günstigster Shop mit Preis und Link)? Gibt es nichts Neues,
nur „Keine neuen Release-Infos.“

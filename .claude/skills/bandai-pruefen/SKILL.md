---
name: bandai-pruefen
description: Offizielle Bandai-Seiten (en.onepiece-cardgame.com News, Events, Products und Premium Bandai) auf Reprints, beendete Promo-Ausgaben, neue Turnier-Preislisten und neue Premium-Produkte prüfen und die Regeln der App nachziehen (Phase 3). Verwenden für die wöchentliche Bandai-Prüfung oder wenn Franky nach Reprints, Kaufstopps oder neuen Bandai-Ankündigungen fragt.
---

# Bandai-Seiten prüfen

## Ablauf

1. **Stand ermitteln.** Kopfzeile „Stand …“ in `prize_cards.toml` und der letzte Commit, der mit „Bandai:“ beginnt
   (`git log --grep '^Bandai:' -1`). Neu ist, was danach erschienen ist.
2. **Lesen (nur lesen):** en.onepiece-cardgame.com News/Topics, Events, Products; Premium Bandai (USA) für
   One-Piece-Kartenprodukte.
3. **Einordnen und eintragen**, nur mit offizieller Bandai-Quelle (als Kommentar, `note` oder `source`):
   - **Reprint** (Bandai druckt eine Karte erneut oder gibt sie erneut aus, z. B. in Premium Collections, Prize Walls,
     bei Store-Events): Kartennummer in `config.toml` unter `[signals]` `reprint_numbers` aufnehmen. Das ist ein
     Kaufstopp (Strategie Regel 5). Turnier-Preiskarte in `prize_cards.toml`: zusätzlich `reissued = true`.
   - **Ausgabe beendet** (Event Packs, Store- oder Turnier-Promos): passende Karten in `watchlist.toml` mit
     `distribution_ended = true` markieren, wenn sie dort stehen, sonst nur im Bericht nennen.
   - **Neue Preislisten** (Treasure Cup, Regionals, Championship, Prize Wall): Skill `preiskarte-eintragen`.
   - **Neue Premium-Produkte, Anniversary-Sets, Events, Vorbestellstarts:** Skill `release-kalender`
     (nur offizielle Angaben, keine Shops).
4. **Prüfen:** geänderte TOML-Dateien laden, `python -m unittest discover -s tests`.
5. **Ausliefern:** `git fetch origin && git rebase origin/main`, Commit-Nachricht beginnt mit „Bandai:“,
   z. B. „Bandai: Reprint OP05-119 als Kaufstopp, Treasure Cup Januar eingetragen“, dann pushen.
   Gibt es nichts Neues: nichts committen.

## Grenzen

- Nur `config.toml`, `watchlist.toml`, `prize_cards.toml` und `calendar.toml` ändern.
- Fan-Seiten und Leaks höchstens als Hinweis im Bericht, nie als Quelle für Einträge.
- Nie etwas kaufen, keine Formulare, keine Konten, niemanden anschreiben. Cardmarket und Kleinanzeigen nicht
  automatisiert abrufen.

## Ergebnis an Franky

Kurz auf Deutsch, Reprints und Kaufstopps zuerst, dann beendete Ausgaben, neue Preiskarten, neue Premium-Produkte,
jeweils mit Link zur Bandai-Seite. Gibt es nichts Neues, nur „Keine neuen Bandai-Infos.“

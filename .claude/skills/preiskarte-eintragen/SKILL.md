---
name: preiskarte-eintragen
description: Neue englische Turnier-Preiskarten (Treasure Cup, Regionals, Championship, Prize Wall, Store-Events) in prize_cards.toml eintragen oder `reissued` setzen. Verwenden, wenn Franky eine Preisliste, ein Event oder einzelne Preiskarten nennt, oder wenn die App unter „noch nicht gelistet“ einen ähnlichen Eintrag zeigt.
---

# Preiskarte eintragen

Ziel: Der Preiskarten-Radar (`opsniper/prize.py`) findet die Karte bei TCGplayer und vergibt die richtigen Sterne.

## Ablauf

1. **Quelle lesen.** Offizielle Preisliste des Events auf en.onepiece-cardgame.com (Events-Seite) oder die
   Angaben von Franky. Nur eintragen, was dort steht: Kartennummer, Charakter, Platzierung, Event. Nichts raten.
2. **Format prüfen.** Kopf von `prize_cards.toml` lesen. Felder: `name`, `event`, `placement`
   („Top 4“, „Top 8“, „Top 16“, „Top 32“, „Top 64“ oder „Serial“), `number`, `name_contains`, `name_excludes`,
   `reissued`, `search`, `note`. Neue Karten in den passenden Abschnitt (`# --- Event ---`) einsortieren.
3. **TCGplayer-Namen finden.** `python -m opsniper search "<Nummer>"` zeigt die Versionen einer Nummer mit Namen.
   `name_contains` so wählen, dass genau die Preiskarten-Version passt (z. B. „Regional“, „Treasure Cup“,
   „Top 16“), nicht die normale Karte. Ohne lokale Datenbank: die Datenbank zuerst mit
   `bash scripts/storage.sh restore` holen. Geht das nicht, `name_contains` aus der Preisliste ableiten und im
   Ergebnis sagen, dass der Abgleich erst nach dem nächsten Lauf sichtbar ist. Nennt TCGplayer das Event nicht im
   Namen (Gruppe „One Piece Promotion Cards“), stattdessen `product_id` setzen.
4. **`reissued` setzen**, wenn Bandai die Karte nachweislich erneut ausgibt (Prize Wall, Store Treasure Cup,
   mehrere Platzierungen oder Events). Das kostet einen Stern. Die Regel muss gleich bleiben wie im
   Strategie-Dokument, Tab „Preiskarten ab Top 64“.
5. **Kopfzeile aktualisieren:** „Stand TT.MM.JJJJ“ oben in `prize_cards.toml`.
6. **Prüfen:** `python -c "import tomllib; tomllib.load(open('prize_cards.toml','rb'))"` und
   `python -m unittest discover -s tests`.
7. **Ausliefern** mit dem Skill `version-ausliefern` (kleine Änderung: ohne Versionssprung), Commit-Nachricht
   auf Deutsch, z. B. „Preiskarten: Treasure Cup Januar 2027 eingetragen“.

## Ergebnis an Franky

Kurz auf Deutsch: welche Karten neu sind (Nummer, Charakter, Platzierung, Event) und welche er sich ansehen
sollte. Wenn eine Karte schon jetzt unter dem Marktpreis liegt, das zuerst nennen.

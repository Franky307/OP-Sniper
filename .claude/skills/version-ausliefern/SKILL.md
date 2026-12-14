---
name: version-ausliefern
description: Änderungen am OP Sniper sauber ausliefern – Tests, App im Handy-Format prüfen, Versionsnummern, CLAUDE.md und README nachziehen, deutsch committen, mit origin/main abgleichen, pushen und den App-Bau kontrollieren. Verwenden am Ende jeder Arbeit, die Code, App oder Konfiguration ändert.
---

# Version ausliefern

## 1. Prüfen

- `python -m unittest discover -s tests` muss grün sein. Neue Logik bekommt Tests. Vor jedem `git commit` läuft
  das zusätzlich automatisch (Hook in `.claude/settings.json`).
- **App geändert (`app/`)?** Dann im Handy-Format ansehen:
  1. `bash scripts/build_app.sh` (holt die echten Daten aus dem Release `data`, nur REST-API).
  2. `python3 -m http.server 8765 --directory _site &`
  3. `node scripts/smoke_app.js http://localhost:8765` (Playwright ist in Claude-Code-Sitzungen vorinstalliert,
     sonst `NODE_PATH=$(npm root -g)` setzen). Der Test muss „bestanden“ melden.
  4. Bei Design-Änderungen Screenshots in Handygröße (iPhone 13, hell und dunkel) machen und selbst ansehen,
     bevor du committest. TCGplayer-Bilder und externe Seiten sind in der Sitzung oft gesperrt: Bilder dann per
     `page.route` durch Platzhalter ersetzen.
  5. `_site/` nie committen (steht in `.gitignore`).

## 2. Versionen und Doku

Nur bei neuen Funktionen (nicht bei Kalender- oder Katalogpflege):
- `opsniper/__init__.py` `__version__` erhöhen.
- App geändert: `APP_VERSION` in `app/index.html` und den Cache-Namen in `app/sw.js` (`op-sniper-vN`) erhöhen,
  sonst bekommt das Handy die alte Version aus dem Cache.
- `CLAUDE.md`: Architektur-Eintrag des Moduls und die Ausbaustufen-Liste aktualisieren.
- `README.md`: Benutzertexte auf Deutsch, so dass Franky ohne Code versteht, was neu ist.

## 3. Commit und Push

- Commit-Nachricht auf Deutsch: Titelzeile, was sich für Franky ändert (mit Version in Klammern bei neuen
  Funktionen), darunter kurze Stichpunkte.
- Andere Sitzungen und die App (wishlist.json) pushen auch: vor dem Push
  `git fetch origin && git rebase origin/main`, danach Tests noch einmal, dann `git push origin main`.
- Keine Geheimnisse ins Repository (Telegram, eBay, Tokens nur als GitHub-Secrets).

## 4. Nach dem Push

- Bei Änderungen an `app/`, `calendar.toml` oder `wishlist.json` startet „App aktualisieren“. Status prüfen:
  `gh api "repos/Franky307/op-sniper/actions/runs?per_page=5" --jq '.workflow_runs[] | [.name, .status, .conclusion, .html_url] | @tsv'`
- Schlägt ein Workflow fehl, bekommt Franky automatisch eine Telegram-Nachricht. Trotzdem selbst nachsehen und
  den Fehler beheben oder ihm sagen, was zu tun ist.

## 5. Bericht an Franky

Kurz auf Deutsch: was neu ist, was er tun muss (z. B. einen Workflow starten, ein Secret setzen), was offen ist.

---
name: display-eintragen
description: Ein englisches Booster-Display oder Premium-Set in displays.toml aufnehmen, damit der Display-Sniper eBay und Cardmarket beobachtet. Verwenden, wenn Franky ein Display, Set oder Sammlerprodukt „snipen“, „beobachten“ oder mit Höchstpreis melden lassen will.
---

# Display eintragen

Der Display-Sniper (`opsniper/displays.py`, Workflow `displays.yml`, alle 30 Minuten) liest `displays.toml`.

## Ablauf

1. **Kopf von `displays.toml` lesen**: Felder `name`, `query`, `set_name`, `cardmarket`, `max_price_eur`,
   `discount`, `expected_packs`, `exclude`, `note`, für Sonderfälle `must_contain`, `must_contain_also`,
   `default_exclude`, `alert_existing`.
2. **Booster-Display eines Sets:** `name` = „<Code> <englischer Set-Name>“, `set_name` = englischer Set-Name
   (damit findet die App das Display auf Cardmarket automatisch), `query` nach dem Muster der vorhandenen
   Einträge: `One Piece ("<Set-Name>",<CODE ohne Bindestrich>,<CODE>) (Display,Box)`.
   Premium Booster haben andere Packzahlen: `expected_packs = 0`, wenn unklar.
3. **Sammlerprodukt mit fester Grenze** (wie das 4th Anniversary Set): `max_price_eur` inklusive Versand,
   `alert_existing = true`, eigene `must_contain`/`exclude`-Listen, `default_exclude = false`, wenn
   „Japanese“ im offiziellen Namen steht. Den vorhandenen Eintrag „4th Anniversary Set (Englisch)“ als Vorlage nehmen.
4. **Cardmarket-Name** nur über die öffentliche Tagesdatei: `python -m opsniper cm-search "<Wort>"`.
   Cardmarket nie scrapen.
5. **Must-have?** Displays aus `displays.toml` sind automatisch Must-have (`plan.display_plans`). Gehört es nicht
   dazu, Franky fragen, bevor du es einträgst.
6. **Prüfen:** TOML laden und `python -m unittest discover -s tests`.
7. **Ausliefern** mit `version-ausliefern`, Commit-Nachricht z. B. „Displays: OP-20 aufgenommen“.

## Hinweise

- Der erste Lauf je Display ist ein Basislauf ohne Alerts (außer bei `alert_existing`).
- eBay nur über die Browse API, keine Verkäuferdaten speichern.

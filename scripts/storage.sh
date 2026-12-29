#!/usr/bin/env bash
# Database and model live as files in the GitHub release "data" (gzip-compressed database).
# A release asset may be up to 2 GB, far more than a git file. The daily report becomes the release notes,
# so it is readable on the release page and in the GitHub app.
#
# Usage: scripts/storage.sh restore | save      (needs GH_TOKEN in the environment)
set -euo pipefail

TAG="${RELEASE_TAG:-data}"
mkdir -p data models reports

# GitHub answers uploads now and then with HTTP 500: try up to three times before the run fails.
upload() {
  local attempt
  for attempt in 1 2 3; do
    if gh release upload "$TAG" "$@" --clobber; then
      return 0
    fi
    echo "Hochladen fehlgeschlagen (Versuch $attempt von 3), neuer Versuch in $((attempt * 15)) Sekunden."
    sleep $((attempt * 15))
  done
  return 1
}

case "${1:-}" in
  restore)
    if gh release view "$TAG" > /dev/null 2>&1; then
      gh release download "$TAG" --pattern "opsniper.sqlite.gz" --dir data --clobber || true
      gh release download "$TAG" --pattern "model.pkl" --dir models --clobber || true
      gh release download "$TAG" --pattern "model.json" --dir models --clobber || true
      if [ -f data/opsniper.sqlite.gz ]; then
        gunzip -f data/opsniper.sqlite.gz
      fi
    elif git ls-remote --exit-code --heads origin data > /dev/null 2>&1; then
      # Version 0.1 kept the database in the branch "data": take it over once.
      git fetch --depth=1 origin data
      git cat-file blob FETCH_HEAD:opsniper.sqlite > data/opsniper.sqlite || rm -f data/opsniper.sqlite
    fi
    ls -la data models
    ;;
  save)
    if [ ! -f data/opsniper.sqlite ]; then
      echo "Keine Datenbank zum Speichern." >&2
      exit 1
    fi
    gzip -c -9 data/opsniper.sqlite > /tmp/opsniper.sqlite.gz
    if ! gh release view "$TAG" > /dev/null 2>&1; then
      gh release create "$TAG" --title "Sniper-Daten" --notes "Wird automatisch aktualisiert." --latest=false
    fi
    files=(/tmp/opsniper.sqlite.gz)
    for f in models/model.pkl models/model.json reports/app-daily.json reports/app-cards.json; do
      if [ -f "$f" ]; then files+=("$f"); fi
    done
    upload "${files[@]}"
    if [ -f reports/latest.md ]; then
      gh release edit "$TAG" --notes-file reports/latest.md
    fi
    ;;
  restore-displays)
    if gh release view "$TAG" > /dev/null 2>&1; then
      gh release download "$TAG" --pattern "displays.sqlite.gz" --dir data --clobber || true
      if [ -f data/displays.sqlite.gz ]; then gunzip -f data/displays.sqlite.gz; fi
      # for the daily message: the same buying list as in the app
      gh release download "$TAG" --pattern "app-displays.json" --dir data --clobber || true
      gh release download "$TAG" --pattern "app-offers.json" --dir data --clobber || true
    fi
    ;;
  save-displays)
    if [ ! -f data/displays.sqlite ]; then
      echo "Keine Display-Datenbank zum Speichern."
      exit 0
    fi
    gzip -c -9 data/displays.sqlite > /tmp/displays.sqlite.gz
    if ! gh release view "$TAG" > /dev/null 2>&1; then
      gh release create "$TAG" --title "Sniper-Daten" --notes "Wird automatisch aktualisiert." --latest=false
    fi
    files=(/tmp/displays.sqlite.gz)
    if [ -f data/app-displays.json ]; then files+=(data/app-displays.json); fi
    upload "${files[@]}"
    ;;
  restore-preorders)
    mkdir -p data
    if gh release view "$TAG" > /dev/null 2>&1; then
      gh release download "$TAG" --pattern "preorders-state.json" --dir data --clobber || true
      gh release download "$TAG" --pattern "app-daily.json" --dir data --clobber || true
    fi
    ;;
  save-preorders)
    if [ ! -f data/preorders-state.json ]; then
      echo "Kein Stand der Vorbestellungen zum Speichern."
      exit 0
    fi
    if ! gh release view "$TAG" > /dev/null 2>&1; then
      gh release create "$TAG" --title "Sniper-Daten" --notes "Wird automatisch aktualisiert." --latest=false
    fi
    upload data/preorders-state.json
    ;;
  restore-offers)
    mkdir -p data
    if gh release view "$TAG" > /dev/null 2>&1; then
      for f in app-daily.json app-cards.json offers-state.json; do
        gh release download "$TAG" --pattern "$f" --dir data --clobber || true
      done
    fi
    ;;
  save-offers)
    files=()
    for f in data/offers-state.json data/app-offers.json; do
      if [ -f "$f" ]; then files+=("$f"); fi
    done
    if [ ! -f data/app-offers.json ]; then
      echo "Kein neuer Angebots-Check zum Speichern."
      exit 0
    fi
    upload "${files[@]}"
    ;;
  *)
    echo "Aufruf: scripts/storage.sh restore|save und dasselbe mit -displays, -preorders, -offers" >&2
    exit 2
    ;;
esac

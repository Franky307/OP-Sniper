#!/usr/bin/env bash
# Builds the phone app for GitHub Pages: the files from app/ plus the newest data from the release "data".
set -euo pipefail
TAG="${RELEASE_TAG:-data}"
rm -rf _site
mkdir -p _site/data
cp -r app/. _site/
if gh release view "$TAG" > /dev/null 2>&1; then
  gh release download "$TAG" --pattern "app-daily.json" --dir _site/data --clobber || true
  gh release download "$TAG" --pattern "app-displays.json" --dir _site/data --clobber || true
  gh release download "$TAG" --pattern "app-cards.json" --dir _site/data --clobber || true
fi
[ -f _site/data/app-daily.json ] && mv _site/data/app-daily.json _site/data/daily.json
[ -f _site/data/app-displays.json ] && mv _site/data/app-displays.json _site/data/displays.json
[ -f _site/data/app-cards.json ] && mv _site/data/app-cards.json _site/data/cards.json
# Must-have/Nice-to-have chosen in the app: also readable on devices without a GitHub token
[ -f wishlist.json ] && cp wishlist.json _site/data/wishlist.json
# Calendar (calendar.toml) merged with the releases found automatically: changes to the calendar show up at once.
python3 -m opsniper --calendar calendar.toml app-releases --daily _site/data/daily.json --out _site/data/releases.json
touch _site/.nojekyll
ls -la _site _site/data

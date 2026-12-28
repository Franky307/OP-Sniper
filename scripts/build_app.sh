#!/usr/bin/env bash
# Builds the phone app for GitHub Pages: the files from app/ plus the newest data from the release "data".
# Uses only the GitHub REST API (gh api), so it also works in Claude Code sessions, where GraphQL is blocked.
set -euo pipefail
TAG="${RELEASE_TAG:-data}"
REPO="${GITHUB_REPOSITORY:-$(git remote get-url origin | sed -E 's#^.*github\.com[:/]##; s#\.git$##')}"
rm -rf _site
mkdir -p _site/data
cp -r app/. _site/

# asset name in the release -> file name in the app
download() {
  local id
  id=$(gh api "repos/${REPO}/releases/tags/${TAG}" --jq ".assets[] | select(.name == \"$1\") | .id" 2>/dev/null || true)
  if [ -n "$id" ]; then
    gh api -H "Accept: application/octet-stream" "repos/${REPO}/releases/assets/${id}" > "_site/data/$2" || rm -f "_site/data/$2"
  fi
}
download app-daily.json daily.json
download app-displays.json displays.json
download app-cards.json cards.json
download app-offers.json offers.json
# Must-have/Nice-to-have chosen in the app: also readable on devices without a GitHub token
[ -f wishlist.json ] && cp wishlist.json _site/data/wishlist.json
# Purchases from the app's "Gekauft" button and the monthly budget: readable on devices without a token
[ -f purchases-app.json ] && cp purchases-app.json _site/data/purchases.json
# English prices checked in the app ("Englisch-Check") and the rules for reading offer texts
[ -f cm-check.json ] && cp cm-check.json _site/data/checks.json
cp opsniper/offer_rules.json _site/data/offer-rules.json
# Calendar (calendar.toml) merged with the releases found automatically: changes to the calendar show up at once.
python3 -m opsniper --calendar calendar.toml app-releases --daily _site/data/daily.json --out _site/data/releases.json
# Priority and buying time for everything: "Jetzt kaufen" and "Unter Beobachtung"
python3 -m opsniper --config config.toml --purchases-app purchases-app.json --checks cm-check.json app-plan \
  --daily _site/data/daily.json --displays-json _site/data/displays.json --releases _site/data/releases.json \
  --offers-json _site/data/offers.json --out _site/data/plan.json
# Settings for the app: public key for push messages
python3 -m opsniper --config config.toml app-config --out _site/data/config.json
touch _site/.nojekyll
ls -la _site _site/data

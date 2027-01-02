#!/usr/bin/env bash
# Exit 0 if app, rules and scripts are the same as in the last successful app build, so only data changed since then.
# Used by app.yml: a failing click test must not keep new prices from the phone (30.12.2026: three days without an update).
set -euo pipefail
last=$(gh api "repos/${GITHUB_REPOSITORY}/actions/workflows/app.yml/runs?status=success&per_page=1" --jq '.workflow_runs[0].head_sha // ""')
[ -n "$last" ] || exit 1
git fetch --quiet --depth=1 origin "$last"
git diff --quiet "$last" HEAD -- app opsniper scripts

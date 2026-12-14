#!/usr/bin/env bash
# Telegram message when a workflow run fails. Only on the change from working to failing: if the previous
# completed run of the same workflow had already failed, you were told then (no message every 30 minutes).
# Needs TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GH_TOKEN (permission actions: read), GITHUB_* from the runner.
set -uo pipefail

if [ -z "${TELEGRAM_BOT_TOKEN:-}" ] || [ -z "${TELEGRAM_CHAT_ID:-}" ]; then
  echo "Kein Telegram-Bot eingerichtet: keine Meldung."
  exit 0
fi

run_url="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
previous=""
if [ -n "${GH_TOKEN:-}" ]; then
  workflow_id=$(gh api "repos/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}" --jq '.workflow_id' 2>/dev/null || true)
  if [ -n "$workflow_id" ]; then
    previous=$(gh api "repos/${GITHUB_REPOSITORY}/actions/workflows/${workflow_id}/runs?status=completed&per_page=5" \
      --jq "[.workflow_runs[] | select(.id != ${GITHUB_RUN_ID})][0].conclusion // \"\"" 2>/dev/null || true)
  fi
fi

if [ "$previous" = "failure" ]; then
  echo "Der vorige Lauf ist auch schon fehlgeschlagen: bereits gemeldet."
  exit 0
fi

text="⚠️ OP Sniper: „${GITHUB_WORKFLOW}“ ist fehlgeschlagen.
Die App zeigt so lange den letzten Stand. Details: ${run_url}"
curl -sS -m 20 "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
  --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
  --data-urlencode "text=${text}" \
  --data-urlencode "disable_web_page_preview=true" > /dev/null \
  && echo "Fehler per Telegram gemeldet." || echo "Telegram nicht erreichbar."
exit 0

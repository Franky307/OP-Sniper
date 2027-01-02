#!/usr/bin/env bash
# Push message to the app and/or Telegram when a workflow run fails. Only on the change from working to failing:
# if the previous completed run of the same workflow had already failed, you were told then (no message every
# 30 minutes). Uses WEBPUSH_PRIVATE_KEY + WEBPUSH_SUBSCRIPTIONS and/or TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID,
# GH_TOKEN and GITHUB_* from the runner.
set -uo pipefail

push_ready=""
[ -n "${WEBPUSH_PRIVATE_KEY:-}" ] && [ -n "${WEBPUSH_SUBSCRIPTIONS:-}" ] && push_ready=1
telegram_ready=""
[ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ] && telegram_ready=1
if [ -z "$push_ready" ] && [ -z "$telegram_ready" ]; then
  echo "Weder Push noch Telegram eingerichtet: keine Meldung."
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

effect="Die App zeigt so lange den letzten Stand."
[ "${PUBLISHED:-}" = "true" ] && effect="Die Preise in der App sind trotzdem aktuell."
text="⚠️ OP Sniper: „${GITHUB_WORKFLOW}“ ist fehlgeschlagen.
${effect} Sag Claude Bescheid. <a href=\"${run_url}\">Details auf GitHub</a>"
if [ -n "$push_ready" ]; then
  python3 -c "import pywebpush" 2>/dev/null || pip install --quiet pywebpush > /dev/null 2>&1 || true
fi
if python3 -m opsniper notify-text "$text"; then
  echo "Fehler gemeldet."
elif [ -n "$telegram_ready" ]; then
  curl -sS -m 20 "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
    --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
    --data-urlencode "text=OP Sniper: ${GITHUB_WORKFLOW} ist fehlgeschlagen. ${run_url}" > /dev/null \
    && echo "Fehler per Telegram gemeldet." || echo "Telegram nicht erreichbar."
fi
exit 0

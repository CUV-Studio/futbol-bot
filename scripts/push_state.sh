#!/usr/bin/env bash
# Commit + push del estado con reintentos (2, 5 y 10 s). Se usa en el paso final `if: always()`.
set -uo pipefail
MSG="${1:-state}"
cd state 2>/dev/null || exit 0
git add -A
git diff --cached --quiet || git commit --quiet -m "state: $MSG"
for wait in 0 2 5 10; do
  sleep "$wait"
  if git ls-remote --exit-code --heads origin bot-state >/dev/null 2>&1; then
    git pull --quiet --rebase origin bot-state || { git rebase --abort; continue; }
  fi
  if git push --quiet origin HEAD:bot-state; then exit 0; fi
done
echo "::error::No se pudo pushear el estado"
exit 1

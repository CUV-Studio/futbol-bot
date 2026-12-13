#!/usr/bin/env bash
# Clona la rama huérfana bot-state en ./state; si no existe, la crea vacía.
set -euo pipefail
REMOTE="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
if git ls-remote --exit-code --heads "$REMOTE" bot-state >/dev/null 2>&1; then
  git clone --quiet --depth 20 --branch bot-state "$REMOTE" state
else
  mkdir -p state && cd state
  git init --quiet -b bot-state
  git remote add origin "$REMOTE"
  echo "# Estado del bot (rama generada automáticamente, no editar a mano)" > README.md
  cd ..
fi
cd state
git config user.name "football-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

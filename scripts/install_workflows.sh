#!/bin/sh
# Installiert Workflows wenn PAT mit workflows-Scope vorhanden
if gh auth status 2>&1 | grep -q "workflows"; then
  git add .github/workflows/
  git commit -m "ci: workflows" && git push && echo "Workflows gepusht"
else
  echo "Kein PAT – manuell: GitHub Web-UI -> .github/workflows/ci.yml erstellen (Inhalt aus Datei)"
  ls .github/workflows/
fi

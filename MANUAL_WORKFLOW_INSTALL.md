# Manueller Workflow-Import (erforderlich)

GitHub App-Token hat keine `workflows` Permission – Workflows müssen manuell installiert werden:

1. Im Web-UI: `.github/workflows/ci.yml` + `.github/workflows/free-catalog-refresh.yml` erstellen (Inhalt aus lokalem Checkout).
2. Alternativ: `gh` mit PAT (Scope `workflows`) oder Owner-Push:
   ```
   gh auth login  # PAT mit workflows
   git add .github/workflows/
   git commit -m "ci: workflows"
   git push
   ```
3. Danach: `Settings > Actions > Secrets > OPENROUTER_API_KEY` setzen für Live-Smoke.

Bereits gepusht: `scripts/validate_routes.py`, `dependabot.yml`, Issue-Template, Badges.

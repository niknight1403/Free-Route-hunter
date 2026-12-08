# Free Route Hunter
[![CI](https://github.com/niknight1403/Free-Route-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/niknight1403/Free-Route-hunter/actions/workflows/ci.yml)
![Free Only](https://img.shields.io/badge/policy-STRICT__FREE__ONLY-brightgreen)
![Catalog 2026-11-29](https://img.shields.io/badge/catalog-2026--11--29-blue)

Ein Python-Runner für kostenlose Routenketten mit Failover, SQLite-TTL-Cache, JSON-Ausgabeprüfung und lokalem Telemetrie-Scoring.

## Schnellstart

Der Runner nutzt nur die Python-Standardbibliothek. Für die Tests wird `pytest` benötigt.

```bash
python route_hunter_runner.py --list-routes
python route_hunter_runner.py "Fasse die wichtigsten Punkte zusammen" --chain default_reasoning_chain
python route_hunter_runner.py "Recherchiere Ada Lovelace" --chain research_and_grounding_chain --api-params '{"title":"Ada Lovelace","q":"Ada Lovelace"}'
python route_hunter_runner.py "Fasse das Wetter kurz zusammen" --chain weather_briefing_chain --api-params '{"latitude":52.52,"longitude":13.41,"current":"temperature_2m,precipitation,wind_speed_10m"}'
python -m pytest -q
python scripts/validate_routes.py
```

OpenRouter ist optional und benötigt `OPENROUTER_API_KEY` in der lokalen Umgebung. Der Runner verwendet ausschließlich `openrouter/free` oder explizit mit `:free` markierte Modelle.

## CI & Katalog-Pflege

- **CI:** `.github/workflows/ci.yml` + `catalog-refresh.yml` (manuell im Web-UI importieren – App-Token blockiert `workflows`-Push, siehe `MANUAL_WORKFLOW_INSTALL.md`). Lokal läuft dieselbe Prüfung als `pre-push` Hook (`python scripts/validate_routes.py && unittest`).
- **Dependabot:** `.github/dependabot.yml` (pip weekly).
- **Katalog-Freshness:** `scripts/validate_routes.py` warnt bei `catalog_checked_at >30d`; `scripts/catalog_refresh.py` erzeugt `ISSUE_catalog_refresh.md` und kann als Cron laufen.

## Neue Werkzeuge (2.1.1)

- `python scripts/catalog_refresh.py --live`: öffentlicher OpenRouter-Katalogabgleich, prüft explizite Gratisvarianten, Preise und Textausgabe. Meldet neue Kandidaten und nicht bestätigte konfigurierte Modelle; ändert keine Konfiguration und benötigt keinen API-Key.
- `python scripts/catalog_refresh.py --catalog-file catalog.json`: derselbe Audit für zuvor bezogene Metadaten.
- `python route_hunter_runner.py "Fasse die Literatur zusammen" --chain scholarly_research_chain --api-params '{"query":"machine learning","rows":3,"select":"DOI,title"}'`: öffentliche Crossref-Metadaten mit kostenloser LLM-Synthese. Externe Dienste bleiben kontingentabhängig; keine kostenpflichtige Crossref-Option.

Der Katalogaudit ist keine authentifizierte Inferenzprüfung. Neue Kandidaten werden nicht automatisch freigeschaltet. Das vollständige Katalog-Prüfdatum bleibt bis zum bestätigten vollständigen Abgleich unverändert.

## Route-Sicherheit

- Routen müssen `cost: 0` und `free_only: true` setzen.
- Cache/Metriken in `./data/route_hunter_cache.db`.

## Tests

`pytest -v` ohne Netzwerk; externe Routen brauchen Provider-Kontingente.

## OpenAI-kompatibler Router (2.1)

`python route_hunter_runner.py --serve` startet das zentrale Routing für
Agentforge2 und BYOK-Frontends. Die [Anleitung](docs/unified-routing.md)
enthält den sicheren lokalen Start, Compose, LiteLLM, den Free-only-Header und
die ausdrücklich zu aktivierende Prepaid-Reserve. Die bestehenden CLI-Ketten
bleiben strikt kostenlos und verwenden keine Prepaid-Routen.

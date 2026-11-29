# Free Route Hunter

Ein Python-Runner für kostenlose Routenketten mit Failover, SQLite-TTL-Cache, JSON-Ausgabeprüfung und lokalem Telemetrie-Scoring.

## Schnellstart

Der Runner nutzt nur die Python-Standardbibliothek. Für die Tests wird `pytest` benötigt.

```bash
python route_hunter_runner.py --list-routes
python route_hunter_runner.py "Fasse die wichtigsten Punkte zusammen" --chain default_reasoning_chain
python route_hunter_runner.py "Recherchiere Ada Lovelace" --chain research_and_grounding_chain --api-params '{"title":"Ada Lovelace","q":"Ada Lovelace"}'
python -m pytest -q
```

OpenRouter ist optional und benötigt `OPENROUTER_API_KEY` in der lokalen Umgebung. Der Runner verwendet ausschließlich `openrouter/free` oder explizit mit `:free` markierte Modelle. Der vorhandene `API_KEY` wird nicht verwendet. Provider-Kontingente können sich ändern; die RPM/RPD-Werte in `routes.json` sind lokale Schutzlimits, keine Garantie des Providers.

## Route-Sicherheit

- Routen müssen `cost: 0` und `free_only: true` setzen. Modelle/Endpunkte mit unbekanntem Status bleiben deaktiviert.
- LLM-generierte Vorschläge werden gegen Pflichtfelder, Kosten, Secret-Muster und Schema geprüft und in `generated/routes_patch.json` abgelegt. Jeder Vorschlag bleibt `unverified_or_local` und benötigt manuelle Prüfung/Aktivierung.
- MCP-Prozesse werden nur für ausdrücklich auf `status: "active"` gesetzte, konfigurierte Routen gestartet. Generierte MCP-Routen werden nie direkt ausgeführt. Für bewusst aktivierte `tools/call`-, `resources/read`- oder `prompts/get`-Schritte braucht die Route zusätzlich eine exakte Allowlist (`allowed_tools`, `allowed_resource_uris` oder `allowed_prompts`). Für eine manuell geprüfte generierte MCP-Route müssen `status: "active"` und `approved: true` gesetzt sein. Der Prozess läuft ohne Shell und ohne Projekt-Secrets in der Child-Umgebung, mit festem Timeout.
- Cache und Route-Metriken liegen lokal in `./data/route_hunter_cache.db`. Der Cache kann Prompt-Inhalte enthalten; für vertrauliche Eingaben kann `ttl_seconds` auf `0` nicht gesetzt werden, daher den Cache-Pfad in einem geschützten lokalen Verzeichnis halten und die Datenbank bei Bedarf löschen.

## Tests

`pytest -v` führt Tests ohne echte Netzwerkaufrufe aus. Für externe Routen sind zusätzlich reale Provider-Kontingente, Zugangsdaten und lokale MCP-Binaries erforderlich; diese werden in den Unit-Tests nicht benötigt.

# Einheitliches Modellrouting

Free Route Hunter stellt eine OpenAI-kompatible Basis-URL für Agentforge2,
Open WebUI oder einen optionalen LiteLLM-Proxy bereit. Anbieter-Keys bleiben
ausschließlich am Router. Die Clients bekommen den separaten `MASTER_ROUTER_KEY`.

| Modellauswahl | Pfad |
| --- | --- |
| `auto` | Cloud Free, dann Ollama, erst danach eine explizit freigegebene Prepaid-Reserve |
| `free` | Cloud Free, dann Ollama; nie Prepaid |
| `local` | Nur Ollama, auch ohne Internet |
| Konkrete ID aus `GET /v1/models` | Bewusst gewählte, freigegebene Route |

Die Verfügbarkeit der kostenlosen Anbieter kann sich ändern. Groq, Cerebras
und Google erst mit `ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED=true` aktivieren,
wenn die verwendeten Anbieterprojekte bzw. Schlüssel keine Nutzungskosten
auslösen können. Für OpenRouter Free genügt der Schlüssel; das Modell
[`openrouter/free`](https://openrouter.ai/openrouter/free) und die geprüften
kostenlosen Modellvarianten sind von bezahlten Modell-IDs getrennt.
Das Auslesen der Modellliste ist kein erfolgreicher Inferenztest.

## Lokal starten

```bash
cp .env.example .env
chmod 600 .env
# Trage eigene Schlüssel aus dem Secret-Store ein.
set -a
. ./.env
set +a
python route_hunter_runner.py --serve
```

Der Default ist `127.0.0.1:8787`. Bei einem lokalen Einzelplatz kann man den
leeren Master-Key ausdrücklich mit
`ROUTER_ALLOW_UNAUTHENTICATED_LOCALHOST=true` erlauben. Für jedes nicht rein
lokale Setup muss die Authentifizierung aktiv bleiben. Nutze TLS für
Netzwerkzugriff außerhalb eines kontrollierten privaten Netzes. `/health`
verwendet bei gesetztem Key denselben Bearer-Header wie die API.
Die Beispiele sind dann:

```bash
curl -fsS -H "Authorization: Bearer ${MASTER_ROUTER_KEY}" \
  http://127.0.0.1:8787/health
curl -fsS -H "Authorization: Bearer ${MASTER_ROUTER_KEY}" \
  http://127.0.0.1:8787/v1/models
curl -fsS -H "Authorization: Bearer ${MASTER_ROUTER_KEY}" \
  -H 'Content-Type: application/json' \
  -d '{"model":"local","messages":[{"role":"user","content":"Antworte nur mit OK."}],"max_tokens":12}' \
  http://127.0.0.1:8787/v1/chat/completions
```

Der letzte Aufruf braucht eine laufende Ollama-Instanz mit einem zur
Router-Konfiguration passenden installierten Modell. Docker führt keinen
Modell-Download oder Installationsschritt auf dem Host aus. Falls Ollama nur am
Host-Loopback lauscht, ist es von einem Bridge-Container nicht erreichbar.
Nutze dann den direkten lokalen Start oder einen privaten, per Firewall
eingeschränkten Ollama-Endpunkt. Ollama nicht direkt öffentlich exponieren.

## Compose und Open WebUI

Setze `MASTER_ROUTER_KEY` in `.env` auf einen langen zufälligen Wert. Setze
`ROUTER_COMPOSE_OLLAMA_BASE_URL` bei Bedarf auf die aus dem Container
erreichbare Ollama-Instanz. Provider-Keys und Prepaid-Schalter gehören nur in
den Router; Open WebUI bekommt nur den Router-Key.

```bash
docker compose up -d --build router
# Optional: Oberfläche auf http://127.0.0.1:3000
docker compose --profile webui up -d --build
```

Router und WebUI werden nur an Host-Loopback veröffentlicht. Öffne Open WebUI
zum Anlegen des ersten Admin-Kontos lokal. Bei einem bereits vorhandenen
Open-WebUI-Datenvolume können gespeicherte Verbindungen Vorrang haben:
in den [Verbindungseinstellungen](https://docs.openwebui.com/reference/env-configuration/#openai)
den Router als einzige OpenAI-kompatible Verbindung belassen und direkte
Provider-Verbindungen entfernen. Andere Frontends (LibreChat, LobeChat) nutzen
entsprechend eine eigene OpenAI-kompatible Verbindung mit Router-URL inkl.
`/v1` und demselben Router-Key. `stream: true` wird als gepufferter
SSE-Stream geliefert, nicht als sofortige Einzel-Token-Ausgabe.

## Optionaler LiteLLM-Proxy

Für Clients, die LiteLLM erwarten, kann eine vorhandene Installation von
`litellm[proxy]` als dünne Zwischenschicht dienen. Verwende einen eigenen
`LITELLM_MASTER_KEY` mit Präfix `sk-`, die Router-Adresse einschließlich
`/v1` in `FREE_ROUTE_HUNTER_API_BASE` und den Router-Schlüssel in
`MASTER_ROUTER_KEY`. Lade die Variablen in die Prozessumgebung und starte:

```bash
litellm --config config/litellm_config.yaml --host 127.0.0.1 --port 4000
```

Die drei Aliasse verweisen ausschließlich auf Free Route Hunter. Keine
direkten Provider oder redundanten Fallbacks in LiteLLM ergänzen, sonst
können dessen Clients die zentralen Budget- und Modellregeln umgehen.
Die Proxy-Konfiguration folgt dem
[LiteLLM-Konfigurationsformat](https://docs.litellm.ai/docs/proxy/configs).

## Prepaid-Freigabe und Kostenlimits

Prepaid ist standardmäßig abgeschaltet und das Tagesbudget ist null.
Bei ausdrücklicher Freigabe müssen alle folgenden Werte eingerichtet sein:

1. `ROUTER_ENABLE_PREPAID=true` und ein bewusst gewähltes
   `ROUTER_DAILY_BUDGET_MICRO_USD` (1 USD = 1.000.000 micro-USD).
2. Für den gewählten Anbieter: API-Key, genaue Modell-ID und konservative
   Preise für Eingabe und Ausgabe je Million Tokens. Die Variablennamen für
   OpenRouter Pay-as-you-go, NanoGPT und Venice stehen in `.env.example`.
3. Prüfe zusätzlich die Anbieterpreise und harten Kontolimits. Ein
   konservativ reserviertes Routerbudget ist kein Ersatz für Anbieterlimits,
   insbesondere bei Preisänderungen, Nebenleistungen oder anderen Clients.
   Konfiguriere einen begrenzten vorfinanzierten Anbieter-Account und keine
   automatische Aufladung.
4. `ROUTER_MAX_OUTPUT_TOKENS` und `ROUTER_PAID_MAX_INPUT_TOKENS` beschränken
   die Anfragen. Das Budget-Ledger liegt in derselben SQLite-Datei wie
   `--cache-db` (Standard `./data/route_hunter_cache.db`). Die Daten in
   `router-data` persistent halten. Mehrere Router mit getrennten
   Dateien haben getrennte Budgets; nicht pro Instanz gedankenlos replizieren.

`auto` kann nach Freigabe Prepaid nutzen. Wähle im Client `free` oder
`local`, wenn eine bestimmte Sitzung keine Prepaid-Anfrage auslösen darf.

Agentforge2 kann für Einzelanfragen auch `X-Route-Hunter-Free-Only: 1` senden.
Es sperrt die Prepaid-Stufe zusätzlich für Modellliste und Chat. `/health`
zeigt konfiguriert erreichbare bzw. nicht gesperrte Routen als Kandidaten und
die letzte tatsächlich erfolgreiche Route getrennt an; es löst keinen
Modellaufruf aus. Für kostenlose und lokale Routen wurden die
[Groq-Schnittstelle](https://console.groq.com/docs/openai), der
[OpenRouter-Free-Router](https://openrouter.ai/openrouter/free) und die
[NanoGPT-Schnittstelle für den optionalen Reservepfad](https://nano-gpt.com/api)
als Referenz verwendet.

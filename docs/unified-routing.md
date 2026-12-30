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

Die Verfügbarkeit kostenloser Anbieter und ihre Nutzungsbedingungen können sich
ändern. OpenRouter-Stage-1 verlangt `ROUTER_OPENROUTER_FREE_CONFIRMED=true` und
pro Anfrage `X-Route-Hunter-Public-Only: 1`; es bleibt ohne diese Bestätigung
gesperrt. OpenRouters [Free-Varianten-Doku](https://openrouter.ai/docs/guides/routing/model-variants/free)
sagt, für ausschließliche Nutzung kostenloser Endpunkte seien keine Credits
nötig, während die [API Terms §4.1](https://openrouter.ai/terms) Credits für
API-Zugriff verlangen. Dieser Widerspruch ist ungeklärt: Nullpreisgrenzen,
kein kostenpflichtiger Provider-Fallback und standardmäßig deaktivierte
Discovery bleiben bestehen. Ein Katalogeintrag ist kein Inferenznachweis.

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

## Optionales OmniRoute-Gateway

OmniRoute ist ein Gateway, kein einzelner kostenloser Anbieter: `auto` kann
kostenpflichtige Ziele wählen. Free Route Hunter trennt deshalb einen festen,
bestätigten Stage-1-Free-Pfad vom unveränderten Stage-3-Prepaid-Pfad.

Der Free-Pfad ist ausschließlich auf `aihorde/koboldcpp/Qwen3-8B` gepinnt.
OmniRoute dokumentiert AI Horde als NOAUTH-Anbieter; es wird kein AI-Horde-Key
benötigt. Das Modell steht in der öffentlichen AI-Horde-Modellliste. OmniRoute
listete es bei der Verifikation nicht in seinem eigenen `/v1/models`-Katalog;
eine explizite Anfrage mit dem provider-präfixierten Modell lieferte jedoch
HTTP 200 und den OmniRoute-Provider-Header `horde`. Die Modellkatalog-Lücke ist
damit bekannt; die feste Route verlässt sich nicht auf dynamische Entdeckung.
AI-Horde-Wartezeiten variieren. Dessen [Datenschutzhinweis](https://aihorde.net/api/v2/documents/privacy)
nennt IP-Adressen und Prompts als mögliche Nutzungsdaten: Nur Inhalte verwenden,
die für öffentliche Verarbeitung geeignet sind.

Die Integration ist nur aktiv, wenn `ROUTER_OMNIROUTE_ENABLED=true`,
`ROUTER_OMNIROUTE_FREE_CONFIRMED=true` und ein lokaler `OMNIROUTE_API_KEY`
gesetzt sind. Die Modell-ID ist im FRH-Code fest allowlistet; sie lässt sich
nicht per Umgebungsvariable auf `auto` oder ein anderes Modell umstellen. Der
Free-Pfad hat lokale Obergrenzen von 2 Anfragen pro Minute und 20 pro Tag je
Routerprozess. Er verlangt den öffentlichen Daten-Scope
`X-Route-Hunter-Public-Only: 1` und kann zusätzlich mit
`X-Route-Hunter-Free-Only: 1` genutzt werden. Ohne Public-Only-Kennzeichnung
bleibt er gesperrt. `ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED` ist dafür nicht nötig.
`ROUTER_OMNIROUTE_TIMEOUT_S` ist für AI-Horde-Wartezeiten separat auf 4–45
Sekunden begrenzt (Default 45); die allgemeine Request-Deadline begrenzt den
Gesamtaufruf weiterhin.

Das optionale Compose-Overlay bindet den Gateway-Port am Host nur an Loopback,
erlaubt dem FRH-Container aber den Zugriff über das interne Compose-Netz. Die
OmniRoute-API verlangt einen Gateway-Key:

```bash
docker compose -f compose.yaml -f compose.omniroute.yaml up -d router omniroute
```

Der Overlay-Standard ist das offizielle Image `cheaperinference/omniroute:3.8.56`.
Richte im lokalen OmniRoute-Dashboard ausschließlich AI Horde als NOAUTH-Verbindung
ein. Da der OmniRoute-Modellkatalog die gepinnte ID auslassen kann, ist für die
Verifikation eine explizite synthetische Chat-Anfrage an genau diese ID maßgeblich.
Keine Provider- oder Abrechnungsdaten an OmniRoute übergeben. `OMNIROUTE_API_KEY` ist nur der
interne Gateway-Schlüssel; lagere ihn ausschließlich in der ignorierten lokalen
`.env` und in der geschützten Laufzeitumgebung.

Für die kostenlose Route bleibt `ROUTER_ENABLE_PREPAID=false` und
`ROUTER_DAILY_BUDGET_MICRO_USD=0`. Die getrennte `omniroute-prepaid`-Route bleibt
ineligible, solange nicht zusätzlich `ROUTER_ENABLE_PREPAID=true`, ein positives
Tagesbudget, ein festes `OMNIROUTE_MODEL` sowie positive Preisobergrenzen für
Eingabe und Ausgabe gesetzt werden. `auto` ist dort weiterhin gesperrt; die
bestehenden Stage-3-Gates werden durch den Free-Pfad nicht geändert.

Der Router sendet außerdem `X-OmniRoute-No-Cache`, `x-omniroute-no-memory` und
`x-omniroute-no-log`. Die offizielle
[OmniRoute API-Referenz](https://github.com/cheaper-inference/OmniRoute/blob/release/v3.8.57/docs/reference/API_REFERENCE.md)
beschreibt diese Header und die OpenAI-kompatible Chat-Completions-API; der
[Self-Host-Guide](https://github.com/cheaper-inference/OmniRoute/blob/release/v3.8.57/docs/getting-started/SELF_HOST_GUIDE.md)
beschreibt API-Key-Pflicht und Startoptionen.

Für `OMNIROUTE_BASE_URL` akzeptiert der Router HTTP nur für Loopback, private
IP-Adressen und die Compose-/Hostnamen `omniroute` bzw. `host.docker.internal`;
öffentliche Hosts benötigen HTTPS. HTTP-Weiterleitungen werden nicht verfolgt.
Nach Änderungen an `.env` den Router neu starten. Der Gateway-Key gehört nicht
in Git oder Frontend-Konfigurationen.

Die feste AI-Horde-Route bleibt auf öffentliche Inhalte beschränkt. Sie sendet
höchstens 512 Ausgabetokens und wird übersprungen, wenn die serialisierten
Nachrichten mehr als 4096 UTF-8-Bytes haben. Bei Quotenfehlern oder Ausfällen
läuft die normale Free-Failoverkette weiter; bei einer unklaren oder ausdrücklich
nicht wiederholbaren Providerantwort wird dieselbe Anfrage nicht blind erneut
abgeschickt.

## Optionales OmniMesh-Fallback

OmniMesh ist als bounded Fallback-Orchestrierung auf der FRH-Router-Policy
aufgesetzt. Aktiviere sie mit `ROUTER_OMNIMESH_ENABLED=true` und sende für die
Ausführung `X-Route-Hunter-Free-Only: 1`. Das Mesh nimmt nur konfigurierte
Stage-1-Free-Routen auf; lokale und Prepaid-Routen bleiben ausgeschlossen.
Öffentliche Anbieter erfordern weiterhin `X-Route-Hunter-Public-Only: 1`.

Die Auswahl ist auf drei Routen begrenzt und bevorzugt voneinander unabhängige
Provider, bevor sie zusätzliche Modelle desselben Providers nimmt. Die gepinnte
`omniroute-aihorde-qwen3-8b-free`-Route kann nur nach den separaten OmniRoute-
Enable-/Free-Confirmation-Gates und mit Public-Only-Scope in diese Auswahl
gelangen. Jeder einzelne Mesh-Aufruf wird wieder an `UnifiedRouter.chat`
übergeben; Quoten, Provider-Circuits und geheime Provider-Keys bleiben damit
unter FRH-Kontrolle und werden nicht an OmniMesh weitergereicht.

## Weitere kostenlose Routen und Werkzeuge

**Kilo** ist auf `upstage/solar-mini-4-5-free` festgelegt. Der [offizielle
Katalog](https://api.kilo.ai/api/openrouter/models) führt für Prompt, Completion
und Request einen Nullpreis sowie Text-Ein-/Ausgabe und Upstage als einzigen
Inference-Provider. FRH prüft den exakten Katalogdatensatz, begrenzt den Preis
auf null und setzt `only=upstage`, `data_collection=deny`, `zdr=true` und
`allow_fallbacks=false`. Da die Modellmetadaten eine mögliche Promptnutzung zum
Training angeben, darf die Route ausschließlich öffentliche, nicht vertrauliche
Inhalte erhalten. `ROUTER_KILO_FREE_ACCOUNT_CONFIRMED=true` und
`ROUTER_KILO_PUBLIC_PROMPTS_ONLY=true` sind erforderlich; accountbasierter
Zugang verlangt zusätzlich die globale Cloud-Bestätigung. Die optionale
anonyme Route braucht `ROUTER_KILO_ANONYMOUS_FREE=true` und sendet keinen
Kilo-Schlüssel. Das lokale FRH-Limit ist 5 RPM/30 RPD vor Sicherheitsreserve;
es ist keine Kilo-Kontingentgarantie. Der Anbieter kann eigene Konto- oder
IP-Limits durchsetzen. Für jede Anfrage ist weiterhin der Public-Only-Header
Pflicht.

**OVHcloud** hat drei fest allowlistete anonyme Kandidaten:
`Olala-v1.0-mini-7A1B`, `Olala-v1.0-summarise` und
`Olala-v1.0-translate`. Der [offizielle Katalog](https://catalog.endpoints.ai.ovh.net/rest/v1/models_v2)
muss bei einem frischen Read exakt `available`, `live`, Nullpreise für Ein- und
Ausgabe, einen allowlisteten Endpoint und 2 anonyme Requests pro Minute, IP und
Modell belegen. `ROUTER_OVH_ANONYMOUS_TEST_ONLY=true` schaltet die Routen frei;
es wird kein OVH-Schlüssel gesendet. Das gemeinsame lokale Limit beträgt
2 RPM/30 RPD vor Sicherheitsreserve. Fehlende oder geänderte Katalogdaten
sperren die Route. Die Katalogprüfung belegt keine erfolgreiche Inferenz; in
dieser Aktualisierung wurde keine OVH-Inferenz verifiziert. Während eines
429-Cooldowns nicht erneut testen.

Der lokale MCP-Server lässt sich aus dem Repository-Root mit
`python3 -m scripts.mcp_server` starten. Er stellt neben lokalen Prüf- und
Chunking-Werkzeugen die read-only Werkzeuge `wikidata_search` und `arxiv_search`
bereit. Beide verlangen `public_only=true`, akzeptieren nur kurze Suchtexte und
verwenden fest eingebaute HTTPS-Endpunkte; arXiv-Anfragen werden mindestens
3 Sekunden auseinandergehalten. Keine privaten Notizen oder identifizierenden
Angaben als öffentliche Suchanfrage übermitteln.

Für Sprache ist `tts_auto_wav` eine reine Offline-Kette: Piper wird für
installierte deutsche/englische Stimmen zuerst versucht, danach folgt eSpeak NG.
Es wird kein Cloud-TTS aufgerufen. `tts_wav` bleibt der direkte eSpeak-Pfad und
`tts_neural_wav` der direkte Piper-Pfad; nicht installierte optionale Stimmen
werden nicht heruntergeladen.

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

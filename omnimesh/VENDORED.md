# Vendored OmniMesh

Dieses Paket basiert auf `niknight1403/omnimesh-python` Version 1.0.0, Commit
`7f4c2de37f1eed1874eb1b6a3ec87c40cfae4cb0` (30.12.2026). Die Sicherheitskorrekturen aus
`config.py`, `models.py`, `netguard.py`, `registry.py`, `routes.schema.json` und
`routes.example.json` sind synchronisiert. Die Quelltests liegen unter
`tests/vendored_omnimesh/`.

- Quelle: https://github.com/niknight1403/omnimesh-python
- FRH-spezifische Abweichung in `engine.py`: zusätzliches, begrenztes `Retry-After`-Parsing
  für HTTP-Datumswerte bleibt erhalten.
- FRH-spezifische Abweichung in `cli.py`: synthetische Secret-Testmarker bleiben in
  zusammengesetzten Strings, damit Secret-Scanner keine echten Schlüsselmarker im Quelltext
  melden.
- Im Quellrepo liegt keine Lizenzdatei; die Übernahme erfolgt innerhalb derselben Organisation.

Die FRH-Anbindung läuft über `plugins/mesh_bridge.py` und die Endpunkte
`/v1/mesh/capabilities` sowie `/v1/mesh/execute`. Jeder Mesh-Aufruf wird an
`UnifiedRouter.chat` zurückgegeben; FRH behält dadurch Quoten-, Provider-, Budget- und
Sicherheitskontrolle. Änderungen am OmniMesh-Kern sollten zuerst im Quellrepo erfolgen.

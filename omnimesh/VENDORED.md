# Vendored OmniMesh

Dieses Paket ist unverändert übernommen aus `niknight1403/omnimesh-python`
(Version 1.0.0, Commit `c043ecae7b8953e835b7359d3a968eee39dcd075`, Stand 2026-12-19).

- Quelle: https://github.com/niknight1403/omnimesh-python
- Übernommene Dateien: `omnimesh/*.py`, `omnimesh/routes.schema.json`, `omnimesh/routes.example.json`
- Im Quellrepo liegt keine Lizenzdatei; die Übernahme erfolgt innerhalb derselben Organisation.
- Die Testsuite des Quellrepos (165 Tests) liegt hier unter `tests/vendored_omnimesh/`.

Die Free-Route-Hunter-Integration sitzt ausschließlich in `plugins/mesh_bridge.py` und den
Endpunkten `/v1/mesh/capabilities` und `/v1/mesh/execute`. Änderungen am vendorten Code
sollten zuerst im Quellrepo passieren.

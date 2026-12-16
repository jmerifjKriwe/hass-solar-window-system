# DevContainer

VS Code DevContainer für eine konsistente Entwicklungsumgebung
(`Dockerfile`, `devcontainer.json`, `post-create.sh` im selben Ordner).

## Voraussetzungen

- VS Code mit der Dev Containers Extension
- Docker (läuft im Hintergrund)

## Schnellstart

1. Repository in VS Code öffnen.
2. „Reopen in Container“ wählen (Befehlspalette `Dev Containers: Reopen in Container`).
3. Warten, bis der Container gebaut ist (Erststart, einige Minuten).
4. Dev-Home-Assistant starten (Mock-Sensoren aus `config/configuration.yaml`):

   ```bash
   bash scripts/run-homeassistant.sh          # oder mit sauberer Dev-DB/.storage:
   bash scripts/run-homeassistant.sh --clean
   ```

5. Home Assistant öffnen: http://localhost:8123 (Port 8123 ist weitergeleitet).

## Enthaltene Tools

- Python 3.14 (Container-Interpreter laut `devcontainer.json`), Home
  Assistant 2026.12.2 + `pytest-homeassistant-custom-component` aus
  `requirements-test.txt`
- `ruff` (Format + Lint — das Quality Gate), `pyright`, Node für die
  Frontend-Tests (`node --test tests/frontend/*.test.mjs`)
- VS-Code-Extensions laut `devcontainer.json` (Python/Pylance, Ruff, YAML, JSON)

## Wichtige Befehle

```bash
pytest tests/ -v                                            # volle Suite
python3 -m pytest tests/engine -q                           # Engine ohne HA (bare)
node --test tests/frontend/*.test.mjs                       # Frontend-View-Models
PATH="$PWD/.venv/bin:$PATH" bash scripts/quality-gate.sh    # Ruff, Pyright, Pytest, Node
bash scripts/run-homeassistant.sh                           # Dev-HA (Mock-Sensoren)
```

Details: [../QUALITY_GATE.md](../QUALITY_GATE.md) und [../scripts/README.md](../scripts/README.md).
Ohne DevContainer geht die lokale Entwicklung mit eigener `.venv`
(`requirements-test.txt`) genauso — siehe [../README.md](../README.md#development--tests).

## Datenpersistenz

- Das repo-eigene `config/` ist reine Dev-Konfiguration (Mock-Sensoren für
  lokale Tests) — nicht die Live-Instanz, niemals dort Änderungen für den
  Produktivbetrieb vornehmen.
- `--clean` bei `run-homeassistant.sh` löscht nur Dev-`.storage`/Dev-DB unter `config/`.

## Fehlerbehebung

- Container startet nicht: `docker ps` prüfen, Container rebuilden
  („Dev Containers: Rebuild Container“).
- HA startet nicht: `ls -la config/` prüfen, mit `--clean` neu starten,
  Log im Terminal lesen (`custom_components.solar_window_system: debug`
  ist in der Dev-Config aktiviert).
- Port 8123 nicht erreichbar: Port-Weiterleitung in VS Code (Ports-Tab) prüfen.

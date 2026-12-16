# Solar Window System

A Home Assistant custom integration that recommends window actions — shading, closing windows, ventilating, wind cooling — from a physical solar model (sun position + window geometry, Hay-Davies plane-of-array irradiance), live sensor readings, and debounced decision rules. All configuration happens in an admin sidebar panel: edit a draft, preview it against live data, apply it without reload, and simulate it against recorded or archived history before anything goes live.

> **Breaking change (rebuild):** This is a complete rewrite. Config entries, entities, and YAML from the previous `solar_window_system` v2.1.4 implementation are **incompatible** — there is no upgrade path for existing entries. Install fresh (see [docs/MIGRATION.md](docs/MIGRATION.md)) and re-enter or import your windows (see [Legacy import per CLI](#legacy-import-per-cli)). The old integration is not installed on the target instance, so no entry migration is needed or possible. Requires **Home Assistant 2026.12.2**.

## Installation

The full runbook (restart, shadow-mode cutover, rollback) is in [docs/MIGRATION.md](docs/MIGRATION.md).

If the integration is not already listed in the Marketplace: **Settings → Marketplace → Add from link**, enter `https://github.com/jmerifjKriwe/hass-solar-window-system` (or `jmerifjKriwe/hass-solar-window-system`), select **Integration** if asked, then install **Solar Window System**. Use the repository's GitHub URL, not the GitHub API URL (`https://api.github.com/repos/...`).

## What it is

- **Decision engine** (`custom_components/solar_window_system/engine/`): pure Python, no Home Assistant imports, testable under a bare interpreter. A physical visibility/irradiance model feeds the rules; the thermal model is never an input to any rule in any policy (live, replay, or forecast). Missing or stale readings yield `UNKNOWN` — no event is invented, the last confirmed state is held; at night recommendations are off.
- **Integration runtime**: snapshot builder (entity bindings + freshness rules), coordinator, restore-aware runtime (confirmed state survives restarts without reloads or spurious triggers), WebSocket API, and the admin panel.
- **History & simulation**: recorded (recorder) and archived (Open-Meteo archive) loaders with bounds and cancellation, plus an acceptance replay report generated from archived days (see [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)).

## Entities

Created per window × rule as **binary sensors** with `solar_*` entity IDs (shadow mode — they collide with nothing, in particular not with legacy `binary_sensor.beschattung_*`):

| Entity ID pattern | Meaning (display name) |
|---|---|
| `binary_sensor.solar_<window_id>_shading` | Shading recommended (“… Beschattung”) |
| `binary_sensor.solar_<window_id>_close_window` | Close the window (“… Fenster schließen”) |
| `binary_sensor.solar_<window_id>_ventilate` | Ventilate (“… Lüften”) |
| `binary_sensor.solar_<window_id>_wind_cooling` | Wind cooling opportunity (“… Windkühlung”) |

States are `on`/`off`/`unknown` (confirmed state read from the runtime; restore replays the last written state after a restart). Attributes are minimal (`window_id`, `rule` only). There is deliberately **no `device_class: opening`** — automations must not treat recommendations as window-opening events.

Quality/diagnostic entities (singleton entry):

- `binary_sensor.solar_data_problem` — “Data problem”: on unless the last applied result contained no `UNKNOWN` raw decision.
- `sensor.solar_data_status` — “Data status” (`ok` / `degraded` / `unknown`).

Note the implemented naming: recommendation names are German, the quality entities and the sidebar title (“Solar Window System”) are English. That asymmetry is a known, deferred minor (see [docs/MIGRATION.md](docs/MIGRATION.md#11-bekannte-einschränkungen)).

## Panel

Admin-only sidebar panel **“Solar Window System”** (`panel_custom`, `require_admin=True`, URL path `solar-window-system`, assets served with cache headers disabled and versioned by the manifest version). It never computes rules in the browser — the backend evaluates, the panel renders.

- **Live & debug**: current recommendations per window, reason traces, sun position, and data-quality state (polled `solar_window_system/get_state` every 5 s during editing).
- **Day diagrams**: per-window day chart (`get_day_chart`) with backend-computed POA (beam/diffuse) and shading bands; gaps stay gaps (NO irradiance fallback plotted).
- **Draft editing**: per-user drafts (not per-connection) with revision compare-and-swap. `save_draft` → `preview_current` (cloned builder, live state untouched) → `apply_draft` persists first, then swaps the live config synchronously **without reload for non-structural changes**; structural changes (windows added/removed — including the first import) report `reload_required` and offer an explicit admin **entry-reload** command (`reload_integration`, not an HA restart). `discard_draft` drops the draft. Rule diagrams explain each setting and its trace effect. A fresh entry with zero windows shows a **“Fenster importieren”** intake section in the live view (paste legacy JSON → import into draft → apply; no auto-apply) — there is no manual add-window form yet. Entity bindings are **not** panel-editable: they come from the config flow defaults (`DEFAULT_ENTITY_IDS`) and are carried into every draft from the current config; `dhi` has no default binding (the engine falls back to an Erbs diffuse estimate).
- **Simulation**: run a draft or the active config against history (`run_simulation` / `cancel_simulation`) from recorder data (15-min grid, raw), the archive (hourly, statistics path for large ranges), or manual series. Results show held durations/intervals per window × rule, `UNKNOWN` share, source mix, and `not_live_equivalent` / `resolution_limited` badges. Work is bounded (preflight > 20,000 points rejected before any DB/HTTP access), computed in the executor, and cancellable.

- **Thermik kalibrieren (F5, O4):** Im Fenster-Editor kalibriert ein Button (`calibrate_thermal`) H und C des 1R1C-Wärmemodells aus bis zu 14 Tagen Recorder-Daten (15-min-Raster, Indoor/Außen gemessen in °C, GHI in W/m² × `g_value` × effektive Glasfläche als `solar_open_w`-Proxy). Lücken werden nie überbrückt (nur Paare mit exaktem Rasterabstand); bei Statistik-Fallback (`source=statistics`) wird auf dem deduplizierten Stundengitter mit 3600 s kalibriert und die reduzierte Auflösung samt Warnungen in Antwort und Panel ausgewiesen. Gültige Ergebnisse werden unter `thermal[room_id oder window_id]` in der Config Entry gespeichert (Revision +1, kein Reload; CAS gegen zwischenzeitliche Änderungen -> `revision_conflict`); ungültige Ergebnisse überschreiben keine bestehende Kalibrierung. Die Kalibrierung ist **kein Regeleingang**: keine Regel und keine Policy (LIVE/REPLAY) liest sie (O4); Antwort und Panel weisen das aus.

WebSocket commands (namespace `solar_window_system/`): `get_state`, `get_config`, `save_draft`, `discard_draft`, `preview_current`, `apply_draft`, `reload_integration`, `run_simulation`, `cancel_simulation`, `get_day_chart`, `calibrate_thermal`.

## Räume und Schichtung

Die Konfiguration ist dreistufig geschichtet: globale `defaults` → optionale `rooms` (jeweils mit `overrides`) → Fenster-Overrides. Jedes Fenster erbt fehlende Werte von seinem Raum (`room_id`) und sonst von den globalen Defaults; `kinderschutz` (alter Schlüssel `schutzraum` wird beim Parsen als Alias akzeptiert, serialisiert wird nur `kinderschutz`) und `start_hour` bleiben fensterspezifisch, Geometrie und `window_id` sind Pflicht. Die Herkunft (`Fenster`/`Raum`/`Global`) wird aus der aktuellen Konfiguration abgeleitet und nie gespeichert; das Panel zeigt sie als Badges im Fenster-Editor, `get_config`, `save_draft` und `preview_current` liefern sie mit.

Auch die Innentemperatur wird auf allen drei Ebenen aufgelöst: `indoor_entity_ids[window]` (Fenster-Override) → `rooms[].indoor_entity_id` → `defaults.indoor_entity_id`. Fehlt die Bindung auf allen Ebenen, hat das Fenster keine Innentemperatur (Modi bleiben `UNKNOWN` wie bisher). Im Panel gibt es dafür die Sektion **Einstellungen** (globale Defaults, Innentemperatur, Räume anlegen/bearbeiten), den Raum-Editor und die Override-Felder im Fenster-Editor; Leeren eines Feldes bedeutet „erben“. Räume sind auf 64, Fenster auf 512 begrenzt; ein fehlender Regelwert auf allen Ebenen wird mit Feld- und Fensterpfad abgelehnt (eine fehlende Innentemperatur-Bindung ist gültig und ergibt keine Innentemperatur).

Die Raumzuordnung eines Fensters (`room_id`) stammt derzeit aus Entry-/Import-Daten; ein Panel-Formular zum Zuweisen von Fenstern zu Räumen gibt es noch nicht.

Alle Änderungen an Defaults, Räumen und Fenstereinstellungen (Schwellen, Temperaturwerte, Overrides) werden als per-User-Draft gespeichert, geprüft und mit `apply_draft` **ohne Reload** live übernommen. Nur strukturelle Änderungen am Fenster-Set (Fenster hinzufügen/entfernen) melden `reload_required`. Das alte flache Entry-Format ohne `defaults`/`rooms` bleibt gültig; Bestandsentitäten und der Schattenbetrieb (`solar_*`) sind unverändert.

## Legacy import per CLI

One-off import of the legacy `sun.yaml` `FENSTER` mapping (21 expected window IDs, strict validation, input never modified):

```bash
python scripts/import_legacy_sun.py <path-to-sun.yaml> [--output draft.json]
```

Exit `0` on success, `2` with a stderr message on parse/validation errors. Output is a deterministic mergeable subset — `windows`, `indoor_entity_ids`, `legacy_reference`, `source` — validated through the same config parser the panel uses. Old `azimuth_leeway_*` / `elevation_*` values steer nothing in the new engine and are carried only in `legacy_reference`.

The subset is **not** a complete draft: paste it into the panel’s **“Fenster importieren”** section (shown when the entry has zero windows; the same merge is available inside the per-window editor), which strips `legacy_reference`/`source` and injects `name`/`site`/`engine` (plus default `entity_ids`/`thermal`) from the current config before `save_draft`. Verbatim CLI JSON is rejected fail-closed (pinned by test). Nothing is activated automatically.

## Shadow-mode principle

New `solar_*` entities are inert by design: no automation reads them until you deliberately point one at them. Install the files, restart once (owner OK required), run the config flow and import your windows in the panel (entry reload if structural — not a second HA restart), smoke-check, then switch **one** window in your blueprint, observe, and only then roll out window by window. The window-close notification automation is separate from this integration and switches to `close_window` only after cutover. Exact steps, rollback, and the later `sun.yaml` cleanup checklist: [docs/MIGRATION.md](docs/MIGRATION.md).

## Development & tests

Baseline: Home Assistant **2026.12.2**, Python **3.14.2**, Node (frontend tests, no dependencies).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-test.txt   # pytest-homeassistant 2026.12.2 + ruff + pyright

# Full suite (needs the .venv with HA, for integration/panel/websocket tests)
.venv/bin/python3 -m pytest -q

# Engine only, bare interpreter — no HA, no pvlib (in CI this job installs pytest only)
python3 -m pytest tests/engine -q

# Frontend view-model tests (node --test, no npm install needed)
node --test tests/frontend/*.test.mjs

# Quality gate: ruff format --check, ruff lint, pyright, full pytest, node tests
PATH="$PWD/.venv/bin:$PATH" bash scripts/quality-gate.sh

# Package build (sdist + wheel via setuptools, see pyproject.toml)
.venv/bin/python3 -m build
```

CI (`.github/workflows/ci.yaml`) runs four jobs: `lint` (ruff + pyright, `requirements-test.txt`), `test` (full `pytest tests/`), `engine` (bare `pytest tests/engine/` with HA verifiably absent), and `frontend` (`node --test tests/frontend/*.test.mjs`).

## Documentation

- [docs/MIGRATION.md](docs/MIGRATION.md) — deployment & shadow-mode runbook (old state, install, the one restart, smoke checklist, per-window cutover, rollback, `sun.yaml` cleanup, known limitations).
- [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) — replay calibration report (archived heat days, owner review; no invented target values).
- [QUALITY_GATE.md](QUALITY_GATE.md) · [scripts/README.md](scripts/README.md) · [CLAUDE.md](CLAUDE.md)

## License

MIT — see [LICENSE](LICENSE).
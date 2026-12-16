# CLAUDE.md

Guidance for working in this repository. For user-facing docs see
[README.md](README.md), [docs/MIGRATION.md](docs/MIGRATION.md) and
[docs/ACCEPTANCE.md](docs/ACCEPTANCE.md).

## Project

Home Assistant custom integration `solar_window_system` (rebuild, breaking
change vs. v2.1.4 — fresh setup, no entry migration). Baseline:
**Home Assistant 2026.12.2**, **Python 3.14.2**, manifest
`"homeassistant": "2026.12.2"`. One singleton config entry;
recommendation entities use `solar_*` IDs (shadow mode — never point a
blueprint at them without the runbook in `docs/MIGRATION.md`).

## Structure

```
custom_components/solar_window_system/
├── __init__.py        # setup: parse entry, runtime+coordinator, hass.data, platforms, first refresh
├── config.py          # entry-data parsing/validation, ParsedConfig, initial_entry_data (revision CAS)
├── config_flow.py     # singleton flow (name/site only; windows live in panel drafts)
├── const.py           # DOMAIN, DEFAULT_ENTITY_IDS bindings
├── coordinator.py     # SolarCoordinator (DataUpdateCoordinator, async_step testable core)
├── runtime.py         # DecisionRuntime: sole owner of EngineState, restore barrier, last_written
├── snapshot.py        # SnapshotBuilder: entity reads -> Snapshot (freshness via seen-set + max_age)
├── binary_sensor.py   # recommendation entities (solar_<window>_<rule>) + solar_data_problem
├── sensor.py          # sensor.solar_data_status (ok/degraded/unknown)
├── websocket_api.py   # solar_window_system/* commands: get_state, get_config, drafts, apply, simulation, day chart
├── panel.py           # admin sidebar panel (panel_custom, cache_headers=False, ?v=<manifest version>)
├── frontend/          # vanilla JS panel (api, window/debug/simulation views, diagrams) — renders only, never computes rules
├── history.py         # recorder loader -> grid Snapshots (bounded, executor, cancellable)
├── archive.py         # Open-Meteo archive loader (hourly midpoints, statistics-compatible)
├── diagnostics.py     # diagnostics download (coordinates rounded)
├── version.py         # __version__ (release-please)
└── engine/            # PURE rules/physics — no HA, no pvlib imports (test_no_ha_imports pins this)
    ├── model.py       # Surface, readings, resolve() quality (MISSING/INVALID/STALE/SUSPICIOUS)
    ├── solar.py       # sun position
    ├── irradiance.py  # Hay-Davies POA, clearness_index
    ├── window.py      # WindowGeometry, effective glass area, overhang shading
    ├── rules.py       # per-mode raw evaluation (evaluate_raw_rules), stability/debounce inputs
    ├── engine.py      # evaluate(): situation -> 4 channels, UNKNOWN semantics, night-off
    ├── thermal.py     # thermal model — NEVER imported by rules/engine (O4 isolation test)
    └── simulation.py  # run_series/diff_runs threading EngineState
tests/                 # HA integration tests (need .venv) + tests/engine (bare) + tests/frontend (node)
scripts/               # quality-gate.sh, import_legacy_sun.py, fixture/report generators (see scripts/README.md)
docs/                  # MIGRATION.md (runbook), ACCEPTANCE.md (replay calibration report, generated)
```

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-test.txt

.venv/bin/python3 -m pytest -q                                  # full suite (HA installed)
python3 -m pytest tests/engine -q                               # engine only, bare — no HA
node --test tests/frontend/*.test.mjs                           # frontend view-models, no deps
PATH="$PWD/.venv/bin:$PATH" bash scripts/quality-gate.sh        # ruff format+lint, pyright, pytest, node
.venv/bin/python3 -m build                                      # sdist + wheel (pyproject.toml)
python scripts/import_legacy_sun.py <sun.yaml> [--output f]     # legacy window import (see README)
```

`scripts/quality-gate.sh` is invoked via `bash` (no exec-bit assumption);
it needs the `.venv` on `PATH` for `python`/`ruff`/`pyright`. CI mirrors
this in four jobs: lint, test, engine (pytest only, HA absent), frontend.

## Invariants (do not break)

- Engine purity: nothing under `engine/` imports `homeassistant` or `pvlib`;
  `thermal` is imported by neither `rules` nor `engine` (O4 — the thermal
  model feeds no rule in any policy). `pvlib` is a dev-only fixture tool
  (`scripts/generate_reference_fixtures.py`), never a runtime/test dep.
- `UNKNOWN` produces no event: confirmed state is held; night is off.
  Recommendation entities carry **no `device_class`** (never `opening`),
  attributes are only `window_id`/`rule`.
- Panel drafts are per **user**; apply is persist-first + synchronous live
  replace with revision CAS, **without reload** (structural changes set
  `reload_required`). The browser never evaluates rules.
- Preview/simulations run in the executor with cancellation and preflight
  caps; recorder/archive loaders never interpolate — gaps stay `MISSING`.
- Deployment is owner-gated: no install/restart/blueprint/`sun.yaml`
  changes on the live instance without explicit owner OK
  (see `docs/MIGRATION.md` §12). This repo's `config/` is dev-only mock
  config for `scripts/run-homeassistant.sh`, not the live instance.

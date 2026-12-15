# Scripts

Development and maintenance scripts for the Solar Window System integration.
Setup (venv, test dependencies) is documented in
[../README.md](../README.md#development--tests) and [../QUALITY_GATE.md](../QUALITY_GATE.md).

| Script | Purpose |
|---|---|
| `quality-gate.sh` | Full quality gate: ruff format check, ruff lint, pyright, full pytest, node frontend tests. Run via `bash` with `.venv/bin` on `PATH` (see `../QUALITY_GATE.md`). |
| `import_legacy_sun.py` | One-off legacy import: `sun.yaml` `FENSTER` → mergeable JSON subset for the panel draft flow (strict 21 IDs, input never modified, exit 0/2). Usage: `python scripts/import_legacy_sun.py <sun.yaml> [--output draft.json]`. Contract details in `../README.md`. |
| `generate_acceptance_report.py` | Regenerates `../docs/ACCEPTANCE.md` (replay calibration report, deterministic) from the committed acceptance fixtures. |
| `generate_acceptance_fixtures.py` | Regenerates the archived Open-Meteo fixtures under `tests/fixtures/` (stdlib only). |
| `generate_reference_fixtures.py` | Regenerates `tests/fixtures/noaa_reference.json` sun-position fixtures. Dev-only: needs `pvlib` in a throwaway environment — `pvlib` is deliberately **not** in `requirements-test.txt` and never imported at runtime. |
| `run-homeassistant.sh` | Starts a local dev Home Assistant against `config/` (mock sensors) with `PYTHONPATH` pointed at `custom_components/`. `--clean` wipes `config/.storage` and the dev recorder DB. Dev only — never the live instance. |
| `install-hooks.sh` | Installs the git hooks in `.git-hooks/` (see `.git-hooks/README.md`). |

Daily flow:

```bash
.venv/bin/python3 -m pytest -q                     # full suite
python3 -m pytest tests/engine -q                  # engine, bare (no HA)
node --test tests/frontend/*.test.mjs              # frontend view-models
PATH="$PWD/.venv/bin:$PATH" bash scripts/quality-gate.sh   # everything, before committing
```

CI (`.github/workflows/ci.yaml`) runs lint + full tests + bare engine
tests + frontend tests; it does not run these scripts directly.

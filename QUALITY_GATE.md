# Quality Gate

The quality gate is `scripts/quality-gate.sh`. It needs a Python 3.14.2
environment with the test dependencies installed:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-test.txt   # HA 2026.12.2, pytest-homeassistant, ruff, pyright
PATH="$PWD/.venv/bin:$PATH" bash scripts/quality-gate.sh
```

Invoke it via `bash` (no exec-bit assumption) with `.venv/bin` on `PATH`
so `python`, `ruff` and `pyright` resolve to the venv. Exit `0` = all
checks passed; non-zero = at least one check failed (the summary names it).

## Checks (in order)

1. **Ruff format** — `ruff format --check custom_components/solar_window_system/ tests/ scripts/`
2. **Ruff lint** — `ruff check custom_components/solar_window_system/ tests/ scripts/` (config in `pyproject.toml`, line length 100, target py314; `scripts/` is in scope so helper scripts such as `generate_acceptance_report.py` stay lint-clean)
3. **Pyright** — `pyright custom_components/solar_window_system/` (type checking, enforced — there is no `|| true` bypass; with the venv on `PATH`, HA 2026.12.2 imports resolve, and any pyright error fails the gate)
4. **Pytest** — `python -m pytest tests/ -v --tb=short` (full suite, HA tests included)
5. **Node frontend tests** — `node --test tests/frontend/*.test.mjs` (panel view-models, no npm dependencies)

Run checks individually during development, e.g.:

```bash
.venv/bin/python3 -m pytest tests/engine -q    # engine only, also works bare without HA
node --test tests/frontend/*.test.mjs
.venv/bin/ruff format custom_components/solar_window_system/ tests/ scripts/
.venv/bin/ruff check --fix custom_components/solar_window_system/ tests/ scripts/
```

## CI parity

`.github/workflows/ci.yaml` runs the same tools as four jobs
(`lint` with `requirements-test.txt`, `test` = full `pytest tests/`,
`engine` = bare `pytest tests/engine/` with HA verifiably absent,
`frontend` = `node --test`). A separate `.github/workflows/validate.yaml`
(Hassfest + HACS validation) exists alongside it.

## Troubleshooting

- `ruff`/`pyright`/`pytest` not found → `.venv` not on `PATH` or
  `requirements-test.txt` not installed into it.
- Node tests fail to start → install Node ≥ 20 (`node --test` with
  `*.test.mjs` glob expansion by the shell).
- Permission denied on `./scripts/quality-gate.sh` → call it with `bash`
  as shown above instead of changing modes.

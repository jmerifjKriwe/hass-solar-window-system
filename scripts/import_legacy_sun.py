"""One-off legacy import: sun.yaml FENSTER mapping -> JSON draft (mergeable subset).

Reads a legacy sun.yaml (raw backup form or fully "# "-commented instance
form), extracts the ``FENSTER = {...}`` dict literal with
``ast.literal_eval`` (never ``eval``), validates it, maps it to entry-data
window dicts, validates those through ``config.parse_entry_data``, and
prints/writes a deterministic JSON draft::

    {"windows": [...], "indoor_entity_ids": {...},
     "legacy_reference": {...}, "source": {"file": ..., "window_count": ...}}

This is exactly the mergeable subset for the panel's ``save_draft`` paste
flow; nothing is activated automatically and the input file is never
modified. Old ``azimuth_leeway_*`` / ``elevation_*`` values steer nothing in
the new engine and are carried only in ``legacy_reference``.

Save-draft merge contract (required): the subset above is NOT a complete
``save_draft`` draft and must not be pasted verbatim -- ``parse_entry_data``
(called directly by ``handle_save_draft``) rejects it fail-closed (unknown
fields ``legacy_reference``/``source``; also ``name``, ``site`` and
``engine`` are absent, and an importer cannot invent the real site). Before
``save_draft``, the panel merge path (future panel task) must: strip
``legacy_reference`` and ``source``, and inject ``name``/``site``/``engine``
(plus default ``entity_ids``/``thermal``) from the current config. Only
after that merge does ``parse_entry_data`` accept the draft.

CLI: ``python scripts/import_legacy_sun.py <path> [--output FILE]``
Exit 0 on success, 2 with a message on stderr for parse/validation errors
or a missing file.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import re
import sys
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

# Make the repo root importable when run as ``python scripts/...`` (then
# sys.path[0] is scripts/, not the repo root the custom component needs).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from custom_components.solar_window_system.config import ConfigError, parse_entry_data  # noqa: E402

__all__ = [
    "EXPECTED_WINDOW_IDS",
    "KINDERSCHUTZ_IDS",
    "LegacyImportError",
    "parse_legacy_windows",
    "main",
]

EXPECTED_WINDOW_IDS: tuple[str, ...] = (
    "eg_atelier_sued",
    "eg_atelier_west",
    "eg_ez_tuer_west",
    "eg_flur_ost",
    "eg_gaestebad_ost",
    "eg_kueche_west",
    "eg_sk_ost",
    "eg_wz_nord",
    "eg_wz_sued1",
    "eg_wz_sued2",
    "eg_wz_sued3",
    "eg_wz_west1",
    "eg_wz_west2",
    "og_allrum_west",
    "og_bad_west",
    "og_buero_ost",
    "og_kind1_sued",
    "og_kind1_west",
    "og_kind2_ost",
    "og_kind2_sued",
    "og_sz_ost",
)

KINDERSCHUTZ_IDS: frozenset[str] = frozenset(
    {"og_kind1_sued", "og_kind1_west", "og_kind2_ost", "og_kind2_sued", "og_sz_ost"}
)

_STRING_KEYS = ("name", "innen_temp_entity")
_NUMERIC_KEYS = (
    "mittelpunkt_azimuth",
    "azimuth_leeway_left",
    "azimuth_leeway_right",
    "elevation_min",
    "elevation_max",
    "schatten_tiefe",
    "schatten_offset",
    "breite",
    "hoehe",
    "schwelle_poa_an",
    "schwelle_poa_diffus",
    "schwelle_poa_c",
    "temp_innen_szenario_a",
    "temp_innen_szenario_b",
    "temp_innen_szenario_c",
    "temp_aussen_szenario_a",
    "temp_aussen_szenario_b",
    "temp_aussen_szenario_c",
    "temp_prognose_szenario_c",
)
REQUIRED_LEGACY_KEYS: tuple[str, ...] = _STRING_KEYS + _NUMERIC_KEYS
_REQUIRED_SET = frozenset(REQUIRED_LEGACY_KEYS)
_LEGACY_REFERENCE_KEYS = (
    "azimuth_leeway_left",
    "azimuth_leeway_right",
    "elevation_min",
    "elevation_max",
)

_FENSTER_RE = re.compile(r"\bFENSTER\s*=\s*\{")


class LegacyImportError(ValueError):
    """The legacy text could not be parsed or failed validation."""


def _normalize_comment_form(text: str) -> str:
    """Strip a leading ``#`` (+ one following space) from commented lines.

    A line whose left-stripped form starts with ``#`` loses that first ``#``
    and one following space if present; all other lines pass through
    unchanged. This accepts both the raw backup and the fully commented
    instance file.
    """
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            hash_index = len(line) - len(stripped)
            rest = line[hash_index + 1 :]
            if rest.startswith(" "):
                rest = rest[1:]
            out.append(line[:hash_index] + rest)
        else:
            out.append(line)
    return "".join(out)


def _extract_dict_literal(normalized: str) -> str:
    """Return the ``{...}`` literal after ``FENSTER =`` (strings-aware)."""
    match = _FENSTER_RE.search(normalized)
    if match is None:
        raise LegacyImportError("no 'FENSTER = {' dict literal found in input")
    start = normalized.find("{", match.start())
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(start, len(normalized)):
        char = normalized[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return normalized[start : index + 1]
    raise LegacyImportError("FENSTER dict literal is unbalanced (no closing brace)")


def _reject_duplicate_top_level_keys(literal: str) -> None:
    """AST-parse the literal and reject duplicate top-level window ids."""
    try:
        tree = ast.parse(literal, mode="eval")
    except SyntaxError as err:
        raise LegacyImportError(f"FENSTER dict literal is not valid Python syntax: {err}") from err
    body = tree.body
    if not isinstance(body, ast.Dict):
        raise LegacyImportError("FENSTER literal is not a dict")
    seen: set[str] = set()
    for key_node in body.keys:
        if isinstance(key_node, ast.Constant) and isinstance(key_node.value, str):
            key = key_node.value
            if key in seen:
                raise LegacyImportError(f"duplicate window id {key!r} in FENSTER literal")
            seen.add(key)


def _number(value: Any, window_id: str, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LegacyImportError(f"{window_id}: {key} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise LegacyImportError(f"{window_id}: {key} must be finite, got {value!r}")
    return number


def _validate_window(window_id: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise LegacyImportError(
            f"{window_id}: window definition must be a mapping, got {type(raw).__name__}"
        )
    for key in REQUIRED_LEGACY_KEYS:
        if key not in raw:
            raise LegacyImportError(f"{window_id}: missing required legacy key {key!r}")
    for key in _STRING_KEYS:
        value = raw[key]
        if not isinstance(value, str) or not value.strip():
            raise LegacyImportError(f"{window_id}: {key} must be a non-empty string, got {value!r}")
    for key in _NUMERIC_KEYS:
        _number(raw[key], window_id, key)
    return dict(raw)


def _map_window(window_id: str, legacy: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "window_id": window_id,
        "name": legacy["name"],
        "geometry": {
            "window_id": window_id,
            "azimuth_deg": float(legacy["mittelpunkt_azimuth"]),
            "tilt_deg": 90.0,
            "width_m": float(legacy["breite"]),
            "height_m": float(legacy["hoehe"]),
            "shade_depth_m": float(legacy["schatten_tiefe"]),
            "shade_offset_m": float(legacy["schatten_offset"]),
        },
        "schwelle_poa_an": float(legacy["schwelle_poa_an"]),
        "schwelle_poa_diffus": float(legacy["schwelle_poa_diffus"]),
        "schwelle_poa_c": float(legacy["schwelle_poa_c"]),
        "temp_innen_a": float(legacy["temp_innen_szenario_a"]),
        "temp_innen_b": float(legacy["temp_innen_szenario_b"]),
        "temp_innen_c": float(legacy["temp_innen_szenario_c"]),
        "temp_aussen_a": float(legacy["temp_aussen_szenario_a"]),
        "temp_aussen_b": float(legacy["temp_aussen_szenario_b"]),
        "temp_aussen_c": float(legacy["temp_aussen_szenario_c"]),
        "temp_prognose_c": float(legacy["temp_prognose_szenario_c"]),
        "kinderschutz": window_id in KINDERSCHUTZ_IDS,
    }


def _validate_mapped(windows: list[dict[str, Any]], indoor_entity_ids: dict[str, str]) -> None:
    """Validate mapped windows through config.py's whole-entry parser."""
    entry = {
        "name": "Solar Window System",
        "site": {
            "latitude_deg": 0.0,
            "longitude_deg": 0.0,
            "elevation_m": 0.0,
            "timezone_name": "UTC",
        },
        "windows": windows,
        "indoor_entity_ids": indoor_entity_ids,
    }
    try:
        parse_entry_data(entry)
    except ConfigError as err:
        raise LegacyImportError(f"mapped windows failed config validation: {err}") from err


def parse_legacy_windows(
    text: str,
    expected_ids: Collection[str] | None = EXPECTED_WINDOW_IDS,
    *,
    source_name: str | None = None,
) -> dict[str, Any]:
    """Parse legacy sun.yaml text into the deterministic draft dict.

    Returns a plain dict (the ``ImportDraft`` shape)::

        {"windows": [...entry-shape windows sorted by window_id...],
         "indoor_entity_ids": {window_id: innen_temp_entity},
         "legacy_reference": {window_id: {azimuth_leeway_left,
             azimuth_leeway_right, elevation_min, elevation_max,
             **unknown_keys}},
         "source": {"file": basename, "window_count": int}}

    ``expected_ids=None`` disables the exact-set check (unit tests pass a
    smaller set instead). ``source_name`` supplies the basename reported in
    ``source.file``; the CLI passes the input path, direct callers may omit
    it (then ``file`` is empty). The input text is never mutated.
    """
    if not isinstance(text, str):
        raise LegacyImportError(f"input must be text, got {type(text).__name__}")
    literal = _extract_dict_literal(_normalize_comment_form(text))
    _reject_duplicate_top_level_keys(literal)
    try:
        parsed = ast.literal_eval(literal)
    except (ValueError, SyntaxError) as err:
        raise LegacyImportError(f"FENSTER dict literal could not be parsed safely: {err}") from err
    if not isinstance(parsed, dict):
        raise LegacyImportError("FENSTER literal did not produce a dict")

    actual_ids = set(parsed)
    for window_id in actual_ids:
        if not isinstance(window_id, str):
            raise LegacyImportError(f"window id must be a string, got {window_id!r}")
    if expected_ids is not None:
        expected = set(expected_ids)
        missing = sorted(expected - actual_ids)
        extra = sorted(actual_ids - expected)
        if missing or extra:
            raise LegacyImportError(
                f"window id mismatch: missing={missing} extra={extra} "
                f"(expected exactly {sorted(expected)})"
            )

    windows: list[dict[str, Any]] = []
    indoor_entity_ids: dict[str, str] = {}
    legacy_reference: dict[str, dict[str, Any]] = {}
    for window_id in sorted(actual_ids):
        legacy = _validate_window(window_id, parsed[window_id])
        windows.append(_map_window(window_id, legacy))
        indoor_entity_ids[window_id] = legacy["innen_temp_entity"]
        reference: dict[str, Any] = {key: float(legacy[key]) for key in _LEGACY_REFERENCE_KEYS}
        for key in sorted(legacy):
            if key not in _REQUIRED_SET:
                reference[key] = legacy[key]
        legacy_reference[window_id] = reference

    _validate_mapped(windows, indoor_entity_ids)

    return {
        "windows": windows,
        "indoor_entity_ids": indoor_entity_ids,
        "legacy_reference": legacy_reference,
        "source": {
            "file": Path(source_name).name if source_name else "",
            "window_count": len(windows),
        },
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: ``import_legacy_sun.py <path> [--output FILE]``."""
    parser = argparse.ArgumentParser(
        description=(
            "Import legacy FENSTER windows from a sun.yaml file as a JSON draft "
            "(subset: windows/indoor_entity_ids/legacy_reference/source)."
        ),
        epilog=(
            "Output is a subset draft, not a complete save_draft payload: "
            "verbatim output is rejected fail-closed (unknown fields "
            "legacy_reference/source, missing name/site/engine). Before "
            "save_draft, merge it into the current config (panel task): "
            "strip legacy_reference/source and inject name/site/engine plus "
            "default entity_ids/thermal from the current config."
        ),
    )
    parser.add_argument("path", help="legacy sun.yaml file to read (UTF-8, read-only)")
    parser.add_argument("--output", help="write JSON here instead of stdout")
    args = parser.parse_args(argv)

    path = Path(args.path)
    if args.output and Path(args.output).resolve() == path.resolve():
        print(
            f"error: --output must not overwrite the input file: {path}",
            file=sys.stderr,
        )
        return 2
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"error: file not found: {path}", file=sys.stderr)
        return 2
    except OSError as err:
        print(f"error: cannot read {path}: {err}", file=sys.stderr)
        return 2

    try:
        draft = parse_legacy_windows(text, expected_ids=EXPECTED_WINDOW_IDS, source_name=path.name)
    except LegacyImportError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    try:
        payload = json.dumps(draft, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    except (TypeError, ValueError) as err:
        print(f"error: draft is not JSON-serializable: {err}", file=sys.stderr)
        return 2
    if args.output:
        try:
            Path(args.output).write_text(payload, encoding="utf-8")
        except OSError as err:
            print(f"error: cannot write {args.output}: {err}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

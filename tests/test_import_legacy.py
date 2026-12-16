"""Offline tests for the one-off legacy sun.yaml import (scripts/import_legacy_sun.py).

Synthetic fixtures only: these tests never read the real backup path.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from custom_components.solar_window_system.config import (
    ConfigError,
    initial_entry_data,
    parse_entry_data,
)

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "import_legacy_sun.py"
FIXTURE = ROOT / "tests" / "fixtures" / "legacy_sun_fixture.yaml"
FIXTURE_IDS = frozenset({"eg_atelier_sued", "eg_flur_ost", "og_kind1_sued"})
EXPECTED_21 = frozenset(
    {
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
    }
)
KINDERSCHUTZ_FIVE = frozenset(
    {"og_kind1_sued", "og_kind1_west", "og_kind2_ost", "og_kind2_sued", "og_sz_ost"}
)


def _load_module():
    spec = importlib.util.spec_from_file_location("import_legacy_sun", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


imp = _load_module()


def _fixture_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def _commented(text: str) -> str:
    lines = []
    for line in text.splitlines(keepends=True):
        if line.strip():
            lines.append("# " + line)
        else:
            lines.append("#\n" if line.endswith("\n") else "#")
    return "".join(lines)


def test_expected_ids_exact_21() -> None:
    assert frozenset(imp.EXPECTED_WINDOW_IDS) == EXPECTED_21
    assert len(imp.EXPECTED_WINDOW_IDS) == 21


def test_import_emits_kinderschutz_only() -> None:
    draft = imp.parse_legacy_windows(_fixture_text(), expected_ids=FIXTURE_IDS)
    assert all("kinderschutz" in w and "schutzraum" not in w for w in draft["windows"])
    by_id = {w["window_id"]: w for w in draft["windows"]}
    assert by_id["og_kind1_sued"]["kinderschutz"] is True


def test_kinderschutz_ids_exact_five() -> None:
    assert frozenset(imp.KINDERSCHUTZ_IDS) == KINDERSCHUTZ_FIVE


def test_both_forms_identical() -> None:
    raw = _fixture_text()
    commented = _commented(raw)
    raw_draft = imp.parse_legacy_windows(
        raw, expected_ids=FIXTURE_IDS, source_name="legacy_sun_fixture.yaml"
    )
    commented_draft = imp.parse_legacy_windows(
        commented, expected_ids=FIXTURE_IDS, source_name="legacy_sun_fixture.yaml"
    )
    assert raw_draft == commented_draft


def test_output_shape_sorted_and_source() -> None:
    draft = imp.parse_legacy_windows(
        _fixture_text(), expected_ids=FIXTURE_IDS, source_name="legacy_sun_fixture.yaml"
    )
    assert [w["window_id"] for w in draft["windows"]] == sorted(FIXTURE_IDS)
    assert draft["source"] == {"file": "legacy_sun_fixture.yaml", "window_count": 3}
    assert draft["indoor_entity_ids"] == {
        "eg_atelier_sued": "sensor.temperaturatelier_temperature",
        "eg_flur_ost": "sensor.innentemperatur_erdgeschoss_durchschnitt",
        "og_kind1_sued": "sensor.kind1temperatur_temperature",
    }


def test_mapping_values() -> None:
    draft = imp.parse_legacy_windows(_fixture_text(), expected_ids=FIXTURE_IDS)
    windows = {w["window_id"]: w for w in draft["windows"]}
    w = windows["eg_atelier_sued"]
    assert w["name"] == "EG Atelier - Süd"
    assert w["geometry"]["azimuth_deg"] == 208.0
    assert w["geometry"]["tilt_deg"] == 90.0
    assert w["geometry"]["width_m"] == 1.17
    assert w["geometry"]["height_m"] == 1.25
    assert w["geometry"]["shade_depth_m"] == 0.15
    assert w["geometry"]["shade_offset_m"] == 0.0
    assert w["schwelle_poa_an"] == 250.0
    assert w["schwelle_poa_diffus"] == 200.0
    assert w["schwelle_poa_c"] == 100.0
    assert w["temp_innen_a"] == 23.0
    assert w["temp_innen_b"] == 23.0
    assert w["temp_innen_c"] == 21.5
    assert w["temp_aussen_a"] == 21.0
    assert w["temp_aussen_b"] == 26.0
    assert w["temp_aussen_c"] == 23.5
    assert w["temp_prognose_c"] == 28.5


def test_kinderschutz_exact_subset_in_fixture() -> None:
    draft = imp.parse_legacy_windows(_fixture_text(), expected_ids=FIXTURE_IDS)
    flagged = {w["window_id"] for w in draft["windows"] if w["kinderschutz"]}
    assert flagged == {"og_kind1_sued"}
    assert all(isinstance(w["kinderschutz"], bool) for w in draft["windows"])


def test_unknown_keys_land_in_legacy_reference() -> None:
    draft = imp.parse_legacy_windows(_fixture_text(), expected_ids=FIXTURE_IDS)
    assert draft["legacy_reference"]["eg_flur_ost"]["legacy_note"] == "prüfen {manuell}"
    assert "legacy_note" not in draft["legacy_reference"]["eg_atelier_sued"]


def test_leeway_elevation_only_in_legacy_reference() -> None:
    draft = imp.parse_legacy_windows(_fixture_text(), expected_ids=FIXTURE_IDS)
    legacy_only = {"azimuth_leeway_left", "azimuth_leeway_right", "elevation_min", "elevation_max"}
    for window in draft["windows"]:
        assert legacy_only.isdisjoint(window)
        assert legacy_only.isdisjoint(window["geometry"])
    for ref in draft["legacy_reference"].values():
        assert legacy_only <= set(ref)
    assert draft["legacy_reference"]["eg_atelier_sued"]["azimuth_leeway_left"] == 84.0
    assert draft["legacy_reference"]["eg_atelier_sued"]["elevation_min"] == 20.0


def test_missing_id_error_names_differing_ids() -> None:
    text = _fixture_text().replace("'og_kind1_sued':", "'og_kind1_nord':")
    with pytest.raises(ValueError, match="og_kind1_sued") as exc:
        imp.parse_legacy_windows(text, expected_ids=FIXTURE_IDS)
    assert "og_kind1_nord" in str(exc.value)
    assert "missing" in str(exc.value).lower()
    assert "extra" in str(exc.value).lower()


def test_missing_key_error_names_window_and_key() -> None:
    text = _fixture_text().replace("'breite': 1.17,", "", 1)
    with pytest.raises(ValueError) as exc:
        imp.parse_legacy_windows(text, expected_ids=FIXTURE_IDS)
    message = str(exc.value)
    assert "eg_atelier_sued" in message
    assert "breite" in message


def test_wrong_type_error_names_window_and_key() -> None:
    text = _fixture_text().replace("'breite': 1.17", "'breite': 'wide'", 1)
    with pytest.raises(ValueError) as exc:
        imp.parse_legacy_windows(text, expected_ids=FIXTURE_IDS)
    message = str(exc.value)
    assert "eg_atelier_sued" in message
    assert "breite" in message


def test_wrong_type_name_error_names_window_and_key() -> None:
    text = _fixture_text().replace("'name': 'EG Atelier - Süd'", "'name': 42", 1)
    with pytest.raises(ValueError) as exc:
        imp.parse_legacy_windows(text, expected_ids=FIXTURE_IDS)
    message = str(exc.value)
    assert "eg_atelier_sued" in message
    assert "name" in message


def test_missing_fenster_block_rejected() -> None:
    with pytest.raises(ValueError, match="FENSTER"):
        imp.parse_legacy_windows("no windows here", expected_ids=FIXTURE_IDS)


def test_double_hash_comment_form_rejected_loudly() -> None:
    # Only the single "# " instance form is supported (documented): a
    # "## " prefixed text normalizes to "# FENSTER ..." and must fail
    # loudly instead of parsing something else.
    double_commented = "".join(
        "#" + line for line in _commented(_fixture_text()).splitlines(keepends=True)
    )
    with pytest.raises(ValueError, match="FENSTER"):
        imp.parse_legacy_windows(double_commented, expected_ids=FIXTURE_IDS)


def test_triple_quoted_string_limitation_fails_loudly() -> None:
    # The scanner is strings-aware for single/double quotes but not for
    # triple quotes; an apostrophe inside a triple-quoted value can unbalance
    # it. The limitation must surface as a clear error, never as a silently
    # truncated literal.
    text = "FENSTER = {'eg_atelier_sued': {'name': '''it's {weird}'''}}"
    with pytest.raises(ValueError, match="unbalanced"):
        imp.parse_legacy_windows(text, expected_ids={"eg_atelier_sued"})


def test_duplicate_window_id_rejected() -> None:
    text = "FENSTER = {'eg_atelier_sued': {}, 'eg_atelier_sued': {}}"
    with pytest.raises(ValueError, match="eg_atelier_sued"):
        imp.parse_legacy_windows(text, expected_ids={"eg_atelier_sued"})


def test_input_text_unchanged() -> None:
    text = _fixture_text()
    before = text
    imp.parse_legacy_windows(text, expected_ids=FIXTURE_IDS)
    assert text == before


def test_output_windows_pass_config_validation() -> None:
    draft = imp.parse_legacy_windows(_fixture_text(), expected_ids=FIXTURE_IDS)
    entry = {
        "name": "Solar Window System",
        "site": {
            "latitude_deg": 50.29123,
            "longitude_deg": 8.87123,
            "elevation_m": 123.0,
            "timezone_name": "Europe/Berlin",
        },
        "windows": draft["windows"],
        "indoor_entity_ids": draft["indoor_entity_ids"],
    }
    parsed = parse_entry_data(entry)
    assert set(parsed.window_ids) == set(FIXTURE_IDS)
    by_id = {w.window_id: w for w in parsed.engine_config.windows}
    assert by_id["og_kind1_sued"].kinderschutz is True
    assert by_id["eg_atelier_sued"].kinderschutz is False


def _run_cli_json(capsys, monkeypatch) -> dict:
    """Run the real CLI on the fixture and return its parsed JSON output."""
    monkeypatch.setattr(imp, "EXPECTED_WINDOW_IDS", FIXTURE_IDS)
    assert imp.main([str(FIXTURE)]) == 0
    return json.loads(capsys.readouterr().out)


def _merge_for_save_draft(cli_json: dict) -> dict:
    """Simulate the documented panel merge path before save_draft.

    Starts from the FULL CLI JSON, strips legacy_reference/source, and
    injects name/site/engine plus default entity_ids/thermal from a
    minimal valid entry stub (initial_entry_data defaults).
    """
    stub = initial_entry_data(
        "Solar Window System",
        latitude_deg=50.29123,
        longitude_deg=8.87123,
        elevation_m=123.0,
        timezone_name="Europe/Berlin",
    )
    merged = {
        key: value for key, value in cli_json.items() if key not in ("legacy_reference", "source")
    }
    for key in ("name", "site", "engine", "entity_ids", "thermal"):
        merged[key] = stub[key]
    return merged


def test_cli_json_merged_for_save_draft_accepted(capsys, monkeypatch) -> None:
    cli_json = _run_cli_json(capsys, monkeypatch)
    # Full CLI subset, incl. the fields the merge must strip.
    assert set(cli_json) == {"windows", "indoor_entity_ids", "legacy_reference", "source"}
    merged = _merge_for_save_draft(cli_json)
    assert "legacy_reference" not in merged
    assert "source" not in merged
    # handle_save_draft calls parse_entry_data(msg["draft"]) directly.
    parsed = parse_entry_data(merged)
    assert set(parsed.window_ids) == set(FIXTURE_IDS)
    by_id = {w.window_id: w for w in parsed.engine_config.windows}
    assert by_id["og_kind1_sued"].kinderschutz is True
    assert parsed.snapshot_config.indoor_entity_ids["eg_flur_ost"] == (
        "sensor.innentemperatur_erdgeschoss_durchschnitt"
    )


def test_cli_json_verbatim_rejected_fail_closed(capsys, monkeypatch) -> None:
    cli_json = _run_cli_json(capsys, monkeypatch)
    with pytest.raises(ConfigError) as exc:
        parse_entry_data(cli_json)
    assert "unknown field" in str(exc.value)
    assert "legacy_reference" in str(exc.value)


def test_no_bare_eval_in_script() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "ast.literal_eval" in source
    assert re.search(r"(?<![\w.])eval\s*\(", source) is None
    assert re.search(r"(?<![\w.])exec\s*\(", source) is None


def test_cli_strict_default_rejects_three_window_fixture(capsys) -> None:
    code = imp.main([str(FIXTURE)])
    captured = capsys.readouterr()
    assert code == 2
    assert "missing" in captured.err.lower()
    assert "eg_wz_sued1" in captured.err
    assert captured.out == ""


def test_cli_missing_file_exit_2(capsys, tmp_path) -> None:
    code = imp.main([str(tmp_path / "nope.yaml")])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.err.strip() != ""


def test_cli_stdout_valid_json_deterministic(capsys, monkeypatch) -> None:
    monkeypatch.setattr(imp, "EXPECTED_WINDOW_IDS", FIXTURE_IDS)
    outputs = []
    for _ in range(2):
        code = imp.main([str(FIXTURE)])
        captured = capsys.readouterr()
        assert code == 0
        outputs.append(captured.out)
    assert outputs[0] == outputs[1]
    parsed = json.loads(outputs[0])
    assert parsed["source"]["file"] == "legacy_sun_fixture.yaml"
    assert parsed["source"]["window_count"] == 3
    assert [w["window_id"] for w in parsed["windows"]] == sorted(FIXTURE_IDS)
    redumped = json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    assert outputs[0] == redumped


def test_cli_never_overwrites_input_via_output(capsys, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(imp, "EXPECTED_WINDOW_IDS", FIXTURE_IDS)
    source = tmp_path / "sun.yaml"
    source.write_bytes(FIXTURE.read_bytes())
    before = source.read_bytes()
    code = imp.main([str(source), "--output", str(source)])
    captured = capsys.readouterr()
    assert code == 2
    assert "overwrite the input" in captured.err
    assert captured.out == ""
    assert source.read_bytes() == before


def test_cli_non_json_native_unknown_key_exit_2(capsys, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(imp, "EXPECTED_WINDOW_IDS", FIXTURE_IDS)
    text = _fixture_text().replace(
        "'name': 'EG Atelier - Süd',",
        "'name': 'EG Atelier - Süd', 'legacy_set': {1, 2},",
        1,
    )
    source = tmp_path / "sun.yaml"
    source.write_text(text, encoding="utf-8")
    code = imp.main([str(source)])
    captured = capsys.readouterr()
    assert code == 2
    assert "not JSON-serializable" in captured.err
    assert captured.out == ""


def test_cli_output_file_and_input_unchanged(capsys, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(imp, "EXPECTED_WINDOW_IDS", FIXTURE_IDS)
    before = FIXTURE.read_bytes()
    out = tmp_path / "draft.json"
    code = imp.main([str(FIXTURE), "--output", str(out)])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == ""
    assert FIXTURE.read_bytes() == before
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["source"]["window_count"] == 3

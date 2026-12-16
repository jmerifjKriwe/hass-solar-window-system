#!/usr/bin/env python3
"""Generate docs/ACCEPTANCE.md, the replay calibration report (Task 9).

Deterministic development script: loads the committed archive fixtures
(parse_archive_response), builds the reference config from
tests/fixtures/acceptance_windows.json via config.parse_entry_data, runs
run_series(REPLAY) with the baseline thresholds and two drafts (all POA
thresholds x 0.85 and the effective temp_aussen_a -2 K draft), diffs the
runs with diff_runs, and renders the report. Shading hours, intervals and
draft deltas come from diff_runs/engine runs only; no expected decisions
are invented or hardcoded.

Data-gap handling: archive snapshots derive forecast_1h/forecast_2h and
daily_high/daily_high_peak_at from the same response in hindsight (see
archive.py warnings), but carry no real indoor temperature (O4), so
modes 2/3/5/6/7 stay UNKNOWN and shading is mode-4-driven. The archive
also carries no maintenance/weather-warning readings; without
caller-supplied EXTERNAL gates (off) the engine early gate would keep
every decision UNKNOWN (pinned by a test). This script therefore attaches
explicit EXTERNAL ``False`` gate readings to every replay snapshot and
documents that assumption in the report - the gates are not archive data.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from custom_components.solar_window_system.archive import parse_archive_response  # noqa: E402
from custom_components.solar_window_system.config import parse_entry_data  # noqa: E402
from custom_components.solar_window_system.engine.engine import (  # noqa: E402
    Policy,
    SystemConfig,
)
from custom_components.solar_window_system.engine.model import (  # noqa: E402
    KEY_GHI,
    KEY_MAINTENANCE,
    KEY_TEMP_OUTDOOR,
    KEY_WEATHER_WARNING,
    Quality,
    ResolvedReading,
    Snapshot,
    Source,
)
from custom_components.solar_window_system.engine.rules import (  # noqa: E402
    ConditionState,
    Decision,
    RuleKind,
)
from custom_components.solar_window_system.engine.simulation import (  # noqa: E402
    RuleDiff,
    SimulationRun,
    diff_runs,
    run_series,
)
from custom_components.solar_window_system.history import TimedSnapshot  # noqa: E402

FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures"
WINDOWS_FIXTURE = FIXTURE_DIR / "acceptance_windows.json"
ACCEPTANCE_PATH = REPO_ROOT / "docs" / "ACCEPTANCE.md"
SITE_TIMEZONE = ZoneInfo("Europe/Berlin")

HOT_DATES = (
    "2026-07-30",
    "2026-06-27",
    "2026-06-26",
    "2026-08-15",
    "2026-06-28",
    "2026-08-03",
)

DRAFT_THRESHOLD_FACTOR = 0.85
EFFECTIVE_DRAFT_LABEL = "Wirksamer Entwurf: temp_aussen_a - 2 K (alle Fenster)"


def load_windows_fixture() -> dict[str, Any]:
    return json.loads(WINDOWS_FIXTURE.read_text(encoding="utf-8"))


def reference_config() -> SystemConfig:
    """Baseline SystemConfig built from the acceptance windows fixture."""
    return parse_entry_data(load_windows_fixture()["entry_data"]).engine_config


def draft_config(base: SystemConfig) -> SystemConfig:
    """Draft config: every POA threshold scaled by DRAFT_THRESHOLD_FACTOR."""
    windows = tuple(
        replace(
            window,
            schwelle_poa_an=window.schwelle_poa_an * DRAFT_THRESHOLD_FACTOR,
            schwelle_poa_diffus=window.schwelle_poa_diffus * DRAFT_THRESHOLD_FACTOR,
            schwelle_poa_c=window.schwelle_poa_c * DRAFT_THRESHOLD_FACTOR,
        )
        for window in base.windows
    )
    return replace(base, windows=windows)


def effective_draft_config(base: SystemConfig) -> SystemConfig:
    """Draft config with measured effect: temp_aussen_a lowered by 2 K."""
    windows = tuple(
        replace(window, temp_aussen_a=window.temp_aussen_a - 2.0) for window in base.windows
    )
    return replace(base, windows=windows)


def fixture_dates() -> tuple[str, ...]:
    dates = []
    for path in sorted(FIXTURE_DIR.glob("archive_2026-*.json")):
        dates.append(path.name.removeprefix("archive_").removesuffix(".json"))
    return tuple(dates)


def load_fixture_dict(date_str: str) -> dict[str, Any]:
    path = FIXTURE_DIR / f"archive_{date_str}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def cool_date() -> str:
    matches = [
        date_str
        for date_str in fixture_dates()
        if load_fixture_dict(date_str)["metadata"].get("kind") == "cool_sunny"
    ]
    if len(matches) != 1:
        raise RuntimeError(f"expected exactly one cool_sunny fixture, found {matches!r}")
    return matches[0]


def daily_maxima(date_str: str) -> tuple[float, float]:
    """(max temperature_2m, max shortwave_radiation) of a fixture day."""
    hourly = load_fixture_dict(date_str)["hourly"]
    temps = [float(v) for v in hourly["temperature_2m"] if v is not None]
    ghi = [float(v) for v in hourly["shortwave_radiation"] if v is not None]
    if not temps or not ghi:
        raise RuntimeError(f"fixture {date_str} has no usable temperature/radiation values")
    return max(temps), max(ghi)


def parse_day(date_str: str) -> tuple[TimedSnapshot, ...]:
    """Ungated archive snapshots of one fixture day (parser output)."""
    return parse_archive_response(
        load_fixture_dict(date_str),
        site_tz=SITE_TIMEZONE,
    )


def with_external_gates_off(
    timed_snapshots: tuple[TimedSnapshot, ...],
) -> tuple[Snapshot, ...]:
    """Attach explicit EXTERNAL maintenance/weather-warning=False gates.

    The archive provides neither signal; this caller-supplied assumption is
    documented in the report and pinned by tests (without gates every
    decision stays UNKNOWN via the engine early gate).
    """
    gated: list[Snapshot] = []
    for timed in timed_snapshots:
        readings = dict(timed.snapshot.readings)
        for key in (KEY_MAINTENANCE, KEY_WEATHER_WARNING):
            readings[key] = ResolvedReading(
                value=0.0,
                quality=Quality.OK,
                source=Source.EXTERNAL,
                observed_at=timed.at,
            )
        gated.append(replace(timed.snapshot, readings=readings))
    return tuple(gated)


def day_snapshots(date_str: str) -> tuple[Snapshot, ...]:
    return with_external_gates_off(parse_day(date_str))


def run_day(
    date_str: str,
    config: SystemConfig,
    policy: Policy = Policy.REPLAY,
) -> SimulationRun:
    return run_series(day_snapshots(date_str), config, policy=policy)


def _shading(run: SimulationRun, window_id: str, at_index: int):
    return run.entries[at_index][1].windows[window_id].rules[RuleKind.SHADING]


def _unknown_share(run: SimulationRun, window_ids: tuple[str, ...]) -> float:
    total = len(run.entries) * len(window_ids)
    if total == 0:
        return 0.0
    unknown = sum(
        1
        for index in range(len(run.entries))
        for window_id in window_ids
        if _shading(run, window_id, index).decision is Decision.UNKNOWN
    )
    return unknown / total


def _raw_unknown_share(run: SimulationRun, window_ids: tuple[str, ...]) -> float:
    total = len(run.entries) * len(window_ids)
    if total == 0:
        return 0.0
    unknown = sum(
        1
        for index in range(len(run.entries))
        for window_id in window_ids
        if _shading(run, window_id, index).raw_decision is Decision.UNKNOWN
    )
    return unknown / total


def _raw_on_hours(run: SimulationRun, window_id: str) -> float:
    seconds = 0.0
    for index, (at, step) in enumerate(run.entries):
        if index + 1 >= len(run.entries):
            continue
        duration = (run.entries[index + 1][0] - at).total_seconds()
        if step.windows[window_id].rules[RuleKind.SHADING].raw_decision is Decision.ON:
            seconds += duration
    return seconds / 3600.0


def _shading_on_intervals(run: SimulationRun, window_id: str) -> list[tuple[Any, Any]]:
    """Confirmed baseline ON intervals from diff_runs interval data."""
    empty_run = SimulationRun(policy=Policy.REPLAY)
    rule_diff = diff_runs(run, empty_run).get(window_id, RuleKind.SHADING)
    return [
        (start, end)
        for start, end, before, after in rule_diff.intervals
        if before is Decision.ON and after is None and end > start
    ]


def _format_local_interval(start: Any, end: Any) -> str:
    local_start = start.astimezone(SITE_TIMEZONE)
    local_end = end.astimezone(SITE_TIMEZONE)
    if local_start.date() == local_end.date():
        return f"{local_start:%H:%M}–{local_end:%H:%M}"
    return f"{local_start:%d.%m. %H:%M}–{local_end:%d.%m. %H:%M}"


def _format_intervals(intervals: list[tuple[Any, Any]]) -> str:
    if not intervals:
        return "—"
    return ", ".join(_format_local_interval(start, end) for start, end in intervals)


def _format_diff_intervals(rule_diff: RuleDiff) -> str:
    parts: list[str] = []
    for start, end, before, after in rule_diff.intervals:
        if end <= start:
            continue
        before_label = before.value if before is not None else "-"
        after_label = after.value if after is not None else "-"
        parts.append(f"{_format_local_interval(start, end)} ({before_label}→{after_label})")
    return ", ".join(parts) if parts else "—"


def _mode4_true_entries(run: SimulationRun, window_ids: tuple[str, ...]) -> int:
    count = 0
    for _, step in run.entries:
        for window_id in window_ids:
            if any(
                mode.mode == 4 and mode.state is ConditionState.TRUE
                for mode in step.windows[window_id].modes
            ):
                count += 1
    return count


def _draft_new_removed_hours(diff, window_ids: tuple[str, ...]) -> tuple[float, float]:
    new_hours = 0.0
    removed_hours = 0.0
    for window_id in window_ids:
        rule_diff = diff.get(window_id, RuleKind.SHADING)
        for start, end, before, after in rule_diff.intervals:
            duration_h = (end - start).total_seconds() / 3600.0
            if after is Decision.ON and before is not Decision.ON:
                new_hours += duration_h
            elif before is Decision.ON and after is not Decision.ON:
                removed_hours += duration_h
    return new_hours, removed_hours


def _fmt(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}"


def build_report() -> str:
    base_config = reference_config()
    draft = draft_config(base_config)
    effective_draft = effective_draft_config(base_config)
    window_ids = tuple(window.window_id for window in base_config.windows)
    dates = fixture_dates()
    cool = cool_date()
    hottest_hot = max(HOT_DATES, key=lambda d: daily_maxima(d)[0])

    per_day: dict[str, dict[str, Any]] = {}
    flags: set[tuple[bool, bool]] = set()
    for date_str in dates:
        baseline_run = run_day(date_str, base_config, policy=Policy.REPLAY)
        draft_run = run_day(date_str, draft, policy=Policy.REPLAY)
        effective_run = run_day(date_str, effective_draft, policy=Policy.REPLAY)
        draft_diff = diff_runs(baseline_run, draft_run)
        effective_diff = diff_runs(baseline_run, effective_run)
        for run in (baseline_run, draft_run, effective_run):
            flags.add((run.not_live_equivalent, run.resolution_limited))
        shading_hours = {}
        raw_on_hours = {}
        on_intervals = {}
        draft_hours = {}
        effective_hours = {}
        draft_intervals = {}
        effective_intervals = {}
        for window_id in window_ids:
            draft_rule = draft_diff.get(window_id, RuleKind.SHADING)
            effective_rule = effective_diff.get(window_id, RuleKind.SHADING)
            shading_hours[window_id] = draft_rule.on_seconds_before / 3600.0
            raw_on_hours[window_id] = _raw_on_hours(baseline_run, window_id)
            on_intervals[window_id] = _shading_on_intervals(baseline_run, window_id)
            draft_hours[window_id] = draft_rule.on_seconds_after / 3600.0
            effective_hours[window_id] = effective_rule.on_seconds_after / 3600.0
            draft_intervals[window_id] = draft_rule
            effective_intervals[window_id] = effective_rule
        new_h, removed_h = _draft_new_removed_hours(draft_diff, window_ids)
        eff_new_h, eff_removed_h = _draft_new_removed_hours(effective_diff, window_ids)
        max_temp, max_ghi = daily_maxima(date_str)
        per_day[date_str] = {
            "max_temp": max_temp,
            "max_ghi": max_ghi,
            "shading_hours": shading_hours,
            "raw_on_hours": raw_on_hours,
            "on_intervals": on_intervals,
            "draft_hours": draft_hours,
            "effective_hours": effective_hours,
            "draft_intervals": draft_intervals,
            "effective_intervals": effective_intervals,
            "unknown_share": _unknown_share(baseline_run, window_ids),
            "raw_unknown_share": _raw_unknown_share(baseline_run, window_ids),
            "new_hours": new_h,
            "removed_hours": removed_h,
            "effective_new_hours": eff_new_h,
            "effective_removed_hours": eff_removed_h,
            "mode4_true": _mode4_true_entries(baseline_run, window_ids),
            "baseline_run": baseline_run,
        }
    poa_new_total = sum(day["new_hours"] for day in per_day.values())
    poa_removed_total = sum(day["removed_hours"] for day in per_day.values())
    eff_new_total = sum(day["effective_new_hours"] for day in per_day.values())
    eff_removed_total = sum(day["effective_removed_hours"] for day in per_day.values())

    flags_text = ", ".join(
        f"not_live_equivalent={str(nle).lower()}, resolution_limited={str(rl).lower()}"
        for nle, rl in sorted(flags)
    )
    cool_selection = load_fixture_dict(cool)["metadata"]["cool_day_selection"]
    if poa_new_total == 0.0 and poa_removed_total == 0.0:
        poa_explanation = (
            "Er ergibt 0,00 h, weil Modus 4 an den übrigen Kriterien (Sichtbarkeit, "
            "Klarheit, Thermik, Cooling-Release) hängt und die Stundenwerte entweder "
            "deutlich über beiden Schwellen liegen oder vorher scheitern."
        )
    else:
        poa_explanation = (
            "Vor der Prognose-Ableitung ergab er 0,00 h, weil Modus 4 an den übrigen "
            "Kriterien bzw. fehlenden Prognosen (Cooling-Release UNKNOWN) hing. Mit den "
            "jetzt aus dem Archiv abgeleiteten Prognosen werden die Prognose-/Cooling-"
            "Release-Bedingungen ausgewertet: Modus 4 wird an den Randstunden von den "
            "übrigen Kriterien (Sichtbarkeit, Klarheit, Thermik) freigegeben und die "
            "gesenkten POA-Schwellen kippen dort die Branch-Kriterien; an Tagen ohne "
            "Schwellengrenzgang bleibt das Delta 0,00 h."
        )
    eff_explanation = (
        "Senkt temp_aussen_a um 2 K (alle Fenster); wirkt ausschließlich über das "
        "Aussen-Kriterium in Modus 4 und ändert die gemessenen Intervalle. Die "
        "vorgeschlagenen reinen Indoor-Entwürfe (temp_innen_a -2 K bzw. preheat_margin "
        "+1 K) wären ohne reale Innentemperatur wirkungslos, weil die Indoor-Bedingung "
        "UNKNOWN bleibt (O4)."
    )

    lines: list[str] = []
    lines.append("# Acceptance - Replay-Kalibrierbericht (Task 9)")
    lines.append("")
    lines.append(
        "Keine vorab festgelegten Sollentscheidungen: Dieser Bericht zeigt nur, was `evaluate`/"
        "`run_series`/`diff_runs` aus den archivierten Stundenwerten der Referenzfenster "
        "ableiten. Die importierten Schwellen sind Startwerte; die unten gezeigten Entwürfe "
        "bleiben Entwurf, bis der Owner sie freigibt oder ändert."
    )
    lines.append("")
    lines.append("## Quellen und Methode")
    lines.append("")
    lines.append(
        "- Archiv-Fixtures: `tests/fixtures/archive_<datum>.json`, erzeugt von "
        "`scripts/generate_acceptance_fixtures.py` (stdlib urllib) mit denselben Parametern wie "
        "`archive.py` (Open-Meteo Archive API, 50.29/8.87, `timezone=UTC`, Wind km/h, "
        "stündliche `shortwave_radiation`, `diffuse_radiation`, `direct_radiation`, "
        "`temperature_2m`, `wind_speed_10m`, `wind_gusts_10m`). Stempel "
        "sind UTC-Stundenintervalle; "
        "`parse_archive_response` bildet daraus Midpoint-Snapshots (Stempel + 30 min)."
    )
    lines.append(
        "- Referenzfenster: `tests/fixtures/acceptance_windows.json` (sechs Fenster, "
        "wertgetreu aus dem Legacy-`FENSTER` im Backup "
        "`/home/kiesow/projects/homeassistant/backups/sun.yaml.2026-12-15.bak`; "
        "Quellzeilen stehen in der Fixture-Metadaten). Vertikale Geometrie (tilt 90), "
        "Glas-g über den Engine-Default der `window_load`."
    )
    lines.append(
        "- Läufe: `run_series` mit `Policy.REPLAY` über die archivierten Snapshots, "
        "Baseline-Schwellen sowie zwei Entwürfe (alle POA-Schwellen x 0,85 über "
        "`draft_config` und temp_aussen_a - 2 K über `effective_draft_config`); "
        "Vergleich ausschließlich über `diff_runs`. Beschattungsstunden und Intervalle "
        "sind Held-Dauern (Eintrag gilt bis zum nächsten Eintrag; der letzte Eintrag trägt "
        "keine Dauer)."
    )
    lines.append(
        "- Abgeleitete Archiv-Prognosen: `parse_archive_response` leitet aus derselben "
        "Archivantwort rückblickend forecast_1h/forecast_2h (Temperatur bei Stempel +1 h/+2 h) "
        "und daily_high/daily_high_peak_at (Maximum und Zeitpunkt im Site-lokalen Tag "
        "Europe/Berlin) ab; Quelle FORECAST, `observed_at` = Snapshot-Stempel, Warnungen "
        "`archive_derived_forecast` und `archive_derived_daily_high`. Das sind keine "
        "Messungen und keine echten Prognosen; fehlende künftige Stunden bleiben MISSING."
    )
    lines.append(
        "- Gate-Annahme (keine Archivdaten): Das Archiv liefert weder Maintenance- noch "
        "Weather-Warning-Werte. Ohne diese Signale hält das Engine-Early-Gate jede "
        "Entscheidung auf UNKNOWN (per Test gepinnt). Für die Replay-Kalibrierung werden "
        "daher explizite EXTERNAL-Gates `maintenance=False`, `weather_warning=False` an "
        "jeden Snapshot angehängt (`with_external_gates_off`). Das ist eine dokumentierte "
        "Annahme des Berichts, keine archivierte Messung."
    )
    lines.append(
        "- Fehlende reale Innentemperatur (O4): Das Wärmemodell ist in keiner Policy ein "
        "Regeleingang und füllt nichts. Modi 2, 3, 5, 6 und 7 bleiben deshalb roh UNKNOWN, "
        "auch wenn ihre Prognose-Bedingungen jetzt aus den abgeleiteten Werten ausgewertet "
        "werden; eine Beschattung im Replay kommt ausschließlich aus Modus 4 "
        "(`solar_direct`, per Test gepinnt)."
    )
    lines.append(f"- Flags aller Läufe: {flags_text}.")
    lines.append(
        "- Auflösung: Stundendaten, Medianabstand 1 h. Die 10-min-Stabilität ist aus "
        "Stundendaten nicht auflösbar (`resolution_limited=True`); Debounce-Entscheidungen "
        "werden erst am nächsten Stunden-Eintrag sichtbar."
    )
    lines.append("")
    lines.append("## Datenlücken")
    lines.append("")
    lines.append(
        "- 'today' ist im Archiv noch nicht vorhanden: nicht archivierte Stunden erzeugen "
        "keinen Snapshot (keine Interpolation, keine erfundenen Werte). Die Fixture-Tage "
        "selbst sind vollständige UTC-Tage mit 24 Stundenstempeln."
    )
    lines.append(
        "- Reale Indoor-Temperaturen, Weather-Warning und Maintenance fehlen im Archiv "
        "vollständig. Abgeleitete Prognosen/Daily-High sind Rückblick auf dieselbe "
        "Archivantwort (Warnungen, FORECAST) und keine Messung. Die letzten Stunden des "
        "geladenen Zeitraums haben keine künftige Stunde mehr und damit fehlende "
        "`forecast_1h/2h`. "
        "Modi 2/3/5/6/7 bleiben roh UNKNOWN, Ventilate ist roh UNKNOWN (bestätigt wird der "
        "Nacht-OFF-Stand gehalten), und die Beschattung wird von Modus 4 getrieben. "
        "UNKNOWN-Einträge halten die zuletzt bestätigte Entscheidung (Held-Semantik) - "
        "lange Ost-Beschattungszeiten am Abend sind genau dieser Halte-Effekt und beim "
        "Owner-Review zu prüfen."
    )
    lines.append("")
    lines.append("## Entwürfe")
    lines.append("")
    lines.append(
        f"- POA-Entwurf x 0,85 (`draft_config`): {_fmt(poa_new_total)} h neu, "
        f"{_fmt(poa_removed_total)} h entfallend über alle Fixture-Tage (aus `diff_runs`). "
        f"{poa_explanation}"
    )
    lines.append(
        f"- {EFFECTIVE_DRAFT_LABEL}: {_fmt(eff_new_total)} h neu, "
        f"{_fmt(eff_removed_total)} h entfallend über alle Fixture-Tage (aus `diff_runs`). "
        f"{eff_explanation}"
    )
    lines.append("")
    lines.append("## Ergebnisse je Tag (Baseline)")
    lines.append("")
    header = (
        "| Datum | Max-Temp (°C) | Max-GHI (W/m²) | "
        + " | ".join(f"{window_id} Held-ON (h)" for window_id in window_ids)
        + " | Raw-ON gesamt (h) | UNKNOWN (bestätigt) | Raw-UNKNOWN | "
        "Entwurf POA neu (h) | Entwurf POA entfallend (h) | Modus-4-TRUE-Einträge |"
    )
    lines.append(header)
    # Separator cells derived from the header so they can never drift.
    lines.append("| " + " | ".join(["---"] * (header.count("|") - 1)) + " |")
    for date_str in dates:
        day = per_day[date_str]
        cells = " | ".join(_fmt(day["shading_hours"][w]) for w in window_ids)
        raw_total = sum(day["raw_on_hours"][w] for w in window_ids)
        lines.append(
            f"| {date_str} | {_fmt(day['max_temp'], 1)} | {_fmt(day['max_ghi'], 0)} | {cells} | "
            f"{_fmt(raw_total)} | {_fmt(day['unknown_share'] * 100.0, 1)} % | "
            f"{_fmt(day['raw_unknown_share'] * 100.0, 1)} % | {_fmt(day['new_hours'])} | "
            f"{_fmt(day['removed_hours'])} | {day['mode4_true']} |"
        )
    lines.append("")
    lines.append(
        "Held-ON-Stunden je Referenzfenster (Baseline, Held-Dauern aus `diff_runs`). "
        "Raw-ON gesamt summiert die Held-Dauern mit roher Shading-Entscheidung ON über alle "
        "Fenster (vor Debounce/Halte-Semantik). UNKNOWN (bestätigt) ist der Anteil der "
        "Einträge ohne bestätigten Stand, Raw-UNKNOWN der Anteil mit roher UNKNOWN-Entscheidung "
        "(jeweils über alle Fenster); rohe UNKNOWN-Modi halten den letzten bestätigten Stand. "
        "Entwurf POA neu/entfallend summiert die `diff_runs`-Intervalle der Shading-Kanäle "
        "(before != ON -> after == ON bzw. umgekehrt)."
    )
    lines.append("")
    lines.append("## Beschattungsintervalle (Baseline)")
    lines.append("")
    lines.append(
        "Bestätigte Shading-Intervalle je Tag und Fenster aus `diff_runs`-Intervalldaten "
        "(Start/Ende in Europe/Berlin) neben Held-ON- und Raw-ON-Stunden."
    )
    lines.append("")
    lines.append(
        "| Datum | Fenster | Held-ON (h) | Raw-ON (h) | Beschattungsintervalle (Europe/Berlin) |"
    )
    lines.append("| --- | --- | --- | --- | --- |")
    for date_str in dates:
        day = per_day[date_str]
        for window_id in window_ids:
            lines.append(
                f"| {date_str} | {window_id} | {_fmt(day['shading_hours'][window_id])} | "
                f"{_fmt(day['raw_on_hours'][window_id])} | "
                f"{_format_intervals(day['on_intervals'][window_id])} |"
            )
    lines.append("")
    lines.append("### Entwurf im Detail (alle POA-Schwellen x 0,85)")
    lines.append("")
    lines.append(
        "| Datum | Fenster | Baseline (h) | Entwurf (h) | Delta (h) | "
        "Geänderte Intervalle (lokal) |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for date_str in dates:
        day = per_day[date_str]
        for window_id in window_ids:
            base_h = day["shading_hours"][window_id]
            draft_h = day["draft_hours"][window_id]
            lines.append(
                f"| {date_str} | {window_id} | {_fmt(base_h)} | {_fmt(draft_h)} | "
                f"{_fmt(draft_h - base_h)} | "
                f"{_format_diff_intervals(day['draft_intervals'][window_id])} |"
            )
    lines.append("")
    lines.append(f"### {EFFECTIVE_DRAFT_LABEL}")
    lines.append("")
    lines.append(
        "| Datum | Fenster | Baseline (h) | Wirksamer Entwurf (h) | Delta (h) | "
        "Geänderte Intervalle (lokal) |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for date_str in dates:
        day = per_day[date_str]
        for window_id in window_ids:
            base_h = day["shading_hours"][window_id]
            draft_h = day["effective_hours"][window_id]
            lines.append(
                f"| {date_str} | {window_id} | {_fmt(base_h)} | {_fmt(draft_h)} | "
                f"{_fmt(draft_h - base_h)} | "
                f"{_format_diff_intervals(day['effective_intervals'][window_id])} |"
            )
    lines.append("")
    lines.append("## Kühler Sonnentag")
    lines.append("")
    lines.append(
        f"- {cool}: Auswahl aus Apr-Sep 2026 (UTC-Tage) mit "
        f"max `temperature_2m` <= {cool_selection['criteria']['max_temperature_2m_c_lte']} °C und "
        f"max `shortwave_radiation` >= "
        f"{cool_selection['criteria']['max_shortwave_radiation_wm2_gte']} W/m² "
        f"({cool_selection['qualifying_days_count']} qualifizierende Tage; Regel: "
        f"{cool_selection['selection_rule']}; Grenzen erweitert: "
        f"{str(cool_selection['bounds_widened']).lower()})."
    )
    lines.append(
        f"- Gefetchte Maxima dieses Tages: {_fmt(per_day[cool]['max_temp'], 1)} °C, "
        f"{_fmt(per_day[cool]['max_ghi'], 0)} W/m². Ohne thermisches Kriterium "
        f"(Außen <= 20 °C, keine reale Innentemperatur im Archiv) gibt es für kein "
        "Referenzfenster eine Beschattungsentscheidung ON (Baseline-Stunden 0,00; per Test "
        "gepinnt, inkl. synthetischem Hoch-GHI-/Kaltaußen-Fall)."
    )
    lines.append("")
    lines.append(f"## Abend mit fallender Temperatur ({hottest_hot}, 17:00-23:00 lokal)")
    lines.append("")
    lines.append(
        f"Heißester Fixture-Tag nach gefetchtem Stunden-Maximum der sechs Hitzetage: "
        f"{hottest_hot} ({_fmt(per_day[hottest_hot]['max_temp'], 1)} °C). Segment in "
        "Europe/Berlin. Ventilate ist tagsüber im Segment roh UNKNOWN, weil die reale "
        "Innentemperatur im Archiv fehlt (O4: Wärmemodell ist kein Regeleingang, Modi 2/3 "
        "UNKNOWN); die bestätigte Entscheidung bleibt OFF (aus der Nacht gehalten); nachts "
        "ist auch der rohe Wert OFF (Masterregel). Die Temperaturen fallen im Segment "
        "stetig; ohne reale Innentemperatur bleibt der Lüftungs-Outcome UNKNOWN."
    )
    lines.append("")
    lines.append(
        "| Zeit (Europe/Berlin) | Außen (°C) | GHI (W/m²) | "
        "Ventilate bestätigt (roh) | Shading (alle Fenster) |"
    )
    lines.append("| --- | --- | --- | --- | --- |")
    hottest_run = per_day[hottest_hot]["baseline_run"]
    snapshots_by_time = {snap.taken_at: snap for snap in day_snapshots(hottest_hot)}
    for taken_at, step in hottest_run.entries:
        local = taken_at.astimezone(SITE_TIMEZONE)
        if not (17 <= local.hour < 23):
            continue
        snap = snapshots_by_time[taken_at]
        outdoor_reading = snap.readings.get(KEY_TEMP_OUTDOOR)
        ghi_reading = snap.readings.get(KEY_GHI)
        outdoor_value = outdoor_reading.value if outdoor_reading is not None else None
        ghi_value = ghi_reading.value if ghi_reading is not None else None
        ventilate_confirmed = ", ".join(
            sorted({step.windows[w].rules[RuleKind.VENTILATE].decision.value for w in window_ids})
        )
        ventilate_raw = ", ".join(
            sorted(
                {step.windows[w].rules[RuleKind.VENTILATE].raw_decision.value for w in window_ids}
            )
        )
        ventilate = f"{ventilate_confirmed} (raw: {ventilate_raw})"
        shading = ", ".join(
            sorted({step.windows[w].rules[RuleKind.SHADING].decision.value for w in window_ids})
        )
        lines.append(
            f"| {local:%H:%M} | {_fmt(outdoor_value, 1) if outdoor_value is not None else '-'} | "
            f"{_fmt(ghi_value, 0) if ghi_value is not None else '-'} | {ventilate} | {shading} |"
        )
    lines.append("")
    lines.append("## Owner-Freigabe")
    lines.append("")
    lines.append(
        "Der Owner prüft diesen Bericht (Beschattungsintervalle je Tag und Fenster, "
        "Held-/Raw-ON-Stunden, UNKNOWN-Anteile, Datenlücken, Entwurf-Diffs) und gibt die "
        "Entwürfe frei oder ändert sie. Bis dahin bleiben die Entwürfe unverbindlich."
    )
    lines.append("")
    lines.append(
        "- [ ] Bericht geprüft (Held-/Raw-ON-Stunden und Intervalle je Tag/Fenster "
        "plausibel, Ost-Abend-Haltezeiten angesehen)"
    )
    lines.append(
        "- [ ] Gate-Annahme akzeptiert (EXTERNAL maintenance/weather-warning=False im "
        "Replay) oder als Lücke vermerkt"
    )
    lines.append(
        "- [ ] Entwürfe (POA-Schwellen x 0,85 und temp_aussen_a - 2 K) freigegeben oder "
        "mit Änderungswerten zurückgegeben"
    )
    lines.append(
        "- [ ] Datenlücken akzeptiert (reale Innentemperatur/Weather-Warning/Maintenance "
        "fehlen; Prognosen/Daily-High nur aus Archiv abgeleitet; Modi 2/3/5/6/7 UNKNOWN) "
        "und nächste Schritte vermerkt"
    )
    lines.append("- [ ] Freigabe im Panel dokumentiert (Datum/Name im Panel vermerken)")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ACCEPTANCE_PATH.write_text(build_report(), encoding="utf-8")
    print(f"wrote {ACCEPTANCE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

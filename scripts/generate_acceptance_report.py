#!/usr/bin/env python3
"""Generate docs/ACCEPTANCE.md, the replay calibration report (Task 9).

Deterministic development script: loads the committed archive fixtures
(parse_archive_response), builds the reference config from
tests/fixtures/acceptance_windows.json via config.parse_entry_data, runs
run_series(REPLAY) with the baseline thresholds and with one draft config
(all POA thresholds x 0.85), diffs the runs with diff_runs, and renders
the report. Shading hours and draft deltas come from diff_runs only; no
expected decisions are invented or hardcoded.

Data-gap handling: archive snapshots carry no indoor/forecast/daily-high
readings, so modes 2/3/5/6/7 stay UNKNOWN and shading is mode-4-driven.
The archive also carries no maintenance/weather-warning readings; without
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
    return parse_archive_response(load_fixture_dict(date_str))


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
    window_ids = tuple(window.window_id for window in base_config.windows)
    dates = fixture_dates()
    cool = cool_date()
    hottest_hot = max(HOT_DATES, key=lambda d: daily_maxima(d)[0])

    per_day: dict[str, dict[str, Any]] = {}
    flags: set[tuple[bool, bool]] = set()
    for date_str in dates:
        baseline_run = run_day(date_str, base_config, policy=Policy.REPLAY)
        draft_run = run_day(date_str, draft, policy=Policy.REPLAY)
        diff = diff_runs(baseline_run, draft_run)
        for run in (baseline_run, draft_run):
            flags.add((run.not_live_equivalent, run.resolution_limited))
        shading_hours = {}
        draft_hours = {}
        for window_id in window_ids:
            rule_diff = diff.get(window_id, RuleKind.SHADING)
            shading_hours[window_id] = rule_diff.on_seconds_before / 3600.0
            draft_hours[window_id] = rule_diff.on_seconds_after / 3600.0
        new_h, removed_h = _draft_new_removed_hours(diff, window_ids)
        max_temp, max_ghi = daily_maxima(date_str)
        per_day[date_str] = {
            "max_temp": max_temp,
            "max_ghi": max_ghi,
            "shading_hours": shading_hours,
            "draft_hours": draft_hours,
            "unknown_share": _unknown_share(baseline_run, window_ids),
            "new_hours": new_h,
            "removed_hours": removed_h,
            "mode4_true": _mode4_true_entries(baseline_run, window_ids),
            "baseline_run": baseline_run,
        }

    flags_text = ", ".join(
        f"not_live_equivalent={str(nle).lower()}, resolution_limited={str(rl).lower()}"
        for nle, rl in sorted(flags)
    )
    cool_selection = load_fixture_dict(cool)["metadata"]["cool_day_selection"]

    lines: list[str] = []
    lines.append("# Acceptance - Replay-Kalibrierbericht (Task 9)")
    lines.append("")
    lines.append(
        "Keine vorab festgelegten Sollentscheidungen: Dieser Bericht zeigt nur, was `evaluate`/"
        "`run_series`/`diff_runs` aus den archivierten Stundenwerten der Referenzfenster "
        "ableiten. Die importierten Schwellen sind Startwerte; der unten gezeigte Entwurf "
        "bleibt Entwurf, bis der Owner ihn freigibt oder ändert."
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
        "Baseline-Schwellen und ein Entwurf mit allen POA-Schwellen x 0,85 "
        "(`draft_config`); Vergleich ausschließlich über `diff_runs`. "
        "Beschattungsstunden sind Held-Dauern (Eintrag gilt bis zum nächsten Eintrag; "
        "der letzte Eintrag trägt keine Dauer)."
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
        "- Fehlende Innentemperatur/Prognose/Daily-High im Archiv: Modi 2, 3, 5, 6 und 7 "
        "bleiben UNKNOWN (Wärmemodell füllt nichts); eine Beschattung im Replay kommt "
        "ausschließlich aus Modus 4 (`solar_direct`, per Test gepinnt)."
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
        "- Indoor-Temperaturen, 1 h-/2 h-Prognosen, Daily-High/Peak-Zeit, "
        "Weather-Warning und Maintenance fehlen im Archiv vollständig: Modi 2/3/5/6/7 "
        "bleiben roh UNKNOWN, Ventilate ist roh UNKNOWN (bestätigt wird der "
        "Nacht-OFF-Stand gehalten), "
        "und die Beschattung wird von Modus 4 getrieben. UNKNOWN-Einträge halten die "
        "zuletzt bestätigte Entscheidung (Held-Semantik) - lange Ost-Beschattungszeiten "
        "am Abend sind genau dieser Halte-Effekt und beim Owner-Review zu prüfen."
    )
    lines.append(
        "- Der Entwurf x 0,85 senkt alle POA-Schwellen; auf dem Stundenraster ändert er "
        "an den Fixture-Tagen keine Beschattungsstunde (neu/entfallend = 0,00 in der Tabelle, "
        "aus `diff_runs`): Die Stundenwerte liegen entweder deutlich über beiden Schwellen "
        "oder Modus 4 scheitert vorher an anderen Kriterien (z. B. Cooling-Release). "
        "Sub-Stunden-Effekte sind mit `resolution_limited` nicht sichtbar."
    )
    lines.append("")
    lines.append("## Ergebnisse je Tag (Baseline)")
    lines.append("")
    header = (
        "| Datum | Max-Temp (°C) | Max-GHI (W/m²) | "
        + " | ".join(window_ids)
        + " | UNKNOWN-Anteil (Shading) | Entwurf neu (h) | "
        + "Entwurf entfallend (h) | Modus-4-TRUE-Einträge |"
    )
    lines.append(header)
    lines.append("| --- | --- | --- |" + " --- |" * len(window_ids) + " --- | --- | --- | --- |")
    for date_str in dates:
        day = per_day[date_str]
        cells = " | ".join(_fmt(day["shading_hours"][w]) for w in window_ids)
        lines.append(
            f"| {date_str} | {_fmt(day['max_temp'], 1)} | {_fmt(day['max_ghi'], 0)} | {cells} | "
            f"{_fmt(day['unknown_share'] * 100.0, 1)} % | {_fmt(day['new_hours'])} | "
            f"{_fmt(day['removed_hours'])} | {day['mode4_true']} |"
        )
    lines.append("")
    lines.append(
        "Beschattungsstunden je Referenzfenster (Baseline, Held-Dauern aus `diff_runs`). "
        "UNKNOWN-Anteil bezieht sich auf die Shading-Entscheidungen aller Fenster; "
        "Entwurf neu/entfallend summiert die `diff_runs`-Intervalle der Shading-Kanäle "
        "(before != ON -> after == ON bzw. umgekehrt). Der UNKNOWN-Anteil zählt Einträge ohne "
        "bestätigten Stand; rohe UNKNOWN-Modi halten den letzten bestätigten Stand."
    )
    lines.append("")
    lines.append("### Entwurf im Detail (alle POA-Schwellen x 0,85)")
    lines.append("")
    lines.append("| Datum | Fenster | Baseline (h) | Entwurf (h) | Delta (h) |")
    lines.append("| --- | --- | --- | --- | --- |")
    for date_str in dates:
        day = per_day[date_str]
        for window_id in window_ids:
            base_h = day["shading_hours"][window_id]
            draft_h = day["draft_hours"][window_id]
            lines.append(
                f"| {date_str} | {window_id} | {_fmt(base_h)} | {_fmt(draft_h)} | "
                f"{_fmt(draft_h - base_h)} |"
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
        f"(Außen <= 20 °C, keine Innentemperatur im Archiv) gibt es für kein Referenzfenster "
        "eine Beschattungsentscheidung ON (Baseline-Stunden 0,00; per Test gepinnt, "
        "inkl. synthetischem Hoch-GHI-/Kaltaußen-Fall)."
    )
    lines.append("")
    lines.append(f"## Abend mit fallender Temperatur ({hottest_hot}, 17:00-23:00 lokal)")
    lines.append("")
    lines.append(
        f"Heißester Fixture-Tag nach gefetchtem Stunden-Maximum der sechs Hitzetage: "
        f"{hottest_hot} ({_fmt(per_day[hottest_hot]['max_temp'], 1)} °C). Segment in "
        "Europe/Berlin. Ventilate ist tagsüber im Segment roh UNKNOWN, weil "
        "Indoor-Temperatur und Prognose im Archiv fehlen (Modi 2/3 UNKNOWN); die bestätigte "
        "Entscheidung bleibt OFF (aus der Nacht gehalten); nachts ist auch "
        "der rohe Wert OFF (Masterregel). "
        "Die Temperaturen fallen im Segment stetig; ohne Forecast/Indoor bleibt der "
        "Lüftungs-Outcome UNKNOWN."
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
        "UNKNOWN-Anteile, Datenlücken, Entwurf-Diff) und gibt den Entwurf frei oder "
        "ändert ihn. Bis dahin bleibt der Entwurf unverbindlich."
    )
    lines.append("")
    lines.append(
        "- [ ] Bericht geprüft (Beschattungsstunden je Tag/Fenster plausibel, "
        "Ost-Abend-Haltezeiten angesehen)"
    )
    lines.append(
        "- [ ] Gate-Annahme akzeptiert (EXTERNAL maintenance/weather-warning=False im "
        "Replay) oder als Lücke vermerkt"
    )
    lines.append(
        "- [ ] Entwurf (alle POA-Schwellen x 0,85) freigegeben oder mit "
        "Änderungswerten zurückgegeben"
    )
    lines.append(
        "- [ ] Datenlücken akzeptiert (Indoor/Prognose/Daily-High fehlen im Archiv; "
        "Modi 2/3/5/6/7 UNKNOWN) und nächste Schritte vermerkt"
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

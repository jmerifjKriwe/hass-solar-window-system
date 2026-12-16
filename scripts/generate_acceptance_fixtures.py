#!/usr/bin/env python3
"""Generate the committed archive acceptance fixtures (development only).

Fetches hourly Open-Meteo archive data for the six named hot days plus one
cool sunny day at the site (50.29 / 8.87) using exactly the URL parameters
of ``custom_components.solar_window_system.archive`` (same variables,
``timezone=UTC``, wind units km/h), and writes deterministic JSON files
``tests/fixtures/archive_2026-<date>.json`` (raw API payload plus a
``metadata`` block with the fetch params).

Cool sunny day: searched over April-September 2026 (UTC days) for
``max(temperature_2m) <= 20 C`` and ``max(shortwave_radiation) >= 650 W/m2``.
Among qualifying days the one with the highest shortwave maximum wins
(earliest date on ties). Only if no day qualifies are the bounds widened
(Oct-Dec 2025 and Jan-Mar 2026) and that widening is recorded in the
fixture metadata. Tests run offline against the committed fixtures; this
script is only needed to regenerate them.
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from custom_components.solar_window_system.archive import (  # noqa: E402
    ARCHIVE_HOURLY_VARIABLES,
    ARCHIVE_URL,
)

LATITUDE_DEG = 50.29
LONGITUDE_DEG = 8.87
TIMEZONE_NAME = "Europe/Berlin"
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures"

HOT_DATES = (
    "2026-07-30",
    "2026-06-27",
    "2026-06-26",
    "2026-08-15",
    "2026-06-28",
    "2026-08-03",
)

COOL_MAX_TEMP_C = 20.0
COOL_MIN_SHORTWAVE_WM2 = 650.0
COOL_SEARCH_RANGES = (("2026-04-01", "2026-09-30"),)
COOL_WIDENED_RANGES = (("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31"))


def fetch_params(start_date: str, end_date: str) -> dict[str, Any]:
    return {
        "latitude": LATITUDE_DEG,
        "longitude": LONGITUDE_DEG,
        "start_date": start_date,
        "end_date": end_date,
        "hourly": ARCHIVE_HOURLY_VARIABLES,
        "timezone": "UTC",
        "wind_speed_unit": "kmh",
        "wind_gust_unit": "kmh",
    }


def fetch(start_date: str, end_date: str) -> dict[str, Any]:
    url = f"{ARCHIVE_URL}?{urllib.parse.urlencode(fetch_params(start_date, end_date))}"
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - fixed API URL
        payload = json.load(response)
    if not isinstance(payload, dict) or "hourly" not in payload:
        raise RuntimeError(f"unexpected archive payload for {start_date}..{end_date}: {payload!r}")
    return payload


def daily_maxima(hourly: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """UTC date -> (max temperature_2m, max shortwave_radiation), ignoring nulls."""
    maxima: dict[str, list[float]] = {}
    for index, stamp in enumerate(hourly.get("time") or []):
        day = str(stamp)[:10]
        temperatures = hourly.get("temperature_2m") or []
        shortwave = hourly.get("shortwave_radiation") or []
        temp = temperatures[index] if index < len(temperatures) else None
        sw = shortwave[index] if index < len(shortwave) else None
        entry = maxima.setdefault(day, [float("-inf"), float("-inf")])
        if temp is not None:
            entry[0] = max(entry[0], float(temp))
        if sw is not None:
            entry[1] = max(entry[1], float(sw))
    return {
        day: (temp, sw)
        for day, (temp, sw) in maxima.items()
        if temp != float("-inf") and sw != float("-inf")
    }


def _month_chunks(start: str, end: str) -> list[tuple[str, str]]:
    chunks = []
    year, month = int(start[:4]), int(start[5:7])
    end_year, end_month = int(end[:4]), int(end[5:7])
    while (year, month) <= (end_year, end_month):
        month_start = f"{year:04d}-{month:02d}-01"
        if month == 12:
            next_year, next_month = year + 1, 1
        else:
            next_year, next_month = year, month + 1
        month_end = f"{next_year:04d}-{next_month:02d}-01"
        chunks.append((month_start, month_end))
        year, month = next_year, next_month
    # Trim the first/last chunk to the requested bounds (day granularity).
    trimmed = []
    for chunk_start, next_month_start in chunks:
        seg_start = max(chunk_start, start)
        # month_end is exclusive; inclusive end is the day before it.
        from datetime import date, timedelta

        seg_end_date = min(
            date.fromisoformat(next_month_start) - timedelta(days=1), date.fromisoformat(end)
        )
        trimmed.append((seg_start, seg_end_date.isoformat()))
    return trimmed


def find_cool_day() -> tuple[str, dict[str, Any]]:
    ranges_used = list(COOL_SEARCH_RANGES)
    widened = False
    qualifying: list[tuple[str, float, float]] = []

    def scan(ranges: tuple[tuple[str, str], ...]) -> None:
        for range_start, range_end in ranges:
            for chunk_start, chunk_end in _month_chunks(range_start, range_end):
                payload = fetch(chunk_start, chunk_end)
                for day, (max_temp, max_sw) in sorted(daily_maxima(payload["hourly"]).items()):
                    if max_temp <= COOL_MAX_TEMP_C and max_sw >= COOL_MIN_SHORTWAVE_WM2:
                        qualifying.append((day, max_temp, max_sw))

    scan(COOL_SEARCH_RANGES)
    if not qualifying:
        widened = True
        ranges_used.extend(COOL_WIDENED_RANGES)
        scan(COOL_WIDENED_RANGES)
    if not qualifying:
        raise RuntimeError(
            "no cool sunny day found (max temperature_2m <= "
            f"{COOL_MAX_TEMP_C} C and max shortwave_radiation >= {COOL_MIN_SHORTWAVE_WM2} W/m2)"
        )
    qualifying.sort(key=lambda item: (-item[2], item[0]))
    chosen_date, chosen_temp, chosen_sw = qualifying[0]
    selection = {
        "criteria": {
            "max_temperature_2m_c_lte": COOL_MAX_TEMP_C,
            "max_shortwave_radiation_wm2_gte": COOL_MIN_SHORTWAVE_WM2,
        },
        "search_ranges_utc": [list(r) for r in ranges_used],
        "bounds_widened": widened,
        "qualifying_days_count": len(qualifying),
        "selection_rule": (
            "highest daily shortwave maximum among qualifying UTC days; earliest date on ties"
        ),
        "chosen_date": chosen_date,
        "chosen_daily_max_temperature_c": chosen_temp,
        "chosen_daily_max_shortwave_wm2": chosen_sw,
    }
    return chosen_date, selection


def write_fixture(date_str: str, kind: str, extra_metadata: dict[str, Any]) -> Path:
    payload = fetch(date_str, date_str)
    maxima = daily_maxima(payload["hourly"]).get(date_str)
    if maxima is None:
        raise RuntimeError(f"archive payload for {date_str} contains no usable hourly data")
    metadata: dict[str, Any] = {
        "generator": "scripts/generate_acceptance_fixtures.py",
        "kind": kind,
        "intended_date": date_str,
        "source_url": ARCHIVE_URL,
        "fetch_params": fetch_params(date_str, date_str),
        "site": {
            "latitude_deg": LATITUDE_DEG,
            "longitude_deg": LONGITUDE_DEG,
            "timezone_name": TIMEZONE_NAME,
        },
        "hourly_stamps_timezone": "UTC (as requested; archive.py takes midpoint snapshots)",
        "daily_max_temperature_c": maxima[0],
        "daily_max_shortwave_radiation_wm2": maxima[1],
    }
    metadata.update(extra_metadata)
    # Drop volatile API fields (e.g. generationtime_ms) so regeneration is
    # byte-stable for unchanged archive data.
    fixture = {key: value for key, value in payload.items() if key != "generationtime_ms"}
    fixture["metadata"] = metadata
    path = FIXTURE_DIR / f"archive_{date_str}.json"
    text = json.dumps(fixture, sort_keys=True, indent=1, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def main() -> int:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for date_str in HOT_DATES:
        path = write_fixture(date_str, "hot", {})
        print(f"wrote {path}")
    cool_date, selection = find_cool_day()
    path = write_fixture(cool_date, "cool_sunny", {"cool_day_selection": selection})
    print(f"wrote {path} (cool sunny day, selection: {selection['selection_rule']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Generate the committed NOAA reference fixture with pvlib (development only).

This script is a development aid. pvlib is deliberately NOT a runtime or test
dependency: the engine never imports pvlib, and `requirements-test.txt` does not
list it. Run it in a throwaway environment, for example:

    uv venv --python 3.14 /tmp/opencode/pvlib-venv
    uv pip install --python /tmp/opencode/pvlib-venv/bin/python pvlib==0.16.1
    /tmp/opencode/pvlib-venv/bin/python scripts/generate_reference_fixtures.py

The script writes `tests/fixtures/noaa_reference.json`.

Geometric elevation without atmospheric refraction
--------------------------------------------------
The call is `pvlib.solarposition.spa_python(times, latitude=50.29,
longitude=8.87, altitude=0, pressure=0, temperature=12, delta_t=67.0,
how="numpy")`.

Verified against the installed pvlib 0.16.1 source
(`pvlib/solarposition.py` and `pvlib/spa.py`):

- `spa_python` divides `pressure` by 100 (to millibars) and passes it to
  `spa.solar_position`.
- `spa.solar_position_numpy` computes `e0 =
  topocentric_elevation_angle_without_atmosphere(...)`, then
  `delta_e = atmospheric_refraction_correction(pressure, ...)`. The refraction
  term is proportional to `pressure / 1010.0`, so `pressure=0` yields
  `delta_e == 0`.
- The returned column `elevation` is `e0` (geometric, unrefracted), and
  `zenith` is its topocentric zenith without atmosphere. With `pressure=0`,
  `apparent_elevation` equals `elevation` as well; this script asserts both
  identities on every row before writing the fixture.

Azimuth is pvlib's topocentric azimuth clockwise from north in degrees.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pvlib
from pvlib.solarposition import spa_python

LATITUDE_DEG = 50.29
LONGITUDE_DEG = 8.87
TOLERANCE_DEG = 0.2
FIXTURE_PATH = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "noaa_reference.json"

CASES: list[tuple[str, str]] = [
    ("summer_solstice_near_sunrise_below_horizon", "2026-06-21T03:15:00+00:00"),
    ("summer_solstice_near_sunrise", "2026-06-21T03:30:00+00:00"),
    ("summer_solstice_morning", "2026-06-21T04:00:00+00:00"),
    ("summer_solstice_midmorning", "2026-06-21T07:00:00+00:00"),
    ("summer_solstice_solar_noon", "2026-06-21T11:30:00+00:00"),
    ("summer_solstice_afternoon", "2026-06-21T17:00:00+00:00"),
    ("summer_solstice_near_sunset", "2026-06-21T19:30:00+00:00"),
    ("winter_solstice_near_sunrise_below_horizon", "2026-12-21T07:15:00+00:00"),
    ("winter_solstice_near_sunrise", "2026-12-21T07:30:00+00:00"),
    ("winter_solstice_morning", "2026-12-21T08:00:00+00:00"),
    ("winter_solstice_solar_noon", "2026-12-21T11:30:00+00:00"),
    ("winter_solstice_afternoon", "2026-12-21T14:00:00+00:00"),
    ("winter_solstice_near_sunset", "2026-12-21T15:15:00+00:00"),
    ("equinox_solar_noon", "2026-03-20T11:00:00+00:00"),
]


def generate() -> dict[str, object]:
    times = pd.DatetimeIndex([pd.Timestamp(time_utc) for _, time_utc in CASES])
    positions = spa_python(
        times,
        latitude=LATITUDE_DEG,
        longitude=LONGITUDE_DEG,
        altitude=0.0,
        pressure=0.0,
        temperature=12.0,
        delta_t=67.0,
        how="numpy",
    )

    cases: list[dict[str, object]] = []
    for (label, time_utc), (_, row) in zip(CASES, positions.iterrows(), strict=True):
        elevation = float(row["elevation"])
        zenith_elevation = 90.0 - float(row["zenith"])
        apparent_elevation = float(row["apparent_elevation"])
        if abs(elevation - zenith_elevation) > 1e-6 or abs(elevation - apparent_elevation) > 1e-6:
            raise RuntimeError(
                f"{label}: pressure=0 should remove refraction, got "
                f"elevation={elevation}, 90-zenith={zenith_elevation}, "
                f"apparent_elevation={apparent_elevation}"
            )
        # Sanity-check that the selected instants really include near-sunrise cases.
        parsed = datetime.fromisoformat(time_utc).astimezone(UTC)
        assert parsed.tzinfo is not None
        cases.append(
            {
                "label": label,
                "time_utc": parsed.isoformat(),
                "elevation_deg": round(elevation, 4),
                "azimuth_deg": round(float(row["azimuth"]), 4),
            }
        )

    if not any(-2.0 < float(case["elevation_deg"]) < 3.0 for case in cases):
        raise RuntimeError("fixture must include near-sunrise positions")

    return {
        "metadata": {
            "generator": "scripts/generate_reference_fixtures.py",
            "pvlib_version": pvlib.__version__,
            "site": {
                "latitude_deg": LATITUDE_DEG,
                "longitude_deg": LONGITUDE_DEG,
            },
            "tolerance_deg": TOLERANCE_DEG,
            "refraction": "none (geometric topocentric elevation, no atmospheric refraction)",
            "method": (
                "pvlib.solarposition.spa_python (NREL SPA), altitude=0, pressure=0, "
                "temperature=12, delta_t=67.0, how='numpy'; elevation is the geometric "
                "topocentric elevation without atmospheric refraction (pressure=0 makes "
                "spa.atmospheric_refraction_correction() return 0; verified equal to "
                "90 - zenith and apparent_elevation)"
            ),
            "azimuth_convention": "degrees clockwise from north",
            "reproduction": (
                "uv venv --python 3.14 /tmp/opencode/pvlib-venv && "
                "uv pip install --python /tmp/opencode/pvlib-venv/bin/python pvlib==0.16.1 "
                "&& /tmp/opencode/pvlib-venv/bin/python scripts/generate_reference_fixtures.py"
            ),
        },
        "cases": cases,
    }


def main() -> None:
    fixture = generate()
    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(
        json.dumps(fixture, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {FIXTURE_PATH} with {len(fixture['cases'])} cases")


if __name__ == "__main__":
    main()

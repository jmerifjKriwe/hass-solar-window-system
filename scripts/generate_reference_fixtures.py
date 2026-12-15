#!/usr/bin/env python3
"""Generate the committed reference fixtures with pvlib (development only).

This script is a development aid. pvlib is deliberately NOT a runtime or test
dependency: the engine never imports pvlib, and `requirements-test.txt` does not
list it. Run it in a throwaway environment, for example:

    uv venv --python 3.14 /tmp/opencode/pvlib-venv
    uv pip install --python /tmp/opencode/pvlib-venv/bin/python pvlib==0.16.1
    /tmp/opencode/pvlib-venv/bin/python scripts/generate_reference_fixtures.py

The script writes `tests/fixtures/noaa_reference.json` and
`tests/fixtures/irradiance_reference.json`.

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
import math
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pvlib
from pvlib import irradiance as pvlib_irradiance
from pvlib.solarposition import spa_python

LATITUDE_DEG = 50.29
LONGITUDE_DEG = 8.87
TOLERANCE_DEG = 0.2
FIXTURE_PATH = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "noaa_reference.json"
IRRADIANCE_FIXTURE_PATH = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "irradiance_reference.json"
)
HAYDAVIES_TOLERANCE_WM2 = 1.0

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


ERBS_CASE_SPECS: tuple[tuple[str, str, float, float, float, float], ...] = (
    ("summer_noon_erbs_south", "2026-06-21T11:30:00+00:00", 850.0, 180.0, 90.0, 0.2),
    ("summer_morning_erbs_east", "2026-06-21T07:00:00+00:00", 600.0, 90.0, 90.0, 0.2),
    ("summer_afternoon_erbs_west", "2026-06-21T17:00:00+00:00", 450.0, 270.0, 90.0, 0.2),
    ("winter_noon_erbs_south", "2026-12-21T11:30:00+00:00", 250.0, 180.0, 90.0, 0.2),
)

HAYDAVIES_CASE_SPECS: tuple[tuple[str, str, float, float, float, float, float], ...] = (
    ("summer_noon_haydavies_south", "2026-06-21T11:30:00+00:00", 850.0, 120.0, 180.0, 90.0, 0.2),
    ("summer_morning_haydavies_east", "2026-06-21T07:00:00+00:00", 600.0, 100.0, 90.0, 90.0, 0.2),
    ("summer_afternoon_haydavies_west", "2026-06-21T17:00:00+00:00", 450.0, 90.0, 270.0, 90.0, 0.2),
    (
        "summer_noon_haydavies_north_backside",
        "2026-06-21T11:30:00+00:00",
        850.0,
        120.0,
        0.0,
        90.0,
        0.2,
    ),
)

LOW_SUN_CASE_SPECS: tuple[tuple[str, str, float, float | None, float, float, float], ...] = (
    (
        "summer_sunrise_low_sun_explicit_dhi",
        "2026-06-21T03:40:00+00:00",
        15.0,
        8.0,
        90.0,
        90.0,
        0.2,
    ),
    (
        "summer_sunrise_low_sun_erbs",
        "2026-06-21T03:40:00+00:00",
        15.0,
        None,
        90.0,
        90.0,
        0.2,
    ),
)


def _sun_for_case(time_utc: str) -> tuple[float, float, int]:
    """Return geometric sun elevation/azimuth rounded to 4 decimals and day of year."""
    timestamp = pd.Timestamp(time_utc)
    position = spa_python(
        pd.DatetimeIndex([timestamp]),
        latitude=LATITUDE_DEG,
        longitude=LONGITUDE_DEG,
        altitude=0.0,
        pressure=0.0,
        temperature=12.0,
        delta_t=67.0,
        how="numpy",
    ).iloc[0]
    parsed = datetime.fromisoformat(time_utc).astimezone(UTC)
    day_of_year = parsed.timetuple().tm_yday
    return round(float(position["elevation"]), 4), round(float(position["azimuth"]), 4), day_of_year


def _pvlib_poa_components(
    ghi: float,
    dhi: float,
    dni: float,
    solar_zenith: float,
    solar_azimuth: float,
    surface_azimuth: float,
    surface_tilt: float,
    albedo: float,
    day_of_year: int,
) -> dict[str, float]:
    dni_extra = float(pvlib_irradiance.get_extra_radiation(day_of_year))
    sky_diffuse = float(
        pvlib_irradiance.haydavies(
            surface_tilt,
            surface_azimuth,
            dhi,
            dni,
            dni_extra,
            solar_zenith=solar_zenith,
            solar_azimuth=solar_azimuth,
        )
    )
    beam = float(
        pvlib_irradiance.beam_component(
            surface_tilt,
            surface_azimuth,
            solar_zenith,
            solar_azimuth,
            dni,
        )
    )
    ground_reflected = float(pvlib_irradiance.get_ground_diffuse(surface_tilt, ghi, albedo))
    return {
        "dni_extra_wm2": round(dni_extra, 4),
        "beam_wm2": round(beam, 4),
        "sky_diffuse_wm2": round(sky_diffuse, 4),
        "ground_reflected_wm2": round(ground_reflected, 4),
        "total_wm2": round(beam + sky_diffuse + ground_reflected, 4),
    }


def generate_irradiance() -> dict[str, object]:
    erbs_cases: list[dict[str, object]] = []
    for label, time_utc, ghi, surface_azimuth, surface_tilt, albedo in ERBS_CASE_SPECS:
        elevation, azimuth, day_of_year = _sun_for_case(time_utc)
        solar_zenith = 90.0 - elevation
        erbs = pvlib_irradiance.erbs(ghi, solar_zenith, day_of_year)
        dhi = float(erbs["dhi"])
        dni = float(erbs["dni"])
        kt = float(erbs["kt"])
        components = _pvlib_poa_components(
            ghi,
            dhi,
            dni,
            solar_zenith,
            azimuth,
            surface_azimuth,
            surface_tilt,
            albedo,
            day_of_year,
        )
        erbs_cases.append(
            {
                "label": label,
                "time_utc": time_utc,
                "day_of_year": day_of_year,
                "ghi_wm2": ghi,
                "albedo": albedo,
                "sun": {"elevation_deg": elevation, "azimuth_deg": azimuth},
                "surface": {"azimuth_deg": surface_azimuth, "tilt_deg": surface_tilt},
                "expected": {
                    "erbs_dhi_wm2": round(dhi, 4),
                    "erbs_dni_wm2": round(dni, 4),
                    "erbs_kt": round(kt, 6),
                    **components,
                },
            }
        )

    haydavies_cases: list[dict[str, object]] = []
    for label, time_utc, ghi, dhi, surface_azimuth, surface_tilt, albedo in HAYDAVIES_CASE_SPECS:
        elevation, azimuth, day_of_year = _sun_for_case(time_utc)
        solar_zenith = 90.0 - elevation
        # Matches the engine's deterministic beam-horizontal relation for elevation >= 3 deg.
        dni = (ghi - dhi) / math.cos(math.radians(solar_zenith))
        components = _pvlib_poa_components(
            ghi,
            dhi,
            dni,
            solar_zenith,
            azimuth,
            surface_azimuth,
            surface_tilt,
            albedo,
            day_of_year,
        )
        haydavies_cases.append(
            {
                "label": label,
                "time_utc": time_utc,
                "day_of_year": day_of_year,
                "ghi_wm2": ghi,
                "dhi_wm2": dhi,
                "albedo": albedo,
                "sun": {"elevation_deg": elevation, "azimuth_deg": azimuth},
                "surface": {"azimuth_deg": surface_azimuth, "tilt_deg": surface_tilt},
                "expected": {
                    "dni_wm2": round(dni, 4),
                    **components,
                },
            }
        )

    low_sun_cases: list[dict[str, object]] = []
    for (
        label,
        time_utc,
        ghi,
        dhi_input,
        surface_azimuth,
        surface_tilt,
        albedo,
    ) in LOW_SUN_CASE_SPECS:
        elevation, azimuth, day_of_year = _sun_for_case(time_utc)
        if not 0.0 < elevation < 3.0:
            raise RuntimeError(f"{label}: expected elevation below 3 degrees, got {elevation}")
        solar_zenith = 90.0 - elevation
        if dhi_input is None:
            erbs = pvlib_irradiance.erbs(ghi, solar_zenith, day_of_year)
            dhi_resolved = float(erbs["dhi"])
        else:
            dhi_resolved = dhi_input
        sky_guard = dhi_resolved * (1.0 + math.cos(math.radians(surface_tilt))) / 2.0
        ground_reflected = float(pvlib_irradiance.get_ground_diffuse(surface_tilt, ghi, albedo))
        expected: dict[str, object] = {
            "resolved_dhi_wm2": round(dhi_resolved, 4),
            "sky_diffuse_wm2": round(sky_guard, 4),
            "ground_reflected_wm2": round(ground_reflected, 4),
        }
        low_sun_cases.append(
            {
                "label": label,
                "time_utc": time_utc,
                "day_of_year": day_of_year,
                "ghi_wm2": ghi,
                "dhi_wm2": dhi_input,
                "albedo": albedo,
                "sun": {"elevation_deg": elevation, "azimuth_deg": azimuth},
                "surface": {"azimuth_deg": surface_azimuth, "tilt_deg": surface_tilt},
                "expected": expected,
            }
        )

    return {
        "metadata": {
            "generator": "scripts/generate_reference_fixtures.py",
            "pvlib_version": pvlib.__version__,
            "site": {
                "latitude_deg": LATITUDE_DEG,
                "longitude_deg": LONGITUDE_DEG,
            },
            "tolerance_haydavies_wm2": HAYDAVIES_TOLERANCE_WM2,
            "sun_source": (
                "pvlib.solarposition.spa_python (NREL SPA), altitude=0, pressure=0, "
                "temperature=12, delta_t=67.0, how='numpy' (geometric elevation without "
                "refraction); sun angles rounded to 4 decimals before reference irradiance "
                "calculation; day_of_year from UTC timestamp"
            ),
            "erbs": (
                "pvlib.irradiance.erbs(ghi, solar_zenith, day_of_year) with Spencer "
                "extraterrestrial radiation from pvlib.irradiance.get_extra_radiation"
            ),
            "haydavies": (
                "pvlib.irradiance.haydavies(surface_tilt, surface_azimuth, dhi, dni, "
                "dni_extra, solar_zenith=..., solar_azimuth=...) with dni=(ghi-dhi)/cos(zenith); "
                "ground from pvlib.irradiance.get_ground_diffuse; beam from "
                "pvlib.irradiance.beam_component"
            ),
            "low_sun_guard": (
                "below 3 degrees elevation the engine returns beam/total None and uses the "
                "isotropic sky guard dhi * (1 + cos(tilt)) / 2; expected sky values in "
                "low_sun_cases are that guard, not pvlib haydavies"
            ),
            "reproduction": (
                "uv venv --python 3.14 /tmp/opencode/pvlib-venv && "
                "uv pip install --python /tmp/opencode/pvlib-venv/bin/python pvlib==0.16.1 "
                "&& /tmp/opencode/pvlib-venv/bin/python scripts/generate_reference_fixtures.py"
            ),
        },
        "erbs_cases": erbs_cases,
        "haydavies_cases": haydavies_cases,
        "low_sun_cases": low_sun_cases,
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    fixture = generate()
    _write_json(FIXTURE_PATH, fixture)
    print(f"Wrote {FIXTURE_PATH} with {len(fixture['cases'])} cases")

    irradiance_fixture = generate_irradiance()
    _write_json(IRRADIANCE_FIXTURE_PATH, irradiance_fixture)
    print(
        f"Wrote {IRRADIANCE_FIXTURE_PATH} with "
        f"{len(irradiance_fixture['erbs_cases'])} Erbs, "
        f"{len(irradiance_fixture['haydavies_cases'])} Hay-Davies, "
        f"{len(irradiance_fixture['low_sun_cases'])} low-sun cases"
    )


if __name__ == "__main__":
    main()

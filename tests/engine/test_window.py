"""Tests for window geometry, physical visibility and window heat load."""

from __future__ import annotations

import math

import pytest

from custom_components.solar_window_system.engine.irradiance import PoaIrradiance, poa_irradiance
from custom_components.solar_window_system.engine.model import Surface
from custom_components.solar_window_system.engine.solar import SunPosition
from custom_components.solar_window_system.engine.window import (
    WindowGeometry,
    WindowLoad,
    window_load,
)


def south_geometry(**overrides: object) -> WindowGeometry:
    values: dict[str, object] = {
        "window_id": "living_south",
        "azimuth_deg": 180.0,
        "width_m": 1.2,
        "height_m": 1.0,
        "frame_width_m": 0.1,
        "shade_depth_m": 0.0,
        "shade_offset_m": 0.0,
    }
    values.update(overrides)
    return WindowGeometry(**values)  # type: ignore[arg-type]


def make_poa(
    sun: SunPosition, surface: Surface, ghi: float = 600.0, dhi: float = 100.0
) -> PoaIrradiance:
    return poa_irradiance(ghi=ghi, dhi=dhi, sun=sun, surface=surface, albedo=0.2)


def test_geometry_effective_glass_area() -> None:
    geometry = WindowGeometry(
        window_id="w",
        azimuth_deg=180.0,
        width_m=1.5,
        height_m=1.2,
        frame_width_m=0.125,
    )
    sun = SunPosition(elevation_deg=30.0, azimuth_deg=180.0, day_of_year=172)
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    poa = make_poa(sun, surface)

    load = window_load(geometry, sun, poa, g_value=0.6)

    assert load.effective_area_m2 == pytest.approx((1.5 - 0.25) * (1.2 - 0.25))
    assert load.effective_area_m2 == pytest.approx(1.1875)


def test_geometry_rejects_invalid_dimensions() -> None:
    with pytest.raises(ValueError):
        WindowGeometry(window_id="w", azimuth_deg=180.0, width_m=0.25, height_m=1.0)
    with pytest.raises(ValueError):
        WindowGeometry(window_id="w", azimuth_deg=180.0, width_m=1.0, height_m=0.25)
    with pytest.raises(ValueError):
        WindowGeometry(window_id="w", azimuth_deg=180.0, width_m=0.1, height_m=1.0)


def test_geometry_rejects_negative_shade_values() -> None:
    with pytest.raises(ValueError):
        WindowGeometry(
            window_id="w",
            azimuth_deg=180.0,
            width_m=1.0,
            height_m=1.0,
            shade_depth_m=-0.1,
        )
    with pytest.raises(ValueError):
        WindowGeometry(
            window_id="w",
            azimuth_deg=180.0,
            width_m=1.0,
            height_m=1.0,
            shade_offset_m=-0.1,
        )
    with pytest.raises(ValueError):
        WindowGeometry(
            window_id="w",
            azimuth_deg=180.0,
            width_m=1.0,
            height_m=1.0,
            frame_width_m=-0.01,
        )


def test_g_value_outside_zero_to_one_raises() -> None:
    geometry = south_geometry()
    sun = SunPosition(elevation_deg=30.0, azimuth_deg=180.0, day_of_year=172)
    poa = make_poa(sun, Surface(180.0, 90.0))

    for value in (-0.01, 1.01, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            window_load(geometry, sun, poa, g_value=value)


def test_overhang_shades_high_sun_more_than_low_sun() -> None:
    geometry = south_geometry(
        width_m=1.2,
        height_m=1.0,
        frame_width_m=0.1,
        shade_depth_m=0.5,
        shade_offset_m=0.0,
    )
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    high_sun = SunPosition(elevation_deg=60.0, azimuth_deg=180.0, day_of_year=172)
    low_sun = SunPosition(elevation_deg=30.0, azimuth_deg=180.0, day_of_year=172)
    high_poa = make_poa(high_sun, surface)
    low_poa = make_poa(low_sun, surface)

    high_load = window_load(geometry, high_sun, high_poa, g_value=0.6)
    low_load = window_load(geometry, low_sun, low_poa, g_value=0.6)

    high_expected = 1.0 - (0.5 * math.tan(math.radians(60.0))) / 1.0
    low_expected = 1.0 - (0.5 * math.tan(math.radians(30.0))) / 1.0
    assert high_load.visible is True
    assert low_load.visible is True
    assert high_load.shading_factor == pytest.approx(high_expected)
    assert low_load.shading_factor == pytest.approx(low_expected)
    assert high_load.shading_factor < low_load.shading_factor
    assert high_load.beam_wm2 == pytest.approx(high_poa.beam_wm2 * high_expected)
    assert high_load.total_wm2 == pytest.approx(
        high_poa.beam_wm2 * high_expected + high_poa.diffuse_wm2
    )


def test_overhang_offset_reduces_shading_and_clamps() -> None:
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    sun = SunPosition(elevation_deg=60.0, azimuth_deg=180.0, day_of_year=172)
    poa = make_poa(sun, surface)
    offset_geometry = south_geometry(shade_depth_m=0.5, shade_offset_m=0.2)
    full_geometry = south_geometry(height_m=0.5, shade_depth_m=1.0, frame_width_m=0.05)

    offset_load = window_load(offset_geometry, sun, poa, g_value=0.6)
    full_load = window_load(full_geometry, sun, poa, g_value=0.6)

    expected = 1.0 - max(0.0, 0.5 * math.tan(math.radians(60.0)) - 0.2) / 1.0
    assert offset_load.shading_factor == pytest.approx(expected)
    assert full_load.shading_factor == 0.0


def test_diffuse_passes_unscaled_through_overhang_shading() -> None:
    geometry = south_geometry(shade_depth_m=0.8)
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    sun = SunPosition(elevation_deg=60.0, azimuth_deg=180.0, day_of_year=172)
    poa = make_poa(sun, surface)

    load = window_load(geometry, sun, poa, g_value=0.6)

    assert load.shading_factor < 1.0
    assert load.diffuse_wm2 == pytest.approx(poa.diffuse_wm2)
    assert load.diffuse_wm2 != pytest.approx(poa.diffuse_wm2 * load.shading_factor)


def test_sun_behind_facade_has_zero_beam_and_known_diffuse_load() -> None:
    geometry = south_geometry()
    sun = SunPosition(elevation_deg=30.0, azimuth_deg=0.0, day_of_year=355)
    window_surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    poa = make_poa(sun, window_surface, ghi=500.0, dhi=100.0)

    load = window_load(geometry, sun, poa, g_value=0.7)

    assert load.visible is False
    assert load.beam_wm2 == 0.0
    assert load.diffuse_wm2 == pytest.approx(poa.diffuse_wm2)
    assert load.diffuse_wm2 > 0.0
    assert load.total_wm2 == pytest.approx(poa.diffuse_wm2)
    assert load.total_w is not None
    assert load.total_w == pytest.approx(poa.diffuse_wm2 * 0.7 * load.effective_area_m2)


def test_low_sun_visible_propagates_none_beam_and_total() -> None:
    geometry = south_geometry()
    sun = SunPosition(elevation_deg=2.0, azimuth_deg=180.0, day_of_year=172)
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    poa = make_poa(sun, surface, ghi=20.0, dhi=10.0)

    load = window_load(geometry, sun, poa, g_value=0.6)

    assert poa.low_sun is True
    assert list(load.__dataclass_fields__) == [
        "beam_wm2",
        "diffuse_wm2",
        "total_wm2",
        "total_w",
        "visible",
        "shading_factor",
        "effective_area_m2",
    ]
    assert load.visible is True
    assert load.beam_wm2 is None
    assert load.total_wm2 is None
    assert load.total_w is None
    assert load.diffuse_wm2 == pytest.approx(poa.diffuse_wm2)
    assert load.shading_factor == 1.0


def test_low_sun_not_visible_has_zero_beam_and_known_diffuse() -> None:
    geometry = south_geometry()
    sun = SunPosition(elevation_deg=2.0, azimuth_deg=0.0, day_of_year=172)
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    poa = make_poa(sun, surface, ghi=20.0, dhi=10.0)

    load = window_load(geometry, sun, poa, g_value=0.6)

    assert load.visible is False
    assert load.beam_wm2 == 0.0
    assert load.diffuse_wm2 == pytest.approx(poa.diffuse_wm2)
    assert load.total_wm2 == pytest.approx(poa.diffuse_wm2)
    assert load.total_w is not None


def test_sun_at_horizon_is_not_visible() -> None:
    geometry = south_geometry()
    sun = SunPosition(elevation_deg=0.0, azimuth_deg=180.0, day_of_year=172)
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    poa = make_poa(sun, surface, ghi=10.0, dhi=5.0)

    load = window_load(geometry, sun, poa, g_value=0.6)

    assert load.visible is False
    assert load.beam_wm2 == 0.0


def test_g_value_scales_heat_load_and_zero_gives_zero() -> None:
    geometry = south_geometry()
    sun = SunPosition(elevation_deg=40.0, azimuth_deg=180.0, day_of_year=172)
    poa = make_poa(sun, Surface(180.0, 90.0))

    load_06 = window_load(geometry, sun, poa, g_value=0.6)
    load_03 = window_load(geometry, sun, poa, g_value=0.3)
    load_00 = window_load(geometry, sun, poa, g_value=0.0)

    assert load_06.total_wm2 is not None
    assert load_06.total_w == pytest.approx(load_06.total_wm2 * 0.6 * (1.2 - 0.2) * (1.0 - 0.2))
    assert load_06.total_w is not None
    assert load_03.total_w is not None
    assert load_06.total_w == pytest.approx(2.0 * load_03.total_w)
    assert load_00.total_w == 0.0

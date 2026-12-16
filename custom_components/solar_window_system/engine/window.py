"""Window geometry, physical visibility, overhang shading and heat load.

Visibility is physical only: the sun is visible when it is above the horizon
and its incidence angle on the window plane is below 90 degrees. Legacy
azimuth/elevation leeway factors are not part of this model.

Overhang shading models a top overhang only, via the vertical profile angle:
`tan(profile) = tan(elevation) / cos(sun_azimuth - window_azimuth)`. Shadow
drop is measured from the outer top edge of the opening:
`shadow_drop = shade_depth_m * tan(profile) - shade_offset_m`. The top frame
absorbs the first `frame_width_m` of that drop; the remainder shades the glass
over `glass_height = height_m - 2 * frame_width_m`. The shading factor is the
unshaded fraction of the glass, so it applies consistently to the per-m² glass
beam load. Shading scales only the beam component. Diffuse irradiation passes
through unscaled (the legacy 0.7 + 0.3 factor is deliberately dropped).

The overhang model assumes a vertical window plane: the profile angle uses
the vertical-plane formula for every `tilt_deg`, so a tilted window gets the
same overhang shading as a vertical one (tilt still enters POA and visibility).
Limitations of v1: side reveals, balconies and external obstacles (neighbouring
buildings, trees, terrain) are NOT modeled. An optional real horizon mask can
be added later without changing the interface.

When the sun is not visible, the beam load is known to be 0.0 and the diffuse
load remains known. When the sun is visible but POA beam is `None` (low-sun
guard), beam, total irradiance and total heat load stay `None` (unknown).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .irradiance import PoaIrradiance
from .model import Surface
from .solar import SunPosition, incidence_deg

__all__ = ["WindowGeometry", "WindowLoad", "window_load"]


@dataclass(frozen=True, slots=True, kw_only=True)
class WindowGeometry:
    """Physical geometry of one window and its top overhang."""

    window_id: str
    azimuth_deg: float
    tilt_deg: float = 90.0
    width_m: float
    height_m: float
    frame_width_m: float = 0.125
    shade_depth_m: float = 0.0
    shade_offset_m: float = 0.0

    def __post_init__(self) -> None:
        for name in (
            "azimuth_deg",
            "tilt_deg",
            "width_m",
            "height_m",
            "frame_width_m",
            "shade_depth_m",
            "shade_offset_m",
        ):
            value = getattr(self, name)
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite, got {value!r}")
        if self.frame_width_m < 0.0:
            raise ValueError(f"frame_width_m must be non-negative, got {self.frame_width_m!r}")
        if self.width_m <= 2.0 * self.frame_width_m:
            raise ValueError("width_m must exceed 2 * frame_width_m")
        if self.height_m <= 2.0 * self.frame_width_m:
            raise ValueError("height_m must exceed 2 * frame_width_m")
        if self.shade_depth_m < 0.0:
            raise ValueError(f"shade_depth_m must be non-negative, got {self.shade_depth_m!r}")
        if self.shade_offset_m < 0.0:
            raise ValueError(f"shade_offset_m must be non-negative, got {self.shade_offset_m!r}")

    @property
    def effective_area_m2(self) -> float:
        """Glass area inside the frame."""
        glass_width = max(0.0, self.width_m - 2.0 * self.frame_width_m)
        glass_height = max(0.0, self.height_m - 2.0 * self.frame_width_m)
        return glass_width * glass_height


@dataclass(frozen=True, slots=True)
class WindowLoad:
    """Irradiance and heat load through one window in W/m² and W."""

    beam_wm2: float | None
    diffuse_wm2: float
    total_wm2: float | None
    total_w: float | None
    visible: bool
    shading_factor: float
    effective_area_m2: float


def _overhang_shading_factor(geometry: WindowGeometry, sun: SunPosition, visible: bool) -> float:
    if geometry.shade_depth_m <= 0.0 or not visible:
        return 1.0
    relative_azimuth = math.radians(sun.azimuth_deg - geometry.azimuth_deg)
    cos_relative = math.cos(relative_azimuth)
    if cos_relative <= 0.0:
        return 1.0
    tan_profile = math.tan(math.radians(sun.elevation_deg)) / cos_relative
    # shadow_drop is measured from the outer top edge of the opening.
    shadow_drop = geometry.shade_depth_m * tan_profile - geometry.shade_offset_m
    if shadow_drop <= 0.0:
        return 1.0
    glass_height = geometry.height_m - 2.0 * geometry.frame_width_m
    shaded_glass = min(glass_height, max(0.0, shadow_drop - geometry.frame_width_m))
    return 1.0 - shaded_glass / glass_height


def window_load(
    geometry: WindowGeometry,
    sun: SunPosition,
    poa: PoaIrradiance,
    g_value: float,
) -> WindowLoad:
    """Calculate the heat load through `geometry` for the given sun and POA."""
    if not math.isfinite(g_value) or not 0.0 <= g_value <= 1.0:
        raise ValueError(f"g_value must be in [0, 1], got {g_value!r}")

    surface = Surface(azimuth_deg=geometry.azimuth_deg, tilt_deg=geometry.tilt_deg)
    visible = incidence_deg(sun, surface) < 90.0 and sun.elevation_deg > 0.0
    shading_factor = _overhang_shading_factor(geometry, sun, visible)
    diffuse_wm2 = poa.diffuse_wm2
    effective_area = geometry.effective_area_m2

    if not visible:
        beam_wm2: float | None = 0.0
        total_wm2: float | None = diffuse_wm2
    elif poa.beam_wm2 is None:
        beam_wm2 = None
        total_wm2 = None
    else:
        beam_wm2 = poa.beam_wm2 * shading_factor
        total_wm2 = beam_wm2 + diffuse_wm2

    total_w = None if total_wm2 is None else total_wm2 * g_value * effective_area
    return WindowLoad(
        beam_wm2=beam_wm2,
        diffuse_wm2=diffuse_wm2,
        total_wm2=total_wm2,
        total_w=total_w,
        visible=visible,
        shading_factor=shading_factor,
        effective_area_m2=effective_area,
    )

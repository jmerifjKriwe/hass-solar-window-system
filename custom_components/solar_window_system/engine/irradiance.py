"""Plane-of-array irradiance: Erbs decomposition, Hay-Davies sky diffuse, ground reflection.

Pure standard library only. The module translates horizontal global/diffuse
irradiance into the irradiance incident on a tilted surface:

- Without `dhi`, the diffuse horizontal fraction is estimated with the Erbs
  model. The clearness index needs the extraterrestrial normal irradiance,
  which is computed with the Spencer formula from `sun.day_of_year`. If a
  synthetic `SunPosition` carries no day of year, the solar constant 1366.1
  W/m² is used without an eccentricity factor; `sun_position` always sets it.
- Sky diffuse uses Hay-Davies with the anisotropy index `dni / dni_extra`
  and projection ratio `max(cos(incidence), 0) / max(cos(zenith), 0.01745)`,
  matching pvlib 0.16.1 `irradiance.haydavies`.
- Ground reflection is isotropic: `ghi * albedo * (1 - cos(tilt)) / 2`.
- Below 3 degrees elevation (zenith > 87 degrees), DNI is not reconstructed
  from a near-horizontal denominator. `low_sun` is set, beam and total are
  `None` (unknown, not zero), and sky diffuse falls back to the isotropic guard
  `dhi * (1 + cos(tilt)) / 2`.
- Night (`elevation_deg <= 0`) is still below 3 degrees and uses the same
  low-sun guard: `low_sun` is True and beam/total stay `None`. With `ghi == 0`
  the sky and ground diffuse terms are 0 W/m², but the direct component is
  unknown rather than 0. A below-horizon position with positive GHI follows
  the same guard path rather than dividing by zero.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .model import Surface
from .solar import SunPosition, incidence_deg

__all__ = ["PoaIrradiance", "clear_sky_ghi", "clearness_index", "poa_irradiance"]

SOLAR_CONSTANT_WM2 = 1366.1
LOW_SUN_ELEVATION_DEG = 3.0
MIN_COS_ZENITH_FOR_CLEARNESS = 0.065
MIN_COS_ZENITH_FOR_PROJECTION = 0.01745


@dataclass(frozen=True, slots=True)
class PoaIrradiance:
    """Irradiance on a tilted surface in W/m².

    `beam_wm2` and `total_wm2` are `None` when the sun is too low to
    determine direct irradiance reliably; the diffuse components stay known.
    """

    beam_wm2: float | None
    sky_diffuse_wm2: float
    ground_reflected_wm2: float
    total_wm2: float | None
    low_sun: bool

    @property
    def diffuse_wm2(self) -> float:
        """Total diffuse irradiance on the plane (sky plus ground reflected)."""
        return self.sky_diffuse_wm2 + self.ground_reflected_wm2


def _require_finite(name: str, value: float) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")


def _extraterrestrial_normal_wm2(day_of_year: int | None) -> float:
    """Extraterrestrial normal irradiance with pvlib's Spencer formula."""
    if day_of_year is None:
        return SOLAR_CONSTANT_WM2
    if not 1 <= day_of_year <= 366:
        raise ValueError(f"day_of_year must be in 1..366, got {day_of_year!r}")
    day_angle = 2.0 * math.pi / 365.0 * (day_of_year - 1)
    distance_factor = (
        1.00011
        + 0.034221 * math.cos(day_angle)
        + 0.00128 * math.sin(day_angle)
        + 0.000719 * math.cos(2.0 * day_angle)
        + 0.000077 * math.sin(2.0 * day_angle)
    )
    return SOLAR_CONSTANT_WM2 * distance_factor


def _erbs_diffuse_horizontal_wm2(
    ghi: float,
    elevation_deg: float,
    dni_extra_wm2: float,
) -> float:
    """Estimate diffuse horizontal irradiance with the Erbs (1982) model.

    Matches pvlib.irradiance.erbs with its default max_zenith=87 guard: at
    zenith > 87 degrees (elevation < 3 degrees) the modeled DNI is disqualified
    and closure sets DHI = GHI.
    """
    if elevation_deg < LOW_SUN_ELEVATION_DEG:
        return ghi
    cos_zenith = math.sin(math.radians(elevation_deg))
    extraterrestrial_horizontal = dni_extra_wm2 * max(cos_zenith, MIN_COS_ZENITH_FOR_CLEARNESS)
    kt = ghi / extraterrestrial_horizontal
    kt = max(0.0, min(1.0, kt))

    if kt <= 0.22:
        diffuse_fraction = 1.0 - 0.09 * kt
    elif kt <= 0.8:
        diffuse_fraction = 0.9511 - 0.1604 * kt + 4.388 * kt**2 - 16.638 * kt**3 + 12.336 * kt**4
    else:
        diffuse_fraction = 0.165
    return diffuse_fraction * ghi


def clear_sky_ghi(elevation_deg: float, *, elevation_m: float = 0.0) -> float | None:
    """Clear-sky GHI in W/m2 from the specification formula.

    ``ghi_clear = 1353 * 0.7 ** (am_abs ** 0.678) * sin(el)`` with relative
    air mass ``am_rel = 1 / (sin(el) + 0.50572 * (6.07995 + el_deg) ** -1.6364)``
    and absolute air mass ``am_abs = am_rel * pressure / 1013.25``, where
    ``pressure = 1013.25 * exp(-elevation_m / 8434.5)`` (simple
    standard-atmosphere pressure; no refraction claims). Returns ``None``
    below 3 degrees elevation, where no clear-sky plausibility verdict is
    meaningful. Single implementation shared by the snapshot plausibility
    bound and :func:`clearness_index`.
    """
    if elevation_deg < LOW_SUN_ELEVATION_DEG:
        return None
    sin_el = math.sin(math.radians(elevation_deg))
    air_mass_relative = 1.0 / (sin_el + 0.50572 * (6.07995 + elevation_deg) ** -1.6364)
    pressure = 1013.25 * math.exp(-elevation_m / 8434.5)
    air_mass_absolute = air_mass_relative * pressure / 1013.25
    return 1353.0 * 0.7 ** (air_mass_absolute**0.678) * sin_el


def clearness_index(ghi: float, elevation_deg: float) -> float | None:
    """Compute the clearness index kt from GHI and sun elevation.

    Spec formula (elevation >= 3 degrees):
      kt = min(ghi / ghi_clear, 1.0)
      ghi_clear = 1353 * 0.7 ** (am ** 0.678) * sin(el)
      am = 1 / (sin(el) + 0.50572 * (6.07995 + el_deg) ** -1.6364)

    Decisions: below 3 degrees elevation there is no kt (None, never a silent
    default 1). GHI of exactly 0 W/m2 is a valid dark measurement and yields
    kt 0.0 when the sun is at/above 3 degrees. Negative or non-finite GHI and
    non-finite elevation raise ValueError; GHI above clear sky is capped at 1.0
    per the spec formula.
    """
    _require_finite("ghi", ghi)
    _require_finite("elevation_deg", elevation_deg)
    if ghi < 0.0:
        raise ValueError(f"ghi must be non-negative, got {ghi!r}")
    ghi_clear = clear_sky_ghi(elevation_deg)
    if ghi_clear is None:
        return None
    return min(ghi / ghi_clear, 1.0)


def poa_irradiance(
    ghi: float,
    dhi: float | None,
    sun: SunPosition,
    surface: Surface,
    albedo: float = 0.2,
) -> PoaIrradiance:
    """Calculate plane-of-array irradiance on `surface`.

    Raises `ValueError` for non-finite inputs, negative GHI/DHI, albedo
    outside [0, 1], or DHI > GHI.
    """
    _require_finite("ghi", ghi)
    if ghi < 0.0:
        raise ValueError(f"ghi must be non-negative, got {ghi!r}")
    if dhi is not None:
        _require_finite("dhi", dhi)
        if dhi < 0.0:
            raise ValueError(f"dhi must be non-negative, got {dhi!r}")
        if dhi > ghi:
            raise ValueError(f"dhi ({dhi!r}) must not exceed ghi ({ghi!r})")
    _require_finite("albedo", albedo)
    if not 0.0 <= albedo <= 1.0:
        raise ValueError(f"albedo must be in [0, 1], got {albedo!r}")
    _require_finite("sun.elevation_deg", sun.elevation_deg)
    _require_finite("sun.azimuth_deg", sun.azimuth_deg)
    _require_finite("surface.azimuth_deg", surface.azimuth_deg)
    _require_finite("surface.tilt_deg", surface.tilt_deg)

    elevation_deg = sun.elevation_deg
    tilt_rad = math.radians(surface.tilt_deg)
    ground_reflected = ghi * albedo * (1.0 - math.cos(tilt_rad)) / 2.0

    dni_extra = _extraterrestrial_normal_wm2(sun.day_of_year)

    if elevation_deg < LOW_SUN_ELEVATION_DEG:
        # Guard path: do not divide by a near-zero sine. Use the resolved DHI
        # (measured or Erbs-estimated) with an isotropic sky dome.
        dhi_resolved = (
            _erbs_diffuse_horizontal_wm2(ghi, elevation_deg, dni_extra) if dhi is None else dhi
        )
        sky_diffuse = dhi_resolved * (1.0 + math.cos(tilt_rad)) / 2.0
        return PoaIrradiance(
            beam_wm2=None,
            sky_diffuse_wm2=sky_diffuse,
            ground_reflected_wm2=ground_reflected,
            total_wm2=None,
            low_sun=True,
        )

    dhi_resolved = (
        _erbs_diffuse_horizontal_wm2(ghi, elevation_deg, dni_extra) if dhi is None else dhi
    )
    beam_horizontal = ghi - dhi_resolved
    dni = beam_horizontal / math.sin(math.radians(elevation_deg))

    incidence = incidence_deg(sun, surface)
    if incidence < 90.0:
        cos_incidence = math.cos(math.radians(incidence))
        beam_poa = dni * cos_incidence
        cos_tt = cos_incidence
    else:
        cos_incidence = 0.0
        beam_poa = 0.0
        cos_tt = 0.0

    # Hay-Davies sky diffuse, matching pvlib.irradiance.haydavies.
    anisotropy = dni / dni_extra
    cos_zenith = math.sin(math.radians(elevation_deg))
    projection_ratio = cos_tt / max(cos_zenith, MIN_COS_ZENITH_FOR_PROJECTION)
    isotropic_term = 0.5 * (1.0 + math.cos(tilt_rad))
    sky_isotropic = max(dhi_resolved * (1.0 - anisotropy) * isotropic_term, 0.0)
    sky_circumsolar = max(dhi_resolved * anisotropy * projection_ratio, 0.0)
    sky_diffuse = sky_isotropic + sky_circumsolar

    return PoaIrradiance(
        beam_wm2=beam_poa,
        sky_diffuse_wm2=sky_diffuse,
        ground_reflected_wm2=ground_reflected,
        total_wm2=beam_poa + sky_diffuse + ground_reflected,
        low_sun=False,
    )

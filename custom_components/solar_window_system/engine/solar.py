"""NOAA solar position and surface incidence geometry (standard library only)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from .model import SiteConfig, Surface

__all__ = ["SiteConfig", "SunPosition", "incidence_deg", "sun_position"]


@dataclass(frozen=True, slots=True)
class SunPosition:
    """Geometric solar position without atmospheric refraction.

    `elevation_deg` is the elevation above the horizon and `azimuth_deg` is
    clockwise from north. `day_of_year` is carried as context for the
    extraterrestrial irradiance used by the Erbs and Hay-Davies models; it is
    optional so synthetic positions remain constructible.
    """

    elevation_deg: float
    azimuth_deg: float
    day_of_year: int | None = None


def sun_position(site: SiteConfig, at: datetime) -> SunPosition:
    """Return the geometric sun position at `at` using the NOAA algorithm.

    `at` must be timezone-aware; any timezone is accepted and converted to
    UTC internally. A naive datetime raises `ValueError`.
    """
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("sun_position requires a timezone-aware datetime")
    utc = at.astimezone(UTC)

    julian_day = utc.timestamp() / 86400.0 + 2440587.5
    t = (julian_day - 2451545.0) / 36525.0

    mean_longitude = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360.0
    mean_anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)

    m_rad = math.radians(mean_anomaly)
    equation_of_center = (
        math.sin(m_rad) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2.0 * m_rad) * (0.019993 - 0.000101 * t)
        + math.sin(3.0 * m_rad) * 0.000289
    )
    true_longitude = mean_longitude + equation_of_center
    omega = 125.04 - 1934.136 * t
    apparent_longitude = true_longitude - 0.00569 - 0.00478 * math.sin(math.radians(omega))

    mean_obliquity = (
        23.0 + (26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0) / 60.0
    )
    obliquity = mean_obliquity + 0.00256 * math.cos(math.radians(omega))

    declination = math.degrees(
        math.asin(math.sin(math.radians(obliquity)) * math.sin(math.radians(apparent_longitude)))
    )

    y = math.tan(math.radians(obliquity / 2.0)) ** 2
    l0_rad = math.radians(mean_longitude)
    equation_of_time = 4.0 * math.degrees(
        y * math.sin(2.0 * l0_rad)
        - 2.0 * eccentricity * math.sin(m_rad)
        + 4.0 * eccentricity * y * math.sin(m_rad) * math.cos(2.0 * l0_rad)
        - 0.5 * y * y * math.sin(4.0 * l0_rad)
        - 1.25 * eccentricity * eccentricity * math.sin(2.0 * m_rad)
    )

    minutes_utc = utc.hour * 60.0 + utc.minute + (utc.second + utc.microsecond / 1_000_000.0) / 60.0
    true_solar_time = minutes_utc + equation_of_time + 4.0 * site.longitude_deg
    hour_angle = (true_solar_time / 4.0) % 360.0 - 180.0

    latitude = math.radians(site.latitude_deg)
    declination_rad = math.radians(declination)
    hour_angle_rad = math.radians(hour_angle)

    cos_zenith = math.sin(latitude) * math.sin(declination_rad) + math.cos(latitude) * math.cos(
        declination_rad
    ) * math.cos(hour_angle_rad)
    # Guard the acos domain against floating-point overshoot; this does not clamp any reading.
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    elevation = 90.0 - math.degrees(math.acos(cos_zenith))

    if abs(cos_zenith) < 1e-12:
        # Sun at zenith/nadir: azimuth is indeterminate; return due south.
        azimuth = 180.0
    else:
        azimuth = (
            math.degrees(
                math.atan2(
                    math.sin(hour_angle_rad),
                    math.cos(hour_angle_rad) * math.sin(latitude)
                    - math.tan(declination_rad) * math.cos(latitude),
                )
            )
            + 180.0
        ) % 360.0

    return SunPosition(
        elevation_deg=elevation,
        azimuth_deg=azimuth,
        day_of_year=utc.timetuple().tm_yday,
    )


def incidence_deg(sun: SunPosition, surface: Surface) -> float:
    """Angle between the sun direction and the surface normal in degrees.

    0 means the sun is directly in front of the surface normal, 90 means it is
    perpendicular to the normal, and values greater than 90 mean the sun is
    behind the surface.
    """
    sun_elevation = math.radians(sun.elevation_deg)
    sun_azimuth = math.radians(sun.azimuth_deg)
    tilt = math.radians(surface.tilt_deg)
    surface_azimuth = math.radians(surface.azimuth_deg)

    cos_incidence = math.sin(sun_elevation) * math.cos(tilt) + math.cos(sun_elevation) * math.sin(
        tilt
    ) * math.cos(sun_azimuth - surface_azimuth)
    # Guard the acos domain against floating-point overshoot; this does not clamp any reading.
    cos_incidence = max(-1.0, min(1.0, cos_incidence))
    return math.degrees(math.acos(cos_incidence))

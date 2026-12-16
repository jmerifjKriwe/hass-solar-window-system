"""Constants for the Solar Window System integration."""

from __future__ import annotations

DOMAIN = "solar_window_system"

DEFAULT_EVAL_INTERVAL_S = 120

# Default entity bindings per reading key. A value is either an entity_id
# (read from the entity state) or an (entity_id, attribute) tuple (read from
# the named attribute). forecast_2h shares the forecast sensor with
# forecast_1h and reads its in_2h attribute instead of the state.
DEFAULT_ENTITY_IDS: dict[str, str | tuple[str, str | None]] = {
    "ghi": "sensor.weather_station_solar_radiation",
    "temp_outdoor": "sensor.weather_station_outdoor_temperature",
    "wind_kmh": "sensor.weather_station_wind_speed",
    "gust_kmh": "sensor.weather_station_wind_gust_speed",
    "daily_high": "sensor.pirateweather_daytime_high_temperature_0d",
    "daily_high_peak_at": "sensor.pirateweather_daytime_high_temperature_time_0d",
    "forecast_1h": "sensor.temperature_forecast_next_hour",
    "forecast_2h": ("sensor.temperature_forecast_next_hour", "in_2h"),
    "weather_warning": "binary_sensor.wetter_schlechtes_wetter",
    "maintenance": "input_boolean.solar_maintenance_mode",
}

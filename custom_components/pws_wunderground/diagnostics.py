"""Diagnostics of a station."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant

from .coordinator import PwsConfigEntry

TO_REDACT = {
    CONF_API_KEY,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    "lat",
    "lon",
    "latitude",
    "longitude",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PwsConfigEntry
) -> dict[str, Any]:
    """Return the settings and what the coordinators hold."""
    data = entry.runtime_data
    observations, forecast = data.observations, data.forecast
    return async_redact_data(
        {
            "entry": {"data": dict(entry.data), "options": dict(entry.options)},
            "observations": {
                "last_update_success": observations.last_update_success,
                "active_station": observations.active_station,
                "station_offline": observations.station_offline,
                "last_report": observations.last_report,
                "silent_since": observations.silent_since,
                "rain_points": len(observations.rain),
                "rain_last_hour": observations.rain_last_hour,
                "rain_last_24h": observations.rain_last_24h,
                "pressure_change": observations.pressure_change,
                "sky": observations.sky.sky,
                "sky_ratio": observations.sky.ratio,
                "solar_calibration": {
                    "factor": observations.calibration.factor,
                    "days": len(observations.calibration.daily_max),
                },
                "data": observations.data,
            },
            "summaries": {
                "last_update_success": data.summaries.last_update_success,
                "data": data.summaries.data,
            },
            "forecast": {
                "last_update_success": forecast.last_update_success,
                "ready": forecast.ready,
                "data": None if forecast.data is None else forecast.data.raw,
            },
        },
        TO_REDACT,
    )

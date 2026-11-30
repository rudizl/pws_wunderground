"""Weather Underground personal weather stations for Home Assistant."""

from __future__ import annotations

import asyncio

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.unit_system import METRIC_SYSTEM

from .api import WundergroundClient, WundergroundNoDataError
from .const import CONF_STATION_ID, DOMAIN
from .coordinator import (
    ForecastCoordinator,
    ObservationCoordinator,
    PwsConfigEntry,
    PwsData,
    SummaryCoordinator,
    calibration_store,
)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.WEATHER]


async def async_setup_entry(hass: HomeAssistant, entry: PwsConfigEntry) -> bool:
    """Set up a station."""
    client = WundergroundClient(
        async_get_clientsession(hass),
        entry.data[CONF_API_KEY],
        metric=hass.config.units is METRIC_SYSTEM,
    )
    observations = ObservationCoordinator(hass, entry, client)
    summaries = SummaryCoordinator(hass, entry, client)
    forecast = ForecastCoordinator(hass, entry, client, observations)
    observations.forecast = forecast

    await observations.async_prepare()
    await observations.async_refresh()
    if not observations.last_update_success:
        error = observations.last_exception
        if isinstance(error, ConfigEntryAuthFailed):
            raise error
        # A station that is not reporting is a state to show, not a reason to
        # keep the entry from loading; anything else is retried by Home
        # Assistant
        if not isinstance(getattr(error, "__cause__", None), WundergroundNoDataError):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="setup_failed",
                translation_placeholders={"error": str(error)},
            ) from error

    # These two have their own entities to mark unavailable when they fail
    await asyncio.gather(summaries.async_refresh(), forecast.async_refresh())

    entry.runtime_data = PwsData(observations, summaries, forecast)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PwsConfigEntry) -> bool:
    """Unload a station."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: PwsConfigEntry) -> None:
    """Delete what the entry stored and the repair issue it may have raised."""
    await calibration_store(hass, entry.entry_id).async_remove()
    ir.async_delete_issue(
        hass, DOMAIN, f"station_offline_{entry.data[CONF_STATION_ID].lower()}"
    )

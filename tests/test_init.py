"""Setting up, unloading and removing an entry."""

from __future__ import annotations

from datetime import date

import aiohttp
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.const import DOMAIN
from tests.conftest import CURRENT_URL, TODAY_URL, mock_api, setup_entry


async def test_setup_and_unload(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The entry loads and unloads cleanly."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get("sensor.ivarna103_temperature").state == "unavailable"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"exc": TimeoutError()},
        {"exc": aiohttp.ClientConnectionError("no route")},
        {"status": 502, "text": "<html>Bad Gateway</html>"},
    ],
)
async def test_setup_is_retried_when_the_api_is_out_of_reach(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    kwargs: dict,
) -> None:
    """No network at startup: Home Assistant retries the setup."""
    mock_api(aioclient_mock, skip=(CURRENT_URL,))
    aioclient_mock.get(CURRENT_URL, **kwargs)
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize("endpoint", [TODAY_URL, CURRENT_URL])
async def test_rejected_key_at_setup_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    endpoint: str,
) -> None:
    """A key the API rejects: no retries, Home Assistant asks for a new one."""
    mock_api(aioclient_mock, skip=(endpoint,))
    aioclient_mock.get(
        endpoint, status=401, text="apikey is not authorized for this product"
    )
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_removing_the_entry_deletes_the_calibration(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    hass_storage: dict,
) -> None:
    """Nothing of a removed station stays in storage."""
    key = f"{DOMAIN}.{config_entry.entry_id}.solar_calibration"
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {"daily_max": {"2026-11-29": 0.7}},
    }
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    assert await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_pending_calibration_is_saved_on_unload_and_gone_after_removal(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    hass_storage: dict,
    freezer,
) -> None:
    """The delayed save does not bring the file back after removal."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    observations.calibration.add(date(2026, 11, 30), 0.8, 30.0)
    observations._calibration_dirty = True
    key = f"{DOMAIN}.{config_entry.entry_id}.solar_calibration"

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass_storage[key]["data"]["daily_max"] == {"2026-11-30": 0.8}

    assert await hass.config_entries.async_remove(config_entry.entry_id)
    freezer.tick(3600)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_setup_error_is_translated(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The retry reason has a translation key, not just English text."""
    mock_api(aioclient_mock, skip=(CURRENT_URL,))
    aioclient_mock.get(CURRENT_URL, status=500)
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.error_reason_translation_key == "setup_failed"

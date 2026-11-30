"""Diagnostics must not leak the key or the station's position."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.diagnostics import (
    async_get_config_entry_diagnostics,
)
from tests.conftest import API_KEY, mock_api, setup_entry


async def test_diagnostics_redacted(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """All three sources are in the dump, without secrets."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(diag, default=str)
    assert API_KEY not in text
    assert "43.2" not in text and "27.9" not in text
    assert diag["observations"]["last_update_success"] is True
    assert diag["forecast"]["data"]["daypart"]
    assert len(diag["summaries"]["data"]) == 7
    assert diag["entry"]["data"]["api_key"] == "**REDACTED**"
    assert diag["entry"]["data"]["station_id"] == "IVARNA103"

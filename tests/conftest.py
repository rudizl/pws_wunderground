"""Shared fixtures.

The JSON fixtures are one consistent set of live API responses for one
station, captured on 30 November 2026 at 19:08 local time (17:08 UTC). The
clock is set to that moment for every test.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from homeassistant.const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_LATITUDE,
    CONF_LONGITUDE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.const import CONF_STATION_ID, DOMAIN

API_KEY = "0123456789abcdef0123456789abcdef"
STATION_ID = "IVARNA103"
HOST = "https://api.weather.com"
CURRENT_URL = f"{HOST}/v2/pws/observations/current"
TODAY_URL = f"{HOST}/v2/pws/observations/all/1day"
HISTORY_URL = f"{HOST}/v2/pws/history/all"
HISTORY_DAILY_URL = f"{HOST}/v2/pws/history/daily"
SUMMARY_URL = f"{HOST}/v2/pws/dailysummary/7day"
FORECAST_URL = f"{HOST}/v3/wx/forecast/daily/5day"
NEAR_URL = f"{HOST}/v3/location/near"
FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_TIME = "2026-11-30 17:09:00+00:00"


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration from custom_components."""


@pytest.fixture(autouse=True)
def fixture_time(freezer):
    """Set the clock to the moment the fixtures were captured."""
    freezer.move_to(FIXTURE_TIME)
    return freezer


def load_fixture(name: str) -> dict[str, Any]:
    """Load a JSON fixture."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def mock_api(
    aioclient_mock: AiohttpClientMocker,
    *,
    current: dict[str, Any] | None = None,
    today: dict[str, Any] | None = None,
    history: dict[str, Any] | None = None,
    month: dict[str, Any] | None = None,
    summary: dict[str, Any] | None = None,
    forecast: dict[str, Any] | None = None,
    near: dict[str, Any] | None = None,
    skip: tuple[str, ...] = (),
) -> None:
    """Answer every endpoint not in `skip` with a fixture or the given body."""
    aioclient_mock.clear_requests()
    responses = {
        CURRENT_URL: current or load_fixture("current.json"),
        TODAY_URL: today or load_fixture("live/rapid_1day.json"),
        HISTORY_URL: history or load_fixture("live/history_all.json"),
        HISTORY_DAILY_URL: month or load_fixture("live/history_daily_month.json"),
        SUMMARY_URL: summary or load_fixture("summary.json"),
        FORECAST_URL: forecast or load_fixture("forecast.json"),
        NEAR_URL: near or load_fixture("live/location_near.json"),
    }
    for url, body in responses.items():
        if url not in skip:
            aioclient_mock.get(url, json=body)


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return an entry for the station of the fixtures."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=STATION_ID,
        unique_id=STATION_ID,
        data={
            CONF_API_KEY: API_KEY,
            CONF_STATION_ID: STATION_ID,
            CONF_LATITUDE: 43.2,
            CONF_LONGITUDE: 27.9,
        },
        options={CONF_LANGUAGE: "en-US"},
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add the entry and set it up."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def enable_all_entities(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Enable the entities that are off by default, then reload."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.disabled_by is not None:
            registry.async_update_entity(entity.entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

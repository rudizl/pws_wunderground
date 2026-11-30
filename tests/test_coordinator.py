"""Coordinator behaviour: failures, auth errors, secrets in logs."""

from __future__ import annotations

from datetime import timedelta
import logging
import re

import aiohttp
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from multidict import CIMultiDict, CIMultiDictProxy
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)
from yarl import URL

from tests.conftest import (
    API_KEY,
    CURRENT_URL,
    FORECAST_URL,
    SUMMARY_URL,
    enable_all_entities,
    load_fixture,
    mock_api,
    setup_entry,
)

INVALID_KEY_BODY = {
    "metadata": {"transaction_id": "1"},
    "success": False,
    "errors": [{"error": {"code": "CDN-0001", "message": "Invalid apiKey."}}],
}

# Every entity the integration creates, so a new platform or sensor type
# cannot slip past the availability check.
OBS_AND_WEATHER = [
    "sensor.ivarna103_temperature",
    "sensor.ivarna103_relative_humidity",
    "sensor.ivarna103_wind_direction_cardinal",
    "sensor.ivarna103_pressure",
    "weather.ivarna103",
]


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    data = entry.runtime_data
    for coordinator in (data.observations, data.forecast, data.summaries):
        await coordinator.async_refresh()
    await hass.async_block_till_done()


def _all_entity_ids(hass: HomeAssistant) -> list[str]:
    return [
        s.entity_id
        for s in hass.states.async_all()
        if s.entity_id.startswith(("sensor.ivarna103", "weather.ivarna103"))
    ]


def _source(entity_id: str) -> str:
    """Which coordinator an entity follows, by its entity_id."""
    if re.search(r"_(\d[dn]?|current|sunrise|sunset|moon_phase)$", entity_id):
        return FORECAST_URL
    if re.search(r"_(high|low)_today$|_yesterday$", entity_id):
        return SUMMARY_URL
    return CURRENT_URL


@pytest.mark.parametrize(
    ("endpoint", "kwargs"),
    [
        (CURRENT_URL, {"status": 500}),
        (CURRENT_URL, {"status": 204}),
        (CURRENT_URL, {"exc": TimeoutError()}),
        (FORECAST_URL, {"status": 503, "text": "<html>Service Unavailable</html>"}),
        (FORECAST_URL, {"exc": TimeoutError()}),
        (SUMMARY_URL, {"status": 500}),
        (SUMMARY_URL, {"exc": TimeoutError()}),
    ],
)
async def test_failed_source_marks_only_its_entities_unavailable(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
    endpoint: str,
    kwargs: dict,
) -> None:
    """A failed refresh must not leave old values looking current.

    Each API is a separate source: one going quiet must not hide the others.
    The forecast is the exception in timing only: it is kept for an hour
    after its last good refresh.
    """
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)
    entity_ids = _all_entity_ids(hass)
    for source in (CURRENT_URL, FORECAST_URL, SUMMARY_URL):
        assert any(_source(e) == source for e in entity_ids), source
    assert hass.states.get("sensor.ivarna103_temperature").state == "-2.8"

    mock_api(aioclient_mock, skip=(endpoint,))
    aioclient_mock.get(endpoint, **kwargs)
    await _refresh(hass, config_entry)

    if endpoint == FORECAST_URL:
        # One failed refresh: the last forecast is still shown
        assert not [
            e for e in entity_ids if hass.states.get(e).state == STATE_UNAVAILABLE
        ]
        assert hass.states.get("sensor.ivarna103_forecast_temperature_0n").state == "-3"
        # Still failing an hour after the last good refresh
        for _ in range(13):
            freezer.tick(timedelta(minutes=5))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()

    wrong = [
        e
        for e in entity_ids
        if (hass.states.get(e).state == STATE_UNAVAILABLE) != (_source(e) == endpoint)
    ]
    assert wrong == []


async def test_forecast_polled_less_often(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Observations every 5 minutes, the forecast every 30."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    start = aioclient_mock.mock_calls[:]

    for _ in range(6):
        freezer.tick(timedelta(minutes=5, seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    calls = [str(c[1]) for c in aioclient_mock.mock_calls[len(start) :]]
    assert sum("observations/current" in c for c in calls) == 6
    assert sum("forecast/daily" in c for c in calls) == 1


async def test_forecast_retries_sooner_after_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """After a failed forecast refresh the next try comes in 5 minutes."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    forecast = config_entry.runtime_data.forecast
    assert forecast.update_interval == timedelta(minutes=30)

    mock_api(aioclient_mock, skip=(FORECAST_URL,))
    aioclient_mock.get(FORECAST_URL, status=500)
    await forecast.async_refresh()
    assert forecast.update_interval == timedelta(minutes=5)

    mock_api(aioclient_mock)
    await forecast.async_refresh()
    assert forecast.update_interval == timedelta(minutes=30)


@pytest.mark.parametrize(
    ("status", "kwargs"),
    [
        (500, {"json": {"errors": [{"error": {"code": "X", "message": "boom"}}]}}),
        (200, {"json": {"errors": [{"error": {"code": "X", "message": "boom"}}]}}),
        (502, {"text": "<html>Bad Gateway</html>"}),
        (401, {"json": INVALID_KEY_BODY}),
        # Real aiohttp puts the request URL (and with it apiKey=...) into the
        # text of ClientResponseError and its subclasses.
        (0, {"exc": "client_response_error"}),
    ],
)
async def test_api_key_never_logged(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    status: int,
    kwargs: dict,
) -> None:
    """Error messages must not carry the API key (it is part of the URL)."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    caplog.set_level(logging.DEBUG)
    aioclient_mock.clear_requests()
    if kwargs.get("exc") == "client_response_error":
        url = URL(CURRENT_URL).with_query(stationId="IVARNA103", apiKey=API_KEY)
        info = aiohttp.RequestInfo(url, "GET", CIMultiDictProxy(CIMultiDict()), url)
        kwargs = {"exc": aiohttp.ContentTypeError(info, (), status=502)}
        status = 200
    mock_api(aioclient_mock, skip=(CURRENT_URL,))
    aioclient_mock.get(CURRENT_URL, status=status, **kwargs)
    await _refresh(hass, config_entry)

    assert config_entry.runtime_data.observations.last_update_success is False
    assert API_KEY not in caplog.text


@pytest.mark.parametrize(
    "kwargs",
    [
        # A malformed key
        {"json": INVALID_KEY_BODY},
        # A well-formed key the API does not know (live answer, text/plain)
        {"text": "apikey is not authorized for this product"},
    ],
)
async def test_invalid_key_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    kwargs: dict,
) -> None:
    """The API says the key is not valid: Home Assistant asks for a new one."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    aioclient_mock.clear_requests()
    for url in (CURRENT_URL, FORECAST_URL, SUMMARY_URL):
        aioclient_mock.get(url, status=401, **kwargs)
    await _refresh(hass, config_entry)

    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"text": ""},
        {"text": "<html>Unauthorized</html>"},
        {
            "json": {
                "success": False,
                "errors": [
                    {"error": {"code": "CDN-0004", "message": "Missing apiKey."}}
                ],
            }
        },
        {"json": {"metadata": {"status_code": "UNAUTHORIZED"}}},
    ],
)
async def test_other_401_is_retried(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
    kwargs: dict,
) -> None:
    """A 401 that does not name the key is a failed update, not a reauth.

    Reauth stops the polling until the user enters a key, so a 401 from a
    gateway or a limit would take the station offline for good.
    """
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    aioclient_mock.clear_requests()
    for url in (CURRENT_URL, FORECAST_URL, SUMMARY_URL):
        aioclient_mock.get(url, status=401, **kwargs)
    await _refresh(hass, config_entry)

    assert hass.config_entries.flow.async_progress() == []
    assert hass.states.get("sensor.ivarna103_temperature").state == STATE_UNAVAILABLE

    # The next refresh brings the station back without any user action
    mock_api(aioclient_mock)
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ivarna103_temperature").state == "-2.8"


@pytest.mark.parametrize(
    ("field", "entity_id"),
    [
        ("humidity", "sensor.ivarna103_relative_humidity"),
        ("uv", "sensor.ivarna103_uv_index"),
        ("solarRadiation", "sensor.ivarna103_solar_radiation"),
        ("winddir", "sensor.ivarna103_wind_direction_degrees"),
        ("winddir", "sensor.ivarna103_wind_direction_cardinal"),
    ],
)
async def test_missing_reading_is_unknown(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    field: str,
    entity_id: str,
) -> None:
    """A station without a sensor reports null; that is not a reading of 0."""
    current = load_fixture("current.json")
    current["observations"][0][field] = None
    mock_api(aioclient_mock, current=current)
    await setup_entry(hass, config_entry)

    assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def test_weather_entity_missing_humidity(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The weather entity leaves out what the station does not measure."""
    current = load_fixture("current.json")
    current["observations"][0]["humidity"] = None
    current["observations"][0]["winddir"] = None
    mock_api(aioclient_mock, current=current)
    await setup_entry(hass, config_entry)

    attrs = hass.states.get("weather.ivarna103").attributes
    assert attrs.get("humidity") is None
    assert attrs.get("wind_bearing") is None

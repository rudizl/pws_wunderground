"""The API client on its own."""

from __future__ import annotations

from datetime import date

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.api import (
    WundergroundAuthError,
    WundergroundClient,
    WundergroundError,
    WundergroundNoDataError,
    flatten,
)
from tests.conftest import (
    API_KEY,
    CURRENT_URL,
    HISTORY_URL,
    NEAR_URL,
    STATION_ID,
    SUMMARY_URL,
    load_fixture,
    mock_api,
)


@pytest.fixture
async def client(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> WundergroundClient:
    """Return a metric client on the mocked session."""
    return WundergroundClient(async_get_clientsession(hass), API_KEY)


def test_flatten_merges_the_unit_block() -> None:
    """The values of the unit block land on the record; the block goes."""
    record = load_fixture("current.json")["observations"][0]
    flat = flatten(record)
    assert flat["temp"] == record["metric"]["temp"]
    assert flat["humidity"] == record["humidity"]
    assert "metric" not in flat
    imperial = load_fixture("live/current_imperial.json")["observations"][0]
    assert flatten(imperial)["temp"] == imperial["imperial"]["temp"]


async def test_station_requests(
    client: WundergroundClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Station products are asked in the client's units, with decimals."""
    mock_api(aioclient_mock)
    record = await client.async_current(STATION_ID)
    assert record["stationID"] == STATION_ID

    query = aioclient_mock.mock_calls[-1][1].query
    assert query["stationId"] == STATION_ID
    assert query["units"] == "m"
    assert query["numericPrecision"] == "decimal"
    assert query["format"] == "json"

    await client.async_history(STATION_ID, date(2026, 11, 29))
    assert aioclient_mock.mock_calls[-1][1].query["date"] == "20261129"
    assert len(await client.async_daily_summaries(STATION_ID)) == 7


async def test_nearby_stations(
    client: WundergroundClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """The parallel lists become one entry per station."""
    mock_api(aioclient_mock)
    raw = load_fixture("live/location_near.json")["location"]
    stations = await client.async_nearby_stations(43.2, 27.9)

    assert [s.station_id for s in stations] == raw["stationId"]
    assert stations[0].distance_km == raw["distanceKm"][0]
    assert stations[0].qc_passed == (raw["qcStatus"][0] == 1)
    assert stations[0].updated == raw["updateTimeUtc"][0]
    query = aioclient_mock.mock_calls[-1][1].query
    assert query["geocode"] == "43.2,27.9"
    assert query["product"] == "pws"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 204}, WundergroundNoDataError),
        ({"json": {"observations": []}}, WundergroundNoDataError),
        (
            {"status": 401, "text": "apikey is not authorized for this product"},
            WundergroundAuthError,
        ),
        (
            {"status": 401, "json": {"errors": [{"error": {"code": "CDN-0001"}}]}},
            WundergroundAuthError,
        ),
        (
            {"status": 401, "json": {"errors": [{"code": "CDN-0001"}]}},
            WundergroundAuthError,
        ),
        ({"status": 401, "text": ""}, WundergroundError),
        ({"status": 500}, WundergroundError),
        ({"text": "<html>"}, WundergroundError),
        ({"json": {"unexpected": True}}, WundergroundError),
        ({"json": {"errors": ["boom"]}}, WundergroundError),
        ({"exc": TimeoutError()}, WundergroundError),
    ],
)
async def test_errors(
    client: WundergroundClient,
    aioclient_mock: AiohttpClientMocker,
    kwargs: dict,
    error: type[Exception],
) -> None:
    """Every kind of bad answer becomes the right exception, without the key."""
    aioclient_mock.get(CURRENT_URL, **kwargs)
    with pytest.raises(WundergroundError) as raised:
        await client.async_current(STATION_ID)
    assert type(raised.value) is error
    assert API_KEY not in str(raised.value)


async def test_malformed_lists(
    client: WundergroundClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Answers of the wrong shape are errors, not crashes."""
    aioclient_mock.get(NEAR_URL, json={"location": []})
    with pytest.raises(WundergroundError):
        await client.async_nearby_stations(1.0, 2.0)
    aioclient_mock.get(SUMMARY_URL, json={"summaries": None})
    with pytest.raises(WundergroundError):
        await client.async_daily_summaries(STATION_ID)
    aioclient_mock.get(HISTORY_URL, json={"observations": [None, {"epoch": 1}]})
    assert await client.async_history(STATION_ID, date(2026, 1, 1)) == [{"epoch": 1}]

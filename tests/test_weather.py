"""Weather entity: current values and both forecast types."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.comfort import feels_like
from tests.conftest import load_fixture, mock_api, setup_entry

WEATHER = "weather.ivarna103"


async def _forecast(hass: HomeAssistant, kind: str) -> list[dict]:
    response = await hass.services.async_call(
        "weather",
        "get_forecasts",
        {"entity_id": WEATHER, "type": kind},
        blocking=True,
        return_response=True,
    )
    return response[WEATHER]["forecast"]


async def test_current_values(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Dew point, feels-like, gusts, UV and cloud cover are filled in."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    attrs = hass.states.get(WEATHER).attributes
    assert attrs["dew_point"] == -6.4
    assert attrs["apparent_temperature"] == -5.3  # wind chill, it is cold
    assert attrs["wind_gust_speed"] == 21.2
    assert attrs["uv_index"] == 0.0
    assert attrs["cloud_coverage"] == 83  # tonight's forecast cloud cover


@pytest.mark.parametrize(
    ("temp", "chill", "heat", "expected"),
    [
        (-2.9, -7.9, -2.9, -7.9),
        (18.0, 18.0, 18.0, 18.0),
        (30.0, 30.0, 33.5, 33.5),
    ],
)
async def test_apparent_temperature(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    temp: float,
    chill: float,
    heat: float,
    expected: float,
) -> None:
    """Wind chill when cold, heat index when warm, plain temp in between."""
    current = load_fixture("current.json")
    metric = current["observations"][0]["metric"]
    metric.update(temp=temp, windChill=chill, heatIndex=heat)
    mock_api(aioclient_mock, current=current)
    await setup_entry(hass, config_entry)

    assert hass.states.get(WEATHER).attributes["apparent_temperature"] == expected


async def test_daily_forecast(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Six days; today falls back to tonight after 3 pm; 24-hour rain."""
    forecast = load_fixture("forecast.json")
    forecast["qpf"][2] = 1.2  # falls at night: the day part stays 0.0
    mock_api(aioclient_mock, forecast=forecast)
    await setup_entry(hass, config_entry)

    days = await _forecast(hass, "daily")
    assert len(days) == 6  # the API returns today and five more
    assert days[5]["temperature"] == 4
    today, tomorrow, third = days[0], days[1], days[2]
    assert today["condition"] == "cloudy"
    # temperatureMax[0] is null after 3 pm; the calendar-day maximum is not
    assert today["temperature"] == -1
    assert today["templow"] == -3
    assert today["humidity"] == 79  # tonight, the day part is gone
    assert tomorrow["humidity"] == 77
    assert tomorrow["wind_bearing"] == 348  # degrees, not "N"
    assert tomorrow["uv_index"] == 1
    assert tomorrow["cloud_coverage"] == 86
    assert third["precipitation"] == 1.2  # daily qpf, not the day part's 0.0


async def test_twice_daily_forecast(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Eleven periods after 3 pm (tonight first), alternating night and day."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    periods = await _forecast(hass, "twice_daily")
    assert len(periods) == 11
    assert [p["is_daytime"] for p in periods[:3]] == [False, True, False]
    assert [p["temperature"] for p in periods[:3]] == [-3, 0, -4]
    tonight, tomorrow = periods[0], periods[1]
    # Night parts start 12 hours after the day's validTimeUtc (7 am local)
    today_7am = load_fixture("forecast.json")["validTimeUtc"][0]
    assert dt_util.parse_datetime(tonight["datetime"]).timestamp() == today_7am + 43200
    assert dt_util.parse_datetime(tomorrow["datetime"]).timestamp() == today_7am + 86400
    assert tonight["precipitation_probability"] == 14


async def test_forecast_kept_for_an_hour_while_the_api_fails(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """One failed refresh does not blank the forecast; an hour of them does."""
    from datetime import timedelta

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from tests.conftest import FORECAST_URL

    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    mock_api(aioclient_mock, skip=(FORECAST_URL,))
    aioclient_mock.get(FORECAST_URL, status=500)
    await config_entry.runtime_data.forecast.async_refresh()
    await hass.async_block_till_done()

    assert len(await _forecast(hass, "daily")) == 6
    assert len(await _forecast(hass, "twice_daily")) == 11
    assert hass.states.get(WEATHER).attributes["cloud_coverage"] == 83
    assert hass.states.get(WEATHER).state == "cloudy"  # night: from the forecast

    # 55 minutes after the last good refresh it is still there
    for _ in range(11):
        freezer.tick(timedelta(minutes=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert len(await _forecast(hass, "daily")) == 6

    # After an hour a stale forecast is no longer served as current
    for _ in range(2):
        freezer.tick(timedelta(minutes=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(WEATHER).state != "unavailable"
    assert await _forecast(hass, "daily") == []
    assert hass.states.get(WEATHER).attributes.get("cloud_coverage") is None

    # And it comes back with the API
    mock_api(aioclient_mock)
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(await _forecast(hass, "daily")) == 6


async def test_forecast_feels_like(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Each period feels like its own temperature in its own wind.

    The API's wind chill of a day part is that of its coldest hour; a 5 °C
    day in light wind must not feel like -9 °C.
    """
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    daypart = load_fixture("forecast.json")["daypart"][0]

    response = await hass.services.async_call(
        "weather",
        "get_forecasts",
        {"entity_id": "weather.ivarna103", "type": "twice_daily"},
        blocking=True,
        return_response=True,
    )
    periods = response["weather.ivarna103"]["forecast"]
    by_period = dict(zip(range(1, 12), periods, strict=True))
    for period, entry in by_period.items():
        expected = round(
            feels_like(
                daypart["temperature"][period],
                daypart["windSpeed"][period],
                daypart["relativeHumidity"][period],
            )
        )
        assert entry["apparent_temperature"] == expected, period

    # Thursday's day part: 5 °C in an 18 km/h wind
    assert daypart["temperature"][6] == 5
    assert daypart["temperatureWindChill"][6] == -9
    assert by_period[6]["apparent_temperature"] == 1
    # Tonight: -3 °C in a 28 km/h wind, close to the API's own figure
    assert by_period[1]["apparent_temperature"] == -10

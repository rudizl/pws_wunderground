"""Sensors added in 2.5.0."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from tests.conftest import enable_all_entities, load_fixture, mock_api, setup_entry


def _state(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).state


async def test_daily_summary_today_and_yesterday(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Records are matched by the station's local date, not by list order."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_temperature_high_today") == "-1.7"
    assert _state(hass, "sensor.ivarna103_temperature_low_today") == "-3.2"
    assert _state(hass, "sensor.ivarna103_wind_gust_high_today") == "55.8"
    assert _state(hass, "sensor.ivarna103_humidity_high_today") == "81.0"
    assert _state(hass, "sensor.ivarna103_pressure_low_today") == "1034.81"
    assert _state(hass, "sensor.ivarna103_precipitation_yesterday") == "0.0"

    # Seen from the day before, "yesterday" is the rainy 28th
    current = load_fixture("current.json")
    current["observations"][0]["obsTimeLocal"] = "2026-11-29 19:08:15"
    current["observations"][0]["epoch"] -= 86400
    freezer.move_to("2026-11-29 17:09:00+00:00")
    mock_api(aioclient_mock, current=current)
    await config_entry.runtime_data.observations.async_refresh()
    await config_entry.runtime_data.summaries.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_temperature_high_today") == "-0.7"
    assert _state(hass, "sensor.ivarna103_precipitation_yesterday") == "31.9"


async def test_daily_summary_nested_humidity(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Humidity given as humidity.max/min is read too."""
    summary = load_fixture("summary.json")
    for record in summary["summaries"]:
        record["humidity"] = {
            "max": record.pop("humidityHigh"),
            "min": record.pop("humidityLow"),
            "avg": record.pop("humidityAvg"),
        }
    mock_api(aioclient_mock, summary=summary)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_humidity_low_today") == "75.0"


async def test_daily_summary_missing_day(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """No record for yesterday means unknown, not another day's value."""
    summary = load_fixture("summary.json")
    summary["summaries"] = [
        r for r in summary["summaries"] if r["obsTimeLocal"].startswith("2026-11-30")
    ]
    mock_api(aioclient_mock, summary=summary)
    await setup_entry(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_precipitation_yesterday") == "unknown"


async def _feed(hass, aioclient_mock, entry, epoch, total):
    current = load_fixture("current.json")
    current["observations"][0]["epoch"] = epoch
    # Europe/Sofia in winter is UTC+2
    current["observations"][0]["obsTimeLocal"] = datetime.fromtimestamp(
        epoch + 7200, UTC
    ).strftime("%Y-%m-%d %H:%M:%S")
    current["observations"][0]["metric"]["precipTotal"] = total
    mock_api(aioclient_mock, current=current)
    await entry.runtime_data.observations.async_refresh()
    await hass.async_block_till_done()


async def test_rain_last_hour(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Growth of the daily total over the last hour, across midnight."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    entity = "sensor.ivarna103_precipitation_last_hour"
    # Local midnight (22:00 UTC) falls between start + 3000 and start + 3300
    start = 1_796_076_000 - 3150

    # Less than an hour of data: unknown
    await _feed(hass, aioclient_mock, config_entry, start, 1.0)
    await _feed(hass, aioclient_mock, config_entry, start + 1800, 1.5)
    assert _state(hass, entity) == "unknown"

    # 70 minutes of data, the daily total resets at midnight on the way
    await _feed(hass, aioclient_mock, config_entry, start + 3000, 2.0)
    await _feed(hass, aioclient_mock, config_entry, start + 3300, 0.2)
    await _feed(hass, aioclient_mock, config_entry, start + 4200, 0.6)
    # window starts at start+600 at the latest point before it: start (1.0)
    # 1.0 -> 1.5 -> 2.0 = 1.0, reset to 0.2 = +0.2, 0.2 -> 0.6 = +0.4
    assert float(_state(hass, entity)) == 1.6

    # The same observation twice is counted once
    await _feed(hass, aioclient_mock, config_entry, start + 4200, 0.6)
    assert float(_state(hass, entity)) == 1.6


async def test_rain_last_hour_ignores_a_correction(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A total that drops during the day is not a midnight restart.

    5.1 -> 5.0 mm in the afternoon used to count as 5.0 mm of new rain.
    """
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    start = 1_796_058_600  # 19:10 local, after the fixture observation
    for step, total in enumerate([5.1] * 6 + [5.0] * 7):
        await _feed(hass, aioclient_mock, config_entry, start + step * 300, total)
    assert float(_state(hass, "sensor.ivarna103_precipitation_last_hour")) == 0.0


async def test_quality_control_and_observation_time(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Diagnostic sensors from the observation record."""
    current = load_fixture("current.json")
    current["observations"][0]["qcStatus"] = 0
    mock_api(aioclient_mock, current=current)
    await setup_entry(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_quality_control") == "suspect"
    assert _state(hass, "sensor.ivarna103_observation_time") == (
        "2026-11-30T17:08:15+00:00"
    )


async def test_current_period_follows_the_clock(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Before 3 pm the day part, after it the night part."""
    forecast = load_fixture("forecast.json")
    daypart = forecast["daypart"][0]
    daypart["iconCode"][0] = 30
    daypart["temperature"][0] = 4
    daypart["precipChance"][0] = 40
    daypart["daypartName"][0] = "Днес"
    mock_api(aioclient_mock, forecast=forecast)
    await setup_entry(hass, config_entry)

    temp = "sensor.ivarna103_forecast_temperature_current"
    assert _state(hass, temp) == "4"
    assert hass.states.get(temp).attributes["period"] == "Днес"
    assert _state(hass, "sensor.ivarna103_precipitation_probability_current") == "40"

    # The 3 pm refresh drops the day part
    mock_api(aioclient_mock)
    await config_entry.runtime_data.forecast.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, temp) == "-3"
    assert hass.states.get(temp).attributes["period"] == "Тази вечер"


async def test_daily_summary_after_midnight(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Just after midnight the new day may have no summary yet.

    Today's values are then unknown, and yesterday is the day that just ended,
    not the newest record shifted by one. Midnight is the station's: the
    summaries name its time zone, and Home Assistant here runs in another.
    """
    assert hass.config.time_zone != "Europe/Sofia"
    freezer.move_to("2026-11-30 22:05:00+00:00")  # 00:05 on 1 December in Varna
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_temperature_high_today") == "unknown"
    assert _state(hass, "sensor.ivarna103_precipitation_yesterday") == "0.0"


async def test_daily_summary_of_a_silent_station(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Two days without observations: "today" is not the last day it reported.

    The date came from the last observation alone, so the high of the 30th
    stayed as today's high for as long as the station was quiet.
    """
    from tests.conftest import CURRENT_URL

    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    assert _state(hass, "sensor.ivarna103_temperature_high_today") == "-1.7"

    freezer.move_to("2026-12-02 10:00:00+00:00")
    mock_api(aioclient_mock, skip=(CURRENT_URL,))
    aioclient_mock.get(CURRENT_URL, status=204)
    await config_entry.runtime_data.observations.async_refresh()
    await config_entry.runtime_data.summaries.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_temperature_high_today") == "unknown"
    assert _state(hass, "sensor.ivarna103_precipitation_yesterday") == "unknown"


async def test_setup_survives_failing_side_sources(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Forecast and summary outages at startup do not block the station."""
    from tests.conftest import FORECAST_URL, SUMMARY_URL

    mock_api(aioclient_mock, skip=(FORECAST_URL, SUMMARY_URL))
    aioclient_mock.get(FORECAST_URL, status=500)
    aioclient_mock.get(SUMMARY_URL, status=500)
    await setup_entry(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_temperature") == "-2.8"
    assert _state(hass, "weather.ivarna103") != "unavailable"
    assert _state(hass, "sensor.ivarna103_temperature_high_today") == "unavailable"

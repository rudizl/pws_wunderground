"""Sensors: names, classes, forecast sensors."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_LANGUAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.const import FORECAST_SENSOR_DAYS
from custom_components.pws_wunderground.sensor import (
    FORECAST_PERIOD_SENSORS,
    ForecastPeriodSensor,
    compass_point,
)
from tests.conftest import enable_all_entities, load_fixture, mock_api, setup_entry

# The entity IDs Къщичка had from the integration this one replaces, read
# from its entity registry. Dashboards, automations and long-term statistics
# hang on them. Its newer releases numbered the 12-hour sensors by period
# (_0d, _1n, _2d ...), installs as old as this one by day (_0d, _0n, _1d ...);
# this integration does the latter, and the README says so.
LEGACY_SENSORS = [
    "neighborhood",
    "local_observation_time",
    "relative_humidity",
    "station_id",
    "solar_radiation",
    "uv_index",
    "wind_direction_degrees",
    "elevation",
    "dewpoint",
    "temperature",
    "heat_index",
    "wind_chill",
    "precipitation_rate",
    "precipitation_today",
    "pressure",
    "wind_gust",
    "wind_speed",
    "observation_time",
    "quality_control",
    "precipitation_last_hour",
    "temperature_high_today",
    "temperature_low_today",
    "wind_gust_high_today",
    "precipitation_yesterday",
    "forecast_summary_current",
    "forecast_temperature_current",
    "precipitation_probability_current",
    "precipitation_amount_current",
]
LEGACY_PER_DAY = ("weather_summary", "snow_amount")
LEGACY_PER_DAYPART = (
    "forecast_temperature",
    "forecast_summary",
    "average_wind",
    "precipitation_amount",
    "precipitation_probability",
)


async def test_entity_ids_are_the_legacy_ones(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Every entity ID of the old integration exists, whatever the language."""
    hass.config.language = "bg"
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    expected = {f"sensor.ivarna103_{name}" for name in LEGACY_SENSORS}
    expected |= {
        f"sensor.ivarna103_{name}_{day}" for name in LEGACY_PER_DAY for day in range(5)
    }
    expected |= {
        f"sensor.ivarna103_{name}_{day}{part}"
        for name in LEGACY_PER_DAYPART
        for day in range(5)
        for part in "dn"
    }
    expected.add("weather.ivarna103")
    assert len(expected) == 89

    registry = er.async_get(hass)
    registered = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, config_entry.entry_id)
    }
    assert expected - registered == set()


async def test_unique_ids_are_unique_and_stable(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Unique IDs are lower-case, start with the station and do not repeat."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, config_entry.entry_id)
    unique_ids = [entity.unique_id for entity in entities]
    assert len(set(unique_ids)) == len(unique_ids)
    assert all(
        uid.startswith("ivarna103_") and uid == uid.lower() for uid in unique_ids
    )
    by_entity = {entity.entity_id: entity.unique_id for entity in entities}
    assert by_entity["sensor.ivarna103_temperature"] == "ivarna103_temperature"
    assert by_entity["sensor.ivarna103_forecast_summary_0n"] == (
        "ivarna103_forecast_summary_0n"
    )
    assert by_entity["weather.ivarna103"] == "ivarna103_weather"


async def test_sensor_names_follow_language(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Sensor names follow the language of Home Assistant."""
    hass.config.language = "bg"
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    name = hass.states.get("sensor.ivarna103_temperature").attributes["friendly_name"]
    assert name == "IVARNA103 Температура"


async def test_forecast_sensor_names_carry_the_period(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The name ends with the API's name of the day or period."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)
    forecast = load_fixture("forecast.json")

    def name(entity_id: str) -> str:
        return hass.states.get(entity_id).attributes["friendly_name"]

    tonight = forecast["daypart"][0]["daypartName"][1]
    assert name("sensor.ivarna103_forecast_summary_0n") == (
        f"IVARNA103 Forecast summary {tonight}"
    )
    # Today's day part is over (index 0 is null): the weekday stands in
    assert forecast["daypart"][0]["daypartName"][0] is None
    today = forecast["dayOfWeek"][0]
    assert name("sensor.ivarna103_forecast_summary_0d") == (
        f"IVARNA103 Forecast summary {today}"
    )
    assert name("sensor.ivarna103_snow_amount_2") == (
        f"IVARNA103 Snow amount {forecast['dayOfWeek'][2]}"
    )


async def test_forecast_sensors_are_off_by_default(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Per-day and per-period sensors are created disabled; the rest are on."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    registry = er.async_get(hass)

    assert registry.async_get("sensor.ivarna103_forecast_summary_0n").disabled_by
    assert registry.async_get("sensor.ivarna103_weather_summary_0").disabled_by
    assert hass.states.get("sensor.ivarna103_forecast_summary_0n") is None
    assert hass.states.get("sensor.ivarna103_forecast_summary_current") is not None
    assert hass.states.get("sensor.ivarna103_temperature") is not None


async def test_names_survive_missing_data(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A forecast sensor without a forecast still has a name and no value."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    coordinator = config_entry.runtime_data.forecast
    coordinator.data = None
    for description in FORECAST_PERIOD_SENSORS:
        for index in range(FORECAST_SENSOR_DAYS):
            entity = ForecastPeriodSensor(coordinator, description, index)
            assert entity._period_name
            assert entity.native_value is None


async def test_sensor_classes(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Device classes, state classes, units and categories."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    registry = er.async_get(hass)

    def attrs(name: str) -> dict:
        return hass.states.get(f"sensor.ivarna103_{name}").attributes

    wind = attrs("wind_direction_degrees")
    assert wind["device_class"] == "wind_direction"
    assert wind["state_class"] == "measurement_angle"
    assert attrs("pressure")["device_class"] == "atmospheric_pressure"
    assert attrs("temperature")["unit_of_measurement"] == "°C"
    assert attrs("precipitation_today")["state_class"] == "total_increasing"
    assert attrs("precipitation_today")["unit_of_measurement"] == "mm"
    assert attrs("wind_speed")["unit_of_measurement"] == "km/h"
    assert attrs("observation_time")["device_class"] == "timestamp"
    assert hass.states.get("sensor.ivarna103_quality_control").state == "passed"
    for name in ("station_id", "neighborhood", "elevation", "active_station"):
        entity = registry.async_get(f"sensor.ivarna103_{name}")
        assert entity.entity_category == "diagnostic"


async def test_imperial_units(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """An imperial Home Assistant asks the API for imperial values."""
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

    hass.config.units = US_CUSTOMARY_SYSTEM
    mock_api(aioclient_mock, current=load_fixture("live/current_imperial.json"))
    await setup_entry(hass, config_entry)

    current = next(c for c in aioclient_mock.mock_calls if "current" in str(c[1]))
    assert current[1].query["units"] == "e"
    record = load_fixture("live/current_imperial.json")["observations"][0]
    state = hass.states.get("sensor.ivarna103_temperature")
    assert state.attributes["unit_of_measurement"] == "°F"
    assert float(state.state) == pytest.approx(record["imperial"]["temp"], abs=0.1)
    assert (
        hass.states.get("sensor.ivarna103_wind_speed").attributes["unit_of_measurement"]
        == "mph"
    )


@pytest.mark.parametrize(
    ("degrees", "expected"),
    [
        (0, "n"),
        (11, "n"),
        (12, "nne"),
        (90, "e"),
        (347, "nnw"),
        (359, "n"),
        (None, None),
    ],
)
def test_compass_point(degrees: float | None, expected: str | None) -> None:
    """Bearings map to the 16-point compass, wrapping at north."""
    assert compass_point(degrees) == expected


async def test_forecast_sensors_survive_a_short_forecast(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Fewer days and no daypart block: unknown values, no failed updates."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)
    assert hass.states.get("sensor.ivarna103_forecast_temperature_1n").state == "-4"

    forecast = load_fixture("forecast.json")
    for key, value in list(forecast.items()):
        if key != "daypart":
            forecast[key] = value[:3]
    del forecast["daypart"]
    mock_api(aioclient_mock, forecast=forecast)
    with caplog.at_level(logging.ERROR):
        await config_entry.runtime_data.forecast.async_refresh()
        await hass.async_block_till_done()

    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert (
        hass.states.get("sensor.ivarna103_forecast_temperature_1n").state == "unknown"
    )
    assert hass.states.get("sensor.ivarna103_snow_amount_4").state == "unknown"


async def test_forecast_language_is_sent(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The forecast is asked for in the language of the options."""
    entry = MockConfigEntry(
        domain=config_entry.domain,
        unique_id=config_entry.unique_id,
        data=config_entry.data,
        options={CONF_LANGUAGE: "bg-BG"},
    )
    mock_api(aioclient_mock)
    await setup_entry(hass, entry)
    call = next(c for c in aioclient_mock.mock_calls if "forecast" in str(c[1]))
    assert call[1].query["language"] == "bg-BG"
    # Where the station says it is
    assert call[1].query["geocode"] == "43.26,28.01"


async def test_forecast_for_a_silent_station(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A station that is silent at startup still gets its forecast.

    The entry loads, the forecast is asked for the position saved when the
    station was added, and the station's own entities are unavailable.
    """
    from tests.conftest import CURRENT_URL, TODAY_URL

    mock_api(aioclient_mock, skip=(CURRENT_URL, TODAY_URL))
    aioclient_mock.get(CURRENT_URL, status=204)
    aioclient_mock.get(TODAY_URL, status=204)
    await setup_entry(hass, config_entry)

    call = next(c for c in aioclient_mock.mock_calls if "forecast" in str(c[1]))
    assert call[1].query["geocode"] == "43.2,27.9"
    assert hass.states.get("sensor.ivarna103_temperature").state == "unavailable"
    assert hass.states.get("sensor.ivarna103_sunrise").state != "unavailable"
    assert hass.states.get("binary_sensor.ivarna103_station_offline").state == "on"
    assert hass.states.get("weather.ivarna103").state == "unavailable"


async def test_snow_is_in_centimetres(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The forecast's qpfSnow is centimetres in metric units."""
    forecast = load_fixture("forecast.json")
    forecast["qpfSnow"][1] = 5.0
    mock_api(aioclient_mock, forecast=forecast)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)

    state = hass.states.get("sensor.ivarna103_snow_amount_1")
    assert state.attributes["unit_of_measurement"] == "cm"
    assert float(state.state) == 5.0


async def test_sun_and_moon_follow_the_local_day(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Just after midnight a forecast still starting yesterday is read from day 1."""
    freezer.move_to("2026-11-30 23:30:00+00:00")  # 01:30 on 1 December in Varna
    forecast = load_fixture("forecast.json")
    mock_api(aioclient_mock, forecast=forecast)
    await setup_entry(hass, config_entry)

    sunrise = dt_util.parse_datetime(hass.states.get("sensor.ivarna103_sunrise").state)
    assert sunrise.timestamp() == forecast["sunriseTimeUtc"][1]
    assert (
        hass.states.get("sensor.ivarna103_moon_phase").state == forecast["moonPhase"][1]
    )


async def test_period_names_are_translated(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The name comes from the translation, the period from the API."""
    hass.config.language = "bg"
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)
    forecast = load_fixture("forecast.json")

    name = hass.states.get("sensor.ivarna103_forecast_summary_1d").attributes[
        "friendly_name"
    ]
    assert name == f"IVARNA103 Прогноза {forecast['daypart'][0]['daypartName'][2]}"


async def test_daily_highs_of_radiation_and_uv(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Today's highest radiation and UV index come from the daily summary."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    await enable_all_entities(hass, config_entry)
    today = load_fixture("summary.json")["summaries"][-1]

    radiation = hass.states.get("sensor.ivarna103_solar_radiation_high_today")
    assert float(radiation.state) == today["solarRadiationHigh"]
    assert radiation.attributes["unit_of_measurement"] == "W/m²"
    uv = hass.states.get("sensor.ivarna103_uv_index_high_today")
    assert float(uv.state) == today["uvHigh"]

"""Feels-like, frost tonight and the risk of ice."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.comfort import (
    feels_like,
    heat_index,
    wind_chill,
)
from custom_components.pws_wunderground.hazards import (
    Night,
    frost_expected,
    ice_risk,
)
from tests.conftest import load_fixture, mock_api, setup_entry


@pytest.mark.parametrize(
    ("temp", "wind", "expected"),
    # Environment Canada's wind chill table, in whole degrees
    [(-10, 20, -18), (-20, 20, -30), (-20, 40, -34), (5, 30, 0)],
)
def test_wind_chill_table(temp: float, wind: float, expected: float) -> None:
    """The formula gives the published table."""
    assert round(wind_chill(temp, wind)) == expected


@pytest.mark.parametrize(
    ("temp_f", "humidity", "expected_f"),
    # NWS heat index table
    [(90, 60, 100), (86, 70, 95), (100, 40, 109), (80, 40, 80)],
)
def test_heat_index_table(temp_f: float, humidity: float, expected_f: float) -> None:
    """The regression gives the NWS table, to a degree Fahrenheit."""
    result = heat_index((temp_f - 32) * 5 / 9, humidity) * 9 / 5 + 32
    assert result == pytest.approx(expected_f, abs=1.0)


@pytest.mark.parametrize(
    ("temp", "wind", "humidity", "expected"),
    [
        (5, 18, 57, 1.3),  # cold and windy: wind chill
        (5, 3, 57, 5),  # calm: no wind chill
        (15, 30, 50, 15),  # mild: as it is
        (32, 10, 60, 37.1),  # hot and humid: heat index
        (32, 10, None, 32),  # without humidity, as it is
        (10, 4.0, 80, 10),
    ],
)
def test_feels_like(
    temp: float, wind: float, humidity: float | None, expected: float
) -> None:
    """The right formula for the right air, and never the wrong way round."""
    assert feels_like(temp, wind, humidity) == pytest.approx(expected, abs=0.1)


@pytest.mark.parametrize(
    ("night", "expected"),
    [
        (Night(low_c=-3, cloud_cover=90, wind_kmh=30), True),  # below zero: frost
        (Night(low_c=0, cloud_cover=100, wind_kmh=40), True),
        (Night(low_c=2, cloud_cover=20, wind_kmh=8), True),  # clear and calm
        (Night(low_c=2, cloud_cover=80, wind_kmh=8), False),  # cloud keeps it warm
        (Night(low_c=2, cloud_cover=20, wind_kmh=25), False),  # wind mixes the air
        (Night(low_c=3.5, cloud_cover=0, wind_kmh=0), False),
        (Night(low_c=None, cloud_cover=0, wind_kmh=0), False),
    ],
)
def test_frost_expected(night: Night, expected: bool) -> None:
    """Below zero always; up to 3 °C only under a clear, calm sky."""
    assert frost_expected(night) is expected


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"temp_c": 0.5, "precip_rate_mm_h": 0.4}, "precipitation"),
        ({"temp_c": 1.5, "precip_rate_mm_h": 0.4}, None),  # too warm
        ({"temp_c": 0.5, "forecast_icon": 10}, "freezing_precipitation"),
        ({"temp_c": -1, "rain_last_24h_mm": 2.0}, "wet_surfaces"),
        ({"temp_c": 0.5, "rain_last_24h_mm": 2.0}, None),  # not freezing yet
        ({"temp_c": -2, "dewpoint_c": -2.5}, "hoar_frost"),
        ({"temp_c": -2.8, "dewpoint_c": -6.4}, None),  # dry cold air
        ({"temp_c": None, "precip_rate_mm_h": 3}, None),
    ],
)
def test_ice_risk(kwargs: dict, expected: str | None) -> None:
    """Cold air and water to freeze, and the reason."""
    values = {
        "temp_c": None,
        "dewpoint_c": None,
        "precip_rate_mm_h": None,
        "rain_last_24h_mm": None,
        "forecast_icon": None,
        **kwargs,
    }
    assert ice_risk(**values) == expected


async def test_frost_tonight_sensor(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The coming night of the forecast; -3 °C tonight is frost."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    daypart = load_fixture("forecast.json")["daypart"][0]

    state = hass.states.get("binary_sensor.ivarna103_frost_tonight")
    assert state.state == "on"
    assert state.attributes["device_class"] == "cold"
    assert state.attributes["night"] == daypart["daypartName"][1]
    assert state.attributes["low"] == daypart["temperature"][1]


async def test_frost_tonight_in_the_morning_is_the_next_night(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """With the day part still running, tonight is the night after it."""
    forecast = load_fixture("forecast.json")
    daypart = forecast["daypart"][0]
    daypart["iconCode"][0] = 30
    daypart["dayOrNight"][0] = "D"
    daypart["daypartName"][0] = "Днес"
    daypart["temperature"][1] = 6
    mock_api(aioclient_mock, forecast=forecast)
    await setup_entry(hass, config_entry)

    state = hass.states.get("binary_sensor.ivarna103_frost_tonight")
    assert state.attributes["night"] == daypart["daypartName"][1]
    assert state.state == "off"


async def test_ice_risk_sensor(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Dry cold air is no ice; drizzle at -1 °C is."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    state = hass.states.get("binary_sensor.ivarna103_ice_risk")
    assert state.state == "off"
    assert state.attributes["device_class"] == "safety"

    current = load_fixture("current.json")
    current["observations"][0]["metric"].update(temp=-1.0, precipRate=0.3)
    mock_api(aioclient_mock, current=current)
    await config_entry.runtime_data.observations.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get("binary_sensor.ivarna103_ice_risk")
    assert state.state == "on"
    assert state.attributes["reason"] == "precipitation"


async def test_pressure_change_unit(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The change says it is over 3 hours, and has no pressure class."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    state = hass.states.get("sensor.ivarna103_pressure_change_3_hours")
    assert state.attributes["unit_of_measurement"] == "hPa/3h"
    assert "device_class" not in state.attributes

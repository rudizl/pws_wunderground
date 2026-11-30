"""Current condition of the weather entity."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.condition import (
    clear_sky_radiation,
    station_condition,
    sun_elevation,
)
from tests.conftest import load_fixture, mock_api, setup_entry

# Varna, 21 June 2026: local noon is about 10:08 UTC
SUMMER_NOON = datetime(2026, 6, 21, 10, 0, tzinfo=UTC)
# Varna, 30 November 2026, 13:30 UTC = 15:30 local, sun still up (~10°)
NOVEMBER_AFTERNOON = datetime(2026, 11, 30, 13, 30, tzinfo=UTC)
NOVEMBER_NIGHT = datetime(2026, 11, 30, 21, 0, tzinfo=UTC)


def test_clear_sky_model() -> None:
    """Haurwitz gives roughly 1000 W/m² with a high sun and nothing at night."""
    assert clear_sky_radiation(-5) == 0
    assert 950 < clear_sky_radiation(70) < 1050
    assert clear_sky_radiation(30) < clear_sky_radiation(60)


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        # Rain at the station wins over everything
        ({"precip_rate_mm_h": 1.2, "temp_c": 12}, "rainy"),
        ({"precip_rate_mm_h": 10.0, "temp_c": 12}, "pouring"),
        ({"precip_rate_mm_h": 0.5, "temp_c": 1.0}, "snowy-rainy"),
        ({"precip_rate_mm_h": 0.5, "temp_c": -1.0}, "snowy"),
        (
            {
                "precip_rate_mm_h": 3,
                "temp_c": 20,
                "forecast_condition": "lightning-rainy",
            },
            "lightning-rainy",
        ),
        # Daylight: measured vs clear-sky radiation
        ({"solar_radiation": 900, "elevation_deg": 70}, "sunny"),
        ({"solar_radiation": 550, "elevation_deg": 70}, "partlycloudy"),
        ({"solar_radiation": 120, "elevation_deg": 70}, "cloudy"),
        (
            {"solar_radiation": 60, "elevation_deg": 30, "forecast_condition": "fog"},
            "fog",
        ),
        # ...even when the forecast says otherwise
        (
            {
                "solar_radiation": 900,
                "elevation_deg": 70,
                "forecast_condition": "cloudy",
            },
            "sunny",
        ),
        # Dry gauge: no rain now, whatever the forecast for the period says
        (
            {
                "precip_rate_mm_h": 0,
                "elevation_deg": -20,
                "forecast_condition": "rainy",
            },
            "cloudy",
        ),
        (
            {
                "precip_rate_mm_h": 0,
                "elevation_deg": -20,
                "forecast_condition": "lightning-rainy",
            },
            # No lightning detector: a storm in the forecast is not one now
            "cloudy",
        ),
        # Snow is left alone: an unheated gauge does not see it
        (
            {
                "precip_rate_mm_h": 0,
                "elevation_deg": -20,
                "forecast_condition": "snowy",
            },
            "snowy",
        ),
        # Without a gauge reading the forecast stays as it is
        ({"elevation_deg": -20, "forecast_condition": "rainy"}, "rainy"),
        # Sun and moon on the right side of the horizon
        ({"elevation_deg": 5, "forecast_condition": "clear-night"}, "sunny"),
        ({"elevation_deg": -5, "forecast_condition": "sunny"}, "clear-night"),
        # Low sun: radiation is ignored, the forecast is used
        (
            {"solar_radiation": 5, "elevation_deg": 5, "forecast_condition": "sunny"},
            "sunny",
        ),
        # Nothing known
        ({}, None),
    ],
)
def test_station_condition(kwargs: dict, expected: str | None) -> None:
    """Decision table."""
    args = {
        "precip_rate_mm_h": None,
        "temp_c": None,
        "solar_radiation": None,
        "elevation_deg": None,
        "forecast_condition": None,
        **kwargs,
    }
    assert station_condition(**args) == expected


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        # Snowfall an unheated gauge does not register: dull daylight at
        # -3 C with snow in the forecast is not just "cloudy"
        (
            {
                "precip_rate_mm_h": 0.0,
                "temp_c": -3.0,
                "solar_radiation": 40,
                "elevation_deg": 20,
                "forecast_condition": "snowy",
            },
            "snowy",
        ),
        # ... but in the warm the forecast's snow is not taken over
        (
            {
                "precip_rate_mm_h": 0.0,
                "temp_c": 6.0,
                "solar_radiation": 40,
                "elevation_deg": 20,
                "forecast_condition": "snowy",
            },
            "cloudy",
        ),
        # The sun melts yesterday's snow in the gauge: +1 C, clear sky
        (
            {
                "precip_rate_mm_h": 0.3,
                "temp_c": 1.0,
                "solar_radiation": 400,
                "elevation_deg": 24,
                "forecast_condition": "sunny",
            },
            "sunny",
        ),
        # A downpour just above freezing is not sleet
        ({"precip_rate_mm_h": 20.0, "temp_c": 1.5}, "pouring"),
        # Real readings, IVARNA103, 28 Nov 2026 20:24: rain at -0.1 C
        ({"precip_rate_mm_h": 1.8, "temp_c": -0.1, "elevation_deg": -30}, "snowy"),
    ],
)
def test_station_condition_near_freezing(kwargs: dict, expected: str) -> None:
    """Snow, melt and heavy rain around 0 C."""
    params = {
        "precip_rate_mm_h": None,
        "temp_c": None,
        "solar_radiation": None,
        "elevation_deg": None,
        "forecast_condition": None,
    }
    assert station_condition(**{**params, **kwargs}) == expected


def test_sun_elevation_varna() -> None:
    """Sanity check of the astral call: high at summer noon, below at night."""
    assert sun_elevation(43.2, 27.9, SUMMER_NOON) > 65
    assert sun_elevation(43.2, 27.9, NOVEMBER_NIGHT) < 0


async def _weather_condition(hass, aioclient_mock, entry, freezer, when, **obs):
    freezer.move_to(when)
    current = load_fixture("current.json")
    record = current["observations"][0]
    # The sun is taken at the time of the observation
    record["epoch"] = int(when.timestamp())
    for key, value in obs.items():
        if key in record["metric"]:
            record["metric"][key] = value
        else:
            record[key] = value
    mock_api(aioclient_mock, current=current)
    await setup_entry(hass, entry)
    return hass.states.get("weather.ivarna103").state


async def test_weather_sunny_when_station_sees_sun(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """The forecast icon for the period is cloudy, the pyranometer says sun."""
    state = await _weather_condition(
        hass,
        aioclient_mock,
        config_entry,
        freezer,
        SUMMER_NOON,
        solarRadiation=920,
        temp=27.0,
    )
    assert state == "sunny"


async def test_weather_rainy_when_station_measures_rain(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Rain at the station beats a dry forecast."""
    state = await _weather_condition(
        hass,
        aioclient_mock,
        config_entry,
        freezer,
        SUMMER_NOON,
        solarRadiation=80,
        precipRate=2.4,
        temp=18.0,
    )
    assert state == "rainy"


async def test_weather_no_clear_night_in_daylight(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """After 3 pm the forecast's current period is the night one.

    Its clear-night icon must not show while the sun is still up.
    """
    forecast = load_fixture("forecast.json")
    forecast["daypart"][0]["iconCode"][1] = 31  # clear night
    freezer.move_to(NOVEMBER_AFTERNOON)
    current = load_fixture("current.json")
    current["observations"][0]["solarRadiation"] = None
    current["observations"][0]["epoch"] = int(NOVEMBER_AFTERNOON.timestamp())
    mock_api(aioclient_mock, current=current, forecast=forecast)
    await setup_entry(hass, config_entry)

    assert hass.states.get("weather.ivarna103").state == "sunny"


@pytest.mark.parametrize(
    ("icon_code", "expected"),
    [(43, "snowy"), (36, "sunny"), (42, "snowy"), (32, "sunny"), (44, None)],
)
def test_icon_codes_for_blizzard_and_hot(icon_code: int, expected: str | None) -> None:
    """Blizzard (43) is snow and Hot (36) is sun, not "exceptional"."""
    from custom_components.pws_wunderground.forecast import condition_from_icon

    assert condition_from_icon(icon_code) == expected


def test_every_icon_code_has_a_condition() -> None:
    """Of the codes 0 to 47 only 44 ("not available") maps to nothing."""
    from custom_components.pws_wunderground.forecast import condition_from_icon

    assert {code for code in range(48) if condition_from_icon(code) is None} == {44}
    assert condition_from_icon(None) is None
    assert condition_from_icon(99) is None

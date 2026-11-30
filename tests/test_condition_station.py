"""Condition logic added in 2.6: smoothing, calibration, wet bulb, fog, storms."""

from __future__ import annotations

from datetime import date, timedelta

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.condition import (
    SkyTracker,
    SolarCalibration,
    classify_sky,
    station_condition,
    wet_bulb,
)
from tests.conftest import load_fixture, mock_api, setup_entry


def _cond(**kwargs) -> str | None:
    args = {
        "precip_rate_mm_h": None,
        "temp_c": None,
        "elevation_deg": None,
        "forecast_condition": None,
        **kwargs,
    }
    return station_condition(**args)


def test_wet_bulb_matches_stull() -> None:
    """Stull's published check value: 20 °C, 50% → 13.7 °C."""
    assert wet_bulb(20.0, 50.0) == pytest.approx(13.7, abs=0.1)
    # Saturated air: wet bulb equals the temperature
    assert wet_bulb(1.0, 99.0) == pytest.approx(1.0, abs=0.3)


@pytest.mark.parametrize(
    ("temp", "humidity", "expected"),
    [
        # 2 °C in dry air: wet bulb below 0 → snow (air temperature alone said sleet)
        (2.0, 50.0, "snowy"),
        # 1.5 °C saturated: wet bulb ~1.5 → rain (air temperature alone said sleet)
        (1.5, 98.0, "rainy"),
        # 1.0 °C at 90%: wet bulb ~0.4 → sleet
        (1.0, 90.0, "snowy-rainy"),
        # No humidity: the old air-temperature lines
        (1.5, None, "snowy-rainy"),
    ],
)
def test_precipitation_type_follows_wet_bulb(
    temp: float, humidity: float | None, expected: str
) -> None:
    """Rain, sleet or snow at the gauge."""
    assert _cond(precip_rate_mm_h=1.0, temp_c=temp, humidity=humidity) == expected


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"temp_c": 5.0, "dewpoint_c": 4.5, "wind_kmh": 3.0}, "fog"),
        # Wind mixes the air: no fog
        ({"temp_c": 5.0, "dewpoint_c": 4.5, "wind_kmh": 20.0}, None),
        # Sun gets through: no fog
        ({"temp_c": 5.0, "dewpoint_c": 4.5, "wind_kmh": 3.0, "ratio": 0.8}, "sunny"),
        # Dry air: no fog
        ({"temp_c": 5.0, "dewpoint_c": 1.0, "wind_kmh": 3.0}, None),
    ],
)
def test_fog_from_dew_point(kwargs: dict, expected: str | None) -> None:
    """Fog from the dew point spread in calm air."""
    assert _cond(**kwargs) == expected


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (
            {"precip_rate_mm_h": 2.0, "temp_c": 20.0, "thunder_index": 3},
            "lightning-rainy",
        ),
        ({"precip_rate_mm_h": 2.0, "temp_c": 20.0, "thunder_index": 1}, "rainy"),
        # Dry gauge, storm forecast, no lightning detector: no storm now
        (
            {
                "precip_rate_mm_h": 0.0,
                "elevation_deg": -10,
                "forecast_condition": "lightning",
            },
            "cloudy",
        ),
    ],
)
def test_thunderstorms(kwargs: dict, expected: str) -> None:
    """A storm needs rain at the gauge and a likely thunderstorm."""
    assert _cond(**kwargs) == expected


def test_sleet_forecast_kept_at_night_in_the_cold() -> None:
    """Day and night treat a sleet forecast the same in the cold."""
    night = _cond(
        precip_rate_mm_h=0.0,
        temp_c=1.0,
        elevation_deg=-10,
        forecast_condition="snowy-rainy",
    )
    day = _cond(
        precip_rate_mm_h=0.0,
        temp_c=1.0,
        elevation_deg=30,
        ratio=0.2,
        forecast_condition="snowy-rainy",
    )
    assert night == day == "snowy-rainy"


def test_hysteresis() -> None:
    """A ratio near a line does not flip the class."""
    assert classify_sky(0.74) == "partlycloudy"
    assert classify_sky(0.74, "sunny") == "sunny"  # stays until below 0.70
    assert classify_sky(0.69, "sunny") == "partlycloudy"
    assert classify_sky(0.78, "partlycloudy") == "partlycloudy"  # needs 0.80
    assert classify_sky(0.81, "partlycloudy") == "sunny"
    assert classify_sky(0.37, "partlycloudy") == "partlycloudy"
    assert classify_sky(0.34, "partlycloudy") == "cloudy"


def test_sky_tracker_smooths_passing_clouds() -> None:
    """One cloudy reading between sunny ones keeps the sky sunny."""
    tracker = SkyTracker()
    for minute, ratio in ((0, 0.9), (5, 0.9), (10, 0.2), (15, 0.9)):
        tracker.add(1_000_000 + minute * 60, ratio)
    assert tracker.sky == "sunny"
    # Low sun: start over
    tracker.add(1_000_000 + 20 * 60, None)
    assert tracker.sky is None and tracker.ratio is None


def test_sky_tracker_window() -> None:
    """Only the last 20 minutes count."""
    tracker = SkyTracker()
    tracker.add(0, 0.9)
    tracker.add(25 * 60, 0.2)
    assert tracker.ratio == 0.2


def test_calibration_learns_clear_day_reading() -> None:
    """The factor is the 90th percentile of the daily maxima, after 7 days."""
    calibration = SolarCalibration()
    start = date(2026, 6, 1)
    # A sensor that reads 80% of Haurwitz on clear days, cloudy days lower
    maxima = [0.8, 0.5, 0.79, 0.3, 0.81, 0.6, 0.8]
    for day, value in enumerate(maxima[:-1]):
        calibration.add(start + timedelta(days=day), value, 45.0)
    assert calibration.factor is None  # six days: still learning
    assert calibration.apply(0.6) == 0.6
    calibration.add(start + timedelta(days=6), maxima[-1], 45.0)
    assert calibration.factor == pytest.approx(0.81)
    assert calibration.apply(0.6) == pytest.approx(0.6 / 0.81)


def test_calibration_ignores_low_sun_and_keeps_30_days() -> None:
    """Readings below 20° do not count; only the last 30 days are kept."""
    calibration = SolarCalibration()
    assert calibration.add(date(2026, 6, 1), 0.9, 15.0) is False
    for day in range(40):
        calibration.add(date(2026, 6, 1) + timedelta(days=day), 0.8, 45.0)
    assert len(calibration.daily_max) == 30
    assert min(calibration.daily_max) == "2026-06-11"


def test_calibration_limits() -> None:
    """A broken or shaded sensor does not scale the ratio beyond 0.7 to 1.5.

    0.7 also keeps a week of clouds from turning a dull sky into a sunny one.
    """
    calibration = SolarCalibration({f"2026-06-{day:02d}": 0.1 for day in range(1, 11)})
    assert calibration.factor == 0.7
    cloudy_week = SolarCalibration(
        {
            f"2026-06-{day:02d}": value
            for day, value in enumerate(
                [0.33, 0.4, 0.68, 0.5, 0.45, 0.6, 0.38], start=1
            )
        }
    )
    assert cloudy_week.factor == 0.7
    # The audit's case: 0.52 under that sky is not sunny (0.75 and up)
    assert cloudy_week.apply(0.52) < 0.75


def test_calibration_ignores_a_single_peak() -> None:
    """Of ten days, one bright outlier is not the clear-sky reading."""
    values = [0.85] * 9 + [1.2]
    calibration = SolarCalibration(
        {f"2026-06-{day:02d}": value for day, value in enumerate(values, start=1)}
    )
    assert calibration.factor == pytest.approx(0.85)


async def test_calibration_is_stored(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    hass_storage: dict,
) -> None:
    """The learned maxima survive a restart."""
    key = f"pws_wunderground.{config_entry.entry_id}.solar_calibration"
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {"daily_max": {f"2026-11-{d:02d}": 0.7 for d in range(1, 9)}},
    }
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    assert config_entry.runtime_data.observations.calibration.factor == 0.7


async def test_sky_follows_the_station_over_refreshes(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """A single dark reading after sunny ones does not turn the icon cloudy."""
    noon = 1_781_949_600  # 2026-06-20 10:00 UTC, sun ~70° over Varna
    freezer.move_to("2026-06-20T10:00:00+00:00")
    readings = [(0, 920.0), (300, 930.0), (600, 150.0)]
    first = True
    for offset, radiation in readings:
        current = load_fixture("current.json")
        record = current["observations"][0]
        record["epoch"] = noon + offset
        record["solarRadiation"] = radiation
        record["metric"]["temp"] = 25.0
        record["metric"]["dewpt"] = 10.0
        mock_api(aioclient_mock, current=current)
        if first:
            await setup_entry(hass, config_entry)
            first = False
        else:
            await config_entry.runtime_data.observations.async_refresh()
            await hass.async_block_till_done()

    assert hass.states.get("weather.ivarna103").state == "sunny"


async def test_sun_taken_at_observation_time(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """An observation from before sunset is judged with the sun it had."""
    from datetime import UTC, datetime

    from custom_components.pws_wunderground.condition import sun_elevation

    observed = datetime(2026, 6, 20, 17, 0, tzinfo=UTC)
    now = datetime(2026, 6, 20, 17, 50, tzinfo=UTC)
    lat, lon = 43.26, 28.01
    assert sun_elevation(lat, lon, observed) > 0 > sun_elevation(lat, lon, now)

    freezer.move_to(now)
    current = load_fixture("current.json")
    record = current["observations"][0]
    record["epoch"] = int(observed.timestamp())
    record["solarRadiation"] = None
    record["metric"]["dewpt"] = -20.0  # no fog
    forecast = load_fixture("forecast.json")
    forecast["daypart"][0]["iconCode"][1] = 32  # sunny
    mock_api(aioclient_mock, current=current, forecast=forecast)
    await setup_entry(hass, config_entry)

    assert hass.states.get("weather.ivarna103").state == "sunny"


async def test_fog_needs_to_hold(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Saturated calm air is fog after 15 minutes, not at the first reading."""
    observations_fixture = load_fixture("current.json")
    record = observations_fixture["observations"][0]
    epoch = record["epoch"]

    def foggy_at(offset: int) -> dict:
        current = load_fixture("current.json")
        obs = current["observations"][0]
        obs["epoch"] = epoch + offset
        obs["metric"].update(temp=2.0, dewpt=1.5, windSpeed=2.0, precipRate=0.0)
        return current

    mock_api(aioclient_mock, current=foggy_at(0))
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    assert hass.states.get("weather.ivarna103").state != "fog"

    for offset in (300, 600, 900):
        mock_api(aioclient_mock, current=foggy_at(offset))
        await observations.async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get("weather.ivarna103").state == "fog"


async def test_calibration_learns_the_smoothed_ratio(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """One bright reading at the edge of a cloud is not the day's value."""
    from datetime import UTC, datetime

    from custom_components.pws_wunderground.condition import (
        clear_sky_radiation,
        sun_elevation,
    )

    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    observations.forecast = None  # no forecast: learning is not held back
    base = load_fixture("current.json")["observations"][0]
    lat, lon = base["lat"], base["lon"]
    noon = int(datetime(2026, 6, 20, 10, 0, tzinfo=UTC).timestamp())

    for step, ratio in enumerate([0.6, 0.6, 1.3, 0.6, 0.6]):
        epoch = noon + step * 300
        elevation = sun_elevation(lat, lon, datetime.fromtimestamp(epoch, UTC))
        observations._remember(
            {
                "epoch": epoch,
                "lat": lat,
                "lon": lon,
                "solarRadiation": ratio * clear_sky_radiation(elevation),
            }
        )
    assert observations.calibration.daily_max == {"2026-06-20": pytest.approx(0.6)}


@pytest.mark.parametrize(("cloud_cover", "learns"), [(83, False), (20, True)])
async def test_calibration_learns_only_on_clear_days(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    cloud_cover: int,
    learns: bool,
) -> None:
    """A cloudy forecast keeps a bright moment out of the calibration."""
    from datetime import UTC, datetime

    from custom_components.pws_wunderground.condition import (
        clear_sky_radiation,
        sun_elevation,
    )

    forecast = load_fixture("forecast.json")
    forecast["daypart"][0]["cloudCover"][1] = cloud_cover  # the running period
    mock_api(aioclient_mock, forecast=forecast)
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    base = load_fixture("current.json")["observations"][0]
    epoch = int(datetime(2026, 6, 20, 10, 0, tzinfo=UTC).timestamp())
    elevation = sun_elevation(
        base["lat"], base["lon"], datetime.fromtimestamp(epoch, UTC)
    )
    observations._remember(
        {
            "epoch": epoch,
            "lat": base["lat"],
            "lon": base["lon"],
            "solarRadiation": 0.8 * clear_sky_radiation(elevation),
        }
    )
    assert bool(observations.calibration.daily_max) is learns

"""2.6 additions: history seeding, 24-hour rain, pressure tendency, sun and
moon, the offline sensor and repair, and the fallback station."""

from __future__ import annotations

import copy

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.api import flatten
from custom_components.pws_wunderground.const import (
    CONF_FALLBACK_STATION,
    DOMAIN,
)
from custom_components.pws_wunderground.station import (
    PressureSeries,
    pressure_trend,
    rain_last_24h,
)
from tests.conftest import (
    CURRENT_URL,
    HISTORY_URL,
    TODAY_URL,
    enable_all_entities,
    load_fixture,
    mock_api,
    setup_entry,
)

OWN = "IVARNA103"
OTHER = "IVARNA112"


def _state(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).state


def _record(template: dict, local: str, epoch: int, **metric) -> dict:
    record = copy.deepcopy(template)
    record["obsTimeLocal"] = local
    record["epoch"] = epoch
    record["metric"].update(metric)
    return record


def _history(day: str, base_epoch: int, points: list[tuple[str, int, dict]]) -> dict:
    template = load_fixture("live/rapid_1day.json")["observations"][0]
    return {
        "observations": [
            _record(template, f"{day} {clock}", base_epoch + offset, **metric)
            for clock, offset, metric in points
        ]
    }


# The live current.json, captured 2026-11-30 at 19:08 local
NOW = load_fixture("current.json")["observations"][0]["epoch"]
OWN_TEMP = str(load_fixture("current.json")["observations"][0]["metric"]["temp"])


def test_rain_last_24h_across_midnight() -> None:
    """Today's total plus yesterday's rain after this time of day."""
    yesterday = _history(
        "2026-11-29",
        NOW - 86400,
        [
            ("10:00:00", -32000, {"precipTotal": 1.0}),
            ("19:05:00", -200, {"precipTotal": 1.0}),
            ("20:00:00", 3100, {"precipTotal": 3.0}),
            ("23:55:00", 17200, {"precipTotal": 5.0}),
        ],
    )["observations"]
    yesterday = [flatten(record) for record in yesterday]
    now_local = dt_util.parse_datetime("2026-11-30 19:08:31")
    assert rain_last_24h(0.6, yesterday, now_local) == 4.6
    # Not yesterday's records: unknown rather than wrong
    assert rain_last_24h(0.6, yesterday, now_local.replace(day=29)) is None


@pytest.mark.parametrize(
    ("change", "metric", "expected"),
    [
        (0.3, True, "steady"),
        (-1.2, True, "falling"),
        (2.5, True, "rising_quickly"),
        (-0.08, False, "falling_quickly"),  # -0.08 inHg is -2.7 hPa
        (None, True, None),
    ],
)
def test_pressure_trend_classes(change, metric, expected) -> None:
    """WMO-style tendency classes from a 3-hour change."""
    assert pressure_trend(change, metric) == expected


def test_pressure_change_needs_coverage() -> None:
    """Reported once almost 3 hours are covered."""
    series = PressureSeries()
    series.add(0, 1010.0)
    series.add(3600, 1011.0)
    assert series.change_3h is None
    series.add(3 * 3600, 1012.5)
    assert series.change_3h == 2.5


async def test_startup_seeds_from_todays_history(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Rain in the last hour and the pressure tendency are there at startup."""
    rapid = _history(
        "2026-11-30",
        NOW,
        [
            (
                "15:58:31",
                -11400,
                {"precipTotal": 0.0, "pressureMax": 1035.0, "pressureMin": 1035.0},
            ),
            (
                "17:58:31",
                -4200,
                {"precipTotal": 0.2, "pressureMax": 1036.0, "pressureMin": 1036.0},
            ),
            (
                "18:08:31",
                -3600,
                {"precipTotal": 0.4, "pressureMax": 1036.5, "pressureMin": 1036.5},
            ),
            (
                "18:38:31",
                -1800,
                {"precipTotal": 1.0, "pressureMax": 1037.0, "pressureMin": 1037.0},
            ),
        ],
    )
    current = load_fixture("current.json")
    current["observations"][0]["metric"]["precipTotal"] = 1.4
    mock_api(aioclient_mock, current=current, today=rapid)
    await setup_entry(hass, config_entry)

    # 0.4 an hour ago -> 1.4 now
    assert float(_state(hass, "sensor.ivarna103_precipitation_last_hour")) == 1.0
    change = float(_state(hass, "sensor.ivarna103_pressure_change_3_hours"))
    pressure_now = current["observations"][0]["metric"]["pressure"]
    assert change == pytest.approx(pressure_now - 1035.0, abs=0.01)
    assert _state(hass, "sensor.ivarna103_pressure_trend") == "rising_quickly"


async def test_rain_24h_sensor(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The 24-hour sensor uses yesterday's history, fetched once."""
    history = _history(
        "2026-11-29",
        NOW - 86400,
        [
            ("10:00:00", -32000, {"precipTotal": 2.0}),
            ("23:55:00", 17200, {"precipTotal": 3.5}),
        ],
    )
    current = load_fixture("current.json")
    current["observations"][0]["metric"]["precipTotal"] = 0.5
    mock_api(aioclient_mock, current=current, history=history)
    await setup_entry(hass, config_entry)

    assert float(_state(hass, "sensor.ivarna103_precipitation_last_24_hours")) == 2.0
    calls = [c for c in aioclient_mock.mock_calls if "history/all" in str(c[1])]
    assert len(calls) == 1
    assert "date=20261129" in str(calls[0][1])

    await config_entry.runtime_data.observations.async_refresh()
    calls = [c for c in aioclient_mock.mock_calls if "history/all" in str(c[1])]
    assert len(calls) == 1  # same day: not fetched again


async def test_startup_without_history(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """History outages only leave the derived values empty."""
    mock_api(aioclient_mock, skip=(TODAY_URL, HISTORY_URL))
    aioclient_mock.get(TODAY_URL, status=500)
    aioclient_mock.get(HISTORY_URL, status=500)
    await setup_entry(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_temperature") == OWN_TEMP
    assert _state(hass, "sensor.ivarna103_precipitation_last_24_hours") == "unknown"


async def test_sun_and_moon(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Today's sunrise, sunset and moon phase from the forecast."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    forecast = load_fixture("forecast.json")

    sunrise = dt_util.parse_datetime(_state(hass, "sensor.ivarna103_sunrise"))
    assert sunrise.timestamp() == forecast["sunriseTimeUtc"][0]
    sunset = dt_util.parse_datetime(_state(hass, "sensor.ivarna103_sunset"))
    assert sunset.timestamp() == forecast["sunsetTimeUtc"][0]
    moon = hass.states.get("sensor.ivarna103_moon_phase")
    assert moon.state == forecast["moonPhase"][0]
    assert moon.attributes["code"] == forecast["moonPhaseCode"][0]


def _fallback_entry(config_entry: MockConfigEntry) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=config_entry.title,
        unique_id=config_entry.unique_id,
        data=config_entry.data,
        options={**config_entry.options, CONF_FALLBACK_STATION: True},
    )


def _near_now() -> dict:
    """The live list of nearby stations, as captured.

    Its updateTimeUtc is hours old even for stations reporting every few
    minutes, so it must not decide anything.
    """
    return load_fixture("live/location_near.json")


def _other_station() -> dict:
    current = load_fixture("current.json")
    record = current["observations"][0]
    record["stationID"] = OTHER
    record["metric"]["temp"] = 4.2
    record["metric"]["precipTotal"] = 9.9
    return current


async def _silence_own(aioclient_mock, *, fallback_ok: bool = True) -> None:
    mock_api(aioclient_mock, skip=(CURRENT_URL,), near=_near_now())
    aioclient_mock.get(f"{CURRENT_URL}?stationId={OWN}", status=204)
    if fallback_ok:
        aioclient_mock.get(f"{CURRENT_URL}?stationId={OTHER}", json=_other_station())
    else:
        aioclient_mock.get(CURRENT_URL, status=204)


async def test_fallback_station(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """While the own station is silent, the nearest working one is read."""
    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, near=_near_now())
    await setup_entry(hass, entry)
    await enable_all_entities(hass, entry)
    observations = entry.runtime_data.observations

    await _silence_own(aioclient_mock)
    await observations.async_refresh()
    await hass.async_block_till_done()

    assert _state(hass, "sensor.ivarna103_temperature") == "4.2"
    active = hass.states.get("sensor.ivarna103_active_station")
    assert active.state == OTHER
    assert active.attributes["fallback"] is True
    assert active.attributes["distance_km"] == 0.53
    assert _state(hass, "binary_sensor.ivarna103_station_offline") == "on"
    # Another station's rain total does not feed this station's 24-hour rain
    assert _state(hass, "sensor.ivarna103_precipitation_last_24_hours") == "unknown"

    # The own station is back
    mock_api(aioclient_mock)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_active_station") == OWN
    assert _state(hass, "binary_sensor.ivarna103_station_offline") == "off"
    assert _state(hass, "sensor.ivarna103_temperature") == OWN_TEMP


async def test_no_fallback_without_option(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Off by default: a silent station makes the sensors unavailable."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)

    await _silence_own(aioclient_mock)
    await config_entry.runtime_data.observations.async_refresh()
    await hass.async_block_till_done()

    assert _state(hass, "sensor.ivarna103_temperature") == "unavailable"
    assert _state(hass, "binary_sensor.ivarna103_station_offline") == "on"
    assert not [c for c in aioclient_mock.mock_calls if "location/near" in str(c[1])]


async def test_offline_repair_issue(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """An hour of silence raises a repair issue; a report clears it."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    registry = ir.async_get(hass)
    issue_id = f"station_offline_{OWN.lower()}"

    await _silence_own(aioclient_mock, fallback_ok=False)
    freezer.move_to(dt_util.utc_from_timestamp(NOW + 30 * 60))
    await observations.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is None  # 30 minutes

    freezer.move_to(dt_util.utc_from_timestamp(NOW + 75 * 60))
    await observations.async_refresh()
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_placeholders["station"] == OWN

    mock_api(aioclient_mock)
    await observations.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize(
    "kwargs", [{"status": 500}, {"exc": TimeoutError()}, {"status": 401, "text": ""}]
)
async def test_api_outage_is_not_station_silence(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
    kwargs: dict,
) -> None:
    """A network or server problem is not blamed on the station.

    Only the API's own "no data" answer means the station is silent. An
    outage makes the sensors unavailable, but raises no repair issue, does
    not turn the offline sensor on and does not send anyone to a neighbour's
    station.
    """
    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, near=_near_now())
    await setup_entry(hass, entry)
    observations = entry.runtime_data.observations

    mock_api(aioclient_mock, skip=(CURRENT_URL,), near=_near_now())
    aioclient_mock.get(CURRENT_URL, **kwargs)
    for _ in range(3):
        freezer.tick(3600)
        await observations.async_refresh()
        await hass.async_block_till_done()

    assert _state(hass, "sensor.ivarna103_temperature") == "unavailable"
    assert _state(hass, "binary_sensor.ivarna103_station_offline") == "off"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, f"station_offline_{OWN.lower()}")
        is None
    )
    assert not [c for c in aioclient_mock.mock_calls if "location/near" in str(c[1])]


async def test_fallback_skips_unfit_stations(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Stations that failed QC or went quiet are not read."""
    near = _near_now()
    location = near["location"]
    count = len(location["stationId"])
    # Only the last station in the list is fit
    location["qcStatus"] = [0] * count
    location["qcStatus"][-1] = 1
    location["updateTimeUtc"][0] = 0
    fit = location["stationId"][-1]
    assert fit not in (OWN, OTHER)

    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, near=near)
    await setup_entry(hass, entry)

    mock_api(aioclient_mock, skip=(CURRENT_URL,), near=near)
    aioclient_mock.get(f"{CURRENT_URL}?stationId={OWN}", status=204)
    other = _other_station()
    other["observations"][0]["stationID"] = fit
    aioclient_mock.get(f"{CURRENT_URL}?stationId={fit}", json=other)
    await entry.runtime_data.observations.async_refresh()
    await hass.async_block_till_done()

    assert _state(hass, "sensor.ivarna103_active_station") == fit
    asked = [
        c[1].query["stationId"]
        for c in aioclient_mock.mock_calls
        if "observations/current" in str(c[1])
    ]
    assert asked == [OWN, fit]


def _current_at(local: str, epoch: int, **metric) -> dict:
    current = load_fixture("current.json")
    current["observations"][0] = _record(
        current["observations"][0], local, epoch, **metric
    )
    return current


def _history_calls(aioclient_mock: AiohttpClientMocker) -> list[str]:
    return [
        call[1].query["date"]
        for call in aioclient_mock.mock_calls
        if "history/all" in str(call[1])
    ]


async def test_yesterday_is_read_again_half_an_hour_into_the_day(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Right after midnight the history can lack the day's last minutes.

    It is read at the first observation of the new day and once more after
    00:30, and not again after that.
    """
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    midnight = NOW + 4 * 3600 + 51 * 60 + 45  # 2026-12-01 00:00:00 local
    early = _history("2026-11-30", midnight, [("23:50:00", -600, {"precipTotal": 1.0})])
    whole = _history(
        "2026-11-30",
        midnight,
        [
            ("23:50:00", -600, {"precipTotal": 1.0}),
            ("23:59:00", -60, {"precipTotal": 1.6}),
        ],
    )

    async def refresh(clock: str, offset: int, history: dict) -> list[str]:
        mock_api(
            aioclient_mock,
            current=_current_at(
                f"2026-12-01 {clock}", midnight + offset, precipTotal=0.0
            ),
            history=history,
        )
        await observations.async_refresh()
        await hass.async_block_till_done()
        return _history_calls(aioclient_mock)

    assert await refresh("00:03:00", 180, early) == ["20261130"]
    assert float(_state(hass, "sensor.ivarna103_precipitation_last_24_hours")) == 1.0
    assert await refresh("00:08:00", 480, early) == []
    assert await refresh("00:33:00", 1980, whole) == ["20261130"]
    assert float(_state(hass, "sensor.ivarna103_precipitation_last_24_hours")) == 1.6
    assert await refresh("00:38:00", 2280, whole) == []


@pytest.mark.parametrize(
    ("status", "retried"),
    [(500, True), (204, False)],
)
async def test_failed_history_is_retried_after_an_hour(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
    status: int,
    retried: bool,
) -> None:
    """An outage is tried again in an hour; "no data" is an answer."""
    mock_api(aioclient_mock, skip=(HISTORY_URL,))
    aioclient_mock.get(HISTORY_URL, status=status)
    await setup_entry(hass, config_entry)
    observations = config_entry.runtime_data.observations
    assert _history_calls(aioclient_mock) == ["20261129"]
    after_204 = _state(hass, "sensor.ivarna103_precipitation_last_24_hours")
    assert (after_204 == "unknown") is retried

    mock_api(aioclient_mock)
    await observations.async_refresh()
    assert _history_calls(aioclient_mock) == []

    freezer.tick(3601)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _history_calls(aioclient_mock) == (["20261129"] if retried else [])
    # Either way the 24-hour rain is known now: after the retry from the
    # history, and for a station that did not report yesterday it is today's
    state = _state(hass, "sensor.ivarna103_precipitation_last_24_hours")
    assert state != "unknown"


async def test_buffers_are_refilled_when_the_own_station_returns(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Back from a fallback station, rain in the last hour is there at once."""
    today = _history(
        "2026-11-30",
        NOW,
        [
            ("18:08:31", -3600, {"precipTotal": 0.4}),
            ("18:38:31", -1800, {"precipTotal": 1.0}),
        ],
    )
    current = load_fixture("current.json")
    current["observations"][0]["metric"]["precipTotal"] = 1.4
    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, current=current, today=today, near=_near_now())
    await setup_entry(hass, entry)
    observations = entry.runtime_data.observations
    assert float(_state(hass, "sensor.ivarna103_precipitation_last_hour")) == 1.0

    await _silence_own(aioclient_mock)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_active_station") == OTHER
    assert _state(hass, "sensor.ivarna103_precipitation_last_hour") == "unknown"

    mock_api(aioclient_mock, current=current, today=today)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_active_station") == OWN
    assert float(_state(hass, "sensor.ivarna103_precipitation_last_hour")) == 1.0


async def test_fallback_with_live_nearby_list(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The captured list, stale updateTimeUtc and all, still finds a station."""
    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, near=_near_now())
    await setup_entry(hass, entry)
    observations = entry.runtime_data.observations

    await _silence_own(aioclient_mock)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_active_station") == OTHER


async def test_working_fallback_is_asked_first(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Once a neighbour works, the silent ones before it are not asked again."""
    near = _near_now()
    second = near["location"]["stationId"][2]
    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, near=near)
    await setup_entry(hass, entry)
    observations = entry.runtime_data.observations

    def silence() -> None:
        mock_api(aioclient_mock, skip=(CURRENT_URL,), near=near)
        aioclient_mock.get(f"{CURRENT_URL}?stationId={OWN}", status=204)
        aioclient_mock.get(f"{CURRENT_URL}?stationId={OTHER}", status=204)
        other = _other_station()
        other["observations"][0]["stationID"] = second
        aioclient_mock.get(f"{CURRENT_URL}?stationId={second}", json=other)

    silence()
    await observations.async_refresh()
    assert observations.active_station == second

    silence()
    await observations.async_refresh()
    asked = [
        c[1].query["stationId"]
        for c in aioclient_mock.mock_calls
        if "observations/current" in str(c[1])
    ]
    assert asked == [OWN, second]


async def test_rain_today_is_unavailable_on_a_fallback_station(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Another station's total must not enter this one's rain statistics."""
    entry = _fallback_entry(config_entry)
    mock_api(aioclient_mock, near=_near_now())
    await setup_entry(hass, entry)
    observations = entry.runtime_data.observations

    await _silence_own(aioclient_mock)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_temperature") == "4.2"
    assert _state(hass, "sensor.ivarna103_precipitation_today") == "unavailable"

    mock_api(aioclient_mock)
    await observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_precipitation_today") != "unavailable"


async def test_silent_since_comes_from_the_history(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A station silent at startup is silent since its last record, not since now."""
    today = _history("2026-11-30", NOW, [("17:30:00", -5900, {"precipTotal": 0.0})])
    mock_api(aioclient_mock, skip=(CURRENT_URL,), today=today)
    aioclient_mock.get(CURRENT_URL, status=204)
    await setup_entry(hass, config_entry)

    observations = config_entry.runtime_data.observations
    assert observations.silent_since == dt_util.utc_from_timestamp(NOW - 5900)
    # Over an hour already: the repair issue is up at once
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"station_offline_{OWN.lower()}")


async def test_removing_the_entry_clears_the_repair_issue(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """No notice about a station that is no longer set up."""
    today = _history("2026-11-30", NOW, [("17:30:00", -5900, {"precipTotal": 0.0})])
    mock_api(aioclient_mock, skip=(CURRENT_URL,), today=today)
    aioclient_mock.get(CURRENT_URL, status=204)
    await setup_entry(hass, config_entry)
    issue_id = f"station_offline_{OWN.lower()}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id)

    assert await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_rain_this_month(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """The earlier days of the month from their history, plus today."""
    month = load_fixture("live/history_daily_month.json")
    earlier = sum(day["metric"]["precipTotal"] for day in month["observations"])
    current = load_fixture("current.json")
    current["observations"][0]["metric"]["precipTotal"] = 1.2
    mock_api(aioclient_mock, current=current)
    await setup_entry(hass, config_entry)

    state = hass.states.get("sensor.ivarna103_precipitation_this_month")
    assert float(state.state) == pytest.approx(earlier + 1.2, abs=0.01)
    assert state.attributes["state_class"] == "total_increasing"
    call = next(c for c in aioclient_mock.mock_calls if "history/daily" in str(c[1]))
    assert call[1].query["startDate"] == "20261101"
    assert call[1].query["endDate"] == "20261129"


async def test_rain_this_month_on_the_first(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """On the first of the month there is no earlier day to read."""
    freezer.move_to("2026-11-30 22:30:00+00:00")  # 00:30 on 1 December in Varna
    current = load_fixture("current.json")
    record = current["observations"][0]
    record["obsTimeLocal"] = "2026-12-01 00:30:00"
    record["epoch"] = NOW + 5 * 3600
    record["metric"]["precipTotal"] = 0.4
    today = _history(
        "2026-12-01", NOW + 5 * 3600, [("00:25:00", -300, {"precipTotal": 0.3})]
    )
    mock_api(aioclient_mock, current=current, today=today)
    await setup_entry(hass, config_entry)

    assert _state(hass, "sensor.ivarna103_precipitation_this_month") == "0.4"
    assert not [c for c in aioclient_mock.mock_calls if "history/daily" in str(c[1])]


async def test_rain_this_month_waits_for_the_history(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer,
) -> None:
    """Without the month's history the sensor is unknown, then retried."""
    from tests.conftest import HISTORY_DAILY_URL

    mock_api(aioclient_mock, skip=(HISTORY_DAILY_URL,))
    aioclient_mock.get(HISTORY_DAILY_URL, status=500)
    await setup_entry(hass, config_entry)
    assert _state(hass, "sensor.ivarna103_precipitation_this_month") == "unknown"

    mock_api(aioclient_mock)
    freezer.tick(3601)
    await config_entry.runtime_data.observations.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.ivarna103_precipitation_this_month") != "unknown"

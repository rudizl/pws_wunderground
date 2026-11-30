"""Data coordinators: station observations, daily summaries and the forecast.

The three have different refresh needs and fail independently, so each has
its own coordinator.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_LANGUAGE, CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    NearbyStation,
    WundergroundAuthError,
    WundergroundClient,
    WundergroundError,
    WundergroundNoDataError,
)
from .condition import (
    SkyTracker,
    SolarCalibration,
    clear_sky_ratio,
    foggy,
    sun_elevation,
)
from .const import (
    CALIBRATION_MAX_CLOUD_COVER,
    CONF_FALLBACK_STATION,
    CONF_STATION_ID,
    DEFAULT_LANGUAGE,
    DOMAIN,
    FOG_HOLD,
    FORECAST_GRACE,
    FORECAST_INTERVAL,
    FORECAST_RETRY_INTERVAL,
    NEARBY_MAX_AGE,
    NEARBY_TRIES,
    OBSERVATION_INTERVAL,
    OFFLINE_ISSUE_AFTER,
    SUMMARY_INTERVAL,
    YESTERDAY_RETRY,
    YESTERDAY_SETTLED_AT,
)
from .forecast import Forecast
from .station import (
    PressureSeries,
    RainSeries,
    pressure_trend,
    rain_last_24h,
    record_day,
    record_epoch,
    record_pressure,
    record_rain_total,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
CALIBRATION_SAVE_DELAY = 600

type PwsConfigEntry = ConfigEntry[PwsData]


@dataclass(slots=True)
class PwsData:
    """What a config entry keeps while it is loaded."""

    observations: ObservationCoordinator
    summaries: SummaryCoordinator
    forecast: ForecastCoordinator


def calibration_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store of the radiation sensor's calibration."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.solar_calibration")


class PwsCoordinator[DataT](DataUpdateCoordinator[DataT]):
    """Shared base: the client, the station and the error mapping."""

    config_entry: PwsConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PwsConfigEntry,
        client: WundergroundClient,
        *,
        name: str,
        update_interval: timedelta,
    ) -> None:
        """Set up the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {name}",
            update_interval=update_interval,
        )
        self.client = client
        self.station_id: str = entry.data[CONF_STATION_ID]

    @property
    def metric(self) -> bool:
        """Whether values are in metric units."""
        return self.client.metric

    @property
    def ready(self) -> bool:
        """Whether the data can be shown as current."""
        return self.last_update_success

    async def _async_update_data(self) -> DataT:
        try:
            return await self._async_fetch()
        except WundergroundAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except WundergroundError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_fetch(self) -> DataT:
        raise NotImplementedError


class ObservationCoordinator(PwsCoordinator[dict[str, Any]]):
    """The station's latest observation.

    Besides the snapshot it keeps what needs the snapshots before it: rain in
    the last hour and day, the pressure tendency, the smoothed sky class and
    the calibration of the radiation sensor. With the fallback option on it
    reads the nearest working station while its own is silent.
    """

    def __init__(
        self, hass: HomeAssistant, entry: PwsConfigEntry, client: WundergroundClient
    ) -> None:
        """Set up the coordinator."""
        super().__init__(
            hass,
            entry,
            client,
            name="observations",
            update_interval=OBSERVATION_INTERVAL,
        )
        self.rain = RainSeries()
        self.pressure = PressureSeries()
        self.sky = SkyTracker()
        # The same median, before calibration: what the calibration learns
        self._raw_sky = SkyTracker()
        self.calibration = SolarCalibration()
        self._calibration_dirty = False
        self._foggy_since: int | None = None
        self.active_station = self.station_id
        self.fallback_distance_km: float | None = None
        self.last_report: datetime | None = None
        self.silent_since: datetime | None = None
        self._fallback: bool = entry.options.get(CONF_FALLBACK_STATION, False)
        self._location: tuple[float, float] | None = None
        if CONF_LATITUDE in entry.data and CONF_LONGITUDE in entry.data:
            self._location = (entry.data[CONF_LATITUDE], entry.data[CONF_LONGITUDE])
        self._nearby: list[NearbyStation] = []
        self._nearby_read: datetime | None = None
        self._yesterday: list[dict[str, Any]] = []
        self._yesterday_known = False
        # Rain of each earlier day of the running month, from its daily history
        self._month: list[float] | None = None
        self._yesterday_for: str | None = None
        self._yesterday_settled = False
        self._yesterday_retry: datetime | None = None
        self._store = calibration_store(hass, entry.entry_id)
        # Set by the setup: the forecast tells which days are clear
        self.forecast: ForecastCoordinator | None = None

    # Startup -----------------------------------------------------------------

    async def async_prepare(self) -> None:
        """Load the calibration and fill the buffers from today's history.

        Call once, before the first refresh.
        """
        if stored := await self._store.async_load():
            self.calibration = SolarCalibration(stored.get("daily_max"))
        try:
            await self._async_seed()
        except WundergroundAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err

    async def _async_seed(self) -> None:
        """Fill the rain and pressure buffers from the own station's history.

        Without it the derived values start empty and take an hour (rain) or
        three (pressure) to appear. A failure only means they do start that
        way.
        """
        try:
            today = await self.client.async_today(self.station_id)
        except WundergroundAuthError:
            raise
        except WundergroundError as err:
            _LOGGER.debug("No history to start from: %s", err)
            return
        if today:
            await self._async_load_yesterday(today[-1])
            if self.last_report is None and (epoch := record_epoch(today[-1])):
                # The last report before the start, for "silent since"
                self.last_report = dt_util.utc_from_timestamp(epoch)
        for record in sorted(
            [*self._yesterday, *today], key=lambda r: record_epoch(r) or 0
        ):
            self._remember_totals(record)

    # Refresh -----------------------------------------------------------------

    async def _async_fetch(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        try:
            record = await self.client.async_current(self.station_id)
        except WundergroundNoDataError as err:
            # The API is there and has nothing from the station. A network
            # or server problem is not the station's silence and is left to
            # the next refresh.
            if self.silent_since is None:
                self.silent_since = self.last_report or now
            self._update_offline_issue(now)
            if not self._fallback:
                raise
            record = await self._async_read_fallback(err)
        else:
            epoch = record_epoch(record)
            self.last_report = (
                dt_util.utc_from_timestamp(epoch) if epoch is not None else now
            )
            self.silent_since = None
            self._update_offline_issue(now)
            if self._use_station(self.station_id, None):
                # Back from a fallback station: the own history is there again
                await self._async_seed()
            if record.get("lat") is not None and record.get("lon") is not None:
                self._location = (record["lat"], record["lon"])

        self._remember(record)
        await self._async_load_yesterday(record)
        return record

    def _use_station(self, station_id: str, distance_km: float | None) -> bool:
        """Switch the source; return whether it changed.

        One station's buffers say nothing about another's, so they start over.
        """
        changed = station_id != self.active_station
        if changed:
            _LOGGER.info("Reading weather station %s", station_id)
            self.rain.clear()
            self.pressure.clear()
            self.sky.reset()
            self._raw_sky.reset()
            self._foggy_since = None
        self.active_station = station_id
        self.fallback_distance_km = distance_km
        return changed

    def _remember_totals(self, record: dict[str, Any]) -> int | None:
        """Add a record to the rain and pressure buffers; return its epoch."""
        epoch = record_epoch(record)
        if epoch is None:
            return None
        if (total := record_rain_total(record)) is not None:
            self.rain.add(epoch, total, record_day(record))
        if (pressure := record_pressure(record)) is not None:
            self.pressure.add(epoch, pressure)
        return epoch

    def _remember(self, record: dict[str, Any]) -> None:
        epoch = self._remember_totals(record)
        lat, lon = record.get("lat"), record.get("lon")
        if epoch is None or lat is None or lon is None:
            return
        when = dt_util.utc_from_timestamp(epoch)
        elevation = sun_elevation(lat, lon, when)
        ratio = clear_sky_ratio(record.get("solarRadiation"), elevation)
        if self.reading_own_station:
            # Only the own sensor is calibrated; another station's is not
            self._raw_sky.add(epoch, ratio)
            smoothed = self._raw_sky.ratio
            if (
                smoothed is not None
                and self._clear_forecast
                and self.calibration.add(
                    dt_util.as_local(when).date(), smoothed, elevation
                )
            ):
                self._calibration_dirty = True
                self._store.async_delay_save(
                    self._calibration_data, CALIBRATION_SAVE_DELAY
                )
            ratio = self.calibration.apply(ratio)
        self.sky.add(epoch, ratio)
        self._track_fog(record, epoch)

    @property
    def _clear_forecast(self) -> bool:
        """Whether the forecast lets the calibration learn now.

        Only from days with little cloud in the forecast; when there is no
        forecast, the median and the percentile have to do.
        """
        forecast = self.forecast
        if forecast is None or not forecast.ready or forecast.data is None:
            return True
        cover = forecast.data.current("cloudCover")
        return not isinstance(cover, int) or cover <= CALIBRATION_MAX_CLOUD_COVER

    def _track_fog(self, record: dict[str, Any], epoch: int) -> None:
        """Note since when the air has been saturated and calm."""
        temp, dew, wind = (
            record.get("temp"),
            record.get("dewpt"),
            record.get("windSpeed"),
        )
        if not self.metric:
            temp = None if temp is None else (temp - 32) * 5 / 9
            dew = None if dew is None else (dew - 32) * 5 / 9
            wind = None if wind is None else wind * 1.609344
        if foggy(temp, dew, wind, self.sky.ratio):
            if self._foggy_since is None:
                self._foggy_since = epoch
        else:
            self._foggy_since = None

    def _calibration_data(self) -> dict[str, Any]:
        self._calibration_dirty = False
        return self.calibration.as_dict()

    async def async_shutdown(self) -> None:
        """Save a pending calibration now, before the entry goes away."""
        if self._calibration_dirty:
            await self._store.async_save(self._calibration_data())
        await super().async_shutdown()

    # Fallback station --------------------------------------------------------

    async def _async_read_fallback(
        self, own_error: WundergroundError
    ) -> dict[str, Any]:
        """Read the nearest working station instead of the silent own one."""
        await self._async_load_nearby()
        candidates = self._nearby_candidates()
        # The station read last time first: it is most likely still there,
        # and the silent ones before it need not be asked again every time
        candidates.sort(key=lambda station: station.station_id != self.active_station)
        for station in candidates:
            try:
                record = await self.client.async_current(station.station_id)
            except WundergroundAuthError:
                raise
            except WundergroundError:
                continue
            self._use_station(station.station_id, station.distance_km)
            return record
        raise own_error

    async def _async_load_nearby(self) -> None:
        """Read the stations around this one, once a day."""
        now = dt_util.utcnow()
        if self._nearby_read and now - self._nearby_read < NEARBY_MAX_AGE:
            return
        if self._location is None:
            return
        try:
            self._nearby = await self.client.async_nearby_stations(*self._location)
        except WundergroundAuthError:
            raise
        except WundergroundError as err:
            _LOGGER.debug("Nearby stations not available: %s", err)
            return
        self._nearby_read = now

    def _nearby_candidates(self) -> list[NearbyStation]:
        """Other stations that passed quality control, nearest first.

        Whether one is reporting shows in its answer: a station silent for
        an hour answers "no data" and the next one is tried.
        """
        return [
            station
            for station in self._nearby
            if station.station_id != self.station_id and station.qc_passed
        ][:NEARBY_TRIES]

    # Offline repair ----------------------------------------------------------

    def _update_offline_issue(self, now: datetime) -> None:
        """Raise a repair issue after an hour of silence, clear it after."""
        issue_id = f"station_offline_{self.station_id.lower()}"
        silent = self.silent_since
        if silent is None or now - silent < OFFLINE_ISSUE_AFTER:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="station_offline",
            translation_placeholders={
                "station": self.station_id,
                "since": dt_util.as_local(silent).strftime("%Y-%m-%d %H:%M"),
            },
        )

    # Yesterday's history -----------------------------------------------------

    async def _async_load_yesterday(self, record: dict[str, Any]) -> None:
        """Read the own station's history: yesterday's records and the month.

        Yesterday's 5-minute records give the rain of the last 24 hours, one
        summary per earlier day of the month the rain of the month. Both
        are read once a day, and once more half an hour into the day: right
        after midnight the history can lack the last minutes of the day
        before. A failed read is tried again an hour later. `record` is the
        latest observation; it tells the station's local date and time.
        """
        stamp = record.get("obsTimeLocal")
        if not isinstance(stamp, str) or len(stamp) < 16:
            return
        today, settled = stamp[:10], stamp[11:16] >= YESTERDAY_SETTLED_AT
        if self._yesterday_for == today and (self._yesterday_settled or not settled):
            return
        now = dt_util.utcnow()
        if self._yesterday_retry is not None and now < self._yesterday_retry:
            return
        try:
            day = date.fromisoformat(today) - timedelta(days=1)
            records = await self.client.async_history(self.station_id, day)
        except WundergroundAuthError:
            raise
        except WundergroundNoDataError:
            records = []  # the station did not report that day
        except (WundergroundError, ValueError) as err:
            _LOGGER.debug("Yesterday's history not available: %s", err)
            self._yesterday_retry = now + YESTERDAY_RETRY
            self._yesterday_known = False
            return
        self._yesterday = records
        self._yesterday_known = True
        if not await self._async_load_month(day):
            self._yesterday_retry = now + YESTERDAY_RETRY
            return
        self._yesterday_for, self._yesterday_settled = today, settled
        self._yesterday_retry = None

    async def _async_load_month(self, yesterday: date) -> bool:
        """Read the rain of each earlier day of the month; False on failure."""
        first = (yesterday + timedelta(days=1)).replace(day=1)
        if yesterday < first:
            self._month = []  # the first of the month: no earlier day
            return True
        try:
            days = await self.client.async_daily_history(
                self.station_id, first, yesterday
            )
        except WundergroundAuthError:
            raise
        except WundergroundNoDataError:
            days = []  # no report this month before today
        except WundergroundError as err:
            _LOGGER.debug("The month's history not available: %s", err)
            self._month = None
            return False
        self._month = [
            total for day in days if (total := record_rain_total(day)) is not None
        ]
        return True

    # What the entities read --------------------------------------------------

    @property
    def reading_own_station(self) -> bool:
        """Whether the data comes from the configured station."""
        return self.active_station == self.station_id

    @property
    def fog_held(self) -> bool:
        """Whether the air has been saturated and calm long enough for fog."""
        record = self.data or {}
        epoch = record_epoch(record)
        if self._foggy_since is None or epoch is None:
            return False
        return epoch - self._foggy_since >= FOG_HOLD.total_seconds()

    @property
    def station_offline(self) -> bool:
        """Whether the API had no observation from the configured station."""
        return self.silent_since is not None

    @property
    def location(self) -> tuple[float, float] | None:
        """Latitude and longitude of the configured station."""
        return self._location

    @property
    def rain_last_hour(self) -> float | None:
        """Rain over the last 60 minutes."""
        return self.rain.last_hour

    @property
    def rain_last_24h(self) -> float | None:
        """Rain over the last 24 hours (own station only)."""
        record = self.data
        if not record or not self.reading_own_station:
            return None
        try:
            now_local = datetime.fromisoformat(record["obsTimeLocal"])
        except (KeyError, TypeError, ValueError):
            return None
        today = record_rain_total(record)
        if self._yesterday_known and not self._yesterday:
            return today  # the station did not report yesterday
        return rain_last_24h(today, self._yesterday, now_local)

    @property
    def rain_this_month(self) -> float | None:
        """Rain since the first of the month (own station only)."""
        record = self.data
        if not record or not self.reading_own_station or self._month is None:
            return None
        today = record_rain_total(record)
        if today is None:
            return None
        return round(sum(self._month) + today, 2)

    @property
    def pressure_change(self) -> float | None:
        """Pressure change over the last 3 hours."""
        return self.pressure.change_3h

    @property
    def pressure_trend(self) -> str | None:
        """Tendency class of the 3-hour pressure change."""
        return pressure_trend(self.pressure.change_3h, self.metric)

    @property
    def sun_elevation(self) -> float | None:
        """Sun elevation at the time and place of the latest observation."""
        record = self.data or {}
        epoch = record_epoch(record)
        lat, lon = record.get("lat"), record.get("lon")
        if epoch is None or lat is None or lon is None:
            return None
        return sun_elevation(lat, lon, dt_util.utc_from_timestamp(epoch))

    def value(self, field: str) -> Any:
        """Return a field of the latest observation."""
        return (self.data or {}).get(field)

    def number(self, field: str) -> float | None:
        """Return a numeric field of the latest observation."""
        value = self.value(field)
        return value if isinstance(value, (int, float)) else None


class SummaryCoordinator(PwsCoordinator[list[dict[str, Any]]]):
    """Daily summaries of the station for the last 7 days, today included."""

    def __init__(
        self, hass: HomeAssistant, entry: PwsConfigEntry, client: WundergroundClient
    ) -> None:
        """Set up the coordinator."""
        super().__init__(
            hass,
            entry,
            client,
            name="daily summaries",
            update_interval=SUMMARY_INTERVAL,
        )
        self._time_zone: tzinfo | None = None

    async def _async_fetch(self) -> list[dict[str, Any]]:
        summaries = await self.client.async_daily_summaries(self.station_id)
        summaries.sort(key=lambda record: record_epoch(record) or 0)
        # Each record names the station's time zone; "today" is a date there
        if summaries and (name := summaries[-1].get("tz")):
            self._time_zone = await dt_util.async_get_time_zone(name)
        return summaries

    def day(self, days_ago: int = 0) -> dict[str, Any] | None:
        """Return the summary of today (0), yesterday (1) and so on."""
        today = dt_util.now(self._time_zone or dt_util.DEFAULT_TIME_ZONE).date()
        wanted = (today - timedelta(days=days_ago)).isoformat()
        for record in self.data or []:
            if record_day(record) == wanted:
                return record
        return None

    def value(self, field: str, days_ago: int = 0) -> Any:
        """Return a field of a day's summary."""
        return (self.day(days_ago) or {}).get(field)


class ForecastCoordinator(PwsCoordinator[Forecast]):
    """The daily forecast for the station's location.

    A forecast does not go stale in half an hour, so one failed refresh does
    not take it away: the last one stays in use for FORECAST_GRACE after the
    last good refresh, while the refresh is retried at a faster pace.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PwsConfigEntry,
        client: WundergroundClient,
        observations: ObservationCoordinator,
    ) -> None:
        """Set up the coordinator."""
        super().__init__(
            hass, entry, client, name="forecast", update_interval=FORECAST_INTERVAL
        )
        self._observations = observations
        self._language: str = entry.options.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
        self._last_success: datetime | None = None
        self._grace_unsub: CALLBACK_TYPE | None = None

    async def _async_fetch(self) -> Forecast:
        location = self._observations.location
        if location is None:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="location_unknown"
            )
        try:
            raw = await self.client.async_forecast(*location, self._language)
        except WundergroundError:
            self.update_interval = FORECAST_RETRY_INTERVAL
            self._schedule_grace_end()
            raise
        self.update_interval = FORECAST_INTERVAL
        self._last_success = dt_util.utcnow()
        self._cancel_grace_end()
        return Forecast(raw)

    @property
    def ready(self) -> bool:
        """Whether there is a forecast that can still be shown."""
        if self.data is None or self._last_success is None:
            return False
        if self.last_update_success:
            return True
        return dt_util.utcnow() - self._last_success <= FORECAST_GRACE

    def _schedule_grace_end(self) -> None:
        """Tell the entities when the grace period is over.

        A coordinator does not call its listeners on a second failure in a
        row, so without this they would keep the old forecast until the API
        is back.
        """
        if self._grace_unsub is not None or self._last_success is None:
            return

        @callback
        def grace_over(_now: datetime) -> None:
            self._grace_unsub = None
            self.async_update_listeners()

        self._grace_unsub = async_track_point_in_utc_time(
            self.hass,
            grace_over,
            self._last_success + FORECAST_GRACE + timedelta(seconds=1),
        )

    def _cancel_grace_end(self) -> None:
        if self._grace_unsub is not None:
            self._grace_unsub()
            self._grace_unsub = None

    async def async_shutdown(self) -> None:
        """Cancel the grace timer with the coordinator."""
        self._cancel_grace_end()
        await super().async_shutdown()

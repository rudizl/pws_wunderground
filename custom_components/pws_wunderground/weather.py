"""Weather entity: current values from the station, the forecast from TWC."""

from __future__ import annotations

from typing import Any

from homeassistant.components.weather import (
    Forecast as WeatherForecast,
    WeatherEntity,
)
from homeassistant.components.weather.const import WeatherEntityFeature
from homeassistant.const import (
    Platform,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import SpeedConverter, TemperatureConverter

from .comfort import feels_like
from .condition import station_condition
from .const import CONF_CALENDAR_DAY_TEMPERATURE
from .coordinator import ForecastCoordinator, ObservationCoordinator, PwsConfigEntry
from .entity import PwsEntity
from .forecast import Forecast

# Coordinator-based: no polling of their own, no limit on parallel updates
PARALLEL_UPDATES = 0

# The API gives a wind chill at and below this temperature and a heat index
# at and above the other; in between neither applies. (°C, °F)
WIND_CHILL_MAX = (16.1, 61.0)
HEAT_INDEX_MIN = (21.1, 70.0)

HALF_DAY_SECONDS = 12 * 3600
MM_PER_INCH = 25.4


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PwsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the weather entity of a station."""
    data = entry.runtime_data
    async_add_entities(
        [
            PwsWeather(
                data.observations,
                data.forecast,
                calendar_day=entry.options.get(CONF_CALENDAR_DAY_TEMPERATURE, False),
            )
        ]
    )


class PwsWeather(PwsEntity[ObservationCoordinator], WeatherEntity):
    """The station as a weather entity.

    Availability follows the station. The forecast coordinator is a second
    source of updates.
    """

    _attr_name = None
    _attr_supported_features = (
        WeatherEntityFeature.FORECAST_DAILY | WeatherEntityFeature.FORECAST_TWICE_DAILY
    )

    def __init__(
        self,
        coordinator: ObservationCoordinator,
        forecast: ForecastCoordinator,
        *,
        calendar_day: bool,
    ) -> None:
        """Set up the entity."""
        super().__init__(coordinator, Platform.WEATHER, Platform.WEATHER, None)
        self._forecast_coordinator = forecast
        self._calendar_day = calendar_day
        metric = coordinator.metric
        self._attr_native_temperature_unit = (
            UnitOfTemperature.CELSIUS if metric else UnitOfTemperature.FAHRENHEIT
        )
        self._attr_native_pressure_unit = (
            UnitOfPressure.HPA if metric else UnitOfPressure.INHG
        )
        self._attr_native_wind_speed_unit = (
            UnitOfSpeed.KILOMETERS_PER_HOUR if metric else UnitOfSpeed.MILES_PER_HOUR
        )
        self._attr_native_precipitation_unit = (
            UnitOfPrecipitationDepth.MILLIMETERS
            if metric
            else UnitOfPrecipitationDepth.INCHES
        )

    async def async_added_to_hass(self) -> None:
        """Also follow the forecast coordinator."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._forecast_coordinator.async_add_listener(self._handle_forecast_update)
        )

    @callback
    def _handle_forecast_update(self) -> None:
        self.async_write_ha_state()
        self.hass.async_create_task(
            self.async_update_listeners(("daily", "twice_daily"))
        )

    @property
    def _forecast(self) -> Forecast | None:
        """The forecast, while there is one that can be shown."""
        coordinator = self._forecast_coordinator
        return coordinator.data if coordinator.ready else None

    # Current values ----------------------------------------------------------

    @property
    def native_temperature(self) -> float | None:
        """Return the temperature."""
        return self.coordinator.number("temp")

    @property
    def native_dew_point(self) -> float | None:
        """Return the dew point."""
        return self.coordinator.number("dewpt")

    @property
    def native_apparent_temperature(self) -> float | None:
        """Return the wind chill or the heat index, where one applies."""
        number = self.coordinator.number
        temperature = number("temp")
        if temperature is None:
            return None
        unit = 0 if self.coordinator.metric else 1
        wind_chill, heat_index = number("windChill"), number("heatIndex")
        if temperature <= WIND_CHILL_MAX[unit] and wind_chill is not None:
            return wind_chill
        if temperature >= HEAT_INDEX_MIN[unit] and heat_index is not None:
            return heat_index
        return temperature

    @property
    def humidity(self) -> float | None:
        """Return the relative humidity."""
        return self.coordinator.number("humidity")

    @property
    def native_pressure(self) -> float | None:
        """Return the pressure."""
        return self.coordinator.number("pressure")

    @property
    def native_wind_speed(self) -> float | None:
        """Return the wind speed."""
        return self.coordinator.number("windSpeed")

    @property
    def native_wind_gust_speed(self) -> float | None:
        """Return the wind gust speed."""
        return self.coordinator.number("windGust")

    @property
    def wind_bearing(self) -> float | None:
        """Return the wind direction in degrees."""
        return self.coordinator.number("winddir")

    @property
    def uv_index(self) -> float | None:
        """Return the UV index."""
        return self.coordinator.number("uv")

    @property
    def cloud_coverage(self) -> int | None:
        """Return the forecast cloud cover of the running period.

        The station does not measure it.
        """
        forecast = self._forecast
        cover = None if forecast is None else forecast.current("cloudCover")
        return cover if isinstance(cover, int) else None

    @property
    def condition(self) -> str | None:
        """Return the condition, from the station where it can tell."""
        observations = self.coordinator
        number = observations.number
        rate, temperature = number("precipRate"), number("temp")
        dew_point, wind = number("dewpt"), number("windSpeed")
        if not observations.metric:
            if rate is not None:
                rate *= MM_PER_INCH
            if temperature is not None:
                temperature = _celsius(temperature)
            if dew_point is not None:
                dew_point = _celsius(dew_point)
            if wind is not None:
                wind = SpeedConverter.convert(
                    wind, UnitOfSpeed.MILES_PER_HOUR, UnitOfSpeed.KILOMETERS_PER_HOUR
                )

        forecast = self._forecast
        return station_condition(
            precip_rate_mm_h=rate,
            temp_c=temperature,
            humidity=number("humidity"),
            # Fog only once the air has stayed saturated a while
            dewpoint_c=dew_point if observations.fog_held else None,
            wind_kmh=wind,
            # The sun where and when the station observed, not "now"
            elevation_deg=observations.sun_elevation,
            ratio=observations.sky.ratio,
            sky=observations.sky.sky,
            forecast_condition=(
                None
                if forecast is None
                else forecast.condition(forecast.current_period)
            ),
            thunder_index=None
            if forecast is None
            else forecast.current("thunderIndex"),
        )

    # Forecast ----------------------------------------------------------------

    def _period(
        self, forecast: Forecast, period: int, start: float, **fields: Any
    ) -> WeatherForecast:
        """Return what the daily and twice-daily entries share."""
        bearing = forecast.daypart("windDirection", period)
        if bearing is None:
            bearing = forecast.daypart("windDirectionCardinal", period)
        entry: WeatherForecast = {
            "datetime": dt_util.utc_from_timestamp(start).isoformat(),
            "condition": forecast.condition(period),
            "precipitation_probability": forecast.daypart("precipChance", period),
            "humidity": forecast.daypart("relativeHumidity", period),
            "uv_index": forecast.daypart("uvIndex", period),
            "cloud_coverage": forecast.daypart("cloudCover", period),
            "wind_bearing": bearing,
            "native_wind_speed": forecast.daypart("windSpeed", period),
            "native_apparent_temperature": self._feels_like(forecast, period),
        }
        entry.update(fields)  # type: ignore[typeddict-item]
        return entry

    def _feels_like(self, forecast: Forecast, period: int) -> float | None:
        """Return how the period's temperature feels, from its wind and humidity.

        Computed here rather than taken from the API: for a day part the API
        gives the wind chill of its coldest hour, so a 5 °C day "felt like"
        -9 °C.
        """
        temperature = forecast.daypart("temperature", period)
        if not isinstance(temperature, (int, float)):
            return None
        wind = forecast.daypart("windSpeed", period)
        humidity = forecast.daypart("relativeHumidity", period)
        wind = wind if isinstance(wind, (int, float)) else None
        humidity = humidity if isinstance(humidity, (int, float)) else None
        if self.coordinator.metric:
            return round(feels_like(float(temperature), wind, humidity))
        felt = feels_like(
            _celsius(float(temperature)),
            None
            if wind is None
            else SpeedConverter.convert(
                wind, UnitOfSpeed.MILES_PER_HOUR, UnitOfSpeed.KILOMETERS_PER_HOUR
            ),
            humidity,
        )
        return round(
            TemperatureConverter.convert(
                felt, UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT
            )
        )

    async def async_forecast_daily(self) -> list[WeatherForecast] | None:
        """Return one entry per day.

        The condition, wind and so on are those of the day part, or of the
        night for today once the day part is over.
        """
        forecast = self._forecast
        if forecast is None:
            return None
        if self._calendar_day:
            high, low = "calendarDayTemperatureMax", "calendarDayTemperatureMin"
        else:
            high, low = "temperatureMax", "temperatureMin"

        entries = []
        for day in range(forecast.days):
            start = forecast.daily("validTimeUtc", day)
            if start is None:
                continue
            period = day * 2
            if forecast.daypart("iconCode", period) is None:
                period += 1
            # The 24-hour total: the day part alone misses the night's rain
            rain = forecast.daily("qpf", day)
            if rain is None:
                rain = forecast.daypart("qpf", period)
            # After 3 pm today's temperatureMax is null, the calendar-day
            # maximum is not
            warmest = forecast.daily(high, day)
            if warmest is None:
                warmest = forecast.daily("calendarDayTemperatureMax", day)
            entries.append(
                self._period(
                    forecast,
                    period,
                    start,
                    native_temperature=warmest,
                    native_templow=forecast.daily(low, day),
                    native_precipitation=rain,
                )
            )
        return entries

    async def async_forecast_twice_daily(self) -> list[WeatherForecast] | None:
        """Return one entry per 12-hour period, as the API gives them."""
        forecast = self._forecast
        if forecast is None:
            return None
        entries = []
        for period in range(forecast.days * 2):
            start = forecast.daily("validTimeUtc", period // 2)
            if start is None or forecast.daypart("iconCode", period) is None:
                continue  # the second is today's day part after 3 pm
            night = bool(period % 2)
            day_or_night = forecast.daypart("dayOrNight", period)
            entries.append(
                self._period(
                    forecast,
                    period,
                    # A day starts at 7 am local time, its night at 7 pm
                    start + (HALF_DAY_SECONDS if night else 0),
                    is_daytime=(
                        not night if day_or_night is None else day_or_night == "D"
                    ),
                    native_temperature=forecast.daypart("temperature", period),
                    native_precipitation=forecast.daypart("qpf", period),
                )
            )
        return entries


def _celsius(fahrenheit: float) -> float:
    return TemperatureConverter.convert(
        fahrenheit, UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.CELSIUS
    )

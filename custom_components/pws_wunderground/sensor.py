"""Sensors of a station: observations, daily summaries and the forecast."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    UV_INDEX,
    EntityCategory,
    Platform,
    UnitOfIrradiance,
    UnitOfLength,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfVolumetricFlux,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .const import FORECAST_SENSOR_DAYS
from .coordinator import (
    ForecastCoordinator,
    ObservationCoordinator,
    PwsConfigEntry,
    PwsCoordinator,
    SummaryCoordinator,
)
from .entity import PwsEntity
from .station import TREND_STATES

# Coordinator-based: no polling of their own, no limit on parallel updates
PARALLEL_UPDATES = 0

# (metric, imperial) units of what the API returns
type UnitPair = tuple[str, str]
TEMPERATURE: Final[UnitPair] = (UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT)
SPEED: Final[UnitPair] = (UnitOfSpeed.KILOMETERS_PER_HOUR, UnitOfSpeed.MILES_PER_HOUR)
RAIN: Final[UnitPair] = (
    UnitOfPrecipitationDepth.MILLIMETERS,
    UnitOfPrecipitationDepth.INCHES,
)
RAIN_RATE: Final[UnitPair] = (
    UnitOfVolumetricFlux.MILLIMETERS_PER_HOUR,
    UnitOfVolumetricFlux.INCHES_PER_HOUR,
)
PRESSURE: Final[UnitPair] = (UnitOfPressure.MBAR, UnitOfPressure.INHG)
# A change over 3 hours, in a unit that says so: no pressure device class,
# whose units cannot carry the period
PRESSURE_CHANGE: Final[UnitPair] = ("hPa/3h", "inHg/3h")
ALTITUDE: Final[UnitPair] = (UnitOfLength.METERS, UnitOfLength.FEET)
# The forecast gives snow in centimetres, not millimetres, in metric units
SNOW: Final[UnitPair] = (
    UnitOfPrecipitationDepth.CENTIMETERS,
    UnitOfPrecipitationDepth.INCHES,
)

QC_STATES: Final = {-1: "not_checked", 0: "suspect", 1: "passed"}
COMPASS_POINTS: Final = (
    "n", "nne", "ne", "ene", "e", "ese", "se", "sse",
    "s", "ssw", "sw", "wsw", "w", "wnw", "nw", "nnw",
)  # fmt: skip

type Value = StateType | datetime


@dataclass(frozen=True, kw_only=True)
class PwsSensorDescription(SensorEntityDescription):
    """A sensor that reads one value from its coordinator.

    `key` is also the translation key and the tail of the unique ID;
    `object_id` is the tail of the entity ID.
    """

    object_id: str
    value: Callable[[Any], Value]
    attributes: Callable[[Any], dict[str, Any]] | None = None
    units: UnitPair | None = None
    own_station_only: bool = False
    """Unavailable while a fallback station is read (its totals would mix
    into this station's long-term statistics)."""


@dataclass(frozen=True, kw_only=True)
class ForecastSensorDescription(SensorEntityDescription):
    """A forecast field that gets one sensor per day or per 12-hour period."""

    object_id: str
    field: str
    per_daypart: bool
    units: UnitPair | None = None


def compass_point(degrees: float | None) -> str | None:
    """Return the 16-point compass direction of a bearing."""
    if degrees is None:
        return None
    return COMPASS_POINTS[round(degrees / 22.5) % 16]


def _timestamp(epoch: float | None) -> datetime | None:
    return None if epoch is None else dt_util.utc_from_timestamp(epoch)


def _observed(field: str) -> Callable[[ObservationCoordinator], Value]:
    return lambda coordinator: coordinator.value(field)


def _summarized(field: str, days_ago: int = 0) -> Callable[[SummaryCoordinator], Value]:
    return lambda coordinator: coordinator.value(field, days_ago)


def _today(field: str) -> Callable[[ForecastCoordinator], Any]:
    return lambda coordinator: coordinator.data.daily(
        field, coordinator.data.today(dt_util.utcnow())
    )


def _current(field: str) -> Callable[[ForecastCoordinator], Value]:
    return lambda coordinator: coordinator.data.current(field)


def _current_period(coordinator: ForecastCoordinator) -> dict[str, Any]:
    return {"period": coordinator.data.current("daypartName")}


def _measurement(
    key: str,
    object_id: str,
    field: str,
    device_class: SensorDeviceClass | None,
    units: UnitPair | None = None,
    **kwargs: Any,
) -> PwsSensorDescription:
    """Describe a numeric reading of the latest observation."""
    return PwsSensorDescription(
        key=key,
        translation_key=key,
        object_id=object_id,
        device_class=device_class,
        state_class=kwargs.pop("state_class", SensorStateClass.MEASUREMENT),
        units=units,
        value=_observed(field),
        **kwargs,
    )


OBSERVATION_SENSORS: Final[tuple[PwsSensorDescription, ...]] = (
    _measurement(
        "temperature", "temperature", "temp", SensorDeviceClass.TEMPERATURE, TEMPERATURE
    ),
    _measurement(
        "dew_point", "dewpoint", "dewpt", SensorDeviceClass.TEMPERATURE, TEMPERATURE
    ),
    _measurement(
        "heat_index",
        "heat_index",
        "heatIndex",
        SensorDeviceClass.TEMPERATURE,
        TEMPERATURE,
    ),
    _measurement(
        "wind_chill",
        "wind_chill",
        "windChill",
        SensorDeviceClass.TEMPERATURE,
        TEMPERATURE,
    ),
    _measurement(
        "humidity",
        "relative_humidity",
        "humidity",
        SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
    ),
    _measurement(
        "pressure",
        "pressure",
        "pressure",
        SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        PRESSURE,
    ),
    _measurement(
        "wind_speed", "wind_speed", "windSpeed", SensorDeviceClass.WIND_SPEED, SPEED
    ),
    _measurement(
        "wind_gust", "wind_gust", "windGust", SensorDeviceClass.WIND_SPEED, SPEED
    ),
    _measurement(
        "wind_direction",
        "wind_direction_degrees",
        "winddir",
        SensorDeviceClass.WIND_DIRECTION,
        native_unit_of_measurement=DEGREE,
        state_class=SensorStateClass.MEASUREMENT_ANGLE,
    ),
    PwsSensorDescription(
        key="wind_direction_cardinal",
        translation_key="wind_direction_cardinal",
        object_id="wind_direction_cardinal",
        device_class=SensorDeviceClass.ENUM,
        options=list(COMPASS_POINTS),
        value=lambda coordinator: compass_point(coordinator.value("winddir")),
    ),
    _measurement(
        "precipitation_rate",
        "precipitation_rate",
        "precipRate",
        SensorDeviceClass.PRECIPITATION_INTENSITY,
        RAIN_RATE,
    ),
    _measurement(
        "precipitation_today",
        "precipitation_today",
        "precipTotal",
        SensorDeviceClass.PRECIPITATION,
        RAIN,
        state_class=SensorStateClass.TOTAL_INCREASING,
        own_station_only=True,
    ),
    PwsSensorDescription(
        key="precipitation_last_hour",
        translation_key="precipitation_last_hour",
        object_id="precipitation_last_hour",
        device_class=SensorDeviceClass.PRECIPITATION,
        state_class=SensorStateClass.MEASUREMENT,
        units=RAIN,
        value=lambda coordinator: coordinator.rain_last_hour,
    ),
    PwsSensorDescription(
        key="precipitation_this_month",
        translation_key="precipitation_this_month",
        object_id="precipitation_this_month",
        device_class=SensorDeviceClass.PRECIPITATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        units=RAIN,
        own_station_only=True,
        value=lambda coordinator: coordinator.rain_this_month,
    ),
    PwsSensorDescription(
        key="precipitation_last_24h",
        translation_key="precipitation_last_24h",
        object_id="precipitation_last_24_hours",
        device_class=SensorDeviceClass.PRECIPITATION,
        state_class=SensorStateClass.MEASUREMENT,
        units=RAIN,
        value=lambda coordinator: coordinator.rain_last_24h,
    ),
    PwsSensorDescription(
        key="pressure_change",
        translation_key="pressure_change",
        object_id="pressure_change_3_hours",
        state_class=SensorStateClass.MEASUREMENT,
        units=PRESSURE_CHANGE,
        value=lambda coordinator: coordinator.pressure_change,
    ),
    PwsSensorDescription(
        key="pressure_trend",
        translation_key="pressure_trend",
        object_id="pressure_trend",
        device_class=SensorDeviceClass.ENUM,
        options=list(TREND_STATES),
        value=lambda coordinator: coordinator.pressure_trend,
    ),
    _measurement(
        "solar_radiation",
        "solar_radiation",
        "solarRadiation",
        SensorDeviceClass.IRRADIANCE,
        native_unit_of_measurement=UnitOfIrradiance.WATTS_PER_SQUARE_METER,
    ),
    _measurement(
        "uv_index", "uv_index", "uv", None, native_unit_of_measurement=UV_INDEX
    ),
    _measurement(
        "elevation",
        "elevation",
        "elev",
        SensorDeviceClass.DISTANCE,
        ALTITUDE,
        state_class=None,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    PwsSensorDescription(
        key="observation_time",
        translation_key="observation_time",
        object_id="observation_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda coordinator: _timestamp(coordinator.value("epoch")),
    ),
    PwsSensorDescription(
        key="local_observation_time",
        translation_key="local_observation_time",
        object_id="local_observation_time",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_observed("obsTimeLocal"),
    ),
    PwsSensorDescription(
        key="quality_control",
        translation_key="quality_control",
        object_id="quality_control",
        device_class=SensorDeviceClass.ENUM,
        options=list(QC_STATES.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda coordinator: QC_STATES.get(coordinator.value("qcStatus")),
    ),
    PwsSensorDescription(
        key="neighborhood",
        translation_key="neighborhood",
        object_id="neighborhood",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_observed("neighborhood"),
    ),
    PwsSensorDescription(
        key="station_id",
        translation_key="station_id",
        object_id="station_id",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_observed("stationID"),
    ),
    PwsSensorDescription(
        key="active_station",
        translation_key="active_station",
        object_id="active_station",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda coordinator: coordinator.active_station,
        attributes=lambda coordinator: {
            "fallback": not coordinator.reading_own_station,
            "distance_km": coordinator.fallback_distance_km,
        },
    ),
    PwsSensorDescription(
        key="solar_calibration",
        translation_key="solar_calibration",
        object_id="solar_sensor_calibration",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda coordinator: (
            None
            if coordinator.calibration.factor is None
            else round(coordinator.calibration.factor, 3)
        ),
        attributes=lambda coordinator: {"days": len(coordinator.calibration.daily_max)},
    ),
)


def _extreme(
    key: str,
    field: str,
    device_class: SensorDeviceClass,
    units: UnitPair | None = None,
    **kwargs: Any,
) -> PwsSensorDescription:
    """Describe a highest or lowest value of the running day."""
    return PwsSensorDescription(
        key=key,
        translation_key=key,
        object_id=key,
        device_class=device_class,
        state_class=SensorStateClass.MEASUREMENT,
        units=units,
        value=_summarized(field),
        **kwargs,
    )


SUMMARY_SENSORS: Final[tuple[PwsSensorDescription, ...]] = (
    _extreme(
        "temperature_high_today", "tempHigh", SensorDeviceClass.TEMPERATURE, TEMPERATURE
    ),
    _extreme(
        "temperature_low_today", "tempLow", SensorDeviceClass.TEMPERATURE, TEMPERATURE
    ),
    _extreme(
        "wind_gust_high_today", "windgustHigh", SensorDeviceClass.WIND_SPEED, SPEED
    ),
    _extreme(
        "humidity_high_today",
        "humidityHigh",
        SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        entity_registry_enabled_default=False,
    ),
    _extreme(
        "humidity_low_today",
        "humidityLow",
        SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        entity_registry_enabled_default=False,
    ),
    _extreme(
        "pressure_high_today",
        "pressureMax",
        SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        PRESSURE,
        entity_registry_enabled_default=False,
    ),
    _extreme(
        "pressure_low_today",
        "pressureMin",
        SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        PRESSURE,
        entity_registry_enabled_default=False,
    ),
    _extreme(
        "solar_radiation_high_today",
        "solarRadiationHigh",
        SensorDeviceClass.IRRADIANCE,
        native_unit_of_measurement=UnitOfIrradiance.WATTS_PER_SQUARE_METER,
        entity_registry_enabled_default=False,
    ),
    PwsSensorDescription(
        key="uv_index_high_today",
        translation_key="uv_index_high_today",
        object_id="uv_index_high_today",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UV_INDEX,
        entity_registry_enabled_default=False,
        value=_summarized("uvHigh"),
    ),
    PwsSensorDescription(
        key="precipitation_yesterday",
        translation_key="precipitation_yesterday",
        object_id="precipitation_yesterday",
        device_class=SensorDeviceClass.PRECIPITATION,
        state_class=SensorStateClass.MEASUREMENT,
        units=RAIN,
        value=_summarized("precipTotal", days_ago=1),
    ),
)

# Read from the forecast, one sensor each. The "current" ones follow the
# running 12-hour period: today until 3 pm, then tonight.
FORECAST_SENSORS: Final[tuple[PwsSensorDescription, ...]] = (
    PwsSensorDescription(
        key="sunrise",
        translation_key="sunrise",
        object_id="sunrise",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda coordinator: _timestamp(_today("sunriseTimeUtc")(coordinator)),
    ),
    PwsSensorDescription(
        key="sunset",
        translation_key="sunset",
        object_id="sunset",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda coordinator: _timestamp(_today("sunsetTimeUtc")(coordinator)),
    ),
    PwsSensorDescription(
        key="moon_phase",
        translation_key="moon_phase",
        object_id="moon_phase",
        # The name of the phase comes from the API, in the forecast language
        value=_today("moonPhase"),
        attributes=lambda coordinator: {
            "code": _today("moonPhaseCode")(coordinator),
            "day": _today("moonPhaseDay")(coordinator),
            "moonrise": _today("moonriseTimeLocal")(coordinator),
            "moonset": _today("moonsetTimeLocal")(coordinator),
        },
    ),
    PwsSensorDescription(
        key="forecast_summary_current",
        translation_key="forecast_summary_current",
        object_id="forecast_summary_current",
        value=_current("narrative"),
        attributes=_current_period,
    ),
    PwsSensorDescription(
        key="forecast_temperature_current",
        translation_key="forecast_temperature_current",
        object_id="forecast_temperature_current",
        device_class=SensorDeviceClass.TEMPERATURE,
        units=TEMPERATURE,
        value=_current("temperature"),
        attributes=_current_period,
    ),
    PwsSensorDescription(
        key="precipitation_probability_current",
        translation_key="precipitation_probability_current",
        object_id="precipitation_probability_current",
        native_unit_of_measurement=PERCENTAGE,
        value=_current("precipChance"),
        attributes=_current_period,
    ),
    PwsSensorDescription(
        key="precipitation_amount_current",
        translation_key="precipitation_amount_current",
        object_id="precipitation_amount_current",
        device_class=SensorDeviceClass.PRECIPITATION,
        units=RAIN,
        value=_current("qpf"),
        attributes=_current_period,
    ),
)

# One sensor per day (24 hours) or per 12-hour period, off by default: the
# weather entity carries the same forecast
FORECAST_PERIOD_SENSORS: Final[tuple[ForecastSensorDescription, ...]] = (
    ForecastSensorDescription(
        key="weather_summary",
        translation_key="weather_summary",
        object_id="weather_summary",
        field="narrative",
        per_daypart=False,
    ),
    ForecastSensorDescription(
        key="snow_amount",
        translation_key="snow_amount",
        object_id="snow_amount",
        field="qpfSnow",
        per_daypart=False,
        device_class=SensorDeviceClass.PRECIPITATION,
        units=SNOW,
    ),
    ForecastSensorDescription(
        key="forecast_temperature",
        translation_key="forecast_temperature",
        object_id="forecast_temperature",
        field="temperature",
        per_daypart=True,
        device_class=SensorDeviceClass.TEMPERATURE,
        units=TEMPERATURE,
    ),
    ForecastSensorDescription(
        key="forecast_summary",
        translation_key="forecast_summary",
        object_id="forecast_summary",
        field="narrative",
        per_daypart=True,
    ),
    ForecastSensorDescription(
        key="average_wind",
        translation_key="average_wind",
        object_id="average_wind",
        field="windSpeed",
        per_daypart=True,
        device_class=SensorDeviceClass.WIND_SPEED,
        units=SPEED,
    ),
    ForecastSensorDescription(
        key="precipitation_amount",
        translation_key="precipitation_amount",
        object_id="precipitation_amount",
        field="qpf",
        per_daypart=True,
        device_class=SensorDeviceClass.PRECIPITATION,
        units=RAIN,
    ),
    ForecastSensorDescription(
        key="precipitation_probability",
        translation_key="precipitation_probability",
        object_id="precipitation_probability",
        field="precipChance",
        per_daypart=True,
        native_unit_of_measurement=PERCENTAGE,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PwsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of a station."""
    data = entry.runtime_data
    entities: list[SensorEntity] = [
        PwsSensor(coordinator, description)
        for coordinator, descriptions in (
            (data.observations, OBSERVATION_SENSORS),
            (data.summaries, SUMMARY_SENSORS),
            (data.forecast, FORECAST_SENSORS),
        )
        for description in descriptions
    ]
    entities.extend(
        ForecastPeriodSensor(data.forecast, description, index)
        for description in FORECAST_PERIOD_SENSORS
        for index in range(FORECAST_SENSOR_DAYS * (2 if description.per_daypart else 1))
    )
    async_add_entities(entities)


def _native_unit(
    description: PwsSensorDescription | ForecastSensorDescription, metric: bool
) -> str | None:
    if description.units is not None:
        return description.units[0 if metric else 1]
    return description.native_unit_of_measurement


class PwsSensor(PwsEntity[PwsCoordinator[Any]], SensorEntity):
    """A sensor that reads one value from its coordinator."""

    entity_description: PwsSensorDescription

    def __init__(
        self, coordinator: PwsCoordinator[Any], description: PwsSensorDescription
    ) -> None:
        """Set up the sensor."""
        super().__init__(
            coordinator, Platform.SENSOR, description.key, description.object_id
        )
        self.entity_description = description
        self._attr_native_unit_of_measurement = _native_unit(
            description, coordinator.metric
        )

    @property
    def available(self) -> bool:
        """Follow the coordinator, and the own station where it must."""
        if self.entity_description.own_station_only and not getattr(
            self.coordinator, "reading_own_station", True
        ):
            return False
        return super().available

    @property
    def native_value(self) -> Value:
        """Return the value, or None while the coordinator has no data."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return what the description adds to the state."""
        attributes = self.entity_description.attributes
        if attributes is None or self.coordinator.data is None:
            return None
        return attributes(self.coordinator)


class ForecastPeriodSensor(PwsEntity[ForecastCoordinator], SensorEntity):
    """A forecast field of one day or one 12-hour period.

    The entity ID tells which: "_2" is the day after tomorrow, "_0d" today's
    day part, "_0n" tonight. The name ends with what the API calls the
    period ("Tuesday night"), in the forecast language, so it moves on
    every day.
    """

    entity_description: ForecastSensorDescription
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: ForecastCoordinator,
        description: ForecastSensorDescription,
        index: int,
    ) -> None:
        """Set up the sensor for day or period `index`."""
        if description.per_daypart:
            tag = f"{index // 2}{'n' if index % 2 else 'd'}"
        else:
            tag = str(index)
        super().__init__(
            coordinator,
            Platform.SENSOR,
            f"{description.key}_{tag}",
            f"{description.object_id}_{tag}",
        )
        self.entity_description = description
        self._index = index
        self._attr_native_unit_of_measurement = _native_unit(
            description, coordinator.metric
        )

    @property
    def name(self) -> str:
        """Return the translated name with the name of the period in it.

        The translation holds a {period} placeholder. The period's name comes
        from the API and changes every day, so it is filled in here on each
        state write rather than once, as Home Assistant does for names.
        """
        template = None
        if self.platform_data is not None and (key := self._name_translation_key):
            template = self.platform_data.platform_translations.get(key)
        if template is None:
            return f"{self.entity_description.key} {self._period_name}"
        return template.replace("{period}", self._period_name)

    @property
    def _period_name(self) -> str:
        forecast = self.coordinator.data
        day = self._index // 2 if self.entity_description.per_daypart else self._index
        name = None
        if forecast is not None:
            if self.entity_description.per_daypart:
                name = forecast.daypart("daypartName", self._index)
            # Today's day part has no name after 3 pm; the weekday will do
            name = name or forecast.daily("dayOfWeek", day)
        return name or str(day)

    @property
    def native_value(self) -> StateType:
        """Return the forecast value."""
        forecast = self.coordinator.data
        if forecast is None:
            return None
        field = self.entity_description.field
        if self.entity_description.per_daypart:
            value = forecast.daypart(field, self._index)
        else:
            value = forecast.daily(field, self._index)
        if isinstance(value, str | int | float):
            return value
        return None

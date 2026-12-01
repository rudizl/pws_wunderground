"""Binary sensors: the station is not reporting, frost tonight, ice now."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (  # type: ignore[attr-defined,unused-ignore]
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory, Platform, UnitOfSpeed, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.unit_conversion import SpeedConverter, TemperatureConverter

from .coordinator import ForecastCoordinator, ObservationCoordinator, PwsConfigEntry
from .entity import PwsEntity
from .hazards import Night, frost_expected, ice_risk

# Coordinator-based: no polling of their own, no limit on parallel updates
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PwsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors of a station."""
    data = entry.runtime_data
    async_add_entities(
        [
            StationOfflineSensor(data.observations),
            FrostTonightSensor(data.forecast),
            IceRiskSensor(data.observations, data.forecast),
        ]
    )


def _celsius(value: float | None, metric: bool) -> float | None:
    if value is None or metric:
        return value
    return TemperatureConverter.convert(
        value, UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.CELSIUS
    )


def _kmh(value: float | None, metric: bool) -> float | None:
    if value is None or metric:
        return value
    return SpeedConverter.convert(
        value, UnitOfSpeed.MILES_PER_HOUR, UnitOfSpeed.KILOMETERS_PER_HOUR
    )


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


class StationOfflineSensor(PwsEntity[ObservationCoordinator], BinarySensorEntity):
    """On while Weather Underground has no observation from the station.

    The API stops answering for a station an hour after its last report. The
    sensor is about the configured station even when a fallback station
    fills in, and it stays available while the station is silent. A network
    or API outage does not turn it on.
    """

    _attr_translation_key = "station_offline"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ObservationCoordinator) -> None:
        """Set up the sensor."""
        super().__init__(
            coordinator, Platform.BINARY_SENSOR, "station_offline", "station_offline"
        )

    @property
    def available(self) -> bool:
        """Always available: being silent is what it reports."""
        return True

    @property
    def is_on(self) -> bool:
        """Whether the API had no observation from the station."""
        return self.coordinator.station_offline

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When the station last reported and which one is being read."""
        coordinator = self.coordinator
        return {
            "last_report": coordinator.last_report,
            "silent_since": coordinator.silent_since,
            "active_station": coordinator.active_station,
        }


class FrostTonightSensor(PwsEntity[ForecastCoordinator], BinarySensorEntity):
    """On when the forecast for the coming night is cold enough for frost.

    The night is the one running now or the next one. The attributes show
    the forecast it was judged from.
    """

    _attr_translation_key = "frost_tonight"
    _attr_device_class = BinarySensorDeviceClass.COLD

    def __init__(self, coordinator: ForecastCoordinator) -> None:
        """Set up the sensor."""
        super().__init__(
            coordinator, Platform.BINARY_SENSOR, "frost_tonight", "frost_tonight"
        )

    def _night(self) -> tuple[int, Night] | None:
        forecast = self.coordinator.data
        if forecast is None or (period := forecast.coming_night) is None:
            return None
        metric = self.coordinator.metric
        return period, Night(
            low_c=_celsius(_number(forecast.daypart("temperature", period)), metric),
            cloud_cover=_number(forecast.daypart("cloudCover", period)),
            wind_kmh=_kmh(_number(forecast.daypart("windSpeed", period)), metric),
        )

    @property
    def is_on(self) -> bool | None:
        """Whether frost is expected."""
        night = self._night()
        return None if night is None else frost_expected(night[1])

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The forecast of the night, in the integration's units."""
        forecast = self.coordinator.data
        night = self._night()
        if forecast is None or night is None:
            return None
        period = night[0]
        return {
            "night": forecast.daypart("daypartName", period),
            "low": forecast.daypart("temperature", period),
            "cloud_cover": forecast.daypart("cloudCover", period),
            "wind_speed": forecast.daypart("windSpeed", period),
        }


class IceRiskSensor(PwsEntity[ObservationCoordinator], BinarySensorEntity):
    """On when ice is likely now: cold air and water to freeze.

    It reads the station, and the forecast for the running period for
    freezing rain and sleet. The reason attribute says which.
    """

    _attr_translation_key = "ice_risk"
    _attr_device_class = BinarySensorDeviceClass.SAFETY

    def __init__(
        self, coordinator: ObservationCoordinator, forecast: ForecastCoordinator
    ) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, Platform.BINARY_SENSOR, "ice_risk", "ice_risk")
        self._forecast = forecast

    async def async_added_to_hass(self) -> None:
        """Also follow the forecast."""
        await super().async_added_to_hass()
        self.async_on_remove(self._forecast.async_add_listener(self._on_forecast))

    @callback
    def _on_forecast(self) -> None:
        self.async_write_ha_state()

    @property
    def _reason(self) -> str | None:
        observations = self.coordinator
        metric = observations.metric
        number = observations.number
        rate = number("precipRate")
        rain = observations.rain_last_24h
        if not metric:
            rate = None if rate is None else rate * 25.4
            rain = None if rain is None else rain * 25.4
        forecast = self._forecast.data if self._forecast.ready else None
        icon = None if forecast is None else forecast.current("iconCode")
        return ice_risk(
            temp_c=_celsius(number("temp"), metric),
            dewpoint_c=_celsius(number("dewpt"), metric),
            precip_rate_mm_h=rate,
            rain_last_24h_mm=rain,
            forecast_icon=icon if isinstance(icon, int) else None,
        )

    @property
    def is_on(self) -> bool:
        """Whether ice is likely."""
        return self._reason is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why ice is likely."""
        return {"reason": self._reason}

"""Binary sensor: the station is not reporting."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (  # type: ignore[attr-defined,unused-ignore]
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ObservationCoordinator, PwsConfigEntry
from .entity import PwsEntity

# Coordinator-based: no polling of their own, no limit on parallel updates
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PwsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensor of a station."""
    async_add_entities([StationOfflineSensor(entry.runtime_data.observations)])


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

"""Base entity of the integration."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import ATTRIBUTION, DOMAIN, MANUFACTURER
from .coordinator import PwsCoordinator


class PwsEntity[CoordinatorT: PwsCoordinator[Any]](CoordinatorEntity[CoordinatorT]):
    """An entity of a station.

    Entity IDs are built from the station ID and a fixed English suffix, so
    they do not depend on the language Home Assistant runs in and stay the
    same across reinstalls.
    """

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(
        self,
        coordinator: CoordinatorT,
        platform: str,
        key: str,
        object_id: str | None,
    ) -> None:
        """Set the identity of the entity."""
        super().__init__(coordinator)
        station_id = coordinator.station_id
        self._attr_unique_id = f"{station_id}_{key}".lower()
        suffix = f"_{object_id}" if object_id else ""
        self.entity_id = f"{platform}.{slugify(station_id)}{suffix}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, station_id)},
            name=station_id,
            manufacturer=MANUFACTURER,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"https://www.wunderground.com/dashboard/pws/{station_id}",
        )

    @property
    def available(self) -> bool:
        """Follow the coordinator; the forecast has a grace period."""
        return self.coordinator.ready

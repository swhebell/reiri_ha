"""Reiri base entity."""
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ReiriDataUpdateCoordinator


class ReiriEntity(CoordinatorEntity[ReiriDataUpdateCoordinator]):
    """Base class for Reiri entities."""

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator)
        self._client = client
        self._point_id = point_id
        self._controller_device_id = controller_device_id
        self._attr_unique_id = point_id

    @property
    def _point(self) -> dict[str, Any]:
        """Latest state of this unit, empty if the controller no longer lists it."""
        return self.coordinator.data.get(self._point_id, {})

    @property
    def available(self) -> bool:
        """Unavailable when the hub is unreachable, or has lost this unit.

        ``comm_stat`` is the hub's own flag for a communication error with the
        unit; the vendor app disables the unit's controls when it is false.
        """
        return (
            super().available
            and self._point_id in self.coordinator.data
            and self._point.get("comm_stat") is not False
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Return information to link this entity with the correct device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._point_id)},
            name=self._point.get("name", self._point_id),
            manufacturer="Reiri",
            model="Air Conditioner",
            via_device_id=self._controller_device_id,
        )

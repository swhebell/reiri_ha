"""Reiri base entity."""
import time
from dataclasses import dataclass
from typing import Any

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ReiriDataUpdateCoordinator

# A requested value is shown until the controller reports it, or for this long.
PENDING_TIMEOUT = 60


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


@dataclass
class PendingValue:
    """A value sent to the controller that it has not reported back yet."""

    value: Any
    expires: float


class ReiriControlEntity(ReiriEntity):
    """An entity that sends commands.

    Subclasses set their state in ``_update_attrs()``, passing each value the
    user can change through ``_resolve()``.
    """

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._pending: dict[str, PendingValue] = {}
        self._cancel_expiry: CALLBACK_TYPE | None = None

    def _update_attrs(self) -> None:
        """Set the entity state from the latest point data."""
        raise NotImplementedError

    async def async_will_remove_from_hass(self) -> None:
        """Stop the expiry timer."""
        if self._cancel_expiry:
            self._cancel_expiry()
            self._cancel_expiry = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_attrs()
        self.async_write_ha_state()

    def _resolve(self, field: str, reported: Any) -> Any:
        """Return the value to show: the pending one, or what is reported.

        A pending value is dropped once the controller reports it, so later
        changes made elsewhere show immediately, or when it expires.
        """
        pending = self._pending.get(field)
        if pending is None:
            return reported
        if pending.value == reported or time.monotonic() >= pending.expires:
            del self._pending[field]
            return reported
        return pending.value

    async def _async_send(
        self, command: dict[str, Any], shown: dict[str, Any], timeout: float | None = None
    ) -> None:
        """Send a command, showing the new values until the controller confirms.

        If the command fails the previous values are restored and the caller
        gets an error.
        """
        expires = time.monotonic() + (PENDING_TIMEOUT if timeout is None else timeout)
        sent = {field: PendingValue(value, expires) for field, value in shown.items()}
        self._pending.update(sent)
        self._update_attrs()
        self.async_write_ha_state()

        try:
            await self._client.operate({self._point_id: command})
        except Exception as err:
            for field, pending in sent.items():
                # Leave it alone if a newer command has replaced it.
                if self._pending.get(field) is pending:
                    del self._pending[field]
            self._update_attrs()
            self.async_write_ha_state()
            raise HomeAssistantError(f"{self.name}: command failed: {err}") from err

        self._schedule_expiry()

    @callback
    def _schedule_expiry(self) -> None:
        """Show the reported state again once unconfirmed values expire."""
        if self._cancel_expiry:
            self._cancel_expiry()
            self._cancel_expiry = None
        if not self._pending:
            return
        next_expiry = min(pending.expires for pending in self._pending.values())

        @callback
        def _expired(_now) -> None:
            self._cancel_expiry = None
            self._update_attrs()
            self.async_write_ha_state()
            self._schedule_expiry()

        self._cancel_expiry = async_call_later(
            self.hass, max(next_expiry - time.monotonic(), 0) + 0.5, _expired
        )

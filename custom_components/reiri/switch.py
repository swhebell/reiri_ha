"""Switch platform for Reiri."""
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ReiriControlEntity


@dataclass(frozen=True, kw_only=True)
class ReiriSwitchDescription(SwitchEntityDescription):
    """A switch whose key is the point field it reads and writes."""

    label: str
    on: Any
    off: Any


SWITCHES = (
    ReiriSwitchDescription(key="off_timer", label="Off Timer", on="on", off="off"),
    # Lock parts of the wall controller
    ReiriSwitchDescription(key="rop_proh", label="Lock Wall On/Off", on=True, off=False),
    ReiriSwitchDescription(key="rmode_proh", label="Lock Wall Mode", on=True, off=False),
    ReiriSwitchDescription(key="rsp_proh", label="Lock Wall Temperature", on=True, off=False),
    ReiriSwitchDescription(key="rfan_proh", label="Lock Wall Fan Speed", on=True, off=False),
)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Reiri switch platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    args = (data["coordinator"], data["client"])
    controller_device_id = data["controller_device_id"]

    async_add_entities(
        ReiriSwitch(*args, point_id, controller_device_id, description)
        for point_id, point_data in data["coordinator"].data.items()
        for description in SWITCHES
        if description.key in point_data
        and (description.key == "off_timer" or point_data.get("rc_proh_cap"))
    )


class ReiriSwitch(ReiriControlEntity, SwitchEntity):
    """An on/off setting of a unit."""

    entity_description: ReiriSwitchDescription
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator, client, point_id, controller_device_id, description):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self.entity_description = description
        self._attr_unique_id = f"{point_id}_{description.key}"
        self._attr_name = f"{self._point.get('name', point_id)} {description.label}"
        self._update_attrs()

    def _update_attrs(self) -> None:
        """Set the state from the latest point data."""
        key = self.entity_description.key
        self._attr_is_on = self._resolve(key, self._point.get(key) == self.entity_description.on)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        await self._async_send(
            {self.entity_description.key: self.entity_description.on},
            {self.entity_description.key: True},
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        await self._async_send(
            {self.entity_description.key: self.entity_description.off},
            {self.entity_description.key: False},
        )

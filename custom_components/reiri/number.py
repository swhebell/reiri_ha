"""Number platform for Reiri."""
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ReiriControlEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Reiri number platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    args = (data["coordinator"], data["client"])
    controller_device_id = data["controller_device_id"]

    async_add_entities(
        ReiriOffTimerDuration(*args, point_id, controller_device_id)
        for point_id, point_data in data["coordinator"].data.items()
        if "off_duration" in point_data
    )


class ReiriOffTimerDuration(ReiriControlEntity, NumberEntity):
    """How long a unit runs before the off timer stops it."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX
    # Same choices as the vendor app
    _attr_native_min_value = 0
    _attr_native_max_value = 720
    _attr_native_step = 5

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_off_duration"
        self._attr_name = f"{self._point.get('name', point_id)} Off Timer Duration"
        self._update_attrs()

    def _update_attrs(self) -> None:
        """Set the state from the latest point data."""
        self._attr_native_value = self._resolve("off_duration", self._point.get("off_duration"))

    async def async_set_native_value(self, value: float) -> None:
        """Set the duration."""
        await self._async_send({"off_duration": int(value)}, {"off_duration": int(value)})

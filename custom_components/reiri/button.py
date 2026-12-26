"""Button platform for Reiri."""
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ReiriControlEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Reiri button platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    args = (data["coordinator"], data["client"])
    controller_device_id = data["controller_device_id"]

    async_add_entities(
        ReiriFilterResetButton(*args, point_id, controller_device_id)
        for point_id, point_data in data["coordinator"].data.items()
        if "filter" in point_data
    )


class ReiriFilterResetButton(ReiriControlEntity, ButtonEntity):
    """Clears the filter reminder after the filter has been cleaned."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_filter_reset"
        self._attr_name = f"{self._point.get('name', point_id)} Reset Filter Reminder"

    def _update_attrs(self) -> None:
        """A button has no state."""

    async def async_press(self) -> None:
        """Clear the reminder."""
        await self._async_send({"cl_filter": "on"}, {})

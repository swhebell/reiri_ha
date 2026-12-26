"""Binary sensor platform for Reiri."""
import logging

from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ReiriEntity

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Reiri binary sensor platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    client = data["client"]
    controller_device_id = data["controller_device_id"]

    if not coordinator.data:
        return

    entities = []
    for point_id, point_data in coordinator.data.items():
        if "filter" in point_data:
            entities.append(ReiriFilterBinarySensor(coordinator, client, point_id, controller_device_id))
        
        if "thermo" in point_data:
            entities.append(ReiriCompressorBinarySensor(coordinator, client, point_id, controller_device_id))

        if "heater" in point_data:
            entities.append(ReiriHeaterBinarySensor(coordinator, client, point_id, controller_device_id))

        if "name" in point_data:
            entities.append(ReiriFaultBinarySensor(coordinator, client, point_id, controller_device_id))

    async_add_entities(entities)


class ReiriFilterBinarySensor(ReiriEntity, BinarySensorEntity):
    """Filter Status Binary Sensor."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_filter"
        self._attr_name = f"{coordinator.data[point_id].get('name', point_id)} Filter"

    @property
    def is_on(self):
        """Return true if the binary sensor is on."""
        point_data = self.coordinator.data.get(self._point_id, {})
        val = point_data.get("filter")
        # "on" means filter needs cleaning (problem)
        return val == "on"

class ReiriCompressorBinarySensor(ReiriEntity, BinarySensorEntity):
    """Compressor/Thermostat Status Binary Sensor."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_compressor"
        self._attr_name = f"{coordinator.data[point_id].get('name', point_id)} Compressor"

    @property
    def is_on(self):
        """Return true if the binary sensor is on."""
        point_data = self.coordinator.data.get(self._point_id, {})
        val = point_data.get("thermo")
        # "on" means compressor is running
        return val == "on"


class ReiriHeaterBinarySensor(ReiriEntity, BinarySensorEntity):
    """On while the unit's auxiliary heater runs.

    Every unit reports the field, fitted with a heater or not, so this is
    disabled by default.
    """

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_heater"
        self._attr_name = f"{coordinator.data[point_id].get('name', point_id)} Auxiliary Heater"

    @property
    def is_on(self):
        """Return true if the heater is running."""
        return self._point.get("heater") == "on"


class ReiriFaultBinarySensor(ReiriEntity, BinarySensorEntity):
    """On while the unit reports a fault or alert."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_fault"
        self._attr_name = f"{coordinator.data[point_id].get('name', point_id)} Fault"

    @property
    def _codes(self) -> list[str]:
        """Active codes. The fields are ``{code: active}`` and absent without faults."""
        codes = []
        for field in ("error", "alert"):
            value = self._point.get(field)
            if isinstance(value, dict):
                codes.extend(str(code) for code, active in value.items() if active)
            elif value:
                codes.append(str(value))
        return codes

    @property
    def is_on(self):
        """Return true if there is an active fault."""
        return bool(self._codes)

    @property
    def extra_state_attributes(self):
        """Return the active codes."""
        return {"codes": self._codes}

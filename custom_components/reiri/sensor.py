"""Sensor platform for Reiri."""
import logging

from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ReiriEntity

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Reiri sensor platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    client = data["client"]
    controller_device_id = data["controller_device_id"]

    if not coordinator.data:
        return

    entities = []
    for point_id, point_data in coordinator.data.items():
        if "otemp" in point_data:
            entities.append(ReiriOutdoorTempSensor(coordinator, client, point_id, controller_device_id))
        if "th_step" in point_data:
            entities.append(ReiriDemandSensor(coordinator, client, point_id, controller_device_id))

    async_add_entities(entities)


# A reported 0 is believed only if there is other evidence of it being this close
# to freezing.
ZERO_MARGIN = 5


class ReiriOutdoorTempSensor(ReiriEntity, SensorEntity):
    """Outdoor Temperature Sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        # Use point_id + suffix for unique ID
        self._attr_unique_id = f"{point_id}_otemp"
        self._attr_name = f"{coordinator.data[point_id].get('name', point_id)} Outdoor Temperature"
        self._last_reading = None
        self._update_attrs()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_attrs()
        self.async_write_ha_state()

    def _update_attrs(self) -> None:
        """Set the state. Units with no reading report 0, which is not 0 degrees."""
        value = self._point.get("otemp")
        if value == 0:
            evidence = [self._last_reading] + [
                point.get("otemp") for point in self.coordinator.data.values()
            ]
            if not any(other and abs(other) <= ZERO_MARGIN for other in evidence):
                value = None
        elif value is not None:
            self._last_reading = value
        self._attr_native_value = value


class ReiriDemandSensor(ReiriEntity, SensorEntity):
    """The unit's ``th_step``: 0 when idle, higher when it is working harder.

    Not documented by the vendor, so experimental and disabled by default.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:gauge"

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_unique_id = f"{point_id}_th_step"
        self._attr_name = f"{coordinator.data[point_id].get('name', point_id)} Demand Level"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self._point.get("th_step")

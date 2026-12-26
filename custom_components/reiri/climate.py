"""Climate platform for Reiri."""
import asyncio
import logging
import time
from typing import Any, Optional

from homeassistant.components.climate import ATTR_HVAC_MODE, ClimateEntity
from homeassistant.components.climate.const import (
    HVACAction,
    HVACMode,
    ClimateEntityFeature,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from .const import DOMAIN
from .entity import PENDING_TIMEOUT, ReiriControlEntity

_LOGGER = logging.getLogger(__name__)

# Map Reiri modes to HA modes
REIRI_TO_HA_MODE = {
    "C": HVACMode.COOL,
    "H": HVACMode.HEAT,
    "F": HVACMode.FAN_ONLY,
    "D": HVACMode.DRY,
    "A": HVACMode.AUTO,
}
HA_TO_REIRI_MODE = {v: k for k, v in REIRI_TO_HA_MODE.items()}

REIRI_TO_HA_FAN = {
    "A": "auto",
    "L": "low",
    "LM": "medium-low",
    "M": "medium",
    "MH": "medium-high",
    "H": "high",
}
HA_TO_REIRI_FAN = {v: k for k, v in REIRI_TO_HA_FAN.items()}

# The controller sometimes drops fan speed changes without an error, so check
# that the change landed and send it again if not.
FAN_CHECK_DELAY = 45
FAN_RESENDS = 3

# Seconds a follower waits for a mode change sent to its master in the same action
MASTER_GRACE = 1

# Heating or cooling is shared by all units on an outdoor unit and chosen by
# its cool/heat master. This tells any other unit to use the shared mode.
FOLLOW_MASTER = "T"
SHARED_MODES = (HVACMode.COOL, HVACMode.HEAT)

HVAC_MODE = "hvac_mode"
TARGET_TEMPERATURE = "target_temperature"
FAN_MODE = "fan_mode"
SWING_MODE = "swing_mode"


def _to_float(value: Any) -> Optional[float]:
    """Convert a hub value to float, returning None when missing or unparseable."""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Reiri climate platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    client = data["client"]
    controller_device_id = data["controller_device_id"]

    if not coordinator.data:
        _LOGGER.error("No points found")
        return

    entities = []
    for point_id, point_data in coordinator.data.items():
        # The controller can also have switches, sensors and other devices.
        if "name" in point_data and point_data.get("type", "Ac") == "Ac":
            entities.append(ReiriClimate(coordinator, client, point_id, controller_device_id))

    async_add_entities(entities)


class ReiriClimate(ReiriControlEntity, ClimateEntity):
    """Representation of a Reiri Climate Device."""

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize the climate device."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_temperature_unit = UnitOfTemperature.CELSIUS
        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        self._has_louvre = False
        self._fan_check: asyncio.Task | None = None
        self._update_attrs()

    async def async_will_remove_from_hass(self) -> None:
        """Stop timers and background checks."""
        self._stop_fan_check()
        await super().async_will_remove_from_hass()

    def _update_attrs(self):
        """Update attributes from coordinator data."""
        point_data = self._point

        # Name
        self._attr_name = point_data.get("name", self._point_id)

        # Current Temperature (None -> "unknown" in HA when the hub reports nothing)
        self._attr_current_temperature = _to_float(point_data.get("temp"))

        # HVAC Mode
        mode = self._mode_code
        hvac_mode = HVACMode.OFF if point_data.get("stat") == "off" else self._mode_when_on
        self._attr_hvac_mode = self._resolve(HVAC_MODE, hvac_mode)
        self._attr_hvac_action = self._action(point_data, mode)

        # Target Temperature, for the mode shown: while a mode change is
        # pending that is the new mode, not the one the hub still reports.
        setpoint_mode = HA_TO_REIRI_MODE.get(self._attr_hvac_mode, mode)
        setpoint_key = {"C": "csp", "H": "hsp"}.get(setpoint_mode, "sp")
        self._attr_target_temperature = self._resolve(
            TARGET_TEMPERATURE, _to_float(point_data.get(setpoint_key))
        )

        # Fan Mode
        fanstep = point_data.get("fanstep")
        self._attr_fan_mode = self._resolve(
            FAN_MODE, REIRI_TO_HA_FAN.get(fanstep, fanstep.lower()) if fanstep else None
        )

        # Swing/Flap Mode
        flap = point_data.get("flap")
        if flap == "S":
            swing_mode = "swing"
        else:
            swing_mode = str(flap) if flap is not None else None
        self._attr_swing_mode = self._resolve(SWING_MODE, swing_mode)

        # HVAC Modes List
        modes = [HVACMode.OFF]
        caps = point_data.get("mode_cap", {})
        if caps.get("C"): modes.append(HVACMode.COOL)
        if caps.get("H"): modes.append(HVACMode.HEAT)
        if caps.get("F"): modes.append(HVACMode.FAN_ONLY)
        if caps.get("D"): modes.append(HVACMode.DRY)
        if caps.get("A"): modes.append(HVACMode.AUTO)
        self._attr_hvac_modes = modes

        # Fan Modes List
        fan_caps = point_data.get("fanstep_cap", {})
        fan_modes = []
        if fan_caps.get("A"):
            fan_modes.append("auto")
            
        steps = fan_caps.get("S", 0)
        if steps == 2:
            fan_modes.extend(["low", "high"])
        elif steps == 3:
            fan_modes.extend(["low", "medium", "high"])
        elif steps == 5:
            fan_modes.extend(["low", "medium-low", "medium", "medium-high", "high"])
        else:
            if steps >= 1: fan_modes.append("low")
            if steps >= 2: fan_modes.append("high")
            if steps >= 3: fan_modes.append("medium")
        self._attr_fan_modes = fan_modes

        # Swing Modes List & Feature Support
        flap_caps = point_data.get("flap_cap", {})
        flap_steps = flap_caps.get("D") or 0
        # Some ducted units claim louvre steps but never report a position.
        self._has_louvre = self._has_louvre or flap is not None

        if flap_steps == 0 or not self._has_louvre:
            # No flap control supported
            self._attr_supported_features &= ~ClimateEntityFeature.SWING_MODE
            self._attr_swing_modes = None
            self._attr_swing_mode = None
        else:
            # Flap control supported
            self._attr_supported_features |= ClimateEntityFeature.SWING_MODE
            
            swing_modes = ["swing"]
            # Explicit positions 0-4 (or up to steps?)
            # Webapp hardcodes logic for S -> 4 -> 3 -> 2 -> 1 -> 0.
            # We will expose 0 to 4. 
            # Note: The webapp logic cycles 4 down to 0 regardless of 'flap_steps' 
            # unless 'flap_steps' determines the range, but the loop just checks 'steps' for S toggle.
            # We will err on the side of exposing standard 5 steps if supported.
            swing_modes.extend([str(i) for i in range(flap_steps)])
            self._attr_swing_modes = swing_modes

    @property
    def _mode_code(self) -> str | None:
        """The unit's mode, whether or not it is on."""
        mode = self._point.get("mode")
        return self._point.get("actual_mode") if mode == FOLLOW_MASTER else mode

    @property
    def _mode_when_on(self) -> HVACMode:
        return REIRI_TO_HA_MODE.get(self._mode_code, HVACMode.AUTO)

    @staticmethod
    def _action(point_data: dict[str, Any], mode: str | None) -> HVACAction:
        """Return what the unit is doing right now."""
        if point_data.get("stat") == "off":
            return HVACAction.OFF
        if point_data.get("defrost") == "on":
            return HVACAction.DEFROSTING
        if mode == "F":
            return HVACAction.FAN if point_data.get("fan") == "on" else HVACAction.IDLE
        if point_data.get("thermo") == "on":
            if mode == "D":
                return HVACAction.DRYING
            # In auto, actual_mode is the one in effect
            running = mode if mode in ("C", "H") else point_data.get("actual_mode")
            return HVACAction.HEATING if running == "H" else HVACAction.COOLING
        return HVACAction.IDLE

    async def _async_mode_command(self, hvac_mode: HVACMode) -> dict[str, Any]:
        """Return the fields that switch this unit to a mode."""
        if hvac_mode == HVACMode.OFF:
            return {"stat": "off"}
        point_data = self._point
        requests = self.coordinator.mode_requests
        if point_data.get("ch_master") is not False or hvac_mode not in SHARED_MODES:
            requests[self._point_id] = (hvac_mode, time.monotonic())
            return {"stat": "on", "mode": HA_TO_REIRI_MODE[hvac_mode]}

        if REIRI_TO_HA_MODE.get(point_data.get("actual_mode"), hvac_mode) != hvac_mode:
            masters = {
                point_id: data.get("name", point_id).strip()
                for point_id, data in self.coordinator.data.items()
                if data.get("ch_master") and data.get("sys_id") == point_data.get("sys_id")
            }
            if not masters:
                # Nothing to follow, so let the controller decide.
                return {"stat": "on", "mode": HA_TO_REIRI_MODE[hvac_mode]}
            # One action may address all units at once; let the master go first.
            await asyncio.sleep(MASTER_GRACE)
            if not any(
                requests.get(point_id, (None, 0))[0] == hvac_mode
                and time.monotonic() - requests[point_id][1] < PENDING_TIMEOUT
                for point_id in masters
            ):
                raise ServiceValidationError(
                    f"{self.name} cannot switch to {hvac_mode}: it shares an outdoor unit, "
                    f"so it follows the cool/heat master ({' or '.join(masters.values())}). "
                    "Change the mode there."
                )
        return {"stat": "on", "mode": FOLLOW_MASTER}

    async def async_set_temperature(self, **kwargs):
        """Set new target temperature, and the mode if given."""
        temperature = kwargs.get(ATTR_TEMPERATURE)
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        command: dict[str, Any] = {}
        shown: dict[str, Any] = {}
        if hvac_mode is not None:
            command.update(await self._async_mode_command(hvac_mode))
            shown[HVAC_MODE] = hvac_mode
        if temperature is not None:
            # 'sp' is the generic setpoint key; the hub applies it to the mode.
            command["sp"] = float(temperature)
            shown[TARGET_TEMPERATURE] = float(temperature)
        if command:
            await self._async_send(command, shown)

    async def async_set_hvac_mode(self, hvac_mode):
        """Set new target hvac mode."""
        command = await self._async_mode_command(hvac_mode)
        # An unconfirmed setpoint belongs to the old mode.
        self._pending.pop(TARGET_TEMPERATURE, None)
        await self._async_send(command, {HVAC_MODE: hvac_mode})

    async def async_turn_on(self) -> None:
        """Turn on in the mode the unit was last in."""
        await self._async_send({"stat": "on"}, {HVAC_MODE: self._mode_when_on})

    async def async_turn_off(self) -> None:
        """Turn off."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_swing_mode(self, swing_mode):
        """Set new target swing operation."""
        # Fixed positions are sent as integers
        value = int(swing_mode) if swing_mode.isdigit() else "S"
        await self._async_send({"flap": value}, {SWING_MODE: swing_mode})

    async def async_set_fan_mode(self, fan_mode):
        """Set new target fan mode, and check that the controller applied it."""
        self._stop_fan_check()
        fanstep = HA_TO_REIRI_FAN.get(fan_mode, "A")
        previous = self._point.get("fanstep")
        await self._async_send(
            {"fanstep": fanstep},
            {FAN_MODE: fan_mode},
            # Outlast every check, which decides when to give up
            timeout=FAN_CHECK_DELAY * (FAN_RESENDS + 1) + PENDING_TIMEOUT,
        )
        if previous is not None and previous != fanstep:
            self._fan_check = self.coordinator.config_entry.async_create_background_task(
                self.hass, self._async_check_fan(fanstep, previous), f"reiri fan check {self._point_id}"
            )

    @callback
    def _stop_fan_check(self) -> None:
        if self._fan_check:
            self._fan_check.cancel()
            self._fan_check = None

    async def _async_check_fan(self, fanstep: str, previous: str) -> None:
        """Send a fan speed again if the controller silently dropped it."""
        for resends_left in range(FAN_RESENDS, -1, -1):
            await asyncio.sleep(FAN_CHECK_DELAY)
            if FAN_MODE not in self._pending:
                return  # confirmed by a push
            await self.coordinator.async_refresh()
            if FAN_MODE not in self._pending:
                return  # confirmed by the full list
            if self.available and self._point.get("fanstep") != previous:
                break  # changed to something else meanwhile; do not override
            if resends_left and self.available:
                _LOGGER.debug("%s: fan speed %s not applied, sending again", self._point_id, fanstep)
                try:
                    await self._client.operate({self._point_id: {"fanstep": fanstep}})
                except Exception as err:
                    _LOGGER.debug("%s: resending fan speed failed: %s", self._point_id, err)
        else:
            _LOGGER.warning(
                "%s: the controller did not apply fan speed %s", self.name, REIRI_TO_HA_FAN[fanstep]
            )
        self._pending.pop(FAN_MODE, None)
        self._update_attrs()
        self.async_write_ha_state()

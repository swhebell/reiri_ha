"""Climate platform for Reiri."""
import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

from homeassistant.components.climate import ATTR_HVAC_MODE, ClimateEntity
from homeassistant.components.climate.const import (
    HVACMode,
    ClimateEntityFeature,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from .const import DOMAIN
from .entity import ReiriEntity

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

# A requested value is shown until the controller reports it, or for this long.
PENDING_TIMEOUT = 60

# The controller sometimes drops fan speed changes without an error, so check
# that the change landed and send it again if not.
FAN_CHECK_DELAY = 45
FAN_RESENDS = 3

HVAC_MODE = "hvac_mode"
TARGET_TEMPERATURE = "target_temperature"
FAN_MODE = "fan_mode"
SWING_MODE = "swing_mode"


@dataclass
class PendingValue:
    """A value sent to the controller that it has not reported back yet."""

    value: Any
    expires: float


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
        # Filter for HVAC units (assuming all points are climate entities for now)
        if "name" in point_data:
            entities.append(ReiriClimate(coordinator, client, point_id, controller_device_id))

    async_add_entities(entities)


class ReiriClimate(ReiriEntity, ClimateEntity):
    """Representation of a Reiri Climate Device."""

    def __init__(self, coordinator, client, point_id, controller_device_id):
        """Initialize the climate device."""
        super().__init__(coordinator, client, point_id, controller_device_id)
        self._attr_temperature_unit = UnitOfTemperature.CELSIUS
        self._attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.FAN_MODE
        self._pending: dict[str, PendingValue] = {}
        self._cancel_expiry: CALLBACK_TYPE | None = None
        self._fan_check: asyncio.Task | None = None
        self._update_attrs()

    async def async_will_remove_from_hass(self) -> None:
        """Stop timers and background checks."""
        self._stop_fan_check()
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

    def _update_attrs(self):
        """Update attributes from coordinator data."""
        point_data = self._point

        # Name
        self._attr_name = point_data.get("name", self._point_id)

        # Current Temperature (None -> "unknown" in HA when the hub reports nothing)
        self._attr_current_temperature = _to_float(point_data.get("temp"))

        # HVAC Mode
        mode = point_data.get("mode")
        if point_data.get("stat") == "off":
            hvac_mode = HVACMode.OFF
        else:
            hvac_mode = REIRI_TO_HA_MODE.get(mode, HVACMode.AUTO)
        self._attr_hvac_mode = self._resolve(HVAC_MODE, hvac_mode)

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
        # Default to 3 if D is missing, similar to webapp, unless capabilities are totally missing
        # If flap_caps is empty, it might mean no info, assume supported or not?
        # Webapp says: if !isEmpty(point_info) -> check flap_cap.D.
        
        # We will assume supported if flap_cap is present or D is not 0.
        flap_steps = flap_caps.get("D", 3)
        
        if flap_steps == 0:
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

    async def _async_send(
        self, command: dict[str, Any], shown: dict[str, Any], timeout: float = PENDING_TIMEOUT
    ) -> None:
        """Send a command, showing the new values until the controller confirms.

        If the command fails the previous values are restored and the caller
        gets an error.
        """
        expires = time.monotonic() + timeout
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

    @staticmethod
    def _mode_command(hvac_mode: HVACMode) -> dict[str, Any]:
        """Return the fields that switch a unit to a mode."""
        if hvac_mode == HVACMode.OFF:
            return {"stat": "off"}
        return {"stat": "on", "mode": HA_TO_REIRI_MODE[hvac_mode]}

    async def async_set_temperature(self, **kwargs):
        """Set new target temperature, and the mode if given."""
        temperature = kwargs.get(ATTR_TEMPERATURE)
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        command: dict[str, Any] = {}
        shown: dict[str, Any] = {}
        if hvac_mode is not None:
            command.update(self._mode_command(hvac_mode))
            shown[HVAC_MODE] = hvac_mode
        if temperature is not None:
            # 'sp' is the generic setpoint key; the hub applies it to the mode.
            command["sp"] = float(temperature)
            shown[TARGET_TEMPERATURE] = float(temperature)
        if command:
            await self._async_send(command, shown)

    async def async_set_hvac_mode(self, hvac_mode):
        """Set new target hvac mode."""
        # An unconfirmed setpoint belongs to the old mode.
        self._pending.pop(TARGET_TEMPERATURE, None)
        await self._async_send(self._mode_command(hvac_mode), {HVAC_MODE: hvac_mode})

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

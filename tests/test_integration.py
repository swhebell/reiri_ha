"""Tests of the integration inside Home Assistant, against the fake hub."""
import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.reiri import climate
from custom_components.reiri.const import DOMAIN

from .fake_hub import DUCTED, UNIT, until

LOUNGE = "climate.lounge"


async def call(hass, service, entity=LOUNGE, **data):
    await hass.services.async_call("climate", service, {"entity_id": entity, **data}, blocking=True)


def attr(hass, name, entity=LOUNGE):
    return hass.states.get(entity).attributes.get(name)


async def test_setup_and_unload(hass, hub, loaded):
    assert loaded.state is ConfigEntryState.LOADED
    state = hass.states.get(LOUNGE)
    assert state.state == "cool"
    assert state.attributes["temperature"] == 24.0
    assert state.attributes["current_temperature"] == 25.1
    assert hass.states.get("sensor.lounge_outdoor_temperature").state == "30"
    assert hass.states.get("binary_sensor.lounge_compressor").state == "on"
    assert await hass.config_entries.async_unload(loaded.entry_id)
    await until(lambda: not hub.sessions)


async def test_push_updates_state_without_polling(hass, hub, loaded):
    polls = hub.list_requests
    await hub.push({UNIT: {"stat": "off", "temp": 22.0}})
    await until(lambda: hass.states.get(LOUNGE).state == "off")
    assert attr(hass, "current_temperature") == 22.0
    assert hub.list_requests == polls


async def test_resync_still_runs_despite_pushes(hass, hub, loaded):
    polls = hub.list_requests
    coordinator = hass.data[DOMAIN][loaded.entry_id]["coordinator"]
    timer = coordinator._unsub_refresh
    await hub.push({UNIT: {"temp": 22.0}})
    await until(lambda: attr(hass, "current_temperature") == 22.0)
    assert timer and coordinator._unsub_refresh is timer  # not restarted by the push
    hub.points[UNIT]["temp"] = 19.0  # changed, but the push was missed
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await until(lambda: hub.list_requests == polls + 1)
    await until(lambda: attr(hass, "current_temperature") == 19.0)


async def test_unavailable_when_unit_or_hub_is_lost(hass, hub, loaded):
    await hub.push({UNIT: {"comm_stat": False}})
    await until(lambda: hass.states.get(LOUNGE).state == "unavailable")
    assert hass.states.get("climate.study").state == "cool"
    await hub.push({UNIT: {"comm_stat": True}})
    await until(lambda: hass.states.get(LOUNGE).state == "cool")

    coordinator = hass.data[DOMAIN][loaded.entry_id]["coordinator"]
    del hub.points[DUCTED]
    await coordinator.async_refresh()
    assert hass.states.get("climate.study").state == "unavailable"

    hub.login_result = "block_period"
    await hub.drop()
    await coordinator.async_refresh()
    assert hass.states.get(LOUNGE).state == "unavailable"
    assert coordinator.update_interval == timedelta(seconds=60)
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=120)

    hub.login_result = None
    await coordinator.async_refresh()
    assert hass.states.get(LOUNGE).state == "cool"


async def test_password_changed_while_running_asks_for_new_one(hass, hub, loaded):
    hub.password = "changed"
    await hub.drop()
    await hass.data[DOMAIN][loaded.entry_id]["coordinator"].async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    logins = len(hub.logins)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10))
    await asyncio.sleep(0.2)
    assert len(hub.logins) == logins  # no more attempts with the old password


async def test_setup_failures(hass, hub, entry):
    hub.login_result = "block_period"
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    hub.login_result = None
    hub.password = "other"
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    await until(lambda: not hub.sessions)


async def test_mode_and_temperature_together(hass, hub, loaded):
    await call(hass, "set_temperature", temperature=22, hvac_mode="heat")
    assert hub.commands == [{UNIT: {"stat": "on", "mode": "H", "sp": 22.0}}]
    assert hass.states.get(LOUNGE).state == "heat"
    assert attr(hass, "temperature") == 22.0


async def test_mode_change_shows_that_modes_setpoint(hass, hub, loaded):
    hub.apply = False
    await call(hass, "set_hvac_mode", hvac_mode="heat")
    assert hass.states.get(LOUNGE).state == "heat"
    assert attr(hass, "temperature") == 20.0


async def test_unconfirmed_value_holds_then_reverts(hass, hub, loaded):
    hub.apply = False
    with patch.object(climate, "PENDING_TIMEOUT", 0.3), patch.object(
        climate.ReiriClimate._async_send, "__defaults__", (0.3,)
    ):
        await call(hass, "set_temperature", temperature=27)
    assert attr(hass, "temperature") == 27.0
    await hub.push({UNIT: {"temp": 26.0, "csp": 24.0}})  # hub still has the old setpoint
    await until(lambda: attr(hass, "current_temperature") == 26.0)
    assert attr(hass, "temperature") == 27.0
    await until(lambda: attr(hass, "temperature") == 24.0)


async def test_change_elsewhere_shows_once_confirmed(hass, hub, loaded):
    await call(hass, "set_temperature", temperature=27)
    await until(lambda: hub.points[UNIT]["csp"] == 27.0)
    await hub.push({UNIT: {"csp": 21.0}})  # someone used the wall controller
    await until(lambda: attr(hass, "temperature") == 21.0)


@pytest.mark.parametrize("fault", ["refused", "timeout"])
async def test_failed_command_restores_state(hass, hub, loaded, fault):
    if fault == "refused":
        hub.op_result = "no_auth"
    else:
        hub.silent = {"op"}
        hass.data[DOMAIN][loaded.entry_id]["client"].timeout = 0.2
    with pytest.raises(HomeAssistantError):
        await call(hass, "set_temperature", temperature=27)
    assert attr(hass, "temperature") == 24.0


async def test_swing(hass, hub, loaded):
    await call(hass, "set_swing_mode", swing_mode="swing")
    await call(hass, "set_swing_mode", swing_mode="3")
    assert hub.commands == [{UNIT: {"flap": "S"}}, {UNIT: {"flap": 3}}]


async def test_dropped_fan_change_is_resent(hass, hub, loaded):
    hub.apply = False
    with patch.object(climate, "FAN_CHECK_DELAY", 0.1):
        await call(hass, "set_fan_mode", fan_mode="high")
        await until(lambda: len(hub.commands) == 2)
        assert attr(hass, "fan_mode") == "high"
        await hub.push({UNIT: {"fanstep": "H"}})
        await asyncio.sleep(0.5)
    assert len(hub.commands) == 2
    assert attr(hass, "fan_mode") == "high"


async def test_fan_gives_up_and_shows_the_truth(hass, hub, loaded, caplog):
    hub.apply = False
    with patch.object(climate, "FAN_CHECK_DELAY", 0.05):
        await call(hass, "set_fan_mode", fan_mode="high")
        await until(lambda: attr(hass, "fan_mode") == "auto")
    assert hub.commands == [{UNIT: {"fanstep": "H"}}] * 4
    assert "did not apply fan speed high" in caplog.text


async def test_fan_check_respects_a_change_made_elsewhere(hass, hub, loaded):
    hub.apply = False
    with patch.object(climate, "FAN_CHECK_DELAY", 0.1):
        await call(hass, "set_fan_mode", fan_mode="high")
        await hub.push({UNIT: {"fanstep": "L"}})
        await until(lambda: attr(hass, "fan_mode") == "low")
    assert len(hub.commands) == 1


async def test_fan_not_checked_when_unit_does_not_report_it(hass, hub, loaded):
    hub.apply = False
    with patch.object(climate, "FAN_CHECK_DELAY", 0.05):
        await call(hass, "set_fan_mode", "climate.study", fan_mode="high")
        await asyncio.sleep(0.3)
    assert len(hub.commands) == 1


async def test_no_sessions_left_at_shutdown(hass, hub, loaded):
    hass.bus.async_fire("homeassistant_stop")
    await until(lambda: not hub.sessions)

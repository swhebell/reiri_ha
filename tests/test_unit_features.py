"""Tests of following the cool/heat master, and of the per-unit extras."""
import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .fake_hub import DUCTED, UNIT, until
from .test_integration import LOUNGE, attr, call

STUDY = "climate.study"  # follows the Lounge


def state(hass, entity):
    return hass.states.get(entity).state


async def test_follower_uses_the_shared_mode(hass, hub, loaded):
    await call(hass, "set_hvac_mode", STUDY, hvac_mode="fan_only")
    await call(hass, "set_temperature", STUDY, temperature=22, hvac_mode="cool")
    assert hub.commands == [
        {DUCTED: {"stat": "on", "mode": "F"}},
        {DUCTED: {"stat": "on", "mode": "T", "sp": 22.0}},
    ]
    await until(lambda: hub.points[DUCTED]["mode"] == "C")
    assert state(hass, STUDY) == "cool"


async def test_follower_cannot_change_the_shared_mode(hass, hub, loaded):
    with pytest.raises(ServiceValidationError, match="Lounge"):
        await call(hass, "set_hvac_mode", STUDY, hvac_mode="heat")
    assert hub.commands == []
    assert state(hass, STUDY) == "cool"


async def test_all_units_can_change_together(hass, hub, loaded):
    await call(hass, "set_hvac_mode", [STUDY, LOUNGE], hvac_mode="heat")
    assert hub.commands == [
        {UNIT: {"stat": "on", "mode": "H"}},
        {DUCTED: {"stat": "on", "mode": "T"}},
    ]


async def test_all_units_can_change_together_when_the_follower_is_first(hass, hub, loaded):
    await hub.push({UNIT: {"ch_master": False}, DUCTED: {"ch_master": True, "temp": 20.0}})
    await until(lambda: attr(hass, "current_temperature", STUDY) == 20.0)
    await call(hass, "set_hvac_mode", [STUDY, LOUNGE], hvac_mode="heat")
    assert hub.commands == [
        {DUCTED: {"stat": "on", "mode": "H"}},
        {UNIT: {"stat": "on", "mode": "T"}},
    ]


async def test_master_on_another_outdoor_unit_does_not_count(hass, hub, loaded):
    await hub.push({UNIT: {"sys_id": 1, "temp": 20.0}})
    await until(lambda: attr(hass, "current_temperature") == 20.0)
    await call(hass, "set_hvac_mode", STUDY, hvac_mode="heat")  # no master known
    assert hub.commands == [{DUCTED: {"stat": "on", "mode": "H"}}]


async def test_reported_follow_mode_shows_the_mode_in_effect(hass, hub, loaded):
    await hub.push({DUCTED: {"mode": "T", "actual_mode": "H"}})
    await until(lambda: state(hass, STUDY) == "heat")
    assert attr(hass, "temperature", STUDY) == 20.0


@pytest.mark.parametrize(
    ("fields", "action"),
    [
        ({"stat": "off"}, "off"),
        ({"thermo": "off"}, "idle"),
        ({"mode": "H"}, "heating"),
        ({"mode": "A", "actual_mode": "H"}, "heating"),
        ({"mode": "A"}, "cooling"),
        ({"mode": "D"}, "drying"),
        ({"mode": "F", "thermo": "off"}, "fan"),
        ({"mode": "H", "defrost": "on"}, "defrosting"),
    ],
)
async def test_action(hass, hub, loaded, fields, action):
    assert attr(hass, "hvac_action") == "cooling"
    await hub.push({UNIT: {**fields, "temp": 20.0}})
    await until(lambda: attr(hass, "current_temperature") == 20.0)
    assert attr(hass, "hvac_action") == action


async def test_outdoor_zero_without_a_reading_is_unknown(hass, hub, loaded):
    outdoor = "sensor.lounge_outdoor_temperature"
    await hub.push({UNIT: {"otemp": 0}})
    await until(lambda: state(hass, outdoor) == "unknown")
    await hub.push({DUCTED: {"otemp": 2}})  # another unit shows it is that cold
    await until(lambda: state(hass, outdoor) == "0")


async def test_outdoor_zero_after_falling_to_it_is_real(hass, hub, loaded):
    outdoor = "sensor.lounge_outdoor_temperature"
    for value in (1, 0, -1):
        await hub.push({UNIT: {"otemp": value}})
        await until(lambda: state(hass, outdoor) == str(value))


async def test_fault(hass, hub, loaded):
    fault = "binary_sensor.lounge_fault"
    assert state(hass, fault) == "off"
    await hub.push({UNIT: {"error": {"U4": True, "A3": False}}})
    await until(lambda: state(hass, fault) == "on")
    assert attr(hass, "codes", fault) == ["U4"]
    await hub.push({UNIT: {"error": {"U4": False}, "alert": {"X1": True}}})
    await until(lambda: attr(hass, "codes", fault) == ["X1"])
    await hub.push({UNIT: {"alert": {}}})
    await until(lambda: state(hass, fault) == "off")


async def test_filter_reset(hass, hub, loaded):
    await hub.push({UNIT: {"filter": "on"}})
    await until(lambda: state(hass, "binary_sensor.lounge_filter") == "on")
    button = {"entity_id": "button.lounge_reset_filter_reminder"}
    await hass.services.async_call("button", "press", button, blocking=True)
    assert hub.commands == [{UNIT: {"cl_filter": "on"}}]
    await until(lambda: state(hass, "binary_sensor.lounge_filter") == "off")


async def test_extras_are_disabled_by_default(hass, hub, loaded):
    disabled = {
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), loaded.entry_id)
        if e.disabled_by and "lounge" in e.entity_id
    }
    assert disabled == {
        "sensor.lounge_demand_level", "number.lounge_off_timer_duration", "switch.lounge_off_timer",
        "switch.lounge_lock_wall_on_off", "switch.lounge_lock_wall_mode",
        "switch.lounge_lock_wall_temperature", "switch.lounge_lock_wall_fan_speed",
    }


async def test_extras(hass, entity_registry_enabled_by_default, hub, loaded):
    assert state(hass, "sensor.lounge_demand_level") == "6"
    number = {"entity_id": "number.lounge_off_timer_duration", "value": 90}
    await hass.services.async_call("number", "set_value", number, blocking=True)
    sent = [{"off_duration": 90}]
    for name, field, on, off in (
        ("off_timer", "off_timer", "on", "off"),
        ("lock_wall_on_off", "rop_proh", True, False),
        ("lock_wall_mode", "rmode_proh", True, False),
        ("lock_wall_temperature", "rsp_proh", True, False),
        ("lock_wall_fan_speed", "rfan_proh", True, False),
    ):
        entity = f"switch.lounge_{name}"
        for service, value in (("turn_on", on), ("turn_off", off)):
            await hass.services.async_call("switch", service, {"entity_id": entity}, blocking=True)
            assert state(hass, entity) == service[5:]
            sent.append({field: value})
            await until(lambda: hub.points[UNIT][field] == value)
    assert hub.commands == [{UNIT: fields} for fields in sent]
    assert state(hass, "number.lounge_off_timer_duration") == "90"


async def test_failed_switch_goes_back(hass, entity_registry_enabled_by_default, hub, loaded):
    hub.op_result = "no_auth"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.lounge_off_timer"}, blocking=True
        )
    assert state(hass, "switch.lounge_off_timer") == "off"

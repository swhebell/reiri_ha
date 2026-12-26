"""Tests for the config flow."""
from unittest.mock import patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant.common import MockConfigEntry

from custom_components.reiri import reiri_client
from custom_components.reiri.const import DOMAIN

from .fake_hub import until

MAC = "aa:bb:cc:00:00:01"  # the fake hub's
OTHER_MAC = "aa:bb:cc:00:00:02"
OLD_IP = "192.0.2.1"
INPUT = {"ip_address": "127.0.0.1", "username": "my user", "password": "my pass word"}


async def submit(hass, data=INPUT):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await hass.config_entries.flow.async_configure(flow["flow_id"], data)


async def test_user_flow(hass, hub):
    result = await submit(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MAC
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(result["result"].entry_id)


def moved_entry(hass, unique_id):
    """An entry for a hub that used to be at another address."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=unique_id, title=f"Reiri ({OLD_IP})", data={**INPUT, "ip_address": OLD_IP}
    )
    entry.add_to_hass(hass)
    return entry


async def reconfigure(hass, entry, **data):
    flow = await entry.start_reconfigure_flow(hass)
    data = {"ip_address": "127.0.0.1", "username": "my user", **data}
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_duplicate(hass, hub, entry):
    assert (await submit(hass))["reason"] == "already_configured"
    assert hub.logins == []  # found without using a session


async def test_adding_a_moved_hub_updates_its_entry(hass, hub):
    entry = moved_entry(hass, MAC)
    assert (await submit(hass))["reason"] == "already_configured"
    assert entry.data["ip_address"] == "127.0.0.1"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("unique_id", [MAC, OLD_IP])
async def test_reconfigure_moved_hub(hass, hub, unique_id):
    entry = moved_entry(hass, unique_id)
    result = await reconfigure(hass, entry)  # password left blank
    assert result["reason"] == "reconfigure_successful"
    assert (entry.unique_id, entry.title, entry.data) == (MAC, "Reiri (127.0.0.1)", INPUT)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reconfigure_refuses_another_hub(hass, hub):
    entry = moved_entry(hass, OTHER_MAC)
    assert (await reconfigure(hass, entry))["reason"] == "wrong_controller"
    assert entry.data["ip_address"] == OLD_IP


async def test_reconfigure_refuses_a_hub_that_has_an_entry(hass, hub):
    moved_entry(hass, MAC)
    entry = moved_entry(hass, "192.0.2.9")
    assert (await reconfigure(hass, entry))["reason"] == "already_configured"
    assert entry.unique_id == "192.0.2.9"


async def test_reconfigure_error(hass, hub):
    entry = moved_entry(hass, MAC)
    result = await reconfigure(hass, entry, password="wrong")
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["ip_address"] == OLD_IP


async def test_hub_without_mac(hass, hub):
    del hub.info["macaddr"]
    result = await submit(hass)
    assert result["result"].unique_id == "127.0.0.1"
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(result["result"].entry_id)


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ({"password": "other"}, "invalid_auth"),
        ({"login_result": "block_period"}, "login_blocked"),
        ({"silent": {"login"}}, "cannot_connect"),
        ({"silent": {"sys_info"}}, "cannot_connect"),
    ],
)
async def test_errors(hass, hub, fault, error):
    for name, value in fault.items():
        setattr(hub, name, value)
    init = reiri_client.ReiriClient.__init__
    with patch.object(init, "__defaults__", (52001, 0.3)):
        result = await submit(hass)
    assert result["errors"] == {"base": error}
    await until(lambda: not hub.sessions)


async def test_reauth(hass, hub, loaded):
    hub.password = "new one"
    result = await loaded.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "my user", "password": "new one"}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert loaded.data["password"] == "new one"

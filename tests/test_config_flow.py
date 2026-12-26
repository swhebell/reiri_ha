"""Tests for the config flow."""
from unittest.mock import patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.reiri import reiri_client
from custom_components.reiri.const import DOMAIN

from .fake_hub import until

INPUT = {"ip_address": "127.0.0.1", "username": "my user", "password": "my pass word"}


async def submit(hass, data=INPUT):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await hass.config_entries.flow.async_configure(flow["flow_id"], data)


async def test_user_flow(hass, hub):
    result = await submit(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_duplicate(hass, hub, entry):
    assert (await submit(hass))["reason"] == "already_configured"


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

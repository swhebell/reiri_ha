"""Fixtures for the Reiri tests."""
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.reiri.const import DOMAIN

from .fake_hub import FakeHub


@pytest.fixture
async def hub(socket_enabled):
    """A running fake hub that the integration will connect to."""
    async with FakeHub() as fake:
        with (
            patch("custom_components.reiri.DEFAULT_PORT", fake.port),
            patch("custom_components.reiri.config_flow.DEFAULT_PORT", fake.port),
        ):
            yield fake


@pytest.fixture
def entry(hass):
    """A config entry pointing at the fake hub."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="127.0.0.1",
        data={"ip_address": "127.0.0.1", "username": "my user", "password": "my pass word"},
    )
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
async def loaded(hass, hub, entry):
    """The integration, set up against the fake hub."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)

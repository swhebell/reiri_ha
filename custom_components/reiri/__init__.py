"""The Reiri integration."""
import asyncio

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant

from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.device_registry import format_mac
from .const import DOMAIN, CONF_IP_ADDRESS, CONF_USERNAME, CONF_PASSWORD, DEFAULT_PORT, is_mac
from .reiri_client import ReiriClient
from .coordinator import ReiriDataUpdateCoordinator

PLATFORMS = ["climate", "sensor", "binary_sensor", "button", "number", "switch"]

# Configured via the UI config flow only; no YAML options.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Set up Reiri from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    ip_address = entry.data[CONF_IP_ADDRESS]
    username = entry.data[CONF_USERNAME]
    password = entry.data[CONF_PASSWORD]

    client = ReiriClient(ip_address, username, password, DEFAULT_PORT)

    coordinator = ReiriDataUpdateCoordinator(hass, entry, client)

    # Connects, logs in and fetches the initial state. Rejected credentials
    # start the reauth flow; anything else is retried by Home Assistant.
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # A retry uses a new client; do not leave this session open.
        await client.close()
        raise

    # Identify the controller by its MAC address. Entries created before 1.5.0
    # used the IP address, which can change, and before 1.2.3 nothing.
    mac = client.info.get("macaddr")
    if mac and not is_mac(entry.unique_id):
        mac = format_mac(mac)
        if not hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac):
            hass.config_entries.async_update_entry(entry, unique_id=mac)

    async def _async_close(_event: Event) -> None:
        await client.close()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_close)
    )

    # Register the controller device
    device_registry = dr.async_get(hass)
    controller_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "controller")},
        manufacturer="Reiri",
        name="Reiri Controller",
        model="Reiri Hub",
        model_id=client.info.get("model"),
        sw_version=client.info.get("ver"),
        configuration_url=f"http://{ip_address}",
    )

    hass.data[DOMAIN][entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
        "controller_device_id": controller_device.id,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Unload a config entry."""
    unload_ok = all(
        await asyncio.gather(
            *[
                hass.config_entries.async_forward_entry_unload(entry, component)
                for component in PLATFORMS
            ]
        )
    )
    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id)
        await data["client"].close()

    return unload_ok

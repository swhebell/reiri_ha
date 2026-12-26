"""Constants for the Reiri integration."""
import re

DOMAIN = "reiri"
CONF_IP_ADDRESS = "ip_address"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
DEFAULT_PORT = 52001


def is_mac(unique_id: str | None) -> bool:
    """Return whether a config entry is identified by MAC, not by IP address."""
    return re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", unique_id or "") is not None

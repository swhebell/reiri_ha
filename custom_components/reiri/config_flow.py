"""Config flow for Reiri integration."""
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_IP_ADDRESS, CONF_USERNAME, CONF_PASSWORD
from homeassistant.helpers.device_registry import format_mac

from .const import DOMAIN, DEFAULT_PORT, is_mac
from .reiri_client import LOGIN_BLOCKED, ReiriAuthError, ReiriClient

_LOGGER = logging.getLogger(__name__)


class LoginBlocked(Exception):
    """The controller is temporarily blocking logins after a failed attempt."""


DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_IP_ADDRESS): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)

# A blank password keeps the current one.
RECONFIGURE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_IP_ADDRESS): str,
        vol.Required(CONF_USERNAME): str,
        vol.Optional(CONF_PASSWORD): str,
    }
)

REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


async def _validate_input(ip_address: str, username: str, password: str) -> str | None:
    """Validate that we can connect and log in with the given credentials.

    Returns the controller's MAC address, or None if it does not give one.

    Raises ConnectionError if the controller cannot be reached, PermissionError
    if the credentials are rejected and LoginBlocked if the controller is in its
    short lockout period after a failed attempt.
    """
    client = ReiriClient(ip_address, username, password, DEFAULT_PORT)

    try:
        await client.connect()
    except Exception as e:
        _LOGGER.error("Connection failed: %s", e)
        raise ConnectionError from e

    try:
        if not await client.login():
            if client.last_login_result == LOGIN_BLOCKED:
                raise LoginBlocked
            raise PermissionError("Login failed")
        mac = client.info.get("macaddr")
        return format_mac(mac) if mac else None
    except (PermissionError, LoginBlocked):
        raise
    except ReiriAuthError as e:
        # No usable answer, e.g. a timeout. Says nothing about the credentials.
        _LOGGER.error("Login error: %s", e)
        raise ConnectionError from e
    finally:
        await client.close()


class ReiriConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Reiri."""

    VERSION = 1

    async def _async_try(self, data: Mapping[str, Any], errors: dict[str, str]) -> str | None:
        """Log in with ``data``. Returns the MAC address, or fills in ``errors``."""
        try:
            return await _validate_input(
                data[CONF_IP_ADDRESS], data[CONF_USERNAME], data[CONF_PASSWORD]
            )
        except ConnectionError:
            errors["base"] = "cannot_connect"
        except PermissionError:
            errors["base"] = "invalid_auth"
        except LoginBlocked:
            errors["base"] = "login_blocked"
        except Exception:
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        return None

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}

        if user_input is not None:
            ip_address = user_input[CONF_IP_ADDRESS].strip()
            user_input[CONF_IP_ADDRESS] = ip_address

            # Before connecting, which would use another of the hub's sessions
            self._async_abort_entries_match({CONF_IP_ADDRESS: ip_address})

            mac = await self._async_try(user_input, errors)
            if not errors:
                await self.async_set_unique_id(mac or ip_address)
                # A known controller at a new address: update its entry instead
                self._abort_if_unique_id_configured(updates=user_input)
                return self.async_create_entry(
                    title=f"Reiri ({ip_address})", data=user_input
                )

        return self.async_show_form(
            step_id="user", data_schema=DATA_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(self, user_input=None):
        """Change the address or credentials of an existing entry."""
        errors = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            data = {**entry.data, **user_input}
            data[CONF_IP_ADDRESS] = data[CONF_IP_ADDRESS].strip()
            mac = await self._async_try(data, errors)
            if not errors:
                unique_id = mac or entry.unique_id
                await self.async_set_unique_id(unique_id)
                if is_mac(entry.unique_id):
                    self._abort_if_unique_id_mismatch(reason="wrong_controller")
                elif unique_id != entry.unique_id:
                    # Not identified by MAC yet, so it cannot be compared
                    self._abort_if_unique_id_configured()
                old_title = f"Reiri ({entry.data[CONF_IP_ADDRESS]})"
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    title=f"Reiri ({data[CONF_IP_ADDRESS]})" if entry.title == old_title else entry.title,
                    data=data,
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA,
                user_input or {k: entry.data[k] for k in (CONF_IP_ADDRESS, CONF_USERNAME)},
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]):
        """Handle re-authentication when the controller rejects our credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for new credentials and update the existing entry."""
        errors = {}
        reauth_entry = self._get_reauth_entry()
        ip_address = reauth_entry.data[CONF_IP_ADDRESS]

        if user_input is not None:
            await self._async_try({**reauth_entry.data, **user_input}, errors)
            if not errors:
                return self.async_update_reload_and_abort(
                    reauth_entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"ip_address": ip_address},
            errors=errors,
        )

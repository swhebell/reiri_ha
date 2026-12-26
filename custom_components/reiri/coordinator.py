"""DataUpdateCoordinator for Reiri integration."""
import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .reiri_client import ReiriClient, ReiriInvalidCredentialsError

_LOGGER = logging.getLogger(__name__)

# State arrives as pushes. The full list is only re-read to catch anything
# missed and to reconnect after a dropped connection.
RESYNC_INTERVAL = timedelta(seconds=60)
MAX_RETRY_INTERVAL = timedelta(minutes=5)


class ReiriDataUpdateCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Keep the state of all units current from pushes and a periodic resync."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: ReiriClient):
        """Initialize coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Reiri",
            update_interval=RESYNC_INTERVAL,
        )
        self.client = client
        self._consecutive_failures = 0
        # Last mode sent to each unit that may choose one: (mode, monotonic time)
        self.mode_requests: dict[str, tuple[str, float]] = {}
        client.set_push_callback(self._handle_push)

    @callback
    def _handle_push(self, points: dict[str, dict[str, Any]]) -> None:
        """Publish pushed state.

        Not async_set_updated_data(): that restarts the resync timer, and
        pushes are frequent enough that the resync would never run.
        """
        if self.data is None or not self.last_update_success:
            return  # a refresh is under way and will publish this state
        self.data = points
        self.async_update_listeners()

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Fetch the full state from the controller."""
        try:
            data = await self.client.get_point_list()
        except ReiriInvalidCredentialsError as err:
            # Stops polling and asks the user for new credentials.
            raise ConfigEntryAuthFailed(str(err)) from err
        except Exception as err:
            # Back off so reconnects do not exhaust the hub's session pool:
            # 60s, 120s, 240s, then every 5 minutes.
            self.update_interval = min(
                RESYNC_INTERVAL * 2**self._consecutive_failures, MAX_RETRY_INTERVAL
            )
            self._consecutive_failures = min(self._consecutive_failures + 1, 10)
            raise UpdateFailed(str(err)) from err
        self._consecutive_failures = 0
        self.update_interval = RESYNC_INTERVAL
        return data

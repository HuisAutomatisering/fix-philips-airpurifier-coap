"""Module containing the Coordinator class to manage data requests from the Philips API."""

import asyncio
from asyncio.tasks import Task
from collections.abc import Callable
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from .coap_client import CoAPClient
from .const import CONF_DEVICE_ID, DOMAIN, PhilipsApi
from .helpers import DEFAULT_MAX_AGE, clamp_max_age
from .timer import CallbackRunningException, Timer

_LOGGER = logging.getLogger(__name__)

# missed status updates before the device is asked whether it is still there
MISSED_PACKAGE_COUNT = 3
# seconds a single attempt to connect may take
CONNECT_TIMEOUT = 25
# seconds between two attempts while the device does not answer at all; the pause
# doubles from the first to the last value
RETRY_FIRST = 30
RETRY_MAX = 300
# seconds a device that answers may take for its first status; after that it can be
# used, with unknown values
FIRST_STATUS_TIMEOUT = 60
# seconds without news before a device that answers gets a new connection, in case it
# lost the old one (for example by a restart). Doubles from the first to the last value,
# because many new connections make some devices stop answering.
RENEW_FIRST = 600
RENEW_MAX = 3600
# longest pause in seconds between two checks of a silent device
CHECK_MAX = 600
# seconds one check may take before the next one replaces it
CHECK_LIMIT = 120
# seconds without any status before the user gets a repair issue
NO_STATUS_WARNING = 3600
# seconds without news after which the last status is no longer trusted
STATUS_EXPIRES = 24 * 3600
# seconds a command (including the library's own retries) may take
COMMAND_TIMEOUT = 15
# minimum pause in seconds between two commands, so the device is never flooded
COMMAND_MIN_INTERVAL = 0.3
# seconds closing the connection may take, so a silent device never holds up a stop
SHUTDOWN_TIMEOUT = 10

# repair issues, also the translation keys
ISSUE_NO_STATUS = "no_status"
ISSUE_WRONG_DEVICE = "wrong_device"


class Coordinator:
    """Class to coordinate the data requests from the Philips API."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: CoAPClient | None,
        host: str,
        status: dict[str, Any] | None,
    ) -> None:
        """Initialize the Coordinator.

        :param hass: HomeAssistant instance.
        :param entry: The config entry of the device.
        :param client: CoAPClient instance, or None when the device did not answer yet.
        :param host: Host address of the device, as used in a coap:// URI.
        :param status: Last known status of the device.
        """

        self.hass = hass
        self.entry = entry
        self.client = client
        self.host = host
        # a copy: the entities update it, and the original belongs to the config entry
        self.status = None if status is None else dict(status)

        self._listeners: list[CALLBACK_TYPE] = []
        self._task: Task | None = None

        self._check_task: Task | None = None
        self._timeout: int = DEFAULT_MAX_AGE
        # attempts to connect in a row that failed
        self._failures = 0
        # new connections since the last status
        self._renewals = 0

        # the device answers, so its entities can be used
        self._available = False
        # the status comes from the device itself, not from the day it was added
        self._status_known = False
        # another device answers at the address
        self._wrong_device = False
        # start of the time without a status, None while the device is away
        self._silent_since: float | None = None
        self._connected_at = 0.0
        # a device that is away is logged once at info level, repeats only at debug level
        self._connection_lost_logged = False
        # set by the first status from the device itself
        self.first_status = asyncio.Event()

        self._command_lock = asyncio.Lock()
        # a command got no answer on this connection
        self._command_ignored = False
        self._last_command = 0.0

        # set once the connection is closed; no reconnects happen after that
        self._closed = False

        self._timer = Timer(
            timeout=self._watchdog,
            callback=self.check_connection,
            autostart=True,
        )
        self._timer.setAutoRestart(True)

    @property
    def available(self) -> bool:
        """Return True while the device answers."""
        return self._available

    @property
    def closed(self) -> bool:
        """Return True once the connection to the device has been closed."""
        return self._closed

    @property
    def connection_info(self) -> dict[str, Any]:
        """Return the state of the connection, for the diagnostics."""
        return {
            "available": self._available,
            "status_known": self._status_known,
            "seconds_without_status": None if self._silent_since is None else round(self._silence),
            "new_connections_since_status": self._renewals,
            "failed_attempts": self._failures,
        }

    @property
    def _silence(self) -> float:
        """Seconds since the last status, or since the device started to answer."""
        return 0 if self._silent_since is None else time.monotonic() - self._silent_since

    @property
    def _watchdog(self) -> int:
        """Seconds without a status before the connection is checked."""
        return self._timeout * MISSED_PACKAGE_COUNT

    @callback
    def connection_lost(self, reason: str, error: BaseException | None = None) -> None:
        """Make the entities unavailable; log it once at info level, repeats at debug level.

        Never a warning: a purifier without power is normal.
        """
        if not self._connection_lost_logged:
            self._connection_lost_logged = True
            _LOGGER.info(
                "Lost connection to Philips device at %s (%s), reconnecting in the background",
                self.host,
                reason,
            )
        else:
            _LOGGER.debug("Philips device at %s is still not available (%s)", self.host, reason)
        if error is not None:
            _LOGGER.debug("Connection error details for %s", self.host, exc_info=error)
        self._status_known = False
        self._silent_since = None
        if self._available:
            self._available = False
            self._update_listeners()

    @callback
    def _connection_restored(self) -> None:
        """Make the entities available."""
        if self._connection_lost_logged:
            self._connection_lost_logged = False
            _LOGGER.info("Connection to Philips device at %s restored", self.host)
        self._available = True

    # --- repair issues ----------------------------------------------------------

    def _create_issue(self, issue: str) -> None:
        """Show a problem the user can solve under Settings > Repairs."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"{issue}_{self.entry.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=issue,
            translation_placeholders={"name": self.entry.title, "host": self.host},
        )

    def _delete_issues(self) -> None:
        """Remove the repair issues of this device."""
        for issue in (ISSUE_NO_STATUS, ISSUE_WRONG_DEVICE):
            ir.async_delete_issue(self.hass, DOMAIN, f"{issue}_{self.entry.entry_id}")

    # --- connection -------------------------------------------------------------

    async def shutdown(self) -> None:
        """Stop the watchdog and the observation, then close the device connection.

        Safe to call more than once: when Home Assistant stops, the connection is
        closed on the stop event, and a later unload finds nothing left to do.
        """

        if self._closed:
            return
        self._closed = True
        self._delete_issues()

        if self._check_task is not None:
            self._check_task.cancel()
            self._check_task = None

        self._timer.setAutoRestart(False)
        try:
            self._timer.cancel()
        except CallbackRunningException:
            # the callback only schedules a check, which now returns at once
            _LOGGER.debug("Watchdog for %s was firing during shutdown", self.host)

        self._stop_observing()
        await self._close_client()
        _LOGGER.debug("Connection to %s closed", self.host)

    async def check_connection(self) -> None:
        """Handle a time without a status (called by the timer)."""

        if self._closed:
            return

        if self._check_task is not None:
            self._check_task.cancel()
        # the check decides itself when the next one is; this is only the safety net
        self._timer.setTimeout(CHECK_LIMIT)
        self._check_task = asyncio.create_task(self._check_connection())

    async def _check_connection(self) -> None:
        """Find out whether a silent device is away, or just has no news."""

        if self._new_connection_needed() or not await self._device_answers():
            await self._connect()
            return
        self._device_is_silent()
        # soon enough to notice a device that loses its power
        self._timer.setTimeout(self._watchdog)

    def _new_connection_needed(self) -> bool:
        """Return True when asking the device would not be enough."""
        if self.client is None or self._task is None or self._task.done():
            return True
        connected = time.monotonic() - self._connected_at
        if self._command_ignored and connected >= FIRST_STATUS_TIMEOUT:
            return True
        limit = min(RENEW_FIRST * 2**self._renewals, RENEW_MAX)
        return min(self._silence, connected) >= limit

    async def _device_answers(self) -> bool:
        """Ask the device something simple, on the existing connection."""
        try:
            info = await self.client.get_info()
        # any error means the same: this connection does not work
        except Exception as ex:  # noqa: BLE001
            _LOGGER.debug("Philips device at %s does not answer: %r", self.host, ex)
            # a device that has just connected, but does not know this question, is fine
            return time.monotonic() - self._connected_at < 2 * FIRST_STATUS_TIMEOUT
        if not self._status_known:
            # never operate the wrong device when the router has mixed up the addresses
            device_id = info.get("device_id")
            if device_id is not None:
                self._wrong_device = device_id != self.entry.data[CONF_DEVICE_ID]
        return True

    @callback
    def _device_is_silent(self) -> None:
        """Handle a device that answers, but does not send a status.

        Most devices only send a status when something changes, so this is normal.
        """
        _LOGGER.debug(
            "Philips device at %s answers, but sent no status for %.0fs", self.host, self._silence
        )
        if self._wrong_device:
            return

        if self._status_known and self._silence >= STATUS_EXPIRES:
            self._status_known = False
            self._available = False
        if not self._available and self._silence >= FIRST_STATUS_TIMEOUT * 0.9:
            # the last values are too old, or from the day the device was added. Without
            # them everything is unknown, but the device can be operated, and then it
            # sends its status.
            self.status = {}
            self._connection_restored()
            self._update_listeners()
        if not self._status_known and self._silence >= NO_STATUS_WARNING:
            self._create_issue(ISSUE_NO_STATUS)

    async def _connect(self) -> None:
        """Replace the connection to the device."""

        self._stop_observing()
        try:
            # commands wait for the new connection
            async with self._command_lock:
                await self._close_client()
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    self.client = await CoAPClient.create(self.host)
        except TimeoutError:
            self.connection_lost("no answer")
        # logged (once at info level), the timer retries
        except Exception as ex:  # noqa: BLE001
            self.connection_lost(str(ex) or type(ex).__name__, ex)
        else:
            _LOGGER.debug("Reconnected to %s", self.host)
            self._failures = 0
            # only a device that has no news: one that was away starts all over again
            self._renewals = self._renewals + 1 if self._available else 0
            self._start_observing()
            if self._available:
                self._device_is_silent()
            return

        self._timer.setTimeout(min(RETRY_FIRST * 2**self._failures, RETRY_MAX))
        self._failures = min(self._failures + 1, 10)

    async def _close_client(self) -> None:
        """Close the old connection."""
        if self.client is None:
            return
        try:
            async with asyncio.timeout(SHUTDOWN_TIMEOUT):
                await self.client.shutdown()
        # the connection may already be broken; logged, not raised, so a stop or unload is
        # never blocked by a device that has gone away
        except Exception as ex:  # noqa: BLE001
            _LOGGER.debug("Ignoring error while closing connection to %s: %r", self.host, ex)
        self.client = None

    async def async_first_refresh(self) -> None:
        """Refresh the data for the first time."""

        try:
            status, max_age = await self.client.get_status()
            if not isinstance(status, dict):
                raise TypeError("unexpected status format")
            self.status = status
            self._timeout = clamp_max_age(max_age)
            self._timer.setTimeout(self._watchdog)
            _LOGGER.debug("finished first refresh for host %s", self.host)

        except Exception as ex:
            # Home Assistant itself logs that the entry is retried; keep the details at debug
            _LOGGER.debug("First refresh failed for host %s", self.host, exc_info=True)
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"host": self.host},
            ) from ex

    # --- commands ---------------------------------------------------------------

    async def async_set_control_values(self, data: dict[str, Any]) -> None:
        """Send a command to the device: one at a time, paced and with a timeout.

        Raises HomeAssistantError when the device does not confirm the command.
        """
        name = self.entry.title

        async with self._command_lock:
            wait = COMMAND_MIN_INTERVAL - (time.monotonic() - self._last_command)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                if self.client is None:
                    raise ConnectionError("not connected")
                async with asyncio.timeout(COMMAND_TIMEOUT):
                    confirmed = await self.client.set_control_values(data=data)
            except TimeoutError as ex:
                self._command_ignored = True
                if not self._closed:
                    # do not wait for the next check: the device may be away
                    self._timer.setTimeout(1)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="command_timeout",
                    translation_placeholders={"name": name, "seconds": str(COMMAND_TIMEOUT)},
                ) from ex
            except Exception as ex:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="command_failed",
                    translation_placeholders={
                        "name": name,
                        "error": str(ex) or type(ex).__name__,
                    },
                ) from ex
            finally:
                self._last_command = time.monotonic()

        if not confirmed:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_refused",
                translation_placeholders={"name": name},
            )

    async def async_set_control_value(self, key: str, value: Any) -> None:
        """Send a single value to the device."""
        await self.async_set_control_values({key: value})

    # --- status updates ---------------------------------------------------------

    @callback
    def async_add_listener(self, update_callback: CALLBACK_TYPE) -> Callable[[], None]:
        """Listen for data updates."""

        start_observing = not self._listeners
        self._listeners.append(update_callback)

        if start_observing:
            self._start_observing()

        @callback
        def remove_listener() -> None:
            """Remove update listener."""
            self.async_remove_listener(update_callback)

        return remove_listener

    @callback
    def async_remove_listener(self, update_callback: CALLBACK_TYPE) -> None:
        """Remove data update."""

        self._listeners.remove(update_callback)

        if not self._listeners:
            self._stop_observing()

    @callback
    def _update_listeners(self) -> None:
        """Let the entities write their new state."""
        for update_callback in self._listeners:
            update_callback()

    async def _async_observe_status(self) -> None:
        """Observe the status of the device."""

        try:
            async for status in self.client.observe_status():
                self._handle_status(status)
        # logged; no more status means that the watchdog reconnects
        except Exception as ex:  # noqa: BLE001
            _LOGGER.debug("Status updates from %s stopped: %r", self.host, ex)

    @callback
    def _handle_status(self, status: Any) -> None:
        """Store a status from the device and update the entities."""
        if not isinstance(status, dict):
            _LOGGER.debug("Ignoring unexpected status from %s: %s", self.host, type(status))
            return

        expected = self.entry.data[CONF_DEVICE_ID]
        self._wrong_device = status.get(PhilipsApi.DEVICE_ID, expected) != expected
        if self._wrong_device:
            # the router gave the address to another purifier: never show or control that one
            self._create_issue(ISSUE_WRONG_DEVICE)
            self.connection_lost("another Philips device answers at this address")
            self._silent_since = time.monotonic()
            return

        self.status = status
        self._silent_since = time.monotonic()
        self._failures = 0
        self._renewals = 0
        self._connection_restored()
        if not self._status_known:
            self._status_known = True
            self.first_status.set()
            self._delete_issues()
        self._timer.setTimeout(self._watchdog)
        self._update_listeners()

    def _stop_observing(self) -> None:
        """Stop listening to the status updates."""
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def _start_observing(self) -> None:
        """Listen to the status updates on a new connection."""

        self._stop_observing()

        if self.client is None:
            # the device did not answer during setup: try again in the background
            self._timer.setTimeout(RETRY_FIRST)
            return

        self._connected_at = time.monotonic()
        self._command_ignored = False
        if self._silent_since is None:
            # the device just started to answer
            self._silent_since = self._connected_at
        self._task = asyncio.create_task(self._async_observe_status())
        if self._available:
            self._timer.setTimeout(min(self._watchdog * 2**self._renewals, CHECK_MAX))
        else:
            self._timer.setTimeout(FIRST_STATUS_TIMEOUT)

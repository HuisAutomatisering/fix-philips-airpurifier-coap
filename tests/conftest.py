"""Shared fixtures for Philips AirPurifier CoAP tests."""

import asyncio
from collections.abc import AsyncGenerator, Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.philips_airpurifier_local.const import DOMAIN
from homeassistant.core import HomeAssistant

from .const import DEVICE_ID, ENTRY_DATA, MAC, STATUS_AC2889

DOMAIN_MODULE = "custom_components.philips_airpurifier_local"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations for all tests."""


@pytest.fixture(autouse=True)
def mock_http_frontend(hass: HomeAssistant) -> None:
    """Mark the http and frontend dependencies as loaded.

    The integration only needs them to serve its icons; the icon setup itself
    (async_setup) is patched in the tests that load the integration.
    """
    hass.config.components.add("http")
    hass.config.components.add("frontend")


def make_entry(
    hass: HomeAssistant, data: dict[str, Any] | None = None, **kwargs: Any
) -> MockConfigEntry:
    """Add a config entry for the test device."""
    entry = MockConfigEntry(
        **{
            "domain": DOMAIN,
            "unique_id": DEVICE_ID,
            "title": "AC2889/10 Bedroom",
            "data": {**ENTRY_DATA, **(data or {})},
            "minor_version": 2,
            **kwargs,
        }
    )
    entry.add_to_hass(hass)
    return entry


def make_client(status: dict[str, Any] | None = None) -> MagicMock:
    """Return a mocked CoAPClient."""
    status = status if status is not None else STATUS_AC2889
    client = MagicMock()
    client.get_status = AsyncMock(return_value=(dict(status), 60))
    client.shutdown = AsyncMock()
    client.set_control_values = AsyncMock(return_value=True)
    client.get_info = AsyncMock(return_value={"device_id": DEVICE_ID})

    async def _observe() -> AsyncGenerator[dict[str, Any]]:
        yield dict(status)
        # keep the observation open until the coordinator cancels it
        await asyncio.Event().wait()

    client.observe_status = _observe
    return client


@pytest.fixture
def mock_flow_client() -> Generator[MagicMock]:
    """Patch the CoAP client used by the config flow."""
    client = make_client()
    with patch(
        f"{DOMAIN_MODULE}.config_flow.CoAPClient.create",
        new=AsyncMock(return_value=client),
    ) as create:
        create.client = client
        yield create


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Prevent the config entry from being set up during config flow tests."""
    with (
        patch(f"{DOMAIN_MODULE}.async_setup", return_value=True),
        patch(f"{DOMAIN_MODULE}.async_setup_entry", return_value=True) as setup_entry,
    ):
        yield setup_entry


@pytest.fixture
def mock_integration_client() -> Generator[MagicMock]:
    """Patch the CoAP client and MAC lookup used when the integration is set up."""
    client = make_client()
    with (
        patch(f"{DOMAIN_MODULE}.async_setup", return_value=True),
        patch(f"{DOMAIN_MODULE}.async_get_mac_address_from_host", new=AsyncMock(return_value=MAC)),
        # __init__ and the coordinator share the same CoAPClient class
        patch(
            f"{DOMAIN_MODULE}.CoAPClient.create",
            new=AsyncMock(return_value=client),
        ) as create,
    ):
        create.client = client
        yield create


class LiveClient:
    """A device client that keeps its own status, confirms commands and pushes updates."""

    def __init__(self, status: dict[str, Any]) -> None:
        """Initialize with the status the device reports."""
        self.status = dict(status)
        self.commands: list[dict[str, Any]] = []
        self.shutdown = AsyncMock()
        self.get_info = AsyncMock(return_value={"device_id": DEVICE_ID})
        self._updates: asyncio.Queue[dict[str, Any] | Exception] = asyncio.Queue()
        self.push()

    def push(self, **changes: Any) -> None:
        """Send the status, with changes, to Home Assistant."""
        self.status.update(changes)
        self._updates.put_nowait(dict(self.status))

    def fail(self, error: Exception) -> None:
        """Let the status updates end with an error."""
        self._updates.put_nowait(error)

    async def observe_status(self) -> AsyncGenerator[dict[str, Any]]:
        """Yield every status the device sends."""
        while True:
            update = await self._updates.get()
            if isinstance(update, Exception):
                raise update
            yield update

    async def set_control_values(self, data: dict[str, Any]) -> bool:
        """Accept a command, like a device that works."""
        self.commands.append(dict(data))
        self.push(**data)
        return True


@pytest.fixture
def mock_connect() -> Generator[AsyncMock]:
    """Patch how a connection is made; set return_value to a LiveClient."""
    with (
        patch(f"{DOMAIN_MODULE}.async_setup", return_value=True),
        patch(f"{DOMAIN_MODULE}.async_get_mac_address_from_host", new=AsyncMock(return_value=MAC)),
        patch(f"{DOMAIN_MODULE}.coordinator.COMMAND_MIN_INTERVAL", 0),
        patch(f"{DOMAIN_MODULE}.CoAPClient.create", new=AsyncMock()) as connect,
    ):
        yield connect

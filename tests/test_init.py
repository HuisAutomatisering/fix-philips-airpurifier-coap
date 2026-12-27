"""Tests for setting up and unloading the Philips AirPurifier integration."""

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.philips_airpurifier_local.const import CONF_MODEL, CONF_STATUS, DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .conftest import make_entry
from .const import DEVICE_ID, ENTRY_DATA, NEW_HOST, STATUS_AC2889


def _old_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Add an entry from the time that the status was not stored yet."""
    data = {key: value for key, value in ENTRY_DATA.items() if key != CONF_STATUS}
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DEVICE_ID, title="AC2889 Bedroom", data=data)
    entry.add_to_hass(hass)
    return entry


async def test_setup_and_unload(hass: HomeAssistant, mock_integration_client: AsyncMock) -> None:
    """Test the integration sets up its entities and unloads cleanly."""
    entry = make_entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.device_information.device_id == DEVICE_ID
    assert hass.states.async_entity_ids("fan")
    # Philips (pap:) icons are set from code, icons.json only holds MDI fallbacks
    assert any(
        state.attributes.get("icon") == "pap:light_dimming_button"
        for state in hass.states.async_all("light")
    )

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert (DOMAIN, DEVICE_ID) in device.identifiers
    assert device.model == "AC2889/10"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    mock_integration_client.client.shutdown.assert_awaited()


async def test_setup_retry_when_unreachable(
    hass: HomeAssistant, mock_integration_client: AsyncMock
) -> None:
    """An old entry is retried when the device cannot be reached: its entities are unknown."""
    mock_integration_client.side_effect = OSError("unreachable")
    entry = _old_entry(hass)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "cannot_connect"


async def test_unsupported_model(hass: HomeAssistant, mock_integration_client: AsyncMock) -> None:
    """An entry with a model this version does not know fails with a clear reason."""
    entry = make_entry(hass, {CONF_MODEL: "XX9999"})

    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "model_unsupported"
    mock_integration_client.assert_not_awaited()


@pytest.mark.parametrize(
    ("options", "host"), [({CONF_HOST: NEW_HOST}, NEW_HOST), ({}, ENTRY_DATA[CONF_HOST])]
)
async def test_migrate_address_from_options(
    hass: HomeAssistant,
    mock_integration_client: AsyncMock,
    options: dict[str, str],
    host: str,
) -> None:
    """An address that was changed under Configure moves to the entry data."""
    entry = make_entry(hass, options=options, minor_version=1)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == 2
    assert entry.data[CONF_HOST] == host
    assert entry.options == {}
    mock_integration_client.assert_awaited_once_with(host)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_entry_of_a_newer_version(
    hass: HomeAssistant, mock_integration_client: AsyncMock
) -> None:
    """An entry made by a newer, incompatible version is left alone."""
    entry = make_entry(hass, version=2)

    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_setup_fetches_missing_status(
    hass: HomeAssistant, mock_integration_client: AsyncMock
) -> None:
    """Test an old entry without stored status fetches and stores it."""
    entry = _old_entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_STATUS] == STATUS_AC2889

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_retry_when_status_fails(
    hass: HomeAssistant, mock_integration_client: AsyncMock
) -> None:
    """Test setup is retried and the client released when the first status fails."""
    client = mock_integration_client.client
    client.get_status = AsyncMock(side_effect=OSError("no answer"))
    entry = _old_entry(hass)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    client.shutdown.assert_awaited_once()


async def test_stop_event_closes_connection(
    hass: HomeAssistant, mock_integration_client: AsyncMock
) -> None:
    """Stopping Home Assistant closes the device connection; the entry stays loaded."""
    client = mock_integration_client.client
    entry = make_entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client.shutdown.assert_not_awaited()

    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()

    client.shutdown.assert_awaited_once()
    assert entry.runtime_data.coordinator.closed
    # Home Assistant does not unload entries on stop, and neither does the integration
    assert entry.state is ConfigEntryState.LOADED

    # a second stop event and a later unload do not close the connection again
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    client.shutdown.assert_awaited_once()


async def test_unload_removes_stop_listener(
    hass: HomeAssistant, mock_integration_client: AsyncMock
) -> None:
    """After an unload the integration no longer reacts to the stop event."""
    entry = make_entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    mock_integration_client.client.shutdown.assert_awaited_once()

    with patch.object(coordinator, "shutdown", new=AsyncMock()) as shutdown:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()
    shutdown.assert_not_awaited()

"""Tests for a device that is away, silent or not the right one, and for failed commands."""

import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.philips_airpurifier_local import coordinator as coord_module
from custom_components.philips_airpurifier_local.const import DOMAIN
from custom_components.philips_airpurifier_local.coordinator import Coordinator
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from .conftest import DOMAIN_MODULE, LiveClient, make_entry
from .const import DEVICE_ID, MAC, OTHER_DEVICE_ID, STATUS_AC2889

FAN = "fan.bedroom"
PM25 = "sensor.bedroom_pm2_5"


async def _setup(hass: HomeAssistant) -> tuple[MockConfigEntry, Coordinator]:
    """Set up the test device and return its entry and coordinator."""
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry, entry.runtime_data.coordinator


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


def _logged(caplog: pytest.LogCaptureFixture, level: int, text: str) -> int:
    """Count the messages of the coordinator with a level and text."""
    return sum(
        record.levelno == level and text in record.getMessage()
        for record in caplog.records
        if record.name == f"{DOMAIN_MODULE}.coordinator"
    )


async def _check(hass: HomeAssistant, coordinator: Coordinator, silence: float = 0) -> None:
    """Let the watchdog expire after some extra time without a status, and wait for the check."""
    coordinator._connected_at -= silence
    if coordinator._silent_since is not None:
        coordinator._silent_since -= silence
    await coordinator.check_connection()
    assert coordinator._check_task is not None
    await coordinator._check_task
    await hass.async_block_till_done()


async def test_stored_status_is_not_shown_as_live(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """Entities wait for the first status instead of showing the one from the day of setup."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    client._updates.get_nowait()  # the device takes its time

    entry, _ = await _setup(hass)
    assert _state(hass, FAN) == STATE_UNAVAILABLE
    assert _state(hass, PM25) == STATE_UNAVAILABLE

    client.push(pm25=12)
    await hass.async_block_till_done()
    assert _state(hass, FAN) == STATE_ON
    assert _state(hass, PM25) == "12"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_unplugged_device_is_unavailable_and_comes_back(
    hass: HomeAssistant, mock_connect: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A device that is off at startup is unavailable, not a failed setup, and logged once."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    mock_connect.side_effect = OSError("no route")

    entry, coordinator = await _setup(hass)
    assert coordinator._timer._timeout == coord_module.RETRY_FIRST
    delays = []
    for _ in range(6):
        await _check(hass, coordinator)
        delays.append(coordinator._timer._timeout)
    assert delays == [30, 60, 120, 240, 300, 300]
    assert _state(hass, FAN) == STATE_UNAVAILABLE
    assert _logged(caplog, logging.INFO, "Lost connection") == 1
    assert _logged(caplog, logging.WARNING, "") == 0

    mock_connect.side_effect = None
    mock_connect.return_value = LiveClient(STATUS_AC2889)
    await _check(hass, coordinator)
    assert _state(hass, FAN) == STATE_ON
    assert _logged(caplog, logging.INFO, "restored") == 1
    assert not ir.async_get(hass).issues
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_device_info_is_completed_later(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """What was unknown during setup is added when the device answers."""
    mock_connect.side_effect = OSError("no route")
    look_up_mac = f"{DOMAIN_MODULE}.async_get_mac_address_from_host"
    with patch(look_up_mac, new=AsyncMock(return_value=None)):
        entry, coordinator = await _setup(hass)
    registry = dr.async_get(hass)
    (device,) = dr.async_entries_for_config_entry(registry, entry.entry_id)
    assert not device.connections

    mock_connect.side_effect = None
    mock_connect.return_value = LiveClient({**STATUS_AC2889, "WifiVersion": "new@2.0"})
    await _check(hass, coordinator)
    await hass.async_block_till_done(wait_background_tasks=True)

    updated = registry.async_get(device.id)
    assert updated is not None
    assert updated.connections == {(dr.CONNECTION_NETWORK_MAC, dr.format_mac(MAC))}
    assert updated.sw_version == "new@2.0"
    assert (updated.name, updated.model) == (device.name, device.model)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_lost_device_becomes_unavailable(
    hass: HomeAssistant, mock_connect: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A device that disappears no longer shows its last values."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, coordinator = await _setup(hass)
    assert _state(hass, PM25) == "5"

    # the updates stop: a new connection is made, nothing is wrong as long as that works
    client.fail(OSError("network down"))
    await hass.async_block_till_done()
    assert _logged(caplog, logging.DEBUG, "network down") == 1
    client.push()
    await _check(hass, coordinator)
    assert mock_connect.await_count == 2
    assert _state(hass, PM25) == "5"
    assert _logged(caplog, logging.INFO, "") == 0

    # now the device is really gone
    client.get_info.side_effect = TimeoutError
    mock_connect.side_effect = TimeoutError
    await _check(hass, coordinator, silence=180)
    assert _state(hass, PM25) == STATE_UNAVAILABLE
    assert _logged(caplog, logging.INFO, "Lost connection") == 1
    assert _logged(caplog, logging.WARNING, "") == 0
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_device_without_news_stays_available(
    hass: HomeAssistant, mock_connect: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A device only sends a status when something changes: silence is not a problem."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, coordinator = await _setup(hass)

    # the device answers a simple question, so the connection is left alone
    for _ in range(3):
        await _check(hass, coordinator, silence=180)
        assert _state(hass, PM25) == "5"
        assert coordinator._timer._timeout == 180
    assert mock_connect.await_count == 1

    # after ten minutes a new connection is made, and after that less and less often
    connections = []
    for _ in range(40):
        await _check(hass, coordinator, silence=600)
        connections.append(mock_connect.await_count)
    assert connections[:8] == [2, 2, 3, 3, 3, 3, 4, 4]
    assert connections[-1] == 9
    assert _state(hass, PM25) == "5"
    assert _state(hass, FAN) == STATE_ON

    # it can be operated all the time, and a status brings everything back to normal
    await hass.services.async_call("fan", "turn_off", {"entity_id": FAN}, blocking=True)
    await hass.async_block_till_done()
    assert client.commands == [{"pwr": "0"}]
    assert _state(hass, FAN) == STATE_OFF
    assert coordinator.connection_info["new_connections_since_status"] == 0
    assert _logged(caplog, logging.INFO, "") == 0
    assert not ir.async_get(hass).issues
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_old_values_are_not_trusted_forever(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """After a day without news the values are unknown, and the user is told."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, coordinator = await _setup(hass)
    issues = ir.async_get(hass)

    await _check(hass, coordinator, silence=coord_module.STATUS_EXPIRES - 60)
    assert _state(hass, PM25) == "5"
    assert not issues.issues
    await _check(hass, coordinator, silence=60)
    assert _state(hass, PM25) == STATE_UNKNOWN
    assert _state(hass, FAN) == STATE_UNKNOWN
    assert issues.async_get_issue(DOMAIN, f"no_status_{entry.entry_id}") is not None

    client.push(pm25=8)
    await hass.async_block_till_done()
    assert _state(hass, PM25) == "8"
    assert not issues.issues
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_silent_device_can_be_operated_after_a_restart(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """Without a first status everything is unknown, but the device can be used."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    client._updates.get_nowait()  # nothing changes, so the device sends nothing
    entry, coordinator = await _setup(hass)
    assert _state(hass, FAN) == STATE_UNAVAILABLE
    assert coordinator._timer._timeout == coord_module.FIRST_STATUS_TIMEOUT

    # a check that comes too soon changes nothing
    await _check(hass, coordinator)
    assert _state(hass, FAN) == STATE_UNAVAILABLE

    await _check(hass, coordinator, silence=coord_module.FIRST_STATUS_TIMEOUT)
    for state in hass.states.async_all():
        assert state.state == STATE_UNKNOWN, state.entity_id
    assert not ir.async_get(hass).issues

    # after an hour the user is told what to do
    await _check(hass, coordinator, silence=coord_module.NO_STATUS_WARNING)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"no_status_{entry.entry_id}")
    assert issue is not None
    assert issue.translation_placeholders == {"name": entry.title, "host": coordinator.host}

    # operating the device is enough to get its status
    await hass.services.async_call("fan", "turn_on", {"entity_id": FAN}, blocking=True)
    await hass.async_block_till_done()
    assert client.commands == [{"pwr": "1"}]
    assert _state(hass, FAN) == STATE_ON
    assert _state(hass, PM25) == "5"
    assert not ir.async_get(hass).issues
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_silent_device_that_does_not_know_the_question(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """A device that only answers a new connection is not away either."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    client.get_info.side_effect = TimeoutError
    entry, coordinator = await _setup(hass)

    delays = []
    for _ in range(4):
        await _check(hass, coordinator, silence=180)
        delays.append(coordinator._timer._timeout)
        assert _state(hass, PM25) == "5"
    assert mock_connect.await_count == 5
    assert delays == [360, 600, 600, 600]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_silent_other_device_is_never_operated(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """The address belongs to another purifier, which has no news either."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    client._updates.get_nowait()
    client.get_info.return_value = {"device_id": OTHER_DEVICE_ID}
    entry, coordinator = await _setup(hass)

    for silence in (60, 3600, 60):
        await _check(hass, coordinator, silence=silence)
        assert _state(hass, FAN) == STATE_UNAVAILABLE

    # a device that does not tell its id: the last answer stays valid
    client.get_info.return_value = {}
    await _check(hass, coordinator, silence=60)
    assert _state(hass, FAN) == STATE_UNAVAILABLE
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_ignored_command_gives_a_new_connection(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """A device that restarted unnoticed may ignore commands until it is contacted again."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, coordinator = await _setup(hass)

    client.set_control_values = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call("fan", "turn_off", {"entity_id": FAN}, blocking=True)
    assert error.value.translation_key == "command_timeout"
    assert coordinator._timer._timeout == 1

    # not right after connecting: many connections make some devices stop answering
    await _check(hass, coordinator)
    assert mock_connect.await_count == 1
    await _check(hass, coordinator, silence=60)
    assert mock_connect.await_count == 2
    await _check(hass, coordinator, silence=60)
    assert mock_connect.await_count == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_command_waits_for_the_new_connection(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """A command during a reconnect is not lost."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, coordinator = await _setup(hass)

    connected = asyncio.Event()
    new_client = LiveClient(STATUS_AC2889)

    async def _slow(host: str) -> LiveClient:
        await connected.wait()
        return new_client

    mock_connect.side_effect = _slow
    coordinator._connected_at -= 600
    coordinator._silent_since -= 600
    await coordinator.check_connection()
    await asyncio.sleep(0)
    command = asyncio.ensure_future(coordinator.async_set_control_value("pwr", "0"))
    await asyncio.sleep(0)
    connected.set()
    await command
    assert (client.commands, new_client.commands) == ([], [{"pwr": "0"}])
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_other_device_at_the_address(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """Another purifier at the address is never shown as this one."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, coordinator = await _setup(hass)
    issue_id = f"wrong_device_{entry.entry_id}"
    issues = ir.async_get(hass)

    client.push(DeviceId=OTHER_DEVICE_ID, pm25=99)
    await hass.async_block_till_done()
    assert _state(hass, PM25) == STATE_UNAVAILABLE
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    client.get_info.return_value = {"device_id": OTHER_DEVICE_ID}
    await _check(hass, coordinator, silence=180)
    assert _state(hass, PM25) == STATE_UNAVAILABLE

    client.push(DeviceId=DEVICE_ID, pm25=6)
    await hass.async_block_till_done()
    assert _state(hass, PM25) == "6"
    assert issues.async_get_issue(DOMAIN, issue_id) is None

    # an issue does not outlive the entry
    client.push(DeviceId=OTHER_DEVICE_ID)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id) is None


async def test_failed_command_keeps_the_old_state(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """A refused command raises an error, and Home Assistant does not pretend that it worked."""
    client = mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry, _ = await _setup(hass)

    client.set_control_values = AsyncMock(return_value=False)
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call("fan", "turn_off", {"entity_id": FAN}, blocking=True)
    assert error.value.translation_key == "command_refused"
    assert _state(hass, FAN) == STATE_ON

    del client.set_control_values
    await hass.services.async_call("fan", "turn_off", {"entity_id": FAN}, blocking=True)
    assert _state(hass, FAN) == STATE_OFF
    # the status that is stored in the entry is not touched
    assert entry.data["status"] == STATUS_AC2889
    assert await hass.config_entries.async_unload(entry.entry_id)

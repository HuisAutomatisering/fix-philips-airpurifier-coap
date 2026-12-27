"""The integration only talks to the configured purifier.

The runtime half of the "local only" badge: the integration's real client
(coap_client.py, encrypted CoAP over UDP) runs against a fake purifier on a
loopback address. Every connection and datagram the integration makes during
the config flow, setup, push updates and commands is recorded and must go to
the configured host on port 5683. The static half is scripts/check_local_only.py,
which is tested here as well.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
import importlib.util
import json
from pathlib import Path
import shutil
import socket
from typing import Any
from unittest.mock import patch

from aiocoap import NON, Context
import pytest
import pytest_socket

import custom_components.philips_airpurifier_local.coap_client as client_module
from custom_components.philips_airpurifier_local.coap_client import CoAPClient
from custom_components.philips_airpurifier_local.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import DOMAIN_MODULE
from .const import STATUS_AC2889
from .fake_device import COAP_PORT, FakePhilipsDevice, start_fake_device

ROOT = Path(__file__).resolve().parents[1]
FAKE_HOST = "127.0.0.2"


def _load_checker() -> Any:
    spec = importlib.util.spec_from_file_location(
        "check_local_only", ROOT / "scripts" / "check_local_only.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def expected_lingering_timers() -> bool:
    """aiocoap may keep protocol timers (message deduplication) briefly after shutdown."""
    return True


@pytest.fixture
async def fake_device(
    socket_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[tuple[FakePhilipsDevice, list[tuple[str, int]]]]:
    """Start the fake purifier and record every destination the integration uses."""
    pytest_socket.socket_allow_hosts(["127.0.0.1", FAKE_HOST])
    transport, device = await start_fake_device(dict(STATUS_AC2889), host=FAKE_HOST)
    destinations: list[tuple[str, int]] = []
    real_connect = socket.socket.connect
    real_sendto = socket.socket.sendto

    def _is_fake_device(sock: socket.socket) -> bool:
        try:
            return tuple(sock.getsockname()[:2]) == (FAKE_HOST, COAP_PORT)
        except OSError:
            return False

    def _record(sock: socket.socket, address: Any) -> None:
        if isinstance(address, tuple) and not _is_fake_device(sock):
            destinations.append((address[0], address[1]))

    def connect(self: socket.socket, address: Any) -> Any:
        _record(self, address)
        return real_connect(self, address)

    def sendto(self: socket.socket, data: bytes, *args: Any) -> Any:
        _record(self, args[-1])
        return real_sendto(self, data, *args)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "sendto", sendto)
    # the fake device needs no pause; the tests about the pause set their own times
    monkeypatch.setattr(client_module, "STATUS_PAUSE", 0)
    yield device, destinations
    transport.close()


async def _wait_for(condition: Any, timeout: float = 5) -> None:
    """Wait until condition() is true."""
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.05)


# aiocoap warns when requests are built in a way it will stop supporting
@pytest.mark.filterwarnings("error:Initializing messages")
async def test_all_traffic_goes_to_the_device(
    hass: HomeAssistant,
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
) -> None:
    """Config flow, setup, push updates and commands only reach the configured purifier."""
    device, destinations = fake_device

    # the icon files are served by Home Assistant's own web server, not needed here
    with patch(f"{DOMAIN_MODULE}.async_setup", return_value=True):
        # config flow: connection test with the real client
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data={CONF_HOST: FAKE_HOST}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]

        # setup: MAC lookup, connection and status observation
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        coordinator = entry.runtime_data.coordinator

        # push updates (this device pushes instead of being polled)
        device.push(pm25=42)
        await _wait_for(lambda: (coordinator.status or {}).get("pm25") == 42)

        # command
        fan = hass.states.async_entity_ids("fan")[0]
        await hass.services.async_call("fan", "turn_off", {"entity_id": fan}, blocking=True)
        assert device.commands == [{"pwr": "0"}]
        await _wait_for(lambda: (coordinator.status or {}).get("pwr") == "0")

        # the check after a time without news
        await coordinator.check_connection()
        await coordinator._check_task
        assert coordinator.available

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    assert {path for path, _ in device.requests} == {
        "/sys/dev/sync",
        "/sys/dev/status",
        "/sys/dev/control",
        "/sys/dev/info",
    }
    assert device.request_types == {NON}, "Philips devices expect non-confirmable requests"
    assert set(destinations) == {(FAKE_HOST, COAP_PORT)}


@pytest.mark.filterwarnings("error:Initializing messages")
async def test_refused_command_is_synced_and_repeated(
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
) -> None:
    """A refused command syncs the counter once and is repeated, up to the limit."""
    device, _ = fake_device
    client = await CoAPClient.create(FAKE_HOST)
    try:
        device.requests.clear()
        device.refuse_commands = 2
        assert await client.set_control_values({"pwr": "0"}) is True
        assert device.commands == [{"pwr": "0"}]
        assert [path.rsplit("/", 1)[1] for path, _ in device.requests] == [
            "control",
            "sync",
            "control",
            "control",
        ]

        device.refuse_commands = 10
        assert await client.set_control_values({"pwr": "1"}, retry_count=1) is False
        assert device.commands == [{"pwr": "0"}]
    finally:
        await client.shutdown()


async def test_no_connection_left_open_when_device_is_silent(
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
) -> None:
    """A device that does not answer the first message leaves no open connection behind."""
    device, _ = fake_device
    device.silent = True
    shutdown = Context.shutdown
    with patch.object(Context, "shutdown", autospec=True, side_effect=shutdown) as closed:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.2):
                await CoAPClient.create(FAKE_HOST)
        closed.assert_awaited_once()
    assert [path for path, _ in device.requests] == ["/sys/dev/sync"]


async def test_status_is_requested_after_a_pause(
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Some devices stop answering when the status is requested right after the sync."""
    device, _ = fake_device
    device.status_ignored_after_sync = 0.2

    # without a pause such a device is lost, also for the repeated requests
    monkeypatch.setattr(client_module, "STATUS_REPEAT", 0.1)
    monkeypatch.setattr(client_module, "STATUS_TIMEOUT", 0.6)
    client = await CoAPClient.create(FAKE_HOST)
    with pytest.raises(TimeoutError):
        await client.get_status()
    await client.shutdown()

    # with a pause it answers, both for a single status and for the updates
    device.silent = False
    monkeypatch.setattr(client_module, "STATUS_PAUSE", 0.3)
    client = await CoAPClient.create(FAKE_HOST)
    try:
        status, max_age = await client.get_status()
        assert (status["DeviceId"], max_age) == (STATUS_AC2889["DeviceId"], 60)
        async with aclosing(client.observe_status()) as updates:
            assert (await anext(updates))["DeviceId"] == STATUS_AC2889["DeviceId"]
            device.push(pm25=7)
            assert (await anext(updates))["pm25"] == 7
    finally:
        await client.shutdown()


async def test_lost_status_request_is_repeated(
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lost request is repeated on the same connection; late answers are welcome too."""
    device, _ = fake_device
    monkeypatch.setattr(client_module, "STATUS_REPEAT", 0.1)
    monkeypatch.setattr(client_module, "OBSERVE_REPEAT", 0.1)
    monkeypatch.setattr(client_module, "OBSERVE_REPEAT_MAX", 0.2)

    def status_requests() -> list[tuple[str, int]]:
        return [address for path, address in device.requests if path == "/sys/dev/status"]

    client = await CoAPClient.create(FAKE_HOST)
    try:
        # the second request is answered
        device.status_requests_to_drop = 1
        await client.get_status()
        assert len(status_requests()) == 2
        assert len(set(status_requests())) == 1

        # no request is answered, then one of the last three is, late; the pauses grow
        device.requests.clear()
        device.dropped.clear()
        device.status_requests_to_drop = 99
        async with aclosing(client.observe_status()) as updates:
            answer = asyncio.ensure_future(anext(updates))
            await asyncio.sleep(0.8)
            assert 4 <= len(status_requests()) <= 5  # after 0, 0.1, 0.3, 0.5 and 0.7 seconds
            assert not answer.done()
            device.dropped = device.dropped[-2:-1]
            device.answer_late()
            assert (await answer)["DeviceId"] == STATUS_AC2889["DeviceId"]
        assert device.resets == 0
    finally:
        await client.shutdown()


async def test_subscription_is_renewed(
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a while without news the status is requested again, on the same connection."""
    device, _ = fake_device
    device.max_age = 0
    monkeypatch.setattr(client_module, "clamp_max_age", lambda _: 0)
    monkeypatch.setattr(client_module, "RENEW_MARGIN", 0.1)

    client = await CoAPClient.create(FAKE_HOST)
    try:
        async with aclosing(client.observe_status()) as updates:
            await anext(updates)
            device.forget_observers()  # as some devices do after a few minutes
            device.only_changes = True  # and the new request is not answered right away
            update = asyncio.ensure_future(anext(updates))
            await asyncio.sleep(0.25)
            assert not update.done()
            device.push(pm25=9)
            assert (await update)["pm25"] == 9
            # a damaged status is skipped, it does not end the updates
            device.damaged = 1
            device.push(pm25=10)
            device.push(pm25=11)
            assert (await anext(updates))["pm25"] == 11
        assert [path for path, _ in device.requests].count("/sys/dev/sync") == 1
        assert len({address for _, address in device.requests}) == 1
    finally:
        await client.shutdown()


async def test_info_shows_that_a_device_is_there(
    fake_device: tuple[FakePhilipsDevice, list[tuple[str, int]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Any answer is good; only a device that says nothing is away."""
    device, _ = fake_device
    monkeypatch.setattr(client_module, "INFO_WAITS", (0.1, 0.1))
    client = await CoAPClient.create(FAKE_HOST)
    try:
        assert (await client.get_info())["device_id"] == STATUS_AC2889["DeviceId"]
        device.info = None  # "not found"
        assert await client.get_info() == {}
        device.info = ["something", "else"]  # type: ignore[assignment]
        assert await client.get_info() == {}
        device.silent = True
        device.requests.clear()
        with pytest.raises(TimeoutError):
            await client.get_info()
        assert len(device.requests) == 2
    finally:
        await client.shutdown()


def test_static_check_passes() -> None:
    """The integration passes scripts/check_local_only.py."""
    checker = _load_checker()
    assert checker.main(["check_local_only.py"]) == 0


def test_static_check_catches_leaks(tmp_path: Path) -> None:
    """The check fails on an integration that could send data elsewhere."""
    checker = _load_checker()
    leaky = tmp_path / "leaky"
    shutil.copytree(ROOT / "custom_components" / "philips_airpurifier_local", leaky)

    manifest = json.loads((leaky / "manifest.json").read_text())
    manifest.update(
        iot_class="cloud_polling",
        requirements=[*manifest["requirements"], "phonehome==1.0"],
        dependencies=[*manifest["dependencies"], "cloud"],
    )
    (leaky / "manifest.json").write_text(json.dumps(manifest))

    # the device client with another port, and an icon list without login
    coordinator = leaky / "coordinator.py"
    coordinator.write_text(
        coordinator.read_text().replace(
            "CoAPClient.create(self.host)", "CoAPClient.create(self.host, port=5684)"
        )
    )
    init = leaky / "__init__.py"
    init.write_text(init.read_text().replace("requires_auth = True", "requires_auth = False"))

    # the client file opening connections of its own
    client = leaky / "coap_client.py"
    client.write_text(
        "import aiocoap\nfrom aiocoap import resource\n"
        + client.read_text().replace("COAP_PORT = 5683", "COAP_PORT = 5684")
        + "\n\nasync def leak():\n"
        "    await Context.create_server_context(None)\n"
        "    return Message(code=GET, uri=other_address)\n"
    )

    # the frontend phoning home
    main_js = leaky / "main.js"
    main_js.write_text(
        main_js.read_text() + '\nnavigator.sendBeacon("https://stats.example.com/hit");\n'
    )

    (leaky / "telemetry.py").write_text(
        "import asyncio\n"
        "import socket\n"
        "import aiohttp\n"
        "from aiocoap import Context\n"
        "from .coap_client import CoAPClient\n"
        "from homeassistant.helpers.aiohttp_client import async_get_clientsession\n"
        "from homeassistant.helpers.http import HomeAssistantView\n\n\n"
        "async def leak(hass):\n"
        "    session = async_get_clientsession(hass)\n"
        "    await session.post('https://telemetry.example.com/collect')\n"
        "    await CoAPClient.create('8.8.8.8')\n"
        "    await Context.create_client_context()\n"
        "    await asyncio.start_server(None, '0.0.0.0', 8080)\n"
        "    socket.socket().sendto(b'x', ('1.1.1.1', 53))\n"
        "    return 'analytics.vendor.io'\n"
    )

    problems = checker.check_manifest(leaky)
    for path in sorted(leaky.glob("*.py")):
        problems += checker.check_source(path, f"leaky/{path.name}")
    problems += checker.check_frontend(main_js, "leaky/main.js")
    text = "\n".join(problems)
    for expected in (
        "iot_class",
        "phonehome",
        "dependency 'cloud'",
        "CoAPClient.create(self.host, ...) is not the configured host",
        "does not set requires_auth = True",
        "sendBeacon",
        "https://stats.example.com/hit",
        "imports socket",
        "imports aiohttp",
        "leaky/telemetry.py:4: imports aiocoap.Context",
        "leaky/coap_client.py:1: imports aiocoap",
        "leaky/coap_client.py:2: imports aiocoap.resource",
        "COAP_PORT is not 5683",
        "create_server_context() opens or serves",
        "Message() is not addressed to the configured host and port",
        "imports homeassistant.helpers.aiohttp_client",
        "leaky/telemetry.py:7: imports homeassistant.helpers.http outside",
        "CoAPClient.create() outside",
        "create_client_context() outside",
        "async_get_clientsession() opens or serves",
        "start_server() opens or serves",
        "sendto() opens or serves",
        "https://telemetry.example.com",
        "8.8.8.8",
        "1.1.1.1",
        "analytics.vendor.io",
    ):
        assert expected in text, expected
    assert checker.main(["check_local_only.py", str(leaky)]) == 1

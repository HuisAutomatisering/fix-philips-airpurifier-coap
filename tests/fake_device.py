"""A fake Philips purifier for tests.

It speaks the real protocol (encrypted CoAP over UDP) on a loopback address, so the integration's real client can be used
against it: sync, status with observation (push), and control commands.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
from typing import Any

from aiocoap import NON, Message
from aiocoap.numbers.codes import CHANGED, CONTENT, NOT_FOUND

from custom_components.philips_airpurifier_local.encryption import decrypt, encrypt, next_counter

COAP_PORT = 5683
_PROTOCOL_FIELDS = {"CommandType", "DeviceId", "EnduserId"}


class FakePhilipsDevice(asyncio.DatagramProtocol):
    """Answers the Philips CoAP requests and pushes status updates."""

    def __init__(self, status: dict[str, Any], max_age: int = 60) -> None:
        """Initialize with the status the device reports."""
        self.status = dict(status)
        self.max_age = max_age
        self.transport: asyncio.DatagramTransport | None = None
        self.requests: list[tuple[str, tuple[str, int]]] = []
        self.request_types: set[Any] = set()
        self.commands: list[dict[str, Any]] = []
        self.refuse_commands = 0  # number of commands to refuse
        self.silent = False  # receive everything, answer nothing
        self.status_ignored_after_sync = 0.0  # seconds a status request is ignored after a sync
        self.status_requests_to_drop = 0  # number of status requests that get lost
        self.only_changes = False  # send a status only when something changes, like many devices
        self.damaged = 0  # number of status messages that arrive damaged
        self.info: dict[str, Any] | None = {"device_id": status["DeviceId"], "name": "Purifier"}
        self.dropped: list[tuple[tuple[str, int], bytes]] = []  # address and token of those
        self.resets = 0  # answers the client refused
        self._synced_at = 0.0
        self._observers: dict[tuple[str, int], bytes] = {}
        self._mids = itertools.count(1)
        self._observe_seq = itertools.count(2)
        self._counter = "00000000"

    # --- asyncio protocol ---------------------------------------------------

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Store the transport."""
        self.transport = transport  # type: ignore[assignment]

    def error_received(self, exc: Exception) -> None:
        """Ignore ICMP errors for clients that already closed their socket."""

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        """Handle one CoAP request."""
        try:
            request = Message.decode(data)
        except ValueError:
            return
        if not request.code.is_request():
            self.resets += 1  # resets and acknowledgements from the client
            return
        path = "/" + "/".join(request.opt.uri_path)
        self.requests.append((path, addr))
        self.request_types.add(request.mtype)
        if self.silent:
            return

        now = asyncio.get_running_loop().time()
        if path == "/sys/dev/sync":
            self._synced_at = now
            self._send(addr, request.token, CHANGED, os.urandom(4).hex().upper().encode())
        elif path == "/sys/dev/status" and now < self._synced_at + self.status_ignored_after_sync:
            self.silent = True  # like the real devices: silent until unplugged
        elif path == "/sys/dev/status" and self.status_requests_to_drop:
            self.status_requests_to_drop -= 1
            self.dropped.append((addr, request.token))
        elif path == "/sys/dev/info" and self.info is not None:
            self._send(addr, request.token, CONTENT, json.dumps(self.info).encode())
        elif path == "/sys/dev/status":
            if request.opt.observe == 0:
                self._observers[addr] = request.token
            elif request.opt.observe == 1:
                self._observers.pop(addr, None)
            if self.only_changes:
                return
            self._send(
                addr,
                request.token,
                CONTENT,
                self._encrypted_status(),
                observe=addr in self._observers,
            )
        elif path == "/sys/dev/control" and self.refuse_commands:
            self.refuse_commands -= 1
            self._send(addr, request.token, CHANGED, json.dumps({"status": "failed"}).encode())
        elif path == "/sys/dev/control":
            payload = json.loads(decrypt(request.payload.decode()))
            desired = {
                key: value
                for key, value in payload["state"]["desired"].items()
                if key not in _PROTOCOL_FIELDS
            }
            self.commands.append(desired)
            self.status.update(desired)
            self._send(addr, request.token, CHANGED, json.dumps({"status": "success"}).encode())
            self.push()  # a real device reports its new state right away
        else:
            self._send(addr, request.token, NOT_FOUND, b"")

    # --- helpers ------------------------------------------------------------

    def push(self, **changes: Any) -> None:
        """Apply status changes and notify all observers (the device's push updates)."""
        self.status.update(changes)
        for addr, token in list(self._observers.items()):
            self._send(addr, token, CONTENT, self._encrypted_status(), observe=True)

    def answer_late(self) -> None:
        """Answer the status requests that were dropped before."""
        for addr, token in self.dropped:
            self._send(addr, token, CONTENT, self._encrypted_status(), observe=True)

    def forget_observers(self) -> None:
        """Forget who wants the status, like a device after a restart."""
        self._observers.clear()

    def _encrypted_status(self) -> bytes:
        if self.damaged:
            self.damaged -= 1
            return b"damaged"
        payload = json.dumps({"state": {"reported": self.status}})
        self._counter = next_counter(self._counter)
        return encrypt(self._counter, payload).encode()

    def _send(
        self,
        addr: tuple[str, int],
        token: bytes,
        code: Any,
        payload: bytes,
        observe: bool = False,
    ) -> None:
        message = Message(code=code, payload=payload)
        # normally aiocoap fills these in, but this device sends its messages itself
        message.mtype = NON
        message.mid = next(self._mids) % 0x10000
        message.token = token
        if observe:
            message.opt.observe = next(self._observe_seq)
            message.opt.max_age = self.max_age
        if self.transport is not None:
            self.transport.sendto(message.encode(), addr)


async def start_fake_device(
    status: dict[str, Any], host: str = "127.0.0.1"
) -> tuple[asyncio.DatagramTransport, FakePhilipsDevice]:
    """Start the fake device on host:5683."""
    loop = asyncio.get_running_loop()
    transport, device = await loop.create_datagram_endpoint(
        lambda: FakePhilipsDevice(status), local_addr=(host, COAP_PORT)
    )
    return transport, device  # type: ignore[return-value]

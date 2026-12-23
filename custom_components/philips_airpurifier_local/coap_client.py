"""CoAP client for Philips devices.

aiocoap takes care of the CoAP protocol, encryption.py of the encryption. This
file knows how a Philips device wants to be spoken to.

Adapted from kongo09's aioairctrl, MIT License, Copyright (c) 2020 betaboon,
2026 kongo09. See LICENSE.txt in this folder.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
import json
import logging
import os
from typing import Any, Self

from aiocoap import Context, Message, Unreliable
from aiocoap.numbers.codes import GET, POST

from .encryption import decrypt, encrypt, next_counter
from .helpers import DEFAULT_MAX_AGE

# never log payloads here: they contain the device id and other private details
_LOGGER = logging.getLogger(__name__)

COAP_PORT = 5683
SYNC_PATH = "/sys/dev/sync"
STATUS_PATH = "/sys/dev/status"
CONTROL_PATH = "/sys/dev/control"


class CoAPClient:
    """Connection to one Philips device, create it with CoAPClient.create(host)."""

    def __init__(self, host: str, context: Context) -> None:
        """Initialize the client; use create() instead."""
        self.host = host
        self._context = context
        self._counter = ""

    @classmethod
    async def create(cls, host: str) -> Self:
        """Connect to the device. The host is written as in a coap:// address."""
        context = await Context.create_client_context(transports=["simple6"])
        client = cls(host, context)
        try:
            await client._sync()
        except BaseException:
            # also when cancelled by a timeout: never leave the connection open
            await context.shutdown()
            raise
        return client

    async def shutdown(self) -> None:
        """Close the connection."""
        await self._context.shutdown()

    def _message(self, code: Any, path: str, payload: str = "") -> Message:
        """Return a request to the device (non-confirmable, as Philips devices expect)."""
        return Message(
            code=code,
            uri=f"coap://{self.host}:{COAP_PORT}{path}",
            payload=payload.encode(),
            transport_tuning=Unreliable(),
        )

    def _status_message(self) -> Message:
        """Return a status request that also subscribes to status updates."""
        message = self._message(GET, STATUS_PATH)
        message.opt.observe = 0
        return message

    @staticmethod
    def _reported_status(response: Message) -> Any:
        """Return the decrypted status from a response."""
        return json.loads(decrypt(response.payload.decode()))["state"]["reported"]

    async def _sync(self) -> None:
        """Ask the device for the message counter, needed to encrypt the commands."""
        request = self._message(POST, SYNC_PATH, os.urandom(4).hex().upper())
        response = await self._context.request(request).response
        self._counter = response.payload.decode()
        _LOGGER.debug("Synced with %s", self.host)

    async def get_status(self) -> tuple[Any, int]:
        """Return the current status and the number of seconds it stays valid."""
        response = await self._context.request(self._status_message()).response
        max_age = response.opt.max_age
        return self._reported_status(response), DEFAULT_MAX_AGE if max_age is None else max_age

    async def observe_status(self) -> AsyncGenerator[Any]:
        """Yield the current status and every update the device pushes."""
        requester = self._context.request(self._status_message())
        observation = requester.observation
        try:
            yield self._reported_status(await requester.response)
            if observation is not None:
                async for response in observation:
                    yield self._reported_status(response)
        finally:
            # tell the device to stop pushing when nobody listens anymore
            if observation is not None:
                observation.cancel()

    async def set_control_values(
        self, data: dict[str, Any], retry_count: int = 5, resync: bool = True
    ) -> bool:
        """Send a command and return whether the device confirmed it.

        After the first refusal the counter is synced again (if resync is set),
        after that the command is only repeated.
        """
        desired = {"CommandType": "app", "DeviceId": "", "EnduserId": "", **data}
        command = json.dumps({"state": {"desired": desired}})
        for attempt in range(retry_count + 1):
            self._counter = next_counter(self._counter)
            request = self._message(POST, CONTROL_PATH, encrypt(self._counter, command))
            response = await self._context.request(request).response
            if json.loads(response.payload).get("status") == "success":
                return True
            _LOGGER.debug(
                "%s refused the command (attempt %d of %d)", self.host, attempt + 1, retry_count + 1
            )
            if attempt == 0 and resync:
                await self._sync()
        return False

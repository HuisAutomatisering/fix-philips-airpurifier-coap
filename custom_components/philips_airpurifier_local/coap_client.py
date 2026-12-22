"""The integration's own CoAP client for Philips devices.

aioairctrl provides the connection and the encryption. The requests are built
here, because aioairctrl 0.3.1 still builds them in a way that aiocoap has
deprecated, which puts warnings in the Home Assistant log.

Adapted from kongo09's aioairctrl, MIT License, Copyright (c) 2020 betaboon,
2026 kongo09. See LICENSE.txt in this folder.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
import json
import logging
import os
from typing import Any

from aioairctrl import CoAPClient as AioairctrlClient
from aiocoap import Message, Unreliable
from aiocoap.numbers.codes import GET, POST

from .helpers import DEFAULT_MAX_AGE

# never log payloads here: they contain the device id and other private details
_LOGGER = logging.getLogger(__name__)


class CoAPClient(AioairctrlClient):
    """Encrypted CoAP client, create it with CoAPClient.create(host)."""

    def _message(self, code: Any, path: str, payload: bytes = b"") -> Message:
        """Return a request to the device (non-confirmable, as Philips devices expect)."""
        return Message(
            code=code,
            uri=f"coap://{self.host}:{self.port}{path}",
            payload=payload,
            transport_tuning=Unreliable(),
        )

    def _status_message(self) -> Message:
        """Return a status request that also subscribes to status updates."""
        message = self._message(GET, self.STATUS_PATH)
        message.opt.observe = 0
        return message

    def _reported_status(self, response: Message) -> Any:
        """Return the decrypted status from a response."""
        return json.loads(self._enc.decrypt(response.payload.decode()))["state"]["reported"]

    async def _sync(self) -> None:
        """Get a new client key from the device, used to encrypt the commands."""
        nonce = os.urandom(4).hex().upper()
        request = self._message(POST, self.SYNC_PATH, nonce.encode())
        response = await self._ctx.request(request).response
        self._enc.set_client_key(response.payload.decode())
        _LOGGER.debug("Synced with %s", self.host)

    async def get_status(self) -> tuple[Any, int]:
        """Return the current status and the number of seconds it stays valid."""
        response = await self._ctx.request(self._status_message()).response
        max_age = response.opt.max_age
        return self._reported_status(response), DEFAULT_MAX_AGE if max_age is None else max_age

    async def observe_status(self) -> AsyncGenerator[Any]:
        """Yield the current status and every update the device pushes."""
        requester = self._ctx.request(self._status_message())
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

        After the first refusal the encryption key is renewed (if resync is set),
        after that the command is only repeated.
        """
        desired = {"CommandType": "app", "DeviceId": "", "EnduserId": "", **data}
        payload = json.dumps({"state": {"desired": desired}})
        for attempt in range(retry_count + 1):
            request = self._message(POST, self.CONTROL_PATH, self._enc.encrypt(payload).encode())
            response = await self._ctx.request(request).response
            if json.loads(response.payload).get("status") == "success":
                return True
            _LOGGER.debug(
                "%s refused the command (attempt %d of %d)", self.host, attempt + 1, retry_count + 1
            )
            if attempt == 0 and resync:
                await self._sync()
        return False

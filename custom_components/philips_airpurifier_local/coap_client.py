"""CoAP client for Philips devices.

aiocoap takes care of the CoAP protocol, encryption.py of the encryption. This
file knows how a Philips device wants to be spoken to.

Adapted from kongo09's aioairctrl, MIT License, Copyright (c) 2020 betaboon,
2026 kongo09. See LICENSE.txt in this folder.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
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

# Some devices ignore a status request that comes right after the sync, and then
# stay silent until they are unplugged. Seconds to wait between the two.
STATUS_PAUSE = 3
# UDP messages can get lost: seconds without an answer before the first status is
# requested again on the same connection, and how often it is requested in total.
STATUS_REPEAT = 17
STATUS_ATTEMPTS = 3
# seconds get_status() waits in total, pause included
STATUS_TIMEOUT = 55


class CoAPClient:
    """Connection to one Philips device, create it with CoAPClient.create(host)."""

    def __init__(self, host: str, context: Context) -> None:
        """Initialize the client; use create() instead."""
        self.host = host
        self._context = context
        self._counter = ""
        self._synced_at = 0.0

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
        self._synced_at = asyncio.get_running_loop().time()
        _LOGGER.debug("Synced with %s", self.host)

    async def _forward_status(self, answers: asyncio.Queue[Message | Exception]) -> None:
        """Request the status and put the answer and every later update in the queue."""
        requester = self._context.request(self._status_message())
        observation = requester.observation
        try:
            answers.put_nowait(await requester.response)
            if observation is not None:
                async for response in observation:
                    answers.put_nowait(response)
        # handed over to the reader of the queue, which raises it
        except Exception as ex:  # noqa: BLE001
            answers.put_nowait(ex)
        finally:
            # stop listening when nobody reads the answers anymore
            if observation is not None:
                observation.cancel()

    async def _status_responses(self) -> AsyncGenerator[Message]:
        """Yield the answer to a status request and every update after that.

        When no answer comes, the request is repeated. The earlier requests stay
        open: a late answer is as good as a fast one.
        """
        loop = asyncio.get_running_loop()
        answers: asyncio.Queue[Message | Exception] = asyncio.Queue()
        requests: list[asyncio.Task[None]] = []
        answered = False
        try:
            await asyncio.sleep(self._synced_at + STATUS_PAUSE - loop.time())
            while True:
                if not answered and len(requests) < STATUS_ATTEMPTS:
                    requests.append(loop.create_task(self._forward_status(answers)))
                    _LOGGER.debug(
                        "Requesting status from %s (%d of %d), %.0fs after the sync",
                        self.host,
                        len(requests),
                        STATUS_ATTEMPTS,
                        loop.time() - self._synced_at,
                    )
                repeat = not answered and len(requests) < STATUS_ATTEMPTS
                try:
                    async with asyncio.timeout(STATUS_REPEAT if repeat else None):
                        response = await answers.get()
                except TimeoutError:
                    continue
                if isinstance(response, Exception):
                    raise response
                if not answered:
                    answered = True
                    _LOGGER.debug(
                        "First status from %s, %.0fs after the sync (%d bytes)",
                        self.host,
                        loop.time() - self._synced_at,
                        len(response.payload),
                    )
                yield response
        finally:
            for request in requests:
                request.cancel()
            # let aiocoap finish the requests before the connection may be closed
            await asyncio.gather(*requests, return_exceptions=True)

    async def get_status(self) -> tuple[Any, int]:
        """Return the current status and the number of seconds it stays valid.

        Raises TimeoutError when the device does not answer.
        """
        async with asyncio.timeout(STATUS_TIMEOUT), aclosing(self._status_responses()) as responses:
            response = await anext(responses)
        max_age = response.opt.max_age
        return self._reported_status(response), DEFAULT_MAX_AGE if max_age is None else max_age

    async def observe_status(self) -> AsyncGenerator[Any]:
        """Yield the current status and every update the device pushes."""
        async with aclosing(self._status_responses()) as responses:
            async for response in responses:
                yield self._reported_status(response)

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

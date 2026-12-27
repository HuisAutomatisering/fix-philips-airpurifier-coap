"""CoAP client for Philips devices.

aiocoap takes care of the CoAP protocol, encryption.py of the encryption. This
file knows how a Philips device wants to be spoken to.

Adapted from kongo09's aioairctrl, MIT License, Copyright (c) 2020 betaboon,
2026 kongo09. See LICENSE.txt in this folder.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
import json
import logging
import os
from typing import Any, Self

from aiocoap import Context, Message, Unreliable
from aiocoap.numbers.codes import GET, POST

from .encryption import decrypt, encrypt, next_counter
from .helpers import DEFAULT_MAX_AGE, clamp_max_age

# never log payloads here: they contain the device id and other private details
_LOGGER = logging.getLogger(__name__)

COAP_PORT = 5683
SYNC_PATH = "/sys/dev/sync"
STATUS_PATH = "/sys/dev/status"
CONTROL_PATH = "/sys/dev/control"
INFO_PATH = "/sys/dev/info"

# Some devices ignore a status request that comes right after the sync, and then
# stay silent until they are unplugged. Seconds to wait between the two.
STATUS_PAUSE = 3
# UDP messages can get lost: seconds to wait for an answer, for each time that a
# request is sent
SYNC_WAITS = (5, 5, 10)
INFO_WAITS = (3, 3, 4)
# The same for the first status while the user waits for it, and the seconds that
# get_status() may take in total, pause included.
STATUS_REPEAT = 17
STATUS_TIMEOUT = 55
# Many devices only send a status when something changes, also as the answer to a
# request, so silence is normal. The subscription is renewed on the same connection
# when there was no news for a while, because a device can forget it: first after
# this number of seconds, or RENEW_MARGIN after a status expires. Every next pause is
# twice as long, up to the maximum.
OBSERVE_REPEAT = 30
OBSERVE_REPEAT_MAX = 600
RENEW_MARGIN = 10
# requests that may stay open for a late answer; older ones are given up
OPEN_REQUESTS = 3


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

    async def _answer(self, request: Callable[[], Message], waits: tuple[float, ...]) -> Message:
        """Send a request and return the answer; send it again when the answer stays away.

        Raises TimeoutError when the device never answers.
        """
        for seconds in waits:
            try:
                async with asyncio.timeout(seconds):
                    return await self._context.request(request()).response
            except TimeoutError:
                _LOGGER.debug("No answer from %s within %ss", self.host, seconds)
        raise TimeoutError(f"no answer from {self.host}")

    async def _sync(self) -> None:
        """Ask the device for the message counter, needed to encrypt the commands."""
        response = await self._answer(
            lambda: self._message(POST, SYNC_PATH, os.urandom(4).hex().upper()), SYNC_WAITS
        )
        self._counter = response.payload.decode()
        self._synced_at = asyncio.get_running_loop().time()
        _LOGGER.debug("Synced with %s", self.host)

    async def get_info(self) -> dict[str, Any]:
        """Return the general information of the device (not encrypted, not the status).

        Every device that is awake answers this at once, also when it has no news, so it
        shows whether the device is still there. Raises TimeoutError without an answer.
        """
        response = await self._answer(lambda: self._message(GET, INFO_PATH), INFO_WAITS)
        try:
            info = json.loads(response.payload)
        except ValueError:
            info = None
        # any answer is good, also "not found" from a device without this information
        return info if isinstance(info, dict) else {}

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

    async def _status_responses(self, repeat: float, limit: float) -> AsyncGenerator[Message]:
        """Yield the answer to a status request and every update after that.

        When no answer or update comes for repeat seconds, the status is requested again on
        the same connection, with pauses that grow to limit. The last requests stay open: a
        late answer is as good as a fast one.
        """
        loop = asyncio.get_running_loop()
        answers: asyncio.Queue[Message | Exception] = asyncio.Queue()
        requests: deque[asyncio.Task[None]] = deque()
        pause = repeat
        waiting = True
        count = 0
        try:
            while True:
                if waiting:
                    # also when a refused command just caused a new sync
                    await asyncio.sleep(self._synced_at + STATUS_PAUSE - loop.time())
                    if len(requests) == OPEN_REQUESTS:
                        requests.popleft().cancel()
                    requests.append(loop.create_task(self._forward_status(answers)))
                    count += 1
                    _LOGGER.debug(
                        "Requesting status from %s (request %d without news), %.0fs after the sync",
                        self.host,
                        count,
                        loop.time() - self._synced_at,
                    )
                try:
                    async with asyncio.timeout(pause):
                        response = await answers.get()
                except TimeoutError:
                    waiting = True
                    if count:
                        pause = min(pause * 2, limit)
                    continue
                if isinstance(response, Exception):
                    raise response
                if count:
                    _LOGGER.debug(
                        "Status from %s after request %d, %.0fs after the sync (%d bytes)",
                        self.host,
                        count,
                        loop.time() - self._synced_at,
                        len(response.payload),
                    )
                waiting = False
                count = 0
                pause = clamp_max_age(response.opt.max_age) + RENEW_MARGIN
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
        async with (
            asyncio.timeout(STATUS_TIMEOUT),
            aclosing(self._status_responses(STATUS_REPEAT, STATUS_REPEAT)) as responses,
        ):
            response = await anext(responses)
        max_age = response.opt.max_age
        return self._reported_status(response), DEFAULT_MAX_AGE if max_age is None else max_age

    async def observe_status(self) -> AsyncGenerator[Any]:
        """Yield the current status and every update the device sends."""
        async with aclosing(
            self._status_responses(OBSERVE_REPEAT, OBSERVE_REPEAT_MAX)
        ) as responses:
            async for response in responses:
                try:
                    status = self._reported_status(response)
                except (ValueError, KeyError, TypeError) as ex:
                    # some devices send a damaged status now and then: wait for the next one
                    _LOGGER.debug("Skipping a status from %s: %s", self.host, type(ex).__name__)
                    continue
                yield status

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

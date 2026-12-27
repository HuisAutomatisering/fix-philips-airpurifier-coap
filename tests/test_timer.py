"""Tests for the watchdog timer."""

import asyncio
import logging

import pytest

from custom_components.philips_airpurifier_local.timer import CallbackRunningException, Timer


async def test_timer_repeats_until_cancelled() -> None:
    """The callback runs every time the timeout is over, until the timer is cancelled."""
    runs = 0

    async def _callback() -> None:
        nonlocal runs
        runs += 1

    timer = Timer(timeout=0.01, callback=_callback)
    timer.setAutoRestart(True)
    async with asyncio.timeout(5):
        while runs < 3:
            await asyncio.sleep(0.01)
    timer.cancel()
    timer.cancel()  # nothing left to cancel
    seen = runs
    await asyncio.sleep(0.05)
    assert runs == seen


async def test_timer_runs_once_and_can_be_reset() -> None:
    """Without auto restart the callback runs once; a reset postpones it."""
    done = asyncio.Event()

    async def _callback() -> None:
        done.set()

    timer = Timer(timeout=30, callback=_callback, autostart=False)
    timer.start()
    timer.reset()
    assert not done.is_set()
    timer.setTimeout(0.01)
    async with asyncio.timeout(5):
        await done.wait()


async def test_timer_cannot_be_cancelled_during_the_callback() -> None:
    """The callback is never interrupted halfway."""
    started, finish = asyncio.Event(), asyncio.Event()

    async def _callback() -> None:
        started.set()
        await finish.wait()

    timer = Timer(timeout=0, callback=_callback)
    await started.wait()
    with pytest.raises(CallbackRunningException):
        timer.cancel()
    timer.reset()  # allowed: a new timeout for the next round
    finish.set()
    await asyncio.sleep(0)


async def test_timer_survives_a_failing_callback(caplog: pytest.LogCaptureFixture) -> None:
    """An error in the callback is logged and the timer goes on."""
    runs = 0

    async def _callback() -> None:
        nonlocal runs
        runs += 1
        raise ValueError("oops") if runs == 1 else RuntimeError("again")

    timer = Timer(timeout=0.01, callback=_callback)
    timer.setAutoRestart(True)
    async with asyncio.timeout(5):
        while runs < 3:
            await asyncio.sleep(0.01)
    timer.cancel()
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and "Timer" in r.message]
    assert len(errors) >= 2

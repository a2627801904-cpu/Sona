"""P0-2 regression: PriorityGate wake-then-cancel must never leak a slot."""
from __future__ import annotations

import asyncio

import pytest

from app.services.mt_service import PriorityGate


async def _wake_then_cancel(gate: PriorityGate) -> None:
    """Occupy the gate, queue a waiter, release (grant), then cancel the
    waiter in the exact window after set_result but before it resumes.

    The waiter's outcome depends on sub-step scheduling: it either raises
    CancelledError (cancel delivered) or returns normally (already resumed).
    Both are legal; what must ALWAYS hold is slot conservation.
    """
    await gate.acquire(live=False)
    waiter = asyncio.create_task(gate.acquire(live=False))
    await asyncio.sleep(0)  # waiter enqueued
    gate.release()  # _wake grants the slot (_active += 1, set_result)
    waiter.cancel()  # cancelled after grant, before resume
    try:
        await waiter
    except asyncio.CancelledError:
        return
    # waiter resumed despite cancel() -> it legitimately holds the slot now
    gate.release()


async def test_cancel_after_wake_returns_slot_limit1():
    gate = PriorityGate(1)
    await _wake_then_cancel(gate)
    assert gate.active == 0, "slot leaked after wake-then-cancel"
    # the gate must still be usable
    await asyncio.wait_for(gate.acquire(live=True), timeout=1.0)
    assert gate.active == 1
    gate.release()
    assert gate.active == 0


async def test_cancel_after_wake_limit2_twice_no_deadlock():
    gate = PriorityGate(2)
    for _ in range(2):
        await _wake_then_cancel(gate)
    assert gate.active == 0
    # both slots must be acquirable — pre-fix this deadlocked forever
    await asyncio.wait_for(gate.acquire(live=True), timeout=1.0)
    await asyncio.wait_for(gate.acquire(live=False), timeout=1.0)
    assert gate.active == 2
    gate.release()
    gate.release()
    assert gate.active == 0


async def test_cancel_while_still_queued_removes_waiter():
    gate = PriorityGate(1)
    await gate.acquire(live=False)
    waiter = asyncio.create_task(gate.acquire(live=False))
    await asyncio.sleep(0)
    waiter.cancel()  # still in queue, not yet granted
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert gate.waiting_other == 0
    assert gate.active == 1  # only the original holder
    gate.release()
    assert gate.active == 0


async def test_live_priority_over_other():
    gate = PriorityGate(1)
    await gate.acquire(live=False)
    other = asyncio.create_task(gate.acquire(live=False))
    await asyncio.sleep(0)
    live = asyncio.create_task(gate.acquire(live=True))
    await asyncio.sleep(0)
    gate.release()
    await asyncio.wait_for(live, timeout=1.0)  # live wins
    assert not other.done()
    gate.release()
    await asyncio.wait_for(other, timeout=1.0)
    gate.release()
    assert gate.active == 0


async def test_repeated_cancel_stress_no_leak():
    gate = PriorityGate(2)
    for _ in range(50):
        await _wake_then_cancel(gate)
    assert gate.active == 0
    await asyncio.wait_for(gate.acquire(live=True), timeout=1.0)
    gate.release()
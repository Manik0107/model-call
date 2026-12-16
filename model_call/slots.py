"""Limit how many Claude processes run at once."""

import asyncio


class Busy(Exception):
    """No slot came free in time."""


class Slots:
    def __init__(self, size: int, max_wait: float = 60):
        self._free = asyncio.Semaphore(size)
        self._max_wait = max_wait

    async def acquire(self) -> None:
        """Wait for a slot, or raise Busy, which the API returns as HTTP 429."""
        try:
            await asyncio.wait_for(self._free.acquire(), self._max_wait)
        except TimeoutError:
            raise Busy from None

    def release(self) -> None:
        self._free.release()

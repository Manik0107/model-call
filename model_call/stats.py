"""Counts and recent requests for `model-call dashboard`. Kept in memory only: prompts never reach the disk."""

import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import asdict, dataclass, field

from .runner import ClaudeError, Result
from .slots import Busy

PREVIEW = 120  # characters of each prompt to keep


@dataclass
class Call:
    endpoint: str
    model: str
    prompt: str
    started: float = field(default_factory=time.time)
    status: str = "active"  # then done, failed, or cancelled when the caller hangs up
    seconds: float | None = None
    error: str = ""


class Stats:
    def __init__(self) -> None:
        self.started = time.time()
        self.calls: deque[Call] = deque(maxlen=100)  # newest first
        self.counts = {"total": 0, "active": 0, "done": 0, "failed": 0, "cancelled": 0,
                       "wrong_key": 0, "input_tokens": 0, "output_tokens": 0}

    async def track(self, items: AsyncIterator[str | Result], endpoint: str, model: str, prompt: str) -> AsyncIterator[str | Result]:
        """Pass a run through unchanged while recording how it goes."""
        # Control characters in a prompt must not reach the terminal that shows the dashboard.
        preview = "".join(c if c.isprintable() else " " for c in prompt[:PREVIEW * 4])
        call = Call(endpoint, model, " ".join(preview.split())[:PREVIEW])
        self.calls.appendleft(call)
        self.counts["total"] += 1
        self.counts["active"] += 1
        clock = time.monotonic()
        try:
            async with aclosing(items):
                async for item in items:
                    if isinstance(item, Result):
                        call.status, call.model = "done", item.model
                        output = item.usage.get("output_tokens", 0)
                        self.counts["output_tokens"] += output
                        self.counts["input_tokens"] += sum(item.usage.values()) - output
                    yield item
        except (ClaudeError, Busy) as e:
            call.status = "failed"
            call.error = e.message if isinstance(e, ClaudeError) else "no free slot in time"
            raise
        finally:
            if call.status == "active":
                call.status = "cancelled"
            call.seconds = round(time.monotonic() - clock, 1)
            self.counts["active"] -= 1
            self.counts[call.status] += 1

    def snapshot(self) -> dict:
        return {"uptime": time.time() - self.started, **self.counts, "calls": [asdict(call) for call in self.calls]}

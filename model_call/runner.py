"""Run one `claude -p` process per request and yield its answer as it is written."""

import asyncio
import json
import os
import signal
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path

from .slots import Slots

DEFAULT_SYSTEM = "You are a helpful assistant."
# An API key or base URL here would bill the API, or point the CLI back at this server in a loop.
HIDDEN_FROM_CLI = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CALL_API_KEY"}
PASSED_THROUGH = {400, 404, 413, 429, 529}  # other upstream statuses become 502: a 401 is not the caller's fault
MAX_LINE = 32 * 1024 * 1024  # the CLI repeats the whole answer on one line; asyncio's default limit is 64 KiB


class ClaudeError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class Result:
    """Always the last item a run yields."""

    text: str
    model: str
    stop_reason: str
    usage: dict[str, int] = field(default_factory=dict)
    data: dict | None = None  # the parsed reply when a schema was given


def command(binary: str, model: str, effort: str | None, schema: dict | None) -> list[str]:
    argv = [binary, "-p", "--model", model, "--system-prompt-file", "system.txt",
            "--tools", "", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
            "--no-session-persistence", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
    return (argv + (["--effort", effort] if effort else [])
            + (["--json-schema", json.dumps(schema)] if schema else []))


async def run(prompt: str, system: str | None, model: str, effort: str | None, *,
              slots: Slots, binary: str, timeout: float, schema: dict | None = None) -> AsyncIterator[str | Result]:
    """Yield text chunks, then one Result. With a schema, yield only the Result. Raises ClaudeError or Busy."""
    await slots.acquire()
    try:
        # Prompts go through files, not argv: argv has a size limit and other users can see it in `ps`.
        with tempfile.TemporaryDirectory(prefix="model-call-") as name:
            folder = Path(name)
            (folder / "system.txt").write_text(system or DEFAULT_SYSTEM)
            (folder / "prompt.txt").write_text(prompt)
            # aclosing: the process must be dead before the folder goes away and the slot is released.
            async with aclosing(_run_process(folder, command(binary, model, effort, schema), model, timeout)) as items:
                async for item in items:
                    yield item
    finally:
        slots.release()


async def _run_process(folder: Path, argv: list[str], model: str, timeout: float) -> AsyncIterator[str | Result]:
    env = {k: v for k, v in os.environ.items() if k not in HIDDEN_FROM_CLI}
    deadline = time.monotonic() + timeout
    with open(folder / "prompt.txt") as stdin, open(folder / "stderr.txt", "w") as stderr:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv, stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=stderr,
                cwd=folder, env=env, limit=MAX_LINE, start_new_session=True)
        except OSError as e:
            raise ClaudeError(500, f"could not start {argv[0]}: {e}") from e
    chunks: list[str] = []
    try:
        while True:
            try:
                line = await asyncio.wait_for(process.stdout.readline(), deadline - time.monotonic())
            except TimeoutError:
                raise ClaudeError(504, f"Claude did not finish within {timeout:.0f}s") from None
            if not line:
                break
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                model = event.get("model") or model
            elif kind == "stream_event" and "--json-schema" not in argv:  # with a schema, the result has it all
                delta = event["event"].get("delta") or {}
                if delta.get("type") == "text_delta":
                    chunks.append(delta["text"])
                    yield delta["text"]
            elif kind == "result":
                result = _result(event, "".join(chunks), model)
                if "--json-schema" in argv and result.data is None:
                    raise ClaudeError(502, f"Claude stopped without a structured reply ({result.stop_reason})")
                yield result
                return
        await process.wait()
        detail = (folder / "stderr.txt").read_text(errors="replace").strip()[-300:]
        raise ClaudeError(502, f"claude exited {process.returncode} without a result: {detail or 'no error output'}")
    finally:
        # Also reached when the caller disconnects: stop generating instead of spending plan usage on nobody.
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()


def _result(event: dict, text: str, model: str) -> Result:
    if event.get("is_error"):
        status = event.get("api_error_status")
        raise ClaudeError(status if status in PASSED_THROUGH else 502,
                          str(event.get("result") or event.get("subtype") or "claude reported an error"))
    usage = event.get("usage") or {}
    names = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    return Result(text=text or event.get("result") or "", model=model,
                  stop_reason=event.get("stop_reason") or "end_turn", usage={n: usage.get(n) or 0 for n in names},
                  data=event.get("structured_output"))

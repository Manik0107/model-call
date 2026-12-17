"""HTTP endpoints. Each one turns its own format into (prompt, system) and shapes the runner's output back."""

import json
import os
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args

from fastapi import Body, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field

from . import runner
from .runner import ClaudeError, Result
from .slots import Busy, Slots
from .stats import Stats
from .tools import reply_format

Items = AsyncIterator[str | Result]
MODELS = ("haiku", "sonnet", "opus", "fable")  # aliases the CLI resolves to the latest version of each
# The pattern also stops a model name from being read as a CLI flag.
ModelName = Annotated[str, Field(pattern=rf"^({'|'.join(MODELS)}|claude-[A-Za-z0-9.\-]+)$",
                                 description=f"{', '.join(MODELS)}, or a full name such as claude-opus-5-5")]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass
class Settings:
    api_key: str
    model: str = "sonnet"
    binary: str = "claude"
    parallel: int = 4
    timeout: float = 600

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        key = env.get("MODEL_CALL_API_KEY", "")
        if not key:
            raise SystemExit("MODEL_CALL_API_KEY is not set")
        return cls(api_key=key, model=env.get("MODEL_CALL_MODEL", cls.model),
                   binary=env.get("MODEL_CALL_BIN", cls.binary),
                   parallel=int(env.get("MODEL_CALL_PARALLEL", cls.parallel)),
                   timeout=float(env.get("MODEL_CALL_TIMEOUT", cls.timeout)))


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1)
    system: str | None = None
    model: ModelName | None = None
    effort: Effort | None = None
    stream: bool = False


class Message(BaseModel):
    role: str
    content: str | list[dict[str, Any]]


class Chat(BaseModel):
    """Fields shared by the Anthropic and OpenAI formats. Extra fields are kept so unsupported ones can be refused."""

    model_config = ConfigDict(extra="allow")
    model: ModelName
    messages: list[Message] = Field(min_length=1)
    system: str | list[dict[str, Any]] | None = None  # Anthropic only
    stream: bool = False

    def extra(self, name: str) -> Any:
        return (self.model_extra or {}).get(name)

    def refuse(self, name: str) -> None:
        if self.extra(name):
            raise ClaudeError(400, f"'{name}' is not supported on this endpoint")

    def refuse_structured_output(self) -> None:
        wants_format = ((self.extra("response_format") or {}).get("type", "text") != "text"
                        or (self.extra("output_config") or {}).get("format"))
        if wants_format:
            raise ClaudeError(400, "structured output is not supported by model-call; ask for JSON in the prompt")


def plain_text(content: str | list[dict[str, Any]] | None) -> str:
    if content is None or isinstance(content, str):
        return content or ""
    return "\n".join(block_text(block) for block in content)


def block_text(block: dict[str, Any]) -> str:
    kind = block.get("type")
    if kind == "text" and isinstance(block.get("text"), str):
        return block["text"]
    if kind == "tool_use":
        call = {name: block.get(name) for name in ("id", "name", "input")}
        return f"<tool_call>{json.dumps(call, ensure_ascii=False)}</tool_call>"
    if kind == "tool_result":
        failed = ' error="true"' if block.get("is_error") else ""
        return f'<tool_result id="{block.get("tool_use_id")}"{failed}>\n{plain_text(block.get("content"))}\n</tool_result>'
    raise ClaudeError(400, f"'{kind}' content is not supported")


def to_prompt(chat: Chat) -> tuple[str, str]:
    """Flatten a chat into (prompt, system): `claude -p` takes one prompt, so history becomes a transcript."""
    chat.refuse("functions")
    chat.refuse_structured_output()
    system, turns = [plain_text(chat.system)], []
    for message in chat.messages:
        text = plain_text(message.content)
        if message.role in ("system", "developer"):
            system.append(text)
        elif message.role in ("user", "assistant"):
            turns.append((message.role, text))
        else:
            raise ClaudeError(400, f"role '{message.role}' is not supported")
    if not turns or turns[-1][0] != "user":
        raise ClaudeError(400, "the last message must come from the user")
    if not turns[-1][1].strip():
        raise ClaudeError(400, "the last message is empty")
    if len(turns) == 1:
        prompt = turns[0][1]
    else:
        prompt = ("Below is a conversation so far. Write only the assistant's next reply, without any tags.\n\n"
                  + "\n\n".join(f"<{role}>\n{text}\n</{role}>" for role, text in turns))
    return prompt, "\n\n".join(s for s in system if s)


def anthropic_content(result: Result) -> list[dict]:
    if result.data is None:
        return [{"type": "text", "text": result.text}]
    calls = [{"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex}", "name": call["name"], "input": call["input"]}
             for call in result.data["tool_calls"]]
    text = result.data["text"]
    return ([{"type": "text", "text": text}] if text or not calls else []) + calls


def anthropic_stop(result: Result) -> str:
    if result.data is None:
        return result.stop_reason
    return "tool_use" if result.data["tool_calls"] else "end_turn"


def anthropic_message(model: str, result: Result | None = None) -> dict:
    """A full message, or the empty one that opens a stream when there is no result yet."""
    return {"id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant", "model": model,
            "content": anthropic_content(result) if result else [],
            "stop_reason": anthropic_stop(result) if result else None, "stop_sequence": None,
            "usage": result.usage if result else {"input_tokens": 0, "output_tokens": 0}}


async def anthropic_events(items: Items, model: str) -> AsyncIterator[str]:
    def sse(data: dict) -> str:
        return f"event: {data['type']}\ndata: {json.dumps(data)}\n\n"

    def start(index: int, block: dict) -> str:
        return sse({"type": "content_block_start", "index": index, "content_block": block})

    def delta(index: int, change: dict) -> str:
        return sse({"type": "content_block_delta", "index": index, "delta": change})

    def stop(index: int) -> str:
        return sse({"type": "content_block_stop", "index": index})

    async with aclosing(items):
        yield sse({"type": "message_start", "message": anthropic_message(model)})
        streamed = False  # whether text has already gone out in block 0
        try:
            async for item in items:
                if isinstance(item, str):
                    if not streamed:
                        yield start(0, {"type": "text", "text": ""})
                        streamed = True
                    yield delta(0, {"type": "text_delta", "text": item})
                else:
                    if streamed:
                        yield stop(0)
                    for index, block in enumerate([] if streamed else anthropic_content(item)):
                        if block["type"] == "text":
                            yield start(index, {"type": "text", "text": ""})
                            yield delta(index, {"type": "text_delta", "text": block["text"]})
                        else:
                            yield start(index, block | {"input": {}})
                            yield delta(index, {"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
                        yield stop(index)
                    yield sse({"type": "message_delta", "usage": item.usage,
                               "delta": {"stop_reason": anthropic_stop(item), "stop_sequence": None}})
                    yield sse({"type": "message_stop"})
        except ClaudeError as e:
            yield sse(error_body(e.message))


def openai_usage(result: Result) -> dict:
    prompt = sum(count for name, count in result.usage.items() if name != "output_tokens")
    done = result.usage.get("output_tokens", 0)
    return {"prompt_tokens": prompt, "completion_tokens": done, "total_tokens": prompt + done}


def openai_finish(result: Result) -> str:
    return "length" if result.stop_reason == "max_tokens" else "stop"


async def openai_events(items: Items, model: str, with_usage: bool) -> AsyncIterator[str]:
    base = {"id": f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion.chunk",
            "created": int(time.time()), "model": model}

    def sse(delta: dict, finish: str | None = None) -> str:
        return f"data: {json.dumps(base | {'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]})}\n\n"

    async with aclosing(items):
        yield sse({"role": "assistant", "content": ""})
        try:
            async for item in items:
                if isinstance(item, str):
                    yield sse({"content": item})
                else:
                    yield sse({}, openai_finish(item))
                    if with_usage:
                        yield f"data: {json.dumps(base | {'choices': [], 'usage': openai_usage(item)})}\n\n"
            yield "data: [DONE]\n\n"
        except ClaudeError as e:
            yield f"data: {json.dumps(error_body(e.message))}\n\n"


async def text_only(items: Items) -> AsyncIterator[str]:
    async with aclosing(items):
        async for item in items:
            if isinstance(item, str):
                yield item


async def after_first(items: Items) -> Items:
    """Wait for the first item, so a failure before any output is a real HTTP error and not a broken 200 stream."""
    first = await anext(items)

    async def replay() -> Items:
        async with aclosing(items):
            yield first
            async for item in items:
                yield item

    return replay()


async def final(items: Items) -> Result:
    async with aclosing(items):
        async for item in items:
            if isinstance(item, Result):
                return item
    raise ClaudeError(502, "claude ended without a result")


def error_body(message: str, kind: str = "api_error") -> dict:
    """Both SDKs read `error.message`, so one shape serves every endpoint."""
    return {"type": "error", "error": {"type": kind, "message": message}}


def example_per_model(body: dict) -> Any:
    """Gives /docs a dropdown with one ready-to-send request per model."""
    return Body(openapi_examples={name: {"summary": name, "value": {"model": name} | body} for name in MODELS})


QUERY_EXAMPLES = example_per_model({"prompt": "Tell me a short joke.", "system": "You are a comedian."})
CHAT_EXAMPLES = example_per_model({"system": "You are a comedian.",
                                   "messages": [{"role": "user", "content": "Tell me a short joke."}]})


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="model-call")
    slots = Slots(settings.parallel)
    stats = Stats()

    # Declaring the header gives /docs its Authorize button.
    key_header = APIKeyHeader(name="x-api-key", auto_error=False, description="Run `model-call key` to see it")

    async def check_key(request: Request, header: Annotated[str | None, Depends(key_header)]) -> None:
        # Anthropic's SDK sends x-api-key, OpenAI's sends a bearer token.
        sent = header or request.headers.get("authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(sent.encode(), settings.api_key.encode()):
            stats.counts["wrong_key"] += 1
            raise ClaudeError(401, "missing or wrong API key")

    def ask(endpoint: str, asked: str, prompt: str, system: str | None, model: str,
            effort: str | None = None, schema: dict | None = None) -> Items:
        """Run Claude. `endpoint` and `asked` (the latest message) are what the dashboard shows."""
        items = runner.run(prompt, system, model, effort, schema=schema, slots=slots,
                           binary=settings.binary, timeout=settings.timeout)
        return stats.track(items, endpoint, model, asked)

    @app.exception_handler(ClaudeError)
    async def claude_error(_: Request, e: ClaudeError) -> JSONResponse:
        return JSONResponse(error_body(e.message, "authentication_error" if e.status == 401 else "api_error"), e.status)

    @app.exception_handler(Busy)
    async def busy(_: Request, e: Busy) -> JSONResponse:
        return JSONResponse(error_body("all Claude slots are busy, try again shortly", "rate_limit_error"), 429,
                            headers={"Retry-After": "5"})

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

    @app.get("/v1/stats", dependencies=[Depends(check_key)])
    async def current_stats() -> dict:
        return {**stats.snapshot(), "pid": os.getpid()}  # so `model-call stop` knows which process to stop

    @app.get("/v1/models", dependencies=[Depends(check_key)])
    async def models() -> dict:
        return {"object": "list", "default": settings.model, "has_more": False,
                "data": [{"id": name, "object": "model", "type": "model", "display_name": name,
                          "created": 0, "owned_by": "anthropic"} for name in MODELS]}

    @app.post("/v1/query", dependencies=[Depends(check_key)])
    async def query(body: Annotated[Query, QUERY_EXAMPLES]):
        started = time.monotonic()
        items = ask("query", body.prompt, body.prompt, body.system, body.model or settings.model, body.effort)
        if body.stream:
            return StreamingResponse(text_only(await after_first(items)), media_type="text/plain; charset=utf-8")
        result = await final(items)
        return {"text": result.text, "model": result.model, "stop_reason": result.stop_reason,
                "usage": result.usage, "seconds": round(time.monotonic() - started, 2)}

    @app.post("/v1/messages", dependencies=[Depends(check_key)])
    async def messages(body: Annotated[Chat, CHAT_EXAMPLES]):
        prompt, system = to_prompt(body)
        effort = (body.extra("output_config") or {}).get("effort")
        if effort not in (None, *get_args(Effort)):
            raise ClaudeError(400, f"effort must be one of {', '.join(get_args(Effort))}")
        schema = None
        if wanted := reply_format(body.extra("tools") or [], body.extra("tool_choice") or {}):
            instructions, schema = wanted
            system = f"{system or runner.DEFAULT_SYSTEM}\n\n{instructions}"
        items = ask("messages", plain_text(body.messages[-1].content), prompt, system, body.model, effort, schema)
        if body.stream:
            return StreamingResponse(anthropic_events(await after_first(items), body.model),
                                     media_type="text/event-stream")
        result = await final(items)
        return anthropic_message(result.model, result)

    @app.post("/v1/chat/completions", dependencies=[Depends(check_key)])
    async def chat_completions(body: Annotated[Chat, CHAT_EXAMPLES]):
        body.refuse("tools")
        items = ask("chat", plain_text(body.messages[-1].content), *to_prompt(body), body.model)
        if body.stream:
            with_usage = bool((body.extra("stream_options") or {}).get("include_usage"))
            return StreamingResponse(openai_events(await after_first(items), body.model, with_usage),
                                     media_type="text/event-stream")
        result = await final(items)
        return {"id": f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion", "created": int(time.time()),
                "model": result.model, "usage": openai_usage(result),
                "choices": [{"index": 0, "finish_reason": openai_finish(result),
                             "message": {"role": "assistant", "content": result.text}}]}

    return app

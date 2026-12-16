"""HTTP endpoints. Each one turns its own format into (prompt, system) and shapes the runner's output back."""

import json
import os
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import Body, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field

from . import runner
from .runner import ClaudeError, Result
from .slots import Busy, Slots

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
        key = env.get("CLAUDE_CALL_API_KEY", "")
        if not key:
            raise SystemExit("CLAUDE_CALL_API_KEY is not set. Use ./start.sh, which creates one in .env.")
        return cls(api_key=key, model=env.get("CLAUDE_CALL_MODEL", cls.model),
                   binary=env.get("CLAUDE_CALL_BIN", cls.binary),
                   parallel=int(env.get("CLAUDE_CALL_PARALLEL", cls.parallel)),
                   timeout=float(env.get("CLAUDE_CALL_TIMEOUT", cls.timeout)))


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

    def refuse_unsupported(self) -> None:
        extra = self.model_extra or {}
        for name in ("tools", "functions"):
            if extra.get(name):
                raise ClaudeError(400, f"'{name}' is not supported by model-call")
        wants_format = ((extra.get("response_format") or {}).get("type", "text") != "text"
                        or (extra.get("output_config") or {}).get("format"))
        if wants_format:
            raise ClaudeError(400, "structured output is not supported by model-call; ask for JSON in the prompt")


def plain_text(content: str | list[dict[str, Any]] | None) -> str:
    if content is None or isinstance(content, str):
        return content or ""
    for block in content:
        if block.get("type") != "text" or not isinstance(block.get("text"), str):
            raise ClaudeError(400, f"only text content is supported, got '{block.get('type')}'")
    return "\n".join(block["text"] for block in content)


def to_prompt(chat: Chat) -> tuple[str, str]:
    """Flatten a chat into (prompt, system): `claude -p` takes one prompt, so history becomes a transcript."""
    chat.refuse_unsupported()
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


def anthropic_message(model: str, result: Result | None = None) -> dict:
    """A full message, or the empty one that opens a stream when there is no result yet."""
    return {"id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": result.text}] if result else [],
            "stop_reason": result.stop_reason if result else None, "stop_sequence": None,
            "usage": result.usage if result else {"input_tokens": 0, "output_tokens": 0}}


async def anthropic_events(items: Items, model: str) -> AsyncIterator[str]:
    def sse(data: dict) -> str:
        return f"event: {data['type']}\ndata: {json.dumps(data)}\n\n"

    async with aclosing(items):
        yield sse({"type": "message_start", "message": anthropic_message(model)})
        yield sse({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        try:
            async for item in items:
                if isinstance(item, str):
                    yield sse({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": item}})
                else:
                    yield sse({"type": "content_block_stop", "index": 0})
                    yield sse({"type": "message_delta", "usage": item.usage,
                               "delta": {"stop_reason": item.stop_reason, "stop_sequence": None}})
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

    # Declaring the header gives /docs its Authorize button.
    key_header = APIKeyHeader(name="x-api-key", auto_error=False, description="CLAUDE_CALL_API_KEY from .env")

    async def check_key(request: Request, header: Annotated[str | None, Depends(key_header)]) -> None:
        # Anthropic's SDK sends x-api-key, OpenAI's sends a bearer token.
        sent = header or request.headers.get("authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(sent.encode(), settings.api_key.encode()):
            raise ClaudeError(401, "missing or wrong API key")

    def ask(prompt: str, system: str | None, model: str, effort: str | None = None) -> Items:
        return runner.run(prompt, system, model, effort,
                          slots=slots, binary=settings.binary, timeout=settings.timeout)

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

    @app.get("/v1/models", dependencies=[Depends(check_key)])
    async def models() -> dict:
        return {"object": "list", "default": settings.model, "has_more": False,
                "data": [{"id": name, "object": "model", "type": "model", "display_name": name,
                          "created": 0, "owned_by": "anthropic"} for name in MODELS]}

    @app.post("/v1/query", dependencies=[Depends(check_key)])
    async def query(body: Annotated[Query, QUERY_EXAMPLES]):
        started = time.monotonic()
        items = ask(body.prompt, body.system, body.model or settings.model, body.effort)
        if body.stream:
            return StreamingResponse(text_only(await after_first(items)), media_type="text/plain; charset=utf-8")
        result = await final(items)
        return {"text": result.text, "model": result.model, "stop_reason": result.stop_reason,
                "usage": result.usage, "seconds": round(time.monotonic() - started, 2)}

    @app.post("/v1/messages", dependencies=[Depends(check_key)])
    async def messages(body: Annotated[Chat, CHAT_EXAMPLES]):
        items = ask(*to_prompt(body), body.model)
        if body.stream:
            return StreamingResponse(anthropic_events(await after_first(items), body.model),
                                     media_type="text/event-stream")
        result = await final(items)
        return anthropic_message(result.model, result)

    @app.post("/v1/chat/completions", dependencies=[Depends(check_key)])
    async def chat_completions(body: Annotated[Chat, CHAT_EXAMPLES]):
        items = ask(*to_prompt(body), body.model)
        if body.stream:
            with_usage = bool(((body.model_extra or {}).get("stream_options") or {}).get("include_usage"))
            return StreamingResponse(openai_events(await after_first(items), body.model, with_usage),
                                     media_type="text/event-stream")
        result = await final(items)
        return {"id": f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion", "created": int(time.time()),
                "model": result.model, "usage": openai_usage(result),
                "choices": [{"index": 0, "finish_reason": openai_finish(result),
                             "message": {"role": "assistant", "content": result.text}}]}

    return app

"""Check the API against the real Claude CLI. Uses a little of your plan: uv run python tests/live_check.py

It starts its own copy of the API on a free port with a throwaway key, so it needs neither .env nor a running server.
"""

import secrets
import socket
import sys
import threading
import time
from pathlib import Path

import anthropic
import httpx
import openai
import uvicorn

sys.path.insert(0, str(Path(__file__).parents[1]))
from model_call.api import MODELS, Settings, create_app  # noqa: E402

key = secrets.token_urlsafe(16)
listener = socket.create_server(("127.0.0.1", 0))
base = f"http://127.0.0.1:{listener.getsockname()[1]}"
server = uvicorn.Server(uvicorn.Config(create_app(Settings(api_key=key)), log_level="warning"))
threading.Thread(target=server.run, args=([listener],), daemon=True).start()

http = httpx.Client(base_url=base, headers={"x-api-key": key}, timeout=180)
claude = anthropic.Anthropic(base_url=base, api_key=key, max_retries=0)
gpt = openai.OpenAI(base_url=f"{base}/v1", api_key=key, max_retries=0)
failed = 0


def check(name, test):
    global failed
    started = time.monotonic()
    try:
        ok, detail = test()
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {e}"
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name:<26} {time.monotonic() - started:5.1f}s  {str(detail)[:150]}", flush=True)


def wrong_key():
    status = http.post("/v1/query", json={"prompt": "hi"}, headers={"x-api-key": "wrong"}).status_code
    return status == 401, status


def unknown_model():
    r = http.post("/v1/query", json={"prompt": "hi", "model": "claude-nope-9"})
    return r.status_code == 404, f"{r.status_code} {r.json()['error']['message']}"


def query(model):
    r = http.post("/v1/query", json={"prompt": "What is 17*23? Reply with the number only.", "model": model})
    body = r.json()
    return r.status_code == 200 and "391" in body["text"], body if r.status_code != 200 else f"{body['model']}: {body['text']}"


def anthropic_history():
    m = claude.messages.create(model="haiku", max_tokens=100, messages=[
        {"role": "user", "content": "My favourite colour is teal."}, {"role": "assistant", "content": "Nice!"},
        {"role": "user", "content": "What is my favourite colour? One word."}])
    return "teal" in m.content[0].text.lower(), m.content[0].text


def anthropic_stream():
    started, times = time.monotonic(), []
    with claude.messages.stream(model="haiku", max_tokens=500,
                                messages=[{"role": "user", "content": "Write 150 words about rain."}]) as stream:
        for _ in stream.text_stream:
            times.append(time.monotonic() - started)
        stop = stream.get_final_message().stop_reason
    return len(times) > 3 and times[-1] - times[0] > 0.2, f"{len(times)} chunks from {times[0]:.1f}s to {times[-1]:.1f}s, {stop}"


def anthropic_tools():
    """The loop an agent runs: Claude asks for a tool, gets the result, then answers from it."""
    tools = [{"name": "get_order", "description": "Look up an order by its number",
              "input_schema": {"type": "object", "properties": {"number": {"type": "integer"}}, "required": ["number"]}}]
    messages = [{"role": "user", "content": "What is the status of order 4821?"}]
    options = {"model": "haiku", "max_tokens": 1000, "tools": tools, "output_config": {"effort": "low"},
               "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    first = claude.beta.messages.create(messages=messages, **options)
    calls = [b for b in first.content if b.type == "tool_use"]
    if first.stop_reason != "tool_use" or [c.input for c in calls] != [{"number": 4821}]:
        return False, first.content
    messages += [{"role": "assistant", "content": first.content}, {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": calls[0].id, "content": "status: waiting at the Tuas depot"}]}]
    last = claude.beta.messages.create(messages=messages, **options)
    return last.stop_reason == "end_turn" and "Tuas" in last.content[0].text, last.content[0].text


def openai_chat():
    r = gpt.chat.completions.create(model="haiku", messages=[
        {"role": "system", "content": "Always answer in French."}, {"role": "user", "content": "Say good morning."}])
    return "bonjour" in r.choices[0].message.content.lower(), r.choices[0].message.content


def openai_stream():
    chunks = gpt.chat.completions.create(model="haiku", stream=True,
                                         messages=[{"role": "user", "content": "Count from 1 to 5, digits only."}])
    text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    return all(d in text for d in "12345"), repr(text)


check("wrong key refused", wrong_key)
check("unknown model refused", unknown_model)
for name in MODELS:
    check(f"query {name}", lambda: query(name))
check("Anthropic SDK, history", anthropic_history)
check("Anthropic SDK, streaming", anthropic_stream)
check("Anthropic SDK, tools", anthropic_tools)
check("OpenAI SDK", openai_chat)
check("OpenAI SDK, streaming", openai_stream)
print(f"\n{failed} failed" if failed else "\nall passed")
sys.exit(bool(failed))

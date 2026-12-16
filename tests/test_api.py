import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from model_call import runner
from model_call.api import Settings, create_app
from model_call.slots import Busy, Slots

FAKE = str(Path(__file__).with_name("fake_claude.py"))
KEY = {"x-api-key": "test-key"}


def make_client(**overrides):
    return TestClient(create_app(Settings(**{"api_key": "test-key", "binary": FAKE, **overrides})), headers=KEY)


@pytest.fixture
def client():
    return make_client()


def ask(client, **body):
    return client.post("/v1/query", json=body)


def chat(client, path, messages, **extra):
    return client.post(path, json={"model": "sonnet", "max_tokens": 50, "messages": messages, **extra})


def sse(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: {")]


@pytest.mark.parametrize("path", ["/v1/query", "/v1/messages", "/v1/chat/completions"])
@pytest.mark.parametrize("headers", [{"x-api-key": "wrong"}, {"x-api-key": ""}, {"x-api-key": "", "authorization": "Bearer nope"}])
def test_wrong_key_is_refused(client, path, headers):
    assert client.post(path, json={}, headers=headers).status_code == 401


def test_bearer_token_is_accepted(client):
    headers = {"x-api-key": "", "authorization": "Bearer test-key"}
    assert client.post("/v1/query", json={"prompt": "hello"}, headers=headers).status_code == 200


def test_docs_offer_the_key_and_working_examples(client):
    spec = client.get("/openapi.json").json()
    assert spec["paths"]["/v1/messages"]["post"]["security"] == [{"APIKeyHeader": []}]
    for path in ("/v1/query", "/v1/messages", "/v1/chat/completions"):
        examples = spec["paths"][path]["post"]["requestBody"]["content"]["application/json"]["examples"]
        assert list(examples) == ["haiku", "sonnet", "opus", "fable"]
        assert client.post(path, json=examples["opus"]["value"]).status_code == 200


def test_models_lists_choices_and_default():
    body = make_client(model="haiku").get("/v1/models").json()
    assert "opus" in [m["id"] for m in body["data"]] and body["default"] == "haiku"


def test_query(client):
    body = ask(client, prompt="hello", system="be brief", model="haiku", effort="low").json()
    seen = json.loads(body["text"])
    assert (seen["prompt"], seen["system"]) == ("hello", "be brief")
    assert seen["argv"][seen["argv"].index("--model") + 1] == "haiku"
    assert seen["argv"][seen["argv"].index("--effort") + 1] == "low"
    assert seen["argv"][seen["argv"].index("--tools") + 1] == ""
    assert body["model"] == "claude-fake-1" and body["usage"]["output_tokens"] == 7


def test_query_stream(client):
    assert json.loads(ask(client, prompt="hello", stream=True).text)["prompt"] == "hello"


def test_cli_does_not_inherit_api_settings(client, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CALL_API_KEY"):
        monkeypatch.setenv(name, "x")
    assert json.loads(ask(client, prompt="hello").json()["text"])["leaked"] == []


@pytest.mark.parametrize("model", ["--dangerously-skip-permissions", "gpt-4o", "sonnet --x", "sonnet\n"])
def test_bad_model_name_is_refused(client, model):
    assert ask(client, prompt="hello", model=model).status_code == 422


@pytest.mark.parametrize("prompt, status", [("limit", 429), ("logged out", 502), ("crash", 502)])
@pytest.mark.parametrize("stream", [False, True])
def test_failures_become_http_errors(client, prompt, status, stream):
    response = ask(client, prompt=prompt, stream=stream)
    assert response.status_code == status and response.json()["error"]["message"]


def test_missing_cli():
    assert ask(make_client(binary="/no/such/claude"), prompt="hello").status_code == 500


def test_answer_longer_than_the_default_line_limit(client):
    assert len(ask(client, prompt="big").json()["text"]) == 200_000


def test_anthropic_format(client):
    body = chat(client, "/v1/messages", [{"role": "user", "content": [{"type": "text", "text": "hi"}]}], system="sys").json()
    seen = json.loads(body["content"][0]["text"])
    assert (seen["prompt"], seen["system"], body["stop_reason"]) == ("hi", "sys", "end_turn")


def test_openai_format(client):
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    body = chat(client, "/v1/chat/completions", messages).json()
    seen = json.loads(body["choices"][0]["message"]["content"])
    assert (seen["prompt"], seen["system"]) == ("hi", "sys")
    assert body["usage"] == {"prompt_tokens": 17, "completion_tokens": 7, "total_tokens": 24}


def test_history_becomes_a_transcript(client):
    messages = [{"role": "user", "content": "one"}, {"role": "assistant", "content": "two"}, {"role": "user", "content": "three"}]
    prompt = json.loads(chat(client, "/v1/messages", messages).json()["content"][0]["text"])["prompt"]
    assert prompt.index("<user>\none") < prompt.index("<assistant>\ntwo") < prompt.index("<user>\nthree")


WEATHER = {"name": "get_weather", "description": "Weather now", "input_schema": {"type": "object"}}
ASK = {"role": "user", "content": "weather?"}


def schema_sent(body):
    argv = json.loads(next(b["text"] for b in body["content"] if b["type"] == "text"))["argv"]
    return json.loads(argv[argv.index("--json-schema") + 1])["properties"]["tool_calls"]


def test_tool_call(client):
    body = chat(client, "/v1/messages", [ASK], tools=[WEATHER], output_config={"effort": "high"}).json()
    seen, call = json.loads(body["content"][0]["text"]), body["content"][1]
    assert body["stop_reason"] == "tool_use"
    assert (call["type"], call["name"], call["input"]) == ("tool_use", "get_weather", {"city": "Singapore"})
    assert "Weather now" in seen["system"] and seen["argv"][seen["argv"].index("--effort") + 1] == "high"


def test_tool_result_goes_back_to_claude(client):
    call = {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Singapore"}}
    result = {"type": "tool_result", "tool_use_id": "toolu_1", "is_error": True, "content": [{"type": "text", "text": "offline"}]}
    messages = [ASK, {"role": "assistant", "content": [call]}, {"role": "user", "content": [result]}]
    body = chat(client, "/v1/messages", messages, tools=[WEATHER]).json()
    prompt = json.loads(body["content"][0]["text"])["prompt"]
    assert body["stop_reason"] == "end_turn" and len(body["content"]) == 1
    assert '"name": "get_weather"' in prompt and '<tool_result id="toolu_1" error="true">\noffline' in prompt


def test_tool_choice(client):
    def sent(**choice):
        return chat(client, "/v1/messages", [ASK], tools=[WEATHER, {**WEATHER, "name": "other"}], tool_choice=choice)

    assert "minItems" not in schema_sent(sent(type="auto").json())
    assert schema_sent(sent(type="any", disable_parallel_tool_use=True).json())["maxItems"] == 1
    forced = schema_sent(sent(type="tool", name="other").json())
    assert forced["minItems"] == 1 and forced["items"]["properties"]["name"]["enum"] == ["other"]
    assert [b["type"] for b in sent(type="none").json()["content"]] == ["text"]
    assert sent(type="tool", name="missing").status_code == 400


def test_streamed_tool_call(client):
    events = sse(chat(client, "/v1/messages", [ASK], tools=[WEATHER], stream=True))
    started = [e["content_block"]["type"] for e in events if e["type"] == "content_block_start"]
    inputs = [e["delta"]["partial_json"] for e in events if e.get("delta", {}).get("type") == "input_json_delta"]
    assert started == ["text", "tool_use"] and json.loads(inputs[0]) == {"city": "Singapore"}
    assert events[-2]["delta"]["stop_reason"] == "tool_use" and events[-1]["type"] == "message_stop"


def test_missing_structured_reply_is_an_error(client):
    assert chat(client, "/v1/messages", [{"role": "user", "content": "no reply"}], tools=[WEATHER]).status_code == 502


def test_openai_endpoint_refuses_tools(client):
    assert chat(client, "/v1/chat/completions", [ASK], tools=[WEATHER]).status_code == 400


@pytest.mark.parametrize("extra", [{"tools": [{"name": "t"}]}, {"output_config": {"effort": "huge"}},
                                   {"response_format": {"type": "json_object"}},
                                   {"messages": [{"role": "user", "content": [{"type": "image"}]}]},
                                   {"messages": [{"role": "assistant", "content": "hi"}]}])
def test_unsupported_input_is_refused(client, extra):
    assert chat(client, "/v1/messages", **{"messages": [{"role": "user", "content": "hi"}], **extra}).status_code == 400


def test_failure_after_streaming_started(client):
    messages = [{"role": "user", "content": "fail midway"}]
    assert sse(chat(client, "/v1/messages", messages, stream=True))[-1]["error"]["message"] == "overloaded"
    assert sse(chat(client, "/v1/chat/completions", messages, stream=True))[-1]["error"]["message"] == "overloaded"


def test_full_server_queues_then_gives_up():
    async def scenario():
        slots = Slots(1, max_wait=0.2)
        await slots.acquire()
        with pytest.raises(Busy):
            await slots.acquire()
        waiter = asyncio.create_task(slots.acquire())
        await asyncio.sleep(0.05)
        slots.release()
        await waiter

    asyncio.run(scenario())


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_timeout_kills_the_process(tmp_path):
    response = ask(make_client(timeout=1), prompt=f"hang {tmp_path / 'pid'}")
    assert response.status_code == 504
    assert gone(int((tmp_path / "pid").read_text()))


def test_abandoned_stream_kills_the_process_and_frees_the_slot(tmp_path):
    async def scenario():
        slots = Slots(1)
        options = {"slots": slots, "binary": FAKE, "timeout": 30}
        items = runner.run(f"hang {tmp_path / 'pid'}", None, "sonnet", None, **options)
        assert await anext(items) == "started"
        await items.aclose()
        assert gone(int((tmp_path / "pid").read_text()))
        assert [i async for i in runner.run("hello", None, "sonnet", None, **options)]

    started = time.monotonic()
    asyncio.run(scenario())
    assert time.monotonic() - started < 10

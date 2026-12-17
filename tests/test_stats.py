import asyncio
import io
import socket
import threading
import time

import pytest
import uvicorn
from rich.console import Console

from claude_fixture import FAKE, KEY, make_client
from model_call import dashboard, runner
from model_call.api import Settings, create_app
from model_call.slots import Slots
from model_call.stats import Stats


def test_requests_are_counted_and_listed():
    client = make_client()
    client.post("/v1/query", json={"prompt": "first"})
    client.post("/v1/query", json={"prompt": "limit"})
    chat = {"model": "haiku", "messages": [{"role": "user", "content": "old"}, {"role": "assistant", "content": "ok"},
                                           {"role": "user", "content": "newest"}]}
    client.post("/v1/messages", json={**chat, "stream": True})
    client.post("/v1/chat/completions", json=chat)
    client.post("/v1/query", json={"prompt": "x"}, headers={"x-api-key": "wrong"})

    stats = client.get("/v1/stats").json()
    assert [(c["endpoint"], c["prompt"], c["status"]) for c in stats["calls"]] == [
        ("chat", "newest", "done"), ("messages", "newest", "done"), ("query", "limit", "failed"), ("query", "first", "done")]
    assert (stats["total"], stats["done"], stats["failed"], stats["active"], stats["wrong_key"]) == (4, 3, 1, 0, 1)
    assert (stats["input_tokens"], stats["output_tokens"]) == (51, 21)
    assert stats["calls"][2]["error"] == "usage limit reached"


def test_stats_need_the_key():
    assert make_client().get("/v1/stats", headers={"x-api-key": "wrong"}).status_code == 401


def test_abandoned_call_is_cancelled(tmp_path):
    async def scenario():
        stats = Stats()
        items = stats.track(runner.run(f"hang {tmp_path / 'pid'}", None, "sonnet", None, slots=Slots(1), binary=FAKE, timeout=30),
                            "query", "sonnet", "hi")
        await anext(items)
        assert stats.counts["active"] == 1
        await items.aclose()
        return stats

    stats = asyncio.run(scenario())
    assert stats.calls[0].status == "cancelled" and stats.counts["active"] == 0


def shown(renderable):
    console = Console(file=io.StringIO(), width=140)
    console.print(renderable)
    return console.file.getvalue()


def test_dashboard_shows_prompts_as_plain_text():
    client = make_client()
    client.post("/v1/query", json={"prompt": "[red]not a style[/red] \x1b[2J\nsecond line"})
    text = shown(dashboard.render(client.get("/v1/stats").json(), 8000, rows=10))
    assert "LIVE" in text and "[red]not a style[/red]" in text and "second line" in text and "\x1b[2J" not in text


@pytest.fixture
def live_port():
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(create_app(Settings(api_key="test-key", binary=FAKE)), log_level="error"))
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield listener.getsockname()[1]
    server.should_exit = True
    thread.join()


def test_status(live_port, capsys):
    assert dashboard.status(live_port, KEY) is True
    assert capsys.readouterr().out.startswith(f"model-call LIVE at http://127.0.0.1:{live_port}")
    assert dashboard.status(live_port, "wrong") is False
    assert "different API key" in capsys.readouterr().out
    with socket.create_server(("127.0.0.1", 0)) as listener:
        free = listener.getsockname()[1]
    assert dashboard.status(free, KEY) is False
    assert "model-call NOT LIVE. Nothing is running" in capsys.readouterr().out

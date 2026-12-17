import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from model_call import ngrok


@pytest.fixture
def agent(monkeypatch):
    """A stand-in for ngrok's local API, so the tests never touch a real ngrok."""
    state = {"tunnels": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"tunnels": state["tunnels"]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self):
            name = self.path.removeprefix("/api/tunnels/")
            state["tunnels"] = [t for t in state["tunnels"] if t["name"] != name]
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(ngrok, "AGENT_PORTS", [server.server_address[1]])

    def add(name, port):
        state["tunnels"].append({"name": name, "public_url": f"https://{name}.ngrok-free.dev",
                                 "config": {"addr": f"http://localhost:{port}"}})
    yield add
    server.shutdown()


@pytest.mark.parametrize("addr, port", [("http://localhost:8000", 8000), ("localhost:8001", 8001),
                                        ("8002", 8002), ("https://example.com", None), ("http://[bad", None)])
def test_local_port(addr, port):
    assert ngrok.local_port(addr) == port


def test_describe(agent):
    assert "not running" in ngrok.describe(8000, True)
    agent("other", 3000)
    assert "not for port 8000 (it forwards port 3000)" in ngrok.describe(8000, True)
    agent("ours", 8000)
    assert ngrok.describe(8000, True) == "ngrok LIVE at https://ours.ngrok-free.dev"
    assert "model-call isn't running" in ngrok.describe(8000, False)


def test_close_leaves_other_tunnels_alone(agent, monkeypatch):
    killed = []
    monkeypatch.setattr(ngrok.subprocess, "run", lambda *a, **k: killed.append(a))
    agent("other", 3000)
    agent("ours", 8000)
    closed, still_open = ngrok.close(8000)
    assert [t.name for t in closed] == ["ours"] and still_open == [] and killed == []
    assert [t.name for t in ngrok.tunnels()] == ["other"]


def test_ngrok_is_quit_only_when_it_serves_nothing_else():
    ours = ngrok.Tunnel("ours", "https://ours.ngrok-free.dev", 8000, "http://127.0.0.1:4040")
    mine_too = ngrok.Tunnel("ours-2", "https://ours-2.ngrok-free.dev", 8000, "http://127.0.0.1:4041")
    other = ngrok.Tunnel("other", "https://other.ngrok-free.dev", 3000, "http://127.0.0.1:4041")
    assert ngrok.should_quit_ngrok([ours, mine_too], [ours, mine_too])
    assert not ngrok.should_quit_ngrok([ours, other], [ours])
    assert not ngrok.should_quit_ngrok([ours, mine_too, other], [ours, mine_too])


def test_close_with_nothing_open(agent):
    assert ngrok.close(8000) == ([], [])

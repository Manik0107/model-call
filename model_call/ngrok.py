"""Find the ngrok tunnels that point at model-call, for `model-call status` and `model-call stop`."""

import http.client
import json
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

# ngrok's local API listens on 4040, or on the next free port when that one is taken.
AGENT_PORTS = range(4040, 4045)


@dataclass
class Tunnel:
    name: str
    public_url: str
    port: int | None  # the local port it forwards to
    agent: str  # address of the local API of the ngrok that runs it


def local_port(addr: str) -> int | None:
    """The port in ngrok's forwarding address: "http://localhost:8000", "localhost:8000" or "8000"."""
    if addr.isdigit():
        return int(addr)
    try:
        return urlsplit(addr if "://" in addr else f"http://{addr}").port
    except ValueError:
        return None


def tunnels() -> list[Tunnel]:
    """Every tunnel of every ngrok running on this computer."""
    found = []
    for port in AGENT_PORTS:
        agent = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(f"{agent}/api/tunnels", timeout=2) as response:
                found += [Tunnel(t["name"], t["public_url"], local_port(t["config"]["addr"]), agent)
                          for t in json.load(response)["tunnels"]]
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            continue  # nothing there, or not ngrok
    return found


def describe(port: int, server_live: bool) -> str:
    """One line for `model-call status`."""
    everything = tunnels()
    ours = [t for t in everything if t.port == port]
    if ours:
        urls = ", ".join(t.public_url for t in ours)
        warning = "" if server_live else " (model-call isn't running, so it answers with errors)"
        return f"ngrok LIVE at {urls}{warning}"
    if everything:
        others = ", ".join(sorted({str(t.port) for t in everything}))
        return f"ngrok is running, but not for port {port} (it forwards port {others})."
    return f"ngrok is not running. To reach model-call from another device: ngrok http {port}"


def should_quit_ngrok(everything: list[Tunnel], ours: list[Tunnel]) -> bool:
    """Whether to quit the ngrok program itself, rather than only closing model-call's tunnels in it."""
    # pkill stops every ngrok on this computer, so quit only when model-call is all that any of them serve.
    return all(tunnel in ours for tunnel in everything)


def close(port: int) -> tuple[list[Tunnel], list[Tunnel]]:
    """Close the tunnels to `port`. Returns the ones closed and the ones still open."""
    everything = tunnels()
    ours = [t for t in everything if t.port == port]
    if not ours:
        return [], []
    if should_quit_ngrok(everything, ours):
        subprocess.run(["pkill", "-x", "ngrok"], check=False)
    else:
        for tunnel in ours:
            request = urllib.request.Request(f"{tunnel.agent}/api/tunnels/{quote(tunnel.name)}", method="DELETE")
            try:
                urllib.request.urlopen(request, timeout=5).close()
            except (OSError, http.client.HTTPException):
                pass  # checked below
    for _ in range(20):
        left = [t for t in tunnels() if t.port == port]
        if not left:
            break
        time.sleep(0.25)
    return [t for t in ours if t not in left], left

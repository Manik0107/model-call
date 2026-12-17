"""The `model-call` command: start or stop the API, watch it, show its key, or send it a test request."""

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn

from . import ngrok
from .api import Settings, create_app
from .dashboard import NotRunning, Unavailable, dashboard, fetch, status

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "model-call" / "config.env"


def load_config() -> bool:
    """Read the config file into the environment, creating it on first use. Returns whether it was created."""
    created = not CONFIG.exists()
    if created:
        lines = ["# Settings for model-call. Restart it after a change.",
                 f"MODEL_CALL_API_KEY=mc_{secrets.token_urlsafe(32)}",
                 "MODEL_CALL_MODEL=sonnet",
                 "MODEL_CALL_PORT=8000"]
        if login := os.environ.get("CLAUDE_CONFIG_DIR"):
            lines += ["# Which Claude login to use.", f"CLAUDE_CONFIG_DIR={login}"]
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        with open(CONFIG, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            f.write("\n".join(lines) + "\n")
    for line in CONFIG.read_text().splitlines():
        name, found, value = line.partition("=")
        if found and not line.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip())
    return created


def check_claude(binary: str) -> None:
    """Stop with instructions if Claude Code is missing or signed out."""
    if not shutil.which(binary):
        raise SystemExit("Claude Code is not installed. Install it, then run model-call again:\n"
                         "  curl -fsSL https://claude.ai/install.sh | bash")
    status = subprocess.run([binary, "auth", "status"], capture_output=True, text=True)
    try:
        signed_in = json.loads(status.stdout)["loggedIn"]
    except (ValueError, KeyError, TypeError):
        return  # a version that reports this differently: let the first request decide
    if not signed_in:
        raise SystemExit("Claude Code is not signed in. Sign in, then run model-call again:\n  claude auth login")


def start(settings: Settings, port: int, first_run: bool) -> None:
    check_claude(settings.binary)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("127.0.0.1", port))  # loopback only: nothing outside this machine can connect
        except OSError:
            raise SystemExit(f"Port {port} is in use. Is model-call already running? "
                             f"To use another port: model-call --port {port + 1}") from None
        if first_run:
            print(f"Created your API key and settings in {CONFIG}\n")
        print(f"  URL       http://127.0.0.1:{port}\n"
              f"  Try it    http://127.0.0.1:{port}/docs\n"
              f"  API key   run: model-call key\n"
              f"  Watch it  run: model-call dashboard\n"
              f"  Stop      Ctrl+C, or run: model-call stop\n", flush=True)
        try:
            uvicorn.Server(uvicorn.Config(create_app(settings))).run(sockets=[listener])
        except KeyboardInterrupt:  # uvicorn shuts down cleanly on Ctrl+C, then raises it again
            pass
        # Started in the background, the shell makes it ignore Ctrl+C, so uvicorn returns instead of raising.
        print("model-call stopped.")


def listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def stop_server(port: int, key: str) -> str:
    """Stop the model-call on `port` as Ctrl+C would. Returns what happened."""
    try:
        pid = fetch(port, key).get("pid")
    except NotRunning:
        return f"model-call was not running on port {port}."
    except Unavailable as e:
        raise SystemExit(f"Could not stop model-call. {e}") from None
    if pid is None:
        raise SystemExit("This model-call is an older version that can't be stopped this way.\n"
                         "  pkill -f 'bin/model-call'")
    # The first Ctrl+C lets running requests finish; a second one makes uvicorn quit without waiting.
    for wait in (15, 5):
        os.kill(pid, signal.SIGINT)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not listening(port):
                return f"Stopped model-call on port {port}."
            time.sleep(0.2)
    raise SystemExit(f"model-call (process {pid}) did not stop. Run: kill {pid}")


def stop(settings: Settings, port: int) -> None:
    # The public address first, so nothing outside can reach the server while it shuts down.
    closed, still_open = ngrok.close(port)
    for tunnel in closed:
        print(f"Closed ngrok: {tunnel.public_url} no longer works.")
    if still_open:
        print(f"Could not close ngrok at {', '.join(t.public_url for t in still_open)}. Press Ctrl+C where it runs.")
    print(stop_server(port, settings.api_key))
    if still_open:
        raise SystemExit(1)


def show_status(settings: Settings, port: int) -> None:
    live = status(port, settings.api_key)
    print(ngrok.describe(port, live))
    if not live:
        raise SystemExit(1)


def send_test(settings: Settings, port: int) -> None:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/query", data=json.dumps({"prompt": "Say hello in five words."}).encode(),
        headers={"x-api-key": settings.api_key, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=settings.timeout) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Failed ({e.code}): {e.read().decode(errors='replace')}") from None
    except OSError:
        raise SystemExit(f"Nothing is running on port {port}. Start it in another terminal: model-call") from None
    print(f"It works. {answer['model']} says: {answer['text']}")


def main() -> None:
    if os.name == "nt":
        raise SystemExit("model-call needs macOS, Linux or WSL. On Windows, install and run it inside WSL.")
    parser = argparse.ArgumentParser(
        prog="model-call", description="A local API that answers with your Claude Code login.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="commands:\n"
               "  start      start the API (the default)\n"
               "  stop       stop the API and close its ngrok address\n"
               "  status     say whether the API and ngrok are running\n"
               "  dashboard  watch requests live\n"
               "  key        print your API key\n"
               "  test       send a test request")
    parser.add_argument("command", nargs="?", choices=("start", "stop", "status", "dashboard", "key", "test"),
                        default="start",
                        metavar="command", help="what to do, see below")
    parser.add_argument("--port", type=int, help="port to use instead of the one in the config file")
    args = parser.parse_args()

    first_run = load_config()
    settings = Settings.from_env()
    port = args.port or int(os.environ.get("MODEL_CALL_PORT", "8000"))
    if args.command == "key":
        print(settings.api_key)
    elif args.command == "test":
        send_test(settings, port)
    elif args.command == "stop":
        stop(settings, port)
    elif args.command == "status":
        show_status(settings, port)
    elif args.command == "dashboard":
        dashboard(port, settings.api_key)
    else:
        start(settings, port, first_run)

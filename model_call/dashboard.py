"""`model-call status` and the live `model-call dashboard`. Both ask the running server for its stats."""

import http.client
import json
import time
import urllib.error
import urllib.request

from rich import box
from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

COLOURS = {"active": "yellow", "done": "green", "failed": "red", "cancelled": "dim"}


class Unavailable(Exception):
    """There are no stats to show; the message says why and what to do."""


class NotRunning(Unavailable):
    """Nothing is listening on the port."""


def fetch(port: int, key: str) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/stats", headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise Unavailable(f"model-call on port {port} uses a different API key. Restart it.") from None
        raise Unavailable(f"Port {port} is used by another app or an older model-call. Restart model-call.") from None
    except (ValueError, http.client.HTTPException):
        raise Unavailable(f"Port {port} is used by another app.") from None
    except OSError:
        raise NotRunning(f"Nothing is running on port {port}. Start it in another terminal: model-call") from None


def duration(seconds: float) -> str:
    minutes, hours = int(seconds // 60), int(seconds // 3600)
    return f"{hours}h {minutes % 60}m" if hours else f"{minutes}m {int(seconds % 60)}s"


def status(port: int, key: str) -> bool:
    """Print one line about the server. Returns whether it is live."""
    try:
        stats = fetch(port, key)
    except Unavailable as e:
        print(f"model-call NOT LIVE. {e}")
        return False
    print(f"model-call LIVE at http://127.0.0.1:{port} for {duration(stats['uptime'])}. "
          f"{stats['total']} requests, {stats['active']} active, {stats['failed']} failed.")
    return True


def render(stats: dict, port: int, rows: int) -> RenderableType:
    heading = Text.assemble(("● LIVE", "bold green"), f"  http://127.0.0.1:{port}  ", (f"up {duration(stats['uptime'])}", "dim"))

    totals = Table.grid(expand=True)
    cells = [("Requests", stats["total"], "bold"), ("Active", stats["active"], "yellow"), ("Done", stats["done"], "green"),
             ("Failed", stats["failed"], "red"), ("Cancelled", stats["cancelled"], "dim"),
             ("Wrong key", stats["wrong_key"], "red" if stats["wrong_key"] else "dim"),
             ("Tokens in", stats["input_tokens"], "cyan"), ("Tokens out", stats["output_tokens"], "cyan")]
    for _ in cells:
        totals.add_column(justify="center")
    totals.add_row(*(Text(f"{value:,}", style=f"bold {style}") for _, value, style in cells))
    totals.add_row(*(Text(name, style="dim") for name, _, _ in cells))

    calls = Table(box=box.SIMPLE_HEAD, expand=True, header_style="dim")
    for name in ("Time", "Status", "Seconds", "Model", "Endpoint"):
        calls.add_column(name, no_wrap=True, justify="right" if name == "Seconds" else "left")
    calls.add_column("Request", no_wrap=True, overflow="ellipsis", ratio=1)
    for call in stats["calls"][:rows]:
        seconds = call["seconds"] if call["seconds"] is not None else time.time() - call["started"]
        # Text, not a plain string: rich would read [brackets] in a prompt as styling.
        request = Text(call["prompt"])
        if call["error"]:
            request = Text.assemble((call["error"], "red"), ("  " + call["prompt"], "dim"))
        calls.add_row(time.strftime("%H:%M:%S", time.localtime(call["started"])),
                      Text(call["status"], style=COLOURS[call["status"]]), f"{seconds:.1f}",
                      Text(call["model"].removeprefix("claude-")), call["endpoint"], request)
    recent = calls if stats["calls"] else Text("\n  No requests yet. Try: model-call test\n", style="dim")
    return Group(heading, Panel(totals, border_style="dim"), recent)


def dashboard(port: int, key: str) -> None:
    console = Console()

    def frame() -> RenderableType:
        try:
            body = render(fetch(port, key), port, rows=max(console.height - 11, 3))
        except Unavailable as e:
            body = Group(Text("● NOT LIVE", style="bold red"), Text(f"\n{e}"))
        return Group(Text("model-call dashboard", style="bold"), body, Text("\nCtrl+C to close. The API keeps running.", style="dim"))

    if not console.is_terminal:  # piped to a file or another command: print it once
        console.print(frame())
        return
    try:
        with Live(frame(), console=console, screen=True, auto_refresh=False) as live:
            while True:
                time.sleep(1)
                live.update(frame(), refresh=True)
    except KeyboardInterrupt:
        pass

import os
import socket
import stat
import subprocess
import sys

import pytest


@pytest.fixture
def run(tmp_path):
    """Run `model-call` as a user would, with its own config folder and a stand-in `claude`."""
    def call(*args, signed_in="true", installed=True):
        fake = tmp_path / "bin" / "claude"
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(f'#!/bin/sh\necho \'{{"loggedIn": {signed_in}}}\'\n')
        fake.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MODEL_CALL_", "CLAUDE_"))}
        env |= {"XDG_CONFIG_HOME": str(tmp_path), "PATH": str(fake.parent) if installed else str(tmp_path)}
        return subprocess.run([sys.executable, "-m", "model_call", *args], env=env, capture_output=True, text=True, timeout=30)
    return call


@pytest.fixture
def busy_port():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        yield str(listener.getsockname()[1])


def test_key_is_created_once_and_private(run, tmp_path):
    first, second = run("key"), run("key")
    assert first.stdout.startswith("mc_") and first.stdout == second.stdout
    assert stat.S_IMODE((tmp_path / "model-call" / "config.env").stat().st_mode) == 0o600


def test_start_explains_what_is_missing(run, busy_port):
    assert "claude.ai/install.sh" in run(installed=False).stderr
    assert "claude auth login" in run(signed_in="false").stderr
    assert f"Port {busy_port} is in use" in run("--port", busy_port).stderr


def test_test_command_says_when_nothing_is_running(run):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        free = str(listener.getsockname()[1])
    assert "Start it in another terminal" in run("test", "--port", free).stderr

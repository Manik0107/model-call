import os
import signal
import socket
import stat
import subprocess
import sys

import pytest


@pytest.fixture
def run(tmp_path):
    """Run `model-call` as a user would, with its own config folder and a stand-in `claude`."""
    def call(*args, signed_in="true", installed=True, ctrl_c=False, background=False):
        fake = tmp_path / "bin" / "claude"
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(f'#!/bin/sh\necho \'{{"loggedIn": {signed_in}}}\'\n')
        fake.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MODEL_CALL_", "CLAUDE_"))}
        env |= {"XDG_CONFIG_HOME": str(tmp_path), "PATH": str(fake.parent) if installed else str(tmp_path)}
        command = [sys.executable, "-m", "model_call", *args]
        if background:
            # As `model-call &` from a shell script: the shell makes background jobs ignore Ctrl+C.
            process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                       preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
            for line in process.stderr:
                if "startup complete" in line:
                    break
            return process
        if not ctrl_c:
            return subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            for line in process.stderr:
                if "startup complete" in line:
                    break
            process.send_signal(signal.SIGINT)
            stdout, stderr = process.communicate(timeout=30)
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    return call


@pytest.fixture
def free_port():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = str(listener.getsockname()[1])
    return port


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


def test_test_command_says_when_nothing_is_running(run, free_port):
    assert "Start it in another terminal" in run("test", "--port", free_port).stderr


def test_ctrl_c_stops_without_a_traceback(run, free_port):
    stopped = run("--port", free_port, ctrl_c=True)
    assert stopped.returncode == 0 and "model-call stopped." in stopped.stdout
    assert "Traceback" not in stopped.stderr


def test_stop_command_stops_a_background_server(run, free_port):
    with run("--port", free_port, background=True) as server:
        status = run("status", "--port", free_port)
        assert status.returncode == 0 and "model-call LIVE" in status.stdout and "ngrok" in status.stdout
        stopped = run("stop", "--port", free_port)
        assert stopped.returncode == 0 and f"Stopped model-call on port {free_port}." in stopped.stdout
        stdout, stderr = server.communicate(timeout=30)
    assert server.returncode == 0 and "model-call stopped." in stdout and "Traceback" not in stderr


def test_stop_and_status_say_when_nothing_is_running(run, free_port):
    assert "was not running" in run("stop", "--port", free_port).stdout
    status = run("status", "--port", free_port)
    assert status.returncode == 1 and "NOT LIVE" in status.stdout and "ngrok" in status.stdout

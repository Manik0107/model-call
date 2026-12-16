"""A test client whose API runs tests/fake_claude.py instead of the real CLI."""

from pathlib import Path

from fastapi.testclient import TestClient

from model_call.api import Settings, create_app

FAKE = str(Path(__file__).with_name("fake_claude.py"))
KEY = "test-key"


def make_client(**overrides):
    return TestClient(create_app(Settings(**{"api_key": KEY, "binary": FAKE, **overrides})), headers={"x-api-key": KEY})

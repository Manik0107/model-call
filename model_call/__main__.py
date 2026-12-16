import os

import uvicorn

from .api import Settings, create_app

# Loopback only: nothing outside this machine can connect.
uvicorn.run(create_app(Settings.from_env()), host="127.0.0.1", port=int(os.environ.get("CLAUDE_CALL_PORT", "8000")))

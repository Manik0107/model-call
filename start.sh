#!/usr/bin/env bash
# Start the API on http://127.0.0.1:8000. The first run creates .env with a random API key.
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -f .env ]]; then
  umask 077
  {
    echo "CLAUDE_CALL_API_KEY=$(python3 -c 'import secrets; print("cc_" + secrets.token_urlsafe(32))')"
    echo "CLAUDE_CALL_MODEL=sonnet"
    echo "CLAUDE_CALL_PORT=8000"
    # Which Claude login to use. Pinned so it does not depend on the shell that starts the server.
    if [[ -n "${CLAUDE_CONFIG_DIR:-}" ]]; then echo "CLAUDE_CONFIG_DIR=$CLAUDE_CONFIG_DIR"; fi
  } > .env
  echo "Created .env with a new API key."
fi
exec uv run --env-file .env python -m model_call

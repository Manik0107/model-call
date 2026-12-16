#!/usr/bin/env python3
"""Stands in for the `claude` CLI. The prompt picks the behaviour; otherwise it echoes what it was given."""

import json
import os
import sys
import time
from pathlib import Path


def emit(**event):
    print(json.dumps(event), flush=True)


def text(value):
    emit(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": value}})


prompt = sys.stdin.read()
if prompt == "crash":
    sys.exit("boom")
emit(type="system", subtype="init", model="claude-fake-1")
if prompt == "limit":
    emit(type="result", is_error=True, api_error_status=429, result="usage limit reached")
    sys.exit(1)
if prompt == "logged out":
    emit(type="result", is_error=True, api_error_status=401, result="please log in")
    sys.exit(1)
if prompt.startswith("hang "):
    Path(prompt.removeprefix("hang ")).write_text(str(os.getpid()))
    text("started")
    time.sleep(60)
if prompt == "fail midway":
    text("partial")
    emit(type="result", is_error=True, api_error_status=529, result="overloaded")
    sys.exit(1)
if "--json-schema" in sys.argv:
    schema = json.loads(sys.argv[sys.argv.index("--json-schema") + 1])
    seen = json.dumps({"prompt": prompt, "system": Path("system.txt").read_text(), "argv": sys.argv[1:]})
    name = schema["properties"]["tool_calls"]["items"]["properties"]["name"]["enum"][0]
    calls = [] if "<tool_result" in prompt else [{"name": name, "input": {"city": "Singapore"}}]
    text("not part of the reply")
    emit(type="result", is_error=False, result="", stop_reason="tool_use", usage={"output_tokens": 7},
         structured_output=None if prompt == "no reply" else {"text": seen, "tool_calls": calls})
    sys.exit()
if prompt == "big":
    answer = "x" * 200_000
    text(answer)
else:
    answer = json.dumps({"prompt": prompt, "system": Path("system.txt").read_text(), "argv": sys.argv[1:],
                         "leaked": sorted(k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE_CALL_API")))})
    for i in range(0, len(answer), 40):
        text(answer[i:i + 40])
emit(type="assistant", message={"content": [{"type": "text", "text": answer}]})
emit(type="result", is_error=False, result=answer, stop_reason="end_turn",
     usage={"input_tokens": 2, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 7})

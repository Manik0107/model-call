# model-call

A small API on your own computer that answers with your Claude Code login. Your apps can call it over HTTP, or with the Anthropic and OpenAI SDKs.

```mermaid
flowchart LR
    subgraph computer["Your computer"]
        app["Your app"] -->|"HTTP + API key"| api["model-call<br/>127.0.0.1:8000"]
        api --> cli["Claude Code<br/>your login"]
    end
    cli --> claude["Claude"]
```

## Install

You need macOS, Linux or WSL.

**1. Install Claude Code and sign in**

```bash
curl -fsSL https://claude.ai/install.sh | bash
claude auth login
```

**2. Install uv**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**3. Install model-call**

```bash
uv tool install git+https://github.com/Manik0107/model-call
```

If a command isn't found after installing it, open a new terminal.

## Use

**Start it** and leave it running:

```bash
model-call
```

**Check it** from a second terminal:

```bash
model-call test
```

**Get your API key**, which was created for you on the first run:

```bash
model-call key
```

**See whether it's running:**

```bash
model-call status
```

**Watch requests live:**

```bash
model-call dashboard
```

The dashboard shows how many requests came in, which are active, failed or done, the tokens used, and the latest requests with the start of each prompt. This is kept in memory only, so it resets when model-call restarts.

You can also try it in the browser at http://127.0.0.1:8000/docs. Click **Authorize** and paste your key first.

## Call it from your code

**curl**

```bash
curl http://127.0.0.1:8000/v1/query \
  -H "x-api-key: $(model-call key)" \
  -H "content-type: application/json" \
  -d '{"prompt": "Explain DNS in two sentences.", "model": "sonnet"}'
```

The answer is in the `text` field. Only `prompt` is required; you can add `system`, `model`, `effort` and `stream`.

**Anthropic SDK**

```python
import anthropic

client = anthropic.Anthropic(base_url="http://127.0.0.1:8000", api_key="YOUR_KEY")
reply = client.messages.create(
    model="sonnet",
    max_tokens=1000,
    messages=[{"role": "user", "content": "Hello"}],
)
print(reply.content[0].text)
```

**OpenAI SDK**

```python
import openai

client = openai.OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="YOUR_KEY")
reply = client.chat.completions.create(
    model="sonnet",
    messages=[{"role": "user", "content": "Hello"}],
)
print(reply.choices[0].message.content)
```

**Models:** `haiku`, `sonnet`, `opus`, `fable`, or a full name such as `claude-opus-5-5`. Your Claude plan decides which ones work.

## What works

| | `/v1/query` | `/v1/messages` (Anthropic) | `/v1/chat/completions` (OpenAI) |
|---|---|---|---|
| Text and streaming | Yes | Yes | Yes |
| Chat history | No | Yes | Yes |
| Tool calling | No | Yes | No |

Images and enforced JSON output return an error. `max_tokens` and `temperature` are ignored.

## Settings

Settings are in `~/.config/model-call/config.env`. Restart model-call after changing them.

| Setting | Default | Meaning |
|---|---|---|
| `MODEL_CALL_API_KEY` | created for you | The key your apps send |
| `MODEL_CALL_MODEL` | `sonnet` | Model for `/v1/query` when a request doesn't name one |
| `MODEL_CALL_PORT` | `8000` | Port to listen on |
| `MODEL_CALL_PARALLEL` | `4` | Requests answered at once; others wait up to 60 seconds |
| `MODEL_CALL_TIMEOUT` | `600` | Seconds before a request is stopped |

## If something goes wrong

| You see | Do this |
|---|---|
| `missing or wrong API key` | Send the key from `model-call key` in the `x-api-key` header |
| `Port 8000 is in use` | It may already be running. Otherwise use `model-call --port 8001` |
| `unknown option` | Update Claude Code: `claude update` |
| `Claude Code is not signed in` | Run `claude auth login` |

**Update:** `uv tool upgrade model-call`
**Uninstall:** `uv tool uninstall model-call`

## Before you use it

- **Use your own Claude login, for yourself.** Requests count against your plan. Check that [Anthropic's terms](https://www.anthropic.com/legal) allow your use, and use the official API for anything you offer to other people.
- **Your prompts go to Anthropic.** Don't send personal or customer data unless you're allowed to.
- **It only accepts connections from your own computer.** If you open it up with a tunnel such as ngrok, anyone with your key can use your plan.

## Development

```bash
git clone https://github.com/Manik0107/model-call && cd model-call
uv run model-call                     # run from source
uv run pytest                         # tests, no Claude calls
uv run python tests/live_check.py     # real Claude calls, uses a little of your plan
```

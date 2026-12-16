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

## Use it in an existing project

These steps work for a person or an AI coding assistant.

**1. Make sure it's running.** This should say `LIVE`:

```bash
model-call status
```

**2. Add the settings to your project's `.env`.** If your project uses the Anthropic SDK:

```
ANTHROPIC_BASE_URL=http://127.0.0.1:8000
ANTHROPIC_API_KEY=<output of model-call key>
```

If it uses the OpenAI SDK:

```
OPENAI_BASE_URL=http://127.0.0.1:8000/v1
OPENAI_API_KEY=<output of model-call key>
```

Both SDKs read these settings themselves, so you often don't need to change any code. If your code passes its own `base_url` or `api_key`, change it there instead.

**3. Check the model names.** Claude names already work. OpenAI names such as `gpt-4o` are refused, so change them to `sonnet`, `haiku` or `opus`.

**4. Check the features.** If your project uses tools, it must use the Anthropic SDK. See [What works](#what-works) for the rest.

**5. Run your project** and watch its requests arrive with `model-call dashboard`.

Things to watch for:

- **Keep these settings in the project.** Don't `export` them in your shell profile, or Claude Code itself will send its requests to model-call.
- **Keep the key out of Git.** Make sure `.env` is in your `.gitignore`.
- **Docker:** inside a container, `127.0.0.1` is the container, not your computer. On Linux, run the container with `--network host`. On Docker Desktop, try `http://host.docker.internal:8000`.

<details>
<summary><b>Notes for AI coding assistants</b></summary>

- Ask the user to run `claude auth login` themselves; it opens a browser.
- Don't print the key or write it anywhere except the project's ignored `.env`. If you aren't allowed to read it, ask the user to add it.
- Check that `.env` is ignored by Git before adding the key.
- Start `model-call` in the background, because it keeps running until it's stopped.
- Change only the base URL, key and model names. Leave the project's other code alone.
- Finish by sending one small request through the project, not only `model-call test`, and report the result.
- If the project needs images, enforced JSON output, embeddings, or tools through the OpenAI SDK, tell the user that model-call doesn't support it. Don't build a workaround without asking.

</details>

### Keep it running in the background

```bash
nohup model-call > ~/model-call.log 2>&1 &
```

To stop it:

```bash
pkill -f 'bin/model-call$'
```

It doesn't start again by itself after a reboot.

## Use it from another device

[ngrok](https://ngrok.com) gives model-call a public `https://` address, so you can reach it from your phone, another laptop or a server.

> **This puts model-call on the internet.** Anyone with your URL and key can use your Claude plan, so don't share them. Other people should install model-call and use their own login. On a work computer, check that your company allows it.

**Step 1. Set up ngrok (only once).** Create a free account at https://ngrok.com, then [install ngrok](https://ngrok.com/download). Copy your token from https://dashboard.ngrok.com/get-started/your-authtoken and run:

```bash
ngrok config add-authtoken YOUR_TOKEN
```

**Step 2. Start model-call** in one terminal:

```bash
model-call
```

**Step 3. Start ngrok** in a second terminal:

```bash
ngrok http 8000
```

**Step 4. Copy your URL.** It's the `https://` address on the `Forwarding` line:

```
Forwarding   https://abcd-1234.ngrok-free.app -> http://localhost:8000
```

**Step 5. Get your API key** in a third terminal:

```bash
model-call key
```

**Step 6. Test it from the other device,** using your own URL and key:

```bash
curl https://abcd-1234.ngrok-free.app/v1/query \
  -H "x-api-key: YOUR_KEY" \
  -H "content-type: application/json" \
  -d '{"prompt": "Say hello"}'
```

**Step 7. Put the URL and key in your app:**

| Your app uses | Base URL |
|---|---|
| HTTP | `https://abcd-1234.ngrok-free.app/v1/query` |
| Anthropic SDK | `https://abcd-1234.ngrok-free.app` |
| OpenAI SDK | `https://abcd-1234.ngrok-free.app/v1` |

**Step 8. Close it when you're done.** Press Ctrl+C in the ngrok terminal. The public address stops working straight away.

**Good to know**

- Your computer must stay on and awake, with both model-call and ngrok running.
- If your URL changes each time, look for a fixed domain at https://dashboard.ngrok.com/domains and start ngrok with `ngrok http 8000 --url https://YOUR_DOMAIN`.
- Watch `model-call dashboard`. If **Wrong key** keeps rising, someone may be trying to get in, so close ngrok.
- If your key leaks, delete `~/.config/model-call/config.env` and restart model-call to get a new one. This also resets your other settings.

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
| `Error code: 422` | Usually a model name it doesn't know, such as `gpt-4o`. Use `sonnet`, `haiku` or `opus` |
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

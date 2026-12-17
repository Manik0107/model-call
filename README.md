# model-call

A small API on your computer that answers with your Claude Code login. Call it over HTTP or with the Anthropic and OpenAI SDKs.

```mermaid
flowchart LR
    subgraph computer["Your computer"]
        app["Your app"] -->|"HTTP + API key"| api["model-call<br/>127.0.0.1:8000"]
        api --> cli["Claude Code<br/>your login"]
    end
    cli --> claude["Claude"]
```

## Install

Needs macOS, Linux or WSL.

```bash
curl -fsSL https://claude.ai/install.sh | bash             # 1. Claude Code
claude auth login                                          #    and sign in
curl -LsSf https://astral.sh/uv/install.sh | sh            # 2. uv
uv tool install git+https://github.com/Manik0107/model-call  # 3. model-call
```

Command not found? Open a new terminal.

## Commands

| Command | What it does |
|---|---|
| `model-call` | Start it. Leave it running. |
| `model-call stop` | Stop it, and close its ngrok address if it has one |
| `model-call status` | Say whether model-call and ngrok are running, with the ngrok URL |
| `model-call test` | Send a test request |
| `model-call key` | Print your API key (created on the first run) |
| `model-call dashboard` | Watch requests live |

The dashboard shows requests in, active, failed and done, tokens used, and the latest requests with the start of each prompt. It's kept in memory, so it resets when model-call restarts.

To try it in a browser, open http://127.0.0.1:8000/docs, click **Authorize** and paste your key.

**Run it in the background:** `nohup model-call > ~/model-call.log 2>&1 &`. Stop it with `model-call stop`. It doesn't start again by itself after a reboot.

## Call it

```bash
curl http://127.0.0.1:8000/v1/query \
  -H "x-api-key: $(model-call key)" \
  -H "content-type: application/json" \
  -d '{"prompt": "Explain DNS in two sentences.", "model": "sonnet"}'
```

The answer is in `text`. Only `prompt` is required; you can add `system`, `model`, `effort` and `stream`.

```python
import anthropic
client = anthropic.Anthropic(base_url="http://127.0.0.1:8000", api_key="YOUR_KEY")
reply = client.messages.create(model="sonnet", max_tokens=1000,
                               messages=[{"role": "user", "content": "Hello"}])
print(reply.content[0].text)
```

```python
import openai
client = openai.OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="YOUR_KEY")
reply = client.chat.completions.create(model="sonnet",
                                       messages=[{"role": "user", "content": "Hello"}])
print(reply.choices[0].message.content)
```

**Models:** `haiku`, `sonnet`, `opus`, `fable`, or a full name such as `claude-opus-5-5`. Your Claude plan decides which ones work.

### What works

| | `/v1/query` | `/v1/messages` (Anthropic) | `/v1/chat/completions` (OpenAI) |
|---|---|---|---|
| Text and streaming | Yes | Yes | Yes |
| Chat history | No | Yes | Yes |
| Tool calling | No | Yes | No |

Images and enforced JSON output return an error. `max_tokens` and `temperature` are ignored.

## Use it in an existing project

For a person or an AI coding assistant:

1. Check that `model-call status` says `LIVE`.
2. Add the settings to the project's `.env`:

   | SDK | Settings |
   |---|---|
   | Anthropic | `ANTHROPIC_BASE_URL=http://127.0.0.1:8000`<br>`ANTHROPIC_API_KEY=<output of model-call key>` |
   | OpenAI | `OPENAI_BASE_URL=http://127.0.0.1:8000/v1`<br>`OPENAI_API_KEY=<output of model-call key>` |

   Both SDKs read these themselves, so you often don't need to change any code. If the code passes its own `base_url` or `api_key`, change it there.
3. Change OpenAI model names such as `gpt-4o`, which are refused, to `sonnet`, `haiku` or `opus`. Claude names already work.
4. Tools need the Anthropic SDK. See [What works](#what-works).
5. Run the project and watch its requests with `model-call dashboard`.

- **Keep the settings in the project.** Don't `export` them in your shell profile, or Claude Code itself will send its requests to model-call.
- **Keep the key out of Git.** Check that `.env` is in `.gitignore`.
- **Docker:** inside a container, `127.0.0.1` is the container. On Linux use `--network host`; on Docker Desktop try `http://host.docker.internal:8000`.

<details>
<summary><b>Notes for AI coding assistants</b></summary>

- Ask the user to run `claude auth login` themselves; it opens a browser.
- Don't print the key or write it anywhere except the project's ignored `.env`. If you can't read it, ask the user to add it.
- Check that `.env` is ignored by Git before adding the key.
- Start `model-call` in the background, because it runs until stopped.
- Change only the base URL, key and model names. Leave the rest of the code alone.
- Finish by sending one small request through the project, not only `model-call test`, and report the result.
- If the project needs images, enforced JSON output, embeddings, or tools through the OpenAI SDK, say model-call doesn't support it. Don't build a workaround without asking.

</details>

## Use it from another device

[ngrok](https://ngrok.com) gives model-call a public `https://` address for your phone, another laptop or a server.

> **This puts model-call on the internet.** Anyone with your URL and key can use your Claude plan, so don't share them. Other people should install model-call with their own login. On a work computer, check that your company allows it.

1. **Once:** create a free account at https://ngrok.com, [install ngrok](https://ngrok.com/download), then copy your token from https://dashboard.ngrok.com/get-started/your-authtoken and run `ngrok config add-authtoken YOUR_TOKEN`.
2. Start `model-call`, then in a second terminal `ngrok http 8000`.
3. Run `model-call status` to see your URL, such as `https://abcd-1234.ngrok-free.app`. It's also on ngrok's `Forwarding` line.
4. Test it from the other device with your URL and the key from `model-call key`:

   ```bash
   curl https://abcd-1234.ngrok-free.app/v1/query \
     -H "x-api-key: YOUR_KEY" -H "content-type: application/json" \
     -d '{"prompt": "Say hello"}'
   ```
5. Use it in your app:

   | Your app uses | Base URL |
   |---|---|
   | HTTP | `https://abcd-1234.ngrok-free.app/v1/query` |
   | Anthropic SDK | `https://abcd-1234.ngrok-free.app` |
   | OpenAI SDK | `https://abcd-1234.ngrok-free.app/v1` |
6. When you're done, run `model-call stop` or press Ctrl+C in the ngrok terminal. The address stops working straight away.

- Your computer must stay on, awake and online, with model-call and ngrok running.
- If the URL changes each time, get a fixed domain at https://dashboard.ngrok.com/domains and run `ngrok http 8000 --url https://YOUR_DOMAIN`.
- If **Wrong key** keeps rising in `model-call dashboard`, someone may be trying to get in, so close ngrok.
- If your key leaks, delete `~/.config/model-call/config.env` and restart model-call to get a new one. This also resets your other settings.

## Settings

In `~/.config/model-call/config.env`. Restart model-call after a change.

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
| `Error code: 422` | Usually an unknown model name such as `gpt-4o`. Use `sonnet`, `haiku` or `opus` |
| `Port 8000 is in use` | It may already be running. Otherwise use `model-call --port 8001` |
| `unknown option` | Update Claude Code: `claude update` |
| `Claude Code is not signed in` | Run `claude auth login` |
| `older version that can't be stopped this way` | Run `pkill -f 'bin/model-call'` once, then start it again |

**Update:** `uv tool upgrade model-call` · **Uninstall:** `uv tool uninstall model-call`

## Before you use it

- **Use your own Claude login, for yourself.** Requests count against your plan. Check that [Anthropic's terms](https://www.anthropic.com/legal) allow your use, and use the official API for anything you offer to other people.
- **Your prompts go to Anthropic.** Don't send personal or customer data unless you're allowed to.
- **It only accepts connections from your own computer.** A tunnel such as ngrok opens it up, and then anyone with your key can use your plan.

## Development

```bash
git clone https://github.com/Manik0107/model-call && cd model-call
uv run model-call                     # run from source
uv run pytest                         # tests, no Claude calls
uv run python tests/live_check.py     # real Claude calls, uses a little of your plan
```

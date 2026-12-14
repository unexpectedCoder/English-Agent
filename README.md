# English Agent

A personal English-learning memory and review service. You collect words,
phrases and grammar points; the app schedules reviews and uses any
OpenAI-compatible LLM to generate short production drills and evaluate your
answers. It ships with a small mobile-friendly web UI (PWA) at `/app`.

## Features

- Learning items (word, expression, collocation, idiom, phrasal verb,
  grammar, personal error) with spaced-repetition scheduling and a stage
  ladder (`recognition` -> `controlled` -> `guided` -> `spontaneous` ->
  `delayed`).
- LLM drills: generation, evaluation, validation and bounded repair retries.
- Quick intake from free-form text or voice.
- Optional voice input (speech-to-text) and speech output (text-to-speech).
- Deterministic weekly report at `/app/report`.

## Quick start

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env          # then fill in LLM_BASE_URL and LLM_MODEL
DATABASE_URL=sqlite:///./data/english-agent.db .venv/bin/uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/app>. API docs are at `/docs`.

### Docker

```sh
docker compose up --build -d
```

The container binds to `127.0.0.1:8000` only and stores SQLite data in
`./data`. The compose file uses the optional `env_file` form, which needs
Docker Compose 2.24 or newer.

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:////data/english-agent.db` | SQLAlchemy URL (SQLite only) |
| `LLM_BASE_URL` | – | OpenAI-compatible base URL |
| `LLM_API_KEY` | – | API key, if the provider needs one |
| `LLM_MODEL` | – | Model name |
| `LLM_TIMEOUT_SECONDS` | `60` | Request timeout |
| `LLM_MAX_ATTEMPTS` | `3` | Attempts per call, including repairs |
| `LLM_RETRY_BACKOFF_SECONDS` | `0.5` | Linear retry backoff |
| `LLM_JSON_MODE` | `true` | Send `response_format: json_object` |
| `LLM_TEMPERATURE` | `auto` | `auto`, `off`, or a fixed number |
| `DRILL_TTL_HOURS` | `48` | Unanswered drill lifetime |
| `DRILL_MIN_RESPONSE_WORDS` | `4` | Minimum answer length |
| `TRANSCRIBE_MODEL` | – | Enables voice input when set |
| `TRANSCRIBE_BASE_URL` | LLM URL | Transcription endpoint |
| `TRANSCRIBE_TIMEOUT_SECONDS` | LLM timeout | |
| `TTS_MODEL` | – | Enables server speech output when set |
| `TTS_BASE_URL` | LLM URL | Speech endpoint |
| `TTS_TIMEOUT_SECONDS` | LLM timeout | |
| `TTS_VOICE` | `alloy` | Voice name |
| `TTS_SPEED` | `0.85` | Playback speed (0.25-4.0) |

## Private remote access with Tailscale (example)

The app has no login, so keep it off the public internet. One simple option
is [Tailscale](https://tailscale.com): the container listens on localhost
only, and `tailscale serve` publishes it over HTTPS to your own devices
(your tailnet).

1. **Install Tailscale** on the server and on your phone/laptop, and sign in
   to the same account on each: <https://tailscale.com/download>.
   On the server:

   ```sh
   sudo tailscale up
   ```

2. **Enable HTTPS** (one-time, needed for `tailscale serve` certificates and
   for the PWA install and microphone access, which require HTTPS). In the
   admin console (<https://login.tailscale.com/admin/dns>) turn on
   *MagicDNS* and *HTTPS Certificates*.

3. **Start the app** so it listens on `127.0.0.1:8000`:

   ```sh
   docker compose up --build -d
   curl http://127.0.0.1:8000/health   # {"status":"ok"}
   ```

4. **Publish it to your tailnet** (run in the background so it survives
   logout):

   ```sh
   sudo tailscale serve --bg 8000
   tailscale serve status
   ```

   On older Tailscale versions the command is
   `sudo tailscale serve --bg http://127.0.0.1:8000`.

5. **Open it** from any device on your tailnet at
   `https://<machine-name>.<tailnet-name>.ts.net/app`. The exact URL is
   printed by `tailscale serve status`. On a phone, use *Add to Home Screen*
   to install the PWA.

6. **Stop sharing** when you no longer need it:

   ```sh
   sudo tailscale serve reset
   ```

Notes:

- Use `tailscale serve`, **not** `tailscale funnel`. Funnel exposes the
  service to the whole internet, and this app has no authentication.
- Only devices signed in to your tailnet can reach the URL. To limit it
  further, restrict access with Tailscale ACLs in the admin console.
- The compose file binds to `127.0.0.1`, so the app is not reachable on the
  server's LAN address; Tailscale is the only way in.
- If the page does not load, check `tailscale status`, confirm the container
  is healthy with `docker compose ps`, and re-run
  `tailscale serve status`.

## Tests

```sh
.venv/bin/pytest
```

The suite uses fake LLM, transcription and speech clients; no network is
needed. To try a real provider once:

```sh
.venv/bin/python -m scripts.smoke_llm
```

## Project layout

```
app/
  main.py            FastAPI routes
  services.py        scheduling and stage progression
  drill_service.py   drill generation, evaluation, lifecycle
  item_intake.py     quick-add item preparation
  reports.py         weekly report aggregation
  llm/               provider clients, prompts, validation
  web/               learner UI (PWA)
scripts/smoke_llm.py live provider check
tests/               pytest suite
```

## Security note

The API has **no authentication**. It is designed to run on a private
network (for example behind Tailscale Serve) with the container bound to
localhost. Do not expose it to the public internet as-is (see the Tailscale section
above for a private setup).

## License

See `LICENSE`.

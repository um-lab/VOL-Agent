# fal and OpenRouter configuration

Create an API key for each provider. Two empty-value templates ship with the repository; neither contains real keys.

| File | Role |
| --- | --- |
| `.env.example` | The active setup path: copy to `.env`, fill in your keys, and load them into the shell. |
| `.api_keys.example.json` | A format reference with the `fal` and `openrouter` key names, kept for users who prefer a JSON key file. |

```sh
cp .env.example .env
# Edit .env, then:
set -a; source .env; set +a
python -m pip install -r requirements.txt
```

Credentials are read **only** from the environment variables `FAL_KEY` and `OPENROUTER_API_KEY`, declared as `api_key_env` in `config/models.json` and consumed by `credential()` in `models/types.py`. The application does not load `.env` automatically, does not read `.api_keys.json`, and offers no `--api-key-file` option. Copying `.api_keys.example.json` to `.api_keys.json` therefore has no effect on a run; that template documents the legacy key-file shape only.

Keep keys private; each user supplies their own keys, and never commit `.env` or `.api_keys.json`. Some checkouts ship a `.gitignore` that excludes both; the published repository does not, so register them locally before creating key files, and avoid a blind `git add -A`:

```sh
printf '.env\n.api_keys.json\n' >> .git/info/exclude
```

Local media is uploaded to that user's fal storage. Existing external URLs and data URIs are passed through. File URL access and expiration must allow the model provider to fetch the media; fal URLs may be accessible to anyone with the link.

| Purpose | Configured model | Channel |
| --- | --- | --- |
| Text and still-image review | `gpt-6.1-sol` | OpenRouter (`openai/gpt-6.1-sol`) |
| Video review | `gemini-3.7-flash` | OpenRouter (`google/gemini-3.7-flash`) |
| Image generation | `gpt-image-2` | fal (`openai/gpt-image-2`) |
| First-frame image editing | `nano-banana-2` | fal (`fal-ai/nano-banana-2`) |
| Video generation | `minimax-h3` | fal (`minimax/h3`) |

CLI model overrides use the names in `config/models.json`. Provider availability, model access, and media input limits depend on the account and selected endpoint. The video adapter rejects combinations that its specific endpoint cannot preserve: first/last-frame locks cannot be combined with reference images or video in one request. For takewise generation each reference clip must be 2–15 seconds; output is generated for at least 5 seconds and trimmed to the original take duration. Audio is generated separately for each take and its continuity across cuts remains unverified.

The CLI sets `VOL_PAID_JOURNAL_DIR` to the run directory unless already supplied. Direct Python media calls must set it to a persistent directory to resume submitted jobs and prevent unsafe retries. Fal and OpenRouter API calls consume the user's own account credits.

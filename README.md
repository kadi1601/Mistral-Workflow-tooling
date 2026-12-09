# hn-digest

A Mistral Workflow that turns the Hacker News front page into a tech-industry
email digest with a short podcast-style audio brief attached.

## What it does

1. Fetches the HN front page from the Algolia HN API.
2. Uses `mistral-medium-latest` to keep **tech industry news only** (companies,
   products, funding and M&A, AI infrastructure, security, industry regulation)
   and drop personal blogs, essays, tutorials and non-tech topics.
3. Writes a one-line summary per story, an email, and a 180–220 word podcast
   script.
4. Renders the script to MP3 with Voxtral TTS (`voxtral-mini-tts-3-0`, US male
   voice `voice_485`).
5. Emails the digest to you via the Gmail connector, with the MP3 attached.

## Running it

The workflow `hn-tech-digest` is a **one-shot** workflow: start it manually
from [Studio › Workflows](https://console.mistral.ai/build/workflows) (Start
workflow). It is not scheduled.

Input (all optional):

```json
{"recipient_email": "kadizaoui85@gmail.com", "max_stories": 8}
```

It runs `on_behalf_of` the triggering user: the Gmail connector uses your own
Gmail credentials, so the first run from Studio may show an OAuth prompt.

## Layout

- `apps/worker/src/worker/workflows/hn_tech_digest.py` — the workflow
- `apps/worker/tests/test_hn_tech_digest.py` — end-to-end test with mocked
  HN/LLM/TTS/Gmail effects
- `deploy/docker/Dockerfile.worker` — worker image for managed deployments

## Development

```bash
bash tools/uv.sh sync --all-packages
cd apps/worker && uv run --all-packages pytest tests -q
```

Advisory workflow rules:

```bash
bash tools/uv.sh tool run semgrep@1.176.0 \
  --config .agents/skills/capability-workflows/scripts/linting/rules \
  --metrics=off apps/worker/src/worker/workflows
```

Deploy: `mistral apps deploy` (or create a managed deployment in Studio with
Dockerfile path `deploy/docker/Dockerfile.worker`, hardened for OBO).

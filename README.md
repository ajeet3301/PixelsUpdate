# PixelsUpdate — Serverless Telegram Morning Briefing Bot

> **Repo Description:** Lightweight, 100% free Telegram Morning Briefing Bot running on GitHub Actions + a private GitHub Gist, with Groq AI summaries, Open-Meteo weather/US AQI, and local hackathon discovery.
>
> **Topics:** `telegram-bot` `github-actions` `groq` `python` `open-meteo`

A lightweight, 100% free Telegram Morning Briefing Bot in Python that needs **no server** and **no database**. It runs entirely on **GitHub Actions** and stores state for up to `MAX_USERS` (default 3) users in a single private **GitHub Gist**.

## Sample Briefing
```text
☀️ Good morning Friend, these are today's news headlines — 08 Dec 2026
🌤 New Delhi: High 24°C / Low 11°C, 0% rain · US AQI 185 (Unhealthy) — carry a mask outdoors

🚀 Top Tech & AI Headlines

• Copanion: Towards a Trustworthy Autonomous Research Agent
  Autonomous research agent accelerating scientific discovery and AI R&D. (Read)

• Joint statement from Anthropic and OpenAI on recent advances in cryptography
  964 points, 690 comments on Hacker News (Read)

📍 New Delhi & Delhi NCR: Tech Events & Opportunities

• Kalpa 2026: Deep Tech Hackathon
  Mode: online · Deadline: 2027-01-24 · Prize: 150000 (Details)
```

## Architecture
- **Daily Briefing (`daily_brief.yml`)**: Scheduled at `0 2 * * *` UTC (~7:30 AM IST; GitHub scheduled runs may start late). Shares a concurrency group (`bot-runner`) and claims the IST date in the Gist before sending so briefings never duplicate.
- **Listener (`listener.yml`)**: Runs every 5 minutes (`*/5 * * * *`), long-polls Telegram `getUpdates` for ~270s (private chats only) with exponential backoff on errors, and acts as a morning catch-up if `daily_brief.yml` was delayed.
- **Keep-Alive (`keepalive.yml`)**: Runs monthly (`0 0 1 * *`) to re-enable scheduled workflows automatically so GitHub doesn't pause them after 60 days of inactivity.
- **CI (`ci.yml`)**: Runs `ruff check .` and `pytest -v` on every push and pull request.
- **State Store (`src/state.py`)**: Reads/merges/writes `users.json` in one private GitHub Gist via the REST API (with `env` fallback if unreachable).
- **Commands**: `/start`, `/profile`, `/name`, `/place`, `/interests`, `/tone`, `/mode <morning|ondemand|both>`, `/pause`, `/resume`, `/today` (also persistent **"📰 Today's update"** button with 6-hour caching), `/status`.

## Setup Guide

1. **Create a Telegram Bot with BotFather**:
   - Message `@BotFather` on Telegram → `/newbot` → copy your `TELEGRAM_BOT_TOKEN`.
   - Send `/start` to your bot and get your `TELEGRAM_CHAT_ID` (owner/fallback chat ID).

2. **Create a Private (Secret) GitHub Gist**:
   - Go to https://gist.github.com/
   - Filename: `users.json`
   - Content: `{}`
   - Click **Create secret gist** and copy the Gist ID from the URL (`GIST_ID`).

3. **Create a GitHub Personal Access Token (PAT)**:
   - Go to GitHub **Settings → Developer settings → Personal access tokens → Tokens (classic)** (or fine-grained with Gist read/write).
   - Enable the **`gist`** scope and copy the token (`GIST_TOKEN`).

4. **Make the Repo Public & Add Repository Secrets**:
   - Make your GitHub repository **Public** for unlimited free GitHub Actions minutes.
   - Under **Settings → Secrets and variables → Actions → Repository secrets**, add:
     - `TELEGRAM_BOT_TOKEN`
     - `TELEGRAM_CHAT_ID`
     - `GROQ_API_KEY` (free from https://console.groq.com/keys)
     - `GIST_ID`
     - `GIST_TOKEN`
     - Optional: `INVITE_CODE`, `MAX_USERS` (default `3`), `DEFAULT_NAME`, `DEFAULT_PLACE`, `DEFAULT_INTERESTS`, `GROQ_PRIMARY_MODEL`, `GROQ_FALLBACK_MODEL`

5. **Enable Workflows**:
   - Go to the **Actions** tab in your GitHub repo and enable workflows.
   - Trigger **Daily Morning Briefing** or **Telegram Bot Listener** manually via `workflow_dispatch` to test.

## Local Testing
```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # or: source .venv/bin/activate
pip install -r requirements.txt
pip install pytest ruff
ruff check .
pytest -v
python main.py --dry-run
```

## Contributors
- [@ajeet3301](https://github.com/ajeet3301) — Creator & Maintainer
- Claude (`noreply@anthropic.com`) — AI Contributor


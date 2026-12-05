# PixelsUpdate — Serverless Telegram Morning Briefing Bot (GitHub Actions + Gist)

A lightweight, 100% free Telegram Morning Briefing Bot in Python that needs **no server** and **no database**. It runs entirely on **GitHub Actions** and stores state for up to 3 users in a single private **GitHub Gist**.

## Architecture
- **Daily Briefing (`daily_brief.yml`)**: Runs once a day at `50 1 * * *` UTC (~7:20 AM IST; GitHub scheduled runs often start 5–30 minutes late) and sends personalised briefings to all active users whose mode is `morning` or `both`.
- **Listener (`listener.yml`)**: Runs every 5 minutes (`*/5 * * * *`), long-polls Telegram `getUpdates` for ~270 seconds with `concurrency: { group: listener, cancel-in-progress: false }` so runs never overlap.
- **State Store (`src/state.py`)**: Reads/merges/writes `users.json` in one private GitHub Gist via the REST API (with `env` fallback if unreachable).
- **Commands**: `/start`, `/profile`, `/name`, `/place`, `/interests`, `/tone`, `/mode <morning|ondemand|both>`, `/pause`, `/resume`, `/today` (also persistent **"📰 Today's update"** button with 6-hour caching), `/status`.

## Setup Guide

1. **Create a Telegram Bot with BotFather**:
   - Message `@BotFather` on Telegram → `/newbot` → copy your `TELEGRAM_BOT_TOKEN`.
   - Send `/start` to your bot and get your `TELEGRAM_CHAT_ID` (fallback user ID).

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
   - Under **Settings → Secrets and variables → Actions**, add:
     - `TELEGRAM_BOT_TOKEN`
     - `TELEGRAM_CHAT_ID`
     - `GROQ_API_KEY` (free from https://console.groq.com/keys)
     - `GIST_ID`
     - `GIST_TOKEN`
     - Optional: `INVITE_CODE`, `MAX_USERS` (default `3`), `DEFAULT_NAME`, `DEFAULT_PLACE`, `DEFAULT_INTERESTS`

5. **Enable Workflows**:
   - Go to the **Actions** tab in your GitHub repo and enable workflows.
   - Trigger **Daily Morning Briefing** or **Telegram Bot Listener** manually via `workflow_dispatch` to test.

> **Important GitHub Note:** GitHub automatically pauses scheduled (`cron`) workflows in repositories after about **60 days** without repository activity. Push a small commit (or re-enable in the Actions tab) to wake them up.

## Local Testing
```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # or: source .venv/bin/activate
pip install -r requirements.txt
python main.py --dry-run
```

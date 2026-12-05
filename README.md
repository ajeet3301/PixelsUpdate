# PixelsUpdate — Daily Telegram Morning Briefing Bot

A lightweight, 100% free daily Telegram Morning Briefing Bot in Python, hosted on Vercel (Hobby plan). It fetches tech news, AI papers, weather/AQI, and Greater Noida & Delhi NCR hackathons/opportunities, summarizes them with Groq's free models, learns from 👍/👎 feedback, and reminds you before saved deadlines.

## Features
- **Free Data Sources**: Google News India Tech RSS, Hacker News (points & comments), Hugging Face Daily Papers, local Google News RSS search (last 7 days), Unstop Hackathons, Devfolio Hackathons, and Open-Meteo Weather + US AQI for Greater Noida.
- **Seen Memory & Pre-Ranking**: Deduplicates by URL and near-identical titles, skips stories sent in the last 14 days (`seen:{chat_id}:{sha1(url)}`), and pre-ranks candidates by recency, HN points, interest match, learned feedback weights, and upcoming deadlines.
- **Free AI Summarisation**: Groq `llama-3.3-70b-versatile` with automatic fallback to `llama-3.1-8b-instant` on 429/5xx, plus raw-link fallback. The model references items by ID only; URLs are re-attached in code.
- **Interactive Feedback & Deadline Reminders**: Inline keyboard (`👍`, `👎`, `💾`) updates `profile.weights` and `saved:{chat_id}`. The daily cron reminds you 3 days and 1 day before saved deadlines.
- **Telegram Commands**:
  - `/start`, `/profile` — Greet and show saved profile
  - `/setname <name>` · `/interests <a, b, c>` · `/location <text>` · `/tone <concise|detailed>`
  - `/pause` · `/resume`
  - `/brief` — Send today's briefing now
  - `/save <n>` · `/saved` · `/unsave <n>`
  - `/status` — Show per-source health and Groq status

## Local Setup

1. Create a virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # macOS/Linux:
   source .venv/bin/activate

   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env` and fill in your keys (optional for `--dry-run`):
   ```bash
   cp .env.example .env
   ```

3. Test locally without Redis or Telegram:
   ```bash
   python main.py --dry-run
   ```

## Deploy to Vercel (Free Hobby Plan)

1. Install the Vercel CLI and deploy:
   ```bash
   npm i -g vercel
   vercel
   ```
2. Add all environment variables from `.env.example` in the Vercel Dashboard (**Project Settings → Environment Variables**).
3. Redeploy to production:
   ```bash
   vercel --prod
   ```
4. Register the Telegram webhook (one-time command). Note that the webhook must allow both `"message"` and `"callback_query"` updates (both are included by default in Telegram's `allowed_updates` if omitted, or you can pass `allowed_updates=["message","callback_query"]` explicitly):
   ```bash
   curl "https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://<your-app>.vercel.app/api/webhook&secret_token=<TELEGRAM_WEBHOOK_SECRET>"
   ```
5. Test the live cron endpoint in dry-run mode:
   ```bash
   curl -H "Authorization: Bearer <CRON_SECRET>" "https://<your-app>.vercel.app/api/cron?dry_run=1"
   ```

> **Note on Vercel Hobby Cron Timing:** `vercel.json` schedules `/api/cron` at `0 2 * * *` (02:00 UTC = 7:30 AM IST). On Vercel's free Hobby plan, cron jobs are daily-only and may fire anywhere within that hour (02:00–02:59 UTC / 7:30–8:29 AM IST).

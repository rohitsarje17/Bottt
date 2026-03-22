# Jobs Telegram Bot (Amazon + Microsoft)

This bot monitors your Amazon and Microsoft search URLs and sends:

- instant Telegram alert when a **new** opening appears
- instant Telegram alert when an **existing opening is updated**
- a **daily 8:00 PM** message with the latest jobs **from each search URL**

## What it does

- Calls Amazon and Microsoft JSON endpoints using your exact search parameters.
- Deduplicates jobs across searches by job ID.
- Detects updates on existing jobs (including older posted jobs that become freshly updated).
- Persists seen job IDs in a local state file so the same role isn't alerted repeatedly.
- Includes the search query in notifications and daily summary sections.
- Shows `Experience required` for each listed job.
- In daily summary, each job shows latest activity as either `Updated on: ...` or `Posted on: ...`.
- Appends blocked job IDs at message end with their minimum experience.
- Runs polling on an interval and daily summary on a cron schedule.

## Project structure

- `src/amazon_job_bot/` core implementation
- `run_bot.py` tiny runner
- `tests/` unit tests
- `.env.example` ready-to-use environment template

## 1) Setup

```zsh
cd /Users/rohit.sarje/Rohit/projects/Bottt
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## 2) Configure Telegram

In `.env` set:

- `TELEGRAM_BOT_TOKEN`: token from `@BotFather`
- `TELEGRAM_CHAT_ID`: your personal chat ID with the bot
- `AMAZON_SEARCH_URL_1`, `AMAZON_SEARCH_URL_2`, ...: your Amazon searches
- `MICROSOFT_SEARCH_URL_1`, `MICROSOFT_SEARCH_URL_2`, ...: your Microsoft searches

## 3) Run

```zsh
cd /Users/rohit.sarje/Rohit/projects/Bottt
source .venv/bin/activate
PYTHONPATH=src python run_bot.py
```

## Behavior details

- `CHECK_INTERVAL_MINUTES` (default `15`) controls how often it checks for new jobs.
- `DAILY_SUMMARY_HOUR` + `DAILY_SUMMARY_MINUTE` (defaults `20` + `0`) send summary at that exact time in `TIMEZONE`.
- `DAILY_SUMMARY_JOBS_PER_SEARCH` (default `5`) controls how many jobs each search-query summary message includes.
- `BLOCKED_EXPERIENCE_YEARS=2,3,4,5...` uses a blocklist model and filters jobs mentioning those year requirements.
- `MICROSOFT_RESULT_LIMIT` controls max results requested from Microsoft search endpoint.
- `TIMEZONE` defaults to `Asia/Kolkata`.
- `INITIAL_BOOTSTRAP_SILENT=true` means first run records existing jobs but does not spam alerts.
- `CLEAR_STATE_ON_START=true` wipes previous state each restart (useful for testing, but can re-alert known jobs).

## If you want a clean first alert cycle

Delete state and restart:

```zsh
cd /Users/rohit.sarje/Rohit/projects/Bottt
rm -f .data/state.json
source .venv/bin/activate
PYTHONPATH=src python run_bot.py
```

## Run tests

```zsh
cd /Users/rohit.sarje/Rohit/projects/Bottt
source .venv/bin/activate
pytest -q
```

---

Next phase can add Google and Uber collectors into the same bot.

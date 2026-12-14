# Tech Radar: phone news briefing

Collects tech news from Hacker News, Google News and arXiv every 30 minutes, groups
reports about the same event, and sends you on Telegram:

- **Breaking alerts**: CRITICAL stories, confirmed or reported (never rumours), sent once.
- **A daily briefing**: the top 12 stories of the last 24 hours, every day at 07:00 IST.

## Setup (about 10 minutes)

### 1. Create your Telegram bot
1. In Telegram, open **@BotFather**, send `/newbot`, and follow the prompts.
2. Copy the token it gives you. This is `TELEGRAM_BOT_TOKEN`.
3. Open your new bot in Telegram and send it any message (for example, "hi").
4. In a browser, open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`.
   Find `"chat":{"id": 123456789 ...}`. That number is `TELEGRAM_CHAT_ID`.

### 2. Install and configure
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # then edit .env: fill TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
set -a; source .env; set +a          # Windows PowerShell: see note below
alembic upgrade head
```
Windows PowerShell: load `.env` with `Get-Content .env | ForEach-Object { if ($_ -match '^([^#=]+)=(.+)$') { [Environment]::SetEnvironmentVariable($matches[1], $matches[2]) } }`.

### 3. Check that phone delivery works
```bash
python -m app.cli test-telegram
```
You should get "Tech Radar is connected" on your phone. If not, the command prints the reason.

### 4. Start it
```bash
python -m app.cli run
```
Leave this running. It collects every 30 minutes, sends breaking alerts as they happen, and sends
the briefing at 07:00. It sends the briefing once per day, even if restarted.

**The machine running it must stay on and connected.** A laptop that sleeps will stop the
briefing. For always-on delivery, run it on a small always-on computer or a cheap cloud VM.

## Commands

| Command | What it does |
|---|---|
| `python -m app.cli run` | The unattended loop. This is the one you leave running. |
| `python -m app.cli test-telegram` | Checks the bot and sends a test message. |
| `python -m app.cli briefing` | Sends the briefing now, for testing. |
| `python -m app.cli collect` | Collects once, with output in the terminal. |
| `python -m app.cli prune` | Deletes data older than the retention window now. |
| `uvicorn app.api.main:app` | Optional read-only API. Set `TECH_RADAR_ADMIN_TOKEN` to enable `POST /collect`. |

## What the messages look like

```
BREAKING (CRITICAL) - Cybersecurity
Critical zero-day in Kubernetes ingress
3 independent publisher(s) - confirmed
https://original-publisher.example/story
```

## Settings that matter

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | none | Required for phone delivery |
| `TECH_RADAR_BRIEFING_HOUR` / `_MINUTE` | 7 / 0 | Briefing time in `TECH_RADAR_TIMEZONE` |
| `TECH_RADAR_COLLECTION_INTERVAL` | 30 | Minutes between collections |
| `TECH_RADAR_USER_AGENT` | placeholder | Put your real contact address here |
| `TECH_RADAR_RETENTION_ARTICLE_DAYS` | 60 | How long articles are kept |

## How it stays safe

- Every publisher page is checked against robots.txt, and is only fetched from public
  addresses. Private and internal addresses are refused.
- Redirects are followed at most 5 times, and each hop is checked again.
- A failed Telegram send is retried on the next cycle, not lost. A briefing is recorded only
  after it is delivered.
- The database is trimmed on each cycle, so it does not grow forever.

## Known limitations

- **Not verified against live sources from the build environment.** The build sandbox could not
  reach any news site. Run `python -m app.cli collect` once on your machine first. If the output
  shows sources with `"status": "success"`, the system is working. If sources fail, the error
  is printed and the other sources still run.
- Google News links are often not resolved to the publisher's own address. Stories still work,
  but duplicate detection across Google and other sources is weaker for those links.
- Story summaries come from feed descriptions. Google News often gives only the headline,
  so many briefing entries will be headline-only.
- Importance scores and categories are rule-based and have not been tuned on real articles.
  Expect some misfiled stories in the first week.
- There is no pairing flow: the chat ID is set in `.env`.
- The dashboard is not included.

## Tests

`python -m pytest -q`: 164 tests. None of them use the network or Telegram.

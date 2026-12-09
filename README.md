# Webull Dip-Buying Bot

Runs on GitHub every 15 minutes while the US market is open.
Starts in **paper mode** (Webull practice money).

**What it does**
- **Buys** up to `$MAX_PER_TRADE` of a stock when it's down `DIP_PERCENT`% or more today.
- **Sells** it when it's up `TAKE_PROFIT_PERCENT`% or down `STOP_LOSS_PERCENT`% from the buy price.
- Never holds more than `MAX_OPEN_POSITIONS` at once, doesn't re-buy a stock the same day it sold it, and stops buying for the day after losing `MAX_DAILY_LOSS`.
- Every trade is written to `trades.csv`. What it holds is in `state.json`.

All settings are in **`settings.py`**.

---

## Setup (about 15 minutes)

### 1. Get Webull paper-trading API keys
1. Go to https://www.webull.com/open-api and sign in.
2. Apply for API access, then choose the **Paper Trading / Sandbox** option. It's usually approved within minutes.
3. Generate an **App Key** and **App Secret** for the sandbox. Keep them private.

### 2. Create a private GitHub repository
1. On GitHub, tap **+** then **New repository**.
2. Name it `trading-bot` and choose **Private**. This is important.
3. Tap **Create repository**.

### 3. Upload the files
1. In the new repo, tap **Add file**, then **Upload files**.
2. Upload `bot.py`, `settings.py`, `requirements.txt`, `state.json`, `README.md`, then tap **Commit changes**.
3. Tap **Add file**, then **Create new file**. For the name, type exactly:
   `.github/workflows/trade.yml`
   Paste in the contents of `trade.yml` and tap **Commit changes**.

### 4. Add your keys as Secrets
In the repo, go to **Settings**, then **Secrets and variables**, then **Actions**, then **New repository secret**. Add two secrets:
- Name `WEBULL_APP_KEY`, value: your App Key
- Name `WEBULL_APP_SECRET`, value: your App Secret

### 5. Let it save its log
Go to **Settings**, then **Actions**, then **General**. Under **Workflow permissions**, choose **Read and write permissions** and save.

### 6. Test it
Go to the **Actions** tab, tap **Trading bot**, then **Run workflow**. Open the run to see the log.
Outside market hours it will just say "Market closed". That means it's working.

---

## Day to day
- **Pause:** edit `settings.py` and set `BOT_ENABLED = False`.
- **Change stocks or limits:** edit `settings.py`.
- **See trades:** open `trades.csv`. Compare it with the paper account in the Webull app.

## Before going live with real money
- Watch it on paper for a few weeks and compare `trades.csv` with your Webull paper account.
- Live trading needs separate production keys, and Webull may require approving a 2FA token in the app. Ask for help setting that up before you switch `MODE` to `"live"`.
- Prices are checked every 15 minutes, so actual fill prices will differ a bit from what's logged.

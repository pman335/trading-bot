# ============================================================
#  BOT SETTINGS  -  this is the only file you need to edit.
#  On GitHub: open this file, click the pencil icon, change a
#  value, then click "Commit changes".
# ============================================================

# Master switch. Set to False to stop all trading immediately.
BOT_ENABLED = True

# "paper" = Webull practice account (fake money)
# "live"  = real money. Don't switch until you've watched it on paper for a few weeks.
MODE = "paper"

# Stocks / ETFs the bot watches.
SYMBOLS = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN"]

# Most money the bot spends on one buy (in dollars).
MAX_PER_TRADE = 20

# BUY when a stock is down at least this % from yesterday's close.
DIP_PERCENT = 3.0

# --- Extra buy filters (a dip is only bought if ALL of these agree) ---
# Only buy stocks trading above their 200-day average (an uptrend).
REQUIRE_UPTREND = True

# Only buy when the 14-day RSI is below this (oversold). Set to None to turn off.
RSI_MAX = 35

# Don't buy anything on days SPY (the whole market) is down this % or more.
MARKET_CRASH_PERCENT = 2.0

# SELL when the position is up this % from what the bot paid (take profit).
TAKE_PROFIT_PERCENT = 3.0

# SELL when the position is down this % from what the bot paid (stop loss).
STOP_LOSS_PERCENT = 5.0

# Most positions the bot can hold at once (so at most MAX_OPEN_POSITIONS x MAX_PER_TRADE invested).
MAX_OPEN_POSITIONS = 3

# If the bot loses this many dollars in one day, it stops buying until tomorrow.
MAX_DAILY_LOSS = 10

# Phone notifications via the free ntfy app (ntfy.sh).
# The topic name is stored as a hidden GitHub secret called NTFY_TOPIC
# (Settings > Secrets and variables > Actions), so nobody can see it.
# Leave this empty. To turn notifications off, delete that secret.
NTFY_TOPIC = ""

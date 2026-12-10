"""
Dip-buying bot for Webull (official OpenAPI).

Each run (GitHub Actions starts it every 15 minutes on weekdays):
  1. Checks the US market is open.
  2. Gets current prices for SYMBOLS.
  3. Sells any position that hit take-profit or stop-loss.
  4. Buys stocks that dropped DIP_PERCENT or more today (within the limits in settings.py).
  5. Saves what it holds to state.json and logs every trade to trades.csv.

Keys come from environment variables (GitHub Secrets), never from this file:
  WEBULL_APP_KEY, WEBULL_APP_SECRET
"""

import csv
import json
import math
import os
import sys
import time
import uuid
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

import settings
import strategy

STATE_FILE = Path(__file__).parent / "state.json"
TRADES_FILE = Path(__file__).parent / "trades.csv"
NY = ZoneInfo("America/New_York")
SANDBOX_HOST = "api.sandbox.webull.com"


def log(msg):
    print(f"[{datetime.now(NY):%Y-%m-%d %H:%M:%S} ET] {msg}", flush=True)


def notify(title, message, tags=""):
    """Push a phone notification through ntfy.sh. Never stops the bot if it fails."""
    # Topic comes from the hidden GitHub secret NTFY_TOPIC (keeps it private in a public repo).
    topic = os.environ.get("NTFY_TOPIC") or getattr(settings, "NTFY_TOPIC", "")
    if not topic:
        return
    import urllib.request
    prefix = "" if settings.MODE == "live" else "[PAPER] "
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),
        headers={"Title": prefix + title, "Tags": tags},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        log(f"Notification failed (trading continues): {e}")


# ---------------------------------------------------------------- state
def sync_latest():
    """Pull the newest saved state. Two timers can start runs, and a queued run
    may begin from an older copy of the repo; this stops it from double-buying."""
    import subprocess
    try:
        out = subprocess.run(["git", "pull", "--ff-only", "origin", "main"],
                             cwd=Path(__file__).parent, capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            log(f"Note: could not refresh saved state ({out.stderr.strip()[:200]})")
    except Exception as e:
        log(f"Note: could not refresh saved state ({e})")


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"positions": {}, "day": "", "realized_today": 0.0}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


def record_trade(side, symbol, qty, price, note=""):
    new = not TRADES_FILE.exists()
    with TRADES_FILE.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time_et", "mode", "side", "symbol", "quantity", "approx_price", "approx_value", "note"])
        w.writerow([f"{datetime.now(NY):%Y-%m-%d %H:%M}", settings.MODE, side, symbol,
                    qty, f"{price:.2f}", f"{float(qty) * price:.2f}", note])


# ---------------------------------------------------------------- market hours
def market_open_now():
    now = datetime.now(NY)
    if now.weekday() >= 5:
        return False
    # Skip the first and last 15 minutes, when prices jump around most.
    return dtime(9, 45) <= now.time() <= dtime(15, 45)


# ---------------------------------------------------------------- webull
def make_clients():
    from webull.core.client import ApiClient
    from webull.trade.trade_client import TradeClient
    from webull.data.data_client import DataClient

    key = os.environ.get("WEBULL_APP_KEY")
    secret = os.environ.get("WEBULL_APP_SECRET")
    if not key or not secret:
        sys.exit("Missing WEBULL_APP_KEY / WEBULL_APP_SECRET. Add them as GitHub Secrets.")

    api = ApiClient(key, secret, "us")
    if settings.MODE == "paper":
        api.add_endpoint("us", SANDBOX_HOST)
    elif settings.MODE != "live":
        sys.exit('MODE in settings.py must be "paper" or "live".')
    return TradeClient(api), DataClient(api)


def get_account_id(trade):
    res = trade.account_v2.get_account_list()
    if res.status_code != 200:
        sys.exit(f"Could not read account list: {res.status_code} {res.text}")
    data = res.json()
    accounts = data if isinstance(data, list) else data.get("data") or data.get("accounts") or []
    if not accounts:
        sys.exit(f"No accounts returned: {data}")
    # Use the stock account. Never futures, crypto or event-contract accounts.
    for wanted in ("INDIVIDUAL_CASH", "INDIVIDUAL_MARGIN"):
        for a in accounts:
            if str(a.get("account_class", "")).upper() == wanted:
                return a["account_id"]
    bad = ("FUTURE", "CRYPTO", "EVENT")
    for a in accounts:
        tag = f"{a.get('account_class', '')} {a.get('account_label', '')}".upper()
        if not any(b in tag for b in bad):
            return a["account_id"]
    sys.exit("No stock trading account found. Accounts: "
             + ", ".join(str(a.get("account_class") or a.get("account_label")) for a in accounts))


def get_prices(data_client, fresh_only=True, symbols=None):
    from webull.data.common.category import Category
    symbols = symbols or settings.SYMBOLS
    res = data_client.market_data.get_snapshot(",".join(symbols), Category.US_STOCK.name)
    if res.status_code != 200:
        sys.exit(f"Could not get prices: {res.status_code} {res.text}")
    rows = res.json()
    if isinstance(rows, dict):
        rows = rows.get("data") or []
    out = {}
    for r in rows:
        try:
            price, prev = float(r["price"]), float(r["pre_close"])
        except (KeyError, TypeError, ValueError):
            continue
        # Ignore stale quotes (e.g. market holiday): last trade must be within 20 minutes.
        last = r.get("last_trade_time")
        if fresh_only and last and time.time() * 1000 - float(last) > 20 * 60 * 1000:
            continue
        out[r["symbol"]] = {"price": price, "pre_close": prev}
    return out


def place_market_order(trade, account_id, symbol, side, qty):
    order = {
        "client_order_id": uuid.uuid4().hex,
        "combo_type": "NORMAL",
        "symbol": symbol,
        "instrument_type": "EQUITY",
        "market": "US",
        "order_type": "MARKET",
        "quantity": str(qty),
        "side": side,
        "time_in_force": "DAY",
        "support_trading_session": "CORE",
        "entrust_type": "QTY",
    }
    try:
        res = trade.order_v2.place_order(account_id, [order])
    except Exception as e:  # Webull's SDK raises on rejected orders
        log(f"{side} {qty} {symbol}: order REJECTED {e}")
        notify(f"Order rejected: {side} {symbol}", str(e)[:300], "warning")
        return False
    if res.status_code == 200:
        log(f"{side} {qty} {symbol}: order accepted {res.json()}")
        return True
    log(f"{side} {qty} {symbol}: order REJECTED {res.status_code} {res.text}")
    return False


def shares_for(price):
    """How many shares $MAX_PER_TRADE buys. Webull fractional orders must be <= 1 share and >= $5."""
    budget = float(settings.MAX_PER_TRADE)
    if price > budget:
        qty = math.floor(budget / price * 100000) / 100000  # fraction of a share
        return qty if qty * price >= 5 else 0
    return math.floor(budget / price)  # whole shares


# ---------------------------------------------------------------- main
def check_connection():
    """Connects and reads data only. Never places orders."""
    trade, data_client = make_clients()
    res = trade.account_v2.get_account_list()
    data = res.json() if res.status_code == 200 else []
    accts = data if isinstance(data, list) else data.get("data") or data.get("accounts") or []
    log("Accounts found: " + ", ".join(f"{a.get('account_class')} (...{str(a.get('account_id'))[-4:]})" for a in accts))
    account_id = str(get_account_id(trade))
    log(f"OK: connected to Webull ({settings.MODE}), trading with account ending ...{account_id[-4:]}")
    res = trade.account_v2.get_account_balance(account_id)
    log(f"Balance call: HTTP {res.status_code}")
    prices = get_prices(data_client, fresh_only=False)
    if prices:
        log("OK: prices " + ", ".join(f"{s} ${v['price']:.2f}" for s, v in prices.items()))
    else:
        log("WARNING: connected, but no prices came back.")
    notify("Trading bot connected", "Test notification: your bot can reach Webull and send alerts.", "white_check_mark")


def run_backtest():
    """Tests the rules on past daily prices. Never places orders."""
    _, data_client = make_clients()
    syms = list(dict.fromkeys(settings.SYMBOLS + [strategy.MARKET_SYMBOL]))
    bars = strategy.get_daily_bars(data_client, syms, count=1200)
    for s in syms:
        rows = bars.get(s, [])
        log(f"{s}: {len(rows)} days of history" + (f" ({rows[0][0]} to {rows[-1][0]})" if rows else ""))
    market = bars.get(strategy.MARKET_SYMBOL, [])
    history = {s: bars[s] for s in settings.SYMBOLS if s in bars}
    if not history or not market:
        log("Backtest stopped: no price history came back.")
        notify("Backtest failed", "No price history came back from Webull.", "warning")
        return
    lines = []
    for label, filt in (("OLD rules (dip only)", False), ("NEW rules (with filters)", True)):
        trades, open_pos = strategy.backtest(history, market, use_filters=filt)
        line = strategy.summarize(trades, open_pos, label)
        log(line)
        lines.append(line)
        for t in trades[-10:]:
            log(f"   {t['buy_date']} -> {t['sell_date']} {t['symbol']} {t['pct']:+.2f}% (${t['pnl']:+.2f})")
    notify("Backtest results", "\n".join(lines) + "\nPast results don't predict future ones.", "bar_chart")


def main():
    if os.environ.get("CHECK_ONLY") == "1":
        check_connection()
        return
    if os.environ.get("BACKTEST") == "1":
        run_backtest()
        return
    if not settings.BOT_ENABLED:
        log("BOT_ENABLED is False in settings.py. Doing nothing.")
        return
    if os.environ.get("LOOP") == "1":
        run_all_day()
        return
    if not market_open_now():
        log("Market closed (or first/last 15 min). Nothing to do.")
        return
    trade_cycle()


def save_and_push(message):
    """Commit state.json / trades.csv right away (used by all-day mode)."""
    import subprocess
    here = Path(__file__).parent
    def git(*args):
        return subprocess.run(["git", *args], cwd=here, capture_output=True, text=True, timeout=60)
    git("config", "user.name", "trading-bot")
    git("config", "user.email", "trading-bot@users.noreply.github.com")
    git("add", "state.json")
    if TRADES_FILE.exists():
        git("add", "trades.csv")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return
    git("commit", "-m", message)
    if git("push").returncode != 0:
        git("pull", "--rebase", "origin", "main")
        if git("push").returncode != 0:
            log("Note: could not save state to GitHub this round; will retry next round.")


def run_all_day():
    """Stay on and check every 15 minutes until the market closes.
    GitHub's timer often starts late, so one run covers the rest of the day.
    A run stops itself before GitHub's 6-hour limit; a queued backup run takes over."""
    started = time.time()
    max_seconds = 5 * 3600 + 40 * 60
    log("All-day mode: checking every 15 minutes until 3:45 PM ET.")
    while True:
        now = datetime.now(NY)
        if now.weekday() >= 5 or now.time() > dtime(15, 46):
            log("Market day is over. Stopping.")
            break
        if time.time() - started > max_seconds:
            log("Near GitHub's time limit. Handing over to the next run.")
            break
        if market_open_now():
            try:
                trade_cycle()
            except SystemExit as e:
                log(f"Round skipped: {e}")
            except Exception as e:
                log(f"Round failed (will try again next round): {e!r}")
            save_and_push(f"Bot update {datetime.now(NY):%Y-%m-%d %H:%M} ET")
        now = datetime.now(NY)
        wait = (15 - now.minute % 15) * 60 - now.second
        time.sleep(max(60, wait))


def trade_cycle():
    """One round: sell what hit its target, then buy dips that pass the filters."""
    sync_latest()
    state = load_state()
    today = datetime.now(NY).strftime("%Y-%m-%d")
    if state.get("day") != today:
        state["day"], state["realized_today"], state["sold_today"], state["limit_alerted"] = today, 0.0, [], False
    state.setdefault("sold_today", [])

    trade, data_client = make_clients()
    account_id = get_account_id(trade)
    watch = list(dict.fromkeys(settings.SYMBOLS + [strategy.MARKET_SYMBOL]))
    all_prices = get_prices(data_client, symbols=watch)
    mq = all_prices.get(strategy.MARKET_SYMBOL)
    market_change = (mq["price"] - mq["pre_close"]) / mq["pre_close"] * 100 if mq else None
    prices = {s: v for s, v in all_prices.items() if s in settings.SYMBOLS}
    if not prices:
        log("No fresh prices (holiday or data issue). Nothing to do.")
        save_state(state)
        return

    positions = state["positions"]

    # 1) SELL: take profit or stop loss
    for symbol, pos in list(positions.items()):
        q = prices.get(symbol)
        if not q:
            continue
        change = (q["price"] - pos["entry_price"]) / pos["entry_price"] * 100
        reason = None
        if change >= settings.TAKE_PROFIT_PERCENT:
            reason = f"take profit {change:+.2f}%"
        elif change <= -settings.STOP_LOSS_PERCENT:
            reason = f"stop loss {change:+.2f}%"
        if reason and place_market_order(trade, account_id, symbol, "SELL", pos["qty"]):
            pnl = (q["price"] - pos["entry_price"]) * float(pos["qty"])
            state["realized_today"] += pnl
            record_trade("SELL", symbol, pos["qty"], q["price"], f"{reason}, P&L ~${pnl:.2f}")
            won = pnl >= 0
            notify(
                f"Closed {symbol}: {'PROFIT' if won else 'LOSS'} {'+' if won else '-'}${abs(pnl):.2f}",
                f"Sold {pos['qty']} {symbol} at ~${q['price']:.2f} (bought at ${pos['entry_price']:.2f}).\n"
                f"Result: {change:+.2f}% ({'take profit' if won else 'stop loss'}).\n"
                f"Today's total: ${state['realized_today']:+.2f}",
                "white_check_mark,moneybag" if won else "x,chart_with_downwards_trend",
            )
            del positions[symbol]
            state["sold_today"].append(symbol)

    # 2) BUY: dips
    if state["realized_today"] <= -abs(settings.MAX_DAILY_LOSS):
        log(f"Daily loss limit hit (${state['realized_today']:.2f}). No new buys today.")
        if not state.get("limit_alerted"):
            notify("Daily loss limit hit", f"Down ${abs(state['realized_today']):.2f} today. No new buys until tomorrow.", "warning")
            state["limit_alerted"] = True
    else:
        history = None  # daily closes, fetched only if something dips
        for symbol in settings.SYMBOLS:
            if symbol in positions or symbol in state["sold_today"] or len(positions) >= settings.MAX_OPEN_POSITIONS:
                continue
            q = prices.get(symbol)
            if not q:
                continue
            day_change = (q["price"] - q["pre_close"]) / q["pre_close"] * 100
            if day_change > -settings.DIP_PERCENT:
                continue
            if history is None:
                history = strategy.get_daily_closes(data_client, settings.SYMBOLS)
            closes = history.get(symbol, []) + [q["price"]]
            ok, why = strategy.check_buy(day_change, closes, market_change)
            if not ok:
                log(f"{symbol} dipped {day_change:.2f}% but skipped: {'; '.join(why)}")
                continue
            qty = shares_for(q["price"])
            if not qty:
                log(f"{symbol} is down {day_change:.2f}% but ${settings.MAX_PER_TRADE} can't buy a valid amount.")
                continue
            if place_market_order(trade, account_id, symbol, "BUY", qty):
                positions[symbol] = {"qty": qty, "entry_price": q["price"], "bought": today}
                record_trade("BUY", symbol, qty, q["price"], f"dip {day_change:.2f}%; " + "; ".join(why))
                notify(
                    f"Opened {symbol}: bought ~${float(qty) * q['price']:.2f}",
                    f"Bought {qty} {symbol} at ~${q['price']:.2f} ({day_change:.2f}% today).\n"
                    f"Why: {', '.join(why) or 'dip'}.\n"
                    f"Sells at ${q['price'] * (1 + settings.TAKE_PROFIT_PERCENT / 100):.2f} (profit) "
                    f"or ${q['price'] * (1 - settings.STOP_LOSS_PERCENT / 100):.2f} (stop loss).",
                    "shopping_cart",
                )

    save_state(state)
    summary = ", ".join(f"{s} {(v['price'] - v['pre_close']) / v['pre_close'] * 100:+.2f}%" for s, v in prices.items())
    log(f"Checked: {summary}")
    log(f"Holding: {list(positions) or 'nothing'} | realized today ~${state['realized_today']:.2f}")


if __name__ == "__main__":
    main()

"""
Buy filters (indicators) and a backtest for the dip-buying bot.

A dip is only bought when ALL switched-on filters agree:
  - Dip:        stock is down DIP_PERCENT or more today (always on)
  - Uptrend:    price is above its 200-day average   (REQUIRE_UPTREND)
  - Oversold:   14-day RSI is below RSI_MAX          (RSI_MAX, None = off)
  - Market OK:  SPY is not down MARKET_CRASH_PERCENT or more today
"""

from datetime import datetime, timezone

import settings

MARKET_SYMBOL = "SPY"


# ---------------------------------------------------------------- indicators
def sma(values, n):
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def rsi(closes, n=14):
    """Wilder's RSI on a list of closes (oldest first)."""
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for a, b in zip(closes[:-1], closes[1:]):
        d = b - a
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_g = sum(gains[:n]) / n
    avg_l = sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        avg_g = (avg_g * (n - 1) + g) / n
        avg_l = (avg_l * (n - 1) + l) / n
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def check_buy(day_change, closes_incl_today, market_change):
    """Return (ok, reasons). closes_incl_today: daily closes oldest first, last = current price."""
    reasons = []
    if day_change > -settings.DIP_PERCENT:
        return False, [f"not a big enough dip ({day_change:+.2f}%)"]
    crash = getattr(settings, "MARKET_CRASH_PERCENT", None)
    if crash is not None and market_change is not None and market_change <= -abs(crash):
        return False, [f"whole market is selling off (SPY {market_change:+.2f}%)"]
    if getattr(settings, "REQUIRE_UPTREND", False):
        avg200 = sma(closes_incl_today[:-1], 200)
        if avg200 is None:
            return False, ["not enough price history for 200-day average"]
        if closes_incl_today[-1] < avg200:
            return False, [f"downtrend (price below 200-day avg ${avg200:.2f})"]
        reasons.append(f"uptrend (200-day avg ${avg200:.2f})")
    rsi_max = getattr(settings, "RSI_MAX", None)
    if rsi_max is not None:
        r = rsi(closes_incl_today)
        if r is None:
            return False, ["not enough price history for RSI"]
        if r >= rsi_max:
            return False, [f"not oversold (RSI {r:.0f})"]
        reasons.append(f"oversold (RSI {r:.0f})")
    return True, reasons


# ---------------------------------------------------------------- data
def _parse_bars(payload):
    """Return {symbol: [(date 'YYYY-MM-DD', close), ...] oldest first}."""
    if isinstance(payload, dict):
        payload = payload.get("result") or payload.get("data") or []
    out = {}
    for item in payload or []:
        bars = item.get("result") or item.get("bars") or []
        rows = []
        for b in bars:
            try:
                rows.append((str(b["time"])[:10], float(b["close"])))
            except (KeyError, TypeError, ValueError):
                continue
        rows.sort()
        if rows:
            out[item.get("symbol")] = rows
    return out


def get_daily_bars(data_client, symbols, count=260):
    """{symbol: [(date, close), ...]} for completed days only (today's partial bar removed)."""
    from webull.data.common.category import Category
    from webull.data.common.timespan import Timespan

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    result = {}
    missing = list(symbols)
    for cat in (Category.US_STOCK.name, "US_ETF"):
        if not missing:
            break
        res = data_client.market_data.get_batch_history_bar(missing, cat, Timespan.D.name, str(count))
        if res.status_code != 200:
            continue
        for sym, rows in _parse_bars(res.json()).items():
            result[sym] = [(d, c) for d, c in rows if d < today]
        missing = [s for s in missing if s not in result]
    return result


def get_daily_closes(data_client, symbols, count=260):
    return {s: [c for _, c in rows] for s, rows in get_daily_bars(data_client, symbols, count).items()}


# ---------------------------------------------------------------- backtest
def backtest(history, market_history, use_filters=True):
    """
    Simulate on daily closes. history: {sym: [(date, close), ...]} oldest first.
    Buys at the close of a qualifying day; sells at the first later close that hits
    take-profit or stop-loss. Same $ per trade and position limits as the live bot.
    """
    mkt_change_by_date = {}
    for (d0, c0), (d1, c1) in zip(market_history[:-1], market_history[1:]):
        mkt_change_by_date[d1] = (c1 - c0) / c0 * 100
    events = []  # (date, sym, idx)
    for sym, rows in history.items():
        for i in range(1, len(rows)):
            events.append((rows[i][0], sym, i))
    events.sort()

    open_pos, trades = {}, []
    tp, sl = settings.TAKE_PROFIT_PERCENT, settings.STOP_LOSS_PERCENT
    for date, sym, i in events:
        rows = history[sym]
        close = rows[i][1]
        if sym in open_pos:
            entry, d0 = open_pos[sym]
            ch = (close - entry) / entry * 100
            if ch >= tp or ch <= -sl:
                trades.append({"symbol": sym, "buy_date": d0, "sell_date": date,
                               "pct": ch, "pnl": settings.MAX_PER_TRADE * ch / 100})
                del open_pos[sym]
            continue
        if len(open_pos) >= settings.MAX_OPEN_POSITIONS:
            continue
        day_change = (close - rows[i - 1][1]) / rows[i - 1][1] * 100
        if use_filters:
            ok, _ = check_buy(day_change, [c for _, c in rows[max(0, i - 260): i + 1]],
                              mkt_change_by_date.get(date))
        else:
            ok = day_change <= -settings.DIP_PERCENT
        if ok:
            open_pos[sym] = (close, date)
    return trades, open_pos


def summarize(trades, open_pos, label):
    n = len(trades)
    if not n:
        return f"{label}: 0 closed trades ({len(open_pos)} still open)."
    wins = [t for t in trades if t["pnl"] > 0]
    total = sum(t["pnl"] for t in trades)
    avg_days = sum(
        (datetime.fromisoformat(t["sell_date"]) - datetime.fromisoformat(t["buy_date"])).days for t in trades
    ) / n
    return (f"{label}: {n} trades, {len(wins)} wins ({len(wins) / n * 100:.0f}%), "
            f"total P&L ${total:+.2f} at ${settings.MAX_PER_TRADE}/trade, "
            f"avg hold {avg_days:.0f} days, {len(open_pos)} still open")

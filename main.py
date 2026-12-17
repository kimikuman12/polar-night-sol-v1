# SPDX-License-Identifier: MIT
"""POLAR NIGHT SOL v1 - regime-timed long-only bot for agent-fun/bars-replay/v1.

Rank key: net PnL (micro-USDC) on a future 72h hourly window, 7 symbols,
long only, 25% max weight/symbol, 10bps fee + 5bps slippage, guardrails
>=8 trades and <=25% max drawdown; prizes only above buy-and-hold.

Idea: cash beats buy-and-hold in a falling tape, exposure beats it in a
rising one, so exposure is earned, not assumed. Wait for a 12-bar read,
then hold only the strongest names whose 6h and 12h trends are both up
and whose hourly volatility is contained; size by trend breadth. Exit on
trend break or a trailing stop, cool down, re-enter only on a fresh
signal. Few trades by construction (4-bar decision cadence). If the
regime never turns up, tiny 2%-of-equity probe round-trips in the
least-bad names clear the 8-trade guardrail at a cost of a few bps.
Deterministic, stdlib only, no clock/env/random.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

LOOKBACK = 18            # bars before first decision (12-bar reads bought the dev crash; 18 did not)
DECIDE_EVERY = 4         # decision cadence (bars): anti-overtrading
MAX_HOLD = 4             # strongest names only
ENTRY_SCORE = 0.015      # blended 6h/12h trend needed to buy (+1.5%; 0.8% bought bear bounces in dev)
EXIT_SCORE = 0.0         # blended trend below zero: sell (dev exits were too slow at -0.3%)
MAX_VOL = 0.012          # hourly return stdev cap (1.2%/h)
TRAIL_STOP = 0.025       # sell 2.5% below the peak close since entry
HARD_STOP = 0.05         # sell 5% below entry close, whatever the trend says
COOLDOWN = 6             # bars before re-buying a name just sold
TARGET_WEIGHT = 0.22     # per-name target when fully risk-on (cap is 25%)
PROBE_WEIGHT = 0.02      # guardrail probe size, fraction of equity
PROBE_HOLD = 3           # bars a probe is held before its scheduled sell
MAX_SLIPPAGE_BPS = 300   # fills land next open; refuse a >3% gap vs close

history = {}      # symbol -> [close, ...] by batch
peak = {}         # symbol -> peak close since the position was opened
entry_close = {}  # symbol -> close on the bar the buy was decided
cooldown_until = {}
probe_sell_at = {}  # symbol -> seq at which a probe position is sold
fills_seen = 0
orders_sent = 0


def trend(closes):
    """(blended score, 6h return, hourly vol) or None without enough bars."""
    if len(closes) <= LOOKBACK or closes[-1] <= 0:
        return None
    r6 = closes[-1] / closes[-7] - 1.0
    r12 = closes[-1] / closes[-13] - 1.0
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - LOOKBACK, len(closes))]
    mean = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
    return 0.4 * r6 + 0.6 * r12, r6, vol


def on_batch(state, batch):
    global fills_seen, orders_sent
    seq = batch["seq"]
    for fill in batch.get("fills", []):
        if fill.get("status") != "rejected":
            fills_seen += 1
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    for sym in symbols:
        close = state.close(sym)
        hist = history.setdefault(sym, [])
        hist.append(float(close) if close else (hist[-1] if hist else 0.0))
        if sym in state.positions and hist[-1] > 0:
            peak[sym] = max(peak.get(sym, hist[-1]), hist[-1])
    if state.warming_up or seq < LOOKBACK:
        return []

    stats = {sym: trend(history[sym]) for sym in symbols}
    stats = {s: v for s, v in stats.items() if v is not None}
    if not stats:
        return []
    orders = []

    # Exits first, every bar (stops should not wait for the cadence):
    # scheduled probe sells, trailing/hard stops, trend breaks.
    for sym in sorted(state.positions):
        if state.positions[sym].qty <= 0:
            continue
        close = history[sym][-1]
        score = stats.get(sym, (0.0, 0.0, 0.0))[0]
        probe_due = sym in probe_sell_at and seq >= probe_sell_at[sym]
        stopped = (sym in peak and close <= peak[sym] * (1 - TRAIL_STOP)) or (
            sym in entry_close and close <= entry_close[sym] * (1 - HARD_STOP))
        if probe_due or stopped or score < EXIT_SCORE:
            orders.append({"side": "sell", "symbol": sym,
                           "qty": state.positions[sym].qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cooldown_until[sym] = seq + COOLDOWN
            probe_sell_at.pop(sym, None)
            peak.pop(sym, None)
            entry_close.pop(sym, None)
    if orders:
        orders_sent += len(orders)
        return orders  # sell proceeds never fund a same-reply buy

    if seq % DECIDE_EVERY != 0:
        return []

    ranked = sorted(stats.items(), key=lambda kv: (-kv[1][0], kv[0]))
    breadth = sum(1 for v in stats.values() if v[0] > 0) / len(stats)
    scores = sorted(v[0] for v in stats.values())
    median = scores[len(scores) // 2]
    # Regime gate: a lone green name in a red tape is a bounce, not a
    # regime. Full-size buys need a broad tape (most names up, median
    # trend clearly positive); otherwise stay in cash / probe only.
    regime_up = breadth >= 0.57 and median >= 0.005
    candidates = [sym for sym, (score, r6, vol) in ranked
                  if regime_up and score >= ENTRY_SCORE and r6 > 0 and vol <= MAX_VOL
                  and sym not in state.positions
                  and seq >= cooldown_until.get(sym, 0)][:MAX_HOLD - len(state.positions)]

    # Guardrail insurance: whatever the regime, if filled+sent orders
    # project under the 8-trade minimum, run tiny probe round-trips in
    # the least-bad unheld names (checked from bar 28, done by ~bar 44).
    probing = False
    if not candidates and fills_seen + orders_sent < 10 and 28 <= seq <= 44:
        candidates = [sym for sym, _ in ranked
                      if sym not in state.positions
                      and seq >= cooldown_until.get(sym, 0)][:2]
        probing = bool(candidates)
    if not candidates:
        return []

    # Exposure scales with breadth: a lone green name in a red tape gets
    # half size; a broad uptrend gets the full 22% per name.
    weight = PROBE_WEIGHT if probing else TARGET_WEIGHT * (0.5 + 0.5 * breadth)
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    for sym in candidates:
        notional = int(state.equity * weight)
        notional = min(notional, state.weight_room(sym), state.cash // max(1, len(candidates)))
        if notional < min_notional:
            continue
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": notional,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        entry_close[sym] = history[sym][-1]
        peak[sym] = history[sym][-1]
        if probing:
            probe_sell_at[sym] = seq + PROBE_HOLD
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)

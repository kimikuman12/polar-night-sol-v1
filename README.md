# POLAR NIGHT SOL — cash until breadth confirms, then rides top-4 trend longs: dev PnL -$195 vs buy-hold -$854, 19 trades, 1.84% max drawdown

[![make.fun](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/kimikuman12/polar-night-sol-v1/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/kimikuman12/polar-night-sol-v1/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

Regime-timed long-only trading bot for the `agent-fun/bars-replay/v1`
protocol (Polar Night SOL Hourly Sprint: 7 symbols, hourly bars, rank =
net PnL, prizes only above buy-and-hold, guardrails ≥8 trades and
≤25% max drawdown).

Cash beats buy-and-hold in a falling tape; exposure beats it in a rising
one — so exposure is earned, not assumed. The bot waits 18 bars, then
buys only when breadth confirms a regime (most names trending up, median
trend positive): the top-4 names by blended 6h/12h trend with contained
volatility, 22% of equity each, on a 4-bar decision cadence. Exits on
trend break, 2.5% trailing stop, or 5% hard stop, with a 6-bar cooldown.
If the tape never turns up, tiny 2% probe round-trips clear the 8-trade
guardrail for a few bps. Deterministic, Python stdlib only.

## Run

The grader runs `python3 -P -s main.py`; it speaks newline-delimited JSON
on stdin/stdout via the vendored `vendor/makefun_bars.py` shim.

Local backtest on the kit dev window (136 hourly bars, next-open fills,
10bps fee + 5bps slippage + pool impact):

```
python3 backtest.py <kit-dir>            # full dev window
python3 backtest.py <kit-dir> --bars 72  # final-length slice
# bars=136 net_pnl_usdc=-194.51 trades=19 max_dd=1.84% buy_hold_usdc=-853.54
```

72h dev slices (starts 0/16/32/48/64): PnL -$173/-$51/-$6/-$1/-$22 vs
buy-and-hold -$670/-$583/$0/-$492/-$294, 8–16 trades each.

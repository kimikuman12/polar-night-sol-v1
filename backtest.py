# SPDX-License-Identifier: MIT
"""Local bars-replay/v1 backtest on the kit dev window (approximation).

Usage: python3 backtest.py <kit-dir> [--bars N] [--start S]
Speaks the real protocol to main.py over stdin/stdout; fills land at the
next bar open with 10bps fee + 5bps slippage + constant-product impact
from o_depth; positions flatten at the last close. Prints net PnL,
trades, max drawdown, and the buy-and-hold baseline on the same window.
"""
import gzip
import json
import os
import subprocess
import sys

KIT = sys.argv[1]
N = int(sys.argv[sys.argv.index("--bars") + 1]) if "--bars" in sys.argv else None
START = int(sys.argv[sys.argv.index("--start") + 1]) if "--start" in sys.argv else 0
CAPITAL = 10_000_000_000  # micro-USDC
FEE_BPS, SLIP_BPS = 10, 5

pools = {p["asset"]: p for p in json.load(open(os.path.join(KIT, "dataset/pools.json")))["pools"]}
symbols = sorted(pools)
bars = {}
for sym in symbols:
    rows = [json.loads(l) for l in gzip.open(os.path.join(KIT, f"dataset/bars/{sym}.ndjson.gz"), "rt")]
    bars[sym] = rows[START:START + N] if N else rows[START:]
T = min(len(v) for v in bars.values())


def price(sym, raw):
    return int(raw) / 10 ** pools[sym]["price_scale"]


hello = {
    "type": "hello", "protocol": "agent-fun/bars-replay/v1", "seed": "7",
    "symbols": [{"symbol": s, "mint": pools[s]["mint"],
                 "price_scale": pools[s]["price_scale"], "qty_scale": pools[s]["decimals"]}
                for s in symbols],
    "capital": {"quote": "USDC", "quote_scale": 6, "quote_units": str(CAPITAL)},
    "bar_interval": "1h", "first_close_ms": bars[symbols[0]][0]["t"],
    "caps": {"max_open_positions": 10, "max_orders_per_bar": 16,
             "max_weight_bps": 2500, "shorts": False, "leverage": False},
    "fees": {"fee_bps": FEE_BPS, "slippage_bps": SLIP_BPS, "min_notional_quote_units": "1000000"},
    "latency_bars": 1,
}

proc = subprocess.Popen([sys.executable, "-P", "-s",
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                        env={**os.environ, "PYTHONHASHSEED": "0"})


def send(obj):
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()


cash = float(CAPITAL)
pos = {}          # sym -> qty in whole tokens (float)
pending = []      # orders decided last bar, fill at this bar open
fills, trades, equity_curve = [], 0, []
send(hello)
for seq in range(T):
    bar = {s: bars[s][seq] for s in symbols}
    batch_fills = []
    for order in pending:  # fill at this bar's open
        sym = order["symbol"]
        o = price(sym, bar[sym]["o"])
        depth_usdc = sum(1.0 / (int(d) / 1e6) for d in bar[sym]["o_depth"])  # sum of 1/D hops
        if order["side"] == "buy":
            notional = float(order["notional_quote_units"])
            if notional > cash:
                batch_fills.append({**order, "status": "rejected", "reason": "insufficient_cash"})
                continue
            impact = (notional / 1e6) * depth_usdc
            px = o * (1 + SLIP_BPS / 1e4) * (1 + impact)
            qty = (notional * (1 - FEE_BPS / 1e4) / 1e6) / px
            cash -= notional
            pos[sym] = pos.get(sym, 0.0) + qty
        else:
            qty = int(order["qty"]) / 10 ** pools[sym]["decimals"]
            qty = min(qty, pos.get(sym, 0.0))
            impact = (qty * o) * depth_usdc
            px = o * (1 - SLIP_BPS / 1e4) / (1 + impact)
            cash += qty * px * 1e6 * (1 - FEE_BPS / 1e4)
            pos[sym] = pos.get(sym, 0.0) - qty
            if pos[sym] < 2 / 10 ** pools[sym]["decimals"]:  # sub-unit dust
                del pos[sym]
        trades += 1
        batch_fills.append({**order, "status": "filled"})
    pending = []
    equity = cash + sum(q * price(s, bar[s]["c"]) * 1e6 for s, q in pos.items())
    equity_curve.append(equity)
    account = {"cash_quote_units": str(int(cash)),
               "positions": [{"symbol": s, "qty": str(int(q * 10 ** pools[s]["decimals"])),
                              "cost_quote_units": "0"} for s, q in sorted(pos.items())],
               "equity_quote_units": str(int(equity))}
    send({"type": "batch", "seq": seq, "t": bar[symbols[0]]["t"],
          "bars": [{"symbol": s, **{k: bar[s][k] for k in ("t", "o", "h", "l", "c", "v", "o_depth", "c_depth")}}
                   for s in symbols],
          "fills": batch_fills, "account": account})
    reply = json.loads(proc.stdout.readline())
    assert reply["seq"] == seq, reply
    if seq < T - 1:
        pending = reply.get("orders", [])
send({"type": "done", "seq": T, "reason": "end_of_data",
      "account": {"cash_quote_units": str(int(cash)), "positions": [],
                  "equity_quote_units": str(int(equity_curve[-1]))}})
proc.stdin.close()
proc.wait(timeout=10)

# Flatten at last close (impact + slippage + fee, as the harness does).
final = cash
for s, q in pos.items():
    c = price(s, bars[s][T - 1]["c"])
    depth_usdc = sum(1.0 / (int(d) / 1e6) for d in bars[s][T - 1]["c_depth"])
    px = c * (1 - SLIP_BPS / 1e4) / (1 + q * c * depth_usdc)
    final += q * px * 1e6 * (1 - FEE_BPS / 1e4)
peak, max_dd = CAPITAL, 0.0
for e in equity_curve:
    peak = max(peak, e)
    max_dd = max(max_dd, 1 - e / peak)
# Buy-and-hold: equal slice of every symbol at bar-1 open, flattened at end.
bh = 0.0
for s in symbols:
    o = price(s, bars[s][1]["o"]) * (1 + SLIP_BPS / 1e4)
    qty = (CAPITAL / len(symbols) * (1 - FEE_BPS / 1e4) / 1e6) / o
    bh += qty * price(s, bars[s][T - 1]["c"]) * 1e6 * (1 - FEE_BPS / 1e4)
print(f"bars={T} start={START} net_pnl_usdc={(final - CAPITAL) / 1e6:.2f} "
      f"trades={trades} max_dd={max_dd * 100:.2f}% buy_hold_usdc={(bh - CAPITAL) / 1e6:.2f} "
      f"open_at_end={sorted(pos)}")

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/buatgame343/pumpfun-paper-sprint-2/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/buatgame343/pumpfun-paper-sprint-2/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

# Cash First Sprint VQ2K9 — Pump.fun 6H Paper Sprint

Entry for [Pump.fun 6H Paper Sprint: Free Entry, Top 10 Paid](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e) — a deterministic paper-trading bot on make.fun's `pumpfun-replay` template (`pumpfun-forward-6h`, ranked by `net_pnl`).

## Strategy: Cash First — the late strong-dip buyer

The opposite of the usual early-momentum snipe (which lost −3.33 SOL on the
previous sprint's real dev window). This bot stays mostly in cash and only
trades a rare, high-conviction setup:

- **Old, not new:** a coin must be at least 600 slots (~4 min) old — the
  launch spike and early dump must already be over.
- **Strong:** the curve holds at least 8 SOL of real SOL — real crowd money.
- **Dipped:** mark price 18–45% below the coin's own peak — a pullback on a
  proven coin, not a collapse.
- **Buyers returning:** of the last 6 trades at least 4 are buys, and the
  most recent trade is a buy.
- **Clean:** the creator must never have sold.
- **Small:** 0.05 SOL, one tranche, one trade per coin ever. No adds, no
  chasing.

Exits (whole position): take profit +20%, stop loss −6% (losers are cut
fast), trailing stop (+12% arm, 6% giveback), stale exit after 900 slots,
strength exit if the curve's real SOL falls below 4 SOL, immediate exit if
the creator sells while held.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout and writes a run
summary to `$MAKEFUN_OUTPUT_DIR/entry.txt` (`/output` by default). Fully
deterministic: no clock, no randomness, no environment reads — the same
input produces byte-identical output on repeat runs.

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bot.py` — the kit's replay-protocol shim (vendored)
- `LICENSE` — MIT

## License

MIT — see `LICENSE`.

"""Pump.fun 6H paper bot: "Cash First" -- late strong-dip buyer.

A deliberately conservative, cash-first strategy, designed as the opposite of
the earlier losing entry (an early-momentum sniper that bought +12% spikes in
a coin's first 900 slots at 0.20 SOL and lost -3.33 SOL on the real dev
window). Everything here is built to lose little while waiting for a rare
high-conviction setup:

  * Entry -- a coin must first SURVIVE, then dip, then show buyers returning:
    - age: at least MIN_AGE_SLOTS (~4 min) since creation. No buying the
      launch spike; the early dump phase must already be over.
    - strength: the curve holds at least MIN_REAL_SOL of real SOL -- real
      crowd money, not a fresh curve with a handful of buyers.
    - dip: mark price is DIP_MIN..DIP_MAX below the coin's own peak mark
      price since creation (a pullback on a proven coin, not a collapse).
    - flow: of the last FLOW_TRADES trades at least MIN_BUYS are buys and
      the most recent trade is a buy -- buyers are stepping back in.
    - hygiene: the creator must not have sold (a dev sell is a rug signal).
    - one trade per coin ever, one tranche only, fixed small stake
      STAKE_LAMPORTS (0.05 SOL). No adds, no chasing.
  * Exit (whole position, checked before any new entry each batch):
    - take profit at TAKE_PROFIT above cost (wide: a rare rebound is
      allowed to run, since each trade is small and losers are cut fast),
    - stop loss at STOP_LOSS below cost (tight: losers are cut fast),
    - trailing stop once up TRAIL_ARM: exit on a TRAIL_GIVEBACK pullback
      from the best value seen,
    - stale exit after MAX_HOLD_SLOTS,
    - strength exit: the curve's real SOL falls below EXIT_REAL_SOL --
      the crowd has left,
    - exit at once if the creator sells while the position is held.
  * Mark price comes only from the curve's current virtual reserves
    (virtual_quote_reserves / virtual_token_reserves); position value is
    tokens * mark price, cost is the account's reported cost_lamports.
  * At most MAX_OPEN positions (the harness cap) and at most
    max_orders_per_batch orders per reply; sells go out at 10_000 bps
    slippage, buys at BUY_SLIPPAGE_BPS.

The harness speaks agent-fun/replay/v2 on stdin/stdout (see
vendor/makefun_bot.py, the kit's Python shim). A short run summary is also
written to $MAKEFUN_OUTPUT_DIR/entry.txt ($MAKEFUN_OUTPUT_DIR defaults to
/output) when the run ends; a failure to write it never fails the run.

Determinism: no clock, no randomness, no environment reads, no set
iteration in any decision (sets are used only for run statistics). Every
decision is a pure function of the batches the harness sends, so the two
graded executions produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

try:
    import makefun_bot  # noqa: E402  (after the sys.path line)
except ModuleNotFoundError as exc:
    # The shim must be shipped in the repository as vendor/makefun_bot.py:
    # without it the grader's run dies here with exit code 1 before any
    # batch is answered. Say so plainly, then fail the same way.
    print(
        "makefun_bot is missing: vendor/makefun_bot.py must be shipped "
        "in the repository alongside main.py",
        file=sys.stderr,
    )
    raise

LAMPORTS_PER_SOL = makefun_bot.LAMPORTS_PER_SOL

# --- strategy parameters (all fixed constants; nothing is tuned per run) ---
STAKE_LAMPORTS = 50_000_000            # 0.05 SOL: one small tranche per coin
MIN_BUY_LAMPORTS = 10_000_000          # 0.01 SOL: smallest buy worth the tx fee
MIN_AGE_SLOTS = 600                    # buy only coins at least ~4 min old
MIN_REAL_SOL_LAMPORTS = 8_000_000_000  # curve must hold >= 8 SOL of real SOL
EXIT_REAL_SOL_LAMPORTS = 4_000_000_000  # crowd left: exit if real SOL < 4 SOL
DIP_MIN = 0.18                         # price must be >= 18% below its peak
DIP_MAX = 0.45                         # ... but no more than 45% below (a collapse)
FLOW_TRADES = 6                        # look at the last 6 trades for flow
MIN_BUYS = 4                           # ... at least 4 of them must be buys
TAKE_PROFIT = 0.30                     # sell whole position at +30% vs cost
STOP_LOSS = 0.08                       # sell whole position at -8% vs cost
TRAIL_ARM = 0.12                       # trailing stop arms once value is +12% vs cost
TRAIL_GIVEBACK = 0.06                  # ... then exit on a 6% fall from the peak value
MAX_HOLD_SLOTS = 900                   # stale exit after ~6 min held
BUY_SLIPPAGE_BPS = 1500
SELL_SLIPPAGE_BPS = 10_000

INPUT_DIR = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
OUTPUT_DIR = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")

# mint -> {"created_slot": int, "creator": str|None, "peak_price": float,
#           "dev_sold": bool, "recent": [bool, ...] (is_buy, oldest first),
#           "entry_slot": int, "peak_value": int, "done": bool}
coins = {}
stats = {"buys": 0, "sells": 0, "distinct_mints": set(), "batches": 0,
         "skipped_age": 0, "skipped_weak": 0, "skipped_nodip": 0,
         "skipped_flow": 0, "skipped_dev": 0}


def mark_price(curve):
    """SOL per token from the curve's virtual reserves; 0 when unknown."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def position_value(state, mint, holding):
    price = mark_price(state.curves.get(mint))
    return holding.token_amount * price


def _safe_int(value, default=0):
    """int(value) with a safe default: a malformed event field must never
    kill the run (the shim already validated the batch shape, but it does
    not check every event field this tape reads)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def read_events(batch):
    """Fold this batch's events into the per-coin tape (peak price, flow,
    creator sells). Price only moves on trades, so tracking peaks from
    TradeEvents loses nothing."""
    for e in batch["events"]:
        kind = e.get("event")
        mint = e.get("mint")
        if kind is None or mint is None:
            continue
        if kind == "CreateEvent":
            if mint in coins:
                continue
            vt = _safe_int(e.get("virtual_token_reserves"))
            vq = _safe_int(e.get("virtual_quote_reserves"))
            coins[mint] = {
                "created_slot": _safe_int(e.get("slot"), batch.get("slot", 0)),
                "creator": e.get("creator"),
                "peak_price": (vq / vt) if vt > 0 else 0.0,
                "dev_sold": False,
                "recent": [],
                "entry_slot": -1,
                "peak_value": 0,
                "done": False,
            }
        elif kind == "TradeEvent":
            info = coins.get(mint)
            if info is None:
                # Coin created before the window: register it at first sight.
                vt = _safe_int(e.get("virtual_token_reserves"))
                vq = _safe_int(e.get("virtual_quote_reserves"))
                info = {
                    "created_slot": _safe_int(e.get("slot"), batch.get("slot", 0)),
                    "creator": None,
                    "peak_price": (vq / vt) if vt > 0 else 0.0,
                    "dev_sold": False,
                    "recent": [],
                    "entry_slot": -1,
                    "peak_value": 0,
                    "done": False,
                }
                coins[mint] = info
            vt = _safe_int(e.get("virtual_token_reserves"))
            vq = _safe_int(e.get("virtual_quote_reserves"))
            if vt > 0:
                price = vq / vt
                if price > info["peak_price"]:
                    info["peak_price"] = price
            is_buy = e.get("is_buy")
            if is_buy is None:
                # Malformed trade (no side): price/peak above are updated,
                # but flow and creator-sell bookkeeping need a side, so
                # skip them rather than guessing.
                continue
            is_buy = bool(is_buy)
            info["recent"].append(is_buy)
            if len(info["recent"]) > FLOW_TRADES:
                info["recent"] = info["recent"][-FLOW_TRADES:]
            if not is_buy and info["creator"] is not None and e.get("user") == info["creator"]:
                info["dev_sold"] = True
        else:  # CompleteEvent (or anything else): the coin is finished.
            info = coins.get(mint)
            if info is not None:
                info["done"] = True


def _decide(state, batch):
    stats["batches"] += 1
    read_events(batch)
    caps = state.hello.get("caps") or {}
    max_open = caps.get("max_open_positions", 5)
    max_orders = caps.get("max_orders_per_batch", 16)
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []

    # --- exits first: never hold a loser or a dead coin while opening new ones ---
    pending_sell = {
        p.order["mint"] for p in state.pending.values() if p.order["side"] == "sell"
    }
    for mint, holding in list(state.positions.items()):
        if mint in pending_sell:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        value = position_value(state, mint, holding)
        cost = holding.cost_lamports
        if cost <= 0 or value <= 0:
            continue
        info = coins.get(mint)
        if info is not None and value > info["peak_value"]:
            info["peak_value"] = value
        gain = value / cost - 1.0
        trailing = (
            info is not None
            and info["peak_value"] >= cost * (1.0 + TRAIL_ARM)
            and value < info["peak_value"] * (1.0 - TRAIL_GIVEBACK)
        )
        stale = (
            info is not None
            and info["entry_slot"] >= 0
            and state.slot - info["entry_slot"] > MAX_HOLD_SLOTS
        )
        weak = curve.real_quote_reserves < EXIT_REAL_SOL_LAMPORTS
        dev_sold = info is not None and info["dev_sold"]
        if (
            gain >= TAKE_PROFIT
            or gain <= -STOP_LOSS
            or trailing
            or stale
            or weak
            or dev_sold
        ):
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
            stats["sells"] += 1
            stats["distinct_mints"].add(mint)
            if info is not None:
                info["done"] = True

    # --- entries: late dip on a strong, surviving coin with buyers returning ---
    slots_free = max_open - state.committed_position_count()
    for e in batch["events"]:
        if len(orders) >= max_orders or slots_free <= 0:
            break
        if e["event"] not in ("CreateEvent", "TradeEvent"):
            continue
        mint = e["mint"]
        info = coins.get(mint)
        if info is None or info["done"]:
            continue
        if mint in state.positions:
            continue
        if any(p.order["mint"] == mint and p.order["side"] == "buy"
               for p in state.pending.values()):
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        # 1. Old enough: the launch spike and early dump must be over.
        if state.slot - info["created_slot"] < MIN_AGE_SLOTS:
            stats["skipped_age"] += 1
            continue
        # 2. Strong: real crowd money in the curve.
        if curve.real_quote_reserves < MIN_REAL_SOL_LAMPORTS:
            stats["skipped_weak"] += 1
            continue
        # 3. Dipped 18-45% from its own peak (a pullback, not a collapse).
        price = mark_price(curve)
        peak = info["peak_price"]
        if peak <= 0 or price <= 0:
            continue
        dip = 1.0 - price / peak
        if dip < DIP_MIN or dip > DIP_MAX:
            stats["skipped_nodip"] += 1
            continue
        # 4. Flow: buyers stepping back in (last 6 trades mostly buys,
        #    most recent trade a buy).
        recent = info["recent"]
        if len(recent) < FLOW_TRADES:
            continue
        if sum(1 for b in recent if b) < MIN_BUYS or not recent[-1]:
            stats["skipped_flow"] += 1
            continue
        # 5. Hygiene: the creator must not have sold.
        if info["dev_sold"]:
            stats["skipped_dev"] += 1
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY_LAMPORTS:
            continue
        amount = min(cap, STAKE_LAMPORTS)
        if amount < MIN_BUY_LAMPORTS:
            continue
        if free < amount + tx:
            continue
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        info["entry_slot"] = state.slot
        info["done"] = True  # one trade per coin, ever
        stats["buys"] += 1
        stats["distinct_mints"].add(mint)
        free -= amount + tx
        slots_free -= 1

    return orders


def on_batch(state, batch):
    """Answer one batch; a single bad batch must never kill the run.

    The grader rejects the whole entry when the program exits non-zero, so
    any unexpected failure in the decision logic is logged to stderr and
    answered with no orders instead of crashing. The strategy itself is
    unchanged: on well-formed input _decide runs exactly as before.
    """
    try:
        return _decide(state, batch)
    except Exception as exc:  # noqa: BLE001 -- one bad batch must never kill the run
        print(f"on_batch failed: {exc!r}", file=sys.stderr)
        return []


def on_done(state, done):
    """Write a short run summary to the output dir (best effort only)."""
    try:
        capital = int(state.hello["capital"]["lamports"])
        equity = state.cash
        for mint, holding in state.positions.items():
            equity += int(position_value(state, mint, holding))
        pnl = equity - capital
        lines = [
            "Pump.fun 6H paper bot -- Cash First (late strong-dip buyer) -- run summary",
            "strategy: buy only coins >=600 slots old holding >=8 SOL real, dipped",
            "  18-45% from their own peak, last 6 trades >=4 buys with the latest a",
            "  buy, creator never sold; 0.05 SOL single tranche, one trade per coin.",
            "  exits: take profit +30%, stop loss -8%, trailing (+12% arm, 6% giveback),",
            "  stale exit 900 slots, real-SOL strength exit <4 SOL, exit on dev sell.",
            f"batches answered: {stats['batches']}",
            f"buys: {stats['buys']}",
            f"sells: {stats['sells']}",
            f"distinct mints traded: {len(stats['distinct_mints'])}",
            f"skipped (age/weak/no-dip/flow/dev): {stats['skipped_age']}/{stats['skipped_weak']}/{stats['skipped_nodip']}/{stats['skipped_flow']}/{stats['skipped_dev']}",
            f"final cash lamports: {state.cash}",
            f"open positions: {len(state.positions)}",
            f"final equity lamports: {equity}",
            f"net pnl lamports: {pnl}",
            f"net pnl SOL: {pnl / LAMPORTS_PER_SOL:.6f}",
        ]
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        with open(os.path.join(OUTPUT_DIR, "entry.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception as exc:  # noqa: BLE001 -- summary must never fail the run
        print(f"summary write failed: {exc}", file=sys.stderr)


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)

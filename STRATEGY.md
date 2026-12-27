# Strategy: Steady Perp Drift

Objective: annualized MPPM(gamma=10) over 8 UTC calendar-day splits,
cash-par floor MPPM > 0, top 25 of the field paid. At gamma 10 the
variance term dominates: a steady +0.03%/day beats a +1%/-1% week, and
one -1% day costs more than several good days earn. The venue allows 5x
leverage; this desk caps gross exposure at 0.20x equity, because at
gamma 10 the optimal bet size for a modest trend edge is small and most
of the field's variance is self-inflicted.

## Universe and signal

All seven Hyperliquid perpetuals predicted.gg lists — BTC, ETH, SOL,
XRP, NEAR, ZEC, HYPE (`<BASE>-PERP.HYPERLIQUID`, `asset_class:
"crypto"`) — traded long or short. No spot order is ever sent apart
from the never-filling bind order, keeping `out_of_class_fills` at 0.

predicted.gg serves no quotes, so prices come from Coinbase Exchange
public 1h candles (spot proxy; perp basis is noise at this size). Per
symbol: EMA8 vs EMA24 gives the trend sign, 24h momentum confirms or
weakens it. Agreement = strong leg, disagreement = weak leg in the EMA
direction, so the book is almost always diversified across both sides
of correlated majors and alts rather than one directional bet.

## Sizing (all far below venue caps)

- Strong leg 4.5% of equity notional, weak leg 1.6%, scaled by inverse
  realised volatility (48h hourly stdev vs a 2.5% daily target,
  clipped 0.55x-1.25x).
- Hard caps: 5% per leg, 20% gross. Single orders stay far below the
  25%-of-equity venue cap; 0.20x gross against a 5x leverage cap makes
  liquidation a non-event.
- Rebalance only on a >=1.2%-of-equity gap or a sign flip, at most
  once per symbol per 55 minutes: single-digit orders per day, fees a
  rounding error, window fills comfortably above the 10-fill gate
  (plus a 2% probe fallback if fills are still under 12 on Dec 31).

## Risk exits

- Leg stop: -2.5% price move against a leg closes it (max ~0.13% of
  equity per leg), 6h cooldown before re-entry.
- Half-trim at +5% on a leg; daily brake flattens the whole book at
  -0.45% equity within a UTC day and stops new risk that day.
- Sizes halve permanently after a -1.0% drawdown from peak equity.
- No position increases in the last 24h; fully flat 6h before the
  2027-01-02T23:48Z lock so the final partial-day split is cash.

Every order carries `client_order_id` `mf1.<commit8>.<n>` with the
counter persisted before sending; state is restart-safe and positions
are reconciled from the venue every 5-minute tick. Funding accrues
hourly on open legs and is logged each tick; at 0.20x gross it is a
second-order term next to the variance budget.

# Steady Perp Drift

![make.fun](https://make.fun/badge/predicted-perps-week-01.svg)
![rank](https://make.fun/badge/predicted-perps-week-01/Bradestudio/predicted-perps-week-01/rank.svg)
![reward](https://make.fun/badge/predicted-perps-week-01/Bradestudio/predicted-perps-week-01/reward.svg)

Entry for [predicted-perps-week-01 on make.fun](https://make.fun/bounty/predicted-perps-week-01).

A live crypto perpetuals paper bot for the seven-day race window, scored
on annualized MPPM(gamma=10) with a cash-par floor. Gamma 10 punishes
variance roughly five times harder than it rewards drift, so where the
venue allows 5x leverage this desk deliberately runs 0.20x gross and
collects a small, diversified trend drift instead of a coin-flip week:

- **Universe**: all 7 Hyperliquid perps predicted.gg lists (BTC, ETH,
  SOL, XRP, NEAR, ZEC, HYPE), long or short, crypto perps only.
- **Signal**: Coinbase public 1h candles (predicted.gg serves no
  quotes); EMA8 vs EMA24 trend sign plus 24h momentum sign. Agreement
  is a strong leg, disagreement a weak leg in the EMA direction.
- **Sizing**: strong 4.5% of equity notional, weak 1.6%, inverse-vol
  scaled (48h realised vol, 2.5% daily target), hard caps 5% per leg
  and 20% gross — far below the 25% single-order venue cap and nowhere
  near liquidation at a 5x leverage cap.
- **Rebalance band**: only when target vs live position differs by at
  least 1.2% of equity, at most once per symbol per 55 minutes.
- **Exits**: -2.5% leg stop (6h cooldown), +5% half-trim, -0.45% daily
  brake flattens everything, sizes halve after a -1.0% peak drawdown,
  no increases in the last 24h, fully flat 6h before the lock.

Every race order is tagged `mf1.<commit8>.<n>`. `main.py` is the sandbox
entrypoint (copies `PREDICTED.json` to `/output`); `bot.py` is the live
desk, run on our own infrastructure with the API key in the environment
only. Paper trading only, crypto perpetuals only.

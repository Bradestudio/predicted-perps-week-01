"""Steady Perp Drift - live crypto perps paper bot (stdlib only).

Runs on the entrant's own infrastructure against https://api.predicted.gg
throughout the seven-day race window (2026-12-26T23:48Z to
2027-01-02T23:48Z). Scoring is annualized MPPM(gamma=10) over eight UTC
calendar-day splits with a cash-par floor (MPPM > 0 to get paid). Gamma 10
punishes variance roughly five times harder than it rewards drift, so
where the venue allows 5x leverage this desk caps gross exposure at
0.20x equity and tries to bank a small, steady, diversified trend drift
instead of a coin-flip week.

Strategy, per symbol (all seven Hyperliquid perps predicted.gg lists:
BTC, ETH, SOL, XRP, NEAR, ZEC, HYPE), long or short:

- Signal from Coinbase Exchange public 1h candles (predicted.gg serves
  no quotes): EMA8 vs EMA24 trend sign plus 24h momentum sign.
  Agreement = strong leg, disagreement = weak leg in the EMA direction.
- Sizing: strong 4.5% of equity notional, weak 1.6%, scaled by inverse
  realised volatility (48h hourly stdev, target 2.5% daily), hard caps
  5% per leg and 20% gross. Every single order is far below the venue
  25%-of-equity order cap, and 0.20x gross is nowhere near liquidation
  territory at a 5x leverage cap.
- Rebalance only when the target differs from the live position by at
  least 1.2% of equity (or flips sign), at most once per symbol per
  55 minutes, so fees and churn stay tiny.
- Exits: leg stop at -2.5% price move against the leg (6h cooldown),
  half-trim at +5%, daily brake flattens everything at -0.45% equity
  in a UTC day, size halves permanently after a -1.0% peak drawdown,
  no increases in the last 24h, fully flat 6h before the lock so the
  final partial-day split carries no tail.
- Fill-gate insurance: if fewer than 12 fills are counted by
  2026-12-31, a 2% two-hour probe in the strongest 24h momentum symbol
  keeps window fills above the 10-fill gate.

Every race order is tagged client_order_id mf1.<commit8>.<n> with a
persistent monotonic counter saved before each order is sent, so a
restart never reuses a tag. Only crypto perpetuals are traded
(asset_class "crypto", <BASE>-PERP.HYPERLIQUID symbols); the one spot
order on the account is the never-filling bind order. Paper trading
only; the API key lives in the environment, never in this repo.
"""

import json
import math
import os
import subprocess
import time
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "").lower()
STATE_FILE = os.environ.get("STATE_FILE", "bot-state.json")
POLL_SEC = int(os.environ.get("POLL_INTERVAL_SEC", "300"))
DEADLINE = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc).timestamp()
FLATTEN_AT = DEADLINE - 6 * 3600
NO_INCREASE_AFTER = DEADLINE - 24 * 3600
PROBE_GATE_AT = datetime(2026, 12, 31, tzinfo=timezone.utc).timestamp()

# base -> (perp symbol, qty increment, min qty)
UNIVERSE = {
    "BTC": ("BTC-PERP.HYPERLIQUID", 0.00001, 0.00001),
    "ETH": ("ETH-PERP.HYPERLIQUID", 0.0001, 0.0001),
    "SOL": ("SOL-PERP.HYPERLIQUID", 0.01, 0.01),
    "XRP": ("XRP-PERP.HYPERLIQUID", 1.0, 1.0),
    "NEAR": ("NEAR-PERP.HYPERLIQUID", 0.1, 0.1),
    "ZEC": ("ZEC-PERP.HYPERLIQUID", 0.01, 0.01),
    "HYPE": ("HYPE-PERP.HYPERLIQUID", 0.01, 0.01),
}
STRONG_FRAC = 0.045
WEAK_FRAC = 0.016
LEG_CAP = 0.05
GROSS_CAP = 0.20
REBALANCE_BAND = 0.012       # of equity notional
MIN_ORDER_USD = 400.0
LEG_STOP = 0.025             # -2.5% price move against the leg
LEG_TAKE = 0.05              # +5% half-trim
DAILY_BRAKE = 0.0045        # -0.45% equity in a UTC day flattens
REBALANCE_GAP = 55 * 60
FAIL_COOLDOWN = 30 * 60
STOP_COOLDOWN = 6 * 3600


def log(msg):
    print("[%s] %s" % (datetime.now(timezone.utc).isoformat(), msg),
          flush=True)


def http(method, url, body=None, key=None):
    # curl transport: urllib hits IncompleteRead through this host's
    # egress proxy on larger payloads; curl reads them cleanly.
    cmd = ["curl", "-s", "--max-time", "45", "-w", "\n%{http_code}",
           "-X", method, "-H", "Content-Type: application/json",
           "-H", "Accept: application/json",
           "-H", "User-Agent: steady-perp-drift/1.0"]
    if key:
        cmd += ["-H", "Authorization: Bearer " + key]
    if body is not None:
        cmd += ["-d", json.dumps(body)]
    cmd.append(url)
    last = None
    for attempt in range(4):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=60).stdout
            text, _, code = out.rpartition("\n")
            if code.strip().isdigit() and int(code) > 0:
                try:
                    return int(code), json.loads(text or "{}")
                except ValueError:
                    return int(code), {"raw": text[:300]}
            last = "empty response"
        except Exception as exc:
            last = exc
        time.sleep(3 * (attempt + 1))
    raise RuntimeError("%s %s failed: %s" % (method, url, last))


def api(method, path, body=None):
    return http(method, API + path, body=body, key=KEY)


def fnum(value, default=0.0):
    try:
        out = float(value)
        return out if math.isfinite(out) else default
    except (TypeError, ValueError):
        return default


def load_state():
    try:
        with open(STATE_FILE) as fh:
            state = json.load(fh)
    except Exception:
        state = {}
    state.setdefault("seq", 0)
    state.setdefault("fills", 0)
    state.setdefault("day_start", {})
    state.setdefault("peak_equity", 100000.0)
    state.setdefault("size_factor", 1.0)
    state.setdefault("halt_until", 0)
    state.setdefault("brake_day", "")
    state.setdefault("last_order", {})
    state.setdefault("cooldown_until", {})
    state.setdefault("failures", {})
    state.setdefault("probe", None)
    return state


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_FILE)


def next_tag(state):
    state["seq"] += 1
    save_state(state)  # persist before sending: never reuse a tag
    return "mf1.%s.%d" % (COMMIT8, state["seq"])


def fmt_qty(qty, increment):
    if increment >= 1:
        return str(int(round(qty)))
    decimals = max(0, -int(math.floor(math.log10(increment))))
    return ("%.*f" % (decimals, qty)).rstrip("0").rstrip(".") or "0"


def place(state, base, side, qty):
    symbol, increment, _ = UNIVERSE[base]
    body = {"client_order_id": next_tag(state), "symbol": symbol,
            "asset_class": "crypto", "side": side, "type": "market",
            "qty": fmt_qty(abs(qty), increment), "time_in_force": "gtc"}
    status, doc = api("POST", "/v1/orders", body)
    order = doc.get("order", {}) if isinstance(doc, dict) else {}
    filled = fnum(order.get("filled_qty"))
    if filled > 0:
        state["fills"] += 1
    ok = status in (200, 201, 202) and order.get("status") not in (
        "rejected", "cancelled", "canceled")
    log("order %s %s qty=%s tag=%s HTTP %s status=%s filled=%s "
        "avg_fill=%s fees=%s id=%s%s" % (
            side, symbol, body["qty"], body["client_order_id"], status,
            order.get("status"), order.get("filled_qty"),
            order.get("avg_fill_price"), order.get("fees"),
            order.get("id"),
            "" if ok else " err=%s" % json.dumps(doc)[:220]))
    state["last_order"][base] = time.time()
    if ok:
        state["failures"][base] = 0
    else:
        state["failures"][base] = state["failures"].get(base, 0) + 1
        state["cooldown_until"][base] = time.time() + FAIL_COOLDOWN
    save_state(state)
    return ok, order


def candles(base):
    """Coinbase 1h closes, oldest first. [] on any failure."""
    url = ("https://api.exchange.coinbase.com/products/%s-USD/candles"
           "?granularity=3600" % base)
    try:
        status, doc = http("GET", url)
    except Exception as exc:
        log("candles %s failed: %s" % (base, exc))
        return []
    if status != 200 or not isinstance(doc, list):
        log("candles %s HTTP %s" % (base, status))
        return []
    rows = sorted(doc, key=lambda r: r[0])
    return [fnum(r[4]) for r in rows if fnum(r[4]) > 0]


def ema(values, period):
    k = 2.0 / (period + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def signal(closes):
    """(target_frac, price, detail) for one symbol, before caps."""
    if len(closes) < 50:
        return 0.0, (closes[-1] if closes else 0.0), "short-history"
    price = closes[-1]
    fast, slow = ema(closes[-48:], 8), ema(closes[-72:], 24)
    trend = 1 if fast > slow else -1
    mom24 = price / closes[-25] - 1.0
    mom_sign = 1 if mom24 > 0 else -1
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - 48, len(closes))]
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
    daily_vol = sd * math.sqrt(24)
    vol_scale = min(1.25, max(0.55, 0.025 / daily_vol)) if daily_vol else 1.0
    strong = trend == mom_sign
    frac = (STRONG_FRAC if strong else WEAK_FRAC) * vol_scale
    target = trend * min(LEG_CAP, frac)
    detail = ("ema8=%.4g ema24=%.4g mom24=%+.2f%% dvol=%.2f%% %s"
              % (fast, slow, 100 * mom24, 100 * daily_vol,
                 "strong" if strong else "weak"))
    return target, price, detail


def positions_by_base():
    status, doc = api("GET", "/v1/positions")
    out = {}
    if status != 200:
        log("positions HTTP %s" % status)
        return out
    for item in doc.get("items", []):
        for base, (symbol, _, _) in UNIVERSE.items():
            if item.get("symbol") == symbol and fnum(item.get("qty")) != 0:
                out[base] = item
    return out


def close_leg(state, base, pos, why):
    qty = fnum(pos.get("qty"))
    if qty == 0:
        return
    log("close %s %s qty=%s" % (why, base, pos.get("qty")))
    place(state, base, "sell" if qty > 0 else "buy", abs(qty))


def tick(state):
    now = time.time()
    status, acct = api("GET", "/v1/account")
    equity = fnum(acct.get("equity"))
    if status != 200 or equity <= 0:
        log("account HTTP %s equity=%s" % (status, acct.get("equity")))
        return
    positions = positions_by_base()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if today not in state["day_start"]:
        state["day_start"][today] = equity
    state["peak_equity"] = max(state["peak_equity"], equity)
    if equity < 0.99 * state["peak_equity"] and state["size_factor"] > 0.5:
        state["size_factor"] = 0.5
        log("peak drawdown >1%%: size factor halved to 0.5")
    day_pnl = equity / state["day_start"][today] - 1.0
    brake = day_pnl <= -DAILY_BRAKE
    if brake and state["brake_day"] != today:
        state["brake_day"] = today
        log("daily brake %.3f%%: flattening, no new risk today"
            % (100 * day_pnl))
    halted = brake or now < state["halt_until"]
    gross = sum(abs(fnum(p.get("qty")) * fnum(p.get("mark_price")))
                for p in positions.values())
    log("tick equity=%.2f day=%+.3f%% cash=%s fees=%s funding=%s "
        "positions=%d gross=%.2f (%.1f%%) fills=%d seq=%d brake=%s" % (
            equity, 100 * day_pnl, acct.get("cash"),
            acct.get("fees_total"), acct.get("funding_total"),
            len(positions), gross, 100 * gross / equity,
            state["fills"], state["seq"], brake))
    for base, p in sorted(positions.items()):
        log("  pos %s qty=%s avg_cost=%s mark=%s upl=%s" % (
            base, p.get("qty"), p.get("avg_cost"), p.get("mark_price"),
            p.get("unrealized_pnl")))

    # 1) Hard exits first: flatten window, brake, leg stop, half-trim.
    for base, pos in list(positions.items()):
        qty, avg = fnum(pos.get("qty")), fnum(pos.get("avg_cost"))
        mark = fnum(pos.get("mark_price"))
        leg_ret = ((mark / avg - 1.0) * (1 if qty > 0 else -1)
                   if avg > 0 and mark > 0 else 0.0)
        if now >= FLATTEN_AT:
            close_leg(state, base, pos, "flatten-6h")
            positions.pop(base, None)
        elif brake:
            close_leg(state, base, pos, "daily-brake")
            positions.pop(base, None)
        elif leg_ret <= -LEG_STOP:
            close_leg(state, base, pos, "leg-stop %.2f%%" % (100 * leg_ret))
            state["cooldown_until"][base] = now + STOP_COOLDOWN
            save_state(state)
            positions.pop(base, None)
        elif leg_ret >= LEG_TAKE and now - state["last_order"].get(
                base, 0) > REBALANCE_GAP:
            log("half-trim %s leg_ret=%+.2f%%" % (base, 100 * leg_ret))
            place(state, base, "sell" if qty > 0 else "buy", abs(qty) / 2)
            state["cooldown_until"][base] = now + 3 * 3600
            save_state(state)
    if now >= FLATTEN_AT or halted:
        save_state(state)
        return

    # 2) Signals and vol-scaled targets, gross-capped pro-rata.
    targets, prices = {}, {}
    for base in UNIVERSE:
        closes = candles(base)
        target, price, detail = signal(closes)
        targets[base] = target * state["size_factor"]
        prices[base] = price
        log("  sig %s target=%+.2f%% px=%.4g %s"
            % (base, 100 * targets[base], price, detail))
    gross_target = sum(abs(t) for t in targets.values())
    if gross_target > GROSS_CAP:
        scale = GROSS_CAP / gross_target
        targets = {b: t * scale for b, t in targets.items()}
        log("  gross target %.1f%% scaled to %.1f%% cap"
            % (100 * gross_target, 100 * GROSS_CAP))

    # 3) Fill-gate probe insurance (only if the gate is at risk).
    probe = state.get("probe")
    if probe and now >= probe["close_at"] and probe["base"] in positions:
        close_leg(state, probe["base"], positions[probe["base"]],
                  "probe-close")
        state["probe"] = None
        save_state(state)
        return
    if (now >= PROBE_GATE_AT and state["fills"] < 12 and not probe
            and now < NO_INCREASE_AFTER):
        base = max(targets, key=lambda b: abs(targets[b]))
        if base not in positions and targets[base] != 0:
            qty = 0.02 * equity / prices[base]
            log("fill-gate probe %s 2%% fills=%d" % (base, state["fills"]))
            ok, _ = place(state, base,
                          "buy" if targets[base] > 0 else "sell", qty)
            if ok:
                state["probe"] = {"base": base, "close_at": now + 2 * 3600}
                save_state(state)
            return

    # 4) Rebalance toward targets, one order per symbol per gap.
    for base in sorted(UNIVERSE):
        if now < state["cooldown_until"].get(base, 0):
            continue
        if now - state["last_order"].get(base, 0) < REBALANCE_GAP:
            continue
        pos = positions.get(base)
        price = fnum(pos.get("mark_price")) if pos else prices[base]
        if price <= 0:
            continue
        current = (fnum(pos.get("qty")) * price / equity) if pos else 0.0
        target = targets[base]
        if now >= NO_INCREASE_AFTER and abs(target) > abs(current):
            target = math.copysign(abs(current), target) \
                if current else 0.0
        delta = target - current
        flip = current != 0 and target != 0 and \
            (current > 0) != (target > 0)
        if abs(delta) < REBALANCE_BAND and not flip:
            continue
        if abs(delta) * equity < MIN_ORDER_USD and target != 0:
            continue
        # After repeated venue refusals on a flip, close first and let
        # the next tick open the other side from flat.
        if flip and state["failures"].get(base, 0) >= 3 and pos:
            close_leg(state, base, pos, "flip-close-after-refusals")
            state["failures"][base] = 0
            save_state(state)
            continue
        qty = abs(delta) * equity / price
        _, increment, min_qty = UNIVERSE[base]
        qty = math.floor(qty / increment) * increment
        if qty < min_qty:
            continue
        log("rebalance %s current=%+.2f%% target=%+.2f%% delta=%+.2f%%"
            % (base, 100 * current, 100 * target, 100 * delta))
        place(state, base, "buy" if delta > 0 else "sell", qty)
    save_state(state)


def main():
    if not KEY or len(COMMIT8) != 8:
        raise SystemExit("CT_API_KEY and RACE_COMMIT8 (8 hex) required")
    state = load_state()
    log("start commit8=%s seq=%d fills=%d state=%s"
        % (COMMIT8, state["seq"], state["fills"], STATE_FILE))
    while True:
        try:
            tick(state)
        except Exception as exc:
            log("tick error: %s" % exc)
        if time.time() > DEADLINE + 3600:
            log("race over; exiting")
            return 0
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())

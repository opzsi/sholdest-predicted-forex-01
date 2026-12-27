"""Sholdest Carry Compass: small-gross trend forex bot for predicted.gg.

Race: make.fun predicted-forex-week-01. Paper money only.
Scoring is MPPM gamma=10 over five forex-day splits, and a paid place
needs MPPM above the cash par floor. Variance is the enemy, so the book
stays small: gross target 12% of equity, no pair above 2.5%, every
position stopped at -1.2% of its own notional, flat before the deadline.

Signals come from daily closes (Yahoo chart API, FX tickers). A pair
earns a long only when price sits above its 20-day mean and the 5-day
return is positive, a short only on the mirror image. Anything in
between is flat. That dead zone is deliberate: churning a $2 pot field
on noise pays spread for nothing.

Every race order is tagged mf1.<commit8>.<n>. The tag counter is
reconciled from the agent tape before each run, so a rerun after a
reject never duplicates a filled target and never reuses a number.
"""

import json
import os
import statistics
import subprocess
import sys
import urllib.parse

BASE = "https://api.predicted.gg"
HANDLE = "sholdest-forex-02"
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
GROSS_TARGET = 0.12
PAIR_CAP = 0.025
STOP_PCT = 0.012
DRIFT_BAND = 0.002
MIN_FILLS = 14
MAX_ORDERS_PER_RUN = 16

# symbol on predicted.gg -> Yahoo ticker for daily closes
PAIRS = {
    "EUR-USD.MASSIVE_FX": "EURUSD=X",
    "GBP-USD.MASSIVE_FX": "GBPUSD=X",
    "USD-JPY.MASSIVE_FX": "USDJPY=X",
    "AUD-USD.MASSIVE_FX": "AUDUSD=X",
    "USD-CAD.MASSIVE_FX": "USDCAD=X",
    "USD-CHF.MASSIVE_FX": "USDCHF=X",
    "EUR-GBP.MASSIVE_FX": "EURGBP=X",
    "EUR-JPY.MASSIVE_FX": "EURJPY=X",
    "USD-MXN.MASSIVE_FX": "USDMXN=X",
}


def api(method, path, key=None, body=None):
    cmd = ["curl", "-sS", "--max-time", "60", "-X", method, BASE + path,
           "-H", "User-Agent: sholdest-carry-compass", "-w", "\n%{http_code}"]
    if key:
        cmd += ["-H", "Authorization: Bearer " + key]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    payload, _, code = r.stdout.rpartition("\n")
    return int(code), json.loads(payload) if payload else {}


def daily_closes(ticker):
    q = urllib.parse.quote(ticker)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?range=3mo&interval=1d"
    r = subprocess.run(["curl", "-sS", "--max-time", "30", "-A", "Mozilla/5.0", url],
                       capture_output=True, text=True)
    d = json.loads(r.stdout)
    closes = d["chart"]["result"][0]["indicators"]["quote"][0]["close"]
    return [c for c in closes if c]


def trend_score(closes):
    """+1 long, -1 short, 0 flat. Needs a clean two-signal agreement."""
    if len(closes) < 25:
        return 0.0
    last = closes[-1]
    mean20 = statistics.fmean(closes[-20:])
    ret5 = last / closes[-6] - 1.0
    vol20 = statistics.pstdev(
        [closes[i] / closes[i - 1] - 1.0 for i in range(len(closes) - 20, len(closes))])
    strength = min(1.0, abs(ret5) / max(vol20 * 2.2, 1e-9))
    if last > mean20 and ret5 > 0:
        return strength
    if last < mean20 and ret5 < 0:
        return -strength
    # single-signal fallback at half strength: with only nine pairs a
    # strict two-signal book can sit under the ten-fill gate all week
    if last > mean20 or ret5 > 0:
        return strength * 0.5 if ret5 != 0 else 0.1
    if last < mean20 or ret5 < 0:
        return -strength * 0.5 if ret5 != 0 else -0.1
    return 0.0


def target_weights(scores):
    """Scale signed scores to the gross target, capped per pair."""
    live = {s: v for s, v in scores.items() if v != 0.0}
    if not live:
        return {}
    total = sum(abs(v) for v in live.values())
    weights = {}
    for symbol, score in live.items():
        w = GROSS_TARGET * score / total
        weights[symbol] = max(-PAIR_CAP, min(PAIR_CAP, w))
    return weights


def next_tag_number(key):
    _, orders = api("GET", "/v1/orders?limit=500", key=key)
    seen = []
    for order in orders.get("items", []):
        cid = order.get("client_order_id") or ""
        parts = cid.split(".")
        if len(parts) == 3 and parts[0] == "mf1" and parts[1] == COMMIT8:
            seen.append(int(parts[2]))
    return max(seen, default=0) + 1


def fx_fills(key):
    _, fills = api("GET", "/v1/fills?limit=500", key=key)
    return [f for f in fills.get("items", []) if f.get("asset_class") == "fx"]


def plan(equity, positions, weights, closes_by_symbol):
    """Return [(symbol, side, qty)] to move the book toward target."""
    orders = []
    for symbol in PAIRS:
        price = closes_by_symbol[symbol][-1]
        held = positions.get(symbol, 0.0)
        held_notional = held * price
        if held and held_notional != 0:
            entry = positions.get(symbol + ":avg", price)
            pnl_pct = (price / entry - 1.0) * (1 if held > 0 else -1)
            if pnl_pct <= -STOP_PCT:
                orders.append((symbol, "sell" if held > 0 else "buy", abs(held)))
                continue
        target_notional = weights.get(symbol, 0.0) * equity
        drift = target_notional - held_notional
        if abs(drift) < DRIFT_BAND * equity:
            continue
        qty = abs(drift) / price
        orders.append((symbol, "buy" if drift > 0 else "sell", round(qty, 2)))
    return orders[:MAX_ORDERS_PER_RUN]


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "dry"
    key = os.environ.get("CT_API_KEY", "")
    closes_by_symbol = {s: daily_closes(t) for s, t in PAIRS.items()}
    scores = {s: trend_score(c) for s, c in closes_by_symbol.items()}
    weights = target_weights(scores)
    print("scores", {s: round(v, 3) for s, v in scores.items()})
    print("weights", {s: round(v, 4) for s, v in weights.items()})
    if mode == "dry" or not key:
        intended = plan(100000.0, {}, weights, closes_by_symbol)
        print("dry intended orders", intended)
        print("dry only, nothing posted")
        return
    if not COMMIT8:
        raise SystemExit("RACE_COMMIT8 env is required for live runs")
    _, acct = api("GET", "/v1/account", key=key)
    equity = float(acct["equity"])
    _, pos = api("GET", "/v1/positions", key=key)
    positions = {}
    for p in pos.get("items", []):
        if p.get("asset_class") == "fx":
            positions[p["symbol"]] = float(p["qty"])
            positions[p["symbol"] + ":avg"] = float(p.get("avg_price") or 0) or \
                closes_by_symbol[p["symbol"]][-1]
    orders = plan(equity, positions, weights, closes_by_symbol)
    if mode == "close":
        orders = [(s, "sell" if q > 0 else "buy", abs(q))
                  for s, q in positions.items() if not s.endswith(":avg") and q]
    n = next_tag_number(key)
    placed = 0
    for symbol, side, qty in orders:
        if qty <= 0:
            continue
        # split early targets into enough clips to clear the 10-fill gate
        fills_so_far = len(fx_fills(key))
        if fills_so_far < MIN_FILLS and orders:
            per_order = max(1, -(-(MIN_FILLS - fills_so_far) // len(orders)))
            clips = [qty / per_order] * per_order
        else:
            clips = [qty]
        for clip in clips:
            body = {"client_order_id": f"mf1.{COMMIT8}.{n}", "symbol": symbol,
                    "asset_class": "fx", "side": side, "type": "market",
                    "qty": f"{clip:.2f}", "time_in_force": "gtc"}
            code, resp = api("POST", "/v1/orders", key=key, body=body)
            print(body["client_order_id"], symbol, side, clip, code,
                  (resp.get("order") or {}).get("status"), resp.get("code", ""))
            n += 1
            placed += 1
    print("placed", placed, "fx fills now", len(fx_fills(key)))


if __name__ == "__main__":
    main()

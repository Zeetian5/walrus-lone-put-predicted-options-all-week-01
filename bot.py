#!/usr/bin/env python3
"""Walrus Lone Put: one SPY 0DTE ATM put strike, full premium, no guards.

Strategy (owner instruction): same one-strike shape as the standing SPY
options bot, direction flipped SHORT. Each NYSE session the bot buys the
at-the-money SPY put expiring that same day (0DTE) and scales in until the
premium spent reaches 97% of the equity seen at the first entry of the day.
GUARDS_OFF: there is deliberately no take-profit, stop-loss, day bank, day
flatten, expiry flatten or pause logic in this file. The position is left to
expire on its own; any take-profit is a manual owner decision taken outside
this bot. The bot therefore only ever sends buy orders.

Slicing respects the venue caps: one opening order may add at most 25% of
equity, so each slice is capped at 24% of current equity and at 400
contracts, and live orders are paced at least 65 seconds apart (under the
~400 contracts/minute volume cap and the 30 orders / 10 minutes rate cap).

Entry window: 09:35-11:30 America/New_York on weekdays, expiry = today.
Limit price: Black-Scholes put value from Yahoo spot + 20d realized vol
(floored at 12%), plus a markup that steps up each cycle while premium is
still unspent, so resting slices reprice toward the ask instead of sitting.
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
CRED_PATH = os.path.expanduser("~/.predicted/agent-options-week4.json")
STATE_PATH = os.path.expanduser("~/.predicted/options-week4-state.json")
ET = ZoneInfo("America/New_York")

GUARDS_OFF = True
TARGET_PREMIUM_FRAC = 0.97
SLICE_EQUITY_FRAC = 0.24
MAX_CONTRACTS_PER_ORDER = 400
PACING_SEC = 65
ENTRY_START = dtime(9, 35)
ENTRY_END = dtime(11, 30)
VOL_FLOOR = 0.12
MARKUP_START = 0.08
MARKUP_STEP = 0.04
MARKUP_MAX = 0.20
DONE_REMAINING_FRAC = 0.002


class VenueError(Exception):
    def __init__(self, status, body):
        super().__init__(f"venue {status}: {body[:200]}")
        self.status = status
        self.body = body


def api_key():
    key = os.environ.get("CT_API_KEY")
    if key:
        return key
    with open(CRED_PATH) as fh:
        return json.load(fh)["api_key"]


def venue(method, path, body=None, key=None, retries=3):
    """Critical venue call: retry transient failures, never fake empty."""
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(
            API + path,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={
                "Authorization": "Bearer " + (key or api_key()),
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            text = exc.read().decode(errors="replace")
            if exc.code == 429:
                raise VenueError(429, text)
            last = VenueError(exc.code, text)
            if exc.code < 500:
                raise last
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = VenueError(0, str(exc))
        if attempt + 1 < retries:
            time.sleep(2 * (attempt + 1))
    raise last


def yahoo_spy():
    """Spot and 20d realized vol for SPY from Yahoo daily bars."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/SPY"
           "?range=2mo&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        chart = json.load(resp)["chart"]["result"][0]
    spot = float(chart["meta"]["regularMarketPrice"])
    closes = [c for c in chart["indicators"]["quote"][0]["close"] if c]
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    rets = rets[-20:]
    if len(rets) >= 5:
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        vol = math.sqrt(var) * math.sqrt(252)
    else:
        vol = VOL_FLOOR
    return spot, max(vol, VOL_FLOOR)


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_put(spot, strike, years, vol, rate=0.04):
    if years <= 0 or vol <= 0:
        return max(0.0, strike - spot)
    d1 = (math.log(spot / strike) + (rate + vol * vol / 2) * years) / (
        vol * math.sqrt(years))
    d2 = d1 - vol * math.sqrt(years)
    return (strike * math.exp(-rate * years) * norm_cdf(-d2)
            - spot * norm_cdf(-d1))


def occ_put(expiry, strike):
    return "SPY%sP%08d" % (expiry.strftime("%y%m%d"), int(round(strike * 1000)))


def years_to_close(now_et):
    close = datetime.combine(now_et.date(), dtime(16, 0), tzinfo=ET)
    return max((close - now_et).total_seconds(), 60.0) / (365.25 * 86400)


def load_state():
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"seq": 0, "day": None, "symbol": None, "day_equity": None,
                "markup": MARKUP_START, "last_order_ts": 0}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_PATH)


def entry_window_open(now_et):
    return (now_et.weekday() < 5
            and ENTRY_START <= now_et.time() <= ENTRY_END)


def plan_slice(equity, held_cost, day_equity, limit):
    """Contracts for the next slice; 0 when the premium target is met."""
    target = TARGET_PREMIUM_FRAC * day_equity
    remaining = target - held_cost
    if remaining <= DONE_REMAINING_FRAC * equity:
        return 0, target, remaining
    budget = min(SLICE_EQUITY_FRAC * equity, remaining)
    contracts = int(budget // (limit * 100))
    contracts = min(contracts, MAX_CONTRACTS_PER_ORDER)
    return max(contracts, 0), target, remaining


def cancel_resting_race_orders(key):
    page = venue("GET", "/v1/orders?status=open&limit=100", key=key)
    cancelled = 0
    for order in page.get("items", []):
        cid = order.get("client_order_id", "")
        if cid.startswith("mf1.") and order.get("status") in (
                "accepted", "partially_filled"):
            venue("DELETE", "/v1/orders/" + order["id"], key=key)
            cancelled += 1
    return cancelled


def held_cost_for(symbol, key):
    page = venue("GET", "/v1/positions", key=key)
    for pos in page.get("items", []):
        if pos.get("symbol") == symbol:
            return abs(float(pos.get("cost_basis") or 0)), float(
                pos.get("qty") or 0)
    return 0.0, 0.0


def run_cycle(live, now_et=None, key=None, commit8=None, sleep=time.sleep):
    now_et = now_et or datetime.now(ET)
    state = load_state()
    spot, vol = yahoo_spy()
    strike = round(spot)
    symbol = occ_put(now_et.date(), strike)
    account = venue("GET", "/v1/account", key=key)
    equity = float(account["equity"])
    held_cost, held_qty = held_cost_for(symbol, key)

    if state.get("day") != now_et.date().isoformat():
        state.update(day=now_et.date().isoformat(), symbol=symbol,
                     day_equity=equity + held_cost, markup=MARKUP_START)
    markup = float(state.get("markup", MARKUP_START))
    fair = bs_put(spot, strike, years_to_close(now_et), vol)
    limit = max(0.01, math.ceil(fair * (1 + markup) * 100) / 100)
    contracts, target, remaining = plan_slice(
        equity, held_cost, float(state["day_equity"]), limit)
    report = {
        "ts_et": now_et.isoformat(), "live": live, "guards_off": GUARDS_OFF,
        "window_open": entry_window_open(now_et), "symbol": symbol,
        "spot": spot, "strike": strike, "vol": round(vol, 4),
        "fair": round(fair, 4), "markup": markup, "limit": limit,
        "equity": equity, "held_qty": held_qty, "held_cost": held_cost,
        "target_premium": round(target, 2),
        "remaining_premium": round(remaining, 2),
        "slice_contracts": contracts,
        "slice_premium": round(contracts * limit * 100, 2),
        "orders_sent": 0,
    }
    if not live:
        report["note"] = "dry-run: no order sent, seq untouched"
        return report
    if not report["window_open"]:
        report["note"] = "outside entry window; no order (guards off)"
        save_state(state)
        return report
    if contracts < 1:
        report["note"] = "premium target met; holding to expiry (guards off)"
        save_state(state)
        return report
    if not commit8 or len(commit8) != 8:
        raise SystemExit("COMMIT8 env (8 hex of submitted commit) required live")

    # Verify the 0DTE put actually exists before spending a sequence number.
    inst = venue("GET", "/v1/instruments/" + symbol, key=key)
    if inst.get("option_type") != "put" or not inst.get("tradable", True):
        report["note"] = "instrument not a tradable put; aborting cycle"
        save_state(state)
        return report

    wait = PACING_SEC - (time.time() - float(state.get("last_order_ts", 0)))
    if wait > 0:
        sleep(wait)
    report["cancelled_resting"] = cancel_resting_race_orders(key)

    qty = contracts
    for attempt in range(2):
        state["seq"] = int(state.get("seq", 0)) + 1
        state["last_order_ts"] = time.time()
        save_state(state)  # persist seq before POST: never reuse a tag
        body = {
            "client_order_id": "mf1.%s.%d" % (commit8, state["seq"]),
            "symbol": symbol, "asset_class": "option", "side": "buy",
            "type": "limit", "qty": str(qty), "limit_price": "%.2f" % limit,
            "time_in_force": "day",
        }
        try:
            accepted = venue("POST", "/v1/orders", body, key=key, retries=1)
            order = accepted.get("order", accepted)
            report["orders_sent"] = 1
            report["order_id"] = order.get("id")
            report["order_status"] = order.get("status")
            report["client_order_id"] = body["client_order_id"]
            report["slice_contracts"] = qty
            break
        except VenueError as exc:
            if exc.status == 429:
                report["note"] = "429 rate limit: cycle stopped"
                break
            if attempt == 0 and qty > 1 and exc.status in (400, 422):
                qty = max(1, int(qty * 0.8))  # one clamped retry on refusal
                continue
            raise
    state["markup"] = min(markup + MARKUP_STEP, MARKUP_MAX)
    save_state(state)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="send real orders (default: dry-run)")
    parser.add_argument("--once", action="store_true", help="one cycle")
    parser.add_argument("--watch", type=int, default=0,
                        help="repeat every N seconds (use 65 for pacing)")
    args = parser.parse_args(argv)
    commit8 = os.environ.get("COMMIT8", "")
    while True:
        try:
            print(json.dumps(run_cycle(args.live, commit8=commit8)),
                  flush=True)
        except VenueError as exc:
            print(json.dumps({"error": str(exc), "status": exc.status}),
                  flush=True)
            if exc.status == 429:
                return 1
        if not args.watch:
            return 0
        time.sleep(max(args.watch, PACING_SEC))


if __name__ == "__main__":
    sys.exit(main())

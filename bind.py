#!/usr/bin/env python3
"""Bind-by-receipt: place the far-below-touch resting BTC-USD limit buy.

The client_order_id is the deterministic make.fun nonce
mf1:<40-char base32> over the competition slug, the make.fun account id
(env MAKEFUN_ACCOUNT_ID) and this agent's predicted.gg agent_id. The order
never fills; the signed receipt it returns is committed as PREDICTED.json.
"""
import base64
import hashlib
import json
import os
import sys
import urllib.request

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
SLUG = "predicted-options-all-week-01"
CRED_PATH = os.path.expanduser("~/.predicted/agent-options-week4.json")


def bind_nonce(account_id, agent_id):
    digest = hashlib.sha256(
        ("makefun predicted bind v1\n%s\n%s\n%s"
         % (SLUG, account_id, agent_id)).encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def main():
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID")
    if not account_id:
        print("MAKEFUN_ACCOUNT_ID env required", file=sys.stderr)
        return 1
    with open(CRED_PATH) as fh:
        cred = json.load(fh)
    nonce = bind_nonce(account_id, cred["agent_id"])
    body = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        API + "/v1/orders", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + cred["api_key"],
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.load(resp)
    out = {"handle": cred["handle"], "order": accepted["order"],
           "receipt": accepted["receipt"]}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "PREDICTED.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")
    print("handle", cred["handle"], "nonce", nonce,
          "order", accepted["order"]["id"],
          "status", accepted["order"]["status"],
          "receipt_signature", bool(accepted["receipt"].get("signature")))
    return 0


if __name__ == "__main__":
    sys.exit(main())

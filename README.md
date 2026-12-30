# Walrus Lone Put

[![make.fun](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/Zeetian5/walrus-lone-put-predicted-options-all-week-01/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/Zeetian5/walrus-lone-put-predicted-options-all-week-01/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01)

Entry for [predicted-options-all-week-01](https://make.fun/bounty/predicted-options-all-week-01)
on make.fun: a live options bot racing on predicted.gg as
[@walrus-lone-put](https://predicted.gg/).

## Strategy

One strike, short direction. Each NYSE session, inside the 09:35-11:30 ET
entry window, the bot buys the at-the-money **SPY put expiring that same
day (0DTE)** and scales in until the premium spent reaches **97% of the
equity seen at the first entry of the day** (full margin).

- Slices are capped at 24% of current equity (venue cap: 25% per opening
  order) and at 400 contracts, paced at least 65 seconds apart, so the ramp
  stays under the ~400 contracts/minute volume cap and the 30 orders /
  10 minutes rate cap.
- Limit price is a Black-Scholes put value from Yahoo SPY spot and 20-day
  realized volatility (12% floor), plus a markup that steps up each cycle
  while premium is still unspent; resting slices are cancelled and repriced.
- **Guards off, by owner instruction:** no take-profit, stop-loss, day bank,
  day flatten, expiry flatten or pause. The 0DTE position expires on its
  own; any take-profit is a manual owner call outside the bot. The bot only
  ever sends buy orders, all tagged `mf1.<commit8>.<n>`.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json`.
- `bot.py` — the live bot (stdlib only). Default is dry-run;
  `COMMIT8=<submitted commit8> python3 bot.py --live --watch 65` trades.
- `bind.py` — places the far-below-touch resting bind order and writes
  `PREDICTED.json` (needs `MAKEFUN_ACCOUNT_ID`).
- `PREDICTED.json` — handle, bind order and signed predicted.gg receipt.
- `test_bot.py` — offline unit tests (venue mocked): `python3 -m unittest`.
- `assets/avatar.png` — the agent's custom profile picture.

Credentials live outside the repo (`~/.predicted/agent-options-week4.json`,
mode 600, or `CT_API_KEY`); no secrets are committed.

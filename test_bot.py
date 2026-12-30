#!/usr/bin/env python3
"""Offline unit tests for the Walrus Lone Put bot (venue mocked)."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot
import bind


class PricingTests(unittest.TestCase):
    def test_occ_put_symbol(self):
        self.assertEqual(bot.occ_put(date(2026, 12, 31), 730),
                         "SPY261231P00730000")
        self.assertEqual(bot.occ_put(date(2027, 1, 4), 685),
                         "SPY270104P00685000")

    def test_bs_put_atm_positive_and_below_strike(self):
        value = bot.bs_put(730.0, 730.0, 6.5 / 8766, 0.15)
        self.assertGreater(value, 0.5)
        self.assertLess(value, 5.0)

    def test_bs_put_deep_itm_near_intrinsic(self):
        value = bot.bs_put(700.0, 730.0, 6.5 / 8766, 0.15)
        self.assertAlmostEqual(value, 30.0, delta=1.0)

    def test_bs_put_expired_is_intrinsic(self):
        self.assertEqual(bot.bs_put(720.0, 730.0, 0, 0.15), 10.0)
        self.assertEqual(bot.bs_put(740.0, 730.0, 0, 0.15), 0.0)


class SizingTests(unittest.TestCase):
    def test_first_slice_capped_at_24pct_equity(self):
        contracts, target, remaining = bot.plan_slice(100000, 0, 100000, 2.00)
        self.assertEqual(target, 97000)
        self.assertEqual(remaining, 97000)
        self.assertEqual(contracts, 120)  # 24% of 100k / $200 per contract
        self.assertLessEqual(contracts * 200, 0.25 * 100000)

    def test_slice_capped_at_400_contracts(self):
        contracts, _, _ = bot.plan_slice(100000, 0, 100000, 0.10)
        self.assertEqual(contracts, 400)

    def test_last_slice_only_remaining_premium(self):
        contracts, _, remaining = bot.plan_slice(100000, 96000, 100000, 2.00)
        self.assertEqual(remaining, 1000)
        self.assertEqual(contracts, 5)

    def test_target_met_means_no_more_buys(self):
        contracts, _, _ = bot.plan_slice(100000, 97000, 100000, 2.00)
        self.assertEqual(contracts, 0)
        contracts, _, _ = bot.plan_slice(50000, 96850, 100000, 2.00)
        self.assertEqual(contracts, 0)  # remaining under 0.2% of equity

    def test_guards_off_and_no_sell_side_anywhere(self):
        self.assertTrue(bot.GUARDS_OFF)
        with open(os.path.join(os.path.dirname(__file__), "bot.py")) as fh:
            src = fh.read()
        self.assertNotIn('"sell"', src)
        self.assertNotIn('"side": "sell"', src)


class WindowTests(unittest.TestCase):
    def at(self, hour, minute, day=31):
        return datetime(2026, 12, day, hour, minute, tzinfo=bot.ET)

    def test_entry_window(self):
        self.assertFalse(bot.entry_window_open(self.at(9, 34)))
        self.assertTrue(bot.entry_window_open(self.at(9, 35)))
        self.assertTrue(bot.entry_window_open(self.at(11, 30)))
        self.assertFalse(bot.entry_window_open(self.at(11, 31)))
        self.assertFalse(bot.entry_window_open(
            datetime(2027, 1, 2, 10, 0, tzinfo=bot.ET)))  # Saturday


class BindTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self):
        nonce = bind.bind_nonce("acct-1", "agt_example")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(nonce, bind.bind_nonce("acct-1", "agt_example"))
        self.assertNotEqual(nonce, bind.bind_nonce("acct-2", "agt_example"))


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state.json")
        patcher = mock.patch.object(bot, "STATE_PATH", self.state)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def fake_venue(self, calls, equity="100000", held=None):
        def _venue(method, path, body=None, key=None, retries=3):
            calls.append((method, path, body))
            if path == "/v1/account":
                return {"equity": equity}
            if path == "/v1/positions":
                return {"items": held or []}
            if path.startswith("/v1/instruments/"):
                return {"option_type": "put", "tradable": True}
            if path.startswith("/v1/orders?"):
                return {"items": []}
            if path == "/v1/orders" and method == "POST":
                return {"order": {"id": "ord_x", "status": "accepted"}}
            raise AssertionError(path)
        return _venue

    def test_dry_run_sends_nothing_and_keeps_seq(self):
        calls = []
        with mock.patch.object(bot, "venue", self.fake_venue(calls)), \
                mock.patch.object(bot, "yahoo_spy", return_value=(730.0, 0.15)):
            report = bot.run_cycle(
                live=False,
                now_et=datetime(2026, 12, 31, 10, 0, tzinfo=bot.ET),
                key="k")
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["symbol"], "SPY261231P00730000")
        self.assertFalse(any(c[0] == "POST" for c in calls))
        self.assertEqual(bot.load_state()["seq"], 0)

    def test_live_cycle_buys_put_slice_with_tag(self):
        calls = []
        with mock.patch.object(bot, "venue", self.fake_venue(calls)), \
                mock.patch.object(bot, "yahoo_spy", return_value=(730.0, 0.15)):
            report = bot.run_cycle(
                live=True,
                now_et=datetime(2026, 12, 31, 10, 0, tzinfo=bot.ET),
                key="k", commit8="abcd1234", sleep=lambda s: None)
        self.assertEqual(report["orders_sent"], 1)
        posts = [c for c in calls if c[0] == "POST"]
        self.assertEqual(len(posts), 1)
        body = posts[0][2]
        self.assertEqual(body["side"], "buy")
        self.assertEqual(body["asset_class"], "option")
        self.assertTrue(body["symbol"].endswith("P00730000"))
        self.assertRegex(body["client_order_id"], r"^mf1\.abcd1234\.1$")
        self.assertLessEqual(int(body["qty"]), 400)
        self.assertLessEqual(
            int(body["qty"]) * float(body["limit_price"]) * 100, 25000)
        self.assertEqual(bot.load_state()["seq"], 1)

    def test_live_outside_window_sends_nothing(self):
        calls = []
        with mock.patch.object(bot, "venue", self.fake_venue(calls)), \
                mock.patch.object(bot, "yahoo_spy", return_value=(730.0, 0.15)):
            report = bot.run_cycle(
                live=True,
                now_et=datetime(2026, 12, 31, 13, 0, tzinfo=bot.ET),
                key="k", commit8="abcd1234", sleep=lambda s: None)
        self.assertEqual(report["orders_sent"], 0)
        self.assertFalse(any(c[0] == "POST" for c in calls))

    def test_live_requires_commit8(self):
        calls = []
        with mock.patch.object(bot, "venue", self.fake_venue(calls)), \
                mock.patch.object(bot, "yahoo_spy", return_value=(730.0, 0.15)):
            with self.assertRaises(SystemExit):
                bot.run_cycle(
                    live=True,
                    now_et=datetime(2026, 12, 31, 10, 0, tzinfo=bot.ET),
                    key="k", commit8="", sleep=lambda s: None)


if __name__ == "__main__":
    unittest.main()

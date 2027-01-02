import json
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from recipe_loader import CONTRACT_KEYS, load, missing_path, run_args, run_cli

recipe = load("volume-delta")

START = datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc)


def bar(i, **kw):
    """One invented 5-minute bar in the form query_candles (bars) serves, ESH27."""
    volume = 100 + 10 * i
    bid = volume // 4
    ask = volume - bid
    row = {"timestamp": (START + timedelta(minutes=5 * i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "symbol": "ESH27", "interval": "5m", "open": 6900.0, "high": 6902.0,
           "low": 6899.0, "close": 6901.0, "volume": volume, "bid_volume": bid,
           "ask_volume": ask, "delta": ask - bid, "vwap": 6900.5, "complete": True,
           "source_contract": "ESH27"}
    row.update(kw)
    return row


BARS = [bar(i) for i in range(12)]

# Recorded served bars, ESH27 2026-12-28 01:00Z hour (read 2026-12-28T03:59Z): the twelve 5m bars
# and the independently served 1h bar of the same hour, fields as served (no source_contract there).
SERVED_5M_0100Z = [
    {"timestamp": "2026-12-28T01:00:00+00:00", "volume": 1717, "bid_volume": 723, "ask_volume": 994, "delta": 271, "vwap": 7477.857309260337},
    {"timestamp": "2026-12-28T01:05:00+00:00", "volume": 936, "bid_volume": 469, "ask_volume": 467, "delta": -2, "vwap": 7477.719551282052},
    {"timestamp": "2026-12-28T01:10:00+00:00", "volume": 1001, "bid_volume": 500, "ask_volume": 501, "delta": 1, "vwap": 7475.428071928072},
    {"timestamp": "2026-12-28T01:15:00+00:00", "volume": 1198, "bid_volume": 656, "ask_volume": 542, "delta": -114, "vwap": 7472.88418196995},
    {"timestamp": "2026-12-28T01:20:00+00:00", "volume": 1016, "bid_volume": 520, "ask_volume": 496, "delta": -24, "vwap": 7470.326771653543},
    {"timestamp": "2026-12-28T01:25:00+00:00", "volume": 1457, "bid_volume": 849, "ask_volume": 608, "delta": -241, "vwap": 7465.977865477008},
    {"timestamp": "2026-12-28T01:30:00+00:00", "volume": 1048, "bid_volume": 557, "ask_volume": 491, "delta": -66, "vwap": 7465.476383587787},
    {"timestamp": "2026-12-28T01:35:00+00:00", "volume": 838, "bid_volume": 481, "ask_volume": 357, "delta": -124, "vwap": 7464.603221957041},
    {"timestamp": "2026-12-28T01:40:00+00:00", "volume": 1047, "bid_volume": 545, "ask_volume": 502, "delta": -43, "vwap": 7468.052053486151},
    {"timestamp": "2026-12-28T01:45:00+00:00", "volume": 927, "bid_volume": 498, "ask_volume": 429, "delta": -69, "vwap": 7466.087108953614},
    {"timestamp": "2026-12-28T01:50:00+00:00", "volume": 637, "bid_volume": 339, "ask_volume": 298, "delta": -41, "vwap": 7465.804945054945},
    {"timestamp": "2026-12-28T01:55:00+00:00", "volume": 1160, "bid_volume": 485, "ask_volume": 675, "delta": 190, "vwap": 7468.185129310345},
]
SERVED_1H_0100Z = {"timestamp": "2026-12-28T01:00:00+00:00", "volume": 12982, "bid_volume": 6622,
                   "ask_volume": 6360, "delta": -262, "vwap": 7470.336581420428}


def hand_sum(rows, field):
    return sum(Decimal(str(row[field])) for row in rows)


class VolumeDeltaTest(unittest.TestCase):
    def totals(self, out):
        return {name: total.get("value") for name, total in out["result"]["totals"].items()}

    def test_hand_sum_over_twelve_bars_newest_first(self):
        out = recipe.compute(list(reversed(BARS)))
        self.assertEqual(set(out), CONTRACT_KEYS)
        self.assertEqual(out["result"]["status"], "ok")
        self.assertEqual(self.totals(out), {field: format(hand_sum(BARS, field).normalize(), "f")
                                            for field in ("volume", "bid_volume", "ask_volume", "delta")})
        self.assertEqual(out["result"]["volume_weighted_price"],
                         {"status": "ok", "value": "6900.500000", "source": "served_vwap", "bars": 12})
        self.assertEqual([row["ts"] for row in out["result"]["per_bar"]],
                         [row["timestamp"] for row in BARS])
        running = Decimal(0)
        for row, served in zip(BARS, out["result"]["per_bar"]):
            running += Decimal(str(row["delta"]))
            self.assertEqual(served["cumulative_delta"], format(running.normalize(), "f"))
        self.assertEqual(recipe.exit_code(out), 0)
        self.assertTrue(out["result"]["roll_verified"])
        self.assertTrue(any("bundled and unbundled" in w for w in out["warnings"]))

    def test_bars_without_any_contract_month_cannot_be_roll_checked(self):
        rows = [dict(row, source_contract=None) for row in BARS[:2]]
        out = recipe.compute(rows)
        self.assertFalse(out["result"]["roll_verified"])
        self.assertFalse(out["result"]["across_roll"])
        self.assertTrue(any("cannot be verified" in w for w in out["warnings"]))
        self.assertEqual(recipe.exit_code(out), 4)

    def test_twelve_served_5m_bars_equal_the_served_1h_bar(self):
        small = recipe.compute(SERVED_5M_0100Z)["result"]
        big = recipe.compute([SERVED_1H_0100Z])["result"]
        self.assertEqual({k: v["value"] for k, v in small["totals"].items()},
                         {k: v["value"] for k, v in big["totals"].items()})
        self.assertEqual({k: small["totals"][k]["value"] for k in small["totals"]},
                         {"volume": "12982", "bid_volume": "6622", "ask_volume": "6360", "delta": "-262"})
        self.assertEqual(small["volume_weighted_price"]["value"], "7470.336581")
        self.assertEqual(big["volume_weighted_price"]["value"], "7470.336581")

    def test_last_n_and_time_range_select_the_same_way(self):
        by_n = recipe.compute({"rows": BARS, "n": 3})
        self.assertEqual(self.totals(by_n)["volume"], format(hand_sum(BARS[-3:], "volume").normalize(), "f"))
        self.assertEqual(by_n["result"]["from"], BARS[-3]["timestamp"])
        by_range = recipe.compute({"rows": BARS, "start": "2026-12-28T15:00:00Z",
                                   "end": "2026-12-28T15:15:00Z"})
        self.assertEqual([row["ts"] for row in by_range["result"]["per_bar"]],
                         [BARS[6]["timestamp"], BARS[7]["timestamp"], BARS[8]["timestamp"]])
        self.assertEqual(self.totals(by_range)["delta"],
                         format(hand_sum(BARS[6:9], "delta").normalize(), "f"))

    def test_a_typical_price_stand_in_is_named_as_such(self):
        rows = [dict(row, vwap=None) for row in BARS[:2]]
        out = recipe.compute(rows)
        price = out["result"]["volume_weighted_price"]
        self.assertEqual(price["source"], "typical_price")
        typical = (Decimal("6902.0") + Decimal("6899.0") + Decimal("6901.0")) / 3
        self.assertEqual(price["value"], format(typical.quantize(Decimal("0.000001")), "f"))

    def test_the_forming_bar_is_excluded_and_said_so(self):
        rows = BARS + [bar(12, complete=False)]
        out = recipe.compute(rows)
        self.assertEqual(out["excluded"], [{"index": 12, "reason": "bar_not_complete",
                                            "ts": "2026-12-28T15:30:00Z"}])
        self.assertEqual(self.totals(out)["volume"], format(hand_sum(BARS, "volume").normalize(), "f"))
        self.assertTrue(any("forming bar is excluded" in w for w in out["warnings"]))
        self.assertEqual(recipe.exit_code(out), 4)
        # With as_of and a known interval the last bar counts as forming on its own.
        # The forming bar sits outside this range, so the range answer is whole.
        by_range = recipe.compute({"rows": rows, "start": "2026-12-28T14:30:00Z",
                                   "end": "2026-12-28T15:30:00Z"})
        self.assertEqual((by_range["result"]["bars"], by_range["excluded"], recipe.exit_code(by_range)),
                         (12, [], 0))
        by_clock = recipe.compute({"rows": BARS, "interval": "5m", "as_of": "2026-12-28T15:27:00Z"})
        self.assertEqual(by_clock["result"]["bars"], 11)
        self.assertEqual(by_clock["excluded"][0]["reason"], "bar_not_complete")

    def test_readiness_forming_counts_even_when_complete_is_true(self):
        # As served live: the last bar carries readiness forming, a bucket_end and complete true.
        rows = BARS + [bar(12, readiness="forming", bucket_end="2026-12-28T15:35:00+00:00")]
        out = recipe.compute(rows)
        self.assertEqual(out["result"]["bars"], 12)
        self.assertEqual(out["excluded"][0]["reason"], "bar_not_complete")
        kept = recipe.compute({"rows": rows, "include_forming": True})
        self.assertTrue(kept["result"]["includes_forming_bar"])
        self.assertEqual(self.totals(kept)["volume"],
                         format(hand_sum(BARS + [rows[-1]], "volume").normalize(), "f"))
        self.assertTrue(any("forming bar is included" in w for w in kept["warnings"]))
        self.assertEqual(recipe.exit_code(kept), 4)

    def test_a_served_envelope_is_accepted_as_one_page(self):
        envelope = {"meta": {"page": {"returned": 12, "total": None, "next_cursor": None}},
                    "data": {"operation": "bars", "symbol": "ESH27", "interval": "5m",
                             "continuation": None, "items": list(reversed(BARS))}}
        out = recipe.compute(envelope)
        self.assertEqual((out["result"]["symbol"], out["result"]["interval"], out["result"]["bars"]),
                         ("ESH27", "5m", 12))
        self.assertEqual(self.totals(out)["volume"], "1860")
        open_page = {"meta": {"page": {"next_cursor": "abc"}}, "data": envelope["data"]}
        paged = recipe.compute(open_page)
        self.assertTrue(any("cursor remains" in w for w in paged["warnings"]))

    def test_a_continuous_envelope_has_no_bid_or_ask_total_but_keeps_delta(self):
        items = [dict(row, symbol=None, bid_volume=None, ask_volume=None, vwap=None,
                      source_contract="HGH27") for row in BARS[:2]]
        envelope = {"meta": {"page": {"next_cursor": None}},
                    "data": {"symbol": "HGc1", "interval": "5m",
                             "continuation": {"symbol": "HG_1", "active_contract": "HGH27"},
                             "items": items}}
        out = recipe.compute(envelope)
        self.assertEqual((out["result"]["contract"], out["result"]["continuous"]), ("HGH27", True))
        self.assertEqual(out["result"]["totals"]["bid_volume"]["status"], "not available")
        self.assertEqual(out["result"]["totals"]["delta"]["value"], "106")
        self.assertEqual(out["result"]["volume_weighted_price"]["source"], "typical_price")

    def test_missing_bid_and_ask_volume_is_not_zero_filled(self):
        rows = [dict(row, bid_volume=None, ask_volume=None, delta=None) for row in BARS[:3]]
        out = recipe.compute(rows)
        self.assertEqual(out["result"]["totals"]["volume"]["value"], "330")
        for field in ("bid_volume", "ask_volume", "delta"):
            total = out["result"]["totals"][field]
            self.assertEqual((total["status"], total["missing_bars"]), ("not available", 3))
        self.assertEqual([row["cumulative_delta"] for row in out["result"]["per_bar"]], [None] * 3)
        self.assertEqual(recipe.exit_code(out), 4)

    def test_a_gap_in_delta_ends_the_cumulative_run(self):
        rows = BARS[:4]
        rows[2] = dict(rows[2], delta=None)
        out = recipe.compute(rows)
        self.assertEqual([row["cumulative_delta"] for row in out["result"]["per_bar"]],
                         ["50", "106", None, None])
        self.assertEqual(out["result"]["totals"]["delta"]["status"], "not available")

    def test_a_continuous_symbol_resolves_via_live_contract(self):
        rows = [dict(row, symbol=None, bid_volume=None, ask_volume=None, delta=None) for row in BARS[:2]]
        out = recipe.compute({"pages": [{"rows": rows, "symbol": "ESc1",
                                         "freshness": {"live_contract": "ESH27"}}]})
        self.assertEqual((out["result"]["symbol"], out["result"]["contract"], out["result"]["continuous"]),
                         ("ESc1", "ESH27", True))
        self.assertTrue(any("continuous" in w and "ESH27" in w for w in out["warnings"]))
        bare = recipe.compute([dict(row, symbol="ESc1", bid_volume=None, ask_volume=None, delta=None)
                               for row in BARS[:2]])
        self.assertTrue(any("do not exist for continuous bars" in w for w in bare["warnings"]))

    def test_cursor_pages_merge_and_an_open_cursor_is_said_so(self):
        page1 = {"rows": list(reversed(BARS[:7])), "next_cursor": "abc", "has_more": True}
        page2 = {"rows": BARS[6:], "next_cursor": "def", "has_more": True}
        out = recipe.compute({"pages": [page1, page2]})
        self.assertEqual(out["result"]["bars"], 12)
        self.assertEqual(self.totals(out)["volume"], format(hand_sum(BARS, "volume").normalize(), "f"))
        self.assertTrue(any("identical duplicate" in w for w in out["warnings"]))
        self.assertTrue(any("cursor remains" in w for w in out["warnings"]))

    def test_a_roll_is_broken_out_not_hidden(self):
        rows = BARS[:2] + [dict(row, source_contract="ESM27") for row in BARS[2:4]]
        out = recipe.compute(rows)
        self.assertTrue(out["result"]["across_roll"])
        self.assertEqual(sorted(out["result"]["contract_totals"]), ["ESH27", "ESM27"])
        self.assertEqual(out["result"]["contract_totals"]["ESH27"]["volume"]["value"], "210")
        self.assertTrue(any("across a roll" in w for w in out["warnings"]))

    def test_conflicting_duplicates_and_bad_rows_are_excluded(self):
        rows = BARS[:2] + [dict(BARS[0], delta=999), {"timestamp": "soon"}, dict(BARS[1], volume=-1), "x"]
        out = recipe.compute(rows)
        reasons = [(e["index"], e["reason"]) for e in out["excluded"]]
        self.assertEqual(reasons, [(0, "conflicting_duplicate"), (2, "conflicting_duplicate"),
                                   (3, "invalid_timestamp"), (4, "invalid_volume"), (5, "malformed_row")])
        self.assertEqual((out["result"]["status"], out["result"]["bars"]), ("ok", 1))
        self.assertEqual(out["result"]["totals"]["volume"]["value"], "110")
        self.assertEqual(recipe.exit_code(out), 4)

    def test_bad_selection_is_invalid_input(self):
        for payload in ({"rows": BARS, "n": 0}, {"rows": BARS, "start": "2026-12-28T16:00:00Z",
                                                  "end": "2026-12-28T15:00:00Z"}, 7, {"pages": []}):
            with self.assertRaises(recipe.InputError):
                recipe.compute(payload)

    def test_a_mixed_roll_with_an_unreported_contract_is_reported_not_crashed(self):
        rows = BARS[:2] + [dict(BARS[2], source_contract=None), dict(BARS[3], source_contract="ESM27")]
        out = recipe.compute(rows)
        self.assertEqual(sorted(out["result"]["contract_totals"]), ["ESH27", "ESM27", "not reported"])
        self.assertEqual(out["result"]["contract_totals"]["not reported"]["volume"]["value"], "120")
        self.assertTrue(any("cannot be verified" in w for w in out["warnings"]))
        self.assertEqual(recipe.exit_code(out), 4)

    def test_n_larger_than_the_bars_is_short_and_not_clean(self):
        out = recipe.compute({"rows": BARS[:5], "n": 12})
        self.assertEqual(out["result"]["short_of_n"], {"asked": 12, "found": 5})
        self.assertTrue(any("asked for 12 bars, found 5" in w for w in out["warnings"]))
        self.assertEqual(recipe.exit_code(out), 4)

    def test_a_mixed_vwap_selection_uses_one_method_for_every_bar(self):
        out = recipe.compute([dict(BARS[0], vwap=None), BARS[1]])
        price = out["result"]["volume_weighted_price"]
        self.assertEqual((price["source"], price["value"]), ("typical_price", "6900.666667"))

    def test_a_missing_volume_stays_in_the_window_and_the_total_is_not_available(self):
        rows = [dict(BARS[0]), dict(BARS[1], volume=None), dict(BARS[2])]
        out = recipe.compute({"rows": rows, "n": 2})
        self.assertEqual([row["ts"] for row in out["result"]["per_bar"]],
                         [BARS[1]["timestamp"], BARS[2]["timestamp"]])
        self.assertEqual(out["result"]["totals"]["volume"]["status"], "not available")
        self.assertEqual(out["result"]["volume_weighted_price"]["status"], "not available")
        self.assertEqual(out["excluded"], [])
        self.assertTrue(any("volume is missing on 1 of 2" in w for w in out["warnings"]))
        self.assertEqual(recipe.exit_code(out), 4)

    def test_a_provisional_bar_is_kept_and_flagged(self):
        out = recipe.compute(BARS + [bar(12, readiness="provisional")])
        self.assertEqual(out["result"]["bars"], 13)
        self.assertTrue(out["result"]["includes_provisional_bar"])
        self.assertTrue(any("provisional bars are included" in w for w in out["warnings"]))
        self.assertEqual(recipe.exit_code(out), 4)

    def test_continuous_bars_are_said_to_be_back_adjusted(self):
        out = recipe.compute([dict(row, symbol="ESc1") for row in BARS[:2]])
        self.assertTrue(any("back-adjusted" in w for w in out["warnings"]))

    def test_the_bundled_warning_is_for_intraday_bars_only(self):
        daily = recipe.compute({"rows": [dict(row, interval="1d") for row in BARS[:2]], "interval": "1d"})
        self.assertFalse(any("bundled" in w for w in daily["warnings"]))
        intraday = recipe.compute({"rows": BARS[:2], "interval": "5m"})
        self.assertTrue(any("bundled" in w for w in intraday["warnings"]))

    def test_as_of_takes_the_interval_from_the_rows_or_is_refused(self):
        out = recipe.compute({"rows": BARS, "as_of": "2026-12-28T15:27:00Z"})
        self.assertEqual(out["result"]["bars"], 11)
        self.assertEqual(out["excluded"][0]["reason"], "bar_not_complete")
        with self.assertRaises(recipe.InputError):
            recipe.compute({"rows": [BARS[0], dict(BARS[1], interval="1h")], "as_of": "2026-12-28T15:27:00Z"})

    def test_cli(self):
        done = run_cli("volume-delta", list(reversed(BARS)))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(json.loads(done.stdout)["result"]["totals"]["volume"]["value"], "1860")
        self.assertEqual(run_cli("volume-delta", {"rows": BARS, "n": 12}).returncode, 0)
        self.assertEqual(run_cli("volume-delta", [dict(BARS[0], bid_volume=None)]).returncode, 4)
        for bad in (7, {"pages": []}):
            self.assertEqual(run_cli("volume-delta", bad).returncode, 2)
        self.assertEqual(run_cli("volume-delta", raw="{").returncode, 2)
        self.assertEqual(run_args("volume-delta", ["--offline", "--input", missing_path()]).returncode, 2)


if __name__ == "__main__":
    unittest.main()

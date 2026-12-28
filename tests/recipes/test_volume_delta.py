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
        self.assertTrue(any("bundled and unbundled" in w for w in out["warnings"]))

    def test_twelve_5m_bars_equal_the_1h_bar_of_the_same_hour(self):
        hour = dict(BARS[0], timestamp=START.strftime("%Y-%m-%dT%H:%M:%SZ"), interval="1h",
                    volume=int(hand_sum(BARS, "volume")), bid_volume=int(hand_sum(BARS, "bid_volume")),
                    ask_volume=int(hand_sum(BARS, "ask_volume")), delta=int(hand_sum(BARS, "delta")))
        small = recipe.compute({"rows": BARS, "symbol": "ESH27", "interval": "5m"})["result"]["totals"]
        big = recipe.compute([hour])["result"]["totals"]
        self.assertEqual({k: v["value"] for k, v in small.items()}, {k: v["value"] for k, v in big.items()})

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

#!/usr/bin/env python3
"""Volume and delta summed over bars, offline.

    total volume, volume traded at bid, volume traded at ask and delta are plain sums
    of the served bar fields over the selected bars; cumulative delta adds each bar's
    delta in time order; the volume-weighted price weights each bar's price by volume

Pure and stdlib only: no network, no credentials, no reads other than --input.
    python3 recipe.py --offline --input bars.json
Exit codes: 0 ok, 2 invalid input, 4 insufficient or partial evidence.
Input: bars exactly as query_candles (bars operation) serves them, newest first or
in any order, in one of these shapes:
    [{"timestamp": "2026-12-28T02:35:00Z", "open": 6900.0, "high": 6902.0,
      "low": 6899.0, "close": 6901.0, "volume": 1200, "bid_volume": 500,
      "ask_volume": 700, "delta": 200, "vwap": 6900.5, "readiness": "ready",
      "source_contract": "ESH27"}, ...]
    {"rows": [...], "symbol": "ESH27", "interval": "5m", "n": 12}
    {"rows": [...], "symbol": "ESH27", "interval": "5m",
     "start": "2026-12-28T14:30:00Z", "end": "2026-12-28T15:30:00Z"}
    one served envelope, {"meta": {"page": {"next_cursor": null}}, "data":
      {"symbol": "ESH27", "interval": "5m", "items": [...]}}
    {"pages": [<envelope>, ...]}   # envelopes of successive cursor pages, in order
Options beside rows/pages: "n" (last N bars), "start"/"end" (bar start in
[start, end), UTC), "as_of" (a bar ending after as_of counts as still forming),
"include_forming" (keep the still-forming bar, flagged), "symbol", "interval" and,
for a continuous symbol, the active contract from "freshness":
{"live_contract": "ESH27"} or an envelope's data.continuation.active_contract.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext

METHOD = "volume_and_delta"
VERSION = "1.0.0"
# Interval lengths in seconds, for telling whether the last bar is still forming.
INTERVAL_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                    "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
READING = ("Totals are plain sums of the served bar fields over the selected bars, so they equal a hand sum of "
           "those bars. Cumulative delta adds each bar's delta in time order. The volume-weighted price weights "
           "each bar's price by its volume.")
PARAMS = {
    "selection": "bar start in [start, end) when start/end are given, else every row; then the last n bars when n is given",
    "totals": "volume, bid_volume, ask_volume and delta summed over the selected bars",
    "cumulative_delta": "running sum of delta in time order; not available from the first bar without delta on",
    "volume_weighted_price": "served vwap weighted by volume when every selected bar has vwap, else the typical "
                             "price (high + low + close) / 3 weighted by volume; rounded to 6 decimal places",
    "forming_bar": "the still-forming bar (readiness forming, or closed/complete false, or its bucket_end "
                   "after as_of) is excluded by default and totals cover closed bars only; with "
                   "include_forming it is kept, flagged in the result with a warning, because its volume "
                   "is partial and growing",
    "provisional_bar": "a bar with readiness provisional stays in the totals and is flagged in the result with "
                       "a warning: late data may still revise it",
    "missing_fields": "a total is not available when its field is missing or invalid on any selected bar; "
                      "nothing is zero-filled",
    "continuous_symbol": "continuous bars are back-adjusted, so their volume-weighted price is not a traded "
                         "price; volume totals are not affected. A c1 symbol has no bid or ask volume in the served bars (null by design, never "
                         "zero); when freshness.live_contract or continuation.active_contract is given it is "
                         "reported as the active contract, and dated bars should be read instead",
    "pages": "envelopes are merged in the order given and identical duplicates dropped; a trailing cursor "
             "means more pages exist than were given",
    "roll": "bars from more than one source_contract are summed only with a per-contract breakdown and a warning",
    "short_selection": "when fewer bars exist than n, the totals cover the bars found, result.short_of_n gives the "
                       "number asked and found, and the exit code is 4",
    "as_of": "needs the bar interval, taken from the options or from the rows; refused when the rows carry no "
             "single known interval",
    "intraday_volume": "intraday volume (engine_bar_sum) mixes bundled and unbundled trades; the warning is given "
                       "for intraday bars only, and daily bars carry none",
}
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
_TS = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)")
_VOLUME_LIMIT = Decimal("1e15")
_PRICE_LIMIT = Decimal("1e12")


class InputError(ValueError):
    """The input cannot be used (exit 2). Never carries row content."""


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc(text):
    match = _TS.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return None
    try:
        return datetime.fromisoformat(match.group(1)).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _num(value, limit):
    if value is None or isinstance(value, bool) or not _NUMBER.fullmatch(str(value)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if abs(number) <= limit else None


def _field(row, *names):
    return next((row[name] for name in names if row.get(name) is not None), None)


def _text(row, *names):
    value = _field(row, *names)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _rows_of(page):
    """The bar list inside one envelope, or the page itself when it is a bare list."""
    if isinstance(page, list):
        return page
    if isinstance(page, dict):
        data = page.get("data")
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data["items"]
        for key in ("rows", "bars", "items", "candles"):
            if isinstance(page.get(key), list):
                return page[key]
        if isinstance(data, list):
            return data
    return None


def _page_meta(page, meta):
    """Symbol, interval, active contract and trailing cursor carried by one envelope."""
    trailing = False
    if not isinstance(page, dict):
        return trailing
    data = page.get("data") if isinstance(page.get("data"), dict) else {}
    for key in ("symbol", "interval"):
        if meta.get(key) is None and page.get(key) is not None:
            meta[key] = page[key]
        if meta.get(key) is None and data.get(key) is not None:
            meta[key] = data[key]
    continuation = data.get("continuation") if isinstance(data.get("continuation"), dict) else {}
    if meta.get("live_contract") is None and continuation.get("active_contract"):
        meta["live_contract"] = continuation["active_contract"]
    if meta.get("live_contract") is None and isinstance(page.get("freshness"), dict):
        meta["live_contract"] = (page["freshness"].get("live_contract")
                                 or page["freshness"].get("active_contract"))
    page_info = page.get("meta", {}).get("page") if isinstance(page.get("meta"), dict) else None
    cursor = page_info.get("next_cursor") if isinstance(page_info, dict) else None
    trailing = bool(cursor or page.get("next_cursor") or (page.get("has_more") and page.get("cursor")))
    return trailing


def _collect(payload):
    """(rows, meta, page_count, trailing_cursor) from any accepted input shape."""
    meta, rows, trailing = {}, [], False
    if isinstance(payload, list):
        return list(payload), meta, 0, False
    if not isinstance(payload, dict):
        raise InputError("input must be a list of bars or an object holding them")
    for key in ("symbol", "interval", "n", "start", "end", "as_of", "include_forming"):
        if payload.get(key) is not None:
            meta[key] = payload[key]
    if isinstance(payload.get("freshness"), dict):
        meta["live_contract"] = (payload["freshness"].get("live_contract")
                                 or meta.get("live_contract")
                                 or payload["freshness"].get("active_contract"))
    pages = payload.get("pages")
    if pages is not None:
        if not isinstance(pages, list) or not pages:
            raise InputError("pages must be a non-empty list of envelopes")
        for page in pages:
            page_rows = _rows_of(page)
            if page_rows is None:
                raise InputError("each page must hold a list of bars")
            rows.extend(page_rows)
            trailing = _page_meta(page, meta)
        return rows, meta, len(pages), trailing
    rows = _rows_of(payload)
    if rows is None:
        raise InputError("input object must hold rows or pages")
    trailing = _page_meta(payload, meta)
    return list(rows), meta, 0, trailing


def _selection(meta):
    """(n, start, end, as_of, include_forming) validated, or InputError."""
    include_forming = meta.get("include_forming", False)
    if not isinstance(include_forming, bool):
        raise InputError("include_forming must be true or false")
    n = meta.get("n", meta.get("limit", meta.get("count")))
    if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n <= 0):
        raise InputError("n must be a positive integer")
    start = _utc(meta["start"]) if meta.get("start") is not None else None
    end = _utc(meta["end"]) if meta.get("end") is not None else None
    if meta.get("start") is not None and start is None or meta.get("end") is not None and end is None:
        raise InputError("start and end must be UTC timestamps")
    if start is not None and end is not None and start >= end:
        raise InputError("start must be before end")
    as_of = _utc(meta["as_of"]) if meta.get("as_of") is not None else None
    if meta.get("as_of") is not None and as_of is None:
        raise InputError("as_of must be a UTC timestamp")
    return n, start, end, as_of, include_forming


def _check(row, index, meta, as_of, duration, include_forming):
    """Return (bar, None) or (None, excluded_entry). A bar is a usable, closed bar."""
    def excluded(reason, ts=None):
        entry = {"index": index, "reason": reason}
        if ts is not None:
            entry["ts"] = _iso(ts)
        return entry

    if not isinstance(row, dict):
        return None, excluded("malformed_row")
    moment = _utc(_field(row, "timestamp", "ts", "time"))
    if moment is None:
        return None, excluded("invalid_timestamp")
    symbol = _text(row, "symbol")
    if meta.get("symbol") is not None and symbol is not None and symbol != meta["symbol"]:
        return None, excluded("symbol_mismatch", moment)
    interval = _text(row, "interval")
    if meta.get("interval") is not None and interval is not None and interval != meta["interval"]:
        return None, excluded("interval_mismatch", moment)
    bucket_end = _utc(_field(row, "bucket_end", "bucketEnd"))
    readiness = row.get("readiness")
    forming = (isinstance(readiness, str) and readiness.lower() == "forming"
               or row.get("closed") is False or row.get("complete") is False
               or (as_of is not None and bucket_end is not None and bucket_end > as_of)
               or (as_of is not None and duration is not None and moment + duration > as_of))
    if forming and not include_forming:
        return None, excluded("bar_not_complete", moment)
    volume = _num(row.get("volume"), _VOLUME_LIMIT)
    if volume is not None and volume < 0:
        return None, excluded("invalid_volume", moment)

    def optional(name, limit, allow_negative):
        value = _num(row.get(name), limit)
        return value if value is not None and (allow_negative or value >= 0) else None

    bar = {
        "index": index, "ts": moment, "symbol": symbol, "interval": interval,
        "volume": volume,
        "bid_volume": optional("bid_volume", _VOLUME_LIMIT, False),
        "ask_volume": optional("ask_volume", _VOLUME_LIMIT, False),
        "delta": optional("delta", _VOLUME_LIMIT, True),
        "vwap": optional("vwap", _PRICE_LIMIT, False),
        "high": optional("high", _PRICE_LIMIT, True),
        "low": optional("low", _PRICE_LIMIT, True),
        "close": optional("close", _PRICE_LIMIT, True),
        "contract": _text(row, "source_contract", "contract"),
        "forming": forming,
        "provisional": isinstance(readiness, str) and readiness.lower() == "provisional",
    }
    return bar, None


def _fmt(value):
    return format(value.normalize() + 0, "f")


def _total(bars, field):
    """Plain sum, or not available when the field is missing on any selected bar."""
    missing = sum(1 for bar in bars if bar[field] is None)
    if missing:
        return {"status": "not available", "reason": "missing_field", "field": field,
                "covered_bars": len(bars) - missing, "missing_bars": missing}
    return {"status": "ok", "value": _fmt(sum(bar[field] for bar in bars)), "bars": len(bars)}


def _subtotals(bars):
    """Per-contract sums, each with the same missing-field rule inside its segment."""
    by_contract = {}
    for bar in bars:
        by_contract.setdefault(bar["contract"], []).append(bar)
    def label(contract):
        return "not reported" if contract is None else contract
    return {label(contract): {field: _total(group, field)
                              for field in ("volume", "bid_volume", "ask_volume", "delta")}
            for contract, group in sorted(by_contract.items(), key=lambda item: label(item[0]))}


def _weighted_price(bars, total_volume):
    """Volume-weighted price from served vwap, else from the typical price."""
    if total_volume is None:
        return {"status": "not available", "reason": "missing_volume"}

    def weighted(price_of, source):
        if total_volume == 0:
            return {"status": "not available", "reason": "zero_volume"}
        value = sum(price_of(bar) * bar["volume"] for bar in bars) / total_volume
        return {"status": "ok", "value": format(value.quantize(Decimal("0.000001")) + 0, "f"),
                "source": source, "bars": len(bars)}

    if all(bar["vwap"] is not None for bar in bars):
        return weighted(lambda bar: bar["vwap"], "served_vwap")
    if all(bar["high"] is not None and bar["low"] is not None and bar["close"] is not None for bar in bars):
        return weighted(lambda bar: (bar["high"] + bar["low"] + bar["close"]) / 3, "typical_price")
    return {"status": "not available", "reason": "missing_price_fields"}


def compute(payload):
    """Bars or an options object in, method/version/params/included/excluded/result/warnings out."""
    rows, meta, page_count, trailing = _collect(payload)
    n, start, end, as_of, include_forming = _selection(meta)
    interval = meta.get("interval") if isinstance(meta.get("interval"), str) else None
    if as_of is not None and interval is None:
        served = {row.get("interval") for row in rows if isinstance(row, dict) and isinstance(row.get("interval"), str)}
        if len(served) != 1:
            raise InputError("as_of needs the bar interval: give interval in the options or in every row")
        interval = served.pop()
    if as_of is not None and interval not in INTERVAL_SECONDS:
        raise InputError("as_of needs a known bar interval (1m to 1d)")
    duration = timedelta(seconds=INTERVAL_SECONDS[interval]) if interval in INTERVAL_SECONDS else None

    excluded, usable = [], []
    for index, row in enumerate(rows):
        bar, entry = _check(row, index, meta, as_of, duration, include_forming)
        if entry is not None:
            excluded.append(entry)
        else:
            usable.append(bar)

    # Identical duplicates (page overlap) are dropped once; conflicting ones lose both bars.
    groups = {}
    for bar in usable:
        groups.setdefault(bar["ts"], []).append(bar)
    duplicates, bars = 0, []
    for moment in sorted(groups):
        group = groups[moment]
        core = {(b["volume"], b["bid_volume"], b["ask_volume"], b["delta"], b["vwap"],
                 b["high"], b["low"], b["close"], b["contract"]) for b in group}
        if len(core) > 1:
            excluded.extend({"index": b["index"], "reason": "conflicting_duplicate", "ts": _iso(moment)}
                            for b in group)
            continue
        duplicates += len(group) - 1
        bars.append(group[0])
    excluded.sort(key=lambda entry: entry["index"])

    if start is not None:
        bars = [b for b in bars if b["ts"] >= start]
    if end is not None:
        bars = [b for b in bars if b["ts"] < end]
    found = len(bars)
    if n is not None:
        bars = bars[-n:] if len(bars) > n else bars

    # Only exclusions inside the selected window make the evidence partial: a forming bar after the
    # requested end, say, is not part of the answer and does not taint it.
    if bars and (start is not None or end is not None or n is not None):
        low = start if start is not None else bars[0]["ts"]
        def _inside(entry):
            moment = _utc(entry["ts"]) if entry.get("ts") else None
            return moment is None or (low <= moment and (end is None or moment < end))
        excluded = [entry for entry in excluded if _inside(entry)]

    warnings = []
    if any(entry["reason"] == "bar_not_complete" for entry in excluded):
        warnings.append("the forming bar is excluded; totals cover closed bars only")
    if any(bar["forming"] for bar in bars):
        warnings.append("the forming bar is included (include_forming); its volume is partial and growing, "
                        "so the totals that cover it will move as it fills in")
    if excluded:
        warnings.append("%d of %d rows excluded; no value was filled in" % (len(excluded), len(rows)))
    if duplicates:
        warnings.append("%d identical duplicate rows dropped (page overlap)" % duplicates)
    if trailing:
        warnings.append("a cursor remains after the last page given; totals cover the pages given only, "
                        "more bars may follow")

    symbols = sorted({b["symbol"] for b in bars if b["symbol"]})
    symbol = meta.get("symbol") if isinstance(meta.get("symbol"), str) else None
    if symbol is None and len(symbols) == 1:
        symbol = symbols[0]
    continuous = bool(symbol) and (symbol.lower().endswith("c1") or symbol.endswith("=F"))
    live_contract = meta.get("live_contract") if isinstance(meta.get("live_contract"), str) else None
    contracts = sorted({b["contract"] for b in bars if b["contract"]})
    contract = live_contract or (contracts[0] if len(contracts) == 1 else None)
    across_roll = len(contracts) > 1
    if continuous and live_contract:
        warnings.append("%s is a continuous symbol; freshness.live_contract names %s as the active contract. "
                        "Bid and ask volume exist on the dated contract's bars, not on continuous bars"
                        % (symbol, live_contract))
    elif continuous:
        warnings.append("%s is a continuous symbol; bid and ask volume do not exist for continuous bars, "
                        "so those totals are not available. Read the dated contract instead" % symbol)
    if across_roll:
        warnings.append("the selected bars span more than one contract (%s), across a roll; the totals sum "
                        "across the roll, with a per-contract breakdown in result.contract_totals"
                        % ", ".join(contracts))
    if bars and any(b["contract"] is None for b in bars):
        warnings.append("the contract month is not reported for every bar; whether the selection crosses a "
                        "roll cannot be verified")

    effective = interval or (bars[0]["interval"] if bars and len({b["interval"] for b in bars}) == 1 else None)
    if effective != "1d":
        warnings.append("intraday volume (engine_bar_sum) mixes bundled and unbundled trades; bid, ask and delta "
                        "splits carry that mix")
    if continuous:
        warnings.append("continuous bars are back-adjusted; the volume-weighted price is not a traded price, and "
                        "volume totals are not affected")
    if any(bar["provisional"] for bar in bars):
        warnings.append("provisional bars are included: late data may still revise them, so the totals that "
                        "cover them may move")
    if n is not None and found < n:
        warnings.append("asked for %d bars, found %d; totals cover the %d found" % (n, found, found))

    if not bars:
        result = {"status": "not available", "reason": "no_bars_selected", "symbol": symbol,
                  "contract": contract, "continuous": continuous, "bars": 0}
        result["reading"] = READING
        return {"method": METHOD, "version": VERSION, "params": dict(PARAMS), "included": [],
                "excluded": excluded, "result": result, "warnings": warnings}

    with localcontext() as ctx:
        ctx.prec = 28
        totals = {field: _total(bars, field) for field in ("volume", "bid_volume", "ask_volume", "delta")}
        total_volume = None if any(b["volume"] is None for b in bars) else sum(b["volume"] for b in bars)
        cumulative, broken, cumulative_rows = Decimal(0), False, []
        for bar in bars:
            if bar["delta"] is None:
                broken = True
            elif not broken:
                cumulative += bar["delta"]
            cumulative_rows.append({
                "ts": _iso(bar["ts"]), "volume": None if bar["volume"] is None else _fmt(bar["volume"]),
                "bid_volume": None if bar["bid_volume"] is None else _fmt(bar["bid_volume"]),
                "ask_volume": None if bar["ask_volume"] is None else _fmt(bar["ask_volume"]),
                "delta": None if bar["delta"] is None else _fmt(bar["delta"]),
                "cumulative_delta": None if broken else _fmt(cumulative)})
        result = {
            "status": "ok", "symbol": symbol, "symbols": symbols, "contract": contract,
            "contracts": contracts, "continuous": continuous,
            "interval": interval or (bars[0]["interval"] if len({b["interval"] for b in bars}) == 1 else None),
            "bars": len(bars),
            "from": _iso(bars[0]["ts"]), "to": _iso(bars[-1]["ts"]),
            "selection": {"n": n, "start": None if start is None else _iso(start),
                          "end": None if end is None else _iso(end)},
            "totals": totals,
            "volume_weighted_price": _weighted_price(bars, total_volume),
            "across_roll": across_roll,
            "roll_verified": all(bar["contract"] is not None for bar in bars),
            "includes_forming_bar": any(bar["forming"] for bar in bars),
            "includes_provisional_bar": any(bar["provisional"] for bar in bars),
            "short_of_n": {"asked": n, "found": found} if n is not None and found < n else None,
            "per_bar": cumulative_rows,
        }
        if across_roll:
            result["contract_totals"] = _subtotals(bars)
    for field in ("volume", "bid_volume", "ask_volume", "delta"):
        if totals[field]["status"] != "ok":
            warnings.append("%s is missing on %d of %d selected bars; its total is not available, not zero"
                            % (field, totals[field]["missing_bars"], len(bars)))
    result["reading"] = READING
    return {"method": METHOD, "version": VERSION, "params": dict(PARAMS),
            "included": [_iso(b["ts"]) for b in bars], "excluded": excluded,
            "result": result, "warnings": warnings}


def exit_code(output):
    """0 when every total and the volume-weighted price are available and nothing was excluded, else 4."""
    result = output["result"]
    if result["status"] != "ok":
        return 4
    whole = all(total["status"] == "ok" for total in result["totals"].values())
    clean = (whole and result["volume_weighted_price"]["status"] == "ok" and not output["excluded"]
             and result.get("roll_verified") and not result.get("includes_forming_bar")
             and not result.get("includes_provisional_bar") and result.get("short_of_n") is None)
    return 0 if clean else 4


def main(argv=None):
    parser = argparse.ArgumentParser(description="Volume and delta summed over bars, offline.")
    parser.add_argument("--offline", action="store_true", required=True,
                        help="compute on --input only; no login, no network")
    parser.add_argument("--input", required=True,
                        help="JSON file: a list of bars, {\"rows\": [...], ...}, or {\"pages\": [...]}")
    args = parser.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as handle:
            data = json.load(handle, parse_float=Decimal)
        output = compute(data)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        bad = isinstance(error, (InputError, json.JSONDecodeError, ArithmeticError, RecursionError))
        print("error: %s" % ("invalid input" if bad else "cannot read input"), file=sys.stderr)
        return 2
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return exit_code(output)


if __name__ == "__main__":
    sys.exit(main())

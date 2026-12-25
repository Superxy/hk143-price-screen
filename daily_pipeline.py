"""Run one explicit HK session; publish only after all output gates pass."""
import argparse
import csv
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo

def require(ok, message):
    if not ok:
        raise ValueError(message)

def validate(root, target):
    def read(name):
        return json.loads((root / "data" / name).read_text(encoding="utf-8"))
    l, s, r = [read(n) for n in ("latest.json", "entry_signals.json", "risk_manager.json")]
    m = l["meta"]
    require(m["target_session_hkt"] == s["meta"]["target_session"] == r["meta"]["target_session"] == target, "target session mismatch")
    require(m["total"] == m["fresh_count"] == len(l["stocks"]) == 143, "incomplete universe")
    require(m["stale_count"] == m["missing_count"] == 0, "stale/missing prices")
    require(m["history_gap_stocks"] == 0 and m["history_gap_count"] == 0, "historical data gaps remain after full-universe audit")
    market_calendar_path = root / "data" / "market_calendar.csv"
    stock_status_path = root / "data" / "stock_session_status.csv"
    require(market_calendar_path.exists() and stock_status_path.exists(), "session status ledgers missing")
    with market_calendar_path.open("r", encoding="utf-8-sig", newline="") as f:
        market_rows = list(csv.DictReader(f))
    with stock_status_path.open("r", encoding="utf-8-sig", newline="") as f:
        status_rows = list(csv.DictReader(f))
    require(bool(market_rows) and any(x["status"] == "MARKET_CLOSED" for x in market_rows), "market calendar incomplete")
    require(bool(status_rows), "stock session status ledger empty")
    require({x["status"] for x in status_rows}.issubset({"NORMAL", "SUSPENDED", "DATA_MISSING"}), "unknown stock session status")
    require(not any(x["status"] == "DATA_MISSING" for x in status_rows), "unresolved DATA_MISSING sessions remain")
    require({x["code"] for x in status_rows} == {x["code"] for x in l["stocks"]}, "stock status universe mismatch")
    require(len({x["code"] for x in l["stocks"]}) == 143, "duplicate universe")
    require(all(x["latest_date"] == target and x["data_status"] == "fresh" for x in l["stocks"]), "stock date mismatch")
    c = l["ranked_candidates"]
    groups = l["double_low_candidates"] + l["current_year_only_candidates"] + l["previous_year_only_candidates"]
    require(c == groups and len(c) == m["candidate_count"], "candidate groups mismatch")
    require([x["rank"] for x in c] == list(range(1, len(c)+1)), "invalid ranks")
    require(len({x["code"] for x in c}) == len(c), "duplicate candidates")
    require(all(x["screen_eligible"] and x["latest_date"] == target for x in c), "ineligible candidate")
    pairs = lambda rows: [(x["code"], x["rank"]) for x in rows]
    require(pairs(c) == pairs(s["candidates"]), "signal candidate mismatch")
    require(s["meta"]["candidate_count"] == s["meta"]["analyzed_count"] == len(c) and s["meta"]["insufficient_count"] == 0, "signal history insufficient")
    subset = [x for x in s["candidates"] if x["signals"]["two_b"] or x["signals"]["retest"]]
    require(pairs(subset) == pairs(r["assessments"]), "risk subset mismatch")
    require(r["meta"]["signal_candidates"] == r["meta"]["evaluated_count"] == len(subset) and r["meta"]["invalid_count"] == 0, "risk coverage mismatch")
    require(all(x["target_session"] == target for x in r["assessments"]), "risk date mismatch")
    latest = root / "data/ths/blockstockV3.xml"
    dated = root / "data/ths/history" / (target + "_blockstockV3.xml")
    require(latest.read_bytes() == dated.read_bytes(), "XML versions differ")
    blocks = [b for b in ET.parse(dated).getroot().findall("Block") if b.get("id") == "35"]
    require(len(blocks) == 1 and blocks[0].get("name") == "港股低价自选", "XML group mismatch")
    actual = [(x.get("market"), x.get("code")) for x in blocks[0].findall("security")]
    expected = [("UHKM", "HK" + str(int(x["code"])).zfill(4)) for x in c]
    require(actual == expected, "XML order/count mismatch")
    # Historic gaps outside eligible candidates remain explicitly reported, not silently certified.
    print("VERIFIED target=" + target + " candidates=" + str(len(c)))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--asof", default="")
    p.add_argument("--check-only", action="store_true")
    args = p.parse_args()
    from cloud_run import expected_session, hk_calendar
    cal = hk_calendar()
    newest = expected_session(datetime.now(ZoneInfo("Asia/Hong_Kong")), cal)
    target = date.fromisoformat(args.asof) if args.asof else newest
    require(target <= newest, "requested session not yet available under 18:00 cutoff")
    import pandas as pd
    require(cal.is_session(pd.Timestamp(target)), "not an HK trading session")
    target = target.isoformat()
    root = Path(__file__).resolve().parent
    if args.check_only:
        validate(root, target)
        return
    # The date is frozen once and explicitly passed through every attempt.
    for attempt in range(1, 3):
        try:
            for command in [
                ["cloud_run.py", "--output", ".", "--asof", target, "--delay", "2.0", "--attempts", "2", "--secondary-attempts", "1", "--source-timeout", "20", "--stock-timeout", "75"],
                ["entry_signals.py", "--output", "."],
                ["risk_manager.py", "--output", "."],
                ["ths_watchlist_sync.py", "--output", "."]]:
                subprocess.run([sys.executable] + command, cwd=root, check=True)
            validate(root, target)
            return
        except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
            print(f"Attempt {attempt}/2 failed for {target}: {exc}", file=sys.stderr)
            if attempt == 2:
                raise

if __name__ == "__main__":
    main()

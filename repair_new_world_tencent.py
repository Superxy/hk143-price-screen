from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

from cloud_run import (
    KNOWN_SUSPENSION_DATES,
    HKT,
    expected_session,
    find_history_gaps,
    hk_calendar,
    read_history,
)

ROOT = Path(__file__).resolve().parent
CODE = "00017"
HALT_DATE = date(2026, 11, 13)
URLS = (
    "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get",
    "https://ifzq.gtimg.cn/appstock/app/hkfqkline/get",
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
)


def tencent_rows_for_date(day: date) -> list:
    symbol = f"hk{CODE}"
    errors = []
    for url in URLS:
        try:
            response = requests.get(
                url,
                params={"param": f"{symbol},day,{day.isoformat()},{day.isoformat()},20,"},
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://finance.qq.com/",
                },
                timeout=20,
            )
            response.raise_for_status()
            payload = response.json()
            block = (payload.get("data") or {}).get(symbol) or {}
            rows = block.get("day") or block.get("qfqday") or []
            exact = [row for row in rows if len(row) >= 6 and str(row[0])[:10] == day.isoformat()]
            print(f"[TENCENT] host={url.split('/')[2]} returned={len(rows)} exact_date_rows={len(exact)}")
            return exact
        except Exception as exc:
            errors.append(f"{url}: {type(exc).__name__}: {exc}")
            print(f"[TENCENT] FAIL {errors[-1]}")
    raise RuntimeError("Tencent endpoints all failed: " + " | ".join(errors))


def main() -> None:
    calendar = hk_calendar()
    latest_session = expected_session(datetime.now(HKT), calendar)
    if HALT_DATE.isoformat() not in KNOWN_SUSPENSION_DATES.get(CODE, set()):
        raise RuntimeError("00017 halt date is not registered in cloud_run.py")

    # Tencent is queried for the exact HKEX-confirmed halt date. No fabricated
    # zero-volume bar is ever inserted for a day when the security was halted.
    rows = tencent_rows_for_date(HALT_DATE)
    if rows:
        raise RuntimeError(
            f"Tencent unexpectedly returned an OHLC bar for HKEX halt date {HALT_DATE}: {rows}"
        )

    history = read_history(ROOT, CODE, latest_session)
    gaps = find_history_gaps(history, latest_session, calendar, CODE)
    unresolved = [g for g in gaps if g != HALT_DATE.isoformat()]
    if unresolved:
        raise RuntimeError(f"00017 has unresolved real history gaps: {unresolved}")

    print(
        f"[VERIFIED] 00017 New World Development | "
        f"HKEX halt={HALT_DATE} | Tencent exact-date rows=0 | "
        f"latest_csv_date={history['date'].iloc[-1] if not history.empty else 'NONE'} | "
        f"remaining_real_gaps={len(unresolved)}"
    )


if __name__ == "__main__":
    main()

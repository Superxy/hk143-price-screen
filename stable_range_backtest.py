#!/usr/bin/env python3
"""HK143 Stable Range V1.1: compare the latest two calendar trading weeks."""
from __future__ import annotations
import argparse, json
from pathlib import Path
from datetime import datetime, timedelta
import pandas as pd

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"data"
OUT=DATA/"stable_range"
EXPECTED_UNIVERSE=143
MIN_WEEK_VOL=0.04
MAX_WEEK_VOL=0.08
HIGH_STABLE=0.015
A_LOW_STABLE=0.015
B_LOW_MIN=0.005
B_LOW_MAX=0.03
ZONE=0.30

def load_stock(code):
    frames=[]
    for year in (2025,2026,2027):
        p=DATA/str(year)/f"{code}_{year}.csv"
        if p.exists():
            d=pd.read_csv(p,encoding="utf-8-sig")
            if {"date","open","high","low","close"}.issubset(d.columns):
                frames.append(d[["date","open","high","low","close"]])
    if not frames: return None
    d=pd.concat(frames,ignore_index=True).drop_duplicates("date")
    d["date"]=pd.to_datetime(d["date"],errors="coerce")
    for c in ("open","high","low","close"): d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna().sort_values("date")
    d=d[(d.open>0)&(d.high>0)&(d.low>0)&(d.close>0)&(d.high>=d.low)]
    return d.reset_index(drop=True) if len(d) else None

def week_bounds(target):
    t=pd.Timestamp(target).normalize()
    monday=t-pd.Timedelta(days=t.weekday())
    friday=monday+pd.Timedelta(days=4)
    prev_monday=monday-pd.Timedelta(days=7)
    prev_friday=monday-pd.Timedelta(days=3)
    return prev_monday,prev_friday,monday,friday

def aggregate_week(d,start,end):
    x=d[(d.date>=start)&(d.date<=end)]
    if x.empty: return None
    hi=float(x.high.max()); lo=float(x.low.min())
    return {"start":str(start.date()),"end":str(end.date()),
            "actual_first_session":x.date.min().strftime("%Y-%m-%d"),
            "actual_last_session":x.date.max().strftime("%Y-%m-%d"),
            "sessions":int(len(x)),"high":hi,"low":lo,
            "volatility":(hi-lo)/lo}

def classify(prev,cur):
    if prev is None or cur is None: return "都不满足"
    if not (MIN_WEEK_VOL<=prev["volatility"]<=MAX_WEEK_VOL and MIN_WEEK_VOL<=cur["volatility"]<=MAX_WEEK_VOL):
        return "都不满足"
    hd=abs(cur["high"]-prev["high"])/((cur["high"]+prev["high"])/2)
    lr=(cur["low"]-prev["low"])/prev["low"]
    if hd>HIGH_STABLE: return "都不满足"
    if abs(lr)<=A_LOW_STABLE: return "A类"
    if B_LOW_MIN<=lr<=B_LOW_MAX: return "B类"
    return "都不满足"

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--asof",default="")
    args=ap.parse_args()
    latest=json.loads((DATA/"latest.json").read_text(encoding="utf-8"))
    meta=latest.get("meta",{})
    target=args.asof or meta.get("target_session_hkt","")
    if not target: raise SystemExit("Missing target date")
    prev_start,prev_end,cur_start,cur_end=week_bounds(target)
    stocks=latest.get("stocks",[])
    codes=sorted({str(s["code"]).zfill(5) for s in stocks})
    if len(codes)!=EXPECTED_UNIVERSE: raise SystemExit(f"Universe mismatch: {len(codes)}")
    names={str(s["code"]).zfill(5):s.get("name",str(s["code"])) for s in stocks}
    rows=[]; coverage=[]
    for code in codes:
        d=load_stock(code)
        if d is None:
            coverage.append({"code":code,"name":names[code],"status":"missing"})
            continue
        last=d.date.max().strftime("%Y-%m-%d")
        if last<target:
            coverage.append({"code":code,"name":names[code],"status":"stale","last_date":last})
            continue
        p=aggregate_week(d,prev_start,prev_end)
        c=aggregate_week(d,cur_start,min(cur_end,pd.Timestamp(target)))
        if c is None:
            coverage.append({"code":code,"name":names[code],"status":"no_current_week_data","last_date":last})
            continue
        if p is None:
            coverage.append({"code":code,"name":names[code],"status":"no_previous_week_data","last_date":last})
            continue
        kind=classify(p,c)
        # Preserve the original 4%-8% requirement for sufficient weekly trading range.
        if not (MIN_WEEK_VOL<=c["volatility"]<=MAX_WEEK_VOL):
            kind="都不满足"
        width=c["high"]-c["low"]
        rows.append({"code":code,"name":names[code],"week":f'{cur_start:%Y-%m-%d}至{min(cur_end,pd.Timestamp(target)):%Y-%m-%d}',
          "week_volatility_pct":c["volatility"]*100,"this_week_low":c["low"],
          "buy_zone_upper":c["low"]+ZONE*width,"this_week_high":c["high"],
          "sell_zone_lower":c["high"]-ZONE*width,"type":kind,
          "previous_week":f'{prev_start:%Y-%m-%d}至{prev_end:%Y-%m-%d}',
          "previous_week_volatility_pct":p["volatility"]*100,
          "previous_week_low":p["low"],"previous_week_high":p["high"],
          "high_change_pct":abs(c["high"]-p["high"])/((c["high"]+p["high"])/2)*100,
          "low_change_pct":(c["low"]-p["low"])/p["low"]*100,
          "current_sessions":c["sessions"],"current_last_session":c["actual_last_session"]})
        coverage.append({"code":code,"name":names[code],"status":"ok","last_date":last})
    # Lowest 15 weekly volatility stocks among those inside the 4%-8% tradable range.
    rows=[x for x in rows if MIN_WEEK_VOL*100<=x["week_volatility_pct"]<=MAX_WEEK_VOL*100]
    rows.sort(key=lambda x:(x["week_volatility_pct"],x["code"]))
    top=rows[:15]
    OUT.mkdir(parents=True,exist_ok=True)
    report={"meta":{"generated_at":datetime.now().astimezone().isoformat(),"target_date":target,
      "current_week":f"{cur_start:%Y-%m-%d}至{min(cur_end,pd.Timestamp(target)):%Y-%m-%d}",
      "previous_week":f"{prev_start:%Y-%m-%d}至{prev_end:%Y-%m-%d}",
      "universe":len(codes),"loaded_ok":sum(x["status"]=="ok" for x in coverage),
      "missing_or_stale":sum(x["status"]!="ok" for x in coverage),
      "holiday_note":"The weekly range ends at target session; if Friday is a market holiday, available sessions through Thursday are included.",
      "volatility_filter_pct":[4,8],"sort":"current-week volatility ascending","output_count":len(top),
      "classification":"Both weeks 4%-8%; high difference <=1.5%; A low difference <=1.5%; B current low rises 0.5%-3%.",
      "buy_sell_formula":"buy upper = current low + 30% range; sell lower = current high - 30% range"},
      "top15":top,"coverage":coverage}
    (OUT/"latest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    pd.DataFrame(top).to_csv(OUT/"current_setups.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(coverage).to_csv(OUT/"coverage.csv",index=False,encoding="utf-8-sig")
    headers=["周期（股票代码/名称）","周波动率","本周最低价","买入区上沿","本周最高价","卖出区下沿","类型"]
    lines=["# HK143 稳定区间波段筛选 V1.1","",
      f"- 本周：{report['meta']['current_week']}（以数据目标日为截止）",
      f"- 上周：{report['meta']['previous_week']}",
      f"- 数据覆盖：{report['meta']['loaded_ok']}/{len(codes)}",
      "- 按本周周波动率从低到高排序；仅输出4%—8%区间内最低的15只。",
      "- A/B类型依据本周与上周高低点比较；不足条件标记为都不满足。","",
      "|"+ "|".join(headers)+"|","|"+"|".join(["---"]*7)+"|"]
    for r in top:
        lines.append("|"+ "|".join([f'{r["week"]}｜{r["name"]}（{r["code"]}）',f'{r["week_volatility_pct"]:.2f}%',f'{r["this_week_low"]:.3f}',f'{r["buy_zone_upper"]:.3f}',f'{r["this_week_high"]:.3f}',f'{r["sell_zone_lower"]:.3f}',r["type"]])+"|")
    lines += ["","## 类型判定说明","",
      "- A类：两周波动率均4%—8%；两周高点差≤1.5%；两周低点差≤1.5%。",
      "- B类：两周波动率均4%—8%；两周高点差≤1.5%；本周低点较上周抬高0.5%—3%。",
      "- 都不满足：不符合上述A/B条件，或本周波动率不在4%—8%。",
      "- 周期日期按自然周周一至周五定义；本周若周五休市，则统计截止到目标日的最后一个交易日。",
      "- 买入区上沿=本周最低价+（本周最高价-本周最低价）×30%。",
      "- 卖出区下沿=本周最高价-（本周最高价-本周最低价）×30%。",
      "- 本表是形态筛选，不代表已验证反弹概率；价格使用未复权OHLC。",""]
    (OUT/"latest.md").write_text("\n".join(lines),encoding="utf-8")
    print(json.dumps(report["meta"],ensure_ascii=False))
    print((OUT/"latest.md").read_text(encoding="utf-8"))

if __name__=="__main__": main()

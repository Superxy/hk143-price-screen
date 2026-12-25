#!/usr/bin/env python3
"""HK143 Stable Range V1.3: weekly scan, no volatility cutoff."""
from __future__ import annotations
import argparse,json
from pathlib import Path
from datetime import datetime
import pandas as pd

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"data"
OUT=DATA/"stable_range"
EXPECTED_UNIVERSE=143
HIGH_STABLE=0.015
A_LOW_STABLE=0.015
B_LOW_MIN=0.015
B_LOW_MAX=0.03
ZONE=0.30
MIN_AVG_AMOUNT=50_000_000
AMOUNT_SESSIONS=20

def load_stock(code):
    frames=[]
    for year in (2025,2026,2027):
        p=DATA/str(year)/f"{code}_{year}.csv"
        if p.exists():
            d=pd.read_csv(p,encoding="utf-8-sig")
            if {"date","open","high","low","close"}.issubset(d.columns):
                frames.append(d.reindex(columns=["date","open","high","low","close","amount"]))
    if not frames:return None
    d=pd.concat(frames,ignore_index=True).drop_duplicates("date")
    d["date"]=pd.to_datetime(d["date"],errors="coerce")
    for col in ("open","high","low","close"):d[col]=pd.to_numeric(d[col],errors="coerce")
    d["amount"]=pd.to_numeric(d["amount"],errors="coerce")
    d=d.dropna(subset=["date","open","high","low","close"]).sort_values("date")
    d=d[(d.open>0)&(d.high>0)&(d.low>0)&(d.close>0)&(d.high>=d.low)]
    return d.reset_index(drop=True) if len(d) else None

def week_bounds(target):
    t=pd.Timestamp(target).normalize()
    mon=t-pd.Timedelta(days=t.weekday())
    return mon-pd.Timedelta(days=7),mon-pd.Timedelta(days=3),mon,mon+pd.Timedelta(days=4)

def aggregate_week(d,start,end):
    x=d[(d.date>=start)&(d.date<=end)]
    if x.empty:return None
    hi=float(x.high.max());lo=float(x.low.min())
    return {"high":hi,"low":lo,"volatility":(hi-lo)/lo,"sessions":len(x),
      "first":x.date.min().strftime("%Y-%m-%d"),"last":x.date.max().strftime("%Y-%m-%d")}

def classify(prev,cur):
    if prev is None or cur is None:return "都不满足"
    hd=abs(cur["high"]-prev["high"])/((cur["high"]+prev["high"])/2)
    lr=(cur["low"]-prev["low"])/prev["low"]
    if hd>HIGH_STABLE:return "都不满足"
    if abs(lr)<=A_LOW_STABLE:return "A类"
    if B_LOW_MIN<lr<=B_LOW_MAX:return "B类"
    return "都不满足"

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--asof",default="")
    args=ap.parse_args()
    latest=json.loads((DATA/"latest.json").read_text(encoding="utf-8"))
    meta=latest.get("meta",{})
    target=args.asof or meta.get("target_session_hkt","")
    if not target:raise SystemExit("Missing target date")
    ps,pe,cs,ce=week_bounds(target)
    stocks=latest.get("stocks",[])
    codes=sorted({str(s["code"]).zfill(5) for s in stocks})
    if len(codes)!=EXPECTED_UNIVERSE:raise SystemExit(f"Universe mismatch: {len(codes)}")
    names={str(s["code"]).zfill(5):s.get("name",str(s["code"])) for s in stocks}
    rows=[];coverage=[]
    for code in codes:
        try:d=load_stock(code)
        except Exception as e:
            coverage.append({"code":code,"name":names[code],"status":"read_error","error":str(e)});continue
        if d is None:
            coverage.append({"code":code,"name":names[code],"status":"missing"});continue
        last=d.date.max().strftime("%Y-%m-%d")
        if last<target:
            coverage.append({"code":code,"name":names[code],"status":"stale","last_date":last});continue
        p=aggregate_week(d,ps,pe)
        c=aggregate_week(d,cs,min(ce,pd.Timestamp(target)))
        if p is None or c is None:
            coverage.append({"code":code,"name":names[code],"status":"week_data_missing","last_date":last});continue
        window=d[d.date<=pd.Timestamp(target)].tail(AMOUNT_SESSIONS)
        amounts=window["amount"]
        if len(window)!=AMOUNT_SESSIONS or amounts.isna().any() or (amounts<0).any() or (amounts==float("inf")).any():
            coverage.append({"code":code,"name":names[code],"status":"amount_missing","last_date":last});continue
        avg_amount=float(amounts.mean())
        if avg_amount<MIN_AVG_AMOUNT:
            coverage.append({"code":code,"name":names[code],"status":"liquidity_excluded","last_date":last,"avg_daily_amount_hkd":avg_amount});continue
        kind=classify(p,c)
        width=c["high"]-c["low"]
        rows.append({"code":code,"name":names[code],
          "week":f'{cs:%Y-%m-%d}至{min(ce,pd.Timestamp(target)):%Y-%m-%d}',
          "avg_daily_amount_hkd":avg_amount,"week_volatility_pct":c["volatility"]*100,"this_week_low":c["low"],
          "buy_zone_upper":c["low"]+ZONE*width,"this_week_high":c["high"],
          "sell_zone_lower":c["high"]-ZONE*width,"type":kind,
          "previous_week":f'{ps:%Y-%m-%d}至{pe:%Y-%m-%d}',
          "previous_week_volatility_pct":p["volatility"]*100,
          "previous_week_low":p["low"],"previous_week_high":p["high"],
          "high_change_pct":abs(c["high"]-p["high"])/((c["high"]+p["high"])/2)*100,
          "low_change_pct":(c["low"]-p["low"])/p["low"]*100,
          "current_sessions":c["sessions"],"current_first_session":c["first"],"current_last_session":c["last"]})
        coverage.append({"code":code,"name":names[code],"status":"ok","last_date":last,"avg_daily_amount_hkd":avg_amount})
    rows.sort(key=lambda x:(x["week_volatility_pct"],x["code"]))
    all15=rows[:15]
    qualified15=[r for r in rows if r["type"] in ("A类","B类")][:15]
    OUT.mkdir(parents=True,exist_ok=True)
    report={"meta":{"version":"V1.3","generated_at":datetime.now().astimezone().isoformat(),
      "target_date":target,"current_week":f"{cs:%Y-%m-%d}至{min(ce,pd.Timestamp(target)):%Y-%m-%d}",
      "previous_week":f"{ps:%Y-%m-%d}至{pe:%Y-%m-%d}","universe":len(codes),
      "loaded_ok":sum(x["status"] in ("ok","liquidity_excluded","amount_missing") for x in coverage),
      "missing_or_stale":sum(x["status"] not in ("ok","liquidity_excluded","amount_missing") for x in coverage),
      "liquidity_min_hkd":MIN_AVG_AMOUNT,"liquidity_sessions":AMOUNT_SESSIONS,"liquidity_eligible":len(rows),"liquidity_excluded":sum(x["status"]=="liquidity_excluded" for x in coverage),"amount_missing":sum(x["status"]=="amount_missing" for x in coverage),"volatility_filter":None,"sort":"weekly volatility ascending",
      "all_top15_count":len(all15),"qualified_top15_count":len(qualified15),
      "A_rule":"high difference <=1.5%; absolute low difference <=1.5%",
      "B_rule":"high difference <=1.5%; current low rises >1.5% and <=3%",
      "buy_sell_formula":"buy upper = weekly low + 30% range; sell lower = weekly high - 30% range",
      "note":"No weekly volatility cutoff. A/B classification is independent of volatility."},
      "top15_all":all15,"top15_qualified":qualified15,"coverage":coverage}
    (OUT/"latest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    pd.DataFrame(all15).to_csv(OUT/"top15_all_volatility.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(qualified15).to_csv(OUT/"top15_A_B_qualified.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(qualified15).to_csv(OUT/"current_setups.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(coverage).to_csv(OUT/"coverage.csv",index=False,encoding="utf-8-sig")
    headers=["周期（股票代码/名称）","20日日均成交额（万港元）","周波动率","本周最低价","买入区上沿","本周最高价","卖出区下沿","类型"]
    lines=["# HK143 稳定区间波段筛选 V1.3","",
      f"- 本周：{report['meta']['current_week']}（截至目标交易日）",
      f"- 上周：{report['meta']['previous_week']}",
      f"- 数据覆盖：{report['meta']['loaded_ok']}/{len(codes)}",
      "- 已取消4%—8%周波动率硬性过滤；仅20日日均成交额≥5000万港元的股票参与排序。",
      f"- 流动性合格：{len(rows)}；低成交额排除：{report['meta']['liquidity_excluded']}；成交额缺失：{report['meta']['amount_missing']}。",
      "- 表一：流动性合格股票按本周波动率从低到高，取前15只。",
      "- 表二：仅符合A/B结构的股票按本周波动率从低到高，取前15只。"]
    def add_table(title,data):
        lines.extend(["",f"## {title}","","|"+"|".join(headers)+"|","|"+"|".join(["---"]*8)+"|"])
        for r in data:
            vals=[f'{r["week"]}｜{r["name"]}（{r["code"]}）',f'{r["avg_daily_amount_hkd"]/10000:.2f}',f'{r["week_volatility_pct"]:.2f}%',
              f'{r["this_week_low"]:.3f}',f'{r["buy_zone_upper"]:.3f}',f'{r["this_week_high"]:.3f}',
              f'{r["sell_zone_lower"]:.3f}',r["type"]]
            lines.append("|"+"|".join(vals)+"|")
        if not data:lines.append("|暂无符合股票|||||||")
    add_table("表一：流动性合格股票波动率最低15只",all15)
    add_table("表二：符合A/B形态的波动率最低15只",qualified15)
    lines.extend(["","## 类型判定说明","",
      "- A类：两周高点差≤1.5%，两周低点差≤1.5%。",
      "- B类：两周高点差≤1.5%，本周低点较上周抬高>1.5%且≤3%。",
      "- 都不满足：不符合上述A/B结构条件。",
      "- 周波动率仅用于排序，不再参与类型判定。",
      "- 周期按自然周周一至周五；若周五休市，统计截止至目标日可用的最后交易日。",
      "- 买入区上沿=本周最低价+（本周最高价-本周最低价）×30%。",
      "- 卖出区下沿=本周最高价-（本周最高价-本周最低价）×30%。",
      "- 形态筛选不等于反弹概率验证；使用未复权OHLC。",""])
    (OUT/"latest.md").write_text("\n".join(lines),encoding="utf-8")
    print(json.dumps(report["meta"],ensure_ascii=False))
    print((OUT/"latest.md").read_text(encoding="utf-8"))

if __name__=="__main__":main()

# Manual execution trigger: rerun the current V1.3 scan without changing strategy logic.

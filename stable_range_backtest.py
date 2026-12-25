#!/usr/bin/env python3
"""HK143 stable-range swing strategy research. No orders are placed.
V1 rerun trigger: 2026-12-25 latest weekly scan."""
from __future__ import annotations
import argparse, json, math
from pathlib import Path
from datetime import datetime, timedelta
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "stable_range"
COST_PER_SIDE = 0.001285
MIN_WEEK_VOL = 0.04
MAX_WEEK_VOL = 0.08
HIGH_STABLE = 0.015
A_LOW_STABLE = 0.015
B_LOW_MIN = 0.005
B_LOW_MAX = 0.03
ZONE = 0.30
EXPECTED_UNIVERSE = 143

def load_stock(code: str):
    frames=[]
    for year in (2025, 2026, 2027):
        p=DATA/str(year)/f"{code}_{year}.csv"
        if p.exists():
            try:
                d=pd.read_csv(p, encoding="utf-8-sig")
                required={"date","open","high","low","close"}
                if required.issubset(d.columns):
                    frames.append(d[["date","open","high","low","close"]])
            except Exception as e:
                print(f"WARN read {p}: {e}")
    if not frames: return None
    d=pd.concat(frames,ignore_index=True).drop_duplicates("date").copy()
    d["date"]=pd.to_datetime(d["date"],errors="coerce")
    for c in ("open","high","low","close"): d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna().sort_values("date").reset_index(drop=True)
    d=d[(d["open"]>0)&(d["low"]>0)&(d["high"]>0)&(d["close"]>0)&(d["high"]>=d["low"])]
    return d if len(d) else None

def weekly_bars(d):
    x=d.copy()
    x["week"]=x["date"].dt.to_period("W-FRI")
    w=x.groupby("week").agg(start=("date","min"),end=("date","max"),high=("high","max"),low=("low","min"),sessions=("date","count")).reset_index()
    # Do not use the latest still-forming calendar week as a completed setup week.
    last_date=x["date"].max()
    current_period=last_date.to_period("W-FRI")
    w=w[w["week"]<current_period].copy()
    w["volatility"]=(w["high"]-w["low"])/w["low"]
    return w.reset_index(drop=True)

def setup_map(d):
    w=weekly_bars(d)
    setups={}
    if len(w)<2: return setups, w
    for i in range(1,len(w)):
        p,c=w.iloc[i-1],w.iloc[i]
        if not (MIN_WEEK_VOL <= p.volatility <= MAX_WEEK_VOL and MIN_WEEK_VOL <= c.volatility <= MAX_WEEK_VOL):
            continue
        high_diff=abs(c.high-p.high)/((c.high+p.high)/2)
        low_change=(c.low-p.low)/p.low
        if high_diff>HIGH_STABLE: continue
        if abs(low_change)<=A_LOW_STABLE:
            kind="A"
        elif B_LOW_MIN<=low_change<=B_LOW_MAX:
            kind="B"
        else:
            continue
        lo=float(c.low); hi=float(c.high); width=hi-lo
        if width<=0: continue
        setups[c["week"]]={
            "type":kind,"signal_week":str(c["week"]),
            "prev_week":str(p["week"]),
            "prev_high":float(p.high),"prev_low":float(p.low),
            "high":hi,"low":lo,"high_diff_pct":float(high_diff*100),
            "low_change_pct":float(low_change*100),
            "week_vol_pct":float(c.volatility*100),
            "buy_zone_top":lo+ZONE*width,
            "sell_zone_bottom":hi-ZONE*width,
        }
    return setups,w

def simulate(code,name,d,months,allowed_type=None):
    cutoff=d.date.max()-pd.Timedelta(days=30.4375*months)
    # Keep enough pre-window history to build the two-week signal.
    setups,weeks=setup_map(d)
    x=d[d.date>=cutoff].copy().reset_index(drop=True)
    if x.empty: return [],[],[]
    cash=1.0; shares=0.0; entry=0.0; entry_date=None; entry_type=None; sell_target=None; last_period=None
    trades=[]; daily=[]; signals=[]
    active_setup=None
    for _,r in x.iterrows():
        dt=r.date; period=dt.to_period("W-FRI")
        # A completed setup becomes tradable only in the next calendar week.
        prev_period=period-1
        if period != last_period:
            active_setup=None
            last_period=period
        if prev_period in setups and (allowed_type is None or setups[prev_period]["type"]==allowed_type):
            active_setup=setups[prev_period]
            signals.append({"code":code,"name":name,**active_setup,"tradable_from":dt.strftime("%Y-%m-%d")})
        if active_setup and shares==0:
            buy=active_setup["buy_zone_top"]
            if r.low<=buy:
                fill=min(float(r.open),buy) if r.open<=buy else buy
                shares=cash*(1-COST_PER_SIDE)/fill
                entry=fill; entry_date=dt; entry_type=active_setup["type"]
                sell_target=active_setup["sell_zone_bottom"]
                cash=0.0
        elif shares>0:
            sell=sell_target if sell_target is not None else float("inf")
            if r.high>=sell:
                fill=max(float(r.open),sell) if r.open>=sell else sell
                proceeds=shares*fill*(1-COST_PER_SIDE)
                gross=fill/entry-1
                net=proceeds-1.0 if not trades else None
                # Track trade return against capital deployed at entry (including entry fee).
                invested=shares*entry/(1-COST_PER_SIDE)
                net_return=proceeds/invested-1
                trades.append({"code":code,"name":name,"type":entry_type,"buy_date":entry_date.strftime("%Y-%m-%d"),
                    "sell_date":dt.strftime("%Y-%m-%d"),"buy_price":entry,"sell_price":fill,
                    "gross_return_pct":gross*100,"net_return_pct":net_return*100,
                    "holding_days":int((dt-entry_date).days)})
                cash=proceeds; shares=0.0; entry=0.0; entry_date=None; entry_type=None; sell_target=None
                # Do not re-enter on the same daily bar after selling.
        nav=cash+(shares*float(r.close) if shares else 0.0)
        daily.append({"date":dt.strftime("%Y-%m-%d"),"code":code,"name":name,"nav":nav,
                      "position":1 if shares else 0,"close":float(r.close)})
    # Open position remains marked to market, not counted as a completed win/loss.
    return trades,daily,signals

def summarize(trades,daily,all_codes,months):
    closed=len(trades); wins=sum(t["net_return_pct"]>0 for t in trades)
    avg=sum(t["net_return_pct"] for t in trades)/closed if closed else 0.0
    gross=sum(t["gross_return_pct"] for t in trades)/closed if closed else 0.0
    # Portfolio NAV: equal initial capital per stock, with idle cash retained.
    df=pd.DataFrame(daily)
    if not df.empty:
        piv=df.pivot_table(index="date",columns="code",values="nav",aggfunc="last").sort_index()
        piv=piv.reindex(columns=all_codes).ffill().fillna(1.0)
        portfolio=piv.mean(axis=1)
        peak=portfolio.cummax()
        dd=(portfolio/peak-1)*100
        maxdd=float(dd.min())
        total=float((portfolio.iloc[-1]-1)*100)
        curve=[{"date":str(k),"equity":float(v)} for k,v in portfolio.items()]
    else:
        maxdd=total=0.0; curve=[]
    net_sum=sum(t["net_return_pct"] for t in trades)
    return {"period_months":months,"closed_trades":closed,"wins":wins,"losses":closed-wins,
      "win_rate_pct":wins/closed*100 if closed else 0.0,
      "avg_net_trade_return_pct":avg,"avg_gross_trade_return_pct":gross,
      "sum_net_trade_returns_pct_not_compounded":net_sum,
      "portfolio_return_pct_equal_weight_143":total,"max_drawdown_pct_equal_weight_143":maxdd,
      "open_positions_at_end":int(df.groupby("code").tail(1)["position"].sum()) if not df.empty else 0,
      "equity_curve":curve}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--asof",default="")
    args=ap.parse_args()
    latest=json.loads((DATA/"latest.json").read_text(encoding="utf-8"))
    meta=latest.get("meta",{})
    target=args.asof or meta.get("target_session_hkt","")
    stocks=latest.get("stocks",[])
    codes=sorted({str(s["code"]).zfill(5) for s in stocks})
    if len(codes)!=EXPECTED_UNIVERSE:
        raise SystemExit(f"Universe mismatch: expected {EXPECTED_UNIVERSE}, got {len(codes)}")
    names={str(s["code"]).zfill(5):s.get("name",str(s["code"])) for s in stocks}
    all_trades=[]; all_daily=[]; all_signals=[]; coverage=[]
    loaded={}
    for i,code in enumerate(codes,1):
        d=load_stock(code)
        if d is None:
            coverage.append({"code":code,"name":names[code],"status":"missing"}); continue
        if target and d.date.max().strftime("%Y-%m-%d")<target:
            coverage.append({"code":code,"name":names[code],"status":"stale","last_date":d.date.max().strftime("%Y-%m-%d")}); continue
        coverage.append({"code":code,"name":names[code],"status":"ok","last_date":d.date.max().strftime("%Y-%m-%d"),"bars":len(d)})
        loaded[code]=d
        for months in (3,6):
            t,day,sig=simulate(code,names[code],d,months)
            for z in t: z["period_months"]=months
            for z in day: z["period_months"]=months
            for z in sig: z["period_months"]=months
            all_trades.extend(t); all_daily.extend(day); all_signals.extend(sig)
    results={}
    for months in (3,6):
        for kind in ("A","B","ALL"):
            t_all=[]; day_all=[]
            for code,d in loaded.items():
                t,day,_=simulate(code,names[code],d,months,None if kind=="ALL" else kind)
                for z in t: z["period_months"]=months
                for z in day: z["period_months"]=months
                t_all.extend(t); day_all.extend(day)
            key=f"{months}m_{kind}"
            results[key]=summarize(t_all,day_all,codes,months)
            results[key]["trades"]=t_all
            results[key]["daily"]=day_all
    # Current actionable weekly watchlist: last two complete weeks form a setup, use the latest completed week only.
    current=[]
    for code,d in loaded.items():
        setups,w=setup_map(d)
        if setups:
            s=list(setups.values())[-1]
            current.append({"code":code,"name":names[code],**s})
    current.sort(key=lambda x:(x["type"],-x["week_vol_pct"],x["code"]))
    OUT.mkdir(parents=True,exist_ok=True)
    report={"meta":{"generated_at_hkt":datetime.now().astimezone().isoformat(),"target_session":target,
      "universe":len(codes),"loaded":len(loaded),"coverage_ok":sum(x["status"]=="ok" for x in coverage),
      "missing_or_stale":sum(x["status"]!="ok" for x in coverage),"weekly_volatility_pct":[4,8],
      "high_stability_pct":1.5,"A_low_stability_pct":1.5,"B_low_rise_pct":[0.5,3],
      "entry_zone":"bottom 30% of latest qualifying completed weekly range",
      "exit_zone":"top 30% of latest qualifying completed weekly range",
      "transaction_cost_per_side_pct":COST_PER_SIDE*100,"round_trip_cost_pct":COST_PER_SIDE*200,
      "execution":"next-week daily OHLC threshold fill; no same-bar re-entry; incomplete current week excluded",
      "backtest_variants":["A","B","ALL"],
      "caveat":"Unadjusted OHLC can be distorted by corporate actions; this is a research simulation, not a forecast or order."},
      "summary":{k:{a:v for a,v in val.items() if a not in ("trades","daily","equity_curve")} for k,val in results.items()},
      "current_setups":current,"coverage":coverage}
    (OUT/"latest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    for months in (3,6):
        for kind in ("A","B","ALL"):
            key=f"{months}m_{kind}"
            pd.DataFrame(results[key]["trades"]).to_csv(OUT/f"trades_{months}m_{kind}.csv",index=False,encoding="utf-8-sig")
            pd.DataFrame(results[key]["daily"]).to_csv(OUT/f"daily_nav_{months}m_{kind}.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(current).to_csv(OUT/"current_setups.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(coverage).to_csv(OUT/"coverage.csv",index=False,encoding="utf-8-sig")
    lines=["# 稳定区间波段策略｜HK143 回测报告","",
      f"- 数据目标日：{target}","- 股票池：143只；A横盘震荡、B缓慢抬高分别统计。","",
      "## 回测汇总","",
      "|周期/形态|平仓次数|胜率|平均单笔净收益|等权组合收益|最大回撤|期末持仓|",
      "|---|---:|---:|---:|---:|---:|---:|"]
    for m in (3,6):
      for kind,label in (("A","A横盘"),("B","B抬高"),("ALL","A+B合并")):
        s=results[f"{m}m_{kind}"]
        lines.append(f"|{m}个月 {label}|{s['closed_trades']}|{s['win_rate_pct']:.2f}%|{s['avg_net_trade_return_pct']:.3f}%|{s['portfolio_return_pct_equal_weight_143']:.3f}%|{s['max_drawdown_pct_equal_weight_143']:.3f}%|{s['open_positions_at_end']}|")
    lines += ["","## 当前符合形态的股票","","|代码|名称|类别|周波动率|前周高点|本周高点|前周低点|本周低点|买入区上沿|卖出区下沿|",
      "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for s in current:
        lines.append(f"|{s['code']}|{s['name']}|{s['type']}|{s['week_vol_pct']:.2f}%|{s['prev_high']:.3f}|{s['high']:.3f}|{s['prev_low']:.3f}|{s['low']:.3f}|{s['buy_zone_top']:.3f}|{s['sell_zone_bottom']:.3f}|")
    lines += ["","## 口径与限制","",
      f"- 单边交易成本按{COST_PER_SIDE*100:.4f}%计，买卖往返合计约{COST_PER_SIDE*200:.3f}%。",
      "- A类：两周周波动率均4%—8%，高点差≤1.5%，低点差≤1.5%。",
      "- B类：两周周波动率均4%—8%，高点差≤1.5%，本周低点较前周抬高0.5%—3%。",
      "- 信号只在两周数据完整后形成，下一周才允许成交；不使用当周未完成数据。",
      "- 组合收益为143只股票等权、空仓保留现金的每日净值均值；最大回撤按组合净值计算。",
      "- 交易价格以日线OHLC触发价模拟；不模拟盘口排队、滑点、最小价位和成交量约束。",
      "- 未平仓头寸按收盘价计入组合净值，但不计入已平仓胜率。",
      "- 缺失/滞后股票不补造数据；若覆盖不足，需先修复行情再解读回测。",
      "- 使用不复权价格；拆合股、供股、派息除权等会造成价格断层，需核对公司行为。",""]
    (OUT/"latest.md").write_text("\n".join(lines),encoding="utf-8")
    print(json.dumps(report["meta"],ensure_ascii=False))
    print(json.dumps(report["summary"],ensure_ascii=False,indent=2))
    print(f"REPORT {OUT}")

if __name__=="__main__": main()

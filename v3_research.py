"""Research-only chronological baseline and forward forecast grading."""
import json, math, pathlib, subprocess, time
import v3_pipeline as p
COST=2.0 # illustrative round-trip pips, not measured broker cost
HORIZONS=(4,12,24)
def signal(rows,t):
    seq=[rows.get(t-i*3600) for i in range(4)]
    if any(x is None for x in seq): return 0
    d=seq[0][0][3]-seq[-1][0][3]
    return (d>0)-(d<0)
def stats(pnls):
    gains=sum(x for x in pnls if x>0); losses=-sum(x for x in pnls if x<0)
    balance=peak=dd=0
    for v in pnls: balance+=v; peak=max(peak,balance); dd=max(dd,peak-balance)
    return {"trades":len(pnls),"net_pips":round(sum(pnls),2),"win_rate":round(sum(x>0 for x in pnls)/len(pnls),4) if pnls else None,
            "profit_factor":round(gains/losses,3) if losses else None,"max_drawdown_pips":round(dd,2)}
def backtest(rows):
    times=sorted(rows); cutoff=times[int(len(times)*.7)] if times else None
    results={}
    for name,lo,hi in (("development",p.START,cutoff or p.START),("heldout",cutoff or p.START,math.inf)):
        pnl=[]; blocked=0; next_entry=-1
        for t in times:
            entry=t+7200; end=entry+3*3600
            if t-10800<lo or end+3600>hi or entry<next_entry: continue
            d=signal(rows,t)
            if not d: continue
            # Require all feature data actually arrived before simulated entry.
            if any(rows[t-i*3600][1]>=entry for i in range(4)): blocked+=1; continue
            if any(x not in rows for x in range(entry,end+1,3600)): continue
            pnl.append(d*(rows[end][0][3]-rows[entry][0][0])*10000-COST)
            next_entry=end+3600
        results[name]={**stats(pnl),"excluded_late_feature_availability":blocked}
    return {"version":"V3","history_start_utc":p.iso(p.START),"model_id":"h1_momentum_fixed_v1","rule":"4 contiguous H1 closes, momentum sign, enter one hour after signal close, hold four hours, nonoverlapping positions","split_utc":p.iso(cutoff) if cutoff is not None else None,"cost_pips_assumed":COST,
            "status":"INSUFFICIENT_SAMPLE" if results["development"]["trades"]<100 or results["heldout"]["trades"]<50 else "RESEARCH_ONLY",
            "approved":False,"results":results,"note":"Chronological 70/30 snapshot, no parameter tuning. Not independent prospective validation. Split moves as data grows; research only."}
def published_at(path):
    # Score after actual first commit time, not the declared time alone.
    s=subprocess.check_output(["git","log","--diff-filter=A","--format=%ct","--",str(path.relative_to(p.ROOT))],cwd=p.ROOT,text=True).strip()
    if not s: raise ValueError("not committed")
    return int(s.splitlines()[-1])
def score(record,rows,now,published):
    if record.get("version")!="V3": raise ValueError("not V3")
    issued=p.stamp(record["issued_utc"])
    if not p.START<=issued<=now or not p.START<=published<=now: raise ValueError("invalid publication time")
    entry=(max(issued,published)//900+1)*900
    if not isinstance(record.get("directions"),dict): raise ValueError("directions missing")
    result={"issued_utc":p.iso(issued),"published_utc":p.iso(published),"entry_utc":p.iso(entry),"model":record.get("model","central_v3"),"horizons":{}}
    for h in HORIZONS:
        direction=record["directions"].get(str(h))
        if direction not in ("UP","DOWN","WAIT"): raise ValueError("invalid direction")
        end=entry+h*3600; d={"direction":direction,"target_utc":p.iso(end)}
        if direction=="WAIT": d["status"]="abstained"
        elif now<end: d["status"]="pending"
        elif not all(p.market(t) for t in range(entry,end,900)): d["status"]="unscored_closed_market"
        elif any(t not in rows for t in range(entry,end,900)):
            d["status"]="pending_gap" if now<end+86400 else "unscored_gap"
        else:
            diff=(rows[end-900][0][3]-rows[entry][0][0])*10000
            signed=diff if direction=="UP" else -diff
            d.update(status="scored",market_change_pips=round(diff,3),direction_correct=signed>0,
                     signed_pips=round(signed,3),simulated_net_pips=round(signed-COST,3))
        result["horizons"][str(h)]=d
    return result
def forward(rows,now,paths):
    results=[]; invalid=[]
    for path in sorted(paths):
        try:
            r=score(json.loads(path.read_text()),rows,now,published_at(path));r["record"]=path.name;results.append(r)
        except (ValueError,KeyError,TypeError,OverflowError,subprocess.SubprocessError) as e:
            invalid.append({"record":path.name,"error":str(e)[:140]})
    summary={}
    for h in HORIZONS:
        all_h=[r["horizons"][str(h)] for r in results]
        scored=[r for r in all_h if r["status"]=="scored"]
        counts={k:sum(r["status"]==k for r in all_h) for k in ("scored","abstained","pending","pending_gap","unscored_gap","unscored_closed_market")}
        summary[str(h)]={**counts,"direction_accuracy":round(sum(r["direction_correct"] for r in scored)/len(scored),4) if scored else None,
            "mean_simulated_net_pips":round(sum(r["simulated_net_pips"] for r in scored)/len(scored),3) if scored else None}
    return {"version":"V3","evaluated_at_utc":p.iso(now),"records":len(results),"invalid_records":invalid,"summary":summary,
            "cost_pips_assumed":COST,"note":"Overlapping horizons are separate direction checks, not trading account returns.","recent_results":results[-100:]}
def main():
    now=int(time.time())
    r=p.load(p.DATA/"EURUSD_H1.csv",now,3600)
    p.js(p.DATA/"backtest.json",backtest(r))
    raw=p.load(p.DATA/"EURUSD_M15.csv",now)
    p.js(p.DATA/"forecast_evaluation.json",forward(raw,now,(p.BASE/"forecasts").glob("*.json")))
if __name__=="__main__": main()

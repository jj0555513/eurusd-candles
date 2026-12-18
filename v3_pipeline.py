"""EUR/USD V3: isolated, point-in-time, append-only M15 bars and audited aggregates."""
import csv, datetime as dt, io, json, math, pathlib, time, urllib.request, urllib.parse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent
BASE = ROOT / "v3"
DATA = BASE / "data"
UTC = dt.timezone.utc
NY = ZoneInfo("America/New_York")
FRAMES = {"M15":900, "H1":3600, "H4":14400, "D1":86400}
FIELDS = ["timestamp_utc","open","high","low","close","volume","first_seen_utc","provider"]
SYMBOLS = {"EURUSD":"EURUSD=X","GBPUSD":"GBPUSD=X","DXY":"DX-Y.NYB"}
def stamp(s):
    d=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    if d.tzinfo is None: raise ValueError("timezone required")
    return int(d.timestamp())
def iso(t): return dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
# 18 December 2026 00:00 Asia/Riyadh. No older candles enter V3.
START = stamp("2026-12-17T21:00:00Z")
MIN_BARS = {"M15":16,"H1":8,"H4":4,"D1":2}
def market(t):
    d=dt.datetime.fromtimestamp(t,NY)
    return d.weekday()<4 or (d.weekday()==4 and d.hour<17) or (d.weekday()==6 and d.hour>=17)
def valid(t,v,now):
    return (t>=START and t%900==0 and t+900<=now and len(v)==5
        and all(math.isfinite(x) for x in v) and 0<v[2]<=min(v[0],v[3])<=max(v[0],v[3])<=v[1] and v[4]>=0)
def write(path,content):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+".tmp"); tmp.write_text(content,encoding="utf-8"); tmp.replace(path)
def js(path,obj): write(path,json.dumps(obj,indent=2,allow_nan=False,ensure_ascii=False)+"\n")
def load(path,now,period=900):
    result={}
    if not path.exists(): return result
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            try:
                t=stamp(row["timestamp_utc"]); v=[float(row[k]) for k in FIELDS[1:6]]
                seen=stamp(row["first_seen_utc"])
                if valid(t,v,now) and t%period==0 and t+period<=seen<=now:
                    result[t]=(v,seen,row["provider"])
            except (ValueError,TypeError,KeyError,OverflowError): continue
    return result
def save(path,rows):
    s=io.StringIO(); w=csv.writer(s); w.writerow(FIELDS)
    for t,(v,seen,provider) in sorted(rows.items()):
        w.writerow([iso(t),*[round(x,8) for x in v],iso(seen),provider])
    write(path,s.getvalue())
def request_json(url):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
    with urllib.request.urlopen(req,timeout=18) as r: return json.load(r)
def fetch(symbol,host,now):
    # Fetch provider history for gap recovery, but strictly discard all pre-V3 rows.
    url=f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol,safe='')}?interval=15m&range=59d"
    x=request_json(url)["chart"]["result"][0]; q=x["indicators"]["quote"][0]
    rows={}
    for i,t in enumerate(x.get("timestamp",[])):
        try:
            v=[float(q[k][i]) for k in FIELDS[1:5]]+[float((q.get("volume") or [0]*len(x["timestamp"]))[i] or 0)]
            if valid(t,v,now): rows[t]=v
        except (TypeError,ValueError,IndexError,KeyError): continue
    return rows
def missing(rows,start,end):
    return [t for t in range(max(START,start),end,900) if market(t) and t not in rows]
def collect(symbol,old,now,fetcher=fetch,clock=time.time):
    rows=dict(old); attempts=[]; got_any=False; revision=set()
    last_source=None; limit=90 if market(now) else 4320
    for host in ("query1","query2"):
        try:
            got=fetcher(symbol,host,now)
            observed=max(now,int(clock()))
            got={t:v for t,v in got.items() if valid(t,v,now)}
            latest=max(got) if got else None
            attempts.append({"host":host,"count":len(got),"latest":iso(latest) if latest is not None else None})
            if latest is None: continue
            got_any=True; last_source=max(last_source or latest,latest)
            for t,v in got.items():
                if t in rows:
                    if any(abs(a-b)>1e-7 for a,b in zip(rows[t][0],v)): revision.add(t)
                else: rows[t]=(v,observed,"yahoo:"+host)
            # Secondary hostname is not an independent provider.
            if (now-latest)/60<=limit and (symbol!=SYMBOLS["EURUSD"] or not missing(rows,max(START,now//900*900-86400),latest+900)): break
        except Exception as e:
            attempts.append({"host":host,"error":type(e).__name__+": "+str(e)[:180]})
    return rows,{"attempts":attempts,"source_responded":got_any,"source_latest":iso(last_source) if last_source is not None else None,
                 "revisions_not_overwritten":len(revision),"new_rows":len(rows)-len(old)}
def aggregate(rows,period,now):
    groups=defaultdict(dict)
    for t,v in rows.items(): groups[t//period*period][t]=v
    result={}; incomplete=0; session_edges=0
    for t,g in sorted(groups.items()):
        if t+period>now: continue
        expected=list(range(t,t+period,900))
        if t<START or not all(market(x) for x in expected): session_edges+=1; continue
        if any(x not in g for x in expected): incomplete+=1; continue
        seq=[g[x] for x in expected]; v=[x[0] for x in seq]
        result[t]=([v[0][0],max(x[1] for x in v),min(x[2] for x in v),v[-1][3],sum(x[4] for x in v)],
                   max(x[1] for x in seq),"v3:aggregate:"+("+".join(sorted(set(x[2].split(":")[0] for x in seq)))))
    return result,incomplete,session_edges
def audit(rows,meta,now):
    latest=max(rows) if rows else None; age=(now-latest)/60 if latest is not None else None
    limit=90 if market(now) else 4320
    # Gaps that precede last received candle; trailing staleness checked separately.
    gaps=missing(rows,START,latest+900) if latest is not None else []
    recent=[t for t in gaps if t>=now-86400]
    frames={"M15":rows}; incomplete={}; session={}
    for n,p in list(FRAMES.items())[1:]:
        frames[n],incomplete[n],session[n]=aggregate(rows,p,now)
    counts={k:len(v) for k,v in frames.items()}
    warmup=[k for k,v in counts.items() if v<MIN_BARS[k]]
    errors=[]
    if not meta["source_responded"]: errors.append("SOURCE_UNAVAILABLE")
    if age is None or age>limit: errors.append("STALE_OR_EMPTY")
    src=meta.get("source_latest")
    if src is not None and (now-stamp(src))/60>limit: errors.append("SOURCE_STALE")
    if recent: errors.append("RECENT_SESSION_GAPS")
    q={"version":"V3","start_utc":iso(START),"validated_at_utc":iso(now),
       "status":"FAIL" if errors else ("WARMUP" if warmup else "PASS"),
       "freshness_status":"FAIL" if errors else "PASS","market_open_approx":market(now),
       "freshness_limit_minutes":limit,"last_m15_utc":iso(latest) if latest is not None else None,
       "m15_age_minutes":round(age,1) if age is not None else None,
       "counts":counts,"minimum_bars":MIN_BARS,"warmup_frames":warmup,"errors":errors,
       "missing_open_session_m15":len(gaps),"recent_missing_open_session_m15":len(recent),
       "recent_gap_timestamps":[iso(t) for t in recent],"excluded_incomplete_buckets":incomplete,
       "excluded_session_edges":session,"collection":meta,
       "source":"Yahoo Finance indicative; qualified Dukascopy midpoint gap fallback when available",
       "note":"Full UTC buckets only; NY 17:00 FX session approximation, holidays not inferred. No synthetic fills or pre-V3 history."}
    return q,frames
def pack(rows,n=100):
    return [{"timestamp_utc":iso(t),**dict(zip(FIELDS[1:6],v)),"first_seen_utc":iso(seen),"provider":p}
            for t,(v,seen,p) in sorted(rows.items())[-n:]]
def run(now=None,fetcher=fetch,clock=time.time,reference_collector=None):
    now=int(time.time()) if now is None else now
    # No legacy paths referenced.
    def get(pair):
        name,symbol=pair
        old=load(DATA/f"{name}_M15.csv",now)
        rows,meta=collect(symbol,old,now,fetcher,clock)
        save(DATA/f"{name}_M15.csv",rows)
        return name,rows,meta
    with ThreadPoolExecutor(max_workers=3) as pool:
        result={n:(r,m) for n,r,m in pool.map(get,SYMBOLS.items())}
    audit_now=max(now,int(clock()))
    rows,meta=result["EURUSD"]
    if fetcher is fetch or reference_collector is not None:
        import v3_independent as independent
        refpath=DATA/"EURUSD_DUKASCOPY_M15.csv"
        oldref=load(refpath,audit_now)
        try:
            collector=reference_collector or independent.collect
            reference,refmeta=collector(audit_now,oldref,clock=clock)
            save(refpath,reference)
            audit_now=max(audit_now,int(clock()))
            rows,meta=independent.reconcile(rows,meta,reference,refmeta,audit_now)
            if fetcher is fetch:
                meta["independent_quote"]=independent.quote(audit_now,clock=clock)
                audit_now=max(audit_now,int(clock()))
        except Exception as exc:
            meta["independent_reference"]={"status":"UNAVAILABLE","error":type(exc).__name__+": "+str(exc)[:150],"fallback_rows_added":0}
    q,frames=audit(rows,meta,audit_now)
    for name,r in frames.items(): save(DATA/f"EURUSD_{name}.csv",r)
    snap={"version":"V3","quality":q,"frames":{n:pack(r) for n,r in frames.items()},"comparisons":{}}
    for n in ("GBPUSD","DXY"):
        r,m=result[n]; t=max(r) if r else None
        snap["comparisons"][n]={"latest":iso(t) if t is not None else None,"age_minutes":round((audit_now-t)/60,1) if t is not None else None,
                               "collection":m,"bars":pack(r)}
    # Always publish a fresh FAIL/WARMUP rather than retaining an old PASS.
    js(DATA/"snapshot.json",snap); js(DATA/"quality.json",q)
    print(json.dumps(q,indent=2))
    return q
if __name__=="__main__":
    try:
        raise SystemExit(int(run()["status"]=="FAIL"))
    except Exception as exc:
        now=int(time.time())
        js(DATA/"quality.json",{"version":"V3","start_utc":iso(START),"validated_at_utc":iso(now),
            "status":"FAIL","freshness_status":"FAIL","errors":[type(exc).__name__+": "+str(exc)[:160]]})
        raise


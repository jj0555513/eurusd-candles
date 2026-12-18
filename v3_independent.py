"""Independent EURUSD quote reference. No synthetic bars, no paid requests.
Dukascopy hourly archived tick data; midpoint OHLC, not exchange volume.
"""
import datetime as dt, json, lzma, math, statistics, struct, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import v3_pipeline as p

BASE_URL="https://datafeed.dukascopy.com/datafeed/EURUSD/"
DOC_URL="https://wiki.dukascopy.com/en/development/data-export"
ALT_BASE="https://www.dukascopy.com/datafeed/EURUSD/"
LIVE_QUOTE_URL="https://biquote.io/api/EURUSD?allowStale=false"
QUOTE_DOCS="https://api.biquote.io/docs/"
MIN_OVERLAP=8
MAX_MEDIAN_PIPS=5.0
MAX_SINGLE_PIPS=15.0

def hour_url(t):
    d=dt.datetime.fromtimestamp(t,p.UTC)
    return BASE_URL+f"{d.year}/{d.month-1:02d}/{d.day:02d}/{d.hour:02d}h_ticks.bi5"

def read_hour(url):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"application/octet-stream"})
    with urllib.request.urlopen(req,timeout=12) as r:
        raw=r.read(8_000_001)
    if len(raw)>8_000_000: raise ValueError("tick file too large")
    return raw

def decode(raw,hour,now):
    if not raw: return {}
    data=lzma.decompress(raw,memlimit=128*1024*1024)
    if len(data)%20: raise ValueError("invalid tick record length")
    groups={}; last=-1
    for ms,ask,bid,av,bv in struct.iter_unpack(">IIIff",data):
        if not (0<=ms<3600000 and ms>=last and 0<bid<=ask and math.isfinite(av) and math.isfinite(bv) and min(av,bv)>=0):
            raise ValueError("invalid timestamp/quote in hourly tick file")
        last=ms
        t=hour+ms//900000*900
        if not (t>=p.START and t+900<=now and p.market(t)): continue
        mid=(ask+bid)/200000
        if not .5<mid<2.0: raise ValueError("unexpected EURUSD quote scale")
        if t not in groups: groups[t]=[mid,mid,mid,mid,ms,ms,1]
        z=groups[t];z[1]=max(z[1],mid);z[2]=min(z[2],mid);z[3]=mid;z[5]=ms;z[6]+=1
    out={}
    for t,(o,h,l,c,first,last,n) in groups.items():
        offset=(t-hour)*1000
        # Reject truncated/sparsely covered intervals; never carry forward prices.
        if first-offset<=60000 and offset+900000-last<=60000 and n>=10:
            out[t]=[o,h,l,c,0.0]
    return out

def quote_json(url):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
    with urllib.request.urlopen(req,timeout=12) as r:return json.load(r)
def quote(now,fetcher=quote_json,clock=time.time):
    try:
        x=fetcher(LIVE_QUOTE_URL)
        observed=p.stamp(x["timestamp"]);retrieved=max(now,int(clock()))
        bid,ask,mid=(float(x[k]) for k in ("bid","ask","mid"))
        source=x["source"]
        if (x.get("symbol")!="EURUSD" or not isinstance(source,str) or not source.strip()
            or "yahoo" in source.lower() or not all(math.isfinite(v) for v in (bid,ask,mid))
            or not (.5<bid<=mid<=ask<2) or abs((bid+ask)/2-mid)>0.00001
            or x.get("stale") is not False or x.get("marketState")!="open"
            or not p.START<=observed<=retrieved or retrieved-observed>300):
            raise ValueError("quote stale, closed, invalid, or provenance not independent")
        return {"status":"FRESH","source_url":LIVE_QUOTE_URL,"provider":source,"observed_utc":p.iso(observed),
                "retrieved_utc":p.iso(retrieved),"age_seconds":retrieved-observed,"mid":mid,
                "note":"Single provider indicative quote, not candle, not execution price"}
    except Exception as e:
        return {"status":"UNAVAILABLE","source_url":LIVE_QUOTE_URL,"error":type(e).__name__+": "+str(e)[:150],
                "retrieved_utc":p.iso(max(now,int(clock())))}

def collect(now,old,fetcher=read_hour,clock=time.time):
    # Bound bandwidth. Probe 8 recent *completed* session hours; retry missing
    # intervals as fresh hours roll, never invent gaps or read pre-V3 ticks.
    last_hour=now//3600*3600-3600
    hours=[t for t in range(max(p.START//3600*3600,last_hour-7*3600),last_hour+1,3600)
           if p.market(t) and (t==last_hour or any(x not in old for x in range(max(t,p.START),t+3600,900)))]
    # If market is closed, attempt most recent open session hour within 72h.
    if not hours:
        hours=[t for t in range(last_hour,last_hour-72*3600,-3600) if t>=p.START and p.market(t)][:1]
    def get(t,original=False):
        url=hour_url(t)
        if not original:url=url.replace(BASE_URL,ALT_BASE)
        try:
            rows=decode(fetcher(url),t,now)
            return t,rows,{"source_url":url,"count":len(rows),"state":"OK" if rows else "NO_COMPLETE_BARS"}
        except Exception as e:
            return t,{},{"source_url":url,"state":"UNAVAILABLE","error":type(e).__name__+": "+str(e)[:150]}
    rows=dict(old); attempts=[]; received=set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for hour,got,meta in pool.map(get,hours):
            seen=max(now,int(clock()));attempts.append(meta)
            received.update(got)
            for t,v in got.items():
                if t not in rows: rows[t]=(v,seen,"dukascopy:tick_midpoint")
    failed_recent=[t for t in hours[-2:] if not any(x in received for x in range(t,t+3600,900))]
    if failed_recent:
        # Prefer the verified reachable www host; the other hostname is same
        # upstream and gets only a short retry on recent missing hours.
        with ThreadPoolExecutor(max_workers=2) as pool:
            for _,got,meta in pool.map(lambda t:get(t,True),failed_recent):
                seen=max(now,int(clock()));attempts.append(meta);received.update(got)
                for t,v in got.items():
                    if t not in rows:rows[t]=(v,seen,"dukascopy:tick_midpoint")
    latest=max(rows,default=None); newest_response=max(received,default=None)
    return rows,{"provider":"Dukascopy","documentation_url":DOC_URL,"attempts":attempts,
                 "count":len(rows),"new_rows":len(rows)-len(old),
                 "latest_utc":p.iso(latest) if latest is not None else None,
                 "source_latest_utc":p.iso(newest_response) if newest_response is not None else None,
                 "source_responded":bool(received),"price_basis":"midpoint, tick-derived; volume not comparable",
                 "checked_at_utc":p.iso(max(now,int(clock())))}

def qualify(primary,reference,now):
    overlap=[t for t in sorted(set(primary)&set(reference)) if now-86400<=t<now
             and primary[t][2].startswith("yahoo:")]
    diffs=[abs(primary[t][0][3]-reference[t][0][3])*10000 for t in overlap]
    med=statistics.median(diffs) if diffs else None
    worst=max(diffs) if diffs else None
    return {"overlap_count":len(diffs),"median_close_difference_pips":round(med,3) if med is not None else None,
            "max_close_difference_pips":round(worst,3) if worst is not None else None,
            "qualified":len(diffs)>=MIN_OVERLAP and med<=MAX_MEDIAN_PIPS and worst<=MAX_SINGLE_PIPS,
            "thresholds":{"min_overlap":MIN_OVERLAP,"median_max_pips":MAX_MEDIAN_PIPS,"single_max_pips":MAX_SINGLE_PIPS}}

def reconcile(primary,meta,reference,refmeta,now):
    refmeta={**refmeta,"overlap":qualify(primary,reference,now)}
    refmeta["source_age_minutes"]=round((now-p.stamp(refmeta["source_latest_utc"]))/60,1) if refmeta["source_latest_utc"] else None
    qualified=refmeta["overlap"]["qualified"]
    age=refmeta["source_age_minutes"]
    limit=90 if p.market(now) else 4320
    good=qualified and refmeta["source_responded"] and age is not None and age<=limit
    result=dict(primary)
    if good:
        # Only actual covered gaps within the currently probed reference window;
        # preserve original Yahoo data and first-seen timestamps.
        for t,v in reference.items():
            if t>=now-86400 and t not in result: result[t]=v
    added=len(result)-len(primary)
    refmeta["status"]="QUALIFIED_FRESH" if good else ("UNAVAILABLE" if not refmeta["source_responded"] else ("STALE" if age is not None and age>limit else "UNQUALIFIED"))
    refmeta["fallback_rows_added"]=added
    updated={**meta,"independent_reference":refmeta,"new_rows":meta["new_rows"]+added}
    if good:
        updated["source_responded"]=True
        updated["source_latest"]=max(x for x in [meta.get("source_latest"),refmeta["source_latest_utc"]] if x)
    return result,updated

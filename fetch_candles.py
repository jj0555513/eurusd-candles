#!/usr/bin/env python3
"""Fetch EURUSD 15m candles from Yahoo Finance and aggregate to higher UTC frames."""
import csv, datetime as dt, io, json, pathlib, sys, time, urllib.request
from collections import defaultdict

ROOT=pathlib.Path(__file__).resolve().parent
OUT=ROOT/"data"
URL="https://query1.finance.yahoo.com/v8/finance/chart/EURUSD=X?interval=15m&range=59d"
HEADERS={"User-Agent":"Mozilla/5.0 (compatible; EURUSD-candle-collector/1.0)","Accept":"application/json"}
FIELDS=["timestamp_utc","open","high","low","close","volume"]
def fetch():
    last=None
    for attempt in range(3):
        try:
            req=urllib.request.Request(URL,headers=HEADERS)
            with urllib.request.urlopen(req,timeout=25) as response:
                payload=json.load(response)
            if payload["chart"].get("error"): raise RuntimeError(str(payload["chart"]["error"]))
            item=payload["chart"]["result"][0]
            quote=item["indicators"]["quote"][0]
            result={}
            for i,ts in enumerate(item.get("timestamp",[])):
                vals=[quote[k][i] for k in ("open","high","low","close")]
                if any(v is None for v in vals):continue
                result[int(ts)]=[float(v) for v in vals]+[int((quote.get("volume") or [0]*len(item["timestamp"]))[i] or 0)]
            if not result:raise RuntimeError("No valid candles returned")
            return result
        except Exception as exc:
            last=exc
            time.sleep(2*(attempt+1))
    raise RuntimeError(f"Price source unavailable: {last}")
def group(rows,seconds):
    groups=defaultdict(list)
    for ts,vals in sorted(rows.items()):
        groups[(ts//seconds)*seconds].append((ts,vals))
    result={}
    for start,items in sorted(groups.items()):
        # Never include unfinished aggregate bars
        if start+seconds>int(dt.datetime.now(dt.timezone.utc).timestamp()):continue
        result[start]=[items[0][1][0],max(x[1][1] for x in items),min(x[1][2] for x in items),items[-1][1][3],sum(x[1][4] for x in items)]
    return result
def save(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    old={}
    if path.exists():
        with path.open(newline="") as f:
            for row in csv.DictReader(f):
                try:
                    stamp=int(dt.datetime.fromisoformat(row["timestamp_utc"].replace("Z","+00:00")).timestamp())
                    old[stamp]=[float(row[k]) for k in ("open","high","low","close")]+[int(float(row["volume"]))]
                except (ValueError,KeyError):continue
    old.update(rows)
    with path.open("w",newline="") as f:
        writer=csv.writer(f);writer.writerow(FIELDS)
        for ts,v in sorted(old.items()):
            stamp=dt.datetime.fromtimestamp(ts,dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            writer.writerow([stamp]+[round(x,6) for x in v[:4]]+[v[4]])
    return len(old)
def main():
    data=fetch()
    now=int(dt.datetime.now(dt.timezone.utc).timestamp())
    # Ignore still-forming 15m candles
    data={ts:v for ts,v in data.items() if ts+900<=now}
    if not data:raise RuntimeError("No completed 15-minute candles")
    counts={}
    for name,seconds in (("M15",900),("H1",3600),("H4",14400),("D1",86400)):
        rows=data if seconds==900 else group(data,seconds)
        counts[name]=save(OUT/f"EURUSD_{name}.csv",rows)
    latest=max(data)
    age_minutes=(now-latest)/60
    status={"generated_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"source":"Yahoo Finance chart EURUSD=X","source_url":URL,"time_basis":"UTC; H4 aligned 00/04/08/12/16/20 UTC; D1 UTC (not broker session)","last_completed_m15_utc":dt.datetime.fromtimestamp(latest,dt.timezone.utc).isoformat(),"age_minutes":round(age_minutes,1),"counts":counts,"warning":"Indicative Yahoo quotes; no bid/ask or execution guarantee. H1/H4/D1 aggregated from 15m. Holiday/weekend gaps and partial source coverage possible."}
    (OUT/"status.json").write_text(json.dumps(status,indent=2)+"\n")
    print(json.dumps(status,indent=2))
    if age_minutes>4320:raise RuntimeError("Latest candle more than 72h old")
if __name__=="__main__":
    main()

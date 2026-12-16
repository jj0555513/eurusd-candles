#!/usr/bin/env python3
"""Validate source M15 bars and publish only complete UTC-aligned aggregates."""
import csv
import datetime as dt
import json
import pathlib
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent
DATA = ROOT / "data"
VALID = DATA / "validated"
COLS = ["timestamp_utc", "open", "high", "low", "close", "volume"]
UTC = dt.timezone.utc

def iso(ts):
    return dt.datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

def load(path):
    rows = {}
    with path.open(newline="") as f:
        for r in csv.DictReader(f):
            try:
                t = int(dt.datetime.fromisoformat(r["timestamp_utc"].replace("Z", "+00:00")).timestamp())
                o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
                if t % 900 or not (0 < l <= min(o,c) <= max(o,c) <= h):
                    continue
                rows[t] = [o,h,l,c,int(float(r.get("volume") or 0))]
            except (ValueError, TypeError, KeyError):
                continue
    return rows

def write(name, rows):
    VALID.mkdir(parents=True, exist_ok=True)
    with (VALID / ("EURUSD_" + name + ".csv")).open("w", newline="") as f:
        w=csv.writer(f); w.writerow(COLS)
        for ts, values in sorted(rows.items()):
            w.writerow([iso(ts)] + [round(v,6) for v in values[:4]] + [values[4]])

def aggregate(source, period, now):
    buckets=defaultdict(dict)
    for ts, values in source.items():
        buckets[(ts//period)*period][ts]=values
    out={}
    skipped=0
    for start, bars in buckets.items():
        expected=range(start,start+period,900)
        if start+period > now or any(t not in bars for t in expected):
            skipped+=1
            continue
        sequence=[bars[t] for t in expected]
        out[start]=[sequence[0][0],max(v[1] for v in sequence),min(v[2] for v in sequence),sequence[-1][3],sum(v[4] for v in sequence)]
    return out,skipped

def main():
    now=int(dt.datetime.now(UTC).timestamp())
    raw=load(DATA/"EURUSD_M15.csv")
    m15={ts:v for ts,v in raw.items() if ts+900<=now}
    if not m15:
        raise RuntimeError("No valid completed M15 candles")
    age=(now-max(m15))/60
    # Freshness of data is evaluated separately from completeness; weekends can exceed 24h.
    # Trading hours approximation: FX normally opens Sunday 22:00 UTC and closes Friday 22:00 UTC.
    weekday = dt.datetime.fromtimestamp(now, UTC).weekday()
    hour = dt.datetime.fromtimestamp(now, UTC).hour
    market_open = (weekday < 4) or (weekday == 4 and hour < 22) or (weekday == 6 and hour >= 22)
    freshness_limit = 90 if market_open else 4320
    fresh = age <= freshness_limit
    if not fresh:
        raise RuntimeError(f"STALE_SOURCE: latest M15 is {age:.1f} minutes old (limit {freshness_limit}); refusing validated publication")
    write("M15",m15)
    counts={"M15":len(m15)}
    skipped={}
    for name,seconds in (("H1",3600),("H4",14400),("D1",86400)):
        rows,excluded=aggregate(m15,seconds,now)
        write(name,rows)
        counts[name]=len(rows)
        skipped[name]=excluded
    report={
        "validated_at_utc":iso(now),
        "source":"Yahoo Finance EURUSD=X M15 via fetch_candles.py",
        "last_m15_utc":iso(max(m15)),
        "m15_age_minutes":round(age,1),
        "counts":counts,
        "excluded_incomplete_buckets":skipped,
        "market_open_approx":market_open,
        "freshness_limit_minutes":freshness_limit,
        "status":"PASS",
        "note":"Only complete UTC-aligned buckets with every 15m interval present. D1 UTC is not broker NY-close. Historical gaps excluded; volume often zero. Indicative quotes, not execution prices."
    }
    (VALID/"quality.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__":
    main()

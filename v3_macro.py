"""Official public rates and COT snapshot; failures explicitly reported."""
import csv, datetime as dt, io, json, math, re, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
import v3_pipeline as p
FRED="https://fred.stlouisfed.org/graph/fredgraph.csv?id="
BBK="https://api.statistiken.bundesbank.de/rest/data/BBSSY/"
CFTC="https://publicreporting.cftc.gov/resource/6dca-aqww.json?"
def download(url):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"*/*"})
    with urllib.request.urlopen(req,timeout=18) as r: return r.read().decode("utf-8-sig")
def number(x):
    v=float(x)
    if not math.isfinite(v): raise ValueError("not finite")
    return v
def rate_rows(text,series=None):
    out={}
    for delim in (",",";","\t"):
        for row in csv.reader(io.StringIO(text),delimiter=delim):
            # FRED and conventional Bundesbank CSV: date then observation.
            if len(row)>=2 and re.fullmatch(r"\d{4}-\d{2}-\d{2}",row[0].strip()):
                try: out[row[0].strip()]=number(row[1])
                except (ValueError,TypeError): pass
        if out: return out
        # SDMX CSV: explicit time and OBS_VALUE headers.
        for row in csv.DictReader(io.StringIO(text),delimiter=delim):
            cols={k.strip().upper():v for k,v in row.items() if k is not None}
            d=cols.get("TIME_PERIOD","")
            try:
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}",d): out[d]=number(cols["OBS_VALUE"])
            except (ValueError,KeyError,TypeError): pass
        if out: return out
    raise ValueError("no recognized dated rate observations")
def rates(url,now):
    rows=rate_rows(download(url)); today=p.iso(now)[:10]
    rows={d:v for d,v in rows.items() if d<=today}
    if not rows: raise ValueError("no nonfuture observations")
    return [{"date":d,"percent":v} for d,v in sorted(rows.items())[-15:]]
def cot(url,now):
    data=json.loads(download(url)); out=[]
    for row in data:
        if row.get("cftc_contract_market_code")!="099741": raise ValueError("wrong contract")
        d=row["report_date_as_yyyy_mm_dd"][:10]
        if d>p.iso(now)[:10]: raise ValueError("future report date")
        l=int(row["noncomm_positions_long_all"]); s=int(row["noncomm_positions_short_all"])
        if min(l,s)<0: raise ValueError("negative COT count")
        out.append({"positions_date":d,"long":l,"short":s,"net":l-s,"publication_time":None,"classification":"Legacy futures only / non-commercial"})
    if not out: raise ValueError("empty COT response")
    return out
def treasury_rows(text,field,now):
    out={}
    for entry in ET.fromstring(text).iter():
        if entry.tag.rsplit("}",1)[-1]!="properties": continue
        vals={x.tag.rsplit("}",1)[-1]:x.text for x in entry}
        date=(vals.get("NEW_DATE") or "")[:10]
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}",date) and date<=p.iso(now)[:10]:
                out[date]=number(vals[field])
        except (TypeError,ValueError,KeyError): continue
    if not out: raise ValueError("no Treasury "+field+" observations")
    return [{"date":d,"percent":v} for d,v in sorted(out.items())[-15:]]
def run():
    now=int(time.time()); date=(dt.datetime.fromtimestamp(now,p.UTC)-dt.timedelta(days=45)).date().isoformat()
    specs={"US2Y":(FRED+"DGS2&cosd="+date,rates),"US10Y":(FRED+"DGS10&cosd="+date,rates),
           "DE2Y":(BBK+"D.REN.EUR.A610.000000WT0202.A?format=csv&lang=en&startPeriod="+date,rates),
           "DE10Y":(BBK+"D.REN.EUR.A630.000000WT1010.A?format=csv&lang=en&startPeriod="+date,rates),
           "COT":(CFTC+urllib.parse.urlencode({"$where":"cftc_contract_market_code='099741'","$order":"report_date_as_yyyy_mm_dd DESC","$limit":4}),cot)}
    def get(item):
        name,(url,fn)=item; errors=[]
        for _ in range(2):
            try:
                rows=fn(url,now)
                return name,{"status":"OK","source":url,"observed_at_utc":p.iso(int(time.time())),"rows":rows}
            except Exception as e: errors.append(type(e).__name__+": "+str(e)[:150])
        return name,{"status":"UNAVAILABLE","source":url,"errors":errors}
    with ThreadPoolExecutor(max_workers=5) as pool: out=dict(pool.map(get,specs.items()))
    failed=[n for n in ("US2Y","US10Y") if out[n]["status"]!="OK"]
    if failed:
        url="https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value="+p.iso(now)[:4]
        try:
            raw=download(url)
            for n in failed:
                try:
                    rows=treasury_rows(raw,{"US2Y":"BC_2YEAR","US10Y":"BC_10YEAR"}[n],now)
                    out[n]={"status":"OK","source":url,"observed_at_utc":p.iso(int(time.time())),"rows":rows,"fallback_from":out[n]}
                except Exception as e: out[n]["treasury_error"]=str(e)[:150]
        except Exception as e:
            for n in failed: out[n]["treasury_error"]=str(e)[:150]
    p.js(p.DATA/"macro.json",{"version":"V3","collector_revision":2,"retrieved_at_utc":p.iso(int(time.time())),"sources":out,
         "note":"Daily observations and weekly COT, not live yields. COT publication timestamp not inferred. News and central bank releases verified separately by scheduled task."})
if __name__=="__main__": run()

"""Public BLS releases, with a no-key BLS series fallback. Research only."""
import datetime as dt, html.parser, json, math, re, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import v3_pipeline as p

CPI_URL="https://www.bls.gov/news.release/cpi.htm"
EMP_URL="https://www.bls.gov/news.release/empsit.htm"
API_URL="https://api.bls.gov/publicAPI/v1/timeseries/data/"
CPI_IDS={"CPI_YOY":"CUUR0000SA0","CPI_MOM":"CUSR0000SA0","CORE_CPI_YOY":"CUUR0000SA0L1E","CORE_CPI_MOM":"CUSR0000SA0L1E"}
EMP_IDS={"NFP":"CES0000000001","UNEMPLOYMENT":"LNS14000000"}
ALL={**CPI_IDS,**EMP_IDS}
GROUPS={"BLS_CPI":(CPI_URL,CPI_IDS),"BLS_EMPLOYMENT":(EMP_URL,EMP_IDS)}

class PageText(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.parts=[];self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style"): self.skip+=1
    def handle_endtag(self,tag):
        if tag in ("script","style") and self.skip: self.skip-=1
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)
def plain(raw):
    h=PageText();h.feed(raw);return re.sub(r"\s+"," "," ".join(h.parts)).strip()
def request(url,body=None):
    req=urllib.request.Request(url,data=body,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json,text/html,*/*","Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=15) as r:return r.read().decode("utf-8-sig")
def month(s):
    return dt.datetime.strptime(s.title(),"%B %Y").strftime("%Y-%m")
def release_date(text,now):
    m=re.search(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?\s*\(ET\)\s*\w+,\s*([A-Za-z]+ \d{1,2},\s*\d{4})",text,re.I)
    if not m: raise ValueError("missing BLS release embargo time")
    d=dt.datetime.strptime(m[4],"%B %d, %Y").replace(hour=int(m[1])%12+(12 if m[3].lower()=="p" else 0),minute=int(m[2]),tzinfo=p.NY)
    t=int(d.timestamp())
    if t>now: raise ValueError("future release time")
    return p.iso(t)
def movement(text,pattern):
    # Read published rounded percentage, never approximate from unrelated periods.
    m=re.search(pattern+r"\s+(?:(?:was|were)\s+)?(increased|decreased|rose|fell|declined|dropped|unchanged)(?:\s+by)?(?:\s+([\d.]+)\s+percent)?",text,re.I)
    if not m:return None
    if m[1].lower()=="unchanged":return 0.0
    if m[2] is None:return None
    n=float(m[2]);return -n if m[1].lower() in ("decreased","fell","declined","dropped") else n
def parsed_release(raw,group,now):
    text=plain(raw)
    title="CONSUMER PRICE INDEX" if group=="BLS_CPI" else "THE EMPLOYMENT SITUATION"
    m=re.search(title+r"\s*[-–—]\s*([A-Z]+ \d{4})",text,re.I)
    if not m: raise ValueError("missing release observation month")
    period=month(m[1]);published=release_date(text,now)
    if period>=published[:7]:raise ValueError("observation not before publication")
    # Focus on the narrative after its heading, not navigation or tables.
    text=text[m.end():]
    if group=="BLS_CPI":
        vals={"CPI_MOM":movement(text,r"(?:CPI-U\)|Consumer Price Index for All Urban Consumers)"),
              "CPI_YOY":movement(text,r"(?:[Oo]ver the last 12 months,? the all items index|[Tt]he all items index)"),
              "CORE_CPI_MOM":movement(text,r"(?:[Tt]he index for all items less food and energy)"),
              "CORE_CPI_YOY":movement(text,r"(?:[Tt]he all items less food and energy index)")}
        # Ensure annual numbers are explicitly linked to annual horizon.
        annual=re.search(r"over the last 12 months,? the all items index\s+(increased|decreased|rose|fell)\s+([\d.]+)\s+percent",text,re.I)
        vals["CPI_YOY"]=(-1 if annual[1].lower() in ("decreased","fell") else 1)*float(annual[2]) if annual else None
        core=re.search(r"all items less food and energy index\s+(increased|decreased|rose|fell)\s+([\d.]+)\s+percent\s+(?:over the year|over the last 12 months|for the 12 months)",text,re.I)
        vals["CORE_CPI_YOY"]=(-1 if core[1].lower() in ("decreased","fell") else 1)*float(core[2]) if core else None
    else:
        first=re.search(r"total nonfarm payroll employment\b[^.]{0,180}",text,re.I)
        s=first[0] if first else ""
        n=re.search(r"\(([+-]?\d[\d,]*)\)",s)
        if n: nfp=int(n[1].replace(",",""))
        else:
            n=re.search(r"(increased|rose|grew|decreased|fell|declined)\s+by\s+(\d[\d,]*)",s,re.I)
            nfp=(1 if n[1].lower() in ("increased","rose","grew") else -1)*int(n[2].replace(",","")) if n else None
        u=re.search(r"unemployment rate\b[^.]{0,90}?(?:at|to|was|of)\s+(\d+(?:\.\d+)?)\s+percent",text,re.I)
        vals={"NFP":nfp,"UNEMPLOYMENT":float(u[1]) if u else None}
    return period,published,vals
def series_results(raw,now):
    obj=json.loads(raw)
    if obj.get("status")!="REQUEST_SUCCEEDED":raise ValueError("BLS API request not succeeded")
    results=obj["Results"];sets=results if isinstance(results,list) else [results]
    series={};today=dt.datetime.fromtimestamp(now,p.UTC).strftime("%Y-%m")
    for r in sets:
        for s in r.get("series",[]):
            sid=s["seriesID"];obs={}
            if sid not in ALL.values():continue
            for row in s["data"]:
                try:
                    period=row["year"]+"-"+row["period"][1:]
                    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",period) or period>=today:continue
                    v=float(row["value"])
                    if math.isfinite(v):obs[period]=v
                except (ValueError,KeyError,TypeError):continue
            series[sid]=obs
    return series
def prior(period,n):
    y,m=map(int,period.split("-"));k=y*12+m-1-n
    return f"{k//12:04d}-{k%12+1:02d}"
def derive(metric,obs,period):
    if period not in obs:return None
    v=obs[period]
    if metric=="UNEMPLOYMENT":return v
    prev=obs.get(prior(period,12 if metric.endswith("YOY") else 1))
    if prev is None:return None
    if metric=="NFP":return round((v-prev)*1000)
    return round((v/prev-1)*100,1) if prev>0 else None
def unit(metric):
    return "jobs" if metric=="NFP" else "percent"

def run(now=None,fetcher=request):
    now=int(time.time()) if now is None else now
    def acquire(item):
        name,(url,ids)=item
        try:
            period,published,vals=parsed_release(fetcher(url),name,now)
            return name,{"status":"OK" if all(v is not None for v in vals.values()) else "PARTIAL","source":url,"observation_month":period,
                         "publication_utc":published,"retrieved_at_utc":p.iso(int(time.time())),
                         "rows":[{"name":k,"value":v,"unit":unit(k),"observation_month":period,"publication_utc":published,"source":url} for k,v in vals.items()]}
        except Exception as e:
            return name,{"status":"UNAVAILABLE","source":url,"errors":[type(e).__name__+": "+str(e)[:150]],"rows":[]}
    with ThreadPoolExecutor(max_workers=2) as pool: out=dict(pool.map(acquire,GROUPS.items()))
    missing=[k for k,g in out.items() if g["status"]!="OK"]
    if missing:
        try:
            # One no-key request for all needed series; never use previous month as substitute for a missing value.
            ids=list({sid for g in missing for sid in GROUPS[g][1].values()})
            series=series_results(fetcher(API_URL,json.dumps({"seriesid":ids}).encode()),now)
            for name in missing:
                z=out[name];metrics=GROUPS[name][1];existing={r["name"]:r for r in z["rows"]};api_periods=[d for sid in metrics.values() for d in series.get(sid,{})]
                period=z.get("observation_month") or max(api_periods,default=None)
                rows=[]
                for k,sid in metrics.items():
                    old=existing.get(k)
                    if old and old["value"] is not None: rows.append(old);continue
                    v=derive(k,series.get(sid,{}),period) if period else None
                    rows.append({"name":k,"value":v,"unit":unit(k),"observation_month":period,
                                 "publication_utc":None,"source":API_URL,"series_id":sid})
                z.update(rows=rows,observation_month=period,api_source=API_URL,
                         retrieved_at_utc=p.iso(int(time.time())),status="OK" if all(r["value"] is not None for r in rows) else ("PARTIAL" if any(r["value"] is not None for r in rows) else "UNAVAILABLE"))
        except Exception as e:
            for name in missing:out[name]["api_error"]=type(e).__name__+": "+str(e)[:150]
    return out

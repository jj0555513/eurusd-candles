import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import v3_pipeline as p
import v3_research as r
import v3_macro as m

N=p.stamp("2026-12-18T10:00:00Z")
V=[1.1000,1.1010,1.0990,1.1001,0]
def bar(t,v=V): return (v,t+900,"fixture")
def sample(start,end): return {t:bar(t) for t in range(start,end,900) if p.market(t)}
class TestV3(unittest.TestCase):
    def test_cutoff_and_incomplete(self):
        self.assertFalse(p.valid(p.START-900,V,N))
        self.assertFalse(p.valid(N,V,N))
        self.assertTrue(p.valid(N-900,V,N))
    def test_gap_and_closed_market(self):
        start=p.stamp("2026-12-18T04:00:00Z")
        rows=sample(start,start+3600); del rows[start+1800]
        self.assertEqual(p.aggregate(rows,3600,N)[0],{})
        self.assertEqual(p.missing(rows,start,start+3600),[start+1800])
        sat=p.stamp("2026-12-19T00:00:00Z");self.assertEqual(p.missing({},sat,sat+3600),[])
    def test_dst(self):
        self.assertTrue(p.market(p.stamp("2027-07-04T21:00:00Z")))
        self.assertFalse(p.market(p.stamp("2027-07-04T20:45:00Z")))
    def test_failover_and_append_only(self):
        t=N-900; old={t-900:bar(t-900)}
        def get(symbol,host,now):
            if host=="query1": raise OSError("fixture")
            return {p.START-900:V,t-900:[1.1,1.2,1.0,1.1,0],t:V}
        rows,meta=p.collect("EURUSD=X",old,N,get,lambda:N)
        self.assertEqual(rows[t-900],old[t-900])
        self.assertEqual(meta["revisions_not_overwritten"],1)
        self.assertEqual(meta["new_rows"],1)
        self.assertNotIn(p.START-900,rows)
        self.assertEqual(rows[t][2],"yahoo:query2")
    def test_warmup_not_failure(self):
        rows=sample(p.START,N)
        q,frames=p.audit(rows,{"source_responded":True,"source_latest":p.iso(N-900)},N)
        self.assertEqual(q["status"],"WARMUP")
        self.assertEqual(q["freshness_status"],"PASS")
        self.assertEqual(frames["D1"],{})
    def test_failed_source_fails_even_if_cached_fresh(self):
        q,_=p.audit(sample(p.START,N),{"source_responded":False},N)
        self.assertEqual(q["status"],"FAIL")
        self.assertIn("SOURCE_UNAVAILABLE",q["errors"])
    def test_fresh_gap_blocks(self):
        rows=sample(p.START,N);del rows[N-1800]
        q,_=p.audit(rows,{"source_responded":True,"source_latest":p.iso(N-900)},N)
        self.assertIn("RECENT_SESSION_GAPS",q["errors"])
    def test_pipeline_reads_only_v3_and_outage_published(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,"DATA",Path(tmp)):
            def f(symbol,host,now): return {t:v[0] for t,v in sample(p.START,now).items()}
            q=p.run(N,f,lambda:N)
            self.assertEqual(q["status"],"WARMUP")
            self.assertEqual(len(p.load(p.DATA/"EURUSD_M15.csv",N)),len(sample(p.START,N)))
            def outage(*args): raise OSError("fixture outage")
            q=p.run(N+60,outage,lambda:N+60)
            self.assertEqual(json.loads((p.DATA/"quality.json").read_text())["status"],"FAIL")
            self.assertEqual(q["counts"]["M15"],len(sample(p.START,N)))
    def test_forward_publication_anchor(self):
        issue=p.stamp("2026-12-18T05:01:00Z")
        published=p.stamp("2026-12-18T05:16:00Z")
        entry=p.stamp("2026-12-18T05:30:00Z"); end=entry+4*3600
        rows=sample(entry,end)
        record={"version":"V3","issued_utc":p.iso(issue),"directions":{"4":"UP","12":"WAIT","24":"DOWN"}}
        before=r.score(record,rows,end-1,published)
        self.assertEqual(before["horizons"]["4"]["status"],"pending")
        after=r.score(record,rows,end,published)
        self.assertEqual(after["entry_utc"],p.iso(entry))
        self.assertEqual(after["horizons"]["4"]["status"],"scored")
        self.assertEqual(after["horizons"]["12"]["status"],"abstained")
        del rows[entry]
        self.assertEqual(r.score(record,rows,end,published)["horizons"]["4"]["status"],"pending_gap")
    def test_reject_prior_records_and_empty_backtest(self):
        self.assertEqual(r.backtest({})["status"],"INSUFFICIENT_SAMPLE")
        self.assertFalse(r.backtest({})["approved"])
        with self.assertRaises(ValueError): r.score({"version":"V2"},{},N,N)
    def test_macro_parse_missing_not_zero(self):
        self.assertEqual(m.rate_rows("observation_date,DGS2\n2026-12-17,3.2\n2026-12-18,.\n"),{"2026-12-17":3.2})
        self.assertEqual(m.rate_rows("KEY;TIME_PERIOD;OBS_VALUE\nx;2026-12-17;2.1\n"),{"2026-12-17":2.1})
        with self.assertRaises(ValueError): m.rate_rows("unavailable")
    def test_treasury_xml(self):
        xml='<feed xmlns:m="urn:m" xmlns:d="urn:d"><entry><m:properties><d:NEW_DATE>2026-12-17T00:00:00</d:NEW_DATE><d:BC_2YEAR>4.8</d:BC_2YEAR><d:BC_10YEAR>5.0</d:BC_10YEAR></m:properties></entry></feed>'
        self.assertEqual(m.treasury_rows(xml,"BC_2YEAR",N),[{"date":"2026-12-17","percent":4.8}])

class TestIndependentAndEconomy(unittest.TestCase):
    def test_duka_tick_decode_and_incomplete(self):
        import v3_independent as d, lzma, struct
        hour=p.stamp("2026-12-18T09:00:00Z")
        ticks=[(ms,110002,110000,1.0,1.0) for ms in range(1000,900000,30000)]
        ticks += [(900000+ms,110004,110002,1.0,1.0) for ms in range(1000,450000,30000)]
        raw=lzma.compress(b"".join(struct.pack(">IIIff",*t) for t in ticks))
        rows=d.decode(raw,hour,N)
        self.assertEqual(list(rows),[hour])
        self.assertAlmostEqual(rows[hour][0],1.10001)
        self.assertEqual(rows[hour][4],0)
        self.assertEqual(d.decode(raw,hour,hour+800),{})
        self.assertEqual(d.decode(raw,p.START//3600*3600-3600,N),{})
    def test_duka_require_fresh_overlap_and_no_overwrite(self):
        import v3_independent as d
        primary={t:(V,N,"yahoo:query1") for t in range(N-10*900,N-900,900)}
        ref={t: (V,N,"dukascopy:tick_midpoint") for t in range(N-10*900,N,900)}
        meta={"source_responded":False,"source_latest":None,"new_rows":0}
        rmeta={"source_responded":True,"source_latest_utc":p.iso(N-900)}
        out,info=d.reconcile(primary,meta,ref,rmeta,N)
        self.assertEqual(len(out),len(primary)+1)
        self.assertTrue(info["source_responded"])
        self.assertEqual(out[N-1800],primary[N-1800])
        self.assertEqual(out[N-900][2],"dukascopy:tick_midpoint")
        out,info=d.reconcile({},meta,ref,rmeta,N)
        self.assertEqual(out,{})
        self.assertEqual(info["independent_reference"]["status"],"UNQUALIFIED")
        bad={t:([1.12,1.13,1.11,1.12,0],N,"dukascopy:tick_midpoint") for t in ref}
        out,info=d.reconcile(primary,meta,bad,rmeta,N)
        self.assertEqual(out,primary)
    def test_bls_releases_and_missing(self):
        import v3_econ as e
        cpi="""<p>8:30 a.m. (ET) Thursday, December 10, 2026</p>
         CONSUMER PRICE INDEX – NOVEMBER 2026
         Consumer Price Index for All Urban Consumers (CPI-U) decreased 0.1 percent in November.
         Over the last 12 months, the all items index increased 3.7 percent.
         The index for all items less food and energy rose 0.2 percent in November.
         The all items less food and energy index rose 2.9 percent over the year."""
        emp="""8:30 a.m. (ET) Friday, December 4, 2026
         THE EMPLOYMENT SITUATION - NOVEMBER 2026
         Total nonfarm payroll employment was essentially unchanged in November (-6,000), and the unemployment rate changed little at 4.0 percent."""
        period,issued,vals=e.parsed_release(cpi,"BLS_CPI",N)
        self.assertEqual((period,issued),("2026-11","2026-12-10T13:30:00Z"))
        self.assertEqual(vals,{"CPI_MOM":-.1,"CPI_YOY":3.7,"CORE_CPI_MOM":.2,"CORE_CPI_YOY":2.9})
        self.assertEqual(e.parsed_release(emp,"BLS_EMPLOYMENT",N)[2],{"NFP":-6000,"UNEMPLOYMENT":4.0})
        self.assertIsNone(e.derive("CPI_YOY",{"2026-11":120,"2025-10":100},"2026-11"))
        self.assertEqual(e.derive("NFP",{"2026-11":100,"2026-10":106},"2026-11"),-6000)
        with self.assertRaises(ValueError):e.parsed_release("access denied","BLS_CPI",N)
    def test_reference_outage_probe_budget(self):
        import v3_independent as d
        calls=[]
        def down(url):
            calls.append(url)
            raise OSError("fixture")
        rows,meta=d.collect(N,{},down,lambda:N)
        self.assertEqual(rows,{})
        self.assertFalse(meta["source_responded"])
        self.assertEqual(len(calls),4)
        self.assertTrue(all("/08h_ticks.bi5" in x or "/09h_ticks.bi5" in x for x in calls))
    def test_reference_quote_not_candle(self):
        import v3_independent as d
        payload={"symbol":"EURUSD","timestamp":p.iso(N-30),"bid":1.1000,"ask":1.1002,"mid":1.1001,
                 "source":"MT5 example fixture","marketState":"open","stale":False}
        self.assertEqual(d.quote(N,lambda url:payload,lambda:N)["status"],"FRESH")
        self.assertEqual(d.quote(N,lambda url:{**payload,"timestamp":p.iso(N-301)},lambda:N)["status"],"UNAVAILABLE")
        self.assertEqual(d.quote(N,lambda url:{**payload,"source":"Yahoo Finance"},lambda:N)["status"],"UNAVAILABLE")
    def test_cot_schedule_not_actual(self):
        self.assertEqual(m.cot_schedule("2026-12-14"),"2026-12-16T20:30:00Z")
        self.assertIsNone(m.cot_schedule("2027-01-04"))

if __name__=="__main__":unittest.main()


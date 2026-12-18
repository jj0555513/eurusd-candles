# EUR/USD Central Intelligence V3

Start: 2026-12-18 00:00 Asia/Riyadh (2026-12-17 21:00 UTC). V3 never reads the legacy data directory or past backtest. Existing legacy files remain intact. The source can supply earlier candles from the start date, but each row records when first acquired; rows are not silently overwritten. Future observations and pre-start bars are rejected.

- `v3/data/EURUSD_M15.csv`: primary indicative Yahoo candle history, with first-seen UTC and origin.
- `v3/data/EURUSD_H1.csv`, `EURUSD_H4.csv`, `EURUSD_D1.csv`: full UTC buckets only, session edges excluded (D1 is not NY close).
- `v3/data/quality.json`: FAIL on stale/failed source or recent open-session gaps, WARMUP on insufficient frame history; WARMUP is not an actionable signal. Recompute age against real time, never trust stale PASS. Market hours approximate, holiday gaps not inferred.
- `v3/data/snapshot.json`: recent bars and related GBPUSD/DXY, for technical comparison only. Yahoo query2 is an alternate endpoint, not an independent provider. The isolated EURUSD_DUKASCOPY_M15.csv stores independent hourly archived tick-derived midpoint M15 bars only; quality.json records reference availability, staleness, overlap and conservative validation. With at least eight same-time Yahoo bars, median close difference <=5 pips and max <=15 pips, fresh complete reference bars can fill gaps without overwriting prior rows. The thresholds are engineering assumptions, not validated trading signals. If unavailable, stale or discrepant, do not fill. Dukascopy archive delay and access may vary; alternate hostname is same upstream, no live feed guarantee. An independent timestamped quote from the no-key biquote API is monitored separately: explicit source and strict five-minute freshness, never used to construct or fill candles (its OHLC may include Yahoo bootstrap).
- `v3/data/macro.json`: FRED (US Treasury fallback), Bundesbank, CFTC and BLS official snapshots; BLS CPI/core CPI, payroll change and unemployment, with original release time and observation month, public BLS series fallback. Missing values remain null. COT actual publication timestamp remains unknown unless independently verified; first observed and scheduled release times are distinct. CFTC began semiweekly releases Dec 16, 2026; the verified December calendar is encoded and future dates require checking the CFTC calendar. News and central bank decisions separately verified by ChatGPT.
- `v3/data/backtest.json`: non-overlapping H1 momentum research benchmark. First-seen check excludes unavailable features. Chronological 70/30 split, no model fitting, two-pip illustrative cost, not approval.
- `v3/forecasts/*.json`: one immutable public-market-only forecast record per scheduled report; no personal details, account balances, secrets or private files. Never backdate. Include version, model, issued_utc, directions (4, 12, 24 keys each UP/DOWN/WAIT), facts (dated public sources), quality status, rationale, and missing inputs. Example schema (placeholder only, never a real forecast):

```json
{"version":"V3","model":"central_v3","issued_utc":"YYYY-MM-DDTHH:MM:SSZ","directions":{"4":"WAIT","12":"WAIT","24":"WAIT"},"facts":[],"quality_status":"WARMUP","rationale":"Insufficient history","missing":[]}
```

- `v3/data/forecast_evaluation.json`: actual result from next M15 open **after publication commit** to horizon end, using all real intervening candles. Missing candles/closures leave forecasts unscored; abstentions are not wins or losses. Directional accuracy and hypothetical net pips by horizon, not account performance. No actual trades.
- Collector schedule every 20 minutes on weekdays and Sunday reopening; GitHub scheduling is best effort, not an SLA. The ChatGPT reporting cadence stays every four hours. No premium runner, paid data subscription or extra task.
- Data and model remain research-only. No live recommendation without sufficient sample, independent evidence and appropriate risk controls.


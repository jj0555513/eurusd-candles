# EUR/USD Candle Collector
Automated OHLC snapshots for M15, H1, H4 and D1 using Yahoo Finance's indicative EURUSD=X chart endpoint.

## Setup
1. GitHub Settings → Actions → General → Workflow permissions: **Read and write permissions** if needed.
2. Open **Actions** → **Update EURUSD candles** → **Run workflow**.
3. Inspect **data/status.json** and CSV files. The workflow runs at minute 17 every four hours Monday–Friday (UTC).
4. GitHub scheduled workflows can be delayed or skipped; this is not an always-on market feed.

## Limitations
- Indicative Yahoo data; endpoint is unofficial, may fail, throttle or change.
- M15 source history ~59 days; existing CSV history is retained across runs.
- H1/H4/D1 are derived from available M15 bars, with UTC-aligned boundaries, not broker/NY-close bars.
- Aggregates can be incomplete if Yahoo returns missing 15m candles. Do not use for live orders without independent verification.
- GitHub Actions must be enabled; source data is **public if this repository is public**.
- This repository does not automatically feed the ChatGPT scheduled task. The task must explicitly retrieve the repository contents or a supported connector.

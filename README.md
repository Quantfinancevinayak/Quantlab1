# Quantlab1

A research platform for Indian equity data and reproducible backtesting. This repository contains the Phase 2 data foundation, Phase 3 strategy and signal backend, Phase 4 backtesting engine, Phase 5 validation diagnostics, and the first Phase 6 research dashboard.

## Implemented components

- `backend/app/models/research_data.py` defines shared securities, daily OHLCV, corporate actions, point-in-time index membership, and data-import audit records.
- `backend/app/data/providers.py` defines a provider boundary and the initial yfinance daily-bar implementation. `auto_adjust=False` is used; adjusted close and corporate actions are stored separately where supplied by the provider. Historical OHLC may still be split-adjusted by the source.
- `backend/app/services/price_ingestion.py` updates from the most recent stored date, re-fetches that date to capture provider corrections, and upserts by `(security_id, date)`.
- `backend/app/services/constituent_import.py` validates CSV membership intervals, records their source, and selects membership using the requested historical date. It never substitutes today's index members.
- `backend/app/services/security_master.py` imports exchange-qualified securities from a normalized CSV, allowing an Upstox instrument list to be transformed and imported without tying the database layer to that provider.
- `backend/app/research/indicators.py` contains a registry of causal daily-bar indicators and required-lookback metadata. `backend/app/research/signals.py` evaluates indicator, price, and constant comparisons into decision-date entry and exit signals.
- `backend/app/schemas/strategy.py` validates versioned visual-builder configurations. Saved configurations are managed through `/api/v1/strategies` and stored as JSON in PostgreSQL.
- `backend/data/universes/nifty500_user_seed.csv` contains the supplied 498 unique ticker symbols as immutable seed version `user-seed-498-v1`. `/api/v1/universes` reports it as incomplete and survivorship-biased. Later list corrections should create a new version; this current-only seed must not be treated as historical index membership.
- `backend/app/research/backtest.py` runs long-only daily simulations with quarterly or semiannual decisions, next-session open fills, cash accounting, configurable costs, corporate action events, daily holdings, and performance metrics. Optional end-of-window liquidation supports walk-forward fold boundaries. Results are persisted through `backend/app/services/backtest_service.py`.
- `backend/app/research/validation.py` provides chronological walk-forward selection, time-series and purged CV diagnostics, CPCV, CSCV PBO, DSR, and parameter sensitivity summaries. Validation output is persisted through `backend/app/services/validation_service.py`.
- `frontend/` contains the React, TypeScript, and Vite research dashboard. It connects to the FastAPI APIs for saved strategies, backtests, and validation runs.
- Alembic owns schema creation and later evolution. Application startup does not create or mutate tables.

The adjacent `Quantlab` repository has older `securities` and `stockprices` tables, but this project does not connect to or migrate them. Before importing legacy rows, compare their identifiers and price semantics, take a backup, and write a reviewed, explicit migration into the new schema. No existing database schema is overwritten here.

## Setup

1. Install Python 3.11 or newer and PostgreSQL 14 or newer.
2. From the repository root, create and install the project environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

   In VS Code, select `.venv/bin/python` (Windows: `.venv\Scripts\python.exe`) as the Python interpreter. NumPy and pandas are backend requirements for `app.research.validation` and `app.research.indicators`; install `requirements.txt` into the same interpreter selected in VS Code. If the IDE reports missing imports, use **Python: Select Interpreter** and choose this project's `.venv`. The SQLAlchemy model import error has the same cause: the IDE was using a Python environment where project requirements were not installed.

3. Copy `.env.example` to `.env` and set `DATABASE_URL` for your database. Do not commit `.env` or provider credentials.
4. From `backend/`, apply migrations and start the API:

   ```bash
   alembic upgrade head
   uvicorn app.main:app --reload
   ```

5. Open `/docs` for the API documentation.

6. In another terminal, start the Phase 6 frontend:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

   Open the Vite URL (usually `http://localhost:5173`). Copy `frontend/.env.example` to `frontend/.env.local` and set `VITE_API_BASE_URL` if the backend is not at `http://localhost:8000`; set backend `CORS_ORIGINS` in `.env` to include the frontend origin.

`POST /api/v1/data/download` accepts `{ "symbols": ["RELIANCE.NS"], "start_date": "2010-01-01" }`. `POST /api/v1/data/securities/import` accepts CSV bytes with `Content-Type: text/csv`, with required `symbol,exchange` and optional `company_name,isin,instrument_type` columns. `GET /api/v1/data/securities` lists imported instruments. `POST /api/v1/data/constituents/import` accepts CSV bytes with required `symbol,index_name,valid_from,source` and optional `valid_to,company_name,isin,exchange` columns. Dates use ISO `YYYY-MM-DD`; a blank `valid_to` means the membership interval is open-ended.

`GET /api/v1/data/status` reports security and price coverage, membership date ranges and counts, and recent ingestion records. Membership ranges only describe rows present; they do not prove complete history. Confirm source coverage before research use.

To add the supplied symbols to the security master, run from the repository root after starting the API:

```bash
curl -X POST http://localhost:8000/api/v1/data/securities/import \
  -H 'Content-Type: text/csv' \
  --data-binary @backend/data/universes/nifty500_user_seed.csv
```

Price history uses yfinance only for now. The Upstox code in the adjacent repository is not wired into this application. `POST /api/v1/data/download` is synchronous, so download a manageable symbol batch per request.

Phase 3 provides SMA, EMA, WMA, RSI, MACD, ATR, Bollinger bands, Keltner channels, Supertrend, Ichimoku conversion/base/cloud lines, ROC, momentum, volume SMA, rolling daily-bar VWAP, OBV, MFI, CMF, accumulation/distribution, CCI, Williams %R, stochastic, stochastic RSI, historical volatility, Parkinson volatility, relative strength versus a supplied benchmark series, and ADX. Rolling VWAP is a daily-bar proxy, not intraday session VWAP. Custom indicators, nested condition groups, and cross-sectional ranking are not implemented.

Conditions support price, indicator, or constant operands; `>`, `>=`, `<`, `<=`, `==`, crosses above, and crosses below. Each entry or exit set combines its conditions with AND or OR. Crosses use prior and current observations only. Signals are decision-date outputs; the backtest fills on a later bar when the decision uses that date's close.

## Phase 4: backtests

Create a strategy through `POST /api/v1/strategies`, then submit `POST /api/v1/backtests/run` with the strategy ID, date range, and optional portfolio and cost settings. Results are available from `/api/v1/backtests/{id}`, `/metrics`, `/equity-curve`, and `/trades`. The runner uses the configured strategy universe; current-only and incomplete membership warnings are stored with each run.

The default cash-equity cost profile uses 10 bps STT per side, 0.307 bps NSE transaction charges per side, 0.01 bps SEBI turnover fees, 1.5 bps stamp duty on buys, 18% GST on service charges, 3 bps illustrative brokerage capped at ₹20 per order, and 5 bps illustrative slippage per side. The exchange charge default follows the NSE circular effective March 1, 2026; the NSE fee and levy schedule lists delivery STT, buyer stamp duty, and SEBI turnover rates. Brokerage and slippage are assumptions and all values can be overridden per run. Review current rates and broker terms before research use: [NSE fee and levy schedule](https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies), [NSE transaction-charge circular](https://nsearchives.nseindia.com/content/circulars/FA73061.pdf).

Signals from a close fill at the next available session's open. The runner supports long-only holdings, whole shares by default, equal, volatility, and inverse-volatility weighting, maximum holdings/weight, and a configurable cash reserve. A maximum-holdings tie is resolved by symbol order until cross-sectional ranking is implemented. Dividends can be credited from imported corporate-action rows. yfinance OHLC is treated as split-adjusted; `prices_split_adjusted` is an explicit per-run setting for providers with different price semantics. Missing closes are carried forward and warned about; delisting recovery values are not inferred.

## Phase 5: validation and robustness

Validation endpoints accept IDs of completed backtests and persist each result as a `validation_run`:

- `POST /api/v1/validation/walk-forward` reruns each candidate on each chronological training window, selects using training returns only, then reruns the selected strategy on the later out-of-sample window with fresh cash. It liquidates holdings at the fold end and charges configured sell costs. Candidate runs must share portfolio and cost settings. Set `gap` to leave a cash buffer between train and test, `step_size` to control fold spacing, and `max_folds` to cap generated backtests.
- `POST /api/v1/validation/timeseries-cv` reports chronological folds for one fixed return stream. `POST /api/v1/validation/purged-cv` removes overlapping label intervals and applies an embargo. `POST /api/v1/validation/cpcv` evaluates combinatorial purged splits and reconstructs OOS paths.
- `POST /api/v1/validation/pbo` estimates CSCV probability of backtest overfitting across supplied candidate runs. `POST /api/v1/validation/dsr` reports a deflated Sharpe probability using the supplied number of strategy trials. `POST /api/v1/validation/parameter-sensitivity` compares saved runs by one strategy configuration parameter.
- `GET /api/v1/validation` lists recent analyses; `GET /api/v1/validation/{id}` returns a saved analysis and its results.

**How to interpret walk-forward:** the intended research process is chronological: choose/tune a strategy using only data before a cutoff, freeze that choice, then evaluate it on later unseen dates. The endpoint reruns candidates in each training window and the selected candidate in its test window, preserving next-session execution and charging liquidation costs at the end of each OOS fold. It stitches only OOS returns; any configured gaps are treated as cash with zero return. Keep a final period untouched until the end, and include every candidate actually explored to reduce selection bias. This is closer to a deployment replay, though it assumes each fold starts with fresh cash and liquidates at the end; it does not carry positions continuously across fold boundaries. Time-series CV, purged CV, and CPCV on saved strategy returns remain robustness diagnostics; they do not fit or validate an ML model. PBO and DSR depend on supplying the full number of candidates/trials actually explored.

## Phase 6: research dashboard

The first dashboard release includes an overview, visual indicator-to-constant rule builder with AND/OR logic, backtest runner, equity curve and core metrics, walk-forward replay form, validation diagnostics, and saved-run comparison. It consumes existing FastAPI endpoints and makes no assumptions about unavailable historical data. The universe selector and allocation selector currently show the default Nifty 500 seed and equal-weight model; changing those options in the UI is not yet available. Indicator-to-indicator rules, complete transaction-cost controls, monthly/sector analytics, exports, and continuous portfolio state across walk-forward folds remain later UI/engine work.

## Phase 7: Docker, verification, and deployment preparation

The root `docker-compose.yml` runs PostgreSQL 16, the FastAPI backend, and an Nginx-served production frontend. PostgreSQL data is stored in the named `quantlab-postgres` volume. The backend waits for database health, applies Alembic migrations before serving, and exposes `/ready` to report API plus database readiness. Nginx serves the dashboard and proxies `/api/` to FastAPI, avoiding browser CORS in the production Compose setup.

1. Copy `.env.example` to `.env`. Set a private `POSTGRES_PASSWORD` before using Compose beyond local development. The Compose fallback password is only for a local throwaway environment. Use a URL-safe password because Compose also inserts it into `DATABASE_URL`.
2. Run `docker compose up --build`. Open the dashboard at `http://localhost:8080`; API docs are at `http://localhost:8000/docs`. Stop with `docker compose down`. This keeps the database volume. `docker compose down -v` deletes that volume and all database contents.
3. Back up the database with `docker compose exec -T db pg_dump -Fc -U postgres quantlab > quantlab.dump`. Restore into a stopped or disposable database using `docker compose exec -T db pg_restore --clean --if-exists -U postgres -d quantlab < quantlab.dump`. Replace the database/user values if `.env` uses different names, and retain backups outside the container/volume.

For local development, run the backend and Vite server separately as described under Setup. `frontend/.env.example` points the browser to the local API. The production image builds the frontend assets and serves them with Nginx; it does not run the Vite development server.

The automated backend suite uses SQLite and synthetic market data. It covers indicators/signals, ingestion, persistence, backtest execution, walk-forward splitting, purging, CPCV path reconstruction, PBO/DSR, and fold-end liquidation. Docker Compose health and migration behavior should also be checked on a host with Docker daemon access. This workspace's Docker CLI cannot access its daemon socket, so the full container startup could not be exercised here.

## Data limitations

- yfinance is an initial convenience provider, not a guarantee of complete, immutable, or licensed research data. Check symbols, gaps, corporate actions, and adjusted-close availability before using imported data.
- yfinance does not supply complete historical Nifty constituent membership or delisted-stock coverage. Import verified point-in-time membership CSVs. Runs with missing membership are flagged as incomplete by the backtest layer.
- This migration creates a new schema. It does not infer or transfer legacy `stockprices` data.
- Downloads currently run synchronously in the API request. Background job execution and progress polling are later work; keep requests small for now.

## Checks

Run the unit tests from the repository root:

```bash
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests
```

The tests use SQLite and synthetic fixtures; they do not verify live provider availability or a live PostgreSQL deployment.

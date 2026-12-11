# Quantlab1

Quantlab is a React and FastAPI research dashboard. The repository includes a shared snapshot of per-ticker daily prices in `data/market/` and a compressed snapshot of strategy, backtest, trade, portfolio, and validation history in `backend/data/seed/experiment_history.json.gz`. Docker mirrors prices into PostgreSQL for indexed backtest, preflight, and validation queries, then restores the experiment snapshot into a new local database. `POST /api/v1/backtests/run` queues work and returns a run ID; the worker reads stored prices only and never contacts Yahoo.

## Run locally

After cloning, from the repository root:

```bash
docker compose up --build
```

No `.env` setup, manual database migration, ticker import, or market-data upload is needed for the local setup. Compose uses its built-in local Postgres defaults and the committed `backend/data/ticker.txt` list. It starts PostgreSQL (`db`), the API, the backtest worker, and the frontend; migrations, local history sync, and experiment-history restore run automatically before the API becomes healthy. Open `http://localhost:8081` and `http://localhost:8001/docs`. Change `API_PORT` or `FRONTEND_PORT` in `.env` only if either host port is occupied; the frontend proxies API requests through its own container.

Each backend container start runs a price refresh before the API becomes healthy, so the backtest worker waits until the refresh is complete. The refresh reads only symbols from `backend/data/ticker.txt` (the Nifty 200 list plus `^NSEI`). A symbol with no local JSON file gets `yfinance.download(ticker, period="max", interval="1d")`; later starts fetch from its latest saved date, with a seven-calendar-day overlap to pick up recent corrections. It merges by date, validates OHLCV rows, and atomically replaces a JSON file only when prices changed. Changed or missing rows are synchronized into the local PostgreSQL database, and indicator snapshots use a bounded recent-history rebuild for updates. The committed JSON files provide the initial shared history; new downloads and backtests are local to each clone. The compressed experiment snapshot is restored only when a database has no backtest runs, preserving any existing local history. New backtest activity is stored in PostgreSQL and survives container rebuilds on that machine. A Yahoo failure keeps previous JSON history; failed symbols, rejected rows, incremental versus initial downloads, and coverage warnings appear in `data/market/manifest.json` and the `data_imports` record. The first start needs internet and can take tens of minutes for full history and indicator setup; later starts only fetch recent bars. Adjust concurrent downloads with `MARKET_DATA_DOWNLOAD_WORKERS` (1–8).

To run the API and frontend outside Compose, set `DATABASE_URL`, apply migrations from `backend/` with `alembic upgrade head`, then start `uvicorn app.main:app --reload`. Start a worker from `backend/` with `python -m app.worker` and the same database URL. In Compose, use host `db`, not `localhost`, for local PostgreSQL connections.

## Deploy on Render

The `render.yaml` Blueprint describes three services: the FastAPI API, a background backtest worker, and a static React frontend. It uses the existing hosted PostgreSQL database; it does not create a second database or copy market data. Connect the repository to Render and provide `DATABASE_URL` (pooled runtime URL), `DIRECT_DATABASE_URL` (direct migration URL), `CORS_ORIGINS` (the deployed frontend origin), and `VITE_API_BASE_URL` (the deployed API URL) when prompted. Keep credentials in Render environment settings. The API image applies Alembic migrations at startup and listens on Render's assigned port; the worker waits until the lifecycle migration is available before claiming jobs. The frontend rewrites client routes to `index.html`.

The Render Blueprint is deployment configuration only. Review the selected Render plans and hosted database connection settings before creating the services.

The database schema is defined by the Alembic migrations in `backend/alembic/versions/`; there is no preloaded SQL data dump. For Prisma Postgres, put its **pooled** connection string in `DATABASE_URL` and its **direct** string in `DIRECT_DATABASE_URL` in `.env`. The app accepts Prisma's `postgres://...?...sslmode=require` strings and selects the installed psycopg 3 driver. The API uses the pooled URL; long-running workers, Alembic, and the data-seed command use the direct URL. Keep both credentials private. When using the hosted URL with the standard Compose file, its local `db` container still starts but is unused by the application.

## Load data

For manual data refresh without Docker, put Yahoo tickers in `backend/data/ticker.txt`, one per line (commas and `#` comments are also accepted), then run:

```bash
cd backend
alembic upgrade head
python -m app.commands.refresh_local_market_data
```

The legacy `load_market_data` command still exists for an explicit full database replacement. The local refresh command does not delete historical prices or corporate actions. It writes exact, deduplicated OHLCV history as decimal-safe JSON and keeps the last saved copy when Yahoo is unavailable. Price checks reject missing/nonpositive OHLC values, impossible high/low relationships, negative volume, and duplicate dates. Normal weekends and exchange holidays are not treated as missing-data errors. `manifest.json` summarizes failed tickers, rejected rows, and the last available price date.

For Prisma Postgres, use its direct connection while loading the one-time dataset and running migrations, then deploy the app and workers with the pooled connection. Prisma provides separate pooled runtime and direct migration/admin URLs; the direct URL should not be used for normal app traffic. See [Prisma's connection guide](https://www.prisma.io/docs/postgres/database/connecting-to-your-database) for generating both URLs and [its database migration guide](https://www.prisma.io/docs/postgres/import-from-existing-database) for moving an existing PostgreSQL dataset.

Historical price reads in backtests remain bounded to the requested date range plus indicator warm-up; the worker does not redownload from Yahoo.

## Backtest flow

1. React saves strategy configuration through `/api/v1/strategies`.
2. React submits a backtest request. FastAPI persists a `queued` run and returns its ID.
3. The worker resolves the universe and queries bounded historical data from PostgreSQL, including indicator lookback data.
4. The worker reports its current phase and progress, and persists metrics, daily returns, trades, and optional positions. A queued or running job can be cancelled from the results view.
5. React polls `/api/v1/backtests/{id}` for progress and run provenance, then requests sampled equity data, paginated and filterable trades, and paginated rebalance selections as needed. Run detail includes a compact saved strategy snapshot and fingerprint; rebalance selections have their own paginated endpoint.

Before a run is queued, `/api/v1/backtests/preflight` reports stored ticker coverage, date spans, benchmark availability, quality warnings, and an approximate runtime range. Completed runs preserve a strategy snapshot and fingerprint, universe version, engine version, and a summary of the price data used so results can be reproduced and compared later.

## Portfolio Monte Carlo

The Backtest Results page can run a forward scenario analysis from a completed run. It defaults to 5,000 paths, a 1,260-trading-day (five-year) horizon, and 20-day circular blocks; the horizon can be set up to 2,520 trading days. The block bootstrap samples saved daily portfolio returns in contiguous blocks. Trading costs are already embedded in these returns. Results include terminal-value percentiles, loss probability, and maximum-drawdown percentiles. These are historical scenarios, not forecasts.

Time Series Split and Purged K-Fold reports include a robustness fingerprint: fold consistency, median out-of-sample return, and training-to-test Sharpe retention. “Robust across tested folds” is a heuristic requiring at least three folds and all three checks to pass; it is not a guarantee of future performance.

Market ingestion is independent from backtesting. Readiness checks execute `SELECT 1` against PostgreSQL. Price reads are centralized in `PriceRepository`, and the price table's unique constraint on `(security_id, date)` supports idempotent upserts.

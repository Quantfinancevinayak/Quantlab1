# Quantlab1

Quantlab is a React and FastAPI research dashboard. PostgreSQL stores securities, historical prices, strategies, backtest jobs, and results. `POST /api/v1/backtests/run` queues work and returns a run ID; a separate worker fetches only the selected securities and required date window from PostgreSQL, calculates indicators and runs the simulation. The dashboard polls job status and loads bounded metrics, sampled chart data, paginated trades, and date-specific positions through separate endpoints.

## Run locally

From the repository root:

```bash
docker compose up --build
```

Compose starts PostgreSQL (`db`), the API, the backtest worker, and the frontend. Alembic migrations run before the API starts. Open `http://localhost:8081` and `http://localhost:8001/docs`. Change `API_PORT` or `FRONTEND_PORT` in `.env` if either host port is occupied; the frontend proxies API requests through its own container.

To run the API and frontend outside Compose, set `DATABASE_URL`, apply migrations from `backend/` with `alembic upgrade head`, then start `uvicorn app.main:app --reload`. Start a worker from `backend/` with `python -m app.worker` and the same database URL. In Compose, use host `db`, not `localhost`, for local PostgreSQL connections.

## Deploy on Render

The `render.yaml` Blueprint describes three services: the FastAPI API, a background backtest worker, and a static React frontend. It uses the existing hosted PostgreSQL database; it does not create a second database or copy market data. Connect the repository to Render and provide `DATABASE_URL` (pooled runtime URL), `DIRECT_DATABASE_URL` (direct migration URL), `CORS_ORIGINS` (the deployed frontend origin), and `VITE_API_BASE_URL` (the deployed API URL) when prompted. Keep credentials in Render environment settings. The API image applies Alembic migrations at startup and listens on Render's assigned port; the worker waits until the lifecycle migration is available before claiming jobs. The frontend rewrites client routes to `index.html`.

The Render Blueprint is deployment configuration only. Review the selected Render plans and hosted database connection settings before creating the services.

The database schema is defined by the Alembic migrations in `backend/alembic/versions/`; there is no preloaded SQL data dump. For Prisma Postgres, put its **pooled** connection string in `DATABASE_URL` and its **direct** string in `DIRECT_DATABASE_URL` in `.env`. The app accepts Prisma's `postgres://...?...sslmode=require` strings and selects the installed psycopg 3 driver. The API uses the pooled URL; long-running workers, Alembic, and the data-seed command use the direct URL. Keep both credentials private. When using the hosted URL with the standard Compose file, its local `db` container still starts but is unused by the application.

## Load data

Market data is loaded by an operator into the shared PostgreSQL database. Put Yahoo tickers in `backend/data/ticker.txt`, one per line (commas and `#` comments are also accepted). Include `^NSEI` there if the backtests should have the NIFTY 50 benchmark. After confirming the list and database connection, run:

```bash
cd backend
alembic upgrade head
python -m app.commands.load_market_data
```

The importer calls `yfinance.download(ticker, period="max", interval="1d")` once per ticker, keeps available daily open/high/low/close/volume rows, and skips symbols whose downloads fail or return no usable rows. Adjusted close and corporate actions are not imported. Downloads are staged first; only after at least one ticker has usable rows does one transaction replace cloud historical prices, old actions, and derived indicator snapshots. If the ticker file is empty, all downloads fail, or the transaction fails, existing market data remains intact. Failed tickers and the final stored date range are recorded in `data_imports`. Use `--ticker-file` to point at another list and `--workers` to adjust concurrency. Ordinary users have no download or import controls, and backtests and research jobs read the shared stored database only.

For Prisma Postgres, use its direct connection while loading the one-time dataset and running migrations, then deploy the app and workers with the pooled connection. Prisma provides separate pooled runtime and direct migration/admin URLs; the direct URL should not be used for normal app traffic. See [Prisma's connection guide](https://www.prisma.io/docs/postgres/database/connecting-to-your-database) for generating both URLs and [its database migration guide](https://www.prisma.io/docs/postgres/import-from-existing-database) for moving an existing PostgreSQL dataset.

Historical price reads in backtests remain bounded to the requested date range plus indicator warm-up; the worker does not redownload from Yahoo.

## Backtest flow

1. React saves strategy configuration through `/api/v1/strategies`.
2. React submits a backtest request. FastAPI persists a `queued` run and returns its ID.
3. The worker resolves the universe and queries bounded historical data from PostgreSQL, including indicator lookback data.
4. The worker reports its current phase and progress, and persists metrics, daily returns, trades, and optional positions. A queued or running job can be cancelled from the results view.
5. React polls `/api/v1/backtests/{id}` for progress and run provenance, then requests sampled equity data, paginated and filterable trades, and paginated rebalance selections as needed. Run detail includes a compact saved strategy snapshot and fingerprint; rebalance selections have their own paginated endpoint.

Before a run is queued, `/api/v1/backtests/preflight` reports stored ticker coverage, date spans, benchmark availability, quality warnings, and an approximate runtime range. Completed runs preserve a strategy snapshot and fingerprint, universe version, engine version, and a summary of the price data used so results can be reproduced and compared later.

Market ingestion is independent from backtesting. Readiness checks execute `SELECT 1` against PostgreSQL. Price reads are centralized in `PriceRepository`, and the price table's unique constraint on `(security_id, date)` supports idempotent upserts.

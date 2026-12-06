# Quantlab1

Quantlab is a React and FastAPI research dashboard. PostgreSQL stores securities, historical prices, strategies, backtest jobs, and results. `POST /api/v1/backtests/run` queues work and returns a run ID; a separate worker fetches only the selected securities and required date window from PostgreSQL, calculates indicators and runs the simulation. The dashboard polls job status and loads bounded metrics, sampled chart data, paginated trades, and date-specific positions through separate endpoints.

## Run locally

From the repository root:

```bash
docker compose up --build
```

Compose starts PostgreSQL (`db`), the API, the backtest worker, the data ingestion worker, and the frontend. Alembic migrations run before the API starts. Open `http://localhost:8081` and `http://localhost:8001/docs`. Change `API_PORT` or `FRONTEND_PORT` in `.env` if either host port is occupied; the frontend proxies API requests through its own container.

To run the API and frontend outside Compose, set `DATABASE_URL`, apply migrations from `backend/` with `alembic upgrade head`, then start `uvicorn app.main:app --reload`. Start a worker from `backend/` with `python -m app.worker` and the same database URL. In Compose, use host `db`, not `localhost`, for PostgreSQL connections.

The database schema is defined by the Alembic migrations in `backend/alembic/versions/`; there is no preloaded SQL data dump. To use hosted PostgreSQL, set `DATABASE_URL` in `.env` to the provider's pooled connection URL with the SQLAlchemy driver scheme, for example `postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE?sslmode=require`. Set `DIRECT_DATABASE_URL` to its direct URL for Alembic migrations and database administration. The API and both workers use `DATABASE_URL`; Alembic prefers `DIRECT_DATABASE_URL`. Keep provider credentials private. Compose still starts its local `db` service, but the application uses the hosted database URL when one is configured.

## Load data

Historical data can be loaded with CSV imports at `POST /api/v1/data/securities/import` and `POST /api/v1/data/prices/import`, or by queuing the bundled universe at `POST /api/v1/data/download-universe`. Check progress at `GET /api/v1/data/imports/{import_id}`. The ingestion pipeline is yfinance/provider → downloader → cleaner → batched PostgreSQL upserts. Backtests never call yfinance; import the needed symbols and date coverage before submitting a run. Provider failures are recorded, and a run with no stored prices fails with a clear error.

## Backtest flow

1. React saves strategy configuration through `/api/v1/strategies`.
2. React submits a backtest request. FastAPI persists a `queued` run and returns its ID.
3. The worker resolves the universe and queries bounded historical data from PostgreSQL, including indicator lookback data.
4. The worker calculates and persists metrics, daily returns, trades, and optional positions.
5. React polls `/api/v1/backtests/{id}` for status, then requests only the views it needs: `/metrics`, sampled `/equity-curve`, sampled `/drawdown`, paginated `/trades?page=1`, or `/positions?date=YYYY-MM-DD`. Run details omit the full strategy payload and rebalance selections; selections have their own paginated endpoint.

Market ingestion is independent from backtesting. Readiness checks execute `SELECT 1` against PostgreSQL. Price reads are centralized in `PriceRepository`, and the price table's unique constraint on `(security_id, date)` supports idempotent upserts.

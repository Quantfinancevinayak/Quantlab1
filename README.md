# Quantlab1

Quantlab is a React and FastAPI research dashboard. PostgreSQL stores securities, historical prices, strategies, backtest jobs, and results. `POST /api/v1/backtests/run` queues work and returns a run ID; a separate worker fetches only the selected securities and required date window from PostgreSQL, calculates indicators and runs the simulation. The dashboard polls job status and loads bounded metrics, sampled chart data, paginated trades, and date-specific positions through separate endpoints.

## Run locally

From the repository root:

```bash
docker compose up --build
```

Compose starts PostgreSQL (`db`), the API, the backtest worker, and the frontend. Alembic migrations run before the API starts. Open `http://localhost:8081` and `http://localhost:8001/docs`. Change `API_PORT` or `FRONTEND_PORT` in `.env` if either host port is occupied; the frontend proxies API requests through its own container.

To run the API and frontend outside Compose, set `DATABASE_URL`, apply migrations from `backend/` with `alembic upgrade head`, then start `uvicorn app.main:app --reload`. Start a worker from `backend/` with `python -m app.worker` and the same database URL. In Compose, use host `db`, not `localhost`, for local PostgreSQL connections.

The database schema is defined by the Alembic migrations in `backend/alembic/versions/`; there is no preloaded SQL data dump. For Prisma Postgres, put its **pooled** connection string in `DATABASE_URL` and its **direct** string in `DIRECT_DATABASE_URL` in `.env`. The app accepts Prisma's `postgres://...?...sslmode=require` strings and selects the installed psycopg 3 driver. The API uses the pooled URL; long-running workers, Alembic, and the data-seed command use the direct URL. Keep both credentials private. When using the hosted URL with the standard Compose file, its local `db` container still starts but is unused by the application.

## Load data

Market data is loaded by an operator into the shared PostgreSQL database. The bundled seed has **498 equities** (plus the NIFTY index benchmark), not 500; the seed file is `backend/data/universes/nifty500_user_seed.csv`. To populate or replace the seed universe with five years of Upstox daily candles, add your current `UPSTOX_ACCESS_TOKEN` to the ignored local `.env`, make sure the database is reachable, then run:

```bash
cd backend
alembic upgrade head
python -m app.commands.load_market_data
```

The instrument key cache at `backend/data/universes/upstox_instrument_map.csv` was resolved from the supplied `NSE.json` master (dated 2026-08-19). It contains 472 exact NSE cash equity matches plus the NIFTY 50 index. The remaining 26 seed symbols are listed in `backend/data/universes/upstox_symbol_overrides.csv`; fill an alias only after verifying it represents the same security. The importer requests one five-year daily date range per instrument. It writes OHLCV candles and rebuilds indicator snapshots. Upstox daily candles do not include adjusted closes or corporate actions, so adjusted close is stored as close and old corporate-action records for the imported universe are removed when replacement succeeds. All candles are fetched and validated before a single database transaction replaces prior target-universe history; on a fetch or database failure, the old data remains intact. Prices are replaced only after all 499 instruments succeed. Use `--start-date` or `--end-date YYYY-MM-DD` to override the date range. Keep the token private; never commit it or paste it into chat. Ordinary users have no download or import controls, and provider download endpoints are not exposed by the API. CSV data-write endpoints return 403 unless `DATA_ADMIN_TOKEN` is configured and the operator sends it in `X-Data-Admin-Token`; leave it blank to disable those write endpoints. Backtests and research jobs read the shared stored database only.

For Prisma Postgres, use its direct connection while loading the one-time dataset and running migrations, then deploy the app and workers with the pooled connection. Prisma provides separate pooled runtime and direct migration/admin URLs; the direct URL should not be used for normal app traffic. See [Prisma's connection guide](https://www.prisma.io/docs/postgres/database/connecting-to-your-database) for generating both URLs and [its database migration guide](https://www.prisma.io/docs/postgres/import-from-existing-database) for moving an existing PostgreSQL dataset.

The operator importer uses Upstox. Its access token expires periodically and must be refreshed through your Upstox account before a later import.

## Backtest flow

1. React saves strategy configuration through `/api/v1/strategies`.
2. React submits a backtest request. FastAPI persists a `queued` run and returns its ID.
3. The worker resolves the universe and queries bounded historical data from PostgreSQL, including indicator lookback data.
4. The worker calculates and persists metrics, daily returns, trades, and optional positions.
5. React polls `/api/v1/backtests/{id}` for status, then requests only the views it needs: `/metrics`, sampled `/equity-curve`, sampled `/drawdown`, paginated `/trades?page=1`, or `/positions?date=YYYY-MM-DD`. Run details omit the full strategy payload and rebalance selections; selections have their own paginated endpoint.

Market ingestion is independent from backtesting. Readiness checks execute `SELECT 1` against PostgreSQL. Price reads are centralized in `PriceRepository`, and the price table's unique constraint on `(security_id, date)` supports idempotent upserts.

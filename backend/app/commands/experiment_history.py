"""Export or restore the portable backtest and validation history snapshot."""

from __future__ import annotations

import argparse
import gzip
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Date, DateTime, Numeric, func, select, text

from app.db.session import SessionLocal, engine
from app.models.research_data import (
    BacktestMetric,
    BacktestRun,
    DailyPortfolioReturn,
    PortfolioPosition,
    Security,
    Strategy,
    Trade,
    ValidationRun,
)

TABLES = (
    Security,
    Strategy,
    BacktestRun,
    BacktestMetric,
    DailyPortfolioReturn,
    PortfolioPosition,
    Trade,
    ValidationRun,
)
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "seed" / "experiment_history.json.gz"


def _encode(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unsupported snapshot value: {type(value).__name__}")


def export_snapshot(path: Path) -> int:
    payload = {model.__tablename__: [] for model in TABLES}
    with SessionLocal() as session:
        for model in TABLES:
            for row in session.scalars(select(model).order_by(model.id)):
                payload[model.__tablename__].append(
                    {column.name: getattr(row, column.name) for column in model.__table__.columns}
                )
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as output:
        json.dump(payload, output, default=_encode, separators=(",", ":"), sort_keys=True)
    return sum(len(rows) for rows in payload.values())


def _decode_rows(model, rows):
    decoded = []
    for row in rows:
        values = dict(row)
        for column in model.__table__.columns:
            value = values.get(column.name)
            if value is None:
                continue
            if isinstance(column.type, DateTime):
                values[column.name] = datetime.fromisoformat(value)
            elif isinstance(column.type, Date):
                values[column.name] = date.fromisoformat(value)
            elif isinstance(column.type, Numeric):
                values[column.name] = Decimal(value)
        decoded.append(values)
    return decoded


def restore_snapshot(path: Path) -> int:
    with gzip.open(path, "rt", encoding="utf-8") as source:
        payload = json.load(source)
    with SessionLocal.begin() as session:
        if session.scalar(select(func.count()).select_from(BacktestRun)) or session.scalar(
            select(func.count()).select_from(Strategy)
        ):
            print("Local strategies or backtests already exist; leaving the local database unchanged.")
            return 0
        count = 0
        security_ids = {}
        for model in TABLES:
            rows = _decode_rows(model, payload.get(model.__tablename__, []))
            if model is Security:
                for row in rows:
                    old_id = row["id"]
                    existing = session.get(Security, old_id)
                    if existing and existing.symbol == row["symbol"] and existing.exchange == row["exchange"]:
                        security_ids[old_id] = existing.id
                        continue
                    existing = session.scalar(
                        select(Security).where(
                            Security.symbol == row["symbol"], Security.exchange == row["exchange"]
                        )
                    )
                    if existing:
                        security_ids[old_id] = existing.id
                        continue
                    if existing is None and session.get(Security, old_id) is None:
                        session.execute(Security.__table__.insert(), [row])
                        security_ids[old_id] = old_id
                    else:
                        row.pop("id")
                        inserted = session.execute(
                            Security.__table__.insert().returning(Security.id), row
                        )
                        security_ids[old_id] = inserted.scalar_one()
                    count += 1
                continue
            if model in (PortfolioPosition, Trade):
                for row in rows:
                    row["security_id"] = security_ids[row["security_id"]]
            if rows:
                session.execute(model.__table__.insert(), rows)
                count += len(rows)
        # Explicit primary keys require advancing PostgreSQL's generated IDs.
        if engine.dialect.name == "postgresql":
            for model in TABLES:
                if "id" in model.__table__.columns:
                    table = model.__tablename__
                    session.execute(
                        text(
                            f"SELECT setval(pg_get_serial_sequence(:table_name, 'id'), "
                            f"GREATEST(COALESCE((SELECT MAX(id) FROM \"{table}\"), 1), 1), "
                            f"EXISTS (SELECT 1 FROM \"{table}\"))"
                        ),
                        {"table_name": model.__tablename__},
                    )
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "restore"))
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    count = export_snapshot(args.path) if args.action == "export" else restore_snapshot(args.path)
    verb = "Exported" if args.action == "export" else "Restored"
    print(f"{verb} {count} experiment-history rows at {args.path}")


if __name__ == "__main__":
    main()

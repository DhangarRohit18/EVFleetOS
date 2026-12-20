"""Database initialization and lightweight auto-migration utility."""

from __future__ import annotations

import argparse
from typing import Iterable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db.base import Base
from app.db.session import engine as default_engine
import app.db.models  # noqa: F401  Ensure all ORM models are registered on Base.metadata


def _ensure_missing_columns(db_engine: Engine) -> list[str]:
    """Add new nullable/defaulted columns when evolving an existing dev database."""
    inspector = inspect(db_engine)
    existing_tables = set(inspector.get_table_names())
    added_columns: list[str] = []

    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        existing_cols = {col["name"] for col in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing_cols:
                continue
            if not column.nullable and column.default is None and column.server_default is None:
                continue
            col_type = column.type.compile(dialect=db_engine.dialect)
            null_sql = "NULL" if column.nullable else "NOT NULL"
            default_sql = ""
            if column.default is not None and column.default.is_scalar:
                arg = column.default.arg
                if isinstance(arg, bool):
                    default_val = ("1" if arg else "0") if db_engine.dialect.name == "sqlite" else ("TRUE" if arg else "FALSE")
                elif isinstance(arg, (int, float)):
                    default_val = str(arg)
                else:
                    val_str = str(arg.value if hasattr(arg, "value") else arg).replace("'", "''")
                    default_val = f"'{val_str}'"
                default_sql = f" DEFAULT {default_val}"

            stmt = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type} {null_sql}{default_sql}'
            with db_engine.begin() as conn:
                conn.execute(text(stmt))
            added_columns.append(f"{table.name}.{column.name}")
    return added_columns


def init_db(db_engine: Engine | None = None) -> dict[str, Iterable[str]]:
    """Create all tables and apply safe additive column checks."""
    target_engine = db_engine or default_engine
    Base.metadata.create_all(bind=target_engine)
    added = _ensure_missing_columns(target_engine)
    return {
        "tables": list(Base.metadata.tables.keys()),
        "added_columns": added,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize EV FleetOS database schema.")
    parser.add_argument("--seed", action="store_true", help="Also run realistic seed data.")
    parser.add_argument("--reset", action="store_true", help="Drop and recreate tables before seeding.")
    args = parser.parse_args()

    if args.reset:
        Base.metadata.drop_all(bind=default_engine)

    result = init_db(default_engine)
    print(f"Initialized {len(list(result['tables']))} tables.")
    if result["added_columns"]:
        print(f"Added columns: {', '.join(result['added_columns'])}")

    if args.seed:
        from app.db.seed import run_seed

        summary = run_seed(reset=False)
        print(f"Seed complete: {summary}")


if __name__ == "__main__":
    main()

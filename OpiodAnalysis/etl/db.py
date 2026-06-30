"""
Database connection helper.

Reads connection info from environment variables (see .env.example) --
credentials should never be hardcoded here or anywhere else in this repo.
"""
from __future__ import annotations

import os
from typing import Iterable, Sequence

import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

load_dotenv()


def get_connection():
    """Open a new connection using credentials from the environment."""
    return psycopg2.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=os.environ.get("DB_PORT", "5432"),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )


def run_script(conn, sql_path: str) -> None:
    """Execute a .sql file (e.g. sql/schema.sql) against the given connection."""
    with open(sql_path, "r") as f:
        sql = f.read()
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def bulk_upsert(
    conn,
    table: str,
    columns: Sequence[str],
    rows: Iterable[tuple],
    conflict_col: str,
) -> None:
    """
    Generic bulk upsert. `rows` must be tuples ordered to match `columns`.
    `conflict_col` is the unique/primary key column used for ON CONFLICT.
    """
    rows = list(rows)
    if not rows:
        return

    col_list = ", ".join(columns)
    update_clause = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c != conflict_col)

    query = f"""
        INSERT INTO {table} ({col_list})
        VALUES %s
        ON CONFLICT ({conflict_col}) DO UPDATE SET {update_clause}
    """

    with conn.cursor() as cur:
        execute_values(cur, query, rows)
    conn.commit()

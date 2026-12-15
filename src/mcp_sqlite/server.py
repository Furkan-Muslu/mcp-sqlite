"""The MCP server surface for mcp-sqlite.

Run it with:
    uv run mcp-sqlite --db path/to/database.sqlite

or set MCP_SQLITE_DB and run:
    uv run mcp-sqlite
"""

from __future__ import annotations

import argparse
import os
import sqlite3
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import db as _db

SERVER_NAME = "mcp-sqlite"
DEFAULT_MAX_ROWS = 200


def _env_db_path() -> str | None:
    return os.environ.get("MCP_SQLITE_DB") or os.environ.get("SQLITE_DB_PATH")


def create_server(
    db_path: str | None = None,
    *,
    read_only: bool | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> MCPServer:
    """Build an MCPServer bound to one SQLite database file."""
    resolved = db_path or _env_db_path()
    if not resolved:
        raise _db.QueryError(
            "No database configured. Pass --db path/to/file.sqlite or set MCP_SQLITE_DB."
        )
    if read_only is None:
        read_only = os.environ.get("MCP_SQLITE_READONLY", "1").lower() not in ("0", "false", "no")

    server = MCPServer(
        name=SERVER_NAME,
        instructions=(
            "Read-only SQLite access. Use list_tables and describe_table to learn the "
            "schema before writing SQL, then run read-only SELECT/WITH/EXPLAIN queries "
            "with the query tool. Results are capped at "
            f"{max_rows} rows per call."
        ),
        version="0.1.0",
    )

    def _conn() -> sqlite3.Connection:
        return _db.connect(resolved, read_only=read_only)

    def _error(exc: Exception) -> dict[str, Any]:
        return {"error": str(exc), "error_type": type(exc).__name__}

    @server.tool()
    def list_tables() -> dict[str, Any]:
        """List every table and view in the database."""
        try:
            conn = _conn()
            try:
                tables = _db.list_tables(conn)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - surfaced to the client as data
            return _error(exc)
        return {"database": str(resolved), "count": len(tables), "tables": tables}

    @server.tool()
    def describe_table(table: str) -> dict[str, Any]:
        """Describe a table or view: columns, types, nullability, primary key, row count."""
        try:
            conn = _conn()
            try:
                return _db.describe_table(conn, table)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool()
    def sample_rows(table: str, limit: int = 10) -> dict[str, Any]:
        """Return the first N rows of a table or view."""
        limit = max(1, min(int(limit), max_rows))
        try:
            conn = _conn()
            try:
                _db.describe_table(conn, table)  # validates the table exists
                result = _db.run_query(
                    conn,
                    f"SELECT * FROM {_db.quote_identifier(table)} LIMIT {limit}",
                    allow_write=False,
                    max_rows=limit,
                )
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return {"table": table, **result.as_dict()}

    @server.tool()
    def query(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> dict[str, Any]:
        """Run a single read-only SQL statement (SELECT, WITH, EXPLAIN, PRAGMA)."""
        capped = max(1, min(int(max_rows), max_rows))
        try:
            conn = _conn()
            try:
                result = _db.run_query(conn, sql, allow_write=not read_only, max_rows=capped)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return result.as_dict()

    @server.tool()
    def explain_query(sql: str) -> dict[str, Any]:
        """Return SQLite's query plan for a SELECT statement."""
        try:
            statement = _db.validate_sql(sql, allow_write=False)
            conn = _conn()
            try:
                cur = conn.execute(f"EXPLAIN QUERY PLAN {statement}")
                rows = [list(r) for r in cur.fetchall()]
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return {"sql": statement, "plan": rows, "row_count": len(rows)}

    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, description="Read-only SQLite MCP server")
    parser.add_argument("--db", help="Path to the SQLite database file")
    parser.add_argument(
        "--read-only",
        dest="read_only",
        action="store_true",
        default=None,
        help="Force read-only mode (default: on; set MCP_SQLITE_READONLY=0 to allow writes)",
    )
    parser.add_argument(
        "--allow-write",
        dest="read_only",
        action="store_false",
        help="Allow INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/REPLACE statements",
    )
    parser.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS)
    args = parser.parse_args(argv)

    server = create_server(args.db, read_only=args.read_only, max_rows=args.max_rows)
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

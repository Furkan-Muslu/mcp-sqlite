"""SQLite MCP tools and stdio entry point."""

from __future__ import annotations

import argparse
import math
import os
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from functools import wraps
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__
from . import db as _db

SERVER_NAME = "mcp-sqlite"
DEFAULT_MAX_ROWS = 200
DEFAULT_TIMEOUT = 5.0
Result = dict[str, Any]
_REQUEST_ERRORS = (sqlite3.Error, OSError, ValueError, OverflowError)


def _paths(
    db_path: str | Path | None, databases: Mapping[str, str | Path] | None
) -> dict[str, Path]:
    if not databases and not db_path:
        db_path = os.getenv("MCP_SQLITE_DB") or os.getenv("SQLITE_DB_PATH")
    paths = {"main": Path(db_path).expanduser().resolve()} if db_path else {}
    for alias, path in (databases or {}).items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", alias) or not path:
            raise _db.QueryError(
                "Expected NAME=PATH with a non-empty database alias and path."
            )
        if alias in paths:
            raise _db.QueryError(f"Duplicate database alias: {alias}")
        paths[alias] = Path(path).expanduser().resolve()
    if not paths:
        raise _db.QueryError(
            "No database configured. Use --db PATH or --database NAME=PATH."
        )
    return paths


def create_server(
    db_path: str | Path | None = None,
    *,
    read_only: bool | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
    timeout: float = DEFAULT_TIMEOUT,
    allow_tables: Iterable[str] | None = None,
    deny_tables: Iterable[str] = (),
    databases: Mapping[str, str | Path] | None = None,
) -> MCPServer:
    """Bind one or more named files. Clients can select aliases, never paths."""
    paths = _paths(db_path, databases)
    default = next(iter(paths))
    if read_only is None:
        read_only = os.getenv("MCP_SQLITE_READONLY", "1").lower() not in (
            "0",
            "false",
            "no",
        )
    if max_rows < 1:
        raise _db.QueryError("--max-rows must be positive.")
    if not math.isfinite(timeout) or not 0 < timeout <= 2_147_483:
        raise _db.QueryError("--timeout must be positive and at most 2147483 seconds.")
    policy = _db.TablePolicy.build(allow_tables, deny_tables)
    if policy.restricted and not read_only:
        raise _db.QueryError("Table filters require --read-only.")
    server_max_rows = max_rows

    def _path(database: str | None) -> Path:
        alias = default if database is None else database
        if alias not in paths:
            raise _db.QueryError(
                "Unknown database. Use list_databases for available aliases."
            )
        return paths[alias]

    def _session(database: str | None):
        return _db.session(_path(database), read_only=read_only, timeout=timeout)

    for alias in paths:
        with _session(alias) as conn:
            conn.execute("PRAGMA schema_version").fetchone()

    mode_text = "Read-only" if read_only else "Read/write"
    server = MCPServer(
        name=SERVER_NAME,
        instructions=(
            f"{mode_text} SQLite access. Use list_databases to discover aliases "
            f"(default: {default}), then list_tables and describe_table. "
            f"Queries, samples and plans return at most {server_max_rows} rows. "
            f"SQLite execution budget: {timeout:g} seconds per call."
        ),
        version=__version__,
    )

    def tool(func: Callable[..., Result]) -> Callable[..., Result]:
        @wraps(func)
        def wrapped(*args: Any, **kwargs: Any) -> Result:
            try:
                return func(*args, **kwargs)
            except _REQUEST_ERRORS as exc:
                return {"error": str(exc), "error_type": type(exc).__name__}

        return server.tool()(wrapped)

    def _cap(requested: int) -> int:
        if requested < 1:
            raise _db.QueryError("Row limit must be positive.")
        return min(requested, server_max_rows)

    @tool
    def list_databases() -> Result:
        """List configured database aliases and the default for omitted database arguments."""
        return {"databases": list(paths), "default": default, "count": len(paths)}

    @tool
    def list_tables(database: str | None = None) -> Result:
        """List visible tables and views in the selected database."""
        with _session(database) as conn:
            tables = _db.visible_tables(conn, policy)
        return {
            "database": str(_path(database)),
            "count": len(tables),
            "tables": tables,
        }

    @tool
    def describe_table(table: str, database: str | None = None) -> Result:
        """Show columns, types, nullability, primary key and exact row count."""
        with _session(database) as conn:
            return _db.describe_table(conn, table, policy=policy)

    @tool
    def list_indexes(table: str | None = None, database: str | None = None) -> Result:
        """List indexes and ordered keys for one table or all visible tables."""
        with _session(database) as conn:
            tables = _db.visible_tables(conn, policy, table)
            indexes = _db.list_indexes(conn, tables)
        return {"indexes": indexes, "count": len(indexes)}

    @tool
    def list_relationships(
        table: str | None = None, database: str | None = None
    ) -> Result:
        """List outgoing foreign keys, grouped by constraint, for one or all visible tables."""
        with _session(database) as conn:
            tables = _db.visible_tables(conn, policy, table)
            relationships = _db.list_relationships(conn, tables, policy)
        return {"relationships": relationships, "count": len(relationships)}

    @tool
    def database_stats(database: str | None = None) -> Result:
        """Show database-wide page and size statistics and visible schema counts."""
        with _session(database) as conn:
            return _db.database_stats(conn, _db.visible_tables(conn, policy))

    @tool
    def sample_rows(table: str, limit: int = 10, database: str | None = None) -> Result:
        """Return up to limit rows of a visible table or view."""
        limit = _cap(limit)
        with _session(database) as conn:
            _db.visible_tables(conn, policy, table)
            with _db.guard(conn, policy):
                result = _db.run_query(
                    conn, f"SELECT * FROM {_db.quote_identifier(table)}", max_rows=limit
                )
        return {"table": table, **result.as_dict()}

    @tool
    def query(
        sql: str,
        max_rows: int = server_max_rows,
        params: _db.Parameters | None = None,
        database: str | None = None,
    ) -> Result:
        """Run one statement. Bind ? placeholders with a list or :name with an object."""
        capped = _cap(max_rows)
        with _session(database) as conn, _db.guard(conn, policy):
            return _db.run_query(
                conn, sql, allow_write=not read_only, max_rows=capped, params=params
            ).as_dict()

    @tool
    def explain_query(
        sql: str, params: _db.Parameters | None = None, database: str | None = None
    ) -> Result:
        """Explain a SELECT or WITH statement with the same bindings as query."""
        statement = _db.validate_sql(sql)
        if _db.first_keyword(statement) not in ("select", "with"):
            raise _db.QueryError(
                "explain_query only accepts SELECT or WITH statements."
            )
        with _session(database) as conn, _db.guard(conn, policy):
            result = _db.run_query(
                conn,
                f"EXPLAIN QUERY PLAN {statement}",
                max_rows=server_max_rows,
                params=params,
            )
        return {
            "sql": statement,
            "plan": result.rows,
            "row_count": result.row_count,
            "truncated": result.truncated,
        }

    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=SERVER_NAME, description="SQLite MCP server (read-only by default)"
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument("--db", help="Default SQLite file, named main")
    parser.add_argument(
        "--database",
        action="append",
        default=[],
        metavar="NAME=PATH",
        help="Named SQLite file (repeatable; first is default without --db)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--read-only",
        dest="read_only",
        action="store_true",
        default=None,
        help="Force read-only mode even if MCP_SQLITE_READONLY=0",
    )
    mode.add_argument(
        "--allow-write",
        dest="read_only",
        action="store_false",
        help="Allow writes to every configured database",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=DEFAULT_MAX_ROWS,
        help="Row limit for queries, samples and plans (default: %(default)s)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="SQLite execution budget in seconds (default: %(default)s)",
    )
    parser.add_argument(
        "--allow-table",
        action="append",
        help="Only expose this table or view (repeatable)",
    )
    parser.add_argument(
        "--deny-table",
        action="append",
        default=[],
        help="Hide this table or view (repeatable)",
    )
    args = parser.parse_args(argv)
    databases = {}
    for entry in args.database:
        alias, sep, path = entry.partition("=")
        if not sep or not alias or not path:
            parser.error("--database requires NAME=PATH")
        if alias in databases:
            parser.error(f"Duplicate database alias: {alias}")
        databases[alias] = path
    try:
        server = create_server(
            args.db,
            read_only=args.read_only,
            max_rows=args.max_rows,
            timeout=args.timeout,
            allow_tables=args.allow_table,
            deny_tables=args.deny_table,
            databases=databases,
        )
    except _REQUEST_ERRORS as exc:
        parser.error(str(exc))
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

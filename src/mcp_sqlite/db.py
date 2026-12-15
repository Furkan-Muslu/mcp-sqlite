"""SQLite validation, connections and bounded, JSON-safe query results."""

from __future__ import annotations

import base64
import math
import re
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from string import ascii_lowercase, ascii_uppercase
from time import monotonic
from typing import Any

_READ_ONLY_PREFIXES = ("select", "with", "explain", "pragma")
_WRITE_PREFIXES = ("insert", "update", "delete", "create", "drop", "alter", "replace")
_DML = ("insert", "update", "delete", "replace")

# These accept an object name or a check limit, never a setting to change.
_METADATA_PRAGMAS = {
    "table_info",
    "table_xinfo",
    "table_list",
    "index_list",
    "index_info",
    "index_xinfo",
    "foreign_key_list",
    "foreign_key_check",
    "quick_check",
    "integrity_check",
}
_VALUE_PRAGMAS = {
    "application_id",
    "collation_list",
    "compile_options",
    "database_list",
    "data_version",
    "encoding",
    "foreign_keys",
    "freelist_count",
    "function_list",
    "journal_mode",
    "module_list",
    "page_count",
    "page_size",
    "pragma_list",
    "query_only",
    "schema_version",
    "user_version",
}

# Quoted values, identifiers and comments are indivisible. Keep the original SQL
# for SQLite: removing comments can accidentally join two distinct tokens.
_TOKEN = re.compile(
    r"""(?P<skip>\s+|--[^\n]*|/\*.*?(?:\*/|\Z))"""
    r"""|'(?:''|[^'])*'|"(?:""|[^"])*"|`(?:``|[^`])*`|\[[^\]]*\]"""
    r"""|[\w$]+|.""",
    re.DOTALL,
)


class QueryError(ValueError):
    """Raised when a request is invalid."""


class QueryTimeout(QueryError):
    """SQLite exceeded the execution budget for this tool call."""


_ASCII_LOWER = str.maketrans(ascii_uppercase, ascii_lowercase)


def _key(name: str) -> str:
    # SQLite's built-in identifier comparison folds ASCII letters only.
    return name.translate(_ASCII_LOWER)


@dataclass(frozen=True)
class TablePolicy:
    allowed: frozenset[str] | None
    denied: frozenset[str]

    @classmethod
    def build(cls, allow: Iterable[str] | None, deny: Iterable[str]) -> TablePolicy:
        def names(items: Iterable[str]) -> frozenset[str]:
            if isinstance(items, str):
                items = [items]
            result = frozenset(_key(item) for item in items)
            if any(not name or "\0" in name for name in result):
                raise QueryError("Table names must be non-empty.")
            return result

        return cls(None if allow is None else names(allow), names(deny))

    @property
    def restricted(self) -> bool:
        return self.allowed is not None or bool(self.denied)

    def permits(self, table: str) -> bool:
        key = _key(table)
        return key not in self.denied and (self.allowed is None or key in self.allowed)


@contextmanager
def guard(conn: sqlite3.Connection, policy: TablePolicy) -> Iterator[None]:
    """Authorize reads after SQLite resolves names, joins, CTEs and views."""
    if not policy.restricted:
        yield
        return

    visible = {_key(t["name"]) for t in list_tables(conn) if policy.permits(t["name"])}

    def authorize(
        action: int,
        arg1: str | None,
        arg2: str | None,
        schema: str | None,
        source: str | None,
    ) -> int:
        if action == sqlite3.SQLITE_READ:
            if arg1 is None or _key(arg1) not in visible:
                return sqlite3.SQLITE_DENY
        elif action not in (
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        ):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.set_authorizer(authorize)
    try:
        yield
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_AUTH:
            raise QueryError("Table or operation is not available.") from exc
        raise
    finally:
        conn.set_authorizer(None)


@contextmanager
def session(
    path: Path, *, read_only: bool, timeout: float
) -> Iterator[sqlite3.Connection]:
    """Apply one SQLite execution budget to the whole tool, including metadata."""
    deadline = monotonic() + timeout
    with closing(connect(path, read_only=read_only, timeout=timeout)) as conn:
        conn.set_progress_handler(lambda: monotonic() >= deadline, 1000)
        try:
            yield conn
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                raise QueryTimeout(f"Query exceeded {timeout:g} seconds.") from exc
            raise


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
        }


def _top_level(sql: str) -> tuple[str, list[str]]:
    """Keep only top-level tokens, so CTE bodies cannot affect the main verb."""
    tokens: list[str] = []
    depth = 0
    end = None
    for match in _TOKEN.finditer(sql):
        if match.lastgroup == "skip":
            continue
        if end is not None:
            raise QueryError("Only a single SQL statement is allowed per call.")
        token = match.group()
        if token == ";":
            end = match.start()
        elif token == "(":
            if depth == 0:
                tokens.append(token)
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                raise QueryError("Unbalanced parentheses.")
            if depth == 0:
                tokens.append(token)
        elif depth == 0:
            tokens.append(token.lower())
    if depth:
        raise QueryError("Unbalanced parentheses.")
    if not tokens:
        raise QueryError("SQL statement is empty.")
    return sql[:end].strip(), tokens


def first_keyword(sql: str) -> str:
    """Return the leading keyword, ignoring comments."""
    return next(
        (m.group().lower() for m in _TOKEN.finditer(sql) if not m.lastgroup), ""
    )


def _validate_pragma(tokens: list[str]) -> None:
    # PRAGMA settings can take effect even during statement preparation.
    # Skip PRAGMA and the optional schema qualifier.
    tokens = tokens[3:] if tokens[2:3] == ["."] else tokens[1:]
    if tokens:
        name = tokens[0].strip("'\"`[]")
        if name in _METADATA_PRAGMAS or (name in _VALUE_PRAGMAS and len(tokens) == 1):
            return
    raise QueryError("Only read-only metadata PRAGMAs are allowed.")


def _parse_sql(sql: str, *, allow_write: bool) -> tuple[str, str]:
    statement, tokens = _top_level(sql)
    keyword = tokens[0]
    allowed = _READ_ONLY_PREFIXES + (_WRITE_PREFIXES if allow_write else ())
    if keyword not in allowed:
        mode = "read/write" if allow_write else "read-only"
        raise QueryError(
            f"Statement '{keyword}' is not allowed in {mode} mode. "
            f"Allowed: {', '.join(sorted(allowed))}."
        )

    if keyword == "explain":
        tokens = tokens[3:] if tokens[1:3] == ["query", "plan"] else tokens[1:]
        if not tokens or tokens[0] not in allowed or tokens[0] == "explain":
            raise QueryError("EXPLAIN requires an allowed SQL statement.")
    verb = tokens[0]
    if verb == "pragma":
        _validate_pragma(tokens)
    elif verb == "with":
        # Each CTE ends in ')'. A column list is followed by AS and another
        # CTE is introduced by a comma; neither is the main statement.
        verb = next(
            (b for a, b in pairwise(tokens) if a == ")" and b not in (",", "as")),
            "",
        )
        if verb not in ("select", "values") and not (allow_write and verb in _DML):
            raise QueryError("WITH requires a permitted main statement.")
    return statement, "explain" if keyword == "explain" else verb


def validate_sql(sql: str, *, allow_write: bool = False) -> str:
    """Validate one SQL statement and remove its optional closing semicolon."""
    return _parse_sql(sql, allow_write=allow_write)[0]


def connect(
    db_path: str | Path, *, read_only: bool = True, timeout: float = 5.0
) -> sqlite3.Connection:
    """Open an existing file, with SQLite enforcing the access mode."""
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise QueryError(f"Database file not found: {path}")
    mode = "ro" if read_only else "rw"
    conn = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=timeout)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if read_only:
            conn.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def quote_identifier(name: str) -> str:
    """Quote a table/column identifier for safe interpolation."""
    if not name or "\x00" in name:
        raise QueryError("Invalid identifier.")
    return '"' + name.replace('"', '""') + '"'


_USER_OBJECTS = (
    "FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT GLOB 'sqlite_*'"
)


def list_tables(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    cur = conn.execute(f"SELECT name, type {_USER_OBJECTS} ORDER BY type, name")
    return [dict(row) for row in cur]


def visible_tables(
    conn: sqlite3.Connection, policy: TablePolicy, table: str | None = None
) -> list[dict[str, Any]]:
    if table is None:
        tables = [t for t in list_tables(conn) if policy.permits(t["name"])]
    else:
        row = conn.execute(
            f"SELECT name, type {_USER_OBJECTS} AND name = ? COLLATE NOCASE", (table,)
        ).fetchone()
        tables = [dict(row)] if row and policy.permits(row["name"]) else []
    if policy.restricted and any(item["type"] == "view" for item in tables):
        # A publicly named view may depend on a private table. Only prepare it;
        # don't read any rows or rely on parsing the view definition.
        with guard(conn, policy):
            for item in tables.copy():
                if item["type"] != "view":
                    continue
                try:
                    conn.execute(
                        f"SELECT * FROM {quote_identifier(item['name'])} LIMIT 0"
                    )
                except sqlite3.DatabaseError as exc:
                    if (
                        getattr(exc, "sqlite_errorcode", None)
                        == sqlite3.SQLITE_INTERRUPT
                    ):
                        raise
                    tables.remove(item)
    if table is not None and not tables:
        raise QueryError(f"Unknown table or view: {table}")
    return tables


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    """Match SQLite's case-insensitive identifier lookup without fetching the schema."""
    cur = conn.execute(
        f"SELECT 1 {_USER_OBJECTS} AND name = ? COLLATE NOCASE", (table,)
    )
    return cur.fetchone() is not None


def describe_table(
    conn: sqlite3.Connection, table: str, *, policy: TablePolicy | None = None
) -> dict[str, Any]:
    if policy is not None:
        visible_tables(conn, policy, table)
    elif not table_exists(conn, table):
        raise QueryError(f"Unknown table or view: {table}")
    name = quote_identifier(table)
    # table_info omits generated columns that appear in SELECT *.
    cur = conn.execute(f"PRAGMA table_xinfo({name})")
    columns = [
        {
            "name": r["name"],
            "type": r["type"] or "",
            "notnull": bool(r["notnull"]),
            "default": r["dflt_value"],
            "primary_key": bool(r["pk"]),
        }
        for r in cur
        if r["hidden"] != 1
    ]
    with guard(conn, policy) if policy is not None else nullcontext():
        row_count = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
    return {"table": table, "columns": columns, "row_count": row_count}


def list_indexes(
    conn: sqlite3.Connection, tables: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return index keys in declaration order, including expression slots."""
    indexes = []
    for table in tables:
        name = table["name"]
        for index in conn.execute(f"PRAGMA index_list({quote_identifier(name)})"):
            keys = conn.execute(
                f"PRAGMA index_xinfo({quote_identifier(index['name'])})"
            )
            indexes.append(
                {
                    "table": name,
                    "name": index["name"],
                    "unique": bool(index["unique"]),
                    "partial": bool(index["partial"]),
                    "origin": index["origin"],
                    "columns": [
                        {
                            "name": key["name"],
                            "descending": bool(key["desc"]),
                            "collation": key["coll"],
                            "expression": key["cid"] == -2,
                        }
                        for key in keys
                        if key["key"]
                    ],
                }
            )
    return indexes


def list_relationships(
    conn: sqlite3.Connection, tables: list[dict[str, Any]], policy: TablePolicy
) -> list[dict[str, Any]]:
    """Group the component columns of each outgoing foreign key."""
    relationships = []
    for table in tables:
        name = table["name"]
        groups: dict[int, dict[str, Any]] = {}
        for fk in conn.execute(f"PRAGMA foreign_key_list({quote_identifier(name)})"):
            if not policy.permits(fk["table"]):
                continue
            relationship = groups.setdefault(
                fk["id"],
                {
                    "table": name,
                    "id": fk["id"],
                    "references": fk["table"],
                    "on_update": fk["on_update"],
                    "on_delete": fk["on_delete"],
                    "columns": [],
                },
            )
            relationship["columns"].append({"from": fk["from"], "to": fk["to"]})
        relationships.extend(groups.values())
    return relationships


def database_stats(
    conn: sqlite3.Connection, tables: list[dict[str, Any]]
) -> dict[str, Any]:
    """Report logical file size and visible object counts without scanning data."""
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    free = conn.execute("PRAGMA freelist_count").fetchone()[0]
    names = {_key(t["name"]) for t in tables}
    indexes = conn.execute("SELECT tbl_name FROM sqlite_master WHERE type='index'")
    return {
        "size_bytes": pages * size,
        "page_size": size,
        "page_count": pages,
        "free_bytes": free * size,
        "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
        "table_count": sum(t["type"] == "table" for t in tables),
        "view_count": sum(t["type"] == "view" for t in tables),
        "index_count": sum(_key(row[0]) in names for row in indexes),
    }


SqlValue = str | int | float | bool | None
Parameters = list[SqlValue] | dict[str, SqlValue]


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def run_query(
    conn: sqlite3.Connection,
    sql: str,
    *,
    allow_write: bool = False,
    max_rows: int = 200,
    params: Parameters | None = None,
) -> QueryResult:
    if max_rows < 1:
        raise QueryError("max_rows must be positive.")
    statement, verb = _parse_sql(sql, allow_write=allow_write)
    # sqlite3 does not implicitly begin a transaction for WITH-prefixed writes.
    # Finalize even a truncated RETURNING cursor before committing the changes.
    own_transaction = verb in _WRITE_PREFIXES and not conn.in_transaction
    with conn if own_transaction else nullcontext():
        if own_transaction:
            conn.execute("BEGIN")
        with closing(
            conn.execute(statement, params if params is not None else ())
        ) as cur:
            if cur.description is None:
                count = (
                    conn.execute("SELECT changes()").fetchone()[0]
                    if verb in _DML
                    else 0
                )
                return QueryResult(
                    columns=[], rows=[], row_count=count, truncated=False
                )
            columns = [d[0] for d in cur.description]
            rows = []
            for row in cur:
                if len(rows) == max_rows:
                    return QueryResult(columns, rows, len(rows), truncated=True)
                rows.append([_json_value(value) for value in row])
            return QueryResult(columns, rows, len(rows), truncated=False)

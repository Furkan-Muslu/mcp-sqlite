"""Low-level SQLite helpers.

Everything here is deliberately small and dependency-free (stdlib sqlite3).
The server opens the database in read-only mode by default; write access is
opt-in and still guarded by a statement allow-list.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Statements that are allowed when the server is in read-only mode.
_READ_ONLY_PREFIXES = ("select", "with", "explain", "pragma")

# Statements that are allowed when the server is in write mode.
_WRITE_PREFIXES = ("insert", "update", "delete", "create", "drop", "alter", "replace")

# A single statement, no trailing semicolon, no comments that could hide a second one.
_SINGLE_STATEMENT = re.compile(r"^\s*(?P<sql>.+?)\s*;?\s*$", re.DOTALL)


class QueryError(ValueError):
    """Raised when a statement is rejected before it reaches SQLite."""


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


def _strip_sql_comments(sql: str) -> str:
    """Remove -- line comments and /* */ block comments outside of strings."""
    out: list[str] = []
    i = 0
    n = len(sql)
    quote: str | None = None
    while i < n:
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == quote:
                if i + 1 < n and sql[i + 1] == quote:  # escaped quote
                    out.append(sql[i + 1])
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def first_keyword(sql: str) -> str:
    """Return the leading SQL keyword, ignoring comments and leading parentheses."""
    cleaned = _strip_sql_comments(sql).strip().lstrip("(")
    match = re.match(r"[A-Za-z]+", cleaned)
    return match.group(0).lower() if match else ""

# Statements that modify data or schema, used to catch writes hidden behind WITH.
_WRITE_KEYWORDS = ("insert", "update", "delete", "replace", "create", "drop", "alter")


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def _skip_balanced(text: str, i: int) -> int:
    """Given text[i] == '(', return the index just after its matching ')'."""
    depth = 0
    while i < len(text):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _with_contains_write(sql: str) -> bool:
    """True when a WITH statement's main statement is data-modifying.

    Walks the CTE definitions properly (name, optional column list, AS,
    optional MATERIALIZED, parenthesised body, comma) and inspects only the
    statement that follows them, so a column named like a keyword does not
    trigger a false positive.
    """
    cleaned = _strip_sql_comments(sql)
    # Strip string literals so keywords inside them do not count.
    cleaned = re.sub(r"'(?:''|[^'])*'", "''", cleaned)

    i = _skip_ws(cleaned, 0)
    # Skip the leading WITH keyword.
    match = re.match(r"with\b", cleaned[i:], re.IGNORECASE)
    if not match:
        return False
    i = _skip_ws(cleaned, i + match.end())
    # WITH RECURSIVE
    match = re.match(r"recursive\b", cleaned[i:], re.IGNORECASE)
    if match:
        i = _skip_ws(cleaned, i + match.end())

    while i < len(cleaned):
        # CTE name (quoted or bare)
        if cleaned[i] in ('"', "`", "["):
            closer = {"[": "]"}.get(cleaned[i], cleaned[i])
            end = cleaned.find(closer, i + 1)
            i = len(cleaned) if end == -1 else end + 1
        else:
            match = re.match(r"[A-Za-z_][A-Za-z0-9_]*", cleaned[i:])
            if not match:
                break
            i += match.end()
        i = _skip_ws(cleaned, i)
        # Optional column list
        if i < len(cleaned) and cleaned[i] == "(":
            i = _skip_ws(cleaned, _skip_balanced(cleaned, i))
        # AS [NOT] MATERIALIZED
        match = re.match(r"as\b", cleaned[i:], re.IGNORECASE)
        if not match:
            break
        i = _skip_ws(cleaned, i + match.end())
        match = re.match(r"(?:not\s+)?materialized\b", cleaned[i:], re.IGNORECASE)
        if match:
            i = _skip_ws(cleaned, i + match.end())
        # CTE body
        if i < len(cleaned) and cleaned[i] == "(":
            i = _skip_ws(cleaned, _skip_balanced(cleaned, i))
        # Another CTE follows after a comma; otherwise the main statement starts.
        if i < len(cleaned) and cleaned[i] == ",":
            i = _skip_ws(cleaned, i + 1)
            continue
        break

    match = re.match(r"[A-Za-z]+", cleaned[i:])
    return bool(match and match.group(0).lower() in _WRITE_KEYWORDS)


def _has_multiple_statements(sql: str) -> bool:
    """True when a semicolon separates two non-empty statements."""
    cleaned = _strip_sql_comments(sql).strip()
    if not cleaned.endswith(";"):
        cleaned += ";"
    # Split on semicolons that are not inside string literals.
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(cleaned):
        ch = cleaned[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < len(cleaned) and cleaned[i + 1] == quote:
                    buf.append(cleaned[i + 1])
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return len([p for p in parts if p.strip()]) > 1


def validate_sql(sql: str, *, allow_write: bool = False) -> str:
    """Validate a single SQL statement and return it without a trailing semicolon."""
    if not sql or not sql.strip():
        raise QueryError("SQL statement is empty.")
    if _has_multiple_statements(sql):
        raise QueryError("Only a single SQL statement is allowed per call.")
    keyword = first_keyword(sql)
    allowed = _READ_ONLY_PREFIXES + (_WRITE_PREFIXES if allow_write else ())
    if keyword not in allowed:
        mode = "read-only" if not allow_write else "read/write"
        raise QueryError(
            f"Statement '{keyword or '?'}' is not allowed in {mode} mode. "
            f"Allowed: {', '.join(sorted(set(allowed)))}."
        )
    if keyword == "with" and not allow_write and _with_contains_write(sql):
        raise QueryError(
            "WITH statements may only read in read-only mode; "
            "data-modifying statements are not allowed."
        )
    match = _SINGLE_STATEMENT.match(sql)
    assert match is not None
    return match.group("sql").strip()


def connect(db_path: str | Path, *, read_only: bool = True) -> sqlite3.Connection:
    """Open a SQLite connection. Read-only uses SQLite's own mode=ro URI."""
    path = Path(db_path).expanduser().resolve()
    if not path.exists():
        raise QueryError(f"Database file not found: {path}")
    if read_only:
        # as_uri() percent-encodes spaces and special characters correctly.
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def quote_identifier(name: str) -> str:
    """Quote a table/column identifier for safe interpolation."""
    if not name or "\x00" in name:
        raise QueryError("Invalid identifier.")
    return '"' + name.replace('"', '""') + '"'


def list_tables(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT name, type FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "ORDER BY type, name"
    )
    return [{"name": r["name"], "type": r["type"]} for r in cur.fetchall()]


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    """True when a table or view with this exact name exists (no table scan)."""
    return table in {t["name"] for t in list_tables(conn)}


def describe_table(conn: sqlite3.Connection, table: str) -> dict[str, Any]:
    if not table_exists(conn, table):
        raise QueryError(f"Unknown table or view: {table}")
    cur = conn.execute(f"PRAGMA table_info({quote_identifier(table)})")
    columns = [
        {
            "name": r["name"],
            "type": r["type"] or "",
            "notnull": bool(r["notnull"]),
            "default": r["dflt_value"],
            "primary_key": bool(r["pk"]),
        }
        for r in cur.fetchall()
    ]
    row_count = conn.execute(
        f"SELECT COUNT(*) AS n FROM {quote_identifier(table)}"
    ).fetchone()["n"]
    return {"table": table, "columns": columns, "row_count": row_count}


def run_query(
    conn: sqlite3.Connection,
    sql: str,
    *,
    allow_write: bool = False,
    max_rows: int = 200,
) -> QueryResult:
    statement = validate_sql(sql, allow_write=allow_write)
    cur = conn.execute(statement)
    if cur.description is None:
        conn.commit()
        return QueryResult(columns=[], rows=[], row_count=max(cur.rowcount, 0), truncated=False)
    columns = [d[0] for d in cur.description]
    fetched = cur.fetchmany(max_rows + 1)
    truncated = len(fetched) > max_rows
    rows = [list(r) for r in fetched[:max_rows]]
    return QueryResult(columns=columns, rows=rows, row_count=len(rows), truncated=truncated)

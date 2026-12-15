from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from mcp_sqlite import create_server


@pytest.fixture()
def sample_db(tmp_path: Path) -> Path:
    path = tmp_path / "shop.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        INSERT INTO customers (name) VALUES ('Ayse'), ('Mehmet');
        """
    )
    conn.commit()
    conn.close()
    return path


def test_create_server_requires_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_SQLITE_DB", raising=False)
    monkeypatch.delenv("SQLITE_DB_PATH", raising=False)
    with pytest.raises(Exception):
        create_server(None)


def test_server_exposes_tools(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    tools = {t.name for t in server._tool_manager.list_tools()}
    assert {"list_tables", "describe_table", "sample_rows", "query", "explain_query"} <= tools


def test_query_cannot_exceed_the_server_row_cap(tmp_path: Path) -> None:
    path = tmp_path / "many.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(50)])
    conn.commit()
    conn.close()

    server = create_server(str(path), max_rows=5)
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    result = asyncio.run(tools["query"].run({"sql": "SELECT * FROM t", "max_rows": 50}, None, None))

    assert len(result["rows"]) == 5
    assert result["truncated"] is True


def test_sample_rows_cannot_exceed_the_server_row_cap(tmp_path: Path) -> None:
    path = tmp_path / "many.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(50)])
    conn.commit()
    conn.close()

    server = create_server(str(path), max_rows=5)
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    result = asyncio.run(tools["sample_rows"].run({"table": "t", "limit": 50}, None, None))

    assert len(result["rows"]) == 5


def test_explain_query_rejects_non_select_statements(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    result = asyncio.run(tools["explain_query"].run({"sql": "PRAGMA table_info(customers)"}, None, None))

    assert "error" in result


def test_query_blocks_writes_in_read_only_mode(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    result = asyncio.run(tools["query"].run({"sql": "DELETE FROM customers"}, None, None))

    assert "error" in result

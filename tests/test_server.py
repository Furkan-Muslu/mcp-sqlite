from __future__ import annotations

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

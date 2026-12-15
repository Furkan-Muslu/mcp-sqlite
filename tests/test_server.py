from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from mcp_sqlite import create_server, db
from mcp_sqlite.server import main


def call(server: MCPServer, name: str, **args: Any) -> dict[str, Any]:
    result = asyncio.run(server.call_tool(name, args))
    assert not result.is_error and result.structured_content is not None
    return result.structured_content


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
    with pytest.raises(db.QueryError, match="No database"):
        create_server(None)


def test_server_exposes_tools(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    tools = {t.name for t in asyncio.run(server.list_tools())}
    assert {
        "list_tables",
        "describe_table",
        "sample_rows",
        "query",
        "explain_query",
    } <= tools


def test_query_cannot_exceed_the_server_row_cap(sample_db: Path) -> None:
    server = create_server(str(sample_db), max_rows=1)
    result = call(server, "query", sql="SELECT * FROM customers", max_rows=50)
    assert len(result["rows"]) == 1
    assert result["truncated"] is True


def test_sample_rows_cannot_exceed_the_server_row_cap(sample_db: Path) -> None:
    server = create_server(str(sample_db), max_rows=1)
    result = call(server, "sample_rows", table="customers", limit=50)
    assert len(result["rows"]) == 1
    assert result["truncated"] is True


def test_exact_sample_is_not_truncated(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    result = call(server, "sample_rows", table="Customers", limit=2)
    assert result["truncated"] is False


def test_nonpositive_limits_do_not_return_data(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    sample = call(server, "sample_rows", table="customers", limit=0)
    query = call(server, "query", sql="SELECT * FROM customers", max_rows=-1)
    assert sample["error_type"] == query["error_type"] == "QueryError"


def test_write_mode_persists_returning_across_tool_calls(sample_db: Path) -> None:
    server = create_server(str(sample_db), read_only=False)
    result = call(
        server, "query", sql="INSERT INTO customers(name) VALUES ('Ada') RETURNING id"
    )
    assert result["rows"] == [[3]]
    assert call(server, "query", sql="SELECT name FROM customers WHERE id = 3")[
        "rows"
    ] == [["Ada"]]


def test_explain_query_respects_cap(sample_db: Path) -> None:
    server = create_server(str(sample_db), max_rows=1)
    result = call(server, "explain_query", sql="SELECT 1 UNION ALL SELECT 2")
    assert result["row_count"] == len(result["plan"]) == 1
    assert result["truncated"] is True


def test_query_defaults_to_configured_cap_above_200(sample_db: Path) -> None:
    server = create_server(str(sample_db), max_rows=220)
    result = call(
        server,
        "query",
        sql=(
            "WITH RECURSIVE t(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM t WHERE n<230) "
            "SELECT n FROM t"
        ),
    )
    assert result["row_count"] == 220 and result["truncated"]


def test_explain_query_rejects_non_select_statements(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    result = call(server, "explain_query", sql="PRAGMA table_info(customers)")

    assert "error" in result


def test_query_blocks_writes_in_read_only_mode(sample_db: Path) -> None:
    server = create_server(str(sample_db), read_only=True)
    result = call(server, "query", sql="DELETE FROM customers")

    assert "error" in result


def test_binary_and_nonfinite_values_survive_mcp_conversion(sample_db: Path) -> None:
    server = create_server(str(sample_db))
    result = call(server, "query", sql="SELECT X'FF00', 1e999, NULL")
    assert result["rows"] == [[{"base64": "/wA="}, "inf", None]]


def test_explicit_read_only_overrides_environment(
    sample_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_SQLITE_DB", str(sample_db))
    monkeypatch.setenv("MCP_SQLITE_READONLY", "0")
    assert call(create_server(read_only=True), "query", sql="PRAGMA query_only")[
        "rows"
    ] == [[1]]
    assert call(create_server(), "query", sql="PRAGMA query_only")["rows"] == [[0]]


@pytest.mark.parametrize(
    "flags", [["--read-only", "--allow-write"], ["--max-rows", "0"]]
)
def test_cli_rejects_invalid_settings(sample_db: Path, flags: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--db", str(sample_db), *flags])
    assert error.value.code == 2


def test_invalid_database_fails_at_startup(tmp_path: Path) -> None:
    path = tmp_path / "not.sqlite"
    path.write_bytes(b"not a database" * 40)
    with pytest.raises(sqlite3.DatabaseError):
        create_server(str(path))


@pytest.fixture()
def shop(sample_db: Path) -> Path:
    with closing(sqlite3.connect(sample_db)) as conn:
        conn.executescript("""
            CREATE TABLE products(sku TEXT, rev INT, PRIMARY KEY(sku, rev));
            CREATE TABLE orders(
                id INTEGER PRIMARY KEY,
                buyer INTEGER REFERENCES customers(id) ON DELETE CASCADE,
                sku TEXT, rev INT,
                FOREIGN KEY(sku,rev) REFERENCES products(sku,rev)
            );
            CREATE UNIQUE INDEX by_buyer ON orders(buyer, rev DESC) WHERE buyer IS NOT NULL;
            CREATE INDEX by_name ON customers(lower(name));
            INSERT INTO orders(id,buyer) VALUES(1,1);
            CREATE VIEW names AS SELECT name FROM customers;
            CREATE VIEW order_ids AS SELECT id FROM orders;
        """)
    return sample_db


def test_timeout_interrupts_work_and_server_recovers(sample_db: Path) -> None:
    server = create_server(sample_db, timeout=0.03)
    result = call(
        server,
        "query",
        sql=(
            "WITH RECURSIVE t(n) AS (VALUES(0) UNION ALL SELECT n+1 FROM t WHERE n<10000000)"
            " SELECT sum(n) FROM t"
        ),
    )
    assert result["error_type"] == "QueryTimeout"
    assert call(server, "query", sql="SELECT 42")["rows"] == [[42]]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_timeout_rejected(sample_db: Path, timeout: float) -> None:
    with pytest.raises(db.QueryError, match="timeout"):
        create_server(sample_db, timeout=timeout)


def test_filters_hide_data_and_related_metadata(shop: Path) -> None:
    server = create_server(shop, read_only=True, deny_tables=["CUSTOMERS"])
    names = {t["name"] for t in call(server, "list_tables")["tables"]}
    assert names == {"products", "orders", "order_ids"}
    for tool in ("describe_table", "sample_rows", "list_indexes", "list_relationships"):
        for hidden in ("customers", "names"):
            assert "error" in call(server, tool, table=hidden)
    assert {i["table"] for i in call(server, "list_indexes")["indexes"]} == {
        "orders",
        "products",
    }
    fks = call(server, "list_relationships")["relationships"]
    assert [fk["references"] for fk in fks] == ["products"]
    stats = call(server, "database_stats")
    assert (stats["table_count"], stats["view_count"], stats["index_count"]) == (
        2,
        1,
        2,
    )
    assert call(server, "describe_table", table="orders")["row_count"] == 1
    assert call(server, "sample_rows", table="order_ids")["rows"] == [[1]]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) FROM customers",
        "SELECT name FROM names",
        "SELECT * FROM orders JOIN customers ON buyer=customers.id",
        "WITH selected AS (SELECT * FROM customers) SELECT * FROM selected",
        "SELECT name FROM sqlite_schema",
        "SELECT * FROM pragma_table_info('customers')",
        "PRAGMA table_info(customers)",
    ],
)
def test_filtered_sql_access(shop: Path, sql: str) -> None:
    server = create_server(shop, read_only=True, allow_tables=["orders", "names"])
    assert "error" in call(server, "query", sql=sql)
    assert "error" in call(server, "explain_query", sql=sql)


def test_deny_takes_priority_and_filters_require_read_only(shop: Path) -> None:
    options = {"allow_tables": ["orders", "customers"], "deny_tables": ["customers"]}
    server = create_server(shop, read_only=True, **options)
    assert call(server, "list_tables")["tables"] == [
        {"name": "orders", "type": "table"}
    ]
    assert call(server, "query", sql="SELECT count(*) FROM orders")["rows"] == [[1]]
    with pytest.raises(db.QueryError, match="read-only"):
        create_server(shop, read_only=False, **options)


def test_index_details_and_composite_relationships(shop: Path) -> None:
    server = create_server(shop)
    (index,) = call(server, "list_indexes", table="orders")["indexes"]
    assert index["unique"] and index["partial"]
    assert [k["name"] for k in index["columns"]] == ["buyer", "rev"]
    assert index["columns"][1]["descending"]
    (expr,) = call(server, "list_indexes", table="customers")["indexes"]
    assert expr["columns"][0]["expression"]
    links = call(server, "list_relationships", table="orders")["relationships"]
    by_target = {link["references"]: link for link in links}
    assert by_target["customers"]["on_delete"] == "CASCADE"
    assert by_target["products"]["columns"] == [
        {"from": "sku", "to": "sku"},
        {"from": "rev", "to": "rev"},
    ]
    stats = call(server, "database_stats")
    assert (
        stats["size_bytes"]
        == shop.stat().st_size
        == stats["page_count"] * stats["page_size"]
    )
    assert (stats["table_count"], stats["view_count"], stats["index_count"]) == (
        3,
        2,
        3,
    )


def test_parameters_are_bound_as_values(sample_db: Path) -> None:
    server = create_server(sample_db, read_only=False)
    value = "D'Angelo; -- İzmir"
    result = call(
        server,
        "query",
        sql="INSERT INTO customers(name) VALUES (?) RETURNING name",
        params=[value],
    )
    assert result["rows"] == [[value]]
    sql = "SELECT name FROM customers WHERE name = :name"
    assert call(server, "query", sql=sql, params={"name": value})["rows"] == [[value]]
    assert call(server, "explain_query", sql=sql, params={"name": value})["plan"]
    assert "error" in call(server, "query", sql=sql, params={"other": value})
    assert call(server, "query", sql="SELECT ?, ?, ?", params=[None, 4, 0.25])[
        "rows"
    ] == [[None, 4, 0.25]]


def test_database_selection_and_isolation(shop: Path, tmp_path: Path) -> None:
    archive = tmp_path / "old archive.sqlite"
    with closing(sqlite3.connect(archive)) as conn:
        conn.executescript(
            "CREATE TABLE orders(id INTEGER); INSERT INTO orders VALUES(99);"
        )
    server = create_server(
        shop, databases={"archive": archive}, read_only=True, allow_tables=["orders"]
    )
    assert call(server, "list_databases") == {
        "databases": ["main", "archive"],
        "default": "main",
        "count": 2,
    }
    assert call(server, "query", sql="SELECT id FROM orders")["rows"] == [[1]]
    assert call(server, "query", sql="SELECT id FROM orders", database="archive")[
        "rows"
    ] == [[99]]
    assert call(server, "list_indexes", database="archive")["count"] == 0
    assert (
        call(server, "database_stats", database="archive")["size_bytes"]
        == archive.stat().st_size
    )
    assert "error" in call(server, "query", sql="SELECT 1", database=str(shop))
    assert "error" in call(server, "list_tables", database="")


def test_named_databases_ignore_environment(
    sample_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_SQLITE_DB", "not-a-real-file")
    server = create_server(databases={"store": sample_db})
    assert call(server, "list_databases")["default"] == "store"
    assert call(server, "list_tables")["count"] == 1


@pytest.mark.parametrize(
    "args",
    [
        ["--database", "missing"],
        ["--database", "main=second"],
        ["--database", "a=x", "--database", "a=y"],
    ],
)
def test_ambiguous_database_flags_rejected(sample_db: Path, args: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--db", str(sample_db), *args])
    assert error.value.code == 2

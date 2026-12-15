"""End-to-end smoke test: start the server over stdio and call every tool.

Run with:
    uv run python examples/demo.py
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT);
        CREATE INDEX by_city ON customers(city);
        INSERT INTO customers (name, city) VALUES
            ('Ayse', 'Istanbul'), ('Mehmet', 'Ankara');
        """
    )
    conn.commit()
    conn.close()


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "smoke.sqlite"
        _make_db(db_path)
        archive = Path(tmp) / "order archive.sqlite"
        _make_db(archive)
        conn = sqlite3.connect(archive)
        conn.execute(
            "CREATE TABLE orders (customer_id INTEGER REFERENCES customers(id))"
        )
        conn.close()

        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "mcp_sqlite",
                "--read-only",
                "--db",
                str(db_path),
                "--database",
                f"archive={archive}",
                "--timeout",
                "5",
            ],
        )
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            print("tools:", names)
            assert {
                "list_databases",
                "list_indexes",
                "list_relationships",
                "database_stats",
                "list_tables",
                "describe_table",
                "sample_rows",
                "query",
                "explain_query",
            } <= set(names)

            async def call(name: str, **args: Any) -> dict[str, Any]:
                result = await session.call_tool(name, args)
                assert not result.is_error and result.structured_content is not None, (
                    result
                )
                print(f"{name}:", result.structured_content)
                return result.structured_content

            databases = await call("list_databases")
            assert databases["databases"] == ["main", "archive"]
            tables = await call("list_tables")
            assert tables["tables"] == [{"name": "customers", "type": "table"}]
            indexes = await call("list_indexes", table="customers")
            assert indexes["indexes"][0]["name"] == "by_city"
            links = await call("list_relationships", database="archive", table="orders")
            assert links["relationships"][0]["references"] == "customers"
            stats = await call("database_stats", database="archive")
            assert stats["table_count"] == 2
            described = await call("describe_table", table="customers")
            assert described["row_count"] == 2
            sampled = await call("sample_rows", table="customers", limit=1)
            assert sampled["row_count"] == 1 and sampled["truncated"]
            result = await call(
                "query",
                sql="SELECT city, COUNT(*) AS n FROM customers GROUP BY city ORDER BY city",
            )
            assert result["rows"] == [["Ankara", 1], ["Istanbul", 1]]
            sql = "SELECT * FROM customers WHERE city = :city"
            bound = await call("query", sql=sql, params={"city": "Ankara"})
            assert bound["rows"] == [[2, "Mehmet", "Ankara"]]
            plan = await call("explain_query", sql=sql, params={"city": "Ankara"})
            assert plan["plan"] and not plan["truncated"]
            rejected = await call("query", sql="DROP TABLE customers")
            assert rejected["error_type"] == "QueryError"
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

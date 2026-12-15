"""End-to-end smoke test: start the server over stdio and call every tool.

Run with:
    uv run python examples/smoke.py
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT);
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

        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_sqlite", "--db", str(db_path)],
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                print("tools:", [t.name for t in tools.tools])

                tables = await session.call_tool("list_tables", {})
                print("list_tables:", tables.content[0].text)

                described = await session.call_tool("describe_table", {"table": "customers"})
                print("describe_table:", described.content[0].text)

                sampled = await session.call_tool("sample_rows", {"table": "customers", "limit": 1})
                print("sample_rows:", sampled.content[0].text)

                result = await session.call_tool(
                    "query", {"sql": "SELECT city, COUNT(*) AS n FROM customers GROUP BY city"}
                )
                print("query:", result.content[0].text)

                plan = await session.call_tool(
                    "explain_query", {"sql": "SELECT * FROM customers WHERE city = 'Ankara'"}
                )
                print("explain_query:", plan.content[0].text)

                rejected = await session.call_tool("query", {"sql": "DROP TABLE customers"})
                print("blocked write:", rejected.content[0].text)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

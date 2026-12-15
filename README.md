# mcp-sqlite

A read-only [MCP](https://modelcontextprotocol.io) server that gives any MCP client
(Claude Desktop, Cursor, Perch Terminal, ...) safe access to a SQLite database:
inspect the schema, sample rows, run read-only SQL, and read query plans.

The official SQLite reference server was archived, so this fills a small, real gap:
a single-file, dependency-light server you can point at any `.sqlite` / `.db` file.

![mcp-sqlite terminal demo](docs/demo.svg)

## Why this exists

- **Read-only by default.** The database is opened with SQLite's own `mode=ro` URI,
  and a statement allow-list rejects anything that is not `SELECT`, `WITH`, `EXPLAIN`
  or `PRAGMA`. Writes are opt-in (`--allow-write` / `MCP_SQLITE_READONLY=0`).
- **Schema-first workflow.** Tools for listing tables, describing columns and
  sampling rows let the model learn the schema before it writes SQL.
- **One statement per call.** Multi-statement SQL and comment-hidden statements are
  rejected before they reach SQLite.
- **Bounded output.** Results are capped (`--max-rows`, default 200) and report
  `truncated: true` when the cap was hit.
- **No extra dependencies.** Just the official `mcp` SDK and the Python standard
  library (`sqlite3`).

## Install

```bash
git clone https://github.com/Furkan-Muslu/mcp-sqlite.git
cd mcp-sqlite
uv sync
```

Requires Python 3.12+.

## Run

```bash
uv run mcp-sqlite --db path/to/database.sqlite
```

Or set the environment variable and omit the flag:

```bash
export MCP_SQLITE_DB=/path/to/database.sqlite   # PowerShell: $env:MCP_SQLITE_DB="C:\path\db.sqlite"
uv run mcp-sqlite
```

### Client configuration

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "sqlite": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/mcp-sqlite", "mcp-sqlite", "--db", "/absolute/path/to/database.sqlite"]
    }
  }
}
```

Perch Terminal: add the same command/args as a stdio MCP server in Settings.

### Options

| Flag | Default | Description |
| --- | --- | --- |
| `--db PATH` | `$MCP_SQLITE_DB` | SQLite database file |
| `--read-only` | on | Force read-only mode |
| `--allow-write` | off | Allow `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/REPLACE` |
| `--max-rows N` | 200 | Row cap per query |

## Tools

| Tool | What it does |
| --- | --- |
| `list_tables()` | Lists tables and views |
| `describe_table(table)` | Columns, types, nullability, primary key, row count |
| `sample_rows(table, limit=10)` | First N rows of a table or view |
| `query(sql, max_rows=200)` | Runs one read-only SQL statement |
| `explain_query(sql)` | Returns `EXPLAIN QUERY PLAN` output |

Errors are returned as structured data (`{"error": ..., "error_type": ...}`) rather
than crashing the request, so a rejected write or a typo in SQL is just a normal
tool result.

## Example session

```text
> list_tables
{"database": ".../shop.sqlite", "count": 2, "tables": [{"name": "customers", "type": "table"}, ...]}

> describe_table {"table": "customers"}
{"table": "customers", "columns": [{"name": "id", "type": "INTEGER", "primary_key": true, ...}], "row_count": 3}

> query {"sql": "SELECT city, COUNT(*) AS n FROM customers GROUP BY city"}
{"columns": ["city", "n"], "rows": [["Ankara", 1], ["Istanbul", 1]], "row_count": 2, "truncated": false}

> query {"sql": "DROP TABLE customers"}
{"error": "Statement 'drop' is not allowed in read-only mode. Allowed: explain, pragma, select, with.", "error_type": "QueryError"}
```

## Development

```bash
uv sync
uv run pytest -q          # 14 tests
uv run python examples/demo.py   # end-to-end stdio smoke test
```

Layout:

```text
src/mcp_sqlite/
  db.py       # validation, connection, query helpers
  server.py   # MCPServer tool definitions + CLI
tests/        # unit tests (db) and server tests
examples/     # stdio smoke test
```

## License

MIT. See [LICENSE](LICENSE).

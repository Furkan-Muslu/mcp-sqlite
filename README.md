# mcp-sqlite

A read-only [MCP](https://modelcontextprotocol.io) server that gives any MCP client
(Claude Desktop, Codex Desktop, Cursor, Perch Terminal, ...) safe access to a SQLite database:
inspect the schema, sample rows, run read-only SQL, and read query plans.

The official SQLite reference server was archived, so this fills a small, real gap:
a single-file, dependency-light server you can point at any `.sqlite` / `.db` file.

![mcp-sqlite terminal demo](docs/demo.svg)

> Türkçe kullanım kılavuzu: [aşağıda](#türkçe-kullanım)

## Why this exists

- **Read-only by default.** The database is opened with SQLite's own `mode=ro` URI,
  and a statement allow-list rejects anything that is not `SELECT`, `WITH`, `EXPLAIN`
  or `PRAGMA`. A `WITH` statement that ends in `INSERT`, `UPDATE`, `DELETE` or
  `REPLACE` is rejected too. Writes are opt-in (`--allow-write` / `MCP_SQLITE_READONLY=0`).
- **Schema-first workflow.** Tools for listing tables, describing columns and
  sampling rows let the model learn the schema before it writes SQL.
- **One statement per call.** Multi-statement SQL and comment-hidden statements are
  rejected before they reach SQLite.
- **Bounded output.** Results are capped (`--max-rows`, default 200) and report
  `truncated: true` when the cap was hit. A per-call `max_rows` argument can lower
  the cap but never raise it above the server limit.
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

Codex Desktop / Codex CLI (`~/.codex/config.toml`):

```toml
[mcp_servers.sqlite]
command = "uv"
args = ["run", "--directory", "C:\\absolute\\path\\to\\mcp-sqlite", "mcp-sqlite", "--db", "C:\\absolute\\path\\to\\database.sqlite"]

# optional: pass the database path through an environment variable instead of --db
[mcp_servers.sqlite.env]
MCP_SQLITE_DB = "C:\\absolute\\path\\to\\database.sqlite"
```

With `MCP_SQLITE_DB` set, the `args` can drop `--db` and its value:

```toml
[mcp_servers.sqlite]
command = "uv"
args = ["run", "--directory", "C:\\absolute\\path\\to\\mcp-sqlite", "mcp-sqlite"]

[mcp_servers.sqlite.env]
MCP_SQLITE_DB = "C:\\absolute\\path\\to\\database.sqlite"
```

Restart Codex after editing `config.toml`; the server appears in its MCP tool list.

### Options

| Flag | Default | Description |
| --- | --- | --- |
| `--db PATH` | `$MCP_SQLITE_DB` (or `$SQLITE_DB_PATH`) | SQLite database file |
| `--read-only` | on | Force read-only mode (`MCP_SQLITE_READONLY=0` turns it off) |
| `--allow-write` | off | Allow `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/REPLACE` |
| `--max-rows N` | 200 | Server-wide row cap per query |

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
uv run pytest -q          # 27 tests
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

## Türkçe Kullanım

Bu sunucu, bir SQLite veritabanını MCP istemcilerine (Claude Desktop, Codex Desktop, Cursor,
Perch Terminal, ...) güvenle açar: şemayı incele, örnek satırlara bak, salt-okunur
SQL çalıştır ve sorgu planını gör.

### Ne işe yarar?

SQL yazmadan kendi veritabanına doğal dille soru sormanı sağlar. Asistan önce
tabloları ve kolonları öğrenir, sonra SQL'i kendisi yazıp çalıştırır.

### Kurulum

Python 3.12+ gerekir.

```bash
git clone https://github.com/Furkan-Muslu/mcp-sqlite.git
cd mcp-sqlite
uv sync
```

### Çalıştırma

```bash
uv run mcp-sqlite --db yol/veritabani.sqlite
```

Ya da ortam değişkenini ayarlayıp `--db` bayrağını atla:

```powershell
$env:MCP_SQLITE_DB="C:\yol\veritabani.sqlite"
uv run mcp-sqlite
```

```bash
export MCP_SQLITE_DB=/yol/veritabani.sqlite
uv run mcp-sqlite
```

### İstemci ayarı

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "sqlite": {
      "command": "uv",
      "args": ["run", "--directory", "/mcp-sqlite/kopyasinin/tam/yolu", "mcp-sqlite", "--db", "/veritabani/dosyasinin/tam/yolu.sqlite"]
    }
  }
}
```

Perch Terminal: aynı command/args değerlerini Settings içinde bir stdio MCP sunucusu
olarak ekle.

Codex Desktop / Codex CLI (`~/.codex/config.toml`):

```toml
[mcp_servers.sqlite]
command = "uv"
args = ["run", "--directory", "C:\\mcp-sqlite\\kopyası", "mcp-sqlite", "--db", "C:\\veritabani\\dosyasi.sqlite"]

# isteğe bağlı: veritabanı yolunu --db yerine ortam değişkeniyle ver
[mcp_servers.sqlite.env]
MCP_SQLITE_DB = "C:\\veritabani\\dosyasi.sqlite"
```

`MCP_SQLITE_DB` ayarlıysa `args` içinden `--db` ve değeri çıkarılabilir:

```toml
[mcp_servers.sqlite]
command = "uv"
args = ["run", "--directory", "C:\\mcp-sqlite\\kopyası", "mcp-sqlite"]

[mcp_servers.sqlite.env]
MCP_SQLITE_DB = "C:\\veritabani\\dosyasi.sqlite"
```

`config.toml` düzenlendikten sonra Codex'i yeniden başlat; sunucu MCP araç listesinde görünür.

### Seçenekler

| Bayrak | Varsayılan | Açıklama |
| --- | --- | --- |
| `--db YOL` | `$MCP_SQLITE_DB` (veya `$SQLITE_DB_PATH`) | SQLite veritabanı dosyası |
| `--read-only` | açık | Salt-okunur modu zorlar (`MCP_SQLITE_READONLY=0` kapatır) |
| `--allow-write` | kapalı | `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/REPLACE` izni verir |
| `--max-rows N` | 200 | Sorgu başına sunucu geneli satır sınırı |

### Araçlar

| Araç | Ne yapar |
| --- | --- |
| `list_tables()` | Tablo ve view'ları listeler |
| `describe_table(table)` | Kolonlar, tipler, null izni, primary key, satır sayısı |
| `sample_rows(table, limit=10)` | Tablo veya view'un ilk N satırı |
| `query(sql, max_rows=200)` | Tek bir salt-okunur SQL ifadesi çalıştırır |
| `explain_query(sql)` | `EXPLAIN QUERY PLAN` çıktısını döndürür |

### Güvenlik

- Varsayılan olarak salt-okunur: veritabanı SQLite'ın `mode=ro` URI'si ile açılır.
- İfade allow-list'i yalnızca `SELECT`, `WITH`, `EXPLAIN` ve `PRAGMA` kabul eder;
  `DROP TABLE` veya `DELETE` reddedilir. `WITH` ile başlayıp `INSERT`, `UPDATE`,
  `DELETE` veya `REPLACE` ile biten ifadeler de reddedilir.
- Çağrı başına tek ifade: çok ifadeli SQL ve yorumla gizlenmiş ikinci ifadeler
  SQLite'a ulaşmadan reddedilir.
- Sonuçlar `--max-rows` ile sınırlanır (varsayılan 200) ve sınır aşılırsa
  `truncated: true` döner. Çağrı başına `max_rows` argümanı sınırı düşürebilir,
  sunucu sınırının üzerine çıkaramaz.
- Hatalar isteği düşürmez, yapılandırılmış veri olarak döner:
  `{"error": ..., "error_type": ...}`.

### Geliştirme

```bash
uv sync
uv run pytest -q                # 27 test
uv run python examples/demo.py  # uçtan uca stdio smoke testi
```

## License

MIT. See [LICENSE](LICENSE).

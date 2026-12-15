# mcp-sqlite

<!-- mcp-name: io.github.Furkan-Muslu/mcp-sqlite -->

A [Model Context Protocol](https://modelcontextprotocol.io) server that gives MCP clients
(Claude Desktop, Codex Desktop, Cursor, Perch Terminal, ...) access to one or more SQLite files.
Inspect schemas, indexes and relationships, sample rows, bind SQL parameters and read query plans.

The official SQLite reference server was archived, so this fills a small, real gap:
a lightweight server you can point at an existing SQLite file.

![mcp-sqlite terminal demo](https://raw.githubusercontent.com/Furkan-Muslu/mcp-sqlite/main/docs/demo.png)

> Türkçe kullanım kılavuzu: [aşağıda](#türkçe-kullanım)

## Why this exists

- **Read-only by default.** SQLite enforces `mode=ro` and `query_only`.
  The server accepts `SELECT`, read-only `WITH`, `EXPLAIN` and selected metadata
  queries such as `PRAGMA table_info(customers)`. Settings cannot be changed via
  `PRAGMA`. Writes require `--allow-write` or `MCP_SQLITE_READONLY=0`.
- **Schema-first workflow.** Tools for listing tables, describing columns and
  sampling rows let the model learn the schema before it writes SQL.
- **One statement per call.** Multi-statement SQL and comment-hidden statements are
  rejected before they reach SQLite.
- **Bounded output.** Queries, samples and plans return at most `--max-rows`
  rows (default 200). `truncated: true` means more rows were available. Per-call
  limits can only lower the cap. Schema listings and counts are complete.
- **No extra dependencies.** Just the official `mcp` SDK and the Python standard
  library (`sqlite3`).

## Install

```bash
git clone https://github.com/Furkan-Muslu/mcp-sqlite.git
cd mcp-sqlite
uv sync
```

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

The distribution name is **`mcp-sqlite-fm`**. `uvx mcp-sqlite` resolves to a
different project on PyPI. To run this checkout without installing it globally:

```bash
uvx --from . mcp-sqlite-fm --db path/to/database.sqlite
```

From [PyPI](https://pypi.org/project/mcp-sqlite-fm/), use `uvx mcp-sqlite-fm --db path/to/database.sqlite`.

### MCP Registry

In a client that supports the official MCP Registry, search for
`io.github.Furkan-Muslu/mcp-sqlite`. Set `MCP_SQLITE_DB` to the absolute path
of an existing SQLite file on the machine running the client. The client
launches `mcp-sqlite-fm` locally via `uvx` over stdio.

## Run

```bash
uv run mcp-sqlite --db path/to/database.sqlite
```

Or set the environment variable and omit the flag:

```bash
export MCP_SQLITE_DB=/path/to/database.sqlite   # PowerShell: $env:MCP_SQLITE_DB="C:\path\db.sqlite"
uv run mcp-sqlite
```

This starts a stdio server. It waits for an MCP client; it is not a SQL prompt.

### Named databases and table permissions

```bash
uv run mcp-sqlite --db shop.sqlite --database "archive=old shop.sqlite" --read-only --allow-table customers --allow-table orders --timeout 3
```

`--db` supplies the default alias `main`. With only `--database NAME=PATH`, the first
alias is the default. Explicit files take precedence over environment variables.
Every tool except `list_databases` accepts an optional `database` alias. One call
uses one file; SQL cannot attach other files. Write mode applies to all aliases.

Table filters apply to every alias and require read-only mode. Repeat either flag
for more names. Deny wins. SQLite checks table reads in joins, CTEs and views.
A view and its underlying tables must all be visible. With filters active, use
the schema tools instead of SQL `PRAGMA` or catalog queries. File sizes and
page counts still describe the entire database.

```text
query {"database":"archive","sql":"SELECT name FROM customers WHERE id = ?","params":[1]}
explain_query {"sql":"SELECT * FROM orders WHERE customer_id = :id","params":{"id":1}}
```

Use a JSON array for `?` and an object for `:name` (without the colon in the
key). Parameters bind values, not table or column names.

### Try it with MCP Inspector

From the project directory, replace `path/to/database.sqlite` with an existing
file. The [MCP Inspector](https://github.com/modelcontextprotocol/inspector)
starts the server itself. Inspector 2.19.0 requires Node.js `^22.23.4`,
`^24.22.1` or `>=26.12.1` and `npx`.

```bash
npx -y -p @modelcontextprotocol/inspector@2.19.0 mcp-inspector --web -- uv run mcp-sqlite --read-only --db "path/to/database.sqlite"
```

1. Open the local URL printed in the terminal if the browser does not open.
2. Connect to the supplied **stdio** server and open **Tools**. You should see nine tools.
3. Run `list_tables` with `{}`. Use a returned name in `describe_table` or `sample_rows`.
4. Run `query` with `{"sql":"SELECT 1 AS ok"}`. Expect `columns: ["ok"]` and `rows: [[1]]`.
   Stop Inspector with `Ctrl+C`.

To check the same connection without a browser:

```bash
npx -y -p @modelcontextprotocol/inspector@2.19.0 mcp-inspector --cli --method tools/list -- uv run mcp-sqlite --read-only --db "path/to/database.sqlite"
npx -y -p @modelcontextprotocol/inspector@2.19.0 mcp-inspector --cli --method tools/call --tool-name query --tool-arg "sql=SELECT 1 AS ok" -- uv run mcp-sqlite --read-only --db "path/to/database.sqlite"
```

On Windows, use `npx.cmd` if PowerShell blocks `npx.ps1`. With an older Node
runtime, add `-p node@26.15.0` immediately after `-y` for this invocation.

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
| `--database NAME=PATH` | none | Add a named file; repeatable |
| `--timeout SECONDS` | 5 | Positive SQLite execution budget per call; also sets the lock wait limit |
| `--allow-table NAME` | all | Only expose listed tables/views; repeatable |
| `--deny-table NAME` | none | Hide listed tables/views; repeatable |
| `--read-only` | on | Force read-only mode, even if `MCP_SQLITE_READONLY=0` |
| `--allow-write` | off | Allow `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/REPLACE` |
| `--max-rows N` | 200 | Positive row cap for queries, samples and plans |

## Tools

| Tool | What it does |
| --- | --- |
| `list_databases()` | Lists aliases and the default |
| `list_tables()` | Lists tables and views |
| `describe_table(table)` | Columns, types, nullability, primary key, row count |
| `list_indexes(table?)` | Ordered keys, expressions, uniqueness and partial indexes |
| `list_relationships(table?)` | Outgoing foreign keys, including composite keys and update/delete rules |
| `database_stats()` | Logical size, free bytes, page and object counts, journal mode |
| `sample_rows(table, limit=10)` | First N rows of a table or view |
| `query(sql, max_rows=server_limit, params?)` | Runs one SQL statement in the configured mode |
| `explain_query(sql, params?)` | Returns `EXPLAIN QUERY PLAN` output |

SQLite BLOBs are returned as `{"base64":"..."}` and infinities as `"inf"` or `"-inf"`.
In write mode, foreign keys are enforced. `row_count` counts returned rows, or
affected rows for writes without `RETURNING`. The output cap never limits how
many rows a write changes.

SQL errors are returned as structured data (`{"error": ..., "error_type": ...}`) rather
than crashing the request, so a rejected write or a typo in SQL is just a normal
tool result. Long-running SQLite operations are interrupted via the progress
handler (`QueryTimeout`). The budget is not a hard deadline on operating system I/O.

## Example session

```text
> list_tables
{"database": ".../shop.sqlite", "count": 1, "tables": [{"name": "customers", "type": "table"}]}

> describe_table {"table": "customers"}
{"table": "customers", "columns": [{"name": "id", "type": "INTEGER", "primary_key": true, ...}], "row_count": 2}

> query {"sql": "SELECT city, COUNT(*) AS n FROM customers GROUP BY city"}
{"columns": ["city", "n"], "rows": [["Ankara", 1], ["Istanbul", 1]], "row_count": 2, "truncated": false}

> query {"sql": "DROP TABLE customers"}
{"error": "Statement 'drop' is not allowed in read-only mode. Allowed: explain, pragma, select, with.", "error_type": "QueryError"}
```

## Development

```bash
uv sync
uv run pytest -q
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

Bu sunucu, bir veya daha fazla SQLite veritabanını MCP istemcilerine (Claude Desktop, Codex Desktop, Cursor,
Perch Terminal, ...) güvenle açar: şemayı incele, örnek satırlara bak, salt-okunur
SQL çalıştır ve sorgu planını gör.

### Ne işe yarar?

SQL yazmadan kendi veritabanına doğal dille soru sormanı sağlar. Asistan önce
tabloları ve kolonları öğrenir, sonra SQL'i kendisi yazıp çalıştırır.

### Kurulum

Python 3.12+ ve [uv](https://docs.astral.sh/uv/) gerekir.

```bash
git clone https://github.com/Furkan-Muslu/mcp-sqlite.git
cd mcp-sqlite
uv sync
```

Dağıtım adı **`mcp-sqlite-fm`**. `uvx mcp-sqlite` PyPI'de başka bir projeyi
çalıştırır. Bu klasördeki sürümü `uvx --from . mcp-sqlite-fm --db yol/veritabani.sqlite`
ile, PyPI'de yayımlanmış sürümü ise `uvx mcp-sqlite-fm --db yol/veritabani.sqlite` ile çalıştırabilirsin.

### MCP Registry

Resmî MCP Registry'yi destekleyen istemcide `io.github.Furkan-Muslu/mcp-sqlite`
adını ara. `MCP_SQLITE_DB` alanına istemcinin çalıştığı bilgisayardaki mevcut
SQLite dosyasının tam yolunu gir. İstemci sunucuyu `uvx` ile yerel olarak
başlatır ve stdio üzerinden bağlanır.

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

Sunucu stdio üzerinden bir MCP istemcisinin bağlanmasını bekler. Terminale doğrudan SQL yazılmaz.

### Çoklu veritabanı ve tablo izinleri

```bash
uv run mcp-sqlite --db shop.sqlite --database "arsiv=eski magaza.sqlite" --read-only --allow-table customers --allow-table orders --timeout 3
```

`--db` ile verilen dosyanın adı `main` olur. Yalnızca `--database AD=YOL`
kullanırsan ilk ad varsayılandır. Komut satırındaki dosyalar ortam değişkenlerine
göre önceliklidir. `list_databases` dışındaki her araç isteğe bağlı `database`
alanını kabul eder. Her çağrı tek dosyada çalışır. Yazma izni tüm dosyalara uygulanır.

Tablo filtreleri tüm dosyalarda geçerlidir ve salt-okunur mod gerektirir. Bayraklar
tekrarlanabilir. Engelleme önceliklidir. SQLite, JOIN ve CTE içindeki okumaları da
denetler. Bir görünümün kendisi ve kullandığı tablolar erişilebilir olmalıdır.
Filtre varken `PRAGMA` veya sistem tabloları yerine şema araçlarını kullan.
Boyut ve sayfa istatistikleri dosyanın tamamını kapsar.

```text
query {"database":"arsiv","sql":"SELECT name FROM customers WHERE id = ?","params":[1]}
explain_query {"sql":"SELECT * FROM orders WHERE customer_id = :id","params":{"id":1}}
```

`?` için JSON dizisi, `:ad` için anahtarında iki nokta bulunmayan JSON nesnesi kullan.
Parametreler yalnızca değerler içindir; tablo veya kolon adı olarak kullanılamaz.

### MCP Inspector ile dene

Proje klasöründe aşağıdaki komutu çalıştır. `yol/veritabani.sqlite` yerine
mevcut bir dosyanın yolunu yaz. [MCP Inspector](https://github.com/modelcontextprotocol/inspector)
sunucuyu kendisi başlatır. Inspector 2.19.0 için Node.js `^22.23.4`,
`^24.22.1` veya `>=26.12.1` ve `npx` gerekir.

```bash
npx -y -p @modelcontextprotocol/inspector@2.19.0 mcp-inspector --web -- uv run mcp-sqlite --read-only --db "yol/veritabani.sqlite"
```

1. Tarayıcı otomatik açılmazsa terminalde yazan yerel adresi aç.
2. Hazır gelen **stdio** sunucusuna bağlan. **Tools** bölümünde dokuz araç görünmeli.
3. `list_tables` aracını `{}` ile çalıştır. Dönen tablo adlarından birini
   `describe_table` veya `sample_rows` aracının `table` alanına yaz.
4. `query` aracına `{"sql":"SELECT 1 AS ok"}` gönder. Sonuçta `columns: ["ok"]`
   ve `rows: [[1]]` görmelisin. Kapatmak için terminalde `Ctrl+C` kullan.

Tarayıcı kullanmadan araç listesini ve örnek sorguyu kontrol etmek için:

```bash
npx -y -p @modelcontextprotocol/inspector@2.19.0 mcp-inspector --cli --method tools/list -- uv run mcp-sqlite --read-only --db "yol/veritabani.sqlite"
npx -y -p @modelcontextprotocol/inspector@2.19.0 mcp-inspector --cli --method tools/call --tool-name query --tool-arg "sql=SELECT 1 AS ok" -- uv run mcp-sqlite --read-only --db "yol/veritabani.sqlite"
```

PowerShell `npx.ps1` dosyasını engellerse `npx.cmd` kullan. Node sürümün eskiyse
`-y` seçeneğinden hemen sonra `-p node@26.15.0` ekleyerek bu komut için uyumlu sürümü kullanabilirsin.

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
| `--database AD=YOL` | yok | Adlandırılmış dosya ekler; tekrarlanabilir |
| `--timeout SANİYE` | 5 | Çağrı başına SQLite çalışma süresi ve kilit bekleme sınırı |
| `--allow-table AD` | tümü | Yalnızca belirtilen tablo ve görünümleri açar |
| `--deny-table AD` | yok | Belirtilen tablo ve görünümleri gizler |
| `--read-only` | açık | `MCP_SQLITE_READONLY=0` olsa bile salt-okunur modu zorlar |
| `--allow-write` | kapalı | `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/REPLACE` izni verir |
| `--max-rows N` | 200 | Sorgu, örnek ve plan sonuçları için pozitif satır sınırı |

### Araçlar

| Araç | Ne yapar |
| --- | --- |
| `list_databases()` | Veritabanı adlarını ve varsayılanı gösterir |
| `list_tables()` | Tablo ve view'ları listeler |
| `describe_table(table)` | Kolonlar, tipler, null izni, primary key, satır sayısı |
| `list_indexes(table?)` | İndeks sütunlarını, sırasını, benzersizlik ve kısmi indeks bilgilerini verir |
| `list_relationships(table?)` | Birleşik anahtarlar dahil yabancı anahtarları ve güncelleme/silme kurallarını gösterir |
| `database_stats()` | Boyut, boş alan, sayfa ve nesne sayıları, günlükleme modu |
| `sample_rows(table, limit=10)` | Tablo veya view'un ilk N satırı |
| `query(sql, max_rows=server_limit, params?)` | Seçili modda tek bir SQL ifadesi çalıştırır |
| `explain_query(sql, params?)` | `EXPLAIN QUERY PLAN` çıktısını döndürür |

### Güvenlik

- Varsayılan mod salt-okunurdur. SQLite `mode=ro` ve `query_only` uygular.
  `SELECT`, okuma amaçlı `WITH`, `EXPLAIN` ve `PRAGMA table_info(customers)`
  gibi belirli bilgi sorguları kabul edilir. `PRAGMA` ile ayar değiştirilemez.
- Yazma izni `--allow-write` veya `MCP_SQLITE_READONLY=0` ile açılır. Yabancı
  anahtarlar denetlenir. `row_count`, dönen satır sayısını; `RETURNING`
  kullanılmayan yazmalarda ise etkilenen satır sayısını gösterir.
- Çağrı başına tek ifade: çok ifadeli SQL ve yorumla gizlenmiş ikinci ifadeler
  SQLite'a ulaşmadan reddedilir.
- Sorgu, örnek ve plan çıktıları `--max-rows` ile sınırlanır (varsayılan 200).
  Daha fazla satır varsa `truncated: true` döner. Çağrı başına sınır yalnızca
  düşürülebilir. Bu sınır şema listelerini, sayımları veya yazma işleminin
  etkilediği satır sayısını kısıtlamaz.
- BLOB değerleri `{"base64":"..."}`, sonsuzluk değerleri `"inf"` veya `"-inf"` olarak döner.
- SQLite ilerleme denetimi süreyi aşan sorguları `QueryTimeout` ile keser.
  İşletim sisteminin disk işlemleri için kesin bir süre garantisi vermez.
- Hatalar isteği düşürmez, yapılandırılmış veri olarak döner:
  `{"error": ..., "error_type": ...}`.

### Geliştirme

```bash
uv sync
uv run pytest -q
uv run python examples/demo.py  # uçtan uca stdio smoke testi
```

## License

MIT. See [LICENSE](LICENSE).

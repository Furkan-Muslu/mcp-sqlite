from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from mcp_sqlite import db


@pytest.fixture()
def sample_db(tmp_path: Path) -> Path:
    path = tmp_path / "shop.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            city TEXT
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            total REAL NOT NULL
        );
        INSERT INTO customers (name, city) VALUES
            ('Ayse', 'Istanbul'), ('Mehmet', 'Ankara'), ('Zeynep', NULL);
        INSERT INTO orders (customer_id, total) VALUES
            (1, 120.5), (1, 80.0), (2, 42.0);
        CREATE VIEW big_orders AS SELECT * FROM orders WHERE total > 100;
        """
    )
    conn.commit()
    conn.close()
    return path


def test_list_tables_includes_tables_and_views(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    tables = db.list_tables(conn)
    conn.close()
    names = {t["name"] for t in tables}
    assert {"customers", "orders", "big_orders"} <= names


def test_describe_table_reports_columns_and_row_count(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    info = db.describe_table(conn, "customers")
    conn.close()
    assert info["row_count"] == 3
    by_name = {c["name"]: c for c in info["columns"]}
    assert by_name["id"]["primary_key"] is True
    assert by_name["name"]["notnull"] is True
    assert by_name["city"]["notnull"] is False


def test_describe_unknown_table_raises(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    with pytest.raises(db.QueryError):
        db.describe_table(conn, "nope")
    conn.close()


def test_run_query_returns_columns_and_rows(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    result = db.run_query(conn, "SELECT name, city FROM customers ORDER BY id")
    conn.close()
    assert result.columns == ["name", "city"]
    assert result.rows[0] == ["Ayse", "Istanbul"]
    assert result.row_count == 3
    assert result.truncated is False


def test_run_query_truncates_at_max_rows(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    result = db.run_query(conn, "SELECT * FROM orders", max_rows=2)
    conn.close()
    assert result.row_count == 2
    assert result.truncated is True


def test_read_only_blocks_writes(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    with pytest.raises(db.QueryError):
        db.run_query(conn, "DELETE FROM customers")
    conn.close()


def test_write_mode_allows_insert(sample_db: Path) -> None:
    conn = db.connect(sample_db, read_only=False)
    result = db.run_query(
        conn,
        "INSERT INTO customers (name, city) VALUES ('Ali', 'Izmir')",
        allow_write=True,
    )
    conn.close()
    assert result.row_count == 1

    check = db.connect(sample_db)
    count = check.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    check.close()
    assert count == 4


def test_multiple_statements_rejected(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    with pytest.raises(db.QueryError):
        db.run_query(conn, "SELECT 1; DROP TABLE customers")
    conn.close()


def test_comments_do_not_hide_a_second_statement(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    with pytest.raises(db.QueryError):
        db.run_query(conn, "SELECT 1 -- harmless\n; DELETE FROM customers")
    conn.close()


def test_semicolon_inside_string_is_not_a_split(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    result = db.run_query(conn, "SELECT 'a;b' AS s")
    conn.close()
    assert result.rows == [["a;b"]]


def test_missing_database_file_raises(tmp_path: Path) -> None:
    with pytest.raises(db.QueryError):
        db.connect(tmp_path / "missing.sqlite")


def test_explain_query_plan(sample_db: Path) -> None:
    conn = db.connect(sample_db)
    statement = db.validate_sql("SELECT * FROM orders WHERE total > 50")
    cur = conn.execute(f"EXPLAIN QUERY PLAN {statement}")
    rows = cur.fetchall()
    conn.close()
    assert rows


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (SELECT 1) DELETE FROM customers",
        "WITH a AS (SELECT 1), b AS (SELECT 2) UPDATE customers SET name = 'x'",
        "WITH x AS (SELECT 1) INSERT INTO customers (name) SELECT 'x'",
        "WITH x AS MATERIALIZED (SELECT 1) DELETE FROM customers",
    ],
)
def test_with_statement_cannot_hide_a_write(sql: str) -> None:
    with pytest.raises(db.QueryError):
        db.validate_sql(sql, allow_write=False)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (SELECT 1) SELECT * FROM x",
        "WITH a AS (SELECT 1), b AS (SELECT 2) SELECT * FROM a, b",
        'WITH x AS (SELECT 1 AS "update") SELECT "update" FROM x',
        "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c WHERE n < 5) SELECT * FROM c",
    ],
)
def test_with_statement_reads_are_allowed(sample_db: Path, sql: str) -> None:
    with closing(db.connect(sample_db)) as conn:
        assert db.run_query(conn, sql).rows


def test_connect_handles_paths_with_spaces(tmp_path: Path) -> None:
    path = tmp_path / "my shop.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.commit()
    conn.close()

    ro = db.connect(path)
    assert ro.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    ro.close()


def test_returning_persists_all_changes_when_output_is_capped(sample_db: Path) -> None:
    with closing(db.connect(sample_db, read_only=False)) as conn:
        result = db.run_query(
            conn,
            "UPDATE customers SET city = 'Izmir' RETURNING id",
            allow_write=True,
            max_rows=1,
        )
        assert result.truncated and result.row_count == 1
    with closing(db.connect(sample_db)) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM customers WHERE city='Izmir'"
            ).fetchone()[0]
            == 3
        )


def test_cte_write_reports_actual_changes(sample_db: Path) -> None:
    with closing(db.connect(sample_db, read_only=False)) as conn:
        result = db.run_query(
            conn,
            "WITH ids AS (SELECT id FROM customers WHERE id < 3) "
            "UPDATE customers SET city='Izmir' WHERE id IN ids",
            allow_write=True,
        )
        assert result.row_count == 2


def test_failed_write_rolls_back_and_enforces_foreign_keys(sample_db: Path) -> None:
    with closing(db.connect(sample_db, read_only=False)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            db.run_query(conn, "DELETE FROM customers", allow_write=True)
        assert not conn.in_transaction
        assert db.run_query(conn, "SELECT count(*) FROM customers").rows == [[3]]


def test_quoted_identifiers_and_comments(sample_db: Path) -> None:
    with closing(db.connect(sample_db)) as conn:
        result = db.run_query(
            conn,
            'WITH/* comment */"ş""op"([x;)]) AS NOT MATERIALIZED '
            "(SELECT 'it''s; ok') SELECT [x;)] FROM \"ş\"\"op\"; -- end",
        )
        assert result.rows == [["it's; ok"]]


@pytest.mark.parametrize(
    "sql",
    [
        "PRAGMA foreign_keys = OFF",
        "PRAGMA main.user_version(3)",
        "EXPLAIN PRAGMA journal_mode = WAL",
    ],
)
def test_pragma_settings_rejected_in_both_modes(sql: str) -> None:
    for write in (False, True):
        with pytest.raises(db.QueryError, match="PRAGMA"):
            db.validate_sql(sql, allow_write=write)


def test_metadata_pragmas_and_read_only_connection(sample_db: Path) -> None:
    with closing(db.connect(sample_db)) as conn:
        assert db.run_query(conn, "PRAGMA main.table_info(customers)").row_count == 3
        assert db.run_query(conn, "PRAGMA query_only").rows == [[1]]
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE customers SET city = 'Izmir'")


def test_schema_includes_generated_columns_and_sqlite_prefix(sample_db: Path) -> None:
    with closing(db.connect(sample_db, read_only=False)) as conn:
        conn.execute('CREATE TABLE sqliteData (n INT, "twice" INT AS (n*2))')
        assert "sqliteData" in {t["name"] for t in db.list_tables(conn)}
        columns = db.describe_table(conn, "SQLITEDATA")["columns"]
        assert [col["name"] for col in columns] == ["n", "twice"]

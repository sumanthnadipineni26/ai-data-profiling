"""
Persists full profiling run results (question, SQL, execution result,
finding) to a local SQLite database, separate from the LLM question/answer
cache. This is what lets the Streamlit UI show a proper results *table*
that survives app restarts, and lets you compare runs over time.
"""
import sqlite3
import json
import os
from datetime import datetime

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    schema_hash TEXT NOT NULL,
    database_name TEXT,
    executed_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS results (
    result_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    check_id TEXT NOT NULL,
    table_name TEXT NOT NULL,
    category TEXT NOT NULL,
    question TEXT NOT NULL,
    sql_query TEXT NOT NULL,
    severity TEXT,
    status TEXT,
    summary TEXT,
    row_count INTEGER,
    sample_rows_json TEXT,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);
"""


class ResultsStore:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def save_run(self, schema_hash: str, database_name: str, items: list) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs (schema_hash, database_name, executed_at) VALUES (?, ?, ?)",
            (schema_hash, database_name, datetime.now().isoformat()),
        )
        run_id = cur.lastrowid

        for item in items:
            finding = item.get("finding", {}) or {}
            exec_result = item.get("execution_result", {}) or {}
            sample_rows = {
                "columns": exec_result.get("columns", []),
                "rows": exec_result.get("rows", [])[:20],
            }
            self.conn.execute(
                """INSERT INTO results
                   (run_id, check_id, table_name, category, question, sql_query,
                    severity, status, summary, row_count, sample_rows_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, item.get("id", ""), item.get("table", ""), item.get("category", ""),
                    item.get("question", ""), item.get("sql_query", ""), item.get("severity", ""),
                    finding.get("status", ""), finding.get("summary", ""),
                    exec_result.get("row_count", 0), json.dumps(sample_rows, default=str),
                ),
            )
        self.conn.commit()
        return run_id

    def get_run(self, run_id: int) -> list:
        cur = self.conn.execute(
            "SELECT check_id, table_name, category, question, sql_query, severity, "
            "status, summary, row_count, sample_rows_json FROM results WHERE run_id = ?",
            (run_id,),
        )
        cols = ["check_id", "table_name", "category", "question", "sql_query",
                "severity", "status", "summary", "row_count", "sample_rows_json"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def list_runs(self, schema_hash: str = None) -> list:
        if schema_hash:
            cur = self.conn.execute(
                "SELECT run_id, schema_hash, database_name, executed_at FROM runs "
                "WHERE schema_hash = ? ORDER BY run_id DESC", (schema_hash,),
            )
        else:
            cur = self.conn.execute(
                "SELECT run_id, schema_hash, database_name, executed_at FROM runs ORDER BY run_id DESC"
            )
        cols = ["run_id", "schema_hash", "database_name", "executed_at"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def latest_run_id(self, schema_hash: str) -> int:
        runs = self.list_runs(schema_hash)
        return runs[0]["run_id"] if runs else None

    def close(self):
        self.conn.close()

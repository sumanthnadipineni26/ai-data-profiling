"""
SQLite cache: (schema_hash, rule_id) -> generated {question, sql_query, ...}

This is what actually guarantees "same schema -> same questions/queries":
once a rule instance has been phrased by the LLM for a given schema, every
future run reads the cached result instead of calling the LLM again.
"""
import sqlite3
import json
import os

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS profiling_cache (
    schema_hash TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (schema_hash, rule_id)
);
"""


class CacheStore:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.execute(SCHEMA_SQL)
        self.conn.commit()

    def get(self, schema_hash: str, rule_id: str):
        cur = self.conn.execute(
            "SELECT payload FROM profiling_cache WHERE schema_hash = ? AND rule_id = ?",
            (schema_hash, rule_id),
        )
        row = cur.fetchone()
        return json.loads(row[0]) if row else None

    def set(self, schema_hash: str, rule_id: str, payload: dict):
        self.conn.execute(
            "INSERT OR REPLACE INTO profiling_cache (schema_hash, rule_id, payload) VALUES (?, ?, ?)",
            (schema_hash, rule_id, json.dumps(payload)),
        )
        self.conn.commit()

    def all_for_schema(self, schema_hash: str):
        cur = self.conn.execute(
            "SELECT rule_id, payload FROM profiling_cache WHERE schema_hash = ?",
            (schema_hash,),
        )
        return {rid: json.loads(payload) for rid, payload in cur.fetchall()}

    def close(self):
        self.conn.close()

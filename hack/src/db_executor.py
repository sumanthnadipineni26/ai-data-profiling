"""
Executes the LLM-generated queries against the real SQL Server database
(the same instance you'd connect to via SSMS), with safety guards:
  - SELECT-only enforcement (via sqlglot AST check, not just string matching)
  - query timeout
  - row cap safety net
"""
import re
import pyodbc
import sqlglot
from sqlglot import exp

import config


def build_connection_string(server, database, user=None, password=None, driver=None, trusted="yes") -> str:
    driver = driver or config.SQL_DRIVER
    if user and password:
        return (
            f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
            f"UID={user};PWD={password};"
        )
    return (
        f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
        f"Trusted_Connection={trusted};"
    )


def get_connection_to(server, database, user=None, password=None, driver=None,
                       trusted="yes", timeout=None):
    conn_str = build_connection_string(server, database, user, password, driver, trusted)
    return pyodbc.connect(conn_str, timeout=timeout or config.QUERY_TIMEOUT_SECONDS)


def get_connection():
    return get_connection_to(
        config.SQL_SERVER, config.SQL_DATABASE, config.SQL_USER, config.SQL_PASSWORD,
        config.SQL_DRIVER, config.SQL_TRUSTED_CONNECTION,
    )


def is_safe_select(sql_query: str) -> bool:
    try:
        parsed = sqlglot.parse_one(sql_query, read="tsql")
    except Exception:
        return False

    if not isinstance(parsed, (exp.Select, exp.Union)):
        return False

    forbidden = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Alter,
                 exp.Create, exp.Merge, exp.TruncateTable)
    for node in parsed.walk():
        if isinstance(node[0], forbidden):
            return False

    if ";" in sql_query.strip().rstrip(";"):
        return False

    return True


def _apply_row_cap(sql_query: str) -> str:
    upper = sql_query.strip().upper()
    if re.match(r"^\s*SELECT\s+TOP\s+\d+", upper):
        return sql_query
    if any(agg in upper for agg in ("COUNT(", "SUM(", "AVG(", "GROUP BY")):
        return sql_query
    return re.sub(r"^\s*SELECT\s+", f"SELECT TOP {config.QUERY_ROW_LIMIT} ", sql_query, count=1, flags=re.IGNORECASE)


def run_query(conn, sql_query: str) -> dict:
    if config.ALLOW_ONLY_SELECT and not is_safe_select(sql_query):
        return {"error": "Query rejected: only single read-only SELECT statements are allowed.", "columns": [], "rows": [], "row_count": 0}

    safe_query = _apply_row_cap(sql_query)
    try:
        cursor = conn.cursor()
        cursor.execute(safe_query)
        columns = [d[0] for d in cursor.description] if cursor.description else []
        rows = [list(r) for r in cursor.fetchall()]
        cursor.close()
        return {"columns": columns, "rows": rows, "row_count": len(rows), "error": None}
    except Exception as e:
        return {"error": str(e), "columns": [], "rows": [], "row_count": 0}


def run_all(profiling_items: list, conn=None) -> list:
    own_conn = False
    if conn is None:
        conn = get_connection()
        own_conn = True

    try:
        for item in profiling_items:
            item["execution_result"] = run_query(conn, item["sql_query"])
    finally:
        if own_conn:
            conn.close()

    return profiling_items

"""
Loads schema metadata directly from a live SQL Server database via
INFORMATION_SCHEMA / sys catalog views, instead of requiring a schema.sql
export. Produces the exact same normalized shape as
src/schema_parser.py's parse_schema_text() (a {"tables": {...}} dict with
columns/primary_key/unique_columns/foreign_keys per table), so the rest of
the pipeline (hashing, rule engine, LLM generation, execution) doesn't need
to know or care whether the schema came from a file or a live connection.
"""
from src.db_executor import get_connection_to


def list_databases(server, user=None, password=None, driver=None, trusted="yes") -> list:
    conn = get_connection_to(server, "master", user, password, driver, trusted)
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 ORDER BY name;")
        return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def _format_type(data_type: str, char_len, num_precision, num_scale) -> str:
    dt = (data_type or "").upper()
    if dt in ("VARCHAR", "NVARCHAR", "CHAR", "NCHAR"):
        if char_len is None:
            return dt
        if char_len == -1:
            return f"{dt}(MAX)"
        return f"{dt}({char_len})"
    if dt in ("DECIMAL", "NUMERIC"):
        if num_precision is not None and num_scale is not None:
            return f"{dt}({num_precision},{num_scale})"
        return dt
    return dt


def load_schema_from_db(server, database, user=None, password=None, driver=None, trusted="yes") -> dict:
    conn = get_connection_to(server, database, user, password, driver, trusted)
    try:
        cur = conn.cursor()
        schema = {"tables": {}}

        cur.execute("""
            SELECT c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.CHARACTER_MAXIMUM_LENGTH,
                   c.NUMERIC_PRECISION, c.NUMERIC_SCALE, c.IS_NULLABLE
            FROM INFORMATION_SCHEMA.COLUMNS c
            JOIN INFORMATION_SCHEMA.TABLES t
              ON c.TABLE_NAME = t.TABLE_NAME AND c.TABLE_SCHEMA = t.TABLE_SCHEMA
            WHERE t.TABLE_TYPE = 'BASE TABLE'
            ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION;
        """)
        for table_name, col_name, data_type, char_len, num_prec, num_scale, is_nullable in cur.fetchall():
            entry = schema["tables"].setdefault(table_name, {
                "columns": [], "primary_key": [], "unique_columns": [], "foreign_keys": [],
            })
            entry["columns"].append({
                "name": col_name,
                "type": _format_type(data_type, char_len, num_prec, num_scale),
                "nullable": (is_nullable == "YES"),
                "is_pk": False,
                "is_unique": False,
            })

        cur.execute("""
            SELECT tc.TABLE_NAME, ccu.COLUMN_NAME
            FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            JOIN INFORMATION_SCHEMA.CONSTRAINT_COLUMN_USAGE ccu
              ON tc.CONSTRAINT_NAME = ccu.CONSTRAINT_NAME AND tc.TABLE_SCHEMA = ccu.TABLE_SCHEMA
            WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY';
        """)
        for table_name, col_name in cur.fetchall():
            if table_name in schema["tables"]:
                schema["tables"][table_name]["primary_key"].append(col_name)

        cur.execute("""
            SELECT tc.TABLE_NAME, ccu.COLUMN_NAME
            FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            JOIN INFORMATION_SCHEMA.CONSTRAINT_COLUMN_USAGE ccu
              ON tc.CONSTRAINT_NAME = ccu.CONSTRAINT_NAME AND tc.TABLE_SCHEMA = ccu.TABLE_SCHEMA
            WHERE tc.CONSTRAINT_TYPE = 'UNIQUE';
        """)
        for table_name, col_name in cur.fetchall():
            if table_name in schema["tables"]:
                schema["tables"][table_name]["unique_columns"].append(col_name)

        cur.execute("""
            SELECT tp.name AS parent_table, cp.name AS parent_column,
                   tr.name AS ref_table, cr.name AS ref_column
            FROM sys.foreign_keys fk
            JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
            JOIN sys.tables tp ON fkc.parent_object_id = tp.object_id
            JOIN sys.columns cp ON fkc.parent_object_id = cp.object_id AND fkc.parent_column_id = cp.column_id
            JOIN sys.tables tr ON fkc.referenced_object_id = tr.object_id
            JOIN sys.columns cr ON fkc.referenced_object_id = cr.object_id AND fkc.referenced_column_id = cr.column_id
            ORDER BY tp.name;
        """)
        for parent_table, parent_col, ref_table, ref_col in cur.fetchall():
            if parent_table in schema["tables"]:
                schema["tables"][parent_table]["foreign_keys"].append({
                    "column": parent_col, "ref_table": ref_table, "ref_column": ref_col,
                })

        for t in schema["tables"].values():
            t["primary_key"] = sorted(set(t["primary_key"]))
            t["unique_columns"] = sorted(set(t["unique_columns"]))
            for col in t["columns"]:
                if col["name"] in t["primary_key"]:
                    col["is_pk"] = True
                    col["nullable"] = False
                if col["name"] in t["unique_columns"]:
                    col["is_unique"] = True

        schema["_warnings"] = []
        return schema
    finally:
        conn.close()


if __name__ == "__main__":
    import json
    import sys
    import config

    server = sys.argv[1] if len(sys.argv) > 1 else config.SQL_SERVER
    print(f"Databases on {server}:")
    for db in list_databases(server, config.SQL_USER, config.SQL_PASSWORD, config.SQL_DRIVER, config.SQL_TRUSTED_CONNECTION):
        print(" -", db)

    if len(sys.argv) > 2:
        database = sys.argv[2]
        schema = load_schema_from_db(server, database, config.SQL_USER, config.SQL_PASSWORD, config.SQL_DRIVER, config.SQL_TRUSTED_CONNECTION)
        print(json.dumps(schema, indent=2))

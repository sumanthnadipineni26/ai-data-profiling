"""
Produces a deterministic hash for a parsed schema so that:
  - the exact same schema.sql always maps to the exact same hash
  - column/table ORDER in the source file does not matter
  - re-running the tool on an unchanged schema returns cached results
    instantly, guaranteeing question/query consistency.
"""
import hashlib
import json


def canonicalize(schema: dict) -> dict:
    canon = {"tables": {}}
    for table_name in sorted(schema["tables"].keys()):
        t = schema["tables"][table_name]
        cols_sorted = sorted(t["columns"], key=lambda c: c["name"])
        canon["tables"][table_name] = {
            "columns": [
                {
                    "name": c["name"],
                    "type": c["type"],
                    "nullable": c["nullable"],
                    "is_pk": c["is_pk"],
                    "is_unique": c["is_unique"],
                    "description": c.get("description"),
                }
                for c in cols_sorted
            ],
            "primary_key": sorted(t["primary_key"]),
            "unique_columns": sorted(t["unique_columns"]),
            "unique_constraint_groups": sorted(
                [sorted(g) for g in t.get("unique_constraint_groups", [])]
            ),
            "foreign_keys": sorted(
                t["foreign_keys"], key=lambda f: (f["column"], f["ref_table"], f["ref_column"] or "")
            ),
            "check_constraints": sorted(
                c["raw_sql"] for c in t.get("check_constraints", [])
            ),
            "table_description": t.get("description"),
        }
    return canon


def schema_hash(schema: dict) -> str:
    canon = canonicalize(schema)
    blob = json.dumps(canon, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def rule_instance_id(table: str, columns: list, category: str) -> str:
    key = f"{table}|{'|'.join(sorted(columns))}|{category}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

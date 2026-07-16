"""
Parses a .sql file into a normalized schema dict.

Handles two flavors of input:
  1. Clean hand-written DDL (CREATE TABLE with inline CONSTRAINT clauses).
  2. Raw SSMS "Script Table as > CREATE To" exports, including GO batches,
     USE/SET headers, and constraints added later via ALTER TABLE.
"""
import re

import sqlglot
from sqlglot import exp

_GO_SPLIT_RE = re.compile(r"(?im)^\s*GO\s*$")
_USE_RE = re.compile(r"(?im)^\s*USE\s+.*$")
_SET_RE = re.compile(r"(?im)^\s*SET\s+\w+\s+(ON|OFF)\s*;?\s*$")


def _clean_batch(batch: str) -> str:
    batch = _USE_RE.sub("", batch)
    batch = _SET_RE.sub("", batch)
    return batch.strip()


def _split_into_parseable_batches(sql_text: str) -> list:
    raw_batches = _GO_SPLIT_RE.split(sql_text)
    cleaned = [_clean_batch(b) for b in raw_batches]
    return [b for b in cleaned if b]


def _table_key(table_expr: exp.Table) -> str:
    return table_expr.this.name


def _ensure_table(schema: dict, table_name: str) -> dict:
    return schema["tables"].setdefault(table_name, {
        "columns": [], "primary_key": [], "unique_columns": [], "foreign_keys": [],
        "unique_constraint_groups": [], "check_constraints": [],
    })


def _extract_column_ref(node) -> str:
    if isinstance(node, exp.Ordered):
        node = node.this
    if isinstance(node, exp.Column):
        return node.this.name
    return node.name


def _column_list_from_index_node(node) -> list:
    cols = getattr(node, "this", None)
    if isinstance(cols, list):
        return [_extract_column_ref(c) for c in cols]
    if cols is not None:
        return [_extract_column_ref(cols)]
    return []


def _extract_named_constraint(targets: list) -> dict:
    pk_columns, unique_columns, foreign_keys = [], [], []
    pending_pk, pending_unique = False, False
    index_cols = None

    for te in targets:
        if isinstance(te, exp.PrimaryKey):
            pk_columns.extend(_extract_column_ref(c) for c in te.expressions)
        elif isinstance(te, exp.PrimaryKeyColumnConstraint):
            pending_pk = True
        elif isinstance(te, exp.UniqueColumnConstraint):
            inner = te.this
            if inner is not None and isinstance(inner, (exp.ClusteredColumnConstraint, exp.NonClusteredColumnConstraint)):
                unique_columns.extend(_column_list_from_index_node(inner))
            else:
                pending_unique = True
        elif isinstance(te, (exp.ClusteredColumnConstraint, exp.NonClusteredColumnConstraint)):
            index_cols = _column_list_from_index_node(te)
        elif isinstance(te, exp.ForeignKey):
            ref = te.args.get("reference")
            local_cols = [_extract_column_ref(c) for c in te.expressions]
            if ref:
                ref_table = ref.this.this.name
                ref_cols = [_extract_column_ref(c) for c in ref.this.expressions] if ref.this.expressions else []
                for i, lc in enumerate(local_cols):
                    foreign_keys.append({
                        "column": lc,
                        "ref_table": ref_table,
                        "ref_column": ref_cols[i] if i < len(ref_cols) else (ref_cols[0] if ref_cols else None),
                    })

    if pending_pk and index_cols:
        pk_columns.extend(index_cols)
    if pending_unique and index_cols:
        unique_columns.extend(index_cols)

    return {"pk_columns": pk_columns, "unique_columns": unique_columns, "foreign_keys": foreign_keys}


def _parse_create_table(stmt: exp.Create, schema: dict) -> None:
    schema_expr = stmt.this
    table_name = schema_expr.this.this.name
    entry = _ensure_table(schema, table_name)

    for e in schema_expr.expressions:
        if isinstance(e, exp.ColumnDef):
            col_name = e.this.name
            col_type = e.args.get("kind").sql(dialect="tsql") if e.args.get("kind") else "UNKNOWN"
            nullable, is_pk, is_unique = True, False, False

            for c in e.constraints:
                kind = c.kind
                if isinstance(kind, exp.NotNullColumnConstraint):
                    nullable = bool(kind.args.get("allow_null"))
                if isinstance(kind, exp.PrimaryKeyColumnConstraint):
                    is_pk = True
                    nullable = False
                if isinstance(kind, exp.UniqueColumnConstraint):
                    is_unique = True
                if isinstance(kind, exp.Reference):
                    ref = kind.this
                    entry["foreign_keys"].append({
                        "column": col_name,
                        "ref_table": ref.this.name,
                        "ref_column": ref.expressions[0].name if ref.expressions else None,
                    })

            entry["columns"].append({
                "name": col_name, "type": col_type.upper(),
                "nullable": nullable, "is_pk": is_pk, "is_unique": is_unique,
            })
        else:
            targets = list(e.expressions) if isinstance(e, exp.Constraint) else [e]
            parsed = _extract_named_constraint(targets)
            entry["primary_key"].extend(parsed["pk_columns"])
            entry["unique_columns"].extend(parsed["unique_columns"])
            entry["foreign_keys"].extend(parsed["foreign_keys"])

    for col in entry["columns"]:
        if col["name"] in entry["primary_key"]:
            col["is_pk"] = True
            col["nullable"] = False
        if col["name"] in entry["unique_columns"]:
            col["is_unique"] = True


def _parse_alter_table(stmt: exp.Alter, schema: dict) -> None:
    if stmt.args.get("kind") != "TABLE":
        return
    table_name = _table_key(stmt.this)
    entry = _ensure_table(schema, table_name)

    for action in stmt.args.get("actions", []):
        if not isinstance(action, exp.AddConstraint):
            continue
        for constraint in action.expressions:
            targets = list(constraint.expressions) if isinstance(constraint, exp.Constraint) else [constraint]
            parsed = _extract_named_constraint(targets)
            entry["primary_key"].extend(parsed["pk_columns"])
            entry["unique_columns"].extend(parsed["unique_columns"])
            entry["foreign_keys"].extend(parsed["foreign_keys"])
            raw_sql = constraint.sql(dialect="tsql")
            if raw_sql and "CHECK" in raw_sql.upper():
                entry.setdefault("check_constraints", []).append({"raw_sql": raw_sql})

    for col in entry["columns"]:
        if col["name"] in entry["primary_key"]:
            col["is_pk"] = True
            col["nullable"] = False
        if col["name"] in entry["unique_columns"]:
            col["is_unique"] = True


def parse_schema_text(sql_text: str) -> dict:
    schema = {"tables": {}}
    batches = _split_into_parseable_batches(sql_text)
    warnings = []

    for batch in batches:
        try:
            statements = sqlglot.parse(batch, read="tsql")
        except Exception as e:
            warnings.append(f"Skipped an unparseable batch ({e})")
            continue

        for stmt in statements:
            if stmt is None:
                continue
            if isinstance(stmt, exp.Create) and stmt.args.get("kind") == "TABLE":
                try:
                    _parse_create_table(stmt, schema)
                except Exception as e:
                    warnings.append(f"Skipped a CREATE TABLE statement due to parse issue: {e}")
            elif isinstance(stmt, exp.Alter):
                try:
                    _parse_alter_table(stmt, schema)
                except Exception as e:
                    warnings.append(f"Skipped an ALTER TABLE statement due to parse issue: {e}")

    for table in schema["tables"].values():
        table["primary_key"] = list(dict.fromkeys(table["primary_key"]))
        table["unique_columns"] = list(dict.fromkeys(table["unique_columns"]))
        for col in table["columns"]:
            if col["name"] in table["primary_key"]:
                col["is_pk"] = True
                col["nullable"] = False
            if col["name"] in table["unique_columns"]:
                col["is_unique"] = True

    schema["_warnings"] = warnings
    return schema


def parse_schema_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        return parse_schema_text(f.read())

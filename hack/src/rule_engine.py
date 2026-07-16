"""
Deterministic rule catalog. This is the source of consistency: given the
same schema, this function ALWAYS returns the same list of check specs, in
the same order, with the same IDs — no LLM involved yet.
"""
from src.schema_hash import rule_instance_id
import config

CATEGORY_PRIORITY = {
    "Referential Integrity": 0,
    "Uniqueness": 1,
    "Completeness": 2,
    "Consistency": 3,
    "Validity": 4,
    "Format": 5,
    "Freshness": 6,
    "Cardinality": 7,
}

NUMERIC_TYPES = ("INT", "DECIMAL", "NUMERIC", "FLOAT", "REAL", "MONEY", "BIGINT", "SMALLINT", "TINYINT")
DATE_TYPES = ("DATE", "DATETIME", "DATETIME2", "SMALLDATETIME", "TIME")
TEXT_TYPES = ("VARCHAR", "NVARCHAR", "CHAR", "NCHAR", "TEXT")

EMAIL_HINTS = ("email", "e_mail", "mail")
PHONE_HINTS = ("phone", "mobile", "contact_no", "telephone")
DATE_PAIR_HINTS = [
    ("start", "end"), ("order", "ship"), ("created", "updated"),
    ("begin", "end"), ("check_in", "check_out"), ("signup", "cancel"),
]


def _col_type_base(col_type: str) -> str:
    return col_type.split("(")[0].strip().upper()


def generate_check_specs(schema: dict, max_checks: int = None) -> list:
    specs = []

    for table_name in sorted(schema["tables"].keys()):
        table = schema["tables"][table_name]
        columns = table["columns"]
        pk_cols = table["primary_key"]
        unique_cols = set(table["unique_columns"])
        fks = table["foreign_keys"]

        for col in columns:
            if col["nullable"]:
                specs.append({
                    "id": rule_instance_id(table_name, [col["name"]], "completeness_null"),
                    "category": "Completeness",
                    "table": table_name,
                    "columns": [col["name"]],
                    "reason": f"Column '{col['name']}' is nullable; check for excessive missing data.",
                })

        if pk_cols:
            specs.append({
                "id": rule_instance_id(table_name, pk_cols, "uniqueness_pk"),
                "category": "Uniqueness",
                "table": table_name,
                "columns": pk_cols,
                "reason": f"Primary key {pk_cols} must contain no duplicate values.",
            })
        for uc in sorted(unique_cols):
            specs.append({
                "id": rule_instance_id(table_name, [uc], "uniqueness_unique_constraint"),
                "category": "Uniqueness",
                "table": table_name,
                "columns": [uc],
                "reason": f"Column '{uc}' has a UNIQUE constraint; verify no duplicates exist in actual data.",
            })

        for fk in fks:
            specs.append({
                "id": rule_instance_id(table_name, [fk["column"]], "referential_integrity"),
                "category": "Referential Integrity",
                "table": table_name,
                "columns": [fk["column"]],
                "reason": (
                    f"'{table_name}.{fk['column']}' references "
                    f"'{fk['ref_table']}.{fk['ref_column']}'; check for orphan rows "
                    f"with no matching parent."
                ),
                "ref_table": fk["ref_table"],
                "ref_column": fk["ref_column"],
            })

        for col in columns:
            base_type = _col_type_base(col["type"])
            name_lower = col["name"].lower()
            if base_type in NUMERIC_TYPES and any(
                hint in name_lower for hint in ("price", "amount", "quantity", "qty", "stock", "cost", "total", "balance")
            ):
                specs.append({
                    "id": rule_instance_id(table_name, [col["name"]], "validity_negative"),
                    "category": "Validity",
                    "table": table_name,
                    "columns": [col["name"]],
                    "reason": f"'{col['name']}' represents a quantity/amount; negative values are likely invalid.",
                })

        for col in columns:
            name_lower = col["name"].lower()
            base_type = _col_type_base(col["type"])
            if base_type in TEXT_TYPES and any(h in name_lower for h in EMAIL_HINTS):
                specs.append({
                    "id": rule_instance_id(table_name, [col["name"]], "format_email"),
                    "category": "Format",
                    "table": table_name,
                    "columns": [col["name"]],
                    "reason": f"'{col['name']}' looks like an email column; check for malformed values.",
                })
            if base_type in TEXT_TYPES and any(h in name_lower for h in PHONE_HINTS):
                specs.append({
                    "id": rule_instance_id(table_name, [col["name"]], "format_phone"),
                    "category": "Format",
                    "table": table_name,
                    "columns": [col["name"]],
                    "reason": f"'{col['name']}' looks like a phone column; check for malformed values.",
                })

        col_names_lower = {c["name"].lower(): c["name"] for c in columns}
        for a_hint, b_hint in DATE_PAIR_HINTS:
            a_match = next((orig for low, orig in col_names_lower.items() if a_hint in low), None)
            b_match = next((orig for low, orig in col_names_lower.items() if b_hint in low), None)
            if a_match and b_match and a_match != b_match:
                a_col = next(c for c in columns if c["name"] == a_match)
                b_col = next(c for c in columns if c["name"] == b_match)
                if _col_type_base(a_col["type"]) in DATE_TYPES and _col_type_base(b_col["type"]) in DATE_TYPES:
                    specs.append({
                        "id": rule_instance_id(table_name, [a_match, b_match], "consistency_date_order"),
                        "category": "Consistency",
                        "table": table_name,
                        "columns": [a_match, b_match],
                        "reason": f"'{a_match}' is expected to occur before '{b_match}'; check for violations.",
                    })

        for col in columns:
            base_type = _col_type_base(col["type"])
            name_lower = col["name"].lower()
            if base_type in DATE_TYPES and not any(h in name_lower for h in ("due", "expected", "expiry", "expir", "target", "deadline")):
                specs.append({
                    "id": rule_instance_id(table_name, [col["name"]], "freshness_future_date"),
                    "category": "Freshness",
                    "table": table_name,
                    "columns": [col["name"]],
                    "reason": f"'{col['name']}' records a past/current event; future-dated values may indicate bad data.",
                })

        for col in columns:
            name_lower = col["name"].lower()
            base_type = _col_type_base(col["type"])
            if base_type in TEXT_TYPES and any(h in name_lower for h in ("status", "type", "category", "flag", "state")):
                specs.append({
                    "id": rule_instance_id(table_name, [col["name"]], "cardinality_distinct_values"),
                    "category": "Cardinality",
                    "table": table_name,
                    "columns": [col["name"]],
                    "reason": f"'{col['name']}' looks like a categorical column; check the distinct values found are within an expected known set.",
                })

    if max_checks is not None and len(specs) > max_checks:
        specs = sorted(specs, key=lambda s: CATEGORY_PRIORITY.get(s["category"], 99))
        specs = specs[:max_checks]
        specs = sorted(specs, key=lambda s: (s["table"], CATEGORY_PRIORITY.get(s["category"], 99)))

    return specs

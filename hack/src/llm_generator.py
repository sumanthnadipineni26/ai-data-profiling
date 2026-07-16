"""
Turns deterministic rule-catalog specs (from rule_engine.py) into phrased
questions + T-SQL, using Gemini when available and deterministic offline
fallbacks otherwise.
"""
import json
import os
import re
import time
from datetime import date

from google import genai
from google.genai import types

try:
    from google.genai import errors as genai_errors
except ImportError:  # pragma: no cover - older/newer SDK layouts
    genai_errors = None

import config
from src.cache_store import CacheStore
from src.description_parser import get_context_for_table

SYSTEM_PROMPT = """You are a senior data quality engineer writing data profiling checks \
for a SQL Server (T-SQL) database. You will be given schema + a list of checks (grouped by \
table) that have already been decided (category, columns, reason). For EACH check in the \
list, produce:

1. \"question\": a clear, specific, professional data-profiling question a data analyst would ask.
2. \"sql_query\": the exact T-SQL query (SQL Server syntax) answering it.
3. \"finding_explanation\": one sentence on what a non-empty/non-zero result would mean.
4. \"severity\": \"critical\", \"warning\", or \"info\".

Respond with ONLY valid JSON in this exact shape:
{
  \"results\": [
    {\"id\": \"...\", \"question\": \"...\", \"sql_query\": \"...\", \"finding_explanation\": \"...\", \"severity\": \"critical|warning|info\"},
    ...
  ]
}
"""


class QuotaExhaustedError(Exception):
    pass


class QuotaTracker:
    def __init__(self, usage_path: str, rpd_limit: int, rpm_limit: int):
        self.usage_path = usage_path
        self.rpd_limit = rpd_limit
        self.min_interval = 60.0 / max(rpm_limit, 1)
        self._last_call_ts = 0.0
        os.makedirs(os.path.dirname(usage_path) or ".", exist_ok=True)
        self._state = self._load()

    def _load(self) -> dict:
        today = str(date.today())
        if os.path.exists(self.usage_path):
            try:
                with open(self.usage_path, "r") as f:
                    state = json.load(f)
                if state.get("date") == today:
                    return state
            except (json.JSONDecodeError, OSError):
                pass
        return {"date": today, "count": 0}

    def _save(self):
        try:
            with open(self.usage_path, "w") as f:
                json.dump(self._state, f)
        except OSError:
            pass

    def calls_remaining_today(self) -> int:
        self._state = self._load()
        return max(self.rpd_limit - self._state["count"], 0)

    def record_call(self):
        self._state["count"] += 1
        self._save()

    def wait_for_rate_limit(self):
        elapsed = time.monotonic() - self._last_call_ts
        remaining = self.min_interval - elapsed
        if remaining > 0:
            time.sleep(remaining)
        self._last_call_ts = time.monotonic()


def _strip_json_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    return text


def _parse_retry_delay_seconds(err: Exception) -> float:
    text = str(err)
    m = re.search(r"retry in ([\d.]+)\s*s", text, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1)) + 1.0
        except ValueError:
            pass
    m = re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+)", text)
    if m:
        try:
            return float(m.group(1)) + 1.0
        except ValueError:
            pass
    return 20.0


def _is_quota_error(err: Exception) -> bool:
    text = str(err)
    status = getattr(err, "status_code", None) or getattr(err, "code", None)
    if status == 429:
        return True
    return "429" in text or "RESOURCE_EXHAUSTED" in text or "quota" in text.lower()


def _chunk(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _build_batch_prompt(specs: list, schema: dict, description: dict) -> str:
    specs_by_table = {}
    for spec in specs:
        specs_by_table.setdefault(spec["table"], []).append(spec)

    tables_payload = []
    ref_tables_needed = {}

    for table_name, table_specs in specs_by_table.items():
        table = schema["tables"][table_name]
        table_ctx = {
            "table": table_name,
            "table_columns": [
                {"name": c["name"], "type": c["type"], "nullable": c["nullable"]}
                for c in table["columns"]
            ],
            "primary_key": table["primary_key"],
            "checks_to_generate": [],
        }

        business_context = get_context_for_table(description, table_name) if description else ""
        if business_context:
            table_ctx["business_context"] = business_context

        for spec in table_specs:
            check = {
                "id": spec["id"],
                "category": spec["category"],
                "columns_involved": spec["columns"],
                "reason": spec["reason"],
            }
            if spec["category"] == "Referential Integrity":
                check["ref_table"] = spec.get("ref_table")
                check["ref_column"] = spec.get("ref_column")
                ref_table_name = spec.get("ref_table")
                if ref_table_name and ref_table_name in schema["tables"] and ref_table_name not in ref_tables_needed:
                    ref_tables_needed[ref_table_name] = [c["name"] for c in schema["tables"][ref_table_name]["columns"]]
            table_ctx["checks_to_generate"].append(check)

        tables_payload.append(table_ctx)

    payload = {"tables": tables_payload}
    if ref_tables_needed:
        payload["referenced_table_columns"] = ref_tables_needed

    return "Schema + checks, grouped by table:\n" + json.dumps(payload, indent=2, separators=(",", ":"))


def _call_gemini(client: "genai.Client", system_prompt: str, user_prompt: str, max_output_tokens: int) -> str:
    base_kwargs = dict(
        system_instruction=system_prompt,
        temperature=config.LLM_TEMPERATURE,
        max_output_tokens=max_output_tokens,
        response_mime_type="application/json",
    )
    try:
        gen_config = types.GenerateContentConfig(
            **base_kwargs, thinking_config=types.ThinkingConfig(thinking_budget=0)
        )
        response = client.models.generate_content(
            model=config.GEMINI_MODEL, contents=user_prompt, config=gen_config
        )
    except Exception as e:
        if _is_quota_error(e):
            raise
        gen_config = types.GenerateContentConfig(
            **{**base_kwargs, "max_output_tokens": max(max_output_tokens, 4000)}
        )
        response = client.models.generate_content(
            model=config.GEMINI_MODEL, contents=user_prompt, config=gen_config
        )

    text = response.text
    if not text:
        finish_reason = None
        try:
            finish_reason = response.candidates[0].finish_reason
        except Exception:
            pass
        raise RuntimeError(f"Empty/truncated Gemini response (finish_reason={finish_reason})")
    return text


def _call_gemini_with_retry(client, system_prompt, user_prompt, max_output_tokens, tracker: QuotaTracker) -> str:
    if tracker.calls_remaining_today() <= 0:
        raise QuotaExhaustedError("Daily Gemini call budget already spent (tracked locally).")

    last_err = None
    for attempt in range(config.GEMINI_MAX_RETRIES + 1):
        tracker.wait_for_rate_limit()
        try:
            text = _call_gemini(client, system_prompt, user_prompt, max_output_tokens)
            tracker.record_call()
            return text
        except Exception as e:
            last_err = e
            if not _is_quota_error(e):
                raise
            tracker.record_call()
            if attempt >= config.GEMINI_MAX_RETRIES or tracker.calls_remaining_today() <= 0:
                break
            delay = _parse_retry_delay_seconds(e)
            time.sleep(delay)

    raise QuotaExhaustedError(f"Gemini quota exhausted after retries: {last_err}")


def _offline_item(spec: dict, schema: dict) -> dict:
    table = spec["table"]
    cols = spec["columns"]
    category = spec["category"]

    def q(name):
        return f"[{name}]"

    if category == "Completeness":
        col = cols[0]
        sql = (
            f"SELECT COUNT(*) AS total_rows,\n"
            f"       SUM(CASE WHEN t.{q(col)} IS NULL THEN 1 ELSE 0 END) AS null_count,\n"
            f"       CAST(100.0 * SUM(CASE WHEN t.{q(col)} IS NULL THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS DECIMAL(5,2)) AS null_pct\n"
            f"FROM {q(table)} AS t;"
        )
        question = f"What percentage of rows in {table} have a NULL {col}?"
        explanation = f"A high null_pct means {col} is frequently missing, which may indicate incomplete data capture."
        severity = "warning"

    elif category == "Uniqueness":
        col_list = ", ".join(q(c) for c in cols)
        sql = (
            f"SELECT {col_list}, COUNT(*) AS duplicate_count\n"
            f"FROM {q(table)}\n"
            f"GROUP BY {col_list}\n"
            f"HAVING COUNT(*) > 1;"
        )
        question = f"Are there duplicate values in {', '.join(cols)} on {table}?"
        explanation = "Any returned rows indicate a uniqueness constraint is being violated by the actual data."
        severity = "critical"

    elif category == "Referential Integrity":
        col = cols[0]
        ref_table = spec.get("ref_table")
        ref_column = spec.get("ref_column")
        sql = (
            f"SELECT TOP 1000 c.{q(col)}\n"
            f"FROM {q(table)} AS c\n"
            f"LEFT JOIN {q(ref_table)} AS p ON c.{q(col)} = p.{q(ref_column)}\n"
            f"WHERE c.{q(col)} IS NOT NULL AND p.{q(ref_column)} IS NULL;"
        )
        question = f"Are there orphan rows in {table} where {col} has no matching {ref_table}.{ref_column}?"
        explanation = "Any returned rows are orphans referencing a parent row that no longer exists."
        severity = "critical"

    elif category == "Validity":
        col = cols[0]
        sql = (
            f"SELECT TOP 1000 t.*\n"
            f"FROM {q(table)} AS t\n"
            f"WHERE t.{q(col)} < 0;"
        )
        question = f"Does {table}.{col} contain negative values that shouldn't occur?"
        explanation = "Any returned rows have a negative value in a column that should logically be non-negative."
        severity = "warning"

    elif category == "Format":
        col = cols[0]
        is_email = "email" in col.lower() or "mail" in col.lower()
        if is_email:
            pattern = f"t.{q(col)} NOT LIKE '%_@_%._%'"
        else:
            pattern = f"t.{q(col)} LIKE '%[^0-9()+ -]%'"
        sql = (
            f"SELECT TOP 1000 t.{q(col)}\n"
            f"FROM {q(table)} AS t\n"
            f"WHERE t.{q(col)} IS NOT NULL AND {pattern};"
        )
        question = f"Does {table}.{col} contain malformed {'email' if is_email else 'phone'} values?"
        explanation = f"Any returned rows have a {col} value that doesn't match the expected {'email' if is_email else 'phone'} format."
        severity = "warning"

    elif category == "Consistency":
        a, b = cols[0], cols[1]
        sql = (
            f"SELECT TOP 1000 t.*\n"
            f"FROM {q(table)} AS t\n"
            f"WHERE t.{q(a)} IS NOT NULL AND t.{q(b)} IS NOT NULL AND t.{q(a)} > t.{q(b)};"
        )
        question = f"Are there rows in {table} where {a} is after {b}, which shouldn't happen?"
        explanation = f"Any returned rows have {a} occurring after {b}, violating the expected chronological order."
        severity = "warning"

    elif category == "Freshness":
        col = cols[0]
        sql = (
            f"SELECT TOP 1000 t.{q(col)}\n"
            f"FROM {q(table)} AS t\n"
            f"WHERE t.{q(col)} > CAST(GETDATE() AS DATE);"
        )
        question = f"Does {table}.{col} contain future dates?"
        explanation = "Any returned rows have a date in the future when the field is expected to represent a past or current event."
        severity = "warning"

    elif category == "Cardinality":
        col = cols[0]
        sql = (
            f"SELECT DISTINCT TOP 1000 t.{q(col)}\n"
            f"FROM {q(table)} AS t;"
        )
        question = f"What distinct values appear in {table}.{col}?"
        explanation = "Unexpected categories may indicate data quality or classification issues."
        severity = "info"

    else:
        col = cols[0]
        sql = (
            f"SELECT TOP 1000 t.{q(col)}\n"
            f"FROM {q(table)} AS t;"
        )
        question = f"Inspect {table}.{col}"
        explanation = "Returned rows should be reviewed manually."
        severity = "info"

    return {
        "id": spec["id"],
        "table": table,
        "category": category,
        "columns": cols,
        "question": question,
        "sql_query": sql,
        "finding_explanation": explanation,
        "severity": severity,
    }


def _generate_batch(batch_specs: list, schema: dict, description: dict) -> list:
    if not config.GEMINI_API_KEY:
        return [_offline_item(spec, schema) for spec in batch_specs]

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    usage_path = os.path.join(os.path.dirname(config.CACHE_DB_PATH) or ".", "gemini_usage.json")
    tracker = QuotaTracker(usage_path, config.GEMINI_RPD_LIMIT, config.GEMINI_RPM_LIMIT)
    prompt = _build_batch_prompt(batch_specs, schema, description)
    system_prompt = SYSTEM_PROMPT
    max_tokens = min(8192, 350 * len(batch_specs) + 1000)

    try:
        text = _call_gemini_with_retry(client, system_prompt, prompt, max_tokens, tracker)
        cleaned = _strip_json_fences(text)
        parsed = json.loads(cleaned)
        raw_items = parsed.get("results", []) if isinstance(parsed, dict) else parsed
    except Exception:
        return [_offline_item(spec, schema) for spec in batch_specs]

    by_id = {item.get("id"): item for item in raw_items if isinstance(item, dict)}
    output = []
    for spec in batch_specs:
        item = by_id.get(spec["id"])
        if not item:
            item = _offline_item(spec, schema)
        item.setdefault("id", spec["id"])
        item.setdefault("table", spec["table"])
        item.setdefault("category", spec["category"])
        item.setdefault("columns", spec["columns"])
        output.append(item)
    return output


def generate_all(schema: dict, schema_hash: str, specs: list, cache: CacheStore,
                  description: dict = None, force_refresh: bool = False) -> list:
    description = description or {}

    resolved = {}
    missing = []
    for spec in specs:
        cached = None if force_refresh else cache.get(schema_hash, spec["id"])
        if cached:
            resolved[spec["id"]] = cached
        else:
            missing.append(spec)

    if not missing:
        return [resolved[spec["id"]] for spec in specs]

    missing_sorted = sorted(missing, key=lambda s: s["table"])
    batches = list(_chunk(missing_sorted, config.GEMINI_CHECKS_PER_CALL))

    for batch_specs in batches:
        batch_out = _generate_batch(batch_specs, schema, description)
        for spec, item in zip(batch_specs, batch_out):
            cache.set(schema_hash, spec["id"], item)
            resolved[spec["id"]] = item

    return [resolved[spec["id"]] for spec in specs]

"""
Generates intermediate-to-complex, CROSS-TABLE data profiling checks that
the deterministic rule engine can't produce, because they require actual
reasoning about business logic spanning multiple tables.
"""
import json
import os

from google import genai

import config
from src.cache_store import CacheStore
from src.llm_generator import (
    QuotaTracker,
    QuotaExhaustedError,
    _call_gemini_with_retry,
    _strip_json_fences,
)

COMPLEX_CACHE_KEY = "__complex_checks__"

SYSTEM_PROMPT = """You are a senior data analyst auditing a SQL Server (T-SQL) database for \
deep, business-logic data quality issues. You will be given the FULL schema (every table, \
column, primary key, and foreign key) plus any business context/agent rules provided by the \
database owner.

Your job: think across tables and, where relevant, across rows within a table (sequence/order,
not just single values) to find up to {max_checks} intermediate-to-complex profiling checks.
Respond with ONLY valid JSON in this exact shape:
{
  "results": [
    {"topic": "...", "question": "...", "sql_query": "...", "finding_explanation": "...",
      "severity": "critical|warning|info", "primary_table": "...", "related_tables": ["..."]},
    ...
  ]
}
"""


def _build_full_schema_prompt(schema: dict, description: dict) -> str:
    tables_payload = {}
    for table_name, table in schema["tables"].items():
        tables_payload[table_name] = {
            "columns": [
                {"name": c["name"], "type": c["type"], "nullable": c["nullable"]}
                for c in table["columns"]
            ],
            "primary_key": table["primary_key"],
            "foreign_keys": table["foreign_keys"],
        }

    payload = {"tables": tables_payload}

    context_parts = []
    if description:
        if description.get("agent_rules"):
            context_parts.append("Agent rules (hard instructions, apply everywhere relevant):\n" + description["agent_rules"])
        if description.get("global_context"):
            context_parts.append("General business context:\n" + description["global_context"])
        for table_name, desc in description.get("table_descriptions", {}).items():
            context_parts.append(f"Business context for table '{table_name}':\n{desc}")

    prompt = "Full database schema:\n" + json.dumps(payload, indent=2, separators=(",", ":"))
    if context_parts:
        prompt += "\n\nBusiness context:\n" + "\n\n".join(context_parts)
    return prompt


def generate_complex_checks(schema: dict, schema_hash: str, cache: CacheStore,
                             description: dict = None, force_refresh: bool = False,
                             max_checks: int = None) -> list:
    description = description or {}
    max_checks = max_checks or config.MAX_COMPLEX_CHECKS

    if not force_refresh:
        cached = cache.get(schema_hash, COMPLEX_CACHE_KEY)
        if cached:
            return cached[:max_checks]

    if not config.GEMINI_API_KEY:
        return []

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    usage_path = os.path.join(os.path.dirname(config.CACHE_DB_PATH) or ".", "gemini_usage.json")
    tracker = QuotaTracker(usage_path, config.GEMINI_RPD_LIMIT, config.GEMINI_RPM_LIMIT)

    user_prompt = _build_full_schema_prompt(schema, description)
    system_prompt = SYSTEM_PROMPT.format(max_checks=max_checks)
    max_tokens = min(16384, 550 * max_checks + 800)

    try:
        text = _call_gemini_with_retry(client, system_prompt, user_prompt, max_tokens, tracker)
    except QuotaExhaustedError:
        return []
    except Exception:
        return []

    try:
        cleaned = _strip_json_fences(text)
        parsed = json.loads(cleaned)
        raw_items = parsed.get("results", []) if isinstance(parsed, dict) else parsed
    except json.JSONDecodeError:
        return []

    items = []
    for i, raw in enumerate(raw_items[:max_checks]):
        primary_table = raw.get("primary_table") or (raw.get("related_tables") or ["Multiple"])[0]
        items.append({
            "id": f"complex_{i}",
            "question": raw.get("question", ""),
            "sql_query": raw.get("sql_query", ""),
            "finding_explanation": raw.get("finding_explanation", ""),
            "severity": raw.get("severity", "info"),
            "category": "Business Rule",
            "topic": raw.get("topic", ""),
            "table": primary_table,
            "related_tables": raw.get("related_tables", []),
            "columns": [],
            "generated_by": "complex_reasoning",
        })

    cache.set(schema_hash, COMPLEX_CACHE_KEY, items)
    return items

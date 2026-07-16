"""Reusable profiling workflow built on the existing AI modules."""
from __future__ import annotations

import json
from typing import Any

import config as legacy_config

from backend.core.settings import ensure_runtime_directories
from backend.services.storage import database_path, make_run_slug, reports_path, save_text, uploads_path
from src import db_executor
from src.advanced_query_generator import generate_complex_checks
from src.cache_store import CacheStore
from src.description_parser import parse_description_text
from src.llm_generator import generate_all
from src.report_generator import save_queries_sql, save_report
from src.results_store import ResultsStore
from src.rule_engine import generate_check_specs
from src.schema_hash import schema_hash as compute_hash
from src.schema_parser import parse_schema_text
from src.verifier import summarize, verify_all


def _resolve_connection(connection: dict[str, Any] | None) -> dict[str, Any]:
    connection = connection or {}
    return {
        "server": connection.get("server") or legacy_config.SQL_SERVER,
        "database": connection.get("database") or legacy_config.SQL_DATABASE,
        "user": connection.get("user") or legacy_config.SQL_USER or None,
        "password": connection.get("password") or legacy_config.SQL_PASSWORD or None,
        "driver": connection.get("driver") or legacy_config.SQL_DRIVER,
        "trusted_connection": connection.get("trusted_connection") or legacy_config.SQL_TRUSTED_CONNECTION,
    }


def _save_input_artifacts(run_slug: str, schema_text: str, description_text: str | None) -> dict[str, str | None]:
    schema_file = save_text(uploads_path(f"{run_slug}.schema.sql"), schema_text)
    description_file = None
    if description_text:
        description_file = save_text(uploads_path(f"{run_slug}.description.md"), description_text)
    return {"schema_file": str(schema_file), "description_file": str(description_file) if description_file else None}


def run_profile_analysis(
    schema_text: str,
    description_text: str | None = None,
    execute: bool = False,
    force_refresh: bool = False,
    connection: dict[str, Any] | None = None,
    source_prefix: str = "profile",
) -> dict[str, Any]:
    ensure_runtime_directories()

    schema = parse_schema_text(schema_text)
    warnings = schema.pop("_warnings", [])
    description = parse_description_text(description_text) if description_text else {}
    schema_hash = compute_hash(schema)
    run_slug = make_run_slug(source_prefix, schema_hash)

    input_artifacts = _save_input_artifacts(run_slug, schema_text, description_text)

    specs = generate_check_specs(schema, max_checks=legacy_config.MAX_STRUCTURED_CHECKS)
    cache = CacheStore(legacy_config.CACHE_DB_PATH)
    complex_items: list[dict[str, Any]] = []
    try:
        items = generate_all(schema, schema_hash, specs, cache, description=description, force_refresh=force_refresh)
        complex_items = generate_complex_checks(
            schema,
            schema_hash,
            cache,
            description=description,
            force_refresh=force_refresh,
            max_checks=legacy_config.MAX_COMPLEX_CHECKS,
        )
    finally:
        cache.close()

    items = items + complex_items
    summary = None
    run_id = None

    questions_path = reports_path(f"{run_slug}.profiling_questions.json")
    queries_path = reports_path(f"{run_slug}.queries.sql")
    report_path = reports_path(f"{run_slug}.profiling_report.md")
    results_db_path = database_path("profiling_results.sqlite")

    save_text(questions_path, json.dumps({"schema_hash": schema_hash, "items": items}, indent=2, default=str))
    save_queries_sql(items, str(queries_path))

    if execute:
        conn_info = _resolve_connection(connection)
        conn = db_executor.get_connection_to(
            conn_info["server"],
            conn_info["database"],
            conn_info["user"],
            conn_info["password"],
            conn_info["driver"],
            conn_info["trusted_connection"],
        )
        try:
            items = db_executor.run_all(items, conn=conn)
        finally:
            conn.close()

        items = verify_all(items)
        summary = summarize(items)
        save_text(questions_path, json.dumps({"schema_hash": schema_hash, "items": items}, indent=2, default=str))
        save_report(items, schema_hash, summary, str(report_path))

        store = ResultsStore(str(results_db_path))
        try:
            run_id = store.save_run(schema_hash, conn_info["database"], items)
        finally:
            store.close()

    return {
        "schema_hash": schema_hash,
        "table_count": len(schema["tables"]),
        "structured_check_count": len(specs),
        "complex_check_count": len(complex_items),
        "warnings": warnings,
        "summary": summary,
        "run_id": run_id,
        "artifacts": {
            "schema_file": input_artifacts["schema_file"],
            "description_file": input_artifacts["description_file"],
            "questions_json": str(questions_path),
            "queries_sql": str(queries_path),
            "report_md": str(report_path) if execute else None,
            "results_db": str(results_db_path) if execute else None,
        },
        "items": items,
    }

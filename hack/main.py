"""
End-to-end CLI pipeline.

Usage:
    python main.py --schema sample_data/schema.sql
    python main.py --schema sample_data/schema.sql --description sample_data/description.md
    python main.py --schema sample_data/schema.sql --execute        # also run queries against SQL Server
    python main.py --schema sample_data/schema.sql --force-refresh  # bypass cache, regenerate via LLM

Output (all in --output-dir, default "output/"):
    profiling_questions.json  -> every question + query + (if --execute) result & finding
    queries.sql               -> every generated query as a standalone .sql file for SSMS
    profiling_report.md       -> readable report (only if --execute)
    profiling_results.sqlite  -> persisted results table (only if --execute), also read by app.py
"""
import argparse
import json
import os

import config
from src.schema_parser import parse_schema_file
from src.schema_hash import schema_hash as compute_hash
from src.rule_engine import generate_check_specs
from src.cache_store import CacheStore
from src.llm_generator import generate_all
from src.advanced_query_generator import generate_complex_checks
from src.description_parser import parse_description_file
from src import db_executor
from src.verifier import verify_all, summarize
from src.report_generator import save_report, save_queries_sql
from src.results_store import ResultsStore


def run_pipeline(schema_path: str, description_path: str, execute: bool,
                  force_refresh: bool, output_dir: str = "output"):
    os.makedirs(output_dir, exist_ok=True)

    print(f"[1/6] Parsing schema: {schema_path}")
    schema = parse_schema_file(schema_path)
    warnings = schema.pop("_warnings", [])
    n_tables = len(schema["tables"])
    print(f"      -> {n_tables} table(s) parsed")
    for w in warnings:
        print(f"      ! warning: {w}")

    description = {}
    if description_path:
        print(f"[2/6] Parsing description: {description_path}")
        description = parse_description_file(description_path)
        n_desc = len(description.get("table_descriptions", {}))
        has_rules = bool(description.get("agent_rules"))
        print(f"      -> {n_desc} table description(s), agent rules: {'yes' if has_rules else 'no'}")
    else:
        print("[2/6] No --description provided, using schema-only context")

    h = compute_hash(schema)
    print(f"[3/6] Schema hash: {h}")

    print("[4/6] Running deterministic rule engine...")
    specs = generate_check_specs(schema, max_checks=config.MAX_STRUCTURED_CHECKS)
    n_tables_with_checks = len(set(s["table"] for s in specs))
    print(f"      -> {len(specs)} check(s) identified across {n_tables_with_checks} table(s) "
          f"(capped at {config.MAX_STRUCTURED_CHECKS})")

    print("[5/6] Generating questions + SQL (batched per table, cache-first, temperature=0)...")
    if not config.GEMINI_API_KEY:
        print("      ! GEMINI_API_KEY not set — all checks will use offline SQL templates "
              "(still fully functional, just without LLM-phrased questions).")
    cache = CacheStore(config.CACHE_DB_PATH)
    items = generate_all(schema, h, specs, cache, description=description, force_refresh=force_refresh)

    print(f"[5b/6] Generating up to {config.MAX_COMPLEX_CHECKS} complex/cross-table check(s) "
          f"(LLM reasoning over the full schema — not required to be identical run-to-run)...")
    complex_items = generate_complex_checks(
        schema, h, cache, description=description, force_refresh=force_refresh,
        max_checks=config.MAX_COMPLEX_CHECKS,
    )
    print(f"      -> {len(complex_items)} complex check(s) generated")
    items = items + complex_items
    cache.close()

    questions_path = os.path.join(output_dir, "profiling_questions.json")
    with open(questions_path, "w", encoding="utf-8") as f:
        json.dump({"schema_hash": h, "items": items}, f, indent=2)
    print(f"      -> saved {questions_path}")

    queries_path = os.path.join(output_dir, "queries.sql")
    save_queries_sql(items, queries_path)
    print(f"      -> saved {queries_path}")

    if not execute:
        print("\nDone. Pass --execute to also run these queries against your SQL Server DB.")
        return

    print("[6/6] Executing queries against SQL Server + verifying findings...")
    conn = db_executor.get_connection()
    items = db_executor.run_all(items, conn=conn)
    conn.close()
    items = verify_all(items)
    summary = summarize(items)

    with open(questions_path, "w", encoding="utf-8") as f:
        json.dump({"schema_hash": h, "items": items}, f, indent=2, default=str)

    report_path = os.path.join(output_dir, "profiling_report.md")
    save_report(items, h, summary, report_path)
    print(f"      -> saved {report_path}")

    results_db_path = os.path.join(output_dir, "profiling_results.sqlite")
    store = ResultsStore(results_db_path)
    run_id = store.save_run(h, config.SQL_DATABASE, items)
    store.close()
    print(f"      -> saved results to {results_db_path} (run_id={run_id})")
    print(f"         view with: streamlit run app.py  ->  'Load past run'")

    print(f"\nSummary: {summary}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AI Data Profiling Agent")
    parser.add_argument("--schema", required=True, help="Path to schema.sql")
    parser.add_argument("--description", help="Path to description.md (agent rules + table descriptions)")
    parser.add_argument("--execute", action="store_true", help="Also execute queries against SQL Server")
    parser.add_argument("--force-refresh", action="store_true", help="Bypass cache and regenerate via LLM")
    parser.add_argument("--output-dir", default="output")
    args = parser.parse_args()

    run_pipeline(args.schema, args.description, args.execute, args.force_refresh, args.output_dir)

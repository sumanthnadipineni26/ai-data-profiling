"""
Streamlit UI for the AI Data Profiling Agent.

Run with: streamlit run app.py
"""
import json
import os

import pandas as pd
import streamlit as st

import config
from src.schema_parser import parse_schema_text
from src.schema_hash import schema_hash as compute_hash
from src.rule_engine import generate_check_specs
from src.cache_store import CacheStore
from src.llm_generator import generate_all
from src.advanced_query_generator import generate_complex_checks
from src.description_parser import parse_description_text
from src import db_executor
from src import db_schema_loader
from src.verifier import verify_all, summarize
from src.report_generator import save_queries_sql
from src.results_store import ResultsStore

st.set_page_config(page_title="AI Data Profiling Agent", layout="wide")
st.title("🔍 AI Data Profiling Agent")
st.caption("Upload schema.sql (+ optional description.md) → get consistent, high-quality data profiling questions + SQL, optionally run them live against SQL Server.")

RESULTS_DB_PATH = os.path.join("output", "profiling_results.sqlite")

# ---------------- Sidebar: DB connection (optional) ----------------
with st.sidebar:
    st.header("SQL Server connection")
    st.caption("Needed to execute queries live, and/or to load a schema directly from a database.")
    server = st.text_input("Server", value=config.SQL_SERVER)
    auth_mode = st.radio("Auth", ["Windows (Trusted)", "SQL Login"])
    user = password = ""
    if auth_mode == "SQL Login":
        user = st.text_input("Username")
        password = st.text_input("Password", type="password")

    if st.button("🔄 Refresh database list"):
        try:
            dbs = db_schema_loader.list_databases(
                server, user or None, password or None, config.SQL_DRIVER,
                config.SQL_TRUSTED_CONNECTION,
            )
            st.session_state["available_databases"] = dbs
            if not dbs:
                st.warning("Connected, but no user databases were found on this server.")
        except Exception as e:
            st.error(f"Couldn't connect / list databases: {e}")

    available_dbs = st.session_state.get("available_databases", [])
    if available_dbs:
        default_idx = available_dbs.index(config.SQL_DATABASE) if config.SQL_DATABASE in available_dbs else 0
        database = st.selectbox("Database", available_dbs, index=default_idx)
    else:
        st.caption("Click \"Refresh database list\" to populate this from the server, "
                   "or type a name directly:")
        database = st.text_input("Database", value=config.SQL_DATABASE)

    st.divider()
    api_key_present = bool(config.GEMINI_API_KEY)
    st.write("Gemini API key:", "✅ set" if api_key_present else "❌ not set (offline SQL templates will be used instead)")

    st.divider()
    st.header("Past runs")
    if os.path.exists(RESULTS_DB_PATH):
        store = ResultsStore(RESULTS_DB_PATH)
        runs = store.list_runs()
        store.close()
        if runs:
            labels = [f"#{r['run_id']} · {r['database_name'] or 'n/a'} · {r['executed_at'][:19]}" for r in runs]
            choice = st.selectbox("Load a past run", ["(none)"] + labels)
            if choice != "(none)":
                st.session_state["load_run_id"] = runs[labels.index(choice)]["run_id"]
        else:
            st.caption("No past runs yet.")
    else:
        st.caption("No past runs yet.")

# ---------------- Main: schema source + description ----------------
schema_source = st.radio(
    "Schema source", ["Upload / paste schema.sql", "Load directly from connected database"],
    horizontal=True,
)

col_a, col_b = st.columns(2)
with col_a:
    if schema_source == "Upload / paste schema.sql":
        uploaded_schema = st.file_uploader("Upload schema.sql", type=["sql"])
        pasted_schema = st.text_area("...or paste CREATE TABLE statements", height=150)
    else:
        uploaded_schema = None
        pasted_schema = ""
        st.info(f"Will load the schema straight from **{database}** on **{server}** "
                f"when you click Generate — no file needed.")
with col_b:
    uploaded_desc = st.file_uploader("Upload description.md (optional)", type=["md", "txt"])
    pasted_desc = st.text_area("...or paste agent rules / table descriptions", height=150)

run_col1, run_col2 = st.columns(2)
generate_only = run_col1.button("Generate profiling questions", type="primary")
generate_and_run = run_col2.button("Generate + Execute against DB")
if not api_key_present:
    st.caption("ℹ️ No Gemini API key set — questions will be generated from offline SQL "
               "templates instead of LLM phrasing (structured checks still work; complex "
               "cross-table checks require a key and will be skipped).")

sql_text = uploaded_schema.read().decode("utf-8") if uploaded_schema else (pasted_schema if pasted_schema.strip() else None)
desc_text = uploaded_desc.read().decode("utf-8") if uploaded_desc else (pasted_desc if pasted_desc.strip() else None)

if generate_only or generate_and_run:
    if schema_source == "Load directly from connected database":
        if not database:
            st.error("Select or type a database in the sidebar first.")
            st.stop()
        with st.spinner(f"Loading schema from {database}..."):
            try:
                schema = db_schema_loader.load_schema_from_db(
                    server, database, user or None, password or None,
                    config.SQL_DRIVER, config.SQL_TRUSTED_CONNECTION,
                )
            except Exception as e:
                st.error(f"Couldn't load schema from database: {e}")
                st.stop()
    else:
        if not sql_text:
            st.error("Please upload or paste a schema first.")
            st.stop()
        schema = parse_schema_text(sql_text)

    parse_warnings = schema.pop("_warnings", [])
    h = compute_hash(schema)

    st.success(f"Parsed {len(schema['tables'])} table(s). Schema hash: `{h[:16]}...`")
    for w in parse_warnings:
        st.warning(w)

    description = parse_description_text(desc_text) if desc_text else {}
    if description:
        n_desc = len(description.get("table_descriptions", {}))
        st.info(f"Loaded description.md: {n_desc} table description(s), "
                f"agent rules: {'yes' if description.get('agent_rules') else 'no'}")

    with st.spinner("Running deterministic rule engine..."):
        specs = generate_check_specs(schema, max_checks=config.MAX_STRUCTURED_CHECKS)
    st.info(f"{len(specs)} structured checks identified across {len(schema['tables'])} tables "
            f"(capped at {config.MAX_STRUCTURED_CHECKS}).")

    with st.spinner("Generating questions + SQL (batched per table, cached per schema)..."):
        cache = CacheStore(config.CACHE_DB_PATH)
        items = generate_all(schema, h, specs, cache, description=description)

    with st.spinner(f"Thinking through complex cross-table checks (up to {config.MAX_COMPLEX_CHECKS})..."):
        complex_items = generate_complex_checks(
            schema, h, cache, description=description, max_checks=config.MAX_COMPLEX_CHECKS,
        )
        cache.close()
    if complex_items:
        st.info(f"{len(complex_items)} complex/cross-table check(s) generated "
                f"(these may vary between runs — the model is reasoning, not templating).")
    items = items + complex_items

    summary = None
    if generate_and_run:
        with st.spinner("Connecting to SQL Server and executing queries..."):
            try:
                if auth_mode == "SQL Login":
                    config.SQL_USER, config.SQL_PASSWORD = user, password
                config.SQL_SERVER, config.SQL_DATABASE = server, database
                conn = db_executor.get_connection()
                items = db_executor.run_all(items, conn=conn)
                conn.close()
                items = verify_all(items)
                summary = summarize(items)
                st.success(f"Executed against {database}. Summary: {summary}")

                os.makedirs("output", exist_ok=True)
                store = ResultsStore(RESULTS_DB_PATH)
                run_id = store.save_run(h, database, items)
                store.close()
                st.caption(f"Saved as run #{run_id} — reload it anytime from the sidebar.")
            except Exception as e:
                st.error(f"DB connection/execution failed: {e}")

    os.makedirs("output", exist_ok=True)
    save_queries_sql(items, os.path.join("output", "queries.sql"))

    st.session_state["items"] = items
    st.session_state["schema_hash"] = h
    st.session_state.pop("load_run_id", None)

# ---------------- Load a past run instead ----------------
elif "load_run_id" in st.session_state:
    store = ResultsStore(RESULTS_DB_PATH)
    rows = store.get_run(st.session_state["load_run_id"])
    store.close()
    items = []
    for r in rows:
        sample = json.loads(r["sample_rows_json"]) if r["sample_rows_json"] else {"columns": [], "rows": []}
        items.append({
            "id": r["check_id"], "table": r["table_name"], "category": r["category"],
            "question": r["question"], "sql_query": r["sql_query"], "severity": r["severity"],
            "finding": {"status": r["status"], "summary": r["summary"]},
            "execution_result": {"columns": sample["columns"], "rows": sample["rows"], "row_count": r["row_count"]},
        })
    st.session_state["items"] = items
    st.session_state["schema_hash"] = "(loaded run)"

# ---------------- Results ----------------
if "items" in st.session_state:
    items = st.session_state["items"]

    # ---- Master results table ----
    st.subheader("Results table")
    table_rows = []
    for item in items:
        finding = item.get("finding") or {}
        exec_result = item.get("execution_result") or {}
        table_rows.append({
            "Status": finding.get("status", "—"),
            "Type": "🧠 Complex" if item.get("generated_by") == "complex_reasoning" else "📋 Structured",
            "Table": item.get("table"),
            "Category": item.get("topic") or item.get("category"),
            "Severity": item.get("severity"),
            "Question": item.get("question"),
            "Rows returned": exec_result.get("row_count", "—"),
            "Finding": finding.get("summary", "—"),
        })
    df_master = pd.DataFrame(table_rows)
    st.dataframe(df_master, use_container_width=True, height=350)
    st.download_button(
        "Download results table (CSV)",
        data=df_master.to_csv(index=False),
        file_name="profiling_results_table.csv",
        mime="text/csv",
    )

    # ---- Filters + detail view ----
    st.subheader("Detail view")
    categories = sorted(set(i["category"] for i in items))
    tables = sorted(set(i["table"] for i in items))
    fc1, fc2 = st.columns(2)
    cat_filter = fc1.multiselect("Filter by category", categories, default=categories)
    table_filter = fc2.multiselect("Filter by table", tables, default=tables)
    filtered = [i for i in items if i["category"] in cat_filter and i["table"] in table_filter]

    for item in filtered:
        finding = item.get("finding")
        status_prefix = ""
        if finding and finding.get("status"):
            icon = {"CRITICAL": "🔴", "WARNING": "🟠", "PASS": "🟢", "INFO": "🔵", "ERROR": "⚫"}.get(finding["status"], "")
            status_prefix = f"{icon} "

        with st.expander(f"{status_prefix}[{item['category']}] {item['table']} — {item['question']}"):
            if item.get("generated_by") == "complex_reasoning":
                related = item.get("related_tables") or []
                st.caption(f"🧠 Complex cross-table check" + (f" · joins: {', '.join(related)}" if related else ""))
            st.code(item["sql_query"], language="sql")
            st.caption(f"If non-empty: {item.get('finding_explanation', '')}")
            st.caption(f"Severity: {item.get('severity', 'n/a')}")

            if finding and finding.get("status"):
                st.write(f"**Result: {finding['status']}** — {finding.get('summary')}")
                exec_result = item.get("execution_result", {})
                if exec_result.get("rows"):
                    df = pd.DataFrame(exec_result["rows"], columns=exec_result["columns"])
                    st.dataframe(df.head(20))

    dl1, dl2 = st.columns(2)
    dl1.download_button(
        "Download full results (JSON)",
        data=json.dumps({"schema_hash": st.session_state["schema_hash"], "items": items}, indent=2, default=str),
        file_name="profiling_results.json",
        mime="application/json",
    )
    dl2.download_button(
        "Download all queries (.sql)",
        data="\n".join(f"-- [{i['category']}] {i['question']}\n{i['sql_query'].rstrip(';')};\n" for i in items),
        file_name="queries.sql",
        mime="text/plain",
    )

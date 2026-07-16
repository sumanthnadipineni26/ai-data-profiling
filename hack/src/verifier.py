"""
Turns raw query execution results into a verdict: PASS / WARNING / CRITICAL,
using fixed numeric thresholds (config.THRESHOLDS) — deterministic, no LLM,
so the same result always yields the same verdict.
"""
import config


def _get_numeric(row, idx=0):
    try:
        return float(row[idx])
    except (ValueError, TypeError, IndexError):
        return None


def verify_item(item: dict) -> dict:
    result = item.get("execution_result", {})
    category = item.get("category", "")
    row_count = result.get("row_count", 0)

    if result.get("error"):
        finding = {"status": "ERROR", "summary": f"Query failed: {result['error']}"}

    elif category == "Completeness":
        pct = None
        if result["rows"] and len(result["rows"][0]) >= 1:
            for v in result["rows"][0]:
                fv = _get_numeric([v])
                if fv is not None and 0 <= fv <= 100:
                    pct = fv
        if pct is None:
            finding = {"status": "WARNING", "summary": f"{row_count} row(s) returned; inspect manually to determine null percentage."}
        elif pct >= config.THRESHOLDS["null_pct_critical"]:
            finding = {"status": "CRITICAL", "summary": f"{pct:.1f}% NULLs — exceeds critical threshold ({config.THRESHOLDS['null_pct_critical']}%)."}
        elif pct >= config.THRESHOLDS["null_pct_warning"]:
            finding = {"status": "WARNING", "summary": f"{pct:.1f}% NULLs — exceeds warning threshold ({config.THRESHOLDS['null_pct_warning']}%)."}
        else:
            finding = {"status": "PASS", "summary": f"{pct:.1f}% NULLs — within acceptable range."}

    elif category in ("Uniqueness", "Referential Integrity", "Validity", "Consistency", "Format",
                       "Freshness", "Business Rule", "Hierarchy"):
        if row_count == 0:
            finding = {"status": "PASS", "summary": "No violating rows found."}
        elif row_count >= config.THRESHOLDS["duplicate_count_warning"]:
            finding = {"status": "CRITICAL", "summary": f"{row_count} violating row(s) found — needs investigation."}
        else:
            finding = {"status": "WARNING", "summary": f"{row_count} row(s) returned."}

    elif category == "Cardinality":
        finding = {"status": "INFO", "summary": f"{row_count} distinct value(s) found — review for unexpected categories."}

    else:
        finding = {"status": "INFO", "summary": f"{row_count} row(s) returned."}

    item["finding"] = finding
    return item


def verify_all(profiling_items: list) -> list:
    return [verify_item(item) for item in profiling_items]


def summarize(profiling_items: list) -> dict:
    counts = {"PASS": 0, "WARNING": 0, "CRITICAL": 0, "INFO": 0, "ERROR": 0}
    for item in profiling_items:
        status = item.get("finding", {}).get("status", "INFO")
        counts[status] = counts.get(status, 0) + 1
    return counts

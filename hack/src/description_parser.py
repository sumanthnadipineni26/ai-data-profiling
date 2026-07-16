"""
Parses an optional description.md file the user provides alongside
schema.sql. This file carries two kinds of information the LLM can't infer
from column names alone:

  1. Agent rules — general instructions for how checks should be written
     (e.g. "always flag orders older than 2 years as stale", "ignore the
     legacy LegacyID column entirely").
  2. Table descriptions — what each table actually represents in the
     business (e.g. "Orders stores every purchase, one row per order;
     Status is one of Pending/Shipped/Cancelled/Refunded").

Expected format (all sections optional, headers are case-insensitive and
flexible about exact wording):

    # Agent Rules
    - Treat any StockQuantity below 0 as critical, not warning.
    - Ignore the Notes column in all tables, it's freeform text.

    # Table: Customers
    Registered users of the platform. One row per person. Email must be
    unique and is used for login.

    # Table: Orders
    One row per purchase. Status is one of: Pending, Shipped, Delivered,
    Cancelled, Refunded.

If the file doesn't use "# Table: X" headers at all, the whole document is
treated as global context and attached to every table's prompt instead.
"""
import re


TABLE_HEADER_RE = re.compile(r"(?im)^#{1,3}\s*table\s*[:\-]?\s*\[?([A-Za-z0-9_ ]+)\]?\s*$")
RULES_HEADER_RE = re.compile(r"(?im)^#{1,3}\s*agent\s*rules\s*$")


def parse_description_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        text = f.read()
    return parse_description_text(text)


def parse_description_text(text: str) -> dict:
    result = {"agent_rules": "", "table_descriptions": {}, "global_context": ""}
    if not text or not text.strip():
        return result

    markers = []
    for m in RULES_HEADER_RE.finditer(text):
        markers.append((m.start(), m.end(), "rules", None))
    for m in TABLE_HEADER_RE.finditer(text):
        markers.append((m.start(), m.end(), "table", m.group(1).strip()))

    if not markers:
        result["global_context"] = text.strip()
        return result

    markers.sort(key=lambda x: x[0])

    for i, (start, header_end, kind, name) in enumerate(markers):
        section_end = markers[i + 1][0] if i + 1 < len(markers) else len(text)
        body = text[header_end:section_end].strip()
        if kind == "rules":
            result["agent_rules"] = (result["agent_rules"] + "\n" + body).strip()
        else:
            result["table_descriptions"][name] = body

    leading = text[: markers[0][0]].strip()
    if leading:
        result["global_context"] = leading

    return result


def get_context_for_table(description: dict, table_name: str) -> str:
    parts = []
    if description.get("agent_rules"):
        parts.append("Agent rules (apply to all checks):\n" + description["agent_rules"])

    table_desc = description.get("table_descriptions", {}).get(table_name)
    if table_desc:
        parts.append(f"Business context for table '{table_name}':\n{table_desc}")
    elif description.get("global_context"):
        parts.append("General business context:\n" + description["global_context"])

    return "\n\n".join(parts)

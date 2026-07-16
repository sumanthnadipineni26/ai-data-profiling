"""
Central configuration. Reads secrets from environment variables so nothing
sensitive is hardcoded. Copy `.env.example` to `.env` and fill in values,
or export them in your shell before running.
"""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ---- Check volume limits ----
# Structured (rule-engine) checks are deterministic and cheap, but a large
# schema can generate far more than anyone wants to read — capped, keeping
# the highest-priority categories (see rule_engine.CATEGORY_PRIORITY).
MAX_STRUCTURED_CHECKS = int(os.getenv("MAX_STRUCTURED_CHECKS", "50"))
# Complex/cross-table checks are LLM-authored from full-schema reasoning and
# are NOT guaranteed to be identical across runs (the LLM is genuinely
# "thinking" here, not filling in a fixed template) — capped separately.
MAX_COMPLEX_CHECKS = int(os.getenv("MAX_COMPLEX_CHECKS", "20"))

# ---- LLM (Gemini) ----
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
LLM_TEMPERATURE = 0          # deterministic phrasing -> consistency
LLM_MAX_TOKENS = 3000

# ---- Quota controls (llm_generator.py) ----
# How many checks (possibly spanning multiple tables) are packed into ONE
# Gemini request. Higher = fewer requests but bigger prompts/responses.
# 89 checks / 20 per call ~= 5 calls total instead of 1-per-table or
# 1-per-check, which is what keeps this comfortably under free-tier caps.
GEMINI_CHECKS_PER_CALL = int(os.getenv("GEMINI_CHECKS_PER_CALL", "20"))

# Free tier for gemini-2.5-flash is commonly ~15 RPM / a small daily cap
# (the account this was built against saw a 20/day limit). These are
# tracked locally (cache/gemini_usage.json) across runs so we stop making
# calls *before* hitting a real 429, and fall back to offline templates.
GEMINI_RPM_LIMIT = int(os.getenv("GEMINI_RPM_LIMIT", "10"))
GEMINI_RPD_LIMIT = int(os.getenv("GEMINI_RPD_LIMIT", "20"))

# How many times to retry a single call after a 429, sleeping for the
# server-suggested "retry in Ns" delay each time, before giving up on the
# LLM for the rest of the run and using offline templates instead.
GEMINI_MAX_RETRIES = int(os.getenv("GEMINI_MAX_RETRIES", "2"))

# ---- SQL Server (SSMS) connection ----
# Uses Windows Auth by default (Trusted_Connection). Set SQL_USER/SQL_PASSWORD
# for SQL auth instead.
SQL_SERVER = os.getenv("SQL_SERVER", "localhost")
SQL_DATABASE = os.getenv("SQL_DATABASE", "")
SQL_DRIVER = os.getenv("SQL_DRIVER", "ODBC Driver 17 for SQL Server")
SQL_USER = os.getenv("SQL_USER", "")
SQL_PASSWORD = os.getenv("SQL_PASSWORD", "")
SQL_TRUSTED_CONNECTION = os.getenv("SQL_TRUSTED_CONNECTION", "yes")

# ---- Safety guards when executing generated queries ----
QUERY_ROW_LIMIT = 1000          # hard cap appended to SELECTs if missing
QUERY_TIMEOUT_SECONDS = 30
ALLOW_ONLY_SELECT = True        # block anything that isn't a read query

# ---- Cache ----
CACHE_DB_PATH = os.getenv("CACHE_DB_PATH", "cache/profiling_cache.sqlite")

# ---- Findings thresholds (used by verifier.py) ----
THRESHOLDS = {
    "null_pct_warning": 5.0,      # % nulls to flag as a finding
    "null_pct_critical": 20.0,
    "duplicate_count_warning": 1,  # any duplicates on a unique/PK col is critical
    "orphan_row_warning": 1,
}

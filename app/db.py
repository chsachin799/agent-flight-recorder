import sqlite3
from pathlib import Path


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    budget INTEGER NOT NULL,
    expected_cost INTEGER,
    actual_cost INTEGER,
    success BOOLEAN,
    fault_step INTEGER,
    status TEXT NOT NULL,
    final_output TEXT,
    parent_run_id TEXT,
    replayed_from_step INTEGER,
    edited_step INTEGER,
    edited_field TEXT,
    excluded BOOLEAN DEFAULT 0,
    excluded_reason TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    step_index INTEGER NOT NULL,
    llm_input_json TEXT NOT NULL,
    llm_output_json TEXT NOT NULL,
    tool_name TEXT,
    tool_args_json TEXT,
    tool_result_json TEXT,
    state_json TEXT NOT NULL,
    injected_fault BOOLEAN DEFAULT 0,
    duration_ms INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(run_id, step_index)
);

CREATE TABLE IF NOT EXISTS response_cache (
    cache_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS failure_labels (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    failure_source TEXT NOT NULL,
    true_root_cause_step INTEGER NOT NULL,
    failure_type TEXT NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS skipped_faults (
    task_id INTEGER NOT NULL,
    fault_step INTEGER NOT NULL,
    fault_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (task_id, fault_step, fault_type)
);
"""


def get_connection(db_path: str) -> sqlite3.Connection:
    """Open a SQLite connection with row_factory enabled."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str) -> None:
    """Initialize database tables."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
        if "excluded" not in cols:
            conn.execute("ALTER TABLE runs ADD COLUMN excluded BOOLEAN DEFAULT 0")
        if "excluded_reason" not in cols:
            conn.execute("ALTER TABLE runs ADD COLUMN excluded_reason TEXT")
        conn.commit()
    finally:
        conn.close()

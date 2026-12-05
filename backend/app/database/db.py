"""
SQLite Database connection, schema setup, and stateless snapshot synchronization
for APIBridge AI (works identically locally and across Vercel serverless containers).
"""

import sqlite3
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

# Path to the SQLite database file
DB_DIR = Path(__file__).resolve().parent.parent.parent / "database"
DB_PATH = DB_DIR / "apibridge.db"

# Pytest test isolation: use separate test database during automated test execution
TEST_DB_PATH = DB_DIR / "test_apibridge.db"

DEFAULT_SEED_REVISION = "seed-default-v2"


def _resolve_db_path() -> Path:
    """
    Determines the active SQLite path:
    - Pytest: isolated test_apibridge.db
    - Vercel Serverless (read-only deployment FS): writable /tmp/apibridge.db seeded from bundled DB
    - Local / Docker: backend/database/apibridge.db
    """
    if "PYTEST_CURRENT_TEST" in os.environ:
        DB_DIR.mkdir(parents=True, exist_ok=True)
        return TEST_DB_PATH

    if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
        tmp_db = Path(tempfile.gettempdir()) / "apibridge.db"
        if not tmp_db.exists() and DB_PATH.exists():
            shutil.copyfile(DB_PATH, tmp_db)
        return tmp_db

    DB_DIR.mkdir(parents=True, exist_ok=True)
    return DB_PATH


def get_db():
    """
    Creates and returns a connection to the SQLite database.
    Row factory is set to sqlite3.Row so query results behave like Python dictionaries.
    """
    active_path = _resolve_db_path()
    conn = sqlite3.connect(active_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """
    Initializes the database by creating all necessary tables if they do not exist.
    """
    conn = get_db()
    cursor = conn.cursor()

    # Table 0: State metadata (tracks revision across serverless instances)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """)

    # Table 1: Registered APIs
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS apis (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        description TEXT,
        base_url TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    try:
        cursor.execute("ALTER TABLE apis ADD COLUMN base_url TEXT")
    except Exception:
        pass

    # Table 2: Versioned OpenAPI/Swagger specifications
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS spec_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_id INTEGER NOT NULL,
        version_tag TEXT NOT NULL,
        raw_spec TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (api_id) REFERENCES apis(id) ON DELETE CASCADE,
        UNIQUE(api_id, version_tag)
    );
    """)

    # Table 3: Detected changes between two API versions
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_id INTEGER NOT NULL,
        old_version_id INTEGER NOT NULL,
        new_version_id INTEGER NOT NULL,
        endpoint TEXT NOT NULL,
        method TEXT NOT NULL,
        change_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        description TEXT NOT NULL,
        details TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (api_id) REFERENCES apis(id) ON DELETE CASCADE
    );
    """)

    try:
        cursor.execute("ALTER TABLE changes ADD COLUMN details TEXT")
    except Exception:
        pass

    # Table 4: Generated adapters for breaking changes
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS adapters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_id INTEGER NOT NULL,
        old_endpoint TEXT NOT NULL,
        new_endpoint TEXT NOT NULL,
        method TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'DRAFT',
        adapter_code TEXT NOT NULL,
        explanation TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (api_id) REFERENCES apis(id) ON DELETE CASCADE
    );
    """)

    # Table 5: Test execution records
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS test_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        adapter_id INTEGER,
        test_name TEXT NOT NULL,
        status TEXT NOT NULL,
        details TEXT,
        executed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (adapter_id) REFERENCES adapters(id) ON DELETE SET NULL
    );
    """)

    cursor.execute(
        "INSERT OR IGNORE INTO meta (key, value) VALUES ('revision', ?)",
        (DEFAULT_SEED_REVISION,),
    )

    conn.commit()
    conn.close()


def get_db_revision() -> str:
    """Returns current workspace revision token from meta table."""
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT value FROM meta WHERE key = 'revision'")
        row = cursor.fetchone()
        if row:
            return row["value"]
    except sqlite3.OperationalError:
        conn.close()
        init_db()
        return DEFAULT_SEED_REVISION
    conn.close()
    return DEFAULT_SEED_REVISION


def bump_db_revision(new_revision: Optional[str] = None) -> str:
    """Generates and stores a fresh workspace revision token."""
    rev = new_revision or uuid.uuid4().hex[:16]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('revision', ?)",
        (rev,),
    )
    conn.commit()
    conn.close()
    return rev


def export_db_snapshot() -> Dict[str, Any]:
    """Exports all 5 core tables + current revision as a portable JSON dict."""
    init_db()
    conn = get_db()
    cursor = conn.cursor()

    revision = get_db_revision()
    apis = [dict(r) for r in cursor.execute("SELECT * FROM apis ORDER BY id ASC").fetchall()]
    spec_versions = [dict(r) for r in cursor.execute("SELECT * FROM spec_versions ORDER BY id ASC").fetchall()]
    changes = [dict(r) for r in cursor.execute("SELECT * FROM changes ORDER BY id ASC").fetchall()]
    adapters = [dict(r) for r in cursor.execute("SELECT * FROM adapters ORDER BY id ASC").fetchall()]
    test_runs = [dict(r) for r in cursor.execute("SELECT * FROM test_runs ORDER BY id DESC LIMIT 50").fetchall()]
    test_runs.reverse()

    conn.close()
    return {
        "revision": revision,
        "apis": apis,
        "spec_versions": spec_versions,
        "changes": changes,
        "adapters": adapters,
        "test_runs": test_runs,
    }


def import_db_snapshot(snapshot: Dict[str, Any]) -> str:
    """Restores a portable workspace snapshot into SQLite atomically preserving row IDs."""
    init_db()
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.execute("DELETE FROM test_runs")
    cursor.execute("DELETE FROM adapters")
    cursor.execute("DELETE FROM changes")
    cursor.execute("DELETE FROM spec_versions")
    cursor.execute("DELETE FROM apis")

    for a in snapshot.get("apis", []):
        cursor.execute(
            "INSERT INTO apis (id, name, description, base_url, created_at) VALUES (?, ?, ?, ?, ?)",
            (a["id"], a["name"], a.get("description"), a.get("base_url"), a.get("created_at")),
        )

    for v in snapshot.get("spec_versions", []):
        cursor.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec, created_at) VALUES (?, ?, ?, ?, ?)",
            (v["id"], v["api_id"], v["version_tag"], v["raw_spec"], v.get("created_at")),
        )

    for ch in snapshot.get("changes", []):
        det_val = ch.get("details")
        if isinstance(det_val, dict):
            import json as _json
            det_val = _json.dumps(det_val)
        cursor.execute(
            """
            INSERT INTO changes (id, api_id, old_version_id, new_version_id, endpoint, method, change_type, severity, description, details, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ch.get("id"), ch["api_id"], ch.get("old_version_id", 0), ch.get("new_version_id", 0),
                ch["endpoint"], ch["method"], ch["change_type"], ch["severity"],
                ch["description"], det_val, ch.get("created_at"),
            ),
        )

    for adp in snapshot.get("adapters", []):
        cursor.execute(
            """
            INSERT INTO adapters (id, api_id, old_endpoint, new_endpoint, method, status, adapter_code, explanation, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                adp.get("id"), adp["api_id"], adp["old_endpoint"], adp["new_endpoint"],
                adp["method"], adp["status"], adp["adapter_code"], adp.get("explanation"),
                adp.get("created_at"),
            ),
        )

    for tr in snapshot.get("test_runs", []):
        cursor.execute(
            "INSERT INTO test_runs (id, adapter_id, test_name, status, details, executed_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tr.get("id"), tr.get("adapter_id"), tr["test_name"], tr["status"], tr.get("details"), tr.get("executed_at")),
        )

    rev = snapshot.get("revision") or uuid.uuid4().hex[:16]
    cursor.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('revision', ?)", (rev,))
    cursor.execute("PRAGMA foreign_keys = ON")

    conn.commit()
    conn.close()
    return rev

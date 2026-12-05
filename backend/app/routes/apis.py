"""
API Registration and Specification Version Management Routes.
Handles creating APIs, uploading OpenAPI specs, and retrieving dashboard statistics.
"""

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Request, status
from typing import List, Optional, Dict, Any
from pathlib import Path
import json

from ..database.db import (
    get_db,
    init_db,
    get_db_revision,
    bump_db_revision,
    export_db_snapshot,
    import_db_snapshot,
)
from ..schemas.models import (
    ApiCreate,
    ApiUpdate,
    ApiResponse,
    SpecVersionCreate,
    SpecVersionResponse,
    DashboardStats,
)
from ..services.spec_service import (
    save_spec_version,
    get_spec_version,
    list_specs_for_api,
)
from ..services.diff_engine import compare_specs
from ..services.adapter_service import generate_deterministic_adapter

router = APIRouter(prefix="/api", tags=["APIs & Specifications"])


# ---------------------------------------------------------
# 1. Dashboard Statistics
# ---------------------------------------------------------
@router.get("/dashboard/stats", response_model=DashboardStats)
def get_dashboard_stats():
    """
    Returns real-time summary statistics for the dashboard directly from SQLite.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) AS count FROM apis")
    total_apis = cursor.fetchone()["count"]

    cursor.execute("SELECT COUNT(*) AS count FROM spec_versions")
    total_versions = cursor.fetchone()["count"]

    cursor.execute("SELECT COUNT(*) AS count FROM changes")
    total_changes = cursor.fetchone()["count"]

    cursor.execute("SELECT COUNT(*) AS count FROM changes WHERE severity = 'BREAKING'")
    breaking_changes = cursor.fetchone()["count"]

    cursor.execute("SELECT COUNT(*) AS count FROM changes WHERE severity != 'BREAKING'")
    non_breaking_changes = cursor.fetchone()["count"]

    cursor.execute("SELECT COUNT(*) AS count FROM adapters")
    total_adapters = cursor.fetchone()["count"]

    # Recent activities (latest 5 registered APIs + latest 5 uploaded versions)
    activities = []
    cursor.execute("SELECT id, name, created_at FROM apis ORDER BY id DESC LIMIT 5")
    for row in cursor.fetchall():
        activities.append({
            "type": "API_REGISTERED",
            "title": f"Registered API: {row['name']}",
            "time": row["created_at"],
        })

    cursor.execute("""
        SELECT v.id, v.version_tag, v.created_at, a.name AS api_name
        FROM spec_versions v
        JOIN apis a ON v.api_id = a.id
        ORDER BY v.id DESC LIMIT 5
    """)
    for row in cursor.fetchall():
        activities.append({
            "type": "VERSION_UPLOADED",
            "title": f"Uploaded {row['api_name']} (v{row['version_tag']})",
            "time": row["created_at"],
        })

    conn.close()

    return DashboardStats(
        total_apis=total_apis,
        total_versions=total_versions,
        total_changes=total_changes,
        breaking_changes=breaking_changes,
        non_breaking_changes=non_breaking_changes,
        total_adapters=total_adapters,
        recent_activities=activities,
    )


@router.get("/dashboard/bootstrap")
def get_dashboard_bootstrap():
    """
    Single-call consolidated bootstrap endpoint returning stats, APIs, adapters,
    test runs/summary, and portable workspace snapshot in one request.
    Prevents multi-request serverless lambda divergence.
    """
    from .adapters import list_adapters
    from .tests_runner import list_test_runs, get_test_summary

    stats = get_dashboard_stats()
    apis_list = list_apis()
    adapters_list = list_adapters(api_id=None, status=None)
    runs_list = list_test_runs(limit=15)
    summary = get_test_summary()
    snapshot = export_db_snapshot()

    return {
        "revision": snapshot["revision"],
        "stats": stats.model_dump() if hasattr(stats, "model_dump") else stats.dict(),
        "apis": [a.model_dump() if hasattr(a, "model_dump") else a.dict() for a in apis_list],
        "adapters": [ad.model_dump() if hasattr(ad, "model_dump") else ad.dict() for ad in adapters_list],
        "test_runs": runs_list,
        "test_summary": summary,
        "snapshot": snapshot,
    }


@router.get("/state/export")
def export_workspace_state():
    """Exports the complete workspace SQLite snapshot + revision."""
    return export_db_snapshot()


@router.post("/state/import")
async def import_workspace_state(request: Request):
    """Restores a client workspace snapshot into this instance's SQLite DB."""
    payload = await request.json()
    snapshot = payload.get("snapshot") if isinstance(payload, dict) and "snapshot" in payload else payload
    if not isinstance(snapshot, dict):
        raise HTTPException(status_code=400, detail="Invalid workspace snapshot payload.")
    rev = import_db_snapshot(snapshot)
    return {"message": "Workspace state synchronized.", "revision": rev}


# ---------------------------------------------------------
# 2. Register and List APIs
# ---------------------------------------------------------
def _normalize_base_url(base_url: Optional[str]) -> Optional[str]:
    if not base_url:
        return None
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        return None
    if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
        raise HTTPException(status_code=400, detail="Upstream base_url must start with http:// or https://")
    return cleaned


@router.post("/apis", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
def register_api(payload: ApiCreate):
    """
    Registers a new API service with a name, optional description, and optional upstream base URL.
    """
    normalized_url = _normalize_base_url(payload.base_url)
    conn = get_db()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "INSERT INTO apis (name, description, base_url) VALUES (?, ?, ?)",
            (payload.name.strip(), payload.description.strip() if payload.description else None, normalized_url),
        )
        conn.commit()
        api_id = cursor.lastrowid
        cursor.execute("SELECT id, name, description, base_url, created_at FROM apis WHERE id = ?", (api_id,))
        row = cursor.fetchone()
        return ApiResponse(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            base_url=row["base_url"],
            created_at=str(row["created_at"]),
            version_count=0,
        )
    except Exception as e:
        conn.rollback()
        if "UNIQUE constraint failed" in str(e):
            raise HTTPException(status_code=400, detail=f"API named '{payload.name}' already exists.")
        raise HTTPException(status_code=500, detail=f"Failed to register API: {str(e)}")
    finally:
        conn.close()


@router.get("/apis", response_model=List[ApiResponse])
def list_apis():
    """
    Returns a list of all registered APIs along with their uploaded version count.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.id, a.name, a.description, a.base_url, a.created_at,
               COUNT(v.id) AS version_count
        FROM apis a
        LEFT JOIN spec_versions v ON a.id = v.api_id
        GROUP BY a.id
        ORDER BY a.id DESC
    """)
    rows = cursor.fetchall()
    conn.close()

    return [
        ApiResponse(
            id=r["id"],
            name=r["name"],
            description=r["description"],
            base_url=r["base_url"],
            created_at=str(r["created_at"]),
            version_count=r["version_count"],
        )
        for r in rows
    ]


@router.get("/apis/{api_id}", response_model=ApiResponse)
def get_api(api_id: int):
    """
    Retrieves details for a specific API by its ID.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.id, a.name, a.description, a.base_url, a.created_at,
               COUNT(v.id) AS version_count
        FROM apis a
        LEFT JOIN spec_versions v ON a.id = v.api_id
        WHERE a.id = ?
        GROUP BY a.id
    """, (api_id,))
    row = cursor.fetchone()
    conn.close()

    if not row:
        raise HTTPException(status_code=404, detail=f"API with ID {api_id} not found.")

    return ApiResponse(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        base_url=row["base_url"],
        created_at=str(row["created_at"]),
        version_count=row["version_count"],
    )


@router.put("/apis/{api_id}", response_model=ApiResponse)
def update_api(api_id: int, payload: ApiUpdate):
    """
    Updates an API service's metadata or upstream target base_url.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, description, base_url FROM apis WHERE id = ?", (api_id,))
    existing = cursor.fetchone()
    if not existing:
        conn.close()
        raise HTTPException(status_code=404, detail=f"API with ID {api_id} not found.")

    new_name = payload.name.strip() if payload.name is not None else existing["name"]
    new_desc = payload.description.strip() if payload.description is not None else existing["description"]
    new_base_url = _normalize_base_url(payload.base_url) if payload.base_url is not None else existing["base_url"]

    try:
        cursor.execute(
            "UPDATE apis SET name = ?, description = ?, base_url = ? WHERE id = ?",
            (new_name, new_desc, new_base_url, api_id),
        )
        conn.commit()
    except Exception as e:
        conn.rollback()
        conn.close()
        if "UNIQUE constraint failed" in str(e):
            raise HTTPException(status_code=400, detail=f"API named '{new_name}' already exists.")
        raise HTTPException(status_code=500, detail=f"Failed to update API: {str(e)}")
    conn.close()
    return get_api(api_id)


@router.delete("/apis/{api_id}")
def delete_api(api_id: int):
    """
    Deletes a registered API service and its cascading versions, diffs, and adapters.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM apis WHERE id = ?", (api_id,))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail=f"API with ID {api_id} not found.")
    cursor.execute("DELETE FROM apis WHERE id = ?", (api_id,))
    conn.commit()
    conn.close()
    return {"message": f"API #{api_id} deleted successfully."}


# ---------------------------------------------------------
# 3. Spec Version Upload (JSON body or File Upload)
# ---------------------------------------------------------
@router.post("/apis/{api_id}/versions", response_model=SpecVersionResponse, status_code=status.HTTP_201_CREATED)
def upload_spec_version_json(api_id: int, payload: SpecVersionCreate):
    """
    Uploads an OpenAPI specification via JSON payload.
    """
    try:
        new_version_id = save_spec_version(api_id, payload.version_tag, payload.spec_content)
        saved = get_spec_version(new_version_id)
        return SpecVersionResponse(
            id=saved["id"],
            api_id=saved["api_id"],
            version_tag=saved["version_tag"],
            raw_spec=saved["raw_spec"],
            created_at=str(saved["created_at"]),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {str(e)}")


@router.post("/apis/{api_id}/versions/upload-file", response_model=SpecVersionResponse, status_code=status.HTTP_201_CREATED)
async def upload_spec_version_file(
    api_id: int,
    version_tag: str = Form(...),
    file: UploadFile = File(...),
):
    """
    Uploads an OpenAPI specification by directly uploading a .json or .yaml file.
    """
    try:
        content_bytes = await file.read()
        content_str = content_bytes.decode("utf-8")
        new_version_id = save_spec_version(api_id, version_tag, content_str)
        saved = get_spec_version(new_version_id)
        return SpecVersionResponse(
            id=saved["id"],
            api_id=saved["api_id"],
            version_tag=saved["version_tag"],
            raw_spec=saved["raw_spec"],
            created_at=str(saved["created_at"]),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid UTF-8 text file.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {str(e)}")


@router.get("/apis/{api_id}/versions", response_model=List[dict])
def list_versions(api_id: int):
    """
    Lists all specification versions uploaded for an API.
    """
    # Verify API exists
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM apis WHERE id = ?", (api_id,))
    if not cursor.fetchone():
        conn.close()
        return []
    conn.close()

    return list_specs_for_api(api_id)


# ---------------------------------------------------------
# 4. Database Reset & Seed Controls (In-Process, 100% Guaranteed)
# ---------------------------------------------------------
@router.post("/database/reset")
def reset_database():
    """
    Clears all database tables to provide a completely blank slate for live demonstration.
    """
    init_db()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM test_runs")
    cursor.execute("DELETE FROM adapters")
    cursor.execute("DELETE FROM changes")
    cursor.execute("DELETE FROM spec_versions")
    cursor.execute("DELETE FROM apis")
    conn.commit()
    conn.close()
    rev = bump_db_revision()
    snapshot = export_db_snapshot()
    return {
        "message": "Database reset to blank successfully. Ready for live ingestion.",
        "revision": rev,
        "snapshot": snapshot,
    }


@router.post("/database/seed")
def seed_database():
    """
    Direct in-process seeder: Seeds the 3 verified sample services (Identity, E-Commerce, Banking).
    Instant, robust, and zero-subprocess dependency.
    """
    try:
        init_db()
        conn = get_db()
        cur = conn.cursor()

        # Clean tables
        cur.execute("DELETE FROM test_runs")
        cur.execute("DELETE FROM adapters")
        cur.execute("DELETE FROM changes")
        cur.execute("DELETE FROM spec_versions")
        cur.execute("DELETE FROM apis")

        # Resolve samples directory robustly relative to this file
        current_file = Path(__file__).resolve()
        project_root = current_file.parent.parent.parent.parent
        samples_dir = project_root / "samples"

        if not samples_dir.exists():
            samples_dir = Path("samples").resolve()

        if not samples_dir.exists():
            raise HTTPException(status_code=500, detail=f"Samples folder not found at {samples_dir}")

        # 1. Identity Service
        cur.execute(
            "INSERT INTO apis (id, name, description) VALUES (1, 'User Management Service', 'Legacy User & Customer Management API')"
        )
        with open(samples_dir / "users_v1.json", "r", encoding="utf-8") as f:
            u_v1_spec = json.load(f)
        with open(samples_dir / "customers_v2.json", "r", encoding="utf-8") as f:
            u_v2_spec = json.load(f)

        cur.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec) VALUES (1, 1, '1.0.0', ?)",
            (json.dumps(u_v1_spec, indent=2),),
        )
        cur.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec) VALUES (2, 1, '2.0.0', ?)",
            (json.dumps(u_v2_spec, indent=2),),
        )
        for ch in compare_specs(u_v1_spec, u_v2_spec):
            cur.execute(
                """
                INSERT INTO changes (api_id, old_version_id, new_version_id, endpoint, method, change_type, severity, description, details)
                VALUES (1, 1, 2, ?, ?, ?, ?, ?, ?)
                """,
                (ch["endpoint"], ch["method"], ch["change_type"], ch["severity"], ch["description"], json.dumps(ch.get("details") or {})),
            )
        u_code, u_exp = generate_deterministic_adapter("/users", "/customers", "GET", {"full_name": "name"})
        cur.execute(
            "INSERT INTO adapters (id, api_id, old_endpoint, new_endpoint, method, status, adapter_code, explanation) VALUES (1, 1, '/users', '/customers', 'GET', 'APPROVED', ?, ?)",
            (u_code, u_exp),
        )

        # 2. E-Commerce Service
        cur.execute(
            "INSERT INTO apis (id, name, description) VALUES (2, 'E-Commerce Catalog Service', 'Online store products and inventory API')"
        )
        with open(samples_dir / "products_v1.json", "r", encoding="utf-8") as f:
            p_v1_spec = json.load(f)
        with open(samples_dir / "items_v2.json", "r", encoding="utf-8") as f:
            p_v2_spec = json.load(f)

        cur.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec) VALUES (3, 2, '1.0.0', ?)",
            (json.dumps(p_v1_spec, indent=2),),
        )
        cur.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec) VALUES (4, 2, '2.0.0', ?)",
            (json.dumps(p_v2_spec, indent=2),),
        )
        for ch in compare_specs(p_v1_spec, p_v2_spec):
            cur.execute(
                """
                INSERT INTO changes (api_id, old_version_id, new_version_id, endpoint, method, change_type, severity, description, details)
                VALUES (2, 3, 4, ?, ?, ?, ?, ?, ?)
                """,
                (ch["endpoint"], ch["method"], ch["change_type"], ch["severity"], ch["description"], json.dumps(ch.get("details") or {})),
            )
        p_code, p_exp = generate_deterministic_adapter("/products", "/items", "GET", {"item_name": "title"})
        cur.execute(
            "INSERT INTO adapters (id, api_id, old_endpoint, new_endpoint, method, status, adapter_code, explanation) VALUES (2, 2, '/products', '/items', 'GET', 'APPROVED', ?, ?)",
            (p_code, p_exp),
        )

        # 3. Banking Service
        cur.execute(
            "INSERT INTO apis (id, name, description) VALUES (3, 'Core Banking Accounts Service', 'Financial accounts, balances, and digital wallets API')"
        )
        with open(samples_dir / "banking_v1.json", "r", encoding="utf-8") as f:
            b_v1_spec = json.load(f)
        with open(samples_dir / "banking_v2.json", "r", encoding="utf-8") as f:
            b_v2_spec = json.load(f)

        cur.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec) VALUES (5, 3, '1.0.0', ?)",
            (json.dumps(b_v1_spec, indent=2),),
        )
        cur.execute(
            "INSERT INTO spec_versions (id, api_id, version_tag, raw_spec) VALUES (6, 3, '2.0.0', ?)",
            (json.dumps(b_v2_spec, indent=2),),
        )
        for ch in compare_specs(b_v1_spec, b_v2_spec):
            cur.execute(
                """
                INSERT INTO changes (api_id, old_version_id, new_version_id, endpoint, method, change_type, severity, description, details)
                VALUES (3, 5, 6, ?, ?, ?, ?, ?, ?)
                """,
                (ch["endpoint"], ch["method"], ch["change_type"], ch["severity"], ch["description"], json.dumps(ch.get("details") or {})),
            )
        b_code, b_exp = generate_deterministic_adapter("/accounts", "/wallets", "GET", {"wallet_id": "acc_no", "client_name": "holder"})
        cur.execute(
            "INSERT INTO adapters (id, api_id, old_endpoint, new_endpoint, method, status, adapter_code, explanation) VALUES (3, 3, '/accounts', '/wallets', 'GET', 'APPROVED', ?, ?)",
            (b_code, b_exp),
        )

        conn.commit()
        conn.close()
        rev = bump_db_revision()
        snapshot = export_db_snapshot()
        return {
            "message": "Database seeded with 3 diverse services successfully.",
            "revision": rev,
            "snapshot": snapshot,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database seed failed: {str(e)}")


@router.get("/apis/{api_id}/versions/{version_id}", response_model=SpecVersionResponse)
def get_version(api_id: int, version_id: int):
    """
    Retrieves full details and raw OpenAPI content of a specific version.
    """
    try:
        spec = get_spec_version(version_id)
        if spec["api_id"] != api_id:
            raise HTTPException(status_code=404, detail="Version does not belong to this API.")
        return SpecVersionResponse(
            id=spec["id"],
            api_id=spec["api_id"],
            version_tag=spec["version_tag"],
            raw_spec=spec["raw_spec"],
            created_at=str(spec["created_at"]),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

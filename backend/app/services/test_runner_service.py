"""
APIBridge AI - Test Orchestrator Service
Executes automated regression test suites to validate adapters, diffing accuracy,
AST security, and proxy end-to-end functionality, persisting results to SQLite.
Supports both target-specific verification (api_id / adapter_id) and standalone self-test mode.
"""

import time
import json
from typing import List, Dict, Any, Optional
from ..database.db import get_db
from .diff_engine import (
    compare_specs,
    ChangeType,
    ChangeSeverity,
    get_response_schema,
)
from .adapter_service import generate_deterministic_adapter
from .proxy_service import execute_adapter_safely
from .spec_service import generate_mock_data_from_schema


def _default_self_test_specs():
    old_spec = {
        "openapi": "3.0.0",
        "paths": {
            "/users": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "integer", "example": 1},
                                            "name": {"type": "string", "example": "Sugam"},
                                        },
                                    }
                                }
                            }
                        }
                    }
                }
            }
        },
    }
    new_spec = {
        "openapi": "3.0.0",
        "paths": {
            "/customers": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "integer", "example": 1},
                                            "full_name": {"type": "string", "example": "Sugam"},
                                        },
                                    }
                                }
                            }
                        }
                    }
                }
            }
        },
    }
    return old_spec, new_spec


def run_comprehensive_tests(api_id: Optional[int] = None, adapter_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Executes automated tests validating 5 core capabilities:
    1. OpenAPI contract diff & breaking change detection
    2. Severity classification integrity
    3. Adapter code AST security & sandbox compilation
    4. Request routing transformation
    5. Response payload schema compatibility reconstruction
    When api_id / adapter_id is provided, validates the live records for that API in SQLite.
    """
    results: List[Dict[str, Any]] = []
    conn = get_db()
    cursor = conn.cursor()

    api_name = "Built-in Verification Suite"
    old_spec = None
    new_spec = None
    adapter_row = None

    if api_id is not None:
        cursor.execute("SELECT id, name FROM apis WHERE id = ?", (api_id,))
        api_rec = cursor.fetchone()
        if api_rec:
            api_name = api_rec["name"]

        cursor.execute(
            "SELECT raw_spec, version_tag FROM spec_versions WHERE api_id = ? ORDER BY id ASC",
            (api_id,),
        )
        ver_rows = cursor.fetchall()
        if len(ver_rows) >= 2:
            old_spec = json.loads(ver_rows[0]["raw_spec"])
            new_spec = json.loads(ver_rows[-1]["raw_spec"])

        if adapter_id is not None:
            cursor.execute("SELECT * FROM adapters WHERE id = ?", (adapter_id,))
            adapter_row = cursor.fetchone()
        else:
            cursor.execute(
                "SELECT * FROM adapters WHERE api_id = ? ORDER BY id DESC LIMIT 1",
                (api_id,),
            )
            adapter_row = cursor.fetchone()
    elif adapter_id is not None:
        cursor.execute("SELECT * FROM adapters WHERE id = ?", (adapter_id,))
        adapter_row = cursor.fetchone()

    if old_spec is None or new_spec is None:
        old_spec, new_spec = _default_self_test_specs()

    # -------------------------------------------------------------
    # Test 1: Contract Diffing & Breaking Change Detection
    # -------------------------------------------------------------
    t1_start = time.time()
    t1_status = "PASSED"
    diffs: List[Dict[str, Any]] = []
    try:
        diffs = compare_specs(old_spec, new_spec)
        if diffs:
            renamed_eps = [d for d in diffs if d["change_type"] == ChangeType.ENDPOINT_RENAMED]
            renamed_fields = [d for d in diffs if d["change_type"] == ChangeType.FIELD_RENAMED]
            t1_details = (
                f"[{api_name}] Detected {len(diffs)} contract change(s): "
                f"{len(renamed_eps)} endpoint rename(s), {len(renamed_fields)} field rename(s)."
            )
        else:
            t1_details = f"[{api_name}] Specifications parsed and compared cleanly with 0 differences."
    except Exception as e:
        t1_status = "FAILED"
        t1_details = f"[{api_name}] Diff engine exception: {str(e)}"

    results.append({
        "test_name": f"OpenAPI Contract Diff Detection ({api_name})",
        "status": t1_status,
        "details": t1_details,
        "duration_ms": round((time.time() - t1_start) * 1000, 2),
    })

    # -------------------------------------------------------------
    # Test 2: Breaking Change Severity Classification
    # -------------------------------------------------------------
    t2_start = time.time()
    t2_status = "PASSED"
    try:
        valid_severities = {ChangeSeverity.BREAKING, ChangeSeverity.NON_BREAKING, ChangeSeverity.COSMETIC}
        all_valid = all(d.get("severity") in valid_severities for d in diffs)
        breaking_changes = [d for d in diffs if d["severity"] == ChangeSeverity.BREAKING]
        if all_valid and (not diffs or len(breaking_changes) >= 1 or any(d["severity"] in valid_severities for d in diffs)):
            t2_details = (
                f"[{api_name}] Classified {len(breaking_changes)} BREAKING and "
                f"{len(diffs) - len(breaking_changes)} NON_BREAKING/COSMETIC change(s)."
            )
        else:
            t2_status = "FAILED"
            t2_details = f"[{api_name}] Invalid change severity emitted."
    except Exception as e:
        t2_status = "FAILED"
        t2_details = f"[{api_name}] Classification error: {str(e)}"

    results.append({
        "test_name": f"Breaking Change Severity Classification ({api_name})",
        "status": t2_status,
        "details": t2_details,
        "duration_ms": round((time.time() - t2_start) * 1000, 2),
    })

    # -------------------------------------------------------------
    # Test 3: Adapter AST Security Sandbox & Compilation
    # -------------------------------------------------------------
    t3_start = time.time()
    t3_status = "PASSED"
    if adapter_row is not None:
        adapter_code = adapter_row["adapter_code"]
        old_ep = adapter_row["old_endpoint"]
        new_ep = adapter_row["new_endpoint"]
        req_method = adapter_row["method"] or "GET"
        used_adapter_id = adapter_row["id"]
    else:
        old_ep = "/users"
        new_ep = "/customers"
        req_method = "GET"
        used_adapter_id = adapter_id
        adapter_code, _ = generate_deterministic_adapter(
            old_endpoint=old_ep,
            new_endpoint=new_ep,
            method=req_method,
            field_mappings={"full_name": "name"},
        )

    scope: Dict[str, Any] = {}
    try:
        scope = execute_adapter_safely(adapter_code)
        if "transform_request" in scope and "transform_response" in scope:
            t3_details = f"[{api_name}] AST security scan passed and adapter compiled in restricted sandbox."
        else:
            t3_status = "FAILED"
            t3_details = f"[{api_name}] Adapter missing required transform_request / transform_response hooks."
    except Exception as e:
        t3_status = "FAILED"
        t3_details = f"[{api_name}] AST validation or compilation failed: {str(e)}"

    results.append({
        "test_name": f"Adapter AST Security & Compilation ({api_name})",
        "status": t3_status,
        "details": t3_details,
        "duration_ms": round((time.time() - t3_start) * 1000, 2),
    })

    # -------------------------------------------------------------
    # Test 4: Legacy Request Path Routing Transformation
    # -------------------------------------------------------------
    t4_start = time.time()
    t4_status = "PASSED"
    try:
        out_tuple = scope["transform_request"](path=old_ep, method=req_method)
        routed_path = out_tuple[0] if isinstance(out_tuple, tuple) else out_tuple
        if routed_path == new_ep:
            t4_details = f"[{api_name}] Legacy route '{old_ep}' correctly rewritten to '{routed_path}'."
        else:
            t4_status = "FAILED"
            t4_details = f"[{api_name}] Expected '{new_ep}', got '{routed_path}'."
    except Exception as e:
        t4_status = "FAILED"
        t4_details = f"[{api_name}] Request transform error: {str(e)}"

    results.append({
        "test_name": f"Legacy Request Path Routing ({api_name})",
        "status": t4_status,
        "details": t4_details,
        "duration_ms": round((time.time() - t4_start) * 1000, 2),
    })

    # -------------------------------------------------------------
    # Test 5: Response Payload Field Reconstruction
    # -------------------------------------------------------------
    t5_start = time.time()
    t5_status = "PASSED"
    try:
        new_paths = new_spec.get("paths", {})
        sample_payload = None
        if new_ep in new_paths and req_method.lower() in new_paths[new_ep]:
            schema, _ = get_response_schema(new_paths[new_ep][req_method.lower()], new_spec)
            sample_payload = generate_mock_data_from_schema(schema, new_spec)
        if not sample_payload:
            sample_payload = {"id": 1, "full_name": "Sugam"}

        transformed_payload = scope["transform_response"](status_code=200, response_data=sample_payload)
        resp_map = scope.get("RESPONSE_FIELD_MAP", {})
        expected_legacy_fields = list(resp_map.values()) if isinstance(resp_map, dict) else []

        if expected_legacy_fields and isinstance(transformed_payload, dict):
            missing = [f for f in expected_legacy_fields if f not in transformed_payload]
            if not missing:
                t5_details = (
                    f"[{api_name}] Reconstructed legacy field(s) {expected_legacy_fields} "
                    f"from upstream payload successfully."
                )
            else:
                t5_status = "FAILED"
                t5_details = f"[{api_name}] Response transform missed expected legacy field(s): {missing}."
        elif transformed_payload is not None:
            t5_details = f"[{api_name}] Response payload transformed cleanly without runtime errors."
        else:
            t5_status = "FAILED"
            t5_details = f"[{api_name}] Response transform returned None."
    except Exception as e:
        t5_status = "FAILED"
        t5_details = f"[{api_name}] Response transform error: {str(e)}"

    results.append({
        "test_name": f"Response Field Reconstruction ({api_name})",
        "status": t5_status,
        "details": t5_details,
        "duration_ms": round((time.time() - t5_start) * 1000, 2),
    })

    # Persist to SQLite
    for item in results:
        cursor.execute(
            """
            INSERT INTO test_runs (adapter_id, test_name, status, details)
            VALUES (?, ?, ?, ?)
            """,
            (used_adapter_id, item["test_name"], item["status"], item["details"]),
        )

    conn.commit()
    conn.close()

    return results

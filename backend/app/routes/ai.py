"""
AI Assistant & Semantic Intelligence Routes for APIBridge AI.
Provides live LLM (Gemini/Groq/OpenAI) status, automated route/field mapping
suggestions, AI contract generation, breaking-change analysis, and autonomous pipeline execution.
"""

import json
from typing import Optional
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..database.db import get_db, bump_db_revision, export_db_snapshot
from ..services.spec_service import save_spec_version
from ..services.diff_engine import compare_specs
from ..services.proxy_service import validate_adapter_ast
from ..services.test_runner_service import run_comprehensive_tests
from ..services.adapter_service import (
    get_ai_status,
    suggest_mappings_from_specs,
    analyze_diff_with_ai,
    generate_adapter_for_changes,
    generate_ai_contracts_for_service,
    _call_llm_text,
)

router = APIRouter(prefix="/api/ai", tags=["AI Intelligence Engine"])


class AiAnalysisRequest(BaseModel):
    api_id: int
    old_version_id: Optional[int] = None
    new_version_id: Optional[int] = None


class AiGenerateContractsRequest(BaseModel):
    api_id: int
    prompt: Optional[str] = None


class AiAutonomousPipelineRequest(BaseModel):
    api_id: int
    auto_approve: bool = False


def _read_ai_headers(request: Request):
    return (
        request.headers.get("x-ai-api-key") or None,
        request.headers.get("x-ai-provider") or "auto",
    )


def _load_two_specs(api_id: int, old_ver_id: Optional[int] = None, new_ver_id: Optional[int] = None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, name FROM apis WHERE id = ?", (api_id,))
    api_row = cursor.fetchone()
    if not api_row:
        conn.close()
        raise HTTPException(status_code=404, detail=f"API with ID {api_id} not found.")

    if old_ver_id and new_ver_id:
        cursor.execute(
            "SELECT id, version_tag, raw_spec FROM spec_versions WHERE id IN (?, ?) AND api_id = ? ORDER BY id ASC",
            (old_ver_id, new_ver_id, api_id),
        )
        rows = cursor.fetchall()
    else:
        cursor.execute(
            "SELECT id, version_tag, raw_spec FROM spec_versions WHERE api_id = ? ORDER BY id ASC",
            (api_id,),
        )
        rows = cursor.fetchall()

    conn.close()
    if len(rows) < 2:
        raise HTTPException(
            status_code=400,
            detail="Upload at least 2 spec versions (e.g. v1 and v2) for AI spec comparison.",
        )

    old_spec = json.loads(rows[0]["raw_spec"])
    new_spec = json.loads(rows[-1]["raw_spec"])
    return api_row["name"], rows[0]["id"], rows[-1]["id"], old_spec, new_spec


@router.get("/status")
def ai_engine_status(request: Request):
    """Returns active AI inference mode (Live LLM vs Built-in Semantic AI Engine)."""
    ai_key, ai_provider = _read_ai_headers(request)
    return get_ai_status(ai_api_key=ai_key, ai_provider=ai_provider)


@router.post("/test-connection")
def test_ai_connection(request: Request):
    """Tests whether the configured/provided LLM API key responds cleanly."""
    ai_key, ai_provider = _read_ai_headers(request)
    status_info = get_ai_status(ai_api_key=ai_key, ai_provider=ai_provider)
    if not status_info["llm_configured"]:
        return {
            "connected": False,
            "engine": status_info["engine_name"],
            "message": "No external LLM key provided. Built-in Semantic AI Engine is active.",
        }

    res = _call_llm_text(
        prompt="Reply with exact word: READY",
        system_prompt="Health check.",
        ai_api_key=ai_key,
        ai_provider=ai_provider,
    )
    if res:
        _, engine_label = res
        return {
            "connected": True,
            "engine": engine_label,
            "message": f"Connected to {engine_label} successfully.",
        }
    raise HTTPException(status_code=400, detail="LLM API key check failed — check key validity or quota.")


@router.post("/suggest-mapping")
def suggest_adapter_mapping(payload: AiAnalysisRequest, request: Request):
    """
    Automatically infers old_endpoint, new_endpoint, HTTP method, and field mappings
    by analyzing v1 and v2 OpenAPI contracts with Live LLM or Semantic NLP.
    """
    ai_key, ai_provider = _read_ai_headers(request)
    _, _, _, old_spec, new_spec = _load_two_specs(payload.api_id, payload.old_version_id, payload.new_version_id)
    return suggest_mappings_from_specs(old_spec, new_spec, ai_api_key=ai_key, ai_provider=ai_provider)


@router.post("/analyze-diff")
def analyze_api_diff(payload: AiAnalysisRequest, request: Request):
    """
    Generates an AI breaking-change impact summary, risk level, and recommended
    compatibility adapter configuration for the selected service.
    """
    ai_key, ai_provider = _read_ai_headers(request)
    api_name, _, _, old_spec, new_spec = _load_two_specs(payload.api_id, payload.old_version_id, payload.new_version_id)
    changes = compare_specs(old_spec, new_spec)
    return analyze_diff_with_ai(
        api_name=api_name,
        changes=changes,
        old_spec=old_spec,
        new_spec=new_spec,
        ai_api_key=ai_key,
        ai_provider=ai_provider,
    )


@router.post("/generate-contracts")
def generate_service_contracts(payload: AiGenerateContractsRequest, request: Request):
    """
    Autonomously synthesizes and stores v1.0.0 and v2.0.0 OpenAPI contracts
    tailored to the selected service name & prompt.
    """
    ai_key, ai_provider = _read_ai_headers(request)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, description FROM apis WHERE id = ?", (payload.api_id,))
    api_row = cursor.fetchone()
    conn.close()
    if not api_row:
        raise HTTPException(status_code=404, detail=f"API with ID {payload.api_id} not found.")

    v1_spec, v2_spec, engine = generate_ai_contracts_for_service(
        api_name=api_row["name"],
        description=api_row["description"] or "",
        prompt_hint=payload.prompt or "",
        ai_api_key=ai_key,
        ai_provider=ai_provider,
    )

    try:
        v1_id = save_spec_version(payload.api_id, "1.0.0", json.dumps(v1_spec, indent=2))
        v1_saved = {"id": v1_id, "version_tag": "1.0.0"}
    except ValueError:
        v1_saved = {"id": None, "version_tag": "1.0.0", "note": "1.0.0 already existed"}

    try:
        v2_id = save_spec_version(payload.api_id, "2.0.0", json.dumps(v2_spec, indent=2))
        v2_saved = {"id": v2_id, "version_tag": "2.0.0"}
    except ValueError:
        v2_saved = {"id": None, "version_tag": "2.0.0", "note": "2.0.0 already existed"}

    rev = bump_db_revision()
    return {
        "api_id": payload.api_id,
        "engine": engine,
        "v1": v1_saved,
        "v2": v2_saved,
        "revision": rev,
        "snapshot": export_db_snapshot(),
    }


@router.post("/autonomous-pipeline")
def run_autonomous_pipeline(payload: AiAutonomousPipelineRequest, request: Request):
    """
    Full Autonomous End-to-End Pipeline (1-Click):
    1. Diffs v1 vs v2 OpenAPI specs and stores classified breaking changes
    2. Runs AI Migration Analysis & Semantic/LLM mapping inference
    3. Synthesizes AST-safe Python adapter (optionally auto-approved)
    4. Runs Automated Regression Tests and returns full updated snapshot
    """
    ai_key, ai_provider = _read_ai_headers(request)
    api_name, old_ver_id, new_ver_id, old_spec, new_spec = _load_two_specs(payload.api_id)

    detected = compare_specs(old_spec, new_spec)

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM changes WHERE api_id = ? AND old_version_id = ? AND new_version_id = ?",
        (payload.api_id, old_ver_id, new_ver_id),
    )
    for ch in detected:
        cursor.execute(
            """
            INSERT INTO changes (api_id, old_version_id, new_version_id, endpoint, method, change_type, severity, description, details)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.api_id,
                old_ver_id,
                new_ver_id,
                ch["endpoint"],
                ch["method"],
                ch["change_type"],
                ch["severity"],
                ch["description"],
                json.dumps(ch.get("details") or {}),
            ),
        )
    conn.commit()
    conn.close()

    ai_analysis = analyze_diff_with_ai(
        api_name=api_name,
        changes=detected,
        old_spec=old_spec,
        new_spec=new_spec,
        ai_api_key=ai_key,
        ai_provider=ai_provider,
    )
    suggestion = (
        ai_analysis["recommended_adapters"][0]
        if ai_analysis.get("recommended_adapters")
        else suggest_mappings_from_specs(old_spec, new_spec, ai_api_key=ai_key, ai_provider=ai_provider)
    )

    code, explanation = generate_adapter_for_changes(
        old_endpoint=suggestion["old_endpoint"],
        new_endpoint=suggestion["new_endpoint"],
        method=suggestion["method"],
        changes=detected,
        custom_field_mappings=suggestion.get("field_mappings"),
        ai_api_key=ai_key,
        ai_provider=ai_provider,
    )

    status_val = "DRAFT"
    if payload.auto_approve:
        validate_adapter_ast(code)
        status_val = "APPROVED"

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO adapters (api_id, old_endpoint, new_endpoint, method, status, adapter_code, explanation)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            payload.api_id,
            suggestion["old_endpoint"],
            suggestion["new_endpoint"],
            suggestion["method"],
            status_val,
            code,
            explanation,
        ),
    )
    conn.commit()
    adapter_id = cursor.lastrowid
    cursor.execute("SELECT * FROM adapters WHERE id = ?", (adapter_id,))
    adp_row = dict(cursor.fetchone())
    adp_row["created_at"] = str(adp_row["created_at"])
    conn.close()

    test_results = run_comprehensive_tests(api_id=payload.api_id, adapter_id=adapter_id)
    passed = sum(1 for r in test_results if r["status"] == "PASSED")
    rev = bump_db_revision()

    return {
        "api_id": payload.api_id,
        "engine": ai_analysis.get("engine", "Built-in Semantic AI Engine"),
        "breaking_count": ai_analysis["breaking_count"],
        "risk_level": ai_analysis["risk_level"],
        "ai_analysis": ai_analysis,
        "adapter": adp_row,
        "test_summary": {
            "total": len(test_results),
            "passed": passed,
            "failed": len(test_results) - passed,
        },
        "revision": rev,
        "snapshot": export_db_snapshot(),
    }

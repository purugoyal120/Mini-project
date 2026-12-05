import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.database.db import init_db
from backend.app.services.adapter_service import generate_deterministic_adapter

client = TestClient(app)

@pytest.fixture(autouse=True)
def setup_database():
    init_db()


def test_adapter_generation_and_compilation():
    """
    Tests generating adapter code and verifying that it is valid, compilable Python.
    """
    # 1. Register API
    reg = client.post("/api/apis", json={"name": "Adapter Test API", "description": "Test"})
    api_id = reg.json()["id"] if reg.status_code == 201 else client.get("/api/apis").json()[0]["id"]

    # 2. Request Adapter Generation
    gen_payload = {
        "api_id": api_id,
        "old_endpoint": "/users",
        "new_endpoint": "/customers",
        "method": "GET",
    }
    res = client.post("/api/adapters/generate", json=gen_payload)
    assert res.status_code == 201
    data = res.json()

    assert data["status"] == "DRAFT"
    assert data["old_endpoint"] == "/users"
    assert data["new_endpoint"] == "/customers"
    assert "transform_request" in data["adapter_code"]
    assert "transform_response" in data["adapter_code"]

    # 3. Test that the generated code compiles with Python's built-in compile()
    compiled_code = compile(data["adapter_code"], "<string>", "exec")
    assert compiled_code is not None

    # 4. Execute the compiled code in a safe local namespace to verify functions work
    scope = {}
    exec(compiled_code, scope)

    assert "transform_request" in scope
    assert "transform_response" in scope

    # Test request transformation
    new_path, method, headers, qp, body = scope["transform_request"]("/users", "GET")
    assert new_path == "/customers"

    # Test response transformation (The core bridge feature!)
    # New API responds with 'full_name': 'Sugam', old client expects 'name'
    new_api_response = {"id": 1, "full_name": "Sugam"}
    transformed = scope["transform_response"](200, new_api_response)

    assert "name" in transformed
    assert transformed["name"] == "Sugam"
def test_adapter_approval_workflow():
    """
    Tests the Human-in-the-Loop lifecycle:
    Draft -> Approved or Rejected.
    """
    # Get or create an adapter
    adapters_res = client.get("/api/adapters")
    if adapters_res.json():
        adapter_id = adapters_res.json()[0]["id"]
    else:
        api_id = client.get("/api/apis").json()[0]["id"]
        res = client.post("/api/adapters/generate", json={"api_id": api_id, "old_endpoint": "/users", "new_endpoint": "/customers"})
        adapter_id = res.json()["id"]

    appr_res = client.post(f"/api/adapters/{adapter_id}/approve")
    assert appr_res.status_code == 200
    assert appr_res.json()["status"] == "APPROVED"
    rej_res = client.post(f"/api/adapters/{adapter_id}/reject")
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "REJECTED"
def test_adapter_code_manual_edit():
    """
    Tests updating the adapter code manually before deployment.
    """
    adapters_res = client.get("/api/adapters")
    adapter_id = adapters_res.json()[0]["id"]
    custom_code = "# Custom reviewed adapter code\ndef transform_request(p, m): return '/v2/customers', m"
    update_res = client.put(f"/api/adapters/{adapter_id}", json={"adapter_code": custom_code})
    assert update_res.status_code == 200
    assert update_res.json()["adapter_code"] == custom_code
def test_adapter_ast_security_sandbox():
    """Verifies AST security validation rejects unsafe imports, calls, and dunder escapes."""
    adapters_res = client.get("/api/adapters")
    adapter_id = adapters_res.json()[0]["id"]
    unsafe_payloads = [
        "import os\ndef transform_request(p, m): return p, m",
        "def transform_request(p, m): eval('1+1'); return p, m",
        "def transform_request(p, m): return ().__class__.__bases__, m",
    ]
    for bad_code in unsafe_payloads:
        res = client.put(f"/api/adapters/{adapter_id}", json={"adapter_code": bad_code})
        assert res.status_code == 400
        assert "validation failed" in res.json()["detail"].lower()


def test_ai_intelligence_and_semantic_mapping():
    """Verifies AI status, semantic synonym auto-detection (/deliveries -> /shipments), and AI diff analysis."""
    import json

    st = client.get("/api/ai/status")
    assert st.status_code == 200
    assert "engine_name" in st.json()

    reg = client.post("/api/apis", json={"name": "AI Delivery Check Service"})
    api_id = reg.json()["id"] if reg.status_code == 201 else [
        a["id"] for a in client.get("/api/apis").json() if a["name"] == "AI Delivery Check Service"
    ][0]

    v1 = {
        "openapi": "3.0.0",
        "paths": {
            "/deliveries": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "tracking_id": {"type": "string"},
                                            "agent": {"type": "string"},
                                        },
                                    }
                                }
                            },
                        }
                    }
                }
            }
        },
    }
    v2 = {
        "openapi": "3.0.0",
        "paths": {
            "/shipments": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "tracking_no": {"type": "string"},
                                            "courier": {"type": "string"},
                                        },
                                    }
                                }
                            },
                        }
                    }
                }
            }
        },
    }
    client.post(f"/api/apis/{api_id}/versions", json={"version_tag": "1.0.0", "spec_content": json.dumps(v1)})
    client.post(f"/api/apis/{api_id}/versions", json={"version_tag": "2.0.0", "spec_content": json.dumps(v2)})

    sug = client.post("/api/ai/suggest-mapping", json={"api_id": api_id})
    assert sug.status_code == 200
    sdata = sug.json()
    assert sdata["old_endpoint"] == "/deliveries"
    assert sdata["new_endpoint"] == "/shipments"
    assert sdata["confidence_percent"] >= 50
    assert sdata["field_mappings"].get("tracking_no") == "tracking_id"

    ana = client.post("/api/ai/analyze-diff", json={"api_id": api_id})
    assert ana.status_code == 200
    adata = ana.json()
    assert adata["risk_level"] in ("HIGH", "MEDIUM")
    assert adata["breaking_count"] >= 1
    assert len(adata["recommended_adapters"]) >= 1

    client.delete(f"/api/apis/{api_id}")


def test_live_llm_header_and_ast_guard(monkeypatch):
    """Verifies X-AI-Api-Key auto-detection (Gemini) + AST validation on generated LLM code."""
    import backend.app.services.adapter_service as adp_svc

    res_status = client.get("/api/ai/status", headers={"X-AI-Api-Key": "AIzaFakeDemoKey12345"})
    assert res_status.status_code == 200
    assert res_status.json()["llm_configured"] is True
    assert res_status.json()["provider"] == "gemini"

    # Mock LLM HTTP output containing valid Python adapter
    def fake_llm_text(prompt, system_prompt, ai_api_key=None, ai_provider="auto"):
        return (
            "```python\n"
            "def transform_request(path, method, headers=None, query_params=None, body=None):\n"
            "    return '/customers', method, dict(headers or {}), dict(query_params or {}), body\n\n"
            "def transform_response(status_code, response_data):\n"
            "    return response_data\n"
            "```",
            "Google Gemini 2.5 Flash",
        )

    monkeypatch.setattr(adp_svc, "_call_llm_text", fake_llm_text)
    code, exp = adp_svc.generate_adapter_for_changes(
        "/users", "/customers", "GET", [], ai_api_key="AIzaFakeDemoKey12345"
    )
    assert "Google Gemini 2.5 Flash" in exp
    assert "transform_request" in code


def test_autonomous_pipeline_end_to_end():
    """Verifies 1-click AI contract generation + autonomous diff -> synthesize -> approve -> proxy -> tests."""
    reg = client.post("/api/apis", json={"name": "Auto Logistics Service"})
    api_id = reg.json()["id"] if reg.status_code == 201 else [
        a["id"] for a in client.get("/api/apis").json() if a["name"] == "Auto Logistics Service"
    ][0]

    gen = client.post("/api/ai/generate-contracts", json={"api_id": api_id})
    assert gen.status_code == 200
    gdata = gen.json()
    assert gdata["v1"]["version_tag"] == "1.0.0"
    assert gdata["v2"]["version_tag"] == "2.0.0"

    pipe = client.post("/api/ai/autonomous-pipeline", json={"api_id": api_id, "auto_approve": True})
    assert pipe.status_code == 200
    pdata = pipe.json()
    assert pdata["breaking_count"] >= 1
    assert pdata["adapter"]["status"] == "APPROVED"
    assert pdata["test_summary"]["passed"] >= 4
    assert pdata["test_summary"]["failed"] == 0

    # Verify the autonomously created adapter heals the legacy route immediately
    old_ep = pdata["adapter"]["old_endpoint"]
    direct_res = client.get(f"/mock/{api_id}{old_ep}")
    assert direct_res.status_code == 404
    proxy_res = client.get(f"/proxy/{api_id}{old_ep}")
    assert proxy_res.status_code == 200
    assert proxy_res.headers.get("x-apibridge-proxied") == "true"

    client.delete(f"/api/apis/{api_id}")



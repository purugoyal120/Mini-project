"""
Automated Pytest Suite for Module 4: Dynamic Adapter Proxy.
Verifies intercepting legacy calls, applying approved adapters,
routing to the modern endpoint, and translating responses.
"""

import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.database.db import init_db

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_database():
    init_db()


def test_mock_upstream_api_behavior():
    """
    Verifies that calling the removed legacy endpoint fails with 404,
    while the modern endpoint succeeds with 'full_name'.
    """
    # 1. Calling old endpoint directly in v2 fails
    removed_res = client.get("/mock/users")
    assert removed_res.status_code == 404
    assert "removed" in removed_res.json()["detail"].lower()

    # 2. Calling new endpoint directly works
    modern_res = client.get("/mock/customers")
    assert modern_res.status_code == 200
    data = modern_res.json()
    assert data["id"] == 1
    assert data["full_name"] == "Sugam"
    assert "name" not in data  # Proves legacy field 'name' is missing!


def test_dynamic_proxy_end_to_end():
    """
    Core End-to-End Test for the entire APIBridge AI premise:
    1. Register API
    2. Generate and Approve Adapter (/users -> /customers)
    3. Legacy client calls GET /proxy/{api_id}/users
    4. Proxy transforms request to /customers and restores 'name' in response!
    """
    # 1. Setup API
    reg = client.post("/api/apis", json={"name": "Proxy Live Test API", "description": "End to End"})
    api_id = reg.json()["id"] if reg.status_code == 201 else client.get("/api/apis").json()[0]["id"]

    # 2. Generate and Approve Adapter
    gen_res = client.post(
        "/api/adapters/generate",
        json={"api_id": api_id, "old_endpoint": "/users", "new_endpoint": "/customers", "method": "GET"},
    )
    assert gen_res.status_code == 201
    adapter_id = gen_res.json()["id"]

    appr_res = client.post(f"/api/adapters/{adapter_id}/approve")
    assert appr_res.status_code == 200
    assert appr_res.json()["status"] == "APPROVED"

    # 3. Old client calls legacy route through the proxy!
    proxy_res = client.get(f"/proxy/{api_id}/users")
    assert proxy_res.status_code == 200

    # 4. Check that response has the legacy 'name' field restored!
    body = proxy_res.json()
    assert body["id"] == 1
    assert body["full_name"] == "Sugam"
    assert "name" in body
    assert body["name"] == "Sugam"  # ZERO-DOWNTIME SUCCESS!

    # 5. Check proxy diagnostic headers
    assert proxy_res.headers.get("x-apibridge-proxied") == "true"
    assert proxy_res.headers.get("x-apibridge-original-path") == "/users"
    assert proxy_res.headers.get("x-apibridge-target-path") == "/customers"


def test_proxy_pass_through_when_no_adapter():
    """
    When no approved adapter exists, proxy operates in pass-through mode.
    """
    api_id = client.get("/api/apis").json()[0]["id"]
    # Calling /mock/customers through proxy directly
    res = client.get(f"/proxy/{api_id}/customers")
    assert res.status_code == 200
    assert res.headers.get("x-apibridge-proxied") == "false"


def test_bidirectional_post_request_and_response_proxy():
    """
    Tests end-to-end POST request body field translation AND response field restoration
    using the dynamic mock engine on a custom registered service.
    """
    import json

    reg = client.post("/api/apis", json={"name": "Orders Bidirectional API"})
    api_id = reg.json()["id"] if reg.status_code == 201 else [
        a["id"] for a in client.get("/api/apis").json() if a["name"] == "Orders Bidirectional API"
    ][0]

    v1_spec = {
        "openapi": "3.0.0",
        "paths": {
            "/orders": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"product_title": {"type": "string"}},
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"order_name": {"type": "string"}},
                                    }
                                }
                            }
                        }
                    },
                }
            }
        },
    }
    v2_spec = {
        "openapi": "3.0.0",
        "paths": {
            "/purchases": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"item_title": {"type": "string"}},
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"purchase_name": {"type": "string", "example": "Mechanical Keyboard"}},
                                    }
                                }
                            }
                        }
                    },
                }
            }
        },
    }

    v1_res = client.post(f"/api/apis/{api_id}/versions", json={"version_tag": "1.0.0", "spec_content": json.dumps(v1_spec)})
    v2_res = client.post(f"/api/apis/{api_id}/versions", json={"version_tag": "2.0.0", "spec_content": json.dumps(v2_spec)})
    versions = client.get(f"/api/apis/{api_id}/versions").json()
    v1_id = v1_res.json()["id"] if v1_res.status_code == 201 else [v["id"] for v in versions if v["version_tag"] == "1.0.0"][0]
    v2_id = v2_res.json()["id"] if v2_res.status_code == 201 else [v["id"] for v in versions if v["version_tag"] == "2.0.0"][0]

    diff_res = client.post("/api/changes/diff", json={"api_id": api_id, "old_version_id": v1_id, "new_version_id": v2_id})
    assert diff_res.status_code == 200

    gen_res = client.post(
        "/api/adapters/generate",
        json={"api_id": api_id, "old_endpoint": "/orders", "new_endpoint": "/purchases", "method": "POST"},
    )
    assert gen_res.status_code == 201
    adapter_id = gen_res.json()["id"]
    assert client.post(f"/api/adapters/{adapter_id}/approve").status_code == 200

    proxy_res = client.post(f"/proxy/{api_id}/orders", json={"product_title": "Mechanical Keyboard"})
    assert proxy_res.status_code == 200
    data = proxy_res.json()
    # Verified request body translated 'product_title' -> 'item_title' and response restored 'order_name'!
    assert data.get("item_title") == "Mechanical Keyboard"
    assert data.get("order_name") == "Mechanical Keyboard"
    assert proxy_res.headers.get("x-apibridge-target-path") == "/purchases"

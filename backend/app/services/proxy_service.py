"""
APIBridge AI - Dynamic Proxy Engine
Validates adapter AST security, executes adapters inside a restricted namespace,
and forwards requests between legacy clients and upstream services.
"""

import ast
import httpx
from typing import Dict, Any, Tuple, Optional, Callable
from ..database.db import get_db

ALLOWED_IMPORTS = {"typing", "json", "re", "math", "datetime"}
BLOCKED_CALLS = {
    "exec", "eval", "compile", "open", "__import__",
    "globals", "locals", "vars", "dir", "getattr",
    "setattr", "delattr", "input", "breakpoint",
}


def validate_adapter_ast(code: str) -> None:
    """
    Parses adapter source code with Python's AST and blocks unsafe constructs
    (arbitrary imports, file I/O, eval/exec, dunder attribute escapes).
    Raises ValueError if validation fails.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ValueError(f"Syntax error in adapter code (line {e.lineno}): {e.msg}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod not in ALLOWED_IMPORTS:
                    raise ValueError(f"Disallowed import '{alias.name}' in adapter code.")

        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod not in ALLOWED_IMPORTS:
                raise ValueError(f"Disallowed import from '{node.module}' in adapter code.")

        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALLS:
                raise ValueError(f"Disallowed built-in call '{node.func.id}()' in adapter code.")

        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise ValueError(f"Disallowed dunder attribute access '{node.attr}' in adapter code.")


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root_mod = name.split(".")[0]
    if root_mod not in ALLOWED_IMPORTS:
        raise ImportError(f"Import of '{name}' is blocked by APIBridge AST sandbox.")
    return __import__(name, globals, locals, fromlist, level)


def execute_adapter_safely(code: str) -> Dict[str, Any]:
    """
    Validates AST and executes adapter Python code inside a restricted builtins sandbox.
    Returns the populated scope dictionary.
    """
    validate_adapter_ast(code)

    safe_builtins = {
        "__import__": _safe_import,
        "dict": dict,
        "list": list,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "tuple": tuple,
        "set": set,
        "len": len,
        "isinstance": isinstance,
        "enumerate": enumerate,
        "zip": zip,
        "range": range,
        "sorted": sorted,
        "min": min,
        "max": max,
        "sum": sum,
        "any": any,
        "all": all,
        "round": round,
        "abs": abs,
        "Exception": Exception,
        "ValueError": ValueError,
        "KeyError": KeyError,
        "TypeError": TypeError,
    }
    scope: Dict[str, Any] = {"__builtins__": safe_builtins}
    compiled = compile(code, "<adapter>", "exec")
    exec(compiled, scope)
    return scope


def load_adapter_executables(api_id: int, path: str, method: str) -> Optional[Tuple[int, Callable, Callable]]:
    """
    Finds, AST-validates, and executes the approved adapter for the given API, path, and method.
    Returns (adapter_id, transform_request_fn, transform_response_fn) or None if no active adapter.
    """
    normalized_path = "/" + path.strip("/")
    method = method.upper()

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT id, adapter_code, old_endpoint, new_endpoint, method, status
        FROM adapters
        WHERE api_id = ? AND status IN ('APPROVED', 'ACTIVE')
        ORDER BY id DESC
        """,
        (api_id,),
    )
    rows = cursor.fetchall()
    conn.close()

    for row in rows:
        adapter_old_ep = "/" + row["old_endpoint"].strip("/")
        if adapter_old_ep == normalized_path:
            code = row["adapter_code"]
            try:
                scope = execute_adapter_safely(code)
                req_fn = scope.get("transform_request")
                res_fn = scope.get("transform_response")

                if req_fn and res_fn:
                    return row["id"], req_fn, res_fn
            except Exception as e:
                print(f"[ProxyService] Error compiling/validating adapter {row['id']}: {e}")

    return None


async def execute_upstream_request(
    target_url: str,
    method: str,
    headers: Dict[str, str],
    query_params: Dict[str, Any],
    body: Optional[Any] = None,
    app_instance: Optional[Any] = None,
) -> Tuple[int, Any, Dict[str, str]]:
    """
    Forwards the transformed request to the target destination.
    Uses in-process ASGITransport if app_instance is available, avoiding network/port lockups.
    """
    forward_headers = {
        k: v for k, v in headers.items()
        if k.lower() not in ("host", "content-length", "transfer-encoding", "connection")
    }

    client_kwargs = {"timeout": 10.0}
    if app_instance is not None:
        client_kwargs["transport"] = httpx.ASGITransport(app=app_instance)

    async with httpx.AsyncClient(**client_kwargs) as client:
        req_kwargs: Dict[str, Any] = {
            "method": method,
            "url": target_url,
            "headers": forward_headers,
            "params": query_params,
        }
        if body is not None and method in ("POST", "PUT", "PATCH"):
            req_kwargs["json"] = body

        resp = await client.request(**req_kwargs)

        try:
            resp_data = resp.json()
        except Exception:
            resp_data = resp.text

        return resp.status_code, resp_data, dict(resp.headers)

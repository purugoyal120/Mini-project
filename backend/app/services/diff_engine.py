"""
APIBridge AI - Breaking Change Detection Engine
Compares two OpenAPI / Swagger specifications and categorizes changes
into BREAKING, NON_BREAKING, or COSMETIC with plain English explanations.

Supports:
- Endpoint renames, removals, additions
- HTTP method removals
- Query/header parameter changes
- OpenAPI $ref schema resolution (#/components/schemas/... & #/definitions/...)
- Request body schema diffing (POST/PUT/PATCH payloads)
- Response schema field renames, removals, additions, and type changes
"""

from typing import Dict, Any, List, Tuple, Optional, Set
import difflib


class ChangeSeverity:
    BREAKING = "BREAKING"
    NON_BREAKING = "NON_BREAKING"
    COSMETIC = "COSMETIC"


class ChangeType:
    ENDPOINT_REMOVED = "ENDPOINT_REMOVED"
    ENDPOINT_RENAMED = "ENDPOINT_RENAMED"
    ENDPOINT_ADDED = "ENDPOINT_ADDED"
    METHOD_REMOVED = "METHOD_REMOVED"
    PARAM_REMOVED = "PARAM_REMOVED"
    PARAM_ADDED_REQUIRED = "PARAM_ADDED_REQUIRED"
    PARAM_TYPE_CHANGED = "PARAM_TYPE_CHANGED"
    FIELD_REMOVED = "FIELD_REMOVED"
    FIELD_RENAMED = "FIELD_RENAMED"
    FIELD_TYPE_CHANGED = "FIELD_TYPE_CHANGED"
    FIELD_ADDED = "FIELD_ADDED"
    DOC_UPDATED = "DOC_UPDATED"


def resolve_schema_ref(
    schema: Any,
    root_spec: Optional[Dict[str, Any]] = None,
    visited: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """
    Resolves local JSON Pointer $ref references inside an OpenAPI/Swagger spec
    (e.g. '#/components/schemas/User' or '#/definitions/User').
    """
    if not isinstance(schema, dict):
        return {}

    ref = schema.get("$ref")
    if not ref or not isinstance(ref, str) or not root_spec:
        return schema

    visited = visited or set()
    if ref in visited or not ref.startswith("#/"):
        return schema

    visited.add(ref)
    target: Any = root_spec
    for part in ref[2:].split("/"):
        unescaped = part.replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict) and unescaped in target:
            target = target[unescaped]
        else:
            return schema

    if isinstance(target, dict):
        return resolve_schema_ref(target, root_spec, visited)
    return schema


def extract_schema_properties(
    schema: Dict[str, Any],
    root_spec: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Extracts property definitions from an OpenAPI schema object,
    resolving $ref pointers, direct objects, and array items.
    """
    resolved = resolve_schema_ref(schema, root_spec)
    if not isinstance(resolved, dict):
        return {}

    # Support basic allOf composition
    if "allOf" in resolved and isinstance(resolved["allOf"], list):
        merged: Dict[str, Any] = {}
        for sub in resolved["allOf"]:
            merged.update(extract_schema_properties(sub, root_spec))
        if merged:
            return merged

    # Direct properties
    if "properties" in resolved and isinstance(resolved["properties"], dict):
        return {
            k: resolve_schema_ref(v, root_spec) if isinstance(v, dict) else v
            for k, v in resolved["properties"].items()
        }

    # Array items schema
    if resolved.get("type") == "array" and "items" in resolved and isinstance(resolved["items"], dict):
        return extract_schema_properties(resolved["items"], root_spec)

    return {}


def get_response_schema(
    operation: Dict[str, Any],
    root_spec: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Safely retrieves the primary 200/201 response schema (with $ref resolution) and required fields list.
    """
    responses = operation.get("responses", {})
    success_resp = responses.get("200") or responses.get("201") or responses.get(200) or responses.get(201)

    if not isinstance(success_resp, dict):
        return {}, []

    success_resp = resolve_schema_ref(success_resp, root_spec)

    # OpenAPI 3.0: responses -> 200 -> content -> application/json -> schema
    content = success_resp.get("content", {})
    json_content = content.get("application/json", {})
    raw_schema = json_content.get("schema", {})

    # Swagger 2.0 fallback: responses -> 200 -> schema
    if not raw_schema and "schema" in success_resp:
        raw_schema = success_resp.get("schema", {})

    schema = resolve_schema_ref(raw_schema, root_spec)
    required_fields = schema.get("required", []) if isinstance(schema, dict) else []
    return schema, required_fields


def get_request_body_schema(
    operation: Dict[str, Any],
    root_spec: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Safely retrieves requestBody JSON schema (OpenAPI 3.0) or body parameter schema (Swagger 2.0).
    """
    req_body = operation.get("requestBody")
    if isinstance(req_body, dict):
        req_body = resolve_schema_ref(req_body, root_spec)
        content = req_body.get("content", {})
        json_content = content.get("application/json", {})
        schema = resolve_schema_ref(json_content.get("schema", {}), root_spec)
        required_fields = schema.get("required", []) if isinstance(schema, dict) else []
        return schema, required_fields

    # Swagger 2.0 body param fallback
    for param in operation.get("parameters", []):
        if isinstance(param, dict) and param.get("in") == "body":
            schema = resolve_schema_ref(param.get("schema", {}), root_spec)
            required_fields = schema.get("required", []) if isinstance(schema, dict) else []
            return schema, required_fields

    return {}, []


_SYNONYM_GROUPS = [
    {"user", "users", "customer", "customers", "client", "clients", "member", "members", "profile", "profiles"},
    {"product", "products", "item", "items", "goods", "catalog", "listing", "listings"},
    {"order", "orders", "delivery", "deliveries", "shipment", "shipments", "parcel", "parcels", "booking", "bookings"},
    {"account", "accounts", "wallet", "wallets", "acc", "balance", "balances"},
    {"name", "full_name", "fullname", "title", "holder", "client_name", "username"},
    {"id", "uid", "acc_no", "wallet_id", "item_id", "tracking_id", "tracking_no", "order_id"},
    {"email", "mail", "email_address", "contact"},
    {"driver", "agent", "courier", "rider"},
    {"price", "cost", "amount", "total", "fee"},
]


def semantic_similarity(name1: str, name2: str) -> float:
    """
    Computes a semantic + lexical similarity score in [0.0, 1.0] between two
    API route or schema field names using domain synonyms, token overlap, and sequence matching.
    """
    n1 = name1.strip("/").lower()
    n2 = name2.strip("/").lower()
    if not n1 or not n2:
        return 0.0
    if n1 == n2:
        return 1.0
    if n1 in n2 or n2 in n1:
        return 0.85

    tokens1 = {t for t in n1.replace("-", "_").replace("/", "_").split("_") if t}
    tokens2 = {t for t in n2.replace("-", "_").replace("/", "_").split("_") if t}

    for group in _SYNONYM_GROUPS:
        if (n1 in group and n2 in group) or (tokens1 & group and tokens2 & group):
            return 0.82

    if tokens1 and tokens2:
        jaccard = len(tokens1 & tokens2) / len(tokens1 | tokens2)
        if jaccard >= 0.4:
            return max(0.75, jaccard)

    return round(difflib.SequenceMatcher(None, n1, n2).ratio(), 3)


def are_names_similar(name1: str, name2: str) -> bool:
    """
    Semantic + lexical heuristic check if two names are likely renames of each other
    (e.g., 'name' and 'full_name', '/users' and '/customers', or '/deliveries' and '/shipments').
    """
    return semantic_similarity(name1, name2) >= 0.5


def _match_renamed_fields(
    old_props: Dict[str, Any],
    new_props: Dict[str, Any],
    removed_props: List[str],
    added_props: List[str],
) -> Dict[str, str]:
    """
    Matches renamed properties using name similarity first, then 1-to-1 / same-type ordered pairing.
    Handles single renames (name -> full_name) and same-type multi-field migrations (acc_no -> wallet_id, holder -> client_name).
    """
    matched: Dict[str, str] = {}

    # Pass 1: Name similarity
    for rem_f in list(removed_props):
        for add_f in list(added_props):
            if are_names_similar(rem_f, add_f):
                matched[rem_f] = add_f
                removed_props.remove(rem_f)
                added_props.remove(add_f)
                break

    # Pass 2: 1-to-1 single replacement fallback
    if len(removed_props) == 1 and len(added_props) == 1:
        rem_f = removed_props.pop(0)
        add_f = added_props.pop(0)
        matched[rem_f] = add_f
        return matched

    # Pass 3: Same-type pairing when counts match equally (e.g., 2 fields replaced by 2 compatible-type fields)
    if removed_props and len(removed_props) == len(added_props):
        for rem_f in list(removed_props):
            rem_type = (old_props.get(rem_f) or {}).get("type", "string")
            same_type_candidates = [
                add_f for add_f in added_props
                if (new_props.get(add_f) or {}).get("type", "string") == rem_type
            ]
            if len(same_type_candidates) == 1 or same_type_candidates:
                add_f = same_type_candidates[0]
                matched[rem_f] = add_f
                removed_props.remove(rem_f)
                added_props.remove(add_f)

    return matched


def _diff_property_maps(
    old_props: Dict[str, Any],
    new_props: Dict[str, Any],
    new_required: List[str],
    old_path_key: str,
    new_path_key: str,
    method_upper: str,
    location: str = "response",
) -> List[Dict[str, Any]]:
    """
    Compares two schema property dictionaries (either 'response' or 'request' body)
    and emits classified breaking/non-breaking change items.
    """
    changes: List[Dict[str, Any]] = []
    if not old_props and not new_props:
        return changes

    removed_props = [p for p in old_props if p not in new_props]
    added_props = [p for p in new_props if p not in old_props]
    matched_renames = _match_renamed_fields(old_props, new_props, removed_props, added_props)
    label = "Response field" if location == "response" else "Request body field"

    for old_f, new_f in matched_renames.items():
        old_t = (old_props.get(old_f) or {}).get("type")
        new_t = (new_props.get(new_f) or {}).get("type")
        changes.append({
            "endpoint": old_path_key,
            "method": method_upper,
            "change_type": ChangeType.FIELD_RENAMED,
            "severity": ChangeSeverity.BREAKING,
            "description": (
                f"{label} '{old_f}' was renamed to '{new_f}'. "
                f"Downstream clients relying on '{old_f}' will fail without schema translation."
            ),
            "details": {
                "old_field": old_f,
                "new_field": new_f,
                "old_endpoint": old_path_key,
                "new_endpoint": new_path_key,
                "location": location,
                "old_type": old_t,
                "new_type": new_t,
            },
        })

    for rem_f in removed_props:
        changes.append({
            "endpoint": old_path_key,
            "method": method_upper,
            "change_type": ChangeType.FIELD_REMOVED,
            "severity": ChangeSeverity.BREAKING if location == "response" else ChangeSeverity.NON_BREAKING,
            "description": f"{label} '{rem_f}' was removed from {method_upper} {location}.",
            "details": {"field": rem_f, "location": location, "old_endpoint": old_path_key, "new_endpoint": new_path_key},
        })

    for add_f in added_props:
        is_req = location == "request" and add_f in (new_required or [])
        changes.append({
            "endpoint": old_path_key,
            "method": method_upper,
            "change_type": ChangeType.PARAM_ADDED_REQUIRED if is_req else ChangeType.FIELD_ADDED,
            "severity": ChangeSeverity.BREAKING if is_req else ChangeSeverity.NON_BREAKING,
            "description": (
                f"New required {label.lower()} '{add_f}' added to {method_upper} {new_path_key}."
                if is_req
                else f"New {label.lower()} '{add_f}' was added to {method_upper} {location}."
            ),
            "details": {"field": add_f, "required": is_req, "location": location},
        })

    for common_f in old_props:
        if common_f in new_props:
            old_t = (old_props[common_f] or {}).get("type")
            new_t = (new_props[common_f] or {}).get("type")
            if old_t and new_t and old_t != new_t:
                changes.append({
                    "endpoint": old_path_key,
                    "method": method_upper,
                    "change_type": ChangeType.FIELD_TYPE_CHANGED,
                    "severity": ChangeSeverity.BREAKING,
                    "description": f"{label} '{common_f}' type changed from '{old_t}' to '{new_t}'.",
                    "details": {
                        "field": common_f,
                        "old_type": old_t,
                        "new_type": new_t,
                        "location": location,
                        "old_endpoint": old_path_key,
                        "new_endpoint": new_path_key,
                    },
                })

    return changes


def compare_specs(old_spec: Dict[str, Any], new_spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Main diffing function.
    Compares two OpenAPI contracts and returns a list of detected changes.
    """
    detected_changes: List[Dict[str, Any]] = []

    old_paths: Dict[str, Any] = old_spec.get("paths", {})
    new_paths: Dict[str, Any] = new_spec.get("paths", {})
    http_methods = ["get", "post", "put", "delete", "patch"]

    removed_endpoints: List[str] = [p for p in old_paths if p not in new_paths]
    added_endpoints: List[str] = [p for p in new_paths if p not in old_paths]
    matched_renames: Dict[str, str] = {}

    for rem in list(removed_endpoints):
        for add in list(added_endpoints):
            rem_methods = [m for m in http_methods if m in old_paths[rem]]
            add_methods = [m for m in http_methods if m in new_paths[add]]
            common_methods = set(rem_methods).intersection(set(add_methods))

            if common_methods:
                if are_names_similar(rem, add) or (len(removed_endpoints) == 1 and len(added_endpoints) == 1):
                    matched_renames[rem] = add
                    removed_endpoints.remove(rem)
                    added_endpoints.remove(add)
                    break

    for old_ep, new_ep in matched_renames.items():
        detected_changes.append({
            "endpoint": old_ep,
            "method": "ANY",
            "change_type": ChangeType.ENDPOINT_RENAMED,
            "severity": ChangeSeverity.BREAKING,
            "description": f"Endpoint '{old_ep}' was renamed to '{new_ep}'. Existing client requests to '{old_ep}' will fail with 404.",
            "details": {"old_endpoint": old_ep, "new_endpoint": new_ep},
        })

    for rem_ep in removed_endpoints:
        detected_changes.append({
            "endpoint": rem_ep,
            "method": "ALL",
            "change_type": ChangeType.ENDPOINT_REMOVED,
            "severity": ChangeSeverity.BREAKING,
            "description": f"Endpoint '{rem_ep}' was deleted. Downstream applications relying on this route will break.",
            "details": {"removed_endpoint": rem_ep},
        })

    for add_ep in added_endpoints:
        detected_changes.append({
            "endpoint": add_ep,
            "method": "ALL",
            "change_type": ChangeType.ENDPOINT_ADDED,
            "severity": ChangeSeverity.NON_BREAKING,
            "description": f"New endpoint '{add_ep}' was added. Backward compatibility is maintained.",
            "details": {"added_endpoint": add_ep},
        })

    pairs_to_check: List[Tuple[str, str]] = [(p, p) for p in old_paths if p in new_paths]
    for old_ep, new_ep in matched_renames.items():
        pairs_to_check.append((old_ep, new_ep))

    for old_path_key, new_path_key in pairs_to_check:
        old_path_item = old_paths[old_path_key]
        new_path_item = new_paths[new_path_key]

        for method in http_methods:
            if method in old_path_item and method not in new_path_item:
                detected_changes.append({
                    "endpoint": old_path_key,
                    "method": method.upper(),
                    "change_type": ChangeType.METHOD_REMOVED,
                    "severity": ChangeSeverity.BREAKING,
                    "description": f"HTTP method '{method.upper()}' was removed from endpoint '{old_path_key}'.",
                    "details": {"method": method.upper()},
                })
                continue

            if method in old_path_item and method in new_path_item:
                old_op = old_path_item[method]
                new_op = new_path_item[method]
                method_upper = method.upper()

                # 1. Summary / Documentation (Cosmetic)
                old_summary = old_op.get("summary", "")
                new_summary = new_op.get("summary", "")
                if old_summary and new_summary and old_summary != new_summary:
                    detected_changes.append({
                        "endpoint": old_path_key,
                        "method": method_upper,
                        "change_type": ChangeType.DOC_UPDATED,
                        "severity": ChangeSeverity.COSMETIC,
                        "description": f"Summary updated from '{old_summary}' to '{new_summary}'. Contract logic is unchanged.",
                        "details": {"old_summary": old_summary, "new_summary": new_summary},
                    })

                # 2. Query / Header Parameters
                old_params = {
                    p.get("name"): p for p in old_op.get("parameters", [])
                    if isinstance(p, dict) and p.get("in") != "body"
                }
                new_params = {
                    p.get("name"): p for p in new_op.get("parameters", [])
                    if isinstance(p, dict) and p.get("in") != "body"
                }

                for p_name, p_def in old_params.items():
                    if p_name not in new_params:
                        is_req = p_def.get("required", False)
                        detected_changes.append({
                            "endpoint": old_path_key,
                            "method": method_upper,
                            "change_type": ChangeType.PARAM_REMOVED,
                            "severity": ChangeSeverity.BREAKING if is_req else ChangeSeverity.NON_BREAKING,
                            "description": f"Parameter '{p_name}' was removed from {method_upper} {old_path_key}.",
                            "details": {"param_name": p_name, "required": is_req},
                        })
                    else:
                        old_type = p_def.get("schema", {}).get("type") or p_def.get("type")
                        new_type = new_params[p_name].get("schema", {}).get("type") or new_params[p_name].get("type")
                        if old_type and new_type and old_type != new_type:
                            detected_changes.append({
                                "endpoint": old_path_key,
                                "method": method_upper,
                                "change_type": ChangeType.PARAM_TYPE_CHANGED,
                                "severity": ChangeSeverity.BREAKING,
                                "description": f"Parameter '{p_name}' data type changed from '{old_type}' to '{new_type}'.",
                                "details": {"param_name": p_name, "old_type": old_type, "new_type": new_type},
                            })

                for p_name, p_def in new_params.items():
                    if p_name not in old_params and p_def.get("required", False):
                        detected_changes.append({
                            "endpoint": old_path_key,
                            "method": method_upper,
                            "change_type": ChangeType.PARAM_ADDED_REQUIRED,
                            "severity": ChangeSeverity.BREAKING,
                            "description": f"New required parameter '{p_name}' was added to {method_upper} {new_path_key}. Existing requests missing this parameter will be rejected.",
                            "details": {"param_name": p_name, "required": True},
                        })

                # 3. Request Body Schema Properties (POST / PUT / PATCH)
                old_req_schema, _ = get_request_body_schema(old_op, old_spec)
                new_req_schema, new_req_required = get_request_body_schema(new_op, new_spec)
                old_req_props = extract_schema_properties(old_req_schema, old_spec)
                new_req_props = extract_schema_properties(new_req_schema, new_spec)
                detected_changes.extend(
                    _diff_property_maps(
                        old_req_props, new_req_props, new_req_required,
                        old_path_key, new_path_key, method_upper, location="request",
                    )
                )

                # 4. Response Schema Properties
                old_schema, _ = get_response_schema(old_op, old_spec)
                new_schema, new_resp_required = get_response_schema(new_op, new_spec)
                old_props = extract_schema_properties(old_schema, old_spec)
                new_props = extract_schema_properties(new_schema, new_spec)
                detected_changes.extend(
                    _diff_property_maps(
                        old_props, new_props, new_resp_required,
                        old_path_key, new_path_key, method_upper, location="response",
                    )
                )

    return detected_changes

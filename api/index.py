"""
Vercel Python Serverless Entrypoint.
Includes lightweight ASGI middleware that restores the original path from
`__route` query parameter when Vercel rewrites `/api/*`, `/proxy/*`, `/mock/*`,
`/health`, and `/docs` to `/api/index`.
"""

from pathlib import Path
from urllib.parse import parse_qsl, urlencode
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.main import app as fastapi_app  # noqa: E402
from backend.app.database.db import init_db  # noqa: E402

# Ensure schema initialization on serverless cold start
init_db()


class VercelPathRestoreMiddleware:
    """Restores original request path passed via `__route` rewrite param."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            raw_qs = scope.get("query_string", b"").decode("utf-8", errors="ignore")
            if raw_qs:
                pairs = parse_qsl(raw_qs, keep_blank_values=True)
                route_val = None
                filtered = []
                for k, v in pairs:
                    if k == "__route" and route_val is None:
                        route_val = v
                    else:
                        filtered.append((k, v))

                if route_val is not None:
                    scope = dict(scope)
                    clean_path = route_val if route_val.startswith("/") else f"/{route_val}"
                    scope["path"] = clean_path
                    scope["raw_path"] = clean_path.encode("utf-8")
                    scope["query_string"] = urlencode(filtered).encode("utf-8")

        await self.asgi_app(scope, receive, send)


app = VercelPathRestoreMiddleware(fastapi_app)

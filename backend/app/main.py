"""
APIBridge AI - Main FastAPI Application
Entry point for the backend server.
"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from contextlib import asynccontextmanager
from pathlib import Path

from .database.db import init_db, get_db_revision, bump_db_revision, DEFAULT_SEED_REVISION
from .routes import apis, changes, adapters, proxy, tests_runner, ai


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifecycle event handler: runs on server startup and shutdown.
    Ensures SQLite tables are initialized before handling requests.
    """
    print("[APIBridge AI] Initializing database tables...")
    init_db()
    # Auto-seed sample services ONLY if database is brand-new/clean seed state
    from .database.db import get_db
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) AS cnt FROM apis")
    if c.fetchone()["cnt"] == 0 and get_db_revision() == DEFAULT_SEED_REVISION:
        print("[APIBridge AI] Empty database detected. Auto-seeding 3 sample services...")
        conn.close()
        from .routes.apis import seed_database
        try:
            seed_database()
            print("[APIBridge AI] Sample services ready!")
        except Exception as e:
            print("[APIBridge AI] Auto-seed note:", e)
    else:
        conn.close()
    print("[APIBridge AI] Database ready!")
    yield
    print("[APIBridge AI] Server shutting down.")


app = FastAPI(
    title="APIBridge AI Backend",
    description="Autonomous Breaking-Change Detection & Dynamic Adapter Proxy Generator",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def revision_sync_middleware(request: Request, call_next):
    """
    Ensures multi-container serverless deployments (e.g. Vercel) stay consistent.
    Clients send X-APIBridge-Revision; if a cold or stale container has a different
    SQLite revision, it replies 409 RESYNC_REQUIRED so the client syncs it via
    /api/state/import before retrying.
    """
    path = request.url.path
    is_tracked = path.startswith("/api/") or path.startswith("/proxy/") or path.startswith("/mock/")
    if not is_tracked:
        return await call_next(request)

    skip_check = path.startswith("/api/state/") or path in ("/api/database/reset", "/api/database/seed")
    req_rev = request.headers.get("x-apibridge-revision")
    if req_rev and not skip_check:
        current_rev = get_db_revision()
        if req_rev != current_rev:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": "Instance resync required",
                    "code": "RESYNC_REQUIRED",
                    "instance_revision": current_rev,
                    "expected_revision": req_rev,
                },
            )

    response = await call_next(request)

    if (
        path.startswith("/api/")
        and not path.startswith("/api/state/")
        and not path.startswith("/api/database/")
        and path not in ("/api/ai/status", "/api/ai/test-connection", "/api/ai/suggest-mapping", "/api/ai/analyze-diff", "/api/ai/generate-contracts", "/api/ai/autonomous-pipeline")
        and request.method in ("POST", "PUT", "DELETE", "PATCH")
        and response.status_code < 400
    ):
        rev = bump_db_revision()
    else:
        rev = get_db_revision()

    response.headers["X-APIBridge-Revision"] = rev
    response.headers["Cache-Control"] = "no-store"
    return response


# Enable CORS (Cross-Origin Resource Sharing) outermost so even 409 resync responses include headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# Mount Routes
app.include_router(apis.router)
app.include_router(changes.router)
app.include_router(adapters.router)
app.include_router(proxy.router)
app.include_router(tests_runner.router)
app.include_router(ai.router)


# Frontend Dist Path
FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


@app.get("/")
def root():
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {
        "project": "APIBridge AI",
        "description": "Autonomous Breaking-Change Detection & Dynamic Adapter Proxy Generator",
        "version": "1.0.0",
        "docs_url": "/docs",
        "health_check": "/health",
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "APIBridge AI Core",
        "database": "SQLite (Connected)",
    }


# Mount Built React Frontend Static Assets if dist exists
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")

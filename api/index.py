"""
Vercel Python Serverless Entrypoint.
Exposes the FastAPI ASGI app for `/api`, `/proxy`, `/mock`, `/docs`, and `/health` routes.
"""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.main import app  # noqa: E402, F401
from backend.app.database.db import init_db  # noqa: E402

# Ensure schema initialization on serverless cold start even before lifespan hook
init_db()

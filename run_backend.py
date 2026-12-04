"""
APIBridge AI - Quick Server Launcher
Automatically ensures execution inside the project's Python 3.12 virtual environment (venv)
even if launched with bare `python run_backend.py` on Windows.

Command:
    python run_backend.py
or
    .\\venv\\Scripts\\python.exe run_backend.py
"""

import os
import sys
import subprocess
from pathlib import Path


def _ensure_venv():
    project_root = Path(__file__).resolve().parent
    venv_python = project_root / "venv" / "Scripts" / "python.exe"
    if not venv_python.exists():
        venv_python = project_root / "venv" / "bin" / "python"

    if venv_python.exists():
        try:
            current_exe = Path(sys.executable).resolve()
            target_exe = venv_python.resolve()
            if current_exe != target_exe:
                print(f"[APIBridge AI] Switching to project virtualenv: {target_exe}")
                result = subprocess.run([str(target_exe), str(Path(__file__).resolve()), *sys.argv[1:]])
                sys.exit(result.returncode)
        except Exception as e:
            print(f"[APIBridge AI] Virtualenv check warning: {e}")


if __name__ == "__main__":
    _ensure_venv()
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "127.0.0.1")

    app_dir = str(Path(__file__).resolve().parent / "backend" / "app")
    print("=" * 60)
    print(f"  Starting APIBridge AI Backend on http://{host}:{port}")
    print(f"  Swagger Interactive Docs: http://{host}:{port}/docs")
    print("=" * 60)
    uvicorn.run(
        "backend.app.main:app",
        host=host,
        port=port,
        reload=True,
        reload_dirs=[app_dir],
    )

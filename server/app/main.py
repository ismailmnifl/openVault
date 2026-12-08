from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager

import psutil
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.database import db
from app.routers import ai_system, library, organize, sync, vault, watch
from app.security import is_loopback, verify_api_key


def _configure_logging() -> None:
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = open(settings.log_file, "a", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(settings.log_file, "a", encoding="utf-8")

    handlers: list[logging.Handler] = [
        logging.FileHandler(settings.log_file, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


_configure_logging()
logger = logging.getLogger("openvault")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.ensure_directories()
    db.init_schema()
    logger.info("openVault server started on %s:%s", settings.host, settings.port)
    yield
    logger.info("openVault server shutting down")


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        f"http://localhost:{settings.port}",
        f"http://127.0.0.1:{settings.port}",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


PUBLIC_PREFIXES = ("/api/health", "/api/share/public", "/assets", "/favicon.ico")


@app.middleware("http")
async def api_key_and_privacy_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and not any(path.startswith(p) for p in PUBLIC_PREFIXES):
        try:
            verify_api_key(request)
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    response = await call_next(request)
    if path.startswith("/api"):
        response.headers["Cache-Control"] = "private, no-store"
    return response


app.include_router(library.router)
app.include_router(vault.router)
app.include_router(organize.router)
app.include_router(watch.router)
app.include_router(sync.router)
app.include_router(ai_system.router)


@app.get("/api/health")
def health_check():
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(settings.data_dir))
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.version,
        "db_path": str(settings.db_path),
        "ffmpeg_available": settings.ffmpeg_path is not None,
        "ffprobe_available": settings.ffprobe_path is not None,
        "memory_percent": mem.percent,
        "disk_free_gb": round(disk.free / (1024**3), 2),
    }


@app.get("/api/system/api-key")
def get_local_api_key(request: Request):
    if not is_loopback(request):
        raise HTTPException(status_code=403, detail="Only accessible from localhost.")
    return {"api_key": settings.api_key}


static_index = settings.static_dir / "index.html"
assets_dir = settings.static_dir / "assets"
if assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found.")
    candidate = settings.static_dir / full_path
    if full_path and candidate.is_file():
        return FileResponse(candidate)
    if static_index.exists():
        return FileResponse(static_index)
    return JSONResponse(
        {
            "app": settings.app_name,
            "version": settings.version,
            "message": "Server is running. Web dashboard is not built yet.",
            "health": "/api/health",
        }
    )


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
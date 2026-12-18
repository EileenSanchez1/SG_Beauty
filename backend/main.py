import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    env_file = Path(__file__).parent / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from app.db import Base, engine, SessionLocal
from app.api import router
from app import models, seed
from app.migrate import run_migrations

BASE = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIST = os.path.join(os.path.dirname(BASE), "frontend", "dist")


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    run_migrations()
    with SessionLocal() as db:
        seed.run(db)
    yield


app = FastAPI(title="Sistema de Gestión – Distribuidora de Belleza", lifespan=lifespan)

# La interfaz se sirve desde este mismo servidor; CORS solo hace falta si la alojas en otro dominio.
origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if origins:
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])


@app.get("/healthz")
def healthz():
    return {"ok": True}


app.include_router(router)

# Fotos antiguas guardadas en disco (las nuevas van en la base de datos)
uploads_dir = os.path.join(BASE, "static", "uploads")
os.makedirs(uploads_dir, exist_ok=True)
app.mount("/static/uploads", StaticFiles(directory=uploads_dir), name="uploads")

# Interfaz React compilada
if os.path.isdir(FRONTEND_DIST):
    DIST = Path(FRONTEND_DIST).resolve()
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Ruta no encontrada")
        f = (DIST / full_path).resolve()
        if full_path and f.is_file() and f.is_relative_to(DIST):
            return FileResponse(f)  # logo y demás archivos públicos
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
else:
    @app.get("/")
    def root():
        return {
            "message": "Belleza POS API",
            "docs": "/docs",
            "note": "Construye el frontend (cd frontend && npm i && npm run build) para servir la UI"
        }

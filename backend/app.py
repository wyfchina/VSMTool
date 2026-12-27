"""FastAPI 应用入口（挂载 API 与构建后的 React 静态前端）。"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import FRONTEND_DIST_DIR
from backend.db import get_session_factory, init_db
from backend.routes import router
from backend.seed import ensure_seed_data


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with get_session_factory()() as db:
        ensure_seed_data(db)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="CHAGE and ASKA",
        description="本地 Web 价值流图（VSM）分析、山积图与多方案对比平台",
        version="1.0.0",
        lifespan=lifespan,
    )

    cors_raw = os.environ.get("VSMTOOL_CORS_ORIGINS", "").strip()
    if cors_raw:
        origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
        if origins:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=origins,
                allow_credentials=False,
                allow_methods=["*"],
                allow_headers=["*"],
            )

    app.include_router(router)

    if FRONTEND_DIST_DIR.exists():
        root = FRONTEND_DIST_DIR.resolve()
        assets_dir = root / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path:
                candidate = (root / full_path).resolve()
                if not candidate.is_relative_to(root):
                    raise HTTPException(status_code=404, detail="Not Found")
                if candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(root / "index.html")

    return app


app = create_app()

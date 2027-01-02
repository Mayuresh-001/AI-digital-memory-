import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse

from .database import init_db, seed_demo_data
from .db_sqlalchemy import get_masked_database_info, init_sqlalchemy_schema
from .auth import get_google_client_id
from .memory_engine import get_ocr_capabilities
from .audio_service import get_audio_capabilities
from .ml_engine import ml_engine
from .routes.auth_routes import router as auth_router
from .routes.subject_routes import router as subject_router
from .routes.session_routes import router as session_router
from .routes.quiz_routes import router as quiz_router
from .routes.planner_routes import router as planner_router
from .routes.ml_routes import router as ml_router
from .routes.analytics_routes import router as analytics_router
from .routes.memory_engine_routes import router as memory_engine_router
from .routes.audio_routes import router as audio_router
from .routes.topic_intelligence_routes import router as topic_intelligence_router

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATIC_DIR = os.path.join(ROOT_DIR, "static")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: safely ensure schema & seed demo only if absent (never drops/resets data)
    init_db()
    init_sqlalchemy_schema()
    seed_demo_data()
    # Ensure ML models are trained
    if not ml_engine.is_trained:
        ml_engine.train_models()
    print("AI Digital Memory for Students backend initialized successfully.")
    yield

app = FastAPI(
    title="AI Digital Memory for Students",
    description="Machine Learning Based Personalized Revision System with Ebbinghaus Spaced Repetition",
    version="2.0.0",
    lifespan=lifespan
)

# Configurable CORS origins for separate frontend/backend hosting (GitHub Pages + FastAPI)
_raw_cors = os.environ.get(
    "CORS_ORIGINS",
    "http://127.0.0.1:8000,http://localhost:8000,https://mayuresh-001.github.io,https://mayureshpolke36-sketch.github.io"
)
ALLOWED_ORIGINS = [o.strip() for o in _raw_cors.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "status": "error",
            "detail": "Invalid request payload. Please check the submitted fields.",
            "errors": [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()],
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={
            "status": "error",
            "detail": "An internal server error occurred. Please try again.",
        },
    )


@app.get("/api/health")
def health_check():
    """Safe deployment & capability diagnostics (never exposes secrets or keys)."""
    return {
        "status": "ok",
        "version": "2.0.0",
        "database": get_masked_database_info(),
        "auth": {
            "jwt_enabled": True,
            "google_oauth_configured": bool(get_google_client_id()),
        },
        "ai": {
            "gemini_configured": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        },
        "ocr": get_ocr_capabilities(),
        "audio": get_audio_capabilities(),
    }

# Include API routers
app.include_router(auth_router)
app.include_router(subject_router)
app.include_router(session_router)
app.include_router(quiz_router)
app.include_router(planner_router)
app.include_router(ml_router)
app.include_router(analytics_router)
app.include_router(memory_engine_router)
app.include_router(audio_router)
app.include_router(topic_intelligence_router)

# Serve static files for frontend SPA
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    async def serve_index():
        return FileResponse(os.path.join(STATIC_DIR, "index.html"))

    @app.get("/manifest.json")
    async def serve_manifest():
        manifest_path = os.path.join(ROOT_DIR, "manifest.json")
        if os.path.isfile(manifest_path):
            return FileResponse(manifest_path, media_type="application/manifest+json")
        return JSONResponse(status_code=404, content={"status": "error", "detail": "Not found"})

    @app.get("/sw.js")
    async def serve_sw():
        sw_path = os.path.join(ROOT_DIR, "sw.js")
        if os.path.isfile(sw_path):
            return FileResponse(
                sw_path,
                media_type="application/javascript",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )
        return JSONResponse(status_code=404, content={"status": "error", "detail": "Not found"})

    @app.get("/{full_path:path}")
    async def catch_all(full_path: str):
        # Don't intercept API routes
        if full_path.startswith("api/") or full_path.startswith("docs") or full_path.startswith("openapi.json"):
            return JSONResponse(status_code=404, content={"status": "error", "detail": "Not found"})
        file_path = os.path.join(STATIC_DIR, full_path)
        if os.path.exists(file_path) and os.path.isfile(file_path):
            return FileResponse(file_path)
        return FileResponse(os.path.join(STATIC_DIR, "index.html"))

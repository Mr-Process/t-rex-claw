"""FastAPI entry point for the T-Rex Claw Syve agent runtime."""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

import psutil
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.agents import ModelUnavailableError
from core.agents import router as agent_router
from core.channel_ingress import router as channel_ingress_router
from core.config import get_settings
from core.event_broker import broker
from core.memory import memory
from core.observability import configure_telemetry
from core.platform_routes import router as platform_router
from core.platform_service import PlatformService
from core.platform_store import PlatformStore
from core.schemas import AgentRunRequest, AgentRunResponse
from core.security import enforce_rate_limit, require_api_key

settings = get_settings()
logger = logging.getLogger("trex.syve")
START_TIME = time.time()


@asynccontextmanager
async def lifespan(_: FastAPI):
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    configure_telemetry(app, settings)
    platform_store: PlatformStore | None = None
    if settings.platform_enabled:
        platform_store = PlatformStore(
            settings.platform_database_path, max_event_payload_chars=settings.max_event_payload_chars
        )
        app.state.platform = PlatformService(platform_store, broker, agent_router, settings)
    logger.info(
        "syve_started version=%s environment=%s telemetry_enabled=%s",
        settings.app_version,
        settings.environment,
        settings.telemetry_enabled,
    )
    yield
    if platform_store is not None:
        platform_store.close()
    logger.info("syve_stopped")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="A bounded, local-first multi-agent runtime with session-scoped semantic memory.",
    lifespan=lifespan,
    docs_url="/docs" if settings.environment != "production" else None,
    redoc_url=None,
)

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin).rstrip("/") for origin in settings.cors_origins],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
    )

app.mount("/public", StaticFiles(directory="public"), name="public")


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("request_failed request_id=%s path=%s", request_id, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "internal server error", "request_id": request_id},
        )
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    logger.info(
        "request_completed request_id=%s method=%s path=%s status=%s latency_ms=%s",
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        int((time.perf_counter() - started) * 1_000),
    )
    return response


@app.get("/", include_in_schema=False)
async def root() -> FileResponse:
    return FileResponse("public/index.html")


@app.get("/api/v1/health", tags=["operations"])
async def health() -> dict[str, str | int]:
    """Liveness endpoint suitable for container health checks."""

    return {
        "status": "healthy",
        "version": settings.app_version,
        "uptime_seconds": int(time.time() - START_TIME),
    }


@app.get("/api/v1/ready", tags=["operations"])
async def ready() -> Response:
    """Readiness endpoint that verifies the memory dependency without leaking details."""

    memory_stats = await memory.get_stats()
    if memory_stats.status == "unavailable":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="memory unavailable")
    return JSONResponse({"status": "ready", "memory": memory_stats.status})


protected = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_api_key)],
    tags=["agent-runtime"],
)


@protected.get("/system/stats")
async def system_stats() -> dict[str, object]:
    """Return bounded host telemetry for the authenticated control plane."""

    uptime = int(time.time() - START_TIME)
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "cpu_count": psutil.cpu_count(),
        "memory": dict(psutil.virtual_memory()._asdict()),
        "disk": dict(psutil.disk_usage("/")._asdict()),
        "uptime_seconds": uptime,
    }


@protected.get("/agents")
async def list_agents() -> dict[str, object]:
    return {"agents": agent_router.list_agents()}


@protected.get("/memory/stats")
async def memory_stats() -> object:
    return await memory.get_stats()


@protected.post("/runs", response_model=AgentRunResponse)
async def run_agent(
    payload: AgentRunRequest,
    _: None = Depends(enforce_rate_limit),
) -> AgentRunResponse:
    """Execute one bounded agent turn with optional explicit memory writes."""

    if len(payload.prompt) > settings.max_prompt_chars:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"prompt exceeds configured maximum of {settings.max_prompt_chars} characters",
        )
    try:
        return await agent_router.execute(payload)
    except ModelUnavailableError as exc:
        logger.warning("agent_run_unavailable reason=%s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="local model provider is unavailable; verify Ollama and the configured model",
        ) from exc


# Keep the original endpoint as a documented compatibility alias while clients migrate.
@protected.post("/chat", response_model=AgentRunResponse, deprecated=True)
async def chat_compatibility(
    payload: AgentRunRequest,
    _: None = Depends(enforce_rate_limit),
) -> AgentRunResponse:
    return await run_agent(payload)


protected.include_router(platform_router)
app.include_router(protected)
app.include_router(channel_ingress_router)

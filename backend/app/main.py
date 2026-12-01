"""Ponto de entrada da API FastAPI modularizada do Emissor NFSe.

Inicializa a aplicação, registra os routers por domínio e monta a pasta de
frontend como conteúdo estático.
"""

from contextlib import asynccontextmanager
import logging
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from app.core.config import get_catalogs_dir, get_cors_origins, is_docs_enabled  # noqa: E402
from app.core.security import audit_secret_configuration  # noqa: E402
from app.database import engine  # noqa: E402
from app.models import init_db  # noqa: E402
from pynfse.adn import set_catalogs_dir  # noqa: E402
from app.api.routers import (  # noqa: E402
    auth,
    clients,
    invoices,
    downloads,
    analytics,
    reports,
    system,
    catalogs,
    tax,
    emission,
    registry,
    batch,
    audit,
    recurring_batches,
)
from app.services.scheduler_service import SchedulerService  # noqa: E402
from app.version import VERSION as __PROJECT_VERSION  # noqa: E402

# Initialize database & official catalogs directory override
init_db()
set_catalogs_dir(get_catalogs_dir(), reload=False)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    sec_audit = audit_secret_configuration()
    if not sec_audit["ok"]:
        for err in sec_audit["errors"]:
            logger.error("CONFIGURAÇÃO DE SEGURANÇA INVÁLIDA: %s", err)
        logger.error(
            "O login ficará indisponível (HTTP 503) até definir JWT_SECRET_KEY e NFSE_ENCRYPTION_KEY fortes no .env. "
            "Execute `python manage.py generate-keys` para gerar novas chaves seguras."
        )
    SchedulerService.start()
    try:
        yield
    finally:
        await SchedulerService.stop()


# Create FastAPI app
_docs_enabled = is_docs_enabled(engine.dialect.name)
app = FastAPI(
    title="NFSe Download Manager API",
    description="API para gerenciamento e sincronização de NFSe",
    version=__PROJECT_VERSION,
    lifespan=lifespan,
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)

_cors_origins = get_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Origin", "X-Requested-With"],
)


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    return response

# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Register routers
app.include_router(auth.router)
app.include_router(clients.router)
app.include_router(invoices.router)
app.include_router(downloads.router)
app.include_router(analytics.router)
app.include_router(reports.router)
app.include_router(system.router)
app.include_router(catalogs.router)
app.include_router(tax.router)
app.include_router(emission.router)
app.include_router(registry.router)
app.include_router(batch.router)
app.include_router(audit.router)
app.include_router(recurring_batches.router)


@app.get("/api/health", tags=["system"])
def health_check():
    """Endpoint leve de healthcheck para containers e orquestração."""
    return {"status": "ok", "version": __PROJECT_VERSION}


# Serve frontend static files with no-cache for development
class NoCacheStaticFiles(StaticFiles):
    def is_not_modified(self, response_headers, request_headers) -> bool:
        return False

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return response


def _resolve_frontend_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_frontend = Path(meipass) / "frontend"
        if frozen_frontend.exists():
            return frozen_frontend
    if Path("frontend").exists():
        return Path("frontend")
    return PROJECT_ROOT / "frontend"


FRONTEND_DIR = _resolve_frontend_dir()
if FRONTEND_DIR.exists():
    app.mount("/", NoCacheStaticFiles(directory=str(FRONTEND_DIR), html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)

"""Ponto de entrada da API FastAPI modularizada do Emissor NFSe.

Inicializa a aplicação, registra os routers por domínio e monta a pasta de
frontend como conteúdo estático.
"""

from contextlib import asynccontextmanager
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from app.core.config import get_catalogs_dir, get_cors_origins, get_data_dir, is_docs_enabled  # noqa: E402
from app.core.security import audit_secret_configuration, ensure_restrictive_permissions  # noqa: E402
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
    emission_queue,
    registry,
    batch,
    audit,
    recurring_batches,
    treasury,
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

# Logging (console + RotatingFileHandler restrito em <NFSE_DATA_DIR>/logs/nfse_manager.log)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _configure_persistent_file_logging() -> None:
    try:
        logs_dir = get_data_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        ensure_restrictive_permissions(logs_dir, is_dir=True)
        log_file = logs_dir / "nfse_manager.log"
        root_logger = logging.getLogger()
        for existing in root_logger.handlers:
            if isinstance(existing, RotatingFileHandler) and Path(getattr(existing, "baseFilename", "")) == log_file:
                return
        fh = RotatingFileHandler(
            str(log_file),
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setLevel(logging.INFO)
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root_logger.addHandler(fh)
        if log_file.exists():
            ensure_restrictive_permissions(log_file, is_dir=False)
    except Exception as exc:
        logger.debug("Log persistente em arquivo indisponível: %s", exc)


_configure_persistent_file_logging()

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
app.include_router(emission_queue.router)
app.include_router(registry.router)
app.include_router(batch.router)
app.include_router(audit.router)
app.include_router(recurring_batches.router)
app.include_router(treasury.router)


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

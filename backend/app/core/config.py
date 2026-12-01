"""Carregador centralizado de configurações, variáveis `.env` e resolução portável de diretórios."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, Optional, Union

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent

_FALSE_VALUES = {"0", "false", "no", "off"}
_TRUE_VALUES = {"1", "true", "yes", "on"}


def load_dotenv_if_present(
    env_path: Optional[Union[Path, str]] = None,
    override: bool = False,
) -> Dict[str, str]:
    """Lê arquivos `.env` em `NFSE_ENV_FILE`, na raiz do projeto, em `backend/.env` ou no caminho informado."""
    if env_path is not None:
        candidates = [Path(env_path)]
    else:
        if (os.getenv("NFSE_DISABLE_DOTENV") or "").strip().lower() in _TRUE_VALUES:
            return {}
        candidates = []
        custom_env = (os.getenv("NFSE_ENV_FILE") or "").strip()
        if custom_env:
            candidates.append(Path(custom_env).expanduser())
        for cand in (PROJECT_ROOT / ".env", BACKEND_DIR / ".env", get_data_dir() / ".env"):
            if cand not in candidates:
                candidates.append(cand)

    loaded: Dict[str, str] = {}
    for candidate in candidates:
        if not candidate.exists() or not candidate.is_file():
            continue
        try:
            for raw_line in candidate.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :].strip()
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                if not key:
                    continue
                if override or key not in os.environ:
                    os.environ[key] = val
                loaded[key] = os.environ[key]
        except Exception:
            pass
    return loaded


def get_data_dir() -> Path:
    """Retorna o diretório base de dados da aplicação respeitando `NFSE_DATA_DIR` e `sys.frozen`."""
    custom = (os.getenv("NFSE_DATA_DIR") or "").strip()
    if custom:
        return Path(custom).expanduser()
    if getattr(sys, "frozen", False):
        if os.name == "nt" or sys.platform.startswith("win"):
            prog_data = (os.getenv("PROGRAMDATA") or "C:/ProgramData").strip()
            return Path(prog_data) / "NFSeManager"
        return Path.home() / ".local" / "share" / "nfse-manager"
    return BACKEND_DIR


def get_certs_dir() -> Path:
    """Retorna o diretório de certificados A1 (`NFSE_CERTS_DIR` -> `CERTIFICADOS_DIR` -> `data_dir/certificados`)."""
    custom = (os.getenv("NFSE_CERTS_DIR") or os.getenv("CERTIFICADOS_DIR") or "").strip()
    if custom:
        return Path(custom).expanduser()
    return get_data_dir() / "certificados"


def get_downloads_dir() -> Path:
    """Retorna o diretório de downloads/XML/PDF (`NFSE_DOWNLOADS_DIR` -> `DOWNLOADS_DIR` -> `data_dir/downloads`)."""
    custom = (os.getenv("NFSE_DOWNLOADS_DIR") or os.getenv("DOWNLOADS_DIR") or "").strip()
    if custom:
        return Path(custom).expanduser()
    return get_data_dir() / "downloads"


def get_catalogs_dir() -> Path:
    """Retorna o diretório de cache gravável dos catálogos fiscais (`NFSE_CATALOGS_DIR` -> `PYNFSE_CATALOGS_DIR` -> `data_dir/catalogs`)."""
    custom = (os.getenv("NFSE_CATALOGS_DIR") or os.getenv("PYNFSE_CATALOGS_DIR") or "").strip()
    if custom:
        return Path(custom).expanduser()
    return get_data_dir() / "catalogs"


def get_sqlite_db_path() -> Path:
    """Retorna o caminho do banco SQLite (`NFSE_DB_PATH` -> `data_dir/nfse.db`)."""
    custom = (os.getenv("NFSE_DB_PATH") or "").strip()
    if custom:
        return Path(custom).expanduser()
    return get_data_dir() / "nfse.db"


def get_deployment_mode(db_dialect: Optional[str] = None) -> str:
    """Retorna o modo de implantação (`NFSE_DEPLOYMENT_MODE` ou inferido pelo ambiente)."""
    raw = (os.getenv("NFSE_DEPLOYMENT_MODE") or "").strip().lower()
    if raw:
        return raw
    if db_dialect == "postgresql":
        return "server"
    if getattr(sys, "frozen", False):
        return "desktop"
    return "local"


def is_desktop_smtp_ui_allowed(db_dialect: Optional[str] = None) -> bool:
    """Habilita a tela/API de SMTP Padrão local exclusivamente no app Desktop Tauri (`desktop`)."""
    return get_deployment_mode(db_dialect) == "desktop"


def get_scheduler_mode() -> str:
    """Retorna o modo do worker agendado (`auto`, `leader` ou `disabled`)."""
    raw = (os.getenv("NFSE_SCHEDULER_MODE") or "auto").strip().lower()
    if raw in {"auto", "leader", "disabled"}:
        return raw
    return "auto"


def allow_public_register() -> bool:
    """Indica se o auto-cadastro público está habilitado após o primeiro admin (`NFSE_ALLOW_PUBLIC_REGISTER`).

    Por segurança, o padrão é desabilitado (`0`): o primeiro usuário sempre pode fazer
    bootstrap como `admin`, e cadastros públicos subsequentes exigem opt-in explícito.
    """
    raw = (os.getenv("NFSE_ALLOW_PUBLIC_REGISTER") or "0").strip().lower()
    return raw in _TRUE_VALUES


def allow_operator_create_client(db_dialect: Optional[str] = None) -> bool:
    """Indica se usuários não-admin podem cadastrar novas empresas ficando vinculados a elas.

    Se `NFSE_ALLOW_OPERATOR_CREATE_CLIENT` não estiver definido, permite em modo local/desktop
    e bloqueia por padrão em modo servidor multiusuário (`server`).
    """
    raw = os.getenv("NFSE_ALLOW_OPERATOR_CREATE_CLIENT")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() not in _FALSE_VALUES
    return get_deployment_mode(db_dialect) != "server"


def get_cors_origins() -> list[str]:
    """Retorna a lista de origens CORS permitidas (`NFSE_CORS_ORIGINS`), sem wildcard irrestrito por padrão."""
    raw = (os.getenv("NFSE_CORS_ORIGINS") or "").strip()
    if raw:
        origins = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
        if origins:
            return origins
    return [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "tauri://localhost",
        "https://tauri.localhost",
    ]


def is_docs_enabled(db_dialect: Optional[str] = None) -> bool:
    """Controla a exposição de `/docs`, `/redoc` e `/openapi.json` (`NFSE_ENABLE_DOCS`)."""
    raw = os.getenv("NFSE_ENABLE_DOCS")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() in _TRUE_VALUES
    return get_deployment_mode(db_dialect) != "server"


def get_trusted_proxies() -> list[str]:
    """Retorna redes/IPs confiáveis de proxies reversos autorizados a informar `X-Forwarded-For`."""
    raw = (os.getenv("NFSE_TRUSTED_PROXIES") or "").strip()
    if raw:
        return [item.strip() for item in raw.split(",") if item.strip()]
    return [
        "127.0.0.1/32",
        "::1/128",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
    ]


def allow_private_smtp() -> bool:
    """Permite conexões SMTP a IPs privados/loopback somente com opt-in explícito (`NFSE_ALLOW_PRIVATE_SMTP=1`)."""
    raw = (os.getenv("NFSE_ALLOW_PRIVATE_SMTP") or "0").strip().lower()
    return raw in _TRUE_VALUES


def is_pfx_encryption_enabled() -> bool:
    """Habilita a cifragem em repouso (envelope Fernet) dos arquivos `.pfx` no disco (`NFSE_ENCRYPT_PFX_AT_REST`)."""
    raw = (os.getenv("NFSE_ENCRYPT_PFX_AT_REST") or "1").strip().lower()
    return raw not in _FALSE_VALUES


def get_min_password_length() -> int:
    """Retorna o tamanho mínimo exigido para senhas de operadores (`NFSE_MIN_PASSWORD_LENGTH`, piso 8)."""
    raw = (os.getenv("NFSE_MIN_PASSWORD_LENGTH") or "8").strip()
    try:
        parsed = int(raw)
        return max(8, min(parsed, 128))
    except ValueError:
        return 8


def is_self_update_disabled() -> bool:
    """Indica se a auto-atualização in-place está bloqueada (`NFSE_DISABLE_SELF_UPDATE` ou `sys.frozen`)."""
    if getattr(sys, "frozen", False):
        return True
    raw = (os.getenv("NFSE_DISABLE_SELF_UPDATE") or "0").strip().lower()
    return raw in _TRUE_VALUES


def _storage_base_for_kind(kind: Optional[str]) -> Path:
    k = (kind or "").strip().lower()
    if k in {"certs", "cert", "certificados"}:
        return get_certs_dir()
    if k in {"downloads", "download"}:
        return get_downloads_dir()
    return get_data_dir()


def _is_windows_or_unc_path(raw: str) -> bool:
    norm = raw.replace("\\", "/")
    if norm.startswith("//"):
        return True
    return len(norm) >= 3 and norm[1] == ":" and norm[2] == "/"


def to_storage_relative_path(path: Union[str, Path], kind: str) -> str:
    """Converte um caminho dentro do diretório de storage para caminho relativo POSIX portável."""
    if not path:
        return ""
    p = Path(path)
    base = _storage_base_for_kind(kind)
    try:
        rel = p.resolve().relative_to(base.resolve())
        return rel.as_posix()
    except ValueError:
        if not p.is_absolute() and not _is_windows_or_unc_path(str(path)):
            norm = str(path).replace("\\", "/").lstrip("/")
            k = (kind or "").strip().lower()
            if k in {"certs", "cert", "certificados"} and norm.startswith("certificados/"):
                return norm[len("certificados/") :]
            if k in {"downloads", "download"} and norm.startswith("downloads/"):
                return norm[len("downloads/") :]
            return norm
        return p.as_posix()


def resolve_storage_path(stored_path: Optional[Union[str, Path]], kind: Optional[str] = None) -> Optional[Path]:
    """Resolve caminhos relativos POSIX, caminhos legados ou absolutos migrados para o storage atual."""
    if stored_path is None:
        return None
    raw = str(stored_path).strip()
    if not raw:
        return None

    norm_raw = raw.replace("\\", "/")
    p = Path(raw)
    k = (kind or "").strip().lower()

    if not p.is_absolute() and not _is_windows_or_unc_path(norm_raw):
        base = _storage_base_for_kind(kind)
        candidates = []
        if k in {"certs", "cert", "certificados"} and norm_raw.startswith("certificados/"):
            candidates.append(get_certs_dir() / norm_raw[len("certificados/") :])
        if k in {"downloads", "download"} and norm_raw.startswith("downloads/"):
            candidates.append(get_downloads_dir() / norm_raw[len("downloads/") :])
        candidates.extend([base / norm_raw, get_data_dir() / norm_raw, BACKEND_DIR / norm_raw])
        for cand in candidates:
            if cand.exists():
                return cand
        return candidates[0]

    if p.exists():
        return p

    # Rebase de caminhos absolutos legados (ex: container Docker / Windows / outro usuário)
    parts = [part for part in norm_raw.split("/") if part and part != "."]
    anchor_checks = []
    if k in {"", "certs", "cert", "certificados"}:
        anchor_checks.append(("certificados", get_certs_dir()))
    if k in {"", "downloads", "download"}:
        anchor_checks.append(("downloads", get_downloads_dir()))

    is_foreign_path = _is_windows_or_unc_path(norm_raw) if os.name != "nt" else False
    for anchor, target_base in anchor_checks:
        if anchor in parts:
            idx = len(parts) - 1 - parts[::-1].index(anchor)
            rel_parts = parts[idx + 1 :]
            if rel_parts:
                cand = target_base.joinpath(*rel_parts)
                if cand.exists():
                    return cand
                if is_foreign_path or not p.parent.exists():
                    return cand
            elif is_foreign_path or not p.parent.exists():
                return target_base

    return p


load_dotenv_if_present()

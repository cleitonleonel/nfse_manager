"""Router de Sistema - verificação de updates, suporte, downloads e navegação de pastas.

Fluxo de atualização:
1. Consultar a última release do GitHub.
2. Baixar o ZIP da release em background com progresso.
3. Extrair em `release/staging/<versão>/` para revisão segura.
4. Ao confirmar, aplicar os arquivos sobre o sistema e reiniciar.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
import os
import re
import shutil
import shlex
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict

import httpx2 as httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.routers.auth import get_current_user, require_admin_user
from app.api.state import TaskStore, tasks_status  # noqa: F401
from app.core.config import (
    get_certs_dir,
    get_data_dir,
    get_deployment_mode,
    get_downloads_dir,
    is_desktop_smtp_ui_allowed,
    is_self_update_disabled,
)
from app.database import engine, get_db
from app.models import SystemSetting, User
from app.schemas import (
    DesktopSmtpConfigRequest,
    DesktopSmtpTestRequest,
    InstallerDownloadRequest,
    SupportMessage,
    UpdateApplyRequest,
    UpdateDownloadRequest,
)
from app.services.audit_service import AuditService, get_client_ip
from app.services.backup_service import (
    MAX_RESTORE_ZIP_BYTES,
    create_backup_zip,
    list_local_backups,
    restore_backup_zip,
)
from app.services.email_service import SMTP_DEFAULT_SETTING_KEY, EmailService
from app.services.scheduler_service import SchedulerService
from app.services.support_service import SupportService
from app.version import VERSION as CURRENT_VERSION

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["system", "support"], dependencies=[Depends(get_current_user)])

REPO_OWNER = "cleitonleonel"
REPO_NAME = "nfse_manager"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json"}

PROJECT_ROOT = Path(__file__).resolve().parents[4]
RELEASE_ROOT = PROJECT_ROOT / "release"
STAGING_ROOT = RELEASE_ROOT / "staging"
DOWNLOAD_ROOT = RELEASE_ROOT / "downloads"
BACKUP_ROOT = RELEASE_ROOT / "backup"


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for piece in (version or "").split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            break
    return tuple(parts) if parts else (0,)


def _read_local_changelog(version: str | None = None) -> str | None:
    """Lê as notas da versão atual a partir de `CHANGELOG.md` ou `changelog.txt` locais."""
    clean_ver = (version or CURRENT_VERSION or "").strip().removeprefix("v")
    md_path = PROJECT_ROOT / "CHANGELOG.md"
    if md_path.exists():
        try:
            content = md_path.read_text(encoding="utf-8", errors="ignore").strip()
            if content:
                if clean_ver:
                    pattern = re.compile(
                        rf"(^##\s+v?{re.escape(clean_ver)}\b.*?)(?=^##\s+v?\d|\Z)",
                        re.MULTILINE | re.DOTALL,
                    )
                    match = pattern.search(content)
                    if match:
                        return match.group(1).strip()
                first_section = re.search(r"(^##\s+.+?)(?=^##\s+|\Z)", content, re.MULTILINE | re.DOTALL)
                if first_section:
                    return first_section.group(1).strip()
                return content[:4000]
        except Exception:
            pass

    txt_path = PROJECT_ROOT / "changelog.txt"
    if txt_path.exists():
        try:
            content = txt_path.read_text(encoding="utf-8", errors="ignore").strip()
            if content:
                return content[:4000]
        except Exception:
            pass
    return None


def _latest_release_data() -> dict:
    url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/latest"
    response = httpx.get(url, headers=GITHUB_HEADERS, timeout=30.0, follow_redirects=True)
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail=f"API GitHub retornou status {response.status_code}")
    return response.json()


MAX_STAGING_UNCOMPRESSED_BYTES = 500 * 1024 * 1024  # 500 MB


def _stage_from_zip(zip_path: Path, staging_dir: Path, task_id: str) -> None:
    staging_resolved = staging_dir.resolve()
    total_written = 0
    with zipfile.ZipFile(zip_path, "r") as zipf:
        members = [m for m in zipf.infolist() if m.filename and not m.filename.endswith("/")]
        total = max(1, len(members))

        top_prefix = None
        for member in members:
            parts = Path(member.filename.replace("\\", "/")).parts
            if parts and parts[0] not in ("/", "..", "."):
                top_prefix = parts[0]
                break

        for idx, member in enumerate(members):
            # Rejeita symlinks UNIX (mode 0o120000) em pacotes de atualização
            unix_mode = (member.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise RuntimeError(f"Pacote de atualização rejeitado: symlink não permitido ({member.filename}).")

            norm_name = member.filename.replace("\\", "/")
            if norm_name.startswith("/") or "\x00" in norm_name:
                raise RuntimeError(f"Pacote de atualização rejeitado: caminho inválido ({member.filename}).")

            rel = Path(norm_name)
            if ".." in rel.parts:
                raise RuntimeError(f"Pacote de atualização rejeitado: tentativa de Zip Slip ({member.filename}).")

            if top_prefix and rel.parts and rel.parts[0] == top_prefix:
                rel = Path(*rel.parts[1:])
            if not rel.parts:
                continue

            target = (staging_resolved / rel).resolve()
            if not target.is_relative_to(staging_resolved):
                raise RuntimeError(f"Pacote de atualização rejeitado: destino fora da área de staging ({member.filename}).")

            target.parent.mkdir(parents=True, exist_ok=True)
            with zipf.open(member, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(64 * 1024)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > MAX_STAGING_UNCOMPRESSED_BYTES:
                        raise RuntimeError("Pacote de atualização excede o limite máximo de extração (proteção Zip Bomb).")
                    dst.write(chunk)

            TaskStore.update_task(
                task_id,
                phase="extracting",
                message=f"Extraindo arquivos da atualização... ({idx + 1}/{total})",
                progress=min(95, 40 + int(55 * ((idx + 1) / total))),
            )


def _download_release_package(
    task_id: str,
    version: str | None = None,
    created_by: str | None = None,
) -> None:
    release_info = None
    try:
        TaskStore.set_task(
            task_id,
            {
                "status": "running",
                "phase": "checking",
                "message": "Consultando a última release no GitHub...",
                "progress": 0,
            },
            kind="update_download",
            created_by=created_by,
        )

        release_info = _latest_release_data()
        latest_tag = (release_info.get("tag_name") or "").removeprefix("v")
        if version and version != latest_tag:
            logger.info("Versão solicitada %s difere da latest %s; usando latest.", version, latest_tag)

        zipball_url = release_info.get("zipball_url")
        if not zipball_url:
            raise RuntimeError("A release mais recente não possui zipball_url.")

        TaskStore.update_task(
            task_id,
            phase="downloading",
            message=f"Baixando atualização {latest_tag or version or CURRENT_VERSION}...",
            progress=1,
        )

        download_dir = DOWNLOAD_ROOT / (latest_tag or version or CURRENT_VERSION)
        staging_dir = STAGING_ROOT / (latest_tag or version or CURRENT_VERSION)
        download_dir.mkdir(parents=True, exist_ok=True)
        staging_dir.mkdir(parents=True, exist_ok=True)
        zip_path = download_dir / "release.zip"

        with httpx.Client(follow_redirects=True, timeout=None) as client:
            with client.stream("GET", zipball_url, headers=GITHUB_HEADERS) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length", "0") or 0)
                written = 0
                with zip_path.open("wb") as f:
                    for chunk in response.iter_bytes(chunk_size=1024 * 256):
                        if not chunk:
                            continue
                        f.write(chunk)
                        written += len(chunk)
                        if total > 0:
                            pct = int(min(35, (written / total) * 35))
                        else:
                            pct = 20
                        TaskStore.update_task(
                            task_id,
                            phase="downloading",
                            message=f"Baixando atualização... {written // 1024} KB",
                            progress=max(1, pct),
                        )

        TaskStore.update_task(
            task_id,
            phase="extracting",
            message="Extraindo atualização para a pasta release/...",
            progress=40,
        )

        _stage_from_zip(zip_path, staging_dir, task_id)

        TaskStore.set_task(
            task_id,
            {
                "status": "completed",
                "phase": "ready",
                "message": f"Atualização {latest_tag} baixada e preparada em release/staging.",
                "progress": 100,
                "version": latest_tag,
                "staged_path": str(staging_dir),
                "zip_path": str(zip_path),
                "release_url": release_info.get("html_url"),
                "restart_required": True,
            },
            kind="update_download",
            created_by=created_by,
        )
    except Exception as exc:
        logger.error("Falha ao baixar atualização: %s", exc, exc_info=True)
        TaskStore.set_task(
            task_id,
            {
                "status": "failed",
                "phase": "failed",
                "message": str(exc),
                "progress": 0,
                "release_url": release_info.get("html_url") if release_info else None,
            },
            kind="update_download",
            created_by=created_by,
        )


def _copy_tree_transactional(source_dir: Path, target_dir: Path) -> None:
    backup_dir = BACKUP_ROOT / f"backup_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    copied_backups: list[tuple[Path, Path]] = []

    def _should_skip(rel: Path) -> bool:
        parts = rel.parts
        if not parts:
            return False
        if rel.suffix == ".db":
            return True
        if parts[0] in {"release", "downloads", "certificados", "__pycache__", ".git"}:
            return True
        if len(parts) >= 2 and parts[0] == "backend" and parts[1] in {"downloads", "certificados", "__pycache__"}:
            return True
        return False

    try:
        for file_path in sorted(source_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(source_dir)
            if _should_skip(rel):
                continue

            dest = target_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)

            if dest.exists():
                backup_dest = backup_dir / rel
                backup_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, backup_dest)
                copied_backups.append((dest, backup_dest))

            shutil.copy2(file_path, dest)
    except Exception:
        for original, backup_file in reversed(copied_backups):
            try:
                shutil.copy2(backup_file, original)
            except Exception:
                pass
        raise


def _restart_self_after_delay(delay: float = 1.0) -> None:
    time.sleep(delay)
    restart_cmd = os.environ.get("NFSE_MANAGER_RESTART_CMD")
    if restart_cmd:
        args = shlex.split(restart_cmd)
        if args:
            subprocess.Popen(args, cwd=str(PROJECT_ROOT))
            os._exit(0)

    os.execv(sys.executable, [sys.executable] + sys.argv)


@router.post("/support/message")
async def send_support_message(
    payload: SupportMessage,
    current_user: User = Depends(get_current_user),
):
    """Enviar mensagem de suporte por E-mail e Telegram (quando configurados)."""
    return await SupportService.enviar_mensagem(
        remetente_email=payload.email,
        whatsapp=payload.whatsapp,
        mensagem=payload.message,
        operador=getattr(current_user, "username", None),
    )


def _extract_installer_assets(release_data: dict) -> list[dict]:
    """Filtra os assets de instaladores desktop (.exe, .msi, .AppImage, .deb, .dmg) da release GitHub."""
    raw_assets = release_data.get("assets") or []
    result = []
    for asset in raw_assets:
        name = str(asset.get("name") or "")
        lower = name.lower()
        download_url = asset.get("browser_download_url")
        if not name or not download_url:
            continue
        platform = None
        if lower.endswith(".exe") or lower.endswith(".msi"):
            platform = "windows"
        elif lower.endswith(".appimage") or lower.endswith(".deb"):
            platform = "linux"
        elif lower.endswith(".dmg"):
            platform = "macos"
        if not platform:
            continue
        result.append(
            {
                "name": name,
                "platform": platform,
                "size": int(asset.get("size") or 0),
                "download_url": download_url,
            }
        )
    return result


def _detect_host_platform() -> str:
    plat = (sys.platform or "").lower()
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def _resolve_user_installer_downloads_dir() -> Path:
    """Resolve a pasta de destino para instaladores baixados (prioriza `~/Downloads` se gravável)."""
    home_dl = Path.home() / "Downloads"
    try:
        home_dl.mkdir(parents=True, exist_ok=True)
        if _is_dir_writable(home_dl):
            return home_dl
    except Exception:
        pass
    fallback = get_downloads_dir() / "installers"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _download_official_installer_task(
    task_id: str,
    asset_name: str,
    asset_url: str,
    latest_version: str,
    created_by: str | None = None,
) -> None:
    """Baixa um instalador oficial da última release do GitHub com progresso real para a pasta Downloads."""
    try:
        TaskStore.set_task(
            task_id,
            {
                "status": "running",
                "phase": "downloading",
                "message": f"Iniciando download de {asset_name}...",
                "progress": 2,
                "filename": asset_name,
                "version": latest_version,
            },
            kind="installer_download",
            created_by=created_by,
        )

        safe_name = Path(asset_name).name
        if not safe_name or safe_name in {".", ".."} or "/" in safe_name or "\\" in safe_name:
            raise RuntimeError("Nome de instalador inválido.")

        dest_dir = _resolve_user_installer_downloads_dir()
        dest_path = dest_dir / safe_name
        tmp_path = dest_dir / f".{safe_name}.{os.getpid()}.part"

        with httpx.Client(follow_redirects=True, timeout=None) as client:
            with client.stream("GET", asset_url, headers=GITHUB_HEADERS) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length", "0") or 0)
                written = 0
                with tmp_path.open("wb") as handle:
                    for chunk in response.iter_bytes(chunk_size=1024 * 256):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        written += len(chunk)
                        mb_done = written / (1024 * 1024)
                        if total > 0:
                            mb_total = total / (1024 * 1024)
                            pct = int(min(98, max(3, (written / total) * 98)))
                            msg = f"Baixando {safe_name}... {mb_done:.1f} MB / {mb_total:.1f} MB"
                        else:
                            pct = 50
                            msg = f"Baixando {safe_name}... {mb_done:.1f} MB"
                        TaskStore.update_task(
                            task_id,
                            phase="downloading",
                            message=msg,
                            progress=pct,
                        )

        os.replace(str(tmp_path), str(dest_path))
        is_appimage_file = safe_name.lower().endswith(".appimage")
        if is_appimage_file and os.name != "nt":
            try:
                os.chmod(dest_path, 0o755)
            except OSError:
                pass

        TaskStore.set_task(
            task_id,
            {
                "status": "completed",
                "phase": "installer_ready",
                "message": f"Instalador {safe_name} salvo com sucesso em {dest_dir}.",
                "progress": 100,
                "version": latest_version,
                "filename": safe_name,
                "saved_path": str(dest_path),
                "saved_dir": str(dest_dir),
                "is_appimage": is_appimage_file,
                "restart_required": False,
            },
            kind="installer_download",
            created_by=created_by,
        )
    except Exception as exc:
        logger.error("Falha ao baixar instalador oficial '%s': %s", asset_name, exc, exc_info=True)
        TaskStore.set_task(
            task_id,
            {
                "status": "failed",
                "phase": "failed",
                "message": f"Falha ao baixar {asset_name}: {exc}",
                "progress": 0,
            },
            kind="installer_download",
            created_by=created_by,
        )


@router.get("/system/check-update")
async def check_system_update():
    """Verificar atualizações do sistema."""
    local_changelog = _read_local_changelog(CURRENT_VERSION)
    self_update_allowed = not is_self_update_disabled()
    deployment_mode = get_deployment_mode(engine.dialect.name)
    host_platform = _detect_host_platform()
    is_appimage = bool(os.getenv("APPIMAGE"))
    try:
        data = _latest_release_data()
        latest_tag = (data.get("tag_name") or "").removeprefix("v")
        current_tuple = _version_tuple(CURRENT_VERSION)
        latest_tuple = _version_tuple(latest_tag)
        update_available = latest_tuple > current_tuple
        installer_assets = _extract_installer_assets(data)

        if update_available:
            changelog = data.get("body") or local_changelog
            msg = "Nova versão disponível!"
        else:
            changelog = local_changelog or data.get("body")
            msg = (
                "Você já está em uma versão mais recente que a última release publicada no GitHub."
                if current_tuple > latest_tuple and latest_tag
                else "Você está na versão mais recente."
            )

        return {
            "current_version": CURRENT_VERSION,
            "latest_version": latest_tag,
            "update_available": update_available,
            "self_update_allowed": self_update_allowed,
            "deployment_mode": deployment_mode,
            "host_platform": host_platform,
            "is_appimage": is_appimage,
            "download_url": data.get("html_url"),
            "zipball_url": data.get("zipball_url"),
            "assets": installer_assets,
            "changelog": changelog,
            "msg": msg,
        }
    except HTTPException as exc:
        if exc.status_code == 502:
            return {
                "current_version": CURRENT_VERSION,
                "update_available": False,
                "self_update_allowed": self_update_allowed,
                "deployment_mode": deployment_mode,
                "host_platform": host_platform,
                "is_appimage": is_appimage,
                "assets": [],
                "changelog": local_changelog,
                "error": exc.detail,
                "msg": "Não foi possível consultar o GitHub agora.",
            }
        raise
    except Exception as e:
        logger.error("Erro ao verificar atualização: %s", e, exc_info=True)
        return {
            "current_version": CURRENT_VERSION,
            "self_update_allowed": self_update_allowed,
            "deployment_mode": deployment_mode,
            "host_platform": host_platform,
            "is_appimage": is_appimage,
            "assets": [],
            "changelog": local_changelog,
            "error": str(e),
        }


@router.post("/system/update/download-installer")
def start_official_installer_download(
    payload: InstallerDownloadRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Baixa um instalador oficial da última release GitHub para ~/Downloads com progresso (anti-SSRF por allowlist)."""
    requested_name = (payload.asset_name or "").strip()
    if not requested_name:
        raise HTTPException(status_code=400, detail="Informe o nome do instalador oficial para baixar.")

    release_data = _latest_release_data()
    latest_tag = (release_data.get("tag_name") or "").removeprefix("v")
    official_assets = _extract_installer_assets(release_data)
    matched = next((a for a in official_assets if a["name"] == requested_name), None)
    if not matched:
        raise HTTPException(
            status_code=404,
            detail=f"Instalador '{requested_name}' não encontrado nos arquivos oficiais da última release.",
        )

    download_url = str(matched.get("download_url") or "")
    if not download_url.startswith(f"https://github.com/{REPO_OWNER}/{REPO_NAME}/releases/"):
        raise HTTPException(status_code=400, detail="URL do instalador fora do repositório oficial.")

    task_id = f"inst_{os.urandom(4).hex()}"
    created_by = getattr(admin, "username", None)
    background_tasks.add_task(
        _download_official_installer_task,
        task_id,
        matched["name"],
        download_url,
        latest_tag,
        created_by,
    )
    AuditService.record(
        db,
        action="system.installer_download",
        entity_type="system",
        entity_id=task_id,
        current_user=admin,
        summary=f"Download de instalador oficial iniciado ({matched['name']} — v{latest_tag}).",
        details={"task_id": task_id, "asset_name": matched["name"], "version": latest_tag},
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return {"task_id": task_id, "filename": matched["name"], "version": latest_tag}


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_test_{os.getpid()}_{threading.get_ident()}"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


@router.get("/system/environment")
def get_system_environment(_current_user: User = Depends(get_current_user)):
    """Retorna diagnóstico completo de implantação, banco, diretórios e worker agendado."""
    database_dialect = engine.dialect.name
    database_connected = False
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        database_connected = True
    except Exception:
        database_connected = False

    data_dir = get_data_dir()
    certs_dir = get_certs_dir()
    downloads_dir = get_downloads_dir()
    certs_writable = _is_dir_writable(certs_dir)
    downloads_writable = _is_dir_writable(downloads_dir)

    sched_status = SchedulerService.get_status()
    return {
        "version": CURRENT_VERSION,
        "deployment_mode": get_deployment_mode(database_dialect),
        "database_dialect": database_dialect,
        "database_connected": database_connected,
        "paths": {
            "data_dir": str(data_dir),
            "certs_dir": str(certs_dir),
            "downloads_dir": str(downloads_dir),
            "certs_writable": certs_writable,
            "downloads_writable": downloads_writable,
        },
        "scheduler": {
            "enabled": bool(sched_status.get("enabled")),
            "is_leader": bool(sched_status.get("is_leader")),
            "backend": sched_status.get("lock_backend", "sqlite_lease"),
        },
        "self_update_allowed": not is_self_update_disabled(),
        "desktop_smtp_ui_enabled": is_desktop_smtp_ui_allowed(database_dialect),
        "multiuser_ready": bool(database_dialect == "postgresql" and certs_writable and downloads_writable),
    }


@router.get("/system/smtp-default")
def get_desktop_smtp_default(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Retorna a configuração SMTP padrão do sistema (sem expor senha) e indica se a edição pela UI Desktop está ativa."""
    enabled = is_desktop_smtp_ui_allowed(engine.dialect.name)
    cfg = EmailService.obter_defaults_sistema(db)
    return {
        "enabled": enabled,
        **cfg,
    }


@router.put("/system/smtp-default")
def save_desktop_smtp_default(
    payload: DesktopSmtpConfigRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Salva o SMTP padrão local (exclusivo do app Desktop Tauri, com senha criptografada no banco)."""
    if not is_desktop_smtp_ui_allowed(engine.dialect.name):
        raise HTTPException(
            status_code=403,
            detail="A configuração de SMTP padrão pela interface é habilitada apenas no aplicativo Desktop (Tauri). No servidor, utilize as variáveis DEFAULT_SMTP_* no .env.",
        )

    saved = EmailService.salvar_defaults_desktop_db(
        db,
        smtp_host=payload.smtp_host,
        smtp_port=payload.smtp_port,
        smtp_user=payload.smtp_user,
        smtp_password=payload.smtp_password,
        smtp_from=payload.smtp_from,
        smtp_tls=payload.smtp_tls,
        updated_by=getattr(admin, "username", None),
    )
    AuditService.record(
        db,
        action="system.smtp_default_update",
        entity_type="system",
        entity_id=SMTP_DEFAULT_SETTING_KEY,
        current_user=admin,
        summary=f"SMTP padrão do app Desktop atualizado ({saved['smtp_host']}:{saved['smtp_port']}).",
        details={"smtp_host": saved["smtp_host"], "smtp_port": saved["smtp_port"], "smtp_user": saved["smtp_user"]},
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return {"enabled": True, **saved}


@router.delete("/system/smtp-default")
def clear_desktop_smtp_default(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Remove o SMTP padrão salvo localmente no app Desktop Tauri."""
    if not is_desktop_smtp_ui_allowed(engine.dialect.name):
        raise HTTPException(
            status_code=403,
            detail="A configuração de SMTP padrão pela interface é habilitada apenas no aplicativo Desktop (Tauri).",
        )
    db.query(SystemSetting).filter(SystemSetting.key == SMTP_DEFAULT_SETTING_KEY).delete(synchronize_session=False)
    AuditService.record(
        db,
        action="system.smtp_default_clear",
        entity_type="system",
        entity_id=SMTP_DEFAULT_SETTING_KEY,
        current_user=admin,
        summary="SMTP padrão local do app Desktop removido.",
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return {"cleared": True}


@router.post("/system/smtp-default/test")
def test_desktop_smtp_default(
    payload: DesktopSmtpTestRequest,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Testa autenticação e envio opcional do SMTP padrão no app Desktop Tauri."""
    if not is_desktop_smtp_ui_allowed(engine.dialect.name):
        raise HTTPException(
            status_code=403,
            detail="O teste de SMTP padrão local é habilitado apenas no aplicativo Desktop (Tauri).",
        )
    saved = EmailService.obter_defaults_sistema(db)
    host = (payload.smtp_host or saved.get("smtp_host") or "").strip()
    port = int(payload.smtp_port or saved.get("smtp_port") or 587)
    user = (payload.smtp_user or saved.get("smtp_user") or "").strip()
    from_addr = (payload.smtp_from or saved.get("smtp_from") or user).strip()
    tls = payload.smtp_tls if payload.smtp_tls is not None else bool(saved.get("smtp_tls", 1))
    pwd = (
        payload.smtp_password
        if (payload.smtp_password is not None and payload.smtp_password != "")
        else EmailService.obter_senha_padrao(db)
    )
    return EmailService.testar_config_smtp(
        host=host,
        port=port,
        user=user,
        password=pwd,
        from_addr=from_addr,
        tls=tls,
        destinatario_teste=payload.destinatario_teste,
    )


@router.post("/system/update/download")
def start_update_download(
    payload: UpdateDownloadRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Baixa a release mais recente em background para a pasta release/staging."""
    if is_self_update_disabled():
        raise HTTPException(status_code=403, detail="Auto-atualização desabilitada neste ambiente.")
    task_id = f"update_{os.urandom(4).hex()}"
    created_by = getattr(_admin, "username", None)
    background_tasks.add_task(_download_release_package, task_id, payload.version, created_by)
    AuditService.record(
        db,
        action="system.update_download",
        entity_type="system",
        entity_id=task_id,
        current_user=_admin,
        summary=f"Download de atualização iniciado (task={task_id}).",
        details={"task_id": task_id, "requested_version": payload.version},
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return {"task_id": task_id}


@router.post("/system/update/apply")
def apply_downloaded_update(
    payload: UpdateApplyRequest,
    request: Request,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Aplica a atualização já baixada e agenda o reinício do processo."""
    if is_self_update_disabled():
        raise HTTPException(status_code=403, detail="Auto-atualização desabilitada neste ambiente.")

    status = TaskStore.get_task(payload.task_id)
    if not status:
        raise HTTPException(status_code=404, detail="Task not found")

    staged_path = status.get("staged_path")
    if not staged_path:
        raise HTTPException(status_code=400, detail="Nenhuma atualização preparada para aplicar.")

    source_dir = Path(staged_path)
    if not source_dir.exists():
        raise HTTPException(status_code=404, detail="A pasta staged da atualização não existe mais.")

    created_by = getattr(_admin, "username", None)
    ip_addr = get_client_ip(request)
    TaskStore.set_task(
        payload.task_id,
        {
            "status": "running",
            "phase": "applying",
            "message": "Aplicando atualização no sistema...",
            "progress": 0,
        },
        kind="update_apply",
        created_by=created_by,
    )

    try:
        _copy_tree_transactional(source_dir, PROJECT_ROOT)
        TaskStore.update_task(
            payload.task_id,
            status="completed",
            phase="ready_to_restart",
            message="Atualização aplicada com sucesso. Reiniciando o programa...",
            progress=100,
            restart_required=True,
        )
        AuditService.record(
            db,
            action="system.update_apply",
            entity_type="system",
            entity_id=payload.task_id,
            current_user=_admin,
            summary=f"Atualização aplicada (versão={status.get('version') or 'desconhecida'}).",
            details={"task_id": payload.task_id, "version": status.get("version")},
            status="success",
            ip_address=ip_addr,
            commit=True,
        )

        thread = threading.Thread(target=_restart_self_after_delay, kwargs={"delay": 1.0}, daemon=True)
        thread.start()

        return {"message": "Atualização aplicada. O sistema será reiniciado em instantes."}
    except Exception as exc:
        logger.error("Falha ao aplicar atualização: %s", exc, exc_info=True)
        TaskStore.set_task(
            payload.task_id,
            {
                "status": "failed",
                "phase": "failed",
                "message": f"Falha ao aplicar atualização: {exc}",
                "progress": 0,
                "restart_required": False,
            },
            kind="update_apply",
            created_by=created_by,
        )
        AuditService.record(
            db,
            action="system.update_apply",
            entity_type="system",
            entity_id=payload.task_id,
            current_user=_admin,
            summary=f"Falha ao aplicar atualização (task={payload.task_id}).",
            details={"task_id": payload.task_id, "error": str(exc)},
            status="error",
            ip_address=ip_addr,
            commit=True,
        )
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/system/version")
def get_system_version():
    """Retorna a versão embutida lida do pyproject.toml e o changelog local sem consultar o GitHub."""
    return {
        "current_version": CURRENT_VERSION,
        "changelog": _read_local_changelog(CURRENT_VERSION),
    }


@router.get("/system/backups")
def list_system_backups(_admin: User = Depends(require_admin_user)):
    """Lista os backups rotativos locais salvos em `<data_dir>/backups/` (restrito a admin)."""
    return {"backups": list_local_backups()}


AUTO_BACKUP_SETTING_KEYS = {
    "enabled": "auto_backup_enabled",
    "interval_days": "auto_backup_interval_days",
    "retention": "auto_backup_retention",
    "last_run_at": "auto_backup_last_run_at",
    "last_filename": "auto_backup_last_filename",
}


class AutoBackupConfigRequest(BaseModel):
    enabled: bool = False
    interval_days: int = Field(7, ge=1, le=90)
    retention: int = Field(5, ge=1, le=30)


def _get_auto_backup_config(db: Session) -> Dict[str, Any]:
    from app.models import SystemSetting

    rows = (
        db.query(SystemSetting)
        .filter(SystemSetting.key.in_(list(AUTO_BACKUP_SETTING_KEYS.values())))
        .all()
    )
    vals = {r.key: r.value for r in rows}
    enabled = (vals.get(AUTO_BACKUP_SETTING_KEYS["enabled"]) or "0").strip() == "1"
    try:
        interval_days = max(1, min(90, int(vals.get(AUTO_BACKUP_SETTING_KEYS["interval_days"]) or "7")))
    except ValueError:
        interval_days = 7
    try:
        retention = max(1, min(30, int(vals.get(AUTO_BACKUP_SETTING_KEYS["retention"]) or "5")))
    except ValueError:
        retention = 5
    return {
        "enabled": enabled,
        "interval_days": interval_days,
        "retention": retention,
        "last_run_at": vals.get(AUTO_BACKUP_SETTING_KEYS["last_run_at"]) or None,
        "last_filename": vals.get(AUTO_BACKUP_SETTING_KEYS["last_filename"]) or None,
    }


def _set_system_setting_value(db: Session, key: str, value: str, updated_by: str = "system") -> None:
    from app.models import SystemSetting

    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row:
        row.value = value
        row.updated_by = updated_by
    else:
        db.add(SystemSetting(key=key, value=value, updated_by=updated_by))


def run_auto_backup_if_due(db: Session) -> Dict[str, Any]:
    """Executa backup automático agendado se habilitado e vencido o intervalo (retorna status)."""
    cfg = _get_auto_backup_config(db)
    if not cfg["enabled"]:
        return {"ran": False, "reason": "disabled"}

    now = dt.datetime.now(dt.UTC)
    last_raw = cfg.get("last_run_at")
    if last_raw:
        try:
            last_dt = dt.datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=dt.UTC)
            if (now - last_dt) < dt.timedelta(days=cfg["interval_days"]):
                return {"ran": False, "reason": "not_due"}
        except ValueError:
            pass

    zip_bytes, filename, _manifest = create_backup_zip(
        engine,
        include_certs=True,
        prefix="auto_backup_nfse",
        save_local_copy=True,
    )
    # Limpeza de retenção para backups automáticos excedentes
    backups_dir = get_data_dir() / "backups"
    if backups_dir.is_dir():
        auto_files = sorted(
            [p for p in backups_dir.glob("auto_backup_nfse_*.zip") if p.is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old_p in auto_files[cfg["retention"] :]:
            try:
                old_p.unlink(missing_ok=True)
            except Exception:
                pass

    _set_system_setting_value(db, AUTO_BACKUP_SETTING_KEYS["last_run_at"], now.isoformat(), "scheduler")
    _set_system_setting_value(db, AUTO_BACKUP_SETTING_KEYS["last_filename"], filename, "scheduler")
    db.commit()
    return {"ran": True, "filename": filename, "size_bytes": len(zip_bytes)}


@router.get("/system/auto-backup")
def get_auto_backup_settings(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Retorna a configuração do backup automático agendado (restrito a admin)."""
    return _get_auto_backup_config(db)


@router.put("/system/auto-backup")
def update_auto_backup_settings(
    req: AutoBackupConfigRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Atualiza a configuração do backup automático agendado (restrito a admin)."""
    _set_system_setting_value(db, AUTO_BACKUP_SETTING_KEYS["enabled"], "1" if req.enabled else "0", admin.username)
    _set_system_setting_value(db, AUTO_BACKUP_SETTING_KEYS["interval_days"], str(req.interval_days), admin.username)
    _set_system_setting_value(db, AUTO_BACKUP_SETTING_KEYS["retention"], str(req.retention), admin.username)
    db.commit()
    AuditService.record(
        db,
        action="system.auto_backup_config",
        entity_type="system",
        current_user=admin,
        summary=f"Backup automático {'ativado' if req.enabled else 'desativado'} (a cada {req.interval_days} dia(s), retenção {req.retention}).",
        details=req.model_dump(),
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return _get_auto_backup_config(db)


@router.post("/system/backup")
def create_system_backup(
    request: Request,
    include_certs: bool = Query(True, description="Incluir arquivos de certificados A1 no pacote ZIP"),
    x_backup_password: str | None = Header(None, alias="X-Backup-Password"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Gera e baixa backup portátil (.zip ou .nfsebak cifrado AES-256-GCM) sem incluir `.env` ou chaves mestras."""
    import io

    zip_bytes, filename, manifest = create_backup_zip(
        engine,
        include_certs=include_certs,
        prefix="backup_nfse",
        save_local_copy=True,
        password=x_backup_password,
    )
    AuditService.record(
        db,
        action="system.backup",
        entity_type="system",
        entity_id=filename,
        current_user=admin,
        summary=f"Backup do sistema gerado ({filename}, {len(zip_bytes)} bytes, cifrado={manifest.get('encrypted')}).",
        details={
            "filename": filename,
            "size_bytes": len(zip_bytes),
            "includes_certs": include_certs,
            "encrypted": bool(manifest.get("encrypted")),
            "table_counts": manifest.get("table_counts"),
        },
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    media_type = "application/octet-stream" if manifest.get("encrypted") else "application/zip"
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/system/restore")
async def restore_system_backup(
    request: Request,
    file: UploadFile = File(...),
    password: str | None = Form(None),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Restaura um backup ZIP (ou .nfsebak cifrado AES-256-GCM) com validação anti-Zip-Slip e snapshot pré-restore."""
    chunks = bytearray()
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        chunks.extend(chunk)
        if len(chunks) > MAX_RESTORE_ZIP_BYTES:
            raise HTTPException(status_code=413, detail="Arquivo de backup excede o limite de 100 MB.")

    # Encerra eventual transação de leitura da sessão ORM antes da restauração transacional em conexão dedicada
    admin_id = getattr(admin, "id", None)
    admin_username = getattr(admin, "username", None)
    admin_role = getattr(admin, "role", "admin")
    db.rollback()

    result = restore_backup_zip(engine, bytes(chunks), password=password)
    db.expire_all()

    actor_snapshot = User(id=admin_id, username=admin_username, role=admin_role, is_active=1)
    AuditService.record(
        db,
        action="system.restore",
        entity_type="system",
        entity_id=file.filename or "upload.zip",
        current_user=actor_snapshot,
        summary=f"Backup restaurado a partir de '{file.filename or 'upload.zip'}' (pré-backup: {result.get('pre_restore_backup')}).",
        details=result,
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return result


@router.get("/system/list-folders")
def list_folders(path: str | None = None, _admin: User = Depends(require_admin_user)):
    """Listar diretórios para navegação de pastas (confinado a `downloads_dir` salvo opt-in explícito)."""
    try:
        downloads_root = get_downloads_dir().resolve()
        downloads_root.mkdir(parents=True, exist_ok=True)
        allow_outside = (os.getenv("NFSE_ALLOW_CUSTOM_CLIENT_SAVE_PATH") or "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        if path:
            if "\x00" in path:
                raise HTTPException(status_code=400, detail="Caminho de diretório inválido.")
            candidate = Path(path).resolve()
            if not allow_outside and not candidate.is_relative_to(downloads_root):
                raise HTTPException(
                    status_code=403,
                    detail="Navegação restrita ao diretório de downloads configurado no servidor.",
                )
            target_path = candidate if (candidate.exists() and candidate.is_dir()) else downloads_root
        else:
            target_path = downloads_root

        items = []
        can_go_up = target_path.parent != target_path and (
            allow_outside or target_path.parent.is_relative_to(downloads_root)
        )
        if can_go_up:
            items.append(
                {
                    "name": ".. (Subir Nível)",
                    "path": str(target_path.parent),
                    "is_up": True,
                }
            )

        for item in target_path.iterdir():
            try:
                if item.is_dir() and not item.name.startswith("."):
                    items.append(
                        {
                            "name": item.name,
                            "path": str(item.resolve()),
                            "is_up": False,
                        }
                    )
            except (PermissionError, OSError):
                continue

        return {
            "current": str(target_path.resolve()),
            "folders": sorted(items, key=lambda x: (not x.get("is_up", False), x["name"].lower())),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Erro ao listar pastas: %s", e, exc_info=True)
        return {"error": str(e), "folders": []}


@router.get("/system/diagnostics/export")
def export_system_diagnostics_lgpd(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Exporta pacote ZIP de diagnóstico técnico para suporte com anonimização LGPD (sem .env, chaves, .pfx ou PII)."""
    from app.core.lgpd import anonymize_payload_lgpd, anonymize_text_lgpd, mask_ip, mask_name
    from app.core.security import audit_secret_configuration
    from app.models import AuditLog, BackgroundTask, BatchImport, Client, Customer, Invoice, ServiceItem

    db_dialect = engine.dialect.name
    sched_status = SchedulerService.get_status()
    sec_status = audit_secret_configuration()

    env_summary = {
        "exported_at": dt.datetime.now(dt.UTC).isoformat(),
        "version": CURRENT_VERSION,
        "deployment_mode": get_deployment_mode(db_dialect),
        "database_dialect": db_dialect,
        "security_keys_ok": bool(sec_status.get("ok")),
        "security_strict_mode": bool(sec_status.get("strict_mode")),
        "scheduler": {
            "enabled": bool(sched_status.get("enabled")),
            "is_leader": bool(sched_status.get("is_leader")),
            "backend": sched_status.get("lock_backend"),
        },
        "counts": {
            "clients": db.query(Client).count(),
            "customers": db.query(Customer).count(),
            "service_items": db.query(ServiceItem).count(),
            "invoices": db.query(Invoice).count(),
            "batch_imports": db.query(BatchImport).count(),
            "audit_logs": db.query(AuditLog).count(),
        },
    }

    audit_rows = db.query(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(500).all()
    audit_payload = []
    for log in audit_rows:
        parsed_details = None
        if log.details_json:
            try:
                parsed_details = json.loads(log.details_json)
            except Exception:
                parsed_details = {"raw": log.details_json}
        audit_payload.append(
            {
                "id": log.id,
                "created_at": log.created_at.isoformat() if log.created_at else None,
                "actor_username": mask_name(log.actor_username) if log.actor_username else None,
                "actor_role": log.actor_role,
                "action": log.action,
                "entity_type": log.entity_type,
                "entity_id": anonymize_text_lgpd(str(log.entity_id or "")),
                "status": log.status,
                "ip_address": mask_ip(log.ip_address) if log.ip_address else None,
                "summary": anonymize_text_lgpd(log.summary or ""),
                "details": anonymize_payload_lgpd(parsed_details),
            }
        )

    task_rows = db.query(BackgroundTask).order_by(BackgroundTask.updated_at.desc()).limit(50).all()
    tasks_payload = []
    for t in task_rows:
        parsed_res = None
        if getattr(t, "result_json", None):
            try:
                parsed_res = json.loads(t.result_json)
            except Exception:
                parsed_res = {"raw": t.result_json}
        tasks_payload.append(
            {
                "id": t.id,
                "status": t.status,
                "progress": t.progress,
                "message": anonymize_text_lgpd(t.message or ""),
                "updated_at": t.updated_at.isoformat() if t.updated_at else None,
                "result": anonymize_payload_lgpd(parsed_res),
            }
        )

    log_file = get_data_dir() / "logs" / "nfse_manager.log"
    if log_file.is_file():
        try:
            raw_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-1000:]
            sanitized_log = "\n".join(anonymize_text_lgpd(line) for line in raw_lines)
        except Exception as exc:
            sanitized_log = f"Não foi possível ler o arquivo de log: {exc}"
    else:
        sanitized_log = "Arquivo de log persistente ainda sem entradas."

    readme_lgpd = (
        "NFSe Manager Pro — Pacote de Diagnóstico para Suporte (Anonimizado LGPD)\n"
        "=======================================================================\n"
        "- Nenhum arquivo .env, senha, certificado .pfx, token JWT ou chave criptográfica foi incluído.\n"
        "- CPF, CNPJ, e-mails, telefones, endereços IP e nomes de operadores/empresas foram mascarados.\n"
        "- Conteúdo: environment_lgpd.json, audit_logs_lgpd.json, recent_tasks_lgpd.json e application_lgpd.log.\n"
    )

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README_LGPD.txt", readme_lgpd)
        zf.writestr("environment_lgpd.json", json.dumps(env_summary, ensure_ascii=False, indent=2))
        zf.writestr("audit_logs_lgpd.json", json.dumps(audit_payload, ensure_ascii=False, indent=2))
        zf.writestr("recent_tasks_lgpd.json", json.dumps(tasks_payload, ensure_ascii=False, indent=2))
        zf.writestr("application_lgpd.log", sanitized_log)
    zip_buf.seek(0)

    AuditService.record(
        db,
        action="system.diagnostics_export",
        entity_type="system",
        current_user=admin,
        summary=f"Pacote de diagnóstico LGPD exportado ({len(audit_payload)} auditorias, {len(tasks_payload)} tarefas).",
        details={"audit_count": len(audit_payload), "tasks_count": len(tasks_payload)},
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )

    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d_%H%M%S")
    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=nfse_diagnostico_lgpd_{stamp}.zip"},
    )

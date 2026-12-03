"""Router de Clientes - CRUD de clientes NFSe."""

import datetime
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, Form, UploadFile, File, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.permissions import (
    assert_client_manager_or_admin,
    filter_query_by_allowed_clients,
    grant_client_access,
    is_admin_user,
)
from app.api.routers.auth import get_current_user
from app.constants import (
    DEFAULT_AMBIENTE,
    DEFAULT_CODIGO_MUNICIPIO,
    DEFAULT_REGIME_APURACAO_SN,
    DEFAULT_REGIME_ESPECIAL,
    DEFAULT_REGIME_TRIBUTARIO,
    DEFAULT_SERIE_DPS,
    DEFAULT_UF,
)
from app.core.config import (
    BACKEND_DIR,
    allow_operator_create_client,
    get_certs_dir,
    get_data_dir,
    get_downloads_dir,
    is_desktop_smtp_ui_allowed,
    resolve_storage_path,
    to_storage_relative_path,
)
from app.core.security import ensure_restrictive_permissions, read_pfx_bytes, write_encrypted_pfx
from app.database import engine, get_db
from app.models import BatchImport, BatchImportItem, Client, Invoice, User
from app.schemas import ClientResponse
from app.services.audit_service import AuditService, get_client_ip
from app.services.email_service import EmailService
from pynfse.adn import DpsSigner

logger = logging.getLogger(__name__)

CERTIFICADOS_DIR = get_certs_dir()
DOWNLOADS_DIR = get_downloads_dir()


def _normalize_cnpj_key(raw: Optional[str]) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", (raw or "")).upper()


def _is_within_root(target: Path, root: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def _validate_client_save_path(
    raw_save_path: Optional[str],
    current_user: User,
    existing_save_path: Optional[str] = None,
) -> Optional[str]:
    """Restringe `save_path` do servidor a administradores e a subpastas válidas dentro de `NFSE_DOWNLOADS_DIR`."""
    if raw_save_path is None:
        return None
    if "\x00" in raw_save_path:
        raise HTTPException(status_code=400, detail="Caminho de salvamento inválido.")

    cleaned = raw_save_path.strip()
    existing_cleaned = (existing_save_path or "").strip()

    if cleaned == existing_cleaned:
        return cleaned

    if getattr(current_user, "role", None) != "admin":
        raise HTTPException(
            status_code=403,
            detail="Apenas administradores podem definir ou alterar o diretório de salvamento no servidor.",
        )

    if not cleaned:
        return ""

    if ".." in Path(cleaned.replace("\\", "/")).parts:
        raise HTTPException(status_code=400, detail="Caminho de salvamento inválido (traversal não permitido).")

    downloads_root = get_downloads_dir()
    allow_custom_outside = (os.getenv("NFSE_ALLOW_CUSTOM_CLIENT_SAVE_PATH") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    resolved = resolve_storage_path(cleaned, kind="downloads")
    if resolved is None:
        return ""

    if cleaned.strip("/\\").lower() == "downloads" or resolved.resolve() == downloads_root.resolve():
        raise HTTPException(
            status_code=400,
            detail=(
                "Não é permitido definir a pasta raiz de downloads como diretório exclusivo da empresa. "
                "Informe ou crie uma subpasta dedicada (ex: cnpj_empresa)."
            ),
        )

    if _is_within_root(resolved, downloads_root):
        return to_storage_relative_path(resolved, "downloads")

    if allow_custom_outside:
        return cleaned

    raise HTTPException(
        status_code=400,
        detail=(
            f"O diretório do cliente deve estar dentro da pasta de downloads do servidor ({downloads_root}). "
            "Para espelhar em sua máquina local, utilize a opção 'Pasta Local' em Notas Fiscais."
        ),
    )


MAX_CERT_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_CERT_EXTENSIONS = {".pfx", ".p12"}


def salvar_arquivo_certificado(cert_file: UploadFile, cnpj: str) -> Optional[str]:
    """
    Valida e salva com segurança o arquivo de certificado A1 (`.pfx`/`.p12`) do cliente em uma pasta
    dedicada por CNPJ, com limite de tamanho (5 MB), cifragem em repouso e permissões restritas (`0600`).
    """
    if not cert_file or not cert_file.filename:
        return None

    raw_filename = Path(cert_file.filename).name
    ext = Path(raw_filename).suffix.lower()
    if ext not in ALLOWED_CERT_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Formato de certificado inválido. Envie apenas arquivos .pfx ou .p12.",
        )

    # Lê em blocos com limite máximo para evitar DoS por upload gigante
    chunks = bytearray()
    while True:
        chunk = cert_file.file.read(256 * 1024)
        if not chunk:
            break
        chunks.extend(chunk)
        if len(chunks) > MAX_CERT_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="O arquivo de certificado excede o limite máximo permitido de 5 MB.",
            )
    if not chunks:
        raise HTTPException(status_code=400, detail="O arquivo de certificado enviado está vazio.")

    certs_dir = get_certs_dir()
    certs_dir.mkdir(parents=True, exist_ok=True)
    ensure_restrictive_permissions(certs_dir, is_dir=True)

    safe_cnpj = _normalize_cnpj_key(cnpj)
    if not safe_cnpj:
        safe_cnpj = "cliente_sem_cnpj"

    client_cert_dir = certs_dir / safe_cnpj
    client_cert_dir.mkdir(parents=True, exist_ok=True)
    ensure_restrictive_permissions(client_cert_dir, is_dir=True)

    safe_filename = "".join(c for c in raw_filename if c.isalnum() or c in "._- ")
    if safe_filename.strip(". ") in ("", ".", "..") or Path(safe_filename).suffix.lower() not in ALLOWED_CERT_EXTENSIONS:
        safe_filename = f"certificado{ext}"

    cert_file_path = client_cert_dir / safe_filename
    write_encrypted_pfx(cert_file_path, bytes(chunks))

    # Limpa certificados anteriores somente após a gravação atômica do novo arquivo
    for existing_file in client_cert_dir.iterdir():
        if existing_file.is_file() and existing_file.resolve() != cert_file_path.resolve():
            try:
                existing_file.unlink(missing_ok=True)
            except Exception as e:
                logger.warning(f"Erro ao remover certificado anterior {existing_file}: {e}")

    # Limpa também possíveis certificados legados na raiz de certs_dir
    for legacy in certs_dir.glob(f"{safe_cnpj}_*"):
        if legacy.is_file():
            try:
                legacy.unlink(missing_ok=True)
            except Exception:
                pass

    return to_storage_relative_path(cert_file_path, "certs")


def extrair_metadados_certificado_pfx(
    cert_path: Optional[str], cert_password: Optional[str]
) -> tuple[Optional[datetime.datetime], Optional[str]]:
    """Inspeciona o arquivo .pfx A1 (cifrado ou legado) em memória e retorna `(cert_valid_until_utc, cert_subject)`."""
    resolved = resolve_storage_path(cert_path, kind="certs")
    if not resolved or not resolved.is_file():
        return None, None
    try:
        pfx_bytes = read_pfx_bytes(resolved)
        signer = DpsSigner(pfx_data=pfx_bytes, pfx_password=cert_password or "")
        cert = getattr(signer, "certificate", None) or getattr(signer, "_certificate", None)
        if cert is None:
            return None, None
        valid_until = getattr(cert, "not_valid_after_utc", None) or getattr(cert, "not_valid_after", None)
        if valid_until and valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=datetime.UTC)
        subject_str = cert.subject.rfc4514_string() if hasattr(cert, "subject") else None
        return valid_until, subject_str
    except Exception as exc:
        logger.debug(f"Não foi possível extrair validade do certificado {cert_path}: {exc}")
        return None, None


def remover_arquivos_e_pastas_cliente(client: Client, invoices: List[Invoice]) -> Dict[str, Any]:
    """
    Remove todos os arquivos físicos e pastas vinculados ao cliente:
    - Certificados (pasta específica por CNPJ e arquivos legados)
    - Arquivos das notas fiscais (XMLs, PDFs, DPS e eventos)
    - Pastas de downloads do cliente em downloads/{CNPJ} ou com o nome da empresa
    - Pasta dedicada de downloads se client.save_path for exclusivo
    """
    safe_cnpj = _normalize_cnpj_key(client.cnpj)
    arquivos_removidos = 0
    pastas_removidas: List[str] = []
    certs_dir = get_certs_dir()
    downloads_dir = get_downloads_dir()

    # 1. Remover arquivos individuais vinculados às notas fiscais
    for inv in invoices:
        for attr in ("xml_path", "pdf_path", "xml_dps_path", "xml_evento_path"):
            path_str = getattr(inv, attr, None)
            if path_str:
                p = resolve_storage_path(path_str, kind="downloads")
                if p and p.is_file():
                    try:
                        p.unlink(missing_ok=True)
                        arquivos_removidos += 1
                    except Exception as e:
                        logger.warning(f"Erro ao remover arquivo de nota fiscal {p}: {e}")

    # 2. Remover diretório e arquivos de certificados
    if safe_cnpj:
        client_cert_dir = certs_dir / safe_cnpj
        if client_cert_dir.exists() and client_cert_dir.is_dir():
            try:
                shutil.rmtree(client_cert_dir, ignore_errors=True)
                pastas_removidas.append(str(client_cert_dir))
            except Exception as e:
                logger.warning(f"Erro ao remover diretório de certificados {client_cert_dir}: {e}")

        # Limpar certificados legados salvos na raiz de certs_dir
        for legacy in certs_dir.glob(f"{safe_cnpj}_*"):
            if legacy.is_file():
                try:
                    legacy.unlink(missing_ok=True)
                    arquivos_removidos += 1
                except Exception:
                    pass

    if client.cert_path:
        cp = resolve_storage_path(client.cert_path, kind="certs")
        if cp and cp.is_file():
            try:
                cp.unlink(missing_ok=True)
                arquivos_removidos += 1
            except Exception:
                pass

    # 3. Remover diretórios de downloads do cliente em downloads_dir
    if downloads_dir.exists():
        alvos = set()
        if safe_cnpj:
            alvos.add(safe_cnpj)
        if client.cnpj:
            alvos.add(client.cnpj.strip())
        if client.razao_social:
            alvos.add(client.razao_social.strip())

        for item in downloads_dir.iterdir():
            if item.is_dir():
                clean_name = item.name.strip()
                # Verifica se é a pasta do cliente (por CNPJ, razão social ou prefixo)
                if clean_name in alvos or (safe_cnpj and clean_name.startswith(safe_cnpj)):
                    try:
                        shutil.rmtree(item, ignore_errors=True)
                        pastas_removidas.append(str(item))
                    except Exception as e:
                        logger.warning(f"Erro ao remover pasta de download {item}: {e}")

    # 4. Se client.save_path foi configurado de forma personalizada e dedicada ao cliente
    if client.save_path:
        sp = resolve_storage_path(client.save_path, kind="downloads")
        # Proteção estrita contra remoção de diretórios protegidos do sistema ou do app
        diretorios_protegidos = {
            p.resolve()
            for p in (
                BACKEND_DIR,
                get_data_dir(),
                downloads_dir,
                certs_dir,
                Path("/"),
                Path.home(),
                BACKEND_DIR.parent,
            )
            if p.exists()
        }
        if (
            sp
            and sp.exists()
            and sp.is_dir()
            and sp.resolve() not in diretorios_protegidos
            and (safe_cnpj in sp.name or (client.razao_social and client.razao_social.strip() in sp.name))
        ):
            try:
                shutil.rmtree(sp, ignore_errors=True)
                pastas_removidas.append(str(sp))
            except Exception as e:
                logger.warning(f"Erro ao remover pasta de download personalizada {sp}: {e}")

    return {
        "arquivos_removidos": arquivos_removidos,
        "pastas_removidas": pastas_removidas,
    }


router = APIRouter(prefix="/api/clients", tags=["clients"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=List[ClientResponse])
def list_clients(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Listar as empresas cadastradas acessíveis ao usuário autenticado."""
    query = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user)
    return query.all()


@router.get("/certificados/alertas")
def get_certificate_alerts(
    dias_aviso: int = Query(30, ge=1, le=365, description="Quantidade de dias para alerta preventivo de vencimento"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lista os certificados A1 vencidos, prestes a vencer (<= dias_aviso) e válidos das empresas acessíveis."""
    clients = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user).all()
    vencidos = []
    expirando = []
    validos = []
    alterou_banco = False

    for c in clients:
        resolved_cert = resolve_storage_path(c.cert_path, kind="certs") if c.cert_path else None
        if resolved_cert and c.cert_valid_until is None and resolved_cert.is_file():
            v_dt, subj = extrair_metadados_certificado_pfx(c.cert_path, c.cert_password)
            if v_dt:
                c.cert_valid_until = v_dt
                c.cert_subject = subj
                db.add(c)
                alterou_banco = True

        dias = c.dias_para_vencer
        if dias is None:
            continue

        item = {
            "client_id": c.id,
            "cnpj": c.cnpj,
            "razao_social": c.razao_social,
            "cert_valid_until": c.cert_valid_until.isoformat() if c.cert_valid_until else None,
            "cert_subject": c.cert_subject,
            "dias_para_vencer": dias,
            "status_certificado": "vencido" if dias <= 0 else ("expirando" if dias <= dias_aviso else "valido"),
        }
        if dias <= 0:
            vencidos.append(item)
        elif dias <= dias_aviso:
            expirando.append(item)
        else:
            validos.append(item)

    if alterou_banco:
        db.commit()

    return {
        "dias_aviso": dias_aviso,
        "total_monitorados": len(vencidos) + len(expirando) + len(validos),
        "total_vencidos": len(vencidos),
        "total_expirando": len(expirando),
        "vencidos": vencidos,
        "expirando": expirando,
        "validos": validos,
    }


@router.get("/smtp/padrao")
def get_smtp_padrao_env(db: Session = Depends(get_db)):
    """Retorna as configurações SMTP padrão (.env ou banco local no app Tauri Desktop, sem expor a senha)."""
    cfg = EmailService.obter_defaults_sistema(db)
    return {
        **cfg,
        "desktop_smtp_ui_enabled": is_desktop_smtp_ui_allowed(engine.dialect.name),
    }


@router.post("", response_model=ClientResponse)
def create_client(
    request: Request,
    cnpj: str = Form(...),
    razao_social: str = Form(...),
    username: str = Form(""),
    password: str = Form(""),
    description: str = Form(""),
    cert_password: str = Form(""),
    save_path: Optional[str] = Form(None),
    path_structure: Optional[str] = Form(None),
    inscricao_municipal: Optional[str] = Form(None),
    codigo_municipio: Optional[str] = Form(DEFAULT_CODIGO_MUNICIPIO),
    uf: Optional[str] = Form(DEFAULT_UF),
    cep: Optional[str] = Form(None),
    logradouro: Optional[str] = Form(None),
    numero: Optional[str] = Form(None),
    complemento: Optional[str] = Form(None),
    bairro: Optional[str] = Form(None),
    telefone: Optional[str] = Form(None),
    email: Optional[str] = Form(None),
    regime_tributario: Optional[str] = Form(DEFAULT_REGIME_TRIBUTARIO),
    regime_apuracao_sn: Optional[str] = Form(DEFAULT_REGIME_APURACAO_SN),
    regime_especial: Optional[str] = Form(DEFAULT_REGIME_ESPECIAL),
    serie_dps_padrao: Optional[str] = Form(DEFAULT_SERIE_DPS),
    ultimo_numero_dps: Optional[int] = Form(0),
    ambiente_padrao: Optional[str] = Form(DEFAULT_AMBIENTE),
    ultimo_nsu_adn: Optional[int] = Form(0),
    smtp_host: Optional[str] = Form(None),
    smtp_port: Optional[int] = Form(587),
    smtp_user: Optional[str] = Form(None),
    smtp_password: Optional[str] = Form(None),
    smtp_from: Optional[str] = Form(None),
    smtp_tls: Optional[int] = Form(1),
    enviar_email_automatico: Optional[int] = Form(0),
    email_assunto_template: Optional[str] = Form(None),
    email_corpo_template: Optional[str] = Form(None),
    usar_smtp_padrao: bool = Form(False),
    cert_file: UploadFile = File(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Criar novo cliente com certificado e dados fiscais opcionais."""
    if not is_admin_user(current_user) and not allow_operator_create_client(engine.dialect.name):
        raise HTTPException(
            status_code=403,
            detail="Apenas administradores podem cadastrar novas empresas no sistema.",
        )

    raw_cnpj = (cnpj or "").strip()
    norm_cnpj = _normalize_cnpj_key(raw_cnpj)
    if not norm_cnpj:
        raise HTTPException(status_code=400, detail="CNPJ é obrigatório.")

    existing_clients = db.query(Client.id, Client.cnpj).all()
    for _existing_id, existing_cnpj in existing_clients:
        existing_raw = (existing_cnpj or "").strip()
        if existing_raw == raw_cnpj or _normalize_cnpj_key(existing_raw) == norm_cnpj:
            raise HTTPException(
                status_code=409,
                detail=f"Já existe uma empresa cadastrada com o CNPJ '{raw_cnpj}'.",
            )

    validated_save_path = _validate_client_save_path(save_path, current_user) or ""
    cert_path = salvar_arquivo_certificado(cert_file, raw_cnpj)
    cert_valid_until, cert_subject = extrair_metadados_certificado_pfx(cert_path, cert_password)

    if usar_smtp_padrao:
        defaults = EmailService.obter_defaults_sistema(db)
        smtp_host = smtp_host or defaults["smtp_host"] or None
        smtp_port = smtp_port if smtp_port is not None else defaults["smtp_port"]
        smtp_user = smtp_user or defaults["smtp_user"] or None
        smtp_from = smtp_from or defaults["smtp_from"] or None
        if not smtp_password:
            smtp_password = EmailService.obter_senha_padrao(db) or None
        if not email and smtp_from:
            email = smtp_from

    db_client = Client(
        cnpj=raw_cnpj,
        razao_social=razao_social,
        username=username,
        password=password,
        description=description,
        cert_password=cert_password,
        cert_path=cert_path or "",
        cert_valid_until=cert_valid_until,
        cert_subject=cert_subject,
        save_path=validated_save_path,
        path_structure=path_structure or "",
        inscricao_municipal=inscricao_municipal,
        codigo_municipio=codigo_municipio or DEFAULT_CODIGO_MUNICIPIO,
        uf=uf or DEFAULT_UF,
        cep=cep,
        logradouro=logradouro,
        numero=numero,
        complemento=complemento,
        bairro=bairro,
        telefone=telefone,
        email=email,
        regime_tributario=regime_tributario or DEFAULT_REGIME_TRIBUTARIO,
        regime_apuracao_sn=regime_apuracao_sn or DEFAULT_REGIME_APURACAO_SN,
        regime_especial=regime_especial or DEFAULT_REGIME_ESPECIAL,
        serie_dps_padrao=serie_dps_padrao or DEFAULT_SERIE_DPS,
        ultimo_numero_dps=ultimo_numero_dps or 0,
        ambiente_padrao=ambiente_padrao or DEFAULT_AMBIENTE,
        ultimo_nsu_adn=ultimo_nsu_adn or 0,
        smtp_host=smtp_host,
        smtp_port=smtp_port if smtp_port is not None else 587,
        smtp_user=smtp_user,
        smtp_password=smtp_password,
        smtp_from=smtp_from,
        smtp_tls=smtp_tls if smtp_tls is not None else 1,
        enviar_email_automatico=enviar_email_automatico or 0,
        email_assunto_template=(email_assunto_template or "").strip() or None,
        email_corpo_template=(email_corpo_template or "").strip() or None,
    )
    try:
        db.add(db_client)
        db.flush()
        if not is_admin_user(current_user) and getattr(current_user, "id", None):
            grant_client_access(db, current_user.id, db_client.id, access_level="manager")
        AuditService.record(
            db,
            action="client.create",
            entity_type="client",
            entity_id=db_client.id,
            client_id=db_client.id,
            current_user=current_user,
            summary=f"Empresa '{db_client.razao_social}' ({db_client.cnpj}) cadastrada.",
            details={
                "cnpj": db_client.cnpj,
                "razao_social": db_client.razao_social,
                "ambiente_padrao": db_client.ambiente_padrao,
                "has_cert": bool(cert_path),
                "save_path": validated_save_path,
            },
            status="success",
            ip_address=get_client_ip(request),
            commit=False,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Já existe uma empresa cadastrada com este CNPJ.",
        ) from exc
    db.refresh(db_client)
    return db_client


@router.delete("/{client_id}")
def delete_client(
    client_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Remove o cliente, todas as suas notas associadas no banco de dados e todos os
    arquivos físicos (certificados e downloads) no servidor.
    """
    assert_client_manager_or_admin(
        db,
        current_user,
        client_id,
        detail="Apenas administradores ou o gestor da empresa podem excluí-la.",
    )

    db_client = db.query(Client).filter(Client.id == client_id).first()
    if not db_client:
        raise HTTPException(status_code=404, detail="Client not found")

    invoices = db.query(Invoice).filter(Invoice.client_id == client_id).all()

    # 1. Deletar arquivos físicos e pastas do cliente (certificados e downloads)
    info_remocao = remover_arquivos_e_pastas_cliente(db_client, invoices)
    snapshot = {
        "deleted_client_id": client_id,
        "cnpj": db_client.cnpj,
        "razao_social": db_client.razao_social,
        "notas_excluidas": len(invoices),
        "arquivos_removidos": info_remocao["arquivos_removidos"],
    }

    # 2. Desvincular e limpar lotes de importação e fila de emissão associados (integridade FK PostgreSQL)
    from app.models import EmissionQueue

    inv_ids = [inv.id for inv in invoices if inv.id is not None]
    if inv_ids:
        db.query(BatchImportItem).filter(BatchImportItem.invoice_id.in_(inv_ids)).update(
            {BatchImportItem.invoice_id: None},
            synchronize_session=False,
        )
        db.query(EmissionQueue).filter(EmissionQueue.invoice_id.in_(inv_ids)).update(
            {EmissionQueue.invoice_id: None},
            synchronize_session=False,
        )
    db.query(EmissionQueue).filter(EmissionQueue.client_id == client_id).delete(synchronize_session=False)
    batch_ids = [b[0] for b in db.query(BatchImport.id).filter(BatchImport.client_id == client_id).all()]
    if batch_ids:
        db.query(BatchImportItem).filter(BatchImportItem.batch_id.in_(batch_ids)).delete(synchronize_session=False)
        db.query(BatchImport).filter(BatchImport.id.in_(batch_ids)).delete(synchronize_session=False)

    # 3. Deletar notas associadas no banco de dados
    for inv in invoices:
        db.delete(inv)

    # 4. Deletar cliente no banco de dados
    db.delete(db_client)
    db.commit()

    AuditService.record(
        db,
        action="client.delete",
        entity_type="client",
        entity_id=client_id,
        client_id=None,
        current_user=current_user,
        summary=f"Empresa '{snapshot['razao_social']}' ({snapshot['cnpj']}) excluída.",
        details=snapshot,
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )

    return {
        "message": "Cliente, configurações, notas e arquivos físicos excluídos com sucesso.",
        "client_id": client_id,
        "notas_excluidas": snapshot["notas_excluidas"],
        "arquivos_removidos": info_remocao["arquivos_removidos"],
        "pastas_removidas": info_remocao["pastas_removidas"],
    }


@router.put("/{client_id}", response_model=ClientResponse)
def update_client(
    client_id: int,
    request: Request,
    razao_social: Optional[str] = Form(None),
    username: Optional[str] = Form(None),
    password: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    cert_password: Optional[str] = Form(None),
    save_path: Optional[str] = Form(None),
    path_structure: Optional[str] = Form(None),
    inscricao_municipal: Optional[str] = Form(None),
    codigo_municipio: Optional[str] = Form(None),
    uf: Optional[str] = Form(None),
    cep: Optional[str] = Form(None),
    logradouro: Optional[str] = Form(None),
    numero: Optional[str] = Form(None),
    complemento: Optional[str] = Form(None),
    bairro: Optional[str] = Form(None),
    telefone: Optional[str] = Form(None),
    email: Optional[str] = Form(None),
    regime_tributario: Optional[str] = Form(None),
    regime_apuracao_sn: Optional[str] = Form(None),
    regime_especial: Optional[str] = Form(None),
    serie_dps_padrao: Optional[str] = Form(None),
    ultimo_numero_dps: Optional[int] = Form(None),
    ambiente_padrao: Optional[str] = Form(None),
    ultimo_nsu_adn: Optional[int] = Form(None),
    smtp_host: Optional[str] = Form(None),
    smtp_port: Optional[int] = Form(None),
    smtp_user: Optional[str] = Form(None),
    smtp_password: Optional[str] = Form(None),
    smtp_from: Optional[str] = Form(None),
    smtp_tls: Optional[int] = Form(None),
    enviar_email_automatico: Optional[int] = Form(None),
    email_assunto_template: Optional[str] = Form(None),
    email_corpo_template: Optional[str] = Form(None),
    usar_smtp_padrao: bool = Form(False),
    cert_file: UploadFile = File(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Atualizar dados do cliente."""
    assert_client_manager_or_admin(
        db,
        current_user,
        client_id,
        detail="Apenas administradores ou gestores vinculados à empresa podem alterar seus dados.",
    )
    db_client = db.query(Client).filter(Client.id == client_id).first()
    if not db_client:
        raise HTTPException(status_code=404, detail="Client not found")

    if save_path is not None:
        save_path = _validate_client_save_path(save_path, current_user, existing_save_path=db_client.save_path)

    if usar_smtp_padrao:
        defaults = EmailService.obter_defaults_sistema(db)
        smtp_host = smtp_host or defaults["smtp_host"] or None
        smtp_port = smtp_port if smtp_port is not None else defaults["smtp_port"]
        smtp_user = smtp_user or defaults["smtp_user"] or None
        smtp_from = smtp_from or defaults["smtp_from"] or None
        if not smtp_password:
            smtp_password = EmailService.obter_senha_padrao(db) or None
        if not email and smtp_from:
            email = smtp_from

    update_fields = {
        "razao_social": razao_social,
        "username": username,
        "password": password,
        "description": description,
        "cert_password": cert_password,
        "save_path": save_path,
        "path_structure": path_structure,
        "inscricao_municipal": inscricao_municipal,
        "codigo_municipio": codigo_municipio,
        "uf": uf,
        "cep": cep,
        "logradouro": logradouro,
        "numero": numero,
        "complemento": complemento,
        "bairro": bairro,
        "telefone": telefone,
        "email": email,
        "regime_tributario": regime_tributario,
        "regime_apuracao_sn": regime_apuracao_sn,
        "regime_especial": regime_especial,
        "serie_dps_padrao": serie_dps_padrao,
        "ultimo_numero_dps": ultimo_numero_dps,
        "ambiente_padrao": ambiente_padrao,
        "ultimo_nsu_adn": ultimo_nsu_adn,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_user": smtp_user,
        "smtp_password": smtp_password,
        "smtp_from": smtp_from,
        "smtp_tls": smtp_tls,
        "enviar_email_automatico": enviar_email_automatico,
    }
    changed_fields: List[str] = []
    for field, value in update_fields.items():
        if value is not None:
            if field in ("password", "cert_password", "smtp_password") and value == "":
                continue
            setattr(db_client, field, value)
            changed_fields.append(field)

    if email_assunto_template is not None:
        db_client.email_assunto_template = email_assunto_template.strip() or None
        changed_fields.append("email_assunto_template")
    if email_corpo_template is not None:
        db_client.email_corpo_template = email_corpo_template.strip() or None
        changed_fields.append("email_corpo_template")

    saved_cert_path = salvar_arquivo_certificado(cert_file, db_client.cnpj)
    if saved_cert_path:
        db_client.cert_path = saved_cert_path
    cert_password_updated = cert_password is not None and cert_password != ""
    if saved_cert_path or cert_password_updated:
        v_dt, subj = extrair_metadados_certificado_pfx(db_client.cert_path, db_client.cert_password)
        db_client.cert_valid_until = v_dt
        db_client.cert_subject = subj

    ip_addr = get_client_ip(request)
    if saved_cert_path:
        AuditService.record(
            db,
            action="client.cert_update",
            entity_type="client",
            entity_id=db_client.id,
            client_id=db_client.id,
            current_user=current_user,
            summary=f"Certificado digital A1 atualizado para '{db_client.razao_social}'.",
            details={
                "cert_subject": db_client.cert_subject,
                "cert_valid_until": db_client.cert_valid_until.isoformat() if db_client.cert_valid_until else None,
            },
            status="success",
            ip_address=ip_addr,
            commit=False,
        )
    if changed_fields or not saved_cert_path:
        AuditService.record(
            db,
            action="client.update",
            entity_type="client",
            entity_id=db_client.id,
            client_id=db_client.id,
            current_user=current_user,
            summary=f"Dados da empresa '{db_client.razao_social}' atualizados.",
            details={"changed_fields": changed_fields},
            status="success",
            ip_address=ip_addr,
            commit=False,
        )

    db.commit()
    db.refresh(db_client)
    return db_client

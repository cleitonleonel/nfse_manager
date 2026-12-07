"""Serviço de Fila Explícita de Rascunhos e Reenvio Automático na Emissão Individual.

Gerencia o ciclo de vida (`draft` -> `pending_retry` -> `processing` -> `sent` / `failed_permanent`)
para emissões individuais via ADN v1.01 (Certificado A1) e Portal Nacional (MEI sem A1),
com sanitização de segredos, classificação de erros transitórios vs. definitivos,
claim atômico, backoff exponencial com jitter e reconciliação anti-duplicidade.
"""

from __future__ import annotations

import datetime
import json
import logging
import random
import socket
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from app.api.permissions import filter_query_by_allowed_clients
from app.core.config import resolve_storage_path
from app.models import Client, EmissionQueue, Invoice, User
from app.schemas import EmitirDpsRequest

logger = logging.getLogger(__name__)

SENSITIVE_PAYLOAD_KEYS = ("certificado_pfx_b64", "senha_certificado")
TRANSIENT_HTTP_STATUSES = {0, 408, 429, 500, 502, 503, 504}
PORTAL_TRANSIENT_HTTP_STATUSES = {0, 408, 429, 502, 503, 504}
DEFAULT_MAX_ATTEMPTS = 10
STALE_PROCESSING_MINUTES = 10


def utc_now_naive() -> datetime.datetime:
    """Retorna timestamp UTC naive (compatível com colunas DateTime no SQLite e PostgreSQL 16)."""
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def format_iso_utc(dt: Optional[datetime.datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    else:
        dt = dt.astimezone(datetime.UTC)
    return dt.isoformat().replace("+00:00", "Z")


def sanitize_emission_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Remove credenciais sensíveis (PFX base64 e senha) antes de persistir na fila."""
    clean = dict(payload or {})
    for key in SENSITIVE_PAYLOAD_KEYS:
        clean.pop(key, None)
    return clean


def extract_display_fields(payload: Dict[str, Any]) -> Tuple[str, str, float, str]:
    """Extrai metadados resumidos para exibição rápida na tabela/cards da fila."""
    tomador = payload.get("tomador") or {}
    servico = payload.get("servico") or {}
    tomador_nome = str(
        tomador.get("razao_social") or tomador.get("nome") or tomador.get("xNome") or ""
    ).strip()
    tomador_doc = "".join(
        ch for ch in str(tomador.get("documento") or tomador.get("cnpj") or tomador.get("cpf") or "").upper() if ch.isalnum()
    )
    raw_val = servico.get("valor_servicos")
    if raw_val is None:
        raw_val = servico.get("valor")
    if raw_val is None:
        raw_val = servico.get("vServ") or 0.0
    try:
        valor_servicos = float(raw_val)
    except (TypeError, ValueError):
        valor_servicos = 0.0
    desc = str(servico.get("descricao") or servico.get("xDescServ") or "").strip()
    if len(desc) > 140:
        desc = desc[:137] + "..."
    return tomador_nome, tomador_doc, valor_servicos, desc


def is_network_exception(exc: Optional[Exception]) -> bool:
    if exc is None:
        return False
    if isinstance(exc, (socket.gaierror, TimeoutError, ConnectionError, OSError)):
        return True
    exc_name = type(exc).__name__
    return exc_name in {
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "WriteTimeout",
        "PoolTimeout",
        "TimeoutException",
        "NetworkError",
        "RemoteProtocolError",
        "ConnectionError",
        "Timeout",
        "ChunkedEncodingError",
    }


def is_transient_adn_error(
    status_code: int = 0,
    resultado: Optional[Dict[str, Any]] = None,
    exc: Optional[Exception] = None,
) -> bool:
    """Retorna True se a falha ADN é transitória (rede/timeout/5xx/429) e elegível a retry automático."""
    if is_network_exception(exc):
        return True
    res = resultado or {}
    if res.get("erro_transporte"):
        return True
    sc = int(status_code or res.get("status_code") or 0)
    if sc in TRANSIENT_HTTP_STATUSES:
        return True
    if res.get("erro") and sc not in (400, 401, 403, 404, 422):
        return True
    return False


def is_transient_portal_error(
    status_code: int = 0,
    resultado: Optional[Dict[str, Any]] = None,
    exc: Optional[Exception] = None,
) -> bool:
    """Retorna True se a falha no Portal Nacional MEI é transitória (rede/timeout/502-504)."""
    if is_network_exception(exc):
        return True
    res = resultado or {}
    sc = int(status_code or res.get("status_code") or 0)
    if sc == 401:
        return False
    if sc in PORTAL_TRANSIENT_HTTP_STATUSES:
        return True
    return False


def compute_next_retry_at(attempt_count: int, *, add_jitter: bool = True) -> datetime.datetime:
    """Backoff exponencial (1m, 2m, 4m, 8m, 16m, 32m, cap 60m) com jitter 0..15s."""
    delay_seconds = min(60 * (2 ** max(0, int(attempt_count) - 1)), 3600)
    jitter = random.randint(0, 15) if add_jitter else 0
    return utc_now_naive() + datetime.timedelta(seconds=delay_seconds + jitter)


def _resolve_existing_user_id(db: Session, current_user: Optional[User]) -> Optional[int]:
    """Retorna `user.id` apenas se o usuário existir na tabela `users` (evita FK error com usuários sintéticos)."""
    uid = getattr(current_user, "id", None)
    if uid is None:
        return None
    exists = db.query(User.id).filter(User.id == int(uid)).first()
    return int(uid) if exists else None


def resolve_emission_channel(client_db: Optional[Client]) -> str:
    """Identifica o canal de emissão da empresa (`adn` ou `portal_mei`)."""
    if client_db is None:
        return "adn"
    if client_db.cert_path:
        return "adn"
    if (client_db.username or client_db.cnpj) and client_db.password:
        return "portal_mei"
    return "adn"


class EmissionQueueService:
    """Serviço principal da fila de rascunhos e reenvio automático."""

    @classmethod
    def serialize_item(cls, item: EmissionQueue, *, include_payload: bool = False) -> Dict[str, Any]:
        payload_dict: Optional[Dict[str, Any]] = None
        if include_payload and item.payload_json:
            try:
                payload_dict = json.loads(item.payload_json)
            except Exception:
                payload_dict = {}

        data: Dict[str, Any] = {
            "id": item.id,
            "client_id": item.client_id,
            "client_razao_social": item.client.razao_social if item.client else None,
            "created_by_user_id": item.created_by_user_id,
            "channel": item.channel,
            "ambiente": item.ambiente,
            "status": item.status,
            "idempotency_key": item.idempotency_key,
            "tomador_nome": item.tomador_nome or "",
            "tomador_documento": item.tomador_documento or "",
            "valor_servicos": float(item.valor_servicos or 0.0),
            "descricao_resumo": item.descricao_resumo or "",
            "serie_dps": item.serie_dps,
            "dps_number": item.dps_number,
            "id_dps": item.id_dps,
            "portal_idr": item.portal_idr,
            "requires_reconciliation": bool(item.requires_reconciliation),
            "attempt_count": int(item.attempt_count or 0),
            "max_attempts": int(item.max_attempts or DEFAULT_MAX_ATTEMPTS),
            "next_retry_at": format_iso_utc(item.next_retry_at),
            "last_error": item.last_error,
            "last_http_status": item.last_http_status,
            "invoice_id": item.invoice_id,
            "chave_acesso": item.invoice.chave if item.invoice else None,
            "created_at": format_iso_utc(item.created_at),
            "updated_at": format_iso_utc(item.updated_at),
            "sent_at": format_iso_utc(item.sent_at),
        }
        if include_payload:
            data["payload"] = payload_dict or {}
        return data

    @classmethod
    def create_draft(
        cls,
        db: Session,
        req: EmitirDpsRequest,
        current_user: Optional[User] = None,
        *,
        idempotency_key: Optional[str] = None,
    ) -> EmissionQueue:
        if not req.client_id:
            raise HTTPException(status_code=400, detail="Informe o `client_id` da empresa prestadora.")
        client_db = db.query(Client).filter(Client.id == int(req.client_id)).first()
        if not client_db:
            raise HTTPException(status_code=404, detail="Empresa prestadora não encontrada.")

        idem_key = (idempotency_key or getattr(req, "idempotency_key", None) or "").strip() or str(uuid.uuid4())
        clean_payload = sanitize_emission_payload(req.model_dump())
        tomador_nome, tomador_doc, valor_servicos, desc = extract_display_fields(clean_payload)
        channel = resolve_emission_channel(client_db)
        ambiente = (req.ambiente or client_db.ambiente_padrao or "homologacao").strip().lower()
        now = utc_now_naive()

        existing = (
            db.query(EmissionQueue)
            .filter(
                EmissionQueue.client_id == client_db.id,
                EmissionQueue.idempotency_key == idem_key,
            )
            .first()
        )
        if existing:
            if existing.status in ("draft", "failed_permanent", "pending_retry"):
                existing.channel = channel
                existing.ambiente = ambiente
                existing.payload_json = json.dumps(clean_payload, ensure_ascii=False)
                existing.tomador_nome = tomador_nome
                existing.tomador_documento = tomador_doc
                existing.valor_servicos = valor_servicos
                existing.descricao_resumo = desc
                existing.updated_at = now
                db.commit()
                db.refresh(existing)
            return existing

        item = EmissionQueue(
            client_id=client_db.id,
            created_by_user_id=_resolve_existing_user_id(db, current_user),
            channel=channel,
            ambiente=ambiente,
            status="draft",
            idempotency_key=idem_key,
            payload_json=json.dumps(clean_payload, ensure_ascii=False),
            tomador_nome=tomador_nome,
            tomador_documento=tomador_doc,
            valor_servicos=valor_servicos,
            descricao_resumo=desc,
            serie_dps=str(req.serie_dps or client_db.serie_dps or "900"),
            max_attempts=DEFAULT_MAX_ATTEMPTS,
            created_at=now,
            updated_at=now,
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        return item

    @classmethod
    def update_item(cls, db: Session, item: EmissionQueue, req: EmitirDpsRequest) -> EmissionQueue:
        if item.status in ("processing", "sent"):
            raise HTTPException(
                status_code=409,
                detail="Não é possível editar um item que já foi enviado ou está em processamento.",
            )
        client_db = db.query(Client).filter(Client.id == item.client_id).first()
        clean_payload = sanitize_emission_payload(req.model_dump())
        clean_payload["client_id"] = item.client_id
        tomador_nome, tomador_doc, valor_servicos, desc = extract_display_fields(clean_payload)

        item.channel = resolve_emission_channel(client_db)
        item.ambiente = (req.ambiente or item.ambiente or "homologacao").strip().lower()
        item.payload_json = json.dumps(clean_payload, ensure_ascii=False)
        item.tomador_nome = tomador_nome
        item.tomador_documento = tomador_doc
        item.valor_servicos = valor_servicos
        item.descricao_resumo = desc
        if item.status == "failed_permanent":
            item.status = "draft"
            item.last_error = None
            item.requires_reconciliation = 0
        item.updated_at = utc_now_naive()
        db.commit()
        db.refresh(item)
        return item

    @classmethod
    def enqueue_from_emission_failure(
        cls,
        db: Session,
        *,
        req: EmitirDpsRequest,
        client_db: Client,
        current_user: Optional[User],
        channel: str,
        ambiente: str,
        last_error: str,
        last_http_status: int = 0,
        serie_dps: Optional[str] = None,
        dps_number: Optional[int] = None,
        id_dps: Optional[str] = None,
        xml_dps_path: Optional[str] = None,
        portal_idr: Optional[str] = None,
        requires_reconciliation: bool = False,
        queue_id: Optional[int] = None,
        idempotency_key: Optional[str] = None,
        permanent_reason: Optional[str] = None,
    ) -> EmissionQueue:
        """Persiste ou atualiza item na `emission_queue` quando uma emissão individual falha por rede/SEFIN."""
        clean_payload = sanitize_emission_payload(req.model_dump())
        tomador_nome, tomador_doc, valor_servicos, desc = extract_display_fields(clean_payload)
        now = utc_now_naive()

        # Se o operador enviou certificado ad-hoc sem salvar no cadastro do cliente,
        # não podemos reenviar em background sem o PFX salvo.
        had_adhoc_cert = bool(req.certificado_pfx_b64) and not bool(client_db.cert_path)
        if had_adhoc_cert and not permanent_reason:
            permanent_reason = (
                "Falha de rede durante emissão com certificado temporário. "
                "Salve o Certificado A1 no cadastro da empresa para habilitar o reenvio automático."
            )

        item: Optional[EmissionQueue] = None
        if queue_id:
            item = (
                db.query(EmissionQueue)
                .filter(EmissionQueue.id == int(queue_id), EmissionQueue.client_id == client_db.id)
                .first()
            )
        if item is None and idempotency_key:
            item = (
                db.query(EmissionQueue)
                .filter(
                    EmissionQueue.client_id == client_db.id,
                    EmissionQueue.idempotency_key == idempotency_key.strip(),
                )
                .first()
            )

        if item is None:
            idem_key = (idempotency_key or "").strip() or str(uuid.uuid4())
            item = EmissionQueue(
                client_id=client_db.id,
                created_by_user_id=_resolve_existing_user_id(db, current_user),
                channel=channel,
                ambiente=ambiente,
                idempotency_key=idem_key,
                payload_json=json.dumps(clean_payload, ensure_ascii=False),
                tomador_nome=tomador_nome,
                tomador_documento=tomador_doc,
                valor_servicos=valor_servicos,
                descricao_resumo=desc,
                attempt_count=0,
                max_attempts=DEFAULT_MAX_ATTEMPTS,
                created_at=now,
                updated_at=now,
            )
            db.add(item)

        item.channel = channel
        item.ambiente = ambiente
        item.payload_json = json.dumps(clean_payload, ensure_ascii=False)
        item.tomador_nome = tomador_nome
        item.tomador_documento = tomador_doc
        item.valor_servicos = valor_servicos
        item.descricao_resumo = desc
        if serie_dps:
            item.serie_dps = str(serie_dps)
        if dps_number is not None:
            item.dps_number = int(dps_number)
        if id_dps:
            item.id_dps = str(id_dps)
        if xml_dps_path:
            item.xml_dps_path = str(xml_dps_path)
        if portal_idr:
            item.portal_idr = str(portal_idr)
        if requires_reconciliation:
            item.requires_reconciliation = 1

        item.attempt_count = int(item.attempt_count or 0) + 1
        item.last_http_status = int(last_http_status or 0)
        item.locked_by = None
        item.locked_at = None
        item.updated_at = now

        if permanent_reason or item.attempt_count >= int(item.max_attempts or DEFAULT_MAX_ATTEMPTS):
            item.status = "failed_permanent"
            item.next_retry_at = None
            item.last_error = permanent_reason or last_error
        else:
            item.status = "pending_retry"
            item.next_retry_at = compute_next_retry_at(item.attempt_count)
            item.last_error = last_error

        db.commit()
        db.refresh(item)
        return item

    @classmethod
    def list_items(
        cls,
        db: Session,
        current_user: User,
        *,
        client_id: Optional[int] = None,
        status: Optional[str] = None,
        channel: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        query = filter_query_by_allowed_clients(
            db.query(EmissionQueue),
            EmissionQueue.client_id,
            db,
            current_user,
            client_id=client_id,
        )
        if status and status != "all":
            if status == "active":
                query = query.filter(EmissionQueue.status.in_(["draft", "pending_retry", "processing"]))
            else:
                query = query.filter(EmissionQueue.status == status)
        if channel and channel != "all":
            query = query.filter(EmissionQueue.channel == channel)

        total = query.count()
        items = (
            query.order_by(EmissionQueue.updated_at.desc(), EmissionQueue.id.desc())
            .offset(max(0, int(offset)))
            .limit(max(1, min(int(limit), 200)))
            .all()
        )
        return {
            "total": total,
            "items": [cls.serialize_item(it, include_payload=False) for it in items],
        }

    @classmethod
    def get_stats(
        cls,
        db: Session,
        current_user: User,
        *,
        client_id: Optional[int] = None,
    ) -> Dict[str, int]:
        query = filter_query_by_allowed_clients(
            db.query(EmissionQueue),
            EmissionQueue.client_id,
            db,
            current_user,
            client_id=client_id,
        )
        rows = query.with_entities(EmissionQueue.status).all()
        counts = {
            "draft": 0,
            "pending_retry": 0,
            "processing": 0,
            "failed_permanent": 0,
            "sent": 0,
        }
        for (st,) in rows:
            if st in counts:
                counts[st] += 1
        counts["active_total"] = counts["draft"] + counts["pending_retry"] + counts["processing"]
        return counts

    @classmethod
    def delete_item(cls, db: Session, item: EmissionQueue) -> None:
        if item.status in ("processing", "sent"):
            raise HTTPException(
                status_code=409,
                detail="Não é possível excluir um item que está em processamento ou já foi emitido.",
            )
        db.delete(item)
        db.commit()

    @classmethod
    def recover_stale_processing_items(cls, db: Session, *, stale_minutes: int = STALE_PROCESSING_MINUTES) -> int:
        """Recupera itens presos em `processing` por queda abrupta do processo."""
        now = utc_now_naive()
        cutoff = now - datetime.timedelta(minutes=max(1, int(stale_minutes)))
        res = db.execute(
            update(EmissionQueue)
            .where(
                EmissionQueue.status == "processing",
                or_(EmissionQueue.locked_at.is_(None), EmissionQueue.locked_at < cutoff),
            )
            .values(
                status="pending_retry",
                requires_reconciliation=1,
                next_retry_at=now,
                locked_by=None,
                locked_at=None,
                updated_at=now,
            )
        )
        db.commit()
        return int(res.rowcount or 0)

    @classmethod
    def _claim_item(cls, db: Session, queue_id: int, owner: str) -> bool:
        """Transição atômica para `processing` (portável SQLite + PostgreSQL 16)."""
        now = utc_now_naive()
        res = db.execute(
            update(EmissionQueue)
            .where(
                EmissionQueue.id == int(queue_id),
                EmissionQueue.status.in_(["draft", "pending_retry", "failed_permanent"]),
            )
            .values(
                status="processing",
                locked_by=owner,
                locked_at=now,
                updated_at=now,
            )
        )
        db.commit()
        return int(res.rowcount or 0) == 1

    @classmethod
    async def retry_item(
        cls,
        db: Session,
        queue_id: int,
        *,
        current_user: Optional[User] = None,
        owner: str = "manual",
    ) -> Dict[str, Any]:
        """Executa tentativa de transmissão/reconciliação de um item da fila com claim atômico."""
        from app.services.adn_service import AdnService

        item = db.query(EmissionQueue).filter(EmissionQueue.id == int(queue_id)).first()
        if not item:
            raise HTTPException(status_code=404, detail="Item não encontrado na fila de emissão.")
        if item.status == "sent":
            return {"sucesso": True, "already_sent": True, "item": cls.serialize_item(item)}
        if not cls._claim_item(db, item.id, owner):
            raise HTTPException(
                status_code=409,
                detail="Este item já está sendo processado por outra tentativa. Aguarde alguns segundos.",
            )

        db.refresh(item)
        client_db = db.query(Client).filter(Client.id == item.client_id).first()
        if not client_db:
            item.status = "failed_permanent"
            item.last_error = "Empresa prestadora não encontrada no banco de dados."
            item.next_retry_at = None
            item.locked_by = None
            item.locked_at = None
            item.updated_at = utc_now_naive()
            db.commit()
            return {"sucesso": False, "item": cls.serialize_item(item)}

        # Reconciliação segura para Portal MEI quando a queda ocorreu na etapa final 'emitir'
        if item.channel == "portal_mei" and item.requires_reconciliation:
            item.status = "failed_permanent"
            item.last_error = (
                "A tentativa anterior caiu na etapa final do Portal Nacional. "
                "Sincronize ou confira em 'Notas Fiscais Emitidas' antes de reemitir para evitar duplicidade."
            )
            item.next_retry_at = None
            item.locked_by = None
            item.locked_at = None
            item.updated_at = utc_now_naive()
            db.commit()
            return {"sucesso": False, "requires_reconciliation": True, "item": cls.serialize_item(item)}

        # Reconciliação anti-duplicidade para ADN quando já existe id_dps reservado
        if item.channel == "adn" and item.id_dps and client_db.cert_path:
            reconciled = await cls._try_reconcile_adn_dps(db, item, client_db, current_user)
            if reconciled is not None:
                return reconciled

        try:
            raw_payload = json.loads(item.payload_json or "{}")
            raw_payload["client_id"] = item.client_id
            raw_payload["transmitir"] = True
            if item.channel == "adn" and item.serie_dps:
                raw_payload["serie_dps"] = item.serie_dps
            if item.channel == "adn" and item.dps_number is not None:
                raw_payload["numero_dps"] = item.dps_number
            req = EmitirDpsRequest(**raw_payload)
        except Exception as exc:
            item.status = "failed_permanent"
            item.last_error = f"Payload salvo inválido para reenvio: {exc}"
            item.next_retry_at = None
            item.locked_by = None
            item.locked_at = None
            item.updated_at = utc_now_naive()
            db.commit()
            return {"sucesso": False, "item": cls.serialize_item(item)}

        try:
            res = await AdnService.emitir_dps(
                db=db,
                req=req,
                current_user=current_user,
                _from_queue_item=item,
            )
        except HTTPException as exc:
            # Erro de validação local / certificado ausente / 400 / 422 -> falha definitiva
            item.attempt_count = int(item.attempt_count or 0) + 1
            item.status = "failed_permanent"
            item.last_http_status = int(exc.status_code or 400)
            detail_msg = exc.detail
            if isinstance(detail_msg, dict):
                detail_msg = detail_msg.get("mensagem") or json.dumps(detail_msg, ensure_ascii=False)
            item.last_error = str(detail_msg)[:1000]
            item.next_retry_at = None
            item.locked_by = None
            item.locked_at = None
            item.updated_at = utc_now_naive()
            db.commit()
            db.refresh(item)
            return {"sucesso": False, "item": cls.serialize_item(item)}
        except Exception as exc:
            # Falha inesperada de rede/transporte fora do AdnService
            is_transient = is_network_exception(exc)
            item.attempt_count = int(item.attempt_count or 0) + 1
            item.last_http_status = 0
            item.last_error = f"Falha de comunicação: {exc}"[:1000]
            if is_transient and item.attempt_count < int(item.max_attempts or DEFAULT_MAX_ATTEMPTS):
                item.status = "pending_retry"
                item.next_retry_at = compute_next_retry_at(item.attempt_count)
            else:
                item.status = "failed_permanent"
                item.next_retry_at = None
            item.locked_by = None
            item.locked_at = None
            item.updated_at = utc_now_naive()
            db.commit()
            db.refresh(item)
            return {"sucesso": False, "item": cls.serialize_item(item)}

        db.refresh(item)
        return {
            "sucesso": item.status == "sent",
            "item": cls.serialize_item(item),
            "emission_result": res,
        }

    @classmethod
    async def _try_reconcile_adn_dps(
        cls,
        db: Session,
        item: EmissionQueue,
        client_db: Client,
        current_user: Optional[User],
    ) -> Optional[Dict[str, Any]]:
        """Consulta `id_dps` na Sefin antes de retransmitir; se já autorizada (200), evita duplicidade."""
        from pynfse.adn.adn_client import AdnNfseClient
        from pynfse.adn.signer import DpsSigner
        from app.core.security import read_pfx_bytes
        from app.services.adn_service import AdnService

        cert_path = resolve_storage_path(client_db.cert_path, kind="certs")
        if not cert_path or not cert_path.is_file():
            return None
        try:
            pfx_bytes = read_pfx_bytes(cert_path)
            signer = DpsSigner(
                pfx_data=pfx_bytes,
                pfx_password=client_db.cert_password or "",
            )
            adn_client = AdnNfseClient(
                ambiente=item.ambiente or "homologacao",
                cert_pem=signer.get_pem_certificate(),
                key_pem=signer.get_pem_private_key(),
            )
            consulta = await adn_client.consultar_dps(item.id_dps)
        except Exception as exc:
            logger.debug("Consulta prévia id_dps=%s falhou (seguirá com retry normal): %s", item.id_dps, exc)
            return None

        if not (consulta.get("sucesso") and consulta.get("chave_acesso")):
            return None

        chave = str(consulta["chave_acesso"])
        existing_inv = db.query(Invoice).filter(Invoice.chave == chave).first()
        xml_nfse_path = None
        if consulta.get("nfse_xml"):
            xml_nfse_path = AdnService._salvar_xml_disco(consulta["nfse_xml"], "nfse", f"{chave}.xml")
        xml_principal = xml_nfse_path or item.xml_dps_path
        pdf_path = AdnService._gerar_pdf_danfse(xml_principal, chave, status="NORMAL") if xml_principal else None

        now = utc_now_naive()
        if not existing_inv:
            inv = Invoice(
                client_id=client_db.id,
                numero=str(item.dps_number or ""),
                chave=chave,
                status="gerada",
                tipo="emitidas",
                valor=float(item.valor_servicos or 0.0),
                data_emissao=now,
                id_dps=item.id_dps,
                serie_dps=item.serie_dps,
                numero_dps=item.dps_number,
                xml_dps_path=item.xml_dps_path,
                xml_path=xml_principal,
                pdf_path=pdf_path,
                tomador_documento=item.tomador_documento or None,
                tomador_nome=item.tomador_nome or None,
                ambiente=item.ambiente,
                created_by_user_id=getattr(current_user, "id", None) or item.created_by_user_id,
            )
            db.add(inv)
            db.flush()
            existing_inv = inv
        else:
            existing_inv.status = "gerada"
            if xml_principal:
                existing_inv.xml_path = xml_principal
            if pdf_path:
                existing_inv.pdf_path = pdf_path

        item.status = "sent"
        item.invoice_id = existing_inv.id
        item.sent_at = now
        item.next_retry_at = None
        item.last_error = None
        item.locked_by = None
        item.locked_at = None
        item.updated_at = now
        db.commit()
        db.refresh(item)
        return {
            "sucesso": True,
            "reconciled": True,
            "item": cls.serialize_item(item),
        }

    @classmethod
    async def retry_all_pending(
        cls,
        db: Session,
        current_user: User,
        *,
        client_id: Optional[int] = None,
        owner: str = "manual_batch",
    ) -> Dict[str, Any]:
        query = filter_query_by_allowed_clients(
            db.query(EmissionQueue),
            EmissionQueue.client_id,
            db,
            current_user,
            client_id=client_id,
        )
        items = (
            query.filter(EmissionQueue.status == "pending_retry")
            .order_by(EmissionQueue.id.asc())
            .limit(50)
            .all()
        )
        results: List[Dict[str, Any]] = []
        sent_count = 0
        failed_count = 0
        for it in items:
            try:
                res = await cls.retry_item(db, it.id, current_user=current_user, owner=owner)
                if res.get("sucesso"):
                    sent_count += 1
                else:
                    failed_count += 1
                results.append({"id": it.id, "sucesso": bool(res.get("sucesso")), "status": res["item"]["status"]})
            except HTTPException as exc:
                failed_count += 1
                results.append({"id": it.id, "sucesso": False, "erro": str(exc.detail)})
        return {
            "total_processadas": len(items),
            "autorizadas": sent_count,
            "falhas": failed_count,
            "resultados": results,
        }

    @classmethod
    async def run_worker_cycle(cls, db: Session, *, owner: str = "scheduler", max_items: int = 20) -> Dict[str, Any]:
        """Processa itens elegíveis em `pending_retry` cujo `next_retry_at <= now`."""
        recovered = cls.recover_stale_processing_items(db)
        now = utc_now_naive()
        due_rows = (
            db.query(EmissionQueue.id)
            .filter(
                EmissionQueue.status == "pending_retry",
                or_(EmissionQueue.next_retry_at.is_(None), EmissionQueue.next_retry_at <= now),
                EmissionQueue.attempt_count < EmissionQueue.max_attempts,
            )
            .order_by(EmissionQueue.next_retry_at.asc(), EmissionQueue.id.asc())
            .limit(max(1, int(max_items)))
            .all()
        )
        due_ids = [int(r[0]) for r in due_rows]
        sent_count = 0
        failed_count = 0
        for qid in due_ids:
            try:
                res = await cls.retry_item(db, qid, current_user=None, owner=owner)
                if res.get("sucesso"):
                    sent_count += 1
                else:
                    failed_count += 1
            except HTTPException:
                failed_count += 1
            except Exception as exc:
                logger.warning("Erro no worker emission_queue item %s: %s", qid, exc)
                failed_count += 1
        return {
            "recovered_stale": recovered,
            "total_processadas": len(due_ids),
            "autorizadas": sent_count,
            "falhas": failed_count,
        }

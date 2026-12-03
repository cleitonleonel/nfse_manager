"""Router de consulta da Trilha de Auditoria (`/api/audit-logs`, restrito a administradores)."""

from __future__ import annotations

import datetime
import io
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.routers.auth import require_admin_user
from app.core.lgpd import anonymize_payload_lgpd, anonymize_text_lgpd, mask_document, mask_ip, mask_name
from app.core.spreadsheets import build_export_response
from app.database import get_db
from app.models import AuditLog, Client, User
from app.schemas import AuditLogItemResponse, AuditLogListResponse
from app.services.audit_service import AuditService, get_client_ip

router = APIRouter(
    prefix="/api/audit-logs",
    tags=["audit"],
    dependencies=[Depends(require_admin_user)],
)


def _parse_date_bound(raw: str, *, end_of_day: bool) -> datetime.datetime:
    text_val = (raw or "").strip()
    if not text_val:
        raise ValueError("Data vazia")

    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        if len(text_val) == 10:
            try:
                parsed_date = datetime.datetime.strptime(text_val, fmt).date()
                if end_of_day:
                    return datetime.datetime.combine(parsed_date, datetime.time(23, 59, 59, 999999))
                return datetime.datetime.combine(parsed_date, datetime.time(0, 0, 0))
            except ValueError:
                pass

    try:
        iso_candidate = text_val.replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.UTC).replace(tzinfo=None)
        return dt
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Formato de data inválido. Utilize AAAA-MM-DD ou DD/MM/AAAA.",
        ) from exc


def _parse_details(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
        return {"value": parsed}
    except Exception:
        return {"raw": raw}


def _apply_audit_filters(
    query,
    *,
    q: Optional[str] = None,
    action: Optional[str] = None,
    entity_type: Optional[str] = None,
    actor: Optional[str] = None,
    client_id: Optional[int] = None,
    status: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    if q and q.strip():
        termo = f"%{q.strip()}%"
        query = query.filter(
            or_(
                AuditLog.summary.ilike(termo),
                AuditLog.actor_username.ilike(termo),
                AuditLog.entity_id.ilike(termo),
                AuditLog.details_json.ilike(termo),
                AuditLog.action.ilike(termo),
                AuditLog.entity_type.ilike(termo),
            )
        )
    if action and action.strip():
        query = query.filter(AuditLog.action == action.strip())
    if entity_type and entity_type.strip():
        query = query.filter(AuditLog.entity_type == entity_type.strip())
    if actor and actor.strip():
        query = query.filter(AuditLog.actor_username.ilike(f"%{actor.strip()}%"))
    if client_id is not None:
        query = query.filter(AuditLog.client_id == client_id)
    if status and status.strip():
        query = query.filter(AuditLog.status == status.strip().lower())
    if date_from and date_from.strip():
        dt_from = _parse_date_bound(date_from, end_of_day=False)
        query = query.filter(AuditLog.created_at >= dt_from)
    if date_to and date_to.strip():
        dt_to = _parse_date_bound(date_to, end_of_day=True)
        query = query.filter(AuditLog.created_at <= dt_to)
    return query


@router.get("/export")
def export_audit_logs(
    request: Request,
    format: str = Query("csv", description="csv ou json"),
    anonymize: bool = Query(True, description="Aplica anonimização LGPD (CPF, CNPJ, e-mail, telefone, IP, nomes e segredos)"),
    q: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    entity_type: Optional[str] = Query(None),
    actor: Optional[str] = Query(None),
    client_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    limit: int = Query(2000, ge=1, le=5000),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin_user),
):
    """Exporta a trilha de auditoria em CSV ou JSON com anonimização LGPD ativada por padrão (somente admin)."""
    fmt = (format or "csv").strip().lower()
    if fmt not in {"csv", "json"}:
        raise HTTPException(status_code=400, detail="Formato inválido. Utilize 'csv' ou 'json'.")

    query = _apply_audit_filters(
        db.query(AuditLog),
        q=q,
        action=action,
        entity_type=entity_type,
        actor=actor,
        client_id=client_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )
    rows = (
        query.outerjoin(Client, AuditLog.client_id == Client.id)
        .add_columns(Client.razao_social, Client.cnpj)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .all()
    )

    records = []
    for log, client_name, client_cnpj in rows:
        details_obj = _parse_details(log.details_json)
        if anonymize:
            rec = {
                "id": log.id,
                "created_at": log.created_at.isoformat() if log.created_at else "",
                "actor_username": mask_name(log.actor_username) if log.actor_username else "",
                "actor_role": log.actor_role or "",
                "client_name": mask_name(client_name) if client_name else "",
                "client_cnpj": mask_document(client_cnpj) if client_cnpj else "",
                "action": log.action or "",
                "entity_type": log.entity_type or "",
                "entity_id": anonymize_text_lgpd(str(log.entity_id or "")),
                "status": log.status or "",
                "ip_address": mask_ip(log.ip_address) if log.ip_address else "",
                "summary": anonymize_text_lgpd(log.summary or ""),
                "details": anonymize_payload_lgpd(details_obj),
            }
        else:
            rec = {
                "id": log.id,
                "created_at": log.created_at.isoformat() if log.created_at else "",
                "actor_username": log.actor_username or "",
                "actor_role": log.actor_role or "",
                "client_name": client_name or "",
                "client_cnpj": client_cnpj or "",
                "action": log.action or "",
                "entity_type": log.entity_type or "",
                "entity_id": str(log.entity_id or ""),
                "status": log.status or "",
                "ip_address": log.ip_address or "",
                "summary": log.summary or "",
                "details": details_obj,
            }
        records.append(rec)

    AuditService.record(
        db,
        action="audit.export",
        entity_type="system",
        current_user=admin,
        summary=f"Exportação da trilha de auditoria ({len(records)} registro(s), {fmt.upper()}, lgpd={anonymize}).",
        details={"format": fmt, "anonymize": anonymize, "total": len(records)},
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )

    suffix = "lgpd" if anonymize else "completo"
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d_%H%M%S")
    fname = f"auditoria_{suffix}_{stamp}"

    if fmt == "json":
        payload = json.dumps(
            {
                "exported_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "anonymized_lgpd": anonymize,
                "total": len(records),
                "items": records,
            },
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
        return StreamingResponse(
            io.BytesIO(payload),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename={fname}.json"},
        )

    headers = [
        "id",
        "created_at",
        "actor_username",
        "actor_role",
        "client_name",
        "client_cnpj",
        "action",
        "entity_type",
        "entity_id",
        "status",
        "ip_address",
        "summary",
        "details_json",
    ]
    csv_rows = [
        [
            r["id"],
            r["created_at"],
            r["actor_username"],
            r["actor_role"],
            r["client_name"],
            r["client_cnpj"],
            r["action"],
            r["entity_type"],
            r["entity_id"],
            r["status"],
            r["ip_address"],
            r["summary"],
            json.dumps(r["details"], ensure_ascii=False) if r["details"] is not None else "",
        ]
        for r in records
    ]
    return build_export_response(headers, csv_rows, fname, "csv", sheet_title="Auditoria")


@router.get("", response_model=AuditLogListResponse)
def list_audit_logs(
    q: Optional[str] = Query(None, description="Busca textual em resumo, ator, ação, entidade ou detalhes"),
    action: Optional[str] = Query(None, description="Filtrar por ação exata"),
    entity_type: Optional[str] = Query(None, description="Filtrar por tipo de entidade"),
    actor: Optional[str] = Query(None, description="Filtrar por username do ator"),
    client_id: Optional[int] = Query(None, description="Filtrar por empresa vinculada"),
    status: Optional[str] = Query(None, description="Filtrar por status (success, error, denied)"),
    date_from: Optional[str] = Query(None, description="Data inicial (AAAA-MM-DD ou DD/MM/AAAA)"),
    date_to: Optional[str] = Query(None, description="Data final (AAAA-MM-DD ou DD/MM/AAAA)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Lista os registros da trilha de auditoria com paginação e filtros (somente admin)."""
    query = _apply_audit_filters(
        db.query(AuditLog),
        q=q,
        action=action,
        entity_type=entity_type,
        actor=actor,
        client_id=client_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )

    total = query.count()
    rows = (
        query.outerjoin(Client, AuditLog.client_id == Client.id)
        .add_columns(Client.razao_social, Client.cnpj)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    items = [
        AuditLogItemResponse(
            id=log.id,
            created_at=log.created_at,
            actor_user_id=log.actor_user_id,
            actor_username=log.actor_username,
            actor_role=log.actor_role,
            client_id=log.client_id,
            client_name=client_name,
            client_cnpj=client_cnpj,
            action=log.action,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            summary=log.summary,
            details=_parse_details(log.details_json),
            status=log.status,
            ip_address=log.ip_address,
        )
        for log, client_name, client_cnpj in rows
    ]

    facets = {
        "actions": sorted(r[0] for r in db.query(AuditLog.action).distinct().all() if r[0]),
        "entity_types": sorted(r[0] for r in db.query(AuditLog.entity_type).distinct().all() if r[0]),
        "statuses": ["success", "error", "denied"],
    }

    return AuditLogListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        facets=facets,
    )

"""Router da Fila Explícita de Rascunhos e Reenvio Automático na Emissão Individual."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.permissions import assert_client_access, assert_queue_item_access
from app.api.routers.auth import get_current_user
from app.database import get_db
from app.models import EmissionQueue, User
from app.schemas import EmitirDpsRequest
from app.services.audit_service import AuditService, get_client_ip
from app.services.emission_queue_service import EmissionQueueService

router = APIRouter(prefix="/api/emission-queue", tags=["Fila de Emissão Individual"])


@router.get("")
def list_emission_queue(
    client_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None, description="all | active | draft | pending_retry | processing | failed_permanent | sent"),
    channel: Optional[str] = Query(None, description="all | adn | portal_mei"),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lista rascunhos e itens na fila de reenvio respeitando isolamento User <-> Client."""
    return EmissionQueueService.list_items(
        db=db,
        current_user=current_user,
        client_id=client_id,
        status=status,
        channel=channel,
        limit=limit,
        offset=offset,
    )


@router.get("/stats")
def get_emission_queue_stats(
    client_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retorna contadores por status para badge e banners contextuais da UI."""
    return EmissionQueueService.get_stats(
        db=db,
        current_user=current_user,
        client_id=client_id,
    )


@router.post("/drafts", status_code=201)
def create_emission_draft(
    req: EmitirDpsRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Salva um rascunho de emissão individual sem reservar DPS nem transmitir."""
    assert_client_access(db, current_user, req.client_id, allow_none_for_admin=False)
    item = EmissionQueueService.create_draft(
        db=db,
        req=req,
        current_user=current_user,
        idempotency_key=req.idempotency_key,
    )
    AuditService.record(
        db,
        action="emission_queue.create_draft",
        entity_type="emission_queue",
        entity_id=item.id,
        client_id=item.client_id,
        current_user=current_user,
        summary=f"Rascunho de emissão #{item.id} salvo ({item.tomador_nome or 'sem tomador'}).",
        details={"channel": item.channel, "ambiente": item.ambiente, "valor_servicos": item.valor_servicos},
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return EmissionQueueService.serialize_item(item, include_payload=True)


@router.get("/{queue_id}")
def get_emission_queue_item(
    queue_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retorna detalhes de um item da fila (incluindo payload sanitizado para retomada no formulário)."""
    item = db.query(EmissionQueue).filter(EmissionQueue.id == queue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item não encontrado na fila de emissão.")
    assert_queue_item_access(db, current_user, item)
    return EmissionQueueService.serialize_item(item, include_payload=True)


@router.put("/{queue_id}")
def update_emission_queue_item(
    queue_id: int,
    req: EmitirDpsRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Atualiza o payload de um rascunho ou item com falha na fila."""
    item = db.query(EmissionQueue).filter(EmissionQueue.id == queue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item não encontrado na fila de emissão.")
    assert_queue_item_access(db, current_user, item)
    updated = EmissionQueueService.update_item(db=db, item=item, req=req)
    AuditService.record(
        db,
        action="emission_queue.update_draft",
        entity_type="emission_queue",
        entity_id=updated.id,
        client_id=updated.client_id,
        current_user=current_user,
        summary=f"Rascunho/item #{updated.id} atualizado.",
        details={"status": updated.status, "valor_servicos": updated.valor_servicos},
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return EmissionQueueService.serialize_item(updated, include_payload=True)


@router.post("/retry-all")
async def retry_all_pending_queue_items(
    request: Request,
    client_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Reenvia imediatamente todos os itens em `pending_retry` acessíveis pelo usuário."""
    if client_id is not None:
        assert_client_access(db, current_user, client_id, allow_none_for_admin=True)
    res = await EmissionQueueService.retry_all_pending(
        db=db,
        current_user=current_user,
        client_id=client_id,
        owner=f"manual_batch:{current_user.username}",
    )
    AuditService.record(
        db,
        action="emission_queue.retry_all",
        entity_type="emission_queue",
        client_id=client_id,
        current_user=current_user,
        summary=(
            f"Reenvio manual em lote da fila: {res['autorizadas']}/{res['total_processadas']} autorizada(s)."
        ),
        details=res,
        status="success" if res["falhas"] == 0 else "warning",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return res


@router.post("/{queue_id}/retry")
async def retry_emission_queue_item(
    queue_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Dispara tentativa imediata de transmissão/reconciliação de um item da fila."""
    item = db.query(EmissionQueue).filter(EmissionQueue.id == queue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item não encontrado na fila de emissão.")
    assert_queue_item_access(db, current_user, item)

    res = await EmissionQueueService.retry_item(
        db=db,
        queue_id=queue_id,
        current_user=current_user,
        owner=f"manual:{current_user.username}",
    )
    AuditService.record(
        db,
        action="emission_queue.retry",
        entity_type="emission_queue",
        entity_id=queue_id,
        client_id=item.client_id,
        current_user=current_user,
        summary=f"Reenvio manual do item #{queue_id} (sucesso={res.get('sucesso')}).",
        details={"status": (res.get("item") or {}).get("status"), "reconciled": res.get("reconciled", False)},
        status="success" if res.get("sucesso") else "error",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return res


@router.delete("/{queue_id}")
def delete_emission_queue_item(
    queue_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove um rascunho ou item pendente/com falha da fila (409 se processing ou sent)."""
    item = db.query(EmissionQueue).filter(EmissionQueue.id == queue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item não encontrado na fila de emissão.")
    assert_queue_item_access(db, current_user, item)
    client_id = item.client_id
    EmissionQueueService.delete_item(db=db, item=item)
    AuditService.record(
        db,
        action="emission_queue.delete",
        entity_type="emission_queue",
        entity_id=queue_id,
        client_id=client_id,
        current_user=current_user,
        summary=f"Item #{queue_id} removido da fila de emissão.",
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return {"deleted": True, "id": queue_id}

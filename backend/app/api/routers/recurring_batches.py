"""Router de Modelos Salvos de Lotes Recorrentes para reemissão em 1 clique."""

from __future__ import annotations

import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.permissions import assert_client_access, filter_query_by_allowed_clients, is_admin_user
from app.api.routers.auth import get_current_user
from app.database import get_db
from app.models import (
    Client,
    Customer,
    RecurringBatchTemplate,
    RecurringBatchTemplateItem,
    ServiceItem,
    User,
)
from app.schemas import (
    EmitirDpsLoteItemRequest,
    EmitirDpsLoteRequest,
    RecurringBatchCreate,
    RecurringBatchEmitRequest,
    RecurringBatchItemIn,
    RecurringBatchItemResponse,
    RecurringBatchResponse,
    RecurringBatchUpdate,
)
from app.services.adn_service import AdnService
from app.services.audit_service import AuditService, get_client_ip

router = APIRouter(
    prefix="/api/recurring-batches",
    tags=["recurring-batches"],
    dependencies=[Depends(get_current_user)],
)


def _serialize_template(tpl: RecurringBatchTemplate) -> RecurringBatchResponse:
    items_out: List[RecurringBatchItemResponse] = []
    for item in tpl.items or []:
        cust = item.customer
        items_out.append(
            RecurringBatchItemResponse(
                id=item.id,
                customer_id=item.customer_id,
                customer_documento=cust.documento if cust else None,
                customer_razao_social=cust.razao_social if cust else None,
                customer_email=cust.email if cust else None,
                service_item_id=item.service_item_id,
                valor_customizado=item.valor_customizado,
                descricao_customizada=item.descricao_customizada,
                ordem=item.ordem or 0,
            )
        )
    return RecurringBatchResponse(
        id=tpl.id,
        client_id=tpl.client_id,
        nome=tpl.nome,
        descricao=tpl.descricao,
        service_item_id=tpl.service_item_id,
        service_item_titulo=tpl.service_item.titulo if tpl.service_item else None,
        ambiente=tpl.ambiente or "homologacao",
        transmitir_padrao=bool(tpl.transmitir_padrao),
        enviar_email_padrao=bool(tpl.enviar_email_padrao),
        created_by=tpl.created_by,
        created_at=tpl.created_at,
        updated_at=tpl.updated_at,
        last_emitted_at=tpl.last_emitted_at,
        total_itens=len(items_out),
        itens=items_out,
    )


def _is_registry_owned_or_allowed(record_client_id: Optional[int], target_client_id: int, current_user: User) -> bool:
    """Registros globais (`client_id IS NULL`) são restritos a administradores (paridade com registry.py/emission.py)."""
    if record_client_id == target_client_id:
        return True
    return record_client_id is None and is_admin_user(current_user)


def _validate_client_ownership(
    db: Session,
    *,
    client_id: int,
    service_item_id: Optional[int],
    itens: List[RecurringBatchItemIn],
    current_user: User,
) -> None:
    """Impede referências cruzadas (IDOR) a serviços ou tomadores de outro cliente ou globais por não-admin."""
    if service_item_id is not None:
        svc = db.query(ServiceItem).filter(ServiceItem.id == service_item_id).first()
        if not svc or not _is_registry_owned_or_allowed(svc.client_id, client_id, current_user):
            raise HTTPException(
                status_code=400,
                detail=f"Serviço padrão (id={service_item_id}) não encontrado ou não pertence a esta empresa.",
            )

    customer_ids = {item.customer_id for item in itens}
    if not customer_ids:
        raise HTTPException(status_code=400, detail="Informe ao menos um tomador no modelo de lote recorrente.")

    found_customers = {
        c.id: c for c in db.query(Customer).filter(Customer.id.in_(list(customer_ids))).all()
    }
    for cid in customer_ids:
        cust = found_customers.get(cid)
        if not cust or not _is_registry_owned_or_allowed(cust.client_id, client_id, current_user):
            raise HTTPException(
                status_code=400,
                detail=f"Tomador (id={cid}) não encontrado ou não pertence a esta empresa.",
            )

    item_svc_ids = {item.service_item_id for item in itens if item.service_item_id is not None}
    if item_svc_ids:
        found_svcs = {
            s.id: s for s in db.query(ServiceItem).filter(ServiceItem.id.in_(list(item_svc_ids))).all()
        }
        for sid in item_svc_ids:
            svc = found_svcs.get(sid)
            if not svc or not _is_registry_owned_or_allowed(svc.client_id, client_id, current_user):
                raise HTTPException(
                    status_code=400,
                    detail=f"Serviço do item (id={sid}) não encontrado ou não pertence a esta empresa.",
                )


@router.get("", response_model=List[RecurringBatchResponse])
def list_recurring_batches(
    client_id: Optional[int] = Query(None, description="Filtrar modelos por empresa prestadora"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lista modelos salvos de lote recorrente acessíveis ao usuário."""
    query = db.query(RecurringBatchTemplate)
    if client_id is not None:
        assert_client_access(db, current_user, client_id)
        query = query.filter(RecurringBatchTemplate.client_id == client_id)
    else:
        query = filter_query_by_allowed_clients(query, RecurringBatchTemplate.client_id, db, current_user)
    rows = query.order_by(RecurringBatchTemplate.updated_at.desc(), RecurringBatchTemplate.id.desc()).all()
    return [_serialize_template(t) for t in rows]


@router.get("/{template_id}", response_model=RecurringBatchResponse)
def get_recurring_batch(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Obtém detalhes e itens de um modelo salvo de lote recorrente."""
    tpl = db.query(RecurringBatchTemplate).filter(RecurringBatchTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(status_code=404, detail="Modelo de lote recorrente não encontrado.")
    assert_client_access(db, current_user, tpl.client_id)
    return _serialize_template(tpl)


@router.post("", response_model=RecurringBatchResponse)
def create_recurring_batch(
    payload: RecurringBatchCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cria um modelo salvo de lote recorrente mensal."""
    assert_client_access(db, current_user, payload.client_id)
    client = db.query(Client).filter(Client.id == payload.client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Empresa prestadora não encontrada.")

    _validate_client_ownership(
        db,
        client_id=payload.client_id,
        service_item_id=payload.service_item_id,
        itens=payload.itens,
        current_user=current_user,
    )

    tpl = RecurringBatchTemplate(
        client_id=payload.client_id,
        nome=payload.nome.strip(),
        descricao=(payload.descricao or "").strip() or None,
        service_item_id=payload.service_item_id,
        ambiente=payload.ambiente,
        transmitir_padrao=1 if payload.transmitir_padrao else 0,
        enviar_email_padrao=1 if payload.enviar_email_padrao else 0,
        created_by=getattr(current_user, "username", None),
    )
    db.add(tpl)
    db.flush()

    for idx, item in enumerate(payload.itens, start=1):
        db.add(
            RecurringBatchTemplateItem(
                template_id=tpl.id,
                customer_id=item.customer_id,
                service_item_id=item.service_item_id,
                valor_customizado=item.valor_customizado,
                descricao_customizada=(item.descricao_customizada or "").strip() or None,
                ordem=item.ordem if item.ordem is not None else idx,
            )
        )

    AuditService.record(
        db,
        action="recurring_batch.create",
        entity_type="recurring_batch",
        entity_id=tpl.id,
        client_id=payload.client_id,
        current_user=current_user,
        summary=f"Modelo de lote recorrente '{tpl.nome}' criado com {len(payload.itens)} tomador(es).",
        details={"total_itens": len(payload.itens), "service_item_id": payload.service_item_id},
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(tpl)
    return _serialize_template(tpl)


@router.put("/{template_id}", response_model=RecurringBatchResponse)
def update_recurring_batch(
    template_id: int,
    payload: RecurringBatchUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Atualiza metadados e/ou lista de itens de um modelo de lote recorrente."""
    tpl = db.query(RecurringBatchTemplate).filter(RecurringBatchTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(status_code=404, detail="Modelo de lote recorrente não encontrado.")
    assert_client_access(db, current_user, tpl.client_id)

    svc_explicitly_set = "service_item_id" in payload.model_fields_set
    target_service_id = payload.service_item_id if svc_explicitly_set else tpl.service_item_id
    if payload.itens is not None:
        _validate_client_ownership(
            db,
            client_id=tpl.client_id,
            service_item_id=target_service_id,
            itens=payload.itens,
            current_user=current_user,
        )
    elif svc_explicitly_set and payload.service_item_id is not None:
        svc = db.query(ServiceItem).filter(ServiceItem.id == payload.service_item_id).first()
        if not svc or not _is_registry_owned_or_allowed(svc.client_id, tpl.client_id, current_user):
            raise HTTPException(
                status_code=400,
                detail="Serviço padrão não encontrado ou não pertence a esta empresa.",
            )

    if payload.nome is not None:
        tpl.nome = payload.nome.strip()
    if payload.descricao is not None:
        tpl.descricao = payload.descricao.strip() or None
    if svc_explicitly_set:
        tpl.service_item_id = payload.service_item_id
    if payload.ambiente is not None:
        tpl.ambiente = payload.ambiente
    if payload.transmitir_padrao is not None:
        tpl.transmitir_padrao = 1 if payload.transmitir_padrao else 0
    if payload.enviar_email_padrao is not None:
        tpl.enviar_email_padrao = 1 if payload.enviar_email_padrao else 0

    if payload.itens is not None:
        db.query(RecurringBatchTemplateItem).filter(
            RecurringBatchTemplateItem.template_id == tpl.id
        ).delete(synchronize_session=False)
        for idx, item in enumerate(payload.itens, start=1):
            db.add(
                RecurringBatchTemplateItem(
                    template_id=tpl.id,
                    customer_id=item.customer_id,
                    service_item_id=item.service_item_id,
                    valor_customizado=item.valor_customizado,
                    descricao_customizada=(item.descricao_customizada or "").strip() or None,
                    ordem=item.ordem if item.ordem is not None else idx,
                )
            )

    tpl.updated_at = datetime.datetime.now(datetime.UTC)
    AuditService.record(
        db,
        action="recurring_batch.update",
        entity_type="recurring_batch",
        entity_id=tpl.id,
        client_id=tpl.client_id,
        current_user=current_user,
        summary=f"Modelo de lote recorrente '{tpl.nome}' atualizado.",
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(tpl)
    return _serialize_template(tpl)


@router.delete("/{template_id}")
def delete_recurring_batch(
    template_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Exclui um modelo salvo de lote recorrente."""
    tpl = db.query(RecurringBatchTemplate).filter(RecurringBatchTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(status_code=404, detail="Modelo de lote recorrente não encontrado.")
    assert_client_access(db, current_user, tpl.client_id)

    nome = tpl.nome
    client_id = tpl.client_id
    db.delete(tpl)
    AuditService.record(
        db,
        action="recurring_batch.delete",
        entity_type="recurring_batch",
        entity_id=template_id,
        client_id=client_id,
        current_user=current_user,
        summary=f"Modelo de lote recorrente '{nome}' excluído.",
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return {"deleted": True, "id": template_id, "nome": nome}


@router.post("/{template_id}/emit")
async def emit_recurring_batch(
    template_id: int,
    payload: RecurringBatchEmitRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Emite em 1 clique todas as notas configuradas no modelo recorrente usando o motor SSoT AdnService."""
    tpl = db.query(RecurringBatchTemplate).filter(RecurringBatchTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(status_code=404, detail="Modelo de lote recorrente não encontrado.")
    assert_client_access(db, current_user, tpl.client_id)

    if not tpl.items:
        raise HTTPException(status_code=400, detail="Este modelo de lote recorrente não possui tomadores vinculados.")

    data_comp = (payload.data_competencia or datetime.date.today().isoformat()).strip()
    ambiente = payload.ambiente or tpl.ambiente or "homologacao"
    transmitir = payload.transmitir if payload.transmitir is not None else bool(tpl.transmitir_padrao)
    enviar_email = payload.enviar_email if payload.enviar_email is not None else bool(tpl.enviar_email_padrao)

    lote_itens: List[EmitirDpsLoteItemRequest] = []
    for item in tpl.items:
        svc_id = item.service_item_id or tpl.service_item_id
        if not svc_id:
            raise HTTPException(
                status_code=400,
                detail="O modelo não define serviço padrão nem serviço individual para todos os tomadores.",
            )
        servico_override = {}
        val = item.valor_customizado if item.valor_customizado is not None else payload.valor_override
        if val is not None and val > 0:
            servico_override["valor_servicos"] = float(val)
        if item.descricao_customizada:
            servico_override["descricao"] = item.descricao_customizada
        lote_itens.append(
            EmitirDpsLoteItemRequest(
                customer_id=item.customer_id,
                service_item_id=svc_id,
                servico=servico_override,
                data_competencia=data_comp,
                incluir_ibscbs=payload.incluir_ibscbs,
                enviar_email=enviar_email,
            )
        )

    lote_req = EmitirDpsLoteRequest(
        client_id=tpl.client_id,
        ambiente=ambiente,
        serie_dps=payload.serie_dps or "900",
        data_competencia=data_comp,
        incluir_ibscbs=payload.incluir_ibscbs,
        transmitir=transmitir,
        enviar_email=enviar_email,
        itens=lote_itens,
    )

    result = await AdnService.emitir_dps_lote(db=db, req=lote_req, current_user=current_user)

    tpl.last_emitted_at = datetime.datetime.now(datetime.UTC)
    db.add(tpl)
    AuditService.record(
        db,
        action="recurring_batch.emit",
        entity_type="recurring_batch",
        entity_id=tpl.id,
        client_id=tpl.client_id,
        current_user=current_user,
        summary=(
            f"Lote recorrente '{tpl.nome}' emitido ({data_comp}): "
            f"{result.get('autorizadas', 0)} autorizada(s), {result.get('erros', 0)} erro(s)."
        ),
        details={
            "data_competencia": data_comp,
            "ambiente": ambiente,
            "transmitir": transmitir,
            "total": result.get("total", len(lote_itens)),
            "autorizadas": result.get("autorizadas", 0),
            "erros": result.get("erros", 0),
        },
        status="success" if result.get("erros", 0) == 0 else "partial",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return {
        "template_id": tpl.id,
        "template_nome": tpl.nome,
        **result,
    }

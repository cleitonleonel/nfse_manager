"""Router de Tesouraria & Recebíveis (Pré-Split Payment — LC 214/2025)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.permissions import assert_client_access, filter_query_by_allowed_clients, get_allowed_client_ids
from app.api.routers.auth import get_current_user
from app.database import get_db
from app.models import CustomerAdvance, ReceivableTitle, User
from app.services.treasury_service import (
    conciliar_extrato_bancario,
    criar_titulos_recebiveis,
    registrar_baixa_titulo,
    resolver_pendencia_cancelamento,
    resumo_tesouraria,
    serialize_title,
)

router = APIRouter(prefix="/api/treasury", tags=["treasury"], dependencies=[Depends(get_current_user)])


class CreateReceivableRequest(BaseModel):
    client_id: int
    descricao: str = Field(..., min_length=2, max_length=240)
    valor_bruto: float = Field(..., gt=0)
    data_vencimento: str = Field(..., description="YYYY-MM-DD")
    tomador_nome: Optional[str] = None
    tomador_documento: Optional[str] = None
    invoice_id: Optional[int] = None
    customer_id: Optional[int] = None
    meio_pagamento: str = Field("pix")
    valor_retencoes: float = Field(0.0, ge=0.0)
    valor_split_ibscbs: float = Field(0.0, ge=0.0)
    valor_entrada_recebido: float = Field(0.0, ge=0.0)
    parcelas: int = Field(1, ge=1, le=60)
    observacoes: Optional[str] = None


class SettleReceivableRequest(BaseModel):
    valor_pago: float = Field(..., gt=0)
    meio_pagamento: Optional[str] = None
    data_liquidacao: Optional[str] = None
    usar_adiantamento_id: Optional[int] = None


class ResolvePendingRequest(BaseModel):
    acao: str = Field(..., description="converter_adiantamento | devolver")


class CreateAdvanceRequest(BaseModel):
    client_id: int
    tomador_nome: str = Field(..., min_length=2, max_length=200)
    tomador_documento: Optional[str] = None
    valor_original: float = Field(..., gt=0)
    observacoes: Optional[str] = None


@router.get("/summary")
def get_treasury_summary(
    client_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if client_id is not None:
        assert_client_access(db, current_user, client_id)
    allowed_ids = get_allowed_client_ids(db, current_user)
    return resumo_tesouraria(db, allowed_ids, client_id=client_id)


@router.get("/titles")
def list_receivable_titles(
    client_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = filter_query_by_allowed_clients(
        db.query(ReceivableTitle),
        ReceivableTitle.client_id,
        db,
        current_user,
        client_id=client_id,
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                ReceivableTitle.descricao.ilike(like),
                ReceivableTitle.tomador_nome.ilike(like),
                ReceivableTitle.tomador_documento.ilike(like),
            )
        )
    rows = query.order_by(ReceivableTitle.data_vencimento.asc(), ReceivableTitle.id.desc()).limit(limit).all()
    serialized = [serialize_title(r) for r in rows]
    if status and status.strip():
        st = status.strip().lower()
        serialized = [s for s in serialized if s["status"] == st]
    return {"items": serialized, "total": len(serialized)}


@router.post("/titles")
def create_receivable_titles(
    payload: CreateReceivableRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_client_access(db, current_user, payload.client_id)
    created = criar_titulos_recebiveis(
        db,
        client_id=payload.client_id,
        descricao=payload.descricao,
        valor_bruto=payload.valor_bruto,
        data_vencimento=payload.data_vencimento,
        tomador_nome=payload.tomador_nome,
        tomador_documento=payload.tomador_documento,
        invoice_id=payload.invoice_id,
        customer_id=payload.customer_id,
        meio_pagamento=payload.meio_pagamento,
        valor_retencoes=payload.valor_retencoes,
        valor_split_ibscbs=payload.valor_split_ibscbs,
        valor_entrada_recebido=payload.valor_entrada_recebido,
        parcelas=payload.parcelas,
        observacoes=payload.observacoes,
        ator_username=current_user.username,
    )
    return {"items": [serialize_title(t) for t in created], "total": len(created)}


@router.post("/titles/{title_id}/settle")
def settle_receivable_title(
    title_id: int,
    payload: SettleReceivableRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    title = db.query(ReceivableTitle).filter(ReceivableTitle.id == title_id).first()
    if not title:
        raise HTTPException(status_code=404, detail="Título não encontrado.")
    assert_client_access(db, current_user, title.client_id)
    updated = registrar_baixa_titulo(
        db,
        title=title,
        valor_pago=payload.valor_pago,
        meio_pagamento=payload.meio_pagamento,
        data_liquidacao=payload.data_liquidacao,
        usar_adiantamento_id=payload.usar_adiantamento_id,
        ator_username=current_user.username,
    )
    return serialize_title(updated)


@router.post("/titles/{title_id}/resolve-pending")
def resolve_pending_title(
    title_id: int,
    payload: ResolvePendingRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    title = db.query(ReceivableTitle).filter(ReceivableTitle.id == title_id).first()
    if not title:
        raise HTTPException(status_code=404, detail="Título não encontrado.")
    assert_client_access(db, current_user, title.client_id)
    return resolver_pendencia_cancelamento(
        db,
        title=title,
        acao=payload.acao,
        ator_username=current_user.username,
    )


@router.get("/advances")
def list_customer_advances(
    client_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = filter_query_by_allowed_clients(
        db.query(CustomerAdvance),
        CustomerAdvance.client_id,
        db,
        current_user,
        client_id=client_id,
    )
    rows = query.order_by(CustomerAdvance.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "id": a.id,
                "client_id": a.client_id,
                "tomador_nome": a.tomador_nome,
                "tomador_documento": a.tomador_documento or "",
                "valor_original": round(float(a.valor_original or 0.0), 2),
                "valor_disponivel": round(float(a.valor_disponivel or 0.0), 2),
                "status": a.status,
                "observacoes": a.observacoes,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in rows
        ]
    }


@router.post("/advances")
def create_customer_advance(
    payload: CreateAdvanceRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_client_access(db, current_user, payload.client_id)
    adv = CustomerAdvance(
        client_id=payload.client_id,
        tomador_nome=payload.tomador_nome.strip(),
        tomador_documento=(payload.tomador_documento or "").strip() or None,
        valor_original=round(float(payload.valor_original), 2),
        valor_disponivel=round(float(payload.valor_original), 2),
        status="disponivel",
        observacoes=(payload.observacoes or "").strip()[:300] or None,
    )
    db.add(adv)
    db.commit()
    db.refresh(adv)
    return {
        "id": adv.id,
        "client_id": adv.client_id,
        "tomador_nome": adv.tomador_nome,
        "valor_disponivel": adv.valor_disponivel,
        "status": adv.status,
    }


@router.post("/reconcile-statement")
async def reconcile_bank_statement(
    client_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_client_access(db, current_user, client_id)
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Arquivo de extrato excede o limite de 5 MB.")
    return conciliar_extrato_bancario(
        db,
        client_id=client_id,
        filename=file.filename or "extrato.ofx",
        content_bytes=raw,
        ator_username=current_user.username,
    )

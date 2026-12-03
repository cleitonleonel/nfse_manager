"""Router de Notas - Sincronização e listagem de NFSe."""

import os
import logging
import datetime
import math
from typing import List, Optional
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db, SessionLocal
from app.models import BatchImportItem, Client, Customer, Invoice, User
from app.schemas import SyncRequest, InvoiceResponse
from app.api.deps import get_nfse_client
from app.api.permissions import assert_client_access, filter_query_by_allowed_clients
from app.api.routers.auth import get_current_user
from app.api.state import TaskStore

logger = logging.getLogger(__name__)
router = APIRouter(tags=["invoices", "sync"], dependencies=[Depends(get_current_user)])


def background_sync(
    sync_id: str,
    client_id: int,
    data_inicio: str,
    data_fim: str,
    tipo: str,
    created_by: Optional[str] = None,
    allowed_client_ids: Optional[List[int]] = None,
):
    """Executa sincronização em background."""
    db = SessionLocal()
    try:
        TaskStore.set_task(
            sync_id,
            {"status": "running", "message": "Iniciando processo...", "progress": 0},
            kind="sync",
            created_by=created_by,
        )

        clients_to_sync = []
        if client_id:
            if allowed_client_ids is not None and int(client_id) not in allowed_client_ids:
                TaskStore.set_task(
                    sync_id,
                    {"status": "failed", "message": "Acesso negado à empresa informada.", "progress": 0},
                    kind="sync",
                    created_by=created_by,
                )
                return
            c = db.query(Client).filter(Client.id == client_id).first()
            if c:
                clients_to_sync.append(c)
        elif allowed_client_ids is not None:
            if allowed_client_ids:
                clients_to_sync = db.query(Client).filter(Client.id.in_(allowed_client_ids)).all()
        else:
            clients_to_sync = db.query(Client).all()

        if not clients_to_sync:
            TaskStore.set_task(
                sync_id,
                {"status": "failed", "message": "Nenhum cliente encontrado.", "progress": 0},
                kind="sync",
                created_by=created_by,
            )
            return

        new_count_total = 0
        succeeded_clients = 0
        failed_errors: list[str] = []
        total_clients = len(clients_to_sync)
        for idx, client_db in enumerate(clients_to_sync):
            client_start = int((idx / total_clients) * 100)
            client_end = int(((idx + 1) / total_clients) * 100)
            client_span = max(1, client_end - client_start)
            nfse = None
            try:
                TaskStore.update_task(
                    sync_id,
                    message=f"[{idx + 1}/{len(clients_to_sync)}] Autenticando {client_db.razao_social}...",
                    progress=min(client_start + 10, 95),
                )
                nfse = get_nfse_client(client_db)
                nfse.autenticar()

                TaskStore.update_task(
                    sync_id,
                    message=f"[{idx + 1}/{len(clients_to_sync)}] Buscando notas {tipo} para {client_db.razao_social}...",
                    progress=min(client_start + 20, 95),
                )

                if tipo == "emitidas":
                    resultado = nfse.listar_notas_emitidas(data_inicio, data_fim)
                else:
                    resultado = nfse.listar_notas_recebidas(data_inicio, data_fim)

                if "erro" in resultado:
                    logger.warning(f"Erro no cliente {client_db.razao_social}: {resultado['erro']}")
                    failed_errors.append(f"{client_db.razao_social}: {resultado['erro']}")
                    continue

                notas = resultado.get("notas", [])
                new_count = 0
                current_client_id = client_db.id
                total_notas = max(1, len(notas))

                for note_idx, nota_data in enumerate(notas):
                    note_progress = client_start + int(client_span * (0.3 + 0.65 * ((note_idx + 1) / total_notas)))
                    TaskStore.update_task(
                        sync_id,
                        message=f"[{idx + 1}/{len(clients_to_sync)}] Processando nota {note_idx + 1}/{len(notas)} de {client_db.razao_social}...",
                        progress=min(note_progress, client_end),
                    )

                    xml_url = nota_data.get("download_xml")
                    if not xml_url:
                        continue

                    chave = xml_url.split("/")[-1]
                    valor_str = nota_data.get("valor", "0").replace("R$", "").replace(".", "").replace(",", ".").strip()
                    try:
                        valor = float(valor_str)
                    except ValueError:
                        valor = 0.0

                    dt_emissao = datetime.datetime.now()
                    raw_date = nota_data.get("data_emissao")
                    if raw_date:
                        try:
                            dt_emissao = datetime.datetime.strptime(raw_date, "%d/%m/%Y")
                        except ValueError:
                            pass

                    existing = db.query(Invoice).filter(Invoice.chave == chave).first()
                    if not existing:
                        new_invoice = Invoice(
                            client_id=current_client_id,
                            chave=chave,
                            numero=nota_data.get("numero") or chave,
                            status=nota_data.get("status_danfs-e", "unknown"),
                            data_emissao=dt_emissao,
                            tipo=tipo,
                            valor=valor,
                            download_url_xml=xml_url,
                            download_url_pdf=nota_data.get("download_danfs-e"),
                            xml_path=nota_data.get("xml_path_saved"),
                        )
                        db.add(new_invoice)
                        new_count += 1
                    else:
                        if not existing.xml_path and nota_data.get("xml_path_saved"):
                            existing.xml_path = nota_data.get("xml_path_saved")
                        if (existing.valor is None or existing.valor == 0.0) and valor > 0.0:
                            existing.valor = valor
                        if (not existing.numero or existing.numero == existing.chave) and nota_data.get("numero"):
                            existing.numero = nota_data.get("numero")

                db.commit()
                succeeded_clients += 1
                new_count_total += new_count
                TaskStore.update_task(
                    sync_id,
                    message=f"[{idx + 1}/{len(clients_to_sync)}] Concluído para {client_db.razao_social}.",
                    progress=client_end,
                )
            except Exception as ce:
                db.rollback()
                logger.error(f"Erro no cliente {client_db.razao_social}: {ce}")
                failed_errors.append(f"{client_db.razao_social}: {ce}")
                cur_task = TaskStore.get_task(sync_id) or {}
                TaskStore.update_task(
                    sync_id,
                    message=f"[{idx + 1}/{len(clients_to_sync)}] Falha ao processar {client_db.razao_social}: {ce}",
                    progress=max(client_start, int(cur_task.get("progress", 0))),
                )
            finally:
                if nfse is not None and hasattr(nfse, "close"):
                    nfse.close()

        if succeeded_clients == 0 and failed_errors:
            TaskStore.set_task(
                sync_id,
                {
                    "status": "failed",
                    "message": f"Sincronização falhou para todas as empresas ({len(failed_errors)}): {failed_errors[0]}",
                    "progress": 100,
                    "errors": failed_errors[:10],
                },
                kind="sync",
                created_by=created_by,
            )
        elif failed_errors:
            TaskStore.set_task(
                sync_id,
                {
                    "status": "completed",
                    "message": (
                        f"Sincronização concluída com avisos: {new_count_total} novas notas "
                        f"({succeeded_clients}/{total_clients} empresas; {len(failed_errors)} falha(s))."
                    ),
                    "progress": 100,
                    "errors": failed_errors[:10],
                },
                kind="sync",
                created_by=created_by,
            )
        else:
            TaskStore.set_task(
                sync_id,
                {
                    "status": "completed",
                    "message": f"Sincronização concluída. {new_count_total} novas notas.",
                    "progress": 100,
                },
                kind="sync",
                created_by=created_by,
            )
    except Exception as e:
        logger.error(f"Sync error: {e}")
        TaskStore.set_task(
            sync_id,
            {"status": "failed", "message": str(e), "progress": 0},
            kind="sync",
            created_by=created_by,
        )
    finally:
        db.close()


@router.post("/api/sync")
def trigger_sync(
    request: SyncRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Iniciar sincronização de notas em background."""
    allowed_ids = assert_client_access(
        db,
        current_user,
        request.client_id if request.client_id else None,
        allow_none_for_admin=True,
    )
    sync_id = f"sync_{request.client_id or 0}_{os.urandom(4).hex()}"
    background_tasks.add_task(
        background_sync,
        sync_id,
        request.client_id or 0,
        request.data_inicio,
        request.data_fim,
        request.tipo,
        current_user.username,
        allowed_ids,
    )
    return {"task_id": sync_id}


@router.get("/api/tasks/{task_id}")
def get_task_status(
    task_id: str,
    current_user: User = Depends(get_current_user),
):
    """Obter status de uma tarefa em background."""
    status = TaskStore.get_task(task_id)
    if not status:
        raise HTTPException(status_code=404, detail="Task not found")
    created_by = status.get("created_by")
    if getattr(current_user, "role", None) != "admin" and created_by and created_by != current_user.username:
        raise HTTPException(status_code=403, detail="Acesso negado ao status desta tarefa.")
    return status


class ClearLocalInvoicesRequest(BaseModel):
    invoice_ids: Optional[List[int]] = None
    client_id: Optional[int] = None
    tipo: Optional[str] = None
    data_inicio: Optional[str] = None
    data_fim: Optional[str] = None


def _apply_invoice_filters(
    query,
    client_id: Optional[int] = None,
    tipo: Optional[str] = None,
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    q: Optional[str] = None,
    status: Optional[str] = None,
):
    if client_id:
        query = query.filter(Invoice.client_id == client_id)
    if tipo:
        query = query.filter(Invoice.tipo == tipo)
    if status and status.strip():
        query = query.filter(Invoice.status == status.strip())

    if data_inicio and data_fim:
        try:
            dt_inicio = datetime.datetime.strptime(data_inicio, "%d/%m/%Y").replace(hour=0, minute=0, second=0)
            dt_fim = datetime.datetime.strptime(data_fim, "%d/%m/%Y").replace(hour=23, minute=59, second=59)
            query = query.filter(Invoice.data_emissao >= dt_inicio, Invoice.data_emissao <= dt_fim)
        except Exception as e:
            logger.warning(f"Erro ao filtrar datas: {e}")

    term = (q or "").strip()
    if term:
        like_term = f"%{term}%"
        query = query.filter(
            or_(
                Invoice.numero.ilike(like_term),
                Invoice.chave.ilike(like_term),
                Invoice.tomador_nome.ilike(like_term),
                Invoice.tomador_documento.ilike(like_term),
            )
        )

    return query


def _delete_invoices_by_ids(db: Session, invoice_ids: List[int]) -> int:
    if not invoice_ids:
        return 0
    db.query(BatchImportItem).filter(BatchImportItem.invoice_id.in_(invoice_ids)).update(
        {BatchImportItem.invoice_id: None},
        synchronize_session=False,
    )
    from app.models import EmissionQueue

    db.query(EmissionQueue).filter(EmissionQueue.invoice_id.in_(invoice_ids)).update(
        {EmissionQueue.invoice_id: None},
        synchronize_session=False,
    )
    deleted_count = (
        db.query(Invoice)
        .filter(Invoice.id.in_(invoice_ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return int(deleted_count or 0)


@router.get("/api/invoices", response_model=List[InvoiceResponse])
def list_invoices(
    client_id: Optional[int] = None,
    tipo: Optional[str] = None,
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    q: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Listar notas com filtros opcionais respeitando o escopo do usuário."""
    query = filter_query_by_allowed_clients(
        db.query(Invoice),
        Invoice.client_id,
        db,
        current_user,
        client_id=client_id,
    )
    query = _apply_invoice_filters(
        query,
        client_id=None,
        tipo=tipo,
        data_inicio=data_inicio,
        data_fim=data_fim,
        q=q,
        status=status,
    )
    return query.order_by(Invoice.data_emissao.desc(), Invoice.id.desc()).all()


@router.get("/api/invoices/paged")
def list_invoices_paged(
    response: Response,
    client_id: Optional[int] = None,
    tipo: Optional[str] = None,
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    q: Optional[str] = None,
    status: Optional[str] = None,
    page: int = Query(1, ge=1, description="Número da página (1-based)"),
    page_size: int = Query(50, ge=1, le=200, description="Quantidade de notas por página"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Listar notas fiscais com paginação server-side e busca por número/chave/tomador (anti-IDOR)."""
    query = filter_query_by_allowed_clients(
        db.query(Invoice),
        Invoice.client_id,
        db,
        current_user,
        client_id=client_id,
    )
    query = _apply_invoice_filters(
        query,
        client_id=None,
        tipo=tipo,
        data_inicio=data_inicio,
        data_fim=data_fim,
        q=q,
        status=status,
    )
    total = int(query.count() or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    safe_page = min(page, total_pages)
    offset = (safe_page - 1) * page_size
    rows = query.order_by(Invoice.data_emissao.desc(), Invoice.id.desc()).offset(offset).limit(page_size).all()
    response.headers["X-Total-Count"] = str(total)
    return {
        "items": [InvoiceResponse.model_validate(r).model_dump(mode="json") for r in rows],
        "total": total,
        "page": safe_page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


@router.get("/api/search/quick")
def quick_global_search(
    q: str = Query("", max_length=120, description="Termo de busca (empresa, CNPJ, nota, chave ou tomador)"),
    limit: int = Query(6, ge=1, le=15),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Busca rápida global (Command Palette Ctrl+K) respeitando estritamente o RBAC/escopo de empresas do usuário."""
    term = (q or "").strip()
    like_term = f"%{term}%" if term else None

    # 1. Empresas acessíveis
    clients_q = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user)
    if like_term:
        clients_q = clients_q.filter(
            or_(
                Client.razao_social.ilike(like_term),
                Client.cnpj.ilike(like_term),
                Client.description.ilike(like_term),
            )
        )
    clients_rows = clients_q.order_by(Client.razao_social.asc()).limit(limit).all()

    # 2. Notas fiscais acessíveis
    inv_rows = []
    cust_rows = []
    if like_term:
        inv_q = filter_query_by_allowed_clients(db.query(Invoice), Invoice.client_id, db, current_user).filter(
            or_(
                Invoice.numero.ilike(like_term),
                Invoice.chave.ilike(like_term),
                Invoice.tomador_nome.ilike(like_term),
                Invoice.tomador_documento.ilike(like_term),
            )
        )
        inv_rows = inv_q.order_by(Invoice.data_emissao.desc(), Invoice.id.desc()).limit(limit).all()

        # 3. Tomadores recorrentes acessíveis
        cust_q = filter_query_by_allowed_clients(db.query(Customer), Customer.client_id, db, current_user).filter(
            or_(
                Customer.razao_social.ilike(like_term),
                Customer.documento.ilike(like_term),
                Customer.email.ilike(like_term),
            )
        )
        cust_rows = cust_q.order_by(Customer.razao_social.asc()).limit(limit).all()

    return {
        "query": term,
        "clients": [
            {
                "id": c.id,
                "cnpj": c.cnpj,
                "razao_social": c.razao_social,
                "status_certificado": c.status_certificado,
            }
            for c in clients_rows
        ],
        "invoices": [
            {
                "id": inv.id,
                "client_id": inv.client_id,
                "numero": inv.numero,
                "chave": inv.chave,
                "tomador_nome": inv.tomador_nome,
                "tomador_documento": inv.tomador_documento,
                "valor": float(inv.valor or 0.0),
                "status": inv.status,
                "tipo": inv.tipo,
                "data_emissao": inv.data_emissao.isoformat() if inv.data_emissao else None,
                "pdf_path": inv.pdf_path,
                "xml_path": inv.xml_path,
            }
            for inv in inv_rows
        ],
        "customers": [
            {
                "id": cu.id,
                "client_id": cu.client_id,
                "documento": cu.documento,
                "razao_social": cu.razao_social,
                "email": cu.email,
            }
            for cu in cust_rows
        ],
    }


@router.post("/api/invoices/limpar-local")
def clear_local_invoices(
    payload: ClearLocalInvoicesRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove registros de notas apenas da base local (sem cancelar na Sefin/ADN) para permitir resincronização limpa."""
    if getattr(current_user, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="Apenas administradores podem limpar notas da base local.")

    ids = [int(i) for i in (payload.invoice_ids or []) if i]
    if ids:
        target_rows = db.query(Invoice.id).filter(Invoice.id.in_(ids)).all()
    else:
        has_filter = any([payload.client_id, payload.tipo, payload.data_inicio and payload.data_fim])
        if not has_filter:
            raise HTTPException(
                status_code=400,
                detail="Informe `invoice_ids` ou pelo menos um filtro (`client_id`, `tipo` ou período) para limpar.",
            )
        query = _apply_invoice_filters(
            db.query(Invoice.id),
            client_id=payload.client_id,
            tipo=payload.tipo,
            data_inicio=payload.data_inicio,
            data_fim=payload.data_fim,
        )
        target_rows = query.all()

    target_ids = [row[0] for row in target_rows]
    removed = _delete_invoices_by_ids(db, target_ids)
    return {
        "removidas": removed,
        "message": f"{removed} nota(s) removida(s) da base local.",
    }


@router.delete("/api/invoices/{invoice_id}")
def delete_local_invoice(
    invoice_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove uma nota específica apenas da base local (sem cancelar na Sefin/ADN)."""
    if getattr(current_user, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="Apenas administradores podem remover notas da base local.")

    exists = db.query(Invoice.id).filter(Invoice.id == invoice_id).first()
    if not exists:
        raise HTTPException(status_code=404, detail="Nota não encontrada.")

    removed = _delete_invoices_by_ids(db, [invoice_id])
    return {
        "removidas": removed,
        "message": "Nota removida da base local.",
    }

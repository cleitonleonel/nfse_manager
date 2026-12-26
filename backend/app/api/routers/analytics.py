"""Router de Analytics - Estatísticas e gráficos de NFSe."""

import logging
import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple, cast
from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from app.api.permissions import filter_query_by_allowed_clients
from app.api.routers.auth import get_current_user
from app.constants import DEFAULT_PERIOD, PERIOD_DAYS_MAP
from app.database import get_db
from app.models import Client, Invoice, User
from app.schemas import DashboardStats, ChartData, ChartPoint, YoYYearSummary
from app.services.html_xml_service import enriquecer_nota_com_xml

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/analytics", tags=["analytics"], dependencies=[Depends(get_current_user)])


def _normalize_date_mode(date_mode: Optional[str]) -> str:
    raw = (date_mode or "emissao").strip().lower()
    return "competencia" if raw in {"competencia", "competência", "comp"} else "emissao"


def _invoice_is_valid_for_financial(inv: Invoice) -> bool:
    st = (inv.status or "").lower()
    return (
        "cancelad" not in st
        and "substitu" not in st
        and st not in {"dps_gerada", "fila_contingencia", "rejeitada", "dps_substituta"}
    )


def _invoice_ref_date(inv: Invoice, date_mode: str) -> Optional[datetime.date]:
    """Resolve a data de referência da nota (`emissao` ou `competencia`) com paridade SQLite/PostgreSQL."""
    if date_mode == "competencia" and inv.payload_dps_json:
        try:
            payload = json.loads(inv.payload_dps_json)
            dc = str(payload.get("data_competencia") or "").strip()
            if re.match(r"^\d{4}-\d{2}-\d{2}", dc):
                return datetime.date.fromisoformat(dc[:10])
            if re.match(r"^\d{4}-\d{2}$", dc):
                return datetime.date(int(dc[:4]), int(dc[5:7]), 1)
            if re.match(r"^\d{2}/\d{2}/\d{4}", dc):
                return datetime.date(int(dc[6:10]), int(dc[3:5]), int(dc[0:2]))
        except Exception:
            pass
    if inv.data_emissao:
        return inv.data_emissao.date() if isinstance(inv.data_emissao, datetime.datetime) else inv.data_emissao
    return None


def _shift_year(d: datetime.date, delta_years: int) -> datetime.date:
    try:
        return d.replace(year=d.year + delta_years)
    except ValueError:
        # 29/02 em ano bissexto -> 28/02
        return d.replace(year=d.year + delta_years, day=28)


def _compute_yoy_pct(atual: float, anterior: float) -> Optional[float]:
    if anterior <= 0:
        return None
    return round(((atual - anterior) / anterior) * 100.0, 2)


def filtro_nota_valida_para_calculo():
    """Retorna expressão SQL para filtrar notas autorizadas/faturáveis (exclui canceladas, substituídas e pendentes/rejeitadas)."""
    status_lower = func.lower(func.coalesce(Invoice.status, ""))
    return and_(
        status_lower.notlike("%cancelad%"),
        status_lower.notlike("%substitu%"),
        status_lower.notin_(["dps_gerada", "fila_contingencia", "rejeitada", "dps_substituta"]),
    )


@router.get("/stats", response_model=DashboardStats)
def get_dashboard_stats(
    client_id: Optional[int] = None,
    period: Optional[str] = Query(None, description="Período opcional (7d, 30d, 90d, 12m)"),
    date_mode: str = Query("emissao", description="Modo de data: emissao | competencia"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Obter estatísticas gerais do dashboard (com suporte a Emissão vs. Competência e comparativo anual YoY)."""
    mode = _normalize_date_mode(date_mode)
    base_q = filter_query_by_allowed_clients(db.query(Invoice), Invoice.client_id, db, current_user, client_id=client_id)
    all_invoices = base_q.all()

    today = datetime.datetime.now(datetime.UTC).date()
    days = PERIOD_DAYS_MAP.get(period, 365) if period else None
    cur_start = today - datetime.timedelta(days=days) if days else None
    yoy_start = _shift_year(cur_start, -1) if cur_start else _shift_year(today - datetime.timedelta(days=365), -1)
    yoy_end = _shift_year(today, -1)
    cur_yoy_window_start = cur_start or (today - datetime.timedelta(days=365))

    filtered_invoices: List[Invoice] = []
    valor_emitidas_cur_window = 0.0
    valor_emitidas_yoy = 0.0

    for inv in all_invoices:
        ref_dt = _invoice_ref_date(inv, mode)
        if cur_start is None or (ref_dt is not None and ref_dt >= cur_start):
            filtered_invoices.append(inv)
        if inv.tipo == "emitidas" and _invoice_is_valid_for_financial(inv) and ref_dt is not None:
            val = float(inv.valor or 0.0)
            if cur_yoy_window_start <= ref_dt <= today:
                valor_emitidas_cur_window += val
            if yoy_start <= ref_dt <= yoy_end:
                valor_emitidas_yoy += val

    valid_invs = [inv for inv in filtered_invoices if _invoice_is_valid_for_financial(inv)]
    total_notas = len(filtered_invoices)
    total_emitidas = sum(1 for inv in valid_invs if inv.tipo == "emitidas")
    total_recebidas = sum(1 for inv in valid_invs if inv.tipo == "recebidas")
    total_clientes = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user).count()
    downloads_pendentes = sum(1 for inv in filtered_invoices if inv.xml_path is None)

    valor_emitidas = round(sum(float(inv.valor or 0.0) for inv in valid_invs if inv.tipo == "emitidas"), 2)
    valor_recebidas = round(sum(float(inv.valor or 0.0) for inv in valid_invs if inv.tipo == "recebidas"), 2)
    valor_total = round(sum(float(inv.valor or 0.0) for inv in valid_invs), 2)
    valor_emitidas_yoy = round(valor_emitidas_yoy, 2)
    variacao_yoy_pct = _compute_yoy_pct(round(valor_emitidas_cur_window, 2), valor_emitidas_yoy)

    c_query = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user, client_id=client_id)
    certificados_expirando = 0
    certificados_vencidos = 0
    for cli in c_query.all():
        dias = cli.dias_para_vencer
        if dias is not None:
            if dias <= 0:
                certificados_vencidos += 1
            elif dias <= 30:
                certificados_expirando += 1

    return {
        "total_notas": total_notas,
        "total_emitidas": total_emitidas,
        "total_recebidas": total_recebidas,
        "total_clientes": total_clientes,
        "downloads_pendentes": downloads_pendentes,
        "valor_total": valor_total,
        "valor_emitidas": valor_emitidas,
        "valor_recebidas": valor_recebidas,
        "certificados_expirando": certificados_expirando,
        "certificados_vencidos": certificados_vencidos,
        "date_mode": mode,
        "period": period,
        "valor_emitidas_yoy": valor_emitidas_yoy,
        "variacao_yoy_pct": variacao_yoy_pct,
    }


@router.get("/chart", response_model=ChartData)
def get_chart_data(
    period: str = DEFAULT_PERIOD,
    client_id: Optional[int] = None,
    date_mode: str = Query("emissao", description="Modo de data: emissao | competencia"),
    compare_yoy: bool = Query(False, description="Incluir série comparativa multi-ano (até 10 anos anteriores)"),
    yoy_years_count: int = Query(5, ge=1, le=10, description="Quantidade de anos anteriores na série histórica (padrão: 5, máx: 10)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Obter série temporal por período, suportando Emissão vs. Competência e série histórica multi-ano (5 a 10 anos)."""
    mode = _normalize_date_mode(date_mode)
    days = PERIOD_DAYS_MAP.get(period, 30)
    today = datetime.datetime.now(datetime.UTC).date()
    cur_start = today - datetime.timedelta(days=days)
    yoy_start = _shift_year(cur_start, -1)
    yoy_end = _shift_year(today, -1)
    by_month = period in {"12m", "1y"}

    base_q = filter_query_by_allowed_clients(db.query(Invoice), Invoice.client_id, db, current_user, client_id=client_id)
    invoices = base_q.all()

    cur_buckets: Dict[str, Dict[str, float]] = {}
    yoy_buckets: Dict[str, float] = {}
    multi_yoy_windows = (
        [
            (today.year - offset, _shift_year(cur_start, -offset), _shift_year(today, -offset))
            for offset in range(1, yoy_years_count + 1)
        ]
        if compare_yoy
        else []
    )
    multi_yoy_totals: Dict[int, float] = {yr: 0.0 for yr, _, _ in multi_yoy_windows}

    def _bucket_key(d: datetime.date) -> str:
        return d.strftime("%Y-%m") if by_month else d.isoformat()

    for inv in invoices:
        if not _invoice_is_valid_for_financial(inv):
            continue
        ref_dt = _invoice_ref_date(inv, mode)
        if ref_dt is None:
            continue
        val = float(inv.valor or 0.0)
        if cur_start <= ref_dt <= today:
            key = _bucket_key(ref_dt)
            b = cur_buckets.setdefault(key, {"emitidas": 0, "recebidas": 0, "valor": 0.0})
            if inv.tipo == "emitidas":
                b["emitidas"] += 1
                b["valor"] += val
            elif inv.tipo == "recebidas":
                b["recebidas"] += 1
        if compare_yoy and inv.tipo == "emitidas":
            if yoy_start <= ref_dt <= yoy_end:
                aligned_dt = _shift_year(ref_dt, +1)
                key_aligned = _bucket_key(aligned_dt)
                yoy_buckets[key_aligned] = yoy_buckets.get(key_aligned, 0.0) + val
            for yr, w_start, w_end in multi_yoy_windows:
                if w_start <= ref_dt <= w_end:
                    multi_yoy_totals[yr] = multi_yoy_totals.get(yr, 0.0) + val

    all_keys = sorted(set(cur_buckets.keys()) | (set(yoy_buckets.keys()) if compare_yoy else set()))
    points: List[ChartPoint] = []
    total_atual = 0.0
    total_yoy = 0.0
    for key in all_keys:
        b = cur_buckets.get(key, {"emitidas": 0, "recebidas": 0, "valor": 0.0})
        v_cur = round(float(b["valor"]), 2)
        v_yoy = round(float(yoy_buckets.get(key, 0.0)), 2) if compare_yoy else 0.0
        total_atual += v_cur
        total_yoy += v_yoy
        points.append(
            ChartPoint(
                label=key,
                emitidas=int(b["emitidas"]),
                recebidas=int(b["recebidas"]),
                valor=v_cur,
                valor_yoy=v_yoy,
            )
        )

    total_atual = round(total_atual, 2)
    total_yoy = round(total_yoy, 2)
    yoy_years = [
        YoYYearSummary(
            year=yr,
            total=round(float(multi_yoy_totals.get(yr, 0.0)), 2),
            variacao_vs_atual_pct=_compute_yoy_pct(total_atual, round(float(multi_yoy_totals.get(yr, 0.0)), 2)),
        )
        for yr, _, _ in multi_yoy_windows
    ]
    return ChartData(
        points=points,
        date_mode=mode,
        compare_yoy=compare_yoy,
        total_atual=total_atual,
        total_yoy=total_yoy,
        variacao_yoy_pct=_compute_yoy_pct(total_atual, total_yoy) if compare_yoy else None,
        yoy_years=yoy_years,
    )


@router.post("/enrich-xml")
def enrich_from_xml(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Enriquecer notas com dados do XML local (escopado às empresas autorizadas)."""
    invoices = filter_query_by_allowed_clients(
        db.query(Invoice).filter(Invoice.xml_path.is_not(None)),
        Invoice.client_id,
        db,
        current_user,
    ).all()

    updated = 0
    errors = 0
    for invoice in invoices:
        try:
            xml_path = getattr(invoice, "xml_path", None)
            if not xml_path:
                continue

            valor_antigo = getattr(invoice, "valor", None)
            numero_antigo = getattr(invoice, "numero", None)
            data_antiga = getattr(invoice, "data_emissao", None)

            enriquecer_nota_com_xml(
                invoice,
                xml_path=cast(str, xml_path),
                atualizar_data=True,
                apenas_se_vazio=True,
            )

            changed = (
                getattr(invoice, "valor", None) != valor_antigo
                or getattr(invoice, "numero", None) != numero_antigo
                or getattr(invoice, "data_emissao", None) != data_antiga
            )
            if changed:
                db.add(invoice)
                updated += 1
        except Exception as e:
            logger.warning(f"Erro ao enriquecer nota {invoice.id}: {e}")
            errors += 1

    db.commit()
    return {"message": f"{updated} notas enriquecidas com sucesso.", "updated": updated, "errors": errors}


@router.get("/ranking")
def get_ranking(
    period: str = DEFAULT_PERIOD,
    date_mode: str = Query("emissao", description="Modo de data: emissao | competencia"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Obter ranking de clientes por período (emissão ou competência, desconsidera notas canceladas/pendentes)."""
    mode = _normalize_date_mode(date_mode)
    days = PERIOD_DAYS_MAP.get(period, 30)
    today = datetime.datetime.now(datetime.UTC).date()
    date_limit = today - datetime.timedelta(days=days)

    clients_map = {
        c.id: c.razao_social
        for c in filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user).all()
    }
    invs_q = filter_query_by_allowed_clients(db.query(Invoice), Invoice.client_id, db, current_user)
    totals: Dict[int, Tuple[float, float]] = {}

    for inv in invs_q.all():
        if inv.client_id is None or not _invoice_is_valid_for_financial(inv):
            continue
        ref_dt = _invoice_ref_date(inv, mode)
        if ref_dt is None or ref_dt < date_limit:
            continue
        em_cur, rec_cur = totals.get(inv.client_id, (0.0, 0.0))
        val = float(inv.valor or 0.0)
        if inv.tipo == "emitidas":
            em_cur += val
        elif inv.tipo == "recebidas":
            rec_cur += val
        totals[inv.client_id] = (em_cur, rec_cur)

    top_emitidas = sorted(
        [
            {"client_id": cid, "razao_social": clients_map.get(cid, f"Cliente #{cid}"), "valor": round(em, 2)}
            for cid, (em, _) in totals.items()
            if em > 0
        ],
        key=lambda x: x["valor"],
        reverse=True,
    )[:5]

    top_recebidas = sorted(
        [
            {"client_id": cid, "razao_social": clients_map.get(cid, f"Cliente #{cid}"), "valor": round(rec, 2)}
            for cid, (_, rec) in totals.items()
            if rec > 0
        ],
        key=lambda x: x["valor"],
        reverse=True,
    )[:5]

    return {"top_emitidas": top_emitidas, "top_recebidas": top_recebidas, "date_mode": mode}


REGIME_ANNUAL_LIMITS = {
    "mei": {"limite_anual": 81000.0, "limite_federal": 81000.0, "rotulo": "MEI (Teto Anual R$ 81.000)"},
    "simples": {
        "limite_anual": 3600000.0,
        "limite_federal": 4800000.0,
        "rotulo": "Simples Nacional (Sublimite ISS R$ 3,6M)",
    },
}


@router.get("/regime-limit")
def get_regime_annual_limit(
    client_id: Optional[int] = None,
    ano: Optional[int] = Query(None, ge=2020, le=2100),
    date_mode: str = Query("emissao", description="Modo de data: emissao | competencia"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Termômetro de faturamento anual vs. teto legal do MEI (R$ 81k) e sublimite do Simples Nacional."""
    mode = _normalize_date_mode(date_mode)
    today = datetime.datetime.now(datetime.UTC).date()
    ano_alvo = int(ano or today.year)
    meses_decorridos = today.month if ano_alvo == today.year else 12

    clients = filter_query_by_allowed_clients(
        db.query(Client),
        Client.id,
        db,
        current_user,
        client_id=client_id,
    ).all()

    if not clients:
        return {"ano": ano_alvo, "date_mode": mode, "applicable": False, "destaque": None, "items": []}

    client_ids = [c.id for c in clients]
    invs = (
        db.query(Invoice)
        .filter(Invoice.client_id.in_(client_ids), Invoice.tipo == "emitidas")
        .all()
    )
    faturamento_por_cliente: Dict[int, float] = {cid: 0.0 for cid in client_ids}
    qtd_por_cliente: Dict[int, int] = {cid: 0 for cid in client_ids}
    for inv in invs:
        if not _invoice_is_valid_for_financial(inv):
            continue
        ref_dt = _invoice_ref_date(inv, mode)
        if ref_dt is None or ref_dt.year != ano_alvo:
            continue
        faturamento_por_cliente[inv.client_id] = faturamento_por_cliente.get(inv.client_id, 0.0) + float(
            inv.valor or 0.0
        )
        qtd_por_cliente[inv.client_id] = qtd_por_cliente.get(inv.client_id, 0) + 1

    items: List[Dict[str, Any]] = []
    for cli in clients:
        regime = str(cli.regime_tributario or "normal").strip().lower()
        cfg = REGIME_ANNUAL_LIMITS.get(regime)
        if not cfg:
            continue
        fat = round(faturamento_por_cliente.get(cli.id, 0.0), 2)
        lim = float(cfg["limite_anual"])
        pct = round((fat / lim) * 100.0, 1) if lim > 0 else 0.0
        saldo = round(max(0.0, lim - fat), 2)
        excedente = round(max(0.0, fat - lim), 2)
        media_mensal = round(fat / max(1, meses_decorridos), 2)
        projecao_anual = round(media_mensal * 12.0, 2)
        if pct > 100.0:
            status_alerta = "exceeded"
        elif pct >= 95.0:
            status_alerta = "critical"
        elif pct >= 80.0:
            status_alerta = "warning"
        else:
            status_alerta = "ok"

        items.append(
            {
                "client_id": cli.id,
                "razao_social": cli.razao_social or cli.cnpj,
                "cnpj": cli.cnpj,
                "regime_tributario": regime,
                "rotulo_regime": cfg["rotulo"],
                "ano": ano_alvo,
                "qtd_notas": qtd_por_cliente.get(cli.id, 0),
                "faturamento_anual": fat,
                "limite_anual": lim,
                "limite_federal": float(cfg["limite_federal"]),
                "percentual_uso": pct,
                "saldo_restante": saldo,
                "excedente": excedente,
                "media_mensal": media_mensal,
                "projecao_anual": projecao_anual,
                "status_alerta": status_alerta,
            }
        )

    items.sort(key=lambda x: (x["percentual_uso"], x["faturamento_anual"]), reverse=True)
    return {
        "ano": ano_alvo,
        "date_mode": mode,
        "applicable": len(items) > 0,
        "destaque": items[0] if items else None,
        "items": items,
    }

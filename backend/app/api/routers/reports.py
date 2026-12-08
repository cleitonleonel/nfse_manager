"""Router de Relatórios - Exportação de dados em múltiplos formatos."""

import csv
import datetime
from email.message import EmailMessage
import io
import json
import re
import zipfile
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
import openpyxl
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.permissions import assert_client_access, filter_query_by_allowed_clients, get_allowed_client_ids
from app.api.routers.auth import get_current_user
from app.constants import DEFAULT_PERIOD, PERIOD_DAYS_MAP
from app.core.config import resolve_storage_path
from app.database import get_db
from app.models import Client, Invoice, User
from app.services.email_service import EmailService
from app.services.split_payment_service import calcular_apuracao_e_split_payment

router = APIRouter(prefix="/api/reports", tags=["reports"], dependencies=[Depends(get_current_user)])


@router.get("/export")
def export_report(
    format: str,
    period: str = DEFAULT_PERIOD,
    client_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Exportar relatório em JSON, CSV ou XLSX."""
    days = PERIOD_DAYS_MAP.get(period, 30)
    date_limit = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)

    query = filter_query_by_allowed_clients(
        db.query(Invoice).filter(Invoice.data_emissao >= date_limit),
        Invoice.client_id,
        db,
        current_user,
        client_id=client_id,
    )

    invoices = query.order_by(Invoice.data_emissao.desc()).all()

    def nota_valida_para_calculo(n: Invoice) -> bool:
        st = (n.status or "").lower()
        return (
            "cancelad" not in st
            and "substitu" not in st
            and st not in {"dps_gerada", "fila_contingencia", "rejeitada", "dps_substituta"}
        )

    total_emitidas = sum(n.valor or 0 for n in invoices if n.tipo == "emitidas" and nota_valida_para_calculo(n))
    total_recebidas = sum(n.valor or 0 for n in invoices if n.tipo == "recebidas" and nota_valida_para_calculo(n))
    saldo = total_emitidas - total_recebidas

    if format == "json":
        return {
            "period": period,
            "client_id": client_id,
            "total_emitidas": total_emitidas,
            "total_recebidas": total_recebidas,
            "saldo_liquido": saldo,
            "notas": [
                {
                    "id": n.id,
                    "numero": n.numero,
                    "data": n.data_emissao.isoformat() if n.data_emissao else None,
                    "tipo": n.tipo,
                    "valor": n.valor,
                    "status": n.status,
                }
                for n in invoices
            ],
        }

    elif format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["RESUMO FINANCEIRO"])
        writer.writerow(["Total Receitas (Emitidas)", f"R$ {total_emitidas:.2f}"])
        writer.writerow(["Total Despesas (Recebidas)", f"R$ {total_recebidas:.2f}"])
        writer.writerow(["Saldo Líquido", f"R$ {saldo:.2f}"])
        writer.writerow([])
        writer.writerow(["DETALHAMENTO DE NOTAS"])
        writer.writerow(["ID", "Data", "Número", "Tipo", "Status", "Valor (R$)"])
        for n in invoices:
            dt_str = n.data_emissao.strftime("%d/%m/%Y %H:%M") if n.data_emissao else ""
            writer.writerow([n.id, dt_str, n.numero or "", n.tipo, n.status, f"{n.valor or 0:.2f}"])

        output.seek(0)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=relatorio_nfse.csv"},
        )

    elif format == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Relatório NFSe"

        ws.append(["RESUMO FINANCEIRO"])
        ws.append(["Total Receitas (Emitidas)", total_emitidas])
        ws.append(["Total Despesas (Recebidas)", total_recebidas])
        ws.append(["Saldo Líquido", saldo])
        ws.append([])

        ws.append(["DETALHAMENTO DE NOTAS"])
        ws.append(["ID", "Data", "Número", "Tipo", "Status", "Valor"])

        for n in invoices:
            dt_str = n.data_emissao.strftime("%d/%m/%Y %H:%M") if n.data_emissao else ""
            ws.append([n.id, dt_str, n.numero or "", n.tipo, n.status, n.valor or 0])

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)

        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=relatorio_nfse.xlsx"},
        )
    else:
        raise HTTPException(status_code=400, detail="Formato não suportado")


def _nota_competencia(n: Invoice) -> str:
    if n.payload_dps_json:
        try:
            payload = json.loads(n.payload_dps_json)
            dc = str(payload.get("data_competencia") or "").strip()
            if re.match(r"^\d{4}-\d{2}", dc):
                return dc[:7]
            if re.match(r"^\d{2}/\d{2}/\d{4}", dc):
                return f"{dc[6:10]}-{dc[3:5]}"
        except Exception:
            pass
    if n.data_emissao:
        return n.data_emissao.strftime("%Y-%m")
    return ""


@router.get("/competencia")
def export_competencia_report(
    competencia: Optional[str] = Query(None, description="Competência mensal YYYY-MM (padrão: mês atual)"),
    client_id: Optional[int] = Query(None, description="Filtrar por ID do Prestador"),
    format: str = Query("json", description="json, csv, xlsx ou pdf"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Gera relatório contábil de conferência por competência mensal (emitidas, recebidas, tributos e canceladas)."""
    comp_alvo = (competencia or datetime.datetime.now(datetime.UTC).strftime("%Y-%m")).strip()
    if not re.match(r"^\d{4}-\d{2}$", comp_alvo):
        raise HTTPException(status_code=400, detail="Competência inválida. Informe no formato YYYY-MM (ex: 2026-11).")

    query = filter_query_by_allowed_clients(
        db.query(Invoice),
        Invoice.client_id,
        db,
        current_user,
        client_id=client_id,
    )

    todas = query.order_by(Invoice.data_emissao.asc()).all()
    notas = [n for n in todas if _nota_competencia(n) == comp_alvo]

    allowed_clients = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user).all()
    clients_map: Dict[int, str] = {
        c.id: c.razao_social or c.cnpj
        for c in allowed_clients
    }

    def is_ativa(n: Invoice) -> bool:
        st = (n.status or "").lower()
        return "cancelad" not in st and "substitu" not in st

    emitidas_ativas = [n for n in notas if n.tipo == "emitidas" and is_ativa(n)]
    recebidas_ativas = [n for n in notas if n.tipo == "recebidas" and is_ativa(n)]
    canceladas = [n for n in notas if not is_ativa(n)]
    pendentes_fila = [n for n in emitidas_ativas if n.status in {"dps_gerada", "fila_contingencia"}]

    total_emitidas_bruto = round(sum(float(n.valor or 0.0) for n in emitidas_ativas), 2)
    total_emitidas_liquido = round(
        sum(float(n.valor_liquido if n.valor_liquido is not None else (n.valor or 0.0)) for n in emitidas_ativas),
        2,
    )
    total_recebidas = round(sum(float(n.valor or 0.0) for n in recebidas_ativas), 2)
    total_iss = round(sum(float(n.valor_iss or 0.0) for n in emitidas_ativas), 2)
    total_ibs = round(sum(float(n.valor_ibs or 0.0) for n in emitidas_ativas), 2)
    total_cbs = round(sum(float(n.valor_cbs or 0.0) for n in emitidas_ativas), 2)

    resumo = {
        "competencia": comp_alvo,
        "client_id": client_id,
        "qtd_total": len(notas),
        "qtd_emitidas_ativas": len(emitidas_ativas),
        "qtd_recebidas_ativas": len(recebidas_ativas),
        "qtd_canceladas_substituidas": len(canceladas),
        "qtd_pendentes_fila": len(pendentes_fila),
        "total_emitidas_bruto": total_emitidas_bruto,
        "total_emitidas_liquido": total_emitidas_liquido,
        "total_recebidas": total_recebidas,
        "saldo_operacional": round(total_emitidas_bruto - total_recebidas, 2),
        "total_iss": total_iss,
        "total_ibs": total_ibs,
        "total_cbs": total_cbs,
    }

    detalhes: List[Dict[str, Any]] = [
        {
            "id": n.id,
            "data_emissao": n.data_emissao.isoformat() if n.data_emissao else None,
            "competencia": comp_alvo,
            "prestador": clients_map.get(n.client_id, "-"),
            "numero": n.numero or "",
            "chave": n.chave or "",
            "tipo": n.tipo,
            "status": n.status,
            "tomador_documento": n.tomador_documento or "",
            "tomador_nome": n.tomador_nome or "",
            "c_trib_nac": n.c_trib_nac or "",
            "c_class_trib": n.c_class_trib or "",
            "valor": round(float(n.valor or 0.0), 2),
            "valor_iss": round(float(n.valor_iss or 0.0), 2),
            "valor_ibs": round(float(n.valor_ibs or 0.0), 2),
            "valor_cbs": round(float(n.valor_cbs or 0.0), 2),
            "valor_liquido": round(float(n.valor_liquido if n.valor_liquido is not None else (n.valor or 0.0)), 2),
        }
        for n in notas
    ]

    fmt = (format or "json").strip().lower()
    if fmt == "json":
        return {"resumo": resumo, "notas": detalhes}

    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow([f"RELATÓRIO DE CONFERÊNCIA POR COMPETÊNCIA — {comp_alvo}"])
        writer.writerow(["Emitidas Ativas", resumo["qtd_emitidas_ativas"], f"{total_emitidas_bruto:.2f}"])
        writer.writerow(["Recebidas Ativas", resumo["qtd_recebidas_ativas"], f"{total_recebidas:.2f}"])
        writer.writerow(["Canceladas / Substituídas", resumo["qtd_canceladas_substituidas"], "0.00"])
        writer.writerow(["Total ISSQN (R$)", "", f"{total_iss:.2f}"])
        writer.writerow(["Total IBS (R$)", "", f"{total_ibs:.2f}"])
        writer.writerow(["Total CBS (R$)", "", f"{total_cbs:.2f}"])
        writer.writerow([])
        writer.writerow([
            "ID", "Data", "Prestador", "Número", "Chave", "Tipo", "Status",
            "Tomador CNPJ", "Tomador Nome", "cTribNac", "cClassTrib",
            "Valor Bruto", "ISSQN", "IBS", "CBS", "Valor Líquido",
        ])
        for d in detalhes:
            writer.writerow([
                d["id"], d["data_emissao"] or "", d["prestador"], d["numero"], d["chave"],
                d["tipo"], d["status"], d["tomador_documento"], d["tomador_nome"],
                d["c_trib_nac"], d["c_class_trib"],
                f"{d['valor']:.2f}", f"{d['valor_iss']:.2f}", f"{d['valor_ibs']:.2f}",
                f"{d['valor_cbs']:.2f}", f"{d['valor_liquido']:.2f}",
            ])
        payload = ("\ufeff" + out.getvalue()).encode("utf-8")
        return StreamingResponse(
            io.BytesIO(payload),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=competencia_{comp_alvo}.csv"},
        )

    if fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws_res = wb.active
        ws_res.title = "Resumo Competência"
        ws_res.append(["Indicador", "Valor"])
        ws_res.append(["Competência", comp_alvo])
        ws_res.append(["Notas Emitidas Ativas", resumo["qtd_emitidas_ativas"]])
        ws_res.append(["Notas Recebidas Ativas", resumo["qtd_recebidas_ativas"]])
        ws_res.append(["Canceladas / Substituídas", resumo["qtd_canceladas_substituidas"]])
        ws_res.append(["Pendentes na Fila", resumo["qtd_pendentes_fila"]])
        ws_res.append(["Total Bruto Emitidas (R$)", total_emitidas_bruto])
        ws_res.append(["Total Líquido Emitidas (R$)", total_emitidas_liquido])
        ws_res.append(["Total Despesas Recebidas (R$)", total_recebidas])
        ws_res.append(["Total ISSQN (R$)", total_iss])
        ws_res.append(["Total IBS (R$)", total_ibs])
        ws_res.append(["Total CBS (R$)", total_cbs])

        ws_det = wb.create_sheet("Notas da Competência")
        ws_det.append([
            "ID", "Data", "Prestador", "Número", "Chave", "Tipo", "Status",
            "Tomador CNPJ", "Tomador Nome", "cTribNac", "cClassTrib",
            "Valor Bruto", "ISSQN", "IBS", "CBS", "Valor Líquido",
        ])
        for d in detalhes:
            ws_det.append([
                d["id"], d["data_emissao"] or "", d["prestador"], d["numero"], d["chave"],
                d["tipo"], d["status"], d["tomador_documento"], d["tomador_nome"],
                d["c_trib_nac"], d["c_class_trib"],
                d["valor"], d["valor_iss"], d["valor_ibs"], d["valor_cbs"], d["valor_liquido"],
            ])

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=competencia_{comp_alvo}.xlsx"},
        )

    if fmt == "pdf":
        pdf_bytes = _build_competencia_pdf(
            comp_alvo=comp_alvo,
            resumo=resumo,
            detalhes=detalhes,
            prestador_label=clients_map.get(client_id, "Todas as Empresas") if client_id else "Todas as Empresas",
        )
        return StreamingResponse(
            io.BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=competencia_{comp_alvo}.pdf"},
        )

    raise HTTPException(status_code=400, detail="Formato não suportado. Utilize 'json', 'csv', 'xlsx' ou 'pdf'.")


def _pdf_safe(text: Any, max_len: Optional[int] = None) -> str:
    raw = str(text or "")
    replacements = {
        "—": "-",
        "–": "-",
        "•": "*",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        raw = raw.replace(src, dst)
    cleaned = raw.encode("latin-1", "replace").decode("latin-1")
    if max_len and len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "."
    return cleaned


def _fmt_brl(val: float) -> str:
    s = f"{float(val or 0.0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


def _build_competencia_pdf(
    *,
    comp_alvo: str,
    resumo: Dict[str, Any],
    detalhes: List[Dict[str, Any]],
    prestador_label: str,
) -> bytes:
    """Gera relatório contábil mensal em PDF A4 paisagem via fpdf2."""
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Cabeçalho
    pdf.set_fill_color(24, 38, 66)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(
        0,
        10,
        _pdf_safe(f"NFSe Manager Pro - Conferencia Mensal ({comp_alvo})"),
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
        fill=True,
    )
    pdf.set_text_color(45, 55, 72)
    pdf.set_font("Helvetica", "", 9)
    gerado_em = datetime.datetime.now(datetime.UTC).strftime("%d/%m/%Y %H:%M UTC")
    pdf.cell(
        0,
        6,
        _pdf_safe(f"Prestador: {prestador_label}   |   Gerado em: {gerado_em}"),
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    pdf.ln(2)

    # Quadro de resumo financeiro & tributos
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(238, 242, 249)
    pdf.cell(
        0,
        7,
        "Resumo Financeiro e Tributario da Competencia",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
        fill=True,
    )
    pdf.set_font("Helvetica", "", 9)

    kpis = [
        ("Emitidas Ativas (Bruto)", f"{resumo['qtd_emitidas_ativas']} un. | {_fmt_brl(resumo['total_emitidas_bruto'])}"),
        ("Emitidas Ativas (Liquido)", _fmt_brl(resumo["total_emitidas_liquido"])),
        ("Recebidas Ativas", f"{resumo['qtd_recebidas_ativas']} un. | {_fmt_brl(resumo['total_recebidas'])}"),
        ("Saldo Operacional", _fmt_brl(resumo["saldo_operacional"])),
        ("Total ISSQN", _fmt_brl(resumo["total_iss"])),
        ("Total IBS / CBS", f"{_fmt_brl(resumo['total_ibs'])} / {_fmt_brl(resumo['total_cbs'])}"),
        ("Canceladas / Substituidas", str(resumo["qtd_canceladas_substituidas"])),
        ("Pendentes na Fila", str(resumo["qtd_pendentes_fila"])),
    ]
    col_w = 69.25
    for idx in range(0, len(kpis), 4):
        row = kpis[idx : idx + 4]
        pdf.set_font("Helvetica", "B", 8)
        for label, _ in row:
            pdf.cell(col_w, 5, _pdf_safe(label), border="TLR")
        pdf.ln()
        pdf.set_font("Helvetica", "", 9)
        for _, value in row:
            pdf.cell(col_w, 6, _pdf_safe(value), border="BLR")
        pdf.ln()
    pdf.ln(3)

    # Tabela detalhada de notas
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(238, 242, 249)
    pdf.cell(
        0,
        7,
        _pdf_safe(f"Detalhamento de Notas ({len(detalhes)} registro(s))"),
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
        fill=True,
    )

    headers = [
        ("Data", 22),
        ("Numero", 18),
        ("Tipo", 18),
        ("Status", 24),
        ("Prestador", 44),
        ("Tomador", 53),
        ("Bruto", 26),
        ("ISSQN", 22),
        ("IBS+CBS", 24),
        ("Liquido", 26),
    ]
    pdf.set_fill_color(226, 232, 240)
    pdf.set_font("Helvetica", "B", 8)
    for title, width in headers:
        pdf.cell(width, 6, title, border=1, fill=True, align="C")
    pdf.ln()

    pdf.set_font("Helvetica", "", 7.5)
    if not detalhes:
        pdf.cell(sum(w for _, w in headers), 8, "Nenhuma nota encontrada nesta competencia.", border=1, align="C")
        pdf.ln()
    else:
        for idx, item in enumerate(detalhes):
            if idx % 2 == 1:
                pdf.set_fill_color(248, 250, 252)
            else:
                pdf.set_fill_color(255, 255, 255)
            dt_raw = str(item.get("data_emissao") or "")[:10]
            ibscbs_val = float(item.get("valor_ibs") or 0.0) + float(item.get("valor_cbs") or 0.0)
            row_vals = [
                (dt_raw, 22, "C"),
                (_pdf_safe(item.get("numero") or "-", 12), 18, "C"),
                (_pdf_safe(item.get("tipo") or "-", 10), 18, "C"),
                (_pdf_safe(item.get("status") or "-", 14), 24, "C"),
                (_pdf_safe(item.get("prestador") or "-", 26), 44, "L"),
                (_pdf_safe(item.get("tomador_nome") or item.get("tomador_documento") or "-", 32), 53, "L"),
                (_fmt_brl(item.get("valor") or 0.0), 26, "R"),
                (_fmt_brl(item.get("valor_iss") or 0.0), 22, "R"),
                (_fmt_brl(ibscbs_val), 24, "R"),
                (_fmt_brl(item.get("valor_liquido") or 0.0), 26, "R"),
            ]
            for val_txt, width, align in row_vals:
                pdf.cell(width, 5.5, val_txt, border=1, fill=True, align=align)
            pdf.ln()

    raw_out = pdf.output()
    return bytes(raw_out) if isinstance(raw_out, (bytes, bytearray)) else str(raw_out).encode("latin-1")


class AccountantPackageEmailRequest(BaseModel):
    competencia: Optional[str] = Field(None, description="Competência YYYY-MM (padrão: mês atual)")
    client_id: Optional[int] = Field(None, description="ID da empresa prestadora")
    destinatario: str = Field(..., min_length=5, max_length=254, description="E-mail do contador")
    mensagem_opcional: Optional[str] = Field(None, max_length=1000)


def _safe_zip_member_name(raw_name: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", (raw_name or "").strip())
    cleaned = cleaned.lstrip(".")
    return cleaned or fallback


def _build_accountant_package_zip(
    db: Session,
    current_user: User,
    competencia: Optional[str],
    client_id: Optional[int],
) -> tuple[bytes, str, Dict[str, Any], Optional[Client]]:
    """Monta o Pacote Mensal do Contador (.zip) com XMLs, PDFs, Conferência PDF/CSV e resumo fiscal."""
    comp_alvo = (competencia or datetime.datetime.now(datetime.UTC).strftime("%Y-%m")).strip()
    if not re.match(r"^\d{4}-\d{2}$", comp_alvo):
        raise HTTPException(status_code=400, detail="Competência inválida. Informe no formato YYYY-MM (ex: 2026-12).")

    if client_id is not None:
        assert_client_access(db, current_user, client_id, allow_none_for_admin=True)

    query = filter_query_by_allowed_clients(
        db.query(Invoice),
        Invoice.client_id,
        db,
        current_user,
        client_id=client_id,
    )
    todas = query.order_by(Invoice.data_emissao.asc()).all()
    notas = [n for n in todas if _nota_competencia(n) == comp_alvo]

    allowed_clients = filter_query_by_allowed_clients(db.query(Client), Client.id, db, current_user).all()
    clients_map: Dict[int, str] = {c.id: c.razao_social or c.cnpj for c in allowed_clients}
    target_client: Optional[Client] = None
    if client_id is not None:
        target_client = next((c for c in allowed_clients if c.id == int(client_id)), None)

    def is_ativa(n: Invoice) -> bool:
        st = (n.status or "").lower()
        return "cancelad" not in st and "substitu" not in st

    emitidas_ativas = [n for n in notas if n.tipo == "emitidas" and is_ativa(n)]
    recebidas_ativas = [n for n in notas if n.tipo == "recebidas" and is_ativa(n)]
    canceladas = [n for n in notas if not is_ativa(n)]
    pendentes_fila = [n for n in emitidas_ativas if n.status in {"dps_gerada", "fila_contingencia"}]

    resumo = {
        "competencia": comp_alvo,
        "client_id": client_id,
        "qtd_total": len(notas),
        "qtd_emitidas_ativas": len(emitidas_ativas),
        "qtd_recebidas_ativas": len(recebidas_ativas),
        "qtd_canceladas_substituidas": len(canceladas),
        "qtd_pendentes_fila": len(pendentes_fila),
        "total_emitidas_bruto": round(sum(float(n.valor or 0.0) for n in emitidas_ativas), 2),
        "total_emitidas_liquido": round(
            sum(float(n.valor_liquido if n.valor_liquido is not None else (n.valor or 0.0)) for n in emitidas_ativas),
            2,
        ),
        "total_recebidas": round(sum(float(n.valor or 0.0) for n in recebidas_ativas), 2),
        "total_iss": round(sum(float(n.valor_iss or 0.0) for n in emitidas_ativas), 2),
        "total_ibs": round(sum(float(n.valor_ibs or 0.0) for n in emitidas_ativas), 2),
        "total_cbs": round(sum(float(n.valor_cbs or 0.0) for n in emitidas_ativas), 2),
    }
    resumo["saldo_operacional"] = round(resumo["total_emitidas_bruto"] - resumo["total_recebidas"], 2)

    detalhes: List[Dict[str, Any]] = [
        {
            "id": n.id,
            "data_emissao": n.data_emissao.isoformat() if n.data_emissao else None,
            "competencia": comp_alvo,
            "prestador": clients_map.get(n.client_id, "-"),
            "numero": n.numero or "",
            "chave": n.chave or "",
            "tipo": n.tipo,
            "status": n.status,
            "tomador_documento": n.tomador_documento or "",
            "tomador_nome": n.tomador_nome or "",
            "c_trib_nac": n.c_trib_nac or "",
            "c_class_trib": n.c_class_trib or "",
            "valor": round(float(n.valor or 0.0), 2),
            "valor_iss": round(float(n.valor_iss or 0.0), 2),
            "valor_ibs": round(float(n.valor_ibs or 0.0), 2),
            "valor_cbs": round(float(n.valor_cbs or 0.0), 2),
            "valor_liquido": round(float(n.valor_liquido if n.valor_liquido is not None else (n.valor or 0.0)), 2),
        }
        for n in notas
    ]

    buf = io.BytesIO()
    xml_count = 0
    pdf_count = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Conferência em PDF
        pdf_bytes = _build_competencia_pdf(
            comp_alvo=comp_alvo,
            resumo=resumo,
            detalhes=detalhes,
            prestador_label=(target_client.razao_social or target_client.cnpj) if target_client else "Todas as Empresas",
        )
        zf.writestr(f"conferencia_{comp_alvo}.pdf", pdf_bytes)

        # 2. Conferência em CSV (UTF-8 BOM para Excel)
        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf, delimiter=";")
        writer.writerow(
            ["Data", "Competencia", "Prestador", "Numero", "Chave", "Tipo", "Status", "Tomador", "Valor", "ISS", "IBS", "CBS", "Liquido"]
        )
        for d in detalhes:
            writer.writerow(
                [
                    (d["data_emissao"] or "")[:10],
                    d["competencia"],
                    d["prestador"],
                    d["numero"],
                    d["chave"],
                    d["tipo"],
                    d["status"],
                    d["tomador_nome"] or d["tomador_documento"],
                    d["valor"],
                    d["valor_iss"],
                    d["valor_ibs"],
                    d["valor_cbs"],
                    d["valor_liquido"],
                ]
            )
        zf.writestr(f"conferencia_{comp_alvo}.csv", ("\ufeff" + csv_buf.getvalue()).encode("utf-8"))

        # 3. XMLs e PDFs organizados por tipo (usando resolve_storage_path)
        seen_names = set()
        for n in notas:
            sub = "emitidas" if n.tipo == "emitidas" else "recebidas"
            base_stem = _safe_zip_member_name(f"{n.numero or n.id}_{n.chave or ''}", f"nota_{n.id}")
            if n.xml_path:
                xp = resolve_storage_path(n.xml_path, kind="downloads")
                if xp and xp.is_file():
                    arc = f"xml/{sub}/{base_stem}.xml"
                    if arc not in seen_names:
                        zf.write(xp, arcname=arc)
                        seen_names.add(arc)
                        xml_count += 1
            if n.pdf_path:
                pp = resolve_storage_path(n.pdf_path, kind="downloads")
                if pp and pp.is_file():
                    arc = f"pdf/{sub}/{base_stem}.pdf"
                    if arc not in seen_names:
                        zf.write(pp, arcname=arc)
                        seen_names.add(arc)
                        pdf_count += 1

        # 4. Resumo legível em TXT para o contador
        empresa_nome = (target_client.razao_social or target_client.cnpj) if target_client else "Todas as Empresas"
        resumo_txt = (
            f"PACOTE MENSAL DO CONTADOR — NFSe Manager Pro\n"
            f"============================================\n"
            f"Empresa: {empresa_nome}\n"
            f"Competencia: {comp_alvo}\n"
            f"Notas emitidas ativas: {resumo['qtd_emitidas_ativas']} (Bruto: R$ {resumo['total_emitidas_bruto']:,.2f} | Liquido: R$ {resumo['total_emitidas_liquido']:,.2f})\n"
            f"Notas recebidas ativas: {resumo['qtd_recebidas_ativas']} (Total: R$ {resumo['total_recebidas']:,.2f})\n"
            f"Canceladas/Substituidas: {resumo['qtd_canceladas_substituidas']}\n"
            f"Total ISSQN: R$ {resumo['total_iss']:,.2f}\n"
            f"Total IBS:   R$ {resumo['total_ibs']:,.2f}\n"
            f"Total CBS:   R$ {resumo['total_cbs']:,.2f}\n"
            f"Arquivos anexados: {xml_count} XML(s) e {pdf_count} PDF(s) + conferencia_{comp_alvo}.pdf/.csv\n"
        )
        zf.writestr("resumo_contador.txt", resumo_txt.encode("utf-8"))

    resumo["xml_count"] = xml_count
    resumo["pdf_count"] = pdf_count
    cnpj_slug = re.sub(r"[^0-9A-Z]", "", target_client.cnpj.upper()) if target_client and target_client.cnpj else "geral"
    filename = f"pacote_contador_{cnpj_slug}_{comp_alvo}.zip"
    return buf.getvalue(), filename, resumo, target_client


@router.get("/accountant-package")
def download_accountant_package(
    competencia: Optional[str] = Query(None, description="Competência YYYY-MM (padrão: mês atual)"),
    client_id: Optional[int] = Query(None, description="ID da empresa prestadora"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Baixa o Pacote Mensal do Contador em 1 clique (.zip com XMLs, PDFs e Conferência)."""
    zip_bytes, filename, _, _ = _build_accountant_package_zip(db, current_user, competencia, client_id)
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/accountant-package/email")
def email_accountant_package(
    req: AccountantPackageEmailRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Gera o Pacote Mensal do Contador (.zip) e envia diretamente para o e-mail do contador via SMTP."""
    dest = req.destinatario.strip()
    if "@" not in dest or "\r" in dest or "\n" in dest:
        raise HTTPException(status_code=400, detail="Endereço de e-mail do contador inválido.")

    zip_bytes, filename, resumo, target_client = _build_accountant_package_zip(
        db, current_user, req.competencia, req.client_id
    )
    smtp_cfg = EmailService.obter_config_smtp(target_client, db=db)
    if not smtp_cfg:
        raise HTTPException(
            status_code=400,
            detail="SMTP não configurado. Configure o e-mail na empresa (Clientes) ou em Sistema > SMTP Padrão.",
        )

    empresa_nome = (target_client.razao_social or target_client.cnpj) if target_client else "Escritório"
    msg = EmailMessage()
    msg["Subject"] = f"Pacote Fiscal NFS-e — {empresa_nome} ({resumo['competencia']})"
    msg["From"] = smtp_cfg["from_addr"]
    msg["To"] = dest
    extra_msg = f"\n\nObservação:\n{req.mensagem_opcional.strip()}" if (req.mensagem_opcional or "").strip() else ""
    msg.set_content(
        f"Olá,\n\nSegue em anexo o Pacote Mensal de NFS-e referente à competência {resumo['competencia']} "
        f"de {empresa_nome}.\n\n"
        f"- Notas emitidas ativas: {resumo['qtd_emitidas_ativas']} (R$ {resumo['total_emitidas_bruto']:,.2f})\n"
        f"- Notas recebidas ativas: {resumo['qtd_recebidas_ativas']} (R$ {resumo['total_recebidas']:,.2f})\n"
        f"- Arquivos anexados no ZIP: {resumo['xml_count']} XML(s), {resumo['pdf_count']} PDF(s) + Conferência PDF/CSV."
        f"{extra_msg}\n\nEnviado via NFSe Manager Pro."
    )
    msg.add_attachment(zip_bytes, maintype="application", subtype="zip", filename=filename)

    try:
        EmailService._dispatch_smtp(smtp_cfg, msg)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Falha ao enviar Pacote do Contador por e-mail: {exc}") from exc

    return {
        "sucesso": True,
        "destinatario": dest,
        "filename": filename,
        "resumo": resumo,
    }


@router.get("/apuracao-split")
def get_apuracao_split_payment(
    competencia: Optional[str] = Query(None, description="Competência YYYY-MM (padrão: mês atual)"),
    client_id: Optional[int] = Query(None, description="ID da empresa (opcional; se omitido consolida empresas permitidas)"),
    aliquota_cbs: float = Query(8.80, ge=0.0, le=30.0, description="Alíquota de referência CBS (%) para 2027+"),
    aliquota_ibs: float = Query(17.70, ge=0.0, le=30.0, description="Alíquota de referência IBS (%) para 2029–2033+"),
    faturamento_simulado: Optional[float] = Query(None, ge=0.0, description="Faturamento mensal opcional para simulação livre"),
    compras_simuladas: Optional[float] = Query(None, ge=0.0, description="Serviços/compras tomados opcionais para simulação livre"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retorna Apuração Assistida IBS/CBS (Débitos × Créditos) e Simulador de Fluxo de Caixa Split Payment (2026–2033+)."""
    comp_alvo = (competencia or datetime.datetime.now(datetime.UTC).strftime("%Y-%m")).strip()
    if not re.match(r"^\d{4}-\d{2}$", comp_alvo):
        raise HTTPException(status_code=400, detail="Competência inválida. Informe no formato YYYY-MM (ex: 2026-12).")

    if client_id is not None:
        assert_client_access(db, current_user, client_id)

    allowed_ids = get_allowed_client_ids(db, current_user)
    return calcular_apuracao_e_split_payment(
        db=db,
        allowed_client_ids=allowed_ids,
        competencia=comp_alvo,
        client_id=client_id,
        aliquota_cbs_ref=aliquota_cbs,
        aliquota_ibs_ref=aliquota_ibs,
        faturamento_simulado=faturamento_simulado,
        compras_simuladas=compras_simuladas,
    )

"""Serviço determinístico de Tesouraria & Recebíveis (Pré-Split Payment — LC 214/2025).

Gerencia títulos a receber vinculados às NFS-e (ou avulsos/parcelados até 60x), baixas totais e
parciais, adiantamentos de tomadores, tratamento automático de cancelamento de NFS-e e
pré-conciliação via extrato bancário OFX ou CSV.
"""

from __future__ import annotations

import csv
import datetime
from decimal import Decimal, ROUND_HALF_EVEN
import io
import re
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import CustomerAdvance, Invoice, ReceivableTitle, TreasuryEvent


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    try:
        return Decimal(str(val))
    except Exception:
        return Decimal("0")


def _r2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def _add_months(iso_date: str, months: int) -> str:
    dt = datetime.date.fromisoformat(iso_date[:10])
    total_m = (dt.year * 12 + (dt.month - 1)) + months
    ny = total_m // 12
    nm = (total_m % 12) + 1
    # Ajusta dia para meses mais curtos (ex.: 31 -> 28/30)
    for d in (dt.day, 30, 29, 28):
        try:
            return datetime.date(ny, nm, d).isoformat()
        except ValueError:
            continue
    return datetime.date(ny, nm, 28).isoformat()


def _refresh_overdue_status(title: ReceivableTitle, today_iso: Optional[str] = None) -> None:
    if title.status in {"aberto", "parcial"}:
        ref = today_iso or datetime.date.today().isoformat()
        if title.data_vencimento and title.data_vencimento < ref and float(title.valor_em_aberto or 0) > 0:
            title.status = "vencido"


def serialize_title(t: ReceivableTitle, today_iso: Optional[str] = None) -> Dict[str, Any]:
    ref = today_iso or datetime.date.today().isoformat()
    effective_status = t.status
    if effective_status in {"aberto", "parcial"} and t.data_vencimento and t.data_vencimento < ref and float(t.valor_em_aberto or 0) > 0:
        effective_status = "vencido"
    return {
        "id": t.id,
        "client_id": t.client_id,
        "invoice_id": t.invoice_id,
        "customer_id": t.customer_id,
        "descricao": t.descricao,
        "tomador_nome": t.tomador_nome or "-",
        "tomador_documento": t.tomador_documento or "",
        "meio_pagamento": t.meio_pagamento or "pix",
        "data_emissao": t.data_emissao,
        "data_vencimento": t.data_vencimento,
        "data_liquidacao": t.data_liquidacao,
        "parcela_numero": t.parcela_numero,
        "parcela_total": t.parcela_total,
        "valor_bruto": round(float(t.valor_bruto or 0.0), 2),
        "valor_retencoes": round(float(t.valor_retencoes or 0.0), 2),
        "valor_split_ibscbs": round(float(t.valor_split_ibscbs or 0.0), 2),
        "valor_recebido": round(float(t.valor_recebido or 0.0), 2),
        "valor_em_aberto": round(float(t.valor_em_aberto or 0.0), 2),
        "status": effective_status,
        "conciliado_extrato": bool(t.conciliado_extrato),
        "referencia_extrato": t.referencia_extrato,
        "observacoes": t.observacoes,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


def criar_titulos_recebiveis(
    db: Session,
    *,
    client_id: int,
    descricao: str,
    valor_bruto: float,
    data_vencimento: str,
    tomador_nome: Optional[str] = None,
    tomador_documento: Optional[str] = None,
    invoice_id: Optional[int] = None,
    customer_id: Optional[int] = None,
    meio_pagamento: str = "pix",
    valor_retencoes: float = 0.0,
    valor_split_ibscbs: float = 0.0,
    valor_entrada_recebido: float = 0.0,
    parcelas: int = 1,
    observacoes: Optional[str] = None,
    ator_username: Optional[str] = None,
) -> List[ReceivableTitle]:
    """Cria 1 ou N (até 60) títulos a receber, opcionalmente vinculados a uma NFS-e e com entrada já recebida."""
    n_parcelas = max(1, min(60, int(parcelas or 1)))
    try:
        datetime.date.fromisoformat(data_vencimento[:10])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Data de vencimento inválida. Use YYYY-MM-DD.") from exc

    v_bruto_total = _r2(_dec(valor_bruto))
    if v_bruto_total <= Decimal("0"):
        raise HTTPException(status_code=400, detail="Valor bruto do título deve ser maior que zero.")

    v_ret_total = max(Decimal("0"), _r2(_dec(valor_retencoes)))
    v_split_total = max(Decimal("0"), _r2(_dec(valor_split_ibscbs)))
    v_entrada = max(Decimal("0"), _r2(_dec(valor_entrada_recebido)))

    # Se vinculado a uma NFS-e, preenche dados faltantes automaticamente
    if invoice_id is not None:
        inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.client_id == client_id).first()
        if not inv:
            raise HTTPException(status_code=404, detail="Nota fiscal não encontrada para esta empresa.")
        if not tomador_nome:
            tomador_nome = inv.tomador_nome
        if v_split_total == Decimal("0"):
            v_split_total = _r2(_dec(inv.valor_ibs) + _dec(inv.valor_cbs))

    today_iso = datetime.date.today().isoformat()
    created: List[ReceivableTitle] = []

    # Divide valor bruto entre parcelas ajustando centavos na última
    base_parcela = _r2(v_bruto_total / Decimal(n_parcelas))
    ret_parcela = _r2(v_ret_total / Decimal(n_parcelas))
    split_parcela = _r2(v_split_total / Decimal(n_parcelas))
    acum_bruto = Decimal("0")

    for idx in range(1, n_parcelas + 1):
        if idx < n_parcelas:
            p_bruto = base_parcela
            acum_bruto += p_bruto
        else:
            p_bruto = _r2(v_bruto_total - acum_bruto)

        p_liq_esperado = max(Decimal("0"), _r2(p_bruto - ret_parcela - split_parcela))
        p_recebido = Decimal("0")
        if idx == 1 and v_entrada > Decimal("0"):
            p_recebido = min(v_entrada, p_liq_esperado)
        p_aberto = max(Decimal("0"), _r2(p_liq_esperado - p_recebido))

        if p_aberto == Decimal("0"):
            st = "liquidado"
            dt_liq = today_iso
        elif p_recebido > Decimal("0"):
            st = "parcial"
            dt_liq = None
        else:
            st = "aberto"
            dt_liq = None

        venc = _add_months(data_vencimento[:10], idx - 1)
        desc_item = f"{descricao.strip()} ({idx}/{n_parcelas})" if n_parcelas > 1 else descricao.strip()

        title = ReceivableTitle(
            client_id=client_id,
            invoice_id=invoice_id,
            customer_id=customer_id,
            descricao=desc_item[:240],
            tomador_nome=(tomador_nome or "").strip()[:200] or None,
            tomador_documento=re.sub(r"[^0-9A-Za-z]", "", str(tomador_documento or "")).upper()[:20] or None,
            meio_pagamento=(meio_pagamento or "pix").strip().lower()[:32],
            data_emissao=today_iso,
            data_vencimento=venc,
            data_liquidacao=dt_liq,
            parcela_numero=idx,
            parcela_total=n_parcelas,
            valor_bruto=float(p_bruto),
            valor_retencoes=float(ret_parcela),
            valor_split_ibscbs=float(split_parcela),
            valor_recebido=float(p_recebido),
            valor_em_aberto=float(p_aberto),
            status=st,
            observacoes=(observacoes or "").strip()[:500] or None,
        )
        _refresh_overdue_status(title, today_iso)
        db.add(title)
        db.flush()

        db.add(
            TreasuryEvent(
                title_id=title.id,
                tipo="criacao",
                valor=float(p_bruto),
                meio_pagamento=title.meio_pagamento,
                ator_username=ator_username,
                detalhes=f"Título criado (parcela {idx}/{n_parcelas}, líquido esperado R$ {p_liq_esperado:.2f}).",
            )
        )
        if p_recebido > Decimal("0"):
            db.add(
                TreasuryEvent(
                    title_id=title.id,
                    tipo="baixa" if p_aberto == Decimal("0") else "baixa_parcial",
                    valor=float(p_recebido),
                    meio_pagamento=title.meio_pagamento,
                    ator_username=ator_username,
                    detalhes="Entrada registrada no lançamento do título.",
                )
            )
        created.append(title)

    db.commit()
    for t in created:
        db.refresh(t)
    return created


def registrar_baixa_titulo(
    db: Session,
    *,
    title: ReceivableTitle,
    valor_pago: float,
    meio_pagamento: Optional[str] = None,
    data_liquidacao: Optional[str] = None,
    usar_adiantamento_id: Optional[int] = None,
    ator_username: Optional[str] = None,
    origem_extrato_ref: Optional[str] = None,
) -> ReceivableTitle:
    """Registra baixa total ou parcial em um título, opcionalmente consumindo um adiantamento do tomador."""
    if title.status in {"liquidado", "estornado"}:
        raise HTTPException(status_code=400, detail=f"Título #{title.id} já está '{title.status}'.")

    aberto = _r2(_dec(title.valor_em_aberto))
    if aberto <= Decimal("0"):
        raise HTTPException(status_code=400, detail="Título não possui saldo em aberto.")

    v_pago = _r2(_dec(valor_pago))
    if v_pago <= Decimal("0"):
        raise HTTPException(status_code=400, detail="Informe um valor de baixa maior que zero.")

    dt_liq = (data_liquidacao or datetime.date.today().isoformat())[:10]
    meio = (meio_pagamento or title.meio_pagamento or "pix").strip().lower()[:32]

    # Se usar adiantamento do tomador, valida e abate saldo disponível
    detalhes = f"Baixa via {meio.upper()}"
    if usar_adiantamento_id is not None:
        adv = (
            db.query(CustomerAdvance)
            .filter(
                CustomerAdvance.id == usar_adiantamento_id,
                CustomerAdvance.client_id == title.client_id,
                CustomerAdvance.status == "disponivel",
            )
            .first()
        )
        if not adv:
            raise HTTPException(status_code=404, detail="Adiantamento do tomador não encontrado ou indisponível.")
        disp = _r2(_dec(adv.valor_disponivel))
        consumo = min(v_pago, disp, aberto)
        if consumo <= Decimal("0"):
            raise HTTPException(status_code=400, detail="Adiantamento sem saldo disponível.")
        v_pago = consumo
        novo_disp = _r2(disp - consumo)
        adv.valor_disponivel = float(novo_disp)
        if novo_disp == Decimal("0"):
            adv.status = "consumido"
        db.add(adv)
        detalhes = f"Baixa usando adiantamento #{adv.id} ({adv.tomador_nome})"

    efetivo = min(v_pago, aberto)
    novo_recebido = _r2(_dec(title.valor_recebido) + efetivo)
    novo_aberto = max(Decimal("0"), _r2(aberto - efetivo))

    title.valor_recebido = float(novo_recebido)
    title.valor_em_aberto = float(novo_aberto)
    title.meio_pagamento = meio
    if origem_extrato_ref:
        title.conciliado_extrato = 1
        title.referencia_extrato = origem_extrato_ref[:120]

    if novo_aberto == Decimal("0"):
        title.status = "liquidado"
        title.data_liquidacao = dt_liq
        tipo_ev = "conciliacao_extrato" if origem_extrato_ref else "baixa"
    else:
        title.status = "parcial"
        tipo_ev = "conciliacao_extrato" if origem_extrato_ref else "baixa_parcial"

    db.add(title)
    db.add(
        TreasuryEvent(
            title_id=title.id,
            tipo=tipo_ev,
            valor=float(efetivo),
            meio_pagamento=meio,
            ator_username=ator_username,
            detalhes=detalhes + (f" · Ref: {origem_extrato_ref}" if origem_extrato_ref else ""),
        )
    )
    db.commit()
    db.refresh(title)
    return title


def tratar_cancelamento_nota_tesouraria(
    db: Session,
    invoice_id: int,
    ator_username: Optional[str] = None,
) -> int:
    """Ao cancelar uma NFS-e, move títulos com valores recebidos para 'pendencia_cancelamento' e estorna abertos."""
    titles = (
        db.query(ReceivableTitle)
        .filter(
            ReceivableTitle.invoice_id == invoice_id,
            ReceivableTitle.status.notin_(["estornado", "pendencia_cancelamento"]),
        )
        .all()
    )
    affected = 0
    for t in titles:
        if float(t.valor_recebido or 0.0) > 0:
            t.status = "pendencia_cancelamento"
            ev_tipo = "pendencia_cancelamento"
            ev_msg = f"NFS-e #{invoice_id} cancelada com R$ {float(t.valor_recebido):.2f} já recebido — aguardando decisão."
        else:
            t.status = "estornado"
            t.valor_em_aberto = 0.0
            ev_tipo = "pendencia_cancelamento"
            ev_msg = f"NFS-e #{invoice_id} cancelada sem baixa prévia — título estornado automaticamente."
        db.add(t)
        db.add(
            TreasuryEvent(
                title_id=t.id,
                tipo=ev_tipo,
                valor=float(t.valor_recebido or 0.0),
                ator_username=ator_username,
                detalhes=ev_msg,
            )
        )
        affected += 1
    if affected:
        db.commit()
    return affected


def resolver_pendencia_cancelamento(
    db: Session,
    *,
    title: ReceivableTitle,
    acao: str,
    ator_username: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve título em 'pendencia_cancelamento' convertendo em adiantamento do tomador ou marcando devolução."""
    if title.status != "pendencia_cancelamento":
        raise HTTPException(status_code=400, detail="Apenas títulos em 'pendencia_cancelamento' podem ser resolvidos.")

    acao_norm = (acao or "").strip().lower()
    valor_rec = _r2(_dec(title.valor_recebido))
    advance_id = None

    if acao_norm == "converter_adiantamento":
        adv = CustomerAdvance(
            client_id=title.client_id,
            tomador_nome=title.tomador_nome or "Tomador",
            tomador_documento=title.tomador_documento,
            origem_title_id=title.id,
            valor_original=float(valor_rec),
            valor_disponivel=float(valor_rec),
            status="disponivel",
            observacoes=f"Convertido da pendência do título #{title.id} (NFS-e cancelada).",
        )
        db.add(adv)
        db.flush()
        advance_id = adv.id
        title.status = "estornado"
        title.valor_em_aberto = 0.0
        msg = f"Valor R$ {valor_rec:.2f} convertido no Adiantamento #{adv.id}."
    elif acao_norm == "devolver":
        title.status = "estornado"
        title.valor_em_aberto = 0.0
        msg = f"Valor R$ {valor_rec:.2f} marcado como devolvido ao tomador."
    else:
        raise HTTPException(status_code=400, detail="Ação inválida. Use 'converter_adiantamento' ou 'devolver'.")

    db.add(title)
    db.add(
        TreasuryEvent(
            title_id=title.id,
            tipo="resolucao_pendencia",
            valor=float(valor_rec),
            ator_username=ator_username,
            detalhes=msg,
        )
    )
    db.commit()
    db.refresh(title)
    return {"title": serialize_title(title), "advance_id": advance_id, "message": msg}


def _parse_extrato_transacoes(filename: str, content_bytes: bytes) -> List[Dict[str, Any]]:
    """Extrai lançamentos de crédito (valor > 0) de arquivos OFX ou CSV bancários."""
    text = content_bytes.decode("utf-8", errors="ignore")
    lower_name = (filename or "").lower()
    txs: List[Dict[str, Any]] = []

    if lower_name.endswith(".ofx") or "<STMTTRN>" in text.upper():
        blocks = re.findall(r"<STMTTRN>(.*?)</STMTTRN>", text, flags=re.S | re.I)
        if not blocks:
            blocks = re.split(r"<STMTTRN>", text, flags=re.I)[1:]
        for idx, blk in enumerate(blocks, 1):
            m_amt = re.search(r"<TRNAMT>\s*([+-]?\d+(?:[.,]\d+)?)", blk, flags=re.I)
            if not m_amt:
                continue
            amt = _r2(_dec(m_amt.group(1).replace(",", ".")))
            if amt <= Decimal("0"):
                continue
            m_dt = re.search(r"<DTPOSTED>\s*(\d{8})", blk, flags=re.I)
            dt_iso = (
                f"{m_dt.group(1)[:4]}-{m_dt.group(1)[4:6]}-{m_dt.group(1)[6:8]}"
                if m_dt
                else datetime.date.today().isoformat()
            )
            m_fit = re.search(r"<FITID>\s*([^\r\n<]+)", blk, flags=re.I)
            m_memo = re.search(r"<(?:MEMO|NAME)>\s*([^\r\n<]+)", blk, flags=re.I)
            txs.append(
                {
                    "ref": (m_fit.group(1).strip() if m_fit else f"OFX-{idx}"),
                    "data": dt_iso,
                    "valor": amt,
                    "descricao": (m_memo.group(1).strip() if m_memo else "Crédito OFX"),
                }
            )
        return txs

    # Fallback CSV (delimitador ; ou ,)
    sample = text[:2048]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    for idx, row in enumerate(reader, 1):
        norm = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        raw_val = norm.get("valor") or norm.get("amount") or norm.get("credito") or ""
        if not raw_val:
            continue
        cleaned = raw_val.replace("R$", "").replace(" ", "")
        if "," in cleaned and "." in cleaned:
            cleaned = cleaned.replace(".", "").replace(",", ".")
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")
        amt = _r2(_dec(cleaned))
        if amt <= Decimal("0"):
            continue
        raw_dt = norm.get("data") or norm.get("date") or ""
        m_br = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", raw_dt)
        if m_br:
            dt_iso = f"{m_br.group(3)}-{m_br.group(2)}-{m_br.group(1)}"
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", raw_dt):
            dt_iso = raw_dt
        else:
            dt_iso = datetime.date.today().isoformat()
        txs.append(
            {
                "ref": norm.get("id") or norm.get("fitid") or f"CSV-{idx}",
                "data": dt_iso,
                "valor": amt,
                "descricao": norm.get("descricao") or norm.get("historico") or norm.get("memo") or "Crédito CSV",
            }
        )
    return txs


def conciliar_extrato_bancario(
    db: Session,
    *,
    client_id: int,
    filename: str,
    content_bytes: bytes,
    ator_username: Optional[str] = None,
) -> Dict[str, Any]:
    """Cruza créditos de extrato OFX/CSV com títulos em aberto da empresa e efetua baixa automática."""
    txs = _parse_extrato_transacoes(filename, content_bytes)
    if not txs:
        raise HTTPException(status_code=400, detail="Nenhum lançamento de crédito positivo encontrado no extrato OFX/CSV.")

    abertos = (
        db.query(ReceivableTitle)
        .filter(
            ReceivableTitle.client_id == client_id,
            ReceivableTitle.status.in_(["aberto", "parcial", "vencido"]),
        )
        .order_by(ReceivableTitle.data_vencimento.asc())
        .all()
    )

    conciliados: List[Dict[str, Any]] = []
    nao_encontrados: List[Dict[str, Any]] = []
    used_ids = set()

    for tx in txs:
        match: Optional[ReceivableTitle] = None
        for t in abertos:
            if t.id in used_ids:
                continue
            diff = abs(_r2(_dec(t.valor_em_aberto)) - tx["valor"])
            if diff <= Decimal("0.02"):
                match = t
                break
        if match:
            used_ids.add(match.id)
            registrar_baixa_titulo(
                db,
                title=match,
                valor_pago=float(match.valor_em_aberto),
                meio_pagamento=match.meio_pagamento,
                data_liquidacao=tx["data"],
                ator_username=ator_username,
                origem_extrato_ref=tx["ref"],
            )
            conciliados.append(
                {
                    "title_id": match.id,
                    "descricao": match.descricao,
                    "valor": float(tx["valor"]),
                    "data": tx["data"],
                    "ref": tx["ref"],
                }
            )
        else:
            nao_encontrados.append(
                {
                    "ref": tx["ref"],
                    "data": tx["data"],
                    "valor": float(tx["valor"]),
                    "descricao": tx["descricao"],
                }
            )

    return {
        "total_lancamentos_credito": len(txs),
        "total_conciliados": len(conciliados),
        "total_nao_encontrados": len(nao_encontrados),
        "conciliados": conciliados,
        "nao_encontrados": nao_encontrados[:50],
    }


def resumo_tesouraria(
    db: Session,
    allowed_client_ids: Optional[List[int]],
    client_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Calcula KPIs consolidados de Tesouraria & Recebíveis (A Receber, Vencido, Recebido no Mês, Adiantamentos, Pendências)."""
    q_t = db.query(ReceivableTitle)
    q_a = db.query(CustomerAdvance).filter(CustomerAdvance.status == "disponivel")

    if client_id is not None:
        q_t = q_t.filter(ReceivableTitle.client_id == client_id)
        q_a = q_a.filter(CustomerAdvance.client_id == client_id)
    elif allowed_client_ids is not None:
        if not allowed_client_ids:
            return {
                "a_receber": 0.0,
                "vencido": 0.0,
                "recebido_mes": 0.0,
                "adiantamentos_disponiveis": 0.0,
                "pendencias_cancelamento_qtd": 0,
                "pendencias_cancelamento_valor": 0.0,
                "total_titulos": 0,
                "total_conciliados": 0,
            }
        q_t = q_t.filter(ReceivableTitle.client_id.in_(allowed_client_ids))
        q_a = q_a.filter(CustomerAdvance.client_id.in_(allowed_client_ids))

    titles = q_t.all()
    advances = q_a.all()

    today_iso = datetime.date.today().isoformat()
    cur_ym = today_iso[:7]

    a_receber = Decimal("0")
    vencido = Decimal("0")
    recebido_mes = Decimal("0")
    pend_qtd = 0
    pend_val = Decimal("0")
    conciliados = 0

    for t in titles:
        st = t.status
        aberto = _r2(_dec(t.valor_em_aberto))
        rec = _r2(_dec(t.valor_recebido))
        if t.conciliado_extrato:
            conciliados += 1
        if st in {"aberto", "parcial", "vencido"} and aberto > Decimal("0"):
            a_receber += aberto
            if t.data_vencimento and t.data_vencimento < today_iso:
                vencido += aberto
        if st == "pendencia_cancelamento":
            pend_qtd += 1
            pend_val += rec
        if rec > Decimal("0") and ((t.data_liquidacao or "").startswith(cur_ym) or (t.data_emissao or "").startswith(cur_ym)):
            if st in {"liquidado", "parcial"}:
                recebido_mes += rec

    adv_total = sum((_r2(_dec(a.valor_disponivel)) for a in advances), Decimal("0"))

    return {
        "a_receber": float(_r2(a_receber)),
        "vencido": float(_r2(vencido)),
        "recebido_mes": float(_r2(recebido_mes)),
        "adiantamentos_disponiveis": float(_r2(adv_total)),
        "pendencias_cancelamento_qtd": pend_qtd,
        "pendencias_cancelamento_valor": float(_r2(pend_val)),
        "total_titulos": len(titles),
        "total_conciliados": conciliados,
    }

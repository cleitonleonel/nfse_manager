"""Serviço determinístico de Apuração Assistida IBS/CBS e Simulação de Split Payment (LC 214/2025).

Consolida notas fiscais emitidas (débitos) e recebidas (créditos elegíveis) por competência
e projeta o impacto de retenção no fluxo de caixa (Split Payment Simplificado vs. Inteligente)
ao longo do cronograma oficial de transição da Reforma Tributária (2026–2033+).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_EVEN
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models import Client, Invoice


# CSTs de IBS/CBS que não geram direito a crédito na LC 214/2025 (isenção, imunidade, suspensão, diferimento/monofásico)
_CSTS_NAO_CREDITAVEIS = {
    "400": "CST 400 — Isenção (sem direito a crédito)",
    "410": "CST 410 — Imunidade / Não incidência (sem direito a crédito)",
    "510": "CST 510 — Diferimento (crédito condicionado ao recolhimento)",
    "550": "CST 550 — Suspensão (sem destaque efetivo)",
    "620": "CST 620 — Tributação monofásica (sem crédito nesta etapa)",
}

_STATUS_INATIVOS = {"cancelada", "substituida", "erro"}


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    try:
        return Decimal(str(val))
    except Exception:
        return Decimal("0")


def _r2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def _r4(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)


def _nota_competencia(inv: Invoice) -> str:
    raw = getattr(inv, "data_competencia", None) or getattr(inv, "data_emissao", None)
    if raw is None:
        return ""
    if hasattr(raw, "strftime"):
        return raw.strftime("%Y-%m")
    s = str(raw).strip()
    if len(s) >= 7 and s[4] == "-":
        return s[:7]
    if len(s) >= 10 and s[2] == "/" and s[5] == "/":
        return f"{s[6:10]}-{s[3:5]}"
    return ""


def _fmt_data_emissao(raw: Any) -> str:
    if raw is None:
        return "-"
    if hasattr(raw, "strftime"):
        return raw.strftime("%d/%m/%Y")
    return str(raw)


def _avaliar_credito_nota_recebida(inv: Invoice) -> Tuple[bool, str]:
    """Avalia se uma nota fiscal recebida (tomada) é elegível a crédito de IBS/CBS."""
    status = (inv.status or "").strip().lower()
    if status in _STATUS_INATIVOS:
        return False, f"Nota com status '{status}' não gera crédito"

    ibs = _dec(inv.valor_ibs)
    cbs = _dec(inv.valor_cbs)
    cst = (inv.cst_ibscbs or "").strip()

    if cst in _CSTS_NAO_CREDITAVEIS:
        return False, _CSTS_NAO_CREDITAVEIS[cst]

    if ibs + cbs <= Decimal("0"):
        return (
            False,
            "Sem destaque de IBS/CBS no documento (MEI, Simples por dentro ou anterior à RTC)",
        )

    return (
        True,
        "Elegível ao crédito potencial (sujeito à extinção/pagamento do tributo — LC 214/2025)",
    )


def calcular_apuracao_e_split_payment(
    db: Session,
    allowed_client_ids: Optional[List[int]],
    competencia: Optional[str] = None,
    client_id: Optional[int] = None,
    aliquota_cbs_ref: float = 8.80,
    aliquota_ibs_ref: float = 17.70,
    faturamento_simulado: Optional[float] = None,
    compras_simuladas: Optional[float] = None,
) -> Dict[str, Any]:
    """Calcula a Apuração Assistida IBS/CBS (Débitos × Créditos) e a Simulação de Split Payment."""
    comp = (competencia or datetime.now().strftime("%Y-%m")).strip()
    p_cbs_ref = max(Decimal("0"), min(Decimal("30"), _dec(aliquota_cbs_ref)))
    p_ibs_ref = max(Decimal("0"), min(Decimal("30"), _dec(aliquota_ibs_ref)))

    # Informações de regime do cliente selecionado (quando filtrado por 1 empresa)
    client_regime_info: Dict[str, Any] = {
        "client_id": client_id,
        "razao_social": None,
        "regime_tributario": None,
        "aviso_regime": None,
    }
    if client_id is not None:
        cli = db.query(Client).filter(Client.id == client_id).first()
        if cli:
            reg = (cli.regime_tributario or "normal").strip().lower()
            client_regime_info["razao_social"] = cli.razao_social or cli.cnpj
            client_regime_info["regime_tributario"] = reg
            if reg == "mei":
                client_regime_info["aviso_regime"] = (
                    "Empresa enquadrada como MEI: dispensada de destaque e recolhimento de IBS/CBS "
                    "na emissão (LC 214/2025). A projeção de Split Payment abaixo serve apenas como "
                    "referência em caso de desenquadramento para o Regime Regular."
                )
            elif reg == "simples":
                client_regime_info["aviso_regime"] = (
                    "Empresa no Simples Nacional: pode recolher IBS/CBS por dentro no DAS (sem Split "
                    "Payment direto, mas transferindo crédito reduzido ao tomador) ou optar pelo regime "
                    "regular por fora para transferir crédito integral em operações B2B."
                )
            else:
                client_regime_info["aviso_regime"] = (
                    "Regime Regular (Lucro Presumido / Real): sujeito integralmente à apuração não "
                    "cumulativa de IBS/CBS e ao Split Payment a partir de 2027."
                )

    q = db.query(Invoice)
    if client_id is not None:
        q = q.filter(Invoice.client_id == client_id)
    elif allowed_client_ids is not None:
        if not allowed_client_ids:
            invoices: List[Invoice] = []
        else:
            q = q.filter(Invoice.client_id.in_(allowed_client_ids))
            invoices = q.all()
    if client_id is not None or allowed_client_ids is None:
        invoices = q.all()

    notas_comp = [n for n in invoices if _nota_competencia(n) == comp]

    emitidas_ativas = 0
    emitidas_canceladas = 0
    receita_emitidas = Decimal("0")
    iss_emitidas = Decimal("0")
    deb_ibs = Decimal("0")
    deb_cbs = Decimal("0")

    recebidas_ativas = 0
    recebidas_canceladas = 0
    recebidas_elegiveis = 0
    recebidas_nao_elegiveis = 0
    total_recebidas_valor = Decimal("0")
    total_recebidas_elegiveis_valor = Decimal("0")
    cred_ibs = Decimal("0")
    cred_cbs = Decimal("0")
    auditoria_recebidas: List[Dict[str, Any]] = []

    for inv in notas_comp:
        tipo = (inv.tipo or "emitidas").strip().lower()
        status = (inv.status or "").strip().lower()
        is_inativa = status in _STATUS_INATIVOS
        v_bruto = _dec(inv.valor)
        v_iss = _dec(inv.valor_iss)
        v_ibs = _dec(inv.valor_ibs)
        v_cbs = _dec(inv.valor_cbs)

        if tipo == "recebidas":
            if is_inativa:
                recebidas_canceladas += 1
                continue
            recebidas_ativas += 1
            total_recebidas_valor += v_bruto
            elegivel, motivo = _avaliar_credito_nota_recebida(inv)
            if elegivel:
                recebidas_elegiveis += 1
                total_recebidas_elegiveis_valor += v_bruto
                cred_ibs += v_ibs
                cred_cbs += v_cbs
            else:
                recebidas_nao_elegiveis += 1

            if len(auditoria_recebidas) < 50:
                auditoria_recebidas.append(
                    {
                        "id": inv.id,
                        "numero": inv.numero or "-",
                        "data_emissao": _fmt_data_emissao(inv.data_emissao),
                        "emitente_ou_tomador": inv.tomador_nome or "-",
                        "valor": float(_r2(v_bruto)),
                        "cst_ibscbs": inv.cst_ibscbs or "-",
                        "valor_ibs": float(_r2(v_ibs)),
                        "valor_cbs": float(_r2(v_cbs)),
                        "elegivel_credito": elegivel,
                        "motivo_credito": motivo,
                    }
                )
        else:
            if is_inativa:
                emitidas_canceladas += 1
                continue
            emitidas_ativas += 1
            receita_emitidas += v_bruto
            iss_emitidas += v_iss
            deb_ibs += v_ibs
            deb_cbs += v_cbs

    deb_ibs = _r2(deb_ibs)
    deb_cbs = _r2(deb_cbs)
    deb_total = _r2(deb_ibs + deb_cbs)

    cred_ibs = _r2(cred_ibs)
    cred_cbs = _r2(cred_cbs)
    cred_total = _r2(cred_ibs + cred_cbs)

    saldo_ibs = _r2(deb_ibs - cred_ibs)
    saldo_cbs = _r2(deb_cbs - cred_cbs)
    saldo_total = _r2(deb_total - cred_total)

    if saldo_total > Decimal("0"):
        situacao = "a_recolher"
    elif saldo_total < Decimal("0"):
        situacao = "saldo_credor"
    else:
        situacao = "zerado"

    # Base para simulação de Split Payment: usa faturamento real da competência ou override manual
    usando_base_simulada = faturamento_simulado is not None or compras_simuladas is not None
    fat_base = max(Decimal("0"), _r2(_dec(faturamento_simulado))) if faturamento_simulado is not None else _r2(receita_emitidas)
    comp_base = (
        max(Decimal("0"), _r2(_dec(compras_simuladas)))
        if compras_simuladas is not None
        else _r2(total_recebidas_valor)
    )

    # Fix: para o marco 2027-2028, ibs_fator é "teste" (0,10%) — tratamos aqui de forma limpa
    cenarios = _simular_marcos_split_payment_corrigido(fat_base, comp_base, p_cbs_ref, p_ibs_ref)

    return {
        "competencia": comp,
        "client_regime_info": client_regime_info,
        "apuracao": {
            "emitidas_ativas": emitidas_ativas,
            "emitidas_canceladas": emitidas_canceladas,
            "receita_bruta_emitidas": float(_r2(receita_emitidas)),
            "iss_emitidas": float(_r2(iss_emitidas)),
            "debito_ibs": float(deb_ibs),
            "debito_cbs": float(deb_cbs),
            "debito_total": float(deb_total),
            "recebidas_ativas": recebidas_ativas,
            "recebidas_canceladas": recebidas_canceladas,
            "recebidas_elegiveis": recebidas_elegiveis,
            "recebidas_nao_elegiveis": recebidas_nao_elegiveis,
            "valor_total_recebidas": float(_r2(total_recebidas_valor)),
            "valor_recebidas_elegiveis": float(_r2(total_recebidas_elegiveis_valor)),
            "credito_ibs": float(cred_ibs),
            "credito_cbs": float(cred_cbs),
            "credito_total": float(cred_total),
            "saldo_ibs": float(saldo_ibs),
            "saldo_cbs": float(saldo_cbs),
            "saldo_total": float(saldo_total),
            "situacao": situacao,
        },
        "auditoria_recebidas": auditoria_recebidas,
        "simulacao_split_payment": {
            "faturamento_base": float(fat_base),
            "compras_creditaveis_base": float(comp_base),
            "usando_base_simulada": usando_base_simulada,
            "aliquota_cbs_referencia": float(_r2(p_cbs_ref)),
            "aliquota_ibs_referencia": float(_r2(p_ibs_ref)),
            "aliquota_total_referencia": float(_r2(p_cbs_ref + p_ibs_ref)),
            "cenarios": cenarios,
        },
        "notas_metodologicas": [
            "Apuração Assistida baseada na LC 214/2025 (arts. 31–35): cruza IBS/CBS destacados em NFS-e emitidas ativas (débitos) com NFS-e recebidas elegíveis (créditos potenciais).",
            "Em 2026 (ano-teste), as alíquotas de 0,90% (CBS) e 0,10% (IBS) têm caráter informativo/compensável e não geram retenção financeira no Split Payment.",
            "Split Simplificado retém a alíquota cheia no ato da liquidação; Split Inteligente abate automaticamente créditos disponíveis de serviços/insumos tomados.",
            "Na LC 214/2025, o aproveitamento definitivo do crédito de IBS/CBS pelo tomador condiciona-se à efetiva extinção (pagamento) do tributo.",
        ],
    }


def _simular_marcos_split_payment_corrigido(
    faturamento_base: Decimal,
    compras_creditaveis_base: Decimal,
    aliquota_cbs_ref: Decimal,
    aliquota_ibs_ref: Decimal,
) -> List[Dict[str, Any]]:
    """Projeta a retenção de caixa do Split Payment Simplificado vs. Inteligente (2026–2033+)."""
    marcos: List[Tuple[str, str, Decimal, Decimal, bool]] = [
        ("2026", "Ano-teste informativo (sem retenção de caixa)", Decimal("0.90"), Decimal("0.10"), False),
        ("2027–2028", "CBS plena + IBS teste (0,10%) — fim de PIS/COFINS", aliquota_cbs_ref, Decimal("0.10"), True),
        ("2029", "Transição 10% IBS + CBS plena", aliquota_cbs_ref, _r4(aliquota_ibs_ref * Decimal("0.10")), True),
        ("2030", "Transição 20% IBS + CBS plena", aliquota_cbs_ref, _r4(aliquota_ibs_ref * Decimal("0.20")), True),
        ("2031", "Transição 30% IBS + CBS plena", aliquota_cbs_ref, _r4(aliquota_ibs_ref * Decimal("0.30")), True),
        ("2032", "Transição 40% IBS + CBS plena", aliquota_cbs_ref, _r4(aliquota_ibs_ref * Decimal("0.40")), True),
        ("2033+", "Regime pleno (100% IBS + CBS) — fim do ISS", aliquota_cbs_ref, aliquota_ibs_ref, True),
    ]

    cenarios: List[Dict[str, Any]] = []
    cem = Decimal("100")

    for periodo, descricao, p_cbs, p_ibs, retencao_efetiva in marcos:
        p_total = _r4(p_cbs + p_ibs)
        cbs_deb = _r2(faturamento_base * p_cbs / cem)
        ibs_deb = _r2(faturamento_base * p_ibs / cem)
        total_deb = _r2(cbs_deb + ibs_deb)

        if not retencao_efetiva:
            ret_simpl = Decimal("0.00")
            cred_est = Decimal("0.00")
            ret_intel = Decimal("0.00")
        else:
            ret_simpl = total_deb
            cred_est = _r2(compras_creditaveis_base * p_total / cem)
            ret_intel = max(Decimal("0.00"), _r2(ret_simpl - cred_est))

        caixa_simpl = max(Decimal("0.00"), _r2(faturamento_base - ret_simpl))
        caixa_intel = max(Decimal("0.00"), _r2(faturamento_base - ret_intel))
        economia_intel = max(Decimal("0.00"), _r2(ret_simpl - ret_intel))
        pct_ret_simpl = _r2((ret_simpl / faturamento_base) * cem) if faturamento_base > 0 else Decimal("0.00")
        pct_ret_intel = _r2((ret_intel / faturamento_base) * cem) if faturamento_base > 0 else Decimal("0.00")

        cenarios.append(
            {
                "periodo": periodo,
                "descricao": descricao,
                "retencao_efetiva": retencao_efetiva,
                "aliquota_cbs": float(_r2(p_cbs)),
                "aliquota_ibs": float(_r2(p_ibs)),
                "aliquota_total": float(_r2(p_total)),
                "debito_informativo_ou_efetivo": float(total_deb),
                "retencao_simplificada": float(ret_simpl),
                "caixa_liquido_simplificado": float(caixa_simpl),
                "percentual_retido_simplificado": float(pct_ret_simpl),
                "credito_estimado": float(cred_est),
                "retencao_inteligente": float(ret_intel),
                "caixa_liquido_inteligente": float(caixa_intel),
                "percentual_retido_inteligente": float(pct_ret_intel),
                "economia_caixa_inteligente": float(economia_intel),
                "impacto_anual_simplificado": float(_r2(ret_simpl * Decimal("12"))),
                "impacto_anual_inteligente": float(_r2(ret_intel * Decimal("12"))),
            }
        )

    return cenarios

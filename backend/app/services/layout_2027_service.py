"""Motor Dual-Layout v1.01 / v1.02 (NT 009 v1.02) e Regras do Cronograma 2027 (Ato Conjunto RFB/CGIBS nº 7/2026).

Fornece:
1. Resolução da versão do leiaute DPS/NFS-e ('1.01' | '1.02' | 'auto') por ambiente e competência.
2. Auditoria normativa pré-transmissão para os marcos de 01/01/2027 e 01/03/2027
   (plataformas digitais, subitens LC 116 1.03, 1.05, 1.09, 16.01, bens imateriais,
   locação/condomínios e Simples Nacional gTribSN).
3. Verificação cadastral preventiva de tomadores (situação cadastral irregular via OpenCNPJ/BrasilAPI).
"""

from __future__ import annotations

import datetime
import re
from typing import Any, Dict, List, Optional


LAYOUT_VERSIONS_ALLOWED = {"1.01", "1.02", "auto"}

# Subitens da LC 116/2003 com marco específico em 01/03/2027 (Ato Conjunto RFB/CGIBS nº 7/2026)
_SUBITENS_MARCO_MARCO_2027: Dict[str, str] = {
    "0103": "LC 116 1.03 — Processamento, armazenamento ou hospedagem de dados, textos, imagens, vídeos, páginas eletrônicas e sistemas (Cloud/Data Center)",
    "0105": "LC 116 1.05 — Licenciamento ou cessão de direito de uso de programas de computação (Software / SaaS)",
    "0109": "LC 116 1.09 — Disponibilização de conteúdo de áudio, vídeo, imagem e texto em páginas eletrônicas (Streaming / Plataformas Digitais)",
    "1601": "LC 116 16.01 — Serviços de transporte coletivo municipal rodoviário, metroviário, ferroviário e aquaviário de passageiros",
}

_SITUACOES_IRREGULARES = {"BAIXADA", "INAPTA", "SUSPENSA", "NULA"}


def normalize_layout_policy(val: Optional[str]) -> str:
    raw = (val or "auto").strip().lower()
    if raw in ("", "auto"):
        return "auto"
    if raw in ("1.01", "v1.01"):
        return "1.01"
    if raw in ("1.02", "v1.02"):
        return "1.02"
    raise ValueError(f"Versão de leiaute inválida: '{val}'. Use '1.01', '1.02' ou 'auto'.")


def resolve_layout_version(policy_value: Optional[str], data_competencia: Optional[str] = None) -> str:
    """Resolve efetivamente '1.01' ou '1.02' considerando a política do ambiente e a competência."""
    pol = normalize_layout_policy(policy_value)
    if pol in ("1.01", "1.02"):
        return pol
    comp = (data_competencia or datetime.date.today().isoformat()).strip()[:10]
    if comp >= "2027-01-01":
        return "1.02"
    return "1.01"


def _extract_lc116_prefix4(c_trib_nac: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(c_trib_nac or ""))
    return digits[:4] if len(digits) >= 4 else ""


def avaliar_conformidade_2027(
    *,
    data_competencia: Optional[str] = None,
    ambiente: str = "homologacao",
    layout_policy: str = "auto",
    regime_tributario: str = "normal",
    c_trib_nac: Optional[str] = None,
    c_nbs: Optional[str] = None,
    cst_ibscbs: Optional[str] = None,
    c_class_trib: Optional[str] = None,
    c_ind_op: Optional[str] = None,
    apurar_ibscbs_simples: bool = False,
    tem_imovel: bool = False,
    eh_plataforma_digital: bool = False,
    eh_bem_imaterial: bool = False,
    tomador_situacao_cadastral: Optional[str] = None,
) -> Dict[str, Any]:
    """Avalia conformidade pré-transmissão com NT 009 v1.02 e marcos de Jan/Mar 2027."""
    comp = (data_competencia or datetime.date.today().isoformat()).strip()[:10]
    regime = (regime_tributario or "normal").strip().lower()
    layout_efetivo = resolve_layout_version(layout_policy, comp)
    prefix4 = _extract_lc116_prefix4(c_trib_nac)

    checklist: List[Dict[str, str]] = []
    alertas: List[str] = []
    bloqueios: List[str] = []

    # 1. Identificação do Marco Normativo
    subitem_mar27_desc = _SUBITENS_MARCO_MARCO_2027.get(prefix4)
    eh_atividade_marco_2027 = bool(subitem_mar27_desc or eh_plataforma_digital or eh_bem_imaterial)

    if comp < "2027-01-01":
        marco = "fase_teste_2026"
        marco_desc = "2026 — Fase educativa/teste (CBS 0,90% + IBS 0,10% informativos; NT 009 v1.02 em preparação)."
    elif eh_atividade_marco_2027:
        if comp < "2027-03-01":
            marco = "pre_marco_marco_2027"
            marco_desc = (
                "Jan–Fev/2027 — Atividade enquadrada no marco de 01/03/2027 (Ato Conjunto RFB/CGIBS nº 7/2026). "
                "Recomendado já validar campos IBS/CBS em Homologação."
            )
        else:
            marco = "marco_marco_2027"
            marco_desc = (
                "A partir de 01/03/2027 — Obrigatoriedade plena para plataformas digitais, subitens LC 116 "
                "1.03/1.05/1.09/16.01 e bens imateriais (Ato Conjunto RFB/CGIBS nº 7/2026)."
            )
    else:
        marco = "marco_janeiro_2027"
        marco_desc = "A partir de 01/01/2027 — Obrigatoriedade geral de preenchimento IBS/CBS (NT 009 v1.02 / LC 214/2025)."

    checklist.append({"item": "Leiaute Efetivo", "status": "ok", "detalhe": f"Versão DPS/NFS-e v{layout_efetivo} (política: {layout_policy})"})

    if subitem_mar27_desc:
        checklist.append({"item": "Atividade Marco Março/2027", "status": "warning", "detalhe": subitem_mar27_desc})
        alertas.append(f"Serviço enquadrado no cronograma específico de 01/03/2027: {subitem_mar27_desc}.")
    elif eh_plataforma_digital or eh_bem_imaterial:
        checklist.append(
            {
                "item": "Atividade Marco Março/2027",
                "status": "warning",
                "detalhe": "Operação marcada como plataforma digital ou bem imaterial (Ato Conjunto RFB/CGIBS nº 7/2026).",
            }
        )

    # 2. Regras por Regime Tributário (NT 009 v1.02 + NT 2026.005)
    if regime == "mei":
        checklist.append(
            {
                "item": "Regime MEI (LC 214/2025)",
                "status": "ok",
                "detalhe": "MEI dispensado de destaque/recolhimento de IBS/CBS na NFS-e.",
            }
        )
    elif regime == "simples":
        if apurar_ibscbs_simples:
            checklist.append(
                {
                    "item": "Simples Nacional (Opção por Fora)",
                    "status": "ok",
                    "detalhe": "Apuração IBS/CBS por fora habilitada — exige CST, cClassTrib e cIndOp completos.",
                }
            )
        else:
            checklist.append(
                {
                    "item": "Simples Nacional (NT 009 v1.02 — gTribSN)",
                    "status": "ok",
                    "detalhe": "Recolhimento por dentro no DAS: tags gerais (vIBSTot/vCBS) dispensadas na NT 009 v1.02; uso de gTribSN quando aplicável.",
                }
            )
    else:
        # Regime Regular (Lucro Presumido / Real)
        exige_ibscbs = comp >= "2027-01-01" and (not eh_atividade_marco_2027 or comp >= "2027-03-01")
        faltantes = []
        if not (cst_ibscbs or "").strip():
            faltantes.append("CST")
        if not (c_class_trib or "").strip():
            faltantes.append("cClassTrib")
        if not (c_ind_op or "").strip():
            faltantes.append("cIndOp")
        if faltantes:
            msg = f"Campos obrigatórios IBS/CBS ausentes para Regime Regular em {comp}: {', '.join(faltantes)}."
            if exige_ibscbs:
                bloqueios.append(msg)
                checklist.append({"item": "Campos IBS/CBS", "status": "blocker", "detalhe": msg})
            else:
                alertas.append(msg)
                checklist.append({"item": "Campos IBS/CBS", "status": "warning", "detalhe": msg})
        else:
            checklist.append(
                {
                    "item": "Campos IBS/CBS",
                    "status": "ok",
                    "detalhe": f"CST={cst_ibscbs} · cClassTrib={c_class_trib} · cIndOp={c_ind_op} preenchidos.",
                }
            )

        if comp >= "2027-01-01" and layout_efetivo == "1.01":
            msg_l = "Ambiente ainda configurado para leiaute v1.01 em competência 2027+. Recomenda-se migrar para v1.02 (NT 009)."
            alertas.append(msg_l)
            checklist.append({"item": "Versão do Leiaute", "status": "warning", "detalhe": msg_l})

    # 3. Locação / Bens Imóveis (NT 009 v1.02)
    if tem_imovel:
        checklist.append(
            {
                "item": "Bens Imóveis / Locação (NT 009 v1.02)",
                "status": "ok",
                "detalhe": "Grupo <imovel> + redutor social LC 214/2025 ativos. Conferir CIB/inscrição imobiliária.",
            }
        )

    # 4. Auditoria Cadastral Preventiva do Tomador (endurecimento 2027 — OpenCNPJ + BrasilAPI)
    sit = (tomador_situacao_cadastral or "").strip().upper()
    if sit in _SITUACOES_IRREGULARES:
        msg_cad = f"Tomador com situação cadastral '{sit}' na Receita Federal — alto risco de rejeição na validação cruzada 2027."
        bloqueios.append(msg_cad)
        checklist.append({"item": "Situação Cadastral Tomador (RFB)", "status": "blocker", "detalhe": msg_cad})
    elif sit == "ATIVA":
        checklist.append({"item": "Situação Cadastral Tomador (RFB)", "status": "ok", "detalhe": "CNPJ do tomador ATIVO na Receita Federal."})

    # 5. NBS (recomendado para correlação Anexo VIII em 2027+)
    if comp >= "2027-01-01" and regime == "normal" and not (c_nbs or "").strip():
        msg_nbs = "Código NBS não informado (recomendado para cruzamento Anexo VIII × cClassTrib em 2027+)."
        alertas.append(msg_nbs)
        checklist.append({"item": "Código NBS", "status": "warning", "detalhe": msg_nbs})

    return {
        "conforme": len(bloqueios) == 0,
        "ambiente": ambiente,
        "data_competencia": comp,
        "layout_efetivo": layout_efetivo,
        "layout_recomendado": "1.02" if comp >= "2027-01-01" else "1.01",
        "enquadramento_marco_2027": marco,
        "marco_descricao": marco_desc,
        "bloqueios": bloqueios,
        "alertas": alertas,
        "checklist_pre_transmissao": checklist,
    }

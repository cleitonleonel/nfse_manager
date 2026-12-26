"""Camada de Serviço ADN / Sefin Nacional do nfse_manager.

Consome o pacote `pynfse.adn` do projeto `pynfse`
para executar toda a regra fiscal, catálogos (CST, cClassTrib, cTribNac, LC 116, Anexo VIII, cIndOp),
cálculo tributário (NT 1.101 / LC 214/2025), construção de XML (DPS v1.01 e Eventos e101101/e105102),
validação XSD v1.01, assinatura XML-DSig A1 e comunicação mTLS com o ADN, mantendo neste módulo
apenas a orquestração com o banco de dados local (`Client` e `Invoice`) e persistência de arquivos.
"""

from __future__ import annotations

import base64
import datetime
import json
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import false as sa_false, func, or_, update
from sqlalchemy.orm import Session

from app.core.config import (
    get_catalogs_dir,
    get_downloads_dir,
    resolve_storage_path,
    to_storage_relative_path,
)
from app.core.security import parse_xml_safe, read_pfx_bytes
from app.models import Client, Customer, Invoice, ServiceItem, User
from app.schemas import (
    CancelarNfseRequest,
    EmitirDpsLoteRequest,
    EmitirDpsRequest,
    EnviarEmailNfseRequest,
    ReenviarFilaRequest,
    SimplesNacionalTaxRequest,
    SincronizarCofreAdnRequest,
    SubstituirNfseRequest,
    TaxCalculationRequest,
    TaxValidationRequest,
)
from app.services.email_service import EmailService
from pynfse.adn import (
    AdnNfseClient,
    DpsSigner,
    XsdValidator,
    atualizar_catalogos_oficiais,
    buscar_correlacoes_anexo_viii,
    build_dps_xml,
    build_evento_cancelamento_xml,
    build_evento_substituicao_xml,
    calcular_ibscbs_simples_nacional,
    calcular_tributacao,
    clean_digits,
    formatar_id_dps,
    get_catalogs_dir as get_pynfse_catalogs_dir,
    listar_atividades_simples,
    listar_cclasstrib,
    listar_cst,
    listar_favoritos,
    listar_indop,
    listar_nbs,
    listar_servicos_ctribnac,
    listar_subitens_lc116,
    obter_catalogo_simples_nacional,
    obter_cclasstrib,
    obter_metadados_catalogos,
    obter_nbs,
    obter_servico_ctribnac,
    set_catalogs_dir,
    validar_combinacao_nbs,
    validar_regras_ibscbs,
    verificar_atualizacao_oficial,
)


DOWNLOADS_DIR = get_downloads_dir()


def _clean_alnum(val: Optional[Any]) -> str:
    """Remove caracteres não alfanuméricos em maiúsculas (CNPJ alfanumérico / Chave v1.02 NT 009)."""
    if val is None:
        return ""
    return re.sub(r"[^0-9A-Z]", "", str(val).upper())


class AdnService:
    """Serviço unificado do nfse_manager que integra o banco local ao pacote `pynfse.adn`."""

    _DPS_LOCKS: Dict[int, threading.Lock] = {}
    _DPS_LOCKS_GUARD = threading.Lock()

    @classmethod
    def _get_dps_lock(cls, client_id: int) -> threading.Lock:
        with cls._DPS_LOCKS_GUARD:
            if client_id not in cls._DPS_LOCKS:
                cls._DPS_LOCKS[client_id] = threading.Lock()
            return cls._DPS_LOCKS[client_id]

    @classmethod
    def reservar_proximo_numero_dps(
        cls,
        db: Session,
        client_id: Optional[int],
        serie_dps: Optional[str] = None,
        numero_informado: Optional[int] = None,
        codigo_municipio: Optional[str] = None,
        documento_prestador: Optional[str] = None,
    ) -> Tuple[str, int, str]:
        """Reserva atomicamente o próximo número da DPS para o prestador e retorna `(serie, numero, id_dps)`."""
        if not client_id:
            serie = (serie_dps or "900").strip() or "900"
            numero = int(numero_informado or 1)
            id_dps = (
                formatar_id_dps(codigo_municipio or "3201308", documento_prestador or "", serie, numero)
                if documento_prestador
                else ""
            )
            return serie, numero, id_dps

        dialect = db.bind.dialect.name if db.bind is not None else ""
        lock = cls._get_dps_lock(int(client_id))
        with lock:
            if dialect == "postgresql":
                client_row = db.query(Client).filter(Client.id == client_id).with_for_update().first()
            else:
                client_row = db.query(Client).filter(Client.id == client_id).first()

            if not client_row:
                raise HTTPException(status_code=404, detail=f"Cliente ID {client_id} não encontrado.")

            serie = (serie_dps or client_row.serie_dps_padrao or "900").strip() or "900"
            if numero_informado is not None:
                numero = int(numero_informado)
                if (client_row.ultimo_numero_dps or 0) < numero:
                    client_row.ultimo_numero_dps = numero
                    db.add(client_row)
                db.commit()
            elif dialect == "sqlite":
                db.execute(
                    update(Client)
                    .where(Client.id == client_id)
                    .values(ultimo_numero_dps=func.coalesce(Client.ultimo_numero_dps, 0) + 1)
                )
                db.commit()
                db.refresh(client_row)
                numero = int(client_row.ultimo_numero_dps or 1)
            else:
                numero = int(client_row.ultimo_numero_dps or 0) + 1
                client_row.ultimo_numero_dps = numero
                db.add(client_row)
                db.commit()
                db.refresh(client_row)

            cod_mun = codigo_municipio or client_row.codigo_municipio or "3201308"
            doc_prest = documento_prestador or client_row.cnpj or ""
            id_dps = formatar_id_dps(cod_mun, doc_prest, serie, numero)
            return serie, numero, id_dps

    # ==========================================================================
    # 1. Catálogos Fiscais (delegados ao pynfse.adn)
    # ==========================================================================

    @classmethod
    def _ensure_catalogs_dir(cls) -> Path:
        target = get_catalogs_dir()
        try:
            current = get_pynfse_catalogs_dir()
            if current.resolve() != target.resolve():
                set_catalogs_dir(target, reload=True)
        except Exception:
            set_catalogs_dir(target, reload=True)
        return target

    @classmethod
    def listar_cst(cls, apenas_nfse: bool = False):
        cls._ensure_catalogs_dir()
        return listar_cst(apenas_nfse=apenas_nfse)

    @classmethod
    def listar_cclasstrib(
        cls,
        cst: Optional[str] = None,
        apenas_nfse: bool = False,
        apenas_anexo_viii: bool = False,
        q: Optional[str] = None,
        data_competencia: Optional[str] = None,
    ):
        cls._ensure_catalogs_dir()
        return listar_cclasstrib(
            cst=cst,
            apenas_nfse=apenas_nfse,
            apenas_anexo_viii=apenas_anexo_viii,
            q=q,
            data_competencia=data_competencia,
        )

    @classmethod
    def obter_cclasstrib(cls, codigo: str, data_competencia: Optional[str] = None):
        cls._ensure_catalogs_dir()
        return obter_cclasstrib(codigo, data_competencia=data_competencia)

    @classmethod
    def listar_servicos(
        cls,
        item_lc116: Optional[str] = None,
        q: Optional[str] = None,
        limite: int = 400,
    ):
        cls._ensure_catalogs_dir()
        return listar_servicos_ctribnac(item_lc116=item_lc116, q=q, limite=limite)

    @classmethod
    def obter_servico(cls, c_trib_nac: str):
        cls._ensure_catalogs_dir()
        return obter_servico_ctribnac(c_trib_nac)

    @classmethod
    def listar_lc116(cls):
        cls._ensure_catalogs_dir()
        return listar_subitens_lc116()

    @classmethod
    def buscar_correlacoes(
        cls,
        q: Optional[str] = None,
        item_lc116: Optional[str] = None,
        c_trib_nac: Optional[str] = None,
        c_nbs: Optional[str] = None,
        c_class_trib: Optional[str] = None,
        indop: Optional[str] = None,
        limite: int = 100,
        data_competencia: Optional[str] = None,
    ):
        cls._ensure_catalogs_dir()
        return buscar_correlacoes_anexo_viii(
            q=q,
            item_lc116=item_lc116,
            c_trib_nac=c_trib_nac,
            c_nbs=c_nbs,
            c_class_trib=c_class_trib,
            indop=indop,
            limite=limite,
            data_competencia=data_competencia,
        )

    @classmethod
    def listar_indop(cls, data_competencia: Optional[str] = None):
        cls._ensure_catalogs_dir()
        return listar_indop(data_competencia=data_competencia)

    @classmethod
    def listar_atividades_simples(
        cls,
        apenas_nfse: bool = False,
        data_competencia: Optional[str] = None,
    ):
        cls._ensure_catalogs_dir()
        return listar_atividades_simples(apenas_nfse=apenas_nfse, data_competencia=data_competencia)

    @classmethod
    def obter_catalogo_simples_nacional(cls) -> Dict[str, Any]:
        cls._ensure_catalogs_dir()
        return obter_catalogo_simples_nacional()

    @classmethod
    def listar_nbs(
        cls,
        q: Optional[str] = None,
        item_lc116: Optional[str] = None,
        apenas_anexo_viii: bool = False,
        limite: int = 1000,
    ):
        cls._ensure_catalogs_dir()
        return listar_nbs(
            q=q,
            item_lc116=item_lc116,
            apenas_anexo_viii=apenas_anexo_viii,
            limite=limite,
        )

    @classmethod
    def obter_nbs(cls, c_nbs: str):
        cls._ensure_catalogs_dir()
        return obter_nbs(c_nbs)

    @classmethod
    def validar_combinacao_nbs(
        cls,
        c_nbs: str,
        c_class_trib: str,
        c_ind_op: str,
        data_competencia: Optional[str] = None,
    ) -> Dict[str, Any]:
        cls._ensure_catalogs_dir()
        return validar_combinacao_nbs(c_nbs, c_class_trib, c_ind_op, data_competencia=data_competencia)

    @classmethod
    def obter_status_catalogos(cls, check_remote: bool = False) -> Dict[str, Any]:
        target_dir = cls._ensure_catalogs_dir()
        meta = dict(obter_metadados_catalogos())
        meta["catalogs_dir_configurado"] = str(target_dir)
        if check_remote:
            try:
                meta["remoto"] = verificar_atualizacao_oficial()
            except Exception as exc:
                meta["remoto"] = {"erro": str(exc), "precisa_atualizar": False}
        return meta

    @classmethod
    def sincronizar_catalogos_oficiais(
        cls,
        force: bool = False,
        validar_calculadora: bool = False,
    ) -> Dict[str, Any]:
        target_dir = cls._ensure_catalogs_dir()
        return atualizar_catalogos_oficiais(
            destino_dir=target_dir,
            force=force,
            validar_calculadora=validar_calculadora,
        )

    @staticmethod
    def _combo_vigente(item: Dict[str, Any], data_competencia: Optional[str]) -> bool:
        if not data_competencia:
            return not item.get("dth_fim_vig")
        limpo = str(data_competencia).strip()
        if "/" in limpo and len(limpo) >= 10:
            p = limpo[:10].split("/")
            if len(p) == 3 and len(p[2]) == 4:
                limpo = f"{p[2]}-{p[1].zfill(2)}-{p[0].zfill(2)}"
        data_iso = limpo[:10] if len(limpo) >= 10 else ""
        if not data_iso:
            return True
        ini = str(item.get("dth_ini_vig") or "")[:10]
        fim = str(item.get("dth_fim_vig") or "")[:10]
        if ini and data_iso < ini:
            return False
        if fim and data_iso > fim:
            return False
        return True

    @classmethod
    def listar_combinacoes_por_nbs(
        cls,
        c_nbs: str,
        c_trib_nac: Optional[str] = None,
        data_competencia: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Retorna opções compatíveis de cClassTrib e cIndOp para a NBS (merge Anexo VIII × Calculadora RFB + vigência)."""
        cls._ensure_catalogs_dir()
        nbs_clean = clean_digits(c_nbs or "").zfill(9) if clean_digits(c_nbs or "") else ""
        ctrib_clean = clean_digits(c_trib_nac or "").zfill(6) if clean_digits(c_trib_nac or "") else None

        correlacoes = (
            buscar_correlacoes_anexo_viii(
                c_nbs=nbs_clean,
                c_trib_nac=ctrib_clean,
                data_competencia=data_competencia,
                limite=500,
            )
            if nbs_clean
            else []
        )
        if not correlacoes and nbs_clean and ctrib_clean:
            correlacoes = buscar_correlacoes_anexo_viii(
                c_nbs=nbs_clean,
                data_competencia=data_competencia,
                limite=500,
            )

        nbs_info = obter_nbs(nbs_clean) if nbs_clean else None
        indop_lookup = {
            str(i.get("cIndOp") or "").zfill(6): i.get("local_incidencia") or ""
            for i in listar_indop(data_competencia=data_competencia)
        }

        cclasstrib_map: Dict[str, Dict[str, Any]] = {}
        cindop_map: Dict[str, Dict[str, Any]] = {}
        combinacoes_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}

        def _register_combo(
            ct: str,
            indop: str,
            cst: str,
            fonte: str,
            *,
            c_trib: Optional[str] = None,
            nome_ct: str = "",
            local_ind: str = "",
            dth_ini_vig: Optional[str] = None,
            dth_fim_vig: Optional[str] = None,
        ) -> None:
            if ct and ct not in cclasstrib_map:
                meta = obter_cclasstrib(ct, data_competencia=data_competencia) or obter_cclasstrib(ct) or {}
                cclasstrib_map[ct] = {
                    "codigo": ct,
                    "cst": cst or str(meta.get("cst") or ct[:3]).zfill(3),
                    "nome": nome_ct or meta.get("nome") or f"Classificação {ct}",
                    "nome_reduzido": meta.get("nome_reduzido") or nome_ct or "",
                    "perc_red_ibs": meta.get("perc_red_ibs", 0.0),
                    "perc_red_cbs": meta.get("perc_red_cbs", 0.0),
                }
            if indop and indop not in cindop_map:
                cindop_map[indop] = {
                    "cIndOp": indop,
                    "local_incidencia": local_ind or indop_lookup.get(indop) or "Local de incidência padrão",
                }
            pair = (ct, indop)
            existing = combinacoes_by_pair.get(pair)
            if existing:
                if existing.get("fonte") != fonte and "ambos" not in str(existing.get("fonte")):
                    existing["fonte"] = "ambos"
                return
            combinacoes_by_pair[pair] = {
                "cTribNac": c_trib,
                "cNBS": nbs_clean,
                "cClassTrib": ct,
                "cst": cst or str(ct[:3]).zfill(3),
                "indop": indop,
                "nome_cClassTrib": nome_ct or cclasstrib_map.get(ct, {}).get("nome") or "",
                "local_incidencia_ibs": local_ind or indop_lookup.get(indop) or "",
                "dth_ini_vig": dth_ini_vig,
                "dth_fim_vig": dth_fim_vig,
                "fonte": fonte,
            }

        for corr in correlacoes:
            ct = str(corr.get("cClassTrib") or "").strip().zfill(6)
            indop = str(corr.get("indop") or corr.get("cIndOp") or "").strip().zfill(6)
            cst = str(corr.get("cst") or "").strip().zfill(3) if corr.get("cst") else ""
            if ct and indop:
                _register_combo(
                    ct,
                    indop,
                    cst,
                    str(corr.get("fonte") or "anexo_viii"),
                    c_trib=corr.get("cTribNac"),
                    nome_ct=corr.get("nome_cClassTrib") or "",
                    local_ind=corr.get("local_incidencia_ibs") or corr.get("local_incidencia") or "",
                    dth_ini_vig=corr.get("dth_ini_vig"),
                    dth_fim_vig=corr.get("dth_fim_vig"),
                )

        # Merge com as combinações da Calculadora RFB (nbs_tabela.json), respeitando vigência
        if nbs_info:
            raw_nbs_combos = nbs_info.get("combinacoes") or []
            filtered_nbs_combos = [c for c in raw_nbs_combos if cls._combo_vigente(c, data_competencia)]
            if not filtered_nbs_combos and not data_competencia:
                filtered_nbs_combos = raw_nbs_combos
            for item in filtered_nbs_combos:
                ct = str(item.get("cClassTrib") or "").strip().zfill(6)
                indop = str(item.get("cIndOp") or item.get("indop") or "").strip().zfill(6)
                cst = str(item.get("cst") or "").strip().zfill(3) if item.get("cst") else ""
                if ct and indop:
                    _register_combo(
                        ct,
                        indop,
                        cst,
                        str(item.get("fonte") or nbs_info.get("fonte") or "regra_geral"),
                        c_trib=ctrib_clean,
                        dth_ini_vig=item.get("dth_ini_vig"),
                        dth_fim_vig=item.get("dth_fim_vig"),
                    )

        combinacoes = list(combinacoes_by_pair.values())
        no_anexo_viii = bool(nbs_info.get("no_anexo_viii")) if nbs_info else len(correlacoes) > 0
        return {
            "c_nbs": nbs_clean,
            "c_trib_nac": ctrib_clean,
            "data_competencia": data_competencia,
            "descricao_nbs": nbs_info.get("descricao") if nbs_info else "",
            "no_anexo_viii": no_anexo_viii,
            "regra_geral": bool(nbs_info and not no_anexo_viii),
            "fonte": nbs_info.get("fonte") if nbs_info else ("anexo_viii" if correlacoes else ""),
            "possui_correlacoes": len(combinacoes) > 0,
            "cclasstrib_compativeis": list(cclasstrib_map.values()),
            "cindop_compativeis": list(cindop_map.values()),
            "combinacoes": combinacoes,
        }

    @classmethod
    def listar_favoritos(cls):
        cls._ensure_catalogs_dir()
        return listar_favoritos()

    # ==========================================================================
    # 2. Motor Tributário IBS/CBS + ISSQN + Federais (delegado ao pynfse.adn)
    # ==========================================================================

    @staticmethod
    def calcular_tributos(req: TaxCalculationRequest) -> Dict[str, Any]:
        return calcular_tributacao(
            valor_servicos=req.valor_servicos,
            regime_prestador=req.regime_prestador,
            cClassTrib=req.cClassTrib,
            cst=req.cst,
            cIndOp=req.cIndOp,
            cTribNac=req.cTribNac,
            cNBS=req.cNBS,
            data_competencia=req.data_competencia,
            ano_competencia=req.ano_competencia,
            desconto_incondicionado=req.desconto_incondicionado,
            desconto_condicionado=req.desconto_condicionado,
            deducao_reducao_iss=req.deducao_reducao_iss,
            reembolso_repasse_ressarcimento=req.reembolso_repasse_ressarcimento,
            deducao_reducao_ibscbs=req.deducao_reducao_ibscbs,
            aliquota_iss_informada=req.aliquota_iss,
            iss_retido=req.iss_retido,
            tp_ret_issqn=req.tp_ret_issqn,
            trib_issqn=req.trib_issqn,
            tp_bm=req.tp_bm,
            reter_federais=req.reter_federais,
            cst_pis_cofins=req.cst_pis_cofins,
            p_aliq_pis=req.p_aliq_pis,
            p_aliq_cofins=req.p_aliq_cofins,
            v_pis_informado=req.v_pis_informado,
            v_cofins_informado=req.v_cofins_informado,
            tp_ret_pis_cofins=req.tp_ret_pis_cofins,
            v_irrf_informado=req.v_irrf_informado,
            v_csll_informado=req.v_csll_informado,
            v_inss_informado=req.v_inss_informado,
            p_ibs_uf=req.p_ibs_uf,
            p_ibs_mun=req.p_ibs_mun,
            p_cbs=req.p_cbs,
            p_red_aliq_uf=req.p_red_aliq_uf,
            p_red_aliq_mun=req.p_red_aliq_mun,
            p_red_aliq_cbs=req.p_red_aliq_cbs,
            tp_ente_gov=req.tp_ente_gov,
            p_redutor_gov=req.p_redutor_gov,
            p_dif_uf=req.p_dif_uf,
            p_dif_mun=req.p_dif_mun,
            p_dif_cbs=req.p_dif_cbs,
            c_cred_pres=req.c_cred_pres,
            p_cred_pres_ibs=req.p_cred_pres_ibs,
            p_cred_pres_cbs=req.p_cred_pres_cbs,
            cst_reg=req.cst_reg,
            c_class_trib_reg=req.c_class_trib_reg,
            p_aliq_reg_ibs_uf=req.p_aliq_reg_ibs_uf,
            p_aliq_reg_ibs_mun=req.p_aliq_reg_ibs_mun,
            p_aliq_reg_cbs=req.p_aliq_reg_cbs,
            ind_doacao=req.ind_doacao,
            v_ibs_est_cred=req.v_ibs_est_cred,
            v_cbs_est_cred=req.v_cbs_est_cred,
            apurar_ibscbs_simples=req.apurar_ibscbs_simples,
            p_tot_trib_sn=req.p_tot_trib_sn,
            op_simp_nac=req.op_simp_nac,
            reg_ap_ibscbs_sn=req.reg_ap_ibscbs_sn,
            reg_ap_trib_sn=req.reg_ap_trib_sn,
            c_ativ_sn=req.c_ativ_sn,
            fator_r=req.fator_r,
            p_ibs_sn=req.p_ibs_sn,
            p_cbs_sn=req.p_cbs_sn,
            impedimento_sublimite=req.impedimento_sublimite,
        )

    @staticmethod
    def calcular_simples_nacional(req: SimplesNacionalTaxRequest) -> Dict[str, Any]:
        return calcular_ibscbs_simples_nacional(
            base_receita_bruta_sn=req.base_receita_bruta_sn,
            c_class_trib=req.cClassTrib,
            op_simp_nac=req.op_simp_nac,
            reg_ap_ibscbs_sn=req.reg_ap_ibscbs_sn,
            p_ibs_sn=req.p_ibs_sn,
            p_cbs_sn=req.p_cbs_sn,
            c_ativ_sn=req.c_ativ_sn,
            fator_r=req.fator_r,
            tp_ente_gov=req.tp_ente_gov,
            data_competencia=req.data_competencia,
            ano_competencia=req.ano_competencia,
            impedimento_sublimite=req.impedimento_sublimite,
            reg_ap_trib_sn=req.reg_ap_trib_sn,
            trib_issqn=req.trib_issqn,
            tp_bm=req.tp_bm,
            tp_ret_issqn=req.tp_ret_issqn,
        )

    @staticmethod
    def validar_ibscbs(req: TaxValidationRequest) -> Dict[str, Any]:
        res = validar_regras_ibscbs(
            c_class_trib=req.cClassTrib,
            cst=req.cst,
            c_ind_op=req.cIndOp,
            c_trib_nac=req.cTribNac,
            c_nbs=req.cNBS,
            tp_oper=req.tpOper,
            tp_ente_gov=req.tpEnteGov,
            p_redutor_gov=req.pRedutorGov,
            ind_dest=req.indDest,
            tem_destinatario=req.temDestinatario,
            tem_imovel=req.temImovel,
            tem_ref_nfse=req.temRefNFSe,
            cst_reg=req.cstReg,
            c_class_trib_reg=req.cClassTribReg,
            p_dif_uf=req.pDifUF,
            p_dif_mun=req.pDifMun,
            p_dif_cbs=req.pDifCBS,
            ind_doacao=req.indDoacao,
            v_ibs_est_cred=req.vIBSEstCred,
            v_cbs_est_cred=req.vCBSEstCred,
            data_competencia=req.data_competencia,
            regime_prestador=req.regime_prestador,
            apurar_ibscbs_simples=req.apurar_ibscbs_simples,
        )

        # Cruzamento próprio NBS × cClassTrib × cIndOp (Anexo VIII × Calculadora RFB + vigência)
        if req.cNBS:
            ct_limpo = clean_digits(req.cClassTrib or "").zfill(6)
            indop_limpo = clean_digits(req.cIndOp or "").zfill(6)
            comb = AdnService.listar_combinacoes_por_nbs(
                req.cNBS,
                req.cTribNac,
                data_competencia=req.data_competencia,
            )
            cruzamento = AdnService.validar_combinacao_nbs(
                req.cNBS,
                ct_limpo,
                indop_limpo,
                data_competencia=req.data_competencia,
            )
            res["cruzamento_nbs"] = {
                "c_nbs": comb["c_nbs"],
                "data_competencia": req.data_competencia,
                "no_anexo_viii": comb["no_anexo_viii"],
                "regra_geral": comb["regra_geral"],
                "status_calculadora": cruzamento.get("status_calculadora"),
                "fonte": cruzamento.get("fonte"),
                "fora_de_vigencia": bool(cruzamento.get("fora_de_vigencia")),
                "valido": bool(cruzamento.get("valido")),
            }
            ja_tem_erro_vigencia = any(
                e.get("codigo") in {"E0961", "E0930"} for e in (res.get("erros") or [])
            )
            if comb["no_anexo_viii"] and comb["possui_correlacoes"] and not ja_tem_erro_vigencia:
                cts_validos = [c["codigo"] for c in comb["cclasstrib_compativeis"]]
                indops_validos = [i["cIndOp"] for i in comb["cindop_compativeis"]]
                pares_validos = {(c["cClassTrib"], c["indop"]) for c in comb["combinacoes"]}

                avisos = list(res.get("avisos") or [])
                if cts_validos and ct_limpo not in cts_validos:
                    avisos.append(
                        {
                            "codigo": "ANEXO_VIII_CCLASSTRIB",
                            "mensagem": (
                                f"cClassTrib '{ct_limpo}' não consta no cruzamento Anexo VIII / Calculadora RFB "
                                f"para a NBS '{comb['c_nbs']}'"
                                + (f" em '{req.data_competencia}'" if req.data_competencia else "")
                                + f". Compatíveis previstos: {', '.join(cts_validos)}."
                            ),
                        }
                    )
                if indops_validos and indop_limpo not in indops_validos:
                    avisos.append(
                        {
                            "codigo": "ANEXO_VIII_INDOP",
                            "mensagem": (
                                f"cIndOp '{indop_limpo}' não consta no cruzamento Anexo VIII / Calculadora RFB "
                                f"para a NBS '{comb['c_nbs']}'"
                                + (f" em '{req.data_competencia}'" if req.data_competencia else "")
                                + f". Compatíveis previstos: {', '.join(indops_validos)}."
                            ),
                        }
                    )
                if ct_limpo in cts_validos and indop_limpo in indops_validos and (ct_limpo, indop_limpo) not in pares_validos:
                    avisos.append(
                        {
                            "codigo": "ANEXO_VIII_PAR",
                            "mensagem": (
                                f"A combinação NBS '{comb['c_nbs']}' × cClassTrib '{ct_limpo}' × cIndOp '{indop_limpo}' "
                                "não aparece junta na mesma linha oficial para esta vigência."
                            ),
                        }
                    )
                res["avisos"] = avisos

        return res

    # ==========================================================================
    # 3. Helpers Internos de Banco / Certificado / Disco (nfse_manager)
    # ==========================================================================

    @staticmethod
    def _resolver_prestador_e_certificado(
        db: Session,
        client_id: Optional[int],
        prestador_payload: Optional[Dict[str, Any]],
        cert_b64: Optional[str],
        cert_password: Optional[str],
        ambiente_req: str,
    ) -> Tuple[Optional[Client], Dict[str, Any], Optional[DpsSigner], str]:
        client_db: Optional[Client] = None
        if client_id:
            client_db = db.query(Client).filter(Client.id == client_id).first()
            if not client_db:
                raise HTTPException(status_code=404, detail=f"Cliente ID {client_id} não encontrado.")

        prestador = dict(prestador_payload or {})
        if client_db:
            prestador.setdefault("cnpj", client_db.cnpj)
            prestador.setdefault("razao_social", client_db.razao_social)
            prestador.setdefault("inscricao_municipal", client_db.inscricao_municipal)
            prestador.setdefault("codigo_municipio", client_db.codigo_municipio or "3201308")
            prestador.setdefault("regime", client_db.regime_tributario or "normal")
            prestador.setdefault("reg_ap_trib_sn", client_db.regime_apuracao_sn or "1")
            prestador.setdefault("reg_esp_trib", client_db.regime_especial or "0")
            prestador.setdefault("fone", client_db.telefone)
            prestador.setdefault("email", client_db.email)

        ambiente = ambiente_req or (
            client_db.ambiente_padrao if client_db and client_db.ambiente_padrao else "homologacao"
        )
        prestador["ambiente"] = ambiente

        signer: Optional[DpsSigner] = None
        if cert_b64 and cert_password is not None:
            try:
                pfx_bytes = base64.b64decode(cert_b64)
                signer = DpsSigner(pfx_data=pfx_bytes, pfx_password=cert_password)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Erro ao carregar certificado PFX enviado: {exc}") from exc
        elif client_db and client_db.cert_path:
            cert_file = resolve_storage_path(client_db.cert_path, kind="certs")
            if cert_file and cert_file.exists():
                try:
                    pfx_bytes = read_pfx_bytes(cert_file)
                    signer = DpsSigner(pfx_data=pfx_bytes, pfx_password=client_db.cert_password or "")
                except Exception as exc:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Erro ao carregar certificado PFX do cliente '{client_db.razao_social}': {exc}",
                    ) from exc

        return client_db, prestador, signer, ambiente

    @staticmethod
    def _resolve_audit_user(db: Session, current_user: Optional[User]) -> Tuple[Optional[int], Optional[str]]:
        if not current_user:
            return None, None
        uname = getattr(current_user, "username", None)
        uid = getattr(current_user, "id", None)
        if uid is not None:
            exists = db.query(User.id).filter(User.id == int(uid)).first()
            if exists:
                return int(uid), uname
        return None, uname

    @staticmethod
    def _pick_first(*values: Any, default: Any = None) -> Any:
        for val in values:
            if val is not None and (not isinstance(val, str) or val.strip() != ""):
                return val
        return default

    @classmethod
    def _pick_float(cls, *values: Any, default: Optional[float] = None) -> Optional[float]:
        val = cls._pick_first(*values)
        if val is None:
            return default
        return float(val)

    @classmethod
    def _pick_int(cls, *values: Any, default: Optional[int] = None) -> Optional[int]:
        val = cls._pick_first(*values)
        if val is None:
            return default
        return int(val)

    @classmethod
    def _pick_bool(cls, *values: Any, default: bool = False) -> bool:
        val = cls._pick_first(*values)
        if val is None:
            return default
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return bool(val)
        return str(val).strip().lower() in {"1", "true", "sim", "s", "yes", "y", "verdadeiro"}

    @staticmethod
    def _extrair_erros_adn(res: Dict[str, Any], regime: str = "normal") -> Tuple[str, List[Any]]:
        sc = int(res.get("status_code") or 0)
        resp_obj = res.get("resposta")
        erros_raw: Any = None
        if isinstance(resp_obj, dict):
            erros_raw = (
                resp_obj.get("erros")
                or resp_obj.get("Erros")
                or resp_obj.get("Mensagens")
                or resp_obj.get("mensagens")
            )

        erros_list: List[Any] = list(erros_raw) if isinstance(erros_raw, list) else []
        parts: List[str] = []
        for err in erros_list:
            if isinstance(err, dict):
                cod_e = str(err.get("Codigo") or err.get("codigo") or "").strip()
                desc_e = str(err.get("Descricao") or err.get("descricao") or err.get("Mensagem") or err.get("mensagem") or "").strip()
                comp_e = str(err.get("Complemento") or err.get("complemento") or "").strip()
                txt = f"{cod_e} - {desc_e}".strip(" -")
                if comp_e:
                    txt = f"{txt} ({comp_e})" if txt else comp_e
                if cod_e == "E0039" and regime == "normal":
                    txt += (
                        " (Dica: caso o prestador seja optante pelo Simples Nacional ME/EPP ou MEI, "
                        "configure o Regime Tributário como 'simples' ou 'mei')."
                    )
                if txt:
                    parts.append(txt)
            elif str(err or "").strip():
                parts.append(str(err).strip())

        if parts:
            return " | ".join(parts)[:1000], erros_list

        msg_fallback: Optional[str] = None
        if isinstance(resp_obj, dict) and resp_obj.get("mensagem"):
            msg_fallback = str(resp_obj.get("mensagem")).strip()
        if not msg_fallback and res.get("erro"):
            msg_fallback = str(res.get("erro")).strip()
        if not msg_fallback and res.get("mensagem"):
            cand = str(res.get("mensagem")).strip()
            if cand != "Retorno do ambiente ADN/Sefin Nacional.":
                msg_fallback = cand
        if not msg_fallback and isinstance(resp_obj, str) and resp_obj.strip():
            msg_fallback = resp_obj.strip()
        if not msg_fallback:
            msg_fallback = f"HTTP {sc}"
        return msg_fallback[:1000], erros_list

    @classmethod
    def _validar_ibscbs_contexto(
        cls,
        servico: Dict[str, Any],
        tributacao_calc: Dict[str, Any],
        data_competencia: Optional[str] = None,
    ) -> Dict[str, Any]:
        reforma = tributacao_calc.get("reforma_tributaria") or {}
        trib_reg = servico.get("tributacao_regular") or reforma.get("tributacao_regular") or {}
        c_class = str(cls._pick_first(servico.get("cClassTrib"), reforma.get("cClassTrib"), default="000001"))
        cst = cls._pick_first(servico.get("cst"), reforma.get("cst"))
        c_ind_op = str(cls._pick_first(servico.get("cIndOp"), servico.get("indop"), reforma.get("cIndOp"), default="100301"))
        c_trib_nac = cls._pick_first(servico.get("cTribNac"))
        c_nbs = cls._pick_first(servico.get("cNBS"), servico.get("nbs"))
        req_val = TaxValidationRequest(
            cClassTrib=c_class,
            cst=str(cst) if cst is not None else None,
            cIndOp=c_ind_op,
            cTribNac=str(c_trib_nac) if c_trib_nac is not None else None,
            cNBS=str(c_nbs) if c_nbs is not None else None,
            tpOper=cls._pick_int(servico.get("tpOper"), servico.get("tp_oper")),
            tpEnteGov=cls._pick_int(servico.get("tpEnteGov"), servico.get("tp_ente_gov")),
            pRedutorGov=cls._pick_float(servico.get("pRedutorGov"), servico.get("p_redutor_gov")),
            indDest=cls._pick_int(servico.get("indDest"), servico.get("ind_dest"), default=0) or 0,
            temDestinatario=bool(servico.get("destinatario") or servico.get("dest") or servico.get("temDestinatario")),
            temImovel=bool(servico.get("imovel") or servico.get("temImovel")),
            temRefNFSe=bool(servico.get("gRefNFSe") or servico.get("ref_nfse") or servico.get("temRefNFSe")),
            cstReg=cls._pick_first(trib_reg.get("CSTReg"), servico.get("cst_reg")),
            cClassTribReg=cls._pick_first(trib_reg.get("cClassTribReg"), servico.get("c_class_trib_reg")),
            pDifUF=cls._pick_float(servico.get("pDifUF"), servico.get("p_dif_uf")),
            pDifMun=cls._pick_float(servico.get("pDifMun"), servico.get("p_dif_mun")),
            pDifCBS=cls._pick_float(servico.get("pDifCBS"), servico.get("p_dif_cbs")),
            indDoacao=cls._pick_int(servico.get("indDoacao"), servico.get("ind_doacao")),
            vIBSEstCred=cls._pick_float(servico.get("vIBSEstCred"), servico.get("v_ibs_est_cred")),
            vCBSEstCred=cls._pick_float(servico.get("vCBSEstCred"), servico.get("v_cbs_est_cred")),
            data_competencia=data_competencia,
        )
        return cls.validar_ibscbs(req_val)

    @classmethod
    def _prevalidar_e_construir_dps(
        cls,
        *,
        db: Session,
        client_db: Optional[Client],
        prestador: Dict[str, Any],
        tomador: Dict[str, Any],
        intermediario: Optional[Dict[str, Any]],
        servico: Dict[str, Any],
        tributacao_calc: Dict[str, Any],
        req_serie: Optional[str],
        req_numero: Optional[int],
        data_competencia: Optional[str],
        ambiente: str,
        substituicao: Optional[Dict[str, Any]],
        incluir_ibscbs: bool,
        xsd_error_title: str = "XML da DPS falhou na validação XSD v1.01.",
    ) -> Tuple[str, int, str, str]:
        if incluir_ibscbs:
            val_ibs = cls._validar_ibscbs_contexto(
                servico,
                tributacao_calc,
                data_competencia=data_competencia,
            )
            if not val_ibs.get("valido"):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "mensagem": "Regras tributárias IBS/CBS (NT 1.101) inválidas.",
                        "erros": val_ibs.get("erros") or [],
                    },
                )

        preview_serie = (
            req_serie or (client_db.serie_dps_padrao if client_db else None) or "900"
        ).strip() or "900"
        preview_num = (
            int(req_numero)
            if req_numero is not None
            else (int(client_db.ultimo_numero_dps or 0) + 1 if client_db else 1)
        )

        try:
            xml_preview = cls._build_dps_xml_with_imovel(
                prestador=prestador,
                tomador=tomador,
                intermediario=intermediario,
                servico=servico,
                tributacao=tributacao_calc,
                serie_dps=preview_serie,
                numero_dps=preview_num,
                data_competencia=data_competencia,
                ambiente=ambiente,
                substituicao=substituicao,
                incluir_ibscbs=incluir_ibscbs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        validacao_pre = XsdValidator.validar_dps(xml_preview)
        if not validacao_pre["valido"]:
            raise HTTPException(
                status_code=422,
                detail={"mensagem": xsd_error_title, "erros": validacao_pre["erros"]},
            )

        if client_db:
            serie, numero, id_dps = cls.reservar_proximo_numero_dps(
                db=db,
                client_id=client_db.id,
                serie_dps=req_serie or client_db.serie_dps_padrao,
                numero_informado=req_numero,
                codigo_municipio=prestador.get("codigo_municipio"),
                documento_prestador=prestador.get("cnpj") or prestador.get("cpf"),
            )
            db.refresh(client_db)
        else:
            serie = preview_serie
            numero = preview_num
            id_dps = formatar_id_dps(
                prestador.get("codigo_municipio", "3201308"),
                prestador.get("cnpj") or prestador.get("cpf") or "",
                serie,
                numero,
            )

        if (serie, numero) != (preview_serie, preview_num):
            try:
                xml_bruto = cls._build_dps_xml_with_imovel(
                    prestador=prestador,
                    tomador=tomador,
                    intermediario=intermediario,
                    servico=servico,
                    tributacao=tributacao_calc,
                    serie_dps=serie,
                    numero_dps=numero,
                    data_competencia=data_competencia,
                    ambiente=ambiente,
                    substituicao=substituicao,
                    incluir_ibscbs=incluir_ibscbs,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            validacao_num = XsdValidator.validar_dps(xml_bruto)
            if not validacao_num["valido"]:
                raise HTTPException(
                    status_code=422,
                    detail={"mensagem": xsd_error_title, "erros": validacao_num["erros"]},
                )
        else:
            xml_bruto = xml_preview

        return serie, numero, id_dps, xml_bruto

    @staticmethod
    def _sincronizar_batch_items_para_invoice(
        db: Session,
        inv: Invoice,
        *,
        item_status: Optional[str] = None,
        last_error: Optional[str] = None,
        attempts: Optional[int] = None,
        chave_acesso: Optional[str] = None,
    ) -> None:
        from app.models import BatchImport, BatchImportItem
        from app.services.batch_emission.validator import recompute_batch_counters

        linked_items = db.query(BatchImportItem).filter(BatchImportItem.invoice_id == inv.id).all()
        if not linked_items:
            return
        affected_batch_ids = set()
        now_utc = datetime.datetime.now(datetime.UTC)
        for item in linked_items:
            affected_batch_ids.add(item.batch_id)
            if item_status is not None:
                item.status = item_status
                item.processed_at = now_utc
            item.last_error = last_error
            if attempts is not None:
                item.attempts = attempts
            if chave_acesso is not None:
                item.chave_acesso = chave_acesso
            db.add(item)
        db.flush()
        for b_id in affected_batch_ids:
            b_obj = db.query(BatchImport).filter(BatchImport.id == b_id).first()
            if b_obj:
                recompute_batch_counters(db, b_obj)

    @staticmethod
    async def _extrair_nfse_por_consultar_dps(
        adn_client: AdnNfseClient,
        res_cons: Dict[str, Any],
    ) -> Tuple[Optional[str], Optional[str]]:
        conteudo = res_cons.get("conteudo")
        chave_rec: Optional[str] = None
        nfse_xml_rec: Optional[str] = None
        if isinstance(conteudo, dict):
            chave_rec = conteudo.get("chNFSe") or conteudo.get("chaveAcesso")
            b64 = conteudo.get("nfseXmlGZipB64") or conteudo.get("arquivoXml")
            if b64:
                try:
                    nfse_xml_rec = adn_client.descompactar_xml_gzip_b64(b64)
                except Exception:
                    nfse_xml_rec = None
        if chave_rec and not nfse_xml_rec:
            try:
                res_nf = await adn_client.consultar_nfse(chave_rec)
            except Exception:
                res_nf = {}
            if res_nf.get("sucesso"):
                cont_nf = res_nf.get("conteudo") or res_nf.get("xml")
                if isinstance(cont_nf, dict):
                    b64_nf = cont_nf.get("nfseXmlGZipB64") or cont_nf.get("arquivoXml")
                    if b64_nf:
                        try:
                            nfse_xml_rec = adn_client.descompactar_xml_gzip_b64(b64_nf)
                        except Exception:
                            nfse_xml_rec = None
                    elif cont_nf.get("xml"):
                        nfse_xml_rec = cont_nf.get("xml")
                elif isinstance(cont_nf, str) and cont_nf.strip():
                    nfse_xml_rec = cont_nf
        return chave_rec, nfse_xml_rec

    @classmethod
    def _calcular_tributacao_se_necessario(
        cls,
        prestador: Dict[str, Any],
        servico: Dict[str, Any],
        tributacao_informada: Optional[Dict[str, Any]],
        data_competencia: Optional[str],
    ) -> Dict[str, Any]:
        if tributacao_informada and "reforma_tributaria" in tributacao_informada and "iss" in tributacao_informada:
            return tributacao_informada

        trib_in = tributacao_informada or {}
        iss_in = trib_in.get("iss") or {}
        ret_in = trib_in.get("retencoes_federais") or {}
        trib_reg_in = servico.get("tributacao_regular") or {}

        valor_serv = cls._pick_float(
            servico.get("valor"),
            servico.get("valor_servicos"),
            trib_in.get("valor_servicos"),
            default=0.0,
        ) or 0.0
        regime = str(
            cls._pick_first(prestador.get("regime"), prestador.get("regime_tributario"), default="normal")
        ).strip().lower()
        c_class = str(cls._pick_first(servico.get("cClassTrib"), trib_in.get("cClassTrib"), default="000001"))
        c_ind_op = str(
            cls._pick_first(servico.get("cIndOp"), servico.get("indop"), trib_in.get("cIndOp"), default="100301")
        )

        return calcular_tributacao(
            valor_servicos=valor_serv,
            regime_prestador=regime,
            cClassTrib=c_class,
            cst=cls._pick_first(servico.get("cst"), trib_in.get("cst")),
            cIndOp=c_ind_op,
            cTribNac=cls._pick_first(servico.get("cTribNac"), trib_in.get("cTribNac")),
            cNBS=cls._pick_first(servico.get("cNBS"), servico.get("nbs"), trib_in.get("cNBS")),
            data_competencia=cls._pick_first(data_competencia, trib_in.get("data_competencia")),
            ano_competencia=cls._pick_int(servico.get("ano_competencia"), trib_in.get("ano_competencia")),
            desconto_incondicionado=cls._pick_float(
                servico.get("desconto_incondicionado"),
                trib_in.get("desconto_incondicionado"),
                default=0.0,
            ) or 0.0,
            desconto_condicionado=cls._pick_float(
                servico.get("desconto_condicionado"),
                trib_in.get("desconto_condicionado"),
                default=0.0,
            ) or 0.0,
            deducao_reducao_iss=cls._pick_float(
                servico.get("deducao_reducao_iss"),
                trib_in.get("deducao_reducao_iss"),
                default=0.0,
            ) or 0.0,
            reembolso_repasse_ressarcimento=cls._pick_float(
                servico.get("reembolso_repasse_ressarcimento"),
                trib_in.get("reembolso_repasse_ressarcimento"),
                default=0.0,
            ) or 0.0,
            deducao_reducao_ibscbs=cls._pick_float(
                servico.get("deducao_reducao_ibscbs"),
                trib_in.get("deducao_reducao_ibscbs"),
                default=0.0,
            ) or 0.0,
            aliquota_iss_informada=cls._pick_float(
                servico.get("aliquota_iss"),
                iss_in.get("aliquota"),
                trib_in.get("aliquota_iss"),
            ),
            iss_retido=cls._pick_bool(
                servico.get("iss_retido"),
                iss_in.get("retido"),
                trib_in.get("iss_retido"),
                default=False,
            ),
            tp_ret_issqn=cls._pick_int(
                servico.get("tp_ret_issqn"),
                iss_in.get("tp_ret_issqn"),
                trib_in.get("tp_ret_issqn"),
            ),
            trib_issqn=cls._pick_int(
                servico.get("trib_issqn"),
                iss_in.get("trib_issqn"),
                trib_in.get("trib_issqn"),
                default=1,
            ) or 1,
            reter_federais=cls._pick_bool(
                servico.get("reter_federais"),
                trib_in.get("reter_federais"),
                default=False,
            ),
            cst_pis_cofins=str(
                cls._pick_first(
                    servico.get("cst_pis_cofins"),
                    ret_in.get("cst_pis_cofins"),
                    trib_in.get("cst_pis_cofins"),
                    default="01",
                )
            ),
            p_aliq_pis=cls._pick_float(
                servico.get("p_aliq_pis"),
                ret_in.get("aliquota_pis"),
                trib_in.get("p_aliq_pis"),
            ),
            p_aliq_cofins=cls._pick_float(
                servico.get("p_aliq_cofins"),
                ret_in.get("aliquota_cofins"),
                trib_in.get("p_aliq_cofins"),
            ),
            v_pis_informado=cls._pick_float(servico.get("v_pis_informado"), trib_in.get("v_pis_informado")),
            v_cofins_informado=cls._pick_float(servico.get("v_cofins_informado"), trib_in.get("v_cofins_informado")),
            tp_ret_pis_cofins=str(
                cls._pick_first(
                    servico.get("tp_ret_pis_cofins"),
                    ret_in.get("tp_ret_pis_cofins"),
                    trib_in.get("tp_ret_pis_cofins"),
                    default="2",
                )
            ),
            v_irrf_informado=cls._pick_float(servico.get("v_irrf_informado"), trib_in.get("v_irrf_informado")),
            v_csll_informado=cls._pick_float(servico.get("v_csll_informado"), trib_in.get("v_csll_informado")),
            v_inss_informado=cls._pick_float(servico.get("v_inss_informado"), trib_in.get("v_inss_informado")),
            p_ibs_uf=cls._pick_float(servico.get("p_ibs_uf"), trib_in.get("p_ibs_uf")),
            p_ibs_mun=cls._pick_float(servico.get("p_ibs_mun"), trib_in.get("p_ibs_mun")),
            p_cbs=cls._pick_float(servico.get("p_cbs"), trib_in.get("p_cbs")),
            p_red_aliq_uf=cls._pick_float(
                servico.get("p_red_aliq_uf"),
                servico.get("pRedAliqUF"),
                trib_in.get("p_red_aliq_uf"),
            ),
            p_red_aliq_mun=cls._pick_float(
                servico.get("p_red_aliq_mun"),
                servico.get("pRedAliqMun"),
                trib_in.get("p_red_aliq_mun"),
            ),
            p_red_aliq_cbs=cls._pick_float(
                servico.get("p_red_aliq_cbs"),
                servico.get("pRedAliqCBS"),
                trib_in.get("p_red_aliq_cbs"),
            ),
            tp_ente_gov=cls._pick_int(
                servico.get("tpEnteGov"),
                servico.get("tp_ente_gov"),
                trib_in.get("tp_ente_gov"),
            ),
            p_redutor_gov=cls._pick_float(
                servico.get("pRedutorGov"),
                servico.get("p_redutor_gov"),
                trib_in.get("p_redutor_gov"),
            ),
            p_dif_uf=cls._pick_float(servico.get("pDifUF"), servico.get("p_dif_uf"), trib_in.get("p_dif_uf")),
            p_dif_mun=cls._pick_float(servico.get("pDifMun"), servico.get("p_dif_mun"), trib_in.get("p_dif_mun")),
            p_dif_cbs=cls._pick_float(servico.get("pDifCBS"), servico.get("p_dif_cbs"), trib_in.get("p_dif_cbs")),
            c_cred_pres=cls._pick_first(
                servico.get("cCredPres"),
                servico.get("c_cred_pres"),
                trib_in.get("c_cred_pres"),
            ),
            p_cred_pres_ibs=cls._pick_float(
                servico.get("pCredPresIBS"),
                servico.get("p_cred_pres_ibs"),
                trib_in.get("p_cred_pres_ibs"),
            ),
            p_cred_pres_cbs=cls._pick_float(
                servico.get("pCredPresCBS"),
                servico.get("p_cred_pres_cbs"),
                trib_in.get("p_cred_pres_cbs"),
            ),
            cst_reg=cls._pick_first(trib_reg_in.get("CSTReg"), servico.get("cst_reg"), trib_in.get("cst_reg")),
            c_class_trib_reg=cls._pick_first(
                trib_reg_in.get("cClassTribReg"),
                servico.get("c_class_trib_reg"),
                trib_in.get("c_class_trib_reg"),
            ),
            p_aliq_reg_ibs_uf=cls._pick_float(
                trib_reg_in.get("pAliqEfeRegIBSUF"),
                servico.get("p_aliq_reg_ibs_uf"),
                trib_in.get("p_aliq_reg_ibs_uf"),
            ),
            p_aliq_reg_ibs_mun=cls._pick_float(
                trib_reg_in.get("pAliqEfeRegIBSMun"),
                servico.get("p_aliq_reg_ibs_mun"),
                trib_in.get("p_aliq_reg_ibs_mun"),
            ),
            p_aliq_reg_cbs=cls._pick_float(
                trib_reg_in.get("pAliqEfeRegCBS"),
                servico.get("p_aliq_reg_cbs"),
                trib_in.get("p_aliq_reg_cbs"),
            ),
            ind_doacao=cls._pick_int(servico.get("indDoacao"), servico.get("ind_doacao"), trib_in.get("ind_doacao")),
            v_ibs_est_cred=cls._pick_float(
                servico.get("vIBSEstCred"),
                servico.get("v_ibs_est_cred"),
                trib_in.get("v_ibs_est_cred"),
            ),
            v_cbs_est_cred=cls._pick_float(
                servico.get("vCBSEstCred"),
                servico.get("v_cbs_est_cred"),
                trib_in.get("v_cbs_est_cred"),
            ),
            apurar_ibscbs_simples=cls._pick_bool(
                servico.get("apurar_ibscbs_simples"),
                trib_in.get("apurar_ibscbs_simples"),
                default=False,
            ),
        )

    @staticmethod
    def _salvar_xml_disco(conteudo_xml: str, subpasta: str, nome_arquivo: str) -> str:
        destino_dir = get_downloads_dir() / "adn" / subpasta
        destino_dir.mkdir(parents=True, exist_ok=True)
        caminho = destino_dir / nome_arquivo
        caminho.write_text(conteudo_xml, encoding="utf-8")
        return to_storage_relative_path(caminho, "downloads")

    @staticmethod
    def _gerar_pdf_danfse(xml_path: Optional[str], nome_base: str, status: str = "NORMAL") -> Optional[str]:
        resolved_xml = resolve_storage_path(xml_path, kind="downloads") if xml_path else None
        if not resolved_xml or not resolved_xml.exists():
            return None
        try:
            from pynfse.danfse_generator import DanfseGenerator

            pdf_dir = get_downloads_dir() / "adn" / "pdfs"
            pdf_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = pdf_dir / f"{nome_base}.pdf"
            gen = DanfseGenerator(str(resolved_xml), status=status)
            gen.gerar_pdf(str(pdf_path))
            if pdf_path.exists():
                return to_storage_relative_path(pdf_path, "downloads")
        except Exception:
            pass
        return None

    # --------------------------------------------------------------------------
    # Emissão via Portal Nacional (usuário e senha — sem Certificado A1 / MEI)
    # --------------------------------------------------------------------------

    @staticmethod
    def _client_pode_emitir_via_portal(client_db: Optional[Client]) -> bool:
        """Cliente sem certificado A1 pode emitir pelo Portal Nacional se tiver usuário/CNPJ e senha web."""
        if not client_db:
            return False
        login = (client_db.username or client_db.cnpj or "").strip()
        senha = (client_db.password or "").strip()
        return bool(login and senha)

    @staticmethod
    def _extrair_numero_nfse_da_chave(chave: Optional[str]) -> Optional[str]:
        """Extrai o nNFSe (13 dígitos, posições 24-36) da chave de acesso de 50 caracteres."""
        clean_k = _clean_alnum(chave or "")
        if len(clean_k) != 50:
            return None
        try:
            return str(int(clean_k[23:36]))
        except ValueError:
            return None

    @classmethod
    def _montar_dados_portal(
        cls,
        prestador: Dict[str, Any],
        tomador: Dict[str, Any],
        servico: Dict[str, Any],
        tributacao_calc: Dict[str, Any],
        data_competencia: Optional[str],
    ) -> Dict[str, Any]:
        """Converte prestador/tomador/serviço do nfse_manager nos campos de `DadosEmissaoPortal` (pynfse)."""
        regime = str(prestador.get("regime") or "normal").strip().lower()
        opcao_sn = {"mei": "2", "simples": "3"}.get(regime, "1")

        tomador = tomador or {}
        end = tomador.get("endereco") if isinstance(tomador.get("endereco"), dict) else {}
        tomador_doc = _clean_alnum(tomador.get("documento") or tomador.get("cnpj") or tomador.get("cpf") or "")
        tomador_cep = str(end.get("cep") or "").strip()
        tomador_logradouro = str(end.get("logradouro") or "").strip()
        # Para CNPJ (14 dígitos) o portal completa o endereço via AJAX; para CPF sem endereço,
        # envia InformarEndereco=False para evitar erro de CEP/logradouro obrigatório.
        tomador_informar_endereco = bool(tomador_cep or tomador_logradouro or len(tomador_doc) == 14)

        valor_servico = cls._pick_float(
            tributacao_calc.get("valor_servicos"),
            servico.get("valor_servicos"),
            servico.get("valor"),
            default=0.0,
        )
        desc_incond = cls._pick_float(
            servico.get("desconto_incondicionado"),
            servico.get("valor_desconto_incondicionado"),
            tributacao_calc.get("desconto_incondicionado"),
            default=0.0,
        )
        desc_cond = cls._pick_float(
            servico.get("desconto_condicionado"),
            servico.get("valor_desconto_condicionado"),
            tributacao_calc.get("desconto_condicionado"),
            default=0.0,
        )
        iss_info = tributacao_calc.get("iss") if isinstance(tributacao_calc.get("iss"), dict) else {}
        iss_retido = bool(servico.get("iss_retido") or iss_info.get("retido"))
        aliquota_iss = cls._pick_float(servico.get("aliquota_iss"), iss_info.get("aliquota"), default=0.0)
        info_comp = str(
            servico.get("informacoes_complementares")
            or servico.get("xInfComp")
            or ""
        ).strip()

        return {
            "data_competencia": data_competencia or None,
            "prestador_inscricao": _clean_alnum(prestador.get("cnpj") or prestador.get("cpf") or "") or None,
            "prestador_codigo_municipio": clean_digits(prestador.get("codigo_municipio") or "") or None,
            "prestador_inscricao_municipal": str(prestador.get("inscricao_municipal") or ""),
            "opcao_simples_nacional": opcao_sn,
            "tomador_local_domicilio": 1 if tomador_doc else 0,
            "tomador_inscricao": tomador_doc,
            "tomador_nome": str(tomador.get("razao_social") or tomador.get("nome") or ""),
            "tomador_inscricao_municipal": str(tomador.get("inscricao_municipal") or ""),
            "tomador_telefone": str(tomador.get("fone") or tomador.get("telefone") or ""),
            "tomador_email": str(tomador.get("email") or ""),
            "tomador_informar_endereco": tomador_informar_endereco,
            "tomador_cep": tomador_cep,
            "tomador_codigo_municipio": clean_digits(end.get("codigo_municipio") or ""),
            "tomador_bairro": str(end.get("bairro") or ""),
            "tomador_logradouro": tomador_logradouro,
            "tomador_numero": str(end.get("numero") or ""),
            "tomador_complemento": str(end.get("complemento") or ""),
            "codigo_municipio_prestacao": clean_digits(
                servico.get("codigo_municipio_prestacao") or prestador.get("codigo_municipio") or ""
            ),
            "codigo_tributacao_nacional": clean_digits(servico.get("cTribNac") or ""),
            "descricao_servico": str(servico.get("descricao") or servico.get("xDescServ") or ""),
            "codigo_nbs": clean_digits(servico.get("cNBS") or ""),
            "informacoes_complementares": info_comp,
            "valor_servico": float(valor_servico or 0.0),
            "valor_desconto_incondicionado": float(desc_incond) if desc_incond and desc_incond > 0 else None,
            "valor_desconto_condicionado": float(desc_cond) if desc_cond and desc_cond > 0 else None,
            "ha_retencao_issqn": "NAO" if regime == "mei" else ("SIM" if iss_retido else "NAO"),
            "aliquota_issqn": float(aliquota_iss) if regime != "mei" and aliquota_iss and aliquota_iss > 0 else None,
        }

    @staticmethod
    def _executar_emissao_portal(nfse_client: Any, dados_portal: Dict[str, Any]) -> Dict[str, Any]:
        """Executa (de forma síncrona) o wizard de Nota Completa no Portal Nacional via `pynfse`.

        Nunca reenvia automaticamente a etapa final: qualquer falha é devolvida como não emitida
        para evitar NFS-e duplicada.
        """
        from pynfse.cliente_nfse import FalhaAutenticacaoError
        from pynfse.portal_emitter import DadosEmissaoPortal, EmissorPortalNfse, ErroPortalEmissaoError

        from app.services.html_xml_service import obter_html_e_gerar_xml_pdf

        emissor = EmissorPortalNfse(nfse_client)
        try:
            res = emissor.emitir_nota_completa(DadosEmissaoPortal(**dados_portal), apenas_rascunho=False)
        except FalhaAutenticacaoError as exc:
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 401,
                "mensagem": f"Usuário ou senha do Portal Nacional inválidos: {exc}",
                "erros": [],
            }
        except ErroPortalEmissaoError as exc:
            if exc.idr and exc.etapa != "emitir":
                try:
                    emissor.excluir_rascunho(exc.idr)
                except Exception:
                    pass
            mensagem = str(exc)
            if exc.etapa == "emitir":
                mensagem = (
                    f"{mensagem}. Confira em 'NFS-e Emitidas' no Portal Nacional antes de emitir novamente "
                    "para evitar duplicidade."
                )
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 400,
                "etapa": exc.etapa,
                "mensagem": f"Portal Nacional: {mensagem}",
                "erros": list(exc.erros_validacao or []),
            }
        except Exception as exc:
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 0,
                "mensagem": f"Falha de comunicação com o Portal Nacional: {exc}",
                "erros": [],
            }

        xml_path: Optional[str] = None
        pdf_path: Optional[str] = None
        try:
            nfse_client._tipo_consulta = "emitidas"
            arquivos = obter_html_e_gerar_xml_pdf(
                nfse_client, res.chave_acesso, "gerada", datetime.datetime.now()
            )
            if arquivos.get("xml_path"):
                xml_path = to_storage_relative_path(Path(arquivos["xml_path"]), "downloads")
            if arquivos.get("pdf_path"):
                pdf_path = to_storage_relative_path(Path(arquivos["pdf_path"]), "downloads")
        except Exception:
            pass

        return {
            "sucesso": True,
            "canal": "portal_nacional",
            "status_code": 200,
            "chave_acesso": res.chave_acesso,
            "idr": res.idr,
            "url_nota_emitida": res.url_nota_emitida,
            "xml_path": xml_path,
            "pdf_path": pdf_path,
            "mensagem": "NFS-e emitida via Portal Nacional (usuário e senha).",
        }

    @classmethod
    async def _emitir_via_portal_nacional(cls, client_db: Client, dados_portal: Dict[str, Any]) -> Dict[str, Any]:
        """Emite a NFS-e pelo Portal Nacional em thread separada (o scraper é síncrono)."""
        import asyncio

        from app.api.deps import get_nfse_client

        nfse_client = get_nfse_client(client_db)
        try:
            return await asyncio.to_thread(cls._executar_emissao_portal, nfse_client, dados_portal)
        finally:
            close = getattr(nfse_client, "close", None)
            if callable(close):
                close()

    @staticmethod
    def _executar_cancelamento_portal(
        nfse_client: Any,
        chave_acesso: str,
        motivo_codigo: str,
        justificativa: str,
    ) -> Dict[str, Any]:
        """Executa (de forma síncrona) o cancelamento de NFS-e no Portal Nacional via `pynfse`."""
        from pynfse.cliente_nfse import FalhaAutenticacaoError
        from pynfse.portal_emitter import EmissorPortalNfse, ErroPortalEmissaoError

        emissor = EmissorPortalNfse(nfse_client)
        try:
            res = emissor.cancelar_nfse(
                chave_acesso=chave_acesso,
                motivo_codigo=motivo_codigo,
                justificativa=justificativa,
            )
        except FalhaAutenticacaoError as exc:
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 401,
                "mensagem": f"Usuário ou senha do Portal Nacional inválidos: {exc}",
                "erros": [],
            }
        except ErroPortalEmissaoError as exc:
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 400,
                "etapa": exc.etapa,
                "mensagem": f"Portal Nacional: {exc}",
                "erros": list(exc.erros_validacao or []),
            }
        except ValueError as exc:
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 400,
                "mensagem": str(exc),
                "erros": [],
            }
        except Exception as exc:
            return {
                "sucesso": False,
                "canal": "portal_nacional",
                "status_code": 0,
                "erro_transporte": True,
                "mensagem": f"Falha de comunicação com o Portal Nacional ao cancelar: {exc}",
                "erros": [],
            }

        return {
            "sucesso": True,
            "canal": "portal_nacional",
            "status_code": 200,
            "chave_acesso": res.chave_acesso,
            "chave_portal": res.chave_portal,
            "mensagem": res.mensagem or "NFS-e cancelada com sucesso via Portal Nacional (usuário e senha).",
        }

    @classmethod
    async def _cancelar_via_portal_nacional(
        cls,
        client_db: Client,
        chave_acesso: str,
        motivo_codigo: str,
        justificativa: str,
    ) -> Dict[str, Any]:
        """Cancela a NFS-e pelo Portal Nacional em thread separada (o scraper é síncrono)."""
        import asyncio

        from app.api.deps import get_nfse_client

        nfse_client = get_nfse_client(client_db)
        try:
            return await asyncio.to_thread(
                cls._executar_cancelamento_portal,
                nfse_client,
                chave_acesso,
                motivo_codigo,
                justificativa,
            )
        finally:
            close = getattr(nfse_client, "close", None)
            if callable(close):
                close()

    @staticmethod
    def _resolver_tomador_e_servico(
        db: Session,
        customer_id: Optional[int],
        service_item_id: Optional[int],
        tomador_payload: Optional[Dict[str, Any]],
        servico_payload: Optional[Dict[str, Any]],
        prestador: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        tomador = dict(tomador_payload or {})
        if customer_id:
            cust = db.query(Customer).filter(Customer.id == customer_id).first()
            if not cust:
                raise HTTPException(status_code=404, detail=f"Tomador recorrente ID {customer_id} não encontrado.")
            tomador.setdefault("documento", cust.documento)
            tomador.setdefault("razao_social", cust.razao_social)
            if cust.inscricao_municipal:
                tomador.setdefault("inscricao_municipal", cust.inscricao_municipal)
            if cust.email:
                tomador.setdefault("email", cust.email)
            if cust.telefone:
                tomador.setdefault("fone", cust.telefone)
            end = dict(tomador.get("endereco") or {})
            end.setdefault("codigo_municipio", cust.codigo_municipio or "3201308")
            end.setdefault("cep", cust.cep or "")
            end.setdefault("logradouro", cust.logradouro or "")
            end.setdefault("numero", cust.numero or "S/N")
            if cust.complemento:
                end.setdefault("complemento", cust.complemento)
            end.setdefault("bairro", cust.bairro or "CENTRO")
            tomador["endereco"] = end

        servico = dict(servico_payload or {})
        if service_item_id:
            s_item = db.query(ServiceItem).filter(ServiceItem.id == service_item_id).first()
            if not s_item:
                raise HTTPException(status_code=404, detail=f"Serviço recorrente ID {service_item_id} não encontrado.")
            servico.setdefault("cTribNac", s_item.c_trib_nac or "010101")
            if s_item.c_nbs:
                servico.setdefault("cNBS", s_item.c_nbs)
            servico.setdefault("cClassTrib", s_item.c_class_trib or "000001")
            servico.setdefault("cst", s_item.cst_ibscbs or "000")
            servico.setdefault("indop", s_item.c_ind_op or "100301")
            servico.setdefault("descricao", s_item.descricao or s_item.titulo)
            if not servico.get("valor") and not servico.get("valor_servicos"):
                servico["valor"] = float(s_item.valor_unitario or 0.0)
            if s_item.aliquota_iss is not None:
                servico.setdefault("aliquota_iss", float(s_item.aliquota_iss))
            servico.setdefault("iss_retido", bool(s_item.iss_retido))
            servico.setdefault("reter_federais", bool(s_item.reter_federais))

        servico.setdefault("codigo_municipio_prestacao", prestador.get("codigo_municipio") or "3201308")
        return tomador, servico

    # ==========================================================================
    # 4. Operações de Emissão, Cancelamento e Substituição via pynfse.adn
    # ==========================================================================

    @classmethod
    def preview_dps(cls, db: Session, req: EmitirDpsRequest) -> Dict[str, Any]:
        client_db, prestador, _, ambiente = cls._resolver_prestador_e_certificado(
            db=db,
            client_id=req.client_id,
            prestador_payload=req.prestador,
            cert_b64=None,
            cert_password=None,
            ambiente_req=req.ambiente,
        )
        tomador, servico = cls._resolver_tomador_e_servico(
            db=db,
            customer_id=req.customer_id,
            service_item_id=req.service_item_id,
            tomador_payload=req.tomador,
            servico_payload=req.servico,
            prestador=prestador,
        )

        serie = req.serie_dps or (client_db.serie_dps_padrao if client_db and client_db.serie_dps_padrao else "900")
        numero = req.numero_dps or ((client_db.ultimo_numero_dps or 0) + 1 if client_db else 1)

        tributacao_calc = cls._calcular_tributacao_se_necessario(
            prestador=prestador,
            servico=servico,
            tributacao_informada=req.tributacao,
            data_competencia=req.data_competencia,
        )

        validacao_ibscbs = (
            cls._validar_ibscbs_contexto(servico, tributacao_calc, data_competencia=req.data_competencia)
            if req.incluir_ibscbs
            else {"valido": True, "erros": [], "avisos": []}
        )

        try:
            xml_dps = cls._build_dps_xml_with_imovel(
                prestador=prestador,
                tomador=tomador,
                intermediario=req.intermediario,
                servico=servico,
                tributacao=tributacao_calc,
                serie_dps=serie,
                numero_dps=numero,
                data_competencia=req.data_competencia,
                ambiente=ambiente,
                substituicao=req.substituicao,
                incluir_ibscbs=req.incluir_ibscbs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        validacao_xsd = XsdValidator.validar_dps(xml_dps)
        id_dps = formatar_id_dps(
            prestador.get("codigo_municipio", "3201308"),
            prestador.get("cnpj") or prestador.get("cpf") or "",
            serie,
            numero,
        )

        return {
            "id_dps": id_dps,
            "serie_dps": serie,
            "numero_dps": numero,
            "prestador_resolvido": prestador,
            "tomador_resolvido": tomador,
            "servico_resolvido": servico,
            "tributacao_calculada": tributacao_calc,
            "validacao_ibscbs": validacao_ibscbs,
            "validacao_xsd": validacao_xsd,
            "xml_dps": xml_dps,
        }

    @classmethod
    async def emitir_dps(
        cls,
        db: Session,
        req: EmitirDpsRequest,
        current_user: Optional[User] = None,
        _from_queue_item: Optional[Any] = None,
    ) -> Dict[str, Any]:
        client_db, prestador, signer, ambiente = cls._resolver_prestador_e_certificado(
            db=db,
            client_id=req.client_id,
            prestador_payload=req.prestador,
            cert_b64=req.certificado_pfx_b64,
            cert_password=req.senha_certificado,
            ambiente_req=req.ambiente,
        )
        tomador, servico = cls._resolver_tomador_e_servico(
            db=db,
            customer_id=req.customer_id,
            service_item_id=req.service_item_id,
            tomador_payload=req.tomador,
            servico_payload=req.servico,
            prestador=prestador,
        )

        tributacao_calc = cls._calcular_tributacao_se_necessario(
            prestador=prestador,
            servico=servico,
            tributacao_informada=req.tributacao,
            data_competencia=req.data_competencia,
        )

        vai_via_portal = bool(
            req.transmitir
            and signer is None
            and cls._client_pode_emitir_via_portal(client_db)
            and str(ambiente).strip().lower() == "producao"
        )

        cert_pem = None
        key_pem = None
        assinado_com_certificado = False

        if vai_via_portal:
            ctrib_portal = clean_digits(servico.get("cTribNac") or "")
            desc_portal = str(servico.get("descricao") or servico.get("xDescServ") or "").strip()
            val_portal = float(
                cls._pick_float(
                    tributacao_calc.get("valor_servicos"),
                    servico.get("valor_servicos"),
                    servico.get("valor"),
                    default=0.0,
                )
                or 0.0
            )
            if len(ctrib_portal) != 6 or not desc_portal or val_portal <= 0:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Para emitir via Portal Nacional informe Código de Tributação Nacional (6 dígitos), "
                        "descrição do serviço e valor maior que zero."
                    ),
                )
            serie = str(req.serie_dps or (client_db.serie_dps_padrao if client_db else "900") or "900")
            numero = 0
            ts_portal = int(datetime.datetime.now(datetime.UTC).timestamp())
            id_dps = f"PORTAL{_clean_alnum(prestador.get('cnpj') or '')}{ts_portal}"
            xml_bruto = ""
            xml_assinado = ""
            validacao_pos: Dict[str, Any] = {"valido": True, "erros": [], "canal": "portal_nacional"}
            xml_dps_path = None
        else:
            serie, numero, id_dps, xml_bruto = cls._prevalidar_e_construir_dps(
                db=db,
                client_db=client_db,
                prestador=prestador,
                tomador=tomador,
                intermediario=req.intermediario,
                servico=servico,
                tributacao_calc=tributacao_calc,
                req_serie=req.serie_dps,
                req_numero=req.numero_dps,
                data_competencia=req.data_competencia,
                ambiente=ambiente,
                substituicao=req.substituicao,
                incluir_ibscbs=req.incluir_ibscbs,
                xsd_error_title="XML da DPS falhou na validação XSD v1.01.",
            )

            xml_assinado = xml_bruto
            if signer is not None:
                xml_assinado = signer.sign_xml(xml_bruto, tag_to_sign="infDPS")
                cert_pem = signer.get_pem_certificate()
                key_pem = signer.get_pem_private_key()
                assinado_com_certificado = True

            validacao_pos = XsdValidator.validar_dps(xml_assinado)
            xml_dps_path = cls._salvar_xml_disco(xml_assinado, "dps", f"{id_dps}.xml")

        resultado_adn: Dict[str, Any] = {
            "sucesso": False,
            "status_code": 0,
            "mensagem": "Modo simulação/offline (transmitir=False ou sem certificado mTLS).",
        }
        tentativas_envio = 0
        ultimo_erro_envio: Optional[str] = None
        erros_sefin_list: List[Any] = []
        foi_para_contingencia = False
        foi_rejeitada = False
        portal_requires_reconciliation = False
        portal_idr_falha: Optional[str] = None
        regime_prest = str(prestador.get("regime") or "normal").strip().lower()

        from app.services.emission_queue_service import (
            EmissionQueueService,
            format_iso_utc,
            is_transient_adn_error,
            is_transient_portal_error,
            utc_now_naive,
        )

        if req.transmitir and assinado_com_certificado:
            tentativas_envio = 1
            try:
                adn_client = AdnNfseClient(ambiente=ambiente, cert_pem=cert_pem, key_pem=key_pem)
                resultado_adn = await adn_client.emitir_dps(xml_assinado)
                if resultado_adn.get("dps_xml_assinado") and resultado_adn["dps_xml_assinado"] != xml_assinado:
                    xml_assinado = resultado_adn["dps_xml_assinado"]
                    xml_dps_path = cls._salvar_xml_disco(xml_assinado, "dps", f"{id_dps}.xml")
                if not resultado_adn.get("sucesso"):
                    sc = int(resultado_adn.get("status_code") or 0)
                    ultimo_erro_envio, erros_sefin_list = cls._extrair_erros_adn(
                        resultado_adn,
                        regime=regime_prest,
                    )
                    if is_transient_adn_error(sc, resultado_adn):
                        foi_para_contingencia = True
                    else:
                        foi_rejeitada = True
            except Exception as exc:
                ultimo_erro_envio = f"Falha de rede/conexão: {exc}"
                foi_para_contingencia = True
                resultado_adn = {
                    "sucesso": False,
                    "status_code": 0,
                    "erro_transporte": True,
                    "mensagem": f"Sem conexão com a Sefin/ADN. Nota salva na Fila de Contingência ({exc}).",
                }
        elif req.transmitir and not assinado_com_certificado and cls._client_pode_emitir_via_portal(client_db):
            if str(ambiente).strip().lower() != "producao":
                foi_para_contingencia = True
                ultimo_erro_envio = (
                    "Emissão via Portal Nacional (usuário e senha, sem certificado A1) está disponível "
                    "apenas no ambiente de produção."
                )
            else:
                tentativas_envio = 1
                dados_portal = cls._montar_dados_portal(
                    prestador=prestador,
                    tomador=tomador,
                    servico=servico,
                    tributacao_calc=tributacao_calc,
                    data_competencia=req.data_competencia,
                )
                resultado_adn = await cls._emitir_via_portal_nacional(client_db, dados_portal)
                if not resultado_adn.get("sucesso"):
                    sc_portal = int(resultado_adn.get("status_code") or 0)
                    ultimo_erro_envio = str(resultado_adn.get("mensagem") or "Falha na emissão via Portal Nacional.")
                    erros_sefin_list = list(resultado_adn.get("erros") or [])
                    portal_idr_falha = resultado_adn.get("idr")
                    if is_transient_portal_error(sc_portal, resultado_adn):
                        foi_para_contingencia = True
                        if resultado_adn.get("etapa") == "emitir":
                            portal_requires_reconciliation = True
                    else:
                        foi_rejeitada = True
        elif req.transmitir and not assinado_com_certificado:
            foi_para_contingencia = True
            if regime_prest == "mei":
                ultimo_erro_envio = (
                    "Configure o usuário (CNPJ) e senha do Portal Nacional no cadastro da empresa MEI "
                    "(ou um Certificado A1) para transmitir a NFS-e."
                )
            else:
                ultimo_erro_envio = "Aguardando certificado A1 para assinatura e transmissão."

        usar_emission_queue = bool(
            client_db is not None
            and (
                _from_queue_item is not None
                or bool(getattr(req, "queue_on_network_error", False))
            )
        )
        if foi_para_contingencia and usar_emission_queue:
            if client_db and not vai_via_portal and (client_db.ultimo_numero_dps or 0) < int(numero):
                client_db.ultimo_numero_dps = int(numero)
                db.add(client_db)
                db.commit()
            usa_canal_portal = bool(not assinado_com_certificado and cls._client_pode_emitir_via_portal(client_db))
            canal_fila = "portal_mei" if (vai_via_portal or usa_canal_portal) else "adn"
            permanent_reason = None
            if canal_fila == "portal_mei" and str(ambiente).strip().lower() != "producao":
                permanent_reason = ultimo_erro_envio
            elif not assinado_com_certificado and not cls._client_pode_emitir_via_portal(client_db):
                permanent_reason = ultimo_erro_envio
            q_item = EmissionQueueService.enqueue_from_emission_failure(
                db,
                req=req,
                client_db=client_db,
                current_user=current_user,
                channel=canal_fila,
                ambiente=ambiente,
                last_error=ultimo_erro_envio or "Falha temporária de comunicação com a Sefin/ADN.",
                last_http_status=int(resultado_adn.get("status_code") or 0),
                serie_dps=str(serie) if not vai_via_portal else None,
                dps_number=int(numero) if not vai_via_portal else None,
                id_dps=id_dps if not vai_via_portal else None,
                xml_dps_path=xml_dps_path if not vai_via_portal else None,
                portal_idr=portal_idr_falha,
                requires_reconciliation=portal_requires_reconciliation,
                queue_id=_from_queue_item.id if _from_queue_item is not None else req.queue_id,
                idempotency_key=req.idempotency_key,
                permanent_reason=permanent_reason,
            )
            return {
                "invoice_id": None,
                "queued": True,
                "queue_id": q_item.id,
                "queue_status": q_item.status,
                "next_retry_at": format_iso_utc(q_item.next_retry_at),
                "attempt_count": q_item.attempt_count,
                "max_attempts": q_item.max_attempts,
                "id_dps": id_dps,
                "chave_acesso": None,
                "status_nota": "fila_contingencia",
                "assinado_com_certificado": assinado_com_certificado,
                "canal_emissao": canal_fila,
                "validacao_xsd": validacao_pos,
                "tributacao": tributacao_calc,
                "xml_dps_path": xml_dps_path,
                "pdf_path": None,
                "xml_gerado": xml_bruto,
                "xml_assinado": xml_assinado,
                "envio_adn": resultado_adn,
                "email_enviado": None,
                "erros": erros_sefin_list,
                "ultimo_erro_envio": q_item.last_error,
                "tomador_documento": _clean_alnum(tomador.get("documento") or tomador.get("cnpj") or tomador.get("cpf") or "") or None,
                "tomador_nome": (tomador.get("razao_social") or tomador.get("nome") or "") or None,
            }

        emitida_via_portal = bool(resultado_adn.get("sucesso") and resultado_adn.get("canal") == "portal_nacional")
        chave_gerada = resultado_adn.get("chave_acesso") or id_dps.replace("DPS", "").ljust(50, "0")[:50]
        reforma = tributacao_calc.get("reforma_tributaria") or {}
        iss_info = tributacao_calc.get("iss") or {}

        if client_db and not vai_via_portal and (client_db.ultimo_numero_dps or 0) < int(numero):
            client_db.ultimo_numero_dps = int(numero)
            db.add(client_db)

        if resultado_adn.get("sucesso"):
            status_nota = "gerada"
        elif foi_para_contingencia:
            status_nota = "fila_contingencia"
        elif foi_rejeitada:
            status_nota = "rejeitada"
        else:
            status_nota = "dps_gerada"

        xml_nfse_path = None
        if resultado_adn.get("nfse_xml"):
            xml_nfse_path = cls._salvar_xml_disco(resultado_adn["nfse_xml"], "nfse", f"{chave_gerada}.xml")
        elif emitida_via_portal and resultado_adn.get("xml_path"):
            xml_nfse_path = resultado_adn["xml_path"]

        xml_principal_path = xml_nfse_path or xml_dps_path
        pdf_gerado_path = resultado_adn.get("pdf_path") if emitida_via_portal else None
        if not pdf_gerado_path and status_nota != "rejeitada":
            pdf_gerado_path = cls._gerar_pdf_danfse(xml_principal_path, chave_gerada, status="NORMAL")
        numero_nota = (cls._extrair_numero_nfse_da_chave(chave_gerada) if emitida_via_portal else None) or str(numero)

        existing_inv = db.query(Invoice).filter(Invoice.chave == chave_gerada).first()
        ch_substituida = clean_digits((req.substituicao or {}).get("chSubstda")) or None
        tomador_doc = _clean_alnum(tomador.get("documento") or tomador.get("cnpj") or tomador.get("cpf") or "")
        tomador_nome = tomador.get("razao_social") or tomador.get("nome") or ""
        tomador_email = req.email_destinatario or tomador.get("email") or ""

        payload_resumo = json.dumps(
            {
                "prestador": prestador,
                "tomador": tomador,
                "servico": servico,
                "ambiente": ambiente,
                "data_competencia": req.data_competencia,
            },
            ensure_ascii=False,
        )

        audit_uid, audit_uname = cls._resolve_audit_user(db, current_user)
        if not existing_inv:
            nova_nota = Invoice(
                client_id=client_db.id if client_db else None,
                numero=numero_nota,
                chave=chave_gerada,
                status=status_nota,
                tipo="emitidas",
                valor=float(tributacao_calc.get("valor_servicos") or 0.0),
                data_emissao=datetime.datetime.now(datetime.UTC),
                id_dps=id_dps,
                serie_dps=str(serie),
                numero_dps=int(numero),
                chave_substituida=ch_substituida,
                xml_dps_path=xml_dps_path,
                xml_path=xml_principal_path,
                pdf_path=pdf_gerado_path,
                valor_iss=float(iss_info.get("valor") or 0.0),
                valor_ibs=float(reforma.get("valor_ibs") or 0.0),
                valor_cbs=float(reforma.get("valor_cbs") or 0.0),
                valor_liquido=float(tributacao_calc.get("valor_liquido") or 0.0),
                c_trib_nac=clean_digits(servico.get("cTribNac") or "010101").zfill(6),
                c_nbs=clean_digits(servico.get("cNBS") or ""),
                c_class_trib=str(reforma.get("cClassTrib") or "000001"),
                cst_ibscbs=str(reforma.get("cst") or "000"),
                tomador_documento=tomador_doc or None,
                tomador_nome=tomador_nome or None,
                tomador_email=tomador_email or None,
                tentativas_envio=tentativas_envio,
                ultimo_erro_envio=ultimo_erro_envio,
                payload_dps_json=payload_resumo,
                created_by_user_id=audit_uid,
                created_by_username=audit_uname,
                ambiente=ambiente,
            )
            db.add(nova_nota)
            db.commit()
            db.refresh(nova_nota)
            invoice_obj = nova_nota
        else:
            existing_inv.status = status_nota
            existing_inv.xml_dps_path = xml_dps_path
            existing_inv.xml_path = xml_principal_path
            if pdf_gerado_path:
                existing_inv.pdf_path = pdf_gerado_path
            existing_inv.tentativas_envio = (existing_inv.tentativas_envio or 0) + tentativas_envio
            existing_inv.ultimo_erro_envio = ultimo_erro_envio
            if not existing_inv.ambiente:
                existing_inv.ambiente = ambiente
            if audit_uid and not existing_inv.created_by_user_id:
                existing_inv.created_by_user_id = audit_uid
            if audit_uname and not existing_inv.created_by_username:
                existing_inv.created_by_username = audit_uname
            db.commit()
            db.refresh(existing_inv)
            invoice_obj = existing_inv

        email_resultado = None
        deve_enviar_email = req.enviar_email or bool(client_db and client_db.enviar_email_automatico)
        if (
            status_nota == "gerada"
            and deve_enviar_email
            and client_db
            and tomador_email
            and EmailService.obter_config_smtp(client_db)
        ):
            try:
                email_resultado = EmailService.enviar_nfse_por_email(
                    client_db=client_db,
                    invoice=invoice_obj,
                    destinatario=tomador_email,
                )
            except Exception as exc:
                email_resultado = {"sucesso": False, "erro": str(exc)}

        # Sincroniza status na `emission_queue` quando a emissão veio de um rascunho/fila
        queue_item_sync = _from_queue_item
        if queue_item_sync is None and req.queue_id and client_db is not None:
            from app.models import EmissionQueue

            queue_item_sync = (
                db.query(EmissionQueue)
                .filter(EmissionQueue.id == int(req.queue_id), EmissionQueue.client_id == client_db.id)
                .first()
            )
        if queue_item_sync is not None:
            now_q = utc_now_naive()
            if status_nota == "gerada":
                queue_item_sync.status = "sent"
                queue_item_sync.invoice_id = invoice_obj.id
                queue_item_sync.sent_at = now_q
                queue_item_sync.next_retry_at = None
                queue_item_sync.last_error = None
                queue_item_sync.locked_by = None
                queue_item_sync.locked_at = None
                queue_item_sync.updated_at = now_q
                db.commit()
            elif foi_rejeitada and _from_queue_item is not None:
                queue_item_sync.status = "failed_permanent"
                queue_item_sync.attempt_count = int(queue_item_sync.attempt_count or 0) + 1
                queue_item_sync.last_error = ultimo_erro_envio or "Nota rejeitada pela Sefin/Portal Nacional."
                queue_item_sync.last_http_status = int(resultado_adn.get("status_code") or 400)
                queue_item_sync.next_retry_at = None
                queue_item_sync.locked_by = None
                queue_item_sync.locked_at = None
                queue_item_sync.updated_at = now_q
                db.commit()

        return {
            "invoice_id": invoice_obj.id,
            "queued": False,
            "queue_id": queue_item_sync.id if queue_item_sync is not None else None,
            "id_dps": id_dps,
            "chave_acesso": chave_gerada,
            "status_nota": status_nota,
            "assinado_com_certificado": assinado_com_certificado,
            "canal_emissao": "portal_nacional" if emitida_via_portal else ("adn" if assinado_com_certificado else None),
            "validacao_xsd": validacao_pos,
            "tributacao": tributacao_calc,
            "xml_dps_path": xml_dps_path,
            "pdf_path": invoice_obj.pdf_path,
            "xml_gerado": xml_bruto,
            "xml_assinado": xml_assinado,
            "envio_adn": resultado_adn,
            "email_enviado": email_resultado,
            "erros": erros_sefin_list,
            "ultimo_erro_envio": ultimo_erro_envio,
            "tomador_documento": tomador_doc or None,
            "tomador_nome": tomador_nome or None,
        }

    @classmethod
    async def emitir_dps_lote(
        cls,
        db: Session,
        req: EmitirDpsLoteRequest,
        current_user: Optional[User] = None,
    ) -> Dict[str, Any]:
        """Emite múltiplas DPS sequencialmente para o mesmo prestador, consolidando o resultado."""
        resultados: List[Dict[str, Any]] = []
        autorizadas = 0
        fila_contingencia = 0
        geradas_offline = 0
        erros = 0

        for idx, item in enumerate(req.itens, start=1):
            toma_dict = dict(item.tomador or {})
            toma_doc_fallback = (
                _clean_alnum(toma_dict.get("documento") or toma_dict.get("cnpj") or toma_dict.get("cpf") or "")
                or None
            )
            toma_nome_fallback = toma_dict.get("razao_social") or toma_dict.get("nome") or None
            item_req = EmitirDpsRequest(
                client_id=req.client_id,
                customer_id=item.customer_id,
                service_item_id=item.service_item_id,
                ambiente=req.ambiente,
                tomador=toma_dict,
                servico=dict(item.servico or {}),
                tributacao=item.tributacao,
                serie_dps=item.serie_dps or req.serie_dps or "900",
                numero_dps=item.numero_dps,
                data_competencia=item.data_competencia or req.data_competencia,
                incluir_ibscbs=item.incluir_ibscbs if item.incluir_ibscbs is not None else req.incluir_ibscbs,
                transmitir=req.transmitir,
                enviar_email=item.enviar_email if item.enviar_email is not None else req.enviar_email,
                email_destinatario=item.email_destinatario,
            )
            try:
                res = await cls.emitir_dps(db=db, req=item_req, current_user=current_user)
                status_nota = res.get("status_nota", "dps_gerada")
                if status_nota == "gerada":
                    autorizadas += 1
                elif status_nota == "fila_contingencia":
                    fila_contingencia += 1
                elif status_nota == "rejeitada":
                    erros += 1
                else:
                    geradas_offline += 1
                resultados.append(
                    {
                        "indice": idx,
                        "sucesso": status_nota != "rejeitada",
                        "customer_id": item.customer_id,
                        "service_item_id": item.service_item_id,
                        "tomador_documento": res.get("tomador_documento") or toma_doc_fallback,
                        "tomador_nome": res.get("tomador_nome") or toma_nome_fallback,
                        "invoice_id": res.get("invoice_id"),
                        "id_dps": res.get("id_dps"),
                        "chave_acesso": res.get("chave_acesso"),
                        "status_nota": status_nota,
                        "valor_servicos": (res.get("tributacao") or {}).get("valor_servicos"),
                        "valor_liquido": (res.get("tributacao") or {}).get("valor_liquido"),
                        "erro": res.get("ultimo_erro_envio"),
                        "erros": res.get("erros") or [],
                    }
                )
            except HTTPException as exc:
                db.rollback()
                erros += 1
                resultados.append(
                    {
                        "indice": idx,
                        "sucesso": False,
                        "status_nota": "erro",
                        "customer_id": item.customer_id,
                        "service_item_id": item.service_item_id,
                        "tomador_documento": toma_doc_fallback,
                        "tomador_nome": toma_nome_fallback,
                        "erro": exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail, ensure_ascii=False),
                    }
                )
            except Exception as exc:
                db.rollback()
                erros += 1
                resultados.append(
                    {
                        "indice": idx,
                        "sucesso": False,
                        "status_nota": "erro",
                        "customer_id": item.customer_id,
                        "service_item_id": item.service_item_id,
                        "tomador_documento": toma_doc_fallback,
                        "tomador_nome": toma_nome_fallback,
                        "erro": str(exc),
                    }
                )

        return {
            "total": len(req.itens),
            "autorizadas": autorizadas,
            "fila_contingencia": fila_contingencia,
            "geradas_offline": geradas_offline,
            "erros": erros,
            "resultados": resultados,
        }

    @classmethod
    async def cancelar_nfse(cls, db: Session, req: CancelarNfseRequest) -> Dict[str, Any]:
        invoice_db: Optional[Invoice] = None
        if req.invoice_id is not None:
            invoice_db = db.query(Invoice).filter(Invoice.id == req.invoice_id).first()
            if not invoice_db:
                raise HTTPException(status_code=404, detail=f"Nota fiscal ID {req.invoice_id} não encontrada.")
        if not invoice_db and req.chave_nfse:
            chave_busca = _clean_alnum(req.chave_nfse)
            invoice_db = db.query(Invoice).filter(Invoice.chave == chave_busca).first()

        if invoice_db:
            if req.client_id is not None and invoice_db.client_id is not None and int(invoice_db.client_id) != int(req.client_id):
                raise HTTPException(
                    status_code=400,
                    detail="A nota fiscal informada não pertence à empresa (client_id) selecionada.",
                )
            if req.chave_nfse and invoice_db.chave and _clean_alnum(req.chave_nfse) != _clean_alnum(invoice_db.chave):
                raise HTTPException(
                    status_code=400,
                    detail="A chave da NFS-e informada diverge da nota fiscal localizada no banco.",
                )

        effective_client_id = req.client_id or (invoice_db.client_id if invoice_db else None)
        ambiente_efetivo = req.ambiente or (invoice_db.ambiente if invoice_db and invoice_db.ambiente else "")
        client_db, prestador, signer, ambiente = cls._resolver_prestador_e_certificado(
            db=db,
            client_id=effective_client_id,
            prestador_payload=None,
            cert_b64=req.certificado_pfx_b64,
            cert_password=req.senha_certificado,
            ambiente_req=ambiente_efetivo,
        )
        if not req.ambiente and signer is None and cls._client_pode_emitir_via_portal(client_db):
            ambiente = "producao"
            prestador["ambiente"] = "producao"

        doc_autor = _clean_alnum(req.documento_autor or prestador.get("cnpj") or "")
        if not doc_autor:
            raise HTTPException(
                status_code=400,
                detail="Informe 'documento_autor' (CNPJ/CPF) ou 'client_id' para identificar o autor do cancelamento.",
            )

        try:
            xml_bruto = build_evento_cancelamento_xml(
                chave_nfse=req.chave_nfse,
                documento_autor=doc_autor,
                motivo_codigo=req.motivo_codigo,
                motivo_descricao=req.motivo_descricao,
                ambiente=1 if ambiente == "producao" else 2,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        validacao_pre = XsdValidator.validar_evento(xml_bruto)
        if not validacao_pre["valido"]:
            raise HTTPException(
                status_code=422,
                detail={
                    "mensagem": "XML do evento de cancelamento falhou na validação XSD v1.01.",
                    "erros": validacao_pre["erros"],
                },
            )

        cert_pem = None
        key_pem = None
        xml_assinado = xml_bruto
        assinado_com_certificado = False

        if signer is not None:
            xml_assinado = signer.sign_xml(xml_bruto, tag_to_sign="infPedReg")
            cert_pem = signer.get_pem_certificate()
            key_pem = signer.get_pem_private_key()
            assinado_com_certificado = True

        validacao_pos = XsdValidator.validar_evento(xml_assinado)
        chave_limpa = _clean_alnum(req.chave_nfse)
        xml_evento_path = cls._salvar_xml_disco(xml_assinado, "eventos", f"PRE{chave_limpa}101101.xml")

        resultado_adn: Dict[str, Any] = {
            "sucesso": False,
            "status_code": 0,
            "mensagem": "Evento de cancelamento gerado e validado localmente (modo simulação ou transmitir=False).",
        }
        canal_cancelamento: Optional[str] = None
        if req.transmitir and assinado_com_certificado:
            canal_cancelamento = "adn"
            try:
                adn_client = AdnNfseClient(ambiente=ambiente, cert_pem=cert_pem, key_pem=key_pem)
                resultado_adn = await adn_client.enviar_evento(xml_assinado, chave_nfse=chave_limpa)
            except Exception as exc:
                resultado_adn = {
                    "sucesso": False,
                    "status_code": 0,
                    "erro_transporte": True,
                    "mensagem": f"Falha de rede/conexão ao transmitir cancelamento ao ADN: {exc}",
                    "erro": str(exc),
                }
        elif req.transmitir and not assinado_com_certificado and cls._client_pode_emitir_via_portal(client_db):
            canal_cancelamento = "portal_nacional"
            if str(ambiente).strip().lower() != "producao":
                resultado_adn = {
                    "sucesso": False,
                    "canal": "portal_nacional",
                    "status_code": 400,
                    "mensagem": (
                        "Cancelamento via Portal Nacional (usuário e senha, sem certificado A1) está disponível "
                        "apenas no ambiente de produção."
                    ),
                }
            else:
                resultado_adn = await cls._cancelar_via_portal_nacional(
                    client_db=client_db,
                    chave_acesso=chave_limpa,
                    motivo_codigo=str(req.motivo_codigo),
                    justificativa=req.motivo_descricao,
                )
        elif req.transmitir and not assinado_com_certificado:
            regime_canc = str(prestador.get("regime") or "normal").strip().lower()
            resultado_adn = {
                "sucesso": False,
                "status_code": 0,
                "mensagem": (
                    "Configure o usuário (CNPJ) e senha do Portal Nacional no cadastro da empresa MEI "
                    "(ou um Certificado A1) para transmitir o cancelamento."
                    if regime_canc == "mei"
                    else "Certificado A1 (.pfx) não configurado ou não informado para transmitir o cancelamento."
                ),
            }

        if invoice_db and (not req.transmitir or resultado_adn.get("sucesso")):
            invoice_db.status = "cancelada"
            invoice_db.motivo_cancelamento = f"[{req.motivo_codigo}] {req.motivo_descricao}"
            invoice_db.data_cancelamento = datetime.datetime.now(datetime.UTC)
            invoice_db.xml_evento_path = xml_evento_path
            if invoice_db.xml_path or invoice_db.xml_dps_path:
                pdf_canc = cls._gerar_pdf_danfse(
                    invoice_db.xml_path or invoice_db.xml_dps_path,
                    chave_limpa or str(invoice_db.id),
                    status="CANCELADA",
                )
                if pdf_canc:
                    invoice_db.pdf_path = pdf_canc
            db.add(invoice_db)
            try:
                from app.services.treasury_service import tratar_cancelamento_nota_tesouraria

                tratar_cancelamento_nota_tesouraria(db, invoice_db.id, ator_username="adn_cancel")
            except Exception:
                pass

            # Sincroniza eventual item de BatchImport vinculado (mantém contadores coerentes)
            from app.models import BatchImport, BatchImportItem
            from app.services.batch_emission.validator import recompute_batch_counters

            linked_items = db.query(BatchImportItem).filter(BatchImportItem.invoice_id == invoice_db.id).all()
            touched_batches: set[str] = set()
            for item in linked_items:
                item.status = "CANCELLED"
                item.last_error = f"Estornada via e101101: {invoice_db.motivo_cancelamento}"
                db.add(item)
                if item.batch_id:
                    touched_batches.add(item.batch_id)
            db.flush()
            for bid in touched_batches:
                batch_obj = db.query(BatchImport).filter(BatchImport.id == bid).first()
                if batch_obj is not None:
                    recompute_batch_counters(db, batch_obj)
            db.commit()

        return {
            "chave_nfse": chave_limpa,
            "invoice_id": invoice_db.id if invoice_db else None,
            "assinado_com_certificado": assinado_com_certificado,
            "canal_cancelamento": canal_cancelamento,
            "validacao_xsd": validacao_pos,
            "xml_evento_path": xml_evento_path,
            "xml_evento": xml_bruto,
            "xml_assinado": xml_assinado,
            "retorno_adn": resultado_adn,
        }

    @classmethod
    async def substituir_nfse(
        cls,
        db: Session,
        req: SubstituirNfseRequest,
        current_user: Optional[User] = None,
    ) -> Dict[str, Any]:
        invoice_orig: Optional[Invoice] = None
        if req.invoice_id_substituida is not None:
            invoice_orig = db.query(Invoice).filter(Invoice.id == req.invoice_id_substituida).first()
            if not invoice_orig:
                raise HTTPException(
                    status_code=404,
                    detail=f"Nota fiscal original ID {req.invoice_id_substituida} não encontrada.",
                )
        if not invoice_orig and req.chave_nfse_substituida:
            chave_orig_busca = _clean_alnum(req.chave_nfse_substituida)
            invoice_orig = db.query(Invoice).filter(Invoice.chave == chave_orig_busca).first()

        if invoice_orig:
            if req.client_id is not None and invoice_orig.client_id is not None and int(invoice_orig.client_id) != int(req.client_id):
                raise HTTPException(
                    status_code=400,
                    detail="A nota fiscal original não pertence à empresa (client_id) selecionada.",
                )
            if (
                req.chave_nfse_substituida
                and invoice_orig.chave
                and _clean_alnum(req.chave_nfse_substituida) != _clean_alnum(invoice_orig.chave)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="A chave da NFS-e a substituir diverge da nota fiscal original localizada no banco.",
                )

        effective_client_id = req.client_id or (invoice_orig.client_id if invoice_orig else None)
        client_db, prestador, signer, ambiente = cls._resolver_prestador_e_certificado(
            db=db,
            client_id=effective_client_id,
            prestador_payload=req.prestador,
            cert_b64=req.certificado_pfx_b64,
            cert_password=req.senha_certificado,
            ambiente_req=req.ambiente,
        )

        chave_orig = _clean_alnum(req.chave_nfse_substituida)
        if len(chave_orig) != 50:
            raise HTTPException(
                status_code=400,
                detail=f"Chave da NFS-e a ser substituída deve conter 50 dígitos (informado: {len(chave_orig)}).",
            )

        substituicao_dict = {
            "chSubstda": chave_orig,
            "cMotivo": str(req.motivo_codigo).zfill(2),
            "xMotivo": req.motivo_descricao,
        }

        tomador_dict = dict(req.tomador or {})
        servico_dict = dict(req.servico or {})
        servico_dict.setdefault("codigo_municipio_prestacao", prestador.get("codigo_municipio") or "3201308")

        tributacao_calc = cls._calcular_tributacao_se_necessario(
            prestador=prestador,
            servico=servico_dict,
            tributacao_informada=req.tributacao,
            data_competencia=req.data_competencia,
        )

        serie, numero, id_dps, xml_dps_bruto = cls._prevalidar_e_construir_dps(
            db=db,
            client_db=client_db,
            prestador=prestador,
            tomador=tomador_dict,
            intermediario=req.intermediario,
            servico=servico_dict,
            tributacao_calc=tributacao_calc,
            req_serie=req.serie_dps,
            req_numero=req.numero_dps,
            data_competencia=req.data_competencia,
            ambiente=ambiente,
            substituicao=substituicao_dict,
            incluir_ibscbs=req.incluir_ibscbs,
            xsd_error_title="XML da DPS substituta falhou na validação XSD v1.01.",
        )

        cert_pem = None
        key_pem = None
        xml_dps_assinado = xml_dps_bruto
        assinado_com_certificado = False

        if signer is not None:
            xml_dps_assinado = signer.sign_xml(xml_dps_bruto, tag_to_sign="infDPS")
            cert_pem = signer.get_pem_certificate()
            key_pem = signer.get_pem_private_key()
            assinado_com_certificado = True

        validacao_dps_pos = XsdValidator.validar_dps(xml_dps_assinado)
        xml_dps_path = cls._salvar_xml_disco(xml_dps_assinado, "dps", f"{id_dps}_subst.xml")

        resultado_adn: Dict[str, Any] = {
            "sucesso": False,
            "status_code": 0,
            "mensagem": "DPS de substituição gerada e validada localmente (modo simulação ou transmitir=False).",
        }
        tentativas_envio = 0
        ultimo_erro_envio: Optional[str] = None
        erros_sefin_list: List[Any] = []
        foi_contingencia = False
        foi_rejeitada = False
        regime_prest = str(prestador.get("regime") or "normal").strip().lower()

        if req.transmitir and assinado_com_certificado:
            tentativas_envio = 1
            try:
                adn_client = AdnNfseClient(ambiente=ambiente, cert_pem=cert_pem, key_pem=key_pem)
                resultado_adn = await adn_client.emitir_dps(xml_dps_assinado)
                if resultado_adn.get("dps_xml_assinado") and resultado_adn["dps_xml_assinado"] != xml_dps_assinado:
                    xml_dps_assinado = resultado_adn["dps_xml_assinado"]
                    xml_dps_path = cls._salvar_xml_disco(xml_dps_assinado, "dps", f"{id_dps}_subst.xml")
                if not resultado_adn.get("sucesso"):
                    sc = int(resultado_adn.get("status_code") or 0)
                    has_transport_err = bool(resultado_adn.get("erro") or resultado_adn.get("erro_transporte"))
                    ultimo_erro_envio, erros_sefin_list = cls._extrair_erros_adn(
                        resultado_adn,
                        regime=regime_prest,
                    )
                    if sc == 0 or sc >= 500 or has_transport_err:
                        foi_contingencia = True
                    else:
                        foi_rejeitada = True
            except Exception as exc:
                foi_contingencia = True
                ultimo_erro_envio = f"Falha de rede/conexão na substituição: {exc}"
                resultado_adn = {
                    "sucesso": False,
                    "status_code": 0,
                    "erro_transporte": True,
                    "mensagem": f"Falha de rede/conexão ao substituir no ADN: {exc}",
                    "erro": str(exc),
                }
        elif req.transmitir and not assinado_com_certificado:
            foi_contingencia = True
            ultimo_erro_envio = "Aguardando certificado A1 para assinatura e transmissão da DPS substituta."
            resultado_adn = {
                "sucesso": False,
                "status_code": 0,
                "mensagem": ultimo_erro_envio,
            }

        chave_substituta = (
            resultado_adn.get("chave_acesso")
            or (_clean_alnum(req.chave_nfse_substituta_evento) if req.chave_nfse_substituta_evento else None)
            or id_dps.replace("DPS", "").ljust(50, "0")[:50]
        )

        doc_autor = _clean_alnum(prestador.get("cnpj") or prestador.get("cpf") or "")
        xml_evento_e105102 = None
        validacao_evento_e105102 = None
        xml_evento_path = None

        if len(doc_autor) in (11, 14) and len(chave_substituta) == 50:
            xml_evt_bruto = build_evento_substituicao_xml(
                chave_nfse_substituida=chave_orig,
                chave_nfse_substituta=chave_substituta,
                documento_autor=doc_autor,
                motivo_codigo=str(req.motivo_codigo).zfill(2),
                motivo_descricao=req.motivo_descricao,
                ambiente=1 if ambiente == "producao" else 2,
            )
            if signer is not None:
                xml_evento_e105102 = signer.sign_xml(xml_evt_bruto, tag_to_sign="infPedReg")
            else:
                xml_evento_e105102 = xml_evt_bruto
            validacao_evento_e105102 = XsdValidator.validar_evento(xml_evento_e105102)
            xml_evento_path = cls._salvar_xml_disco(xml_evento_e105102, "eventos", f"PRE{chave_orig}105102.xml")

        if resultado_adn.get("sucesso"):
            status_subst = "gerada"
        elif foi_contingencia:
            status_subst = "fila_contingencia"
        elif foi_rejeitada:
            status_subst = "rejeitada"
        else:
            status_subst = "dps_gerada"

        xml_nfse_path = None
        if resultado_adn.get("nfse_xml"):
            xml_nfse_path = cls._salvar_xml_disco(resultado_adn["nfse_xml"], "nfse", f"{chave_substituta}.xml")

        xml_principal_path = xml_nfse_path or xml_dps_path
        pdf_gerado_path = (
            cls._gerar_pdf_danfse(xml_principal_path, chave_substituta, status="NORMAL")
            if status_subst != "rejeitada"
            else None
        )

        if invoice_orig and (not req.transmitir or resultado_adn.get("sucesso")):
            invoice_orig.status = "substituida"
            invoice_orig.chave_substituta = chave_substituta
            invoice_orig.motivo_cancelamento = f"[Substituição {req.motivo_codigo}] {req.motivo_descricao}"
            invoice_orig.data_cancelamento = datetime.datetime.now(datetime.UTC)
            invoice_orig.xml_evento_path = xml_evento_path
            db.add(invoice_orig)

        if client_db and (client_db.ultimo_numero_dps or 0) < int(numero):
            client_db.ultimo_numero_dps = int(numero)
            db.add(client_db)

        reforma = tributacao_calc.get("reforma_tributaria") or {}
        iss_info = tributacao_calc.get("iss") or {}
        tomador_doc = _clean_alnum(tomador_dict.get("documento") or tomador_dict.get("cnpj") or tomador_dict.get("cpf") or "")
        tomador_nome = tomador_dict.get("razao_social") or tomador_dict.get("nome") or ""
        tomador_email = tomador_dict.get("email") or ""
        payload_resumo = json.dumps(
            {
                "prestador": prestador,
                "tomador": tomador_dict,
                "servico": servico_dict,
                "ambiente": ambiente,
                "data_competencia": req.data_competencia,
                "substituicao": substituicao_dict,
            },
            ensure_ascii=False,
        )

        nova_nota = db.query(Invoice).filter(Invoice.chave == chave_substituta).first()
        audit_uid, audit_uname = cls._resolve_audit_user(db, current_user)
        if not nova_nota:
            nova_nota = Invoice(
                client_id=client_db.id if client_db else None,
                numero=str(numero),
                chave=chave_substituta,
                status=status_subst,
                tipo="emitidas",
                valor=float(tributacao_calc.get("valor_servicos") or 0.0),
                data_emissao=datetime.datetime.now(datetime.UTC),
                id_dps=id_dps,
                serie_dps=str(serie),
                numero_dps=int(numero),
                chave_substituida=chave_orig,
                xml_dps_path=xml_dps_path,
                xml_path=xml_principal_path,
                pdf_path=pdf_gerado_path,
                valor_iss=float(iss_info.get("valor") or 0.0),
                valor_ibs=float(reforma.get("valor_ibs") or 0.0),
                valor_cbs=float(reforma.get("valor_cbs") or 0.0),
                valor_liquido=float(tributacao_calc.get("valor_liquido") or 0.0),
                c_trib_nac=clean_digits(servico_dict.get("cTribNac") or "010101").zfill(6),
                c_nbs=clean_digits(servico_dict.get("cNBS") or ""),
                c_class_trib=str(reforma.get("cClassTrib") or "000001"),
                cst_ibscbs=str(reforma.get("cst") or "000"),
                tomador_documento=tomador_doc or None,
                tomador_nome=tomador_nome or None,
                tomador_email=tomador_email or None,
                tentativas_envio=tentativas_envio,
                ultimo_erro_envio=ultimo_erro_envio,
                payload_dps_json=payload_resumo,
                created_by_user_id=audit_uid,
                created_by_username=audit_uname,
                ambiente=ambiente,
            )
            db.add(nova_nota)
        else:
            nova_nota.status = status_subst
            nova_nota.xml_dps_path = xml_dps_path
            nova_nota.xml_path = xml_principal_path
            if pdf_gerado_path:
                nova_nota.pdf_path = pdf_gerado_path
            nova_nota.tentativas_envio = (nova_nota.tentativas_envio or 0) + tentativas_envio
            nova_nota.ultimo_erro_envio = ultimo_erro_envio
            nova_nota.payload_dps_json = payload_resumo
            if not nova_nota.ambiente:
                nova_nota.ambiente = ambiente
            db.add(nova_nota)

        db.commit()
        db.refresh(nova_nota)

        return {
            "invoice_id_substituida": invoice_orig.id if invoice_orig else None,
            "invoice_id_substituta": nova_nota.id,
            "chave_nfse_substituida": chave_orig,
            "chave_nfse_substituta": chave_substituta,
            "id_dps_substituta": id_dps,
            "status_nota": status_subst,
            "assinado_com_certificado": assinado_com_certificado,
            "validacao_xsd_dps": validacao_dps_pos,
            "validacao_xsd_evento_e105102": validacao_evento_e105102,
            "tributacao": tributacao_calc,
            "xml_dps_path": xml_dps_path,
            "xml_path": xml_principal_path,
            "pdf_path": nova_nota.pdf_path,
            "xml_dps_substituta": xml_dps_assinado,
            "xml_evento_e105102": xml_evento_e105102,
            "envio_adn": resultado_adn,
            "erros": erros_sefin_list,
            "ultimo_erro_envio": ultimo_erro_envio,
        }

    @staticmethod
    async def consultar_parametros_municipais(cod_ibge: str, ambiente: str = "homologacao") -> Dict[str, Any]:
        client = AdnNfseClient(ambiente=ambiente)
        return await client.consultar_parametros_municipais(cod_ibge)

    # ==========================================================================
    # 5. Fila de Contingência Offline, Envio de E-mail e Cofre ADN (DistDFe/NSU)
    # ==========================================================================

    @staticmethod
    def listar_fila_contingencia(
        db: Session,
        client_id: Optional[int] = None,
        allowed_client_ids: Optional[List[int]] = None,
    ) -> List[Invoice]:
        query = db.query(Invoice).filter(Invoice.status.in_(["dps_gerada", "fila_contingencia"]))
        if client_id is not None:
            query = query.filter(Invoice.client_id == client_id)
        elif allowed_client_ids is not None:
            if not allowed_client_ids:
                query = query.filter(sa_false())
            else:
                query = query.filter(Invoice.client_id.in_(allowed_client_ids))
        return query.order_by(Invoice.data_emissao.desc()).all()

    @staticmethod
    def cancelar_item_fila_contingencia(db: Session, invoice_id: int) -> Dict[str, Any]:
        """Cancela e remove uma DPS ainda pendente da fila de contingência, sincronizando itens de lote."""
        from app.models import BatchImport, BatchImportItem
        from app.services.batch_emission.validator import recompute_batch_counters

        inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not inv:
            raise HTTPException(status_code=404, detail="Nota pendente não encontrada na fila.")
        if (inv.status or "") not in {"dps_gerada", "fila_contingencia", "rejeitada"}:
            raise HTTPException(
                status_code=409,
                detail="Esta nota já foi autorizada/processada; utilize o cancelamento fiscal (e101101).",
            )

        linked_items = db.query(BatchImportItem).filter(BatchImportItem.invoice_id == invoice_id).all()
        affected_batch_ids = set()
        for item in linked_items:
            affected_batch_ids.add(item.batch_id)
            item.invoice_id = None
            item.status = "CANCELLED"
            item.last_error = "Cancelada e removida da fila de contingência."
            db.add(item)

        db.flush()
        for b_id in affected_batch_ids:
            b_obj = db.query(BatchImport).filter(BatchImport.id == b_id).first()
            if b_obj:
                recompute_batch_counters(db, b_obj)

        db.delete(inv)
        db.commit()
        return {
            "deleted_invoice_id": invoice_id,
            "updated_batches": sorted(affected_batch_ids),
        }

    @classmethod
    async def reenviar_fila_contingencia(
        cls,
        db: Session,
        req: ReenviarFilaRequest,
        allowed_client_ids: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        query = db.query(Invoice.id).filter(Invoice.status.in_(["dps_gerada", "fila_contingencia"]))
        if req.client_id is not None:
            query = query.filter(Invoice.client_id == req.client_id)
        elif allowed_client_ids is not None:
            if not allowed_client_ids:
                query = query.filter(sa_false())
            else:
                query = query.filter(Invoice.client_id.in_(allowed_client_ids))
        if req.invoice_ids:
            query = query.filter(Invoice.id.in_(req.invoice_ids))

        pending_ids = [int(row[0]) for row in query.order_by(Invoice.id.asc()).all()]
        db.rollback()

        processadas: List[Dict[str, Any]] = []
        autorizadas = 0
        falhas = 0

        for inv_id in pending_ids:
            inv = db.query(Invoice).filter(Invoice.id == inv_id).first()
            if not inv or (inv.status or "") not in {"dps_gerada", "fila_contingencia"}:
                db.rollback()
                continue

            resolved_dps = resolve_storage_path(inv.xml_dps_path, kind="downloads") if inv.xml_dps_path else None
            if not resolved_dps or not resolved_dps.exists():
                inv.ultimo_erro_envio = "Arquivo XML da DPS não encontrado no disco."
                cls._sincronizar_batch_items_para_invoice(
                    db,
                    inv,
                    last_error=inv.ultimo_erro_envio,
                    attempts=inv.tentativas_envio,
                )
                db.add(inv)
                db.commit()
                falhas += 1
                processadas.append({"invoice_id": inv_id, "sucesso": False, "erro": inv.ultimo_erro_envio})
                continue

            client_db, prestador, signer, ambiente = cls._resolver_prestador_e_certificado(
                db=db,
                client_id=inv.client_id,
                prestador_payload=None,
                cert_b64=None,
                cert_password=None,
                ambiente_req=inv.ambiente or "",
            )
            if signer is None and cls._client_pode_emitir_via_portal(client_db):
                # Reenvio de DPS legada/contingência para MEI/Portal Nacional sem Certificado A1
                if str(ambiente).strip().lower() != "producao":
                    inv.ultimo_erro_envio = (
                        "Reenvio via Portal Nacional (usuário e senha, sem Certificado A1) requer ambiente Produção. "
                        "Altere o Ambiente Padrão da empresa para Produção ou cancele esta DPS de teste."
                    )
                    cls._sincronizar_batch_items_para_invoice(
                        db,
                        inv,
                        last_error=inv.ultimo_erro_envio,
                        attempts=inv.tentativas_envio,
                    )
                    db.add(inv)
                    db.commit()
                    falhas += 1
                    processadas.append({"invoice_id": inv_id, "sucesso": False, "erro": inv.ultimo_erro_envio})
                    continue

                xml_content = resolved_dps.read_text(encoding="utf-8")
                tomador_portal: Dict[str, Any] = {}
                servico_portal: Dict[str, Any] = {
                    "codigo_municipio_prestacao": prestador.get("codigo_municipio") or "3201308",
                    "cTribNac": "010701",
                    "descricao": "Serviço prestado",
                    "valor": float(inv.valor or 0.0),
                }
                comp_ref = getattr(inv, "data_competencia", None) or getattr(inv, "data_emissao", None)
                comp_portal = (
                    comp_ref.date().isoformat()
                    if isinstance(comp_ref, datetime.datetime)
                    else (comp_ref.isoformat()[:10] if hasattr(comp_ref, "isoformat") else datetime.date.today().isoformat())
                )
                try:
                    import xml.etree.ElementTree as _ET

                    root_dps = _ET.fromstring(xml_content)

                    def _xml_val(parent: Any, tag_name: str) -> str:
                        for el in parent.iter():
                            if el.tag.split("}")[-1] == tag_name and el.text and el.text.strip():
                                return el.text.strip()
                        return ""

                    d_comp = _xml_val(root_dps, "dCompet")
                    if d_comp:
                        comp_portal = d_comp[:10]
                    c_trib = _xml_val(root_dps, "cTribNac")
                    if c_trib:
                        servico_portal["cTribNac"] = c_trib
                    c_nbs = _xml_val(root_dps, "cNBS")
                    if c_nbs:
                        servico_portal["cNBS"] = c_nbs
                    x_desc = _xml_val(root_dps, "xDescServ")
                    if x_desc:
                        servico_portal["descricao"] = x_desc
                    c_loc = _xml_val(root_dps, "cLocPrestacao")
                    if c_loc:
                        servico_portal["codigo_municipio_prestacao"] = c_loc
                    v_serv = _xml_val(root_dps, "vServ")
                    if v_serv:
                        servico_portal["valor"] = float(v_serv.replace(",", "."))
                    x_inf = _xml_val(root_dps, "xInfComp")
                    if x_inf:
                        servico_portal["informacoes_complementares"] = x_inf

                    toma_node = next((el for el in root_dps.iter() if el.tag.split("}")[-1] == "toma"), None)
                    if toma_node is not None:
                        t_doc = _xml_val(toma_node, "CNPJ") or _xml_val(toma_node, "CPF")
                        t_nome = _xml_val(toma_node, "xNome")
                        if t_doc:
                            tomador_portal["documento"] = t_doc
                        if t_nome:
                            tomador_portal["razao_social"] = t_nome
                except Exception:
                    if inv.tomador_documento:
                        tomador_portal["documento"] = inv.tomador_documento
                    if inv.tomador_nome:
                        tomador_portal["razao_social"] = inv.tomador_nome

                dados_portal = cls._montar_dados_portal(
                    prestador=prestador,
                    tomador=tomador_portal,
                    servico=servico_portal,
                    tributacao_calc={"valor_servicos": servico_portal["valor"]},
                    data_competencia=comp_portal,
                )
                db.rollback()
                res_portal = await cls._emitir_via_portal_nacional(client_db, dados_portal)
                inv = db.query(Invoice).filter(Invoice.id == inv_id).first()
                if not inv:
                    continue
                inv.tentativas_envio = (inv.tentativas_envio or 0) + 1
                if res_portal.get("sucesso"):
                    chave_portal = _clean_alnum(res_portal.get("chave_acesso") or "") or inv.chave
                    inv.status = "gerada"
                    inv.chave = chave_portal
                    inv.numero = cls._extrair_numero_nfse_da_chave(chave_portal) or inv.numero
                    if res_portal.get("xml_path"):
                        inv.xml_path = res_portal["xml_path"]
                    if res_portal.get("pdf_path"):
                        inv.pdf_path = res_portal["pdf_path"]
                    inv.ultimo_erro_envio = None
                    cls._sincronizar_batch_items_para_invoice(
                        db,
                        inv,
                        item_status="AUTHORIZED",
                        last_error=None,
                        attempts=inv.tentativas_envio,
                        chave_acesso=chave_portal,
                    )
                    db.add(inv)
                    db.commit()
                    autorizadas += 1
                    processadas.append(
                        {
                            "invoice_id": inv_id,
                            "sucesso": True,
                            "chave_acesso": chave_portal,
                            "canal_emissao": "portal_nacional",
                        }
                    )
                else:
                    inv.ultimo_erro_envio = str(res_portal.get("mensagem") or "Falha ao reenviar via Portal Nacional.")
                    if int(res_portal.get("status_code") or 0) in (400, 401, 422):
                        inv.status = "rejeitada"
                    cls._sincronizar_batch_items_para_invoice(
                        db,
                        inv,
                        item_status="REJECTED" if inv.status == "rejeitada" else "RETRY",
                        last_error=inv.ultimo_erro_envio,
                        attempts=inv.tentativas_envio,
                    )
                    db.add(inv)
                    db.commit()
                    falhas += 1
                    processadas.append({"invoice_id": inv_id, "sucesso": False, "erro": inv.ultimo_erro_envio})
                continue

            if signer is None:
                regime_p = str((prestador or {}).get("regime") or "normal").strip().lower()
                inv.ultimo_erro_envio = (
                    "Configure o usuário (CNPJ) e senha do Portal Nacional no cadastro do MEI (ou um Certificado A1) para reenviar."
                    if regime_p == "mei"
                    else "Prestador não possui Certificado A1 configurado para reenvio."
                )
                cls._sincronizar_batch_items_para_invoice(
                    db,
                    inv,
                    last_error=inv.ultimo_erro_envio,
                    attempts=inv.tentativas_envio,
                )
                db.add(inv)
                db.commit()
                falhas += 1
                processadas.append({"invoice_id": inv_id, "sucesso": False, "erro": inv.ultimo_erro_envio})
                continue

            xml_content = resolved_dps.read_text(encoding="utf-8")
            if "<Signature" not in xml_content:
                xml_content = signer.sign_xml(xml_content, tag_to_sign="infDPS")
                resolved_dps.write_text(xml_content, encoding="utf-8")

            inv_id_dps = inv.id_dps
            inv_chave_subst = inv.chave_substituida
            regime_prest = str((prestador or {}).get("regime") or "normal").strip().lower()
            cert_pem = signer.get_pem_certificate()
            key_pem = signer.get_pem_private_key()
            adn_client = AdnNfseClient(ambiente=ambiente, cert_pem=cert_pem, key_pem=key_pem)

            # Encerra transação de leitura antes de qualquer chamada HTTP ao ADN
            db.rollback()

            # 1. Verificação prévia de idempotência (evita duplicidade se timeout anterior já autorizou no ADN)
            if inv_id_dps:
                try:
                    res_cons = await adn_client.consultar_dps(inv_id_dps)
                except Exception as exc:
                    res_cons = {"sucesso": False, "status_code": 0, "erro": str(exc)}

                sc_cons = int(res_cons.get("status_code") or 0)
                if res_cons.get("sucesso") and sc_cons == 200:
                    chave_rec, nfse_xml_rec = await cls._extrair_nfse_por_consultar_dps(adn_client, res_cons)
                    inv = db.query(Invoice).filter(Invoice.id == inv_id).first()
                    if inv:
                        nova_chave = chave_rec or inv.chave
                        inv.chave = nova_chave
                        inv.status = "gerada"
                        inv.ultimo_erro_envio = None
                        if nfse_xml_rec:
                            inv.xml_path = cls._salvar_xml_disco(nfse_xml_rec, "nfse", f"{nova_chave}.xml")
                        pdf_path = cls._gerar_pdf_danfse(inv.xml_path or inv.xml_dps_path, nova_chave, status="NORMAL")
                        if pdf_path:
                            inv.pdf_path = pdf_path
                        if inv_chave_subst:
                            orig_inv = db.query(Invoice).filter(Invoice.chave == _clean_alnum(inv_chave_subst)).first()
                            if orig_inv:
                                orig_inv.status = "substituida"
                                orig_inv.chave_substituta = nova_chave
                                db.add(orig_inv)
                        cls._sincronizar_batch_items_para_invoice(
                            db,
                            inv,
                            item_status="AUTHORIZED",
                            last_error=None,
                            attempts=inv.tentativas_envio,
                            chave_acesso=nova_chave,
                        )
                        db.add(inv)
                        db.commit()
                    autorizadas += 1
                    processadas.append(
                        {
                            "invoice_id": inv_id,
                            "sucesso": True,
                            "chave_acesso": chave_rec,
                            "recuperada_por_consulta": True,
                        }
                    )
                    continue
                if sc_cons != 404:
                    erro_cons = f"Consulta prévia ao ADN indisponível (HTTP {sc_cons}); mantida na fila."
                    inv = db.query(Invoice).filter(Invoice.id == inv_id).first()
                    if inv:
                        inv.status = "fila_contingencia"
                        inv.ultimo_erro_envio = erro_cons
                        cls._sincronizar_batch_items_para_invoice(
                            db,
                            inv,
                            last_error=erro_cons,
                            attempts=inv.tentativas_envio,
                        )
                        db.add(inv)
                        db.commit()
                    falhas += 1
                    processadas.append({"invoice_id": inv_id, "sucesso": False, "erro": erro_cons})
                    continue

            # 2. Reenvio efetivo da DPS (somente quando 404 confirmado ou sem id_dps)
            try:
                res = await adn_client.emitir_dps(xml_content)
            except Exception as exc:
                res = {
                    "sucesso": False,
                    "status_code": 0,
                    "erro_transporte": True,
                    "erro": f"Erro de conexão no reenvio: {exc}",
                }

            inv = db.query(Invoice).filter(Invoice.id == inv_id).first()
            if not inv:
                db.rollback()
                continue

            inv.tentativas_envio = (inv.tentativas_envio or 0) + 1
            if res.get("sucesso"):
                nova_chave = res.get("chave_acesso") or inv.chave
                inv.chave = nova_chave
                inv.status = "gerada"
                inv.ultimo_erro_envio = None
                if res.get("nfse_xml"):
                    inv.xml_path = cls._salvar_xml_disco(res["nfse_xml"], "nfse", f"{nova_chave}.xml")
                pdf_path = cls._gerar_pdf_danfse(inv.xml_path or inv.xml_dps_path, nova_chave, status="NORMAL")
                if pdf_path:
                    inv.pdf_path = pdf_path
                if inv_chave_subst:
                    orig_inv = db.query(Invoice).filter(Invoice.chave == _clean_alnum(inv_chave_subst)).first()
                    if orig_inv:
                        orig_inv.status = "substituida"
                        orig_inv.chave_substituta = nova_chave
                        db.add(orig_inv)
                cls._sincronizar_batch_items_para_invoice(
                    db,
                    inv,
                    item_status="AUTHORIZED",
                    last_error=None,
                    attempts=inv.tentativas_envio,
                    chave_acesso=nova_chave,
                )
                db.add(inv)
                db.commit()
                autorizadas += 1
                processadas.append({"invoice_id": inv_id, "sucesso": True, "chave_acesso": nova_chave})
            else:
                sc = int(res.get("status_code") or 0)
                has_transport_err = bool(res.get("erro") or res.get("erro_transporte"))
                erro_msg, erros_list = cls._extrair_erros_adn(res, regime=regime_prest)
                if 400 <= sc < 500 and not has_transport_err:
                    inv.status = "rejeitada"
                    inv.ultimo_erro_envio = erro_msg
                    cls._sincronizar_batch_items_para_invoice(
                        db,
                        inv,
                        item_status="REJECTED",
                        last_error=erro_msg,
                        attempts=inv.tentativas_envio,
                    )
                    db.add(inv)
                    db.commit()
                    falhas += 1
                    processadas.append(
                        {
                            "invoice_id": inv_id,
                            "sucesso": False,
                            "status_nota": "rejeitada",
                            "erro": erro_msg,
                            "erros": erros_list,
                        }
                    )
                else:
                    inv.status = "fila_contingencia"
                    inv.ultimo_erro_envio = erro_msg
                    cls._sincronizar_batch_items_para_invoice(
                        db,
                        inv,
                        last_error=erro_msg,
                        attempts=inv.tentativas_envio,
                    )
                    db.add(inv)
                    db.commit()
                    falhas += 1
                    processadas.append({"invoice_id": inv_id, "sucesso": False, "erro": erro_msg})

        return {
            "total_processadas": len(pending_ids),
            "autorizadas": autorizadas,
            "falhas": falhas,
            "resultados": processadas,
        }

    @classmethod
    async def consultar_item_fila_contingencia(cls, db: Session, invoice_id: int) -> Dict[str, Any]:
        """Consulta o status de uma DPS pendente na Sefin/ADN e sincroniza banco local e lote."""
        inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not inv:
            raise HTTPException(status_code=404, detail="Nota pendente não encontrada na fila.")
        status_anterior = inv.status or ""
        if status_anterior not in {"dps_gerada", "fila_contingencia"}:
            raise HTTPException(
                status_code=409,
                detail=f"Nota em estado '{status_anterior}' não está pendente na fila de contingência.",
            )
        if not inv.id_dps:
            raise HTTPException(status_code=400, detail="Nota pendente não possui ID de DPS para consulta no ADN.")

        _, _, signer, ambiente = cls._resolver_prestador_e_certificado(
            db=db,
            client_id=inv.client_id,
            prestador_payload=None,
            cert_b64=None,
            cert_password=None,
            ambiente_req="",
        )
        if signer is None:
            raise HTTPException(
                status_code=400,
                detail="Prestador não possui Certificado A1 configurado para consultar o ADN.",
            )

        inv_id_dps = inv.id_dps
        inv_chave_subst = inv.chave_substituida
        adn_client = AdnNfseClient(
            ambiente=ambiente,
            cert_pem=signer.get_pem_certificate(),
            key_pem=signer.get_pem_private_key(),
        )
        db.rollback()

        try:
            res_cons = await adn_client.consultar_dps(inv_id_dps)
        except Exception as exc:
            res_cons = {"sucesso": False, "status_code": 0, "erro": str(exc)}

        sc = int(res_cons.get("status_code") or 0)
        if res_cons.get("sucesso") and sc == 200:
            chave_rec, nfse_xml_rec = await cls._extrair_nfse_por_consultar_dps(adn_client, res_cons)
            inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
            nova_chave = chave_rec or inv.chave
            inv.chave = nova_chave
            inv.status = "gerada"
            inv.ultimo_erro_envio = None
            if nfse_xml_rec:
                inv.xml_path = cls._salvar_xml_disco(nfse_xml_rec, "nfse", f"{nova_chave}.xml")
            pdf_path = cls._gerar_pdf_danfse(inv.xml_path or inv.xml_dps_path, nova_chave, status="NORMAL")
            if pdf_path:
                inv.pdf_path = pdf_path
            if inv_chave_subst:
                orig_inv = db.query(Invoice).filter(Invoice.chave == _clean_alnum(inv_chave_subst)).first()
                if orig_inv:
                    orig_inv.status = "substituida"
                    orig_inv.chave_substituta = nova_chave
                    db.add(orig_inv)
            cls._sincronizar_batch_items_para_invoice(
                db,
                inv,
                item_status="AUTHORIZED",
                last_error=None,
                attempts=inv.tentativas_envio,
                chave_acesso=nova_chave,
            )
            db.add(inv)
            db.commit()
            return {
                "invoice_id": invoice_id,
                "id_dps": inv_id_dps,
                "status_anterior": status_anterior,
                "status_atual": "gerada",
                "chave_nfse": nova_chave,
                "mensagem": "NFS-e localizada e autorizada no ADN.",
            }

        inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if sc == 404:
            msg = "DPS não localizada na Sefin (404). Segura para reenvio."
        else:
            err_txt, _ = cls._extrair_erros_adn(res_cons)
            msg = f"Consulta prévia ao ADN retornou HTTP {sc}: {err_txt}"
        inv.ultimo_erro_envio = msg[:1000]
        db.add(inv)
        db.commit()
        return {
            "invoice_id": invoice_id,
            "id_dps": inv_id_dps,
            "status_anterior": status_anterior,
            "status_atual": inv.status,
            "chave_nfse": inv.chave,
            "mensagem": msg,
        }

    @classmethod
    def enviar_email_nfse(cls, db: Session, invoice_id: int, req: EnviarEmailNfseRequest) -> Dict[str, Any]:
        invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not invoice:
            raise HTTPException(status_code=404, detail="Nota fiscal não encontrada.")
        if not invoice.client_id:
            raise HTTPException(status_code=400, detail="Nota fiscal não está vinculada a um Prestador cadastrado.")

        client_db = db.query(Client).filter(Client.id == invoice.client_id).first()
        if not client_db:
            raise HTTPException(status_code=404, detail="Prestador não encontrado.")

        from app.api.routers.downloads import ensure_invoice_files

        ensure_invoice_files(db, invoice, client_db)

        resolved_pdf = resolve_storage_path(invoice.pdf_path, kind="downloads") if invoice.pdf_path else None
        if not resolved_pdf or not resolved_pdf.exists():
            xml_cand = invoice.xml_path or invoice.xml_dps_path
            resolved_xml = resolve_storage_path(xml_cand, kind="downloads") if xml_cand else None
            if resolved_xml and resolved_xml.exists():
                pdf_gerado = cls._gerar_pdf_danfse(
                    str(resolved_xml), invoice.chave or str(invoice.id), status=invoice.status or "NORMAL"
                )
                if pdf_gerado:
                    invoice.pdf_path = pdf_gerado
                    db.add(invoice)
                    db.commit()

        return EmailService.enviar_nfse_por_email(
            client_db=client_db,
            invoice=invoice,
            destinatario=req.destinatario,
            assunto=req.assunto,
            mensagem=req.mensagem,
        )

    @classmethod
    async def sincronizar_cofre_adn(cls, db: Session, req: SincronizarCofreAdnRequest) -> Dict[str, Any]:
        client_db, _, signer, ambiente = cls._resolver_prestador_e_certificado(
            db=db,
            client_id=req.client_id,
            prestador_payload=None,
            cert_b64=None,
            cert_password=None,
            ambiente_req="",
        )
        if not client_db:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")
        if signer is None:
            raise HTTPException(
                status_code=400,
                detail=f"O cliente '{client_db.razao_social}' precisa ter um Certificado A1 (.pfx) configurado para sincronizar o Cofre ADN.",
            )

        cnpj_cliente_limpo = _clean_alnum(client_db.cnpj)
        if not cnpj_cliente_limpo:
            raise HTTPException(status_code=400, detail="Cliente sem CNPJ configurado para consulta DistDFe.")

        adn_client = AdnNfseClient(
            ambiente=ambiente,
            cert_pem=signer.get_pem_certificate(),
            key_pem=signer.get_pem_private_key(),
        )

        nsu_atual = req.ultimo_nsu if req.ultimo_nsu is not None else int(client_db.ultimo_nsu_adn or 0)
        maior_nsu = nsu_atual
        novas_notas = 0
        atualizadas = 0
        documentos_lidos = 0
        eventos_processados = 0
        parcial = False
        aviso: Optional[str] = None

        from pynfse.xml_parser import extrair_dados_nfse

        def _local_tag(el: Any) -> str:
            return el.tag.split("}")[-1] if "}" in el.tag else el.tag

        def _find_text(root: Any, tag_name: str) -> Optional[str]:
            for elem in root.iter():
                if _local_tag(elem) == tag_name and elem.text and elem.text.strip():
                    return elem.text.strip()
            return None

        def _find_first_el(root: Any, tag_name: str) -> Optional[Any]:
            for elem in root.iter():
                if _local_tag(elem) == tag_name:
                    return elem
            return None

        def _parse_iso_dt(raw: Optional[str]) -> datetime.datetime:
            if raw:
                try:
                    return datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                except ValueError:
                    pass
            return datetime.datetime.now(datetime.UTC)

        for page_idx in range(req.max_paginas):
            try:
                res = await adn_client.listar_dfe_adn(cnpj=cnpj_cliente_limpo, ultimo_nsu=maior_nsu)
            except Exception as exc:
                res = {"sucesso": False, "status_code": 0, "erro": str(exc)}

            if not res.get("sucesso"):
                msg_err = str(
                    res.get("erro")
                    or res.get("mensagem")
                    or (res.get("dados") if isinstance(res.get("dados"), str) else "")
                    or f"HTTP {res.get('status_code') or 0}"
                )
                if page_idx == 0:
                    raise HTTPException(status_code=502, detail=f"Falha ao consultar Cofre ADN: {msg_err}")
                parcial = True
                aviso = (
                    f"Sincronização parcial: falha na página {page_idx + 1} ({msg_err}). "
                    f"Documentos até NSU {maior_nsu} foram salvos."
                )
                break

            dados = res.get("dados") or {}
            lote = dados.get("LoteDFe") or dados.get("loteDFe") or dados.get("documentos") or []
            if not lote:
                break

            for item in lote:
                documentos_lidos += 1
                nsu_item = int(item.get("NSU") or item.get("nsu") or maior_nsu)
                if nsu_item > maior_nsu:
                    maior_nsu = nsu_item

                xml_descompactado = item.get("xml_descompactado")
                if not xml_descompactado:
                    b64_doc = item.get("ArquivoXml") or item.get("arquivoXml")
                    if b64_doc:
                        try:
                            xml_descompactado = adn_client.descompactar_xml_gzip_b64(b64_doc)
                        except Exception:
                            xml_descompactado = None
                if not xml_descompactado:
                    continue

                root_xml = None
                try:
                    root_xml = parse_xml_safe(xml_descompactado)
                except Exception:
                    root_xml = None

                root_tag = _local_tag(root_xml) if root_xml is not None else ""
                is_evento = root_tag in {"evento", "pedRegEvento"} or (
                    root_xml is not None
                    and _find_first_el(root_xml, "infNFSe") is None
                    and (
                        _find_first_el(root_xml, "infEvento") is not None
                        or _find_first_el(root_xml, "pedRegEvento") is not None
                    )
                )

                if is_evento and root_xml is not None:
                    ch_ref = clean_digits(
                        _find_text(root_xml, "chNFSe")
                        or item.get("ChaveAcesso")
                        or item.get("chaveAcesso")
                        or ""
                    )
                    evt_code = ""
                    for elem in root_xml.iter():
                        t_name = _local_tag(elem)
                        if re.match(r"^e\d{6}$", t_name):
                            evt_code = t_name
                            break
                    ch_subst = clean_digits(
                        _find_text(root_xml, "chSubstituta")
                        or _find_text(root_xml, "chNFSeSubstituta")
                        or ""
                    )
                    x_motivo = _find_text(root_xml, "xMotivo") or _find_text(root_xml, "xDesc")
                    dt_evt = _parse_iso_dt(_find_text(root_xml, "dhProc") or _find_text(root_xml, "dhEvento"))
                    xml_evt_path = cls._salvar_xml_disco(
                        xml_descompactado,
                        "eventos",
                        f"EVT_{ch_ref or nsu_item}_{nsu_item}.xml",
                    )

                    existing_evt = db.query(Invoice).filter(Invoice.chave == ch_ref).first() if ch_ref else None
                    if existing_evt:
                        existing_evt.xml_evento_path = xml_evt_path
                        if evt_code in {"e101101", "e105104", "e305101"}:
                            existing_evt.status = "cancelada"
                            existing_evt.motivo_cancelamento = (
                                x_motivo or existing_evt.motivo_cancelamento or f"Evento {evt_code} (Cofre ADN)"
                            )
                            existing_evt.data_cancelamento = dt_evt
                            if existing_evt.xml_path:
                                pdf_canc = cls._gerar_pdf_danfse(
                                    existing_evt.xml_path,
                                    ch_ref,
                                    status="CANCELADA",
                                )
                                if pdf_canc:
                                    existing_evt.pdf_path = pdf_canc
                        elif evt_code == "e105102":
                            existing_evt.status = "substituida"
                            if ch_subst:
                                existing_evt.chave_substituta = ch_subst
                            existing_evt.motivo_cancelamento = (
                                x_motivo or existing_evt.motivo_cancelamento or f"Substituída via Cofre ADN ({evt_code})"
                            )
                            existing_evt.data_cancelamento = dt_evt
                        db.add(existing_evt)
                        db.flush()
                        atualizadas += 1
                    eventos_processados += 1
                    continue

                chave = _clean_alnum(item.get("ChaveAcesso") or item.get("chaveAcesso") or "")
                if not chave:
                    m_ch = re.search(r'Id="NFS([0-9A-Za-z]{50})"', xml_descompactado)
                    if m_ch:
                        chave = m_ch.group(1).upper()
                    else:
                        chave = f"ADN{client_db.id}{nsu_item}".ljust(50, "0")[:50]

                xml_saved_path = cls._salvar_xml_disco(xml_descompactado, "cofre", f"{chave}.xml")
                resolved_saved_xml = resolve_storage_path(xml_saved_path, kind="downloads")
                try:
                    info_xml = extrair_dados_nfse(str(resolved_saved_xml or xml_saved_path))
                except Exception:
                    info_xml = {}

                c_stat = _find_text(root_xml, "cStat") if root_xml is not None else None
                if c_stat == "101":
                    status_nfse = "cancelada"
                elif c_stat == "104":
                    status_nfse = "substituida"
                else:
                    status_nfse = "gerada"

                tp_amb_xml = _find_text(root_xml, "tpAmb") if root_xml is not None else None
                amb_nota = "producao" if tp_amb_xml == "1" else ("homologacao" if tp_amb_xml == "2" else ambiente)

                ch_substda = (
                    _clean_alnum(_find_text(root_xml, "chSubstda") or "")
                    if root_xml is not None
                    else ""
                ) or None

                cnpj_emitente = ""
                if root_xml is not None:
                    for parent_tag in ("emit", "prest"):
                        p_el = _find_first_el(root_xml, parent_tag)
                        if p_el is not None:
                            cnpj_emitente = _clean_alnum(_find_text(p_el, "CNPJ") or _find_text(p_el, "CPF") or "")
                            if cnpj_emitente:
                                break
                if not cnpj_emitente:
                    m_prest = re.search(r"<emit>.*?<CNPJ>([0-9A-Za-z]{14})</CNPJ>.*?</emit>", xml_descompactado, re.DOTALL)
                    if not m_prest:
                        m_prest = re.search(r"<prest>.*?<CNPJ>([0-9A-Za-z]{14})</CNPJ>.*?</prest>", xml_descompactado, re.DOTALL)
                    cnpj_emitente = m_prest.group(1).upper() if m_prest else cnpj_cliente_limpo
                tipo_nota = "emitidas" if cnpj_emitente == cnpj_cliente_limpo else "recebidas"

                tomador_doc = ""
                tomador_nome = ""
                dps_id_xml = None
                dps_serie_xml = None
                dps_num_xml = None
                if root_xml is not None:
                    toma_el = _find_first_el(root_xml, "toma")
                    if toma_el is not None:
                        tomador_doc = _clean_alnum(_find_text(toma_el, "CNPJ") or _find_text(toma_el, "CPF") or "")
                        tomador_nome = _find_text(toma_el, "xNome") or ""
                    dps_id_xml, dps_serie_xml, dps_num_xml = cls._extract_dps_info_from_xml(root_xml)

                valor_nota = float(info_xml.get("valor") or 0.0)
                if valor_nota == 0.0:
                    m_val = re.search(r"<vServ>([0-9.]+)</vServ>", xml_descompactado)
                    if m_val:
                        valor_nota = float(m_val.group(1))

                numero_nota = str(info_xml.get("numero") or nsu_item)
                pdf_saved = cls._gerar_pdf_danfse(
                    xml_saved_path,
                    chave,
                    status="CANCELADA" if status_nfse == "cancelada" else "NORMAL",
                )

                existing = db.query(Invoice).filter(Invoice.chave == chave).first()
                if not existing:
                    nova = Invoice(
                        client_id=client_db.id,
                        numero=numero_nota,
                        chave=chave,
                        status=status_nfse,
                        tipo=tipo_nota,
                        valor=valor_nota,
                        data_emissao=info_xml.get("data_emissao") or datetime.datetime.now(datetime.UTC),
                        chave_substituida=ch_substda,
                        tomador_documento=tomador_doc or None,
                        tomador_nome=tomador_nome or None,
                        xml_path=xml_saved_path,
                        pdf_path=pdf_saved,
                        ambiente=amb_nota,
                        id_dps=dps_id_xml,
                        serie_dps=dps_serie_xml,
                        numero_dps=dps_num_xml,
                    )
                    db.add(nova)
                    db.flush()
                    novas_notas += 1
                else:
                    existing.xml_path = xml_saved_path
                    if pdf_saved:
                        existing.pdf_path = pdf_saved
                    if valor_nota > 0:
                        existing.valor = valor_nota
                    if status_nfse in {"cancelada", "substituida"} or existing.status not in {"cancelada", "substituida"}:
                        existing.status = status_nfse
                    if ch_substda and not existing.chave_substituida:
                        existing.chave_substituida = ch_substda
                    if tomador_doc and not existing.tomador_documento:
                        existing.tomador_documento = tomador_doc
                    if tomador_nome and not existing.tomador_nome:
                        existing.tomador_nome = tomador_nome
                    if dps_id_xml and not existing.id_dps:
                        existing.id_dps = dps_id_xml
                    if dps_serie_xml and not existing.serie_dps:
                        existing.serie_dps = dps_serie_xml
                    if dps_num_xml is not None and existing.numero_dps is None:
                        existing.numero_dps = dps_num_xml
                    db.add(existing)
                    db.flush()
                    atualizadas += 1

            if len(lote) < 50:
                break

        if maior_nsu > 0:
            dialect = db.bind.dialect.name if db.bind is not None else ""
            if dialect == "postgresql":
                locked_client = db.query(Client).filter(Client.id == client_db.id).with_for_update().first()
                if locked_client and maior_nsu > (locked_client.ultimo_nsu_adn or 0):
                    locked_client.ultimo_nsu_adn = maior_nsu
                    db.add(locked_client)
            else:
                db.execute(
                    update(Client)
                    .where(
                        Client.id == client_db.id,
                        or_(Client.ultimo_nsu_adn.is_(None), Client.ultimo_nsu_adn < maior_nsu),
                    )
                    .values(ultimo_nsu_adn=maior_nsu)
                )

        db.commit()
        return {
            "sucesso": True,
            "parcial": parcial,
            "aviso": aviso,
            "client_id": client_db.id,
            "nsu_anterior": nsu_atual,
            "ultimo_nsu": maior_nsu,
            "documentos_lidos": documentos_lidos,
            "novas_notas": novas_notas,
            "notas_atualizadas": atualizadas,
            "eventos_processados": eventos_processados,
        }

    # ==========================================================================
    # M2 — Conferência/Recuperação de Lacunas DPS & Estorno em Lote (e101101)
    # ==========================================================================

    @classmethod
    def _extract_dps_info_from_xml(cls, root_xml) -> Tuple[Optional[str], Optional[str], Optional[int]]:
        """Extrai `(id_dps, serie_dps, numero_dps)` de `<infDPS>` dentro de um XML de NFS-e ou DPS."""
        if root_xml is None:
            return None, None, None
        inf_dps = None
        for el in root_xml.iter():
            tag = str(el.tag).split("}")[-1] if isinstance(el.tag, str) else ""
            if tag == "infDPS":
                inf_dps = el
                break
        if inf_dps is None:
            return None, None, None

        id_dps = (inf_dps.attrib.get("Id") or inf_dps.attrib.get("id") or "").strip() or None
        serie_dps = None
        numero_dps = None
        for child in inf_dps:
            ctag = str(child.tag).split("}")[-1] if isinstance(child.tag, str) else ""
            val = (child.text or "").strip()
            if ctag == "serie" and val:
                serie_dps = val
            elif ctag == "nDPS" and val:
                digits = clean_digits(val)
                if digits:
                    try:
                        numero_dps = int(digits)
                    except ValueError:
                        numero_dps = None
        return id_dps, serie_dps, numero_dps

    @classmethod
    def _montar_id_dps_esperado(cls, client_db: Client, serie: str, numero_dps: int) -> str:
        """Monta o identificador oficial da DPS (45 caracteres): DPS + cMun(7) + tpInsc(1) + nInsc(14) + serie(5) + nDPS(15)."""
        c_mun = clean_digits(client_db.codigo_municipio or "3201308").zfill(7)[:7]
        doc = re.sub(r"[^0-9A-Za-z]", "", str(client_db.cnpj or "")).upper()
        tp_insc = "1" if len(doc) == 11 else "2"
        n_insc = doc.zfill(14)[:14]
        serie_pad = clean_digits(serie or "900").zfill(5)[:5]
        num_pad = str(int(numero_dps)).zfill(15)[:15]
        return f"DPS{c_mun}{tp_insc}{n_insc}{serie_pad}{num_pad}"

    @classmethod
    async def conferir_numeracao_dps(cls, db: Session, req) -> Dict[str, Any]:
        """Analisa a sequência de numeração DPS do cliente, detecta lacunas, consulta ADN (opcional) e recalibra contador."""
        from app.core.config import resolve_storage_path
        from app.core.security import parse_xml_safe

        client_db = db.query(Client).filter(Client.id == req.client_id).first()
        if not client_db:
            raise HTTPException(status_code=404, detail=f"Cliente ID {req.client_id} não encontrado.")

        serie = (req.serie or client_db.serie_dps_padrao or "900").strip()
        ambiente = (req.ambiente or client_db.ambiente_padrao or "homologacao").strip().lower()
        ultimo_atual = int(client_db.ultimo_numero_dps or 0)

        # 1. Backfill retroativo de notas emitidas do cliente cujo XML existe em disco mas numero_dps está NULL
        backfill_count = 0
        candidatas_backfill = (
            db.query(Invoice)
            .filter(
                Invoice.client_id == client_db.id,
                Invoice.numero_dps.is_(None),
                Invoice.xml_path.isnot(None),
            )
            .all()
        )
        for inv in candidatas_backfill:
            try:
                p = resolve_storage_path(inv.xml_path, kind="downloads")
                if not p or not p.is_file():
                    continue
                root_xml = parse_xml_safe(p.read_bytes())
                id_dps, serie_xml, num_xml = cls._extract_dps_info_from_xml(root_xml)
                if num_xml is not None:
                    inv.id_dps = inv.id_dps or id_dps
                    inv.serie_dps = inv.serie_dps or serie_xml
                    inv.numero_dps = num_xml
                    db.add(inv)
                    backfill_count += 1
            except Exception:
                continue
        if backfill_count > 0:
            db.commit()

        # 2. Coleta todos os números de DPS ocupados na série e ambiente
        notas_serie = (
            db.query(Invoice)
            .filter(
                Invoice.client_id == client_db.id,
                Invoice.numero_dps.isnot(None),
                Invoice.serie_dps == serie,
            )
            .all()
        )
        ocupados_map: Dict[int, Invoice] = {}
        for inv in notas_serie:
            inv_amb = (inv.ambiente or "").strip().lower()
            if inv_amb and inv_amb != ambiente:
                continue
            if inv.numero_dps is not None and int(inv.numero_dps) > 0:
                ocupados_map[int(inv.numero_dps)] = inv

        maior_ocupado = max(ocupados_map.keys()) if ocupados_map else 0
        topo_faixa = max(ultimo_atual, maior_ocupado)
        # Impõe janela máxima de varredura (anti-DoS / OOM se ultimo_numero_dps for muito alto)
        max_scan_window = 5000
        inicio_faixa = max(1, topo_faixa - max_scan_window + 1)
        if ocupados_map:
            menor_ocupado = min(ocupados_map.keys())
            if topo_faixa - menor_ocupado + 1 <= max_scan_window:
                inicio_faixa = min(inicio_faixa, max(1, menor_ocupado))
        lacunas = [n for n in range(inicio_faixa, topo_faixa + 1) if n not in ocupados_map]

        # 3. Consulta opcional ao ADN nas lacunas (100% fora de transação DB durante chamadas mTLS!)
        consultas_executadas = 0
        recuperadas_adn: List[Dict[str, Any]] = []
        erros_adn: List[Dict[str, Any]] = []
        if req.consultar_adn and lacunas:
            _, _, signer, amb_resolvido = cls._resolver_prestador_e_certificado(
                db=db,
                client_id=client_db.id,
                prestador_payload=None,
                cert_b64=None,
                cert_password=None,
                ambiente_req=ambiente,
            )
            if signer is None:
                raise HTTPException(
                    status_code=400,
                    detail="Certificado Digital A1 (.pfx) não configurado para consultar lacunas no ADN.",
                )
            adn_client = AdnNfseClient(
                ambiente=amb_resolvido,
                cert_pem=signer.get_pem_certificate(),
                key_pem=signer.get_pem_private_key(),
            )
            # Libera transação antes de qualquer chamada de rede mTLS e coleta tudo em memória
            db.rollback()
            encontradas_adn: List[Tuple[int, str, Dict[str, Any]]] = []

            for num_lacuna in lacunas[: int(req.limite_consultas_adn)]:
                id_dps_cand = cls._montar_id_dps_esperado(client_db, serie, num_lacuna)
                consultas_executadas += 1
                try:
                    resp = await adn_client.consultar_dps(id_dps_cand)
                except Exception as exc:
                    erros_adn.append({"numero_dps": num_lacuna, "id_dps": id_dps_cand, "erro": str(exc)})
                    continue

                if resp.get("sucesso") and resp.get("chave_acesso"):
                    encontradas_adn.append((num_lacuna, id_dps_cand, resp))

            # Persiste em bloco após encerrar todas as chamadas de rede (sem manter lock aberto)
            for num_lacuna, id_dps_cand, resp in encontradas_adn:
                chave_rec = _clean_alnum(resp.get("chave_acesso") or "")
                existing = db.query(Invoice).filter(Invoice.chave == chave_rec).first() if chave_rec else None
                if not existing:
                    nova = Invoice(
                        client_id=client_db.id,
                        numero=str(resp.get("numero_nfse") or num_lacuna),
                        chave=chave_rec or None,
                        status="gerada",
                        tipo="emitidas",
                        valor=0.0,
                        data_emissao=datetime.datetime.now(datetime.UTC),
                        ambiente=amb_resolvido,
                        id_dps=id_dps_cand,
                        serie_dps=serie,
                        numero_dps=num_lacuna,
                    )
                    db.add(nova)
                    db.flush()
                    ocupados_map[num_lacuna] = nova
                    recuperadas_adn.append(
                        {
                            "invoice_id": nova.id,
                            "numero_dps": num_lacuna,
                            "id_dps": id_dps_cand,
                            "chave": chave_rec,
                        }
                    )
                else:
                    if not existing.id_dps:
                        existing.id_dps = id_dps_cand
                    if not existing.serie_dps:
                        existing.serie_dps = serie
                    if existing.numero_dps is None:
                        existing.numero_dps = num_lacuna
                    db.add(existing)
                    db.flush()
                    ocupados_map[num_lacuna] = existing
                    recuperadas_adn.append(
                        {
                            "invoice_id": existing.id,
                            "numero_dps": num_lacuna,
                            "id_dps": id_dps_cand,
                            "chave": chave_rec,
                            "ja_existia": True,
                        }
                    )
            if recuperadas_adn:
                db.commit()

            maior_ocupado = max(ocupados_map.keys()) if ocupados_map else 0
            topo_faixa = max(ultimo_atual, maior_ocupado)
            inicio_faixa = max(1, topo_faixa - max_scan_window + 1)
            lacunas = [n for n in range(inicio_faixa, topo_faixa + 1) if n not in ocupados_map]

        # 4. Recalibração segura do contador Client.ultimo_numero_dps (somente na série/ambiente padrão e com notas confirmadas)
        contador_ajustado = False
        aviso_contador: Optional[str] = None
        ultimo_novo = ultimo_atual
        if req.ajustar_contador:
            serie_padrao = (client_db.serie_dps_padrao or "900").strip()
            amb_padrao = (client_db.ambiente_padrao or "homologacao").strip().lower()
            if serie != serie_padrao or ambiente != amb_padrao:
                aviso_contador = (
                    f"Contador não recalibrado: conferência executada para série '{serie}' ({ambiente}), "
                    f"divergente da configuração padrão '{serie_padrao}' ({amb_padrao})."
                )
            elif maior_ocupado <= 0 and ultimo_atual > 0:
                aviso_contador = (
                    "Contador não zerado automaticamente pois nenhuma nota foi encontrada nesta série/ambiente."
                )
            else:
                alvo_contador = maior_ocupado
                if alvo_contador != ultimo_atual:
                    dialect = db.bind.dialect.name if db.bind is not None else ""
                    if dialect == "postgresql":
                        locked = db.query(Client).filter(Client.id == client_db.id).with_for_update().first()
                        if locked:
                            locked.ultimo_numero_dps = alvo_contador
                            db.add(locked)
                            ultimo_novo = alvo_contador
                            contador_ajustado = True
                    else:
                        db.execute(
                            update(Client)
                            .where(Client.id == client_db.id)
                            .values(ultimo_numero_dps=alvo_contador)
                        )
                        ultimo_novo = alvo_contador
                        contador_ajustado = True
                    db.commit()

        return {
            "client_id": client_db.id,
            "serie": serie,
            "ambiente": ambiente,
            "ultimo_numero_dps_atual": ultimo_atual,
            "ultimo_numero_dps_novo": ultimo_novo,
            "maior_numero_ocupado": maior_ocupado,
            "proximo_numero_sugerido": max(ultimo_novo, maior_ocupado) + 1,
            "total_notas_na_serie": len(ocupados_map),
            "notas_backfill_xml": backfill_count,
            "lacunas": lacunas[:200],
            "total_lacunas": len(lacunas),
            "consultas_adn_executadas": consultas_executadas,
            "recuperadas_adn": recuperadas_adn,
            "erros_adn": erros_adn,
            "contador_ajustado": contador_ajustado,
            "aviso_contador": aviso_contador,
        }

    @classmethod
    async def cancelar_nfse_lote(
        cls,
        db: Session,
        req,
        invoices: List[Invoice],
    ) -> Dict[str, Any]:
        """Estorna (cancela via e101101) uma lista de notas autorizadas reutilizando `AdnService.cancelar_nfse` (SSoT)."""
        canceladas = 0
        ignoradas = 0
        erros = 0
        detalhes: List[Dict[str, Any]] = []

        for inv in invoices:
            tipo_atual = (inv.tipo or "").strip().lower()
            if tipo_atual in {"recebida", "recebidas"}:
                ignoradas += 1
                detalhes.append(
                    {
                        "invoice_id": inv.id,
                        "numero": inv.numero,
                        "chave": inv.chave,
                        "status": "ignorada",
                        "mensagem": "Notas recebidas (emitidas por terceiros) não podem ser canceladas via e101101.",
                    }
                )
                continue
            status_atual = (inv.status or "").strip().lower()
            if status_atual in {"cancelada", "substituida"}:
                ignoradas += 1
                detalhes.append(
                    {
                        "invoice_id": inv.id,
                        "numero": inv.numero,
                        "chave": inv.chave,
                        "status": "ignorada",
                        "mensagem": f"Nota já está com status '{inv.status}'.",
                    }
                )
                continue
            chave_limpa = _clean_alnum(inv.chave or "")
            if not chave_limpa:
                ignoradas += 1
                detalhes.append(
                    {
                        "invoice_id": inv.id,
                        "numero": inv.numero,
                        "chave": inv.chave,
                        "status": "ignorada",
                        "mensagem": "Nota não possui chave de acesso NFS-e autorizada para cancelamento.",
                    }
                )
                continue

            sub_req = CancelarNfseRequest(
                client_id=inv.client_id,
                invoice_id=inv.id,
                ambiente=(req.ambiente or inv.ambiente or "homologacao"),
                chave_nfse=chave_limpa,
                motivo_codigo=req.motivo_codigo,
                motivo_descricao=req.motivo_descricao,
                transmitir=req.transmitir,
            )
            try:
                res = await cls.cancelar_nfse(db=db, req=sub_req)
                ok = bool(not req.transmitir or (res.get("retorno_adn") or {}).get("sucesso"))
                if ok:
                    canceladas += 1
                    detalhes.append(
                        {
                            "invoice_id": inv.id,
                            "numero": inv.numero,
                            "chave": chave_limpa,
                            "status": "cancelada",
                            "mensagem": (res.get("retorno_adn") or {}).get("mensagem") or "Cancelamento concluído.",
                        }
                    )
                else:
                    erros += 1
                    detalhes.append(
                        {
                            "invoice_id": inv.id,
                            "numero": inv.numero,
                            "chave": chave_limpa,
                            "status": "erro",
                            "mensagem": (res.get("retorno_adn") or {}).get("mensagem")
                            or "Rejeição no ADN ao cancelar nota.",
                        }
                    )
            except HTTPException as exc:
                erros += 1
                detalhes.append(
                    {
                        "invoice_id": inv.id,
                        "numero": inv.numero,
                        "chave": chave_limpa,
                        "status": "erro",
                        "mensagem": str(exc.detail),
                    }
                )
            except Exception as exc:
                erros += 1
                detalhes.append(
                    {
                        "invoice_id": inv.id,
                        "numero": inv.numero,
                        "chave": chave_limpa,
                        "status": "erro",
                        "mensagem": str(exc),
                    }
                )

        return {
            "total": len(invoices),
            "canceladas": canceladas,
            "ignoradas": ignoradas,
            "erros": erros,
            "detalhes": detalhes,
        }

    # ==========================================================================
    # M4 — Locação de Imóveis (LC 214/2025): <imovel> XSD v1.01 + Redutor Social
    # ==========================================================================

    @classmethod
    def _inject_imovel_xml_if_needed(cls, xml_dps: str, servico: Optional[Dict[str, Any]]) -> str:
        """Insere `<imovel>` (`TCRTCInfoImovel`) em `<IBSCBS>` antes de `<valores>` conforme `tiposComplexos_v1.01.xsd`."""
        if not xml_dps or not isinstance(servico, dict):
            return xml_dps
        imovel = servico.get("imovel")
        if not isinstance(imovel, dict) or not imovel:
            return xml_dps

        from lxml import etree as lxml_etree
        from app.core.security import parse_xml_safe

        insc_imob = str(imovel.get("inscImobFisc") or imovel.get("insc_imob_fisc") or "").strip()[:30]
        c_cib = re.sub(r"[^0-9A-Za-z]", "", str(imovel.get("cCIB") or imovel.get("c_cib") or imovel.get("cib") or "")).upper()
        end_dict = imovel.get("end") if isinstance(imovel.get("end"), dict) else imovel
        cep = clean_digits(str(end_dict.get("CEP") or end_dict.get("cep") or ""))[:8]
        x_lgr = str(end_dict.get("xLgr") or end_dict.get("logradouro") or "").strip()[:255]
        nro = str(end_dict.get("nro") or end_dict.get("numero") or "").strip()[:60]
        x_cpl = str(end_dict.get("xCpl") or end_dict.get("complemento") or "").strip()[:156]
        x_bairro = str(end_dict.get("xBairro") or end_dict.get("bairro") or "").strip()[:60]

        has_cib = len(c_cib) == 8
        has_end = bool(len(cep) == 8 and x_lgr and nro and x_bairro)
        if not has_cib and not has_end:
            return xml_dps

        root = parse_xml_safe(xml_dps.encode("utf-8"))
        ibscbs_el = None
        for el in root.iter():
            tag_local = str(el.tag).split("}")[-1] if isinstance(el.tag, str) else ""
            if tag_local == "IBSCBS":
                ibscbs_el = el
                break
        if ibscbs_el is None:
            return xml_dps

        # Não duplica se já houver <imovel> serializado pelo pynfse
        for child in ibscbs_el:
            if isinstance(child.tag, str) and child.tag.split("}")[-1] == "imovel":
                return xml_dps

        ns = ""
        if isinstance(ibscbs_el.tag, str) and ibscbs_el.tag.startswith("{"):
            ns = ibscbs_el.tag.split("}")[0] + "}"

        imovel_el = lxml_etree.Element(f"{ns}imovel")
        if insc_imob:
            insc_el = lxml_etree.SubElement(imovel_el, f"{ns}inscImobFisc")
            insc_el.text = insc_imob

        if has_cib:
            cib_el = lxml_etree.SubElement(imovel_el, f"{ns}cCIB")
            cib_el.text = c_cib
        else:
            end_el = lxml_etree.SubElement(imovel_el, f"{ns}end")
            cep_el = lxml_etree.SubElement(end_el, f"{ns}CEP")
            cep_el.text = cep
            lgr_el = lxml_etree.SubElement(end_el, f"{ns}xLgr")
            lgr_el.text = x_lgr
            nro_el = lxml_etree.SubElement(end_el, f"{ns}nro")
            nro_el.text = nro
            if x_cpl:
                cpl_el = lxml_etree.SubElement(end_el, f"{ns}xCpl")
                cpl_el.text = x_cpl
            bai_el = lxml_etree.SubElement(end_el, f"{ns}xBairro")
            bai_el.text = x_bairro

        # Insere imediatamente antes de <valores> (posição exigida por TCRTCInfoIBSCBS)
        insert_idx = len(ibscbs_el)
        for idx, child in enumerate(ibscbs_el):
            if isinstance(child.tag, str) and child.tag.split("}")[-1] == "valores":
                insert_idx = idx
                break
        ibscbs_el.insert(insert_idx, imovel_el)

        xml_decl = '<?xml version="1.0" encoding="UTF-8"?>\n' if xml_dps.lstrip().startswith("<?xml") else ""
        return xml_decl + lxml_etree.tostring(root, encoding="unicode")

    @classmethod
    def _build_dps_xml_with_imovel(cls, **kwargs) -> str:
        """Wrapper SSoT sobre `build_dps_xml` garantindo serialização de `<imovel>` quando presente no serviço."""
        xml_out = build_dps_xml(**kwargs)
        if kwargs.get("incluir_ibscbs", True):
            xml_out = cls._inject_imovel_xml_if_needed(xml_out, kwargs.get("servico"))
        return xml_out

    @classmethod
    def calcular_locacao_imovel(cls, req) -> Dict[str, Any]:
        """Calcula base de cálculo, redutor social (LC 214/2025 Art. 260), IBS/CBS (cClassTrib 200027 — 70% redução) e vencimento mensal."""
        import calendar

        tipo = (req.tipo_locacao or "residencial").strip().lower()
        if tipo not in {"residencial", "comercial"}:
            raise HTTPException(status_code=400, detail="tipo_locacao deve ser 'residencial' ou 'comercial'.")

        valor_aluguel = round(float(req.valor_aluguel or 0.0), 2)
        qtd = max(1, int(req.quantidade_imoveis or 1))
        if tipo == "residencial":
            redutor_unit = 600.0 if req.redutor_social_mensal is None else max(0.0, float(req.redutor_social_mensal))
            redutor_total_teorico = round(redutor_unit * qtd, 2)
        else:
            redutor_unit = 0.0
            redutor_total_teorico = 0.0

        redutor_aplicado = round(min(valor_aluguel, redutor_total_teorico), 2)
        base_tributavel = round(max(0.0, valor_aluguel - redutor_aplicado), 2)

        # Data de competência e vencimento mensal automático (ajustado para meses curtos)
        if req.data_competencia:
            try:
                ref_date = datetime.date.fromisoformat(str(req.data_competencia)[:10])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="data_competencia deve estar no formato AAAA-MM-DD.") from exc
        else:
            ref_date = datetime.date.today()

        ultimo_dia_mes = calendar.monthrange(ref_date.year, ref_date.month)[1]
        dia_efetivo = min(int(req.dia_vencimento or 10), ultimo_dia_mes)
        data_vencimento = datetime.date(ref_date.year, ref_date.month, dia_efetivo)

        # Delega cálculo IBS/CBS ao motor oficial pynfse.adn via `AdnService.calcular_tributos` (SSoT)
        if base_tributavel > 0:
            tax_req = TaxCalculationRequest(
                valor_servicos=base_tributavel,
                aliquota_iss=0.0,
                iss_retido=False,
                cClassTrib="200027",
                cIndOp="020101",
                aliquota_ibs_uf=req.aliquota_ibs_uf,
                aliquota_ibs_mun=req.aliquota_ibs_mun,
                aliquota_cbs=req.aliquota_cbs,
                ano_competencia=ref_date.year,
                data_competencia=ref_date.isoformat(),
            )
            calc_ibscbs = cls.calcular_tributos(tax_req)
        else:
            calc_ibscbs = {
                "valor_servicos": 0.0,
                "base_calculo_ibscbs": 0.0,
                "valor_ibs_uf": 0.0,
                "valor_ibs_mun": 0.0,
                "valor_ibs_total": 0.0,
                "valor_cbs": 0.0,
                "total_tributos_ibscbs": 0.0,
                "valor_liquido": valor_aluguel,
                "observacao": "Base IBS/CBS zerada integralmente pelo Redutor Social (LC 214/2025 Art. 260).",
            }

        competencia_br = f"{ref_date.month:02d}/{ref_date.year}"
        venc_br = data_vencimento.strftime("%d/%m/%Y")
        partes_desc = [
            f"Locação de imóvel {tipo} referente à competência {competencia_br} (vencimento em {venc_br}).",
        ]
        if req.c_cib:
            partes_desc.append(f"CIB: {str(req.c_cib).strip().upper()}.")
        if req.insc_imob_fisc:
            partes_desc.append(f"Inscrição Imobiliária: {str(req.insc_imob_fisc).strip()}.")
        if req.endereco_resumo:
            partes_desc.append(f"Imóvel: {str(req.endereco_resumo).strip()}.")
        if redutor_aplicado > 0:
            partes_desc.append(
                f"Redutor Social LC 214/2025 (Art. 260): R$ {redutor_aplicado:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                + " aplicado sobre a base IBS/CBS."
            )

        return {
            "tipo_locacao": tipo,
            "valor_aluguel": valor_aluguel,
            "quantidade_imoveis": qtd,
            "redutor_social_unitario": redutor_unit,
            "redutor_social_aplicado": redutor_aplicado,
            "base_tributavel_ibscbs": base_tributavel,
            "classificacao_sugerida": {
                "cst_ibscbs": "200",
                "c_class_trib": "200027",
                "c_ind_op": "020101",
                "reducao_ibscbs_pct": 70.0,
                "imovel_obrigatorio": True,
            },
            "data_competencia": ref_date.isoformat(),
            "dia_vencimento": int(req.dia_vencimento or 10),
            "data_vencimento": data_vencimento.isoformat(),
            "data_vencimento_br": venc_br,
            "descricao_sugerida": " ".join(partes_desc),
            "tributacao": calc_ibscbs,
        }

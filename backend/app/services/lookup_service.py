"""Serviço de consulta automática de CNPJ e CEP com cruzamento multi-provedor e cache com TTL.

Consulta em paralelo fontes rápidas gratuitas (OpenCNPJ + BrasilAPI) com fallback para ReceitaWS,
escolhe a fonte com eventos fiscais mais recentes (recência) + maior completude, enriquece campos
faltantes (ex.: e-mail da OpenCNPJ + IBGE 7 dígitos da BrasilAPI/ViaCEP) e sinaliza divergências.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx2 as httpx
from fastapi import HTTPException

_CNPJ_CACHE_TTL_SECONDS = 3600.0
_CNPJ_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CEP_CACHE: Dict[str, Dict[str, Any]] = {}


def _only_digits(val: str | None) -> str:
    return re.sub(r"\D", "", str(val or ""))


def _clean_cnpj(val: str | None) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()


def _parse_iso_date(raw: Any) -> str:
    """Normaliza datas (ISO, timestamp ISO ou DD/MM/AAAA) para 'YYYY-MM-DD' comparável."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m_iso:
        try:
            datetime.strptime(m_iso.group(1), "%Y-%m-%d")
            return m_iso.group(1)
        except ValueError:
            return ""
    m_br = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", s)
    if m_br:
        iso = f"{m_br.group(3)}-{m_br.group(2)}-{m_br.group(1)}"
        try:
            datetime.strptime(iso, "%Y-%m-%d")
            return iso
        except ValueError:
            return ""
    return ""


def _max_date(*values: Any) -> str:
    dates = [d for d in (_parse_iso_date(v) for v in values) if d]
    return max(dates) if dates else ""


def _normalize_situacao(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    if not s:
        return ""
    if s in {"2", "ATIVA"}:
        return "ATIVA"
    if s in {"3", "SUSPENSA"}:
        return "SUSPENSA"
    if s in {"4", "INAPTA"}:
        return "INAPTA"
    if s in {"8", "BAIXADA"}:
        return "BAIXADA"
    if s in {"1", "NULA"}:
        return "NULA"
    return s


def _parse_bool_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().upper() in {"S", "SIM", "TRUE", "1", "T"}


def _completeness_score(item: Dict[str, Any]) -> int:
    """Pontua completude dos campos úteis para emissão de NFS-e."""
    score = 0
    for key in (
        "razao_social",
        "nome_fantasia",
        "email",
        "telefone",
        "cep",
        "logradouro",
        "numero",
        "bairro",
        "municipio",
        "uf",
        "cnae_fiscal",
        "cnae_fiscal_descricao",
        "situacao_cadastral",
    ):
        if str(item.get(key) or "").strip():
            score += 1
    if len(_only_digits(item.get("codigo_municipio"))) == 7:
        score += 2
    return score


def _normalize_opencnpj(cnpj_limpo: str, data: Dict[str, Any]) -> Dict[str, Any]:
    is_mei = _parse_bool_flag(data.get("opcao_mei"))
    is_simples = _parse_bool_flag(data.get("opcao_simples"))
    regime = "mei" if is_mei else ("simples" if is_simples else "normal")

    telefone = ""
    telefones = data.get("telefones")
    if isinstance(telefones, list):
        nao_fax = [t for t in telefones if isinstance(t, dict) and not t.get("is_fax")]
        candidatos = nao_fax or [t for t in telefones if isinstance(t, dict)]
        if candidatos:
            t0 = candidatos[0]
            telefone = _only_digits(f"{t0.get('ddd', '')}{t0.get('numero', '')}")

    cnae_cod = _only_digits(data.get("cnae_principal"))
    cnae_desc = ""
    cnaes = data.get("cnaes")
    if isinstance(cnaes, list):
        for c in cnaes:
            if isinstance(c, dict) and (c.get("is_principal") or _only_digits(c.get("codigo")) == cnae_cod):
                cnae_cod = cnae_cod or _only_digits(c.get("codigo"))
                cnae_desc = str(c.get("descricao") or "").strip()
                break

    tipo_lgr = str(data.get("tipo_logradouro") or "").strip()
    lgr = str(data.get("logradouro") or "").strip()
    if tipo_lgr and lgr and not lgr.upper().startswith(tipo_lgr.upper()):
        logradouro = f"{tipo_lgr} {lgr}"
    else:
        logradouro = lgr

    cep_empresa = _only_digits(data.get("cep")).zfill(8) if _only_digits(data.get("cep")) else ""
    data_ref = _max_date(
        data.get("data_situacao_cadastral"),
        data.get("data_opcao_simples"),
        data.get("data_exclusao_simples"),
        data.get("data_opcao_mei"),
        data.get("data_exclusao_mei"),
        data.get("data_situacao_especial"),
    )

    return {
        "_source": "opencnpj",
        "_data_referencia": data_ref,
        "cnpj": cnpj_limpo,
        "razao_social": str(data.get("razao_social") or "").strip(),
        "nome_fantasia": str(data.get("nome_fantasia") or "").strip(),
        "email": str(data.get("email") or "").strip().lower(),
        "telefone": telefone,
        "cep": cep_empresa,
        "logradouro": logradouro,
        "numero": str(data.get("numero") or "").strip(),
        "complemento": str(data.get("complemento") or "").strip(),
        "bairro": str(data.get("bairro") or "").strip(),
        "municipio": str(data.get("municipio") or "").strip(),
        "uf": str(data.get("uf") or "").strip().upper(),
        "codigo_municipio": "",  # OpenCNPJ retorna código TOM (4 dígitos); IBGE (7) vem da BrasilAPI/CEP
        "regime_tributario": regime,
        "situacao_cadastral": _normalize_situacao(data.get("situacao_cadastral")),
        "cnae_fiscal": cnae_cod,
        "cnae_fiscal_descricao": cnae_desc,
    }


def _normalize_brasilapi(cnpj_limpo: str, data: Dict[str, Any]) -> Dict[str, Any]:
    regime = "normal"
    if data.get("opcao_pelo_mei"):
        regime = "mei"
    elif data.get("opcao_pelo_simples"):
        regime = "simples"

    cep_empresa = _only_digits(data.get("cep")).zfill(8) if _only_digits(data.get("cep")) else ""
    cod_ibge = _only_digits(str(data.get("codigo_municipio_ibge") or ""))
    if len(cod_ibge) != 7:
        cod_ibge = ""

    data_ref = _max_date(
        data.get("data_situacao_cadastral"),
        data.get("data_opcao_pelo_simples"),
        data.get("data_exclusao_do_simples"),
        data.get("data_opcao_pelo_mei"),
        data.get("data_exclusao_do_mei"),
        data.get("data_situacao_especial"),
    )

    return {
        "_source": "brasilapi",
        "_data_referencia": data_ref,
        "cnpj": cnpj_limpo,
        "razao_social": str(data.get("razao_social") or "").strip(),
        "nome_fantasia": str(data.get("nome_fantasia") or "").strip(),
        "email": str(data.get("email") or "").strip().lower(),
        "telefone": _only_digits(data.get("ddd_telefone_1") or data.get("telefone")),
        "cep": cep_empresa,
        "logradouro": str(data.get("logradouro") or "").strip(),
        "numero": str(data.get("numero") or "").strip(),
        "complemento": str(data.get("complemento") or "").strip(),
        "bairro": str(data.get("bairro") or "").strip(),
        "municipio": str(data.get("municipio") or "").strip(),
        "uf": str(data.get("uf") or "").strip().upper(),
        "codigo_municipio": cod_ibge,
        "regime_tributario": regime,
        "situacao_cadastral": _normalize_situacao(
            data.get("descricao_situacao_cadastral") or data.get("situacao_cadastral")
        ),
        "cnae_fiscal": _only_digits(data.get("cnae_fiscal")),
        "cnae_fiscal_descricao": str(data.get("cnae_fiscal_descricao") or "").strip(),
    }


def _normalize_receitaws(cnpj_limpo: str, data: Dict[str, Any]) -> Dict[str, Any]:
    simples_obj = data.get("simples") or {}
    simei_obj = data.get("simei") or {}
    simples = bool(simples_obj.get("optante", False))
    simei = bool(simei_obj.get("optante", False))
    regime = "mei" if simei else ("simples" if simples else "normal")

    cep_empresa = _only_digits(data.get("cep")).zfill(8) if _only_digits(data.get("cep")) else ""
    ativ_princ = data.get("atividade_principal")
    cnae_cod = ""
    cnae_desc = ""
    if isinstance(ativ_princ, list) and ativ_princ and isinstance(ativ_princ[0], dict):
        cnae_cod = _only_digits(ativ_princ[0].get("code"))
        cnae_desc = str(ativ_princ[0].get("text") or "").strip()

    data_ref = _max_date(
        data.get("ultima_atualizacao"),
        data.get("data_situacao"),
        simples_obj.get("ultima_atualizacao"),
        simples_obj.get("data_opcao"),
        simples_obj.get("data_exclusao"),
        simei_obj.get("ultima_atualizacao"),
        simei_obj.get("data_opcao"),
        simei_obj.get("data_exclusao"),
    )

    return {
        "_source": "receitaws",
        "_data_referencia": data_ref,
        "cnpj": cnpj_limpo,
        "razao_social": str(data.get("nome") or "").strip(),
        "nome_fantasia": str(data.get("fantasia") or "").strip(),
        "email": str(data.get("email") or "").strip().lower(),
        "telefone": _only_digits(data.get("telefone")),
        "cep": cep_empresa,
        "logradouro": str(data.get("logradouro") or "").strip(),
        "numero": str(data.get("numero") or "").strip(),
        "complemento": str(data.get("complemento") or "").strip(),
        "bairro": str(data.get("bairro") or "").strip(),
        "municipio": str(data.get("municipio") or "").strip(),
        "uf": str(data.get("uf") or "").strip().upper(),
        "codigo_municipio": "",
        "regime_tributario": regime,
        "situacao_cadastral": _normalize_situacao(data.get("situacao")),
        "cnae_fiscal": cnae_cod,
        "cnae_fiscal_descricao": cnae_desc,
    }


def _mesclar_resultados_cnpj(candidatos: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Cruza os dados das fontes consultadas priorizando o evento fiscal mais recente + completude."""
    if not candidatos:
        raise ValueError("Lista de candidatos vazia")

    # Ordena por: (data_referencia mais recente, score de completude maior, preferência OpenCNPJ > BrasilAPI > ReceitaWS)
    prioridade = {"opencnpj": 3, "brasilapi": 2, "receitaws": 1}
    ordenados = sorted(
        candidatos,
        key=lambda c: (
            c.get("_data_referencia") or "",
            _completeness_score(c),
            prioridade.get(c.get("_source", ""), 0),
        ),
        reverse=True,
    )

    principal = dict(ordenados[0])
    fontes = [c.get("_source", "") for c in ordenados if c.get("_source")]
    divergencias: List[str] = []

    campos_complementaveis = (
        "razao_social",
        "nome_fantasia",
        "email",
        "telefone",
        "cep",
        "logradouro",
        "numero",
        "complemento",
        "bairro",
        "municipio",
        "uf",
        "codigo_municipio",
        "situacao_cadastral",
        "cnae_fiscal",
        "cnae_fiscal_descricao",
    )

    for sec in ordenados[1:]:
        sec_src = sec.get("_source", "secundaria")
        for campo in campos_complementaveis:
            atual = str(principal.get(campo) or "").strip()
            alt = str(sec.get(campo) or "").strip()
            if campo == "codigo_municipio":
                if len(_only_digits(atual)) != 7 and len(_only_digits(alt)) == 7:
                    principal[campo] = _only_digits(alt)
            elif not atual and alt:
                principal[campo] = alt

        # Sinaliza divergências relevantes (regime tributário ou situação cadastral)
        if (
            principal.get("regime_tributario")
            and sec.get("regime_tributario")
            and principal["regime_tributario"] != sec["regime_tributario"]
        ):
            divergencias.append(
                f"Regime tributário divergente: {principal.get('_source')}='{principal['regime_tributario']}' "
                f"(ref. {principal.get('_data_referencia') or 's/d'}) vs "
                f"{sec_src}='{sec['regime_tributario']}' (ref. {sec.get('_data_referencia') or 's/d'})."
            )
        if (
            principal.get("situacao_cadastral")
            and sec.get("situacao_cadastral")
            and principal["situacao_cadastral"] != sec["situacao_cadastral"]
        ):
            divergencias.append(
                f"Situação cadastral divergente: {principal.get('_source')}='{principal['situacao_cadastral']}' "
                f"vs {sec_src}='{sec['situacao_cadastral']}'."
            )

    fonte_principal = principal.pop("_source", "")
    data_referencia = principal.pop("_data_referencia", "")
    principal["fonte_principal"] = fonte_principal
    principal["fontes_consultadas"] = fontes
    principal["data_referencia"] = data_referencia
    principal["divergencias"] = divergencias
    return principal


class LookupService:
    """Consulta inteligente de CNPJ e CEP para preenchimento rápido de Prestadores e Tomadores."""

    @staticmethod
    async def consultar_cep(cep: str) -> Dict[str, Any]:
        cep_limpo = _only_digits(cep)
        if len(cep_limpo) != 8:
            raise HTTPException(status_code=400, detail="CEP inválido. Informe 8 dígitos numéricos.")

        if cep_limpo in _CEP_CACHE:
            return _CEP_CACHE[cep_limpo]

        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            # 1. Tentativa Primária: ViaCEP (retorna código IBGE de 7 dígitos nativamente)
            try:
                resp = await client.get(f"https://viacep.com.br/ws/{cep_limpo}/json/")
                if resp.status_code == 200:
                    data = resp.json()
                    if not data.get("erro"):
                        result = {
                            "cep": cep_limpo,
                            "logradouro": data.get("logradouro") or "",
                            "complemento": data.get("complemento") or "",
                            "bairro": data.get("bairro") or "",
                            "municipio": data.get("localidade") or "",
                            "uf": data.get("uf") or "",
                            "codigo_municipio": _only_digits(data.get("ibge")) or "",
                        }
                        _CEP_CACHE[cep_limpo] = result
                        return result
            except Exception:
                pass

            # 2. Fallback: BrasilAPI CEP v2
            try:
                resp2 = await client.get(f"https://brasilapi.com.br/api/cep/v2/{cep_limpo}")
                if resp2.status_code == 200:
                    data2 = resp2.json()
                    result = {
                        "cep": cep_limpo,
                        "logradouro": data2.get("street") or "",
                        "complemento": "",
                        "bairro": data2.get("neighborhood") or "",
                        "municipio": data2.get("city") or "",
                        "uf": data2.get("state") or "",
                        "codigo_municipio": "",
                    }
                    _CEP_CACHE[cep_limpo] = result
                    return result
            except Exception:
                pass

        raise HTTPException(status_code=404, detail=f"CEP {cep_limpo} não encontrado.")

    @staticmethod
    async def _fetch_opencnpj(client: httpx.AsyncClient, cnpj_limpo: str) -> Optional[Dict[str, Any]]:
        try:
            resp = await client.get(f"https://api.opencnpj.org/{cnpj_limpo}")
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and data.get("razao_social"):
                    return _normalize_opencnpj(cnpj_limpo, data)
        except Exception:
            pass
        return None

    @staticmethod
    async def _fetch_brasilapi(client: httpx.AsyncClient, cnpj_limpo: str) -> Optional[Dict[str, Any]]:
        try:
            resp = await client.get(f"https://brasilapi.com.br/api/cnpj/v1/{cnpj_limpo}")
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and data.get("razao_social"):
                    return _normalize_brasilapi(cnpj_limpo, data)
        except Exception:
            pass
        return None

    @staticmethod
    async def _fetch_receitaws(client: httpx.AsyncClient, cnpj_limpo: str) -> Optional[Dict[str, Any]]:
        try:
            resp = await client.get(f"https://receitaws.com.br/v1/cnpj/{cnpj_limpo}")
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and data.get("status") != "ERROR" and data.get("nome"):
                    return _normalize_receitaws(cnpj_limpo, data)
        except Exception:
            pass
        return None

    @staticmethod
    async def consultar_cnpj(cnpj: str) -> Dict[str, Any]:
        cnpj_limpo = _clean_cnpj(cnpj)
        if len(cnpj_limpo) != 14:
            raise HTTPException(status_code=400, detail="CNPJ inválido. Informe 14 caracteres.")

        cached = _CNPJ_CACHE.get(cnpj_limpo)
        if cached and (time.monotonic() - cached[0]) < _CNPJ_CACHE_TTL_SECONDS:
            return cached[1]

        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            # 1. Consulta paralela nas 2 fontes rápidas e gratuitas (OpenCNPJ + BrasilAPI)
            res_open, res_brasil = await asyncio.gather(
                LookupService._fetch_opencnpj(client, cnpj_limpo),
                LookupService._fetch_brasilapi(client, cnpj_limpo),
            )
            candidatos: List[Dict[str, Any]] = [r for r in (res_open, res_brasil) if r]

            # 2. Fallback para ReceitaWS apenas se ambas falharem (evita rate-limit 3 req/min)
            if not candidatos:
                res_rws = await LookupService._fetch_receitaws(client, cnpj_limpo)
                if res_rws:
                    candidatos.append(res_rws)

        if not candidatos:
            raise HTTPException(status_code=404, detail=f"CNPJ {cnpj_limpo} não encontrado nas bases públicas.")

        result = _mesclar_resultados_cnpj(candidatos)

        # Completa IBGE (7 dígitos) via CEP caso nenhuma fonte de CNPJ tenha trazido
        cep_empresa = _only_digits(result.get("cep"))
        if len(_only_digits(result.get("codigo_municipio"))) != 7 and len(cep_empresa) == 8:
            try:
                cep_info = await LookupService.consultar_cep(cep_empresa)
                if len(_only_digits(cep_info.get("codigo_municipio"))) == 7:
                    result["codigo_municipio"] = _only_digits(cep_info.get("codigo_municipio"))
            except Exception:
                pass

        _CNPJ_CACHE[cnpj_limpo] = (time.monotonic(), result)
        return result

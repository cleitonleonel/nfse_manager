"""Testes do cruzamento multi-provedor de CNPJ (OpenCNPJ + BrasilAPI + fallback ReceitaWS)."""

from __future__ import annotations

import asyncio

from fastapi import HTTPException
import pytest

from app.services import lookup_service
from app.services.lookup_service import LookupService


def _run(coro):
    return asyncio.run(coro)


def test_cnpj_merge_prioriza_evento_mais_recente_e_enriquece_campos(monkeypatch):
    lookup_service._CNPJ_CACHE.clear()

    async def fake_opencnpj(client, cnpj):
        return lookup_service._normalize_opencnpj(
            cnpj,
            {
                "razao_social": "ALPHA TECH LTDA",
                "nome_fantasia": "ALPHA",
                "situacao_cadastral": "Ativa",
                "data_situacao_cadastral": "2024-03-10",
                "opcao_simples": "S",
                "data_opcao_simples": "2026-01-01",
                "opcao_mei": "N",
                "data_exclusao_mei": "2025-12-31",
                "email": "FISCAL@ALPHA.COM.BR",
                "telefones": [{"ddd": "27", "numero": "999990000", "is_fax": False}],
                "cep": "29140000",
                "tipo_logradouro": "AVENIDA",
                "logradouro": "CENTRAL",
                "numero": "100",
                "bairro": "CENTRO",
                "municipio": "CARIACICA",
                "uf": "ES",
                "cnae_principal": "6201501",
                "cnaes": [{"codigo": "6201501", "descricao": "Desenvolvimento de software", "is_principal": True}],
            },
        )

    async def fake_brasilapi(client, cnpj):
        return lookup_service._normalize_brasilapi(
            cnpj,
            {
                "razao_social": "ALPHA TECH LTDA",
                "nome_fantasia": "",
                "descricao_situacao_cadastral": "ATIVA",
                "data_situacao_cadastral": "2024-03-10",
                "opcao_pelo_mei": True,  # base desatualizada ainda marcando MEI
                "data_opcao_pelo_mei": "2023-05-01",
                "opcao_pelo_simples": True,
                "email": None,  # sem e-mail
                "ddd_telefone_1": "27999990000",
                "cep": "29140000",
                "logradouro": "AVENIDA CENTRAL",
                "numero": "100",
                "bairro": "CENTRO",
                "municipio": "CARIACICA",
                "uf": "ES",
                "codigo_municipio_ibge": 3201308,  # IBGE 7 dígitos
                "cnae_fiscal": 6201501,
                "cnae_fiscal_descricao": "Desenvolvimento de software",
            },
        )

    monkeypatch.setattr(LookupService, "_fetch_opencnpj", staticmethod(fake_opencnpj))
    monkeypatch.setattr(LookupService, "_fetch_brasilapi", staticmethod(fake_brasilapi))

    res = _run(LookupService.consultar_cnpj("11.222.333/0001-81"))
    assert res["fonte_principal"] == "opencnpj"
    assert res["fontes_consultadas"] == ["opencnpj", "brasilapi"]
    assert res["data_referencia"] == "2026-01-01"
    # Vence o regime mais recente (Simples, pois saiu do MEI em 2025-12-31 / optou Simples 2026-01-01)
    assert res["regime_tributario"] == "simples"
    # Enriquecimento cruzado: e-mail da OpenCNPJ + IBGE 7 dígitos da BrasilAPI
    assert res["email"] == "fiscal@alpha.com.br"
    assert res["codigo_municipio"] == "3201308"
    assert res["situacao_cadastral"] == "ATIVA"
    assert len(res["divergencias"]) == 1
    assert "Regime tributário divergente" in res["divergencias"][0]


def test_cnpj_fallback_para_receitaws_quando_primarias_falham(monkeypatch):
    lookup_service._CNPJ_CACHE.clear()

    async def fake_none(client, cnpj):
        return None

    async def fake_rws(client, cnpj):
        return lookup_service._normalize_receitaws(
            cnpj,
            {
                "status": "OK",
                "nome": "BETA SERVICOS ME",
                "fantasia": "BETA",
                "situacao": "ATIVA",
                "data_situacao": "15/08/2025",
                "ultima_atualizacao": "2026-12-09T10:00:00.000Z",
                "email": "contato@beta.com.br",
                "telefone": "(11) 3333-4444",
                "cep": "01001-000",
                "logradouro": "PRACA DA SE",
                "numero": "10",
                "bairro": "SE",
                "municipio": "SAO PAULO",
                "uf": "SP",
                "simples": {"optante": True, "data_opcao": "01/01/2025"},
                "simei": {"optante": False},
                "atividade_principal": [{"code": "69.20-6-01", "text": "Atividades de contabilidade"}],
            },
        )

    async def fake_cep(cep):
        return {"codigo_municipio": "3550308"}

    monkeypatch.setattr(LookupService, "_fetch_opencnpj", staticmethod(fake_none))
    monkeypatch.setattr(LookupService, "_fetch_brasilapi", staticmethod(fake_none))
    monkeypatch.setattr(LookupService, "_fetch_receitaws", staticmethod(fake_rws))
    monkeypatch.setattr(LookupService, "consultar_cep", staticmethod(fake_cep))

    res = _run(LookupService.consultar_cnpj("22333444000155"))
    assert res["fonte_principal"] == "receitaws"
    assert res["data_referencia"] == "2026-12-09"
    assert res["regime_tributario"] == "simples"
    assert res["codigo_municipio"] == "3550308"
    assert res["cnae_fiscal"] == "6920601"
    assert res["divergencias"] == []


def test_cnpj_404_quando_todas_fontes_falham(monkeypatch):
    lookup_service._CNPJ_CACHE.clear()

    async def fake_none(client, cnpj):
        return None

    monkeypatch.setattr(LookupService, "_fetch_opencnpj", staticmethod(fake_none))
    monkeypatch.setattr(LookupService, "_fetch_brasilapi", staticmethod(fake_none))
    monkeypatch.setattr(LookupService, "_fetch_receitaws", staticmethod(fake_none))

    with pytest.raises(HTTPException) as exc:
        _run(LookupService.consultar_cnpj("99999999000199"))
    assert exc.value.status_code == 404

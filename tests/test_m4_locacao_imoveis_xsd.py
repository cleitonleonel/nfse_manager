"""Testes dedicados do Marco M4: Locação de Imóveis (LC 214/2025), grupo <imovel> no XSD v1.01 e vencimento mensal."""

from __future__ import annotations

import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DB_FALLBACK_SQLITE", "1")

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Client, init_db  # noqa: E402

init_db()
client = TestClient(app)


def test_m4_calculate_locacao_imovel_residencial_comercial_e_vencimento():
    # 1. Locação Residencial: aluguel R$ 2.600,00 - redutor social R$ 600,00 = base R$ 2.000,00; dia 31 em fev/2026 -> 28/02/2026
    r_res = client.post(
        "/api/tax/calculate-locacao",
        json={
            "valor_aluguel": 2600.0,
            "tipo_locacao": "residencial",
            "dia_vencimento": 31,
            "data_competencia": "2026-02-01",
            "c_cib": "12345678",
            "insc_imob_fisc": "01.02.034.0001",
            "endereco_resumo": "Av. Beira Mar, 100, Centro",
        },
    )
    assert r_res.status_code == 200, r_res.text
    res = r_res.json()
    assert res["redutor_social_aplicado"] == 600.0
    assert res["base_tributavel_ibscbs"] == 2000.0
    assert res["classificacao_sugerida"]["c_class_trib"] == "200027"
    assert res["classificacao_sugerida"]["c_ind_op"] == "020101"
    assert res["classificacao_sugerida"]["reducao_ibscbs_pct"] == 70.0
    assert res["data_vencimento"] == "2026-02-28"
    assert res["data_vencimento_br"] == "28/02/2026"
    assert "28/02/2026" in res["descricao_sugerida"]
    assert "CIB: 12345678" in res["descricao_sugerida"]

    # 2. Locação Comercial: sem redutor social (base integral R$ 5.000,00)
    r_com = client.post(
        "/api/tax/calculate-locacao",
        json={
            "valor_aluguel": 5000.0,
            "tipo_locacao": "comercial",
            "dia_vencimento": 15,
            "data_competencia": "2026-05-01",
        },
    )
    assert r_com.status_code == 200, r_com.text
    com = r_com.json()
    assert com["redutor_social_aplicado"] == 0.0
    assert com["base_tributavel_ibscbs"] == 5000.0
    assert com["data_vencimento"] == "2026-05-15"

    # 3. Redutor limitado ao valor do aluguel (nunca base negativa)
    r_low = client.post(
        "/api/tax/calculate-locacao",
        json={"valor_aluguel": 450.0, "tipo_locacao": "residencial", "quantidade_imoveis": 2},
    )
    assert r_low.status_code == 200
    assert r_low.json()["redutor_social_aplicado"] == 450.0
    assert r_low.json()["base_tributavel_ibscbs"] == 0.0

    # 4. Cenários negativos (400)
    assert client.post("/api/tax/calculate-locacao", json={"valor_aluguel": 1000, "tipo_locacao": "rural"}).status_code == 400
    assert (
        client.post(
            "/api/tax/calculate-locacao",
            json={"valor_aluguel": 1000, "data_competencia": "invalida"},
        ).status_code
        == 400
    )


def test_m4_dps_preview_serializes_imovel_cib_and_end_valid_xsd_v101():
    db = SessionLocal()
    try:
        db.query(Client).filter(Client.cnpj == "11222333000181").delete()
        c_loc = Client(
            razao_social="Locadora M4 LTDA",
            cnpj="11222333000181",
            codigo_municipio="3201308",
            regime_tributario="normal",
            ambiente_padrao="homologacao",
        )
        db.add(c_loc)
        db.commit()
        client_id = c_loc.id
    finally:
        db.close()

    base_payload = {
        "client_id": client_id,
        "serie_dps": "900",
        "numero_dps": 10,
        "ambiente": "homologacao",
        "incluir_ibscbs": True,
        "prestador": {
            "cnpj": "11222333000181",
            "codigo_municipio": "3201308",
            "regime": "normal",
        },
        "tomador": {
            "documento": "52998224725",
            "razao_social": "LOCATARIO TESTE LTDA",
            "endereco": {
                "codigo_municipio": "3201308",
                "cep": "29140000",
                "logradouro": "AV CENTRAL",
                "numero": "100",
                "bairro": "CENTRO",
            },
        },
        "servico": {
            "codigo_municipio_prestacao": "3201308",
            "cTribNac": "030301",
            "cNBS": "118053100",
            "cClassTrib": "200027",
            "indop": "020101",
            "descricao": "Locacao de imovel residencial competencia 02/2026.",
            "valor": 2000.0,
            "aliquota_iss": 0.0,
            "imovel": {
                "inscImobFisc": "01.02.034.0001",
                "cCIB": "12345678",
            },
            "temImovel": True,
        },
    }

    # 1. Grupo <imovel> com <inscImobFisc> + <cCIB> válido no XSD v1.01
    r_cib = client.post("/api/adn/dps/preview", json=base_payload)
    assert r_cib.status_code == 200, r_cib.text
    res_cib = r_cib.json()
    assert res_cib["validacao_xsd"]["valido"] is True, res_cib["validacao_xsd"]
    assert "<imovel>" in res_cib["xml_dps"]
    assert "<inscImobFisc>01.02.034.0001</inscImobFisc>" in res_cib["xml_dps"]
    assert "<cCIB>12345678</cCIB>" in res_cib["xml_dps"]

    # 2. Grupo <imovel> com <end> (CEP + xLgr + nro + xCpl + xBairro) válido no XSD v1.01
    payload_end = {
        **base_payload,
        "servico": {
            **base_payload["servico"],
            "imovel": {
                "inscImobFisc": "998877",
                "end": {
                    "CEP": "29140000",
                    "xLgr": "AV BEIRA MAR",
                    "nro": "250",
                    "xCpl": "APTO 302",
                    "xBairro": "PRAIA DA COSTA",
                },
            },
        },
    }
    r_end = client.post("/api/adn/dps/preview", json=payload_end)
    assert r_end.status_code == 200, r_end.text
    res_end = r_end.json()
    assert res_end["validacao_xsd"]["valido"] is True, res_end["validacao_xsd"]
    assert "<imovel>" in res_end["xml_dps"]
    assert "<CEP>29140000</CEP>" in res_end["xml_dps"]
    assert "<xLgr>AV BEIRA MAR</xLgr>" in res_end["xml_dps"]
    assert "<xBairro>PRAIA DA COSTA</xBairro>" in res_end["xml_dps"]

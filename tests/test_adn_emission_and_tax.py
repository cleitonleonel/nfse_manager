"""Suíte completa de testes automatizados do nfse_manager para:
1. CRUD de Clientes com campos fiscais ADN / Sefin Nacional v1.01
2. Endpoints e serviço de Catálogos Fiscais (CST, cClassTrib, cTribNac, LC 116, Anexo VIII, cIndOp, Favoritos)
3. Calculadora Tributária e Validador de Regras IBS/CBS (NT 1.101 / LC 214/2025)
4. Preview, Emissão, Cancelamento (e101101), Substituição (<subst> + e105102) e Parâmetros Municipais via AdnService
"""

import base64
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import resolve_storage_path
from app.database import SessionLocal
from app.main import app
from app.models import Client, Invoice, init_db
from pynfse.adn import (
    DpsSigner,
    XsdValidator,
    build_dps_xml,
    build_evento_cancelamento_xml,
    build_evento_substituicao_xml,
    calcular_tributacao,
    formatar_id_dps,
    listar_cclasstrib,
    listar_cst,
    listar_indop,
    listar_servicos_ctribnac,
    obter_cclasstrib,
    obter_servico_ctribnac,
)


@pytest.fixture(scope="module")
def test_pfx_file(tmp_path_factory) -> tuple[str, str, bytes]:
    """Gera um certificado A1 .pfx RSA-2048 temporário via pynfse.adn.DpsSigner."""
    password = "testpassword123"
    pfx_bytes = DpsSigner.gerar_pfx_autoassinado(
        cnpj="12345678000113",
        razao_social="EMPRESA TESTE LTDA",
        senha=password,
    )
    pfx_dir = tmp_path_factory.mktemp("certs")
    pfx_path = pfx_dir / "test_cert.pfx"
    pfx_path.write_bytes(pfx_bytes)
    return str(pfx_path), password, pfx_bytes


@pytest.fixture(scope="module")
def api_client() -> TestClient:
    init_db()
    return TestClient(app)


# ==============================================================================
# 1. TESTES DE CRUD DE CLIENTES COM CAMPOS FISCAIS ADN v1.01
# ==============================================================================


def test_client_fiscal_fields_crud(api_client: TestClient, test_pfx_file: tuple[str, str, bytes]):
    pfx_path, pfx_password, _ = test_pfx_file
    cnpj_crud = "98765432000198"

    db = SessionLocal()
    try:
        old = db.query(Client).filter(Client.cnpj == cnpj_crud).first()
        if old:
            db.delete(old)
            db.commit()
    finally:
        db.close()

    r_create = api_client.post(
        "/api/clients",
        data={
            "cnpj": cnpj_crud,
            "razao_social": "PRESTADOR FISCAL CRUD LTDA",
            "username": cnpj_crud,
            "password": "secret",
            "cert_password": pfx_password,
            "inscricao_municipal": "123456",
            "codigo_municipio": "5208707",
            "uf": "GO",
            "cep": "74805100",
            "logradouro": "AV T-63",
            "numero": "500",
            "complemento": "SALA 10",
            "bairro": "SETOR BUENO",
            "telefone": "6230001122",
            "email": "fiscal@prestador.com.br",
            "regime_tributario": "simples",
            "regime_apuracao_sn": "1",
            "regime_especial": "0",
            "serie_dps_padrao": "800",
            "ultimo_numero_dps": 5,
            "ambiente_padrao": "homologacao",
        },
        files={"cert_file": ("test.pfx", Path(pfx_path).read_bytes(), "application/x-pkcs12")},
    )
    assert r_create.status_code == 200, r_create.text
    created = r_create.json()
    cid = created["id"]
    assert created["inscricao_municipal"] == "123456"
    assert created["codigo_municipio"] == "5208707"
    assert created["regime_tributario"] == "simples"
    assert created["serie_dps_padrao"] == "800"
    assert created["ultimo_numero_dps"] == 5
    assert created["cert_path"].replace("\\", "/") == f"{cnpj_crud}/test.pfx"
    resolved_cert = resolve_storage_path(created["cert_path"], kind="certs")
    assert resolved_cert is not None and resolved_cert.exists()

    # Atualiza campos fiscais via PUT
    r_upd = api_client.put(
        f"/api/clients/{cid}",
        data={
            "regime_tributario": "normal",
            "serie_dps_padrao": "901",
            "ultimo_numero_dps": 12,
        },
    )
    assert r_upd.status_code == 200, r_upd.text
    updated = r_upd.json()
    assert updated["regime_tributario"] == "normal"
    assert updated["serie_dps_padrao"] == "901"
    assert updated["ultimo_numero_dps"] == 12

    # Remove cliente temporário
    r_del = api_client.delete(f"/api/clients/{cid}")
    assert r_del.status_code == 200


# ==============================================================================
# 2. TESTES DOS CATÁLOGOS FISCAIS (cClassTrib, CST, cTribNac, LC 116, Anexo VIII, cIndOp)
# ==============================================================================


def test_catalog_counts_and_lookup():
    assert len(listar_cst()) >= 18
    assert len(listar_cclasstrib(apenas_nfse=False)) >= 138
    assert len(listar_servicos_ctribnac()) >= 338
    assert len(listar_indop()) >= 28

    ct_saude = obter_cclasstrib("200029")
    assert ct_saude is not None
    assert ct_saude["cst"] == "200"
    assert ct_saude["perc_red_ibs"] == 60.0
    assert ct_saude["perc_red_cbs"] == 60.0

    ct_prouni = obter_cclasstrib("200025")
    assert ct_prouni is not None
    assert ct_prouni["perc_red_ibs"] == 60.0
    assert ct_prouni["perc_red_cbs"] == 100.0

    srv = obter_servico_ctribnac("010101")
    assert srv is not None
    assert srv["item_lc116"] == "01.01"
    assert "Análise e desenvolvimento de sistemas" in srv["descricao"]


def test_catalog_api_endpoints_comprehensive(api_client: TestClient):
    r_cst = api_client.get("/api/catalogs/cst")
    assert r_cst.status_code == 200
    assert len(r_cst.json()) == 18

    r_cst_nfse = api_client.get("/api/catalogs/cst", params={"apenas_nfse": True})
    assert r_cst_nfse.status_code == 200
    assert len(r_cst_nfse.json()) > 5

    r_ct = api_client.get("/api/catalogs/cclasstrib", params={"cst": "200"})
    assert r_ct.status_code == 200
    assert len(r_ct.json()) > 30

    r_ct_anexo = api_client.get("/api/catalogs/cclasstrib", params={"apenas_anexo_viii": True})
    assert r_ct_anexo.status_code == 200
    assert len(r_ct_anexo.json()) >= 27

    r_ct_detail = api_client.get("/api/catalogs/cclasstrib/200029")
    assert r_ct_detail.status_code == 200
    assert r_ct_detail.json()["cst"] == "200"

    r_ct_404 = api_client.get("/api/catalogs/cclasstrib/999999")
    assert r_ct_404.status_code == 404

    r_srv = api_client.get("/api/catalogs/servicos", params={"q": "sistemas"})
    assert r_srv.status_code == 200
    assert len(r_srv.json()) >= 1

    r_srv_detail = api_client.get("/api/catalogs/servicos/010101")
    assert r_srv_detail.status_code == 200
    assert len(r_srv_detail.json()["correlacoes_anexo_viii"]) >= 1

    r_srv_404 = api_client.get("/api/catalogs/servicos/999999")
    assert r_srv_404.status_code == 404

    r_lc116 = api_client.get("/api/catalogs/lc116")
    assert r_lc116.status_code == 200
    assert len(r_lc116.json()) > 100

    r_corr = api_client.get(
        "/api/catalogs/correlacoes",
        params={"c_trib_nac": "010101", "c_class_trib": "000001"},
    )
    assert r_corr.status_code == 200
    assert len(r_corr.json()) >= 1

    r_indop = api_client.get("/api/catalogs/indop")
    assert r_indop.status_code == 200
    assert len(r_indop.json()) >= 28

    r_nbs = api_client.get("/api/catalogs/nbs", params={"limite": 1500})
    assert r_nbs.status_code == 200
    nbs_items = r_nbs.json()
    assert len(nbs_items) >= 920

    r_nbs_anexo = api_client.get("/api/catalogs/nbs", params={"apenas_anexo_viii": True, "limite": 1500})
    assert r_nbs_anexo.status_code == 200
    assert 600 <= len(r_nbs_anexo.json()) < len(nbs_items)

    # NBS fora do Anexo VIII deve retornar regra geral (CST 000 / cClassTrib 000001 / cIndOp 100301)
    nao_anexo = next(item["cNBS"] for item in nbs_items if not item.get("no_anexo_viii"))
    r_nbs_comb_rg = api_client.get(f"/api/catalogs/nbs/{nao_anexo}/combinacoes")
    assert r_nbs_comb_rg.status_code == 200
    comb_rg = r_nbs_comb_rg.json()
    assert comb_rg["regra_geral"] is True
    assert comb_rg["possui_correlacoes"] is True
    assert any(c["codigo"] == "000001" for c in comb_rg["cclasstrib_compativeis"])

    r_status = api_client.get("/api/catalogs/status")
    assert r_status.status_code == 200
    st = r_status.json()
    assert st["totais"]["nbs"] >= 920
    assert st["totais"]["cclasstrib"] >= 173
    assert st["versao_db"]

    r_fav = api_client.get("/api/catalogs/favoritos")
    assert r_fav.status_code == 200
    assert len(r_fav.json()) >= 6


def test_catalog_sync_uses_configured_override_dir(api_client: TestClient, tmp_path, monkeypatch):
    from unittest.mock import patch

    monkeypatch.setenv("NFSE_CATALOGS_DIR", str(tmp_path / "custom_catalogs"))
    fake_sync = {
        "atualizado": True,
        "destino_dir": str(tmp_path / "custom_catalogs"),
        "metadados": {
            "versao_db": "V0099",
            "data_versao_db": "2026-12-01",
            "totais": {"nbs": 920, "cclasstrib": 173, "indop": 48},
        },
    }
    with patch("app.services.adn_service.atualizar_catalogos_oficiais", return_value=fake_sync) as mock_sync:
        r = api_client.post("/api/catalogs/sync?force=true")
    assert r.status_code == 200, r.text
    assert r.json()["metadados"]["versao_db"] == "V0099"
    mock_sync.assert_called_once()
    assert mock_sync.call_args.kwargs["destino_dir"] == tmp_path / "custom_catalogs"
    assert mock_sync.call_args.kwargs["force"] is True


# ==============================================================================
# 3. TESTES DA CALCULADORA TRIBUTÁRIA E REGRAS IBS/CBS (NT 1.101 / LC 214/2025)
# ==============================================================================


def test_tax_calculator_2026_vs_2027_vs_2033_and_reductions():
    # Cenário 1: Regime Normal em 2026 - Tributação Integral (000001)
    res_2026 = calcular_tributacao(
        valor_servicos=10000.00,
        ano_competencia=2026,
        regime_prestador="normal",
        aliquota_iss_informada=5.0,
        iss_retido=False,
        reter_federais=True,
        cClassTrib="000001",
        p_ibs_uf=0.10,
        p_ibs_mun=0.00,
        p_cbs=0.90,
    )
    assert res_2026["iss"]["valor"] == 500.00
    assert res_2026["retencoes_federais"]["pis"] == 65.00
    assert res_2026["retencoes_federais"]["cofins"] == 300.00
    # vBC = 10000 - 500 (ISS) - 65 (PIS) - 300 (COFINS) = 9135.00
    assert res_2026["reforma_tributaria"]["vBC"] == 9135.00
    # 9135.00 * 0.10% = 9.135 exato -> 9.14 pela ABNT NBR 5891 / Decimal ROUND_HALF_EVEN (ADR003 RFB)
    assert res_2026["reforma_tributaria"]["valor_ibs_uf"] == 9.14
    assert res_2026["reforma_tributaria"]["valor_cbs"] == 82.22
    assert res_2026["valor_total_nf"] == res_2026["valor_liquido"]

    # Cenário 2: Em 2027, PIS/COFINS são extintos e vTotNF soma IBS + CBS por fora
    res_2027 = calcular_tributacao(
        valor_servicos=10000.00,
        ano_competencia=2027,
        regime_prestador="normal",
        aliquota_iss_informada=5.0,
        iss_retido=False,
        reter_federais=False,
        cClassTrib="000001",
        p_ibs_uf=0.05,
        p_ibs_mun=0.05,
        p_cbs=8.80,
    )
    assert res_2027["reforma_tributaria"]["vBC"] == 9500.00
    assert res_2027["valor_total_nf"] == round(
        res_2027["valor_liquido"]
        + res_2027["reforma_tributaria"]["valor_ibs"]
        + res_2027["reforma_tributaria"]["valor_cbs"],
        2,
    )

    # Cenário 3: Em 2033+, ISSQN também é extinto (vBC não deduz ISSQN)
    res_2033 = calcular_tributacao(
        valor_servicos=10000.00,
        ano_competencia=2033,
        regime_prestador="normal",
        aliquota_iss_informada=5.0,
        cClassTrib="000001",
        desconto_incondicionado=200.0,
        reembolso_repasse_ressarcimento=300.0,
        deducao_reducao_ibscbs=500.0,
    )
    assert res_2033["reforma_tributaria"]["vBC"] == 9000.00

    # Cenário 4: Saúde (200029 -> redução de 60% na alíquota)
    res_saude = calcular_tributacao(
        valor_servicos=1000.00,
        ano_competencia=2026,
        regime_prestador="normal",
        aliquota_iss_informada=2.0,
        cClassTrib="200029",
        p_ibs_uf=1.00,
        p_ibs_mun=0.50,
        p_cbs=2.00,
    )
    assert res_saude["reforma_tributaria"]["cst"] == "200"
    assert res_saude["reforma_tributaria"]["ibs_uf"]["pRedAliqUF"] == 60.0
    assert res_saude["reforma_tributaria"]["ibs_uf"]["pAliqEfetUF"] == 0.40
    assert res_saude["reforma_tributaria"]["ibs_mun"]["pAliqEfetMun"] == 0.20
    assert res_saude["reforma_tributaria"]["cbs"]["pAliqEfetCBS"] == 0.80

    # Cenário 5: Prouni (200025 -> redução assimétrica: 60% IBS e 100% CBS)
    res_prouni = calcular_tributacao(
        valor_servicos=1000.00,
        ano_competencia=2026,
        regime_prestador="normal",
        aliquota_iss_informada=2.0,
        cClassTrib="200025",
        p_ibs_uf=1.00,
        p_ibs_mun=0.0,
        p_cbs=2.00,
    )
    assert res_prouni["reforma_tributaria"]["ibs_uf"]["pRedAliqUF"] == 60.0
    assert res_prouni["reforma_tributaria"]["cbs"]["pRedAliqCBS"] == 100.0
    assert res_prouni["reforma_tributaria"]["valor_cbs"] == 0.00

    # Cenário 6: Profissão Regulamentada (200052 -> redução de 30%) e Locação Imóvel (200027 -> redução de 70%)
    res_prof = calcular_tributacao(
        valor_servicos=1000.00,
        ano_competencia=2026,
        regime_prestador="normal",
        cClassTrib="200052",
        p_ibs_uf=1.00,
        p_cbs=1.00,
    )
    assert res_prof["reforma_tributaria"]["ibs_uf"]["pRedAliqUF"] == 30.0
    assert res_prof["reforma_tributaria"]["cbs"]["pRedAliqCBS"] == 30.0

    res_loc = calcular_tributacao(
        valor_servicos=1000.00,
        ano_competencia=2026,
        regime_prestador="normal",
        cClassTrib="200027",
        p_ibs_uf=1.00,
        p_cbs=1.00,
    )
    assert res_loc["reforma_tributaria"]["ibs_uf"]["pRedAliqUF"] == 70.0
    assert res_loc["reforma_tributaria"]["cbs"]["pRedAliqCBS"] == 70.0


def test_tax_api_special_regimes_and_validation_rules(api_client: TestClient):
    # 1. Endpoint /api/tax/calculate com Diferimento, Crédito Presumido, Tributação Regular e Compra Governamental
    r_calc = api_client.post(
        "/api/tax/calculate",
        json={
            "valor_servicos": 10000.0,
            "regime_prestador": "simples",
            "apurar_ibscbs_simples": True,
            "cClassTrib": "200029",
            "cIndOp": "030101",
            "cTribNac": "040101",
            "ano_competencia": 2027,
            "iss_retido": True,
            "p_ibs_uf": 1.0,
            "p_ibs_mun": 0.5,
            "p_cbs": 2.0,
            "p_dif_uf": 50.0,
            "p_dif_cbs": 50.0,
            "c_cred_pres": "01",
            "p_cred_pres_ibs": 2.0,
            "p_cred_pres_cbs": 3.0,
            "cst_reg": "000",
            "c_class_trib_reg": "000001",
            "tp_ente_gov": 1,
            "p_redutor_gov": 10.0,
        },
    )
    assert r_calc.status_code == 200
    calc_json = r_calc.json()
    assert calc_json["iss"]["retido"] is True
    # Em 2027 com tp_ente_gov=1 (União), Art. 473 redistribui IBS UF/Mun para CBS -> diferimento incide na CBS
    assert calc_json["reforma_tributaria"]["ibs_uf"]["pAliqEfetUF"] == 0.0
    assert calc_json["reforma_tributaria"]["cbs"]["vDifCBS"] > 0
    assert calc_json["reforma_tributaria"]["credito_presumido"]["cCredPres"] == "01"
    assert calc_json["reforma_tributaria"]["tributacao_regular"]["cClassTribReg"] == "000001"
    assert calc_json["reforma_tributaria"]["compras_governamentais"]["tpEnteGov"] == 1
    assert calc_json["reforma_tributaria"]["compras_governamentais"]["redistribuido"] is True

    # 2. CST incompatível com cClassTrib -> erro E0959
    r_bad = api_client.post(
        "/api/tax/validate-ibscbs",
        json={"cClassTrib": "200029", "cst": "000", "cIndOp": "030101"},
    )
    assert r_bad.status_code == 200
    assert r_bad.json()["valido"] is False
    assert any("E0959" in err["codigo"] for err in r_bad.json()["erros"])

    # 3. cClassTrib inexistente -> erro E0958
    r_not_found = api_client.post(
        "/api/tax/validate-ibscbs",
        json={"cClassTrib": "999999", "cst": "999"},
    )
    assert r_not_found.status_code == 200
    assert r_not_found.json()["valido"] is False
    assert any("E0958" in err["codigo"] for err in r_not_found.json()["erros"])

    # 4. Construção civil (070201) com grupo imóvel em IBSCBS -> erro E0931
    r_imovel = api_client.post(
        "/api/tax/validate-ibscbs",
        json={
            "cClassTrib": "200027",
            "cst": "200",
            "cIndOp": "020101",
            "cTribNac": "070201",
            "temImovel": True,
        },
    )
    assert r_imovel.status_code == 200
    assert r_imovel.json()["valido"] is False
    assert any("E0931" in err["codigo"] for err in r_imovel.json()["erros"])

    # 5. tpOper = 2 sem gRefNFSe -> erro E0905; indDest = 0 com destinatário -> erro E0910
    r_oper = api_client.post(
        "/api/tax/validate-ibscbs",
        json={
            "cClassTrib": "000001",
            "cst": "000",
            "tpOper": 2,
            "temRefNFSe": False,
            "indDest": 0,
            "temDestinatario": True,
        },
    )
    assert r_oper.status_code == 200
    codigos_erro = {e["codigo"] for e in r_oper.json()["erros"]}
    assert "E0905" in codigos_erro
    assert "E0910" in codigos_erro

    # 6. Doação / Estorno de crédito (410026) sem indDoacao -> erro E0966
    r_doacao = api_client.post(
        "/api/tax/validate-ibscbs",
        json={"cClassTrib": "410026", "cst": "410"},
    )
    assert r_doacao.status_code == 200
    assert any("E0966" in e["codigo"] for e in r_doacao.json()["erros"])


# ==============================================================================
# 4. TESTES DE PREVIEW, EMISSÃO, CANCELAMENTO, SUBSTITUIÇÃO E PARÂMETROS MUNICIPAIS
# ==============================================================================


def test_dps_evento_xsd_and_xmldsig(test_pfx_file: tuple[str, str, bytes]):
    pfx_path, pfx_password, _ = test_pfx_file
    signer = DpsSigner(pfx_path=pfx_path, pfx_password=pfx_password)

    prestador = {
        "cnpj": "12345678000113",
        "codigo_municipio": "5208707",
        "regime": "simples",
        "reg_ap_trib_sn": "1",
        "reg_esp_trib": "0",
    }
    tomador = {
        "documento": "12345678000195",
        "razao_social": "CLIENTE TESTE LTDA",
        "endereco": {
            "codigo_municipio": "5208707",
            "cep": "74805100",
            "logradouro": "AV T-63",
            "numero": "1200",
            "bairro": "SETOR BUENO",
        },
    }
    servico = {
        "codigo_municipio_prestacao": "5208707",
        "cTribNac": "010101",
        "descricao": "Desenvolvimento de sistema web sob encomenda",
        "cNBS": "115021000",
        "valor": 2500.00,
        "cClassTrib": "000001",
        "indop": "030101",
    }
    tributacao = calcular_tributacao(
        valor_servicos=2500.00,
        regime_prestador="simples",
        cClassTrib="000001",
        cIndOp="030101",
        cTribNac="010101",
        cNBS="115021000",
    )

    xml_dps = build_dps_xml(
        prestador=prestador,
        tomador=tomador,
        intermediario=None,
        servico=servico,
        tributacao=tributacao,
        serie_dps="900",
        numero_dps=123,
        ambiente="homologacao",
        incluir_ibscbs=True,
    )
    id_dps = formatar_id_dps("5208707", "12345678000113", "900", 123)
    assert len(id_dps) == 45
    assert id_dps.startswith("DPS")

    val_unsigned = XsdValidator.validar_dps(xml_dps)
    assert val_unsigned["valido"] is True, val_unsigned["erros"]

    xml_dps_signed = signer.sign_xml(xml_dps, tag_to_sign="infDPS")
    val_signed = XsdValidator.validar_dps(xml_dps_signed)
    assert val_signed["valido"] is True, val_signed["erros"]

    chave_50 = "52087072212345678000113202604000000000012310123456"
    xml_canc = build_evento_cancelamento_xml(
        chave_nfse=chave_50,
        documento_autor="12345678000113",
        motivo_codigo=1,
        motivo_descricao="Erro no preenchimento da discriminacao do servico prestado",
        ambiente=2,
    )
    val_canc = XsdValidator.validar_evento(signer.sign_xml(xml_canc, tag_to_sign="infPedReg"))
    assert val_canc["valido"] is True, val_canc["erros"]

    chave_substituta = "52087072212345678000113202604000000000012410654321"
    xml_subst_evt = build_evento_substituicao_xml(
        chave_nfse_substituida=chave_50,
        chave_nfse_substituta=chave_substituta,
        documento_autor="12345678000113",
        motivo_codigo="02",
        motivo_descricao="Substituicao da nota fiscal por alteracao de valor do servico",
        ambiente=2,
    )
    val_subst_evt = XsdValidator.validar_evento(signer.sign_xml(xml_subst_evt, tag_to_sign="infPedReg"))
    assert val_subst_evt["valido"] is True, val_subst_evt["erros"]


def test_emission_api_endpoints_offline_and_online_mocked(
    api_client: TestClient, test_pfx_file: tuple[str, str, bytes]
):
    pfx_path, pfx_password, pfx_bytes = test_pfx_file
    pfx_b64 = base64.b64encode(pfx_bytes).decode("ascii")

    db = SessionLocal()
    try:
        existing = db.query(Client).filter(Client.cnpj == "12345678000113").first()
        if existing:
            db.query(Invoice).filter(Invoice.client_id == existing.id).delete()
            db.delete(existing)
            db.commit()

        client_obj = Client(
            razao_social="EMPRESA TESTE EMISSAO ADN LTDA",
            cnpj="12345678000113",
            username="12345678000113",
            password="123",
            cert_path=pfx_path,
            cert_password=pfx_password,
            codigo_municipio="5208707",
            uf="GO",
            regime_tributario="simples",
            regime_apuracao_sn="1",
            regime_especial="0",
            serie_dps_padrao="900",
            ultimo_numero_dps=10,
            ambiente_padrao="homologacao",
        )
        db.add(client_obj)
        db.commit()
        db.refresh(client_obj)
        client_id = client_obj.id
    finally:
        db.close()

    tomador_payload = {
        "documento": "12345678000195",
        "razao_social": "TOMADOR TESTE S.A.",
        "endereco": {
            "codigo_municipio": "5208707",
            "cep": "74805100",
            "logradouro": "AV T-63",
            "numero": "100",
            "bairro": "SETOR BUENO",
        },
    }
    servico_payload = {
        "codigo_municipio_prestacao": "5208707",
        "cTribNac": "010101",
        "descricao": "Consultoria e desenvolvimento em tecnologia da informacao",
        "cNBS": "115021000",
        "valor": 5000.00,
        "cClassTrib": "000001",
        "indop": "030101",
    }

    # 1. Preview DPS (/api/adn/dps/preview)
    r_prev = api_client.post(
        "/api/adn/dps/preview",
        json={
            "client_id": client_id,
            "tomador": tomador_payload,
            "servico": servico_payload,
        },
    )
    assert r_prev.status_code == 200, r_prev.text
    assert r_prev.json()["validacao_xsd"]["valido"] is True
    assert r_prev.json()["numero_dps"] == 11

    # 2. Emitir DPS com transmissão online mockada (transmitir=True) e certificado via Base64
    chave_autorizada = "52087072212345678000113202604000000000001110123456"
    with patch(
        "app.services.adn_service.AdnNfseClient.emitir_dps",
        new_callable=AsyncMock,
        return_value={
            "sucesso": True,
            "status_code": 201,
            "chave_acesso": chave_autorizada,
            "nfse_xml": "<NFSe versao='1.01'/>",
            "mensagem": "Autorizada com sucesso",
        },
    ):
        r_emit = api_client.post(
            "/api/adn/dps/emitir",
            json={
                "client_id": client_id,
                "transmitir": True,
                "certificado_pfx_b64": pfx_b64,
                "senha_certificado": pfx_password,
                "tomador": tomador_payload,
                "servico": servico_payload,
            },
        )
    assert r_emit.status_code == 200, r_emit.text
    emit_data = r_emit.json()
    assert emit_data["validacao_xsd"]["valido"] is True
    assert emit_data["assinado_com_certificado"] is True
    assert emit_data["chave_acesso"] == chave_autorizada
    assert emit_data["envio_adn"]["sucesso"] is True
    assert emit_data["xml_dps_path"].replace("\\", "/").startswith("adn/dps/")
    resolved_dps = resolve_storage_path(emit_data["xml_dps_path"], kind="downloads")
    assert resolved_dps is not None and resolved_dps.exists()
    invoice_id_emitida = emit_data["invoice_id"]

    # 3. Substituir a NFS-e recém-emitida (/api/adn/nfse/substituir) com transmissão online mockada
    chave_substituta_online = "52087072212345678000113202604000000000001210654321"
    with patch(
        "app.services.adn_service.AdnNfseClient.emitir_dps",
        new_callable=AsyncMock,
        return_value={
            "sucesso": True,
            "status_code": 201,
            "chave_acesso": chave_substituta_online,
            "mensagem": "Substituta autorizada",
        },
    ):
        r_subst = api_client.post(
            "/api/adn/nfse/substituir",
            json={
                "client_id": client_id,
                "invoice_id_substituida": invoice_id_emitida,
                "chave_nfse_substituida": chave_autorizada,
                "motivo_codigo": "02",
                "motivo_descricao": "Substituicao de NFS-e para retificacao do valor do servico prestado",
                "transmitir": True,
                "tomador": tomador_payload,
                "servico": {**servico_payload, "valor": 6000.00},
            },
        )
    assert r_subst.status_code == 200, r_subst.text
    subst_data = r_subst.json()
    assert subst_data["validacao_xsd_dps"]["valido"] is True
    assert subst_data["validacao_xsd_evento_e105102"]["valido"] is True
    assert subst_data["chave_nfse_substituta"] == chave_substituta_online
    assert f"<chSubstda>{chave_autorizada}</chSubstda>" in subst_data["xml_dps_substituta"]

    # Verifica que a nota original ficou com status='substituida' no banco
    db = SessionLocal()
    try:
        inv_orig = db.query(Invoice).filter(Invoice.id == invoice_id_emitida).first()
        assert inv_orig is not None
        assert inv_orig.status == "substituida"
        assert inv_orig.chave_substituta == chave_substituta_online
    finally:
        db.close()

    # 4. Cancelar a NFS-e substituta (/api/adn/nfse/cancelar) com transmissão online mockada
    with patch(
        "app.services.adn_service.AdnNfseClient.enviar_evento",
        new_callable=AsyncMock,
        return_value={"sucesso": True, "status_code": 200, "resposta": {"ok": True}},
    ):
        r_canc = api_client.post(
            "/api/adn/nfse/cancelar",
            json={
                "client_id": client_id,
                "chave_nfse": chave_substituta_online,
                "motivo_codigo": 1,
                "motivo_descricao": "Cancelamento de nota fiscal emitida em duplicidade no teste",
                "transmitir": True,
            },
        )
    assert r_canc.status_code == 200, r_canc.text
    canc_data = r_canc.json()
    assert canc_data["validacao_xsd"]["valido"] is True
    assert "<e101101>" in canc_data["xml_assinado"]

    db = SessionLocal()
    try:
        inv_sub = db.query(Invoice).filter(Invoice.chave == chave_substituta_online).first()
        assert inv_sub is not None
        assert inv_sub.status == "cancelada"
        assert inv_sub.data_cancelamento is not None
    finally:
        db.close()

    # 5. Consultar parâmetros municipais (/api/adn/parametros-municipais/{cod_ibge})
    with patch(
        "app.services.adn_service.AdnNfseClient.consultar_parametros_municipais",
        new_callable=AsyncMock,
        return_value={"sucesso": True, "status_code": 200, "municipio": "5208707", "dados": {"convenio": "ATIVO"}},
    ):
        r_mun = api_client.get("/api/adn/parametros-municipais/5208707")
    assert r_mun.status_code == 200
    assert r_mun.json()["sucesso"] is True
    assert r_mun.json()["dados"]["convenio"] == "ATIVO"


# ==============================================================================
# 5. TESTES DE CADASTROS RECORRENTES, LOOKUP CNPJ/CEP, FILA DE CONTINGÊNCIA,
#    ENVIO DE E-MAIL SMTP E COFRE ADN (DistDFe / NSU)
# ==============================================================================


def test_recurring_customers_and_service_items_and_one_click_emission(
    api_client: TestClient, test_pfx_file: tuple[str, str, bytes]
):
    pfx_path, pfx_password, _ = test_pfx_file

    db = SessionLocal()
    try:
        client_obj = db.query(Client).filter(Client.cnpj == "12345678000113").first()
        assert client_obj is not None
        client_obj.smtp_host = "smtp.teste.com.br"
        client_obj.smtp_port = 587
        client_obj.smtp_user = "fiscal@empresa.com.br"
        client_obj.smtp_password = "senha_smtp_secreta"
        client_obj.smtp_from = "fiscal@empresa.com.br"
        db.commit()
        client_id = client_obj.id
    finally:
        db.close()

    # 1. Cadastra Tomador Recorrente (/api/customers)
    r_cust = api_client.post(
        "/api/customers",
        json={
            "client_id": client_id,
            "documento": "12.345.678/0001-95",
            "razao_social": "TOMADOR RECORRENTE S.A.",
            "email": "financeiro@tomador.com.br",
            "cep": "74805-100",
            "logradouro": "AV T-63",
            "numero": "900",
            "bairro": "SETOR BUENO",
            "codigo_municipio": "5208707",
            "uf": "GO",
        },
    )
    assert r_cust.status_code == 200, r_cust.text
    customer_id = r_cust.json()["id"]
    assert r_cust.json()["documento"] == "12345678000195"

    # 2. Cadastra Serviço Recorrente (/api/service-items) informando apenas c_trib_nac (autocompleta Anexo VIII)
    r_srv = api_client.post(
        "/api/service-items",
        json={
            "client_id": client_id,
            "titulo": "Consultoria Mensal em TI",
            "descricao": "Servicos mensais de desenvolvimento e arquitetura de software",
            "valor_unitario": 3800.00,
            "c_trib_nac": "010101",
            "aliquota_iss": 2.5,
        },
    )
    assert r_srv.status_code == 200, r_srv.text
    srv_json = r_srv.json()
    service_item_id = srv_json["id"]
    assert srv_json["c_trib_nac"] == "010101"
    assert len(srv_json["c_nbs"]) == 9
    assert len(srv_json["c_class_trib"]) == 6

    # 3. Emissão em 1 clique usando customer_id + service_item_id, simulando queda de conexão -> Fila de Contingência
    with patch(
        "app.services.adn_service.AdnNfseClient.emitir_dps",
        new_callable=AsyncMock,
        side_effect=RuntimeError("Timeout ao conectar na Sefin Nacional"),
    ):
        r_contingencia = api_client.post(
            "/api/adn/dps/emitir",
            json={
                "client_id": client_id,
                "customer_id": customer_id,
                "service_item_id": service_item_id,
                "transmitir": True,
            },
        )
    assert r_contingencia.status_code == 200, r_contingencia.text
    cont_data = r_contingencia.json()
    assert cont_data["status_nota"] == "fila_contingencia"
    invoice_fila_id = cont_data["invoice_id"]

    # 4. Verifica que a nota aparece em GET /api/adn/fila
    r_fila = api_client.get("/api/adn/fila", params={"client_id": client_id})
    assert r_fila.status_code == 200
    ids_na_fila = [item["id"] for item in r_fila.json()]
    assert invoice_fila_id in ids_na_fila

    # 5. Reenvia a fila (/api/adn/fila/reenviar) quando a conexão retorna
    chave_reenviada = "52087072212345678000113202604000000000009910777777"
    with (
        patch(
            "app.services.adn_service.AdnNfseClient.consultar_dps",
            new_callable=AsyncMock,
            return_value={"sucesso": False, "status_code": 404, "conteudo": None},
        ),
        patch(
            "app.services.adn_service.AdnNfseClient.emitir_dps",
            new_callable=AsyncMock,
            return_value={
                "sucesso": True,
                "status_code": 201,
                "chave_acesso": chave_reenviada,
                "nfse_xml": "<NFSe versao='1.01'><infNFSe Id='NFS52087072212345678000113202604000000000009910777777'/></NFSe>",
            },
        ),
    ):
        r_reenvio = api_client.post(
            "/api/adn/fila/reenviar",
            json={"client_id": client_id, "invoice_ids": [invoice_fila_id]},
        )
    assert r_reenvio.status_code == 200, r_reenvio.text
    assert r_reenvio.json()["autorizadas"] == 1
    assert r_reenvio.json()["falhas"] == 0

    # 6. Envia a NFS-e por e-mail (/api/adn/nfse/{id}/enviar-email) via SMTP do cliente e via fallback do sistema
    with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
        r_email = api_client.post(
            f"/api/adn/nfse/{invoice_fila_id}/enviar-email",
            json={"mensagem": "Segue sua nota fiscal referente à competência atual."},
        )
    assert r_email.status_code == 200, r_email.text
    assert r_email.json()["sucesso"] is True
    assert r_email.json()["origem_smtp"] == "cliente"
    assert r_email.json()["destinatario"] == "financeiro@tomador.com.br"
    assert "xml" in r_email.json()["anexos"]
    assert mock_smtp.called

    # 6b. Testa fallback para DEFAULT_SMTP_* do sistema + Reply-To do cliente quando o cliente não tem SMTP próprio
    db = SessionLocal()
    try:
        cli_no_smtp = db.query(Client).filter(Client.id == client_id).first()
        cli_no_smtp.smtp_host = None
        cli_no_smtp.smtp_user = None
        cli_no_smtp.smtp_password = None
        cli_no_smtp.email = "contato@minhaempresa.com.br"
        db.commit()
    finally:
        db.close()

    with (
        patch.dict(
            "os.environ",
            {
                "DEFAULT_SMTP_HOST": "smtp.sistema-global.com.br",
                "DEFAULT_SMTP_PORT": "587",
                "DEFAULT_SMTP_USER": "notificacoes@sistema-global.com.br",
                "DEFAULT_SMTP_PASSWORD": "senha_global_123",
            },
        ),
        patch("app.services.email_service.smtplib.SMTP") as mock_smtp_global,
    ):
        r_email_global = api_client.post(
            f"/api/adn/nfse/{invoice_fila_id}/enviar-email",
            json={"mensagem": "Envio via fallback SMTP do sistema."},
        )
    assert r_email_global.status_code == 200, r_email_global.text
    assert r_email_global.json()["sucesso"] is True
    assert r_email_global.json()["origem_smtp"] == "sistema"
    assert r_email_global.json()["reply_to"] == "contato@minhaempresa.com.br"
    assert mock_smtp_global.called

    # 7. Sincroniza o Cofre de Notas ADN (/api/adn/cofre/sincronizar) via DistDFe / NSU
    chave_cofre = "52087072299999999000199202604000000000055510888888"
    xml_cofre = (
        f'<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse" versao="1.01">'
        f'<infNFSe Id="NFS{chave_cofre}">'
        f"<emit><CNPJ>99999999000199</CNPJ><xNome>FORNECEDOR SERVICO LTDA</xNome></emit>"
        f"<valores><vServ>1250.50</vServ></valores>"
        f"</infNFSe></NFSe>"
    )
    with patch(
        "app.services.adn_service.AdnNfseClient.listar_dfe_adn",
        new_callable=AsyncMock,
        return_value={
            "sucesso": True,
            "status_code": 200,
            "dados": {
                "LoteDFe": [
                    {
                        "NSU": 42,
                        "ChaveAcesso": chave_cofre,
                        "xml_descompactado": xml_cofre,
                    }
                ]
            },
        },
    ) as mock_dfe:
        r_cofre = api_client.post(
            "/api/adn/cofre/sincronizar",
            json={"client_id": client_id, "max_paginas": 1},
        )
    assert r_cofre.status_code == 200, r_cofre.text
    cofre_data = r_cofre.json()
    assert cofre_data["sucesso"] is True
    assert cofre_data["ultimo_nsu"] == 42
    assert cofre_data["novas_notas"] >= 1
    assert mock_dfe.call_args.kwargs.get("cnpj") == "12345678000113"

    # 8. Testa lookup de CEP e CNPJ (/api/lookup/cep e /api/lookup/cnpj)
    with patch(
        "app.services.lookup_service.LookupService.consultar_cep",
        new_callable=AsyncMock,
        return_value={
            "cep": "74805100",
            "logradouro": "Avenida T-63",
            "bairro": "Setor Bueno",
            "municipio": "Goiânia",
            "uf": "GO",
            "codigo_municipio": "5208707",
        },
    ):
        r_cep = api_client.get("/api/lookup/cep/74805-100")
        assert r_cep.status_code == 200
        assert r_cep.json()["codigo_municipio"] == "5208707"

    with patch(
        "app.services.lookup_service.LookupService.consultar_cnpj",
        new_callable=AsyncMock,
        return_value={
            "cnpj": "12345678000195",
            "razao_social": "EMPRESA CONSULTADA S.A.",
            "codigo_municipio": "5208707",
            "regime_tributario": "simples",
        },
    ):
        r_cnpj = api_client.get("/api/lookup/cnpj/12.345.678/0001-95")
        assert r_cnpj.status_code == 200
        assert r_cnpj.json()["razao_social"] == "EMPRESA CONSULTADA S.A."

    # Cleanup dos cadastros recorrentes criados no teste
    api_client.delete(f"/api/customers/{customer_id}")
    api_client.delete(f"/api/service-items/{service_item_id}")


def test_nbs_combinations_filter_and_service_validation(api_client: TestClient):
    # 1. Consulta combinações compatíveis de cClassTrib e cIndOp para NBS com múltiplas classificações (115029000)
    r_comb = api_client.get("/api/catalogs/nbs/115029000/combinacoes")
    assert r_comb.status_code == 200, r_comb.text
    comb = r_comb.json()
    assert comb["c_nbs"] == "115029000"
    assert comb["possui_correlacoes"] is True
    codigos_ct = {c["codigo"] for c in comb["cclasstrib_compativeis"]}
    codigos_indop = {i["cIndOp"] for i in comb["cindop_compativeis"]}
    assert "000001" in codigos_ct
    assert "100301" in codigos_indop

    # 2. Validação cruzada em /api/tax/validate-ibscbs emite aviso quando cClassTrib/cIndOp diverge da NBS
    r_warn = api_client.post(
        "/api/tax/validate-ibscbs",
        json={
            "cTribNac": "010101",
            "cNBS": "115029000",
            "cClassTrib": "200029",
            "cst": "200",
            "cIndOp": "020101",
        },
    )
    assert r_warn.status_code == 200, r_warn.text
    warn_codes = {a["codigo"] for a in r_warn.json()["avisos"]}
    assert "ANEXO_VIII_CCLASSTRIB" in warn_codes
    assert "ANEXO_VIII_INDOP" in warn_codes

    # 3. Cadastro de serviço rejeita combinação estruturalmente inválida (422) e alerta divergência de NBS
    r_bad_srv = api_client.post(
        "/api/service-items",
        json={
            "titulo": "Servico CST Incompativel",
            "descricao": "Teste regra E0959 no cadastro",
            "valor_unitario": 100.0,
            "c_trib_nac": "010101",
            "c_nbs": "115029000",
            "c_class_trib": "200029",
            "cst_ibscbs": "000",
            "c_ind_op": "100301",
        },
    )
    assert r_bad_srv.status_code == 422

    r_warn_srv = api_client.post(
        "/api/service-items",
        json={
            "titulo": "Servico Com Aviso NBS",
            "descricao": "Teste aviso de combinacao NBS",
            "valor_unitario": 100.0,
            "c_trib_nac": "010101",
            "c_nbs": "115029000",
            "c_class_trib": "200029",
            "cst_ibscbs": "200",
            "c_ind_op": "100301",
        },
    )
    assert r_warn_srv.status_code == 200, r_warn_srv.text
    srv_data = r_warn_srv.json()
    assert any(a["codigo"] == "ANEXO_VIII_CCLASSTRIB" for a in srv_data["avisos_fiscais"])
    api_client.delete(f"/api/service-items/{srv_data['id']}")


def test_client_smtp_configuration_and_password_preservation(api_client: TestClient, monkeypatch):
    r_create = api_client.post(
        "/api/clients",
        data={
            "cnpj": "77888999000155",
            "razao_social": "PRESTADOR SMTP TESTE LTDA",
            "username": "77888999000155",
            "password": "portal-password",
            "email": "fiscal@prestador.example",
            "smtp_host": "smtp.example.com",
            "smtp_port": "587",
            "smtp_user": "no-reply@prestador.example",
            "smtp_password": "smtp-secret-app-password",
            "smtp_from": "nfse@prestador.example",
            "smtp_tls": "1",
            "enviar_email_automatico": "1",
        },
    )
    assert r_create.status_code == 200, r_create.text
    created = r_create.json()
    cid = created["id"]
    assert created["smtp_host"] == "smtp.example.com"
    assert created["smtp_port"] == 587
    assert created["smtp_configurado"] is True

    # Editar enviando smtp_password vazio não apaga a senha já configurada
    r_upd = api_client.put(
        f"/api/clients/{cid}",
        data={
            "razao_social": "PRESTADOR SMTP ATUALIZADO LTDA",
            "smtp_host": "smtp.example.com",
            "smtp_port": "465",
            "smtp_user": "no-reply@prestador.example",
            "smtp_password": "",
            "smtp_tls": "1",
        },
    )
    assert r_upd.status_code == 200, r_upd.text
    updated = r_upd.json()
    assert updated["smtp_port"] == 465
    assert updated["smtp_configurado"] is True

    api_client.delete(f"/api/clients/{cid}")

    # Testar endpoint de defaults do .env + usar_smtp_padrao=true sem vazar senha no GET
    monkeypatch.setenv("DEFAULT_SMTP_HOST", "smtp.sistema.example")
    monkeypatch.setenv("DEFAULT_SMTP_PORT", "587")
    monkeypatch.setenv("DEFAULT_SMTP_USER", "env-user@sistema.example")
    monkeypatch.setenv("DEFAULT_SMTP_PASSWORD", "env-secret-pass")
    monkeypatch.setenv("DEFAULT_SMTP_FROM", "env-from@sistema.example")
    monkeypatch.setenv("DEFAULT_SMTP_TLS", "1")

    r_def = api_client.get("/api/clients/smtp/padrao")
    assert r_def.status_code == 200
    d = r_def.json()
    assert d["configured"] is True
    assert d["smtp_host"] == "smtp.sistema.example"
    assert d["smtp_user"] == "env-user@sistema.example"
    assert d["smtp_from"] == "env-from@sistema.example"
    assert d["has_password"] is True
    assert "env-secret-pass" not in r_def.text

    r_env_cli = api_client.post(
        "/api/clients",
        data={
            "cnpj": "77888999000166",
            "razao_social": "PRESTADOR ENV PADRAO LTDA",
            "username": "77888999000166",
            "password": "portal-password",
            "usar_smtp_padrao": "true",
        },
    )
    assert r_env_cli.status_code == 200, r_env_cli.text
    env_cli = r_env_cli.json()
    assert env_cli["smtp_host"] == "smtp.sistema.example"
    assert env_cli["smtp_from"] == "env-from@sistema.example"
    assert env_cli["smtp_configurado"] is True
    api_client.delete(f"/api/clients/{env_cli['id']}")


def test_enviar_email_baixa_xml_e_pdf_sob_demanda_quando_ausentes(api_client: TestClient, tmp_path: Path):
    db = SessionLocal()
    try:
        cli = Client(
            cnpj="88999000000177",
            razao_social="PRESTADOR EMAIL SOB DEMANDA LTDA",
            username="88999000000177",
            password="123",
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_user="sender@example.com",
            smtp_password="secret",
        )
        db.add(cli)
        db.flush()

        inv = Invoice(
            client_id=cli.id,
            numero="900",
            chave="32013082288999000000177000000000000126060000009001",
            status="gerada",
            tipo="emitidas",
            valor=500.0,
            valor_liquido=500.0,
            tomador_email="tomador@example.com",
            download_url_xml="https://www.nfse.gov.br/EmissorNacional/Notas/Download/NFSe/3201308",
            download_url_pdf="https://www.nfse.gov.br/EmissorNacional/Notas/Download/DANFSe/3201308",
            xml_path=None,
            pdf_path=None,
        )
        db.add(inv)
        db.commit()
        db.refresh(cli)
        db.refresh(inv)
        cid, inv_id = cli.id, inv.id
    finally:
        db.close()

    xml_path = tmp_path / "nota_recuperada.xml"
    pdf_path = tmp_path / "nota_recuperada.pdf"
    xml_path.write_text("<NFSe/>", encoding="utf-8")
    pdf_path.write_bytes(b"%PDF-1.4 recovered")

    class _FakeNfsePortal:
        def autenticar(self):
            return True

        def define_tipo_consulta(self, _tipo):
            return None

        def usa_apenas_credenciais(self):
            return True

        def baixar_via_impressao_html(self, *args, **kwargs):
            return {"xml_path": str(xml_path), "pdf_path": str(pdf_path)}

    def _fake_obter_html(nfse, url_ou_chave, status="gerada", data_emissao=None):
        return {"xml_path": str(xml_path), "pdf_path": str(pdf_path), "dados": {}}

    with (
        patch("app.api.routers.downloads.get_nfse_client", return_value=_FakeNfsePortal()),
        patch("app.api.routers.downloads.obter_html_e_gerar_xml_pdf", side_effect=_fake_obter_html),
        patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
    ):
        r = api_client.post(f"/api/adn/nfse/{inv_id}/enviar-email", json={})

    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["anexos"] == ["xml", "pdf"]
    assert mock_smtp.called

    api_client.delete(f"/api/clients/{cid}")


def test_rfb_v0073_api_endpoints_simples_art473_and_vigencia(api_client: TestClient):
    """Testa endpoints das Fases 3 e 4 (atividades Simples, gTribSN, Art. 473, suspensão CST 550 e vigência)."""
    # 1. Catálogo oficial do Simples Nacional (V0073)
    r_ativ = api_client.get("/api/catalogs/atividades-simples", params={"apenas_nfse": True})
    assert r_ativ.status_code == 200, r_ativ.text
    ativs = r_ativ.json()
    assert [a["codigo"] for a in ativs] == ["07", "08", "09", "10", "11", "12", "13", "14", "90"]

    r_sn_cat = api_client.get("/api/catalogs/simples-nacional")
    assert r_sn_cat.status_code == 200, r_sn_cat.text
    assert len(r_sn_cat.json().get("enquadramentos", [])) >= 6

    # 2. Vigência em cClassTrib + fundamentação legal
    r_ct = api_client.get("/api/catalogs/cclasstrib/200029", params={"data_competencia": "2026-06-01"})
    assert r_ct.status_code == 200, r_ct.text
    ct_data = r_ct.json()
    assert ct_data["tp_doacao"] == 2
    assert "Art. 130" in (ct_data.get("fundamentacao_legal") or "")

    r_ct_old = api_client.get("/api/catalogs/cclasstrib/200029", params={"data_competencia": "2020-01-01"})
    assert r_ct_old.status_code == 404

    # 3. Endpoint dedicado POST /api/tax/calculate-simples (gTribSN NT 2026.005)
    r_sn = api_client.post(
        "/api/tax/calculate-simples",
        json={
            "base_receita_bruta_sn": "10000.00",
            "cClassTrib": "000001",
            "op_simp_nac": 3,
            "reg_ap_ibscbs_sn": 1,
            "p_ibs_sn": "2.3456789",
            "p_cbs_sn": "1.2345678",
            "c_ativ_sn": "09",
            "fator_r": True,
            "ano_competencia": 2027,
        },
    )
    assert r_sn.status_code == 200, r_sn.text
    sn_res = r_sn.json()
    assert sn_res["estado"] == "CALCULADO"
    assert sn_res["pIBSSN"] == 2.35
    assert sn_res["vIBSSN"] == 235.0
    assert sn_res["pCBSSN"] == 1.23
    assert sn_res["vCBSSN"] == 123.0

    # Negativo: MEI (op_simp_nac=2) rejeitado no gTribSN (VSN-019)
    r_mei = api_client.post(
        "/api/tax/calculate-simples",
        json={"base_receita_bruta_sn": 1000.0, "op_simp_nac": 2, "reg_ap_ibscbs_sn": 1},
    )
    assert r_mei.status_code == 200
    assert r_mei.json()["estado"] == "INCONSISTENCIA_ENTRADA"
    assert r_mei.json()["erros"][0]["codigo"] == "VSN-019"

    # 4. POST /api/tax/calculate com Art. 473 (Estado 2029) + memória de cálculo
    r_gov = api_client.post(
        "/api/tax/calculate",
        json={
            "valor_servicos": 10000.0,
            "regime_prestador": "normal",
            "cClassTrib": "000001",
            "ano_competencia": 2029,
            "aliquota_iss": 0.0,
            "trib_issqn": 2,
            "p_ibs_uf": 10.0,
            "p_ibs_mun": 5.0,
            "p_cbs": 10.0,
            "tp_ente_gov": 2,
            "p_redutor_gov": 0.0,
        },
    )
    assert r_gov.status_code == 200, r_gov.text
    gov_ref = r_gov.json()["reforma_tributaria"]
    assert gov_ref["cbs"]["pAliqEfetCBS"] == 9.0
    assert gov_ref["ibs_uf"]["pAliqEfetUF"] == 16.0
    assert gov_ref["ibs_mun"]["pAliqEfetMun"] == 0.0
    assert gov_ref["compras_governamentais"]["redistribuido"] is True
    assert "Art. 473" in (gov_ref.get("memoria_calculo") or "")


def test_v0074_cruzamento_anexo_viii_calculadora_e_virada_07_12_2026(api_client: TestClient):
    """Valida a virada V0074 de 07/12/2026 (417 NBS) no endpoint de combinações e no validador IBS/CBS."""
    # 1. Status dos catálogos indica V0074 e data de transição 2026-12-07
    r_status = api_client.get("/api/catalogs/status")
    assert r_status.status_code == 200
    status = r_status.json()
    assert status["versao_db"] == "V0074"
    assert "2026-12-07" in (status.get("vigencias_transicao") or [])

    # 2. Combinações por NBS variam entre 2026-12-06 e 2026-12-07 (serviço financeiro 109015111)
    r_fin_06 = api_client.get("/api/catalogs/nbs/109015111/combinacoes?data_competencia=2026-12-06")
    assert r_fin_06.status_code == 200
    cts_06 = {c["codigo"] for c in r_fin_06.json()["cclasstrib_compativeis"]}
    assert "010002" in cts_06
    assert "820007" not in cts_06

    r_fin_07 = api_client.get("/api/catalogs/nbs/109015111/combinacoes?data_competencia=2026-12-07")
    assert r_fin_07.status_code == 200
    cts_07 = {c["codigo"] for c in r_fin_07.json()["cclasstrib_compativeis"]}
    assert "820007" in cts_07
    assert "010002" not in cts_07

    # 3. Validador IBS/CBS aceita 020201 até 06/12 e exige 020202 em 07/12 para NBS 101021100
    r_val_06 = api_client.post(
        "/api/tax/validate-ibscbs",
        json={
            "cClassTrib": "200045",
            "cst": "200",
            "cIndOp": "020201",
            "cNBS": "101021100",
            "temImovel": True,
            "data_competencia": "2026-12-06",
        },
    )
    assert r_val_06.status_code == 200
    assert r_val_06.json()["valido"] is True
    assert r_val_06.json()["cruzamento_nbs"]["valido"] is True

    r_val_07_old = api_client.post(
        "/api/tax/validate-ibscbs",
        json={
            "cClassTrib": "200045",
            "cst": "200",
            "cIndOp": "020201",
            "cNBS": "101021100",
            "temImovel": True,
            "data_competencia": "2026-12-07",
        },
    )
    assert r_val_07_old.status_code == 200
    assert r_val_07_old.json()["valido"] is False
    assert any(e["codigo"] == "E0961" for e in r_val_07_old.json()["erros"])
    assert r_val_07_old.json()["cruzamento_nbs"]["fora_de_vigencia"] is True

    r_val_07_new = api_client.post(
        "/api/tax/validate-ibscbs",
        json={
            "cClassTrib": "200045",
            "cst": "200",
            "cIndOp": "020202",
            "cNBS": "101021100",
            "data_competencia": "2026-12-07",
        },
    )
    assert r_val_07_new.status_code == 200
    assert r_val_07_new.json()["valido"] is True
    assert r_val_07_new.json()["cruzamento_nbs"]["valido"] is True

    # 4. NBS fora do Anexo VIII (Regra Geral) não deve emitir falso aviso ANEXO_VIII_*
    r_rg = api_client.get("/api/catalogs/nbs?q=10101&limite=50")
    assert r_rg.status_code == 200
    rg_item = next((x for x in r_rg.json() if not x.get("no_anexo_viii")), None)
    if rg_item:
        r_val_rg = api_client.post(
            "/api/tax/validate-ibscbs",
            json={
                "cClassTrib": "000001",
                "cst": "000",
                "cIndOp": "100301",
                "cNBS": rg_item["cNBS"],
                "data_competencia": "2026-12-07",
            },
        )
        assert r_val_rg.status_code == 200
        assert r_val_rg.json()["valido"] is True
        assert not any(a["codigo"].startswith("ANEXO_VIII_") for a in r_val_rg.json().get("avisos") or [])

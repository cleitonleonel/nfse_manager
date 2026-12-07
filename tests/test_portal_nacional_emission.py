"""Testes da emissão de NFS-e via Portal Nacional (usuário e senha, sem Certificado A1 — público MEI).

Nenhum teste acessa o portal real: o executor síncrono `AdnService._executar_emissao_portal` é sempre mockado.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict
from unittest.mock import patch

import pytest

from app.database import SessionLocal
from app.models import Client, Invoice, init_db
from app.schemas import EmitirDpsRequest
from app.services.adn_service import AdnService

CNPJ_MEI = "53890961000185"
CHAVE_PORTAL = "32013082253890961000185000000000002326127058537260"

TOMADOR = {
    "documento": "07872718000117",
    "razao_social": "COMERCIAL TESTE LTDA",
    "endereco": {
        "codigo_municipio": "3201308",
        "cep": "29143529",
        "logradouro": "RUA TESTE",
        "numero": "56",
        "bairro": "TIRADENTES",
    },
}
SERVICO = {
    "codigo_municipio_prestacao": "3201308",
    "cTribNac": "010701",
    "descricao": "Suporte técnico em informática",
    "valor": 150.0,
}


@pytest.fixture()
def mei_client_id(tmp_path, monkeypatch):
    monkeypatch.setenv("NFSE_DOWNLOADS_DIR", str(tmp_path / "downloads"))
    init_db()
    db = SessionLocal()
    try:
        old = db.query(Client).filter(Client.cnpj == CNPJ_MEI).first()
        if old:
            db.query(Invoice).filter(Invoice.client_id == old.id).delete()
            db.delete(old)
            db.commit()
        client = Client(
            razao_social="MEI TESTE PORTAL",
            cnpj=CNPJ_MEI,
            username=CNPJ_MEI,
            password="senha-portal",
            cert_path=None,
            cert_password=None,
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="mei",
            serie_dps_padrao="900",
            ultimo_numero_dps=0,
            ambiente_padrao="producao",
        )
        db.add(client)
        db.commit()
        db.refresh(client)
        client_id = client.id
    finally:
        db.close()

    yield client_id

    db = SessionLocal()
    try:
        db.query(Invoice).filter(Invoice.client_id == client_id).delete()
        db.query(Client).filter(Client.id == client_id).delete()
        db.commit()
    finally:
        db.close()


def _emitir(client_id: int, ambiente: str = "producao") -> Dict[str, Any]:
    db = SessionLocal()
    try:
        req = EmitirDpsRequest(
            client_id=client_id,
            ambiente=ambiente,
            tomador=TOMADOR,
            servico=SERVICO,
            data_competencia="2026-12-03",
            transmitir=True,
        )
        return asyncio.run(AdnService.emitir_dps(db=db, req=req))
    finally:
        db.close()


def test_extrair_numero_nfse_da_chave():
    assert AdnService._extrair_numero_nfse_da_chave(CHAVE_PORTAL) == "23"
    assert AdnService._extrair_numero_nfse_da_chave("123") is None


def test_client_pode_emitir_via_portal_exige_senha():
    assert AdnService._client_pode_emitir_via_portal(None) is False
    assert AdnService._client_pode_emitir_via_portal(Client(cnpj=CNPJ_MEI, password="")) is False
    assert AdnService._client_pode_emitir_via_portal(Client(cnpj=CNPJ_MEI, password="x")) is True


def test_montar_dados_portal_mapeia_mei_tomador_e_servico():
    dados = AdnService._montar_dados_portal(
        prestador={"cnpj": CNPJ_MEI, "codigo_municipio": "3201308", "regime": "mei"},
        tomador=TOMADOR,
        servico=SERVICO,
        tributacao_calc={"valor_servicos": 150.0},
        data_competencia="2026-12-03",
    )
    assert dados["opcao_simples_nacional"] == "2"
    assert dados["prestador_inscricao"] == CNPJ_MEI
    assert dados["tomador_local_domicilio"] == 1
    assert dados["tomador_inscricao"] == "07872718000117"
    assert dados["tomador_cep"] == "29143529"
    assert dados["codigo_tributacao_nacional"] == "010701"
    assert dados["valor_servico"] == 150.0

    sem_tomador = AdnService._montar_dados_portal(
        prestador={"cnpj": CNPJ_MEI, "regime": "mei"},
        tomador={},
        servico=SERVICO,
        tributacao_calc={},
        data_competencia=None,
    )
    assert sem_tomador["tomador_local_domicilio"] == 0
    assert sem_tomador["tomador_informar_endereco"] is False
    assert sem_tomador["valor_servico"] == 150.0


def test_montar_dados_portal_cpf_sem_endereco_e_campos_fiscais():
    dados_cpf = AdnService._montar_dados_portal(
        prestador={"cnpj": CNPJ_MEI, "codigo_municipio": "3201308", "regime": "simples"},
        tomador={"documento": "12345678909", "nome": "PESSOA FISICA TESTE"},
        servico={
            **SERVICO,
            "desconto_incondicionado": 10.0,
            "desconto_condicionado": 5.0,
            "iss_retido": True,
            "aliquota_iss": 2.5,
            "informacoes_complementares": "Obs fiscal",
        },
        tributacao_calc={"valor_servicos": 150.0},
        data_competencia="2026-12-03",
    )
    assert dados_cpf["tomador_local_domicilio"] == 1
    assert dados_cpf["tomador_informar_endereco"] is False
    assert dados_cpf["valor_desconto_incondicionado"] == 10.0
    assert dados_cpf["valor_desconto_condicionado"] == 5.0
    assert dados_cpf["ha_retencao_issqn"] == "SIM"
    assert dados_cpf["aliquota_issqn"] == 2.5
    assert dados_cpf["informacoes_complementares"] == "Obs fiscal"

    # MEI não informa alíquota ISS mesmo se vier preenchida no serviço
    dados_mei = AdnService._montar_dados_portal(
        prestador={"cnpj": CNPJ_MEI, "regime": "mei"},
        tomador={"documento": "07872718000117"},
        servico={**SERVICO, "aliquota_iss": 3.0},
        tributacao_calc={"valor_servicos": 100.0},
        data_competencia="2026-12-03",
    )
    assert dados_mei["tomador_informar_endereco"] is True
    assert dados_mei["aliquota_issqn"] is None
    assert dados_mei["ha_retencao_issqn"] == "NAO"

    # Trava o contrato real com pynfse.portal_emitter.DadosEmissaoPortal
    from pynfse.portal_emitter import DadosEmissaoPortal

    dto_cpf = DadosEmissaoPortal(**dados_cpf)
    assert dto_cpf.tomador_informar_endereco is False
    assert dto_cpf.valor_desconto_incondicionado == 10.0
    assert dto_cpf.ha_retencao_issqn == "SIM"

    dto_mei = DadosEmissaoPortal(**dados_mei)
    assert dto_mei.opcao_simples_nacional == "2"
    assert dto_mei.ha_retencao_issqn == "NAO"
    assert dto_mei.aliquota_issqn is None


def test_emissao_portal_pula_xsd_adn_e_nao_incrementa_ultimo_numero_dps(mei_client_id):
    retorno_portal = {
        "sucesso": True,
        "canal": "portal_nacional",
        "status_code": 200,
        "chave_acesso": CHAVE_PORTAL,
        "xml_path": None,
        "pdf_path": None,
        "mensagem": "NFS-e emitida via Portal Nacional (usuário e senha).",
    }
    db = SessionLocal()
    try:
        req = EmitirDpsRequest(
            client_id=mei_client_id,
            ambiente="producao",
            tomador={},
            servico={
                "codigo_municipio_prestacao": "3201308",
                "cTribNac": "010701",
                "descricao": "Suporte técnico",
                "valor": 80.0,
            },
            data_competencia="2026-12-03",
            transmitir=True,
        )
        with (
            patch.object(AdnService, "_prevalidar_e_construir_dps") as mock_xsd,
            patch.object(AdnService, "_executar_emissao_portal", return_value=retorno_portal),
        ):
            res = asyncio.run(AdnService.emitir_dps(db=db, req=req))
            mock_xsd.assert_not_called()

        assert res["status_nota"] == "gerada"
        assert res["canal_emissao"] == "portal_nacional"
        client_atual = db.query(Client).filter(Client.id == mei_client_id).first()
        assert client_atual.ultimo_numero_dps == 0
    finally:
        db.close()


def test_emissao_sem_certificado_usa_portal_nacional_em_producao(mei_client_id):
    retorno_portal = {
        "sucesso": True,
        "canal": "portal_nacional",
        "status_code": 200,
        "chave_acesso": CHAVE_PORTAL,
        "xml_path": None,
        "pdf_path": None,
        "mensagem": "NFS-e emitida via Portal Nacional (usuário e senha).",
    }
    with patch.object(AdnService, "_executar_emissao_portal", return_value=retorno_portal) as mock_exec:
        res = _emitir(mei_client_id)

    mock_exec.assert_called_once()
    dados_enviados = mock_exec.call_args.args[1]
    assert dados_enviados["prestador_inscricao"] == CNPJ_MEI
    assert dados_enviados["opcao_simples_nacional"] == "2"

    assert res["status_nota"] == "gerada"
    assert res["canal_emissao"] == "portal_nacional"
    assert res["chave_acesso"] == CHAVE_PORTAL
    assert res["assinado_com_certificado"] is False

    db = SessionLocal()
    try:
        inv = db.query(Invoice).filter(Invoice.chave == CHAVE_PORTAL).first()
        assert inv is not None
        assert inv.status == "gerada"
        assert inv.numero == "23"
        assert inv.client_id == mei_client_id
    finally:
        db.close()


def test_emissao_portal_rejeitada_nao_marca_como_gerada(mei_client_id):
    retorno_portal = {
        "sucesso": False,
        "canal": "portal_nacional",
        "status_code": 400,
        "etapa": "servico",
        "mensagem": "Portal Nacional: Portal rejeitou a etapa Serviço",
        "erros": ["ServicoPrestado.CodigoTributacaoNacional: Campo obrigatório"],
    }
    with patch.object(AdnService, "_executar_emissao_portal", return_value=retorno_portal):
        res = _emitir(mei_client_id)

    assert res["status_nota"] == "rejeitada"
    assert res["canal_emissao"] is None
    assert "rejeitou a etapa Serviço" in (res["ultimo_erro_envio"] or "")
    assert res["erros"] == ["ServicoPrestado.CodigoTributacaoNacional: Campo obrigatório"]


def test_emissao_portal_em_homologacao_nao_acessa_portal(mei_client_id):
    with patch.object(AdnService, "_executar_emissao_portal") as mock_exec:
        res = _emitir(mei_client_id, ambiente="homologacao")

    mock_exec.assert_not_called()
    assert res["status_nota"] == "fila_contingencia"
    assert "apenas no ambiente de produção" in (res["ultimo_erro_envio"] or "")


def test_emissao_portal_homologacao_com_queue_marca_failed_permanent_portal_mei(mei_client_id):
    from app.models import EmissionQueue

    db = SessionLocal()
    try:
        req = EmitirDpsRequest(
            client_id=mei_client_id,
            ambiente="homologacao",
            tomador={},
            servico={
                "cTribNac": "010701",
                "descricao": "Suporte técnico MEI",
                "valor": 50.0,
                "codigo_municipio_prestacao": "3201308",
            },
            data_competencia="2026-12-03",
            transmitir=True,
            queue_on_network_error=True,
        )
        with patch.object(AdnService, "_executar_emissao_portal") as mock_exec:
            res = asyncio.run(AdnService.emitir_dps(db=db, req=req))
            mock_exec.assert_not_called()

        assert res["queued"] is True
        assert res["queue_status"] == "failed_permanent"
        q_item = db.query(EmissionQueue).filter(EmissionQueue.id == res["queue_id"]).first()
        assert q_item is not None
        assert q_item.channel == "portal_mei"
        assert q_item.status == "failed_permanent"
        assert "apenas no ambiente de produção" in (q_item.last_error or "")
    finally:
        db.close()


def test_cancelamento_portal_nacional_sem_certificado_sucesso(mei_client_id):
    from app.schemas import CancelarNfseRequest

    db = SessionLocal()
    try:
        inv = Invoice(
            client_id=mei_client_id,
            numero="23",
            chave=CHAVE_PORTAL,
            valor=1.0,
            status="gerada",
            ambiente="producao",
            tomador_nome="Não informado",
        )
        db.add(inv)
        db.commit()
        db.refresh(inv)

        req = CancelarNfseRequest(
            client_id=mei_client_id,
            invoice_id=inv.id,
            chave_nfse=CHAVE_PORTAL,
            motivo_codigo=1,
            motivo_descricao="Erro na emissão da nota fiscal MEI.",
            transmitir=True,
        )
        retorno_portal = {
            "sucesso": True,
            "canal": "portal_nacional",
            "status_code": 200,
            "chave_acesso": CHAVE_PORTAL,
            "chave_portal": "TOKEN_PORTAL",
            "mensagem": "NFS-e cancelada com sucesso pelo Portal Nacional.",
        }
        with patch.object(AdnService, "_executar_cancelamento_portal", return_value=retorno_portal) as mock_canc:
            res = asyncio.run(AdnService.cancelar_nfse(db=db, req=req))

        mock_canc.assert_called_once()
        assert res["canal_cancelamento"] == "portal_nacional"
        assert res["retorno_adn"]["sucesso"] is True
        db.refresh(inv)
        assert inv.status == "cancelada"
        assert "Erro na emissão" in (inv.motivo_cancelamento or "")
    finally:
        db.close()


def test_cancelamento_portal_nacional_homologacao_bloqueado(mei_client_id):
    from app.schemas import CancelarNfseRequest

    db = SessionLocal()
    try:
        inv = Invoice(
            client_id=mei_client_id,
            numero="24",
            chave="32013082253890961000185000000000002426127058537261",
            valor=10.0,
            status="gerada",
            ambiente="homologacao",
        )
        db.add(inv)
        db.commit()
        db.refresh(inv)

        req = CancelarNfseRequest(
            client_id=mei_client_id,
            invoice_id=inv.id,
            ambiente="homologacao",
            chave_nfse=inv.chave,
            motivo_codigo=1,
            motivo_descricao="Erro na emissão em homologação.",
            transmitir=True,
        )
        with patch.object(AdnService, "_executar_cancelamento_portal") as mock_canc:
            res = asyncio.run(AdnService.cancelar_nfse(db=db, req=req))

        mock_canc.assert_not_called()
        assert res["canal_cancelamento"] == "portal_nacional"
        assert res["retorno_adn"]["sucesso"] is False
        assert "apenas no ambiente de produção" in res["retorno_adn"]["mensagem"]
        db.refresh(inv)
        assert inv.status == "gerada"
    finally:
        db.close()


def test_emissao_lote_batch_processor_mei_portal_nacional(mei_client_id):
    import json
    import uuid
    from app.models import BatchImport, BatchImportItem
    from app.services.batch_emission.processor import process_batch_items

    db = SessionLocal()
    try:
        batch_id = str(uuid.uuid4())
        batch = BatchImport(
            id=batch_id,
            client_id=mei_client_id,
            filename="lote_mei.csv",
            file_hash="hash_mei_test",
            status="VALIDATED",
            ambiente="producao",
            total_items=1,
            valid_items=1,
        )
        db.add(batch)
        db.flush()

        item = BatchImportItem(
            batch_id=batch_id,
            row_number=1,
            status="VALID",
            payload_json=json.dumps(
                {
                    "competencia": "2026-12-03",
                    "tomador_documento": "",
                    "tomador_nome": "",
                    "c_trib_nac": "010701",
                    "descricao": "Suporte técnico MEI lote",
                    "valor_servico": "25.00",
                }
            ),
        )
        db.add(item)
        db.commit()
        item_id = item.id

        chave_lote = "32013082253890961000185000000000002526127058537262"
        retorno_portal = {
            "sucesso": True,
            "canal": "portal_nacional",
            "status_code": 200,
            "chave_acesso": chave_lote,
            "xml_path": None,
            "pdf_path": None,
            "mensagem": "NFS-e emitida via Portal Nacional (usuário e senha).",
        }
        with patch.object(AdnService, "_executar_emissao_portal", return_value=retorno_portal) as mock_exec:
            asyncio.run(process_batch_items(db, batch_id=batch_id, transmitir=True))

        mock_exec.assert_called_once()
        db.expire_all()
        item_after = db.query(BatchImportItem).filter(BatchImportItem.id == item_id).first()
        assert item_after is not None
        assert item_after.status == "AUTHORIZED"
        assert item_after.chave_acesso == chave_lote
    finally:
        db.close()


def test_nt009_fase1_chave_e_cnpj_alfanumericos_no_adn_service():
    from app.services.adn_service import _clean_alnum

    chave_v102 = "32013082212ABC34500019900000000000242612009001A2B3"
    assert len(_clean_alnum(chave_v102)) == 50
    assert _clean_alnum("12.abc.345/0001-99") == "12ABC345000199"
    assert AdnService._extrair_numero_nfse_da_chave(chave_v102) == "24"


def test_reenviar_fila_contingencia_legada_mei_via_portal(mei_client_id, tmp_path):
    from app.schemas import ReenviarFilaRequest

    dps_xml = (
        '<DPS xmlns="http://www.sped.fazenda.gov.br/nfse" versao="1.01">'
        '<infDPS Id="DPS320130825389096100018500900000000000000005">'
        "<dCompet>2026-12-07</dCompet>"
        "<serv><locPrest><cLocPrestacao>3201308</cLocPrestacao></locPrest>"
        "<cServ><cTribNac>010701</cTribNac><xDescServ>Suporte tecnico MEI</xDescServ></cServ></serv>"
        "<valores><vServPrest><vServ>1.00</vServ></vServPrest></valores>"
        "</infDPS></DPS>"
    )
    dps_file = tmp_path / "dps_legada_5.xml"
    dps_file.write_text(dps_xml, encoding="utf-8")

    db = SessionLocal()
    try:
        inv = Invoice(
            client_id=mei_client_id,
            numero="5",
            chave="32013082538909610001850090000000000000000500000000",
            id_dps="DPS320130825389096100018500900000000000000005",
            valor=1.0,
            status="dps_gerada",
            ambiente="producao",
            xml_dps_path=str(dps_file),
        )
        db.add(inv)
        db.commit()
        db.refresh(inv)
        inv_id = inv.id

        chave_ok = "32013082253890961000185000000000002626127058537269"
        retorno_portal = {
            "sucesso": True,
            "canal": "portal_nacional",
            "status_code": 200,
            "chave_acesso": chave_ok,
            "xml_path": None,
            "pdf_path": None,
            "mensagem": "NFS-e emitida via Portal Nacional (usuário e senha).",
        }
        with patch.object(AdnService, "_executar_emissao_portal", return_value=retorno_portal) as mock_exec:
            res = asyncio.run(
                AdnService.reenviar_fila_contingencia(
                    db=db,
                    req=ReenviarFilaRequest(client_id=mei_client_id, invoice_ids=[inv_id]),
                )
            )

        mock_exec.assert_called_once()
        assert res["autorizadas"] == 1
        assert res["falhas"] == 0
        db.expire_all()
        inv_after = db.query(Invoice).filter(Invoice.id == inv_id).first()
        assert inv_after is not None
        assert inv_after.status == "gerada"
        assert inv_after.chave == chave_ok
    finally:
        db.close()

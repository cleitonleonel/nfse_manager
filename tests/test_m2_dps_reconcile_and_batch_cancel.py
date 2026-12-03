"""Testes dedicados do Marco M2: Conferência/Recuperação de Lacunas DPS e Estorno em Lote (e101101)."""

from __future__ import annotations

import datetime
import os
from pathlib import Path
import sys
import uuid

from fastapi.testclient import TestClient
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DB_FALLBACK_SQLITE", "1")
pytestmark = pytest.mark.real_auth

from app.core.security import hash_password  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog,
    BatchImport,
    BatchImportItem,
    Client,
    Invoice,
    User,
    UserClient,
    init_db,
)
from app.services.adn_service import AdnService  # noqa: E402

init_db()
client = TestClient(app)


def _setup_m2():
    db = SessionLocal()
    try:
        db.query(AuditLog).delete()
        db.query(BatchImportItem).delete()
        db.query(BatchImport).delete()
        db.query(Invoice).delete()
        db.query(UserClient).delete()
        db.query(Client).delete()
        db.query(User).delete()
        db.commit()

        admin = User(
            username="m2_admin",
            email="m2_admin@example.com",
            password_hash=hash_password("SenhaForte#2"),
            role="admin",
            is_active=1,
            token_version=1,
        )
        op = User(
            username="m2_operador",
            email="m2_operador@example.com",
            password_hash=hash_password("SenhaForte#2"),
            role="operador",
            is_active=1,
            token_version=1,
        )
        c1 = Client(
            razao_social="Prestador Alpha M2",
            cnpj="11222333000181",
            codigo_municipio="3201308",
            serie_dps_padrao="900",
            ultimo_numero_dps=6,
            ambiente_padrao="homologacao",
        )
        c2 = Client(
            razao_social="Prestador Beta M2",
            cnpj="22333444000192",
            codigo_municipio="3201308",
            serie_dps_padrao="900",
            ultimo_numero_dps=2,
            ambiente_padrao="homologacao",
        )
        db.add_all([admin, op, c1, c2])
        db.flush()
        db.add(UserClient(user_id=op.id, client_id=c1.id))
        db.commit()
        return admin.username, op.username, c1.id, c2.id
    finally:
        db.close()


def _auth_headers(username: str, password: str = "SenhaForte#2") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_m2_dps_reconcile_backfill_gaps_adn_recovery_and_rbac(tmp_path: Path, monkeypatch):
    admin_u, op_u, c1_id, c2_id = _setup_m2()
    h_admin = _auth_headers(admin_u)
    h_op = _auth_headers(op_u)

    # Cria XML local de uma nota vinda do Cofre sem numero_dps preenchido (para testar backfill)
    monkeypatch.setenv("NFSE_DOWNLOADS_DIR", str(tmp_path))
    xml_cofre = tmp_path / "nfse_cofre_2.xml"
    xml_cofre.write_text(
        '<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse">'
        "<infNFSe><DPS><infDPS Id=\"DPS320130821122233300018100900000000000000002\">"
        "<serie>900</serie><nDPS>2</nDPS></infDPS></DPS></infNFSe></NFSe>",
        encoding="utf-8",
    )

    db = SessionLocal()
    try:
        db.add_all(
            [
                Invoice(
                    client_id=c1_id,
                    numero="1",
                    chave="32013082211222333000181000000000000126010000000001",
                    status="gerada",
                    tipo="emitida",
                    valor=100.0,
                    ambiente="homologacao",
                    serie_dps="900",
                    numero_dps=1,
                    id_dps="DPS320130821122233300018100900000000000000001",
                ),
                # Nota #2 do Cofre sem numero_dps, mas com xml_path contendo <nDPS>2</nDPS>
                Invoice(
                    client_id=c1_id,
                    numero="2",
                    chave="32013082211222333000181000000000000226010000000002",
                    status="gerada",
                    tipo="emitida",
                    valor=200.0,
                    ambiente="homologacao",
                    xml_path=str(xml_cofre),
                ),
                Invoice(
                    client_id=c1_id,
                    numero="5",
                    chave="32013082211222333000181000000000000526010000000005",
                    status="gerada",
                    tipo="emitida",
                    valor=500.0,
                    ambiente="homologacao",
                    serie_dps="900",
                    numero_dps=5,
                    id_dps="DPS320130821122233300018100900000000000000005",
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    # Anti-IDOR: operador não pode conferir DPS da empresa c2
    r_forb = client.post("/api/adn/dps/conferir", headers=h_op, json={"client_id": c2_id})
    assert r_forb.status_code == 403

    # 1. Conferência local (faz backfill do XML #2 e encontra lacunas [3, 4, 6])
    r_conf = client.post(
        "/api/adn/dps/conferir",
        headers=h_op,
        json={"client_id": c1_id, "serie": "900", "ambiente": "homologacao"},
    )
    assert r_conf.status_code == 200, r_conf.text
    res = r_conf.json()
    assert res["notas_backfill_xml"] == 1
    assert res["total_notas_na_serie"] == 3
    assert res["maior_numero_ocupado"] == 5
    assert res["lacunas"] == [3, 4, 6]
    assert res["contador_ajustado"] is False

    # 2. Conferência com consulta simulada no ADN (recupera lacuna #3) + recalibração do contador (6 -> 5)
    class _FakeSigner:
        def get_pem_certificate(self):
            return b"CERT"

        def get_pem_private_key(self):
            return b"KEY"

    class _FakeAdnClient:
        def __init__(self, **_kwargs):
            pass

        async def consultar_dps(self, id_dps: str):
            if id_dps.endswith("000000000000003"):
                return {
                    "sucesso": True,
                    "chave_acesso": "32013082211222333000181000000000000326010000000003",
                    "numero_nfse": "3",
                }
            return {"sucesso": False, "status_code": 404}

    monkeypatch.setattr(
        AdnService,
        "_resolver_prestador_e_certificado",
        classmethod(lambda cls, db, client_id, **kw: (db.query(Client).filter(Client.id == client_id).first(), {}, _FakeSigner(), "homologacao")),
    )
    monkeypatch.setattr("app.services.adn_service.AdnNfseClient", _FakeAdnClient)

    r_rec = client.post(
        "/api/adn/dps/conferir",
        headers=h_admin,
        json={
            "client_id": c1_id,
            "serie": "900",
            "ambiente": "homologacao",
            "consultar_adn": True,
            "ajustar_contador": True,
        },
    )
    assert r_rec.status_code == 200, r_rec.text
    rec = r_rec.json()
    assert rec["consultas_adn_executadas"] == 3
    assert len(rec["recuperadas_adn"]) == 1
    assert rec["recuperadas_adn"][0]["numero_dps"] == 3
    assert rec["lacunas"] == [4, 6]
    assert rec["contador_ajustado"] is True
    assert rec["ultimo_numero_dps_novo"] == 5
    assert rec["proximo_numero_sugerido"] == 6

    # Confirma que a nota recuperada do ADN foi salva com tipo="emitidas" (plural)
    db = SessionLocal()
    try:
        rec_inv = db.query(Invoice).filter(Invoice.numero_dps == 3, Invoice.client_id == c1_id).first()
        assert rec_inv is not None and rec_inv.tipo == "emitidas"
    finally:
        db.close()

    # Série divergente com ajustar_contador=True não sobrescreve contador padrão e retorna aviso
    r_div = client.post(
        "/api/adn/dps/conferir",
        headers=h_admin,
        json={"client_id": c1_id, "serie": "901", "ambiente": "homologacao", "ajustar_contador": True},
    )
    assert r_div.status_code == 200
    assert r_div.json()["contador_ajustado"] is False
    assert r_div.json()["aviso_contador"] is not None


def test_m2_batch_cancel_estorno_lote_and_rbac():
    admin_u, op_u, c1_id, c2_id = _setup_m2()
    h_admin = _auth_headers(admin_u)
    h_op = _auth_headers(op_u)

    batch_id = str(uuid.uuid4())
    db = SessionLocal()
    try:
        inv1 = Invoice(
            client_id=c1_id,
            numero="101",
            chave="32013082211222333000181000000000010126010000000101",
            status="gerada",
            tipo="emitida",
            valor=150.0,
            ambiente="homologacao",
            data_emissao=datetime.datetime.now(datetime.UTC),
        )
        inv2 = Invoice(
            client_id=c1_id,
            numero="102",
            chave="32013082211222333000181000000000010226010000000102",
            status="cancelada",
            tipo="emitida",
            valor=250.0,
            ambiente="homologacao",
            data_emissao=datetime.datetime.now(datetime.UTC),
        )
        inv_c2 = Invoice(
            client_id=c2_id,
            numero="201",
            chave="32013082222333444000192000000000020126010000000201",
            status="gerada",
            tipo="emitida",
            valor=300.0,
            ambiente="homologacao",
            data_emissao=datetime.datetime.now(datetime.UTC),
        )
        db.add_all([inv1, inv2, inv_c2])
        db.flush()

        batch = BatchImport(
            id=batch_id,
            client_id=c1_id,
            filename="lote_m2.xlsx",
            file_hash="hash_m2_test_0001",
            status="COMPLETED",
            total_items=2,
            authorized_items=2,
        )
        db.add(batch)
        db.flush()
        db.add_all(
            [
                BatchImportItem(
                    batch_id=batch_id,
                    row_number=2,
                    payload_json='{"tomador":{"documento":"52998224725"}}',
                    status="AUTHORIZED",
                    invoice_id=inv1.id,
                    chave_acesso=inv1.chave,
                ),
                BatchImportItem(
                    batch_id=batch_id,
                    row_number=3,
                    payload_json='{"tomador":{"documento":"52998224725"}}',
                    status="AUTHORIZED",
                    invoice_id=inv2.id,
                    chave_acesso=inv2.chave,
                ),
            ]
        )
        db.commit()
        inv1_id, inv_c2_id = inv1.id, inv_c2.id
    finally:
        db.close()

    # Validações negativas: sem batch_id/invoice_ids (400) e motivo curto (422)
    assert client.post("/api/adn/nfse/cancelar-lote", headers=h_admin, json={}).status_code == 400
    assert (
        client.post(
            "/api/adn/nfse/cancelar-lote",
            headers=h_admin,
            json={"batch_id": batch_id, "motivo_descricao": "curto"},
        ).status_code
        == 422
    )

    # Anti-IDOR: operador da c1 não pode cancelar nota da c2
    r_forb = client.post(
        "/api/adn/nfse/cancelar-lote",
        headers=h_op,
        json={"invoice_ids": [inv_c2_id], "transmitir": False},
    )
    assert r_forb.status_code == 403

    # Estorno do lote (transmitir=False gera/valida XML e101101 sem rede e sincroniza BatchImportItem)
    r_est = client.post(
        "/api/adn/nfse/cancelar-lote",
        headers=h_op,
        json={
            "batch_id": batch_id,
            "motivo_codigo": 1,
            "motivo_descricao": "Estorno em lote de teste automatizado M2.",
            "transmitir": False,
        },
    )
    assert r_est.status_code == 200, r_est.text
    res = r_est.json()
    assert res["total"] == 2
    assert res["canceladas"] == 1
    assert res["ignoradas"] == 1
    assert res["erros"] == 0

    # Confirma atualização sincronizada em Invoice e BatchImportItem
    db = SessionLocal()
    try:
        refreshed_inv = db.query(Invoice).filter(Invoice.id == inv1_id).first()
        assert refreshed_inv.status == "cancelada"
        refreshed_item = db.query(BatchImportItem).filter(BatchImportItem.invoice_id == inv1_id).first()
        assert refreshed_item.status == "CANCELLED"
        # Nota recebida (de terceiros) deve ser ignorada pelo estorno em lote
        inv_rec = Invoice(
            client_id=c1_id,
            numero="301",
            chave="32013082211222333000181000000000030126010000000301",
            status="gerada",
            tipo="recebidas",
            valor=99.0,
            ambiente="homologacao",
        )
        db.add(inv_rec)
        db.commit()
        inv_rec_id = inv_rec.id
    finally:
        db.close()

    r_rec_skip = client.post(
        "/api/adn/nfse/cancelar-lote",
        headers=h_op,
        json={"invoice_ids": [inv_rec_id], "transmitir": False},
    )
    assert r_rec_skip.status_code == 200
    assert r_rec_skip.json()["canceladas"] == 0
    assert r_rec_skip.json()["ignoradas"] == 1

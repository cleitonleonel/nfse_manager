"""Testes da Fila Explícita de Rascunhos e Reenvio Automático na Emissão Individual."""

from __future__ import annotations

import asyncio
import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.migrations import create_admin_user
from app.database import SessionLocal
from app.main import app
from app.models import Client, EmissionQueue, Invoice, User, UserClient, init_db
from app.services.emission_queue_service import (
    EmissionQueueService,
    is_transient_adn_error,
    is_transient_portal_error,
    utc_now_naive,
)

client = TestClient(app)

CNPJ_A = "54111222000188"
CNPJ_B = "54333444000199"
CHAVE_OK = "32013082254111222000188000000000009996127058537260"


def _sample_payload(client_id: int, **extra):
    base = {
        "client_id": client_id,
        "ambiente": "producao",
        "transmitir": True,
        "tomador": {
            "documento": "07872718000117",
            "razao_social": "TOMADOR FILA TESTE LTDA",
            "endereco": {
                "codigo_municipio": "3201308",
                "cep": "29143529",
                "logradouro": "AV CENTRAL",
                "numero": "100",
                "bairro": "CENTRO",
            },
        },
        "servico": {
            "codigo_municipio_prestacao": "3201308",
            "cTribNac": "010701",
            "descricao": "Consultoria técnica mensal",
            "valor": 250.0,
        },
    }
    base.update(extra)
    return base


@pytest.fixture()
def queue_clients(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NFSE_DOWNLOADS_DIR", str(tmp_path / "downloads"))
    init_db()
    db = SessionLocal()
    try:
        for cnpj in (CNPJ_A, CNPJ_B):
            old = db.query(Client).filter(Client.cnpj == cnpj).first()
            if old:
                db.query(EmissionQueue).filter(EmissionQueue.client_id == old.id).delete()
                db.query(Invoice).filter(Invoice.client_id == old.id).delete()
                db.query(UserClient).filter(UserClient.client_id == old.id).delete()
                db.delete(old)
        db.commit()

        cli_a = Client(
            razao_social="EMPRESA FILA A MEI",
            cnpj=CNPJ_A,
            username=CNPJ_A,
            password="senha-portal-a",
            cert_path=None,
            cert_password=None,
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="mei",
            serie_dps_padrao="900",
            ultimo_numero_dps=0,
            ambiente_padrao="producao",
        )
        cli_b = Client(
            razao_social="EMPRESA FILA B MEI",
            cnpj=CNPJ_B,
            username=CNPJ_B,
            password="senha-portal-b",
            cert_path=None,
            cert_password=None,
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="mei",
            serie_dps_padrao="900",
            ultimo_numero_dps=0,
            ambiente_padrao="producao",
        )
        db.add_all([cli_a, cli_b])
        db.commit()
        db.refresh(cli_a)
        db.refresh(cli_b)
        ids = (cli_a.id, cli_b.id)
    finally:
        db.close()

    yield ids

    db = SessionLocal()
    try:
        for cid in ids:
            db.query(EmissionQueue).filter(EmissionQueue.client_id == cid).delete()
            db.query(Invoice).filter(Invoice.client_id == cid).delete()
            db.query(UserClient).filter(UserClient.client_id == cid).delete()
            db.query(Client).filter(Client.id == cid).delete()
        db.commit()
    finally:
        db.close()


def test_error_classification_matrix():
    """Garante separação correta entre erros transitórios (retry) e definitivos (sem loop)."""
    assert is_transient_adn_error(0) is True
    assert is_transient_adn_error(503) is True
    assert is_transient_adn_error(429) is True
    assert is_transient_adn_error(400) is False
    assert is_transient_adn_error(422) is False
    assert is_transient_adn_error(401) is False

    assert is_transient_portal_error(0) is True
    assert is_transient_portal_error(502) is True
    assert is_transient_portal_error(504) is True
    assert is_transient_portal_error(401) is False
    assert is_transient_portal_error(400) is False


def test_draft_crud_sanitization_and_idempotency(queue_clients):
    """Testa criação, sanitização de segredos, idempotência, edição, stats e exclusão de rascunhos."""
    cli_a_id, _ = queue_clients
    payload = _sample_payload(
        cli_a_id,
        idempotency_key="draft-idem-001",
        certificado_pfx_b64="SEGREDO_PFX_BASE64",
        senha_certificado="SENHA_SECRETA_123",
    )

    r1 = client.post("/api/emission-queue/drafts", json=payload)
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["status"] == "draft"
    assert d1["channel"] == "portal_mei"
    assert d1["valor_servicos"] == 250.0
    assert d1["tomador_nome"] == "TOMADOR FILA TESTE LTDA"
    # AppSec: nunca persiste certificado_pfx_b64 ou senha_certificado
    assert "certificado_pfx_b64" not in d1["payload"]
    assert "senha_certificado" not in d1["payload"]

    # Idempotência: mesmo idempotency_key atualiza sem duplicar
    payload["servico"]["valor"] = 320.0
    r2 = client.post("/api/emission-queue/drafts", json=payload)
    assert r2.status_code == 201
    assert r2.json()["id"] == d1["id"]
    assert r2.json()["valor_servicos"] == 320.0

    # PUT atualiza rascunho
    payload["servico"]["descricao"] = "Consultoria atualizada"
    r_upd = client.put(f"/api/emission-queue/{d1['id']}", json=payload)
    assert r_upd.status_code == 200
    assert r_upd.json()["descricao_resumo"] == "Consultoria atualizada"

    # Stats e listagem
    r_stats = client.get(f"/api/emission-queue/stats?client_id={cli_a_id}")
    assert r_stats.status_code == 200
    assert r_stats.json()["draft"] == 1
    assert r_stats.json()["active_total"] == 1

    r_list = client.get(f"/api/emission-queue?client_id={cli_a_id}&status=draft")
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 1

    # DELETE remove rascunho
    r_del = client.delete(f"/api/emission-queue/{d1['id']}")
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True


def test_portal_mei_network_failure_enqueues_and_retries_successfully(queue_clients):
    """Queda de internet no MEI enfileira em emission_queue (sem duplicar Invoice) e reenvia com sucesso."""
    cli_a_id, _ = queue_clients

    # 1. Queda de internet (status_code=0) -> enfileira como pending_retry
    with patch(
        "app.services.adn_service.AdnService._executar_emissao_portal",
        return_value={
            "sucesso": False,
            "canal": "portal_nacional",
            "status_code": 0,
            "mensagem": "Falha de comunicação com o Portal Nacional: ConnectionError",
            "erros": [],
        },
    ):
        r_fail = client.post(
            "/api/adn/dps/emitir",
            json=_sample_payload(cli_a_id, queue_on_network_error=True, idempotency_key="net-fail-1"),
        )
    assert r_fail.status_code == 200, r_fail.text
    data_fail = r_fail.json()
    assert data_fail["queued"] is True
    assert data_fail["queue_status"] == "pending_retry"
    assert data_fail["next_retry_at"] is not None
    assert data_fail["invoice_id"] is None
    qid = data_fail["queue_id"]

    # Não deve ter criado Invoice duplicada em fila_contingencia
    db = SessionLocal()
    try:
        assert db.query(Invoice).filter(Invoice.client_id == cli_a_id).count() == 0
    finally:
        db.close()

    # 2. Erro definitivo (401 senha inválida) -> NÃO enfileira como pending_retry
    with patch(
        "app.services.adn_service.AdnService._executar_emissao_portal",
        return_value={
            "sucesso": False,
            "canal": "portal_nacional",
            "status_code": 401,
            "mensagem": "Usuário ou senha do Portal Nacional inválidos",
            "erros": [],
        },
    ):
        r_auth = client.post(
            "/api/adn/dps/emitir",
            json=_sample_payload(cli_a_id, queue_on_network_error=True, idempotency_key="auth-fail-1"),
        )
    assert r_auth.status_code == 200
    assert r_auth.json().get("queued") is False
    assert r_auth.json()["status_nota"] == "rejeitada"

    # 3. Reenvio manual do item pendente quando internet volta -> autoriza e marca sent
    with patch(
        "app.services.adn_service.AdnService._executar_emissao_portal",
        return_value={
            "sucesso": True,
            "canal": "portal_nacional",
            "status_code": 200,
            "chave_acesso": CHAVE_OK,
            "xml_path": None,
            "pdf_path": None,
        },
    ):
        r_retry = client.post(f"/api/emission-queue/{qid}/retry")
    assert r_retry.status_code == 200, r_retry.text
    retry_data = r_retry.json()
    assert retry_data["sucesso"] is True
    assert retry_data["item"]["status"] == "sent"
    assert retry_data["item"]["invoice_id"] is not None
    inv_id = retry_data["item"]["invoice_id"]

    # Item já enviado não pode ser excluído (409)
    r_del_sent = client.delete(f"/api/emission-queue/{qid}")
    assert r_del_sent.status_code == 409

    # Integridade referencial: excluir a Invoice desvincula emission_queue.invoice_id = None
    r_del_inv = client.delete(f"/api/invoices/{inv_id}")
    assert r_del_inv.status_code == 200
    db = SessionLocal()
    try:
        q_after = db.query(EmissionQueue).filter(EmissionQueue.id == qid).first()
        assert q_after is not None
        assert q_after.invoice_id is None
    finally:
        db.close()


def test_worker_cycle_and_stale_recovery(queue_clients):
    """Worker processa itens com next_retry_at <= now e recupera itens travados em processing."""
    cli_a_id, _ = queue_clients
    r_draft = client.post("/api/emission-queue/drafts", json=_sample_payload(cli_a_id, idempotency_key="worker-1"))
    qid = r_draft.json()["id"]

    # Simula item travado em processing há 20 minutos -> recover_stale_processing_items libera
    db = SessionLocal()
    try:
        item = db.query(EmissionQueue).filter(EmissionQueue.id == qid).first()
        item.status = "processing"
        item.locked_by = "crashed-worker"
        item.locked_at = utc_now_naive() - datetime.timedelta(minutes=20)
        db.commit()

        recovered = EmissionQueueService.recover_stale_processing_items(db, stale_minutes=10)
        assert recovered == 1
        db.refresh(item)
        assert item.status == "pending_retry"
        assert item.requires_reconciliation == 1

        # Para portal_mei com requires_reconciliation == 1, o worker NÃO duplica emissão (marca failed_permanent)
        res_worker = asyncio.run(EmissionQueueService.run_worker_cycle(db, owner="test-worker"))
        assert res_worker["total_processadas"] == 1
        assert res_worker["autorizadas"] == 0
        db.refresh(item)
        assert item.status == "failed_permanent"
        assert "evitar duplicidade" in (item.last_error or "").lower()
    finally:
        db.close()


@pytest.mark.real_auth
def test_emission_queue_anti_idor_rbac(queue_clients):
    """Operador vinculado apenas à empresa A não acessa nem opera itens da fila da empresa B."""
    cli_a_id, cli_b_id = queue_clients
    db = SessionLocal()
    try:
        db.query(UserClient).delete()
        db.query(User).filter(User.username.in_(["eq_admin", "eq_oper_a"])).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()

    create_admin_user("eq_admin", "eq_admin@empresa.com", "AdminPass1!", "Admin EQ")
    admin_tok = client.post("/api/auth/login", json={"username": "eq_admin", "password": "AdminPass1!"}).json()[
        "access_token"
    ]
    admin_h = {"Authorization": f"Bearer {admin_tok}"}

    # Cria operador vinculado apenas ao client A
    r_op = client.post(
        "/api/auth/users",
        headers=admin_h,
        json={
            "username": "eq_oper_a",
            "email": "eq_oper_a@empresa.com",
            "full_name": "Operador A",
            "password": "OperPass1!",
            "role": "operador",
            "client_ids": [cli_a_id],
        },
    )
    assert r_op.status_code in (200, 201), r_op.text
    op_tok = client.post("/api/auth/login", json={"username": "eq_oper_a", "password": "OperPass1!"}).json()[
        "access_token"
    ]
    op_h = {"Authorization": f"Bearer {op_tok}"}

    # Admin cria rascunho na empresa A e na empresa B
    qa = client.post("/api/emission-queue/drafts", headers=admin_h, json=_sample_payload(cli_a_id)).json()["id"]
    qb = client.post("/api/emission-queue/drafts", headers=admin_h, json=_sample_payload(cli_b_id)).json()["id"]

    # Operador A vê apenas empresa A na listagem e stats
    r_list = client.get("/api/emission-queue", headers=op_h)
    assert r_list.status_code == 200
    assert [it["id"] for it in r_list.json()["items"]] == [qa]

    # Operador A recebe 403 ao tentar acessar/editar/reenviar/excluir item da empresa B
    assert client.get(f"/api/emission-queue/{qb}", headers=op_h).status_code == 403
    assert client.put(f"/api/emission-queue/{qb}", headers=op_h, json=_sample_payload(cli_b_id)).status_code == 403
    assert client.post(f"/api/emission-queue/{qb}/retry", headers=op_h).status_code == 403
    assert client.delete(f"/api/emission-queue/{qb}", headers=op_h).status_code == 403
    assert client.post("/api/emission-queue/drafts", headers=op_h, json=_sample_payload(cli_b_id)).status_code == 403

    # Operador A consegue acessar seu próprio rascunho na empresa A
    assert client.get(f"/api/emission-queue/{qa}", headers=op_h).status_code == 200

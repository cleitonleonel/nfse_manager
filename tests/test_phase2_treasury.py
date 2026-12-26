"""Testes da Fase 2: Tesouraria & Recebíveis (Pré-Split Payment, Parcelamento, Cancelamento e OFX/CSV)."""

from __future__ import annotations

import datetime
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.security import hash_password
from app.database import SessionLocal
from app.main import app
from app.models import Client, Invoice, User, UserClient, init_db
from app.services.treasury_service import tratar_cancelamento_nota_tesouraria


def _rand_cnpj() -> str:
    return str(int(uuid.uuid4().hex[:14], 16) % (10**14)).zfill(14)


def test_tesouraria_ciclo_completo_parcelas_baixa_cancelamento_e_ofx():
    init_db()
    tag = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        cli = Client(cnpj=_rand_cnpj(), razao_social=f"Tesouraria SA {tag}", regime_tributario="normal")
        db.add(cli)
        db.commit()
        db.refresh(cli)

        inv = Invoice(
            client_id=cli.id,
            chave=f"320130821122233300018100000000000099261200{tag}",
            numero="9901",
            tipo="emitidas",
            status="autorizada",
            data_emissao=datetime.datetime(2026, 12, 20, 10, 0, 0),
            tomador_nome="Cliente Alfa Ltda",
            valor=3000.0,
            valor_ibs=3.0,
            valor_cbs=27.0,
        )
        db.add(inv)
        db.commit()
        db.refresh(inv)
        cli_id, inv_id = cli.id, inv.id
    finally:
        db.close()

    with TestClient(app) as client:
        # 1. Cria título em 3 parcelas vinculado à nota, com entrada de R$ 400 na 1ª parcela
        r_create = client.post(
            "/api/treasury/titles",
            json={
                "client_id": cli_id,
                "invoice_id": inv_id,
                "descricao": "Honorários Projeto X",
                "valor_bruto": 3000.0,
                "data_vencimento": "2027-01-20",
                "parcelas": 3,
                "meio_pagamento": "pix",
                "valor_entrada_recebido": 400.0,
            },
        )
        assert r_create.status_code == 200, r_create.text
        titles = r_create.json()["items"]
        assert len(titles) == 3
        # Split IBS/CBS puxado automaticamente da nota (R$ 30 / 3 = R$ 10 por parcela -> líquido esperado R$ 990)
        assert titles[0]["valor_split_ibscbs"] == 10.0
        assert titles[0]["status"] == "parcial"
        assert titles[0]["valor_recebido"] == 400.0
        assert titles[0]["valor_em_aberto"] == 590.0

        # 2. Conciliação via extrato OFX quita automaticamente a 2ª parcela (R$ 990,00)
        ofx_payload = (
            "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>"
            "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20270220<TRNAMT>990.00<FITID>PIX9901<MEMO>PIX CLIENTE ALFA</STMTTRN>"
            "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
        ).encode("utf-8")
        r_ofx = client.post(
            "/api/treasury/reconcile-statement",
            data={"client_id": str(cli_id)},
            files={"file": ("extrato_fev.ofx", ofx_payload, "application/x-ofx")},
        )
        assert r_ofx.status_code == 200, r_ofx.text
        assert r_ofx.json()["total_conciliados"] == 1

        # 3. Cancelamento da NFS-e move títulos com valor recebido para 'pendencia_cancelamento' e estorna abertos
        db2 = SessionLocal()
        try:
            affected = tratar_cancelamento_nota_tesouraria(db2, inv_id, ator_username="admin")
            assert affected == 3
        finally:
            db2.close()

        # 4. Resolve pendência da 1ª parcela convertendo os R$ 400 em Adiantamento do tomador
        r_res = client.post(
            f"/api/treasury/titles/{titles[0]['id']}/resolve-pending",
            json={"acao": "converter_adiantamento"},
        )
        assert r_res.status_code == 200, r_res.text
        adv_id = r_res.json()["advance_id"]
        assert adv_id is not None

        # 5. Cria novo título e abate usando o Adiantamento de R$ 400
        r_new = client.post(
            "/api/treasury/titles",
            json={
                "client_id": cli_id,
                "descricao": "Nova Fatura Substituta",
                "valor_bruto": 1000.0,
                "data_vencimento": "2027-03-10",
                "tomador_nome": "Cliente Alfa Ltda",
            },
        )
        assert r_new.status_code == 200
        new_id = r_new.json()["items"][0]["id"]

        r_settle = client.post(
            f"/api/treasury/titles/{new_id}/settle",
            json={"valor_pago": 400.0, "usar_adiantamento_id": adv_id},
        )
        assert r_settle.status_code == 200, r_settle.text
        assert r_settle.json()["valor_recebido"] == 400.0
        assert r_settle.json()["valor_em_aberto"] == 600.0
        assert r_settle.json()["status"] == "parcial"

        # 6. Summary retorna KPIs consistentes
        r_sum = client.get("/api/treasury/summary", params={"client_id": cli_id})
        assert r_sum.status_code == 200
        assert r_sum.json()["a_receber"] == 600.0
        assert r_sum.json()["pendencias_cancelamento_qtd"] == 1  # a 2ª parcela ainda pendente


@pytest.mark.real_auth
def test_tesouraria_anti_idor_operador_bloqueado():
    init_db()
    tag = uuid.uuid4().hex[:8]
    op_user = f"op_tr_{tag}"
    pwd = f"SenhaTr#{tag}"

    db = SessionLocal()
    try:
        c_ok = Client(cnpj=_rand_cnpj(), razao_social=f"TR Permitida {tag}")
        c_no = Client(cnpj=_rand_cnpj(), razao_social=f"TR Proibida {tag}")
        db.add_all([c_ok, c_no])
        db.commit()
        db.refresh(c_ok)
        db.refresh(c_no)

        op = User(username=op_user, password_hash=hash_password(pwd), role="operador", is_active=1)
        db.add(op)
        db.commit()
        db.refresh(op)
        db.add(UserClient(user_id=op.id, client_id=c_ok.id))
        db.commit()
        ok_id, no_id = c_ok.id, c_no.id
    finally:
        db.close()

    with TestClient(app) as client:
        tok = client.post("/api/auth/login", json={"username": op_user, "password": pwd}).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        assert client.get("/api/treasury/summary", params={"client_id": ok_id}, headers=headers).status_code == 200
        assert client.get("/api/treasury/summary", params={"client_id": no_id}, headers=headers).status_code == 403
        assert (
            client.post(
                "/api/treasury/titles",
                json={"client_id": no_id, "descricao": "Invasao", "valor_bruto": 100.0, "data_vencimento": "2027-01-10"},
                headers=headers,
            ).status_code
            == 403
        )

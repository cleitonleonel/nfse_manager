import json
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.routers.auth import get_current_user
from app.core.security import create_access_token, hash_password
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import (
    Client,
    Customer,
    Invoice,
    RecurringBatchTemplate,
    RecurringBatchTemplateItem,
    ServiceItem,
    User,
    UserClient,
)
from app.services.email_service import EmailService


def test_email_template_rendering_and_xss_safety():
    client = Client(
        razao_social="Escritório Contábil Alpha Ltda",
        cnpj="11222333000181",
        email_assunto_template="NFS-e #{{numero}} ({{competencia}}) - {{prestador}}\r\nBcc: evil@attacker.com",
        email_corpo_template="Prezado(a) {{tomador}},\nValor: {{valor}} | Chave: {{chave}}\n<script>alert(1)</script>",
    )
    invoice = Invoice(
        numero="42",
        chave="52000000000000000000000000000000000000000000000042",
        valor=2350.50,
        valor_liquido=2350.50,
        tomador_nome="Empresa <Beta> & Cia",
        data_emissao=datetime(2026, 12, 1, 10, 0),
        payload_dps_json=json.dumps({"data_competencia": "2026-11-30"}),
    )

    subject = EmailService.renderizar_template(
        client.email_assunto_template, client, invoice, single_line=True
    )
    assert "\r" not in subject and "\n" not in subject
    assert "NFS-e #42 (11/2026) - Escritório Contábil Alpha Ltda" in subject

    html_out = EmailService.montar_html_resumo(client, invoice)
    assert "Prezado(a) Empresa &lt;Beta&gt; &amp; Cia," in html_out
    assert "R$ 2.350,50" in html_out
    assert "<script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out


def test_recurring_batches_crud_emit_and_cascade():
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_current_user] = lambda: User(
        id=997,
        username="pytest_m3_admin",
        role="admin",
        is_active=True,
    )
    db = SessionLocal()
    try:
        cnpj = "88111222000144"
        old = db.query(Client).filter(Client.cnpj == cnpj).first()
        if old:
            db.delete(old)
            db.commit()

        c = Client(
            razao_social="PRESTADOR M3 RECORRENTE LTDA",
            cnpj=cnpj,
            username=cnpj,
            password="123",
            codigo_municipio="3201308",
            uf="ES",
            email_assunto_template="NFS-e #{{numero}} - {{competencia}}",
        )
        db.add(c)
        db.commit()
        db.refresh(c)

        cust1 = Customer(client_id=c.id, documento="11222333000181", razao_social="Tomador 1", email="t1@ex.com")
        cust2 = Customer(client_id=c.id, documento="22333444000172", razao_social="Tomador 2", email="t2@ex.com")
        svc = ServiceItem(
            client_id=c.id,
            titulo="Honorários Mensais",
            descricao="Assessoria contábil mensal",
            valor_unitario=1200.0,
            c_trib_nac="171901",
        )
        db.add_all([cust1, cust2, svc])
        db.commit()
        db.refresh(cust1)
        db.refresh(cust2)
        db.refresh(svc)

        with TestClient(app) as api_client:
            # Criar modelo
            r_create = api_client.post(
                "/api/recurring-batches",
                json={
                    "client_id": c.id,
                    "nome": "Mensalistas Contabilidade",
                    "service_item_id": svc.id,
                    "ambiente": "homologacao",
                    "transmitir_padrao": True,
                    "enviar_email_padrao": False,
                    "itens": [
                        {"customer_id": cust1.id, "valor_customizado": 1500.0},
                        {"customer_id": cust2.id},
                    ],
                },
            )
            assert r_create.status_code == 200, r_create.text
            tpl = r_create.json()
            tpl_id = tpl["id"]
            assert tpl["total_itens"] == 2
            assert tpl["service_item_titulo"] == "Honorários Mensais"

            # Listar
            r_list = api_client.get(f"/api/recurring-batches?client_id={c.id}")
            assert r_list.status_code == 200
            assert any(item["id"] == tpl_id for item in r_list.json())

            # Emitir em 1 clique usando SSoT AdnService.emitir_dps_lote
            mock_result = {
                "total": 2,
                "autorizadas": 2,
                "fila_contingencia": 0,
                "geradas_offline": 0,
                "erros": 0,
                "resultados": [
                    {"indice": 1, "sucesso": True, "customer_id": cust1.id, "status_nota": "gerada"},
                    {"indice": 2, "sucesso": True, "customer_id": cust2.id, "status_nota": "gerada"},
                ],
            }
            with patch(
                "app.api.routers.recurring_batches.AdnService.emitir_dps_lote",
                new=AsyncMock(return_value=mock_result),
            ) as mock_emit:
                r_emit = api_client.post(
                    f"/api/recurring-batches/{tpl_id}/emit",
                    json={"data_competencia": "2026-12-01", "transmitir": True},
                )
                assert r_emit.status_code == 200, r_emit.text
                body = r_emit.json()
                assert body["autorizadas"] == 2
                assert body["template_id"] == tpl_id
                mock_emit.assert_awaited_once()
                sent_req = mock_emit.call_args.kwargs["req"]
                assert len(sent_req.itens) == 2
                assert sent_req.itens[0].servico["valor_servicos"] == 1500.0

            # Verificar que last_emitted_at foi preenchido
            r_get = api_client.get(f"/api/recurring-batches/{tpl_id}")
            assert r_get.status_code == 200
            assert r_get.json()["last_emitted_at"] is not None

            # Excluir cliente deve remover modelos e itens em cascata sem erro de FK
            r_del_client = api_client.delete(f"/api/clients/{c.id}")
            assert r_del_client.status_code == 200
            db.expire_all()
            assert db.query(RecurringBatchTemplate).filter(RecurringBatchTemplate.id == tpl_id).first() is None
            assert (
                db.query(RecurringBatchTemplateItem).filter(RecurringBatchTemplateItem.template_id == tpl_id).count()
                == 0
            )
    finally:
        db.close()
        app.dependency_overrides.clear()


@pytest.mark.real_auth
def test_recurring_batches_anti_idor_rbac():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        for cnpj in ("89111222000111", "89111222000122"):
            old = db.query(Client).filter(Client.cnpj == cnpj).first()
            if old:
                db.delete(old)
        old_u = db.query(User).filter(User.username == "op_m3_idor").first()
        if old_u:
            db.delete(old_u)
        db.commit()

        c1 = Client(razao_social="Empresa 1 M3", cnpj="89111222000111", username="e1", password="123")
        c2 = Client(razao_social="Empresa 2 M3", cnpj="89111222000122", username="e2", password="123")
        op = User(
            username="op_m3_idor",
            password_hash=hash_password("secret123"),
            role="operador",
            is_active=1,
        )
        db.add_all([c1, c2, op])
        db.commit()
        db.refresh(c1)
        db.refresh(c2)
        db.refresh(op)

        # Operador só tem acesso à Empresa 1
        db.add(UserClient(user_id=op.id, client_id=c1.id, access_level="operator"))
        cust_c2 = Customer(client_id=c2.id, documento="55666777000100", razao_social="Tomador C2")
        cust_global = Customer(client_id=None, documento="66777888000199", razao_social="Tomador Global Admin")
        svc_c2 = ServiceItem(client_id=c2.id, titulo="Svc C2", descricao="Desc", valor_unitario=100.0)
        db.add_all([cust_c2, cust_global, svc_c2])
        db.commit()
        db.refresh(cust_c2)
        db.refresh(cust_global)
        db.refresh(svc_c2)

        tpl_c2 = RecurringBatchTemplate(client_id=c2.id, nome="Lote Privado C2", service_item_id=svc_c2.id)
        db.add(tpl_c2)
        db.commit()
        db.refresh(tpl_c2)

        token = create_access_token({"sub": op.username, "role": op.role})
        headers = {"Authorization": f"Bearer {token}"}

        with TestClient(app) as api_client:
            # Operador não pode ler modelo da Empresa 2 -> 403
            r_get = api_client.get(f"/api/recurring-batches/{tpl_c2.id}", headers=headers)
            assert r_get.status_code == 403

            # Operador não pode criar modelo para Empresa 1 apontando tomador da Empresa 2 -> 400
            r_cross = api_client.post(
                "/api/recurring-batches",
                headers=headers,
                json={
                    "client_id": c1.id,
                    "nome": "Tentativa Cross Client",
                    "itens": [{"customer_id": cust_c2.id}],
                },
            )
            assert r_cross.status_code == 400

            # Operador não pode vincular tomador global (client_id=None) -> 400
            r_global = api_client.post(
                "/api/recurring-batches",
                headers=headers,
                json={
                    "client_id": c1.id,
                    "nome": "Tentativa Tomador Global",
                    "itens": [{"customer_id": cust_global.id}],
                },
            )
            assert r_global.status_code == 400

            # Operador não pode emitir modelo da Empresa 2 -> 403
            r_emit = api_client.post(
                f"/api/recurring-batches/{tpl_c2.id}/emit",
                headers=headers,
                json={},
            )
            assert r_emit.status_code == 403
    finally:
        db.close()

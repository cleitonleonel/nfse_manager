"""Testes da Apuração Assistida IBS/CBS e Simulador de Fluxo de Caixa Split Payment (LC 214/2025)."""

from __future__ import annotations

from datetime import datetime
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.security import hash_password
from app.database import SessionLocal
from app.main import app
from app.models import Client, Invoice, User, UserClient, init_db


def _create_client(db, *, cnpj: str, razao: str, regime: str = "normal") -> Client:
    cli = Client(
        cnpj=cnpj,
        razao_social=razao,
        regime_tributario=regime,
    )
    db.add(cli)
    db.commit()
    db.refresh(cli)
    return cli


def _rand_cnpj() -> str:
    return str(int(uuid.uuid4().hex[:14], 16) % (10**14)).zfill(14)


def test_apuracao_assistida_debitos_creditos_e_split_payment():
    init_db()
    tag = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        cli = _create_client(db, cnpj=_rand_cnpj(), razao=f"Servicos Alpha {tag}", regime="normal")

        # 1. Emitida ativa com IBS/CBS
        db.add(
            Invoice(
                client_id=cli.id,
                chave=f"320130821122233300018100000000000001261201{tag}",
                numero="101",
                tipo="emitidas",
                status="autorizada",
                data_emissao=datetime(2026, 12, 5, 10, 0, 0),
                valor=10000.00,
                valor_iss=500.00,
                valor_ibs=10.00,
                valor_cbs=90.00,
                valor_liquido=9500.00,
                cst_ibscbs="000",
            )
        )
        # 2. Emitida cancelada (deve ser ignorada na apuração)
        db.add(
            Invoice(
                client_id=cli.id,
                chave=f"320130821122233300018100000000000002261202{tag}",
                numero="102",
                tipo="emitidas",
                status="cancelada",
                data_emissao=datetime(2026, 12, 6, 10, 0, 0),
                valor=5000.00,
                valor_ibs=5.00,
                valor_cbs=45.00,
                cst_ibscbs="000",
            )
        )
        # 3. Recebida ativa elegível ao crédito (CST 000 com IBS/CBS)
        db.add(
            Invoice(
                client_id=cli.id,
                chave=f"320130829988877700016600000000000003261203{tag}",
                numero="201",
                tipo="recebidas",
                status="autorizada",
                data_emissao=datetime(2026, 12, 7, 11, 0, 0),
                valor=4000.00,
                valor_ibs=4.00,
                valor_cbs=36.00,
                cst_ibscbs="000",
            )
        )
        # 4. Recebida ativa com CST 400 (isenção — não gera crédito)
        db.add(
            Invoice(
                client_id=cli.id,
                chave=f"320130829988877700016600000000000004261204{tag}",
                numero="202",
                tipo="recebidas",
                status="autorizada",
                data_emissao=datetime(2026, 12, 7, 12, 0, 0),
                valor=1000.00,
                valor_ibs=1.00,
                valor_cbs=9.00,
                cst_ibscbs="400",
            )
        )
        # 5. Recebida ativa sem destaque (MEI/Simples por dentro — não gera crédito)
        db.add(
            Invoice(
                client_id=cli.id,
                chave=f"320130829988877700016600000000000005261205{tag}",
                numero="203",
                tipo="recebidas",
                status="autorizada",
                data_emissao=datetime(2026, 12, 8, 9, 0, 0),
                valor=500.00,
                valor_ibs=0.0,
                valor_cbs=0.0,
                cst_ibscbs="000",
            )
        )
        db.commit()
        cli_id = cli.id
    finally:
        db.close()

    with TestClient(app) as client:
        resp = client.get(
            "/api/reports/apuracao-split",
            params={"competencia": "2026-12", "client_id": cli_id},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

    ap = data["apuracao"]
    assert ap["emitidas_ativas"] == 1
    assert ap["emitidas_canceladas"] == 1
    assert ap["debito_ibs"] == 10.00
    assert ap["debito_cbs"] == 90.00
    assert ap["debito_total"] == 100.00

    assert ap["recebidas_ativas"] == 3
    assert ap["recebidas_elegiveis"] == 1
    assert ap["recebidas_nao_elegiveis"] == 2
    assert ap["credito_ibs"] == 4.00
    assert ap["credito_cbs"] == 36.00
    assert ap["credito_total"] == 40.00

    assert ap["saldo_ibs"] == 6.00
    assert ap["saldo_cbs"] == 54.00
    assert ap["saldo_total"] == 60.00
    assert ap["situacao"] == "a_recolher"

    sim = data["simulacao_split_payment"]
    assert sim["faturamento_base"] == 10000.00
    assert sim["compras_creditaveis_base"] == 5500.00
    cenarios = {c["periodo"]: c for c in sim["cenarios"]}

    assert cenarios["2026"]["retencao_efetiva"] is False
    assert cenarios["2026"]["retencao_simplificada"] == 0.00
    assert cenarios["2026"]["caixa_liquido_simplificado"] == 10000.00

    assert cenarios["2027–2028"]["aliquota_total"] == 8.90
    assert cenarios["2027–2028"]["retencao_simplificada"] == 890.00
    assert cenarios["2027–2028"]["caixa_liquido_simplificado"] == 9110.00
    assert cenarios["2027–2028"]["credito_estimado"] == 489.50
    assert cenarios["2027–2028"]["retencao_inteligente"] == 400.50
    assert cenarios["2027–2028"]["caixa_liquido_inteligente"] == 9599.50

    assert cenarios["2033+"]["aliquota_total"] == 26.50
    assert cenarios["2033+"]["retencao_simplificada"] == 2650.00
    assert cenarios["2033+"]["caixa_liquido_simplificado"] == 7350.00


def test_apuracao_split_mei_override_e_validacao_competencia():
    init_db()
    tag = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        cli_mei = _create_client(db, cnpj=_rand_cnpj(), razao=f"Cleiton MEI {tag}", regime="mei")
        cli_id = cli_mei.id
    finally:
        db.close()

    with TestClient(app) as client:
        resp = client.get(
            "/api/reports/apuracao-split",
            params={
                "competencia": "2026-12",
                "client_id": cli_id,
                "faturamento_simulado": 20000,
                "compras_simuladas": 5000,
                "aliquota_cbs": 9.0,
                "aliquota_ibs": 18.0,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["client_regime_info"]["regime_tributario"] == "mei"
        assert "MEI" in (body["client_regime_info"]["aviso_regime"] or "")
        assert body["simulacao_split_payment"]["usando_base_simulada"] is True
        cen33 = next(c for c in body["simulacao_split_payment"]["cenarios"] if c["periodo"] == "2033+")
        assert cen33["aliquota_total"] == 27.0
        assert cen33["retencao_simplificada"] == 5400.00
        assert cen33["retencao_inteligente"] == 4050.00

        bad = client.get("/api/reports/apuracao-split", params={"competencia": "12/2026"})
        assert bad.status_code == 400


@pytest.mark.real_auth
def test_apuracao_split_anti_idor_operador_bloqueado():
    init_db()
    tag = uuid.uuid4().hex[:8]
    op_user = f"op_split_{tag}"
    pwd = f"SenhaSplit#{tag}"

    db = SessionLocal()
    try:
        cli_permitido = _create_client(db, cnpj=_rand_cnpj(), razao=f"Empresa Permitida {tag}")
        cli_proibido = _create_client(db, cnpj=_rand_cnpj(), razao=f"Empresa Proibida {tag}")

        op = User(
            username=op_user,
            full_name="Operador Split",
            email=f"{op_user}@example.com",
            password_hash=hash_password(pwd),
            role="operador",
            is_active=1,
        )
        db.add(op)
        db.commit()
        db.refresh(op)

        db.add(UserClient(user_id=op.id, client_id=cli_permitido.id))
        db.commit()
        perm_id, proib_id = cli_permitido.id, cli_proibido.id
    finally:
        db.close()

    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"username": op_user, "password": pwd})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        ok = client.get(
            "/api/reports/apuracao-split",
            params={"competencia": "2026-12", "client_id": perm_id},
            headers=headers,
        )
        assert ok.status_code == 200, ok.text

        forbidden = client.get(
            "/api/reports/apuracao-split",
            params={"competencia": "2026-12", "client_id": proib_id},
            headers=headers,
        )
        assert forbidden.status_code == 403, forbidden.text

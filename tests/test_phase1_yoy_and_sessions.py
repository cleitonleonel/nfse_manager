"""Testes da Fase 1: Série Histórica Multi-Ano (5 a 10 anos) e Controle de Acessos/Estações."""

from __future__ import annotations

import datetime
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.security import hash_password
from app.database import SessionLocal
from app.main import app
from app.models import Client, Invoice, User, init_db


def _rand_cnpj() -> str:
    return str(int(uuid.uuid4().hex[:14], 16) % (10**14)).zfill(14)


def test_chart_serie_historica_5_e_10_anos():
    init_db()
    tag = uuid.uuid4().hex[:8]
    today = datetime.datetime.now(datetime.UTC).date()
    db = SessionLocal()
    try:
        cli = Client(cnpj=_rand_cnpj(), razao_social=f"Hist MultiAno {tag}", regime_tributario="normal")
        db.add(cli)
        db.commit()
        db.refresh(cli)

        # Cria 1 nota ativa no mês atual e 1 em cada um dos últimos 5 anos no mesmo dia
        for offset, valor in [(0, 10000.0), (1, 8000.0), (2, 6000.0), (3, 5000.0), (4, 4000.0), (5, 2000.0)]:
            ref_date = today.replace(year=today.year - offset, day=min(today.day, 28))
            db.add(
                Invoice(
                    client_id=cli.id,
                    chave=f"32013082112223330001810000000000000{offset}26120{offset}{tag}",
                    numero=str(1000 + offset),
                    tipo="emitidas",
                    status="autorizada",
                    data_emissao=datetime.datetime(ref_date.year, ref_date.month, ref_date.day, 12, 0, 0),
                    valor=valor,
                )
            )
        db.commit()
        cli_id = cli.id
    finally:
        db.close()

    with TestClient(app) as client:
        r5 = client.get(
            "/api/analytics/chart",
            params={"period": "30d", "client_id": cli_id, "compare_yoy": "true"},
        )
        assert r5.status_code == 200, r5.text
        d5 = r5.json()
        assert d5["total_atual"] == 10000.0
        assert len(d5["yoy_years"]) == 5
        by_year = {item["year"]: item for item in d5["yoy_years"]}
        assert by_year[today.year - 1]["total"] == 8000.0
        assert by_year[today.year - 1]["variacao_vs_atual_pct"] == 25.0
        assert by_year[today.year - 5]["total"] == 2000.0

        # Também suporta até 10 anos
        r10 = client.get(
            "/api/analytics/chart",
            params={"period": "30d", "client_id": cli_id, "compare_yoy": "true", "yoy_years_count": 10},
        )
        assert r10.status_code == 200, r10.text
        assert len(r10.json()["yoy_years"]) == 10


@pytest.mark.real_auth
def test_sessoes_ativas_rbac_e_revogacao_imediata():
    init_db()
    tag = uuid.uuid4().hex[:8]
    adm_user = f"sess_adm_{tag}"
    op_user = f"sess_op_{tag}"
    pwd = f"SenhaSess#{tag}"

    db = SessionLocal()
    try:
        db.add(User(username=adm_user, password_hash=hash_password(pwd), role="admin", is_active=1))
        db.add(User(username=op_user, password_hash=hash_password(pwd), role="operador", is_active=1))
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        adm_login = client.post(
            "/api/auth/login",
            json={"username": adm_user, "password": pwd},
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/130.0"},
        )
        assert adm_login.status_code == 200, adm_login.text
        adm_headers = {"Authorization": f"Bearer {adm_login.json()['access_token']}"}

        op_login = client.post(
            "/api/auth/login",
            json={"username": op_user, "password": pwd},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Tauri/2.0"},
        )
        assert op_login.status_code == 200, op_login.text
        op_headers = {"Authorization": f"Bearer {op_login.json()['access_token']}"}

        # Operador não pode listar sessões (403)
        assert client.get("/api/auth/sessions", headers=op_headers).status_code == 403

        # Admin lista sessões e vê a estação Tauri do operador
        sess_res = client.get("/api/auth/sessions", headers=adm_headers)
        assert sess_res.status_code == 200, sess_res.text
        items = sess_res.json()["items"]
        op_sess = next((s for s in items if s["username"] == op_user), None)
        assert op_sess is not None
        assert "Tauri" in op_sess["device_label"]

        # Operador acessa /me normalmente antes da revogação
        assert client.get("/api/auth/me", headers=op_headers).status_code == 200

        # Admin desconecta a estação do operador
        rev = client.delete(f"/api/auth/sessions/{op_sess['id']}", headers=adm_headers)
        assert rev.status_code == 200, rev.text

        # Token do operador passa a ser rejeitado imediatamente (401)
        after = client.get("/api/auth/me", headers=op_headers)
        assert after.status_code == 401

"""Testes da política de vigência da tabela IBS/CBS por ambiente (Produção vs. Homologação)."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.security import hash_password
from app.database import SessionLocal
from app.main import app
from app.models import User, init_db


def _login_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.real_auth
def test_catalog_env_policy_crud_rbac_and_query():
    init_db()
    tag = uuid.uuid4().hex[:8]
    adm_user = f"cat_adm_{tag}"
    op_user = f"cat_op_{tag}"
    pwd = f"SenhaCat#{tag}"

    db = SessionLocal()
    try:
        db.add(User(username=adm_user, password_hash=hash_password(pwd), role="admin", is_active=1))
        db.add(User(username=op_user, password_hash=hash_password(pwd), role="operador", is_active=1))
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        adm_headers = _login_headers(client, adm_user, pwd)
        op_headers = _login_headers(client, op_user, pwd)

        # GET inicial disponível para qualquer autenticado
        r_get = client.get("/api/catalogs/env-policy", headers=op_headers)
        assert r_get.status_code == 200, r_get.text
        data = r_get.json()
        assert data["producao"] == "auto"
        assert data["homologacao"] == "auto"
        assert any(o["value"] == "auto" for o in data["opcoes"])
        assert any(o["value"] == "2026-12-07" for o in data["opcoes"])

        # Operador não pode alterar (403)
        r_forbid = client.put(
            "/api/catalogs/env-policy",
            headers=op_headers,
            json={"producao": "2026-12-06"},
        )
        assert r_forbid.status_code == 403

        # Data inválida retorna 400
        r_bad = client.put(
            "/api/catalogs/env-policy",
            headers=adm_headers,
            json={"producao": "data-invalida"},
        )
        assert r_bad.status_code == 400

        # Admin fixa vigências independentes para Produção e Homologação
        r_put = client.put(
            "/api/catalogs/env-policy",
            headers=adm_headers,
            json={"producao": "2026-12-06", "homologacao": "2026-12-07"},
        )
        assert r_put.status_code == 200, r_put.text
        updated = r_put.json()
        assert updated["producao"] == "2026-12-06"
        assert updated["homologacao"] == "2026-12-07"

        # Endpoints de catálogo aceitam `ambiente=producao` e `ambiente=homologacao`
        r_prod = client.get("/api/catalogs/cclasstrib?apenas_nfse=true&ambiente=producao", headers=adm_headers)
        r_hom = client.get("/api/catalogs/cclasstrib?apenas_nfse=true&ambiente=homologacao", headers=adm_headers)
        assert r_prod.status_code == 200 and len(r_prod.json()) > 0
        assert r_hom.status_code == 200 and len(r_hom.json()) > 0

        r_ind = client.get("/api/catalogs/indop?ambiente=producao", headers=adm_headers)
        assert r_ind.status_code == 200 and len(r_ind.json()) > 0

        # Restaura para auto
        r_reset = client.put(
            "/api/catalogs/env-policy",
            headers=adm_headers,
            json={"producao": "auto", "homologacao": "auto"},
        )
        assert r_reset.status_code == 200
        assert r_reset.json()["producao"] == "auto"

"""Testes dedicados do Marco M1: Tomadores em Massa (Prévia + Exportação) & Grupos."""

from __future__ import annotations

import io
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import openpyxl
import pytest

pytestmark = pytest.mark.real_auth

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DB_FALLBACK_SQLITE", "1")

from app.core.security import hash_password  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Client, Customer, User, UserClient, init_db  # noqa: E402

init_db()
client = TestClient(app)


def _setup_users_and_clients():
    db = SessionLocal()
    try:
        db.query(AuditLog).delete()
        db.query(Customer).delete()
        db.query(UserClient).delete()
        db.query(Client).delete()
        db.query(User).delete()
        db.commit()

        admin = User(
            username="m1_admin",
            email="m1_admin@example.com",
            password_hash=hash_password("SenhaForte#1"),
            role="admin",
            is_active=1,
            token_version=1,
        )
        op = User(
            username="m1_operador",
            email="m1_operador@example.com",
            password_hash=hash_password("SenhaForte#1"),
            role="operador",
            is_active=1,
            token_version=1,
        )
        c1 = Client(razao_social="Empresa Alpha M1", cnpj="11222333000181")
        c2 = Client(razao_social="Empresa Beta M1", cnpj="22333444000192")
        db.add_all([admin, op, c1, c2])
        db.flush()
        db.add(UserClient(user_id=op.id, client_id=c1.id))
        db.commit()
        return admin.username, op.username, c1.id, c2.id
    finally:
        db.close()


def _auth_headers(username: str, password: str = "SenhaForte#1") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_m1_customer_groups_crud_filter_and_rbac():
    admin_u, op_u, c1_id, c2_id = _setup_users_and_clients()
    h_admin = _auth_headers(admin_u)
    h_op = _auth_headers(op_u)

    # Cria tomadores com grupo (normaliza espaços), sem grupo e em outra empresa
    r1 = client.post(
        "/api/customers",
        headers=h_admin,
        json={
            "client_id": c1_id,
            "documento": "11.222.333/0001-81",
            "razao_social": "Tomador VIP 1",
            "grupo": "  Mensalistas   VIP  ",
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["grupo"] == "Mensalistas VIP"
    cust1_id = r1.json()["id"]

    r2 = client.post(
        "/api/customers",
        headers=h_admin,
        json={
            "client_id": c1_id,
            "documento": "52998224725",
            "razao_social": "Tomador Sem Grupo",
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["grupo"] is None

    r3 = client.post(
        "/api/customers",
        headers=h_admin,
        json={
            "client_id": c2_id,
            "documento": "22.333.444/0001-92",
            "razao_social": "Tomador Secreto Beta",
            "grupo": "Beta Exclusivo",
        },
    )
    assert r3.status_code == 200, r3.text

    # Filtro por grupo exato (case-insensitive) e __SEM_GRUPO__
    r_grp = client.get(f"/api/customers?client_id={c1_id}&grupo=mensalistas vip", headers=h_admin)
    assert r_grp.status_code == 200
    assert [c["razao_social"] for c in r_grp.json()] == ["Tomador VIP 1"]

    r_no_grp = client.get(f"/api/customers?client_id={c1_id}&grupo=__SEM_GRUPO__", headers=h_admin)
    assert r_no_grp.status_code == 200
    assert [c["razao_social"] for c in r_no_grp.json()] == ["Tomador Sem Grupo"]

    # Atualização de grupo via PUT
    r_put = client.put(f"/api/customers/{cust1_id}", headers=h_admin, json={"grupo": "Locatários"})
    assert r_put.status_code == 200
    assert r_put.json()["grupo"] == "Locatários"

    # RBAC em /api/customers/groups: operador só enxerga grupos da c1 (não vê "Beta Exclusivo")
    r_groups_op = client.get("/api/customers/groups", headers=h_op)
    assert r_groups_op.status_code == 200
    body_op = r_groups_op.json()
    assert [g["grupo"] for g in body_op["groups"]] == ["Locatários"]
    assert body_op["sem_grupo"] == 1
    assert body_op["total_tomadores"] == 2

    # Operador bloqueado (403) ao tentar consultar/exportar empresa c2
    assert client.get(f"/api/customers/groups?client_id={c2_id}", headers=h_op).status_code == 403
    assert client.get(f"/api/customers/export?format=csv&client_id={c2_id}", headers=h_op).status_code == 403


def test_m1_customer_template_preview_import_and_export_anti_formula_injection():
    admin_u, op_u, c1_id, c2_id = _setup_users_and_clients()
    h_admin = _auth_headers(admin_u)
    h_op = _auth_headers(op_u)

    # 1. Template XLSX inclui coluna grupo, text_columns '@' e aba Instrucoes
    r_tpl = client.get("/api/customers/import/template?format=xlsx", headers=h_admin)
    assert r_tpl.status_code == 200
    wb_tpl = openpyxl.load_workbook(io.BytesIO(r_tpl.content))
    assert "Instrucoes" in wb_tpl.sheetnames
    headers = [wb_tpl.active.cell(1, col).value for col in range(1, 14)]
    assert "grupo" in headers
    assert wb_tpl.active.cell(2, 1).number_format == "@"

    # 2. Planilha com: válido novo, duplicado no arquivo, UF inválida, e documento sintético (aviso DV)
    csv_bytes = (
        "documento;razao_social;grupo;email;telefone;cep;logradouro;numero;complemento;bairro;codigo_municipio;uf;inscricao_municipal\n"
        "11.222.333/0001-81;=SUM(1,2) Empresa Formula;Mensalistas;ok@empresa.com;27999990001;29160000;Av A;10;;Centro;3201308;ES;100\n"
        "11.222.333/0001-81;Duplicado Na Planilha;Mensalistas;dup@empresa.com;27999990001;29160000;Av A;10;;Centro;3201308;ES;100\n"
        "12.345.678/0001-00;Doc Sintetico Com Aviso;VIP;email_invalido;27999;123;Av B;20;;Centro;123;ES;200\n"
        "52998224725;UF Invalida Ltda;VIP;u@e.com;27999990002;29160000;Av C;30;;Centro;3201308;ZZ;300\n"
        "123;Documento Curto;VIP;e@e.com;;;;;;;;ES;\n"
    ).encode("utf-8")

    # Operador não pode fazer preview para empresa c2 (anti-IDOR)
    r_forb = client.post(
        "/api/customers/import/preview",
        headers=h_op,
        data={"client_id": str(c2_id)},
        files={"file": ("t.csv", csv_bytes, "text/csv")},
    )
    assert r_forb.status_code == 403

    # Preview dry-run pelo admin (não persiste nada!)
    r_prev = client.post(
        "/api/customers/import/preview",
        headers=h_admin,
        data={"client_id": str(c1_id), "atualizar_existentes": "true"},
        files={"file": ("tomadores.csv", csv_bytes, "text/csv")},
    )
    assert r_prev.status_code == 200, r_prev.text
    prev = r_prev.json()
    assert prev["total_lidas"] == 5
    assert prev["novos"] == 2  # linha 1 e linha 3 (DV aviso não bloqueante)
    assert prev["ignorados"] == 1  # linha 2 duplicada na própria planilha
    assert prev["erros_count"] == 2  # linha 4 (UF ZZ) e linha 5 (doc curto)
    assert prev["avisos_count"] >= 4  # duplicidade + DV + email + cep + ibge

    # Confirma que preview NÃO gravou nada no banco
    assert client.get(f"/api/customers?client_id={c1_id}", headers=h_admin).json() == []

    # Preview com validar_dv_estrito=true reprova o doc sintético
    r_prev_strict = client.post(
        "/api/customers/import/preview",
        headers=h_admin,
        data={"client_id": str(c1_id), "validar_dv_estrito": "true"},
        files={"file": ("tomadores.csv", csv_bytes, "text/csv")},
    )
    assert r_prev_strict.status_code == 200
    assert r_prev_strict.json()["novos"] == 1
    assert r_prev_strict.json()["erros_count"] == 3

    # 3. Confirma a importação real
    r_imp = client.post(
        "/api/customers/import",
        headers=h_admin,
        data={"client_id": str(c1_id), "atualizar_existentes": "true"},
        files={"file": ("tomadores.csv", csv_bytes, "text/csv")},
    )
    assert r_imp.status_code == 200, r_imp.text
    imp = r_imp.json()
    assert imp["criados"] == 2
    assert imp["ignorados"] == 1
    assert len(imp["erros"]) == 2

    # 4. Exportação CSV e XLSX filtrada por grupo + defesa anti-Formula Injection
    r_exp_csv = client.get(
        f"/api/customers/export?format=csv&client_id={c1_id}&grupo=Mensalistas",
        headers=h_admin,
    )
    assert r_exp_csv.status_code == 200
    csv_text = r_exp_csv.content.decode("utf-8-sig")
    assert "'=SUM(1,2) Empresa Formula" in csv_text
    assert "Doc Sintetico Com Aviso" not in csv_text

    r_exp_xlsx = client.get(
        f"/api/customers/export?format=xlsx&client_id={c1_id}",
        headers=h_admin,
    )
    assert r_exp_xlsx.status_code == 200
    wb_exp = openpyxl.load_workbook(io.BytesIO(r_exp_xlsx.content))
    assert wb_exp.active.max_row == 3  # header + 2 tomadores
    assert wb_exp.active.cell(2, 2).value.startswith("'")

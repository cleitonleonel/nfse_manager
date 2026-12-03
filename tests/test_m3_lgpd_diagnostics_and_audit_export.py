"""Testes dedicados do Marco M3: Anonimização LGPD, Exportação de Auditoria e Pacote de Diagnóstico."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import zipfile

from fastapi.testclient import TestClient
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DB_FALLBACK_SQLITE", "1")
pytestmark = pytest.mark.real_auth

from app.core.lgpd import anonymize_payload_lgpd, anonymize_text_lgpd  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, BackgroundTask, Client, User, init_db  # noqa: E402

init_db()
client = TestClient(app)


def _setup_m3():
    db = SessionLocal()
    try:
        db.query(AuditLog).delete()
        db.query(BackgroundTask).delete()
        db.query(Client).delete()
        db.query(User).delete()
        db.commit()

        admin = User(
            username="m3_admin_cleiton",
            email="cleiton.leonel@example.com",
            password_hash=hash_password("SenhaForte#3"),
            role="admin",
            is_active=1,
            token_version=1,
        )
        op = User(
            username="m3_operador",
            email="operador.m3@example.com",
            password_hash=hash_password("SenhaForte#3"),
            role="operador",
            is_active=1,
            token_version=1,
        )
        c1 = Client(razao_social="Escritorio Contabil Sigiloso LTDA", cnpj="11222333000181")
        db.add_all([admin, op, c1])
        db.commit()
        return admin.username, op.username, c1.id
    finally:
        db.close()


def _auth_headers(username: str, password: str = "SenhaForte#3") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_m3_lgpd_anonymizer_masks_pii_and_redacts_secrets():
    raw_text = (
        "Erro ao enviar nota para joao.silva@empresa.com.br (CPF 123.456.789-01, "
        "CNPJ 11.222.333/0001-81, tel (27) 99988-1234, IP 192.168.15.42). "
        "Header Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.xyz "
        "Query ?token=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.signature123456 "
        "DB postgresql+psycopg2://nfse_user:SuperSecretPass@db:5432/nfse "
        "JWT_SECRET_KEY=\"minha_chave_com_aspas_123456\" POSTGRES_PASSWORD='senha_com_aspas'"
    )
    masked = anonymize_text_lgpd(raw_text)
    for leaked in (
        "joao.silva@empresa.com.br",
        "123.456.789-01",
        "11.222.333/0001-81",
        "99988-1234",
        "192.168.15.42",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        "signature123456",
        "SuperSecretPass",
        "minha_chave_com_aspas_123456",
        "senha_com_aspas",
    ):
        assert leaked not in masked, f"Vazamento detectado: {leaked} em {masked}"
    assert "j***@e***.com.br" in masked
    assert "11.***.***/****-81" in masked
    assert "***.456.789-**" in masked
    assert "192.168.*.*" in masked

    payload = {
        "documento": "11222333000181",
        "email": "fiscal@cliente.com.br",
        "password": "MinhaSenha123",
        "cert_password": "PfxPassword!",
        "api_key": "sk_live_secret_987654",
        "razao_social": "Empresa Confidencial SA",
        "nested": {"ip_address": "10.20.30.40"},
    }
    clean = anonymize_payload_lgpd(payload)
    assert clean["password"] == "[REDACTED]"
    assert clean["cert_password"] == "[REDACTED]"
    assert clean["api_key"] == "[REDACTED]"
    assert clean["documento"] == "11.***.***/****-81"
    assert clean["email"] == "f***@c***.com.br"
    assert clean["nested"]["ip_address"] == "10.20.*.*"
    assert "Confidencial" not in clean["razao_social"]


def test_m3_audit_export_and_diagnostics_zip_lgpd_rbac(tmp_path: Path, monkeypatch):
    admin_u, op_u, c1_id = _setup_m3()
    h_admin = _auth_headers(admin_u)
    h_op = _auth_headers(op_u)

    # Popula log em disco, AuditLog e BackgroundTask com PII + segredo simulado
    monkeypatch.setenv("NFSE_DATA_DIR", str(tmp_path))
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "nfse_manager.log").write_text(
        "2026-12-03 [INFO] app: Falha SMTP para financeiro@sigiloso.com.br CNPJ 11.222.333/0001-81 "
        "JWT_SECRET_KEY=segredo_nunca_exportar\n",
        encoding="utf-8",
    )

    db = SessionLocal()
    try:
        db.add(
            AuditLog(
                actor_username="m3_admin_cleiton",
                actor_role="admin",
                client_id=c1_id,
                action="emission.send_email",
                entity_type="invoice",
                entity_id="99",
                summary="Enviado para financeiro@sigiloso.com.br (CPF 123.456.789-01)",
                details_json=json.dumps(
                    {
                        "destinatario": "financeiro@sigiloso.com.br",
                        "documento": "12345678901",
                        "smtp_password": "SenhaSmtpSecreta!",
                    }
                ),
                status="success",
                ip_address="203.0.113.77",
            )
        )
        db.add(
            BackgroundTask(
                id="task-m3-lgpd",
                status="error",
                progress=100,
                message="Erro ao sincronizar CNPJ 11.222.333/0001-81 em 198.51.100.9",
                result_json=json.dumps({"email": "dono@sigiloso.com.br", "token": "secret_tok_999"}),
            )
        )
        db.commit()
    finally:
        db.close()

    # RBAC: operador recebe 403 tanto na exportação de auditoria quanto no diagnóstico ZIP
    assert client.get("/api/audit-logs/export?format=csv", headers=h_op).status_code == 403
    assert client.get("/api/system/diagnostics/export", headers=h_op).status_code == 403

    # Formato inválido retorna 400
    assert client.get("/api/audit-logs/export?format=xml", headers=h_admin).status_code == 400

    # Exportação de auditoria CSV e JSON anonimizada (padrão LGPD)
    r_csv = client.get("/api/audit-logs/export?format=csv&anonymize=true", headers=h_admin)
    assert r_csv.status_code == 200
    csv_body = r_csv.content.decode("utf-8-sig")
    for leaked in ("financeiro@sigiloso.com.br", "123.456.789-01", "203.0.113.77", "SenhaSmtpSecreta!", "11222333000181"):
        assert leaked not in csv_body

    r_json = client.get("/api/audit-logs/export?format=json&anonymize=true", headers=h_admin)
    assert r_json.status_code == 200
    j_body = r_json.json()
    assert j_body["anonymized_lgpd"] is True
    assert j_body["total"] >= 1
    assert "financeiro@sigiloso.com.br" not in json.dumps(j_body)

    # Pacote ZIP de diagnóstico para suporte (LGPD)
    r_zip = client.get("/api/system/diagnostics/export", headers=h_admin)
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = set(zf.namelist())
        assert {
            "README_LGPD.txt",
            "environment_lgpd.json",
            "audit_logs_lgpd.json",
            "recent_tasks_lgpd.json",
            "application_lgpd.log",
        }.issubset(names)
        all_zip_text = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in names)
        for leaked in (
            "financeiro@sigiloso.com.br",
            "dono@sigiloso.com.br",
            "123.456.789-01",
            "11.222.333/0001-81",
            "203.0.113.77",
            "198.51.100.9",
            "SenhaSmtpSecreta!",
            "secret_tok_999",
            "segredo_nunca_exportar",
        ):
            assert leaked not in all_zip_text, f"PII/segredo vazou no ZIP LGPD: {leaked}"

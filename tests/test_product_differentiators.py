"""Testes dos diferenciais de produto: Termômetro MEI/Simples, Pacote do Contador (ZIP/E-mail) e Backup Automático."""

from __future__ import annotations

import datetime
import io
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.routers.system import run_auto_backup_if_due
from app.core.migrations import create_admin_user
from app.database import SessionLocal
from app.main import app
from app.models import Client, Invoice, SystemSetting, User, UserClient, init_db

client = TestClient(app)

CNPJ_MEI_T = "55111222000177"
CNPJ_SN_T = "55333444000166"


@pytest.fixture()
def diff_clients(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NFSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NFSE_DOWNLOADS_DIR", str(tmp_path / "downloads"))
    init_db()
    db = SessionLocal()
    try:
        for cnpj in (CNPJ_MEI_T, CNPJ_SN_T):
            old = db.query(Client).filter(Client.cnpj == cnpj).first()
            if old:
                db.query(Invoice).filter(Invoice.client_id == old.id).delete()
                db.query(UserClient).filter(UserClient.client_id == old.id).delete()
                db.delete(old)
        db.commit()

        cli_mei = Client(
            razao_social="MEI TERMOMETRO LTDA",
            cnpj=CNPJ_MEI_T,
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="mei",
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_user="envio@example.com",
            smtp_password="secret",
            smtp_from="envio@example.com",
        )
        cli_sn = Client(
            razao_social="SIMPLES NACIONAL LTDA",
            cnpj=CNPJ_SN_T,
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="simples",
        )
        db.add_all([cli_mei, cli_sn])
        db.commit()
        db.refresh(cli_mei)
        db.refresh(cli_sn)

        dl_dir = tmp_path / "downloads" / "sample"
        dl_dir.mkdir(parents=True, exist_ok=True)
        xml_file = dl_dir / "nota1.xml"
        pdf_file = dl_dir / "nota1.pdf"
        xml_file.write_text("<NFSe><infNFSe/></NFSe>", encoding="utf-8")
        pdf_file.write_bytes(b"%PDF-1.4\n%fake\n")

        now = datetime.datetime.now(datetime.UTC)
        db.add_all(
            [
                Invoice(
                    client_id=cli_mei.id,
                    numero="101",
                    chave="32013082255111222000177000000000001016127058537260",
                    status="gerada",
                    tipo="emitidas",
                    valor=70000.0,
                    valor_iss=0.0,
                    data_emissao=now,
                    tomador_nome="CLIENTE ALFA",
                    xml_path="sample/nota1.xml",
                    pdf_path="sample/nota1.pdf",
                ),
                # Cancelada NÃO deve entrar na soma do termômetro
                Invoice(
                    client_id=cli_mei.id,
                    numero="102",
                    chave="32013082255111222000177000000000001026127058537260",
                    status="cancelada",
                    tipo="emitidas",
                    valor=25000.0,
                    data_emissao=now,
                ),
                # Recebida NÃO deve entrar na soma do termômetro
                Invoice(
                    client_id=cli_mei.id,
                    numero="103",
                    chave="32013082255111222000177000000000001036127058537260",
                    status="gerada",
                    tipo="recebidas",
                    valor=15000.0,
                    data_emissao=now,
                ),
                Invoice(
                    client_id=cli_sn.id,
                    numero="201",
                    chave="32013082255333444000166000000000002016127058537260",
                    status="gerada",
                    tipo="emitidas",
                    valor=360000.0,
                    data_emissao=now,
                ),
            ]
        )
        db.commit()
        ids = (cli_mei.id, cli_sn.id)
    finally:
        db.close()

    yield ids

    db = SessionLocal()
    try:
        for cid in ids:
            db.query(Invoice).filter(Invoice.client_id == cid).delete()
            db.query(UserClient).filter(UserClient.client_id == cid).delete()
            db.query(Client).filter(Client.id == cid).delete()
        db.query(SystemSetting).filter(SystemSetting.key.like("auto_backup_%")).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_regime_annual_limit_mei_and_simples(diff_clients):
    """Termômetro calcula corretamente 86,4% (warning) para MEI ignorando canceladas/recebidas e 10% para Simples."""
    cli_mei_id, cli_sn_id = diff_clients
    ano = datetime.datetime.now(datetime.UTC).year

    r_mei = client.get(f"/api/analytics/regime-limit?client_id={cli_mei_id}&ano={ano}")
    assert r_mei.status_code == 200, r_mei.text
    d_mei = r_mei.json()
    assert d_mei["applicable"] is True
    assert d_mei["destaque"]["regime_tributario"] == "mei"
    assert d_mei["destaque"]["faturamento_anual"] == 70000.0
    assert d_mei["destaque"]["limite_anual"] == 81000.0
    assert d_mei["destaque"]["saldo_restante"] == 11000.0
    assert d_mei["destaque"]["percentual_uso"] == 86.4
    assert d_mei["destaque"]["status_alerta"] == "warning"

    r_sn = client.get(f"/api/analytics/regime-limit?client_id={cli_sn_id}&ano={ano}")
    assert r_sn.status_code == 200
    d_sn = r_sn.json()["destaque"]
    assert d_sn["regime_tributario"] == "simples"
    assert d_sn["limite_anual"] == 3600000.0
    assert d_sn["limite_federal"] == 4800000.0
    assert d_sn["percentual_uso"] == 10.0
    assert d_sn["status_alerta"] == "ok"


def test_accountant_package_zip_and_email(diff_clients):
    """Pacote do Contador gera ZIP completo (PDF, CSV, TXT, XML, DANFSe) e envia por e-mail."""
    cli_mei_id, _ = diff_clients
    comp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m")

    # Competência inválida -> 400
    assert client.get(f"/api/reports/accountant-package?client_id={cli_mei_id}&competencia=invalida").status_code == 400

    # Download ZIP
    r_zip = client.get(f"/api/reports/accountant-package?client_id={cli_mei_id}&competencia={comp}")
    assert r_zip.status_code == 200, r_zip.text
    assert r_zip.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = set(zf.namelist())
        assert f"conferencia_{comp}.pdf" in names
        assert f"conferencia_{comp}.csv" in names
        assert "resumo_contador.txt" in names
        assert any(n.startswith("xml/emitidas/") and n.endswith(".xml") for n in names)
        assert any(n.startswith("pdf/emitidas/") and n.endswith(".pdf") for n in names)

    # E-mail inválido -> 400
    r_bad_email = client.post(
        "/api/reports/accountant-package/email",
        json={"client_id": cli_mei_id, "competencia": comp, "destinatario": "invalido"},
    )
    assert r_bad_email.status_code == 400

    # Envio SMTP mockado -> 200
    with patch("app.services.email_service.EmailService._dispatch_smtp") as mock_smtp:
        r_email = client.post(
            "/api/reports/accountant-package/email",
            json={"client_id": cli_mei_id, "competencia": comp, "destinatario": "contador@escritorio.com.br"},
        )
    assert r_email.status_code == 200, r_email.text
    assert r_email.json()["sucesso"] is True
    assert r_email.json()["resumo"]["xml_count"] == 1
    assert r_email.json()["resumo"]["pdf_count"] == 1
    assert mock_smtp.call_count == 1


def test_auto_backup_config_and_due_execution(diff_clients):
    """Configura backup automático agendado, executa quando vencido e respeita intervalo na 2ª execução."""
    r_put = client.put(
        "/api/system/auto-backup",
        json={"enabled": True, "interval_days": 7, "retention": 3},
    )
    assert r_put.status_code == 200, r_put.text
    assert r_put.json()["enabled"] is True
    assert r_put.json()["interval_days"] == 7
    assert r_put.json()["retention"] == 3

    db = SessionLocal()
    try:
        res1 = run_auto_backup_if_due(db)
        assert res1["ran"] is True
        assert res1["filename"].startswith("auto_backup_nfse_")

        res2 = run_auto_backup_if_due(db)
        assert res2["ran"] is False
        assert res2["reason"] == "not_due"
    finally:
        db.close()

    r_get = client.get("/api/system/auto-backup")
    assert r_get.status_code == 200
    assert r_get.json()["last_filename"] == res1["filename"]


@pytest.mark.real_auth
def test_auto_backup_forbidden_for_operator(diff_clients):
    """Operador não-admin recebe 403 ao consultar/alterar backup automático."""
    cli_mei_id, _ = diff_clients
    db = SessionLocal()
    try:
        db.query(UserClient).delete()
        db.query(User).filter(User.username.in_(["diff_admin", "diff_oper"])).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()

    create_admin_user("diff_admin", "diff_admin@empresa.com", "AdminPass1!", "Admin Diff")
    admin_tok = client.post("/api/auth/login", json={"username": "diff_admin", "password": "AdminPass1!"}).json()[
        "access_token"
    ]
    admin_h = {"Authorization": f"Bearer {admin_tok}"}

    r_op = client.post(
        "/api/auth/users",
        headers=admin_h,
        json={
            "username": "diff_oper",
            "email": "diff_oper@empresa.com",
            "full_name": "Operador Diff",
            "password": "OperPass1!",
            "role": "operador",
            "client_ids": [cli_mei_id],
        },
    )
    assert r_op.status_code in (200, 201), r_op.text
    op_tok = client.post("/api/auth/login", json={"username": "diff_oper", "password": "OperPass1!"}).json()[
        "access_token"
    ]
    op_h = {"Authorization": f"Bearer {op_tok}"}

    assert client.get("/api/system/auto-backup", headers=op_h).status_code == 403
    assert (
        client.put("/api/system/auto-backup", headers=op_h, json={"enabled": True, "interval_days": 7, "retention": 5}).status_code
        == 403
    )


def test_encrypted_backup_zip_roundtrip_and_wrong_password(diff_clients):
    """Backup cifrado (.nfsebak AES-256-GCM) valida senha mínima, bloqueia senha errada e restaura com sucesso."""
    # Senha curta (<6 chars) -> 400
    r_short = client.post("/api/system/backup?include_certs=false", headers={"X-Backup-Password": "123"})
    assert r_short.status_code == 400

    # Gera backup cifrado com senha forte
    r_enc = client.post(
        "/api/system/backup?include_certs=false",
        headers={"X-Backup-Password": "SenhaForteBackup#2026"},
    )
    assert r_enc.status_code == 200, r_enc.text
    assert ".nfsebak" in r_enc.headers.get("content-disposition", "")
    enc_bytes = r_enc.content
    assert enc_bytes.startswith(b"NFSE_BAK_ENC_V1:")
    # Garante que NÃO é um ZIP legível em claro
    assert not enc_bytes.startswith(b"PK")

    # Restore sem senha -> 400
    r_no_pwd = client.post(
        "/api/system/restore",
        files={"file": ("backup.nfsebak", enc_bytes, "application/octet-stream")},
    )
    assert r_no_pwd.status_code == 400
    assert "criptografado" in r_no_pwd.text.lower()

    # Restore com senha errada -> 400
    r_wrong = client.post(
        "/api/system/restore",
        files={"file": ("backup.nfsebak", enc_bytes, "application/octet-stream")},
        data={"password": "SenhaErradaQualquer"},
    )
    assert r_wrong.status_code == 400
    assert "incorreta" in r_wrong.text.lower()

    # Restore com senha correta -> 200
    r_ok = client.post(
        "/api/system/restore",
        files={"file": ("backup.nfsebak", enc_bytes, "application/octet-stream")},
        data={"password": "SenhaForteBackup#2026"},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json().get("restored") is True or "restored_tables" in r_ok.json()

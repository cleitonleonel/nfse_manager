from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routers.auth import get_current_user
from app.core.security import create_access_token, hash_password
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Client, SystemSetting, User
from app.services.email_service import SMTP_DEFAULT_SETTING_KEY, EmailService


def _clear_smtp_env(monkeypatch):
    for var in (
        "DEFAULT_SMTP_HOST",
        "DEFAULT_SMTP_PORT",
        "DEFAULT_SMTP_USER",
        "DEFAULT_SMTP_PASSWORD",
        "DEFAULT_SMTP_FROM",
        "DEFAULT_SMTP_TLS",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "SMTP_FROM",
        "SMTP_TLS",
    ):
        monkeypatch.delenv(var, raising=False)


def test_desktop_smtp_blocked_outside_desktop_mode(monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("NFSE_DEPLOYMENT_MODE", "server")
    app.dependency_overrides[get_current_user] = lambda: User(
        id=994,
        username="pytest_smtp_srv",
        role="admin",
        is_active=True,
    )
    try:
        with TestClient(app) as api_client:
            r_get = api_client.get("/api/system/smtp-default")
            assert r_get.status_code == 200
            assert r_get.json()["enabled"] is False

            r_put = api_client.put(
                "/api/system/smtp-default",
                json={
                    "smtp_host": "smtp.gmail.com",
                    "smtp_port": 587,
                    "smtp_user": "fiscal@escritorio.com.br",
                    "smtp_password": "app-password-1234",
                },
            )
            assert r_put.status_code == 403
            assert api_client.delete("/api/system/smtp-default").status_code == 403
            assert api_client.post("/api/system/smtp-default/test", json={}).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_desktop_smtp_lifecycle_encryption_and_client_usage(monkeypatch):
    Base.metadata.create_all(bind=engine)
    _clear_smtp_env(monkeypatch)
    monkeypatch.setenv("NFSE_DEPLOYMENT_MODE", "desktop")

    app.dependency_overrides[get_current_user] = lambda: User(
        id=993,
        username="pytest_smtp_desk",
        role="admin",
        is_active=True,
    )
    db = SessionLocal()
    try:
        db.query(SystemSetting).filter(SystemSetting.key == SMTP_DEFAULT_SETTING_KEY).delete()
        old_c = db.query(Client).filter(Client.cnpj == "55111222000199").first()
        if old_c:
            db.delete(old_c)
        db.commit()

        with TestClient(app) as api_client:
            # 1. Salvar SMTP padrão no modo desktop
            with patch("app.services.email_service.load_dotenv_if_present", return_value={}):
                r_put = api_client.put(
                    "/api/system/smtp-default",
                    json={
                        "smtp_host": "smtp.gmail.com",
                        "smtp_port": 587,
                        "smtp_user": "escritorio@gmail.com",
                        "smtp_password": "minha-app-password-16",
                        "smtp_from": "escritorio@gmail.com",
                        "smtp_tls": True,
                    },
                )
                assert r_put.status_code == 200, r_put.text
                body = r_put.json()
                assert body["enabled"] is True
                assert body["configured"] is True
                assert body["has_password"] is True
                assert body["source"] == "desktop_db"
                assert "smtp_password" not in body

                # Confirmar criptografia em repouso (prefixo enc:) direto no SQL
                raw_secret = db.execute(
                    text("SELECT secret_value FROM system_settings WHERE key = :k"),
                    {"k": SMTP_DEFAULT_SETTING_KEY},
                ).scalar()
                assert raw_secret is not None
                assert str(raw_secret).startswith("enc:")
                assert "minha-app-password-16" not in str(raw_secret)

                # 2. Endpoint /api/clients/smtp/padrao deve refletir a config salva
                r_pad = api_client.get("/api/clients/smtp/padrao")
                assert r_pad.status_code == 200
                pad = r_pad.json()
                assert pad["configured"] is True
                assert pad["source"] == "desktop_db"
                assert pad["desktop_smtp_ui_enabled"] is True
                assert pad["smtp_host"] == "smtp.gmail.com"

                # 3. EmailService.obter_config_smtp deve resolver usando desktop_padrao
                cfg = EmailService.obter_config_smtp(None, db=db)
                assert cfg is not None
                assert cfg["origem"] == "desktop_padrao"
                assert cfg["password"] == "minha-app-password-16"

                # 4. Criar cliente com usar_smtp_padrao=true herda host/user/senha
                r_cli = api_client.post(
                    "/api/clients",
                    data={
                        "cnpj": "55111222000199",
                        "razao_social": "Cliente Desktop SMTP Ltda",
                        "usar_smtp_padrao": "true",
                    },
                )
                assert r_cli.status_code == 200, r_cli.text
                cli_json = r_cli.json()
                assert cli_json["smtp_configurado"] is True
                assert cli_json["smtp_host"] == "smtp.gmail.com"

                # 5. Testar conexão SMTP (mockado)
                mock_smtp = MagicMock()
                mock_smtp.__enter__.return_value = mock_smtp
                with patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp):
                    r_test = api_client.post("/api/system/smtp-default/test", json={})
                    assert r_test.status_code == 200, r_test.text
                    assert r_test.json()["sucesso"] is True
                    mock_smtp.starttls.assert_called_once()
                    mock_smtp.login.assert_called_once_with("escritorio@gmail.com", "minha-app-password-16")

                # 6. Limpar configuração padrão
                r_del = api_client.delete("/api/system/smtp-default")
                assert r_del.status_code == 200
                assert EmailService.obter_defaults_desktop_db(db)["configured"] is False
    finally:
        db.close()
        app.dependency_overrides.clear()


@pytest.mark.real_auth
def test_desktop_smtp_forbidden_for_operator(monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("NFSE_DEPLOYMENT_MODE", "desktop")
    db = SessionLocal()
    try:
        old = db.query(User).filter(User.username == "op_smtp_desk").first()
        if old:
            db.delete(old)
            db.commit()
        op = User(
            username="op_smtp_desk",
            password_hash=hash_password("secret123"),
            role="operador",
            is_active=1,
        )
        db.add(op)
        db.commit()
        token = create_access_token({"sub": op.username, "role": op.role})
        headers = {"Authorization": f"Bearer {token}"}

        with TestClient(app) as api_client:
            assert api_client.get("/api/system/smtp-default", headers=headers).status_code == 403
            assert (
                api_client.put(
                    "/api/system/smtp-default",
                    headers=headers,
                    json={"smtp_host": "smtp.gmail.com", "smtp_user": "a@b.com", "smtp_password": "123"},
                ).status_code
                == 403
            )
    finally:
        db.close()

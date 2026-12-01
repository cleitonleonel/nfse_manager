import io
import zipfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.routers.auth import get_current_user
from app.core.security import create_access_token, hash_password
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Client, Customer, User


def test_backup_and_restore_roundtrip_and_zip_slip(tmp_path, monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("NFSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NFSE_CERTS_DIR", str(tmp_path / "certs"))

    certs_root = tmp_path / "certs" / "66111222000133"
    certs_root.mkdir(parents=True, exist_ok=True)
    cert_file = certs_root / "cert_teste.pfx"
    cert_file.write_bytes(b"FAKE-PFX-BYTES-M4")

    app.dependency_overrides[get_current_user] = lambda: User(
        id=996,
        username="pytest_m4_admin",
        role="admin",
        is_active=True,
    )
    db = SessionLocal()
    try:
        cnpj = "66111222000133"
        old = db.query(Client).filter(Client.cnpj == cnpj).first()
        if old:
            db.delete(old)
            db.commit()

        c = Client(
            razao_social="EMPRESA BACKUP M4 LTDA",
            cnpj=cnpj,
            username=cnpj,
            password="segredo_criptografado",
            cert_path="66111222000133/cert_teste.pfx",
        )
        db.add(c)
        db.commit()
        db.refresh(c)
        db.add(Customer(client_id=c.id, documento="11222333000181", razao_social="Tomador Backup"))
        db.commit()

        with TestClient(app) as api_client:
            # 1. Gerar backup
            r_bkp = api_client.post("/api/system/backup?include_certs=true")
            assert r_bkp.status_code == 200, r_bkp.text
            assert "application/zip" in r_bkp.headers.get("content-type", "")
            zip_bytes = r_bkp.content

            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                names = set(zf.namelist())
                assert "manifest.json" in names
                assert "database_dump.json" in names
                assert "certificados/66111222000133/cert_teste.pfx" in names
                assert not any(n.endswith(".env") for n in names)

            # Listar backups locais rotativos
            r_list = api_client.get("/api/system/backups")
            assert r_list.status_code == 200
            assert len(r_list.json()["backups"]) >= 1

            # 2. Simular perda de dados e certificado
            db.query(Customer).filter(Customer.client_id == c.id).delete()
            db.query(Client).filter(Client.id == c.id).delete()
            db.commit()
            cert_file.unlink()
            assert db.query(Client).filter(Client.cnpj == cnpj).first() is None
            assert not cert_file.exists()
            db.rollback()

            # 3. Restaurar backup
            r_res = api_client.post(
                "/api/system/restore",
                files={"file": ("backup_m4.zip", zip_bytes, "application/zip")},
            )
            assert r_res.status_code == 200, r_res.text
            res_json = r_res.json()
            assert res_json["restored"] is True
            assert res_json["restored_certs"] >= 1
            assert res_json["pre_restore_backup"].startswith("pre_restore_nfse_")

            db.expire_all()
            restored_client = db.query(Client).filter(Client.cnpj == cnpj).first()
            assert restored_client is not None
            assert restored_client.razao_social == "EMPRESA BACKUP M4 LTDA"
            assert restored_client.password == "segredo_criptografado"
            assert cert_file.exists() and cert_file.read_bytes() == b"FAKE-PFX-BYTES-M4"

            # 4. Negativo: Zip Slip deve ser rejeitado com 400
            bad_buf = io.BytesIO()
            with zipfile.ZipFile(bad_buf, "w") as bad_zf:
                bad_zf.writestr("../escape.txt", "hacked")
            r_bad = api_client.post(
                "/api/system/restore",
                files={"file": ("evil.zip", bad_buf.getvalue(), "application/zip")},
            )
            assert r_bad.status_code == 400

            # 5. Negativo: ZIP com .env deve ser rejeitado com 400
            env_buf = io.BytesIO()
            with zipfile.ZipFile(env_buf, "w") as env_zf:
                env_zf.writestr(".env", "SECRET=1")
            r_env = api_client.post(
                "/api/system/restore",
                files={"file": ("env.zip", env_buf.getvalue(), "application/zip")},
            )
            assert r_env.status_code == 400
    finally:
        db.close()
        app.dependency_overrides.clear()


@pytest.mark.real_auth
def test_backup_endpoints_forbidden_for_operator():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        old = db.query(User).filter(User.username == "op_m4_bkp").first()
        if old:
            db.delete(old)
            db.commit()
        op = User(
            username="op_m4_bkp",
            password_hash=hash_password("secret123"),
            role="operador",
            is_active=1,
        )
        db.add(op)
        db.commit()
        token = create_access_token({"sub": op.username, "role": op.role})
        headers = {"Authorization": f"Bearer {token}"}

        with TestClient(app) as api_client:
            assert api_client.get("/api/system/backups", headers=headers).status_code == 403
            assert api_client.post("/api/system/backup", headers=headers).status_code == 403
            assert (
                api_client.post(
                    "/api/system/restore",
                    headers=headers,
                    files={"file": ("x.zip", b"notazip", "application/zip")},
                ).status_code
                == 403
            )
    finally:
        db.close()


def test_check_update_returns_installer_assets_and_self_update_flag(monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("NFSE_DISABLE_SELF_UPDATE", "1")
    app.dependency_overrides[get_current_user] = lambda: User(
        id=995,
        username="pytest_m4_upd",
        role="admin",
        is_active=True,
    )
    fake_release = {
        "tag_name": "v9.9.9",
        "html_url": "https://github.com/cleitonleonel/nfse_manager/releases/tag/v9.9.9",
        "zipball_url": "https://api.github.com/repos/cleitonleonel/nfse_manager/zipball/v9.9.9",
        "body": "Release de teste",
        "assets": [
            {
                "name": "NFSe-Manager_9.9.9_x64-setup.exe",
                "size": 52428800,
                "browser_download_url": "https://example.com/setup.exe",
            },
            {
                "name": "nfse-manager_9.9.9_amd64.AppImage",
                "size": 60000000,
                "browser_download_url": "https://example.com/app.AppImage",
            },
            {
                "name": "nfse-manager_9.9.9_amd64.AppImage.tar.gz.sig",
                "size": 256,
                "browser_download_url": "https://example.com/app.sig",
            },
        ],
    }
    try:
        with patch("app.api.routers.system._latest_release_data", return_value=fake_release):
            with TestClient(app) as api_client:
                r = api_client.get("/api/system/check-update")
                assert r.status_code == 200
                data = r.json()
                assert data["update_available"] is True
                assert data["self_update_allowed"] is False
                names = [a["name"] for a in data["assets"]]
                assert "NFSe-Manager_9.9.9_x64-setup.exe" in names
                assert "nfse-manager_9.9.9_amd64.AppImage" in names
                assert "nfse-manager_9.9.9_amd64.AppImage.tar.gz.sig" not in names
    finally:
        app.dependency_overrides.clear()



def test_download_official_installer_allowlist_and_appimage_chmod(monkeypatch, tmp_path):
    """Valida download assistido de instalador oficial com allowlist anti-SSRF, progresso e chmod +x no AppImage."""
    import os
    import stat
    from unittest.mock import MagicMock

    from app.api.routers import system as sys_router
    from app.api.state import TaskStore

    fake_release = {
        "tag_name": "v9.9.9",
        "html_url": "https://github.com/cleitonleonel/nfse_manager/releases/tag/v9.9.9",
        "assets": [
            {
                "name": "nfse-manager_9.9.9_amd64.AppImage",
                "size": 16,
                "browser_download_url": "https://github.com/cleitonleonel/nfse_manager/releases/download/v9.9.9/nfse-manager_9.9.9_amd64.AppImage",
            },
            {
                "name": "evil_external.exe",
                "size": 16,
                "browser_download_url": "https://evil.example.com/payload.exe",
            },
        ],
    }

    mock_stream = MagicMock()
    mock_stream.__enter__.return_value = mock_stream
    mock_stream.headers = {"Content-Length": "16"}
    mock_stream.iter_bytes.return_value = [b"APPIMAGE-BINARY!"]

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.stream.return_value = mock_stream

    try:
        with (
            patch.object(sys_router, "_latest_release_data", return_value=fake_release),
            patch.object(sys_router, "_resolve_user_installer_downloads_dir", return_value=tmp_path),
            patch.object(sys_router.httpx, "Client", return_value=mock_client),
        ):
            with TestClient(app) as api_client:
                # Asset inexistente -> 404
                r404 = api_client.post("/api/system/update/download-installer", json={"asset_name": "nao_existe.deb"})
                assert r404.status_code == 404

                # Asset apontando fora do repositório oficial -> 400 (anti-SSRF)
                r400 = api_client.post("/api/system/update/download-installer", json={"asset_name": "evil_external.exe"})
                assert r400.status_code == 400

                # Asset oficial AppImage -> 200, grava arquivo e aplica permissão executável
                r_ok = api_client.post(
                    "/api/system/update/download-installer",
                    json={"asset_name": "nfse-manager_9.9.9_amd64.AppImage"},
                )
                assert r_ok.status_code == 200
                task_id = r_ok.json()["task_id"]

                status = TaskStore.get_task(task_id)
                assert status is not None
                assert status["status"] == "completed"
                assert status["phase"] == "installer_ready"
                saved = tmp_path / "nfse-manager_9.9.9_amd64.AppImage"
                assert saved.is_file()
                assert saved.read_bytes() == b"APPIMAGE-BINARY!"
                if os.name != "nt":
                    assert bool(stat.S_IMODE(saved.stat().st_mode) & 0o111)
    finally:
        pass

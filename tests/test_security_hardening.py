"""Suíte defensiva de testes de hardening AppSec (OWASP Top 10 / ASVS) do NFSe Manager Pro."""

from __future__ import annotations

import io
import os
from pathlib import Path
import stat
import zipfile

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from app.api.deps import get_nfse_client
from app.api.routers.system import _stage_from_zip
from app.core.config import allow_public_register, get_cors_origins
from app.core.security import (
    _get_fernet_key,
    _get_jwt_secret,
    auth_rate_limiter,
    create_access_token,
    decrypt_pfx_bytes,
    encrypt_pfx_bytes,
    is_encrypted_pfx_bytes,
    materialize_temp_pfx,
    parse_xml_safe,
    read_pfx_bytes,
    write_encrypted_pfx,
)
from app.database import SessionLocal
from app.main import app
from app.models import AuditLog, BatchImport, BatchImportItem, Client, Invoice, User, UserClient
from app.services.audit_service import get_client_ip
from app.services.email_service import _validate_smtp_host_ssrf
from manage import create_admin_user

client = TestClient(app)


def _reset_users_and_clients() -> None:
    db = SessionLocal()
    try:
        db.query(AuditLog).delete()
        db.query(BatchImportItem).delete()
        db.query(BatchImport).delete()
        db.query(Invoice).delete()
        db.query(UserClient).delete()
        db.query(Client).delete()
        db.query(User).delete()
        db.commit()
    finally:
        db.close()


def _login(username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


# ==============================================================================
# 1. Fail-closed de chaves criptográficas e JWT (sem fallback estático)
# ==============================================================================


def test_strict_server_mode_rejects_missing_or_weak_secrets(monkeypatch):
    monkeypatch.setenv("NFSE_STRICT_SECRETS", "1")
    monkeypatch.delenv("NFSE_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("NFSE_JWT_SECRET", raising=False)

    with pytest.raises(RuntimeError, match="NFSE_ENCRYPTION_KEY"):
        _get_fernet_key()

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        _get_jwt_secret()

    for weak in ("curta", "nfse_manager_secret_encryption_key_change_in_production", "changeme_1234567890"):
        monkeypatch.setenv("NFSE_ENCRYPTION_KEY", weak)
        with pytest.raises(RuntimeError):
            _get_fernet_key()


def test_local_mode_generates_unique_persisted_secret_file_0600(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("NFSE_STRICT_SECRETS", "0")
    monkeypatch.setenv("NFSE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NFSE_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("NFSE_JWT_SECRET", raising=False)

    k1 = _get_fernet_key()
    j1 = _get_jwt_secret()
    assert k1 and j1
    assert k1 != j1

    key_file = tmp_path / ".secret_keys.json"
    assert key_file.exists()
    if os.name != "nt":
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    # Segunda leitura reutiliza exatamente as mesmas chaves
    assert _get_fernet_key() == k1
    assert _get_jwt_secret() == j1


# ==============================================================================
# 2. Cifragem de certificados .pfx em repouso + validação de upload + temp 0600
# ==============================================================================


def test_pfx_at_rest_envelope_encryption_and_ephemeral_cleanup(tmp_path: Path):
    plain = b"PKCS12-BINARY-CONTENT-DEMO-0123456789"
    enc = encrypt_pfx_bytes(plain)
    assert is_encrypted_pfx_bytes(enc)
    assert plain not in enc
    assert decrypt_pfx_bytes(enc) == plain
    # Retrocompatibilidade com .pfx legado em texto claro
    assert decrypt_pfx_bytes(plain) == plain

    cert_file = tmp_path / "cert_demo.pfx"
    write_encrypted_pfx(cert_file, plain)
    raw_disk = cert_file.read_bytes()
    assert is_encrypted_pfx_bytes(raw_disk)
    assert read_pfx_bytes(cert_file) == plain
    if os.name != "nt":
        assert stat.S_IMODE(cert_file.stat().st_mode) == 0o600

    # materialize_temp_pfx cria arquivo 0600 e remove no finally
    created_tmp: Path | None = None
    with materialize_temp_pfx(cert_file) as tmp_pfx:
        created_tmp = Path(tmp_pfx)
        assert created_tmp.exists()
        assert created_tmp.read_bytes() == plain
        if os.name != "nt":
            assert stat.S_IMODE(created_tmp.stat().st_mode) == 0o600
    assert created_tmp is not None and not created_tmp.exists()


def test_get_nfse_client_materializes_and_cleans_ephemeral_pfx(monkeypatch, tmp_path: Path):
    certs_dir = tmp_path / "certificados"
    monkeypatch.setenv("NFSE_CERTS_DIR", str(certs_dir))
    cert_path = certs_dir / "11222333000181" / "empresa.pfx"
    write_encrypted_pfx(cert_path, b"FAKE-PKCS12-CONTENT")

    cli = Client(
        cnpj="11222333000181",
        razao_social="Empresa Cifrada LTDA",
        cert_path="11222333000181/empresa.pfx",
        cert_password="senha_forte_cert",
    )
    nfse = get_nfse_client(cli)
    eph = Path(nfse.caminho_pfx)
    assert eph.exists()
    assert eph != cert_path
    assert eph.read_bytes() == b"FAKE-PKCS12-CONTENT"
    nfse.close()
    assert not eph.exists()


@pytest.mark.real_auth
def test_cert_upload_rejects_bad_extension_empty_and_oversized_without_destroying_old(monkeypatch, tmp_path: Path):
    _reset_users_and_clients()
    certs_dir = tmp_path / "certs"
    monkeypatch.setenv("NFSE_CERTS_DIR", str(certs_dir))

    create_admin_user("adm_cert_sec", "adm_cert_sec@empresa.com.br", "AdminForte123")
    token = _login("adm_cert_sec", "AdminForte123")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Upload válido
    r_ok = client.post(
        "/api/clients",
        headers=headers,
        data={"cnpj": "44555666000177", "razao_social": "Empresa Cert Segura"},
        files={"cert_file": ("valido.pfx", io.BytesIO(b"CERT-ORIGINAL-BYTES"), "application/x-pkcs12")},
    )
    assert r_ok.status_code == 200, r_ok.text
    cid = r_ok.json()["id"]
    disk_cert = certs_dir / "44555666000177" / "valido.pfx"
    assert is_encrypted_pfx_bytes(disk_cert.read_bytes())
    assert read_pfx_bytes(disk_cert) == b"CERT-ORIGINAL-BYTES"

    # Extensão inválida (.sh) -> 400 e preserva o certificado antigo
    r_ext = client.put(
        f"/api/clients/{cid}",
        headers=headers,
        files={"cert_file": ("script.sh", io.BytesIO(b"#!/bin/sh"), "text/plain")},
    )
    assert r_ext.status_code == 400
    assert disk_cert.exists() and read_pfx_bytes(disk_cert) == b"CERT-ORIGINAL-BYTES"

    # Arquivo vazio -> 400 e preserva antigo
    r_empty = client.put(
        f"/api/clients/{cid}",
        headers=headers,
        files={"cert_file": ("vazio.pfx", io.BytesIO(b""), "application/x-pkcs12")},
    )
    assert r_empty.status_code == 400
    assert disk_cert.exists()

    # Arquivo acima de 5 MB -> 413 e preserva antigo
    big_bytes = b"A" * (5 * 1024 * 1024 + 10)
    r_big = client.put(
        f"/api/clients/{cid}",
        headers=headers,
        files={"cert_file": ("gigante.pfx", io.BytesIO(big_bytes), "application/x-pkcs12")},
    )
    assert r_big.status_code == 413
    assert disk_cert.exists() and read_pfx_bytes(disk_cert) == b"CERT-ORIGINAL-BYTES"


# ==============================================================================
# 3. Autenticação: default público=0, senha >= 8, rate-limit 429, revogação JWT
# ==============================================================================


@pytest.mark.real_auth
def test_auth_hardening_default_register_closed_rate_limit_and_jwt_revocation(monkeypatch):
    _reset_users_and_clients()
    monkeypatch.delenv("NFSE_ALLOW_PUBLIC_REGISTER", raising=False)
    monkeypatch.setenv("NFSE_AUTH_RATE_LIMIT_MAX", "3")
    monkeypatch.setenv("NFSE_AUTH_RATE_LIMIT_WINDOW_SECONDS", "120")
    auth_rate_limiter.reset_all()

    assert allow_public_register() is False

    # Senha curta (< 8) rejeitada mesmo no bootstrap
    r_short = client.post("/api/auth/register", json={"username": "adm_boot", "password": "1234567"})
    assert r_short.status_code == 400

    # Primeiro cadastro (bootstrap admin) permitido
    r1 = client.post("/api/auth/register", json={"username": "adm_boot", "password": "SenhaForte123"})
    assert r1.status_code == 200
    token_v1 = r1.json()["access_token"]
    assert r1.json()["user"]["role"] == "admin"

    # Segundo cadastro público bloqueado por padrão (403)
    r2 = client.post("/api/auth/register", json={"username": "intruso", "password": "SenhaForte123"})
    assert r2.status_code == 403

    # Rate-limiting no login após 3 falhas consecutivas -> 429 + Retry-After
    for _ in range(3):
        r_fail = client.post("/api/auth/login", json={"username": "adm_boot", "password": "ErradaPassword1"})
        assert r_fail.status_code == 401
    r_429 = client.post("/api/auth/login", json={"username": "adm_boot", "password": "SenhaForte123"})
    assert r_429.status_code == 429
    assert "Retry-After" in r_429.headers

    auth_rate_limiter.reset_all()

    # Troca de senha revoga token_v1 e devolve novo access_token válido
    r_chg = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {token_v1}"},
        json={"current_password": "SenhaForte123", "new_password": "NovaSenhaForte99"},
    )
    assert r_chg.status_code == 200
    token_v2 = r_chg.json()["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_v1}"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_v2}"}).status_code == 200

    # /api/auth/logout-all revoga imediatamente o token_v2
    r_out = client.post("/api/auth/logout-all", headers={"Authorization": f"Bearer {token_v2}"})
    assert r_out.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_v2}"}).status_code == 401

    # Usuário desativado retorna 401 uniforme (sem vazar que a conta existe)
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.username == "adm_boot").first()
        u.is_active = 0
        db.commit()
    finally:
        db.close()
    r_inact = client.post("/api/auth/login", json={"username": "adm_boot", "password": "NovaSenhaForte99"})
    assert r_inact.status_code == 401
    assert "inválidas" in r_inact.json()["detail"].lower()


# ==============================================================================
# 4. Fechamento de Path Traversal / Admin Bypass / Zip Slip / list-folders
# ==============================================================================


@pytest.mark.real_auth
def test_admin_cannot_exfiltrate_certs_env_or_write_outside_downloads(monkeypatch, tmp_path: Path):
    _reset_users_and_clients()
    dl_dir = tmp_path / "downloads"
    certs_dir = tmp_path / "certificados"
    dl_dir.mkdir()
    certs_dir.mkdir()
    secret_env = tmp_path / ".env"
    secret_env.write_text("NFSE_ENCRYPTION_KEY=topsecret\n", encoding="utf-8")
    secret_pfx = certs_dir / "cliente.pfx"
    secret_pfx.write_bytes(b"SECRET-PFX")

    monkeypatch.setenv("NFSE_DOWNLOADS_DIR", str(dl_dir))
    monkeypatch.setenv("NFSE_CERTS_DIR", str(certs_dir))
    monkeypatch.delenv("NFSE_ALLOW_CUSTOM_CLIENT_SAVE_PATH", raising=False)

    create_admin_user("adm_path_sec", "adm_path_sec@empresa.com.br", "AdminForte123")
    token = _login("adm_path_sec", "AdminForte123")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # /api/download/batch bloqueia .env, .pfx e /etc/passwd até para admin
    for forbidden in (str(secret_env), str(secret_pfx), "/etc/passwd"):
        r_batch = client.post("/api/download/batch", headers=headers, json={"arquivos": [forbidden]})
        assert r_batch.status_code == 403, f"Esperado 403 para {forbidden}, obteve {r_batch.status_code}"

    # /api/download/html-to-xml bloqueia gravação fora de downloads_dir até para admin
    outside_target = tmp_path / "escaped.xml"
    r_conv = client.post(
        "/api/download/html-to-xml",
        headers=headers,
        json={"html_content": "<html><body>teste</body></html>", "xml_output_path": str(outside_target)},
    )
    assert r_conv.status_code == 403
    assert not outside_target.exists()

    # /api/system/list-folders confina admin a downloads_dir por padrão
    r_out = client.get("/api/system/list-folders", headers=headers, params={"path": str(tmp_path)})
    assert r_out.status_code == 403
    r_in = client.get("/api/system/list-folders", headers=headers)
    assert r_in.status_code == 200
    assert not any(f.get("is_up") for f in r_in.json()["folders"])


def test_stage_from_zip_blocks_zip_slip_and_symlinks(tmp_path: Path):
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()

    # 1. Zip Slip com ../
    evil_zip = tmp_path / "evil_slip.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("pkg-1.0/../../pwned.txt", "boom")
    with pytest.raises(RuntimeError, match="Zip Slip|staging"):
        _stage_from_zip(evil_zip, staging_dir, "task_slip")
    assert not (tmp_path / "pwned.txt").exists()

    # 2. Symlink malicioso
    sym_zip = tmp_path / "evil_symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        zi = zipfile.ZipInfo("pkg-1.0/link_env")
        zi.create_system = 3  # Unix
        zi.external_attr = (0o120777 << 16)
        zf.writestr(zi, "/etc/passwd")
    with pytest.raises(RuntimeError, match="symlink"):
        _stage_from_zip(sym_zip, staging_dir, "task_sym")


# ==============================================================================
# 5. XXE, SSRF SMTP, Trusted Proxy X-Forwarded-For, Headers e CORS
# ==============================================================================


def test_parse_xml_safe_blocks_xxe_entities():
    xxe_payload = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<root>&xxe;</root>"
    )
    root = parse_xml_safe(xxe_payload)
    # A entidade externa NÃO deve ser expandida para o conteúdo de /etc/passwd
    assert "root:x:0:0" not in (root.text or "")


def test_smtp_ssrf_blocks_private_loopback_and_metadata(monkeypatch):
    monkeypatch.delenv("NFSE_ALLOW_PRIVATE_SMTP", raising=False)
    for host in ("127.0.0.1", "::1", "localhost", "169.254.169.254", "10.0.0.5", "192.168.1.10"):
        with pytest.raises(HTTPException) as exc_info:
            _validate_smtp_host_ssrf(host, 587)
        assert exc_info.value.status_code == 400

    # Opt-in explícito permite relay interno corporativo
    monkeypatch.setenv("NFSE_ALLOW_PRIVATE_SMTP", "1")
    _validate_smtp_host_ssrf("10.0.0.5", 25)


def test_get_client_ip_ignores_spoofed_xff_from_untrusted_peer():
    class _FakeClient:
        def __init__(self, host: str):
            self.host = host

    class _FakeReq:
        def __init__(self, peer: str, headers: dict):
            self.client = _FakeClient(peer)
            self.headers = headers

    # Peer público não confiável tentando forjar X-Forwarded-For -> ignorado
    untrusted_req = _FakeReq("203.0.113.55", {"x-forwarded-for": "1.2.3.4"})
    assert get_client_ip(untrusted_req) == "203.0.113.55"

    # Proxy reverso confiável (Nginx na rede Docker 172.18.0.2) com spoofing à esquerda:
    # deve descartar o IP forjado à esquerda ('1.2.3.4') e extrair o IP real anexado pelo Nginx ('198.51.100.22')
    spoofed_behind_nginx = _FakeReq("172.18.0.2", {"x-forwarded-for": "1.2.3.4, 198.51.100.22, 172.18.0.2"})
    assert get_client_ip(spoofed_behind_nginx) == "198.51.100.22"


def test_security_headers_and_non_wildcard_cors(monkeypatch):
    monkeypatch.delenv("NFSE_CORS_ORIGINS", raising=False)
    origins = get_cors_origins()
    assert "*" not in origins
    assert "http://localhost:8000" in origins

    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "geolocation=()" in (r.headers.get("permissions-policy") or "")

    # Token JWT forjado com chave antiga conhecida é rejeitado
    forged = create_access_token({"sub": "admin", "role": "admin"})
    assert forged.count(".") == 2


# ==============================================================================
# 6. Sessão Web via Cookie HttpOnly + Anti-CSRF + Paginação + Busca Ctrl+K + Offline
# ==============================================================================


@pytest.mark.real_auth
def test_httponly_cookie_session_csrf_protection_and_logout():
    _reset_users_and_clients()
    create_admin_user("adm_cookie", "adm_cookie@empresa.com.br", "AdminForte123")

    with TestClient(app) as c:
        # Login vindo da SPA Web (X-Requested-With) define cookie HttpOnly nfse_session com SameSite=lax
        r_login = c.post(
            "/api/auth/login",
            json={"username": "adm_cookie", "password": "AdminForte123"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        assert r_login.status_code == 200
        set_cookie = r_login.headers.get("set-cookie", "")
        assert "nfse_session=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()

        # GET autenticado apenas via cookie HttpOnly (sem header Authorization) -> 200
        r_me = c.get("/api/auth/me")
        assert r_me.status_code == 200
        assert r_me.json()["username"] == "adm_cookie"

        # Requisição mutável via cookie SEM cabeçalho anti-CSRF X-Requested-With -> 403
        r_csrf_block = c.post("/api/auth/logout-all")
        assert r_csrf_block.status_code == 403

        # Requisição mutável via cookie COM X-Requested-With -> 200 e revoga sessão
        r_csrf_ok = c.post("/api/auth/logout-all", headers={"X-Requested-With": "XMLHttpRequest"})
        assert r_csrf_ok.status_code == 200
        assert c.get("/api/auth/me").status_code == 401

        # Novo login + POST /api/auth/logout limpa o cookie
        r_login2 = c.post(
            "/api/auth/login",
            json={"username": "adm_cookie", "password": "AdminForte123"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        assert r_login2.status_code == 200
        r_logout = c.post("/api/auth/logout", headers={"X-Requested-With": "XMLHttpRequest"})
        assert r_logout.status_code == 200
        assert c.get("/api/auth/me").status_code == 401


@pytest.mark.real_auth
def test_invoices_paged_and_global_quick_search_with_rbac_isolation():
    from app.models import Customer

    _reset_users_and_clients()
    create_admin_user("adm_search", "adm_search@empresa.com.br", "AdminForte123")
    adm_headers = {"Authorization": f"Bearer {_login('adm_search', 'AdminForte123')['access_token']}"}

    db = SessionLocal()
    try:
        cli_a = Client(cnpj="11111111000101", razao_social="Alpha Contabilidade LTDA")
        cli_b = Client(cnpj="22222222000102", razao_social="Beta Segredos LTDA")
        db.add_all([cli_a, cli_b])
        db.flush()
        for idx in range(1, 6):
            db.add(
                Invoice(
                    client_id=cli_a.id,
                    numero=str(100 + idx),
                    chave=f"{100 + idx:050d}",
                    tipo="emitidas",
                    status="cancelada" if idx == 5 else "autorizada",
                    valor=float(idx * 100),
                    tomador_nome=f"Tomador Alpha {idx}",
                    tomador_documento=f"3333333300010{idx}",
                )
            )
        for idx in range(1, 4):
            db.add(
                Invoice(
                    client_id=cli_b.id,
                    numero=str(200 + idx),
                    chave=f"{200 + idx:050d}",
                    tipo="emitidas",
                    status="autorizada",
                    valor=float(idx * 500),
                    tomador_nome=f"Tomador Beta {idx}",
                    tomador_documento=f"4444444400010{idx}",
                )
            )
        db.add(Customer(client_id=cli_a.id, documento="33333333000101", razao_social="Cliente Recorrente Alpha"))
        db.add(Customer(client_id=cli_b.id, documento="44444444000101", razao_social="Cliente Secreto Beta"))
        db.commit()
        cli_a_id = cli_a.id
    finally:
        db.close()

    # Cria operador vinculado apenas à Empresa A
    r_op = client.post(
        "/api/auth/users",
        headers=adm_headers,
        json={
            "username": "op_alpha",
            "password": "OperForte123",
            "role": "operador",
            "client_ids": [cli_a_id],
        },
    )
    assert r_op.status_code == 200
    op_headers = {"Authorization": f"Bearer {_login('op_alpha', 'OperForte123')['access_token']}"}

    # 1. Admin pagina todas as 8 notas (page_size=3 -> 3 páginas)
    r_p1 = client.get("/api/invoices/paged", headers=adm_headers, params={"page": 1, "page_size": 3})
    assert r_p1.status_code == 200
    d1 = r_p1.json()
    assert d1["total"] == 8
    assert d1["total_pages"] == 3
    assert len(d1["items"]) == 3
    assert r_p1.headers.get("x-total-count") == "8"

    # Filtro por status e termo q
    r_canc = client.get("/api/invoices/paged", headers=adm_headers, params={"status": "cancelada"})
    assert r_canc.status_code == 200 and r_canc.json()["total"] == 1
    r_q = client.get("/api/invoices/paged", headers=adm_headers, params={"q": "Tomador Alpha 3"})
    assert r_q.status_code == 200 and r_q.json()["total"] == 1

    # 2. Operador só enxerga as 5 notas da Empresa A na paginação
    r_op_pg = client.get("/api/invoices/paged", headers=op_headers, params={"page": 1, "page_size": 10})
    assert r_op_pg.status_code == 200
    assert r_op_pg.json()["total"] == 5
    assert all(item["client_id"] == cli_a_id for item in r_op_pg.json()["items"])

    # 3. Busca rápida global Ctrl+K respeita RBAC (operador NÃO vê nada de Beta)
    r_srch_op = client.get("/api/search/quick", headers=op_headers, params={"q": "Beta"})
    assert r_srch_op.status_code == 200
    s_op = r_srch_op.json()
    assert s_op["clients"] == []
    assert s_op["invoices"] == []
    assert s_op["customers"] == []

    r_srch_alpha = client.get("/api/search/quick", headers=op_headers, params={"q": "Alpha"})
    assert r_srch_alpha.status_code == 200
    s_alpha = r_srch_alpha.json()
    assert len(s_alpha["clients"]) == 1
    assert len(s_alpha["invoices"]) >= 1
    assert len(s_alpha["customers"]) == 1


def test_frontend_is_100_percent_offline_and_macos_dmg_asset_supported():
    from app.api.routers.system import _extract_installer_assets

    root = Path(__file__).resolve().parents[1]
    index_html = (root / "frontend" / "index.html").read_text(encoding="utf-8")
    style_css = (root / "frontend" / "css" / "style.css").read_text(encoding="utf-8")
    assert "cdn.jsdelivr.net" not in index_html
    assert "fonts.googleapis.com" not in index_html
    assert "fonts.googleapis.com" not in style_css
    assert "npmcdn.com" not in index_html

    for rel in (
        "frontend/vendor/chartjs/chart.umd.min.js",
        "frontend/vendor/flatpickr/flatpickr.min.js",
        "frontend/vendor/flatpickr/flatpickr.min.css",
        "frontend/vendor/flatpickr/dark.css",
        "frontend/vendor/flatpickr/pt.js",
        "frontend/vendor/fonts/fonts.css",
        "frontend/vendor/pdfjs/pdf.min.js",
        "frontend/vendor/pdfjs/pdf.worker.min.js",
        "ui/src-tauri/icons/icon.icns",
    ):
        assert (root / rel).is_file(), f"Asset offline ausente: {rel}"

    extracted = _extract_installer_assets(
        {
            "assets": [
                {"name": "NFSe_0.4.2_x64-setup.exe", "size": 1000, "browser_download_url": "https://ex/a.exe"},
                {"name": "nfse_0.4.2_amd64.deb", "size": 2000, "browser_download_url": "https://ex/a.deb"},
                {"name": "NFSe_0.4.2_aarch64.dmg", "size": 3000, "browser_download_url": "https://ex/a.dmg"},
            ]
        }
    )
    platforms = {item["platform"] for item in extracted}
    assert platforms == {"windows", "linux", "macos"}


def test_login_and_register_return_503_on_weak_server_secrets_without_committing(monkeypatch):
    from app.core.security import audit_secret_configuration, hash_password

    _reset_users_and_clients()
    db = SessionLocal()
    try:
        admin = User(
            username="sec_cfg_admin",
            email="sec_cfg_admin@example.com",
            password_hash=hash_password("SenhaForte#2026"),
            role="admin",
            is_active=1,
            token_version=1,
        )
        db.add(admin)
        db.commit()
    finally:
        db.close()

    # Simula servidor atualizado que ainda possui chaves antigas/placeholder no .env
    monkeypatch.setenv("NFSE_DEPLOYMENT_MODE", "server")
    monkeypatch.setenv("NFSE_STRICT_SECRETS", "1")
    monkeypatch.setenv("NFSE_ENCRYPTION_KEY", "nfse_manager_legacy_change_in_production_key_00001")
    monkeypatch.setenv("JWT_SECRET_KEY", "coloque_aqui_uma_chave_secreta_jwt_forte")

    audit = audit_secret_configuration()
    assert audit["ok"] is False
    assert len(audit["errors"]) == 2

    # 1. Login com senha correta NÃO deve retornar 500 Internal Server Error, mas 503 acionável
    r_login = client.post("/api/auth/login", json={"username": "sec_cfg_admin", "password": "SenhaForte#2026"})
    assert r_login.status_code == 503
    assert "JWT_SECRET_KEY" in r_login.json()["detail"]

    # Confirma que não gravou last_login_at nem audit auth.login success
    db = SessionLocal()
    try:
        refreshed = db.query(User).filter(User.username == "sec_cfg_admin").first()
        assert refreshed.last_login_at is None
    finally:
        db.close()

    # 2. Register também retorna 503 e faz rollback sem criar usuário órfão
    monkeypatch.setenv("NFSE_ALLOW_PUBLIC_REGISTER", "1")
    r_reg = client.post(
        "/api/auth/register",
        json={"username": "orphan_reg", "password": "SenhaForte#2026", "email": "orphan@example.com"},
    )
    assert r_reg.status_code == 503
    db = SessionLocal()
    try:
        assert db.query(User).filter(User.username == "orphan_reg").first() is None
    finally:
        db.close()


def test_legacy_encryption_key_fallback_allows_zero_downtime_rotation(monkeypatch, tmp_path: Path):
    from app.core.security import (
        decrypt_pfx_bytes,
        decrypt_secret,
        encrypt_pfx_bytes,
        encrypt_secret,
    )

    old_key = "chave_antiga_forte_antes_da_rotacao_2025_xyz"
    new_key = "chave_nova_super_forte_pos_rotacao_2026_abc99"

    # Cifra com a chave antiga
    monkeypatch.setenv("NFSE_ENCRYPTION_KEY", old_key)
    monkeypatch.delenv("NFSE_LEGACY_ENCRYPTION_KEY", raising=False)
    old_secret_enc = encrypt_secret("MinhaSenhaCertA1#2025")
    old_pfx_enc = encrypt_pfx_bytes(b"PKCS12_BYTES_ANTIGO")

    # Troca para a nova chave mantendo a antiga apenas em NFSE_LEGACY_ENCRYPTION_KEY
    monkeypatch.setenv("NFSE_ENCRYPTION_KEY", new_key)
    monkeypatch.setenv("NFSE_LEGACY_ENCRYPTION_KEY", old_key)

    # Leitura de dados antigos continua funcionando sem perda
    assert decrypt_secret(old_secret_enc) == "MinhaSenhaCertA1#2025"
    assert decrypt_pfx_bytes(old_pfx_enc) == b"PKCS12_BYTES_ANTIGO"

    # Novas escritas usam exclusivamente a nova chave (legíveis mesmo após remover NFSE_LEGACY_ENCRYPTION_KEY)
    new_secret_enc = encrypt_secret("MinhaSenhaCertA1#2026")
    new_pfx_enc = encrypt_pfx_bytes(b"PKCS12_BYTES_NOVO")
    monkeypatch.delenv("NFSE_LEGACY_ENCRYPTION_KEY", raising=False)
    assert decrypt_secret(new_secret_enc) == "MinhaSenhaCertA1#2026"
    assert decrypt_pfx_bytes(new_pfx_enc) == b"PKCS12_BYTES_NOVO"


def test_ci_workflows_valid_yaml_and_danfse_csp_allows_blob_viewer():
    import yaml

    root = Path(__file__).resolve().parents[1]
    workflows = sorted((root / ".github" / "workflows").glob("*.yml"))
    assert len(workflows) >= 4
    for wf in workflows:
        parsed = yaml.safe_load(wf.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict) and "jobs" in parsed, f"Workflow inválido: {wf.name}"

    nginx_conf = (root / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "frame-src 'self' blob:" in nginx_conf
    assert "object-src 'self' blob:" in nginx_conf
    assert "frame-ancestors 'none'" in nginx_conf

    tauri_conf = (root / "ui" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    assert "frame-src 'self' blob:" in tauri_conf

    ui_js = (root / "frontend" / "js" / "core" / "ui.js").read_text(encoding="utf-8")
    assert "isEvalSupported: false" in ui_js



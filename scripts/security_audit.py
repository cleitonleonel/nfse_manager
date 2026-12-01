#!/usr/bin/env python3
"""Auditor Estático Defensivo (AppSec) do NFSe Manager Pro.

Verifica automaticamente controles críticos de segurança sobre o repositório local:
1. Rotas FastAPI sem autenticação JWT fora da allowlist pública estrita.
2. Proteção de campos sensíveis com EncryptedString e ausência de vazamento em schemas Response.
3. Higiene Git (nenhum .env, .pfx, .key, .pem ou .db versionado).
4. Configurações de CORS, headers HTTP (Nginx/FastAPI), XML/XXE, subprocess/eval e chaves padrão.
5. Hardening do Tauri (allowlist) e Docker Compose (exposição de portas/senhas).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PUBLIC_ROUTE_ALLOWLIST = {
    ("GET", "/api/health"),
    ("GET", "/api/auth/status"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/logout"),
}

SENSITIVE_FIELD_NAMES = {
    "password",
    "password_hash",
    "cert_password",
    "smtp_password",
    "secret_value",
    "private_key",
}

SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}


class Finding(Dict[str, Any]):
    pass


def add_finding(
    findings: List[Finding],
    *,
    code: str,
    severity: str,
    category: str,
    location: str,
    title: str,
    recommendation: str,
) -> None:
    findings.append(
        Finding(
            code=code,
            severity=severity,
            category=category,
            location=location,
            title=title,
            recommendation=recommendation,
        )
    )


def audit_git_tracked_secrets(findings: List[Finding]) -> None:
    proc = subprocess.run(
        ["git", "-C", str(PROJECT_ROOT), "ls-files"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return
    forbidden_re = re.compile(r"(^|/)\.env($|\.)|\.(pfx|p12|pem|key|db|sqlite3?)$", re.IGNORECASE)
    for rel in proc.stdout.splitlines():
        rel_clean = rel.strip()
        if not rel_clean or rel_clean.endswith(".env.example"):
            continue
        if forbidden_re.search(rel_clean):
            add_finding(
                findings,
                code="SEC-GIT-01",
                severity="CRITICAL",
                category="Secrets & Git Hygiene",
                location=rel_clean,
                title=f"Arquivo sensível rastreado no Git: {rel_clean}",
                recommendation="Remover do índice Git (`git rm --cached`), rotacionar segredos e garantir no .gitignore.",
            )


def audit_fastapi_routes(findings: List[Finding]) -> None:
    # Usa SQLite em memória temporário apenas se DATABASE_URL não estiver definida para não tocar no banco real
    os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
    os.environ.setdefault("NFSE_SCHEDULER_MODE", "disabled")
    try:
        from app.main import app  # type: ignore
    except Exception as exc:
        add_finding(
            findings,
            code="SEC-BOOT-01",
            severity="MEDIUM",
            category="FastAPI Introspection",
            location="backend/app/main.py",
            title=f"Não foi possível inspecionar rotas FastAPI: {exc}",
            recommendation="Execute o auditor com `PYTHONPATH=backend poetry run python ...`.",
        )
        return

    def _collect_dep_names(dependant) -> set[str]:
        names: set[str] = set()
        if getattr(dependant, "call", None) is not None:
            names.add(getattr(dependant.call, "__name__", ""))
        for sub in getattr(dependant, "dependencies", []) or []:
            names.update(_collect_dep_names(sub))
        return names

    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        methods = [m for m in (getattr(route, "methods", None) or []) if m not in {"HEAD", "OPTIONS"}]
        dependant = getattr(route, "dependant", None)
        dep_names = _collect_dep_names(dependant) if dependant else set()
        has_auth = bool(dep_names & {"get_current_user", "require_admin_user", "oauth2_scheme"})
        for method in methods:
            if (method, path) in PUBLIC_ROUTE_ALLOWLIST:
                continue
            if not has_auth:
                add_finding(
                    findings,
                    code="SEC-AUTH-01",
                    severity="CRITICAL",
                    category="Broken Access Control",
                    location=f"{method} {path}",
                    title=f"Endpoint de API sem dependência de autenticação JWT: {method} {path}",
                    recommendation="Adicionar `Depends(get_current_user)` ou `Depends(require_admin_user)` no router ou rota.",
                )


def audit_orm_and_schemas(findings: List[Finding]) -> None:
    try:
        from app import models, schemas  # type: ignore
        from pydantic import BaseModel
    except Exception:
        return

    # 1. Conferir que colunas sensíveis no ORM usam EncryptedString
    for cls_name in ("Client", "SystemSetting"):
        model_cls = getattr(models, cls_name, None)
        if model_cls is None:
            continue
        for col in model_cls.__table__.columns:
            if col.name in {"password", "cert_password", "smtp_password", "secret_value"}:
                if not isinstance(col.type, models.EncryptedString):
                    add_finding(
                        findings,
                        code="SEC-ENC-01",
                        severity="CRITICAL",
                        category="Cryptographic Failures",
                        location=f"backend/app/models.py:{cls_name}.{col.name}",
                        title=f"Coluna sensível `{cls_name}.{col.name}` não usa `EncryptedString`",
                        recommendation="Migrar coluna para `Column(EncryptedString, nullable=True)`.",
                    )

    # 2. Conferir que nenhum schema *Response expõe campos de senha/segredo
    for attr_name in dir(schemas):
        if not attr_name.endswith("Response"):
            continue
        obj = getattr(schemas, attr_name, None)
        if isinstance(obj, type) and issubclass(obj, BaseModel):
            leaked = SENSITIVE_FIELD_NAMES & set(obj.model_fields.keys())
            if leaked:
                add_finding(
                    findings,
                    code="SEC-LEAK-01",
                    severity="CRITICAL",
                    category="Sensitive Data Exposure",
                    location=f"backend/app/schemas.py:{attr_name}",
                    title=f"Schema de resposta `{attr_name}` expõe campo(s) sensível(is): {sorted(leaked)}",
                    recommendation="Remover campos de senha/segredo do schema de saída e expor apenas booleanos (ex.: `has_password`).",
                )


def audit_static_patterns(findings: List[Finding]) -> None:
    # 1. CORS aberto em main.py
    main_py = BACKEND_DIR / "app" / "main.py"
    if main_py.exists():
        txt = main_py.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'allow_origins\s*=\s*\[\s*["\']\*["\']\s*\]', txt):
            add_finding(
                findings,
                code="SEC-CORS-01",
                severity="HIGH",
                category="Security Misconfiguration",
                location="backend/app/main.py",
                title="CORS configurado com wildcard `allow_origins=['*']` hardcoded",
                recommendation="Tornar `NFSE_CORS_ORIGINS` configurável por ambiente e evitar `*` irrestrito em produção.",
            )

    # 2. Default secrets / hardcoded fallback keys em security.py
    sec_py = BACKEND_DIR / "app" / "core" / "security.py"
    if sec_py.exists():
        txt = sec_py.read_text(encoding="utf-8", errors="ignore")
        for fn_name in ("_get_fernet_key", "_get_jwt_secret"):
            m_fn = re.search(rf"def {fn_name}\(.*?(?=\ndef |\Z)", txt, re.DOTALL)
            if m_fn and re.search(r'\bor\s+["\'][^"\']{8,}["\']', m_fn.group(0)):
                add_finding(
                    findings,
                    code="SEC-KEY-01",
                    severity="CRITICAL",
                    category="Cryptographic Failures",
                    location=f"backend/app/core/security.py:{fn_name}",
                    title=f"Função `{fn_name}` possui fallback estático conhecido no código-fonte",
                    recommendation="Em modo servidor/produção, exigir `NFSE_ENCRYPTION_KEY` e `JWT_SECRET_KEY` fortes e únicos (fail-closed); no modo Desktop/local, gerar e persistir segredo aleatório exclusivo da instalação em `<data_dir>/.secret_keys.json` (0600).",
                )

    # 2b. Auto-cadastro público habilitado por padrão
    cfg_py = BACKEND_DIR / "app" / "core" / "config.py"
    if cfg_py.exists():
        txt = cfg_py.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'os\.getenv\(["\']NFSE_ALLOW_PUBLIC_REGISTER["\']\)\s*or\s*["\']1["\']', txt):
            add_finding(
                findings,
                code="SEC-REG-01",
                severity="HIGH",
                category="Broken Access Control",
                location="backend/app/core/config.py",
                title="`NFSE_ALLOW_PUBLIC_REGISTER` habilitado por padrão (`1`)",
                recommendation="Alterar o padrão para `0` após a criação do primeiro admin (opt-in explícito para auto-cadastro público).",
            )

    # 2c. Admin bypass de validação de caminho em downloads.py
    dl_py = BACKEND_DIR / "app" / "api" / "routers" / "downloads.py"
    if dl_py.exists():
        txt = dl_py.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"if\s+not\s+is_admin_user\([^)]+\)\s+and\s+not\s+_is_path_allowed_for_download", txt):
            add_finding(
                findings,
                code="SEC-PATH-01",
                severity="HIGH",
                category="Path Traversal / Arbitrary File Access",
                location="backend/app/api/routers/downloads.py",
                title="Validação `_is_path_allowed_for_download` ignorada para administradores em `/api/download/batch` ou conversores",
                recommendation="Aplicar `_is_path_allowed_for_download` e confinamento em `downloads_dir` para todos os perfis (inclusive `admin`), bloqueando acesso a `.env`, `.pfx` e arquivos do SO.",
            )

    # 2d. Zip Slip em _stage_from_zip (system.py)
    sys_py = BACKEND_DIR / "app" / "api" / "routers" / "system.py"
    if sys_py.exists():
        txt = sys_py.read_text(encoding="utf-8", errors="ignore")
        m_stage = re.search(r"def _stage_from_zip\(.*?(?=\ndef |\Z)", txt, re.DOTALL)
        if m_stage and "is_relative_to" not in m_stage.group(0):
            add_finding(
                findings,
                code="SEC-ZIP-01",
                severity="HIGH",
                category="Zip Slip / Arbitrary File Write",
                location="backend/app/api/routers/system.py",
                title="`_stage_from_zip` extrai membros ZIP sem validar `is_relative_to(staging_dir)` e symlinks",
                recommendation="Validar `target.resolve().is_relative_to(staging_dir.resolve())` e rejeitar `..`, caminhos absolutos e symlinks.",
            )

    # 2e. Upload de certificado sem limite de tamanho/extensão
    cli_py = BACKEND_DIR / "app" / "api" / "routers" / "clients.py"
    if cli_py.exists():
        txt = cli_py.read_text(encoding="utf-8", errors="ignore")
        if "cert_file.file.read()" in txt:
            add_finding(
                findings,
                code="SEC-UPLOAD-01",
                severity="MEDIUM",
                category="Unrestricted File Upload",
                location="backend/app/api/routers/clients.py",
                title="Upload de certificado (`salvar_arquivo_certificado`) lê arquivo inteiro sem limite de tamanho, validação `.pfx/.p12` ou `chmod 0600`",
                recommendation="Limitar leitura (ex.: 5 MB), exigir extensão `.pfx`/`.p12` e aplicar `os.chmod(cert_file_path, 0o600)` e `0o700` no diretório.",
            )

    # 3. Rate limiting em /api/auth/login
    auth_py = BACKEND_DIR / "app" / "api" / "routers" / "auth.py"
    if auth_py.exists():
        txt = auth_py.read_text(encoding="utf-8", errors="ignore")
        if "rate" not in txt.lower() and "429" not in txt:
            add_finding(
                findings,
                code="SEC-BRUTE-01",
                severity="HIGH",
                category="Identification & Authentication Failures",
                location="backend/app/api/routers/auth.py",
                title="Endpoints de login/registro sem proteção de rate-limiting (HTTP 429)",
                recommendation="Implementar rate-limiting por IP/usuário em `/api/auth/login` e `/api/auth/register` com janela deslizante e bloqueio temporário.",
            )

    # 4. XML parsing sem proteção XXE + subprocess shell=True / eval em backend/
    for py_file in sorted(BACKEND_DIR.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        rel = py_file.relative_to(PROJECT_ROOT).as_posix()
        txt = py_file.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"subprocess\.\w+\([^)]*shell\s*=\s*True", txt):
            add_finding(
                findings,
                code="SEC-CMD-01",
                severity="HIGH",
                category="Injection",
                location=rel,
                title=f"Uso de `subprocess` com `shell=True` em {rel}",
                recommendation="Passar argumentos como lista de strings com `shell=False`.",
            )
        if re.search(r"\b(?:xml\.etree\.ElementTree|ET)\.fromstring\(", txt) and "defusedxml" not in txt:
            add_finding(
                findings,
                code="SEC-XXE-01",
                severity="MEDIUM",
                category="XML External Entity (XXE)",
                location=rel,
                title=f"Parsing XML via stdlib `ElementTree` sem `defusedxml` em {rel}",
                recommendation="Usar `lxml.etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)` ou `defusedxml`.",
            )
        if re.search(r"etree\.XMLParser\((?![^)]*resolve_entities\s*=\s*False)", txt):
            add_finding(
                findings,
                code="SEC-XXE-02",
                severity="MEDIUM",
                category="XML External Entity (XXE)",
                location=rel,
                title=f"`lxml.etree.XMLParser` sem `resolve_entities=False` explícito em {rel}",
                recommendation="Definir explicitamente `resolve_entities=False, no_network=True, dtd_validation=False`.",
            )

    # 5. Nginx security headers
    for nginx_file in sorted(PROJECT_ROOT.rglob("nginx*.conf")):
        rel = nginx_file.relative_to(PROJECT_ROOT).as_posix()
        txt = nginx_file.read_text(encoding="utf-8", errors="ignore")
        missing = [
            h
            for h in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy")
            if h.lower() not in txt.lower()
        ]
        if missing:
            add_finding(
                findings,
                code="SEC-HDR-01",
                severity="MEDIUM",
                category="Security Misconfiguration",
                location=rel,
                title=f"Nginx sem cabeçalhos de segurança HTTP: {', '.join(missing)}",
                recommendation="Adicionar `server_tokens off;` e headers `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` e `Permissions-Policy`.",
            )

    # 6. Docker Compose expondo porta do Postgres ou backend em todas as interfaces sem bind explícito + Dockerfile root
    for dc_file in sorted(PROJECT_ROOT.rglob("docker-compose*.yml")):
        rel = dc_file.relative_to(PROJECT_ROOT).as_posix()
        txt = dc_file.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'["\']?(?:\$\{[^}]+\}|\d+):5432["\']?', txt) and not re.search(
            r"127\.0\.0\.1:(?:\$\{[^}]+\}|\d+):5432", txt
        ):
            add_finding(
                findings,
                code="SEC-DOCKER-01",
                severity="MEDIUM",
                category="Infrastructure Hardening",
                location=rel,
                title=f"Porta PostgreSQL (5432) publicada sem bind explícito em `127.0.0.1` em {rel}",
                recommendation="Em produção, restringir a `127.0.0.1:${POSTGRES_PORT:-5434}:5432` (ou remover `ports` usando apenas a rede interna Docker).",
            )
        if re.search(r"POSTGRES_PASSWORD:\s*\$\{POSTGRES_PASSWORD:-nfse_pass\}", txt):
            add_finding(
                findings,
                code="SEC-DOCKER-02",
                severity="MEDIUM",
                category="Default Credentials",
                location=rel,
                title=f"Senha padrão fraca (`nfse_pass`) no fallback de `POSTGRES_PASSWORD` em {rel}",
                recommendation="Exigir `POSTGRES_PASSWORD` forte via `.env` em produção (`${POSTGRES_PASSWORD:?Defina POSTGRES_PASSWORD}`).",
            )

    backend_df = BACKEND_DIR / "Dockerfile"
    if backend_df.exists():
        df_txt = backend_df.read_text(encoding="utf-8", errors="ignore")
        if not re.search(r"^\s*USER\s+\S+", df_txt, re.MULTILINE):
            add_finding(
                findings,
                code="SEC-DOCKER-03",
                severity="MEDIUM",
                category="Container Hardening",
                location="backend/Dockerfile",
                title="Container `backend` executa como usuário `root` (sem diretiva `USER`)",
                recommendation="Criar usuário não-privilegiado (`appuser`) no Dockerfile e ajustar permissões dos volumes.",
            )

    # 7. Tauri CSP e allowlist
    tauri_conf = PROJECT_ROOT / "ui" / "src-tauri" / "tauri.conf.json"
    if tauri_conf.exists():
        try:
            cfg = json.loads(tauri_conf.read_text(encoding="utf-8"))
            sec = (cfg.get("tauri") or {}).get("security") or {}
            if sec.get("csp") is None:
                add_finding(
                    findings,
                    code="SEC-TAURI-01",
                    severity="LOW",
                    category="Desktop Hardening",
                    location="ui/src-tauri/tauri.conf.json",
                    title="Política `tauri.security.csp` definida como `null`",
                    recommendation="Avaliar CSP compatível com URL local/central e `blob:`/`data:` para o WebView Tauri.",
                )
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Auditoria AppSec defensiva do NFSe Manager Pro")
    parser.add_argument("--json", action="store_true", help="Saída em JSON estruturado")
    parser.add_argument(
        "--fail-on",
        choices=["critical", "high", "medium", "low"],
        default=None,
        help="Retorna exit code 1 se houver achados >= severidade informada",
    )
    args = parser.parse_args()

    findings: List[Finding] = []
    audit_git_tracked_secrets(findings)
    audit_fastapi_routes(findings)
    audit_orm_and_schemas(findings)
    audit_static_patterns(findings)

    findings.sort(key=lambda f: SEVERITY_ORDER.get(f["severity"], 0), reverse=True)

    counts = {sev: sum(1 for f in findings if f["severity"] == sev) for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW")}

    if args.json:
        print(json.dumps({"counts": counts, "findings": findings}, ensure_ascii=False, indent=2))
    else:
        print("=== Auditoria Defensiva AppSec — NFSe Manager Pro ===")
        print(
            f"Resumo: CRITICAL={counts['CRITICAL']} | HIGH={counts['HIGH']} | "
            f"MEDIUM={counts['MEDIUM']} | LOW={counts['LOW']}"
        )
        if not findings:
            print("Nenhum achado detectado.")
        else:
            for idx, f in enumerate(findings, start=1):
                print(f"\n[{idx:02d}] [{f['severity']}] {f['code']} — {f['title']}")
                print(f"     Local: {f['location']} ({f['category']})")
                print(f"     Ação : {f['recommendation']}")

    if args.fail_on:
        threshold = SEVERITY_ORDER[args.fail_on.upper()]
        if any(SEVERITY_ORDER.get(f["severity"], 0) >= threshold for f in findings):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

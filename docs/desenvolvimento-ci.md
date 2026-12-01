# 🧪 Testes, Versionamento e CI/CD

Esta seção documenta os padrões de qualidade de código, a suíte de testes automatizados, o fluxo de versionamento semântico e os pipelines do **GitHub Actions**.

---

## 1. Suíte de Testes Automatizados (`tests/`)

Os testes utilizam **Pytest** e `fastapi.testclient.TestClient` / `httpx.ASGITransport` validados tanto em **SQLite limpo** quanto em **PostgreSQL 16** (**142 testes automatizados**):

```bash
poetry run pytest -v
```

### Cobertura dos Módulos de Teste

- **`tests/test_adn_emission_and_tax.py`**:
  - CRUD completo de clientes com campos fiscais ADN v1.01 e persistência de certificado `.pfx` em `backend/certificados/`.
  - Contagem, vigência (`data_competencia`) e busca nos catálogos fiscais (`CST`, `cClassTrib`, `cTribNac`, `cIndOp`, `Anexo VIII` e atividades do Simples Nacional `cAtivSN`).
  - Calculadora tributária nos cenários `2026`, `2027` e `2033+`, incluindo reduções de alíquota (`Saúde 60%`, `Prouni 60%/100%`, `Profissão Regulamentada 30%`, `Locação Imóvel 70%`) e cálculo dedicado `gTribSN` do Simples Nacional (`/api/tax/calculate-simples`).
  - Regras de validação IBS/CBS (`E0905`, `E0910`, `E0931`, `E0958`, `E0959`, `E0966`).
  - Geração de XML, assinatura `XML-DSig` (`infDPS` e `infPedReg`), validação contra schemas `XSD v1.01` e emissão/substituição/cancelamento ADN.
  - Filtro de combinações `NBS × cClassTrib × cIndOp`, persistência SMTP por cliente com preservação de senha e download sob demanda de XML/PDF no envio de e-mail.
- **`tests/test_versioning_and_updates.py`**:
  - Sincronia entre `pyproject.toml`, `app.version.VERSION` e `GET /api/system/version`.
  - Verificação de nova release (`GET /api/system/check-update`).
  - Extração em `release/staging/` e cópia transacional com preservação de `backend/certificados/` e `backend/downloads/`.
  - Validação do endpoint `/api/health`, dos arquivos `Dockerfile` / `docker-compose.yml` e dos scripts de CI/release.
- **`tests/test_xml_canonicalization_nt.py`**:
  - Determinismo de canonicalização `C14N 1.0`, verificação criptográfica de `DigestValue` / `SignatureValue` após assinatura `XML-DSig`, ausência de tags vazias, ordenação estrita de elementos XSD (`DPS_v1.01.xsd` e `pedRegEvento_v1.01.xsd`) e cenários multi-NT/competência (`2026`, saúde `200029`, `2027`, substituição `<subst>`, eventos `e101101`/`e105102`).
- **`tests/test_batch_import_and_competencia.py`**:
  - Emissão em lote (`/api/adn/dps/emitir-lote`) com isolamento de falhas por item e gravação de `data_competencia`.
  - Modelos e importação em massa CSV/XLSX de tomadores (inclusive CNPJ alfanumérico) e serviços (com enriquecimento automático via Anexo VIII).
  - Relatório mensal por competência (`/api/reports/competencia`) nos formatos JSON, CSV e XLSX separando notas ativas, canceladas/substituídas e pendentes na fila.
- **`tests/test_batch_emission_v2.py`**:
  - Módulo persistente `/api/batch-emission`: leitura CSV (`;` e `,`), XLSX com zeros à esquerda, validação em 3 níveis (estrutural, cadastral e fiscal/XSD), correção inline por linha (`PATCH`), processamento sequencial tolerante a rejeições (`REJECTED`), recuperação idempotente de `UNKNOWN` via `consultar_dps`, cancelamento de pendentes e exportação CSV/XLSX.
- **`tests/test_router_auth_guards.py`**, **`tests/test_user_client_isolation.py`** e **`tests/test_r1_r2_audit_security.py`**:
  - Proteção JWT obrigatória (`401`), isolamento multi-empresa (`user_clients`), proteção anti-IDOR, trilha de auditoria (`GET /api/audit-logs`), gestão de equipe, `NFSE_ALLOW_PUBLIC_REGISTER=0`, `/api/system/environment`, `NFSE_DISABLE_SELF_UPDATE=1` e proteção contra Path Traversal.
- **`tests/test_r3_emission_batch_ssot.py`**:
  - Fonte única de verdade (SSoT) entre emissão individual, lote legado e módulo persistente `/api/batch-emission`, além de feedback honesto em falhas de sincronização.
- **`tests/test_multiuser_wts_concurrency.py`**:
  - Diretórios portáveis (`NFSE_DATA_DIR`, `NFSE_CERTS_DIR`, `NFSE_DOWNLOADS_DIR`), reserva concorrente de `ultimo_numero_dps` em múltiplas threads sem colisão, persistência de tarefas em `background_tasks` (`TaskStore`) e lock distribuído do `SchedulerService` (`scheduler_locks` / `NFSE_SCHEDULER_MODE=disabled`).
- **`tests/test_lockfile_pynfse_sync.py`**:
  - Bloqueia drift entre o checkout local editável do `pynfse` (`emissor_nfse`) e o `resolved_reference` travado em `poetry.lock`, evitando quebras de boot em builds Docker/CI.
- **`tests/test_mcp_server.py`**:
  - Políticas de segurança do servidor MCP (`mcp_server/`), trava de loopback no `streamable-http`, proteção anti-bypass de produção na fila/cancelamento/substituição, autenticação JWT real com auto-refresh em `401`, RBAC/anti-IDOR e integração real de tools de consulta, catálogos, cálculos e `preview_dps`.
- **`tests/test_security_hardening.py`** & **`scripts/security_audit.py`**:
  - Testes defensivos AppSec: chaves *fail-closed* em modo servidor, arquivo local `.secret_keys.json` (`0600`), cifragem de `.pfx` em repouso (`NFSE_PFX_ENC_V1:`) + limpeza efêmera, rate-limit `429`, revogação JWT (`token_version`), sessão Web `HttpOnly` + anti-CSRF (`X-Requested-With`), fechamento de bypasses de caminho/Zip Slip/XXE/SSRF, paginação server-side (`/api/invoices/paged`), busca global `Ctrl+K` (`/api/search/quick`), integridade offline do frontend (`frontend/vendor/`) e suporte a assets macOS `.dmg`.
- **`tests/test_desktop_smtp_default.py`**, **`tests/test_m2_dashboard_pdf.py`**, **`tests/test_m3_email_templates_and_recurring_batches.py`** e **`tests/test_m4_backup_and_update_assets.py`**:
  - SMTP padrão local no app Desktop (`system_settings`), Dashboard YoY / Emissão vs. Competência / PDF, templates de e-mail + lotes recorrentes 1-clique e Backup/Restore ZIP com rotação e validação anti-Zip-Slip.

---

## 2. Linter e Qualidade de Código (Ruff)

O projeto utiliza o **Ruff** configurado no `pyproject.toml` (`src = ["backend", "mcp_server", "tests"]`, `line-length = 120`):

```bash
poetry run ruff check --no-cache backend mcp_server tests manage.py scripts
```

---

## 3. Versionamento Centralizado e Releases

A versão única do projeto fica em `pyproject.toml` (`[project] version = "X.Y.Z"`). O comando unificado `manage.py release` (que reutiliza `scripts/bump_version.py`) busca tags remotas antes de calcular o diff, atualiza todos os manifestos (`pyproject.toml`, `ui/package.json`, `ui/package-lock.json`, `ui/src-tauri/Cargo.toml`, `ui/src-tauri/tauri.conf.json`, `frontend/views/about.html`), gera `CHANGELOG.md` / `changelog.txt` e cria o commit sem incluir arquivos locais ignoráveis (`*.db`, `skills/`):

```bash
# Release completa de correção (patch, ex.: 0.2.2 -> 0.2.3) com commit e push
python manage.py release --notes "Resumo das melhorias" --push

# Release de funcionalidade (minor) ou versão explícita
python manage.py release minor --notes "Novos recursos" --push
python manage.py release 0.3.0 --push

# Apenas simular ou preparar localmente sem enviar ao GitHub
python manage.py release --dry-run
python manage.py release --no-commit
```

!!! tip "Autenticação interativa no push"
    Se o `git push` exigir autenticação interativa de credencial/SSH no terminal, rode `python manage.py release --notes "..."` sem `--push` e execute apenas `git push origin master` diretamente no seu terminal.

Para uso direto dos scripts subjacentes:

```bash
# Atualizar versão manualmente (explícita ou patch/minor/major) + changelog
poetry run python scripts/bump_version.py 0.2.0 --notes "Resumo dos destaques"
# ou apenas sincronizar a partir do pyproject.toml:
poetry run python scripts/sync_version.py

# Criar tag e release localmente (quando aplicável)
./scripts/release.sh
```

---

## 4. Pipelines GitHub Actions (`.github/workflows/`)

O repositório conta com quatro workflows automatizados:

### 4.1. Integração Contínua — CI (`.github/workflows/ci.yml`)
- Disparado automaticamente em todo `push` e `pull_request` nas branches `main`/`master` (ou manualmente via `workflow_dispatch`), com `permissions: contents: read` (**sem criar tags ou releases**).
- Instala dependências exatamente conforme `poetry.lock` (`poetry install --with dev,mcp --no-interaction`).
- Valida `ruff check`, auditoria estática AppSec (`PYTHONPATH=backend poetry run python scripts/security_audit.py --fail-on high`), sintaxe JS (`node --check` em `frontend/js/`), smoke test de boot do `app.main` com o `pynfse` travado no lockfile, suíte completa `pytest` em **SQLite limpo** e em **PostgreSQL 16** (`postgres:16-alpine`), e `mkdocs build --strict`.

### 4.2. Auto-Release (`.github/workflows/auto-release.yml`)
- Disparado automaticamente em `push` para `main`/`master`, `workflow_dispatch` ou ao mesclar Pull Request com a label `release`.
- Sobe um container de serviço `postgres:16-alpine`.
- Instala dependências com Poetry e executa `ruff check` + `pytest -v`.
- Lê a versão via `PYTHONPATH=backend poetry run python -c "from app.version import VERSION; print(VERSION)"`.
- Se a tag `vX.Y.Z` ainda não existir no remoto, cria a tag, publica a Release no GitHub com as notas extraídas do `CHANGELOG.md` e aciona o workflow `desktop-installers.yml` (repassando secrets via `secrets: inherit`).

### 4.3. Instaladores Desktop Multi-OS (`.github/workflows/desktop-installers.yml`)
- Disparado manualmente (`workflow_dispatch`) ou automaticamente ao enviar uma tag `v*`.
- Executa em matriz **`ubuntu-22.04`**, **`windows-latest`** e **`macos-latest`**.
- Empacota o sidecar Python via PyInstaller (`ui/build_sidecar.sh` / `ui/build_sidecar.ps1`), aplica Windows Code Signing quando os secrets `WINDOWS_CERT_PFX_B64`/`WINDOWS_CERT_PASSWORD` estão configurados, compila o app Tauri e publica `latest.json` (`linux-x86_64`, `windows-x86_64`, `darwin-aarch64`) quando o updater assinado (`minisign`) está ativo.
- Publica os artefatos e os anexa diretamente na GitHub Release:
  - **Linux**: `.deb` e `.AppImage`
  - **Windows**: `.msi` e `.exe` (NSIS)
  - **macOS**: `.dmg` e `.app.tar.gz`

### 4.4. Publicação no GitHub Pages (`.github/workflows/docs.yml`)
- Disparado automaticamente a cada `push` em `main` / `master` (ou manualmente via `workflow_dispatch`).
- Instala o `mkdocs-material` e executa `mkdocs build --strict`.
- Publica o site estático diretamente no **GitHub Pages** usando `actions/upload-pages-artifact` e `actions/deploy-pages`.

!!! info "Como ativar o GitHub Pages no repositório"
    No GitHub, acesse **Settings → Pages → Build and deployment** e selecione **Source: GitHub Actions**. Na próxima execução do workflow `Deploy Documentation to GitHub Pages`, o site estará publicado em `https://cleitonleonel.github.io/nfse_manager/`.

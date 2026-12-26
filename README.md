# 🚀 NFSe Manager Pro

<p align="center">
  <a href="https://github.com/cleitonleonel/nfse_manager">
    <img src="docs/assets/nfse_manager.png" alt="nfse_manager logo" width="140" height="140">
  </a>
</p>

<p align="center">
  <strong>Emissor, Cofre Fiscal, Tesouraria e Gestão Multi-CNPJ de NFS-e Nacional (Dual-Layout ADN v1.01/v1.02 + Portal MEI + Reforma Tributária IBS/CBS)</strong><br/>
  <i>Feito para contadores, escritórios contábeis e prestadores de serviço — gratuito, open-source, pronto para Desktop (Windows, Linux e macOS), Web/Docker e Agentes de IA (MCP).</i>
</p>

<p align="center">
  <a href="https://github.com/cleitonleonel/nfse_manager/releases/latest">
    <img src="https://img.shields.io/badge/Download-Windows%20(.exe%20%2F%20.msi)-2563eb?style=for-the-badge&logo=windows" alt="Download Windows">
  </a>
  <a href="https://github.com/cleitonleonel/nfse_manager/releases/latest">
    <img src="https://img.shields.io/badge/Download-Linux%20(.AppImage%20%2F%20.deb)-047857?style=for-the-badge&logo=linux&logoColor=white" alt="Download Linux">
  </a>
  <a href="https://github.com/cleitonleonel/nfse_manager/releases/latest">
    <img src="https://img.shields.io/badge/Download-macOS%20(.dmg)-111827?style=for-the-badge&logo=apple&logoColor=white" alt="Download macOS">
  </a>
  <a href="docs/assets/Manual-NFSe-Manager-Pro.pdf">
    <img src="https://img.shields.io/badge/Manual%20do%20Usu%C3%A1rio-(PDF)-ea580c?style=for-the-badge" alt="Manual do Usuário PDF">
  </a>
  <a href="https://nfse-manager.isolutionstech.com.br/">
    <img src="https://img.shields.io/badge/Demo%20Online-Testar%20Agora-7c3aed?style=for-the-badge" alt="Demo Online">
  </a>
</p>

<p align="center">
  ✅ <strong>Reforma Tributária RFB V0074 (Virada 07/12/2026 — 417 NBS)</strong> ·
  🔐 <strong>Certificado A1 (mTLS)</strong> ·
  📄 <strong>DANFSe PDF Embutido</strong> ·
  📦 <strong>Lotes Recorrentes em 1 Clique</strong> ·
  🤖 <strong>Servidor MCP Oficial (37 Tools)</strong>
</p>

---

## ⚡ Comece em 3 Passos (Escritório ou Uso Local)

1. **Baixe o Instalador Oficial** em [Releases do GitHub](https://github.com/cleitonleonel/nfse_manager/releases/latest) (`.exe`/`.msi` para Windows, `.AppImage`/`.deb` para Linux ou `.dmg` para macOS) — ou suba em servidor compartilhado com `docker compose up -d --build`.
2. **Cadastre sua Empresa + Certificado A1 (`.pfx`)** em **Clientes** (com consulta automática de CNPJ alfanumérico/CEP, SMTP personalizado e alertas preventivos de vencimento do A1).
3. **Emita, Sincronize e Feche o Mês**: emita DPS individual ou em **Lote Recorrente de 1 Clique**, acompanhe o **Dashboard (Emissão vs. Competência + Comparativo Anual YoY + Modo Privacidade)** e exporte a **Conferência Mensal em PDF, Excel ou CSV**.

---

## 📌 Sumário

1. [Sobre o Projeto](#-sobre-o-projeto)
2. [Principais Funcionalidades](#-principais-funcionalidades)
3. [Arquitetura e Stack Tecnológica](#-arquitetura-e-stack-tecnológica)
4. [Estrutura de Diretórios](#-estrutura-de-diretórios)
5. [Clonar e Configurar Variáveis de Ambiente](#-clonar-e-configurar-variáveis-de-ambiente)
6. [Como Executar (Docker, Local e Desktop)](#-como-executar)
7. [Referência da API e Exemplos Práticos](#-referência-da-api-e-exemplos-práticos)
8. [Modelo de Dados (PostgreSQL)](#-modelo-de-dados-postgresql)
9. [Testes, Qualidade e CI/CD](#-testes-qualidade-e-cicd)
10. [Documentação Técnica Detalhada](#-documentação-técnica-detalhada)

---

## 📖 Sobre o Projeto

O **NFSe Manager Pro** centraliza a operação fiscal de múltiplos clientes/CNPJs em uma única interface web ou desktop. Ele atua em duas frentes complementares através do pacote [`pynfse`](https://github.com/cleitonleonel/emissor_nfse):

1. **Modo MEI / Portal Nacional (Usuário e Senha — sem Certificado A1)**: emite individualmente (com ou sem tomador identificado), processa lotes, baixa XML/DANFSe automaticamente e **cancela NFS-e** diretamente pelo Portal Nacional em Produção (`ModalCancelamento` + `CancelarNFSe`), com alíquota ISS e retenções zeradas automaticamente e **Termômetro MEI (R$ 81k/ano)** no Dashboard.
2. **Modo ADN / Sefin Nacional v1.01 (Certificado Digital A1 `.pfx`) & Reforma Tributária (LC 214/2025 — NT 009 — Base RFB `V0074`)**: catálogos oficiais (`CST`, `cClassTrib`, `cTribNac`, `LC 116`, `Anexo VIII` com **seletor de vigência por ambiente Produção/Homologação** e aviso não-bloqueante *"Fora da tabela em uso"*), suporte a **CNPJ e chaves alfanuméricos**, motor tributário validado centavo-a-centavo contra a API RTC da RFB, assinatura `XML-DSig`, transmissão mTLS, Cofre ADN (NSU), cancelamento (`e101101`) e substituição (`e105102`).

> 📘 **Guia Passo a Passo:** veja como configurar e usar ambos os modos em **[Guia Prático: MEI (Portal Nacional) vs. ADN (Certificado A1)](docs/guia-emissao-mei-e-adn.md)**.
> 🌐 **Demonstração ao vivo:** teste o sistema online em [https://nfse-manager.isolutionstech.com.br/](https://nfse-manager.isolutionstech.com.br/).

### 🎬 Tour Visual & Telas do NFSe Manager Pro

<p align="center">
  <img src="docs/assets/screenshots/nfse-manager-tour.gif" alt="Tour visual animado do NFSe Manager Pro: Dashboard YoY, Emissor ADN v1.01, Lotes Recorrentes, Conferência e Diagnóstico LGPD" width="100%">
</p>

| Dashboard Analítico (Emissão vs. Competência + YoY) | Tema Claro & Modo Privacidade (Botão "Olho") |
| :---: | :---: |
| ![Dashboard Analítico Dark](docs/assets/screenshots/02-dashboard-dark.png) | ![Dashboard Tema Claro e Privacidade](docs/assets/screenshots/03-dashboard-light.png) |

| Emissor ADN v1.01 & Reforma Tributária (RFB `V0074`) | Modelos Salvos de Lote Recorrente (1 Clique) |
| :---: | :---: |
| ![Emissor ADN v1.01 e IBS/CBS](docs/assets/screenshots/05-emissao-adn-ibscbs.png) | ![Emissão em Lote Recorrente 1 Clique](docs/assets/screenshots/06-emissao-lotes-recorrentes.png) |

| Conferência Mensal por Competência (PDF/XLSX) & DANFSe | Catálogos RFB `V0074` & Backup 1-Clique |
| :---: | :---: |
| ![Notas Fiscais e Conferência Mensal](docs/assets/screenshots/04-notas-competencia.png) | ![Catálogos RFB V0074 e Backup 1-Clique](docs/assets/screenshots/08-sistema-catalogos-backup.png) |

<details>
<summary>📸 Ver mais telas (Login JWT e Gestão Multi-CNPJ com Alertas A1)</summary>

| Tela de Login & Acesso Seguro (JWT) | Gestão Multi-CNPJ (Certificado A1 & SMTP) |
| :---: | :---: |
| ![Tela de Login](docs/assets/screenshots/01-login.png) | ![Gestão Multi-CNPJ](docs/assets/screenshots/07-clientes.png) |

</details>

---

## ✨ Principais Funcionalidades

- **Gestão Multi-CNPJ de Clientes**:
  - Cadastro de credenciais do portal, upload validado (`.pfx`/`.p12`, até 5 MB) com **cifragem em repouso dos próprios arquivos `.pfx`** (`NFSE_PFX_ENC_V1:`, `chmod 0600`, decifragem em memória/RAM `/dev/shm`) e senhas cifradas via `AES/Fernet` (`EncryptedString`).
  - **Monitoramento e Alerta de Vencimento do Certificado A1 (`.pfx`)**: extração automática da data de expiração (`cert_valid_until`) e titular (`cert_subject`) no upload, banner de aviso no Dashboard quando faltar $\le 30$ dias e coluna visual de validade (`/api/clients/certificados/alertas`).
  - **Templates Personalizáveis de E-mail por Empresa**: assunto e corpo customizáveis com variáveis dinâmicas (`{{tomador}}`, `{{prestador}}`, `{{numero}}`, `{{valor}}`, `{{competencia}}`, `{{chave}}`) e proteção contra HTML/Header Injection e SSRF SMTP.
  - Configuração de parâmetros fiscais ADN v1.01 (Inscrição Municipal, código IBGE, regime tributário `normal | simples | mei`, regime de apuração SN, série e numeração de DPS, ambiente `homologacao | producao`).
- **Segurança AppSec, Sessão `HttpOnly`, Isolamento Multi-Empresa (`User ↔ Client`) e Modo WTS**:
  - Utilitário `python manage.py` com comandos `makemigrations`, `migrate`, `showmigrations`, `create_admin` (`createsuperuser`) e `release`.
  - **Autenticação Híbrida & Hardening:** sessão Web via **Cookie `HttpOnly; SameSite=Lax`** com defesa anti-CSRF (`X-Requested-With`) + `Authorization: Bearer` para Tauri/MCP, rate-limit HTTP `429`, política mínima de 8 caracteres, revogação imediata de sessões (`users.token_version` / `/api/auth/logout-all`), chaves *fail-closed* em modo servidor (e únicas `0600` no Desktop), `NFSE_ALLOW_PUBLIC_REGISTER=0` por padrão, CSP `'self'`, container não-root e auditor estático [`scripts/security_audit.py`](scripts/security_audit.py) no CI.
  - Tela dedicada de **Equipe** (`frontend/views/users.html`), **Ajuda & Suporte** (`frontend/views/help.html`), modal **Minha Conta**, painel de diagnóstico em **Sistema** (`/api/system/environment`) e conexão configurável com Servidor Central para uso simultâneo em **Windows Server + WTS**.
- **100% Offline, Busca Global (`Ctrl+K`), Paginação Server-Side e Visualizador DANFSe (`PDF.js`)**:
  - **Frontend 100% Offline:** `Chart.js`, `Flatpickr`, `PDF.js` e fontes (`Outfit`/`JetBrains Mono`) empacotados em `frontend/vendor/` sem nenhuma dependência de CDN externo.
  - **Command Palette (`Ctrl+K` / `/api/search/quick`):** busca instantânea por empresa, CNPJ, nº/chave da nota, tomador ou tela respeitando RBAC.
  - **Paginação Server-Side (`/api/invoices/paged`):** navegação paginada com busca por número/chave/tomador e filtro por status para escritórios com milhares de notas.
  - Sincronização assíncrona em background de notas `emitidas` e `recebidas` + **Cofre de Notas ADN (DistDFe / NSU via mTLS)** (`/api/adn/cofre/sincronizar`), download individual/lote (`.zip`), **Visualizador Embutido de DANFSe offline (`PDF.js` + zoom)** compatível com Linux WebKitGTK e **Espelhamento Local** (File System Access API).
- **Emissão de NFS-e (Individual, Planilha, Lotes Recorrentes, Locação de Imóveis & Estorno em Lote)**:
  - **Tomadores em Massa & Grupos (`/api/customers/groups`, `/api/customers/import/preview`, `/api/customers/export`)**: organize tomadores por grupos (com seleção rápida no Lote), valide planilhas CSV/XLSX em **prévia dry-run** antes de gravar e exporte com defesa anti-Formula Injection.
  - **Conferência de Numeração DPS (`/api/adn/dps/conferir`) & Estorno Fiscal em Lote (`/api/adn/nfse/cancelar-lote`)**: detecta lacunas na série, consulta o ADN para recuperar notas perdidas, recalibra o contador de DPS e permite estornar (`e101101`) múltiplas notas ou um lote inteiro com sincronização automática de status.
  - **Locação de Imóveis (`LC 214/2025` — `/api/tax/calculate-locacao` + XSD `<imovel>`)**: cálculo automático do **Redutor Social residencial (Art. 260)**, redução de 70% (`cClassTrib 200027` / `cIndOp 020101`), vencimento mensal ajustado para meses curtos e serialização do bloco oficial `<imovel>` (`cCIB`, `inscImobFisc` ou endereço) validado no `DPS_v1.01.xsd`.
  - **Modelos Salvos de Lote Recorrente (`/api/recurring-batches`)**: salve listas mensais de tomadores + serviço + valores customizados e reemita todo o mês em **1 clique** usando o motor SSoT `AdnService`.
  - **Importação por Planilha de Notas (`/api/batch-emission`)**: staging persistente (CSV/XLSX) com validação em 3 níveis (Estrutural, Cadastral e Fiscal/XSD v1.01), edição inline, consulta prévia de itens `UNKNOWN` (`consultar_dps`) e exportação.
  - **Cadastros Recorrentes (`/api/customers`, `/api/service-items`)**, consulta automática de CNPJ alfanumérico/CEP (`/api/lookup/*`), **Fila de Contingência Offline (`/api/adn/fila`)** + worker automático com lock distribuído, **Cancelamento (`e101101`)** e **Substituição (`e105102`)**.
- **Diagnóstico & Auditoria com Anonimização LGPD (`/api/audit-logs/export`, `/api/system/diagnostics/export`)**:
  - Exporte a Trilha de Auditoria em CSV/JSON ou baixe um **pacote ZIP de diagnóstico para suporte** com **mascaramento LGPD automático** de CPF, CNPJ, e-mails, telefones, IPs, nomes e redação de segredos/tokens (zero `.env`, chaves ou `.pfx`).
- **Motor Tributário da Reforma Tributária (NT 1.101 / LC 214/2025 / NT 2026.005 — Base RFB `V0074`)**:
  - **Cruzamento Anexo VIII × Calculadora RFB & Virada de `07/12/2026`**: catálogos oficiais atualizáveis com ambas as janelas de vigência (`2026-01-01..2026-12-06` e `2026-12-07+`) para os 417 códigos NBS alterados pela `V0074`, filtro por `data_competencia`, alertas preventivos `E0930`/`W0930`/`E0961` e atualização direta via `/api/catalogs/sync`.
  - Cálculo integrado de `ISSQN`, retenções federais (`PIS`, `COFINS`, `IRRF`, `CSLL`, `INSS`), `IBS/CBS` e grupo **`gTribSN`** do Simples Nacional (`/api/tax/calculate-simples`).
- **Dashboard Analítico Avançado & Relatório Mensal em PDF**:
  - Alternância **Emissão vs. Competência**, **Comparativo Anual (YoY)** nos KPIs e gráfico, **Botão "Olho" (Modo Privacidade)** persistido em `localStorage` para ocultar valores em reuniões/atendimento, e **Conferência Mensal por Competência** exportável em **PDF (`fpdf2`)**, **XLSX**, **CSV** e **JSON**.
- **Backup & Restauração 1-Clique + Auto-Update Seguro**:
  - **Backup/Restore 1-clique (Admin)** em ZIP portátil compatível entre SQLite e PostgreSQL 16 (dump lógico + certificados, sem `.env`, proteção anti-Zip-Slip e rotação dos últimos 5 backups).
  - **Tauri Desktop & Updater (Windows, Linux & macOS):** builds nativos `.exe`/`.msi`, `.deb`/`.AppImage` e `.dmg` no GitHub Actions, suporte condicional a **Windows Code Signing**, SMTP padrão local no app Desktop, Tauri Updater assinado (`minisign` + `latest.json`) e fallback amigável com links diretos dos instaladores da release.
- **Servidor MCP Oficial para Agentes de IA (`mcp_server/`)**:
  - Servidor Model Context Protocol via **`stdio`** ou **`streamable-http`** com **37 tools** (incluindo lotes recorrentes e vigência `V0074`), herdando 100% do RBAC/auditoria da API REST e com travas fiscais *fail-closed* para homologação e produção (veja [`docs/mcp.md`](docs/mcp.md)).

---

## 🏗️ Arquitetura e Stack Tecnológica

```mermaid
flowchart LR
    subgraph Client["Camada de Apresentação"]
        SPA["Frontend SPA (HTML/CSS/JS ES6)<br/>Nginx :3000 ou FastAPI Static"]
        Tauri["Desktop App (Tauri / Rust)"]
    end

    subgraph Backend["Camada de Aplicação (backend/app)"]
        API["FastAPI (:8000)<br/>app.main:app"]
        Routers["12 Routers REST<br/>(/api/*)"]
        AdnSvc["AdnService<br/>(pynfse.adn)"]
        PortalBot["ClienteNfseNacional<br/>(pynfse)"]
    end

    subgraph Infra["Persistência e Integrações Externas"]
        PG[("PostgreSQL 16<br/>(:5434 -> :5432)")]
        FS[("Storage Local<br/>backend/certificados<br/>backend/downloads")]
        ADN["ADN / Sefin Nacional<br/>(API mTLS v1.01)"]
        Portal["Portal Nacional NFS-e"]
    end

    Tauri --> SPA
    SPA -->|"HTTP / JSON"| API
    API --> Routers
    Routers --> PG
    Routers --> FS
    Routers --> AdnSvc
    Routers --> PortalBot
    AdnSvc -->|"mTLS + XML-DSig"| ADN
    PortalBot -->|"HTTPS / Sessão"| Portal
```

### Tecnologias Utilizadas

| Camada | Tecnologias |
| :--- | :--- |
| **Backend** | Python 3.12+, FastAPI, Uvicorn, SQLAlchemy 2.0, Pydantic v2, HTTPX, OpenPyXL |
| **Motor Fiscal / NFSe** | `pynfse` (`ClienteNfseNacional`, `pynfse.adn`, `DanfseGenerator`, `XsdValidator`, `DpsSigner`) |
| **Banco de Dados** | PostgreSQL 16 (`psycopg2-binary`) |
| **Frontend Web** | HTML5, CSS3 Modular, JavaScript Vanilla (ES6 Modules), Nginx 1.27 Alpine |
| **Desktop** | Tauri (Rust + WebView nativo + PyInstaller sidecar) |
| **Infra & Qualidade** | Docker, Docker Compose (multi-compose com `include`), Poetry, Pytest, Ruff, GitHub Actions |

---

## 🧱 Estrutura de Diretórios

```text
nfse_manager/
├── 🐘 database/                         # Container dedicado do banco PostgreSQL 16
│   ├── Dockerfile
│   └── docker-compose.yml
├── 📁 backend/                          # Diretório raiz do Backend
│   ├── Dockerfile                       # Imagem Docker da API FastAPI
│   ├── docker-compose.yml               # Compose dedicado do Backend
│   ├── 🔐 certificados/                 # Certificados digitais A1 (.pfx) enviados
│   ├── 📂 downloads/                    # XMLs, PDFs, lotes ZIP e artefatos ADN (dps, nfse, eventos)
│   └── 📦 app/                          # Pacote Python principal da aplicação (app)
│       ├── main.py                      # Entrypoint FastAPI, middlewares, healthcheck e static mount
│       ├── database.py                  # Engine SQLAlchemy (PostgreSQL) e dependência get_db()
│       ├── models.py                    # Tabelas SQLAlchemy (Client, Invoice, Customer, ServiceItem) e init_db()
│       ├── schemas.py                   # Schemas Pydantic de entrada e saída
│       ├── version.py                   # Leitura dinâmica da versão a partir do pyproject.toml
│       ├── core/
│       │   ├── config.py                # Carregamento de variáveis .env
│       │   ├── migrations.py            # Motor de migrações versionadas do banco
│       │   ├── security.py              # Criptografia simétrica em repouso (AES/Fernet) e JWT
│       │   └── spreadsheets.py          # Leitura/escrita unificada de CSV (;/,) e XLSX
│       ├── services/
│       │   ├── adn_service.py           # Orquestração fiscal ADN / Sefin Nacional v1.01, Fila e Cofre NSU
│       │   ├── batch_emission/          # Emissão em lote persistente (importer, validator, processor, exporters)
│       │   ├── email_service.py         # Envio de XML + DANFSe e suporte por e-mail (SMTP por cliente + fallback global)
│       │   ├── html_xml_service.py      # Conversão de HTML de impressão em XML SPED e PDF DANFSe
│       │   ├── lookup_service.py        # Consulta automática de CNPJ e CEP (BrasilAPI / ViaCEP / ReceitaWS)
│       │   ├── scheduler_service.py     # Worker de contingência com lock distribuído (PostgreSQL/SQLite)
│       │   └── support_service.py       # Encaminhamento de suporte/feedback via E-mail + Telegram Bot
│       └── api/
│           ├── deps.py                  # Factory de ClienteNfseNacional com caminhos portáveis
│           ├── permissions.py           # Controle de acesso RBAC/anti-IDOR (User ↔ Client e Invoice)
│           ├── state.py                 # TaskStore persistente (background_tasks + fallback em memória)
│           └── routers/                 # 12 routers modulares por domínio (protegidos via JWT/RBAC/Client)
│               ├── auth.py              # Login/Cadastro JWT, /me, troca de senha e gestão de operadores
│               ├── clients.py           # CRUD de clientes, SMTP (/smtp/padrao) e upload de certificado .pfx
│               ├── registry.py          # CRUD de Tomadores e Serviços Recorrentes + Lookup CNPJ/CEP
│               ├── invoices.py          # Sincronização (/api/sync), tasks e listagem de notas
│               ├── downloads.py         # Download individual, lote ZIP, geração de DANFSE e ensure_invoice_files
│               ├── analytics.py         # KPIs, série temporal, ranking e enriquecimento XML
│               ├── reports.py           # Exportação de relatórios (JSON, CSV, XLSX) e conferência por competência
│               ├── system.py            # Versão, auto-update, suporte e navegador de pastas
│               ├── catalogs.py          # Catálogos CST, cClassTrib, cTribNac, LC 116, Anexo VIII, cIndOp e combos NBS
│               ├── tax.py               # Cálculo e validação de regras IBS/CBS + ISSQN + Federais
│               ├── emission.py          # Emissão DPS, Fila de Contingência, E-mail, Cofre ADN, Cancelamento e Substituição
│               └── batch.py             # Módulo persistente de emissão em lote (/api/batch-emission)
├── 🎨 frontend/                         # Aplicação Web SPA (responsiva com container queries)
│   ├── Dockerfile                       # Imagem Nginx Alpine do frontend
│   ├── docker-compose.yml               # Compose dedicado do Frontend
│   ├── nginx.conf                       # Configuração Nginx (SPA + proxy reverso para /api)
│   ├── index.html                       # Layout base (login/cadastro, sidebar, topbar, modais e #task-toast)
│   ├── css/                             # Estilos modulares (variables, base, layout, components/*, pages/{dashboard,emission,auth,about})
│   ├── js/                              # Módulos ES6 (main.js, core/{api,router,state,ui,custom-select}, pages/{dashboard,clients,invoices,emission,batch,users,about})
│   └── views/                           # Views HTML carregadas dinamicamente (dashboard, clients, invoices, emission, users, help, about)
├── 🖥️ ui/                               # Shell Desktop Nativo (Tauri / Rust) + Suporte WTS
│   ├── dev.sh                           # Inicia servidor Python + janela Tauri em modo dev
│   ├── build_sidecar.sh / .ps1          # Empacota o backend como binário sidecar via PyInstaller (Linux/macOS/Windows)
│   ├── release.sh / .ps1                # Gera pacotes instaláveis (.deb, .AppImage, .dmg, .msi, .exe)
│   └── src-tauri/                       # Código Rust e configurações do Tauri
├── 📚 docs/                             # Documentação técnica e especificações (MkDocs Material)
│   ├── index.md
│   ├── arquitetura.md / banco-de-dados.md
│   ├── reforma-tributaria-adn.md / api-referencia.md
│   ├── arquitetura-e-uso.md             # Manual de arquitetura, banco, fluxos e contratos da API
│   └── assets/                          # Imagens e logotipos da documentação
├── 🧪 tests/                            # Suíte de testes automatizados (Pytest - 84 testes)
│   ├── conftest.py
│   ├── test_adn_emission_and_tax.py     # CRUD fiscal, catálogos, NBS combos, calculadora IBS/CBS, ADN, Fila e E-mail
│   ├── test_analytics_and_canceled_invoices.py
│   ├── test_batch_emission_v2.py        # Staging CSV/XLSX, validação em 3 níveis, UNKNOWN recovery e exclusão sincronizada
│   ├── test_batch_import_and_competencia.py
│   ├── test_client_deletion_and_certs.py
│   ├── test_full_coverage_nfse_manager.py
│   ├── test_html_to_xml_and_pdf.py
│   ├── test_manage_auth_worker_and_certs.py # CLI manage.py, JWT Auth/Cadastro, alertas A1, worker e CNPJ alfanumérico
│   ├── test_multiuser_wts_concurrency.py    # Storage configurável, concorrência DPS, TaskStore e locks do worker
│   ├── test_router_auth_guards.py           # Proteção JWT/RBAC, PATCH users, Path Traversal e Suporte E-mail+Telegram
│   ├── test_security_and_credentials_encryption.py
│   ├── test_user_client_isolation.py        # Isolamento User ↔ Client, anti-IDOR (403), auditoria Invoice, Equipe/Ajuda e guarda de disco
│   ├── test_versioning_and_updates.py   # Versão, healthcheck, update transacional, bump_version e CI
│   └── test_xml_canonicalization_nt.py  # Canonicalização C14N, XML-DSig e ordenação XSD NT 2026/2027
├── 🛠️ scripts/                          # Scripts de automação e manutenção
│   ├── bump_version.py                  # Atualiza versão em todos os manifestos e gera changelog.txt / CHANGELOG.md
│   ├── sync_version.py                  # Sincroniza a versão do pyproject.toml com Tauri/Node e about.html
│   └── release.sh                       # Criação automatizada de tags Git e GitHub Releases
├── 🐳 docker-compose.yml                # Compose raiz (usa `include` para unir database, backend e frontend)
├── ⚙️ .env.example                      # Modelo de variáveis de ambiente
├── 🧩 pyproject.toml                    # Dependências Poetry, configuração do Pytest e Ruff
├── 🐍 server.py                         # Entrypoint auxiliar compatível com o sidecar desktop
├── ▶️ run_web.sh                        # Script rápido para subir o servidor web localmente
└── 🚀 run_ui.sh                         # Script rápido para subir o app desktop Tauri
```

---

## ⚙️ Clonar e Configurar Variáveis de Ambiente

Clone o repositório e copie o arquivo [`.env.example`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/.env.example) para `.env` na raiz do projeto caso deseje customizar portas ou credenciais:

```bash
git clone https://github.com/cleitonleonel/nfse_manager.git
cd nfse_manager
cp .env.example .env
```

| Variável | Valor Padrão | Descrição |
| :--- | :--- | :--- |
| `POSTGRES_DB` | `nfse_db` | Nome do banco de dados PostgreSQL |
| `POSTGRES_USER` | `nfse_user` | Usuário do banco PostgreSQL |
| `POSTGRES_PASSWORD` | **Obrigatória** no Docker | Senha forte do banco PostgreSQL |
| `POSTGRES_HOST` | `localhost` (local) / `database` (Docker) | Host do servidor PostgreSQL |
| `POSTGRES_PORT` | `5434` (`127.0.0.1`) | Porta exposta em loopback pelo container PostgreSQL |
| `DATABASE_URL` | `postgresql+psycopg2://...` | URI de conexão SQLAlchemy (se apontar para `@database` fora do Docker, converte automaticamente para `@localhost`) |
| `DB_FALLBACK_SQLITE` | `1` (`true`) | Faz fallback automático para SQLite local (`backend/nfse.db`) quando executado fora do Docker e sem PostgreSQL ativo |
| `BACKEND_PORT` | `8000` (`127.0.0.1`) | Porta HTTP exposta em loopback pelo container do Backend |
| `FRONTEND_PORT` | `3000` | Porta HTTP exposta pelo container Nginx do Frontend |
| `NFSE_ENCRYPTION_KEY` | **Obrigatória** em modo `server` (gerada por instalação no Desktop/local) | Chave mestra (Fernet/AES) para criptografia em repouso de senhas e certificados `.pfx` (gere com `python manage.py generate-keys`) |
| `NFSE_LEGACY_ENCRYPTION_KEY` | Vazio | Chave anterior usada apenas para leitura durante rotação sem perda de dados (`python manage.py rotate-keys`) |
| `JWT_SECRET_KEY` | **Obrigatória** no Docker (separada da chave do banco) | Chave secreta para assinatura de tokens JWT (`HS256`) com revogação (`token_version`) |
| `NFSE_ENCRYPT_PFX_AT_REST` | `1` | Cifra arquivos `.pfx` no disco com envelope Fernet + `chmod 0600` e decifra apenas em memória/tmpfs |
| `NFSE_CORS_ORIGINS` | Origens locais + Tauri | Origens CORS permitidas (sem wildcard `*`) |
| `DEFAULT_SMTP_HOST` / `PORT` / `USER` / `PASSWORD` / `FROM` / `TLS` | Vazio (`587`, `TLS=1`) | Servidor SMTP padrão no `.env` (fallback quando o Prestador não tem SMTP próprio e envios de suporte) |
| `NFSE_DATA_DIR` / `NFSE_CERTS_DIR` / `NFSE_DOWNLOADS_DIR` / `NFSE_CATALOGS_DIR` | `backend/` | Diretórios compartilhados para `.pfx`, XMLs/PDFs e cache atualizado dos catálogos oficiais (compatível com rede/UNC no Windows Server) |
| `NFSE_ALLOW_PUBLIC_REGISTER` | `0` | Padrão seguro fechado após o 1º admin (`1` reabre auto-cadastro público) |
| `NFSE_ALLOW_OPERATOR_CREATE_CLIENT` | `0` em `server` (`1` local/desktop) | Define se operadores não-admin podem cadastrar novas empresas |
| `NFSE_SCHEDULER_MODE` | `auto` | Modo do worker de contingência (`auto`, `leader` ou `disabled`) |
| `NFSE_DISABLE_SELF_UPDATE` | `1` no Docker/sidecar (`0` local) | Bloqueia auto-atualização via GitHub pela interface em ambientes gerenciados / WTS |
| `SUPPORT_EMAIL_TO` / `SUPPORT_TELEGRAM_BOT_TOKEN` / `SUPPORT_TELEGRAM_CHAT_ID` | `cleiton.leonel@gmail.com` / vazio / `@cleitonLC` | Encaminhamento de mensagens de Suporte & Feedback via E-mail e Telegram |
| `AUTO_RETRY_FILA_ENABLED` | `1` (`true`) | Ativa o worker em background para reenvio automático da fila de contingência |
| `AUTO_RETRY_FILA_INTERVAL_SECONDS` | `300` (5 min) | Intervalo em segundos entre os ciclos do worker de contingência |
| `AUTO_RETRY_MAX_TENTATIVAS` | `10` | Limite máximo de tentativas automáticas por DPS na fila |

---

## 🛠️ CLI de Migrações e Administração (`manage.py`)

O projeto inclui um utilitário [`manage.py`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/manage.py) inspirado no Django para gerenciar migrações de banco de dados (`backend/migrations/versions/`) e criar superusuários:

```bash
# 1. Detectar alterações nos models SQLAlchemy e gerar nova migração numerada
poetry run python manage.py makemigrations

# 2. Consultar migrações aplicadas [X] e pendentes [ ]
poetry run python manage.py showmigrations

# 3. Aplicar migrações pendentes no banco de dados
poetry run python manage.py migrate

# 4. Criar ou atualizar um usuário administrador (interativo ou via flags)
poetry run python manage.py create_admin
# ou de forma não-interativa:
poetry run python manage.py create_admin --username admin --email admin@empresa.com.br --password MinhaSenhaForte

# 5. Gerar nova versão (patch por padrão), atualizar changelog, commitar e publicar release
poetry run python manage.py release --notes "Resumo das melhorias" --push
```

Quando estiver executando a aplicação via Docker Compose (`nfse_backend` ativo), os mesmos comandos podem ser rodados diretamente dentro do container:

```bash
docker compose exec backend python manage.py showmigrations
docker compose exec backend python manage.py migrate
docker compose exec backend python manage.py create_admin
# ou não-interativo:
docker compose exec backend python manage.py create_admin --username admin --email admin@empresa.com.br --password MinhaSenhaForte
```

---

## 🚀 Como Executar

### Opção 1: Com Docker e Docker Compose (Recomendado)

Cada camada (`database/`, `backend/` e `frontend/`) possui seu próprio `Dockerfile` e `docker-compose.yml`. O arquivo [`docker-compose.yml`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/docker-compose.yml) na raiz utiliza a diretiva `include` para subir todos os serviços integrados na rede `nfse_network`:

```bash
# Subir toda a stack (PostgreSQL + Backend FastAPI + Frontend Nginx)
docker compose up -d --build
```

Se desejar subir ou reiniciar **cada camada individualmente** usando seu próprio compose:

```bash
# 1. Subir apenas o banco de dados PostgreSQL
docker compose -f database/docker-compose.yml up -d --build

# 2. Subir apenas o Backend FastAPI
docker compose -f backend/docker-compose.yml up -d --build

# 3. Subir apenas o Frontend Nginx
docker compose -f frontend/docker-compose.yml up -d --build
```

Acessos após inicializar:
- **Frontend Web (Nginx)**: `http://localhost:3000`
- **Backend API & Frontend integrado**: `http://localhost:8000`
- **Documentação interativa Swagger UI**: `http://localhost:8000/docs`
- **ReDoc**: `http://localhost:8000/redoc`
- **PostgreSQL**: `localhost:5434`

---

### Opção 2: Execução Local com Poetry (Desenvolvimento)

1. Certifique-se de que o banco PostgreSQL está ativo (por exemplo, subindo apenas o compose do banco):
   ```bash
   docker compose -f database/docker-compose.yml up -d
   ```
2. Instale as dependências com o Poetry:
   ```bash
   poetry install --with dev
   ```
3. Inicie a aplicação web com o script [`run_web.sh`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/run_web.sh):
   ```bash
   ./run_web.sh
   ```
   Ou diretamente via Uvicorn:
   ```bash
   poetry run python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --reload
   ```

---

### Opção 3: Aplicativo Desktop Nativo (Tauri)

Para abrir o sistema como aplicativo desktop nativo:

```bash
./run_ui.sh
```

Para gerar o pacote instalável de distribuição (`.deb`, `.AppImage`, `.msi`, `.dmg`), consulte [`ui/README.md`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/ui/README.md) ou execute:

```bash
cd ui && ./release.sh
```

---

## 📡 Referência da API e Exemplos Práticos

### Padrão de Imports Internos (`backend/app`)

Dentro do backend e nos testes, utilize sempre o pacote `app` (com `PYTHONPATH=backend` ou `--app-dir backend`):

```python
from app.main import app
from app.database import get_db, SessionLocal
from app.models import Client, Invoice, init_db
from app.schemas import ClientResponse, SyncRequest, EmitirDpsRequest, TaxCalculationRequest
from app.api.deps import get_nfse_client
from app.api.state import tasks_status
from app.services.adn_service import AdnService
from app.version import VERSION
```

### 1. Clientes (`/api/clients`)

- `GET /api/clients` — Lista todos os clientes cadastrados.
- `POST /api/clients` — Cadastra um cliente (`multipart/form-data`, aceita certificado `.pfx` e parâmetros fiscais ADN).
- `PUT /api/clients/{client_id}` — Atualiza dados cadastrais, fiscais ou certificado do cliente.
- `DELETE /api/clients/{client_id}` — Remove um cliente.

```bash
curl -X POST "http://localhost:8000/api/clients" \
  -F "cnpj=19.495.981/0001-13" \
  -F "razao_social=Minha Empresa Ltda" \
  -F "username=19495981000113" \
  -F "password=senha_portal" \
  -F "inscricao_municipal=123456" \
  -F "codigo_municipio=3201308" \
  -F "uf=ES" \
  -F "regime_tributario=simples" \
  -F "serie_dps_padrao=900" \
  -F "ambiente_padrao=homologacao" \
  -F "cert_password=senha_pfx" \
  -F "cert_file=@meu_certificado.pfx"
```

### 2. Sincronização e Notas (`/api/sync`, `/api/invoices`, `/api/tasks`)

- `POST /api/sync` — Dispara sincronização em background com o portal nacional.
- `GET /api/tasks/{task_id}` — Consulta progresso (`0` a `100%`) e mensagem de uma tarefa em background.
- `GET /api/invoices` — Lista notas sincronizadas/emitidas com filtros (`client_id`, `tipo`, `data_inicio`, `data_fim`).

```bash
curl -X POST "http://localhost:8000/api/sync" \
  -H "Content-Type: application/json" \
  -d '{
    "client_id": 1,
    "data_inicio": "01/01/2026",
    "data_fim": "31/05/2026",
    "tipo": "emitidas"
  }'
```

### 3. Downloads, Conversão HTML→XML/PDF e Lotes (`/api/download`)

- `POST /api/download/sync-portal` — Baixa XMLs/PDFs pendentes do portal (ou gera o PDF DANFSE localmente a partir do XML/HTML).
- `GET /api/download/file?path=...` — Entrega um XML ou PDF específico (recuperando do portal ou convertendo de HTML caso ausente no disco).
- `POST /api/download/batch` — Empacota uma lista de arquivos em um `.zip` em `backend/downloads/temp/`.
- `POST /api/download/html-to-xml` — Converte o HTML da visualização de impressão do portal em XML padrão SPED (`<NFSe><infNFSe>...`).
- `POST /api/download/xml-to-pdf` — Gera o PDF oficial da DANFSe a partir do XML utilizando `DanfseGenerator`.

### 4. Catálogos Fiscais da Reforma Tributária (`/api/catalogs`)

- `GET /api/catalogs/cst?apenas_nfse=true` — Lista os 18 códigos CST do IBS/CBS.
- `GET /api/catalogs/cclasstrib?cst=200&apenas_anexo_viii=true&q=...` — Filtra os 173+ códigos `cClassTrib`.
- `GET /api/catalogs/cclasstrib/{codigo}` — Detalhes e percentuais de redução de um `cClassTrib` (ex.: `200029`).
- `GET /api/catalogs/servicos?item_lc116=01.01&q=sistemas` — Pesquisa os 338 códigos `cTribNac`.
- `GET /api/catalogs/servicos/{c_trib_nac}` — Detalhes de incidência de ISSQN e correlações do serviço.
- `GET /api/catalogs/lc116` — Lista subitens da LC 116/2003 e seus desdobramentos.
- `GET /api/catalogs/correlacoes` — Matriz oficial do Anexo VIII (`LC 116 x NBS x cIndOp x cClassTrib`).
- `GET /api/catalogs/nbs?q=...&apenas_anexo_viii=false` — Lista e pesquisa a tabela oficial completa com os 920 códigos NBS (incluindo Regra Geral fora do Anexo VIII).
- `GET /api/catalogs/nbs/{c_nbs}/combinacoes` — Opções compatíveis de `cClassTrib` e `cIndOp` por NBS (Anexo VIII ou Regra Geral).
- `GET /api/catalogs/indop` — Lista os 48+ indicadores de operação (`cIndOp`).
- `GET /api/catalogs/favoritos` — Presets rápidos de serviços frequentes.
- `GET /api/catalogs/status?check_remote=false` — Versão vigente (`versao_db`), totais e verificação opcional contra a RFB e `gov.br/nfse`.
- `POST /api/catalogs/sync` — Sincroniza os catálogos no cache compartilhado (`NFSE_CATALOGS_DIR`) direto das fontes oficiais (somente Admin).

### 5. Calculadora e Validador Tributário (`/api/tax`)

- `POST /api/tax/calculate` — Calcula `ISSQN`, retenções federais (`PIS`, `COFINS`, `IRRF`, `CSLL`, `INSS`) e `IBS/CBS` conforme o ano de competência (`2026`, `2027–2032`, `2033+`).
- `POST /api/tax/validate-ibscbs` — Valida regras de negócio da NT 1.101 (`E0905`, `E0910`, `E0931`, `E0958`, `E0959`, `E0966`, etc.).

```bash
curl -X POST "http://localhost:8000/api/tax/calculate" \
  -H "Content-Type: application/json" \
  -d '{
    "valor_servicos": 10000.00,
    "regime_prestador": "normal",
    "cClassTrib": "200029",
    "cIndOp": "030101",
    "cTribNac": "040101",
    "ano_competencia": 2026,
    "aliquota_iss": 2.0,
    "p_ibs_uf": 0.10,
    "p_ibs_mun": 0.00,
    "p_cbs": 0.90
  }'
```

### 6. Emissão, Fila de Contingência, E-mail, Cofre ADN, Cancelamento e Substituição (`/api/adn`)

- `POST /api/adn/dps/preview` — Gera o XML da DPS v1.01 com cálculo tributário integrado e valida contra `DPS_v1.01.xsd`.
- `POST /api/adn/dps/emitir` — Gera, valida XSD, assina com Certificado A1 (`infDPS`), gera o PDF DANFSE local e transmite via mTLS ao ADN (aceita `customer_id` e `service_item_id` para emissão em 1 clique e salva automaticamente na fila de contingência em caso de falha de rede).
- `POST /api/adn/dps/emitir-lote` — Gera, assina e transmite múltiplas DPS sequencialmente para uma lista de tomadores/serviços na mesma competência, consolidando autorizadas, fila de contingência e erros por item.
- `GET /api/adn/fila` — Lista notas pendentes na fila de contingência (`dps_gerada` ou `fila_contingencia`).
- `POST /api/adn/fila/reenviar` — Retransmite em lote (ou individualmente) as DPS pendentes na fila de contingência.
- `POST /api/adn/nfse/{invoice_id}/enviar-email` — Recupera/gera XML e PDF sob demanda (`ensure_invoice_files`) e envia por e-mail usando o SMTP do Prestador ou o fallback global do sistema (`DEFAULT_SMTP_*`) com `Reply-To` para o cliente (retorna HTTP `422` se nenhum anexo estiver disponível).
- `POST /api/adn/cofre/sincronizar` — Sincroniza notas emitidas e recebidas diretamente do Ambiente Nacional via Certificado A1 por NSU (`DistDFe`).
- `POST /api/adn/nfse/cancelar` — Gera evento `e101101` (`pedRegEvento`), valida XSD, assina (`infPedReg`) e transmite o cancelamento.
- `POST /api/adn/nfse/substituir` — Emite DPS substituta (`<subst>`) e gera o evento `e105102`, atualizando o status da nota original para `substituida`.
- `GET /api/adn/parametros-municipais/{cod_ibge}` — Consulta convênio e alíquotas municipais no ADN.

### 6.1. Cadastros Recorrentes e Consultas Automáticas (`/api/customers`, `/api/service-items`, `/api/lookup`)

- `GET /api/lookup/cnpj/{cnpj}` — Consulta razão social, regime tributário (`simples | mei | normal`), endereço e código IBGE de 7 dígitos.
- `GET /api/lookup/cep/{cep}` — Consulta logradouro, bairro, UF e código IBGE de 7 dígitos pelo CEP.
- `GET / POST / PUT / DELETE /api/customers` — CRUD de Tomadores Recorrentes (por cliente ou globais).
- `GET /api/customers/import/template?format=csv|xlsx` & `POST /api/customers/import` — Download de modelo e importação em lote de tomadores via CSV/Excel (preservando CNPJs alfanuméricos).
- `GET / POST / PUT / DELETE /api/service-items` — CRUD de Serviços Recorrentes (com preenchimento automático de `c_nbs`, `c_class_trib`, `cst_ibscbs` e `c_ind_op` pela matriz do Anexo VIII).
- `GET /api/service-items/import/template?format=csv|xlsx` & `POST /api/service-items/import` — Download de modelo e importação em lote de serviços via CSV/Excel com enriquecimento automático pelo Anexo VIII.
- `GET /api/batch-emission/template` & `POST /api/batch-emission/import` — Download de modelo (`csv`/`xlsx` com aba de instruções) e importação de planilha de notas em lote em staging persistente (`BatchImport` / `BatchImportItem`).
- `GET /api/batch-emission/{id}`, `POST .../validate`, `PATCH .../items/{item_id}`, `POST .../process`, `POST .../retry`, `POST .../cancel`, `GET .../export` — Ciclo completo de validação em 3 níveis, correção por linha, transmissão sequencial idempotente (com recuperação `UNKNOWN` via `consultar_dps`) e exportação CSV/XLSX.

### 7. Analytics, Relatórios e Sistema (`/api/analytics`, `/api/reports`, `/api/system`)

- `GET /api/analytics/stats` — Totais de notas, clientes, downloads pendentes e valores financeiros.
- `GET /api/analytics/chart?period=30d` — Série temporal de emissões e recebimentos.
- `GET /api/analytics/ranking?period=30d` — Top 5 clientes por volume emitido e recebido.
- `POST /api/analytics/enrich-xml` — Reprocessa XMLs locais para preencher valores e números faltantes.
- `GET /api/reports/export?format=json|csv|xlsx&period=30d` — Exporta relatório financeiro consolidado.
- `GET /api/reports/competencia?competencia=YYYY-MM&format=json|csv|xlsx` — Gera relatório mensal por competência separando ativas, canceladas/substituídas e fila de contingência.
- `GET /api/health` — Healthcheck da aplicação.
- `GET /api/system/version` — Retorna a versão atual definida no `pyproject.toml`.
- `GET /api/system/environment` — Diagnóstico do banco, modo servidor/local, diretórios compartilháveis e status do worker.
- `GET /api/system/check-update` — Verifica se há nova release publicada no GitHub.
- `POST /api/system/update/download` & `POST /api/system/update/apply` — Baixa e aplica atualização com backup transacional.
- `POST /api/support/message` — Encaminha mensagem de suporte/feedback via E-mail e Telegram.

---

## 🗄️ Modelo de Dados (PostgreSQL)

O schema é gerenciado via SQLAlchemy em [`backend/app/models.py`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/backend/app/models.py) e contém quatro tabelas principais:

- **`users` e `user_clients`**: operadores (`admin` | `operador`), vínculo multi-empresa (`user_id`, `client_id`, `access_level` `manager | operator`) com remoção em cascata e restrição de escopo por usuário.
- **`clients`**: armazena `id`, `cnpj` (único), `razao_social`, `username`, `password` (`EncryptedString`), `cert_path` (em `backend/certificados/`), `cert_password` (`EncryptedString`), `description`, `save_path`, `path_structure`, os campos fiscais de emissão ADN (`inscricao_municipal`, `codigo_municipio`, `uf`, `cep`, `logradouro`, `numero`, `complemento`, `bairro`, `telefone`, `email`, `regime_tributario`, `regime_apuracao_sn`, `regime_especial`, `serie_dps_padrao`, `ultimo_numero_dps`, `ambiente_padrao`, `ultimo_nsu_adn`) e as configurações de SMTP próprio (`smtp_host`, `smtp_port`, `smtp_user`, `smtp_password` criptografado, `smtp_from`, `smtp_tls`, `enviar_email_automatico`).
- **`invoices`**: armazena `id`, `client_id` (FK), `data_emissao`, `numero`, `chave` (única), `status` (`gerada`, `dps_gerada`, `fila_contingencia`, `cancelada`, `substituida`), `tipo` (`emitidas` / `recebidas`), `valor`, `xml_path`, `pdf_path`, `download_url_xml`, `download_url_pdf`, auditoria (`created_by_user_id`, `created_by_username`, `ambiente`), metadados ADN/IBS/CBS (`id_dps`, `serie_dps`, `numero_dps`, `chave_substituida`, `chave_substituta`, `motivo_cancelamento`, `data_cancelamento`, `xml_dps_path`, `xml_evento_path`, `valor_iss`, `valor_ibs`, `valor_cbs`, `valor_liquido`, `c_trib_nac`, `c_nbs`, `c_class_trib`, `cst_ibscbs`) e dados de tomador/fila (`tomador_documento`, `tomador_nome`, `tomador_email`, `tentativas_envio`, `ultimo_erro_envio`, `payload_dps_json`).
- **`customers`**: cadastro recorrente de Tomadores de Serviço (`id`, `client_id` opcional, `documento`, `razao_social`, `inscricao_municipal`, `email`, `telefone`, `cep`, `logradouro`, `numero`, `complemento`, `bairro`, `codigo_municipio`, `uf`).
- **`service_items`**: cadastro recorrente de Serviços (`id`, `client_id` opcional, `codigo_interno`, `titulo`, `descricao`, `valor_unitario`, `c_trib_nac`, `c_nbs`, `c_class_trib`, `cst_ibscbs`, `c_ind_op`, `aliquota_iss`, `iss_retido`, `reter_federais`).

---

## 🧪 Testes, Qualidade e CI/CD

### Executando Testes e Linter

```bash
# Executar toda a suíte de testes automatizados (Pytest)
poetry run pytest -v

# Verificar formatação e lint (Ruff)
poetry run ruff check --no-cache backend mcp_server tests manage.py scripts
```

### Versionamento e Releases

A versão oficial do sistema é centralizada no [`pyproject.toml`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/pyproject.toml) (`project.version`) e lida dinamicamente por [`backend/app/version.py`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/backend/app/version.py).

#### Comando simplificado (`manage.py release`)

O subcomando `release` em [`manage.py`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/manage.py) reutiliza [`scripts/bump_version.py`](file:///home/cleiton/PyJobs/MeusProjetos/nfse_manager/scripts/bump_version.py) para buscar tags remotas antes de calcular o diff, atualizar todos os manifestos (`pyproject.toml`, `ui/package.json`, `ui/package-lock.json`, `ui/src-tauri/Cargo.toml`, `ui/src-tauri/tauri.conf.json`, `frontend/views/about.html`), gerar `CHANGELOG.md` / `changelog.txt` e criar o commit sem incluir arquivos locais ignoráveis (como `*.db` ou `skills/`):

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

> **Dica:** se o `git push` exigir autenticação interativa de credencial/SSH no terminal, rode `python manage.py release --notes "..."` sem `--push` e execute apenas `git push origin master` no seu terminal.

#### Scripts auxiliares (uso direto)

```bash
# Atualizar versão manualmente sem usar o manage.py
poetry run python scripts/bump_version.py 0.2.0 --notes "Destaques da versão"

# Sincronizar versão do pyproject.toml com Tauri/Node e about.html
poetry run python scripts/sync_version.py

# Criar tag vX.Y.Z e publicar release no GitHub localmente
./scripts/release.sh
```

No GitHub Actions:
- [`.github/workflows/ci.yml`](.github/workflows/ci.yml): executa em todo `push`/`pull_request` na branch principal (`permissions: contents: read`, sem criar tags) validando `poetry.lock`, `ruff`, `node --check`, auditoria AppSec (`scripts/security_audit.py`), boot do backend, `pytest` em SQLite limpo + PostgreSQL 16 e `mkdocs build --strict`.
- [`.github/workflows/auto-release.yml`](.github/workflows/auto-release.yml): executa em `push` para `main`/`master` (ou PR com label `release` / `workflow_dispatch`), sobe `postgres:16-alpine`, executa `ruff` e `pytest`, lê `app.version.VERSION` e, caso a tag `vX.Y.Z` ainda não exista, cria a tag/release e aciona os instaladores desktop automaticamente.
- [`.github/workflows/desktop-installers.yml`](.github/workflows/desktop-installers.yml): compila em matriz **Linux (`.deb` / `.AppImage`)**, **Windows (`.msi` / `.exe`)** e **macOS (`.dmg`)** ao publicar tag `v*` ou sob demanda (`workflow_dispatch`).

---

## 📚 Documentação Técnica Detalhada

Consulte também na pasta [`docs/`](docs):

- **[`docs/mcp.md`](docs/mcp.md)**: guia completo do Servidor MCP oficial (`stdio` / `streamable-http`, variáveis de ambiente, travas de segurança e exemplos de configuração).
- **[`docs/arquitetura-e-uso.md`](docs/arquitetura-e-uso.md)**: detalhamento profundo da arquitetura, fluxos de sequência, regras de cálculo da Reforma Tributária (NT 1.101), estrutura dos containers Docker e guia de extensão de novos routers.
- **[`ui/README.md`](ui/README.md)**: guia específico do empacotamento desktop com Tauri e PyInstaller.
- **[`docs/nt008.pdf`](docs/nt008.pdf)**: Nota Técnica de referência da NFS-e Nacional.

---

## 📜 Licença, Atribuição e Contribuições

Este projeto é licenciado sob a **[GNU Affero General Public License v3.0 (AGPL-3.0-or-later)](LICENSE)** em conjunto com o arquivo de atribuição e proteção de marca **[`NOTICE`](NOTICE)**:

- **Uso e contribuições permitidos:** você pode usar, estudar, aprimorar e contribuir (via Issues e Pull Requests) livremente.
- **Menção obrigatória ao projeto original:** qualquer uso derivado, redistribuição ou oferta em rede deve preservar o copyright, o arquivo `NOTICE` e a menção clara ao **NFSe Manager Pro** e ao repositório oficial (`https://github.com/cleitonleonel/nfse_manager`).
- **Proteção contra cópias fechadas e clones SaaS:** pela cláusula de copyleft de rede (Seção 13 da AGPLv3), terceiros não podem copiar, modificar e distribuir ou hospedar o sistema como software fechado/proprietário sem disponibilizar o código-fonte derivado sob a mesma licença AGPLv3.
- **Proteção de marca:** a licença não autoriza o uso da marca/logotipo **NFSe Manager Pro** para promover forks ou produtos comerciais de terceiros sem permissão prévia.
- **Licenciamento comercial / white-label:** para uso fechado sem obrigações de copyleft, contate o autor em [cleiton.leonel@gmail.com](mailto:cleiton.leonel@gmail.com).

---

## 👤 Autor

**Cleiton Leonel Creton** — [cleiton.leonel@gmail.com](mailto:cleiton.leonel@gmail.com)

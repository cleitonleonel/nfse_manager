# 🚀 NFSe Manager Pro

<p align="center">
  <img src="assets/nfse_manager.png" alt="NFSe Manager Pro" width="140" height="140">
</p>

Bem-vindo à documentação oficial do **NFSe Manager Pro** — plataforma completa e gratuita para **contadores, escritórios contábeis e prestadores de serviço** gerenciarem múltiplos CNPJs, sincronizarem notas do Portal Nacional e emitirem NFS-e no **Padrão Nacional ADN v1.01** já preparada para a **Reforma Tributária (IBS/CBS — RFB `V0074` / virada `07/12/2026`)**.

---

## ⚡ Comece em 3 Passos

1. **Instale no Desktop ou Servidor**: baixe o instalador nativo (**Windows `.exe`/`.msi`** ou **Linux `.AppImage`/`.deb`**) em [Releases do GitHub](https://github.com/cleitonleonel/nfse_manager/releases/latest) ou suba em Docker com `docker compose up -d --build`.
2. **Cadastre a Empresa e o Certificado A1 (`.pfx`)**: configure dados fiscais, template personalizado de e-mail e alertas preventivos de vencimento.
3. **Emita e Feche o Mês com Tranquilidade**: use **Lotes Recorrentes em 1 Clique**, visualize **DANFSe embutida**, acompanhe o **Dashboard (Emissão vs. Competência, comparativo anual YoY e Modo Privacidade)** e exporte a **Conferência Mensal em PDF, Excel ou CSV**.

---

## 🎯 Visão Geral

O **NFSe Manager Pro** combina:

- **Backend modular em FastAPI (`backend/app/`)**: API REST rápida, assíncrona e documentada via OpenAPI/Swagger, com **Backup & Restauração 1-clique** em ZIP portátil (compatível com SQLite e PostgreSQL 16).
- **Banco de Dados PostgreSQL 16 / SQLite WAL (`database/`)**: armazenamento relacional robusto com `SQLAlchemy 2.0` e migrações versionadas (`0001..0006`).
- **Motor Fiscal Nacional (`pynfse` / `pynfse.adn`)**:
  - Robô de captura e download no Portal Nacional (`ClienteNfseNacional`) + gerador local de PDF DANFSe (`DanfseGenerator`) + visualizador PDF embutido.
  - Emissão de DPS v1.01, **Modelos Salvos de Lote Recorrente em 1 Clique**, Cancelamento (`e101101`) e Substituição (`e105102`) via mTLS com assinatura digital A1 `XML-DSig` e validação `XSD v1.01`.
  - **Catálogos oficiais RFB `V0074` com Cruzamento Anexo VIII × Calculadora RFB**: suporte às duas janelas de vigência da virada dos **417 códigos NBS em `07/12/2026`**, calculadora `IBS/CBS` (`LC 214/2025`, `NT 1.101`) e `gTribSN` do Simples Nacional (NT 2026.005).
- **Trilha de Auditoria e Isolamento Multi-Empresa**: controle RBAC (`admin` vs `operador`), vínculos `user_clients` e registro completo de operações críticas em `audit_logs`.
- **Servidor MCP (`mcp_server/`)**: integração nativa via Model Context Protocol (`stdio` e `streamable-http`) com **37 tools** para agentes de IA e travas fiscais *fail-closed* para homologação e produção.
- **Frontend Web SPA (`frontend/`)**: interface Material Design 3 responsiva com temas escuro/claro (WCAG AA) e container Nginx dedicado.
- **Aplicativo Desktop Nativo (`ui/`)**: empacotamento multiplataforma com **Tauri (Rust)**, System Tray e infraestrutura de **Updater Assinado (`minisign`)**.

---

## 🖼️ Interface da Plataforma (`v0.4.0`)

### Dashboard Analítico (Temas Escuro & Claro + YoY + Privacidade)
![Dashboard Analítico Dark](assets/screenshots/02-dashboard-dark.png)
![Dashboard Tema Claro e Modo Privacidade](assets/screenshots/03-dashboard-light.png)

### Emissão ADN v1.01 (IBS/CBS `V0074`) & Lotes Recorrentes em 1 Clique
![Emissor ADN v1.01 e Reforma Tributária](assets/screenshots/05-emissao-adn-ibscbs.png)
![Modelos Salvos de Lote Recorrente em 1 Clique](assets/screenshots/06-emissao-lotes-recorrentes.png)

### Conferência Mensal (PDF/XLSX), Multi-CNPJ & Backup 1-Clique
![Notas Fiscais e Conferência Mensal](assets/screenshots/04-notas-competencia.png)
![Gestão Multi-CNPJ com Alertas A1](assets/screenshots/07-clientes.png)
![Catálogos RFB V0074 e Backup 1-Clique](assets/screenshots/08-sistema-catalogos-backup.png)
![Tela de Login JWT](assets/screenshots/01-login.png)

---

## ⚡ Início Rápido com Docker Compose

Suba o banco **PostgreSQL**, o **Backend FastAPI** e o **Frontend Nginx** com um único comando na raiz do projeto:

```bash
docker compose up -d --build
```

| Serviço | URL / Endereço | Descrição |
| :--- | :--- | :--- |
| **Frontend Web (Nginx)** | `http://localhost:3000` | Interface SPA completa |
| **Backend API (FastAPI)** | `http://localhost:8000` | Endpoints `/api/*` e healthcheck `/api/health` |
| **Swagger UI** | `http://localhost:8000/docs` | Documentação interativa OpenAPI |
| **PostgreSQL 16** | `localhost:5434` | Banco `nfse_db` (usuário `nfse_user`) |

---

## 🧭 Navegação da Documentação

- **[Instalação e Execução](instalacao.md)**: como rodar com Docker Compose (unificado ou por serviço), Poetry local e variáveis `.env`.
- **[Visão de Arquitetura](arquitetura.md)**: organização em camadas, estrutura de diretórios e diagramas de sequência.
- **[Banco de Dados (PostgreSQL)](banco-de-dados.md)**: modelagem detalhada das tabelas `clients` e `invoices`.
- **[Reforma Tributária & Emissão ADN v1.01](reforma-tributaria-adn.md)**: regras de cálculo `IBS/CBS` (`2026`, `2027–2032`, `2033+`), catálogos fiscais, assinatura `XML-DSig` e eventos `e101101` / `e105102`.
- **[Referência da API REST](api-referencia.md)**: contratos completos de todos os routers REST (incluindo Auditoria, Simples Nacional e Catálogos) e exemplos práticos.
- **[Servidor MCP (Agentes de IA)](mcp.md)**: configuração via `stdio` ou `streamable-http`, 37 tools e matriz de travas de segurança para operações fiscais.
- **[Aplicativo Desktop (Tauri)](desktop-tauri.md)**: desenvolvimento e build de instaladores desktop nativos.
- **[Testes, Versionamento e CI/CD](desenvolvimento-ci.md)**: suíte Pytest (SQLite + PostgreSQL 16), Ruff, proteção de lockfile `pynfse` e GitHub Actions.

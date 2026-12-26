# Servidor MCP — NFSe Manager Pro

O **NFSe Manager Pro** inclui um servidor **Model Context Protocol (MCP)** oficial (`mcp_server/`), permitindo conectar agentes de IA (Antigravity, Claude Desktop, Cursor, VS Code e clientes MCP remotos) ao sistema para realizar **consultas, relatórios contábeis, pesquisas nos catálogos RFB, cálculos tributários, sincronizações e emissões fiscais** com segurança.

---

## Arquitetura e Segurança

O servidor MCP **não acessa o banco de dados diretamente nem lê arquivos `.pfx`**. Ele atua como um cliente autenticado da API REST FastAPI (`NFSE_API_URL`), herdando automaticamente:

- **RBAC e isolamento multi-empresa (`user_clients`):** um operador autenticado no MCP enxerga exclusivamente as empresas vinculadas ao seu usuário; rotas restritas (como `/api/audit-logs` e `/api/catalogs/sync`) continuam exigindo perfil `admin`.
- **Trilha de auditoria (`audit_logs`):** toda emissão, cancelamento, substituição e sincronização disparada via MCP fica registrada com usuário, horário e resultado.
- **Sanitização defensiva:** qualquer campo sensível (`password`, `cert_password`, `smtp_password`, `access_token`, `certificado_pfx_b64`, etc.) é removido antes de retornar ao agente.

```mermaid
flowchart LR
    Agent["Agente IA (Antigravity / Claude / Cursor)"] -->|stdio ou Streamable HTTP| MCP["mcp_server (FastMCP)"]
    MCP -->|Travas de Segurança + JWT Bearer| API["FastAPI Backend (/api/*)"]
    API --> DB[(PostgreSQL 16 / SQLite)]
    API --> ADN["ADN / Sefin Nacional (mTLS A1)"]
```

---

## Instalação

A dependência `mcp` fica isolada no grupo opcional `mcp` do `pyproject.toml` (não aumenta o tamanho da imagem Docker do backend nem do instalador Tauri):

```bash
poetry install --with mcp
```

---

## Variáveis de Ambiente

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `NFSE_API_URL` | `http://127.0.0.1:8000` | URL base da API do NFSe Manager (local ou servidor central HTTPS). |
| `NFSE_MCP_TOKEN` | *(vazio)* | Token JWT Bearer pré-emitido (alternativa a usuário/senha). |
| `NFSE_MCP_USERNAME` | *(vazio)* | Usuário do NFSe Manager para login automático sob demanda (com renovação automática em `401`). |
| `NFSE_MCP_PASSWORD` | *(vazio)* | Senha do usuário informado em `NFSE_MCP_USERNAME`. |
| `NFSE_MCP_TIMEOUT` | `60` | Timeout HTTP em segundos para chamadas à API. |
| `NFSE_MCP_VERIFY_SSL` | `true` | Validar certificado TLS ao conectar em servidores HTTPS. |
| `NFSE_MCP_ALLOW_SYNC` | `true` | Permite disparar sincronizações (`/api/sync`, Cofre ADN, catálogos RFB e consulta da fila). |
| `NFSE_MCP_ALLOW_EMISSION` | `false` | **Trava de emissão/cancelamento/substituição.** Bloqueada por padrão; `1` habilita em **homologação**. |
| `NFSE_MCP_ALLOW_PRODUCTION_EMISSION` | `false` | **Trava extra de produção.** Exigida *em conjunto* com `NFSE_MCP_ALLOW_EMISSION=1` para qualquer operação fiscal em **produção**. |

### Matriz de Travas para Operações Fiscais

| Operação | Leitura / Cálculos / `preview_dps` | Sincronizações (`sync_*`) | Emissão / Cancelamento / Substituição (**Homologação**) | Emissão / Cancelamento / Substituição (**Produção**) |
| :--- | :---: | :---: | :---: | :---: |
| Padrão (sem flags extras) | Liberado | Liberado | Bloqueado | Bloqueado |
| `NFSE_MCP_ALLOW_EMISSION=1` + `confirmar_*=True` | Liberado | Liberado | **Liberado** | Bloqueado |
| `NFSE_MCP_ALLOW_EMISSION=1` + `NFSE_MCP_ALLOW_PRODUCTION_EMISSION=1` + `confirmar_*=True` | Liberado | Liberado | **Liberado** | **Liberado** |

!!! warning "Proteção contra bypass de produção (fail-closed)"
    As tools `retry_emission_queue`, `cancel_nfse`, `substitute_nfse` e `emit_recurring_batch` inspecionam os metadados reais da nota/modelo (e `ambiente_padrao` do cliente na fila) antes de executar. Se o registro alvo for de **produção** ou tiver ambiente indefinido, exigem automaticamente `NFSE_MCP_ALLOW_PRODUCTION_EMISSION=1` e confirmação explícita (com pré-checagem *fail-closed* antes de qualquer chamada HTTP).

---

## Como Executar

### 1. Modo `stdio` (padrão — Antigravity, Claude Desktop, Cursor, VS Code)

```bash
NFSE_API_URL="http://127.0.0.1:8000" \
NFSE_MCP_USERNAME="seu_usuario" \
NFSE_MCP_PASSWORD="sua_senha" \
poetry run python -m mcp_server
```

### 2. Modo `streamable-http` (HTTP local ou atrás de proxy reverso autenticado)

```bash
NFSE_API_URL="https://nfse-manager.isolutionstech.com.br" \
NFSE_MCP_USERNAME="seu_usuario" \
NFSE_MCP_PASSWORD="sua_senha" \
poetry run python -m mcp_server --transport streamable-http --host 127.0.0.1 --port 8001
```

O endpoint MCP ficará disponível em `http://127.0.0.1:8001/mcp`.

!!! danger "Segurança no transporte `streamable-http`"
    Por padrão, o bind é restrito a loopback (`127.0.0.1` / `localhost` / `::1`) para evitar expor a identidade configurada no processo MCP na rede sem autenticação. Só utilize `--allow-unsafe-remote-bind` atrás de um proxy reverso com **HTTPS (TLS) e autenticação forte**.

---

## Exemplo de Configuração no Cliente MCP

Exemplo compatível com **Antigravity**, **Claude Desktop**, **Cursor** ou **VS Code**:

```json
{
  "mcpServers": {
    "nfse-manager": {
      "command": "poetry",
      "args": [
        "--directory",
        "/caminho/para/nfse_manager",
        "run",
        "python",
        "-m",
        "mcp_server"
      ],
      "env": {
        "NFSE_API_URL": "http://127.0.0.1:8000",
        "NFSE_MCP_USERNAME": "seu_usuario",
        "NFSE_MCP_PASSWORD": "sua_senha",
        "NFSE_MCP_ALLOW_SYNC": "1",
        "NFSE_MCP_ALLOW_EMISSION": "0",
        "NFSE_MCP_ALLOW_PRODUCTION_EMISSION": "0"
      }
    }
  }
}
```

---

## Catálogo de Tools e Resources

### Resources
- `nfse://policy` — Política de segurança e travas ativas (sem segredos).
- `nfse://catalogs/status` — Versão e totais dos catálogos oficiais RFB ativos.

### Tools Disponíveis

| Domínio | Tools |
| :--- | :--- |
| **Sistema & Auditoria** | `get_system_status`, `get_audit_logs` |
| **Empresas & Cadastros** | `list_clients`, `get_certificate_alerts`, `list_customers`, `list_service_items`, `lookup_cnpj`, `lookup_cep` |
| **Notas & Relatórios** | `list_invoices`, `get_dashboard_stats`, `get_dashboard_chart`, `get_clients_ranking`, `get_regime_limit`, `get_competencia_report`, `get_apuracao_split_payment`, `get_treasury_summary`, `list_receivable_titles`, `export_period_report_json`, `email_accountant_package` *(exige `confirmar_envio=True`)* |
| **Catálogos RFB & ADN** | `get_catalogs_status`, `search_services_ctribnac`, `search_nbs`, `search_cclasstrib`, `list_cst_and_indop`, `get_simples_nacional_catalog`, `get_municipal_params` |
| **Cálculos Tributários & 2027** | `calculate_taxes`, `calculate_simples_nacional`, `validate_ibscbs`, `check_compliance_2027` |
| **Sincronização & Fila** | `sync_client_invoices`, `sync_adn_cofre`, `get_task_status`, `sync_official_catalogs`, `list_emission_queue`, `query_queue_invoice`, `retry_emission_queue`, `list_emission_drafts_and_queue`, `get_emission_queue_stats`, `save_emission_draft`, `retry_emission_queue_item` |
| **Emissão & Cancelamento (ADN / Portal MEI)** | `preview_dps` *(dry-run sempre liberado)*, `emit_dps`, `cancel_nfse`, `substitute_nfse`, `list_recurring_batches`, `emit_recurring_batch` |

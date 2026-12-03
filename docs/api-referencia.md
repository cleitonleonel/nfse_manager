# 📡 Referência da API REST

O backend FastAPI expõe todos os endpoints sob o prefixo `/api` (além da documentação interativa em `/docs` e `/redoc`).

---

## 1. Saúde, Autenticação JWT/Cookie e Sistema (`/api/health`, `/api/auth`, `/api/system`, `/api/support`)

> 🔒 **Proteção Híbrida (Cookie `HttpOnly` + Bearer JWT)**: exceto `/api/health`, `/api/auth/status`, `/api/auth/login`, `/api/auth/register` e `/api/auth/logout`, todos os demais endpoints exigem autenticação via `Authorization: Bearer <token>` (Tauri/MCP/API) **ou** cookie de sessão Web `nfse_session` (`HttpOnly; SameSite=Lax`, exigindo `X-Requested-With: XMLHttpRequest` em requisições mutáveis como defesa anti-CSRF). Endpoints de login e cadastro aplicam rate-limiting com HTTP `429` (`Retry-After`).

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Healthcheck leve (`{"status": "ok", "version": "..."}`) |
| `GET` | `/api/auth/status` | Indica se existem operadores cadastrados e se auto-cadastro público está habilitado (`{"has_users": bool, "total_users": int, "allow_self_register": bool}`) |
| `POST` | `/api/auth/register` | Cadastra novo operador (senha mínima de 8 caracteres; 1º usuário recebe `role == "admin"`, demais exigem `NFSE_ALLOW_PUBLIC_REGISTER=1`), retorna JWT e define cookie `HttpOnly` em clientes Web |
| `POST` | `/api/auth/login` | Autentica um operador por `username` ou `email` (com rate-limit `429` e resposta `401` uniforme), retorna JWT e define cookie `HttpOnly` em clientes Web |
| `GET` | `/api/auth/me` | Retorna os dados do operador autenticado (via `Bearer` ou cookie `HttpOnly` validando `token_version`) |
| `POST` | `/api/auth/logout` | Encerra a sessão Web atual removendo o cookie `HttpOnly` (`nfse_session`, com proteção anti-CSRF) |
| `POST` | `/api/auth/logout-all` | Incrementa `users.token_version`, revogando imediatamente todos os tokens JWT ativos do operador e removendo o cookie `HttpOnly` |
| `POST` | `/api/auth/change-password` | Altera a senha do operador autenticado (mín. 8 caracteres), revoga tokens anteriores e devolve novo `access_token` + cookie atualizado |
| `GET` | `/api/auth/users` | Lista todos os operadores cadastrados com seus respectivos `client_ids` vinculados (restrito a `role == "admin"`) |
| `POST` | `/api/auth/users` | Cadastra novo operador aceitando lista opcional de `client_ids` autorizados (restrito a `role == "admin"`) |
| `PATCH` | `/api/auth/users/{user_id}` | Atualiza dados, papel (`admin` \| `operador`), status ativo, `client_ids` vinculados ou senha de um operador (revoga JWTs ao mudar senha/papel/desativar; restrito a `admin`) |
| `DELETE` | `/api/auth/users/{user_id}` | Remove um operador pelo ID (restrito a `role == "admin"`) |
| `GET` | `/api/audit-logs` | Consulta paginada da trilha de auditoria (`q`, `action`, `entity_type`, `actor`, `client_id`, `status`, `date_from`, `date_to`, restrito a `role == "admin"`) |
| `GET` | `/api/system/version` | Retorna a versão atual lida do `pyproject.toml` |
| `GET` | `/api/system/environment` | Retorna diagnóstico de implantação (dialeto do banco, modo servidor/desktop/local, diretórios configurados, status do worker e prontidão multiusuário) |
| `GET` | `/api/system/check-update` | Consulta a última release no GitHub, retorna flag `self_update_allowed` e lista filtrada de instaladores (`assets`: `.exe`, `.msi`, `.AppImage`, `.deb`, `.dmg`) |
| `POST` | `/api/system/update/download` | Baixa o pacote ZIP da release em background para `release/staging/` (restrito a `role == "admin"`, bloqueado se `NFSE_DISABLE_SELF_UPDATE=1`) |
| `POST` | `/api/system/update/apply` | Aplica os arquivos de `release/staging/` com backup transacional e reinicia (restrito a `role == "admin"`) |
| `GET` | `/api/system/backups` | Lista os últimos backups rotativos locais salvos em `<data_dir>/backups/` (restrito a `role == "admin"`) |
| `POST` | `/api/system/backup` | Gera e baixa backup portátil (`.zip`) contendo `manifest.json`, dump lógico JSON das tabelas e certificados A1 opcionais, sem `.env` (restrito a `role == "admin"`) |
| `POST` | `/api/system/restore` | Valida (anti-Zip-Slip), cria snapshot pré-restore automático e restaura transacionalmente um backup `.zip` (restrito a `role == "admin"`) |
| `GET` / `PUT` / `DELETE` | `/api/system/smtp-default` | Consulta, salva (senha cifrada em `system_settings`) ou remove o SMTP padrão local (edição restrita a `admin` no modo Desktop Tauri) |
| `POST` | `/api/system/smtp-default/test` | Testa conexão e autenticação SMTP (ou envia e-mail de teste) no modo Desktop Tauri (restrito a `admin`) |
| `GET` | `/api/system/list-folders` | Lista subdiretórios do servidor para seleção visual de pastas (restrito a `role == "admin"`) |
| `POST` | `/api/support/message` | Encaminha mensagem de suporte via E-mail (`DEFAULT_SMTP_*` / `SUPPORT_EMAIL_TO`) e Telegram Bot (`SUPPORT_TELEGRAM_BOT_TOKEN` / `SUPPORT_TELEGRAM_CHAT_ID`) |

---

## 2. Clientes e Monitoramento de Certificados A1 (`/api/clients`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/clients` | Lista as empresas acessíveis ao usuário autenticado (`admin` vê todas; `operador` vê apenas as vinculadas em `user_clients`) |
| `GET` | `/api/clients/certificados/alertas` | Lista certificados A1 vencidos ($\le 0$ dias), expirando ($\le$ `dias_aviso`, padrão `30`) e válidos das empresas acessíveis |
| `POST` | `/api/clients` | Cria novo cliente via `multipart/form-data` (quando criado por não-admin, vincula automaticamente o criador como `manager`; respeita `NFSE_ALLOW_OPERATOR_CREATE_CLIENT`) |
| `PUT` | `/api/clients/{client_id}` | Atualiza dados cadastrais, fiscais ou certificado do cliente (validando acesso do usuário ao `client_id`) |
| `DELETE` | `/api/clients/{client_id}` | Remove um cliente pelo ID (restrito a `admin` ou ao gestor `manager` que criou a empresa) |

### Exemplo: Criar Cliente com Certificado e Parâmetros Fiscais ADN

```bash
curl -X POST "http://localhost:8000/api/clients" \
  -F "cnpj=19.495.981/0001-13" \
  -F "razao_social=Empresa Exemplo Ltda" \
  -F "username=19495981000113" \
  -F "password=minhasenha" \
  -F "cert_password=senhapfx" \
  -F "inscricao_municipal=123456" \
  -F "codigo_municipio=3201308" \
  -F "uf=ES" \
  -F "regime_tributario=simples" \
  -F "serie_dps_padrao=900" \
  -F "ambiente_padrao=homologacao" \
  -F "cert_file=@certificado.pfx"
```

---

## 3. Notas Fiscais, Paginação e Busca Rápida (`/api/sync`, `/api/invoices`, `/api/search`, `/api/tasks`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `POST` | `/api/sync` | Inicia tarefa em background para sincronizar notas `emitidas` ou `recebidas` |
| `GET` | `/api/tasks/{task_id}` | Retorna `{status, message, progress}` da tarefa em background |
| `GET` | `/api/invoices` | Lista notas com filtros opcionais (`client_id`, `tipo`, `data_inicio`, `data_fim`, `q`, `status`) respeitando RBAC |
| `GET` | `/api/invoices/paged` | Lista notas com **paginação server-side** (`page`, `page_size` até `200`, `q`, `status`, `client_id`, `tipo`, datas), retornando `{items, total, page, page_size, total_pages}` + header `X-Total-Count` |
| `GET` | `/api/search/quick` | Busca rápida global (`q`, `limit`) usada pelo Command Palette (`Ctrl+K`) pesquisando empresas, notas fiscais e tomadores dentro do escopo RBAC do usuário |

```json title="POST /api/sync — Exemplo de Payload"
{
  "client_id": 1,
  "data_inicio": "01/01/2026",
  "data_fim": "31/05/2026",
  "tipo": "emitidas"
}
```

---

## 4. Downloads e Geração de PDF Local (`/api/download`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `POST` | `/api/download/sync-portal` | Baixa XMLs/PDFs em background para `backend/downloads/` (gera DANFSE local se necessário) |
| `GET` | `/api/download/file?path=...` | Baixa um arquivo individual (recuperando-o automaticamente se ausente) |
| `POST` | `/api/download/batch` | Cria um arquivo `.zip` com os caminhos solicitados em `{"arquivos": [...]}` |

---

## 5. Catálogos Fiscais (`/api/catalogs`)

| Método | Rota | Parâmetros de Query |
| :--- | :--- | :--- |
| `GET` | `/api/catalogs/cst` | `apenas_nfse` (`bool`) |
| `GET` | `/api/catalogs/cclasstrib` | `cst`, `apenas_nfse`, `apenas_anexo_viii`, `q`, `data_competencia` (`AAAA-MM-DD`) |
| `GET` | `/api/catalogs/cclasstrib/{codigo}` | `data_competencia` (`AAAA-MM-DD` para validar vigência) |
| `GET` | `/api/catalogs/servicos` | `item_lc116`, `q`, `limite` |
| `GET` | `/api/catalogs/servicos/{c_trib_nac}` | — |
| `GET` | `/api/catalogs/lc116` | — |
| `GET` | `/api/catalogs/correlacoes` | `q`, `item_lc116`, `c_trib_nac`, `c_nbs`, `c_class_trib`, `indop`, `data_competencia` (`AAAA-MM-DD`), `limite` |
| `GET` | `/api/catalogs/nbs` | `q`, `item_lc116`, `apenas_anexo_viii`, `limite` (lista oficial completa com 1.237+ NBS) |
| `GET` | `/api/catalogs/nbs/{c_nbs}/combinacoes` | `c_trib_nac`, `data_competencia` (`AAAA-MM-DD` — cruzamento Anexo VIII × Calculadora RFB com vigência `V0074`) |
| `GET` | `/api/catalogs/indop` | `data_competencia` (`AAAA-MM-DD`) |
| `GET` | `/api/catalogs/atividades-simples` | `apenas_nfse` (`bool`), `data_competencia` (`AAAA-MM-DD` — códigos `cAtivSN` da NT 2026.005) |
| `GET` | `/api/catalogs/simples-nacional` | — (catálogo completo do Simples Nacional: atividades, regimes, `tpRBSN` e transição) |
| `GET` | `/api/catalogs/favoritos` | — |
| `GET` | `/api/catalogs/status` | `check_remote` (`bool` para checar versão vigente na RFB e `gov.br/nfse`) |
| `POST` | `/api/catalogs/sync` | `force`, `validar_calculadora` (**Admin** — sincroniza tabelas oficiais no `NFSE_CATALOGS_DIR`) |

---

## 6. Cálculo e Validação Tributária (`/api/tax`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `POST` | `/api/tax/calculate` | Calcula `ISSQN`, retenções federais, `IBS/CBS` e apuração opcional do Simples Nacional (`gTribSN`) |
| `POST` | `/api/tax/calculate-simples` | Calcula o grupo `gTribSN` (IBS/CBS por dentro do Simples Nacional — NT 2026.005 / NT 009) |
| `POST` | `/api/tax/validate-ibscbs` | Valida compatibilidade entre `CST`, `cClassTrib`, `cNBS`, `cIndOp`, `cTribNac`, vigência (`data_competencia`) e grupos especiais |

---

## 7. Emissão, Fila de Contingência, E-mail, Cofre ADN e Eventos (`/api/adn`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `POST` | `/api/adn/dps/preview` | Gera XML da DPS v1.01, calcula tributos e valida XSD sem transmitir |
| `POST` | `/api/adn/dps/emitir` | Gera, valida XSD, assina com Certificado A1, gera PDF DANFSE e transmite ao ADN (aceita `customer_id` e `service_item_id` ou vai para `fila_contingencia` se sem rede) |
| `POST` | `/api/adn/dps/emitir-lote` | Emite múltiplas DPS sequencialmente para o mesmo prestador (`itens[]` + `data_competencia`), retornando contagem de autorizadas, contingência e erros por item |
| `GET` | `/api/adn/fila` | Lista notas pendentes na fila de contingência (`dps_gerada` ou `fila_contingencia`) |
| `POST` | `/api/adn/fila/reenviar` | Retransmite individualmente ou em lote as DPS pendentes na fila |
| `GET` | `/api/adn/worker/status` | Retorna o estado atual, intervalo e resultado da última execução do worker automático de contingência (`SchedulerService`) |
| `POST` | `/api/adn/worker/trigger` | Dispara imediatamente um ciclo do worker de retransmissão da fila de contingência |
| `POST` | `/api/adn/nfse/{invoice_id}/enviar-email` | Recupera/gera XML e PDF sob demanda (`ensure_invoice_files`) e envia por e-mail via SMTP do Prestador ou fallback global (`DEFAULT_SMTP_*`) com `Reply-To` (retorna HTTP `422` se nenhum anexo estiver disponível) |
| `POST` | `/api/adn/cofre/sincronizar` | Sincroniza o Cofre de Notas (emitidas e recebidas) diretamente do Ambiente Nacional via Certificado A1 (`DistDFe` por NSU) |
| `POST` | `/api/adn/nfse/cancelar` | Gera e transmite o evento `e101101` de cancelamento de NFS-e |
| `POST` | `/api/adn/nfse/substituir` | Emite DPS substituta (`<subst>`) e gera evento `e105102` |
| `GET` | `/api/adn/parametros-municipais/{cod_ibge}` | Consulta parâmetros municipais no ADN |

---

## 7.1. Cadastros Recorrentes e Consultas CNPJ/CEP (`/api/customers`, `/api/service-items`, `/api/lookup`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/lookup/cnpj/{cnpj}` | Consulta dados cadastrais, regime tributário (`simples`, `mei`, `normal`) e código IBGE de 7 dígitos pelo CNPJ (aceita 14 caracteres alfanuméricos) |
| `GET` | `/api/lookup/cep/{cep}` | Consulta logradouro, bairro, UF e código IBGE de 7 dígitos pelo CEP |
| `GET` | `/api/customers` | Lista tomadores recorrentes (filtra por `client_id` + globais e busca por `q`) |
| `POST` | `/api/customers` | Cria um tomador recorrente |
| `PUT` | `/api/customers/{customer_id}` | Atualiza dados de um tomador recorrente |
| `DELETE` | `/api/customers/{customer_id}` | Remove um tomador recorrente |
| `GET` | `/api/customers/import/template` | Baixa planilha modelo (`format=csv\|xlsx`) para importação em lote de tomadores |
| `POST` | `/api/customers/import` | Importa tomadores via `multipart/form-data` (`.csv`/`.xlsx`), preservando CNPJs alfanuméricos e atualizando registros existentes opcionalmente |
| `GET` | `/api/service-items` | Lista serviços recorrentes (filtra por `client_id` + globais e busca por `q`) |
| `POST` | `/api/service-items` | Cria um serviço recorrente preenchendo automaticamente `c_nbs`, `c_class_trib`, `cst_ibscbs` e `c_ind_op` pelo Anexo VIII |
| `PUT` | `/api/service-items/{item_id}` | Atualiza dados de um serviço recorrente |
| `DELETE` | `/api/service-items/{item_id}` | Remove um serviço recorrente |
| `GET` | `/api/service-items/import/template` | Baixa planilha modelo (`format=csv\|xlsx`) para importação em lote de serviços |
| `POST` | `/api/service-items/import` | Importa serviços via `multipart/form-data` (`.csv`/`.xlsx`) com enriquecimento automático pela matriz do Anexo VIII |

---

## 7.2. Módulo Persistente de Importação e Emissão em Lote (`/api/batch-emission`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/batch-emission/template` | Baixa o modelo padrão CSV (`;`) ou XLSX (abas `Notas Lote` e `Instrucoes`) para importação de notas |
| `POST` | `/api/batch-emission/import` | Importa planilha CSV (`;` ou `,`) ou XLSX sem transmitir notas, gerando `BatchImport` e `BatchImportItem` e aplicando validação em 3 níveis |
| `GET` | `/api/batch-emission` | Lista o histórico de lotes importados (`client_id` opcional) |
| `GET` | `/api/batch-emission/{batch_id}` | Consulta resumo e contadores do lote |
| `POST` | `/api/batch-emission/{batch_id}/validate` | Reexecuta a validação estrutural (CPF/CNPJ alfanumérico), cadastral e fiscal/XSD v1.01 |
| `GET` | `/api/batch-emission/{batch_id}/items` | Lista linhas do lote com filtro opcional por `status` (`VALID`, `INVALID`, `AUTHORIZED`, `REJECTED`, `UNKNOWN`, `RETRY`, `CANCELLED`) |
| `PATCH` | `/api/batch-emission/{batch_id}/items/{item_id}` | Corrige campos de uma linha específica e revalida imediatamente |
| `POST` | `/api/batch-emission/{batch_id}/process` | Processa sequencialmente os itens válidos confirmados sem manter transação de banco durante chamadas HTTP |
| `POST` | `/api/batch-emission/{batch_id}/retry` | Consulta itens `UNKNOWN` no ADN (`consultar_dps`) antes de reenviar e reprocessa itens `RETRY` |
| `POST` | `/api/batch-emission/{batch_id}/cancel` | Cancela itens ainda pendentes do lote |
| `GET` | `/api/batch-emission/{batch_id}/export` | Exporta resumo e itens detalhados em `format=csv\|xlsx` |

```json title="POST /api/adn/dps/emitir — Exemplo de Payload"
{
  "client_id": 1,
  "transmitir": true,
  "tomador": {
    "documento": "12345678000195",
    "razao_social": "TOMADOR EXEMPLO S.A.",
    "endereco": {
      "codigo_municipio": "3201308",
      "cep": "29140000",
      "logradouro": "AV CENTRAL",
      "numero": "100",
      "bairro": "CENTRO"
    }
  },
  "servico": {
    "codigo_municipio_prestacao": "3201308",
    "cTribNac": "010101",
    "descricao": "Desenvolvimento de software sob encomenda",
    "cNBS": "115021000",
    "valor": 5000.00,
    "cClassTrib": "000001",
    "indop": "030101"
  }
}
```

---

## 7.3. Modelos Salvos de Lote Recorrente (`/api/recurring-batches`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/recurring-batches` | Lista modelos salvos de lote recorrente acessíveis ao usuário (`client_id` opcional) |
| `POST` | `/api/recurring-batches` | Cria modelo salvo com serviço padrão, tomadores e valores customizados (validação anti-IDOR cruzada) |
| `GET` | `/api/recurring-batches/{template_id}` | Obtém detalhes e itens de um modelo salvo |
| `PUT` | `/api/recurring-batches/{template_id}` | Atualiza metadados e/ou itens do modelo salvo |
| `DELETE` | `/api/recurring-batches/{template_id}` | Exclui um modelo salvo |
| `POST` | `/api/recurring-batches/{template_id}/emit` | Reemite em 1 clique todas as notas do modelo via motor SSoT `AdnService.emitir_dps_lote` |

---

## 8. Analytics e Relatórios (`/api/analytics`, `/api/reports`)

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/analytics/stats` | Estatísticas consolidadas com `client_id`, `period` (`7d`, `30d`, `90d`, `12m`), `date_mode` (`emissao` \| `competencia`) e variação anual YoY |
| `GET` | `/api/analytics/chart` | Dados do gráfico por período (`7d`, `30d`, `90d`, `12m`), `date_mode` (`emissao` \| `competencia`) e `compare_yoy` (`bool`) |
| `GET` | `/api/analytics/ranking` | Top 5 clientes emitentes e tomadores (`period` e `date_mode` opcionais) |
| `POST` | `/api/analytics/enrich-xml` | Extrai valores e números de XMLs já baixados |
| `GET` | `/api/reports/export` | Exporta relatório em `format=json|csv|xlsx` |
| `GET` | `/api/reports/competencia` | Conferência mensal por `competencia=YYYY-MM` em `format=json|csv|xlsx|pdf` (separa notas ativas, canceladas/substituídas e pendentes na fila) |

---

## 9. Tomadores em Massa, Conferência DPS, Estorno em Lote, Locação (`LC 214/2025`) e Diagnóstico LGPD

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/customers/groups` | Lista grupos distintos de tomadores com contagem respeitando RBAC |
| `GET` | `/api/customers/export` | Exporta tomadores filtrados (`client_id`, `q`, `grupo`) em `format=xlsx|csv` (defesa anti-Formula Injection) |
| `POST` | `/api/customers/import/preview` | Pré-visualiza e valida planilha CSV/XLSX de tomadores (dry-run) antes de gravar |
| `POST` | `/api/adn/dps/conferir` | Analisa sequência DPS da série, detecta lacunas, consulta ADN (`consultar_dps`) e recalibra `ultimo_numero_dps` |
| `POST` | `/api/adn/nfse/cancelar-lote` | Estorna (`e101101`) múltiplas notas selecionadas (`invoice_ids`) ou de um lote (`batch_id`), sincronizando `BatchImportItem` |
| `POST` | `/api/tax/calculate-locacao` | Calcula Redutor Social residencial (`LC 214/2025` Art. 260), IBS/CBS (`cClassTrib 200027`, redução 70%) e vencimento mensal |
| `GET` | `/api/audit-logs/export` | (**Admin**) Exporta trilha de auditoria em `csv`/`json` com anonimização LGPD ativada por padrão |
| `GET` | `/api/system/diagnostics/export` | (**Admin**) Exporta pacote `.zip` de diagnóstico para suporte com mascaramento LGPD de PII e redação de segredos |

# 🧮 Reforma Tributária (IBS/CBS) & Emissão ADN v1.01

O **NFSe Manager Pro** integra o pacote `pynfse.adn` através da camada [`AdnService`](https://github.com/cleitonleonel/nfse_manager/blob/master/backend/app/services/adn_service.py) para atender integralmente ao leiaute **Sefin Nacional / ADN v1.01** e às regras da **Reforma Tributária do Consumo (`LC 214/2025` e `NT 1.101`)**.

---

## 1. Catálogos Fiscais Oficiais, Cruzamento Anexo VIII × Calculadora RFB & Virada `07/12/2026` (`/api/catalogs`)

A aplicação consome os catálogos oficiais mantidos pela `pynfse` (base oficial RFB **`V0074`** de `26/11/2026` + Anexos VII e VIII do Portal Nacional) e permite atualizá-los diretamente na interface (**Sistema & Administração → Catálogos Tributários Oficiais**) ou via API (`POST /api/catalogs/sync`) sem depender de terceiros:

- **18 Códigos de Situação Tributária (`CST`)** do IBS/CBS (`/api/catalogs/cst`).
- **173 Classificações Tributárias (`cClassTrib`)** da Reforma Tributária (`/api/catalogs/cclasstrib`), com filtro por `apenas_nfse=true`, `apenas_anexo_viii=true`, vigência por `data_competencia` (`AAAA-MM-DD`), indicadores de redução de alíquota, diferimento, crédito presumido e estorno.
- **1.237 Códigos NBS Oficiais** (`/api/catalogs/nbs` e `/api/catalogs/nbs/{c_nbs}/combinacoes?data_competencia=AAAA-MM-DD`), realizando **cruzamento real** entre o **Anexo VIII** e a **Calculadora RTC da Receita Federal** (`nbs_tabela.json`), cobrindo tanto correlações específicas quanto enquadramento na **Regra Geral** (`CST 000` / `cClassTrib 000001` / `cIndOp 100301`).
- **338 Códigos de Tributação Nacional (`cTribNac` — 6 dígitos)** distribuídos nos 41 grupos da **LC 116/2003** (`/api/catalogs/servicos` e `/api/catalogs/lc116`), integrados na tela de emissão via seletor pesquisável.
- **3.280 Correlações com Duas Janelas de Vigência (`V0074` — Virada dos 417 NBS em `07/12/2026`)**: o motor preserva simultaneamente a vigência até `2026-12-06` (1.677 correlações e 26 `cIndOp`) e a nova vigência a partir de `2026-12-07` (1.603 correlações e 40 `cIndOp`). Ao alterar a `data_competencia` na emissão individual, lote ou API (`/api/catalogs/correlacoes`, `/api/catalogs/indop`, `/api/tax/validate-ibscbs`), o validador bloqueia combinações expiradas ou ainda não vigentes com alertas explícitos (**`E0930`**, **`W0930`** e **`E0961`**).
- **Atividades do Simples Nacional (`cAtivSN`)** (`/api/catalogs/atividades-simples` e `/api/catalogs/simples-nacional`), seguindo a **NT 2026.005** / base RFB `V0074` com regras de Fator R, regimes de apuração e vigência.

> 💡 **Atualização em ambiente multiusuário / WTS:** As sincronizações via `POST /api/catalogs/sync` (exclusivo para administradores) salvam os arquivos JSON no diretório compartilhado definido por `NFSE_CATALOGS_DIR` (padrão `{NFSE_DATA_DIR}/catalogs`), aplicando a atualização imediatamente sem reinstalar o aplicativo.

![Emissor ADN v1.01 e Reforma Tributária V0074](assets/screenshots/05-emissao-adn-ibscbs.png)
![Catálogos Oficiais RFB V0074 e Backup 1-Clique](assets/screenshots/08-sistema-catalogos-backup.png)

---

## 2. Motor de Cálculo Tributário (`/api/tax/calculate`)

O cálculo tributário contempla simultaneamente **ISSQN**, **Retenções Federais (`PIS`, `COFINS`, `IRRF`, `CSLL`, `INSS`)** e **IBS (Estadual + Municipal) / CBS (Federal)** conforme o cronograma de transição:

### Cronograma de Transição (2026 a 2033+)

| Período | Regras Aplicadas pelo Motor |
| :--- | :--- |
| **2026** | Vigência plena de `ISSQN` e `PIS/COFINS`. A base de cálculo `vBC` do IBS/CBS deduz o `ISSQN`, o `PIS` e a `COFINS`. As alíquotas de teste (`0,1%` IBS e `0,9%` CBS) são destacadas informativamente e **não** somam por fora no `valor_total_nf`. |
| **2027 a 2032** | Extinção do `PIS` e da `COFINS` (entrada plena da `CBS`). O `ISSQN` continua sendo deduzido da `vBC` do IBS/CBS. O valor líquido de `IBS + CBS` passa a somar no `valor_total_nf`. |
| **2033+** | Extinção do `ISSQN` (entrada plena do `IBS` Estadual e Municipal). A `vBC` do IBS/CBS passa a considerar apenas descontos incondicionados, reembolsos/repasses e deduções legais. |

### Reduções de Alíquota por `cClassTrib`

O motor aplica automaticamente os percentuais de redução previstos na LC 214/2025:

- **`000001` (CST `000`)**: Tributação integral (0% de redução).
- **`200029` (CST `200`) — Serviços de Saúde**: redução de **60%** no IBS e **60%** na CBS.
- **`200025` (CST `200`) — Prouni**: redução assimétrica de **60%** no IBS e **100%** na CBS.
- **`200052` (CST `200`) — Profissões intelectuais regulamentadas**: redução de **30%** no IBS e **30%** na CBS.
- **`200027` (CST `200`) — Locação, cessão e arrendamento de bens imóveis**: redução de **70%** no IBS e **70%** na CBS.

### Cálculo `gTribSN` — Simples Nacional (`POST /api/tax/calculate-simples`)

Atendendo à **NT 2026.005 / NT 009**, o motor disponibiliza cálculo dedicado para o grupo **`gTribSN`** (IBS/CBS apurados por dentro do Simples Nacional na NFS-e), além de integração direta no `POST /api/tax/calculate`:

- Suporte a `op_simp_nac` (`3` = ME/EPP, `4` = Opção Pendente) e `reg_ap_ibscbs_sn` (`1` = SN Pleno, `2` = Excesso de Sublimite, `3` = Regime Regular por fora).
- Seleção da atividade `c_ativ_sn` (`07..14`, `90`) com validação obrigatória de `fator_r` para a atividade `09` (Anexo III vs. Anexo V).
- Precisão decimal estendida nas alíquotas efetivas do PGDAS-D (`p_ibs_sn`, `p_cbs_sn`) e respeito à vigência por `data_competencia` / `ano_competencia`.

---

## 3. Validador de Regras de Negócio IBS/CBS (`/api/tax/validate-ibscbs`)

Antes de gerar ou transmitir uma DPS, o validador verifica as regras da Nota Técnica 1.101, retornando os códigos oficiais de rejeição caso haja inconsistência:

- **`E0958`**: `cClassTrib` inexistente na tabela nacional.
- **`E0959`**: `CST` incompatível com os 3 primeiros dígitos do `cClassTrib`.
- **`E0931`**: Serviço de construção civil (`070201`, `070501`, etc.) ou locação de imóvel com preenchimento inválido do grupo de imóvel no bloco IBS/CBS.
- **`E0905`**: Indicador de operação `tpOper = 2` sem nota fiscal referenciada (`gRefNFSe`).
- **`E0910`**: Indicador `indDest = 0` (destinatário é o próprio tomador) com grupo `dest` informado.
- **`E0966`**: Classificação de doação/estorno de crédito (`410026`) sem indicador `indDoacao`.
- **`E0930` / `W0930`**: Código `cIndOp` fora de vigência para a `data_competencia` informada (ex.: virada `V0074` em `07/12/2026`).
- **`E0961`**: Combinação `NBS + cIndOp + cClassTrib` fora de vigência na Calculadora RFB para a `data_competencia` informada.

---

## 4. Emissão, Substituição e Cancelamento no ADN (`/api/adn`)

1. **Formatação de ID da DPS (`formatar_id_dps`)**:
   - Padrão de 45 caracteres: `DPS` + Código IBGE (7) + Tipo de Inscrição (1) + CNPJ/CPF (14) + Série (5) + Número (15).
2. **Validação XSD v1.01 (`XsdValidator`)**:
   - Todo XML de DPS é validado contra `DPS_v1.01.xsd` (com `tiposComplexos_v1.01.xsd`, `tiposSimples_v1.01.xsd` e `xmldsig-core-schema_v1.00.xsd`) **antes e depois** da assinatura digital.
   - Todo XML de evento (`e101101` cancelamento e `e105102` cancelamento por substituição) é validado contra `pedRegEvento_v1.01.xsd`.
3. **Assinatura Digital XML-DSig (`DpsSigner`)**:
   - Assina a tag `<infDPS>` (na emissão/substituição) ou `<infPedReg>` (nos eventos) com certificado A1 `.pfx` (`RSA-SHA256`, `C14N` sem comentários, `enveloped-signature`).
4. **Persistência Local, DANFSe Automático e Transmissão mTLS (`AdnNfseClient`)**:
   - Os XMLs assinados são salvos em `backend/downloads/adn/dps/`, `backend/downloads/adn/nfse/` e `backend/downloads/adn/eventos/`, e o PDF do DANFSe é gerado automaticamente em `backend/downloads/adn/pdfs/`.
   - Quando `transmitir=True` e o cliente possui certificado A1 configurado, a transmissão ocorre via mTLS para o endpoint nacional de homologação ou produção.
5. **Fila de Contingência Offline (`/api/adn/fila` e `/api/adn/fila/reenviar`)**:
   - Se ocorrer falha de rede, timeout ou erro 5xx na Sefin durante a emissão, a nota é salva com `status="fila_contingencia"` para retransmissão posterior em lote sem perda de dados.
6. **Envio de XML + DANFSe por E-mail (`/api/adn/nfse/{invoice_id}/enviar-email`)**:
   - Garante a existência local do XML e do PDF (`ensure_invoice_files`, convertendo `.html` ou baixando do portal sob demanda caso a nota tenha sido apenas sincronizada) e bloqueia com HTTP `422` se nenhum anexo válido estiver disponível.
   - Utiliza prioritariamente o SMTP configurado no cadastro do Prestador (`origem_smtp="cliente"`) ou o fallback global do servidor (`DEFAULT_SMTP_HOST`, `DEFAULT_SMTP_USER`, `DEFAULT_SMTP_PASSWORD` — `origem_smtp="sistema"`), adicionando automaticamente o cabeçalho `Reply-To` apontando para o e-mail do prestador.
7. **Cofre de Notas ADN por NSU (`/api/adn/cofre/sincronizar`)**:
   - Sincroniza incrementalmente todas as notas emitidas e recebidas em que o CNPJ do cliente figura diretamente da distribuição DFe do Ambiente Nacional (`ultimo_nsu_adn`).
8. **Emissão em Lote (`/api/adn/dps/emitir-lote`) & Importação por Planilha**:
   - Permite selecionar múltiplos tomadores recorrentes na mesma competência para gerar, validar XSD, assinar e transmitir em sequência, além de importar tomadores e serviços via CSV/XLSX (`/api/customers/import`, `/api/service-items/import`) com enriquecimento automático do Anexo VIII.
9. **Conferência Mensal por Competência (`/api/reports/competencia`)**:
   - Consolida emitidas ativas, recebidas ativas, tributos (`ISS`, `IBS`, `CBS`), fila de contingência e exceções (`cancelada`/`substituida`) em **JSON, CSV, XLSX e PDF (A4 paisagem via `fpdf2`)** sem somar notas canceladas no faturamento.

---

## Adequação à NT 009, Portal MEI sem Certificado A1 e Auditoria RFB

1. **Chave de Acesso e CNPJ Alfanuméricos (NT 009 — Fase 1):**
   - Todo o pipeline de emissão, lote, fila de reenvio, cancelamento, substituição e sincronização do Cofre ADN (`pynfse` + `AdnService`) aceita **CNPJs alfanuméricos** (14 caracteres) e **chaves de acesso `v1.02` com letras** (50 caracteres) sem truncamento ou perda de reconciliação.
2. **Vigência da Tabela IBS/CBS por Ambiente e Aviso *"Fora da tabela em uso"*:**
   - Em **Sistema → Catálogos & Backup** (`GET/PUT /api/catalogs/env-policy`), administradores podem fixar separadamente a vigência da tabela IBS/CBS (`cClassTrib` e `cIndOp`) usada em **Produção** e em **Homologação** (ou manter `auto` pela competência da nota).
   - Na tela de **Emissão**, se um serviço recorrente ou rascunho salvo possuir um `cClassTrib` ou `cIndOp` que não consta na tabela oficial vigente para o ambiente/competência selecionados, o seletor exibe explicitamente `Fora da tabela em uso` e a prévia tributária destaca um alerta contextual **sem bloquear a emissão**.
3. **Emissão, Lote e Cancelamento MEI via Portal Nacional (sem Certificado A1):**
   - Empresas MEI (ou prestadores com login/senha do Portal Nacional e sem `.pfx`) podem emitir individualmente, processar lotes e cancelar notas diretamente pelo Portal Nacional em **Produção**, com download automático do XML e do DANFSe PDF.
4. **Validação Cruzada contra a Calculadora RTC Oficial da RFB (`V0074`):**
   - Execute `poetry run python scripts/audit_rtc_cross_check.py` (ou `--offline` em CI) para auditar **centavo a centavo** o motor `pynfse.adn.tax_calculator` contra a API oficial da Receita Federal (`calculadora-rtc-regime-regular`) e os vetores oficiais da NT 2026.005 (`calculadora-rtc-simples-nacional`).

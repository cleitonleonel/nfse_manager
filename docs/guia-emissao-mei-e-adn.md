# Guia Prático: Emissão MEI (Portal Nacional) vs. ADN (Certificado A1)

O **NFSe Manager Pro** opera nos dois canais oficiais da NFS-e Nacional de forma transparente: você escolhe a autenticação no cadastro de cada empresa e o sistema adapta automaticamente o formulário, a emissão, o lote, os downloads e o cancelamento.

---

## Comparativo Rápido dos Dois Modos

| Recurso | Modo 1 — MEI / Portal Nacional (Usuário e Senha) | Modo 2 — ADN v1.01 (Certificado Digital A1 `.pfx`) |
| :--- | :--- | :--- |
| **Autenticação** | CNPJ/CPF + Senha do Portal Nacional (`nfse.gov.br`) | Certificado Digital A1 (`.pfx` / `.p12`) via mTLS |
| **Ambiente suportado** | **Produção** *(selecionado automaticamente)* | **Homologação (Testes)** e **Produção** |
| **Emissão individual** | Completa (com ou sem tomador identificado) | Completa (XML DPS assinado + XSD + IBS/CBS) |
| **Emissão em lote (CSV/XLSX)** | Sim (em Produção via Portal Nacional) | Sim (sequencial com retry automático `HTTP 429`) |
| **Cancelamento de NFS-e** | Sim (`ModalCancelamento` + `CancelarNFSe` no portal) | Sim (Evento fiscal `e101101` assinado via ADN) |
| **Substituição de NFS-e** | Cancele a nota e emita uma nova | Direta via Evento `e105102` + nova DPS |
| **Download XML & DANFSe** | Automático após emissão / via sincronização Portal | Automático + Cofre ADN (distribuição por NSU) |
| **Tributação MEI** | Alíquota ISS e retenções zeradas automaticamente | Conforme regime (Simples Nacional, Presumido, Real) |

---

## Modo 1 — Como usar para MEI (Usuário e Senha do Portal Nacional, sem Certificado A1)

Ideal para **Microempreendedores Individuais (MEI)** que não possuem Certificado Digital A1 e acessam o Emissor Nacional por login e senha.

![Cadastro Multi-CNPJ: Portal (Usuário e Senha) vs Certificado A1](assets/screenshots/07-clientes.png)

### Passo 1 — Cadastrar a empresa MEI
1. Acesse **Empresas** → clique em **+ Nova Empresa**.
2. Informe o **CNPJ** (inclusive alfanumérico NT 009), Razão Social e Código IBGE do município.
3. Em **Regime Tributário**, selecione **MEI (SIMEI)**.
4. Em **Autenticação**, marque **Portal (Usuário e Senha)**:
   - O sistema ajusta automaticamente o ambiente padrão para **Produção** (o Portal Web Nacional não possui ambiente de homologação por senha).
   - Informe o **Usuário (CNPJ/CPF)** e a **Senha** do Portal Nacional (`www.nfse.gov.br/EmissorNacional`) — a senha é cifrada em repouso com AES-256.
5. Salve o cadastro.

### Passo 2 — Emitir NFS-e pelo MEI (com ou sem tomador)
1. Selecione a empresa MEI no seletor do topo e abra **Emissão**.
2. Confira o banner azul no painel direito: **Modo Portal Nacional (Usuário e Senha — sem Certificado A1)** e ambiente **Produção**.
3. **Tomador (opcional para MEI):**
   - Para nota **sem tomador identificado**, basta deixar os campos de tomador em branco.
   - Para nota **com tomador**, informe CPF ou CNPJ (o botão de busca preenche razão social e endereço automaticamente).
4. Selecione o **Serviço (`cTribNac`)**, informe a **Descrição** e o **Valor (R$)**.
   - Alíquota de ISS e retenções federais ficam zeradas automaticamente (ISS fixo no DAS-MEI).
5. Mantenha marcado **Transmitir imediatamente via Portal Nacional (Usuário e Senha)** e clique em **Emitir NFS-e Agora**.
   - A nota é transmitida diretamente ao Portal Nacional, registrada no banco e tem o **XML** e o **DANFSe PDF** salvos automaticamente.

![Tela de Emissão — Prévia Tributária, Botões Alinhados e Modo Portal/ADN](assets/screenshots/05-emissao-adn-ibscbs.png)

### Passo 3 — Cancelar uma NFS-e do MEI sem Certificado A1
1. Abra **Notas Fiscais**, localize a nota emitida e clique no botão de **Cancelar**.
2. Informe a justificativa (mínimo 15 caracteres) e confirme.
3. O sistema autentica no Portal Nacional, carrega o formulário oficial (`ModalCancelamento`) e registra o cancelamento (`CancelarNFSe`) automaticamente, atualizando o status da nota e gerando o DANFSe com marca d'água **CANCELADA**.

### Passo 4 — Acompanhar o Termômetro MEI (R$ 81.000/ano)
No **Dashboard**, o widget **Termômetro MEI / Simples** acompanha automaticamente seu faturamento anual acumulado e alerta antes de atingir o limite legal do SIMEI.

![Dashboard Analítico Dark — KPIs, Termômetro e Notas Recentes](assets/screenshots/02-dashboard-dark.png)

---

## Modo 2 — Como usar via ADN (Certificado Digital A1 `.pfx`)

Indicado para **Simples Nacional (ME/EPP)**, **Lucro Presumido**, **Lucro Real** e **escritórios contábeis** que emitem com assinatura XML-DSig e comunicação direta mTLS com a Sefin/ADN Nacional.

### Passo 1 — Cadastrar a empresa com Certificado A1
1. Acesse **Empresas** → **+ Nova Empresa** (ou **Editar**).
2. Selecione o **Regime Tributário** (`Simples Nacional`, `Lucro Presumido` ou `Lucro Real`), informe a Inscrição Municipal e o Município IBGE.
3. Em **Autenticação**, marque **Certificado Digital A1 (.pfx)**, envie o arquivo `.pfx`/`.p12` e informe a senha.
   - O arquivo `.pfx` e a senha são cifrados em repouso (`NFSE_ENCRYPTION_KEY`) e monitorados no painel de **Alertas de Vencimento A1** (30 dias antes do vencimento).
4. Escolha **Homologação** (para testes sem valor fiscal) ou **Produção**.

### Passo 2 — Configurar Catálogos IBS/CBS por Ambiente (opcional)
1. Acesse **Sistema → Catálogos & Backup**.
2. Clique em **Verificar Tabelas** / **Sincronizar Oficiais** para manter NBS, CST, `cClassTrib`, Anexo VII (`cIndOp`) e Anexo VIII atualizados com a base oficial da RFB (`V0074`).
3. Em **Vigência da Tabela IBS/CBS por Ambiente**, você pode manter **Automática (vigente na competência)** ou fixar versões diferentes para **Produção** e **Homologação**.

![Catálogos Oficiais RFB, Vigência IBS/CBS por Ambiente e Backup Cifrado](assets/screenshots/08-sistema-catalogos-backup.png)

### Passo 3 — Emitir Individualmente, em Lote ou via Modelos Recorrentes
- **Individual:** em **Emissão**, selecione a empresa, escolha um serviço salvo (ou preencha `cTribNac` + `NBS` + `cClassTrib` + `cIndOp`), confira a prévia tributária (ISS, retenções federais, IBS UF/Mun e CBS) e clique em **Emitir NFS-e Agora**.
  - Se algum código salvo não constar na tabela vigente do ambiente/competência, o sistema exibe o aviso não-bloqueante **Fora da tabela em uso**.
- **Em Lote (Planilha CSV/XLSX):** na aba **Emissão em Lote**, baixe o modelo, importe a planilha, revise os 3 níveis de validação e clique em **Processar**. O motor trata automaticamente `HTTP 429` (rate limit da SEFIN) com backoff exponencial.
- **Lotes Recorrentes:** salve grupos de mensalidades e reemita em 1 clique todo mês.

### Passo 4 — Cofre ADN (NSU), Cancelamento e Pacote do Contador
1. Em **Notas Fiscais**, clique em **Sincronizar Cofre ADN** para importar automaticamente todas as notas **emitidas** e **recebidas** da empresa via distribuição por NSU (inclusive chaves e CNPJs alfanuméricos da NT 009).
2. Utilize o **Pacote do Contador** para baixar ou enviar por e-mail o `.zip` mensal completo (XMLs + PDFs + Relatório de Conferência).

![Notas Fiscais, Cofre ADN, Espelhamento Local e Pacote do Contador](assets/screenshots/04-notas-competencia.png)

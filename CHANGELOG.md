# Changelog

## v0.8.0 (2026-12-26)

Comparativo a partir de `v0.7.4`.

### Destaques

Release v0.8.0: Série Histórica Multi-Ano (5 a 10 anos) no Dashboard, Controle de Acessos & Estações Conectadas com revogação imediata, Tesouraria & Recebíveis (parcelamento 60x, baixas parciais, adiantamentos, pendências de cancelamento e conciliação OFX/CSV), Apuração Assistida IBS/CBS + Simulador Split Payment 2026-2033+, Integração OpenCNPJ com cruzamento paralelo por recência, Motor Dual-Layout v1.01/v1.02 (NT 009) com auditoria normativa Jan/Mar 2027 (Ato Conjunto RFB/CGIBS 7/2026) e Manual Oficial do Usuário em PDF.

### Novas Funcionalidades

- `d9f5066` feat: adiciona Motor Dual-Layout v1.01/v1.02 (NT 009) e Auditoria Normativa Jan/Mar 2027 (Ato Conjunto RFB/CGIBS 7/2026 — Fase 3) (cleitonleonel)
- `0d6be68` feat: adiciona módulo Tesouraria & Recebíveis (parcelamento 60x, baixas, adiantamentos, pendências de cancelamento e conciliação OFX/CSV — Fase 2) (cleitonleonel)
- `b3e373c` feat: adiciona Série Histórica 5-10 Anos no Dashboard e Controle de Acessos/Estações Conectadas (Fase 1) (cleitonleonel)
- `11a16ef` feat: integra OpenCNPJ com cruzamento paralelo por recência e completude (OpenCNPJ + BrasilAPI + fallback ReceitaWS) (cleiton)
- `9a3f699` feat: adiciona Apuração Assistida IBS/CBS (Débitos x Créditos) e Simulador de Fluxo de Caixa Split Payment (LC 214/2025) (cleiton)

### Documentação

- `a3a9b68` docs: gera Manual Oficial do Usuário em PDF e atualiza README e catálogo MCP para v0.8.0 (Fase 4) (cleitonleonel)

### Resumo por Camada

- **Raiz & Configuração**: 2 arquivo(s)
- **Backend (API, Serviços & Banco)**: 15 arquivo(s)
- **Documentação**: 2 arquivo(s)
- **Frontend SPA**: 14 arquivo(s)
- **CI/CD & Automação**: 1 arquivo(s)
- **Testes Automatizados**: 6 arquivo(s)

## v0.7.4 (2026-12-07)

Comparativo a partir de `v0.7.2`.

### Destaques

Padronização de todos os campos de data (Notas Fiscais e Emissão em Lote) com seletor de calendário PT-BR interativo + digitação manual mascarada DD/MM/AAAA compatível com Dark/Light e Tauri WebKitGTK; corrige inicialização do datepicker quando o período filtrado retorna 0 notas.

### Novas Funcionalidades

- `de20ac6` feat: padroniza campos de data com seletor de calendário PT-BR e digitação DD/MM/AAAA em Notas Fiscais e Emissão em Lote (cleiton)

### Correções e Estabilidade

- `7e06a70` fix: corrige alinhamento e consistência visual dos botões secundários na Emissão, Notas e Sistema (cleiton)
- `f4cb2bb` fix: permite reenvio da fila de contingência legada via Portal Nacional para MEI sem Certificado A1 (cleiton)

### Infraestrutura, Build e CI/CD

- `eb56253` chore: publica release v0.7.3 — Reenvio da fila legada via Portal Nacional para MEI sem A1, padroniza... (cleiton)

### Documentação

- `4fe8138` docs: atualiza screenshots reais da interface e adiciona guia prático MEI (Portal Nacional) vs ADN (Certificado A1) (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 5 arquivo(s)
- **Backend (API, Serviços & Banco)**: 1 arquivo(s)
- **Documentação**: 7 arquivo(s)
- **Frontend SPA**: 10 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)
- **Desktop Tauri & Empacotamento**: 4 arquivo(s)

## v0.7.3 (2026-12-07)

Comparativo a partir de `v0.7.2`.

### Destaques

Reenvio da fila legada via Portal Nacional para MEI sem A1, padronização visual dos botões secundários auditada (42/42 Visual QA), novos screenshots oficiais e guia prático MEI (Portal) vs ADN (Certificado A1)

### Correções e Estabilidade

- `7e06a70` fix: corrige alinhamento e consistência visual dos botões secundários na Emissão, Notas e Sistema (cleiton)
- `f4cb2bb` fix: permite reenvio da fila de contingência legada via Portal Nacional para MEI sem Certificado A1 (cleiton)

### Documentação

- `4fe8138` docs: atualiza screenshots reais da interface e adiciona guia prático MEI (Portal Nacional) vs ADN (Certificado A1) (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 2 arquivo(s)
- **Backend (API, Serviços & Banco)**: 1 arquivo(s)
- **Documentação**: 7 arquivo(s)
- **Frontend SPA**: 4 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)

## v0.7.2 (2026-12-07)

Comparativo a partir de `v0.7.1`.

### Destaques

Emissão, lote e cancelamento MEI via Portal Nacional (sem A1) validados em produção; suporte NT 009 a CNPJ e chaves alfanuméricas; seletor de vigência IBS/CBS por ambiente e aviso não-bloqueante 'Fora da tabela em uso'; 6 novas tools MCP; resiliência HTTP 429; auditoria cruzada RFB (V0074) e Radar Normativo de NTs

### Novas Funcionalidades

- `dc8df98` feat: adiciona seletor de vigência da tabela IBS/CBS independente para Produção e Homologação (cleiton)
- `65e8472` feat: adiciona Radar Normativo de NTs (scripts/nt_radar.py) com mapa de impacto e prompt pronto para IA (cleiton)
- `ee3b2dc` feat: exibe aviso não-bloqueante 'Fora da tabela em uso' para códigos IBS/CBS na emissão e atualiza docs (cleiton)
- `011e114` feat: prepara nfse_manager para CNPJ e chave de acesso alfanuméricos da NT 009 (Fase 1) (cleiton)
- `91ea0e1` feat: expõe Termômetro MEI/Simples, Pacote do Contador e fila de rascunhos no servidor MCP e atualiza docs (cleiton)
- `af06205` feat: integra cancelamento e lote via Portal Nacional (MEI sem A1), resiliência HTTP 429 e correções de emissão (cleiton)

### Testes e Qualidade

- `ad65cbf` test: adiciona script de validação cruzada centavo-a-centavo contra a API oficial RTC da RFB (cleiton)

### Melhorias Gerais

- `79cb098` chore: sincroniza poetry.lock com pynfse 36e54d1 (XSD alfanumérico NT 009) (cleiton)
- `0725c72` chore: sincroniza poetry.lock com pynfse 7b375c7 (NT 009 Fase 1) (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 3 arquivo(s)
- **Backend (API, Serviços & Banco)**: 7 arquivo(s)
- **Documentação**: 2 arquivo(s)
- **Frontend SPA**: 8 arquivo(s)
- **CI/CD & Automação**: 2 arquivo(s)
- **Testes Automatizados**: 3 arquivo(s)

## v0.7.1 (2026-12-03)

Comparativo a partir de `v0.7.0`.

### Destaques

Corrige navegação dos botões do guia de onboarding (App.showPage) e adiciona teste automático de handlers App.* do frontend.

### Correções e Estabilidade

- `d416cfb` fix: corrige navegação dos botões do guia de onboarding para usar App.showPage (cleiton)

### Testes e Qualidade

- `dd3dd1a` test: adiciona validação automática de handlers App.* do frontend e torna regra obrigatória no AGENTS.md (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 1 arquivo(s)
- **Frontend SPA**: 1 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)

## v0.7.0 (2026-12-03)

Comparativo a partir de `v0.6.0`.

### Destaques

Emissão completa de NFS-e via Portal Nacional para MEI sem certificado A1, fila explícita de rascunhos e reenvio automático com backoff exponencial, termômetro de limite anual MEI/Simples, pacote mensal do contador (ZIP e e-mail) + WhatsApp, onboarding 60s com Modo Solo/Escritório, backup automático agendado e backup cifrado AES-256-GCM (.nfsebak).

### Novas Funcionalidades

- `3b9199e` feat: adiciona backup cifrado com senha AES-256-GCM (.nfsebak) e restauração protegida (cleiton)
- `bb93f93` feat: adiciona termômetro MEI/Simples, pacote do contador ZIP/e-mail, WhatsApp, onboarding 60s e backup automático (cleiton)
- `b4d7f44` feat: adiciona fila explícita de rascunhos e reenvio automático na emissão individual (cleiton)
- `e254b21` feat: integra emissão de NFS-e completa via Portal Nacional para MEI sem certificado A1 (cleiton)

### Resumo por Camada

- **Backend (API, Serviços & Banco)**: 15 arquivo(s)
- **Frontend SPA**: 11 arquivo(s)
- **Raiz & Configuração**: 1 arquivo(s)
- **Testes Automatizados**: 3 arquivo(s)

## v0.6.0 (2026-12-03)

Comparativo a partir de `v0.5.3`.

### Destaques

Redesenho completo Material Design 3 com tabelas mobile em cards responsivos, simplificação das 7 telas, grupos/importação com prévia de tomadores, conferência de lacunas DPS, estorno em lote (e101101), diagnóstico LGPD (ZIP) e locação de imóveis (LC 214/2025).

### Novas Funcionalidades

- `c1933b1` feat: redesenha telas com Material Design 3, tabelas mobile em cards e equipe NFSe Design Studio (cleiton)
- `868034c` feat: implementa tomadores em massa/grupos, conferência DPS, estorno em lote, diagnóstico LGPD, locação LC 214/2025 e tour visual (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 2 arquivo(s)
- **Backend (API, Serviços & Banco)**: 12 arquivo(s)
- **Documentação**: 2 arquivo(s)
- **Frontend SPA**: 25 arquivo(s)
- **CI/CD & Automação**: 1 arquivo(s)
- **Testes Automatizados**: 4 arquivo(s)

## v0.5.3 (2026-12-01)

Comparativo a partir de `v0.5.2`.

### Destaques

Corrige visualização embutida de DANFSe sob CSP estrita no Web/Docker e App Desktop Tauri (libera frame-src/object-src/connect-src blob:, ativa PDF.js com isEvalSupported: false e fallback sem worker) e corrige sintaxe YAML da linha 64 no workflow ci.yml.

### Correções e Estabilidade

- `2929bf8` fix: corrige YAML da linha 64 no ci.yml e libera CSP blob/isEvalSupported=false para o visualizador DANFSe (cleiton)

### Resumo por Camada

- **CI/CD & Automação**: 1 arquivo(s)
- **Frontend SPA**: 2 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)
- **Desktop Tauri & Empacotamento**: 1 arquivo(s)

## v0.5.2 (2026-12-01)

Comparativo a partir de `v0.5.1`.

### Destaques

Corrige HTTP 500 opaco no login em servidores com chaves antigas/placeholder (agora HTTP 503 acionável sem commit falso), adiciona diagnóstico de chaves no startup, suporte a rotação sem perda de dados (NFSE_LEGACY_ENCRYPTION_KEY + manage.py generate-keys/rotate-keys) e destaca instalador macOS (.dmg) no README.

### Correções e Estabilidade

- `5631248` fix: trata chaves fracas de servidor com HTTP 503 acionável, suporte a rotação sem perda de dados e badge macOS no README (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 2 arquivo(s)
- **Backend (API, Serviços & Banco)**: 3 arquivo(s)
- **Documentação**: 1 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)

## v0.5.1 (2026-12-01)

Comparativo a partir de `v0.4.0`.

### Destaques

Corrige a experiência de atualização no aplicativo Desktop Tauri (especialmente AppImage no Linux/WebKitGTK): habilita comandos nativos Rust (open_release_url via xdg-open/open/rundll32, open_local_folder e install_desktop_update 1-clique com minisign), adiciona download assistido com barra de progresso direto para ~/Downloads e chmod +x automático no .AppImage, e filtra a interface para destacar apenas o instalador do sistema atual sem misturar instruções de Docker.

### Novas Funcionalidades

- `a2147a2` feat: publica release v0.5.0 — Frontend 100% offline (Chart.js, Flatpickr, PDF.js e fontes Outfit/Je... (cleiton)
- `700662a` feat: torna frontend 100% offline, adiciona sessão HttpOnly, busca Ctrl+K, paginação server-side e build macOS/Windows Code Signing (cleiton)
- `e667d34` feat: endurece segurança AppSec (chaves fail-closed, cifragem .pfx, rate-limit, revogação JWT e auditor CI) (cleiton)
- `1d5e6ff` feat: adiciona renderizador offline PDF.js com zoom no visualizador embutido de DANFSe (compatível com Tauri Linux WebKitGTK) (cleiton)
- `07ede7d` feat: adiciona configuração de SMTP padrão pela interface exclusiva do app Desktop Tauri (cleiton)

### Correções e Estabilidade

- `316374b` fix: corrige atualização nativa no Tauri Desktop (updater 1-clique, download assistido com progresso em Downloads e abertura de links no WebKitGTK) (cleiton)

### Infraestrutura, Build e CI/CD

- `912c9c7` chore: publica release v0.4.2 — Hardening completo de segurança AppSec (chaves fail-closed em servido... (cleiton)
- `c350931` ci: usa datetime.timezone.utc no publish-updater-manifest (compatível com Python 3.10 no ubuntu-22.04) (cleiton)
- `c69913a` chore: publica release v0.4.1 — Configuração de SMTP padrão do escritório pela interface exclusiva do... (cleiton)
- `719d31a` ci: propaga secrets para desktop-installers com secrets: inherit no auto-release (cleiton)

### Documentação

- `9e45060` docs: atualiza documentação completa e README para a v0.5.0 (AppSec, offline, HttpOnly, Ctrl+K, paginação e macOS) (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 7 arquivo(s)
- **CI/CD & Automação**: 4 arquivo(s)
- **Backend (API, Serviços & Banco)**: 20 arquivo(s)
- **Documentação**: 6 arquivo(s)
- **Frontend SPA**: 30 arquivo(s)
- **Testes Automatizados**: 10 arquivo(s)
- **Desktop Tauri & Empacotamento**: 7 arquivo(s)

## v0.5.0 (2026-12-01)

Comparativo a partir de `v0.4.0`.

### Destaques

Frontend 100% offline (Chart.js, Flatpickr, PDF.js e fontes Outfit/JetBrains Mono empacotados em vendor/ com CSP restrita a 'self'), sessão Web via Cookie HttpOnly; SameSite=Lax com defesa anti-CSRF e suporte híbrido Bearer para Tauri/MCP, Command Palette global (Ctrl+K) com RBAC, paginação server-side + busca em Notas Fiscais, hardening AppSec completo (.pfx cifrado em repouso, chaves fail-closed, rate-limit 429, revogação JWT) e build macOS (.dmg) + suporte a Windows Code Signing no CI.

### Novas Funcionalidades

- `700662a` feat: torna frontend 100% offline, adiciona sessão HttpOnly, busca Ctrl+K, paginação server-side e build macOS/Windows Code Signing (cleiton)
- `e667d34` feat: endurece segurança AppSec (chaves fail-closed, cifragem .pfx, rate-limit, revogação JWT e auditor CI) (cleiton)
- `1d5e6ff` feat: adiciona renderizador offline PDF.js com zoom no visualizador embutido de DANFSe (compatível com Tauri Linux WebKitGTK) (cleiton)
- `07ede7d` feat: adiciona configuração de SMTP padrão pela interface exclusiva do app Desktop Tauri (cleiton)

### Infraestrutura, Build e CI/CD

- `912c9c7` chore: publica release v0.4.2 — Hardening completo de segurança AppSec (chaves fail-closed em servido... (cleiton)
- `c350931` ci: usa datetime.timezone.utc no publish-updater-manifest (compatível com Python 3.10 no ubuntu-22.04) (cleiton)
- `c69913a` chore: publica release v0.4.1 — Configuração de SMTP padrão do escritório pela interface exclusiva do... (cleiton)
- `719d31a` ci: propaga secrets para desktop-installers com secrets: inherit no auto-release (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 7 arquivo(s)
- **CI/CD & Automação**: 4 arquivo(s)
- **Backend (API, Serviços & Banco)**: 20 arquivo(s)
- **Documentação**: 3 arquivo(s)
- **Frontend SPA**: 30 arquivo(s)
- **Testes Automatizados**: 9 arquivo(s)
- **Desktop Tauri & Empacotamento**: 5 arquivo(s)

## v0.4.2 (2026-12-01)

Comparativo a partir de `v0.4.0`.

### Destaques

Hardening completo de segurança AppSec (chaves fail-closed em servidor e únicas 0600 no Desktop, cifragem em repouso de certificados .pfx com limpeza efêmera em /dev/shm, rate-limit HTTP 429, revogação JWT via token_version, proteção anti-Path-Traversal/Zip-Slip/XXE/SSRF/DOM-XSS, headers/CSP no Nginx e Tauri, container não-root e auditor AppSec no CI), visualizador DANFSe offline com PDF.js + zoom (compatível com Tauri Linux WebKitGTK) e correção do manifesto latest.json do auto-updater.

### Novas Funcionalidades

- `e667d34` feat: endurece segurança AppSec (chaves fail-closed, cifragem .pfx, rate-limit, revogação JWT e auditor CI) (cleiton)
- `1d5e6ff` feat: adiciona renderizador offline PDF.js com zoom no visualizador embutido de DANFSe (compatível com Tauri Linux WebKitGTK) (cleiton)
- `07ede7d` feat: adiciona configuração de SMTP padrão pela interface exclusiva do app Desktop Tauri (cleiton)

### Infraestrutura, Build e CI/CD

- `c350931` ci: usa datetime.timezone.utc no publish-updater-manifest (compatível com Python 3.10 no ubuntu-22.04) (cleiton)
- `c69913a` chore: publica release v0.4.1 — Configuração de SMTP padrão do escritório pela interface exclusiva do... (cleiton)
- `719d31a` ci: propaga secrets para desktop-installers com secrets: inherit no auto-release (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 7 arquivo(s)
- **CI/CD & Automação**: 4 arquivo(s)
- **Backend (API, Serviços & Banco)**: 20 arquivo(s)
- **Documentação**: 3 arquivo(s)
- **Frontend SPA**: 12 arquivo(s)
- **Testes Automatizados**: 9 arquivo(s)
- **Desktop Tauri & Empacotamento**: 4 arquivo(s)

## v0.4.1 (2026-12-01)

Comparativo a partir de `v0.4.0`.

### Destaques

Configuração de SMTP padrão do escritório pela interface exclusiva do app Desktop Tauri (com presets Gmail/Outlook/Zoho/Locaweb/Hostinger, teste de conexão e senha cifrada AES/Fernet) e propagação de secrets (secrets: inherit) para assinatura do Tauri Updater no CI

### Novas Funcionalidades

- `07ede7d` feat: adiciona configuração de SMTP padrão pela interface exclusiva do app Desktop Tauri (cleiton)

### Infraestrutura, Build e CI/CD

- `719d31a` ci: propaga secrets para desktop-installers com secrets: inherit no auto-release (cleiton)

### Resumo por Camada

- **CI/CD & Automação**: 1 arquivo(s)
- **Backend (API, Serviços & Banco)**: 8 arquivo(s)
- **Documentação**: 2 arquivo(s)
- **Frontend SPA**: 4 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)

## v0.4.0 (2026-12-01)

Comparativo a partir de `v0.3.1`.

### Destaques

Virada RFB V0074 (07/12/2026 - 417 NBS) com cruzamento Anexo VIII x Calculadora RFB, Dashboard Emissão vs. Competência + comparativo anual YoY + Modo Privacidade, Relatório Mensal em PDF, Visualizador embutido de DANFSe, Templates personalizáveis de E-mail, Lotes Recorrentes em 1 Clique (API/UI/MCP), Backup & Restauração 1-clique (.zip portátil) e infraestrutura de Tauri Updater assinado + fallback de instaladores

### Novas Funcionalidades

- `5ba8110` feat: adiciona virada RFB V0074 (07/12), dashboard YoY/PDF, DANFSe embutida, lotes recorrentes, backup 1-clique e Tauri updater (cleiton)

### Resumo por Camada

- **CI/CD & Automação**: 1 arquivo(s)
- **Raiz & Configuração**: 4 arquivo(s)
- **Backend (API, Serviços & Banco)**: 14 arquivo(s)
- **Documentação**: 7 arquivo(s)
- **Frontend SPA**: 15 arquivo(s)
- **Testes Automatizados**: 4 arquivo(s)
- **Desktop Tauri & Empacotamento**: 4 arquivo(s)

## v0.3.1 (2026-11-30)

Comparativo a partir de `v0.3.0`.

### Destaques

Servidor MCP oficial (stdio e streamable-http com 35 tools e travas fiscais fail-closed), cálculo gTribSN do Simples Nacional (NT 2026.005) e vigência nos catálogos RFB, trilha de auditoria (/api/audit-logs), licença AGPL-3.0, CI completo com trava anti-drift do pynfse e documentação atualizada.

### Novas Funcionalidades

- `74211bf` feat: adiciona servidor MCP oficial, atualiza documentação e corrige schema de clientes A1 (cleiton)
- `36d4b6a` feat: adiciona cálculo do Simples Nacional e vigência nos catálogos (cleiton)
- `d680328` feat: adiciona licenca AGPL-3.0, trilha de auditoria, SSoT de emissao e sync honesto (cleiton)

### Infraestrutura, Build e CI/CD

- `632cd78` ci: adiciona pipeline completo e bloqueia drift do pynfse (cleiton)

### Melhorias Gerais

- `fa23ddd` chore: ajusta layout dos filtros de auditoria e controles de autenticação (cleiton)

### Resumo por Camada

- **CI/CD & Automação**: 2 arquivo(s)
- **Raiz & Configuração**: 12 arquivo(s)
- **Backend (API, Serviços & Banco)**: 24 arquivo(s)
- **Documentação**: 6 arquivo(s)
- **Frontend SPA**: 6 arquivo(s)
- **Testes Automatizados**: 7 arquivo(s)
- **Desktop Tauri & Empacotamento**: 2 arquivo(s)

## v0.3.0 (2026-11-24)

Comparativo a partir de `v0.2.4`.

### Destaques

Isolamento multi-empresa (User <-> Client), auditoria de autoria/ambiente, exclusao de contingencia do Dashboard, novas telas Equipe e Ajuda & Suporte e correcao Mermaid v11 nos docs.

### Novas Funcionalidades

- `2ba63fd` feat: isola empresas por usuario, separa Equipe e Ajuda e adiciona auditoria (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 4 arquivo(s)
- **Backend (API, Serviços & Banco)**: 16 arquivo(s)
- **Documentação**: 5 arquivo(s)
- **Frontend SPA**: 13 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)

## v0.2.4 (2026-11-19)

Comparativo a partir de `v0.2.3`.

### Destaques

Melhora diagnostico SMTP e padrao de commits na release

### Resumo por Camada

- **Raiz & Configuração**: 2 arquivo(s)
- **Backend (API, Serviços & Banco)**: 1 arquivo(s)
- **CI/CD & Automação**: 1 arquivo(s)
- **Testes Automatizados**: 2 arquivo(s)

## v0.2.3 (2026-11-19)

Comparativo a partir de `v0.2.2`.

### Destaques

Fallback de paths legados, erros reais de download, limpeza local de notas e seletor de competencia no Tauri

### Documentação

- `9e52d30` docs: documenta comando unificado manage.py release (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 1 arquivo(s)
- **Backend (API, Serviços & Banco)**: 4 arquivo(s)
- **Documentação**: 1 arquivo(s)
- **Frontend SPA**: 5 arquivo(s)
- **Testes Automatizados**: 3 arquivo(s)

## v0.2.2 (2026-11-19)

Comparativo a partir de `v0.2.1`.

### Destaques

Restricao de save_path de clientes para admin/subpastas validas, espelhamento local de downloads no navegador (File System Access API), ajuste de status na aba Sobre e comando unificado manage.py release.

### Resumo por Camada

- **Backend (API, Serviços & Banco)**: 1 arquivo(s)
- **Frontend SPA**: 8 arquivo(s)
- **Raiz & Configuração**: 1 arquivo(s)
- **CI/CD & Automação**: 1 arquivo(s)
- **Testes Automatizados**: 1 arquivo(s)

## v0.2.1 (2026-11-19)

Comparativo a partir de `v0.1.0`.

### Destaques

Design mobile Material Design 3 (Bottom Sheet para selects e tabelas compactas), alinhamento dos botoes e escala tipografica da emissao, exibicao completa da chave NFS-e nas tabelas, fallback do changelog local, metadados/atalhos/descricoes dos instaladores desktop (Windows/Linux) e correcao do lock distribuido no PostgreSQL.

### Novas Funcionalidades

- `932313c` feat: adiciona sincronização de catálogos oficiais e endpoint NBS (cleiton)
- `81c8175` feat: adiciona storage portável e automação de versionamento (cleiton)
- `f8ffca4` feat: adiciona relatório por competência e aprimora ações de notas fiscais (cleiton)
- `7f3c7c3` feat: adiciona autenticação JWT, migrações e ações ADN para notas fiscais (cleiton)
- `61f73be` feat: adiciona criptografia de credenciais e conversão de HTML em XML/PDF (cleiton)
- `081ea47` feat: adiciona fluxos de trabalho do GitHub Actions para lançamento automatizado e implantação de documentação (cleiton)
- `8a8aaba` feat: geração local de PDF a partir de XML para notas fiscais e ajustes no download (cleiton)

### Refatoração e Performance

- `1a7c5b8` refactor: ajuste nas propriedades de grid para o portal de autenticação (cleiton)
- `6c04c35` refactor: simplificação do download de arquivos e melhorias gerais (cleiton)
- `b370a93` refactor: alteração de "Notes" para "Invoices" (cleiton)

### Infraestrutura, Build e CI/CD

- `edc9acf` chore: ajusta build de instaladores desktop e dados do sidecar (cleiton)
- `664c261` chore: ajusta testes de downloads e concorrência do lock distribuído (cleiton)
- `4fa81a1` chore: adiciona changelog e automação de instaladores desktop (cleiton)
- `0c7711a` chore: atualiza lockfile e dependência do emissor NFSe (cleiton)
- `fd45c03` chore: aprimora responsividade do frontend e adiciona menu lateral expansível (cleiton)
- `ccffc1f` chore: ajusta layout de campos da emissão e adiciona demo ao README (cleiton)
- `17a1a91` chore: adiciona dependências ARM no Docker do backend e documenta Raspberry Pi (cleiton)
- `2600cbe` chore: adiciona dependências ARM no Docker do backend e documenta Raspberry Pi (cleiton)
- `fc208f9` chore: ajusta diretórios de migrações no Docker do backend (cleiton)
- `84ce95f` chore: atualiza cópia de assets no Dockerfile do frontend (cleiton)
- `90d1992` chore: adiciona Docker para backend e ajusta máscara de CPF/CNPJ (cleiton)
- `c5a7054` chore: adição de scripts para sincronização de versão e release (cleiton)

### Testes e Qualidade

- `2d77110` test: adiciona cobertura para conversão de notas, credenciais e exclusão de clientes (cleiton)

### Documentação

- `e63ed3f` docs: corrige diagramas Mermaid e contagem de routers REST (cleiton)
- `f77ba52` docs: corrige descrição do site no MkDocs (cleiton)
- `b4d4c3d` docs: atualização da arquitetura para PostgreSQL, Docker e backend app (cleiton)
- `8d92f88` docs: atualização do README com imagens e descrição aprimorada (cleiton)

### Melhorias Gerais

- `c3803af` chore: atualiza metadados dos instaladores desktop e layout da emissão (cleiton)
- `e055274` chore: ajusta liberação do lock distribuído PostgreSQL (cleiton)
- `bde1053` chore: aprimora responsividade mobile e custom select em bottom sheet (cleiton)
- `c2dfd5e` chore: ajusta responsividade da topbar e abas da emissão (cleiton)
- `5820d96` chore: aprimora responsividade de tabelas, dashboard e emissão (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 15 arquivo(s)
- **CI/CD & Automação**: 6 arquivo(s)
- **Backend (API, Serviços & Banco)**: 55 arquivo(s)
- **Documentação**: 21 arquivo(s)
- **Frontend SPA**: 42 arquivo(s)
- **Testes Automatizados**: 14 arquivo(s)
- **Desktop Tauri & Empacotamento**: 17 arquivo(s)

## v0.2.0 (2026-11-18)

Comparativo a partir de `v0.1.0`.

### Destaques

Suporte multiusuário com gestão de operadores (Admin/Operador), banco centralizado PostgreSQL, locks transacionais de DPS/Lote/Scheduler, compatibilidade Windows Server/WTS no Desktop Tauri, envio de suporte por E-mail+Telegram e scripts/CI para instaladores Windows (.exe/.msi) e Linux (.deb/.AppImage).

### Novas Funcionalidades

- `f8ffca4` feat: adiciona relatório por competência e aprimora ações de notas fiscais (cleiton)
- `7f3c7c3` feat: adiciona autenticação JWT, migrações e ações ADN para notas fiscais (cleiton)
- `61f73be` feat: adiciona criptografia de credenciais e conversão de HTML em XML/PDF (cleiton)
- `081ea47` feat: adiciona fluxos de trabalho do GitHub Actions para lançamento automatizado e implantação de documentação (cleiton)
- `8a8aaba` feat: geração local de PDF a partir de XML para notas fiscais e ajustes no download (cleiton)

### Refatoração e Performance

- `1a7c5b8` refactor: ajuste nas propriedades de grid para o portal de autenticação (cleiton)
- `6c04c35` refactor: simplificação do download de arquivos e melhorias gerais (cleiton)
- `b370a93` refactor: alteração de "Notes" para "Invoices" (cleiton)

### Infraestrutura, Build e CI/CD

- `fd45c03` chore: aprimora responsividade do frontend e adiciona menu lateral expansível (cleiton)
- `ccffc1f` chore: ajusta layout de campos da emissão e adiciona demo ao README (cleiton)
- `17a1a91` chore: adiciona dependências ARM no Docker do backend e documenta Raspberry Pi (cleiton)
- `2600cbe` chore: adiciona dependências ARM no Docker do backend e documenta Raspberry Pi (cleiton)
- `fc208f9` chore: ajusta diretórios de migrações no Docker do backend (cleiton)
- `84ce95f` chore: atualiza cópia de assets no Dockerfile do frontend (cleiton)
- `90d1992` chore: adiciona Docker para backend e ajusta máscara de CPF/CNPJ (cleiton)
- `c5a7054` chore: adição de scripts para sincronização de versão e release (cleiton)

### Testes e Qualidade

- `2d77110` test: adiciona cobertura para conversão de notas, credenciais e exclusão de clientes (cleiton)

### Documentação

- `e63ed3f` docs: corrige diagramas Mermaid e contagem de routers REST (cleiton)
- `f77ba52` docs: corrige descrição do site no MkDocs (cleiton)
- `b4d4c3d` docs: atualização da arquitetura para PostgreSQL, Docker e backend app (cleiton)
- `8d92f88` docs: atualização do README com imagens e descrição aprimorada (cleiton)

### Melhorias Gerais

- `c2dfd5e` chore: ajusta responsividade da topbar e abas da emissão (cleiton)
- `5820d96` chore: aprimora responsividade de tabelas, dashboard e emissão (cleiton)

### Resumo por Camada

- **Raiz & Configuração**: 14 arquivo(s)
- **CI/CD & Automação**: 6 arquivo(s)
- **Backend (API, Serviços & Banco)**: 56 arquivo(s)
- **Documentação**: 21 arquivo(s)
- **Frontend SPA**: 42 arquivo(s)
- **Testes Automatizados**: 14 arquivo(s)
- **Desktop Tauri & Empacotamento**: 6 arquivo(s)

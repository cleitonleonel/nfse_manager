# ⚙️ Instalação e Execução

O **NFSe Manager Pro** pode ser executado tanto de forma totalmente containerizada com **Docker e Docker Compose** quanto localmente com **Poetry + Uvicorn** ou como aplicativo **Desktop Tauri**.

---

## 1. Clonar o Repositório

```bash
git clone https://github.com/cleitonleonel/nfse_manager.git
cd nfse_manager
```

---

## 2. Variáveis de Ambiente (`.env`)

Na raiz do projeto há um arquivo `.env.example`. Se desejar alterar credenciais ou portas, copie-o para `.env`:

```bash
cp .env.example .env
```

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `POSTGRES_DB` | `nfse_db` | Nome do banco PostgreSQL |
| `POSTGRES_USER` | `nfse_user` | Usuário do PostgreSQL |
| `POSTGRES_PASSWORD` | **Obrigatória** no Docker | Senha forte do PostgreSQL (definida no `.env`) |
| `POSTGRES_HOST` | `localhost` (local) / `database` (Docker) | Host do banco de dados |
| `POSTGRES_PORT` | `5434` (`127.0.0.1`) | Porta exposta em loopback no host para o PostgreSQL |
| `DATABASE_URL` | `postgresql+psycopg2://...` | URI de conexão SQLAlchemy |
| `BACKEND_PORT` | `8000` (`127.0.0.1`) | Porta HTTP do Backend FastAPI |
| `FRONTEND_PORT` | `3000` | Porta HTTP do Frontend Nginx |
| `NFSE_ENCRYPTION_KEY` | **Obrigatória** em modo `server` (gerada por instalação no Desktop/local) | Chave simétrica para criptografia em repouso das senhas e arquivos `.pfx` (AES/Fernet) — gere com `python manage.py generate-keys` |
| `NFSE_LEGACY_ENCRYPTION_KEY` | Vazio | Chave anterior usada apenas para leitura durante a rotação sem perda de dados (`python manage.py rotate-keys`) |
| `JWT_SECRET_KEY` | **Obrigatória** no Docker (separada por domínio da chave do banco) | Chave secreta para assinatura de tokens JWT (`HS256`) dos operadores |
| `NFSE_ENCRYPT_PFX_AT_REST` | `1` | Cifra os arquivos `.pfx` em repouso (envelope Fernet + `chmod 0600`) |
| `NFSE_CORS_ORIGINS` | Origens locais + Tauri | Lista de origens CORS permitidas separadas por vírgula (sem wildcard `*`) |
| `NFSE_ENABLE_DOCS` | `0` em `server` (`1` local/desktop) | Controla a exposição de `/docs`, `/redoc` e `/openapi.json` |
| `NFSE_DATA_DIR` | `backend/` (ou `%PROGRAMDATA%\NFSeManager` no binário frozen Windows) | Diretório raiz compartilhado para certificados e downloads (ex.: share UNC `\\SERVIDOR\NFSeData`) |
| `NFSE_CERTS_DIR` | `{NFSE_DATA_DIR}/certificados` | Diretório dedicado para armazenamento dos certificados `.pfx` |
| `NFSE_DOWNLOADS_DIR` | `{NFSE_DATA_DIR}/downloads` | Diretório dedicado para XMLs, PDFs e lotes ZIP |
| `NFSE_CATALOGS_DIR` | `{NFSE_DATA_DIR}/catalogs` | Cache compartilhado gravável dos catálogos oficiais sincronizados (`V0074`, NBS, `cClassTrib`, Anexos VII/VIII) |
| `NFSE_DEPLOYMENT_MODE` | Auto-detectado | Modo exibido no diagnóstico (`server`, `desktop`, `local`) |
| `NFSE_SCHEDULER_MODE` | `auto` | Controle do worker de contingência (`auto`, `leader` ou `disabled`) |
| `NFSE_ALLOW_PUBLIC_REGISTER` | `0` | Padrão fechado após o 1º admin (`1` reabre auto-cadastro público) |
| `NFSE_ALLOW_OPERATOR_CREATE_CLIENT` | `0` em `server` (`1` local/desktop) | Define se usuários não-admin podem cadastrar novas empresas |
| `NFSE_MIN_PASSWORD_LENGTH` | `8` | Tamanho mínimo de senha de operadores (piso 8) |
| `NFSE_AUTH_RATE_LIMIT_MAX` | `10` (janela `300s`) | Proteção anti-força bruta (HTTP `429`) em login/registro |
| `NFSE_ALLOW_PRIVATE_SMTP` | `0` | Bloqueia SSRF em `smtp_host` apontando para loopback/rede privada (`1` libera relay interno) |
| `NFSE_COOKIE_SECURE` | Auto (`1` em HTTPS, `0` em HTTP local) | Força o atributo `Secure` no cookie `HttpOnly` de sessão Web (`nfse_session`) |
| `NFSE_DISABLE_SELF_UPDATE` | `1` no Docker/frozen (`0` local) | Desabilita auto-atualização via GitHub na UI (`403`) em servidores gerenciados / WTS |
| `DEFAULT_SMTP_*` | Vazio (`PORT=587`, `TLS=1`) | Credenciais SMTP padrão do sistema (envio de NFS-e sem SMTP próprio e notificações de suporte) |
| `SUPPORT_EMAIL_TO` | `cleiton.leonel@gmail.com` | Destinatário das mensagens enviadas pelo formulário de Suporte & Feedback |
| `SUPPORT_TELEGRAM_BOT_TOKEN` | Vazio | Token do bot Telegram (`@BotFather`) para encaminhar mensagens de suporte |
| `SUPPORT_TELEGRAM_CHAT_ID` | `@cleitonLC` | `chat_id` numérico (para DM privada após `/start`) ou canal/grupo de destino no Telegram |

> 🔒 **Dica de Segurança e Upgrade sem Perda de Dados:** Em produção, gere chaves criptográficas fortes executando `python manage.py generate-keys` e configure `NFSE_ENCRYPTION_KEY` e `JWT_SECRET_KEY` no `.env` (valores de exemplo contendo `change_in_production` ou `coloque_aqui` são rejeitados em modo servidor com HTTP `503`). Se você estiver atualizando um servidor já existente que possuía senhas/certificados cifrados com uma chave antiga, informe a chave antiga em `NFSE_LEGACY_ENCRYPTION_KEY`, defina a nova chave forte em `NFSE_ENCRYPTION_KEY`, rode `python manage.py rotate-keys` e depois remova `NFSE_LEGACY_ENCRYPTION_KEY`. Em ambientes multiusuário (escritórios contábeis), mantenha `NFSE_ALLOW_PUBLIC_REGISTER=0`, `NFSE_ALLOW_OPERATOR_CREATE_CLIENT=0` e `DB_FALLBACK_SQLITE=0` após criar o administrador inicial.

---

## 3. Executando com Docker Compose (Recomendado)

A arquitetura Docker do projeto é modular: cada camada possui seu próprio `Dockerfile` e `docker-compose.yml` (`database/`, `backend/` e `frontend/`), enquanto o `docker-compose.yml` da raiz utiliza `include` para orquestrar todos os serviços juntos.

=== "Subir Stack Completa (Raiz)"

    ```bash
    # Sobe PostgreSQL + Backend FastAPI + Frontend Nginx
    docker compose up -d --build

    # Acompanhar logs
    docker compose logs -f
    ```

=== "Subir Camadas Individualmente"

    ```bash
    # 1. Apenas o Banco de Dados (PostgreSQL 16)
    docker compose -f database/docker-compose.yml up -d --build

    # 2. Apenas o Backend (FastAPI)
    docker compose -f backend/docker-compose.yml up -d --build

    # 3. Apenas o Frontend (Nginx SPA)
    docker compose -f frontend/docker-compose.yml up -d --build
    ```

### Persistência de Dados no Docker

- **Banco de Dados**: persistido no volume nomeado `nfse_postgres_data`.
- **Certificados Digitais A1 (`.pfx`)**: persistidos em `backend/certificados/`.
- **XMLs, PDFs e Lotes ZIP**: persistidos em `backend/downloads/`.

!!! tip "Raspberry Pi / ARM (`arm64` vs `armhf`)"
    O `backend/Dockerfile` inclui `libffi-dev`, `libssl-dev`, `pkg-config`, `libjpeg-dev`, `libfreetype-dev` e instala automaticamente `rustc`/`cargo` quando detecta ambiente 32-bit (`armhf`). Ainda assim, recomenda-se usar **Raspberry Pi OS 64-bit (`arm64`/`aarch64`)**, pois há *wheels* pré-compilados no PyPI e o build é muito mais rápido.

---

## 4. Executando Localmente com Poetry

Para desenvolvimento local do Python/FastAPI:

1. **Inicie o container do PostgreSQL**:
   ```bash
   docker compose -f database/docker-compose.yml up -d
   ```
2. **Instale as dependências com Poetry**:
   ```bash
   poetry install --with dev
   ```
3. **Suba o servidor web**:
   ```bash
   ./run_web.sh
   ```
   Ou diretamente com Uvicorn apontando `--app-dir backend` para o pacote `app`:
   ```bash
   poetry run python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --reload
   ```

!!! tip "Importações no Backend"
    O diretório `backend/` é a raiz do Python (`PYTHONPATH=backend`), portanto todos os imports internos utilizam o pacote `app` (`from app.models import ...`, `from app.database import ...`, `from app.services.adn_service import AdnService`).

---

## 5. Visualizando e Gerando a Documentação (MkDocs)

Para rodar o servidor local da documentação com live-reload ou gerar o pacote estático do GitHub Pages:

```bash
# Servidor local em http://127.0.0.1:8001
poetry run mkdocs serve -a 127.0.0.1:8001

# Gerar site estático na pasta site/
poetry run mkdocs build --strict
```


---

## 6. Instaladores Desktop (Windows, Linux & macOS) e Code Signing

O workflow [`.github/workflows/desktop-installers.yml`](https://github.com/cleitonleonel/nfse_manager/blob/master/.github/workflows/desktop-installers.yml) compila automaticamente a cada tag `v*` os instaladores nativos Tauri + sidecar Python 100% offline:

- **Windows (`x86_64`):** `.exe` (NSIS) e `.msi` (WiX)
- **Linux (`x86_64`):** `.deb` e `.AppImage`
- **macOS (`aarch64`):** `.dmg` e `.app.tar.gz` (com `latest.json` do updater)

Para ativar **Code Signing no Windows** (eliminando o aviso do SmartScreen *"Editor desconhecido"*), basta cadastrar os seguintes *Secrets* no repositório GitHub (quando ausentes, o build segue normalmente sem assinatura):

- `WINDOWS_CERT_PFX_B64`: arquivo `.pfx` do certificado EV/OV codificado em Base64;
- `WINDOWS_CERT_PASSWORD`: senha do certificado `.pfx`;
- `WINDOWS_TIMESTAMP_URL` *(opcional)*: servidor TSA RFC 3161 (padrão: `http://timestamp.digicert.com`).

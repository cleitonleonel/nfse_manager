# 🖥️ Aplicativo Desktop Nativo (Tauri) & Modo WTS

O diretório `ui/` contém o shell **Tauri (Rust)** que transforma o **NFSe Manager Pro** em um aplicativo desktop nativo para **Linux (`.deb`, `.AppImage`)**, **Windows (`.msi`, `.exe`)** e **macOS (`.dmg`)**, preparado tanto para uso local quanto para operação simultânea em **Windows Server com Área de Trabalho Remota (WTS)**.

---

## 1. Como Funciona

```mermaid
flowchart TB
    subgraph TauriApp["Aplicativo Desktop (ui/)"]
        Tray["System Tray + Janela Nativa (Rust)"]
        Probe["Resolução de URL (auto / remote / sidecar)"]
        WebView["WebView Nativo"]
        Sidecar["Sidecar Binário (server.py empacotado via PyInstaller)"]
    end

    Central["Servidor Central (Windows Service / Docker / Linux)"]

    Tray --> Probe
    Probe -->|"/api/health e / retornam 200"| Central
    Probe -->|"Sem servidor central → porta livre 127.0.0.1:0"| Sidecar
    Tray --> WebView
    WebView --> Central
    WebView --> Sidecar
```

- **Sem duplicação de frontend**: o WebView nativo carrega exatamente a mesma interface SPA servida pelo backend.
- **System Tray integrado**: ao fechar a janela, o aplicativo pode permanecer na bandeja do sistema com ações rápidas (*"Mostrar Janela"* e *"Encerrar NFSe Manager"*), encerrando o sidecar filho ao sair.
- **Conexão inteligente**: em modo `auto`, o app verifica se já existe um servidor completo respondendo HTTP `200` em `/api/health` e `/` antes de iniciar um sidecar próprio. Na tela de login ou em **Sistema**, também é possível apontar a URL do Servidor Central pela interface.

---

## 2. Operação Multiusuário (Windows Server / WTS)

Em escritórios contábeis usando **Windows Server + Terminal Services (WTS)**, vários colaboradores abrem o aplicativo simultaneamente na mesma máquina. Para evitar conflito de porta (`8000`) e garantir acesso à mesma base:

### Ordem de Descoberta da Configuração
1. Variável de ambiente `NFSE_SERVER_URL` (ex.: `http://127.0.0.1:8000` ou `http://servidor-fiscal:8000`).
2. Arquivo global da máquina:
   - **Windows**: `%PROGRAMDATA%\NFSeManager\desktop.json`
   - **Linux**: `/etc/nfse-manager/desktop.json`
3. Arquivo do usuário:
   - **Windows**: `%APPDATA%\br.com.nfse.manager\desktop.json`
   - **Linux**: `$HOME/.config/nfse-manager/desktop.json`

```json title="Exemplo de desktop.json"
{
  "mode": "auto",
  "server_url": "http://127.0.0.1:8000",
  "data_dir": "D:\\NFSeData",
  "disable_scheduler": false
}
```

### Modos Suportados
- **`auto` (padrão)**: sonda `server_url` (ou `http://127.0.0.1:8000`). Se o serviço central já estiver ativo e servindo a interface web, todas as sessões WTS conectam diretamente a ele **sem** subir outro processo Python. Caso contrário, aloca uma porta TCP livre (`127.0.0.1:0`) e sobe um sidecar isolado para aquela sessão.
- **`central` / `remote`**: conecta diretamente ao `server_url` informado, sem iniciar sidecar local.
- **`sidecar`**: força a execução de um sidecar local em porta TCP livre (`--host 127.0.0.1 --port <PORTA>`).

### Parâmetros CLI do `server.py`
- `--host`: endereço de escuta (padrão `0.0.0.0`).
- `--port`: porta TCP (padrão `8000`; use `0` para alocação automática de porta livre).
- `--data-dir`: define `NFSE_DATA_DIR` (banco SQLite fallback, certificados e downloads).
- `--disable-scheduler`: desabilita o worker interno de contingência neste processo (`NFSE_SCHEDULER_MODE=disabled`).

---

## 3. Pré-requisitos de Desenvolvimento & Build

### Linux (Ubuntu / Debian / Pop!_OS)

```bash
sudo apt-get install -y \
  libwebkit2gtk-4.0-dev \
  librsvg2-dev \
  libssl-dev \
  libgtk-3-dev \
  libayatana-appindicator3-dev \
  patchelf
```

Tenha também **Rust (≥ 1.70)**, **Node.js (≥ 18)** e um **Python 3.12+ com biblioteca compartilhada (`--enable-shared`)** para o empacotamento com PyInstaller.

---

## 4. Modo Desenvolvimento

Na raiz do projeto, execute:

```bash
./run_ui.sh
```

Esse script entra em `ui/` e executa `./dev.sh`, que:

1. Verifica se já existe um servidor completo (`/api/health` e `/`) ativo em `http://127.0.0.1:8000`.
2. Se a porta `8000` estiver livre, inicia `python3 server.py --host 127.0.0.1 --port 8000`; se estiver ocupada (por exemplo, por um container Docker *API-only*), aloca uma porta livre automaticamente e exporta `NFSE_SERVER_URL`.
3. Abre a janela nativa do Tauri apontando para a URL ativa.

---

## 5. Build dos Instaladores (Linux, Windows e macOS)

### Linux (`.deb` e `.AppImage`)

```bash
cd ui
./release.sh
```

O script executa:
1. **`./build_sidecar.sh`**: empacota `server.py`, `backend/app`, `frontend/` (incluindo todos os assets offline em `frontend/vendor/`: `PDF.js`, `Chart.js`, `Flatpickr` e fontes `Outfit`/`JetBrains Mono`), `backend/migrations/`, `pyproject.toml` e todas as dependências via PyInstaller para `ui/src-tauri/binaries/server-<target-triple>`.
2. **`npm run tauri build`**: compila o binário Rust e gera os pacotes em `ui/src-tauri/target/release/bundle/deb/` e `appimage/`.

### Windows (`.msi` e `.exe` NSIS) & Code Signing

No Windows (PowerShell), execute:

```powershell
.\ui\release.ps1
```

Isso executa `.\ui\build_sidecar.ps1` (gerando `server-x86_64-pc-windows-msvc.exe`) e `npm run tauri build`, produzindo os instaladores em `ui\src-tauri\target\release\bundle\msi\` e `nsis\`. Para assinatura digital (Code Signing) no CI, basta configurar os secrets `WINDOWS_CERT_PFX_B64`, `WINDOWS_CERT_PASSWORD` e opcionalmente `WINDOWS_TIMESTAMP_URL`.

### macOS (`.dmg` e `.app.tar.gz`)

No macOS (Apple Silicon `aarch64`), `./ui/build_sidecar.sh` detecta automaticamente o target triple (`aarch64-apple-darwin`) e `npm run tauri build` utiliza o ícone `ui/src-tauri/icons/icon.icns`, gerando o instalador `.dmg` e o pacote `.app.tar.gz` para o updater (`darwin-aarch64`).

> 💡 **Build automático na nuvem**: o workflow [`.github/workflows/desktop-installers.yml`](https://github.com/cleitonleonel/nfse_manager/blob/master/.github/workflows/desktop-installers.yml) compila os instaladores para **Linux**, **Windows** e **macOS** automaticamente via GitHub Actions, com política CSP restrita em `ui/src-tauri/tauri.conf.json` e visualização offline de DANFSe via `PDF.js` (100% compatível com Linux WebKitGTK).

---

## 6. Auto-Update Nativo Assinado (Tauri Updater) & Fallback de Instaladores

O aplicativo Desktop oferece dois modos de atualização seguros:

1. **Fallback Amigável na Tela Sistema & Administração (ativo por padrão)**:
   - Como o self-update de código-fonte é bloqueado em pacotes compilados (`NFSE_DISABLE_SELF_UPDATE=1`), o endpoint `/api/system/check-update` retorna a lista filtrada de instaladores oficiais da última release (`.exe`, `.msi`, `.AppImage`, `.deb`, `.dmg`) e o botão **Verificar Atualizações...** no System Tray direciona para a tela **Sistema**, exibindo links diretos de download sem erros `403`.
2. **Auto-Update Assinado com `minisign` (Opcional via GitHub Secrets)**:
   - O `ui/src-tauri/Cargo.toml` expõe a feature `signed-updater = ["tauri/updater"]` e o `main.rs` encerra automaticamente o sidecar Python (`SidecarState::kill()`) antes de instalar a atualização para evitar bloqueio de arquivo (`server.exe`) no Windows.
   - Para ativar o auto-update nativo assinado no CI:
     1. Gere o par de chaves com `npx @tauri-apps/cli signer generate -w ~/.tauri/nfse_manager.key`.
     2. Cadastre nos Secrets do repositório GitHub: `TAURI_PRIVATE_KEY`, `TAURI_KEY_PASSWORD` e `TAURI_UPDATER_PUBKEY` (conteúdo da chave pública).
     3. Ao publicar uma nova tag `v*`, o workflow `desktop-installers.yml` ativará automaticamente `updater.active = true`, compilará com `--features signed-updater`, assinará os pacotes (`.sig`) e publicará o manifesto `latest.json` na Release.

---

## 7. E-mail / SMTP Padrão do Escritório no App Desktop

No modo **Desktop Tauri standalone** (`deployment_mode == "desktop"`), não é necessário criar ou editar arquivos `.env` manualmente para usar o botão **"Usar envio padrão"** no cadastro de empresas:

- Em **Sistema & Administração → E-mail Padrão do Escritório (App Desktop)** (visível exclusivamente no app Tauri para administradores), é possível escolher um preset rápido (**Gmail**, **Outlook / Office 365**, **Zoho**, **Locaweb**, **Hostinger**), testar a autenticação SMTP na hora e salvar a configuração no banco local (`system_settings`) com a senha criptografada via `AES/Fernet`.
- No servidor central / Docker (`deployment_mode == "server"`), esse card permanece oculto e o comportamento continua sendo controlado pelas variáveis `DEFAULT_SMTP_*` do `.env`.

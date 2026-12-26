import { api, authFetch, getApiBaseUrl } from '../core/api.js';
import { showTaskToast, setTaskProgress, completeTaskToast, failTaskToast, uiAlert, uiConfirm, escapeAttr } from '../core/ui.js';
import { state } from '../core/state.js';

let updatePollTimer = null;

function setDisplay(id, value) {
    const el = document.getElementById(id);
    if (el) el.style.display = value;
}

function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.innerText = value;
}

function setProgress(percent) {
    const bar = document.getElementById('update-progress-bar');
    if (bar) bar.style.width = `${Math.max(0, Math.min(100, percent))}%`;
}

function resetUpdateUi() {
    setDisplay('update-progress-area', 'none');
    setDisplay('btn-download-update', 'none');
    setDisplay('btn-apply-update', 'none');
    setDisplay('btn-check-update', 'inline-flex');
    const assetsBox = document.getElementById('update-release-assets');
    if (assetsBox) {
        assetsBox.style.display = 'none';
        assetsBox.innerHTML = '';
    }
    setText('update-progress-text', 'Aguardando ação...');
    setProgress(0);
    state.updateReady = false;
}

async function invokeTauriCommand(cmd, args = {}) {
    const tauriInvoke = window.__TAURI__?.tauri?.invoke || window.__TAURI__?.invoke;
    if (typeof tauriInvoke !== 'function') return null;
    return tauriInvoke(cmd, args);
}

async function detectDesktopCapabilities() {
    try {
        const res = await invokeTauriCommand('get_desktop_update_capabilities');
        if (res && res.is_tauri) return res;
    } catch (_) {}
    return null;
}

export async function openReleaseUrl(url) {
    const clean = String(url || '').trim();
    if (!clean) return;
    const isTauri = Boolean(window.__TAURI__?.tauri?.invoke || window.__TAURI__?.invoke);
    if (isTauri) {
        try {
            await invokeTauriCommand('open_release_url', { url: clean });
            completeTaskToast('Navegador Aberto', 'A página da release foi aberta no navegador padrão do sistema.', 3500);
            return;
        } catch (err) {
            await uiAlert({
                title: 'Abrir Link no Navegador',
                message: `Não foi possível abrir o navegador automaticamente (${err}). Acesse manualmente:\n${clean}`,
                variant: 'info',
            });
            return;
        }
    }
    const opened = window.open(clean, '_blank', 'noopener,noreferrer');
    if (!opened) {
        window.location.href = clean;
    }
}

export async function openDownloadedFolder(dirPath) {
    const clean = String(dirPath || '').trim();
    if (!clean) return;
    const isTauri = Boolean(window.__TAURI__?.tauri?.invoke || window.__TAURI__?.invoke);
    if (isTauri) {
        try {
            await invokeTauriCommand('open_local_folder', { path: clean });
            return;
        } catch (err) {
            await uiAlert({
                title: 'Pasta do Instalador',
                message: `Instalador salvo em:\n${clean}\n\n(${err})`,
                variant: 'info',
            });
            return;
        }
    }
    await uiAlert({
        title: 'Pasta do Instalador',
        message: `O instalador oficial foi salvo em:\n${clean}`,
        variant: 'info',
    });
}

function pickRecommendedInstaller(assets, hostPlatform, isAppImage) {
    if (!Array.isArray(assets) || assets.length === 0) return null;
    const plat = (hostPlatform || 'linux').toLowerCase();
    const sameOs = assets.filter(a => a.platform === plat);
    if (sameOs.length === 0) return assets[0];

    if (plat === 'linux') {
        if (isAppImage) {
            return sameOs.find(a => a.name.toLowerCase().endsWith('.appimage')) || sameOs[0];
        }
        return sameOs.find(a => a.name.toLowerCase().endsWith('.deb')) || sameOs[0];
    }
    if (plat === 'windows') {
        return sameOs.find(a => a.name.toLowerCase().endsWith('.exe')) || sameOs[0];
    }
    if (plat === 'macos') {
        return sameOs.find(a => a.name.toLowerCase().endsWith('.dmg')) || sameOs[0];
    }
    return sameOs[0];
}

function getInstallGuidanceHtml(filename, savedPath) {
    const lower = String(filename || '').toLowerCase();
    if (lower.endsWith('.appimage')) {
        return `Permissão de execução (<code>chmod +x</code>) já foi aplicada automaticamente. Feche o aplicativo atual e abra o novo AppImage em <code>${escapeAttr(savedPath)}</code>.`;
    }
    if (lower.endsWith('.deb')) {
        return `Instalador Debian salvo em <code>${escapeAttr(savedPath)}</code>. Abra o arquivo ou execute <code>sudo apt install "${escapeAttr(savedPath)}"</code> para atualizar.`;
    }
    if (lower.endsWith('.exe') || lower.endsWith('.msi')) {
        return `Instalador Windows salvo em <code>${escapeAttr(savedPath)}</code>. Execute-o para atualizar mantendo seus dados e certificados.`;
    }
    if (lower.endsWith('.dmg')) {
        return `Imagem macOS salva em <code>${escapeAttr(savedPath)}</code>. Abra o arquivo e arraste o NFSe Manager Pro para Aplicativos.`;
    }
    return `Instalador salvo em <code>${escapeAttr(savedPath)}</code>.`;
}

function renderInstallerCompletedBox(taskRes) {
    const assetsBox = document.getElementById('update-release-assets');
    if (!assetsBox) return;
    const savedPath = taskRes.saved_path || '';
    const savedDir = taskRes.saved_dir || '';
    const filename = taskRes.filename || 'instalador';
    const isTauri = Boolean(window.__TAURI__?.tauri?.invoke || window.__TAURI__?.invoke);

    assetsBox.style.display = 'block';
    assetsBox.innerHTML = `
        <div style="font-size:11px; color:var(--green-text); font-weight:700; text-transform:uppercase; letter-spacing:.04em; margin-bottom:6px;">
            Instalador pronto para uso (v${escapeAttr(taskRes.version || '')})
        </div>
        <div style="font-size:12.5px; color:var(--text); line-height:1.5; margin-bottom:10px;">
            ${getInstallGuidanceHtml(filename, savedPath)}
        </div>
        <div style="display:flex; flex-wrap:wrap; gap:8px;">
            ${savedDir && isTauri ? `<button type="button" class="btn btn-primary btn-sm" id="btn-open-downloaded-folder">Abrir pasta Downloads</button>` : ''}
            ${state.updateInfo?.download_url ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-open-gh-after-dl">Ver Release no GitHub</button>` : ''}
        </div>
    `;

    const btnOpenDir = document.getElementById('btn-open-downloaded-folder');
    if (btnOpenDir) {
        btnOpenDir.addEventListener('click', () => openDownloadedFolder(savedDir));
    }
    const btnGh = document.getElementById('btn-open-gh-after-dl');
    if (btnGh && state.updateInfo?.download_url) {
        btnGh.addEventListener('click', () => openReleaseUrl(state.updateInfo.download_url));
    }
}

export async function installTauriSignedUpdate() {
    const btn = document.getElementById('btn-tauri-auto-update');
    const statusText = document.getElementById('update-status-text');
    try {
        if (btn) {
            btn.disabled = true;
            btn.innerText = 'Baixando e verificando assinatura...';
        }
        setDisplay('update-progress-area', 'block');
        setProgress(35);
        setText('update-progress-text', 'Baixando atualização assinada e validando assinatura digital (minisign)...');
        if (statusText) {
            statusText.innerText = 'Atualização em andamento. O aplicativo será reiniciado automaticamente ao concluir.';
        }
        showTaskToast('Atualizando Aplicativo', 'Baixando e instalando a nova versão assinada...', { autoProgress: true });

        const result = await invokeTauriCommand('install_desktop_update');
        if (result && result.supported === false) {
            failTaskToast('Updater Indisponível', 'Este pacote não possui assinatura automática; use o download assistido abaixo.', 5000);
            setDisplay('update-progress-area', 'none');
            if (state.updateInfo) {
                renderReleaseAssetsFallback(state.updateInfo, { is_tauri: true, signed_updater: false });
            }
            return;
        }
        if (result && result.updated === false) {
            completeTaskToast('Sistema Atualizado', result.message || 'Você já está na versão mais recente.', 4000);
            setProgress(100);
            setText('update-progress-text', result.message || 'Você já está na versão mais recente.');
            return;
        }
        setProgress(100);
        setText('update-progress-text', 'Atualização aplicada! Reiniciando o NFSe Manager Pro...');
        completeTaskToast('Atualização Concluída', 'Reiniciando aplicativo...', 4000);
    } catch (err) {
        const msg = String(err?.message || err || 'Erro desconhecido no updater nativo.');
        failTaskToast('Falha no Auto-Updater', msg, 6000);
        setDisplay('update-progress-area', 'none');
        if (statusText) {
            statusText.innerText = `Não foi possível concluir o auto-update automático (${msg}). Você pode baixar o instalador oficial diretamente abaixo.`;
        }
        if (btn) {
            btn.disabled = false;
            btn.innerText = 'Tentar atualização automática novamente';
        }
    }
}

export async function downloadOfficialInstaller(assetName) {
    const cleanName = String(assetName || '').trim();
    if (!cleanName) return;
    const statusText = document.getElementById('update-status-text');

    try {
        setDisplay('update-progress-area', 'block');
        setProgress(3);
        setText('update-progress-text', `Iniciando download de ${cleanName}...`);
        if (statusText) {
            statusText.innerText = `Baixando instalador oficial ${cleanName} para sua pasta Downloads...`;
        }
        showTaskToast('Baixando Instalador', `Baixando ${cleanName}...`, { progress: 5, autoProgress: false });

        const res = await api('/system/update/download-installer', 'POST', {
            asset_name: cleanName,
        });
        state.updateTask = res.task_id;
        state.updateReady = false;
        startUpdatePoll();
    } catch (e) {
        const msg = e?.message || 'Não foi possível iniciar o download do instalador.';
        failTaskToast('Falha no Download', msg, 5500);
        setDisplay('update-progress-area', 'none');
        await uiAlert({ title: 'Erro ao baixar instalador', message: msg, variant: 'error' });
    }
}

function renderReleaseAssetsFallback(res, desktopCaps = null) {
    const assetsBox = document.getElementById('update-release-assets');
    if (!assetsBox) return;
    const assets = Array.isArray(res?.assets) ? res.assets : [];
    const releaseUrl = res?.download_url || '';
    const formatMb = (bytes) => (bytes > 0 ? ` (${(bytes / (1024 * 1024)).toFixed(1)} MB)` : '');

    const isTauri = Boolean(desktopCaps?.is_tauri || window.__TAURI__?.tauri?.invoke || window.__TAURI__?.invoke);
    const isDesktopMode = isTauri || res?.deployment_mode === 'desktop';
    const isServerMode = !isTauri && res?.deployment_mode === 'server';
    const hostPlatform = desktopCaps?.os || res?.host_platform || 'linux';
    const isAppImage = Boolean(desktopCaps?.is_appimage || res?.is_appimage);
    const canSignedUpdate = Boolean(desktopCaps?.signed_updater);
    const recommended = pickRecommendedInstaller(assets, hostPlatform, isAppImage);
    const others = assets.filter(a => !recommended || a.name !== recommended.name);

    const platformLabel = (p) => (p === 'windows' ? 'Windows' : (p === 'macos' ? 'macOS' : 'Linux'));

    let primarySection = '';
    if (isServerMode) {
        primarySection = `
            <div style="font-size:11px; color:var(--text3); text-transform:uppercase; letter-spacing:.04em; margin-bottom:4px;">Atualização em Servidor / Docker</div>
            <div style="font-size:12.5px; color:var(--text2); line-height:1.5; margin-bottom:10px;">
                Este servidor roda em modo gerenciado (Docker/PostgreSQL). Para atualizar com segurança para a <strong>v${escapeAttr(res?.latest_version || '')}</strong>, execute <code>git pull &amp;&amp; docker compose up -d --build</code> no host do servidor.
            </div>
        `;
    } else if (isDesktopMode) {
        const autoUpdateBtn = canSignedUpdate
            ? `<button type="button" class="btn btn-primary btn-sm" id="btn-tauri-auto-update">Atualizar Aplicativo Agora (v${escapeAttr(res?.latest_version || '')})</button>`
            : '';
        const recommendedBtn = recommended
            ? `<button type="button" class="btn ${canSignedUpdate ? 'btn-secondary' : 'btn-primary'} btn-sm" data-dl-installer="${escapeAttr(recommended.name)}">Baixar Instalador v${escapeAttr(res?.latest_version || '')} (${escapeAttr(platformLabel(recommended.platform))}: ${escapeAttr(recommended.name)}${formatMb(recommended.size)})</button>`
            : '';

        const guidance = canSignedUpdate
            ? `Clique em <strong>Atualizar Aplicativo Agora</strong> para baixar, verificar a assinatura digital e reiniciar automaticamente na <strong>v${escapeAttr(res?.latest_version || '')}</strong>.`
            : `Clique abaixo para baixar o instalador oficial da <strong>v${escapeAttr(res?.latest_version || '')}</strong> diretamente para sua pasta <strong>Downloads</strong> com acompanhamento de progresso${isAppImage ? ' (com permissão de execução automática)' : ''}.`;

        primarySection = `
            <div style="font-size:11px; color:var(--text3); text-transform:uppercase; letter-spacing:.04em; margin-bottom:4px;">Atualização do Aplicativo Desktop (${escapeAttr(platformLabel(hostPlatform))})</div>
            <div style="font-size:12.5px; color:var(--text2); line-height:1.5; margin-bottom:10px;">${guidance}</div>
            <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center;">
                ${autoUpdateBtn}
                ${recommendedBtn}
            </div>
        `;
    } else {
        primarySection = `
            <div style="font-size:11px; color:var(--text3); text-transform:uppercase; letter-spacing:.04em; margin-bottom:4px;">Instaladores oficiais da release</div>
            <div style="font-size:12.5px; color:var(--text2); line-height:1.5; margin-bottom:10px;">
                Nova versão <strong>v${escapeAttr(res?.latest_version || '')}</strong> disponível. Escolha o instalador do seu sistema abaixo ou abra a release no GitHub.
            </div>
        `;
    }

    let othersHtml = '';
    if (others.length > 0 && !isServerMode) {
        const otherBtns = others.map(a => {
            if (isDesktopMode) {
                return `<button type="button" class="btn btn-secondary btn-sm" data-dl-installer="${escapeAttr(a.name)}">${escapeAttr(platformLabel(a.platform))}: ${escapeAttr(a.name)}${formatMb(a.size)}</button>`;
            }
            return `<button type="button" class="btn btn-secondary btn-sm" data-open-url="${escapeAttr(a.download_url)}">${escapeAttr(platformLabel(a.platform))}: ${escapeAttr(a.name)}${formatMb(a.size)}</button>`;
        }).join('');
        othersHtml = `
            <details style="margin-top:10px;">
                <summary style="cursor:pointer; font-size:12px; color:var(--text3); user-select:none;">Ver outros formatos e sistemas (${others.length})</summary>
                <div style="display:flex; flex-wrap:wrap; gap:8px; margin-top:8px;">${otherBtns}</div>
            </details>
        `;
    }

    const releaseBtn = releaseUrl
        ? `<div style="margin-top:10px;"><button type="button" class="btn btn-ghost btn-sm" data-open-url="${escapeAttr(releaseUrl)}">Abrir Release v${escapeAttr(res?.latest_version || '')} no GitHub ↗</button></div>`
        : '';

    assetsBox.style.display = 'block';
    assetsBox.innerHTML = `${primarySection}${othersHtml}${releaseBtn}`;

    const btnAuto = document.getElementById('btn-tauri-auto-update');
    if (btnAuto) {
        btnAuto.addEventListener('click', () => installTauriSignedUpdate());
    }
    assetsBox.querySelectorAll('[data-dl-installer]').forEach(el => {
        el.addEventListener('click', () => downloadOfficialInstaller(el.dataset.dlInstaller));
    });
    assetsBox.querySelectorAll('[data-open-url]').forEach(el => {
        el.addEventListener('click', () => openReleaseUrl(el.dataset.openUrl));
    });
}

function showDownloadActions() {
    setDisplay('btn-check-update', 'none');
    setDisplay('btn-download-update', 'inline-flex');
    setDisplay('btn-apply-update', 'none');
    setDisplay('update-progress-area', 'block');
}

function showApplyAction() {
    setDisplay('btn-check-update', 'none');
    setDisplay('btn-download-update', 'none');
    setDisplay('btn-apply-update', 'inline-flex');
    setDisplay('update-progress-area', 'block');
}

function stopUpdatePoll() {
    if (updatePollTimer) {
        clearInterval(updatePollTimer);
        updatePollTimer = null;
    }
}

async function pollUpdateTask() {
    if (!state.updateTask) return;

    try {
        const res = await api(`/tasks/${state.updateTask}`);
        const pct = res.progress || 0;
        setProgress(pct);
        setText('update-progress-text', res.message || 'Processando atualização...');
        setTaskProgress(pct, res.message || 'Processando atualização...', 'Baixando Atualização');

        if (res.status === 'completed' && res.phase === 'installer_ready') {
            stopUpdatePoll();
            state.updateTask = null;
            setProgress(100);
            setText('update-progress-text', res.message || 'Instalador baixado com sucesso!');
            setText('update-status-text', `Instalador oficial v${res.version || ''} pronto em ${res.saved_dir || 'Downloads'}.`);
            completeTaskToast('Instalador Baixado', `${res.filename || 'Instalador'} salvo em Downloads!`, 5500);
            renderInstallerCompletedBox(res);
        } else if (res.status === 'completed' && res.restart_required) {
            stopUpdatePoll();
            state.updateReady = true;
            setProgress(100);
            setText('update-progress-text', 'Atualização baixada e pronta para aplicação segura.');
            completeTaskToast('Atualização Pronta', 'Download concluído! Clique em "Reiniciar e aplicar".', 5000);
            showApplyAction();
            setDisplay('btn-apply-update', 'inline-flex');
        } else if (res.status === 'failed') {
            state.updateTask = null;
            stopUpdatePoll();
            setProgress(0);
            setText('update-progress-text', `Falha na atualização: ${res.message || 'erro desconhecido'}`);
            failTaskToast('Falha na Atualização', res.message || 'Erro desconhecido', 6000);
            resetUpdateUi();
            setDisplay('update-status-box', 'flex');
            setText('update-status-text', `Falha na atualização: ${res.message || 'erro desconhecido'}`);
        }
    } catch (e) {
        console.warn('pollUpdateTask erro:', e);
    }
}

function startUpdatePoll() {
    stopUpdatePoll();
    updatePollTimer = setInterval(pollUpdateTask, 1000);
}

export async function sendSupportMessage() {
    const email = document.getElementById('sup-email').value;
    const whatsapp = document.getElementById('sup-whatsapp').value;
    const message = document.getElementById('sup-msg').value;
    
    if (!email || !message) {
        await uiAlert({ title: 'Campos obrigatórios', message: 'Por favor, preencha pelo menos seu e-mail e a mensagem.', variant: 'warning' });
        return;
    }
    
    const btn = document.getElementById('btn-send-sup');
    const originalText = btn.innerText;
    
    try {
        btn.disabled = true;
        btn.innerText = 'Enviando...';
        showTaskToast('Enviando Mensagem', 'Encaminhando mensagem ao suporte...', { autoProgress: true });
        
        await api('/support/message', 'POST', { email, whatsapp, message });
        
        completeTaskToast('Mensagem Enviada', 'Sua mensagem foi enviada! Obrigado pelo feedback.', 4500);
        
        // Clear fields
        document.getElementById('sup-email').value = '';
        document.getElementById('sup-whatsapp').value = '';
        document.getElementById('sup-msg').value = '';
        
    } catch (e) {
        failTaskToast('Falha ao Enviar', e.message);
        await uiAlert({ title: 'Erro ao enviar mensagem', message: e.message, variant: 'error' });
    } finally {
        btn.disabled = false;
        btn.innerText = originalText;
    }
}

export async function checkUpdates() {
    const btn = document.getElementById('btn-check-update');
    const statusBox = document.getElementById('update-status-box');
    const statusText = document.getElementById('update-status-text');
    const changelogPreview = document.getElementById('update-changelog-preview');
    const installedVersion = document.getElementById('installed-version-tag');
    
    try {
        btn.disabled = true;
        btn.innerText = 'Verificando...';
        if (statusText) statusText.innerText = 'Consultando a última versão publicada no GitHub...';
        resetUpdateUi();
        
        const [res, desktopCaps] = await Promise.all([
            api('/system/check-update'),
            detectDesktopCapabilities(),
        ]);
        state.updateInfo = res;

        if (installedVersion && res.current_version) {
            installedVersion.innerText = res.current_version;
        }
        
        if (res.update_available) {
            if (changelogPreview) {
                changelogPreview.innerText = res.changelog || 'Sem notas de versão disponíveis.';
            }
            if (res.self_update_allowed === false) {
                resetUpdateUi();
                renderReleaseAssetsFallback(res, desktopCaps);
                if (statusText) {
                    statusText.innerText = desktopCaps?.signed_updater
                        ? `Nova versão disponível: v${res.latest_version}. Clique em "Atualizar Aplicativo Agora" para atualizar automaticamente.`
                        : `Nova versão disponível: v${res.latest_version}. Use o botão abaixo para baixar o instalador oficial com acompanhamento de progresso.`;
                }
            } else {
                showDownloadActions();
                if (statusText) {
                    statusText.innerText = `Nova versão disponível: ${res.latest_version}. Clique em “Baixar atualização” para baixar e extrair com segurança.`;
                }
                setText('update-progress-text', 'Clique em “Baixar atualização” para baixar e extrair com segurança.');
            }
        } else {
            if (statusBox) statusBox.style.display = 'flex';
            if (statusText) {
                const extra = res.latest_version ? ` Última release encontrada: ${res.latest_version}.` : '';
                statusText.innerText = `${res.msg || 'Sua versão já é a mais recente.'}${extra}`;
            }
            if (changelogPreview) {
                changelogPreview.innerText = res.changelog || 'Nenhum changelog disponível para esta versão.';
            }
            resetUpdateUi();
        }
    } catch (e) {
        if (statusText) {
            statusText.innerText = 'Não foi possível consultar o GitHub agora. Tente novamente em instantes.';
        } else {
            await uiAlert({ title: 'Erro ao verificar atualizações', message: e.message, variant: 'error' });
        }
    } finally {
        btn.disabled = false;
        btn.innerText = 'Verificar nova versão';
    }
}

export async function startUpdateDownload() {
    const btn = document.getElementById('btn-download-update');
    const statusText = document.getElementById('update-status-text');

    try {
        if (btn) {
            btn.disabled = true;
            btn.innerText = 'Baixando...';
        }

        if (!state.updateInfo?.latest_version) {
            await checkUpdates();
        }

        const res = await api('/system/update/download', 'POST', {
            version: state.updateInfo?.latest_version || null
        });

        state.updateTask = res.task_id;
        state.updateReady = false;
        setDisplay('update-progress-area', 'block');
        setProgress(2);
        setText('update-progress-text', 'Iniciando download seguro da release...');
        if (statusText) {
            statusText.innerText = 'Baixando atualização em segundo plano...';
        }
        startUpdatePoll();
        showTaskToast('Atualização Iniciada', 'O download da nova versão começou em segundo plano.', { progress: 5, autoProgress: false });
    } catch (e) {
        await uiAlert({ title: 'Erro ao iniciar download', message: e.message, variant: 'error' });
        setDisplay('update-status-box', 'flex');
        if (btn) {
            btn.disabled = false;
            btn.innerText = 'Baixar atualização';
        }
    }
}

export async function applyDownloadedUpdate() {
    const btn = document.getElementById('btn-apply-update');
    try {
        if (!state.updateTask || !state.updateReady) {
            await uiAlert({ title: 'Nenhuma atualização pronta', message: 'Nenhuma atualização preparada para aplicar.', variant: 'warning' });
            return;
        }

        if (btn) {
            btn.disabled = true;
            btn.innerText = 'Aplicando...';
        }

        setText('update-progress-text', 'Aplicando arquivos da atualização...');
        setProgress(100);

        await api('/system/update/apply', 'POST', { task_id: state.updateTask });
        setText('update-status-text', 'Atualização aplicada. O sistema será reiniciado automaticamente.');
        completeTaskToast('Atualização Aplicada', 'O sistema está reiniciando...', 4000);
        state.updateReady = false;

        // Após o backend reiniciar, o frontend pode recarregar se ainda estiver ativo.
        setTimeout(() => {
            try {
                window.location.reload();
            } catch (_) {
                // ignore
            }
        }, 2500);
    } catch (e) {
        await uiAlert({ title: 'Falha ao aplicar atualização', message: e.message, variant: 'error' });
        setText('update-progress-text', 'Falha ao aplicar a atualização. Nenhum arquivo foi substituído.');
        if (btn) {
            btn.disabled = false;
            btn.innerText = 'Reiniciar e aplicar';
        }
    }
}

function formatDbLabel(dialect) {
    const norm = String(dialect || '').toLowerCase();
    if (norm.includes('postgres')) return 'PostgreSQL (Multiusuário)';
    if (norm.includes('sqlite')) return 'SQLite (Local / WAL)';
    return dialect ? String(dialect) : '-';
}

function formatModeLabel(mode) {
    const norm = String(mode || '').toLowerCase();
    if (norm === 'server' || norm === 'central' || norm === 'multiuser') return 'Servidor Central';
    if (norm === 'desktop' || norm === 'local' || norm === 'standalone') return 'Estação Local';
    return mode ? String(mode) : '-';
}

function formatWorkerLabel(env) {
    const sched = env?.scheduler || {};
    const mode = String(env?.scheduler_mode || env?.worker_status || '').toLowerCase();
    const enabled = sched.enabled ?? env?.scheduler_active;
    const isLeader = sched.is_leader ?? env?.scheduler_is_leader;
    if (mode === 'disabled' || enabled === false) return 'Desabilitado (Worker externo)';
    if (isLeader === true || mode === 'leader') return 'Ativo (Líder)';
    if (isLeader === false && (mode === 'auto' || enabled === true)) return 'Em espera (Standby)';
    if (mode === 'auto' || enabled === true) return 'Ativo (Auto)';
    return env?.scheduler_mode || 'Ativo';
}

export async function loadSystemEnvironment() {
    const originEl = document.getElementById('env-api-origin');
    const customBase = getApiBaseUrl();
    if (originEl) {
        originEl.innerText = customBase || window.location.origin;
    }

    const dbEl = document.getElementById('env-db-type');
    if (!dbEl) return;

    try {
        const env = await api('/system/environment');
        const dialect = env?.db_dialect || env?.database_dialect || env?.database?.dialect || env?.db_type || '';
        const opMode = env?.deployment_mode || env?.operation_mode || env?.mode || (env?.multiuser_ready ? 'server' : 'local');
        const certsDir = env?.paths?.certs_dir || env?.certs_dir || env?.directories?.certs_dir || env?.directories?.certs || '-';
        const downloadsDir = env?.paths?.downloads_dir || env?.downloads_dir || env?.directories?.downloads_dir || env?.directories?.downloads || '-';
        const multiuserReady = Boolean(env?.multiuser_ready ?? String(dialect).toLowerCase().includes('postgres'));

        setText('env-db-type', formatDbLabel(dialect));
        setText('env-op-mode', formatModeLabel(opMode));
        setText('env-worker-status', formatWorkerLabel(env));
        setText('env-certs-dir', certsDir);
        setText('env-downloads-dir', downloadsDir);

        const banner = document.getElementById('env-wts-banner');
        const guidance = document.getElementById('env-wts-guidance');
        if (banner && guidance) {
            banner.classList.remove('is-ready', 'is-warn');
            if (multiuserReady) {
                banner.classList.add('is-ready');
                guidance.innerText = 'Ambiente configurado para operação multiusuário simultânea (PostgreSQL + storage compartilhado). Sessões WTS e estações Desktop podem apontar para este servidor sem conflito de porta ou banco.';
            } else {
                banner.classList.add('is-warn');
                guidance.innerText = 'Executando com banco local (SQLite). Para múltiplos colaboradores simultâneos em rede ou Windows Server (WTS), utilize PostgreSQL em um servidor central e configure a URL no botão "Configurar Servidor".';
            }
        }
    } catch (e) {
        setText('env-db-type', 'Indisponível');
        setText('env-op-mode', '-');
        setText('env-worker-status', '-');
        const guidance = document.getElementById('env-wts-guidance');
        if (guidance) {
            guidance.innerText = 'Não foi possível consultar /api/system/environment neste servidor.';
        }
    }
}

export function initHelpPage() {
    const emailEl = document.getElementById('sup-email');
    if (emailEl && !emailEl.value) {
        try {
            const raw = localStorage.getItem('nfse_user');
            const u = raw ? JSON.parse(raw) : null;
            if (u?.email) emailEl.value = u.email;
        } catch (_) {}
    }
}

export async function initAbout() {
    // Try to fetch installed version without triggering a GitHub check
    try {
        const res = await api('/system/version');
        if (res && res.current_version) {
            const installedVersion = document.getElementById('installed-version-tag');
            if (installedVersion) installedVersion.innerText = res.current_version;

            const changelogPreview = document.getElementById('update-changelog-preview');
            if (changelogPreview && res.changelog) {
                changelogPreview.innerText = res.changelog;
            }

            // update any badge that shows version (either explicit text or data-version attribute)
            // 1) elements explicitly marked with data-version
            const dataBadges = document.querySelectorAll('[data-version]');
            dataBadges.forEach(b => { b.innerText = 'v' + res.current_version; });

            // 2) fallback: any badge whose content looks like a semver string
            const badges = document.querySelectorAll('.badge');
            badges.forEach(b => {
                if (/^v?\d+\.\d+\.\d+$/.test(b.innerText.trim())) {
                    b.innerText = 'v' + res.current_version;
                }
            });
        }
    } catch (e) {
        // silently ignore
        console.warn('Could not fetch system version on init:', e);
    }

    if (document.getElementById('about-env-card')) {
        await loadSystemEnvironment();
    }

    if (document.getElementById('about-catalogs-card')) {
        await loadCatalogsStatus(false);
    }

    const syncCatalogBtn = document.getElementById('btn-sync-catalogs');
    let role = null;
    try {
        const raw = localStorage.getItem('nfse_user');
        role = raw ? JSON.parse(raw)?.role : null;
    } catch (_) {}

    if (syncCatalogBtn) {
        syncCatalogBtn.style.display = role === 'admin' ? 'inline-flex' : 'none';
    }

    const backupCard = document.getElementById('about-backup-card');
    if (backupCard) {
        backupCard.style.display = role === 'admin' ? 'block' : 'none';
        if (role === 'admin') {
            await loadLocalBackupsList();
        }
    }

    const desktopSmtpCard = document.getElementById('about-desktop-smtp-card');
    if (desktopSmtpCard) {
        if (role === 'admin') {
            await loadDesktopSmtpConfig();
        } else {
            desktopSmtpCard.style.display = 'none';
        }
    }
}

const DESKTOP_SMTP_PRESETS = {
    gmail: {
        host: 'smtp.gmail.com',
        port: 587,
        tls: true,
        hint: 'Gmail: ative a verificação em 2 etapas na sua Conta Google e gere uma "Senha de App" de 16 caracteres para colar no campo Senha.',
    },
    outlook: {
        host: 'smtp.office365.com',
        port: 587,
        tls: true,
        hint: 'Outlook / Microsoft 365: verifique se o "SMTP Autenticado" está habilitado na caixa postal e utilize Senha de App se houver MFA.',
    },
    zoho: {
        host: 'smtp.zoho.com',
        port: 587,
        tls: true,
        hint: 'Zoho Mail: utilize o endereço completo como usuário SMTP e gere uma Senha Específica de Aplicativo se usar 2FA.',
    },
    locaweb: {
        host: 'email-ssl.com.br',
        port: 465,
        tls: true,
        hint: 'Locaweb: utiliza porta 465 (SSL direto) com o e-mail completo como usuário SMTP.',
    },
    hostinger: {
        host: 'smtp.hostinger.com',
        port: 465,
        tls: true,
        hint: 'Hostinger: utiliza porta 465 (SSL) ou 587 (STARTTLS) com o e-mail completo da conta.',
    },
};

export function applyDesktopSmtpPreset(provider) {
    const preset = DESKTOP_SMTP_PRESETS[provider];
    if (!preset) return;
    const hostEl = document.getElementById('dsmtp-host');
    const portEl = document.getElementById('dsmtp-port');
    const tlsEl = document.getElementById('dsmtp-tls');
    const hintEl = document.getElementById('desktop-smtp-preset-hint');
    if (hostEl) hostEl.value = preset.host;
    if (portEl) portEl.value = String(preset.port);
    if (tlsEl) tlsEl.checked = Boolean(preset.tls);
    if (hintEl) {
        hintEl.style.display = 'block';
        hintEl.innerText = preset.hint;
    }
    document.getElementById('dsmtp-user')?.focus();
}

export function switchAboutTab(tab = 'env') {
    const tabs = ['env', 'catalogs', 'smtp', 'sobre'];
    tabs.forEach((t) => {
        const panel = document.getElementById(`about-panel-${t}`);
        const btn = document.getElementById(`about-tab-btn-${t}`);
        const isActive = t === tab;
        if (panel) panel.style.display = isActive ? 'block' : 'none';
        if (btn) {
            btn.classList.toggle('active', isActive);
            btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
        }
    });
}

export async function loadDesktopSmtpConfig() {
    const card = document.getElementById('about-desktop-smtp-card');
    const smtpTabBtn = document.getElementById('about-tab-btn-smtp');
    if (!card) return;
    try {
        const res = await api('/system/smtp-default');
        if (!res?.enabled) {
            card.style.display = 'none';
            if (smtpTabBtn) smtpTabBtn.style.display = 'none';
            return;
        }
        card.style.display = 'block';
        if (smtpTabBtn) smtpTabBtn.style.display = 'inline-flex';
        const hostEl = document.getElementById('dsmtp-host');
        const portEl = document.getElementById('dsmtp-port');
        const userEl = document.getElementById('dsmtp-user');
        const fromEl = document.getElementById('dsmtp-from');
        const passEl = document.getElementById('dsmtp-pass');
        const tlsEl = document.getElementById('dsmtp-tls');
        const badgeEl = document.getElementById('desktop-smtp-status-badge');
        const clearBtn = document.getElementById('btn-clear-desktop-smtp');

        if (hostEl) hostEl.value = res.smtp_host || '';
        if (portEl) portEl.value = String(res.smtp_port || 587);
        if (userEl) userEl.value = res.smtp_user || '';
        if (fromEl) fromEl.value = res.smtp_from || '';
        if (tlsEl) tlsEl.checked = res.smtp_tls !== 0;
        if (passEl) {
            passEl.value = '';
            passEl.placeholder = res.has_password
                ? 'Senha salva criptografada (deixe vazio para manter)'
                : 'Senha de App SMTP';
        }
        if (badgeEl) {
            if (res.configured) {
                badgeEl.style.display = 'inline-flex';
                badgeEl.style.background = 'var(--green-bg)';
                badgeEl.style.color = 'var(--green-text)';
                badgeEl.textContent = res.source === 'env' ? 'Ativo via .env' : 'Configurado neste PC';
            } else {
                badgeEl.style.display = 'none';
            }
        }
        if (clearBtn) {
            clearBtn.style.display = res.source === 'desktop_db' ? 'inline-flex' : 'none';
        }
    } catch (_) {
        card.style.display = 'none';
    }
}

export async function saveDesktopSmtpConfig() {
    const host = (document.getElementById('dsmtp-host')?.value || '').trim();
    const port = parseInt(document.getElementById('dsmtp-port')?.value || '587', 10) || 587;
    const user = (document.getElementById('dsmtp-user')?.value || '').trim();
    const pass = document.getElementById('dsmtp-pass')?.value || '';
    const fromAddr = (document.getElementById('dsmtp-from')?.value || '').trim();
    const tls = document.getElementById('dsmtp-tls')?.checked ?? true;

    if (!host || !user) {
        await uiAlert({ title: 'Campos obrigatórios', message: 'Informe pelo menos o Servidor SMTP (Host) e o Usuário SMTP.', variant: 'warning' });
        return;
    }

    const btn = document.getElementById('btn-save-desktop-smtp');
    const orig = btn ? btn.innerText : 'Salvar SMTP Padrão';
    if (btn) { btn.disabled = true; btn.innerText = 'Salvando...'; }
    try {
        await api('/system/smtp-default', 'PUT', {
            smtp_host: host,
            smtp_port: port,
            smtp_user: user,
            smtp_password: pass || null,
            smtp_from: fromAddr || null,
            smtp_tls: tls,
        });
        await loadDesktopSmtpConfig();
        completeTaskToast('SMTP Padrão Salvo', 'Configuração salva com senha criptografada. Agora você já pode clicar em "Usar envio padrão" nas empresas.', 4500);
    } catch (e) {
        await uiAlert({ title: 'Erro ao salvar SMTP padrão', message: e.message, variant: 'error' });
    } finally {
        if (btn) { btn.disabled = false; btn.innerText = orig; }
    }
}

export async function testDesktopSmtpConfig() {
    const host = (document.getElementById('dsmtp-host')?.value || '').trim();
    const port = parseInt(document.getElementById('dsmtp-port')?.value || '587', 10) || 587;
    const user = (document.getElementById('dsmtp-user')?.value || '').trim();
    const pass = document.getElementById('dsmtp-pass')?.value || '';
    const fromAddr = (document.getElementById('dsmtp-from')?.value || '').trim();
    const tls = document.getElementById('dsmtp-tls')?.checked ?? true;

    const btn = document.getElementById('btn-test-desktop-smtp');
    const orig = btn ? btn.innerText : 'Testar Conexão';
    if (btn) { btn.disabled = true; btn.innerText = 'Testando...'; }
    try {
        const res = await api('/system/smtp-default/test', 'POST', {
            smtp_host: host || null,
            smtp_port: port,
            smtp_user: user || null,
            smtp_password: pass || null,
            smtp_from: fromAddr || null,
            smtp_tls: tls,
        });
        completeTaskToast('Conexão SMTP OK', res.mensagem || 'Autenticação SMTP validada com sucesso.', 4500);
    } catch (e) {
        failTaskToast('Falha no Teste SMTP', e.message || 'Erro ao autenticar no servidor SMTP.');
        await uiAlert({ title: 'Falha ao testar SMTP', message: e.message, variant: 'error' });
    } finally {
        if (btn) { btn.disabled = false; btn.innerText = orig; }
    }
}

export async function clearDesktopSmtpConfig() {
    const ok = await uiConfirm({
        title: 'Remover SMTP Padrão Local',
        message: 'Deseja remover a configuração de SMTP padrão salva neste computador? As empresas que já possuem SMTP próprio não serão afetadas.',
        confirmText: 'Remover',
        variant: 'danger',
    });
    if (!ok) return;
    try {
        await api('/system/smtp-default', 'DELETE');
        await loadDesktopSmtpConfig();
        completeTaskToast('SMTP Padrão Removido', 'Configuração padrão local limpa.', 3500);
    } catch (e) {
        await uiAlert({ title: 'Erro ao remover SMTP padrão', message: e.message, variant: 'error' });
    }
}

export async function loadLocalBackupsList() {
    const box = document.getElementById('backup-history-box');
    if (!box) return;
    try {
        const [res, autoCfg] = await Promise.all([
            api('/system/backups'),
            api('/system/auto-backup').catch(() => null),
        ]);
        if (autoCfg) {
            const chk = document.getElementById('chk-auto-backup-enabled');
            const selInt = document.getElementById('sel-auto-backup-interval');
            const selRet = document.getElementById('sel-auto-backup-retention');
            const hint = document.getElementById('auto-backup-status-hint');
            if (chk) chk.checked = Boolean(autoCfg.enabled);
            if (selInt) selInt.value = String(autoCfg.interval_days || 7);
            if (selRet) selRet.value = String(autoCfg.retention || 5);
            if (hint) {
                hint.textContent = autoCfg.last_run_at
                    ? `Último backup automático: ${new Date(autoCfg.last_run_at).toLocaleString('pt-BR')} (${autoCfg.last_filename || 'local'}).`
                    : (autoCfg.enabled ? 'Backup automático ativo — aguardando próximo ciclo do agendador.' : 'Backup automático desativado.');
            }
        }
        const list = res?.backups || [];
        if (list.length === 0) {
            box.innerHTML = 'Nenhum backup salvo localmente ainda. Os últimos 5 backups ficam protegidos com rotação automática em <code>backups/</code>.';
            return;
        }
        const itemsHtml = list.slice(0, 5).map(b => {
            const kb = Math.max(1, Math.round((b.size_bytes || 0) / 1024));
            const dtLabel = b.created_at ? new Date(b.created_at).toLocaleString('pt-BR') : '';
            return `<span class="badge" style="background:var(--bg4); color:var(--text2); border:1px solid var(--border); font-family:var(--mono); font-size:11px;">${escapeAttr(b.filename)} · ${kb} KB (${escapeAttr(dtLabel)})</span>`;
        }).join(' ');
        box.innerHTML = `<div style="margin-bottom:6px;">Últimos backups rotativos salvos no servidor (máx. 5):</div><div style="display:flex; flex-wrap:wrap; gap:6px;">${itemsHtml}</div>`;
    } catch (_) {
        // Silencioso se operador
    }
}

export async function saveAutoBackupSettings() {
    const enabled = Boolean(document.getElementById('chk-auto-backup-enabled')?.checked);
    const intervalDays = parseInt(document.getElementById('sel-auto-backup-interval')?.value || '7', 10);
    const retention = parseInt(document.getElementById('sel-auto-backup-retention')?.value || '5', 10);
    try {
        await api('/system/auto-backup', 'PUT', {
            enabled,
            interval_days: intervalDays,
            retention,
        });
        await loadLocalBackupsList();
        completeTaskToast(
            'Agendamento salvo',
            enabled ? `Backup automático configurado a cada ${intervalDays} dia(s).` : 'Backup automático desativado.',
            3500
        );
    } catch (e) {
        await uiAlert({ title: 'Erro ao salvar backup automático', message: e.message, variant: 'error' });
    }
}

export async function downloadSystemBackup(encrypted = false) {
    let backupPassword = '';
    if (encrypted) {
        const pwd = await uiPrompt({
            title: 'Proteger Backup com Senha (AES-256-GCM)',
            message: 'Defina uma senha forte (mín. 6 caracteres) para cifrar o pacote .nfsebak. Guarde esta senha: sem ela não será possível restaurar o arquivo.',
            placeholder: 'Digite a senha de proteção do backup',
            inputType: 'password',
            confirmText: 'Gerar Backup Cifrado',
        });
        if (!pwd) return;
        if (pwd.trim().length < 6) {
            await uiAlert({ title: 'Senha muito curta', message: 'Informe pelo menos 6 caracteres para proteger o backup.', variant: 'warning' });
            return;
        }
        backupPassword = pwd.trim();
    }

    const btnId = encrypted ? 'btn-system-backup-encrypted' : 'btn-system-backup';
    const btn = document.getElementById(btnId);
    const orig = btn ? btn.innerText : (encrypted ? 'Backup Cifrado (.nfsebak)' : 'Baixar Backup (.zip)');
    if (btn) { btn.disabled = true; btn.innerText = 'Gerando backup...'; }

    try {
        showTaskToast(
            encrypted ? 'Backup Cifrado (AES-256)' : 'Backup do Sistema',
            encrypted ? 'Compactando e cifrando banco e certificados A1...' : 'Compactando banco de dados e certificados A1...',
            { autoProgress: true }
        );
        const headers = {};
        if (backupPassword) headers['X-Backup-Password'] = backupPassword;
        const res = await authFetch('/api/system/backup?include_certs=true', {
            method: 'POST',
            headers,
        });
        if (!res.ok) {
            let errMsg = await res.text();
            try {
                const parsed = JSON.parse(errMsg);
                if (parsed?.detail) errMsg = parsed.detail;
            } catch (_) {}
            throw new Error(errMsg || `Erro HTTP ${res.status}`);
        }
        const blob = await res.blob();
        const cd = res.headers.get('Content-Disposition') || '';
        const match = cd.match(/filename="?([^";]+)"?/i);
        const ext = encrypted ? 'nfsebak' : 'zip';
        const filename = match ? match[1] : `backup_nfse_${new Date().toISOString().slice(0, 10)}.${ext}`;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        a.style.display = 'none';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
        completeTaskToast('Backup Concluído', `Arquivo ${filename} baixado com sucesso.`, 4500);
        await loadLocalBackupsList();
    } catch (e) {
        failTaskToast('Falha no Backup', e.message || 'Erro ao gerar backup.');
        await uiAlert({ title: 'Erro ao gerar backup', message: e.message, variant: 'error' });
    } finally {
        if (btn) { btn.disabled = false; btn.innerText = orig; }
    }
}

export async function uploadRestoreBackup(inputEl) {
    const file = inputEl?.files?.[0];
    if (!file) return;
    inputEl.value = '';

    const isEncryptedFile = /\.nfsebak$/i.test(file.name || '');
    let password = '';
    if (isEncryptedFile) {
        const pwd = await uiPrompt({
            title: 'Senha do Backup Cifrado',
            message: `O arquivo "${file.name}" está protegido com criptografia AES-256-GCM. Informe a senha para restaurar:`,
            placeholder: 'Senha do backup',
            inputType: 'password',
            confirmText: 'Continuar',
        });
        if (!pwd) return;
        password = pwd.trim();
    }

    const confirmed = await uiConfirm({
        title: 'Restaurar Backup do Sistema',
        message: `Deseja restaurar o arquivo "${file.name}"? Os dados atuais serão substituídos após a criação automática de um snapshot de segurança pré-restore.`,
        confirmText: 'Sim, Restaurar Backup',
        cancelText: 'Cancelar',
        variant: 'danger',
    });
    if (!confirmed) return;

    try {
        showTaskToast('Restaurando Backup', 'Validando integridade do pacote e restaurando dados...', { autoProgress: true });
        const formData = new FormData();
        formData.append('file', file);
        if (password) formData.append('password', password);
        const res = await api('/system/restore', 'POST', formData);
        completeTaskToast(
            'Restauração Concluída',
            `Backup restaurado com sucesso! Snapshot de segurança salvo em: ${res.pre_restore_backup || 'backups/'}.`,
            5000,
        );
        await loadLocalBackupsList();
        if (window.App?.refresh) window.App.refresh();
    } catch (e) {
        failTaskToast('Falha na Restauração', e.message || 'Não foi possível restaurar o backup.');
        await uiAlert({ title: 'Erro ao restaurar backup', message: e.message, variant: 'error' });
    }
}

export async function downloadDiagnosticsZip() {
    const btn = document.getElementById('btn-export-diagnostics-lgpd');
    const orig = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Gerando ZIP LGPD...'; }
    try {
        showTaskToast('Gerando Diagnóstico LGPD', 'Coletando ambiente, auditoria e logs anonimizados...', { autoProgress: true });
        const res = await authFetch('/api/system/diagnostics/export');
        if (!res.ok) {
            let msg = await res.text();
            try {
                const parsed = JSON.parse(msg);
                if (parsed?.detail) msg = parsed.detail;
            } catch (_) {}
            throw new Error(msg || `Erro HTTP ${res.status}`);
        }
        const blob = await res.blob();
        const disp = res.headers.get('Content-Disposition') || '';
        const match = disp.match(/filename=([^;]+)/i);
        const filename = match ? match[1].replace(/["']/g, '').trim() : 'nfse_diagnostico_lgpd.zip';
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
        completeTaskToast('Diagnóstico LGPD Pronto', `Pacote ${filename} baixado sem PII nem segredos.`, 4500);
    } catch (e) {
        failTaskToast('Erro no Diagnóstico', e.message || 'Falha ao exportar diagnóstico.');
        await uiAlert({ title: 'Erro ao exportar diagnóstico LGPD', message: e.message, variant: 'error' });
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = orig || 'Diagnóstico LGPD (ZIP)'; }
    }
}

function renderCatalogsStatus(status) {
    const versaoDb = status?.versao_db ? `${status.versao_db}${status.data_versao_db ? ` (${status.data_versao_db})` : ''}` : '-';
    const totais = status?.totais || {};
    const totaisLabel = `${totais.nbs ?? 0} NBS · ${totais.cclasstrib ?? 0} cClass · ${totais.indop ?? 0} cIndOp`;
    const updatedAt = status?.atualizado_em ? String(status.atualizado_em).slice(0, 10) : 'Embutido';
    const modeLabel = status?.usando_override_externo ? 'Cache Compartilhado (Override)' : 'Embutido (pynfse)';
    const anexosLabel = [status?.anexo_vii_versao, status?.anexo_viii_versao].filter(Boolean).join(' | ') || '-';

    setText('cat-versao-db', versaoDb);
    setText('cat-totais', totaisLabel);
    setText('cat-updated-at', updatedAt);
    setText('cat-source-mode', modeLabel);
    setText('cat-dir-path', status?.catalogs_dir_configurado || status?.catalogs_dir || '-');
    setText('cat-anexos-ver', anexosLabel);

    const banner = document.getElementById('cat-sync-banner');
    const guidance = document.getElementById('cat-sync-guidance');
    if (banner && guidance) {
        banner.classList.remove('is-ready', 'is-warn');
        const rem = status?.remoto;
        if (rem?.erro) {
            banner.classList.add('is-warn');
            guidance.innerText = `Base local ativa (${versaoDb}). Não foi possível consultar as fontes oficiais agora: ${rem.erro}`;
        } else if (rem?.atualizacao_disponivel ?? rem?.precisa_atualizar) {
            banner.classList.add('is-warn');
            const novas = rem?.versao_remota || rem?.alteracoes?.join(', ') || rem?.remoto?.versao_db || 'nova versão disponível';
            guidance.innerText = `Atualização oficial disponível (${novas}). Administradores podem clicar em "Sincronizar Oficiais" para atualizar sem reinstalar o app.`;
        } else if (rem) {
            banner.classList.add('is-ready');
            guidance.innerText = `Catálogos oficiais sincronizados com a Receita Federal (${rem.versao_remota || versaoDb}) e Portal Nacional NFS-e.`;
        } else {
            banner.classList.add('is-ready');
            guidance.innerText = `Catálogos carregados (${versaoDb}). Clique em "Verificar Tabelas" para checar novidades na Receita Federal e gov.br/nfse.`;
        }
    }
}

export async function loadCatalogsStatus(checkRemote = false) {
    const card = document.getElementById('about-catalogs-card');
    if (!card) return;
    const btnCheck = document.getElementById('btn-check-catalogs');
    const originalCheckHtml = btnCheck ? btnCheck.innerHTML : '';
    if (btnCheck && checkRemote) {
        btnCheck.disabled = true;
        btnCheck.innerText = 'Verificando...';
    }
    try {
        const qs = checkRemote ? '?check_remote=true' : '';
        const res = await api(`/catalogs/status${qs}`);
        renderCatalogsStatus(res);
        await loadCatalogEnvPolicy();
        if (checkRemote && res?.remoto) {
            const hasNew = Boolean(res.remoto.atualizacao_disponivel ?? res.remoto.precisa_atualizar);
            if (res.remoto.erro) {
                failTaskToast('Verificação de Catálogos', res.remoto.erro, 4500);
            } else if (hasNew) {
                completeTaskToast('Nova Versão Oficial', `Disponível na RFB: ${res.remoto.versao_remota || 'atualização encontrada'}.`, 5000);
            } else {
                completeTaskToast('Tabelas Atualizadas', `Base local já está na última versão RFB (${res.versao_db || 'OK'}).`, 3500);
            }
        }
    } catch (e) {
        setText('cat-sync-guidance', `Erro ao consultar catálogos: ${e.message}`);
        if (checkRemote) {
            failTaskToast('Erro ao Verificar Tabelas', e.message || 'Falha na consulta oficial.');
        }
    } finally {
        if (btnCheck) {
            btnCheck.disabled = false;
            if (checkRemote) btnCheck.innerHTML = originalCheckHtml;
        }
    }
}

export async function loadCatalogEnvPolicy() {
    const selProd = document.getElementById('cat-policy-producao');
    const selHom = document.getElementById('cat-policy-homologacao');
    const layProd = document.getElementById('cat-layout-producao');
    const layHom = document.getElementById('cat-layout-homologacao');
    const btnSave = document.getElementById('btn-save-cat-policy');
    if (!selProd || !selHom) return;
    try {
        const res = await api('/catalogs/env-policy');
        const opcoes = Array.isArray(res?.opcoes) ? res.opcoes : [{ value: 'auto', label: 'Automática — vigente na competência' }];
        const optsHtml = opcoes.map(o => `<option value="${escapeAttr(o.value)}">${escapeAttr(o.label)}</option>`).join('');
        selProd.innerHTML = optsHtml;
        selHom.innerHTML = optsHtml;
        selProd.value = res?.producao || 'auto';
        selHom.value = res?.homologacao || 'auto';
        if (layProd && layHom && Array.isArray(res?.opcoes_layout)) {
            const layHtml = res.opcoes_layout.map(o => `<option value="${escapeAttr(o.value)}">${escapeAttr(o.label)}</option>`).join('');
            layProd.innerHTML = layHtml;
            layHom.innerHTML = layHtml;
            layProd.value = res?.layout_producao || '1.01';
            layHom.value = res?.layout_homologacao || 'auto';
        }
        const isAdmin = state.user?.role === 'admin';
        selProd.disabled = !isAdmin;
        selHom.disabled = !isAdmin;
        if (layProd) layProd.disabled = !isAdmin;
        if (layHom) layHom.disabled = !isAdmin;
        if (btnSave) btnSave.style.display = isAdmin ? '' : 'none';
    } catch (_) {
        // Silencioso se indisponível
    }
}

export async function saveCatalogEnvPolicy() {
    const selProd = document.getElementById('cat-policy-producao');
    const selHom = document.getElementById('cat-policy-homologacao');
    const layProd = document.getElementById('cat-layout-producao');
    const layHom = document.getElementById('cat-layout-homologacao');
    const btn = document.getElementById('btn-save-cat-policy');
    if (!selProd || !selHom) return;
    if (btn) btn.disabled = true;
    try {
        await api('/catalogs/env-policy', 'PUT', {
            producao: selProd.value || 'auto',
            homologacao: selHom.value || 'auto',
            layout_producao: layProd?.value || '1.01',
            layout_homologacao: layHom?.value || 'auto',
        });
        completeTaskToast(
            'Política Salva',
            `Prod: ${selProd.value} (v${layProd?.value || '1.01'}) · Homolog: ${selHom.value} (v${layHom?.value || 'auto'}).`,
            4000
        );
    } catch (e) {
        failTaskToast('Erro ao Salvar Política', e.message || 'Falha ao salvar política de catálogos.');
    } finally {
        if (btn) btn.disabled = false;
    }
}

export async function syncOfficialCatalogs() {
    const btn = document.getElementById('btn-sync-catalogs');
    const originalHtml = btn ? btn.innerHTML : '';
    if (btn) {
        btn.disabled = true;
        btn.innerText = 'Sincronizando...';
    }
    showTaskToast(
        'Catálogos Oficiais',
        'Consultando API da Receita Federal e Portal Nacional NFS-e...',
        { progress: 25, autoProgress: true },
    );
    try {
        setTaskProgress(45, 'Baixando CST, cClassTrib, 920 NBS e Anexos VII/VIII...', 'Catálogos Oficiais');
        const res = await api('/catalogs/sync?force=true', 'POST');
        const meta = res?.metadados || {};
        renderCatalogsStatus(meta);
        completeTaskToast(
            'Catálogos Sincronizados',
            `Tabelas oficiais atualizadas (${meta.versao_db || 'OK'}).`,
            4500,
        );
    } catch (e) {
        failTaskToast('Falha na Sincronização', e.message || 'Erro ao sincronizar catálogos.');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = originalHtml;
        }
    }
}


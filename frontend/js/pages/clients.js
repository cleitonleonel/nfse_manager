import { api } from '../core/api.js';
import { state } from '../core/state.js';
import { openModal, closeModal, uiAlert, uiConfirm, completeTaskToast, escapeAttr } from '../core/ui.js';

export function insertEmailVar(token) {
    const assuntoEl = document.getElementById('c-email-assunto-tpl');
    const corpoEl = document.getElementById('c-email-corpo-tpl');
    const target = assuntoEl?.dataset?.lastFocus === '1' ? assuntoEl : (corpoEl || assuntoEl);
    if (!target) return;
    const start = target.selectionStart ?? target.value.length;
    const end = target.selectionEnd ?? target.value.length;
    target.value = `${target.value.slice(0, start)}${token}${target.value.slice(end)}`;
    const pos = start + token.length;
    target.focus();
    if (typeof target.setSelectionRange === 'function') {
        target.setSelectionRange(pos, pos);
    }
}

export async function loadClients() {
    state.clients = await api('/clients');
    renderClients();
    
    const menu = document.getElementById('global-client-menu');
    if (menu) {
        const baseItem = `
            <a href="#" class="dropdown-item" onclick="App.setGlobalClient('', 'Todos os Clientes (Visão Geral)'); return false;">
                <svg viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>
                Todos os Clientes (Visão Geral)
            </a>
        `;
        const clientItems = state.clients.map(c => {
            const safeAttrName = escapeAttr(c.razao_social || '');
            return `
                <a href="#" class="dropdown-item" data-client-id="${Number(c.id)}" data-client-name="${safeAttrName}" onclick="App.setGlobalClient(this.dataset.clientId, this.dataset.clientName); return false;">
                    <svg viewBox="0 0 24 24"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
                    ${safeAttrName}
                </a>
            `;
        }).join('');
        menu.innerHTML = baseItem + clientItems;
    }
    
    if (window.App && window.App.loadDashboardStats) {
        window.App.loadDashboardStats();
    }
}

function isCurrentUserAdmin() {
    try {
        const raw = localStorage.getItem('nfse_user');
        return raw ? JSON.parse(raw)?.role === 'admin' : false;
    } catch (_) {
        return false;
    }
}

export function switchClientModalTab(tab = 'dados') {
    const modal = document.getElementById('modal-client');
    if (!modal) return;
    modal.querySelectorAll('[data-client-tab-btn]').forEach((btn) => {
        const isActive = btn.dataset.clientTabBtn === tab;
        btn.classList.toggle('active', isActive);
        btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
    });
    modal.querySelectorAll('[data-client-tab-panel]').forEach((panel) => {
        panel.classList.toggle('active', panel.dataset.clientTabPanel === tab);
    });
}

export function openNewClientModal() {
    syncClientSavePathVisibility();
    const modal = document.getElementById('modal-client');
    if (modal) {
        delete modal.dataset.editId;
        const title = modal.querySelector('.modal-header h3');
        if (title) title.innerText = 'Adicionar Novo Cliente';
    }
    ['c-cnpj', 'c-razao', 'c-desc', 'c-user', 'c-pass', 'c-cert-pass', 'c-save-path', 'c-path-structure', 'c-email', 'c-smtp-host', 'c-smtp-user', 'c-smtp-pass', 'c-smtp-from', 'c-email-assunto-tpl', 'c-email-corpo-tpl'].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.value = '';
    });
    const certName = document.getElementById('c-cert-name');
    if (certName) certName.textContent = 'Nenhum arquivo...';
    const smtpPort = document.getElementById('c-smtp-port');
    if (smtpPort) smtpPort.value = '587';
    const serieDps = document.getElementById('c-serie-dps');
    if (serieDps) serieDps.value = '900';
    const ultimoDps = document.getElementById('c-ultimo-dps');
    if (ultimoDps) ultimoDps.value = '0';
    const dpsAuditBox = document.getElementById('c-dps-audit-result');
    if (dpsAuditBox) { dpsAuditBox.style.display = 'none'; dpsAuditBox.textContent = ''; }
    const smtpBadge = document.getElementById('c-smtp-status-badge');
    if (smtpBadge) smtpBadge.style.display = 'none';
    switchClientModalTab('dados');
    openModal('modal-client');
}

export function syncClientSavePathVisibility() {
    const group = document.getElementById('c-save-path-group');
    if (group) {
        group.style.display = isCurrentUserAdmin() ? 'block' : 'none';
    }
}

export function filterClientsTable() {
    renderClients();
}

export function renderClients() {
    syncClientSavePathVisibility();
    const tbody = document.getElementById('clients-table-body');
    if (!tbody) return;

    const searchQ = (document.getElementById('clients-search-input')?.value || '').trim().toLowerCase();
    const filteredClients = searchQ
        ? state.clients.filter((c) => {
            const hay = `${c.cnpj || ''} ${c.razao_social || ''} ${c.description || ''}`.toLowerCase();
            return hay.includes(searchQ);
        })
        : state.clients;

    if (state.clients.length === 0) {
        const isAdmin = isCurrentUserAdmin();
        const emptyTitle = isAdmin ? 'Nenhum cliente cadastrado' : 'Nenhuma empresa vinculada';
        const emptyDesc = isAdmin
            ? 'Adicione o primeiro cliente para começar a sincronizar as notas fiscais.'
            : 'Cadastre sua empresa ou solicite ao administrador o vínculo de acesso às empresas desejadas.';
        tbody.innerHTML = `
            <tr>
                <td colspan="4">
                    <div class="empty-state">
                        <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><line x1="9" y1="3" x2="9" y2="21"/></svg>
                        <div class="empty-state-title">${emptyTitle}</div>
                        <div class="empty-state-desc">${emptyDesc}</div>
                        <button type="button" class="btn btn-primary" onclick="App.openNewClientModal()">Novo Cliente</button>
                    </div>
                </td>
            </tr>
        `;
        return;
    }

    if (filteredClients.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="4">
                    <div class="empty-state">
                        <div class="empty-state-title">Nenhuma empresa encontrada para "${escapeAttr(searchQ)}"</div>
                        <div class="empty-state-desc">Limpe o filtro de busca para ver todas as empresas cadastradas.</div>
                    </div>
                </td>
            </tr>
        `;
        return;
    }

    tbody.innerHTML = filteredClients.map(c => {
        let certBadge = '';
        if (c.status_certificado === 'vencido') {
            certBadge = `<span class="badge" style="background:var(--red-bg); color:var(--red-text);">A1 Vencido</span>`;
        } else if (c.status_certificado === 'expirando') {
            certBadge = `<span class="badge" style="background:var(--amber-bg); color:var(--amber-text);">A1 (${Number(c.dias_para_vencer)}d)</span>`;
        } else if (c.status_certificado === 'valido') {
            certBadge = `<span class="badge" style="background:var(--green-bg); color:var(--green-text);">A1 (${Number(c.dias_para_vencer)}d)</span>`;
        }
        const smtpBadge = c.smtp_configurado
            ? `<span class="badge" style="background:rgba(59,130,246,0.14); color:var(--accent-text);">SMTP</span>`
            : '';
        return `
        <tr>
            <td style="font-family:var(--mono); white-space:nowrap;">${escapeAttr(c.cnpj)}</td>
            <td style="font-weight:500;">
                <div style="display:flex; align-items:center; flex-wrap:wrap; gap:6px;">
                    <span>${escapeAttr(c.razao_social)}</span>
                    ${certBadge}${smtpBadge}
                </div>
            </td>
            <td style="color:var(--text2);">${escapeAttr(c.description || '-')}</td>
            <td>
                <div style="display:flex; gap:8px;">
                    <button type="button" class="btn-action" onclick="App.editClient(${Number(c.id)})" title="Editar empresa" aria-label="Editar empresa ${escapeAttr(c.razao_social)}"><svg viewBox="0 0 24 24"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg></button>
                    <button type="button" class="btn-action" onclick="App.deleteClient(${Number(c.id)})" title="Excluir empresa" aria-label="Excluir empresa ${escapeAttr(c.razao_social)}"><svg viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button>
                </div>
            </td>
        </tr>
    `;
    }).join('');
}

export function editClient(id) {
    syncClientSavePathVisibility();
    const c = state.clients.find(x => x.id === id);
    if (!c) return;
    
    // Mark modal as edit mode
    const modal = document.getElementById('modal-client');
    modal.dataset.editId = id;
    
    // Prefill fields
    document.getElementById('c-cnpj').value = c.cnpj;
    document.getElementById('c-razao').value = c.razao_social;
    document.getElementById('c-desc').value = c.description || '';
    document.getElementById('c-user').value = c.username || '';
    // Password not returned by API for security - leave empty (no change if blank on submit)
    document.getElementById('c-pass').value = '';
    document.getElementById('c-save-path').value = c.save_path || '';
    document.getElementById('c-path-structure').value = c.path_structure || '';

    // Campos de E-mail & SMTP do Prestador
    document.getElementById('c-email').value = c.email || '';
    document.getElementById('c-smtp-host').value = c.smtp_host || '';
    document.getElementById('c-smtp-port').value = c.smtp_port ?? 587;
    document.getElementById('c-smtp-user').value = c.smtp_user || '';
    document.getElementById('c-smtp-from').value = c.smtp_from || '';
    const smtpPassEl = document.getElementById('c-smtp-pass');
    if (smtpPassEl) {
        smtpPassEl.value = '';
        delete smtpPassEl.dataset.usingDefault;
        smtpPassEl.placeholder = c.smtp_configurado
            ? 'Deixe em branco para manter a senha salva'
            : 'Senha / App Password SMTP';
    }
    const tlsEl = document.getElementById('c-smtp-tls');
    if (tlsEl) tlsEl.checked = c.smtp_tls !== 0;
    const autoEl = document.getElementById('c-auto-email');
    if (autoEl) autoEl.checked = Boolean(c.enviar_email_automatico);
    const assuntoTplEl = document.getElementById('c-email-assunto-tpl');
    if (assuntoTplEl) assuntoTplEl.value = c.email_assunto_template || '';
    const corpoTplEl = document.getElementById('c-email-corpo-tpl');
    if (corpoTplEl) corpoTplEl.value = c.email_corpo_template || '';
    const serieDpsEl = document.getElementById('c-serie-dps');
    if (serieDpsEl) serieDpsEl.value = c.serie_dps_padrao || '900';
    const ultimoDpsEl = document.getElementById('c-ultimo-dps');
    if (ultimoDpsEl) ultimoDpsEl.value = String(c.ultimo_numero_dps ?? 0);
    const dpsAuditBox = document.getElementById('c-dps-audit-result');
    if (dpsAuditBox) { dpsAuditBox.style.display = 'none'; dpsAuditBox.textContent = ''; }
    const smtpBadge = document.getElementById('c-smtp-status-badge');
    if (smtpBadge) {
        smtpBadge.style.display = c.smtp_configurado ? 'inline-flex' : 'none';
        smtpBadge.style.background = 'var(--green-bg)';
        smtpBadge.style.color = 'var(--green-text)';
        smtpBadge.textContent = 'SMTP Configurado';
    }
    
    // Update modal title
    const title = modal.querySelector('.modal-header h3');
    if (title) title.innerText = 'Editar Cliente';

    switchClientModalTab('dados');
    openModal('modal-client');
}

export async function saveClient() {
    const modalEl = document.getElementById('modal-client');
    const editId = modalEl.dataset.editId;
    
    const cnpj = document.getElementById('c-cnpj').value;
    const razao_social = document.getElementById('c-razao').value;
    const descricao = document.getElementById('c-desc').value;
    const save_path = document.getElementById('c-save-path').value;
    const path_structure = document.getElementById('c-path-structure').value;

    const appendSmtpAndEmailFields = (formData, isEdit) => {
        const email = document.getElementById('c-email')?.value || '';
        const smtpHost = document.getElementById('c-smtp-host')?.value || '';
        const smtpPort = document.getElementById('c-smtp-port')?.value || '587';
        const smtpUser = document.getElementById('c-smtp-user')?.value || '';
        const smtpPass = document.getElementById('c-smtp-pass')?.value || '';
        const smtpFrom = document.getElementById('c-smtp-from')?.value || '';
        const smtpTls = document.getElementById('c-smtp-tls')?.checked ?? true;
        const autoEmail = document.getElementById('c-auto-email')?.checked ?? false;
        const usingDefault = document.getElementById('c-smtp-pass')?.dataset?.usingDefault === '1';

        formData.append('email', email);
        formData.append('smtp_host', smtpHost);
        formData.append('smtp_port', smtpPort || '587');
        formData.append('smtp_user', smtpUser);
        if (usingDefault && smtpPass === '') {
            formData.append('usar_smtp_padrao', 'true');
        } else if (!isEdit || smtpPass !== '') {
            formData.append('smtp_password', smtpPass);
        }
        formData.append('smtp_from', smtpFrom);
        formData.append('smtp_tls', smtpTls ? '1' : '0');
        formData.append('enviar_email_automatico', autoEmail ? '1' : '0');
        formData.append('email_assunto_template', document.getElementById('c-email-assunto-tpl')?.value || '');
        formData.append('email_corpo_template', document.getElementById('c-email-corpo-tpl')?.value || '');
        const serieDps = (document.getElementById('c-serie-dps')?.value || '').trim();
        if (serieDps) formData.append('serie_dps_padrao', serieDps);
        const ultimoDps = document.getElementById('c-ultimo-dps')?.value;
        if (ultimoDps !== '' && ultimoDps !== undefined) {
            formData.append('ultimo_numero_dps', String(Math.max(0, parseInt(ultimoDps, 10) || 0)));
        }
    };
    
    try {
        if (editId) {
            const data = new FormData();
            data.append('razao_social', razao_social);
            data.append('description', descricao);
            if (isCurrentUserAdmin()) {
                data.append('save_path', save_path);
            }
            data.append('path_structure', path_structure);
            appendSmtpAndEmailFields(data, true);
            
            const authType = document.querySelector('input[name="auth_type"]:checked').value;
            if (authType === 'portal') {
                data.append('username', document.getElementById('c-user').value);
                const portalPass = document.getElementById('c-pass').value;
                if (portalPass) data.append('password', portalPass);
            } else {
                const certFile = document.getElementById('c-cert-file').files[0];
                if (certFile) {
                    data.append('cert_file', certFile);
                }
                const certPass = document.getElementById('c-cert-pass').value;
                if (certPass) data.append('cert_password', certPass);
            }
            
            await api(`/clients/${editId}`, 'PUT', data);
            delete modalEl.dataset.editId;
        } else {
            const data = new FormData();
            data.append('cnpj', cnpj);
            data.append('razao_social', razao_social);
            data.append('description', descricao);
            if (isCurrentUserAdmin() && save_path) {
                data.append('save_path', save_path);
            }
            data.append('path_structure', path_structure);
            appendSmtpAndEmailFields(data, false);
            
            const authType = document.querySelector('input[name="auth_type"]:checked').value;
            if (authType === 'portal') {
                data.append('username', document.getElementById('c-user').value);
                data.append('password', document.getElementById('c-pass').value);
            } else {
                const certFile = document.getElementById('c-cert-file').files[0];
                if (certFile) {
                    data.append('cert_file', certFile);
                }
                data.append('cert_password', document.getElementById('c-cert-pass').value);
            }
            await api('/clients', 'POST', data);
        }
        
        closeModal('modal-client');
        const title = document.querySelector('#modal-client .modal-header h3');
        if (title) {
            title.innerText = 'Adicionar Novo Cliente';
        }
        
        [
            'c-cnpj', 'c-razao', 'c-desc', 'c-user', 'c-pass', 'c-cert-pass',
            'c-save-path', 'c-path-structure', 'c-email', 'c-smtp-host',
            'c-smtp-user', 'c-smtp-pass', 'c-smtp-from',
            'c-email-assunto-tpl', 'c-email-corpo-tpl'
        ].forEach(id => {
            const el = document.getElementById(id);
            if (el) {
                el.value = '';
            }
        });
        const smtpPortEl = document.getElementById('c-smtp-port');
        if (smtpPortEl) smtpPortEl.value = '587';
        const smtpTlsEl = document.getElementById('c-smtp-tls');
        if (smtpTlsEl) smtpTlsEl.checked = true;
        const autoEmailEl = document.getElementById('c-auto-email');
        if (autoEmailEl) autoEmailEl.checked = false;
        const smtpBadge = document.getElementById('c-smtp-status-badge');
        if (smtpBadge) smtpBadge.style.display = 'none';
        const smtpPassReset = document.getElementById('c-smtp-pass');
        if (smtpPassReset) {
            delete smtpPassReset.dataset.usingDefault;
            smtpPassReset.placeholder = 'Senha SMTP';
        }
        const certFile = document.getElementById('c-cert-file');
        if (certFile) {
            certFile.value = '';
        }
        const certName = document.getElementById('c-cert-name');
        if (certName) {
            certName.textContent = 'Nenhum arquivo...';
        }
        
        await loadClients();
        completeTaskToast('Cliente Salvo', 'Cadastro da empresa atualizado com sucesso.', 3500);
    } catch (e) {
        await uiAlert({ title: 'Erro ao salvar cliente', message: e.message, variant: 'error' });
    }
}

export async function deleteClient(id) {
    const confirmed = await uiConfirm({
        title: 'Excluir Cliente Permanentemente',
        message: 'Tem certeza que deseja excluir este cliente? Toda a configuração, notas e arquivos físicos (certificados e downloads) serão apagados permanentemente.',
        confirmText: 'Sim, Excluir Tudo',
        cancelText: 'Cancelar',
        variant: 'danger',
        icon: 'trash',
    });
    if (confirmed) {
        try {
            await api(`/clients/${id}`, 'DELETE');
            
            // Se o cliente excluído estava ativo no filtro global, reseta para Todos os Clientes
            const currentSelected = state.getGlobalClientId();
            if (String(currentSelected) === String(id)) {
                state.setGlobalClient('', 'Todos os Clientes (Visão Geral)');
            }
            
            // Recarrega lista de clientes na tabela e no dropdown
            await loadClients();
            completeTaskToast('Cliente Excluído', 'Empresa e registros vinculados removidos.', 3500);
            
            // Atualiza estatísticas, gráficos, ranking e lista de notas em tempo real
            if (window.App) {
                if (window.App.loadDashboardStats) window.App.loadDashboardStats();
                if (window.App.loadDashboardChart) window.App.loadDashboardChart(window.App.chartPeriod || '12m');
                if (window.App.loadRanking) window.App.loadRanking();
                if (window.App.activePage === 'invoices' && window.App.loadInvoices) {
                    window.App.loadInvoices();
                }
            }
        } catch (e) {
            await uiAlert({ title: 'Erro ao excluir cliente', message: e.message, variant: 'error' });
        }
    }
}

export function toggleAuthType() {
    const authType = document.querySelector('input[name="auth_type"]:checked').value;
    const authPortal = document.getElementById('auth-portal');
    const authCert = document.getElementById('auth-cert');
    if (authPortal) authPortal.style.display = authType === 'portal' ? 'grid' : 'none';
    if (authCert) authCert.style.display = authType === 'cert' ? 'grid' : 'none';
    // Emissão/cancelamento via Portal Nacional (sem certificado A1) opera apenas em Produção
    const isEditing = Boolean((document.getElementById('c-id')?.value || '').trim());
    const ambEl = document.getElementById('c-ambiente');
    if (!isEditing && authType === 'portal' && ambEl && ambEl.value !== 'producao') {
        ambEl.value = 'producao';
        ambEl.dispatchEvent(new Event('change', { bubbles: true }));
    }
}

export function addPathTag(tag) {
    const input = document.getElementById('c-path-structure');
    if (!input) return;
    
    let val = input.value.trim();
    if (val && !val.endsWith('/') && !val.endsWith('\\')) {
        val += ' / ';
    }
    input.value = val + tag + ' / ';
    input.focus();
}

export function handlePathKey(e, input) {
    if (e.key === 'Enter' || e.key === ',') {
        e.preventDefault();
        let val = input.value.trim();
        if (val && !val.endsWith('/') && !val.endsWith('\\')) {
            input.value = val + ' / ';
        }
    }
}

export async function toggleExplorer() {
    const explorer = document.getElementById('folder-explorer');
    const btn = document.getElementById('btn-toggle-explorer');
    if (!explorer) return;
    
    if (explorer.style.display === 'none') {
        explorer.style.display = 'block';
        btn.innerText = 'Fechar';
        await browseFolders();
    } else {
        explorer.style.display = 'none';
        btn.innerText = 'Explorar';
    }
}

export async function browseFolders(path = null) {
    const list = document.getElementById('explorer-list');
    const current = document.getElementById('explorer-current');
    if (!list || !current) return;
    
    try {
        list.innerHTML = `<div style="padding:10px; font-size:11px; color:var(--text3);">Carregando...</div>`;
        const res = await api(`/system/list-folders${path ? '?path=' + encodeURIComponent(path) : ''}`);
        
        state.lastExploredPath = res.current;
        current.innerText = res.current;
        
        if (!res.folders || res.folders.length === 0) {
            list.innerHTML = `<div style="padding:10px; font-size:11px; color:var(--text3);">Vazio.</div>`;
            return;
        }

        list.innerHTML = res.folders.map(f => {
            const safePath = escapeAttr(String(f.path || '').replace(/\\/g, '/'));
            const safeName = escapeAttr(String(f.name || ''));
            return `
            <div class="explorer-item" data-path="${safePath}" style="padding:4px 8px; cursor:pointer; border-radius:4px; display:flex; align-items:center; gap:8px;">
                <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="${f.is_up ? 'var(--text3)' : 'var(--accent)'}" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>
                <span style="font-size:12px; color:var(--text2); font-weight:${f.is_up ? '400' : '500'}">${safeName}</span>
            </div>
        `;
        }).join('');

        list.querySelectorAll('.explorer-item').forEach(item => {
            item.addEventListener('click', () => {
                if (item.dataset.path) browseFolders(item.dataset.path);
            });
            item.onmouseover = () => item.style.background = 'var(--bg4)';
            item.onmouseout = () => item.style.background = 'transparent';
        });

    } catch (e) {
        list.innerHTML = `<div style="padding:10px; font-size:11px; color:var(--red-text);">Erro ao carregar.</div>`;
    }
}

export function selectCurrentFolder() {
    if (state.lastExploredPath) {
        const input = document.getElementById('c-save-path');
        if (input) input.value = state.lastExploredPath;
        toggleExplorer();
    }
}

export async function usarSmtpPadrao() {
    try {
        const res = await api('/clients/smtp/padrao');
        if (!res.has_env_values && !res.has_password) {
            if (res.desktop_smtp_ui_enabled) {
                const goConfig = await uiConfirm({
                    title: 'SMTP padrão não configurado',
                    message: 'Nenhum e-mail padrão foi salvo neste computador ainda. Deseja abrir Sistema & Administração para configurar o SMTP padrão do escritório agora?',
                    confirmText: 'Configurar Agora',
                    cancelText: 'Preencher Manualmente',
                    variant: 'primary',
                    icon: 'mail',
                });
                if (goConfig) {
                    closeModal('modal-client');
                    if (window.App?.showPage) {
                        await window.App.showPage('about');
                        setTimeout(() => {
                            const card = document.getElementById('about-desktop-smtp-card');
                            if (card) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            document.getElementById('dsmtp-host')?.focus();
                        }, 250);
                    }
                }
                return;
            }
            await uiAlert({
                title: 'SMTP padrão não definido',
                message: 'Nenhuma configuração SMTP padrão foi definida no arquivo .env (DEFAULT_SMTP_HOST / DEFAULT_SMTP_USER / DEFAULT_SMTP_PASSWORD). Preencha manualmente ou configure o .env.',
                variant: 'warning',
            });
            return;
        }

        if (res.smtp_host) document.getElementById('c-smtp-host').value = res.smtp_host;
        document.getElementById('c-smtp-port').value = res.smtp_port || 587;
        if (res.smtp_user) document.getElementById('c-smtp-user').value = res.smtp_user;
        if (res.smtp_from) document.getElementById('c-smtp-from').value = res.smtp_from;
        const emailEl = document.getElementById('c-email');
        if (emailEl && !emailEl.value.trim()) {
            emailEl.value = res.smtp_from || res.smtp_user || '';
        }
        const tlsEl = document.getElementById('c-smtp-tls');
        if (tlsEl) tlsEl.checked = Boolean(res.smtp_tls);

        const passEl = document.getElementById('c-smtp-pass');
        if (passEl) {
            passEl.value = '';
            if (res.has_password) {
                passEl.dataset.usingDefault = '1';
                passEl.placeholder = 'Usando senha padrão do .env ✓ (ou digite outra)';
            } else {
                delete passEl.dataset.usingDefault;
                passEl.placeholder = 'Informe a senha SMTP (DEFAULT_SMTP_PASSWORD vazio)';
            }
        }

        const badge = document.getElementById('c-smtp-status-badge');
        if (badge) {
            badge.style.display = 'inline-flex';
            badge.style.background = res.configured ? 'var(--green-bg)' : 'var(--amber-bg)';
            badge.style.color = res.configured ? 'var(--green-text)' : 'var(--amber-text)';
            badge.textContent = res.configured ? 'Padrão .env carregado' : 'Parcial (.env sem senha)';
        }
    } catch (e) {
        await uiAlert({ title: 'Erro ao carregar SMTP padrão', message: e.message, variant: 'error' });
    }
}

export async function conferirDpsClient(consultarAdn = false, ajustarContador = false) {
    const modalEl = document.getElementById('modal-client');
    const editId = modalEl?.dataset?.editId;
    if (!editId) {
        await uiAlert({
            title: 'Salve a empresa primeiro',
            message: 'A conferência de numeração DPS só pode ser executada em empresas já cadastradas.',
            variant: 'info',
        });
        return;
    }
    const serie = (document.getElementById('c-serie-dps')?.value || '900').trim() || '900';
    const box = document.getElementById('c-dps-audit-result');
    if (box) {
        box.style.display = 'block';
        box.textContent = consultarAdn
            ? 'Consultando lacunas na sequência DPS e no ADN Nacional...'
            : 'Analisando sequência de numeração DPS...';
    }
    try {
        const res = await api('/adn/dps/conferir', 'POST', {
            client_id: parseInt(editId, 10),
            serie,
            consultar_adn: Boolean(consultarAdn),
            ajustar_contador: Boolean(ajustarContador),
        });
        const ultimoEl = document.getElementById('c-ultimo-dps');
        if (ultimoEl && res.contador_ajustado) {
            ultimoEl.value = String(res.ultimo_numero_dps_novo ?? 0);
        }
        if (box) {
            const lacStr = (res.lacunas || []).length > 0
                ? `Lacunas livres (${res.total_lacunas}): ${(res.lacunas || []).slice(0, 20).join(', ')}${res.total_lacunas > 20 ? '...' : ''}`
                : 'Nenhuma lacuna na sequência!';
            const parts = [
                `Série ${res.serie} (${res.ambiente}) — Notas na série: ${res.total_notas_na_serie}`,
                `Maior ocupado: #${res.maior_numero_ocupado} · Próximo sugerido: #${res.proximo_numero_sugerido}`,
                lacStr,
            ];
            if (res.notas_backfill_xml > 0) parts.push(`XMLs sincronizados retroativamente: ${res.notas_backfill_xml}`);
            if (res.consultas_adn_executadas > 0) {
                parts.push(`ADN consultado: ${res.consultas_adn_executadas} lacuna(s), ${(res.recuperadas_adn || []).length} nota(s) recuperada(s).`);
            }
            if (res.contador_ajustado) {
                parts.push(`Contador recalibrado para #${res.ultimo_numero_dps_novo}.`);
            }
            box.style.display = 'block';
            box.textContent = parts.join(' | ');
        }
        completeTaskToast(
            'Conferência DPS Concluída',
            `${res.total_lacunas} lacuna(s) encontrada(s). Próximo sugerido: #${res.proximo_numero_sugerido}.`,
            4000
        );
        if (res.contador_ajustado) {
            await loadClients();
        }
    } catch (e) {
        if (box) {
            box.style.display = 'block';
            box.textContent = `Erro na conferência DPS: ${e.message}`;
        }
        await uiAlert({ title: 'Erro ao conferir numeração DPS', message: e.message, variant: 'error' });
    }
}

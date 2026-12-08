import { api, authFetch } from '../core/api.js';
import { state } from '../core/state.js';
import { showTaskToast, setTaskProgress, completeTaskToast, failTaskToast, hideTaskToast, uiAlert, uiConfirm, uiPrompt, escapeAttr, renderInvoiceFileButtons, renderInvoiceSummaryCells, initDateField } from '../core/ui.js';
import {
    getLocalMirrorState,
    chooseLocalMirrorDirectory,
    clearLocalMirrorDirectory,
    setAutoMirrorEnabled,
    mirrorInvoicesToLocalDir,
} from '../core/local-mirror.js';

let progressCloseTimer = null;
let loadedInvoicesCache = [];
let invoicesCurrentPage = 1;
let invoicesPageSize = 50;
let invoicesTotalPages = 1;
let invoicesTotalCount = 0;
let invoiceSearchTimer = null;
let invoicesRequestSeq = 0;
let compPickerYear = new Date().getFullYear();
let compPickerOutsideBound = false;

const MONTH_SHORT_NAMES = ['jan.', 'fev.', 'mar.', 'abr.', 'mai.', 'jun.', 'jul.', 'ago.', 'set.', 'out.', 'nov.', 'dez.'];
const MONTH_GRID_NAMES = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];

function formatCompetenciaLabel(ym) {
    const m = /^(\d{4})-(\d{2})$/.exec(String(ym || '').trim());
    if (!m) return 'Selecionar mês';
    const year = m[1];
    const idx = parseInt(m[2], 10) - 1;
    const label = MONTH_SHORT_NAMES[idx] || m[2];
    return `${label} de ${year}`;
}

function syncCompMonthLabel() {
    const monthInput = document.getElementById('comp-month');
    const labelEl = document.getElementById('comp-month-label');
    if (!monthInput || !labelEl) return;
    if (!monthInput.value) {
        monthInput.value = new Date().toISOString().slice(0, 7);
    }
    labelEl.textContent = formatCompetenciaLabel(monthInput.value);
}

function renderCompMonthGrid() {
    const yearEl = document.getElementById('comp-picker-year');
    const gridEl = document.getElementById('comp-picker-grid');
    const monthInput = document.getElementById('comp-month');
    if (!yearEl || !gridEl) return;

    yearEl.textContent = String(compPickerYear);
    const activeVal = monthInput?.value || '';
    gridEl.innerHTML = MONTH_GRID_NAMES.map((name, idx) => {
        const mm = String(idx + 1).padStart(2, '0');
        const ym = `${compPickerYear}-${mm}`;
        const isActive = ym === activeVal;
        return `<button type="button" class="month-picker-cell${isActive ? ' is-active' : ''}" onclick="App.selectCompMonth('${mm}')">${name}</button>`;
    }).join('');
}

export function toggleCompMonthPicker(event) {
    if (event) event.stopPropagation();
    const popover = document.getElementById('comp-month-popover');
    if (!popover) return;
    if (!compPickerOutsideBound) {
        compPickerOutsideBound = true;
        document.addEventListener('click', (evt) => {
            const wrap = document.getElementById('comp-month-wrap');
            const pop = document.getElementById('comp-month-popover');
            if (pop && wrap && !wrap.contains(evt.target)) {
                pop.style.display = 'none';
            }
        });
    }
    const isOpen = popover.style.display === 'block';
    if (isOpen) {
        popover.style.display = 'none';
        return;
    }
    const curVal = document.getElementById('comp-month')?.value || '';
    const match = /^(\d{4})-(\d{2})$/.exec(curVal);
    if (match) compPickerYear = parseInt(match[1], 10);
    renderCompMonthGrid();
    popover.style.display = 'block';
}

export function shiftCompPickerYear(delta) {
    compPickerYear += Number(delta) || 0;
    renderCompMonthGrid();
}

export function selectCompMonth(mm) {
    const monthInput = document.getElementById('comp-month');
    const popover = document.getElementById('comp-month-popover');
    if (monthInput) {
        monthInput.value = `${compPickerYear}-${mm}`;
        syncCompMonthLabel();
    }
    if (popover) popover.style.display = 'none';
    loadCompetenciaReport();
}

function extractDownloadFilename(contentDisposition, fallbackPath) {
    if (contentDisposition) {
        const utf8Match = contentDisposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
        if (utf8Match && utf8Match[1]) {
            try {
                return decodeURIComponent(utf8Match[1].trim().replace(/^"|"$/g, ''));
            } catch (_) {}
        }
        const plainMatch = contentDisposition.match(/filename\s*=\s*("?)([^";]+)\1/i);
        if (plainMatch && plainMatch[2]) {
            return plainMatch[2].trim();
        }
    }
    const parts = String(fallbackPath || '').split(/[/\\]/).filter(Boolean);
    return parts.length > 0 ? parts[parts.length - 1] : 'documento';
}

export async function triggerDownload(path) {
    if (!path) return;
    try {
        const res = await authFetch(`/api/download/file?path=${encodeURIComponent(path)}`);
        if (!res.ok) {
            if (res.status === 401 && window.App && window.App.logout) {
                window.App.logout(true);
            }
            let msg = await res.text();
            try {
                const parsed = JSON.parse(msg);
                if (parsed && parsed.detail) msg = parsed.detail;
            } catch (_) {}
            const finalMsg = msg || `Erro HTTP ${res.status} ao baixar o arquivo.`;
            failTaskToast('Falha no Download', finalMsg);
            await uiAlert({ title: 'Erro ao baixar arquivo', message: finalMsg, variant: 'error' });
            return;
        }

        const blob = await res.blob();
        const filename = extractDownloadFilename(res.headers.get('Content-Disposition'), path);
        const blobUrl = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = blobUrl;
        link.download = filename;
        link.style.display = 'none';
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(blobUrl), 1500);
    } catch (e) {
        const errMsg = e?.message || 'Não foi possível concluir o download do arquivo.';
        failTaskToast('Falha no Download', errMsg);
        await uiAlert({ title: 'Erro ao baixar arquivo', message: errMsg, variant: 'error' });
    }
}

export async function convertHtmlToXmlAndPdf(invoiceId, htmlPath, status = 'NORMAL') {
    try {
        showTaskToast('Convertendo HTML', 'Gerando XML a partir do HTML baixado...', { progress: 30, autoProgress: false });
        const resXml = await api('/download/html-to-xml', 'POST', {
            invoice_id: invoiceId || null,
            html_path: htmlPath || null,
        });

        setTaskProgress(70, 'Enviando XML gerado para conversão em PDF...', 'Gerando PDF (pynfse)');
        const resPdf = await api('/download/xml-to-pdf', 'POST', {
            invoice_id: invoiceId || resXml.invoice_id || null,
            xml_content: resXml.xml_content,
            xml_path: resXml.xml_path,
            status: status || 'NORMAL',
        });

        await loadInvoices();
        completeTaskToast('Conversão Concluída', 'XML e PDF gerados com sucesso!', 3500);
        if (resPdf && resPdf.pdf_path) {
            triggerDownload(resPdf.pdf_path);
        }
    } catch (e) {
        failTaskToast('Falha na Conversão', e.message);
        await uiAlert({ title: 'Erro ao converter HTML em XML/PDF', message: e.message, variant: 'error' });
    }
}

function syncClearInvoicesVisibility() {
    const btn = document.getElementById('btn-clear-invoices');
    const divider = document.getElementById('btn-clear-invoices-divider');
    if (!btn) return;
    let isAdmin = false;
    try {
        const raw = localStorage.getItem('nfse_user');
        const user = raw ? JSON.parse(raw) : null;
        isAdmin = user?.role === 'admin';
    } catch (_) {}
    btn.style.display = isAdmin ? 'flex' : 'none';
    if (divider) divider.style.display = isAdmin ? 'block' : 'none';
}

function renderInvoicesPagination() {
    const bar = document.getElementById('invoices-pagination');
    const info = document.getElementById('invoices-pagination-info');
    const label = document.getElementById('invoices-page-label');
    const btnPrev = document.getElementById('btn-inv-prev');
    const btnNext = document.getElementById('btn-inv-next');
    const sizeSel = document.getElementById('invoices-page-size');
    if (!bar) return;

    if (invoicesTotalCount === 0) {
        bar.style.display = 'none';
        return;
    }
    bar.style.display = 'flex';
    const startIdx = (invoicesCurrentPage - 1) * invoicesPageSize + 1;
    const endIdx = Math.min(invoicesCurrentPage * invoicesPageSize, invoicesTotalCount);
    if (info) {
        info.textContent = `Mostrando ${startIdx}–${endIdx} de ${invoicesTotalCount} nota(s)`;
    }
    if (label) {
        label.textContent = `${invoicesCurrentPage} / ${invoicesTotalPages}`;
    }
    if (btnPrev) btnPrev.disabled = invoicesCurrentPage <= 1;
    if (btnNext) btnNext.disabled = invoicesCurrentPage >= invoicesTotalPages;
    if (sizeSel && String(sizeSel.value) !== String(invoicesPageSize)) {
        sizeSel.value = String(invoicesPageSize);
    }
}

export function debouncedInvoiceSearch() {
    clearTimeout(invoiceSearchTimer);
    invoiceSearchTimer = setTimeout(() => {
        loadInvoices(1);
    }, 260);
}

export function changeInvoicePage(delta) {
    const target = invoicesCurrentPage + Number(delta || 0);
    if (target < 1 || target > invoicesTotalPages) return;
    loadInvoices(target);
}

export function changeInvoicePageSize(rawSize) {
    const parsed = parseInt(rawSize, 10);
    if (!Number.isFinite(parsed) || parsed < 10) return;
    invoicesPageSize = Math.min(200, parsed);
    loadInvoices(1);
}

export async function loadInvoices(page = null) {
    const tbody = document.getElementById('invoices-table-body');
    if (!tbody) return;
    if (page !== null && Number.isFinite(Number(page))) {
        invoicesCurrentPage = Math.max(1, Number(page));
    }
    syncClearInvoicesVisibility();
    syncCompMonthLabel();
    initDatePickers();

    const typeEl = document.getElementById('filter-type');
    const type = typeEl ? typeEl.value : 'emitidas';
    const clientId = state.getGlobalClientId();

    const dataInicio = document.getElementById('filter-start')?.value || '';
    const dataFim = document.getElementById('filter-end')?.value || '';
    const searchQ = (document.getElementById('filter-search')?.value || '').trim();
    const statusFilter = (document.getElementById('filter-status')?.value || '').trim();

    const qs = new URLSearchParams({
        tipo: type,
        data_inicio: dataInicio,
        data_fim: dataFim,
        page: String(invoicesCurrentPage),
        page_size: String(invoicesPageSize),
    });
    if (clientId) qs.set('client_id', String(clientId));
    if (searchQ) qs.set('q', searchQ);
    if (statusFilter) qs.set('status', statusFilter);

    const reqSeq = ++invoicesRequestSeq;
    try {
        const res = await api(`/invoices/paged?${qs.toString()}`);
        if (reqSeq !== invoicesRequestSeq) return;
        const items = Array.isArray(res?.items) ? res.items : (Array.isArray(res) ? res : []);
        loadedInvoicesCache = items;
        invoicesTotalCount = Number(res?.total ?? items.length);
        invoicesTotalPages = Math.max(1, Number(res?.total_pages ?? 1));
        invoicesCurrentPage = Math.min(Math.max(1, Number(res?.page ?? invoicesCurrentPage)), invoicesTotalPages);

        const fmt = v => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(v);
        refreshLocalMirrorBar();
        renderInvoicesPagination();

        const chkAll = document.getElementById('check-all');
        if (chkAll) chkAll.checked = false;
        updateInvoiceSelectionBar();

        if (loadedInvoicesCache.length === 0) {
            tbody.innerHTML = `<tr><td colspan="7"><div class="empty-state"><svg viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg><div class="empty-state-title">Nenhuma nota encontrada</div></div></td></tr>`;
            loadCompetenciaReport();
            return;
        }

        tbody.innerHTML = loadedInvoicesCache.map(i => renderInvoiceRow(i, fmt)).join('');
        updateInvoiceSelectionBar();
        loadCompetenciaReport();
    } catch (e) {
        console.error('Erro ao carregar notas:', e);
    }
}

function initDatePickers() {
    const startEl = document.getElementById('filter-start');
    const endEl = document.getElementById('filter-end');
    if (!startEl && !endEl) return;

    const now = new Date();
    const yyyy = now.getFullYear();
    const mm = String(now.getMonth() + 1).padStart(2, '0');
    const lastDay = String(new Date(yyyy, now.getMonth() + 1, 0).getDate()).padStart(2, '0');

    if (startEl && !startEl.value.trim()) {
        startEl.value = `01/${mm}/${yyyy}`;
    }
    if (endEl && !endEl.value.trim()) {
        endEl.value = `${lastDay}/${mm}/${yyyy}`;
    }

    initDateField('filter-start', {
        mode: 'br',
        onChange: () => loadInvoices(1),
    });
    initDateField('filter-end', {
        mode: 'br',
        onChange: () => loadInvoices(1),
    });
}

function renderInvoiceRow(i, fmt) {
    const files = renderInvoiceFileButtons(i, 'Pendente');

    let actions = `
        <button type="button" class="btn btn-secondary btn-sm" onclick="window.App.sendInvoiceEmailPrompt(${i.id}, this.dataset.email); return false;" data-email="${escapeAttr(i.tomador_email || '')}" title="Enviar XML + PDF por E-mail">
            <svg viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>
            E-mail
        </button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="window.App.shareInvoiceWhatsApp(this.dataset); return false;" data-numero="${escapeAttr(i.numero || '')}" data-valor="${escapeAttr(String(i.valor ?? 0))}" data-tomador="${escapeAttr(i.tomador_nome || '')}" data-chave="${escapeAttr(i.chave || '')}" data-data="${escapeAttr(i.data_emissao || '')}" title="Compartilhar resumo da NFS-e no WhatsApp">
            <svg viewBox="0 0 24 24"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>
            WhatsApp
        </button>
    `;
    if (i.status !== 'cancelada' && i.chave && i.chave.length === 50) {
        actions += `
            <button type="button" class="btn btn-secondary btn-sm btn-action-danger" onclick="window.App.cancelInvoicePrompt(${i.id}, this.dataset.chave); return false;" data-chave="${escapeAttr(i.chave)}" title="Cancelar NFS-e no ADN (e101101)">
                <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>
                Cancelar
            </button>
        `;
    }
    
    return `
        <tr>
            <td><input type="checkbox" class="row-check" value="${i.id}" data-xml="${escapeAttr(i.xml_path)}" data-pdf="${escapeAttr(i.pdf_path)}" data-client-id="${i.client_id}" onchange="App.updateInvoiceSelectionBar()"></td>
            ${renderInvoiceSummaryCells(i, fmt(i.valor))}
            <td>${files}</td>
            <td><div class="table-actions-inline">${actions}</div></td>
        </tr>
    `;
}

export function updateInvoiceSelectionBar() {
    const bar = document.getElementById('invoices-bulk-bar');
    const countEl = document.getElementById('invoices-bulk-count');
    const labelEl = document.getElementById('invoices-bulk-label');
    const checked = document.querySelectorAll('.row-check:checked').length;
    if (countEl) countEl.textContent = String(checked);
    if (labelEl) labelEl.textContent = checked === 1 ? 'nota selecionada' : 'notas selecionadas';
    if (bar) bar.classList.toggle('is-visible', checked > 0);
}

export function clearInvoiceSelection() {
    const chkAll = document.getElementById('check-all');
    if (chkAll) chkAll.checked = false;
    document.querySelectorAll('.row-check:checked').forEach(chk => { chk.checked = false; });
    updateInvoiceSelectionBar();
}

export function setFilterType(val, text) {
    const el = document.getElementById('filter-type');
    if (el) el.value = val;
    const btnSpan = document.querySelector('#filter-type-btn span');
    if (btnSpan) btnSpan.innerText = text;
    
    document.querySelectorAll('.dropdown-menu.show').forEach(m => m.classList.remove('show'));
    loadInvoices(1);
}

export function toggleSelectAll(cb) {
    document.querySelectorAll('.row-check').forEach(chk => chk.checked = cb.checked);
    updateInvoiceSelectionBar();
}

export async function downloadBatch() {
    const selected = Array.from(document.querySelectorAll('.row-check:checked'));
    if (selected.length === 0) {
        await uiAlert({ title: 'Nenhuma nota selecionada', message: 'Selecione pelo menos uma nota na lista para baixar.', variant: 'warning' });
        return;
    }
    
    const invoiceIds = selected.map(chk => chk.value);
    const paths = [];
    const missing = [];
    
    selected.forEach(chk => {
        const xml = chk.dataset.xml;
        const pdf = chk.dataset.pdf;
        const hasXml = xml && xml !== 'null';
        const hasPdf = pdf && pdf !== 'null';
        
        if (hasXml && hasPdf) {
            paths.push(xml);
            paths.push(pdf);
        } else {
            missing.push(chk.value);
        }
    });
    
    if (missing.length > 0) {
        let clientId = state.getGlobalClientId();
        
        if (!clientId && selected.length > 0) {
            clientId = selected[0].dataset.clientId;
        }

        if (!clientId) {
            await uiAlert({ title: 'Empresa não identificada', message: 'Não foi possível identificar o cliente para o download.', variant: 'warning' });
            return;
        }

        const actionType = document.getElementById('filter-type').value;
        
        try {
            const res = await api('/download/sync-portal', 'POST', {
                client_id: parseInt(clientId),
                action_type: actionType,
                invoice_ids: invoiceIds.map(id => parseInt(id))
            });
            state.currentTask = res.task_id;
            document.getElementById('sync-indicator').style.display = 'flex';
            showTaskToast('Download Iniciado', 'Buscando arquivos no portal da NFSe...', { progress: 5, autoProgress: false });
        } catch (e) {
            await uiAlert({ title: 'Erro ao iniciar download', message: e.message, variant: 'error' });
        }
        return;
    }
    
    if (paths.length === 0) {
        await uiAlert({ title: 'Arquivos indisponíveis', message: 'Nenhum arquivo disponível para as notas selecionadas no momento.', variant: 'info' });
        return;
    }

    if (selected.length <= 100) {
        for (const path of paths) {
            await triggerDownload(path);
            await new Promise(resolve => setTimeout(resolve, 180));
        }
        return;
    }
    
    try {
        showTaskToast('Compactando Lote', 'Gerando arquivo ZIP com os documentos selecionados...', { autoProgress: true });
        const res = await api('/download/batch', 'POST', {arquivos: paths});
        completeTaskToast('Lote Pronto', 'Download do arquivo ZIP iniciado.', 3500);
        await triggerDownload(res.zip_path);
    } catch (e) {
        failTaskToast('Erro ao Gerar Lote', e.message);
        await uiAlert({ title: 'Erro ao gerar lote', message: e.message, variant: 'error' });
    }
}

export async function startSync() {
    const data_inicio = document.getElementById('filter-start').value;
    const data_fim = document.getElementById('filter-end').value;
    const tipo = document.getElementById('filter-type').value;
    const client_id = state.getGlobalClientId();
    
    if (!client_id) {
        await uiAlert({ title: 'Selecione uma empresa', message: 'Selecione um cliente no seletor do topo da página antes de sincronizar.', variant: 'warning' });
        return;
    }
    
    const payload = { data_inicio, data_fim, tipo, client_id };
    
    try {
        const res = await api('/sync', 'POST', payload);
        state.currentTask = res.task_id;
        document.getElementById('sync-indicator').style.display = 'flex';
        showTaskToast('Sincronização Iniciada', 'As notas estão sendo buscadas no portal...', { progress: 5, autoProgress: false });
    } catch (e) {
        await uiAlert({ title: 'Erro ao iniciar sincronização', message: e.message, variant: 'error' });
    }
}

function closeProgressIndicatorsAfterDelay(delayMs = 5000) {
    if (progressCloseTimer) {
        clearTimeout(progressCloseTimer);
    }

    progressCloseTimer = setTimeout(() => {
        const syncIndicator = document.getElementById('sync-indicator');
        if (syncIndicator) {
            syncIndicator.style.display = 'none';
        }
        hideTaskToast();
        progressCloseTimer = null;
    }, delayMs);
}

export async function pollTask() {
    if (!state.currentTask) return;
    try {
        const res = await api(`/tasks/${state.currentTask}`);
        const pct = res.progress || 0;
        
        setTaskProgress(pct, res.message || 'Processando...');
        
        if (res.status === 'completed') {
            state.currentTask = null;
            completeTaskToast('Sincronização Concluída', res.message || 'Concluído com sucesso!', 5000);
            closeProgressIndicatorsAfterDelay(5000);
            setTimeout(async () => {
                await loadInvoices();
                await runAutoMirrorAfterSync();
            }, 800);
        } else if (res.status === 'failed') {
            state.currentTask = null;
            failTaskToast('Falha na Tarefa', res.message || 'Erro desconhecido', 6000);
            closeProgressIndicatorsAfterDelay(6000);
        }
    } catch (e) {
        console.warn("Poll erro:", e);
        state.currentTask = null;
    }
}

export async function syncCofreAdn() {
    const client_id = state.getGlobalClientId();
    if (!client_id) {
        await uiAlert({ title: 'Cliente não selecionado', message: 'Selecione um cliente com Certificado A1 no topo para sincronizar o Cofre ADN.', variant: 'warning' });
        return;
    }
    try {
        showTaskToast('Cofre ADN (DistDFe/NSU)', 'Sincronizando notas emitidas e recebidas no Ambiente Nacional...', { autoProgress: true });
        const res = await api('/adn/cofre/sincronizar', 'POST', {
            client_id: parseInt(client_id, 10),
            max_paginas: 5,
        });
        await loadInvoices();
        completeTaskToast('Cofre ADN Sincronizado', `${res.novas_notas} nova(s) nota(s), NSU atual: ${res.ultimo_nsu}.`, 4500);
        await runAutoMirrorAfterSync();
    } catch (e) {
        failTaskToast('Erro no Cofre ADN', e.message);
        await uiAlert({ title: 'Erro ao sincronizar Cofre ADN', message: e.message, variant: 'error' });
    }
}

export async function sendInvoiceEmailPrompt(invoiceId, defaultEmail = '') {
    const destinatario = await uiPrompt({
        title: 'Enviar NFS-e por E-mail',
        subtitle: 'Informe o e-mail do destinatário para encaminhar os arquivos fiscais desta nota.',
        label: 'E-mail do destinatário',
        type: 'email',
        placeholder: 'cliente@empresa.com.br',
        defaultValue: defaultEmail || '',
        infoBadge: 'Serão anexados automaticamente o XML oficial da NFS-e e o DANFSe em PDF.',
        confirmText: 'Enviar E-mail',
        cancelText: 'Cancelar',
        variant: 'primary',
        icon: 'mail',
        emptyMessage: 'Informe o e-mail do destinatário.',
        validate: (val) => {
            const emails = val.split(/[;,]/).map(s => s.trim()).filter(Boolean);
            const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
            if (emails.length === 0 || emails.some(em => !emailRegex.test(em))) {
                return 'Informe um endereço de e-mail válido (ex: contato@empresa.com.br).';
            }
            return null;
        },
    });
    if (!destinatario) return;
    try {
        showTaskToast('Enviando E-mail', `Preparando XML + DANFSe e enviando para ${destinatario}...`, { autoProgress: true });
        const res = await api(`/adn/nfse/${invoiceId}/enviar-email`, 'POST', { destinatario });
        const anexosStr = (res.anexos || []).map(a => a.toUpperCase()).join(' + ');
        completeTaskToast('E-mail Enviado', `Enviado para ${res.destinatario}${anexosStr ? ` (${anexosStr})` : ''}!`, 5000);
    } catch (e) {
        failTaskToast('Falha ao Enviar E-mail', e.message);
        await uiAlert({ title: 'Erro ao enviar e-mail', message: e.message, variant: 'error', icon: 'mail' });
    }
}

export async function cancelInvoicePrompt(invoiceId, chaveNfse) {
    const motivo = await uiPrompt({
        title: 'Cancelar NFS-e no ADN',
        subtitle: 'Esta operação gera e transmite o evento e101101 de cancelamento junto ao Ambiente Nacional.',
        infoBadge: `Chave de acesso: ${chaveNfse}`,
        infoMono: true,
        label: 'Justificativa do cancelamento',
        type: 'textarea',
        placeholder: 'Descreva o motivo do cancelamento...',
        defaultValue: 'Cancelamento efetuado devido a erro no preenchimento da nota fiscal.',
        minLength: 15,
        confirmText: 'Confirmar Cancelamento',
        cancelText: 'Voltar',
        variant: 'danger',
        icon: 'warning',
    });
    if (!motivo || motivo.trim().length < 15) return;
    try {
        showTaskToast('Cancelando NFS-e', 'Processando cancelamento da nota fiscal...', { autoProgress: true });
        const res = await api('/adn/nfse/cancelar', 'POST', {
            invoice_id: invoiceId,
            chave_nfse: chaveNfse,
            motivo_codigo: 1,
            motivo_descricao: motivo.trim(),
            transmitir: true,
        });
        await loadInvoices();
        const retorno = res?.retorno_adn || {};
        if (retorno.sucesso === false) {
            const errMsg = retorno.mensagem || 'Não foi possível transmitir o cancelamento da NFS-e.';
            failTaskToast('Cancelamento não concluído', errMsg);
            await uiAlert({ title: 'Cancelamento não concluído', message: errMsg, variant: 'error' });
            return;
        }
        const viaPortal = res?.canal_cancelamento === 'portal_nacional';
        completeTaskToast(
            'NFS-e Cancelada',
            viaPortal
                ? 'Nota cancelada com sucesso pelo Portal Nacional (usuário e senha).'
                : 'Evento de cancelamento processado com sucesso.',
            4500
        );
    } catch (e) {
        failTaskToast('Erro ao Cancelar NFS-e', e.message);
        await uiAlert({ title: 'Erro ao cancelar NFS-e', message: e.message, variant: 'error' });
    }
}

export async function cancelSelectedInvoicesBatch() {
    const selected = Array.from(document.querySelectorAll('.row-check:checked'));
    const invoiceIds = selected.map(chk => parseInt(chk.value, 10)).filter(n => !Number.isNaN(n));
    if (invoiceIds.length === 0) {
        await uiAlert({
            title: 'Nenhuma nota selecionada',
            message: 'Marque uma ou mais notas emitidas/autorizadas na tabela para estornar em lote.',
            variant: 'warning',
        });
        return;
    }

    const motivo = await uiPrompt({
        title: `Cancelar ${invoiceIds.length} NFS-e(s) no ADN`,
        subtitle: 'Envia o evento fiscal e101101 de cancelamento para cada nota selecionada.',
        label: 'Justificativa do cancelamento em lote (mín. 15 caracteres)',
        type: 'textarea',
        defaultValue: 'Cancelamento em lote efetuado devido a erro na emissão dos documentos.',
        minLength: 15,
        confirmText: `Confirmar Cancelamento (${invoiceIds.length})`,
        cancelText: 'Voltar',
        variant: 'danger',
        icon: 'warning',
    });
    if (!motivo || motivo.trim().length < 15) return;

    try {
        showTaskToast('Estornando Selecionadas', `Processando cancelamento de ${invoiceIds.length} nota(s)...`, { autoProgress: true });
        const res = await api('/adn/nfse/cancelar-lote', 'POST', {
            invoice_ids: invoiceIds,
            motivo_codigo: 1,
            motivo_descricao: motivo.trim(),
            transmitir: true,
        });
        completeTaskToast(
            'Cancelamento em Lote Concluído',
            `Canceladas: ${res.canceladas} | Ignoradas: ${res.ignoradas} | Erros: ${res.erros}`,
            5000
        );
        await loadInvoices();
        await uiAlert({
            title: 'Resultado do Cancelamento em Lote',
            message: `Total selecionado: ${res.total}\nCanceladas: ${res.canceladas}\nIgnoradas: ${res.ignoradas}\nErros: ${res.erros}`,
            variant: res.erros > 0 ? 'warning' : 'success',
        });
    } catch (e) {
        failTaskToast('Erro no Cancelamento em Lote', e.message);
        await uiAlert({ title: 'Erro ao cancelar notas selecionadas', message: e.message, variant: 'error' });
    }
}

export async function enrichFromXml() {
    const btn = document.getElementById('btn-enrich');
    if (btn) {
        btn.disabled = true;
        btn.style.opacity = '0.5';
    }
    
    const clientId = state.getGlobalClientId();
    let url = `/analytics/enrich-xml`;
    if (clientId) url += `?client_id=${clientId}`;
    
    try {
        showTaskToast('Enriquecimento', 'Lendo arquivos XML para preencher valores faltantes...', { autoProgress: true });
        const res = await api(url, 'POST');
        completeTaskToast('Valores Atualizados', res.message || 'XMLs processados com sucesso.', 4500);
        
        if (window.App && window.App.loadDashboardStats) {
            await window.App.loadDashboardStats();
            await window.App.loadDashboardChart(state.chartPeriod);
        }
    } catch (e) {
        failTaskToast('Erro no Enriquecimento', 'Não foi possível enriquecer os dados via XML.');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.style.opacity = '1';
        }
    }
}

export async function loadCompetenciaReport() {
    const grid = document.getElementById('comp-summary-grid');
    if (!grid) return;

    const monthInput = document.getElementById('comp-month');
    if (monthInput && !monthInput.value) {
        monthInput.value = new Date().toISOString().slice(0, 7);
    }
    syncCompMonthLabel();
    const competencia = monthInput?.value || new Date().toISOString().slice(0, 7);
    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({ competencia, format: 'json' });
    if (clientId) qs.set('client_id', String(clientId));

    try {
        const res = await api(`/reports/competencia?${qs.toString()}`);
        const r = res.resumo || {};
        const fmt = v => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(v || 0);
        grid.innerHTML = `
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Emitidas Ativas (${r.qtd_emitidas_ativas || 0})</div>
              <div style="font-weight:700; color:var(--green); font-size:14px;">${fmt(r.total_emitidas_bruto)}</div>
              <div style="color:var(--text3); font-size:11px;">Líquido: ${fmt(r.total_emitidas_liquido)}</div>
            </div>
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Recebidas Ativas (${r.qtd_recebidas_ativas || 0})</div>
              <div style="font-weight:700; color:var(--accent); font-size:14px;">${fmt(r.total_recebidas)}</div>
              <div style="color:var(--text3); font-size:11px;">Saldo: ${fmt(r.saldo_operacional)}</div>
            </div>
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Tributos (Emitidas Ativas)</div>
              <div style="font-weight:700; font-size:13px;">ISS: ${fmt(r.total_iss)}</div>
              <div style="color:var(--text3); font-size:11px;">IBS: ${fmt(r.total_ibs)} | CBS: ${fmt(r.total_cbs)}</div>
            </div>
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Exceções na Competência</div>
              <div style="font-weight:700; font-size:13px;">Canceladas/Subst.: ${r.qtd_canceladas_substituidas || 0}</div>
              <div style="color:var(--text3); font-size:11px;">Fila Contingência: ${r.qtd_pendentes_fila || 0}</div>
            </div>
        `;
        const inlineSummary = document.getElementById('comp-summary-inline');
        if (inlineSummary) {
            const ativasCnt = Number(r.qtd_emitidas_ativas || 0);
            const ativasVal = fmt(r.total_emitidas_bruto || 0);
            inlineSummary.textContent = `${formatCompetenciaLabel(competencia)} · ${ativasCnt} emitida(s) · ${ativasVal}`;
        }
        loadApuracaoSplitReport();
    } catch (e) {
        grid.innerHTML = `<div style="color:var(--red); font-size:12px;">Erro ao carregar competência: ${escapeAttr(e.message)}</div>`;
    }
}

export async function loadApuracaoSplitReport() {
    const grid = document.getElementById('split-apuracao-grid');
    const tbody = document.getElementById('split-scenarios-tbody');
    if (!grid || !tbody) return;

    const competencia = document.getElementById('comp-month')?.value || new Date().toISOString().slice(0, 7);
    const clientId = state.getGlobalClientId();
    const aliqCbs = document.getElementById('split-aliq-cbs')?.value || '8.8';
    const aliqIbs = document.getElementById('split-aliq-ibs')?.value || '17.7';
    const fatOverride = (document.getElementById('split-fat-override')?.value || '').trim();
    const compOverride = (document.getElementById('split-comp-override')?.value || '').trim();

    const qs = new URLSearchParams({
        competencia,
        aliquota_cbs: aliqCbs,
        aliquota_ibs: aliqIbs,
    });
    if (clientId) qs.set('client_id', String(clientId));
    if (fatOverride !== '') qs.set('faturamento_simulado', fatOverride);
    if (compOverride !== '') qs.set('compras_simuladas', compOverride);

    try {
        const res = await api(`/reports/apuracao-split?${qs.toString()}`);
        const ap = res.apuracao || {};
        const sim = res.simulacao_split_payment || {};
        const reg = res.client_regime_info || {};
        const fmt = v => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(v || 0);
        const fmtPct = v => `${Number(v || 0).toFixed(2).replace('.', ',')}%`;

        const banner = document.getElementById('split-regime-banner');
        if (banner) {
            if (reg.aviso_regime) {
                banner.style.display = 'block';
                banner.textContent = reg.aviso_regime;
            } else {
                banner.style.display = 'none';
            }
        }

        const situacaoLabel = ap.situacao === 'a_recolher'
            ? 'A recolher'
            : (ap.situacao === 'saldo_credor' ? 'Saldo credor' : 'Zerado');
        const saldoColor = ap.situacao === 'a_recolher'
            ? 'var(--amber, #f59e0b)'
            : (ap.situacao === 'saldo_credor' ? 'var(--green)' : 'var(--text)');

        grid.innerHTML = `
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Débitos IBS/CBS (${ap.emitidas_ativas || 0} emitidas)</div>
              <div style="font-weight:700; font-size:14px; color:var(--text);">${fmt(ap.debito_total)}</div>
              <div style="color:var(--text3); font-size:11px;">IBS: ${fmt(ap.debito_ibs)} | CBS: ${fmt(ap.debito_cbs)}</div>
            </div>
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Créditos Elegíveis (${ap.recebidas_elegiveis || 0}/${ap.recebidas_ativas || 0} receb.)</div>
              <div style="font-weight:700; font-size:14px; color:var(--green);">${fmt(ap.credito_total)}</div>
              <div style="color:var(--text3); font-size:11px;">IBS: ${fmt(ap.credito_ibs)} | CBS: ${fmt(ap.credito_cbs)}</div>
            </div>
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Saldo Apuração Assistida (${situacaoLabel})</div>
              <div style="font-weight:700; font-size:14px; color:${saldoColor};">${fmt(Math.abs(ap.saldo_total || 0))}</div>
              <div style="color:var(--text3); font-size:11px;">IBS: ${fmt(ap.saldo_ibs)} | CBS: ${fmt(ap.saldo_cbs)}</div>
            </div>
            <div style="padding:10px 12px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
              <div style="color:var(--text3); font-size:11px;">Base Simulada Split Payment</div>
              <div style="font-weight:700; font-size:14px; color:var(--accent);">${fmt(sim.faturamento_base)}</div>
              <div style="color:var(--text3); font-size:11px;">Créditos base: ${fmt(sim.compras_creditaveis_base)}</div>
            </div>
        `;

        const cenarios = Array.isArray(sim.cenarios) ? sim.cenarios : [];
        const cen2027 = cenarios.find(c => c.periodo === '2027–2028');
        const inlineEl = document.getElementById('split-summary-inline');
        if (inlineEl) {
            const impact27 = cen2027 ? fmt(cen2027.retencao_simplificada) : fmt(0);
            inlineEl.textContent = `Saldo IBS/CBS: ${fmt(ap.saldo_total)} · Split 2027 est.: ${impact27}/mês`;
        }

        tbody.innerHTML = cenarios.map(c => `
            <tr>
              <td>
                <strong>${escapeAttr(c.periodo)}</strong>
                <div style="font-size:11px; color:var(--text3);">${escapeAttr(c.descricao)}</div>
              </td>
              <td style="font-family:var(--mono); font-size:12px;">
                <strong>${fmtPct(c.aliquota_total)}</strong>
                <div style="font-size:11px; color:var(--text3);">CBS ${fmtPct(c.aliquota_cbs)} + IBS ${fmtPct(c.aliquota_ibs)}</div>
              </td>
              <td style="font-family:var(--mono); font-size:12px; color:${c.retencao_efetiva ? 'var(--amber, #f59e0b)' : 'var(--text3)'};">
                ${c.retencao_efetiva ? fmt(c.retencao_simplificada) : 'R$ 0,00 (teste)'}
              </td>
              <td style="font-family:var(--mono); font-size:12px;">${fmt(c.caixa_liquido_simplificado)}</td>
              <td style="font-family:var(--mono); font-size:12px; color:var(--accent);">
                ${c.retencao_efetiva ? fmt(c.retencao_inteligente) : 'R$ 0,00 (teste)'}
                ${c.economia_caixa_inteligente > 0 ? `<div style="font-size:10.5px; color:var(--green);">-${fmt(c.economia_caixa_inteligente)} c/ crédito</div>` : ''}
              </td>
              <td style="font-family:var(--mono); font-size:12px; font-weight:600; color:var(--green);">${fmt(c.caixa_liquido_inteligente)}</td>
            </tr>
        `).join('');

        const audWrap = document.getElementById('split-auditoria-wrap');
        const audBody = document.getElementById('split-auditoria-tbody');
        const audList = Array.isArray(res.auditoria_recebidas) ? res.auditoria_recebidas : [];
        if (audWrap && audBody) {
            if (audList.length > 0) {
                audWrap.style.display = 'block';
                audBody.innerHTML = audList.map(item => `
                    <tr>
                      <td style="font-family:var(--mono); font-size:12px;">#${escapeAttr(item.numero)}</td>
                      <td style="font-size:12px;">${escapeAttr(item.data_emissao)}</td>
                      <td style="font-family:var(--mono); font-size:12px;">${fmt(item.valor)}</td>
                      <td style="font-family:var(--mono); font-size:12px;">${escapeAttr(item.cst_ibscbs)}</td>
                      <td style="font-family:var(--mono); font-size:12px;">${fmt((item.valor_ibs || 0) + (item.valor_cbs || 0))}</td>
                      <td>
                        <span class="badge ${item.elegivel_credito ? 'badge-success' : 'badge-warning'}" style="font-size:11px;">
                          ${item.elegivel_credito ? 'Elegível' : 'Sem crédito'}
                        </span>
                        <div style="font-size:11px; color:var(--text3); margin-top:2px;">${escapeAttr(item.motivo_credito)}</div>
                      </td>
                    </tr>
                `).join('');
            } else {
                audWrap.style.display = 'none';
            }
        }
    } catch (e) {
        grid.innerHTML = `<div style="color:var(--red); font-size:12px;">Erro ao carregar apuração IBS/CBS: ${escapeAttr(e.message)}</div>`;
    }
}

export async function downloadCompetenciaReport(fmt = 'xlsx') {
    const monthInput = document.getElementById('comp-month');
    const competencia = monthInput?.value || new Date().toISOString().slice(0, 7);
    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({ competencia, format: fmt });
    if (clientId) qs.set('client_id', String(clientId));

    try {
        const res = await authFetch(`/api/reports/competencia?${qs.toString()}`);
        if (!res.ok) throw new Error(await res.text());
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `relatorio_competencia_${competencia}.${fmt}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (e) {
        await uiAlert({ title: 'Erro ao exportar relatório', message: e.message, variant: 'error' });
    }
}

export async function downloadAccountantPackage() {
    const monthInput = document.getElementById('comp-month');
    const competencia = monthInput?.value || new Date().toISOString().slice(0, 7);
    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({ competencia });
    if (clientId) qs.set('client_id', String(clientId));

    try {
        showTaskToast('Pacote do Contador', `Montando ZIP da competência ${competencia}...`, { autoProgress: true });
        const res = await authFetch(`/api/reports/accountant-package?${qs.toString()}`);
        if (!res.ok) throw new Error(await res.text());
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `pacote_contador_${competencia}.zip`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
        completeTaskToast('Pacote do Contador pronto', `ZIP da competência ${competencia} baixado com XMLs, PDFs e Conferência.`, 4000);
    } catch (e) {
        failTaskToast('Erro no Pacote do Contador', e.message);
        await uiAlert({ title: 'Erro ao gerar Pacote do Contador', message: e.message, variant: 'error' });
    }
}

export async function emailAccountantPackage() {
    const monthInput = document.getElementById('comp-month');
    const competencia = monthInput?.value || new Date().toISOString().slice(0, 7);
    const clientId = state.getGlobalClientId();
    const dest = await uiPrompt({
        title: `Enviar Pacote do Contador (${competencia})`,
        message: 'Informe o e-mail do contador para receber o ZIP com todos os XMLs, PDFs e Conferência Mensal:',
        placeholder: 'contador@escritorio.com.br',
        confirmText: 'Enviar Pacote',
    });
    if (!dest || !dest.trim()) return;

    try {
        showTaskToast('Enviando ao Contador', `Gerando e enviando pacote ${competencia} para ${dest.trim()}...`, { autoProgress: true });
        const res = await api('/reports/accountant-package/email', 'POST', {
            competencia,
            client_id: clientId ? parseInt(clientId, 10) : null,
            destinatario: dest.trim(),
        });
        completeTaskToast(
            'Pacote Enviado!',
            `Enviado para ${res.destinatario} (${res.resumo?.xml_count || 0} XMLs e ${res.resumo?.pdf_count || 0} PDFs).`,
            4500
        );
    } catch (e) {
        failTaskToast('Erro ao enviar pacote', e.message);
        await uiAlert({ title: 'Erro ao enviar Pacote do Contador', message: e.message, variant: 'error' });
    }
}

export function shareInvoiceWhatsApp(dataset = {}) {
    const numero = dataset.numero || '-';
    const valorNum = Number(dataset.valor || 0);
    const valorFmt = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(Number.isFinite(valorNum) ? valorNum : 0);
    const tomador = dataset.tomador || '';
    const chave = dataset.chave || '';
    const dataStr = dataset.data ? String(dataset.data).slice(0, 10) : '';

    const lines = [
        `Olá${tomador ? `, ${tomador}` : ''}! Seguem os dados da sua NFS-e:`,
        `• Nota Fiscal nº: ${numero}`,
        `• Valor: ${valorFmt}`,
    ];
    if (dataStr) lines.push(`• Emissão: ${dataStr}`);
    if (chave) lines.push(`• Chave de Acesso: ${chave}`);
    lines.push('', 'Anexe o PDF (DANFSe) nesta conversa.');

    const waUrl = `https://wa.me/?text=${encodeURIComponent(lines.join('\n'))}`;
    if (window.App && typeof window.App.openReleaseUrl === 'function' && window.__TAURI__) {
        window.App.openReleaseUrl(waUrl);
    } else {
        window.open(waUrl, '_blank', 'noopener,noreferrer');
    }
    completeTaskToast('WhatsApp aberto', 'Mensagem pronta preenchida! Se precisar, clique em PDF para anexar o DANFSe.', 3500);
}

export async function refreshLocalMirrorBar() {
    const statusEl = document.getElementById('local-mirror-status');
    const autoWrap = document.getElementById('local-mirror-auto-wrap');
    const autoChk = document.getElementById('chk-auto-mirror');
    const btnMirror = document.getElementById('btn-mirror-now');
    const btnClear = document.getElementById('btn-clear-local-mirror');
    const btnChoose = document.getElementById('btn-choose-local-mirror');
    if (!statusEl) return;

    const info = await getLocalMirrorState();
    statusEl.classList.remove('is-active');

    if (!info.supported) {
        statusEl.innerText = 'Gravação direta em pasta local indisponível neste navegador (use Chrome/Edge HTTPS ou Download Lote .zip).';
        if (autoWrap) autoWrap.style.display = 'none';
        if (btnMirror) btnMirror.style.display = 'none';
        if (btnClear) btnClear.style.display = 'none';
        if (btnChoose) btnChoose.style.display = 'none';
        return;
    }

    if (btnChoose) btnChoose.style.display = 'inline-flex';
    if (info.configured) {
        statusEl.classList.add('is-active');
        const permNote = info.permission === 'granted' ? 'Pronta para espelhar' : 'Clique em "Espelhar Agora" para confirmar permissão';
        statusEl.innerText = `Pasta ativa: ${info.folderName} (${permNote})`;
        if (autoWrap) autoWrap.style.display = 'inline-flex';
        if (autoChk) autoChk.checked = Boolean(info.autoMirror);
        if (btnMirror) btnMirror.style.display = 'inline-flex';
        if (btnClear) btnClear.style.display = 'inline-flex';
    } else {
        statusEl.innerText = 'Nenhuma pasta local selecionada (opcional — os arquivos continuam salvos no servidor).';
        if (autoWrap) autoWrap.style.display = 'none';
        if (btnMirror) btnMirror.style.display = 'none';
        if (btnClear) btnClear.style.display = 'none';
    }
}

export async function chooseLocalMirror() {
    try {
        const res = await chooseLocalMirrorDirectory();
        await refreshLocalMirrorBar();
        completeTaskToast('Pasta Local Configurada', `Espelhamento local definido para "${res.folderName}".`, 3500);
    } catch (e) {
        if (e?.name === 'AbortError') return;
        await uiAlert({
            title: 'Pasta Local',
            message: e?.message || 'Não foi possível selecionar a pasta local.',
            variant: 'warning',
        });
    }
}

export async function clearLocalMirror() {
    await clearLocalMirrorDirectory();
    await refreshLocalMirrorBar();
}

export function toggleAutoMirror(checked) {
    setAutoMirrorEnabled(Boolean(checked));
}

function getInvoicesForMirror() {
    const selectedIds = new Set(
        Array.from(document.querySelectorAll('.row-check:checked')).map((el) => String(el.value))
    );
    if (selectedIds.size > 0) {
        return loadedInvoicesCache.filter((inv) => selectedIds.has(String(inv.id)));
    }
    return loadedInvoicesCache;
}

async function runAutoMirrorAfterSync() {
    const info = await getLocalMirrorState();
    if (!info.supported || !info.configured || !info.autoMirror) return;
    if (loadedInvoicesCache.length === 0) return;

    const result = await mirrorInvoicesToLocalDir(loadedInvoicesCache, { interactive: false });
    if (result?.skipped && result.reason === 'permission_required') {
        await refreshLocalMirrorBar();
        return;
    }
    if (result && !result.skipped && result.written > 0) {
        completeTaskToast(
            'Espelhamento Local Concluído',
            `${result.written} novo(s) arquivo(s) salvo(s) em "${result.folderName}".`,
            4500,
        );
    }
}

export async function mirrorInvoicesNow() {
    const targetInvoices = getInvoicesForMirror();
    if (targetInvoices.length === 0) {
        await uiAlert({
            title: 'Nenhuma nota disponível',
            message: 'Sincronize ou liste notas fiscais antes de espelhar na pasta local.',
            variant: 'info',
        });
        return;
    }

    showTaskToast('Espelhando na Pasta Local', 'Preparando transferência dos arquivos...', {
        progress: 10,
        autoProgress: false,
    });

    const result = await mirrorInvoicesToLocalDir(targetInvoices, {
        interactive: true,
        onProgress: ({ current, total, pct }) => {
            setTaskProgress(pct, `Espelhando arquivo ${current} de ${total}...`, 'Espelhando na Pasta Local');
        },
    });

    await refreshLocalMirrorBar();

    if (result?.skipped) {
        hideTaskToast();
        if (result.reason === 'permission_required') {
            await uiAlert({
                title: 'Permissão necessária',
                message: 'Autorize a gravação na pasta local selecionada quando o navegador solicitar.',
                variant: 'warning',
            });
        } else if (result.reason === 'not_configured') {
            await chooseLocalMirror();
        }
        return;
    }

    if (result.total === 0) {
        completeTaskToast('Espelhamento Local', 'As notas listadas ainda não possuem XML/PDF baixados no servidor.', 4000);
        return;
    }

    const msg = `${result.written} gravado(s), ${result.existing} já existente(s)${result.failed ? `, ${result.failed} falha(s)` : ''} em "${result.folderName}".`;
    completeTaskToast('Espelhamento Concluído', msg, 5000);
}

export async function clearLocalInvoices() {
    const selectedIds = Array.from(document.querySelectorAll('.row-check:checked'))
        .map((chk) => parseInt(chk.value, 10))
        .filter((id) => Number.isFinite(id) && id > 0);

    if (selectedIds.length === 0 && loadedInvoicesCache.length === 0) {
        await uiAlert({
            title: 'Lista vazia',
            message: 'Não há notas listadas para remover da base local.',
            variant: 'info',
        });
        return;
    }

    const scopeLabel =
        selectedIds.length > 0
            ? `${selectedIds.length} nota(s) selecionada(s)`
            : `todas as ${loadedInvoicesCache.length} nota(s) listadas neste filtro`;

    const confirmed = await uiConfirm({
        title: 'Limpar Notas da Base Local',
        message: `Deseja remover ${scopeLabel} da base de dados local?\n\nEsta ação NÃO cancela nenhuma nota na Sefin/ADN — apenas limpa o registro local para você poder sincronizar novamente.`,
        confirmText: 'Limpar Base Local',
        cancelText: 'Voltar',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;

    const clientIdRaw = state.getGlobalClientId();
    const payload =
        selectedIds.length > 0
            ? { invoice_ids: selectedIds }
            : {
                  client_id: clientIdRaw ? parseInt(clientIdRaw, 10) : null,
                  tipo: document.getElementById('filter-type')?.value || null,
                  data_inicio: document.getElementById('filter-start')?.value || null,
                  data_fim: document.getElementById('filter-end')?.value || null,
              };

    try {
        const res = await api('/invoices/limpar-local', 'POST', payload);
        const checkAll = document.getElementById('check-all');
        if (checkAll) checkAll.checked = false;
        await loadInvoices();
        await loadCompetenciaReport();
        completeTaskToast('Lista Limpa', res?.message || 'Notas removidas da base local.', 4000);
    } catch (e) {
        await uiAlert({
            title: 'Erro ao limpar lista',
            message: e?.message || 'Não foi possível limpar os registros locais.',
            variant: 'error',
        });
    }
}

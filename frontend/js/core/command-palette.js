import { api } from './api.js';
import { escapeAttr, openModal, closeModal } from './ui.js';

let searchTimer = null;
let activeIndex = 0;
let currentEntries = [];
let paletteInitialized = false;
let previousFocusEl = null;

const QUICK_PAGES = [
    { id: 'dashboard', label: 'Dashboard Financeiro', sub: 'Visão geral, gráficos e alertas A1', keywords: 'inicio home resumo graficos kpi' },
    { id: 'invoices', label: 'Notas Fiscais', sub: 'Consulta, paginação, DANFSe e conferência', keywords: 'nfse danfse xml pdf downloads' },
    { id: 'emission', label: 'Emitir NFS-e (ADN v1.01)', sub: 'Emissão avulsa, fila de contingência e cadastros', keywords: 'dps emitir nova nota reforma ibs cbs' },
    { id: 'emission:lote', pageId: 'emission', tab: 'lote', label: 'Emissão em Lote', sub: 'Planilhas CSV/XLSX e lotes recorrentes 1-clique', keywords: 'planilha recorrente lote massa' },
    { id: 'clients', label: 'Empresas & Certificados A1', sub: 'Cadastro de prestadores, .pfx e SMTP', keywords: 'clientes empresas certificado cnpj smtp' },
    { id: 'users', label: 'Equipe & Auditoria', sub: 'Operadores, permissões e AuditLog (Admin)', keywords: 'usuarios permissoes audit log seguranca' },
    { id: 'about', label: 'Sobre, Backup & Sistema', sub: 'Backup/Restore 1-clique, catálogos RFB e versão', keywords: 'backup restore versao atualizacao catalogo rfb' },
    { id: 'help', label: 'Ajuda & Suporte', sub: 'Documentação e contato com suporte', keywords: 'suporte ajuda manual' },
];

function fmtBRL(v) {
    return new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(Number(v || 0));
}

function isUserAdmin() {
    try {
        const u = JSON.parse(localStorage.getItem('nfse_user') || 'null');
        return u?.role === 'admin';
    } catch (_) {
        return false;
    }
}

function buildEntries(query, remoteData) {
    const q = (query || '').trim().toLowerCase();
    const entries = [];

    // 1. Empresas
    const clients = Array.isArray(remoteData?.clients) ? remoteData.clients : [];
    for (const c of clients) {
        entries.push({
            group: 'Empresas',
            badge: 'Empresa',
            title: c.razao_social || c.cnpj,
            subtitle: `CNPJ: ${c.cnpj || '-'} · Selecionar no filtro global`,
            action: () => {
                window.App?.setGlobalClient?.(String(c.id), c.razao_social || c.cnpj);
            },
        });
    }

    // 2. Notas Fiscais
    const invoices = Array.isArray(remoteData?.invoices) ? remoteData.invoices : [];
    for (const inv of invoices) {
        const dtStr = inv.data_emissao ? new Date(inv.data_emissao).toLocaleDateString('pt-BR') : '-';
        entries.push({
            group: 'Notas Fiscais',
            badge: inv.status === 'cancelada' ? 'Cancelada' : 'NFS-e',
            title: `Nota #${inv.numero || '-'} — ${inv.tomador_nome || inv.tomador_documento || 'Tomador'}`,
            subtitle: `${fmtBRL(inv.valor)} · ${dtStr} · Chave: ${(inv.chave || '').slice(0, 18)}…`,
            action: async () => {
                if (inv.pdf_path && String(inv.pdf_path).toLowerCase().endsWith('.pdf') && window.App?.viewDanfseModal) {
                    window.App.viewDanfseModal(inv.pdf_path, `DANFSe #${inv.numero || ''}`);
                    return;
                }
                await window.App?.showPage?.('invoices');
                const searchEl = document.getElementById('filter-search');
                if (searchEl) {
                    searchEl.value = inv.numero || inv.chave || '';
                }
                window.App?.loadInvoices?.(1);
            },
        });
    }

    // 3. Tomadores
    const customers = Array.isArray(remoteData?.customers) ? remoteData.customers : [];
    for (const cu of customers) {
        entries.push({
            group: 'Tomadores',
            badge: 'Tomador',
            title: cu.razao_social || cu.documento,
            subtitle: `Doc: ${cu.documento || '-'}${cu.email ? ' · ' + cu.email : ''}`,
            action: async () => {
                if (cu.client_id) {
                    const matchClient = clients.find(c => Number(c.id) === Number(cu.client_id));
                    if (matchClient) {
                        window.App?.setGlobalClient?.(String(matchClient.id), matchClient.razao_social);
                    }
                }
                await window.App?.showPage?.('emission');
            },
        });
    }

    // 4. Navegação rápida
    const admin = isUserAdmin();
    const matchedPages = QUICK_PAGES.filter(p => {
        if (p.id === 'users' && !admin) return false;
        if (!q) return true;
        return `${p.label} ${p.sub} ${p.keywords}`.toLowerCase().includes(q);
    });
    for (const p of matchedPages.slice(0, q ? 5 : 6)) {
        entries.push({
            group: 'Navegação Rápida',
            badge: 'Tela',
            title: p.label,
            subtitle: p.sub,
            action: async () => {
                await window.App?.showPage?.(p.pageId || p.id);
                if (p.tab && window.App?.switchEmissionTab) {
                    window.App.switchEmissionTab(p.tab);
                }
            },
        });
    }

    return entries;
}

function renderPaletteResults() {
    const listEl = document.getElementById('cmd-palette-results');
    if (!listEl) return;

    if (!currentEntries.length) {
        listEl.innerHTML = `<div class="cmd-palette-empty">Nenhum resultado encontrado. Tente buscar por empresa, CNPJ, nº da nota ou tomador.</div>`;
        return;
    }

    if (activeIndex >= currentEntries.length) activeIndex = 0;
    if (activeIndex < 0) activeIndex = currentEntries.length - 1;

    let lastGroup = '';
    const html = currentEntries.map((entry, idx) => {
        const groupHeader = entry.group !== lastGroup
            ? `<div class="cmd-palette-group">${escapeAttr(entry.group)}</div>`
            : '';
        lastGroup = entry.group;
        const isActive = idx === activeIndex ? 'is-active' : '';
        return `${groupHeader}
            <button type="button" class="cmd-palette-item ${isActive}" data-cmd-idx="${idx}" role="option" aria-selected="${idx === activeIndex ? 'true' : 'false'}">
                <div class="cmd-palette-item-main">
                    <div class="cmd-palette-item-title">${escapeAttr(entry.title)}</div>
                    <div class="cmd-palette-item-sub">${escapeAttr(entry.subtitle)}</div>
                </div>
                <span class="cmd-palette-badge">${escapeAttr(entry.badge)}</span>
            </button>`;
    }).join('');

    listEl.innerHTML = html;
    listEl.querySelectorAll('.cmd-palette-item').forEach(btn => {
        btn.addEventListener('click', () => {
            const idx = Number(btn.dataset.cmdIdx);
            executeEntry(idx);
        });
        btn.addEventListener('focus', () => {
            const idx = Number(btn.dataset.cmdIdx);
            if (Number.isFinite(idx) && idx !== activeIndex) {
                activeIndex = idx;
                updateActiveHighlight();
            }
        });
        btn.addEventListener('mouseenter', () => {
            const idx = Number(btn.dataset.cmdIdx);
            if (Number.isFinite(idx) && idx !== activeIndex) {
                activeIndex = idx;
                updateActiveHighlight();
            }
        });
    });

    const activeEl = listEl.querySelector('.cmd-palette-item.is-active');
    if (activeEl && activeEl.scrollIntoView) {
        activeEl.scrollIntoView({ block: 'nearest' });
    }
}

function updateActiveHighlight() {
    const listEl = document.getElementById('cmd-palette-results');
    if (!listEl) return;
    listEl.querySelectorAll('.cmd-palette-item').forEach(btn => {
        const idx = Number(btn.dataset.cmdIdx);
        const sel = idx === activeIndex;
        btn.classList.toggle('is-active', sel);
        btn.setAttribute('aria-selected', sel ? 'true' : 'false');
    });
}

function executeEntry(idx) {
    const entry = currentEntries[idx];
    if (!entry) return;
    closeCommandPalette();
    try {
        entry.action();
    } catch (e) {
        console.warn('Erro ao executar item da busca rápida:', e);
    }
}

async function runQuickSearch(query) {
    const listEl = document.getElementById('cmd-palette-results');
    try {
        const res = await api(`/search/quick?q=${encodeURIComponent(query || '')}&limit=6`);
        currentEntries = buildEntries(query, res);
        activeIndex = 0;
        renderPaletteResults();
    } catch (e) {
        currentEntries = buildEntries(query, null);
        activeIndex = 0;
        renderPaletteResults();
        if (listEl && !currentEntries.length) {
            listEl.innerHTML = `<div class="cmd-palette-empty">Não foi possível consultar o servidor agora.</div>`;
        }
    }
}

export function openCommandPalette() {
    if (!document.body.classList.contains('is-authenticated')) return;
    previousFocusEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    openModal('modal-command-palette');
    const input = document.getElementById('cmd-palette-input');
    if (input) {
        input.value = '';
        requestAnimationFrame(() => input.focus());
    }
    runQuickSearch('');
}

export function closeCommandPalette() {
    closeModal('modal-command-palette');
    if (previousFocusEl && previousFocusEl.isConnected && typeof previousFocusEl.focus === 'function') {
        requestAnimationFrame(() => previousFocusEl?.focus());
    }
    previousFocusEl = null;
}

export function onCommandPaletteInput(value) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
        runQuickSearch(value);
    }, 180);
}

export function initCommandPalette() {
    if (paletteInitialized) return;
    paletteInitialized = true;

    document.addEventListener('keydown', e => {
        const key = String(e.key || '').toLowerCase();
        if ((e.ctrlKey || e.metaKey) && key === 'k') {
            if (!document.body.classList.contains('is-authenticated')) return;
            e.preventDefault();
            const overlay = document.getElementById('modal-command-palette');
            if (overlay && overlay.classList.contains('open')) {
                closeCommandPalette();
            } else {
                openCommandPalette();
            }
            return;
        }

        const overlay = document.getElementById('modal-command-palette');
        if (!overlay || !overlay.classList.contains('open')) return;

        if (key === 'escape') {
            e.preventDefault();
            closeCommandPalette();
        } else if (key === 'arrowdown') {
            e.preventDefault();
            if (currentEntries.length) {
                activeIndex = (activeIndex + 1) % currentEntries.length;
                updateActiveHighlight();
                overlay.querySelector('.cmd-palette-item.is-active')?.scrollIntoView({ block: 'nearest' });
            }
        } else if (key === 'arrowup') {
            e.preventDefault();
            if (currentEntries.length) {
                activeIndex = (activeIndex - 1 + currentEntries.length) % currentEntries.length;
                updateActiveHighlight();
                overlay.querySelector('.cmd-palette-item.is-active')?.scrollIntoView({ block: 'nearest' });
            }
        } else if (key === 'enter') {
            e.preventDefault();
            executeEntry(activeIndex);
        }
    });
}

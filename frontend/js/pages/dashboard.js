import { api, authFetch } from '../core/api.js';
import { state } from '../core/state.js';
import { escapeAttr, failTaskToast, renderInvoiceFileButtons, renderInvoiceSummaryCells, uiAlert } from '../core/ui.js';

let chartInstance = null;
let lastStatsData = null;
let lastChartRaw = null;
let lastRankingData = null;
let lastRecentInvoices = null;
let lastRegimeLimitData = null;

function formatCurrency(val) {
    if (state.hideFinancialValues) return 'R$ ••••••';
    return new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(val || 0);
}

export function applyWorkspaceMode() {
    const mode = localStorage.getItem('nfse_workspace_mode') === 'solo' ? 'solo' : 'office';
    document.body.classList.toggle('workspace-solo', mode === 'solo');
    const btnSolo = document.getElementById('dash-profile-solo');
    const btnOffice = document.getElementById('dash-profile-office');
    if (btnSolo) {
        btnSolo.classList.toggle('is-active', mode === 'solo');
        btnSolo.setAttribute('aria-pressed', mode === 'solo' ? 'true' : 'false');
    }
    if (btnOffice) {
        btnOffice.classList.toggle('is-active', mode === 'office');
        btnOffice.setAttribute('aria-pressed', mode === 'office' ? 'true' : 'false');
    }
}

export function setWorkspaceMode(mode) {
    const normalized = mode === 'solo' ? 'solo' : 'office';
    localStorage.setItem('nfse_workspace_mode', normalized);
    applyWorkspaceMode();
}

export function dismissOnboardingWizard() {
    localStorage.setItem('nfse_onboarding_dismissed', '1');
    const card = document.getElementById('onboarding-wizard-card');
    if (card) card.style.display = 'none';
}

function renderOnboardingWizard(statsData) {
    const card = document.getElementById('onboarding-wizard-card');
    if (!card || !statsData) return;
    const dismissed = localStorage.getItem('nfse_onboarding_dismissed') === '1';
    const hasClients = Number(statsData.total_clientes || 0) > 0;
    const hasNotes = Number(statsData.total_emitidas || 0) + Number(statsData.total_recebidas || 0) > 0;

    if (dismissed || (hasClients && hasNotes)) {
        card.style.display = 'none';
        return;
    }

    const doneCount = (hasClients ? 1 : 0) + (hasNotes ? 1 : 0);
    card.style.display = 'block';
    card.innerHTML = `
        <div class="onboarding-wizard-head">
            <div>
                <div style="font-size:15px; font-weight:700; color:var(--text);">Primeira NFS-e em 60 segundos (${doneCount}/2 etapas essenciais)</div>
                <div style="font-size:12.5px; color:var(--text3); margin-top:2px;">Siga os 3 passos abaixo para começar a emitir ou escolha o perfil Solo se gerencia apenas 1 CNPJ/MEI.</div>
            </div>
            <div style="display:flex; gap:8px; flex-wrap:wrap;">
                <button type="button" class="btn btn-secondary btn-sm" onclick="App.setWorkspaceMode('solo')">Ativar Modo Solo (1 CNPJ)</button>
                <button type="button" class="btn btn-ghost btn-sm" onclick="App.dismissOnboardingWizard()">Dispensar guia</button>
            </div>
        </div>
        <div class="onboarding-steps-grid">
            <div class="onboarding-step ${hasClients ? 'is-done' : ''}">
                <div>
                    <div class="onboarding-step__badge">${hasClients ? '✓ Concluído' : 'Passo 1'}</div>
                    <div class="onboarding-step__title">Cadastre sua Empresa</div>
                    <div class="onboarding-step__desc">Informe o CNPJ e conecte seu Certificado A1 (.pfx) ou login do Portal Nacional (MEI sem A1).</div>
                </div>
                <button type="button" class="btn ${hasClients ? 'btn-secondary' : 'btn-primary'} btn-sm" onclick="App.showPage('clients')">${hasClients ? 'Ver Empresas' : 'Cadastrar Empresa'}</button>
            </div>
            <div class="onboarding-step">
                <div>
                    <div class="onboarding-step__badge">Passo 2 (Opcional)</div>
                    <div class="onboarding-step__title">E-mail &amp; Backup Automático</div>
                    <div class="onboarding-step__desc">Configure o SMTP padrão e ative o backup agendado para manter suas notas sempre protegidas.</div>
                </div>
                <button type="button" class="btn btn-secondary btn-sm" onclick="App.showPage('about')">Abrir Sistema</button>
            </div>
            <div class="onboarding-step ${hasNotes ? 'is-done' : ''}">
                <div>
                    <div class="onboarding-step__badge">${hasNotes ? '✓ Concluído' : 'Passo 3'}</div>
                    <div class="onboarding-step__title">Emita sua 1ª NFS-e</div>
                    <div class="onboarding-step__desc">Preencha o tomador e o valor; se a internet oscilar, salvamos automaticamente na fila de reenvio.</div>
                </div>
                <button type="button" class="btn ${hasClients && !hasNotes ? 'btn-primary' : 'btn-secondary'} btn-sm" onclick="App.showPage('emission')">Ir para Emissão</button>
            </div>
        </div>
    `;
}

function syncDashboardControlsUi() {
    applyWorkspaceMode();
    const mode = state.dashboardDateMode === 'competencia' ? 'competencia' : 'emissao';
    const btnEmissao = document.getElementById('dash-mode-emissao');
    const btnComp = document.getElementById('dash-mode-competencia');
    if (btnEmissao) {
        btnEmissao.classList.toggle('is-active', mode === 'emissao');
        btnEmissao.setAttribute('aria-pressed', mode === 'emissao' ? 'true' : 'false');
    }
    if (btnComp) {
        btnComp.classList.toggle('is-active', mode === 'competencia');
        btnComp.setAttribute('aria-pressed', mode === 'competencia' ? 'true' : 'false');
    }

    const btnYoy = document.getElementById('btn-toggle-yoy');
    if (btnYoy) {
        btnYoy.classList.toggle('is-active', Boolean(state.dashboardCompareYoY));
        btnYoy.setAttribute('aria-pressed', state.dashboardCompareYoY ? 'true' : 'false');
    }

    const btnPrivacy = document.getElementById('btn-toggle-privacy');
    const eyeIcon = document.getElementById('icon-privacy-eye');
    const eyeLabel = document.getElementById('label-privacy-eye');
    const hidden = Boolean(state.hideFinancialValues);
    if (btnPrivacy) {
        btnPrivacy.classList.toggle('is-active', hidden);
        btnPrivacy.setAttribute('aria-pressed', hidden ? 'true' : 'false');
        btnPrivacy.setAttribute('aria-label', hidden ? 'Exibir valores financeiros' : 'Ocultar valores financeiros');
    }
    if (eyeLabel) {
        eyeLabel.innerText = hidden ? 'Exibir Valores' : 'Ocultar Valores';
    }
    if (eyeIcon) {
        eyeIcon.innerHTML = hidden
            ? '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/>'
            : '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>';
    }
}

function renderStatsCards(data) {
    if (!data) return;
    const totalValEl = document.getElementById('stat-total-value');
    if (!totalValEl) return;

    totalValEl.innerText = formatCurrency(data.valor_emitidas);
    const recEl = document.getElementById('stat-total-recebidas');
    if (recEl) recEl.innerText = formatCurrency(data.valor_recebidas);

    const saldoEl = document.getElementById('stat-saldo-liquido');
    if (saldoEl) saldoEl.innerText = `Saldo: ${formatCurrency((data.valor_emitidas || 0) - (data.valor_recebidas || 0))}`;

    const totalNotesEl = document.getElementById('stat-total-notes');
    if (totalNotesEl) totalNotesEl.innerText = (data.total_emitidas || 0) + (data.total_recebidas || 0);

    const splitEl = document.getElementById('stat-emitidas-recebidas');
    if (splitEl) splitEl.innerText = `${data.total_emitidas || 0} emitidas / ${data.total_recebidas || 0} recebidas`;

    const clientsEl = document.getElementById('stat-active-clients');
    if (clientsEl) clientsEl.innerText = data.total_clientes || 0;

    const pendingEl = document.getElementById('stat-pending-dl');
    if (pendingEl) pendingEl.innerText = `${data.downloads_pendentes || 0} downloads pendentes`;

    const modeHintEl = document.getElementById('stat-mode-hint');
    if (modeHintEl) {
        const modeLabel = (data.date_mode || state.dashboardDateMode) === 'competencia' ? 'Por Competência' : 'Por Emissão';
        modeHintEl.innerText = `${modeLabel} (${data.period || state.chartPeriod})`;
    }

    const yoyBadge = document.getElementById('stat-yoy-badge');
    if (yoyBadge) {
        const pct = data.variacao_yoy_pct;
        if (pct === null || pct === undefined || Number.isNaN(Number(pct))) {
            yoyBadge.style.display = 'none';
            yoyBadge.className = 'dash-yoy-badge';
            yoyBadge.innerText = '';
        } else {
            const num = Number(pct);
            const sign = num > 0 ? '+' : '';
            const cls = num > 0 ? 'is-up' : (num < 0 ? 'is-down' : 'is-flat');
            yoyBadge.style.display = 'inline-flex';
            yoyBadge.className = `dash-yoy-badge ${cls}`;
            yoyBadge.innerText = `${sign}${num.toFixed(1).replace('.', ',')}% YoY`;
            yoyBadge.title = state.hideFinancialValues
                ? 'Variação frente ao mesmo período do ano anterior'
                : `Ano anterior (${data.period || state.chartPeriod}): ${formatCurrency(data.valor_emitidas_yoy || 0)}`;
        }
    }
}

function renderRecentInvoicesTable(invoices) {
    const tbody = document.getElementById('recent-invoices-body');
    if (!tbody) return;

    if (!invoices || invoices.length === 0) {
        tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; padding:30px; color:var(--text3);">Nenhuma nota recente encontrada.</td></tr>`;
        return;
    }

    tbody.innerHTML = invoices.slice(0, 5).map(n => {
        const filesHtml = renderInvoiceFileButtons(n, '-');
        return `
            <tr>
                ${renderInvoiceSummaryCells(n, formatCurrency(n.valor))}
                <td>${filesHtml}</td>
            </tr>
        `;
    }).join('');
}

function renderRankingLists(data) {
    const emitEl = document.getElementById('ranking-emitidas');
    const recEl = document.getElementById('ranking-recebidas');
    if (!emitEl || !recEl || !data) return;

    const renderList = (items, emptyMsg) => {
        if (!items || items.length === 0) return `<div style="color:var(--text3); font-size:13px;">${emptyMsg}</div>`;
        return items.map((item, i) => `
            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; padding:8px 0; border-bottom:1px solid var(--border);">
                <div style="display:flex; align-items:center; gap:10px; min-width:0;">
                    <div style="width:24px; height:24px; flex-shrink:0; border-radius:50%; background:var(--bg3); display:flex; align-items:center; justify-content:center; font-size:12px; font-weight:700; color:var(--text); border:1px solid var(--border);">${i + 1}</div>
                    <div style="font-weight:500; font-size:13px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeAttr(item.razao_social)}">${escapeAttr(item.razao_social)}</div>
                </div>
                <div style="font-weight:600; font-size:13px; color:var(--text); white-space:nowrap; flex-shrink:0;">${formatCurrency(item.valor)}</div>
            </div>
        `).join('');
    };

    emitEl.innerHTML = renderList(data.top_emitidas, 'Nenhum faturamento no período.');
    recEl.innerHTML = renderList(data.top_recebidas, 'Nenhuma despesa no período.');
}

function renderDashboardChart(raw) {
    const canvas = document.getElementById('dashboardChart');
    if (!canvas || !raw) return;

    const points = raw.points || [];
    const labels = points.map(p => p.label);
    const valoresEmitidos = points.map(p => p.valor || 0);
    const valoresYoY = points.map(p => p.valor_yoy || 0);
    const qtdRecebidas = points.map(p => p.recebidas || 0);

    const isDark = !document.body.classList.contains('theme-light');
    const textColor = isDark ? '#94a3b8' : '#475569';
    const gridColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.07)';
    const tooltipBg = isDark ? '#1e293b' : '#ffffff';
    const tooltipText = isDark ? '#f8fafc' : '#0f172a';
    const hideValues = Boolean(state.hideFinancialValues);
    const showYoY = Boolean(raw.compare_yoy || state.dashboardCompareYoY);

    const datasets = [
        {
            label: 'Valor Emitido (R$)',
            data: valoresEmitidos,
            borderColor: '#3b82f6',
            backgroundColor: 'rgba(59,130,246,0.12)',
            borderWidth: 2,
            fill: true,
            tension: 0.35,
            isCurrency: true,
        },
    ];

    if (showYoY) {
        datasets.push({
            label: 'Ano Anterior (R$)',
            data: valoresYoY,
            borderColor: '#f59e0b',
            backgroundColor: 'transparent',
            borderWidth: 2,
            borderDash: [6, 4],
            fill: false,
            tension: 0.35,
            isCurrency: true,
        });
    } else {
        datasets.push({
            label: 'Qtd. Recebidas',
            data: qtdRecebidas,
            borderColor: '#10b981',
            backgroundColor: 'transparent',
            borderWidth: 2,
            borderDash: [5, 5],
            fill: false,
            tension: 0.35,
            isCurrency: false,
        });
    }

    const ctx = canvas.getContext('2d');
    if (chartInstance) chartInstance.destroy();

    chartInstance = new Chart(ctx, {
        type: 'line',
        data: { labels, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: {
                    display: showYoY,
                    labels: { color: textColor, font: { family: "'Outfit', sans-serif", size: 12 } },
                },
                tooltip: {
                    backgroundColor: tooltipBg,
                    titleColor: tooltipText,
                    bodyColor: textColor,
                    borderColor: gridColor,
                    borderWidth: 1,
                    padding: 12,
                    callbacks: {
                        label(ctxItem) {
                            const ds = ctxItem.dataset || {};
                            const val = ctxItem.parsed?.y ?? 0;
                            if (ds.isCurrency) {
                                return `${ds.label}: ${formatCurrency(val)}`;
                            }
                            return `${ds.label}: ${val}`;
                        },
                    },
                },
            },
            scales: {
                x: {
                    grid: { display: false, drawBorder: false },
                    ticks: { color: textColor, font: { family: "'Outfit', sans-serif" } },
                },
                y: {
                    grid: { color: gridColor, drawBorder: false },
                    beginAtZero: true,
                    ticks: {
                        color: textColor,
                        font: { family: "'Outfit', sans-serif" },
                        callback(value) {
                            if (hideValues) return 'R$ •••';
                            return new Intl.NumberFormat('pt-BR', {
                                style: 'currency',
                                currency: 'BRL',
                                maximumFractionDigits: 0,
                            }).format(value);
                        },
                    },
                },
            },
        },
    });

    const strip = document.getElementById('dash-yoy-multiyear-strip');
    if (strip) {
        const yoyYears = Array.isArray(raw.yoy_years) ? raw.yoy_years : [];
        if (showYoY && yoyYears.length > 0) {
            const curYear = new Date().getFullYear();
            const cards = [
                `<div style="flex:1 1 130px; padding:8px 10px; border-radius:8px; background:var(--bg3); border:1px solid var(--accent);">
                    <div style="font-size:11px; color:var(--text3);">Período Atual (${curYear})</div>
                    <div style="font-weight:700; font-size:13px; color:var(--text);">${formatCurrency(raw.total_atual || 0)}</div>
                    <div style="font-size:10.5px; color:var(--accent);">Base de referência</div>
                </div>`,
                ...yoyYears.map(y => {
                    const pct = y.variacao_vs_atual_pct;
                    const pctHtml = pct === null || pct === undefined
                        ? '<span style="color:var(--text3);">Sem base</span>'
                        : `<span style="color:${pct >= 0 ? 'var(--green)' : 'var(--red)'}; font-weight:600;">${pct >= 0 ? '+' : ''}${Number(pct).toFixed(1).replace('.', ',')}%</span>`;
                    return `<div style="flex:1 1 130px; padding:8px 10px; border-radius:8px; background:var(--bg3); border:1px solid var(--border);">
                        <div style="font-size:11px; color:var(--text3);">Mesmo período ${y.year}</div>
                        <div style="font-weight:700; font-size:13px; color:var(--text);">${formatCurrency(y.total || 0)}</div>
                        <div style="font-size:10.5px;">Atual vs ${y.year}: ${pctHtml}</div>
                    </div>`;
                }),
            ];
            strip.style.display = 'flex';
            strip.innerHTML = cards.join('');
        } else {
            strip.style.display = 'none';
            strip.innerHTML = '';
        }
    }
}

export async function loadDashboardStats() {
    const stat1 = document.getElementById('stat-total-value');
    if (!stat1) return; // not on dashboard page
    syncDashboardControlsUi();

    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({
        period: state.chartPeriod || '12m',
        date_mode: state.dashboardDateMode || 'emissao',
    });
    if (clientId) qs.set('client_id', String(clientId));

    try {
        const data = await api(`/analytics/stats?${qs.toString()}`);
        lastStatsData = data;
        renderStatsCards(data);
        renderOnboardingWizard(data);
        await Promise.all([loadRecentInvoices(), loadCertificateAlertsBanner(), loadRegimeLimitCard()]);
    } catch (e) {
        console.error('Erro dashboard stats:', e);
    }
}

export async function loadCertificateAlertsBanner() {
    const banner = document.getElementById('cert-alerts-banner');
    if (!banner) return;
    try {
        const res = await api('/clients/certificados/alertas?dias_aviso=30');
        const vencidos = res.vencidos || [];
        const expirando = res.expirando || [];
        if (vencidos.length === 0 && expirando.length === 0) {
            banner.style.display = 'none';
            return;
        }
        const msgs = [];
        vencidos.forEach(c => msgs.push(`❌ <strong>${escapeAttr(c.razao_social)}</strong>: Certificado A1 VENCIDO há ${Math.abs(c.dias_para_vencer)} dia(s)`));
        expirando.forEach(c => msgs.push(`⚠️ <strong>${escapeAttr(c.razao_social)}</strong>: Certificado A1 vence em <strong>${c.dias_para_vencer} dia(s)</strong>`));
        banner.style.display = 'block';
        banner.style.borderColor = vencidos.length > 0 ? 'rgba(239,68,68,0.4)' : 'rgba(245,158,11,0.4)';
        banner.style.background = vencidos.length > 0 ? 'rgba(239,68,68,0.12)' : 'rgba(245,158,11,0.12)';
        banner.innerHTML = `<div style="font-weight:700; margin-bottom:4px;">Alerta de Validade de Certificados Digitais A1 (.pfx)</div>` +
            msgs.map(m => `<div style="font-size:12px; margin-top:2px;">${m}</div>`).join('');
    } catch (e) {
        banner.style.display = 'none';
    }
}

export async function loadRecentInvoices() {
    const tbody = document.getElementById('recent-invoices-body');
    if (!tbody) return;

    const clientId = state.getGlobalClientId();
    let url = '/invoices?tipo=emitidas';
    if (clientId) url += `&client_id=${clientId}`;

    try {
        const invoices = await api(url);
        lastRecentInvoices = Array.isArray(invoices) ? invoices : [];
        renderRecentInvoicesTable(lastRecentInvoices);
    } catch (e) {
        console.error('Erro notas recentes:', e);
    }
}

export async function loadDashboardChart(period) {
    const canvas = document.getElementById('dashboardChart');
    if (!canvas) return;

    state.chartPeriod = period || state.chartPeriod || '12m';
    syncDashboardControlsUi();

    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({
        period: state.chartPeriod,
        date_mode: state.dashboardDateMode || 'emissao',
        compare_yoy: state.dashboardCompareYoY ? 'true' : 'false',
    });
    if (clientId) qs.set('client_id', String(clientId));

    try {
        const raw = await api(`/analytics/chart?${qs.toString()}`);
        lastChartRaw = raw;
        renderDashboardChart(raw);
    } catch (e) {
        console.error('Erro chart:', e);
    }
}

export function changeChartPeriod(period, btn) {
    document.querySelectorAll('.btn-group .btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    state.chartPeriod = period;
    loadDashboardStats();
    loadDashboardChart(period);
    loadRanking();
}

export function setDashboardDateMode(mode) {
    const next = mode === 'competencia' ? 'competencia' : 'emissao';
    state.dashboardDateMode = next;
    localStorage.setItem('nfse_dash_date_mode', next);
    syncDashboardControlsUi();
    loadDashboardStats();
    loadDashboardChart(state.chartPeriod);
    loadRanking();
}

export function toggleDashboardYoY() {
    state.dashboardCompareYoY = !state.dashboardCompareYoY;
    localStorage.setItem('nfse_dash_yoy', state.dashboardCompareYoY ? '1' : '0');
    syncDashboardControlsUi();
    loadDashboardChart(state.chartPeriod);
}

export function toggleHideFinancialValues() {
    state.hideFinancialValues = !state.hideFinancialValues;
    localStorage.setItem('nfse_hide_values', state.hideFinancialValues ? '1' : '0');
    syncDashboardControlsUi();
    if (lastStatsData) renderStatsCards(lastStatsData);
    if (lastChartRaw) renderDashboardChart(lastChartRaw);
    if (lastRankingData) renderRankingLists(lastRankingData);
    if (lastRecentInvoices) renderRecentInvoicesTable(lastRecentInvoices);
    if (lastRegimeLimitData) renderRegimeLimitCard(lastRegimeLimitData);
}

function renderRegimeLimitCard(data) {
    const card = document.getElementById('regime-limit-card');
    if (!card) return;
    if (!data || !data.applicable || !data.destaque) {
        card.style.display = 'none';
        card.innerHTML = '';
        return;
    }
    const d = data.destaque;
    const pct = Number(d.percentual_uso || 0);
    const barWidth = Math.min(100, Math.max(0, pct));
    const st = d.status_alerta || 'ok';
    const stLabels = {
        ok: 'Dentro do limite',
        warning: 'Atenção: >= 80% do teto',
        critical: 'Alerta crítico: >= 95% do teto',
        exceeded: 'Teto anual ultrapassado!',
    };
    const extraCount = (data.items || []).length > 1
        ? ` · Mostrando o mais próximo do teto entre ${data.items.length} empresas MEI/Simples`
        : '';

    card.style.display = 'block';
    card.innerHTML = `
        <div class="regime-limit-head">
            <div>
                <div class="regime-limit-title">Termômetro de Faturamento ${Number(d.ano)} — ${escapeAttr(d.razao_social || '')}</div>
                <div class="regime-limit-sub">${escapeAttr(d.rotulo_regime || '')}${extraCount}</div>
            </div>
            <span class="regime-limit-pill is-${st}">${pct.toFixed(1).replace('.', ',')}% · ${stLabels[st] || st}</span>
        </div>
        <div class="regime-limit-bar-track" role="progressbar" aria-valuenow="${Math.round(pct)}" aria-valuemin="0" aria-valuemax="100">
            <div class="regime-limit-bar-fill is-${st}" style="width:${barWidth}%;"></div>
        </div>
        <div class="regime-limit-meta">
            <span>Acumulado: <strong>${formatCurrency(d.faturamento_anual)}</strong> de <strong>${formatCurrency(d.limite_anual)}</strong></span>
            <span>${d.excedente > 0 ? `Excedente: <strong style="color:var(--red-text);">${formatCurrency(d.excedente)}</strong>` : `Margem restante: <strong>${formatCurrency(d.saldo_restante)}</strong>`}</span>
            <span>Média mensal: <strong>${formatCurrency(d.media_mensal)}</strong> · Projeção anual: <strong>${formatCurrency(d.projecao_anual)}</strong></span>
        </div>
    `;
}

export async function loadRegimeLimitCard() {
    const card = document.getElementById('regime-limit-card');
    if (!card) return;
    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({
        date_mode: state.dashboardDateMode || 'emissao',
    });
    if (clientId) qs.set('client_id', String(clientId));
    try {
        const data = await api(`/analytics/regime-limit?${qs.toString()}`);
        lastRegimeLimitData = data;
        renderRegimeLimitCard(data);
    } catch (e) {
        card.style.display = 'none';
    }
}

export async function loadRanking() {
    const rankingSection = document.getElementById('ranking-section');
    if (!rankingSection) return;

    const clientId = state.getGlobalClientId();
    if (clientId) {
        rankingSection.style.display = 'none';
        return;
    }

    rankingSection.style.display = 'grid';
    try {
        const qs = new URLSearchParams({
            period: state.chartPeriod || '12m',
            date_mode: state.dashboardDateMode || 'emissao',
        });
        const data = await api(`/analytics/ranking?${qs.toString()}`);
        lastRankingData = data;
        renderRankingLists(data);
    } catch (e) {
        console.warn('Erro ao carregar ranking:', e);
    }
}

export async function exportReport(format) {
    if (!format) return;
    document.querySelectorAll('.dropdown-menu.show').forEach(m => m.classList.remove('show'));

    const clientId = state.getGlobalClientId();
    const qs = new URLSearchParams({
        format: String(format),
        period: state.chartPeriod || '12m',
    });
    if (clientId) qs.set('client_id', String(clientId));

    try {
        const res = await authFetch(`/api/reports/export?${qs.toString()}`);
        if (!res.ok) {
            if (res.status === 401 && window.App && window.App.logout) {
                window.App.logout(true);
            }
            let errMsg = await res.text();
            try {
                const parsed = JSON.parse(errMsg);
                if (parsed?.detail) errMsg = parsed.detail;
            } catch (_) {}
            throw new Error(errMsg || `Erro HTTP ${res.status} ao exportar relatório.`);
        }

        const blob = await res.blob();
        const blobUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        a.download = `relatorio_nfse_${state.chartPeriod || '12m'}.${format}`;
        a.style.display = 'none';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(blobUrl), 1500);
    } catch (e) {
        const msg = e?.message || 'Não foi possível exportar o relatório.';
        failTaskToast('Falha na Exportação', msg);
        await uiAlert({ title: 'Erro ao exportar relatório', message: msg, variant: 'error' });
    }
}

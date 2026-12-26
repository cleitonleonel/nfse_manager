import { api, authFetch } from '../core/api.js';
import { state } from '../core/state.js';
import { completeTaskToast, uiAlert, uiConfirm, uiPrompt, escapeAttr, initDateField, setDateFieldValue } from '../core/ui.js';

let trSearchTimer = null;

function fmtMoney(v) {
    if (state.hideFinancialValues) return 'R$ •••••';
    return new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(Number(v || 0));
}

function fmtDateBr(iso) {
    if (!iso || iso.length < 10) return '-';
    return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;
}

export function debouncedTreasurySearch() {
    clearTimeout(trSearchTimer);
    trSearchTimer = setTimeout(() => loadTreasuryPage(), 250);
}

export function toggleTreasuryNewForm(forceState = null) {
    const card = document.getElementById('tr-new-form-card');
    if (!card) return;
    const show = forceState !== null ? Boolean(forceState) : card.style.display === 'none';
    card.style.display = show ? 'block' : 'none';
    if (show) {
        initDateField('tr-new-venc', { mode: 'iso' });
        const venc = document.getElementById('tr-new-venc');
        if (venc && !venc.value) {
            setDateFieldValue(venc, new Date().toISOString().slice(0, 10), false);
        }
    }
}

export async function loadTreasuryPage() {
    const tbody = document.getElementById('treasury-titles-tbody');
    if (!tbody) return;

    const clientId = state.getGlobalClientId();
    const status = (document.getElementById('tr-filter-status')?.value || '').trim();
    const q = (document.getElementById('tr-filter-q')?.value || '').trim();

    const qsSum = new URLSearchParams();
    const qsList = new URLSearchParams();
    if (clientId) {
        qsSum.set('client_id', String(clientId));
        qsList.set('client_id', String(clientId));
    }
    if (status) qsList.set('status', status);
    if (q) qsList.set('q', q);

    try {
        const [sum, listRes] = await Promise.all([
            api(`/treasury/summary?${qsSum.toString()}`),
            api(`/treasury/titles?${qsList.toString()}`),
        ]);

        const setEl = (id, txt) => {
            const el = document.getElementById(id);
            if (el) el.textContent = txt;
        };
        setEl('tr-stat-receber', fmtMoney(sum.a_receber));
        setEl('tr-stat-titulos', `${sum.total_titulos || 0} título(s) cadastrado(s)`);
        setEl('tr-stat-vencido', fmtMoney(sum.vencido));
        setEl('tr-stat-conciliados', `${sum.total_conciliados || 0} conciliado(s) via extrato`);
        setEl('tr-stat-recebido', fmtMoney(sum.recebido_mes));
        setEl('tr-stat-adiantamentos', fmtMoney(sum.adiantamentos_disponiveis));
        setEl('tr-stat-pendencias', `${sum.pendencias_cancelamento_qtd || 0} pendência(s) de cancelamento`);

        const items = Array.isArray(listRes?.items) ? listRes.items : [];
        if (items.length === 0) {
            tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; color:var(--text3); padding:24px;">Nenhum título encontrado neste filtro.</td></tr>';
            return;
        }

        const badgeMap = {
            aberto: ['badge-info', 'Em aberto'],
            parcial: ['badge-warning', 'Parcial'],
            vencido: ['badge-danger', 'Vencido'],
            liquidado: ['badge-success', 'Liquidado'],
            pendencia_cancelamento: ['badge-danger', 'Pendência (Cancelada)'],
            estornado: ['badge-neutral', 'Estornado'],
        };

        tbody.innerHTML = items.map(t => {
            const [cls, lbl] = badgeMap[t.status] || ['badge-neutral', t.status];
            const concBadge = t.conciliado_extrato
                ? ' <span class="badge badge-success" style="font-size:10px;">OFX/CSV</span>'
                : '';
            let actionHtml = '';
            if (['aberto', 'parcial', 'vencido'].includes(t.status)) {
                actionHtml = `<button type="button" class="btn btn-secondary btn-sm" onclick="App.settleTreasuryTitlePrompt(${t.id}, ${Number(t.valor_em_aberto || 0)})">Dar Baixa</button>`;
            } else if (t.status === 'pendencia_cancelamento') {
                actionHtml = `<button type="button" class="btn btn-secondary btn-sm" onclick="App.resolveTreasuryPending(${t.id}, 'converter_adiantamento')">Virar Adiantamento</button>`;
            }
            return `
            <tr>
              <td style="font-family:var(--mono); font-size:12px;">${fmtDateBr(t.data_vencimento)}</td>
              <td>
                <div style="font-weight:600;">${escapeAttr(t.descricao)}</div>
                <div style="font-size:11.5px; color:var(--text3);">${escapeAttr(t.tomador_nome || '-')}</div>
              </td>
              <td style="text-transform:uppercase; font-size:11.5px;">${escapeAttr(t.meio_pagamento || 'pix')}</td>
              <td style="font-family:var(--mono); font-size:12px;">
                <div>${fmtMoney(t.valor_bruto)}</div>
                ${t.valor_split_ibscbs > 0 ? `<div style="font-size:10.5px; color:var(--text3);">Split: ${fmtMoney(t.valor_split_ibscbs)}</div>` : ''}
              </td>
              <td style="font-family:var(--mono); font-size:12px;">
                <div style="color:var(--green);">${fmtMoney(t.valor_recebido)}</div>
                <div style="font-size:10.5px; color:var(--text3);">Aberto: ${fmtMoney(t.valor_em_aberto)}</div>
              </td>
              <td><span class="badge ${cls}" style="font-size:11px;">${lbl}</span>${concBadge}</td>
              <td style="text-align:right;">${actionHtml}</td>
            </tr>`;
        }).join('');
    } catch (e) {
        tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:var(--red);">Erro ao carregar Tesouraria: ${escapeAttr(e.message)}</td></tr>`;
    }
}

export async function submitNewReceivable() {
    const clientId = state.getGlobalClientId() || (state.clientsCache?.[0]?.id || null);
    if (!clientId) {
        return uiAlert({ title: 'Selecione uma empresa', message: 'Selecione uma empresa no topo para lançar um recebível.', variant: 'warning' });
    }
    const descricao = (document.getElementById('tr-new-desc')?.value || '').trim();
    const valor_bruto = parseFloat(document.getElementById('tr-new-valor')?.value || '0');
    const data_vencimento = (document.getElementById('tr-new-venc')?.value || '').trim();
    const tomador_nome = (document.getElementById('tr-new-tomador')?.value || '').trim();
    const tomador_documento = (document.getElementById('tr-new-doc')?.value || '').trim();
    const parcelas = parseInt(document.getElementById('tr-new-parcelas')?.value || '1', 10) || 1;
    const meio_pagamento = document.getElementById('tr-new-meio')?.value || 'pix';
    const valor_entrada_recebido = parseFloat(document.getElementById('tr-new-entrada')?.value || '0') || 0;

    if (!descricao || !(valor_bruto > 0) || !data_vencimento) {
        return uiAlert({ title: 'Campos obrigatórios', message: 'Informe descrição, valor bruto e data de vencimento.', variant: 'warning' });
    }

    try {
        const res = await api('/treasury/titles', 'POST', {
            client_id: Number(clientId),
            descricao,
            valor_bruto,
            data_vencimento,
            tomador_nome: tomador_nome || null,
            tomador_documento: tomador_documento || null,
            parcelas,
            meio_pagamento,
            valor_entrada_recebido,
        });
        completeTaskToast('Recebível lançado', `${res.total || 1} parcela(s) registrada(s) na Tesouraria.`, 3500);
        toggleTreasuryNewForm(false);
        await loadTreasuryPage();
    } catch (e) {
        await uiAlert({ title: 'Erro ao lançar recebível', message: e.message, variant: 'error' });
    }
}

export async function settleTreasuryTitlePrompt(titleId, valorAberto) {
    const raw = await uiPrompt({
        title: `Registrar Baixa — Título #${titleId}`,
        message: 'Informe o valor recebido (baixa total ou parcial):',
        defaultValue: String(Number(valorAberto || 0).toFixed(2)),
        confirmText: 'Confirmar Baixa',
    });
    if (raw === null) return;
    const val = parseFloat(String(raw).replace(',', '.'));
    if (!Number.isFinite(val) || val <= 0) return;
    try {
        await api(`/treasury/titles/${Number(titleId)}/settle`, 'POST', { valor_pago: val });
        completeTaskToast('Baixa registrada', `Recebimento de R$ ${val.toFixed(2)} lançado com sucesso.`, 3000);
        await loadTreasuryPage();
    } catch (e) {
        await uiAlert({ title: 'Erro ao registrar baixa', message: e.message, variant: 'error' });
    }
}

export async function resolveTreasuryPending(titleId, acao) {
    const ok = await uiConfirm({
        title: 'Resolver Pendência de Cancelamento',
        message: 'Converter o valor já recebido deste título cancelado em Adiantamento disponível para o tomador?',
        confirmText: 'Converter em Adiantamento',
    });
    if (!ok) return;
    try {
        const res = await api(`/treasury/titles/${Number(titleId)}/resolve-pending`, 'POST', { acao });
        completeTaskToast('Pendência resolvida', res.message || 'Atualizado com sucesso.', 3500);
        await loadTreasuryPage();
    } catch (e) {
        await uiAlert({ title: 'Erro ao resolver pendência', message: e.message, variant: 'error' });
    }
}

export async function uploadTreasuryStatement(inputEl) {
    const file = inputEl?.files?.[0];
    if (!file) return;
    const clientId = state.getGlobalClientId() || (state.clientsCache?.[0]?.id || null);
    if (!clientId) {
        inputEl.value = '';
        return uiAlert({ title: 'Selecione uma empresa', message: 'Selecione uma empresa no topo antes de importar o extrato.', variant: 'warning' });
    }
    const fd = new FormData();
    fd.append('client_id', String(clientId));
    fd.append('file', file);
    try {
        const res = await authFetch('/api/treasury/reconcile-statement', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data?.detail || 'Falha na conciliação.');
        completeTaskToast(
            'Conciliação concluída',
            `${data.total_conciliados || 0} título(s) liquidado(s) de ${data.total_lancamentos_credito || 0} crédito(s) no extrato.`,
            4500
        );
        await loadTreasuryPage();
    } catch (e) {
        await uiAlert({ title: 'Erro ao conciliar extrato', message: e.message, variant: 'error' });
    } finally {
        inputEl.value = '';
    }
}

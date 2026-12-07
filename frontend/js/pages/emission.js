import { api, authFetch } from '../core/api.js';
import { state } from '../core/state.js';
import { showTaskToast, completeTaskToast, failTaskToast, uiAlert, uiConfirm, uiPrompt, maskCnpj, maskCep, formatCnpj, formatCep, escapeAttr, initDateField, setDateFieldValue } from '../core/ui.js';
import { enhanceSelects } from '../core/custom-select.js';
import { loadBatchImports } from './batch.js';

let savedCustomers = [];
let savedServices = [];
let savedRecurringTemplates = [];
let catalogFavorites = [];
let catalogServicos = [];
let catalogIndOps = [];
let catalogCClassTribs = [];
let allAnexoViiiCorrelacoes = null;
let currentCorrelacoes = [];
let currentNbsCombinations = null;
let showingAllNbs = false;
let showingAllClassTrib = false;
let showingAllIndOp = false;

let activeDraftQueueId = null;
let activeDraftIdempotencyKey = null;
let eqFilterStatus = 'all';
let eqItemsCache = [];
let eqStatsCache = { draft: 0, pending_retry: 0, processing: 0, failed_permanent: 0, sent: 0, active_total: 0 };
let eqCountdownInterval = null;
let eqNetworkListenersBound = false;
let lastNetworkQueuedInfo = null;
const OFFLINE_DRAFTS_STORAGE_KEY = 'nfse_offline_emission_drafts_v1';

const LC116_GROUP_LABELS = {
    '01': '01 — Informática e Tecnologia da Informação',
    '02': '02 — Pesquisas e Desenvolvimento',
    '03': '03 — Locação e Cessão de Bens/Direitos',
    '04': '04 — Saúde, Medicina e Assistência Médica',
    '05': '05 — Medicina Veterinária',
    '06': '06 — Estética, Cuidados Pessoais e Atividades Físicas',
    '07': '07 — Engenharia, Arquitetura e Construção Civil',
    '08': '08 — Educação, Ensino e Treinamento',
    '09': '09 — Hospedagem e Turismo',
    '10': '10 — Intermediação, Agenciamento e Corretagem',
    '11': '11 — Guarda, Estacionamento, Vigilância e Logística',
    '12': '12 — Diversões, Lazer e Eventos',
    '13': '13 — Fonografia, Fotografia e Reprografia',
    '14': '14 — Manutenção, Reparo e Serviços sobre Bens',
    '15': '15 — Bancos, Serviços Financeiros e Cartões',
    '16': '16 — Transporte Municipal e Fretamento',
    '17': '17 — Apoio Técnico, Administrativo, Jurídico e Contábil',
    '18': '18 — Regulação de Sinistros e Seguros',
    '19': '19 — Loterias, Apostas e Sorteios',
    '20': '20 — Portuários, Aeroportuários e Terminais',
    '21': '21 — Registros Públicos, Cartorários e Notariais',
    '22': '22 — Exploração de Rodovias',
    '23': '23 — Programação e Comunicação Visual',
    '24': '24 — Chaveiros e Carimbos',
    '25': '25 — Serviços Funerários',
    '26': '26 — Coleta, Remessa e Entrega (Correios)',
    '27': '27 — Assistência Social',
    '28': '28 — Avaliação de Bens e Serviços',
    '29': '29 — Biblioteconomia',
    '30': '30 — Biologia e Biotecnologia',
    '31': '31 — Serviços Técnicos em Edificações e Eletrônica',
    '32': '32 — Desenhos Técnicos',
    '33': '33 — Desembaraço Aduaneiro e Despachantes',
    '34': '34 — Investigações Particulares',
    '35': '35 — Jornalismo e Assessoria de Imprensa',
    '36': '36 — Meteorologia',
    '37': '37 — Artistas, Atletas, Modelos e Manequins',
    '38': '38 — Museologia',
    '39': '39 — Ourivesaria e Lapidação',
    '40': '40 — Obras de Arte sob Encomenda',
    '99': '99 — Serviços Especiais sem Incidência de ISSQN/ICMS',
};

const fmtBRL = v => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(Number(v || 0));

function escapeHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

export function getSelectedClient() {
    const clientId = String(state.getGlobalClientId() || '');
    if (!clientId) return null;
    return (state.clients || []).find(c => String(c.id) === clientId) || null;
}

export function getSelectedClientRegime() {
    const client = getSelectedClient();
    const reg = String(client?.regime_tributario || 'normal').trim().toLowerCase();
    return ['mei', 'simples', 'normal'].includes(reg) ? reg : 'normal';
}

export function isSelectedClientPortalMode() {
    const client = getSelectedClient();
    if (!client) return false;
    const temCert = Boolean((client.cert_path || '').trim()) && client.status_certificado !== 'nao_configurado';
    return !temCert;
}

let lastSyncedClientIdForAmbiente = null;

export function syncEmissionChannelBanner() {
    const banner = document.getElementById('em-portal-mode-banner');
    const bannerText = document.getElementById('em-portal-mode-banner-text');
    const label = document.getElementById('em-transmitir-label');
    const ambEl = document.getElementById('em-ambiente');
    const client = getSelectedClient();
    const portalMode = isSelectedClientPortalMode();
    const regime = getSelectedClientRegime();
    const isMei = regime === 'mei';

    // Ao trocar de empresa, pré-seleciona o ambiente adequado:
    // empresas sem Certificado A1 (Portal Nacional / MEI) só operam em Produção.
    const currentClientId = client ? String(client.id) : '';
    if (ambEl && currentClientId !== lastSyncedClientIdForAmbiente) {
        lastSyncedClientIdForAmbiente = currentClientId;
        const defaultAmb = portalMode ? 'producao' : (client?.ambiente_padrao || 'homologacao');
        if (ambEl.value !== defaultAmb) {
            ambEl.value = defaultAmb;
            ambEl.dispatchEvent(new Event('change', { bubbles: true }));
        }
    }

    const ambienteAtual = ambEl?.value || client?.ambiente_padrao || 'homologacao';
    const portalBloqueadoHomolog = portalMode && ambienteAtual !== 'producao';

    if (banner) {
        banner.style.display = (portalMode || isMei) ? 'block' : 'none';
        banner.style.background = portalBloqueadoHomolog ? 'rgba(245, 158, 11, 0.12)' : 'rgba(59,130,246,0.10)';
        banner.style.borderColor = portalBloqueadoHomolog ? 'rgba(245, 158, 11, 0.45)' : 'rgba(59,130,246,0.35)';
    }
    if (bannerText) {
        if (portalMode && isMei) {
            bannerText.innerHTML = portalBloqueadoHomolog
                ? 'Empresa <strong>MEI (SIMEI)</strong>: alíquota e retenções zeradas. Para emitir pelo Portal Nacional, mude o <strong>Ambiente de Emissão</strong> abaixo para <strong>Produção</strong>.'
                : 'Empresa <strong>MEI (SIMEI)</strong>: alíquota e retenções zeradas. Pronto para emissão completa em <strong>Produção</strong> pelo Portal Nacional.';
        } else if (portalMode) {
            bannerText.innerHTML = portalBloqueadoHomolog
                ? 'Para emitir pelo Portal Nacional (usuário e senha), mude o <strong>Ambiente de Emissão</strong> abaixo para <strong>Produção</strong>.'
                : 'Pronto para emissão completa em <strong>Produção</strong> pelo Portal Nacional (usuário e senha).';
        } else if (isMei) {
            bannerText.innerHTML = 'Empresa enquadrada como <strong>MEI (SIMEI)</strong>: ISS fixo no DAS-MEI — alíquota e retenções zeradas na NFS-e.';
        }
    }
    if (label) {
        label.textContent = portalMode
            ? 'Transmitir imediatamente via Portal Nacional (Usuário e Senha)'
            : 'Transmitir imediatamente ao ADN / Sefin (mTLS)';
    }

    const aliqEl = document.getElementById('em-aliq-iss');
    const issRetEl = document.getElementById('em-iss-retido');
    const retFedEl = document.getElementById('em-reter-federais');
    if (aliqEl) {
        if (isMei) {
            aliqEl.value = '0';
            aliqEl.disabled = true;
        } else {
            aliqEl.disabled = false;
            if (aliqEl.value === '0') aliqEl.value = '2';
        }
    }
    if (issRetEl) {
        if (isMei) issRetEl.checked = false;
        issRetEl.disabled = isMei;
    }
    if (retFedEl) {
        if (isMei) retFedEl.checked = false;
        retFedEl.disabled = isMei;
    }
}

export async function initEmissionPage() {
    // Substitui os <select> nativos por dropdowns próprios (evita seleção
    // acidental no mesmo clique que abre o popup nativo no Linux/GTK).
    enhanceSelects(document.getElementById('page-emission'));
    bindEmissionQueueNetworkListeners();
    syncEmissionChannelBanner();
    await syncOfflineLocalDraftsIfOnline();
    await Promise.all([
        loadCatalogOptions(),
        loadSavedCustomersAndServices(),
        loadFilaContingencia(),
    ]);
    // Inicializa a correlação inicial conforme o cTribNac selecionado
    const initialCtrib = document.getElementById('em-ctribnac')?.value || '010101';
    await onChangeCTribNac(initialCtrib);
}

export function switchEmissionTab(tab) {
    const tabs = ['emitir', 'lote', 'fila', 'cadastros'];
    tabs.forEach(t => {
        const el = document.getElementById(`emission-tab-${t}`);
        const btn = document.getElementById(`tab-btn-${t}`);
        if (el) {
            el.style.display = t === tab ? (t === 'emitir' ? 'grid' : 'block') : 'none';
        }
        if (btn) {
            const isActive = t === tab;
            btn.classList.toggle('active', isActive);
            btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
        }
    });
    if (tab === 'lote') {
        renderLoteTab();
        loadBatchImports();
    }
    if (tab === 'fila') loadFilaContingencia();
    if (tab === 'cadastros') renderSavedRegistriesTables();
}

export function switchCadastrosSubTab(subtab = 'tomadores') {
    const isTomadores = subtab !== 'servicos';
    const panelTom = document.getElementById('cadastros-panel-tomadores');
    const panelSrv = document.getElementById('cadastros-panel-servicos');
    const btnTom = document.getElementById('cadastros-subtab-tomadores');
    const btnSrv = document.getElementById('cadastros-subtab-servicos');
    if (panelTom) panelTom.style.display = isTomadores ? 'block' : 'none';
    if (panelSrv) panelSrv.style.display = isTomadores ? 'none' : 'block';
    if (btnTom) {
        btnTom.classList.toggle('active', isTomadores);
        btnTom.setAttribute('aria-selected', isTomadores ? 'true' : 'false');
    }
    if (btnSrv) {
        btnSrv.classList.toggle('active', !isTomadores);
        btnSrv.setAttribute('aria-selected', !isTomadores ? 'true' : 'false');
    }
}

export function syncEmissionCollapsibleSummaries() {
    const reformaSummary = document.getElementById('em-reforma-summary-inline');
    if (reformaSummary) {
        const cClass = document.getElementById('em-cclasstrib')?.value || '000001';
        const cInd = document.getElementById('em-cindop')?.value || '100301';
        const hasImovel = Boolean(document.getElementById('em-imovel-enabled')?.checked);
        reformaSummary.textContent = hasImovel
            ? `cClassTrib ${cClass} · cIndOp ${cInd} · Bem Imóvel ativo`
            : `cClassTrib ${cClass} · cIndOp ${cInd}`;
    }
}

function getEmissionCompetenciaIso() {
    const raw = (document.getElementById('em-data-competencia')?.value || '').trim();
    if (/^\d{4}-\d{2}-\d{2}/.test(raw)) return raw.slice(0, 10);
    return new Date().toISOString().slice(0, 10);
}

async function loadCatalogOptions() {
    const compIso = getEmissionCompetenciaIso();
    const ambienteAtual = document.getElementById('em-ambiente')?.value || (isSelectedClientPortalMode() ? 'producao' : (getSelectedClient()?.ambiente_padrao || 'homologacao'));
    try {
        const [servicos, indops, cclasstribs] = await Promise.all([
            api('/catalogs/servicos?limite=500').catch(() => []),
            api(`/catalogs/indop?data_competencia=${encodeURIComponent(compIso)}&ambiente=${encodeURIComponent(ambienteAtual)}`).catch(() => []),
            api(`/catalogs/cclasstrib?apenas_nfse=true&data_competencia=${encodeURIComponent(compIso)}&ambiente=${encodeURIComponent(ambienteAtual)}`).catch(() => []),
        ]);
        catalogServicos = servicos || [];
        catalogIndOps = indops || [];
        catalogCClassTribs = cclasstribs || [];

        // Preenche select cTribNac com todos os 338 serviços oficiais da LC 116 agrupados
        const ctribSel = document.getElementById('em-ctribnac');
        if (ctribSel && catalogServicos.length > 0) {
            const currentVal = ctribSel.value || '010101';
            const groups = new Map();
            for (const s of catalogServicos) {
                const gCode = String(s.cTribNac || '').slice(0, 2) || '99';
                if (!groups.has(gCode)) groups.set(gCode, []);
                groups.get(gCode).push(s);
            }
            ctribSel.innerHTML = Array.from(groups.entries()).map(([gCode, list]) => {
                const gLabel = LC116_GROUP_LABELS[gCode] || `Grupo ${gCode}`;
                const opts = list.map(s => {
                    const desc = s.descricao || `Serviço ${s.cTribNac}`;
                    return `<option value="${s.cTribNac}">${s.cTribNac} (${s.item_lc116}) — ${escapeHtml(desc)}</option>`;
                }).join('');
                return `<optgroup label="${escapeHtml(gLabel)}">${opts}</optgroup>`;
            }).join('');
            ctribSel.value = catalogServicos.some(s => s.cTribNac === currentVal) ? currentVal : catalogServicos[0].cTribNac;
        }

        // Preenche select cIndOp com todos os 28 indicadores oficiais
        const indopSel = document.getElementById('em-cindop');
        if (indopSel && catalogIndOps.length > 0) {
            populateIndOpSelect(catalogIndOps, indopSel.value || '100301', false);
        }

        // Preenche select cClassTrib com todas as 66 classificações válidas na NFS-e
        const classSel = document.getElementById('em-cclasstrib');
        if (classSel && catalogCClassTribs.length > 0) {
            populateClassTribSelect(catalogCClassTribs, classSel.value || '000001', false);
        }
    } catch (e) {
        console.warn('Erro ao carregar opções de catálogos:', e);
    }
}

export async function loadSavedCustomersAndServices() {
    syncEmissionChannelBanner();
    recalculateEmissionPreview();
    const clientId = state.getGlobalClientId();
    const qs = clientId ? `?client_id=${clientId}` : '';
    try {
        const [custs, srvs, favs] = await Promise.all([
            api(`/customers${qs}`).catch(() => []),
            api(`/service-items${qs}`).catch(() => []),
            api('/catalogs/favoritos').catch(() => []),
        ]);
        savedCustomers = custs || [];
        savedServices = srvs || [];
        catalogFavorites = favs || [];

        const custSel = document.getElementById('em-customer-select');
        if (custSel) {
            const count = savedCustomers.length;
            let html = `<option value="">-- Selecionar Tomador Salvo (${count}) --</option>`;
            if (savedCustomers.length > 0) {
                html += savedCustomers.map(c => {
                    const docPart = c.documento ? ` (${c.documento})` : '';
                    const grpPart = c.grupo ? `[${c.grupo}] ` : '';
                    const name = c.razao_social || c.documento || 'Tomador';
                    return `<option value="${c.id}">${escapeAttr(grpPart + name + docPart)}</option>`;
                }).join('');
            }
            custSel.innerHTML = html;
        }
        syncCustomerGroupControls();

        const srvSel = document.getElementById('em-service-select');
        if (srvSel) {
            let html = `<option value="">-- Selecionar Serviço para Emissão --</option>`;
            if (savedServices.length > 0) {
                html += `<optgroup label="Meus Serviços Cadastrados">`;
                html += savedServices.map(s => {
                    const tit = s.titulo || s.descricao || 'Serviço Recorrente';
                    const cTrib = s.c_trib_nac ? `cTribNac ${s.c_trib_nac}` : '';
                    const val = s.valor_unitario > 0 ? fmtBRL(s.valor_unitario) : '';
                    const meta = [cTrib, val].filter(Boolean).join(' - ');
                    const metaStr = meta ? ` (${meta})` : '';
                    return `<option value="srv_${s.id}">★ ${tit}${metaStr}</option>`;
                }).join('');
                html += `</optgroup>`;
            }
            if (catalogFavorites.length > 0) {
                html += `<optgroup label="Modelos Pré-configurados (Anexo VIII / LC 116)">`;
                html += catalogFavorites.map((f, idx) => {
                    const tit = f.nome || f.titulo || f.descricao_nbs || 'Serviço Padrão';
                    const lc = f.item_lc116 ? `LC 116: ${f.item_lc116}` : (f.cTribNac ? `cTribNac: ${f.cTribNac}` : '');
                    const nbs = f.cNBS ? `NBS: ${f.cNBS}` : '';
                    const meta = [lc, nbs].filter(Boolean).join(' | ');
                    const metaStr = meta ? ` (${meta})` : '';
                    return `<option value="fav_${idx}">${tit}${metaStr}</option>`;
                }).join('');
                html += `</optgroup>`;
            }
            srvSel.innerHTML = html;
        }
        renderSavedRegistriesTables();
        renderLoteTab();
    } catch (e) {
        console.warn('Erro ao carregar cadastros recorrentes:', e);
    }
}

export function onSelectSavedCustomer(customerId) {
    if (!customerId) return;
    const c = savedCustomers.find(x => String(x.id) === String(customerId));
    if (!c) return;
    document.getElementById('em-tomador-doc').value = c.documento || '';
    document.getElementById('em-tomador-nome').value = c.razao_social || '';
    document.getElementById('em-tomador-email').value = c.email || '';
    document.getElementById('em-tomador-cep').value = c.cep || '';
    document.getElementById('em-tomador-logradouro').value = c.logradouro || '';
    document.getElementById('em-tomador-numero').value = c.numero || 'S/N';
    document.getElementById('em-tomador-bairro').value = c.bairro || '';
    if (c.complemento) {
        const comp = document.getElementById('em-tomador-complemento');
        if (comp) comp.value = c.complemento;
    }
    document.getElementById('em-tomador-ibge').value = c.codigo_municipio || '3201308';
    const grpEl = document.getElementById('em-tomador-grupo');
    if (grpEl) grpEl.value = c.grupo || '';
}

export async function onSelectSavedService(val) {
    if (!val) return;
    if (val.startsWith('srv_')) {
        const id = val.replace('srv_', '');
        const s = savedServices.find(x => String(x.id) === String(id));
        if (!s) return;
        const targetCtrib = s.c_trib_nac || '010101';
        ensureSelectHasOption('em-ctribnac', targetCtrib);
        await onChangeCTribNac(targetCtrib, s.c_nbs || '115021000');
        if (s.c_class_trib) {
            ensureSelectHasOption('em-cclasstrib', s.c_class_trib);
            onSelectClassTrib(s.c_class_trib);
        }
        if (s.c_ind_op) {
            ensureSelectHasOption('em-cindop', s.c_ind_op);
            onSelectIndOp(s.c_ind_op);
        }
        document.getElementById('em-descricao').value = s.descricao || s.titulo || '';
        if (s.valor_unitario > 0) document.getElementById('em-valor').value = s.valor_unitario;
        if (s.aliquota_iss != null) document.getElementById('em-aliq-iss').value = s.aliquota_iss;
        document.getElementById('em-iss-retido').checked = Boolean(s.iss_retido);
        document.getElementById('em-reter-federais').checked = Boolean(s.reter_federais);
    } else if (val.startsWith('fav_')) {
        const idx = parseInt(val.replace('fav_', ''), 10);
        const f = catalogFavorites[idx];
        if (!f) return;
        const targetCtrib = f.cTribNac || '010101';
        ensureSelectHasOption('em-ctribnac', targetCtrib);
        const targetNbs = (f.cNBS || f.nbs || '115021000').replace(/\D/g, '');
        await onChangeCTribNac(targetCtrib, targetNbs);
        if (f.cClassTrib) {
            ensureSelectHasOption('em-cclasstrib', f.cClassTrib);
            onSelectClassTrib(f.cClassTrib);
        }
        if (f.indop) {
            ensureSelectHasOption('em-cindop', f.indop);
            onSelectIndOp(f.indop);
        }
        document.getElementById('em-descricao').value = f.nome || f.titulo || f.descricao_nbs || '';
        if (f.aliquota_iss_padrao != null) document.getElementById('em-aliq-iss').value = f.aliquota_iss_padrao;
    }
    await recalculateEmissionPreview();
}

function syncCatalogOutOfTableWarning() {
    const banner = document.getElementById('em-catalog-outdated-banner');
    const bannerText = document.getElementById('em-catalog-outdated-banner-text');
    if (!banner || !bannerText) return;

    const cClassVal = (document.getElementById('em-cclasstrib')?.value || '').trim();
    const cIndVal = (document.getElementById('em-cindop')?.value || '').trim();
    const outItems = [];

    if (cClassVal && catalogCClassTribs.length > 0 && !catalogCClassTribs.some(c => String(c.codigo) === cClassVal)) {
        outItems.push(`<strong>cClassTrib ${escapeHtml(cClassVal)}</strong>`);
    }
    if (cIndVal && catalogIndOps.length > 0 && !catalogIndOps.some(i => String(i.cIndOp) === cIndVal)) {
        outItems.push(`<strong>cIndOp ${escapeHtml(cIndVal)}</strong>`);
    }

    if (outItems.length > 0) {
        const comp = getEmissionCompetenciaIso();
        banner.style.display = 'block';
        bannerText.innerHTML = `${outItems.join(' e ')} não consta(m) na tabela oficial vigente em <strong>${escapeHtml(comp)}</strong> (<em>Fora da tabela em uso</em>). Revise antes de transmitir — a emissão permanece liberada.`;
    } else {
        banner.style.display = 'none';
        bannerText.innerHTML = '';
    }
}

export function onSelectClassTrib(val) {
    if (!val) return;
    const hintClass = document.getElementById('hint-cclasstrib');
    if (hintClass) {
        const found = catalogCClassTribs.find(c => String(c.codigo) === String(val));
        if (found) {
            let red = '';
            if (found.perc_red_ibs > 0) {
                red = ` | Redução: ${found.perc_red_ibs}% IBS / ${found.perc_red_cbs || found.perc_red_ibs}% CBS`;
            }
            hintClass.innerHTML = `<span>${found.nome || found.nome_reduzido}${red}</span>`;
        } else if (catalogCClassTribs.length > 0) {
            hintClass.innerHTML = `<span style="color:#d97706; font-weight:600;">⚠️ ${escapeHtml(val)} — Fora da tabela em uso nesta competência (não bloqueia a emissão)</span>`;
        } else {
            const opt = document.getElementById('em-cclasstrib')?.selectedOptions?.[0];
            hintClass.innerHTML = `<span>${opt ? opt.text : `Classificação Tributária ${val}`}</span>`;
        }
    }
    syncCatalogOutOfTableWarning();
    recalculateEmissionPreview();
}

export function onSelectIndOp(val) {
    if (!val) return;
    const hintIndop = document.getElementById('hint-cindop');
    if (hintIndop) {
        const found = catalogIndOps.find(i => String(i.cIndOp) === String(val));
        if (found) {
            hintIndop.innerHTML = `<span>Local de incidência: ${found.local_incidencia || 'Padrão'}</span>`;
        } else if (catalogIndOps.length > 0) {
            hintIndop.innerHTML = `<span style="color:#d97706; font-weight:600;">⚠️ ${escapeHtml(val)} — Fora da tabela em uso nesta competência (não bloqueia a emissão)</span>`;
        } else {
            const opt = document.getElementById('em-cindop')?.selectedOptions?.[0];
            hintIndop.innerHTML = `<span>${opt ? opt.text : `Indicador de Operação ${val}`}</span>`;
        }
    }
    if (['020101', '020201', '020301'].includes(String(val))) {
        const chk = document.getElementById('em-imovel-enabled');
        const sec = document.getElementById('em-imovel-section');
        if (chk) chk.checked = true;
        if (sec) sec.style.display = 'block';
    }
    syncCatalogOutOfTableWarning();
    recalculateEmissionPreview();
}

function getImovelPayloadFromForm() {
    const enabled = document.getElementById('em-imovel-enabled')?.checked;
    if (!enabled) return null;
    const insc = (document.getElementById('em-imovel-insc')?.value || '').trim();
    const cib = (document.getElementById('em-imovel-cib')?.value || '').replace(/[^0-9A-Za-z]/g, '').toUpperCase();
    const cep = (document.getElementById('em-imovel-cep')?.value || '').replace(/\D/g, '');
    const lgr = (document.getElementById('em-imovel-lgr')?.value || '').trim();
    const nro = (document.getElementById('em-imovel-nro')?.value || '').trim();
    const cpl = (document.getElementById('em-imovel-cpl')?.value || '').trim();
    const bairro = (document.getElementById('em-imovel-bairro')?.value || '').trim();

    if (cib.length === 8) {
        const obj = { cCIB: cib };
        if (insc) obj.inscImobFisc = insc;
        return obj;
    }
    if (cep.length === 8 && lgr && nro && bairro) {
        const end = { CEP: cep, xLgr: lgr, nro, xBairro: bairro };
        if (cpl) end.xCpl = cpl;
        const obj = { end };
        if (insc) obj.inscImobFisc = insc;
        return obj;
    }
    return null;
}

export function toggleImovelMode() {
    const enabled = document.getElementById('em-imovel-enabled')?.checked;
    const sec = document.getElementById('em-imovel-section');
    if (sec) sec.style.display = enabled ? 'block' : 'none';
    recalculateEmissionPreview();
}

export async function applyLocacaoImovelPreset(updateFields = true) {
    const chk = document.getElementById('em-imovel-enabled');
    const sec = document.getElementById('em-imovel-section');
    if (chk) chk.checked = true;
    if (sec) sec.style.display = 'block';

    if (updateFields) {
        ensureSelectHasOption('em-cclasstrib', '200027');
        ensureSelectHasOption('em-cindop', '020101');
        const cClassEl = document.getElementById('em-cclasstrib');
        if (cClassEl) cClassEl.value = '200027';
        const cIndEl = document.getElementById('em-cindop');
        if (cIndEl) cIndEl.value = '020101';
        const aliqIssEl = document.getElementById('em-aliq-iss');
        if (aliqIssEl) aliqIssEl.value = '0.00';
    }

    const valorAluguel = parseFloat(document.getElementById('em-valor')?.value || '0') || 0;
    const tipoLoc = document.getElementById('em-locacao-tipo')?.value || 'residencial';
    const diaVenc = parseInt(document.getElementById('em-locacao-dia-venc')?.value || '10', 10) || 10;
    const cib = (document.getElementById('em-imovel-cib')?.value || '').trim();
    const insc = (document.getElementById('em-imovel-insc')?.value || '').trim();
    const lgr = (document.getElementById('em-imovel-lgr')?.value || '').trim();
    const nro = (document.getElementById('em-imovel-nro')?.value || '').trim();
    const bairro = (document.getElementById('em-imovel-bairro')?.value || '').trim();
    const endResumo = [lgr, nro, bairro].filter(Boolean).join(', ');

    try {
        const res = await api('/tax/calculate-locacao', 'POST', {
            valor_aluguel: valorAluguel,
            tipo_locacao: tipoLoc,
            dia_vencimento: diaVenc,
            c_cib: cib || null,
            insc_imob_fisc: insc || null,
            endereco_resumo: endResumo || null,
        });
        const sumEl = document.getElementById('em-locacao-summary');
        if (sumEl) {
            sumEl.style.display = 'block';
            sumEl.textContent = `Locação ${res.tipo_locacao} · Vencimento: ${res.data_vencimento_br} · Redutor Social: ${fmtBRL(res.redutor_social_aplicado)} · Base IBS/CBS: ${fmtBRL(res.base_tributavel_ibscbs)} (Redução 70% — cClassTrib 200027)`;
        }
        if (updateFields && res.descricao_sugerida) {
            const descEl = document.getElementById('em-descricao');
            if (descEl) descEl.value = res.descricao_sugerida;
        }
        if (updateFields) {
            completeTaskToast('Padrão Locação Aplicado', `cClassTrib 200027 / cIndOp 020101 · Vencimento ${res.data_vencimento_br}.`, 3500);
        }
    } catch (e) {
        console.warn('Erro ao calcular locação de imóvel:', e);
    }
    recalculateEmissionPreview();
}

function populateClassTribSelect(list, preferredVal = null, filteredByNbs = false) {
    const classSel = document.getElementById('em-cclasstrib');
    if (!classSel || !list || list.length === 0) return;

    const currentVal = preferredVal || classSel.value || '000001';
    const formatOpt = (c) => {
        const label = c.nome_reduzido || c.nome || `Classificação ${c.codigo}`;
        const redText = c.perc_red_ibs > 0 ? ` (Red. ${c.perc_red_ibs}%)` : '';
        return `<option value="${c.codigo}">${c.codigo} — ${escapeHtml(label)}${redText}</option>`;
    };

    if (filteredByNbs) {
        classSel.innerHTML = `<optgroup label="Compatíveis com a NBS selecionada (${list.length})">${list.map(formatOpt).join('')}</optgroup>`;
    } else {
        const anexo = list.filter(c => c.ind_anexo_viii);
        const outras = list.filter(c => !c.ind_anexo_viii);
        let html = '';
        if (anexo.length > 0) {
            html += `<optgroup label="Anexo VIII — NFS-e (${anexo.length})">${anexo.map(formatOpt).join('')}</optgroup>`;
        }
        if (outras.length > 0) {
            html += `<optgroup label="Demais Classificações Aplicáveis à NFS-e (${outras.length})">${outras.map(formatOpt).join('')}</optgroup>`;
        }
        classSel.innerHTML = html || list.map(formatOpt).join('');
    }
    classSel.value = list.some(c => String(c.codigo) === String(currentVal)) ? String(currentVal) : String(list[0].codigo);
}

function populateIndOpSelect(list, preferredVal = null, filteredByNbs = false) {
    const indopSel = document.getElementById('em-cindop');
    if (!indopSel || !list || list.length === 0) return;

    const currentVal = preferredVal || indopSel.value || '100301';
    const optsHtml = list.map(i => {
        const desc = i.local_incidencia || 'Local de incidência padrão';
        return `<option value="${i.cIndOp}">${i.cIndOp} — ${escapeHtml(desc)}</option>`;
    }).join('');
    indopSel.innerHTML = filteredByNbs
        ? `<optgroup label="Compatíveis com a NBS selecionada (${list.length})">${optsHtml}</optgroup>`
        : optsHtml;
    indopSel.value = list.some(i => String(i.cIndOp) === String(currentVal)) ? String(currentVal) : String(list[0].cIndOp);
}

export function toggleAllClassTribOptions(forceAll = null) {
    const btn = document.getElementById('btn-show-all-cclasstrib');
    const wantAll = forceAll !== null ? forceAll : !showingAllClassTrib;
    const currentVal = document.getElementById('em-cclasstrib')?.value || '000001';

    if (!wantAll && currentNbsCombinations?.cclasstrib_compativeis?.length > 0) {
        showingAllClassTrib = false;
        populateClassTribSelect(currentNbsCombinations.cclasstrib_compativeis, currentVal, true);
        if (btn) btn.textContent = `Ver todas (${catalogCClassTribs.length || 66})`;
    } else {
        showingAllClassTrib = true;
        if (catalogCClassTribs.length > 0) {
            populateClassTribSelect(catalogCClassTribs, currentVal, false);
        }
        if (btn) btn.textContent = 'Filtrar pela NBS';
    }
    onSelectClassTrib(document.getElementById('em-cclasstrib')?.value);
}

export function toggleAllIndOpOptions(forceAll = null) {
    const btn = document.getElementById('btn-show-all-cindop');
    const wantAll = forceAll !== null ? forceAll : !showingAllIndOp;
    const currentVal = document.getElementById('em-cindop')?.value || '100301';

    if (!wantAll && currentNbsCombinations?.cindop_compativeis?.length > 0) {
        showingAllIndOp = false;
        populateIndOpSelect(currentNbsCombinations.cindop_compativeis, currentVal, true);
        if (btn) btn.textContent = `Ver todos (${catalogIndOps.length || 28})`;
    } else {
        showingAllIndOp = true;
        if (catalogIndOps.length > 0) {
            populateIndOpSelect(catalogIndOps, currentVal, false);
        }
        if (btn) btn.textContent = 'Filtrar pela NBS';
    }
    onSelectIndOp(document.getElementById('em-cindop')?.value);
}

function ensureSelectHasOption(selectId, value, label = null) {
    const sel = document.getElementById(selectId);
    if (!sel || !value) return;
    const cleanVal = String(value).trim();
    if (!cleanVal || cleanVal === 'undefined') return;
    const exists = Array.from(sel.options).some(o => o.value === cleanVal);
    if (!exists) {
        const newOpt = document.createElement('option');
        newOpt.value = cleanVal;
        const isIbsCbsCatalog = selectId === 'em-cclasstrib' || selectId === 'em-cindop';
        newOpt.text = label && !label.includes('undefined')
            ? label
            : (isIbsCbsCatalog ? `${cleanVal} — Fora da tabela em uso` : `${cleanVal} — Opção Específica`);
        if (isIbsCbsCatalog) newOpt.dataset.outOfCatalog = '1';
        sel.appendChild(newOpt);
    }
    if (sel.value !== cleanVal) {
        sel.value = cleanVal;
        sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    syncCatalogOutOfTableWarning();
}

async function populateNbsSelectFromCorrelacoes(correlacoes, preferredNbs = null, groupLabel = null) {
    const nbsSelect = document.getElementById('em-cnbs-select');
    if (!nbsSelect || !correlacoes || correlacoes.length === 0) return false;

    const nbsMap = new Map();
    for (const c of correlacoes) {
        const rawNbs = (c.cNBS || c.c_nbs || c.nbs || '').replace(/\D/g, '');
        if (rawNbs && !nbsMap.has(rawNbs)) {
            const desc = c.descricao_nbs || c.descricao || c.nome_cClassTrib || 'Serviço tributável';
            nbsMap.set(rawNbs, desc);
        }
    }
    if (nbsMap.size === 0) return false;

    const optsHtml = Array.from(nbsMap.entries()).map(([code, desc]) =>
        `<option value="${code}">${code} — ${escapeHtml(desc)}</option>`
    ).join('');
    nbsSelect.innerHTML = groupLabel
        ? `<optgroup label="${escapeHtml(groupLabel)}">${optsHtml}</optgroup>`
        : optsHtml;

    const chosenNbs = (preferredNbs && nbsMap.has(preferredNbs))
        ? preferredNbs
        : Array.from(nbsMap.keys())[0];

    nbsSelect.value = chosenNbs;
    await onSelectNbsOption(chosenNbs);
    return true;
}

export async function loadAllNbsOptions(forceAll = null) {
    const toggleBtn = document.getElementById('btn-show-all-nbs');
    const hintNbs = document.getElementById('hint-cnbs');
    const wantAll = forceAll !== null ? forceAll : !showingAllNbs;

    if (!wantAll) {
        showingAllNbs = false;
        if (toggleBtn) toggleBtn.textContent = 'Ver todas as NBS';
        const curCtrib = document.getElementById('em-ctribnac')?.value || '010101';
        await onChangeCTribNac(curCtrib);
        return;
    }

    try {
        if (!allAnexoViiiCorrelacoes) {
            if (toggleBtn) toggleBtn.textContent = 'Carregando...';
            allAnexoViiiCorrelacoes = await api('/catalogs/nbs?limite=1500');
        }
        showingAllNbs = true;
        currentCorrelacoes = allAnexoViiiCorrelacoes || [];
        const currentNbs = (document.getElementById('em-cnbs-select')?.value || document.getElementById('em-cnbs')?.value || '').replace(/\D/g, '');
        await populateNbsSelectFromCorrelacoes(
            currentCorrelacoes,
            currentNbs || null,
            'Catálogo Oficial Completo NBS (RFB + Anexo VIII)'
        );
        if (toggleBtn) toggleBtn.textContent = 'Filtrar pelo cTribNac';
        if (hintNbs) hintNbs.innerHTML = `<span>Exibindo todas as nomenclaturas NBS oficiais (${document.getElementById('em-cnbs-select')?.options.length || 0} códigos)</span>`;
    } catch (e) {
        console.warn('Erro ao carregar todas as NBS:', e);
        if (toggleBtn) toggleBtn.textContent = 'Ver todas as NBS';
    }
}

export async function onChangeCTribNac(cTribNac, preferredNbs = null) {
    const clean = (cTribNac || '').replace(/\D/g, '');
    const hintCtrib = document.getElementById('hint-ctribnac');
    const hintNbs = document.getElementById('hint-cnbs');
    const toggleBtn = document.getElementById('btn-show-all-nbs');
    showingAllNbs = false;
    if (toggleBtn) toggleBtn.textContent = 'Ver todas as NBS';

    if (clean.length === 6) {
        const srvMeta = catalogServicos.find(s => s.cTribNac === clean);
        try {
            // Busca correlações no Anexo VIII para este cTribNac
            const correlacoes = await api(`/catalogs/correlacoes?c_trib_nac=${clean}&limite=200`);
            currentCorrelacoes = correlacoes || [];

            // Atualiza hint do subitem LC 116
            if (hintCtrib) {
                const first = currentCorrelacoes[0];
                const item = srvMeta?.item_lc116 || first?.item_lc116 || `${clean.slice(0, 2)}.${clean.slice(2, 4)}`;
                const desc = srvMeta?.descricao || first?.descricao_lc116 || 'Serviço LC 116/2003';
                const issRule = srvMeta?.regra_incidencia_issqn ? ` · Incidência ISS: ${srvMeta.regra_incidencia_issqn}` : '';
                hintCtrib.innerHTML = `<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 14 14"></polyline></svg><span>Subitem ${escapeHtml(item)} — ${escapeHtml(desc)}${escapeHtml(issRule)}</span>`;
            }

            if (await populateNbsSelectFromCorrelacoes(currentCorrelacoes, preferredNbs)) {
                if (hintNbs) {
                    const count = document.getElementById('em-cnbs-select')?.options.length || 0;
                    hintNbs.innerHTML = `<span>${count} nomenclatura(s) NBS oficial(is) vinculada(s) a este cTribNac</span>`;
                }
                return;
            }

            // Fallback para cTribNac sem correlação direta no Anexo VIII (ex: 990101, 990401)
            await loadAllNbsOptions(true);
            if (hintNbs) {
                hintNbs.innerHTML = `<span>Sem vínculo específico no Anexo VIII; exibindo todas as NBS disponíveis.</span>`;
            }
            return;
        } catch (e) {
            console.warn('Correlação Anexo VIII não encontrada:', e);
        }
    }
    await recalculateEmissionPreview();
}

export async function onSelectNbsOption(nbsCode) {
    if (!nbsCode) return;
    const cleanNbs = nbsCode.replace(/\D/g, '');
    const nbsHidden = document.getElementById('em-cnbs');
    if (nbsHidden) nbsHidden.value = cleanNbs;

    const ctribVal = (document.getElementById('em-ctribnac')?.value || '').replace(/\D/g, '');
    showingAllClassTrib = false;
    showingAllIndOp = false;

    const compIso = getEmissionCompetenciaIso();
    try {
        const params = new URLSearchParams();
        if (ctribVal) params.set('c_trib_nac', ctribVal);
        if (compIso) params.set('data_competencia', compIso);
        const qs = params.toString() ? `?${params.toString()}` : '';
        currentNbsCombinations = await api(`/catalogs/nbs/${cleanNbs}/combinacoes${qs}`);
    } catch (_) {
        currentNbsCombinations = null;
    }

    let corr = currentCorrelacoes.find(c => (c.cNBS || c.c_nbs || c.nbs || '').replace(/\D/g, '') === cleanNbs);
    if (!corr && currentCorrelacoes.length > 0) {
        corr = currentCorrelacoes[0];
    }

    const defaultClass = corr?.cClassTrib || corr?.c_class_trib || currentNbsCombinations?.cclasstrib_compativeis?.[0]?.codigo || '000001';
    const defaultIndop = corr?.indop || corr?.c_ind_op || currentNbsCombinations?.cindop_compativeis?.[0]?.cIndOp || '100301';

    const btnCt = document.getElementById('btn-show-all-cclasstrib');
    const btnInd = document.getElementById('btn-show-all-cindop');

    if (currentNbsCombinations?.cclasstrib_compativeis?.length > 0) {
        populateClassTribSelect(currentNbsCombinations.cclasstrib_compativeis, defaultClass, true);
        if (btnCt) btnCt.textContent = `Ver todas (${catalogCClassTribs.length || 66})`;
    } else if (catalogCClassTribs.length > 0) {
        populateClassTribSelect(catalogCClassTribs, defaultClass, false);
        if (btnCt) btnCt.textContent = 'Filtrar pela NBS';
    }

    if (currentNbsCombinations?.cindop_compativeis?.length > 0) {
        populateIndOpSelect(currentNbsCombinations.cindop_compativeis, defaultIndop, true);
        if (btnInd) btnInd.textContent = `Ver todos (${catalogIndOps.length || 28})`;
    } else if (catalogIndOps.length > 0) {
        populateIndOpSelect(catalogIndOps, defaultIndop, false);
        if (btnInd) btnInd.textContent = 'Filtrar pela NBS';
    }

    const hintClass = document.getElementById('hint-cclasstrib');
    if (hintClass) {
        const qtdCt = currentNbsCombinations?.cclasstrib_compativeis?.length || 0;
        const nomeCt = corr?.nome_cClassTrib
            || currentNbsCombinations?.cclasstrib_compativeis?.[0]?.nome
            || 'Classificação padrão';
        const fonteTag = currentNbsCombinations?.regra_geral
            ? 'Regra Geral'
            : (currentNbsCombinations?.fonte === 'sqlite_rfb' || currentNbsCombinations?.fonte === 'calculadora_rfb'
                ? 'Calculadora RFB / Anexo VIII'
                : 'Anexo VIII');
        hintClass.innerHTML = qtdCt > 0
            ? `<span>${qtdCt} opção(ões) vigente(s) para NBS ${cleanNbs} (${escapeHtml(fonteTag)}) · ${escapeHtml(nomeCt)}</span>`
            : `<span>${escapeHtml(nomeCt)}</span>`;
    }
    const hintIndop = document.getElementById('hint-cindop');
    if (hintIndop) {
        const qtdInd = currentNbsCombinations?.cindop_compativeis?.length || 0;
        const localInd = corr?.local_incidencia_ibs
            || currentNbsCombinations?.cindop_compativeis?.[0]?.local_incidencia
            || 'Incidência padrão';
        hintIndop.innerHTML = qtdInd > 0
            ? `<span>${qtdInd} indicador(es) compatível(is) com NBS ${cleanNbs} · ${escapeHtml(localInd)}</span>`
            : `<span>Incidência: ${escapeHtml(localInd)}</span>`;
    }

    await recalculateEmissionPreview();
}

let lastSearchedCnpj = '';
let lastSearchedCep = '';

export function handleEmissionCnpjInput(input) {
    maskCnpj(input);
    const clean = (input.value || '').toUpperCase().replace(/[^0-9A-Z]/g, '');
    if (clean.length === 14 && clean !== lastSearchedCnpj) {
        lastSearchedCnpj = clean;
        lookupEmissionCnpj();
    }
}

export function handleEmissionCepInput(input) {
    maskCep(input);
    const clean = (input.value || '').toUpperCase().replace(/[^0-9A-Z]/g, '');
    if (clean.length === 8 && clean !== lastSearchedCep) {
        lastSearchedCep = clean;
        lookupEmissionCep();
    }
}

export async function lookupEmissionCnpj() {
    const doc = (document.getElementById('em-tomador-doc')?.value || '').toUpperCase().replace(/[^0-9A-Z]/g, '');
    if (doc.length !== 14) return;
    try {
        showTaskToast('Consultando CNPJ', 'Buscando razão social, endereço e código IBGE...');
        const data = await api(`/lookup/cnpj/${doc}`);
        if (data.razao_social) document.getElementById('em-tomador-nome').value = data.razao_social;
        if (data.email) document.getElementById('em-tomador-email').value = data.email;
        if (data.cep) {
            const cepInput = document.getElementById('em-tomador-cep');
            if (cepInput) cepInput.value = formatCep(data.cep);
        }
        if (data.logradouro) document.getElementById('em-tomador-logradouro').value = data.logradouro;
        if (data.numero) document.getElementById('em-tomador-numero').value = data.numero;
        if (data.bairro) document.getElementById('em-tomador-bairro').value = data.bairro;
        if (data.complemento) {
            const comp = document.getElementById('em-tomador-complemento');
            if (comp) comp.value = data.complemento;
        }
        if (data.codigo_municipio) document.getElementById('em-tomador-ibge').value = data.codigo_municipio;
        completeTaskToast('CNPJ Consultado', 'Dados do tomador preenchidos.', 2500);
    } catch (e) {
        failTaskToast('Consulta CNPJ', 'Não foi possível consultar o CNPJ automaticamente.', 3000);
        console.warn('Não foi possível consultar o CNPJ:', e);
    }
}

export async function lookupEmissionCep() {
    const cep = (document.getElementById('em-tomador-cep')?.value || '').replace(/\D/g, '');
    if (cep.length !== 8) return;
    try {
        const data = await api(`/lookup/cep/${cep}`);
        if (data.logradouro) document.getElementById('em-tomador-logradouro').value = data.logradouro;
        if (data.bairro) document.getElementById('em-tomador-bairro').value = data.bairro;
        if (data.codigo_municipio) document.getElementById('em-tomador-ibge').value = data.codigo_municipio;
    } catch (e) {
        console.warn('CEP não encontrado:', e);
    }
}

export async function saveCurrentCustomerFromEmission() {
    const documento = document.getElementById('em-tomador-doc')?.value || '';
    const razao_social = document.getElementById('em-tomador-nome')?.value || '';
    if (!documento || !razao_social) {
        await uiAlert({ title: 'Dados incompletos', message: 'Preencha CNPJ e Razão Social do tomador antes de salvar.', variant: 'warning' });
        return;
    }
    try {
        const clientId = state.getGlobalClientId();
        await api('/customers', 'POST', {
            client_id: clientId ? parseInt(clientId, 10) : null,
            documento,
            razao_social,
            email: document.getElementById('em-tomador-email')?.value || null,
            cep: document.getElementById('em-tomador-cep')?.value || null,
            logradouro: document.getElementById('em-tomador-logradouro')?.value || null,
            numero: document.getElementById('em-tomador-numero')?.value || 'S/N',
            bairro: document.getElementById('em-tomador-bairro')?.value || null,
            complemento: document.getElementById('em-tomador-complemento')?.value || null,
            codigo_municipio: document.getElementById('em-tomador-ibge')?.value || '3201308',
            grupo: (document.getElementById('em-tomador-grupo')?.value || '').trim() || null,
        });
        await loadSavedCustomersAndServices();
        completeTaskToast('Tomador Salvo', 'Tomador salvo com sucesso para emissões futuras!', 3500);
    } catch (e) {
        await uiAlert({ title: 'Erro ao salvar tomador', message: e.message, variant: 'error' });
    }
}

export async function saveCurrentServiceFromEmission() {
    const descricao = document.getElementById('em-descricao')?.value || '';
    if (!descricao) {
        await uiAlert({ title: 'Descrição obrigatória', message: 'Preencha a descrição do serviço antes de salvar.', variant: 'warning' });
        return;
    }
    const titulo = await uiPrompt({
        title: 'Salvar Serviço Recorrente',
        subtitle: 'Informe um título curto para identificar facilmente este serviço em futuras emissões.',
        label: 'Título do serviço recorrente',
        placeholder: 'Ex: Consultoria mensal em TI',
        defaultValue: descricao.slice(0, 45),
        confirmText: 'Salvar Serviço',
        variant: 'primary',
        icon: 'bookmark',
        emptyMessage: 'Informe um título para identificar o serviço.',
    });
    if (!titulo) return;
    try {
        const clientId = state.getGlobalClientId();
        const isMei = getSelectedClientRegime() === 'mei';
        const nbsVal = document.getElementById('em-cnbs-select')?.value || document.getElementById('em-cnbs')?.value || '115021000';
        const created = await api('/service-items', 'POST', {
            client_id: clientId ? parseInt(clientId, 10) : null,
            titulo,
            descricao,
            valor_unitario: parseFloat(document.getElementById('em-valor')?.value || '0'),
            c_trib_nac: document.getElementById('em-ctribnac')?.value || '010101',
            c_nbs: nbsVal.replace(/\D/g, ''),
            c_class_trib: document.getElementById('em-cclasstrib')?.value || '000001',
            c_ind_op: document.getElementById('em-cindop')?.value || '100301',
            aliquota_iss: isMei ? 0 : parseFloat(document.getElementById('em-aliq-iss')?.value || '2'),
            iss_retido: isMei ? false : (document.getElementById('em-iss-retido')?.checked || false),
            reter_federais: isMei ? false : (document.getElementById('em-reter-federais')?.checked || false),
        });
        await loadSavedCustomersAndServices();
        const avisos = (created.avisos_fiscais || []).map(a => `• [${a.codigo}] ${a.mensagem}`).join('\n');
        await uiAlert({
            title: 'Serviço Recorrente Salvo',
            message: 'Serviço salvo com sucesso para emissões futuras!',
            infoBadge: avisos ? `Avisos de compatibilidade NBS:\n${avisos}` : '',
            variant: avisos ? 'warning' : 'success',
        });
    } catch (e) {
        await uiAlert({ title: 'Erro ao salvar serviço', message: e.message, variant: 'error' });
    }
}

export async function recalculateEmissionPreview() {
    const valor = parseFloat(document.getElementById('em-valor')?.value || '0');
    if (!valor || valor <= 0) return;
    syncEmissionCollapsibleSummaries();

    const regimePrestador = getSelectedClientRegime();
    const isMei = regimePrestador === 'mei';
    const aliqIss = isMei ? 0 : parseFloat(document.getElementById('em-aliq-iss')?.value || '2');
    const cClassTrib = document.getElementById('em-cclasstrib')?.value || '000001';
    const cIndOp = document.getElementById('em-cindop')?.value || '100301';
    const cTribNac = document.getElementById('em-ctribnac')?.value || '010101';
    const cNBS = (document.getElementById('em-cnbs-select')?.value || document.getElementById('em-cnbs')?.value || '115021000').replace(/\D/g, '');
    const issRetido = isMei ? false : (document.getElementById('em-iss-retido')?.checked || false);
    const reterFed = isMei ? false : (document.getElementById('em-reter-federais')?.checked || false);
    const compIso = getEmissionCompetenciaIso();

    try {
        const isLocacao200027 = Boolean(document.getElementById('em-imovel-enabled')?.checked) && cClassTrib === '200027';
        const locResumoEl = document.getElementById('em-locacao-summary');
        let valorParaCalculo = valor;
        if (isLocacao200027) {
            const tipoLoc = document.getElementById('em-locacao-tipo')?.value || 'residencial';
            const diaVenc = parseInt(document.getElementById('em-locacao-dia-venc')?.value || '10', 10) || 10;
            const locCalc = await api('/tax/calculate-locacao', 'POST', {
                valor_aluguel: valor,
                tipo_locacao: tipoLoc,
                dia_vencimento: diaVenc,
                data_competencia: compIso,
            }).catch(() => null);
            if (locCalc) {
                valorParaCalculo = locCalc.base_tributavel_ibscbs > 0 ? locCalc.base_tributavel_ibscbs : valor;
                if (locResumoEl) {
                    locResumoEl.style.display = 'block';
                    locResumoEl.textContent = `Locação ${locCalc.tipo_locacao} · Vencimento: ${locCalc.data_vencimento_br} · Redutor Social: ${fmtBRL(locCalc.redutor_social_aplicado)} · Base IBS/CBS: ${fmtBRL(locCalc.base_tributavel_ibscbs)} (Redução 70% — cClassTrib 200027)`;
                }
            }
        }
        const [calc, valid] = await Promise.all([
            api('/tax/calculate', 'POST', {
                valor_servicos: valorParaCalculo,
                regime_prestador: regimePrestador,
                cClassTrib,
                cIndOp,
                cTribNac,
                cNBS,
                data_competencia: compIso,
                aliquota_iss: aliqIss,
                iss_retido: issRetido,
                reter_federais: reterFed,
            }),
            api('/tax/validate-ibscbs', 'POST', {
                cClassTrib,
                cIndOp,
                cTribNac,
                cNBS,
                data_competencia: compIso,
                temImovel: Boolean(getImovelPayloadFromForm()),
            }).catch(() => null),
        ]);

        const alertBox = document.getElementById('em-tax-compat-alert');
        if (alertBox && valid) {
            const errs = valid.erros || [];
            const avisos = valid.avisos || [];
            if (errs.length > 0) {
                alertBox.style.display = 'block';
                alertBox.style.background = 'var(--red-bg)';
                alertBox.style.borderColor = 'var(--red)';
                alertBox.style.color = 'var(--red-text, var(--red))';
                alertBox.innerHTML = errs.map(e => `<strong>[${escapeHtml(e.codigo)}]</strong> ${escapeHtml(e.mensagem)}`).join('<br>');
            } else if (avisos.length > 0) {
                alertBox.style.display = 'block';
                alertBox.style.background = 'rgba(245, 158, 11, 0.12)';
                alertBox.style.borderColor = 'var(--amber)';
                alertBox.style.color = 'var(--amber-text, var(--amber))';
                alertBox.innerHTML = avisos.map(a => `<strong>[${escapeHtml(a.codigo)}]</strong> ${escapeHtml(a.mensagem)}`).join('<br>');
            } else {
                alertBox.style.display = 'none';
                alertBox.innerHTML = '';
            }
        }

        document.getElementById('prev-valor-bruto').innerText = fmtBRL(calc.valor_servicos);
        document.getElementById('prev-aliq-iss').innerText = isMei ? '0' : (calc.iss?.aliquota ?? aliqIss);
        document.getElementById('prev-valor-iss').innerText = fmtBRL(calc.iss?.valor || 0);
        document.getElementById('prev-ret-fed').innerText = fmtBRL(calc.retencoes_federais?.total_retencoes_federais ?? calc.retencoes_federais?.total ?? 0);
        document.getElementById('prev-vbc-ibscbs').innerText = fmtBRL(calc.reforma_tributaria?.vBC || 0);
        document.getElementById('prev-valor-ibs').innerText = fmtBRL(calc.reforma_tributaria?.valor_ibs || 0);
        document.getElementById('prev-valor-cbs').innerText = fmtBRL(calc.reforma_tributaria?.valor_cbs || 0);
        document.getElementById('prev-valor-liquido').innerText = fmtBRL(calc.valor_liquido || valor);
    } catch (e) {
        console.warn('Erro ao recalcular prévia tributária:', e);
    }
}

function buildEmissionRequestPayload(transmitir = true) {
    const clientId = state.getGlobalClientId();
    const client = getSelectedClient();
    const isMei = getSelectedClientRegime() === 'mei';
    const portalMode = isSelectedClientPortalMode();
    const ambiente = document.getElementById('em-ambiente')?.value || (portalMode ? 'producao' : (client?.ambiente_padrao || 'homologacao'));
    const nbsVal = (document.getElementById('em-cnbs-select')?.value || document.getElementById('em-cnbs')?.value || '115021000').replace(/\D/g, '');
    const tomadorDoc = (document.getElementById('em-tomador-doc')?.value || '').toUpperCase().replace(/[^0-9A-Z]/g, '');
    const tomadorNome = (document.getElementById('em-tomador-nome')?.value || '').trim();
    const tomadorEmail = (document.getElementById('em-tomador-email')?.value || '').trim();
    const tomadorCep = (document.getElementById('em-tomador-cep')?.value || '').replace(/\D/g, '');
    const tomadorLogradouro = (document.getElementById('em-tomador-logradouro')?.value || '').trim();
    const tomadorNumero = (document.getElementById('em-tomador-numero')?.value || '').trim();
    const tomadorBairro = (document.getElementById('em-tomador-bairro')?.value || '').trim();
    const tomadorComplemento = (document.getElementById('em-tomador-complemento')?.value || '').trim();
    const tomadorIbge = (document.getElementById('em-tomador-ibge')?.value || '').replace(/\D/g, '');
    const prestadorIbge = String(client?.codigo_municipio || '3201308').replace(/\D/g, '') || '3201308';

    const tomadorPayload = tomadorDoc || tomadorNome
        ? {
            documento: tomadorDoc,
            razao_social: tomadorNome || undefined,
            email: tomadorEmail || undefined,
            endereco: {
                codigo_municipio: tomadorIbge || prestadorIbge,
                cep: tomadorCep || undefined,
                logradouro: tomadorLogradouro || undefined,
                numero: tomadorNumero || undefined,
                bairro: tomadorBairro || undefined,
                complemento: tomadorComplemento || undefined,
            },
        }
        : {};

    return {
        client_id: clientId ? parseInt(clientId, 10) : null,
        ambiente,
        serie_dps: document.getElementById('em-serie')?.value || '900',
        transmitir,
        enviar_email: document.getElementById('em-enviar-email')?.checked || false,
        email_destinatario: tomadorEmail || null,
        prestador: {},
        tomador: tomadorPayload,
        servico: {
            codigo_municipio_prestacao: prestadorIbge,
            cTribNac: document.getElementById('em-ctribnac')?.value || '010101',
            cNBS: nbsVal,
            cClassTrib: document.getElementById('em-cclasstrib')?.value || '000001',
            indop: document.getElementById('em-cindop')?.value || '100301',
            descricao: (document.getElementById('em-descricao')?.value || '').trim(),
            valor: parseFloat(document.getElementById('em-valor')?.value || '0') || 0,
            aliquota_iss: isMei ? 0 : parseFloat(document.getElementById('em-aliq-iss')?.value || '2'),
            iss_retido: isMei ? false : (document.getElementById('em-iss-retido')?.checked || false),
            reter_federais: isMei ? false : (document.getElementById('em-reter-federais')?.checked || false),
            ...(getImovelPayloadFromForm() ? { imovel: getImovelPayloadFromForm(), temImovel: true } : {}),
        },
    };
}

export async function previewDpsXmlModal() {
    try {
        const payload = buildEmissionRequestPayload(false);
        const res = await api('/adn/dps/preview', 'POST', payload);
        const box = document.getElementById('em-xml-preview-box');
        const badge = document.getElementById('em-xsd-badge');
        if (badge) {
            const ok = res.validacao_xsd?.valido;
            badge.innerText = ok ? 'XSD v1.01 VÁLIDO ✓' : 'ERRO XSD';
            badge.style.color = ok ? 'var(--green)' : 'var(--red)';
        }
        if (box) {
            box.style.display = 'block';
            box.textContent = res.xml_dps || '';
        }
    } catch (e) {
        await uiAlert({ title: 'Erro ao gerar preview do XML DPS', message: e.message, variant: 'error' });
    }
}

function generateIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID();
    }
    return `idem-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

function readOfflineLocalDrafts() {
    try {
        const raw = localStorage.getItem(OFFLINE_DRAFTS_STORAGE_KEY);
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return [];
    }
}

function writeOfflineLocalDrafts(list) {
    try {
        localStorage.setItem(OFFLINE_DRAFTS_STORAGE_KEY, JSON.stringify(list || []));
    } catch {
        // Ignora indisponibilidade de localStorage
    }
}

function saveOfflineLocalFallbackDraft(payload) {
    const list = readOfflineLocalDrafts();
    const idem = payload.idempotency_key || generateIdempotencyKey();
    const entry = {
        idempotency_key: idem,
        saved_at: new Date().toISOString(),
        payload: { ...payload, idempotency_key: idem },
    };
    const idx = list.findIndex(item => item.idempotency_key === idem);
    if (idx >= 0) list[idx] = entry;
    else list.unshift(entry);
    writeOfflineLocalDrafts(list.slice(0, 30));
    return entry;
}

async function syncOfflineLocalDraftsIfOnline() {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return 0;
    const list = readOfflineLocalDrafts();
    if (!list.length) return 0;
    const remaining = [];
    let synced = 0;
    for (const entry of list) {
        try {
            if (!entry?.payload?.client_id) continue;
            await api('/emission-queue/drafts', 'POST', entry.payload);
            synced += 1;
        } catch {
            remaining.push(entry);
        }
    }
    writeOfflineLocalDrafts(remaining);
    if (synced > 0) {
        completeTaskToast(
            'Rascunhos sincronizados',
            `${synced} rascunho(s) salvo(s) offline enviado(s) para Rascunhos & Fila.`,
            4000
        );
    }
    return synced;
}

function bindEmissionQueueNetworkListeners() {
    if (eqNetworkListenersBound) return;
    eqNetworkListenersBound = true;
    window.addEventListener('online', async () => {
        renderEmissionContextBanner();
        await syncOfflineLocalDraftsIfOnline();
        await loadFilaContingencia();
    });
    window.addEventListener('offline', () => {
        renderEmissionContextBanner();
    });
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && document.getElementById('page-emission')) {
            updateCountdownDisplays();
            loadFilaContingencia();
        }
    });
}

function formatCountdownMs(ms) {
    if (!Number.isFinite(ms) || ms <= 0) return '00:00';
    const totalSec = Math.ceil(ms / 1000);
    const min = Math.floor(totalSec / 60);
    const sec = totalSec % 60;
    return `${String(min).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}

function startQueueCountdownLoop() {
    if (eqCountdownInterval) return;
    eqCountdownInterval = window.setInterval(() => {
        if (!document.getElementById('page-emission')) {
            window.clearInterval(eqCountdownInterval);
            eqCountdownInterval = null;
            return;
        }
        updateCountdownDisplays();
    }, 1000);
}

function updateCountdownDisplays() {
    const now = Date.now();
    document.querySelectorAll('[data-next-retry-iso]').forEach(el => {
        const iso = el.getAttribute('data-next-retry-iso');
        if (!iso) return;
        const target = Date.parse(iso);
        if (!Number.isFinite(target)) return;
        const diff = target - now;
        el.textContent = diff > 0 ? formatCountdownMs(diff) : 'em breve';
    });
}

function renderEmissionContextBanner() {
    const banner = document.getElementById('em-queue-context-banner');
    if (!banner) return;
    const isOffline = typeof navigator !== 'undefined' && navigator.onLine === false;
    const pendingCount = Number(eqStatsCache.pending_retry || 0);
    const offlineLocalCount = readOfflineLocalDrafts().length;

    if (isOffline) {
        banner.style.display = 'flex';
        banner.className = 'emission-context-banner is-amber';
        banner.innerHTML = `
            <div class="emission-context-banner__text">
                <strong>Conexão offline</strong> — Você pode continuar preenchendo ou salvar como rascunho; ao voltar a internet, sincronizamos automaticamente.${offlineLocalCount ? ` (${offlineLocalCount} salvo(s) localmente)` : ''}
            </div>
            <div class="emission-context-banner__actions">
                <button type="button" class="btn btn-secondary btn-sm" onclick="App.switchEmissionTab('fila')">Ver Fila</button>
            </div>
        `;
        return;
    }

    if (activeDraftQueueId) {
        banner.style.display = 'flex';
        banner.className = 'emission-context-banner is-accent';
        banner.innerHTML = `
            <div class="emission-context-banner__text">
                <strong>Editando rascunho #${Number(activeDraftQueueId)}</strong> — Clique em "Emitir NFS-e Agora" para transmitir ou "Salvar Rascunho" para atualizar.
            </div>
            <div class="emission-context-banner__actions">
                <button type="button" class="btn btn-secondary btn-sm" onclick="App.discardActiveDraftEdit()">Descartar edição</button>
            </div>
        `;
        return;
    }

    if (pendingCount > 0) {
        banner.style.display = 'flex';
        banner.className = 'emission-context-banner is-amber';
        banner.innerHTML = `
            <div class="emission-context-banner__text">
                <strong>${pendingCount} nota(s) aguardando reenvio automático</strong> na fila após instabilidade de rede/SEFIN.
            </div>
            <div class="emission-context-banner__actions">
                <button type="button" class="btn btn-secondary btn-sm" onclick="App.retryAllEmissionQueue()">Reenviar agora</button>
                <button type="button" class="btn btn-secondary btn-sm" onclick="App.switchEmissionTab('fila')">Ver Fila (${pendingCount})</button>
            </div>
        `;
        return;
    }

    banner.style.display = 'none';
    banner.innerHTML = '';
}

function renderNetworkRetryBanner(info) {
    const box = document.getElementById('em-network-retry-banner');
    if (!box) return;
    lastNetworkQueuedInfo = info || null;
    if (!info) {
        box.style.display = 'none';
        box.innerHTML = '';
        return;
    }
    const isOffline = typeof navigator !== 'undefined' && navigator.onLine === false;
    const title = isOffline
        ? 'Sem conexão com a internet — nota salva na fila'
        : 'Instabilidade na SEFIN/ADN — nota salva para reenvio automático';
    const attemptText = info.attempt_count
        ? ` (tentativa ${Number(info.attempt_count)} de ${Number(info.max_attempts || 10)})`
        : '';
    const countdownHtml = info.next_retry_at
        ? `Próxima tentativa automática em <span class="eq-countdown" data-next-retry-iso="${escapeAttr(info.next_retry_at)}">${formatCountdownMs(Date.parse(info.next_retry_at) - Date.now())}</span>${attemptText}. Seus dados estão seguros.`
        : 'Seus dados foram preservados com segurança na fila.';
    const safeQueueId = Number(info.queue_id || 0);
    box.style.display = 'block';
    box.innerHTML = `
        <div class="emission-network-alert__title">${escapeHtml(title)}</div>
        <div>${countdownHtml}</div>
        ${info.ultimo_erro_envio ? `<div class="eq-meta-sub">${escapeHtml(info.ultimo_erro_envio)}</div>` : ''}
        <div class="emission-network-alert__actions">
            ${safeQueueId ? `<button type="button" class="btn btn-primary btn-sm" onclick="App.retryEmissionQueueItem(${safeQueueId})">Reenviar agora</button>` : ''}
            <button type="button" class="btn btn-secondary btn-sm" onclick="App.switchEmissionTab('fila')">Editar / Ver fila</button>
        </div>
    `;
    if (info.next_retry_at) startQueueCountdownLoop();
}

export function discardActiveDraftEdit() {
    activeDraftQueueId = null;
    activeDraftIdempotencyKey = null;
    const hint = document.getElementById('em-draft-saved-hint');
    if (hint) {
        hint.style.display = 'none';
        hint.innerHTML = '';
    }
    renderEmissionContextBanner();
}

export async function saveEmissionDraft() {
    const clientId = state.getGlobalClientId();
    if (!clientId) {
        await uiAlert({
            title: 'Empresa não selecionada',
            message: 'Selecione a empresa Prestadora no seletor do topo da página antes de salvar o rascunho.',
            variant: 'warning',
        });
        return;
    }
    const transmitir = document.getElementById('em-transmitir')?.checked ?? true;
    const payload = buildEmissionRequestPayload(transmitir);
    if (!activeDraftIdempotencyKey) activeDraftIdempotencyKey = generateIdempotencyKey();
    payload.idempotency_key = activeDraftIdempotencyKey;

    try {
        let saved;
        if (activeDraftQueueId) {
            saved = await api(`/emission-queue/${activeDraftQueueId}`, 'PUT', payload);
        } else {
            saved = await api('/emission-queue/drafts', 'POST', payload);
            activeDraftQueueId = saved.id;
        }
        const nowStr = new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
        const hint = document.getElementById('em-draft-saved-hint');
        if (hint) {
            hint.style.display = 'flex';
            hint.innerHTML = `
                <span>Rascunho #${Number(saved.id)} salvo às ${nowStr}</span>
                <button type="button" onclick="App.switchEmissionTab('fila')">Ir para Rascunhos &amp; Fila</button>
            `;
        }
        completeTaskToast('Rascunho salvo', `Rascunho #${saved.id} salvo sem limpar o formulário.`, 3500);
        renderEmissionContextBanner();
        await loadFilaContingencia();
    } catch (e) {
        const isNetErr = (typeof navigator !== 'undefined' && navigator.onLine === false) || e instanceof TypeError || /failed to fetch|network/i.test(String(e?.message || ''));
        if (isNetErr) {
            saveOfflineLocalFallbackDraft(payload);
            completeTaskToast('Rascunho salvo localmente', 'Sem conexão agora — sincronizaremos assim que a internet voltar.', 4500);
            renderEmissionContextBanner();
            return;
        }
        await uiAlert({ title: 'Erro ao salvar rascunho', message: e.message, variant: 'error' });
    }
}

export async function submitEmitirDps() {
    const clientId = state.getGlobalClientId();
    if (!clientId) {
        await uiAlert({ title: 'Empresa não selecionada', message: 'Selecione a empresa Prestadora no seletor do topo da página antes de emitir.', variant: 'warning' });
        return;
    }
    const transmitir = document.getElementById('em-transmitir')?.checked ?? true;
    const viaPortalMode = isSelectedClientPortalMode();
    if (!activeDraftIdempotencyKey) activeDraftIdempotencyKey = generateIdempotencyKey();
    const payload = buildEmissionRequestPayload(transmitir);
    payload.queue_on_network_error = true;
    payload.idempotency_key = activeDraftIdempotencyKey;
    if (activeDraftQueueId) payload.queue_id = activeDraftQueueId;

    renderNetworkRetryBanner(null);

    try {
        showTaskToast(
            'Emitindo NFS-e',
            viaPortalMode
                ? 'Transmitindo nota completa pelo Portal Nacional (usuário e senha)...'
                : 'Assinando DPS v1.01, validando XSD e transmitindo ao ADN...',
            { autoProgress: true }
        );
        const res = await api('/adn/dps/emitir', 'POST', payload);
        await loadFilaContingencia();

        if (res.queued) {
            activeDraftQueueId = res.queue_id || activeDraftQueueId;
            failTaskToast('Salva para reenvio automático', 'Instabilidade detectada — nota protegida na fila.');
            renderNetworkRetryBanner(res);
            renderEmissionContextBanner();
            return;
        }

        if (res.status_nota === 'gerada') {
            completeTaskToast('NFS-e Autorizada!', 'Emissão concluída com sucesso.', 4500);
            discardActiveDraftEdit();
            const viaPortal = res.canal_emissao === 'portal_nacional';
            await uiAlert({
                title: 'NFS-e Autorizada!',
                message: viaPortal
                    ? 'NFS-e emitida com sucesso pelo Portal Nacional (usuário e senha, sem certificado A1).'
                    : 'Nota Fiscal de Serviço eletrônica autorizada com sucesso no ADN.',
                infoBadge: `Chave: ${res.chave_acesso}`,
                infoMono: true,
                variant: 'success',
            });
        } else if (res.status_nota === 'rejeitada') {
            const errMsg = res.ultimo_erro_envio || 'A emissão foi rejeitada. Revise os dados e tente novamente.';
            failTaskToast('NFS-e Rejeitada', errMsg);
            await uiAlert({
                title: 'NFS-e não emitida',
                message: errMsg,
                variant: 'error',
            });
        } else if (res.status_nota === 'fila_contingencia') {
            failTaskToast('Enviada para contingência', res.ultimo_erro_envio || 'Nota salva na fila para reenvio.');
            renderNetworkRetryBanner(res);
        } else {
            completeTaskToast('DPS Validada Offline', 'DPS gerada e validada contra o XSD v1.01.', 4500);
            await uiAlert({
                title: 'DPS Validada Offline',
                message: 'DPS gerada e validada contra o XSD v1.01 com sucesso.',
                infoBadge: `ID DPS: ${res.id_dps}`,
                infoMono: true,
                variant: 'success',
            });
        }
    } catch (e) {
        const isNetErr = (typeof navigator !== 'undefined' && navigator.onLine === false) || e instanceof TypeError || /failed to fetch|network/i.test(String(e?.message || ''));
        if (isNetErr) {
            saveOfflineLocalFallbackDraft(payload);
            failTaskToast('Sem conexão — rascunho protegido', 'Dados salvos localmente; reenvie quando a internet voltar.');
            renderNetworkRetryBanner({
                queue_id: 0,
                ultimo_erro_envio: 'Não foi possível alcançar o servidor no momento. O rascunho foi salvo localmente neste dispositivo.',
            });
            renderEmissionContextBanner();
            return;
        }
        failTaskToast('Erro na Emissão', e.message);
        await uiAlert({ title: 'Erro na emissão da DPS', message: e.message, variant: 'error' });
    }
}

const EQ_STATUS_META = {
    draft: { label: 'Rascunho', cls: 'queue-status--draft' },
    pending_retry: { label: 'Aguardando reenvio', cls: 'queue-status--pending_retry' },
    processing: { label: 'Enviando...', cls: 'queue-status--processing' },
    failed_permanent: { label: 'Falha definitiva', cls: 'queue-status--failed_permanent' },
    sent: { label: 'Emitida', cls: 'queue-status--sent' },
};

function renderEmissionQueueTable() {
    const tbody = document.getElementById('eq-table-body');
    if (!tbody) return;
    const filtered = eqFilterStatus === 'all'
        ? eqItemsCache
        : eqItemsCache.filter(it => it.status === eqFilterStatus);

    const retryAllBtn = document.getElementById('btn-eq-retry-all');
    const pendingCount = Number(eqStatsCache.pending_retry || 0);
    if (retryAllBtn) {
        retryAllBtn.disabled = pendingCount === 0;
        retryAllBtn.textContent = pendingCount > 0 ? `Reenviar Todas Pendentes (${pendingCount})` : 'Reenviar Todas Pendentes';
    }

    const summaryEl = document.getElementById('eq-summary-text');
    if (summaryEl) {
        const parts = [];
        if (pendingCount) parts.push(`${pendingCount} aguardando reenvio`);
        if (eqStatsCache.draft) parts.push(`${eqStatsCache.draft} rascunho(s)`);
        if (eqStatsCache.failed_permanent) parts.push(`${eqStatsCache.failed_permanent} falha(s) definitiva(s)`);
        summaryEl.textContent = parts.length
            ? `${parts.join(' · ')} · Reenvio automático ativo em segundo plano.`
            : 'Nenhum rascunho ou nota pendente. Em caso de queda de internet, a nota aparece aqui automaticamente.';
    }

    if (filtered.length === 0) {
        tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; color:var(--text3); padding:24px;">Nenhum item encontrado para este filtro.</td></tr>`;
        return;
    }

    let hasCountdown = false;
    tbody.innerHTML = filtered.map(it => {
        const safeId = Number(it.id) || 0;
        const meta = EQ_STATUS_META[it.status] || { label: it.status || '-', cls: 'queue-status--draft' };
        const ambLabel = it.ambiente === 'producao' ? 'Prod' : 'Homolog';
        const chanLabel = it.channel === 'portal_mei' ? 'Portal MEI' : 'ADN v1.01';
        let diagHtml = '';
        if (it.status === 'pending_retry') {
            hasCountdown = true;
            const cd = it.next_retry_at
                ? `<span class="eq-countdown" data-next-retry-iso="${escapeAttr(it.next_retry_at)}">${formatCountdownMs(Date.parse(it.next_retry_at) - Date.now())}</span>`
                : 'em breve';
            diagHtml = `<div>Próxima tentativa em ${cd} · tent. ${Number(it.attempt_count || 0)}/${Number(it.max_attempts || 10)}</div>`;
            if (it.last_error) diagHtml += `<div class="eq-meta-sub">${escapeHtml(it.last_error)}</div>`;
        } else if (it.status === 'failed_permanent') {
            diagHtml = `<div style="color:var(--red-text); font-weight:600;">${escapeHtml(it.last_error || 'Falha definitiva — revise e retome no formulário.')}</div>`;
        } else if (it.status === 'sent') {
            diagHtml = it.chave_acesso
                ? `<div style="font-family:var(--mono); font-size:11.5px;">Chave: ${escapeHtml(it.chave_acesso)}</div>`
                : '<div>NFS-e autorizada com sucesso.</div>';
        } else if (it.status === 'processing') {
            diagHtml = '<div>Transmitindo ao ambiente nacional...</div>';
        } else {
            diagHtml = `<div class="eq-meta-sub">Rascunho pronto para retomar ou emitir.</div>`;
        }

        const canResume = it.status === 'draft' || it.status === 'pending_retry' || it.status === 'failed_permanent';
        const canRetry = it.status === 'draft' || it.status === 'pending_retry' || it.status === 'failed_permanent';
        const canDelete = it.status !== 'processing' && it.status !== 'sent';

        return `
            <tr>
              <td data-label="Tomador &amp; Serviço">
                <div style="font-weight:600;">${escapeHtml(it.tomador_nome || it.tomador_documento || 'Sem tomador informado')}</div>
                <div class="eq-meta-sub">${escapeHtml(it.descricao_resumo || 'Serviço sem descrição')} · <span class="badge" style="padding:1px 6px; font-size:10px;">${escapeHtml(chanLabel)}</span> <span class="badge" style="padding:1px 6px; font-size:10px;">${escapeHtml(ambLabel)}</span></div>
              </td>
              <td data-label="Valor" class="tbl-cell-chip--value" style="font-weight:600; font-variant-numeric:tabular-nums;">${fmtBRL(it.valor_servicos || 0)}</td>
              <td data-label="Status">
                <span class="queue-status ${meta.cls}"><span class="queue-status__dot"></span>${escapeHtml(meta.label)}</span>
              </td>
              <td data-label="Diagnóstico" class="tbl-cell--stack" style="font-size:12px;">${diagHtml}</td>
              <td data-label="Ações" class="tbl-cell--actions">
                <div class="table-actions-inline">
                  ${canResume ? `<button type="button" class="btn btn-secondary btn-sm" onclick="App.resumeEmissionQueueItem(${safeId})">Retomar</button>` : ''}
                  ${canRetry ? `<button type="button" class="btn btn-primary btn-sm" onclick="App.retryEmissionQueueItem(${safeId})">Reenviar agora</button>` : ''}
                  ${canDelete ? `<button type="button" class="btn btn-secondary btn-sm btn-action-danger" onclick="App.deleteEmissionQueueItem(${safeId})" title="Excluir item da fila">Excluir</button>` : ''}
                </div>
              </td>
            </tr>
        `;
    }).join('');

    if (hasCountdown) startQueueCountdownLoop();
}

export function setEmissionQueueFilter(status) {
    eqFilterStatus = status || 'all';
    document.querySelectorAll('.queue-chip[data-eq-filter]').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-eq-filter') === eqFilterStatus);
    });
    renderEmissionQueueTable();
}

export async function resumeEmissionQueueItem(queueId) {
    try {
        const item = await api(`/emission-queue/${queueId}`);
        const p = item.payload || {};
        const tom = p.tomador || {};
        const end = tom.endereco || {};
        const srv = p.servico || {};

        const setVal = (id, val) => {
            const el = document.getElementById(id);
            if (el && val !== undefined && val !== null) el.value = String(val);
        };
        const setChk = (id, val) => {
            const el = document.getElementById(id);
            if (el && val !== undefined && val !== null) el.checked = Boolean(val);
        };

        setVal('em-tomador-doc', tom.documento ? formatCnpj(tom.documento) : '');
        setVal('em-tomador-nome', tom.razao_social || tom.nome || '');
        setVal('em-tomador-email', tom.email || p.email_destinatario || '');
        setVal('em-tomador-cep', end.cep ? formatCep(end.cep) : '');
        setVal('em-tomador-logradouro', end.logradouro || '');
        setVal('em-tomador-numero', end.numero || '');
        setVal('em-tomador-bairro', end.bairro || '');
        setVal('em-tomador-complemento', end.complemento || '');
        setVal('em-tomador-ibge', end.codigo_municipio || '3201308');

        if (end.logradouro || end.cep || end.bairro) {
            const extraDet = document.getElementById('em-tomador-extra-details');
            if (extraDet) extraDet.open = true;
        }

        if (srv.cTribNac) {
            setVal('em-ctribnac', srv.cTribNac);
            await onChangeCTribNac(srv.cTribNac);
        }
        if (srv.cNBS) setVal('em-cnbs', srv.cNBS);
        if (srv.cClassTrib) setVal('em-cclasstrib', srv.cClassTrib);
        if (srv.indop) setVal('em-cindop', srv.indop);
        setVal('em-descricao', srv.descricao || '');
        setVal('em-valor', srv.valor ?? srv.valor_servicos ?? '');
        setVal('em-aliq-iss', srv.aliquota_iss ?? '2');
        setChk('em-iss-retido', srv.iss_retido);
        setChk('em-reter-federais', srv.reter_federais);
        setVal('em-ambiente', p.ambiente || item.ambiente || 'homologacao');
        setVal('em-serie', p.serie_dps || item.serie_dps || '900');
        setChk('em-transmitir', p.transmitir !== false);
        setChk('em-enviar-email', p.enviar_email);

        if (srv.imovel) {
            const refDet = document.getElementById('em-reforma-details');
            if (refDet) refDet.open = true;
        }

        activeDraftQueueId = item.id;
        activeDraftIdempotencyKey = item.idempotency_key || generateIdempotencyKey();
        enhanceSelects(document.getElementById('page-emission'));
        recalculateEmissionPreview();
        renderEmissionContextBanner();
        switchEmissionTab('emitir');
        window.scrollTo({ top: 0, behavior: 'smooth' });
        completeTaskToast('Rascunho retomado', `Dados do item #${item.id} carregados no formulário.`, 3000);
    } catch (e) {
        await uiAlert({ title: 'Erro ao retomar rascunho', message: e.message, variant: 'error' });
    }
}

export async function retryEmissionQueueItem(queueId) {
    try {
        showTaskToast('Reenviando Nota', `Transmitindo item #${queueId}...`, { autoProgress: true });
        const res = await api(`/emission-queue/${queueId}/retry`, 'POST');
        await loadFilaContingencia();
        if (res.sucesso) {
            if (activeDraftQueueId === queueId) discardActiveDraftEdit();
            renderNetworkRetryBanner(null);
            completeTaskToast('NFS-e Autorizada!', res.reconciled ? 'Nota já estava autorizada na Sefin e foi sincronizada.' : 'Nota transmitida e autorizada com sucesso!', 4500);
        } else {
            const st = res.item?.status;
            const errMsg = res.item?.last_error || 'Falha ao retransmitir nota.';
            if (st === 'pending_retry') {
                failTaskToast('Reenvio reagendado', 'Nova tentativa automática agendada.');
                renderNetworkRetryBanner({
                    queue_id: res.item.id,
                    next_retry_at: res.item.next_retry_at,
                    attempt_count: res.item.attempt_count,
                    max_attempts: res.item.max_attempts,
                    ultimo_erro_envio: errMsg,
                });
            } else {
                failTaskToast('Falha definitiva', errMsg);
                await uiAlert({ title: 'Não foi possível transmitir', message: errMsg, variant: 'error' });
            }
        }
    } catch (e) {
        failTaskToast('Erro ao reenviar', e.message);
        await uiAlert({ title: 'Erro ao reenviar item', message: e.message, variant: 'error' });
    }
}

export async function retryAllEmissionQueue() {
    const clientId = state.getGlobalClientId();
    const qs = clientId ? `?client_id=${clientId}` : '';
    try {
        showTaskToast('Reenviando Pendências', 'Transmitindo notas pendentes na fila...', { autoProgress: true });
        const res = await api(`/emission-queue/retry-all${qs}`, 'POST');
        await loadFilaContingencia();
        completeTaskToast(
            'Reenvio Concluído',
            `${res.autorizadas} autorizada(s), ${res.falhas} ainda pendente(s)/com falha.`,
            4500
        );
    } catch (e) {
        failTaskToast('Erro ao reenviar fila', e.message);
        await uiAlert({ title: 'Erro ao reenviar pendentes', message: e.message, variant: 'error' });
    }
}

export async function deleteEmissionQueueItem(queueId) {
    const confirmed = await uiConfirm({
        title: 'Excluir Item da Fila',
        message: 'Remover este rascunho/item pendente permanentemente?',
        confirmText: 'Sim, Excluir',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    try {
        await api(`/emission-queue/${queueId}`, 'DELETE');
        if (activeDraftQueueId === queueId) discardActiveDraftEdit();
        if (lastNetworkQueuedInfo?.queue_id === queueId) renderNetworkRetryBanner(null);
        await loadFilaContingencia();
        completeTaskToast('Item removido', 'Rascunho/item removido da fila.', 3000);
    } catch (e) {
        await uiAlert({ title: 'Erro ao excluir item', message: e.message, variant: 'error' });
    }
}

export async function loadFilaContingencia() {
    const clientId = state.getGlobalClientId();
    const qs = clientId ? `?client_id=${clientId}` : '';
    try {
        const [eqListRes, eqStatsRes, legacyItems] = await Promise.all([
            api(`/emission-queue${qs}`),
            api(`/emission-queue/stats${qs}`),
            api(`/adn/fila${qs}`).catch(() => []),
        ]);
        eqItemsCache = Array.isArray(eqListRes?.items) ? eqListRes.items : [];
        eqStatsCache = eqStatsRes || { draft: 0, pending_retry: 0, processing: 0, failed_permanent: 0, sent: 0, active_total: 0 };

        const legacyArr = Array.isArray(legacyItems) ? legacyItems : [];
        const totalBadge = Number(eqStatsCache.active_total || 0) + legacyArr.length;
        const badge = document.getElementById('fila-badge');
        if (badge) {
            badge.innerText = String(totalBadge);
            badge.classList.toggle('is-amber-tonal', Number(eqStatsCache.pending_retry || 0) > 0 || legacyArr.length > 0);
        }

        renderEmissionQueueTable();
        renderEmissionContextBanner();

        const legacyCard = document.getElementById('legacy-fila-card');
        if (legacyCard) legacyCard.style.display = legacyArr.length > 0 ? 'block' : 'none';

        const tbody = document.getElementById('fila-table-body');
        if (!tbody) return;

        if (legacyArr.length === 0) {
            tbody.innerHTML = '';
            return;
        }

        tbody.innerHTML = legacyArr.map(i => {
            const safeStatusClass = String(i.status || '').replace(/[^a-zA-Z0-9_-]/g, '');
            const safeId = Number(i.id) || 0;
            return `
            <tr>
              <td data-label="ID / DPS" style="font-family:var(--mono); font-size:12px;">#${escapeHtml(i.numero)} (${escapeHtml(i.id_dps || i.chave)})</td>
              <td data-label="Tomador">${escapeHtml(i.tomador_nome || i.tomador_documento || '-')}</td>
              <td data-label="Valor" class="tbl-cell-chip--value" style="font-weight:600;">${fmtBRL(i.valor)}</td>
              <td data-label="Status"><span class="status-badge status-${safeStatusClass}">${escapeHtml(i.status)}</span></td>
              <td data-label="Diagnóstico" class="tbl-cell--stack" style="font-size:11.5px; color:var(--text3);">${Number(i.tentativas_envio || 0)} tent. — ${escapeHtml(i.ultimo_erro_envio || 'Pronta para envio')}</td>
              <td data-label="Ações" class="tbl-cell--actions">
                <div class="table-actions-inline">
                  <button type="button" class="btn btn-secondary btn-sm" onclick="App.reenviarFilaContingencia([${safeId}])">Transmitir Agora</button>
                  <button type="button" class="btn btn-secondary btn-sm btn-action-danger" onclick="App.cancelarItemFila(${safeId})" title="Cancelar e remover da fila">Cancelar</button>
                </div>
              </td>
            </tr>
        `;
        }).join('');
    } catch (e) {
        console.warn('Erro ao carregar fila de contingência:', e);
    }
}

export async function reenviarFilaContingencia(invoiceIds = null) {
    const clientId = state.getGlobalClientId();
    try {
        showTaskToast('Reenviando Fila', 'Transmitindo DPS pendentes ao ADN Nacional...', { autoProgress: true });
        const res = await api('/adn/fila/reenviar', 'POST', {
            client_id: clientId ? parseInt(clientId, 10) : null,
            invoice_ids: invoiceIds,
        });
        completeTaskToast('Fila Reenviada', `${res.autorizadas} autorizada(s), ${res.falhas} pendente(s).`, 4500);
        await loadFilaContingencia();
    } catch (e) {
        failTaskToast('Erro ao Reenviar Fila', e.message);
        await uiAlert({ title: 'Erro ao reenviar fila', message: e.message, variant: 'error' });
    }
}

export async function cancelarItemFila(invoiceId) {
    const confirmed = await uiConfirm({
        title: 'Cancelar Item da Fila',
        message: 'Cancelar esta DPS pendente e removê-la da fila de contingência?',
        confirmText: 'Sim, Cancelar DPS',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    try {
        await api(`/adn/fila/${invoiceId}`, 'DELETE');
        await loadFilaContingencia();
        await loadBatchImports();
        completeTaskToast('Item Removido', 'DPS pendente cancelada da fila.', 3000);
    } catch (e) {
        await uiAlert({ title: 'Erro ao cancelar item da fila', message: e.message, variant: 'error' });
    }
}

function getDistinctCustomerGroups() {
    const counts = new Map();
    let semGrupo = 0;
    for (const c of savedCustomers) {
        const g = (c.grupo || '').trim();
        if (g) {
            counts.set(g, (counts.get(g) || 0) + 1);
        } else {
            semGrupo += 1;
        }
    }
    const groups = Array.from(counts.entries())
        .sort((a, b) => a[0].localeCompare(b[0], 'pt-BR'))
        .map(([grupo, total]) => ({ grupo, total }));
    return { groups, semGrupo };
}

function syncCustomerGroupControls() {
    const { groups, semGrupo } = getDistinctCustomerGroups();
    const datalist = document.getElementById('em-customer-groups-list');
    if (datalist) {
        datalist.innerHTML = groups.map(g => `<option value="${escapeAttr(g.grupo)}"></option>`).join('');
    }
    for (const selId of ['cust-group-filter', 'lote-group-filter']) {
        const sel = document.getElementById(selId);
        if (!sel) continue;
        const prev = sel.value;
        let html = `<option value="">Todos os Grupos (${savedCustomers.length})</option>`;
        html += groups.map(g => `<option value="${escapeAttr(g.grupo)}">${escapeAttr(g.grupo)} (${g.total})</option>`).join('');
        if (semGrupo > 0) {
            html += `<option value="__SEM_GRUPO__">Sem grupo (${semGrupo})</option>`;
        }
        sel.innerHTML = html;
        if (prev && Array.from(sel.options).some(o => o.value === prev)) {
            sel.value = prev;
        }
    }
}

export function renderSavedRegistriesTables() {
    const custMaster = document.getElementById('cust-check-all');
    if (custMaster) custMaster.checked = false;
    const custTbody = document.getElementById('saved-customers-tbody');
    if (custTbody) {
        const q = (document.getElementById('cust-search-input')?.value || '').trim().toLowerCase();
        const grpFilter = (document.getElementById('cust-group-filter')?.value || '').trim();
        const filtered = savedCustomers.filter(c => {
            const g = (c.grupo || '').trim();
            if (grpFilter === '__SEM_GRUPO__' && g !== '') return false;
            if (grpFilter && grpFilter !== '__SEM_GRUPO__' && g.toLowerCase() !== grpFilter.toLowerCase()) return false;
            if (q) {
                const hay = `${c.documento || ''} ${c.razao_social || ''} ${g} ${c.email || ''}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });

        custTbody.innerHTML = filtered.length === 0
            ? `<tr><td colspan="6" style="text-align:center; color:var(--text3); padding:16px;">Nenhum tomador encontrado para os filtros aplicados.</td></tr>`
            : filtered.map(c => {
                const grpBadge = c.grupo
                    ? `<span class="badge badge-info" style="font-size:11px;">${escapeAttr(c.grupo)}</span>`
                    : `<span style="color:var(--text3); font-size:11.5px;">—</span>`;
                return `
                <tr>
                  <td><input type="checkbox" class="saved-cust-check" value="${c.id}" onchange="App.updateSavedSelectionCounts()"></td>
                  <td style="font-family:var(--mono); font-size:12px;">${escapeAttr(c.documento || '-')}</td>
                  <td style="font-weight:500;">${escapeAttr(c.razao_social || '-')}</td>
                  <td>${grpBadge}</td>
                  <td>${escapeAttr(c.codigo_municipio || '-')}</td>
                  <td>
                    <button type="button" class="btn btn-secondary btn-sm btn-action-danger" onclick="App.deleteSavedCustomer(${c.id})" title="Excluir tomador">Excluir</button>
                  </td>
                </tr>`;
            }).join('');
    }

    const srvMaster = document.getElementById('srv-check-all');
    if (srvMaster) srvMaster.checked = false;
    const srvTbody = document.getElementById('saved-services-tbody');
    if (srvTbody) {
        srvTbody.innerHTML = savedServices.length === 0
            ? `<tr><td colspan="5" style="text-align:center; color:var(--text3); padding:16px;">Nenhum serviço recorrente cadastrado.</td></tr>`
            : savedServices.map(s => `
                <tr>
                  <td><input type="checkbox" class="saved-srv-check" value="${s.id}" onchange="App.updateSavedSelectionCounts()"></td>
                  <td style="font-weight:500;">${s.titulo || s.descricao || '-'}</td>
                  <td style="font-family:var(--mono); font-size:12px;">${s.c_trib_nac} / ${s.c_class_trib}</td>
                  <td style="font-weight:600;">${fmtBRL(s.valor_unitario)}</td>
                  <td>
                    <button type="button" class="btn btn-secondary btn-sm btn-action-danger" onclick="App.deleteSavedService(${s.id})" title="Excluir serviço">Excluir</button>
                  </td>
                </tr>
            `).join('');
    }
    updateSavedSelectionCounts();
}

export function updateSavedSelectionCounts() {
    const custChecked = document.querySelectorAll('.saved-cust-check:checked').length;
    const custCount = document.getElementById('cust-selected-count');
    const custBar = document.getElementById('cust-bulk-bar');
    if (custCount) {
        custCount.textContent = `${custChecked} selecionado(s)`;
    }
    if (custBar) {
        custBar.classList.toggle('is-visible', custChecked > 0);
    }

    const srvChecked = document.querySelectorAll('.saved-srv-check:checked').length;
    const srvCount = document.getElementById('srv-selected-count');
    const srvBar = document.getElementById('srv-bulk-bar');
    if (srvCount) {
        srvCount.textContent = `${srvChecked} selecionado(s)`;
    }
    if (srvBar) {
        srvBar.classList.toggle('is-visible', srvChecked > 0);
    }
}

export function toggleAllSavedCustomers(master) {
    const checked = Boolean(master?.checked);
    document.querySelectorAll('.saved-cust-check').forEach(cb => { cb.checked = checked; });
    updateSavedSelectionCounts();
}

export function toggleAllSavedServices(master) {
    const checked = Boolean(master?.checked);
    document.querySelectorAll('.saved-srv-check').forEach(cb => { cb.checked = checked; });
    updateSavedSelectionCounts();
}

export async function deleteSavedCustomer(id) {
    const confirmed = await uiConfirm({
        title: 'Remover Tomador',
        message: 'Remover este tomador recorrente do cadastro?',
        confirmText: 'Remover',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    await api(`/customers/${id}`, 'DELETE');
    await loadSavedCustomersAndServices();
}

export async function deleteSelectedSavedCustomers() {
    const ids = Array.from(document.querySelectorAll('.saved-cust-check:checked')).map(cb => parseInt(cb.value, 10));
    if (ids.length === 0) {
        await uiAlert({ title: 'Nenhum tomador selecionado', message: 'Selecione pelo menos um tomador para excluir.', variant: 'warning' });
        return;
    }
    const confirmed = await uiConfirm({
        title: 'Excluir Tomadores Selecionados',
        message: `Excluir os ${ids.length} tomador(es) selecionado(s)?`,
        confirmText: `Excluir ${ids.length}`,
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    await api('/customers/delete-batch', 'POST', { ids, delete_all: false });
    await loadSavedCustomersAndServices();
}

export async function deleteAllSavedCustomers() {
    if (savedCustomers.length === 0) {
        await uiAlert({ title: 'Lista vazia', message: 'Não há tomadores cadastrados para excluir.', variant: 'info' });
        return;
    }
    const confirmed = await uiConfirm({
        title: 'Excluir Todos os Tomadores',
        message: `Excluir TODOS os ${savedCustomers.length} tomador(es) listados?`,
        confirmText: 'Excluir Todos',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    const clientId = state.getGlobalClientId();
    await api('/customers/delete-batch', 'POST', {
        client_id: clientId ? parseInt(clientId, 10) : null,
        delete_all: true,
    });
    await loadSavedCustomersAndServices();
}

export async function deleteSavedService(id) {
    const confirmed = await uiConfirm({
        title: 'Remover Serviço',
        message: 'Remover este serviço recorrente do cadastro?',
        confirmText: 'Remover',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    await api(`/service-items/${id}`, 'DELETE');
    await loadSavedCustomersAndServices();
}

export async function deleteSelectedSavedServices() {
    const ids = Array.from(document.querySelectorAll('.saved-srv-check:checked')).map(cb => parseInt(cb.value, 10));
    if (ids.length === 0) {
        await uiAlert({ title: 'Nenhum serviço selecionado', message: 'Selecione pelo menos um serviço para excluir.', variant: 'warning' });
        return;
    }
    const confirmed = await uiConfirm({
        title: 'Excluir Serviços Selecionados',
        message: `Excluir os ${ids.length} serviço(s) selecionado(s)?`,
        confirmText: `Excluir ${ids.length}`,
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    await api('/service-items/delete-batch', 'POST', { ids, delete_all: false });
    await loadSavedCustomersAndServices();
}

export async function deleteAllSavedServices() {
    if (savedServices.length === 0) {
        await uiAlert({ title: 'Lista vazia', message: 'Não há serviços cadastrados para excluir.', variant: 'info' });
        return;
    }
    const confirmed = await uiConfirm({
        title: 'Excluir Todos os Serviços',
        message: `Excluir TODOS os ${savedServices.length} serviço(s) listado(s)?`,
        confirmText: 'Excluir Todos',
        variant: 'danger',
        icon: 'trash',
    });
    if (!confirmed) return;
    const clientId = state.getGlobalClientId();
    await api('/service-items/delete-batch', 'POST', {
        client_id: clientId ? parseInt(clientId, 10) : null,
        delete_all: true,
    });
    await loadSavedCustomersAndServices();
}

export function renderLoteTab() {
    const srvSel = document.getElementById('lote-service-select');
    if (srvSel) {
        const prev = srvSel.value;
        let html = `<option value="">-- Selecione um Serviço Cadastrado --</option>`;
        if (savedServices.length > 0) {
            html += savedServices.map(s => {
                const tit = s.titulo || s.descricao || 'Serviço Recorrente';
                const val = s.valor_unitario > 0 ? ` (${fmtBRL(s.valor_unitario)})` : '';
                return `<option value="${s.id}">${tit}${val}</option>`;
            }).join('');
        }
        srvSel.innerHTML = html;
        if (prev && savedServices.some(s => String(s.id) === String(prev))) {
            srvSel.value = prev;
        }
    }

    const compInput = document.getElementById('lote-competencia');
    if (compInput) {
        initDateField(compInput, { mode: 'iso' });
        if (!compInput.value) {
            setDateFieldValue(compInput, new Date().toISOString().slice(0, 10), false);
        }
    }

    const tbody = document.getElementById('lote-customers-tbody');
    if (!tbody) return;
    if (savedCustomers.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--text3); padding:16px;">Nenhum tomador cadastrado. Importe uma planilha na aba Cadastros Recorrentes.</td></tr>`;
        return;
    }

    tbody.innerHTML = savedCustomers.map(c => {
        const grpVal = (c.grupo || '').trim();
        const grpBadge = grpVal
            ? `<span class="badge badge-info" style="font-size:11px;">${escapeAttr(grpVal)}</span>`
            : `<span style="color:var(--text3); font-size:11.5px;">—</span>`;
        return `
        <tr data-customer-group="${escapeAttr(grpVal.toLowerCase())}">
          <td><input type="checkbox" class="lote-customer-check" value="${c.id}"></td>
          <td style="font-family:var(--mono); font-size:12px;">${escapeAttr(c.documento || '-')}</td>
          <td style="font-weight:500;">${escapeAttr(c.razao_social || '-')}</td>
          <td>${grpBadge}</td>
          <td>${escapeAttr(c.email || '-')}</td>
          <td>
            <input type="number" step="0.01" min="0" class="form-input lote-valor-custom" data-customer-id="${c.id}" placeholder="Padrão do serviço" style="max-width:160px; padding:6px 10px;">
          </td>
        </tr>`;
    }).join('');
    filterLoteCustomersByGroup();

    loadRecurringTemplates();
}

export function filterLoteCustomersByGroup() {
    const grpFilter = (document.getElementById('lote-group-filter')?.value || '').trim().toLowerCase();
    document.querySelectorAll('#lote-customers-tbody tr[data-customer-group]').forEach(tr => {
        const rowGrp = tr.dataset.customerGroup || '';
        let visible = true;
        if (grpFilter === '__sem_grupo__') {
            visible = rowGrp === '';
        } else if (grpFilter) {
            visible = rowGrp === grpFilter;
        }
        tr.style.display = visible ? '' : 'none';
        if (!visible) {
            const cb = tr.querySelector('.lote-customer-check');
            if (cb) cb.checked = false;
        }
    });
    const master = document.getElementById('lote-check-all');
    if (master) master.checked = false;
}

export function selectVisibleLoteCustomers() {
    let marked = 0;
    document.querySelectorAll('#lote-customers-tbody tr[data-customer-group]').forEach(tr => {
        if (tr.style.display === 'none') return;
        const cb = tr.querySelector('.lote-customer-check');
        if (cb) {
            cb.checked = true;
            marked += 1;
        }
    });
    completeTaskToast('Grupo Selecionado', `${marked} tomador(es) marcado(s) para o lote.`, 2500);
}

export async function loadRecurringTemplates() {
    const sel = document.getElementById('lote-template-select');
    if (!sel) return;
    const clientId = state.getGlobalClientId();
    const prev = sel.value;
    if (!clientId) {
        savedRecurringTemplates = [];
        sel.innerHTML = '<option value="">-- Selecione uma empresa no topo para ver modelos --</option>';
        const metaEl = document.getElementById('lote-template-meta');
        if (metaEl) metaEl.style.display = 'none';
        return;
    }
    try {
        const list = await api(`/recurring-batches?client_id=${clientId}`);
        savedRecurringTemplates = Array.isArray(list) ? list : [];
        let html = '<option value="">-- Selecionar Modelo Salvo --</option>';
        html += savedRecurringTemplates.map(t => {
            const count = t.total_itens ?? (t.itens || []).length;
            const svc = t.service_item_titulo ? ` · ${t.service_item_titulo}` : '';
            return `<option value="${t.id}">${escapeAttr(t.nome)} (${count} tomador${count === 1 ? '' : 'es'}${escapeAttr(svc)})</option>`;
        }).join('');
        sel.innerHTML = html;
        if (prev && savedRecurringTemplates.some(t => String(t.id) === String(prev))) {
            sel.value = prev;
        }
    } catch (e) {
        console.warn('Erro ao carregar modelos de lote recorrente:', e);
    }
}

export function applyRecurringTemplate() {
    const sel = document.getElementById('lote-template-select');
    const metaEl = document.getElementById('lote-template-meta');
    if (!sel) return;
    const tplId = parseInt(sel.value, 10);
    const tpl = savedRecurringTemplates.find(t => t.id === tplId);
    if (!tpl) {
        if (metaEl) metaEl.style.display = 'none';
        return;
    }

    const srvSel = document.getElementById('lote-service-select');
    if (srvSel && tpl.service_item_id) {
        srvSel.value = String(tpl.service_item_id);
    }
    const txChk = document.getElementById('lote-transmitir');
    if (txChk) txChk.checked = Boolean(tpl.transmitir_padrao);
    const mailChk = document.getElementById('lote-enviar-email');
    if (mailChk) mailChk.checked = Boolean(tpl.enviar_email_padrao);

    const itemByCustomer = new Map((tpl.itens || []).map(it => [String(it.customer_id), it]));
    document.querySelectorAll('.lote-customer-check').forEach(cb => {
        const it = itemByCustomer.get(String(cb.value));
        cb.checked = Boolean(it);
        const valInput = document.querySelector(`.lote-valor-custom[data-customer-id="${cb.value}"]`);
        if (valInput) {
            valInput.value = it && it.valor_customizado != null ? String(it.valor_customizado) : '';
        }
    });

    if (metaEl) {
        const lastEmit = tpl.last_emitted_at
            ? `Última emissão: ${new Date(tpl.last_emitted_at).toLocaleString('pt-BR')}`
            : 'Ainda não emitido';
        metaEl.style.display = 'block';
        metaEl.innerText = `Modelo "${tpl.nome}" carregado (${tpl.total_itens} tomadores · Ambiente: ${tpl.ambiente} · ${lastEmit}).`;
    }
}

export async function saveCurrentLoteAsTemplate() {
    const clientId = state.getGlobalClientId();
    if (!clientId) {
        await uiAlert({ title: 'Empresa não selecionada', message: 'Selecione a empresa Prestadora no topo da página.', variant: 'warning' });
        return;
    }
    const serviceIdRaw = document.getElementById('lote-service-select')?.value;
    if (!serviceIdRaw) {
        await uiAlert({ title: 'Serviço não selecionado', message: 'Selecione um Serviço Recorrente antes de salvar o modelo.', variant: 'warning' });
        return;
    }
    const selectedChecks = Array.from(document.querySelectorAll('.lote-customer-check:checked'));
    if (selectedChecks.length === 0) {
        await uiAlert({ title: 'Tomadores não selecionados', message: 'Marque ao menos um tomador na tabela para salvar como modelo.', variant: 'warning' });
        return;
    }

    const nome = await uiPrompt({
        title: 'Salvar Modelo de Lote Recorrente',
        subtitle: `Será salvo com ${selectedChecks.length} tomador(es) selecionado(s) para reemissão mensal em 1 clique.`,
        label: 'Nome do Modelo',
        placeholder: 'Ex.: Mensalistas Honorários Contábeis',
        minLength: 2,
        confirmText: 'Salvar Modelo',
    });
    if (!nome) return;

    const itens = selectedChecks.map((cb, idx) => {
        const customerId = parseInt(cb.value, 10);
        const customInput = document.querySelector(`.lote-valor-custom[data-customer-id="${customerId}"]`);
        const rawVal = customInput?.value;
        return {
            customer_id: customerId,
            service_item_id: parseInt(serviceIdRaw, 10),
            valor_customizado: rawVal && parseFloat(rawVal) > 0 ? parseFloat(rawVal) : null,
            ordem: idx + 1,
        };
    });

    const ambiente = document.getElementById('em-ambiente')?.value || 'homologacao';
    try {
        const created = await api('/recurring-batches', 'POST', {
            client_id: parseInt(clientId, 10),
            nome,
            service_item_id: parseInt(serviceIdRaw, 10),
            ambiente,
            transmitir_padrao: document.getElementById('lote-transmitir')?.checked ?? true,
            enviar_email_padrao: document.getElementById('lote-enviar-email')?.checked ?? false,
            itens,
        });
        await loadRecurringTemplates();
        const sel = document.getElementById('lote-template-select');
        if (sel && created?.id) {
            sel.value = String(created.id);
            applyRecurringTemplate();
        }
        completeTaskToast('Modelo Salvo', `Modelo "${nome}" pronto para reemissão em 1 clique.`, 4000);
    } catch (e) {
        await uiAlert({ title: 'Erro ao salvar modelo', message: e.message, variant: 'error' });
    }
}

export async function emitSelectedRecurringTemplate() {
    const sel = document.getElementById('lote-template-select');
    const tplId = sel ? parseInt(sel.value, 10) : NaN;
    const tpl = savedRecurringTemplates.find(t => t.id === tplId);
    if (!tpl) {
        await uiAlert({ title: 'Nenhum modelo selecionado', message: 'Selecione um modelo salvo de lote recorrente.', variant: 'warning' });
        return;
    }

    const dataCompetencia = document.getElementById('lote-competencia')?.value || new Date().toISOString().slice(0, 10);
    const transmitir = document.getElementById('lote-transmitir')?.checked ?? tpl.transmitir_padrao;
    const enviarEmail = document.getElementById('lote-enviar-email')?.checked ?? tpl.enviar_email_padrao;
    const valorOverrideRaw = document.getElementById('lote-valor-override')?.value;

    const ok = await uiConfirm({
        title: `Emitir Modelo "${tpl.nome}"`,
        message: `Confirma a emissão de ${tpl.total_itens} nota(s) para a competência ${dataCompetencia} (${transmitir ? 'com transmissão ao ADN' : 'geração offline'})?`,
        confirmText: 'Emitir Agora',
        variant: 'primary',
    });
    if (!ok) return;

    try {
        showTaskToast('Lote Recorrente', `Emitindo modelo "${tpl.nome}" (${tpl.total_itens} DPS)...`, { autoProgress: true });
        const payload = {
            data_competencia: dataCompetencia,
            transmitir,
            enviar_email: enviarEmail,
        };
        if (valorOverrideRaw && parseFloat(valorOverrideRaw) > 0) {
            payload.valor_override = parseFloat(valorOverrideRaw);
        }
        const res = await api(`/recurring-batches/${tpl.id}/emit`, 'POST', payload);
        completeTaskToast(
            'Lote Recorrente Concluído',
            `Autorizadas: ${res.autorizadas} | Contingência: ${res.fila_contingencia} | Erros: ${res.erros}`,
            5000,
        );
        await Promise.all([loadFilaContingencia(), loadRecurringTemplates()]);

        const resultBox = document.getElementById('lote-result-box');
        if (resultBox) {
            const rowsHtml = (res.resultados || []).map(r => `
                <div style="display:flex; justify-content:space-between; gap:12px; padding:4px 0; border-bottom:1px solid var(--border);">
                  <span>#${r.indice} (${escapeAttr(r.tomador_documento || `Tomador ${r.customer_id || '-'}`)})</span>
                  <span style="font-family:var(--mono); font-size:11.5px;">${escapeAttr(r.status_nota)} ${escapeAttr(r.chave_acesso || r.id_dps || r.erro || '')}</span>
                </div>
            `).join('');
            resultBox.style.display = 'block';
            resultBox.innerHTML = `
                <div style="font-weight:700; margin-bottom:8px;">
                  Modelo "${escapeAttr(tpl.nome)}" finalizado — Total: ${res.total} | Autorizadas: ${res.autorizadas} | Contingência: ${res.fila_contingencia} | Offline: ${res.geradas_offline} | Erros: ${res.erros}
                </div>
                ${rowsHtml}
            `;
        }
    } catch (e) {
        failTaskToast('Erro no Lote Recorrente', e.message);
        await uiAlert({ title: 'Erro ao emitir lote recorrente', message: e.message, variant: 'error' });
    }
}

export async function deleteSelectedRecurringTemplate() {
    const sel = document.getElementById('lote-template-select');
    const tplId = sel ? parseInt(sel.value, 10) : NaN;
    const tpl = savedRecurringTemplates.find(t => t.id === tplId);
    if (!tpl) {
        await uiAlert({ title: 'Nenhum modelo selecionado', message: 'Selecione o modelo que deseja excluir.', variant: 'warning' });
        return;
    }
    const ok = await uiConfirm({
        title: 'Excluir Modelo de Lote',
        message: `Deseja remover o modelo "${tpl.nome}"? As notas já emitidas não serão afetadas.`,
        confirmText: 'Excluir Modelo',
        variant: 'danger',
        icon: 'trash',
    });
    if (!ok) return;

    try {
        await api(`/recurring-batches/${tpl.id}`, 'DELETE');
        if (sel) sel.value = '';
        const metaEl = document.getElementById('lote-template-meta');
        if (metaEl) metaEl.style.display = 'none';
        await loadRecurringTemplates();
        completeTaskToast('Modelo Excluído', `Modelo "${tpl.nome}" removido.`, 3000);
    } catch (e) {
        await uiAlert({ title: 'Erro ao excluir modelo', message: e.message, variant: 'error' });
    }
}

export function toggleAllLoteCustomers(masterCheckbox) {
    const checked = Boolean(masterCheckbox?.checked);
    document.querySelectorAll('#lote-customers-tbody tr').forEach(tr => {
        const cb = tr.querySelector('.lote-customer-check');
        if (!cb) return;
        if (tr.style.display === 'none') {
            cb.checked = false;
        } else {
            cb.checked = checked;
        }
    });
}

export async function submitEmitirLote() {
    const clientId = state.getGlobalClientId();
    if (!clientId) {
        await uiAlert({ title: 'Empresa não selecionada', message: 'Selecione a empresa Prestadora no seletor do topo da página antes de emitir em lote.', variant: 'warning' });
        return;
    }
    const serviceIdRaw = document.getElementById('lote-service-select')?.value;
    if (!serviceIdRaw) {
        await uiAlert({ title: 'Serviço não selecionado', message: 'Selecione um Serviço Recorrente padrão para o lote.', variant: 'warning' });
        return;
    }
    const selectedChecks = Array.from(document.querySelectorAll('.lote-customer-check:checked'));
    if (selectedChecks.length === 0) {
        await uiAlert({ title: 'Tomadores não selecionados', message: 'Selecione pelo menos um tomador na lista para emitir em lote.', variant: 'warning' });
        return;
    }

    const serviceId = parseInt(serviceIdRaw, 10);
    const dataCompetencia = document.getElementById('lote-competencia')?.value || null;
    const valorOverrideRaw = document.getElementById('lote-valor-override')?.value;
    const transmitir = document.getElementById('lote-transmitir')?.checked ?? true;
    const enviarEmail = document.getElementById('lote-enviar-email')?.checked ?? false;

    const itens = selectedChecks.map(cb => {
        const customerId = parseInt(cb.value, 10);
        const customInput = document.querySelector(`.lote-valor-custom[data-customer-id="${customerId}"]`);
        const rawValor = customInput?.value || valorOverrideRaw;
        const item = {
            customer_id: customerId,
            service_item_id: serviceId,
        };
        if (rawValor && parseFloat(rawValor) > 0) {
            item.servico = { valor: parseFloat(rawValor) };
        }
        return item;
    });

    try {
        showTaskToast('Emissão em Lote', `Processando ${itens.length} DPS no padrão ADN v1.01...`, { autoProgress: true });
        const res = await api('/adn/dps/emitir-lote', 'POST', {
            client_id: parseInt(clientId, 10),
            transmitir,
            enviar_email: enviarEmail,
            data_competencia: dataCompetencia,
            itens,
        });
        completeTaskToast('Emissão em Lote Concluída', `Autorizadas: ${res.autorizadas} | Contingência: ${res.fila_contingencia} | Erros: ${res.erros}`, 5000);
        await loadFilaContingencia();

        const resultBox = document.getElementById('lote-result-box');
        if (resultBox) {
            const rowsHtml = (res.resultados || []).map(r => `
                <div style="display:flex; justify-content:space-between; gap:12px; padding:4px 0; border-bottom:1px solid var(--border);">
                  <span>#${r.indice} (${r.tomador_documento || `Tomador ${r.customer_id || '-'}`})</span>
                  <span style="font-family:var(--mono); font-size:11.5px;">${r.status_nota} ${r.chave_acesso || r.id_dps || r.erro || ''}</span>
                </div>
            `).join('');
            resultBox.style.display = 'block';
            resultBox.innerHTML = `
                <div style="font-weight:700; margin-bottom:8px;">
                  Lote finalizado — Total: ${res.total} | Autorizadas: ${res.autorizadas} | Fila Contingência: ${res.fila_contingencia} | Offline: ${res.geradas_offline} | Erros: ${res.erros}
                </div>
                ${rowsHtml}
            `;
        }
    } catch (e) {
        failTaskToast('Erro na Emissão em Lote', e.message);
        await uiAlert({ title: 'Erro ao processar emissão em lote', message: e.message, variant: 'error' });
    }
}

export async function downloadImportTemplate(kind, fmt = 'xlsx') {
    const endpoint = kind === 'customers'
        ? `/api/customers/import/template?format=${encodeURIComponent(fmt)}`
        : `/api/service-items/import/template?format=${encodeURIComponent(fmt)}`;
    try {
        const res = await authFetch(endpoint);
        if (!res.ok) {
            throw new Error(await res.text());
        }
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `modelo_${kind === 'customers' ? 'tomadores' : 'servicos'}.${fmt}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (e) {
        await uiAlert({ title: 'Erro ao baixar modelo', message: e.message, variant: 'error' });
    }
}

let pendingCustomerImportFile = null;

export async function exportCustomersSpreadsheet(fmt = 'xlsx') {
    const params = new URLSearchParams({ format: fmt });
    const clientId = state.getGlobalClientId();
    if (clientId) params.set('client_id', String(clientId));
    const q = (document.getElementById('cust-search-input')?.value || '').trim();
    if (q) params.set('q', q);
    const grp = (document.getElementById('cust-group-filter')?.value || '').trim();
    if (grp) params.set('grupo', grp);

    try {
        const res = await authFetch(`/api/customers/export?${params.toString()}`);
        if (!res.ok) throw new Error(await res.text());
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `tomadores_exportados.${fmt}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
        completeTaskToast('Exportação Concluída', `Planilha de tomadores (${fmt.toUpperCase()}) baixada.`, 3000);
    } catch (e) {
        await uiAlert({ title: 'Erro ao exportar tomadores', message: e.message, variant: 'error' });
    }
}

export async function refreshCustomerImportPreview() {
    if (!pendingCustomerImportFile) return;
    const box = document.getElementById('customer-import-preview-box');
    const titleEl = document.getElementById('cust-preview-title');
    const summaryEl = document.getElementById('cust-preview-summary');
    const tbody = document.getElementById('cust-preview-tbody');
    const confirmBtn = document.getElementById('btn-confirm-customer-import');
    const atualizar = document.getElementById('cust-preview-update-existing')?.checked !== false;

    const formData = new FormData();
    formData.append('file', pendingCustomerImportFile);
    formData.append('atualizar_existentes', atualizar ? 'true' : 'false');
    const clientId = state.getGlobalClientId();
    if (clientId) formData.append('client_id', String(clientId));

    try {
        showTaskToast('Validando Planilha', `Analisando ${pendingCustomerImportFile.name}...`, { autoProgress: true });
        const prev = await api('/customers/import/preview', 'POST', formData);
        completeTaskToast('Prévia Pronta', `${prev.novos} novo(s), ${prev.atualizar} a atualizar, ${prev.erros_count} erro(s).`, 3000);

        if (titleEl) titleEl.textContent = `Prévia de Importação — ${prev.filename}`;
        if (summaryEl) {
            summaryEl.textContent = `Total: ${prev.total_lidas} | Novos: ${prev.novos} | Atualizar: ${prev.atualizar} | Ignorados: ${prev.ignorados} | Avisos: ${prev.avisos_count} | Erros: ${prev.erros_count}`;
        }
        const badgeMap = {
            novo: '<span class="badge badge-success">Novo</span>',
            atualizar: '<span class="badge badge-info">Atualizar</span>',
            ignorado: '<span class="badge badge-secondary">Ignorado</span>',
            erro: '<span class="badge badge-danger">Erro</span>',
        };
        if (tbody) {
            const items = prev.itens || [];
            tbody.innerHTML = items.length === 0
                ? `<tr><td colspan="6" style="text-align:center; color:var(--text3); padding:12px;">Nenhuma linha encontrada na planilha.</td></tr>`
                : items.slice(0, 200).map(it => {
                    const msgs = [...(it.erros || []), ...(it.avisos || [])];
                    const msgHtml = msgs.length
                        ? `<span style="color:${it.acao === 'erro' ? 'var(--danger)' : 'var(--warning)'}; font-size:11.5px;">${escapeAttr(msgs.join(' • '))}</span>`
                        : `<span style="color:var(--success); font-size:11.5px;">OK</span>`;
                    return `
                    <tr>
                      <td>${it.linha ?? '-'}</td>
                      <td>${badgeMap[it.acao] || escapeAttr(it.acao)}</td>
                      <td style="font-family:var(--mono); font-size:11.5px;">${escapeAttr(it.documento || '-')}</td>
                      <td>${escapeAttr(it.razao_social || '-')}</td>
                      <td>${escapeAttr(it.grupo || '—')}</td>
                      <td>${msgHtml}</td>
                    </tr>`;
                }).join('');
        }
        if (confirmBtn) {
            confirmBtn.disabled = (prev.novos + prev.atualizar) === 0;
        }
        if (box) box.style.display = 'block';
    } catch (e) {
        pendingCustomerImportFile = null;
        failTaskToast('Erro na Validação', e.message);
        await uiAlert({ title: 'Erro ao validar planilha de tomadores', message: e.message, variant: 'error' });
    }
}

export function cancelCustomerImportPreview() {
    pendingCustomerImportFile = null;
    const box = document.getElementById('customer-import-preview-box');
    if (box) box.style.display = 'none';
}

export async function confirmCustomerImport() {
    if (!pendingCustomerImportFile) return;
    const file = pendingCustomerImportFile;
    const atualizar = document.getElementById('cust-preview-update-existing')?.checked !== false;
    const formData = new FormData();
    formData.append('file', file);
    formData.append('atualizar_existentes', atualizar ? 'true' : 'false');
    const clientId = state.getGlobalClientId();
    if (clientId) formData.append('client_id', String(clientId));

    try {
        showTaskToast('Importando Tomadores', `Gravando ${file.name}...`, { autoProgress: true });
        const res = await api('/customers/import', 'POST', formData);
        cancelCustomerImportPreview();
        completeTaskToast('Importação Concluída', `Criados: ${res.criados} | Atualizados: ${res.atualizados}`, 4500);
        await loadSavedCustomersAndServices();
        const errs = (res.erros || []).slice(0, 5).map(e => (typeof e === 'string' ? e : `Linha ${e.linha}: ${e.erro}`)).join('\n');
        await uiAlert({
            title: 'Importação de Tomadores Concluída',
            message: `Linhas lidas: ${res.total_lidas}\nCriados: ${res.criados}\nAtualizados: ${res.atualizados}\nIgnorados: ${res.ignorados}`,
            infoBadge: errs ? `Erros ignorados:\n${errs}` : '',
            variant: errs ? 'warning' : 'success',
        });
    } catch (e) {
        failTaskToast('Erro ao Importar Tomadores', e.message);
        await uiAlert({ title: 'Erro ao importar planilha de tomadores', message: e.message, variant: 'error' });
    }
}

export async function handleImportSpreadsheet(kind, inputEl) {
    const file = inputEl?.files?.[0];
    if (!file) return;

    if (kind === 'customers') {
        pendingCustomerImportFile = file;
        if (inputEl) inputEl.value = '';
        await refreshCustomerImportPreview();
        return;
    }

    const formData = new FormData();
    formData.append('file', file);
    formData.append('atualizar_existentes', 'true');
    const clientId = state.getGlobalClientId();
    if (clientId) {
        formData.append('client_id', String(clientId));
    }

    const endpoint = '/service-items/import';
    const label = 'Serviços';

    try {
        showTaskToast(`Importando ${label}`, `Processando arquivo ${file.name}...`, { autoProgress: true });
        const res = await api(endpoint, 'POST', formData);
        completeTaskToast(`Importação de ${label} Concluída`, `Criados: ${res.criados} | Atualizados: ${res.atualizados}`, 4500);
        await loadSavedCustomersAndServices();
        const errs = (res.erros || []).slice(0, 5).map(e => (typeof e === 'string' ? e : `Linha ${e.linha}: ${e.erro}`)).join('\n');
        await uiAlert({
            title: `Importação de ${label} Concluída`,
            message: `Linhas lidas: ${res.total_lidas}\nCriados: ${res.criados}\nAtualizados: ${res.atualizados}\nIgnorados: ${res.ignorados}`,
            infoBadge: errs ? `Avisos:\n${errs}` : '',
            variant: errs ? 'warning' : 'success',
        });
    } catch (e) {
        failTaskToast(`Erro ao Importar ${label}`, e.message);
        await uiAlert({ title: `Erro ao importar planilha de ${label}`, message: e.message, variant: 'error' });
    } finally {
        if (inputEl) inputEl.value = '';
    }
}

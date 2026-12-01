export const state = {
    clients: [],
    activePage: 'dashboard',
    chartPeriod: '12m',
    dashboardDateMode: localStorage.getItem('nfse_dash_date_mode') || 'emissao',
    dashboardCompareYoY: localStorage.getItem('nfse_dash_yoy') === '1',
    hideFinancialValues: localStorage.getItem('nfse_hide_values') === '1',
    currentTask: null,
    updateTask: null,
    updateReady: false,
    updateInfo: null,
    
    getGlobalClientId() {
        const el = document.getElementById('global-client-filter');
        return el ? el.value : '';
    },
    
    setGlobalClient(id, name) {
        const filter = document.getElementById('global-client-filter');
        if (filter) filter.value = id;
        const btnSpan = document.querySelector('#global-client-btn span');
        if (btnSpan) btnSpan.innerText = name;
        
        document.querySelectorAll('.dropdown-menu.show').forEach(m => m.classList.remove('show'));
        
        // Trigger global refresh
        if (window.App && window.App.onGlobalClientChange) {
            window.App.onGlobalClientChange();
        }
    }
};

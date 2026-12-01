const SERVER_URL_STORAGE_KEY = 'nfse_server_url';
const SESSION_ACTIVE_KEY = 'nfse_session_active';

export function getApiBaseUrl() {
    const raw = localStorage.getItem(SERVER_URL_STORAGE_KEY);
    return raw ? raw.trim().replace(/\/+$/, '') : '';
}

export function setApiBaseUrl(url) {
    const normalized = String(url || '').trim().replace(/\/+$/, '');
    if (normalized) {
        localStorage.setItem(SERVER_URL_STORAGE_KEY, normalized);
    } else {
        localStorage.removeItem(SERVER_URL_STORAGE_KEY);
    }
    return normalized;
}

/**
 * Em modo Web same-origin (sem URL remota nem Tauri), prioriza o cookie `HttpOnly`
 * definido pelo servidor e NÃO persiste o JWT em `localStorage`.
 * Em modo Tauri Desktop ou servidor remoto cross-origin, mantém fallback `Bearer`.
 */
export function usesHttpOnlyCookieMode() {
    const isTauri = typeof window !== 'undefined' && Boolean(window.__TAURI__ || window.__TAURI_INTERNALS__);
    return !isTauri && !getApiBaseUrl();
}

export function hasStoredSession() {
    return Boolean(localStorage.getItem('nfse_token') || localStorage.getItem(SESSION_ACTIVE_KEY) === '1');
}

export function saveAuthSession(res) {
    if (usesHttpOnlyCookieMode()) {
        localStorage.removeItem('nfse_token');
        localStorage.setItem(SESSION_ACTIVE_KEY, '1');
    } else if (res && res.access_token) {
        localStorage.setItem('nfse_token', res.access_token);
        localStorage.setItem(SESSION_ACTIVE_KEY, '1');
    }
    if (res && res.user) {
        localStorage.setItem('nfse_user', JSON.stringify(res.user));
    }
}

export function updateAuthTokenIfApplicable(newToken) {
    if (!newToken) return;
    if (usesHttpOnlyCookieMode()) {
        localStorage.removeItem('nfse_token');
        localStorage.setItem(SESSION_ACTIVE_KEY, '1');
    } else {
        localStorage.setItem('nfse_token', newToken);
    }
}

export function clearAuthSession() {
    localStorage.removeItem('nfse_token');
    localStorage.removeItem(SESSION_ACTIVE_KEY);
    localStorage.removeItem('nfse_user');
}

export function getAuthHeaders(extraHeaders = {}) {
    const headers = {
        'X-Requested-With': 'XMLHttpRequest',
        ...extraHeaders,
    };
    const token = localStorage.getItem('nfse_token');
    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }
    return headers;
}

export function authFetch(url, options = {}) {
    const finalUrl = url.startsWith('http://') || url.startsWith('https://')
        ? url
        : `${getApiBaseUrl()}${url.startsWith('/') ? url : '/' + url}`;
    const headers = getAuthHeaders(options.headers || {});
    const credentials = getApiBaseUrl() ? 'include' : 'same-origin';
    return fetch(finalUrl, {
        ...options,
        headers,
        credentials,
    });
}

export async function api(endpoint, method = 'GET', body = null) {
    const headers = getAuthHeaders();
    const options = {
        method,
        headers,
        credentials: getApiBaseUrl() ? 'include' : 'same-origin',
    };
    if (body) {
        if (body instanceof FormData) {
            options.body = body;
        } else {
            headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(body);
        }
    }
    const res = await fetch(`${getApiBaseUrl()}/api${endpoint}`, options);
    if (!res.ok) {
        if (res.status === 401 && !endpoint.startsWith('/auth/login') && !endpoint.startsWith('/auth/register')) {
            if (window.App && window.App.logout) {
                window.App.logout(true);
            }
        }
        let msg = await res.text();
        try {
            const parsed = JSON.parse(msg);
            if (parsed && parsed.detail) msg = parsed.detail;
        } catch (_) {}
        throw new Error(msg);
    }
    return res.json();
}

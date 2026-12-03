// Single place the frontend talks to the backend. Set window.APP_CONFIG.apiBaseUrl per environment.
const API_BASE_URL = window.APP_CONFIG?.apiBaseUrl ?? 'http://127.0.0.1:8000';

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: { Accept: 'application/json', ...options.headers },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok || !body?.success) {
    const error = new Error(body?.error ?? `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return body.data;
}

// `token` is the draft's session token; it travels only in the Authorization header.
const auth = (token) => (token ? { Authorization: `Bearer ${token}` } : {});

export const apiGet = (path, token) => request(path, { headers: auth(token) });

export const apiPost = (path, payload, token) => request(path, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', ...auth(token) },
  body: JSON.stringify(payload),
});

export const getHealth = () => apiGet('/api/health');

export const createDesign = (wardrobeType, dimensions, materialSelections, template) => apiPost('/api/designs', {
  wardrobe_type: wardrobeType,
  dimensions_mm: dimensions,
  material_selections: materialSelections,
  template,
});

export const getCatalog = () => apiGet('/api/catalog');

// Drafts are saved on the server. Each call names the revision the browser last saw.
export const getDraft = (id, token) => apiGet(`/api/designs/${encodeURIComponent(id)}`, token);

export const applyDraftOperations = (id, token, revision, operations) => apiPost(
  `/api/designs/${encodeURIComponent(id)}/operations`, { revision, operations }, token);

export const restoreDraftState = (id, token, revision, design) => apiPost(
  `/api/designs/${encodeURIComponent(id)}/restore`, { revision, design }, token);

export const submitQuotationRequest = (token, request) => apiPost('/api/requests', request, token);

export const proposeChanges = (design, conversation) => apiPost('/api/agent/proposals', { design, conversation });

export const startVoiceSession = (sdp) => apiPost('/api/voice/session', { sdp });

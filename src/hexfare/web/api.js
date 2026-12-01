let token = '';
export function setToken(value) { token = value || ''; }
export class APIError extends Error {
  constructor(message, status, data) { super(message); this.status = status; this.data = data; }
}
export async function api(path, options = {}) {
  const { method = 'GET', body, signal } = options;
  const headers = { Accept: 'application/json' };
  const payload = body !== undefined ? JSON.stringify({ ...body, operation_id: body.operation_id || crypto.randomUUID() }) : undefined;
  if (method !== 'GET') { headers['Content-Type'] = 'application/json'; headers['X-Hexfare-Token'] = token; }
  const request = () => fetch(`/api/v1${path}`, { method, headers, signal, cache: 'no-store', ...(payload !== undefined ? { body: payload } : {}) });
  let response = await request();
  if (response.status === 403 && method !== 'GET') {
    const bootstrap = await fetch('/api/v1/bootstrap', { headers: { Accept: 'application/json' }, cache: 'no-store', signal });
    if (bootstrap.ok) { const state = await bootstrap.json(); if (state.token && state.token !== token) { setToken(state.token); headers['X-Hexfare-Token'] = token; response = await request(); } }
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = data.error;
    throw new APIError(typeof error === 'string' ? error : error?.message || data.detail || data.message || `Request failed (${response.status})`, response.status, data);
  }
  return data;
}
export const post = (path, body = {}) => api(path, { method: 'POST', body });
export function query(values) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) if (value !== undefined && value !== null && value !== '') params.set(key, value);
  return params.size ? `?${params}` : '';
}
export async function upload(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return post('/imports', { name: file.name, data_base64: btoa(binary) });
}

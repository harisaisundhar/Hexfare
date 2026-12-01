export const $ = (id) => document.getElementById(id);
export const escape = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
export const human = (value) => String(value ?? 'Unknown').replaceAll('_', ' ').replaceAll('-', ' ');
export function badge(value, kind = '') { return `<span class="badge ${escape(kind || statusKind(value))}">${escape(human(value))}</span>`; }
export function statusKind(value) {
  if (/fail|error|diverg|invalid|unavailable|rejected|expired|cancelled|incompatible/.test(value || '')) return 'warning';
  if (/complete|succeed|verified|valid|healthy|committed|ready/.test(value || '')) return 'good';
  return 'neutral';
}
export function count(value) { return value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString(); }
export function number(value, digits = 1) { return value == null ? '—' : Number(value).toLocaleString(undefined, { maximumFractionDigits: digits }); }
export function percent(value) { return value == null ? '—' : `${number(value * 100)}%`; }
export function time(us) { if (us == null) return '—'; const seconds = Number(us) / 1e6; return seconds < 60 ? `${number(seconds, 3)}s` : `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`; }
export function date(value) { if (!value) return 'Unknown time'; const d = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value); return Number.isNaN(d.valueOf()) ? String(value) : d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }); }
export function empty(title, copy, action = '') { return `<div class="empty-state"><span class="empty-icon" aria-hidden="true">⌁</span><h2>${escape(title)}</h2><p>${escape(copy)}</p>${action}</div>`; }
export function loading(copy = 'Loading evidence…') { return `<div class="loading-state" role="status"><span class="spinner" aria-hidden="true"></span>${escape(copy)}</div>`; }
export function errorHTML(error, retry = true) { return `<div class="error-state" role="alert"><h2>We couldn’t load this view</h2><p>${escape(error.message || error)}</p>${retry ? '<button type="button" data-retry>Try again</button>' : ''}<a href="#/">Return to runs</a></div>`; }
const renderedHTML = new WeakMap();
export function patch(node, html) {
  if (!node || renderedHTML.get(node) === html) return;
  const active = document.activeElement;
  const inside = node.contains(active);
  const attributes = ['id', 'data-focus', 'href', 'name', 'aria-label', 'data-run-action', 'data-session-action', 'data-job-action', 'data-job', 'data-shard', 'data-archive', 'data-event', 'data-request', 'data-page', 'data-direction'];
  const identity = inside ? attributes.filter(name => active.hasAttribute(name)).map(name => [name, active.getAttribute(name)]) : [];
  const tag = inside ? active.tagName : null, text = inside ? active.textContent : '';
  const start = active?.selectionStart, end = active?.selectionEnd;
  const top = node.scrollTop;
  node.innerHTML = html; renderedHTML.set(node, html); node.scrollTop = top;
  if (inside) {
    const next = [...node.querySelectorAll(tag.toLowerCase())].find(element => identity.length ? identity.every(([name, value]) => element.getAttribute(name) === value) : element.textContent === text);
    if (next) { next.focus({ preventScroll: true }); if (typeof start === 'number' && next.setSelectionRange) next.setSelectionRange(start, end); }
  }
}
export function toast(message, warning = false) {
  const node = $('toast'); node.textContent = message; node.classList.toggle('warning', warning); node.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { node.hidden = true; }, 6000);
}
export function notice(message) { const node = $('notice'); node.hidden = !message; node.textContent = message || ''; }
export function field(label, name, value, options = {}) {
  const { type = 'number', min, max, step, help, required = true } = options;
  return `<label class="field"><span>${escape(label)}</span><input name="${escape(name)}" type="${escape(type)}" value="${escape(value)}" ${min != null ? `min="${min}"` : ''} ${max != null ? `max="${max}"` : ''} ${step != null ? `step="${step}"` : ''} ${required ? 'required' : ''}>${help ? `<small>${escape(help)}</small>` : ''}</label>`;
}
export function select(label, name, options, value) { return `<label class="field"><span>${escape(label)}</span><select name="${escape(name)}">${options.map(([v, text]) => `<option value="${escape(v)}" ${v === value ? 'selected' : ''}>${escape(text)}</option>`).join('')}</select></label>`; }
export function formError(form, message) { const node = form.querySelector('[data-form-error]'); if (node) { node.hidden = !message; node.textContent = message; if (message) node.focus(); } }
export function busy(button, value, label) { if (!button) return; button.disabled = value; if (value) { button.dataset.label = button.textContent; button.textContent = label || 'Working…'; } else button.textContent = button.dataset.label || button.textContent; }
export function capability(run, action) { const v = run?.capabilities?.[action]; return typeof v === 'object' ? v.available ?? v.enabled ?? false : Boolean(v); }
export function reason(run, action) { const v = run?.capabilities?.[action]; return typeof v === 'object' ? v.reason || v.detail || '' : run?.capability_reasons?.[action] || ''; }
export function dataDetails(value, title = 'Recorded details', depth = 0) {
  if (value == null) return '<p class="muted">Not recorded.</p>';
  if (typeof value !== 'object') return escape(value);
  if (Array.isArray(value)) {
    if (!value.length) return '<p class="muted">None.</p>';
    return value.slice(0, 50).map((item, i) => typeof item === 'object' ? `<details class="record" ${value.length === 1 ? 'open' : ''}><summary>${escape(item.request_id || item.driver_id || item.assignment_id || item.hold_id || item.type || `${title} ${i + 1}`)}</summary>${dataDetails(item, title, depth + 1)}</details>` : `<span class="tag">${escape(item)}</span>`).join('') + (value.length > 50 ? '<p class="muted">Showing the first 50 records.</p>' : '');
  }
  return `<dl class="record-fields">${Object.entries(value).map(([key, item]) => `<div><dt>${escape(human(key))}</dt><dd>${typeof item === 'object' && item !== null ? `<details ${depth < 1 && Object.keys(item).length < 8 ? 'open' : ''}><summary>${Array.isArray(item) ? `${item.length} items` : 'View details'}</summary>${dataDetails(item, human(key), depth + 1)}</details>` : escape(item ?? '—')}</dd></div>`).join('')}</dl>`;
}
export function jobHTML(job, compact = false) {
  const progress = typeof job.progress === 'object' ? job.progress : { message: job.progress };
  const terminal = ['succeeded', 'failed', 'cancelled', 'interrupted'].includes(job.status);
  const run = job.run_id;
  return `<article class="job-row" data-key="${escape(job.id)}"><div><strong>${escape(human(job.kind || 'Execution'))}</strong>${badge(job.status)}<p>${escape(progress?.message || job.error?.message || job.error || (job.status === 'queued' ? 'Waiting for the active computation.' : ''))}</p>${progress?.total ? `<progress value="${progress.completed || 0}" max="${progress.total}"></progress><small>${count(progress.completed || 0)} / ${count(progress.total)} complete</small>` : ''}</div><div class="row-actions">${run ? `<a class="button subtle" href="#/runs/${encodeURIComponent(run)}">${compact ? 'Open' : 'Open result'}</a>` : ''}${!terminal ? `<button class="subtle" data-job-action="cancel" data-job="${escape(job.id)}" ${job.status === 'cancelling' ? 'disabled' : ''}>Cancel</button>` : ''}${['failed', 'cancelled', 'interrupted'].includes(job.status) ? `<button class="subtle" data-job-action="${job.kind === 'study' ? 'resume' : 'retry'}" data-job="${escape(job.id)}">${job.kind === 'study' ? 'Resume' : 'Retry'}</button>` : ''}</div></article>`;
}

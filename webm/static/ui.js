export const app = document.querySelector('#app');
const dialog = document.querySelector('#dialog');
let toastTimer;

export const labels = {
  Borrador: 'Borrador', PendienteFirma: 'Pendiente de firma', EnProceso: 'En proceso',
  Completado: 'Completado', Rechazado: 'Rechazado', Cancelado: 'Cancelado',
  Pendiente: 'Pendiente', Firmada: 'Firmada', Rechazada: 'Rechazada',
  Administrador: 'Administrador', GestorContratos: 'Gestor de contratos', Miembro: 'Miembro',
};
export const activeStates = new Set(['PendienteFirma', 'EnProceso']);
export const roles = ['Administrador', 'GestorContratos', 'Miembro'];
const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => entities[char]);
}
export function status(value) {
  return '<span class="status ' + esc(value) + '">' + esc(labels[value] || value) + '</span>';
}
export function date(value, time = false) {
  if (!value) return '—';
  const parsed = new Date(value);
  if (Number.isNaN(+parsed)) return '—';
  return new Intl.DateTimeFormat('es-MX', {dateStyle:'medium', ...(time ? {timeStyle:'short'} : {})}).format(parsed);
}
export function options(items, selected) {
  return items.map(([value, text]) =>
    '<option value="' + esc(value) + '"' + (String(value) === String(selected) ? ' selected' : '') + '>' + esc(text) + '</option>'
  ).join('');
}
export function logo() {
  return '<div class="brand"><span class="mark" aria-hidden="true"></span>WEB M</div>';
}
export function toast(message, error = false) {
  const el = document.querySelector('#toast');
  el.textContent = message;
  el.toggleAttribute('data-error', error);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 5200);
}
export async function api(path, {method = 'GET', data, file, title} = {}) {
  const headers = {'X-WebM':'1'};
  let body;
  if (file) {
    headers['Content-Type'] = 'application/pdf';
    headers['X-Pdf-Filename'] = encodeURIComponent(file.name);
    if (title) headers['X-Title'] = encodeURIComponent(title);
    body = file;
  } else if (data !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(data);
  }
  const response = await fetch('/api' + path, {method, headers, body, cache:'no-store'});
  let payload = {};
  if (response.headers.get('content-type')?.includes('application/json')) payload = await response.json();
  if (!response.ok) throw Object.assign(new Error(payload.error || 'No se pudo completar la solicitud.'), {status:response.status});
  return payload;
}
export function formHandler(form, handler) {
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = new FormData(form);
    const submit = event.submitter || form.querySelector('button[type=submit]');
    const error = form.querySelector('.error');
    if (error) error.textContent = '';
    if (submit) submit.disabled = true;
    try { await handler(data); }
    catch (failure) {
      if (error) error.textContent = failure.message;
      else toast(failure.message, true);
    } finally { if (submit) submit.disabled = false; }
  });
}
export function modal(title, markup, handler) {
  if (dialog.open) dialog.close();
  dialog.innerHTML = '<header class="row space"><h2 id="dialog-title">' + esc(title) +
    '</h2><button class="icon-button secondary" data-close aria-label="Cerrar">×</button></header>' +
    '<form class="stack">' + markup + '<div class="error" role="alert"></div></form>';
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  formHandler(dialog.querySelector('form'), async data => { await handler(data); dialog.close(); });
  dialog.showModal();
}
export function authLayout(title, subtitle, body) {
  app.innerHTML = '<div class="sign-shell"><section class="sign-side">' + logo() + '<div><h1>Gestión de contratos</h1>' +
    '<p>Revisa documentos, coordina turnos de firma y consulta sus evidencias en un solo lugar.</p></div>' +
    '<div class="sheets" aria-hidden="true"></div></section><div class="sign-main"><section class="card">' +
    '<div class="card-head"><h2>' + esc(title) + '</h2><p class="help small">' + esc(subtitle) + '</p></div>' +
    body + '</section></div></div>';
}
export function empty(title, caption, extra = '') {
  return '<div class="empty"><div class="document-icon" aria-hidden="true"></div><h3>' + esc(title) +
    '</h3><p class="help small">' + esc(caption) + '</p>' + extra + '</div>';
}

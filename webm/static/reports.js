import {api, date, empty, esc, options, status} from './ui.js';

function localDate(value) {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, '0');
  const day = String(value.getDate()).padStart(2, '0');
  return year + '-' + month + '-' + day;
}

export async function renderReports(target, {base, organization}) {
  const signers = await api(base + '/reportes/firmantes');
  if (!target.isConnected) return;
  const today = new Date();
  const first = new Date(today.getFullYear(), today.getMonth(), 1);
  target.innerHTML = '<header class="page-header"><div><h1>Reportes</h1>' +
    '<p>Consulta las firmas confirmadas por usuario y periodo.</p></div></header>' +
    '<section class="card report-controls"><form id="report-filter" class="report-filters">' +
    '<label>Usuario firmante<select name="usuario" required>' +
    options(signers.map(person => [person.id_usuario, person.nombre + ' · ' + person.correo_electronico])) +
    '</select></label>' +
    '<label>Desde<input type="date" name="desde" value="' + localDate(first) + '" required></label>' +
    '<label>Hasta<input type="date" name="hasta" value="' + localDate(today) + '" required></label>' +
    '<button class="primary" type="submit">Generar reporte</button></form>' +
    '<p class="help small">Las fechas se consultan por día calendario en UTC, según la fecha de confirmación de cada firma.</p>' +
    '<p id="report-error" class="error" role="alert"></p></section>' +
    '<div class="report-actions row end"><button class="secondary" id="report-print" hidden type="button">' +
    'Imprimir / Guardar PDF</button></div><section id="report-document" class="card report-document">' +
    empty('Sin reporte generado', signers.length ? 'Selecciona un usuario y un intervalo para consultar.' :
      'Todavía no hay firmas confirmadas disponibles para consultar.') + '</section>';

  const form = target.querySelector('#report-filter');
  const result = target.querySelector('#report-document');
  const print = target.querySelector('#report-print');
  const error = target.querySelector('#report-error');
  if (!signers.length) {
    form.querySelector('select').disabled = true;
    form.querySelector('button[type=submit]').disabled = true;
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    error.textContent = '';
    const data = new FormData(form);
    const from = data.get('desde');
    const until = data.get('hasta');
    if (from > until) {
      error.textContent = 'La fecha inicial no puede ser posterior a la final.';
      return;
    }
    const submit = form.querySelector('button[type=submit]');
    submit.disabled = true;
    print.hidden = true;
    result.innerHTML = '<p class="help" role="status">Generando reporte…</p>';
    try {
      const params = new URLSearchParams({usuario:data.get('usuario'),desde:from,hasta:until});
      const report = await api(base + '/reportes/firmas?' + params);
      if (!result.isConnected) return;
      const rows = report.contratos.map(item =>
        '<tr><td><a href="/contratos/' + esc(base.split('/')[2]) + '/' + item.id_contrato + '">' +
        esc(item.titulo) + '</a><span class="report-code">#' + item.id_contrato + '</span></td><td>' +
        date(item.fecha_firma, true) + '</td><td>' + status(item.estado) + '</td></tr>').join('');
      result.innerHTML = '<div class="report-heading"><div><p class="report-eyebrow">QUORUM · REPORTE DE FIRMAS</p>' +
        '<h2>Contratos firmados por usuario</h2><p>' + esc(organization) + '</p></div>' +
        '<p class="muted small">Emitido: ' + date(new Date().toISOString(), true) + '</p></div>' +
        '<dl class="report-summary"><div><dt>Firmante</dt><dd>' + esc(report.usuario.nombre) +
        '</dd></div><div><dt>Correo</dt><dd>' + esc(report.usuario.correo_electronico) +
        '</dd></div><div><dt>Periodo</dt><dd>' + esc(report.desde) + ' al ' + esc(report.hasta) +
        ' (UTC)</dd></div><div><dt>Contratos firmados</dt><dd>' + report.total + '</dd></div></dl>' +
        (rows ? '<div class="table-wrap"><table class="report-table"><thead><tr><th>Contrato</th>' +
        '<th>Fecha de firma</th><th>Estado actual</th></tr></thead><tbody>' + rows + '</tbody></table></div>' :
        '<p class="help">No se encontraron firmas confirmadas en el periodo seleccionado.</p>') +
        '<p class="report-footnote">Reporte de consulta. Incluye firmas confirmadas aunque el contrato haya ' +
        'sido rechazado o cancelado después. No sustituye los documentos firmados ni su comprobante de auditoría.</p>';
      print.hidden = false;
    } catch (failure) {
      error.textContent = failure.message;
      result.innerHTML = empty('No fue posible generar el reporte', 'Verifica los filtros y vuelve a intentarlo.');
    } finally {
      submit.disabled = false;
    }
  });
  print.onclick = () => window.print();
}

import {activeStates, api, date, empty, esc, formHandler, mailFeedback, modal, options, status, toast} from './ui.js';

const events = {
  Creacion:'Contrato creado', EdicionBorrador:'Configuración actualizada', SustitucionOriginal:'PDF original sustituido',
  Inicio:'Flujo iniciado', InvitacionFirma:'Invitación de firma emitida', InvitacionEntrega:'Invitación de descarga emitida',
  ReenvioTurno:'Notificación de turno reenviada', ReenvioAvisoCreador:'Reenvío de aviso al creador solicitado',
  CodigoSolicitado:'Código solicitado', CodigoIncorrecto:'Código incorrecto',
  CorreoVerificado:'Correo verificado', Acceso:'Acceso al contrato', FirmaConfirmada:'Firma confirmada',
  Rechazo:'Contrato rechazado', Cancelacion:'Contrato cancelado', SucesorCreado:'Nueva versión creada',
  Reasignacion:'Responsable reasignado', Finalizacion:'Cierre documental', Descarga:'Documento descargado',
};
const kinds = [['Firma','Firma'], ['Texto','Texto'], ['Fecha','Fecha']];
const fileAccept = 'accept=".pdf,application/pdf"';

function header(target, detail, external) {
  const c = detail.contrato;
  target.innerHTML = (external ? '' : '<button class="text-button" data-back style="margin-bottom:.6rem">Volver a contratos</button>') +
    '<header class="page-header"><div><div class="row" style="margin-bottom:.68rem">' + status(c.estado) +
    '<span class="muted small">Contrato #' + c.id_contrato + '</span></div><h1>' + esc(c.titulo) + '</h1>' +
    (c.fecha_creacion ? '<p>Creado el ' + date(c.fecha_creacion) + '</p>' : '') + '</div><div class="row" id="contract-actions"></div></header>' +
    '<div id="contract-links"></div><div id="contract-work"></div>';
}

export async function renderContract(target, config) {
  const {base, external, goBack, open, orgBase} = config;
  const detail = await api(base);
  const c = detail.contrato;
  const busy = activeStates.has(c.estado);
  const editing = !external && detail.gestiona && c.estado === 'Borrador';
  const ownTurn = detail.propio !== null && detail.turno === detail.propio;
  const refresh = () => renderContract(target, config);
  header(target, detail, external);
  if (goBack) target.querySelector('[data-back]').onclick = () => goBack().catch(error => toast(error.message, true));
  const actions = target.querySelector('#contract-actions');
  const work = target.querySelector('#contract-work');
  const links = target.querySelector('#contract-links');
  let changed = false;
  function dirty(next = true) {
    changed = next;
    const save = actions.querySelector('[data-act="guardar"]');
    if (save) save.disabled = !next;
  }
  function actionButton(name, text, style, action) {
    const button = document.createElement('button');
    button.dataset.act = name;
    button.className = style;
    button.textContent = text;
    button.onclick = async () => {
      button.disabled = true;
      try { await action(); }
      catch (error) { toast(error.message, true); }
      finally { button.disabled = name === 'guardar' && !changed; }
    };
    actions.append(button);
  }
  function action(name, data = {}) { return api(base + '/acciones/' + name, {method:'POST', data}); }
  function confirmed(title, legend, button, onConfirm) {
    modal(title, '<p>' + esc(legend) + '</p><button class="primary" type="submit">' + esc(button) + '</button>', onConfirm);
  }
  if (c.id_contrato_anterior || detail.sucesor) {
    links.innerHTML = '<div class="row" style="margin-bottom:1rem">' +
      (c.id_contrato_anterior ? '<button class="secondary" data-version="' + c.id_contrato_anterior + '">Versión anterior</button>' : '') +
      (detail.sucesor ? '<button class="secondary" data-version="' + detail.sucesor + '">Abrir nueva versión</button>' : '') + '</div>';
    links.querySelectorAll('[data-version]').forEach(button => { button.onclick = () => open(Number(button.dataset.version)); });
  }
  if (detail.documentos.Final) {
    const files = [['Final', 'Descargar PDF firmado'], ['AuditTrail','Descargar comprobante']];
    links.insertAdjacentHTML('beforeend', '<section class="card row space" style="margin-bottom:1rem"><div><h2>Documentos finales</h2>' +
      '<p class="small help">PDF firmado por la plataforma y comprobante de auditoría.</p></div><div class="row">' +
      files.map(([kind, text]) => '<a class="button secondary" href="/api' + base + '/documento/' + kind + '">' + text + '</a>').join('') +
      '</div></section>');
  }
  if (!external) actionButton('auditoria','Auditoría','secondary', () => auditModal(base));
  let pdfView;
  if (detail.paginas.length) {
    work.innerHTML = '<div class="detail-layout"><section class="card" id="pdf"></section><div id="flow"></div></div>';
    pdfView = viewer(work.querySelector('#pdf'), detail, base, editing, dirty);
  } else {
    const originalUnavailable = !external && c.estado === 'Completado';
    work.innerHTML = (originalUnavailable ? '<p class="notice" role="status">La vista previa del PDF original no está disponible.</p>' : '') +
      '<div id="flow"></div>';
  }
  const flow = work.querySelector('#flow');
  let members = [];
  if (editing || detail.administra) members = await api(orgBase + '/integrantes');
  if (editing) {
    const save = async () => {
      const saved = await api(base, {method:'PUT', data:{titulo:flow.querySelector('#draft-title').value,
        original_sha256:detail.documentos.Original, revision:c.revision,
        participantes:detail.participantes.map(p => ({
          clave:p.clave, tipo_participante:p.tipo_participante, id_usuario:p.id_usuario,
          nombre:p.nombre, correo_electronico:p.correo_electronico,
        })),
        campos:detail.campos.map(f => ({
          tipo:f.tipo, pagina:f.pagina, x:f.x, y:f.y, ancho:f.ancho, alto:f.alto,
          participante:f.participante, valor_configurado:f.valor_configurado,
        })),
      }});
      c.revision = saved.revision;
      target.querySelector("h1").textContent = flow.querySelector("#draft-title").value.trim();
      dirty(false);
    };
    actionButton('guardar','Guardar borrador','secondary', async () => { await save(); toast('Borrador guardado.'); });
    dirty(false);
    actionButton('iniciar','Iniciar firma','primary', () => confirmed('Iniciar flujo de firma',
      'El PDF, los campos y el orden quedarán bloqueados. Se notificará al primer firmante.',
      'Iniciar firma', async () => {
        if (changed) await save();
        const result = await action('iniciar');
        mailFeedback(result, 'Se inició el flujo de firma.');
        await refresh();
      }));
    draftControls(flow, detail, members, pdfView, dirty);
    if (goBack) target.querySelector('[data-back]').onclick = () => {
      if (!changed) return goBack();
      confirmed('Salir del borrador','Los cambios pendientes en esta pantalla se perderán.','Salir',goBack);
    };
    actionButton('reemplazar','Cambiar PDF','secondary', () => modal('Cambiar PDF original',
      '<p class="muted small">Los campos guardados deben caber en el nuevo PDF.</p><label>Nuevo PDF<input name="archivo" type="file" ' +
      fileAccept + ' required></label><button class="primary" type="submit">Cargar PDF</button>', async data => {
        if (changed) await save();
        await api(base + '/original', {method:'PUT', file:data.get('archivo')});
        toast('PDF actualizado.');
        await refresh();
      }));
  } else {
    showFlow(flow, detail, external, busy);
  }
  if (busy && detail.gestiona) {
    if (detail.turno !== null) {
      actionButton('reenviar','Reenviar turno','secondary', async () => {
        const result = await action('reenviar');
        mailFeedback(result, 'Se solicitó el reenvío.');
      });
    } else {
      actionButton('cerrar','Generar documentos finales','primary', async () => {
        const result = await action('cerrar');
        mailFeedback(result, 'Documentos generados.');
        await refresh();
      });
    }
    actionButton('cancelar','Cancelar proceso','danger', () => confirmed('Cancelar proceso de firma',
      'El flujo se detendrá y se conservarán las evidencias registradas.', 'Cancelar proceso', async () => {
        await action('cancelar', {confirmado:true});
        toast('Proceso cancelado.');
        await refresh();
      }));
  }
  if (detail.gestiona && c.estado === 'Rechazado' && !detail.sucesor) {
    actionButton('sucesor','Crear nueva versión','primary', () => confirmed('Crear nueva versión',
      'Se abrirá un borrador con los firmantes en estado pendiente.', 'Crear borrador', async () => {
        const result = await action('sucesor');
        open(result.id_contrato);
      }));
  }
  if (detail.gestiona && (c.estado === 'Rechazado' || c.estado === 'Completado')) {
    actionButton('aviso-creador','Reenviar aviso al creador','secondary', async () => {
      const result = await action('reenviar', {destino:'creador'});
      mailFeedback(result, 'Se solicitó el reenvío al creador.');
    });
  }
  if (detail.administra) {
    actionButton('responsable','Cambiar responsable','secondary', () => modal('Cambiar responsable del contrato',
      '<label>Responsable<select name="id" required>' + options(members.filter(m => m.rol !== 'Miembro')
        .map(m => [m.id_usuario,m.nombre]), c.id_responsable) +
      '</select></label><button class="primary" type="submit">Guardar responsable</button>', async data => {
        await action('reasignar', {id_usuario:Number(data.get('id'))});
        toast('Responsable actualizado.');
      }));
  }
  if (detail.gestiona && c.estado === 'Completado' && detail.participantes.some(p => p.tipo_participante === 'Externo')) {
    actionButton('entrega','Reenviar descarga','secondary', () => modal('Reenviar enlace de descarga',
      '<label>Firmante externo<select name="id" required>' + options(detail.participantes.filter(p => p.tipo_participante === 'Externo')
        .map(p => [p.id_participante,p.nombre])) + '</select></label><button class="primary" type="submit">Reenviar enlace</button>',
      async data => {
        const result = await action('reenviar', {id_participante:Number(data.get('id'))});
        mailFeedback(result, 'Se solicitó el reenvío del enlace.');
      }));
  }
  if (ownTurn && busy) signControls(flow, detail, base, pdfView, external, refresh, work);
}

function showFlow(flow, detail, external, busy) {
  const current = detail.participantes.find(p => p.id_participante === detail.turno);
  const outcome = busy ? (current ? 'Turno de ' + current.nombre : 'Preparación de documentos finales.') :
    'Estado del flujo: ' + status(detail.contrato.estado);
  if (external && !busy) return;
  flow.innerHTML = '<section class="card"><h2>Flujo de firma</h2><p class="help small" style="margin-top:.5rem">' +
    (busy ? esc(outcome) : outcome) + '</p>' + personList(detail, false) + '</section>';
}
function personList(detail, editing) {
  if (!detail.participantes.length) return '<p class="help small" style="margin-top:.65rem">Agrega al menos un firmante.</p>';
  return '<ol class="person-list">' + detail.participantes.map((p, index) =>
    '<li class="person"' + (detail.turno !== null && p.id_participante === detail.turno ? ' aria-current="step"' : '') + '>' +
    '<strong>' + (editing ? index+1 : p.orden_firma) + '. ' + esc(p.nombre) + '</strong>' +
    (p.correo_electronico ? '<small>' + esc(p.correo_electronico) + '</small>' : '') +
    (editing ? '<small>' + esc(p.tipo_participante) + '</small><div class="row" style="margin-top:.45rem">' +
      '<button class="icon-button secondary" data-move="' + index + '" data-dir="-1" title="Subir" aria-label="Subir firmante" ' + (index ? '' : 'disabled') + '>↑</button>' +
      '<button class="icon-button secondary" data-move="' + index + '" data-dir="1" title="Bajar" aria-label="Bajar firmante" ' +
      (index < detail.participantes.length - 1 ? '' : 'disabled') + '>↓</button>' +
      '<button class="text-button" data-remove-person="' + index + '">Quitar</button></div>' :
      '<div style="margin-top:.4rem">' + status(p.estado_participacion) + '</div>') + '</li>').join('') + '</ol>';
}
function draftControls(flow, detail, members, pdf, dirty) {
  flow.innerHTML = '<section class="card"><label>Título del contrato<input id="draft-title" maxlength="180" required value="' +
    esc(detail.contrato.titulo) + '"></label></section><section class="card"><div class="row space"><h2>Firmantes</h2>' +
    '<button class="secondary" id="add-signer">＋ Agregar</button></div><p class="help small">El orden de la lista define los turnos.</p>' +
    '<div id="people-list"></div></section>';
  flow.querySelector('#draft-title').oninput = () => dirty();
  const list = flow.querySelector('#people-list');
  detail.participantes.forEach(p => { p.clave = String(p.id_participante); });
  detail.campos.forEach(f => { f.participante = f.id_participante ? String(f.id_participante) : null; });
  function renderPeople() {
    list.innerHTML = personList(detail, true);
    list.querySelectorAll('[data-move]').forEach(button => {
      button.onclick = () => {
        const index = Number(button.dataset.move);
        const next = index + Number(button.dataset.dir);
        [detail.participantes[index], detail.participantes[next]] = [detail.participantes[next],detail.participantes[index]];
        changedPeople();
      };
    });
    list.querySelectorAll('[data-remove-person]').forEach(button => {
      button.onclick = () => {
        const [removed] = detail.participantes.splice(Number(button.dataset.removePerson), 1);
        detail.campos = detail.campos.filter(f => f.participante !== removed.clave);
        changedPeople();
      };
    });
  }
  function changedPeople() { renderPeople(); pdf.render(); dirty(); }
  renderPeople();
  pdf.render();
  flow.querySelector('#add-signer').onclick = () => {
    modal('Agregar firmante',
      '<label>Tipo<select name="tipo"><option value="Interno">Interno</option><option value="Externo">Externo</option></select></label>' +
      '<label id="internal-picker">Integrante<select name="id_usuario" required>' +
      options([['','Selecciona…'], ...members.map(m => [m.id_usuario,m.nombre + ' · ' + m.correo_electronico])]) + '</select></label>' +
      '<div id="external-picker" class="stack" hidden><label>Nombre<input name="nombre" maxlength="150"></label>' +
      '<label>Correo electrónico<input name="correo" type="email" maxlength="254"></label></div><button class="primary" type="submit">Agregar firmante</button>',
      async data => {
        const kind = data.get('tipo');
        const member = members.find(m => m.id_usuario === Number(data.get('id_usuario')));
        const name = kind === 'Interno' ? member.nombre : data.get('nombre').trim();
        const email = kind === 'Interno' ? member.correo_electronico : data.get('correo').trim();
        if (detail.participantes.some(p => p.correo_electronico.toLowerCase() === email.toLowerCase())) throw new Error('El correo ya está en la lista.');
        detail.participantes.push({clave:crypto.randomUUID(), tipo_participante:kind, nombre:name, correo_electronico:email,
          id_usuario:kind === 'Interno' ? member.id_usuario : null});
        changedPeople();
      });
    const picker = document.querySelector('[name=tipo]');
    picker.onchange = () => {
      const guest = picker.value === 'Externo';
      const intern = document.querySelector('#internal-picker');
      const extern = document.querySelector('#external-picker');
      intern.hidden = guest;
      intern.querySelector('select').required = !guest;
      extern.hidden = !guest;
      extern.querySelectorAll('input').forEach(input => { input.required = guest; });
    };
  };
}

function viewer(container, detail, base, editing, dirty) {
  let number = 1, selected, signatureUrl, dragged;
  const fields = () => detail.campos;
  const pages = detail.paginas;
  const own = field => detail.propio !== null && field.id_participante === detail.propio;
  container.innerHTML = '<div class="row space"><h2>Documento original</h2>' +
    (detail.gestiona ? '<a class="button text-button" href="/api' + base + '/documento/Original">Descargar PDF</a>' : '') + '</div>' +
    '<div class="row space tools"><div class="row"><button class="icon-button secondary" id="previous" aria-label="Página anterior">‹</button>' +
    '<span id="page-number" class="small muted"></span><button class="icon-button secondary" id="next" aria-label="Página siguiente">›</button></div>' +
    (editing ? '<div class="row">' + kinds.map(([kind,label]) => '<button class="secondary" draggable="true" data-field="' + kind + '">＋ ' + label + '</button>').join('') + '</div>' : '') +
    '</div>' + (editing ? '<p class="help small">Arrastra un campo a la página o agrégalo con los botones.</p>' : '') +
    '<div class="paper-viewport"><div class="paper" id="paper"><img alt="Vista previa del documento" draggable="false"><div id="overlays"></div></div></div>' +
    (editing ? '<div id="field-settings" hidden class="field-settings"></div>' : '');
  const paper = container.querySelector('#paper');
  const image = paper.querySelector('img');
  image.onerror = () => { image.alt = 'No se pudo cargar esta página.'; };
  const overlay = container.querySelector('#overlays');
  function changePage(page) {
    number = Math.max(1, Math.min(pages.length, page));
    selected = undefined;
    const [w,h] = pages[number-1];
    paper.style.width = Math.min(680, w) + 'px';
    paper.style.aspectRatio = w + ' / ' + h;
    image.src = '/api' + base + '/documento/Original?pagina=' + number;
    container.querySelector('#page-number').textContent = 'Página ' + number + ' de ' + pages.length;
    container.querySelector('#previous').disabled = number === 1;
    container.querySelector('#next').disabled = number === pages.length;
    render();
  }
  function fillOverlay() {
    const [width,height] = pages[number-1];
    overlay.replaceChildren();
    fields().filter(f => f.pagina === number).forEach(field => {
      const el = document.createElement(editing ? 'button' : 'span');
      el.className = 'field-overlay' + (field === selected ? ' selected' : '') + (own(field) ? ' own' : '');
      el.style.left = field.x / width * 100 + '%';
      el.style.top = field.y / height * 100 + '%';
      el.style.width = field.ancho / width * 100 + '%';
      el.style.height = field.alto / height * 100 + '%';
      if (own(field) && signatureUrl) {
        const signed = document.createElement('img');
        signed.src = signatureUrl;
        signed.alt = 'Vista previa de tu firma';
        el.append(signed);
      } else {
        const person = detail.participantes.find(p => p.clave === field.participante && field.participante ||
            p.id_participante && p.id_participante === field.id_participante);
        el.textContent = field.tipo === 'Firma' ? (own(field) ? 'Tu firma' : 'Firma' + (person ? ' · ' + person.nombre : '')) :
          field.valor_configurado || field.tipo;
      }
      if (editing) {
        el.draggable = true;
        el.onclick = () => { selected = field; render(); };
        el.ondragstart = event => {
          dragged = field;
          event.dataTransfer.setData('text/plain', 'campo');
          event.dataTransfer.effectAllowed = 'move';
        };
        el.ondragend = () => { dragged = null; };
      }
      overlay.append(el);
    });
  }
  function settings() {
    const panel = container.querySelector('#field-settings');
    if (!panel) return;
    panel.hidden = !selected;
    if (!selected) return;
    const field = selected;
    panel.innerHTML = '<div class="row space"><h3>Campo de ' + field.tipo.toLowerCase() + '</h3><button class="danger" data-delete-field>Quitar campo</button></div>' +
      '<div class="stack" style="margin-top:.6rem">' + (field.tipo === 'Firma' ? '<label>Firmante<select data-prop="participante">' +
      options([['','Selecciona un firmante'], ...detail.participantes.map(p => [p.clave,p.nombre])],field.participante) + '</select></label>' :
      '<label>Valor <input data-prop="valor_configurado" maxlength="1000" type="' + (field.tipo === 'Fecha' ? 'date' : 'text') +
      '" value="' + esc(field.valor_configurado) + '"></label>') + '<div class="row">' +
      [['x','Izquierda'],['y','Superior'],['ancho','Ancho'],['alto','Alto']].map(([prop, label]) =>
        '<label style="flex:1;min-width:80px">' + label + ' (pt)<input data-prop="' + prop + '" type="number" min="0" step="any" value="' +
        field[prop] + '"></label>').join('') + '</div></div>';
    panel.querySelector('[data-delete-field]').onclick = () => {
      fields().splice(fields().indexOf(field), 1);
      selected = undefined;
      dirty();
      render();
    };
    panel.querySelectorAll('[data-prop]').forEach(input => {
      input.onchange = () => {
        const prop = input.dataset.prop;
        if (input.type === 'number') {
          if (input.value === '') { input.value = field[prop]; return; }
          const [w,h] = pages[number - 1];
          const bounds = {x:w-field.ancho, y:h-field.alto, ancho:w-field.x, alto:h-field.y};
          const min = ['x','y'].includes(prop) ? 0 : 1;
          field[prop] = Math.floor(Math.max(min, Math.min(bounds[prop], Number(input.value))) * 10000) / 10000;
          input.value = field[prop];
        } else field[prop] = input.value;
        dirty();
        fillOverlay();
      };
    });
  }
  function render() {
    if (!fields().includes(selected)) selected = undefined;
    fillOverlay();
    settings();
  }
  function position(field, x, y) {
    const [w,h] = pages[number-1];
    field.x = Math.max(0, Math.min(w - field.ancho, x));
    field.y = Math.max(0, Math.min(h - field.alto, y));
  }
  function add(kind, x, y) {
    const [w,h] = pages[number-1];
    const field = {tipo:kind,pagina:number,x:0,y:0,ancho:Math.min(w,kind === 'Firma' ? 144 : 112),
      alto:Math.min(h,kind === 'Firma' ? 47 : 30),
      participante:kind === 'Firma' ? detail.participantes[0]?.clave || '' : null, valor_configurado:''};
    position(field,x,y);
    fields().push(field);
    selected = field;
    dirty();
    render();
  }
  if (editing) {
    container.querySelectorAll('[data-field]').forEach(button => {
      button.onclick = () => add(button.dataset.field, 22, 30 + (fields().length % 10) * 12);
      button.ondragstart = event => {
        dragged = button.dataset.field;
        event.dataTransfer.setData('text/plain', 'nuevo campo');
        event.dataTransfer.effectAllowed = 'copy';
      };
      button.ondragend = () => { dragged = null; };
    });
    paper.ondragover = event => { if (dragged) event.preventDefault(); };
    paper.ondrop = event => {
      event.preventDefault();
      if (!dragged) return;
      const rect = paper.getBoundingClientRect();
      const [w,h] = pages[number-1];
      const x = (event.clientX-rect.left) / rect.width * w;
      const y = (event.clientY-rect.top) / rect.height * h;
      if (typeof dragged === 'string') add(dragged,x,y);
      else {
        position(dragged,x,y);
        selected = dragged;
        dirty();
        render();
      }
      dragged = null;
    };
  }
  container.querySelector('#previous').onclick = () => changePage(number-1);
  container.querySelector('#next').onclick = () => changePage(number+1);
  changePage(1);
  return {render, setSignature(url) {
    if (signatureUrl) URL.revokeObjectURL(signatureUrl);
    signatureUrl = url;
    fillOverlay();
  }};
}

function signControls(flow, detail, base, pdf, external, refresh, work) {
  flow.insertAdjacentHTML('beforeend',
    '<section class="card"><div class="card-head"><h2>Tu firma</h2><p class="help small">Revisa el PDF y dibuja tu firma.</p></div>' +
    '<form class="stack"><canvas class="sign-canvas" aria-label="Lienzo de firma" width="900" height="300"></canvas>' +
    '<button class="secondary" type="button" data-clear>Limpiar firma</button>' +
    '<label class="check"><input name="confirmado" type="checkbox" required>Revisé el documento y confirmo mi firma en este contrato.</label>' +
    '<p class="error" role="alert"></p><button type="submit" class="primary">Confirmar firma</button>' +
    '<button type="button" class="danger" data-reject>Rechazar contrato</button></form></section>');
  const form = flow.querySelector('form');
  const canvas = form.querySelector('canvas');
  const context = canvas.getContext('2d');
  let strokes = [], stroke, pointer, revision = 0;
  const ink = '#132046';
  const point = event => {
    const rect = canvas.getBoundingClientRect();
    return [Math.max(0,Math.min(1,(event.clientX-rect.x)/rect.width)), Math.max(0,Math.min(1,(event.clientY-rect.y)/rect.height))];
  };
  const pixels = p => [5 + p[0] * 889, 5 + p[1] * 289];
  canvas.onpointerdown = event => {
    if (pointer !== undefined || event.button !== 0 || strokes.length >= 200) return;
    event.preventDefault();
    pointer = event.pointerId;
    canvas.setPointerCapture(pointer);
    const p = point(event);
    stroke = [p];
    strokes.push(stroke);
    const [x,y] = pixels(p);
    context.fillStyle = ink;
    context.beginPath();
    context.arc(x,y,2.5,0,Math.PI * 2);
    context.fill();
  };
  canvas.onpointermove = event => {
    if (event.pointerId !== pointer || !stroke || strokes.reduce((sum,s) => sum+s.length, 0) >= 6000) return;
    const p = point(event);
    context.strokeStyle = ink;
    context.lineWidth = 5;
    context.lineJoin = context.lineCap = 'round';
    context.beginPath();
    context.moveTo(...pixels(stroke.at(-1)));
    context.lineTo(...pixels(p));
    context.stroke();
    stroke.push(p);
  };
  const end = event => {
    if (event.pointerId !== pointer) return;
    pointer = undefined;
    const all = strokes.flat().map(pixels);
    if (!all.length) return;
    const xs = all.map(p => p[0]), ys = all.map(p => p[1]);
    const x = Math.floor(Math.min(...xs))-3, y = Math.floor(Math.min(...ys))-3;
    const temp = document.createElement('canvas');
    temp.width = Math.ceil(Math.max(...xs))-x+4;
    temp.height = Math.ceil(Math.max(...ys))-y+4;
    temp.getContext('2d').drawImage(canvas,x,y,temp.width,temp.height,0,0,temp.width,temp.height);
    const latest = ++revision;
    temp.toBlob(blob => { if (blob && latest === revision) pdf.setSignature(URL.createObjectURL(blob)); });
  };
  canvas.onpointerup = canvas.onpointercancel = end;
  form.querySelector('[data-clear]').onclick = () => {
    ++revision;
    pointer = undefined;
    strokes = [];
    context.clearRect(0,0,canvas.width,canvas.height);
    pdf.setSignature(null);
  };
  formHandler(form, async data => {
    const result = await api(base + '/firmar', {method:'POST', data:{confirmado:data.get('confirmado') === 'on',trazos:strokes}});
    mailFeedback(result, 'Firma confirmada.');
    if (external) work.innerHTML = '<section class="card">' + empty('Firma confirmada',
      'Recibirás un enlace por correo cuando los documentos finales estén disponibles.') + '</section>';
    else await refresh();
  });
  form.querySelector('[data-reject]').onclick = () => modal('Rechazar contrato',
    '<p class="help small">Se detendrá el proceso de esta versión.</p><label>Motivo (opcional)<textarea name="motivo" maxlength="1000" rows="3"></textarea></label>' +
    '<button class="danger" type="submit">Confirmar rechazo</button>', async data => {
      const result = await api(base + '/rechazar', {method:'POST', data:{motivo:data.get('motivo'),confirmado:true}});
      mailFeedback(result, 'Contrato rechazado.');
      if (external) work.innerHTML = '<section class="card">' + empty('Rechazo registrado','El flujo de esta versión se detuvo.') + '</section>';
      else await refresh();
    });
}
async function auditModal(base) {
  const result = await api(base + '/auditoria');
  modal('Auditoría del contrato', '<div id="audit-data"></div>' + (result.completa ?
    '<details><summary>Verificar con un comprobante independiente</summary><div class="stack" style="margin-top:.7rem">' +
    '<label>Evento de cierre<input type="number" min="1" step="1" name="secuencia" required></label>' +
    '<label>Hash del evento<input name="hash" maxlength="64" pattern="[a-fA-F0-9]{64}" required></label>' +
    '<button class="primary" type="submit">Verificar cadena</button></div></details>' : ''), async () => {});
  const form = document.querySelector('#dialog form');
  // Mantener la ventana abierta al verificar un ancla.
  const replacement = form.cloneNode(true);
  form.replaceWith(replacement);
  function paint(audit) {
    const data = replacement.querySelector('#audit-data');
    data.innerHTML = (audit.completa ? '<div class="notice">' +
      (audit.cadena_integra ? 'Cadena íntegra' : 'Se detectó una discrepancia en la cadena') +
      (audit.con_ancla ? ' con la referencia ingresada.' : ' según sus registros internos.') +
      (audit.primera_discrepancia ? ' Evento ' + audit.primera_discrepancia + '.' : '') +
      '<br>Archivos: ' + Object.entries(audit.archivos).map(([kind,ok]) => esc(kind) + ' ' + (ok ? '✓' : '✕')).join(' · ') + '</div>' : '') +
      '<div style="margin-top:.6rem">' + (audit.eventos.length ? audit.eventos.map(entry => {
        const label = '<strong>#' + entry.secuencia + ' ' + esc(events[entry.tipo_evento] || entry.tipo_evento) +
          '</strong><br><span class="muted">' + date(entry.fecha_hora,true) + '</span>';
        if (!audit.completa) return '<p class="audit-entry small">' + label + '</p>';
        return '<details class="audit-entry small"><summary>' + label + '</summary><dl>' +
          '<dt>Actor</dt><dd>' + esc(entry.tipo_actor) + ' ' + esc(entry.id_usuario_actor ?? entry.id_participante_actor ?? '') +
          '</dd><dt>IP</dt><dd>' + esc(entry.direccion_ip || '—') + '</dd><dt>SHA-256</dt><dd><code>' +
          esc(entry.hash_actual) + '</code></dd><dt>Datos</dt><dd><code>' + esc(JSON.stringify(entry.datos_evento)) +
          '</code></dd></dl></details>';
      }).reverse().join('') : '<p class="help small">Todavía no hay eventos visibles.</p>') + '</div>';
  }
  paint(result);
  if (result.completa) formHandler(replacement, async input => {
    const params = new URLSearchParams(input);
    paint(await api(base + '/auditoria?' + params));
  });
}

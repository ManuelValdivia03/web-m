import {activeStates, api, app, authLayout, date, empty, esc, formHandler, labels, logo, mailFeedback, mailLink, modal, options, roles, setMailMode, status, toast} from './ui.js';
import {renderContract} from './contract-ui.js';
import {renderReports} from './reports.js';

let user, organizations = [], selectedOrg = Number(localStorage.getItem('webm-org')), view = 'inicio';
let passwordMin = 15, passwordMax = 128;
const initial = location.pathname.match(/^\/contratos\/(\d+)\/(\d+)$/);
let contract = initial ? {org:Number(initial[1]), id:Number(initial[2])} : null;
if (contract) view = 'contratos';
let membershipToken = location.pathname === '/invitacion' ? location.hash.slice(1) : '';

const orgData = () => organizations.find(org => org.id_organizacion === selectedOrg);
const canCreate = () => ['Administrador','GestorContratos'].includes(orgData()?.rol);
const orgApi = () => '/organizaciones/' + selectedOrg;
const navItems = [
  ['inicio', 'Inicio'],
  ['contratos', 'Contratos'],
  ['reportes', 'Reportes'],
  ['equipo', 'Integrantes'],
  ['perfil', 'Mi perfil'],
];

const passwordGuidance = () => 'Usa de ' + passwordMin + ' a ' + passwordMax + ' caracteres. Puedes usar una frase con espacios.';

const codeInput = '<label>Código de verificación<input name="codigo" required inputmode="numeric" ' +
  'pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code"></label>';
const newPasswordFields = () =>
  '<label>Nueva contraseña<input type="password" name="nueva" required autocomplete="new-password" aria-describedby="new-password-help"></label>' +
  '<span id="new-password-help" class="muted micro">' + passwordGuidance() + '</span>' +
  '<label>Confirma la nueva contraseña<input type="password" name="confirmacion" required autocomplete="new-password"></label>';

function confirmedPassword(data) {
  const password = data.get('nueva').normalize('NFC');
  if (password !== data.get('confirmacion').normalize('NFC')) throw new Error('Las contraseñas nuevas no coinciden.');
  return password;
}

function resetPassword(invitation, address = '') {
  authLayout('Recuperar contraseña', 'Escribe el correo asociado a tu cuenta.',
    '<form class="stack"><label>Correo electrónico<input name="correo" type="email" required maxlength="254" ' +
    'autocomplete="email" value="' + esc(address || invitation?.correo || '') + '"></label>' +
    '<p class="error" role="alert"></p><button class="primary" type="submit">Enviar código</button></form>' +
    '<button class="text-button" id="back-to-login">Volver a iniciar sesión</button>');
  document.querySelector('#back-to-login').onclick = () => loginScreen(false, invitation);
  formHandler(app.querySelector('form'), async data => {
    const correo = data.get('correo');
    const result = await api('/cuenta/recuperacion', {method:'POST', data:{correo}});
    verifyRecovery(result.desafio, invitation, correo);
  });
}

function verifyRecovery(challenge, invitation, address) {
  authLayout('Restablecer contraseña', 'Si existe una cuenta con ese correo, recibirás un código de seis dígitos.',
    '<form class="stack">' + codeInput + newPasswordFields() +
    '<p class="error" role="alert"></p><button class="primary" type="submit">Restablecer contraseña</button></form>' +
    '<div class="row space small">' + mailLink() +
    '<button class="text-button" id="retry-recovery">Solicitar otro código</button></div>');
  document.querySelector('#retry-recovery').onclick = () => resetPassword(invitation, address);
  const form = app.querySelector('form');
  form.elements.codigo.focus();
  formHandler(form, async data => {
    await api('/cuenta/recuperacion/verificar', {method:'POST',
      data:{desafio:challenge, codigo:data.get('codigo'), nueva:confirmedPassword(data)}});
    loginScreen(false, invitation);
    toast('Contraseña restablecida. Ya puedes iniciar sesión.');
  });
}

function verifyRegistration(address, challenge, invitation) {
  authLayout('Verifica tu cuenta', 'Enviamos un código de seis dígitos a ' + address + '.',
    '<form class="stack">' + codeInput + '<p class="error" role="alert"></p>' +
    '<button class="primary" type="submit">Verificar y crear cuenta</button></form>' +
    '<div class="row space small">' + mailLink() +
    '<button class="text-button" id="back-to-register">Volver al registro</button></div>');
  document.querySelector('#back-to-register').onclick = () => loginScreen(true, invitation);
  const form = app.querySelector('form');
  form.elements.codigo.focus();
  formHandler(form, async data => {
    await api('/cuenta/registro/verificar', {method:'POST', data:{desafio:challenge, codigo:data.get('codigo')}});
    await init();
  });
}

function loginScreen(register = false, invitation = null) {
  const invitedEmail = invitation ? ' value="' + esc(invitation.correo) + '" readonly' : '';
  authLayout(register ? 'Crear cuenta' : 'Iniciar sesión',
    invitation ? 'Usa el correo invitado para unirte a ' + invitation.organizacion + '.' :
    register ? 'Regístrate para crear una organización o aceptar una invitación.' : 'Accede a tu espacio de trabajo.',
    '<form class="stack">' + (register ? '<label>Nombre completo<input name="nombre" required maxlength="150" autocomplete="name"></label>' : '') +
    '<label>Correo electrónico<input type="email" name="correo" required maxlength="254" autocomplete="email"' +
    invitedEmail + '></label>' +
    '<label>Contraseña<input type="password" name="contrasena" required ' +
    (register ? 'autocomplete="new-password" aria-describedby="registration-password-help"></label>' +
      '<span id="registration-password-help" class="muted micro">' + passwordGuidance() + '</span>' :
      'autocomplete="current-password"></label>') +
    '<p class="error" role="alert"></p><button class="primary" type="submit">' +
    (register ? 'Enviar código' : 'Entrar') + '</button></form>' +
    (register ? '' : '<button class="text-button" id="forgot-password">¿Olvidaste tu contraseña?</button>') +
    '<div class="row space small" style="margin-top:1rem">' +
    '<span class="help">' + (register ? '¿Ya tienes cuenta?' : '¿Primera vez en Quorum?') +
    '</span><button class="text-button" id="toggle-auth">' + (register ? 'Inicia sesión' : 'Crear cuenta') + '</button></div>');
  document.querySelector('#toggle-auth').onclick = () => loginScreen(!register, invitation);
  if (!register) {
    document.querySelector('#forgot-password').onclick =
      () => resetPassword(invitation, app.querySelector('input[name=correo]').value);
  }
  formHandler(app.querySelector('form'), async data => {
    const result = await api('/cuenta/' + (register ? 'registro' : 'sesion'),
      {method:'POST', data:Object.fromEntries(data)});
    if (register) return verifyRegistration(result.correo, result.desafio, invitation);
    await init();
  });
}

async function refreshOrganizations(preferred = selectedOrg) {
  organizations = await api('/organizaciones');
  selectedOrg = organizations.some(org => org.id_organizacion === preferred) ? preferred : organizations[0]?.id_organizacion;
  if (selectedOrg) localStorage.setItem('webm-org', selectedOrg);
}
function openContract(org, id) {
  selectedOrg = org;
  contract = {org, id};
  view = 'contratos';
  history.pushState(null, '', '/contratos/' + org + '/' + id);
  return operation(showWorkspace);
}
function goto(next, stateFilter = '') {
  contract = null;
  view = next;
  if (location.pathname !== '/') history.pushState({view:next}, '', '/');
  else history.replaceState({view:next}, '', '/');
  return showWorkspace(stateFilter);
}
async function operation(fn) {
  try { await fn(); }
  catch (error) { toast(error.message, true); }
}
function createOrganization() {
  modal('Crear organización',
    '<label>Nombre de la organización<input name="nombre" placeholder="Ej. Departamento jurídico" maxlength="180" required></label>' +
    '<button class="primary" type="submit">Crear organización</button>', async data => {
      const result = await api('/organizaciones', {method:'POST', data:Object.fromEntries(data)});
      await refreshOrganizations(result.id_organizacion);
      await goto('inicio');
      toast('Organización creada.');
    });
}
function createContract() {
  modal('Nuevo contrato',
    '<p class="muted small">Carga el PDF original. Podrás agregar firmantes y campos en el borrador.</p>' +
    '<label>Título<input name="titulo" required maxlength="180" placeholder="Ej. Contrato de prestación de servicios"></label>' +
    '<label>Documento PDF<input name="archivo" type="file" accept=".pdf,application/pdf" required>' +
    '<span class="muted micro">Hasta 10 MB.</span></label><button class="primary" type="submit">Crear borrador</button>',
    async data => {
      const saved = await api(orgApi() + '/contratos', {method:'POST', file:data.get('archivo'), title:data.get('titulo').trim()});
      openContract(selectedOrg, saved.id_contrato);
      toast('Borrador creado.');
    });
}
function shell() {
  const org = orgData();
  if (view === 'equipo' && !canCreate()) view = 'contratos';
  const current = navItems.find(item => item[0] === view)[1];
  const initials = user.nombre.split(/\s+/).slice(0,2).map(word => word.charAt(0).toUpperCase()).join('');
  app.innerHTML = '<div class="shell"><aside class="sidebar">' + logo() + '<div class="org-switch">' +
    '<label for="org-switch">Organización activa</label><select id="org-switch"' + (org ? '' : ' disabled') + '>' +
    (org ? options(organizations.map(o => [o.id_organizacion,o.nombre]), selectedOrg) : '<option>Sin organización</option>') +
    '</select><button id="new-org">＋ Crear organización</button></div>' +
    '<nav class="nav" aria-label="Navegación principal">' + navItems.filter(([item]) => item !== 'equipo' || canCreate())
      .map(([id, name]) => '<button data-nav="' + id + '"' + (id === view ? ' aria-current="page"' : '') + '>' + name + '</button>').join('') +
    '</nav><div class="identity"><span class="avatar" aria-hidden="true">' + esc(initials) + '</span>' +
    '<div style="min-width:0"><strong>' + esc(user.nombre) + '</strong><small>' + esc(user.correo_electronico) + '</small></div>' +
    '<button id="sign-out" title="Cerrar sesión" aria-label="Cerrar sesión">Salir</button></div></aside><div class="workspace-panel">' +
    '<div class="topbar"><span>' + (org ? esc(org.nombre) + ' / ' : '') + '<strong>' + current + '</strong></span>' +
    '<div class="row">' + mailLink() + (org ? '<span class="role">' + labels[org.rol] + '</span>' : '') + '</div>' +
    '</div><section class="content" id="workspace"></section></div></div>';
  document.querySelector('#new-org').onclick = createOrganization;
  document.querySelector('#org-switch').onchange = event => {
    selectedOrg = Number(event.target.value);
    localStorage.setItem('webm-org', selectedOrg);
    operation(() => goto(contract ? 'contratos' : view));
  };
  app.querySelectorAll('[data-nav]').forEach(button => { button.onclick = () => operation(() => goto(button.dataset.nav)); });
  document.querySelector('#sign-out').onclick = () => operation(async () => {
    await api('/cuenta/salir', {method:'POST'});
    user = null;
    contract = null;
    view = 'inicio';
    history.replaceState(null, '', '/');
    loginScreen();
  });
  return document.querySelector('#workspace');
}
function dashboard(target, contracts) {
  const org = selectedOrg;
  const pending = contracts.filter(c => c.es_mi_turno);
  const metrics = [
    ['', 'Contratos', contracts.length],
    ['en-firma', 'En firma', contracts.filter(c => activeStates.has(c.estado)).length],
    ['Completado', 'Completados', contracts.filter(c => c.estado === 'Completado').length],
    ['Borrador', 'Borradores', contracts.filter(c => c.estado === 'Borrador').length],
  ];
  const items = rows => '<ul class="summary-list">' + rows.slice(0, 5).map(c =>
    '<li><a class="link-button" href="/contratos/' + org + '/' + c.id_contrato + '">' +
    esc(c.titulo) + '</a>' + status(c.estado) + '</li>').join('') + '</ul>';
  target.innerHTML = '<header class="page-header"><div><h1>Inicio</h1><p>Resumen de ' + esc(orgData().nombre) +
    '</p></div>' + (canCreate() ? '<button class="primary" id="new-contract">＋ Nuevo contrato</button>' : '') + '</header>' +
    '<div class="summary-metrics">' + metrics.map(([value, label, count]) =>
      '<button class="card summary-metric" type="button" data-summary-filter="' + value + '"><span>' +
      label + '</span><strong>' + count + '</strong></button>').join('') + '</div>' +
    '<div class="summary-panels"><section class="card"><h2>Firmas que requieren tu acción</h2>' +
    (pending.length ? items(pending) : '<p class="help">No tienes turnos de firma pendientes.</p>') +
    (pending.length > 5 ? '<button class="text-button" data-summary-filter="mi-turno">Ver mis turnos</button>' : '') +
    '</section><section class="card"><h2>Contratos recientes</h2>' +
    (contracts.length ? items(contracts) : '<p class="help">Aquí aparecerán los contratos que puedas consultar.</p>') +
    '</section></div>';
  const create = target.querySelector('#new-contract');
  if (create) create.onclick = createContract;
  target.querySelectorAll('[data-summary-filter]').forEach(button => {
    button.onclick = () => operation(() => goto('contratos', button.dataset.summaryFilter));
  });
}
function contractList(target, contracts, initialFilter = '') {
  const org = selectedOrg;
  const filters = [
    ['', 'Todos', contracts.length],
    ['en-firma', 'En firma', contracts.filter(c => activeStates.has(c.estado)).length],
    ['Completado', 'Completados', contracts.filter(c => c.estado === 'Completado').length],
    ['Borrador', 'Borradores', contracts.filter(c => c.estado === 'Borrador').length],
  ];
  const states = ['Borrador','PendienteFirma','EnProceso','Completado','Rechazado','Cancelado'];
  target.innerHTML = '<header class="page-header"><div><h1>Contratos</h1></div>' +
    (canCreate() ? '<button class="primary" id="new-contract">＋ Nuevo contrato</button>' : '') + '</header>' +
    '<section class="card ledger"><div class="ledger-tabs" role="group" aria-label="Vistas de contratos">' +
    filters.map(([value, title, count]) => '<button type="button" data-quick-filter="' + value +
      '" aria-pressed="' + (value === '') + '">' + title + '<span>' + count + '</span></button>').join('') +
    '</div><div class="toolbar"><input id="search" type="search" aria-label="Buscar contratos" placeholder="Buscar por nombre o ID…">' +
    '<select id="state-filter" aria-label="Filtrar por estado">' +
    options([['','Todos los estados'], ['en-firma','En firma'], ['mi-turno','Mi turno de firma'],
      ...states.map(x => [x,labels[x]])], initialFilter) +
    '</select></div><div id="contract-list"></div></section>';
  const create = target.querySelector('#new-contract');
  if (create) create.onclick = createContract;
  const list = target.querySelector('#contract-list');
  function filter() {
    const query = target.querySelector('#search').value.trim().toLocaleLowerCase('es-MX');
    const state = target.querySelector('#state-filter').value;
    target.querySelectorAll('[data-quick-filter]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.quickFilter === state));
    });
    const matchesState = c => {
      if (state === 'mi-turno') return c.es_mi_turno;
      if (state === 'en-firma') return activeStates.has(c.estado);
      return !state || state === c.estado;
    };
    const subset = contracts.filter(c => matchesState(c) &&
      (!query || c.titulo.toLocaleLowerCase('es-MX').includes(query) || String(c.id_contrato) === query));
    if (!subset.length) {
      list.innerHTML = empty(contracts.length ? 'Sin resultados' : 'Aún no hay contratos',
        contracts.length ? 'Cambia el filtro o el texto de búsqueda.' :
        canCreate() ? 'Crea un borrador para configurar tu primer flujo de firma.' : 'Aquí aparecerán los contratos que te asignen.',
        !contracts.length && canCreate() ? '<button class="secondary" data-empty-create>Crear contrato</button>' : '');
      if (list.querySelector('[data-empty-create]')) list.querySelector('[data-empty-create]').onclick = createContract;
      return;
    }
    list.innerHTML = '<div class="table-wrap"><table><thead><tr><th>Contrato</th><th>Estado</th><th>Creado</th><th>ID</th></tr></thead><tbody>' +
      subset.map(c => '<tr data-contract="' + c.id_contrato + '"><td><a class="link-button" href="/contratos/' +
        org + '/' + c.id_contrato + '">' + esc(c.titulo) + '</a></td><td>' + status(c.estado) +
        '</td><td>' + date(c.fecha_creacion) + '</td><td>#' + c.id_contrato + '</td></tr>').join('') + '</tbody></table></div>';
    list.querySelectorAll('[data-contract]').forEach(row => {
      row.onclick = event => {
        if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
            event.shiftKey || event.altKey || window.getSelection()?.toString()) return;
        event.preventDefault();
        openContract(org, Number(row.dataset.contract));
      };
    });
  }
  target.querySelector('#search').oninput = filter;
  const stateFilter = target.querySelector('#state-filter');
  stateFilter.onchange = filter;
  target.querySelectorAll('[data-quick-filter]').forEach(button => {
    button.onclick = () => { stateFilter.value = button.dataset.quickFilter; filter(); };
  });
  filter();
}
async function team(target) {
  const members = await api(orgApi() + '/integrantes');
  const admin = orgData().rol === 'Administrador';
  target.innerHTML = '<header class="page-header"><div><h1>Integrantes</h1><p>Consulta la pertenencia y los roles de esta organización.</p></div>' +
    (admin ? '<button class="primary" id="invite-member">＋ Invitar integrante</button>' : '') + '</header>' +
    '<section class="card table-wrap"><table><thead><tr><th>Nombre</th><th>Correo</th><th>Rol</th><th>Acciones</th></tr></thead><tbody>' +
    members.map(person => '<tr><td><strong>' + esc(person.nombre) + '</strong></td><td>' + esc(person.correo_electronico) +
      '</td><td>' + esc(labels[person.rol]) + '</td><td class="row">' +
      (admin ? '<button class="secondary" data-edit="' + person.id_usuario + '">Cambiar rol</button>' : '') +
      (admin || person.id_usuario === user.id_usuario ? '<button class="danger" data-remove="' + person.id_usuario + '">' +
        (person.id_usuario === user.id_usuario ? 'Abandonar' : 'Retirar') + '</button>' : '') + '</td></tr>').join('') + '</tbody></table></section>';
  const memberOptions = current => '<select name="rol" required>' + options(roles.map(r => [r,labels[r]]), current) + '</select>';
  if (admin) target.querySelector('#invite-member').onclick = () => modal('Invitar integrante',
    '<label>Correo electrónico<input type="email" name="correo" maxlength="254" required></label><label>Rol' +
    memberOptions('Miembro') + '</label><button class="primary" type="submit">Enviar invitación</button>',
    async data => {
      const result = await api(orgApi() + '/invitaciones', {method:'POST', data:Object.fromEntries(data)});
      mailFeedback(result, 'Invitación preparada.');
    });
  target.querySelectorAll('[data-edit]').forEach(button => {
    const person = members.find(p => p.id_usuario === Number(button.dataset.edit));
    button.onclick = () => modal('Cambiar rol',
      '<p>' + esc(person.nombre) + '</p><label>Rol' + memberOptions(person.rol) +
      '</label><button class="primary" type="submit">Guardar rol</button>', async data => {
        await api(orgApi() + '/integrantes/' + person.id_usuario, {method:'PUT', data:Object.fromEntries(data)});
        await refreshOrganizations();
        await showWorkspace();
        toast('Rol actualizado.');
      });
  });
  target.querySelectorAll('[data-remove]').forEach(button => {
    const person = members.find(p => p.id_usuario === Number(button.dataset.remove));
    const own = person.id_usuario === user.id_usuario;
    button.onclick = () => modal(own ? 'Abandonar organización' : 'Retirar integrante',
      '<p>' + (own ? 'Se revocará tu acceso a esta organización.' : 'Se revocará el acceso de ' + esc(person.nombre) + '.') +
      '</p><button class="danger" type="submit">Confirmar</button>', async () => {
        await api(orgApi() + '/integrantes/' + person.id_usuario, {method:'PUT', data:{rol:null}});
        await refreshOrganizations();
        await showWorkspace();
        toast('Pertenencia finalizada.');
      });
  });
}
function profile(target) {
  target.innerHTML = '<header class="page-header"><div><h1>Mi perfil</h1><p>Actualiza tu nombre y correo electrónico.</p></div></header>' +
    '<section class="card" style="max-width:580px"><form class="stack">' +
    '<label>Nombre<input name="nombre" required maxlength="150" value="' + esc(user.nombre) + '"></label>' +
    '<label>Correo electrónico<input type="email" name="correo" required maxlength="254" value="' + esc(user.correo_electronico) + '"></label>' +
    '<label>Contraseña actual<input type="password" name="contrasena" autocomplete="current-password">' +
    '<span class="muted micro">Requerida para cambiar el correo electrónico.</span></label>' +
    '<p class="error" role="alert"></p><div class="row end"><button class="primary" type="submit">Guardar cambios</button></div></form></section>' +
    '<section class="card" style="max-width:580px"><h2>Cambiar contraseña</h2><form id="change-password" class="stack">' +
    '<label>Contraseña actual<input type="password" name="actual" required autocomplete="current-password"></label>' +
    newPasswordFields() +
    '<p class="error" role="alert"></p><div class="row end"><button class="primary" type="submit">Enviar código</button></div></form></section>';
  if (orgData()?.rol === 'Miembro') {
    target.insertAdjacentHTML('beforeend', '<section class="card row space" style="max-width:580px"><div><h2>Organización activa</h2>' +
      '<p class="muted small">' + esc(orgData().nombre) + '</p></div><button class="danger" id="leave-org">Abandonar organización</button></section>');
    target.querySelector('#leave-org').onclick = () => modal('Abandonar organización',
      '<p>Se revocará tu acceso a esta organización.</p><button class="danger" type="submit">Confirmar</button>', async () => {
        await api(orgApi() + '/integrantes/' + user.id_usuario, {method:'PUT', data:{rol:null}});
        await refreshOrganizations();
        await goto('contratos');
        toast('Pertenencia finalizada.');
      });
  }
  formHandler(target.querySelector('form'), async form => {
    user = await api('/cuenta', {method:'PUT', data:Object.fromEntries(form)});
    await showWorkspace();
    toast('Perfil actualizado.');
  });
  const changePassword = target.querySelector('#change-password');
  formHandler(changePassword, async form => {
    const actual = form.get('actual');
    const nueva = confirmedPassword(form);
    const result = await api('/cuenta/contrasena/codigo', {method:'POST', data:{actual,nueva}});
    changePassword.reset();
    modal('Verifica el cambio de contraseña',
      '<p>Enviamos un código de seis dígitos a ' + esc(result.correo) + '.</p>' + mailLink() + codeInput +
      '<button class="primary" type="submit">Confirmar cambio</button>', async data => {
        await api('/cuenta/contrasena', {method:'PUT', data:{desafio:result.desafio, codigo:data.get('codigo')}});
        toast('Contraseña actualizada. Se cerraron tus otras sesiones.');
      });
  });
}

async function showWorkspace(stateFilter = '') {
  const target = shell();
  if (view === 'perfil') return profile(target);
  if (!selectedOrg) {
    target.innerHTML = '<header class="page-header"><div><h1>Organizaciones</h1><p>Crea una organización o acepta una invitación para comenzar.</p></div></header>' +
      '<section class="card">' + empty('Tu espacio de trabajo está vacío', 'Los contratos y los roles se asignan por organización.',
        '<button class="primary" id="empty-create-org">＋ Crear organización</button>') + '</section>';
    target.querySelector('#empty-create-org').onclick = createOrganization;
    return;
  }
  target.innerHTML = '<p class="help" role="status">Cargando…</p>';
  try {
    if (view === 'equipo') return await team(target);
    if (view === 'reportes') return await renderReports(target, {base:orgApi(), organization:orgData().nombre});
    if (contract) {
      return await renderContract(target, {
        base:'/organizaciones/' + contract.org + '/contratos/' + contract.id,
        orgBase:'/organizaciones/' + contract.org,
        goBack:() => goto('contratos'), open:id => openContract(contract.org,id),
      });
    }
    const currentView = view;
    const contracts = await api(orgApi() + '/contratos');
    if (!target.isConnected) return;
    if (currentView === 'inicio') dashboard(target, contracts);
    else contractList(target, contracts, stateFilter);
  } catch (error) {
    if (error.status === 401) { loginScreen(); return; }
    target.innerHTML = '<section class="card">' + empty('No se pudo abrir esta vista', error.message,
      '<button class="secondary" id="back-dash">Volver a contratos</button>') + '</section>';
    target.querySelector('#back-dash').onclick = () => operation(() => goto('contratos'));
  }
}
function membershipScreen(invitation) {
  const heading = 'Invitación a ' + invitation.organizacion;
  if (user?.correo_electronico !== invitation.correo) {
    const currentAccount = user
      ? '<p class="notice">Tienes una sesión abierta con ' + esc(user.correo_electronico) + '.</p>'
      : '';
    authLayout(heading, 'Invitación enviada a ' + invitation.correo + '.',
      '<div class="stack invite-options">' + currentAccount +
      '<button class="primary" id="invite-login">Iniciar sesión con el correo invitado</button>' +
      '<button class="secondary" id="invite-register">Crear cuenta con el correo invitado</button></div>');
    async function useInvitedAccount(register) {
      if (user) {
        await api('/cuenta/salir', {method:'POST'});
        user = null;
      }
      loginScreen(register, invitation);
    }
    app.querySelector('#invite-login').onclick = () => operation(() => useInvitedAccount(false));
    app.querySelector('#invite-register').onclick = () => operation(() => useInvitedAccount(true));
    return;
  }

  authLayout(heading, 'Aceptarás la invitación con ' + invitation.correo + '.',
    '<form class="stack"><p class="error" role="alert"></p><button class="primary" type="submit">Aceptar invitación</button></form>');
  formHandler(app.querySelector('form'), async () => {
    const joined = await api('/membresia/aceptar', {method:'POST', data:{token:membershipToken}});
    membershipToken = '';
    history.replaceState(null, '', '/');
    await refreshOrganizations(joined.id_organizacion);
    await goto('contratos');
    toast('Invitación aceptada.');
  });
}

async function openMembershipInvitation() {
  if (!membershipToken) {
    authLayout('Invitación de organización', 'Abre el enlace completo que recibiste por correo.',
      '<a class="button secondary" href="/">Ir a Quorum</a>');
    return;
  }
  try {
    const invitation = await api('/membresia/contexto', {method:'POST', data:{token:membershipToken}});
    try {
      user = await api('/cuenta');
    } catch (error) {
      if (error.status !== 401) throw error;
      user = null;
    }
    membershipScreen(invitation);
  } catch (error) {
    authLayout('Invitación no disponible', error.message,
      '<a class="button secondary" href="/">Ir a Quorum</a>');
  }
}
async function externalScreen() {
  const externalToken = location.hash.slice(1);
  if (!externalToken) {
    app.innerHTML = '<div class="topbar" style="background:var(--nav)">' + logo() + '</div><section class="content guest-content" id="workspace"></section>';
    const target = document.querySelector('#workspace');
    try {
      await renderContract(target, {base:'/externo', external:true});
    } catch (error) {
      authLayout('Acceso por invitación', 'Abre el enlace que recibiste por correo para verificar tu acceso.',
        '<p class="error">' + esc(error.message) + '</p>');
    }
    return;
  }
  authLayout('Verifica tu correo', 'Solicita el código de seis dígitos para acceder a tu contrato.',
    '<div class="row"><button class="secondary" id="send-code">Enviar código</button>' + mailLink() +
    '</div><p class="error" id="send-error" role="alert"></p>' +
    '<form class="stack"><label>Código de verificación<input name="codigo" inputmode="numeric" autocomplete="one-time-code" ' +
    'maxlength="6" required pattern="[0-9]{6}"></label><p class="error" role="alert"></p><button class="primary" type="submit">Verificar código</button></form>');
  const button = document.querySelector('#send-code');
  const form = app.querySelector('form');
  button.onclick = async () => {
    button.disabled = true;
    document.querySelector('#send-error').textContent = '';
    try {
      const result = await api('/externo/codigo', {method:'POST', data:{token:externalToken}});
      form.querySelector('input').focus();
      button.textContent = 'Reenviar código';
      mailFeedback(result, 'Código solicitado.');
    } catch (error) { document.querySelector('#send-error').textContent = error.message; }
    finally { button.disabled = false; }
  };
  formHandler(form, async data => {
    await api('/externo/verificar', {method:'POST', data:{token:externalToken,codigo:data.get('codigo')}});
    history.replaceState(history.state, '', location.pathname + location.search);
    await externalScreen();
  });
}
async function init() {
  if (location.pathname === '/externo') return externalScreen();
  if (location.pathname === '/invitacion') return openMembershipInvitation();
  try {
    user = await api('/cuenta');
    await refreshOrganizations(contract?.org || selectedOrg);
    await showWorkspace();
  } catch (error) {
    loginScreen();
    if (error.status !== 401) toast(error.message, true);
  }
}
window.addEventListener('popstate', event => {
  if (location.pathname === '/externo') return operation(externalScreen);
  const match = location.pathname.match(/^\/contratos\/(\d+)\/(\d+)$/);
  contract = match ? {org:Number(match[1]), id:Number(match[2])} : null;
  if (contract) { selectedOrg = contract.org; view = 'contratos'; }
  else view = event.state?.view || 'inicio';
  if (user) operation(showWorkspace);
});
api('/aplicacion').then(settings => {
  setMailMode(settings);
  passwordMin = settings.contrasena_minima ?? passwordMin;
  passwordMax = settings.contrasena_maxima ?? passwordMax;
}).catch(() => {}).then(init);

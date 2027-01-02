/* Material Master: the company's catalogue.
 *
 * Phase 1, reading: GET /materials/categories, GET /materials/items and
 * GET /materials/items/{id}, plus the same sign-in calls as the Notification Center.
 * Phase 2, changing: POST and PATCH /materials/items, activate and deactivate, POST and
 * PATCH /materials/categories. There is no delete, here or in the back end.
 * Phase 3, a material on a project, its quantities and its prices, is in projects.js.
 * Phase 4, uploading many at once from Excel or CSV, is in uploads.js.
 *
 * Rules this file keeps to (the same as ../notification-center/app.js):
 *  - No demo data. If the back end cannot be reached or refuses, the page says so.
 *  - Authentication is the back end's HttpOnly session cookie. The token the login reply
 *    also carries is ignored and nothing is kept in browser storage.
 *  - Every POST carries `X-Goxl-Csrf: 1`.
 *  - A 401 from any call clears the company's data and shows the sign-in card.
 *  - Nothing tells this page who holds `materials.manage`. The controls are offered, and a
 *    403 is believed: the page turns read only. The back end decides, never this page.
 *  - Text from the back end is only ever put on the page with textContent.
 */
'use strict';

const API = '/api/v1';
const PAGE = 25;            // rows per page; the back end allows up to 200
const MAX_PAGE = 200;
const TYPING_PAUSE = 300;   // ms to wait after a key press before searching

const state = {
  view: 'catalogue',        // or 'project' or 'upload'
  session: null,
  categories: new Map(),    // id -> { code, name }
  filters: {},              // what `items` was read with; the form may already say more
  items: [],
  next: null,               // the cursor the back end returned, or null at the end
  total: 0,
  loaded: false,            // whether `items` and `total` are a real answer
  busy: false,
  error: null,              // { message, retry }
  // Each new list read, detail read or sign-out takes a number. A reply that no longer
  // holds the latest number is dropped, so a slow old search never replaces a newer one
  // and nothing arrives on the page after signing out.
  listRun: 0,
  detailRun: 0,
  detailId: null,
  detailItem: null,         // the material in the detail view, as last read
  mayManage: true,          // until a 403 proves otherwise
  saving: false,            // one change at a time, whatever is clicked
  form: null,               // { item, brands, start } while the material form is open
  renaming: null,           // the id of the category being renamed
  categoriesFailed: false,
};

const $ = (id) => document.getElementById(id);

/* ---------- talking to the back end ---------- */

class Unauthenticated extends Error {}
class Forbidden extends Error {}
class NotFound extends Error {}
class Unreachable extends Error {}
/** 422: the back end refused the values. `fields` holds its reason per field, if it said. */
class Refused extends Error {
  constructor(message, fields = {}) {
    super(message);
    this.fields = fields;
  }
}
/** The session changed while a change was on its way; the page has already moved on. */
class Superseded extends Error {}

const UNREACHABLE = 'The back end could not be reached. Check that it is running, then try again.';

/** `body` is sent as JSON, or as it is when it is a FormData (a file). */
async function call(path, { method = 'GET', body } = {}) {
  const headers = { Accept: 'application/json' };
  const file = body instanceof FormData;    // the browser writes its Content-Type itself
  if (method !== 'GET') {
    headers['X-Goxl-Csrf'] = '1';
    if (body !== undefined && !file) headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch(API + path, {
      method,
      headers,
      credentials: 'same-origin',
      body: body === undefined || file ? body : JSON.stringify(body),
    });
  } catch (cause) {
    throw new Unreachable(UNREACHABLE, { cause });
  }
  if (res.status === 401) throw new Unauthenticated('Not signed in');
  if (res.status === 204) return null;
  // 502 and 504 come from the proxy in front of the back end, not from the back end.
  if (res.status === 502 || res.status === 504) throw new Unreachable(UNREACHABLE);
  let payload = null;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }
  if (!res.ok) {
    const detail = payload && typeof payload.detail === 'string' ? payload.detail : null;
    if (res.status === 403) throw new Forbidden(detail || 'Not allowed');
    if (res.status === 404) throw new NotFound(detail || 'Not found');
    if (res.status === 422) throw refusal(payload?.detail);
    throw new Error(detail || `The back end answered ${res.status}.`);
  }
  if (payload === null) throw new Error('The back end sent a reply this page cannot read.');
  return payload;
}

function refusal(detail) {
  if (Array.isArray(detail)) {       // the shape check: one entry per field
    const fields = {};
    for (const { loc, msg } of detail) fields[loc?.[1]] ??= msg;
    return new Refused('Some values were not accepted.', fields);
  }
  const text = typeof detail === 'string' ? detail : 'The values were not accepted.';
  if (/^item code .* is already used$/s.test(text)) {
    return new Refused(text, { item_code: 'This item code is already used by another material.' });
  }
  if (/^category code .* is already used$/s.test(text)) {
    return new Refused(text, { code: 'This category code is already used.' });
  }
  return new Refused(text);
}

const api = {
  session: () => call('/auth/session'),
  login: (identifier, password) =>
    call('/auth/login', { method: 'POST', body: { identifier, password } }),
  logout: () => call('/auth/logout', { method: 'POST' }),
  categories: () => call('/materials/categories'),
  items(filters, cursor, limit = PAGE) {
    const q = new URLSearchParams({ limit: String(limit) });
    for (const [name, value] of Object.entries({ ...filters, ...cursor })) {
      if (value) q.set(name, value);
    }
    return call(`/materials/items?${q}`);
  },
  item: (id) => call(`/materials/items/${encodeURIComponent(id)}`),
  createItem: (body) => call('/materials/items', { method: 'POST', body }),
  updateItem: (id, body) =>
    call(`/materials/items/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  setStatus: (id, action) =>           // 'activate' or 'deactivate'
    call(`/materials/items/${encodeURIComponent(id)}/${action}`, { method: 'POST' }),
  createCategory: (body) => call('/materials/categories', { method: 'POST', body }),
  renameCategory: (id, name) =>
    call(`/materials/categories/${encodeURIComponent(id)}`, { method: 'PATCH', body: { name } }),
};

/* ---------- drawing ---------- */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const NOTHING = '—';

function categoryLabel(id) {
  if (!id) return NOTHING;
  const found = state.categories.get(id);
  return found ? `${found.code} · ${found.name}` : 'Name not loaded';
}

function badge(status) {
  const known = { active: 'Active', inactive: 'Inactive' }[status];
  return el('span', `badge ${known ? status : 'inactive'}`, known ?? status);
}

function itemRow(item) {
  const tr = el('tr');
  const code = el('td', 'code');
  const open = el('button', 'link', item.item_code);
  open.type = 'button';
  open.title = 'View this material';
  open.addEventListener('click', () => openDetail(item.id, item.item_code));
  code.append(open);

  const desc = el('td', 'desc', item.description);
  if (item.specification) desc.append(el('div', 'spec', item.specification));

  tr.append(code, desc);
  for (const [label, value] of [
    ['Category', categoryLabel(item.category_id)],
    ['HSN code', item.hsn_code || NOTHING],
    ['Unit', item.uom],
    ['Approved brands', item.approved_brands.join(', ') || NOTHING],
  ]) {
    const td = el('td');
    td.dataset.label = label;
    td.append(el('span', '', value));
    tr.append(td);
  }
  const status = el('td');
  status.dataset.label = 'Status';
  status.append(badge(item.status));
  tr.append(status);
  return tr;
}

function readFilters() {
  return {
    search: $('fSearch').value.trim(),
    category_id: $('fCategory').value,
    status: $('fStatus').value,
  };
}

const anyIn = (filters) => Object.values(filters).some(Boolean);

function render() {
  $('rows').replaceChildren(...state.items.map(itemRow));
  $('tableWrap').hidden = !state.items.length;
  $('loading').hidden = !state.busy;
  $('refresh').disabled = state.busy;
  $('fClear').disabled = !anyIn(readFilters()) && !$('fSearch').value;

  $('listError').hidden = !state.error;
  $('listErrorText').textContent = state.error?.message ?? '';

  $('empty').hidden = !state.loaded || state.busy || state.items.length > 0;
  $('empty').textContent = anyIn(state.filters)
    ? 'No materials match these filters.'
    : 'This company has no materials in its catalogue yet.';

  $('more').hidden = !state.next;
  $('loadMore').disabled = state.busy;

  const noun = `${anyIn(state.filters) ? 'matching ' : ''}material${state.total === 1 ? '' : 's'}`;
  $('count').textContent = !state.loaded ? ''
    : state.items.length < state.total
      ? `${state.total} ${noun} · showing the first ${state.items.length}`
      : `${state.total} ${noun}`;
}

function renderCategoryChoices() {
  const select = $('fCategory');
  const chosen = select.value;
  const all = new Option('All categories', '');
  select.replaceChildren(all, ...[...state.categories].map(
    ([id]) => new Option(categoryLabel(id), id),
  ));
  // Keep the choice over a refresh, unless that category is no longer there.
  select.value = state.categories.has(chosen) ? chosen : '';
  renderCategoryRows();
}

/** Show or hide everything that changes something. */
function renderAccess() {
  const waiting = {                   // there is nothing to change yet
    detailActions: !state.detailItem, assign: !state.linesLoaded, lineEdit: !state.line,
    rDecide: state.report?.status !== 'checked',
  };
  for (const node of document.querySelectorAll('[data-manage]')) {
    node.hidden = !state.mayManage || Boolean(waiting[node.id]);
  }
  for (const note of document.querySelectorAll('.read-only')) note.hidden = state.mayManage;
  renderCategoryRows();
}

function say(id, message) {
  $(id).textContent = message;
}

function complain(id, message) {
  $(id).textContent = message;
  $(id).hidden = !message;
}

/* ---------- which part of the page is on screen ---------- */

/** 'catalogue' means the working page: whichever of its views is open. */
function show(name) {
  for (const id of ['connectCard', 'signinCard', 'deniedCard']) $(id).hidden = id !== name;
  const working = name === 'catalogue';
  $('views').hidden = !working;
  for (const id of ['catalogue', 'project', 'upload']) $(id).hidden = !working || state.view !== id;
  for (const button of document.querySelectorAll('[data-view]')) {
    button.setAttribute('aria-current', button.dataset.view === state.view ? 'page' : 'false');
  }
}

/** Forget everything that belongs to the company that was on screen. */
function wipe() {
  clearTimeout(typing);
  state.listRun += 1;
  Object.assign(state, {
    session: null, categories: new Map(), filters: {}, items: [], next: null, total: 0,
    loaded: false, busy: false, error: null, mayManage: true, categoriesFailed: false,
  });
  if ($('confirm').open) $('confirm').close('');
  closeForm();
  closeCategories();
  closeDetail();
  forgetProjects();
  forgetUploads();
  say('notice', '');
  $('filters').reset();
  $('categoryWarning').hidden = true;
  renderCategoryChoices();
  renderAccess();
  render();
}

function showSignedOut({ ended = false, unsaved = false } = {}) {
  wipe();
  $('signOut').hidden = true;
  $('whoami').textContent = 'not signed in';
  $('signinNote').textContent = ended
    ? `Your session has ended. ${unsaved ? 'Your last change was not saved. ' : ''}Sign in again to continue.`
    : 'Use your company account to see its materials.';
  show('signinCard');
}

function showDenied(err) {
  const session = state.session;
  wipe();
  state.session = session;
  if (err instanceof Forbidden) {
    $('deniedTitle').textContent = 'You do not have access to Material Master';
    $('deniedText').textContent =
      'Your account does not have permission to view materials. Ask your company’s Super Admin to give you access.';
  } else {
    // 404 on the list: the back end does not say whether the module is unlicensed,
    // switched off or not offered to this kind of company, so this page does not guess.
    $('deniedTitle').textContent = 'Material Master is not available for your company';
    $('deniedText').textContent =
      'It may not be part of your company’s licence, or it may be switched off. Your company’s Super Admin can check.';
  }
  show('deniedCard');
}

/* ---------- the list ---------- */

/** Read the first page for the filters on screen, or the page after the last one.
 *  `keep` reads back as many rows as are on screen now, so saving a change does not throw
 *  the person back to the first page. */
async function loadItems({ more = false, categories = false, keep = false } = {}) {
  if (more && (state.busy || !state.next)) return;
  if (!more) {
    clearTimeout(typing);     // this read already uses what was typed
    state.filters = readFilters();
  }
  const run = ++state.listRun;
  const retry = () => loadItems({ more, categories, keep });
  const size = keep ? Math.min(MAX_PAGE, Math.max(PAGE, state.items.length)) : PAGE;
  state.busy = true;
  state.error = null;
  render();
  try {
    if (categories) await loadCategories(run);
    if (run !== state.listRun) return;
    // The chosen category may have gone when the list of them was read again.
    if (categories) state.filters = readFilters();
    const page = await api.items(state.filters, more ? state.next : null, size);
    if (run !== state.listRun) return;
    state.items = more ? state.items.concat(page.items) : page.items;
    state.next = page.next;
    state.total = page.total;
    state.loaded = true;
    show('catalogue');
  } catch (err) {
    if (run !== state.listRun) return;
    if (err instanceof Unauthenticated) return showSignedOut({ ended: true });
    if (err instanceof Forbidden || err instanceof NotFound) return showDenied(err);
    if (!more) {
      // Rows from the previous filters must not stand under the new ones.
      Object.assign(state, { items: [], next: null, total: 0, loaded: false });
    }
    state.error = { message: err.message, retry };
    show('catalogue');
  } finally {
    if (run === state.listRun) {
      state.busy = false;
      render();
    }
  }
}

/** The list still works without category names, so only a refusal stops it. */
async function loadCategories(run) {
  try {
    const rows = await api.categories();
    if (run !== state.listRun) return;
    state.categories = new Map(rows.map((c) => [c.id, c]));
    state.categoriesFailed = false;
    renderCategoryChoices();
    $('categoryWarning').hidden = true;
  } catch (err) {
    if (err instanceof Unauthenticated || err instanceof Forbidden || err instanceof NotFound) throw err;
    if (run !== state.listRun) return;
    $('categoryWarning').textContent =
      `The category list could not be loaded, so it may be incomplete. ${err.message}`;
    $('categoryWarning').hidden = false;
    state.categoriesFailed = true;
    renderCategoryRows();
  }
}

let typing;

function searchSoon() {
  clearTimeout(typing);
  typing = setTimeout(() => loadItems(), TYPING_PAUSE);
  $('fClear').disabled = !$('fSearch').value && !anyIn(readFilters());
}

function clearFilters() {
  $('filters').reset();
  loadItems();
  $('fSearch').focus();
}

/* ---------- one material ---------- */

function when(iso) {
  const at = new Date(iso ?? NaN);
  return Number.isNaN(at.getTime()) ? NOTHING : at.toLocaleString();
}

function renderDetail(item) {
  state.detailItem = item;
  $('detailStatus').textContent = item.status === 'active' ? 'Deactivate' : 'Activate';
  renderAccess();
  $('detailTitle').textContent = item.item_code;
  const fields = [
    ['Description', item.description],
    ['Specification', item.specification || NOTHING],
    ['Category', categoryLabel(item.category_id)],
    ['HSN code', item.hsn_code || NOTHING],
    ['Unit of measurement', item.uom],
    ['Approved brands', item.approved_brands.join(', ') || NOTHING],
    ['Status', badge(item.status)],
    ['Added', when(item.created_at)],
    ['Last changed', when(item.updated_at)],
  ];
  $('detailFields').replaceChildren(...fields.flatMap(([name, value]) => {
    const dd = el('dd');
    dd.append(value);           // a string is added as text, never parsed as HTML
    return [el('dt', '', name), dd];
  }));
}

async function openDetail(id, code) {
  const run = ++state.detailRun;
  state.detailId = id;
  state.detailItem = null;
  say('notice', '');
  say('detailNotice', '');
  complain('detailActionError', '');
  renderAccess();
  $('detailTitle').textContent = code;
  $('detailFields').hidden = true;
  $('prices').hidden = true;
  forgetPrices();
  $('detailError').hidden = true;
  $('detailLoading').hidden = false;
  if (!$('detail').open) $('detail').showModal();
  try {
    const item = await api.item(id);
    if (run !== state.detailRun) return;
    renderDetail(item);
    $('detailFields').hidden = false;
    $('prices').hidden = false;
  } catch (err) {
    if (run !== state.detailRun) return;
    if (err instanceof Unauthenticated) return showSignedOut({ ended: true });
    if (err instanceof Forbidden) return showDenied(err);
    $('detailErrorText').textContent = err instanceof NotFound
      ? 'This material is no longer available.'
      : err.message;
    $('detailError').hidden = false;
  } finally {
    if (run === state.detailRun) $('detailLoading').hidden = true;
  }
}

function closeDetail() {
  if ($('detail').open) $('detail').close();
  forgetDetail();
}

function forgetDetail() {
  state.detailRun += 1;
  state.detailId = null;
  state.detailItem = null;
  forgetPrices();
  $('detailTitle').textContent = '';
  $('detailFields').replaceChildren();
}

/* ---------- changing something ---------- */

/** Send one change, but only as the person this page was loaded for. The cookie is shared
 *  by every window, so somebody may have signed in to another company next door; without
 *  this check the change would be written there. `before` reads whatever the change depends
 *  on: if that fails, nothing was sent. */
async function write(send, before) {
  const mine = state.session;
  const now = await api.session();
  if (state.session !== mine) throw new Superseded();
  if (now.user_id !== mine.user_id || now.org_id !== mine.org_id) {
    await start();
    say('notice', 'Somebody else signed in from another window, so your change was not saved.');
    throw new Superseded();
  }
  if (before) await before();
  if (state.session !== mine) throw new Superseded();
  let result;
  try {
    result = await send();
  } catch (err) {
    err.sent = true;
    throw err;
  }
  if (state.session !== mine) throw new Superseded();
  return result;
}

function setSaving(on) {
  state.saving = on;
  for (const button of document.querySelectorAll('[data-write]')) button.disabled = on;
  renderDecision();                   // an upload may have its own reason to stay locked
}

/** What to tell the person about a change that failed, or null when the page has already
 *  moved on by itself. */
function failure(err, missing) {
  if (err instanceof Superseded) return null;
  if (err instanceof Unauthenticated) {
    showSignedOut({ ended: true, unsaved: true });
    return null;
  }
  if (err instanceof Forbidden) {
    state.mayManage = false;
    renderAccess();
    return 'Your account does not have permission to change materials. Nothing was saved.';
  }
  if (err instanceof NotFound) return missing;
  if (err instanceof Unreachable) {
    return err.sent
      ? 'The back end stopped answering, so this may or may not have been saved. Check the list before trying again.'
      : `Nothing was saved. ${err.message}`;
  }
  return err.message;
}

/** Ask before something happens. Resolves to true only when the person says yes. */
function ask({ title, text, yes, no = 'Cancel' }) {
  const dialog = $('confirm');
  $('confirmTitle').textContent = title;
  $('confirmText').textContent = text;
  $('confirmYes').textContent = yes;
  $('confirmNo').textContent = no;
  dialog.returnValue = '';
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), { once: true });
  });
}

const askDiscard = () => ask({
  title: 'Discard your changes?',
  text: 'What you typed has not been saved.',
  yes: 'Discard',
  no: 'Keep editing',
});

/** The same clean-up the back end does: trimmed, and runs of spaces become one. */
const clean = (text) => text.trim().replace(/\s+/g, ' ');

/** One field's own problem, or undefined. The limits are the back end's. */
function problem(value, { label, max, required = false }) {
  if (required && !value) return `Enter the ${label}.`;
  if (value.length > max) return `Use at most ${max} characters. This has ${value.length}.`;
  return undefined;
}

/** Put each reason under its field and move to the first one. True if there was any. */
function showProblems(form, problems) {
  let first = null;
  for (const input of form.querySelectorAll('[data-field]')) {
    const why = problems[input.dataset.field] ?? '';
    input.setAttribute('aria-invalid', String(Boolean(why)));
    form.querySelector(`[id="${input.getAttribute('aria-describedby').split(' ').at(-1)}"]`)
      .textContent = why;
    if (why) first ??= input;
  }
  first?.focus();
  return Boolean(first);
}

/* ---------- adding and editing a material ---------- */

function openForm(item = null) {
  say('notice', '');
  $('formTitle').textContent = item ? `Edit ${item.item_code}` : 'Add material';
  $('formSave').textContent = item ? 'Save changes' : 'Add material';
  $('h_item_code').textContent = item
    ? 'The item code cannot be changed.'
    : 'Your own code, for example STL-001. It cannot be changed later.';
  $('m_item_code').readOnly = Boolean(item);

  const select = $('m_category_id');
  select.replaceChildren(new Option('No category', ''),
    ...[...state.categories.keys()].map((id) => new Option(categoryLabel(id), id)));
  // If the list of categories could not be read, the material still keeps the one it has.
  if (item?.category_id && !state.categories.has(item.category_id)) {
    select.append(new Option(categoryLabel(item.category_id), item.category_id));
  }

  for (const name of ['item_code', 'description', 'specification', 'category_id', 'uom', 'hsn_code']) {
    $(`m_${name}`).value = item?.[name] ?? '';
  }
  $('m_brand').value = '';
  state.form = { item, brands: [...(item?.approved_brands ?? [])], start: null };
  renderBrands();
  state.form.start = JSON.stringify(readForm());
  complain('formError', '');
  showProblems($('materialForm'), {});
  $('form').showModal();
  $(item ? 'm_description' : 'm_item_code').focus();
}

function readForm() {
  return {
    item_code: clean($('m_item_code').value),
    description: clean($('m_description').value),
    specification: clean($('m_specification').value) || null,
    category_id: $('m_category_id').value || null,
    uom: clean($('m_uom').value),
    hsn_code: $('m_hsn_code').value.trim() || null,
    approved_brands: state.form.brands,
  };
}

const formChanged = () => state.form !== null
  && (JSON.stringify(readForm()) !== state.form.start || clean($('m_brand').value) !== '');

function renderBrands() {
  $('brandList').replaceChildren(...state.form.brands.map((brand, at) => {
    const li = el('li', '', brand);
    const remove = el('button', '', '×');
    remove.type = 'button';
    remove.setAttribute('aria-label', `Remove ${brand}`);
    remove.addEventListener('click', () => {
      state.form.brands.splice(at, 1);
      renderBrands();
      $('m_brand').focus();
    });
    li.append(remove);
    return li;
  }));
}

/** Move what is typed in the brand box to the list. Returns the reason if it cannot. */
function takeBrand() {
  const brand = clean($('m_brand').value);
  if (!brand) return undefined;
  const { brands } = state.form;
  if (!brands.includes(brand)) {
    if (brands.length >= 20) return 'At most 20 brands. Remove one first.';
    const why = problem(brand, { label: 'brand', max: 120 });
    if (why) return why;
    brands.push(brand);
    renderBrands();
  }
  $('m_brand').value = '';
  return undefined;
}

function addBrand() {
  const why = takeBrand();
  $('e_approved_brands').textContent = why ?? '';
  $('m_brand').setAttribute('aria-invalid', String(Boolean(why)));
  $('m_brand').focus();
}

async function saveMaterial(event) {
  event.preventDefault();
  if (state.saving) return;
  const brandProblem = takeBrand();      // a brand typed but not yet added still counts
  const { item } = state.form;
  const values = readForm();
  complain('formError', '');
  if (showProblems($('materialForm'), {
    item_code: item ? undefined : problem(values.item_code, { label: 'item code', max: 40, required: true }),
    description: problem(values.description, { label: 'description', max: 300, required: true }),
    specification: problem(values.specification ?? '', { label: 'specification', max: 1000 }),
    uom: problem(values.uom, { label: 'unit of measurement', max: 16, required: true }),
    hsn_code: values.hsn_code && !/^[0-9]{1,8}$/.test(values.hsn_code)
      ? 'Use digits only, at most 8.' : undefined,
    approved_brands: brandProblem,
  })) return;

  let body = values;
  if (item) {
    // Only what this person changed, so a colleague's change to another field survives.
    const before = JSON.parse(state.form.start);
    body = Object.fromEntries(Object.entries(values).filter(
      ([name, value]) => JSON.stringify(value) !== JSON.stringify(before[name]),
    ));
    if (!Object.keys(body).length) {
      closeForm();
      say('detailNotice', 'There was nothing to save.');
      return;
    }
  }

  setSaving(true);
  $('formFields').disabled = true;
  $('formSave').textContent = 'Saving…';
  try {
    const saved = await write(() => (item ? api.updateItem(item.id, body) : api.createItem(body)));
    closeForm();
    if (item) {
      if (state.detailId === saved.id) renderDetail(saved);
      say('detailNotice', 'Changes saved.');
      reloadLists();
    } else {
      say('notice', `${saved.item_code} was added.`);
      await loadItems({ keep: true });
      if (state.loaded && !state.items.some((i) => i.id === saved.id)) {
        say('notice', `${saved.item_code} was added. It is not in the rows below: clear the filters or load more to see it.`);
      }
    }
  } catch (err) {
    $('formFields').disabled = false;    // before showing problems, so a field can take focus
    const message = failure(err, item
      ? 'Not saved: this material or its category is no longer available.'
      : 'Not saved: the category is no longer available. Refresh the list and try again.');
    if (message === null) return;
    if (err instanceof Refused && showProblems($('materialForm'), err.fields)) return;
    complain('formError', message);
    $('formError').focus();
  } finally {
    setSaving(false);
    $('formFields').disabled = false;
    if (state.form) $('formSave').textContent = item ? 'Save changes' : 'Add material';
  }
}

/** A material shows in the catalogue and, when one is open, in the project's list. */
function reloadLists() {
  loadItems({ keep: true });
  if (state.projectId) loadLines({ keep: true });
}

function closeForm() {
  if ($('form').open) $('form').close();
  state.form = null;
  $('materialForm').reset();
  $('brandList').replaceChildren();
}

async function leaveForm() {
  if (state.saving) return;
  if (formChanged() && !(await askDiscard())) return;
  closeForm();
}

/** Read the material again first: the form must start from what is stored now. */
async function editMaterial() {
  if (state.saving) return;
  const run = state.detailRun;
  say('detailNotice', '');
  complain('detailActionError', '');
  setSaving(true);
  try {
    const item = await api.item(state.detailId);
    if (run !== state.detailRun) return;
    renderDetail(item);
    openForm(item);
  } catch (err) {
    if (run !== state.detailRun) return;
    if (err instanceof Unauthenticated) return showSignedOut({ ended: true });
    if (err instanceof Forbidden) return showDenied(err);
    complain('detailActionError', err instanceof NotFound
      ? 'This material is no longer available.' : err.message);
  } finally {
    setSaving(false);
  }
}

/* ---------- switching a material off and on ---------- */

async function changeStatus() {
  const item = state.detailItem;
  if (state.saving || !item) return;
  const off = item.status === 'active';
  say('detailNotice', '');
  complain('detailActionError', '');
  const sure = await ask({
    title: `${off ? 'Deactivate' : 'Activate'} ${item.item_code}?`,
    text: off
      ? `${item.description}. It stays in the catalogue, marked inactive, and can be activated again.`
      : `${item.description}. It will be marked active again.`,
    yes: off ? 'Deactivate' : 'Activate',
  });
  if (!sure || state.saving || state.detailItem !== item) return;
  setSaving(true);
  try {
    const saved = await write(() => api.setStatus(item.id, off ? 'deactivate' : 'activate'));
    if (state.detailId === saved.id) {
      renderDetail(saved);
      say('detailNotice', `${saved.item_code} is now ${saved.status}.`);
    } else {
      say('notice', `${saved.item_code} is now ${saved.status}.`);
    }
    reloadLists();
  } catch (err) {
    const message = failure(err, 'Not changed: this material is no longer available.');
    if (message !== null) complain('detailActionError', message);
  } finally {
    setSaving(false);
  }
}

/* ---------- categories ---------- */

const CATEGORY = {
  code: { label: 'category code', max: 32, required: true },
  name: { label: 'category name', max: 120, required: true },
};

function openCategories() {
  say('notice', '');
  say('categoriesNotice', '');
  complain('categoriesError', '');
  showProblems($('categoryForm'), {});
  renderCategoryRows();
  $('categories').showModal();
}

function renderCategoryRows() {
  if (!state.mayManage) state.renaming = null;
  // Keep what is being typed when the list is drawn again underneath it.
  const typed = $('renameInput')?.value;
  $('categoryRows').replaceChildren(...[...state.categories.values()].map((c) => {
    const li = el('li');
    li.append(el('span', 'code', c.code));
    if (state.renaming === c.id) {
      li.append(renameForm(c, typed ?? c.name));
      return li;
    }
    const name = el('span', 'name', c.name);
    if (c.source === 'reference') name.append(' ', el('span', 'badge inactive', 'Reference'));
    li.append(name);
    if (state.mayManage) {
      const button = el('button', 'btn', 'Rename');
      button.type = 'button';
      button.dataset.write = '';
      button.disabled = state.saving;
      button.setAttribute('aria-label', `Rename ${c.code}`);
      button.addEventListener('click', () => startRename(c.id));
      li.append(button);
    }
    return li;
  }));
  $('categoriesEmpty').hidden = state.categories.size > 0;
  $('categoriesEmpty').textContent = state.categoriesFailed
    ? 'The category list could not be loaded. Close this and press Refresh.'
    : 'This company has no categories yet.';
}

function renameForm(category, value) {
  const form = el('form');
  form.noValidate = true;
  const field = el('div', 'fld');
  const input = el('input', 'in');
  input.id = 'renameInput';
  input.value = value;
  input.dataset.field = 'name';
  input.setAttribute('aria-label', `New name for ${category.code}`);
  input.setAttribute('aria-describedby', 'e_rename');
  const why = el('p', 'why');
  why.id = 'e_rename';
  field.append(input, why);
  const save = el('button', 'btn em', 'Save');
  save.type = 'submit';
  const cancel = el('button', 'btn', 'Cancel');
  cancel.type = 'button';
  for (const button of [save, cancel]) {
    button.dataset.write = '';
    button.disabled = state.saving;
  }
  cancel.addEventListener('click', () => endRename(category.id));
  form.append(field, save, cancel);
  form.addEventListener('submit', (e) => { e.preventDefault(); saveRename(category, form); });
  return form;
}

const renameChanged = () => state.renaming !== null
  && clean($('renameInput').value) !== state.categories.get(state.renaming)?.name;

async function startRename(id) {
  if (renameChanged() && !(await askDiscard())) return;
  state.renaming = null;
  renderCategoryRows();               // drops the old box, so its text is not carried over
  say('categoriesNotice', '');
  complain('categoriesError', '');
  state.renaming = id;
  renderCategoryRows();
  $('renameInput').select();
}

function endRename(id) {
  state.renaming = null;
  renderCategoryRows();
  const code = state.categories.get(id)?.code;
  [...$('categoryRows').querySelectorAll('button')]
    .find((b) => b.getAttribute('aria-label') === `Rename ${code}`)?.focus();
}

/** Save one category, then read the categories again so every drop-down follows. */
async function saveCategory(form, send, done) {
  setSaving(true);
  try {
    const saved = await write(send);
    state.categories.set(saved.id, saved);
    done(saved);
    renderCategoryChoices();
    loadItems({ categories: true, keep: true });
  } catch (err) {
    const message = failure(err, 'Not saved: this category is no longer available.');
    if (message === null) return;
    if (err instanceof Refused && showProblems(form, err.fields)) return;
    complain('categoriesError', message);
    $('categoriesError').focus();
  } finally {
    setSaving(false);
  }
}

async function addCategory(event) {
  event.preventDefault();
  if (state.saving) return;
  const form = $('categoryForm');
  const body = { code: clean($('c_code').value), name: clean($('c_name').value) };
  say('categoriesNotice', '');
  complain('categoriesError', '');
  if (showProblems(form, {
    code: problem(body.code, CATEGORY.code), name: problem(body.name, CATEGORY.name),
  })) return;
  await saveCategory(form, () => api.createCategory(body), (saved) => {
    form.reset();
    say('categoriesNotice', `${saved.code} was added.`);
    $('c_code').focus();
  });
}

async function saveRename(category, form) {
  if (state.saving) return;
  const name = clean($('renameInput').value);
  say('categoriesNotice', '');
  complain('categoriesError', '');
  if (showProblems(form, { name: problem(name, CATEGORY.name) })) return;
  if (name === category.name) return endRename(category.id);
  await saveCategory(form, () => api.renameCategory(category.id, name), (saved) => {
    setSaving(false);                 // so the Rename button can take the focus again
    endRename(category.id);
    say('categoriesNotice', `${saved.code} is now called ${saved.name}.`);
    // The material underneath may show this name.
    if (state.detailItem) renderDetail(state.detailItem);
  });
}

function closeCategories() {
  if ($('categories').open) $('categories').close();
  state.renaming = null;
  $('categoryForm').reset();
}

const categoriesChanged = () => $('categories').open
  && (renameChanged() || clean($('c_code').value) !== '' || clean($('c_name').value) !== '');

async function leaveCategories() {
  if (state.saving) return;
  if (categoriesChanged() && !(await askDiscard())) return;
  closeCategories();
}

/* ---------- signing in and out ---------- */

async function signIn(event) {
  event.preventDefault();
  $('signinError').hidden = true;
  $('signinBtn').disabled = true;
  try {
    await api.login($('identifier').value.trim(), $('password').value);
    $('password').value = '';
    await start();
  } catch (err) {
    $('signinError').textContent = err instanceof Unauthenticated
      ? 'Those credentials were not accepted.'
      : err.message;
    $('signinError').hidden = false;
  } finally {
    $('signinBtn').disabled = false;
  }
}

async function signOut() {
  $('signOut').disabled = true;
  try {
    await api.logout();
    showSignedOut();
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    // The cookie is HttpOnly, so only the back end can end the session. Saying "signed
    // out" here would leave the next person at this computer signed in as this one.
    wipe();
    $('connectError').textContent = `You are still signed in: signing out did not work. ${err.message}`;
    show('connectCard');
  } finally {
    $('signOut').disabled = false;
  }
}

async function start() {
  let session;
  try {
    session = await api.session();
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    wipe();
    $('connectError').textContent = err.message;
    show('connectCard');
    return;
  }
  wipe();
  state.session = session;
  $('signOut').hidden = false;
  $('whoami').textContent = `signed in · ${session.org_kind} company`;
  show('catalogue');
  // The suite names the project chosen in its top bar: then that project's own materials open.
  if (location.hash.length > 1) { state.projectId = location.hash.slice(1); openView('project'); }
  await loadItems({ categories: true });
}

/** The cookie is shared by every tab, so somebody may have signed in as another person,
 *  or out, elsewhere. Never leave one company's rows on screen under another's session. */
async function recheckSession() {
  const mine = state.session;
  if (document.hidden || !mine) return;
  try {
    const now = await api.session();
    if (state.session !== mine) return;
    if (now.user_id !== mine.user_id || now.org_id !== mine.org_id) await start();
  } catch (err) {
    if (err instanceof Unauthenticated && state.session === mine) showSignedOut({ ended: true });
  }
}

$('signinForm').addEventListener('submit', signIn);
$('signOut').addEventListener('click', signOut);
$('connectRetry').addEventListener('click', start);
$('deniedRetry').addEventListener('click', start);
$('refresh').addEventListener('click', () => loadItems({ categories: true }));
$('listRetry').addEventListener('click', () => state.error?.retry());
$('loadMore').addEventListener('click', () => loadItems({ more: true }));
$('filters').addEventListener('submit', (e) => { e.preventDefault(); loadItems(); });
$('fSearch').addEventListener('input', searchSoon);
$('fCategory').addEventListener('change', () => loadItems());
$('fStatus').addEventListener('change', () => loadItems());
$('fClear').addEventListener('click', clearFilters);
$('detailClose').addEventListener('click', closeDetail);
$('detailRetry').addEventListener('click', () => openDetail(state.detailId, $('detailTitle').textContent));
$('detail').addEventListener('close', forgetDetail);
$('detailEdit').addEventListener('click', editMaterial);
$('detailStatus').addEventListener('click', changeStatus);
$('addMaterial').addEventListener('click', () => openForm());
$('materialForm').addEventListener('submit', saveMaterial);
$('formCancel').addEventListener('click', leaveForm);
$('addBrand').addEventListener('click', addBrand);
$('m_brand').addEventListener('keydown', (e) => {
  if (e.key !== 'Enter' || !clean(e.target.value) || e.isComposing) return;
  e.preventDefault();                 // add the brand instead of saving the material
  addBrand();
});
// A problem is about the old value, so it goes as soon as the value is changed.
document.addEventListener('input', ({ target }) => {
  if (target.getAttribute('aria-invalid') !== 'true') return;
  target.setAttribute('aria-invalid', 'false');
  $(target.getAttribute('aria-describedby').split(' ').at(-1)).textContent = '';
});
$('openCategories').addEventListener('click', openCategories);
$('categoryForm').addEventListener('submit', addCategory);
$('categoriesClose').addEventListener('click', leaveCategories);
/** Escape is caught as a key press as well: browsers let a second Escape through
 *  whatever a `cancel` listener says, and that would throw the typing away. */
function guardEscape(id, leave) {
  $(id).addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    leave();
  });
  $(id).addEventListener('cancel', (e) => { e.preventDefault(); leave(); });
}
guardEscape('form', leaveForm);
guardEscape('categories', leaveCategories);
window.addEventListener('beforeunload', (e) => {
  if (formChanged() || categoriesChanged() || lineFormChanged()) e.preventDefault();
});
document.addEventListener('visibilitychange', recheckSession);
window.addEventListener('focus', recheckSession);    // two windows side by side
window.addEventListener('pageshow', (e) => { if (e.persisted) recheckSession(); });

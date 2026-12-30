/* Material Master, phase 1: the company's catalogue, read only.
 *
 * GET /materials/categories, GET /materials/items and GET /materials/items/{id}, plus the
 * same sign-in calls as the Notification Center screen. Nothing here writes to the
 * catalogue.
 *
 * Rules this file keeps to (the same as ../notification-center/app.js):
 *  - No demo data. If the back end cannot be reached or refuses, the page says so.
 *  - Authentication is the back end's HttpOnly session cookie. The token the login reply
 *    also carries is ignored and nothing is kept in browser storage.
 *  - Every POST carries `X-Goxl-Csrf: 1`.
 *  - A 401 from any call clears the company's data and shows the sign-in card.
 *  - Text from the back end is only ever put on the page with textContent.
 */
'use strict';

const API = '/api/v1';
const PAGE = 25;            // rows per page; the back end allows up to 200
const TYPING_PAUSE = 300;   // ms to wait after a key press before searching

const state = {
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
};

const $ = (id) => document.getElementById(id);

/* ---------- talking to the back end ---------- */

class Unauthenticated extends Error {}
class Forbidden extends Error {}
class NotFound extends Error {}

const UNREACHABLE = 'The back end could not be reached. Check that it is running, then try again.';

async function call(path, { method = 'GET', body } = {}) {
  const headers = { Accept: 'application/json' };
  if (method !== 'GET') {
    headers['X-Goxl-Csrf'] = '1';
    if (body !== undefined) headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch(API + path, {
      method,
      headers,
      credentials: 'same-origin',
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (cause) {
    throw new Error(UNREACHABLE, { cause });
  }
  if (res.status === 401) throw new Unauthenticated('Not signed in');
  if (res.status === 204) return null;
  // 502 and 504 come from the proxy in front of the back end, not from the back end.
  if (res.status === 502 || res.status === 504) throw new Error(UNREACHABLE);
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
    throw new Error(detail || `The back end answered ${res.status}.`);
  }
  if (payload === null) throw new Error('The back end sent a reply this page cannot read.');
  return payload;
}

const api = {
  session: () => call('/auth/session'),
  login: (identifier, password) =>
    call('/auth/login', { method: 'POST', body: { identifier, password } }),
  logout: () => call('/auth/logout', { method: 'POST' }),
  categories: () => call('/materials/categories'),
  items(filters, cursor) {
    const q = new URLSearchParams({ limit: String(PAGE) });
    for (const [name, value] of Object.entries({ ...filters, ...cursor })) {
      if (value) q.set(name, value);
    }
    return call(`/materials/items?${q}`);
  },
  item: (id) => call(`/materials/items/${encodeURIComponent(id)}`),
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
}

/* ---------- which part of the page is on screen ---------- */

function show(name) {
  for (const id of ['connectCard', 'signinCard', 'deniedCard', 'catalogue']) {
    $(id).hidden = id !== name;
  }
}

/** Forget everything that belongs to the company that was on screen. */
function wipe() {
  clearTimeout(typing);
  state.listRun += 1;
  Object.assign(state, {
    session: null, categories: new Map(), filters: {}, items: [], next: null, total: 0,
    loaded: false, busy: false, error: null,
  });
  closeDetail();
  $('filters').reset();
  $('categoryWarning').hidden = true;
  renderCategoryChoices();
  render();
}

function showSignedOut({ ended = false } = {}) {
  wipe();
  $('signOut').hidden = true;
  $('whoami').textContent = 'not signed in';
  $('signinNote').textContent = ended
    ? 'Your session has ended. Sign in again to continue.'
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

/** Read the first page for the filters on screen, or the page after the last one. */
async function loadItems({ more = false, categories = false } = {}) {
  if (more && (state.busy || !state.next)) return;
  if (!more) {
    clearTimeout(typing);     // this read already uses what was typed
    state.filters = readFilters();
  }
  const run = ++state.listRun;
  const retry = () => loadItems({ more, categories });
  state.busy = true;
  state.error = null;
  render();
  try {
    if (categories) await loadCategories(run);
    if (run !== state.listRun) return;
    // The chosen category may have gone when the list of them was read again.
    if (categories) state.filters = readFilters();
    const page = await api.items(state.filters, more ? state.next : null);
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
    renderCategoryChoices();
    $('categoryWarning').hidden = true;
  } catch (err) {
    if (err instanceof Unauthenticated || err instanceof Forbidden || err instanceof NotFound) throw err;
    if (run !== state.listRun) return;
    $('categoryWarning').textContent =
      `The category list could not be loaded, so it may be incomplete. ${err.message}`;
    $('categoryWarning').hidden = false;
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
  $('detailTitle').textContent = code;
  $('detailFields').hidden = true;
  $('detailError').hidden = true;
  $('detailLoading').hidden = false;
  if (!$('detail').open) $('detail').showModal();
  try {
    const item = await api.item(id);
    if (run !== state.detailRun) return;
    renderDetail(item);
    $('detailFields').hidden = false;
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
  $('detailTitle').textContent = '';
  $('detailFields').replaceChildren();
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
document.addEventListener('visibilitychange', recheckSession);
window.addEventListener('pageshow', (e) => { if (e.persisted) recheckSession(); });

start();

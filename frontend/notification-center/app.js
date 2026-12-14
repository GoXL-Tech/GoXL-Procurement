/* Notification Center — the signed-in person's inbox, read from the real back end.
 *
 * Scope (Phase 1): GET /notifications, GET /notifications/summary,
 * POST /notifications/{id}/read and POST /notifications/read-all. Nothing else.
 *
 * Rules this file keeps to:
 *  - There is no demo data anywhere. If the back end cannot be reached the page says so;
 *    it never shows invented alerts and never falls back to a local store.
 *  - Authentication is the back end's HttpOnly session cookie. Sign-in is a same-origin
 *    POST and the browser keeps the cookie; this page never reads, stores or copies the
 *    token the login reply also contains, so no credential is left where a script can
 *    reach it.
 *  - Every state-changing request carries `X-Goxl-Csrf: 1`, which is what the back end
 *    requires of a cookie-authenticated POST (identity/public.py).
 *  - Being signed out is a normal state, not an error: any 401 clears the list and shows
 *    the sign-in card.
 */
'use strict';

const API = '/api/v1';
const PAGE = 20;

const state = {
  items: [],          // what the back end has given us so far, in order
  next: null,         // the cursor it returned, or null when there is no more
  unread: 0,
  total: 0,
  unreadOnly: false,
  loading: false,
  signedIn: false,
};

const $ = (id) => document.getElementById(id);

/* ---------- talking to the back end ---------- */

class Unauthenticated extends Error {}

async function call(path, { method = 'GET', body } = {}) {
  const headers = { Accept: 'application/json' };
  if (method !== 'GET') {
    headers['X-Goxl-Csrf'] = '1';           // required for a cookie-authenticated write
    if (body !== undefined) headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch(API + path, {
      method,
      headers,
      credentials: 'same-origin',           // send the session cookie, nothing else
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (cause) {
    throw new Error('The back end could not be reached. Is it running on this origin?', { cause });
  }
  if (res.status === 401) throw new Unauthenticated('Not signed in');
  if (res.status === 204) return null;
  let payload = null;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }
  if (!res.ok) {
    const detail = payload && typeof payload.detail === 'string' ? payload.detail : null;
    throw new Error(detail || `The back end answered ${res.status}.`);
  }
  return payload;
}

const api = {
  inbox({ unreadOnly, cursor }) {
    const q = new URLSearchParams({ limit: String(PAGE) });
    if (unreadOnly) q.set('unread_only', 'true');
    if (cursor) {
      q.set('before', cursor.before);
      q.set('before_id', cursor.before_id);
    }
    return call(`/notifications?${q}`);
  },
  summary: () => call('/notifications/summary'),
  markRead: (id) => call(`/notifications/${encodeURIComponent(id)}/read`, { method: 'POST' }),
  markAllRead: () => call('/notifications/read-all', { method: 'POST' }),
  session: () => call('/auth/session'),
  login: (identifier, password) =>
    call('/auth/login', { method: 'POST', body: { identifier, password } }),
  logout: () => call('/auth/logout', { method: 'POST' }),
};

/* ---------- drawing ---------- */

function when(iso) {
  if (!iso) return '';
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  const mins = Math.round((Date.now() - at.getTime()) / 60000);
  const rough =
    mins < 1 ? 'just now'
      : mins < 60 ? `${mins} min ago`
        : mins < 60 * 24 ? `${Math.round(mins / 60)} h ago`
          : at.toLocaleDateString();
  return `${rough} · ${at.toLocaleString()}`;
}

function row(item) {
  const el = document.createElement('div');
  el.className = 'it-row' + (item.read ? '' : ' unread');
  el.dataset.id = item.id;

  const main = document.createElement('div');
  main.className = 'it-main';

  const title = document.createElement('div');
  title.className = 't';
  title.textContent = item.title;                    // textContent: never parsed as HTML
  main.appendChild(title);

  if (item.body) {
    const body = document.createElement('div');
    body.className = 'b';
    body.textContent = item.body;
    main.appendChild(body);
  }

  const meta = document.createElement('div');
  meta.className = 'it-meta';
  for (const bit of [item.source_module, item.event_type, when(item.created_at)]) {
    if (!bit) continue;
    const span = document.createElement('span');
    span.textContent = bit;
    meta.appendChild(span);
  }
  main.appendChild(meta);

  const act = document.createElement('div');
  act.className = 'it-act';
  const kind = document.createElement('span');
  kind.className = 'badge ' + (['info', 'action', 'alert'].includes(item.kind) ? item.kind : 'info');
  kind.textContent = item.kind;
  act.appendChild(kind);
  if (!item.read) {
    const btn = document.createElement('button');
    btn.className = 'btn';
    btn.textContent = 'Mark read';
    btn.addEventListener('click', () => markOne(item.id, btn));
    act.appendChild(btn);
  }

  el.append(main, act);
  return el;
}

function renderList() {
  const list = $('list');
  list.textContent = '';
  if (!state.items.length && !state.loading) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = state.unreadOnly
      ? 'Nothing unread.'
      : 'No alerts yet. Other modules write them as things happen.';
    list.appendChild(empty);
    return;
  }
  for (const item of state.items) list.appendChild(row(item));
}

function renderCounts() {
  $('kUnread').textContent = String(state.unread);
  $('kTotal').textContent = String(state.total);
  $('kLoaded').textContent = String(state.items.length);
  $('kMore').textContent = state.next ? 'more to load' : 'all loaded';

  const dot = $('bellDot');
  dot.textContent = state.unread > 99 ? '99+' : String(state.unread);
  dot.hidden = state.unread === 0;

  $('readAll').disabled = state.unread === 0;
  $('loadMore').hidden = !state.next;
}

function renderPopover() {
  const list = $('popList');
  list.textContent = '';
  const unread = state.items.filter((i) => !i.read).slice(0, 8);
  $('popCount').textContent = state.unread ? `· ${state.unread} unread` : '';
  if (!unread.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = state.unread
      ? 'Load more to see the rest.'
      : 'You are all caught up.';
    list.appendChild(empty);
    return;
  }
  for (const item of unread) {
    const btn = document.createElement('button');
    btn.className = 'it';
    btn.type = 'button';
    const strong = document.createElement('b');
    strong.textContent = item.title;
    const sub = document.createElement('div');
    sub.className = 'muted';
    sub.textContent = item.body ? item.body.slice(0, 90) : when(item.created_at);
    btn.append(strong, sub);
    btn.addEventListener('click', () => {
      closePopover();
      markOne(item.id);
      document.querySelector(`[data-id="${CSS.escape(item.id)}"]`)
        ?.scrollIntoView({ block: 'center' });
    });
    list.appendChild(btn);
  }
}

function render() {
  renderList();
  renderCounts();
  renderPopover();
}

function showError(message) {
  const box = $('listError');
  box.textContent = message;
  box.hidden = false;
}

function clearError() {
  $('listError').hidden = true;
}

function setLoading(on) {
  state.loading = on;
  $('loading').hidden = !on;
  $('refresh').disabled = on;
  $('loadMore').disabled = on;
}

/* ---------- signed in or not ---------- */

function showSignedOut() {
  state.signedIn = false;
  state.items = [];
  state.next = null;
  state.unread = 0;
  state.total = 0;
  $('inboxWrap').hidden = true;
  $('signinCard').hidden = false;
  $('signOut').hidden = true;
  $('whoami').textContent = 'not signed in';
  $('bellDot').hidden = true;
  closePopover();
  render();
}

function showSignedIn(session) {
  state.signedIn = true;
  $('signinCard').hidden = true;
  $('inboxWrap').hidden = false;
  $('signOut').hidden = false;
  $('whoami').textContent = session
    ? `signed in · ${session.org_kind} company`
    : 'signed in';
}

/* ---------- actions ---------- */

async function loadFirstPage() {
  clearError();
  setLoading(true);
  try {
    const [page, totals] = await Promise.all([
      api.inbox({ unreadOnly: state.unreadOnly }),
      api.summary(),
    ]);
    state.items = page.items;
    state.next = page.next;
    state.unread = totals.unread;
    state.total = totals.total;
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    state.items = [];
    state.next = null;
    showError(err.message);
  } finally {
    setLoading(false);
    render();
  }
}

async function loadMore() {
  if (!state.next || state.loading) return;
  clearError();
  setLoading(true);
  try {
    const page = await api.inbox({ unreadOnly: state.unreadOnly, cursor: state.next });
    const seen = new Set(state.items.map((i) => i.id));
    state.items = state.items.concat(page.items.filter((i) => !seen.has(i.id)));
    state.next = page.next;
    state.unread = page.unread;
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    showError(err.message);
  } finally {
    setLoading(false);
    render();
  }
}

async function markOne(id, button) {
  if (button) button.disabled = true;
  clearError();
  try {
    const updated = await api.markRead(id);
    const at = state.items.findIndex((i) => i.id === id);
    if (at !== -1) {
      if (state.unreadOnly) state.items.splice(at, 1);
      else state.items[at] = updated;
    }
    const totals = await api.summary();
    state.unread = totals.unread;
    state.total = totals.total;
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    if (button) button.disabled = false;
    showError(err.message);
  } finally {
    render();
  }
}

async function markAll() {
  $('readAll').disabled = true;
  clearError();
  try {
    await api.markAllRead();
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    showError(err.message);
    render();
    return;
  }
  // Read the inbox again rather than guessing: the back end is the only source of truth.
  await loadFirstPage();
}

async function signIn(event) {
  event.preventDefault();
  const error = $('signinError');
  error.hidden = true;
  $('signinBtn').disabled = true;
  try {
    // The reply also carries a bearer token. We deliberately ignore it: the browser
    // already holds the HttpOnly cookie, which no script can read.
    await api.login($('identifier').value.trim(), $('password').value);
    $('password').value = '';
    await start();
  } catch (err) {
    error.textContent = err instanceof Unauthenticated
      ? 'Those credentials were not accepted.'
      : err.message;
    error.hidden = false;
  } finally {
    $('signinBtn').disabled = false;
  }
}

async function signOut() {
  try {
    await api.logout();
  } catch {
    // Already gone as far as this page is concerned.
  }
  showSignedOut();
}

/* ---------- popover ---------- */

function closePopover() {
  $('bellPop').classList.remove('open');
  $('bellBtn').setAttribute('aria-expanded', 'false');
}

function togglePopover() {
  const open = $('bellPop').classList.toggle('open');
  $('bellBtn').setAttribute('aria-expanded', String(open));
}

/* ---------- start ---------- */

async function start() {
  try {
    const session = await api.session();
    showSignedIn(session);
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    // The back end is there but unhappy, or unreachable: say so, do not invent an inbox.
    showSignedIn(null);
    $('inboxWrap').hidden = false;
    showError(err.message);
    render();
    return;
  }
  await loadFirstPage();
}

$('signinForm').addEventListener('submit', signIn);
$('signOut').addEventListener('click', signOut);
$('refresh').addEventListener('click', loadFirstPage);
$('loadMore').addEventListener('click', loadMore);
$('readAll').addEventListener('click', markAll);
$('bellBtn').addEventListener('click', (e) => { e.stopPropagation(); togglePopover(); });
$('bellPop').addEventListener('click', (e) => e.stopPropagation());
document.addEventListener('click', closePopover);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closePopover(); });
$('unreadOnly').addEventListener('change', (e) => {
  state.unreadOnly = e.target.checked;
  loadFirstPage();
});

start();

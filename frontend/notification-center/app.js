/* Notification Center — read from the real back end, no demo data anywhere.
 *
 * Phase 1, "My alerts": GET /notifications, GET /notifications/summary,
 * POST /notifications/{id}/read and POST /notifications/read-all.
 *
 * Phase 2, "Reminder rules": GET /notifications/rules,
 * GET /notifications/rules/options and PUT /notifications/rules. The company's
 * settings, not one person's: every buyer user may read them, only a user holding
 * `notifications.setup` may save. The back end decides that, not this page.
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
 *  - The cookie is shared by every tab, so somebody else can be signed in without this tab
 *    knowing. Nothing is sent, and no reply is used, unless the session is still the
 *    person this page was loaded for (`stillMe`).
 */
'use strict';

const API = '/api/v1';
const PAGE = 20;        // inbox rows per page
const LOG_PAGE = 25;    // sent-log rows per page (the back end allows up to 200)
const NOTHING = '—';    // a figure that has not been read
const LOG_FILTERS = ['fStatus', 'fKind', 'fChannel', 'fRecipient', 'fReference', 'fFrom', 'fTo'];

const state = {
  session: null,      // who this page was loaded for: exactly what GET /auth/session said
  visit: 0,           // goes up whenever that person's data is wiped; see call()
  // "My alerts"
  items: [],          // what the back end has given us so far, in order
  next: null,         // the cursor it returned, or null when there is no more
  unread: 0,
  total: 0,
  unreadOnly: false,
  loading: false,
  signedIn: false,
  tab: 'inbox',
  // "Reminder rules"
  rules: null,        // exactly what GET /notifications/rules last returned
  options: null,      // exactly what GET /notifications/rules/options returned
  draft: null,        // what the form holds now; compared with `rules` to find changes
  rulesLoaded: false,
  maySave: true,      // until a 403 proves otherwise; the back end is the authority
  // "Upcoming events"
  events: [],         // exactly what GET /notifications/events last returned
  eventSummary: null,
  channelStatus: [],
  picked: new Set(),  // the keys the person ticked
  kindFilter: '',
  eventsLoaded: false,
  sending: false,
  maySend: true,      // until a 403 proves otherwise
  lastSend: null,     // the counts the back end reported, never anything guessed
  // "Sent log"
  log: [],            // the rows read so far, oldest page last
  logNext: null,      // the cursor the back end returned, or null at the end
  logCounters: null,
  dashboard: null,
  filters: {},        // exactly what was sent as query parameters
  logLoaded: false,
  logBusy: false,
};

const $ = (id) => document.getElementById(id);

/* ---------- talking to the back end ---------- */

class Unauthenticated extends Error {}
class Forbidden extends Error {}
class Unprocessable extends Error {}

/* Every request but the sign-in ones goes through here. A change asks who is signed in
   before it is sent; a read asks after its reply came, because a reply fetched with somebody
   else's cookie is somebody else's data. When the page has moved on to another person, the
   caller is left waiting for ever instead of being answered: nothing it would do next,
   its error message and its `finally` included, belongs on the new person's page. */
async function call(path, options = {}) {
  const visit = state.visit;
  const reading = (options.method ?? 'GET') === 'GET';
  try {
    if (!reading) await stillMe();
    if (visit === state.visit) {
      const reply = await request(path, options);
      if (reading) await stillMe();
      if (visit === state.visit) return reply;
    }
  } catch (err) {
    if (visit === state.visit) throw err;
  }
  return new Promise(() => {});
}

/* Is the session still the person on this page? If not, start again as the new one. */
async function stillMe() {
  const { session: mine, visit } = state;
  const now = await api.session();
  if (visit !== state.visit) return;
  if (mine && now.user_id === mine.user_id && now.org_id === mine.org_id) return;
  const unsaved = isDirty();
  start();
  if (mine) {
    notice('Somebody else signed in from another tab, so this page now shows their account.'
      + ` ${unsaved ? 'The changed rules were not saved.' : 'Nothing was changed or sent.'}`);
  }
}

async function request(path, { method = 'GET', body } = {}) {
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
    // 403: signed in, but not allowed to do this. 422: the back end refused the values.
    if (res.status === 403) throw new Forbidden(detail || 'Not allowed');
    if (res.status === 422) throw new Unprocessable(detail || 'The values were refused');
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
  deliveries: (filters, cursor) => {
    const q = new URLSearchParams({ limit: String(LOG_PAGE) });
    for (const [name, value] of Object.entries(filters ?? {})) {
      if (value) q.set(name, value);
    }
    if (cursor) {
      q.set('before', cursor.before);
      q.set('before_id', cursor.before_id);
    }
    return call(`/notifications/deliveries${q.toString() ? `?${q}` : ''}`);
  },
  dashboard: () => call('/notifications/dashboard'),
  events: (kinds) => {
    const q = new URLSearchParams();
    for (const kind of kinds ?? []) q.append('kind', kind);
    return call(`/notifications/events${q.toString() ? `?${q}` : ''}`);
  },
  eventsSummary: () => call('/notifications/events/summary'),
  channels: () => call('/notifications/channels'),
  send: (body) => call('/notifications/events/send', { method: 'POST', body }),
  rules: () => call('/notifications/rules'),
  ruleOptions: () => call('/notifications/rules/options'),
  saveRules: (body) => call('/notifications/rules', { method: 'PUT', body }),
  session: () => request('/auth/session'),
  login: (identifier, password) =>
    request('/auth/login', { method: 'POST', body: { identifier, password } }),
  logout: () => request('/auth/logout', { method: 'POST' }),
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

function notice(text) {
  $('notice').textContent = text;
  $('notice').hidden = !text;
}

/* Wipe everything that belongs to the person or the company, and drop what is still on its
   way for them. */
function forget() {
  state.visit += 1;
  state.session = null;
  notice('');
  // The callers these belonged to never come back to switch them off.
  setLoading(false);
  state.sending = false;
  state.logBusy = false;
  for (const id of ['eventsLoading', 'logLoading', 'rulesLoading']) $(id).hidden = true;
  state.signedIn = false;
  state.items = [];
  state.next = null;
  state.unread = 0;
  state.total = 0;
  // The rules belong to a company, so none of them survives signing out.
  state.rules = null;
  state.options = null;
  state.draft = null;
  state.rulesLoaded = false;
  state.maySave = true;
  state.events = [];
  state.eventSummary = null;
  state.channelStatus = [];
  state.picked = new Set();
  state.kindFilter = '';
  state.eventsLoaded = false;
  state.maySend = true;
  state.lastSend = null;
  state.log = [];
  state.logNext = null;
  state.logCounters = null;
  state.dashboard = null;
  state.filters = {};
  state.logLoaded = false;
  $('logBody').hidden = true;
  $('logError').hidden = true;
  $('rulesBody').hidden = true;
  $('eventsBody').hidden = true;
  $('resultCard').hidden = true;
  $('eventsError').hidden = true;
  // Wipe the company's own data out of the page, not just out of sight: the next person
  // to sign in on this machine must never see the last one's.
  for (const id of ['eventList', 'channelList', 'leadList', 'autoScanBox', 'upcomingList',
    'logList', 'resultCounts', 'resultNote', 'resultWhen', 'rulesSource', 'autoStrip', 'eventsSub',
    'logSub', 'eventsError', 'logError', 'listError']) {
    $(id).textContent = '';
  }
  for (const id of ['eTotal', 'eHigh', 'ePriority', 'dEvents', 'dHigh', 'dSentToday', 'dDay',
    'dSentTotal', 'dWaiting', 'dWaitingToday', 'dFailed', 'dFailedToday', 'dAuto', 'dAutoNote']) {
    $(id).textContent = NOTHING;
  }
  for (const id of LOG_FILTERS) $(id).value = '';
  $('kindFilter').replaceChildren(new Option('All types', ''));
  clearError();
  $('rulesReadOnly').hidden = true;
  clearRulesMessages();
  $('whoami').textContent = 'not signed in';
  closePopover();
  render();
}

/* `ended`: the session went away by itself, so the person has to be told why. */
function showSignedOut({ ended = state.session !== null } = {}) {
  const unsaved = isDirty();
  forget();
  $('signedIn').hidden = true;
  $('signinCard').hidden = false;
  $('signOut').hidden = true;
  if (ended) {
    notice(`Your session has ended. Please sign in again.${unsaved ? ' The changed rules were not saved.' : ''}`);
  }
}

function showSignedIn(session) {
  state.session = session;
  state.signedIn = true;
  $('signinCard').hidden = true;
  $('signedIn').hidden = false;
  $('signOut').hidden = false;
  $('whoami').textContent = session
    ? `signed in · ${session.org_kind} company`
    : 'signed in';
  showTab(state.tab);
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
    $('signinForm').reset();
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
  showSignedOut({ ended: false });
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

/* ======================================================================
 * Reminder rules (Phase 2)
 *
 * These are the **company's** settings, not one person's. Every buyer user may read
 * them; only a user holding `notifications.setup` may save. There is no endpoint that
 * tells this page which permissions the signed-in person holds, so the form is offered
 * and a 403 from the save is believed: the panel then turns read-only and says why.
 * The back end is the only thing that decides, and it refuses either way.
 * ====================================================================== */

/* The two things the back end returned, compared field by field. Only what really
   changed is sent, so a save never writes back a value this page merely displayed. */
function changedParts() {
  if (!state.rules || !state.draft) return {};
  const out = {};
  const flags = (name) => {
    const was = state.rules[name];
    const now = state.draft[name];
    const diff = {};
    for (const key of Object.keys(now)) if (now[key] !== was[key]) diff[key] = now[key];
    if (Object.keys(diff).length) out[name] = diff;
  };
  flags('events');
  flags('channels');
  const leads = {};
  for (const key of Object.keys(state.draft.lead_days)) {
    if (state.draft.lead_days[key] !== state.rules.lead_days[key]) {
      leads[key] = state.draft.lead_days[key];
    }
  }
  if (Object.keys(leads).length) out.lead_days = leads;
  if (state.draft.auto_scan !== state.rules.auto_scan) out.auto_scan = state.draft.auto_scan;
  return out;
}

const isDirty = () => Object.keys(changedParts()).length > 0;

/* The back end refuses a lead time outside 0..max_lead_days (422). The same rule is
   checked here so the person is told in place, before a pointless round trip — the
   back end still has the last word. */
function badLeads() {
  const max = state.options?.max_lead_days ?? 90;
  const bad = {};
  for (const [key, value] of Object.entries(state.draft?.lead_days ?? {})) {
    if (!Number.isInteger(value)) bad[key] = 'whole days, please';
    else if (value < 0 || value > max) bad[key] = `0 to ${max}`;
  }
  return bad;
}

function checkbox(id, label, { checked, disabled, note }) {
  const wrap = document.createElement('label');
  wrap.className = 'chk';
  const box = document.createElement('input');
  box.type = 'checkbox';
  box.id = id;
  box.checked = checked;
  box.disabled = Boolean(disabled);
  const text = document.createElement('span');
  text.className = 'lbl';
  text.textContent = label;
  if (note) {
    const small = document.createElement('span');
    small.className = 'note';
    small.textContent = note;
    text.appendChild(small);
  }
  wrap.append(box, text);
  return { wrap, box };
}

function renderRules() {
  const { rules, options, draft } = state;
  if (!rules || !options || !draft) return;
  const locked = !state.maySave;

  $('rulesSource').textContent = rules.source === 'company'
    ? `saved by this company${rules.updated_at ? ` · ${new Date(rules.updated_at).toLocaleString()}` : ''}`
    : 'never saved — these are the reference defaults';
  $('rulesReadOnly').hidden = !locked;

  // Events: every event type the back end supports, with its own label.
  const events = $('eventList');
  events.textContent = '';
  for (const { id, label } of options.events) {
    const { wrap, box } = checkbox(`ev-${id}`, label, {
      checked: draft.events[id] !== false,
      disabled: locked,
    });
    box.addEventListener('change', () => {
      draft.events[id] = box.checked;
      refreshRuleButtons();
    });
    events.appendChild(wrap);
  }

  // Channels: say plainly which of them actually delivers today.
  const delivering = options.channels.filter((c) => c.delivers).map((c) => c.label);
  $('channelHint').textContent = delivering.length
    ? `Only ${delivering.join(' and ')} delivers anything today. The others are remembered as a preference and send nothing — no provider is connected.`
    : 'No channel delivers anything today; each choice is only remembered.';
  const channels = $('channelList');
  channels.textContent = '';
  for (const { id, label, delivers } of options.channels) {
    const { wrap, box } = checkbox(`ch-${id}`, label, {
      checked: Boolean(draft.channels[id]),
      disabled: locked,
      note: delivers ? 'delivers now' : 'stored only — nothing is sent',
    });
    box.addEventListener('change', () => {
      draft.channels[id] = box.checked;
      refreshRuleButtons();
    });
    channels.appendChild(wrap);
  }

  // Lead times: how many days ahead a reminder starts.
  $('leadHint').textContent =
    `How early a reminder starts. ${0}–${options.max_lead_days} days, whole days.`;
  const leads = $('leadList');
  leads.textContent = '';
  for (const { id, label } of options.lead_days) {
    const box = document.createElement('label');
    box.className = 'lead';
    const name = document.createElement('span');
    name.textContent = label;
    const input = document.createElement('input');
    input.type = 'number';
    input.id = `ld-${id}`;
    input.min = '0';
    input.max = String(options.max_lead_days);
    input.step = '1';
    input.value = String(draft.lead_days[id]);
    input.disabled = locked;
    const why = document.createElement('span');
    why.className = 'why';
    why.id = `why-${id}`;
    input.addEventListener('input', () => {
      // An empty or half-typed box is not a number yet; keep it out of the draft as NaN
      // so it cannot be saved by accident.
      draft.lead_days[id] = input.value.trim() === '' ? NaN : Number(input.value);
      refreshRuleButtons();
    });
    box.append(name, input, why);
    leads.appendChild(box);
  }

  // Automatic scanning: the setting, and what really happens.
  const auto = $('autoScanBox');
  auto.textContent = '';
  const running = options.automatic_reminders_run === true;
  const { wrap, box } = checkbox('auto-scan', 'Automatic reminders', {
    checked: Boolean(draft.auto_scan),
    disabled: locked,
    note: running
      ? 'due reminders go out every day at 9:00 AM India time, and vendors are reminded about expiring certificates'
      : 'reminds your vendors daily about their expiring certificates',
  });
  box.addEventListener('change', () => {
    draft.auto_scan = box.checked;
    refreshRuleButtons();
  });
  auto.appendChild(wrap);
  if (!running) {
    const warn = document.createElement('p');
    warn.className = 'hint warn';
    warn.textContent =
      'Your company\'s own reminders are not sent automatically yet: a person presses send.'
      + ' This setting only controls the certificate reminders to your vendors.';
    auto.appendChild(warn);
  }

  $('rulesFoot').textContent = locked
    ? 'These rules belong to the company. You may read them; changing them needs the'
      + ' notifications.setup permission, which a Super Admin holds.'
    : 'These rules belong to the whole company: a change here affects everyone in it,'
      + ' not just you.';

  refreshRuleButtons();
}

function refreshRuleButtons() {
  const bad = badLeads();
  for (const { id } of state.options?.lead_days ?? []) {
    const input = $(`ld-${id}`);
    const why = $(`why-${id}`);
    if (!input || !why) continue;
    input.classList.toggle('bad', Boolean(bad[id]));
    why.textContent = bad[id] ?? '';
  }
  const dirty = isDirty();
  const broken = Object.keys(bad).length > 0;
  $('saveRules').disabled = !dirty || broken || !state.maySave;
  $('discardRules').disabled = !dirty;
  $('dirtyNote').textContent = broken
    ? 'Fix the lead times above before saving.'
    : dirty
      ? 'Unsaved changes.'
      : 'No unsaved changes.';
}

function draftFrom(rules) {
  return {
    events: { ...rules.events },
    channels: { ...rules.channels },
    lead_days: { ...rules.lead_days },
    auto_scan: rules.auto_scan,
  };
}

function rulesMessage(text, kind) {
  const box = kind === 'ok' ? $('rulesOk') : $('rulesError');
  const other = kind === 'ok' ? $('rulesError') : $('rulesOk');
  other.hidden = true;
  box.textContent = text;
  box.hidden = false;
}

function clearRulesMessages() {
  $('rulesOk').hidden = true;
  $('rulesError').hidden = true;
}

async function loadRules({ quiet = false } = {}) {
  if (!quiet) clearRulesMessages();
  $('rulesLoading').hidden = false;
  try {
    const [rules, options] = await Promise.all([api.rules(), api.ruleOptions()]);
    state.rules = rules;
    state.options = options;
    state.draft = draftFrom(rules);
    state.rulesLoaded = true;
    $('rulesBody').hidden = false;
    renderRules();
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    state.rulesLoaded = false;
    $('rulesBody').hidden = true;
    rulesMessage(
      err instanceof Forbidden
        ? 'This company\u2019s reminder rules are not available to your account.'
        : err.message,
      'error',
    );
  } finally {
    $('rulesLoading').hidden = true;
  }
}

function discardRules() {
  if (!state.rules) return;
  state.draft = draftFrom(state.rules);
  clearRulesMessages();
  renderRules();
}

async function saveRules() {
  const changed = changedParts();
  if (!Object.keys(changed).length) return;
  $('saveRules').disabled = true;
  clearRulesMessages();
  try {
    const saved = await api.saveRules(changed);
    // Trust what came back, not what was typed: the reply is the new truth.
    state.rules = saved;
    state.draft = draftFrom(saved);
    renderRules();
    const names = { events: 'events', channels: 'channels', lead_days: 'lead times',
      auto_scan: 'automatic scanning' };
    const parts = Object.keys(changed).map((k) => names[k]);
    const listed = parts.length > 1
      ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
      : parts[0];
    rulesMessage(`Saved. The company's ${listed} are now in force for everyone in it.`, 'ok');
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    if (err instanceof Forbidden) {
      // Signed in, but not allowed. Stop offering a save that cannot work.
      state.maySave = false;
      discardRules();
      rulesMessage(
        'You may read these rules but not change them: that needs the'
        + ' notifications.setup permission, which a Super Admin holds. Your changes have'
        + ' been discarded and nothing was saved.',
        'error',
      );
      return;
    }
    if (err instanceof Unprocessable) {
      rulesMessage(`The back end refused the change: ${err.message}. Nothing was saved.`, 'error');
      refreshRuleButtons();
      return;
    }
    rulesMessage(`${err.message} Nothing was saved.`, 'error');
    refreshRuleButtons();
  }
}

/* ======================================================================
 * Upcoming events, and sending the reminders (Phase 3)
 *
 * The Notification Center works this list out when asked, from each owning module's own
 * data. Nothing is stored here and nothing is carried over between visits, so the list is
 * re-read after every send rather than patched in place.
 *
 * Reading is open to any buyer user. Sending needs `notifications.send`; as with the
 * rules, no endpoint says who holds it, so a 403 from the send is believed.
 * ====================================================================== */

const PRIORITY_ORDER = { high: 0, medium: 1, low: 2 };

/* A reference a person can use (an item code, a bill number) is worth showing; a bare
   internal id identifies nothing to the reader, so it is left out rather than printed.
   Used by both the upcoming-events list and the sent log, so the rule is one rule. */
const OPAQUE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const readableReference = (ref) => (ref && !OPAQUE_ID.test(ref) ? ref : null);

function shown() {
  return state.kindFilter
    ? state.events.filter((e) => e.kind === state.kindFilter)
    : state.events;
}

function pickedShown() {
  return shown().filter((e) => state.picked.has(e.key));
}

function dueText(iso) {
  if (!iso) return '';
  const due = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(due.getTime())) return iso;
  const days = Math.round((due - new Date().setHours(0, 0, 0, 0)) / 86400000);
  const when = days === 0 ? 'today'
    : days === 1 ? 'tomorrow'
      : days > 0 ? `in ${days} days`
        : `${-days} day${days === -1 ? '' : 's'} ago`;
  return `due ${when} · ${due.toLocaleDateString()}`;
}

function eventRow(event) {
  const row = document.createElement('div');
  row.className = 'ev' + (state.picked.has(event.key) ? ' picked' : '');

  const tick = document.createElement('input');
  tick.type = 'checkbox';
  tick.checked = state.picked.has(event.key);
  tick.disabled = !state.maySend;
  tick.setAttribute('aria-label', `Select ${event.title}`);
  tick.addEventListener('change', () => {
    if (tick.checked) state.picked.add(event.key);
    else state.picked.delete(event.key);
    renderEvents();
  });

  const main = document.createElement('div');
  main.className = 'ev-main';
  const title = document.createElement('div');
  title.className = 't';
  title.textContent = event.title;
  const message = document.createElement('div');
  message.className = 'm';
  message.textContent = event.message;
  main.append(title, message);

  const meta = document.createElement('div');
  meta.className = 'ev-meta';
  const type = document.createElement('span');
  type.className = 'pill';
  type.textContent = event.label;
  meta.appendChild(type);
  if (event.project) {
    const project = document.createElement('span');
    project.className = 'pill';
    project.textContent = event.project;
    meta.appendChild(project);
  }
  if (readableReference(event.reference)) {
    const reference = document.createElement('span');
    reference.className = 'pill';
    reference.textContent = event.reference;
    meta.appendChild(reference);
  }
  // Who it is for, as the owning module named them.
  for (const who of event.recipients ?? []) {
    const pill = document.createElement('span');
    pill.className = 'pill';
    pill.textContent = who.name ? `${who.kind}: ${who.name}` : `${who.kind}: ${who.id}`;
    meta.appendChild(pill);
  }
  // The channels the company allows for it, marked by what each really does.
  for (const channel of event.channels ?? []) {
    const status = state.channelStatus.find((c) => c.id === channel);
    const pill = document.createElement('span');
    pill.className = 'pill ch' + (status && status.delivers ? '' : ' dead');
    pill.textContent = status && status.delivers
      ? `${channel} · delivers`
      : `${channel} · no provider`;
    meta.appendChild(pill);
  }
  main.appendChild(meta);

  const side = document.createElement('div');
  side.className = 'ev-side';
  const priority = document.createElement('span');
  priority.className = `badge ${['high', 'medium', 'low'].includes(event.priority) ? event.priority : 'low'}`;
  priority.textContent = event.priority;
  side.appendChild(priority);
  if (event.due_date) {
    const due = document.createElement('span');
    due.className = 'due';
    due.textContent = dueText(event.due_date);
    side.appendChild(due);
  }

  row.append(tick, main, side);
  return row;
}

function renderKindFilter() {
  const select = $('kindFilter');
  const labels = new Map();
  for (const event of state.events) labels.set(event.kind, event.label);
  const counts = state.eventSummary?.by_kind ?? {};
  const wanted = [...labels.keys()].sort((a, b) => labels.get(a).localeCompare(labels.get(b)));
  const current = state.kindFilter;
  select.textContent = '';
  const all = document.createElement('option');
  all.value = '';
  all.textContent = `All types (${state.events.length})`;
  select.appendChild(all);
  for (const kind of wanted) {
    const option = document.createElement('option');
    option.value = kind;
    option.textContent = `${labels.get(kind)} (${counts[kind] ?? state.events.filter((e) => e.kind === kind).length})`;
    select.appendChild(option);
  }
  // A filter whose type no longer has anything is dropped rather than left stuck.
  select.value = wanted.includes(current) ? current : '';
  state.kindFilter = select.value;
}

function renderEvents() {
  const list = shown();
  const summary = state.eventSummary;

  $('eTotal').textContent = String(summary ? summary.total : state.events.length);
  const byPriority = summary?.by_priority ?? { high: 0, medium: 0, low: 0 };
  $('eHigh').textContent = `${byPriority.high ?? 0} high priority`;
  $('ePriority').textContent =
    `${byPriority.high ?? 0} · ${byPriority.medium ?? 0} · ${byPriority.low ?? 0}`;
  $('eSelected').textContent = String(pickedShown().length);

  $('eventsSub').textContent = state.kindFilter
    ? `${list.length} of ${state.events.length} shown`
    : `${state.events.length} right now`;

  const holder = $('upcomingList');
  holder.textContent = '';
  if (!list.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = state.events.length
      ? 'Nothing of that type needs a reminder right now.'
      : 'Nothing needs a reminder right now.';
    if (!state.events.length) {
      // Always true and easy to forget, so say it rather than leave a blank list to explain
      // itself: an event type switched off in the rules never reaches this list.
      const hint = document.createElement('div');
      hint.className = 'muted sm';
      hint.style.marginTop = '6px';
      hint.textContent = 'An event type switched off under Reminder rules never appears here.';
      empty.appendChild(hint);
    }
    holder.appendChild(empty);
  } else {
    for (const event of list) holder.appendChild(eventRow(event));
  }

  const picked = pickedShown().length;
  const everyShownPicked = list.length > 0 && picked === list.length;
  $('selectAll').checked = everyShownPicked;
  $('selectAll').indeterminate = picked > 0 && !everyShownPicked;
  $('selectAll').disabled = !list.length || !state.maySend;

  const busy = state.sending;
  $('sendSelected').disabled = busy || !state.maySend || picked === 0;
  $('sendAll').disabled = busy || !state.maySend || list.length === 0;
  $('sendSelected').textContent = picked ? `Send selected (${picked})` : 'Send selected';
  $('sendAll').textContent = state.kindFilter && list.length !== state.events.length
    ? `Send all shown (${list.length})`
    : 'Send all';
  $('sendNote').textContent = busy
    ? 'Sending…'
    : !state.maySend
      ? 'Sending needs the notifications.send permission.'
      : 'A reminder already sent today is not sent again.';
}

function renderChannelStrip() {
  const live = state.channelStatus.filter((c) => c.delivers);
  const dead = state.channelStatus.filter((c) => !c.delivers);
  const strip = $('channelStrip');
  strip.textContent = '';
  const b = document.createElement('b');
  b.textContent = live.length
    ? `${live.map((c) => c.label).join(', ')} really delivers.`
    : 'No channel delivers anything today.';
  strip.appendChild(b);
  if (dead.length) {
    strip.append(
      ` ${dead.map((c) => c.label).join(', ')}: no provider is connected, so a reminder on`
      + ' those is recorded as waiting and nothing is sent.',
    );
  }
}

function renderSourceGap() {
  const missing = state.eventSummary?.event_types_without_a_source ?? [];
  const box = $('sourceGap');
  if (!missing.length) {
    box.hidden = true;
    return;
  }
  box.className = 'note gap';
  box.textContent =
    `${missing.length} event type${missing.length === 1 ? '' : 's'} can never appear here yet,`
    + ` because no module supplies ${missing.length === 1 ? 'it' : 'them'}: ${missing.join(', ')}.`;
  box.hidden = false;
}

function eventsMessage(text) {
  $('eventsError').textContent = text;
  $('eventsError').hidden = false;
}

async function loadEvents({ keepPicked = false } = {}) {
  $('eventsError').hidden = true;
  $('eventsLoading').hidden = false;
  try {
    const [events, summary, channels] = await Promise.all([
      api.events(),
      api.eventsSummary(),
      api.channels(),
    ]);
    state.events = [...events].sort((a, b) =>
      (PRIORITY_ORDER[a.priority] ?? 9) - (PRIORITY_ORDER[b.priority] ?? 9)
      || String(a.due_date ?? '').localeCompare(String(b.due_date ?? ''))
      || a.key.localeCompare(b.key));
    state.eventSummary = summary;
    state.channelStatus = channels;
    // A key that is no longer offered cannot stay selected.
    const live = new Set(state.events.map((e) => e.key));
    state.picked = new Set(
      keepPicked ? [...state.picked].filter((k) => live.has(k)) : [],
    );
    state.eventsLoaded = true;
    $('eventsBody').hidden = false;
    renderChannelStrip();
    renderSourceGap();
    renderKindFilter();
    renderEvents();
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    state.eventsLoaded = false;
    $('eventsBody').hidden = true;
    eventsMessage(err instanceof Forbidden
      ? 'These reminders are not available to your account.'
      : err.message);
  } finally {
    $('eventsLoading').hidden = true;
  }
}

function renderResult(result) {
  $('resultCard').hidden = false;
  $('resultWhen').textContent = new Date().toLocaleTimeString();
  const counts = $('resultCounts');
  counts.textContent = '';
  // Exactly the numbers the back end reported, under its own names.
  const tiles = [
    ['Events', result.events, ''],
    ['Sent', result.sent, 'good'],
    ['Waiting for a provider', result.pending_provider, 'wait'],
    ['Failed', result.failed, 'bad'],
    ['Already sent today', result.skipped, ''],
    ['Attempts exhausted', result.attempts_exhausted, result.attempts_exhausted ? 'bad' : ''],
  ];
  for (const [label, value, kind] of tiles) {
    const tile = document.createElement('div');
    tile.className = `count${kind ? ` ${kind}` : ''}`;
    const number = document.createElement('b');
    number.textContent = String(value ?? 0);
    const name = document.createElement('span');
    name.textContent = label;
    tile.append(number, name);
    counts.appendChild(tile);
  }
  $('resultNote').textContent = result.note ?? '';
}

async function sendReminders(which) {
  if (state.sending || !state.maySend) return;
  const list = shown();
  if (!list.length) return;
  const body = which === 'selected'
    ? { keys: pickedShown().map((e) => e.key) }
    : state.kindFilter ? { kinds: [state.kindFilter] } : {};
  if (which === 'selected' && !body.keys.length) return;

  state.sending = true;              // no second submission while one is in flight
  renderEvents();
  $('eventsError').hidden = true;
  try {
    const result = await api.send(body);
    state.lastSend = result;
    renderResult(result);
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    if (err instanceof Forbidden) {
      state.maySend = false;
      state.picked = new Set();
      eventsMessage(
        'You may see what needs a reminder but not send one: that needs the'
        + ' notifications.send permission. Nothing was sent.',
      );
      return;
    }
    eventsMessage(`${err.message} Nothing was sent.`);
    return;
  } finally {
    state.sending = false;
    renderEvents();
  }
  // Read the list again: what is still outstanding is the back end's to say, not ours.
  await loadEvents();
  // The send has just written to the log and moved the counters; if the Sent log has been
  // opened, it must not keep showing what was true before.
  if (state.logLoaded) await loadLog();
}

/* ======================================================================
 * Sent log and the dashboard counters (Phase 4)
 *
 * What really went out, and what did not. The three outcomes are kept apart everywhere:
 *
 *   sent               it really went out (today that means the in-app inbox)
 *   pending_provider   the company wants that channel but no provider is connected,
 *                      so NOTHING was sent. Never shown or counted as delivered.
 *   failed             it was tried and did not work; the reason is shown
 *
 * Both reads are open to any buyer user and return that company's rows only; the database
 * enforces the same thing again.
 * ====================================================================== */

const STATUS_WORDS = {
  sent: 'Sent',
  pending_provider: 'Waiting for a provider',
  failed: 'Failed',
};

function when(iso) {
  if (!iso) return '';
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? '' : at.toLocaleString();
}

function deliveryRow(row) {
  const el = document.createElement('div');
  el.className = 'dl';

  const main = document.createElement('div');
  main.className = 'dl-main';
  const title = document.createElement('div');
  title.className = 't';
  title.textContent = row.title;
  main.appendChild(title);
  if (row.message) {
    const message = document.createElement('div');
    message.className = 'm';
    message.textContent = row.message;
    main.appendChild(message);
  }

  const meta = document.createElement('div');
  meta.className = 'dl-meta';
  const bits = [
    row.event_label || row.event_kind,
    row.recipient
      ? (row.recipient.name
        ? `${row.recipient.kind}: ${row.recipient.name}`
        : `${row.recipient.kind}: ${row.recipient.id}`)
      : null,
    row.channel,
    row.project,
    readableReference(row.reference),
    row.attempts > 1 ? `${row.attempts} attempts` : '1 attempt',
  ];
  for (const bit of bits) {
    if (!bit) continue;
    const pill = document.createElement('span');
    pill.className = 'pill';
    pill.textContent = bit;
    meta.appendChild(pill);
  }
  main.appendChild(meta);

  // Why it failed, or why nothing was sent. The back end tells the two apart, so this does.
  const reason = row.failure_reason ?? row.waiting_reason;
  if (reason) {
    const why = document.createElement('div');
    why.className = `dl-why ${row.status === 'failed' ? 'failed' : 'waiting'}`;
    why.textContent = reason;
    main.appendChild(why);
  }

  const side = document.createElement('div');
  side.className = 'dl-side';
  const status = document.createElement('span');
  status.className = `badge ${row.status in STATUS_WORDS ? row.status : 'failed'}`;
  status.textContent = STATUS_WORDS[row.status] ?? row.status;
  side.appendChild(status);
  const at = document.createElement('span');
  at.className = 'when';
  at.textContent = when(row.sent_at);
  side.appendChild(at);

  el.append(main, side);
  return el;
}

function renderDashboard() {
  const d = state.dashboard;
  if (!d) return;
  $('dEvents').textContent = String(d.events_needing_reminders ?? 0);
  $('dHigh').textContent = `${d.high_priority ?? 0} high priority`;
  $('dSentToday').textContent = String(d.sent_today ?? 0);
  // "Today" is the back end's business day, in its own timezone, not the browser's.
  $('dDay').textContent = d.day ? `${d.day.date} · ${d.day.timezone}` : 'today';
  $('dSentTotal').textContent = String(d.total_sent ?? 0);

  const not = d.not_delivered ?? {};
  $('dWaiting').textContent = String(not.pending_provider_total ?? 0);
  $('dWaitingToday').textContent = `${not.pending_provider_today ?? 0} today · nothing was sent`;
  $('dFailed').textContent = String(not.failed_total ?? 0);
  $('dFailedToday').textContent = `${not.failed_today ?? 0} today`;

  const auto = d.automatic_mode ?? {};
  // Two different things: what the company asked for, and what actually happens.
  $('dAuto').textContent = auto.running ? 'Running' : 'Not running';
  $('dAutoNote').textContent = auto.configured
    ? 'switched on in the rules'
    : 'switched off in the rules';

  const strip = $('autoStrip');
  strip.className = auto.running ? 'note' : 'note gap';
  strip.textContent = auto.note
    ?? (auto.running ? 'Automatic reminders are running.' : 'Automatic reminders are not running.');
}

function renderLog() {
  const holder = $('logList');
  holder.textContent = '';
  if (!state.log.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = Object.keys(state.filters).length
      ? 'No reminder matches those filters.'
      : 'Nothing has been sent yet.';
    holder.appendChild(empty);
  } else {
    for (const row of state.log) holder.appendChild(deliveryRow(row));
  }
  $('logMore').hidden = !state.logNext;
  $('logMore').disabled = state.logBusy;
  $('logRefresh').disabled = state.logBusy;

  const counters = state.logCounters;
  const shown = `${state.log.length} row${state.log.length === 1 ? '' : 's'} shown`;
  $('logSub').textContent = counters
    ? `${shown} · ${counters.total_sent} really sent in all`
    : shown;
}

function readFilters() {
  // Only what was actually chosen is sent; an empty box is not a filter.
  const picked = {
    status: $('fStatus').value,
    kind: $('fKind').value,
    channel: $('fChannel').value,
    recipient_kind: $('fRecipient').value,
    reference: $('fReference').value.trim(),
    date_from: $('fFrom').value,
    date_to: $('fTo').value,
  };
  return Object.fromEntries(Object.entries(picked).filter(([, v]) => v));
}

function fillFilterChoices() {
  // The event types and channels come from the back end, never from a list typed here.
  const kinds = $('fKind');
  if (kinds.options.length === 1 && state.options?.events) {
    for (const { id, label } of state.options.events) {
      const option = document.createElement('option');
      option.value = id;
      option.textContent = label;
      kinds.appendChild(option);
    }
  }
  const channels = $('fChannel');
  if (channels.options.length === 1 && state.channelStatus.length) {
    for (const { id, label } of state.channelStatus) {
      const option = document.createElement('option');
      option.value = id;
      option.textContent = label;
      channels.appendChild(option);
    }
  }
}

function logMessage(text) {
  $('logError').textContent = text;
  $('logError').hidden = false;
}

async function loadLog({ more = false } = {}) {
  if (state.logBusy) return;
  state.logBusy = true;
  if (!more) $('logError').hidden = true;
  $('logLoading').hidden = more;
  renderLog();
  try {
    if (!more) state.filters = readFilters();
    // The choices for the two drop-downs need the same lists the other tabs read.
    if (!state.options) state.options = await api.ruleOptions();
    if (!state.channelStatus.length) state.channelStatus = await api.channels();
    const [page, dashboard] = await Promise.all([
      api.deliveries(state.filters, more ? state.logNext : null),
      more ? Promise.resolve(state.dashboard) : api.dashboard(),
    ]);
    state.log = more ? state.log.concat(page.items) : page.items;
    state.logNext = page.next;
    state.logCounters = page.counters;
    state.dashboard = dashboard;
    state.logLoaded = true;
    $('logBody').hidden = false;
    fillFilterChoices();
    renderDashboard();
    renderLog();
  } catch (err) {
    if (err instanceof Unauthenticated) return showSignedOut();
    // Hide the panel only when there was never anything in it. Once it has loaded, the
    // filters stay on screen: a refused filter is exactly what the person has to correct,
    // and they cannot do that if the controls disappear with the rows.
    if (!more && !state.logLoaded) $('logBody').hidden = true;
    logMessage(
      err instanceof Forbidden
        ? 'This company\u2019s delivery log is not available to your account.'
        : err instanceof Unprocessable
          ? `The back end refused those filters: ${err.message}`
          : err.message,
    );
  } finally {
    state.logBusy = false;
    $('logLoading').hidden = true;
    renderLog();
  }
}

function clearFilters() {
  for (const id of LOG_FILTERS) {
    $(id).value = '';
  }
  loadLog();
}

/* ---------- tabs ---------- */

function showTab(name) {
  state.tab = name;
  $('inboxWrap').hidden = name !== 'inbox';
  $('eventsWrap').hidden = name !== 'events';
  $('logWrap').hidden = name !== 'log';
  $('rulesWrap').hidden = name !== 'rules';
  for (const button of document.querySelectorAll('#tabs button')) {
    const on = button.dataset.tab === name;
    button.classList.toggle('on', on);
    button.setAttribute('aria-selected', String(on));
  }
  if (name === 'rules' && !state.rulesLoaded) loadRules();
  if (name === 'events' && !state.eventsLoaded) loadEvents();
  if (name === 'log' && !state.logLoaded) loadLog();
}

/* ---------- start ---------- */

async function start() {
  forget();
  const { visit } = state;
  try {
    const session = await api.session();
    if (visit !== state.visit) return;     // a later start has taken over
    showSignedIn(session);
  } catch (err) {
    if (visit !== state.visit) return;
    if (err instanceof Unauthenticated) return showSignedOut();
    // The back end is there but unhappy, or unreachable: say so, do not invent an inbox.
    showSignedIn(null);
    showTab('inbox');
    showError(err.message);
    render();
    return;
  }
  loadFirstPage();      // not awaited: it may be dropped, and Sign in must not wait for it
}

/* Coming back to this tab: find out before the person reads or presses anything. */
async function recheckSession() {
  if (document.hidden || !state.session) return;
  const { visit } = state;
  try {
    await stillMe();
  } catch (err) {
    // Unreachable is not signed out: the next thing the person does will say so.
    if (err instanceof Unauthenticated && visit === state.visit) showSignedOut();
  }
}
document.addEventListener('visibilitychange', recheckSession);
window.addEventListener('focus', recheckSession);
window.addEventListener('pageshow', (e) => { if (e.persisted) recheckSession(); });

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

for (const button of document.querySelectorAll('#tabs button')) {
  button.addEventListener('click', () => showTab(button.dataset.tab));
}
$('saveRules').addEventListener('click', saveRules);
$('discardRules').addEventListener('click', discardRules);
$('eventsRefresh').addEventListener('click', () => loadEvents({ keepPicked: true }));
$('kindFilter').addEventListener('change', (e) => {
  state.kindFilter = e.target.value;
  renderEvents();
});
$('selectAll').addEventListener('change', (e) => {
  for (const event of shown()) {
    if (e.target.checked) state.picked.add(event.key);
    else state.picked.delete(event.key);
  }
  renderEvents();
});
$('sendSelected').addEventListener('click', () => sendReminders('selected'));
$('sendAll').addEventListener('click', () => sendReminders('all'));
$('logRefresh').addEventListener('click', () => loadLog());
$('logMore').addEventListener('click', () => loadLog({ more: true }));
$('fApply').addEventListener('click', () => loadLog());
$('fClear').addEventListener('click', clearFilters);
$('fReference').addEventListener('keydown', (e) => { if (e.key === 'Enter') loadLog(); });
// Leaving with unsaved changes is almost always a mistake.
window.addEventListener('beforeunload', (e) => {
  if (state.signedIn && state.rulesLoaded && isDirty()) e.preventDefault();
});

start();

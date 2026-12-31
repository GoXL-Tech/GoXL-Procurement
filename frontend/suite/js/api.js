/* Talking to the back end. Nothing here is made up: a call answers with what the back end
 * said, or throws an ApiError saying why not.
 *
 * Sign-in is the back end's HttpOnly cookie. The token the login reply also carries is
 * ignored and nothing is kept in browser storage. Every write sends `X-Goxl-Csrf: 1`. */

const API = '/api/v1/';

export class ApiError extends Error {
  /** status 0: no answer. `fields` holds the back end's reason per field, if it gave one. */
  constructor(status, message, fields = {}) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

/** Set by app.js: what to do when the session has ended, and whose session this page shows. */
export const session = { userId: null, ended: () => {} };

const NO_ANSWER = 'The back end could not be reached. Try again in a moment.';

async function send(path, { method = 'GET', body, form } = {}) {
  const headers = { Accept: 'application/json' };
  if (method !== 'GET') headers['X-Goxl-Csrf'] = '1';
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(API + path, {
      method, headers, credentials: 'same-origin', cache: 'no-store',
      body: form ?? (body === undefined ? undefined : JSON.stringify(body)),
    });
  } catch {
    throw new ApiError(0, method === 'GET' ? NO_ANSWER
      : `${NO_ANSWER} It is not known whether this was saved: check before repeating it.`);
  }
  if (res.status === 204) return null;
  const text = await res.text();
  let data = null;
  try { data = JSON.parse(text); } catch { data = text; }
  if (res.ok) return data;
  if (res.status === 502 || res.status === 504) throw new ApiError(0, NO_ANSWER);
  throw refusal(res.status, data?.detail);
}

function refusal(status, detail) {
  if (Array.isArray(detail)) {          // the shape check: one entry per field
    const fields = {};
    const texts = detail.map(({ loc = [], msg }) => {
      const where = loc.slice(1);
      fields[where[0]] ??= msg;
      return where.length ? `${where.join(' › ').replaceAll('_', ' ')}: ${msg}` : msg;
    });
    return new ApiError(status, texts.join('. '), fields);
  }
  const said = typeof detail === 'string' ? detail
    : typeof detail?.message === 'string' ? detail.message : null;
  return new ApiError(status, said ?? {
    403: 'You do not have permission for this.',
    404: 'Not found, or not available to you.',
    409: 'This cannot be done now.',
    429: 'Too many tries. Wait a little and try again.',
  }[status] ?? `The back end answered ${status}.`);
}

async function guarded(path, options) {
  try {
    return await send(path, options);
  } catch (err) {
    if (err.status === 401 && session.userId) session.ended();
    throw err;
  }
}

/** Query values that are empty are left out. */
export function query(path, params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') q.set(k, v);
  }
  const text = q.toString();
  return text ? `${path}?${text}` : path;
}

export const get = (path, params) => guarded(query(path, params));

/** The cookie is shared by every window. Before a change, make sure the session is still
 * the person whose page this is, or it could be saved in another company. */
async function write(method, path, body, form) {
  if (session.userId) {
    const now = await guarded('auth/session');
    if (now.user_id !== session.userId) {
      session.ended('Someone else has signed in on this browser.');
      throw new ApiError(401, 'Nothing was saved: someone else has signed in on this browser.');
    }
  }
  return guarded(path, { method, body, form });
}

export const post = (path, body = {}) => write('POST', path, body);
export const put = (path, body = {}) => write('PUT', path, body);
export const patch = (path, body = {}) => write('PATCH', path, body);
export const del = (path) => write('DELETE', path);

/** Multipart, for the routes that take a file. A list becomes one entry per value. */
export function upload(path, values) {
  const form = new FormData();
  for (const [k, v] of Object.entries(values)) {
    for (const one of Array.isArray(v) ? v : [v]) {
      if (one !== null && one !== undefined && one !== '') form.append(k, one);
    }
  }
  return write('POST', path, undefined, form);
}

/** Opens a file route in a new tab or saves it; the browser sends the cookie itself. */
export function download(path, params) {
  const a = document.createElement('a');
  a.href = path.startsWith('/') ? path : API + query(path, params);
  a.target = '_blank';
  a.rel = 'noopener';
  document.body.append(a);
  a.click();
  a.remove();
}

/** Text the back end returned as JSON, saved as a file. */
export function save(name, text) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

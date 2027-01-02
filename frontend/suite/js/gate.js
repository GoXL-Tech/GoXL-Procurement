/* Everything a person can do before signing in. */
import { get, post, session } from './api.js';
import { act, card, form, h, table } from './ui.js';

const link = (text, href) => h('a', { href }, text);
const POINTS = ['Departments see only their own requisitions, items and deliveries', 'Project Managers see only their own projects', 'Vendors see only their own RFQs, orders and invoices', 'Every approval, order and payment is recorded'];
const around = (...body) => h('div.gate', null,
  h('div.side', null, h('div.brand', null, h('div.logo', null, 'G'), h('div', null, h('b', null, 'GoXL'), h('small', null, 'Procurement Suite'))),
    h('h1', null, 'One procurement system. Every department sees what it needs.'), h('ul', null, POINTS.map((p) => h('li', null, p)))),
  h('div.in', null, body));
const frame = (title, note, ...body) => around(h('h1', { style: 'margin-bottom:14px' }, title), card(null, [note && h('p.muted', null, note), ...body]));

/** The logins of the invented company. The back end gives none unless it runs a demonstration. */
export const demo = {
  logins: [],
  /** The page's first question. A free server sleeps when nobody visits, so while there is no
   * proper answer yet, say so and ask again for up to four minutes. */
  async read(waiting) {
    const slow = setTimeout(waiting, 2500);
    for (const until = Date.now() + 240_000; ;) {
      const said = await get('demo/logins').catch((err) => err);
      if (Array.isArray(said?.logins)) { demo.logins = said.logins; break; }
      const asleep = !(said instanceof Error) || [0, 502, 503, 504].includes(said.status);
      if (!asleep || Date.now() > until) break;
      await new Promise((done) => { setTimeout(done, 3000); });
    }
    clearTimeout(slow);
    // An open page keeps a demonstration awake, and with it what was added.
    if (demo.logins.length) setInterval(() => get(session.userId ? 'auth/session' : 'demo/logins').catch(() => {}), 300_000);
  },
};

function signIn(root, note, signedIn) {
  const enter = async (v) => { await post('auth/login', v); await signedIn(); };   // the token in the reply is ignored
  const box = form({
    submit: 'Sign in',
    fields: [
      { name: 'identifier', label: 'E-mail or mobile number', required: true, autocomplete: 'username' },
      { name: 'password', type: 'password', required: true, autocomplete: 'current-password' },
    ],
    run: enter,
  });
  const view = frame('Sign in', note, box, h('p', { style: 'margin-top:14px' }, link('Forgot the password?', '#/forgot'), ' · ', link('Register a company', '#/register'), ' · ', link('Register as a vendor', '#/register-vendor')));
  root.replaceChildren(view);
  if (!demo.logins.length) return;
  const fill = (p) => { box.querySelector('[name=identifier]').value = p.identifier; box.querySelector('[name=password]').value = p.password; scrollTo(0, 0); };
  const groups = [...new Set(demo.logins.map((p) => p.group))];
  const one = new Set(demo.logins.map((p) => p.password)).size === 1;       // said once, not on every line
  Promise.all(groups.map(async (g) => {
    const rows = await table(demo.logins.filter((p) => p.group === g), [['Designation', (p) => p.role], ['Name', (p) => p.name], ['E-mail', (p) => p.identifier], ...(one ? [] : [['Password', (p) => p.password]]), ['Sees', (p) => p.sees]],
      { acts: (p) => [h('button.btn', { type: 'button', onclick: () => fill(p) }, 'Fill'), act('Enter', { primary: true, run: () => enter(p), after: () => {} })] });
    const block = card(null, rows);
    block.classList.add('logins');
    return [h('h3', null, g), block];
  })).then((blocks) => { if (view.isConnected) view.querySelector('.in').append(one ? h('div.notice.info.same', null, 'Everyone below has the same password: ', h('code', null, demo.logins[0].password), '. Only the e-mail changes.') : '', ...blocks.flat()); });
}

function forgot(root) {
  root.replaceChildren(frame('Forgot the password', 'A link to set a new one is sent to your verified e-mail or mobile number.', form({
    submit: 'Send the link', fields: [{ name: 'identifier', label: 'E-mail or mobile number', required: true, wide: true }],
    run: async (v) => {
      await post('auth/password-reset/request', v);
      root.replaceChildren(frame('Check your messages', 'If this account exists, a link has been sent to it.', link('Back to sign in', '#/')));
    },
  }), link('Back to sign in', '#/')));
}

function setPassword(root) {
  const token = new URLSearchParams(location.hash.slice(1)).get('token');
  const home = () => { history.replaceState(null, '', '/#/'); window.dispatchEvent(new HashChangeEvent('hashchange')); };
  root.replaceChildren(frame('Set your password', token ? null : 'This link has no code in it. Open the link from your message again.', token && form({
    submit: 'Set the password',
    fields: [{ name: 'new_password', label: 'New password', type: 'password', required: true, autocomplete: 'new-password', wide: true }],
    run: async (v) => {
      await post('auth/password-reset/confirm', { token, ...v });
      root.replaceChildren(frame('Password set', 'You can sign in with it now.', h('button.btn.primary', { type: 'button', onclick: home }, 'Sign in')));
    },
  }), !token && h('button.btn', { type: 'button', onclick: home }, 'Sign in')));
}

/** The e-mail or mobile number is proved first; the account is made afterwards. */
function register(root, title, details) {
  const ask = () => root.replaceChildren(frame(title, 'Step 1 of 3: a code is sent to prove the address is yours.', form({
    submit: 'Send the code',
    fields: [
      { name: 'channel', label: 'Send it by', type: 'select', required: true, value: 'email', options: [['email', 'E-mail'], ['sms', 'SMS']] },
      { name: 'destination', label: 'E-mail or mobile number', required: true },
    ],
    run: async (v) => { const sent = await post('auth/otp/request', v); code(sent.challenge_id); },
  }), link('Back to sign in', '#/')));
  const code = (challenge) => root.replaceChildren(frame(title, 'Step 2 of 3: type the code you received.', form({
    submit: 'Continue', fields: [{ name: 'code', label: 'Code', required: true, autocomplete: 'one-time-code', wide: true }],
    run: async (v) => { const ok = await post('auth/otp/verify', { challenge_id: challenge, ...v }); details(ok.signup_ticket); },
  }), h('button.link', { type: 'button', onclick: ask }, 'Send a new code')));
  ask();
}
const finished = (root, note) => root.replaceChildren(frame('Registered', note, link('Sign in', '#/')));
const text = (v) => Object.fromEntries(Object.entries(v).filter(([, x]) => x !== null));

const PERSON = [{ name: 'full_name', label: 'Your name', required: true, autocomplete: 'name' },
  { name: 'password', type: 'password', required: true, autocomplete: 'new-password' }];
export const COMPANY = [
  { name: 'address', wide: true }, { name: 'city' }, { name: 'state' },
  { name: 'employees', type: 'number' }, { name: 'purchase_team_size', type: 'number' }, { name: 'sites', type: 'number' },
  { name: 'contact_name' }, { name: 'contact_email', type: 'email' }, { name: 'contact_phone' },
];

const buyer = (root) => register(root, 'Register a company', (ticket) => root.replaceChildren(
  frame('Register a company', 'Step 3 of 3. The company can be used once GoXL has activated it.', form({
    submit: 'Register', fields: [...PERSON, { name: 'legal_name', label: 'Company name', required: true, wide: true },
      { name: 'business_model', type: 'select', required: true, options: [['epc', 'EPC'], ['civil', 'Civil'], ['manufacturer', 'Manufacturer'], ['general_contractor', 'General contractor']] },
      { name: 'gstin' }, { name: 'pan' }, { name: 'cin' }, ...COMPANY,
      { name: 'company_size', type: 'select', options: ['small', 'medium', 'large'] }],
    run: async ({ full_name, password, ...company }) => {
      await post('register/buyer', { signup_ticket: ticket, full_name, password, company: text(company) });
      finished(root, 'Your company is registered and waits for GoXL to activate it.');
    },
  }))));

const DELIVERY = ['own_fleet', 'logistics_partners', 'ex_works', 'own_fleet_and_rail'];
export const VENDOR = [
  { name: 'legal_name', label: 'Company name', required: true, wide: true }, { name: 'gstin', required: true }, { name: 'pan' },
  { name: 'vendor_kind', label: 'Kind', type: 'select', required: true, options: ['material_supplier', 'service_provider', 'contractor', 'both'] },
  { name: 'vendor_type', label: 'Type', type: 'select', options: ['manufacturer', 'trader', 'stockist', 'fabricator', 'distributor'] },
  { name: 'contact_name' }, { name: 'contact_email', type: 'email' }, { name: 'contact_phone' },
  { name: 'address', wide: true }, { name: 'city' }, { name: 'state' }, { name: 'payment_terms' },
  { name: 'delivery_mode', type: 'select', options: DELIVERY },
  { name: 'past_experience', type: 'area' },
];
const vendor = (root) => register(root, 'Register as a vendor', (ticket) => root.replaceChildren(
  frame('Register as a vendor', 'Step 3 of 3.', form({
    submit: 'Register', fields: [...PERSON, ...VENDOR],
    run: async ({ full_name, password, ...v }) => {
      await post('vendors/register', { signup_ticket: ticket, full_name, password, vendor: text(v) });
      finished(root, 'Sign in to finish your profile and send your documents.');
    },
  }))));

export function gate(root, note, signedIn) {
  if (location.pathname.replace(/\/$/, '') === '/reset-password') { setPassword(root); return; }
  const page = { '#/forgot': forgot, '#/register': buyer, '#/register-vendor': vendor }[location.hash];
  if (page) page(root);
  else signIn(root, note, signedIn);
}

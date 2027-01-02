/* Everything a person can do before signing in. */
import { get, post, session } from './api.js';
import { keep } from './keep.js';
import { card, form, h } from './ui.js';

const link = (text, href) => h('a', { href }, text);
const POINTS = ['Departments see only their own requisitions, items and deliveries', 'Project Managers see only their own projects', 'Vendors see only their own RFQs, orders and invoices', 'Every approval, order and payment is recorded'];
const around = (...body) => h('div.gate', null,
  h('div.side', null, h('div.brand', null, h('div.logo', null, 'G'), h('div', null, h('b', null, 'GoXL'), h('small', null, 'Procurement Suite'))),
    h('h1', null, 'One procurement system. Every department sees what it needs.'), h('ul', null, POINTS.map((p) => h('li', null, p)))),
  h('div.in', null, body));
const frame = (title, note, ...body) => around(h('h1', { style: 'margin-bottom:14px' }, title), card(null, [note && h('p.muted', null, note), ...body]));

/** The kinds of company a demonstration can be opened as: its name, what it shows, what its
 * modules are called and which are off. `project` is the one its screens open on. */
const MARKET = 'Tender BOQ with quantity formulas, LD / long-lead planning, negotiation & reverse auction, market benchmarks.';
const KINDS = {
  mfg: { name: 'Manufacturer – plant capex', says: 'Capex package list, commissioning-driven planning, machinery RFQs with FAT terms, spares & warranty review. Demo project: Halol Press Line Expansion.', names: ['Capex Approval & Plan', 'Capex Package Setup'], project: 'MFG-002' },
  epc: { name: 'EPC contractor', says: `${MARKET} Demo project: Dahej Petrochemical Utilities Complex.`, names: ['Tender & Project Plan', 'Project & CAPEX Setup'] },
  gen: { name: 'Generic contractor', says: 'Lean flow: RFQ → comparison → approval, fixed-price contract review. Market intelligence and negotiation are switched off. Demo project: Corporate Campus MEP & Fit-out.', names: ['Contract & Project Plan', 'Project Setup'], off: 'market, negotiation', project: 'DEMO-GEN' },
};

/** The logins of the invented company. The back end gives none unless it runs a demonstration. */
export const demo = {
  logins: [],
  get kind() { const k = keep.get('demo'); return KINDS[k] ? k : 'epc'; },
  set kind(k) { keep.set('demo', k); },
  get project() { return KINDS[demo.kind].project; },
  /** Those of the kind of company chosen on the sign-in page. */
  people: () => demo.logins.filter((p) => p.kinds.includes(demo.kind)),
  /** Whose login is in use: the same name may work for two of the companies. */
  mine: (access) => demo.logins.find((p) => p.name === access.full_name && p.company === access.org_name)
    ?? demo.people().find((p) => p.name === access.org_name),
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
}

const GROUPS = [['company', () => 'Company logins'], ['team', (kind) => `Project team (PM, engineer, site & store) – ${kind} demo only`],
  ['departments', () => 'Department logins (own department only)'], ['external', () => 'External']];
const DEMO_POINTS = ['Pick a demo type – the logins and features change with it', POINTS[0], 'Project Managers see only their own project', 'Vendors, RFQs and market intelligence stay with Super Admin & Procurement'];

/** The sign-in page of a demonstration: choose the kind of company, then anybody in it. */
function demoSignIn(root, note, signedIn) {
  const input = (id, value) => h('input', { id, name: id, value, autocomplete: 'off', autocapitalize: 'none', spellcheck: false });
  const [user, password] = [input('user_id', 'admin'), input('password', 'Admin@123')];
  const wrong = h('p.formError', { role: 'alert', hidden: !note }, note);
  const says = h('div', { role: 'status' });
  const list = h('div');
  const enter = async (identifier, secret) => {
    wrong.hidden = true;
    try {
      await post('auth/login', { identifier, password: secret });
      await signedIn();
    } catch (err) {
      wrong.textContent = err.status === 401 ? 'Wrong user ID or password – press Fill or Sign in on a row of the table below.' : err.message;
      wrong.hidden = false;
      wrong.scrollIntoView({ block: 'center' });
    }
  };
  const button = (text, kind, onclick) => h(`button.btn${kind}`, { type: 'button', onclick }, text);
  const row = (p) => h('tr', null, h('td', null, h('b', null, p.role)), h('td', null, p.name), h('td', null, h('code', null, p.user_id)), h('td', null, h('code', null, p.password)), h('td.sees', null, p.sees),
    h('td.acts', null, button('Fill', '', () => { user.value = p.user_id; password.value = p.password; scrollTo(0, 0); }), ' ', button('Sign in', '.em', () => enter(p.identifier, p.password))));
  const draw = () => {
    const kind = KINDS[demo.kind];
    says.replaceChildren(h('p', null, kind.says), h('p', null, h('b', null, 'Modules renamed: '), kind.names.join(' · '), ' · ',
      kind.off ? h('span.bad', null, h('b', null, 'Switched off: '), kind.off) : h('b.good', null, 'all modules on')));
    list.replaceChildren(...GROUPS.flatMap(([group, title]) => [h('h3', null, title(kind.name)),
      h('div.card.logins', null, h('div.scroll', null, h('table', null, h('thead', null, h('tr', null, ['Designation', 'Name', 'User ID', 'Password', 'Access', ''].map((t) => h('th', null, t)))),
        h('tbody', null, demo.people().filter((p) => p.group === group).map(row)))))]));
  };
  const choose = h('select', { id: 'demoType', onchange: () => { demo.kind = choose.value; wrong.hidden = true; draw(); } },
    Object.entries(KINDS).map(([k, { name }]) => h('option', { value: k, selected: k === demo.kind }, name)));
  const typed = (e) => {
    e.preventDefault();
    const id = user.value.trim().toLowerCase();
    enter(demo.people().find((p) => p.user_id === id)?.identifier ?? id, password.value.trim());
  };
  root.replaceChildren(h('div.gate.demo', null,
    h('div.side', null, h('div.brand', null, h('div.logo', null, 'M'), h('div', null, h('b', null, 'Meridian'), h('small', null, 'Procurement Suite'))),
      h('h1', null, 'One procurement system. Every department sees what it needs.'), h('ul', null, DEMO_POINTS.map((p) => h('li', null, p))),
      h('p', null, 'Prototype – demo user IDs and passwords are listed on this page. In real use only the Super Admin creates credentials.')),
    h('div.in', null, h('h1', null, 'Sign in'),
      h('div.card.kind', null, h('div.bd', null, h('label', { htmlFor: 'demoType' }, 'Step 1 · Select demo type'), choose, says)),
      h('div.card', null, h('form.bd', { noValidate: true, onsubmit: typed }, h('b.step', null, 'Step 2 · User ID & password'),
        h('div.two', null, h('div', null, h('label', { htmlFor: 'user_id' }, 'User ID'), user), h('div', null, h('label', { htmlFor: 'password' }, 'Password'), password)),
        wrong, h('button.btn.primary', { type: 'submit' }, 'Sign in'))),
      list, h('p.muted.own', null, 'Your own account: ', link('Register a company', '#/register'), ' · ', link('Register as a vendor', '#/register-vendor'), ' · ', link('Forgot the password?', '#/forgot')))));
  draw();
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
  else if (demo.logins.length) demoSignIn(root, note, signedIn);
  else signIn(root, note, signedIn);
}

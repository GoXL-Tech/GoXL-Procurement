/* The frame around every screen: who is signed in, the menu they get, and which screen the
 * address asks for. An address is #/screen/id?filter=value. */
import { get, post, session } from './api.js';
import { demo, gate } from './gate.js';
import { icon } from './icons.js';
import { called, can, codes, has, isRole, me, models, readMe, view } from './me.js';
import { badge, closeDialogs, h, load, onChanged, page, report, toast } from './ui.js';
import { forget, projects } from './lookups.js';
import { buildMenu, edge, sideMenu } from './sidemenu.js';
import { tour } from './tour.js';
import { dashboard } from './screens/dashboard.js';
import { departments } from './screens/departments.js';
import { home } from './screens/home.js';
import { isPreview, place, preview } from './screens/preview.js';
import * as overview from './screens/overview.js';
import * as plan from './screens/plan.js';
import * as source from './screens/source.js';
import * as buy from './screens/buy.js';
import * as cost from './screens/cost.js';
import * as site from './screens/site.js';
import * as stock from './screens/stock.js';
import * as money from './screens/money.js';
import * as insights from './screens/insights.js';
import * as alerts from './screens/notifications.js';
import * as admin from './screens/admin.js';
import * as portal from './screens/portal.js';

const root = document.getElementById('app');
alerts.screensOpen((id) => menu().some(([, items]) => items.some(([known]) => known === id)));

const open = (id) => menu().some(([, items]) => items.some(([known]) => known === id)) || (id === 'boq' && allowed(BOQ));
/* Screens of the final design without a back end yet, each with the designations that see it. */
const soon = (id, name, ...codes) => [id, name, preview, 'demo', null, ['super_admin', ...codes]];
const [PM, PROJ, ENG, SITE, OFFICER, STORE, INCHARGE] = ['procurement_manager', 'project_manager', 'engineering_head', 'engineer_in_charge', 'procurement_officer', 'store_manager', 'store_in_charge'];
/** Not in the menu: opened from Start here and from Project & CAPEX Setup. */
const BOQ = ['boq', 'Add your BOQ', cost.boq, 'costing.control', ['costing.create']];

/* [address, name, screen, licence, any of these permissions]. No permission listed: anyone
 * in the company. The names are the prototype's own. */
const BUYER = [
  ['Overview', [
    ['home', 'Start here', home(open, () => tour.start('main', open)), 'analytics.dashboard'],
    ['schedule', 'Project Schedule', site.schedule, 'schedule.planning', ['schedule.view']],
    ['ceo', 'CEO Summary', overview.ceo, 'analytics.dashboard', ['analytics.ceo_summary.view']],
    ['dashboard', 'Dashboard', dashboard, 'analytics.dashboard', ['analytics.dashboard.view']],
    ['departments', 'Department Views', departments, null, ['projects.view', 'projects.view_all']],
  ]],
  ['Plan & Request', [
    ['tender', 'Tender & Project Plan', plan.tender, 'capex.setup', ['capex.tender.view']],
    ['planner', 'AI Procurement Planner', plan.planner, 'planner.schedule', ['planner.view']],
    ['budget', 'Projects & Budget', plan.budget, null, ['projects.view', 'projects.view_all']],
    ['materials', 'Material Master', plan.materialMaster, 'materials.catalogue', ['materials.view']],
    ['svcmaster', 'Service Master', plan.serviceMaster, 'services.catalogue', ['services.view']],
    ['requisitions', 'Material Requisitions', plan.requisitions, 'requisitions.core', ['requisitions.view', 'requisitions.view_all']],
  ]],
  ['Cost & Control', [
    ['costing', 'Cost & Margin Control', cost.costing, 'costing.control', ['costing.view']],
    ['rules', 'Our Rules', cost.rules, 'costing.rules', ['costing.rules.view']],
    soon('reconcile', 'Material Reconciliation', PM, PROJ, ENG, SITE, OFFICER, STORE, INCHARGE),
    ['revisions', 'BOQ Revisions & Extras', cost.revisions, 'costing.revisions', ['costing.revisions.view']],
    ['clientbill', 'Work Done & Client Billing', site.clientBill, 'client_billing.running_bills', ['client_billing.view']],
  ]],
  ['Source', [
    ['vendors', 'Vendor Management', source.vendors, 'vendors.management', ['vendors.view']],
    ['rfq', 'RFQ Management', source.rfq, 'rfq.core', ['rfq.view', 'rfq.view_all']],
    ['comparison', 'AI Quotation Comparison', source.comparison, 'quotations.core', ['quotations.view', 'quotations.view_all']],
    ['market', 'Market Rate Intelligence', source.market, 'market_rates.intelligence', ['market_rates.view']],
    ['negotiation', 'Negotiation & Auction', source.negotiation, 'negotiation.core', ['negotiation.view']],
  ]],
  ['Approve & Buy', [
    ['approvals', 'Approval Workflow', buy.approvals],
    ['bulk', 'Bulk Orders & Call-offs', buy.bulk, 'bulk_orders.core', ['bulk_orders.view']],
    ['payables', 'Bills & Payables', money.payables, 'payables.ledger', ['payables.view', 'payables.pay']],
    ['services', 'Service Orders', buy.serviceOrders, 'service_orders.orders', ['service_orders.view']],
    ['ledger', 'Party Ledger & Payments', money.ledger, 'payables.ledger', ['payables.view', 'payables.pay']],
    ['gst', 'GST Verification', money.gst, 'payables.ledger', ['payables.gst.view']],
    ['inventory', 'Inventory & Assets', stock.inventory, 'inventory.core', ['inventory.view']],
    ['orders', 'POs, Delivery & Invoices', buy.orders, 'purchase_orders.core', ['purchase_orders.view', 'purchase_orders.view_all', 'invoices.view', 'invoices.verify']],
    ['receiving', 'Receive Material (Challan & GRN)', stock.receiving, 'receiving.core', ['receiving.view', 'receiving.record', 'receiving.confirm']],
  ]],
  ['Insights', [
    ['reports', 'Analytics & Reports', insights.reports, 'reporting.insights', ['reporting.reports.view']],
    ['history', 'Past Data & Forecast', insights.history, 'reporting.insights', ['reporting.view']],
    ['notifications', 'Notification Center', alerts.notifications],
    ['assistant', 'AI Procurement Assistant', insights.assistant, 'procurement_assistant.chat', ['procurement_assistant.use']],
  ]],
  ['Super Admin', [
    soon('brand', 'Brand & Theme'),
    ['company', 'Company Registration', admin.company, null, ['organisations.configure']],
    ['setup', 'Project & CAPEX Setup', admin.setup, 'capex.setup', ['capex.view', 'capex.manage']],
    ['teams', 'Project Teams', admin.teams, null, null, ['super_admin']],
    ['workflow', 'Approval Workflow Setup', admin.workflow, null, ['workflow.setup']],
    ['config', 'Organisation Setup & Rules', admin.config, null, ['organisations.configure', 'access.manage']],
    ['access', 'Users & Access Control', admin.access, null, ['access.manage']],
    ['activity', 'Activity Log', admin.activity, null, ['history.view']],
    ['recovery', 'Super Admin Recovery', admin.recovery, 'recovery'],
  ]],
];
const VENDOR = [['Vendor Portal', [
  ['portal', 'Dashboard', portal.dashboard, 'vendor_portal.core'],
  ['rfqs', 'RFQs & Quotations', portal.rfqs, 'vendor_portal.core'],
  ['bids', 'Negotiations', portal.bids],
  ['myorders', 'Purchase Orders', portal.orders, 'vendor_portal.core'],
  ['work', 'Service Orders', portal.work],
  ['myinvoices', 'Invoices', portal.invoices],
  ['mymoney', 'Statement & GST', portal.money],
]], ['My company', [
  ['companies', 'Companies', portal.companies],
  ['profile', 'Profile & Team', portal.profile],
  ['papers', 'Bank & Documents', portal.papers],
  ['notifications', 'Notifications', alerts.notifications],
]]];
const PLATFORM = [['GoXL Platform', [
  ['platform', 'Companies', admin.platform],
  ['wpi', 'Market Rate Files', admin.wpi],
]]];

const ICONS = { home: 'spark', schedule: 'trend', costing: 'wallet', rules: 'gear', reconcile: 'scale', revisions: 'file', clientbill: 'receipt', brand: 'store', ceo: 'bar', dashboard: 'grid', departments: 'users', tender: 'file', planner: 'spark', budget: 'wallet', materials: 'box', svcmaster: 'gear', requisitions: 'file',
  vendors: 'users', rfq: 'send', comparison: 'scale', market: 'trend', negotiation: 'swap', approvals: 'check', bulk: 'box', orders: 'receipt', receiving: 'truck', services: 'file', payables: 'wallet',
  ledger: 'wallet', gst: 'shield', inventory: 'box', reports: 'bar', history: 'trend', notifications: 'bell', assistant: 'spark', company: 'users', setup: 'gear', teams: 'users', workflow: 'check',
  config: 'gear', access: 'shield', activity: 'clock', recovery: 'shield', portal: 'grid', rfqs: 'send', bids: 'swap', myorders: 'receipt', work: 'file', myinvoices: 'wallet', mymoney: 'bar', companies: 'users', profile: 'users',
  papers: 'file', platform: 'users', wpi: 'trend' };
/** One record's page belongs to its own project, so choosing another project in the top bar
 * leaves it for the list. These three are not about one project: they stay. */
const STAYS = new Set(['ledger', 'market', 'vendors']);

const everything = () => ({ vendor: VENDOR, platform: PLATFORM }[me.access.org_kind] ?? BUYER);
const allowed = ([, , , licence, permissions, codes]) => (licence === 'demo' ? demo.logins.length > 0 : licence === 'recovery' ? Boolean(me.recovery) : !licence || me.access.org_kind !== 'buyer' || has(licence))
  && (!permissions || can(...permissions)) && (!codes || codes.some(isRole));
/** The audit log is a tab of Analytics & Reports; only the Super Admin keeps its own line for it. */
const twice = ([screen]) => screen === 'activity' && !isRole('super_admin') && has('reporting.insights') && can('reporting.reports.view');
const menu = () => everything().map(([group, items]) => [group, items.filter((i) => allowed(i) && !twice(i))]).filter(([, items]) => items.length);

/** The address as the screens use it. `link({tab:'x'})` is the same place with one change. */
function readRoute() {
  const [path, search = ''] = location.hash.replace(/^#\/?/, '').split('?');
  const [screen, ...rest] = path.split('/').filter(Boolean).map(decodeURIComponent);
  const params = new URLSearchParams(search);
  const narrowed = new URLSearchParams(search);          // what the screens read; links keep the address as it is
  // The project in the top bar narrows every screen; one named in the address is then chosen there.
  const named = params.get('project_id') ?? params.get('project');
  if (codes.has(named)) view.project = named;
  if (view.project) for (const name of ['project', 'project_id']) narrowed.set(name, view.project);
  const link = (changes = {}, to = [screen, ...rest]) => {
    const next = new URLSearchParams(changes.fresh ? {} : params);
    for (const [k, v] of Object.entries(changes)) {
      if (k === 'fresh') continue;
      if (v === null || v === '') next.delete(k); else next.set(k, v);
    }
    const query = next.toString();
    return `#/${to.map(encodeURIComponent).join('/')}${query ? `?${query}` : ''}`;
  };
  return { screen, id: rest[0], part: rest[1], params: narrowed, link };
}

const initials = (name) => (name ?? '').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('') || '?';

/** A button with a panel under it. `fill` writes the panel each time it opens. */
function popup(button, fill) {
  const panel = h('div.pop', { hidden: true });
  button.setAttribute('aria-expanded', 'false');
  const shut = () => { panel.hidden = true; button.setAttribute('aria-expanded', 'false'); };
  button.addEventListener('click', () => {
    const open = panel.hidden;
    document.querySelectorAll('.pop').forEach((p) => { p.hidden = true; });
    if (!open) { shut(); return; }
    panel.hidden = false; button.setAttribute('aria-expanded', 'true'); fill(panel);
  });
  panel.addEventListener('click', (e) => { if (e.target.closest('a')) shut(); });
  return h('div.rel', null, button, panel);
}
document.addEventListener('click', (e) => { if (!e.target.closest('.rel')) document.querySelectorAll('.pop').forEach((p) => { p.hidden = true; }); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') document.querySelectorAll('.pop').forEach((p) => { p.hidden = true; }); });

function bell() {
  const button = h('button.icon-btn', { id: 'bell', type: 'button', 'aria-label': 'Notifications' }, icon('bell'), h('span.dot', { hidden: true }));
  return popup(button, (panel) => load(panel, async () => {
    const { items, count } = await alerts.waiting(view.project);
    dot(count);
    const roles = me.access.roles.map((r) => r.name).join(', ');
    return [h('h4', null, 'Notifications', roles && h('span.muted', null, ` · ${roles}`)), items.length ? items.slice(0, alerts.SHOWN).map(alerts.alertLine)
      : h('p.empty', null, 'You are all caught up.'), h('a.it.foot', { href: '#/notifications' }, count > alerts.SHOWN ? `${count - alerts.SHOWN} more · open the Notification Center` : 'Open the Notification Center')];
  }));
}
function dot(count) {
  const node = document.querySelector('#bell .dot');
  if (node) { node.hidden = !count; node.textContent = Math.min(count ?? 0, 99); }
}

/** The numbers beside the menu and on the bell. Missing ones are simply not shown. */
async function counts() {
  const user = me.access?.user_id;
  const [bellNow, board] = await Promise.all([alerts.waiting(view.project).catch(() => null),
    has('analytics.dashboard') && can('analytics.dashboard.view') ? get('analytics/dashboard').catch(() => null) : null]);
  if (!me.access || me.access.user_id !== user) return;
  dot(bellNow?.count);
  const p = board?.panels ?? {};
  // Who sees the whole company's approvals sees how many are open; anyone else, their own.
  const waiting = (ladder) => { const a = p.approvals?.by_ladder?.[ladder]; return p.approvals?.scope === 'company' ? a?.open : a?.waiting_for_me; };
  const found = { approvals: waiting('order'), requisitions: waiting('requisition'), rfq: p.rfq_board?.material_waiting ?? p.requisitions_awaiting_rfq, services: p.rfq_board?.service_waiting,
    comparison: p.to_compare?.count ?? p.rfqs?.ready_to_compare, orders: (p.purchase_orders?.awaiting_acknowledgement ?? 0) + (p.invoices ? p.invoices.to_verify.count + p.invoices.failed_match.count : 0),
    planner: p.procurement_plan?.overdue_to_procure };
  document.querySelectorAll('#side .nav a').forEach((a) => {
    a.querySelector('.cnt')?.remove();
    if (found[a.dataset.id]) a.append(h('span.cnt', null, String(found[a.dataset.id])));
  });
}

function projectChooser(all) {
  const select = h('select.proj', { id: 'projSel', 'aria-label': 'Project', onchange: () => {
    view.project = select.value || null;
    alerts.waiting(view.project).then((now) => dot(now.count), () => {});
    const [whole, search = ''] = location.hash.split('?');
    const [, screen, id] = whole.split('/');
    const params = new URLSearchParams(search);
    params.delete('project'); params.delete('project_id'); params.delete('after');
    const list = screen === 'budget' && id && view.project ? `#/budget/${view.project}` : `#/${screen}`;
    const path = id && !STAYS.has(screen) ? list : whole;
    const next = `${path}${params.size ? `?${params}` : ''}`;
    if (next === location.hash) draw(); else location.hash = next;
  } }, h('option', { value: '' }, 'All projects'));
  select.append(...all.map((p) => h('option', { value: p.id }, `${p.code} · ${p.name}`)));
  return select;
}
/** The names in the menu that go with the project in the top bar. */
const rename = () => menu().forEach(([, items]) => items.forEach(([id, name]) => {
  // The name, never the icon before it (also a span).
  const label = document.querySelector(`#side a[data-id="${id}"] > span:not(.ico)`);
  if (label) label.textContent = called(id, name);
}));

/** Only on a demonstration: change to another person of the invented company in one step. */
function swapPerson() {
  if (!demo.logins.length) return null;
  const mine = demo.mine(me.access);
  const select = h('select', { 'aria-label': 'Login as', onchange: async () => {
    const next = demo.people().find((p) => p.identifier === select.value);
    if (!next) return;
    select.disabled = true;
    try { await post('auth/logout'); clear(null); await post('auth/login', { identifier: next.identifier, password: next.password }); history.replaceState(null, '', '#/'); await start(); } catch (err) { report(err); draw(); }
  } }, !mine && h('option', { value: '' }, 'Choose…'), demo.people().map((p) => h('option', { value: p.identifier, selected: p === mine }, `${p.role} – ${p.name}`)));
  return h('div.swap', null, h('span', null, 'Login as'), select);
}

function tourButton() {
  const box = popup(h('button.btn', { id: 'tourBtn', type: 'button', 'aria-haspopup': 'true' }, 'Tour'), (panel) => panel.replaceChildren(...[['main', 'Walk me through the app'], ['page', 'Explain this screen']]
    .map(([kind, text]) => h('button.it', { type: 'button', onclick: () => { panel.hidden = true; tour.start(kind, open); } }, text))));
  box.classList.add('tourRel');
  return box;
}

function frame(all) {
  const buyer = me.access.org_kind === 'buyer';
  const side = buildMenu([h('div.logo', null, 'G'), h('div', null, h('b', null, 'GoXL'), h('small', null, 'Procurement Suite'))],
    menu().map(([group, items]) => [group, items.map(([id, name]) => h('a', { href: `#/${id}`, 'data-id': id }, icon(ICONS[id]), h('span', null, called(id, name)), isPreview(id) && h('em', { title: 'Preview – not connected yet' }, h('span.sr', null, 'preview'))))]),
    h('div.foot', null, demo.logins.length ? 'Demonstration · invented company and figures' : me.access.org_name ?? ''), buyer);
  const roles = me.access.roles.map((r) => r.name).join(', ');
  root.replaceChildren(side,
    h('header', { id: 'top' },
      h('button.icon-btn', { id: 'menuBtn', type: 'button', 'aria-label': 'Menu', 'aria-controls': 'side', 'aria-expanded': 'false', title: 'Menu  ( / )', onclick: sideMenu.toggle }, icon('menu')),
      h('div.crumb', null, h('span', null, ''), h('small', null, me.access.org_name ?? '')),
      h('div.right', null, buyer && tourButton(), buyer && projectChooser(all), swapPerson(), bell(),
        h('button.icon-btn', { type: 'button', 'aria-label': 'Sign out', title: 'Sign out', onclick: signOut }, icon('logout')),
        popup(h('button.avatar', { type: 'button', 'aria-label': 'Who is signed in' }, initials(me.access.full_name)),
          (panel) => panel.replaceChildren(h('div.who', null, h('b', null, me.access.full_name ?? ''), h('small', null, me.access.org_name ?? ''), h('p', { style: 'margin:8px 0 0' }, roles && badge(roles, 'note'))))))),
    h('main', { id: 'main', tabIndex: -1 }),
    ...(menu().some(([, items]) => items.some(([id]) => id === 'assistant')) ? [h('a', { id: 'ask', href: '#/assistant' }, icon('spark'), h('span', null, 'Ask AI'))] : []), edge());
  counts();
  if (buyer) tour.offer(open);
}

function draw() {
  if (!me.access) { tour.stop(); document.body.classList.remove('nav-auto'); gate(root, note, start); note = null; return; }
  const items = menu().flatMap(([, list]) => list);
  const route = readRoute();
  if (!route.screen) {
    // The person GoXL named to take over as Super Admin came to do that.
    const first = items.find(([id]) => id === 'recovery') ?? items.find(([id]) => id === 'home') ?? items.find(([id]) => id === 'dashboard') ?? items[0];
    if (first) { location.replace(`#/${first[0]}`); return; }
  }
  const item = [...items, ...(open('boq') ? [BOQ] : [])].find(([id]) => id === route.screen);
  const main = document.getElementById('main');
  document.querySelectorAll('#side a').forEach((a) => {
    a.classList.toggle('on', a.dataset.id === route.screen);
    if (a.dataset.id === route.screen) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  document.getElementById('side').sort();
  place(item && route.screen, codes.get(view.project));
  document.querySelector('#top .crumb span').textContent = item ? called(item[0], item[1]) : '';
  document.getElementById('ask')?.toggleAttribute('hidden', route.screen === 'assistant');
  const chooser = document.querySelector('#top .proj');
  if (chooser) { chooser.value = view.project ?? ''; rename(); }
  document.title = `${item ? called(item[0], item[1]) : 'GoXL Procurement'} · GoXL Procurement`;
  main.className = '';
  if (!item) {
    load(main, () => page('Not available', 'This screen does not exist, or your company or role does not include it.'));
    return;
  }
  load(main, () => item[2](route));
}

let note = null;
async function start() {
  await readMe();
  session.userId = me.access.user_id;
  const all = me.access.org_kind === 'buyer' ? await projects().catch(() => []) : [];
  models.clear(); codes.clear();
  all.forEach((p) => { models.set(p.id, p.business_model); codes.set(p.id, p.code); });
  view.project = null;
  frame(all);
  draw();
}
function clear(why) {
  me.access = null;
  me.capabilities = new Set();
  me.recovery = null;
  session.userId = null;
  view.project = null;
  forget();
  closeDialogs();
  note = why;
  draw();
}
/** A demonstration's server restarts often, and forgets who was signed in: the same person is
 * signed in again and stays on the same page. Anywhere else, the sign-in page opens. */
let returning = false;
session.ended = (why) => {
  if (!me.access || returning) return;
  const mine = !why && demo.mine(me.access);
  if (!mine) { clear(why ?? 'Your session has ended. Sign in again.'); return; }
  returning = true;
  session.userId = null;
  forget();
  post('auth/login', { identifier: mine.identifier, password: mine.password }).then(start)
    .then(() => toast('The demo server restarted, so you were signed in again. Entries added before that are gone.'))
    .catch(() => clear('Your session has ended. Sign in again.'))
    .finally(() => { returning = false; });
};
async function signOut() {
  try { await post('auth/logout'); } catch (err) { if (err.status !== 401) { report(err); return; } }
  history.replaceState(null, '', '#/');
  clear(null);
  scrollTo(0, 0);
}

onChanged(() => { draw(); if (me.access) counts(); });
window.addEventListener('hashchange', () => { closeDialogs(); draw(); });
if (location.pathname.startsWith('/reset-password')) draw();
else demo.read(() => root.replaceChildren(h('p.muted.pad', { role: 'status' }, 'Starting the server. This can take a minute or two…'))).then(start).catch((err) => { if (err.status !== 401) note = err.message; draw(); });

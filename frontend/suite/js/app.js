/* The frame around every screen: who is signed in, the menu they get, and which screen the
 * address asks for. An address is #/screen/id?filter=value. */
import { post, session } from './api.js';
import { gate } from './gate.js';
import { can, has, me, readMe } from './me.js';
import { closeDialogs, h, load, onChanged, page, report } from './ui.js';
import { forget } from './lookups.js';
import * as overview from './screens/overview.js';
import * as plan from './screens/plan.js';
import * as source from './screens/source.js';
import * as buy from './screens/buy.js';
import * as stock from './screens/stock.js';
import * as money from './screens/money.js';
import * as insights from './screens/insights.js';
import * as admin from './screens/admin.js';
import * as portal from './screens/portal.js';

const root = document.getElementById('app');

/* [address, name, screen, licence, any of these permissions]. No permission listed: anyone
 * in the company. */
const BUYER = [
  ['Overview', [
    ['ceo', 'CEO Summary', overview.ceo, 'analytics.dashboard', ['analytics.ceo_summary.view']],
    ['dashboard', 'Dashboard', overview.dashboard, 'analytics.dashboard', ['analytics.dashboard.view']],
    ['departments', 'Department Views', overview.departments, null, ['projects.view', 'projects.view_all']],
  ]],
  ['Plan & Request', [
    ['tender', 'Tender & AI Extraction', plan.tender, 'capex.setup', ['capex.tender.view']],
    ['planner', 'Procurement Planner', plan.planner, 'planner.schedule', ['planner.view']],
    ['budget', 'Projects & Budget', plan.budget, null, ['projects.view', 'projects.view_all']],
    ['materials', 'Material Master', plan.materialMaster, 'materials.catalogue', ['materials.view']],
    ['svcmaster', 'Service Master', plan.serviceMaster, 'services.catalogue', ['services.view']],
    ['requisitions', 'Requisitions', plan.requisitions, 'requisitions.core', ['requisitions.view', 'requisitions.view_all']],
  ]],
  ['Source', [
    ['vendors', 'Vendors', source.vendors, 'vendors.management', ['vendors.view']],
    ['rfq', 'RFQ Management', source.rfq, 'rfq.core', ['rfq.view', 'rfq.view_all']],
    ['comparison', 'Quotation Comparison', source.comparison, 'quotations.core', ['quotations.view', 'quotations.view_all']],
    ['market', 'Market Rates', source.market, 'market_rates.intelligence', ['market_rates.view']],
    ['negotiation', 'Negotiation', source.negotiation, 'negotiation.core', ['negotiation.view']],
  ]],
  ['Approve & Buy', [
    ['approvals', 'Approvals', buy.approvals],
    ['bulk', 'Bulk Orders', buy.bulk, 'bulk_orders.core', ['bulk_orders.view']],
    ['orders', 'POs, Delivery & Invoices', buy.orders, 'purchase_orders.core', ['purchase_orders.view', 'purchase_orders.view_all', 'invoices.view', 'invoices.verify']],
    ['receiving', 'Receiving & GRN', stock.receiving, 'receiving.core', ['receiving.view', 'receiving.record', 'receiving.confirm']],
    ['services', 'Service Orders', buy.serviceOrders, 'service_orders.orders', ['service_orders.view']],
    ['payables', 'Payables', money.payables, 'payables.ledger', ['payables.view', 'payables.pay']],
    ['ledger', 'Party Ledger & Bank', money.ledger, 'payables.ledger', ['payables.view', 'payables.pay']],
    ['gst', 'GST & ITC', money.gst, 'payables.ledger', ['payables.gst.view']],
    ['inventory', 'Inventory & Assets', stock.inventory, 'inventory.core', ['inventory.view']],
  ]],
  ['Insights', [
    ['reports', 'Reports & Analytics', insights.reports, 'reporting.insights', ['reporting.reports.view']],
    ['history', 'Past Data & Forecast', insights.history, 'reporting.insights', ['reporting.view']],
    ['notifications', 'Notification Center', insights.notifications],
    ['assistant', 'Procurement Assistant', insights.assistant, 'procurement_assistant.chat', ['procurement_assistant.use']],
  ]],
  ['Super Admin', [
    ['company', 'Company Profile', admin.company, null, ['organisations.configure']],
    ['setup', 'Project & CAPEX Setup', admin.setup, 'capex.setup', ['capex.view', 'capex.manage']],
    ['teams', 'Project Teams', admin.teams, null, ['projects.view', 'projects.view_all']],
    ['workflow', 'Approval Workflow', admin.workflow, null, ['workflow.setup']],
    ['config', 'Organisation Setup & Rules', admin.config, null, ['organisations.configure', 'access.manage']],
    ['access', 'Users & Access Control', admin.access, null, ['access.manage']],
    ['activity', 'Activity Log', admin.activity, null, ['history.view']],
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
  ['notifications', 'Notifications', insights.notifications],
]]];
const PLATFORM = [['GoXL Platform', [
  ['platform', 'Companies', admin.platform],
  ['wpi', 'Market Rate Files', admin.wpi],
]]];

const everything = () => ({ vendor: VENDOR, platform: PLATFORM }[me.access.org_kind] ?? BUYER);
const allowed = ([, , , licence, permissions]) => (!licence || me.access.org_kind !== 'buyer' || has(licence))
  && (!permissions || can(...permissions));
const menu = () => everything().map(([group, items]) => [group, items.filter(allowed)]).filter(([, items]) => items.length);

/** The address as the screens use it. `link({tab:'x'})` is the same place with one change. */
function readRoute() {
  const [path, search = ''] = location.hash.replace(/^#\/?/, '').split('?');
  const [screen, ...rest] = path.split('/').filter(Boolean).map(decodeURIComponent);
  const params = new URLSearchParams(search);
  const link = (changes = {}, to = [screen, ...rest]) => {
    const next = new URLSearchParams(changes.fresh ? {} : params);
    for (const [k, v] of Object.entries(changes)) {
      if (k === 'fresh') continue;
      if (v === null || v === '') next.delete(k); else next.set(k, v);
    }
    const query = next.toString();
    return `#/${to.map(encodeURIComponent).join('/')}${query ? `?${query}` : ''}`;
  };
  return { screen, id: rest[0], part: rest[1], params, link };
}

function frame() {
  const side = h('nav', { id: 'side', 'aria-label': 'Main menu' },
    h('div.brand', null, 'GoXL Procurement', h('small', null, me.access.org_name ?? '')),
    menu().map(([group, items]) => [h('h2', null, group), items.map(([id, name]) => h('a', { href: `#/${id}`, 'data-id': id }, name))]));
  const roles = me.access.roles.map((r) => r.name).join(', ');
  root.replaceChildren(side,
    h('header', { id: 'top' },
      h('button.btn', { id: 'menuBtn', type: 'button', 'aria-label': 'Menu', onclick: () => side.classList.toggle('open') }, '☰'),
      h('b.crumb', null, ''),
      h('div.who', null, me.access.full_name ?? '', h('small', null, roles)),
      h('button.btn', { type: 'button', onclick: signOut }, 'Sign out')),
    h('main', { id: 'main', tabIndex: -1 }));
}

function draw() {
  if (!me.access) { gate(root, note, start); note = null; return; }
  const items = menu().flatMap(([, list]) => list);
  const route = readRoute();
  if (!route.screen) {
    const first = items.find(([id]) => id === 'dashboard') ?? items[0];
    if (first) { location.replace(`#/${first[0]}`); return; }
  }
  const item = items.find(([id]) => id === route.screen);
  const main = document.getElementById('main');
  document.getElementById('side').classList.remove('open');
  document.querySelectorAll('#side a').forEach((a) => {
    a.classList.toggle('on', a.dataset.id === route.screen);
    if (a.dataset.id === route.screen) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  document.querySelector('.crumb').textContent = item?.[1] ?? '';
  document.title = `${item?.[1] ?? 'GoXL Procurement'} · GoXL Procurement`;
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
  frame();
  draw();
}
function clear(why) {
  me.access = null;
  me.capabilities = new Set();
  session.userId = null;
  forget();
  closeDialogs();
  note = why;
  draw();
}
session.ended = (why = 'Your session has ended. Sign in again.') => { if (me.access) clear(why); };
async function signOut() {
  try { await post('auth/logout'); } catch (err) { if (err.status !== 401) { report(err); return; } }
  history.replaceState(null, '', '#/');
  clear(null);
}

onChanged(draw);
window.addEventListener('hashchange', () => { closeDialogs(); draw(); });
if (location.pathname.startsWith('/reset-password')) draw();
else start().catch((err) => { if (err.status !== 401) note = err.message; draw(); });

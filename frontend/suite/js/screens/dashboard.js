/* The Dashboard, in the order and the look of the prototype: what needs attention, service
 * orders, the RFQ board, the boxes, the work lists and the charts. What this system has and
 * the prototype does not (stock, past purchases, assets, late bills, the projects) is below.
 * A part without figures from the back end is left out. */
import { get } from '../api.js';
import { PAL, chart } from '../charts.js';
import { date, human, number, short } from '../format.js';
import { demo } from '../gate.js';
import { icon } from '../icons.js';
import { projects } from '../lookups.js';
import { can, has, isRole, me } from '../me.js';
import { absent, badge, boxes, card, filters, h, kpi, link, loaded, muted, page, table, tabs } from '../ui.js';
import { KPI, byProject, drawn, many, nameOf } from './overview.js';

const TITLES = { management: 'Management', procurement: 'Procurement', engineering: 'Engineering', finance: 'Accounts & Finance' };
const STAGES = { order_released: 'Order released', final_approval: 'Final approval', negotiation: 'Negotiation', awaiting_release: 'Awaiting release', compare: 'Compare & approve',
  submitted: 'Submitted', rfq_issued: 'RFQ issued', quotes_received: 'Quotes received', pending_approval: 'Pending approval', po_issued: 'PO issued', delivered: 'Delivered' };
const TONES = { order_released: 'good', delivered: 'good', po_issued: 'note', final_approval: 'wait', pending_approval: 'wait', awaiting_release: 'wait', submitted: 'wait', negotiation: 'ai', compare: 'note', rfq_issued: 'note', quotes_received: 'note', collecting_quotes: 'note' };
const NONE = new Map();                      // these rows carry their own names
const mark = (tone, text) => h(`span.badge.${tone}`, null, text);
const stage = (s, text) => mark(TONES[s] ?? 'note', text ?? STAGES[s] ?? human(s));
const urgency = (p) => mark(p === 'critical' ? 'bad' : p === 'urgent' ? 'wait' : 'note', human(p));
/** The number on top and what it is about below, as in every list of the prototype. */
const two = (top, under, href) => h('div', null, href ? link(top, href) : h('b', null, top), h('small', null, under));
const more = (href) => h('a.btn', { href }, 'Open');

/* ---------- boxes ---------- */

const box = (when, ...rest) => when && rest;
const late = (n) => (n ? 'red' : 'em');
const BOXES = {
  budget: ({ budget: b }) => box(b, 'Total procurement budget', short(b?.approved_capex_paise), { icon: 'wallet', note: `approved CAPEX · ${many(b?.projects, 'project')}` }),
  count: ({ orders_total: n, to_receive: r }) => box(n !== undefined, 'Total purchase orders', String(n), { icon: 'receipt', note: `${r?.count ?? 0} still to arrive`, href: '#/orders' }),
  value: ({ committed: c }) => box(c, 'Total procurement value', short(c?.committed_paise), { icon: 'trend', tone: 'em', note: c?.share_of_capex_bp ? `${Math.round(c.share_of_capex_bp / 100)}% of budget committed` : 'orders placed' }),
  savings: ({ savings: s }) => box(s, 'Total savings achieved', short(s?.achieved_paise), { icon: 'shield', tone: 'em', note: 'against tender rates' }),
  rfqs: KPI.rfqs,
  approvals: KPI.approvals,
  coming: ({ to_receive: r }) => box(r, 'Pending deliveries', String(r?.count), { icon: 'truck', note: 'open purchase orders', href: '#/orders' }),
  delayed: ({ late_orders: l, needed_soon: n }) => box(l || n, 'Delayed procurement items', String((l?.count ?? 0) + (n?.count ?? 0)), { icon: 'alert', tone: late((l?.count ?? 0) + (n?.count ?? 0)),
    note: `${many(l?.count ?? 0, 'late order')} · ${n?.count ?? 0} needed within ${n?.within_days ?? 15} days, no order`, href: '#/orders' }),
  toSend: ({ to_send: s }) => box(s, 'Requisitions awaiting RFQ', String(s?.count), { icon: 'file', tone: late(s?.count), note: `${s?.critical} critical`, href: '#/rfq?tab=queue' }),
  // The same count as the list below: one in negotiation is no longer waiting to be compared.
  compare: (p) => KPI.compare(p.to_compare && p.rfqs ? { rfqs: { ...p.rfqs, ready_to_compare: p.to_compare.count } } : p),
  negotiations: KPI.negotiations,
  ack: ({ purchase_orders: o }) => box(o, 'POs awaiting acknowledgement', String(o?.awaiting_acknowledgement), { icon: 'clock', tone: o?.awaiting_acknowledgement ? 'amb' : 'em', note: 'waiting for the vendor', href: '#/orders' }),
  open: ({ open_requisitions: q }) => box(q, 'Open requisitions', String(q?.count), { icon: 'file', note: `${q?.critical} critical`, href: '#/requisitions' }),
  waiting: (p) => box(p.requisitions_awaiting_rfq !== undefined, 'Awaiting RFQ', String(p.requisitions_awaiting_rfq), { icon: 'clock', tone: p.requisitions_awaiting_rfq ? 'amb' : 'em', note: 'with procurement' }),
  due: ({ to_receive: d }) => box(d, `Deliveries due in ${d?.within_days} days`, String(d?.due_soon), { icon: 'truck', tone: d?.due_soon ? 'amb' : 'em', note: 'to receive and check at site', href: '#/receiving' }),
  closing: (p) => (isRole('engineering_head') || !p.open_requisitions ? BOXES.mine(p, 'technical clearance')
    : ['Delivered', String(p.open_requisitions.delivered), { icon: 'check', tone: 'em', note: 'requisitions fully received' }]),
  mine: ({ approvals: a }, note = 'budget and payment check') => box(a, 'Approvals waiting for me', String(a?.waiting_for_me), { icon: 'check', tone: a?.waiting_for_me ? 'red' : 'em', note, href: '#/approvals' }),
  verify: KPI.verify, mismatch: KPI.mismatch,
  ready: ({ invoices: i }) => box(i, 'Ready for payment', String(i?.awaiting_payment_approval.count + i?.ready_to_pay.count), { icon: 'wallet', tone: 'em', note: short(i?.awaiting_payment_approval.value_paise + i?.ready_to_pay.value_paise), href: '#/orders?tab=invoices' }),
};

/* ---------- lists ---------- */

const list = (title, data, columns, href, options) => data && table(data.rows, columns, { names: NONE, ...options }).then((t) => card(title, t, href && more(href), many(data.count, 'item')));
const requisition = ['Requisition', (r) => two(r.number, r.description, `#/requisitions/${r.id}`)];
const need = ['Need by', (r) => date(r.required_by)];
const LISTS = {
  toSend: (p) => list('Requisitions awaiting RFQ', p.to_send, [requisition, ['Priority', (r) => urgency(r.priority)], need], '#/rfq?tab=queue', { empty: 'All requisitions have RFQs.' }),
  compare: (p) => list('Quotations ready for comparison', p.to_compare, [['RFQ', (r) => two(r.number, r.description, `#/rfq/${r.id}`)], ['Responses', (r) => `${r.quoted} / ${r.invited}`]], '#/comparison',
    { empty: 'No RFQ has enough responses yet.', acts: (r) => h('a.btn.em', { href: `#/comparison/${r.id}` }, 'Compare') }),
  progress: (p) => list('My requisitions in progress', p.open_requisitions, [requisition, ['Status', (r) => stage(r.stage)], need], '#/requisitions', { empty: 'Nothing is in progress.' }),
  receive: (p) => list('Deliveries to receive', p.to_receive, [['PO', (o) => two(o.number, o.vendor ?? 'Vendor', `#/orders/${o.id}`)], ['Due', (o) => h('div', null, date(o.due), o.days_late > 0 && h('small.bad', null, 'overdue'))],
    ['Pending quantity', (o) => o.pending.map((l) => `${number(l.quantity)} ${l.uom}`).join(', ')]], '#/receiving', { empty: 'No deliveries pending.' }),
  invoices: (p) => list('Invoice queue', p.invoice_queue, [['Invoice', (i) => two(i.invoice_no, `${i.po_number} · ${i.vendor ?? 'Vendor'}`, `#/orders/invoice/${i.id}`)], ['total_paise', 'Amount'],
    ['Match', (i) => (i.match === 'passed' ? h('span.good', null, '✓ Pass') : i.match === 'mismatch' ? h('span.bad', null, '✕ Mismatch') : h('span.muted', null, 'Not checked yet'))], ['Status', (i) => badge(i.status)]],
  '#/orders?tab=invoices', { empty: 'No open invoices.' }),
};

const panel = (title, note, href, open, figures, ...rest) => card(title, [h('div.kpis.five', null, figures.map((f) => kpi(...f))), ...rest], h('a.btn', { href }, open), note);

const services = async ({ service_board: s }) => s && panel('Service orders – accrual & billing', 'contractor work orders, running bills and what is accrued but unpaid', '#/services', 'Open service orders', [
  ['Service orders', String(s.orders), { icon: 'file', note: `${s.active} active · ${short(s.value_paise)} value` }],
  ['Billed to date', short(s.billed_paise), { icon: 'receipt', note: `unbilled ${short(s.unbilled_paise)}` }],
  ['Bills awaiting action', String(s.to_certify + s.to_approve), { icon: 'clock', tone: s.to_certify + s.to_approve ? 'amb' : '', note: `${s.to_certify} to certify · ${s.to_approve} to approve` }],
  ['Accrued payable', short(s.accrued_paise), { icon: 'wallet', tone: 'amb', note: 'certified or approved, not paid' }],
  ['Retention held', short(s.retention_held_paise), { icon: 'shield', note: 'kept back from contractors' }],
], await table(s.rows, [['Service order', (o) => two(o.number, o.title, `#/services/${o.id}`)], ['Contractor', (o) => o.vendor ?? '—'], ['bills_open', 'Bills open'],
  ['To certify', (o) => (o.to_certify_paise ? short(o.to_certify_paise) : '–')], ['Accrued payable', (o) => (o.accrued_paise ? h('b', null, short(o.accrued_paise)) : '–')]],
{ names: NONE, empty: 'No bills pending. Nothing accrued.', acts: (o) => h('a.btn', { href: `#/services/${o.id}` }, 'Open') }));

const board = async ({ rfq_board: b }) => {
  if (!b) return null;
  const rows = h('div');
  const pick = h('div.pickrow', { role: 'group', 'aria-label': 'Kind of RFQ' });
  const show = async (kind) => {
    pick.replaceChildren(...[['', 'All'], ['material', 'Materials'], ['service', 'Services']].map(([k, text]) => h(`button.btn${k === kind ? '.primary' : ''}`, { type: 'button', 'aria-pressed': String(k === kind), onclick: () => show(k) }, text)));
    rows.replaceChildren(await table(b.rows.filter((r) => !kind || r.kind === kind).slice(0, 8), [
      ['RFQ', (r) => two(r.number, [r.requisition, r.project].filter(Boolean).join(' · '), `#/rfq/${r.id}`)], ['Type', (r) => mark(r.kind === 'service' ? 'ai' : 'note', human(r.kind))], ['Material / services', (r) => r.description],
      ['Vendors', (r) => h('span', null, h('b', null, String(r.quoted)), `/${r.invited} quoted`)], ['Deadline', (r) => date(r.deadline)],
      ['Stage', (r) => stage(r.stage, r.stage === 'collecting_quotes' ? `${r.quoted} of ${r.invited} quotes in` : undefined)],
    ], { names: NONE, empty: 'No RFQs yet.', acts: (r) => h('a.btn', { href: r.quoted ? `#/comparison/${r.id}` : `#/rfq/${r.id}` }, r.quoted ? 'Compare' : 'Open') }));
  };
  await show('');
  return panel('RFQ management – materials & services', 'requisition → RFQ → quotes → compare & negotiate → approval → order', '#/rfq', 'Open RFQ management', [
    ['Material RFQs open', String(b.material_open), { icon: 'box', tone: 'em', note: `${many(b.material_waiting, 'requisition')} waiting` }],
    ['Service RFQs open', String(b.service_open), { icon: 'gear', tone: 'em', note: `${many(b.service_waiting, 'requisition')} waiting` }],
    ['Vendor quotes awaited', String(b.quotes_awaited), { icon: 'clock', tone: b.quotes_awaited ? 'amb' : '', note: 'across open RFQs' }],
    ['Final approval', String(b.final_approval), { icon: 'shield', tone: b.final_approval ? 'amb' : '', note: 'award waiting for a decision' }],
    ['Total RFQs', String(b.total), { icon: 'send', note: `${b.service_total} service · ${b.material_total} material` }],
  ], pick, rows);
};

const attention = (p) => {
  const say = [
    ...(p.needed_soon?.rows ?? []).map((r) => [r.number, r.description, r.days_left < 0 ? `was needed ${many(-r.days_left, 'day')} ago` : `needed in ${many(r.days_left, 'day')}`, `– still ${(STAGES[r.stage] ?? r.stage).toLowerCase()}`, `#/requisitions/${r.id}`]),
    ...(p.late_orders?.rows ?? []).map((o) => [o.number, 'delivery', `${many(o.days_late, 'day')} late`, `– ${o.vendor ?? 'vendor'}`, `#/orders/${o.id}`]),
  ];
  return say.length > 0 && h('div.notice', null, h('b', null, 'Needs attention'), say.map(([number_, ...rest]) => h('div', null, link(number_, rest.pop()), ` ${rest.join(' ')}`)));
};

/* ---------- charts ---------- */

const CYCLE = { requisition_approval: ['Requisition approval', 1], vendor_identification: ['Vendor identification', 1], rfq_distribution: ['RFQ distribution', 0.5], quotation_collection: ['Quotation collection', 5],
  comparative_statement: ['Comparative statement', 0.5], negotiation: ['Negotiation', 3], po_approval: ['PO approval', 2] };
const firstWords = (name) => name.split(' ').slice(0, 2).join(' ');
const GRAPHS = {
  budget: ({ by_project: p }) => p?.length > 0 && ['Budget vs actual procurement', 'by project', chart({ money: true, labels: p.map((x) => x.code), sets: [
    { name: 'Tender estimate', color: PAL.grey, values: p.map((x) => x.tender_value_paise) }, { name: 'Approved CAPEX', color: PAL.navy, values: p.map((x) => x.approved_capex_paise) },
    { name: 'Committed', color: PAL.em, values: p.map((x) => x.committed_paise) }, ...(p.some((x) => x.received_paise !== null) ? [{ name: 'Actual (received)', color: PAL.em2, values: p.map((x) => x.received_paise) }] : [])] })],
  spend: ({ by_project: p }) => p?.some((x) => x.committed_paise) && ['Project-wise procurement spending', 'committed value',
    chart({ kind: 'ring', money: true, legendAt: 'bottom', labels: p.map((x) => `${x.code} · ${human(x.business_model)}`), sets: [{ values: p.map((x) => x.committed_paise ?? 0) }] })],
  trend: ({ committed: c }, months) => {
    const rows = lastMonths(c?.by_month ?? [], months);
    return rows.length > 0 && ['Monthly purchase trends', 'orders placed', chart({ money: true, labels: rows.map((m) => m.text), sets: [{ values: rows.map((m) => m.value), color: rows.map((_, i) => (i === rows.length - 1 ? PAL.em : PAL.navy2)) }] })];
  },
  vendor: ({ top_vendors: v }) => v && ['Vendor performance', 'top vendors by score', chart({ kind: 'across', min: Math.min(50, ...v.flatMap((x) => [x.score, x.on_time_pct ?? 50])), max: 100, labels: v.map((x) => firstWords(x.name)), sets: [
    { name: 'Overall score', color: PAL.navy2, values: v.map((x) => x.score) }, { name: 'On-time %', color: PAL.em, values: v.map((x) => x.on_time_pct) }] })],
  prices: ({ price_distribution: d }) => {
    if (!d) return null;
    const all = d.flatMap((x) => x.share_of_tender_bp).filter((x) => x !== null).map((x) => x / 100);
    return ['L1 vs L2 vs L3 price distribution', 'landed rate as % of tender rate', chart({ min: Math.min(90, Math.floor(Math.min(...all) / 5) * 5), axis: '% of tender rate', format: (x) => `${number(String(Math.round(x * 10) / 10))}%`, labels: d.map((x) => x.rfq),
      sets: [['L1', PAL.em], ['L2', PAL.blue], ['L3', PAL.amb]].map(([name, color], n) => ({ name, color, values: d.map((x) => (x.share_of_tender_bp[n] === null ? null : x.share_of_tender_bp[n] / 100)) })) })];
  },
  cycle: ({ cycle_time: c }) => {
    if (!c) return null;
    const goals = demo.logins.length > 0;             // invented, like the rest of the demonstration
    return ['Procurement cycle time', goals ? 'average days per stage against demo targets' : 'average days per stage', chart({ axis: 'days', format: (x) => number(String(x)), labels: c.map((x) => CYCLE[x.stage][0]), sets: [
      { name: 'Actual (days)', color: c.map((x) => (goals && x.days > CYCLE[x.stage][1] ? PAL.red : PAL.em)), values: c.map((x) => x.days) },
      ...(goals ? [{ name: 'Demo target', color: PAL.grey, values: c.map((x) => CYCLE[x.stage][1]) }] : [])] })];
  },
  holders: ({ approvals: a }) => a && Object.keys(a.waiting_on ?? {}).length > 0 && ['Pending approvals by department', 'requests waiting at each approver',
    chart({ labels: Object.keys(a.waiting_on).map(human), sets: [{ values: Object.values(a.waiting_on), color: PAL.amb }] })],
  stages: ({ requisition_stages: s }) => s?.some((x) => x.count) && ['Requisitions by stage', 'current pipeline', chart({ kind: 'ring', labels: s.map((x) => STAGES[x.stage]), sets: [{ values: s.map((x) => x.count), color: [PAL.blue, PAL.vio, PAL.amb, '#a78bfa', PAL.red, PAL.navy, PAL.em] }] })],
  payable: ({ payable_by_vendor: v }) => v?.length > 0 && ['Payables by vendor', 'invoice value awaiting payment', chart({ money: true, labels: v.map((x) => firstWords(x.vendor)), sets: [{ values: v.map((x) => x.value_paise), color: PAL.navy2 }] })],
};

/** The last `n` calendar months, a month without orders included. */
function lastMonths(rows, n) {
  if (!rows.length) return [];
  const now = new Date();
  return Array.from({ length: n }, (_, i) => new Date(Date.UTC(now.getFullYear(), now.getMonth() - (n - 1 - i), 1))).map((d) => ({
    text: d.toLocaleDateString('en-GB', { month: 'short', year: '2-digit', timeZone: 'UTC' }), value: rows.find((r) => r.month === d.toISOString().slice(0, 7))?.committed_paise ?? 0 }));
}
const graphs = (names, ...given) => names.map((n) => GRAPHS[n](...given)).filter(Boolean).map(([title, note, picture]) => card(title, picture, null, note));

/* ---------- the four dashboards ---------- */

const VIEWS = {
  management: { boxes: [['budget', 'count', 'value', 'savings'], ['rfqs', 'approvals', 'coming', 'delayed']], lists: ['toSend', 'compare'], charts: ['budget', 'spend', 'trend', 'vendor', 'prices', 'cycle', 'holders'],
    more: [['stock', 'low', 'owed', 'overdue']], extra: ['past', 'savings'], parts: [attention, services, board] },
  procurement: { boxes: [['toSend', 'rfqs', 'compare', 'negotiations'], ['approvals', 'ack', 'savings', 'delayed']], lists: ['toSend', 'compare'], charts: ['cycle', 'prices', 'vendor', 'trend'],
    more: [], extra: ['requisitions', 'savings'], parts: [attention, services, board] },
  engineering: { boxes: [['open', 'waiting', 'due', 'closing']], lists: ['progress', 'receive'], charts: ['stages', 'budget'], more: [['stock', 'low', 'raised', 'mine']], extra: ['requisitions', 'assets'], parts: [services] },
  finance: { boxes: [['verify', 'mismatch', 'ready', 'mine']], lists: ['invoices'], charts: ['budget', 'payable'], more: [['owed', 'overdue', 'committed', 'services']], extra: ['trend', 'ageing'], parts: [services] },
};
const row = (table_, names, p) => { const found = names.map((n) => table_[n](p)).filter(Boolean); return found.length > 0 && boxes(found); };

const ask = (route, view) => get('analytics/dashboard', { view, project_id: route.params.get('project_id') ?? undefined, category: route.params.get('category') ?? undefined });

async function body(route, d, all) {
  const v = VIEWS[d.view];
  const p = { ...d.panels, projects_in_scope: d.projects_in_scope };
  const months = route.params.get('months') === '3' ? 3 : 6;
  const [parts, lists, glance] = await Promise.all([
    Promise.all(v.parts.map((part) => part(p))), Promise.all(v.lists.map((n) => LISTS[n](p))),
    p.by_project && byProject(p.by_project).then((t) => card('Projects at a glance', t, null, 'time, budget and orders'))]);
  const extra = [v.more.map((names) => row(KPI, names, p)), glance, drawn(v.extra, p, nameOf(all))].flat(3).filter(Boolean);
  const wide = (x) => x.classList.contains('kpis') || x === glance;
  return [
    filters(route, [
      ['project_id', 'Project', all.map((x) => [x.id, `${x.code} · ${x.name}`])],
      ['category', 'Category', d.categories],
      v.charts.includes('trend') && ['months', 'Purchase trend', [['3', 'Last 3 months'], ['6', 'Last 6 months']], '6'],
    ]),
    d.not_by_category.length > 0 && muted('The category narrows requisitions, RFQs, purchase orders and invoices. Approvals, budgets, service orders and stock are not kept by category, so they stay whole.'),
    parts, v.boxes.map((names) => row(BOXES, names, p)),
    h('div.grid2', null, lists), h('div.grid2', null, graphs(v.charts, p, months)),
    extra.length > 0 && h('h2.more', null, 'More from this system'), extra.filter(wide), h('div.grid2', null, extra.filter((x) => !wide(x))),
    absent(d.not_available), muted(`As of ${date(d.generated_at)}.`),
  ];
}

/** Each person has their own dashboard. The back end offers all four to a Super Admin only. */
export async function dashboard(route) {
  const wanted = route.params.get('tab');
  const [d, all] = await Promise.all([
    ask(route, TITLES[wanted] ? wanted : undefined).catch((err) => { if (err.status === 403 && wanted) return ask(route); throw err; }), projects()]);
  const chosen = all.find((x) => x.id === route.params.get('project_id'));
  const draw = () => body(route, d, all);
  return page(`${TITLES[d.view]} Dashboard`, `${me.access.roles.map((r) => r.name).join(', ')} · ${chosen ? `${chosen.code} – ${chosen.name}` : 'All projects'}`, [
    has('reporting.insights') && can('reporting.reports.view') && h('a.btn', { href: '#/reports' }, icon('bar'), 'Reports'),
    has('requisitions.core') && can('requisitions.raise') && h('a.btn.primary', { href: '#/requisitions' }, icon('plus'), 'New requisition')],
  d.views.length > 1 ? tabs(route, d.views.map((v) => [v, TITLES[v], draw])) : loaded(draw));
}

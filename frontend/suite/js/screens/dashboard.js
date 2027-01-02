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
import { can, has, isRole, me, view } from '../me.js';
import { absent, badge, boxes, card, h, kpi, link, loaded, muted, page, table, tabs } from '../ui.js';
import { KPI, byProject, drawn, many, nameOf } from './overview.js';

const TITLES = { management: 'Management', procurement: 'Procurement', engineering: 'Engineering', finance: 'Accounts & Finance' };
const STAGES = { order_released: 'Order released', order_closed: 'Closed', awaiting_approval: 'Awaiting Approval', final_approval: 'Final approval', negotiation: 'Negotiation', awaiting_release: 'Awaiting release', compare: 'Compare & approve',
  submitted: 'Submitted', rfq_issued: 'RFQ Issued', quotes_received: 'Quotes Received', pending_approval: 'Pending Approval', po_issued: 'PO Issued', delivered: 'Delivered' };
const TONES = { order_released: 'good', delivered: 'good', po_issued: 'note', final_approval: 'wait', pending_approval: 'wait', awaiting_release: 'wait', awaiting_approval: 'wait', submitted: 'blue', negotiation: 'ai', compare: 'note', order_closed: 'note', rfq_issued: 'ai', quotes_received: 'wait', collecting_quotes: 'blue' };
const NONE = new Map();                      // these rows carry their own names
const mark = (tone, text) => h(`span.badge${tone && `.${tone}`}`, null, text);
export const stage = (s, text) => mark(TONES[s] ?? 'note', text ?? STAGES[s] ?? human(s));
export const urgency = (p) => mark(p === 'critical' ? 'bad' : p === 'urgent' ? 'wait' : '', human(p));
/** The number on top and what it is about below, as in every list of the prototype. */
export const two = (top, under, href) => h('div', null, href ? link(top, href) : h('b', null, top), h('small', null, under));
const more = (href) => h('a.btn', { href }, 'Open');

/* ---------- boxes ---------- */

const box = (when, ...rest) => when && rest;
/** Awards and orders: a requisition's own approval is on the requisitions, as in the prototype. */
const chain = (a) => a?.by_ladder?.order ?? { open: 0, open_value_paise: 0, waiting_on: {} };
const late = (n) => (n ? 'red' : 'em');
const BOXES = {
  budget: ({ budget: b }) => box(b, 'Total procurement budget', short(b?.approved_capex_paise), { icon: 'wallet', note: `approved CAPEX · ${many(b?.projects, 'project')}` }),
  count: ({ orders_total: n, committed: c }) => box(n !== undefined, 'Total purchase orders', String(c?.orders ?? n), { icon: 'receipt', note: c && c.orders !== n ? `incl. ${n} live in this system` : 'placed in this system', href: '#/orders' }),
  value: ({ committed: c }) => box(c, 'Total procurement value', short(c?.committed_paise), { icon: 'trend', tone: 'em', note: c?.share_of_capex_bp ? `${Math.round(c.share_of_capex_bp / 100)}% of budget committed` : 'orders placed' }),
  savings: ({ savings: s }) => box(s, 'Total savings achieved', short(s?.achieved_paise), { icon: 'shield', tone: 'em', up: true, note: 'vs tender rates' }),
  rfqs: KPI.rfqs,
  approvals: ({ approvals: a }) => box(a, 'Pending approvals', String(chain(a).open), { icon: 'check', tone: 'amb', note: `${short(chain(a).open_value_paise)} in the chain`, href: '#/approvals' }),
  coming: ({ to_receive: r }) => box(r, 'Pending deliveries', String(r?.count), { icon: 'truck', note: 'open purchase orders', href: '#/orders' }),
  delayed: ({ late_orders: l, needed_soon: n }) => box(l || n, 'Delayed procurement items', String((l?.count ?? 0) + (n?.count ?? 0)), { icon: 'alert', tone: late((l?.count ?? 0) + (n?.count ?? 0)),
    note: `${l?.count ?? 0} late PO · ${n?.count ?? 0} due ≤${n?.within_days ?? 15} d, no PO`, href: '#/orders' }),
  toSend: ({ to_send: s }) => box(s, 'Requisitions awaiting RFQ', String(s?.count), { icon: 'file', tone: late(s?.count), note: `${s?.critical} critical`, href: '#/rfq?tab=queue' }),
  // The same count as the list below: one in negotiation is no longer waiting to be compared.
  compare: ({ rfqs: q, to_compare: c }) => box(q, 'Quotes ready to compare', String(c?.count ?? q?.ready_to_compare), { icon: 'scale', tone: 'amb', note: `≥${q?.min_quotations} vendors responded`, href: '#/comparison' }),
  saved: (p) => { const k = BOXES.savings(p); return k && ['Savings achieved', k[1], k[2]]; },
  behind: (p) => { const k = BOXES.delayed(p); return k && ['Delayed items', k[1], { ...k[2], note: `POs late or requirement ≤${p.needed_soon?.within_days ?? 15} d` }]; },
  negotiations: (p) => { const k = KPI.negotiations(p); return k && [k[0], k[1], { ...k[2], note: 'rounds in progress' }]; },
  queue: (p) => { const k = BOXES.approvals(p); return k && [k[0], k[1], { ...k[2], note: short(chain(p.approvals).open_value_paise) }]; },
  ack: ({ purchase_orders: o }) => box(o, 'POs awaiting acknowledgement', String(o?.awaiting_acknowledgement), { icon: 'clock', tone: o?.awaiting_acknowledgement ? 'amb' : 'em', note: 'chase vendor', href: '#/orders' }),
  open: ({ open_requisitions: q }) => box(q, 'Open requisitions', String(q?.count), { icon: 'file', note: `${q?.critical} critical`, href: '#/requisitions' }),
  waiting: (p) => box(p.requisitions_awaiting_rfq !== undefined, 'Awaiting RFQ', String(p.requisitions_awaiting_rfq), { icon: 'clock', tone: p.requisitions_awaiting_rfq ? 'amb' : 'em', note: 'with procurement' }),
  due: ({ to_receive: d }) => box(d, `Deliveries due ≤${d?.within_days} days`, String(d?.due_soon), { icon: 'truck', tone: d?.due_soon ? 'amb' : 'em', note: 'GRN / QC needed at site', href: '#/receiving' }),
  closing: (p) => (isRole('engineering_head') || !p.open_requisitions ? BOXES.mine(p, 'technical clearance')
    : ['Delivered', String(p.open_requisitions.delivered), { icon: 'check', tone: 'em', note: 'requisitions fully received' }]),
  mine: ({ approvals: a }, note = 'budget / payment check') => box(a, 'Approvals waiting for me', String(a?.waiting_for_me), { icon: 'check', tone: !a?.waiting_for_me ? 'em' : note === 'technical clearance' ? 'red' : 'amb', note, href: '#/approvals' }),
  verify: (p) => { const k = KPI.verify(p); return k && [k[0], k[1], { ...k[2], note: '3-way match pending' }]; },
  mismatch: (p) => { const k = KPI.mismatch(p); return k && [k[0], k[1], { ...k[2], note: 'PO / GRN / invoice differ' }]; },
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
    ['Pending qty', (o) => o.pending.map((l) => `${number(l.quantity)} ${l.uom}`).join(', '), 'num']], '#/receiving', { empty: 'No deliveries pending.' }),
  invoices: (p) => list('Invoice queue', p.invoice_queue, [['Invoice', (i) => two(i.invoice_no, `${i.po_number} · ${i.vendor ?? 'Vendor'}`, `#/orders/invoice/${i.id}`)], ['total_paise', 'Amount'],
    ['Match', (i) => (i.match === 'passed' ? h('span.good', null, '✓ Pass') : i.match === 'mismatch' ? h('span.bad', null, '✕ Mismatch') : h('span.muted', null, 'Not checked yet'))], ['Status', (i) => (i.status === 'submitted' ? mark('blue', 'Submitted') : badge(i.status))]],
  '#/orders?tab=invoices', { empty: 'No open invoices.' }),
};

const panel = (title, note, href, open, figures, ...rest) => card(title, [h('div.kpis.five', null, figures.map((f) => kpi(...f))), ...rest], h('a.btn', { href }, open), note);

const services = async ({ service_board: s }) => s && panel('Service orders – accrual & billing', 'contractor work orders, running-account bills and what is accrued but unpaid', '#/services', 'Open service orders', [
  ['Service orders', String(s.orders), { icon: 'file', note: `${s.active} active · ${short(s.value_paise)} value` }],
  ['Billed to date', short(s.billed_paise), { icon: 'receipt', note: `incl. GST · unbilled ${short(s.unbilled_paise)}` }],
  ['Bills awaiting action', String(s.to_certify + s.to_approve), { icon: 'clock', tone: s.to_certify + s.to_approve ? 'amb' : '', note: `${s.to_certify} to certify · ${s.to_approve} to approve` }],
  ['Accrued payable', short(s.accrued_paise), { icon: 'wallet', tone: 'amb', note: 'certified / approved, not yet paid' }],
  ['Equipment deployed', String(s.equipment), { icon: 'gear', tone: '', note: 'on contractor orders' }],
], await table(s.rows, [['Service order', (o) => two(o.number, o.title, `#/services/${o.id}`)], ['Contractor', (o) => o.vendor ?? '—'], ['bills_open', 'Bills open', 'num'],
  ['To certify', (o) => (o.to_certify_paise ? short(o.to_certify_paise) : '–'), 'num'], ['Accrued payable', (o) => (o.accrued_paise ? h('b', null, short(o.accrued_paise)) : '–'), 'num']],
{ names: NONE, empty: 'No bills pending. Nothing accrued.', acts: (o) => h('a.btn', { href: `#/services/${o.id}` }, 'Open') }));

const board = async ({ rfq_board: b }) => {
  if (!b || (isRole('project_manager') && !isRole('super_admin'))) return null;     // as in the prototype
  const rows = h('div');
  const pick = h('div.pickrow', { role: 'group', 'aria-label': 'Kind of RFQ' });
  const show = async (kind) => {
    pick.replaceChildren(...[['', 'All'], ['material', 'Materials'], ['service', 'Services']].map(([k, text]) => h(`button.btn${k === kind ? '.primary' : ''}`, { type: 'button', 'aria-pressed': String(k === kind), onclick: () => show(k) }, text)));
    rows.replaceChildren(await table(b.rows.filter((r) => !kind || r.kind === kind).slice(0, 8), [
      ['RFQ', (r) => two(r.number, [r.requisition, r.project].filter(Boolean).join(' · '), `#/rfq/${r.id}`)], ['Type', (r) => mark(r.kind === 'service' ? 'ai' : '', human(r.kind))], ['Material / services', (r) => h('span', null, r.item_code && h('b', null, r.item_code), r.item_code && ' · ', r.description, r.hsn && ' ', r.hsn && h('span.hsn', null, `${r.kind === 'service' ? 'SAC' : 'HSN'} ${r.hsn}`))],
      ['Vendors', (r) => h('span', null, h('b', null, String(r.quoted)), `/${r.invited} quoted`)], ['Deadline', (r) => date(r.deadline)],
      ['Stage', (r) => stage(r.stage, r.stage === 'collecting_quotes' ? `${r.quoted} of ${r.invited} quotes in` : undefined)],
    ], { names: NONE, empty: 'No RFQs yet.', acts: (r) => { const quotes = r.quoted > 0 && !/^order_/.test(r.stage); return h('a.btn', { href: quotes ? `#/comparison/${r.id}` : `#/rfq/${r.id}` }, quotes ? 'Compare' : 'Open'); } }));
  };
  await show('');
  return panel('RFQ management – materials & services', 'one process for both: requisition → RFQ to vendors → quotes → compare & negotiate → approval → order', '#/rfq', 'Open RFQ management', [
    ['Material RFQs open', String(b.material_open), { icon: 'box', tone: 'em', note: `${many(b.material_waiting, 'requisition')} waiting` }],
    ['Service RFQs open', String(b.service_open), { icon: 'gear', tone: 'em', note: `${many(b.service_waiting, 'requisition')} waiting` }],
    ['Vendor quotes awaited', String(b.quotes_awaited), { icon: 'clock', tone: b.quotes_awaited ? 'amb' : '', note: 'across open RFQs' }],
    ['Final approval', String(b.final_approval), { icon: 'shield', tone: b.final_approval ? 'amb' : '', note: 'Finance / CEO' }],
    ['Total RFQs', String(b.total), { icon: 'send', note: `${b.service_total} service · ${b.material_total} material` }],
  ], pick, rows);
};

const attention = (p) => {
  const say = [
    ...(p.needed_soon?.rows ?? []).slice(0, 3).map((r) => [r.number, r.description, r.days_left < 0 ? `was needed ${many(-r.days_left, 'day')} ago` : `needed in ${many(r.days_left, 'day')}`, `– still ${STAGES[r.stage] ?? human(r.stage)}`, `#/requisitions/${r.id}`]),
    ...(p.late_orders?.rows ?? []).map((o) => [o.number, 'delivery', `${many(o.days_late, 'day')} late`, `– ${o.vendor ?? 'vendor'}`, `#/orders/${o.id}`]),
  ];
  return say.length > 0 && h('div.notice.row', null, icon('alert'), h('div', null, h('b', null, 'Needs attention'), say.map(([number_, ...rest]) => h('div', null, h('b', null, link(number_, rest.pop())), ` ${rest.join(' ')}`))));
};

/* ---------- charts ---------- */

const CYCLE = { requisition_approval: ['Requisition approval', 1], vendor_identification: ['Vendor identification', 1], rfq_distribution: ['RFQ distribution', 0.5], quotation_collection: ['Quotation collection', 5],
  comparative_statement: ['Comparative statement', 0.5], negotiation: ['Negotiation', 3], po_approval: ['PO approval', 2] };
const MODEL = { manufacturing_capex: 'Manufacturing', epc: 'EPC' };
const APPROVERS = { engineering_head: 'Engineering Head', procurement_manager: 'Procurement Manager', accounts_finance: 'Accounts / Finance', project_manager: 'Project Manager', super_admin: 'Super Admin' };
const crore = (paise) => (paise === null || paise === undefined ? null : paise / 1e9);
const CRORE = { bare: true, format: (v) => short(v * 1e9) };
export const firstWords = (name) => name.split(' ').slice(0, 2).join(' ');
export const GRAPHS = {
  budget: ({ by_project: p }) => p?.length > 0 && ['Budget vs actual procurement', '₹ Cr by project', chart({ ...CRORE, axis: '₹ Cr', labels: p.map((x) => x.code), sets: [
    { name: 'Tender estimate', color: PAL.grey, values: p.map((x) => crore(x.tender_value_paise)) }, { name: 'Approved CAPEX', color: PAL.navy, values: p.map((x) => crore(x.approved_capex_paise)) },
    { name: 'Committed', color: PAL.em, values: p.map((x) => crore(x.committed_paise)) }, ...(p.some((x) => x.received_paise !== null) ? [{ name: 'Actual (received)', color: PAL.em2, values: p.map((x) => crore(x.received_paise)) }] : [])] })],
  spend: ({ by_project: p }) => p?.some((x) => x.committed_paise) && ['Project-wise procurement spending', 'committed value',
    chart({ kind: 'ring', money: true, legendAt: 'bottom', labels: p.map((x) => `${x.code} · ${MODEL[x.business_model] ?? human(x.business_model)}`), sets: [{ values: p.map((x) => x.committed_paise ?? 0) }] })],
  trend: ({ committed: c }, months) => {
    const rows = lastMonths(c?.by_month ?? [], months);
    return rows.length > 0 && ['Monthly purchase trends', '₹ Cr committed', chart({ ...CRORE, labels: rows.map((m) => m.text), sets: [{ values: rows.map((m) => crore(m.value)), color: rows.map((_, i) => (i === rows.length - 1 ? PAL.em : PAL.navy2)) }] })];
  },
  vendor: ({ top_vendors: v }) => v && ['Vendor performance', 'top vendors by score', chart({ kind: 'across', bare: true, min: Math.min(50, ...v.flatMap((x) => [x.score, x.on_time_pct ?? 50])), max: 100, labels: v.map((x) => firstWords(x.name)), sets: [
    { name: 'Overall score', color: PAL.navy2, values: v.map((x) => x.score) }, { name: 'On-time %', color: PAL.em, values: v.map((x) => x.on_time_pct) }] })],
  prices: ({ price_distribution: d }) => {
    if (!d) return null;
    const all = d.flatMap((x) => x.share_of_tender_bp).filter((x) => x !== null).map((x) => x / 100);
    return ['L1 vs L2 vs L3 price distribution', 'landed rate as % of tender rate', chart({ min: Math.min(90, Math.floor(Math.min(...all) / 5) * 5), axis: '% of tender rate', format: (x) => `${number(String(Math.round(x * 10) / 10))}%`, bare: true, labels: d.map((x) => x.item_code ?? x.rfq),
      sets: [['L1', PAL.em], ['L2', PAL.blue], ['L3', PAL.amb]].map(([name, color], n) => ({ name, color, values: d.map((x) => (x.share_of_tender_bp[n] === null ? null : x.share_of_tender_bp[n] / 100)) })) })];
  },
  cycle: ({ cycle_time: c }) => {
    if (!c) return null;
    const goals = demo.logins.length > 0;             // invented, like the rest of the demonstration
    return ['Procurement cycle time', goals ? 'avg days per stage vs target' : 'avg days per stage', chart({ bare: true, format: (x) => number(String(x)), labels: c.map((x) => CYCLE[x.stage][0]), sets: [
      { name: 'Actual (days)', color: c.map((x) => (goals && x.days > CYCLE[x.stage][1] ? PAL.red : PAL.em)), values: c.map((x) => x.days) },
      ...(goals ? [{ name: 'Target', color: PAL.grey, values: c.map((x) => CYCLE[x.stage][1]) }] : [])] })];
  },
  holders: ({ approvals: a }) => {
    if (!a) return null;
    const at = chain(a).waiting_on ?? {};
    const all = [...new Set([...Object.keys(APPROVERS), ...Object.keys(at)])];
    return ['Department-wise pending approvals', 'requests waiting at each approver', chart({ labels: all.map((x) => APPROVERS[x] ?? human(x)), sets: [{ values: all.map((x) => at[x] ?? 0), color: PAL.amb }] })];
  },
  stages: ({ requisition_stages: s }) => s?.some((x) => x.count) && ['Requisitions by stage', 'current pipeline', chart({ kind: 'ring', labels: s.map((x) => STAGES[x.stage]), sets: [{ values: s.map((x) => x.count), color: [PAL.blue, PAL.vio, PAL.amb, '#a78bfa', PAL.red, PAL.navy, PAL.em] }] })],
  payable: ({ payable_by_vendor: v }) => v?.length > 0 && ['Payables by vendor', 'invoice value awaiting payment', chart({ money: true, labels: v.map((x) => firstWords(x.vendor)), sets: [{ values: v.map((x) => x.value_paise), color: PAL.navy2 }] })],
};

/** The last `n` calendar months, a month without orders included. */
function lastMonths(rows, n) {
  if (!rows.length) return [];
  const now = new Date();
  return Array.from({ length: n }, (_, i) => new Date(Date.UTC(now.getFullYear(), now.getMonth() - (n - 1 - i), 1))).map((d) => ({
    text: d.toLocaleDateString('en-US', { month: 'short', year: '2-digit', timeZone: 'UTC' }), value: rows.find((r) => r.month === d.toISOString().slice(0, 7))?.committed_paise ?? 0 }));
}
/** The same figures with only the last `n` months in the month-by-month chart below. */
const recent = (p, n) => {
  const keep = (x) => x?.by_month && { ...x, by_month: x.by_month.filter((m) => m.month >= first) };
  const first = [...new Set([...(p.committed?.by_month ?? []), ...(p.spend?.by_month ?? [])].map((m) => m.month))].sort().slice(-n)[0];
  return { ...p, committed: keep(p.committed) ?? p.committed, spend: keep(p.spend) ?? p.spend };
};
export const graphs = (names, ...given) => names.map((n) => GRAPHS[n](...given)).filter(Boolean).map(([title, note, picture]) => card(title, picture, null, note));

/* ---------- the four dashboards ---------- */

const VIEWS = {
  management: { boxes: [['budget', 'count', 'value', 'savings'], ['rfqs', 'approvals', 'coming', 'delayed']], lists: ['toSend', 'compare'], charts: ['budget', 'spend', 'trend', 'vendor', 'prices', 'cycle', 'holders'],
    more: [['stock', 'low', 'owed', 'overdue']], extra: ['past', 'savings'], parts: [attention, services, board] },
  procurement: { boxes: [['toSend', 'rfqs', 'compare', 'negotiations'], ['queue', 'ack', 'saved', 'behind']], lists: ['toSend', 'compare'], charts: ['cycle', 'prices', 'vendor', 'trend'],
    more: [], extra: ['requisitions', 'savings'], parts: [attention, services, board] },
  engineering: { boxes: [['open', 'waiting', 'due', 'closing']], lists: ['progress', 'receive'], charts: ['stages', 'budget'], more: [['stock', 'low', 'raised', 'mine']], extra: ['requisitions', 'assets'], parts: [services] },
  finance: { boxes: [['verify', 'mismatch', 'ready', 'mine']], lists: ['invoices'], charts: ['budget', 'payable'], more: [['owed', 'overdue', 'committed', 'services']], extra: ['trend', 'ageing'], parts: [services] },
};
const row = (table_, names, p) => { const found = names.map((n) => table_[n](p)).filter(Boolean); return found.length > 0 && boxes(found); };

const ask = (route, view) => get('analytics/dashboard', { view, project_id: route.params.get('project_id') ?? undefined, category: route.params.get('category') ?? undefined });

/** One line, as in the prototype. The project is chosen in the top bar, which a phone hides. */
function narrow(route, d, all) {
  const pick = (name, text, choices, usual, spec = 'select') => {
    const select = h(spec, { 'aria-label': text, onchange: (e) => { if (name === 'project_id') view.project = e.target.value || null; location.hash = route.link({ [name]: e.target.value }).slice(1); } }, choices.map(([id, words]) => h('option', { value: id }, words)));
    select.value = route.params.get(name) ?? usual;
    return select;
  };
  return h('div.filters.line1', { role: 'group', 'aria-label': 'Filters' }, h('span', null, 'Filters'),
    pick('months', 'Purchase trend', [['3', 'Last 3 months'], ['6', 'Last 6 months']], '6'),
    pick('category', 'Category', [['', 'All categories'], ...d.categories.map((c) => [c, c])], ''),
    pick('project_id', 'Project', [['', 'All projects'], ...all.map((x) => [x.id, `${x.code} · ${x.name}`])], '', 'select.phone'),
    h('span.say', null, 'Project filter: use the selector in the top bar · viewing as ', h('b', null, roles())));
}
const roles = () => me.access.roles.map((r) => r.name).join(', ');

async function body(route, d, all) {
  const v = VIEWS[d.view];
  const p = { ...d.panels, projects_in_scope: d.projects_in_scope };
  if (p.by_project) p.by_project = [...p.by_project].sort((a, b) => a.code.localeCompare(b.code));
  const months = route.params.get('months') === '3' ? 3 : 6;
  const [parts, lists, glance] = await Promise.all([
    Promise.all(v.parts.map((part) => part(p))), Promise.all(v.lists.map((n) => LISTS[n](p))),
    p.by_project && byProject(p.by_project).then((t) => card('Projects at a glance', t, null, 'time, budget and orders'))]);
  const extra = [v.more.map((names) => row(KPI, names, p)), glance, drawn(v.extra, recent(p, months), nameOf(all))].flat(3).filter(Boolean);
  const wide = (x) => x.classList.contains('kpis') || x === glance;
  return [
    narrow(route, d, all),
    d.not_by_category.length > 0 && muted('The category narrows requisitions, RFQs, approvals, purchase orders and invoices. Budgets, service orders and stock are not kept by category, so they stay whole.'),
    parts, v.boxes.map((names) => row(BOXES, names, p)),
    h('div.grid2', null, lists), h('div.grid2', null, graphs(v.charts, p, months)),
    demo.logins.length > 0 && h('div.notice.sim.row', null, icon('alert'), h('div', null, 'All figures are generated from simulated demo data. Switch the person in ', h('b', null, 'Login as'), ' (top bar) to see how each department’s dashboard changes.')),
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
  return page(`${TITLES[d.view]} Dashboard`, `${[roles(), me.access.full_name].filter(Boolean).join(' · ')} · ${chosen ? `${chosen.code} – ${chosen.name}` : 'All projects'}`, [
    has('reporting.insights') && h('a.btn', { href: '#/reports' }, icon('bar'), 'Reports'),
    // As in the prototype: Procurement buys what others ask for. The right itself is on the Requisitions screen.
    (d.view !== 'procurement' || isRole('super_admin')) && has('requisitions.core') && can('requisitions.raise') && h('a.btn.primary', { href: '#/requisitions' }, icon('plus'), 'New requisition')],
  d.views.length > 1 ? tabs(route, d.views.map((v) => [v, TITLES[v], draw])) : loaded(draw));
}

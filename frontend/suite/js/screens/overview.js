import { get, put } from '../api.js';
import { can, has } from '../me.js';
import { names as namesIn, pick } from '../lookups.js';
import { absent, act, badge, bars, boxes, card, details, h, link, maybe, muted, page, table } from '../ui.js';
import { PAL, chart } from '../charts.js';
import { icon } from '../icons.js';
import { date, human, money, month, short } from '../format.js';
import { aiCard, forProject } from './common.js';

const pct = (bp) => (bp === null || bp === undefined ? null : bp / 100);
export const many = (n, one, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;
export const nameOf = (rows) => new Map(rows.flatMap((p) => [[p.id, p.code], [p.code, p.code]]));

/** A bar with its figure, as the prototype draws "CAPEX used" and "Time elapsed". */
const meter = (bp, warn, note) => (bp === null || bp === undefined ? '—' : h('div', null,
  h(`span.meter${bp > 10000 ? '.red' : warn ? '.amb' : ''}`, null, h('i', { style: `width:${Math.min(100, Math.max(0, bp / 100))}%` })), h('small', null, `${Math.round(bp / 100)}%${note ?? ''}`)));

/* The figures of each module, as [label, text, { note, icon, tone, href }]. A module the
 * person or the company does not have is absent from the answer, and so from the page. */
export const KPI = {
  projects: (d) => ['Projects', String(d.projects_in_scope), { icon: 'folder', note: 'you may see', href: '#/budget' }],
  committed: ({ committed: c }) => c && ['Committed on orders', short(c.committed_paise), { icon: 'trend', tone: 'em', note: c.share_of_capex_bp === null ? 'live purchase orders' : `${Math.round(c.share_of_capex_bp / 100)}% of the CAPEX budget`, href: '#/orders' }],
  savings: ({ savings: s }) => s && ['Savings achieved', short(s.achieved_paise), { icon: 'shield', tone: 'em', note: 'against tender rates' }],
  capex: ({ by_project: p }) => p?.some((x) => x.approved_capex_paise) && ['Approved CAPEX', short(p.reduce((n, x) => n + (x.approved_capex_paise ?? 0), 0)), { icon: 'wallet', note: many(p.filter((x) => x.approved_capex_paise).length, 'project') }],
  rfqs: ({ rfqs: q }) => q && ['Open RFQs', String(q.open), { icon: 'send', note: 'collecting quotations', href: '#/rfq' }],
  compare: ({ rfqs: q }) => q && ['Quotes ready to compare', String(q.ready_to_compare), { icon: 'scale', tone: q.ready_to_compare ? 'amb' : 'em', note: `at least ${q.min_quotations} vendors answered`, href: '#/comparison' }],
  approvals: ({ approvals: a }) => a && ['Pending approvals', String(a.open), { icon: 'check', tone: a.open ? 'amb' : 'em', note: `${short(a.open_value_paise)} in the chain`, href: '#/approvals' }],
  mine: ({ approvals: a }) => a && ['Waiting for me', String(a.waiting_for_me), { icon: 'clock', tone: a.waiting_for_me ? 'red' : 'em', note: 'approvals', href: '#/approvals' }],
  orders: ({ purchase_orders: o }) => o && ['Pending deliveries', String(o.live), { icon: 'truck', note: `${short(o.live_value_paise)} on open orders`, href: '#/orders' }],
  late: ({ purchase_orders: o, procurement_plan: p }) => o && ['Delayed items', String(o.overdue + (p?.overdue_to_procure ?? 0)), { icon: 'alert', tone: o.overdue + (p?.overdue_to_procure ?? 0) ? 'red' : 'em', note: `${many(o.overdue, 'late order')} · ${p?.overdue_to_procure ?? 0} late to buy`, href: '#/orders' }],
  ack: ({ purchase_orders: o }) => o && ['Orders to acknowledge', String(o.awaiting_acknowledgement), { icon: 'clock', tone: o.awaiting_acknowledgement ? 'amb' : 'em', note: 'waiting for the vendor', href: '#/orders' }],
  queue: (p) => p.requisitions_awaiting_rfq !== undefined && ['Requisitions awaiting RFQ', String(p.requisitions_awaiting_rfq), { icon: 'file', tone: p.requisitions_awaiting_rfq ? 'red' : 'em', note: 'approved, not sent out', href: '#/rfq?tab=queue' }],
  negotiations: ({ negotiations: n }) => n && ['Negotiations open', String(n.open), { icon: 'swap', note: `${short(n.negotiated_saving_paise)} saved so far`, href: '#/negotiation' }],
  raised: ({ requisitions: q }) => q && ['Requisitions', String(q.raised), { icon: 'file', note: `${q.awaiting_approval} waiting for approval`, href: '#/requisitions' }],
  deliveries: ({ deliveries: d }) => d && ['Deliveries due', String(d.due_soon), { icon: 'truck', tone: d.overdue ? 'red' : d.due_soon ? 'amb' : 'em', note: `within ${d.due_within_days} days · ${d.overdue} late`, href: '#/receiving' }],
  stock: ({ stock: s }) => s && ['Stock value', short(s.stock_value_paise), { icon: 'box', note: many(s.store_lines, 'item in store', 'items in store'), href: '#/inventory' }],
  low: ({ stock: s }) => s && ['Low or finished', String(s.low_or_out_of_stock), { icon: 'alert', tone: s.low_or_out_of_stock ? 'red' : 'em', note: 'items in the stores', href: '#/inventory' }],
  verify: ({ invoices: i }) => i && ['Invoices to verify', String(i.to_verify.count), { icon: 'receipt', tone: i.to_verify.count ? 'amb' : 'em', note: short(i.to_verify.value_paise), href: '#/orders?tab=invoices' }],
  mismatch: ({ invoices: i }) => i && ['Mismatches', String(i.failed_match.count), { icon: 'alert', tone: i.failed_match.count ? 'red' : 'em', note: 'order, receipt and bill differ', href: '#/orders?tab=invoices' }],
  ready: ({ invoices: i }) => i && ['Ready to pay', String(i.ready_to_pay.count), { icon: 'wallet', tone: 'em', note: short(i.ready_to_pay.value_paise), href: '#/payables' }],
  owed: ({ payables: p }) => p && ['Bills to pay', short(p.total_pending_paise), { icon: 'wallet', note: many(p.pending_bills, 'bill'), href: '#/payables' }],
  overdue: ({ payables: p }) => p && ['Bills overdue', short(p.overdue_paise), { icon: 'alert', tone: p.overdue_bills ? 'red' : 'em', note: many(p.overdue_bills, 'bill'), href: '#/payables' }],
  services: ({ service_orders: s }) => s && ['Service orders', String(s.live), { icon: 'file', note: `${short(s.live_value_paise)} · ${many(s.bills_waiting, 'bill')} waiting`, href: '#/services' }],
};

const lines = (points, names, sets) => chart({ money: true, labels: points.map(names), sets });
/* The charts. Each is drawn only when the back end sent its figures. */
/** Projects by their code, so a chart does not change its order from one day to the next. */
const inOrder = (projects, names) => [...projects].sort((a, b) => (names.get(a.project_id) ?? '').localeCompare(names.get(b.project_id) ?? ''));
const CHARTS = {
  budget: ({ by_project: p }) => p?.length && ['Budget and orders', 'by project', lines(p, (x) => x.code, [
    ...(p.some((x) => x.tender_value_paise) ? [{ name: 'Tender value', color: PAL.grey, values: p.map((x) => x.tender_value_paise) }] : []),
    ...(p.some((x) => x.approved_capex_paise) ? [{ name: 'Approved CAPEX', color: PAL.navy, values: p.map((x) => x.approved_capex_paise) }] : []),
    { name: 'Committed', color: PAL.em, values: p.map((x) => x.committed_paise) }, { name: 'Invoiced', color: PAL.em2, values: p.map((x) => x.invoiced_paise) }])],
  spend: ({ by_project: p }) => p?.some((x) => x.committed_paise) && ['Orders placed', 'share of each project', chart({ kind: 'ring', money: true, labels: p.map((x) => x.code), sets: [{ values: p.map((x) => x.committed_paise ?? 0) }] })],
  trend: ({ committed: c, spend: s }) => {
    const months = [...new Set([...(c?.by_month ?? []), ...(s?.by_month ?? [])].map((m) => m.month))].sort();
    const read = (rows, key) => months.map((m) => rows?.find((x) => x.month === m)?.[key] ?? 0);
    return months.length > 0 && ['Month by month', 'orders placed and bills received', lines(months, month, [
      ...(c ? [{ name: 'Orders placed', color: PAL.navy2, values: read(c.by_month, 'committed_paise') }] : []), ...(s ? [{ name: 'Invoiced', color: PAL.em, values: read(s.by_month, 'invoiced_paise') }] : [])])];
  },
  vendor: ({ vendor_performance: v }) => v && ['Vendor scores', v.on_time_pct === null ? 'number of vendors' : `${Math.round(v.on_time_pct)}% of deliveries on time`, chart({ labels: v.score_distribution.map((b) => b.band), sets: [{ values: v.score_distribution.map((b) => b.vendors), color: PAL.navy2 }] })],
  past: ({ past_purchases: y }) => y?.some((x) => x.value_paise) && ['Past purchases', 'by year', lines(y, (x) => String(x.year), [{ values: y.map((x) => x.value_paise), color: PAL.navy2 }])],
  ladder: ({ approvals: a }) => a && Object.keys(a.by_ladder).length > 0 && ['Approvals in the chain', 'by kind', chart({ labels: Object.keys(a.by_ladder).map(human), sets: [{ values: Object.values(a.by_ladder).map((x) => (typeof x === 'object' ? x.open ?? x.count : x)), color: PAL.amb }] })],
  requisitions: ({ requisitions: q }, names) => q?.projects.length > 0 && ['Requisitions', 'by project', chart({ labels: inOrder(q.projects, names).map((x) => names.get(x.project_id) ?? '—'), sets: [{ name: 'Approved', color: PAL.em, values: inOrder(q.projects, names).map((x) => x.approved) }, { name: 'Waiting', color: PAL.amb, values: inOrder(q.projects, names).map((x) => x.awaiting_approval) }, { name: 'Rejected', color: PAL.red, values: inOrder(q.projects, names).map((x) => x.rejected) }] })],
  savings: ({ savings: s }, names) => s && Object.keys(s.by_project).length > 0 && ['Savings by project', 'against tender rates', lines(Object.entries(s.by_project), ([k]) => names.get(k) ?? k, [{ values: Object.values(s.by_project), color: PAL.em }])],
  ageing: ({ payables: p }) => p && ['How late the bills are', 'to pay', lines(Object.keys(p.ageing_paise), (k) => human(k.replace(/^(\d+)_(\d+)_/, '$1–$2_')), [{ values: Object.values(p.ageing_paise), color: PAL.navy2 }])],
  assets: ({ stock: s }) => s?.assets_gross_paise > 0 && ['Assets', 'cost and value today', lines(['Cost', 'Depreciation so far', 'Value today'], (x) => x, [{ values: [s.assets_gross_paise, s.assets_accumulated_paise, s.assets_book_value_paise], color: PAL.navy2 }])],
};

export const drawn = (names, panels, called) => names.map((n) => CHARTS[n](panels, called)).filter(Boolean).map(([title, note, picture]) => card(title, picture, null, note));

export const byProject = (rows) => table(rows, [
  ['Project', (r) => h('div', null, link(r.code, `#/budget/${r.project_id}`), h('small', null, r.name))], ['Model', (r) => human(r.business_model)],
  ['Time elapsed', (r) => meter(r.elapsed_bp)], ['CAPEX used', (r) => meter(r.capex_used_bp, r.elapsed_bp !== null && r.capex_used_bp > r.elapsed_bp + 1500, ` of ${short(r.approved_capex_paise)}`)],
  ['Ordered', (r) => short(r.committed_paise)], ['Invoiced', (r) => short(r.invoiced_paise)], ['Saved', (r) => short(r.achieved_saving_paise)], ['late_orders', 'Late orders'],
  ['overdue_to_procure', 'Late to buy'], ['ld_exposure_paise', 'Penalty at risk'],
  ['High-risk clauses', (r) => String(r.tender_conditions?.high ?? '—')], 'status',
]);

/* ---------- CEO Summary: the final design first, then what else the records can say ---------- */

const MODEL = { epc: 'EPC contractor', civil_infrastructure: 'Civil & infrastructure contractor', manufacturing_capex: 'Manufacturing / plant capex', other: 'Other contractor / service company' };
const HEALTH = { red: ['Red', 'bad'], watch: ['Watch', 'wait'], on_track: ['On track', 'good'] };
const WAITS = [['engineer_in_charge', 'Engineer-in-charge'], ['engineering_head', 'Engineering Head'], ['procurement_manager', 'Procurement Manager'], ['accounts_finance', 'Accounts / Finance'], ['project_manager', 'Project Manager'], ['super_admin', 'Super Admin']];
const late = (n) => (n ? h('b.bad', null, String(n)) : n === 0 ? '0' : '—');
const RISK = {
  overdue_item: (r) => [link(r.name, `#/planner?project=${r.project_id}`), ` ${r.about} – RFQ date passed ${many(r.days, 'day')} ago (${[r.project, r.department].filter(Boolean).join(', ')})`],
  late_order: (r) => ['PO ', link(r.name, `#/orders/${r.id}`), ` delivery ${many(r.days, 'day')} late – ${r.about ?? ''}`],
  above_capex: (r) => ['Lowest bid for ', link(r.name, `#/comparison/${r.id}`), ` is ${(r.above_bp / 100).toFixed(1)}% above CAPEX rate`],
  invoice_mismatch: (r) => ['Invoice ', link(r.name, `#/orders/invoice/${r.id}`), ` fails three-way match (${r.about ?? ''})`],
};

const DEPARTMENTS = ['Civil', 'Mechanical', 'Piping', 'Electrical', 'EC / IT', 'Maintenance', 'Admin', 'Stores'];

/** The same department of several projects is one line, as the design has it. */
function byDepartment(rows) {
  const all = new Map();
  for (const r of rows) {
    const d = all.get(r.name) ?? { name: r.name, allocation: 0, committed: null, open: 0, late: null };
    d.allocation += r.allocation_paise ?? 0; d.open += r.requisitions_open;
    if (r.committed_paise !== null) d.committed = (d.committed ?? 0) + r.committed_paise;
    if (r.overdue_to_procure !== null) d.late = (d.late ?? 0) + r.overdue_to_procure;
    all.set(r.name, d);
  }
  const at = (d) => { const i = DEPARTMENTS.indexOf(d.name); return i < 0 ? DEPARTMENTS.length : i; };
  return [...all.values()].sort((a, b) => at(a) - at(b));
}

export async function ceo(route) {
  const project_id = route.params.get('project_id') ?? undefined;
  const d = await get('analytics/ceo-summary', { project_id });
  const t = d.headline;
  const ordered = t.committed_paise !== undefined;   // a project without an order has committed and saved nothing
  const projects = d.projects;
  const f = { ...d.figures, by_project: projects };
  const depts = byDepartment(d.departments);
  const chain = t.order_approvals ?? {};
  const n = (v) => String(v ?? '—');
  const figures = [
    [['Approved CAPEX', short(t.approved_capex_paise), { icon: 'wallet', note: many(t.projects, 'project') }],
      ['Committed', short(t.committed_paise), { icon: 'receipt', tone: 'em', note: t.committed_share_of_capex_bp === null || t.committed_share_of_capex_bp === undefined ? 'on purchase orders' : `${Math.round(t.committed_share_of_capex_bp / 100)}% of CAPEX` }],
      ['Savings vs tender', short(t.achieved_saving_paise ?? (ordered ? 0 : null)), { icon: 'shield', tone: 'em', note: 'achieved', up: true }],
      ['LD exposure at risk', short(t.ld_exposure_paise), { icon: 'alert', tone: t.ld_exposure_paise ? 'red' : 'em', note: `${many(t.overdue_to_procure ?? 0, 'item')} overdue to procure` }]],
    [['Purchase orders', n(t.orders_total), { icon: 'truck', note: `${t.orders_awaiting_delivery ?? 0} awaiting delivery` }], ['Open RFQs', n(t.open_rfqs), { icon: 'send', note: 'collecting quotations' }],
      ['Pending approvals', n(chain.open), { icon: 'check', tone: chain.open ? 'amb' : 'em', note: short(chain.open_value_paise) }], ['Registered vendors', n(t.vendors_registered), { icon: 'users', note: `${t.vendors_approved ?? 0} approved` }]],
  ];
  const more = [
    ['Paid', short(t.paid_paise), { icon: 'wallet', tone: 'em', note: `of ${short(t.invoiced_paise)} invoiced` }], ['Bills overdue', short(t.bills_overdue_paise), { icon: 'alert', tone: t.bills_overdue ? 'red' : 'em', note: many(t.bills_overdue ?? 0, 'bill') }],
    !project_id && ['Stock value', short(t.stock_value_paise), { icon: 'box', note: `${t.stock_low_or_finished ?? 0} low or finished` }],
    ['All approvals waiting', n(t.approvals_open), { icon: 'check', note: `${short(t.approvals_open_value_paise)}, requisitions included` }],
    ['Deliveries on time', t.vendor_on_time_pct === null || t.vendor_on_time_pct === undefined ? '—' : `${Math.round(t.vendor_on_time_pct)}%`, { icon: 'shield', note: 'all vendors' }],
    ['High-risk conditions', n(t.tender_conditions_high_risk), { icon: 'file', tone: t.tender_conditions_high_risk ? 'red' : 'em', note: `${t.tender_conditions_awaiting_decision ?? 0} to decide` }],
  ].filter(Boolean);
  const say = (rows) => h('ul', null, rows.map((s) => h('li', null, s.text)));
  const [glance, attention, scores, money_, shares] = await Promise.all([
    table(projects, [
      ['Project', (r) => h('div', null, link(r.code, `#/budget/${r.project_id}`), h('small', null, r.name))], ['Model', (r) => MODEL[r.business_model] ?? human(r.business_model)],
      ['Time elapsed', (r) => meter(r.elapsed_bp, false, ` of ${r.duration_months} mo`)], ['CAPEX used', (r) => meter(r.capex_used_bp ?? (ordered && r.approved_capex_paise ? 0 : null), r.elapsed_bp !== null && r.capex_used_bp > r.elapsed_bp + 1500, ` of ${short(r.approved_capex_paise)}`)],
      ['Savings', (r) => short(r.achieved_saving_paise ?? 0)], ['Overdue to procure', (r) => late(r.overdue_to_procure)], ['Late POs', (r) => n(r.late_orders)],
      ['High-risk clauses', (r) => n(r.tender_conditions?.high ?? 0)], ['Health', (r) => (r.health ? h(`span.badge.${HEALTH[r.health][1]}`, null, HEALTH[r.health][0]) : '—')]]),
    table(d.attention.slice(0, 9), [['Severity', (r) => h(`span.badge.${r.severity === 'high' ? 'bad' : 'wait'}`, null, human(r.severity))], ['Item', (r) => h('span', null, RISK[r.kind](r))]], { empty: 'Nothing needs attention.' }),
    table(depts, [['Department', (x) => h('b', null, x.name)], ['CAPEX allocation', (x) => short(x.allocation)], ['Committed', (x) => short(x.committed)], ['Open requisitions', (x) => String(x.open)], ['Overdue to procure', (x) => late(x.late)]], { empty: 'No department yet.' }),
    byProject(projects),
    d.departments.length > 0 && table(d.departments, [['Department', (x) => x.name], ['project_code', 'Project'], ['CAPEX share', (x) => (x.capex_share_bp === null ? '—' : `${pct(x.capex_share_bp)}%`)], ['allocation_paise', 'Budget'], ['requisitions_raised', 'Requisitions'], ['requisitions_awaiting_approval', 'Waiting for approval']]),
  ]);
  return page('CEO Summary', 'One page for the whole company – every project, department and risk. Read-only.', [h('span.badge.ai', null, icon('spark'), ' AI summary'), h('button.btn', { type: 'button', onclick: () => window.print() }, 'Print')],
    h('section.aicard', null, h('h2', null, icon('spark'), `Executive summary – ${date(d.generated_at)}`), d.executive.length ? say(d.executive) : muted('Nothing to report yet.')),
    figures.map((r) => boxes(r)),
    card('Projects at a glance', glance, null, 'schedule vs budget vs procurement health'),
    h('div.grid2', null,
      card('CAPEX vs committed by project', chart({ money: true, labels: projects.map((x) => x.code), sets: [{ name: 'Approved CAPEX', color: PAL.navy, values: projects.map((x) => x.approved_capex_paise) }, { name: 'Committed', color: PAL.em, values: projects.map((x) => x.committed_paise ?? 0) }] }), null, '₹ Cr'),
      card('Department view', chart({ money: true, labels: depts.map((x) => x.name), sets: [{ name: 'Allocation', color: PAL.grey, values: depts.map((x) => x.allocation) }, { name: 'Committed', color: PAL.em, values: depts.map((x) => x.committed ?? 0) }] }), null, 'allocation vs committed')),
    h('div.grid2', null, card('Needs CEO attention', attention, null, many(d.attention.length, 'item')),
      card('Approvals waiting – by designation', chart({ labels: WAITS.map(([, name]) => name), sets: [{ name: 'Waiting', color: PAL.amb, values: WAITS.map(([role]) => chain.waiting_on?.[role] ?? 0) }] }))),
    card('Department scorecard', scores),
    h('h2.more', null, 'More from your records'),
    aiCard('In simple words', `analytics/ceo-summary/explain${project_id ? `?project_id=${project_id}` : ''}`, 'Claude can read all the figures on this page and say what matters most.'),
    d.also_attention.length > 0 && card('Also worth a look', h('ul.attn', null, d.also_attention.map((x) => h('li', null, h(`span.badge.${x.severity === 'high' ? 'bad' : 'wait'}`, null, human(x.severity)), ' ', link(x.text, `#/${x.page}${x.project_id ? (x.page === 'budget' ? `/${x.project_id}` : `?project=${x.project_id}`) : ''}`))))),
    boxes(more), d.summary.length > 0 && card('In detail', say(d.summary), null, 'worked out from the records'),
    h('div.grid2', null, drawn(['trend', 'vendor', 'ageing', 'assets'], f, new Map())),
    card('Projects: ordered, invoiced and saved', money_), shares && card('Departments by project', shares),
    absent(d.not_available));
}

export const departmentFields = (rows) => [{ name: 'departments', type: 'lines', required: true, more: 'Add a department',
  help: 'The shares of the CAPEX budget must add up to 100%.', value: rows,
  fields: [{ name: 'name', required: true }, { name: 'capex_share_bp', label: 'Share %', type: 'pct', required: true },
    { name: 'head_user_id', label: 'Head', type: 'select', options: pick.people }] }];

export const departments = (route) => page('Department Views', 'What each department asked for, against its share of the budget.', null,
  forProject(route, async (project) => {
    const [rows, asked, plan] = await Promise.all([
      get(`projects/${project.id}/departments`),
      has('requisitions.core') && can('requisitions.view', 'requisitions.view_all') ? maybe('requisitions/summary', { project_id: project.id }) : null,
      has('capex.setup') && can('capex.view') ? maybe(`capex/projects/${project.id}/plan`) : null,
    ]);
    const of = (id) => asked?.departments.find((d) => (d.department_id ?? null) === id);
    const share = new Map((plan?.allocations ?? []).map((a) => [a.department_id, a.amount_paise]));
    const lines = [...rows, ...(of(null) ? [{ id: null, name: 'No department given' }] : [])].map((d) => {
      const r = of(d.id);
      return { department: d.name, head_user_id: d.head_user_id, capex_share_bp: d.capex_share_bp, budget_paise: share.get(d.id),
        raised: r?.raised ?? (asked ? 0 : null), awaiting_approval: r?.awaiting_approval ?? (asked ? 0 : null), approved: r?.approved ?? (asked ? 0 : null),
        approved_value_paise: r?.approved_value_paise ?? (asked ? 0 : null) };
    });
    const names = await namesIn(rows);
    return [
      card('Departments', await table(lines, ['department', ['head_user_id', 'Head'], ['capex_share_bp', 'Budget share'], ['budget_paise', 'Budget'],
        ['raised', 'Requisitions'], 'awaiting_approval', 'approved', 'approved_value_paise'], { names, empty: 'This project has no departments yet.' }),
      can('projects.manage') && act('Edit departments', { title: `Departments of ${project.code}`, fields: departmentFields(rows), run: (v) => put(`projects/${project.id}/departments`, v), submit: 'Save' })),
      lines.some((l) => l.approved_value_paise) && card('Approved requisitions by department', bars(lines.map((l) => ({ name: l.department, value: l.approved_value_paise ?? 0, text: money(l.approved_value_paise) })))),
      plan && card('CAPEX plan', await details(plan, { only: ['tender_value_paise', 'target_saving_bp', 'capex_budget_paise', 'planned_saving_paise'] })),
      !plan && muted('No approved CAPEX plan is recorded for this project, or you may not see it, so budgets show “—”.'),
    ];
  }));

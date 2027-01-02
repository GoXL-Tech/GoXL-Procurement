/* Department Views: our table of departments on top, and below it, as in the prototype, the
 * stores, the chosen department, its requisitions by type and store, and the chart of all
 * departments. A store opens its own page; whoever only takes material in lands on it. */
import { get, put } from '../api.js';
import { PAL, chart } from '../charts.js';
import { date, human, money, number, short } from '../format.js';
import { icon } from '../icons.js';
import { names as namesIn, pick } from '../lookups.js';
import { can, has, isRole } from '../me.js';
import { act, badge, bars, boxes, card, details, h, kpi, link, maybe, muted, page, table } from '../ui.js';
import { MODELS, forProject } from './common.js';
import { stage, two, urgency } from './dashboard.js';
import { many } from './overview.js';

const NONE = new Map();                      // these rows carry their own names
const KINDS = { material: ['Material', 'box'], service: ['Service / contractor work', 'gear'], small_store: ['Small store items / consumables', 'file'] };
const KIND = { material: 'Material', service: 'Service', small_store: 'Store item' };
const nobody = (text = 'unassigned') => h('span.badge.bad', null, text);
const rupees = (p) => (p === null || p === undefined ? '—' : short(p));
const percent = (bp) => `${number(String(bp / 100))}%`;
const status = (r) => (r.stage ? stage(r.stage) : badge(r.status));
const requestAt = (r) => (seesRequests() ? `#/requisitions/${r.id}` : null);
const seesRequests = () => can('requisitions.view', 'requisitions.view_all');
const seesOrders = () => can('purchase_orders.view', 'purchase_orders.view_all');
const order = (o) => two(o.number, o.vendor ?? '', seesOrders() ? `#/orders/${o.id}` : null);
const due = (o) => h('div', null, date(o.due), o.days_late > 0 && h('small.bad', null, 'overdue'));

export const departmentFields = (rows) => [{ name: 'departments', type: 'lines', required: true, more: 'Add a department', keep: ['id'],
  help: 'The shares of the CAPEX budget must add up to 100%.', value: rows,
  fields: [{ name: 'name', required: true }, { name: 'capex_share_bp', label: 'Share %', type: 'pct', required: true },
    { name: 'head_user_id', label: 'Head', type: 'select', options: pick.people }] }];
const save = (project, rows) => put(`projects/${project.id}/departments`, { departments: rows.map(({ id, name, head_user_id, capex_share_bp }) => ({ id: id ?? null, name, head_user_id: head_user_id ?? null, capex_share_bp })) });

export const departments = (route) => page('Department Views', 'Each internal department sees its own requisitions, approvals, deliveries and CAPEX allocation – for any project or business model.', null,
  forProject(route, async (project) => {
    const found = has('analytics.dashboard') ? await maybe('analytics/departments', { project_id: project.id }) : null;
    const stores = found?.stores ?? [];
    const wanted = route.params.get('store');
    const keeper = isRole('store_in_charge') && !isRole('super_admin');
    const opened = can('inventory.view') && (stores.find((s) => s.id === wanted) ?? (keeper ? stores[0] : null));
    if (opened) return storePage(route, project, found, opened, keeper);
    if (keeper && found) return card(null, h('p.empty', null, 'No stores assigned to you for this project.'));
    return departmentsPage(route, project, found);
  }));

/* ---------- by department ---------- */

async function departmentsPage(route, project, found) {
  const [rows, asked, plan] = await Promise.all([
    get(`projects/${project.id}/departments`),
    has('requisitions.core') && seesRequests() ? maybe('requisitions/summary', { project_id: project.id }) : null,
    has('capex.setup') && can('capex.view') ? maybe(`capex/projects/${project.id}/plan`) : null,
  ]);
  const views = found?.departments ?? null;
  const of = (id) => asked?.departments.find((d) => (d.department_id ?? null) === id);
  const shares = new Map((plan?.allocations ?? []).map((a) => [a.department_id, a.amount_paise]));
  const shown = views ?? [...rows, ...(of(null) ? [{ id: null, name: null }] : [])];
  const nought = asked ? 0 : null;
  const lines = shown.map((d) => {
    const r = of(d.id);
    return { id: d.id, department: d.name ?? 'No department given', head_user_id: d.head_user_id, head: d.head, capex_share_bp: d.capex_share_bp, budget_paise: d.allocation_paise ?? shares.get(d.id),
      raised: d.raised ?? r?.raised ?? nought, awaiting_approval: d.awaiting_approval ?? r?.awaiting_approval ?? nought, approved: r?.approved ?? nought, approved_value_paise: r?.approved_value_paise ?? nought };
  });
  const names = views ? NONE : await namesIn(rows);
  const manage = can('projects.manage');

  const detail = h('div', { id: 'department', 'aria-live': 'polite' });
  const top = h('div');
  const edit = (d) => act('Edit', { title: `Edit · ${d.name}`, submit: 'Save', done: 'Department saved.',
    ask: 'Shares across departments must total 100%. To move a share from one to another, use “Edit departments” above.',
    fields: [{ name: 'name', label: 'Department name', required: true, value: d.name }, { name: 'head_user_id', label: 'Department head', type: 'select', options: pick.people, value: d.head_user_id ?? '' },
      { name: 'capex_share_bp', label: 'CAPEX share %', type: 'pct', required: true, value: d.capex_share_bp }],
    run: (v) => save(project, rows.map((r) => (r.id === d.id ? { ...r, ...v } : r))) });
  const select = async (d, move) => {
    top.replaceChildren(await table(lines, [['Department', (x) => (views ? h('button.link', { type: 'button', 'aria-pressed': String(x.id === d.id), onclick: () => select(views.find((v) => v.id === x.id), true) }, x.department) : x.department)],
      views ? ['Head', (x) => x.head ?? '–'] : ['head_user_id', 'Head'], ['capex_share_bp', 'Budget share'], ['budget_paise', 'Budget'], ['raised', 'Requisitions', 'num'], ['awaiting_approval', 'Awaiting approval', 'num'], ['approved', 'Approved', 'num'], 'approved_value_paise'],
    { names, empty: 'This project has no departments yet.', on: (x) => views && x.id === d?.id }));
    if (!views || !d) return;
    detail.replaceChildren(...(await department(project, found, d, manage && d.id && edit(d))).filter(Boolean));
    if (!move) return;
    history.replaceState(null, '', route.link({ dept: d.id, store: null }));
    detail.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth', block: 'start' });
  };
  await select(views ? views.find((d) => d.id === route.params.get('dept')) ?? views[0] : null);

  return [
    found && summary(found),
    card('Departments', top, manage && act('Edit departments', { title: `Departments of ${project.code}`, fields: departmentFields(rows), run: (v) => save(project, v.departments), submit: 'Save' }), views?.length > 1 && 'choose one to see its work below'),
    found?.stores?.length > 0 && storeCards(route, found.stores),
    detail,
    views?.some((d) => d.id && d.allocation_paise !== undefined) && views.some((d) => d.allocation_paise || d.committed_paise) && compared(views.filter((d) => d.id)),
    h('h2.more', null, 'More from your records'),
    lines.some((l) => l.approved_value_paise) && card('Approved requisitions by department', bars(lines.map((l) => ({ name: l.department, value: l.approved_value_paise ?? 0, text: money(l.approved_value_paise) })))),
    plan && card('CAPEX plan', await details(plan, { only: ['tender_value_paise', 'target_saving_bp', 'capex_budget_paise', 'planned_saving_paise'] })),
    !plan && !found && muted('No approved CAPEX plan is recorded for this project, or you may not see it, so some budgets show “—”.'),
  ];
}

function summary({ project: p, share_total_bp: total, departments: d }) {
  const whole = total === 10000;
  return h('div.notice.info.row', null, icon('shield'), h('div', null, h('b', null, Object.fromEntries(MODELS)[p.business_model] ?? human(p.business_model)), ' model',
    p.duration_months && ` · ${p.duration_months} months`, p.capex_paise !== null && ` · CAPEX ${short(p.capex_paise)}`,
    d.length > 0 && [' · department shares total ', h(`b.${whole ? 'good' : 'bad'}`, null, percent(total))]));
}

const storeCards = (route, stores, chosen) => h('section', { id: 'stores' },
  !chosen && h('p.lead', null, h('b', null, 'Stores'), ' ', h('small', null, can('inventory.view') ? 'select a store to see its manager, in-charge, stock, challans & GRNs' : 'of this project')),
  h('div.kpis.few', null, stores.map((s) => h(`${can('inventory.view') ? 'a' : 'div'}.kpi.store${s.id === chosen ? '.on' : ''}`, { href: can('inventory.view') ? route.link({ store: s.id }) : null, 'aria-current': s.id === chosen ? 'true' : null },
    h('span.lb', null, s.kind), h('b', null, s.name),
    h('small', null, chosen ? ['Mgr ', s.manager ?? nobody(), ' · In-charge ', s.in_charge ?? nobody()] : s.in_charge ?? 'no in-charge')))));

async function department(project, { stores }, d, edit) {
  const name = d.name ?? 'No department given';
  const known = d.raised !== undefined;
  const used = d.allocation_paise ? Math.round((d.committed_paise ?? 0) * 100 / d.allocation_paise) : null;
  return [
    h('div.dept', null, h('h2', null, d.name ? `${d.name} department` : name), d.id && h('span.muted', null, `Head: ${d.head ?? '–'}`), edit,
      can('requisitions.raise') && has('requisitions.core') && h('a.btn.primary', { href: `#/requisitions?project_id=${project.id}${d.id ? `&department_id=${d.id}` : ''}` }, icon('plus'), 'Raise requisition')),
    !known && muted('Its requisitions are shown to whoever may open Requisitions.'),
    boxes([
      known && ['Requisitions raised', number(d.raised), { icon: 'file', tone: '', note: `${d.open} still open` }],
      known && ['Awaiting approval', number(d.awaiting_approval), { icon: 'check', tone: d.awaiting_approval ? 'amb' : 'em', note: 'in approval chain' }],
      d.id && ['CAPEX allocation', rupees(d.allocation_paise), { icon: 'wallet', tone: '', note: `${percent(d.capex_share_bp)} of project CAPEX` }],
      known && ['Committed so far', rupees(d.committed_paise), { icon: 'receipt', tone: used > 100 ? 'red' : 'em', note: used === null ? 'before GST' : `${used}% of allocation` }],
    ].filter(Boolean)),
    known && h('div.grid21', null,
      card(`${name} – requisitions`, await table(d.requisitions, [['Requisition', (r) => two(r.number, r.description, requestAt(r))], ['Value', (r) => short(r.value_paise), 'num'], ['Need by', (r) => date(r.required_by)], ['Priority', (r) => urgency(r.priority)], ['Status', status]], { names: NONE, empty: 'No requisitions from this department yet.' })),
      card('Deliveries expected', d.deliveries === null ? muted('Shown to whoever may open Purchase Orders.') : await table(d.deliveries, [['PO', order], ['Due', due]], { names: NONE, empty: 'Nothing in transit.' }))),
    known && card(`${name} – requisitions by type & store`, [
      h('div.kpis.three', null, d.kinds.map((k) => kpi(KINDS[k.kind][0], number(k.count), { icon: KINDS[k.kind][1], tone: '', note: `${k.open} open · ${short(k.value_paise)}` }))),
      stores && await table(stores, [['Store / location', (s) => h('b', null, s.name)], ['Kind', (s) => s.kind], ['Store manager', (s) => s.manager ?? nobody()], ['Requisitions (this dept.)', (s) => d.stores[s.id]?.count || '–', 'num'], ['Open', (s) => d.stores[s.id]?.open || '–', 'num'], ['Stock value', (s) => (s.stock_value_paise ? short(s.stock_value_paise) : '–'), 'num']],
        { names: NONE, empty: 'No stores set up for this project – the Super Admin adds them in Project Teams.' }),
    ], null, 'material · service · small store items'),
  ];
}

const compared = (rows) => card('Allocation vs committed – all departments', chart({ money: true, labels: rows.map((d) => d.name), sets: [
  { name: 'CAPEX allocation', color: PAL.grey, values: rows.map((d) => d.allocation_paise ?? null) },
  { name: 'Committed', color: PAL.em, values: rows.map((d) => d.committed_paise ?? null) }] }));

/* ---------- by store ---------- */

async function storePage(route, project, found, chosen, keeper) {
  const d = await get(`analytics/departments/stores/${chosen.id}`, { project_id: project.id });
  const { stock, receipts, deliveries, requisitions } = d;
  const model = Object.fromEntries(MODELS)[found.project.business_model] ?? human(found.project.business_model);
  return [
    !keeper && h('p', null, h('a.btn', { href: route.link({ store: null }) }, '← All departments')),
    h('div.notice.info.row', null, icon('box'), h('div', null, h('b', null, model), ` · ${many(found.stores.length, 'store')}. Every store has its own manager and a separate in-charge who only receives material (challan + GRN) and sees that store’s inventory.`)),
    storeCards(route, found.stores, chosen.id),
    boxes([
      stock && ['Stock lines', number(stock.lines), { icon: 'box', tone: '', note: `${short(stock.value_paise)} value` }],
      stock && ['Low / out of stock', number(stock.low), { icon: 'alert', tone: stock.low ? 'red' : 'em', note: 'below minimum' }],
      deliveries && ['Deliveries to receive', number(deliveries.length), { icon: 'truck', tone: deliveries.length ? 'amb' : '', note: 'POs shipping to this store' }],
      receipts && ['GRNs recorded', number(receipts.count), { icon: 'check', tone: 'em', note: `${receipts.copies} with a copy of the challan` }],
    ].filter(Boolean)),
    h('div.grid2', null,
      deliveries && card('Deliveries expected', await table(deliveries, [['PO', order], ['Material', (o) => o.items.join(', ')], ['Balance', (o) => o.pending.map((p) => `${number(p.quantity)} ${p.uom}`).join(', '), 'num'], ['Due', due]], { names: NONE, empty: 'Nothing pending for this store.' }),
        can('receiving.record') && link('Receive material', '#/receiving', '.btn')),
      receipts && card('Recent challans & GRNs', await table(receipts.rows, [['GRN', (g) => two(g.number, `${date(g.received_on)} · ${g.po_number}`, can('receiving.view', 'receiving.record') ? `#/receiving/order/${g.po_id}` : null)], ['Challan', (g) => two(g.challan_no, g.challan_file ?? 'no copy')], ['Accepted', (g) => number(g.qty_accepted), 'num'], ['By', (g) => g.by ?? '–']], { names: NONE, empty: 'No receipts yet.' }))),
    stock && card('Stock at this store', await table(stock.rows, [['Item', (x) => two(x.item_code, x.description, `#/inventory/stock/${x.id}`)], ['On hand', (x) => `${number(x.qty)} ${x.uom}`, 'num'], ['Minimum', (x) => number(x.min_qty), 'num'], ['Value', (x) => short(x.value_paise), 'num'], ['Status', (x) => badge(x.status)]], { names: NONE, empty: 'No stock recorded at this store yet.' }),
      stock.lines > stock.rows.length && link(`All ${stock.lines} lines`, `#/inventory?tab=stock&project_id=${project.id}`, '.btn'), !can('inventory.stock.move') && 'view only'),
    requisitions?.rows.length > 0 && card('Requisitions for this store', await table(requisitions.rows, [['Requisition', (r) => two(r.number, '', requestAt(r))], ['Type', (r) => KIND[r.kind]], ['Item', (r) => r.description], ['Status', status]], { names: NONE })),
  ];
}

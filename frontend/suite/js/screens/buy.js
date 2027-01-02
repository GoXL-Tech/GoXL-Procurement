import { get, patch, post, put, upload } from '../api.js';
import { can, has } from '../me.js';
import { pick } from '../lookups.js';
import { absent, act, badge, boxes, card, details, dialog, filled, filters, go, h, link, loaded, muted, page, table, tabs } from '../ui.js';
import { human, money, number, today, value } from '../format.js';
import { back, payFields, projectField, reason, vendorField, within } from './common.js';

const qtyOf = (r) => `${value('quantity', r.quantity)} ${r.uom ?? ''}`;

/* ---------- Approvals ---------- */

export async function approvalTrail(a) {
  return [await table(a.steps, [['step_no', 'Step'], ['role', 'Who'], 'status', ['acted_by', 'By'], ['acted_at', 'When'], 'comment', ['on_behalf_of', 'In place of'], ['skip_reason', 'Skipped because']]),
    h('div.sub', null, h('h3', null, 'History'), await table(a.history, [['created_at', 'When'], 'action', ['actor', 'By'], 'comment']))];
}
const LADDERS = [['requisition', 'Requisition'], ['order', 'Order'], ['payment', 'Payment']];
const subjectLink = (a) => ({ requisition: `#/requisitions/${a.subject_id}`, purchase_invoice: `#/orders/invoice/${a.subject_id}`, service_order: `#/services/${a.subject_id}`, bulk_order: `#/bulk/${a.subject_id}` }[a.subject_type]);
const decision = (id, action, text, needs) => act(text, { primary: action === 'approve', danger: action === 'reject', fields: [{ name: 'comment', type: 'area', required: needs }], run: (v) => post(`approvals/${id}/${action}`, filled(v)), done: `${text}: done.` });

export async function approvals(route) {
  if (route.id) {
    const a = await get(`approvals/${route.id}`).catch((e) => { if (e.status !== 404) throw e; });
    if (!a) return page('Approval', null, [back('Approvals', '#/approvals')], h('p.notice', null, 'Only the person who raised this and the people who approve it can open it.'));
    const mineOpen = a.you_raised_it && ['pending', 'clarification'].includes(a.status);
    return page(a.title, `${human(a.ladder)} approval`, [back('Approvals', '#/approvals'), badge(a.status),
      a.you_can_act && [decision(a.id, 'approve', 'Approve', false), decision(a.id, 'clarify', 'Ask a question', true), decision(a.id, 'reject', 'Reject', true)],
      a.you_raised_it && a.status === 'clarification' && decision(a.id, 'resubmit', 'Answer and send again', true), mineOpen && decision(a.id, 'withdraw', 'Withdraw', false),
      subjectLink(a) && link('What it is about', subjectLink(a), '.btn')],
    a.you_act_as_super_admin && a.you_can_act && h('p.notice', null, 'You are not this step’s approver: you would act as Super Admin, and it is recorded so.'),
    a.warning && h('p.notice', null, h('b', null, 'Look at this before you approve'), a.warning),
    card('Request', await details(a, { only: ['amount_paise', 'project_id', 'raised_by', 'created_at', 'decided_at', 'hold_reason', 'round'] })), card('Steps', await approvalTrail(a)));
  }
  const columns = ['title', 'ladder', ['amount_paise', 'Amount'], ['project_id', 'Project'], ['raised_by', 'Raised by'], ['created_at', 'Raised'], 'status'];
  const open = (a) => `#/approvals/${a.id}`;
  return page('Approval Workflow', 'What waits for you, and where everything else stands.', null, boxes(await get('approvals/summary', { project_id: route.params.get('project_id') })), tabs(route, [
    ['inbox', 'Waiting for me', async () => card(null, await table(within(await get('approvals/inbox'), route), columns, { open, empty: 'Nothing waits for you.' }))],
    ['all', can('workflow.view_all') ? 'All' : 'Raised by me', async () => [filters(route, [['status', 'Status', ['pending', 'clarification', 'approved', 'rejected', 'withdrawn']], ['ladder', 'Kind', LADDERS], can('workflow.view_all') && ['mine', 'Raised by', [['true', 'Me']]]]),
      card(null, await table(within(await get('approvals', { status: route.params.get('status'), ladder: route.params.get('ladder'), mine: !can('workflow.view_all') || route.params.get('mine') === 'true' }), route), columns, { open }))]],
    ['cover', 'Handed over', async () => card('Approvals handed to someone else', await table(await get('approvals/delegations'), [['from_user_id', 'Of'], ['to_user_id', 'Done by'], ['starts_on', 'From'], ['ends_on', 'Until'], 'reason', 'status'], {
      empty: 'Nobody’s approvals are handed over.', acts: (d) => can('workflow.setup') && !d.cancelled_at && [act('Stop', { ask: 'Stop this hand-over?', run: () => post(`approvals/delegations/${d.id}/cancel`) })] }),
    can('workflow.setup') && act('Hand over', { fields: [{ name: 'from_user_id', label: 'Approvals of', type: 'select', required: true, options: pick.people }, { name: 'to_user_id', label: 'Done by', type: 'select', required: true, options: pick.people }, { name: 'starts_on', label: 'From', type: 'date', required: true, value: today() }, { name: 'ends_on', label: 'Until', type: 'date', required: true }, reason(false)], run: (v) => post('approvals/delegations', v) }))],
  ]));
}

/* ---------- Bulk orders ---------- */

const allocations = (rows, projectNeeded = true) => ({ name: 'allocations', label: 'Shares by project', type: 'lines', start: 0, value: rows, more: 'Add a project', fields: [projectField({ required: projectNeeded }), { name: 'store_id', label: 'Store', type: 'select', options: () => pick.stores() }, { name: 'quantity', type: 'qty', required: true }] });
export async function bulk(route) {
  if (route.id) return oneBulk(route.id);
  const project_id = route.params.get('project_id');
  const s = await get('bulk-orders/summary', { project_id });
  const list = (tab) => async () => card(null, await table(await get('bulk-orders', { tab, project_id }), ['number', 'description', ['vendor_name', 'Vendor'], ['Quantity', qtyOf], ['rate_paise', 'Rate'], ['discount_bp', 'Below normal'], ['saving_paise', 'Saving'], ['released_pct', 'Called off'], ['balance', 'Balance'], 'valid_till', 'status'], { open: (b) => `#/bulk/${b.id}` }));
  return page('Bulk Orders & Call-offs', 'One rate for all projects, taken as each site needs it.', can('bulk_orders.create') && act('New bulk order', { primary: true, submit: 'Send for approval', fields: [
    { name: 'item_id', label: 'Material', type: 'select', required: true, options: pick.materials, wide: true }, vendorField(), { name: 'quantity', type: 'qty', required: true }, { name: 'rate_paise', label: 'Rate (₹)', type: 'money', required: true }, { name: 'gst_bp', label: 'GST %', type: 'pct', required: true, value: 1800 },
    projectField({ name: 'reference_project_id', label: 'Compare with the rate of', required: false }), { name: 'freight_per_unit_paise', label: 'Freight per unit (₹)', type: 'money' }, { name: 'advance_bp', label: 'Advance %', type: 'pct' }, { name: 'credit_days', label: 'Credit (days)', type: 'number' },
    { name: 'valid_till', type: 'date', required: true }, { name: 'call_off_notice_days', label: 'Notice (days)', type: 'number' }, { name: 'min_call_off_qty', label: 'Smallest call-off', type: 'qty' }, { name: 'terms', type: 'area' }, allocations()],
  run: (v) => post('bulk-orders', filled(v)), after: (b) => go(`#/bulk/${b.id}`) }),
  boxes(s), tabs(route, [['active', 'Active', list('active')], ['all', 'All', list('all')],
    ['calls', 'Call-offs', async () => card(null, await table(within(await get('bulk-orders/call-offs'), route), ['number', ['project_code', 'Project'], ['site_name', 'Store'], 'quantity', 'required_by', ['total_paise', 'Total'], ['po_number', 'Purchase order'], ['released_by', 'By'], ['released_at', 'When']], { empty: 'Nothing has been called off yet.' }))],
    ['billing', 'Billing', async () => { const b = await get('bulk-orders/billing'); return [card(null, await billing(within(b.rows, route))), absent(b.not_available)]; }]]));
}
const billing = (rows) => table(rows, [['bulk_order_number', 'Order'], ['project_code', 'Project'], ['site_name', 'Store'], 'allocated', ['taken', 'Taken'], ['billable_paise', 'Billable'], ['invoiced_paise', 'Invoiced'], ['paid_paise', 'Paid'], ['not_yet_invoiced_paise', 'Not invoiced'], ['unbilled_balance_paise', 'Balance']]);
async function oneBulk(id) {
  const [b, bills] = await Promise.all([get(`bulk-orders/${id}`), get(`bulk-orders/${id}/billing`)]);
  return page(b.number, `${b.description} · ${b.vendor_name}`, [back('Bulk orders', '#/bulk'), badge(b.status),
    b.can_call_off && can('bulk_orders.release') && act('Call off', { primary: true, ask: 'A purchase order for this quantity goes to the vendor at once.', fields: [{ name: 'allocation_id', label: 'For', type: 'select', required: true, options: b.allocations.map((a) => [a.id, `${a.project_code} · ${a.site_name} · ${number(a.balance)} left`]) }, { name: 'quantity', type: 'qty', required: true }, { name: 'required_by', type: 'date', required: true }, { name: 'department_id', label: 'Department', type: 'select', options: () => pick.departments() }, { name: 'remarks', type: 'area' }], run: (v) => post(`bulk-orders/${id}/call-offs`, v) }),
    can('bulk_orders.allocate') && b.status === 'active' && act('Change shares', { fields: [allocations(b.allocations.map((a) => ({ project_id: a.project_id, store_id: a.store_id, quantity: number(a.allocated).replaceAll(',', '') })))], run: (v) => put(`bulk-orders/${id}/allocations`, v), submit: 'Save' }),
    can('bulk_orders.create') && b.status === 'active' && act('Close', { danger: true, fields: [reason()], run: (v) => post(`bulk-orders/${id}/close`, v) }),
    b.approval_request_id && link('Approval', `#/approvals/${b.approval_request_id}`, '.btn')],
  card('Order', await details(b, { skip: ['allocations', 'call_offs', 'status', 'number'] })),
  card('Shares', [await table(b.allocations, [['project_code', 'Project'], ['site_name', 'Store'], 'allocated', 'called_off', 'balance']), muted(`Not given to any project: ${number(b.pool)} ${b.uom}.`)]),
  card('Call-offs', await table(b.call_offs, ['number', ['project_code', 'Project'], 'quantity', 'required_by', ['total_paise', 'Total'], ['po_number', 'Purchase order'], 'released_at'], { empty: 'None yet.' })), card('Billing', await billing(bills.rows)));
}

/* ---------- Purchase orders, deliveries and invoices ---------- */

const poColumns = ['number', ['project_id', 'Project'], ['vendor_org_id', 'Vendor'], ['total_paise', 'Total'], 'issued_at', ['delivery_due', 'Due'], ['overdue', 'Late'], ['Received', (p) => (p.received ? human(p.received.status) : '—')], 'status'];
export async function orders(route) {
  if (route.id === 'invoice') return invoice(route.part);
  if (route.id) return purchaseOrder(route.id);
  const pos = can('purchase_orders.view', 'purchase_orders.view_all');
  const bills = has('invoices.core') && can('invoices.view', 'invoices.verify');
  return page('POs, Delivery & Invoices', 'From the order to the vendor’s bill.', null, pos && loaded(async () => boxes(await get('purchase-orders/counts', { project_id: route.params.get('project_id') }))), tabs(route, [
    pos && ['orders', 'Purchase orders', async () => [filters(route, [['show', 'Show', [['open', 'Open'], ['closed', 'Closed']]], ['project_id', 'Project', pick.projects], ['vendor_org_id', 'Vendor', pick.vendors]]),
      card(null, await table(await get('purchase-orders', { tab: route.params.get('show') ?? 'all', project_id: route.params.get('project_id'), vendor_org_id: route.params.get('vendor_org_id') }), poColumns, { open: (p) => `#/orders/${p.id}`, empty: 'No order yet. One is made when an award is approved.' }))]],
    has('receiving.core') && can('receiving.view', 'receiving.record') && ['due', 'Deliveries', async () => card('Still to come', await table(within(await get('receiving/deliveries'), route), [['po_number', 'Order'], ['project_code', 'Project'], ['vendor_name', 'Vendor'], 'description', 'ordered', 'received', 'pending', ['delivery_due', 'Due'], ['overdue', 'Late'], ['dispatch_reference', 'Dispatched']], { open: (d) => (pos ? `#/orders/${d.po_id}` : null), empty: 'Every order has arrived.' }), link('Record a delivery', '#/receiving', '.btn'))],
    bills && ['invoices', 'Invoices', async () => { const s = await get('invoices/summary', { project_id: route.params.get('project_id') }); return [boxes([['To act on', String(s.to_action)], ['Their value', money(s.to_action_paise)], ...Object.entries(s.by_status).map(([k, v]) => [human(k), String(v)])]),
      filters(route, [['status', 'Status', ['to_action', 'submitted', 'mismatch', 'verified', 'approved', 'paid', 'returned']], ['project_id', 'Project', pick.projects]]),
      card(null, await table(await get('invoices', { status: route.params.get('status'), project_id: route.params.get('project_id') }), [['invoice_no', 'Invoice'], 'invoice_date', ['po_number', 'Order'], ['vendor_name', 'Vendor'], ['project_code', 'Project'], ['total_paise', 'Total'], 'due_date', 'status'], { open: (i) => `#/orders/invoice/${i.id}` }))]; }],
  ]));
}
export const invoiceFields = (o) => [{ name: 'invoice_no', label: 'Invoice number', required: true }, { name: 'invoice_date', type: 'date', required: true, value: today() },
  { name: 'lines', type: 'lines', fixed: true, keep: ['line_ref'], value: o.lines.map((l) => ({ line_ref: l.line_ref, qty: number(l.suggested_qty).replaceAll(',', ''), rate_paise: l.po_rate_paise })), help: o.lines.map((l) => `${l.description}: ${number(l.grn_accepted_qty)} accepted, ${number(l.invoiced_qty)} already invoiced`).join('. '), fields: [{ name: 'qty', label: 'Quantity', type: 'qty', required: true }, { name: 'rate_paise', label: 'Rate (₹)', type: 'money', required: true }] },
  { name: 'freight_paise', label: 'Freight (₹)', type: 'money', help: o.freight_paise ? `The order has ${money(o.freight_paise)} for freight.` : undefined }];
async function purchaseOrder(id) {
  const bills = has('invoices.core') && can('invoices.view', 'invoices.verify');
  const [p, forBill] = await Promise.all([get(`purchase-orders/${id}`), bills ? get(`invoices/orders/${id}`) : null]);
  const doc = () => document.getElementById('main').classList.add('paper');
  return page(p.number, null, [back('Purchase orders', '#/orders'), badge(p.status), h('button.btn', { type: 'button', onclick: () => { doc(); window.print(); } }, 'Print'),
    bills && can('invoices.verify') && forBill.can_invoice && act('Record the vendor’s invoice', { fields: invoiceFields(forBill), run: (v) => post(`invoices/orders/${id}`, filled(v)), after: (i) => go(`#/orders/invoice/${i.id}`) }),
    has('receiving.core') && can('receiving.view', 'receiving.record') && link('Receipts', `#/receiving/order/${id}`, '.btn'),
    can('purchase_orders.cancel') && ['issued', 'acknowledged'].includes(p.status) && act('Cancel the order', { danger: true, fields: [reason()], run: (v) => post(`purchase-orders/${id}/cancel`, v) })],
  card('Order', await details(p, { skip: ['lines', 'received', 'number', 'status', 'not_available'] })),
  card('Lines', await table(p.lines, [['line_ref', 'Line'], 'description', ['Quantity', qtyOf], ['basic_rate_paise', 'Rate'], ['gst_bp', 'GST'], ['basic_value_paise', 'Value'], ['received_quantity', 'Received']])),
  bills && card('Invoices', await table(await get('invoices', { po_id: id }), [['invoice_no', 'Invoice'], 'invoice_date', ['total_paise', 'Total'], 'status'], { open: (i) => `#/orders/invoice/${i.id}`, empty: 'No invoice yet.' })),
  p.rfq_id && link('RFQ', `#/rfq/${p.rfq_id}`), absent(p.not_available));
}
async function invoice(id) {
  const i = await get(`invoices/${id}`);
  const verify = can('invoices.verify');
  const m = i.match;
  return page(`Invoice ${i.invoice_no}`, `${i.vendor_name ?? ''} · ${i.po_number}`, [back('Invoices', '#/orders?tab=invoices'), badge(i.status),
    verify && ['submitted', 'mismatch'].includes(i.status) && act('Verify', { primary: true, run: () => post(`invoices/${id}/verify`), done: 'Checked.' }),
    verify && i.status === 'mismatch' && act('Accept the difference', { fields: [{ name: 'note', label: 'Why is it acceptable?', type: 'area', required: true }], run: (v) => post(`invoices/${id}/override`, v) }),
    verify && ['submitted', 'mismatch', 'verified'].includes(i.status) && act('Return to the vendor', { danger: true, fields: [reason()], run: (v) => post(`invoices/${id}/return`, v) }),
    can('payables.pay') && i.status === 'approved' && act('Record the payment', { primary: true, fields: payFields(), run: (v) => post(`invoices/${id}/pay`, filled(v)), done: 'Payment recorded.' }),
    verify && ['submitted', 'mismatch'].includes(i.status) && act('Attach the bill', { fields: [{ name: 'file', type: 'file', required: true }], run: (v) => upload(`invoices/${id}/file`, v) }),
    i.payment_request_id && link('Payment approval', `#/approvals/${i.payment_request_id}`, '.btn')],
  i.match_issues?.length > 0 && h('div.notice', null, h('b', null, 'This invoice does not match:'), h('ul', null, i.match_issues.map((x) => h('li', null, x)))),
  card('Invoice', await details(i, { skip: ['lines', 'match', 'match_issues', 'status'] })), card('Lines', await table(i.lines, [['line_ref', 'Line'], 'description', ['qty', 'Quantity'], ['rate_paise', 'Rate'], ['gst_bp', 'GST'], ['basic_paise', 'Value'], ['gst_paise', 'GST amount']])),
  m && card('Order, receipt and invoice side by side', [badge(m.pass ? 'matched' : 'mismatch'), await table(m.lines, [['line_ref', 'Line'], 'description', ['po_qty', 'Ordered'], ['grn_accepted_qty', 'Accepted'], ['invoiced_before_qty', 'Invoiced before'], ['qty', 'This invoice'], ['po_rate_paise', 'Order rate'], ['rate_paise', 'Invoice rate'],
    ['Quantity right', (l) => badge(l.checks.qty_within_grn && l.checks.qty_within_po ? 'ok' : 'mismatch')], ['Rate right', (l) => badge(l.checks.rate_within_tolerance ? 'ok' : 'mismatch')]]), await details(m.freight)]));
}

/* ---------- Service orders ---------- */

const TDS = async () => (await get('service-orders/standards')).tds_choices.map((c) => [c.code, c.label]);
const orderFields = (o = {}) => [{ name: 'title', required: true, wide: true, value: o.title }, projectField({ required: false, value: o.project_id }), { name: 'site', value: o.site }, { name: 'scope', type: 'area', value: o.scope },
  { name: 'gst_bp', label: 'GST %', type: 'pct', value: o.gst_bp ?? 1800 }, { name: 'tds_section', label: 'TDS', type: 'select', value: o.tds_section, options: TDS }, { name: 'retention_bp', label: 'Retention %', type: 'pct', value: o.retention_bp }, { name: 'pay_days', label: 'Pay within (days)', type: 'number', value: o.pay_days },
  { name: 'start_date', type: 'date', value: o.start_date }, { name: 'end_date', type: 'date', value: o.end_date }, { name: 'terms', type: 'area', value: o.terms },
  { name: 'lines', type: 'lines', required: true, value: o.lines?.map((l) => ({ ...l, qty: number(l.qty).replaceAll(',', '') })), fields: [{ name: 'item_id', label: 'Service', type: 'select', required: true, options: pick.services }, { name: 'qty', label: 'Quantity', type: 'qty', required: true }, { name: 'rate_paise', label: 'Rate (₹)', type: 'money', required: true }] }];
const O_STATUS = ['draft', 'pending_approval', 'approved', 'rejected', 'released', 'acknowledged', 'in_progress', 'completed', 'closed', 'cancelled'];

export async function serviceOrders(route) {
  if (route.id) return serviceOrder(route.id);
  return page('Service Orders', 'Work orders, running-account bills and retention.', [
    can('service_orders.create') && act('New service order', { primary: true, fields: [vendorField(), ...orderFields()], run: (v) => post('service-orders', filled(v)), after: (o) => go(`#/services/${o.id}`), submit: 'Save as draft' }),
    can('service_orders.standards') && act('TDS and retention', { fields: [{ name: 'tds_section', label: 'TDS', type: 'select', required: true, options: TDS }, { name: 'retention_bp', label: 'Retention %', type: 'pct', required: true }], run: (v) => put('service-orders/standards', v), submit: 'Save' })],
  boxes(await get('service-orders/summary', { project_id: route.params.get('project_id') })), filters(route, [['status', 'Status', O_STATUS], ['project_id', 'Project', pick.projects], ['vendor_org_id', 'Vendor', pick.vendors]]),
  card(null, await table(await get('service-orders', Object.fromEntries(['status', 'project_id', 'vendor_org_id'].map((k) => [k, route.params.get(k)]))), [['order_no', 'Order'], 'title', ['vendor_org_id', 'Vendor'], ['project_id', 'Project'], ['value_paise', 'Value'], ['billed_paise', 'Billed'], ['paid_paise', 'Paid'], ['bills_waiting', 'Bills waiting'], 'status'], { open: (o) => `#/services/${o.id}` })));
}
/** Quantities per order line; an empty line is left out. Used by the vendor's screen too. */
export const billFields = (o) => [{ name: 'bill_date', type: 'date', required: true, value: today() }, { name: 'lines', label: 'Work done', type: 'lines', fixed: true, keep: ['id'], value: o.lines.map((l) => ({ id: l.id })), help: o.lines.map((l, n) => `${n + 1}. ${l.title}: ${number(l.balance)} ${l.unit} left`).join('. '), fields: [{ name: 'qty', label: 'Quantity', type: 'qty' }] }, { name: 'note', type: 'area' }];
export const billBody = ({ lines, ...v }) => filled({ ...v, quantities: Object.fromEntries(lines.filter((l) => l.qty !== null).map((l) => [l.id, l.qty])) });
export const billInvoice = (b) => [{ name: 'invoice_no', label: 'Invoice number', required: true }, { name: 'invoice_date', type: 'date', required: true, value: today() }, { name: 'taxable_paise', label: 'Value before GST (₹)', type: 'money', required: true, value: b.taxable_paise }, { name: 'gst_paise', label: 'GST (₹)', type: 'money', required: true, value: b.gst_paise }];

async function serviceOrder(id) {
  const o = await get(`service-orders/${id}`);
  const make = can('service_orders.create');
  const certify = can('service_orders.certify');
  const approve = can('service_orders.approve');
  const pay = can('payables.pay');
  const at = `service-orders/${id}`;
  const bill = (b) => `service-orders/ra-bills/${b.id}`;
  return page(o.order_no, o.title, [back('Service orders', '#/services'), badge(o.status),
    make && ['draft', 'rejected'].includes(o.status) && act('Edit', { fields: orderFields(o), run: (v) => patch(at, filled(v)), submit: 'Save' }),
    make && o.status === 'draft' && act('Send for approval', { primary: true, run: () => post(`${at}/submit`), done: 'Sent for approval.' }), make && ['approved', 'pending_approval'].includes(o.status) && act('Release to the vendor', { primary: true, run: () => post(`${at}/release`), done: 'Released.' }),
    make && ['released', 'acknowledged', 'in_progress'].includes(o.status) && act('Record a bill', { fields: billFields(o), run: (v) => post(`${at}/ra-bills`, billBody(v)) }),
    make && ['acknowledged', 'in_progress'].includes(o.status) && act('Work completed', { ask: 'Mark this order as completed?', run: () => post(`${at}/complete`) }), make && ['draft', 'pending_approval', 'approved', 'rejected'].includes(o.status) && act('Cancel', { danger: true, fields: [reason()], run: (v) => post(`${at}/cancel`, v) }),
    pay && o.status === 'completed' && !o.retention_released_at && (o.retention_request_id ? act('Pay the retention', { fields: payFields(), run: (v) => post(`${at}/retention/release`, filled(v)) }) : act('Ask to release the retention', { run: () => post(`${at}/retention/request`) })),
    o.approval_request_id && link('Approval', `#/approvals/${o.approval_request_id}`, '.btn')],
  card('Order', await details(o, { skip: ['lines', 'bills', 'status', 'order_no'] })), card('Work', await table(o.lines, [['line_no', 'Line'], ['service_code', 'Code'], 'title', 'unit', ['qty', 'Quantity'], ['rate_paise', 'Rate'], ['value_paise', 'Value'], ['billed', 'Billed'], 'balance'])),
  card('Running-account bills', await table(o.bills, [['bill_no', 'Bill'], ['bill_date', 'Date'], ['taxable_paise', 'Work value'], ['gst_paise', 'GST'], ['tds_paise', 'TDS'], ['retention_paise', 'Retention'], ['net_paise', 'To pay'], ['invoice_no', 'Invoice'], 'status', ['reject_reason', 'Reason']], {
    empty: 'No bill yet.',
    acts: (b) => [
      certify && b.status === 'submitted' && act('Certify', { fields: [{ name: 'note', type: 'area' }], run: (v) => post(`${bill(b)}/certify`, filled(v)) }), approve && b.status === 'certified' && act('Approve', { run: () => post(`${bill(b)}/approve`) }),
      (certify || approve) && ['submitted', 'certified'].includes(b.status) && act('Reject', { danger: true, fields: [reason()], run: (v) => post(`${bill(b)}/reject`, v) }), make && b.status === 'approved' && act('Add the invoice', { fields: billInvoice(b), run: (v) => post(`${bill(b)}/invoice`, v) }),
      ['invoiced', 'in_finance', 'cleared', 'paid'].includes(b.status) && act('Checks', { run: () => get(`${bill(b)}/checks`), after: async (c) => { dialog({ title: 'Finance checks', body: h('div', null, await table(Array.isArray(c) ? c : c.checks, ['check', ['ok', 'Passed']])) }); } }),
      pay && b.status === 'invoiced' && act('Verify', { fields: [{ name: 'note', type: 'area' }], run: (v) => post(`${bill(b)}/verify`, filled(v)) }), pay && ['invoiced', 'in_finance'].includes(b.status) && act('Return', { fields: [reason()], run: (v) => post(`${bill(b)}/return`, v) }),
      pay && ['in_finance', 'cleared'].includes(b.status) && act('Pay', { fields: payFields(), run: (v) => post(`${bill(b)}/pay`, filled(v)) })],
  })));
}

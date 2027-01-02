import { download, get, patch, post, put, upload } from '../api.js';
import { can } from '../me.js';
import { vendorOptions } from '../lookups.js';
import { absent, act, anyTable, badge, boxes, card, changed, details, filled, filters, h, link, muted, page, table, tabs } from '../ui.js';
import { human, money, number, today, value } from '../format.js';
import { back, opt, reason } from './common.js';
import { TERMS, billBody, billFields, billInvoice, invoiceFields } from './buy.js';
import { VENDOR } from '../gate.js';

const qtyOf = (r) => `${number(r.quantity)} ${r.uom ?? ''}`;

export async function dashboard() {
  const d = await get('portal/dashboard');
  const { buyer_rating: r, action_required: todo, not_available: missing, ...figures } = d;
  return page('Vendor Portal', 'Your work with every company that buys from you.', null, boxes(figures),
    card('What needs you', todo.length ? await anyTable(todo.map((t) => (typeof t === 'string' ? { action: t } : t))) : muted('Nothing waits for you.')),
    r && card('How buyers rate you', [boxes(r, ['score', 'on_time_pct', 'quality_pct', 'terms_pct', 'price_pct', 'orders']), await table(r.companies, [['company_name', 'Company'], 'score', ['on_time_pct', 'On time'], ['quality_pct', 'Quality'], ['terms_pct', 'Terms'], 'orders'])]), absent(missing));
}

/* ---------- RFQs ---------- */

const quoteFields = () => [{ name: 'basic_rate_paise', label: 'Rate per unit, before GST (₹)', type: 'money', required: true }, { name: 'gst_bp', label: 'GST %', type: 'pct', required: true, value: 1800 }, { name: 'freight_paise', label: 'Freight in all (₹)', type: 'money' }, { name: 'other_charges_paise', label: 'Other charges in all (₹)', type: 'money' }, { name: 'delivery_days', label: 'Delivery (days)', type: 'number', required: true }, { name: 'validity_days', label: 'Quote valid for (days)', type: 'number', required: true, value: 30 },
  { name: 'credit_days', label: 'Credit you give (days)', type: 'number' }, { name: 'advance_bp', label: 'Advance you need %', type: 'pct' }, { name: 'technical_compliance', label: 'Do you meet the specification?', type: 'select', required: true, value: 'compliant', options: [['compliant', 'Fully'], ['deviation', 'With a deviation'], ['non_compliant', 'No']] }, { name: 'make_brand', label: 'Make' }, { name: 'remarks', type: 'area' }];
const EACH = new Set(['basic_rate_paise', 'gst_bp', 'make_brand']);
/** Items asked for together: a rate for each, and one set of terms. */
const quoteTogether = (items, before) => act(before ? 'Quote all again' : `Quote all ${items.length} items`, { primary: true, title: 'One quotation for these items', ask: 'Leave the rate empty for what you do not supply. A quotation cannot be changed after it is sent.', submit: 'Send the quotation',
  fields: [{ name: 'lines', label: 'Your rates', type: 'lines', fixed: true, keep: ['rfq_id'], head: (i) => i.title, value: items.map((i) => ({ rfq_id: i.id, title: `${i.description}: ${qtyOf(i)}` })), fields: quoteFields().filter((f) => EACH.has(f.name)).map((f) => ({ ...f, required: f.name === 'gst_bp' })) },
    ...quoteFields().filter((f) => !EACH.has(f.name)).map((f) => (f.type === 'money' ? { ...f, help: 'For all the items together.' } : f))],
  run: ({ lines, ...v }) => {
    const priced = lines.filter((l) => l.basic_rate_paise !== null);
    if (!priced.length) throw Object.assign(new Error('Enter at least one rate.'), { status: 0 });
    return post('quotations/package/quote', { lines: priced.map(filled), ...filled(v) });
  }, done: 'Quotation sent.' });
export async function rfqs(route) {
  if (route.id) {
    const r = await get(`portal/rfqs/${route.id}`);
    const items = r.package_id ? (await get('portal/rfqs')).filter((o) => o.package_id === r.package_id) : [];
    const ask = items.filter((o) => o.can_quote);
    const questions = (await get('quotations/questions/mine')).filter((q) => q.rfq_id === r.id);
    return page(r.number, r.company_name, [back('RFQs', '#/rfqs'), badge(r.status), ask.length > 1 && quoteTogether(ask, ask.some((o) => o.my_quotation)), r.can_quote && act(ask.length > 1 ? 'Quote only this item' : r.my_quotation ? 'Quote again' : 'Send a quotation', { primary: ask.length < 2, title: `Quotation for ${r.description}`, ask: `${qtyOf(r)} by ${value('d', r.required_by)}. A quotation cannot be changed after it is sent.`, fields: quoteFields(), run: (v) => post(`quotations/rfqs/${r.id}/quote`, filled(v)), done: 'Quotation sent.' })],
      card('What they need', await details(r, { skip: ['my_quotation', 'number', 'status', 'can_quote', 'accepting_quotes', 'package_id'] })), questions.length > 0 && card('The company asks', await table(questions, ['question', ['asked_at', 'When'], ['Your answer', (q) => q.answer ?? '—']], { acts: (q) => !q.answer && [act('Answer', { primary: true, ask: q.question, submit: 'Send', fields: [{ name: 'answer', type: 'area', required: true }], run: (v) => post(`quotations/questions/${q.id}/answer`, v), done: 'Answer sent.' })] })), items.length > 1 && card('Asked for together', await table(items, ['number', 'description', ['Quantity', qtyOf], ['Your quote', (o) => (o.my_quotation ? money(o.my_quotation.landed_rate_paise) : 'Not sent')]], { open: (o) => `#/rfqs/${o.id}` })), r.my_quotation ? card('Your quotation', await details(r.my_quotation)) : !r.can_quote && muted('This RFQ takes no more quotations.'));
  }
  return page('RFQs & Quotations', 'Send your best rate before the deadline.', null, tabs(route, [
    ['rfqs', 'RFQs', async () => [filters(route, [['status', 'Status', ['open', 'closed']]]), card(null, await table(await get('portal/rfqs', { status: route.params.get('status') }), ['number', ['company_name', 'Company'], 'description', ['Quantity', qtyOf], 'required_by', ['quotation_deadline', 'Quote by'], ['days_left', 'Days left'], ['Your quote', (r) => (r.my_quotation ? money(r.my_quotation.landed_rate_paise) : 'Not sent')], 'status'], { open: (r) => `#/rfqs/${r.id}`, empty: 'No RFQ yet.' }))]],
    ['quotes', 'My quotations', async () => card(null, await table(await get('portal/quotations'), [['rfq_number', 'RFQ'], ['company_name', 'Company'], 'description', ['basic_rate_paise', 'Rate'], ['landed_rate_paise', 'Landed rate'], ['total_paise', 'Total'], 'valid_till', 'status'], { empty: 'No quotation yet.' }))],
  ]));
}

// While a round is open the vendor's rank and deadline can change at any moment (another
// vendor bids, a late bid extends the deadline), so the page reads them again every
// 15 seconds - but never while the vendor is typing a bid in the dialog.
const REFRESH_MS = 15_000;
let refreshTimer = null;

export async function bids() {
  clearTimeout(refreshTimer);
  const d = await get('negotiations/me/requests');
  const here = location.hash;
  if (d.requests.some((r) => r.open)) {
    const again = () => {
      if (location.hash !== here) return;
      if (document.querySelector('dialog[open]')) { refreshTimer = setTimeout(again, REFRESH_MS); return; }
      changed();
    };
    refreshTimer = setTimeout(again, REFRESH_MS);
  }
  return page('Negotiations', 'A company asks for a better rate. Your last bid in the round counts. While a round is open this page updates itself every 15 seconds.', null, card(null, await table(d.requests, [['company_name', 'Company'], ['rfq_number', 'RFQ'], 'description', ['Quantity', qtyOf], 'kind', ['deadline_at', 'Until'], ['first_basic_rate_paise', 'Your first rate'], ['my_current_basic_rate_paise', 'Your rate now'], ['my_rank', 'Your rank'], ['Lowest rate now', (r) => (r.lowest_landed_rate_paise == null ? '—' : money(r.lowest_landed_rate_paise))], ['open', 'Open'], ['Why closed', (r) => ({ company_closed: 'The company closed its negotiations', not_approved: 'You are not approved by this company at the moment' })[r.closed_reason] ?? '']], {
    empty: 'No company is negotiating with you.', acts: (r) => r.open && [act('Bid', { primary: true, title: `Bid for ${r.description}`, fields: [{ name: 'basic_rate_paise', label: 'New rate per unit, before GST (₹)', type: 'money', required: true, help: `Now ${money(r.my_current_basic_rate_paise)}. A bid cannot be taken back.` }, r.confirm_drop_bp > 0 && { name: 'confirm_big_drop', label: `Yes, this is a big drop (more than ${r.confirm_drop_bp / 100}%) and it is right`, type: 'check' }, { name: 'remarks', type: 'area' }], run: (v) => post(`negotiations/me/rounds/${r.round_id}/bid`, filled(v)), after: (reply) => changed(reply.already_received ? 'That bid was already received. Nothing was sent twice.' : 'Bid sent.') })] })));
}

/* ---------- Orders ---------- */

export async function orders(route) {
  if (route.id) return order(route.id);
  return page('Purchase Orders', null, null, filters(route, [['status', 'Status', ['open', 'closed', 'cancelled']]]), card(null, await table(await get('portal/purchase-orders', { status: route.params.get('status') }), ['number', ['company_name', 'Company'], 'description', ['Quantity', qtyOf], ['total_paise', 'Total'], ['delivery_due', 'Due'], ['overdue', 'Late'], ['received_quantity', 'Received'], ['to_invoice_quantity', 'To invoice'], 'status'], { open: (p) => `#/myorders/${p.id}`, empty: 'No order yet.' })));
}
async function order(id) {
  const p = await get(`portal/purchase-orders/${id}`);
  const bill = p.can_invoice ? await get(`invoices/me/orders/${id}`) : null;
  return page(p.number, p.company_name, [back('Orders', '#/myorders'), badge(p.status), p.can_acknowledge && act('Accept the order', { primary: true, run: () => post(`purchase-orders/vendor/${id}/acknowledge`), done: 'Accepted.' }),
    p.can_dispatch && act('Record dispatch', { primary: true, fields: [{ name: 'dispatched_on', type: 'date', required: true, value: today() }, { name: 'reference', label: 'LR or docket number', required: true }, { name: 'vehicle', label: 'Vehicle number' }], run: (v) => post(`purchase-orders/vendor/${id}/dispatch`, filled(v)), done: 'The company can see it is on the way.' }), bill && act('Send an invoice', { primary: true, fields: invoiceFields(bill), run: (v) => post(`invoices/me/orders/${id}`, filled(v)), done: 'Invoice sent.' })],
  card('Order', await details(p, { skip: ['lines', 'status', 'number', 'can_invoice', 'can_acknowledge', 'can_dispatch', 'terms'] })), TERMS.some(([k]) => p.terms?.[k]) && card('Terms of this order', h('ol', null, TERMS.filter(([k]) => p.terms[k]).map(([k, name]) => h('li', null, h('b', null, `${name}. `), p.terms[k])))), card('Lines', await table(p.lines, [['line_ref', 'Line'], 'description', ['Quantity', qtyOf], ['basic_rate_paise', 'Rate'], ['basic_value_paise', 'Value'], ['received_quantity', 'Received'], ['invoiced_quantity', 'Invoiced'], ['to_invoice_quantity', 'To invoice']])));
}

export async function work(route) {
  if (!route.id) return page('Service Orders', 'Work orders given to you.', null, card(null, await table(await get('service-orders/me/orders'), [['order_no', 'Order'], ['company_name', 'Company'], 'title', 'site', ['value_paise', 'Value'], ['billed_paise', 'Billed'], ['paid_paise', 'Paid'], 'status'], { open: (o) => `#/work/${o.id}`, empty: 'No work order yet.' })));
  const at = `service-orders/me/orders/${route.id}`;
  const o = await get(at);
  return page(o.order_no, o.title, [back('Service orders', '#/work'), badge(o.status), o.status === 'released' && act('Accept the order', { primary: true, run: () => post(`${at}/acknowledge`), done: 'Accepted.' }), ['acknowledged', 'in_progress'].includes(o.status) && act('Send a bill', { primary: true, fields: billFields(o), run: (v) => post(`${at}/ra-bills`, billBody(v)), done: 'Bill sent.' })],
    card('Order', await details(o, { skip: ['lines', 'bills', 'status'] })), card('Work', await table(o.lines, [['line_no', 'Line'], 'title', 'unit', ['qty', 'Quantity'], ['rate_paise', 'Rate'], ['value_paise', 'Value'], 'billed', 'balance'])),
    card('Bills', await table(o.bills, [['bill_no', 'Bill'], 'bill_date', ['taxable_paise', 'Work value'], ['gst_paise', 'GST'], ['tds_paise', 'TDS'], ['retention_paise', 'Retention'], ['net_paise', 'To be paid'], ['invoice_no', 'Invoice'], 'status', ['reject_reason', 'Reason']], { empty: 'No bill yet.', acts: (b) => b.status === 'approved' && [act('Add the invoice', { primary: true, fields: billInvoice(b), run: (v) => post(`${at}/ra-bills/${b.id}/invoice`, v) })] })));
}

export const invoices = async () => page('Invoices', 'To send one, open the purchase order it is for.', null, card(null, await table(await get('invoices/me'), [['invoice_no', 'Invoice'], 'invoice_date', ['po_number', 'Order'], ['total_paise', 'Total'], 'due_date', 'status', ['returned_reason', 'Why returned'], 'paid_at'], { empty: 'No invoice yet.', acts: (i) => [link('Order', `#/myorders/${i.po_id}`, '.btn'), i.document_id && act('Open the bill', { run: async () => download((await get(`invoices/me/${i.id}/file`)).url), done: 'Opened.' })] })));

/* ---------- Money ---------- */

export async function money_(route) {
  const all = await get('payables/me/statements');
  if (!all.length) return page('Statement & GST', null, null, muted('No company has a ledger with you yet.'));
  const id = all.some((c) => c.company_org_id === route.id) ? route.id : all[0].company_org_id;
  return page('Statement & GST', 'What each company owes you, and what its GST check says.', null, card('Companies', await table(all, [['company_name', 'Company'], ['due_to_you_paise', 'Due to you'], ['advance_received_paise', 'Advance received']], { open: (c) => `#/mymoney/${c.company_org_id}` })), tabs(route, [
    ['statement', 'Statement', async () => { const s = await get(`payables/me/statements/${id}`); return card(s.company_name, await table(s.lines, [['entry_date', 'Date'], ['type_name', 'Type'], 'reference', 'particulars', ['debit_paise', 'Paid to you'], ['credit_paise', 'Your bill'], ['balance_paise', 'Balance']])); }],
    ['gst', 'GST', async () => { const g = await get(`payables/me/gst/${id}`); return [card('Returns', await table(g.months, [['return_month', 'Month'], ['gstr1', 'GSTR-1'], ['gstr3b', 'GSTR-3B'], 'invoices', 'problems', ['Your proof', (m) => (m.proof ? human(m.proof.status) : '—')]], { acts: (m) => m.can_upload && [act('Send proof of filing', { fields: [{ name: 'arn', label: 'ARN or challan number', required: true }, { name: 'note', type: 'area' }], run: (v) => post(`payables/me/gst/${id}/proofs`, { return_month: m.return_month, ...filled(v) }) })] })), card('Invoices not matched in GST yet', await table(g.invoices_not_reconciled, [['invoice_no', 'Invoice'], 'invoice_date', ['tax_paise', 'Tax'], ['status_label', 'Why'], ['on_hold', 'Payment on hold']], { empty: 'Every invoice is matched.' }))]; }],
  ]));
}
export { money_ as money };

/* ---------- My company ---------- */

export async function companies() {
  const manage = can('vendors.profile.manage');
  const at = (r, a) => (v) => post(`vendors/me/relationships/${r.id}/${a}`, v);
  const text = (needed) => ({ name: 'note', type: 'area', required: needed });
  return page('Companies', 'Companies you supply, or have asked to supply.', manage && act('Ask to supply a company', { primary: true, fields: [{ name: 'company_gstin', label: 'Its GSTIN', required: true }, text(false)], run: (v) => post('vendors/me/applications', filled(v)), done: 'Sent.' }), card(null, await table(await get('vendors/me/relationships'), [['buyer_name', 'Company'], ['initiated_by', 'Started by'], 'payment_terms', ['status_reason', 'Their note'], ['created_at', 'Since'], 'status'], { empty: 'No company yet.', acts: (r) => manage && [
    r.status === 'invited' && [act('Accept', { primary: true, fields: [text(false)], run: at(r, 'accept') }), act('Decline', { fields: [text(false)], run: at(r, 'decline') })], r.status === 'info_requested' && act('Answer', { primary: true, fields: [text(true)], run: at(r, 'respond') }), r.status === 'applied' && act('Withdraw', { fields: [text(false)], run: at(r, 'withdraw') })] })));
}

export function profile(route) {
  const manage = can('vendors.profile.manage');
  return page('Profile & Team', null, null, tabs(route, [
    ['profile', 'Profile', async () => { const [p, o, checks] = await Promise.all([get('vendors/me/profile'), vendorOptions(), get('vendors/me/tax-checks')]); const names = new Map([...o.product_categories, ...o.service_categories].map((c) => [c.code, c.name])); const named = (k) => p[k].map((c) => names.get(c) ?? c);
      const fixed = new Set(['legal_name', 'gstin', 'pan']);
      return [card(p.display_name, await details({ ...p, product_categories: named('product_categories'), service_categories: named('service_categories') }), manage && act('Edit', { submit: 'Save', fields: [...VENDOR.filter((f) => !fixed.has(f.name)).map((f) => ({ ...f, value: p[f.name] })), { name: 'product_categories', label: 'You supply', type: 'many', value: p.product_categories, options: opt(o.product_categories) }, { name: 'service_categories', label: 'You do', type: 'many', value: p.service_categories, options: opt(o.service_categories) }, { name: 'operating_states', label: 'States you work in', type: 'many', value: p.operating_states, options: o.operating_states.map((s) => [s, s]) }, { name: 'certificates', label: 'Certificates, with commas', type: 'list', value: p.certificates.join(', ') }], run: (v) => patch('vendors/me/profile', { ...v, certificates: v.certificates ?? [] }) })),
        card('GSTIN and PAN checks', [checks[0]?.simulated && muted('No tax provider is connected yet: only the number’s own format is really checked.'), await table(checks, ['checked_at', 'gstin', 'pan_matches_gstin', 'gstin_status', 'name_matches', ['outcome', 'Result'], 'note'])], manage && act('Check now', { run: () => post('vendors/me/tax-check') }))]; }],
    ['team', 'Team', async () => { const t = can('vendors.team.manage'); return card('People who sign in for your company', await table(await get('vendors/me/team'), [['full_name', 'Name'], 'email', 'admin', 'status'], { acts: (u) => t && [u.status === 'active' ? act('Block', { danger: true, fields: [reason(false)], run: (v) => put(`vendors/me/team/${u.user_id}/status`, { status: 'disabled', ...v }) }) : act('Unblock', { run: () => put(`vendors/me/team/${u.user_id}/status`, { status: 'active' }) })] }), t && act('Add a person', { fields: [{ name: 'full_name', label: 'Name', required: true }, { name: 'email', type: 'email', required: true }, { name: 'admin', label: 'May manage the team', type: 'check' }], run: (v) => post('vendors/me/team', v), done: 'Added. They get a link to set their password.' })); }],
  ]));
}

export async function papers() {
  const manage = can('vendors.profile.manage');
  const [banks, docs, old] = await Promise.all([get('vendors/me/bank-accounts'), get('vendors/me/documents', { include_old: false }), get('vendors/me/expiring-documents')]);
  return page('Bank & Documents', 'Companies check these before they buy from you.', null, old.length > 0 && h('p.notice', null, `${old.length} of your papers run out soon.`),
    card('Bank accounts', await table(banks, [['bank_name', 'Bank'], 'branch', 'ifsc', 'account_type', ['account_number_masked', 'Account'], ['is_primary', 'Main'], ['Checked by', (b) => b.checks.map((c) => `${c.buyer_name}: ${human(c.decision)}`).join('; ') || '—'], 'status'], { empty: 'No bank account yet.', acts: (b) => manage && b.status === 'active' && [!b.is_primary && act('Make it the main one', { run: () => post(`vendors/me/bank-accounts/${b.id}/make-primary`) }), act('Stop using', { danger: true, ask: 'Stop using this account?', run: () => post(`vendors/me/bank-accounts/${b.id}/deactivate`) })] }), manage && act('Add an account', { fields: [{ name: 'account_holder', required: true }, { name: 'bank_name', required: true }, { name: 'branch' }, { name: 'ifsc', required: true }, { name: 'account_type', type: 'select', required: true, value: 'current', options: ['savings', 'current', 'cash_credit', 'overdraft'] }, { name: 'account_number', required: true, autocomplete: 'off' }, { name: 'make_primary', label: 'Make it the main one', type: 'check' }], run: (v) => post('vendors/me/bank-accounts', filled(v)) })),
    card('Papers', await table(docs, [['doc_type', 'Paper'], ['filename', 'File'], 'title', 'valid_until', 'expired', ['Reviews', (d) => d.reviews.map((r) => `${r.buyer_name}: ${human(r.decision)}${r.reason ? ` (${r.reason})` : ''}`).join('; ') || '—']], { empty: 'No paper yet.', acts: (d) => [act('Open', { run: () => post(`vendors/me/documents/${d.id}/link`), after: (r) => download(r.url) }), manage && act('Withdraw', { ask: 'Withdraw this paper? Companies can no longer open it.', danger: true, run: () => post(`vendors/me/documents/${d.id}/withdraw`) })] }), manage && act('Add a paper', { fields: [{ name: 'doc_type', label: 'Paper', type: 'select', required: true, options: [['gst_certificate', 'GST certificate'], ['pan_card', 'PAN card'], ['cancelled_cheque', 'Cancelled cheque'], ['certificate', 'Certificate'], ['other', 'Other']] }, { name: 'file', type: 'file', required: true }, { name: 'bank_account_id', label: 'Bank account (for a cheque)', type: 'select', options: banks.filter((b) => b.status === 'active').map((b) => [b.id, `${b.bank_name} ${b.account_number_masked}`]) }, { name: 'title' }, { name: 'valid_until', type: 'date' }], run: (v) => upload('vendors/me/documents', v) })));
}

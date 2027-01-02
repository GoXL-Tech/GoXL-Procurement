import { download, get, post, put, upload } from '../api.js';
import { can } from '../me.js';
import { pick } from '../lookups.js';
import { act, badge, bars, boxes, card, changed, details, dialog, filled, filters, h, importer, link, muted, page, table, tabs } from '../ui.js';
import { human, label, money, number, short, today, value } from '../format.js';
import { back, payFields, projectField, reason, vendorField } from './common.js';

const big = (d) => boxes(Object.entries(d).filter(([, v]) => v === null || typeof v !== 'object').map(([k, v]) => [label(k), /_paise$/.test(k) ? short(v) : value(k, v)]));
/** Type to keep only the rows that hold the words; `of` says what is looked at. */
function search(rows, of, draw, what) {
  const box = h('div');
  const show = async (word = '') => { const words = word.toLowerCase().split(/\s+/).filter(Boolean); box.replaceChildren(await draw(rows.filter((r) => { const t = of(r).filter(Boolean).join(' ').toLowerCase(); return words.every((w) => t.includes(w)); }))); };
  show();
  return [h('div.filters', null, h('label.fld', null, h('span', null, 'Search'), h('input', { type: 'search', placeholder: what, oninput: (e) => show(e.target.value) }))), box];
}
const remind = (key, name = 'Remind Accounts', ask = 'Accounts and the Procurement Manager get a reminder now. The same reminder goes only once a day.') => key && can('notifications.send') && act(name, { ask, run: () => post('notifications/events/send', { keys: [key] }), done: 'Reminder sent.' });
const note = (text = 'Note') => ({ name: 'note', label: text, type: 'area', required: true });

/* ---------- Payables ---------- */

const billAt = (b) => ({ legacy: `#/payables/${b.record_id}`, invoice: `#/orders/invoice/${b.record_id}`, service: `#/services/${b.record_id}` }[b.kind]);
export async function payables(route) {
  if (route.id) return bill(route.id);
  const pay = can('payables.pay');
  const project_id = route.params.get('project_id');
  return page('Bills & Payables', 'Every unpaid bill, and when it falls due.', pay && [
    act('Add an old bill', { fields: [vendorField(), { name: 'invoice_no', label: 'Invoice number', required: true }, { name: 'invoice_date', type: 'date', required: true }, { name: 'amount_paise', label: 'Amount with GST (₹)', type: 'money', required: true }, { name: 'gst_rate_bp', label: 'GST %', type: 'pct', required: true, value: 1800 }, { name: 'description', required: true, wide: true }, { name: 'due_date', type: 'date' }, { name: 'credit_days', label: 'Or credit days', type: 'number' }, { name: 'hsn_sac', label: 'HSN / SAC' }, projectField({ required: false }), { name: 'note', type: 'area' }], run: (v) => post('payables/bills', filled(v)) }),
    importer('Import old bills', { send: (v, confirm) => upload('payables/bills/import', { ...v, confirm }) })],
  tabs(route, [
    ['bills', 'Bills to pay', async () => [filters(route, [['project_id', 'Project', pick.projects], ['vendor_org_id', 'Vendor', pick.vendors], ['due', 'Falls due', [['late', 'Overdue'], ['week', 'In the next 7 days']]]]), card(null, await table((await get('payables/bills/pending', { project_id, vendor_org_id: route.params.get('vendor_org_id') })).filter((b) => ({ late: b.days_overdue > 0, week: b.days_overdue <= 0 && b.days_overdue >= -7 })[route.params.get('due')] ?? true), [['ref', 'Bill'], 'kind', ['vendor_name', 'Vendor'], ['project_id', 'Project'], 'description', ['hsn_sac', 'HSN / SAC'], ['order_ref', 'Order'], ['amount_paise', 'To pay'], 'invoice_date', 'due_date', ['Late', (b) => (b.days_overdue > 0 ? `${b.days_overdue} days` : 'No')], 'status'], { open: billAt, empty: 'No unpaid bill.', acts: (b) => remind(b.reminder_key) }))]],
    ['ageing', 'Ageing', async () => { const s = await get('payables/bills/summary', { project_id }); const { ageing_paise: ages, by_project: projects, by_vendor: vendors, ...rest } = s;
      return [filters(route, [['project_id', 'Project', pick.projects]]), big(rest), h('div.grid2', null, card('How late', bars(Object.entries(ages).map(([k, v]) => ({ name: human(k.replace(/^(\d+)_(\d+)_/, '$1–$2_')), value: v, text: money(v) })))), card('By project', await table(Object.entries(projects).map(([id, v]) => ({ project_id: id === 'none' ? null : id, ...v })), [['project_id', 'Project'], 'bills', ['pending_paise', 'To pay'], ['overdue_paise', 'Overdue']]))), card('By vendor', await table(vendors, [['vendor_name', 'Vendor'], ...Object.keys(vendors[0] ?? {}).filter((k) => !/vendor/.test(k)).map((k) => [k, label(k)])]))]; }],
  ]));
}
async function bill(id) {
  const b = await get(`payables/bills/${id}`);
  const pay = can('payables.pay');
  return page(`Bill ${b.invoice_no}`, b.description, [back('Payables', '#/payables'), pay && b.status === 'pending' && act('Ask for payment approval', { primary: true, run: () => post(`payables/bills/${id}/request-payment`), done: 'Sent for approval.' }), pay && b.status === 'approved' && act('Record the payment', { primary: true, fields: payFields(), run: (v) => post(`payables/bills/${id}/pay`, filled(v)) }),
    can('payables.manage') && ['pending', 'approved', 'awaiting_approval'].includes(b.status) && act('Cancel', { danger: true, fields: [reason()], run: (v) => post(`payables/bills/${id}/cancel`, v) })], card('Bill', await details(b)));
}

/* ---------- Party ledger and bank ---------- */

export async function ledger(route) {
  if (route.id === 'payment') return payment(route.part);
  if (route.id) return party(route);
  const pay = can('payables.pay');
  const manage = can('payables.manage');
  return page('Party Ledger & Payments', 'What is owed to each vendor, every payment, and the bank’s side of it.', [h('button.btn', { type: 'button', onclick: () => download('payables/parties.csv', { project_id: route.params.get('project_id') }) }, 'Download CSV'),
    pay && act('Ask for an advance', { primary: true, ask: 'The payment goes for approval first.', fields: [vendorField(), { name: 'amount_paise', label: 'Amount (₹)', type: 'money', required: true }, projectField({ required: false }), { name: 'purpose' }], run: (v) => post('payables/payments', filled(v)), done: 'Sent for approval.' }),
    manage && act('Opening balance', { fields: [vendorField(), { name: 'amount_paise', label: 'Amount (₹)', type: 'money', required: true }, { name: 'direction', type: 'select', required: true, options: [['we_owe', 'We owe them'], ['advance', 'They hold our advance']] }, { name: 'as_on', type: 'date', required: true, value: today() }, { name: 'note' }], run: (v) => post('payables/opening-balances', filled(v)) })],
  big(await get('payables/summary', { project_id: route.params.get('project_id') })), tabs(route, [
    ['parties', 'Vendors', async () => search(await get('payables/parties', { project_id: route.params.get('project_id') }), (p) => [p.vendor_name, p.vendor_code, p.gstin, p.pan, human(p.vendor_type ?? '')], async (rows) => card(null, await table(rows, [['vendor_name', 'Vendor'], ['vendor_type', 'Type'], ['gstin', 'GSTIN'], ['billed_paise', 'Billed'], ['paid_paise', 'Paid'], ['tds_paise', 'TDS'], ['retention_held_paise', 'Retention held'], ['payable_paise', 'We owe'], ['advance_paise', 'Our advance'], ['last_payment_on', 'Last paid'], ['last_paid_to', 'To account']], { open: (p) => `#/ledger/${p.vendor_org_id}`, empty: 'No vendor found.' })), 'Name, code, GSTIN or PAN')],
    ['payments', 'Payments', async () => [filters(route, [['status', 'Status', ['awaiting_approval', 'approved', 'released', 'rejected', 'cancelled', 'reversed']], ['vendor_org_id', 'Vendor', pick.vendors], ['bank_match', 'Bank', ['matched', 'unmatched']], ['without_utr', 'UTR', [['true', 'Missing']]]]),
      h('div.acts', null, h('button.btn', { type: 'button', onclick: () => download('payables/payments.csv', payFilter(route)) }, 'Download this list')), card(null, await table(await get('payables/payments', payFilter(route)), [['purpose', 'For'], ['vendor_org_id', 'Vendor'], 'kind', ['amount_paise', 'Amount'], 'paid_on', ['mode_name', 'Mode'], ['paid_from', 'Paid from'], ['UTR', (p) => p.utr ?? (p.missing_utr ? badge('overdue', 'Missing') : '—')], 'status', ['Bank', (p) => (p.amount_differs ? badge('overdue', `Bank says ${money(p.bank_amount_paise)}`) : p.bank_match ? badge(p.bank_match) : '—')]], { open: (p) => `#/ledger/payment/${p.id}` }))]],
    ['bank', 'Bank statement', async () => {
      const [lines, files] = await Promise.all([get('payables/bank-lines', { status: route.params.get('line') }), get('payables/bank-statements')]);
      return [filters(route, [['line', 'Lines', ['unmatched', 'matched', 'ignored']]]), card('Lines', await table(lines, [['txn_date', 'Date'], ['amount_paise', 'Amount'], 'reference', 'narration', 'status', ['match_kind', 'Matched by'], 'note'], { empty: 'No bank line. Upload a statement first.', acts: (l) => pay && [
        l.status === 'unmatched' && act('Match', { fields: [{ name: 'payment_id', label: 'Payment', type: 'select', required: true, options: async () => (await get('payables/payments', { status: 'released', bank_match: 'unmatched' })).map((p) => [p.id, `${money(p.amount_paise)} · ${p.purpose ?? ''} · ${p.utr ?? 'no UTR'}`]) }, { name: 'note' }], run: (v) => post(`payables/bank-lines/${l.id}/match`, filled(v)) }), l.status === 'unmatched' && act('Ignore', { fields: [reason()], run: (v) => post(`payables/bank-lines/${l.id}/ignore`, v) }), l.status !== 'unmatched' && act('Undo', { fields: [reason()], run: (v) => post(`payables/bank-lines/${l.id}/unmatch`, v) })] }),
      pay && [act('Match all again', { run: () => post('payables/bank-match/run'), done: 'Matched again.' }), act('Upload a statement', { primary: true, fields: [{ name: 'file', type: 'file', required: true, accept: '.csv,.xlsx' }, { name: 'bank_label', label: 'Bank account' }], run: (v) => upload('payables/bank-statements', v) })]), card('Statements', await table(files, [['filename', 'File'], ['bank_label', 'Bank'], ['rows_read', 'Rows'], ['lines_kept', 'Payments'], 'skipped', ['uploaded_by', 'By'], ['uploaded_at', 'When']]))];
    }],
  ]));
}
const payFilter = (route) => ({ ...Object.fromEntries(['status', 'vendor_org_id', 'bank_match', 'project_id'].map((k) => [k, route.params.get(k)])), without_utr: route.params.get('without_utr') === 'true' });
async function party(route) {
  const p = Object.fromEntries(['date_from', 'date_to', 'project_id'].map((k) => [k, route.params.get(k)]));
  const [l, all, bills] = await Promise.all([get(`payables/parties/${route.id}/ledger`, p), get('payables/parties'), get('payables/bills/pending', { vendor_org_id: route.id })]);
  const who = all.find((x) => x.vendor_org_id === route.id);
  return page(l.vendor_name, 'Ledger', [back('Ledger', '#/ledger'), h('button.btn', { type: 'button', onclick: () => download(`payables/parties/${route.id}/ledger.csv`, p) }, 'Download CSV')], filters(route, [['date_from', 'From', 'date'], ['date_to', 'To', 'date'], ['project_id', 'Project', pick.projects]]),
    boxes([['Brought forward', money(l.brought_forward_paise)], ['Closing balance', money(l.closing_balance_paise)], ['Unpaid bills', money(bills.reduce((s, b) => s + b.amount_paise, 0))]]),
    who && card('Vendor', await details({ gstin: who.gstin, pan: who.pan, vendor_type: who.vendor_type, last_paid_to: who.last_paid_to, last_payment_on: who.last_payment_on, retention_held_paise: who.retention_held_paise })),
    bills.length > 0 && card('Unpaid bills', await table(bills, [['ref', 'Bill'], 'description', ['amount_paise', 'To pay'], 'due_date', ['Late', (b) => (b.days_overdue > 0 ? `${b.days_overdue} days` : 'No')], 'status'], { open: billAt })),
    card('Ledger', await table(l.lines, [['entry_date', 'Date'], ['type_name', 'Type'], 'reference', 'particulars', ['project_id', 'Project'], ['debit_paise', 'Debit'], ['credit_paise', 'Credit'], ['balance_paise', 'Balance']], { acts: (e) => can('payables.manage') && !e.reverses_entry_id && e.entry_type !== 'payment' && [act('Reverse', { danger: true, fields: [reason()], run: (v) => post(`payables/entries/${e.id}/reverse`, v) })] })));
}
async function payment(id) {
  const p = await get(`payables/payments/${id}`);
  const at = `payables/payments/${id}`;
  const pay = can('payables.pay');
  return page('Payment', p.purpose, [back('Payments', '#/ledger?tab=payments'), pay && p.status === 'approved' && act('Release', { primary: true, fields: payFields(), run: (v) => post(`${at}/release`, filled(v)) }), pay && p.status === 'released' && !p.utr && act('Add the UTR', { fields: [{ name: 'utr', label: 'UTR', required: true }], run: (v) => post(`${at}/utr`, v) }), pay && p.status === 'released' && act('Paid from which account', { fields: [{ name: 'paid_from', label: 'Your bank account', required: true, value: p.paid_from, suggest: async () => (await get('payables/own-accounts')).map((name) => [name]), help: 'For example: HDFC current 4471.' }], run: (v) => post(`${at}/paid-from`, v), submit: 'Save' }), pay && ['awaiting_approval', 'approved', 'rejected'].includes(p.status) && act('Cancel', { danger: true, fields: [reason(false)], run: (v) => post(`${at}/cancel`, v) }),
    pay && p.status === 'released' && (p.bank_match === 'matched' ? act('Not in the bank after all', { fields: [reason()], run: (v) => post(`${at}/unmark`, v) }) : act('Seen in the bank', { fields: [note('How do you know?')], run: (v) => post(`${at}/mark-matched`, v) })), can('payables.manage') && p.status === 'released' && act('Reverse', { danger: true, fields: [reason()], run: (v) => post(`${at}/reverse`, v) }), p.approval_request_id && link('Approval', `#/approvals/${p.approval_request_id}`, '.btn')], p.amount_differs && h('p.notice', null, `The bank statement says ${money(p.bank_amount_paise)} left the account, but ${money(p.amount_paise)} was recorded here.`), card('Payment', await details(p)));
}

/* ---------- GST ---------- */

const G_STATUS = ['matched', 'value_mismatch', 'not_in_gstr2b', 'awaiting_gstr1', 'gstin_cancelled', 'gstin_suspended', 'not_checked', 'reconciled_manual'];
export async function gst(route) {
  const pay = can('payables.pay');
  const [s, conf] = await Promise.all([get('payables/gst/summary', { project_id: route.params.get('project_id') }), get('payables/gst/settings')]);
  const { by_vendor: vendors, by_hsn: codes, ...boxesOf } = s;
  const of = ({ source_module, subject_type, subject_id }) => ({ source_module, subject_type, subject_id });
  return page('GST Verification', 'Which vendors’ invoices are in GSTR-2B, and what credit is at risk.', [
    pay && act('Upload GSTR-2B', { primary: true, fields: [{ name: 'file', type: 'file', required: true, accept: '.csv,.xlsx,.json' }, { name: 'period', label: 'Month (YYYY-MM)' }], run: (v) => upload('payables/gst/gstr2b', v), after: gstr2bRead }), pay && act('Check all again', { run: () => post('payables/gst/reconcile'), done: 'Checked again.' }),
    can('payables.manage') && act('Settings', { fields: [{ name: 'filing_frequency', type: 'select', required: true, value: conf.filing_frequency, options: conf.frequencies.map((f) => [f.code, f.label]) }, { name: 'gsp_provider', label: 'GST service', type: 'select', value: conf.gsp_provider, options: conf.providers.map((f) => [f.code, f.label]) }], run: (v) => put('payables/gst/settings', v), submit: 'Save' })],
  big(boxesOf), !conf.gsp_connected && muted('No GST service is connected, so returns are checked only against the GSTR-2B file you upload.'), tabs(route, [
    ['invoices', 'Invoices', async () => [filters(route, [['status', 'Status', G_STATUS], ['vendor_org_id', 'Vendor', pick.vendors], ['project_id', 'Project', pick.projects], ['risk', 'Credit', [['yes', 'At risk']]]]), search((await get('payables/gst/invoices', Object.fromEntries(['status', 'vendor_org_id', 'project_id'].map((k) => [k, route.params.get(k)])))).filter((i) => !route.params.get('risk') || i.itc_at_risk_paise > 0), (i) => [i.invoice_no, i.vendor_name, i.vendor_gstin, i.hsn_sac, i.description], async (rows) => card(null, await table(rows, [['invoice_no', 'Invoice'], ['vendor_name', 'Vendor'], 'invoice_date', ['taxable_paise', 'Value'], ['tax_paise', 'Tax'], ['status_label', 'Result'], ['itc_eligible_paise', 'Credit safe'], ['itc_at_risk_paise', 'Credit at risk'], 'paid', ['on_hold', 'On hold']], {
      acts: (i) => [act('Details', { run: async () => { const { source_module: _m, subject_type: _t, subject_id: _i, reminder_key: _k, status: _s, ...all } = i; return details(all); }, after: (body) => dialog({ title: `Invoice ${i.invoice_no}`, body: h('div', null, body) }) }), remind(i.reminder_key, 'Ask vendor to file', 'The vendor and your Accounts team get a message about every unpaid invoice of this vendor that is missing in GSTR-2B. It goes only once a day.'), ...(pay && !i.paid ? [i.on_hold ? act('Release', { ask: 'Let this invoice be paid?', run: () => post('payables/gst/release', of(i)) }) : act('Hold payment', { fields: [reason()], run: (v) => post('payables/gst/hold', { ...of(i), ...v }) }), i.itc_at_risk_paise > 0 && act('Mark as reconciled', { fields: [note('What did you check?')], run: (v) => post('payables/gst/mark-reconciled', { ...of(i), ...v }) })] : [])] })), 'Invoice, vendor, GSTIN or HSN')]],
    ['vendors', 'Vendors', async () => card(null, await table(await get('payables/gst/vendors'), [['vendor_name', 'Vendor'], ['vendor_gstin', 'GSTIN'], 'gstin_status', 'invoices', ['itc_at_risk_paise', 'Credit at risk'], ['proofs_to_verify', 'Proofs to check']], { acts: (v) => [act('Months', { run: async () => v.months, after: (months) => dialog({ title: v.vendor_name, body: loadedMonths(months, pay) }) })] }))],
    ['codes', 'By HSN / SAC', async () => card(null, await table(Object.entries(codes).map(([code, v]) => ({ code: code === '-' ? null : code, ...v })), [['code', 'Code'], 'invoices', ['taxable_paise', 'Value'], ['tax_paise', 'Tax'], ['itc_eligible_paise', 'Credit safe']]))],
    ['files', 'GSTR-2B files', async () => { const f = await get('payables/gst/gstr2b'); return card(null, await table(f, Object.keys(f[0] ?? {}).filter((k) => !/(^|_)id$/.test(k) && typeof f[0][k] !== 'object'), { empty: 'No file uploaded yet.' })); }],
  ]), vendors.length === 0 && muted('No invoice to check yet.'));
}
/** What came out of the file; anything left out is named, so nobody takes it as checked. */
function gstr2bRead(r) {
  changed(`${number(r.lines)} invoices read from the file. ${number(r.matched)} of ${number(r.checked)} bills match.`);
  if (r.problems.length) dialog({ title: 'Some of the file was not read', body: h('ul', null, r.problems.slice(0, 200).map((p) => h('li', null, p))) });
}
function loadedMonths(months, pay) {
  const box = h('div');
  table(months, [['return_month', 'Month'], ['gstr1', 'GSTR-1'], ['gstr3b', 'GSTR-3B'], 'invoices', 'problems', ['Proof', (m) => (m.proof ? `${m.proof.arn} · ${human(m.proof.status)}` : '—')]], { acts: (m) => pay && m.proof?.status === 'submitted' && [act('Accept proof', { run: () => post(`payables/gst/proofs/${m.proof.id}/verify`) }), act('Reject proof', { fields: [reason()], run: (v) => post(`payables/gst/proofs/${m.proof.id}/reject`, v) })] }).then((t) => box.append(t));
  return box;
}

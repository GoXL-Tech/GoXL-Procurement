import { del, download, get, patch, post, put } from '../api.js';
import { can, has, isRole } from '../me.js';
import { pick, vendorOptions, vendors as allVendors } from '../lookups.js';
import { absent, act, badge, boxes, card, changed, details, dialog, filters, filled, go, h, link, loaded, maybe, muted, page, table, tabs, toast, track } from '../ui.js';
import { date, human, money, number, short, value } from '../format.js';
import { aiCard, back, choose, opt, reason, within } from './common.js';
import { PAL, chart } from '../charts.js';
import { VENDOR } from '../gate.js';

/* ---------- Vendors ---------- */

const V_STATUS = ['invited', 'applied', 'pending_check', 'pending_approval', 'approved', 'info_requested', 'rejected', 'suspended', 'inactive', 'blacklisted'];
const categories = () => ({ name: 'categories', label: 'Buys from them', type: 'many', options: async () => { const o = await vendorOptions(); return opt([...o.product_categories, ...o.service_categories]); } });
const codeName = async () => { const o = await vendorOptions(); return new Map([...o.product_categories, ...o.service_categories].map((c) => [c.code, c.name])); };

export async function vendors(route) {
  if (route.id) return vendor(route.id);
  const manage = can('vendors.manage');
  return page('Vendor Management', 'Your vendors, their checks and their approval.', manage && [
    act('Add a vendor', { primary: true, fields: [...VENDOR, { name: 'vendor_code' }, categories()],
      run: ({ vendor_code, categories: c, ...v }) => post('vendors/relationships/add-vendor', filled({ vendor: filled(v), vendor_code, categories: c })), after: (r) => { dialog({ title: 'Vendor added', body: muted('They get a link to claim their account and finish their profile.') }); if (r?.id) go(`#/vendors/${r.id}`); } }),
    act('Invite by GSTIN', { fields: [{ name: 'gstin', required: true }, { name: 'vendor_code' }, { name: 'payment_terms' }, categories()], run: (v) => post('vendors/relationships', filled(v)), done: 'Invited.' })],
  tabs(route, [
    ['mine', 'Our vendors', async () => {
      const q = Object.fromEntries(['status', 'kind', 'q', 'serves_state'].map((k) => [k, route.params.get(k)]));
      const [rows, sums, cats] = await Promise.all([get('vendors/relationships', q), get('vendors/relationships/summary'), codeName()]);
      return [boxes(sums, ['registered', 'approved_eligible', 'pending_check', 'pending_approval', 'applications', 'info_requested', 'suspended', 'blacklisted']),
        filters(route, [['q', 'Search', 'text'], ['status', 'Status', V_STATUS], ['kind', 'Kind', ['material_supplier', 'service_provider', 'contractor', 'both']], ['serves_state', 'Works in', async () => (await vendorOptions()).operating_states]]),
        card(null, await table(rows, [['vendor_name', 'Vendor'], 'gstin', 'city', 'state', ['vendor_kind', 'Kind'], ['Supplies', (v) => [...v.product_categories, ...v.service_categories].map((c) => cats.get(c) ?? human(c)).join(', ') || '—'],
          'status', ['performance_score', 'Score'], ['on_time_pct', 'On time'], 'orders'], { open: (v) => `#/vendors/${v.id}`, empty: 'No vendor matches.' }))];
    }],
    ['find', 'Directory', async () => {
      const rows = await get('vendors/directory', { q: route.params.get('find') });
      return [filters(route, [['find', 'Search by name', 'text']]), card('Vendors on GoXL', await table(rows, [['display_name', 'Vendor'], 'gstin', 'city', 'state', ['vendor_kind', 'Kind'], ['vendor_type', 'Type']], {
        acts: (v) => manage && [act('Invite', { ask: `Invite ${v.display_name}?`, run: () => post('vendors/relationships', { vendor_org_id: v.vendor_org_id }), done: 'Invited.' })],
      }))];
    }],
    ['papers', 'Papers running out', async () => {
      const [rows, s] = await Promise.all([get('vendors/expiring-documents'), get('vendors/alert-settings')]);
      return [card('Papers running out', await table(rows, Object.keys(rows[0] ?? {}).filter((k) => !/(^|_)id$/.test(k)), { empty: `No vendor paper expires in the next ${s.alert_days} days.` })),
        card('Who is told', await details(s, { only: ['roles', 'users'] }), manage && act('Change', { fields: [{ name: 'roles', type: 'many', value: s.roles, options: pick.roles }, { name: 'users', label: 'People', type: 'many', value: s.users, options: pick.people }], run: (v) => put('vendors/alert-settings', v), submit: 'Save' }))];
    }],
  ]));
}

/* The next steps from each state, as the back end's lifecycle has them. */
const STEPS = {
  approve: [['pending_approval'], 'Approve'], request_info: [['pending_approval'], 'Ask for more'], reject: [['pending_approval', 'info_requested'], 'Reject'],
  suspend: [['approved'], 'Suspend'], reinstate: [['suspended'], 'Reinstate'], deactivate: [['invited', 'approved', 'suspended', 'info_requested'], 'Deactivate'],
  blacklist: [['applied', 'pending_check', 'pending_approval', 'info_requested', 'approved', 'suspended', 'rejected', 'inactive'], 'Blacklist'],
};
const NEEDS_REASON = new Set(['reject', 'request_info', 'suspend', 'deactivate', 'blacklist', 'remove_blacklist', 'decline_application']);

async function vendor(id) {
  const base = `vendors/relationships/${id}`;
  const checker = can('vendors.relationship.check');
  const v = await get(base);
  const [papers, bank, bankCheck] = await Promise.all([maybe(`${base}/documents`), can('vendors.bank.view') ? maybe(`${base}/bank-accounts`) : null, checker ? maybe(`${base}/bank-accounts/check`) : null]);
  const step = (action, text, path = `${base}/${action}`) => act(text, { fields: [reason(NEEDS_REASON.has(action), NEEDS_REASON.has(action) ? 'Reason' : 'Note')], primary: /approve|mark_checked|accept/.test(action), danger: /reject|blacklist$|decline/.test(action), run: (x) => post(path, x), done: `${text}: done.` });
  const approver = can('vendors.relationship.approve');
  const manage = can('vendors.manage');
  const openFile = (path) => act('Open', { run: () => post(path), after: (r) => download(r.url) });
  const { history, tax_check: tax, ...rest } = v;
  const cats = await codeName();
  const named = { ...rest, categories: rest.categories.map((c) => cats.get(c) ?? c), product_categories: rest.product_categories.map((c) => cats.get(c) ?? c), service_categories: rest.service_categories.map((c) => cats.get(c) ?? c) };
  return page(v.vendor_name, `GSTIN ${v.gstin ?? '—'}`, [back('Vendors', '#/vendors'), badge(v.status),
    manage && v.status === 'applied' && [step('accept_application', 'Accept the application', `${base}/application/accept_application`), step('decline_application', 'Decline', `${base}/application/decline_application`)],
    checker && v.status === 'pending_check' && [step('mark_checked', 'Checked, all correct', `${base}/check/mark_checked`), step('request_info', 'Ask for more', `${base}/check/request_info`), step('reject', 'Reject', `${base}/check/reject`)],
    approver && Object.entries(STEPS).filter(([, [from]]) => from.includes(v.status)).map(([a, [, text]]) => step(a, text)),
    isRole('super_admin') && v.status === 'blacklisted' && step('remove_blacklist', 'Take off the blacklist'),
    manage && !v.claimed && act('Send the claim link again', { run: () => post(`${base}/resend-claim`), done: 'Sent.' })],
  card('Vendor', await details(named, { skip: ['status'] }), manage && act('Edit our details', { fields: [{ name: 'vendor_code', value: v.vendor_code }, { name: 'payment_terms', value: v.payment_terms }, { name: 'vendor_since', label: 'Vendor since (year)', type: 'number', value: v.vendor_since }, { ...categories(), value: v.categories }], run: (x) => patch(base, x), submit: 'Save' })),
  card('GSTIN and PAN check', tax ? [tax.simulated && muted('No tax provider is connected yet: only the number’s own format is really checked.'), await details(tax, { skip: ['simulated'] })] : muted('Not checked yet.'),
    checker && act('Check again', { run: () => post(`${base}/tax-check`), done: 'Checked.' })),
  papers && card('Papers', await table(papers, [['doc_type', 'Paper'], ['filename', 'File'], 'title', 'valid_until', ['review', 'Our decision'], 'review_reason'], {
    acts: (d) => [openFile(`${base}/documents/${d.id}/link`), checker && d.review !== 'accepted' && act('Accept', { run: () => post(`${base}/documents/${d.id}/accept`) }),
      checker && act('Reject', { danger: true, fields: [reason()], run: (x) => post(`${base}/documents/${d.id}/reject`, x) })],
  })),
  bankCheck && card('Bank accounts to check', await table(bankCheck, [['account_holder', 'Holder'], ['bank_name', 'Bank'], 'branch', 'ifsc', ['account_number_masked', 'Account'], ['is_primary', 'Main'], ['cheque_accepted', 'Cheque accepted'], ['decision', 'Our check'], 'reason'], {
    empty: 'The vendor has no active bank account.',
    acts: (b) => [b.decision !== 'verified' && act('Verify', { ask: 'Confirm that this account belongs to the vendor? A cancelled cheque must have been accepted first.', run: () => post(`${base}/bank-accounts/${b.id}/verify`) }), act('Reject', { danger: true, fields: [reason()], run: (x) => post(`${base}/bank-accounts/${b.id}/reject`, x) })],
  })),
  bank && card('Verified bank accounts', await table(bank, [['account_holder', 'Holder'], ['bank_name', 'Bank'], 'ifsc', ['account_number_masked', 'Account'], ['is_primary', 'Main']], {
    empty: 'No verified account.',
    acts: (b) => [act('Show the number', { fields: [reason(true, 'Why do you need it? This is recorded.')], run: (x) => post(`${base}/bank-accounts/${b.id}/reveal`, x), after: async (r) => dialog({ title: 'Account number', body: h('div', null, await details(r)) }) })],
  })),
  card('History', await table(history, [['created_at', 'When'], ['from_status', 'From'], ['to_status', 'To'], 'reason', ['actor_user_id', 'By']])));
}

/* ---------- RFQ ---------- */

const RFQ_STAGE = { unanswered: (r) => r.status === 'open' && !r.vendors_quoted, quoted: (r) => r.status === 'open' && r.vendors_quoted > 0 && !r.award_status, approval: (r) => r.award_status === 'pending_approval', awarded: (r) => r.award_status === 'approved' };
const inDays = (n) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);
const VIA = [['portal', 'Vendor portal'], ['email', 'E-mail'], ['both', 'Both']];
export async function rfq(route) {
  if (route.id) return oneRfq(route.id);
  const maker = can('rfq.create');
  const chosen = new Map();
  const together = h('button.btn', { type: 'button', onclick: () => oneFor([...chosen.values()]) }, 'One RFQ for the chosen');
  return page('RFQ Management', 'From an approved requisition to quotations from vendors.', null, boxes(await get('rfq/counts', { project_id: route.params.get('project_id') })), tabs(route, [
    ['list', 'RFQs', async () => [filters(route, [['project_id', 'Project', pick.projects], ['status', 'Status', ['draft', 'pending_release', 'open', 'closed', 'cancelled']], ['stage', 'Stage', [['unanswered', 'Nobody has quoted'], ['quoted', 'Has quotations'], ['approval', 'Award waiting for approval'], ['awarded', 'Awarded']]]]),
      card(null, await table((await get('rfq', { project_id: route.params.get('project_id'), status: route.params.get('status') })).filter(RFQ_STAGE[route.params.get('stage')] ?? (() => true)), ['number', 'description', ['project_id', 'Project'], ['Quantity', (r) => `${value('quantity', r.quantity)} ${r.uom}`], 'required_by', ['quotation_deadline', 'Quote by'], ['Quoted', (r) => `${r.vendors_quoted} of ${r.vendors_asked}`], ['Status', (r) => [badge(r.status), r.bulk && badge('info', 'Bulk'), r.in_negotiation && badge('pending', 'In negotiation'), r.award_status && badge(r.award_status, r.award_status === 'approved' ? 'Awarded' : 'Award waiting')]]], { open: (r) => `#/rfq/${r.id}` }))]],
    ['queue', 'Waiting for an RFQ', async () => card('Approved requisitions without an RFQ', await table(await get('rfq/queue', { project_id: route.params.get('project_id') }), [maker && ['Choose', (r) => h('input', { type: 'checkbox', 'aria-label': `Choose ${r.number}`, onchange: (e) => (e.target.checked ? chosen.set(r.id, r) : chosen.delete(r.id)) })], 'number', 'description', ['project_id', 'Project'], ['Quantity', (r) => `${value('quantity', r.quantity)} ${r.uom}`], 'required_by', 'priority', ['estimated_value_paise', 'Estimate']], {
      empty: 'Every approved requisition has its RFQ.',
      acts: (r) => maker && [act('Make an RFQ', { primary: true, title: `RFQ for ${r.description}`, fields: [
        { name: 'vendor_org_ids', label: 'Vendors to ask', type: 'many', required: true, start: (all) => all.slice(0, 5), help: 'The best five are chosen; change them as you like.', options: async () => (await get(`rfq/suggested-vendors/${r.id}`)).map((v) => [v.vendor_org_id, `${v.name} · ${v.city ?? '—'} · ${v.why}`]) },
        { name: 'quotation_deadline', label: 'Quote by', type: 'date', required: true, value: inDays(7) }, { name: 'send_via', type: 'select', required: true, value: 'portal', options: VIA }, { name: 'commercial_terms', type: 'area' }],
      run: (v) => post('rfq', { requisition_id: r.id, ...v }), after: (x) => go(`#/rfq/${x.id}`), submit: 'Save as draft' })],
    }), maker && together)],
  ]));
}
/** Several approved requisitions sent to the same vendors, who quote them on one form. */
function oneFor(rows) {
  if (rows.length < 2) { toast('Choose two or more requisitions first.'); return; }
  if (new Set(rows.map((r) => r.project_id)).size > 1) { toast('Choose requisitions of one project.', true); return; }
  dialog({ title: `One RFQ for ${rows.length} items`, ask: `${rows.map((r) => r.description).join(', ')}. Each vendor quotes them on one form, and may leave out what it does not supply.`, submit: 'Save as draft',
    fields: [{ name: 'vendor_org_ids', label: 'Vendors to ask', type: 'many', required: true, start: (all) => all.slice(0, 5), options: async () => {
      const found = new Map();
      for (const list of await Promise.all(rows.map((r) => get(`rfq/suggested-vendors/${r.id}`)))) for (const v of list) found.set(v.vendor_org_id, { ...v, times: (found.get(v.vendor_org_id)?.times ?? 0) + 1 });
      return [...found.values()].sort((a, b) => b.times - a.times).map((v) => [v.vendor_org_id, `${v.name} · ${v.city ?? '—'} · suits ${v.times} of ${rows.length}`]);
    } }, { name: 'quotation_deadline', label: 'Quote by', type: 'date', required: true, value: inDays(7) }, { name: 'send_via', type: 'select', required: true, value: 'portal', options: VIA }, { name: 'commercial_terms', type: 'area' }],
    run: (v) => post('rfq/package', { requisition_ids: rows.map((r) => r.id), ...v }), after: (made) => go(`#/rfq/${made[0].id}`) });
}
async function oneRfq(id) {
  const r = await get(`rfq/${id}`);
  const maker = can('rfq.create');
  const release = can('rfq.release');
  return page(r.number, r.description, [back('RFQs', '#/rfq'), badge(r.status),
    maker && r.status === 'draft' && act('Send for release', { primary: true, run: () => post(`rfq/${id}/submit`), done: 'Sent to be released.' }),
    release && r.status === 'pending_release' && act('Release to vendors', { primary: true, fields: [{ name: 'quotation_deadline', label: 'Quote by', type: 'date', value: r.quotation_deadline }], run: (v) => post(`rfq/${id}/release`, filled(v)), done: 'Released. The vendors can quote now.' }),
    (maker || release) && r.status === 'open' && act('Remind vendors', { run: () => post(`rfq/${id}/remind`), done: 'Those who have not quoted were reminded.' }),
    release && ['draft', 'pending_release', 'open'].includes(r.status) && act('Close', { danger: true, fields: [reason(false), r.package.length > 1 && { name: 'whole_package', label: `All ${r.package.length} items sent together`, type: 'check' }], run: (v) => post(`rfq/${id}/close`, v) }),
    has('quotations.core') && can('quotations.view', 'quotations.view_all') && ['open', 'closed'].includes(r.status) && link('Compare quotations', `#/comparison/${id}`, '.btn')],
  card('RFQ', await details(r, { skip: ['vendors', 'number', 'status', 'package', 'package_id'] })),
  r.package.length > 1 && card('Sent out together', await table(r.package, ['number', 'description', ['Quantity', (p) => `${value('quantity', p.quantity)} ${p.uom}`], 'status'], { open: (p) => `#/rfq/${p.id}` }), null, 'the same vendors, one quotation form'),
  card('Vendors asked', await table(r.vendors, [['vendor_org_id', 'Vendor'], 'invited_at', ['reminded_at', 'Reminded'], ['Quotation', (v) => (r.status === 'draft' || r.status === 'pending_release' ? '—' : v.quoted ? badge('ok', 'Received') : badge('pending', 'Not yet'))]]),
    maker && r.status === 'draft' && act('Change vendors', { fields: [{ name: 'vendor_org_ids', label: 'Vendors', type: 'many', required: true, value: r.vendors.map((v) => v.vendor_org_id), options: pick.vendors }], run: (v) => put(`rfq/${id}/vendors`, v), submit: 'Save' })));
}

/* ---------- Quotation comparison ---------- */

export async function comparison(route) {
  if (!route.id) {
    const rows = within(await get('quotations/rfqs'), route);
    return page('AI Quotation Comparison', 'Pick an RFQ to rank its quotations by landed rate.', null, card(null, await table(rows, ['number', 'description', ['project_id', 'Project'], ['quotation_deadline', 'Quote by'], ['quotes', 'Quotations', 'num'], ['Sent', (r) => (r.package_id ? `with ${rows.filter((o) => o.package_id === r.package_id).length - 1} more` : 'alone')], 'status'], { open: (r) => `#/comparison/${r.id}`, empty: 'No RFQ has been released yet.' })));
  }
  const c = await get(`quotations/rfqs/${route.id}/comparison`);
  c.quotes.sort((x, y) => (x.rank ?? 999) - (y.rank ?? 999));   // the lowest first; unranked last

  const live = c.award && !['rejected', 'cancelled', 'withdrawn'].includes(c.award.status);
  const name = new Map((await allVendors()).map((v) => [v.vendor_org_id, v.vendor_name]));
  const award = (q) => act('Award', { primary: q.rank === 1, title: `Award to ${name.get(q.vendor_org_id) ?? 'this vendor'}`, ask: 'The award goes for approval. The purchase order is made once it is approved.',
    fields: [q.exceptions.breaks.length > 0 && { name: 'exception_reason', label: 'Why buy it all the same?', type: 'area', required: true, help: `${q.exceptions.breaks.join('. ')}. The approvers see this and your reason.` },
      { name: 'reason', label: q.rank === 1 ? 'Reason' : 'Why not the lowest?', type: 'area', required: q.rank !== 1 && c.non_l1_reason_required },
      c.counts.quotes < c.minimum_quotations && { name: 'below_min_quotes_reason', label: `Why with fewer than ${c.minimum_quotations} quotations?`, type: 'area', required: true }],
    run: (v) => post(`quotations/rfqs/${route.id}/award`, { quotation_id: q.id, ...filled(v) }), done: 'Sent for approval.' });
  return page(`Comparison · ${c.rfq.number}`, `${c.rfq.description} · ${number(c.rfq.quantity)} ${c.rfq.uom}`, [back('RFQs', '#/comparison'), badge(c.rfq.status),
    c.quotes.length > 0 && act('Excel', { run: async () => download(`quotations/rfqs/${route.id}/comparison.xlsx`), after: () => {} }),
    c.rfq.bulk === false && has('bulk_orders.core') && can('bulk_orders.create') && c.quotes.length > 0 && link('Make it a bulk order', `#/bulk?from=${route.id}`, '.btn'),
    has('negotiation.core') && can('negotiation.view') && link('Negotiate', `#/negotiation/start/${route.id}`, '.btn')],
  boxes([
    ['Lowest landed rate', money(c.counts.lowest_landed_rate_paise), { icon: 'shield', tone: 'em', note: c.quotes[0] ? name.get(c.quotes[0].vendor_org_id) : 'no quotation yet' }],
    ['Quotations', String(c.counts.quotes), { icon: 'file', tone: c.counts.quotes < c.minimum_quotations ? 'amb' : undefined, note: `at least ${c.minimum_quotations} needed` }],
    ['Lowest to highest', c.counts.spread_over_l1_bp === null ? '—' : value('spread_bp', c.counts.spread_over_l1_bp), { icon: 'scale', note: 'gap between them' }],
    ['Saving against tender', short(c.counts.saving_against_tender_paise), { icon: 'trend', tone: (c.counts.saving_against_tender_paise ?? 0) < 0 ? 'red' : 'em', note: 'if the lowest is taken' }]]),
  c.rfq.package_id && packageCard(route.id, name),
  c.quotes.length > 0 && aiCard('AI advice', `quotations/rfqs/${route.id}/comparison/advice`, 'Claude can say in simple words what to weigh besides the price. It sees the vendors only as L1, L2, L3, and it never chooses.'),
  card('Comparative statement', await table(c.quotes, [['Rank', (q) => (q.rank ? h(`span.rank${q.rank === 1 ? '.first' : ''}`, null, `L${q.rank}`) : '—')], ['vendor_org_id', 'Vendor'], ['basic_rate_paise', 'Basic rate'], ['freight_paise', 'Freight'], ['other_charges_paise', 'Other charges'], ['landed_rate_paise', 'Landed rate'], ['Against', (q) => against(q, c)], ['gst_bp', 'GST'], ['total_paise', 'Total with GST'], ['Valid', (q) => (q.expired ? h('small.warn', null, 'Expired') : `${q.validity_days} days`)], ['delivery_days', 'Delivery (days)'], ['credit_days', 'Credit (days)'], ['advance_bp', 'Advance'], ['technical_compliance', 'Technical'], ['make_brand', 'Make'], ['negotiated', 'Negotiated'], ['above_reference', 'Above'], ['Our rules', (q) => [...q.exceptions.breaks.map((b) => h('small.warn', null, b)), ...q.exceptions.notes.map((n) => h('small', null, n))]], 'remarks'], {
    empty: 'No vendor has quoted yet.', acts: (q) => can('quotations.award') && !live && c.rfq.status === 'open' && [!q.expired && award(q), act('Ask the vendor', { title: `Ask ${name.get(q.vendor_org_id) ?? 'the vendor'}`, ask: 'They are told at once, and answer in their portal. Their quotation does not change.', submit: 'Send', fields: [{ name: 'question', type: 'area', required: true }], run: (v) => post(`quotations/rfqs/${route.id}/questions`, { quotation_id: q.id, ...v }), done: 'Sent to the vendor.' })] }), null, 'ranked by landed rate'),
  c.questions.length > 0 && card('Questions to vendors', await table(c.questions, [['vendor_org_id', 'Vendor'], 'question', ['asked_by', 'Asked by'], ['asked_at', 'When'], ['Answer', (q) => q.answer ?? badge('pending', 'Waiting')], ['answered_at', 'Answered']])),
  c.quotes.length > 0 && h('div.grid2', null,
    card('Landed rate', chart({ money: true, format: money, labels: c.quotes.map((q) => `${q.rank ? `L${q.rank} ` : ''}${name.get(q.vendor_org_id) ?? ''}`), sets: [{ name: 'Landed rate', color: PAL.em, values: c.quotes.map((q) => q.landed_rate_paise) }, ...LEVELS.filter(([k]) => c.references[k]).map(([k, n, color]) => ({ name: n, color, level: true, values: c.quotes.map(() => c.references[k]) }))], legend: true })),
    card('Rates to compare with', [await details(c.references), loaded(() => whoApproves(c))])),
  c.award && card('Award', await details({ ...c.award, approval_request_id: undefined, vendor_org_id: c.quotes.find((q) => q.id === c.award.quotation_id)?.vendor_org_id }), can('workflow.view_all', 'purchase_orders.view', 'purchase_orders.view_all') && c.award.approval_id && link('Open the approval', `#/approvals/${c.award.approval_request_id}`)),
  absent(c.not_available));
}

const LEVELS = [['tender_rate_paise', 'Tender', PAL.red], ['capex_rate_paise', 'CAPEX', PAL.amb], ['market_rate_paise', 'Market', PAL.vio]];
/** How far a quote is from the lowest and from the rates the company knows. */
const against = (q, c) => [q.rank > 1 && ['L1', c.counts.lowest_landed_rate_paise], ...LEVELS.map(([k, n]) => [n, c.references[k]])].filter((r) => r && r[1]).map(([n, rate]) => { const pct = ((q.landed_rate_paise - rate) / rate) * 100; return h(`small${pct > 0 && n !== 'L1' ? '.warn' : ''}`, null, `${n} ${pct > 0 ? '+' : ''}${pct.toFixed(1)}%`); });
/** The approvers an award of the lowest quote would go to. */
async function whoApproves(c) {
  const first = c.quotes.find((q) => q.rank === 1);
  if (!first || c.award) return null;
  const rule = (await get('approvals/rules', { project_id: c.rfq.project_id })).find((r) => r.ladder === 'order');
  const band = rule?.bands.find((b) => b.up_to_paise === null || first.landed_value_paise <= b.up_to_paise);
  return band && muted(`An award of ${money(first.landed_value_paise)} goes to: ${band.steps.map(human).join(', then ')}.`);
}
/** Items sent out together: every vendor's rate for each, one choice per item, one award for all. */
const packageCard = (id, name) => loaded(async () => {
  const p = await get(`quotations/rfqs/${id}/package`);
  if (p.items.length < 2) return null;
  const may = can('quotations.award');
  const live = (i) => i.award && !['rejected', 'cancelled', 'withdrawn'].includes(i.award.status);
  const quote = (i, v) => i.quotes.find((q) => q.vendor_org_id === v && q.status === 'submitted');
  const open = (i) => may && !live(i) && i.rfq.status === 'open';
  const picks = new Map(p.items.filter(open).map((i) => [i.rfq.id, i.quotes.find((q) => q.rank === 1 && !q.expired)]).filter(([, q]) => q));
  const total = h('strong');
  const say = () => { total.textContent = `${picks.size} of ${p.items.length} items chosen, ${money([...picks.values()].reduce((s, q) => s + q.landed_value_paise, 0))} before GST`; };
  const radios = new Map();
  const choice = (i, v) => {
    const q = quote(i, v);
    if (!q) return '—';
    const rate = [money(q.landed_rate_paise), q.rank === 1 && h('span.rank.first', null, 'L1')];
    if (!open(i) || q.expired) return h('span.pick', null, rate, live(i) && i.award.quotation_id === q.id && badge(i.award.status));
    const radio = h('input', { type: 'radio', name: `p${i.rfq.id}`, checked: picks.get(i.rfq.id) === q, 'aria-label': `${i.rfq.description} from ${name.get(v) ?? 'this vendor'}`, onchange: () => { picks.set(i.rfq.id, q); say(); } });
    radios.set(`${i.rfq.id}${v}`, radio);
    return h('label.pick', null, radio, rate);
  };
  const all = (v) => { for (const i of p.items) { const radio = radios.get(`${i.rfq.id}${v}`); if (radio) { radio.checked = true; picks.set(i.rfq.id, quote(i, v)); } } say(); };
  const award = () => {
    const chosen = p.items.filter((i) => picks.has(i.rfq.id)).map((i) => ({ i, q: picks.get(i.rfq.id) }));
    if (!chosen.length) { toast('Choose a quotation first.'); return; }
    const broken = chosen.filter(({ q }) => q.exceptions.breaks.length);
    const higher = chosen.filter(({ q }) => q.rank !== 1);
    const few = chosen.filter(({ i }) => i.counts.quotes < i.minimum_quotations);
    dialog({ title: `Award ${chosen.length} items`, ask: 'They go for approval as one request. Once it is approved, each item gets its own order.', submit: 'Award', done: 'Sent for approval.', fields: [
      broken.length > 0 && { name: 'exception_reason', label: 'Why buy it all the same?', type: 'area', required: true, help: broken.map(({ i, q }) => `${i.rfq.description}: ${q.exceptions.breaks.join('. ')}`).join('. ') },
      { name: 'reason', label: higher.length ? `Why not the lowest for ${higher.map(({ i }) => i.rfq.description).join(', ')}?` : 'Reason', type: 'area', required: higher.some(({ i }) => i.non_l1_reason_required) },
      few.length > 0 && { name: 'below_min_quotes_reason', label: `Why with fewer than ${few[0].i.minimum_quotations} quotations?`, type: 'area', required: true, help: few.map(({ i }) => i.rfq.description).join(', ') }],
    run: (v) => post('quotations/package/award', { picks: Object.fromEntries(chosen.map(({ i, q }) => [i.rfq.id, q.id])), ...filled(v) }) });
  };
  say();
  const some = p.items.some((i) => open(i) && i.quotes.length);
  return card('Items sent out together', [
    await table(p.items, [['Item', (i) => h('a', { href: `#/comparison/${i.rfq.id}` }, i.rfq.description)], ['Quantity', (i) => `${number(i.rfq.quantity)} ${i.rfq.uom}`],
      ...p.vendors.map((v) => [name.get(v.vendor_org_id) ?? 'Vendor', (i) => choice(i, v.vendor_org_id)])], { empty: 'No item.' }),
    await table(p.vendors, [['vendor_org_id', 'Vendor'], ['Items quoted', (v) => `${v.items} of ${p.items.length}`], ['lowest', 'Lowest on', 'num'], ['landed_value_paise', 'All it quoted']], { empty: 'No vendor has quoted yet.', acts: (v) => some && [h('button.btn', { type: 'button', onclick: () => all(v.vendor_org_id) }, 'Choose for all')] }),
    some && h('div.formActs', null, total, h('button.btn.primary', { type: 'button', onclick: award }, 'Award the chosen items'))], null, `landed rates; ${money(p.lowest_value_paise)} if each item goes to its lowest`);
});

/* ---------- Market rates ---------- */

const change = (v) => (v === null || v === undefined ? '—' : `${v > 0 ? '+' : ''}${v}%`);
/** One index line's past and expected figures, by month or by year; in rupees once a rate is picked. */
async function forecastOf(route, code, rate) {
  const by = route.params.get('by') === 'year' ? 'year' : 'month';
  const history = Number(route.params.get('history') ?? 24);
  const months = Number(route.params.get('months') ?? 12);
  const f = await get(`market-rates/materials/${encodeURIComponent(code)}/forecast`, { by, history: by === 'month' ? history : null, months: by === 'month' ? months : null, rate_paise: rate });
  const of = (row, key) => (rate ? row[`${key}_paise`] : row[key]);
  const show = (v) => (v === null || v === undefined ? '—' : rate ? money(v) : number(v));
  const format = rate ? money : undefined;
  const controls = h('form.filters', { onsubmit: (e) => e.preventDefault() }, choose(route, 'by', 'Compare', [['month', 'Month by month'], ['year', 'Year by year (5 years)']], by),
    by === 'month' && [choose(route, 'history', 'Look back', [[12, '1 year'], [24, '2 years'], [36, '3 years'], [60, '5 years']], history), choose(route, 'months', 'Look ahead', [[3, '3 months'], [6, '6 months'], [12, '12 months']], months)]);
  const ai = aiCard('What this means', `market-rates/materials/${encodeURIComponent(code)}/forecast/explain?by=${by}`, 'Claude can explain this forecast in simple words. The figures themselves come from the formula, never from AI.');
  if (by === 'month') {
    const last = f.expected.at(-1);
    const all = [...f.points, ...f.expected];
    const gap = Array(f.points.length - 1).fill(null);
    const ahead = (key) => [...gap, of(f.points.at(-1), 'value'), ...f.expected.map((r) => of(r, key))];
    return [controls, boxes([['Latest', show(rate ?? f.latest.value), { icon: 'receipt', note: f.latest.label }], [`Expected in ${last.label}`, show(of(last, 'value')), { icon: 'trend', tone: 'em', note: `${change(last.change_from_latest_pct)} from now` }],
      ['Usual range', `${show(of(last, 'low'))} – ${show(of(last, 'high'))}`, { icon: 'shield', note: `for ${last.label}` }], ['Usual miss', last.typical_miss_pct === null ? '—' : `± ${last.typical_miss_pct}%`, { icon: 'clock', tone: 'amb', note: 'in past checks, this far ahead' }]]),
    card(f.material.name, chart({ kind: 'line', tall: true, format, legend: true, labels: all.map((r) => r.label), sets: [
      { name: 'Government figure', color: PAL.navy2, fill: false, values: [...f.points.map((r) => of(r, 'value')), ...f.expected.map(() => null)] }, { name: 'Expected', color: PAL.em, dash: true, fill: false, values: ahead('value') },
      { name: 'High', band: 'high', values: ahead('high') }, { name: 'Low', band: 'low', values: ahead('low') }] }), null, rate ? 'your rate, moved with the index' : f.source.measure), ai,
    card('Month by month', [await table(f.expected, [['Month', (r) => r.label], ['Expected', (r) => show(of(r, 'value'))], ['Low', (r) => show(of(r, 'low'))], ['High', (r) => show(of(r, 'high'))], ['From now', (r) => change(r.change_from_latest_pct)], ['Against the same month last year', (r) => change(r.change_12_months_pct)]]), muted(`How it is worked out: ${f.method}. It is a formula, not AI.`)])];
  }
  const e = f.expected;
  const k = f.comparison;
  return [controls, boxes([[`Expected in ${e.year}`, show(of(e, 'value')), { icon: 'trend', tone: 'em', note: `${change(e.change_from_last_year_pct)} on the year before` }], ['Usual range', `${show(of(e, 'low'))} – ${show(of(e, 'high'))}`, { icon: 'shield', note: `for ${e.year}` }],
    ['Average yearly change', change(k.average_yearly_change_pct), { icon: 'bar', note: `${k.years_up} years up, ${k.years_down} down` }], ['Usual miss', e.typical_miss_pct === null ? '—' : `± ${e.typical_miss_pct}%`, { icon: 'clock', tone: 'amb', note: 'in past checks' }]]),
  card(f.material.name, chart({ tall: true, format, labels: [...f.years.map((y) => `${y.year}${y.complete ? '' : ` (${y.months} months)`}`), `${e.year} expected`], sets: [
    { name: 'Average of the year', color: PAL.navy2, stack: 'a', values: [...f.years.map((y) => of(y, 'average')), null] }, { name: 'Expected', color: PAL.em, stack: 'a', values: [...f.years.map(() => null), of(e, 'value')] }] }), null, rate ? 'your rate, moved with the index' : f.source.measure), ai,
  h('div.grid2', null,
    card('Year by year', await table(f.years, [['Year', (y) => `${y.year}${y.complete ? '' : ` (${y.months} months)`}`], ['Average', (y) => show(of(y, 'average'))], ['Low', (y) => show(of(y, 'low'))], ['High', (y) => show(of(y, 'high'))], ['Change', (y) => change(y.change_pct)]])),
    card('How right was it before?', [await table(f.past_forecasts, [['Year', (y) => String(y.year)], ['Expected', (y) => number(y.expected)], ['Really was', (y) => number(y.actual)], ['Miss', (y) => change(y.miss_pct)]], { empty: 'Not enough years to check.' }), muted(`How it is worked out: ${f.method}. It is a formula, not AI.`)]))];
}
/** The known rates of one material side by side; a source with no rate is left out. */
const rateChart = (all) => { const s = all.filter((x) => x.rate_paise !== null); return s.length > 0 && chart({ kind: 'across', money: true, format: money, labels: s.map((x) => x.label), sets: [{ name: 'Rate', color: s.map((x) => (x.key === 'vendor_quoted' ? PAL.em : PAL.navy2)), values: s.map((x) => x.rate_paise) }], legend: false }); };
export async function market(route) {
  const manage = can('market_rates.manage');
  return page('Market Rate Intelligence', 'The government’s monthly wholesale prices, and what to expect next.', null, tabs(route, [
    ['index', 'Prices & forecast', async () => {
      const [m, ours] = await Promise.all([get('market-rates'), get('market-rates/benchmarks').catch(() => ({ rows: [] }))]);
      if (!m.materials.length) return h('p.notice', null, 'The government’s price file has not been loaded yet, so there is nothing to show.');
      const code = route.id ?? route.params.get('code') ?? m.materials[0].code;
      const mine = ours.rows.filter((r) => r.external_benchmark?.commodity_code === code);
      const picked = mine.find((r) => r.item_id === route.params.get('in'));
      const groups = m.groups.filter((g) => m.materials.some((x) => x.group === g));
      const pickOne = h('select', { onchange: (e) => { location.hash = `#/market?code=${encodeURIComponent(e.target.value)}&by=${route.params.get('by') ?? 'month'}`; } }, groups.map((g) => h('optgroup', { label: g }, m.materials.filter((x) => x.group === g).map((x) => h('option', { value: x.code, selected: x.code === code }, x.name)))));
      return [h('form.filters', { onsubmit: (e) => e.preventDefault() }, h('label', null, 'Material', pickOne),
        choose(route, 'in', 'Show as', [['', 'Government index'], ...mine.map((r) => [r.item_id, `₹ for ${r.item_code} (${money(r.benchmark_rate_paise)})`])], picked?.item_id)),
      await forecastOf(route, code, picked?.benchmark_rate_paise ?? null),
      card('All materials', [await table(m.materials, ['name', 'group', ['Index', (r) => number(r.value)], ['In 1 month', (r) => change(r.change_month_pct)], ['In 12 months', (r) => change(r.change_12_months_pct)], ['Lowest in 12 months', (r) => number(r.low_12_months)], ['Highest in 12 months', (r) => number(r.high_12_months)]], { open: (r) => `#/market?code=${encodeURIComponent(r.code)}` }),
        muted(`${m.source.name}. ${m.source.publisher}. Latest month: ${date(m.source.latest_month)}. ${m.source.note}`)])];
    }],
    ['compare', 'Our rates', async () => {
      const b = await get('market-rates/benchmarks');
      const rows = within(b.rows, route);
      return [boxes([['Materials compared', String(rows.length)], ['Above the market', String(rows.filter((r) => r.vs_market === 'above_market').length)]]), card(null, await table(rows, [['item_code', 'Code'], 'description', ['project_code', 'Project'], ['internal_standard_rate_paise', 'Our standard'], ['last_purchase_rate_paise', 'Last bought at'], 'last_purchase_on', ['vendor_quoted_rate_paise', 'Latest quote'], ['vs_market_bp', 'Against market'], ['vs_market', 'Result'], ['movement_12m_bp', 'Index in 12 months']],
        { acts: (r) => [act('All rates', { run: () => get(`market-rates/benchmarks/${r.project_line_id}`), after: async (x) => dialog({ title: `${r.description}: one ${r.uom}, every rate we know`, wide: true, body: h('div', null, rateChart(x.sources), await table(x.sources.filter((s) => s.rate_paise !== null), [['label', 'Source'], ['rate_paise', 'Rate']], { empty: 'No rate is known yet.' }), absent(x.not_available)) }) })] })), absent(b.not_available)];
    }],
    ['links', 'Links to the index', async () => { const links = await get('market-rates/links'); return card('Which index line stands for which material', await table(links, Object.keys(links[0] ?? { item_code: 1 }).filter((k) => !/(^|_)id$/.test(k)), { empty: 'No material is linked yet.', acts: (r) => manage && [act('Remove', { ask: 'Remove this link?', danger: true, run: () => del(`market-rates/links/${r.item_id}`) })] }),
      manage && act('Link a material', { fields: [{ name: 'item_id', label: 'Material', type: 'select', required: true, options: pick.materials, wide: true }, { name: 'commodity_code', label: 'Index line', type: 'select', required: true, options: async () => (await get('market-rates')).materials.map((m) => [m.code, m.name]) }, { name: 'base_month', type: 'date' }, { name: 'base_rate_paise', label: 'Rate in that month (₹)', type: 'money' }], run: ({ item_id, ...v }) => put(`market-rates/links/${item_id}`, filled(v)) })); }],
  ]));
}

/* ---------- Negotiation ---------- */

export async function negotiation(route) {
  if (route.id === 'start') return startNegotiation(route.part);
  if (route.id) return oneNegotiation(route.id);
  const [d, s] = await Promise.all([get('negotiations', { status: route.params.get('status'), project_id: route.params.get('project_id') }), get('negotiations/settings')]);
  const ready = can('negotiation.propose') && can('rfq.view', 'rfq.view_all') ? (await get('rfq', { status: 'open', project_id: route.params.get('project_id') })).filter((r) => !r.in_negotiation) : [];
  return page('Negotiation & Auction', 'Rounds of better prices from the shortlisted vendors.', [
    ready.length > 0 && act('Start one', { primary: true, fields: [{ name: 'rfq', label: 'RFQ', type: 'select', required: true, options: ready.map((r) => [r.id, `${r.number} · ${r.description}`]) }], run: async (v) => v.rfq, after: (id) => go(`#/negotiation/start/${id}`), submit: 'Continue' }),
    can('negotiation.settings') && act('Auction rules', { fields: [{ name: 'min_drop_bp', label: 'Smallest drop (%)', type: 'pct', required: true, value: s.min_drop_bp }, { name: 'extend_minutes', label: 'Extend by (minutes)', type: 'number', required: true, value: s.extend_minutes }, { name: 'extend_window_minutes', label: 'When a bid comes this late (minutes)', type: 'number', required: true, value: s.extend_window_minutes }, { name: 'vendor_sees', label: 'In an auction, a vendor sees', type: 'select', required: true, value: s.vendor_sees, options: [['rank', 'Only its own rank'], ['rank_and_lowest', 'Its own rank and the lowest rate (not whose)'], ['nothing', 'Nothing but its own rates']] }, { name: 'max_rounds', label: 'Most rounds in one negotiation (0 = no limit)', type: 'number', required: true, value: s.max_rounds }, { name: 'simple_skips_approvals', label: 'On the Simple rules, skip the two shortlist approvals', type: 'check', value: s.simple_skips_approvals }, { name: 'target_visible_to', label: 'Who sees the internal target', type: 'select', required: true, value: s.target_visible_to, options: [['propose_or_run', 'People who propose or run negotiations'], ['run_only', 'Only people who run negotiations'], ['all_viewers', 'Everyone who can see negotiations']] }, { name: 'confirm_drop_bp', label: 'Ask the vendor to confirm a drop bigger than (%, 0 = never ask)', type: 'pct', required: true, value: s.confirm_drop_bp }, { name: 'tie_rule', label: 'At the same rate', type: 'select', required: true, value: s.tie_rule, options: [['first_reached', 'The vendor that reached it first ranks higher'], ['shared', 'Both share the rank']] }], run: (v) => put('negotiations/settings', v), submit: 'Save' })],
  boxes(d.counts), filters(route, [['status', 'Status', ['shortlist_pending', 'open', 'finalised', 'cancelled']]]),
  card(null, await table(d.negotiations, [['rfq_number', 'RFQ'], 'description', 'vendors', 'rounds', ['round_open', 'Round open'], ['Final vendor', (n) => n.final?.vendor_name ?? '—'], ['Saved', (n) => money(n.final?.saving_paise)], 'status'], { open: (n) => `#/negotiation/${n.id}` })));
}
async function startNegotiation(rfqId) {
  const s = await get(`negotiations/rfqs/${rfqId}/suggestion`);
  return page(`Negotiate · ${s.rfq.number}`, s.rfq.description, [back('Negotiations', '#/negotiation'), s.can_start && can('negotiation.propose') && act('Propose the shortlist', { primary: true, fields: [{ name: 'vendor_org_ids', label: 'Vendors', type: 'many', required: true, value: s.quotes.filter((q) => q.suggested).map((q) => q.vendor_org_id), options: s.quotes.map((q) => [q.vendor_org_id, `L${q.rank} · ${q.vendor_name}`]) }], run: (v) => post('negotiations', { rfq_id: rfqId, ...v }), after: (n) => go(`#/negotiation/${n.id}`), submit: 'Propose' })],
  s.blocked_reason && h('p.notice', null, `This cannot start: ${s.blocked_reason}.`, ' ', s.negotiation_id && link('Open it', `#/negotiation/${s.negotiation_id}`)),
  card('Quotations', await table(s.quotes, ['rank', ['vendor_name', 'Vendor'], ['basic_rate_paise', 'Basic rate'], ['landed_rate_paise', 'Landed rate'], ['above_l1_bp', 'Above L1'], ['technical_compliance', 'Technical'], 'suggested'])));
}
/** The open round counts down, and the page reads itself again every 15 seconds, but never while a form is open. */
let ticking = null;
function countdown(round) {
  const clock = h('b.clock', { role: 'timer' });
  const here = location.hash;
  const end = new Date(round.deadline_at).getTime();
  let n = 0;
  clearInterval(ticking);
  const tick = () => {
    if (location.hash !== here) { clearInterval(ticking); return; }
    const left = Math.max(0, Math.round((end - Date.now()) / 1000));
    clock.textContent = [Math.floor(left / 3600), Math.floor(left / 60) % 60, left % 60].map((x) => String(x).padStart(2, '0')).join(':');
    n += 1;
    if ((n % 15 === 0 || left === 0) && !document.querySelector('dialog[open]')) { clearInterval(ticking); changed(); }
  };
  ticking = setInterval(tick, 1000);
  tick();
  return h('p.notice', null, `Round ${round.round_no} (${round.kind === 'auction' ? 'reverse auction' : 'sealed bids'}) closes in `, clock, `. ${round.bids} bids so far. This page updates itself.`);
}
const LADDER = (n) => {
  const pending = n.status === 'shortlist_pending';
  const live = n.rounds.some((r) => r.open);
  const ran = n.rounds.length > 0;
  const ok = n.approvals;
  const at = (done, now) => (done ? 'done' : now ? 'now' : 'todo');
  return track([['Shortlist', 'done', `${n.shortlist.length} vendors`], ['Technical check', at(ok.technical_at || ok.skipped || !pending, true), ok.skipped ? 'not needed' : null], ['Commercial check', at(ok.commercial_at || ok.skipped || !pending, Boolean(ok.technical_at)), ok.skipped ? 'not needed' : null],
    ['Round opened', at(ran, n.status === 'open')], ['Bids', at(ran && !live, live), ran ? `${n.rounds.reduce((s, r) => s + r.bids, 0)} received` : null], ['Final rate', at(n.final, ran && !live && n.status === 'open')], ['Award', at(n.award?.status === 'approved', n.final), n.award?.status === 'pending_approval' ? 'waiting for approval' : null], ['Order', at(false, n.award?.status === 'approved')]]);
};
function fallOf(n, refs) {
  const names = ['First offer', ...n.rounds.map((r) => `Round ${r.round_no}`)];
  const sets = n.shortlist.map((v) => { let last = v.first_landed_rate_paise; return { name: v.vendor_name, fill: false, values: [last, ...v.rounds.map((r) => (last = r.bid?.landed_rate_paise ?? last))] }; });
  return chart({ kind: 'line', money: true, format: money, labels: names, legend: true, sets: [...sets, ...LEVELS.filter(([k]) => refs?.[k]).map(([k, name, color]) => ({ name, color, dash: true, fill: false, values: names.map(() => refs[k]) }))] });
}
async function oneNegotiation(id) {
  const n = await get(`negotiations/${id}`);
  const beside = has('quotations.core') && can('quotations.view', 'quotations.view_all') ? await maybe(`quotations/rfqs/${n.rfq_id}/comparison`) : null;
  n.award = beside?.award;
  const live = n.rounds.find((r) => r.open);
  const chosen = () => n.shortlist.map((v) => [v.vendor_org_id, `L${v.rank ?? '–'} · ${v.vendor_name} · ${money(v.current_landed_rate_paise)}`]);
  const best = n.shortlist.find((v) => v.rank === 1);
  return page(`Negotiation · ${n.rfq_number}`, `${n.description} · ${number(n.quantity)} ${n.uom}`, [back('Negotiations', '#/negotiation'), badge(n.status),
    n.can.approve_technical && act('Approve (technical)', { primary: true, run: () => post(`negotiations/${id}/approve-technical`) }), n.can.approve_commercial && act('Approve (commercial)', { primary: true, run: () => post(`negotiations/${id}/approve-commercial`) }),
    n.can.start_round && act('Start a round', { primary: true, fields: [{ name: 'kind', type: 'select', required: true, value: 'sealed', options: [['sealed', 'Sealed bids'], ['auction', 'Reverse auction']] }, { name: 'deadline_hours', label: 'Open for (hours)', type: 'select', required: true, value: '24', options: ['1', '24', '48', '72'] }, { name: 'vendor_org_ids', label: 'Vendors', type: 'many', required: true, value: n.shortlist.map((v) => v.vendor_org_id), options: chosen }, { name: 'target_note', label: 'Internal target (vendors never see this)', type: 'area' }], run: (v) => post(`negotiations/${id}/rounds`, { ...v, deadline_hours: Number(v.deadline_hours) }) }),
    n.can.close_round && act('Close the round', { ask: 'Close it now? No more bids are taken.', run: () => post(`negotiations/${id}/rounds/close`) }),
    n.can.finalise && act('Finalise', { primary: true, fields: [{ name: 'vendor_org_id', label: 'Vendor', type: 'select', required: true, value: best?.vendor_org_id, options: chosen }, { name: 'basic_rate_paise', label: 'Agreed basic rate (₹), if lower than the bid', type: 'money' }, { name: 'remarks', type: 'area' }], run: (v) => post(`negotiations/${id}/finalise`, filled(v)), done: 'Finalised.' }),
    ['shortlist_pending', 'open'].includes(n.status) && can('negotiation.run') && act('Cancel', { danger: true, fields: [reason()], run: (v) => post(`negotiations/${id}/cancel`, v) }),
    has('quotations.core') && link('Comparison', `#/comparison/${n.rfq_id}`, '.btn')],
  n.status !== 'cancelled' && LADDER(n), live && countdown(live),
  n.final && card('Result', await details(n.final)),
  n.rounds.length > 0 && card('How the rates came down', fallOf(n, beside?.references), null, 'landed rate of each vendor, round by round'),
  card('Shortlist', await table(n.shortlist, ['rank', ['vendor_name', 'Vendor'], ['Approved now', (v) => (v.vendor_status === 'approved' ? 'Yes' : 'No — cannot be invited or chosen')], ['first_landed_rate_paise', 'First landed rate'], ...n.rounds.map((r, i) => [`Round ${r.round_no}`, (v) => (v.rounds[i]?.bid ? money(v.rounds[i].bid.landed_rate_paise) : v.rounds[i]?.invited ? 'No bid' : '—')]), ['current_landed_rate_paise', 'Landed rate now'], ['reduction_bp', 'Reduced by']])),
  card('Rounds', await table(n.rounds, [['round_no', 'Round'], 'kind', 'started_at', ['deadline_at', 'Until'], 'bids', ['open', 'Open'], ['target_note', 'Internal target']], { empty: 'No round yet.' })),
  card('Shortlist approval', await details(n.approvals)));
}

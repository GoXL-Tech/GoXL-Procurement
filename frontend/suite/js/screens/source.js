import { del, download, get, patch, post, put } from '../api.js';
import { can, has, isRole } from '../me.js';
import { pick, vendorOptions, vendors as allVendors } from '../lookups.js';
import { absent, act, badge, bars, boxes, card, details, dialog, filters, filled, go, h, link, maybe, muted, page, table, tabs } from '../ui.js';
import { date, human, label, money, number, value } from '../format.js';
import { back, opt, reason } from './common.js';
import { VENDOR } from '../gate.js';

/* ---------- Vendors ---------- */

const V_STATUS = ['invited', 'applied', 'pending_check', 'pending_approval', 'approved', 'info_requested', 'rejected', 'suspended', 'inactive', 'blacklisted'];
const categories = () => ({ name: 'categories', label: 'Buys from them', type: 'many', options: async () => { const o = await vendorOptions(); return opt([...o.product_categories, ...o.service_categories]); } });
const codeName = async () => { const o = await vendorOptions(); return new Map([...o.product_categories, ...o.service_categories].map((c) => [c.code, c.name])); };

export async function vendors(route) {
  if (route.id) return vendor(route.id);
  const manage = can('vendors.manage');
  return page('Vendors', 'Your vendors, their checks and their approval.', manage && [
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

const VIA = [['portal', 'Vendor portal'], ['email', 'E-mail'], ['both', 'Both']];
export async function rfq(route) {
  if (route.id) return oneRfq(route.id);
  const maker = can('rfq.create');
  return page('RFQ Management', 'From an approved requisition to quotations from vendors.', null, boxes(await get('rfq/counts')), tabs(route, [
    ['list', 'RFQs', async () => [filters(route, [['project_id', 'Project', pick.projects], ['status', 'Status', ['draft', 'pending_release', 'open', 'closed', 'cancelled']]]),
      card(null, await table(await get('rfq', { project_id: route.params.get('project_id'), status: route.params.get('status') }), ['number', 'description', ['project_id', 'Project'], ['Quantity', (r) => `${value('quantity', r.quantity)} ${r.uom}`], 'required_by', ['quotation_deadline', 'Quote by'], ['in_negotiation', 'In negotiation'], 'status'], { open: (r) => `#/rfq/${r.id}` }))]],
    ['queue', 'Waiting for an RFQ', async () => card('Approved requisitions without an RFQ', await table(await get('rfq/queue'), ['number', 'description', ['project_id', 'Project'], ['Quantity', (r) => `${value('quantity', r.quantity)} ${r.uom}`], 'required_by', 'priority', ['estimated_value_paise', 'Estimate']], {
      empty: 'Every approved requisition has its RFQ.',
      acts: (r) => maker && [act('Make an RFQ', { primary: true, title: `RFQ for ${r.description}`, fields: [
        { name: 'vendor_org_ids', label: 'Vendors to ask', type: 'many', required: true, options: async () => (await get(`rfq/suggested-vendors/${r.id}`)).map((v) => [v.vendor_org_id, `${v.name} · ${v.city ?? '—'} · ${v.why}`]) },
        { name: 'quotation_deadline', label: 'Quote by', type: 'date', required: true }, { name: 'send_via', type: 'select', required: true, value: 'portal', options: VIA }, { name: 'commercial_terms', type: 'area' }],
      run: (v) => post('rfq', { requisition_id: r.id, ...v }), after: (x) => go(`#/rfq/${x.id}`), submit: 'Save as draft' })],
    }))],
  ]));
}
async function oneRfq(id) {
  const r = await get(`rfq/${id}`);
  const maker = can('rfq.create');
  const release = can('rfq.release');
  return page(r.number, r.description, [back('RFQs', '#/rfq'), badge(r.status),
    maker && r.status === 'draft' && act('Send for release', { primary: true, run: () => post(`rfq/${id}/submit`), done: 'Sent to be released.' }),
    release && r.status === 'pending_release' && act('Release to vendors', { primary: true, fields: [{ name: 'quotation_deadline', label: 'Quote by', type: 'date', value: r.quotation_deadline }], run: (v) => post(`rfq/${id}/release`, filled(v)), done: 'Released. The vendors can quote now.' }),
    (maker || release) && r.status === 'open' && act('Remind vendors', { run: () => post(`rfq/${id}/remind`), done: 'Reminder shown in their portals.' }),
    release && ['draft', 'pending_release', 'open'].includes(r.status) && act('Close', { danger: true, fields: [reason(false)], run: (v) => post(`rfq/${id}/close`, v) }),
    has('quotations.core') && can('quotations.view', 'quotations.view_all') && ['open', 'closed'].includes(r.status) && link('Compare quotations', `#/comparison/${id}`, '.btn')],
  card('RFQ', await details(r, { skip: ['vendors', 'number', 'status'] })),
  card('Vendors asked', await table(r.vendors, [['vendor_org_id', 'Vendor'], 'invited_at', ['reminded_at', 'Reminded']]),
    maker && r.status === 'draft' && act('Change vendors', { fields: [{ name: 'vendor_org_ids', label: 'Vendors', type: 'many', required: true, value: r.vendors.map((v) => v.vendor_org_id), options: pick.vendors }], run: (v) => put(`rfq/${id}/vendors`, v), submit: 'Save' })));
}

/* ---------- Quotation comparison ---------- */

export async function comparison(route) {
  if (!route.id) {
    const rows = (await get('rfq')).filter((r) => ['open', 'closed'].includes(r.status));
    return page('Quotation Comparison', 'Pick an RFQ to rank its quotations by landed rate.', null, card(null, await table(rows, ['number', 'description', ['project_id', 'Project'], ['quotation_deadline', 'Quote by'], 'status'], { open: (r) => `#/comparison/${r.id}`, empty: 'No RFQ has been released yet.' })));
  }
  const c = await get(`quotations/rfqs/${route.id}/comparison`);
  c.quotes.sort((x, y) => (x.rank ?? 999) - (y.rank ?? 999));   // the lowest first; unranked last

  const live = c.award && !['rejected', 'cancelled', 'withdrawn'].includes(c.award.status);
  const name = new Map((await allVendors()).map((v) => [v.vendor_org_id, v.vendor_name]));
  const award = (q) => act('Award', { primary: q.rank === 1, title: `Award to ${name.get(q.vendor_org_id) ?? 'this vendor'}`, ask: 'The award goes for approval. The purchase order is made once it is approved.',
    fields: [{ name: 'reason', label: q.rank === 1 ? 'Reason' : 'Why not the lowest?', type: 'area', required: q.rank !== 1 && c.non_l1_reason_required },
      c.counts.quotes < c.minimum_quotations && { name: 'below_min_quotes_reason', label: `Why with fewer than ${c.minimum_quotations} quotations?`, type: 'area', required: true }],
    run: (v) => post(`quotations/rfqs/${route.id}/award`, { quotation_id: q.id, ...filled(v) }), done: 'Sent for approval.' });
  return page(`Comparison · ${c.rfq.number}`, `${c.rfq.description} · ${number(c.rfq.quantity)} ${c.rfq.uom}`, [back('RFQs', '#/comparison'), badge(c.rfq.status),
    has('negotiation.core') && can('negotiation.view') && link('Negotiate', `#/negotiation/start/${route.id}`, '.btn')],
  boxes(c.counts),
  card('Quotations', [await table(c.quotes, [['rank', 'Rank'], ['vendor_org_id', 'Vendor'], ['basic_rate_paise', 'Basic rate'], ['freight_paise', 'Freight'], ['other_charges_paise', 'Other charges'], ['landed_rate_paise', 'Landed rate'], ['gst_bp', 'GST'], ['total_paise', 'Total with GST'], ['delivery_days', 'Delivery (days)'], ['credit_days', 'Credit (days)'], ['advance_bp', 'Advance'], ['technical_compliance', 'Technical'], ['make_brand', 'Make'], ['negotiated', 'Negotiated'], ['above_reference', 'Above'], 'remarks'], {
    empty: 'No vendor has quoted yet.', acts: (q) => can('quotations.award') && !live && c.rfq.status === 'open' && !q.expired && [award(q)] }),
  c.quotes.length > 0 && h('div.sub', null, h('h3', null, 'Landed rate'), bars(c.quotes.map((q) => ({ name: `${q.rank ? `L${q.rank} ` : ''}${name.get(q.vendor_org_id) ?? ''}`, value: q.landed_rate_paise, text: money(q.landed_rate_paise) }))))]),
  card('Rates to compare with', await details(c.references)),
  c.award && card('Award', await details({ ...c.award, vendor_org_id: c.quotes.find((q) => q.id === c.award.quotation_id)?.vendor_org_id }), can('workflow.view_all', 'purchase_orders.view', 'purchase_orders.view_all') && c.award.approval_id && link('Open the approval', `#/approvals/${c.award.approval_id}`)),
  absent(c.not_available));
}

/* ---------- Market rates ---------- */

export async function market(route) {
  if (route.id) {
    const m = await get(`market-rates/materials/${encodeURIComponent(route.id)}`, { year: route.params.get('year') });
    return page(m.material.name, m.source.name, back('Market rates', '#/market'), filters(route, [['year', 'Year', m.years.map((y) => [String(y), String(y)])]]), boxes(Object.entries(m.summary).map(([k, v]) => [label(k), value(k, v)])),
      card('Index by month', bars(m.points.map((p) => ({ name: p.label + (p.provisional ? ' (provisional)' : ''), value: p.value, text: String(p.value) })))),
      m.forecast?.points.length > 0 && card('Next months', [muted(m.forecast.method), bars(m.forecast.points.map((p) => ({ name: p.label, value: p.value, text: String(p.value) })))]));
  }
  const manage = can('market_rates.manage');
  return page('Market Rates', 'The government’s wholesale index, beside what you pay.', null, tabs(route, [
    ['index', 'Index', async () => {
      const m = await get('market-rates', { group: route.params.get('group') });
      return [filters(route, [['group', 'Group', m.groups.map((g) => [g, g])]]), card(m.source.name, [muted(`${m.source.publisher}. ${m.source.note}`), m.source.latest_month ? muted(`Latest month: ${date(m.source.latest_month)}.`) : h('p.notice', null, 'GoXL has not loaded an index file yet, so there is nothing to show.'),
        await table(m.materials, Object.keys(m.materials[0] ?? { name: 1 }).filter((k) => typeof m.materials[0]?.[k] !== 'object'), { open: (r) => `#/market/${encodeURIComponent(r.code)}`, empty: 'No figures.' })])];
    }],
    ['compare', 'Our rates', async () => {
      const b = await get('market-rates/benchmarks');
      return [boxes([['Materials compared', String(b.rows.length)], ['Above the market', String(b.above_market)]]), card(null, await table(b.rows, [['item_code', 'Code'], 'description', ['project_code', 'Project'], ['internal_standard_rate_paise', 'Our standard'], ['last_purchase_rate_paise', 'Last bought at'], 'last_purchase_on', ['vendor_quoted_rate_paise', 'Latest quote'], ['vs_market_bp', 'Against market'], ['vs_market', 'Result'], ['movement_12m_bp', 'Index in 12 months']],
        { acts: (r) => [act('Why', { run: () => get(`market-rates/benchmarks/${r.project_line_id}`), after: async (x) => dialog({ title: r.description, body: h('div', null, await details(x)) }) })] })), absent(b.not_available)];
    }],
    ['links', 'Links to the index', async () => { const links = await get('market-rates/links'); return card('Which index line stands for which material', await table(links, Object.keys(links[0] ?? { item_code: 1 }).filter((k) => !/(^|_)id$/.test(k)), { empty: 'No material is linked yet.', acts: (r) => manage && [act('Remove', { ask: 'Remove this link?', danger: true, run: () => del(`market-rates/links/${r.item_id}`) })] }),
      manage && act('Link a material', { fields: [{ name: 'item_id', label: 'Material', type: 'select', required: true, options: pick.materials, wide: true }, { name: 'commodity_code', label: 'Index line', type: 'select', required: true, options: async () => (await get('market-rates')).materials.map((m) => [m.code, m.name]) }, { name: 'base_month', type: 'date' }, { name: 'base_rate_paise', label: 'Rate in that month (₹)', type: 'money' }], run: ({ item_id, ...v }) => put(`market-rates/links/${item_id}`, filled(v)) })); }],
  ]));
}

/* ---------- Negotiation ---------- */

export async function negotiation(route) {
  if (route.id === 'start') return startNegotiation(route.part);
  if (route.id) return oneNegotiation(route.id);
  const [d, s] = await Promise.all([get('negotiations', { status: route.params.get('status') }), get('negotiations/settings')]);
  const ready = can('negotiation.propose') && can('rfq.view', 'rfq.view_all') ? (await get('rfq', { status: 'open' })).filter((r) => !r.in_negotiation) : [];
  return page('Negotiation', 'Rounds of better prices from the shortlisted vendors.', [
    ready.length > 0 && act('Start one', { primary: true, fields: [{ name: 'rfq', label: 'RFQ', type: 'select', required: true, options: ready.map((r) => [r.id, `${r.number} · ${r.description}`]) }], run: async (v) => v.rfq, after: (id) => go(`#/negotiation/start/${id}`), submit: 'Continue' }),
    can('negotiation.settings') && act('Auction rules', { fields: [{ name: 'min_drop_bp', label: 'Smallest drop (%)', type: 'pct', required: true, value: s.min_drop_bp }, { name: 'extend_minutes', label: 'Extend by (minutes)', type: 'number', required: true, value: s.extend_minutes }, { name: 'extend_window_minutes', label: 'When a bid comes this late (minutes)', type: 'number', required: true, value: s.extend_window_minutes }], run: (v) => put('negotiations/settings', v), submit: 'Save' })],
  boxes(d.counts), filters(route, [['status', 'Status', ['shortlist_pending', 'open', 'finalised', 'cancelled']]]),
  card(null, await table(d.negotiations, [['rfq_number', 'RFQ'], 'description', 'vendors', 'rounds', ['round_open', 'Round open'], ['Final vendor', (n) => n.final?.vendor_name ?? '—'], ['Saved', (n) => money(n.final?.saving_paise)], 'status'], { open: (n) => `#/negotiation/${n.id}` })));
}
async function startNegotiation(rfqId) {
  const s = await get(`negotiations/rfqs/${rfqId}/suggestion`);
  return page(`Negotiate · ${s.rfq.number}`, s.rfq.description, [back('Negotiations', '#/negotiation'), s.can_start && can('negotiation.propose') && act('Propose the shortlist', { primary: true, fields: [{ name: 'vendor_org_ids', label: 'Vendors', type: 'many', required: true, value: s.quotes.filter((q) => q.suggested).map((q) => q.vendor_org_id), options: s.quotes.map((q) => [q.vendor_org_id, `L${q.rank} · ${q.vendor_name}`]) }], run: (v) => post('negotiations', { rfq_id: rfqId, ...v }), after: (n) => go(`#/negotiation/${n.id}`), submit: 'Propose' })],
  s.blocked_reason && h('p.notice', null, `This cannot start: ${s.blocked_reason}.`, ' ', s.negotiation_id && link('Open it', `#/negotiation/${s.negotiation_id}`)),
  card('Quotations', await table(s.quotes, ['rank', ['vendor_name', 'Vendor'], ['basic_rate_paise', 'Basic rate'], ['landed_rate_paise', 'Landed rate'], ['above_l1_bp', 'Above L1'], ['technical_compliance', 'Technical'], 'suggested'])));
}
async function oneNegotiation(id) {
  const n = await get(`negotiations/${id}`);
  const chosen = () => n.shortlist.map((v) => [v.vendor_org_id, `L${v.rank ?? '–'} · ${v.vendor_name} · ${money(v.current_landed_rate_paise)}`]);
  const best = n.shortlist.find((v) => v.rank === 1);
  return page(`Negotiation · ${n.rfq_number}`, `${n.description} · ${number(n.quantity)} ${n.uom}`, [back('Negotiations', '#/negotiation'), badge(n.status),
    n.can.approve_technical && act('Approve (technical)', { primary: true, run: () => post(`negotiations/${id}/approve-technical`) }), n.can.approve_commercial && act('Approve (commercial)', { primary: true, run: () => post(`negotiations/${id}/approve-commercial`) }),
    n.can.start_round && act('Start a round', { primary: true, fields: [{ name: 'kind', type: 'select', required: true, value: 'sealed', options: [['sealed', 'Sealed bids'], ['auction', 'Reverse auction']] }, { name: 'deadline_hours', label: 'Open for (hours)', type: 'select', required: true, value: '24', options: ['1', '24', '48', '72'] }, { name: 'vendor_org_ids', label: 'Vendors', type: 'many', required: true, value: n.shortlist.map((v) => v.vendor_org_id), options: chosen }, { name: 'target_note', label: 'What to aim for (vendors see this)', type: 'area' }], run: (v) => post(`negotiations/${id}/rounds`, { ...v, deadline_hours: Number(v.deadline_hours) }) }),
    n.can.close_round && act('Close the round', { ask: 'Close it now? No more bids are taken.', run: () => post(`negotiations/${id}/rounds/close`) }),
    n.can.finalise && act('Finalise', { primary: true, fields: [{ name: 'vendor_org_id', label: 'Vendor', type: 'select', required: true, value: best?.vendor_org_id, options: chosen }, { name: 'basic_rate_paise', label: 'Agreed basic rate (₹), if lower than the bid', type: 'money' }, { name: 'remarks', type: 'area' }], run: (v) => post(`negotiations/${id}/finalise`, filled(v)), done: 'Finalised.' }),
    ['shortlist_pending', 'open'].includes(n.status) && can('negotiation.run') && act('Cancel', { danger: true, fields: [reason()], run: (v) => post(`negotiations/${id}/cancel`, v) }),
    has('quotations.core') && link('Comparison', `#/comparison/${n.rfq_id}`, '.btn')],
  n.final && card('Result', await details(n.final)),
  card('Shortlist', await table(n.shortlist, ['rank', ['vendor_name', 'Vendor'], ['first_landed_rate_paise', 'First landed rate'], ...n.rounds.map((r, i) => [`Round ${r.round_no}`, (v) => (v.rounds[i]?.bid ? money(v.rounds[i].bid.landed_rate_paise) : v.rounds[i]?.invited ? 'No bid' : '—')]), ['current_landed_rate_paise', 'Landed rate now'], ['reduction_bp', 'Reduced by']])),
  card('Rounds', await table(n.rounds, [['round_no', 'Round'], 'kind', 'started_at', ['deadline_at', 'Until'], 'bids', ['open', 'Open'], ['target_note', 'Note']], { empty: 'No round yet.' })),
  card('Shortlist approval', await details(n.approvals)));
}

import { del, download, get, post, save, upload } from '../api.js';
import { can, codes, me } from '../me.js';
import { pick } from '../lookups.js';
import { PAL, chart } from '../charts.js';
import { icon } from '../icons.js';
import { absent, act, anyTable, bars, boxes, card, dialog, filled, filters, h, importer, link, load, loaded, muted, page, table, tabs } from '../ui.js';
import { date, human, isId, label, money, number, short } from '../format.js';
import { demo } from '../gate.js';
import { aiCard, reason } from './common.js';
import { firstWords, graphs } from './dashboard.js';

/* ---------- Reports ---------- */

const many = (n, what) => `${number(n)} ${what}${Number(n) === 1 ? '' : 's'}`;
const NO_VIEW = () => muted('Not available to you. The reason is listed below.');
const STAGE = { submitted: 'Submitted', rfq_issued: 'RFQ Issued', quotes_received: 'Quotes Received', negotiation: 'Negotiation', pending_approval: 'Pending Approval', po_issued: 'PO Issued', delivered: 'Delivered' };
const TARGET = 15.5;                                   // days, requisition to order: the demonstration's own goal
const lakh = (paise) => paise / 1e7;
const LAKH = { bare: true, format: (v) => short(v * 1e7) };

/** One chart of the final design, or why this person does not see it. */
const picture = (title, note, rows, draw) => card(title, !rows ? NO_VIEW() : rows.length ? draw(rows) : muted('Nothing to draw yet.'), null, note);

async function analytics(route) {
  const project_id = route.params.get('project_id');
  const a = await get('reporting/analytics', { project_id });
  const k = a.kpis;
  const missing = Object.entries(a.not_available ?? {}).map(([id, why]) => ({ id, reason: why }));
  const goal = demo.logins.length > 0 ? `target ${TARGET}` : many(k.cycle_orders_counted ?? 0, 'order');
  return [boxes([
    ['Total procurement value', short(k.total_procurement_value_paise), { icon: 'trend', tone: 'em', note: 'committed (legacy + live)' }],
    ['Savings vs tender', short(k.savings_total_paise), { icon: 'shield', tone: 'em', up: true, note: k.savings_bp_of_value === null ? 'on orders with a tender rate' : `${(k.savings_bp_of_value / 100).toFixed(1)}% of spend` }],
    ['Avg cycle time', k.avg_cycle_days === null ? '—' : many(k.avg_cycle_days, 'day'), { icon: 'clock', tone: 'amb', note: `requisition → PO (${goal})` }],
    ['Vendor on-time delivery', k.vendor_on_time_pct === null ? '—' : `${Math.round(k.vendor_on_time_pct)}%`, { icon: 'truck', note: 'active vendor base' }]]),
  h('div.grid2', null,
    picture('Savings by project', '₹ lakh', a.savings_by_project, (rows) => chart({ ...LAKH, legend: true, labels: rows.map((x) => x.project), sets: [
      { name: 'Legacy POs', color: PAL.navy2, stack: 'a', values: rows.map((x) => lakh(x.legacy_paise)) }, { name: 'Live POs', color: PAL.em, stack: 'a', values: rows.map((x) => lakh(x.live_paise)) }] })),
    picture('Requisition → PO funnel', null, a.funnel, (rows) => chart({ kind: 'across', bare: true, labels: rows.map((f) => STAGE[f.stage] ?? human(f.stage)), sets: [{ name: 'Requisitions', color: PAL.navy2, values: rows.map((f) => f.requisitions) }] })),
    picture('Committed value by category', '₹ lakh', a.committed_by_category, (rows) => chart({ ...LAKH, labels: rows.map((c) => firstWords(c.category)), sets: [{ name: 'Committed', color: PAL.em, values: rows.map((c) => lakh(c.value_paise)) }] })),
    picture('Vendor score distribution', 'approved vendors', a.vendor_score_distribution, (rows) => chart({ kind: 'ring', cutout: '58%', labels: rows.map((b) => b.band.replace('-', '–')), sets: [{ color: [PAL.red, PAL.amb, PAL.navy2, PAL.em], values: rows.map((b) => b.vendors) }] }))),
  loaded(() => moreCharts(project_id)), absent(missing)];
}

/** What this system can also draw, below the charts of the final design. */
async function moreCharts(project_id) {
  const m = await get('reporting/analytics/more', { project_id });
  const all = [
    ...graphs(['prices', 'cycle', 'vendor'], m),
    m.purchases_by_year && card('Purchases by year', chart({ money: true, labels: m.purchases_by_year.map((y) => String(y.year)), sets: [{ name: 'Bought', color: PAL.navy2, values: m.purchases_by_year.map((y) => y.value_paise) }] }), null, 'past purchases and orders'),
    m.past_by_category && card('Every purchase on record by category', chart({ kind: 'across', bare: true, format: (v) => short(v * 1e9), labels: m.past_by_category.map((c) => firstWords(c.category)), sets: [{ name: 'Bought', color: PAL.em2, values: m.past_by_category.map((c) => c.value_paise / 1e9) }] }), null, '₹ Cr, past purchases and orders'),
  ].filter(Boolean);
  return all.length > 0 && [h('h2.more', null, 'More from this system'), h('div.grid2', null, all)];
}

const moment = (text) => new Date(text).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }).replace(',', '');

/** All eleven reports: read one here, or take it as a file. */
function reportCards(all, project_id) {
  const csv = (r) => download(`reporting/reports/${r.id}/export.csv`, { project_id });
  const open = async (r) => {
    const d = await get(`reporting/reports/${r.id}`, { project_id });
    const body = d.available
      ? [h('p.muted', null, `Generated ${moment(d.generated_at)} · ${many(d.rows.length, 'row')} · scope: ${d.scope}`), await table(d.rows, d.columns.map((c) => [c.key, c.label]), { empty: 'No row in this report now.' }), absent(Object.entries(d.not_shown ?? {}).map(([id, why]) => ({ id, reason: why })))]
      : h('p.notice', null, d.reason ?? 'This report is not available.');
    dialog({ title: d.title, wide: true, body: h('div', null, body), also: d.available && h('button.btn.em', { type: 'button', onclick: () => csv(r) }, 'Export CSV / Excel') });
  };
  return [h('div.choices', null, all.map((r) => {
    const preview = act('Preview', { run: () => open(r), after: () => {} });
    preview.prepend(icon('eye'));
    preview.setAttribute('aria-label', `Preview: ${r.title}`);
    return card(null, [h('div', null, h('b', null, r.title), muted(r.description)), preview,
      h('button.btn.em', { type: 'button', disabled: !r.available, title: r.reason, 'aria-label': `Export: ${r.title}`, onclick: () => csv(r) }, icon('dl'), 'Export')]);
  })), h('p.notice.sim.row', null, icon('alert'), 'Each report comes as a CSV file, which opens in Excel.')];
}

/** The audit trail: newest first, narrowed by words and by role. */
async function auditLog() {
  const { roles } = await get('history/filters');
  const sought = h('input', { type: 'search', placeholder: 'Search action, reference, user…', 'aria-label': 'Search the audit log' });
  const role = h('select', { 'aria-label': 'Role' }, h('option', { value: '' }, 'All roles'), roles.map((r) => h('option', { value: r.code }, r.name)));
  const said = h('span.muted', { 'aria-live': 'polite' });
  const list = h('div');
  const draw = async (before) => {
    const asked = `${sought.value}|${role.value}`;
    const d = await get('history/events', { q: sought.value.trim(), role: role.value, before_id: before, limit: 60 });
    if (asked !== `${sought.value}|${role.value}`) return;    // typed on meanwhile
    said.textContent = `${many(d.total, 'event')} · append-only`;
    const rows = await table(d.events, [
      ['Timestamp', (e) => moment(e.occurred_at)],
      ['User', (e) => h('span', null, h('b', null, e.who.outside_company ? 'Vendor' : e.who.name), h('small', null, e.who.outside_company ? 'outside the company' : e.who.role))],
      ['Action', (e) => e.action_label], ['Reference', (e) => h('b', null, e.reference ?? '—')], ['Detail', (e) => e.detail ?? '—']], { empty: 'Nothing matches.' });
    const more = d.next_before_id && h('button.btn', { type: 'button', onclick: async () => { more.remove(); await draw(d.next_before_id); } }, 'Show older events');
    if (before) list.append(rows, more || ''); else list.replaceChildren(rows, more || '');
  };
  let soon;
  sought.addEventListener('input', () => { clearTimeout(soon); soon = setTimeout(draw, 300); });
  role.addEventListener('change', () => draw());
  await draw();
  return h('div.log', null, card(null, [h('form.filters', { onsubmit: (e) => e.preventDefault() }, sought, role, said), list]));
}

export function reports(route) {
  const every = can('reporting.reports.view') && get('reporting/reports');
  const log = can('history.view');
  return page('Analytics & Reports', `Management analytics, eleven downloadable reports${log ? ' and the full audit trail' : ''}.`, null, tabs(route, [
    every && ['analytics', 'Management analytics', () => analytics(route)],
    every && ['reports', 'Reports', async () => reportCards(await every, route.params.get('project_id')), every.then((all) => all.length)],
    log && ['audit', 'Audit log', auditLog, get('history/events', { limit: 1 }).then((d) => d.total)],
  ]));
}

/* ---------- Past data & forecast ---------- */

const change = (v) => (v === null || v === undefined ? '—' : `${v > 0 ? '+' : ''}${v}%`);
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export function history(route) {
  const imports = can('reporting.import');
  return page('Past Data & Forecast', 'What was bought before, and what the next year may need.', imports && [
    h('button.btn', { type: 'button', onclick: () => get('reporting/history/template').then((t) => save('goxl-past-purchases.csv', t)) }, 'Sheet template'),
    importer('Import past purchases', { send: (v, confirm) => upload('reporting/history/import', { ...v, confirm }) })],
  tabs(route, [
    ['analysis', 'Analysis', async () => {
      const a = await get('reporting/history/analysis', { year: route.params.get('year'), category: route.params.get('category'), project: codes.get(route.params.get('project_id')) ?? null });
      const side = a.side_chart;
      return [filters(route, [['year', 'Year', a.years.map((y) => [String(y), String(y)])], ['category', 'Category', a.categories.map((c) => [c, c])], ['project', 'Project', pick.projects]]),
        boxes([
          ['Total purchase value', short(a.kpis.total_value_paise), { icon: 'wallet', note: many(a.kpis.purchase_lines, 'purchase line') }],
          ['Quantity bought', a.kpis.qty === null ? '—' : `${number(a.kpis.qty)} ${a.kpis.uom}`, { icon: 'box', note: a.kpis.qty === null ? 'choose a category' : 'in this selection' }],
          ['Average price', money(a.kpis.avg_rate_paise), { icon: 'trend', tone: 'em', note: a.kpis.avg_rate_paise === null ? 'choose a category' : `${money(a.kpis.min_rate_paise)} to ${money(a.kpis.max_rate_paise)}` }],
          ['Value on the year before', change(a.kpis.value_vs_previous_year_pct), { icon: 'up', note: a.kpis.value_vs_previous_year_pct === null ? 'choose a year' : `price ${change(a.kpis.avg_rate_vs_previous_year_pct)}` }]]),
        h('div.grid2', null, card('Month by month', chart({ kind: 'line', money: true, labels: MONTHS, sets: a.years.map((y, n) => ({ name: String(y), color: [PAL.grey, PAL.navy2, PAL.em, PAL.amb][n % 4], fill: false, values: a.monthly_value_by_year[y] ?? [] })) }), null, 'value bought, each year'),
          card(side.points.some((p) => p.category) ? 'By category' : 'Average price', side.points.length ? bars(side.points.map((p) => { const figure = Object.keys(p).find((k) => /_paise$/.test(k)); return { name: String(p.category ?? p.month ?? p.label ?? p.vendor ?? ''), value: p[figure] ?? 0, text: money(p[figure]) }; })) : muted('Nothing to draw.'))),
        card('By category', await table(a.by_category, ['category', ['qty', 'Quantity'], 'uom', ['avg_rate_paise', 'Average rate'], ['min_rate_paise', 'Lowest'], ['max_rate_paise', 'Highest'], ['amount_paise', 'Value'], ['share_pct', 'Share'], ['value_yoy_pct', 'Value against last year'], ['top_vendor', 'Main vendor']]))];
    }],
    ['forecast', 'Forecast', async () => {
      const f = await get('reporting/forecast', { category: route.params.get('category') });
      return [filters(route, [['category', 'Category', f.by_category.map((c) => [c.category, c.category])]]), boxes([
          ['Next 12 months', short(f.kpis.forecast_12m_paise), { icon: 'trend', tone: 'em', note: 'expected purchase value' }], ['Last 12 months', short(f.kpis.last_12m_paise), { icon: 'receipt', note: 'really bought' }],
          ['Change', change(f.kpis.change_pct), { icon: 'up', note: 'expected against last 12 months' }],
          f.kpis.forecast_qty === null ? ['Categories', String(f.kpis.categories), { icon: 'box', note: 'in the forecast' }] : ['Expected quantity', `${number(f.kpis.forecast_qty)} ${f.kpis.uom}`, { icon: 'box', note: `average price ${money(f.kpis.forecast_avg_price_paise)}` }]]),
        card('Monthly purchase value', [chart({ tall: true, money: true, labels: [...f.history, ...f.months].map((m) => m.label), sets: [
          { name: 'Bought', color: PAL.navy2, stack: 'a', values: [...f.history.map((m) => m.amount_paise), ...f.months.map(() => null)] }, { name: 'Expected', color: PAL.em, stack: 'a', values: [...f.history.map(() => null), ...f.months.map((m) => m.amount_paise)] }] }), muted(`How it is worked out: ${f.model}. It is a calculation, not AI.`)]),
        aiCard('What this means', `reporting/forecast/explain${route.params.get('category') ? `?category=${encodeURIComponent(route.params.get('category'))}` : ''}`, 'Claude can explain this forecast in simple words. The figures themselves come from the formula, never from AI.'),
        card('By category', await table(f.by_category, ['category', 'uom', ['Last 12 months', (c) => number(c.last12_qty)], ['Forecast', (c) => number(c.forecast_qty)], ['forecast_avg_price_paise', 'Price'], ['forecast_amount_paise', 'Value'], ['live_boq_balance', 'Left in BOQ'], 'plan_check']))];
    }],
    ['files', 'Imported files', async () => { const rows = await get('reporting/history/imports'); return card('Imported files', await anyTable(rows, undefined, { acts: (b) => imports && !b.removed_at && [act('Remove', { danger: true, fields: [reason()], run: (v) => post(`reporting/history/imports/${b.id}/remove`, v) })] })); }],
    ['lines', 'Imported lines', async () => card('Latest 200 lines', await anyTable(await get('reporting/history/lines', { limit: 200, project: codes.get(route.params.get('project_id')) ?? null })))],
  ]));
}

/* ---------- Notification Center: the screen already connected, shown here ---------- */

export async function notifications() {
  document.getElementById('main').className = 'frame';
  await get('auth/session');   // so that an ended session is noticed here, not inside
  return h('iframe', { src: '/notification-center/index.html', title: 'Notification Center' });
}

/* ---------- Procurement Assistant ---------- */

async function answerOf(a, byAi) {
  return h('div.found', null, byAi && h('p.muted', null, h('b', null, a.question.text)), !byAi && Object.keys(a.figures ?? {}).length > 0 && h('p', null, Object.entries(a.figures).filter(([, v]) => v !== null && typeof v !== 'object').map(([k, v], i) => [i > 0 && ' · ', `${label(k)}: `, h('b', null, /_paise$/.test(k) ? money(v) : String(v))])), a.rows?.length > 0 && await table(a.rows, a.columns.map((c) => [c.key, c.label])),
    a.total_rows > (a.rows?.length ?? 0) && muted(`Showing ${a.rows.length} of ${a.total_rows}.`), SCREEN[a.question.id] && link('Open the screen', `#/${SCREEN[a.question.id]}`), !byAi && a.notes?.map((n) => muted(n)), !byAi && absent(a.not_available));
}
/** The screen that holds the records behind each answer. */
const SCREEN = { pending_procurement: 'requisitions', urgent: 'requisitions', over_capex: 'comparison', lowest_landed: 'comparison', no_quotations: 'rfq', late_deliveries: 'orders', unacknowledged_orders: 'orders', savings: 'reports', market_rates: 'market', approvals: 'approvals', committed: 'budget', bulk_orders: 'bulk', bills: 'payables', invoices: 'orders', actual_spend: 'reports', gst: 'gst', stock: 'inventory', expected_deliveries: 'receiving', service_orders: 'services', negotiations: 'negotiation', to_procure: 'planner', forecast: 'history', vendor_performance: 'vendors', past_purchases: 'history', assets: 'inventory', due_this_week: 'payables', hsn_codes: 'gst', project_summary: 'budget' };
async function reply(r, ask, tasks) {
  const byAi = r.label === 'ai';
  const found = [r.answer, ...(r.more_answers ?? [])].filter(Boolean);
  return h('div.as-row', null, h('div.as-av', null, icon('spark')), h('div.msg', null, h('p', null, r.message),
    r.candidates?.length > 0 && h('div.chips', null, r.candidates.map((c) => h('button.btn', { type: 'button', onclick: () => ask({ question_id: c.id }, c.text) }, c.text))),
    await Promise.all(found.map((a) => answerOf(a, byAi))),
    r.actions?.length > 0 && h('div.chips', null, r.actions.map(tasks)),
    h('small', null, byAi ? `Written by AI from the figures shown${r.answer ? ` (${date(r.answer.as_of)})` : ''}. Check it before you use it.` : r.answer ? `Read from the records at ${date(r.answer.as_of)}. No AI is used in this answer.` : null)));
}
/** The back end describes each task's inputs; this turns them into a form. */
function inputsOf(action) {
  const { properties, required = [] } = action.inputs;
  const choose = { project_id: pick.projects, item_id: pick.materials, vendor_org_id: pick.vendors, vendor_org_ids: pick.vendors, department_id: () => pick.departments(),
    requisition_id: async () => (await get('rfq/queue')).map((r) => [r.id, `${r.number} · ${r.description}`]), rfq_id: async () => (await get('rfq')).map((r) => [r.id, `${r.number} · ${r.description}`]) };
  return Object.entries(properties).map(([name, p]) => {
    const kinds = [p, ...(p.anyOf ?? [])];
    const f = { name, required: required.includes(name), value: action.filled?.[name] ?? p.default };
    if (choose[name]) return { ...f, type: kinds.some((k) => k.type === 'array') ? 'many' : 'select', options: choose[name] };
    if (p.enum) return { ...f, type: 'select', options: p.enum };
    if (kinds.some((k) => k.format === 'date')) return { ...f, type: 'date' };
    if (/quantity|qty/.test(name)) return { ...f, type: 'qty' };
    if (/_paise$/.test(name)) return { ...f, type: 'money', label: `${label(name)} (₹)` };
    return { ...f, type: /reason|remarks|justification|message|terms/.test(name) ? 'area' : kinds.some((k) => k.type === 'integer') ? 'number' : 'text' };
  });
}
export async function assistant(route) {
  const q = await get('assistant/questions');
  const free = q.free_text.available;
  let conversation = null;
  const hero = () => h('div.as-hero', null, h('div.as-orb', null, icon('spark')), h('h2', null, `Hello ${me.access.full_name.split(' ')[0]}, how can I help?`), muted(free ? 'Ask in your own words, in any language. I read your company’s records, only what you may see.' : 'Pick a question. I read your company’s records, only what you may see.'),
    h('div.chips', null, q.questions.slice(0, 6).map((x) => h('button.btn', { type: 'button', onclick: () => ask({ question_id: x.id }, x.text) }, x.text))));
  const log = h('div.as-log', { 'aria-live': 'polite' }, hero());
  const say = (...nodes) => { log.querySelector('.as-hero')?.remove(); log.append(...nodes); nodes.at(-1).scrollIntoView({ block: 'nearest' }); };
  const mine = (text) => h('div.as-row.u', null, h('div.msg', null, text));
  const project = h('select', { 'aria-label': 'Only for one project' }, h('option', { value: '' }, 'All projects'));
  pick.projects().then((all) => { project.append(...all.map(([v, t]) => new Option(t, v))); project.value = route.params.get('project_id') ?? ''; }, () => {});
  const task = (a) => act(a.text, { ask: a.effect, fields: inputsOf(a), submit: 'Show me', run: (v) => post(`assistant/actions/${a.id}/prepare`, filled(v)), after: (p) => say(proposal(p)) });
  let busy = false;
  async function ask(what, text) {
    if (busy) return;
    busy = true;
    const wait = h('div.as-row', null, h('div.as-av', null, icon('spark')), h('div.msg', null, muted('Reading the records…')));
    say(mine(text), wait);
    try {
      const r = await post('assistant/ask', filled({ ...what, project_id: project.value || null, conversation_id: conversation }));
      conversation = r.message.conversation_id;
      const said = await reply(r.reply, ask, task);
      wait.replaceWith(said);
      said.scrollIntoView({ block: 'nearest' });
      past.show();
    } catch (err) { wait.replaceWith(h('div.as-row', null, h('div.as-av', null, icon('alert')), h('div.msg', null, err.message))); }
    busy = false;
  }
  const input = h('input', { name: 'text', maxLength: 500, autocomplete: 'off', placeholder: free ? 'Ask anything about your purchases…' : 'Type a question like the ones on the left…', 'aria-label': 'Your question' });
  const past = h('div');
  past.show = () => load(past, async () => {
    const all = await get('assistant/conversations');
    return all.length ? all.map((c) => h('div.as-past', null, h('button.as-q', { type: 'button', onclick: () => open(c) }, c.title), h('button.icon-btn', { type: 'button', 'aria-label': `Delete: ${c.title}`, onclick: async () => { await del(`assistant/conversations/${c.id}`); if (conversation === c.id) { conversation = null; log.replaceChildren(hero()); } past.show(); } }, icon('x')))) : muted('Nothing asked yet.');
  });
  /** Old questions come back without their answers: the figures may have changed since. */
  async function open(c) {
    const d = await get(`assistant/conversations/${c.id}`);
    conversation = c.id;
    log.replaceChildren(...(d.messages ?? []).flatMap((m) => { const again = h('div.as-row', null, act('Answer again', { run: () => get(`assistant/messages/${m.id}/answer`), after: async (x) => again.replaceWith(await reply(x.reply ?? x, ask, task)) })); return [mine(m.asked), again]; }));
  }
  past.show();
  return page('AI Procurement Assistant', free ? 'Ask in your own words. Every answer comes from your company’s records.' : 'Answers read straight from your company’s records, only what you may see.', h('button.btn', { type: 'button', onclick: () => { conversation = null; log.replaceChildren(hero()); } }, icon('plus'), 'New chat'),
    !free && h('p.notice.info', null, q.free_text.reason),
    h('div.as', null,
      h('aside.as-side', null, q.actions.length > 0 && [h('h3', null, 'Let it prepare something'), h('div.as-do', null, q.actions.map(task))],
        h('h3', null, 'Questions'), q.questions.map((x) => h('button.as-q', { type: 'button', onclick: () => ask({ question_id: x.id }, x.text) }, x.text)), h('h3', null, 'Earlier'), past),
      h('section.as-main', { 'aria-label': 'Conversation' }, log, h('form.as-in', { onsubmit: (e) => { e.preventDefault(); const text = input.value.trim(); if (!text) return; input.value = ''; ask({ text }, text); } }, input, project, h('button.btn.em', { type: 'submit' }, icon('send'), 'Ask')))));
}
function proposal(p) {
  const box = h('section.card');
  const settle = (what) => async () => post(`assistant/actions/${p.id}/${what}`);
  box.append(h('div.hd', null, h('h2', null, p.text)), h('div.bd', null, h('p', null, p.effect), h('dl.facts', null, p.preview.filter((x) => !isId(x.value)).map((x) => h('div', null, h('dt', null, x.label), h('dd', null, x.type === 'money' ? money(x.value) : String(x.value ?? '—'))))), muted(`Good until ${date(p.valid_until)}.`),
    h('div.acts', null, act('Yes, do it', { primary: true, run: settle('confirm'), after: (r) => box.replaceChildren(h('div.bd', null, h('b', null, 'Done. '), r.subject_type === 'requisition' ? link('Open the requisition', `#/requisitions/${r.subject_id}`) : r.subject_type === 'rfq' ? link('Open the RFQ', `#/rfq/${r.subject_id}`) : null)) }), act('No', { run: settle('decline'), after: () => box.remove() }))));
  return box;
}

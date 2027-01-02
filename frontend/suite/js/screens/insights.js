import { del, download, get, post, save, upload } from '../api.js';
import { can, me } from '../me.js';
import { pick } from '../lookups.js';
import { PAL, chart } from '../charts.js';
import { icon } from '../icons.js';
import { absent, act, anyTable, bars, boxes, card, filled, filters, h, importer, link, load, loaded, muted, page, table, tabs } from '../ui.js';
import { date, human, isId, label, money, number, short } from '../format.js';
import { aiCard, reason } from './common.js';

/* ---------- Reports ---------- */

const many = (n, what) => `${number(n)} ${what}${Number(n) === 1 ? '' : 's'}`;
const NO_VIEW = () => muted('Not available to you. The reason is listed below.');
export function reports(route) {
  const list = can('reporting.reports.view');
  return page('Analytics & Reports', 'Management analytics, and reports to read here or download.', null, tabs(route, [
    list && ['analytics', 'Analytics', async () => {
      const a = await get('reporting/analytics', { project_id: route.params.get('project_id') });
      const missing = Object.entries(a.not_available ?? {}).map(([id, why]) => ({ id, reason: why }));
      return [filters(route, [['project_id', 'Project', pick.projects]]), boxes([
          ['Total procurement value', short(a.kpis.total_procurement_value_paise), { icon: 'trend', tone: 'em', note: `${short(a.kpis.imported_committed_paise)} past + ${short(a.kpis.live_committed_paise)} orders` }],
          ['Savings against tender', short(a.kpis.savings_vs_tender_paise), { icon: 'shield', tone: 'em', note: 'orders made in the system' }],
          ['Average cycle time', a.kpis.avg_cycle_days === null ? '—' : many(a.kpis.avg_cycle_days, 'day'), { icon: 'clock', tone: 'amb', note: `requisition to order, ${many(a.kpis.cycle_orders_counted ?? 0, 'order')}` }],
          ['Deliveries on time', a.kpis.vendor_on_time_pct === null ? '—' : `${Number(a.kpis.vendor_on_time_pct)}%`, { icon: 'truck', note: 'orders delivered or due' }]]),
        h('div.grid2', null,
          card('Orders by category', !a.committed_by_category ? NO_VIEW() : a.committed_by_category.length ? chart({ kind: 'ring', money: true, labels: a.committed_by_category.map((c) => c.category), sets: [{ values: a.committed_by_category.map((c) => c.value_paise) }] }) : muted('No order yet.')),
          card('Requisitions at each stage', !a.funnel ? NO_VIEW() : bars(a.funnel.map((f) => ({ name: human(f.stage), value: f.requisitions, text: String(f.requisitions) })))),
          card('Vendor scores', !a.vendor_score_distribution ? NO_VIEW() : bars(a.vendor_score_distribution.map((b) => ({ name: b.band, value: b.vendors, text: String(b.vendors) })))),
          card('Savings by project', !a.savings_by_project ? NO_VIEW() : a.savings_by_project.length ? chart({ money: true, labels: a.savings_by_project.map((x) => x.project), sets: [{ name: 'Saved against tender', color: PAL.em, values: a.savings_by_project.map((x) => x.live_paise) }] }) : muted('No saving yet.'))), absent(missing)];
    }],
    list && ['reports', 'Reports', async () => {
      const all = await get('reporting/reports');
      const key = route.params.get('report') ?? all[0].id;
      const project_id = route.params.get('project_id');
      return [filters(route, [['report', 'Report', all.map((r) => [r.id, r.title])], ['project_id', 'Project', pick.projects]]), loaded(async () => {
        const r = await get(`reporting/reports/${key}`, { project_id });
        if (!r.available) return card(r.title, h('p.notice', null, r.reason ?? 'This report is not available.'));
        const keyed = r.columns.map((c) => [c.key, c.label]);
        return card(r.title, [muted(`${r.description}. Scope: ${r.scope}. As of ${date(r.generated_at)}.`), await table(r.rows, keyed)],
          h('button.btn', { type: 'button', onclick: () => download(`reporting/reports/${key}/export.csv`, { project_id }) }, 'Download CSV'));
      })];
    }],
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
      const a = await get('reporting/history/analysis', Object.fromEntries(['year', 'category', 'project'].map((k) => [k, route.params.get(k)])));
      const side = a.side_chart;
      return [filters(route, [['year', 'Year', a.years.map((y) => [String(y), String(y)])], ['category', 'Category', a.categories.map((c) => [c, c])], ['project', 'Project', async () => (await pick.projects()).map(([, name]) => [name.split(' · ')[0], name])]]),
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
    ['lines', 'Imported lines', async () => card('Latest 200 lines', await anyTable(await get('reporting/history/lines', { limit: 200 })))],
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
  return h('div.found', null, byAi && h('p.muted', null, h('b', null, a.question.text)), a.rows?.length > 0 && await table(a.rows, a.columns.map((c) => [c.key, c.label])),
    a.total_rows > (a.rows?.length ?? 0) && muted(`Showing ${a.rows.length} of ${a.total_rows}.`), !byAi && a.notes?.map((n) => muted(n)), !byAi && absent(a.not_available));
}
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
export async function assistant() {
  const q = await get('assistant/questions');
  const free = q.free_text.available;
  let conversation = null;
  const hero = () => h('div.as-hero', null, h('div.as-orb', null, icon('spark')), h('h2', null, `Hello ${me.access.full_name.split(' ')[0]}, how can I help?`), muted(free ? 'Ask in your own words, in any language. I read your company’s records, only what you may see.' : 'Pick a question. I read your company’s records, only what you may see.'),
    h('div.chips', null, q.questions.slice(0, 6).map((x) => h('button.btn', { type: 'button', onclick: () => ask({ question_id: x.id }, x.text) }, x.text))));
  const log = h('div.as-log', { 'aria-live': 'polite' }, hero());
  const say = (...nodes) => { log.querySelector('.as-hero')?.remove(); log.append(...nodes); nodes.at(-1).scrollIntoView({ block: 'nearest' }); };
  const mine = (text) => h('div.as-row.u', null, h('div.msg', null, text));
  const project = h('select', { 'aria-label': 'Only for one project' }, h('option', { value: '' }, 'All projects'));
  pick.projects().then((all) => project.append(...all.map(([v, t]) => new Option(t, v))), () => {});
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

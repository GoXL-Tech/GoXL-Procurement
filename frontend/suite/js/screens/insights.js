import { del, download, get, post, save, upload } from '../api.js';
import { can, me } from '../me.js';
import { pick } from '../lookups.js';
import { absent, act, anyTable, bars, boxes, card, filled, filters, form, h, importer, link, load, loaded, muted, page, table, tabs } from '../ui.js';
import { date, human, isId, label, money, number, short, value } from '../format.js';
import { reason } from './common.js';

/* ---------- Reports ---------- */

const NO_VIEW = () => muted('Not available to you. The reason is listed below.');
export function reports(route) {
  const list = can('reporting.reports.view');
  return page('Reports & Analytics', 'Reports you can read here or download.', null, tabs(route, [
    list && ['analytics', 'Analytics', async () => {
      const a = await get('reporting/analytics', { project_id: route.params.get('project_id') });
      const missing = Object.entries(a.not_available ?? {}).map(([id, why]) => ({ id, reason: why }));
      return [filters(route, [['project_id', 'Project', pick.projects]]), boxes(Object.entries(a.kpis).map(([k, v]) => [label(k), /_paise$/.test(k) ? short(v) : value(k, v)])),
        h('div.grid2', null,
          card('Orders by category', !a.committed_by_category ? NO_VIEW() : a.committed_by_category.length ? bars(a.committed_by_category.map((c) => ({ name: c.category, value: c.value_paise, text: short(c.value_paise) }))) : muted('No order yet.')),
          card('Requisitions at each stage', !a.funnel ? NO_VIEW() : bars(a.funnel.map((f) => ({ name: human(f.stage), value: f.requisitions, text: String(f.requisitions) })))),
          card('Vendor scores', !a.vendor_score_distribution ? NO_VIEW() : bars(a.vendor_score_distribution.map((b) => ({ name: b.band, value: b.vendors, text: String(b.vendors) })))),
          card('Savings by project', !a.savings_by_project ? NO_VIEW() : await table(a.savings_by_project, ['project', ['live_paise', 'Saved'], ['legacy_paise', 'From imported data']]))), absent(missing)];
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

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export function history(route) {
  const imports = can('reporting.import');
  return page('Past Data & Forecast', 'What was bought before, and what the next year may need.', imports && [
    h('button.btn', { type: 'button', onclick: () => get('reporting/history/template').then((t) => save('goxl-past-purchases.csv', t)) }, 'Sheet template'),
    importer('Import past purchases', { send: (v, confirm) => upload('reporting/history/import', { ...v, confirm }) })],
  tabs(route, [
    ['analysis', 'Analysis', async () => {
      const a = await get('reporting/history/analysis', Object.fromEntries(['year', 'category', 'project'].map((k) => [k, route.params.get(k)])));
      const chart = a.side_chart;
      return [filters(route, [['year', 'Year', a.years.map((y) => [String(y), String(y)])], ['category', 'Category', a.categories.map((c) => [c, c])], ['project', 'Project', async () => (await pick.projects()).map(([, name]) => [name.split(' · ')[0], name])]]),
        boxes(Object.entries(a.kpis).map(([k, v]) => [label(k), /_paise$/.test(k) ? short(v) : value(k, v)])),
        h('div.grid2', null, card('Month by month', await table(MONTHS.map((m, i) => ({ m, i })), [['Month', (r) => r.m], ...a.years.map((y) => [String(y), (r) => short(a.monthly_value_by_year[y]?.[r.i])])])),
          card(human(chart.kind), chart.points.length ? bars(chart.points.map((p) => { const figure = Object.keys(p).find((k) => /_paise$/.test(k)); return { name: String(p.category ?? p.month ?? p.label ?? p.vendor ?? ''), value: p[figure] ?? 0, text: money(p[figure]) }; })) : muted('Nothing to draw.'))),
        card('By category', await table(a.by_category, ['category', ['qty', 'Quantity'], 'uom', ['avg_rate_paise', 'Average rate'], ['min_rate_paise', 'Lowest'], ['max_rate_paise', 'Highest'], ['amount_paise', 'Value'], ['share_pct', 'Share'], ['value_yoy_pct', 'Value against last year'], ['top_vendor', 'Main vendor']]))];
    }],
    ['forecast', 'Forecast', async () => {
      const f = await get('reporting/forecast', { category: route.params.get('category') });
      return [filters(route, [['category', 'Category', f.by_category.map((c) => [c.category, c.category])]]), muted(`How it is worked out: ${f.model}. It is a calculation, not AI.`), boxes(Object.entries(f.kpis).map(([k, v]) => [label(k), /_paise$/.test(k) ? short(v) : value(k, v)])),
        card('Next 12 months', bars(f.months.map((m) => ({ name: m.label, value: m.amount_paise, text: short(m.amount_paise) })))), card('By category', await table(f.by_category, ['category', 'uom', ['Last 12 months', (c) => number(c.last12_qty)], ['Forecast', (c) => number(c.forecast_qty)], ['forecast_avg_price_paise', 'Price'], ['forecast_amount_paise', 'Value'], ['live_boq_balance', 'Left in BOQ'], 'plan_check']))];
    }],
    ['files', 'Imported files', async () => { const rows = await get('reporting/history/imports'); return card('Imported files', await anyTable(rows, undefined, { acts: (b) => imports && !b.removed_at && [act('Remove', { danger: true, fields: [reason()], run: (v) => post(`reporting/history/imports/${b.id}/remove`, v) })] })); }],
    ['lines', 'Imported lines', async () => card('Latest 200 lines', await anyTable(await get('reporting/history/lines', { limit: 200 })))],
  ]));
}

/* ---------- Notification Center: the screen already connected, shown here ---------- */

export function notifications() {
  document.getElementById('main').className = 'frame';
  return h('iframe', { src: '/notification-center/index.html', title: 'Notification Center' });
}

/* ---------- Procurement Assistant ---------- */

async function reply(r) {
  const a = r.answer;
  return h('div.said', null, h('p', null, h('b', null, r.message)),
    r.candidates?.length > 0 && await anyTable(r.candidates),
    a && [a.rows?.length > 0 && await table(a.rows, a.columns.map((c) => [c.key, c.label])),
      a.total_rows > (a.rows?.length ?? 0) && muted(`Showing ${a.rows.length} of ${a.total_rows}.`), a.notes?.map((n) => muted(n)), absent(a.not_available), muted(`Read from the records at ${date(a.as_of)}. No AI is used in this answer.`)]);
}
/** The back end describes each task's inputs; this turns them into a form. */
function inputsOf(action) {
  const { properties, required = [] } = action.inputs;
  const choose = { project_id: pick.projects, item_id: pick.materials, vendor_org_id: pick.vendors, vendor_org_ids: pick.vendors, department_id: () => pick.departments(),
    requisition_id: async () => (await get('rfq/queue')).map((r) => [r.id, `${r.number} · ${r.description}`]), rfq_id: async () => (await get('rfq')).map((r) => [r.id, `${r.number} · ${r.description}`]) };
  return Object.entries(properties).map(([name, p]) => {
    const kinds = [p, ...(p.anyOf ?? [])];
    const f = { name, required: required.includes(name), value: p.default };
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
  const talk = h('div', { 'aria-live': 'polite' });
  let conversation = null;
  const ask = async (v) => {
    const r = await post('assistant/ask', filled({ ...v, conversation_id: conversation }));
    conversation = r.message.conversation_id;
    talk.prepend(h('div', null, h('p.muted', null, r.message.asked), await reply(r.reply)));
    past.show();
  };
  const past = h('div');
  past.show = () => load(past, async () => table(await get('assistant/conversations'), [['title', 'Question'], ['last_asked_at', 'When']], { empty: 'Nothing asked yet.', acts: (c) => [
    act('Open', { run: () => get(`assistant/conversations/${c.id}`), after: async (d) => { conversation = c.id; const asked = d.messages ?? []; talk.replaceChildren(...asked.map((m) => h('p', null, `${date(m.asked_at)}: ${m.asked} `, act('Answer again', { run: () => get(`assistant/messages/${m.id}/answer`), after: async (x) => talk.append(await reply(x.reply ?? x)) })))); } }),
    act('Delete', { ask: 'Delete this conversation?', danger: true, run: () => del(`assistant/conversations/${c.id}`) })] }));
  past.show();
  return page('Procurement Assistant', 'Answers read straight from your company’s records, only what you may see.', null,
    !q.free_text.available && h('p.notice', null, q.free_text.reason),
    card('Ask', form({ submit: 'Ask', fields: [{ name: 'question_id', label: 'Question', type: 'select', required: true, wide: true, options: q.questions.map((x) => [x.id, x.text]) }, { name: 'project_id', label: 'Only for one project', type: 'select', options: pick.projects }], run: ask })),
    talk,
    q.actions.length > 0 && card('Let it prepare something', [muted('You see exactly what would happen. Nothing is done until you confirm.'), h('div.acts', null, q.actions.map((a) => act(a.text, { ask: a.effect, fields: inputsOf(a), submit: 'Show me', run: (v) => post(`assistant/actions/${a.id}/prepare`, filled(v)), after: (p) => talk.prepend(proposal(p)) })))]),
    card('Earlier questions', past), muted(`Signed in as ${me.access.full_name}.`));
}
function proposal(p) {
  const box = h('section.card');
  const settle = (what) => async () => post(`assistant/actions/${p.id}/${what}`);
  box.append(h('div.hd', null, h('h2', null, p.text)), h('div.bd', null, h('p', null, p.effect), h('dl.facts', null, p.preview.filter((x) => !isId(x.value)).map((x) => h('div', null, h('dt', null, x.label), h('dd', null, x.type === 'money' ? money(x.value) : String(x.value ?? '—'))))), muted(`Good until ${date(p.valid_until)}.`),
    h('div.acts', null, act('Yes, do it', { primary: true, run: settle('confirm'), after: (r) => box.replaceChildren(h('div.bd', null, h('b', null, 'Done. '), r.subject_type === 'requisition' ? link('Open the requisition', `#/requisitions/${r.subject_id}`) : r.subject_type === 'rfq' ? link('Open the RFQ', `#/rfq/${r.subject_id}`) : null)) }), act('No', { run: settle('decline'), after: () => box.remove() }))));
  return box;
}

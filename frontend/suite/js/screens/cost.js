/* Cost & Control: a project from its BOQ, what each line may cost, the company's own rules,
 * and changes of the BOQ. Every figure is the back end's. */
import { del, download, get, patch, post, put, save, upload } from '../api.js';
import { can, has, me } from '../me.js';
import { act, badge, boxes, card, details, dialog, filled, filters, form, go, h, link, loaded, maybe, muted, page, table, tabs } from '../ui.js';
import { money, number, short, today } from '../format.js';
import { MODELS, back, reason } from './common.js';

export const TYPES = [['sl', 'Supply and lay'], ['lab', 'Labour only (material free issue)'], ['sup', 'Supply only'], ['b2b', 'Back-to-back subcontract']];
const TRADES = ['Civil', 'Mechanical', 'Electrical', 'Plumbing'];
const typeName = (t) => TYPES.find(([id]) => id === t)?.[1] ?? t;
export const pct = (v) => (v === null || v === undefined ? '—' : `${number(v)}%`);
const STATUS = { ok: ['ok', 'On target'], low: ['low', 'Below target margin'], loss: ['failed', 'Loss'], check: ['pending', 'Check your cost'], estimate: ['plain', 'Estimated rate'], need_rate: ['pending', 'Needs a rate'] };
const state = (s) => badge(STATUS[s][0], STATUS[s][1]);
const KIND = { material: 'Material', consumable: 'Consumable', labour: 'Labour', back_to_back: 'Subcontract' };
const trim = (text, n = 140) => (text.length > n ? h('span', { title: text }, `${text.slice(0, n)}…`) : text);

/** A page about one project that came from a BOQ: a chooser, and what `draw` shows for it.
 * `from` lists those projects, for a page whose people may not open the costs. */
export function withBoq(route, draw, from = 'costing/projects') {
  return loaded(async () => {
    const all = await get(from);
    if (!all.length) return h('p.notice.info', null, 'No project has been made from a BOQ yet. ', can('costing.create') ? link('Add your BOQ', '#/boq') : 'The Super Admin adds one from “Add your BOQ”.');
    const asked = route.params.get('project');
    const now = asked ? all.find((p) => p.id === asked) : all[0];
    if (!now) return h('p.notice.info', null, 'This project was not made from a BOQ. Choose “All projects” or another one in the top bar.');
    return [filters(route, [['project', 'Project', all.map((p) => [p.id, `${p.code} · ${p.name}`]), now.id]]), loaded(() => draw(now))];
  });
}

/* ---------- Add your BOQ ---------- */

const steps = (at) => h('ol.steps', null, ['Upload', 'Check', 'Margin and project'].map((text, i) => h(`li${i + 1 === at ? '.on' : i + 1 < at ? '.done' : ''}`, { 'aria-current': i + 1 === at ? 'step' : undefined }, h('span', null, String(i + 1)), text)));
const opened = (d) => go(`#/boq/${d.id}`);

export async function boq(route) {
  if (route.id) return draft(route);
  const drafts = await get('costing/drafts');
  const ready = document.createElement('input');
  Object.assign(ready, { type: 'file', accept: '.xlsx,.csv,.pdf,.txt', hidden: true });
  const say = h('p.formError', { role: 'alert', hidden: true });
  const drop = h('button.drop', { id: 'drop', type: 'button', onclick: () => ready.click() }, h('b', null, 'Drop the BOQ here, or click to choose'), h('span', null, 'Excel (.xlsx), CSV or PDF with text in it. Every sheet is read.'));
  const send = async (file) => {
    if (!file) return;
    say.hidden = true; drop.disabled = true; drop.classList.add('busy'); drop.querySelector('b').textContent = `Reading ${file.name}…`;
    try { opened(await upload('costing/drafts', { file })); } catch (err) {
      say.textContent = err.message; say.hidden = false; drop.disabled = false; drop.querySelector('b').textContent = 'Drop the BOQ here, or click to choose';
    }
    ready.value = '';
  };
  ready.addEventListener('change', () => send(ready.files[0]));
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); send(e.dataTransfer.files[0]); });
  return page('Add your BOQ', 'Upload a tender or BOQ. The items are read from it, you check them, and it becomes a project with its buying limits.', null, steps(1),
    card('Upload', [drop, ready, say], act('Paste the BOQ as text', { fields: [{ name: 'text', label: 'BOQ lines', type: 'area', rows: 12, required: true, help: 'One item on each line, with its unit, quantity and rate.' }], run: (v) => post('costing/drafts/text', v), after: opened, submit: 'Read it' })),
    drafts.length > 0 && card('Not finished yet', await table(drafts, [['filename', 'File'], ['document_type', 'What it is'], 'lines', ['created_by', 'By'], ['updated_at', 'Last change']], {
      open: (d) => `#/boq/${d.id}`, acts: (d) => [act('Delete', { danger: true, ask: `Delete what was read from ${d.filename}?`, run: () => del(`costing/drafts/${d.id}`), done: 'Deleted.' })] })));
}

const SHOW = { all: ['Everything', () => true], check: ['To check', (l) => l.check], off: ['Not counted', (l) => !l.included], rate_only: ['Rate only', (l) => l.rate_only], ...Object.fromEntries(TYPES.map(([id, name]) => [id, [name, (l) => l.line_type === id]])) };
const PER_PAGE = 100;
/** Long lists in parts, so that a BOQ of thousands of lines opens at once. */
export function paged(route, rows) {
  const at = Math.min(Number(route.params.get('from') ?? 0) || 0, Math.max(0, rows.length - 1));
  const shown = rows.slice(at, at + PER_PAGE);
  const move = (to, text) => link(text, route.link({ from: to || null }), '.btn');
  return [shown, rows.length > PER_PAGE && h('div.formActs', null, muted(`${at + 1} to ${at + shown.length} of ${rows.length}`), at > 0 && move(Math.max(0, at - PER_PAGE), 'Back'), at + PER_PAGE < rows.length && move(at + PER_PAGE, 'Next'))];
}

async function draft(route) {
  const url = `costing/drafts/${route.id}`;
  const d = await get(url);
  if (d.project_id) return page(d.filename, 'This BOQ is already a project.', [back('Add your BOQ', '#/boq'), link('Open its costs', `#/costing?project=${d.project_id}`, '.btn.primary')]);
  const t = d.totals;
  const last = route.params.get('tab') === 'project';
  const change = (line, v) => patch(`${url}/lines`, { lines: [{ id: line.id, ...filled(v) }] });
  const other = d.lines.filter((l) => l.rate_alt_paise).length;
  return page(d.filename, `${d.document_type} · ${d.lines.length} lines read`, [back('Add your BOQ', '#/boq'), last ? link('Check the lines', route.link({ tab: null }), '.btn') : link('Next: margin and project', route.link({ tab: 'project', from: null }), '.btn.primary')],
    steps(last ? 3 : 2),
    boxes([['Value of the BOQ', short(t.value_paise), { note: `${t.counts.lines} lines counted` }], ['Planned cost', short(t.cost_paise), { note: 'with overheads' }],
      ['Profit', short(t.profit_paise), { note: pct(t.profit_percent), tone: t.profit_paise < 0 ? 'red' : 'em', icon: 'trend' }], ['Lines to check', String(d.lines.filter((l) => l.check).length), { icon: 'alert' }]]),
    last ? project(route, d) : [
      d.checks.length > 0 && card('Look at these first', h('ul.list', null, d.checks.map((c) => h('li', null, c.text))), other > 0 && act(`Use the file’s other rate on ${other} lines`, { ask: 'The file shows two rates for these lines. The one in the BOQ is kept unless you take the other.', run: () => post(`${url}/use-rate-sheet`), done: 'Rates changed.' })),
      filters(route, [['show', 'Show', Object.entries(SHOW).map(([id, [name]]) => [id, name]), 'all'], ['q', 'Search', 'text']]),
      await lines(route, d, change),
      d.terms.length > 0 && card('Terms found in the file', await table(d.terms, [['term', 'About'], ['text', 'What it says']])),
      d.sheets.length > 1 && card('Sheets', await table(d.sheets, [['name', 'Sheet'], ['as', 'Read as']]))]);
}

async function lines(route, d, change) {
  const words = (route.params.get('q') ?? '').toLowerCase();
  const [, test] = SHOW[route.params.get('show')] ?? SHOW.all;
  const found = d.lines.filter((l) => test(l) && `${l.code} ${l.parent} ${l.description}`.toLowerCase().includes(words));
  const [shown, more] = paged(route, found);
  return card('Lines', [await table(shown, [
    ['Count', (l) => h('input', { type: 'checkbox', checked: l.included, 'aria-label': `Count ${l.code}`, onchange: async (e) => { e.target.disabled = true; try { await change(l, { included: e.target.checked }); } catch { e.target.checked = !e.target.checked; } go(location.hash); } })],
    ['code', 'No.'], ['Work', (l) => [trim(l.description), l.flags.length > 0 && h('small.warn', null, l.flags.join(' · '))]], 'unit', ['Quantity', (l) => number(l.quantity), 'num'], ['rate_paise', 'Rate'], ['How', (l) => typeName(l.line_type)], 'trade'],
  { empty: 'No line here.', acts: (l) => [act('Edit', { title: `${l.code} · ${l.name.slice(0, 80)}`, submit: 'Save', fields: [
    { name: 'unit', required: true, value: l.unit }, { name: 'quantity', type: 'qty', value: l.quantity }, { name: 'rate_paise', label: 'Rate (₹)', type: 'money', value: l.rate_paise },
    { name: 'line_type', label: 'How the work is bought', type: 'select', required: true, options: TYPES, value: l.line_type }, { name: 'trade', type: 'select', required: true, options: TRADES, value: l.trade }], run: (v) => change(l, v) })] }), more]);
}

function project(route, d) {
  const url = `costing/drafts/${d.id}`;
  return [
    card('Margin', form({ submit: 'Work it out again', fields: [
      { name: 'overhead_percent', label: 'Overheads %', type: 'number', required: true, value: d.overhead_percent }, { name: 'establishment_percent', label: 'Site establishment %', type: 'number', required: true, value: d.establishment_percent },
      { name: 'margin_percent', label: 'Profit to keep %', type: 'number', required: true, value: d.margin_percent }], run: async (v) => { await patch(url, v); go(location.hash); } }), null, 'These set the most that may be paid for each item'),
    card('Project', form({ submit: 'Create the project', fields: [
      { name: 'code', label: 'Project code', required: true, help: 'Short and unique. Item codes start with it.' }, { name: 'name', label: 'Project name', required: true, value: d.suggested.name },
      { name: 'business_model', label: 'Kind', type: 'select', required: true, options: MODELS, value: d.suggested.business_model }, { name: 'client' },
      { name: 'start_date', label: 'Start date', type: 'date', required: true, value: today() }, { name: 'duration_months', label: 'Duration (months)', type: 'number', required: true, value: d.suggested.duration_months },
      { name: 'state' }, { name: 'location' }], run: async (v) => { const made = await post(`${url}/project`, v); go(`#/costing?project=${made.project_id}&tab=limits`); } }), null, 'This makes the project, its departments, its budget and its items to buy')];
}

/* ---------- Cost & Margin Control ---------- */

export const costing = (route) => page('Cost & Margin Control', 'What each line costs, what it earns, and the most you can pay without losing the margin.', null, withBoq(route, async (p) => {
  const url = `costing/projects/${p.id}`;
  const c = await get(url);
  const t = c.totals;
  const manage = can('costing.manage');
  const bad = t.counts.loss + t.counts.low;
  return [
    boxes([['Contract value', short(t.value_paise), { icon: 'receipt' }], ['Planned cost', short(t.cost_paise), { icon: 'wallet', note: 'with overheads' }],
      ['Planned profit', short(t.profit_paise), { icon: 'trend', tone: t.profit_paise < 0 ? 'red' : 'em', note: `${pct(t.profit_percent)} · target ${pct(c.margin_percent)}` }],
      ['Lines below target', String(bad), { icon: 'alert', tone: bad ? 'red' : 'em', note: `${t.counts.loss} at a loss` }]]),
    (t.counts.estimate + t.counts.need_rate + t.counts.check > 0) && h('p.notice.info', null, `${t.counts.estimate} lines use an estimated rate, ${t.counts.need_rate} need a rate and ${t.counts.check} need a check. Put in your own figures before you quote or buy.`),
    tabs(route, [
      ['lines', 'Line by line', () => byLine(route, url, c, manage)],
      ['limits', 'Buying limits', () => limits(p, c)],
      ['staff', 'Staff and overheads', () => staff(url, c, manage)],
      ['rates', 'Base rate watch', () => baseRates(url, c, manage)],
      ['terms', 'Contract terms & cash', () => terms(url, c, manage)],
    ])];
}));

const LINES = { all: ['Everything', () => true], bad: ['Below target', (l) => ['loss', 'low'].includes(l.status)], todo: ['Needs your figure', (l) => ['estimate', 'need_rate', 'check'].includes(l.status)], ...Object.fromEntries(TYPES.map(([id, name]) => [id, [name, (l) => l.line_type === id]])) };
async function byLine(route, url, c, manage) {
  const words = (route.params.get('q') ?? '').toLowerCase();
  const [, test] = LINES[route.params.get('show')] ?? LINES.all;
  const [shown, more] = paged(route, c.lines.filter((l) => test(l) && `${l.code} ${l.description}`.toLowerCase().includes(words)));
  const edit = (l) => act('Edit', { title: `${l.code} · ${l.name.slice(0, 80)}`, submit: 'Save', fields: [
    { name: 'material_paise', label: `Material for 1 ${l.unit} (₹)`, type: 'money', value: l.material_paise }, { name: 'labour_paise', label: `Labour for 1 ${l.unit} (₹)`, type: 'money', value: l.labour_paise },
    { name: 'consumables_paise', label: 'Consumables (₹)', type: 'money', value: l.consumables_paise, help: 'Empty: worked out from the norms and rules.' },
    { name: 'margin_percent', label: 'Profit to keep %', type: 'number', value: l.margin_percent, help: `Empty: the project’s ${pct(c.margin_percent)}.` },
    { name: 'rate_paise', label: 'BOQ rate (₹)', type: 'money', value: l.rate_paise }, { name: 'line_type', label: 'How the work is bought', type: 'select', required: true, options: TYPES, value: l.line_type }],
  run: (v) => {
    const keep = Object.fromEntries(Object.entries(v).filter(([k, x]) => String(x ?? '') !== String(l[k] ?? '') && (x !== null || ['consumables_paise', 'margin_percent'].includes(k))));
    return patch(`${url}/lines/${l.id}`, keep);
  } });
  return [filters(route, [['show', 'Show', Object.entries(LINES).map(([id, [name]]) => [id, name]), 'all'], ['q', 'Search', 'text']]),
    card('Lines', [await table(shown, [['code', 'No.'], ['Work', (l) => [trim(l.description), l.uses.length > 0 && h('details.uses', null, h('summary', null, `Uses ${l.uses.length} material${l.uses.length > 1 ? 's' : ''}`), h('ul', null, l.uses.map((u) => h('li', null, `${u.item}: ${number(u.total)} ${u.unit}`))))]],
      ['Quantity', (l) => `${number(l.quantity)} ${l.unit}`, 'num'], ['rate_paise', 'BOQ rate'], ['material_paise', 'Material'], ['labour_paise', 'Labour'], ['consumables_cost_paise', 'Consumables'], ['overheads_paise', 'Overheads'],
      ['cost_paise', 'Cost'], ['Profit', (l) => pct(l.margin_got_percent), 'num'], ['most_paise', 'Most you can pay'], ['Status', (l) => state(l.status)]], { empty: 'No line here.', acts: (l) => manage && [edit(l)] }), more],
    act('Save as Excel sheet (CSV)', { run: async () => save(`${c.project.code} costing.csv`, csv([['No.', 'Work', 'Unit', 'Quantity', 'BOQ rate', 'Material', 'Labour', 'Consumables', 'Overheads', 'Cost', 'Profit %', 'Most you can pay', 'Status'],
      ...c.lines.map((l) => [l.code, l.description, l.unit, l.quantity, ...[l.rate_paise, l.material_paise, l.labour_paise, l.consumables_cost_paise, l.overheads_paise, l.cost_paise].map(rupee), l.margin_got_percent ?? '', rupee(l.most_paise), STATUS[l.status][1]])])), done: 'Saved.' }))];
}
const rupee = (p) => (p / 100).toFixed(2);
/** A cell that starts like a formula is kept as text, so that a spreadsheet does not run it. */
export const csv = (rows) => `\ufeff${rows.map((r) => r.map((v) => { const s = String(v ?? ''); return `"${(/^[=+@\t]|^-\D/.test(s) ? `'${s}` : s).replaceAll('"', '""')}"`; }).join(',')).join('\r\n')}`;

/** What the Masters still wait for a person to confirm, from this project's BOQ. */
export async function fromBoq(projectId) {
  const parts = await Promise.all([['materials', 'materials.catalogue', 'Material Master'], ['services', 'services.catalogue', 'Service Master']]
    .filter(([m, licence]) => has(licence) && can(`${m}.view`)).map(async ([m, , name]) => [m, name, await maybe(`${m}/boq-proposals`, { project_id: projectId })]));
  return Promise.all(parts.filter(([, , rows]) => rows?.length).map(async ([m, name, rows]) => card(`Waiting for the ${name}`, await table(rows, [['item_code', 'Suggested code'], 'description', ['uom', 'Unit'], 'quantity', ['capex_rate_paise', 'Most you can pay'], 'reason'], {
    acts: (r) => can(`${m}.manage`) && [act('Add', { title: `Add ${r.description.slice(0, 80)}`, fields: [{ name: 'new_code', label: 'Code in the Master', required: true, value: r.item_code }], run: (v) => post(`${m}/boq-proposals/${r.id}/accept`, v) }), act('Not needed', { ask: 'This item will not be added to the Master.', run: () => post(`${m}/boq-proposals/${r.id}/dismiss`) })] }),
  can(`${m}.manage`) && act(`Add all ${rows.length}`, { primary: true, ask: `Every item with a suggested code is added to the ${name} with that code.`, run: () => post(`${m}/boq-proposals/accept-all?project_id=${projectId}`), done: 'Added.' }), `${rows.length} from the BOQ`)));
}

async function limits(p, c) {
  return [await fromBoq(p.id), card('The most you can pay', await table(c.items, ['code', ['Item', (i) => trim(i.description)], ['Kind', (i) => KIND[i.kind]], ['Quantity', (i) => `${number(i.quantity)} ${i.unit}`, 'num'], ['limit_rate_paise', 'Limit, each'], ['limit_value_paise', 'Limit, all'], ['Makes', (i) => i.makes.join(', ') || '—'], 'trade'], { empty: 'Nothing to buy yet: the lines need rates.' }),
    has('requisitions.core') && can('requisitions.raise') && link('Raise a requisition', `#/requisitions?project_id=${p.id}`, '.btn'), 'An award above its limit needs a written reason')];
}

async function staff(url, c, manage) {
  const s = c.staff;
  const set = (v) => patch(url, v);
  return [boxes([['Recovered in the rates', short(s.recovered_paise), { note: 'overheads and establishment' }], ['Budget', short(s.staff_budget_paise + s.establishment_budget_paise), { note: `for ${c.months} months` }],
    [s.left_paise < 0 ? 'Short by' : 'Left over', short(Math.abs(s.left_paise)), { tone: s.left_paise < 0 ? 'red' : 'em', icon: 'scale' }], ['Spent so far', short(s.staff_spent_paise + s.establishment_spent_paise), { icon: 'wallet' }]]),
  card('Percentages', await details(Object.fromEntries([['overheads', pct(c.overhead_percent)], ['site_establishment', pct(c.establishment_percent)], ['profit_to_keep', pct(c.margin_percent)], ['months', String(c.months)]])), manage && act('Change', { fields: [
    { name: 'overhead_percent', label: 'Overheads %', type: 'number', value: c.overhead_percent, required: true }, { name: 'establishment_percent', label: 'Site establishment %', type: 'number', value: c.establishment_percent, required: true },
    { name: 'margin_percent', label: 'Profit to keep %', type: 'number', value: c.margin_percent, required: true }, { name: 'months', type: 'number', value: c.months, required: true }], run: set, submit: 'Save' })),
  h('div.grid2', null,
    card('Staff', await table(s.staff, ['role', ['people', 'People', 'num'], ['monthly_paise', 'Each, a month'], ['All, a month', (r) => money(r.people * r.monthly_paise), 'num']]), manage && act('Edit staff', { fields: [{ name: 'staff', label: 'Staff', type: 'lines', value: s.staff, more: 'Add a role', fields: [{ name: 'role', required: true }, { name: 'people', type: 'number', required: true }, { name: 'monthly_paise', label: 'Each, a month (₹)', type: 'money', required: true }] }], run: set, submit: 'Save' })),
    card('Site costs', await table(s.establishment, [['head', 'For'], ['monthly_paise', 'A month']]), manage && act('Edit site costs', { fields: [{ name: 'establishment', label: 'Site costs', type: 'lines', value: s.establishment, more: 'Add a cost', fields: [{ name: 'head', label: 'For', required: true }, { name: 'monthly_paise', label: 'A month (₹)', type: 'money', required: true }] }], run: set, submit: 'Save' }))),
  card('Spent so far', await details({ staff_spent_paise: s.staff_spent_paise, establishment_spent_paise: s.establishment_spent_paise }), manage && act('Enter what was spent', { fields: [{ name: 'staff_spent_paise', label: 'On staff (₹)', type: 'money', value: s.staff_spent_paise, required: true }, { name: 'establishment_spent_paise', label: 'On site costs (₹)', type: 'money', value: s.establishment_spent_paise, required: true }], run: set, submit: 'Save' }))];
}

async function baseRates(url, c, manage) {
  const b = c.base_rates;
  return [boxes([['Effect on the profit', `${b.effect_paise < 0 ? '−' : b.effect_paise > 0 ? '+' : ''}${short(Math.abs(b.effect_paise))}`, { icon: 'trend', tone: b.effect_paise < 0 ? 'red' : 'em', note: 'if the market stays where it is' }]]),
    card('Main materials', await table(b.rows, ['material', ['Needed', (r) => `${number(r.quantity)} ${r.unit}`, 'num'], ['base_rate_paise', 'Base rate'], ['market_rate_paise', 'Market rate today'], ['Entered', (r) => (r.entered ? 'By you' : 'Standard estimate')], ['effect_paise', 'Effect on profit']], {
      empty: 'The lines use no material with a norm.', acts: (r) => manage && [act('Set rates', { title: r.material, submit: 'Save', fields: [{ name: 'base_paise', label: `Base rate in the tender, for 1 ${r.unit} (₹)`, type: 'money', required: true, value: r.base_rate_paise }, { name: 'now_paise', label: 'Market rate today (₹)', type: 'money', required: true, value: r.market_rate_paise }], run: (v) => patch(url, { base_rates: { [r.material]: v } }) })] }),
    has('market_rates.intelligence') && can('market_rates.view') && link('See market rates', '#/market', '.btn'), 'Where the contract allows a price change, claim it')];
}

const TERMS = [['retention_percent', 'Retention %'], ['payment_days', 'Client pays after (days)'], ['vendor_credit_days', 'Vendors give credit for (days)'], ['advance_percent', 'Advance from the client %'], ['guarantee_percent', 'Performance guarantee %'], ['damages_percent_per_week', 'Penalty for a week late %'], ['damages_max_percent', 'Highest penalty %']];
async function terms(url, c, manage) {
  const k = c.contract;
  return [boxes([['Money you must arrange', short(k.working_money_paise), { icon: 'wallet', note: 'at any one time' }], ['One month’s bill', short(k.monthly_bill_paise), { icon: 'receipt' }], ['Held as retention', short(k.retention_paise), { icon: 'clock' }], ['Bank guarantee', short(k.guarantee_paise), { icon: 'shield' }], ['One week late costs', short(k.week_late_paise), { icon: 'alert', note: `at most ${short(k.late_max_paise)}` }]]),
    card('Contract terms', h('dl.facts', null, TERMS.map(([id, name]) => h('div', null, h('dt', null, name), h('dd', null, number(k[id]))))), manage && act('Change', { fields: TERMS.map(([name, label]) => ({ name, label, type: 'number', required: true, value: k[name] })), run: (v) => patch(url, { contract: v }), submit: 'Save' }), 'Read from the BOQ where it says so; the rest are usual figures'),
    card('Terms found in the file', await table(c.terms, [['term', 'About'], ['text', 'What it says']], { empty: 'The file had no terms.' }))];
}

/* ---------- Our Rules ---------- */

const RULES = [['use', 'Material used per unit'], ['waste', 'Extra wastage'], ['price', 'Highest buying rate'], ['vendor', 'Only this vendor'], ['note', 'Instruction or note']];
const ruleFields = (kind, r = {}) => [{ name: 'words', label: kind === 'note' ? 'Material or work it applies to' : 'Work or material (words in the item)', required: true, value: r.words, help: 'Several words with commas: any of them matches.' },
  ...{ use: [{ name: 'unit', label: 'Unit of that work', required: true, value: r.unit }, { name: 'item', label: 'Extra material used', required: true, value: r.item }, { name: 'amount', label: 'Quantity for 1 unit', type: 'qty', required: true, value: r.amount }, { name: 'item_unit', label: 'Its unit', required: true, value: r.item_unit }, { name: 'rate_paise', label: 'Its rate (₹)', type: 'money', value: r.rate_paise }],
    waste: [{ name: 'amount', label: 'Wastage %', type: 'qty', required: true, value: r.amount }], price: [{ name: 'rate_paise', label: 'Highest rate (₹)', type: 'money', required: true, value: r.rate_paise }, { name: 'unit', label: 'Per unit', required: true, value: r.unit }],
    vendor: [{ name: 'vendor', label: 'Vendor name', required: true, value: r.vendor }], note: [{ name: 'note', label: 'What should people remember?', type: 'area', required: true, value: r.note }] }[kind]];

/** The rule is filled in first and its effect is shown, before anything is saved. */
function writeRule(text, kind, r, projects, more = {}) {
  const lead = can('costing.rules.decide');
  return act(text, { title: RULES.find(([id]) => id === kind)[1], submit: 'See its effect', primary: more.primary, fields: [...ruleFields(kind, r), projects.length > 0 && { name: 'project_id', label: 'Show the effect on', type: 'select', options: projects.map((p) => [p.id, `${p.code} · ${p.name}`]), value: projects[0]?.id }],
    run: async ({ project_id, ...v }) => ({ v, found: project_id ? await post('costing/rules/impact', { kind, ...filled(v), project_id, ...(r.id ? { rule_id: r.id } : {}) }) : null }),
    after: ({ v, found }) => {
      const what = !found ? '' : found.lines === null ? `It touches ${found.items} items you have to buy.` : `It touches ${found.lines} BOQ lines and changes the planned cost by ${money(found.cost_change_paise)}.`;
      const body = { kind, ...filled(v) };
      const write = (agree) => (r.id ? put(`costing/rules/${r.id}`, body) : post('costing/rules', { ...body, ...(agree ? { agree } : {}) }));
      dialog({ title: 'Save this rule?', ask: `${what} ${lead ? '' : 'It is discussed first and applies once a lead agrees.'}`.trim(), submit: r.id ? 'Save' : lead ? 'Save' : 'Propose it',
        fields: !r.id && lead ? [{ name: 'agree', label: 'Agree it now, so that it applies at once', type: 'check', value: true }] : [], run: ({ agree }) => write(agree), done: 'Saved.' });
    } });
}

export const rules = async (route) => {
  const projects = await maybe('costing/projects') ?? [];
  const lead = can('costing.rules.decide');
  return page('Our Rules', 'What your team has learnt, in its own words. Agreed rules change costs, and purchases that break one need a reason.', null, tabs(route, [
    ['ours', 'Our rules', async () => {
      const all = await get('costing/rules');
      const show = route.params.get('show');
      const found = all.filter((r) => !show || r.status === show || r.kind === show);
      const quick = form({ submit: 'Read it', fields: [{ name: 'text', label: 'Write it as you would say it', required: true, wide: true, help: 'For example: “Add 3% wastage on tiles” or “Buy TMT only from Tata”.' }],
        run: async (v) => { const r = await post('costing/rules/read', v); const open = writeRule('Open', r.kind, r, projects); open.click(); } });
      return [Object.assign(card('New rule', quick, RULES.map(([id, name]) => writeRule(name, id, {}, projects))), { id: 'compose' }),
        filters(route, [['show', 'Show', [['proposed', 'In discussion'], ['agreed', 'Agreed'], ['paused', 'Paused'], ...RULES]]]),
        found.length ? found.map((r) => oneRule(r, lead, projects)) : h('p.empty', null, 'No rule here yet.')];
    }],
    ['norms', 'Standard norms', () => norms(lead)],
  ]));
};
function oneRule(r, lead, projects) {
  const url = `costing/rules/${r.id}`;
  const mine = lead || r.written_by === me.access.user_id;
  return loaded(async () => card(r.sentence, [await details({ kind: r.kind_name, written_by: r.written_by, written_at: r.written_at, decided_by: r.decided_by }),
    r.comments.length > 0 && await table(r.comments, [['said_by', 'Who'], ['body', 'Said'], ['said_at', 'When']])], [badge({ agreed: 'approved', proposed: 'pending', paused: 'plain' }[r.status], { agreed: 'Agreed', proposed: 'In discussion', paused: 'Paused' }[r.status]),
    lead && r.status !== 'agreed' && act('Agree', { primary: true, ask: r.sentence, run: () => post(`${url}/decision`, { status: 'agreed' }), done: 'Agreed. It applies now.' }), lead && r.status === 'agreed' && act('Pause', { ask: 'The rule stops applying until it is agreed again.', run: () => post(`${url}/decision`, { status: 'paused' }), done: 'Paused.' }),
    act('Comment', { fields: [{ name: 'body', label: 'Comment', type: 'area', required: true }], run: (v) => post(`${url}/comments`, v), done: 'Added.' }), mine && writeRule('Edit', r.kind, r, projects), mine && act('Delete', { danger: true, ask: 'Delete this rule and its discussion?', run: () => del(url), done: 'Deleted.' })]), 'div.ux-rule');
}
async function norms(lead) {
  const all = await get('costing/norms');
  return card('How much one unit of work uses', await table(all, ['work', 'unit', ['item', 'Uses'], ['Quantity for 1', (n) => `${number(n.per)} ${n.item_unit}`, 'num'], ['rate_paise', 'Rate'], 'source', ['Counts', (n) => (n.on ? 'Yes' : 'Off')], ['Figure', (n) => (n.own ? 'Added by you' : n.changed ? 'Changed by you' : 'Standard')]], {
    acts: (n) => lead && [act('Edit', { title: `${n.item} for ${n.work}`, submit: 'Save', fields: [{ name: 'per', label: `${n.item_unit} for 1 ${n.unit}`, type: 'qty', required: true, value: n.per }, { name: 'rate_paise', label: 'Rate (₹)', type: 'money', required: true, value: n.rate_paise }, { name: 'on', label: 'Count it in the costs', type: 'check', value: n.on }], run: (v) => patch(`costing/norms/${n.code}`, v) }),
      n.own && act('Delete', { danger: true, ask: `Stop counting ${n.item} for ${n.work}?`, run: () => del(`costing/norms/${n.code}`) })] }),
  lead && [act('Add a norm', { fields: [{ name: 'work', required: true }, { name: 'words', label: 'Words that find it in the BOQ', required: true }, { name: 'unit', label: 'Unit of the work', required: true }, { name: 'item', label: 'What it uses', required: true }, { name: 'per', label: 'Quantity for 1 unit', type: 'qty', required: true }, { name: 'item_unit', label: 'Its unit', required: true }, { name: 'rate_paise', label: 'Its rate (₹)', type: 'money' }, { name: 'kind', label: 'Counts as', type: 'select', required: true, value: 'consumable', options: [['main', 'Main material'], ['consumable', 'Consumable']] }], run: (v) => post('costing/norms', filled(v)) }),
    act('Standard figures again', { ask: 'Your changes to the standard norms are undone. Norms you added stay.', run: () => post('costing/norms/restore'), done: 'Restored.' })], 'A change works out every project again');
}

/* ---------- BOQ revisions & extras ---------- */

const CHANGE = { added: 'Added', changed: 'Changed', removed: 'Removed' };
export const revisions = (route) => page('BOQ Revisions & Extras', 'A revised BOQ is compared line by line. Nothing is bought for a change until it is approved.', null, withBoq(route, async (p) => {
  const url = `costing/projects/${p.id}`;
  const all = await get(`${url}/revisions`);
  const sum = (status) => all.filter((r) => r.status === status).reduce((s, r) => s + r.impact_paise, 0);
  const raise = can('costing.revisions.raise');
  const decide = can('costing.revisions.approve');
  const sign = (v) => `${v > 0 ? '+' : ''}${short(v)}`;
  return [
    boxes([['Approved changes', sign(sum('approved')), { icon: 'check', note: 'to the contract value' }], ['Waiting for approval', sign(sum('waiting')), { icon: 'clock', note: `${all.filter((r) => r.status === 'waiting').length} changes` }]]),
    raise && card('Something changed?', muted('Upload the client’s revised BOQ, or add an item that is not in the BOQ.'), [
      act('Upload a revised BOQ', { primary: true, submit: 'Compare', fields: [{ name: 'file', type: 'file', required: true, accept: '.xlsx,.csv,.pdf,.txt' }], run: (v) => upload(`${url}/revisions`, v), done: 'Compared, and sent for approval.' }),
      act('Add an extra item', { fields: [{ name: 'description', label: 'Extra work', type: 'area', required: true }, { name: 'unit', required: true }, { name: 'quantity', type: 'qty', required: true }, { name: 'rate_paise', label: 'Rate (₹)', type: 'money', help: 'Leave empty when it is not agreed yet.' }], run: (v) => post(`${url}/extras`, filled(v)), done: 'Sent for approval.' })]),
    all.length ? all.map((r) => loaded(async () => card(r.name, [await details({ raised_by: r.raised_by, raised_at: r.raised_at, decided_by: r.decided_by, decided_at: r.decided_at, reason: r.reason, effect_on_value: sign(r.impact_paise) }),
      await table(r.changes, [['Change', (c) => CHANGE[c.kind]], ['No.', (c) => (c.new ?? c.old).code], ['Work', (c) => trim((c.new ?? c.old).name)], ['Quantity', (c) => both(c, (x) => `${number(x.quantity)} ${x.unit}`), 'num'], ['Rate', (c) => both(c, (x) => money(x.rate_paise)), 'num'], ['impact_paise', 'Effect']])],
    [badge({ waiting: 'pending', approved: 'approved', rejected: 'rejected' }[r.status], { waiting: 'Waiting for approval', approved: 'Approved', rejected: 'Rejected' }[r.status]),
      decide && r.status === 'waiting' && [act('Approve', { primary: true, ask: `The BOQ, the buying limits and the budget change by ${sign(r.impact_paise)}.`, run: () => post(`costing/revisions/${r.id}/decision`, { approve: true }), done: 'Approved.' }), act('Reject', { danger: true, fields: [reason()], run: (v) => post(`costing/revisions/${r.id}/decision`, { approve: false, ...v }), done: 'Rejected.' })],
      r.document_id && act('Open the file', { run: async () => download((await get(`costing/documents/${r.document_id}/link`)).url), done: 'Opened.' })]))) : h('p.empty', null, 'The BOQ has not changed since the project was made.')];
}));
const both = (c, show) => (c.old && c.new && show(c.old) !== show(c.new) ? `${show(c.old)} → ${show(c.new)}` : show(c.new ?? c.old));

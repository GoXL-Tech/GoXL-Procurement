/* The site's side of a project: its schedule, and the work done that the client is billed for. */
import { del, download, get, patch, post, put, upload } from '../api.js';
import { can } from '../me.js';
import { act, badge, boxes, card, changed, filters, h, link, loaded, muted, page, table, tabs, toast } from '../ui.js';
import { date, human, money, month, number, short, today } from '../format.js';
import { chart } from '../charts.js';
import { forProject } from './common.js';
import { paged, pct, withBoq } from './cost.js';

const meter = (percent) => h('span.meter', null, h('i', { style: `width:${Math.min(100, Number(percent) || 0)}%` }));
const openFile = async (path) => { const { url } = await get(path); download(url); };
const fileButton = (path) => act('Open the file', { run: () => openFile(path), after: () => {} });
/** A place to drop or choose one file. `read` gets the file; a refusal is shown under it. */
export function dropFile(id, title, note, accept, read) {
  const input = h('input', { type: 'file', accept, hidden: true, 'aria-label': title });
  const say = h('p.formError', { role: 'alert', hidden: true });
  const head = h('b', null, title);
  const drop = h('button.drop', { id, type: 'button', onclick: () => input.click() }, head, h('span', null, note));
  const take = async (file) => {
    input.value = '';
    if (!file) return;
    Object.assign(say, { hidden: true }); drop.disabled = true; head.textContent = `Reading ${file.name}…`;
    try { await read(file); } catch (err) {
      if (err.status === undefined) console.error(err);
      Object.assign(say, { hidden: false, textContent: err.status === undefined ? 'This file could not be read.' : err.message });
    }
    drop.disabled = false; head.textContent = title;
  };
  input.addEventListener('change', () => take(input.files[0]));
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); take(e.dataTransfer.files[0]); });
  return [drop, input, say];
}

/* ---------- Work done and client billing ---------- */

const BILL = { submitted: ['pending', 'With the client'], certified: ['submitted', 'Certified'], paid: ['paid', 'Received'] };

export const clientBill = (route) => page('Work Done & Client Billing', 'Enter the work finished at site. The running bill for your client is made from it.', null, withBoq(route, async (p) => {
  const c = await get(`client-billing/projects/${p.id}`);
  const may = can('client_billing.manage');
  const next = c.next_bill.value_paise;
  const made = h('div');
  return [
    boxes([['Value of the contract', short(c.contract_paise)], ['Work done', short(c.done_paise), { note: `${pct(c.done_percent)} of the contract`, tone: 'em', icon: 'check' }],
      ['Billed so far', short(c.billed_paise), { note: `${short(c.certified_paise)} certified` }], ['Received', short(c.received_paise), { icon: 'wallet' }],
      ['Ready to bill', short(next), { note: next ? `${short(c.next_bill.payable_paise)} after ${pct(c.retention_percent)} retention` : 'No new work entered', tone: next ? 'amb' : '' }]]),
    h('div.grid21', null, workDone(route, c, may), costSoFar(c)),
    may && card('Running bill for the client', [
      h('div.formActs', null, act('Raise the next bill', { primary: true, ask: `Bill ${money(next)} for the work done since the last bill. After retention your client pays ${money(c.next_bill.payable_paise)}.`, submit: 'Raise the bill',
        fields: [{ name: 'bill_date', type: 'date', required: true, value: today() }], run: (v) => post(`client-billing/projects/${p.id}/bills`, v), done: 'The bill is ready.' }),
      act('Excel format for your own bill', { run: async () => download(`client-billing/projects/${p.id}/format.xlsx`), after: () => {} })),
      dropFile('bDrop', 'Or drop the bill you made yourself', 'Excel or CSV is checked line by line against the BOQ. A PDF is kept with the value you enter.', '.xlsx,.csv,.pdf',
        async (file) => { made.replaceChildren(await ownBill(p, c, file, {}, made)); made.scrollIntoView({ block: 'start' }); }), made]),
    card('Bills', await table(c.bills, [['name', 'Bill'], ['bill_number', 'Your number'], 'bill_date', ['value_paise', 'Value'], ['certified_paise', 'Certified'], ['payable_paise', 'Client pays'],
      ['Status', (b) => badge(...BILL[b.status])], ['To check', (b) => (b.to_check ? `${b.to_check} lines` : '—')]], {
      empty: 'No bill yet. Enter the work done, then raise the first one.', open: (b) => route.link({ bill: b.id }), acts: (b) => [
        may && b.status === 'submitted' && act('Certified', { title: `${b.name} certified by the client`, submit: 'Save', fields: [{ name: 'certified_paise', label: 'Amount certified (₹)', type: 'money', required: true, value: b.value_paise }], run: (v) => post(`client-billing/bills/${b.id}/status`, { status: 'certified', ...v }) }),
        may && b.status === 'certified' && act('Money received', { ask: `${money(b.payable_paise)} has come in for ${b.name}.`, submit: 'Received', run: () => post(`client-billing/bills/${b.id}/status`, { status: 'paid' }) }),
        b.document_id && fileButton(`client-billing/bills/${b.id}/file`),
        may && b.can_remove && act('Delete', { danger: true, ask: `Delete ${b.name}? Its quantities can then be billed again.`, run: () => del(`client-billing/bills/${b.id}`), done: 'Deleted.' })] })),
    route.params.get('bill') && loaded(() => oneBill(route, route.params.get('bill'))),
  ];
}));

function costSoFar(c) {
  const rows = [['Planned cost of this work', c.planned_cost_paise], ['of which labour', c.planned_labour_paise], ['Planned profit on it', c.profit_paise], c.ordered_paise !== null && ['Material ordered so far', c.ordered_paise]].filter(Boolean);
  return card('What this work should cost', h('dl.facts', null, rows.map(([name, v]) => h('div', null, h('dt', null, name), h('dd', null, money(v))))), null, 'from Cost & Margin');
}

function workDone(route, c, may) {
  const typed = new Map();
  const words = (route.params.get('q') ?? '').toLowerCase();
  const [shown, more] = paged(route, c.lines.filter((l) => `${l.code} ${l.name}`.toLowerCase().includes(words)));
  const button = h('button.btn.primary', { type: 'button', onclick: async () => {
    if (document.querySelector('.qty[aria-invalid=true]')) { toast('Correct the quantity marked in red first.', true); return; }
    if (!typed.size) { toast('Nothing has changed yet.'); return; }
    button.disabled = true;
    try {
      await put(`client-billing/projects/${c.project.id}/work`, { lines: [...typed].map(([line_id, done]) => ({ line_id, done })) });
      changed('Work done saved.');
    } catch (err) { toast(err.status === undefined ? 'Something went wrong on this page.' : err.message, true); button.disabled = false; }
  } }, 'Save the work done');
  const box = (l) => h('input.qty', { type: 'text', inputMode: 'decimal', value: Number(l.done) ? String(Number(l.done)) : '', 'aria-label': `Done so far: ${l.name}`, oninput: (e) => {
    const v = e.target.value.trim().replaceAll(',', '') || '0';
    const good = /^\d+(\.\d{1,3})?$/.test(v);
    e.target.setAttribute('aria-invalid', String(!good));
    if (good && Number(v) !== Number(l.done)) typed.set(l.id, v); else typed.delete(l.id);
  } });
  return card('Work done so far', [filters(route, [['q', 'Find a line', 'text']]), loaded(() => table(shown, [['code', 'No.'], ['Work', (l) => [l.name, l.above_boq && h('small.warn', null, 'More than the BOQ: get the extra approved first')]], 'unit', ['quantity', 'In the BOQ'], ['billed', 'Billed'],
    ['Done so far', (l) => (may ? box(l) : number(l.done)), 'num'], ['done_paise', 'Value']])), more], may && button, 'total to date, not only this month');
}

async function ownBill(p, c, file, chosen, place) {
  const r = await upload(`client-billing/projects/${p.id}/bills/read`, { file, chosen: JSON.stringify(chosen) });
  const pick = (l) => h('select', { 'aria-label': `BOQ line for row ${l.row}`, onchange: async (e) => {
    e.target.disabled = true;
    try { place.replaceChildren(await ownBill(p, c, file, { ...chosen, [l.row]: e.target.value || null }, place)); } catch (err) { toast(err.message, true); e.target.disabled = false; }
  } }, h('option', { value: '' }, 'Not in the BOQ (extra)'), c.lines.map((x) => h('option', { value: x.id, selected: x.id === l.line_id }, `${x.code} ${x.name}`.slice(0, 70))));
  const record = act('Record this bill', { primary: true, submit: 'Record', ask: r.to_check ? `${r.to_check} lines still have a remark. You can record the bill and keep the remarks with it.` : undefined,
    fields: [{ name: 'bill_number', label: 'Your bill number', required: true }, { name: 'bill_date', type: 'date', required: true, value: today() }, !r.readable && { name: 'value_paise', label: 'Value of the bill (₹)', type: 'money', required: true }].filter(Boolean),
    run: (v) => upload(`client-billing/projects/${p.id}/bills/upload`, { file, chosen: JSON.stringify(chosen), ...v }), done: 'The bill is recorded.' });
  return h('div.sub', null, h('h3', null, r.filename), r.readable
    ? [muted(`${money(r.value_paise)} in ${r.lines.length} lines. ${r.to_check ? `${r.to_check} to check.` : 'Everything agrees with the BOQ.'}`), await table(r.lines, ['code', 'description', 'unit', 'quantity', 'rate_paise', 'value_paise', ['BOQ line', pick], ['Check', (l) => (l.checks.length ? l.checks.map((t) => h('small.warn', null, t)) : badge('ok', 'Agrees'))]])]
    : muted('The lines of this file cannot be read, so enter its value yourself. The file is kept with the bill.'), h('div.formActs', null, h('button.btn', { type: 'button', onclick: () => place.replaceChildren() }, 'Do not use it'), record));
}

async function oneBill(route, id) {
  const b = await get(`client-billing/bills/${id}`);
  const box = card(`${b.name} in detail`, await table(b.lines ?? [], [['code', 'No.'], 'description', 'unit', ['quantity', 'This bill'], ['rate_paise', 'Rate'], ['value_paise', 'Value'], ['Check', (l) => (l.checks?.length ? l.checks.join('. ') : '—')]], { empty: 'This bill was recorded with its value only.' }), link('Close', route.link({ bill: null }), '.btn'));
  setTimeout(() => box.scrollIntoView({ block: 'start' }));
  return box;
}

/* ---------- Project schedule ---------- */

const KINDS = [['boq', 'BOQ'], ['tender', 'Tender'], ['contract', 'Contract'], ['drawing', 'Drawing'], ['specification', 'Specification'], ['client_schedule', 'Client’s schedule'], ['other', 'Other']];
const WHERE = { done: ['completed', 'Done'], on_track: ['ok', 'On track'], behind: ['low', 'Slightly behind'], delayed: ['failed', 'Delayed'], not_due: ['plain', 'Not due yet'] };

export const schedule = (route) => page('Project Schedule', 'Drafted from the BOQ, corrected by you. Material, people and progress follow it.', null, Object.assign(forProject(route, async (p) => {
  const s = await get(`schedule/projects/${p.id}`, { as_of: route.params.get('as_of') });
  const may = can('schedule.manage');
  const url = `schedule/projects/${p.id}`;
  const again = act(s.drafted ? 'Draft again' : 'Draft the schedule', { primary: !s.drafted, danger: s.drafted, submit: 'Draft it',
    ask: s.drafted ? 'A new draft replaces every activity, the frozen baseline and the progress entered.' : `The ${s.lines} lines of ${s.from_boq ? 'the BOQ' : 'this project'} are put in the usual order of work. You then correct it.`,
    fields: [{ name: 'start_date', type: 'date', required: true, value: s.start_date }, { name: 'months', label: 'Duration in months', type: 'number', required: true, value: s.months }], run: (v) => post(`${url}/draft`, v), done: 'The schedule is drafted.' });
  const papers = ['docs', 'Documents', () => documents(s, url, may)];
  if (!s.drafted) {
    return [card('No schedule yet', s.lines ? muted(may ? 'Add the project’s documents if you have them, then draft the schedule. Dates and activities can all be changed later.' : 'The Project Manager or the Engineering Head drafts it.')
      : h('p.empty', null, 'This project has no BOQ and no approved items yet, so there is nothing to schedule.'), may && s.lines > 0 && again), tabs(route, [papers])];
  }
  return [
    boxes([['Starts', date(s.start_date), { icon: 'clock' }], ['Ends', date(s.finish), { icon: 'clock', note: s.days_over > 0 ? `${s.days_over} days after the contract date` : `Contract date ${date(s.contract_finish)}`, tone: s.days_over > 0 ? 'red' : 'em' }],
      ['Progress', pct(s.progress.actual_percent), { note: `${pct(s.progress.planned_percent)} planned by now`, tone: s.progress.actual_percent < s.progress.planned_percent ? 'amb' : 'em', icon: 'trend' }],
      ['Delayed activities', String(s.progress.delayed), { tone: s.progress.delayed ? 'red' : 'em', icon: 'alert' }], ['Baseline', s.baseline_at ? 'Frozen' : 'Not frozen', { note: s.baseline_at ? date(s.baseline_at) : 'Freeze it once the dates are agreed', icon: 'shield' }]]),
    tabs(route, [
      ['sched', 'Schedule', () => dates(s, url, may, again)],
      ['material', 'Material plan', () => materials(s)],
      ['man', 'Manpower and work orders', () => people(s)],
      ['progress', 'Progress', () => progress(route, s, url, may)],
      papers,
    ]),
  ];
}), { id: 'scProj' }));

const DAY_MS = 86400000;
const at = (text) => Date.parse(`${text}T00:00:00Z`);
/** Bars over the months: buying, delivery and site work, with today's line. */
function gantt(s) {
  const first = at(`${s.calendar[0]}-01`);
  const last = new Date(at(`${s.calendar.at(-1)}-01`)); last.setUTCMonth(last.getUTCMonth() + 1);
  const whole = last - first;
  const left = (text) => Math.min(100, Math.max(0, ((at(text) - first) / whole) * 100));
  const bar = (kind, [from, to], text) => left(to) > left(from) && h(`i.${kind}`, { style: `left:${left(from)}%;width:${left(to) - left(from)}%`, title: `${text}: ${date(from)} to ${date(to)}` });
  const now = today();
  const inside = at(now) >= first && at(now) < +last;
  return h('div.scroll', null, h('div.gantt', { role: 'img', 'aria-label': 'Activities over the months. The table below has the same dates.' },
    h('div.g-row.g-head', null, h('span', null, 'Activity'), h('div', null, s.calendar.map((m) => h('small', { style: `flex:${new Date(Date.UTC(m.slice(0, 4), m.slice(5), 0)).getUTCDate()}` }, month(m))))),
    s.activities.map((a) => h('div.g-row', null, h('span', { title: a.name }, a.name), h('div', null,
      a.buy && bar('buy', a.buy, 'Buying'), a.deliver && bar('ship', a.deliver, 'Delivery'),
      a.milestone ? h('i.mile', { style: `left:${left(a.finish)}%`, title: `${a.name}: ${date(a.finish)}` }) : bar(a.state === 'delayed' ? 'work.late' : 'work', [a.start, a.finish], `${a.name}, ${a.percent}% done`),
      !a.milestone && a.percent > 0 && h('i.did', { style: `left:${left(a.start)}%;width:${((left(a.finish) - left(a.start)) * a.percent) / 100}%` }),
      s.baseline_at && !a.milestone && h('i.base', { style: `left:${left(a.baseline_start)}%;width:${Math.max(0, left(a.baseline_finish) - left(a.baseline_start))}%`, title: `Baseline: ${date(a.baseline_start)} to ${date(a.baseline_finish)}` }),
      inside && h('i.now', { style: `left:${left(now)}%` }))))),
  h('p.g-key', null, [['buy', 'Buying'], ['ship', 'Delivery'], ['work', 'Work at site'], ['did', 'Done'], s.baseline_at && ['base', 'Baseline'], inside && ['now', 'Today']].filter(Boolean).map(([k, text]) => h('span', null, h(`i.${k}`), text))));
}

async function dates(s, url, may, again) {
  const names = new Map(s.activities.map((a) => [a.id, a.name]));
  const edit = (a) => act('Edit', { title: a.name, submit: 'Save', fields: [
    { name: 'name', required: true, value: a.name, wide: true }, { name: 'start', label: 'Starts', type: 'date', required: true, value: a.start }, { name: 'days', label: 'Days', type: 'number', required: true, value: a.days },
    { name: 'follows', label: 'Comes after', type: 'select', value: a.follows, options: a.may_follow.map((id) => [id, names.get(id)]), help: 'It moves when that activity moves.' },
    !a.milestone && { name: 'gangs', label: 'Gangs', type: 'number', value: a.gangs, help: `One gang: ${a.gang.map((g) => `${g.people} ${g.trade}`).join(', ')}` }].filter(Boolean),
  run: (v) => {
    const now = { name: a.name, start: a.start, days: a.days, follows: a.follows, gangs: a.gangs };
    return patch(`${url}/activities/${a.id}`, Object.fromEntries(Object.entries(v).filter(([k, x]) => x !== now[k] && (k === 'follows' || x !== null))));
  } });
  return [
    s.advice.length > 0 && card('Look at this', h('ul.list', null, s.advice.map((a) => h('li', null, a.tone === 'warn' ? h('b', null, a.text) : a.text))), null, 'worked out from the schedule'),
    card('Activities over time', gantt(s), [
      may && act('Freeze the baseline', { primary: !s.baseline_at, submit: 'Freeze', ask: `${s.baseline_at ? 'Today’s dates replace the frozen ones. ' : ''}Progress is measured against these dates, and the procurement plan takes its dates from them.`, run: () => post(`${url}/baseline`),
        after: (r) => changed(r.buying_dates === null ? 'The baseline is frozen.' : `The baseline is frozen and ${r.buying_dates} materials have their buying dates.${r.buying_dates < r.items ? ` ${r.items - r.buying_dates} are not in this project’s Material Master yet.` : ''}`) }),
      may && act('Change start or duration', { submit: 'Save', ask: 'Every activity moves with it.', fields: [{ name: 'start_date', type: 'date', required: true, value: s.start_date }, { name: 'months', label: 'Duration in months', type: 'number', required: true, value: s.months }], run: (v) => patch(url, v) }),
      act('Download Excel', { run: async () => download(`${url}/schedule.xlsx`), after: () => {} })]),
    card('Activities', await table(s.activities, [['Activity', (a) => [a.name, a.follows && h('small', null, ` after ${names.get(a.follows)}`)]], ['start', 'Starts'], 'days', ['finish', 'Ends'], ['BOQ lines', (a) => a.lines || '—', 'num'], ['value_paise', 'Value'], ['Order by', (a) => (a.buy ? date(a.buy[0]) : '—')], ['People', (a) => a.people || '—', 'num']], {
      acts: (a) => may && [edit(a), !a.lines && act('Remove', { danger: true, ask: `Take ${a.name} off the schedule?`, run: () => del(`${url}/activities/${a.id}`), done: 'Removed.' })] }),
    may && [act('Add an activity', { fields: [{ name: 'name', required: true, wide: true }, { name: 'start', label: 'Starts', type: 'date', required: true, value: s.start_date }, { name: 'days', label: 'Days', type: 'number', required: true, value: 30 }], run: (v) => post(`${url}/activities`, v), done: 'Added.' }), again]),
  ];
}

const perMonth = (s, get) => s.calendar.map((m, i) => [month(m), (r) => { const v = get(r)[i]; return v ? number(v) : '·'; }, 'num']);
async function materials(s) {
  const early = (m) => m.order_by < today();
  return [
    card('Material needed each month', await table(s.materials, [['Material', (m) => [m.description, m.consumable && h('small', null, ' consumable')]], 'unit', ['Total', (m) => number(Number(m.total).toFixed(1)), 'num'], ['Order by', (m) => [date(m.order_by), early(m) && h('small.warn', null, 'This date has passed')]], ['lead_days', 'Delivery days'], ...perMonth(s, (m) => m.by_month)],
      { empty: 'No material is worked out for these lines.' }), null, 'from the BOQ and the norms'),
    card('Work planned each month', await table(s.work, [['activity', 'Activity'], 'unit', ['Total', (w) => number(w.total), 'num'], ...perMonth(s, (w) => w.by_month)])),
    card('Value of the work each month', chart({ kind: 'bar', money: true, labels: s.calendar.map(month), sets: [{ name: 'Value', values: s.value_by_month }] })),
  ];
}

async function people(s) {
  const total = s.calendar.map((_, i) => s.manpower.reduce((sum, r) => sum + r.by_month[i], 0));
  return [
    card('People on site each month', [chart({ kind: 'bar', labels: s.calendar.map(month), sets: [{ name: 'People', values: total }] }), await table(s.manpower, [['trade', 'Trade'], ...perMonth(s, (r) => r.by_month)])], null, 'average on site'),
    card('Work orders to place', await table(s.orders, [['issue_by', 'Issue by'], ['activity', 'Work'], ['Kind', (o) => (o.kind === 'labour' ? 'Labour' : 'Subcontract')], ['lines', 'BOQ lines', 'num'], ['value_paise', 'Estimated value'], ['from', 'From'], ['to', 'To'], ['people', 'People', 'num']], { empty: 'No labour or subcontract in this BOQ.' }), can('service_orders.create') && link('Open Service Orders', '#/services', '.btn')),
  ];
}

async function progress(route, s, url, may) {
  return card('Planned against actual', [filters(route, [['as_of', 'As on', 'date', s.as_of]]), await table(s.activities, [['name', 'Activity'], ['baseline_finish', s.baseline_at ? 'Baseline end' : 'Planned end'], ['Planned', (a) => pct(a.planned_percent), 'num'], ['Done', (a) => [pct(a.percent), meter(a.percent)], 'num'],
    ['started_on', 'Started'], ['forecast_finish', 'Likely end'], ['Status', (a) => badge(...WHERE[a.state])]], {
    acts: (a) => may && act('Update', { title: a.name, submit: 'Save', fields: [{ name: 'percent', label: 'Done so far (%)', type: 'number', required: true, value: a.percent }, { name: 'started_on', label: 'Started on', type: 'date', value: a.started_on }], run: (v) => patch(`${url}/activities/${a.id}`, v) }) }), h('small.muted', null, 'The likely end assumes that the work goes on at the speed it has had so far.')]);
}

async function documents(s, url, may) {
  return [may && card('Add a document', dropFile('docDrop', 'Drop a document here, or click to choose', 'Contract, tender, drawings, specifications. Time limits are read from PDF and Word files.', '.pdf,.docx,.xlsx,.csv,.txt,.png,.jpg,.jpeg', async (file) => { await upload(`${url}/documents`, { file }); changed('The document is added.'); })),
    card('Documents', await table(s.documents, [['filename', 'File'], ['Revision', (d) => `R${d.revision}`], ['Kind', (d) => KINDS.find(([k]) => k === d.kind)?.[1] ?? human(d.kind)],
      ['What was found', (d) => [h('div', null, d.read_note), d.limits.map((l, i) => h('div.row', null, h('small', null, l.label), l.added ? badge('ok', 'On the schedule') : may && s.drafted && act('Add as milestone', { run: () => post(`schedule/documents/${d.id}/limits/${i}/milestone`), done: 'Added to the schedule.' })))]], ['added_by', 'By'], ['added_at', 'When']], {
      empty: 'No document yet.', acts: (d) => [fileButton(`schedule/documents/${d.id}/link`), may && act('Kind', { title: d.filename, submit: 'Save', fields: [{ name: 'kind', type: 'select', required: true, options: KINDS, value: d.kind }], run: (v) => patch(`schedule/documents/${d.id}`, v) }),
        may && act('Delete', { danger: true, ask: `Delete ${d.filename}?`, run: () => del(`schedule/documents/${d.id}`), done: 'Deleted.' })] }))];
}

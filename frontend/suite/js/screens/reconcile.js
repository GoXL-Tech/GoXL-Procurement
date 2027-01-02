/* Material Reconciliation: what the BOQ work should use, against what was ordered, received
 * and used. Progress and use are typed straight into the table and saved together. */
import { get, put } from '../api.js';
import { can } from '../me.js';
import { badge, boxes, card, changed, filters, h, loaded, page, table, toast } from '../ui.js';
import { number } from '../format.js';
import { paged, withBoq } from './cost.js';

const KIND = { material: 'Main material', consumable: 'Consumable', free_issue: 'Supplied by the client' };
const RESULT = [['excess', 'Excess use'], ['over_ordered', 'Ordered above BOQ need'], ['under', 'Used less'], ['matches', 'Matches'], ['no_progress', 'No progress yet']];
const WRONG = { percent: 'Enter a number from 0 to 100, with at most 2 decimals.', quantity: 'Enter a number from 0, with at most 3 decimals.' };

export const reconcile = (route) => page('Material Reconciliation', 'What the BOQ work should use, against what was ordered, received and used.', null, withBoq(route, async (p) => {
  const url = `reconciliation/projects/${p.id}`;
  const r = await get(url);
  const n = r.counts;
  return [
    boxes([['Used too much', String(n.excess), { icon: 'alert', tone: n.excess ? 'red' : 'em', note: 'more than 3% above the norm' }],
      ['Ordered above BOQ need', String(n.over_ordered), { icon: 'box', tone: n.over_ordered ? 'red' : 'em' }],
      ['Used less', String(n.under), { icon: 'trend', tone: n.under ? 'amb' : '', note: 'more than 3% below the norm' }],
      ['Matches', String(n.matches), { icon: 'check', tone: 'em', note: `${n.no_progress} with no progress yet` }]]),
    h('p.notice.info', null, 'Enter how far the work is and how much was used. Use more than 3% above the norm is marked.'),
    materials(route, r, url),
  ];
}, 'reconciliation/projects'));

function materials(route, r, url) {
  const may = can('reconciliation.record');
  const typed = new Map();                         // material -> the figures that were changed
  const words = (route.params.get('q') ?? '').toLowerCase();
  const result = route.params.get('result');
  const [shown, more] = paged(route, r.materials.filter((m) => `${m.code ?? ''} ${m.name}`.toLowerCase().includes(words) && (!result || (result === 'over_ordered' ? m.over_ordered : m.result === result))));
  const save = h('button.btn.primary', { type: 'button', onclick: async () => {
    if (document.querySelector('#main .qty[aria-invalid=true]')) { toast('Correct the figure marked in red first.', true); return; }
    if (!typed.size) { toast('Nothing has changed yet.'); return; }
    save.disabled = true;
    try {
      await put(url, { materials: [...typed].map(([key, figures]) => ({ key, ...figures })) });
      changed('Saved.');
    } catch (err) { toast(err.status === undefined ? 'Something went wrong on this page.' : err.message, true); save.disabled = false; }
  } }, 'Save');
  const box = (m, field, name, kind) => h('input.qty', { type: 'text', inputMode: 'decimal', value: Number(m[field]) ? m[field] : '', 'aria-label': `${name}: ${m.name}`, oninput: (e) => {
    const v = e.target.value.trim().replaceAll(',', '') || '0';
    const good = kind === 'percent' ? /^\d{1,3}(\.\d{1,2})?$/.test(v) && Number(v) <= 100 : /^\d{1,12}(\.\d{1,3})?$/.test(v);
    e.target.setAttribute('aria-invalid', String(!good));
    e.target.title = good ? '' : WRONG[kind];
    const mine = typed.get(m.key) ?? {};
    if (good && Number(v) !== Number(m[field])) mine[field] = v; else delete mine[field];
    if (Object.keys(mine).length) typed.set(m.key, mine); else typed.delete(m.key);
  } });
  const quantity = (v) => (v === null ? '—' : number(v));
  return card('Materials and consumables', [
    filters(route, [['q', 'Find a material', 'text'], ['result', 'Result', RESULT]]),
    loaded(() => table(shown, [
      ['Material', (m) => [m.name, h('small', null, [m.code, KIND[m.kind]].filter(Boolean).join(' · '))]], 'unit',
      ['BOQ needs', (m) => number(m.needed), 'num'],
      r.ordered_known && ['Ordered', (m) => quantity(m.ordered), 'num'],
      ['Received', (m) => (may && m.kind === 'free_issue' ? box(m, 'received', 'Received', 'quantity') : quantity(m.received)), 'num'],
      ['Work done %', (m) => (may ? box(m, 'done_percent', 'Work done %', 'percent') : number(m.done_percent)), 'num'],
      ['Should have used', (m) => number(m.should_use), 'num'],
      ['Actually used', (m) => (may ? box(m, 'used', 'Actually used', 'quantity') : number(m.used)), 'num'],
      ['Result', verdict],
    ], { empty: r.materials.length ? 'No material matches.' : 'This BOQ has no material to reconcile.' })), more], may && save);
}

function verdict(m) {
  const away = number(String(Math.abs(Number(m.difference))));
  const said = { excess: ['rejected', `Excess use ${away} ${m.unit}`], under: ['pending', `Under by ${away} ${m.unit}`], matches: ['approved', 'Matches'], no_progress: ['draft', 'No progress yet'] }[m.result];
  return [badge(...said), m.over_ordered && badge('rejected', 'Ordered above BOQ need')];
}

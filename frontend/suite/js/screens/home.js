/* Start here: the way from a BOQ to a paid bill, and what waits for this person. The figures
 * are the back end's; a step without a back end yet says so and shows none. */
import { get } from '../api.js';
import { icon } from '../icons.js';
import { me } from '../me.js';
import { card, h } from '../ui.js';
import { isPreview } from './preview.js';

const STEPS = [
  ['boq', 'Add your BOQ', 'Upload a tender or BOQ and check what was read'],
  ['costing', 'Protect the margin', 'See cost, profit and the most you can pay'],
  ['rules', 'Agree your rules', 'Wastage, rate limits, preferred vendors'],
  ['requisitions', 'Ask for material', 'Site or department raises a requisition', 'open requisitions'],
  ['rfq', 'Get quotes', 'Send an RFQ to matched vendors', 'RFQs open'],
  ['comparison', 'Compare quotes', 'Pick the best landed rate', 'ready to compare'],
  ['approvals', 'Approve', 'The right people sign off', 'in approval'],
  ['orders', 'Order and receive', 'Release the PO and record delivery', 'orders in progress'],
  ['payables', 'Pay the bill', 'Match order, delivery and invoice', 'bills not paid'],
];
/* The steps each designation follows, as in the final design. One not listed here follows
 * every step it may open; whoever holds two follows both. */
const FOLLOWS = {
  ceo: ['costing', 'requisitions', 'rfq', 'approvals', 'orders', 'payables'],
  procurement_manager: ['costing', 'rules', 'requisitions', 'rfq', 'comparison', 'approvals', 'orders', 'payables'],
  procurement_officer: ['rules', 'requisitions', 'rfq', 'comparison', 'orders'],
  engineering_head: ['costing', 'rules', 'requisitions', 'comparison', 'approvals', 'orders'],
  accounts_finance: ['costing', 'requisitions', 'rfq', 'approvals', 'orders', 'payables'],
  project_manager: ['costing', 'rules', 'requisitions', 'approvals', 'orders', 'payables'],
  engineer_in_charge: ['rules', 'requisitions', 'comparison', 'approvals', 'orders'],
  store_manager: ['rules', 'requisitions', 'orders'],
  store_in_charge: ['rules', 'orders'],
  department_head: ['requisitions', 'orders'],
};
const follows = (id) => me.access.roles.some(({ code }) => !FOLLOWS[code] || FOLLOWS[code].includes(id));

/** `open(id)`: may this person open that screen? `tour()`: starts the walk through the app. */
export const home = (open, tour) => async (route) => {
  const { steps: found } = await get('analytics/start', { project_id: route.params.get('project_id') ?? undefined });
  // A project manager sees the bills of their projects among the orders, not the company's ledger.
  const place = (id) => (id === 'payables' && !open(id) && open('orders') ? 'orders?tab=invoices' : id);
  const steps = STEPS.filter(([id, , , what]) => follows(id) && open(place(id).split('?')[0]) && (isPreview(id) || found[id] || !what));
  const todo = steps.filter(([id]) => found[id]?.waiting > 0);
  const next = todo[0];
  const lower = (text) => text[0].toLowerCase() + text.slice(1);
  return [
    h('div.hello', null,
      h('div', null, h('h1', null, `Hello, ${(me.access.full_name ?? '').split(' ')[0]}`),
        h('p', null, next ? ['Your next step is ', h('b', null, lower(next[1])), '.'] : 'Nothing is waiting for you right now.')),
      h('div.acts', null, next && h('a.btn.em.big', { href: `#/${place(next[0])}` }, next[1]), h('button.btn.big', { type: 'button', onclick: tour }, 'Show me around'))),
    h('div.grid21', null,
      Object.assign(card('From BOQ to payment', h('ol.flow', null, steps.map(([id, title, note, what], i) => h(`li${id === next?.[0] ? '.next' : ''}`, null,
        h('a', { href: `#/${place(id)}` }, h('span.n', null, String(i + 1)), h('span.t', null, h('b', null, title), h('small', null, note)),
          h('span.c', null, isPreview(id) ? h('small', null, 'preview') : what && [h('b', null, String(found[id].open)), h('small', null, what)])))))), { id: 'journey' }),
      Object.assign(card('Waiting for you', todo.length ? h('div.waits', null, todo.map(([id, title]) => h('a', { href: `#/${place(id)}` }, h('b', null, String(found[id].waiting)), h('span', null, title))))
        : h('p.empty', null, icon('check'), ' You are all caught up.')), { id: 'waiting' })),
  ];
};

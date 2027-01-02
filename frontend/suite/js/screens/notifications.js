/* Notification Center, as in the final design, with the person's own alerts as its last tab.
 * Only alerts inside the app are really delivered: e-mail, SMS and WhatsApp are not connected,
 * and the page says so instead of calling them sent. */
import { get, post, put } from '../api.js';
import { icon } from '../icons.js';
import { can, has, me } from '../me.js';
import { act, badge, boxes, card, filters, h, link, maybe, muted, page, report, table, tabs, toast, changed } from '../ui.js';
import { date, human, number } from '../format.js';

const CHANNEL = { inapp: ['In-app', 'bell'], email: ['E-mail', 'mail'], sms: ['SMS', 'send'], whatsapp: ['WhatsApp', 'send'] };
const PRIORITY = { high: 'bad', medium: 'wait', low: 'note' };
const clock = (at) => new Date(at).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' });

/* ---------- where an alert leads ---------- */

/** The back end names the record; the screen that shows it is known here. */
const PLACES = [[/^\/approvals\/(.+)/, 'approvals', '#/approvals/$1'], [/^\/purchase-orders\/(.+)/, 'orders', '#/orders/$1'],
  [/^\/invoices\/me/, 'myinvoices', '#/myinvoices'], [/^\/invoices\/(.+)/, 'orders', '#/orders/invoice/$1'], [/^\/quotations\/(.+)/, 'comparison', '#/comparison/$1'],
  [/^\/rfq\/(.+)/, 'rfq', '#/rfq/$1'], [/^\/rfq$/, 'rfq', '#/rfq'], [/^\/service-orders\/(.+)/, 'services', '#/services/$1'], [/^\/negotiations\/me/, 'bids', '#/bids'],
  [/^\/negotiations\/(.+)/, 'negotiation', '#/negotiation/$1'], [/^\/bulk-orders\/(.+)/, 'bulk', '#/bulk/$1'], [/^\/bulk-orders/, 'bulk', '#/bulk'], [/^\/payables\/(.+)/, 'payables', '#/payables/$1'], [/^\/payables$/, 'payables', '#/payables'],
  [/^\/gst\/me/, 'mymoney', '#/mymoney'], [/^\/gst$/, 'gst', '#/gst'], [/^\/inventory/, 'inventory', '#/inventory?tab=stock'], [/^\/planner/, 'planner', '#/planner'], [/^\/requisitions/, 'requisitions', '#/requisitions'],
  [/^\/portal\/rfqs\/(.+)/, 'rfqs', '#/rfqs/$1'], [/^\/portal\/purchase-orders\/(.+)/, 'myorders', '#/myorders/$1'], [/^\/portal\/service-orders\/(.+)/, 'work', '#/work/$1'], [/^\/portal\/documents/, 'papers', '#/papers']];
/** For alerts that name no record: the screen their kind belongs to. */
const KINDS = { bill_due: 'payables', bill_overdue: 'payables', low_stock: 'inventory', po_ack: 'orders', delivery: 'orders', rfq_deadline: 'rfq', invoice_issue: 'orders', gst_risk: 'gst', approval: 'approvals', bulk_expiry: 'bulk' };
let opens = () => true;
/** app.js says which screens this person has; an alert about any other opens this one. */
export const screensOpen = (fn) => { opens = fn; };
export function placeOf(n) {
  const found = PLACES.find(([test, screen]) => test.test(n.link_path ?? '') && opens(screen));
  if (found) return n.link_path.replace(found[0], found[2]);
  const screen = KINDS[n.event_type];
  return screen && opens(screen) ? `#/${screen}` : '#/notifications?tab=mine';
}

/* ---------- the bell ---------- */

const ICON = { to_procure: 'clock', approvals: 'check', requisitions: 'file', quotes: 'scale', acknowledge: 'receipt', invoices: 'wallet', delivery: 'truck' };
/** What waits now: from the records where the company has that, else the unread alerts. */
export async function waiting(project_id) {
  if (me.access.org_kind === 'buyer' && has('analytics.dashboard')) {
    const found = await get('analytics/bell', { project_id });
    return { count: found.count, items: found.items.map((n) => ({ ...n, icon: ICON[n.kind] ?? 'bell' })) };
  }
  const { items, unread } = await get('notifications', { limit: 8, unread_only: true });
  return { count: unread, items: items.map((n) => ({ ...n, about: n.body, icon: 'bell' })) };
}
export const SHOWN = 8;
export const alertLine = (n) => h('a.it', { href: placeOf(n) }, icon(n.finished ? 'check' : n.icon), h('div', null, h('b', null, n.title), n.finished && badge('completed', 'Done'), h('span.muted', null, n.about ?? '')));

/* ---------- the page ---------- */

const channels = (list) => h('span.chan', null, list.map((c) => h('span', null, icon(CHANNEL[c]?.[1] ?? 'bell'), ` ${CHANNEL[c]?.[0] ?? human(c)}`)));
const event = (name, title, to) => [h('b', null, name), h('div.sm', null, to ? link(title, to) : title)];
const sendThem = (body, none) => async () => {
  const { sent: n } = await post('notifications/events/send', body);
  changed(n ? `${number(n)} alert${n === 1 ? '' : 's'} sent inside the app.` : none);
};

async function upcoming(route) {
  const send = can('notifications.send');
  const rows = await get('notifications/events');
  return card('Events that need a reminder', await table(rows, [
    ['Event', (e) => event(e.label, e.title, e.link_path && placeOf({ ...e, event_type: e.kind }))],
    ['To', (e) => h('span.to', null, e.recipients.map((r) => badge('note', r.name ?? human(r.id))))],
    ['Channels', (e) => channels(e.channels)], ['Priority', (e) => h(`span.badge.${PRIORITY[e.priority]}`, null, human(e.priority))],
    ['Due / since', (e) => (e.due_date ? date(e.due_date) : '—')],
    ['Message', (e) => h('span.sm', null, e.message, e.project && !e.message.includes(e.project) && ` Project: ${e.project}.`)],
  ], { empty: 'Nothing needs a reminder. Everything is on track.', acts: (e) => send && act('Send', { run: sendThem({ keys: [e.key] }, 'This reminder has already gone out today.'), after: () => {} }) }),
  send && rows.length > 0 && act('Send all reminders', { primary: true, ask: `Send all ${rows.length} reminders now? One that already went out today is not sent again.`, submit: 'Send all', run: sendThem({}, 'All of these have already gone out today.'), after: () => {} }),
  `${rows.length} open · read live from bills, RFQs, orders, approvals, stock and bulk orders`);
}

const STATUS = { sent: ['Sent', 'good'], pending_provider: ['Not sent – not connected', 'note'], failed: ['Not delivered', 'bad'] };
/** One row a person, with every channel the company asked for. */
function joined(rows) {
  const seen = new Map();
  for (const r of rows) {
    const key = [r.event_key, r.recipient.kind, r.recipient.id, r.sent_on].join('|');
    const one = seen.get(key) ?? { ...r, went: [], not: [] };
    one[r.status === 'sent' ? 'went' : 'not'].push(r);
    seen.set(key, one);
  }
  return [...seen.values()];
}
async function log(route) {
  const q = (name) => route.params.get(name);
  const { events } = await get('notifications/rules/options');
  const before = q('after')?.split('|') ?? [];
  const found = await get('notifications/deliveries', { limit: 200, kind: q('kind'), status: q('status'), date_from: q('from'), date_to: q('to'), before: before[0], before_id: before[1] });
  const state = (r) => (r.went.length ? STATUS.sent : STATUS[r.not.some((n) => n.status === 'failed') ? 'failed' : 'pending_provider']);
  return [filters(route, [['kind', 'Event', events.map((e) => [e.id, e.label])], ['status', 'Status', Object.entries(STATUS).map(([k, [text]]) => [k, text])], ['from', 'From', 'date'], ['to', 'To', 'date']]),
    card('What was sent', await table(joined(found.items), [
      ['Sent', (r) => clock(r.sent_at)], ['Event', (r) => event(r.event_label, r.title)],
      ['Recipient', (r) => [r.recipient.name ?? human(r.recipient.id), h('div.sm', null, { user: 'Person', role: 'Team', vendor: 'Vendor' }[r.recipient.kind])]],
      ['Channels', (r) => channels((r.went.length ? r.went : r.not).map((d) => d.channel))], ['Message', (r) => h('span.sm', null, r.message)],
      ['Status', (r) => { const [text, colour] = state(r); return h(`span.badge.${colour}`, null, text); }],
    ], { empty: 'Nothing sent yet.' })),
    found.next && link('Older', route.link({ after: `${found.next.before}|${found.next.before_id}` }), '.btn')];
}

async function rules() {
  const admin = can('notifications.setup');
  const [now, may] = await Promise.all([get('notifications/rules'), get('notifications/rules/options')]);
  const tick = (group, id, text, on) => h('label.chk', null, h('input', { type: 'checkbox', name: group, value: id, checked: on, disabled: !admin }), ' ', text);
  const auto = tick('auto', 'on', h('span', null, h('b', null, 'Automatic reminders'), ' ', h('span.muted', null, '(every day at 9:00 in the morning)')), now.auto_scan);
  const form = h('form', { onsubmit: async (e) => {
    e.preventDefault();
    const ticked = (group) => Object.fromEntries([...form.querySelectorAll(`[name=${group}]`)].map((i) => [i.value, i.checked]));
    const button = form.querySelector('.btn'); button.disabled = true;
    try {
      await put('notifications/rules', { events: ticked('events'), channels: ticked('channels'), auto_scan: ticked('auto').on,
        lead_days: Object.fromEntries([...form.querySelectorAll('[name=lead]')].map((i) => [i.dataset.id, Number(i.value)])) });
      changed('Reminder rules saved.');
    } catch (err) { report(err); } finally { button.disabled = false; }
  } }, h('div.rules', null,
    h('div', null, h('h3', null, 'Events to monitor'), may.events.map((e) => tick('events', e.id, e.label, now.events[e.id]))),
    h('div', null, h('h3', null, 'Channels'), may.channels.map((c) => tick('channels', c.id, `${c.label}${c.delivers ? '' : ' (not connected yet)'}`, now.channels[c.id])),
      h('h3', null, 'Lead times (days)'), h('div.leads', null, may.lead_days.map((l) => h('label', null, l.label, h('input', { type: 'number', name: 'lead', 'data-id': l.id, min: 0, max: may.max_lead_days, required: true, value: String(now.lead_days[l.id]), disabled: !admin })))),
      auto)),
  admin && h('button.btn.primary', { type: 'submit' }, 'Save rules'));
  return card('Reminder rules', form, null, admin ? 'Super Admin can change' : 'View only. The Super Admin controls these rules.');
}

async function mine(route) {
  const before = route.params.get('after')?.split('|') ?? [];
  const found = await get('notifications', { limit: 50, unread_only: route.params.get('only') === 'unread' || undefined, before: before[0], before_id: before[1] });
  return [filters(route, [['only', 'Show', [['unread', 'Not read yet']]]]),
    card('My alerts', await table(found.items, [
      ['When', (n) => clock(n.created_at)], ['Alert', (n) => [n.read ? link(n.title, placeOf(n)) : h('b', null, link(n.title, placeOf(n))), h('div.sm', null, n.body ?? '')]],
      ['State', (n) => (n.finished ? badge('completed', 'Done') : n.read ? badge('note', 'Read') : badge('pending', 'New'))],
    ], { empty: 'You are all caught up.', acts: (n) => !n.read && act('Mark as read', { run: () => post(`notifications/${n.id}/read`), done: 'Marked as read.' }) }),
    found.unread > 0 && act('Mark all as read', { run: () => post('notifications/read-all'), done: 'All marked as read.' }), `${number(found.unread)} not read yet`),
    found.next && link('Older', route.link({ after: `${found.next.before}|${found.next.before_id}` }), '.btn')];
}

export async function notifications(route) {
  if (me.access.org_kind !== 'buyer') return page('Notifications', 'Messages from the companies you work with.', null, await mine(route));
  const d = await get('notifications/dashboard');
  const own = maybe('notifications/summary').then((s) => s?.unread ?? null);
  const on = d.automatic_mode.running;
  return page('Notification Center', 'Automatic reminders for bills, RFQ deadlines, deliveries, approvals, PO acknowledgements and bulk orders – to vendors and internal teams.',
    can('notifications.send') && act('Check and send now', { run: sendThem({}, 'Checked. Everything has already gone out today.'), after: () => {} }),
    boxes([
      ['Events needing a reminder', number(d.events_needing_reminders), { icon: 'bell', tone: d.high_priority ? 'red' : 'em', note: `${d.high_priority} high priority` }],
      ['Sent today', number(d.sent_today), { icon: 'send', tone: 'em', note: 'alerts inside the app' }],
      ['Total sent', number(d.total_sent), { icon: 'mail', note: 'in the log' }],
      ['Automatic mode', on ? 'On' : 'Off', { icon: 'clock', tone: on ? 'em' : 'amb', note: on ? 'every day at 9:00 AM' : 'a person has to send' }],
    ]),
    tabs(route, [['upcoming', 'Upcoming events', () => upcoming(route), d.events_needing_reminders], ['log', 'Sent log', () => log(route), d.total_sent], ['rules', 'Rules', rules], ['mine', 'My alerts', () => mine(route), own]]));
}

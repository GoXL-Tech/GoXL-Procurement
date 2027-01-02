/* Small things several screens share. */
import { get, post } from '../api.js';
import { icon } from '../icons.js';
import { filters, h, loaded, muted } from '../ui.js';
import { pick, projects } from '../lookups.js';
import { codes } from '../me.js';
import { date, month, today } from '../format.js';

export const PRIORITY = ['critical', 'urgent', 'normal'];
export const MODES = [['neft', 'NEFT'], ['rtgs', 'RTGS'], ['imps', 'IMPS'], ['upi', 'UPI'], ['cheque', 'Cheque'], ['demand_draft', 'Demand draft']];
export const MODELS = [['epc', 'EPC'], ['civil_infrastructure', 'Civil & infrastructure'], ['manufacturing_capex', 'Manufacturing CAPEX'], ['other', 'Other']];

export const projectField = (more = {}) => ({ name: 'project_id', label: 'Project', type: 'select', options: pick.projects, required: true, ...more });
export const vendorField = (more = {}) => ({ name: 'vendor_org_id', label: 'Vendor', type: 'select', options: pick.vendors, required: true, ...more });
export const departmentField = (more = {}) => ({ name: 'department_id', label: 'Department', type: 'select', depends: 'project_id', options: (v) => pick.departments(v.project_id), ...more });
export const storeField = (more = {}) => ({ name: 'store_id', label: 'Store', type: 'select', depends: 'project_id', options: (v) => pick.stores(v.project_id), ...more });
export const reason = (required = true, text = 'Reason') => ({ name: 'reason', label: text, type: 'area', required });
export const payFields = () => [
  { name: 'paid_on', label: 'Paid on', type: 'date', required: true, value: today() },
  { name: 'mode', label: 'Mode', type: 'select', options: MODES, required: true },
  { name: 'utr', label: 'UTR / reference' },
];

/** The rows of the project chosen in the top bar, or all of them. */
export const within = (rows, route) => {
  const id = route.params.get('project_id');
  return id ? rows.filter((r) => (r.project_id ? r.project_id === id : r.project_code === codes.get(id))) : rows;
};

/** A page about one project: a chooser at the top, the first project when none is chosen. */
export function forProject(route, draw) {
  return loaded(async () => {
    const all = await projects();
    if (!all.length) return muted('No project here yet, or none you may see.');
    const id = route.params.get('project') ?? all[0].id;
    const chooser = filters(route, [['project', 'Project', pick.projects]]);
    if (!route.params.get('project')) {
      setTimeout(() => { const s = chooser.querySelector('select'); if (s) s.options[0].text = `${all[0].code} · ${all[0].name}`; });
    }
    return [chooser, loaded(() => draw(all.find((p) => p.id === id) ?? all[0]))];
  });
}
/** The figures on this page put into words, when somebody asks: each asking costs money. */
export function aiCard(title, path, hint) {
  const said = h('div', { 'aria-live': 'polite' }, muted(hint));
  const button = h('button.btn.ai', { type: 'button', onclick: async () => {
    button.disabled = true;
    said.replaceChildren(muted('Claude is reading the figures…'));
    try {
      const r = await post(path);
      said.replaceChildren(...(r.available
        ? [h('p', null, r.narrative), r.considerations.length > 0 && h('ul', null, r.considerations.map((c) => h('li', null, c))), h('small', null, `${r.note}${r.simulated ? ' (simulated, not AI)' : ''}`)]
        : [h('p', null, r.note || 'The AI gave no answer. Try again.')]).filter(Boolean));
    } catch (err) { said.replaceChildren(h('p', null, err.message)); }
    button.disabled = false;
  } }, icon('spark'), 'Explain with AI');
  return h('section.aicard', null, h('div.aihd', null, h('h2', null, icon('spark'), title), button), said);
}
/** One choice in the address, with no "All". */
export const choose = (route, name, text, options, now) => h('label', null, text, h('select', { onchange: (e) => { location.hash = route.link({ [name]: e.target.value }).slice(1); } },
  options.map(([v, t]) => h('option', { value: v, selected: String(v) === String(now ?? '') }, t))));
export const back = (text, href) => h('a.btn', { href }, `← ${text}`);
export const opt = (rows, value = 'code', name = 'name') => rows.map((r) => [r[value], r[name]]);

/** Rows of { name, parts: [[kind, from, to, text]] } over the months they cover; kinds: buy, ship, work. */
export function overTime(rows, keys) {
  const at = (text) => new Date(`${text.slice(0, 10)}T00:00:00Z`);
  const ends = rows.flatMap((r) => r.parts.flatMap(([, a, b]) => [a, b])).sort();
  const first = at(`${ends[0].slice(0, 7)}-01`);
  const last = at(`${ends.at(-1).slice(0, 7)}-01`); last.setUTCMonth(last.getUTCMonth() + 1);
  const left = (text) => ((at(text) - first) / (last - first)) * 100;
  const months = [];
  for (const m = new Date(first); m < last; m.setUTCMonth(m.getUTCMonth() + 1)) months.push(m.toISOString().slice(0, 7));
  const every = Math.ceil(months.length / 14);
  const now = today();
  const inside = at(now) >= first && at(now) < last;
  return [h('div.scroll', null, h('div.gantt', { role: 'img', 'aria-label': 'Dates over the months. The table has the same dates.' },
    h('div.g-row.g-head', null, h('span', null, 'Item'), h('div', null, months.map((m, i) => h('small', { style: 'flex:1' }, i % every ? '' : month(m))))),
    rows.map((r) => h('div.g-row', null, h('span', { title: r.name }, r.name), h('div', null,
      r.parts.map(([kind, from, to, text]) => h(`i.${kind}`, { style: `left:${left(from)}%;width:${Math.max(0.4, left(to) - left(from))}%`, title: `${text}: ${date(from)} to ${date(to)}` })),
      inside && h('i.now', { style: `left:${left(now)}%` })))))),
  h('p.g-key', null, [...keys, inside && ['now', 'Today']].filter(Boolean).map(([k, text]) => h('span', null, h(`i.${k}`), text)))];
}

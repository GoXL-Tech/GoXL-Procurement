import { get, put } from '../api.js';
import { can, has } from '../me.js';
import { names as namesIn, pick, projects } from '../lookups.js';
import { absent, act, anyTable, bars, boxes, card, details, h, link, maybe, muted, page, table, tabs } from '../ui.js';
import { date, human, isId, label, money, month, short, value } from '../format.js';
import { forProject } from './common.js';

const days = (key) => human(key.replace(/^(\d+)_(\d+)_days/, '$1–$2_days').replace(/^over_/, 'over_'));

/** One panel of the back end's answer, whatever it holds. */
async function panel(name, data) {
  if (data === null || typeof data !== 'object') return boxes([[label(name), value(name, data)]]);
  if (Array.isArray(data)) return list(data);
  const names = await projectNames();
  const parts = [];
  const flat = Object.entries(data).filter(([, v]) => v === null || typeof v !== 'object');
  if (flat.length) parts.push(boxes(flat.map(([k, v]) => [label(k), /_paise$/.test(k) ? short(v) : value(k, v)])));
  for (const [k, v] of Object.entries(data)) {
    if (!v || typeof v !== 'object') continue;
    const empty = Array.isArray(v) ? !v.length : !Object.keys(v).length;
    if (empty) continue;
    parts.push(h('h3', null, label(k)), Array.isArray(v) ? await list(v) : await map(k, v, name, names));
  }
  return parts;
}
async function projectNames() {
  const all = await projects();
  return new Map(all.flatMap((p) => [[p.id, p.code], [p.code, p.code]]));
}
/** { project: figure } or { project: { figures } } */
async function map(key, data, panelName, names) {
  const called = (k) => (isId(k) ? names.get(k) ?? 'A project you may not see' : names.get(k) ?? days(k));
  const entries = Object.entries(data);
  if (entries.every(([, v]) => v === null || typeof v !== 'object')) {
    const rupees = /_paise$/.test(key) || panelName === 'savings';
    return bars(entries.map(([k, v]) => ({ name: called(k), value: Number(v) || 0, text: rupees ? money(v) : value(key, v) })));
  }
  return anyTable(entries.map(([k, v]) => ({ [/project/.test(key) ? 'project' : 'item']: called(k), ...v })));
}
async function list(rows) {
  const first = rows[0] ?? {};
  const time = ['month', 'year', 'band', 'stage'].find((k) => k in first);
  const figure = Object.keys(first).find((k) => /_paise$/.test(k)) ?? Object.keys(first).find((k) => typeof first[k] === 'number' && k !== time);
  if (time && figure) {
    return bars(rows.map((r) => ({ name: time === 'month' ? month(r.month) : human(r[time]), value: r[figure] ?? 0, text: value(figure, r[figure]) })));
  }
  return anyTable(rows);
}

const VIEWS = ['management', 'procurement', 'engineering', 'finance'];
const TITLES = { spend: 'Invoiced and paid', committed: 'Orders placed', by_project: 'Project by project', past_purchases: 'Past purchases', approvals: 'Approvals' };
export const dashboard = (route) => page('Dashboard', 'Live figures from every module, for the projects you may see.', null,
  tabs(route, VIEWS.map((view) => [view, human(view), async () => {
    const d = await get('analytics/dashboard', { view });
    const single = Object.entries(d.panels).filter(([, v]) => v === null || typeof v !== 'object');
    const wide = new Set(['by_project', 'requisitions']);
    const panels = Object.entries(d.panels).filter(([, v]) => v && typeof v === 'object');
    return [
      boxes([['Projects in view', String(d.projects_in_scope)], ...single.map(([k, v]) => [label(k), value(k, v)])]),
      h('div.grid2', null, await Promise.all(panels.filter(([k]) => !wide.has(k)).map(async ([k, v]) => card(TITLES[k] ?? human(k), await panel(k, v))))),
      await Promise.all(panels.filter(([k]) => wide.has(k)).map(async ([k, v]) => card(TITLES[k] ?? human(k), k === 'by_project' ? await byProject(v) : await panel(k, v)))),
      absent(d.not_available), muted(`As of ${date(d.generated_at)}.`),
    ];
  }])));

const byProject = (rows) => table(rows, [
  ['Project', (r) => link(`${r.code} · ${r.name}`, `#/budget/${r.project_id}`)], 'status', ['approved_capex_paise', 'CAPEX budget'], ['committed_paise', 'Ordered'],
  ['capex_used_bp', 'CAPEX used'], ['invoiced_paise', 'Invoiced'], ['paid_paise', 'Paid'], ['achieved_saving_paise', 'Saved'], ['elapsed_bp', 'Time elapsed'],
  ['late_orders', 'Late orders'], ['High-risk clauses', (r) => String(r.tender_conditions?.high ?? '—')],
]);

export async function ceo() {
  const d = await get('analytics/ceo-summary');
  return page('CEO Summary', `As of ${date(d.generated_at)}.`, h('button.btn', { type: 'button', onclick: () => window.print() }, 'Print'),
    boxes(Object.entries(d.headline).map(([k, v]) => [label(k), /_paise$/.test(k) ? short(v) : value(k, v)])),
    card('In short', d.summary.length ? h('ul', null, d.summary.map((s) => h('li', null, s.text))) : muted('Nothing to report yet.')),
    card('Projects', await byProject(d.projects)),
    h('div.grid2', null, await Promise.all(Object.entries(d.figures).filter(([, v]) => v).map(async ([k, v]) => card(TITLES[k] ?? human(k), await panel(k, v))))),
    absent(d.not_available));
}

export const departmentFields = (rows) => [{ name: 'departments', type: 'lines', required: true, more: 'Add a department',
  help: 'The shares of the CAPEX budget must add up to 100%.', value: rows,
  fields: [{ name: 'name', required: true }, { name: 'capex_share_bp', label: 'Share %', type: 'pct', required: true },
    { name: 'head_user_id', label: 'Head', type: 'select', options: pick.people }] }];

export const departments = (route) => page('Department Views', 'What each department asked for, against its share of the budget.', null,
  forProject(route, async (project) => {
    const [rows, asked, plan] = await Promise.all([
      get(`projects/${project.id}/departments`),
      has('requisitions.core') && can('requisitions.view', 'requisitions.view_all') ? maybe('requisitions/summary', { project_id: project.id }) : null,
      has('capex.setup') && can('capex.view') ? maybe(`capex/projects/${project.id}/plan`) : null,
    ]);
    const of = (id) => asked?.departments.find((d) => (d.department_id ?? null) === id);
    const share = new Map((plan?.allocations ?? []).map((a) => [a.department_id, a.amount_paise]));
    const lines = [...rows, ...(of(null) ? [{ id: null, name: 'No department given' }] : [])].map((d) => {
      const r = of(d.id);
      return { department: d.name, head_user_id: d.head_user_id, capex_share_bp: d.capex_share_bp, budget_paise: share.get(d.id),
        raised: r?.raised ?? (asked ? 0 : null), awaiting_approval: r?.awaiting_approval ?? (asked ? 0 : null), approved: r?.approved ?? (asked ? 0 : null),
        approved_value_paise: r?.approved_value_paise ?? (asked ? 0 : null) };
    });
    const names = await namesIn(rows);
    return [
      card('Departments', await table(lines, ['department', ['head_user_id', 'Head'], ['capex_share_bp', 'Budget share'], ['budget_paise', 'Budget'],
        ['raised', 'Requisitions'], 'awaiting_approval', 'approved', 'approved_value_paise'], { names, empty: 'This project has no departments yet.' }),
      can('projects.manage') && act('Edit departments', { title: `Departments of ${project.code}`, fields: departmentFields(rows), run: (v) => put(`projects/${project.id}/departments`, v), submit: 'Save' })),
      lines.some((l) => l.approved_value_paise) && card('Approved requisitions by department', bars(lines.map((l) => ({ name: l.department, value: l.approved_value_paise ?? 0, text: money(l.approved_value_paise) })))),
      plan && card('CAPEX plan', await details(plan, { only: ['tender_value_paise', 'target_saving_bp', 'capex_budget_paise', 'planned_saving_paise'] })),
      !plan && muted('No approved CAPEX plan is recorded for this project, or you may not see it, so budgets show “—”.'),
    ];
  }));

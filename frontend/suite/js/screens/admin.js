import { del, download, get, patch, post, put, upload } from '../api.js';
import { called, can, has, me } from '../me.js';
import { pick, projects, roles as allRoles } from '../lookups.js';
import { act, anyTable, badge, boxes, card, details, dialog, filled, filters, go, h, importer, link, muted, page, table, tabs } from '../ui.js';
import { human, money, month, value } from '../format.js';
import { PAL, chart } from '../charts.js';
import { MODELS, back, forProject, overTime, reason } from './common.js';
import { departmentFields } from './departments.js';
import { COMPANY, demo } from '../gate.js';

/* ---------- Company ---------- */

const PROFILE = COMPANY.map((f) => f.name);
export async function company() {
  const o = await get('organisation');
  return page('Company Registration', 'Your company as GoXL knows it.', act('Edit', { fields: COMPANY.map((f) => ({ ...f, value: o[f.name] })), run: (v) => patch('organisation/profile', v), submit: 'Save' }),
    card(o.legal_name ?? me.access.org_name, await details(o, { only: ['status', 'gstin', 'gstin_status', 'pan', 'pan_status', 'cin', 'business_model', ...PROFILE] })), muted('The company’s name, GSTIN and PAN are checked by GoXL and cannot be changed here.'));
}

/* ---------- Project & CAPEX setup ---------- */

const draftFields = (d = {}) => [{ name: 'code', label: 'Project code', value: d.code }, { name: 'name', label: 'Project name', value: d.name }, { name: 'business_model', label: 'Kind', type: 'select', options: MODELS, value: d.business_model }, { name: 'client', value: d.client },
  { name: 'contract_value_paise', label: 'Contract value (₹)', type: 'money', value: d.contract_value_paise }, { name: 'duration_months', label: 'Duration (months)', type: 'number', value: d.duration_months }, { name: 'start_date', type: 'date', value: d.start_date }, { name: 'state', value: d.state }, { name: 'location', value: d.location }, { name: 'target_saving_bp', label: 'Saving to aim for %', type: 'pct', value: d.target_saving_bp }];
export async function setup(route) {
  if (route.id) return draft(route.id);
  const manage = can('capex.manage');
  return page(called('setup', 'Project & CAPEX Setup'), 'From the tender’s quantities to a project with its budget.', [has('costing.control') && can('costing.create') && link('Upload a BOQ', '#/boq', '.btn'), manage && act('Start a new setup', { primary: true, fields: draftFields(), run: (v) => post('capex/drafts', filled(v)), after: (d) => go(`#/setup/${d.id}`) })],
    card('Setups', await table(await get('capex/drafts'), [['Code', (d) => d.code ?? 'No code yet'], 'name', 'client', ['contract_value_paise', 'Contract'], ['target_saving_bp', 'Saving'], ['Made', (d) => (d.project_id ? badge('completed', 'Project made') : badge('draft'))]], { open: (d) => `#/setup/${d.id}` })));
}
const lineFields = (l = {}) => [{ name: 'description', value: l.description, required: true, wide: true }, { name: 'line_type', label: 'Kind', type: 'select', value: l.line_type, options: ['material', 'service'], help: 'Empty: read from the description.' }, { name: 'uom', value: l.uom, required: true }, { name: 'tender_rate_paise', label: 'Tender rate (₹)', type: 'money', value: l.tender_rate_paise, required: true }, { name: 'quantity', type: 'qty', value: l.driver_qty || !l.quantity ? null : String(Math.round((l.quantity / (1 + l.waste_bp / 10000)) * 1000) / 1000), help: 'Without waste. Or work it out from the next three.' }, { name: 'driver_qty', label: 'Size of the work', type: 'qty', value: l.driver_qty }, { name: 'factor', label: 'Needed per unit of work', type: 'qty', value: l.factor }, { name: 'waste_bp', label: 'Waste %', type: 'pct', value: l.waste_bp }, { name: 'item_code', value: l.item_code }, { name: 'category', value: l.category }, { name: 'department', value: l.department }];
async function draft(id) {
  const [d, papers, sheet] = await Promise.all([get(`capex/drafts/${id}`), get(`capex/drafts/${id}/documents`), get('capex/boq-template')]);
  const at = `capex/drafts/${id}`;
  const open = can('capex.manage') && !d.project_id;
  return page(d.name ?? d.code ?? 'New setup', d.project_id ? 'The project has been made from this setup.' : 'Fill these four parts, then make the project.', [back('Setups', '#/setup'), d.project_id && link('Open the project', `#/budget/${d.project_id}`, '.btn'),
    open && act('Make the project', { primary: true, ask: 'This makes the project, its departments, its approved items and its CAPEX budget in one step.', fields: [
      can('projects.team.manage') && { name: 'team', label: 'Who works on it', type: 'lines', more: 'Add a person', help: 'You can also do this later.', fields: [{ name: 'user_id', label: 'Person', type: 'select', required: true, options: pick.people }, { name: 'project_role', label: 'Role', type: 'select', required: true, options: async () => { const names = new Map((await allRoles()).map((r) => [r.code, r.name])); return (await get('project-teams/roles')).roles.map((r) => [r, names.get(r) ?? human(r)]); } }] },
      has('inventory.core') && can('inventory.stores.manage') && { name: 'sites', label: 'Sites and stores', type: 'lines', more: 'Add a site', fields: [{ name: 'name', required: true }] }].filter(Boolean),
    submit: 'Make the project', run: (v) => post(`${at}/create`, { team: v.team ?? [], sites: (v.sites ?? []).map((s) => s.name) }), after: (p) => go(`#/budget/${p.project_id}`) })],
  card('1. Project', await details(d, { skip: ['lines', 'totals', 'departments', 'ready_departments', 'calendar', 'phasing'] }), open && act('Edit', { fields: draftFields(d), run: (v) => patch(at, v), submit: 'Save' })),
  card('2. Tender quantities (BOQ)', [boxes([['Lines', String(d.totals.lines)], ['Tender value', money(d.totals.tender_value_paise)], ['CAPEX budget', money(d.totals.capex_budget_paise)], ['Planned saving', money(d.totals.planned_saving_paise)]]),
    await table(d.lines, [['item_code', 'Code'], 'description', ['line_type', 'Kind'], 'category', 'department', ['quantity', 'Quantity'], 'uom', ['tender_rate_paise', 'Tender rate'], ['value_paise', 'Value']], { empty: 'No line yet.', acts: (l) => open && [act('Edit', { title: l.description, fields: lineFields(l), run: (v) => put(`${at}/lines/${l.id}`, filled(v)), submit: 'Save' }), act('Remove', { ask: `Remove ${l.description}?`, danger: true, run: () => del(`${at}/lines/${l.id}`) })] })],
  open && [act('Upload a sheet', { ask: `Columns: ${sheet.columns.join(', ')}. Optional: ${sheet.optional.join(', ')}. Rates in rupees.`, fields: [{ name: 'file', type: 'file', required: true, accept: '.csv,.xlsx' }], run: (v) => upload(`${at}/boq`, v) }), act('Paste rows', { fields: [{ name: 'text', label: 'Rows, with the column names first', type: 'area', rows: 8, required: true, value: sheet.example }], run: (v) => post(`${at}/boq/paste`, v) }),
    act('Add a line', { fields: lineFields(), run: (v) => post(`${at}/lines`, filled(v)) })]),
  card('3. Departments', await table(d.departments, [['name', 'Department'], ['capex_share_bp', 'Budget share'], ['head_user_id', 'Head']], { empty: 'No department yet.' }), open && act('Set departments', { ask: d.departments.length ? undefined : 'These departments and shares are read from the BOQ. Change them as you like.', fields: departmentFields(d.departments.length ? d.departments : d.ready_departments), run: (v) => put(`${at}/departments`, v), submit: 'Save' })),
  d.calendar.length > 0 && card('When each item is bought', [overTime(d.calendar.map((i) => ({ name: i.description, parts: [['buy', i.release_rfq_by, i.needed_on_site, 'From RFQ to site']] })), [['buy', 'From releasing the RFQ to needed on site']]),
    await table(d.calendar, [['item_code', 'Code'], 'description', 'category', ['release_rfq_by', 'Release RFQ by'], ['lead_time_days', 'Days to arrive'], ['needed_on_site', 'Needed on site'], ['capex_value_paise', 'Budget']])], null, 'a first guess from the project’s start and length'),
  d.phasing.length > 0 && card('Budget by month', chart({ money: true, labels: d.phasing.map((m) => month(m.month)), sets: [{ name: 'Budget needed', values: d.phasing.map((m) => m.capex_paise), color: PAL.navy2 }] }), null, 'by the month the items are needed'),
  card('4. Papers', await table(papers, [['filename', 'File'], 'purpose', ['uploaded_at', 'Added']], { empty: 'No file yet.' }), open && act('Add a paper', { fields: [{ name: 'purpose', type: 'select', required: true, options: ['tender', 'boq', 'other'] }, { name: 'file', type: 'file', required: true }], run: (v) => upload(`${at}/documents`, v) })));
}

/* ---------- Teams ---------- */

export const teams = (route) => page('Project Teams', 'Who works on each project, and in which role.', null, forProject(route, async (p) => {
  const t = await get(`project-teams/${p.id}`);
  const manage = can('projects.team.manage');
  const names = new Map((await allRoles()).map((r) => [r.code, r.name]));
  const say = (code) => names.get(code) ?? human(code);
  return [boxes([['Members', String(t.members_total)], ['Active', String(t.members_active)], ['Stores', t.stores_available ? String(t.stores_total) : '—']]),
    card(`Team of ${p.code}`, await table(t.members, [['full_name', 'Name'], ['Roles here', (m) => m.roles.map((r) => say(r.project_role)).join(', ')], 'status', ['Also on', (m) => m.other_projects.map((o) => o.code ?? o.name ?? o).join(', ') || '—']], { empty: 'Nobody yet.', acts: (m) => manage && m.roles.map((r) => act(`Remove as ${say(r.project_role)}`, { ask: `Take ${m.full_name} off ${p.code} as ${say(r.project_role)}?`, danger: true, run: () => del(`projects/${p.id}/team/${m.user_id}/${encodeURIComponent(r.project_role)}`) })) }),
      manage && act('Add someone', { primary: true, fields: [{ name: 'user_id', label: 'Person', type: 'select', required: true, options: pick.people }, { name: 'project_role', label: 'Role on this project', type: 'select', required: true, options: async () => (await get('project-teams/roles')).roles.map((r) => [r, say(r)]) }], run: (v) => post(`projects/${p.id}/team`, v) })),
    t.stores_available && card('Stores', await table(t.stores, ['name', 'kind', ['active', 'In use']]))];
}));

/* ---------- Approval workflow ---------- */

const LADDERS = [['requisition', 'Requisitions'], ['order', 'Orders'], ['payment', 'Payments']];
const MOST_STEPS = 12;                        // the back end's own limit for one chain
const upTo = (b) => (b.up_to_paise === null ? 'Any amount above' : `Up to ${money(b.up_to_paise)}`);
export async function workflow(route) {
  const project_id = route.params.get('project');
  const [rules, conf, presets] = await Promise.all([get('approvals/rules', { project_id }), get('approvals/settings'), get('approvals/presets')]);
  const names = new Map((await allRoles()).map((r) => [r.code, r.name]));
  const bands = (list) => table(list, [['Amount', (b) => (list.length === 1 && b.up_to_paise === null ? 'Any amount' : upTo(b))], ['Approved by, in this order', (b) => b.steps.map((s) => names.get(s) ?? human(s)).join(' → ')]]);
  const edit = (ladder, rule) => {
    const now = rule?.bands ?? [];
    // Every step of the longest chain has its own box, and one more to add to it: a step
    // without a box would be dropped when the rule is saved.
    const steps = Array.from({ length: Math.min(MOST_STEPS, Math.max(4, ...now.map((b) => b.steps.length + 1))) }, (_, i) => `s${i}`);
    // A role already in the chain stays a choice even when the list of roles cannot be read.
    const choices = async () => { const all = await pick.roles(); return [...all, ...[...new Set(now.flatMap((b) => b.steps))].filter((code) => !all.some(([known]) => known === code)).map((code) => [code, names.get(code) ?? human(code)])]; };
    return act('Change', { title: `Who approves ${human(ladder).toLowerCase()}s`, submit: 'Save', fields: [
      { name: 'bands', label: 'Amounts, smallest first', type: 'lines', required: true, more: 'Add an amount', help: 'Leave the last amount empty: it covers everything above.', value: now.map((b) => ({ up_to_paise: b.up_to_paise, ...Object.fromEntries(steps.map((s, i) => [s, b.steps[i]])) })),
        fields: [{ name: 'up_to_paise', label: 'Up to (₹)', type: 'money' }, ...steps.map((s, i) => ({ name: s, label: `Step ${i + 1}`, type: 'select', required: i === 0, options: choices }))] }],
    run: (v) => put(`approvals/rules/${ladder}`, { project_id, bands: v.bands.map((b) => ({ up_to_paise: b.up_to_paise, steps: steps.map((s) => b[s]).filter(Boolean) })) }) });
  };
  return page('Approval Workflow Setup', 'Who approves what, by amount. A change counts for new requests only.', [
    act('Start from a ready set', { fields: [{ name: 'preset', label: 'Set', type: 'select', required: true, options: presets.map((p) => p.preset) }], ask: 'This replaces the company’s three rules.', run: (v) => post(`approvals/presets/${v.preset}`) }),
    act(conf.requisition_approval ? 'Stop approving requisitions' : 'Approve requisitions again', { ask: conf.requisition_approval ? 'New requisitions will be approved at once, without anyone’s approval.' : 'New requisitions will need approval.', run: () => put('approvals/settings', { requisition_approval: !conf.requisition_approval }) })],
  filters(route, [['project', 'Rules for', pick.projects]]), !conf.requisition_approval && h('p.notice', null, 'Requisitions are approved automatically now.'),
  await Promise.all(LADDERS.map(async ([ladder, name]) => {
    const rule = rules.find((r) => r.ladder === ladder);
    return card(name, rule ? [muted(`${rule.applies_to === 'project' ? 'This project’s own rule' : 'The company’s rule'}, version ${rule.version}.`), await bands(rule.bands)] : muted('No rule set: the company’s ready set is used.'), [edit(ladder, rule),
      project_id && rule?.project_id && act('Use the company’s rule', { ask: 'Drop this project’s own rule?', run: () => del(`approvals/rules/${ladder}/projects/${project_id}`) }), act('Earlier versions', { run: () => get(`approvals/rules/${ladder}/history`, { project_id }), after: async (list) => { dialog({ title: `${name}: earlier versions`, body: h('div', null, await Promise.all(list.map(async (r) => h('div.sub', null, h('h3', null, `Version ${r.version} · ${value('created_at', r.created_at)}`), await bands(r.bands))))) }); } })]);
  })));
}

/* ---------- Organisation setup & rules ---------- */

export function config(route) {
  const conf = can('organisations.configure');
  return page('Organisation Setup & Rules', 'The company’s own rules, people chart and modules.', null, tabs(route, [
    conf && ['rules', 'Rules', async () => { const o = await get('organisation'); const RULES = ['company_size', 'company_size_suggested', 'business_model', 'rule_preset', 'min_quotations', 'stock_guard', 'match_tolerance_bp', 'non_l1_reason_required', 'gst_hold_enabled', 'capex_justification_required', 'rfq_buffer_days', 'plan_due_soon_days'];
      const yes = (name) => ({ name, type: 'select', value: o[name] === null ? null : String(o[name]), options: [['true', 'Yes'], ['false', 'No']] });
      return card('Buying rules', [await details(o, { only: RULES }), muted('“—” means not set: the back end’s usual rule applies.')], [act('Start from a ready set', { fields: [{ name: 'code', label: 'Set', type: 'select', required: true, options: ['simple', 'small_business', 'mid_size', 'large_enterprise'] }], run: (v) => post('organisation/rule-preset', v) }),
        act('Change', { fields: [{ name: 'company_size', type: 'select', value: o.company_size, options: ['small', 'medium', 'large'] }, { name: 'business_model', type: 'select', value: o.business_model, options: [['epc', 'EPC'], ['civil', 'Civil'], ['manufacturer', 'Manufacturer'], ['general_contractor', 'General contractor']] }, { name: 'min_quotations', label: 'Quotations needed', type: 'number', value: o.min_quotations }, { name: 'stock_guard', label: 'When stores already have it', type: 'select', value: o.stock_guard, options: [['off', 'Say nothing'], ['warn', 'Ask why'], ['block', 'Stop it']] }, { name: 'match_tolerance_bp', label: 'Invoice rate may differ by %', type: 'pct', value: o.match_tolerance_bp }, yes('non_l1_reason_required'), yes('gst_hold_enabled'), yes('capex_justification_required'), { name: 'rfq_buffer_days', label: 'Extra days before an RFQ', type: 'number', value: o.rfq_buffer_days }, { name: 'plan_due_soon_days', label: '“Due soon” means within (days)', type: 'number', value: o.plan_due_soon_days }],
          run: (v) => patch('organisation/rules', Object.fromEntries(Object.entries(filled(v)).map(([k, x]) => [k, x === 'true' ? true : x === 'false' ? false : x]))), submit: 'Save' })]); }],
    ['chart', 'People chart', async () => { const rows = await get('organisation/chart'); const by = new Map(rows.map((r) => [r.id, r.full_name]));
      return card('Who reports to whom', await table(rows, [['full_name', 'Name'], 'designation', ['Reports to', (r) => by.get(r.reports_to) ?? '—'], ['user_id', 'Account']], { empty: 'The chart is empty.' }), conf && act('Change', { submit: 'Save', fields: [{ name: 'entries', label: 'People', type: 'lines', start: 0, keep: ['id'], more: 'Add a person', value: rows, help: 'Save a new person first; then others can report to them.', fields: [{ name: 'full_name', label: 'Name', required: true }, { name: 'designation' }, { name: 'role_code', label: 'Role', type: 'select', options: pick.roles }, { name: 'reports_to', label: 'Reports to', type: 'select', options: rows.map((r) => [r.id, r.full_name]) }, { name: 'user_id', label: 'Account', type: 'select', options: pick.people }] }], run: (v) => put('organisation/chart', { entries: v.entries.map(filled) }) })); }],
    conf && ['modules', 'Modules', async () => card('Modules your company has', await table(await get('organisation/modules'), [['name', 'Module'], ['enabled', 'On']], { acts: (m) => [act(m.enabled ? 'Turn off' : 'Turn on', { ask: m.enabled ? `Turn off “${m.name}” for everyone in the company? Nothing is deleted.` : `Turn on “${m.name}”?`, run: () => put(`organisation/modules/${m.capability_id}`, { enabled: !m.enabled }), after: () => window.location.reload() })] }))],
    can('access.manage') && ['names', 'Role names', async () => card('What your company calls each role', await table(await allRoles(), [['system_name', 'Role'], ['name', 'Your name for it']], { acts: (r) => [act('Rename', { fields: [{ name: 'name', label: 'Name', value: r.renamed ? r.name : null, help: 'Empty: the usual name.' }], submit: 'Save', run: async (v) => { const now = await get('access/designations'); const next = { ...now, [r.code]: v.name ?? '' }; return put('access/designations', { names: next }); } })] }))],
  ]));
}

/* ---------- Users and access ---------- */

const SCOPE = ['project', 'department', 'site', 'store'];
export function access(route) {
  if (route.id) return person(route.id);
  return page('Users & Access Control', 'Accounts, roles and exactly what each may do.', act('Add a person', { primary: true, fields: [{ name: 'full_name', label: 'Name', required: true }, { name: 'email', type: 'email' }, { name: 'phone', label: 'Mobile number' }, { name: 'roles', type: 'many', required: true, options: pick.roles }], run: (v) => post('access/users', { ...filled(v), scopes: [] }), done: 'Added. They get a link to set their password.' }), tabs(route, [
    ['users', 'People', async () => { const names = new Map((await allRoles()).map((r) => [r.code, r.name])); return card(null, await table(await get('access/users'), [['full_name', 'Name'], 'email', 'phone', ['Roles', (u) => u.roles.map((r) => names.get(r) ?? human(r)).join(', ') || '—'], ['verified', 'Contact verified'], 'status'], { open: (u) => `#/access/${u.user_id}` })); }],
    ['roles', 'Roles', async () => { const rows = await allRoles(); const every = [...new Set(rows.flatMap((r) => r.default_permissions))].sort(); return card('Roles', await table(rows, ['name', ['Permissions', (r) => String(r.default_permissions.length)]], { acts: (r) => [act('Permissions', { title: `What ${r.name} may do`, submit: 'Save', fields: [{ name: 'chosen', label: 'Permissions', type: 'many', value: r.default_permissions, options: every.map((p) => [p, p.replaceAll('_', ' ')]), help: 'Hold Ctrl or ⌘ to choose several.' }], run: (v) => put(`access/roles/${r.code}/permissions`, { grant: v.chosen.filter((p) => !r.default_permissions.includes(p)), revoke: r.default_permissions.filter((p) => !v.chosen.includes(p)) }) }),
      act('Includes', { title: `Roles that ${r.name} includes`, submit: 'Save', fields: [{ name: 'inherits', label: 'Also has everything of', type: 'many', options: () => rows.filter((x) => x.code !== r.code && x.code !== 'super_admin').map((x) => [x.code, x.name]) }], ask: 'This replaces the roles it includes now.', run: (v) => put(`access/roles/${r.code}/inherits`, v) })] })); }],
    ['recovery', 'Recovery', async () => card('Super Admin recovery requests', await table(await get('access/recovery-cases'), [['nominee_user_id', 'New Super Admin'], 'status', ['opened_at', 'Asked'], ['earliest_completion_at', 'Not before']], { empty: 'None.', acts: (c) => ['open', 'approved'].includes(c.status) && [act('Stop it', { danger: true, fields: [reason(false)], run: (v) => post(`access/recovery-cases/${c.id}/cancel`, v) })] }))],
  ]));
}
/* The last step of a recovery, for the person GoXL named. They hold no permission for it:
 * the back end knows them by the case, and decides everything again. */
const WHY = { 'recovery invalid': 'That code is not right. Check it and try again.', 'recovery expired': 'That code is too old. Get a new one.', 'recovery no code': 'Get a code first.', 'recovery locked': 'Too many wrong codes. This recovery is locked: ask GoXL to start again.',
  'recovery rate limited': 'You have asked for three codes in an hour. Wait a little, then ask again.', 'recovery not ready': 'It is too early. Try again after the time shown.', 'recovery closed': 'This recovery was stopped or is already finished.', 'recovery not found': 'This recovery is not open to you.' };
const plainly = async (call) => { try { return await call; } catch (err) { if (WHY[err.message]) err.message = WHY[err.message]; throw err; } };
export async function recovery() {
  const c = await get('access/recovery-cases/mine');
  const title = 'Super Admin Recovery';
  if (!c) return page(title, null, null, card(null, muted('There is no recovery waiting for you. It was finished or stopped.')));
  const at = `access/recovery-cases/${c.id}`;
  const when = value('earliest_completion_at', c.earliest_completion_at);
  return page(title, `GoXL has approved you as a Super Admin of ${me.access.org_name ?? 'your company'}.`, null,
    c.locked ? h('p.notice', { role: 'alert' }, WHY['recovery locked'])
      : !c.ready ? card('Wait until the time below', [boxes([['You can finish after', when]]), muted('Until then any Super Admin of your company can stop this. Nothing changes before you finish it here.')])
        : card('Finish it in two steps', [h('p', null, '1. Get a code. It goes to your own verified e-mail or mobile number.'), h('p', null, '2. Enter the code here. You then become a Super Admin.'), c.code_valid_until && muted(`Your last code works until ${value('code_valid_until', c.code_valid_until)}. A new one replaces it.`)],
          [act('Get a code', { primary: !c.code_valid_until, run: () => plainly(post(`${at}/request-code`)), done: 'Sent. Look in your e-mail or messages.' }),
            act('Enter the code', { primary: Boolean(c.code_valid_until), submit: 'Become Super Admin', fields: [{ name: 'code', label: 'The 8 digits', required: true, autocomplete: 'one-time-code' }],
              run: (v) => { if (!/^\d{8}$/.test(v.code)) throw Object.assign(new Error('The code has 8 digits.'), { status: 400 }); return plainly(post(`${at}/accept`, v)); },
              after: () => { window.location.hash = '#/access'; window.location.reload(); } })]));
}
async function person(id) {
  const [users, e, rows] = await Promise.all([get('access/users'), get(`access/users/${id}/permissions`), allRoles()]);
  const u = users.find((x) => x.user_id === id);
  const every = [...new Set([...rows.flatMap((r) => r.default_permissions), ...e.effective])].sort().map((p) => [p, p.replaceAll('_', ' ')]);
  const names = new Map(rows.map((r) => [r.code, r.name]));
  const where = { project: () => projects().then((all) => all.map((p) => [p.id, `${p.code} · ${p.name}`])), department: () => pick.departments(), store: () => pick.stores(), site: () => pick.stores() };
  const scopeNames = new Map((await Promise.all([where.project(), where.department(), where.store()])).flat());
  const url = `access/users/${id}`;
  return page(u.full_name, [u.email, u.phone].filter(Boolean).join(' · '), [back('People', '#/access'), badge(u.status), act('Roles', { submit: 'Save', fields: [{ name: 'roles', type: 'many', value: u.roles, options: pick.roles }], run: (v) => put(`${url}/roles`, v) }),
    act('Send a password link', { run: () => post(`${url}/password-setup`), done: 'Sent.' }), u.status === 'active' ? act('Block', { danger: true, fields: [reason(false)], ask: `${u.full_name} will be signed out and cannot sign in.`, run: (v) => put(`${url}/status`, { status: 'disabled', ...v }) }) : act('Unblock', { run: () => put(`${url}/status`, { status: 'active' }) })],
  card('What they may do', [h('dl.facts', null, h('div', null, h('dt', null, 'Roles'), h('dd', null, e.roles.map((r) => names.get(r) ?? human(r)).join(', ') || '—')), h('div', null, h('dt', null, 'Given to this person only'), h('dd', null, e.granted_overrides.join(', ') || '—')), h('div', null, h('dt', null, 'Taken from this person'), h('dd', null, e.denied_overrides.join(', ') || '—'))), h('details.absent', null, h('summary', null, `All ${e.effective.length} permissions`), h('p', null, e.effective.join(', ')))],
    act('Exceptions', { submit: 'Save', ask: 'Only for this person, on top of the roles.', fields: [{ name: 'grant', label: 'Give', type: 'many', value: e.granted_overrides, options: every }, { name: 'deny', label: 'Take away', type: 'many', value: e.denied_overrides, options: every }], run: (v) => put(`${url}/overrides`, v) })),
  card('Limited to', u.scopes.length ? await table(u.scopes, [['type', 'Kind'], ['Which', (s) => scopeNames.get(s.id) ?? (s.id ? '—' : 'All')]]) : muted('No limit set.'), act('Change', { submit: 'Save', fields: [{ name: 'scopes', label: 'Limits', type: 'lines', start: 0, value: u.scopes.map((s) => ({ what: `${s.type}:${s.id ?? ''}` })), fields: [{ name: 'what', label: 'Limited to', type: 'select', required: true, options: async () => (await Promise.all(SCOPE.filter((t) => t !== 'site').map(async (t) => (await where[t]()).map(([v, n]) => [`${t}:${v}`, `${human(t)}: ${n}`])))).flat().concat(u.scopes.filter((s) => s.type === 'site').map((s) => [`site:${s.id ?? ''}`, 'Site'])) }] }], run: (v) => put(`${url}/scopes`, { scopes: v.scopes.map(({ what }) => ({ type: what.split(':')[0], id: what.split(':')[1] || null })) }) })));
}

/* ---------- Activity log ---------- */

export async function activity(route) {
  const q = Object.fromEntries(['user_id', 'area', 'action', 'date_from', 'date_to'].map((k) => [k, route.params.get(k)]));
  const [d, f] = await Promise.all([get('history/events', { ...q, before_id: route.params.get('before'), limit: 50 }), get('history/filters')]);
  return page('Activity Log', 'Who did what, and when. Nothing here can be changed or deleted.', h('button.btn', { type: 'button', onclick: () => download('history/export.csv', q) }, 'Download CSV'),
    filters(route, [['user_id', 'Who', f.people.map((p) => [p.user_id, p.name])], ['area', 'Area', f.areas.map((a) => [a.code, a.name])], ['action', 'What', f.actions.filter((a) => !q.area || a.area === q.area).map((a) => [a.code, a.label])], ['date_from', 'From', 'date'], ['date_to', 'To', 'date']]),
    card(null, await table(d.events, [['occurred_at', 'When'], ['Who', (e) => e.who.name + (e.who.outside_company ? ' (outside the company)' : '')], ['area_name', 'Area'], ['action_label', 'What'], ['subject_type', 'Record']], { empty: 'Nothing matches.', acts: (e) => Object.keys(e.details).length > 0 && [act('Details', { run: async () => e.details, after: async (x) => { dialog({ title: e.action_label, body: h('div', null, await details(x)) }); } })] })),
    route.params.get('before') && link('Newest', route.link({ before: null })), ' ', d.next_before_id && link('Older', route.link({ before: String(d.next_before_id) })));
}

/* ---------- GoXL's own people ---------- */

/* Opening and approving a recovery: only for the officers GoXL named, two of them per case. */
const DOCUMENTS = [['passport', 'Passport'], ['driving_licence', 'Driving licence'], ['voter_id', 'Voter ID'], ['masked_aadhaar', 'Aadhaar, last 4 digits only']];
async function recoveries(o, users) {
  const cases = await get(`platform/organisations/${o.id}/recovery-cases`);
  const live = cases.some((c) => ['open', 'approved'].includes(c.status));
  const names = new Map(users.map((u) => [u.user_id, u.full_name]));
  return card('Super Admin recovery', [muted('For a company that can no longer use any Super Admin account. A second officer approves; the person can finish only after the waiting time.'),
    await table(cases, [['nominee_user_id', 'New Super Admin'], 'status', ['opened_at', 'Opened'], ['earliest_completion_at', 'Not before']], { empty: 'None.', names, acts: (c) => [
      c.status === 'open' && (c.opened_by === me.access.user_id ? h('small', null, 'Another officer must approve') : act('Approve', { primary: true, ask: `Approve ${names.get(c.nominee_user_id) ?? 'this person'} as a Super Admin of ${o.name}? Every Super Admin is warned and can stop it.`, run: () => post(`platform/recovery-cases/${c.id}/approve`) })),
      ['open', 'approved'].includes(c.status) && act('Stop it', { danger: true, fields: [reason(false)], run: (v) => post(`platform/recovery-cases/${c.id}/cancel`, v) })] })],
  !live && o.status === 'active' && act('Open a recovery', { ask: 'Record how you checked who this person is. Never enter a full Aadhaar number.', fields: [
    { name: 'nominee_user_id', label: 'New Super Admin', type: 'select', required: true, options: users.filter((u) => u.status === 'active' && u.contact_verified).map((u) => [u.user_id, u.full_name]) },
    { name: 'method', label: 'How you met them', type: 'select', required: true, options: [['in_person', 'In person'], ['video_call', 'Video call']] },
    { name: 'document_type', label: 'Photo ID seen', type: 'select', required: true, options: DOCUMENTS }, { name: 'document_reference', label: 'Its number', required: true },
    { name: 'verified_by', label: 'Checked by', required: true, value: me.access.full_name }, { name: 'verified_at', label: 'Checked at', type: 'datetime', required: true },
    { name: 'authority_evidence', label: 'Proof that they may act for the company', type: 'lines', start: 0, more: 'Add a paper', fields: [{ name: 'type', label: 'Paper', required: true }, { name: 'reference', label: 'Its number', required: true }] }, { name: 'notes', type: 'area' }],
  run: ({ nominee_user_id, ...v }) => post(`platform/organisations/${o.id}/recovery-cases`, { nominee_user_id, verification: filled({ ...v, verified_at: new Date(v.verified_at).toISOString() }) }) }));
}
export async function platform(route) {
  if (route.id) return oneCompany(route.id);
  return page('Companies', 'Every company on GoXL.', null, filters(route, [['status', 'Status', ['pending_activation', 'active', 'suspended']]]), card(null, await table(await get('platform/organisations', { status: route.params.get('status') }), ['name', 'kind', 'gstin', 'city', 'state', 'created_at', 'status'], { open: (o) => `#/platform/${o.id}` })));
}
async function oneCompany(id) {
  const o = (await get('platform/organisations')).find((x) => x.id === id);
  const at = `platform/organisations/${id}`;
  const [users, licence] = await Promise.all([get(`${at}/users`), get(`${at}/entitlements`)]);
  return page(o.name, human(o.kind), [back('Companies', '#/platform'), badge(o.status), !['active', 'suspended'].includes(o.status) && act('Activate', { primary: true, fields: [{ name: 'initial_super_admin_user_id', label: 'First Super Admin', type: 'select', required: true, options: users.map((u) => [u.user_id, `${u.full_name}${u.contact_verified ? '' : ' (contact not verified)'}`]) }, reason(false)], run: (v) => post(`${at}/activate`, v) }),
    o.status === 'active' && act('Suspend', { danger: true, fields: [reason(false)], run: (v) => post(`${at}/suspend`, v) }), o.status === 'suspended' && act('Reinstate', { fields: [reason(false)], run: (v) => post(`${at}/reinstate`, v) })],
  card('Company', await details(o)), card('People', await table(users, [['full_name', 'Name'], 'email', 'phone', ['contact_verified', 'Contact verified'], 'status'])),
  o.kind === 'buyer' && can('access.recover_super_admin') && await recoveries(o, users),
  o.kind === 'buyer' && card('Modules it has', licence.capabilities.length ? h('p', null, licence.capabilities.map((c) => human(c)).join(', ')) : muted('None yet.'), [act('Give modules', { fields: [{ name: 'capabilities', label: 'Module ids, with commas', type: 'list', required: true, wide: true }], run: (v) => post(`${at}/entitlements/grant`, v) }), act('Take modules away', { danger: true, fields: [{ name: 'capabilities', label: 'Modules', type: 'many', required: true, options: licence.capabilities.map((c) => [c, human(c)]) }], run: (v) => post(`${at}/entitlements/revoke`, v) })]));
}
export async function wpi() {
  return page('Market Rate Files', 'The government’s wholesale index, for every company.', importer('Load an index file', { send: (v, confirm) => upload('platform/market-rates/wpi/import', { ...v, confirm }) }), card('Files', await anyTable(await get('platform/market-rates/imports'), undefined, { acts: (f) => !f.removed_at && [act('Remove', { danger: true, fields: [reason()], run: (v) => post(`platform/market-rates/imports/${f.id}/remove`, v) })] })));
}

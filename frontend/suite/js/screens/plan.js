import { del, download, get, patch, post, put, save, upload } from '../api.js';
import { called, can, has, view } from '../me.js';
import { departments, lines as projectLines, pick, projects } from '../lookups.js';
import { icon } from '../icons.js';
import { PAL, chart } from '../charts.js';
import { absent, act, anyTable, badge, boxes, card, changed, details, dialog, filled, filters, go, h, link, loaded, maybe, muted, page, report, table, tabs, toast, track } from '../ui.js';
import { date, human, month, number, short, today, value } from '../format.js';
import { MODELS, PRIORITY, back, departmentField, forProject, overTime, projectField, reason } from './common.js';
import { departmentFields } from './departments.js';
import { approvalTrail } from './buy.js';

/* ---------- Tender & Project Plan ---------- */

const RISKS = ['high', 'medium', 'low'];
const KIND = [['notice', 'Notice inviting tender'], ['boq', 'BOQ'], ['commercial', 'Commercial'], ['technical', 'Technical'], ['drawings', 'Drawings'], ['addendum', 'Addendum'], ['vendor_list', 'Vendor list'], ['approval', 'Internal approval'], ['tender', 'Tender'], ['other', 'Other']];
const CONDITION = ['completion_period', 'commissioning_date', 'liquidated_damages', 'price_variation', 'price_basis', 'payment_terms', 'approved_vendor_list', 'performance_guarantee_dlp', 'defect_liability', 'warranty_spares', 'insurance_force_majeure', 'earnest_money_deposit'];
const CLAUSE = { performance_guarantee_dlp: 'Performance guarantee & DLP', warranty_spares: 'Warranty & spares', insurance_force_majeure: 'Insurance & force majeure' };
const DEPARTMENTS = ['Civil', 'Mechanical', 'Piping', 'Electrical', 'EC / IT', 'Maintenance', 'Admin', 'Stores'];
const clause = (c) => CLAUSE[c.kind] ?? human(c.kind);
const WHO = [['epc', 'EPC contractor'], ['civil_infrastructure', 'Civil contractor'], ['manufacturing_capex', 'Manufacturer'], ['other', 'General contractor']];
const riskBadge = (risk) => (risk ? h(`span.badge.${{ high: 'bad', medium: 'wait', low: 'good' }[risk]}`, null, `${human(risk)} risk`) : badge('unrated', 'Risk not set'));
const note = (kind, sign, ...words) => h(`div.notice.${kind}.row`, null, icon(sign), h('div', null, words));

export const tender = (route) => loaded(async () => {
  const head = (actions) => [called('tender', 'Tender & Project Plan'), 'Tender documents, AI review of tender conditions and the project procurement bar chart.', actions];
  const all = await projects();
  if (!all.length) return page(...head(), muted('No project here yet, or none you may see.'));
  const project = all.find((p) => p.id === route.params.get('project')) ?? all[0];
  const chooser = h('select.choose', { 'aria-label': 'Project', onchange: (e) => { view.project = e.target.value; location.hash = route.link({ project: e.target.value }).slice(1); } }, all.map((p) => h('option', { value: p.id, selected: p.id === project.id }, `${p.code} · ${p.name}`)));
  const base = `capex/projects/${project.id}/tender`;
  const [state, papers, found, full] = await Promise.all([get(base), get(`${base}/documents`), get(`${base}/conditions`), maybe(`projects/${project.id}`)]);
  const live = found.filter((c) => c.decision !== 'rejected');
  const high = live.filter((c) => c.risk === 'high').length;
  return page(...head(chooser),
    boxes([
      ['Project', project.code, { icon: 'folder', note: Object.fromEntries(WHO)[full?.business_model ?? project.business_model] }],
      ['Duration', full?.duration_months ? `${full.duration_months} months` : '—', { icon: 'clock', tone: '', note: full?.start_date && `from ${date(full.start_date)}` }],
      ['Tender documents', String(papers.length), { icon: 'file', tone: 'em', note: `${state.documents.reviewed} reviewed` }],
      ['High-risk conditions', String(high), { icon: 'alert', tone: high ? 'red' : 'em', note: `of ${live.length} ${state.conditions.pending ? `· ${state.conditions.pending} to decide` : 'reviewed'}` }],
    ]),
    tabs(route, [
      ['docs', 'Tender documents', () => tenderPapers(project, base, state, papers), papers.length],
      ['cond', 'Conditions & AI comments', () => tenderConditions(base, state, found, live, high), live.length],
      ['chart', 'Project bar charts', () => tenderCharts(project)],
    ]));
});

async function tenderPapers(project, base, state, papers) {
  const helps = can('capex.tender.contribute') || can('capex.tender.review');
  const input = h('input.files', { type: 'file', multiple: true, 'aria-label': 'Add tender documents', accept: '.pdf,.docx,.xlsx,.png,.jpg,.jpeg,.zip', onchange: async () => {
    const files = [...input.files];
    input.disabled = true;
    const refused = [];
    for (const file of files) {
      try { await upload(`${base}/documents`, { file }); } catch (err) { refused.push(`${file.name}: ${err.message}`); }
    }
    if (refused.length) toast(refused.join(' '), true);
    const added = files.length - refused.length;
    changed(added ? `${added} ${added === 1 ? 'document' : 'documents'} added.` : undefined);
  } });
  const reading = state.extraction;
  return [
    card('Tender documents', await table(papers, [['Document', (d) => h('b.file', null, icon('file'), ' ', d.filename ?? 'File removed')], ['Type', (d) => Object.fromEntries(KIND)[d.purpose] ?? human(d.purpose)], ['Added', (d) => date(d.added_at).split(',')[0]], ['Status', (d) => h(`span.badge.${d.status === 'reviewed' ? 'good' : 'wait'}`, null, human(d.status))], ['reviewed_by_name', 'Reviewed by']], {
      empty: 'No tender documents yet.',
      acts: (d) => [
        helps && d.status !== 'reviewed' && act('Mark reviewed', { run: () => post(`${base}/documents/${d.document_id}/reviewed`), done: 'Marked as reviewed.' }),
        d.available && openPaper(project.id, d),
        helps && act('Change type', { title: d.filename, submit: 'Save', fields: [{ name: 'purpose', label: 'Type', type: 'select', required: true, options: KIND, value: d.purpose }], run: (v) => patch(`${base}/documents/${d.document_id}`, v), done: 'Type changed.' }),
      ],
    }), helps && input, `${papers.length} ${papers.length === 1 ? 'file' : 'files'} registered`),
    note('sim', 'alert', 'Files are kept with the project. ', reading.available && !reading.simulated
      ? 'The AI can read the conditions in them, from the next tab. A person checks each one.'
      : 'No AI is connected yet, so the comments in the next tab are not read from these files.'),
  ];
}

async function tenderConditions(base, state, found, live, high) {
  const review = can('capex.tender.review');
  const helps = review || can('capex.tender.contribute');
  const ai = state.extraction;
  const sample = live.some((c) => c.simulated);
  const decide = (c, decision) => patch(`${base}/conditions/${c.id}`, { decision });
  const choices = (c) => review && c.decision === 'pending' && [act('Accept', { primary: true, run: () => decide(c, 'accepted'), done: 'Accepted.' }), act('Reject', { run: () => decide(c, 'rejected'), done: 'Rejected.' })];
  const part = (name, ...what) => h('div', null, h('small.lab', null, name), what);
  const ours = (c) => {
    if (!helps) return c.note || '—';
    const input = h('input', { value: c.note, maxlength: 2000, placeholder: 'Add your own note…', 'aria-label': `Team comment on ${clause(c)}` });
    return h('div.noteline', null, input, act('Save', { run: () => put(`${base}/conditions/${c.id}/note`, { note: input.value }), done: 'Comment saved.' }));
  };
  const fields = (c = {}) => [{ name: 'quoted_text', label: 'Wording in the tender', type: 'area', value: c.quoted_text, required: true }, { name: 'risk', type: 'select', options: RISKS, value: c.risk },
    { name: 'comment', label: 'What it means', type: 'area', value: c.comment }, { name: 'action', label: 'What we should do', type: 'area', value: c.action }];
  return [
    live.length > 0 && note(high ? 'warn' : 'good', high ? 'alert' : 'check', h('b', null, `AI tender review${sample ? ' (simulated)' : ''}:`), ` ${live.length} key conditions analysed – `, h('b', null, `${high} high-risk`), `, ${live.filter((c) => c.risk === 'medium').length} medium. `,
      high ? 'Procurement timing is the main lever: the planner is already prioritising long-lead items against these clauses.' : 'No critical exposure found.'),
    live.map((c) => h('section.card.clause', null,
      h('div.hd', null, h('h2', null, clause(c)), riskBadge(c.risk), h('div.r', null, c.decision === 'pending' && badge('pending', 'To be decided'), c.source === 'ai' ? h('span.badge.ai', null, icon('spark'), c.simulated ? ' AI (simulated)' : ' AI') : badge('manual', 'Added by hand'), choices(c))),
      h('div.bd', null, part('Tender condition', c.quoted_text), h('div', null, part(c.source === 'ai' ? 'AI comment' : 'Comment', c.comment || '—'), part('Suggested procurement action', h('b', null, c.action || '—')), part('Team comment', ours(c)))))),
    !live.length && h('p.empty', null, 'No condition recorded yet.'),
    card('Decisions on the conditions', await table(found, [['Condition', clause], ['quoted_text', 'Wording'], ['risk', 'Risk'], ['source', 'From'], ['decision', 'Decision'], ['decided_by_name', 'Decided by'], ['decided_at', 'On']], {
      empty: 'No condition recorded yet.',
      acts: (c) => review && [
        choices(c),
        act('Edit', { title: clause(c), submit: 'Save', fields: fields(c), run: (v) => patch(`${base}/conditions/${c.id}`, { ...(v.risk ? { risk: v.risk } : {}), comment: v.comment ?? '', action: v.action ?? '', ...(v.quoted_text !== c.quoted_text ? { quoted_text: v.quoted_text, decision: 'corrected' } : {}) }) }),
        c.source !== 'ai' && act('Delete', { ask: 'Delete this condition?', danger: true, run: () => del(`${base}/conditions/${c.id}`) }),
      ],
    }), review && [
      ai.available && !ai.simulated && act('Read with AI', { run: () => post(`${base}/extract`), after: (r) => { changed(r.conditions.length ? `${r.conditions.length} conditions were found. Accept or reject each one.` : undefined); if (!r.conditions.length) toast(r.note || 'The AI found no condition.', true); } }),
      act('Add a condition', { submit: 'Add', fields: [{ name: 'kind', label: 'Condition', type: 'select', required: true, options: CONDITION.map((k) => [k, clause({ kind: k })]) }, ...fields()], run: (v) => post(`${base}/conditions`, { ...v, comment: v.comment ?? '', action: v.action ?? '' }) }),
    ], 'who agreed to what'),
  ];
}

async function tenderCharts(project) {
  const [plan, buying, money_] = await Promise.all([
    has('schedule.planning') && can('schedule.view') ? maybe(`schedule/projects/${project.id}`) : null,
    has('planner.schedule') && can('planner.view') ? maybe(`planner/projects/${project.id}`) : null,
    can('capex.view') ? maybe(`capex/projects/${project.id}/control`) : null]);
  const open = link('Open schedule', `#/schedule?project=${project.id}`, '.btn.em');
  const named = money_?.departments.filter((d) => d.name).sort((a, b) => b.allocation_paise - a.allocation_paise || DEPARTMENTS.indexOf(a.name) - DEPARTMENTS.indexOf(b.name)) ?? [];
  const loose = money_?.departments.find((d) => !d.name)?.boq_paise;
  return [
    plan && card('Project schedule, full duration', plan.drafted ? fullSchedule(plan) : h('p.empty', null, 'No schedule yet. It is drafted on the Project Schedule screen.'), open),
    named.length > 0 && card('CAPEX by department', [chart({ bare: true, axis: '₹ Cr', labels: named.map((d) => d.name), sets: [{ name: 'CAPEX allocation', values: named.map((d) => d.allocation_paise / 1e9), color: PAL.grey }, { name: 'BOQ value (CAPEX rate)', values: named.map((d) => d.boq_paise / 1e9), color: PAL.navy2 }] }), loose > 0 && muted(`${short(loose)} of the BOQ is not in any department yet, so it is not in this chart.`)], null, 'allocation vs BOQ value (₹ Cr)'),
    buying?.items.length > 0 && card('When each item is bought', overTime(buying.items.map((i) => ({ name: i.description, parts: [['buy', day(i.release_rfq_by, i.needed_on_site), i.needed_on_site, 'From RFQ to site']] })), [['buy', 'From releasing the RFQ to needed on site']]), link('Open the planner', `#/planner?project=${project.id}`), 'from the procurement plan'),
    !plan && !named.length && !buying?.items.length && h('p.empty', null, 'Nothing to draw yet.'),
  ];
}
const day = (from, to) => (from < to ? from : to);
/** Every activity from the first day to the last: the work, and under it the buying before it. */
function fullSchedule(s) {
  const at = (text) => Date.parse(`${text}T00:00:00Z`);
  const rows = [...s.activities].sort((a, b) => a.start.localeCompare(b.start));
  const first = at(s.start_date);
  const last = Math.max(at(s.finish), at(s.contract_finish));
  const left = (text) => Math.min(100, Math.max(0, ((at(text) - first) / (last - first)) * 100));
  const bar = (kind, from, to, text) => left(to) > left(from) && h(`i.${kind}`, { style: `left:${left(from)}%;width:${left(to) - left(from)}%`, title: `${text}: ${date(from)} to ${date(to)}` });
  const months = s.calendar.map((m, i) => [i ? left(`${m}-01`) : 0, m]);
  const brief = (text) => new Date(at(text)).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: '2-digit', timeZone: 'UTC' }).replace('Sept', 'Sep');
  const every = Math.ceil(months.length / 10);
  const now = today();
  const line = () => at(now) > first && at(now) < last && h('i.now', { style: `left:${left(now)}%` });
  return [
    h('p.g-key', null, [['buy', 'Quotes and order'], ['ship', 'Delivery'], ['work', 'Site work'], line() && ['now', 'Today']].filter(Boolean).map(([k, text]) => h('span', null, h(`i.${k}`), text))),
    h('div.scroll', null, h('div.gantt.full', { role: 'img', 'aria-label': rows.map((a) => `${a.name}: ${date(a.start)} to ${date(a.finish)}`).join('; ') },
      h('div.g-row.g-head', null, h('span', null, 'Activity'), h('div', null, months.map(([x, m], i) => i % every === 0 && h('small', { style: `left:${x}%` }, month(m))))),
      rows.map((a) => h('div.g-row', null, h('span', null, h('b', null, a.name), h('small', null, a.milestone ? brief(a.finish) : `${brief(a.start)} to ${brief(a.finish)}`)), h('div', null,
        months.slice(1).map(([x]) => h('i.line', { style: `left:${x}%` })), line(),
        a.buy && bar('buy', ...a.buy, 'Quotes and order'), a.deliver && bar('ship', ...a.deliver, 'Delivery'),
        a.milestone ? h('i.mile', { style: `left:${left(a.finish)}%` }) : bar('work', a.start, a.finish, a.name)))))),
  ];
}
const openPaper = (project, d) => act('Open', { run: async () => download((await get(`capex/projects/${project}/tender/documents/${d.document_id}/link`)).url), after: () => {} });
const departmentChart = (rows) => chart({ money: true, labels: rows.map((d) => d.name ?? 'Not in any department'), sets: [
  { name: 'Share of the budget', values: rows.map((d) => d.allocation_paise), color: PAL.grey }, { name: 'In the BOQ', values: rows.map((d) => d.boq_paise), color: PAL.navy2 }] });

/* ---------- Procurement Planner ---------- */

export const planner = (route) => page('AI Procurement Planner', 'When each item must be ordered to reach the site in time.', null, tabs(route, [
  ['plan', 'Plan', () => forProject(route, async (project) => {
    const [d, full] = await Promise.all([get(`planner/projects/${project.id}`), maybe(`projects/${project.id}`)]);
    const manage = can('planner.manage');
    return [
      boxes(d.counts),
      card('Items', await table(d.items, [['item_code', 'Code'], 'description', ['Quantity', (r) => `${value('quantity', r.quantity)} ${r.uom}`], ['needed_on_site', 'Needed on site'], ['lead_time_days', 'Lead time (days)'],
        ['release_rfq_by', 'Release RFQ by'], ['days_to_release', 'Days left'], ['delay_days', 'Days late'], ['ld_exposure_paise', 'Penalty at risk'], 'status', ['last_nudge', 'Reminded', (r) => (r.last_nudge ? date(r.last_nudge.sent_at) : '—')]], {
        empty: 'Nothing planned yet. “Plan from the BOQ” makes a first plan from the approved items.',
        acts: (r) => [
          !r.requisition_raised && has('requisitions.core') && can('requisitions.raise') && act('Ask for it', { title: `Requisition for ${r.description}`, submit: 'Save as draft', fields: [{ name: 'quantity', type: 'qty', required: true, value: plainQty(r) }, { name: 'required_by', type: 'date', required: true, value: r.needed_on_site },
            { name: 'priority', type: 'select', required: true, value: r.status === 'overdue' ? 'urgent' : 'normal', options: PRIORITY }, { ...departmentField(), options: async () => (await departments(project.id)).map((x) => [x.id, x.name]), depends: undefined }],
            run: (v) => post('requisitions', { kind: 'material', project_id: project.id, item_id: r.item_id, ...v }), after: (made) => go(`#/requisitions/${made.id}`) }),
          can('planner.notify') && !r.requisition_raised && act('Remind', { ask: 'Tell the people responsible about this item?', run: () => post(`planner/items/${r.id}/notify`), done: 'Reminder sent.' }),
          manage && act('Edit', { fields: [{ name: 'quantity', type: 'qty', required: true, value: plainQty(r) }, { name: 'needed_on_site', type: 'date', required: true, value: r.needed_on_site }, { name: 'lead_time_days', label: 'Lead time (days)', type: 'number', required: true, value: r.lead_time_days }, { name: 'note', type: 'area', value: r.note }],
            run: (v) => patch(`planner/items/${r.id}`, v), submit: 'Save' }),
          manage && act('Remove', { ask: `Take ${r.description} out of the plan?`, danger: true, run: () => del(`planner/items/${r.id}`) }),
        ],
      }), [can('planner.notify') && d.items.some((i) => ['overdue', 'due_soon'].includes(i.status) && !i.last_nudge) && act('Remind about all due items', { ask: 'The project’s team gets one message with every item that is due and was not mentioned before.', run: () => post(`planner/projects/${project.id}/notify`), done: 'Reminder sent.' }),
      manage && act('Plan from the BOQ', { ask: 'Every approved item that is not planned yet is added. Its date comes from the project’s start and length and from when such items are usually needed. Check the dates afterwards.', submit: 'Make the plan',
        fields: [{ name: 'start_date', label: 'Project starts', type: 'date', required: true, value: full?.start_date }, { name: 'months', label: 'Length (months)', type: 'number', required: true, value: full?.duration_months }],
        run: (v) => post(`planner/projects/${project.id}/from-boq`, v), after: (r) => toast(r.added ? `${r.added} items planned.` : 'Nothing to add: every item with an approved quantity is planned.') }),
      manage && act('Add an item', { primary: true, fields: [{ name: 'project_line_id', label: 'Item', type: 'select', required: true, wide: true, help: 'From the project’s approved items in Material Master.',
        options: async () => (await projectLines(project.id)).map((l) => [l.id, `${l.item_code} · ${l.description} (${l.uom})`]) },
      { name: 'quantity', type: 'qty', required: true }, { name: 'needed_on_site', type: 'date', required: true }, { name: 'lead_time_days', label: 'Lead time (days)', type: 'number', required: true }, { name: 'note', type: 'area' }],
      run: (v) => post(`planner/projects/${project.id}/items`, v) })]),
      absent(d.not_available),
    ];
  })],
  ['all', 'All projects', async () => {
    const d = await get('planner/all');
    const sum = (k) => d.projects.reduce((s, p) => s + (p.counts[k] ?? 0), 0);
    return [boxes([['Live projects', String(d.projects.length)], ['Items still to ask for', String(d.items.length)], ['Overdue', String(sum('overdue_to_procure'))], ['Due soon', String(sum('due_soon'))], ['Penalty at risk', short(sum('ld_exposure_paise'))]]),
      card('What all projects still need', await table(d.items, [['item_code', 'Code'], 'description', ['Total quantity', (r) => `${number(r.quantity)} ${r.uom}`], ['Projects', (r) => r.projects.map((p) => `${p.code}: ${number(p.quantity)}`).join(', ')], ['release_rfq_by', 'First RFQ by'], ['delay_days', 'Days late'], 'status'],
        { empty: 'Nothing is waiting to be asked for.' }), null, 'the same item for several projects is on one line'),
      card('By project', await table(d.projects, [['code', 'Project'], 'name', ['Planned', (p) => String(p.counts.items_in_plan)], ['Overdue', (p) => String(p.counts.overdue_to_procure)], ['Due soon', (p) => String(p.counts.due_soon)], ['Asked for', (p) => String(p.counts.requisition_raised)], ['Penalty at risk', (p) => short(p.counts.ld_exposure_paise)]], { open: (p) => `#/planner?project=${p.id}` })),
      absent(d.not_available)];
  }],
  ['log', 'Reminders sent', () => forProject(route, async (project) => card('Reminders sent', await anyTable(await get(`planner/projects/${project.id}/log`))))],
]));

/* ---------- Projects & Budget ---------- */

const projectFields = (p = {}) => [
  { name: 'name', required: true, value: p.name }, { name: 'client', value: p.client },
  { name: 'contract_value_paise', label: 'Contract value (₹)', type: 'money', value: p.contract_value_paise }, { name: 'duration_months', label: 'Duration (months)', type: 'number', value: p.duration_months },
  { name: 'start_date', type: 'date', value: p.start_date }, { name: 'state', value: p.state }, { name: 'location', value: p.location },
];
export async function budget(route) {
  const manage = can('projects.manage');
  const plans = has('capex.setup') && can('capex.view') ? await maybe('capex/plans') : null;
  if (route.id) {
    const [p, depts, team] = await Promise.all([get(`projects/${route.id}`), get(`projects/${route.id}/departments`), maybe(`project-teams/${route.id}`)]);
    const plan = plans && await maybe(`capex/projects/${p.id}/plan`);
    const c = plans && await maybe(`capex/projects/${p.id}/control`);
    const papers = has('capex.setup') && can('capex.tender.view') ? await maybe(`capex/projects/${p.id}/tender/documents`) : null;
    return page(`${p.code} · ${p.name}`, null, [back('Projects', '#/budget'),
      manage && act('Edit', { fields: projectFields(p), run: (v) => patch(`projects/${p.id}`, v), submit: 'Save' }),
      manage && act('Change status', { fields: [{ name: 'status', type: 'select', required: true, value: p.status, options: ['draft', 'active', 'on_hold', 'closed'] }], run: (v) => post(`projects/${p.id}/status`, v) })],
    tabs(route, [
      ['money', 'Budget', async () => [c && boxes(LINE.map(([k, name]) => [name, short(c.project[k])])),
        !plan && muted('No approved CAPEX plan for this project, or you may not see it.'),
        c && h('div.grid2', null, card('From tender to order', funnel([c.project])), c.departments.length > 0 && card('Budget and BOQ by department', departmentChart(c.departments))),
        c?.items && card('Each material against its budget', await table(c.items, ITEM(), { empty: 'This project has no approved material yet.' }), null, 'values without GST or freight'),
        plan && can('capex.manage') && card('Bought before this system', muted('Type in once what the project had already ordered, so that its budget is right from the first day.'), before(p.id))]],
      ['boq', 'BOQ & margin', async () => card('Tender rate and budget rate', c?.items ? await table(c.items, [['item_code', 'Code'], 'description', ['Approved', (i) => (i.approved_qty === null ? '—' : `${number(i.approved_qty)} ${i.uom}`)], ['tender_rate_paise', 'Tender rate'], ['capex_rate_paise', 'Budget rate'], ['margin_bp', 'Margin'], ['tender_value_paise', 'Tender value'], ['capex_value_paise', 'Budget value'], ['last_rate_paise', 'Last rate paid']]) : muted('This needs Material Master and permission to see budgets.'),
        has('costing.control') && can('costing.view') && link('Open Cost & Margin', `#/costing?project=${p.id}`))],
      papers && ['papers', 'Documents', async () => card('Documents', await table(papers, [['filename', 'File'], 'purpose', ['uploaded_at', 'Received'], 'status'], { empty: 'No document yet.', acts: (d) => openPaper(p.id, d) }), link('Tender & Project Plan', `#/tender?project=${p.id}`))],
      ['about', 'Project and people', async () => [
    card('Project', await details(p)),
    plan && card('CAPEX plan', await details(plan)),
    card('Departments', await table(depts, [['name', 'Department'], ['head_user_id', 'Head'], ['capex_share_bp', 'Budget share']]),
      manage && act('Edit departments', { fields: departmentFields(depts), run: (v) => put(`projects/${p.id}/departments`, v), submit: 'Save' })),
    team && card('Team', await table(team.members, [['full_name', 'Name'], ['Roles', (m) => m.roles.map((r) => human(r.project_role)).join(', ')], 'status']), link('Manage the team', `#/teams?project=${p.id}`))]],
    ]));
  }
  const only = route.params.get('project_id');
  const all = (await get('projects', { status: route.params.get('status') })).filter((p) => !only || p.id === only);
  const of = new Map((plans ?? []).map((x) => [x.project_id, x]));
  const shown = (plans ?? []).filter((x) => all.some((p) => p.id === x.project_id));
  const line = (plans ? await maybe('capex/control') : null)?.filter((x) => !only || x.project_id === only);
  const total = (k) => (shown.length ? shown.reduce((s, x) => s + (x[k] ?? 0), 0) : null);
  return page('Projects & Budget', 'Every project with its approved budget and what has been ordered.', manage && [
    act('New project', { primary: true, fields: [{ name: 'code', required: true, help: 'A short unique code.' }, ...projectFields(), { name: 'business_model', type: 'select', required: true, options: MODELS }],
      run: (v) => post('projects', v), after: (p) => go(`#/budget/${p.id}`) }),
    has('capex.setup') && can('capex.manage') && link('Set up from a tender', '#/setup', '.btn')],
  boxes([['Projects', String(all.length)], ['Tender value', short(total('tender_value_paise'))], ['CAPEX budget', short(total('capex_budget_paise'))], ['Ordered', short(total('committed_paise'))]]),
  filters(route, [['status', 'Status', ['draft', 'active', 'on_hold', 'closed']]]),
  card(null, await table(all.map((p) => ({ ...of.get(p.id), ...p })), ['code', 'name', ['business_model', 'Kind'], 'status', 'client', 'start_date', ['contract_value_paise', 'Contract'], ['capex_budget_paise', 'CAPEX budget'], ['committed_paise', 'Ordered']],
    { open: (p) => `#/budget/${p.id}` })),
  line?.length > 0 && [card('From tender to what is left', await table(line, [['code', 'Project'], ...LINE], { open: (p) => `#/budget/${p.project_id}` }), null, 'values without GST'),
    card('All projects together', funnel(line))]);
}
/** A project's money, in the order it is used. */
const LINE = [['tender_value_paise', 'Tender'], ['capex_budget_paise', 'Budget'], ['asked_paise', 'Asked for, not ordered'], ['at_rfq_paise', 'of which at RFQ'], ['committed_paise', 'Ordered'], ['received_paise', 'Received'], ['remaining_paise', 'Left'], ['after_asked_paise', 'Left after all requests']];
const STEPS = LINE.filter(([k]) => !['remaining_paise', 'after_asked_paise', 'at_rfq_paise'].includes(k));
function funnel(rows) {
  const sum = (k) => (rows.some((r) => r[k] !== null) ? rows.reduce((s, r) => s + (r[k] ?? 0), 0) : null);
  const known = STEPS.map(([k, name]) => [name, sum(k)]).filter(([, v]) => v !== null);
  return known.some(([, v]) => v) ? chart({ kind: 'across', money: true, labels: known.map(([n]) => n), sets: [{ name: '', values: known.map(([, v]) => v), color: PAL.navy2 }] }) : h('p.empty', null, 'Nothing to draw yet.');
}
const WARNING = { over_budget: 'Over budget', over_quantity: 'More than approved ordered', rate_above_tender: 'Rate above tender', rate_above_budget: 'Rate above budget', asked_above_left: 'Asked for more than is left' };
const ITEM = () => [['item_code', 'Code'], 'description', ['tender_value_paise', 'Tender value'], ['capex_value_paise', 'Budget'], ['committed_paise', 'Ordered'], ['Quantity ordered', (i) => `${number(i.ordered_qty)} ${i.uom}`], ['Left to order', (i) => (i.left_qty === null ? '—' : number(i.left_qty))], ['last_rate_paise', 'Last rate'], ['remaining_paise', 'Budget left'],
  ['Check', (i) => (i.warning ? badge('overdue', WARNING[i.warning]) : badge('approved', i.capex_value_paise === null ? 'No limit set' : 'Within budget'))]];
const before = (id) => act('Enter earlier purchases', { ask: 'This replaces what was entered before. Values without GST.', submit: 'Save', fields: [
  { name: 'orders', label: 'Number of orders', type: 'number', required: true }, { name: 'received_paise', label: 'Of this, already received (₹)', type: 'money', required: true }, { name: 'saving_paise', label: 'Saved against the tender (₹)', type: 'money', value: 0 },
  { name: 'by_month', label: 'Ordered, by month', type: 'lines', required: true, more: 'Add a month', fields: [{ name: 'month', label: 'Any day of the month', type: 'date', required: true }, { name: 'committed_paise', label: 'Ordered (₹)', type: 'money', required: true }] }],
run: (v) => put(`capex/projects/${id}/opening`, { ...v, saving_paise: v.saving_paise ?? 0, by_month: v.by_month.map((m) => ({ ...m, month: m.month.slice(0, 7) })), committed_paise: v.by_month.reduce((s, m) => s + m.committed_paise, 0) }) });
const plainQty = (r) => value('quantity', r.quantity).replaceAll(',', '');

/* ---------- Material Master: the screen already connected, shown here ---------- */

export async function materialMaster(route) {
  document.getElementById('main').className = 'frame';
  await get('auth/session');   // so that an ended session is noticed here, not inside
  return h('iframe', { src: `/material-master/index.html${route.params.get('project_id') ? `#${route.params.get('project_id')}` : ''}`, title: 'Material Master' });
}

/* ---------- Service Master ---------- */

const serviceFields = (s = {}) => [
  { name: 'title', required: true, value: s.title }, { name: 'unit', required: true, value: s.unit },
  { name: 'category_id', label: 'Category', type: 'select', value: s.category_id, options: async () => (await get('services/categories')).map((c) => [c.id, c.name]) },
  { name: 'sac_code', label: 'SAC code', value: s.sac_code }, { name: 'scope_of_work', type: 'area', value: s.scope_of_work },
];
export function serviceMaster(route) {
  const manage = can('services.manage');
  return page('Service Master', 'The services your company buys, and their approved rates on each project.', null, tabs(route, [
    ['items', 'Services', async () => {
      const cats = await get('services/categories');
      const after = route.params.get('after');
      const found = await get('services/items', { project_id: route.params.get('project_id'), search: route.params.get('q'), category_id: route.params.get('category'), status: route.params.get('status'), after_code: after, limit: 100 });
      const cat = new Map(cats.map((c) => [c.id, c.name]));
      return [filters(route, [['q', 'Search', 'text'], ['category', 'Category', cats.map((c) => [c.id, c.name])], ['status', 'Status', ['active', 'inactive']]]),
        card(`${found.total} services`, await table(found.items, [['service_code', 'Code'], 'title', ['Category', (s) => cat.get(s.category_id) ?? '—'], 'unit', ['sac_code', 'SAC'], 'scope_of_work', 'status'], {
          acts: (s) => manage && [act('Edit', { fields: serviceFields(s), run: (v) => patch(`services/items/${s.id}`, v), submit: 'Save' }),
            s.status === 'active' ? act('Deactivate', { ask: `Stop using ${s.title} on new orders?`, run: () => post(`services/items/${s.id}/deactivate`) }) : act('Activate', { run: () => post(`services/items/${s.id}/activate`) })],
        }), manage && act('Add a service', { primary: true, fields: [{ name: 'service_code', label: 'Code', required: true }, ...serviceFields()], run: (v) => post('services/items', v) })),
        after && link('First page', route.link({ after: null })), ' ', found.next && link('Next page', route.link({ after: found.next.after_code }))];
    }],
    ['categories', 'Categories', async () => card('Categories', await table(await get('services/categories'), ['code', 'name'], {
      acts: (c) => manage && [act('Rename', { fields: [{ name: 'name', required: true, value: c.name }], run: (v) => patch(`services/categories/${c.id}`, v), submit: 'Save' })] }),
    manage && act('Add a category', { fields: [{ name: 'code', required: true }, { name: 'name', required: true }], run: (v) => post('services/categories', v) }))],
    ['rates', 'Project rates', () => forProject(route, async (project) => {
      const rate = (r = {}) => [{ name: 'tender_rate_paise', label: 'Tender rate (₹)', type: 'money', value: r.tender_rate_paise }, { name: 'capex_rate_paise', label: 'CAPEX rate (₹)', type: 'money', value: r.capex_rate_paise }, { name: 'approved_qty', label: 'Approved quantity', type: 'qty', value: r.approved_qty }];
      const set = (item, v) => put(`services/projects/${project.id}/items/${item}`, v);
      return card('Approved rates', await table(await get(`services/projects/${project.id}/items`), [['service_code', 'Code'], 'title', 'unit', ['tender_rate_paise', 'Tender rate'], ['capex_rate_paise', 'CAPEX rate'], 'approved_qty', 'source'],
        { acts: (r) => manage && [act('Edit', { fields: rate(r), run: (v) => set(r.item_id, v), submit: 'Save' })] }),
      manage && act('Add a service to this project', { fields: [{ name: 'item_id', label: 'Service', type: 'select', required: true, options: pick.services, wide: true }, ...rate()], run: ({ item_id, ...v }) => set(item_id, v) }));
    })],
    manage && ['imports', 'Import a file', () => imports('services')],
  ]));
}
async function imports(module) {
  const [past, columns] = await Promise.all([get(`${module}/imports`), get(`${module}/imports/columns`)]);
  return [muted(`Columns for the list: ${columns.items.join(', ')}. For project rates: ${columns.project_lines.join(', ')}.`),
    card('Files', await table(past, ['filename', 'kind', 'status', ['rows_total', 'Rows'], ['rows_accepted', 'Accepted'], ['rows_rejected', 'Rejected'], ['created_at', 'Uploaded'], ['created_by', 'By']], {
      acts: (i) => [act('See rows', { run: () => get(`${module}/imports/${i.id}`), after: showImport }),
        i.status === 'checked' && act('Save its rows', { ask: `Save ${i.rows_accepted} accepted rows?`, run: () => post(`${module}/imports/${i.id}/confirm`) }),
        i.status === 'checked' && act('Drop', { run: () => post(`${module}/imports/${i.id}/cancel`) })],
    }), act('Upload a file', { fields: [{ name: 'kind', type: 'select', required: true, value: 'items', options: [['items', 'The list of services'], ['project_lines', 'A project’s rates']] }, projectField({ required: false, help: 'Only for a project’s rates.' }), { name: 'file', type: 'file', required: true, accept: '.csv,.xlsx' }],
      run: (v) => upload(`${module}/imports`, v), done: 'Checked. Nothing is saved until you choose “Save its rows”.' }))];
}
async function showImport(i) {

  dialog({ title: i.filename, body: h('div', null, await details({ errors: i.errors.map((e) => (typeof e === 'string' ? { error: e } : e)), accepted_rows: i.accepted_rows })) });
}

/* ---------- Requisitions ---------- */

const KINDS = [['material', 'Material'], ['service', 'Service'], ['small_store', 'Small store item']];
const STATUS = ['draft', 'pending_approval', 'clarification', 'approved', 'rejected', 'withdrawn'];
const storesOf = async (project) => (project ? (await get('requisitions/stores', { project_id: project })).map((s) => [s.id, s.name]) : []);
const STORE = (project) => ({ name: 'store_id', label: 'For which store', type: 'select', depends: project ? undefined : 'project_id', options: (v) => storesOf(project ?? v.project_id) });
const PLACE = { name: 'location', label: 'Delivery place', help: 'Only if it does not go to a store.' };
const COMMON = (department) => [{ name: 'quantity', type: 'qty', required: true }, { name: 'required_by', type: 'date', required: true },
  { name: 'priority', type: 'select', required: true, value: 'normal', options: PRIORITY }, departmentField({ value: department }), STORE(), PLACE];
const LAST = () => [{ name: 'specification', type: 'area' }, { name: 'remarks', type: 'area' }];
const fromPaise = (p) => (p === null || p === undefined ? null : String(p / 100));
/** Small items asked for before, offered while one is typed. */
const earlier = async () => (await get('requisitions/small-items')).map((s) => [s.description, { uom: s.uom, estimated_rate_paise: fromPaise(s.estimated_rate_paise) }]);
/** What stores hold of the chosen material, and how much may still be asked for. */
const inStore = async (v) => {
  if (!v.project_id || !v.item_id) return null;
  const s = await get('requisitions/before-asking', { project_id: v.project_id, item_id: v.item_id });
  return [s.left !== null && `${number(s.left)} ${s.uom} of the approved quantity is left to ask for`, s.on_hand !== null && `${number(s.on_hand)} ${s.uom} in this project’s stores`, s.spare_elsewhere !== null && Number(s.spare_elsewhere) > 0 && `${number(s.spare_elsewhere)} ${s.uom} spare in other projects’ stores: a transfer may be cheaper`].filter(Boolean).join('. ');
};
const FROM_MASTER = { name: 'from_master', label: 'From the service list', type: 'select', wide: true, depends: 'project_id', help: 'Fills in the rest. Leave it empty for work that is not on the list.',
  options: async (v) => { const found = v.project_id ? (await maybe(`services/projects/${v.project_id}/items`)) ?? [] : []; listed.clear(); for (const s of found) listed.set(s.item_id, s); return found.map((s) => [s.item_id, `${s.service_code} · ${s.title} (${s.unit})`]); },
  fills: (id) => { const s = listed.get(id); return s && { description: s.title, uom: s.unit, sac_code: s.sac_code, estimated_rate_paise: fromPaise(s.capex_rate_paise ?? s.tender_rate_paise) }; } };
const listed = new Map();
/** What became of an approved requisition, in words. */
const STAGE = { rfq: { draft: 'RFQ being prepared', pending_release: 'RFQ waiting for release', open: 'Vendors are quoting', closed: 'RFQ closed', cancelled: 'RFQ cancelled' }, award: { pending_approval: 'Award waiting for approval', approved: 'Vendor chosen' }, order: { issued: 'Ordered', acknowledged: 'Order accepted by the vendor', closed: 'Delivered' }, call_off: { ordered: 'Called off from a bulk order' }, service_order: { draft: 'Service order being written', pending_approval: 'Service order waiting for approval', approved: 'Service order approved', released: 'Ordered', acknowledged: 'Order accepted by the contractor', in_progress: 'Work under way', completed: 'Work completed', closed: 'Work completed' } };
const stageOf = (s) => STAGE[s.what]?.[s.status] ?? human(s.status);
const stage = (r) => (r.status !== 'approved' ? '—' : r.stage ? stageOf(r.stage) : 'Waiting for an RFQ');
const raise = (kind, name, fields, f) => act(name, { fields: [projectField({ wide: true, value: f.project_id }), ...fields, ...COMMON(f.department_id), ...LAST()], submit: 'Save as draft',
  run: ({ from_master, ...v }) => post('requisitions', { kind, ...v }), after: (r) => go(`#/requisitions/${r.id}`), primary: kind === 'material' });

export async function requisitions(route) {
  const raiser = can('requisitions.raise');
  if (route.id) return requisition(route.id);
  const f = Object.fromEntries(['project_id', 'department_id', 'status', 'kind', 'priority', 'search'].map((k) => [k, route.params.get(k)]));
  const mine = route.params.get('mine') === 'true';
  const [rows, sums] = await Promise.all([get('requisitions', { ...f, mine, urgent_first: true }), get('requisitions/summary', { project_id: f.project_id })]);
  const sum = (k) => sums.projects.reduce((s, p) => s + p[k], 0);
  return page('Requisitions', 'What the sites need, and where each request stands.', raiser && [
    raise('material', 'Request a material', [{ name: 'item_id', label: 'Material', type: 'select', required: true, wide: true, depends: 'project_id', help: 'From the project’s approved items.',
      options: async (v) => (v.project_id ? (await projectLines(v.project_id)).map((l) => [l.item_id, `${l.item_code} · ${l.description} (${l.uom})`]) : []) },
    { name: 'stock', type: 'note', tell: inStore }, { name: 'stock_justification', label: 'Why buy, if stores already have it', type: 'area' }], f),
    raise('service', 'Request a service', [has('services.core') && FROM_MASTER, { name: 'description', required: true, wide: true }, { name: 'uom', required: true }, { name: 'estimated_rate_paise', label: 'Estimated rate (₹)', type: 'money' }, { name: 'sac_code', label: 'SAC code' }, { name: 'scope', type: 'area' }], f),
    raise('small_store', 'Small item', [{ name: 'description', required: true, wide: true, suggest: earlier, help: 'Items asked for before are offered as you type.' }, { name: 'uom', required: true }, { name: 'estimated_rate_paise', label: 'Estimated rate (₹)', type: 'money' }], f),
    severalItems(f),
    act('Upload many', { ask: 'One sheet for one project. Every row is checked; if any is wrong, none is saved.', fields: [projectField(), { name: 'file', type: 'file', required: true, accept: '.csv,.xlsx' }], run: (v) => upload('requisitions/bulk', v), done: 'Saved as drafts.' }),
    h('button.btn', { type: 'button', onclick: () => get('requisitions/template').then((t) => save('goxl-requisitions.csv', `${t.columns.join(',')}\n`), report) }, 'Sheet template')],
  boxes([['Raised', String(sum('raised'))], ['Waiting for approval', String(sum('awaiting_approval'))], ['Approved', String(sum('approved'))], ['Rejected', String(sum('rejected'))], ['Approved value', short(sum('approved_value_paise'))]]),
  filters(route, [['project_id', 'Project', pick.projects], ['department_id', 'Department', () => pick.departments(f.project_id)], ['status', 'Status', STATUS], ['kind', 'Kind', KINDS], ['priority', 'Priority', PRIORITY], ['search', 'Find', 'text'], ['mine', 'Raised by', [['true', 'Me']]]]),
  card(null, await table(rows, ['number', 'description', ['project_id', 'Project'], ['department_id', 'Department'], ['Quantity', (r) => `${value('quantity', r.quantity)} ${r.uom}`], 'required_by', 'priority', ['estimated_value_paise', 'Estimate'], 'status', ['Now', stage], ['raised_by', 'Raised by']],
    { open: (r) => `#/requisitions/${r.id}`, empty: 'No requisition matches.' })));
}
/** Items needed for the same work on one form, approved together. The project comes first: what can be asked for depends on it. */
function severalItems(f) {
  const lines = {
    material: async (project) => { const options = (await projectLines(project)).map((l) => [l.item_id, `${l.item_code} · ${l.description} (${l.uom})`]); return [{ name: 'item_id', label: 'Material', type: 'select', required: true, options }]; },
    service: () => [{ name: 'description', required: true, suggest: earlier }, { name: 'uom', required: true }, { name: 'estimated_rate_paise', label: 'Estimated rate (₹)', type: 'money' }],
  };
  lines.small_store = lines.service;
  return act('Request several items', { ask: 'All of them go for approval together, as one request.', submit: 'Next', fields: [projectField({ wide: true, value: f.project_id }), { name: 'kind', label: 'What is needed', type: 'select', required: true, value: 'material', options: KINDS }],
    run: async (v) => ({ ...v, fields: await lines[v.kind](v.project_id) }),
    after: ({ project_id, kind, fields }) => dialog({ title: 'Request several items', wide: true, submit: 'Save as draft',
      fields: [{ name: 'lines', label: 'Items', type: 'lines', required: true, value: [{}, {}], more: 'Add an item', fields: [...fields, { name: 'quantity', type: 'qty', required: true }, { name: 'remarks' }] },
        { name: 'required_by', type: 'date', required: true }, { name: 'priority', type: 'select', required: true, value: 'normal', options: PRIORITY }, { name: 'department_id', label: 'Department', type: 'select', value: f.department_id, options: () => pick.departments(project_id) }, STORE(project_id), PLACE],
      run: (v) => post('requisitions/package', { project_id, ...filled(v), lines: v.lines.map((l) => ({ kind, ...filled(l) })) }), after: (made) => go(`#/requisitions/${made[0].id}`) }) });
}
/** From the approval to the order, each step with its link for whoever may open it. */
function journey(r) {
  const open = { rfq: can('rfq.view', 'rfq.view_all') && '#/rfq/', award: can('quotations.view', 'quotations.view_all') && '#/comparison/', order: can('purchase_orders.view', 'purchase_orders.view_all') && '#/orders/', call_off: can('purchase_orders.view', 'purchase_orders.view_all') && '#/orders/', service_order: can('service_orders.view') && '#/services/' };
  const name = (s) => (s.id && open[s.what] ? link(s.what === 'award' ? 'Award' : s.number ?? 'Order', open[s.what] + s.id) : s.what === 'award' ? 'Award' : s.number ?? 'Order');
  const at = r.steps.map((s, i) => [name(s), i < r.steps.length - 1 || s.status === 'closed' ? 'done' : 'now', `${stageOf(s)}${s.due ? `, ${s.what === 'rfq' ? 'quotes by' : 'due'} ${date(s.due)}` : ''}`]);
  const ordered = r.steps.some((s) => ['order', 'call_off', 'service_order'].includes(s.what));
  return track([['Approved', 'done', value('decided_at', r.decided_at)], ...at, !r.steps.length && ['RFQ', 'now', 'Waiting for procurement'], !ordered && ['Order', 'todo']]);
}
async function requisition(id) {
  const [r, papers] = await Promise.all([get(`requisitions/${id}`), get(`requisitions/${id}/documents`)]);
  const raiser = can('requisitions.raise');
  const live = ['draft', 'pending_approval', 'clarification'].includes(r.status);
  return page(r.number, r.description, [back('Requisitions', '#/requisitions'), badge(r.status),
    raiser && r.status === 'draft' && act('Send for approval', { primary: true, run: () => post(`requisitions/${id}/submit`), done: 'Sent for approval.' }),
    raiser && live && act('Withdraw', { danger: true, fields: [reason(false)], run: (v) => post(`requisitions/${id}/withdraw`, v) }),
    r.status === 'approved' && has('rfq.core') && can('rfq.create') && link('Make an RFQ', '#/rfq?tab=queue', '.btn'),
    r.status === 'approved' && r.kind === 'service' && !r.steps.some((s) => s.status !== 'cancelled') && has('service_orders.orders') && can('service_orders.create') && link('Order directly from a contractor', `#/services?requisition=${id}`, '.btn')],
  card('Request', await details(r, { skip: ['approval', 'number', 'status', 'package', 'package_id', 'steps'] })),
  r.status === 'approved' && card('What happened next', journey(r)),
  r.package.length > 1 && card('Asked for together', await table(r.package, ['number', 'description', ['Quantity', (p) => `${value('quantity', p.quantity)} ${p.uom}`], ['estimated_value_paise', 'Estimate'], 'status'], { open: (p) => `#/requisitions/${p.id}` }), null, 'sent for approval as one'),
  card('Drawings and papers', await table(papers, [['filename', 'File'], 'purpose', ['uploaded_at', 'Added']], { empty: 'No file attached.' }),
    raiser && live && act('Attach a file', { fields: [{ name: 'purpose', type: 'select', required: true, options: ['drawing', 'specification', 'other'] }, { name: 'file', type: 'file', required: true }], run: (v) => upload(`requisitions/${id}/documents`, v) })),
  r.approval && card('Approval', await approvalTrail(r.approval), r.status !== 'draft' && link('Open the approval', `#/approvals/${r.approval.id}`)));
}

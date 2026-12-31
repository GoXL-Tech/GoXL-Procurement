/* Material Master, phase 3: a material on one project, how much of it was ordered, and what
 * the company has paid for it. Loaded after app.js and built on its helpers.
 *
 *   GET /projects                                            the projects this person may see
 *   GET /materials/projects/{project}/items                  the materials on one project
 *   PUT /materials/projects/{project}/items/{item}           assign one, or change its rates
 *   GET /materials/projects/{project}/items/{item}/quantities
 *   GET /materials/items/{item}/prices                       a licence of its own
 *
 * Rules this file adds to those in app.js:
 *  - The PUT replaces the whole line: whatever is left out becomes empty, and the source
 *    becomes "manual". So the line is read again just before saving and every value the
 *    person did not touch is sent back as it is stored, source and reference included.
 *  - Money is whole paise and quantities are decimal text. Neither goes through a fraction.
 *  - Empty and zero are different, on the screen and in what is sent.
 *  - Every total is the back end's own. Nothing is worked out here.
 *  - A refusal belongs to the part that was refused: no prices, or one closed project, does
 *    not take away anything else.
 */
'use strict';

const FILL_PAGES = 10;      // at most this many catalogue pages of 200 to complete a list
const PICK = 20;            // how many search results "Assign material" shows
const MOVEMENTS = 50;       // the back end sends the newest 50 and no more

Object.assign(api, {
  projects: () => call('/projects'),
  lines: async (project) =>
    (await call(`/materials/projects/${encodeURIComponent(project)}/items`)).map(tidyLine),
  setLine: (project, item, body) => call(
    `/materials/projects/${encodeURIComponent(project)}/items/${encodeURIComponent(item)}`,
    { method: 'PUT', body },
  ),
  quantities: (project, item) => call(
    `/materials/projects/${encodeURIComponent(project)}/items/${encodeURIComponent(item)}/quantities`,
  ),
  prices: (item, limit) => call(`/materials/items/${encodeURIComponent(item)}/prices?limit=${limit}`),
});

const nothingChosen = () => ({
  projects: null,           // null until a real answer arrives
  projectId: '',
  lines: [],
  linesLoaded: false,
  materials: new Map(),     // item id -> the catalogue's own record, for the lines on screen
  filling: false,
  projectBusy: '',          // what is being loaded, in words
  projectError: null,       // { message, retry }
  line: null,               // the line whose details are open
  lineForm: null,           // { item, base, start } while rates are being typed
});

Object.assign(state, {
  // Numbered like listRun in app.js: a reply that lost its number is dropped.
  projectRun: 0, lineRun: 0, priceRun: 0, pickRun: 0,
  ...nothingChosen(),
});

/* ---------- money and quantities ---------- */

/** Groups that make sense: 72000, 72,000, 1,00,000 or 100,000. Not "1,5", which may be
 *  somebody's one and a half. */
const WHOLE = /^(\d+|\d{1,3}(,\d{2,3})*,\d{3})$/;

function splitNumber(text, { decimals, digits }) {
  const typed = text.trim().replace(/^₹\s*/, '');
  if (!typed) return null;
  if (/^-/.test(typed)) throw new Error('This cannot be negative.');
  const [whole, part = '', more] = typed.split('.');
  if (more !== undefined || !WHOLE.test(whole) || !/^\d*$/.test(part) || typed.endsWith('.')) {
    throw new Error('Enter a number, for example 72000 or 72,000.50.');
  }
  if (part.length > decimals) throw new Error(`Use at most ${decimals} decimal places.`);
  const plain = whole.replaceAll(',', '').replace(/^0+(?=\d)/, '');
  if (plain.length > digits) throw new Error('This number is too large.');
  return [plain, part];
}

/** "72,000.5" -> 7200050, or null when nothing was typed. */
function readRupees(text) {
  const parts = splitNumber(text, { decimals: 2, digits: 13 });
  return parts && Number(parts[0] + parts[1].padEnd(2, '0'));
}

/** A quantity as plain decimal text, or null. The column holds 14 digits and 4 decimals. */
function readQuantity(text) {
  const parts = splitNumber(text, { decimals: 4, digits: 14 });
  return parts && tidyDecimal(parts.join('.'));
}

/** "100.0000" and "100." are "100". */
const tidyDecimal = (text) => (text.includes('.') ? text.replace(/\.?0*$/, '') : text);

/** Digits in Indian groups: 1234567 -> 12,34,567. */
function grouped(decimal) {
  const [, sign, whole, part] = /^(-?)(\d+)(\..+)?$/.exec(decimal) ?? [];
  if (whole === undefined) return decimal;
  return `${sign}${BigInt(whole).toLocaleString('en-IN')}${part ?? ''}`;
}

function rupeeText(paise) {          // for the form: 7200050 -> "72000.50"
  if (paise === null) return '';
  const digits = String(paise).padStart(3, '0');
  return `${digits.slice(0, -2)}.${digits.slice(-2)}`.replace(/\.00$/, '');
}

function rupees(paise) {             // for reading: "₹72,000.50", or a dash for no value
  if (paise === null || paise === undefined) return NOTHING;
  if (!Number.isSafeInteger(paise)) return 'Too large to show exactly';
  const digits = String(paise).padStart(3, '0');
  return `₹${grouped(digits.slice(0, -2))}.${digits.slice(-2)}`;
}

const quantity = (text, unit) =>
  (text === null ? NOTHING : `${grouped(tidyDecimal(text))}${unit ? ` ${unit}` : ''}`);

const tidyLine = (line) => ({
  ...line,
  approved_qty: line.approved_qty === null ? null : tidyDecimal(line.approved_qty),
});

const LINE = {
  tender_rate_paise: { label: 'Tender rate', read: readRupees, edit: rupeeText, show: rupees },
  capex_rate_paise: { label: 'CAPEX rate', read: readRupees, edit: rupeeText, show: rupees },
  benchmark_rate_paise: { label: 'Benchmark rate', read: readRupees, edit: rupeeText, show: rupees },
  approved_qty: {
    label: 'Approved quantity', read: readQuantity, edit: (v) => v ?? '', show: (v) => quantity(v),
  },
};

/** Where a project line came from. The reference is an id, so it is shown in the details. */
const SOURCES = { manual: 'Entered by hand', boq: 'Bill of quantities', import: 'Bulk upload' };
const sourceName = (source) => SOURCES[source] ?? source;

/* ---------- drawing the project part ---------- */

const project = () => state.projects?.find((p) => p.id === state.projectId);
const projectName = (p) => `${p.code} · ${p.name}`;

function openView(view) {
  state.view = view;
  say('notice', '');
  show('catalogue');
  if (view === 'project' && !state.projectBusy) refreshProject();
  if (view === 'upload') openUploads();
}

function renderProjectChoices() {
  const status = { draft: 'draft', on_hold: 'on hold', closed: 'closed' };
  for (const id of ['pProject', 'uProject']) {
    $(id).replaceChildren(
      new Option('Choose a project', ''),
      ...(state.projects ?? []).map((p) => new Option(
        status[p.status] ? `${projectName(p)} (${status[p.status]})` : projectName(p), p.id)),
    );
  }
  $('pProject').value = state.projectId;
  renderUploadProjects();
}

function lineRow(line) {
  const tr = el('tr');
  const code = el('td', 'code');
  const open = el('button', 'link', line.item_code);
  open.type = 'button';
  open.title = 'View rates and quantities';
  open.addEventListener('click', () => openLine(line));
  code.append(open);
  if (line.status !== 'active') code.append(' ', badge(line.status));

  const material = state.materials.get(line.item_id);
  const desc = el('td', 'desc', line.description);
  if (material?.specification) desc.append(el('div', 'spec', material.specification));
  tr.append(code, desc);
  const cells = [
    ['Category', material ? categoryLabel(material.category_id) : state.filling ? '…' : 'Not loaded'],
    ['Unit', line.uom],
    ...Object.entries(LINE).map(([name, f]) => [f.label, f.show(line[name]), 'num']),
    ['Source', sourceName(line.source)],
  ];
  for (const [label, value, kind] of cells) {
    const td = el('td', kind);
    td.dataset.label = label;
    td.append(el('span', '', value));
    tr.append(td);
  }
  return tr;
}

function renderProject() {
  const chosen = project();
  const find = $('pFind').value.trim().toLowerCase();
  const shown = state.lines.filter((l) => !find
    || [l.item_code, l.description, state.materials.get(l.item_id)?.specification]
      .some((text) => text?.toLowerCase().includes(find)));

  $('projectTitle').textContent = chosen ? projectName(chosen) : 'Project materials';
  $('pCount').textContent = !state.linesLoaded ? ''
    : find ? `${shown.length} of ${state.lines.length} materials`
      : `${state.lines.length} material${state.lines.length === 1 ? '' : 's'} on this project`;
  $('pProject').disabled = !state.projects?.length;
  $('pFindField').hidden = !state.lines.length;
  $('pLoading').hidden = !state.projectBusy;
  $('pLoadingText').textContent = state.projectBusy;
  $('pRefresh').disabled = Boolean(state.projectBusy);
  $('pError').hidden = !state.projectError;
  $('pErrorText').textContent = state.projectError?.message ?? '';
  $('pRetry').hidden = !state.projectError?.retry;

  $('lineRows').replaceChildren(...shown.map(lineRow));
  $('pTableWrap').hidden = !shown.length;
  let empty = '';
  if (!state.projectBusy && !state.projectError && state.projects) {
    if (!state.projects.length) {
      empty = 'There are no projects you can see. You see the projects you are on the team of.';
    } else if (!chosen) empty = 'Choose a project to see its materials, rates and quantities.';
    else if (state.linesLoaded && !state.lines.length) empty = 'No materials are assigned to this project yet.';
    else if (state.linesLoaded && !shown.length) empty = 'No material on this project matches.';
  }
  $('pEmpty').textContent = empty;
  $('pEmpty').hidden = !empty;
  renderUploadForm();                 // it offers the same projects
  renderAccess();
}

/** Called by wipe() in app.js: nothing of the last company or person may stay. */
function forgetProjects() {
  state.projectRun += 1;
  state.view = 'catalogue';
  Object.assign(state, nothingChosen());
  $('pFind').value = '';
  closeLineForm();
  closePicker();
  closeLine();
  forgetPrices();
  renderProjectChoices();
  renderProject();
}

/* ---------- choosing a project and reading its materials ---------- */

/** True when the error was dealt with for the whole page. */
function pageLevel(err) {
  if (err instanceof Unauthenticated) {
    showSignedOut({ ended: true });
    return true;
  }
  return false;
}

async function refreshProject() {
  const run = ++state.projectRun;
  state.projectBusy = 'Loading projects…';
  state.projectError = null;
  renderProject();
  try {
    const projects = await api.projects();
    if (run !== state.projectRun) return;
    state.projects = projects;
    if (!project()) Object.assign(state, { projectId: '', lines: [], linesLoaded: false });
    renderProjectChoices();
  } catch (err) {
    if (run !== state.projectRun || pageLevel(err)) return;
    Object.assign(state, nothingChosen());
    renderProjectChoices();
    state.projectError = err instanceof Forbidden
      ? { message: 'Your account does not have permission to see projects. Ask your company’s Super Admin for access.' }
      : { message: err instanceof NotFound ? 'Projects are not available for your company.' : err.message };
    state.projectError.retry = refreshProject;
  }
  if (run !== state.projectRun) return;
  state.projectBusy = '';
  renderProject();
  if (state.projectId) await loadLines({ keep: true });
}

function chooseProject() {
  say('notice', '');
  state.projectId = $('pProject').value;
  $('pFind').value = '';
  if (state.projectId) loadLines();
  else {
    state.projectRun += 1;
    Object.assign(state, { lines: [], linesLoaded: false, projectBusy: '', projectError: null });
    renderProject();
  }
}

/** The reply is used only if the same project is still the chosen one when it arrives.
 *  `keep` leaves the rows of this same project up while they are read again. */
async function loadLines({ keep = false } = {}) {
  const run = ++state.projectRun;
  if (!keep) Object.assign(state, { lines: [], linesLoaded: false, materials: new Map() });
  state.projectBusy = 'Loading this project’s materials…';
  state.projectError = null;
  renderProject();
  try {
    const lines = await api.lines(state.projectId);
    if (run !== state.projectRun) return;
    lines.sort((a, b) => a.item_code.localeCompare(b.item_code, 'en', { numeric: true }));
    Object.assign(state, { lines, linesLoaded: true, filling: lines.length > 0 });
    const open = state.line && lines.find((l) => l.item_id === state.line.item_id);
    if (open) renderLine(open);
  } catch (err) {
    if (run !== state.projectRun || pageLevel(err)) return;
    if (err instanceof NotFound || (err instanceof Forbidden && !projectRefusal(err))) return showDenied(err);
    Object.assign(state, { lines: [], linesLoaded: false });
    state.projectError = { message: projectRefusal(err) ?? err.message, retry: () => loadLines() };
  }
  state.projectBusy = '';
  renderProject();
  if (state.linesLoaded && state.lines.length) await fillMaterials(run);
}

/** The back end answers 403 both for "not this project" and for a missing permission. Only
 *  its words tell them apart. */
function projectRefusal(err) {
  if (err instanceof Forbidden && /access to that project/.test(err.message)) {
    return 'You do not have access to this project’s materials. Ask to be added to the project’s team.';
  }
  if (err instanceof Refused && err.message === 'unknown project') {
    return 'This project no longer exists. Press Refresh to read the projects again.';
  }
  return null;
}

/** A project line has no specification or category, so they come from the catalogue: whole
 *  pages, not one request per material. The list is usable while, and if, this fails. */
async function fillMaterials(run) {
  const wanted = new Set(state.lines.map((l) => l.item_id));
  const found = new Map();
  try {
    let cursor = null;
    for (let i = 0; i < FILL_PAGES && wanted.size; i += 1) {
      const page = await api.items({}, cursor, MAX_PAGE);
      if (run !== state.projectRun) return;
      for (const item of page.items) if (wanted.delete(item.id)) found.set(item.id, item);
      cursor = page.next;
      if (!cursor) break;
    }
  } catch (err) {
    if (run !== state.projectRun || pageLevel(err)) return;
  }
  if (run !== state.projectRun) return;
  state.materials = found;
  state.filling = false;
  renderProject();
}

/* ---------- one material on the project: rates and quantities ---------- */

function pairs(list, fields) {
  list.replaceChildren(...fields.flatMap(([name, value, why]) => {
    const dd = el('dd', '', value);
    if (why) dd.append(el('small', 'hint', why));
    return [el('dt', '', name), dd];
  }));
}

function renderLine(line) {
  state.line = line;
  $('lineTitle').textContent = line.item_code;
  pairs($('lineFields'), [
    ['Project', projectName(project())],
    ['Description', line.description],
    ...Object.entries(LINE).map(([name, f]) => [
      name === 'approved_qty' ? f.label : `${f.label} per ${line.uom}`,
      name === 'approved_qty' ? quantity(line[name], line.uom) : f.show(line[name]),
      name === 'benchmark_rate_paise' && line[name] !== null ? 'Typed in by a person, not a market price.' : '',
    ]),
    ['Source', sourceName(line.source)],
    ...(line.source_ref ? [['Source reference', line.source_ref]] : []),
    ['Last changed', when(line.updated_at)],
  ]);
  renderAccess();
}

function openLine(line) {
  say('notice', '');
  say('lineNotice', '');
  complain('lineError', '');
  renderLine(line);
  $('line').showModal();
  loadQuantities();
}

async function loadQuantities() {
  const run = ++state.lineRun;
  const { item_id: item, uom } = state.line;
  $('qBody').hidden = true;
  $('qError').hidden = true;
  $('qLoading').hidden = false;
  try {
    const { totals, movements } = await api.quantities(state.projectId, item);
    if (run !== state.lineRun) return;
    pairs($('qTotals'), [
      ['Ordered', quantity(totals.ordered, uom)],
      ['Received', quantity(totals.received, uom)],
      ['Cancelled', quantity(totals.cancelled, uom)],
      ['Net ordered', quantity(totals.net_ordered, uom), 'Ordered less cancelled.'],
      ['Awaiting delivery', quantity(totals.awaiting_delivery, uom),
        'Net ordered less received. This is not what is still to be ordered.'],
    ]);
    $('qMinus').hidden = !totals.awaiting_delivery.startsWith('-');
    $('qRows').replaceChildren(...movements.map((m) => tableRow([
      ['Recorded', when(m.recorded_at)],
      ['Movement', { ordered: 'Ordered', received: 'Received', cancelled: 'Cancelled' }[m.kind] ?? m.kind],
      ['Quantity', quantity(m.qty, uom), 'num'],
      ['Reported by', m.source_module],
      ['Reference', m.source_event_id],
    ])));
    $('qTable').hidden = !movements.length;
    $('qNone').hidden = movements.length > 0;
    $('qMore').hidden = movements.length < MOVEMENTS;
    $('qBody').hidden = false;
  } catch (err) {
    if (run !== state.lineRun || pageLevel(err)) return;
    $('qErrorText').textContent = projectRefusal(err) ?? (err instanceof NotFound
      ? 'This material is not on this project any more.'
      : err instanceof Forbidden ? 'Your account may not see these quantities.' : err.message);
    $('qError').hidden = false;
  } finally {
    if (run === state.lineRun) $('qLoading').hidden = true;
  }
}

function tableRow(cells) {
  const tr = el('tr');
  for (const [label, value, kind] of cells) {
    const td = el('td', kind);
    td.dataset.label = label;
    td.append(el('span', '', value));
    tr.append(td);
  }
  return tr;
}

function closeLine() {
  if ($('line').open) $('line').close();
  forgetLine();
}

function forgetLine() {
  state.lineRun += 1;
  state.line = null;
  $('lineTitle').textContent = '';
  for (const id of ['lineFields', 'qTotals', 'qRows']) $(id).replaceChildren();
}

/* ---------- choosing a material to assign ---------- */

function openPicker() {
  say('notice', '');
  $('pickSearch').value = '';
  $('pickTitle').textContent = `Assign a material to ${project().code}`;
  $('picker').showModal();
  $('pickSearch').focus();
  findMaterials();
}

async function findMaterials() {
  clearTimeout(picking);
  const run = ++state.pickRun;
  complain('pickError', '');
  say('pickNote', 'Searching…');
  try {
    const page = await api.items({ search: $('pickSearch').value.trim() }, null, PICK);
    if (run !== state.pickRun) return;
    const here = new Set(state.lines.map((l) => l.item_id));
    $('pickRows').replaceChildren(...page.items.map((item) => pickRow(item, here.has(item.id))));
    say('pickNote', !page.total ? 'No material matches. Add it to the catalogue first.'
      : page.total > page.items.length
        ? `Showing ${page.items.length} of ${page.total}. Type more to narrow it down.` : '');
  } catch (err) {
    if (run !== state.pickRun || pageLevel(err)) return;
    $('pickRows').replaceChildren();
    say('pickNote', '');
    complain('pickError', err.message);
  }
}

function pickRow(item, here) {
  const li = el('li');
  const name = el('span', 'name', item.description);
  if (item.status !== 'active') name.append(' ', badge(item.status));
  li.append(el('span', 'code', item.item_code), name);
  if (here) {
    li.append(el('span', 'hint', 'Already on this project'));
    return li;
  }
  const choose = el('button', 'btn', 'Choose');
  choose.type = 'button';
  choose.setAttribute('aria-label', `Choose ${item.item_code}`);
  choose.addEventListener('click', () => {
    closePicker();
    openLineForm(item, null);
  });
  li.append(choose);
  return li;
}

let picking;

function closePicker() {
  clearTimeout(picking);
  state.pickRun += 1;
  if ($('picker').open) $('picker').close();
  $('pickRows').replaceChildren();
}

/* ---------- typing rates and the approved quantity ---------- */

/** `base` is the line as stored, or null when the material is being assigned. */
function openLineForm(item, base) {
  const assigning = base === null;
  $('lineFormTitle').textContent = assigning ? `Assign ${item.item_code}` : `Edit ${item.item_code}`;
  $('lineFormAbout').textContent = `${item.description} · ${projectName(project())}`;
  $('lineFormSave').textContent = assigning ? 'Assign material' : 'Save changes';
  for (const node of document.querySelectorAll('[data-unit]')) node.textContent = `per ${item.uom}`;
  $('l_unit').textContent = `in ${item.uom}`;
  state.lineForm = { item, base, start: '' };
  for (const [name, f] of Object.entries(LINE)) $(`l_${name}`).value = f.edit(base?.[name] ?? null);
  state.lineForm.start = typedLine();
  complain('lineFormError', '');
  showProblems($('lineEntry'), {});
  $('lineForm').showModal();
  $('l_tender_rate_paise').focus();
}

const typedLine = () => JSON.stringify(Object.keys(LINE).map((name) => $(`l_${name}`).value.trim()));
const lineFormChanged = () => state.lineForm !== null && typedLine() !== state.lineForm.start;

/** Start from what is stored now, not from the list as it was read a while ago. */
async function editLine() {
  if (state.saving) return;
  const run = state.lineRun;
  const { item_id: id } = state.line;
  say('lineNotice', '');
  complain('lineError', '');
  setSaving(true);
  try {
    const now = (await api.lines(state.projectId)).find((l) => l.item_id === id);
    if (run !== state.lineRun) return;
    if (!now) throw new NotFound();
    for (const name of Object.keys(LINE)) {
      if (typeof now[name] === 'number' && !Number.isSafeInteger(now[name])) {
        throw new Error(`The ${LINE[name].label} is too large for this page to keep exactly, so it cannot be edited here.`);
      }
    }
    renderLine(now);
    openLineForm({ id, item_code: now.item_code, description: now.description, uom: now.uom }, now);
  } catch (err) {
    if (run !== state.lineRun || pageLevel(err)) return;
    complain('lineError', projectRefusal(err)
      ?? (err instanceof NotFound ? 'This material is not on this project any more.' : err.message));
  } finally {
    setSaving(false);
  }
}

async function saveLine(event) {
  event.preventDefault();
  if (state.saving) return;
  const form = state.lineForm;
  const { item, base } = form;
  const values = {};
  const problems = {};
  for (const [name, f] of Object.entries(LINE)) {
    try {
      values[name] = f.read($(`l_${name}`).value);
    } catch (why) {
      problems[name] = why.message;
    }
  }
  complain('lineFormError', '');
  if (showProblems($('lineEntry'), problems)) return;
  const touched = Object.keys(LINE).filter((name) => values[name] !== (base?.[name] ?? null));
  if (base && !touched.length) {
    closeLineForm();
    say('lineNotice', 'There was nothing to save.');
    return;
  }

  setSaving(true);
  $('lineFormFields').disabled = true;
  $('lineFormSave').textContent = 'Saving…';
  let body;
  try {
    const saved = await write(
      () => api.setLine(state.projectId, item.id, body),
      async () => {
        const now = (await api.lines(state.projectId)).find((l) => l.item_id === item.id);
        body = base ? mergeLine(form, now, values, touched) : newLine(item, now, values);
      },
    );
    closeLineForm();
    if (base) {
      renderLine({ ...state.line, ...tidyLine(saved) });
      say('lineNotice', 'Changes saved.');
    } else {
      say('notice', `${item.item_code} was assigned to ${projectName(project())}.`);
    }
    loadLines({ keep: true });
  } catch (err) {
    $('lineFormFields').disabled = false;
    const refused = projectRefusal(err);
    const message = refused ? `Nothing was saved. ${refused}`
      : failure(err, 'Not saved: this material is no longer available.');
    if (message === null) return;
    if (err instanceof Refused && showProblems($('lineEntry'), err.fields)) return;
    complain('lineFormError', message);
    $('lineFormError').focus();
  } finally {
    setSaving(false);
    $('lineFormFields').disabled = false;
    if (state.lineForm) $('lineFormSave').textContent = base ? 'Save changes' : 'Assign material';
  }
}

/** Somebody may have assigned it since the list was read. Sending it anyway would replace
 *  their rates, because the back end treats a second assignment as a change. */
function newLine(item, now, values) {
  if (now) {
    loadLines({ keep: true });
    throw new Refused(`${item.item_code} is already on this project, so nothing was saved. Close this and open it from the list to change it.`);
  }
  return { ...values, source: 'manual' };
}

/** The whole line as it must be sent: this person's changes over what is stored now. */
function mergeLine(form, now, values, touched) {
  if (!now) throw new NotFound();
  const { base } = form;
  const clashes = touched.filter((name) => now[name] !== base[name] && now[name] !== values[name]);
  if (clashes.length) {
    // From here on the form is about the line as it is now, and asks once more.
    form.base = now;
    for (const [name, f] of Object.entries(LINE)) {
      if (!touched.includes(name)) $(`l_${name}`).value = f.edit(now[name]);
    }
    throw new Refused('Somebody else changed this material meanwhile.', Object.fromEntries(
      clashes.map((name) => [name,
        `Somebody else changed this to ${now[name] === null ? 'empty' : LINE[name].show(now[name])}. Nothing was saved. Save again to replace it.`]),
    ));
  }
  return {
    ...Object.fromEntries(Object.keys(LINE).map(
      (name) => [name, touched.includes(name) ? values[name] : now[name]])),
    source: now.source,
    source_ref: now.source_ref,
  };
}

function closeLineForm() {
  if ($('lineForm').open) $('lineForm').close();
  state.lineForm = null;
  $('lineEntry').reset();
}

async function leaveLineForm() {
  if (state.saving) return;
  if (lineFormChanged() && !(await askDiscard())) return;
  closeLineForm();
}

/* ---------- what the company has paid ---------- */

function forgetPrices() {
  state.priceRun += 1;
  for (const id of ['priceBody', 'priceLoading', 'priceError']) $(id).hidden = true;
  $('priceShow').hidden = false;
  say('priceNote', '');
  for (const id of ['priceTotals', 'priceRows']) $(id).replaceChildren();
}

/** Asked for only when somebody wants it. Whatever goes wrong here stays here. */
async function loadPrices(limit = 50) {
  const run = ++state.priceRun;
  const id = state.detailId;
  $('priceShow').hidden = true;
  $('priceError').hidden = true;
  $('priceLoading').hidden = false;
  try {
    const history = await api.prices(id, limit);
    // Names only: without them the prices are still right.
    if (!state.projects && history.purchases.some((p) => p.project_id)) {
      const projects = await api.projects().catch(() => null);
      if (run !== state.priceRun) return;
      state.projects ??= projects;
      renderProjectChoices();
    }
    if (run !== state.priceRun) return;
    renderPrices(history);
  } catch (err) {
    if (run !== state.priceRun || pageLevel(err)) return;
    if (err instanceof NotFound) return noPrices(run, id);
    $('priceErrorText').textContent = err instanceof Forbidden
      ? 'Your account does not have permission to see purchase prices.' : err.message;
    $('priceError').hidden = false;
  } finally {
    if (run === state.priceRun) $('priceLoading').hidden = true;
  }
}

/** 404 means no licence or no such material; the material itself tells which. */
async function noPrices(run, id) {
  const gone = await api.item(id).then(() => false, (err) => err instanceof NotFound);
  if (run !== state.priceRun) return;
  $('priceLoading').hidden = true;
  say('priceNote', gone ? 'This material is no longer available.'
    : 'Purchase price history is not available for your company. It is a separate licence; everything else here works without it.');
}

function renderPrices(history) {
  $('priceBody').hidden = !history.count;
  say('priceNote', history.count ? '' : 'No purchase prices are recorded for this material yet.');
  pairs($('priceTotals'), [
    ['Last', rupees(history.last_rate_paise)],
    ['Lowest', rupees(history.lowest_rate_paise)],
    ['Highest', rupees(history.highest_rate_paise)],
    ['Average', rupees(history.average_rate_paise), 'Of every recorded purchase, not weighted by quantity.'],
  ]);
  $('priceRows').replaceChildren(...history.purchases.map((p) => {
    const where = state.projects?.find((x) => x.id === p.project_id);
    return tableRow([
      ['Recorded', when(p.recorded_at)],
      ['Rate', rupees(p.unit_rate_paise), 'num'],
      ['Project', where ? projectName(where) : p.project_id ? 'A project you cannot see' : NOTHING],
      ['Order', p.po_ref || NOTHING],
      ['Reported by', p.source_module],
    ]);
  }));
  const shown = history.purchases.length;
  $('priceMore').hidden = shown >= history.count || shown >= MAX_PAGE;
  $('priceCount').textContent = shown < history.count
    ? `The newest ${shown} of ${history.count} purchases.`
    : `${history.count} purchase${history.count === 1 ? '' : 's'}.`;
}

/* ---------- wiring ---------- */

for (const button of document.querySelectorAll('[data-view]')) {
  button.addEventListener('click', () => openView(button.dataset.view));
}
$('pProject').addEventListener('change', chooseProject);
$('pFind').addEventListener('input', renderProject);
$('pRefresh').addEventListener('click', refreshProject);
$('pRetry').addEventListener('click', () => state.projectError?.retry());
$('assign').addEventListener('click', openPicker);
$('pickClose').addEventListener('click', closePicker);
$('picker').addEventListener('close', closePicker);
$('pickSearch').addEventListener('input', () => {
  clearTimeout(picking);
  state.pickRun += 1;
  picking = setTimeout(findMaterials, TYPING_PAUSE);
});
$('lineClose').addEventListener('click', closeLine);
$('line').addEventListener('close', forgetLine);
$('lineEdit').addEventListener('click', editLine);
$('lineMaterial').addEventListener('click', () => openDetail(state.line.item_id, state.line.item_code));
$('qRetry').addEventListener('click', loadQuantities);
$('lineEntry').addEventListener('submit', saveLine);
$('lineFormCancel').addEventListener('click', leaveLineForm);
guardEscape('lineForm', leaveLineForm);
$('priceShow').addEventListener('click', () => loadPrices());
$('priceRetry').addEventListener('click', () => loadPrices());
$('priceMore').addEventListener('click', () => loadPrices(MAX_PAGE));

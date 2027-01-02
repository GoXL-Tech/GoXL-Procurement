/* Material Master, phase 4: many materials, or many project rates, from one Excel or CSV
 * file. Loaded last, after app.js and projects.js, and built on their helpers.
 *
 *   GET  /materials/imports/columns          what a sheet may contain, for the templates
 *   POST /materials/imports                  check a file; the catalogue does not change
 *   GET  /materials/imports, /imports/{id}   earlier uploads and their reports
 *   POST /materials/imports/{id}/confirm     apply the rows that passed, all or none
 *   POST /materials/imports/{id}/cancel      throw it away
 *
 * Rules this file adds:
 *  - The back end reads the file and judges every row. This page only refuses what could
 *    never be accepted (another file type, an empty or too large file).
 *  - Nothing is confirmed without a person saying so twice: the button and the question.
 *  - A confirmed project sheet replaces whole lines, so an empty cell clears a stored value.
 *    The page compares with what is stored now and says what would be cleared.
 *  - When the answer to a confirm is lost, the upload stays locked until its status is read
 *    again, and long enough for a back end that is still working to finish.
 *  - The file goes to the back end and nowhere else, and is dropped after the check.
 */
'use strict';

const MAX_FILE_MB = 5;      // the back end's own limit for a stored material_import file
const HISTORY = 20;
const MAX_HISTORY = 100;    // the back end sends no more, and has no second page
const PREVIEW = 50;         // valid rows drawn at a time
const SETTLE = 60000;       // ms before a confirm that got no answer may be tried again

const KIND = {
  items: {
    name: 'Material catalogue',
    template: 'material-catalogue-template',
    units: 'Materials that are already in the catalogue are never changed by an upload: their rows are refused.',
  },
  project_lines: {
    name: 'Project rates and quantities',
    template: 'project-rates-template',
    units: 'Rates are in paise, not rupees: multiply by 100. ₹72,000.50 is written 7200050.',
  },
};

/** The rules the back end checks. It publishes only the column names, so a column this page
 *  does not know is still in the template and is listed without a rule. */
const COLUMN = {
  item_code: {
    items: ['Yes', 'Your own code, at most 40 characters. Not in the catalogue yet, and only once in the file.'],
    project_lines: ['Yes', 'The code of a material that is already in the catalogue, only once in the file.'],
  },
  description: ['Yes', 'At most 300 characters.'],
  uom: ['Yes', 'The unit of measurement, for example MT, Nos, Bag or m. At most 16 characters.'],
  specification: ['No', 'At most 1,000 characters.'],
  category_code: ['No', 'The code, not the name, of one of your categories, exactly as it is under Categories.'],
  hsn_code: ['No', 'Digits only, at most 8.'],
  approved_brands: ['No', 'Put a semicolon between brands: Brand one; Brand two. At most 20, each at most 120 characters.'],
  tender_rate_paise: ['No', 'Whole paise, no decimals. Empty clears the stored rate.'],
  capex_rate_paise: ['No', 'Whole paise, no decimals. Empty clears the stored rate.'],
  benchmark_rate_paise: ['No', 'Whole paise, no decimals. Empty clears the stored rate.'],
  approved_qty: ['No', 'A number without commas, at most 4 decimals. Empty clears the stored quantity.'],
};
const rulesFor = (kind, name) => {
  const rule = COLUMN[name];
  return (Array.isArray(rule) ? rule : rule?.[kind]) ?? ['', ''];
};

Object.assign(api, {
  importColumns: () => call('/materials/imports/columns'),
  imports: (limit) => call(`/materials/imports?limit=${limit}`),
  importOne: (id) => call(`/materials/imports/${encodeURIComponent(id)}`),
  checkFile: (form) => call('/materials/imports', { method: 'POST', body: form }),
  decideImport: (id, action) =>        // 'confirm' or 'cancel'
    call(`/materials/imports/${encodeURIComponent(id)}/${action}`, { method: 'POST' }),
});

const nothingUploaded = () => ({
  uploadKind: 'items',
  uploadProject: '',
  file: null,
  columns: null,            // null until the back end's answer
  history: null,
  historyLimit: HISTORY,
  report: null,             // the upload whose report is open
  reportId: null,
  stored: null,             // item id -> the project's line now; null: not known
  storedProblem: '',
  shownRows: PREVIEW,
});

Object.assign(state, {
  columnsRun: 0, historyRun: 0, reportRun: 0,
  unsure: new Map(),        // upload id -> when a decision about it got no answer
  ...nothingUploaded(),
});

/* ---------- the templates ---------- */

/** Text that a spreadsheet would run as a formula is written so that it stays text. */
function csvCell(text) {
  const safe = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
  return /[",\r\n]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
}

/** With the mark that makes Excel read the file as UTF-8. The back end accepts it. */
const csvTemplate = (columns) => new Blob(
  [`\ufeff${columns.map(csvCell).join(',')}\r\n`], { type: 'text/csv' });

const xml = (text) => text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

/** A real .xlsx file with one line. Every column is formatted as text, so Excel keeps codes
 *  such as 00120 or 1-2 as they are typed. */
function xlsxTemplate(columns) {
  const head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
  const main = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
  const rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
  const pack = 'http://schemas.openxmlformats.org/package/2006';
  const type = 'application/vnd.openxmlformats-officedocument.spreadsheetml';
  const cells = columns.map((name, i) =>
    `<c r="${String.fromCharCode(65 + i)}1" s="2" t="inlineStr"><is><t>${xml(name)}</t></is></c>`).join('');
  return zip({
    '[Content_Types].xml': `${head}<Types xmlns="${pack}/content-types">`
      + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      + '<Default Extension="xml" ContentType="application/xml"/>'
      + `<Override PartName="/xl/workbook.xml" ContentType="${type}.sheet.main+xml"/>`
      + `<Override PartName="/xl/worksheets/sheet1.xml" ContentType="${type}.worksheet+xml"/>`
      + `<Override PartName="/xl/styles.xml" ContentType="${type}.styles+xml"/></Types>`,
    '_rels/.rels': `${head}<Relationships xmlns="${pack}/relationships">`
      + `<Relationship Id="rId1" Type="${rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    'xl/workbook.xml': `${head}<workbook xmlns="${main}" xmlns:r="${rel}">`
      + '<sheets><sheet name="Upload" sheetId="1" r:id="rId1"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels': `${head}<Relationships xmlns="${pack}/relationships">`
      + `<Relationship Id="rId1" Type="${rel}/worksheet" Target="worksheets/sheet1.xml"/>`
      + `<Relationship Id="rId2" Type="${rel}/styles" Target="styles.xml"/></Relationships>`,
    'xl/styles.xml': `${head}<styleSheet xmlns="${main}">`
      + '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
      + '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
      + '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
      + '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
      + '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
      + '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
      + '<xf numFmtId="49" fontId="1" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/></cellXfs>'
      + '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>',
    'xl/worksheets/sheet1.xml': `${head}<worksheet xmlns="${main}">`
      + `<cols><col min="1" max="${columns.length}" width="24" style="1" customWidth="1"/></cols>`
      + `<sheetData><row r="1">${cells}</row></sheetData></worksheet>`,
  }, `${type}.sheet`);
}

/** A zip of small text files, stored without compression. */
function zip(files, type) {
  const utf8 = new TextEncoder();
  const number = (size, value) => {
    const bytes = new Uint8Array(size);
    for (let i = 0; i < size; i += 1) bytes[i] = (value >>> (8 * i)) & 255;
    return bytes;
  };
  const n2 = (value) => number(2, value);
  const n4 = (value) => number(4, value);
  const sizeOf = (parts) => parts.reduce((sum, part) => sum + part.length, 0);
  const body = [];
  const index = [];
  for (const [name, text] of Object.entries(files)) {
    const [path, data] = [utf8.encode(name), utf8.encode(text)];
    // Version, flags (names are UTF-8), no compression, 1 January 1980, checksum, sizes.
    const facts = [n2(20), n2(0x800), n2(0), n2(0), n2(0x21), n4(crc32(data)),
      n4(data.length), n4(data.length), n2(path.length), n2(0)];
    index.push(n4(0x02014b50), n2(20), ...facts, n2(0), n2(0), n2(0), n4(0), n4(sizeOf(body)), path);
    body.push(n4(0x04034b50), ...facts, path, data);
  }
  const count = n2(Object.keys(files).length);
  return new Blob([...body, ...index, n4(0x06054b50), n2(0), n2(0), count, count,
    n4(sizeOf(index)), n4(sizeOf(body)), n2(0)], { type });
}

function crc32(bytes) {
  let crc = -1;
  for (const byte of bytes) {
    crc ^= byte;
    for (let i = 0; i < 8; i += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  return ~crc;
}

function saveTemplate(make, extension) {
  const link = el('a');
  link.href = URL.createObjectURL(make(state.columns[state.uploadKind]));
  link.download = `${KIND[state.uploadKind].template}.${extension}`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

async function loadColumns() {
  const run = ++state.columnsRun;
  $('uColumnsError').hidden = true;
  $('uColumnsLoading').hidden = false;
  try {
    const columns = await api.importColumns();
    if (run !== state.columnsRun) return;
    state.columns = columns;
    renderUploadForm();
  } catch (err) {
    if (run !== state.columnsRun || refusedAltogether(err)) return;
    $('uColumnsErrorText').textContent = `The template cannot be made. ${err.message}`;
    $('uColumnsError').hidden = false;
  } finally {
    if (run === state.columnsRun) $('uColumnsLoading').hidden = true;
  }
}

/** Reading uploads needs only what the catalogue needs, so a refusal is about the page. */
function refusedAltogether(err) {
  if (pageLevel(err)) return true;
  if (!(err instanceof Forbidden || err instanceof NotFound)) return false;
  showDenied(err);
  return true;
}

/* ---------- choosing what to upload ---------- */

function openUploads() {
  if (!state.columns) loadColumns();
  if (!state.projects && !state.projectBusy) refreshProject();
  loadHistory();
}

/** From the button on the catalogue or on a project. */
function startUpload(kind) {
  state.uploadKind = kind;
  if (kind === 'project_lines') state.uploadProject = state.projectId;
  openView('upload');
  renderUploadProjects();
  renderUploadForm();
  $('uForm').scrollIntoView({ block: 'nearest' });
  document.querySelector('[name=uKind]:checked').focus();
}

function renderUploadForm() {
  const { uploadKind: kind, file } = state;
  for (const radio of document.getElementsByName('uKind')) radio.checked = radio.value === kind;
  $('uProjectPart').hidden = kind !== 'project_lines';
  $('uProject').disabled = !state.projects?.length;
  $('uProjectNote').textContent = !state.projects && state.projectBusy ? 'Loading projects…'
    : state.projects && !state.projects.length ? 'There are no projects you can see. You see the projects you are on the team of.' : '';
  // A project list that arrived is good here, whatever became of one project's materials.
  $('uProjectError').hidden = Boolean(state.projects) || !state.projectError;
  $('uProjectErrorText').textContent = state.projectError?.message ?? '';

  const columns = state.columns?.[kind];
  $('uXlsx').disabled = !columns;
  $('uCsv').disabled = !columns;
  $('uGuide').hidden = !columns;
  $('uUnits').textContent = KIND[kind].units;
  $('uColumns').replaceChildren(...(columns ?? []).map((name) => {
    const [needed, rule] = rulesFor(kind, name);
    return tableRow([['Column', name, 'code'], ['Needed', needed || NOTHING], ['What to write', rule || NOTHING]]);
  }));

  $('uChosen').hidden = !file;
  $('uName').textContent = file?.name ?? '';
  $('uSize').textContent = file ? fileSize(file.size) : '';
  $('uDropHint').hidden = Boolean(file);
  $('uPick').textContent = file ? 'Choose another file' : 'Choose file';
  $('uRemove').hidden = !file;
}

/** Called when the list of projects was read or forgotten. */
function renderUploadProjects() {
  if (!state.projects?.some((p) => p.id === state.uploadProject)) state.uploadProject = '';
  $('uProject').value = state.uploadProject;
  if (state.history) renderHistory();
  if (state.report) renderReport();
}

const fileSize = (bytes) => (bytes < 1024 ? `${bytes} bytes`
  : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);

/** What could never be accepted, or undefined. The contents are the back end's to judge. */
function fileProblem(file) {
  if (/\.xls$/i.test(file.name)) return 'This is the old Excel format (.xls). In Excel, save it as .xlsx or CSV and choose that file.';
  if (!/\.(xlsx|csv)$/i.test(file.name)) return 'Choose an Excel file (.xlsx) or a CSV file (.csv).';
  if (!file.size) return 'This file is empty.';
  if (file.size > MAX_FILE_MB * 1024 * 1024) {
    return `This file is ${fileSize(file.size)}. The largest allowed is ${MAX_FILE_MB} MB: split it into smaller files.`;
  }
  return undefined;
}

function takeFile(files) {
  if (state.saving || !files.length) return;
  const why = files.length > 1 ? 'Choose one file at a time.' : fileProblem(files[0]);
  state.file = why ? null : files[0];
  $('uFile').value = '';              // so choosing the same file again is noticed
  complain('uError', why ? `${files.length > 1 ? '' : `${files[0].name}: `}${why}` : '');
  renderUploadForm();
}

function removeFile() {
  state.file = null;
  complain('uError', '');
  renderUploadForm();
  $('uPick').focus();
}

function complainUpload(message) {
  complain('uError', message);
  $('uError').focus();
}

async function sendFile(event) {
  event.preventDefault();
  if (state.saving) return;
  const { uploadKind: kind, uploadProject: projectId, file } = state;
  say('notice', '');
  complain('uError', '');
  if (kind === 'project_lines' && !projectId) return complainUpload('Choose the project these rates are for.');
  if (!file) return complainUpload('Choose a file first.');

  setSaving(true);
  $('uFields').disabled = true;
  $('uBusy').hidden = false;
  $('uSend').textContent = 'Checking…';
  try {
    let bytes;
    try {
      bytes = await file.arrayBuffer();
    } catch {
      throw new Error('The file could not be read. It may have been moved or changed since you chose it: choose it again.');
    }
    const form = new FormData();
    form.set('kind', kind);
    if (kind === 'project_lines') form.set('project_id', projectId);
    form.set('file', new Blob([bytes]), file.name);
    const record = await write(() => api.checkFile(form));
    state.file = null;
    renderUploadForm();
    showReport(record);
    loadHistory();
  } catch (err) {
    const refused = projectRefusal(err);
    const message = refused ? `The file was not checked. ${refused}`
      : err instanceof Unreachable && err.sent
        ? 'The back end stopped answering, so the check may or may not be finished. The catalogue was not changed. Look under Previous uploads before you upload it again.'
        : failure(err, 'The file was not checked: Material Master is not available any more.');
    if (message === null) return;
    complainUpload(err instanceof Refused ? `The file cannot be used: ${message}.`
      : err.constructor === Error && err.sent
        ? `${message} The file was not checked and nothing was changed. One of its cells may hold something the back end cannot read, such as NaN or Infinity as a quantity.`
        : message);
    if (err.sent && !(err instanceof Refused)) loadHistory();
  } finally {
    setSaving(false);
    $('uFields').disabled = false;
    $('uBusy').hidden = true;
    $('uSend').textContent = 'Upload and validate';
  }
}

/* ---------- earlier uploads ---------- */

async function loadHistory() {
  const run = ++state.historyRun;
  $('hError').hidden = true;
  $('hLoading').hidden = false;
  $('hRefresh').disabled = true;
  try {
    const history = await api.imports(state.historyLimit);
    if (run !== state.historyRun) return;
    state.history = history;
    renderHistory();
  } catch (err) {
    if (run !== state.historyRun || refusedAltogether(err)) return;
    $('hErrorText').textContent = err.message;
    $('hError').hidden = false;
  } finally {
    if (run === state.historyRun) {
      $('hLoading').hidden = true;
      $('hRefresh').disabled = false;
    }
  }
}

const DECISION = { checked: 'Waiting for a decision', applied: 'Confirmed', cancelled: 'Cancelled' };

function decisionBadge(status) {
  const look = { checked: 'waiting', applied: 'active' }[status] ?? 'inactive';
  return el('span', `badge ${look}`, DECISION[status] ?? status);
}

const kindName = (kind) => KIND[kind]?.name ?? kind;

function uploadProjectName(id) {
  if (!id) return NOTHING;
  const found = state.projects?.find((p) => p.id === id);
  if (found) return projectName(found);
  return state.projectBusy && !state.projects ? '…' : 'A project you cannot see';
}

function renderHistory() {
  const rows = state.history ?? [];
  $('hRows').replaceChildren(...rows.map((record) => {
    const tr = tableRow([
      ['File', '', 'code'],
      ['Type', kindName(record.kind)],
      ['Project', uploadProjectName(record.project_id)],
      ['Uploaded', when(record.created_at)],
      ['Rows', record.rows_total, 'num'],
      ['Valid', record.rows_accepted, 'num'],
      ['Invalid', record.rows_rejected, 'num'],
      ['Status', ''],
    ]);
    const open = el('button', 'link', record.filename);
    open.type = 'button';
    open.title = 'View this upload';
    open.addEventListener('click', () => openReport(record.id, record.filename));
    tr.firstChild.replaceChildren(open);
    delete tr.firstChild.dataset.label;
    tr.lastChild.firstChild.replaceChildren(decisionBadge(record.status));
    return tr;
  }));
  $('hTableWrap').hidden = !rows.length;
  $('hEmpty').hidden = !state.history || rows.length > 0;
  const full = rows.length >= state.historyLimit;
  $('hMore').hidden = !full || state.historyLimit >= MAX_HISTORY;
  $('hCount').textContent = !rows.length ? ''
    : full ? `The newest ${rows.length}` : `${rows.length} upload${rows.length === 1 ? '' : 's'}`;
}

/* ---------- one upload: what the check found ---------- */

async function openReport(id, filename) {
  const run = ++state.reportRun;
  Object.assign(state, { report: null, reportId: id });
  say('notice', '');
  say('rNotice', '');
  complainReport('');
  $('rTitle').textContent = filename;
  $('rBody').hidden = true;
  $('rLoading').hidden = false;
  if (!$('report').open) $('report').showModal();
  try {
    const record = await api.importOne(id);
    if (run !== state.reportRun) return;
    showReport(record);
  } catch (err) {
    if (run !== state.reportRun || pageLevel(err)) return;
    if (err instanceof Forbidden) return showDenied(err);
    complainReport(err instanceof NotFound ? 'This upload is no longer available.' : err.message,
      { retry: !(err instanceof NotFound) });
  } finally {
    if (run === state.reportRun) $('rLoading').hidden = true;
  }
}

function complainReport(message, { retry = false, focus = false } = {}) {
  $('rErrorText').textContent = message;
  $('rError').hidden = !message;
  $('rRetry').hidden = !retry;
  if (focus) $('rError').focus();
}

function showReport(record) {
  const run = ++state.reportRun;
  Object.assign(state, {
    report: record, reportId: record.id, stored: null, storedProblem: '', shownRows: PREVIEW,
  });
  if (record.status !== 'checked') state.unsure.delete(record.id);
  say('rNotice', '');
  complainReport('');
  $('rLoading').hidden = true;
  $('rBody').hidden = false;
  renderReport();
  if (!$('report').open) $('report').showModal();
  $('report').scrollTop = 0;
  if (state.unsure.has(record.id)) {
    complainReport('It is not known yet what became of the last try. Check again in a minute.', { retry: true });
  }
  if (comparable(record)) compare(run);
}

const comparable = (record) => record.kind === 'project_lines' && record.status === 'checked'
  && record.accepted_rows.length > 0;

/** Read the project's lines as they are now, to show what this upload would replace. */
async function compare(run) {
  const { report } = state;
  try {
    const lines = await api.lines(report.project_id);
    if (run !== state.reportRun) return false;
    state.stored = new Map(lines.map((l) => [l.item_id, l]));
    state.storedProblem = '';
  } catch (err) {
    if (run !== state.reportRun || pageLevel(err)) return false;
    state.stored = null;
    state.storedProblem = `This upload cannot be confirmed yet: the values stored now could not be read, so nobody can see what would be replaced or cleared. ${projectRefusal(err) ?? err.message}`;
  }
  renderReport();
  return state.stored !== null;
}

/** Nobody may replace values that could not be shown to them first. */
const unseen = () => comparable(state.report) && !state.stored;

async function compareAgain() {
  if (state.saving || !state.report) return;
  const run = state.reportRun;
  state.storedProblem = '';
  renderReport();                     // "Comparing…"
  const read = await compare(run);
  if (run === state.reportRun) $(read ? 'rConfirm' : 'rStored').focus();
}

/** What confirming one row would do to the project's line for that material. */
function effect(row) {
  const before = state.stored?.get(row.item_id);
  const changed = [];
  const cleared = [];
  for (const name of Object.keys(LINE)) {
    const now = name === 'approved_qty' ? tidyQuantity(row[name]) : row[name];
    // Two numbers this large may differ and still look the same to JavaScript.
    const differs = before?.[name] !== now || tooLarge(now);
    if (before && differs) (now === null ? cleared : changed).push(name);
  }
  return { before, changed, cleared };
}

const RATES = Object.keys(LINE).filter((name) => name.endsWith('_paise'));
const tooLarge = (value) => typeof value === 'number' && !Number.isSafeInteger(value);

/** The rupees a rate of the file stands for. Above ₹90 lakh crore only roughly: see tooLarge. */
const inRupees = (paise) => (tooLarge(paise) ? `about ₹${grouped(String(BigInt(paise) / 100n))}` : rupees(paise));
const inPaise = (paise) => `${tooLarge(paise) ? 'about ' : ''}${grouped(String(BigInt(paise)))} paise`;

/** "010.50" in the file and "10.5" in the database are the same quantity. */
const tidyQuantity = (text) => (text !== null && /^\d+(\.\d*)?$/.test(text)
  ? tidyDecimal(text).replace(/^0+(?=\d)/, '') : text);

const count = (n, one, many = `${one}s`) => `${n.toLocaleString('en-IN')} ${n === 1 ? one : many}`;

function reportWarnings({ kind, status, accepted_rows: rows }) {
  if (status !== 'checked' || !rows.length) return [];
  const out = [];
  if (kind === 'project_lines' && !state.storedProblem) {
    out.push(...(state.stored ? replacementNotes(rows) : ['Comparing with the values stored now…']));
  }
  // A misspelt column name is ignored by the back end without a word.
  const optional = kind === 'items'
    ? ['specification', 'category_id', 'hsn_code', 'approved_brands'] : Object.keys(LINE);
  const empty = optional.filter((name) => rows.every((r) => r[name] === null || r[name]?.length === 0))
    .map((name) => (name === 'category_id' ? 'category_code' : name));
  if (empty.length) {
    const lost = kind === 'items' || !state.stored ? 0
      : rows.reduce((sum, row) => sum + effect(row).cleared.filter((name) => empty.includes(name)).length, 0);
    out.push(`No valid row has a value for: ${empty.join(', ')}. The column is missing or empty in your file${lost ? `, and that alone clears ${count(lost, 'stored value')}` : ''}. If your file does have them, check that the column names are spelt exactly like this.`);
  }
  return out;
}

function replacementNotes(rows) {
  const effects = rows.map(effect);
  const added = effects.filter((e) => !e.before).length;
  const replaced = effects.filter((e) => e.changed.length + e.cleared.length > 0).length;
  const clearing = effects.filter((e) => e.cleared.length);
  const cleared = clearing.reduce((sum, e) => sum + e.cleared.length, 0);
  const same = rows.length - added - replaced;
  const notes = [[
    added && `${count(added, 'material')} will be added to the project`,
    replaced && `${count(replaced, 'material')} already on it will get the values from the file`,
    same && `${count(same, 'material')} already ${same === 1 ? 'has' : 'have'} exactly these values`,
  ].filter(Boolean).join('; ') + '.'];
  if (cleared) {
    const which = Object.entries(LINE)
      .map(([name, f]) => [f.label, clearing.filter((e) => e.cleared.includes(name)).length])
      .filter(([, n]) => n).map(([label, n]) => `${label} ${n}`).join(', ');
    notes.push(`${count(cleared, 'value')} stored now will be cleared, because the file has nothing in that place: ${which}. They are marked below, first in the list.`);
  }
  return notes;
}

/** What a rate in the file means in rupees, with one of its own as the example. */
function paiseNote(rows) {
  const row = rows.find((r) => RATES.some((name) => r[name]));
  if (!row) return '';
  const name = RATES.find((each) => row[each]);
  return `Rates in the file are read as paise, not rupees. ${row.item_code}, ${LINE[name].label}: ${inPaise(row[name])} = ${inRupees(row[name])}.`;
}

/** Rows that would clear something come first, so that "Show more" never hides one. */
function inOrder(record) {
  if (!comparable(record) || !state.stored) return record.accepted_rows;
  const clears = (row) => effect(row).cleared.length > 0;
  return [...record.accepted_rows.filter(clears), ...record.accepted_rows.filter((row) => !clears(row))];
}

function goodRow(record, row) {
  if (record.kind === 'items') {
    return tableRow([
      ['Item code', row.item_code, 'code'],
      ['Description', row.description, 'desc'],
      ['Unit', row.uom],
      ['Specification', row.specification ?? NOTHING],
      ['Category', categoryLabel(row.category_id)],
      ['HSN code', row.hsn_code ?? NOTHING],
      ['Approved brands', row.approved_brands.join(', ') || NOTHING],
      ['On confirm', 'Added'],
    ]);
  }
  const { before, changed, cleared } = effect(row);
  const outcome = !state.stored ? NOTHING : !before ? 'Added to the project'
    : changed.length || cleared.length ? 'Replaced' : 'Same values';
  const tr = tableRow([
    ['Item code', row.item_code, 'code'],
    ...Object.entries(LINE).map(([name, f]) => [
      f.label, name === 'approved_qty' ? f.show(tidyQuantity(row[name])) : inRupees(row[name]), 'num']),
    ['On confirm', outcome],
  ]);
  Object.keys(LINE).forEach((name, i) => {
    if (RATES.includes(name) && row[name] !== null) {
      tr.children[i + 1].firstChild.append(el('small', 'paise', inPaise(row[name])));
    }
    const gone = cleared.includes(name);
    if (gone || changed.includes(name)) {
      tr.children[i + 1].firstChild.append(el('small', gone ? 'gone' : 'was',
        `${gone ? 'clears' : 'was'} ${RATES.includes(name) ? inRupees(before[name]) : LINE[name].show(before[name])}`));
    }
  });
  return tr;
}

const byWhom = (id) => (id === null ? '' : id === state.session?.user_id ? ' by you' : ' by a colleague');

function renderReport() {
  const record = state.report;
  if (!record) return;
  const { rows_accepted: good, rows_rejected: bad, accepted_rows: rows, errors } = record;
  const waiting = record.status === 'checked';
  $('rTitle').textContent = record.filename;
  $('rState').textContent = waiting
    ? good ? 'Checked only: nothing has been changed yet. Confirm to apply the valid rows, or cancel.'
      : 'Checked only: nothing has been changed, and there is no valid row to apply. Correct the file and upload it again.'
    : record.status === 'applied'
      ? `Confirmed: ${count(good, 'valid row')} ${good === 1 ? 'was' : 'were'} applied. This cannot be decided again.`
      : 'Cancelled: nothing from this file was applied. This cannot be decided again.';
  $('rState').className = waiting ? 'warn boxed' : 'note boxed';
  pairs($('rCounts'), [
    ['Rows in the file', record.rows_total], ['Valid', good], ['Invalid', bad],
  ]);
  pairs($('rAbout'), [
    ['Type', kindName(record.kind)],
    ...(record.project_id ? [['Project', uploadProjectName(record.project_id)]] : []),
    ['Uploaded', `${when(record.created_at)}${byWhom(record.created_by)}`],
    ...(record.decided_at ? [[DECISION[record.status], `${when(record.decided_at)}${byWhom(record.decided_by)}`]] : []),
    ['Copy of the file', record.document_id ? 'Kept in the company’s records, also after cancelling.' : 'The back end did not keep a copy of this file.'],
  ]);

  $('rBad').hidden = !bad;
  $('rBadTitle').textContent = `${count(bad, 'invalid row')}`;
  $('rErrors').replaceChildren(...errors.map((e) => tableRow([
    ['Row', e.row], ['Item code', e.item_code || NOTHING], ['What is wrong', e.problem],
  ])));
  $('rErrorsMore').textContent = errors.length < bad
    ? `The back end keeps the reasons of the first ${errors.length} invalid rows. ${bad - errors.length} more are not listed: correct these and upload the file again to see them.` : '';

  $('rGood').hidden = !good;
  $('rGoodTitle').textContent = count(good, 'valid row');
  $('rStored').hidden = !waiting || !state.storedProblem;
  $('rStoredText').textContent = state.storedProblem;
  const paise = waiting && record.kind === 'project_lines' ? paiseNote(rows) : '';
  $('rPaise').hidden = !paise;
  $('rPaise').textContent = paise ? `${paise} Check the rupee amounts below before you confirm.` : '';
  $('rWarnings').replaceChildren(...(good && !rows.length
    ? ['The back end keeps the rows themselves only until the decision, so they are not listed any more.']
    : reportWarnings(record)).map((text) => el('li', '', text)));
  const heads = record.kind === 'items'
    ? ['Item code', 'Description', 'Unit', 'Specification', 'Category', 'HSN code', 'Approved brands', 'On confirm']
    : ['Item code', ...Object.values(LINE).map((f) => f.label), 'On confirm'];
  $('rHead').replaceChildren(...heads.map((name) => {
    const th = el('th', Object.values(LINE).some((f) => f.label === name) ? 'num' : '', name);
    th.scope = 'col';
    return th;
  }));
  $('rHead').closest('table').hidden = !rows.length;
  $('rRows').replaceChildren(...inOrder(record).slice(0, state.shownRows).map((row) => goodRow(record, row)));
  $('rMore').hidden = rows.length <= state.shownRows;
  $('rMore').textContent = `Show more rows (${rows.length - state.shownRows} left)`;

  $('rConfirm').textContent = `Confirm ${count(good, 'valid row')}`;
  $('rCancel').textContent = 'Cancel this upload';
  $('rAfter').hidden = record.status !== 'applied'
    || (record.kind === 'project_lines' && !state.projects?.some((p) => p.id === record.project_id));
  $('rGo').textContent = record.kind === 'items' ? 'Open the catalogue' : 'Open the project';
  renderDecision();
  renderAccess();
}

/** Both buttons are locked while a decision runs, and after one that got no answer. */
function renderDecision() {
  if (!state.report) return;
  const locked = state.saving || state.unsure.has(state.report.id);
  $('rConfirm').disabled = locked || !state.report.rows_accepted || unseen();
  $('rCancel').disabled = locked;
  $('rState').hidden = state.unsure.has(state.report.id);     // the message above says more
}

function forgetReport() {
  state.reportRun += 1;
  Object.assign(state, { report: null, reportId: null, stored: null, storedProblem: '' });
  for (const id of ['rCounts', 'rAbout', 'rErrors', 'rWarnings', 'rRows', 'rPaise', 'rStoredText']) $(id).replaceChildren();
  $('rTitle').textContent = '';
}

function leaveReport() {
  if (state.saving) return;
  $('report').close();
}

/* ---------- confirming or cancelling ---------- */

function confirmQuestion(record) {
  const { rows_accepted: good, rows_rejected: bad } = record;
  const left = bad ? ` The ${count(bad, 'invalid row')} will be left out.` : '';
  if (record.kind === 'items') {
    return `${count(good, 'new material')} will be added to the catalogue. Materials that are already there do not change.${left} Added materials can be deactivated later, but not deleted.`;
  }
  const what = replacementNotes(record.accepted_rows).join(' ').replace(' They are marked below, first in the list.', '');
  return `${uploadProjectName(record.project_id)}: ${what}${left} The old values are not kept. ${paiseNote(record.accepted_rows)}`.trim();
}

async function decide(action) {
  const record = state.report;
  if (state.saving || !record || state.unsure.has(record.id)) return;
  if (action === 'confirm' && unseen()) return;
  const run = state.reportRun;
  const confirming = action === 'confirm';
  say('rNotice', '');
  complainReport('');
  setSaving(true);                    // from the first click, so a second one does nothing
  let sure = false;
  try {
    // The project may have changed since the report was opened: ask about it as it is now.
    if (confirming && comparable(record) && !(await compare(run))) {
      if (run === state.reportRun) $('rStored').focus();
      return;
    }
    sure = await ask(confirming ? {
      title: `Apply ${count(record.rows_accepted, 'valid row')}?`, text: confirmQuestion(record), yes: 'Confirm upload', no: 'Go back',
    } : {
      title: 'Cancel this upload?',
      text: `Nothing from ${record.filename} will be applied. You can upload the file again later.`,
      yes: 'Cancel upload',
      no: 'Go back',
    });
  } finally {
    if (!sure) setSaving(false);
  }
  if (!sure) return;
  if (state.report !== record) return setSaving(false);

  $(confirming ? 'rConfirm' : 'rCancel').textContent = confirming ? 'Applying…' : 'Cancelling…';
  try {
    const decided = await write(() => api.decideImport(record.id, action));
    finished(decided, confirming ? doneText(decided)
      : 'The upload was cancelled. Nothing was changed.');
  } catch (err) {
    await undecided(record, err, confirming);
  } finally {
    setSaving(false);
    renderReport();                   // the button's own words again
  }
}

const doneText = (record) => (record.kind === 'items'
  ? `Done: ${count(record.rows_accepted, 'material')} added to the catalogue.`
  : `Done: the rates and quantities of ${count(record.rows_accepted, 'material')} were saved on the project.`);

/** Show what the back end says happened, and read again whatever it changed. */
function finished(record, message) {
  showReport(record);
  say('rNotice', message);
  loadHistory();
  if (record.status !== 'applied') return;
  loadItems({ categories: true, keep: true });
  if (state.projectId) loadLines({ keep: true });
}

/** The decision did not get a plain yes. What is true now is asked, not guessed. */
async function undecided(record, err, confirming) {
  if (err instanceof Superseded || err instanceof Unauthenticated) return void failure(err);
  const refused = projectRefusal(err);
  if (refused || err instanceof Forbidden || err instanceof NotFound || !err.sent) {
    const message = refused ? `Nothing was changed. ${refused}`
      : failure(err, 'Nothing was changed: this upload is no longer available.');
    return complainReport(message, { focus: true });
  }
  if (!(err instanceof Unreachable)) {
    // The back end did answer: somebody decided it already, or a row cannot be applied.
    const now = await api.importOne(record.id).catch(() => null);
    if (now && now.status !== 'checked') {
      finished(now, '');
      return complainReport(`This upload was already ${now.status === 'applied' ? 'confirmed' : 'cancelled'}, so nothing more was done.`, { focus: true });
    }
    if (now) {
      return complainReport(`Nothing was ${confirming ? 'applied, not even the other rows' : 'changed'}: ${err.message.replace(/\.$/, '')}.${confirming ? ' If it happens again, cancel this upload, correct the file and upload it again.' : ''}`, { focus: true });
    }
  }
  state.unsure.set(record.id, Date.now());
  await settle(record);
}

/** After a lost answer: read the upload until it is certain what happened to it. */
async function settle(record) {
  let now;
  try {
    now = await api.importOne(record.id);
  } catch (err) {
    if (state.reportId !== record.id || pageLevel(err)) return;
    return complainReport('The back end stopped answering, so it is not known whether this upload was decided. Do not upload the file again. Check again in a moment.', { retry: true, focus: true });
  }
  if (state.reportId !== record.id) return;
  if (now.status !== 'checked') {
    return finished(now, now.status === 'applied' ? doneText(now) : 'The upload was cancelled. Nothing was changed.');
  }
  // A large upload may still be running, and would be counted only when it is finished.
  if (Date.now() - state.unsure.get(record.id) < SETTLE) {
    return complainReport('The answer was lost. Nothing has been changed so far, but the back end may still be working on it. Wait a minute, then check again.', { retry: true, focus: true });
  }
  state.unsure.delete(record.id);
  complainReport('Nothing was changed: the last try did not go through. You can confirm or cancel now.', { focus: true });
  renderDecision();
}

async function checkAgain() {
  if (state.saving) return;
  const record = state.report;
  if (!record || !state.unsure.has(record.id)) return openReport(state.reportId, $('rTitle').textContent);
  setSaving(true);
  try {
    await settle(record);
  } finally {
    setSaving(false);
  }
}

/** To what was just uploaded: the catalogue, or that project. */
function openUploaded() {
  const { kind, project_id: id } = state.report;
  $('report').close();
  if (kind === 'items') return openView('catalogue');
  state.projectId = id;
  $('pFind').value = '';
  Object.assign(state, { lines: [], linesLoaded: false });
  openView('project');
  renderProjectChoices();
}

/** Called by wipe() in app.js: no file, report or history of the last person may stay. */
function forgetUploads() {
  state.columnsRun += 1;
  state.historyRun += 1;
  if ($('report').open) $('report').close();
  forgetReport();
  Object.assign(state, nothingUploaded(), { unsure: new Map() });
  $('uFile').value = '';
  $('uGuide').open = false;
  for (const id of ['uColumnsLoading', 'uColumnsError', 'hLoading', 'hError', 'uBusy']) $(id).hidden = true;
  $('hRefresh').disabled = false;
  complain('uError', '');
  renderUploadProjects();
  renderUploadForm();
  renderHistory();
}

/* ---------- wiring ---------- */

$('bulkItems').addEventListener('click', () => startUpload('items'));
$('bulkLines').addEventListener('click', () => startUpload('project_lines'));
for (const radio of document.getElementsByName('uKind')) {
  radio.addEventListener('change', () => {
    state.uploadKind = radio.value;
    complain('uError', '');
    renderUploadForm();
  });
}
$('uProject').addEventListener('change', () => {
  state.uploadProject = $('uProject').value;
  complain('uError', '');
});
$('uProjectRetry').addEventListener('click', () => state.projectError?.retry());
$('uColumnsRetry').addEventListener('click', loadColumns);
$('uXlsx').addEventListener('click', () => saveTemplate(xlsxTemplate, 'xlsx'));
$('uCsv').addEventListener('click', () => saveTemplate(csvTemplate, 'csv'));
$('uPick').addEventListener('click', () => $('uFile').click());
$('uFile').addEventListener('change', () => takeFile([...$('uFile').files]));
$('uRemove').addEventListener('click', removeFile);
$('uForm').addEventListener('submit', sendFile);
// A file dropped beside the box must not replace the page with the file.
for (const type of ['dragover', 'drop']) {
  document.addEventListener(type, (e) => { if (e.dataTransfer?.types.includes('Files')) e.preventDefault(); });
}
$('uDrop').addEventListener('dragover', () => $('uDrop').classList.add('over'));
$('uDrop').addEventListener('dragleave', () => $('uDrop').classList.remove('over'));
$('uDrop').addEventListener('drop', (e) => {
  $('uDrop').classList.remove('over');
  takeFile([...e.dataTransfer.files]);
});
$('hRefresh').addEventListener('click', loadHistory);
$('hRetry').addEventListener('click', loadHistory);
$('hShowMore').addEventListener('click', () => { state.historyLimit = MAX_HISTORY; loadHistory(); });
$('rClose').addEventListener('click', leaveReport);
$('report').addEventListener('close', forgetReport);
guardEscape('report', leaveReport);
$('rRetry').addEventListener('click', checkAgain);
$('rCompare').addEventListener('click', compareAgain);
$('rMore').addEventListener('click', () => { state.shownRows += 4 * PREVIEW; renderReport(); });
$('rConfirm').addEventListener('click', () => decide('confirm'));
$('rCancel').addEventListener('click', () => decide('cancel'));
$('rGo').addEventListener('click', openUploaded);

start();

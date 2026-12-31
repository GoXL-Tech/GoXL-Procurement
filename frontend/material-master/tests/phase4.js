/* Phase 4: many materials or project rates from one Excel or CSV file. The numbers are those
 * of the task's own list of checks. What was saved is read from the database, not the page. */
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');
const { suite, seed, sleep, sql } = require('./lib');

const { bulkIds: ids, plant, closed } = seed;
const org = seed.bulk.org;
const items = (where = org) => +sql(`select count(*) from material_items where org_id='${where}'`);
const has = (code) => sql(`select count(*) from material_items where org_id='${org}' and item_code='${code}'`) === '1';
const uploads = (where = org) => +sql(`select count(*) from material_imports where org_id='${where}'`);
const status = (name) => sql(`select status from material_imports where org_id='${org}' and filename='${name}' order by created_at desc limit 1`);
const line = (code, project = plant) => JSON.parse(sql(
  `select row_to_json(l) from material_project_lines l where project_id='${project}' and item_id='${ids[code]}'`) || 'null');

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'goxl-uploads-'));
const csv = (name, ...lines) => {
  const file = path.join(dir, name);
  fs.writeFileSync(file, lines.join('\n'));
  return file;
};
const HEAD = 'item_code,description,uom,specification,category_code,hsn_code,approved_brands';
const RATES = 'item_code,tender_rate_paise,capex_rate_paise,benchmark_rate_paise,approved_qty';

/** Python's own zip and XML readers judge the template, and fill it as a person would. */
const python = (code, ...args) => execFileSync('python3', ['-c', code, ...args]).toString().trim();
const FILL = `
import sys, zipfile, json
src, out, rows = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
a = zipfile.ZipFile(src); assert a.testzip() is None
z = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED)
for n in a.namelist():
    t = a.read(n).decode()
    if n.endswith("sheet1.xml"):
        body = "".join('<row r="%d">%s</row>' % (r, "".join('<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>' % (chr(65+i), r, v) for i, v in enumerate(row))) for r, row in enumerate(rows, 2))
        t = t.replace("</sheetData>", body + "</sheetData>")
    z.writestr(n, t)
z.close()`;

suite('Phase 4', async (t) => {
  const { check, up, down, open, watch, login, url, text, seen, shot } = t;
  const IMPORTS = '**/api/v1/materials/imports';
  const still = async (p) => {
    await sleep(80);
    await p.waitForFunction(() => !state.saving
      && !(state.report && comparable(state.report) && !state.stored && !state.storedProblem) && ['hLoading', 'rLoading', 'uColumnsLoading', 'loading', 'pLoading']
      .every((id) => document.getElementById(id).hidden));
  };
  const enter = async (who, options) => {
    const p = await open(options);
    await login(p, who);
    await p.waitForSelector('#views:visible');
    await p.click('[data-view=upload]');
    await still(p);
    return p;
  };
  const choose = async (p, file, project) => {
    await p.check(`[name=uKind][value=${project ? 'project_lines' : 'items'}]`);
    if (project) await p.selectOption('#uProject', project);
    await p.setInputFiles('#uFile', file);
  };
  const send = async (p, file, project) => {
    if (await seen(p, '#report')) await p.click('#rClose');
    await choose(p, file, project);
    await p.click('#uSend');
    await still(p);
  };
  const errors = async (p) => (await p.locator('#rErrors tr').allTextContents());
  const counts = (p) => p.locator('#rCounts dd').allTextContents().then((all) => all.join('/'));
  const yes = async (p, button = '#rConfirm') => {
    await p.click(button);
    await p.waitForSelector('#confirm[open]');
    await p.click('#confirmYes');
    await still(p);
  };
  const template = async (p, button) => {
    const [got] = await Promise.all([p.waitForEvent('download'), p.click(button)]);
    const file = path.join(dir, `got-${got.suggestedFilename()}`);
    await got.saveAs(file);
    return file;
  };

  const p = await enter(seed.bulk.admin);
  const start = items();

  // -- the templates ------------------------------------------------------------------------
  let file = await template(p, '#uCsv');
  check('1 the CSV template has the back end’s own columns', fs.readFileSync(file, 'utf8') === `\ufeff${HEAD}\r\n`, fs.readFileSync(file, 'utf8'));
  const itemsXlsx = await template(p, '#uXlsx');
  const read = (f) => python(`
import sys, zipfile, re
from xml.etree import ElementTree as E
a = zipfile.ZipFile(sys.argv[1]); assert a.testzip() is None
for n in a.namelist(): E.fromstring(a.read(n))
print(",".join(re.findall("<t>(.*?)</t>", a.read("xl/worksheets/sheet1.xml").decode())))`, f);
  check('1 the Excel template is a sound workbook with the same columns', read(itemsXlsx) === HEAD, read(itemsXlsx));
  await p.click('#uGuide summary');
  check('1 every column is explained, with what is needed', (await p.locator('#uColumns tr').allTextContents()).filter((r) => /Yes/.test(r)).length === 3
    && !(await text(p, '#uColumns')).includes('—'), await text(p, '#uColumns'));
  await shot(p, 'phase4-1-form.png');
  await p.check('[value=project_lines]');
  file = await template(p, '#uCsv');
  check('2 the project template is a different one', fs.readFileSync(file, 'utf8') === `\ufeff${RATES}\r\n` && file.includes('project-rates'));
  const linesXlsx = await template(p, '#uXlsx');
  check('2 and so in Excel', read(linesXlsx) === RATES);
  check('2 paise and clearing are explained', /7200050/.test(await text(p, '#uUnits')) && /clears the value/.test(await text(p, '#uProjectPart')));
  check('2 no project is chosen for the person', await p.inputValue('#uProject') === '');
  check('2 text that would run as a formula is made harmless', await p.evaluate(() =>
    [csvCell('=1+1'), csvCell('@x'), csvCell('a,"b')].join('|')) === '\'=1+1|\'@x|"a,""b"');

  // -- what never leaves the page -----------------------------------------------------------
  const before = uploads();
  await p.check('[value=items]');
  await p.click('#uSend');
  check('no file, no upload', /Choose a file first/.test(await text(p, '#uError')));
  for (const [what, name, body, say] of [
    ['5 another file type', 'plan.pdf', 'x', /Choose an Excel file/],
    ['5 the old Excel format', 'old.xls', 'x', /old Excel format/],
    ['6 a file with nothing in it', 'nothing.csv', '', /empty/],
    ['14 more than 5 MB', 'big.csv', 'x'.repeat(5 * 1024 * 1024 + 1), /largest allowed is 5 MB/],
  ]) {
    await p.setInputFiles('#uFile', csv(name, body));
    check(`${what} is refused at once`, say.test(await text(p, '#uError')) && !await seen(p, '#uChosen'), await text(p, '#uError'));
  }
  await p.check('[value=project_lines]');
  await p.setInputFiles('#uFile', csv('rates.csv', RATES, 'STL-003,1,,,'));
  await p.click('#uSend');
  check('23 rates need a project', /Choose the project/.test(await text(p, '#uError')));
  await p.click('#uRemove');
  check('the file can be removed', !await seen(p, '#uChosen'));
  await p.evaluate(() => {
    const data = new DataTransfer();
    data.items.add(new File(['item_code\n'], 'dropped.csv'));
    document.getElementById('uDrop').dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true }));
  });
  check('a file can be dropped', await text(p, '#uName') === 'dropped.csv' && /bytes/.test(await text(p, '#uSize')));
  check('none of this reached the back end', uploads() === before);

  // -- files the back end refuses ----------------------------------------------------------
  for (const [what, name, lines, say] of [
    ['5 not really Excel', 'fake.xlsx', ['PK not a workbook'], /not a readable Excel workbook/],
    ['6 only the column names', 'heads.csv', [HEAD], /no rows under the column names/],
    ['7 needed columns missing', 'short.csv', ['item_code,specification', 'A,b'], /needs these columns: description, uom/],
    ['14 more than 2,000 rows', 'long.csv', [HEAD, ...Array.from({ length: 2001 }, (_, i) => `L-${i},d,Nos`)], /at most 2000 rows/],
  ]) {
    await send(p, csv(name, ...lines));
    check(`${what} is explained`, say.test(await text(p, '#uError')) && !await seen(p, '#report'), await text(p, '#uError'));
  }
  await send(p, itemsXlsx);
  check('6 the template sent back unfilled is explained', /no rows under/.test(await text(p, '#uError')), await text(p, '#uError'));
  check('refused files leave no upload behind', uploads() === before);

  // -- materials: check, then confirm ------------------------------------------------------
  const filled = path.join(dir, 'filled.xlsx');
  python(FILL, itemsXlsx, filled, JSON.stringify([
    ['00120', 'Steel plate 20 mm', 'MT', 'IS 2062', 'STL', '7208', 'SAIL; Tata'], ['X-2', 'Bolt', 'Nos', '', '', '', '']]));
  await send(p, filled);
  check('3 a filled Excel template is checked', await counts(p) === '2/2/0', await counts(p));
  check('17 nothing is in the catalogue yet', items() === start && status('filled.xlsx') === 'checked');
  check('17 and the page says so', /nothing has been changed yet/i.test(await text(p, '#rState')));
  const first = await text(p, '#rRows tr:first-child');
  check('3 the row is shown whole, zeros kept', ['00120', 'Steel plate 20 mm', 'IS 2062', 'STL · Structural Steel', '7208', 'SAIL, Tata'].every((s) => first.includes(s)), first);

  const mixed = csv('mixed.csv', HEAD,
    'M-1,Good one,Nos,,CEM,2523,Ultra; ACC',
    ',No code,Nos',
    'M-2,Twice,Nos',
    'M-2,Twice again,Nos',
    'M-3,,Nos',
    'M-4,Bad category,Nos,,NOPE',
    'M-5,Bad HSN,Nos,,,72A',
    'STL-003,There already,MT',
    `M-6,${'d'.repeat(301)},Nos`,
    'M-7,<img src=x onerror=window.__xss=1>,Nos,=1+1');
  await send(p, mixed);
  check('4 15 a CSV with good and bad rows', await counts(p) === '10/3/7', await counts(p));
  const why = await errors(p);
  const reason = (row, say) => why.some((r) => r.startsWith(String(row)) && say.test(r));
  check('8 missing code', reason(3, /item_code is required/), why);
  check('9 duplicate code', reason(5, /M-2 appears twice/), why);
  check('10 missing description', reason(6, /description is required/), why);
  check('11 unknown category', reason(7, /unknown category code NOPE/), why);
  check('10 bad HSN code', reason(8, /digits only/), why);
  check('9 a code already in the catalogue', reason(9, /already in the catalogue/), why);
  check('10 too long a description', reason(10, /longer than 300/), why);
  check('hostile text stays text', !await p.evaluate(() => window.__xss) && (await text(p, '#rRows')).includes('<img src=x'));
  await shot(p, 'phase4-2-mixed.png');

  await p.click('#rConfirm');
  const question = await text(p, '#confirmText');
  check('18 the question says how many, and what happens to the rest', /3 new materials will be added/.test(question) && /7 invalid rows will be left out/.test(question), question);
  await shot(p, 'phase4-3-confirm.png');
  await p.click('#confirmNo');
  await still(p);
  check('18 going back changes nothing', items() === start && status('mixed.csv') === 'checked' && await p.isEnabled('#rConfirm'));

  let posts = 0;
  await p.route('**/imports/*/confirm', async (r) => { posts += 1; await sleep(400); await r.continue(); });
  await p.evaluate(() => { const b = document.getElementById('rConfirm'); b.click(); b.click(); b.click(); });
  await p.waitForSelector('#confirm[open]');
  await p.evaluate(() => { const b = document.getElementById('confirmYes'); b.click(); b.click(); document.getElementById('rConfirm').click(); });
  await sleep(100);
  check('20 both buttons are locked meanwhile', await p.isDisabled('#rConfirm') && await p.isDisabled('#rCancel'));
  await still(p);
  await p.unroute('**/imports/*/confirm');
  check('20 any number of clicks confirms once', posts === 1, posts);
  check('18 exactly the valid rows were added', items() === start + 3 && has('M-1') && has('M-2') && has('M-7') && !has('M-4'), items() - start);
  check('18 the real result is shown', /3 materials added/.test(await text(p, '#rNotice')) && /3 valid rows were applied/.test(await text(p, '#rState')), await text(p, '#rNotice'));
  check('21 nothing more to decide', !await seen(p, '#rDecide'));
  await shot(p, 'phase4-4-done.png');
  await p.click('#rGo');
  await still(p);
  check('18 the catalogue is fresh', (await text(p, '#count')).startsWith(String(items())) && (await p.locator('#rows').textContent()).includes('M-1'), await text(p, '#count'));
  await p.click('[data-view=upload]');
  await still(p);
  check('18 the history is fresh', (await text(p, '#hRows tr:first-child')).includes('Confirmed'));

  // -- all invalid, cancelling --------------------------------------------------------------
  await send(p, csv('allbad.csv', HEAD, ',a,b', 'STL-003,x,MT'));
  check('16 no valid row, nothing to confirm', await counts(p) === '2/0/2' && await p.isDisabled('#rConfirm') && await p.isEnabled('#rCancel'));
  const stood = items();
  await send(p, csv('cancel.csv', HEAD, 'C-1,Never,Nos'));
  await yes(p, '#rCancel');
  check('19 cancelling changes nothing', items() === stood && !has('C-1') && status('cancel.csv') === 'cancelled');
  check('19 and says so, and that the file is kept', /Nothing was changed/.test(await text(p, '#rNotice')) && /Kept in the company’s records/.test(await text(p, '#rAbout')));
  check('19 the history follows', (await text(p, '#hRows tr:first-child')).includes('Cancelled'));

  // -- decided in another window ------------------------------------------------------------
  for (const [n, name, action, word] of [[21, 'raced1.csv', 'confirm', 'confirmed'], [22, 'raced2.csv', 'cancel', 'cancelled']]) {
    await send(p, csv(name, HEAD, `R-${n},Raced,Nos`));
    await p.evaluate((a) => call(`/materials/imports/${state.report.id}/${a}`, { method: 'POST' }), action);
    const now = items();
    await yes(p);
    check(`${n} an upload already ${word} is not done again`, new RegExp(`already ${word}`).test(await text(p, '#rErrorText')) && items() === now && !await seen(p, '#rDecide'), await text(p, '#rErrorText'));
  }

  // -- the code was taken after the check ----------------------------------------------------
  await send(p, csv('late.csv', HEAD, 'LATE-1,One,Nos', 'LATE-2,Two,Nos'));
  await p.evaluate(() => call('/materials/items', { method: 'POST', body: { item_code: 'LATE-2', description: 'First', uom: 'Nos' } }));
  await yes(p);
  check('one row that no longer fits stops them all, and it is said', /not even the other rows.*LATE-2/.test(await text(p, '#rErrorText')) && !has('LATE-1') && status('late.csv') === 'checked', await text(p, '#rErrorText'));
  await send(p, csv('longcode.csv', HEAD, `${'Z'.repeat(41)},Long,Nos`));
  check('a code the back end checks too late is pointed out', /longer than 40/.test(await text(p, '#rWarnings')), await text(p, '#rWarnings'));
  await send(p, csv('typo.csv', 'item_code,description,uom,HSN', 'T-1,Typo,Nos,7208'));
  check('a column name the back end ignores is pointed out', /No valid row has a value for:.*hsn_code/.test(await text(p, '#rWarnings')), await text(p, '#rWarnings'));

  // -- project rates --------------------------------------------------------------------------
  await send(p, csv('rates.csv', RATES,
    'STL-003,"72,00,060",,98000,420.125',
    'CEM-001,39500,,,1000.5',
    'CBL-002,72000.50',
    'PMP-404,1',
    'CEM-004,-5',
    'CBL-005,,,,1.23456',
    'STL-006,,,,abc'), plant);
  check('23 rates are checked for the chosen project', await counts(p) === '7/2/5' && (await text(p, '#rAbout')).includes('UPL-001 · Plant One'), await counts(p));
  const bad = (await errors(p)).join('\n');
  check('12 money with decimals or a minus', /CBL-002.*whole number of paise/.test(bad) && /CEM-004.*cannot be negative/.test(bad), bad);
  check('13 quantities with too many decimals or letters', /CBL-005.*at most 4 decimal/.test(bad) && /STL-006.*must be a number/.test(bad), bad);
  check('a material that is not in the catalogue', /PMP-404.*not in the catalogue/.test(bad));
  const steel = await text(p, '#rRows tr:has-text("STL-003")');
  check('paise are shown as rupees, with the old value', steel.includes('₹72,000.60was ₹72,000.50'), steel);
  check('a value that would be cleared is marked', steel.includes('—clears ₹70,500.00') && /1 value stored now will be cleared/.test(await text(p, '#rWarnings')), steel);
  check('new and replaced are told apart', /1 material will be added/.test(await text(p, '#rWarnings')) && /1 material already on it/.test(await text(p, '#rWarnings')), await text(p, '#rWarnings'));
  check('17 the rates did not change', line('STL-003').tender_rate_paise === 7200050 && line('CEM-001') === null);
  await p.locator('#rGood').scrollIntoViewIfNeeded();
  await p.locator('#rDecide').scrollIntoViewIfNeeded();
  await shot(p, 'phase4-5-rates.png');
  await p.click('#rConfirm');
  await p.waitForSelector('#confirm[open]');
  const ask = await text(p, '#confirmText');
  check('23 the question names the project and the clearing', /Plant One/.test(ask) && /will be cleared/.test(ask) && /5 invalid rows/.test(ask), ask);
  await p.click('#confirmYes');
  await still(p);
  const now = line('STL-003');
  check('23 the rates were saved exactly', now.tender_rate_paise === 7200060 && now.capex_rate_paise === null && now.benchmark_rate_paise === 98000 && +now.approved_qty === 420.125 && now.source === 'import', now);
  check('23 the other material was put on the project', line('CEM-001')?.tender_rate_paise === 39500 && +line('CEM-001').approved_qty === 1000.5 && line('CEM-001', closed) === null);
  await p.click('#rGo');
  await still(p);
  check('23 the project’s list is fresh', await text(p, '#projectTitle') === 'UPL-001 · Plant One' && (await text(p, '#lineRows')).includes('₹72,000.60') && (await text(p, '#lineRows')).includes('Bulk upload'));
  await p.click('#bulkLines');
  await still(p);
  check('23 the button on a project keeps that project', await p.inputValue('#uProject') === plant && await p.isChecked('[value=project_lines]'));

  // -- an items sheet sent as rates would clear everything -------------------------------------
  await send(p, csv('wrongkind.csv', HEAD, 'STL-003,Steel,MT'), plant);
  check('a sheet of the wrong type is seen before it clears rates', /3 values stored now will be cleared/.test(await text(p, '#rWarnings')) && /No valid row has a value for: tender_rate_paise/.test(await text(p, '#rWarnings')), await text(p, '#rWarnings'));
  await yes(p, '#rCancel');
  python(FILL, linesXlsx, path.join(dir, 'rates.xlsx'), JSON.stringify([['CBL-002', '98000', '', '', '010.50']]));
  await send(p, path.join(dir, 'rates.xlsx'), plant);
  check('3 rates from the Excel template', await counts(p) === '1/1/0' && (await text(p, '#rRows')).includes('₹980.00') && (await text(p, '#rRows')).includes('10.5'), await text(p, '#rRows'));
  await send(p, csv('nan.csv', RATES, 'CBL-002,1,,,NaN'), plant);
  check('13 a cell that breaks the check is explained', /not checked and nothing was changed.*NaN/.test(await text(p, '#uError')), await text(p, '#uError'));
  await send(p, csv('huge.csv', RATES, `CBL-002,${'9'.repeat(25)}`), plant);
  check('12 a number too large to store is pointed out', /too large to be stored/.test(await text(p, '#rWarnings')), await text(p, '#rWarnings'));
  await yes(p);
  check('12 confirming it fails whole, and that is said', /Nothing was applied/.test(await text(p, '#rErrorText')) && line('CBL-002') === null && status('huge.csv') === 'checked', await text(p, '#rErrorText'));
  await p.click('#rClose');

  // -- history ---------------------------------------------------------------------------------
  const listed = await p.locator('#hRows tr').count();
  check('25 the history lists the company’s uploads', listed === Math.min(20, uploads()), [listed, uploads()]);
  const row = await text(p, '#hRows tr:has-text("mixed.csv")');
  check('25 with type, counts and status', ['Material catalogue', '10', '3', '7', 'Confirmed'].every((s) => row.includes(s)), row);
  await shot(p, 'phase4-6-history.png');
  await p.click('#hRows .link:text-is("mixed.csv")');
  await still(p);
  check('26 an earlier report can be read again', (await errors(p)).length === 7 && /not listed any more/.test(await text(p, '#rWarnings')) && !await seen(p, '#rDecide'));
  await p.keyboard.press('Escape');
  check('Escape closes a report', !await seen(p, '#report'));
  await p.click('#hRows .link:text-is("typo.csv")');
  await still(p);
  check('26 an open one can still be decided', await seen(p, '#rDecide') && await p.isEnabled('#rConfirm'));
  await yes(p);
  check('26 and was', has('T-1') && status('typo.csv') === 'applied');
  await send(p, csv('many.csv', HEAD, ...Array.from({ length: 230 }, () => ',x,y'), ...Array.from({ length: 60 }, (_, i) => `N-${i},Many,Nos`)));
  check('more reasons than the back end keeps is said', (await errors(p)).length === 200 && /30 more are not listed/.test(await text(p, '#rErrorsMore')));
  check('valid rows come in parts', await p.locator('#rRows tr').count() === 50 && await seen(p, '#rMore'));
  await p.click('#rMore');
  check('and all can be read', await p.locator('#rRows tr').count() === 60);

  // -- a lost answer -----------------------------------------------------------------------------
  await send(p, csv('lost.csv', HEAD, 'LOST-1,Lost,Nos'));
  await p.route('**/imports/*/confirm', async (r) => { await r.fetch(); await r.abort(); });
  await yes(p);
  await p.unroute('**/imports/*/confirm');
  check('33 a confirm whose answer was lost is found to be done', has('LOST-1') && /1 material added/.test(await text(p, '#rNotice')), await text(p, '#rErrorText'));

  await send(p, csv('cut.csv', HEAD, 'CUT-1,Cut,Nos'));
  posts = 0;
  await p.route('**/imports/*/confirm', (r) => { posts += 1; return r.fulfill({ status: 504, body: '' }); });
  await yes(p);
  check('the buttons have their own words again', await text(p, '#rCancel') === 'Cancel this upload' && await text(p, '#rConfirm') === 'Confirm 1 valid row', await text(p, '#rCancel'));
  check('33 not done yet: both buttons stay locked', /may still be working/.test(await text(p, '#rErrorText')) && await p.isDisabled('#rConfirm') && await p.isDisabled('#rCancel'), await text(p, '#rErrorText'));
  await shot(p, 'phase4-7-interrupted.png');
  await p.click('#rClose');
  await p.click('#hRows .link:text-is("cut.csv")');
  await still(p);
  check('33 also after opening it again', await p.isDisabled('#rConfirm') && await seen(p, '#rRetry'));
  await p.click('#rRetry');
  await still(p);
  check('33 checking too soon does not unlock', await p.isDisabled('#rConfirm') && posts === 1);
  await p.evaluate(() => { const real = Date.now; Date.now = () => real() + 61000; });
  await p.click('#rRetry');
  await still(p);
  check('33 a minute later it may be tried again', await p.isEnabled('#rConfirm') && /did not go through/.test(await text(p, '#rErrorText')), await text(p, '#rErrorText'));
  await p.unroute('**/imports/*/confirm');
  await yes(p);
  check('33 and that works, once', has('CUT-1') && status('cut.csv') === 'applied');

  await p.click('#rClose');
  await choose(p, csv('halfway.csv', HEAD, 'H-1,Half,Nos'));
  await p.route(IMPORTS, (r) => (r.request().method() === 'POST' ? r.abort() : r.continue()));
  await p.click('#uSend');
  await still(p);
  await p.unroute(IMPORTS);
  check('33 an upload cut off is not called a success', /may or may not be finished/.test(await text(p, '#uError')) && await text(p, '#uName') === 'halfway.csv');

  // -- the back end is away -------------------------------------------------------------------------
  await send(p, csv('away.csv', HEAD, 'AWAY-1,Away,Nos'));
  await down();
  await yes(p);
  check('32 confirming without a back end: nothing was sent', /Nothing was saved/.test(await text(p, '#rErrorText')) && await p.isEnabled('#rConfirm'), await text(p, '#rErrorText'));
  await p.click('#rClose');
  await p.click('#hRefresh');
  await still(p);
  check('32 the history says it could not be read', /could not be reached/.test(await text(p, '#hErrorText')));
  await p.setInputFiles('#uFile', csv('away2.csv', HEAD, 'AWAY-2,Away,Nos'));
  await p.click('#uSend');
  await still(p);
  check('32 so does uploading, and the file stays chosen', /Nothing was saved/.test(await text(p, '#uError')) && await text(p, '#uName') === 'away2.csv');
  await up();
  await p.click('#uSend');
  await still(p);
  check('32 and it works when the back end returns', await counts(p) === '1/1/0' && !has('AWAY-1'));

  // -- permissions -----------------------------------------------------------------------------------
  const v = await enter(seed.bulkViewer);
  await v.click('#hRows .link:text-is("mixed.csv")');
  await still(v);
  check('27 a viewer reads the reports', (await errors(v)).length === 7);
  await v.click('#rClose');
  let had = uploads();
  await send(v, csv('viewer.csv', HEAD, 'V-1,Viewer,Nos'));
  check('27 a viewer cannot upload', /does not have permission/.test(await text(v, '#uError')) || !await seen(v, '#uForm'));
  check('27 the page turns read only', !await seen(v, '#uForm') && await seen(v, '#upload .read-only') && uploads() === had && !has('V-1'));
  await v.click('#hRows .link:text-is("away.csv")');
  await still(v);
  check('27 and offers no decision', !await seen(v, '#rDecide') && (await text(v, '#rCounts')).includes('Valid'));

  const e = await enter(seed.bulkEngineer);
  await e.check('[value=project_lines]');
  check('24 only the person’s own projects are offered', (await e.locator('#uProject option').allTextContents()).join('|') === 'Choose a project|UPL-001 · Plant One (draft)', await e.locator('#uProject option').allTextContents());
  await e.evaluate((id) => { document.querySelector('#uProject').add(new Option('Forced', id)); }, closed);
  had = uploads();
  await send(e, csv('forced.csv', RATES, 'STL-003,1'), closed);
  check('24 the back end refuses another project', /do not have access to this project/.test(await text(e, '#uError')) && uploads() === had && await seen(e, '#uForm'), await text(e, '#uError'));
  await send(p, csv('two.csv', RATES, 'STL-003,1'), closed);
  await e.click('#hRefresh');
  await still(e);
  check('24 its name is not shown', (await text(e, '#hRows tr:has-text("two.csv")')).includes('A project you cannot see'));
  await e.click('#hRows .link:text-is("two.csv")');
  await still(e);
  check('24 what it would replace cannot be read, and that is said', /could not be read/.test(await text(e, '#rWarnings')), await text(e, '#rWarnings'));
  await yes(e);
  check('24 nor can it be confirmed', /do not have access/.test(await text(e, '#rErrorText')) && line('STL-003', closed) === null && status('two.csv') === 'checked', await text(e, '#rErrorText'));
  const o = await enter(seed.bulkOverseer);
  await send(o, csv('overseer.csv', RATES, 'STL-003,1'), closed);
  check('24 seeing every project is not working on it', /do not have access/.test(await text(o, '#uError')), await text(o, '#uError'));

  const n = await open();
  await login(n, seed.unlicensed);
  await n.waitForSelector('#deniedCard:visible');
  check('28 without a licence there is no upload', /not available for your company/.test(await text(n, '#deniedTitle')) && !await seen(n, '#upload') && !await seen(n, '#views'));

  // -- companies ----------------------------------------------------------------------------------------
  const x = await enter(seed.outsider.admin);
  check('31 another company sees none of it', await seen(x, '#hEmpty') && await x.locator('#hRows tr').count() === 0);
  const foreign = sql(`select id from material_imports where org_id='${org}' and filename='away.csv'`);
  for (const action of ['', '/confirm', '/cancel']) {
    const answer = await x.evaluate(([id, a]) => fetch(`/api/v1/materials/imports/${id}${a}`,
      { method: a ? 'POST' : 'GET', headers: { 'X-Goxl-Csrf': '1' } }).then((r) => r.status), [foreign, action]);
    check(`31 nor can it reach one${action || ''}`, answer === 404, answer);
  }
  check('31 and it is untouched', status('away.csv') === 'checked' && !has('AWAY-1'));
  await send(x, csv('cats.csv', HEAD, 'OX-1,Theirs,Nos,,STL'));
  check('31 categories are the company’s own', (await errors(x)).join().includes('unknown category code STL'));

  // A colleague signs in to another company in a second tab: the cookie is shared.
  const own = items();
  const theirs = items(seed.outsider.org);
  await send(p, csv('switch.csv', HEAD, 'SW-1,Switch,Nos'));
  const tab = watch(await p.context().newPage());
  await tab.goto(url);
  await tab.waitForSelector('#views:visible');
  await tab.click('#signOut');
  await login(tab, seed.outsider.admin);
  await tab.waitForSelector('#views:visible');
  await p.click('#rConfirm');
  await p.waitForSelector('#confirm[open]');
  await p.click('#confirmYes');
  await p.waitForFunction(() => !state.saving && document.getElementById('notice').textContent);
  check('30 a confirm after a company switch is stopped', /Somebody else signed in/.test(await text(p, '#notice')) && items() === own && items(seed.outsider.org) === theirs && status('switch.csv') === 'checked');
  check('30 the first company’s upload is gone from the page', !await seen(p, '#report') && await text(p, '#rTitle') === '' && await p.evaluate(() => !state.history && !state.file && !state.report));
  await tab.click('[data-view=upload]');
  await still(tab);
  await tab.setInputFiles('#uFile', csv('switch2.csv', HEAD, 'SW-2,Switch,Nos'));
  await p.click('#signOut');
  await p.waitForSelector('#signinCard:visible');
  await login(p, seed.bulk.admin);
  await p.waitForSelector('#views:visible');
  had = [uploads(), uploads(seed.outsider.org)].join();
  await tab.click('#uSend');
  await tab.waitForFunction(() => !state.saving && document.getElementById('notice').textContent);
  check('30 an upload after a switch is stopped, and the file forgotten', [uploads(), uploads(seed.outsider.org)].join() === had && await tab.evaluate(() => state.file === null));

  // -- slow answers, and the end of a session --------------------------------------------------------------
  await p.click('[data-view=upload]');
  await still(p);
  await p.route('**/materials/imports/*', async (r) => { await sleep(600); await r.continue().catch(() => {}); });
  await p.click('#hRows .link:text-is("mixed.csv")');
  await p.click('#rClose');
  await p.unroute('**/materials/imports/*');
  await p.click('#hRows .link:text-is("cancel.csv")');
  await sleep(900);
  check('a slow answer for another upload is dropped', await text(p, '#rTitle') === 'cancel.csv' && (await text(p, '#rState')).startsWith('Cancelled'));
  await p.click('#rClose');

  await send(p, csv('expired.csv', HEAD, 'EXP-1,Expired,Nos'));
  await p.context().clearCookies();
  await yes(p);
  await p.waitForSelector('#signinCard:visible');
  check('29 an ended session: sign in again, nothing saved', /session has ended/.test(await text(p, '#signinNote')) && !has('EXP-1') && status('expired.csv') === 'checked');
  check('29 nothing of the upload stays', !await seen(p, '#report') && await p.locator('#hRows tr').count() === 0 && await p.locator('#rRows tr').count() === 0);
  check('no spreadsheet data in browser storage', await p.evaluate(() => localStorage.length + sessionStorage.length) === 0);
  await login(p, seed.bulk.admin);
  await p.waitForSelector('#views:visible');
  await p.click('[data-view=upload]');
  await p.setInputFiles('#uFile', csv('out.csv', HEAD, 'O-1,Out,Nos'));
  await still(p);
  await p.click('#signOut');
  await p.waitForSelector('#signinCard:visible');
  check('signing out forgets the chosen file', await p.evaluate(() => state.file === null && document.getElementById('uFile').files.length === 0 && document.getElementById('uName').textContent === ''));

  // -- phone ---------------------------------------------------------------------------------------------------
  const m = await enter(seed.bulk.admin, { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const fits = () => m.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  check('34 the form fits a phone', await fits());
  await m.click('#uGuide summary');
  check('34 with the column guide open too', await fits());
  await shot(m, 'phase4-8-phone-form.png');
  await send(m, csv('phone.csv', RATES, 'STL-003,7300000', 'CEM-001,oops'), plant);
  check('34 the report fits a phone', await fits() && await m.evaluate(() => {
    const d = document.getElementById('report');
    return d.scrollWidth <= d.clientWidth;
  }));
  await shot(m, 'phase4-9-phone-report.png');
  await yes(m);
  check('34 confirming works on a phone', line('STL-003').tender_rate_paise === 7300000);

  // -- size -------------------------------------------------------------------------------------------------------
  const b = await enter(seed.bulk.admin);
  await b.context().setDefaultTimeout(60000);
  b.setDefaultTimeout(60000);
  const began = Date.now();
  await send(b, csv('full.csv', HEAD, ...Array.from({ length: 2000 }, (_, i) => `F-${i},Full sheet,Nos,,STL,7208,SAIL`)));
  const checked = Date.now();
  check('14 2,000 rows, the most allowed, are checked', await counts(b) === '2000/2000/0', await counts(b));
  const was = items();
  await yes(b);
  check('14 and applied', items() === was + 2000 && /2,000 materials added/.test(await text(b, '#rNotice')), await text(b, '#rErrorText'));
  console.log(`     2,000 rows: checked in ${checked - began} ms, applied in ${Date.now() - checked} ms`);

  // 502, 504 and refusals were asked for above; anything else on the console is a fault.
  const noise = [p, v, e, o, x, m, b, tab].flatMap((page) => page.errs)
    .filter((line) => !/Failed to load resource/.test(line));
  check('35 nothing else on the console', noise.length === 0, noise);
  fs.rmSync(dir, { recursive: true, force: true });
});

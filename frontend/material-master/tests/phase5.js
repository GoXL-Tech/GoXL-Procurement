/* Phase 5: the corrections of the final check. What was saved is read from the database. */
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const { suite, seed, sleep, sql } = require('./lib');

const { finalIds: ids, site, away } = seed;
const org = seed.final.org;
const status = (name) => sql(`select status from material_imports where org_id='${org}' and filename='${name}' order by created_at desc limit 1`);
const line = (code, project = site) => JSON.parse(sql(
  `select row_to_json(l) from material_project_lines l where project_id='${project}' and item_id='${ids[code]}'`) || 'null');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'goxl-final-'));
const csv = (name, ...lines) => {
  const file = path.join(dir, name);
  fs.writeFileSync(file, lines.join('\n'));
  return file;
};
const HEAD = 'item_code,description,uom';
const RATES = 'item_code,tender_rate_paise,capex_rate_paise,benchmark_rate_paise,approved_qty';
const LINES = '**/api/v1/materials/projects/*/items';

suite('Phase 5', async (t) => {
  const { check, open, login, text, seen, shot } = t;
  const still = async (p) => {
    await sleep(80);
    await p.waitForFunction(() => !state.saving
      && !(state.report && comparable(state.report) && !state.stored && !state.storedProblem) && ['hLoading', 'rLoading', 'loading', 'pLoading']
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
  const send = async (p, file, project) => {
    if (await seen(p, '#report')) await p.click('#rClose');
    await p.check(`[name=uKind][value=${project ? 'project_lines' : 'items'}]`);
    if (project) await p.selectOption('#uProject', project);
    await p.setInputFiles('#uFile', file);
    await p.click('#uSend');
    await still(p);
  };
  const errors = (p) => p.locator('#rErrors tr').allTextContents();
  const counts = (p) => p.locator('#rCounts dd').allTextContents().then((all) => all.join('/'));
  const question = async (p) => {
    await p.click('#rConfirm');
    await p.waitForSelector('#confirm[open]');
    return text(p, '#confirmText');
  };
  const locked = async (p) => !await p.isEnabled('#rConfirm');
  const confirms = [];
  const p = await enter(seed.final.admin);
  p.on('request', (r) => { if (/\/confirm$/.test(r.url())) confirms.push(r.url()); });

  // -- 1: the values stored now cannot be read --------------------------------------------------
  const down = (r) => r.fulfill({ status: 500, json: { detail: 'broken' } });
  await p.route(LINES, down);
  await send(p, csv('blind.csv', RATES, 'STL-003,7300000,,,'), site);
  check('1 confirming is locked when the stored values cannot be read', await locked(p) && /cannot be confirmed yet/.test(await text(p, '#rStored')), await text(p, '#rStored'));
  check('1 the row does not claim what would happen', (await text(p, '#rRows tr td:last-child')).endsWith('—'), await text(p, '#rRows'));
  check('1 cancelling stays possible', await p.isEnabled('#rCancel'));
  await p.locator('#rStored').scrollIntoViewIfNeeded();
  await shot(p, 'phase5-1-locked.png');
  await p.evaluate(() => decide('confirm'));
  check('1 there is no way around the button', !await seen(p, '#confirm') && confirms.length === 0);
  await p.click('#rCompare');
  await still(p);
  check('1 a retry that fails keeps it locked', await locked(p) && await seen(p, '#rStored'));
  check('1 and has the focus', await p.evaluate(() => document.activeElement.id) === 'rStored');
  let release;
  await p.unroute(LINES);
  await p.route(LINES, async (r) => { await new Promise((done) => { release = done; }); await r.continue(); });
  await p.click('#rCompare');
  await p.waitForFunction(() => /Comparing/.test(document.querySelector('#rWarnings').textContent));
  check('1 it is locked while comparing', await locked(p) && !await seen(p, '#rStored'));
  while (!release) await sleep(20);
  release();
  await still(p);
  await p.unroute(LINES);
  check('1 a retry that works opens it', !await locked(p) && !await seen(p, '#rStored') && /3 values stored now will be cleared/.test(await text(p, '#rWarnings')), await text(p, '#rWarnings'));
  await p.route(LINES, (r) => r.abort());
  await p.click('#rConfirm');
  await still(p);
  check('1 values that cannot be read again just before the question stop it', !await seen(p, '#confirm') && await locked(p) && await seen(p, '#rStored') && confirms.length === 0);
  await p.unroute(LINES);
  await p.click('#rCompare');
  await still(p);
  await question(p);
  await p.click('#confirmNo');
  await still(p);
  check('1 nothing was changed by all this', line('STL-003').tender_rate_paise === 7200050 && status('blind.csv') === 'checked');
  await p.route(LINES, down);
  await send(p, csv('items-only.csv', HEAD, 'ONLY-1,No comparison needed,Nos'));
  check('1 new materials need no comparison', !await locked(p) && !await seen(p, '#rStored'));
  await p.unroute(LINES);

  // -- 2 to 5: every bad row is found before the question -------------------------------------------
  await send(p, csv('codes.csv', HEAD, '', `${'L'.repeat(41)},Too long,Nos`, ' , ,', `${'F'.repeat(40)},Fits,Nos`));
  check('2 a long code is an invalid row, a code of 40 is not', await counts(p) === '2/1/1' && /longer than 40 characters/.test((await errors(p))[0]), await errors(p));
  check('5 the row number is the one in the file', (await errors(p))[0].startsWith('3'), await errors(p));
  check('5 the page says what the number means', /the one Excel shows/.test(await text(p, '#rBad')) && !/Blank lines/.test(await text(p, '#rBad')));
  await send(p, csv('numbers.csv', RATES,
    'STL-003,9223372036854775808', '', 'CEM-001,,,,NaN', 'CBL-002,,,,-Infinity', `STL-006,,,,1${'0'.repeat(14)}`, 'CEM-004,250,,,1E-4'), away);
  const wrong = (await errors(p)).join('\n');
  check('3 numbers over the limits are invalid rows', /^2STL-003.*tender_rate_paise is too large/m.test(wrong) && /^6STL-006.*approved_qty is too large/m.test(wrong), wrong);
  check('4 NaN and Infinity are invalid rows', /^4CEM-001.*must be a number/m.test(wrong) && /^5CBL-002.*must be a number/m.test(wrong), wrong);
  check('4 the good row beside them is kept', await counts(p) === '5/1/4' && (await text(p, '#rRows')).includes('0.0001'), await text(p, '#rRows'));
  await p.locator('#rBad').scrollIntoViewIfNeeded();
  await shot(p, 'phase5-2-invalid.png');
  await question(p);
  await p.click('#confirmYes');
  await still(p);
  check('4 and can be applied', status('numbers.csv') === 'applied' && line('CEM-004', away).tender_rate_paise === 250 && +line('CEM-004', away).approved_qty === 0.0001 && line('STL-003', away) === null);

  // -- 6: paise and rupees ---------------------------------------------------------------------------
  await send(p, csv('paise.csv', RATES, 'STL-003,72000,"70,50,001",0,420.125'), site);
  const row = await text(p, '#rRows tr');
  check('6 every rate shows rupees and the paise of the file', row.includes('₹720.0072,000 paisewas ₹72,000.50') && row.includes('₹70,500.0170,50,001 paise') && row.includes('₹0.000 paise'), row);
  check('6 one example is spelt out above the rows', /read as paise, not rupees\. STL-003, Tender rate: 72,000 paise = ₹720\.00/.test(await text(p, '#rPaise')), await text(p, '#rPaise'));
  await p.locator('#rGood').scrollIntoViewIfNeeded();
  await shot(p, 'phase5-3-paise.png');
  const asked = await question(p);
  check('6 and again in the question', /72,000 paise = ₹720\.00/.test(asked), asked);
  await shot(p, 'phase5-4-question.png');
  await p.click('#confirmYes');
  await still(p);
  check('6 whole paise are stored, as before', line('STL-003').tender_rate_paise === 72000 && line('STL-003').capex_rate_paise === 7050001 && line('STL-003').benchmark_rate_paise === 0);
  check('6 a decided upload has no such note', !await seen(p, '#rPaise'));
  await send(p, csv('largest.csv', RATES, 'STL-003,9223372036854775807,7050001,0,420.125'), site);
  check('6 a rate too long for the page is not shown as exact', /about ₹92,23,37,20,36,85,47,758/.test(await text(p, '#rRows')), await text(p, '#rRows'));

  // -- 7: what would be cleared -------------------------------------------------------------------------
  await send(p, csv('blanks.csv', RATES, 'CEM-001,7200050,,6900000,', 'CBL-002,7200050,7050000,6900000,420.125'), site);
  let notes = await text(p, '#rWarnings');
  check('7 blank cells: how many, and in which columns', /2 values stored now will be cleared.*CAPEX rate 1, Approved quantity 1/.test(notes) && /1 material already has exactly these values/.test(notes), notes);
  check('7 a column with one value in it is not called empty', !/No valid row has a value/.test(notes), notes);
  check('7 the cells are marked with what is lost', /—clears ₹70,500\.00.*—clears 420\.125/.test(await text(p, '#rRows tr:has-text("CEM-001")')), await text(p, '#rRows'));
  await send(p, csv('column.csv', 'item_code,tender_rate_paise', 'CEM-001,7200050', 'CBL-002,7200050'), site);
  notes = await text(p, '#rWarnings');
  check('7 a missing column: which, and how much it clears', /6 values stored now will be cleared.*CAPEX rate 2, Benchmark rate 2, Approved quantity 2/.test(notes) && /No valid row has a value for: capex_rate_paise, benchmark_rate_paise, approved_qty\. The column is missing or empty in your file, and that alone clears 6 stored values/.test(notes), notes);
  await p.locator('#rGood').scrollIntoViewIfNeeded();
  await shot(p, 'phase5-5-clearing.png');
  check('7 the question says it too', /6 values stored now will be cleared/.test(await question(p)));
  await p.click('#confirmNo');
  await still(p);
  const many = Object.keys(ids).filter((code) => !['CEM-001', 'STL-003', 'CBL-002'].includes(code)).slice(0, 55);
  await send(p, csv('late-clear.csv', RATES, ...many.map((code) => `${code},100,100,100,1`), 'CEM-001,7200050,7050000,6900000,'), site);
  check('7 a clearing row at the end of a long file is shown first', await seen(p, '#rMore') && /^CEM-001.*clears 420\.125/.test(await text(p, '#rRows tr:first-child')), await text(p, '#rRows tr:first-child'));
  await question(p);
  await p.click('#confirmYes');
  await still(p);
  const cleared = line('CEM-001');
  check('7 what is cleared is what was said', cleared.approved_qty === null && cleared.tender_rate_paise === 7200050 && line('CBL-002').approved_qty !== null && line(many[54]).tender_rate_paise === 100);

  // -- a person of one project, and one who may only look --------------------------------------------------
  await send(p, csv('faraway.csv', RATES, 'STL-003,1'), away);
  const e = await enter(seed.finalEngineer);
  await e.click('#hRows .link:text-is("faraway.csv")');
  await still(e);
  check('another project’s upload stays locked, also after a retry', await locked(e) && (await e.click('#rCompare'), await still(e), await locked(e)) && /do not have access/.test(await text(e, '#rStored')), await text(e, '#rStored'));
  await send(e, csv('own.csv', RATES, 'STL-003,72100,7050001,0,420.125'), site);
  check('their own project’s is not', !await locked(e));
  const v = await enter(seed.finalViewer);
  await v.click('#hRows .link:text-is("own.csv")');
  await still(v);
  await question(v);
  await v.click('#confirmYes');
  await still(v);
  check('a viewer decides nothing', status('own.csv') === 'checked' && line('STL-003').tender_rate_paise === 72000 && !await seen(v, '#rDecide'));
  const o = await enter(seed.outsider.admin);
  check('another company sees none of it', !/blind|codes|numbers|paise/.test(await text(o, '#hRows')));

  // -- phone ------------------------------------------------------------------------------------------------
  const m = await enter(seed.final.admin, { viewport: { width: 375, height: 740 } });
  await m.route(LINES, down);
  await send(m, csv('phone.csv', RATES, 'STL-003,72000'), site);
  const wide = () => m.evaluate(() => document.querySelector('#report').scrollWidth - document.querySelector('#report').clientWidth);
  check('the locked report fits a phone', await wide() <= 0 && await seen(m, '#rCompare'), await wide());
  await m.unroute(LINES);
  await m.click('#rCompare');
  await still(m);
  check('and so does the compared one', await wide() <= 0 && !await locked(m), await wide());
  await m.locator('#rGood').scrollIntoViewIfNeeded();
  await shot(m, 'phase5-6-phone.png');
});

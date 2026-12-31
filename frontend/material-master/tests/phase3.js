/* Phase 3: a material on a project, its rates, its quantities and what was paid for it. */
'use strict';
const { suite, seed, sleep, sql } = require('./lib');

const { ids, dahej, halol, bare } = seed;
const line = (project, code) => JSON.parse(sql(
  `select row_to_json(l) from material_project_lines l where project_id='${project}' and item_id='${ids[code]}'`) || 'null');
const lineCount = (project) => +sql(`select count(*) from material_project_lines where project_id='${project}'`);

suite('Phase 3', async (t) => {
  const { check, up, down, open, watch, login, url, text, seen, shot } = t;
  const value = (p, s) => p.inputValue(s);
  const lineCodes = (p) => p.locator('#lineRows .link').allTextContents();
  const quiet = async (p) => {
    await sleep(60);
    await p.waitForFunction(() => document.getElementById('pLoading').hidden && !state.filling);
  };
  const toProjects = async (p) => { await p.click('[data-view=project]'); await quiet(p); };
  const choose = async (p, id) => { await p.selectOption('#pProject', id); await quiet(p); };
  const enter = async (who, id, options) => {
    const p = await open(options);
    await login(p, who);
    await p.waitForSelector('#views:visible');
    await toProjects(p);
    if (id) await choose(p, id);
    return p;
  };
  const openLine = async (p, code) => {
    await p.click(`#lineRows .link:text-is("${code}")`);
    await p.waitForFunction(() => document.getElementById('qLoading').hidden);
  };
  const edit = async (p, code) => {
    if (code) await openLine(p, code);
    await p.click('#lineEdit');
    await p.waitForSelector('#lineForm[open]');
  };
  const save = async (p) => {
    await p.click('#lineFormSave');
    await p.waitForSelector('#lineForm', { state: 'hidden' });
    await quiet(p);
  };
  const pick = async (p, code) => {
    await p.click('#assign');
    await p.fill('#pickSearch', code);
    await p.click(`[aria-label="Choose ${code}"]`);
  };
  const cell = (p, code, label) =>
    p.locator(`#lineRows tr:has(.link:text-is("${code}")) td[data-label="${label}"]`).textContent();
  const put = '**/materials/projects/*/items/*';
  const list = '**/materials/projects/*/items';

  // -- numbers, without a page around them ------------------------------------------------
  const p = await enter(seed.rates.admin);
  const money = await p.evaluate(() => {
    const read = (s) => { try { return readRupees(s); } catch (e) { return e.message.slice(0, 5); } };
    return ['72000', '72,000.50', '1,00,000', '100,000.05', '₹ 0.07', '1.1', '0', '', '4.35', '1.005',
      '1,5', '-1', 'abc', '1.', '1.2.3', '1e5', '19999999.99', '8192.29'].map(read);
  });
  check('9 rupees to paise is exact, and unclear text is refused', JSON.stringify(money) === JSON.stringify(
    [7200000, 7200050, 10000000, 10000005, 7, 110, 0, null, 435, 'Use a', 'Enter', 'This ', 'Enter', 'Enter', 'Enter', 'Enter', 1999999999, 819229]), money);
  check('9 every paisa up to ₹2,000 survives there and back', await p.evaluate(() => {
    for (let i = 0; i <= 200000; i += 1) if (readRupees(rupeeText(i)) !== i || readRupees(rupees(i)) !== i) return false;
    return true;
  }));
  const shownMoney = await p.evaluate(() => [rupees(0), rupees(null), rupees(5), rupees(123456789)]);
  check('12 zero and missing look different', shownMoney.join('|') === '₹0.00|—|₹0.05|₹12,34,567.89', shownMoney);

  // -- choosing -------------------------------------------------------------------------
  const options = await p.locator('#pProject option').allTextContents();
  check('1 the real projects are offered', options.length === 4 && options.some((o) => o.startsWith('EPC-001 · Dahej Utilities')), options);
  check('1 nothing is chosen for the person', (await text(p, '#pEmpty')).startsWith('Choose a project') && !await seen(p, '#assign'));
  check('1 a hostile project name is text', options.some((o) => o.includes('<b>Not started</b>')));
  await choose(p, dahej);
  check('1 the chosen project is named', await text(p, '#projectTitle') === 'EPC-001 · Dahej Utilities');
  check('4 its materials are listed', (await lineCodes(p)).join() === 'CBL-002,CEM-001,STL-003', await lineCodes(p));
  check('rates shown in rupees', await cell(p, 'STL-003', 'Tender rate') === '₹72,000.50' && await cell(p, 'STL-003', 'CAPEX rate') === '₹70,500.00');
  check('category and specification come from the catalogue', await cell(p, 'STL-003', 'Category') === 'STL · Structural Steel' && (await text(p, '#lineRows')).includes('IS 2062 E250'));
  check('12 zero shows 0, missing shows a dash', await cell(p, 'CEM-001', 'Tender rate') === '₹0.00' && await cell(p, 'CEM-001', 'CAPEX rate') === '—'
    && await cell(p, 'CEM-001', 'Approved quantity') === '0' && await cell(p, 'CBL-002', 'Approved quantity') === '—');
  check('source shown', await cell(p, 'STL-003', 'Source') === 'Bill of quantities' && await cell(p, 'CEM-001', 'Source') === 'Entered by hand');
  await shot(p, '20-project.png');
  await p.fill('#pFind', '2062');
  check('find on this project', (await lineCodes(p)).join() === 'STL-003' && /1 of 3/.test(await text(p, '#pCount')));
  await choose(p, halol);
  check('2 switching shows only the other project', (await lineCodes(p)).join() === 'STL-003' && await cell(p, 'STL-003', 'Tender rate') === '₹69,000.00' && await value(p, '#pFind') === '');
  await choose(p, bare);
  check('a project with no materials says so', /No materials are assigned/.test(await text(p, '#pEmpty')));

  // Slow answer for the first project, quick one for the second.
  await p.route(list, async (r) => { if (r.request().url().includes(dahej)) await sleep(900); await r.continue(); });
  await p.selectOption('#pProject', dahej);
  check('28 old rows go at once', (await lineCodes(p)).length === 0 && await seen(p, '#pLoading'));
  await p.selectOption('#pProject', halol);
  await sleep(1300);
  check('28 a late answer never lands under another project', (await lineCodes(p)).join() === 'STL-003' && await cell(p, 'STL-003', 'Tender rate') === '₹69,000.00'
    && (await text(p, '#projectTitle')).startsWith('MFG-002'));
  await p.unrouteAll();

  // -- assigning ------------------------------------------------------------------------
  await choose(p, dahej);
  await p.click('#assign');
  await p.fill('#pickSearch', 'STL-0');
  await p.waitForSelector('#pickRows li:has-text("STL-003")');
  check('14 a material already here cannot be chosen', await p.locator('#pickRows li:has-text("STL-003") button').count() === 0
    && /Already on this project/.test(await p.locator('#pickRows li:has-text("STL-003")').textContent()));
  await shot(p, '21-pick.png');
  await p.click('[aria-label="Choose STL-006"]');
  await p.fill('#l_tender_rate_paise', '1,5');
  await p.fill('#l_capex_rate_paise', '12.345');
  await p.fill('#l_benchmark_rate_paise', '-4');
  await p.fill('#l_approved_qty', '1.23456');
  await p.click('#lineFormSave');
  const why = await p.locator('#lineForm .why').allTextContents();
  check('11 invalid rates and quantity are explained, nothing sent', /number/.test(why[0]) && /2 decimal/.test(why[1]) && /negative/.test(why[2]) && /4 decimal/.test(why[3]) && lineCount(dahej) === 3, why);
  await shot(p, '22-invalid.png');
  await p.keyboard.press('Escape');
  check('unsaved rates: Escape asks', await seen(p, '#confirm'));
  await p.click('#confirmNo');
  check('Keep editing keeps them', await value(p, '#l_capex_rate_paise') === '12.345');
  await p.fill('#l_tender_rate_paise', '72,000.10');
  await p.fill('#l_capex_rate_paise', '');
  await p.fill('#l_benchmark_rate_paise', '0');
  await p.fill('#l_approved_qty', '1,250.0375');
  let puts = 0;
  p.on('request', (r) => { if (r.method() === 'PUT') puts += 1; });
  await p.evaluate(() => { const f = document.getElementById('lineEntry'); f.requestSubmit(); f.requestSubmit(); });
  await p.waitForSelector('#lineForm', { state: 'hidden' });
  await quiet(p);
  const made = line(dahej, 'STL-006');
  check('4 assigned as typed', made.tender_rate_paise === 7200010 && made.capex_rate_paise === null && made.benchmark_rate_paise === 0 && made.source === 'manual' && made.source_ref === null, made);
  check('10 four decimals kept', sql(`select approved_qty from material_project_lines where id='${made.id}'`) === '1250.0375');
  check('14 a double click sends once', puts === 1 && lineCount(dahej) === 4, puts);
  check('4 list and message updated', (await lineCodes(p)).includes('STL-006') && /STL-006 was assigned to EPC-001/.test(await text(p, '#notice')));

  // Somebody else assigns the same material while the form is open.
  await pick(p, 'STL-009');
  await p.fill('#l_tender_rate_paise', '5');
  sql(`insert into material_project_lines (id, org_id, project_id, item_id, tender_rate_paise) values (gen_random_uuid(), '${seed.rates.org}', '${dahej}', '${ids['STL-009']}', 111)`);
  await p.click('#lineFormSave');
  await p.waitForSelector('#lineFormError:visible');
  check('14 a late duplicate does not overwrite', /already on this project/.test(await text(p, '#lineFormError')) && line(dahej, 'STL-009').tender_rate_paise === 111);
  await p.click('#lineFormCancel');
  await p.click('#confirmYes');
  await quiet(p);

  // -- editing one value at a time --------------------------------------------------------
  const keep = ({ tender_rate_paise: a, capex_rate_paise: b, benchmark_rate_paise: c, approved_qty: q, source, source_ref: ref }) => ({ a, b, c, q, source, ref });
  let expected = keep(line(dahej, 'STL-003'));
  await openLine(p, 'STL-003');
  for (const [n, name, typed, key, stored] of [
    [5, 'tender_rate_paise', '71,999.99', 'a', 7199999], [6, 'capex_rate_paise', '70000', 'b', 7000000],
    [7, 'benchmark_rate_paise', '68500.5', 'c', 6850050], [8, 'approved_qty', '500.0001', 'q', 500.0001]]) {
    await edit(p);
    if (n === 5) {
      check('6 the form starts from the stored values', await value(p, '#l_tender_rate_paise') === '72000.50', await value(p, '#l_tender_rate_paise'));
      await shot(p, '23-edit.png');
    }
    await p.fill(`#l_${name}`, typed);
    await save(p);
    expected = { ...expected, [key]: stored };
    const now = keep(line(dahej, 'STL-003'));
    check(`${n} ${name} changed; 13 everything else kept, source and reference too`, JSON.stringify(now) === JSON.stringify(expected), now);
  }
  check('5 details and list updated', (await text(p, '#lineFields')).includes('₹71,999.99') && await cell(p, 'STL-003', 'Tender rate') === '₹71,999.99' && /saved/.test(await text(p, '#lineNotice')));
  await edit(p);
  await p.click('#lineFormSave');
  check('nothing changed, nothing sent', /nothing to save/.test(await text(p, '#lineNotice')));
  await edit(p);
  await p.fill('#l_benchmark_rate_paise', '');
  await save(p);
  check('12 emptied means missing, not zero', line(dahej, 'STL-003').benchmark_rate_paise === null && line(dahej, 'STL-003').tender_rate_paise === 7199999);

  // A colleague changes another value, then the same one.
  const other = (set) => sql(`update material_project_lines set ${set} where project_id='${dahej}' and item_id='${ids['STL-003']}'`);
  await edit(p);
  await p.fill('#l_tender_rate_paise', '71000');
  other('capex_rate_paise=6900000');
  await save(p);
  check("13 a colleague's change to another value survives", line(dahej, 'STL-003').capex_rate_paise === 6900000 && line(dahej, 'STL-003').tender_rate_paise === 7100000);
  await edit(p);
  await p.fill('#l_tender_rate_paise', '70000');
  other('tender_rate_paise=6000000, approved_qty=9');
  await p.click('#lineFormSave');
  await p.waitForFunction(() => document.getElementById('e_tender_rate_paise').textContent);
  check('13 the same value changed by somebody else: asks first', /₹60,000.00/.test(await text(p, '#e_tender_rate_paise')) && line(dahej, 'STL-003').tender_rate_paise === 6000000);
  await save(p);
  check('13 then saves only what was typed', line(dahej, 'STL-003').tender_rate_paise === 7000000 && line(dahej, 'STL-003').approved_qty === 9);

  // -- quantities -------------------------------------------------------------------------
  const q = await text(p, '#qTotals');
  check('15 ordered and received', q.includes('Ordered350.5 MT') && q.includes('Received110.2505 MT'), q);
  check('16 cancelled and net ordered', q.includes('Cancelled20 MT') && q.includes('Net ordered330.5 MT'));
  check('17 awaiting delivery, and what it is not', q.includes('Awaiting delivery220.2495 MT') && q.includes('not what is still to be ordered'));
  const moves = await p.locator('#qRows tr').allTextContents();
  check('18 movements, newest first', moves.length === 4 && /Received110.2505 MT/.test(moves[0]) && /Ordered300 MT/.test(moves[3]), moves);
  await shot(p, '24-line.png');

  // -- prices -----------------------------------------------------------------------------
  let asked = 0;
  p.on('request', (r) => { if (r.url().includes('/prices')) asked += 1; });
  await p.click('#lineMaterial');
  await p.waitForSelector('#prices:visible');
  check('prices are asked for only on request', asked === 0);
  await p.click('#priceShow');
  await p.waitForSelector('#priceBody:visible');
  const totals = await text(p, '#priceTotals');
  check('20 last, lowest, highest, average', totals.includes('Last₹73,500.00') && totals.includes('Lowest₹68,000.75') && totals.includes('Highest₹73,500.00') && totals.includes('Average₹70,833.58'), totals);
  const paid = await p.locator('#priceRows tr').allTextContents();
  check('20 newest first, with project and order', paid.length === 3 && /₹73,500.00——/.test(paid[0]) && /MFG-002 · Halol Press LinePO-2/.test(paid[1]) && /PO-1/.test(paid[2]), paid);
  check('20 said to be company-wide', /whole company/.test(await text(p, '#prices')));
  await p.locator('#prices').scrollIntoViewIfNeeded();
  await shot(p, '25-prices.png');
  await p.click('#detailClose');
  check('back on the project line', await seen(p, '#line'));
  await p.click('#lineClose');

  await openLine(p, 'CEM-001');
  check('17 below zero is shown as the back end sends it, and explained', (await text(p, '#qTotals')).includes('Awaiting delivery-7 Bag') && await seen(p, '#qMinus'));
  await p.click('#lineMaterial');
  await p.click('#priceShow');
  await p.waitForSelector('#priceBody:visible');
  check('20 long history: newest 50, then all', await p.locator('#priceRows tr').count() === 50 && /newest 50 of 55/.test(await text(p, '#priceCount')));
  await p.click('#priceMore');
  await p.waitForFunction(() => document.querySelectorAll('#priceRows tr').length === 55);
  check('20 all 55', !await seen(p, '#priceMore'));
  await p.click('#detailClose');
  await p.click('#lineClose');
  await openLine(p, 'CBL-002');
  check('no movements yet', await seen(p, '#qNone') && (await text(p, '#qTotals')).includes('Ordered0 m'));
  await p.click('#lineMaterial');
  await p.click('#priceShow');
  await p.waitForFunction(() => /No purchase prices/.test(document.getElementById('priceNote').textContent));
  check('19 empty price history', !await seen(p, '#priceBody'));
  // Edit the material itself from here: both lists follow.
  await p.click('#detailEdit');
  await p.fill('#m_description', 'LT cable, renamed');
  await p.click('#formSave');
  await p.waitForSelector('#form', { state: 'hidden' });
  await quiet(p);
  check('a material edited from here updates the project list', (await text(p, '#lineRows')).includes('LT cable, renamed') && (await text(p, '#lineFields')).includes('LT cable, renamed') && await seen(p, '#project'));
  await p.click('#detailClose');
  await p.click('#lineClose');
  await p.click('[data-view=catalogue]');
  check('the catalogue is still there', await seen(p, '#rows') && await p.locator('#rows tr').count() === 25 && !await seen(p, '#project'));
  const odd = p.errs.filter((e) => !/401.*auth\/session$/.test(e));   // asked before signing in
  check('30 no console errors for a manager', odd.length === 0, odd);

  // -- licences and permissions -------------------------------------------------------------
  const u = await open();
  await login(u, seed.unpriced.admin);
  await u.click('#rows .link');
  await u.click('#priceShow');
  await u.waitForFunction(() => document.getElementById('priceNote').textContent);
  check('21 no price licence: said there, and only there', /separate licence/.test(await text(u, '#priceNote')) && await seen(u, '#detailEdit') && await seen(u, '#detailFields'));
  await shot(u, '26-no-licence.png');
  await u.click('#detailEdit');
  await u.fill('#m_description', 'Still editable');
  await u.click('#formSave');
  await u.waitForFunction(() => /saved/.test(document.getElementById('detailNotice').textContent));
  check('21 materials can still be managed', true);
  await u.click('#detailClose');
  await toProjects(u);
  check('3 a company without projects', /no projects/.test(await text(u, '#pEmpty')) && await u.isDisabled('#pProject'));

  const n = await enter(seed.noTeam);
  check('3 somebody on no team', /no projects you can see/.test(await text(n, '#pEmpty')) && !await seen(n, '#assign'));
  await shot(n, '27-no-projects.png');
  const d = await enter(seed.noProjectPermission);
  check('22 may not list projects: said there', /permission to see projects/.test(await text(d, '#pErrorText')));
  await d.click('[data-view=catalogue]');
  check('22 the catalogue still works for them', await d.locator('#rows tr').count() === 25 && await seen(d, '#addMaterial'));
  const s = await enter(seed.seesAllButNoScope, halol);
  check('22 "see every project" is enough to read one', !await seen(s, '#pErrorText') && (await lineCodes(s)).length > 0);

  const g = await enter(seed.engineer, dahej);
  check('22 an engineer sees only their own project', (await g.locator('#pProject option').count()) === 2);
  await edit(g, 'CBL-002');
  await g.fill('#l_tender_rate_paise', '1000');
  await save(g);
  check('manage without Super Admin works', line(dahej, 'CBL-002').tender_rate_paise === 100000 && line(dahej, 'CBL-002').benchmark_rate_paise === 98000);
  await g.click('#lineClose');
  await openLine(g, 'STL-003');
  await g.click('#lineMaterial');
  await g.click('#priceShow');
  await g.waitForSelector('#priceBody:visible');
  check('20 a purchase on a project they cannot see is not named', /A project you cannot see/.test(await text(g, '#priceRows')) && !/Halol/.test(await text(g, '#priceRows')));
  await g.click('#detailClose');
  // Taken off the project while the form is open: only this project is refused.
  await edit(g);
  await g.fill('#l_tender_rate_paise', '1');
  sql(`delete from user_scopes where user_id=(select id from users where email='${seed.engineer}')`);
  await g.click('#lineFormSave');
  await g.waitForSelector('#lineFormError:visible');
  check('22 access lost while editing: not saved, still a manager', /Nothing was saved. You do not have access/.test(await text(g, '#lineFormError')) && await g.evaluate(() => state.mayManage) && line(dahej, 'STL-003').tender_rate_paise === 7000000);
  await g.click('#lineFormCancel');
  await g.click('#confirmYes');
  await g.click('#lineClose');
  await g.click('#pRefresh');
  await g.waitForSelector('#pErrorText:visible');
  check('22 a project they may not work on', /do not have access to this project/.test(await text(g, '#pErrorText')) && (await lineCodes(g)).length === 0 && !await seen(g, '#deniedCard'));
  await shot(g, '28-denied-project.png');

  const v = await enter(seed.looker, dahej);
  await edit(v, 'STL-003');
  await v.fill('#l_tender_rate_paise', '1');
  await v.click('#lineFormSave');
  await v.waitForSelector('#lineFormError:visible');
  check('23 view only: refused and said', /does not have permission/.test(await text(v, '#lineFormError')) && line(dahej, 'STL-003').tender_rate_paise === 7000000);
  await v.click('#lineFormCancel');
  await v.click('#confirmYes');
  check('23 then read only, with rates and quantities still there', !await seen(v, '#lineEdit') && await seen(v, '#qTotals'));
  await v.click('#lineClose');
  check('23 no Assign button', !await seen(v, '#assign') && await seen(v, '#project .read-only'));

  // -- companies, accounts and sessions -------------------------------------------------------
  await toProjects(p);
  const cross = await p.evaluate(async ([a, b]) => {
    const out = [];
    for (const path of [`/materials/projects/${a}/items`, `/materials/projects/${a}/items/${b}/quantities`, `/materials/items/${b}/prices`]) {
      out.push((await fetch(`/api/v1${path}`)).status);
    }
    return out;
  }, [dahej, seed.otherItem]);
  check('24 another company’s material is not found', cross[1] === 404 && cross[2] === 404, cross);
  await choose(p, dahej);
  await edit(p, 'STL-003');
  await p.fill('#l_tender_rate_paise', '2');
  const p2 = watch(await p.context().newPage());
  await p2.goto(url);
  await p2.click('#signOut');
  await p2.waitForSelector('#signinCard:visible');
  await login(p2, seed.unpriced.admin);
  await p2.waitForSelector('#rows tr');
  const foreign = await p2.evaluate(async (a) => (await fetch(`/api/v1/materials/projects/${a}/items`)).status, dahej);
  check('24 another company cannot read this project', foreign === 422, foreign);
  await p.evaluate(() => document.getElementById('lineEntry').requestSubmit());
  await p.waitForFunction(() => /not saved/.test(document.getElementById('notice').textContent));
  check('26 account switched next door: not saved, old company gone', line(dahej, 'STL-003').tender_rate_paise === 7000000 && !await seen(p, '#lineForm') && !await seen(p, '#line')
    && await p.evaluate(() => state.projects === null && !state.lines.length && document.querySelectorAll('#pProject option').length === 1 && !document.getElementById('lineRows').textContent));

  const x = await enter(seed.rates.admin, dahej);
  // The next person signs in while a slow answer for this one is on its way.
  await x.route(list, async (r) => { const answer = await r.fetch(); await sleep(900); await r.fulfill({ response: answer }).catch(() => {}); });
  await x.selectOption('#pProject', halol);
  await sleep(200);
  await x.click('#signOut');
  await login(x, seed.unpriced.admin);
  await x.waitForSelector('#rows tr');
  await sleep(1100);
  check('26 a late answer for the last person is dropped', await x.evaluate(() => !state.lines.length && state.projectId === '' && !document.getElementById('lineRows').textContent));
  await x.unrouteAll();
  await x.click('#signOut');
  await login(x, seed.rates.admin);
  await x.waitForSelector('#rows tr');
  await toProjects(x);
  await choose(x, dahej);

  await edit(x, 'STL-003');
  await x.fill('#l_tender_rate_paise', '3');
  await down();
  await x.click('#lineFormSave');
  await x.waitForSelector('#lineFormError:visible');
  check('27 back end down while saving: nothing saved, form kept', /Nothing was saved/.test(await text(x, '#lineFormError')) && await value(x, '#l_tender_rate_paise') === '3');
  await up();
  await x.route(put, async (r) => { if (r.request().method() === 'PUT') { await r.fetch(); await r.abort(); } else await r.continue(); });
  await x.click('#lineFormSave');
  await x.waitForFunction(() => /may or may not/.test(document.getElementById('lineFormError').textContent));
  check('27 answer lost: does not claim either way', line(dahej, 'STL-003').tender_rate_paise === 300);
  await x.unrouteAll();
  await x.click('#lineFormCancel');
  await x.click('#confirmYes');
  await x.click('#lineClose');
  await x.route(list, (r) => r.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"project work needs the projects module"}' }));
  await x.selectOption('#pProject', halol);
  await x.waitForSelector('#pError:visible');
  check('27 list fails: reason and Try again, no old rows', /projects module/.test(await text(x, '#pErrorText')) && (await lineCodes(x)).length === 0);
  await x.unrouteAll();
  await x.click('#pRetry');
  await quiet(x);
  check('27 Try again works', (await lineCodes(x)).join() === 'STL-003');
  await x.route('**/quantities', (r) => r.abort());
  await x.click('#lineRows .link');
  await x.waitForSelector('#qError:visible');
  check('27 quantities fail alone', await seen(x, '#lineFields') && await seen(x, '#lineEdit'));
  await x.unrouteAll();
  sql(`update sessions set expires_at=now()-interval '1 minute' where org_id='${seed.rates.org}'`);
  await x.click('#qRetry');
  await x.waitForSelector('#signinCard:visible');
  check('25 expired session: sign in, nothing left behind', !await seen(x, '#line') && await x.evaluate(() => !state.lines.length && !document.getElementById('lineFields').textContent));

  // -- phone ------------------------------------------------------------------------------
  const m = await enter(seed.rates.admin, dahej, { viewport: { width: 390, height: 844 } });
  const fits = () => m.evaluate(() => document.documentElement.scrollWidth <= innerWidth
    && [...document.querySelectorAll('dialog[open]')].every((dialog) => dialog.scrollWidth <= dialog.clientWidth));
  const sizes = [await fits()];
  await shot(m, '29-phone-project.png');
  await openLine(m, 'STL-003');
  sizes.push(await fits());
  await shot(m, '30-phone-line.png');
  await m.click('#lineEdit');
  await m.waitForSelector('#lineForm[open]');
  sizes.push(await fits());
  await shot(m, '31-phone-form.png');
  await m.click('#lineFormCancel');
  await m.click('#lineMaterial');
  await m.click('#priceShow');
  await m.waitForSelector('#priceBody:visible');
  sizes.push(await fits());
  await m.click('#detailClose');
  await m.click('#lineClose');
  await m.click('#assign');
  await m.waitForSelector('#pickRows li');
  sizes.push(await fits());
  check('29 phone: list, details, form, prices and search fit', sizes.every(Boolean), sizes);
});

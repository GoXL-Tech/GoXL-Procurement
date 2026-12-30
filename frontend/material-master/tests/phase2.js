/* Phase 2, changing: materials, their status, and categories. */
'use strict';
const { suite, seed, sleep, sql } = require('./lib');

const { org } = seed.changing;
const row = (code) => JSON.parse(sql(
  `select row_to_json(i) from material_items i where org_id='${org}' and item_code='${code}'`) || 'null');
const count = (table = 'material_items') => +sql(`select count(*) from ${table} where org_id='${org}'`);

suite('Phase 2', { apiPort: 8012, webPort: 5185 }, async (t) => {
  const { check, up, down, open, watch, login, url, text, seen, codes, settle, shot } = t;
  const value = (p, s) => p.inputValue(s);
  const add = async (p, fields) => {
    await p.click('#addMaterial');
    for (const [name, v] of Object.entries(fields)) await p.fill(`#m_${name}`, v);
  };
  const detail = async (p, code) => {
    await p.fill('#fSearch', code);
    await settle(p);
    await p.click(`#rows .link:text-is("${code}")`);
    await p.waitForSelector('#detailFields:visible');
  };
  const edit = async (p, code) => {
    await detail(p, code);
    await p.click('#detailEdit');
    await p.waitForSelector('#form[open]');
  };
  const leave = async (p) => { await p.click('#formCancel'); await p.click('#confirmYes'); await p.waitForSelector('#form', { state: 'hidden' }); };
  const writes = [];

  const p = await open();
  p.on('request', (r) => r.method() !== 'GET' && writes.push(r));
  await login(p, seed.changing.admin);
  await p.waitForSelector('#rows tr');
  check('18 a manager sees Add material', await seen(p, '#addMaterial'));

  // -- adding ---------------------------------------------------------------------------
  const before = count();
  await p.click('#addMaterial');
  await p.click('#formSave');
  check('2 required fields are named, nothing is sent',
    /item code/.test(await text(p, '#e_item_code')) && /description/.test(await text(p, '#e_description'))
    && /unit/.test(await text(p, '#e_uom')) && count() === before);
  check('2 focus goes to the first problem', await p.evaluate(() => document.activeElement.id) === 'm_item_code');
  await shot(p, '6-required.png');
  await p.fill('#m_item_code', '   ');
  await p.click('#formSave');
  check('2 spaces are not a code', /Enter/.test(await text(p, '#e_item_code')));

  await p.fill('#m_item_code', 'x'.repeat(41));
  await p.fill('#m_description', 'd'.repeat(301));
  await p.fill('#m_specification', 's'.repeat(1001));
  await p.fill('#m_uom', 'u'.repeat(17));
  await p.fill('#m_hsn_code', '73O8');
  await p.click('#formSave');
  check('4 values over the limits and a lettered HSN are refused',
    /40/.test(await text(p, '#e_item_code')) && /300/.test(await text(p, '#e_description'))
    && /1000/.test(await text(p, '#e_specification')) && /16/.test(await text(p, '#e_uom'))
    && /digits/.test(await text(p, '#e_hsn_code')) && count() === before);

  await p.fill('#m_item_code', 'STL-003');
  await p.fill('#m_description', 'Duplicate try');
  await p.fill('#m_specification', 'Kept text');
  await p.fill('#m_uom', 'MT');
  await p.fill('#m_hsn_code', '7208');
  await p.click('#formSave');
  await p.waitForFunction(() => document.getElementById('e_item_code').textContent);
  check('3 duplicate item code is explained at the field', /already used/.test(await text(p, '#e_item_code')));
  check('3 what was typed is still there', await value(p, '#m_specification') === 'Kept text' && count() === before);

  await p.fill('#m_item_code', 'NEW-001');
  check('3 the message goes when the code is changed', await text(p, '#e_item_code') === '');
  await p.fill('#m_description', '  New   beam ');
  await p.fill('#m_specification', 'Line one\nline two');
  await p.selectOption('#m_category_id', { label: 'STL · Structural Steel' });
  for (const b of ['SAIL', 'Tata', 'SAIL', 'Jindal']) { await p.fill('#m_brand', b); await p.press('#m_brand', 'Enter'); }
  check('5 brands added once each', (await p.locator('#brandList li').count()) === 3);
  await p.click('[aria-label="Remove Tata"]');
  await p.fill('#m_brand', 'JSW');                       // typed, but Add brand not pressed
  await shot(p, '7-add.png');
  await p.click('#formSave');
  await p.waitForFunction(() => /added/.test(document.getElementById('notice').textContent));
  await settle(p);
  const made = row('NEW-001');
  check('1 the material is stored as entered', made.description === 'New beam'
    && made.specification === 'Line one line two' && made.uom === 'MT' && made.hsn_code === '7208'
    && made.status === 'active' && made.category_id !== null, made);
  check('5 brands stored: removed one gone, typed one kept',
    made.approved_brands.join() === 'SAIL,Jindal,JSW', made.approved_brands);
  check('1 catalogue refreshed', (await text(p, '#count')).startsWith(`${before + 1} `));
  check('1 says when the new material is not in the rows shown', /not in the rows/.test(await text(p, '#notice')));
  await shot(p, '8-added.png');

  // Two submits before the first can answer.
  await add(p, { item_code: 'NEW-002', description: 'Twice', uom: 'Nos' });
  const sent = writes.length;
  await p.route('**/materials/items', async (r) => { await sleep(500); await r.continue(); });
  await p.evaluate(() => { const f = document.getElementById('materialForm'); f.requestSubmit(); f.requestSubmit(); });
  check('23 buttons locked while saving', await p.isDisabled('#formSave') && await p.isDisabled('#formCancel'));
  await p.keyboard.press('Escape');
  check('23 Escape cannot leave while saving', await seen(p, '#form'));
  await p.waitForSelector('#form', { state: 'hidden' });
  await p.unrouteAll();
  check('23 one request, one material', writes.length - sent === 1 && count() === before + 2, writes.length - sent);
  await settle(p);

  // -- cancelling -----------------------------------------------------------------------
  await p.click('#addMaterial');
  await p.click('#formCancel');
  check('9 an untouched form closes at once', !await seen(p, '#form'));
  await add(p, { description: 'Will be dropped' });
  await p.keyboard.press('Escape');
  check('9 Escape asks before discarding', await seen(p, '#confirm') && await seen(p, '#form'));
  await shot(p, '9-discard.png');
  await p.keyboard.press('Escape');
  await p.waitForSelector('#confirm', { state: 'hidden' });
  await p.keyboard.press('Escape');
  await p.waitForSelector('#confirm:visible');
  await p.click('#confirmNo');
  check('9 Keep editing keeps the text', await value(p, '#m_description') === 'Will be dropped');
  await leave(p);
  check('9 discarded: nothing saved', !await seen(p, '#form') && count() === before + 2);

  // -- editing --------------------------------------------------------------------------
  await edit(p, 'STL-003');
  check('6 the form starts from the stored material', await value(p, '#m_description') === 'Steel plate grade 3'
    && await value(p, '#m_hsn_code') === '7208' && (await p.locator('#brandList li').count()) === 2);
  check('7 item code is read only', !await p.isEditable('#m_item_code') && await value(p, '#m_item_code') === 'STL-003');
  await shot(p, '10-edit.png');
  await p.click('#formSave');
  check('6 nothing changed: nothing sent', /nothing to save/.test(await text(p, '#detailNotice')) && row('STL-003').description === 'Steel plate grade 3');

  await p.click('#detailEdit');
  await p.waitForSelector('#form[open]');
  await p.fill('#m_description', 'Steel plate, revised');
  sql(`update material_items set specification='Changed by a colleague' where org_id='${org}' and item_code='STL-003'`);
  await p.click('#formSave');
  await p.waitForFunction(() => /saved/.test(document.getElementById('detailNotice').textContent));
  const patch = writes.filter((r) => r.method() === 'PATCH').at(-1).postDataJSON();
  check('6 only the changed field is sent', JSON.stringify(patch) === '{"description":"Steel plate, revised"}', patch);
  check("6 a colleague's change to another field survives", row('STL-003').specification === 'Changed by a colleague');
  check('6 details updated', (await text(p, '#detailFields')).includes('Steel plate, revised') && (await text(p, '#detailFields')).includes('Changed by a colleague'));
  await settle(p);
  check('6 catalogue row updated, search kept', (await text(p, '#rows')).includes('Steel plate, revised') && await value(p, '#fSearch') === 'STL-003');
  await shot(p, '11-edited.png');

  await p.click('#detailEdit');
  await p.waitForSelector('#form[open]');
  await p.fill('#m_description', '');
  await p.fill('#m_uom', 'Kg');
  await p.click('#formSave');
  check('8 description cannot be cleared; the rest is kept', /Enter/.test(await text(p, '#e_description')) && await value(p, '#m_uom') === 'Kg');
  await p.fill('#m_description', 'Steel plate, revised');
  await p.fill('#m_uom', 'MT');
  await p.fill('#m_specification', '');
  await p.fill('#m_hsn_code', '');
  await p.selectOption('#m_category_id', '');
  while (await p.locator('#brandList button').count()) await p.locator('#brandList button').first().click();
  await p.click('#formSave');
  await p.waitForSelector('#form', { state: 'hidden' });
  const cleared = row('STL-003');
  check('8 optional values cleared', cleared.specification === null && cleared.hsn_code === null
    && cleared.category_id === null && cleared.approved_brands.length === 0 && cleared.uom === 'MT', cleared);
  await p.click('#detailClose');

  const refused = await p.evaluate(async () => {
    const { items } = await fetch('/api/v1/materials/items?search=STL-006').then((r) => r.json());
    const r = await fetch(`/api/v1/materials/items/${items[0].id}`, { method: 'PATCH',
      headers: { 'Content-Type': 'application/json', 'X-Goxl-Csrf': '1' }, body: '{"item_code":"HACK"}' });
    return r.status;
  });
  check('7 the back end refuses a changed code too', refused === 422 && row('STL-006') !== null, refused);

  // The category list fails to load: editing must not wipe the category.
  await p.route('**/materials/categories', (r) => r.abort());
  await p.reload();
  await p.waitForSelector('#rows tr');
  await edit(p, 'STL-006');
  await p.fill('#m_description', 'Edited without categories');
  await p.click('#formSave');
  await p.waitForSelector('#form', { state: 'hidden' });
  check('6 a category that could not be named is not lost', row('STL-006').category_id !== null && row('STL-006').description === 'Edited without categories');
  await p.unrouteAll();
  await p.reload();
  await p.waitForSelector('#rows tr');

  // -- status ---------------------------------------------------------------------------
  await p.selectOption('#fCategory', { label: 'CEM · Cement' });
  await p.selectOption('#fStatus', 'active');
  await detail(p, 'CEM-004');
  await p.click('#detailStatus');
  check('12 the question names the material', /Deactivate CEM-004/.test(await text(p, '#confirmTitle')) && /cement/.test(await text(p, '#confirmText')));
  await shot(p, '12-deactivate.png');
  await p.click('#confirmNo');
  check('12 cancelled: still active', row('CEM-004').status === 'active' && !await seen(p, '#confirm'));
  await p.click('#detailStatus');
  await p.click('#confirmYes');
  await p.waitForFunction(() => /now inactive/.test(document.getElementById('detailNotice').textContent));
  check('10 deactivated', row('CEM-004').status === 'inactive' && (await text(p, '#detailFields')).includes('Inactive') && await text(p, '#detailStatus') === 'Activate');
  await settle(p);
  check('10 filters kept, so it leaves the active list', (await codes(p)).length === 0
    && await value(p, '#fStatus') === 'active' && await value(p, '#fSearch') === 'CEM-004' && await value(p, '#fCategory') !== '');
  await p.click('#detailStatus');
  await p.click('#confirmYes');
  await p.waitForFunction(() => /now active/.test(document.getElementById('detailNotice').textContent));
  await settle(p);
  check('11 activated again and back in the list', row('CEM-004').status === 'active' && (await codes(p)).join() === 'CEM-004');
  check('no way to delete', !/delete/i.test(await p.evaluate(() => document.body.innerText)));
  await p.click('#detailClose');
  await p.click('#fClear');
  await settle(p);

  await p.click('#loadMore');
  await settle(p);
  const many = (await codes(p)).length;
  await p.locator('#rows .link').last().click();
  await p.waitForSelector('#detailFields:visible');
  await p.click('#detailStatus');
  await p.click('#confirmYes');
  await p.waitForFunction(() => document.getElementById('detailNotice').textContent);
  await settle(p);
  check('a change on page 2 keeps page 2 on screen', many > 25 && (await codes(p)).length === many, many);
  await p.click('#detailClose');

  // -- categories -----------------------------------------------------------------------
  const cats = count('material_categories');
  await p.click('#openCategories');
  check('13 existing categories listed', (await p.locator('#categoryRows li').count()) === cats);
  await p.click('#categoryForm [type=submit]');
  check('13 code and name required', /code/.test(await text(p, '#e_code')) && /name/.test(await text(p, '#e_name')));
  await p.fill('#c_code', 'STL');
  await p.fill('#c_name', 'Again');
  await p.click('#categoryForm [type=submit]');
  await p.waitForFunction(() => document.getElementById('e_code').textContent);
  check('15 duplicate category code explained', /already used/.test(await text(p, '#e_code')) && count('material_categories') === cats && await value(p, '#c_name') === 'Again');
  await p.fill('#c_code', 'VLV');
  await p.fill('#c_name', 'Valves');
  await p.evaluate(() => { const f = document.getElementById('categoryForm'); f.requestSubmit(); f.requestSubmit(); });
  await p.waitForFunction(() => /added/.test(document.getElementById('categoriesNotice').textContent));
  await settle(p);
  check('13 category added once', count('material_categories') === cats + 1);
  check('16 filter drop-down has it', (await p.locator('#fCategory option').allTextContents()).includes('VLV · Valves'));
  await p.click('[aria-label="Rename CEM"]');
  check('14 renaming offers the name only', (await p.locator('#categoryRows input').count()) === 1 && await value(p, '#renameInput') === 'Cement');
  await p.fill('#renameInput', 'Cement and binders');
  await shot(p, '13-categories.png');
  await p.keyboard.press('Escape');
  check('14 unsaved rename asks first', await seen(p, '#confirm'));
  await p.click('#confirmNo');
  await p.press('#renameInput', 'Enter');
  await p.waitForFunction(() => /now called/.test(document.getElementById('categoriesNotice').textContent));
  await settle(p);
  check('14 renamed, code unchanged', sql(`select name from material_categories where org_id='${org}' and code='CEM'`) === 'Cement and binders');
  check('16 list and filter show the new name', (await text(p, '#rows')).includes('Cement and binders')
    && (await p.locator('#fCategory option').allTextContents()).includes('CEM · Cement and binders'));
  await p.click('#categoriesClose');
  await p.click('#addMaterial');
  const offered = await p.locator('#m_category_id option').allTextContents();
  check('16 form drop-down has both', offered.includes('VLV · Valves') && offered.includes('CEM · Cement and binders'), offered);
  await p.click('#formCancel');
  check('25 no console errors beyond expected refusals', p.errs.every((e) => /401|422|ERR_FAILED/.test(e)), p.errs);

  // -- somebody who may only look -------------------------------------------------------
  const v = await open();
  await login(v, seed.viewer);
  await v.waitForSelector('#rows tr');
  const total = count();
  await add(v, { item_code: 'NO-1', description: 'Not allowed', uom: 'Nos' });
  await v.click('#formSave');
  await v.waitForSelector('#formError:visible');
  check('17 refusal explained, nothing saved', /does not have permission/.test(await text(v, '#formError')) && count() === total);
  await leave(v);
  check('17 the page is now read only', !await seen(v, '#addMaterial') && await seen(v, '#readOnlyNote'));
  await detail(v, 'STL-009');
  check('17 details still open, without change buttons', !await seen(v, '#detailActions'));
  await shot(v, '14-read-only.png');
  await v.click('#detailClose');
  await v.click('#openCategories');
  check('17 categories can be read, not changed', (await v.locator('#categoryRows li').count()) === cats + 1
    && await v.locator('#categoryRows button').count() === 0 && !await seen(v, '#categoryForm'));
  await v.click('#categoriesClose');
  await v.reload();
  await v.waitForSelector('#rows tr');
  await detail(v, 'STL-009');
  await v.click('#detailStatus');
  await v.click('#confirmYes');
  await v.waitForSelector('#detailActionError:visible');
  check('17 status change refused', row('STL-009').status === 'active' && !await seen(v, '#detailActions'));

  // -- licence --------------------------------------------------------------------------
  const u = await open();
  await login(u, seed.unlicensed);
  await u.waitForSelector('#deniedCard:visible');
  check('19 no licence: nothing to change', !await seen(u, '#addMaterial') && !await seen(u, '#openCategories'));

  // -- two companies in one browser -----------------------------------------------------
  await p.reload();
  await p.waitForSelector('#rows tr');
  await add(p, { item_code: 'LEAK-1', description: 'Must not cross', uom: 'Nos' });
  const p2 = watch(await p.context().newPage());
  await p2.goto(url);
  await p2.click('#signOut');
  await p2.waitForSelector('#signinCard:visible');
  await login(p2, seed.neighbour.admin);
  await p2.waitForSelector('#rows tr');
  await p.evaluate(() => document.getElementById('materialForm').requestSubmit());
  await p.waitForFunction(() => /not saved/.test(document.getElementById('notice').textContent));
  check('22 a change never lands in the other company', sql("select count(*) from material_items where item_code='LEAK-1'") === '0'
    && (await codes(p)).join() === 'NEXT-001' && !await seen(p, '#form'), await codes(p));
  const stl = row('STL-009').id;
  const cross = await p.evaluate((id) => Promise.all([['PATCH', ''], ['POST', '/deactivate']].map(([method, end]) =>
    fetch(`/api/v1/materials/items/${id}${end}`, { method, headers: { 'Content-Type': 'application/json', 'X-Goxl-Csrf': '1' },
      body: method === 'PATCH' ? '{"description":"x"}' : undefined }).then((r) => r.status))), stl);
  check("22 another company's material cannot be changed by id", cross.join() === '404,404' && row('STL-009').description.startsWith('Steel plate'), cross);

  // -- session and back end lost --------------------------------------------------------
  const x = await open();
  await login(x, seed.changing.admin);
  await x.waitForSelector('#rows tr');
  await add(x, { item_code: 'LATE-1', description: 'Too late', uom: 'Nos' });
  sql(`update sessions set expires_at=now()-interval '1 minute' where org_id='${org}'`);
  await x.click('#formSave');
  await x.waitForSelector('#signinCard:visible');
  check('20 expired session: sign in, and says it was not saved', /not saved/.test(await text(x, '#signinNote'))
    && !await seen(x, '#form') && await value(x, '#m_item_code') === '' && row('LATE-1') === null);

  await login(x, seed.changing.admin);
  await x.waitForSelector('#rows tr');
  await add(x, { item_code: 'DOWN-1', description: 'Kept while down', uom: 'Nos' });
  await down();
  await x.click('#formSave');
  await x.waitForSelector('#formError:visible');
  check('21 back end down: says nothing was saved, keeps the form', /Nothing was saved/.test(await text(x, '#formError')) && await value(x, '#m_description') === 'Kept while down');
  await up();
  await x.click('#formSave');
  await x.waitForSelector('#form', { state: 'hidden' });
  check('21 saving again works once it is back', row('DOWN-1') !== null);
  await settle(x);
  await add(x, { item_code: 'MAYBE-1', description: 'Answer lost', uom: 'Nos' });
  await x.route('**/materials/items', async (r) => { if (r.request().method() === 'POST') { await r.fetch(); await r.abort(); } else await r.continue(); });
  await x.click('#formSave');
  await x.waitForSelector('#formError:visible');
  check('21 answer lost on the way: does not claim either way', /may or may not/.test(await text(x, '#formError')) && row('MAYBE-1') !== null);

  // -- phone and keyboard ---------------------------------------------------------------
  const m = await open({ viewport: { width: 390, height: 844 } });
  await login(m, seed.changing.admin);
  await m.waitForSelector('#rows tr');
  const fits = () => m.evaluate(() => document.documentElement.scrollWidth <= innerWidth
    && [...document.querySelectorAll('dialog[open]')].every((d) => d.scrollWidth <= d.clientWidth));
  const sizes = [await fits()];
  await shot(m, '15-phone-list.png');
  await m.click('#addMaterial');
  sizes.push(await fits());
  await shot(m, '16-phone-form.png');
  await m.click('#formCancel');
  await m.click('#openCategories');
  await m.click('[aria-label="Rename STL"]');
  sizes.push(await fits());
  await shot(m, '17-phone-categories.png');
  check('24 phone: list, form and categories fit', sizes.every(Boolean), sizes);
  await m.keyboard.press('Escape');

  await m.focus('#addMaterial');
  await m.keyboard.press('Enter');
  for (const k of ['KEY-1', 'Nos', 'By keyboard']) { await m.keyboard.type(k); await m.keyboard.press('Tab'); }
  await m.keyboard.press('Enter');                        // now in the specification box
  await m.focus('#m_description');
  await m.keyboard.press('Enter');
  await m.waitForSelector('#form', { state: 'hidden' });
  check('keyboard only: a material can be added', row('KEY-1')?.uom === 'Nos');
});

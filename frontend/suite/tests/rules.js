/* What must hold on every screen: the menu follows the person's permissions, text from the
 * back end is never run as HTML, a refusal keeps what was typed, a session that ended or
 * changed leaves nothing on the page, and it all works on a phone. */
'use strict';
const { suite, seed, sleep, sql } = require('./lib');

suite('rules', async (t) => {
  // -- signing in
  const page = await t.open();
  await t.login(page, seed.admin, 'wrong-password-1');
  await page.waitForSelector('.formError:not([hidden])');
  t.check('a wrong password is refused with nothing shown behind it', !(await page.locator('#side').count()));
  t.check('the e-mail stays typed', await page.inputValue('[name=identifier]') === seed.admin);
  await t.login(page, seed.admin);
  await page.waitForSelector('#side a');
  await t.settle(page);
  t.check('nothing is kept in the browser', await page.evaluate(() => localStorage.length + sessionStorage.length + document.cookie.length) === 0);

  t.check('Start here is the first page', /^#\/home/.test(await page.evaluate(() => location.hash)) && /From BOQ to payment/.test(await page.innerText('#main')));
  const lines = await page.$$eval('#side .nav a', (as) => as.map((a) => [Boolean(a.querySelector('.ico svg')), a.innerText.trim()]));
  t.check('every menu line has its icon and its name once', lines.length > 5 && lines.every(([pic, text]) => pic && !/^(.+)\s+\1$/s.test(text)), JSON.stringify(lines.slice(0, 4)));
  t.check('a real company is shown no preview screens', !/Material Reconciliation|Brand & Theme/.test(await page.textContent('#side')));
  await page.mouse.move(700, 400);
  await page.mouse.move(5, 300);
  t.check('the menu comes when the mouse is at the left edge', await page.evaluate(() => document.getElementById('side').classList.contains('open')));
  await page.fill('#side .find', 'vendor man');
  t.check('and finds a screen', await page.locator('#side .nav a:visible').count() === 1);
  await page.press('#side .find', 'Enter');
  await t.settle(page);
  t.check('which Enter opens', /^#\/vendors/.test(await page.evaluate(() => location.hash)));

  // -- the menu is the person's own
  const store = await t.as(seed.store_manager);
  const menu = await store.textContent('#side');
  t.check('a store manager gets the stores', /Inventory/.test(menu) && /Receive Material/.test(menu), menu);
  t.check('and not the money or the settings', !/Payables|Users & Access|CEO Summary/.test(menu), menu);
  await t.go(store, '#/payables');
  t.check('typing the address does not open it', /Not available/.test(await store.innerText('#main')));
  const vendor = await t.as(seed.vendorA);
  t.check('a vendor sees only the vendor side', !/Requisitions|Vendors|Approvals/.test(await vendor.textContent('#side')), await vendor.textContent('#side'));

  // -- the bell and the Notification Center
  await t.go(page, '#/home');
  await page.click('#bell');
  await page.waitForSelector('.pop:not([hidden]) h4');
  await sleep(600);
  const shown = await page.innerText('.pop:not([hidden])');
  t.check('the bell names the designation', /Notifications · Super Admin/.test(shown), shown);
  const count = await page.evaluate(() => Number(document.querySelector('#bell .dot').textContent || 0));
  const inBell = await page.locator('.pop:not([hidden]) .it:not(.foot)').count();
  t.check('and lists what it counts', inBell === Math.min(count, 8), `${inBell} of ${count}`);
  await page.click('.pop:not([hidden]) .foot');
  await t.settle(page);
  t.check('it opens the Notification Center, and closes', await page.locator('.pop:visible').count() === 0 && /Upcoming events/.test(await page.innerText('#main')) && !(await page.locator('#main iframe').count()));
  for (const tab of ['log', 'rules', 'mine']) {
    await t.go(page, `#/notifications?tab=${tab}`);
    t.check(`its ${tab} tab opens`, !/pending_provider|Something went wrong/.test(await page.innerText('#main')), (await page.innerText('#main')).slice(0, 200));
  }
  await t.go(store, '#/notifications?tab=rules');
  t.check('only the Super Admin can change the rules', await store.locator('#main form button[type=submit]').count() === 0 && await store.locator('#main form input:enabled').count() === 0);
  await t.go(vendor, '#/notifications');
  t.check('a vendor has its own messages only', !/Upcoming events|Sent log/.test(await vendor.innerText('#main')));

  // -- the project in the top bar
  const screens = await page.locator('#side .nav a').evaluateAll((a) => a.map((x) => x.getAttribute('href')));
  const without = [];
  for (const at of screens) { await t.go(page, at); if (!await page.locator('#projSel').isVisible()) without.push(at); }
  t.check('every screen has the project drop-down', screens.length > 20 && without.length === 0, without);
  await page.selectOption('#projSel', seed.project);
  await t.go(page, '#/orders');
  t.check('the chosen project stays chosen', await page.inputValue('#projSel') === seed.project);
  await page.selectOption('#projSel', '');
  t.check('a vendor has no project drop-down', await vendor.locator('#projSel').count() === 0);

  // -- text is only text
  const evil = '<img src=x onerror="window.hacked=1"><b>bold</b>';
  sql(`UPDATE requisitions SET description = '${evil}' WHERE id = (SELECT id FROM requisitions LIMIT 1)`);
  await t.go(page, '#/requisitions');
  t.check('HTML in a description is shown as typed', (await page.innerText('#main')).includes(evil));
  t.check('and never run', await page.evaluate(() => window.hacked === undefined && !document.querySelector('#main img')));

  // -- a refusal
  await t.go(page, '#/access');
  await page.getByRole('button', { name: 'Add a person' }).click();
  await page.fill('dialog [name=full_name]', 'Nobody');
  await page.click('dialog button[type=submit]');
  t.check('a missing field is named', /This is needed/.test(await page.innerText('dialog')));
  await page.fill('dialog [name=email]', seed.officer);
  await page.waitForFunction(() => document.querySelector('dialog [name=roles]').options.length > 3);
  await page.selectOption('dialog [name=roles]', 'ceo');
  await page.click('dialog button[type=submit]');
  await page.waitForSelector('dialog .formError:not([hidden])');
  t.check('the back end’s refusal is shown and the typing kept', await page.inputValue('dialog [name=full_name]') === 'Nobody', await page.innerText('dialog'));
  await page.evaluate(() => document.querySelectorAll('dialog').forEach((d) => d.close()));

  // -- rupees are read digit by digit
  await t.go(page, '#/payables');
  await page.getByRole('button', { name: 'Add an old bill' }).click();
  await page.fill('dialog [name=amount_paise]', '12.345');
  await page.click('dialog button[type=submit]');
  t.check('a third decimal of a rupee is refused, not rounded', await page.locator('dialog [name=amount_paise]').getAttribute('aria-invalid') === 'true');
  await page.evaluate(() => document.querySelectorAll('dialog').forEach((d) => d.close()));

  // -- a long approval chain
  const CHAIN = ['procurement_officer', 'store_manager', 'procurement_manager', 'project_manager', 'engineering_head', 'accounts_finance', 'ceo'];
  const boss = await t.as(seed.rulesAdmin);
  const api = (method, ...given) => boss.evaluate(async ([m, all]) => (await import('/suite/js/api.js'))[m](...all), [method, given]);
  const saved = async () => (await api('get', 'approvals/rules')).find((r) => r.ladder === 'order').bands;
  await api('put', 'approvals/rules/order', { project_id: null, bands: [{ up_to_paise: 10000000, steps: ['procurement_manager'] }, { up_to_paise: null, steps: CHAIN }] });
  const change = async () => {
    await t.go(boss, '#/workflow');
    await boss.reload();
    await boss.waitForSelector('#side a', { state: 'attached' });
    await t.settle(boss);
    await boss.locator('.card').filter({ has: boss.getByRole('heading', { name: 'Orders', exact: true }) }).getByRole('button', { name: 'Change' }).click();
    await boss.waitForFunction(() => { const all = [...document.querySelectorAll('dialog select')]; return all.length && all.every((s) => !s.disabled); });
  };
  await change();
  const long = boss.locator('dialog .line').nth(1);
  t.check('every approver of a long chain is in the form', JSON.stringify((await long.locator('select').evaluateAll((all) => all.map((s) => s.value))).filter(Boolean)) === JSON.stringify(CHAIN), await long.innerText());
  await t.shot(boss, 'long-chain.png');
  await boss.locator('dialog .line').first().locator('[name=up_to_paise]').fill('200000');
  await boss.click('dialog button[type=submit]');
  await boss.waitForFunction(() => !document.querySelector('dialog'));
  let bands = await saved();
  t.check('changing an amount keeps all of them, in order', bands[0].up_to_paise === 20000000 && JSON.stringify(bands[1].steps) === JSON.stringify(CHAIN), bands);
  await change();
  await long.locator('[name=s7]').selectOption('super_admin');
  await boss.click('dialog button[type=submit]');
  await boss.waitForFunction(() => !document.querySelector('dialog'));
  bands = await saved();
  t.check('and another approver can be added at the end', JSON.stringify(bands[1].steps) === JSON.stringify([...CHAIN, 'super_admin']) && bands[0].steps.length === 1, bands);

  // -- another person signs in, in another tab of the same browser
  const other = t.watch(await page.context().newPage());
  await other.goto(t.url);
  await other.waitForSelector('#side a');
  await other.getByRole('button', { name: 'Sign out' }).click();
  await other.waitForSelector('[name=identifier]');
  await t.login(other, seed.pm);
  await other.waitForSelector('#side a');
  let written = 0;
  page.on('request', (r) => { if (r.method() !== 'GET') written += 1; });
  await t.go(page, '#/requisitions');
  await page.getByRole('button', { name: 'Request a service' }).click().catch(() => {});
  if (await page.locator('dialog').count()) {
    await page.waitForFunction(() => document.querySelector('dialog [name=project_id]').options.length > 1);
    await page.selectOption('dialog [name=project_id]', { index: 1 });
    await page.fill('dialog [name=description]', 'Typed by the person before');
    await page.fill('dialog [name=uom]', 'nos');
    await page.fill('dialog [name=quantity]', '1');
    await page.fill('dialog [name=required_by]', '2030-01-01');
    await page.click('dialog button[type=submit]');
    await sleep(900);
  }
  t.check('nothing is saved in the next person’s name', written === 0 && sql("SELECT count(*) FROM requisitions WHERE description = 'Typed by the person before'") === '0', written);
  t.check('and the first person’s page is gone', !/Request a service/.test(await page.innerText('body')), (await page.innerText('body')).slice(0, 200));

  // -- the session ends
  sql(`DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE email = '${seed.pm}')`);
  await other.evaluate(() => { location.hash = '#/approvals'; });
  await other.waitForSelector('[name=identifier]');
  t.check('when the session ends the figures go and sign-in comes', /session has ended/.test(await other.innerText('body')) && !(await other.locator('table').count()));

  // -- the GSTR-2B file, as the GST portal's own JSON
  const accounts = await t.as(seed.accounts_finance);
  await t.go(accounts, '#/gst');
  const sendFile = async (content) => {
    await accounts.getByRole('button', { name: 'Upload GSTR-2B' }).click();
    await accounts.setInputFiles('dialog [name=file]', { name: '2b.json', mimeType: 'application/json', buffer: Buffer.from(content) });
    await accounts.click('dialog button[type=submit]');
  };
  const gstin = await accounts.evaluate(async () => (await (await import('/suite/js/api.js')).get('payables/gst/vendors'))[0].vendor_gstin);
  const b2b = [{ ctin: gstin, inv: [{ inum: 'INV-1', dt: '05-11-2026', txval: 100, igst: 18, cgst: 0, sgst: 0 }, { inum: '<b>x</b>', txval: 1, igst: 'abc' }] }];
  await sendFile(JSON.stringify({ data: { docdata: { b2b } } }).slice(0, -9));
  await accounts.waitForSelector('dialog .formError:not([hidden])');
  t.check('a damaged GSTR-2B file is refused in plain words', /damaged or incomplete/.test(await accounts.innerText('dialog .formError')));
  await t.shot(accounts, 'gstr2b-refused.png');
  accounts.once('dialog', (d) => d.accept());
  await accounts.click('dialog button:has-text("Cancel")');
  await sendFile(JSON.stringify({ data: { rtnprd: '112026', docdata: { b2b, cdnr: [{}] } } }));
  await accounts.waitForSelector('dialog li');
  const left = await accounts.innerText('dialog');
  t.check('a GSTR-2B JSON file is read, and what was left out is named', /igst is not a number/.test(left) && /credit and debit notes/.test(left) && !(await accounts.locator('dialog li b').count()), left);
  await t.shot(accounts, 'gstr2b-read.png');
  await accounts.click('dialog button:has-text("Close")');
  await t.settle(accounts);
  t.check('its invoice is compared with ours', /mismatch/i.test(await accounts.innerText('#main table')), await accounts.innerText('#main'));
  await t.shot(accounts, 'gstr2b-result.png');

  // -- Department Views: the table, a department under it, its edit, and the request it starts
  const dept = await t.as(seed.admin);
  await t.go(dept, '#/departments');
  await dept.waitForSelector('#department h2');
  const second = dept.locator('#main table').first().locator('button.link').last();
  const chosen = (await second.innerText()).trim();
  await second.click();
  await dept.waitForFunction((name) => document.querySelector('#department h2')?.textContent.startsWith(name), chosen);
  t.check('choosing a department shows its work under the table', /Requisitions raised/.test(await dept.innerText('#department')) && /by type & store/.test(await dept.innerText('#department')));
  await dept.click('#department button:has-text("Edit")');
  await dept.fill('dialog [name=name]', `${chosen} works`);
  await dept.click('dialog button:has-text("Save")');
  await dept.waitForFunction((name) => document.querySelector('#department h2')?.textContent.startsWith(name), `${chosen} works`);
  t.check('a department is renamed without losing its place', /dept=/.test(dept.url()) && (await dept.innerText('#department h2')) === `${chosen} works department`);
  await t.shot(dept, 'departments.png');

  // -- Tender & Project Plan: several files at once, their kinds, and the team's note
  const bid = await t.as(seed.admin);
  await t.go(bid, '#/tender');
  const sheet = { mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4 a small file') };
  await bid.setInputFiles('#main input[type=file]', [{ name: 'Addendum 01.pdf', ...sheet }, { name: 'GCC & SCC.pdf', ...sheet }]);
  await bid.waitForSelector('#main td:has-text("GCC & SCC.pdf")');
  t.check('two files are added at once and sorted by their names', /Addendum/.test(await bid.innerText('#main tr:has-text("Addendum 01.pdf")')) && /Commercial/.test(await bid.innerText('#main tr:has-text("GCC & SCC.pdf")')), await bid.innerText('#main'));
  await bid.click('#main tr:has-text("GCC & SCC.pdf") button:has-text("Mark reviewed")');
  await bid.waitForSelector('#main tr:has-text("GCC & SCC.pdf") .badge.good');
  await bid.click('[role=tab]:has-text("Conditions & AI comments")');
  await bid.click('button:has-text("Add a condition")');
  await bid.selectOption('dialog [name=kind]', 'payment_terms');
  await bid.fill('dialog [name=quoted_text]', 'Bills are paid in 45 days');
  await bid.selectOption('dialog [name=risk]', 'high');
  await bid.click('dialog button:has-text("Add")');
  const terms = bid.locator('.clause', { hasText: 'Bills are paid in 45 days' });
  await terms.waitFor();
  await terms.locator('input').fill('Ask for 30 days');
  await terms.locator('button:has-text("Save")').click();
  await bid.waitForSelector('text=Comment saved.');
  await bid.reload();
  await terms.waitFor();
  t.check('a condition shows its risk and keeps the note of the team', /High risk/.test(await terms.innerText()) && (await terms.locator('input').inputValue()) === 'Ask for 30 days');
  await bid.click('[role=tab]:has-text("Project bar charts")');
  await t.settle(bid);
  t.check('its charts open', !/Something went wrong/.test(await bid.innerText('#main')));
  await t.shot(bid, 'tender.png');

  // -- a phone
  const phone = await t.as(seed.officer, { viewport: { width: 375, height: 760 }, isMobile: true, hasTouch: true });
  for (const at of ['#/home', '#/dashboard', '#/departments', '#/requisitions', '#/vendors', '#/rfq', '#/orders', '#/approvals', '#/services']) {
    await t.go(phone, at);
    t.check(`${at} fits a phone`, await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth), await phone.evaluate(() => document.documentElement.scrollWidth));
  }
  await phone.click('#menuBtn');
  t.check('the menu opens on a phone', await phone.locator('#side a').first().isVisible());
  await t.shot(phone, 'phone.png');
});

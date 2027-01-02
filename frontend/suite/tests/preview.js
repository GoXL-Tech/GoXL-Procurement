/* On a demonstration: the screens without a back end yet open as previews that say so, cannot
 * reach the page around them or the back end, and hand over to the live screens. And the tour. */
'use strict';
const { suite, seed } = require('./lib');

suite('preview', async (t) => {
  const page = await t.open();
  const who = { kinds: ['epc', 'gen'], group: 'company', company: 'Us', role: 'Super Admin', name: 'Somebody', user_id: 'admin', identifier: seed.admin, password: seed.pw, sees: 'Everything' };
  const other = { ...who, kinds: ['mfg'], name: 'Somebody Else', user_id: 'else' };
  await page.route('**/api/v1/demo/logins', (r) => r.fulfill({ json: { logins: [who, other] } }));
  await page.route('https://**', (r) => r.abort());
  await page.reload();
  await page.waitForSelector('.logins');
  const listed = () => page.innerText('.gate .in');
  await page.selectOption('#demoType', 'mfg');
  t.check('a demo type shows its own people', /Somebody Else/.test(await listed()) && /Capex Approval & Plan/.test(await listed()));
  await page.selectOption('#demoType', 'gen');
  t.check('and says what is switched off', !/Somebody Else/.test(await listed()) && /Switched off: market, negotiation/.test(await listed()));
  await page.fill('#password', 'wrong');
  await page.click('button[type=submit]');
  await page.getByText('Wrong user ID or password').waitFor();
  t.check('a wrong password is said plainly', true);
  page.errs = [];                                 // the refusal just asked for
  await page.getByRole('button', { name: 'Fill' }).click();
  t.check('Fill types the login', await page.inputValue('#user_id') === 'admin' && await page.inputValue('#password') === seed.pw);
  const api = [];
  await page.click('button[type=submit]');
  await page.waitForSelector('#tourOffer');
  await page.getByRole('button', { name: 'Not now' }).click();
  page.on('request', (r) => { if (r.url().includes('/api/') && r.frame() !== page.mainFrame()) api.push(r.url()); });
  const frame = page.frameLocator('#preview iframe');
  for (const [at, says] of [['schedule', 'Project schedule'], ['boq', 'New project from BOQ'], ['costing', 'Cost and margin'], ['rules', 'Our rules'], ['reconcile', 'Material reconciliation'], ['revisions', 'BOQ revisions'], ['clientbill', 'Work done'], ['brand', 'Brand and theme']]) {
    await page.evaluate((to) => { location.hash = `#/${to}`; }, at);
    const shown = await frame.getByRole('heading', { name: says }).first().waitFor({ timeout: 15000 }).then(() => true, () => false);
    t.check(`${at} opens and says it is not connected`, shown && /not connected yet/.test(await page.innerText('#main')));
  }
  const inside = page.frames().find((f) => f !== page.mainFrame());
  t.check('a preview cannot read the page around it', await inside.evaluate(() => { try { return !parent.document; } catch { return true; } }));
  t.check('nor call the back end', await inside.evaluate((url) => fetch(`${url}api/v1/auth/session`).then(() => false, () => true), t.url) && api.length === 0, api);
  page.errs = [];                                 // the refusal just asked for
  await inside.evaluate(() => App.nav('orders'));
  await page.waitForFunction(() => location.hash === '#/orders');
  await t.settle(page);
  t.check('a link to a live screen opens the live one', await page.locator('#preview').isHidden() && /Purchase/.test(await page.innerText('#main')));
  await page.click('#tourBtn');
  await page.getByRole('button', { name: 'Walk me through the app' }).click();
  for (let i = 1; i <= 9; i += 1) {
    await page.waitForFunction((n) => document.querySelector('#tourBox small')?.textContent === `Step ${n} of 9`, i, { timeout: 9000 });
    await page.keyboard.press('ArrowRight');
  }
  t.check('the tour walks through its nine steps and ends', await page.locator('#tourBox').count() === 0);
});

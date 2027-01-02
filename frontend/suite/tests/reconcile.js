/* Progress and use are entered against the norm, and what is too much is marked: as the Super
 * Admin and as a store keeper, who has no prices. */
'use strict';
const { suite, seed } = require('./lib');

suite('reconcile', async (t) => {
  const page = await t.as(seed.admin);
  await page.getByRole('button', { name: 'Not now' }).click({ timeout: 2000 }).catch(() => {});
  const text = () => page.innerText('#main');
  const row = (name) => page.locator('#main tr', { hasText: name });
  const save = async () => {                       // the message of an earlier save may still be there
    const kept = page.waitForResponse((r) => r.request().method() === 'PUT' && r.url().includes('/reconciliation/') && r.ok());
    const drawn = kept.then(() => page.waitForResponse((r) => r.request().method() === 'GET' && r.url().includes('/reconciliation/projects/')));
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await drawn;
    await t.settle(page);
  };
  await t.go(page, `#/reconcile?project=${seed.boqProject}`);
  t.check('each material has its need', /Binding wire/.test(await text()) && /No progress yet/.test(await text()), await text());
  t.check('the page is live, not a preview', !/not connected yet/.test(await text()) && await page.locator('#side a[data-id=reconcile] em').count() === 0);
  const wire = row('Binding wire');
  await wire.getByLabel(/^Work done/).fill('50');
  await wire.getByLabel(/^Actually used/).fill('60');
  await save();
  t.check('use above the norm is marked', /Excess use 15 kg/.test(await wire.innerText()), await wire.innerText());
  t.check('and counted', /Used too much\s*1/i.test(await text()), await text());
  await wire.getByLabel(/^Actually used/).fill('45');
  await save();
  t.check('use by the norm matches', /Matches/.test(await wire.innerText()), await wire.innerText());
  await wire.getByLabel(/^Work done/).fill('120');
  t.check('more than 100% is marked', await wire.getByLabel(/^Work done/).getAttribute('aria-invalid') === 'true');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.getByText('Correct the figure marked in red first.').waitFor();
  t.check('and not saved', true);
  await t.go(page, `#/reconcile?project=${seed.boqProject}&result=matches`);
  t.check('the list can be narrowed to one result', await page.locator('#main tbody tr').count() === 1, await text());
  await t.go(page, `#/reconcile?project=${seed.boqProject}`);
  await row('Binding wire').getByLabel(/^Actually used/).fill('60');
  await save();
  await t.shot(page, 'reconcile.png');
  await page.setViewportSize({ width: 390, height: 800 });
  t.check('it fits a phone', await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await t.shot(page, 'reconcile-phone.png');

  const store = await t.as(seed.siteStore);
  await store.getByRole('button', { name: 'Not now' }).click({ timeout: 2000 }).catch(() => {});
  await t.go(store, `#/reconcile?project=${seed.boqProject}`);
  const seen = await store.innerText('#main');
  t.check('a store keeper enters use and sees no money', /Binding wire/.test(seen) && !/₹/.test(seen) && await store.getByLabel(/^Actually used/).count() > 0, seen);
});

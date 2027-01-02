/* A project's schedule is drafted, changed and frozen, and its client is billed for the work
 * done: all through the screens. */
'use strict';
const { suite, seed } = require('./lib');

suite('site', async (t) => {
  const page = await t.as(seed.admin);
  await page.getByRole('button', { name: 'Not now' }).click({ timeout: 2000 }).catch(() => {});
  const text = () => page.innerText('#main');
  const press = (name) => page.getByRole('button', { name, exact: true }).first().click();
  const inBox = async (name) => { await page.locator('dialog[open]').getByRole('button', { name, exact: true }).click(); await page.waitForSelector('dialog[open]', { state: 'detached' }); await t.settle(page); };
  const at = (screen, tab = '') => t.go(page, `#/${screen}?project=${seed.boqProject}${tab && `&tab=${tab}`}`);

  await at('schedule');
  t.check('the schedule has the BOQ’s stages', /Piling and foundations/.test(await text()) && await page.locator('.gantt i.work').count() >= 4, await text());
  await t.shot(page, 'schedule.png');
  const row = page.getByRole('row', { name: /^Earthwork/ });
  const ends = await page.getByRole('row', { name: /^Piling/ }).innerText();
  await row.getByRole('button', { name: 'Edit' }).click();
  await page.fill('dialog [name=days]', '60');
  await inBox('Save');
  t.check('what follows an activity moves with it', await page.getByRole('row', { name: /^Piling/ }).innerText() !== ends);
  await press('Freeze the baseline');
  await inBox('Freeze');
  t.check('the baseline is frozen', /Baseline\s*Frozen/i.test(await text()), await text());
  await at('schedule', 'docs');
  await press('Add as milestone');
  await page.getByText('On the schedule', { exact: true }).waitFor();
  t.check('a contract’s limit goes on the schedule', /On the schedule/.test(await text()), await text());
  await t.shot(page, 'documents.png');
  for (const tab of ['material', 'man', 'progress']) { await at('schedule', tab); await t.shot(page, `${tab}.png`); }
  await page.getByRole('row', { name: /^Piling/ }).getByRole('button', { name: 'Update' }).click();
  await page.fill('dialog [name=percent]', '55');
  await inBox('Save');
  t.check('progress is entered', /55%/.test(await page.getByRole('row', { name: /^Piling/ }).innerText()));

  await at('clientbill');
  t.check('the first bill is there', /RA-1/.test(await text()) && /With the client/.test(await text()), await text());
  await page.locator('tr', { hasText: 'RCC M25' }).locator('.qty').fill('70');
  await press('Save the work done');
  await page.getByText('Work done saved.').waitFor();
  await t.settle(page);
  t.check('new work is ready to bill', /Ready to bill\s*₹2.40 L/i.test(await text()), await text());
  await t.shot(page, 'clientbill.png');
  await press('Raise the next bill');
  await inBox('Raise the bill');
  t.check('and is billed', /RA-2/.test(await text()), await text());
  await page.locator('tr', { hasText: 'RA-1' }).getByRole('button', { name: 'Certified' }).click();
  await inBox('Save');
  await page.locator('tr', { hasText: 'RA-1' }).getByRole('button', { name: 'Money received' }).click();
  await inBox('Received');
  t.check('a bill is certified and received', /Received/.test(await page.locator('tr', { hasText: 'RA-1' }).innerText()));
  const own = 'Item,Description,Unit,Qty,Rate,Amount\n1,Providing and laying RCC M25 grade concrete in footings,Cum,10,8100,81000\n9,Site clearing,LS,1,5000,5000\n';
  await page.setInputFiles('#main input[type=file]', { name: 'RA-3.csv', mimeType: 'text/csv', buffer: Buffer.from(own) });
  await page.getByRole('button', { name: 'Record this bill' }).waitFor();
  t.check('an own bill is checked against the BOQ', /2 to check/.test(await text()), await text());
  await page.getByRole('heading', { name: 'RA-3.csv' }).scrollIntoViewIfNeeded();
  await t.shot(page, 'ownbill.png');
  await press('Record this bill');
  await page.fill('dialog [name=bill_number]', 'SHED/3');
  await inBox('Record');
  t.check('and recorded', /SHED\/3/.test(await text()), await text());
  await page.getByRole('link', { name: 'RA-3', exact: true }).click();
  await t.settle(page);
  t.check('and opened', /RA-3 in detail/.test(await text()), await text());
});

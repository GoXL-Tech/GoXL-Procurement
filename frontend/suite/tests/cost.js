/* A BOQ file becomes a project, its items reach the Masters, a rule changes the cost and a
 * revision waits for approval: all through the screens. */
'use strict';
const { suite, seed } = require('./lib');

const BOQ = ['Item,Description,Unit,Qty,Rate,Amount', '1,Providing and laying RCC M25 grade concrete in footings,Cum,100,8000,800000',
  '2,Providing and fixing TMT reinforcement Fe500D,MT,10,90000,900000', '3,Earth work excavation in ordinary soil,Cum,500,300,150000'];
const file = (name, lines) => ({ name, mimeType: 'text/csv', buffer: Buffer.from(lines.join('\n')) });

suite('cost', async (t) => {
  const page = await t.as(seed.admin);
  await page.getByRole('button', { name: 'Not now' }).click({ timeout: 2000 }).catch(() => {});
  const text = () => page.innerText('#main');
  const press = (name) => page.getByRole('button', { name, exact: true }).first().click();
  const inBox = async (name) => { await page.locator('dialog[open]').getByRole('button', { name, exact: true }).click(); await page.waitForSelector('dialog[open]', { state: 'detached' }); await t.settle(page); };
  await t.go(page, '#/boq');
  const code = `BQ${Date.now() % 100000}`;
  await page.setInputFiles('#main input[type=file]', file('Cost shed BOQ.csv', BOQ));
  await page.waitForFunction(() => /^#\/boq\/./.test(location.hash));
  await t.settle(page);
  t.check('the file is read into lines', /RCC M25/.test(await text()) && /₹18.50 L/.test(await text()), await text());
  await t.shot(page, 'boq-check.png');
  await page.getByRole('link', { name: 'Next: margin and project' }).click();
  await t.settle(page);
  await page.fill('[name=code]', code);
  await press('Create the project');
  await page.waitForFunction(() => /^#\/costing/.test(location.hash));
  await t.settle(page);
  t.check('the project has buying limits', /-M001/.test(await text()), await text());
  await t.shot(page, 'limits.png');
  const url = await page.evaluate(() => location.hash);
  await t.go(page, url.replace('tab=limits', 'tab=lines'));
  await t.shot(page, 'costing.png');
  await page.locator('tr', { hasText: 'TMT' }).getByRole('button', { name: 'Edit' }).click();
  await page.fill('dialog [name=margin_percent]', '40');
  await inBox('Save');
  t.check('a line’s own margin lowers what may be paid', /Loss|Below|Estimated|Check/.test(await text()));
  for (const tab of ['staff', 'rates', 'terms']) { await t.go(page, url.replace('tab=limits', `tab=${tab}`)); await t.shot(page, `${tab}.png`); }
  await t.go(page, '#/rules');
  await page.fill('[name=text]', 'Add 5% wastage on concrete');
  await press('Read it');
  await page.waitForSelector('dialog[open]');
  t.check('a sentence is understood', await page.inputValue('dialog [name=amount]') === '5');
  await page.locator('dialog[open]').getByRole('button', { name: 'See its effect' }).click();
  await page.waitForFunction(() => /touches \d+ BOQ lines/.test(document.querySelector('dialog[open]')?.innerText ?? ''));
  await inBox('Save');
  t.check('and agreed', /Add 5% wastage on concrete/.test(await text()) && /Agreed/.test(await text()), await text());
  await t.shot(page, 'rules.png');
  const id = new URLSearchParams(url.split('?')[1]).get('project');
  await t.go(page, `#/revisions?project=${id}`);
  await press('Upload a revised BOQ');
  await page.setInputFiles('dialog input[type=file]', file('rev1.csv', [BOQ[0], BOQ[1].replace('100,8000,800000', '150,8000,1200000'), BOQ[2], BOQ[3]]));
  await inBox('Compare');
  t.check('the revision shows what changed', /100 cum → 150 cum/.test(await text()) && /₹4.00 L/.test(await text()), await text());
  await t.shot(page, 'revisions.png');
  await press('Approve');
  await inBox('Approve');
  t.check('and is approved', /Approved changes\s*\+₹4.00 L/i.test(await text()), await text());
});

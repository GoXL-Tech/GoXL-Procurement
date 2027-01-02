/* Two items asked for on one form, bought through the screens: one approval, one RFQ, one
 * quotation form for each vendor, one award, and an order for each item. */
'use strict';
const { execFileSync } = require('child_process');
const path = require('path');
const { suite, seed, sql } = require('./lib');
const { hands } = require('./hands');

const BACKEND = path.resolve(__dirname, '../../../backend');
const worker = () => execFileSync(`${BACKEND}/.venv/bin/python`, ['-W', 'ignore', '-m', 'app.cli', 'relay'], { cwd: BACKEND, stdio: 'pipe' });
const day = (n) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);

suite('together', async (t) => {
  const [admin, raiser, a, b] = await Promise.all(['admin', 'raiser', 'vendorA', 'vendorB'].map((w) => t.as(seed[w])));
  const { press, fill, send, answer, status, until, id, approve } = hands(t);
  const shot = (p, name) => t.shot(p, `together-${name}.png`);

  await t.go(raiser, '#/requisitions');
  await press(raiser, 'Request several items');
  await fill(raiser, { project_id: seed.project, kind: 'small_store' });
  await raiser.locator('dialog button[type=submit]').click();
  await raiser.waitForSelector('dialog [name=quantity]');
  await fill(raiser, { description: ['Safety helmets', 'Work gloves'], uom: ['nos', 'pair'], estimated_rate_paise: ['250', '60'], quantity: ['40', '100'], required_by: day(20) });
  await shot(raiser, '1-form');
  await send(raiser);
  await press(raiser, 'Send for approval');
  await until(raiser, 'approval');
  const first = await id(raiser);
  t.check('both are shown together', (await raiser.innerText('#main')).includes('Work gloves'));
  const request = sql(`SELECT id FROM approval_requests WHERE subject_id = '${first}'`);
  t.check('one approval worth both', sql(`SELECT amount_paise FROM approval_requests WHERE id = '${request}'`) === String(40 * 25000 + 100 * 6000));
  await t.go(admin, `#/approvals/${request}`);
  t.check('it is approved', await approve(admin) === 'Approved');
  worker();

  await t.go(admin, '#/rfq?tab=queue');
  for (const name of ['Safety helmets', 'Work gloves']) await admin.locator('#main tbody tr', { hasText: name }).locator('input[type=checkbox]').check();
  await press(admin, 'One RFQ for the chosen');
  await fill(admin, { vendor_org_ids: [[seed.vendorAOrg, seed.vendorBOrg]], quotation_deadline: day(5) });
  await shot(admin, '2-rfq');
  await send(admin);
  const rfq = await id(admin);
  await press(admin, 'Send for release');
  await until(admin, 'release');
  await answer(admin, 'Release to vendors', {});
  worker();

  for (const [p, rates] of [[a, ['240', '55']], [b, ['230', '']]]) {
    await t.go(p, `#/rfqs/${rfq}`);
    await press(p, 'Quote all 2 items');
    // The order of the two is the order they were asked in.
    await fill(p, { basic_rate_paise: rates, freight_paise: '1000', delivery_days: '7', validity_days: '30' });
    await shot(p, `3-quote-${p === a ? 'a' : 'b'}`);
    await send(p);
  }
  t.check('only what was priced is quoted', sql(`SELECT count(*) FROM quotations WHERE rfq_id IN (SELECT id FROM rfqs WHERE package_id = (SELECT package_id FROM rfqs WHERE id = '${rfq}'))`) === '3');

  await t.go(admin, `#/comparison/${rfq}`);
  await shot(admin, '4-comparison');
  const bar = await admin.locator('.card', { hasText: 'Items sent out together' }).innerText();
  t.check('the lowest of each is chosen to begin with', /2 of 2 items chosen/.test(bar), bar);
  await press(admin, 'Award the chosen items');
  await fill(admin, { reason: 'Lowest for each' });
  for (const name of ['exception_reason', 'below_min_quotes_reason']) if (await admin.locator(`dialog [name=${name}]`).count()) await fill(admin, { [name]: 'Needed for safety' });
  await send(admin);
  await admin.getByRole('link', { name: 'Open the approval' }).click();
  await t.settle(admin);
  await admin.waitForSelector('.pagehead .badge');
  const award = await id(admin);
  let approver = admin;
  if (!(await admin.locator('#main').getByRole('button', { name: 'Approve', exact: true }).count())) { approver = await t.as(seed.approver); await t.go(approver, `#/approvals/${award}`); }
  t.check('the award is approved', await approve(approver) === 'Approved', await approver.innerText('#main'));
  worker();
  const orders = sql(`SELECT count(*), count(DISTINCT vendor_org_id) FROM purchase_orders WHERE rfq_id IN (SELECT id FROM rfqs WHERE package_id = (SELECT package_id FROM rfqs WHERE id = '${rfq}'))`);
  t.check('an order for each, from its own vendor', orders === '2|2', orders);
});

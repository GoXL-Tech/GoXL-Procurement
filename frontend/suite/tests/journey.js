/* One whole purchase done only through the screens, by the people who would do it:
 * requisition → approval → RFQ → two quotations → award → order → dispatch → receipt →
 * invoice → payment approval → payment. The database is read only to compare. */
'use strict';
const { execFileSync } = require('child_process');
const path = require('path');
const { suite, seed, sql } = require('./lib');
const { hands } = require('./hands');

const BACKEND = path.resolve(__dirname, '../../../backend');
/** What the background worker does every minute in a real set-up. */
const worker = () => execFileSync(`${BACKEND}/.venv/bin/python`, ['-W', 'ignore', '-m', 'app.cli', 'relay'], { cwd: BACKEND, stdio: 'pipe' });
const BILL = `BCA-${Date.now() % 100000}`;
const day = (n) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);

suite('journey', async (t) => {
  const [admin, raiser, officer, a, b, accounts] = await Promise.all(['admin', 'raiser', 'admin', 'vendorA', 'vendorB', 'accounts_finance'].map((w) => t.as(seed[w])));
  const { press, fill, send, answer, status, until, id, approve } = hands(t);
  const shot = (p, name) => t.shot(p, `journey-${name}.png`);

  // 1. the site asks
  await t.go(raiser, '#/requisitions');
  await press(raiser, 'Request a material');
  await fill(raiser, { project_id: seed.project });
  await fill(raiser, { item_id: seed.item, quantity: '100', required_by: day(40), stock_justification: 'More pours this month' });
  await shot(raiser, '1-requisition');
  await send(raiser);
  await press(raiser, 'Send for approval');
  await until(raiser, 'approval');
  const req = await id(raiser);
  t.check('the requisition waits for approval', /approval/i.test(await status(raiser)), await status(raiser));

  // 2. it is approved
  await t.go(admin, '#/approvals?tab=all&status=pending&ladder=requisition');
  await t.go(admin, `#/approvals/${sql(`SELECT id FROM approval_requests WHERE subject_id = '${req}'`)}`);
  await shot(admin, '2-approval');
  t.check('the requisition is approved', await approve(admin) === 'Approved');
  worker();
  await t.go(raiser, '#/requisitions');
  await t.go(raiser, `#/requisitions/${req}`);
  t.check('the person who asked sees it', await status(raiser) === 'Approved', await status(raiser));

  // 3. an RFQ goes to both vendors
  await t.go(officer, '#/rfq?tab=queue');
  await answer(officer, 'Make an RFQ', { vendor_org_ids: [[seed.vendorAOrg, seed.vendorBOrg]], quotation_deadline: day(5) });
  const rfq = await id(officer);
  await press(officer, 'Send for release');
  await until(officer, 'release');
  await answer(officer, 'Release to vendors', {});
  t.check('the RFQ is open', await status(officer) === 'Open', await status(officer));

  // 4. each vendor quotes on their own screen
  for (const [p, rate] of [[a, '401'], [b, '398.50']]) {
    await t.go(p, `#/rfqs/${rfq}`);
    await answer(p, 'Send a quotation', { basic_rate_paise: rate, gst_bp: '18', delivery_days: '7', credit_days: '30', validity_days: '30' });
    t.check('the vendor sees their quotation', (await p.innerText('#main')).includes(`₹${rate}`));
  }
  t.check('a vendor never sees the other’s rate', !(await a.innerText('#main')).includes('398.50'));

  // 5. compared and awarded to the lowest
  await t.go(officer, `#/comparison/${rfq}`);
  await shot(officer, '5-comparison');
  const lowest = officer.locator('#main tbody tr').first();
  t.check('the lowest comes first', /Bharat Cement Agency/.test(await lowest.innerText()), await lowest.innerText());
  t.check('Award is in sight without scrolling the table', await lowest.getByRole('button', { name: 'Award' }).evaluate((b) => b.getBoundingClientRect().right <= b.closest('.scroll').getBoundingClientRect().right));
  await lowest.getByRole('button', { name: 'Award' }).click();
  await fill(officer, { reason: 'Lowest rate' });
  if (await officer.locator('dialog [name=below_min_quotes_reason]').count()) await fill(officer, { below_min_quotes_reason: 'Two vendors serve this site' });
  await send(officer);
  await officer.getByRole('link', { name: 'Open the approval' }).click();
  await t.settle(officer);
  await officer.waitForSelector('.pagehead .badge');
  // Whoever awards may not approve it, so another Super-Admin-like person cannot be the same one.
  const award = await id(officer);
  let approver = officer;
  if (!(await officer.locator('#main').getByRole('button', { name: 'Approve', exact: true }).count())) { approver = await t.as(seed.approver); await t.go(approver, `#/approvals/${award}`); }
  t.check('the award is approved', await approve(approver) === 'Approved', await approver.innerText('#main'));
  worker();

  // 6. the vendor accepts and dispatches
  const po = sql(`SELECT id FROM purchase_orders WHERE rfq_id = '${rfq}'`);
  await t.go(b, '#/myorders');
  await t.go(b, `#/myorders/${po}`);
  await press(b, 'Accept the order');
  await b.waitForSelector('#main button:has-text("Record dispatch")');
  await answer(b, 'Record dispatch', { reference: 'LR-77' });

  // 7. the site receives it
  await t.go(admin, `#/receiving`);
  const row = admin.locator('#main tbody tr', { hasText: sql(`SELECT number FROM purchase_orders WHERE id = '${po}'`) });
  await row.getByRole('button', { name: 'Record a challan' }).click();
  await fill(admin, { challan_no: 'CH-77', qty: '100', store_id: { index: 1 } });
  await send(admin);
  await t.go(admin, `#/receiving/order/${po}`);
  await answer(admin, 'Record GRN', { qty_received: '100', qty_rejected: '0', quality: 'passed' });
  await shot(admin, '7-grn');
  const grn = sql(`SELECT number FROM receiving_grns WHERE po_id = '${po}'`);
  const confirmer = raiser;   // the engineer in charge
  await t.go(confirmer, '#/receiving?tab=confirm');
  await confirmer.locator('#main tbody tr', { hasText: grn }).getByRole('button', { name: 'Confirm' }).click();
  await fill(confirmer, {});
  await send(confirmer);
  worker();

  // 8. the vendor bills, accounts check it, the payment is approved and made
  await t.go(b, '#/myorders');
  await t.go(b, `#/myorders/${po}`);
  await answer(b, 'Send an invoice', { invoice_no: BILL });
  const inv = sql(`SELECT id FROM purchase_invoices WHERE invoice_no = '${BILL}'`);
  await t.go(accounts, `#/orders/invoice/${inv}`);
  // The bill file is attached, then opened again by the company and by the vendor.
  const BILL_PDF = '%PDF-1.4 the bill of ' + BILL;
  const opens = async (p) => {
    const got = p.context().waitForEvent('response', (r) => r.url().includes('/documents/download/'));
    await press(p, 'Open the bill');
    const r = await got;
    const again = await p.request.get(r.url(), { headers: await r.request().allHeaders() });
    return r.status() === 200 && (await again.text()) === BILL_PDF;
  };
  await press(accounts, 'Attach the bill');
  await accounts.setInputFiles('dialog [name=file]', { name: 'bill.pdf', mimeType: 'application/pdf', buffer: Buffer.from(BILL_PDF) });
  await send(accounts);
  t.check('the company opens the bill file', await opens(accounts));
  await t.settle(accounts);
  t.check('the bill can be replaced, not attached twice', await accounts.locator('#main').getByRole('button', { name: 'Replace the bill' }).count() === 1
    && await accounts.locator('#main').getByRole('button', { name: 'Attach the bill' }).count() === 0);
  await t.go(b, '#/myinvoices');
  t.check('the vendor opens its own bill file', await opens(b));
  await t.go(accounts, `#/orders/invoice/${inv}`);
  await press(accounts, 'Verify');
  await until(accounts, 'verified');
  await shot(accounts, '8-invoice');
  await t.go(admin, `#/approvals/${sql(`SELECT payment_request_id FROM purchase_invoices WHERE id = '${inv}'`)}`);
  t.check('the payment is approved', await approve(admin) === 'Approved', await admin.innerText('#main'));
  worker();
  await t.go(accounts, '#/payables');
  await t.go(accounts, `#/orders/invoice/${inv}`);
  await answer(accounts, 'Record the payment', { mode: 'neft', utr: `UTR${BILL}` });
  t.check('the invoice is paid', await status(accounts) === 'Paid', await status(accounts));
  await t.go(b, '#/myinvoices');
  t.check('the vendor sees the payment', new RegExp(`${BILL}[^]*Paid`).test(await b.innerText('#main')));
  const paid = Number(sql(`SELECT total_paise FROM purchase_invoices WHERE id = '${inv}'`));
  t.check('₹398.50 × 100 + 18% GST was paid, to the paisa', paid === 4702300, paid);
});

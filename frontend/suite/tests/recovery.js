/* Super Admin recovery through the screens only: one GoXL officer opens it, another approves,
 * the person waits, gets a code, enters it and is a Super Admin. Every rule stays the back
 * end's; the test moves the clock and knows the code only through its own database. */
'use strict';
const crypto = require('crypto');
const { suite, seed, sql } = require('./lib');

const CODE = '40718253';

suite('recovery', async (t) => {
  const company = `#/platform/${seed.lostOrg}`;
  const main = (page) => page.innerText('#main');
  const button = (page, name) => page.getByRole('button', { name, exact: true });
  const closed = (page) => page.waitForFunction(() => !document.querySelector('dialog'));

  // -- who is offered it
  const plain = await t.as(seed.platform);
  await t.go(plain, company);
  t.check('a platform administrator without the authority is not offered a recovery', !/Super Admin recovery/.test(await main(plain)));
  const nominee = await t.as(seed.nominee);
  t.check('nobody sees the screen without a case', !/Super Admin Recovery/.test(await nominee.textContent('#side')));

  // -- the first officer
  const first = await t.as(seed.officer1);
  await t.go(first, company);
  await button(first, 'Open a recovery').click();
  await first.waitForFunction(() => document.querySelector('dialog [name=nominee_user_id]').options.length > 1);
  await first.selectOption('dialog [name=nominee_user_id]', { label: 'Nisha Verma' });
  await first.selectOption('dialog [name=method]', 'video_call');
  await first.selectOption('dialog [name=document_type]', 'masked_aadhaar');
  await first.fill('dialog [name=document_reference]', '123456789012');
  await first.fill('dialog [name=verified_at]', '2026-12-01T10:30');
  await t.shot(first, 'recovery-1-open.png');
  await first.click('dialog button[type=submit]');
  await first.waitForSelector('dialog .formError:not([hidden])');
  t.check('a full Aadhaar number is refused', /masked/.test(await first.innerText('dialog')), await first.innerText('dialog'));
  await first.fill('dialog [name=document_reference]', '1234');
  await first.click('dialog button[type=submit]');
  await closed(first);
  await t.settle(first);
  t.check('the officer who opened it cannot approve it', /Another officer must approve/.test(await main(first)) && !(await button(first, 'Approve').count()), await main(first));
  await nominee.reload();
  await nominee.waitForSelector('#side a', { state: 'attached' });
  t.check('the person is told nothing before it is approved', !/Super Admin Recovery/.test(await nominee.textContent('#side')));

  // -- the second officer
  const second = await t.as(seed.officer2);
  await t.go(second, company);
  await button(second, 'Approve').click();
  await second.click('dialog button[type=submit]');
  await closed(second);
  await t.settle(second);
  t.check('another officer approves it', /Approved/.test(await main(second)) && !(await button(second, 'Approve').count()), await main(second));

  // -- the company is warned and can stop it
  const admin = await t.as(seed.lostAdmin);
  await t.go(admin, '#/access?tab=recovery');
  const row = await admin.innerText('#main table');
  t.check('a Super Admin sees who, since when, and can stop it', /Nisha Verma/.test(row) && !/\u2014/.test(row) && await button(admin, 'Stop it').count() === 1, row);

  // -- the person, during the wait and after it
  const mine = await t.as(seed.nominee);
  t.check('the person lands on it after signing in', /^#\/recovery/.test(await mine.evaluate(() => location.hash)));
  t.check('and can only wait at first', /You can finish after/.test(await main(mine)) && !(await button(mine, 'Get a code').count()), await main(mine));
  await t.shot(mine, 'recovery-2-wait.png');
  sql("UPDATE super_admin_recovery_cases SET earliest_completion_at = now() - interval '1 second' WHERE status = 'approved'");
  await mine.reload();
  await button(mine, 'Get a code').click();
  await mine.waitForSelector('.toast');
  await t.settle(mine);
  const state = sql("SELECT id || ' ' || (code_hash IS NOT NULL) FROM super_admin_recovery_cases WHERE status = 'approved'").split(' ');
  t.check('a code is made and the page says how long it works', state[1] === 'true' && /works until/.test(await main(mine)), await main(mine));
  await t.shot(mine, 'recovery-3-code.png');
  const hash = crypto.createHmac('sha256', process.env.GOXL_SECRET_KEY).update(`recovery:${state[0]}:${CODE}`).digest('hex');
  sql(`UPDATE super_admin_recovery_cases SET code_hash = decode('${hash}', 'hex') WHERE id = '${state[0]}'`);

  await button(mine, 'Enter the code').click();
  for (const [typed, said] of [['123', /8 digits/], ['11111111', /not right/]]) {
    await mine.fill('dialog [name=code]', typed);
    await mine.click('dialog button[type=submit]');
    await mine.waitForFunction((text) => new RegExp(text).test(document.querySelector('dialog .formError')?.textContent ?? ''), said.source);
    t.check(`${typed} is refused in plain words`, true);
  }
  await mine.fill('dialog [name=code]', CODE);
  await Promise.all([mine.waitForNavigation(), mine.click('dialog button[type=submit]')]);
  await mine.waitForSelector('#side a', { state: 'attached' });
  await t.settle(mine);
  const menu = await mine.textContent('#side');
  t.check('the right code makes them a Super Admin at once', /Users & Access Control/.test(menu) && /Add a person/.test(await main(mine)), await main(mine));
  t.check('and the recovery is gone from the menu', !/Super Admin Recovery/.test(menu));
  await t.shot(mine, 'recovery-4-done.png');
  t.check('the back end recorded it', sql(`SELECT status FROM super_admin_recovery_cases WHERE id = '${state[0]}'`) === 'completed'
    && sql(`SELECT count(*) FROM user_roles r JOIN users u ON u.id = r.user_id WHERE u.email = '${seed.nominee}' AND r.role_code = 'super_admin'`) === '1');
});

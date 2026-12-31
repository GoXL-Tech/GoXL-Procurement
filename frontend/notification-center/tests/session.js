/* The session cookie is shared by every tab. These checks put another person behind the
 * cookie while this page still shows the first one, and then use the page. */
'use strict';
const { suite, seed, sleep, sql } = require('../../material-master/tests/lib');

const { red, blue } = seed;
const rules = (who) => sql(`select row_to_json(r) from notification_rules r where org_id='${who.org}'`);
const sent = (who) => +sql(`select count(*) from notification_deliveries where org_id='${who.org}'`);
const unread = (who) => +sql(`select count(*) from notifications where org_id='${who.org}' and read_at is null`);

suite('Notification Center sessions', async (t) => {
  const { check, open, watch, login, text, seen, shot, url } = t;
  const ready = (p) => p.waitForFunction(() => document.getElementById('kTotal').textContent !== '0'
    && document.getElementById('loading').hidden && !document.getElementById('signedIn').hidden);
  const enter = async (who = red) => {
    const p = await open();
    await login(p, who.email ?? who);
    await ready(p);
    return p;
  };
  /** Somebody signs in from another tab. No event reaches the first tab. */
  const nextDoor = async (p, who) => p.evaluate(async ([identifier, password]) => {
    const post = (path, body) => fetch(`/api/v1/auth/${path}`, { method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Goxl-Csrf': '1' }, body: JSON.stringify(body) });
    await post('logout', {});
    if (identifier) { const r = await post('login', { identifier, password }); if (!r.ok) throw new Error(r.status); }
  }, [who?.email ?? who ?? null, seed.pw]);
  const tab = async (p, name, body) => { await p.click(`#tab${name}`); await p.waitForSelector(`#${body}:visible`); };
  const html = (p) => p.evaluate(() => document.querySelector('main').textContent
    + document.getElementById('bellPop').textContent + [...document.querySelectorAll('input:not([type=checkbox])')].map((i) => i.value).join());
  const said = async (p) => ((await p.locator('#notice').count()) ? text(p, '#notice') : '');
  const toggle = (p) => p.locator('#eventList input').first().click();

  // -- company switching: rules ------------------------------------------------------------
  let p = await enter();
  await tab(p, 'Rules', 'rulesBody');
  await toggle(p);
  await nextDoor(p, blue);
  await p.click('#saveRules');
  await sleep(1200);
  check('save rules after a switch: the other company keeps its rules', rules(blue) === '', rules(blue));
  check('save rules after a switch: the first company is not changed either', rules(red) === '');
  check('save rules after a switch: said so', /not saved/.test(await said(p)) || /Nothing was/.test(await said(p)), await said(p));
  check('and the page now belongs to the new person', await p.isDisabled('#saveRules') && !/RED/.test(await html(p)));
  await shot(p, 'nc-switched.png');

  // -- reminders ------------------------------------------------------------------------------
  for (const [what, button] of [['send all', '#sendAll'], ['send selected', '#sendSelected']]) {
    p = await enter();
    await tab(p, 'Events', 'eventsBody');
    check(`${what}: the first company's reminders are listed`, /RED-1/.test(await text(p, '#upcomingList')));
    await p.click('#selectAll');
    await nextDoor(p, blue);
    await p.click(button);
    await sleep(1200);
    check(`${what} after a switch: nothing sent for either company`, sent(blue) === 0 && sent(red) === 0, [sent(blue), sent(red)]);
    check(`${what} after a switch: old list gone, new one shown`, !/RED/.test(await html(p)) && /BLUE-1/.test(await text(p, '#upcomingList')));
  }

  // -- alerts ----------------------------------------------------------------------------------
  p = await enter();
  await nextDoor(p, blue);
  await p.click('#readAll');
  await sleep(1200);
  check('mark all read after a switch: nobody’s alerts are touched', unread(blue) === 22 && unread(red) === 22, [unread(blue), unread(red)]);
  check('mark all read after a switch: shows the new person', /BLUE alert/.test(await text(p, '#list')) && !/RED/.test(await html(p)));

  p = await enter();
  await nextDoor(p, blue);
  await p.click('#loadMore');
  await sleep(1200);
  check('load more after a switch: two companies are never mixed', !/RED/.test(await html(p)) && /BLUE/.test(await text(p, '#list')), (await html(p)).slice(0, 200));

  p = await enter();
  await nextDoor(p, blue);
  await tab(p, 'Log', 'logBody');
  await sleep(600);
  check('opening another tab of the page after a switch: old company gone', !/RED/.test(await html(p)));

  // -- noticing without a click ---------------------------------------------------------------
  p = await enter();
  await tab(p, 'Log', 'logBody');
  await p.fill('#fReference', 'RED-1');
  await tab(p, 'Events', 'eventsBody');
  const other = watch(await p.context().newPage());
  await other.goto(url);
  await other.click('#signOut');
  await other.waitForSelector('#signinCard:visible');
  await login(other, blue.email);
  await ready(other);
  await p.bringToFront();
  await p.evaluate(() => window.dispatchEvent(new Event('focus')));
  await sleep(1200);
  check('coming back to the old tab: shows the new company', !/RED/.test(await html(p)) && /BLUE-1/.test(await text(p, '#upcomingList')));
  await tab(p, 'Log', 'logBody');
  check('typed filters do not stay for the next person', await p.inputValue('#fReference') === '');

  // -- account switching inside one company ------------------------------------------------------
  p = await enter();
  await tab(p, 'Rules', 'rulesBody');
  await toggle(p);
  await nextDoor(p, red.colleague);
  await p.click('#saveRules');
  await sleep(1200);
  check('same company, other person: not saved in their name', rules(red) === '', rules(red));
  await p.click('#tabInbox');
  check('same company, other person: the first one’s alerts are gone', !/RED alert/.test(await html(p)));

  // -- logout and expiry ----------------------------------------------------------------------
  p = await enter();
  await tab(p, 'Rules', 'rulesBody');
  await toggle(p);
  await nextDoor(p, null);
  await p.click('#saveRules');
  await p.waitForSelector('#signinCard:visible');
  check('signed out next door: sign in again, nothing saved, no old data', rules(red) === '' && !/RED/.test(await html(p)) && !await seen(p, '#signedIn'));
  check('signed out next door: says the session ended', /ended/.test(await said(p)), await said(p));

  p = await enter();
  await tab(p, 'Events', 'eventsBody');
  sql(`update sessions set expires_at = now() - interval '1 minute' where org_id = '${red.org}'`);
  await p.click('#sendAll');
  await p.waitForSelector('#signinCard:visible');
  check('expired session: nothing sent, no old data', sent(red) === 0 && !/RED/.test(await html(p)));
  check('expired session: says so', /ended/.test(await said(p)));
  await shot(p, 'nc-expired.png');
  await login(p, blue.email);
  await ready(p);
  check('signing in as somebody else starts clean', !/RED/.test(await html(p)) && !(await said(p)));
  await p.click('#signOut');
  await p.waitForSelector('#signinCard:visible');
  check('Sign out: no data and no complaint', !/BLUE/.test(await html(p)) && !(await said(p)));

  // -- slow answers ----------------------------------------------------------------------------
  p = await enter();
  await p.route('**/api/v1/notifications?*', async (r) => {
    const answer = await r.fetch(); await sleep(1000); await r.fulfill({ response: answer }).catch(() => {});
  });
  await p.click('#refresh');
  await sleep(200);
  await p.click('#signOut');
  await sleep(1300);
  check('an answer that arrives after signing out is dropped', !/RED/.test(await html(p)));
  await p.unrouteAll();
  await login(p, blue.email);
  await ready(p);
  check('and the next person can use the page', /BLUE alert/.test(await text(p, '#list')) && !await p.isDisabled('#refresh'));

  p = await open();
  await p.route('**/api/v1/notifications?*', async (r) => { await sleep(900); await r.continue().catch(() => {}); });
  await login(p, red.email);
  await p.click('#signOut');
  await p.waitForSelector('#signinCard:visible');
  await p.unrouteAll({ behavior: 'ignoreErrors' });
  check('signing out while the first page loads leaves Sign in usable', !await p.isDisabled('#signinBtn'));
  await login(p, blue.email);
  await ready(p);

  // -- the ordinary way still works ---------------------------------------------------------------
  p = await enter();
  await p.click('#loadMore');
  await p.waitForFunction(() => document.getElementById('kLoaded').textContent === '22');
  await p.locator('#list .btn').first().click();
  await p.waitForFunction(() => document.getElementById('kUnread').textContent === '21');
  await p.click('#readAll');
  await p.waitForFunction(() => document.getElementById('kUnread').textContent === '0');
  check('alerts: more, one read, all read', unread(red) === 0 && unread(blue) === 22);
  await tab(p, 'Events', 'eventsBody');
  await p.click('#sendAll');
  await p.waitForSelector('#resultCard:visible');
  check('send all reaches only this company', sent(red) > 0 && sent(blue) === 0, [sent(red), sent(blue)]);
  await tab(p, 'Log', 'logBody');
  await p.waitForFunction(() => /RED-1/.test(document.getElementById('logList').textContent));
  await tab(p, 'Rules', 'rulesBody');
  await toggle(p);
  await p.evaluate(() => window.dispatchEvent(new Event('focus')));
  await sleep(300);
  check('coming back as the same person keeps unsaved changes', !await p.isDisabled('#saveRules'));
  await p.click('#saveRules');
  await p.waitForSelector('#rulesOk:visible');
  check('rules save for this company only', rules(red) !== '' && rules(blue) === '');
  const odd = p.errs.filter((e) => !/401/.test(e));
  check('no console errors', odd.length === 0, odd);
});

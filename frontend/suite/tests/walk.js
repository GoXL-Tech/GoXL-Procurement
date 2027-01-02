/* Opens every screen, every tab, the first record of every list and every dialog, as each kind
 * of person, and looks for anything broken: an error, a part that could not be shown, an id
 * where a name belongs, "undefined". Writes never reach the back end here. */
'use strict';
const { suite, seed } = require('./lib');

const people = (process.env.WHO ?? 'admin,officer,engineering,accounts_finance,store_manager,ceo,raiser,vendorA,platform').split(',');
const BAD = /undefined|NaN|\[object|could not be shown|Something went wrong|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}/;

suite('walk', async (t) => {
  await Promise.all(people.map(async (who) => {
    const problems = [];
    const seen = { screens: 0, tabs: 0, records: 0, dialogs: 0 };
    const first = await t.as(seed[who]);
    const todo = (await first.locator('#side a').evaluateAll((a) => a.map((x) => x.getAttribute('href'))))
      .filter((x) => !process.env.ONLY || process.env.ONLY.split(',').includes(x.slice(2)));
    const others = await Promise.all(Array.from({ length: Number(process.env.PAGES ?? 2) - 1 }, async () => { const p = t.watch(await first.context().newPage()); await p.goto(t.url); await p.waitForSelector('#side a'); return p; }));
    await Promise.all([first, ...others].map((page) => walker(page, who, todo, problems, seen)));
    t.check(`${who}: ${JSON.stringify(seen)}`, problems.length === 0, [...new Set(problems)]);
    if (problems.length) console.log([...new Set(problems)].map((p) => `   ${p}`).join('\n'));
  }));

  async function walker(page, who, todo, problems, seen) {
    let place = '';
    page.on('response', (r) => { if (r.request().method() === 'GET' && r.status() >= 400 && ![403, 404].includes(r.status())) problems.push(`${place}: ${r.status()} ${r.url()}`); });
    page.on('response', (r) => { if (r.request().method() === 'GET' && r.status() === 404 && !r.url().includes('/api/')) problems.push(`${place}: 404 ${r.url()}`); });
    await page.route('**/api/v1/**', (route) => (route.request().method() === 'GET' ? route.continue()
      : route.fulfill({ status: 409, contentType: 'application/json', body: '{"detail":"stopped by the test"}' })));
    page.on('response', (r) => { if (process.env.DENIED && r.status() === 403) problems.push(`${place}: 403 ${r.url()}`); });
    const look = async () => {
      try { await t.settle(page); } catch { problems.push(`${place}: still loading`); }
      // The invented companies are named org-<id>: that is a name here, not an id shown by mistake.
      const text = (await page.innerText('#main')).replace(/\borg-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}/g, 'the company');
      const bad = text.match(BAD);
      if (bad) problems.push(`${place}: ${text.slice(Math.max(0, bad.index - 60), bad.index + 60).replace(/\s+/g, ' ')}`);
      for (const n of await page.locator('#main .notice[role=alert]').allInnerTexts()) problems.push(`${place}: ${n}`);
      if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) problems.push(`${place}: wider than the window`);
      for (const e of page.errs.filter((x) => /^JS|Refused|Error:/.test(x))) problems.push(`${place}: ${e}`);
      page.errs = [];
    };
    const dialogs = async () => {
      const buttons = page.locator('#main button.btn');
      const names = await buttons.allInnerTexts();
      const once = new Set();
      for (let i = 0; i < names.length; i += 1) {
        if (once.has(names[i]) || /Download|Print|template|Template/.test(names[i])) continue;
        once.add(names[i]);
        const from = place;
        place = `${from} [${names[i]}]`;
        const button = buttons.nth(i);
        if (await button.isDisabled().catch(() => true)) continue;
        // A closed dialog leaves the page a moment later; it must not pass for the next one.
        await page.evaluate(() => document.querySelectorAll('dialog').forEach((d) => d.close()));
        await page.waitForFunction(() => !document.querySelector('dialog'));
        await button.evaluate((b) => b.click());
        await page.waitForFunction(() => document.querySelector('dialog[open]') || !document.querySelector('#main .btn:disabled'));
        const box = page.locator('dialog[open]');
        if (await box.count()) {
          seen.dialogs += 1;
          await page.waitForFunction(() => ![...document.querySelectorAll('dialog select')].some((s) => s.disabled && ![...s.options].some((o) => /Nothing|Choose/.test(o.text))), null, { timeout: 8000 }).catch(() => problems.push(`${place}: a drop-down never filled`));
          const text = await box.last().innerText();
          const bad = text.match(BAD);
          if (bad) problems.push(`${place}: ${text.slice(Math.max(0, bad.index - 50), bad.index + 50).replace(/\s+/g, ' ')}`);
          await page.evaluate(() => document.querySelectorAll('dialog').forEach((d) => d.close()));
        }
        if (page.errs.some((e) => /^JS|Error/.test(e) && !/409/.test(e))) problems.push(`${place}: ${page.errs}`);
        page.errs = [];
        place = from;
      }
    };
    const place_ = async (hash, kind) => {
      place = hash;
      seen[kind] += 1;
      await t.go(page, hash);
      await look();
      await dialogs();
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${who}-${hash.replace(/[^a-z]+/gi, '_').slice(0, 60)}.png`, fullPage: true });
    };
    const hrefs = (css) => page.locator(css).evaluateAll((a) => a.map((x) => x.getAttribute('href')));
    for (let screen = todo.shift(); screen; screen = todo.shift()) {
      await place_(screen, 'screens');
      const inside = new Set();
      const record = async () => { for (const list of await page.locator('#main table').all()) { const a = list.locator('tbody td:first-child a').first(); if (await a.count()) inside.add(await a.getAttribute('href')); } };
      await record();
      for (const tab of (await hrefs('#main .tabs a')).slice(1)) { await place_(tab, 'tabs'); await record(); }
      const deeper = new Set();
      for (const at of inside) {
        await place_(at, 'records');
        for (const tab of (await hrefs('#main .tabs a')).slice(1)) if (!tab.startsWith(`${screen}?`)) deeper.add(tab);
      }
      for (const tab of deeper) await place_(tab, 'tabs');
    }
  }
});

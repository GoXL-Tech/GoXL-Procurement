/* Opens the demo page in a real browser, uses every filter, tab and button of the three
   pages, and fails on any error or refused question.

       node frontend/demo/check.js <file:///…/goxl-demo.html | http://127.0.0.1:5180> [folder for screenshots] */
const { chromium } = require('playwright');
const [, , url, shots] = process.argv;
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const wrong = [], seen = {};
  page.on('pageerror', (e) => wrong.push(e.stack));
  page.on('console', (m) => { if (m.type() === 'error' && !/ERR_|Failed to load/.test(m.text())) wrong.push(m.text()); });
  page.on('response', (r) => { if (r.url().includes('/api/') && r.status() >= 400) wrong.push(r.status() + ' ' + r.url()); });
  await page.route('**/cdnjs.cloudflare.com/**', (r) => r.abort());
  await page.goto(url);
  const text = () => page.evaluate(() => document.getElementById('content').innerText);
  const settled = async (name) => {
    await page.waitForTimeout(40);
    await page.waitForSelector('#content:not([aria-busy])');
    const t = await text();
    if (/not recorded|answered \d|Page error|undefined|NaN|Reading the figures/.test(t)) wrong.push(name + ': ' + t.match(/.*(not recorded|answered \d|Page error|undefined|NaN|Reading the figures).*/)[0]);
    const wide = await page.evaluate(() => { const c = document.getElementById('content'); return c.scrollWidth - c.clientWidth; });
    if (wide > 1) wrong.push(name + ': wider than the window by ' + wide);
    seen[name] = t;
  };
  const shot = async (name) => { if (shots) { await page.waitForTimeout(1100); await page.screenshot({ path: shots + '/' + name + '.png', fullPage: false }); } };
  const open = async (hash) => { await page.evaluate((h) => { location.hash = h; }, hash); await settled(hash); };
  const tab = async (t) => { await page.click('.tabs [data-tab="' + t + '"]'); await settled('tab ' + t); };
  const every = async (id) => {
    const all = await page.$$eval('#' + id + ' option', (o) => o.map((x) => x.value)), was = await page.$eval('#' + id, (e) => e.value);
    for (const v of all) { await page.selectOption('#' + id, v); await settled(id + '=' + v); }
    await page.selectOption('#' + id, was); await settled(id + ' back');
  };

  await open('market'); await shot('1-market-month');
  await every('gH'); await every('gM'); await every('gS');
  await page.fill('#gR', '372'); await page.dispatchEvent('#gR', 'change'); await settled('month in rupees'); await shot('2-market-rupees');
  await tab('year'); await shot('3-market-year');
  await page.fill('#gR', ''); await page.dispatchEvent('#gR', 'change'); await settled('year');
  for (const g of await page.$$eval('#gG option', (o) => o.map((x) => x.value))) {
    await page.selectOption('#gG', g); await settled('group ' + g);
    for (const c of await page.$$eval('[data-code]', (o) => o.map((x) => x.dataset.code))) { await page.click('[data-code="' + c + '"]'); await settled('year ' + c); await tab('month'); seen['month ' + c] = await text(); await tab('year'); }
  }
  await open('history'); await shot('4-past-data');
  await every('fY'); await every('fJ'); await every('fC');
  await page.selectOption('#fC', 'Cement'); await settled('cement'); await page.selectOption('#fY', '2026'); await settled('cement 2026'); await shot('5-past-cement');
  await tab('forecast'); await shot('6-forecast'); await every('fN');
  await tab('import'); await shot('7-import');
  await open('reports'); await shot('8-analytics'); await every('fP');
  await tab('rp'); await shot('9-reports');
  for (const r of await page.$$eval('[data-see]', (o) => o.map((x) => x.dataset.see))) {
    await page.click('[data-see="' + r + '"]'); await page.waitForSelector('#ov.show .modal'); seen['report ' + r] = await page.$eval('#ov', (e) => e.innerText);
    await page.click('#ov [data-close]');
  }
  const got = page.waitForEvent('download'); await page.click('[data-csv="po_register"]'); seen.csv = require('fs').readFileSync(await (await got).path(), 'utf8');
  for (const other of ['dashboard', 'projects', 'vendors']) await open(other);
  await page.setViewportSize({ width: 390, height: 800 });
  for (const p of ['market', 'history', 'reports']) await open(p);
  await browser.close();
  if (shots) require('fs').writeFileSync(shots + '/seen.json', JSON.stringify(seen));
  console.log(Object.keys(seen).length + ' views opened');
  if (wrong.length) { console.error([...new Set(wrong)].join('\n')); process.exit(1); }
  console.log('no errors');
})().catch((e) => { console.error(e); process.exit(1); });

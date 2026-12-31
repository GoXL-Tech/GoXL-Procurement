/* Shared by the phase files: one real back end, one page server and one browser each. */
'use strict';
const { chromium } = require('playwright');
const { spawn, execFileSync } = require('child_process');
const fs = require('fs');
const net = require('net');
const path = require('path');

const BACKEND = path.resolve(__dirname, '../../../backend');
const seed = JSON.parse(fs.readFileSync(process.env.SEED));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sql = (q) =>
  execFileSync('psql', ['-d', process.env.TEST_DB, '-Atc', q]).toString().trim();

/** A port nobody is using, so runs side by side never talk to each other's back end. */
const freePort = () => new Promise((resolve, reject) => {
  const probe = net.createServer().once('error', reject);
  probe.listen(0, '127.0.0.1', () => {
    const { port } = probe.address();
    probe.close(() => resolve(port));
  });
});

async function suite(name, body) {
  const [apiPort, webPort] = [await freePort(), await freePort()];
  const url = `http://127.0.0.1:${webPort}/`;
  const base = `http://127.0.0.1:${apiPort}`;
  let api;
  let passed = 0;
  let failed = 0;
  const check = (what, good, seen = '') => {
    if (good) passed += 1; else failed += 1;
    console.log(good ? 'PASS' : 'FAIL', what, good ? '' : JSON.stringify(seen));
  };
  let web;
  for (const signal of ['SIGTERM', 'SIGINT']) {
    process.once(signal, () => { api?.kill(); web?.kill(); process.exit(1); });
  }
  const up = async () => {
    api = spawn(`${BACKEND}/.venv/bin/uvicorn`, ['app.asgi:app', '--port', String(apiPort)],
      { cwd: BACKEND, stdio: 'ignore' });
    for (let i = 0; i < 150; i += 1) {
      if (api.exitCode !== null) break;       // for example: somebody took the port
      try { await fetch(`${base}/api/v1/auth/session`); return; } catch { await sleep(200); }
    }
    throw new Error('the back end did not start');
  };
  const down = () => new Promise((r) => { api.once('exit', r); api.kill(); });

  await up();
  web = spawn('python3', [path.resolve(__dirname, '../serve.py'),
    '--port', String(webPort), '--api', base], { stdio: 'ignore' });
  await sleep(700);
  const browser = await chromium.launch();
  const pages = [];
  const watch = (page) => {
    page.errs = [];
    page.on('pageerror', (e) => page.errs.push(`JS ${e}`));
    page.on('console', (m) => m.type() === 'error' && page.errs.push(`${m.text()} ${m.location().url}`));
    pages.push(page);
    return page;
  };
  const open = async (options = {}) => {
    const context = await browser.newContext(
      { viewport: { width: 1366, height: 860 }, deviceScaleFactor: 2, ...options });
    context.setDefaultTimeout(6000);
    const page = watch(await context.newPage());
    await page.goto(url);
    return page;
  };
  const login = async (page, who, password = seed.pw) => {
    await page.fill('[name=identifier]', who);
    await page.fill('[name=password]', password);
    await page.click('button[type=submit]');
  };
  /** Nothing on the page is still loading. */
  const settle = async (p) => {
    await sleep(80);
    await p.waitForFunction(() => !document.querySelector('.loading') && ![...document.querySelectorAll('select')].some((s) => s.disabled), null, { timeout: 15000 });
  };
  const t = {
    check, up, down, open, watch, login, url,
    text: (p, s) => p.locator(s).textContent(),
    seen: (p, s) => p.locator(s).isVisible(),
    /** Signed in as this person on a page of their own. */
    as: async (who, options) => {
      const page = await open(options);
      await login(page, who);
      await page.waitForSelector('#side a', { state: 'attached' });
      await settle(page);
      return page;
    },
    settle,
    go: async (page, hash) => {
      await page.evaluate((to) => { location.hash = to; }, hash);
      await sleep(60);
      await settle(page);
    },
    shot: (p, file) => (process.env.SHOTS
      ? p.screenshot({ path: path.join(process.env.SHOTS, file) }) : undefined),
  };
  try {
    await body(t);
    check('no JavaScript exceptions on any page',
      pages.every((p) => !p.errs.some((e) => /^JS|Refused|Content Security/.test(e))),
      pages.flatMap((p) => p.errs));
  } catch (err) {
    failed += 1;
    console.log('STOPPED', err.stack);
    for (const page of pages) {
      console.log('  page:', JSON.stringify((await page.innerText('body').catch(() => '')).slice(0, 400)));
    }
  }
  console.log(`${name}: ${passed} passed, ${failed} failed`);
  await browser.close();
  web.kill();
  await down();
  process.exit(failed ? 1 : 0);
}

module.exports = { suite, seed, sleep, sql };

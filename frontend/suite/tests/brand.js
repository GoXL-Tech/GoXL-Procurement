/* Brand & Theme: a logo and a brand book are read in the browser, the company's look is saved
 * and shown to everybody in it, and nobody else ever sees it. */
'use strict';
const { suite, seed, sql } = require('./lib');

const LOGO = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><script>window.ran=1</script><rect width="120" height="100" fill="#7A1F3D"/><rect x="120" width="80" height="100" fill="#E07B2A"/></svg>');
/** A one-page PDF with these lines of text on it, and a coloured box. */
function pdf(lines, box = '0.1 0.3 0.6') {
  const draw = `${box} rg 0 0 300 300 re f 0 g BT /F1 12 Tf 20 700 Td 16 TL ${lines.map((l) => `(${l}) Tj T*`).join(' ')} ET`;
  const parts = ['<</Type/Catalog/Pages 2 0 R>>', '<</Type/Pages/Kids[3 0 R]/Count 1>>', '<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
    `<</Length ${draw.length}>>stream\n${draw}\nendstream`, '<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>'];
  let out = '%PDF-1.4\n';
  const at = parts.map((p, i) => { const here = out.length; out += `${i + 1} 0 obj${p}endobj\n`; return here; });
  const end = out.length;
  out += `xref\n0 6\n0000000000 65535 f \n${at.map((n) => `${String(n).padStart(10, '0')} 00000 n \n`).join('')}trailer<</Size 6/Root 1 0 R>>\nstartxref\n${end}\n%%EOF`;
  return Buffer.from(out);
}
const look = (page) => page.evaluate(() => {
  const css = getComputedStyle(document.documentElement);
  return { navy: css.getPropertyValue('--navy').trim(), em: css.getPropertyValue('--em').trim(), font: getComputedStyle(document.body).fontFamily,
    name: document.querySelector('.brand b').textContent, logo: document.querySelector('.brand .logo img')?.src.slice(0, 22) ?? null };
});
const file = (name, mimeType, buffer) => ({ name, mimeType, buffer });

suite('brand', async (t) => {
  const page = await t.as(seed.brandAdmin, { acceptDownloads: true });
  const outside = [];
  page.on('request', (r) => { if (!r.url().startsWith(t.url) && !/^(data|blob):/.test(r.url())) outside.push(r.url()); });
  const before = await look(page);
  t.check('a company starts with the original look', before.navy === '#0B2A4A' && before.name === 'GoXL' && before.logo === null, before);
  await t.go(page, '#/brand');
  await t.shot(page, 'brand-1-first.png');

  // -- the logo
  const logoInput = page.locator('[data-drop=logo] input');
  await logoInput.setInputFiles(file('notes.txt', 'text/plain', Buffer.from('hello')));
  await page.getByText('Choose a PNG, JPG, WebP or SVG picture.').waitFor();
  await logoInput.setInputFiles(file('broken.png', 'image/png', Buffer.from('hello')));
  await page.getByText('This picture could not be read.').waitFor();
  t.check('what is not a picture is refused', true);
  await logoInput.setInputFiles(file('logo.svg', 'image/svg+xml', LOGO));
  await page.getByText('Logo read: 2 colours found.').waitFor();
  const swatch = (c) => page.locator(`.swatches button[aria-label^="Use ${c}"]`);
  t.check('its two colours are offered', await swatch('#7A1F3D').count() === 2 && await swatch('#E07B2A').count() === 2, await page.locator('.swatches button').evaluateAll((all) => all.map((b) => b.ariaLabel)));
  t.check('the darker one is for the menu, the other for buttons', await swatch('#7A1F3D').first().getAttribute('aria-pressed') === 'true' && await swatch('#E07B2A').last().getAttribute('aria-pressed') === 'true');
  t.check('a colour white text cannot be read on is made darker, and said so', /slightly darker/.test(await page.innerText('#main')));
  await page.fill('#bName', '<b>Example</b> Builders');
  t.check('the preview shows the name as text', await page.innerText('.brandPrev .s > b') === '<b>Example</b> Builders');
  t.check('nothing changes before Apply', (await look(page)).navy === before.navy && sql('SELECT count(*) FROM organisation_brands') === '0');

  // -- the brand book
  const book = page.locator('[data-drop=book] input');
  await book.setInputFiles(file('book.pdf', 'application/pdf', Buffer.from('not a pdf')));
  await page.getByText('This PDF could not be read.').waitFor({ timeout: 15000 });
  await book.setInputFiles(file('pictures.pdf', 'application/pdf', pdf(['Our story'])));
  await page.getByText('colours were taken from its pages').waitFor({ timeout: 15000 });
  t.check('a book without codes: colours come from its pages', await page.locator('.swatches button').count() >= 2);
  await book.setInputFiles(file('book.pdf', 'application/pdf', pdf(['Main colour #1F4E3D', 'Second colour R: 200 G: 80 B: 30', 'Typeface: Poppins'])));
  await page.getByText('2 colour codes read from the text.').waitFor({ timeout: 15000 });
  t.check('a book with codes: its colours and typeface are taken', await swatch('#1F4E3D').first().getAttribute('aria-pressed') === 'true' && await swatch('#C8501E').last().getAttribute('aria-pressed') === 'true' && await page.inputValue('#bFont') === 'Poppins');
  await t.shot(page, 'brand-2-read.png');

  // -- apply
  await page.fill('#bName', 'Example Builders');
  await page.click('#bApply');
  await page.getByText('Theme applied').waitFor();
  await t.settle(page);
  const mine = await look(page);
  t.check('the app takes the new look', mine.navy === '#1F4E3D' && /Poppins/.test(mine.font) && mine.name === 'Example Builders' && mine.logo === 'data:image/png;base64,', mine);
  t.check('the typeface is really there', await page.evaluate(() => document.fonts.ready.then(() => [...document.fonts].some((f) => /Poppins/.test(f.family) && f.status === 'loaded'))));
  t.check('the picture’s script never ran', await page.evaluate(() => window.ran === undefined));
  await t.shot(page, 'brand-3-applied.png');
  await page.reload();
  await page.waitForSelector('#side a', { state: 'attached' });
  await t.settle(page);
  t.check('it is still there after a reload', JSON.stringify(await look(page)) === JSON.stringify(mine));
  t.check('the form shows what was saved', await page.inputValue('#bName') === 'Example Builders' && await page.inputValue('#bFont') === 'Poppins');
  t.check('nothing is kept in the browser', await page.evaluate(() => localStorage.length + sessionStorage.length) === 0);
  await page.emulateMedia({ media: 'print' });
  t.check('a printed page carries the logo and name', await page.locator('#printHead img').isVisible() && /Example Builders/.test(await page.innerText('#printHead')));
  await page.evaluate(() => { const d = document.createElement('div'); d.className = 'doc'; document.getElementById('main').append(d); });
  t.check('an order document, which says the name itself, gets only the logo', await page.locator('#printHead img').isVisible() && !await page.locator('#printHead b').isVisible());
  await page.evaluate(() => document.querySelector('#main .doc').remove());
  await page.emulateMedia({ media: 'screen' });
  t.check('which the screen does not show', !await page.locator('#printHead').isVisible());

  // -- the pages shown inside this one, and the charts
  await t.go(page, '#/notifications');
  const inner = page.frames().find((f) => /notification-center/.test(f.url()));
  await inner.waitForFunction(() => getComputedStyle(document.documentElement).getPropertyValue('--navy').trim() === '#1F4E3D');
  t.check('the Notification Center takes it too', /Poppins/.test(await inner.evaluate(() => getComputedStyle(document.body).fontFamily)));
  t.check('the charts draw in it', await page.evaluate(async () => (await import('/suite/js/charts.js')).PAL.navy) === '#1F4E3D');
  await t.go(page, '#/home');
  await t.shot(page, 'brand-4-home.png');

  // -- who sees it
  const store = await t.as(seed.brandStore);
  t.check('a colleague sees it', (await look(store)).name === 'Example Builders');
  t.check('but not the screen', !/Brand & Theme/.test(await store.textContent('#side')));
  await t.go(store, '#/brand');
  t.check('nor by its address', /Not available/.test(await store.innerText('#main')));
  const vendor = await t.as(seed.vendorA);
  t.check('a vendor does not', (await look(vendor)).name === 'GoXL' && (await look(vendor)).navy === before.navy);
  await store.click('[aria-label="Sign out"]');
  await store.waitForSelector('.gate');
  const gate = await look(store);
  t.check('the sign-in page has the original look again', gate.navy === before.navy && gate.name === 'GoXL' && await store.locator('#printHead').count() === 0, gate);

  // -- back to the original
  await t.go(page, '#/brand');
  await page.getByRole('button', { name: 'Remove logo' }).click();
  await page.click('#bApply');
  await page.waitForFunction(() => !document.querySelector('#side .logo img'));
  t.check('without a logo, the first letter', await page.textContent('#side .logo') === 'E');
  await t.settle(page);
  await page.click('#bReset');
  await page.locator('dialog').getByRole('button', { name: 'Restore' }).click();
  await page.getByText('The original theme is back.').waitFor();
  await t.settle(page);
  t.check('restoring brings the original back', JSON.stringify(await look(page)) === JSON.stringify(before), await look(page));
  t.check('and both are in the activity log', sql("SELECT string_agg(DISTINCT action, ',' ORDER BY action) FROM audit_events WHERE action LIKE 'branding.%'") === 'branding.applied,branding.restored');

  const phone = await t.as(seed.brandAdmin, { viewport: { width: 390, height: 800 } });
  await t.go(phone, '#/brand');
  t.check('it fits a phone', await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await t.shot(phone, 'brand-5-phone.png');
  t.check('nothing was asked of any outside address', outside.length === 0, outside);
});

/* Brand & Theme: a logo or a brand book in, the application's colours out. Both files are
 * read in this browser. Only the small logo and the choices made here are sent and saved. */
import { ORIGINAL, TYPEFACES, apply, fontOf, hex, logo, lum, mix, nameOf, rgb, shown, typefaces } from '../brand.js';
import { del, get, put } from '../api.js';
import { act, card, changed, h, page, report } from '../ui.js';
import { dropFile } from './site.js';

const MAX_LOGO = 200_000;                          // what the back end takes, in bytes
const MAX_FILE = 50 * 1024 * 1024;
const refuse = (text) => { throw Object.assign(new Error(text), { status: 0 }); };
const some = (n, what) => `${n} ${what}${n === 1 ? '' : 's'}`;

/* ---------- reading colours ---------- */
const sat = (c) => { const v = rgb(c); const top = Math.max(...v); return top ? (top - Math.min(...v)) / top : 0; };
const dist = (a, b) => Math.hypot(...rgb(a).map((v, i) => v - rgb(b)[i]));

function countPixels(canvas, bag) {
  const d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
  for (let i = 0; i < d.length; i += 4) {
    const [r, g, b] = [d[i], d[i + 1], d[i + 2]];
    if (d[i + 3] < 200 || (r > 236 && g > 236 && b > 236)) continue;      // see-through, or white paper
    const key = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4);
    const sum = bag.get(key) ?? bag.set(key, [0, 0, 0, 0]).get(key);
    sum[0] += r; sum[1] += g; sum[2] += b; sum[3] += 1;
  }
}
/** The main colours counted: near ones together, lively ones first. */
function palette(bag) {
  const all = [...bag.values()].map(([r, g, b, n]) => ({ c: hex([r / n, g / n, b / n]), n })).sort((a, b) => b.n - a.n);
  const total = all.reduce((s, x) => s + x.n, 0) || 1;
  const out = [];
  all.forEach((x) => { const near = out.find((o) => dist(o.c, x.c) < 56); if (near) near.n += x.n; else out.push({ ...x }); });
  return out.filter((o) => o.n / total > 0.012).sort((a, b) => b.n * (0.25 + sat(b.c)) - a.n * (0.25 + sat(a.c))).slice(0, 8).map((o) => o.c);
}
/** The darker, stronger colour for the menu; the livelier one for the buttons. */
function choose(list) {
  const strong = list.filter((c) => sat(c) > 0.18 && lum(c) < 0.75);
  const pool = strong.length ? strong : list;
  if (!pool.length) return {};
  const weight = (c) => pool.indexOf(c) + lum(c) * 6;
  const primary = [...pool].sort((a, b) => weight(a) - weight(b))[0];
  const other = (c) => c !== primary && dist(c, primary) > 90;
  return { primary_colour: primary, accent_colour: pool.find(other) ?? list.find((c) => other(c) && sat(c) > 0.25) ?? mix(primary, '#FFFFFF', 0.28) };
}

const asUrl = (file) => new Promise((done, no) => { const r = new FileReader(); r.onload = () => done(r.result); r.onerror = no; r.readAsDataURL(file); });
const picture = (src) => new Promise((done, no) => { const i = new Image(); i.onload = () => done(i); i.onerror = no; i.src = src; });
function drawn(image, max) {
  const [w, t] = [image.naturalWidth || 400, image.naturalHeight || 200];
  const k = Math.min(1, max / Math.max(w, t));
  const canvas = h('canvas', { width: Math.max(1, Math.round(w * k)), height: Math.max(1, Math.round(t * k)) });
  canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas;
}
async function readLogo(file) {
  if (!/^image\/(png|jpeg|webp|svg\+xml)$/.test(file.type)) refuse('Choose a PNG, JPG, WebP or SVG picture.');
  if (file.size > MAX_FILE) refuse('This picture is too large. Choose one under 50 MB.');
  const image = await asUrl(file).then(picture).catch(() => refuse('This picture could not be read.'));
  const bag = new Map();
  countPixels(drawn(image, 320), bag);
  // Every picture becomes a small PNG, so nothing else a file may carry is ever saved.
  for (const side of [320, 240, 160, 96]) {
    const url = drawn(image, side).toDataURL('image/png');
    if ((url.length - 22) * 0.75 <= MAX_LOGO) return { url, colours: palette(bag) };
  }
  return refuse('This picture is too detailed for a logo. Choose a simpler one.');
}

async function readBook(file) {
  if (!/\.pdf$/i.test(file.name)) refuse('Save the brand book as a PDF, then upload it.');
  if (file.size > MAX_FILE) refuse('This PDF is too large. Choose one under 50 MB.');
  const pdf = await import('../../vendor/pdfjs/pdf.min.mjs');
  pdf.GlobalWorkerOptions.workerSrc = new URL('../../vendor/pdfjs/pdf.worker.min.mjs', import.meta.url).href;
  const task = pdf.getDocument({ data: await file.arrayBuffer(), isEvalSupported: false, disableFontFace: true, verbosity: 0 });
  const bag = new Map();
  let text = '';
  try {
    const doc = await task.promise.catch((err) => refuse(err?.name === 'PasswordException' ? 'This PDF has a password. Save it without one, then upload it.' : 'This PDF could not be read.'));
    for (let n = 1; n <= Math.min(doc.numPages, 20); n += 1) {
      const sheet = await doc.getPage(n);
      text += ` ${(await sheet.getTextContent()).items.map((i) => i.str).join(' ')}`;
      if (n > 8) continue;
      const viewport = sheet.getViewport({ scale: 0.35 });
      const canvas = h('canvas', { width: Math.ceil(viewport.width), height: Math.ceil(viewport.height) });
      await sheet.render({ canvasContext: canvas.getContext('2d'), viewport, background: '#fff' }).promise;
      countPixels(canvas, bag);
    }
  } finally { task.destroy(); }
  return { ...stated(text), pictured: palette(bag) };
}
/** The colour codes and the typeface a brand book names in its text. */
function stated(text) {
  const codes = new Set();
  const add = (c) => { if (lum(c) < 0.82) codes.add(c.toUpperCase()); };
  (text.match(/#\s?[0-9a-f]{6}\b/gi) ?? []).forEach((m) => add(m.replace(/\s/g, '')));
  for (const m of text.matchAll(/\bR\s*[:=]?\s*(\d{1,3})\W{1,4}G\s*[:=]?\s*(\d{1,3})\W{1,4}B\s*[:=]?\s*(\d{1,3})\b|\bRGB\s*[:=(]?\s*(\d{1,3})[\s,/|.]+(\d{1,3})[\s,/|.]+(\d{1,3})\b/gi)) {
    const v = m.slice(1).filter((x) => x !== undefined).map(Number);
    if (v.every((n) => n < 256)) add(hex(v));
  }
  const low = text.toLowerCase();
  const named = TYPEFACES.filter((f) => f !== 'Inter').map((f) => [f, low.search(new RegExp(`\\b${f.toLowerCase().replace(' 3', '')}\\b`))]).filter(([, at]) => at >= 0).sort((a, b) => a[1] - b[1])[0];
  const inter = /\binter\b(?=[^.]{0,40}(font|type))|(font|typeface)[^.]{0,40}\binter\b/.test(low);
  return { codes: [...codes].slice(0, 8), typeface: named?.[0] ?? (inter ? 'Inter' : null) };
}

/* ---------- the screen ---------- */
export async function brand() {
  const saved = (await get('branding')).brand ?? ORIGINAL;
  const draft = Object.fromEntries(Object.keys(ORIGINAL).map((k) => [k, saved[k]]));
  const found = { colours: [], book: [], logo: null };
  const notes = h('div', { role: 'status' });
  const choices = h('div');
  const look = h('div');
  typefaces();                                     // the preview may show any of them

  const swatches = (key, name) => h('div.swatches', { role: 'group', 'aria-label': name },
    [...new Set([...found.colours, draft[key]])].map((c) => h('button', { type: 'button', style: `background:${c}`, 'aria-label': `Use ${c}: ${name}`, 'aria-pressed': String(c === draft[key]), onclick: () => { draft[key] = c; draw(); } })),
    h('label', null, 'Other', h('input', { type: 'color', value: draft[key].toLowerCase(), onchange: (e) => { draft[key] = e.target.value.toUpperCase(); draw(); } })));

  function preview() {
    const { primary, accent } = shown(draft);
    const mark = logo(draft);
    if (!draft.logo) Object.assign(mark.style, { background: accent, color: '#fff' });
    look.replaceChildren(h('div.brandPrev', { style: `font-family:${fontOf(draft.typeface)},sans-serif` },
      h('div.s', { style: `background:${primary}` }, mark, h('b', null, nameOf(draft)), h('span.on', { style: `box-shadow:inset 3px 0 0 ${accent}` }, 'Start here'), h('span', null, 'Cost and margin'), h('span', null, 'Our rules')),
      h('div.w', null, h('b.t', { style: `color:${primary}` }, 'Cost and margin control'),
        h('div.k', { style: `border-left-color:${primary}` }, 'Contract value', h('b', { style: `color:${primary}` }, '₹32.35 Cr')),
        h('span.go', { style: `background:${accent}` }, 'Create project'))));
  }
  function draw() {
    const { primary, accent } = shown(draft);
    const lines = [...found.book, found.logo].filter(Boolean);
    notes.replaceChildren(...(lines.length ? [h('div.notice.info', null, lines.map((l) => h('div', null, l)))] : []));
    choices.replaceChildren(
      h('label.field', null, h('span', null, 'Name shown in the menu'), h('input', { id: 'bName', value: draft.display_name ?? '', maxLength: 40, placeholder: nameOf(null), oninput: (e) => { draft.display_name = e.target.value.trim() || null; preview(); } })),
      h('p.brandLb', null, 'Main colour (menu and headings)'), swatches('primary_colour', 'main colour'),
      h('p.brandLb', null, 'Action colour (buttons and highlights)'), swatches('accent_colour', 'action colour'),
      h('label.field.sub', null, h('span', null, 'Typeface'), h('select', { id: 'bFont', onchange: (e) => { draft.typeface = e.target.value; preview(); } }, TYPEFACES.map((f) => h('option', { selected: f === draft.typeface }, f)))),
      ...(primary !== draft.primary_colour || accent !== draft.accent_colour ? [h('p.muted.sub', null, 'A colour was made slightly darker so that white text on it stays readable.')] : []));
    noLogo.hidden = !draft.logo;
    preview();
  }

  const save = h('button.btn.em.big', { id: 'bApply', type: 'button', onclick: async () => {
    save.disabled = true;
    try { apply((await put('branding', draft)).brand); changed('Theme applied for everybody in your company.'); } catch (err) { report(err); }
    save.disabled = false;
  } }, 'Apply to the app');
  const reset = act('Restore original theme', { ask: 'The original colours and name come back for everybody in your company. The saved logo is removed.', submit: 'Restore',
    run: async () => { await del('branding'); apply(null); }, done: 'The original theme is back.' });
  const noLogo = h('button.btn.big.ghost', { type: 'button', onclick: () => { draft.logo = null; found.logo = null; draw(); } }, 'Remove logo');
  reset.id = 'bReset'; reset.classList.add('big');
  draw();

  const takeLogo = async (file) => {
    const r = await readLogo(file);
    draft.logo = r.url;
    // What the brand book says counts for more than what the logo's picture shows.
    if (found.book.length) found.colours = [...new Set([...found.colours, ...r.colours])].slice(0, 10);
    else { found.colours = r.colours; Object.assign(draft, choose(r.colours)); }
    found.logo = `Logo read: ${some(r.colours.length, 'colour')} found.${found.book.length ? ' The brand book’s colours are kept.' : ''}`;
    draw();
  };
  const takeBook = async (file) => {
    const r = await readBook(file);
    found.colours = r.codes.length ? r.codes : r.pictured;
    Object.assign(draft, choose(found.colours));
    if (r.typeface) draft.typeface = r.typeface;
    found.book = [r.codes.length ? `Brand book: ${some(r.codes.length, 'colour code')} read from the text.`
      : r.pictured.length ? 'Brand book: no colour codes in the text, so colours were taken from its pages. Please check them.' : 'Brand book: no colours were found. Choose them below.',
    r.typeface ? `Typeface named: ${r.typeface}.` : 'No typeface we have was named, so choose one below.', !draft.logo && 'Upload the logo file separately for a clean logo.'].filter(Boolean);
    draw();
  };
  return page('Brand & Theme', 'Upload your logo or brand book. Check the colours, then apply them to the whole app.', null,
    h('div.grid2', null,
      h('div', { 'data-drop': 'logo' }, dropFile('logoUp', 'Upload your logo', 'PNG, JPG or SVG. Shown in the menu and on printed pages.', 'image/png,image/jpeg,image/svg+xml,image/webp', takeLogo)),
      h('div', { 'data-drop': 'book' }, dropFile('bookUp', 'Upload your brand book', 'PDF. Colour codes and the typeface named in it are picked up.', '.pdf,application/pdf', takeBook))),
    notes, h('div.grid2', null, card('Check and adjust', choices), card('Preview', look)),
    h('div.acts', null, save, reset, noLogo), h('p.muted.sub', null, 'The sign-in page keeps the GoXL look, because nobody’s company is known before they sign in.'));
}

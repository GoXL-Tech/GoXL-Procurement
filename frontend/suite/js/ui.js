/* The parts every screen is made of. Text from the back end is only ever put on the page
 * with textContent (through `h`), never as HTML. */
import { get } from './api.js';
import { chart } from './charts.js';
import { icon } from './icons.js';
import { forget, names as namesIn } from './lookups.js';
import { view } from './me.js';
import {
  NOTHING, STATE, fromBp, fromPaise, human, isId, label, number, short, toBp, toPaise, toQty, tone, value,
} from './format.js';

/** h('div.card', { onclick }, child, 'text', [more]) */
export function h(spec, props, ...children) {
  const [tag, ...classes] = spec.split('.');
  const node = document.createElement(tag || 'div');
  if (classes.length) node.className = classes.join(' ');
  for (const [k, v] of Object.entries(props ?? {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (k in node && k !== 'list' && k !== 'form') node[k] = v;
    else node.setAttribute(k, v === true ? '' : v);
  }
  node.append(...children.flat(3).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export const muted = (text) => h('p.muted', null, text);
export const badge = (v, text) => h(`span.badge.${tone(v)}`, null, text ?? human(v));

export function toast(text, bad = false) {
  const node = h(`div.toast${bad ? '.bad' : ''}`, null, text);
  const all = document.getElementById('toasts');
  all.append(node);
  while (all.children.length > 2) all.firstChild.remove();        // never more than two at once
  setTimeout(() => node.remove(), bad ? 9000 : 5000);
}

/* ---------- loading ---------- */

/** Fill `node` with what `read` resolves to. One part failing leaves the others alone. */
export function load(node, read) {
  const run = {};
  node.run = run;
  node.replaceChildren(h('p.muted.loading', null, 'Loading…'));
  const draw = (...what) => { if (node.run === run) node.replaceChildren(...what.flat(3).filter(Boolean)); };
  Promise.resolve().then(read).then((what) => draw(what), (err) => {
    if (err.status === undefined) console.error(err);
    const text = err.status === undefined ? 'This part could not be shown.' : err.message;
    draw(h('div.notice', { role: 'alert' }, text, ' ',
      [0, 500, 503].includes(err.status) && h('button.link', { type: 'button', onclick: () => load(node, read) }, 'Try again')));
  });
  return node;
}
export const loaded = (read, spec = 'div') => load(h(spec), read);

/** What a person may not read is left out rather than breaking the part around it. */
export const maybe = (path, params) => get(path, params).catch((err) => {
  if ([403, 404].includes(err.status)) return null;
  throw err;
});

/* ---------- pages ---------- */

export function page(title, sub, actions, ...body) {
  return [
    h('div.pagehead', null, h('div', null, h('h1', null, title), sub && h('p', null, sub)),
      h('div.acts', null, actions)),
    ...body.flat(3).filter((c) => c !== null && c !== undefined && c !== false),
  ];
}
export const card = (title, body, actions, note) => h('section.card', null,
  title && h('div.hd', null, h('h2', null, title), note && h('small', null, note), h('div.r', null, actions)), h('div.bd', null, body));

/** Tabs that live in the address, so Back and a reload keep the place: [id, text, draw, how many (or a promise of it)]. */
export function tabs(route, list) {
  const shown = list.filter(Boolean);
  const open = shown.find(([id]) => id === route.params.get('tab')) ?? shown[0];
  return [
    h('div.tabs', { role: 'tablist' }, shown.map(([id, text, , count]) => h(`a${id === open[0] ? '.on' : ''}`, {
      role: 'tab', 'aria-selected': String(id === open[0]), href: route.link({ tab: id }),
    }, text, counted(count)))),
    loaded(open[2]),
  ];
}

/** The small number beside a tab's name; it comes when it is known. */
function counted(count) {
  if (count === undefined) return null;
  const node = h('small', { hidden: true });
  Promise.resolve(count).then((n) => { if (n !== null) { node.textContent = number(n); node.hidden = false; } }, () => {});
  return node;
}

const ICONS = [[/late|overdue|mismatch|failed|risk|delay|exposure|low|finished|reject|blacklist|cancel/i, 'alert'], [/sav|verified|accepted|approved vendor|on time/i, 'shield'],
  [/pending|wait|due|open since|oldest|days|elapsed|expir/i, 'clock'], [/approv|decision|award|passed|completed/i, 'check'], [/vendor|people|user|member|team|depart/i, 'users'],
  [/rfq|sent|invited/i, 'send'], [/invoice|bill|order|po|grn/i, 'receipt'], [/deliver|receiv|dispatch|challan/i, 'truck'], [/quot|compar|rank|score/i, 'scale'], [/negotiat|round|auction|bid/i, 'swap'],
  [/paid|pay|budget|capex|value|amount|balance|gst|credit|committed|spend|rate|price|money/i, 'wallet'], [/material|stock|store|asset|item|quantity|lot/i, 'box'], [/forecast|month|year|trend/i, 'trend'], [/project/i, 'folder']];
const iconFor = (name) => (ICONS.find(([test]) => test.test(name)) ?? [0, 'bar'])[1];
/** Green for good news, red or amber only when there is something to look at. */
const toneFor = (name, text) => {
  const none = /^(—|0|₹0|0%|No)$/.test(text);
  if (/overdue|\blate\b|mismatch|failed|over 60|out of stock|finished|blacklist|reject|high.risk/i.test(name)) return none ? 'em' : 'red';
  if (/pending|wait|awaiting|due|to verify|clarification|on hold|\blow\b|expir/i.test(name)) return none ? '' : 'amb';
  return /sav|paid|approved|committed|on time|verified|received|completed|ready/i.test(name) ? 'em' : '';
};

/** One figure. more: { note, icon, tone, href, up: the note is good news } */
export const kpi = (name, text, more = {}) => h(`${more.href ? 'a' : 'div'}.kpi${(more.tone ?? toneFor(name, text)) ? `.${more.tone ?? toneFor(name, text)}` : ''}`,
  { href: more.href }, h('span.lb', null, icon(more.icon ?? iconFor(name)), name), h('b', null, text), more.note && h(`small${more.up ? '.up' : ''}`, null, more.note));

/** Boxes of figures: { key: value } from the back end, or [label, text, more] rows. */
export function boxes(figures, only) {
  const rows = Array.isArray(figures) ? figures
    : (only ?? Object.keys(figures)).filter((k) => typeof figures[k] !== 'object' || figures[k] === null)
      .map((k) => [label(k), /_paise$/.test(k) ? short(figures[k]) : value(k, figures[k])]);
  return h(`div.kpis${rows.length < 3 ? '.few' : ''}`, null, rows.map(([name, text, more]) => kpi(name, text, more)));
}

/** One bar per point of { name, value, text }; months and years stand up, names lie down. */
export function bars(points, { money, kind, name } = {}) {
  if (!points.some((p) => p.value)) return h('p.empty', null, 'Nothing to draw yet.');
  const rupees = money ?? points.some((p) => String(p.text).includes('₹'));
  const upright = points.every((p) => /^([A-Z][a-z]{2}( \d{2,4})?|\d{4})$/.test(p.name));
  return chart({ kind: kind ?? (upright ? 'bar' : 'across'), money: rupees, labels: points.map((p) => p.name),
    sets: [{ name: name ?? '', values: points.map((p) => p.value) }], format: !rupees && points.some((p) => /%$/.test(p.text)) ? (v) => `${number(v)}%` : undefined });
}

function show(key, v, names) {
  const text = value(key, v, names);
  return text !== NOTHING && STATE.test(key) && typeof v === 'string' && !isId(v) ? badge(v, text) : text;
}

const cell = (col, row, names) => {
  if (typeof col[1] === 'function') return col[1](row, names);
  return show(col[0], row[col[0]], names);
};
const heading = (col) => (typeof col[1] === 'function' ? col[0] : col[1] ?? label(col[0]));
const right = (c) => c[2] === 'num' || RIGHT.test(c[0]);
const RIGHT = /(_paise|_bp|_pct|qty|quantity|count|days|rank|score)$/;

/** Columns are 'field', ['field', 'Heading'] or ['Heading', (row, names) => content].
 * A third entry 'num' puts it on the right. options: open(row) -> address, acts(row) -> buttons, on(row): the chosen one, empty, names. */
export async function table(rows, columns, options = {}) {
  if (!rows.length) return h('p.empty', null, options.empty ?? 'Nothing here yet.');
  const cols = columns.filter(Boolean).map((c) => (Array.isArray(c) ? c : [c]));
  const names = options.names ?? await namesIn(rows);
  const acts = options.acts && rows.map((r) => [options.acts(r)].flat(4).filter(Boolean));
  const wide = acts?.some((a) => a.length);
  return h('div.scroll', null, h('table', null,
    h('thead', null, h('tr', null, cols.map((c) => h(`th${right(c) ? '.num' : ''}`, { scope: 'col' }, heading(c))),
      wide && h('th', { scope: 'col' }, h('span.sr', null, 'Actions')))),
    h('tbody', null, rows.map((row, i) => h(`tr${options.on?.(row) ? '.on' : ''}`, null,
      cols.map((c, n) => {
        const inside = cell(c, row, names);
        const to = n === 0 && options.open?.(row);
        return h(`td${right(c) ? '.num' : ''}`, { 'data-label': heading(c) },
          to ? h('a', { href: to }, inside) : inside);
      }),
      wide && h('td.acts', null, acts[i]))))));
}

const HIDE = /^(id|org_id|company_org_id|created_by|updated_by|updated_at|policy_id|subject_id|rule|steps|history)$/;

/** Every field of an object, nested tables included; ids only where they have a name. */
export async function details(data, { only, skip = [], names } = {}) {
  names ??= await namesIn(data);
  const keys = (only ?? Object.keys(data)).filter((k) => k in data && (only || !HIDE.test(k)) && !skip.includes(k));
  const plain = keys.filter((k) => data[k] === null || typeof data[k] !== 'object'
    || (Array.isArray(data[k]) && data[k].every((x) => typeof x !== 'object')));
  const nested = keys.filter((k) => !plain.includes(k) && data[k]);
  const shown = plain.filter((k) => !(isId(data[k]) && !names.has(data[k]))
    && !(Array.isArray(data[k]) && data[k].some(isId) && !data[k].some((x) => names.has(x))));
  return [
    shown.length > 0 && h('dl.facts', null, shown.map((k) => h('div', null, h('dt', null, label(k)), h('dd', null, show(k, data[k], names))))),
    ...await Promise.all(nested.map(async (k) => {
      const v = data[k];
      const inner = Array.isArray(v) ? await anyTable(v, names) : await details(v, { names });
      return h('div.sub', null, h('h3', null, label(k)), inner);
    })),
  ];
}

/** A table of whatever fields the rows have. */
export async function anyTable(rows, names, options = {}) {
  if (!rows.length) return h('p.empty', null, 'None.');
  names ??= await namesIn(rows);
  const keys = [...new Set(rows.flatMap((r) => Object.keys(r)))].filter((k) => !HIDE.test(k)
    && rows.some((r) => r[k] !== null && (!isId(r[k]) || names.has(r[k])))
    && !rows.some((r) => r[k] && typeof r[k] === 'object' && !(Array.isArray(r[k]) && r[k].every((x) => typeof x !== 'object'))));
  return table(rows, keys, { names, ...options });
}

/** What the back end says it cannot give, in its own words. */
export function absent(list) {
  if (!list?.length) return null;
  return h('details.absent', null, h('summary', null, `Not shown here (${list.length})`),
    h('ul', null, list.map((a) => h('li', null, typeof a === 'string' ? human(a)
      : [h('b', null, `${human(a.id)}: `), String(a.reason).replace(/[`*]/g, '')]))));
}

/* ---------- filters ---------- */

/** Drop-downs and a search box that write to the address. [name, label, choices|'text'|'date', usual choice in place of All] */
export function filters(route, list) {
  return h('form.filters', { onsubmit: (e) => e.preventDefault() }, list.filter(Boolean).map(([name, text, kind, usual]) => {
    const change = (e) => {
      if (/^project(_id)?$/.test(name)) view.project = e.target.value || null;
      location.hash = route.link({ [name]: e.target.value }).slice(1);
    };
    const now = route.params.get(name) ?? '';
    let input;
    if (typeof kind === 'string') input = h('input', { type: kind === 'date' ? 'date' : 'search', value: now, onchange: change });
    else {
      input = h('select', { onchange: change }, !usual && h('option', { value: '' }, 'All'));
      Promise.resolve(typeof kind === 'function' ? kind() : kind).then((found) => {
        input.append(...found.map((c) => (Array.isArray(c) ? new Option(c[1], c[0]) : new Option(human(c), c))));
        input.value = now || usual || '';
      });
    }
    return h('label', null, text, input);
  }));
}

/* ---------- changing something ---------- */

let refresh = () => {};
export const onChanged = (fn) => { refresh = fn; };

/** After a change every list is read again: another screen's figures may have moved. */
export function changed(text) {
  forget();
  if (text) toast(text);
  refresh();
}

/** A button. With `fields` or `ask` it opens a dialog first; `run(values)` then makes the
 * change. A refusal is shown where the person is, with what they typed still there. */
export function act(text, { run, fields, ask, done, primary, danger, title, after, submit } = {}) {
  const button = h(`button.btn${primary ? '.primary' : ''}${danger ? '.danger' : ''}`, { type: 'button' }, /^(Add|New|Create|Raise|Register|Request) /.test(text) && icon('plus'), text);
  button.addEventListener('click', async () => {
    if (fields || ask) {
      dialog({ title: title ?? text, ask, fields: fields ?? [], run, done, danger, after, submit: submit ?? text });
      return;
    }
    button.disabled = true;
    try {
      const reply = await run({});
      if (after) after(reply); else changed(done ?? 'Done.');
    } catch (err) {
      report(err);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}
export const report = (err) => {
  if (err.status === undefined) console.error(err);
  toast(err.status === undefined ? 'Something went wrong on this page.' : err.message, true);
};
export const go = (hash) => { forget(); if (location.hash === hash) refresh(); else location.hash = hash; };

/** Where something stands: [name, 'done' | 'now' | 'todo', a note under it]. */
export const track = (list) => h('ol.steps', null, list.filter(Boolean).map(([name, at, note], i) => h(`li${at === 'done' ? '.done' : at === 'now' ? '.on' : ''}`, { 'aria-current': at === 'now' ? 'step' : undefined }, h('span', null, at === 'done' ? '✓' : String(i + 1)), h('div', null, name, note && h('small', null, note)))));

/** One input. Returns { node, read(), name }. read() throws an Error with `.field`. */
function field(f) {
  const id = `f${Math.random().toString(36).slice(2)}`;
  const start = f.value ?? '';
  const say = h('small.bad', { id: `${id}e` });
  let input;
  let read;
  const base = { id, name: f.name, required: Boolean(f.required), 'aria-describedby': `${id}e` };
  if (f.type === 'select' || f.type === 'many') {
    input = h('select', { ...base, multiple: f.type === 'many', size: f.type === 'many' ? 6 : undefined, disabled: true },
      h('option', { value: '' }, 'Loading…'));
    input.fill = async (all) => {
      const found = await (typeof f.options === 'function' ? f.options(all) : f.options); // never at once: what depends on it must be listening first
      const rows = found.map((c) => (Array.isArray(c) ? new Option(c[1], c[0]) : new Option(human(c), c)));
      const chosen = f.type === 'many' ? new Set([...(f.start ? f.start(rows.map((o) => o.value)) : start)].map(String)) : null;
      input.replaceChildren(...(f.type === 'many' ? [] : [new Option(found.length ? (f.required ? 'Choose…' : 'None') : 'Nothing to choose from', '')]), ...rows);
      if (chosen) for (const o of input.options) o.selected = chosen.has(o.value);
      else input.value = rows.some((o) => o.value === String(start)) ? String(start) : '';
      input.disabled = false;
      input.dispatchEvent(new Event('filled'));
    };
    read = () => (f.type === 'many' ? [...input.selectedOptions].map((o) => o.value) : input.value || null);
    if (f.fills) input.addEventListener('change', async () => fillBeside(input, await f.fills(input.value)));
  } else if (f.type === 'lines') {
    return lines(f);
  } else if (f.type === 'note') {
    const node = h('p.muted.wide', { 'aria-live': 'polite' });
    return { name: f.name, node, note: node, read: () => undefined };
  } else {
    const kind = { date: 'date', datetime: 'datetime-local', file: 'file', check: 'checkbox', password: 'password', number: 'number', email: 'email' }[f.type] ?? 'text';
    input = f.type === 'area' ? h('textarea', { ...base, rows: f.rows ?? 3 }) : h('input', { ...base, type: kind, multiple: Boolean(f.multiple), accept: f.accept });
    if (['money', 'pct', 'qty'].includes(f.type)) input.inputMode = 'decimal';
    if (f.autocomplete) input.autocomplete = f.autocomplete;
    if (f.suggest) suggest(input, f.suggest);
    if (f.type === 'check') input.checked = Boolean(f.value);
    else if (kind !== 'file') input.value = f.type === 'money' ? fromPaise(f.value) : f.type === 'pct' ? fromBp(f.value) : String(start);
    read = () => {
      if (f.type === 'check') return input.checked;
      if (kind === 'file') return f.multiple ? [...input.files] : input.files[0] ?? null;
      const text = input.value.trim();
      if (!text) return null;
      if (f.type === 'money') return toPaise(text);
      if (f.type === 'pct') return toBp(text);
      if (f.type === 'qty') return toQty(text);
      if (f.type === 'number') return Number(text);
      if (f.type === 'list') return text.split(',').map((x) => x.trim()).filter(Boolean);
      return kind === 'password' ? input.value : text;
    };
  }
  const node = h(`label.field${f.type === 'check' ? '.check' : ''}${f.wide || f.type === 'area' || f.type === 'many' ? '.wide' : ''}`, { htmlFor: id },
    h('span', null, f.label ?? label(f.name), f.required && h('em', null, ' *')), input, f.help && h('small', null, f.help), say);
  const wrong = (text) => { say.textContent = text ?? ''; input.setAttribute('aria-invalid', String(Boolean(text))); };
  return {
    name: f.name, node, input, wrong,
    read: () => {
      wrong();
      let v;
      try { v = read(); } catch (err) { wrong(err.message); throw Object.assign(err, { typed: true }); }
      if (f.required && (v === null || (Array.isArray(v) && !v.length))) {
        wrong('This is needed.');
        throw Object.assign(new Error('Some fields are still empty.'), { typed: true });
      }
      return v;
    },
  };
}

/** Put values into the other fields of the same form, or of the same line of it. */
function fillBeside(input, values) {
  const near = input.closest('.line, form');
  for (const [name, v] of Object.entries(values ?? {})) { const other = near.querySelector(`[name="${name}"]`); if (other && v !== null && v !== undefined) other.value = v; }
}
/** Offer earlier entries while typing: `read` gives [text, what it fills in beside it]. Any other text may be typed too. */
function suggest(input, read) {
  const list = h('datalist', { id: `${input.id}l` });
  input.setAttribute('list', list.id);
  let known = new Map();
  Promise.resolve(read()).then((rows) => { known = new Map(rows); list.replaceChildren(...rows.map(([text]) => h('option', { value: text }))); input.after(list); }).catch(console.error);
  input.addEventListener('change', () => fillBeside(input, known.get(input.value)));
}

/** Repeated rows of fields, such as the lines of an order. */
function lines(f) {
  const rows = [];
  const body = h('div');
  const add = (given = {}) => {
    const cells = f.fields.map((c) => field({ ...c, value: given[c.name] ?? c.value }));
    const row = { cells, given };
    row.node = h('div.line', null, f.head && h('strong.lineHead', null, f.head(given)), cells.map((c) => c.node),
      !f.fixed && h('button.link', { type: 'button', onclick: () => { rows.splice(rows.indexOf(row), 1); row.node.remove(); } }, 'Remove'));
    rows.push(row);
    body.append(row.node);
    // A drop-down that depends on another one of the same line is read again when that changes.
    f.fields.forEach((c, i) => {
      if (!cells[i].input?.fill) return;
      const parent = c.depends && cells[f.fields.findIndex((x) => x.name === c.depends)].input;
      const fill = () => cells[i].input.fill(parent ? { [c.depends]: parent.value || null } : {}).catch(console.error);
      if (!parent) { fill(); return; }
      parent.addEventListener('change', fill);
      parent.addEventListener('filled', fill);
    });
  };
  (f.value?.length ? f.value : f.start === 0 ? [] : [{}]).forEach(add);
  return {
    name: f.name,
    node: h('fieldset.wide', null, h('legend', null, f.label ?? label(f.name)), f.help && h('small', null, f.help), body,
      !f.fixed && h('button.link', { type: 'button', onclick: () => add() }, `+ ${f.more ?? 'Add a line'}`)),
    wrong: () => {},
    read: () => {
      if (f.required && !rows.length) throw Object.assign(new Error(`${f.label ?? label(f.name)}: add at least one.`), { typed: true });
      return rows.map((r) => ({ ...(f.keep ? Object.fromEntries(f.keep.map((k) => [k, r.given[k]])) : {}),
        ...Object.fromEntries(r.cells.map((c) => [c.name, c.read()])) }));
    },
  };
}

/** A form on the page itself. `depends: 'project_id'` re-reads a drop-down when that changes. */
export function form({ fields, run, submit = 'Save', danger, cancel }) {
  const parts = fields.filter(Boolean).map((f) => ({ f, ...field(f) }));
  const say = h('p.formError', { role: 'alert', hidden: true });
  const button = h(`button.btn.primary${danger ? '.danger' : ''}`, { type: 'submit' }, submit);
  const current = (name) => parts.find((p) => p.name === name)?.input?.value || null;
  const values = () => Object.fromEntries(parts.map((p) => [p.name, current(p.name)]));
  const node = h('form.form', { noValidate: true }, h('div.fields', null, parts.map((p) => p.node)), say,
    h('div.formActs', null, cancel, button));
  parts.forEach((p) => {
    if (!p.input?.fill) return;
    const fill = () => p.input.fill(values()).catch(console.error);
    if (!p.f.depends) { fill(); return; }
    const parent = parts.find((o) => o.name === p.f.depends);
    parent.input.addEventListener('change', fill);
    parent.input.addEventListener('filled', fill);
    if (!parent.input.fill) fill();
  });
  node.addEventListener('input', () => { node.dirty = true; });
  // A line of text that follows what is chosen, such as the stock of the material.
  for (const p of parts.filter((x) => x.note)) {
    let last = 0;
    const tell = async () => {
      const now = Object.fromEntries(parts.filter((x) => x.input).map((x) => { try { return [x.name, x.read()]; } catch { return [x.name, null]; } }));
      parts.forEach((x) => x.wrong?.());
      const turn = last += 1;
      const text = await Promise.resolve(p.f.tell(now)).catch(() => null);
      if (turn === last) p.note.textContent = text ?? '';
    };
    node.addEventListener('change', tell);
    tell();
  }
  node.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (button.disabled) return;
    say.hidden = true;
    const out = {};
    let stop = null;
    for (const p of parts) {
      try { const v = p.read(); if (v !== undefined) out[p.name] = v; } catch (err) { stop ??= err; }
    }
    if (stop) { say.textContent = stop.message; say.hidden = false; return; }
    button.disabled = true;
    try {
      await run(out);
      node.dirty = false;
    } catch (err) {
      if (err.status === undefined) console.error(err);
      say.textContent = err.status === undefined ? 'Something went wrong on this page.' : err.message;
      say.hidden = false;
      for (const p of parts) if (err.fields?.[p.name]) p.wrong(err.fields[p.name]);
    } finally {
      button.disabled = false;
    }
  });
  return node;
}

export function dialog({ title, ask, fields = [], run, done, danger, submit = 'Save', after, body, wide, also }) {
  const box = h(`dialog${wide ? '.wide' : ''}`, { 'aria-label': title });
  const close = () => {
    if (box.querySelector('form')?.dirty && !window.confirm('Leave without saving what you typed?')) return;
    box.close();
  };
  const content = run ? form({
    fields, submit, danger,
    cancel: h('button.btn', { type: 'button', onclick: close }, 'Cancel'),
    run: async (values) => {
      const reply = await run(values);
      box.close();
      if (after) after(reply); else changed(done ?? 'Saved.');
    },
  }) : h('div.formActs', null, h('button.btn', { type: 'button', onclick: close }, 'Close'), also);
  box.append(h('h2', null, title), ask ? h('p', null, ask) : '', body ?? '', content);
  box.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
  box.addEventListener('close', () => box.remove());
  document.body.append(box);
  box.showModal();
}
export const closeDialogs = () => document.querySelectorAll('dialog').forEach((d) => d.close());

/** Keep only what was filled in; the back end's own defaults apply to the rest. */
export const filled = (values) => Object.fromEntries(Object.entries(values).filter(([, v]) => v !== null && v !== ''));
export const link = (text, href, cls = '') => h(`a${cls}`, { href }, text);

/** Two steps for a file: the back end reports first, and saves only when told to. */
export function importer(text, { fields = [], send, note, accept = '.csv,.xlsx' }) {
  return act(text, {
    ask: note ?? 'The file is checked first. Nothing is saved until you confirm.', submit: 'Check the file',
    fields: [...fields, { name: 'file', type: 'file', required: true, accept }],
    run: async (values) => ({ values, found: await send(values, false) }),
    after: async ({ values, found }) => {
      dialog({
        title: 'What the file holds', body: h('div', null, await details(found)), submit: 'Save it',
        run: () => send(values, true), done: 'Imported.',
      });
    },
  });
}

/* Analytics & Reports, Past Data & Forecast and Market Rate Intelligence on the back end.
   demo.py puts this file into a copy of the prototype, just before it starts. The three pages
   replace the prototype's own; the other pages keep its demo data.

   api() is the only place that knows where answers come from:
   - live:     window.__LIVE is set, and every filter asks /api/v1 again;
   - recorded: window.__REC holds the back end's own answers for every filter. */
(function () {
'use strict';
const REC = window.__REC, LIVE = !!window.__LIVE;
const E = (s) => App.esc(String(s == null ? '' : s));
const short = (p) => (p == null ? '–' : Fmt.short(p / 100));
const rate = (p) => (p == null ? '–' : Fmt.rate(p / 100));
const pct = (v, d) => (v == null ? '–' : Fmt.pct(v, d == null ? 1 : d));
const crore = (p) => (p == null ? null : Math.round(p / 1e7) / 100);
const P = App.pal, GRID = { color: '#eef1f5' }, NOGRID = { display: false };
const LEGEND = { position: 'bottom', labels: { boxWidth: 10 } };

/* ---------- answers ---------- */
const keyOf = (path, q) => {
  const s = Object.keys(q || {}).filter((k) => q[k] != null && q[k] !== '').sort().map((k) => k + '=' + encodeURIComponent(q[k])).join('&');
  return path + (s ? '?' + s : '');
};
async function ask(path, q, opts) {
  const r = await fetch('/api/v1/' + keyOf(path, q), opts);
  if (!r.ok) { const b = await r.json().catch(() => ({})); throw new Error(typeof b.detail === 'string' ? b.detail : 'The back end answered ' + r.status + '.'); }
  return r;
}
async function api(path, q) {
  if (LIVE) return (await ask(path, q)).json();
  const k = keyOf(path, q);
  if (!(k in REC.answers)) throw new Error('This choice was not recorded in the demo file.');
  return JSON.parse(JSON.stringify(REC.answers[k]));
}
/** A material's forecast. The recorded answer holds 60 past and 12 coming months in index
    figures; fewer months are its end or its start, and rupees follow the back end's rule:
    today's price moved with the index. */
async function forecastOf(code, q) {
  const path = 'market-rates/materials/' + code + '/forecast';
  if (LIVE) return api(path, q);
  const f = await api(path, { by: q.by });
  const rs = (v) => (v == null || !q.rate_paise ? null : Math.round(q.rate_paise * v / f.latest.value));
  const priced = (row, keys) => { keys.forEach((k) => { row[k + '_paise'] = rs(row[k]); }); return row; };
  f.rate_paise = q.rate_paise || null;
  if (q.by === 'month') {
    f.points = f.points.slice(-q.history).map((r) => priced(r, ['value']));
    f.expected = f.expected.slice(0, q.months).map((r) => priced(r, ['value', 'low', 'high']));
  } else {
    f.years.forEach((r) => priced(r, ['average', 'low', 'high']));
    priced(f.expected, ['value', 'low', 'high']);
  }
  return f;
}
function save(name, text) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ---------- shared pieces ---------- */
// On a phone a wide table scrolls inside its card instead of widening the page.
document.head.insertAdjacentHTML('beforeend', '<style>#content .grid>*{min-width:0}</style>');
const badge = () => '<div class="callout ok mb">' + App.ic('check') + '<div><b>' + (LIVE ? 'Live from the back end.' : 'Worked out by the back end on ' + Fmt.date(REC.recorded_on) + '.') + '</b> The company, its orders and quotes are sample data.</div></div>';
const card = (title, sub, body, cls) => '<div class="card mb"><div class="hd"><h3>' + title + '</h3><span class="sub">' + (sub || '') + '</span></div><div class="bd' + (cls || '') + '">' + body + '</div></div>';
const list = (title, sub, cols, rows) => card(title, sub, App.table(cols, rows), ' np');
const box = (id, size) => '<div class="chart-box ' + (size || '') + '"><canvas id="' + id + '"></canvas></div>';
const pick = (id, label, value, options) => '<label class="muted" for="' + id + '">' + label + '</label><select class="sel" id="' + id + '">' + options.map((o) => '<option value="' + E(o[0]) + '"' + (String(o[0]) === String(value == null ? '' : value) ? ' selected' : '') + '>' + E(o[1]) + '</option>').join('') + '</select>';
const chart = (id, type, labels, datasets, options) => App.chart(id, { type, data: { labels, datasets }, options });
const bars = (id, labels, data, colour, flat) => chart(id, 'bar', labels, [{ data, backgroundColor: colour, borderRadius: 4 }], flat
  ? { indexAxis: 'y', plugins: { legend: NOGRID }, scales: { x: { grid: GRID, ticks: { precision: 0 } }, y: { grid: NOGRID, ticks: { autoSkip: false, font: { size: 10 } } } } }
  : { plugins: { legend: NOGRID }, scales: { x: { grid: NOGRID }, y: { grid: GRID } } });

/** A page whose figures arrive later. A slower, older answer never replaces a newer one. */
function screen(page, title, draw) {
  let turn = 0;
  const render = async (c) => {
    const mine = ++turn;
    c.setAttribute('aria-busy', 'true');
    if (c.dataset.page !== page) { c.dataset.page = page; c.innerHTML = App.head(title, 'Reading the figures…', ''); }
    let done;
    try { done = await draw(() => render(c)); } catch (e) {
      if (mine === turn) c.removeAttribute('aria-busy');
      if (mine === turn && current() === page) c.innerHTML = App.head(title, '', '') + '<div class="callout err">' + App.ic('alert') + '<div>' + E(e.message) + '</div></div>';
      return;
    }
    if (mine !== turn) return;
    c.removeAttribute('aria-busy');
    if (current() !== page) return;
    c.innerHTML = done.html;
    done.after(c);
  };
  App.reg({ page, title, render });
}
const current = () => location.hash.replace(/^#\/?/, '').split(/[/?]/)[0];
const on = (c, id, fn) => { const e = c.querySelector('#' + id); if (e) e.onchange = () => fn(e.value); };
const onTabs = (c, fn) => c.querySelectorAll('.tabs [data-tab]').forEach((b) => { b.onclick = () => fn(b.dataset.tab); });

/* ---------- Analytics & Reports ---------- */
const A = { tab: 'an', project: '' };
const STAGE = { submitted: 'Submitted', rfq_issued: 'RFQ issued', quotes_received: 'Quotes received', negotiation: 'Negotiation', pending_approval: 'Pending approval', po_issued: 'PO issued', delivered: 'Delivered' };
const cell = (v, kind) => (v == null || v === '' ? '–' : kind === 'paise' ? Fmt.inr(v / 100) : kind === 'bp' ? (v / 100).toFixed(1) + '%' : kind === 'date' ? Fmt.date(v) : kind === 'qty' || kind === 'int' ? Fmt.num(+v) : E(v));

screen('reports', 'Analytics & Reports', async (again) => {
  const q = { project_id: A.project };
  const [a, reports, projects] = await Promise.all([api('reporting/analytics', q), api('reporting/reports'), api('projects')]);
  const k = a.kpis;
  let body;
  if (A.tab === 'an') {
    body = '<div class="kpis">' +
      App.kpi('Total procurement value', short(k.total_procurement_value_paise), short(k.imported_committed_paise) + ' past + ' + short(k.live_committed_paise) + ' orders', { icon: 'trend', cls: 'em' }) +
      App.kpi('Savings vs tender', short(k.savings_vs_tender_paise), 'orders made in the system', { icon: 'shield', cls: 'em', tone: 'up' }) +
      App.kpi('Avg cycle time', k.avg_cycle_days == null ? '–' : k.avg_cycle_days + ' days', 'requisition → PO, ' + k.cycle_orders_counted + ' orders', { icon: 'clock', cls: 'amb' }) +
      App.kpi('Vendor on-time delivery', k.vendor_on_time_pct == null ? '–' : +k.vendor_on_time_pct + '%', 'orders delivered or due', { icon: 'truck' }) +
      '</div><div class="grid g2">' + card('Savings by project', '₹ lakh', box('aS', 'sm')) + card('Requisition → PO funnel', 'requisitions at each stage', box('aF', 'sm')) +
      card('Committed value by category', '₹ crore', box('aC')) + card('Vendor score distribution', 'vendors', a.vendor_score_distribution ? box('aV') : '<span class="muted">' + E(a.not_available.vendor_score_distribution) + '</span>') + '</div>';
  } else {
    body = '<div class="grid g2">' + reports.map((r) => '<div class="card"><div class="bd flex ac gap"><div style="flex:1"><b style="color:var(--navy)">' + E(r.title) + '</b><div class="muted">' + E(r.description) + '</div></div><button class="btn sm" data-see="' + r.id + '">' + App.ic('eye') + ' Preview</button><button class="btn sm" data-csv="' + r.id + '">CSV</button></div></div>').join('') + '</div>';
  }
  const html = App.head('Analytics & Reports', 'Management analytics and downloadable reports.', '') + badge() +
    App.tabs([['an', 'Management analytics'], ['rp', 'Reports', reports.length]], A.tab) +
    '<div class="filters">' + pick('fP', 'Project', A.project, [['', 'All projects']].concat(projects.map((p) => [p.id, p.code + ' · ' + p.name]))) + '</div>' + body;
  return { html, after(c) {
    onTabs(c, (t) => { A.tab = t; again(); });
    on(c, 'fP', (v) => { A.project = v; again(); });
    const told = (fn) => async () => { try { await fn(); } catch (e) { App.toast(E(e.message), 'err'); } };
    c.querySelectorAll('[data-see]').forEach((b) => { b.onclick = told(async () => {
      const d = await api('reporting/reports/' + b.dataset.see, q);
      const table = !d.available ? E(d.reason) : !d.rows.length ? 'Nothing to list yet.' : '<div class="tbl-wrap"><table class="t"><thead><tr>' + d.columns.map((h) => '<th>' + E(h.label) + '</th>').join('') + '</tr></thead><tbody>' + d.rows.map((r) => '<tr>' + d.columns.map((h) => '<td>' + cell(r[h.key], h.kind) + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>';
      App.modal({ title: E(d.title), size: 'xl', body: '<div class="muted mb">' + (d.rows || []).length + ' rows</div>' + table, buttons: [{ label: 'Close' }] });
    }); });
    c.querySelectorAll('[data-csv]').forEach((b) => { b.onclick = told(async () => {
      const path = 'reporting/reports/' + b.dataset.csv + '/export.csv';
      save(b.dataset.csv + '.csv', LIVE ? await (await ask(path, q)).text() : await api(path, q));
    }); });
    if (A.tab !== 'an') return;
    bars('aS', a.savings_by_project.map((x) => x.project), a.savings_by_project.map((x) => x.live_paise / 1e7), P.em);
    bars('aF', a.funnel.map((x) => STAGE[x.stage] || x.stage), a.funnel.map((x) => x.requisitions), P.navy2, true);
    bars('aC', a.committed_by_category.map((x) => x.category), a.committed_by_category.map((x) => crore(x.value_paise)), P.em, true);
    if (a.vendor_score_distribution) chart('aV', 'doughnut', a.vendor_score_distribution.map((x) => x.band), [{ data: a.vendor_score_distribution.map((x) => x.vendors), backgroundColor: [P.red, P.amb, P.navy2, P.em] }], { cutout: '58%', plugins: { legend: { position: 'right', labels: { boxWidth: 10 } } } });
  } };
});

/* ---------- Past Data & Forecast ---------- */
const H = { tab: 'analysis', year: '', category: '', project: '', next: '' };
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

async function analysisTab() {
  const [a, projects] = await Promise.all([api('reporting/history/analysis', { year: H.year, category: H.category, project: H.project }), api('projects')]);
  const k = a.kpis, one = !!H.category, s = a.side_chart.points, years = a.years.slice(-3), colours = [P.grey, P.navy2, P.em].slice(-years.length);
  const html = '<div class="filters">' + pick('fY', 'Year', H.year, [['', 'All years']].concat(a.years.map((y) => [y, y]))) + pick('fC', 'Category', H.category, [['', 'All categories']].concat(a.categories.map((x) => [x, x]))) +
    pick('fJ', 'Project', H.project, [['', 'All projects']].concat(projects.map((x) => [x.code, x.code + ' · ' + x.name]))) + '</div><div class="kpis">' +
    App.kpi('Total purchase value', short(k.total_value_paise), Fmt.num(k.purchase_lines) + ' purchase lines', { icon: 'wallet' }) +
    App.kpi('Quantity procured', k.qty == null ? '–' : Fmt.num(+k.qty) + ' ' + E(k.uom), one ? 'in this selection' : 'choose a category', { icon: 'box' }) +
    App.kpi('Average price', rate(k.avg_rate_paise), k.avg_rate_paise == null ? 'choose a category' : 'range ' + rate(k.min_rate_paise) + ' – ' + rate(k.max_rate_paise), { icon: 'trend', cls: 'em' }) +
    App.kpi('Value vs previous year', pct(k.value_vs_previous_year_pct), k.value_vs_previous_year_pct == null ? 'choose a year' : 'price ' + pct(k.avg_rate_vs_previous_year_pct), { icon: 'up' }) +
    '</div><div class="grid g2">' + card('Monthly purchase value by year', '₹ crore', box('hM')) + card(one ? 'Monthly average price' : 'Spend by category', one ? '₹ per unit' : '₹ crore', box('hC')) + '</div>' +
    list('Procurement by category', H.year || 'all years', [{ h: 'Category', f: (x) => '<b>' + E(x.category) + '</b>' }, { h: 'Quantity', num: 1, f: (x) => (x.qty == null ? '–' : Fmt.num(+x.qty) + ' ' + E(x.uom)) }, { h: 'Average price', num: 1, f: (x) => rate(x.avg_rate_paise) }, { h: 'Total amount', num: 1, f: (x) => '<b>' + short(x.amount_paise) + '</b>' }, { h: 'Share', num: 1, f: (x) => x.share_pct + '%' }, { h: 'Main vendor', f: (x) => E(x.top_vendor) }], a.by_category);
  return { html, after(c, again) {
    on(c, 'fY', (v) => { H.year = v; again(); }); on(c, 'fC', (v) => { H.category = v; again(); }); on(c, 'fJ', (v) => { H.project = v; again(); });
    chart('hM', 'line', MONTHS, years.map((y, i) => ({ label: String(y), data: (a.monthly_value_by_year[y] || []).map(crore), borderColor: colours[i], backgroundColor: colours[i], tension: 0.3, borderWidth: 2 })), { plugins: { legend: LEGEND }, scales: { y: { grid: GRID }, x: { grid: NOGRID } } });
    if (one) chart('hC', 'line', s.map((x) => x.month), [{ data: s.map((x) => (x.avg_rate_paise == null ? null : x.avg_rate_paise / 100)), borderColor: P.em, tension: 0.3, borderWidth: 2, pointRadius: 2, spanGaps: true }], { plugins: { legend: NOGRID }, scales: { y: { grid: GRID }, x: { grid: NOGRID, ticks: { maxTicksLimit: 10 } } } });
    else bars('hC', s.map((x) => x.category), s.map((x) => crore(x.amount_paise)), P.navy2, true);
  } };
}

async function purchaseForecastTab() {
  const [f, all] = await Promise.all([api('reporting/forecast', { category: H.next }), api('reporting/forecast')]);
  const k = f.kpis, one = !!H.next, past = f.history, next = f.months;
  const html = '<div class="filters">' + pick('fN', 'Category', H.next, [['', 'All categories']].concat(all.by_category.map((x) => [x.category, x.category]))) + '</div>' +
    '<div class="callout sim mb">' + App.ic('spark') + '<div>A calculation from this company’s own last 24 months of purchases: season, quantity trend and price trend.</div></div><div class="kpis">' +
    App.kpi('Next 12 months', short(k.forecast_12m_paise), 'expected purchase value', { icon: 'trend', cls: 'em' }) + App.kpi('Last 12 months', short(k.last_12m_paise), 'actual', { icon: 'receipt' }) + App.kpi('Change', pct(k.change_pct), 'expected vs last 12 months', { icon: 'up' }) +
    App.kpi(one ? 'Expected quantity' : 'Categories', one ? Fmt.num(+k.forecast_qty) + ' ' + E(k.uom) : k.categories, one ? 'average price ' + rate(k.forecast_avg_price_paise) : 'in the forecast', { icon: 'box' }) + '</div>' +
    card('Monthly purchase value', '₹ crore', box('hF')) +
    list('Expected requirement – next 12 months', '', [{ h: 'Category', f: (x) => '<b>' + E(x.category) + '</b>' }, { h: 'Last 12 months', num: 1, f: (x) => Fmt.num(+x.last12_qty) + ' ' + E(x.uom) }, { h: 'Expected quantity', num: 1, f: (x) => '<b>' + Fmt.num(+x.forecast_qty) + ' ' + E(x.uom) + '</b>' }, { h: 'Expected price', num: 1, f: (x) => rate(x.forecast_avg_price_paise) }, { h: 'Expected value', num: 1, f: (x) => '<b>' + short(x.forecast_amount_paise) + '</b>' }, { h: 'Change', num: 1, f: (x) => pct(x.vs_last12_pct) }, { h: 'Left in BOQ', num: 1, f: (x) => (+x.live_boq_balance ? Fmt.num(+x.live_boq_balance) : '–') }, { h: 'Plan check', f: (x) => '<span class="sm">' + E(x.plan_check) + '</span>' }], f.by_category);
  return { html, after(c, again) {
    on(c, 'fN', (v) => { H.next = v; again(); });
    const gap = (n) => Array(n).fill(null);
    chart('hF', 'bar', past.concat(next).map((x) => x.label), [{ label: 'Actual', data: past.map((x) => crore(x.amount_paise)).concat(gap(next.length)), backgroundColor: P.navy2, borderRadius: 3, stack: 'v' }, { label: 'Expected', data: gap(past.length).concat(next.map((x) => crore(x.amount_paise))), backgroundColor: P.em, borderRadius: 3, stack: 'v' }], { plugins: { legend: LEGEND }, scales: { y: { grid: GRID }, x: { grid: NOGRID, ticks: { maxTicksLimit: 14 } } } });
  } };
}

async function importTab() {
  const [files, lines] = await Promise.all([api('reporting/history/imports'), api('reporting/history/lines')]);
  const html = card('Import past purchases', 'Excel, CSV or pasted rows', (LIVE ? '' : '<div class="callout info mb">' + App.ic('alert') + '<div>Uploading works when the page is connected to the running back end. This demo file only shows what was imported.</div></div>') +
    '<div class="flex ac gap"><input type="file" id="hUp" class="in" accept=".xlsx,.csv" aria-label="Past purchases file" style="padding-top:6px;max-width:340px"' + (LIVE ? '' : ' disabled') + '><button class="btn sm" id="hT">CSV template</button></div><div id="hPv" class="mt"></div>') +
    list('Imported files', '', [{ h: 'File', f: (x) => '<b>' + E(x.filename || 'Pasted rows') + '</b>' }, { h: 'Lines', num: 1, f: (x) => Fmt.num(x.lines) }, { h: 'Imported on', f: (x) => Fmt.date(x.imported_at) }, { h: 'Status', f: (x) => (x.removed_at ? 'Removed' : 'In use') }], files) +
    list('Latest imported lines', '', [{ h: 'Date', f: (x) => Fmt.date(x.purchase_date) }, { h: 'Description', f: (x) => E(x.description) }, { h: 'Category', f: (x) => E(x.category) }, { h: 'Quantity', num: 1, f: (x) => Fmt.num(+x.qty) + ' ' + E(x.uom) }, { h: 'Rate', num: 1, f: (x) => rate(x.rate_paise) }, { h: 'Amount', num: 1, f: (x) => short(x.amount_paise) }, { h: 'Vendor', f: (x) => E(x.vendor_name) }], lines);
  return { html, after(c, again) {
    c.querySelector('#hT').onclick = async () => save('goxl-past-purchases.csv', LIVE ? await (await ask('reporting/history/template')).text() : await api('reporting/history/template'));
    c.querySelector('#hUp').onchange = async (ev) => {
      const file = ev.target.files[0], out = c.querySelector('#hPv');
      if (!file) return;
      const send = async (confirm) => { const b = new FormData(); b.append('file', file); b.append('confirm', confirm); return (await ask('reporting/history/import', null, { method: 'POST', body: b })).json(); };
      try {
        const r = await send(false);
        out.innerHTML = '<div class="callout ' + (r.valid_lines ? 'ok' : 'err') + '">' + App.ic('check') + '<div><b>' + Fmt.num(r.valid_lines) + ' lines can be imported</b>, ' + Fmt.num(r.skipped_count) + ' cannot.</div></div>' + (r.valid_lines ? '<button class="btn em mt" id="hOk">Import them</button>' : '');
        const ok = out.querySelector('#hOk');
        if (ok) ok.onclick = async () => { ok.disabled = true; try { await send(true); App.toast('Imported. The analysis and the forecast now include these lines.'); again(); } catch (e) { ok.disabled = false; App.toast(E(e.message), 'err'); } };
      } catch (e) { out.innerHTML = '<div class="callout err">' + App.ic('alert') + '<div>' + E(e.message) + '</div></div>'; }
    };
  } };
}

screen('history', 'Past Data & Forecast', async (again) => {
  const t = await { analysis: analysisTab, forecast: purchaseForecastTab, import: importTab }[H.tab]();
  return { html: App.head('Past Data & Forecast', 'What the company bought before, and what the next 12 months may need.', '') + badge() + App.tabs([['analysis', 'Analysis'], ['forecast', 'Forecast'], ['import', 'Import data']], H.tab) + t.html,
    after(c) { onTabs(c, (x) => { H.tab = x; again(); }); t.after(c, again); } };
});

/* ---------- Market Rate Intelligence ---------- */
const M = { group: 'Cement', code: null, by: 'month', history: 24, months: 12, rate: '', line: null };
const value = (row, key, inRupees) => (inRupees ? row[key + '_paise'] == null ? null : row[key + '_paise'] / 100 : row[key]);

function monthly(f) {
  const rs = !!f.rate_paise, show = (r, k) => (rs ? rate(r[k + '_paise']) : r[k] == null ? '–' : Fmt.num(r[k], 1)), last = f.expected[f.expected.length - 1];
  const html = '<div class="kpis">' + App.kpi('Latest price', show({ value: f.latest.value, value_paise: f.rate_paise }, 'value'), E(f.latest.label), { icon: 'receipt' }) +
    App.kpi('Expected in ' + E(last.label), show(last, 'value'), pct(last.change_from_latest_pct) + ' from now', { icon: 'trend', cls: 'em' }) +
    App.kpi('Usual range', show(last, 'low') + ' – ' + show(last, 'high'), 'for ' + E(last.label), { icon: 'shield' }) +
    App.kpi('Usual miss', last.typical_miss_pct == null ? '–' : '± ' + last.typical_miss_pct + '%', 'in past checks, at this distance', { icon: 'clock', cls: 'amb' }) + '</div>' + box('mC') +
    '<div class="mt"></div>' + App.table([{ h: 'Month', f: (r) => '<b>' + E(r.label) + '</b>' }, { h: 'Expected', num: 1, f: (r) => '<b>' + show(r, 'value') + '</b>' }, { h: 'Low', num: 1, f: (r) => show(r, 'low') }, { h: 'High', num: 1, f: (r) => show(r, 'high') }, { h: 'From now', num: 1, f: (r) => pct(r.change_from_latest_pct) }, { h: 'Same month last year (index)', num: 1, f: (r) => (r.same_month_last_year == null ? '–' : Fmt.num(r.same_month_last_year, 1)) }, { h: 'Change on that month', num: 1, f: (r) => pct(r.change_12_months_pct) }], f.expected);
  return { html, draw() {
    const past = f.points, next = f.expected, gap = (n) => Array(n).fill(null), n = past.length;
    const ahead = (k) => gap(n - 1).concat([value(past[n - 1], 'value', rs)], next.map((r) => value(r, k, rs)));
    chart('mC', 'line', past.concat(next).map((r) => r.label), [
      { label: 'Government figure', data: past.map((r) => value(r, 'value', rs)).concat(gap(next.length)), borderColor: P.navy2, backgroundColor: P.navy2, tension: 0.25, borderWidth: 2, pointRadius: 0 },
      { label: 'Expected', data: ahead('value'), borderColor: P.em, backgroundColor: P.em, borderDash: [5, 4], tension: 0.25, borderWidth: 2, pointRadius: 0 },
      { label: 'High', data: ahead('high'), borderColor: 'transparent', backgroundColor: 'rgba(14,159,110,.14)', fill: '+1', tension: 0.25, pointRadius: 0 },
      { label: 'Low', data: ahead('low'), borderColor: 'transparent', backgroundColor: 'transparent', tension: 0.25, pointRadius: 0 }],
    { interaction: { mode: 'index', intersect: false }, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, filter: (i) => i.text !== 'High' && i.text !== 'Low' } } }, scales: { y: { grid: GRID }, x: { grid: NOGRID, ticks: { maxTicksLimit: 14 } } } });
  } };
}

function yearly(f) {
  const rs = !!f.rate_paise, e = f.expected, k = f.comparison, show = (r, key) => (rs ? rate(r[key + '_paise']) : r[key] == null ? '–' : Fmt.num(r[key], 1));
  const rows = f.years.map((y) => ({ name: String(y.year) + (y.complete ? '' : ' (' + y.months + ' months)'), avg: show(y, 'average'), low: show(y, 'low'), high: show(y, 'high'), change: y.change_pct }))
    .concat([{ name: e.year + ' expected', avg: show(e, 'value'), low: show(e, 'low'), high: show(e, 'high'), change: e.change_from_last_year_pct, next: 1 }]);
  const html = '<div class="kpis">' + App.kpi('Expected in ' + e.year, show(e, 'value'), pct(e.change_from_last_year_pct) + ' on ' + (e.year - 1), { icon: 'trend', cls: 'em' }) + App.kpi('Usual range', show(e, 'low') + ' – ' + show(e, 'high'), 'average of ' + e.year, { icon: 'shield' }) +
    App.kpi('Average yearly change', pct(k.average_yearly_change_pct), 'over the last ' + k.years_compared + ' years', { icon: 'up' }) + App.kpi('Usual miss', e.typical_miss_pct == null ? '–' : '± ' + e.typical_miss_pct + '%', 'in the past checks below', { icon: 'clock', cls: 'amb' }) + '</div>' + box('mC') +
    '<div class="grid g2 mt"><div><label class="f">Year by year</label>' + App.table([{ h: 'Year', f: (r) => '<b' + (r.next ? ' class="good"' : '') + '>' + r.name + '</b>' }, { h: 'Average', num: 1, f: (r) => '<b>' + r.avg + '</b>' }, { h: 'Lowest', num: 1, f: (r) => r.low }, { h: 'Highest', num: 1, f: (r) => r.high }, { h: 'Change', num: 1, f: (r) => pct(r.change) }], rows) +
    '</div><div><label class="f">Past checks: the same method, asked in earlier years (index)</label>' + App.table([{ h: 'Year', f: (r) => '<b>' + r.year + '</b>' }, { h: 'It expected', num: 1, f: (r) => Fmt.num(r.expected, 1) }, { h: 'What happened', num: 1, f: (r) => Fmt.num(r.actual, 1) }, { h: 'Miss', num: 1, f: (r) => pct(r.miss_pct) }], f.past_forecasts) + '</div></div>';
  return { html, draw() {
    chart('mC', 'bar', f.years.map((y) => String(y.year)).concat([e.year + ' expected']), [{ data: f.years.map((y) => value(y, 'average', rs)).concat([value(e, 'value', rs)]), backgroundColor: f.years.map(() => P.navy2).concat([P.em]), borderRadius: 4, maxBarThickness: 64 }], { plugins: { legend: NOGRID }, scales: { y: { beginAtZero: true, grid: GRID }, x: { grid: NOGRID } } });
  } };
}

screen('market', 'Market Rate Intelligence', async (again) => {
  const [o, b] = await Promise.all([api('market-rates'), api('market-rates/benchmarks')]);
  const shown = o.materials.filter((m) => m.group === M.group);
  if (!shown.some((m) => m.code === M.code)) M.code = shown[0].code;
  if (!M.line && b.rows.length) M.line = (b.rows.find((r) => r.vendor_quoted_rate_paise && r.external_benchmark) || b.rows[0]).project_line_id;
  const q = { by: M.by };
  if (M.by === 'month') { q.months = M.months; q.history = M.history; }
  if (M.rate) q.rate_paise = Math.round(M.rate * 100);
  const [f, s] = await Promise.all([forecastOf(M.code, q), M.line ? api('market-rates/benchmarks/' + M.line) : null]);
  const view = M.by === 'month' ? monthly(f) : yearly(f), src = s ? s.sources.filter((x) => x.rate_paise != null) : [];
  const html = App.head('Market Rate Intelligence', 'Government price movement of 33 materials, the expected price, and your quotes against the market.', '') + badge() +
    '<div class="muted mb"><b>Source:</b> ' + E(o.source.publisher) + '. Wholesale Price Index, average of 2022-23 = 100, up to ' + E(f.latest.label) + '. Latest two months are provisional.</div>' +
    '<div class="filters">' + pick('gG', 'Material group', M.group, o.groups.map((g) => [g, g])) + '</div>' +
    '<div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(190px,1fr));margin-bottom:16px">' + shown.map((m) => '<button type="button" class="kpi click" data-code="' + m.code + '" aria-pressed="' + (m.code === M.code) + '" style="text-align:left;font:inherit;' + (m.code === M.code ? 'border-color:var(--em);box-shadow:0 0 0 1px var(--em)' : '') + '"><div class="lb">' + E(m.name) + '</div><div class="v" style="font-size:19px">' + m.value + ' <span class="muted" style="font-size:11px">index</span></div><div class="d">' + pct(m.change_month_pct) + ' month · ' + pct(m.change_12_months_pct) + ' year</div></button>').join('') + '</div>' +
    card('Price forecast · ' + E(f.material.name), f.rate_paise ? '₹ per unit' : 'index', App.tabs([['month', 'Month by month'], ['year', 'Next year from the last 5']], M.by) +
      '<div class="filters">' + (M.by === 'month' ? pick('gH', 'Past', M.history, [[12, '12 months'], [24, '2 years'], [36, '3 years'], [60, '5 years']]) + pick('gM', 'Coming', M.months, [[1, '1 month'], [3, '3 months'], [6, '6 months'], [12, '12 months']]) : '') +
      '<label class="muted" for="gR">Today’s price (₹ per unit)</label><input class="in" id="gR" type="number" min="0.01" step="0.01" placeholder="see it in rupees" value="' + E(M.rate) + '"></div>' + view.html +
      '<div class="hint mt">How: ' + E(f.method) + '. A guide, not a promise: read the range, not one number.' + (f.joined_before ? ' Months before ' + E(Fmt.date(f.joined_before).replace(/^\d+ /, '')) + ' come from the older government list, joined to this one.' : '') + '</div>') +
    '<div class="grid g-12">' + card('Source comparison', '₹ per unit', b.rows.length ? '<select class="sel" id="gS" aria-label="Material" style="width:100%;max-width:none;margin-bottom:10px">' + b.rows.map((r) => '<option value="' + r.project_line_id + '"' + (r.project_line_id === M.line ? ' selected' : '') + '>' + E(r.item_code + ' · ' + r.description) + '</option>').join('') + '</select>' + box('sC', 'sm') : 'No material line yet.') +
    list('Vendor quotes vs market', 'best open quote per material', [{ h: 'Material', f: (r) => '<b>' + E(r.item_code) + '</b><div class="sm">' + E(r.description) + '</div>' }, { h: 'Market', num: 1, f: (r) => rate(r.benchmark_rate_paise) }, { h: 'Last purchase', num: 1, f: (r) => rate(r.last_purchase_rate_paise) }, { h: 'Vendor quote', num: 1, f: (r) => (r.vendor_quoted_rate_paise ? rate(r.vendor_quoted_rate_paise) : '<span class="muted">none open</span>') }, { h: 'vs market', num: 1, f: (r) => (r.vs_market_bp == null ? '–' : '<span class="' + (r.vs_market === 'above_market' ? 'bad' : r.vs_market === 'slightly_above' ? 'warn-t' : 'good') + '">' + pct(r.vs_market_bp / 100) + '</span>') }], b.rows) + '</div>';
  return { html, after(c) {
    on(c, 'gG', (v) => { M.group = v; M.rate = ''; again(); });
    c.querySelectorAll('[data-code]').forEach((e) => { e.onclick = () => { M.code = e.dataset.code; M.rate = ''; again(); }; });
    onTabs(c, (t) => { M.by = t; again(); });
    on(c, 'gH', (v) => { M.history = +v; again(); }); on(c, 'gM', (v) => { M.months = +v; again(); });
    on(c, 'gR', (v) => { M.rate = +v > 0 ? +v : ''; again(); }); on(c, 'gS', (v) => { M.line = v; again(); });
    view.draw();
    if (src.length) chart('sC', 'bar', src.map((x) => x.label), [{ data: src.map((x) => x.rate_paise / 100), backgroundColor: src.map((x) => (x.key === 'vendor_quoted' ? P.em : x.key === 'external_benchmark' ? P.vio : P.navy2)), borderRadius: 4 }], { indexAxis: 'y', plugins: { legend: NOGRID }, scales: { x: { beginAtZero: true, grid: GRID }, y: { grid: NOGRID, ticks: { font: { size: 10 } } } } });
  } };
});
})();

/* The screens of the final design that have no back end yet. They run from the design file
 * itself (frontend/prototype/) in a sandboxed frame beside the page, with its own sample
 * data, and say so. Only on a demonstration: a real company must never see invented figures.
 * When a screen gets its back end, it leaves this list and becomes a module like the others. */
import { icon } from '../icons.js';
import { me } from '../me.js';
import { h } from '../ui.js';

const DESIGN = '/prototype/meridian-procurement-suite.html';
/** Our address -> the design's own name for the page. */
const PAGES = { schedule: 'schedule', boq: 'setup', costing: 'costing', rules: 'rules', reconcile: 'reconcile', revisions: 'revisions', clientbill: 'clientbill', brand: 'brand' };
const LIVE = { index: 'dashboard', 'setup-manual': 'setup' };
const ROLES = { super_admin: 'super_admin', ceo: 'ceo', procurement_manager: 'proc_manager', procurement_officer: 'proc_officer', project_manager: 'project_manager', engineering_head: 'eng_head',
  engineer_in_charge: 'project_engineer', accounts_finance: 'accounts', store_manager: 'store_keeper', store_in_charge: 'store_incharge', department_head: 'dept_user' };
export const isPreview = (screen) => Object.hasOwn(PAGES, screen ?? '');

let frame = null;
let working = false;
let project = 'ALL';
const waiting = new Map();
const say = (what) => frame.contentWindow.postMessage(what, '*');     // a sandboxed frame has no origin to name

async function fill(page) {
  const mine = frame;
  const answer = await fetch(DESIGN, { credentials: 'omit' });
  if (!answer.ok) throw new Error('The preview could not be loaded.');
  const html = await answer.text();
  if (frame !== mine || !me.access) return;
  const role = me.access.roles.map((r) => ROLES[r.code]).find(Boolean) ?? 'proc_officer';
  say({ html, page, role, name: me.access.full_name, project, pages: Object.values(PAGES) });
}

window.addEventListener('message', (e) => {
  if (!frame || e.source !== frame.contentWindow) return;
  const { ready, shown, open, escape, key, found } = e.data ?? {};
  if (ready) fill(PAGES[frame.dataset.at]).catch((err) => { frame.hidden = true; frame.before(h('p.notice', { role: 'alert' }, err.message)); });
  if (shown) { working = true; frame.parentElement.classList.remove('busy'); if (PAGES[frame.dataset.at] !== shown) say({ page: PAGES[frame.dataset.at], project }); }
  if (open && /^[a-z-]+$/.test(open)) {
    const to = Object.keys(PAGES).find((k) => PAGES[k] === open) ?? LIVE[open] ?? open;
    frame.dataset.at = isPreview(to) ? to : '';
    location.hash = `#/${to}`;
  }
  if (escape) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  if (key) { waiting.get(key)?.(found); waiting.delete(key); }
});

/** Where a part of the preview is in the window, for the tour. Nothing while it is loading. */
export function inPreview(css) {
  if (!frame || !working || frame.parentElement.hidden) return Promise.resolve(null);
  const key = crypto.getRandomValues(new Uint32Array(1))[0] + 1;
  return new Promise((done) => {
    const late = setTimeout(() => { waiting.delete(key); done(null); }, 600);
    waiting.set(key, (r) => {
      clearTimeout(late);
      const at = frame.getBoundingClientRect();
      const top = Math.max(at.top, at.top + (r?.top ?? 0));
      done(r ? { left: at.left + r.left, top, width: r.width, height: Math.min(at.top + r.top + r.height, at.bottom) - top } : at);
    });
    say({ find: css, key });
  });
}

/** Shows the frame on its own screens and hides it, with what was typed, on all others. */
export function place(screen, code = 'ALL') {
  const box = document.getElementById('preview');
  if (!isPreview(screen)) { if (box) box.hidden = true; return; }
  const moved = code !== project;
  project = code;
  if (box) {
    box.hidden = false;
    if (moved || frame.dataset.at !== screen) { frame.dataset.at = screen; if (working) say({ page: PAGES[screen], project }); }
    return;
  }
  working = false;
  frame = h('iframe', { title: 'Preview of a screen', sandbox: 'allow-scripts allow-forms allow-modals allow-downloads allow-popups', src: '/suite/preview.html' });
  frame.dataset.at = screen;
  document.getElementById('main').after(h('div.busy', { id: 'preview' }, h('p.muted.pad', null, 'Loading the preview…'), frame));
}

export const preview = () => h('div.notice.row.preview', null, icon('alert'),
  h('div', null, h('b', null, 'Preview – not connected yet. '), 'This is the final design with sample data. What you enter here is not saved, and is gone when the page is closed or another person signs in.'));

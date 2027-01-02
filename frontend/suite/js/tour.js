/* The guided tour of the final design: a walk through the app, or this screen explained. */
import { keep } from './keep.js';
import { inPreview, isPreview } from './screens/preview.js';
import { sideMenu } from './sidemenu.js';
import { h } from './ui.js';

/* [screen, where to point, title, text]. On a preview screen the place is inside its frame. */
const MAIN = [
  ['home', '#journey', 'Your whole job on one list', 'Each row is one stage, from BOQ to payment, with what is open. Click a row to go there. The highlighted row is your next step.'],
  ['home', '#side .nav', 'Menu', 'The menu hides itself. Move your cursor to the left edge, or press the menu button, and move right to close it. Press Keep open to fix it on screen.'],
  ['home', '#projSel', 'Pick a project', 'The lists and figures follow the project chosen here.'],
  ['boq', '#drop, .steps', 'Start with the BOQ', 'Drop an Excel or PDF file. The system reads the items, and you only check them.'],
  ['costing', '#content .kpis, #content .card', 'Cost and margin', 'Material, labour, consumables, overheads and profit for each line, plus the most you can pay when buying.'],
  ['rules', '#compose', 'Write your own rule', 'Type a sentence such as “Add 3% wastage on tiles”, check what was understood, and see the effect before saving.'],
  ['rules', '.ux-rule, #compose', 'Discuss, then apply', 'New rules wait in discussion. A manager agrees them, and only then do they change costs or stop a purchase.'],
  ['approvals', '#main .card, #main .kpis', 'Approvals', 'Every purchase that needs a decision arrives here, for the person whose turn it is.'],
  ['home', '#tourBtn', 'Come back any time', 'Use Tour to replay this, or to have the current screen explained.'],
];
const PAGE = {
  home: [MAIN[0], ['home', '#waiting', 'Waiting for you', 'Only the items that need your action.']],
  boq: [['boq', '.steps', 'Three steps', 'Upload, check, then set the margin and create the project.'], ['boq', '#drop, #content .card', 'Upload or check', 'Flagged lines need a human look. Untick anything that should not be counted.']],
  costing: [['costing', '#content .kpis, #content .card', 'Headline figures', 'Estimates are labelled. Replace them with your own rates before quoting.'], ['costing', '[data-tab], #content .tbl-wrap, #content table', 'Lines and budgets', 'Edit any line, set buying limits, staff budget and market base rates.']],
  rules: [MAIN[5], MAIN[6], ['rules', '#rtabs', 'Standard norms', 'The default consumption figures, such as binding wire per tonne, are in the second tab.']],
  reconcile: [['reconcile', '#content .card', 'Norm against actual', 'Enter progress and actual use. Excess consumption is flagged.']],
  revisions: [['revisions', '#content .card', 'Changes to the BOQ', 'Upload a revised BOQ or add an extra item. Nothing is bought until it is approved.']],
  brand: [['brand', '[data-drop]', 'Make it yours', 'Drop your logo or brand book here. Colours and typeface are read for you.'], ['brand', '#bApply', 'Apply when happy', 'Check the preview first. You can restore the original theme at any time.']],
  schedule: [['schedule', '#scProj', 'One project at a time', 'Pick the project. Its duration and start date drive every plan.'], ['schedule', '[data-sc=docs]', 'Documents first', 'Add BOQ, contract, drawings and specifications.'],
    ['schedule', '[data-sc=sched]', 'Check the draft', 'Correct dates and links, then freeze the baseline.'], ['schedule', '[data-sc=man]', 'Plan material and people', 'Monthly quantities, manpower and work orders follow the schedule.']],
  clientbill: [['clientbill', '#content .card', 'Bill your client', 'Enter work done at site and raise the running bill.'], ['clientbill', '#bDrop', 'Or upload your own bill', 'Your Excel bill is checked against the BOQ before you record it.']],
};
const now = () => location.hash.replace(/^#\/?/, '').split(/[/?]/)[0];
const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

let steps = [];
let at = 0;
let run = null;                                    // this drawing; a newer one replaces it
let offered = null;

/** The first place on the page that is there and can be seen; a page takes a moment to load. */
async function look(screen, css, mine) {
  for (const until = Date.now() + 5000; run === mine && Date.now() < until; await wait(80)) {
    if (now() !== screen) continue;
    if (isPreview(screen)) { const r = await inPreview(css); if (r) return { rect: () => r }; continue; }
    if (document.querySelector('#main > .loading')) continue;
    const node = css.split(',').map((s) => document.querySelector(s.trim())).find((n) => n && n.offsetParent !== null);
    if (node) return { node, rect: () => node.getBoundingClientRect() };
  }
  return null;
}

async function show() {
  const mine = {};
  run = mine;
  const [screen, css, title, text] = steps[at];
  if (now() !== screen) location.hash = `#/${screen}`;
  const part = (id) => document.getElementById(id) ?? document.body.appendChild(h('div', { id }));
  part('tourShade');
  const menu = css.startsWith('#side');
  if (sideMenu.auto()) { if (menu) sideMenu.open(); else sideMenu.close(); }
  const found = await look(screen, css, mine);
  if (run !== mine) return;
  if (found?.node && !found.node.closest('#side,#top')) { found.node.scrollIntoView({ block: 'start' }); scrollBy(0, -76); }
  await wait(menu ? 230 : 30);
  if (run !== mine) return;
  const [hole, box] = [part('tourHole'), part('tourBox')];
  box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-label', title);
  const next = h('button.btn.em', { type: 'button', onclick: () => go(1) }, at === steps.length - 1 ? 'Finish' : 'Next');
  box.replaceChildren(h('small', null, `Step ${at + 1} of ${steps.length}`), h('h3', null, title), h('p', null, text),
    h('div.row', null, h('button.btn.ghost', { type: 'button', onclick: end }, 'End tour'), h('span'), at > 0 && h('button.btn', { type: 'button', onclick: () => go(-1) }, 'Back'), next));
  const middle = { left: innerWidth / 2, top: innerHeight / 2, width: 0, height: 0 };
  const r = found?.rect() ?? middle;
  const top = Math.max(4, r.top - 6);
  const left = Math.max(4, r.left - 6);
  const height = Math.max(0, Math.min(r.height + 12, innerHeight * 0.62, innerHeight - top - 4));
  const width = Math.max(0, Math.min(r.width + 12, innerWidth - left - 4));
  Object.assign(hole.style, { left: `${left}px`, top: `${top}px`, width: `${width}px`, height: `${height}px` });
  const own = Math.min(340, innerWidth - 24);
  box.style.width = `${own}px`;
  const tall = box.offsetHeight;
  let x = Math.min(Math.max(12, left), innerWidth - own - 12);
  let y = top + height + 12;
  if (y + tall > innerHeight - 8) {
    if (top - tall - 12 > 8) y = top - tall - 12;
    else { y = Math.max(8, innerHeight - tall - 12); x = left + width + own + 16 < innerWidth ? left + width + 12 : innerWidth - own - 12; }
  }
  Object.assign(box.style, { left: `${x}px`, top: `${y}px` });
  next.focus({ preventScroll: true });
}
function go(by) {
  if (at + by < 0) return;
  if (at + by >= steps.length) { end(); return; }
  at += by;
  show();
}
function end() {
  run = null;
  steps = [];
  ['tourHole', 'tourBox', 'tourShade'].forEach((id) => document.getElementById(id)?.remove());
  sideMenu.hold(false);
  if (sideMenu.auto()) sideMenu.close();
}
/** `may(id)`: can this person open that screen? Steps on others are left out. */
function start(kind, may) {
  const screen = now();
  const all = kind === 'main' ? MAIN : PAGE[screen] ?? [[screen, '#main .pagehead', 'This screen', 'Use the main button at the top right to act, and the filters to narrow the list.']];
  steps = all.filter(([id]) => id === screen || may(id));
  if (!steps.length) return;
  withdraw();
  keep.set('toured', true);
  at = 0;
  sideMenu.hold(true);
  show();
}
const withdraw = () => { clearTimeout(offered); document.getElementById('tourOffer')?.remove(); };
/** Once, for somebody new. */
function offer(may) {
  withdraw();
  if (keep.get('toured')) return;
  offered = setTimeout(() => {
    if (run || document.getElementById('tourOffer') || !document.getElementById('side')) return;
    document.body.append(h('div', { id: 'tourOffer', role: 'dialog', 'aria-label': 'Tour offer' }, h('b', null, 'New here?'), h('p', null, 'A two minute tour shows how a BOQ becomes a purchase order.'),
      h('div.acts', null, h('button.btn.em', { type: 'button', onclick: () => start('main', may) }, 'Start the tour'), h('button.btn.ghost', { type: 'button', onclick: () => { keep.set('toured', true); withdraw(); } }, 'Not now'))));
  }, 500);
}
export const tour = { start, end, offer, stop() { end(); withdraw(); } };

document.addEventListener('keydown', (e) => {
  if (!run) return;
  if (e.key === 'Escape') end();
  else if (e.key === 'ArrowRight') go(1);
  else if (e.key === 'ArrowLeft') go(-1);
  else if (e.key === 'Tab') {
    const all = [...document.querySelectorAll('#tourBox button')];
    if (!all.length) return;
    e.preventDefault();
    all[(all.indexOf(document.activeElement) + (e.shiftKey ? -1 : 1) + all.length) % all.length].focus();
  }
});
window.addEventListener('resize', () => { if (run) show(); });

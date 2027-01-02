/* The side menu of the final design: out of the way until the mouse comes to the left edge,
 * with a search box, groups that fold, and "Keep open" to fix it on the screen. */
import { keep } from './keep.js';
import { h } from './ui.js';

const OPEN_FIRST = new Set(['Overview', 'Cost & Control']);
const wide = () => innerWidth > 900;
const auto = () => document.body.classList.contains('nav-auto');
const side = () => document.getElementById('side');
let closing = null;
let held = false;                                  // the tour moves the menu itself

const still = () => { clearTimeout(closing); closing = null; };
function set(open) {
  still();
  const s = side();
  if (!s) return;
  s.classList.toggle('open', open);
  document.getElementById('menuBtn')?.setAttribute('aria-expanded', String(open));
  if (!open && s.contains(document.activeElement)) document.activeElement.blur();
}
export const sideMenu = {
  open: () => set(true),
  close: () => set(false),
  toggle: () => set(!side()?.classList.contains('open')),
  hold(on) { held = on; },
  auto: () => !wide() || auto(),
};

function pin() {
  const button = h('button', { id: 'pinBtn', type: 'button', onclick: () => { keep.set('pin', !keep.get('pin')); apply(); set(false); } });
  const apply = () => {
    const fixed = Boolean(keep.get('pin'));
    document.body.classList.toggle('nav-auto', !fixed);
    button.textContent = fixed ? 'Hide' : 'Keep open';
    button.title = fixed ? 'Hide the menu until you need it' : 'Keep the menu on screen';
    button.setAttribute('aria-pressed', String(fixed));
  };
  apply();
  return button;
}

/** `groups`: [name, links][]. `folds` is false for a short menu, which is shown whole. */
export function buildMenu(brand, groups, foot, folds) {
  const parts = groups.map(([name, links]) => {
    const button = h('button', { type: 'button' }, h('span', null, name), h('i', { 'aria-hidden': 'true' }));
    const part = { name, links, button, head: h('h2', null, button) };
    part.show = (on) => { links.forEach((a) => { a.hidden = !on; }); button.setAttribute('aria-expanded', String(on)); };
    part.usual = () => !folds || links.some((a) => a.classList.contains('on')) || (keep.get('nav')?.[name] ?? OPEN_FIRST.has(name));
    button.addEventListener('click', () => { const on = button.getAttribute('aria-expanded') !== 'true'; keep.set('nav', { ...keep.get('nav'), [name]: on }); part.show(on); });
    return part;
  });
  const find = h('input.find', { type: 'search', placeholder: 'Find a screen', 'aria-label': 'Find a screen' });
  const sort = () => {
    const wanted = find.value.trim().toLowerCase();
    for (const part of parts) {
      if (!wanted) { part.head.hidden = false; part.show(part.usual()); continue; }
      part.links.forEach((a) => { a.hidden = !a.textContent.toLowerCase().includes(wanted); });
      part.head.hidden = part.links.every((a) => a.hidden);
    }
  };
  find.addEventListener('input', sort);
  find.addEventListener('keydown', (e) => { if (e.key === 'Enter') parts.flatMap((p) => p.links).find((a) => !a.hidden)?.click(); });
  const nav = h('nav', { id: 'side', 'aria-label': 'Main menu', onfocusin: () => { if (wide() && auto() && !held) set(true); } },
    h('div.brand', null, brand, pin()), h('div.nav', null, find, parts.map((p) => [p.head, p.links])), foot);
  nav.addEventListener('click', (e) => { if (e.target.closest('.nav a')) { find.value = ''; set(false); } });
  // A frame on the page keeps the mouse to itself, so leaving the menu is noticed here too.
  nav.addEventListener('mouseleave', (e) => { if (wide() && auto() && !held && e.clientX > 20 && !(document.activeElement === find && find.value)) closing ??= setTimeout(() => set(false), 180); });
  nav.addEventListener('mouseenter', still);
  /** After a page change: the group of the page is open. */
  nav.sort = sort;
  return nav;
}
export const edge = () => h('button', { id: 'edgeTab', type: 'button', 'aria-label': 'Open menu', tabIndex: -1, onclick: (e) => { e.stopPropagation(); set(true); } });

document.addEventListener('mousemove', (e) => {
  const s = side();
  if (!s || held || !wide() || !auto()) return;
  if (e.clientX <= 14 && e.clientY > 58) { set(true); return; }
  if (!s.classList.contains('open')) return;
  const typing = document.activeElement?.classList.contains('find') && document.activeElement.value;
  if (e.clientX > s.offsetWidth + 16 && !typing) closing ??= setTimeout(() => set(false), 180); else still();
});
/* A quick move past the left border of the window still opens it. */
document.addEventListener('mouseout', (e) => { if (side() && !held && wide() && auto() && !e.relatedTarget && e.clientX <= 20) set(true); });
document.addEventListener('click', (e) => { if (!held && sideMenu.auto() && side()?.classList.contains('open') && !e.target.closest('#side,#menuBtn,#edgeTab,#tourBox')) set(false); });
document.addEventListener('keydown', (e) => {
  if (!side() || held) return;
  if (e.key === 'Escape' && sideMenu.auto()) set(false);
  else if (e.key === '/' && !e.ctrlKey && !e.metaKey && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && !document.querySelector('dialog[open]')) { e.preventDefault(); set(true); side().querySelector('.find').focus(); }
});

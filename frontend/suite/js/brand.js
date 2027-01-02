/* The company's own look: its colours, typeface, name and logo on every page after sign-in.
 * It comes from the back end each time and is never kept in the browser, so the sign-in
 * page, which cannot know the company yet, always has the original look. */
import { PAL } from './charts.js';
import { h } from './ui.js';

export const ORIGINAL = { display_name: null, primary_colour: '#0B2A4A', accent_colour: '#0E9F6E', typeface: 'Inter', logo: null };
export const TYPEFACES = ['Inter', 'Poppins', 'Montserrat', 'Roboto', 'Open Sans', 'Lato', 'Nunito', 'Raleway', 'Work Sans', 'Source Sans 3', 'DM Sans', 'Manrope', 'Mulish', 'Barlow', 'IBM Plex Sans', 'Merriweather', 'Playfair Display', 'Noto Sans'];
const NAME = 'GoXL';

/* ---------- colour arithmetic, the final design's own ---------- */
export const rgb = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
export const hex = (c) => `#${c.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('').toUpperCase()}`;
export const mix = (a, b, t) => hex(rgb(a).map((v, i) => v + (rgb(b)[i] - v) * t));
export const lum = (c) => {
  const [r, g, b] = rgb(c).map((v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
/** Darker, step by step, until white text on it can be read. */
function readable(c, need) {
  let now = c;
  for (let n = 0; 1.05 / (lum(now) + 0.05) < need && n < 30; n += 1) now = mix(now, '#000000', 0.07);
  return now;
}
/** The two colours as the pages use them. */
export const shown = (brand) => ({ primary: readable(brand.primary_colour, 7.5), accent: readable(brand.accent_colour, 3.6) });

/* ---------- putting it on the page ---------- */
let brand = null;
const pal = { ...PAL };

export const fontOf = (typeface) => (typeface === 'Inter' ? 'Inter' : `'${typeface}',Inter`);
/** The other typefaces are only asked for when one of them is used. */
export function typefaces(doc = document) {
  if (!doc.getElementById('fonts')) doc.head.append(Object.assign(doc.createElement('link'), { id: 'fonts', rel: 'stylesheet', href: '/suite/vendor/fonts.css' }));
}

function colours() {
  const { primary: p, accent: a } = shown(brand);
  return { '--navy': p, '--navy-2': mix(p, '#FFFFFF', 0.08), '--navy-3': mix(p, '#FFFFFF', 0.17), '--navy-end': mix(p, '#000000', 0.24),
    '--em': a, '--em-d': mix(a, '#000000', 0.2), '--em-l': mix(a, '#FFFFFF', 0.9), '--em-rgb': rgb(a).join(','), '--font': fontOf(brand.typeface) };
}

/** The company's mark: its logo, or the first letter of its name. */
export const logo = (of = brand) => (of?.logo ? h('div.logo.pic', null, h('img', { src: of.logo, alt: `${of.display_name ?? 'Company'} logo` }))
  : h('div.logo', null, [...(of?.display_name ?? NAME)][0].toUpperCase()));
export const nameOf = (of = brand) => of?.display_name ?? NAME;

/** Use this brand from now on; null is the original look. */
export function apply(next) {
  brand = next;
  const root = document.documentElement;
  ['--navy', '--navy-2', '--navy-3', '--navy-end', '--em', '--em-d', '--em-l', '--em-rgb', '--font'].forEach((v) => root.style.removeProperty(v));
  root.classList.toggle('branded', Boolean(brand));
  Object.assign(PAL, pal);
  if (brand) {
    const set = colours();
    Object.entries(set).forEach(([k, v]) => root.style.setProperty(k, v));
    if (brand.typeface !== 'Inter') typefaces();
    Object.assign(PAL, { navy: set['--navy'], navy2: set['--navy-3'], em: set['--em'], em2: mix(set['--em'], '#FFFFFF', 0.4) });
  }
  document.querySelector('#side .logo')?.replaceWith(logo());
  const name = document.querySelector('#side .brand b');
  if (name) name.textContent = nameOf();
  document.getElementById('printHead')?.remove();
  if (brand?.logo || brand?.display_name) {
    document.body.prepend(h('div', { id: 'printHead' }, brand.logo && h('img', { src: brand.logo, alt: '' }), h('b', null, brand.display_name ?? '')));
  }
  document.querySelectorAll('#main iframe').forEach(dress);
}

/** Material Master and the Notification Center are pages of their own, shown inside this one.
 * A preview's frame is closed to us and keeps the design's look. */
function dress(frame) {
  const inside = frame.contentDocument;
  if (!brand || !inside?.body) return;
  Object.entries(colours()).forEach(([k, v]) => inside.documentElement.style.setProperty(k, v));
  if (brand.typeface !== 'Inter') typefaces(inside);
  inside.body.style.fontFamily = `${fontOf(brand.typeface)},system-ui,sans-serif`;
}
document.addEventListener('load', (e) => { if (e.target.localName === 'iframe') dress(e.target); }, true);

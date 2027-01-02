/* How this person likes the screen: the menu pinned or not, its open groups, the tour seen.
 * Nothing about the company or its data is ever kept in the browser. */
const here = new Map();
export const keep = {
  get(name) {
    if (here.has(name)) return here.get(name);
    try { return JSON.parse(localStorage.getItem(`goxl.${name}`)); } catch { return null; }
  },
  set(name, value) {
    here.set(name, value);
    try { localStorage.setItem(`goxl.${name}`, JSON.stringify(value)); } catch { /* for this page only */ }
  },
};

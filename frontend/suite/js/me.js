/* Who is signed in and what they may do. It only decides what is offered: the back end
 * checks every request again. */
import { get } from './api.js';

/** The project chosen in the top bar: kept for this page only, never in the browser. */
export const view = { project: null };
/* `recovery`: the approved Super Admin recovery that names this person, if there is one. */
export const me = { access: null, capabilities: new Set(), recovery: null };
export const can = (...permissions) => permissions.some((p) => me.access.permissions.includes(p));
export const has = (capability) => me.capabilities.has(capability);
export const isRole = (code) => me.access.roles.some((r) => r.code === code);

/** What kind of business each project is, and its code, by its id. */
export const models = new Map();
export const codes = new Map();
/* The names two screens go by in a kind of business. The final design's own. */
const NAMES = {
  manufacturing_capex: { tender: 'Capex Approval & Plan', setup: 'Capex Package Setup' },
  other: { tender: 'Contract & Project Plan', setup: 'Project Setup' },
};
/** A screen's name for the project in the top bar, or for all of them when they are alike. */
export function called(screen, name) {
  const inView = view.project ? [models.get(view.project)] : [...new Set(models.values())];
  return (inView.length === 1 && NAMES[inView[0]]?.[screen]) || name;
}

export async function readMe() {
  const access = await get('me/access');
  const licensed = access.org_kind === 'platform' ? { capabilities: [] } : await get('me/capabilities');
  const recovery = access.org_kind === 'buyer' ? await get('access/recovery-cases/mine').catch(() => null) : null;
  me.access = access;
  me.recovery = recovery;
  me.capabilities = new Set(licensed.capabilities);
}

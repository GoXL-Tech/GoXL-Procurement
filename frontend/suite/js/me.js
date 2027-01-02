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

export async function readMe() {
  const access = await get('me/access');
  const licensed = access.org_kind === 'platform' ? { capabilities: [] } : await get('me/capabilities');
  const recovery = access.org_kind === 'buyer' ? await get('access/recovery-cases/mine').catch(() => null) : null;
  me.access = access;
  me.recovery = recovery;
  me.capabilities = new Set(licensed.capabilities);
}

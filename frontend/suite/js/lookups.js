/* Names for the ids the back end sends, and the choices for drop-downs. Read once and kept
 * until the next change. A list this person may not read is simply empty: the page then
 * shows no name, never the bare id and never a guess. */
import { get } from './api.js';

let kept = new Map();
export const forget = () => { kept = new Map(); };

function once(key, read) {
  if (!kept.has(key)) kept.set(key, read().catch(() => []));
  return kept.get(key);
}

const every = async (path) => {               // the catalogues are paged by code
  const all = [];
  let cursor = {};
  for (let page = 0; page < 20; page += 1) {
    const found = await get(path, { limit: 200, ...cursor });
    all.push(...found.items);
    if (!found.next) break;
    cursor = found.next;
  }
  return all;
};

/** The names of the projects a person works on, by their code; every other field is at `projects/{id}`. */
export const projects = () => once('projects', () => get('projects/mine').then((all) => [...all].sort((a, b) => a.code.localeCompare(b.code))));
export const materials = () => once('materials', () => every('materials/items'));
export const services = () => once('services', () => every('services/items'));
export const stores = () => once('stores', () => get('inventory/stores'));
export const roles = () => once('roles', () => get('access/roles'));
export const vendors = () => once('vendors', () => get('vendors/relationships'));
export const vendorOptions = () => once('vendorOptions', () => get('vendors/form-options'));
export const lines = (project) =>
  once(`lines:${project}`, () => get(`materials/projects/${project}/items`));
export const departments = (project) =>
  projects().then((all) => all.find((p) => p.id === project)?.departments ?? []);
const allDepartments = () => projects().then((all) => all.flatMap((p) => p.departments));

/** Everyone by name: the accounts list for those who may read it, else the project teams. */
export const people = () => once('people', async () => {
  try {
    return await get('access/users');
  } catch {
    const teams = await Promise.all((await projects()).slice(0, 30)
      .map((p) => get(`project-teams/${p.id}`).catch(() => ({ members: [] }))));
    return [...new Map(teams.flatMap((t) => t.members).map((m) => [m.user_id, m])).values()];
  }
});

const index = (rows, id, name) => new Map(rows.map((r) => [r[id], name(r)]));
const PERSON = /(_by|_user_id|^actor|^on_behalf_of|^user_id)$/;

/** id -> name for the kinds of id found in `data`. */
export async function names(data) {
  const wanted = new Set();
  const walk = (value) => {
    if (Array.isArray(value)) value.forEach(walk);
    else if (value && typeof value === 'object') {
      for (const [k, v] of Object.entries(value)) {
        if (typeof v === 'string') {
          if (k.endsWith('project_id')) wanted.add('project');
          else if (k.endsWith('vendor_org_id')) wanted.add('vendor');
          else if (k.endsWith('store_id')) wanted.add('store');
          else if (k === 'department_id') wanted.add('department');
          else if (PERSON.test(k)) wanted.add('person');
        } else walk(v);
      }
    }
  };
  walk(data);
  const found = await Promise.all([
    wanted.has('project') && projects().then((r) => index(r, 'id', (p) => p.code)),
    wanted.has('vendor') && vendors().then((r) => index(r, 'vendor_org_id', (v) => v.vendor_name)),
    wanted.has('store') && stores().then((r) => index(r, 'id', (s) => s.name)),
    wanted.has('department') && allDepartments().then((r) => index(r, 'id', (d) => d.name)),
    wanted.has('person') && people().then((r) => index(r, 'user_id', (u) => u.full_name)),
  ]);
  return new Map(found.filter(Boolean).flatMap((m) => [...m]));
}

const choices = (rows, value, label) => rows.map((r) => [r[value], label(r)]);
export const pick = {
  projects: async () => choices(await projects(), 'id', (p) => `${p.code} · ${p.name}`),
  vendors: async () => choices((await vendors()).filter((v) => v.status === 'approved'),
    'vendor_org_id', (v) => [v.vendor_name, v.city].filter(Boolean).join(' · ')),
  materials: async () => choices((await materials()).filter((m) => m.status === 'active'),
    'id', (m) => `${m.item_code} · ${m.description} (${m.uom})`),
  services: async () => choices((await services()).filter((m) => m.status === 'active'),
    'id', (m) => `${m.service_code} · ${m.title} (${m.unit})`),
  stores: async (project) => choices((await stores())
    .filter((s) => s.active && (!project || s.project_id === project)),
  'id', (s) => `${s.project_code} · ${s.name}`),
  people: async () => choices((await people()).filter((u) => u.status === 'active'),
    'user_id', (u) => u.full_name),
  roles: async () => choices(await roles(), 'code', (r) => r.name),
  departments: async (project) => choices(project ? await departments(project)
    : await allDepartments(), 'id', (d) => d.name),
};

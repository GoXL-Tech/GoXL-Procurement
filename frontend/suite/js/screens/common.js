/* Small things several screens share. */
import { get } from '../api.js';
import { filters, h, loaded, muted } from '../ui.js';
import { pick, projects } from '../lookups.js';
import { today } from '../format.js';

export const PRIORITY = ['critical', 'urgent', 'normal'];
export const MODES = [['neft', 'NEFT'], ['rtgs', 'RTGS'], ['imps', 'IMPS'], ['upi', 'UPI'], ['cheque', 'Cheque'], ['demand_draft', 'Demand draft']];
export const MODELS = [['epc', 'EPC'], ['civil_infrastructure', 'Civil & infrastructure'], ['manufacturing_capex', 'Manufacturing CAPEX'], ['other', 'Other']];

export const projectField = (more = {}) => ({ name: 'project_id', label: 'Project', type: 'select', options: pick.projects, required: true, ...more });
export const vendorField = (more = {}) => ({ name: 'vendor_org_id', label: 'Vendor', type: 'select', options: pick.vendors, required: true, ...more });
export const departmentField = (more = {}) => ({ name: 'department_id', label: 'Department', type: 'select', depends: 'project_id', options: (v) => pick.departments(v.project_id), ...more });
export const storeField = (more = {}) => ({ name: 'store_id', label: 'Store', type: 'select', depends: 'project_id', options: (v) => pick.stores(v.project_id), ...more });
export const reason = (required = true, text = 'Reason') => ({ name: 'reason', label: text, type: 'area', required });
export const payFields = () => [
  { name: 'paid_on', label: 'Paid on', type: 'date', required: true, value: today() },
  { name: 'mode', label: 'Mode', type: 'select', options: MODES, required: true },
  { name: 'utr', label: 'UTR / reference' },
];

/** A page about one project: a chooser at the top, the first project when none is chosen. */
export function forProject(route, draw) {
  return loaded(async () => {
    const all = await projects();
    if (!all.length) return muted('No project here yet, or none you may see.');
    const id = route.params.get('project') ?? all[0].id;
    const chooser = filters(route, [['project', 'Project', pick.projects]]);
    if (!route.params.get('project')) {
      setTimeout(() => { const s = chooser.querySelector('select'); if (s) s.options[0].text = `${all[0].code} · ${all[0].name}`; });
    }
    return [chooser, loaded(() => draw(all.find((p) => p.id === id) ?? all[0]))];
  });
}
export const back = (text, href) => h('a.btn', { href }, `← ${text}`);
export const opt = (rows, value = 'code', name = 'name') => rows.map((r) => [r[value], r[name]]);

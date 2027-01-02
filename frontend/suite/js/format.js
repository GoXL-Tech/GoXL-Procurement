/* How a value from the back end reads on the page. The field's own name says what it is:
 * `_paise` is money, `_bp` hundredths of a percent, `_at` a moment, and so on. */

export const NOTHING = '—';

const WORDS = {
  gst: 'GST', gstin: 'GSTIN', pan: 'PAN', cin: 'CIN', hsn: 'HSN', sac: 'SAC', rfq: 'RFQ', rfqs: 'RFQs',
  po: 'PO', pos: 'POs', grn: 'GRN', grns: 'GRNs', capex: 'CAPEX', boq: 'BOQ', tds: 'TDS', utr: 'UTR', itc: 'ITC',
  ld: 'LD', uom: 'Unit', id: 'ID', ra: 'RA', lr: 'LR', l1: 'L1', ceo: 'CEO', ai: 'AI', qty: 'quantity',
  fy: 'financial year', gstr1: 'GSTR-1', gstr3b: 'GSTR-3B', gstr2b: 'GSTR-2B', wpi: 'WPI', ifsc: 'IFSC',
  epc: 'EPC', csv: 'CSV', slm: 'SLM', wdv: 'WDV', upi: 'UPI', neft: 'NEFT', rtgs: 'RTGS',
  imps: 'IMPS', arn: 'ARN', sms: 'SMS', ok: 'OK',
};
const UNITS = /_(paise|bp|pct|at|on|id|percent)$/;

export function human(text) {
  const words = String(text).replaceAll('.', ' ').split(/[_\s]+/).filter(Boolean)
    .map((w) => WORDS[w.toLowerCase()] ?? w);
  const line = words.join(' ');
  return line.charAt(0).toUpperCase() + line.slice(1);
}
/** A column or field name without its unit: `total_paise` reads "Total". */
export function label(key) {
  if (key === 'bills_overdue_paise') return 'Bills overdue, value';
  const bare = String(key).replace(/_org_id$/, '').replace(/_user_id$/, '');
  return human(bare.replace(UNITS, '') || bare);
}

const inr = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2, minimumFractionDigits: 0 });
export function money(paise) {
  if (paise === null || paise === undefined) return NOTHING;
  const p = Number(paise);
  const two = p % 100 ? { minimumFractionDigits: 2 } : {};
  return `${p < 0 ? '−' : ''}₹${Math.abs(p / 100).toLocaleString('en-IN', { maximumFractionDigits: 2, ...two })}`;
}
const two = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
/** Large amounts as people say them, for the boxes at the top. */
export function short(paise) {
  if (paise === null || paise === undefined) return NOTHING;
  const rupees = Math.abs(Number(paise)) / 100;
  const sign = Number(paise) < 0 ? '−' : '';
  if (rupees >= 1e7) return `${sign}₹${two.format(rupees / 1e7)} Cr`;
  if (rupees >= 1e5) return `${sign}₹${two.format(rupees / 1e5)} L`;
  return money(paise);
}
export function number(text) {
  const s = String(text);
  if (!/^-?\d+(\.\d+)?$/.test(s)) return s;
  const [whole, part = ''] = s.split('.');
  const kept = part.replace(/0+$/, '');
  return Number(whole).toLocaleString('en-IN').replace(/^0$/, s.startsWith('-') && kept ? '-0' : '0')
    + (kept ? `.${kept}` : '');
}

const DAY = { day: '2-digit', month: 'short', year: 'numeric' };
export function date(text) {
  if (!text) return NOTHING;
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    return new Date(`${text}T00:00:00Z`).toLocaleDateString('en-GB', { ...DAY, timeZone: 'UTC' });
  }
  return new Date(text).toLocaleString('en-GB', {
    ...DAY, hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata',
  });
}
export const month = (text) => new Date(`${text}-01T00:00:00Z`)
  .toLocaleDateString('en-GB', { month: 'short', year: '2-digit', timeZone: 'UTC' });

const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const isId = (v) => typeof v === 'string' && ID.test(v);
export const STATE = /(^|_)(status|decision|review|risk|priority|kind|quality|mode|ladder|outcome|stage|direction|type|anchor|technical_compliance|project_role|role|bank_match|business_model|channel|source|method|action)$/;

/** `names` maps ids to names; an id without a name is not shown. */
export function value(key, v, names = new Map()) {
  if (v === null || v === undefined || v === '') return NOTHING;
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  if (isId(v)) return names.get(v) ?? NOTHING;
  if (/_paise$/.test(key)) return money(v);
  if (/_bp$/.test(key)) return `${number((Number(v) / 100).toFixed(2))}%`;
  if (/_pct$/.test(key)) return `${number(v)}%`;
  if (Array.isArray(v)) {
    return v.length ? v.map((x) => value(key, x, names)).join(', ') : NOTHING;
  }
  if (typeof v === 'string' && /^\d{4}-\d{2}-\d{2}(T.*)?$/.test(v)) return date(v);
  if (typeof v === 'string' && /^\d{4}-\d{2}$/.test(v)) return month(v);
  if (typeof v === 'number') return /year|since$/.test(key) ? String(v) : v.toLocaleString('en-IN');
  if (/(qty|quantity|balance|allocated|called_off|assigned|pool|taken|ordered|received|awaiting_delivery|cancelled|billed|stock_on_hand|score)$/.test(key)) return number(v);
  if (typeof v === 'string' && /^[a-z0-9]+([_.][a-z0-9]+)*$/.test(v)
    && (STATE.test(key) || v.includes('_'))) return human(v);
  return String(v);
}

const GOOD = /^(approved|active|paid|released|verified|matched|accepted|passed|completed|finalised|acknowledged|ok|full|full_received|open|in_use|sent|done|compliant|requisition_raised|confirmed|current|not_due)$/;
const BAD = /^(rejected|blacklisted|mismatch|cancelled|failed|overdue|out|out_of_stock|critical|suspended|disposed|high|non_compliant|disabled|expired|over|returned|finished)$/;
export function tone(v) {
  const s = String(v).toLowerCase();
  return GOOD.test(s) ? 'good' : BAD.test(s) ? 'bad'
    : /pending|await|clarification|urgent|low|unmatched|partial|to_|idle|repair|invited|applied|requested|on_hold|not_verified|due_soon|submitted|certified|invoiced|in_finance/.test(s) ? 'wait' : 'plain';
}

/* ---------- what people type ---------- */

/** Rupees typed by a person, as whole paise, without ever becoming a fraction. */
export function toPaise(text) {
  const s = text.trim().replace(/^₹\s*/, '');
  if (!/^(\d+|\d{1,3}(,\d{2,3})*,\d{3})(\.\d{1,2})?$/.test(s)) {
    throw new Error('Type an amount in rupees, such as 72,000 or 72000.50.');
  }
  const [rupees, paise = ''] = s.replaceAll(',', '').split('.');
  const whole = Number(rupees + paise.padEnd(2, '0'));
  if (!Number.isSafeInteger(whole)) throw new Error('This amount is too large.');
  return whole;
}
export const fromPaise = (p) => (p === null || p === undefined ? ''
  : `${Math.trunc(p / 100)}${p % 100 ? `.${String(p % 100).padStart(2, '0')}` : ''}`);
export function toBp(text) {
  const s = text.trim().replace(/%$/, '').trim();
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(s)) throw new Error('Type a percentage, such as 18 or 2.5.');
  const [whole, part = ''] = s.split('.');
  return Number(whole + part.padEnd(2, '0'));
}
export const fromBp = (bp) => (bp === null || bp === undefined ? '' : String(bp / 100));
export function toQty(text) {
  const s = text.trim().replaceAll(',', '');
  if (!/^\d+(\.\d{1,4})?$/.test(s)) throw new Error('Type a number, such as 120 or 12.5.');
  return s;
}
const ONES = ['', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen'];
const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety'];
const below = (n) => [n > 99 && `${ONES[Math.floor(n / 100)]} hundred`, n % 100 < 20 ? ONES[n % 100] : `${TENS[Math.floor((n % 100) / 10)]} ${ONES[n % 10]}`.trim()].filter(Boolean).join(' ');
const whole = (n) => [[1e7, 'crore'], [1e5, 'lakh'], [1e3, 'thousand']].reduce((said, [size, name]) => { const part = Math.floor(n / size); n %= size; return part ? [...said, `${part > 999 ? whole(part) : below(part)} ${name}`] : said; }, []).concat(below(n) || []).join(' ');
/** An amount as a cheque or an order writes it: rupees in lakh and crore. */
export const inWords = (paise) => { const r = Math.floor(paise / 100); const p = Math.round(paise % 100); return `Rupees ${whole(r) || 'zero'}${p ? ` and ${below(p)} paise` : ''} only`; };
export const today = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' });

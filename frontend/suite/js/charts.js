/* Charts in the prototype's colours, drawn by Chart.js (kept in vendor/, no outside address).
 * Every chart also says its figures as text for a screen reader. */
import { short } from './format.js';

export const PAL = { navy: '#0B2A4A', navy2: '#1b4a7a', em: '#0E9F6E', em2: '#6ed1ac', amb: '#d98a0b', red: '#d64545', blue: '#2563eb', vio: '#6d4bd6', grey: '#aab6c5' };
const ring9 = () => [PAL.navy, PAL.em, PAL.amb, PAL.vio, PAL.blue, PAL.red, PAL.em2, PAL.grey, PAL.navy2];   // read each time: a company may have its own
const LINES = { color: '#eef1f5' };

const plain = (v) => Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });

/** sets: [{ name, values, color?, dash?, stack?, band?: 'high' then 'low', shaded between }]; color may be one per bar. min, max: where the figures' axis starts and ends; axis: its title. bare: plain figures on the axis. kind: bar | line | ring | across. money: values are paise. */
export function chart({ kind = 'bar', labels, sets, money = false, tall = false, format, legend, legendAt, cutout = '62%', min, max, axis, bare }) {
  const say = format ?? (money ? short : plain);
  const box = document.createElement('div');
  box.className = `chart${tall ? ' tall' : ''}`;
  if (kind === 'across' && !bare) box.style.height = `${Math.max(150, 46 + labels.length * (sets.length > 1 ? 44 : 32))}px`;
  const canvas = document.createElement('canvas');
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', labels.map((l, i) => `${l}: ${sets.map((s) => `${sets.length > 1 ? `${s.name} ` : ''}${s.values[i] === null || s.values[i] === undefined ? 'none' : say(s.values[i])}`).join(', ')}`).join('; '));
  box.append(canvas);
  const RING = ring9();
  const ring = kind === 'ring';
  const flat = kind === 'across';
  const band = (s) => (s.band ? { borderColor: 'transparent', backgroundColor: s.band === 'high' ? 'rgba(14,159,110,.15)' : 'transparent', pointRadius: 0, fill: s.band === 'high' ? '+1' : false } : null);
  const data = {
    labels,
    datasets: sets.map((s, n) => ({
      label: s.name ?? '',
      data: s.values.map((v) => (v === null || v === undefined ? null : Number(v))),
      ...(kind === 'line'
        ? { borderColor: s.color ?? RING[n], backgroundColor: `${s.color ?? RING[n]}1f`, borderWidth: 2.2, tension: 0.3, pointRadius: labels.length > 30 ? 0 : 3, fill: s.fill ?? sets.length === 1, borderDash: s.dash ? [6, 5] : undefined, spanGaps: true }
        : { backgroundColor: ring ? s.color ?? labels.map((_, i) => RING[i % RING.length]) : s.color ?? RING[n], borderRadius: ring ? 0 : 5, maxBarThickness: bare ? undefined : 54, stack: s.stack }),
      ...band(s),
      // A level to compare the bars with.
      ...(s.level ? { type: 'line', borderColor: s.color, backgroundColor: s.color, borderDash: [6, 5], borderWidth: 2, pointRadius: 0, fill: false, order: -1 } : null),
    })),
  };
  const figures = { beginAtZero: kind !== 'line' && min === undefined, min, max, title: { display: Boolean(axis), text: axis }, grid: LINES, border: { display: false }, ticks: { callback: (v) => (!bare && (Number.isInteger(v) || money || format) ? say(v).replace('.00 ', ' ') : plain(v)), maxTicksLimit: bare ? 11 : 6, precision: money || bare ? undefined : 0 } };
  const names = { grid: { display: false }, ticks: { autoSkip: !flat, maxRotation: 40 } };
  // Drawn once it is on the page: before that it has no size.
  const draw = (tries = 0) => {
    if (!window.Chart) return;
    if (!canvas.isConnected) { if (tries < 100) requestAnimationFrame(() => draw(tries + 1)); return; }
    window.Chart.defaults.font.family = `${getComputedStyle(document.documentElement).getPropertyValue('--font') || 'Inter'},system-ui,sans-serif`;
    window.Chart.defaults.font.size = 11.5;
    window.Chart.defaults.color = '#5b6b7c';
    const made = new window.Chart(canvas.getContext('2d'), {
      type: ring ? 'doughnut' : kind === 'line' ? 'line' : 'bar',
      data,
      options: {
        responsive: true, maintainAspectRatio: false, animation: { duration: matchMedia('(prefers-reduced-motion:reduce)').matches ? 0 : 350 },
        indexAxis: flat ? 'y' : 'x', cutout: ring ? cutout : undefined, interaction: { mode: ring ? 'nearest' : 'index', intersect: ring },
        plugins: {
          legend: { display: legend ?? (ring || sets.length > 1), position: legendAt ?? (ring ? 'right' : 'bottom'), labels: { boxWidth: 10, filter: (i) => ring || !sets[i.datasetIndex]?.band } },
          tooltip: { callbacks: { label: (x) => `${ring ? x.label : x.dataset.label ? `${x.dataset.label}` : ''}${ring || x.dataset.label ? ': ' : ''}${say(x.raw)}` } },
        },
        scales: ring ? undefined : flat ? { x: figures, y: names } : { y: figures, x: names },
      },
    });
    // The screen is replaced when the address changes; let go of the chart with it.
    const watch = new MutationObserver(() => { if (!canvas.isConnected) { made.destroy(); watch.disconnect(); } });
    watch.observe(document.getElementById('app'), { childList: true, subtree: true });
  };
  requestAnimationFrame(() => draw());
  return box;
}

import { number, useText } from './i18n';
import { pct, signed, type Currency, type Projection, type Signal } from './api';

export const FAN = { W: 520, H: 232, L: 62, R: 20, T: 15, B: 35 };

export const compactMoney = (value: number, currency: Currency) =>
  number(value, { style: 'currency', currency, currencyDisplay: 'narrowSymbol', maximumFractionDigits: 0 });

export function FanChart({ projection, currency = 'USD', rate }: { projection: Projection; currency?: Currency; rate?: number | null }) {
  const t = useText();
  const { W, H, L, R, T, B } = FAN;
  const factor = currency === 'HKD' && rate ? rate : 1;
  const start = projection.start * factor;
  const fan = projection.fan.map((p) => ({ day: p.day, median: p.median * factor, p05: p.p05 * factor, p25: p.p25 * factor, p75: p.p75 * factor, p95: p.p95 * factor }));
  const { horizon_days } = projection;
  const lo = Math.min(start, ...fan.flatMap((p) => [p.p05, p.p95]));
  const hi = Math.max(start, ...fan.flatMap((p) => [p.p05, p.p95]));
  const x = (d: number) => L + (d * (W - L - R)) / horizon_days;
  const y = (v: number) => T + ((hi - v) * (H - T - B)) / (hi - lo);
  const area = (upper: 'p05' | 'p25' | 'p75' | 'p95', lower: 'p05' | 'p25' | 'p75' | 'p95') =>
    fan.map((p) => `${x(p.day)},${y(p[upper])}`).join(' ') + ' ' +
    [...fan].reverse().map((p) => `${x(p.day)},${y(p[lower])}`).join(' ');
  return <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Monte Carlo projected portfolio value" className="report-plot">
    <text transform={`translate(13 ${H / 2}) rotate(-90)`} textAnchor="middle">{t('Projected value')}</text>
    {[lo, (lo + hi) / 2, hi].map((v) => <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--chart-grid)" />
      <text x={L - 8} y={y(v) + 4} textAnchor="end">{compactMoney(v, currency)}</text></g>)}
    <polygon points={area('p05', 'p95')} fill="rgba(64, 86, 126, .10)" />
    <polygon points={area('p25', 'p75')} fill="rgba(64, 86, 126, .22)" />
    <polyline fill="none" stroke="var(--action)" strokeWidth="2"
      points={fan.map((p) => `${x(p.day)},${y(p.median)}`).join(' ')} />
    <text x={L} y={H - 17}>{t('Today')}</text>
    <text x={W - R} y={H - 17} textAnchor="end">{t('1 year')}</text>
  </svg>;
}

export function ReturnHistogram({ projection }: { projection: Projection }) {
  const t = useText();
  const { W, H, L, R, T, B } = FAN;
  const { histogram, risk, annual } = projection;
  const edges = histogram.edges;
  const counts = histogram.counts;
  const lo = edges[0], hi = edges[edges.length - 1];
  const maxCount = Math.max(1, ...counts);
  const x = (v: number) => L + ((v - lo) * (W - L - R)) / (hi - lo);
  const y = (c: number) => T + ((maxCount - c) * (H - T - B)) / maxCount;
  const bw = (W - L - R) / counts.length;
  const anchor = (v: number) => (v - lo < (hi - lo) * .18 ? 'start' : hi - v < (hi - lo) * .18 ? 'end' : 'middle');
  const mark = (value: number, color: string, label: string) => {
    const px = x(value);
    return <g key={label}><line x1={px} x2={px} y1={T} y2={H - B} stroke={color} strokeWidth="1.5" strokeDasharray="4 3" />
      <text x={px} y={T - 3} textAnchor={anchor(value)} fontSize="10" fill={color}>{label}</text></g>;
  };
  return <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="One-year return distribution" className="report-plot">
    <text transform={`translate(13 ${H / 2}) rotate(-90)`} textAnchor="middle">{t('Frequency')}</text>
    <line x1={L} x2={W - R} y1={H - B} y2={H - B} stroke="var(--chart-grid)" />
    {counts.map((c, i) => <rect key={i} x={x(edges[i])} y={y(c)} width={bw} height={H - B - y(c)} fill="rgba(64, 86, 126, .5)" />)}
    {mark(-risk.var_95, 'var(--warning-ink)', t('Value at Risk (95%)'))}
    {mark(-risk.var_99, 'var(--water-rose)', t('Value at Risk (99%)'))}
    {mark(annual.mean, 'var(--water-green)', t('Mean'))}
    <text x={L} y={H - 17}>{pct(lo)}</text>
    {lo < 0 && hi > 0 && <text x={x(0)} y={H - 17} textAnchor="middle">{pct(0)}</text>}
    <text x={W - R} y={H - 17} textAnchor="end">{pct(hi)}</text>
  </svg>;
}

export function SignalBars({ signals }: { signals: Signal[] }) {
  const { W, H, L, R, T, B } = FAN;
  const n = Math.max(signals.length, 1);
  const rowH = (H - T - B) / n;
  const threshold = signals.find((s) => s.predicted !== null)?.threshold ?? .003;
  const predicted = signals.filter((s) => s.predicted !== null).map((s) => s.predicted as number);
  const maxAbs = Math.max(threshold * 1.2, ...predicted.map((v) => Math.abs(v) * 1.12), .004);
  const mid = L + (W - L - R) / 2;
  const x = (v: number) => mid + (v * (W - L - R) / 2) / maxAbs;
  const y = (i: number) => T + rowH * i + rowH / 2;
  const fill = (s: Signal) => s.predicted === null ? '#C6CDD6' : s.action === 'Buy' ? '#326850' : s.action === 'Sell' ? '#9C4557' : '#8A97A6';
  const bar = (s: Signal, i: number) => {
    if (s.predicted === null) {
      return <line x1={x(0) - 6} x2={x(0) + 6} y1={y(i)} y2={y(i)} stroke={fill(s)} strokeWidth="2" />;
    }
    const x0 = x(0), x1 = x(s.predicted);
    return <rect x={Math.min(x0, x1)} y={y(i) - rowH * .28} width={Math.abs(x1 - x0)} height={rowH * .56} rx="3" fill={fill(s)} />;
  };
  const mark = (v: number, label: string) => {
    const px = x(v);
    return <g key={label}><line x1={px} x2={px} y1={T} y2={H - B} stroke="var(--chart-grid)" strokeWidth="1.5" strokeDasharray="3 3" />
      <text x={px} y={T - 3} textAnchor="middle" fontSize="10">{label}</text></g>;
  };
  return <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Ridge predicted return by symbol" className="report-plot">
    <line x1={mid} x2={mid} y1={T} y2={H - B} stroke="var(--border)" />
    {mark(threshold, `+${pct(threshold, 1)}`)}
    {mark(-threshold, `-${pct(threshold, 1)}`)}
    {signals.map((s, i) => <g key={s.symbol}>
      {bar(s, i)}
      <text x={L - 8} y={y(i) + 4} textAnchor="end" fontSize="11" fontWeight="650">{s.symbol}</text>
      {s.predicted !== null && <text x={x(s.predicted) + (s.predicted >= 0 ? 5 : -5)} y={y(i) + 4}
        textAnchor={s.predicted >= 0 ? 'start' : 'end'} fontSize="10">{signed(s.predicted)}</text>}
    </g>)}
  </svg>;
}

import { Component, lazy, Suspense, useState, type CSSProperties, type ReactNode } from 'react';
import { useText } from './i18n';
import { colors, money, names, pct, signed, valuation, type AllocationRow, type Currency, type Portfolio } from './api';

const assetColor = (symbol: string) => colors[symbol] ?? '#657590';
export type Segment = { symbol: string; from: number; to: number; color: string };
const RingCanvas = lazy(() => import('./RingCanvas'));

export function WeightsTable({ rows, compact = false, showOutstanding = !compact }: {
  rows: AllocationRow[]; compact?: boolean; showOutstanding?: boolean;
}) {
  const t = useText();
  const hasTarget = rows.some((row) => row.target !== null);
  const preview = rows.some((row) => row.post_trade !== null);
  return <div className="table-wrap"><table className={compact ? 'compact allocation-table' : 'allocation-table'}>
    <thead><tr><th scope="col">{t('Asset')}</th><th scope="col">{t('Current')}</th>{showOutstanding && <th scope="col">{t('After open orders')}</th>}<th scope="col">{t('Target')}</th>
      {hasTarget && !compact && <><th scope="col">{t('Drift to target')}</th><th scope="col">{t('Band')}</th><th scope="col">{t('Target USD')}</th></>}
      {preview && <th scope="col">{t('Post-trade')}</th>}
    </tr></thead>
    <tbody>{rows.map((row) => <tr key={row.symbol}>
      <th scope="row"><i className="dot" style={{ '--asset': assetColor(row.symbol) } as CSSProperties} />{row.symbol}</th>
      <td>{pct(row.current)}</td>{showOutstanding && <td>{row.after_outstanding == null ? t('Unknown') : pct(row.after_outstanding)}</td>}<td>{row.target === null ? '—' : pct(row.target)}</td>
      {hasTarget && !compact && <><td>{row.gap === null ? '—' : signed(row.gap, 1).replace('%', ' pp')}</td>
        <td>{row.tolerance === null ? '—' : pct(row.tolerance)}</td>
        <td>{row.target_amount === null ? '—' : money(row.target_amount)}</td></>}
      {preview && <td>{row.post_trade === null ? '—' : pct(row.post_trade)}</td>}
    </tr>)}</tbody>
  </table></div>;
}

function FlatRing({ segments }: { segments: Segment[] }) {
  const stops = segments.map(({ symbol, from, to }) => `${assetColor(symbol)} ${from * 360}deg ${to * 360}deg`);
  return <div className="flat-ring" style={{ background: stops.length ? `conic-gradient(${stops.join(',')})` : '#E4EBF4' }} />;
}

class CanvasBoundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? this.props.fallback : this.props.children; }
}

function Ring({ rows, target, value, select }: { rows: AllocationRow[]; target: boolean; value: string; select: (s: string) => void }) {
  const t = useText();
  const segments: Segment[] = [];
  let cursor = 0;
  const pieces = rows.filter((row) => (target ? row.target ?? 0 : row.current) > 0);
  const total = pieces.reduce((sum, row) => sum + (target ? row.target ?? 0 : row.current), 0);
  for (const row of pieces) {
    const end = cursor + (target ? row.target ?? 0 : row.current) / total;
    segments.push({ symbol: row.symbol, from: cursor, to: end, color: assetColor(row.symbol) });
    cursor = end;
  }
  const fallback = <FlatRing segments={segments} />;
  const [webgl] = useState(() => {
    // The probe avoids trying to initialize Fiber in browsers without WebGL2.
    const context = document.createElement('canvas').getContext('webgl2');
    context?.getExtension('WEBGL_lose_context')?.loseContext();
    return Boolean(context);
  });
  return <div className="ring"><div className="ring-layer" aria-hidden="true">
    {webgl ? <CanvasBoundary fallback={fallback}>
      <Suspense fallback={fallback}><RingCanvas segments={segments} select={select} fallback={fallback} /></Suspense>
    </CanvasBoundary> : fallback}
  </div><div className="ring-value"><small>{t(target ? 'Target allocation' : 'Portfolio value')}</small>
    <strong>{value}</strong></div></div>;
}

export function Allocation({ portfolio, select, rebalance, busy, questionnaire, currency, analysis }: {
  portfolio: Portfolio; select: (symbol: string) => void; rebalance: () => void; busy: boolean; questionnaire: () => void; analysis: () => void; currency: Currency;
}) {
  const t = useText();
  const [target, setTarget] = useState(false);
  const [cash, setCash] = useState(false);
  const hasTarget = Boolean(portfolio.assessment);
  const showTarget = target && hasTarget;
  function choose(symbol: string) {
    setCash(symbol === 'USD');
    if (symbol !== 'USD') select(symbol);
  }
  const usd = portfolio.allocation.find((row) => row.symbol === 'USD');
  return <section className="panel allocation-panel" aria-labelledby="allocation-heading">
    <div className="panel-head"><div><h2 id="allocation-heading">{t('Allocation')}</h2><p>{t('Portfolio composition')}</p></div>
      <div className="segmented" aria-label="Allocation view">
        <button aria-pressed={!showTarget} onClick={() => setTarget(false)}>{t('Current')}</button>
        <button aria-pressed={showTarget} disabled={!hasTarget} onClick={() => setTarget(true)}>{t('Target')}</button>
      </div>
    </div>
    <Ring rows={portfolio.allocation} target={showTarget} value={valuation(portfolio.value, currency, portfolio.fx)} select={choose} />
    <div className="asset-legend" aria-label="Allocation details">
      {portfolio.allocation.map((row) => <button key={row.symbol} onClick={() => choose(row.symbol)}
        disabled={row.symbol !== 'USD' && !names[row.symbol] && row.target === null} aria-expanded={row.symbol === 'USD' ? cash : undefined}
        aria-label={row.symbol === 'USD' ? 'USD cash details' : `Show ${row.symbol} chart`}>
        <i className="dot" style={{ '--asset': assetColor(row.symbol) } as CSSProperties} />{row.symbol}
      </button>)}
    </div>
    {cash && <div className="cash-detail" role="status"><strong>USD cash · {money(portfolio.cash)}</strong>
      <span>Buying power {money(portfolio.buying_power)}{usd?.target !== null && usd?.target !== undefined ? ` · Target ${pct(usd.target)}` : ''}</span>
    </div>}
    <WeightsTable rows={portfolio.allocation} compact />
    {portfolio.fallback && <p className="inline-error">Cash fallback. {portfolio.fallback}</p>}
    <button className="primary allocation-action" disabled={busy} onClick={hasTarget ? rebalance : questionnaire}>
      {t(busy ? 'Checking allocation…' : hasTarget ? 'Review rebalance' : 'Start risk questionnaire')} <span aria-hidden="true">→</span>
    </button>
    <button className="secondary allocation-analysis-link" onClick={analysis}>
      Compare a custom allocation
    </button>
  </section>;
}

export function StackedWeights({ rows }: { rows: AllocationRow[] }) {
  return <div className="stacked-weights" role="img" aria-label="Current and target allocation composition. Exact figures in the following table.">
    {(['current', 'target'] as const).map((key) => <div key={key} className="stacked-row">
      <span>{key === 'current' ? 'Current' : 'Target'}</span>
      <div className="stack">{rows.filter((row) => (row[key] ?? 0) > 0).map((row) =>
        <div key={row.symbol} style={{ width: pct(row[key] ?? 0, 7), background: assetColor(row.symbol) }}
          title={`${row.symbol} · ${pct(row[key] ?? 0)}`}>{(row[key] ?? 0) >= .10 ? row.symbol : ''}</div>)}</div>
    </div>)}
  </div>;
}

import { useEffect, useState } from 'react';
import { number, useText } from './i18n';
import { StackedWeights, WeightsTable } from './Allocation';
import { api, dateHKT, messageOf, money, pct, returnText, signed, type Backtest, type RebalanceComparison, type ReportData, type Signal } from './api';
import { compactMoney, FanChart, ReturnHistogram, SignalBars } from './Projection';

const W = 520, H = 232, L = 62, R = 20, T = 15, B = 35;
type Line = { color: string; points: [number, number][] };
type Marker = { x: number; y: number; label: string; color: string };

export function Plot({ label, lines, markers = [], xLabels, xMin = 0, xMax, xTitle, yTitle }: {
  label: string; lines: Line[]; markers?: Marker[]; xLabels: [string, string];
  xMin?: number; xMax: number; xTitle?: string; yTitle: string;
}) {
  const all = [...lines.flatMap((line) => line.points.map((point) => point[1])), ...markers.map((point) => point.y)];
  const bottom = Math.min(0, ...all);
  const top = Math.max(0, ...all);
  const yMax = top === bottom ? bottom + .01 : top;
  const x = (v: number) => L + (v - xMin) * (W - L - R) / Math.max(xMax - xMin, 1e-7);
  const y = (v: number) => T + (yMax - v) * (H - T - B) / (yMax - bottom);
  return <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} className="report-plot">
    <text transform={`translate(13 ${H / 2}) rotate(-90)`} textAnchor="middle">{yTitle}</text>
    {Array.from({ length: 5 }, (_, i) => bottom + (yMax - bottom) * i / 4).map((value, i) => <g key={i}>
      <line x1={L} x2={W - R} y1={y(value)} y2={y(value)} stroke="var(--chart-grid)" />
      <text x={L - 8} y={y(value) + 4} textAnchor="end">{pct(value)}</text>
    </g>)}
    {lines.map((line) => <polyline key={line.color} fill="none" stroke={line.color} strokeWidth="2"
      points={line.points.map(([vx, vy]) => `${x(vx)},${y(vy)}`).join(' ')} />)}
    {markers.map((point) => <circle key={point.label} cx={x(point.x)} cy={y(point.y)} r="5.5" fill={point.color} stroke="white" strokeWidth="1.5">
      <title>{point.label} · {pct(point.x)} volatility · {pct(point.y)} return</title>
    </circle>)}
    <text x={L} y={H - 17}>{xLabels[0]}</text><text x={W - R} y={H - 17} textAnchor="end">{xLabels[1]}</text>
    {xTitle && <text x={(W + L - R) / 2} y={H - 4} textAnchor="middle">{xTitle}</text>}
  </svg>;
}

function BacktestLegend() {
  return <div className="plot-legend">
    <span><i className="dot" style={{ background: 'var(--action)' }} />Portfolio</span>
    <span><i className="dot" style={{ background: 'var(--research-benchmark)' }} />Fixed-weight benchmark</span>
  </div>;
}

function StrategyComparison({ model }: { model: Backtest }) {
  return <div className="table-wrap"><table>
    <thead><tr><th scope="col">Held-out metric</th><th scope="col">Ridge</th><th scope="col">Baseline</th></tr></thead>
    <tbody>
      <tr><th scope="row">MAE</th><td>{pct(model.mae, 2)}</td><td>{pct(model.zero_mae, 2)} · 0% forecast</td></tr>
      <tr><th scope="row">Directional accuracy</th><td>{pct(model.direction)}</td><td>{pct(model.always_up)} · Always Up</td></tr>
      <tr><th scope="row">Strategy return</th><td>{signed(model.strategy_return)}</td><td>{signed(model.hold_return)} · Buy and Hold</td></tr>
      <tr><th scope="row">Maximum drawdown</th><td>{signed(model.strategy_drawdown)}</td><td>{signed(model.hold_drawdown)} · Buy and Hold</td></tr>
      <tr><th scope="row">Completed trades</th><td>{model.strategy_trades}</td><td>{model.hold_trades} · Buy and Hold</td></tr>
    </tbody>
  </table></div>;
}

const strategyNames: Record<string, string> = {
  scheduled: 'Scheduled', tolerance: 'Tolerance bands', ridge: 'Tolerance bands + Ridge',
};

function RebalancingComparison({ comparison, status }: { comparison?: RebalanceComparison; status: string }) {
  return <section className="panel report-panel" aria-labelledby="comparison-heading">
    <h2 id="comparison-heading">Rebalancing backtest</h2>
    <p>Simulated fills · Shared held-out sessions, risk limits and next-open execution</p>
    {comparison ? <>
      <p>{comparison.start} to {comparison.end} NY · {comparison.sessions} sessions · {money(comparison.starting_usd)} starting cash
        {comparison.skipped_fx_sessions ? ` · ${comparison.skipped_fx_sessions} sessions without a verified reserve rate` : ''}</p>
      <div className="table-wrap"><table className="comparison-table">
        <thead><tr><th scope="col">Strategy</th><th scope="col">USD return</th><th scope="col">HKD return</th>
          <th scope="col">Max drawdown (USD)</th><th scope="col">Trades</th><th scope="col">Turnover</th>
          <th scope="col">Average drift</th><th scope="col">Sessions outside limits</th></tr></thead>
        <tbody>{Object.entries(comparison.strategies).map(([name, row]) => <tr key={name}>
          <th scope="row">{strategyNames[name]}</th><td>{returnText(row.usd)}</td><td>{returnText(row.hkd)}</td>
          <td>{signed(row.drawdown)}</td><td>{row.trades}</td><td>{pct(row.turnover)}</td><td>{pct(row.drift)}</td><td>{row.outside_limits}</td>
        </tr>)}</tbody>
      </table></div>
      <p>Each trade includes 5 basis points of fees and 5 basis points of slippage per side. Turnover is traded notional divided by starting equity. Average drift is half the sum of absolute weight differences. External cash flows are zero.</p>
    </> : <p className="empty-row" role="status">{status}</p>}
  </section>;
}

export function Report({ questionnaire }: { questionnaire: () => void }) {
  const t = useText();
  const [report, setReport] = useState<ReportData>();
  const [models, setModels] = useState<Record<string, Backtest | null>>({});
  const [modelSymbol, setModelSymbol] = useState('SPY');
  const [failure, setFailure] = useState('');
  const [modelError, setModelError] = useState('');
  const [comparison, setComparison] = useState<RebalanceComparison>();
  const [comparisonStatus, setComparisonStatus] = useState('Loading policies…');
  const [signals, setSignals] = useState<Signal[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    void api<ReportData>('/allocation', { signal: controller.signal }).then(setReport)
      .catch((error) => { if (!controller.signal.aborted) setFailure(messageOf(error)); });
    void api<typeof models>('/backtests', { signal: controller.signal }).then(setModels)
      .catch((error) => { if (!controller.signal.aborted) setModelError(messageOf(error)); });
    void api<Signal[]>('/signals', { signal: controller.signal }).then(setSignals)
      .catch(() => { /* Signals are optional for this report. */ });
    void api<RebalanceComparison | { comparison: null }>('/rebalance/backtest', { signal: controller.signal }).then((result) => {
      if ('strategies' in result) setComparison(result);
      else setComparisonStatus('An allocation and enough aligned held-out data are required.');
    }).catch((error) => { if (!controller.signal.aborted) setComparisonStatus(messageOf(error)); });
    return () => controller.abort();
  }, []);
  const risk = report?.assessment;
  const model = models[modelSymbol];
  const frontier = report?.frontier ?? [];
  const markers: Marker[] = [];
  if (report?.recommended) markers.push({
    x: report.recommended.volatility, y: report.recommended.return, label: report.comparison_baseline ? 'Active custom target' : 'Recommended', color: 'var(--action)',
  });
  if (report?.comparison_baseline) markers.push({
    x: report.comparison_baseline.volatility, y: report.comparison_baseline.return, label: 'Reference target', color: '#667A9A',
  });
  if (report?.current) markers.push({
    x: report.current.volatility, y: report.current.return, label: 'Current', color: 'var(--warning-ink)',
  });
  const right = Math.max(.01, ...frontier.map((point) => point.volatility), ...markers.map((point) => point.x));
  const points = report?.backtest ?? [];
  const projection = report?.projection;
  return <div className="report">
    <div className="page-heading"><div><p className="eyebrow">{t('Portfolio research')}</p><h1>{t('Allocation report')}</h1>
      <p>{report ? `${report.source} · Generated ${dateHKT(report.generated_at)}` : 'Risk, allocation and strategy backtests'}</p></div>
      <button className="secondary" onClick={questionnaire}>{t(report ? 'Edit risk profile' : 'Risk questionnaire')} →</button>
    </div>
    {failure && <p className="notice" role="status">{failure}</p>}
    {!report && !failure && <p role="status">Loading allocation report…</p>}
    {report && risk && <>
      <div className="report-grid">
        <section className="panel report-panel">
          <h2>{t('Risk assessment')}</h2>
          <dl className="facts">
            <div><dt>{t('Risk category')}</dt><dd>{t(risk.category)}</dd></div>
            <div><dt>{t('Financial capacity')}</dt><dd>{t(risk.capacity)}</dd></div>
            <div><dt>{t('Risk tolerance')}</dt><dd>{t(risk.tolerance)}</dd></div>
            <div><dt>{t('Trading experience')}</dt><dd>{t(risk.experience)}</dd></div>
          </dl>
          <p>{t('The lower of financial capacity and risk tolerance sets your allocation limits.')}</p>
          <ul>{risk.capacity_notes.map((note) => <li key={note}>{t(note.startsWith('Planned withdrawals reserve at least ') ? 'Planned withdrawals reserve at least {weight} in cash.' : note,
              { weight: note.match(/\d+(?:\.\d+)?%/)?.[0] ?? '' })}</li>)}
            {risk.tolerance_notes.map((note) => <li key={note.answer}>{t(note.answer)} · {t(note.category)}</li>)}</ul>
          <p>{t(risk.explanation)}</p>
        </section>
        <section className="panel report-panel">
          <h2>{t('Allocation constraints')}</h2>
          <dl className="facts">
            <div><dt>{t('Equity ceiling')}</dt><dd>{pct(risk.constraints.equity_cap)}</dd></div>
            <div><dt>{t('Cash floor')}</dt><dd>{pct(risk.constraints.cash_floor)}</dd></div>
            <div><dt>{t('Volatility budget')}</dt><dd>{pct(risk.constraints.vol_budget)}</dd></div>
            <div><dt>{t('Aligned returns')}</dt><dd>{number(report.samples)}</dd></div>
          </dl>
          <p>Position ceilings · {Object.entries(report.asset_caps ?? Object.fromEntries(
            ['SPY', 'VXUS', 'BND', 'USD'].map((symbol, i) => [symbol, risk.constraints.caps[i]]))).map(([symbol, cap]) =>
            `${symbol} ${pct(cap, 0)}`).join(' · ')}.</p>
          {report.target_note && <p className="notice">{report.target_note}</p>}
          <p>The Markowitz objective maximizes estimated annual return less three times annual variance. Weights are long-only and sum to 100%. USD earns 0% in the model.</p>
          {risk.withdrawal?.currency === 'HKD' && <p>Withdrawal goal {risk.withdrawal.amount.toLocaleString()} HKD.
            {risk.withdrawal.usd_required !== null && <> Cash equivalent {money(risk.withdrawal.usd_required)}
              {' · '}{risk.withdrawal.rate?.toFixed(4)} HKD per USD · {dateHKT(risk.withdrawal.market_at)}.</>}
            {risk.withdrawal.status === 'waiting_fx' && ' Waiting for a fresh valuation rate.'}</p>}
          {report.period && <p>Estimation window · {dateHKT(report.period[0])} to {dateHKT(report.period[1])}.</p>}
          {report.fallback && <p className="notice">Predefined fallback · 100% USD satisfies every cash floor and has zero modeled volatility. {report.fallback}</p>}
        </section>
      </div>
      <section className="panel report-panel">
        <h2>{t('Current versus target')}</h2>
        <StackedWeights rows={report.allocation} />
        <WeightsTable rows={report.allocation} />
        <p>Targets use unrounded weights and current account equity. Reviews use whole shares and show the estimated effect of outstanding orders separately.</p>
      </section>
      {projection && <div className="report-grid">
        <section className="panel report-panel">
          <h2>{t('Forward projection')}</h2><p>{t('Monte Carlo simulation')} · {projection.paths} paths · {projection.horizon_days} sessions</p>
          <FanChart projection={projection} />
          <div className="plot-legend">
            <span><i className="dot" style={{ background: 'var(--action)' }} />{t('Median')}</span>
            <span><i className="dot" style={{ background: 'rgba(64, 86, 126, .22)' }} />{t('50% range')}</span>
            <span><i className="dot" style={{ background: 'rgba(64, 86, 126, .10)' }} />{t('90% range')}</span>
          </div>
          <p>{t('Projected value')} {t('Today')} {compactMoney(projection.start, 'USD')} · {t('Median')} {t('1 year')} {compactMoney(projection.fan.at(-1)!.median, 'USD')}.</p>
        </section>
        <section className="panel report-panel">
          <h2>{t('One-year return distribution')}</h2><p>Simulated annual returns of the target allocation</p>
          <ReturnHistogram projection={projection} />
          <p>{t('Mean')} {signed(projection.annual.mean)} · {t('Median')} {signed(projection.annual.median)} · 5th percentile {signed(projection.annual.p05)} · 95th percentile {signed(projection.annual.p95)}</p>
          <p>{t('Value at Risk (95%)')} {signed(-projection.risk.var_95)} · {t('Value at Risk (99%)')} {signed(-projection.risk.var_99)} · {t('Expected Shortfall (95%)')} {signed(-projection.risk.es_95)}</p>
        </section>
      </div>}
      <div className="report-grid">
        <section className="panel report-panel">
          <h2>{t(report.comparison_baseline ? 'Risk and return' : 'Efficient frontier')}</h2><p>Annualized historical estimates</p>
          {markers.length || frontier.length ? <>
            <Plot label="Efficient frontier with estimated annualized volatility and return" xMax={right} xLabels={['0%', pct(right)]} xTitle="Annualized volatility"
              yTitle="Annualized return" lines={[{ color: '#7361CE', points: frontier.map((point) => [point.volatility, point.return]) }]} markers={markers} />
            <div className="plot-legend">{markers.map((point) => <span key={point.label}><i className="dot" style={{ background: point.color }} />
              {point.label} · {pct(point.x)} volatility · {pct(point.y)} return</span>)}</div>
          </> : <p className="empty-row">A frontier requires a feasible estimate with sufficient data.</p>}
        </section>
        <section className="panel report-panel">
          <h2>{t('Historical allocation performance')}</h2><p>Monthly reallocation versus fixed weights{report.comparison_baseline ? ' · Original universe' : ''}</p>
          {points.length ? <><Plot label="Historical cumulative return against the fixed-weight benchmark" xMax={points.length - 1}
            xLabels={[points[0].date, points.at(-1)!.date]} yTitle="Cumulative return" lines={[
              { color: 'var(--action)', points: points.map((point, i) => [i, point.portfolio]) },
              { color: 'var(--research-benchmark)', points: points.map((point, i) => [i, point.benchmark]) },
            ]} /><BacktestLegend /><p>USD · Portfolio {signed(points.at(-1)!.portfolio)} · Benchmark {signed(points.at(-1)!.benchmark)}</p>
              <p>HKD · Portfolio {returnText(points.at(-1)!.portfolio_hkd)} · Benchmark {returnText(points.at(-1)!.benchmark_hkd)}</p></>
            : <p className="empty-row">Historical performance requires aligned data.</p>}
        </section>
        <section className="panel report-panel">
          <h2>{t('Historical drawdown')}</h2><p>Decline from the previous equity peak{report.comparison_baseline ? ' · Original universe' : ''}</p>
          {points.length ? <><Plot label="Historical drawdown for the allocation and fixed-weight benchmark" xMax={points.length - 1}
            xLabels={[points[0].date, points.at(-1)!.date]} yTitle="Drawdown" lines={[
              { color: 'var(--action)', points: points.map((point, i) => [i, point.drawdown]) },
              { color: 'var(--research-benchmark)', points: points.map((point, i) => [i, point.benchmark_drawdown]) },
            ]} /><BacktestLegend /><p>Portfolio {signed(Math.min(...points.map((point) => point.drawdown)))} · Benchmark {signed(Math.min(...points.map((point) => point.benchmark_drawdown)))}</p></>
            : <p className="empty-row">Drawdown requires a historical equity curve.</p>}
        </section>
        <section className="panel report-panel">
          <h2>{t('Historical assumptions')}</h2>
          <p>Daily data use split- and dividend-adjusted OHLC. Average daily returns and covariance use 252 sessions per year. The Replay dataset is synthetic.</p>
          <p>The allocation backtest estimates weights monthly using data through two sessions before the first earned return. Whole-share rounding, execution costs and taxes are excluded from this allocation simulation.</p>
          <p>Daily fixed-weight benchmark · {Object.entries(report.benchmark_weights).map(([symbol, weight]) => `${symbol} ${pct(weight, 0)}`).join(' · ')}.</p>
        </section>
      </div>
    </>}
    <section className="panel report-panel">
      <h2>{t('Ridge forecast')}</h2><p>{t('Predicted return · next open → third close')} · ±{pct(signals.find((s) => s.predicted !== null)?.threshold ?? .003, 1)} {t('Threshold')}</p>
      {signals.length ? <><SignalBars signals={signals} />
        <div className="plot-legend">
          <span><i className="dot" style={{ background: '#326850' }} />{t('Buy signal')}</span>
          <span><i className="dot" style={{ background: '#9C4557' }} />{t('Sell signal')}</span>
          <span><i className="dot" style={{ background: '#8A97A6' }} />{t('Wait')}</span>
        </div></> : <p className="empty-row">Waiting for completed daily data.</p>}
      <p>The Ridge model predicts the return from the next session open through the third session close. A forecast above +0.30% is a Buy, below −0.30% a Sell, and otherwise Wait.</p>
    </section>
    <RebalancingComparison comparison={comparison} status={comparisonStatus} />
    <section className="panel report-panel">
      <div className="panel-head"><div><h2>{t('Trade timing backtest')}</h2><p>Ridge Regression · Held-out historical estimates</p></div>
        <label>Symbol <select value={modelSymbol} onChange={(event) => setModelSymbol(event.target.value)}>
          {(Object.keys(models).length ? Object.keys(models) : ['SPY']).map((symbol) => <option key={symbol}>{symbol}</option>)}
        </select></label>
      </div>
      {model ? <><StrategyComparison model={model} />
        <p>{model.samples} test forecasts · {model.train_samples} training · {model.validation_samples} validation · Alpha {model.alpha} · Held-out from {dateHKT(model.test_start)}.</p></>
        : <p className="empty-row">{modelError || (Object.keys(models).length ? 'Insufficient completed data for this backtest.' : 'Loading backtests…')}</p>}
      <p>The forecast spans the next session’s open through the third session’s close. The 60/20/20 chronological split discards labels that cross boundaries. The scaler fits on training only. Validation selects alpha and the ±0.30% trigger is fixed before testing.</p>
      <p>The long-only test enters at the next open on a Buy, exits at the third close and skips overlapping trades. Both strategies charge 5 basis points of fees and 5 basis points of slippage per side. Drawdown uses daily closing equity.</p>
    </section>
  </div>;
}

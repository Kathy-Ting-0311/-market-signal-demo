import { useText } from './i18n';
import { useState } from 'react';
import { api, dateHKT, messageOf, pct, signed, type Assessment, type AssetSelections, type CustomAnalysis } from './api';
import { Plot } from './Report';

export function AllocationAnalysis({ selections, update, activate, initialSymbol, assessment }: {
  selections: AssetSelections; update: (rows: AssetSelections) => void; activate: () => void; initialSymbol?: string; assessment?: Assessment | null;
}) {
  const t = useText();
  const [mode, setMode] = useState<'optimize' | 'fixed'>(initialSymbol ? 'fixed' : 'optimize');
  const [fixed, setFixed] = useState(initialSymbol ?? '');
  const [weight, setWeight] = useState('5');
  const [analysis, setAnalysis] = useState<CustomAnalysis>();
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  async function run(action: string, task: () => Promise<void>) {
    setBusy(action);
    setError('');
    setNotice('');
    try { await task(); }
    catch (failure) { setError(messageOf(failure)); }
    finally { setBusy(''); }
  }

  async function remove(symbol: string) {
    await run('analysis', async () => {
      const rows = await api<AssetSelections>('/assets/analysis', {
        method: 'POST', body: JSON.stringify({ symbol, selected: false }),
      });
      update(rows);
      setAnalysis(undefined);
      if (fixed === symbol) setFixed(rows.analysis[0]?.symbol ?? '');
    });
  }

  async function calculate() {
    setAnalysis(undefined);
    await run('calculate', async () => {
      setAnalysis(await api<CustomAnalysis>('/allocation/analyze', {
        method: 'POST', body: JSON.stringify({ mode, ...(mode === 'fixed' ? { symbol: fixed || selections.analysis[0]?.symbol, weight: Number(weight) / 100 } : {}) }),
      }));
    });
  }

  return <section id="allocation-analysis" className="panel trading-panel" aria-labelledby="allocation-analysis-heading">
    <div className="panel-head"><div><h2 id="allocation-analysis-heading">Portfolio allocation analysis</h2>
      <p>Compare your active target with an allocation containing your selected assets.</p></div>
      <a className="secondary" href="#explorer">Stock Explorer</a></div>
    {!analysis && assessment?.stock_cap === 0 && selections.analysis.some((asset) => asset.kind === 'stock') &&
      <p className="notice">Your risk profile permits ETFs and USD cash. Individual-stock scenarios are hypothetical.{' '}
        <a className="link-button" href="#questionnaire">Review risk profile</a></p>}
    <div>
        <h3>Analysis candidates</h3>
        {selections.analysis.length ? <ul className="candidate-list">
          {selections.analysis.map((asset) => <li key={asset.symbol}>{asset.symbol} <button className="link-button"
            aria-label={`Remove ${asset.symbol} from analysis`} disabled={Boolean(busy)}
            onClick={() => void remove(asset.symbol)}>Remove</button></li>)}
        </ul> : <p className="empty-row">Add a candidate to compare allocations.</p>}
        <form className="analysis-form" onSubmit={(event) => { event.preventDefault(); void calculate(); }}>
          <label>Analysis mode <select value={mode} onChange={(event) => {
            setMode(event.target.value as typeof mode); setAnalysis(undefined);
            if (!fixed) setFixed(selections.analysis[0]?.symbol ?? '');
          }}>
            <option value="optimize">Optimize with my picks</option><option value="fixed">Compare a custom weight</option>
          </select></label>
          {mode === 'fixed' && <>
            <label>Fixed asset <select required value={fixed || selections.analysis[0]?.symbol || ''} onChange={(event) => {
              setFixed(event.target.value); setAnalysis(undefined);
            }}>{selections.analysis.map((asset) => <option key={asset.symbol}>{asset.symbol}</option>)}</select></label>
            <label>Weight (%) <input type="number" min="0" max="100" step=".01" value={weight} required
              onChange={(event) => { setWeight(event.target.value); setAnalysis(undefined); }} /></label>
          </>}
          <button className="primary" disabled={!selections.analysis.length || Boolean(busy)}>
            {busy === 'calculate' ? 'Calculating…' : 'Calculate analysis'}</button>
        </form>
    </div>
    {error && <p className="notice" role="alert">{error}</p>}
    {notice && <p className="empty-row" role="status">{t(notice)}</p>}
    {analysis && <>
      <Comparison analysis={analysis} />
      <button className="primary" disabled={Boolean(busy) || analysis.restrictions.length > 0} onClick={() => void run('activate', async () => {
        await api<{ allocation_id: number }>(`/allocation/analyses/${analysis.id}/activate`, { method: 'POST' });
        setAnalysis(undefined);
        setNotice('Allocation updated. Review any resulting order draft.');
        activate();
      })}>{t(busy === 'activate' ? 'Activating…' : 'Use this allocation')}</button>
    </>}
  </section>;
}

function Comparison({ analysis }: { analysis: CustomAnalysis }) {
  const { baseline, custom, constraints } = analysis;
  const rows = [...new Set([...Object.keys(baseline.weights), ...Object.keys(custom.weights)])];
  return <div className="analysis-comparison">
    {analysis.restrictions.length > 0 && <div className="notice">
      <strong>Hypothetical</strong>
      <ul>{analysis.restrictions.map((rule) => <li key={rule}>{rule}</li>)}</ul>
      <a className="link-button" href="#questionnaire">Review risk profile</a>
    </div>}
    <p>{analysis.source} · {analysis.samples} aligned returns · {dateHKT(analysis.period[0])} to {dateHKT(analysis.period[1])}</p>
    <div className="table-wrap"><table>
      <thead><tr><th scope="col">Estimate</th><th scope="col">Active target</th><th scope="col">Custom analysis</th><th scope="col">Weight change</th></tr></thead>
      <tbody>
        {rows.map((symbol) => <tr key={symbol}><th scope="row">{symbol}</th>
          <td>{pct(baseline.weights[symbol] ?? 0, 2)}</td><td>{pct(custom.weights[symbol] ?? 0, 2)}</td>
          <td>{signed((custom.weights[symbol] ?? 0) - (baseline.weights[symbol] ?? 0)).replace('%', ' pp')}</td></tr>)}
        <tr><th scope="row">Equity exposure</th><td>{pct(baseline.equity)}</td><td>{pct(custom.equity)}</td></tr>
        <tr><th scope="row">Estimated annual return</th><td>{pct(baseline.return)}</td><td>{pct(custom.return)}</td></tr>
        <tr><th scope="row">Estimated annual volatility</th><td>{pct(baseline.volatility)}</td><td>{pct(custom.volatility)}</td></tr>
        <tr><th scope="row">Historical max drawdown</th><td>{pct(baseline.drawdown)}</td><td>{pct(custom.drawdown)}</td></tr>
      </tbody>
    </table></div>
    <Plot label="Active target and custom allocation risk and return" lines={[]}
      markers={[
        { x: baseline.volatility, y: baseline.return, color: '#667A9A', label: 'Active target' },
        { x: custom.volatility, y: custom.return, color: '#2856D8', label: 'Custom allocation' },
      ]}
      xMax={Math.max(baseline.volatility, custom.volatility, .01) * 1.12}
      xLabels={['0%', pct(Math.max(baseline.volatility, custom.volatility, .01) * 1.12)]}
      xTitle="Annualized volatility" yTitle="Annualized return" />
    {Object.entries(analysis.excluded).map(([symbol, reason]) => <p className="notice" key={symbol}>{symbol} · {reason}</p>)}
    {Object.entries(custom.weights).filter(([symbol, weight]) => !(symbol in baseline.weights) && weight < .0000001)
      .map(([symbol]) => <p key={symbol}>{symbol} received 0% under these inputs and constraints.</p>)}
    <p>Applied limits · Equity {pct(constraints.equity_cap)} · Cash floor {pct(constraints.cash_floor)} · Volatility {pct(constraints.vol_budget)}.</p>
    <p>Position caps · {Object.entries(constraints.caps).map(([symbol, cap]) => `${symbol} ${pct(cap)}`).join(' · ')}.</p>
    <p>Both drawdowns describe the same historical sample with fixed weights and daily rebalancing. The active target stays in place until you activate this analysis.</p>
  </div>;
}

import { useEffect, useRef, useState } from 'react';
import { MarketChart } from './MarketChart';
import { AlertDescription } from './Notifications';
import { useText } from './i18n';
import { api, messageOf, type AlertReview, type Asset, type AssetSelections, type Config } from './api';

export function StockExplorer({ config, selections, update, analyze, alert }: {
  config: Config; selections?: AssetSelections; update: (value: AssetSelections) => void; analyze: (symbol: string) => void; alert?: Extract<AlertReview, { resource: 'market' }>;
}) {
  const t = useText();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Asset[]>();
  const [asset, select] = useState<Asset | undefined>(alert?.asset);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [failure, setFailure] = useState('');
  const request = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => request.current?.abort(), []);

  async function search() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setFailure('');
    setNotice('');
    try {
      const found = await api<Asset[]>(`/assets/search?q=${encodeURIComponent(query.trim())}`, { signal: controller.signal });
      if (!controller.signal.aborted) {
        setResults(found);
        select(found.length === 1 ? found[0] : undefined);
      }
    } catch (error) {
      if (!controller.signal.aborted) setFailure(messageOf(error));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function change(kind: 'watchlist' | 'analysis', selected: boolean) {
    if (!asset) return;
    setBusy(true);
    setFailure('');
    try {
      const rows = await api<AssetSelections>(`/assets/${kind}`, {
        method: 'POST', body: JSON.stringify({ symbol: asset.symbol, selected }),
      });
      update(rows);
      if (kind === 'analysis') analyze(asset.symbol);
      else setNotice(`${asset.symbol} ${selected ? 'added to' : 'removed from'} your watchlist.`);
    } catch (error) { setFailure(messageOf(error)); }
    finally { setBusy(false); }
  }

  const watched = selections?.watchlist.some((item) => item.symbol === asset?.symbol);
  const standard = asset && ['SPY', 'VXUS', 'BND'].includes(asset.symbol);
  return <>
    <div className="page-heading"><div><h1>{t('Stock Explorer')}</h1><p>{t('Search U.S. stocks and ETFs.')}</p></div></div>
    {alert?.observation && <section className="panel risk-warning">
      <h2>{t('Market Shock Mode')} · {t(alert.state === 'active' ? 'Active' : 'Ended')}</h2>
      <AlertDescription kind={alert.state === 'active' ? 'shock_started' : 'shock_ended'} payload={alert.observation} />
    </section>}
    <section className="panel explorer-search">
      <form className="analysis-form" onSubmit={(event) => { event.preventDefault(); void search(); }}>
        <label>{t('Symbol or company')} <input type="search" placeholder="Apple or AAPL" value={query}
          onChange={(event) => setQuery(event.target.value)} required maxLength={45} /></label>
        <button className="primary" disabled={busy || !query.trim()}>{t('Search')}</button>
      </form>
      {results?.length === 0 && <p className="empty-row">No matching U.S. stock or ETF.</p>}
      {Boolean(results?.length && results.length > 1) && <ul className="asset-results" aria-label="Matching assets">
        {results?.map((item) => <li key={item.symbol}><button className="secondary" aria-pressed={item.symbol === asset?.symbol}
          onClick={() => { select(item); setNotice(''); }}>{item.symbol} · {item.name}</button></li>)}
      </ul>}
      {asset && <div className="analysis-actions explorer-actions">
        <button className="secondary" disabled={busy || !selections}
          onClick={() => void change('watchlist', !watched)}>{t(watched ? 'Remove from watchlist' : 'Add to watchlist')}</button>
        <button className="secondary" disabled={busy || !selections || Boolean(standard)}
          onClick={() => void change('analysis', true)}>{t(standard ? 'In recommended universe' : 'Analyze in portfolio')}</button>
      </div>}
      {notice && <p role="status" className="empty-row">{notice}</p>}
      {failure && <p role="alert" className="notice">{failure}</p>}
    </section>
    {asset && <MarketChart symbol={asset.symbol} symbols={[asset.symbol]} select={() => undefined}
      demo={config.replay} authenticated={config.stream_auth} assetName={asset.name} explorer />}
  </>;
}

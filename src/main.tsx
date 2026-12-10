import { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Allocation } from './Allocation';
import { ApprovalDialog, type ApprovalPhase, type ApprovalState } from './ApprovalDialog';
import { AutoTrade } from './AutoTrade';
import { AllocationAnalysis } from './AllocationAnalysis';
import { MarketChart } from './MarketChart';
import { AssessmentSummary, Questionnaire } from './Questionnaire';
import { StockExplorer } from './StockExplorer';
import { AlertBell, AlertsInbox, AlertToast, useAlerts } from './Notifications';
import { PlanReview } from './PlanReview';
import { number, PreferencesProvider, usePreferences, useText, type Locale, type MarketColors } from './i18n';
import { FillDialog } from './FillDialog';
import { GoalProgress, ReturnsCalendar } from './Performance';
import { Report } from './Report';
import { isActive, OrderLedger, Positions, Signals } from './Trading';
import { api, dateHKT, messageOf, money, returnText, valuation, type Alert, type AlertReview, type Assessment, type AssetSelections, type Config, type Currency, type FillNotification, type Order, type QuestionnaireData, type Portfolio, type Signal } from './api';
import './styles.css';

const assetSymbols = ['SPY', 'VXUS', 'BND', 'AAPL', 'MSFT', 'NVDA'];
const pages = { dashboard: 'Dashboard', explorer: 'Stock Explorer', report: 'Allocation report', orders: 'Orders', settings: 'Settings' };
type Page = keyof typeof pages | 'questionnaire' | 'assessment' | 'analysis' | 'notifications' | 'review';
const matchedPages: Page[] = [...Object.keys(pages) as (keyof typeof pages)[], 'questionnaire', 'assessment', 'analysis', 'notifications', 'review'];
type Work = '' | 'draft' | 'signals' | 'approve';

function activePage(): Page {
  const hash = window.location.hash.slice(1);
  return matchedPages.find((candidate) => candidate === hash) ?? 'dashboard';
}
function go(page: Page) { window.location.hash = page; }

function App() {
  const t = useText();
  const preferences = usePreferences();
  const [page, setPage] = useState(activePage);
  const [symbol, setSymbol] = useState('SPY');
  const [config, setConfig] = useState<Config>();
  const [assessment, setAssessment] = useState<Assessment>();
  const [initialSymbol, setInitialSymbol] = useState<string>();
  const [fillQueue, setFillQueue] = useState<FillNotification[]>([]);
  const [dismissing, setDismissing] = useState(false);
  const [fillError, setFillError] = useState('');
  const [focusOrder, setFocusOrder] = useState<string>();
  const [reviewOrigin, setReviewOrigin] = useState<Extract<AlertReview, { resource: 'plan' }>['state']>();
  const [marketAlert, setMarketAlert] = useState<Extract<AlertReview, { resource: 'market' }>>();
  const [alertBusy, setAlertBusy] = useState(false);
  const [alertError, setAlertError] = useState('');
  const alerts = useAlerts(Boolean(config?.onboarding_complete));
  const acknowledged = useRef(new Set<string>());
  const [selectedAssets, setSelectedAssets] = useState<AssetSelections>();
  const [portfolio, setPortfolio] = useState<Portfolio>();
  const [signals, setSignals] = useState<Signal[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [currency, setCurrency] = useState<Currency>('USD');
  const [work, setWork] = useState<Work>('');
  const [notice, setNotice] = useState('');
  const [approval, setApproval] = useState<ApprovalState>();
  const [connectionError, setConnectionError] = useState('');
  const [switchingMode, setSwitchingMode] = useState(false);
  const reviewSection = useRef<HTMLDivElement>(null);
  const revisions = useRef(0);
  const ordersRef = useRef<Order[]>([]);
  const tradeBusy = useRef(false);
  const pendingApproval = useRef<string | null>(null);
  const approvalWatch = useRef(0);

  useEffect(() => {
    const listener = () => { setPage(activePage()); window.scrollTo(0, 0); };
    window.addEventListener('hashchange', listener);
    return () => window.removeEventListener('hashchange', listener);
  }, []);

  const readPortfolio = useCallback(async (signal?: AbortSignal) => {
    const revision = ++revisions.current;
    try {
      const data = await api<Portfolio>('/portfolio', { signal });
      if (!signal?.aborted && revisions.current === revision) { setPortfolio(data); setConnectionError(''); }
      return data;
    } catch (error) {
      if (!signal?.aborted && revisions.current === revision) setConnectionError(messageOf(error));
      return undefined;
    }
  }, []);

  const generate = useCallback(async (navigate: boolean) => {
    if (tradeBusy.current) return;
    tradeBusy.current = true;
    setWork('draft');
    setNotice('');
    try {
      await readPortfolio();
      if (navigate) reviewSection.current?.scrollIntoView({ block: 'nearest' });
    } catch (error) { setNotice(messageOf(error)); }
    finally { setWork(''); tradeBusy.current = false; }
  }, [readPortfolio]);

  const readConfig = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await api<Config>('/config', { signal });
      if (!signal?.aborted) { setConfig(data); setConnectionError(''); }
    } catch (error) { if (!signal?.aborted) setConnectionError(messageOf(error)); }
  }, []);

  async function switchDataMode(replay: boolean) {
    if (switchingMode || config?.replay === replay) return;
    setSwitchingMode(true);
    setConnectionError('');
    try {
      await api<Config>('/data-mode', { method: 'POST', body: JSON.stringify({ replay }) });
      window.location.reload();
    } catch (error) {
      setConnectionError(messageOf(error));
      setSwitchingMode(false);
    }
  }

  const readNotifications = useCallback(async (signal?: AbortSignal) => {
    const rows = await api<FillNotification[]>('/fill-notifications', { signal });
    if (!signal?.aborted) setFillQueue(rows.filter((item) => !acknowledged.current.has(item.brokerage_id)));
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void readConfig(controller.signal);
    return () => controller.abort();
  }, [readConfig]);

  useEffect(() => {
    if (!config?.onboarding_complete || page !== 'assessment' || assessment) return;
    const controller = new AbortController();
    void api<QuestionnaireData>('/questionnaire', { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted && data.assessment) setAssessment(data.assessment);
    }).catch((error) => { if (!controller.signal.aborted) setConnectionError(messageOf(error)); });
    return () => controller.abort();
  }, [assessment, config?.onboarding_complete, page]);

  useEffect(() => {
    if (!config?.onboarding_complete) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer = 0;
    async function refreshAccount() {
      if (signal.aborted) return;
      await Promise.all([readConfig(signal), readPortfolio(signal)]);
    }
    async function refreshOrders() {
      try {
        const latest = await api<Order[]>('/orders', { signal });
        if (signal.aborted) return;
        const known = ordersRef.current;
        if (pendingApproval.current && !latest.some((item) => item.id === pendingApproval.current)) return;
        ordersRef.current = latest;
        setOrders(latest);
        if (known.length !== latest.length || latest.some((item, i) => item.status !== known[i]?.status || item.filled_qty !== known[i]?.filled_qty)) {
          void readPortfolio(signal);
        }
        await readNotifications(signal);
      } catch (error) {
        if (!signal.aborted) setNotice(messageOf(error));
      } finally {
        if (!signal.aborted) timer = window.setTimeout(refreshOrders, ordersRef.current.some((item) => isActive(item.status)) ? 2500 : 7000);
      }
    }
    const readSignals = () => {
      void api<Signal[]>('/signals', { signal }).then((rows) => { if (!signal.aborted) setSignals(rows); })
        .catch((error) => { if (!signal.aborted) setNotice(messageOf(error)); });
    };
    void api<AssetSelections>('/assets', { signal }).then((rows) => { if (!signal.aborted) setSelectedAssets(rows); })
      .catch((error) => { if (!signal.aborted) setNotice(messageOf(error)); });
    void refreshAccount();
    void refreshOrders();
    readSignals();
    const heartbeat = window.setInterval(() => { void refreshAccount(); readSignals(); }, 60_000);
    return () => { controller.abort(); window.clearInterval(heartbeat); window.clearTimeout(timer); };
  }, [config?.onboarding_complete, readConfig, readNotifications, readPortfolio]);

  async function refreshSignals() {
    if (tradeBusy.current) return;
    tradeBusy.current = true;
    setWork('signals');
    setNotice('');
    try {
      const result = await api<{ signals: Signal[] }>('/signals/refresh', { method: 'POST' });
      setSignals(result.signals);
      await readPortfolio();
    } catch (error) { setNotice(messageOf(error)); }
    finally { setWork(''); tradeBusy.current = false; }
  }

  async function watchApproval(initial: Order, token: number) {
    const started = Date.now();
    while (Date.now() - started < 60_000 && approvalWatch.current === token) {
      await new Promise((resolve) => window.setTimeout(resolve, 1500));
      if (approvalWatch.current !== token) return;
      let list: Order[];
      try {
        list = await api<Order[]>('/orders');
      } catch {
        continue;
      }
      if (approvalWatch.current !== token) return;
      ordersRef.current = list;
      setOrders(list);
      const latest = list.find((item) => item.client_order_id === initial.client_order_id);
      if (!latest) continue;
      if (latest.status === 'filled') {
        setApproval({ order: latest, phase: 'filled' });
        void readPortfolio();
        void acknowledgeApprovalFill(latest, token);
        return;
      }
      if (latest.status === 'rejected') { setApproval({ order: latest, phase: 'rejected' }); return; }
      if (latest.status === 'canceled') { setApproval({ order: latest, phase: 'canceled' }); return; }
      setApproval((current) => current && current.order.client_order_id === latest.client_order_id
        ? { order: latest, phase: 'submitted' } : current);
    }
    if (approvalWatch.current === token) {
      setApproval((current) => current && current.phase === 'submitted' ? { ...current, phase: 'open' } : current);
    }
  }

  async function acknowledgeApprovalFill(order: Order, token: number) {
    try {
      const fills = await api<FillNotification[]>('/fill-notifications');
      const match = fills.find((fill) => fill.client_order_id === order.client_order_id);
      if (match && approvalWatch.current === token) {
        acknowledged.current.add(match.brokerage_id);
        await api(`/fill-notifications/${encodeURIComponent(match.brokerage_id)}/read`, { method: 'POST' });
      }
      await readNotifications();
    } catch { /* the inbox can acknowledge it later */ }
  }

  function closeApproval(view: boolean) {
    approvalWatch.current += 1;
    const order = approval?.order;
    setApproval(undefined);
    if (view && order) { setFocusOrder(order.client_order_id); go('orders'); }
  }

  async function approve() {
    if (!draft || tradeBusy.current) return;
    if (page === 'review' && reviewOrigin && reviewOrigin !== 'current') return;
    tradeBusy.current = true;
    pendingApproval.current = draft.id;
    setWork('approve');
    setNotice('');
    try {
      const order = await api<Order>(`/drafts/${draft.id}/approve`, { method: 'POST' });
      const token = ++approvalWatch.current;
      const phase: ApprovalPhase = order.status === 'filled' ? 'filled'
        : order.status === 'rejected' ? 'rejected' : order.status === 'canceled' ? 'canceled' : 'submitted';
      setApproval({ order, phase });
      if (phase === 'submitted') void watchApproval(order, token);
      const existing = ordersRef.current.find((item) => item.id === order.id);
      const stored = existing?.status === 'filled' && order.status !== 'filled' ? existing : order;
      const updated = [stored, ...ordersRef.current.filter((item) => item.id !== order.id)];
      ordersRef.current = updated;
      setOrders(updated);
      await Promise.all([readPortfolio(), readNotifications()]);
    } catch (error) {
      setNotice(messageOf(error));
      await readPortfolio();
    } finally {
      pendingApproval.current = null;
      tradeBusy.current = false;
      setWork('');
    }
  }

  function assessmentDone(assessment: Assessment) {
    setAssessment(assessment);
    setConfig((current) => current && { ...current, onboarding_complete: true });
    void readPortfolio();
    go('assessment');
  }

  async function dismissFill(view: boolean) {
    const item = fillQueue[0];
    if (!item || dismissing) return;
    setDismissing(true);
    setFillError('');
    try {
      await api(`/fill-notifications/${encodeURIComponent(item.brokerage_id)}/read`, { method: 'POST' });
      acknowledged.current.add(item.brokerage_id);
      setFillQueue((items) => items.filter((fill) => fill.brokerage_id !== item.brokerage_id));
      void alerts.refresh();
      if (view) {
        setFocusOrder(item.client_order_id);
        go('orders');
      }
    } catch (error) { setFillError(messageOf(error)); }
    finally { setDismissing(false); }
  }

  async function reviewNotification(alert: Alert) {
    setAlertBusy(true);
    setAlertError('');
    try {
      const result = await api<AlertReview>(`/notifications/${alert.id}/review`);
      if (result.resource === 'order' && !result.order || result.resource === 'market' && !result.asset) {
        throw new Error('This resource is no longer available.');
      }
      await alerts.read(alert.id);
      if (result.resource === 'plan') {
        ++revisions.current;
        setPortfolio(result.portfolio);
        setReviewOrigin(result.state);
        setNotice('');
        go('review');
      } else if (result.resource === 'order' && result.order) {
        const order = result.order;
        const next = [order, ...ordersRef.current.filter((item) => item.client_order_id !== order.client_order_id)];
        ordersRef.current = next;
        setOrders(next);
        setFocusOrder(order.client_order_id);
        go('orders');
      } else if (result.resource === 'market') {
        setMarketAlert(result);
        go('explorer');
      }
    } catch (error) { setAlertError(messageOf(error)); }
    finally { setAlertBusy(false); }
  }

  async function readAlert(alert: Alert) {
    setAlertBusy(true);
    try { await alerts.read(alert.id); setAlertError(''); }
    catch (error) { setAlertError(messageOf(error)); }
    finally { setAlertBusy(false); }
  }

  function focusWatch(asset: string) {
    if (asset === 'USD') return;
    setSymbol(asset);
    document.getElementById('market-heading')?.scrollIntoView({ block: 'nearest' });
  }

  const watchSymbols = selectedAssets ? selectedAssets.watchlist.map((asset) => asset.symbol) : assetSymbols;
  function updateAssets(rows: AssetSelections) {
    setSelectedAssets(rows);
    if (!assetSymbols.includes(symbol) && ![...rows.watchlist, ...rows.analysis].some((asset) => asset.symbol === symbol)
      && !portfolio?.allocation.some((row) => row.symbol === symbol && row.target !== null)) setSymbol('SPY');
  }
  const draft = portfolio?.draft;
  const fx = portfolio?.fx;
  const flowAdjusted = portfolio?.performance.pnl_usd;
  const display = (usd: number) => valuation(usd, currency, fx);
  const risk = portfolio?.assessment;
  const paper = config && config.mode !== 'live';
  const visible = config?.onboarding_complete ? page : 'questionnaire';
  const ledgerRevision = [config?.session.ny_date, config?.session.open, orders.find((item) => item.status === 'filled')?.id].join('/');
  return <>
    <a className="skip-link" href="#main-content" onClick={(event) => { event.preventDefault(); document.getElementById('main-content')?.focus(); }}>{t('Skip to content')}</a>
    <header className="masthead">
      <div className="masthead-inner">
        <a className="brand" href="#dashboard"><img src="/favicon.svg" alt="" />Tavreniq<span>.</span></a>
        {config?.onboarding_complete && <nav aria-label={t('Workspace')}>{Object.entries(pages).map(([key, name]) =>
          <a key={key} href={'#' + key} onClick={() => { if (key === 'explorer') setMarketAlert(undefined); }} aria-current={page === key ? 'page' : undefined}>{t(name)}{key === 'orders' && fillQueue.length > 0 ? ` (${fillQueue.length})` : ''}</a>)}</nav>}
        <div className="session">{config && <>
          {config.mode === 'local' && <div className="segmented" role="group" aria-label={t('Market data')}>
            <button type="button" aria-pressed={config.replay} disabled={switchingMode} onClick={() => void switchDataMode(true)}>{t('Replay data')}</button>
            <button type="button" aria-pressed={!config.replay} disabled={switchingMode} onClick={() => void switchDataMode(false)}>{t('Live data')}</button>
          </div>}
          <span className={`tag ${paper ? 'paper' : 'sell'}`}><i className="dot" />{t(paper ? 'Paper' : 'Live')}</span>
          <small>{t(config.replay ? 'Replay session' : config.mode_label)}</small>
          {config.onboarding_complete && <AlertBell unread={alerts.unread} open={() => go('notifications')} />}
        </>}</div>
      </div>
    </header>
    <main id="main-content" className="workspace" tabIndex={-1}>
      {connectionError && <p className="notice" role="alert">{connectionError} <button className="link-button"
        onClick={() => void (config?.onboarding_complete ? readPortfolio() : readConfig())}>{t('Retry')}</button></p>}
      {!config ? <p role="status">{t('Loading your workspace…')}</p> :
        visible === 'questionnaire' ? <Questionnaire replay={config.replay} done={assessmentDone} /> :
        visible === 'assessment' ? (assessment ? <AssessmentSummary assessment={assessment} /> :
          <p role="status">{t('Loading risk assessment…')}</p>) :
        visible === 'settings' ? <section className="panel question-panel"><h1>{t('Settings')}</h1>
          <div className="preference-grid">
            <label>{t('Language')} <select value={preferences.locale} onChange={(event) => preferences.setLocale(event.target.value as Locale)}>
              <option value="en">English</option><option value="zh-HK">繁體中文（香港）</option>
            </select></label>
            <label>{t('Gain/loss colors')} <select value={preferences.marketColors}
              onChange={(event) => preferences.setMarketColors(event.target.value as MarketColors)}>
              <option value="green-up">{t('Green up / Red down')}</option><option value="red-up">{t('Red up / Green down')}</option>
            </select></label>
          </div>
          <div className="question-actions"><a className="secondary" href="#questionnaire">{t('Edit risk profile')}</a></div>
          <AutoTrade />
          <section className="regulatory-note" aria-label={t('Regulatory implications · Hong Kong')}>
            <h2>{t('Regulatory implications · Hong Kong')}</h2>
            <p>{t('Tavreniq is an educational prototype and is not licensed by the Hong Kong Securities and Futures Commission (SFC).')}</p>
            <p>{t('It does not provide Type 1 (dealing in securities), Type 4 (advising on securities), or Type 9 (asset management) regulated services, and nothing it shows is investment advice, a solicitation, or a recommendation to buy or sell any security.')}</p>
            <p>{t('Allocation targets, signals, projections, and order previews are for research, education, and demonstration only, based on historical and simulated data.')}</p>
            <p>{t('Real securities orders must be placed through a licensed intermediary. The local Paper simulation is not a brokerage account and does not execute real trades.')}</p>
            <p>{t('Investing involves risk and prices can fall as well as rise. Seek independent professional advice and read the relevant offering documents before investing.')}</p>
          </section></section> :
        visible === 'notifications' ? <AlertsInbox {...alerts} error={alertError || alerts.error} busy={alertBusy}
          open={(alert) => void reviewNotification(alert)} mark={(alert) => void readAlert(alert)} /> :
        visible === 'review' ? <>
          <a className="link-button" href="#dashboard">{t('Back to dashboard')}</a>
          <PlanReview portfolio={portfolio} config={config} busy={Boolean(work)} approving={work === 'approve'} currency={currency}
            notice={notice} origin={reviewOrigin} refresh={() => void generate(false)} approve={() => void approve()}
            latest={() => { void readPortfolio().then((result) => { if (result) setReviewOrigin('current'); }); }} focus />
        </> :
        visible === 'explorer' ? <StockExplorer key={marketAlert?.asset?.symbol ?? 'explorer'} config={config} selections={selectedAssets}
          update={updateAssets} alert={marketAlert} analyze={(picked) => { setInitialSymbol(picked); go('analysis'); }} /> :
        visible === 'analysis' ? (selectedAssets ? <AllocationAnalysis key={initialSymbol ?? 'analysis'} initialSymbol={initialSymbol}
          selections={selectedAssets} assessment={portfolio?.assessment} update={updateAssets} activate={() => void readPortfolio()} /> :
          <p role="status">{t('Loading analysis candidates…')}</p>) :
        visible === 'orders' ? <>
          <div className="page-heading"><div><h1>{t('Order history')}</h1><p>{t(config.mode_label)}</p></div></div>
          <OrderLedger orders={orders} external={portfolio?.active ?? []} focusOrder={focusOrder} unread={fillQueue} />
        </> :
        visible === 'report' ? <Report questionnaire={() => go('questionnaire')} /> :
        <>
          <div className="page-heading" data-enter="">
            <div><p className="eyebrow">{t('Portfolio workspace')}</p>
              <div className="heading-row">
                <h1>{t('Dashboard')}</h1>
                {fx?.rate != null && <span className="fx-ticker" role="status">
                  <span className="fx-rate">{fx.rate.toFixed(4)}</span>
                  <span className="fx-unit">{t('HKD per USD')}</span>
                  {fx.change != null && <span className={`fx-change ${fx.change >= 0 ? 'gain' : 'loss'}`}>
                    {fx.change >= 0 ? '▲ +' : '▼ −'}{Math.abs(fx.change).toFixed(4)}
                    {fx.change_pct != null && ` (${fx.change_pct >= 0 ? '+' : '−'}${(Math.abs(fx.change_pct) * 100).toFixed(2)}%)`}
                  </span>}
                </span>}
              </div>
              <p>{config.replay ? `${t('Historical session')} · ${dateHKT(config.market_time)}` : config.account ?? t('Portfolio and market activity')}</p></div>
            <button className="secondary" onClick={() => go(risk ? 'report' : 'questionnaire')}>
              {t(risk ? 'View allocation report' : 'Set risk profile')} <span aria-hidden="true">↗</span>
            </button>
          </div>
          <div className="valuation-bar">
            <div className="segmented" aria-label={t('Display currency')}>
              <button aria-pressed={currency === 'USD'} onClick={() => setCurrency('USD')}>USD</button>
              <button aria-pressed={currency === 'HKD'} onClick={() => setCurrency('HKD')}>HKD</button>
            </div>
            {fx && <p role="status">{fx.rate ? `${t('Valuation estimate')} · ${number(fx.rate, { maximumFractionDigits: 4 })} ${t('HKD per USD')} · ${fx.provider} · ${dateHKT(fx.market_at)}${fx.status === 'stale' ? ' · ' + t('Stale') : ''}`
              : t('HKD valuation unavailable · USD values shown')}</p>}
          </div>
          <section className="summary-grid" aria-label={t('Portfolio summary')}>
            <div className="summary-stat"><span>{t('Portfolio value')}</span><strong>{portfolio ? display(portfolio.value) : '—'}</strong>
              <small>{portfolio ? t('{cash} in cash', { cash: display(portfolio.cash) }) : t('Brokerage balance')}</small></div>
            <div className="summary-stat"><span>{t('Daily P&L')}</span><strong className={(flowAdjusted ?? 0) < 0 ? 'loss' : 'gain'}>
              {flowAdjusted == null ? '—' : (flowAdjusted > 0 ? '+' : '') + display(flowAdjusted)}</strong>
              <small>{t('USD return')} {returnText(portfolio?.performance.usd)} · {t('HKD return')} {returnText(portfolio?.performance.hkd)}</small></div>
            <div className="summary-stat"><span>{t('Risk category')}</span><strong className="text-value">{t(risk?.category ?? 'Unassessed')}</strong>
              <small>{risk ? t('{level} experience', { level: t(risk.experience) }) : t('Risk questionnaire required')}</small></div>
            <div className="summary-stat"><span>{t('Execution mode')}</span><strong className="text-value">{t(config.mode_label)}</strong>
              <small>{config.replay ? t('Synthetic prices · REPLAY') : config.account ?? t('Brokerage connection')}</small></div>
          </section>
          <div className="dashboard-grid">
            {config ? <MarketChart symbol={symbol} symbols={watchSymbols} select={setSymbol} demo={config.replay} authenticated={config.stream_auth} /> :
              <section className="panel"><h2>{t('Market overview')}</h2><p>{t('Loading market configuration…')}</p></section>}
            {portfolio ? <Allocation portfolio={portfolio} select={focusWatch} rebalance={() => void generate(true)}
              busy={Boolean(work)} currency={currency} questionnaire={() => go('questionnaire')}
              analysis={() => { setInitialSymbol(undefined); go('analysis'); }} /> :
              <section className="panel allocation-panel"><h2>{t('Allocation')}</h2><p>{t(connectionError ? 'Brokerage data unavailable.' : 'Loading portfolio…')}</p></section>}
          </div>
          <div className="dashboard-grid performance-grid">
            <ReturnsCalendar latestMonth={config.session.ny_date.slice(0, 7)} currency={currency} ledgerRevision={ledgerRevision} />
            <GoalProgress value={portfolio?.value} fx={fx} ledgerRevision={ledgerRevision} />
          </div>
          <div ref={reviewSection}><PlanReview portfolio={portfolio} config={config} busy={Boolean(work)}
            approving={work === 'approve'} currency={currency} notice={notice}
            refresh={() => void generate(false)} approve={() => void approve()} latest={() => undefined} /></div>
          <Signals signals={signals} select={focusWatch} refresh={() => void refreshSignals()} refreshing={Boolean(work)} />
          <OrderLedger orders={orders} external={portfolio?.active ?? []} unread={fillQueue} />
          {portfolio && <>
            <Positions positions={portfolio.positions} cash={portfolio.cash} currency={currency} fx={portfolio.fx} />
            <p className="account-returns">{t('Session return adjusts for external cash activity.')}
              {portfolio.performance.flow_usd == null ? ' ' + t('Cash activity or the valuation period is unavailable.') :
                ` ${t('Net external flow')} ${money(portfolio.performance.flow_usd)}${portfolio.performance.assumed_flow_times ? ' · Date-only flows valued at period end' : ''}.`}</p>
          </>}
        </>}
    </main>
    <AlertToast alerts={alerts.toast} open={() => go('notifications')} />
    {approval && <ApprovalDialog approval={approval} close={() => closeApproval(false)} view={() => closeApproval(true)} />}
    {config?.onboarding_complete && fillQueue.length > 0 && !approval && <FillDialog key={fillQueue[0].brokerage_id}
      fill={fillQueue[0]} queued={fillQueue.length} busy={dismissing} error={fillError}
      acknowledge={(view) => void dismissFill(view)} />}
  </>;
}

createRoot(document.querySelector('#root')!).render(<PreferencesProvider><App /></PreferencesProvider>);

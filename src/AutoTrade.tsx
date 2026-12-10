import { useCallback, useEffect, useState } from 'react';
import { api, dateHKT, messageOf, money, type AutoTradeEvent, type AutoTradeState, type Order } from './api';
import { number, useText } from './i18n';

type RunResult = {
  outcome: string; reason?: string; detail?: string | null;
  draft?: { symbol: string; side: string; quantity: number; notional: number; trigger: string };
  order?: Order;
};
type RunResponse = { result: RunResult; state: AutoTradeState };

const triggerNames: Record<string, string> = {
  hard_limit: 'Hard limits', cash_available: 'Available cash', routine_drift: 'Tolerance drift',
  zero_target_exit: 'Zero-target exits',
};
const outcomeNames: Record<string, string> = {
  enabled: 'Armed', disabled: 'Disarmed', halted: 'Halted', resumed: 'Resumed',
  dry_run_on: 'Dry run on', dry_run_off: 'Dry run off', dry_run: 'Dry run', submitted: 'Submitted',
  blocked: 'Blocked', error: 'Error',
};
const outcomeText: Record<string, string> = {
  enabled: 'Armed by the account owner.', disabled: 'Disarmed by the account owner.',
  halted: 'Halted by the account owner.', resumed: 'Resumed by the account owner.',
  dry_run_on: 'Dry run enabled.', dry_run_off: 'Dry run disabled.',
  dry_run: 'Dry run: this order would have been submitted.', submitted: 'Order submitted automatically.',
  blocked: 'The evaluation stopped at a guardrail.', error: 'Evaluation failed.',
};
const reasonText: Record<string, string> = {
  deployment_disabled: 'Auto trade is disabled by the server configuration.',
  live_disabled: 'Live automated trading is disabled by the server configuration.',
  not_enabled: 'Automated trading is off.', halted: 'Automated trading is halted.',
  market_closed: 'The regular U.S. session is closed.', no_profile: 'Complete the risk questionnaire first.',
  no_draft: 'No actionable rebalancing draft is available.', signal_not_ready: 'The trade is waiting for a signal.',
  trigger_not_allowed: 'This draft trigger is outside the auto-trade policy.',
  symbol_not_allowed: 'This symbol is not on the auto-trade allowlist.',
  max_notional: 'The order exceeds the per-order notional limit.',
  daily_notional: 'The order exceeds the remaining daily notional limit.',
  daily_orders: 'The daily automated order count has been reached.',
  draft_rejected: 'The server rejected this draft. Generate a new preview.',
  plan_unavailable: 'The plan could not be generated. Refresh the rebalancing review.',
  broker_error: 'The brokerage could not confirm the order.', error: 'The evaluation failed.',
  busy: 'An evaluation is already running.',
};

function status(state: AutoTradeState) {
  if (state.halted) return { label: 'Halted', tone: 'halted' };
  if (!state.available) return { label: 'Disabled', tone: 'off' };
  if (!state.enabled) return { label: 'Off', tone: 'off' };
  if (state.dry_run) return { label: 'Dry run', tone: 'paper' };
  return { label: 'Armed', tone: 'buy' };
}

export function AutoTrade() {
  const t = useText();
  const [state, setState] = useState<AutoTradeState>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    try {
      setState(await api<AutoTradeState>('/auto-trade'));
      setError('');
    } catch (err) {
      setError(messageOf(err));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 30000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function act(path: string, body?: unknown) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const response = body === undefined
        ? await api<AutoTradeState | RunResponse>(path, { method: 'POST' })
        : await api<AutoTradeState | RunResponse>(path, { method: 'POST', body: JSON.stringify(body) });
      if ('state' in response) {
        setState(response.state);
        const result = response.result;
        if (result.outcome === 'dry_run') setNotice(t('Dry run: the evaluated order was not submitted.'));
        else if (result.outcome === 'submitted') setNotice(t('The order was submitted automatically. Check Orders for its status.'));
        else if (result.outcome === 'blocked') setNotice(reasonText[result.reason ?? ''] ? t(reasonText[result.reason ?? '']) : t('Evaluation stopped at a guardrail.'));
        else if (result.outcome === 'skipped' && result.reason && reasonText[result.reason]) setNotice(t(reasonText[result.reason]));
        else setNotice(t('Evaluation complete.'));
      } else {
        setState(response);
      }
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  const badge = state ? status(state) : undefined;

  return <section className="auto-trade" aria-label={t('Automated trading')}>
    <div className="auto-head">
      <div>
        <h2>{t('Automated trading')}</h2>
        <p>{t('When armed, the server evaluates the rebalancing plan during the regular U.S. session and can submit the resulting limit order without a second confirmation. Leave dry run on to audit decisions without sending orders.')}</p>
      </div>
      {badge && <span className={`tag ${badge.tone}`}>{t(badge.label)}</span>}
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {!state ? <p role="status">{t('Loading automated trading…')}</p> : <>
      {!state.deployment_enabled && <p className="notice">
        {t('Auto trade is disabled by the server configuration (TAVRENIQ_AUTO_TRADE).')}</p>}
      {state.mode === 'live' && !state.live_allowed && <p className="notice">
        {t('Live automated trading is disabled. Set TAVRENIQ_AUTO_TRADE_LIVE=true to allow it.')}</p>}
      {state.halted && <p className="notice">
        {t('Halted: {reason}', { reason: state.halt_reason ?? t('Stopped by the account owner.') })}{' '}
        <button className="link-button" disabled={busy} onClick={() => void act('/auto-trade/resume')}>{t('Resume automated trading')}</button>
      </p>}
      <div className="auto-controls">
        <button className={state.enabled ? 'secondary' : 'primary'} disabled={busy || state.halted || !state.available}
          onClick={() => void act('/auto-trade', { enabled: !state.enabled })}>
          {t(state.enabled ? 'Pause automated trading' : 'Enable automated trading')}</button>
        <label className="check">
          <input type="checkbox" checked={state.dry_run} disabled={busy}
            onChange={(event) => void act('/auto-trade', { dry_run: event.target.checked })} />
          {t('Dry run')}
        </label>
        <button className="secondary" disabled={busy || state.halted} onClick={() => void act('/auto-trade/halt')}>
          {t('Halt automated trading')}</button>
        <button className="secondary auto-run" disabled={busy || !state.enabled || state.halted}
          onClick={() => void act('/auto-trade/run')}>{t(busy ? 'Evaluating…' : 'Run evaluation now')}</button>
      </div>
      <dl className="facts auto-limits">
        <div><dt>{t('Per-order limit')}</dt><dd>{money(state.limits.max_notional)}</dd></div>
        <div><dt>{t('Daily notional limit')}</dt><dd>{money(state.limits.daily_notional)}</dd></div>
        <div><dt>{t('Orders per day')}</dt><dd>{number(state.limits.max_orders_per_day)}</dd></div>
        <div><dt>{t('Allowed symbols')}</dt><dd>{state.limits.symbols?.length ? state.limits.symbols.join(', ') : t('All eligible symbols')}</dd></div>
        <div><dt>{t('Triggers')}</dt><dd>{state.limits.triggers.map((item) => t(triggerNames[item] ?? item)).join(' · ')}</dd></div>
        <div><dt>{t('Waiting-signal drafts')}</dt><dd>{t(state.limits.allow_waiting_signal ? 'Auto submit' : 'Manual approval')}</dd></div>
        <div><dt>{t('Evaluation interval')}</dt><dd>{t('Every {seconds} seconds', { seconds: number(state.limits.poll_seconds) })}</dd></div>
      </dl>
      <p className="auto-usage">{t('Today’s automated orders')}: {t('{submitted} of {max} orders · {notional} of {limit} submitted', {
        submitted: number(state.usage.submitted), max: number(state.limits.max_orders_per_day),
        notional: money(state.usage.submitted_notional), limit: money(state.limits.daily_notional),
      })} · {t('Dry-run evaluations')}: {number(state.usage.dry_runs)}</p>
      <h3>{t('Auto-trade activity')}</h3>
      {state.events.length ? <ol className="auto-events">{state.events.map((event) => <li key={event.id}>
        <div className="auto-event-head">
          <span className={`tag ${event.outcome === 'submitted' ? 'buy' : event.outcome === 'blocked' || event.outcome === 'error' ? 'sell' : 'paper'}`}>
            {t(outcomeNames[event.outcome] ?? event.outcome)}</span>
          <small>{dateHKT(event.created_at)}</small>
        </div>
        <p>{describe(event, t)}</p>
      </li>)}</ol> : <p className="empty-row">{t('No automated actions yet.')}</p>}
    </>}
  </section>;
}

function describe(event: AutoTradeEvent, t: (text: string, slots?: Record<string, string | number>) => string) {
  const parts: string[] = [];
  if (event.outcome === 'blocked') parts.push(t(reasonText[event.reason ?? ''] ?? 'Evaluation stopped at a guardrail.'));
  else if (event.outcome === 'error') parts.push(t('Evaluation failed.'));
  else parts.push(t(outcomeText[event.outcome] ?? event.outcome));
  if (event.symbol) parts.push(`${event.symbol} · ${t(event.side === 'sell' ? 'Sell' : 'Buy')} · ${t('{quantity} shares', { quantity: number(event.quantity ?? 0) })}`);
  if (event.notional != null) parts.push(money(event.notional));
  if (event.detail && event.outcome === 'halted') parts.push(event.detail);
  if (event.outcome === 'submitted' && event.client_order_id) parts.push(t('Order reference') + `: ${event.client_order_id.slice(0, 14)}…`);
  return parts.join(' · ');
}

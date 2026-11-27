import { useCallback, useEffect, useRef, useState } from 'react';
import { api, dateHKT, messageOf, money, pct, signed, type Alert, type AlertList, type Constraint } from './api';
import { number, useText } from './i18n';

export const alertNames = {
  risk_breach: 'Risk limit breached', draft_ready: 'Order draft ready', draft_invalid: 'Draft no longer available',
  shock_started: 'Market Shock Mode started', shock_ended: 'Market Shock Mode ended', order_partial: 'Order partially filled',
  order_filled: 'Order fully filled', order_rejected: 'Order rejected', order_reconciling: 'Order needs reconciliation',
};
export const alertActions = {
  risk_breach: 'Review rebalancing plan', draft_ready: 'Review order', draft_invalid: 'Review updated plan',
  shock_started: 'View market alert', shock_ended: 'View market alert', order_partial: 'View order',
  order_filled: 'View trade details', order_rejected: 'View order status', order_reconciling: 'View order status',
};
export const modeName = (mode: string) => ({ local: 'Simulation', paper: 'Paper', live: 'Live' })[mode] ?? mode;
export const sideName = (side?: string) => side === 'sell' ? 'Sell' : 'Buy';
export const causes: Record<string, string> = {
  expired: 'Draft expired.', allocation_changed: 'The allocation changed.', replaced: 'A new draft replaced this one.',
  conditions_changed: 'The plan conditions changed.', market_shock: 'Market Shock Mode paused this draft.',
  session_closed: 'The regular market session closed.', within_band: 'The move returned within the recovery band.',
  untracked: 'The symbol is no longer held or watched.',
};
export const triggerText: Record<string, string> = {
  hard_limit: 'Reduce exposure or restore the cash floor.',
  zero_target_exit: 'Exit sellable whole shares of a zero-target holding.',
  cash_available: 'Use available cash for an underweight holding.',
  routine_drift: 'Adjust a holding outside its tolerance band.',
};

export function useAlerts(enabled: boolean) {
  const [latest, setLatest] = useState<AlertList>();
  const [older, setOlder] = useState<AlertList>();
  const [connection, setConnection] = useState<'connecting' | 'connected' | 'reconnecting'>('connecting');
  const [toast, setToast] = useState<Alert[]>([]);
  const [error, setError] = useState('');
  const highWater = useRef<number | undefined>(undefined);
  const request = useRef(0);
  const pendingToast = useRef<number | undefined>(undefined);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    const version = ++request.current;
    try {
      const result = await api<AlertList>('/notifications', { signal });
      if (signal?.aborted || version !== request.current) return;
      const previous = highWater.current;
      highWater.current = Math.max(previous ?? 0, result.items[0]?.id ?? 0);
      if (previous !== undefined) {
        const news = result.items.filter((item) => item.id > previous && !item.read_at && item.event_type !== 'order_filled');
        if (news.length) {
          setToast(news);
          window.clearTimeout(pendingToast.current);
          pendingToast.current = window.setTimeout(() => setToast([]), 5500);
        }
      }
      setLatest(result);
      setError('');
    } catch (failure) { if (!signal?.aborted) setError(messageOf(failure)); }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void refresh(controller.signal);
    const stream = new EventSource('/api/notifications/stream');
    let retry = false;
    stream.onopen = () => { setConnection('connected'); retry = false; };
    stream.onerror = () => { setConnection('reconnecting'); retry = true; };
    stream.addEventListener('inbox', () => void refresh(controller.signal));
    const poll = window.setInterval(() => { if (retry || stream.readyState !== EventSource.OPEN) void refresh(controller.signal); }, 7_000);
    return () => {
      stream.close();
      controller.abort();
      window.clearInterval(poll);
      window.clearTimeout(pendingToast.current);
    };
  }, [enabled, refresh]);

  const before = older ? older.before : latest?.before;
  async function loadOlder() {
    if (!before) return;
    try {
      const page = await api<AlertList>(`/notifications?before=${before}`);
      setOlder((state) => ({ ...page, items: [...(state?.items ?? []), ...page.items] }));
    } catch (failure) { setError(messageOf(failure)); }
  }

  async function read(id: number) {
    await api(`/notifications/${id}/read`, { method: 'POST' });
    setOlder((state) => state && ({ ...state, items: state.items.map((item) => item.id === id
      ? { ...item, read_at: new Date().toISOString() } : item) }));
    await refresh();
  }

  const unique = new Map<number, Alert>();
  for (const item of [...(older?.items ?? []), ...(latest?.items ?? [])]) unique.set(item.id, item);
  const items = [...unique.values()].sort((a, b) => b.id - a.id);
  return { items, unread: latest?.unread ?? 0, loaded: Boolean(latest), more: Boolean(before), loadOlder,
    connection, toast, error, read, refresh };
}

export function AlertBell({ unread, open }: { unread: number; open: () => void }) {
  const t = useText();
  return <button className="alert-bell" aria-label={t('Notifications ({count} unread)', { count: number(unread) })} onClick={open}>
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65"
      strokeLinecap="round" strokeLinejoin="round"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" /></svg>
    {unread > 0 && <span aria-hidden="true">{unread > 99 ? '99+' : number(unread)}</span>}
  </button>;
}

export function ConstraintList({ rows }: { rows: Constraint[] }) {
  const t = useText();
  const template = { cash: 'Cash floor shortfall · {amount}', equity: 'Equity exposure above limit · {amount}',
    position: '{symbol} position above limit · {amount}', volatility: 'Volatility budget exceeded by {amount}' };
  return <ul className="constraint-list">{rows.map((row) =>
    <li key={row.code + (row.symbol ?? '')}>{t(template[row.code], {
      symbol: row.symbol ?? '', amount: row.code === 'volatility' ? pct(row.value, 2) : money(row.value),
    })}</li>)}</ul>;
}

export function AlertDescription({ kind, payload }: { kind: Alert['event_type']; payload: Alert['payload'] }) {
  const t = useText();
  const symbol = payload.symbol ?? '';
  switch (kind) {
    case 'risk_breach':
      return <>
        <p>{t(payload.active === false ? 'This risk episode has ended. The amounts below were recorded during the breach.' :
          'The portfolio is currently outside an allocation limit.')}</p>
        <ConstraintList rows={payload.current ?? []} />
        {payload.active !== false && <p>{t(payload.draft_id ? 'A draft is available for review.' : 'There is no actionable draft at the moment.')}</p>}
      </>;
    case 'draft_ready':
      return <>
        <p>{t('{side} {quantity} shares of {symbol}', { side: t(sideName(payload.side)), quantity: number(payload.quantity ?? 0), symbol })}.
          {' '}{t(triggerText[payload.trigger ?? ''] ?? 'The current draft is ready to review.')}</p>
        {Boolean(payload.remaining?.length) && <><p>{t('Estimated remaining limits after a full fill')}</p>
          <ConstraintList rows={payload.remaining ?? []} /></>}
      </>;
    case 'draft_invalid':
      return <p>{symbol} · {t(causes[payload.cause ?? ''] ?? causes.conditions_changed)}{' '}
        {t(payload.replacement_id ? 'A newer preview is available.' : 'Open the current plan to check for a replacement.')}</p>;
    case 'shock_started':
    case 'shock_ended':
      return <>
        <p>{t('{symbol} moved {move} versus the previous regular close.', { symbol, move: signed(payload.move ?? 0) })}{' '}
          {t(payload.holding ? 'This affects a portfolio holding.' : 'This affects a symbol on your watchlist.')}</p>
        <p>{t('Market observation · {feed} · {time}', { feed: payload.feed?.toUpperCase() ?? '—', time: dateHKT(payload.source_at) })}</p>
        <p>{kind === 'shock_started' ? t('Unsubmitted drafts for this symbol are paused. Submitted orders continue through broker reconciliation.') :
          `${t(causes[payload.cause ?? ''] ?? causes.within_band)} ${t('The pause for this symbol has been lifted. Review the current plan for any new draft.')}`}</p>
      </>;
    case 'order_partial':
      return <p>{t('{symbol}: {filled} filled, {remaining} remaining.', { symbol, filled: number(payload.filled ?? 0),
        remaining: number(payload.remaining_shares ?? 0) })}</p>;
    case 'order_filled':
      return <p>{t('{symbol}: {filled} shares filled at an average of {price}.', { symbol, filled: number(payload.filled ?? 0),
        price: payload.average == null ? '—' : money(payload.average) })}{' '}
        {payload.position == null ? t('Refreshing position') : t('Latest reconciled position: {quantity} shares.', { quantity: number(payload.position) })}</p>;
    default:
      return <>
        <p>{t('Check the current status before taking any other action on {symbol}.', { symbol })}</p>
        {payload.broker_message && <p>{t('Broker details')} · {t(payload.broker_message)}</p>}
      </>;
  }
}

export function AlertsInbox({ items, loaded, connection, more, loadOlder, error, open, mark, busy }: {
  items: Alert[]; loaded: boolean; connection: ReturnType<typeof useAlerts>['connection']; more: boolean;
  loadOlder: () => void; error: string; open: (alert: Alert) => void; mark: (alert: Alert) => void; busy: boolean;
}) {
  const t = useText();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  return <section className="inbox">
    <div className="page-heading"><div><h1 ref={heading} tabIndex={-1}>{t('Notifications')}</h1>
      <p role="status">{t(connection === 'connected' ? 'Live delivery connected' : connection === 'reconnecting' ?
        'Reconnecting · checking periodically' : 'Connecting to notifications…')}</p></div></div>
    {error && <p className="notice" role="alert">{t(error)}</p>}
    {!loaded && <p>{t('Loading notifications…')}</p>}
    {loaded && !items.length && <p className="panel">{t('You’re all caught up.')}</p>}
    <ul className="inbox-list">
      {items.map((alert) => <li key={alert.id} className={`panel inbox-alert ${alert.read_at ? '' : 'unread'}`}>
        <div className="panel-head"><div><h2>{['risk_breach', 'shock_started', 'order_rejected', 'order_reconciling'].includes(alert.event_type) && <span aria-hidden="true">⚠ </span>}{t(alertNames[alert.event_type])}</h2><p>{dateHKT(alert.created_at)} · {t(modeName(alert.mode))}</p></div>
          {!alert.read_at && <span className="tag paper">{t('Unread')}</span>}</div>
        <AlertDescription kind={alert.event_type} payload={alert.payload} />
        <div className="inbox-actions">
          <button className="secondary" disabled={busy} onClick={() => open(alert)}>{t(alertActions[alert.event_type])}</button>
          {!alert.read_at && <button className="link-button" disabled={busy} onClick={() => mark(alert)}>{t('Mark as read')}</button>}
        </div>
      </li>)}
    </ul>
    {more && <button className="secondary" onClick={loadOlder}>{t('Load older notifications')}</button>}
  </section>;
}

export function AlertToast({ alerts, open }: { alerts: Alert[]; open: () => void }) {
  const t = useText();
  if (!alerts.length) return null;
  return <aside className="alert-toast"><div aria-live="polite"><strong>{t(alerts.length > 1 ? 'New notifications' : 'New notification')}</strong>
    <p>{t(alertNames[alerts[0].event_type])}</p></div>
    <button className="secondary" onClick={open}>{t('Notifications')}</button>
  </aside>;
}

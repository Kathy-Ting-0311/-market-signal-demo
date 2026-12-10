import { useEffect, useRef } from 'react';
import { number, useText } from './i18n';
import { ConstraintList, sideName, triggerText } from './Notifications';
import { dateHKT, money, pct, signed, valuation, type Currency, type Fx, type FillNotification, type Draft, type OpenOrder, type Order, type Position, type Signal } from './api';

const statusLabels: Record<string, string> = {
  pending_submission: 'Pending submission', open: 'Open', partially_filled: 'Partially filled', filled: 'Filled',
  canceled: 'Canceled', rejected: 'Rejected', pending_reconciliation: 'Pending reconciliation',
};
export const isActive = (status: string) => ['pending_submission', 'open', 'partially_filled', 'pending_reconciliation'].includes(status);

export function Signals({ signals, select, refresh, refreshing }: {
  signals: Signal[]; select: (symbol: string) => void; refresh: () => void; refreshing: boolean;
}) {
  const t = useText();
  return <section className="panel trading-panel">
    <div className="panel-head"><div><h2>{t('Trading signals')}</h2><p>Ridge Regression · Next open through the third session close</p></div>
      <button className="secondary" onClick={refresh} disabled={refreshing}>{t(refreshing ? 'Refreshing…' : 'Refresh signals')}</button>
    </div>
    <div className="table-wrap"><table className="signals-table">
      <thead><tr><th scope="col">{t('Asset')}</th><th scope="col">{t('Signal')}</th><th scope="col">{t('Forecast')}</th><th scope="col">{t('Threshold')}</th>
        <th scope="col">Forecast window & expiry</th><th scope="col">{t('Generated')}</th></tr></thead>
      <tbody>{signals.map((signal) => <tr key={signal.symbol}>
        <th scope="row"><button className="link-button" onClick={() => select(signal.symbol)}>{signal.symbol}</button></th>
        <td><span className={`tag ${signal.action.toLowerCase()}`}>{t(signal.action)}</span>
          {signal.status !== 'ready' && <small>{t(signal.status === 'waiting_daily' ? 'Waiting for daily data' : signal.status === 'stale' ? 'Stale data' : 'Insufficient data')}</small>}</td>
        <td className={signal.predicted === null ? '' : signal.predicted >= 0 ? 'gain' : 'loss'}>{signal.predicted === null ? '—' : signed(signal.predicted)}</td>
        <td>±{pct(signal.threshold, 2)}</td>
        <td>{dateHKT(signal.start)}{signal.end && <small>Closes & expires {dateHKT(signal.end)}<br />{signal.ny_start} to {signal.ny_end} NY</small>}</td>
        <td>{dateHKT(signal.generated_at)}{signal.data_at && <small>Data {dateHKT(signal.data_at)}</small>}
          {signal.ny_date && <small>Session {signal.ny_date} NY</small>}</td>
      </tr>)}</tbody>
    </table></div>
    {!signals.length && <p className="empty-row">Waiting for completed daily data.</p>}
  </section>;
}

export const reviewLabels: Record<string, string> = {
  hard_breach: 'Hard limit breach', ready: 'Ready for review', waiting_signal: 'Waiting for signal', market_shock: 'Market Shock Mode',
  within_range: 'Within range', waiting_fx: 'Waiting for FX', pending: 'Outstanding order', blocked: 'Review blocked',
};
export function OrderPreview({ draft, approve, working, disabled, currency, fx }: {
  draft: Draft; approve: () => void; working: boolean; disabled: boolean; currency: Currency; fx?: Fx;
}) {
  const t = useText();
  const expired = Date.parse(draft.expires_at) <= Date.now();
  const review = draft.constraints_review;
  const sale = draft.side === 'sell';
  const reason = draft.trigger === 'hard_limit' && (review?.cash_before ?? 0) > 0
    ? 'Raise cash to meet the minimum reserve.'
    : triggerText[draft.trigger] ?? 'The current draft is ready to review.';
  return <article className="draft" aria-labelledby="order-preview-heading">
    <div className="draft-head"><div><p className="eyebrow">{t('Limit order preview')}</p>
      <h3 id="order-preview-heading">{t('{side} {quantity} shares of {symbol}', {
        side: t(sideName(draft.side)), quantity: number(draft.quantity), symbol: draft.symbol })}</h3></div>
      <span className={`tag ${draft.mode === 'live' ? 'sell' : 'paper'}`}>{t(draft.mode_label)}</span></div>
    <div className="order-rationale"><strong>{t('Why this draft exists')}</strong>
      <p>{t(reason)}</p></div>
    {Boolean(review?.current.length || review?.remaining?.length) && <div className="risk-warning">
      <strong><span aria-hidden="true">⚠</span> {t('Warning')} · {t('Current constraints')}</strong>
      <ConstraintList rows={review?.current ?? []} />
      {Boolean(review?.remaining?.length) && <><strong>{t('Estimated remaining limits after a full fill')}</strong>
        <ConstraintList rows={review?.remaining ?? []} /></>}
    </div>}
    {sale && Boolean(review?.cash_before) && <dl className="facts cash-impact" aria-label={t('If fully filled · estimate')}>
      <div><dt>{t('Current cash shortfall')}</dt><dd>{money(review?.cash_before ?? 0)}</dd></div>
      <div><dt>{t('Estimated gross proceeds')}</dt><dd>{money(draft.estimated_amount)}</dd></div>
      <div><dt>{t('Remaining cash shortfall after a full fill')}</dt><dd>{money(review?.cash_after ?? 0)}</dd></div>
    </dl>}
    {!!review?.remaining?.length && <p>{t('This leg does not clear every limit. Recheck after the fill.')}</p>}
    {review?.wait_for_proceeds && <p>{t('Further purchases depend on confirmed sale proceeds and updated buying power.')}</p>}
    <dl className="facts">
      <div><dt>{t('Limit price')}</dt><dd>{money(draft.limit_price)}</dd></div>
      <div><dt>{t('Quantity')}</dt><dd>{t('{quantity} shares', { quantity: number(draft.quantity) })}</dd></div>
      <div><dt>{t(sale ? 'Estimated gross proceeds' : 'Estimated buy amount')}</dt><dd>{money(draft.estimated_amount)}</dd>
        {currency === 'HKD' && fx?.rate && <small>{valuation(draft.estimated_amount, currency, fx)} · {t('estimate')}
          {fx.status === 'stale' ? ` · ${t('Stale rate')}` : ''} · {dateHKT(fx.market_at)}</small>}</div>
      <div><dt>{t('Time in force')}</dt><dd>{draft.time_in_force === 'day' ? t('Day') : draft.time_in_force.toUpperCase()}</dd></div>
      <div><dt>{t('Brokerage account')}</dt><dd>{t(draft.account)}</dd></div>
      <div><dt>{t('Brokerage reference')}</dt><dd>{money(draft.quote.price)} · {draft.quote.source}</dd>
        <small>{t('Quote time')} · {dateHKT(draft.quote.timestamp)}</small></div>
      <div><dt>{t('Preview expiry')}</dt><dd>{dateHKT(draft.expires_at)}</dd></div>
    </dl>
    <div className="preview-footer"><span>{t('Estimated post-trade allocation')} · {Object.entries(draft.post_trade).map(([symbol, weight]) => `${symbol} ${pct(weight)}`).join(' · ')}</span>
      <button className="primary" disabled={working || disabled || expired} onClick={approve}>{t(working ? 'Submitting…' : 'Approve & Submit')}</button></div>
    {expired ? <p className="inline-error">{t('This draft expired. Review the updated plan.')}</p> :
      disabled && <p className="inline-error">{t('Submission opens during the next regular U.S. session. Refresh the preview for a current quote.')}</p>}
  </article>;
}

export function Positions({ positions, cash, currency, fx }: { positions: Position[]; cash: number; currency: Currency; fx: Fx }) {
  const t = useText();
  const display = (value: number) => valuation(value, currency, fx);
  return <section className="panel trading-panel">
    <div className="panel-head"><div><h2>{t('Positions')}</h2><p>{t('Cash balance')} {display(cash)}</p></div></div>
    {positions.length ? <div className="table-wrap"><table><thead><tr>
      <th scope="col">{t('Asset')}</th><th scope="col">{t('Shares')}</th><th scope="col">Mark (USD)</th><th scope="col">Market value</th>
      <th scope="col">Daily P&L</th><th scope="col">Unrealized P&L</th>
    </tr></thead><tbody>{positions.map((position) => <tr key={position.symbol}>
      <th scope="row">{position.symbol}</th><td>{position.quantity}
        {position.sellable_quantity !== undefined && <small>{position.sellable_quantity} sellable</small>}</td>
      <td>{money(position.price)}{position.price_at && <small>{position.price_time_kind === 'observed' ? 'Observed ' : ''}{dateHKT(position.price_at)}</small>}</td>
      <td>{display(position.value)}</td>
      <td className={position.daily_pnl >= 0 ? 'gain' : 'loss'}>{(position.daily_pnl > 0 ? '+' : '') + display(position.daily_pnl)}</td>
      <td className={position.unrealized_pnl >= 0 ? 'gain' : 'loss'}>{(position.unrealized_pnl > 0 ? '+' : '') + display(position.unrealized_pnl)}</td>
    </tr>)}</tbody></table></div> : <p className="empty-row">No positions yet.</p>}
  </section>;
}

export function OrderLedger({ orders, external, focusOrder, unread = [] }: {
  orders: Order[]; external: OpenOrder[]; focusOrder?: string; unread?: FillNotification[];
}) {
  const t = useText();
  const details = orders.find((order) => order.client_order_id === focusOrder);
  const detailElement = useRef<HTMLElement>(null);
  useEffect(() => { if (details) detailElement.current?.focus(); }, [details?.client_order_id]);
  const all = [...orders, ...external.filter((item) => !orders.some((order) => order.client_order_id === item.client_order_id))];
  const fills = orders.filter((order) => (order.filled_qty ?? 0) > 0);
  return <>
    {details && <section ref={detailElement} tabIndex={-1} className="panel trading-panel order-details">
      <div className="panel-head"><div><h2>{t('Order details')}</h2><p>{details.symbol} · {t(sideName(details.side))} · {t(details.mode_label)}</p></div></div>
      <dl className="facts"><div><dt>{t('Status')}</dt><dd>{t(statusLabels[details.status] ?? details.status)}</dd></div>
        <div><dt>{t('Order reference')}</dt><dd className="order-reference">{details.brokerage_id ?? details.client_order_id}</dd></div>
        <div><dt>{t('Filled quantity')}</dt><dd>{t('{quantity} shares', { quantity: number(details.filled_qty ?? 0) })}</dd></div>
        <div><dt>{t('Average price')}</dt><dd>{details.filled_avg_price == null ? '—' : money(details.filled_avg_price)}</dd></div>
      </dl>
    </section>}
    <div className="ledger-grid">
    <section className="panel trading-panel">
      <div className="panel-head"><div><h2>{t('Orders')}</h2><p>{all.filter((order) => isActive(order.status)).length} open or pending</p></div></div>
      {all.length ? <div className="table-wrap"><table><thead><tr>
        <th scope="col">Order</th><th scope="col">Limit</th><th scope="col">{t('Status')}</th>
      </tr></thead><tbody>{all.map((order) => <tr key={order.client_order_id}>
        <th scope="row">{t('{side} {quantity} shares of {symbol}', { side: t(sideName(order.side)), quantity: number(order.quantity), symbol: order.symbol })}
          {order.auto && <span className="tag auto">{t('Auto')}</span>}
          {order.approved_at && <small>{dateHKT(order.approved_at)}</small>}</th>
        <td>{order.limit_price ? money(order.limit_price) : '—'}</td>
        <td><span className={`tag ${order.status === 'filled' ? 'buy' : order.status === 'rejected' ? 'sell' : 'wait'}`}>
          {t(statusLabels[order.status] ?? order.status)}</span>
          {order.message && <small>{order.message}</small>}
          {unread.some((item) => item.client_order_id === order.client_order_id) && <small>Unread fill</small>}</td>
      </tr>)}</tbody></table></div> : <p className="empty-row">Approved orders will appear here.</p>}
    </section>
    <section className="panel trading-panel">
      <div className="panel-head"><div><h2>{t('Fills')}</h2><p>Cumulative fills for Tavreniq orders</p></div></div>
      {fills.length ? <div className="table-wrap"><table><thead><tr>
        <th scope="col">{t('Asset')}</th><th scope="col">Filled shares</th><th scope="col">Avg. fill</th><th scope="col">{t('Completed')}</th>
      </tr></thead><tbody>{fills.map((order) => <tr key={order.client_order_id}>
        <th scope="row">{order.symbol}</th><td>{order.filled_qty}</td>
        <td>{order.filled_avg_price ? money(order.filled_avg_price) : '—'}</td><td>{dateHKT(order.filled_at)}</td>
      </tr>)}</tbody></table></div> : <p className="empty-row">No fills yet.</p>}
    </section>
    </div>
  </>;
}

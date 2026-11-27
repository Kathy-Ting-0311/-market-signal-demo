import { useEffect, useRef } from 'react';
import { WeightsTable } from './Allocation';
import { ConstraintList, sideName } from './Notifications';
import { OrderPreview, reviewLabels } from './Trading';
import { dateHKT, money, type AlertReview, type Config, type Currency, type Portfolio } from './api';
import { number, useText } from './i18n';

const descriptions: Record<string, string> = {
  waiting_fx: 'Wait for fresh FX data before reviewing the cash requirement.',
  hard_breach: 'The portfolio is currently outside an allocation limit.',
  ready: 'The current draft is ready to review.',
  waiting_signal: 'The draft is available for review while waiting for a signal.',
  within_range: 'Current allocation is within its tolerance bands.',
  pending: 'Wait for the broker to confirm the outstanding order.',
  blocked: 'The current positions or quote do not support a draft.',
  market_shock: 'A current draft is unavailable during Market Shock Mode.',
};
const outdated = { expired: 'Draft expired.', replaced: 'A new draft replaced this one.', submitted: 'Someone already approved this draft.' };

export function PlanReview({ portfolio, config, busy, approving, currency, notice, refresh, approve, origin, latest, focus }: {
  portfolio?: Portfolio; config: Config; busy: boolean; approving: boolean; currency: Currency; notice: string;
  refresh: () => void; approve: () => void; origin?: Extract<AlertReview, { resource: 'plan' }>['state'];
  latest: () => void; focus?: boolean;
}) {
  const t = useText();
  const headline = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (focus) headline.current?.focus(); }, [focus]);
  const review = portfolio?.review;
  const draft = portfolio?.draft;
  const stale = origin && origin !== 'current';
  return <section className="panel trading-panel" aria-labelledby="rebalance-heading">
    <div className="panel-head"><div><h2 id="rebalance-heading" ref={headline} tabIndex={-1}>{t('Rebalancing review')}</h2>
      <p>{t('Review and approve each order individually')}</p></div>
      {!stale && <button className="secondary" disabled={!portfolio?.assessment || busy} onClick={refresh}>{t('Refresh plan')}</button>}
    </div>
    {notice && <p className="notice" role="alert">{t(notice)}</p>}
    {portfolio?.target_note && <p className="notice">{t(portfolio.target_note)}</p>}
    {stale && <div className="risk-warning" role="status"><strong><span aria-hidden="true">⚠</span> {t(outdated[origin])}</strong>
      <p>{t(draft ? 'A newer preview is available.' : 'Order preview unavailable')}</p>
      <button className="secondary" onClick={latest}>{t('Review updated plan')}</button></div>}
    {review && <>
      <p className="review-status"><strong>{t(reviewLabels[review.status] ?? 'Latest plan')}</strong></p>
      <p className="empty-row">{t(descriptions[review.status] ?? review.message)}</p>
      {review.cash_required_usd !== undefined && <p className="empty-row">{t('Required USD cash')} {money(review.cash_required_usd)}
        {review.withdrawal?.rate && <> · {t('Withdrawal')} {number(review.withdrawal.amount)} HKD ÷ {number(review.withdrawal.rate, { maximumFractionDigits: 4 })}
          {' · '}{dateHKT(review.withdrawal.market_at)}{review.withdrawal.status === 'waiting_fx' ? ` · ${t('Last verified rate')}` : ''}</>}</p>}
      {!!review.constraints_review?.current.length && <div className="risk-warning"><strong><span aria-hidden="true">⚠</span> {t('Current constraints')}</strong>
        <ConstraintList rows={review.constraints_review.current} /></div>}
      {Boolean(review.shock_symbols?.length) && <p className="empty-row">{t('Market Shock Mode')} · {review.shock_symbols?.join(', ')}</p>}
      {Boolean(review.outstanding?.length) && <div className="empty-row">
        <strong>{t('Outstanding quantities')}</strong>
        <ul>{review.outstanding?.map((order) => <li key={order.client_order_id}>
          {order.symbol} · {t(sideName(order.side))} · {t('{quantity} shares remaining', { quantity: number(Math.max(0, order.quantity - (order.filled_qty ?? 0))) })}
        </li>)}</ul>
      </div>}
    </>}
    {portfolio?.assessment && <WeightsTable rows={stale ? portfolio.allocation.map((row) => ({ ...row, post_trade: null })) : portfolio.allocation} />}
    {!stale && draft && config.replay && <p className="empty-row">{t('Replay execution uses the final 30 seconds of the historical session.')}</p>}
    {!stale && draft && <OrderPreview draft={draft} approve={approve} working={approving}
      disabled={!config.submission_open} currency={currency} fx={portfolio?.fx} />}
  </section>;
}

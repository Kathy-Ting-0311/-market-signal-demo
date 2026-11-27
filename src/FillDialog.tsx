import { useEffect, useRef } from 'react';
import { number, useText } from './i18n';
import { dateHKT, money, type FillNotification } from './api';

export function FillDialog({ fill, queued, busy, error, acknowledge }: {
  fill: FillNotification; queued: number; busy: boolean; error: string; acknowledge: (view: boolean) => void;
}) {
  const t = useText();
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    closeButton.current?.focus();
    return () => element.close();
  }, []);
  return <dialog ref={dialog} className="fill-dialog" aria-labelledby="fill-heading"
    onCancel={(event) => { event.preventDefault(); if (!busy) acknowledge(false); }}>
    <div className="panel-head"><div><h2 id="fill-heading">{t('Trade completed')}</h2>
      <p>{fill.company_name} ({fill.symbol}) · {t(fill.mode_label)}</p></div>
      <span className="tag buy">{t('Filled')}</span></div>
    <dl className="facts">
      <div><dt>{t('Side')}</dt><dd>{t(fill.side === 'buy' ? 'Buy' : 'Sell')}</dd></div>
      <div><dt>{t('Filled quantity')}</dt><dd>{t('{quantity} shares', { quantity: number(fill.filled_qty) })}</dd></div>
      <div><dt>{t('Average execution price')}</dt><dd>{money(fill.filled_avg_price)}</dd></div>
      <div><dt>{t('Total executed amount')}</dt><dd>{money(fill.filled_qty * fill.filled_avg_price)}</dd></div>
      {fill.fees != null && <div><dt>{t('Fees')}</dt><dd>{money(fill.fees)}</dd></div>}
      <div><dt>{t('Completed')}</dt><dd>{dateHKT(fill.filled_at)}</dd></div>
      <div><dt>{t('Updated position')}</dt><dd aria-live="polite">{fill.position_qty == null ? t('Refreshing position') : t('{quantity} shares', { quantity: number(fill.position_qty) })}</dd></div>
      <div><dt>{t('Order reference')}</dt><dd className="order-reference">{fill.brokerage_id}</dd></div>
    </dl>
    {queued > 1 && <p className="empty-row">{t('{count} more completed trades waiting.', { count: number(queued - 1) })}</p>}
    {error && <p className="notice" role="alert">{t(error)}</p>}
    <div className="question-actions">
      <button className="secondary" disabled={busy} onClick={() => acknowledge(true)}>{t('View order details')}</button>
      <button className="primary" ref={closeButton} disabled={busy} onClick={() => acknowledge(false)}>{t('Close')}</button>
    </div>
  </dialog>;
}

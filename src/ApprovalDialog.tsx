import { useEffect, useRef } from 'react';
import { dateHKT, money, type Order } from './api';
import { number, useText } from './i18n';

export type ApprovalPhase = 'submitted' | 'filled' | 'rejected' | 'canceled' | 'open';
export type ApprovalState = { order: Order; phase: ApprovalPhase };

const titles: Record<ApprovalPhase, string> = {
  submitted: 'Order submitted', filled: 'Trade successful', rejected: 'Order rejected',
  canceled: 'Order canceled', open: 'Order still open',
};
const tags: Record<ApprovalPhase, string> = {
  submitted: 'Submitted', filled: 'Filled', rejected: 'Rejected', canceled: 'Canceled', open: 'Open',
};
const notes: Record<ApprovalPhase, string> = {
  submitted: 'Approved and submitted. Waiting for the broker to confirm the fill.',
  filled: '', rejected: 'The broker rejected this order.', canceled: 'The broker canceled this order.',
  open: 'This order is still open after 60 seconds. Check Orders for its status.',
};

export function ApprovalDialog({ approval, close, view }: {
  approval: ApprovalState; close: () => void; view: () => void;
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
  const { order, phase } = approval;
  const filled = phase === 'filled' && order.filled_avg_price != null;
  const quantity = order.filled_qty ?? order.quantity;
  return <dialog ref={dialog} className="fill-dialog approval-dialog" aria-labelledby="approval-heading"
    onCancel={(event) => { event.preventDefault(); close(); }}>
    <div className="panel-head"><div><h2 id="approval-heading">{t(titles[phase])}</h2>
      <p>{order.symbol} · {t(order.side === 'buy' ? 'Buy' : 'Sell')} · {t(order.mode_label)}</p></div>
      <span className={`tag ${phase === 'filled' ? 'buy' : phase === 'rejected' || phase === 'canceled' ? 'sell' : 'wait'}`}>
        {t(tags[phase])}</span></div>
    <dl className="facts">
      <div><dt>{t('Side')}</dt><dd>{t(order.side === 'buy' ? 'Buy' : 'Sell')}</dd></div>
      <div><dt>{filled ? t('Filled quantity') : t('Quantity')}</dt><dd>{t('{quantity} shares', { quantity: number(quantity) })}</dd></div>
      <div><dt>{t('Limit price')}</dt><dd>{money(order.limit_price)}</dd></div>
      {filled && <div><dt>{t('Average execution price')}</dt><dd>{money(order.filled_avg_price!)}</dd></div>}
      {filled ? <div><dt>{t('Total executed amount')}</dt><dd>{money((order.filled_qty ?? 0) * (order.filled_avg_price ?? 0))}</dd></div>
        : <div><dt>{t('Estimated amount')}</dt><dd>{money(order.estimated_amount)}</dd></div>}
      {filled && order.filled_at && <div><dt>{t('Completed')}</dt><dd>{dateHKT(order.filled_at)}</dd></div>}
      <div><dt>{t('Order reference')}</dt><dd className="order-reference">{order.brokerage_id ?? order.client_order_id}</dd></div>
    </dl>
    {notes[phase] && <p className="empty-row" role="status">{t(notes[phase])}</p>}
    <div className="question-actions">
      <button className="secondary" onClick={view}>{t('View order details')}</button>
      <button className="primary" ref={closeButton} onClick={close}>{t('Close')}</button>
    </div>
  </dialog>;
}

import { useEffect, useState } from 'react';
import { currentLocale, inCurrency, number, useText } from './i18n';
import { api, dateHKT, messageOf, money, pct, returnText, type CalendarData, type Currency, type Fx, type Goal, type GoalData } from './api';

const dateLabel = (value: string) => new Intl.DateTimeFormat(currentLocale(), {
  dateStyle: 'medium', timeZone: 'UTC',
}).format(new Date(value + 'T00:00:00Z'));
const amountIn = inCurrency;
const signedUSD = (n: number) => (n > 0 ? '+' : n < 0 ? '−' : '') + money(Math.abs(n));

export function GoalForm({ initial, saved, cancel }: {
  initial?: Goal | null; saved: (goal: Goal) => void; cancel?: () => void;
}) {
  const t = useText();
  const [amount, setAmount] = useState(initial?.amount.toString() ?? '');
  const [currency, setCurrency] = useState<Currency>(initial?.currency ?? 'USD');
  const [target, setTarget] = useState(initial?.target_date ?? '');
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  return <form className="analysis-form goal-form" onSubmit={async (event) => {
    event.preventDefault();
    setWorking(true);
    setError('');
    try {
      saved(await api<Goal>('/portfolio/goal', {
        method: 'POST', body: JSON.stringify({ amount: Number(amount), currency, target_date: target }),
      }));
    } catch (failure) { setError(messageOf(failure)); }
    finally { setWorking(false); }
  }}>
    <label>{t('Target amount')} <input type="number" required min=".01" max="1000000000000" step=".01" value={amount}
      onChange={(event) => setAmount(event.target.value)} /></label>
    <label>{t('Currency')} <select value={currency} onChange={(event) => setCurrency(event.target.value as Currency)}>
      <option>USD</option><option>HKD</option>
    </select></label>
    <label>{t('Target date')} <input type="date" required value={target} onChange={(event) => setTarget(event.target.value)} /></label>
    <button type="submit" className="primary" disabled={working}>{t(working ? 'Saving…' : 'Save goal')}</button>
    {cancel && <button type="button" className="secondary" onClick={cancel}>{t('Cancel')}</button>}
    {error && <p role="alert" className="notice">{error}</p>}
  </form>;
}

export function GoalProgress({ value, fx, ledgerRevision }: { value?: number; fx?: Fx; ledgerRevision: string }) {
  const t = useText();
  const [data, setData] = useState<GoalData>();
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void api<GoalData>('/portfolio/goal', { signal: controller.signal }).then((next) => {
      if (!controller.signal.aborted) { setData(next); setError(''); }
    }).catch((failure) => { if (!controller.signal.aborted) setError(messageOf(failure)); });
    return () => controller.abort();
  }, [ledgerRevision]);
  const goal = data?.goal;
  const amount = value == null || !goal ? undefined : goal.currency === 'USD' ? value :
    fx?.rate ? value * fx.rate : undefined;
  const gap = goal && amount != null ? goal.amount - amount : null;
  const progress = goal && amount != null ? amount / goal.amount : null;
  const pnl = data?.cumulative;
  return <section className="panel trading-panel" aria-labelledby="goal-heading">
    <div className="panel-head"><div><h2 id="goal-heading">{t('Portfolio goal')}</h2>
      <p>{value == null ? t('Current portfolio equity unavailable') : `${t('Current portfolio equity')} ${amountIn(value, 'USD')}`}</p></div>
      {!editing && data && <button className="secondary" onClick={() => setEditing(true)}>{t(goal ? 'Edit goal' : 'Set a goal')}</button>}
    </div>
    {error && <p className="notice" role="alert">{error}</p>}
    {goal && <div className="goal-values">
      <dl className="facts">
        <div><dt>{t('Target amount')}</dt><dd>{amountIn(goal.amount, goal.currency)}</dd></div>
        <div><dt>{t('Target date')}</dt><dd>{dateLabel(goal.target_date)}</dd></div>
        <div><dt>{t(gap != null && gap <= 0 ? 'Surplus' : 'Amount remaining')}</dt>
          <dd>{gap == null ? t('Unavailable') : amountIn(Math.abs(gap), goal.currency)}</dd></div>
        <div><dt>{t('Progress')}</dt><dd>{progress == null ? t('Unavailable') : pct(progress)}</dd></div>
      </dl>
      {progress != null && <progress aria-label="Portfolio goal progress" value={Math.min(1, Math.max(0, progress))} max="1" />}
      {goal.currency === 'HKD' && <p>{amount == null ? 'HKD goal gap unavailable. USD equity is shown above.' :
        `Portfolio at ${amountIn(amount, 'HKD')} · FX estimate ${dateHKT(fx?.market_at)}${fx?.status === 'stale' ? ' · Stale' : ''}`}</p>}
    </div>}
    {editing && <GoalForm initial={goal} cancel={() => setEditing(false)} saved={(next) => {
      setData((current) => current && { ...current, goal: next });
      setEditing(false);
    }} />}
    <p className="investment-pnl"><strong>{t('Cumulative investment P&L')}</strong> {pnl?.amount_usd == null ? t('Unavailable') : signedUSD(pnl.amount_usd)}
      {pnl?.from && pnl.through && ` · ${dateLabel(pnl.from)} to ${dateLabel(pnl.through)} NY`}</p>
  </section>;
}

const weekday = (day: string) => new Date(day + 'T12:00:00Z').getUTCDay();
const compact = (value: number) => number(value, { notation: 'compact', maximumFractionDigits: 1 });
const statusLabel = { closed: 'Closed', missing: 'Missing', pending: 'Pending', recorded: '' };
const modeLabel: Record<string, string> = { local: 'Simulation', paper: 'Alpaca Paper', live: 'Alpaca Live' };

function adjacent(month: string, offset: number) {
  const [year, number] = month.split('-').map(Number);
  return new Date(Date.UTC(year, number - 1 + offset, 1)).toISOString().slice(0, 7);
}

export function ReturnsCalendar({ latestMonth, currency, ledgerRevision }: {
  latestMonth: string; currency: Currency; ledgerRevision: string;
}) {
  const t = useText();
  const [month, setMonth] = useState(latestMonth);
  const [selected, setSelected] = useState('');
  const [data, setData] = useState<CalendarData>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void api<CalendarData>(`/portfolio/returns?month=${month}`, { signal: controller.signal }).then((next) => {
      if (!controller.signal.aborted) { setData(next); setError(''); }
    }).catch((failure) => { if (!controller.signal.aborted) setError(messageOf(failure)); });
    return () => controller.abort();
  }, [month, ledgerRevision]);
  const visible = data?.month === month ? data : undefined;
  const days = visible?.days ?? [];
  const picked = days.find((day) => day.date === selected);
  const record = picked?.record;
  const label = new Intl.DateTimeFormat(currentLocale(), { month: 'long', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(month + '-01T00:00:00Z'));
  return <section className="panel trading-panel" aria-labelledby="returns-heading">
    <div className="panel-head"><div><h2 id="returns-heading">{t('Daily returns calendar')}</h2>
      <p>{visible ? t(modeLabel[visible.mode]) + (visible.replay ? ' · ' + t('Replay') : '') + ' · ' : ''}{t('NYSE session dates · USD P&L')}</p></div>
      <div className="calendar-navigation">
        <button className="secondary" aria-label={t('Previous month')} onClick={() => { setSelected(''); setMonth(adjacent(month, -1)); }}>←</button>
        <strong aria-live="polite">{label}</strong>
        <button className="secondary" aria-label={t('Next month')} disabled={month >= latestMonth}
          onClick={() => { setSelected(''); setMonth(adjacent(month, 1)); }}>→</button>
      </div></div>
    {error && <p role="alert" className="notice">{error}</p>}
    {visible?.note && <p className="notice">{visible.note}</p>}
    {!visible && !error && <p role="status" className="empty-row">{t('Loading session history…')}</p>}
    {visible && <>
      <div className="calendar-grid">
        {['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map((name) => <span className="calendar-weekday" key={name}>{t(name)}</span>)}
        {Array.from({ length: days.length ? weekday(days[0].date) : 0 }, (_, index) => <span key={index} aria-hidden="true" />)}
        {days.map((day) => {
          const result = day.record;
          const tone = result ? result.pnl > 0 ? 'positive' : result.pnl < 0 ? 'negative' : 'zero' : day.status;
          const intensity = result ? Math.min(3, Math.floor(Math.log10(1 + Math.abs(result.pnl)))) : 0;
          const ret = result?.[currency === 'HKD' ? 'return_hkd' : 'return_usd'];
          return <button key={day.date} className={`calendar-day ${tone}`} data-level={intensity}
            aria-pressed={selected === day.date} onClick={() => setSelected(day.date)}
            aria-label={`${dateLabel(day.date)} NY, ${result ? `P&L ${signedUSD(result.pnl)} USD, ${currency} return ${returnText(ret)}` : t(statusLabel[day.status])}`}>
            <strong>{Number(day.date.slice(-2))}</strong>
            {result ? <><span>{result.pnl > 0 ? '+' : result.pnl < 0 ? '−' : ''}{compact(Math.abs(result.pnl))}</span>
              <small>{ret == null ? '—' : returnText(ret)}</small></> : <small>{t(statusLabel[day.status])}</small>}
          </button>;
        })}
      </div>
      <p className="calendar-legend"><span className="calendar-key positive" /> {t('Gain')} <span className="calendar-key negative" /> {t('Loss')}
        <span className="calendar-key zero" /> {t('Zero')} <span className="calendar-key missing" /> {t('Missing')}
        <span className="calendar-key closed" /> {t('Closed')} · {t('Darker shades mean larger USD P&L.')}</p>
      {picked && <div className="calendar-detail" aria-live="polite">
        <h3>{dateLabel(picked.date)} NY</h3>
        {record ? <>
          <p>{t('Session close')} {dateHKT(record.close_at)}</p>
          <dl className="facts">
            <div><dt>{t('Beginning equity')}</dt><dd>{money(record.beginning_equity)}</dd></div>
            <div><dt>{t('Ending equity')}</dt><dd>{money(record.ending_equity)}</dd></div>
            <div><dt>{t('Net external cash flows')}</dt><dd>{signedUSD(record.net_flows)}</dd></div>
            <div><dt>{t('Daily P&L')}</dt><dd>{signedUSD(record.pnl)}</dd></div>
            <div><dt>{t('USD return')}</dt><dd>{returnText(record.return_usd)}</dd></div>
            <div><dt>{t('HKD return')}</dt><dd>{returnText(record.return_hkd)}</dd></div>
          </dl>
          {!record.flow_times_known && <p>{t('Return percentages are unavailable because the cash-flow time is missing.')}</p>}
        </> : <p>{t(picked.status === 'closed' ? 'No NYSE trading session.' : picked.status === 'pending' ?
          'This session has not closed.' : 'Closing equity or cash-flow records are missing.')}</p>}
      </div>}
    </>}
  </section>;
}

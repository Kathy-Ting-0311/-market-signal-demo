import { useEffect, useMemo, useRef, useState } from 'react';
import {
  CandlestickSeries, HistogramSeries, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp,
} from 'lightweight-charts';
import { colors, dateHKT, marketBars, messageOf, money, names, signed, type Bar, type Bars, type ChartSource } from './api';
import { usePreferences, useText } from './i18n';
import { useMarketStream, type Stream } from './marketStream';

const dayET = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' });

function useBars(symbol: string, daily: boolean, source: ChartSource, backfill = 0, enabled = true) {
  const [data, setData] = useState<Bars>();
  const [error, setError] = useState('');
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer = 0;
    async function load() {
      try {
        const next = await marketBars(symbol, daily, controller.signal, source);
        if (controller.signal.aborted) return;
        setData((previous) => previous?.bars.length && !next.bars.length
          ? { ...previous, status: 'cached', session_open: next.session_open, session: next.session } : next);
        setError('');
        if (!next.replay) timer = window.setTimeout(load, daily ? 120_000 : 45_000);
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(messageOf(failure));
        if (source === 'market') timer = window.setTimeout(load, 45_000);
      }
    }
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [symbol, daily, source, backfill, enabled]);
  return { data, error };
}

type ChartHandles = { chart: IChartApi; candles: ISeriesApi<'Candlestick'>; volume: ISeriesApi<'Histogram'> };

function Candles({ data, daily }: { data?: Bars; daily: boolean }) {
  const t = useText();
  const { locale, marketColors } = usePreferences();
  const container = useRef<HTMLDivElement>(null);
  const handles = useRef<ChartHandles | null>(null);
  const previous = useRef<Bar[]>([]);
  useEffect(() => {
    if (!container.current) return;
    const formatter = new Intl.DateTimeFormat(locale, { timeZone: 'Asia/Hong_Kong',
      ...(daily ? { month: 'short', day: 'numeric' } : { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }) });
    const theme = getComputedStyle(document.documentElement);
    const token = (name: string) => theme.getPropertyValue(name).trim();
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { color: token('--paper') }, textColor: token('--muted'), attributionLogo: true, fontSize: 11 },
      grid: { vertLines: { color: token('--chart-grid') }, horzLines: { color: token('--chart-grid') } },
      rightPriceScale: { borderColor: token('--border'), scaleMargins: { top: .08, bottom: .26 } },
      timeScale: { borderColor: token('--border'), timeVisible: !daily, secondsVisible: false,
        tickMarkFormatter: (time: number) => formatter.format(time * 1000) },
      localization: { timeFormatter: (time: number) => formatter.format(time * 1000) },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: token('--gain'), downColor: token('--loss'), borderVisible: false, wickUpColor: token('--gain'), wickDownColor: token('--loss'),
    });
    const volume = chart.addSeries(HistogramSeries, { priceScaleId: '', priceFormat: { type: 'volume' }, lastValueVisible: false });
    volume.priceScale().applyOptions({ scaleMargins: { top: .79, bottom: 0 } });
    handles.current = { chart, candles, volume };
    previous.current = [];
    return () => { handles.current = null; chart.remove(); };
  }, [daily, locale, marketColors]);
  useEffect(() => {
    const current = handles.current;
    if (!current || !data?.bars.length) return;
    const bars = data.bars;
    const { chart, candles, volume } = current;
    const candle = (bar: Bar) => ({ ...bar, time: bar.time as UTCTimestamp });
    const theme = getComputedStyle(document.documentElement);
    const gainVolume = theme.getPropertyValue('--gain-volume').trim(), lossVolume = theme.getPropertyValue('--loss-volume').trim();
    const tradeVolume = (bar: Bar) => ({ time: bar.time as UTCTimestamp, value: bar.volume,
      color: bar.close >= bar.open ? gainVolume : lossVolume });
    const prior = previous.current;
    const unchanged = (bar: Bar, index: number) => {
      const other = bars[index];
      return other && bar.time === other.time && bar.open === other.open && bar.high === other.high
        && bar.low === other.low && bar.close === other.close && bar.volume === other.volume;
    };
    if (prior.length && bars.length >= prior.length && prior.every((bar, index) => bar.time === bars[index].time)) {
      for (let index = 0; index < bars.length; index++) {
        if (index < prior.length && unchanged(prior[index], index)) continue;
        const historical = index < prior.length - 1;
        candles.update(candle(bars[index]), historical);
        volume.update(tradeVolume(bars[index]), historical);
      }
    } else {
      const visible = chart.timeScale().getVisibleRange();
      const sameSession = prior.length && Math.abs(bars[0].time - prior[0].time) < 3600;
      candles.setData(bars.map(candle));
      volume.setData(bars.map(tradeVolume));
      if (sameSession && visible) chart.timeScale().setVisibleRange(visible);
      else chart.timeScale().fitContent();
    }
    previous.current = bars;
  }, [data, daily, locale, marketColors]);
  return <div className="chart-frame">
    <div className="candle-chart" ref={container} role="img" aria-label="Price candlesticks and trading volume in Hong Kong time" />
    {data?.replay && <div className="chart-watermark">REPLAY <span>SIMULATED</span></div>}
    {!data?.bars.length && <div className="chart-empty">{t(data ? 'No candles available' : 'Loading market data…')}</div>}
  </div>;
}

const feedName: Record<string, string> = { iex: 'IEX', sip: 'SIP', delayed_sip: 'delayed SIP' };
const nyDay = (time: number) => dayET.format(time * 1000);

function reference(history: Bars | undefined, nyDate: string) {
  const previous = history?.bars.filter((bar) => nyDay(bar.time) < nyDate).at(-1);
  return previous ? previous.raw_close ?? previous.close : null;
}

export function MarketChart({ symbol, symbols, select, demo, authenticated, assetName, explorer = false }: {
  symbol: string; symbols: string[]; select: (symbol: string) => void; demo: boolean; authenticated: boolean; assetName?: string; explorer?: boolean;
}) {
  const t = useText();
  const [daily, setDaily] = useState(false);
  const [mode, setMode] = useState<ChartSource>(demo ? 'replay' : 'market');
  const [watch, setWatch] = useState<Record<string, Bars>>({});
  const [clock, setClock] = useState(Date.now);
  const stream = useMarketStream(mode === 'market', [...symbols, symbol], authenticated);
  const symbolKey = JSON.stringify(symbols);
  useEffect(() => {
    const controller = new AbortController();
    const tracked: string[] = JSON.parse(symbolKey);
    setWatch({});
    const load = () => {
      for (const asset of tracked) void marketBars(asset, true, controller.signal, mode).then((result) => {
        if (!controller.signal.aborted && result.bars.length) setWatch((old) => ({ ...old, [asset]: result }));
      }).catch(() => { /* The selected chart reports failures separately. */ });
    };
    load();
    const interval = mode === 'market' ? window.setInterval(load, 120_000) : undefined;
    return () => { controller.abort(); window.clearInterval(interval); };
  }, [symbolKey, mode]);
  useEffect(() => {
    if (mode !== 'market') return;
    const interval = window.setInterval(() => setClock(Date.now()), 5_000);
    return () => window.clearInterval(interval);
  }, [mode]);

  return <section className="panel market-panel" aria-labelledby="market-heading">
    <div className="panel-head market-heading">
      <div><h2 id="market-heading">{explorer ? `${symbol} · ${assetName ?? names[symbol] ?? symbol}` : t('Market overview')}</h2><p>{t('U.S. market sessions · Hong Kong time')}</p></div>
      <div className="market-controls">
        <div className="segmented" aria-label={t("Chart source")}>
          <button aria-pressed={mode === 'market'} onClick={() => setMode('market')}>{t('Market')}</button>
          <button aria-pressed={mode === 'replay'} onClick={() => setMode('replay')}>{t('Replay')}</button>
        </div>
        <div className="segmented" aria-label={t("Chart range")}>
          <button aria-pressed={!daily} onClick={() => setDaily(false)}>1D</button>
          <button aria-pressed={daily} onClick={() => setDaily(true)}>1M</button>
        </div>
      </div>
    </div>
    {!explorer && <div className="watchlist" aria-label={t("Watchlist")}>
      {symbols.map((asset) => {
        const history = watch[asset];
        const last = history?.bars.at(-1);
        const trade = mode === 'market' ? stream.trades[asset] : undefined;
        const price = trade?.price ?? last?.raw_close ?? last?.close;
        const previous = reference(history, trade?.ny_date ?? (last ? nyDay(last.time) : ''));
        const age = Math.max(clock, Date.now()) - Date.parse(trade?.at ?? '');
        const maxAge = stream.state?.feed === 'delayed_sip' ? 17 * 60_000 : 120_000;
        const fresh = stream.state?.phase === 'connected' && age <= maxAge && age >= -5_000;
        const move = price && previous ? price / previous - 1 : null;
        return <button key={asset} className="watch-item" aria-pressed={asset === symbol} onClick={() => select(asset)}
          title={`${names[asset] ?? asset} · ${trade ? dateHKT(trade.at) : 'Last completed session close'}`}
          style={{ '--asset': colors[asset] ?? '#537399' } as React.CSSProperties}>
          <strong><i className="dot" />{asset}</strong><span>{price ? money(price) : '—'}</span>
          {move !== null && <small className={move >= 0 ? 'gain' : 'loss'}>{signed(move)}</small>}
          {trade && <small>{!fresh ? 'Last trade' : stream.state?.feed === 'delayed_sip' ? 'Delayed' : feedName[stream.state?.feed ?? '']}</small>}
        </button>;
      })}
    </div>}
    <SymbolChart key={`${symbol}/${mode}/${daily}`} symbol={symbol} daily={daily} history={watch[symbol]} source={mode}
      stream={stream} clock={clock} assetName={assetName} />
  </section>;
}

function SymbolChart({ symbol, daily, history, source, stream, clock, assetName }: {
  symbol: string; daily: boolean; history?: Bars; source: ChartSource; stream: Stream; clock: number; assetName?: string;
}) {
  const t = useText();
  const main = useBars(symbol, daily, source, daily ? 0 : stream.backfill);
  const extra = useBars(symbol, false, source, stream.backfill, daily && source === 'market');
  const minute = daily ? extra.data : main.data;
  const calendar = minute?.session ?? main.data?.session;
  const state = stream.state;
  const feed = state?.feed ?? minute?.feed;
  const day = calendar?.ny_date;
  const events = source === 'market' ? stream.bars[symbol] : undefined;
  const matchingHistory = Boolean(minute?.feed && minute.feed === feed && minute.ny_date === day);
  const minutes = useMemo(() => {
    const bars = new Map<number, Bar>();
    if (matchingHistory) for (const bar of minute?.bars ?? []) bars.set(bar.time, bar);
    for (const item of Object.values(events ?? {})) {
      if (item.ny_date === day) bars.set(item.bar.time, item.bar);
    }
    return [...bars.values()].sort((a, b) => a.time - b.time);
  }, [minute, events, day, matchingHistory]);

  const useFeed = source === 'market' && (matchingHistory || minutes.length > 0);
  const lastMinute = minutes.at(-1);
  const trade = source === 'market' && stream.trades[symbol]?.ny_date === day ? stream.trades[symbol] : undefined;
  const barAt = lastMinute ? new Date(lastMinute.time * 1000).toISOString() : null;
  const at = trade && (!barAt || trade.at > barAt) ? trade.at : barAt;
  const age = Math.max(clock, Date.now()) - Date.parse(at ?? '');
  const delayed = feed === 'delayed_sip';
  const connected = state?.phase === 'connected' && state.symbols.includes(symbol);
  const fresh = age >= -5000 && age <= (delayed ? 17 * 60_000 : 120_000);
  const marketOpen = Boolean(calendar?.open && Date.now() < Date.parse(calendar.closes_at));
  const stateName = source === 'replay' ? 'Replay' : !calendar ? 'Loading' : !marketOpen ? 'Market closed'
    : delayed && fresh && (connected || matchingHistory) ? 'Delayed'
    : connected && fresh ? t('Live · {feed}', { feed: feedName[feed ?? ''] })
    : state?.phase === 'unavailable' ? 'Unavailable'
    : !connected ? 'Reconnecting'
    : 'Stale';
  const connectionNote = calendar && !marketOpen && state?.phase !== 'connected' && source === 'market'
    ? ` · ${t(state?.phase === 'unavailable' ? 'Feed unavailable' : 'Reconnecting')}` : '';
  const chart = useMemo(() => {
    const data = main.data ?? minute;
    if (!data || source === 'replay' || !useFeed) return main.data;
    const label = `Alpaca ${feedName[feed ?? '']}`;
    if (!daily) return { ...data, bars: minutes, source: label, ny_date: day ?? null, market_at: barAt };
    if (!main.data || !matchingHistory || !minutes.length || !calendar ||
        main.data.bars.some((bar) => nyDay(bar.time) === day)) return main.data;
    const bar: Bar = { time: Date.parse(calendar.closes_at) / 1000, open: minutes[0].open, close: minutes.at(-1)!.close,
      high: Math.max(...minutes.map((item) => item.high)), low: Math.min(...minutes.map((item) => item.low)),
      volume: minutes.reduce((total, item) => total + item.volume, 0) };
    return { ...main.data, bars: [...main.data.bars, bar],
      source: `${main.data.source} daily · Current session ${label}`, market_at: barAt };
  }, [main.data, minute, source, useFeed, daily, feed, minutes, day, barAt, matchingHistory, calendar]);
  const last = chart?.bars.at(-1);
  const price = trade?.price ?? lastMinute?.close ?? last?.raw_close ?? last?.close;
  const referenceDay = trade?.ny_date ?? (lastMinute ? day : last ? nyDay(last.time) : day);
  const prev = matchingHistory && referenceDay === day && minute?.previous_close
    ? minute.previous_close : reference(history ?? (daily ? main.data : undefined), referenceDay ?? '');
  const move = price && prev ? price / prev - 1 : null;
  return <>
    <div className="quote-row">
      <span className="asset-avatar" style={{ '--asset': colors[symbol] ?? '#537399' } as React.CSSProperties}>{symbol.slice(0, 2)}</span>
      <div><strong>{symbol}</strong><small>{assetName ?? names[symbol] ?? 'U.S. market'}</small></div>
      <div className="last-price"><strong>{price ? money(price) : '—'}</strong>
        <small className={move === null ? '' : move >= 0 ? 'gain' : 'loss'}>{t('Session change') + ' ' + (move === null ? '—' : signed(move))}</small>
      </div>
    </div>
    <Candles data={chart} daily={daily} />
    <div className="market-meta">
      <span role="status"><i className="dot" />{t(stateName)}{connectionNote}{feed === 'iex' && source === 'market' ? ' · ' + t('IEX exchange coverage') : ''}</span>
      {trade && <span>{t('Last trade')} · Alpaca {feedName[feed ?? '']} · {dateHKT(trade.at)}</span>}
      <span>{t('Last bar')} {dateHKT(chart?.market_at)}</span>
      <span>{t('Candles')} · {chart?.source ?? t('Awaiting data')}{chart?.fallback && !useFeed ? ' ' + t('fallback') : ''}</span>
      {prev && source === 'market' && <span>{t('Prior close')} · {matchingHistory && minute?.previous_close ? `Alpaca ${feedName[feed ?? '']}` : 'Yahoo Finance'}</span>}
    </div>
    {calendar && <div className="market-meta">
      <span>{t(marketOpen ? 'Market open' : 'Market closed')} · {chart?.ny_date && chart.ny_date !== calendar.ny_date
        ? `${t('Last available session')} ${chart.ny_date} NY` : `${t('Session')} ${calendar.ny_date} NY`}</span>
      <span>{t('Next regular open')} {dateHKT(calendar.next_open)}</span>
      <span>{t(marketOpen ? 'Current session' : 'Last completed session')} · {dateHKT(calendar.opens_at)} – {dateHKT(calendar.closes_at)}</span>
    </div>}
    {main.error && !chart?.bars.length && <p className="inline-error" role="status">{main.error}</p>}
  </>;
}

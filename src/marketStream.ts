import { useEffect, useRef, useState } from 'react';
import { api, type Bar } from './api';

export type Trade = { type: 'trade'; symbol: string; at: string; ny_date: string; price: number };
type ProviderBar = { type: 'bar'; symbol: string; at: string; ny_date: string; bar: Bar; correction: boolean };
type FeedState = { type: 'state'; phase: string; epoch: number; feed: string; symbols: string[] };
type Event = FeedState | Trade | ProviderBar | { type: 'backfill' };
export type Stream = {
  state?: FeedState; trades: Record<string, Trade>; bars: Record<string, Record<number, ProviderBar>>; backfill: number;
};
const initial: Stream = { trades: {}, bars: {}, backfill: 0 };

export function useMarketStream(enabled: boolean, symbols: string[], authenticated: boolean) {
  const [stream, setStream] = useState<Stream>(initial);
  const socket = useRef<WebSocket | undefined>(undefined);
  const subscription = JSON.stringify({ symbols: [...new Set(symbols)] });
  const desired = useRef(subscription);
  desired.current = subscription;
  useEffect(() => {
    if (!enabled) {
      setStream(initial);
      return;
    }
    let running = true;
    let timer = 0;
    let delay = 1000;
    function retry() {
      timer = window.setTimeout(begin, delay);
      delay = Math.min(delay * 2, 30_000);
    }
    async function begin() {
      let protocols: string[] | undefined;
      if (authenticated) {
        try {
          const { ticket } = await api<{ ticket: string }>('/market/stream-ticket');
          protocols = ['tavreniq', `ticket.${ticket}`];
        } catch {
          if (running) { setStream(initial); retry(); }
          return;
        }
      }
      if (!running) return;
      const url = new URL('/api/market/stream', window.location.href);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      const connection = new WebSocket(url, protocols);
      socket.current = connection;
      connection.onopen = () => { if (running) connection.send(desired.current); };
      connection.onmessage = (message) => {
        if (!running || socket.current !== connection) return;
        const event: Event = JSON.parse(message.data);
        const allowed = (JSON.parse(desired.current) as { symbols: string[] }).symbols;
        if (event.type === 'state' && event.phase === 'connected') delay = 1000;
        setStream((previous) => {
          if (event.type === 'state') {
            const newEpoch = event.epoch !== previous.state?.epoch && event.phase === 'connected';
            return { ...previous, state: event, ...(newEpoch ? { bars: {}, trades: {}, backfill: previous.backfill + 1 } : {}) };
          }
          if (event.type === 'backfill') return { ...previous, backfill: previous.backfill + 1 };
          if (!allowed.includes(event.symbol) || previous.state?.phase !== 'connected' ||
              !previous.state.symbols.includes(event.symbol)) return previous;
          if (event.type === 'trade') {
            if (previous.trades[event.symbol]?.at > event.at) return previous;
            return { ...previous, trades: { ...previous.trades, [event.symbol]: event } };
          }
          const old = previous.bars[event.symbol] ?? {};
          if (old[event.bar.time]?.correction && !event.correction) return previous;
          const firstDate = Object.values(old)[0]?.ny_date;
          if (firstDate && firstDate > event.ny_date) return previous;
          const bars = firstDate === event.ny_date ? old : {};
          return { ...previous, bars: { ...previous.bars, [event.symbol]: { ...bars, [event.bar.time]: event } } };
        });
      };
      connection.onclose = () => {
        if (!running) return;
        setStream((previous) => ({ ...initial, backfill: previous.backfill + 1,
          state: previous.state && { ...previous.state, phase: 'reconnecting', symbols: [] } }));
        retry();
      };
      connection.onerror = () => connection.close();
    }
    void begin();
    return () => {
      running = false;
      window.clearTimeout(timer);
      if (socket.current?.readyState === WebSocket.OPEN) socket.current.send('{"symbols":[]}');
      socket.current?.close();
      socket.current = undefined;
    };
  }, [enabled, authenticated]);

  useEffect(() => {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(subscription);
  }, [subscription]);
  return stream;
}

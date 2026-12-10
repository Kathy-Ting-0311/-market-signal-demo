import { currentLocale, inCurrency, number, translate } from './i18n';

export const names: Record<string, string> = {
  SPY: 'S&P 500 ETF', VXUS: 'International equities', BND: 'U.S. bonds',
  AAPL: 'Apple', MSFT: 'Microsoft', NVDA: 'NVIDIA', USD: 'U.S. dollar cash',
};
export const colors: Record<string, string> = {
  SPY: '#40567E', VXUS: '#77649B', BND: '#4B8279',
  USD: '#A7BBD5', AAPL: '#CC7946', MSFT: '#8F649F', NVDA: '#6C9850',
};
export const money = (n: number) => inCurrency(n, 'USD');
export const pct = (n: number, digits = 1) => number(n, { style: 'percent', minimumFractionDigits: digits, maximumFractionDigits: digits });
export const signed = (n: number, digits = 2) => (n > 0 ? '+' : n < 0 ? '−' : '') + pct(Math.abs(n), digits);
export const dateHKT = (time: string | null | undefined) => time
  ? new Intl.DateTimeFormat(currentLocale(), { timeZone: 'Asia/Hong_Kong', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(time)) + ' HKT'
  : '—';

export type Currency = 'USD' | 'HKD';
export type Fx = {
  rate: number | null; status: 'fresh' | 'stale' | 'unavailable'; market_at: string | null;
  fetched_at: string | null; provider: string; convention: string; previous: number | null; change: number | null; change_pct: number | null;
};
export const valuation = (usd: number, currency: Currency, fx?: Fx) =>
  currency === 'HKD' && fx?.rate ? inCurrency(usd * fx.rate, 'HKD') : money(usd);
export const returnText = (value?: number | null) => value == null ? translate(currentLocale(), 'Unavailable') : signed(value);
export type Session = { open: boolean; ny_date: string; opens_at: string; closes_at: string; next_open: string };
export type Withdrawal = {
  amount: number; currency: Currency; usd_required: number | null; rate: number | null;
  market_at: string | null; status: 'verified' | 'waiting_fx';
};
export type Performance = {
  usd: number | null; hkd: number | null; pnl_usd: number | null; flows: number | null; flow_usd: number | null; assumed_flow_times?: boolean;
};

export type Bar = { time: number; open: number; high: number; low: number; close: number; volume: number; raw_close?: number };
export type Bars = {
  symbol: string; status: string; source: string; adjustment: string; replay: boolean; simulated: boolean;
  feed?: string; fallback?: boolean; previous_close?: number | null;
  session_open: boolean; ny_date: string | null; session: Session; market_at: string | null; fetched_at: string | null; bars: Bar[];
};
export type Config = { symbols: string[]; mode: string; mode_label: string; replay: boolean; market_time: string; account: string; submission_open: boolean; stream_auth: boolean; onboarding_complete: boolean; session: Session };
export type AutoTradeLimits = {
  max_notional: number; daily_notional: number; max_orders_per_day: number;
  symbols: string[] | null; triggers: string[]; poll_seconds: number; allow_waiting_signal: boolean;
};
export type AutoTradeUsage = {
  date: string | null; submitted: number; submitted_notional: number; dry_runs: number; dry_run_notional: number;
};
export type AutoTradeEvent = {
  id: number; ny_date: string | null; created_at: string; outcome: string; reason: string | null;
  symbol: string | null; side: string | null; quantity: number | null; notional: number | null;
  draft_id: string | null; client_order_id: string | null; detail: string | null;
};
export type AutoTradeState = {
  deployment_enabled: boolean; available: boolean; live_allowed: boolean; mode: string;
  enabled: boolean; dry_run: boolean; halted: boolean; halt_reason: string | null; failures: number;
  updated_at: string; limits: AutoTradeLimits; usage: AutoTradeUsage; events: AutoTradeEvent[];
};
export type AllocationRow = {
  symbol: string; current: number; target: number | null; gap: number | null;
  target_amount: number | null; after_outstanding: number | null; tolerance: number | null; post_trade: number | null;
};
export type Position = { symbol: string; quantity: number; price: number; value: number; daily_pnl: number; unrealized_pnl: number; price_at?: string | null; price_time_kind?: string; sellable_quantity?: number };
export type Assessment = {
  capacity: string; tolerance: string; category: string; experience: string;
  capacity_notes: string[]; tolerance_notes: { answer: string; category: string }[];
  explanation: string; withdrawal?: Withdrawal; eligible: string[]; stock_cap: number;
  constraints: { equity_cap: number; cash_floor: number; vol_budget: number; caps: number[] };
};
export type Draft = {
  id: string; symbol: string; side: 'buy' | 'sell'; quantity: number; limit_price: number; time_in_force: string;
  mode: string; mode_label: string; account: string; estimated_amount: number; reason: string;
  trigger: string; review_status: string; remaining_breaches: string[]; dependency: string | null; target_version: number;
  constraints_review?: ConstraintReview; auto?: boolean; auto_at?: string;
  expires_at: string; post_trade: Record<string, number>; quote: { price: number; timestamp: string; source: string };
};
export type Order = Draft & {
  client_order_id: string; brokerage_id?: string; status: string; approved_at: string;
  filled_qty?: number; filled_avg_price?: number; filled_at?: string; message?: string;
};
export type OpenOrder = Pick<Order, 'symbol' | 'side' | 'quantity' | 'limit_price' | 'client_order_id' | 'status' | 'filled_qty'>
  & Partial<Pick<Order, 'approved_at' | 'message' | 'auto'>>;
export type Portfolio = {
  account: string; value: number; cash: number; daily_pnl: number; buying_power: number; positions: Position[];
  allocation: AllocationRow[]; assessment: Assessment | null; target_note?: string; draft: Draft | null; review: Rebalance; fx: Fx; performance: Performance; observed_at?: string; breaches: string[]; fallback: string | null; active: OpenOrder[]; projection: Projection | null;
};
export type Backtest = {
  samples: number; train_samples: number; validation_samples: number; validation_start: string; test_start: string;
  alpha: number; mae: number; zero_mae: number; direction: number; always_up: number;
  strategy_return: number; strategy_drawdown: number; strategy_trades: number;
  hold_return: number; hold_drawdown: number; hold_trades: number;
};
export type Signal = {
  symbol: string; action: string; predicted: number | null; threshold: number;
  generated_at: string | null; ny_date?: string; ny_start?: string; ny_end?: string; data_at: string | null; start?: string; end?: string; expires_at?: string;
  status: string; backtest: Backtest | null;
};
export type Rebalance = {
  draft: Draft | null; breaches: string[]; message: string; status: string; projected_breaches?: string[] | null;
  constraints_review?: ConstraintReview; shock_symbols?: string[];
  target_version?: number; target_reason?: string; outstanding?: OpenOrder[]; cash_required_usd?: number; withdrawal?: Withdrawal;
};
export type RebalanceComparison = {
  start: string; end: string; sessions: number; skipped_fx_sessions: number; starting_usd: number; external_flows_usd: number;
  strategies: Record<string, { usd: number; hkd: number | null; drawdown: number; trades: number; turnover: number; drift: number; outside_limits: number }>;
};
export type Point = { return: number; volatility: number };
export type Projection = {
  horizon_days: number; paths: number; start: number;
  annual: { mean: number; median: number; p05: number; p95: number; volatility: number };
  risk: { var_95: number; var_99: number; es_95: number };
  fan: { day: number; median: number; p05: number; p25: number; p75: number; p95: number }[];
  histogram: { edges: number[]; counts: number[] };
};
export type ReportData = {
  assessment: Assessment; allocation: AllocationRow[]; source: string; generated_at: string; samples: number;
  period: [string, string] | null; frontier: Point[]; recommended: Point | null; current: Point | null;
  comparison_baseline?: Point; asset_caps?: Record<string, number>; target_note?: string; target_reason?: string;
  fallback: string | null; benchmark_weights: Record<string, number>; projection: Projection | null;
  backtest: { date: string; portfolio: number; benchmark: number; portfolio_hkd: number | null; benchmark_hkd: number | null; drawdown: number; benchmark_drawdown: number }[];
};
export type Question = { id: string; prompt: string; options: Record<string, string> | null };
export type Answers = Record<string, string | number>;
export type QuestionnaireData = { questions: Question[]; answers: Answers; step: number; assessment: Assessment | null };

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly fields?: Record<string, string>) { super(message); }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.method === 'POST') {
    headers.set('Content-Type', 'application/json');
    headers.set('X-Tavreniq-Action', '1');
  }
  const response = await fetch('/api' + path, { ...options, headers, cache: 'no-store' });
  if (response.status === 401) throw new ApiError('Sign in as the configured account owner by reopening the dashboard.', 401);
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    throw new ApiError(typeof data?.detail === 'string' ? data.detail : data?.errors
      ? 'Review the highlighted answers.' : 'Tavreniq’s API is unavailable. Check the FastAPI service.', response.status, data?.errors);
  }
  return data as T;
}
export type ChartSource = 'market' | 'replay';
export const marketBars = (symbol: string, daily: boolean, signal?: AbortSignal, source?: ChartSource) =>
  api<Bars>(`/market/bars?symbol=${encodeURIComponent(symbol)}&range=${daily ? '1mo&interval=1d' : '1d&interval=1m'}&source=${source ?? 'default'}`, { signal });

export const messageOf = (error: unknown) => error instanceof Error ? error.message : 'The request could not be completed.';

export type Asset = { symbol: string; name: string; kind: 'stock' | 'etf' };
export type AssetSelections = { watchlist: Asset[]; analysis: Asset[] };
export type AllocationEstimate = Point & { weights: Record<string, number>; equity: number; drawdown: number };
export type CustomAnalysis = {
  id: number; baseline: AllocationEstimate; custom: AllocationEstimate;
  source: string; period: [string, string]; samples: number; excluded: Record<string, string>; restrictions: string[];
  constraints: { cash_floor: number; equity_cap: number; vol_budget: number; caps: Record<string, number> };
};

export type Goal = { amount: number; currency: Currency; target_date: string };
export type GoalData = {
  goal: Goal | null;
  cumulative: { amount_usd: number | null; from: string | null; through: string | null; note: string | null };
};
export type DailyRecord = {
  date: string; close_at: string; beginning_equity: number; ending_equity: number; net_flows: number;
  pnl: number; return_usd: number | null; return_hkd: number | null; flow_times_known: boolean;
};
export type Day = { date: string; status: 'recorded' | 'missing' | 'closed' | 'pending'; record: DailyRecord | null };
export type CalendarData = { month: string; days: Day[]; mode: string; replay: boolean; note: string | null };
export type FillNotification = Order & {
  brokerage_id: string; company_name: string; position_qty: number | null;
  filled_qty: number; filled_avg_price: number; fees?: number | null;
};

export type Constraint = { code: 'cash' | 'equity' | 'position' | 'volatility'; symbol: string | null; value: number };
export type ConstraintReview = {
  current: Constraint[]; remaining?: Constraint[]; cash_before?: number; cash_after?: number; wait_for_proceeds?: boolean;
};
export type AlertType = 'risk_breach' | 'draft_ready' | 'draft_invalid' | 'shock_started' | 'shock_ended' |
  'order_partial' | 'order_filled' | 'order_rejected' | 'order_reconciling';
export type Alert = { id: number; event_type: AlertType; mode: string; read_at: string | null; created_at: string;
  payload: Partial<ConstraintReview> & {
    draft_id?: string | null; replacement_id?: string | null; symbol?: string; side?: string; quantity?: number;
    trigger?: string; cause?: string; move?: number; source_at?: string; feed?: string; holding?: boolean; active?: boolean;
    filled?: number; remaining_shares?: number; average?: number | null; position?: number | null; broker_message?: string | null;
  };
};
export type AlertList = { items: Alert[]; unread: number; before: number | null };
export type AlertReview =
  | { resource: 'plan'; state: 'current' | 'expired' | 'replaced' | 'submitted'; portfolio: Portfolio }
  | { resource: 'order'; state?: 'unavailable'; order?: Order }
  | { resource: 'market'; state: string; asset?: Asset; observation?: Alert['payload'] };

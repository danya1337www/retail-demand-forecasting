

export type Confidence = "высокая" | "средняя" | "низкая";
export type DecisionAction = "принято" | "изменено" | "отклонено" | "принято автоматически";


export interface Recommendation {
  id: number;
  created_at: string;
  store: number;
  delivery_date: string;
  as_of: string;
  cutoff: string;
  sku: number;
  category_group: number;
  name?: string;
  group?: string;
  model_version: string;
  reference_qty: number;
  reference_stockout_hours?: number | null;
  sales_context?: Partial<Record<"lag_7" | "lag_14" | "lag_28" | "mean_7" | "mean_14", number>>;
  confidence_context?: {
    history_days: number | null;
    required_history_days: number;
    upper_gap_pct: number | null;
    max_upper_gap_pct: number;
    within_upper_gap: boolean;
  };
  order_quantile?: number | null;
  recommended_qty: number;
  p50: number;
  p80: number;
  confidence: Confidence;
  reasons: string[];
  fallback_used: boolean;
  fallback_reason: string | null;
  autopilot_eligible: boolean;
}


export interface SavedDecision {
  id: number;
  recommendation_id: number;
  final_qty: number;
  action: DecisionAction;
  comment: string | null;
}

export interface RecommendationResponse {
  items: Recommendation[];
  latest_decisions: Record<string, SavedDecision>;
  weather_enabled: boolean;
}

export interface StoresResponse {
  stores: number[];
  as_of: string;
  demo: boolean;
  delivery_date: string;
  first_delivery: string;
  last_delivery: string;
  lead_days: number;
}

export interface DecisionItemPayload {
  recommendation_id: number;
  final_qty: number;
  action: DecisionAction;
  comment: string | null;
}

export interface DecisionsResponse {
  items: Array<SavedDecision & { sku: number }>;
  csv: string;
}

export interface ReviewResponse {
  items: Array<Record<string, unknown>>;
  totals: Record<string, number>;
  pending: boolean;
}


export interface ReviewRecommendation {
  id: number;
  sku: number;
  category_group: number;
  reference_qty: number;
  recommended_qty: number;
  p50: number;
  p80: number;
  confidence: Confidence;
  model_version: string;
}

export interface ReviewDecision {
  id: number;
  recommendation_id: number;
  final_qty: number;
  action: DecisionAction;
  comment: string | null;
}

export interface ReviewOutcome {
  id: number;
  recommendation_id: number;
  decision_id: number | null;
  actual_sales: number;
  stockout_hours: number | null;
  recovered_demand: number;
  recommended_sold: number;
  recommended_waste: number;
  recommended_short: number;
  manager_sold: number | null;
  manager_waste: number | null;
  manager_short: number | null;
}

export interface ReviewJournalItem {
  recommendation: ReviewRecommendation;
  decision: ReviewDecision | null;
  outcome: ReviewOutcome | null;
}

export interface ReviewTotalsRow {
  rows: number;
  sold: number;
  waste: number;
  short: number;
}

export interface ReviewPayload {
  items: ReviewJournalItem[];
  totals: Record<string, ReviewTotalsRow>;
  pending: boolean;
}


export interface JournalQuality {
  decisions: number | null;
  acceptance_rate: number | null;
  average_edit: number | null;
  up_rate: number | null;
  down_rate: number | null;
  forecast_rows: number | null;
  wape_14d: number | null;
  test_wape: number | null;
  date_from?: string;
  date_to_exclusive?: string;
  warning?: boolean | null;
}

export interface PolicyMetrics {
  waste: number | null;
  short_days: number | null;
  fill: number | null;
  profit_per_store?: number;
  waste_pieces?: number;
  short_demand?: number | null;
}

export interface EvaluationSlice {
  rows?: number;
  policies?: Record<string, PolicyMetrics>;
  forecast?: Record<string, { wape: number | null }>;
  quantiles?: Record<string, { calibration: number | null }>;
}

export interface AblationMetrics {
  validation: number | null;
  test: number | null;
}


export interface MetricsPayload {
  generated_at?: string;
  report_refreshing?: boolean;
  journal?: JournalQuality | null;
  evaluation?: { clean?: EvaluationSlice; all?: EvaluationSlice };
  ablation?: Record<string, AblationMetrics>;
  summary?: { profit_rub: number; profit_pct: number | null; waste_pp: number | null } | null;
  units?: { note: string };
  distribution?: { labels: string[]; last_week: number[]; gbm_recovered_quantile: number[] };
  recovery?: { rows: number; uncorrected: { mape: number | null }; recovered: { mape: number | null } };
  monthly?: MonthlyResults;
  [key: string]: unknown;
}

export interface MonthlyVolume {
  ordered: number;
  sold: number;
  waste: number;
  missed: number;
  waste_rate: number | null;
  missed_rate: number | null;
  wape: number | null;
  revenue_rub: number;
  profit_rub: number;
}

export interface MonthlyResults {
  replay_csv?: string;
  start: string;
  end: string;
  days: number;
  stores: number;
  rows: number;
  estimated_rows: number;
  options: Record<"median" | "manager_plan" | "model" | "goal", MonthlyVolume>;
  leading_groups: Partial<Record<"extra_waste" | "avoided_shortage", { name: string; pieces: number }>>;
  manager: {
    rows: number;
    stores: number;
    days: number;
    start: string;
    end: string;
    options: Record<"median" | "model" | "manager" | "goal", MonthlyVolume>;
  } | null;
  economics: { price_per_piece: number; cost_per_piece: number };
  waste_breakdown: {
    net_pieces: number;
    extra_pieces: number;
    saved_pieces: number;
    products: Array<{
      sku: number;
      group: number;
      baseline_waste: number;
      model_waste: number;
      extra_waste: number;
      added_sales: number;
      profit_delta_rub: number;
    }>;
  };
  cap_trial: { pct_of_median: number; skus: number; volume: MonthlyVolume } | null;
  order_calibration?: { accepted: boolean; previous: MonthlyVolume; candidate: MonthlyVolume };
  portfolio_calibration?: { order_pct: number; volume: MonthlyVolume };
  recovery_wape: { rows: number; before: number | null; after: number | null };
}

export interface MetricsResponse {
  journal?: Record<string, unknown>;
  [key: string]: unknown;
}

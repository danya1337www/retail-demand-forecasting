

import type {
  Confidence,
  DecisionAction,
  DecisionItemPayload,
  DecisionsResponse,
  Recommendation,
  RecommendationResponse,
  SavedDecision,
} from "./types";


export const QUANTITY_TOLERANCE = 1e-8;

export type RowStatus = "pending" | "accepted" | "changed" | "excluded";

export interface RowSnapshot {
  status: RowStatus;
  qty: number;
  auto: boolean;
  invalid: boolean;
  rawQty: string;
  error: string;
}

export interface OrderRow {
  id: number;
  sku: number;
  categoryGroup: number;
  name?: string;
  group?: string;
  modelVersion: string;
  rec: number;
  reference: number;
  referenceStockoutHours?: number;
  salesContext?: Recommendation["sales_context"];
  confidenceContext?: Recommendation["confidence_context"];
  orderQuantile?: number;
  p50: number;
  p80: number;
  confidence: Confidence;
  reasons: string[];
  fallbackUsed: boolean;
  fallbackReason: string | null;
  autopilotEligible: boolean;
  qty: number;
  rawQty: string;
  invalid: boolean;
  error: string;
  status: RowStatus;
  auto: boolean;
  comment: string;
  saved: SavedDecision | null;
  previous: RowSnapshot | null;
}

export function near(first: number, second: number): boolean {
  return Math.abs(first - second) < QUANTITY_TOLERANCE;
}


export function statusForQuantity(qty: number, rec: number): RowStatus {
  if (near(qty, rec)) return "accepted";
  if (qty === 0) return "excluded";
  return "changed";
}

export function statusFromAction(action: DecisionAction): RowStatus {
  if (action === "отклонено") return "excluded";
  if (action === "изменено") return "changed";
  return "accepted";
}

export function actionFor(row: Pick<OrderRow, "status" | "auto" | "qty" | "rec">): DecisionAction {
  if (row.status === "excluded") return "отклонено";
  if (row.auto && row.status === "accepted") return "принято автоматически";
  return near(row.qty, row.rec) ? "принято" : "изменено";
}

export function isReviewed(row: Pick<OrderRow, "status" | "invalid">): boolean {
  return row.status !== "pending" && !row.invalid;
}

function snapshot(row: OrderRow): RowSnapshot {
  return {
    status: row.status,
    qty: row.qty,
    auto: row.auto,
    invalid: row.invalid,
    rawQty: row.rawQty,
    error: row.error,
  };
}

function withStatus(row: OrderRow, qty: number): OrderRow {
  return { ...row, qty, status: statusForQuantity(qty, row.rec), auto: false };
}

export function setQuantity(row: OrderRow, rawValue: string): OrderRow {
  const value = Number(rawValue);
  if (rawValue.trim() === "" || !Number.isFinite(value) || value < 0) {
    return {
      ...row,
      invalid: true,
      rawQty: rawValue,
      error: "Введите конечное число не меньше 0",
      status: "pending",
      auto: false,
    };
  }
  return { ...withStatus(row, value), invalid: false, rawQty: "", error: "" };
}

export function adjustQuantity(row: OrderRow, delta: number): OrderRow {
  const start = row.invalid || !Number.isFinite(row.qty) ? row.rec : row.qty;
  const value = Math.max(0, Math.round((start + delta) * 1e6) / 1e6);
  return { ...setQuantity(row, String(value)), previous: row.previous ?? snapshot(row) };
}


export function typeQuantity(row: OrderRow, rawValue: string): OrderRow {
  const trimmed = rawValue.trim();
  const normalized = trimmed.replace(",", ".");
  const value = Number(normalized);
  if (trimmed === "") {
    return {
      ...row,
      invalid: true,
      rawQty: rawValue,
      error: "Введите количество",
      status: "pending",
      auto: false,
    };
  }
  if (!Number.isFinite(value) || value < 0) {
    return {
      ...row,
      invalid: true,
      rawQty: rawValue,
      error: "Введите число не меньше 0",
      status: "pending",
      auto: false,
    };
  }
  if (/[.,]$/.test(trimmed)) {
    return { ...withStatus(row, value), invalid: false, rawQty: rawValue, error: "" };
  }
  if (rawValue === row.rawQty && !row.invalid && near(value, row.qty)) return row;
  return { ...withStatus(row, value), invalid: false, rawQty: "", error: "" };
}

export function acceptRow(row: OrderRow): OrderRow {
  return {
    ...withStatus(row, row.rec),
    invalid: false,
    rawQty: "",
    error: "",
    previous: snapshot(row),
  };
}

export function excludeRow(row: OrderRow): OrderRow {
  return {
    ...row,
    qty: 0,
    invalid: false,
    rawQty: "",
    error: "",
    status: "excluded",
    auto: false,
    previous: snapshot(row),
  };
}

export function restoreRow(row: OrderRow): OrderRow {
  if (row.status !== "excluded") return row;
  const previous = row.previous;
  const qty = previous?.qty ?? row.rec;
  return {
    ...row,
    qty,
    status: previous?.status ?? statusForQuantity(qty, row.rec),
    auto: Boolean(previous?.auto),
    invalid: Boolean(previous?.invalid),
    rawQty: previous?.rawQty ?? "",
    error: previous?.error ?? "",
    previous: null,
  };
}

export function setComment(row: OrderRow, comment: string): OrderRow {
  return { ...row, comment: comment.slice(0, 2000) };
}


export function applyAutoAccept(rows: OrderRow[], enabled: boolean): OrderRow[] {
  return rows.map(row => {
    if (enabled) {
      if (row.status !== "pending" || row.invalid || row.saved || !row.autopilotEligible) return row;
      return { ...row, qty: row.rec, status: "accepted", auto: true, error: "", rawQty: "" };
    }
    if (row.status === "accepted" && row.auto && !row.saved) {
      return { ...row, status: "pending", auto: false };
    }
    return row;
  });
}


export function applyAutoAcceptWithChange(
  rows: OrderRow[],
  enabled: boolean,
): { rows: OrderRow[]; changed: boolean } {
  const next = applyAutoAccept(rows, enabled);
  return { rows: next, changed: next.some((row, index) => row !== rows[index]) };
}

export interface OrderTotals {
  total: number;
  pending: number;
  accepted: number;
  changed: number;
  excluded: number;
  invalid: number;
  reviewed: number;
  quantity: number;
}

export function orderTotals(rows: OrderRow[]): OrderTotals {
  const totals: OrderTotals = {
    total: rows.length,
    pending: 0,
    accepted: 0,
    changed: 0,
    excluded: 0,
    invalid: 0,
    reviewed: 0,
    quantity: 0,
  };
  for (const row of rows) {
    totals[row.status] += 1;
    if (row.invalid) totals.invalid += 1;
    if (isReviewed(row)) totals.reviewed += 1;
    if (!row.invalid && row.status !== "excluded" && Number.isFinite(row.qty)) totals.quantity += row.qty;
  }
  return totals;
}

export function rowsFromResponse(response: RecommendationResponse): OrderRow[] {
  return response.items.map(item => {
    const saved = response.latest_decisions[String(item.sku)] ?? null;
    const matching = saved && saved.recommendation_id === item.id ? saved : null;
    return {
      id: item.id,
      sku: item.sku,
      categoryGroup: item.category_group,
      name: item.name,
      group: item.group,
      modelVersion: item.model_version,
      rec: item.recommended_qty,
      reference: item.reference_qty,
      referenceStockoutHours: item.reference_stockout_hours ?? undefined,
      salesContext: item.sales_context,
      confidenceContext: item.confidence_context,
      orderQuantile: item.order_quantile ?? undefined,
      p50: item.p50,
      p80: item.p80,
      confidence: item.confidence,
      reasons: Array.isArray(item.reasons) ? [...item.reasons] : [],
      fallbackUsed: item.fallback_used,
      fallbackReason: item.fallback_reason,
      autopilotEligible: item.autopilot_eligible,
      qty: matching ? matching.final_qty : item.recommended_qty,
      rawQty: "",
      invalid: false,
      error: "",
      status: matching ? statusFromAction(matching.action) : "pending",
      auto: matching?.action === "принято автоматически",
      comment: matching?.comment ?? "",
      saved: matching,
      previous: null,
    };
  });
}


export class ResponseShapeError extends Error {
  constructor(message = "Сервер вернул данные в неожиданном формате. Обновите страницу и повторите запрос.") {
    super(message);
    this.name = "ResponseShapeError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isConfidence(value: unknown): value is Confidence {
  return value === "высокая" || value === "средняя" || value === "низкая";
}

function isDecisionAction(value: unknown): value is DecisionAction {
  return (
    value === "принято" ||
    value === "изменено" ||
    value === "отклонено" ||
    value === "принято автоматически"
  );
}

function isSavedDecision(value: unknown): value is SavedDecision {
  if (!isRecord(value)) return false;
  return (
    isFiniteNumber(value.id) &&
    isFiniteNumber(value.recommendation_id) &&
    isFiniteNumber(value.final_qty) &&
    isDecisionAction(value.action) &&
    (value.comment === null || typeof value.comment === "string")
  );
}

function isRecommendationItem(value: unknown): value is Recommendation {
  if (!isRecord(value)) return false;
  return (
    isFiniteNumber(value.id) &&
    isFiniteNumber(value.sku) &&
    isFiniteNumber(value.category_group) &&
    typeof value.model_version === "string" &&
    isFiniteNumber(value.reference_qty) &&
    isFiniteNumber(value.recommended_qty) &&
    isFiniteNumber(value.p50) &&
    isFiniteNumber(value.p80) &&
    isConfidence(value.confidence) &&
    Array.isArray(value.reasons) &&
    value.reasons.every((reason: unknown) => typeof reason === "string") &&
    typeof value.fallback_used === "boolean" &&
    (value.fallback_reason === null || typeof value.fallback_reason === "string") &&
    typeof value.autopilot_eligible === "boolean"
  );
}


export function readRecommendationResponse(value: unknown): RecommendationResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) throw new ResponseShapeError();
  const items = value.items.filter(isRecommendationItem);
  if (items.length !== value.items.length) throw new ResponseShapeError();

  const latest: Record<string, SavedDecision> = {};
  if (isRecord(value.latest_decisions)) {
    for (const [key, entry] of Object.entries(value.latest_decisions)) {
      if (isSavedDecision(entry)) latest[key] = entry;
    }
  }

  return {
    items,
    latest_decisions: latest,
    weather_enabled: value.weather_enabled === true,
  };
}

function isDecisionItem(value: unknown): value is SavedDecision & { sku: number } {
  if (!isRecord(value) || !isSavedDecision(value)) return false;
  return isFiniteNumber(value["sku"]);
}


export function readDecisionsResponse(value: unknown): DecisionsResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new ResponseShapeError(
      "Сервер вернул неожиданный ответ на сохранение. Обновите страницу и повторите отправку.",
    );
  }
  const items = value.items.filter(isDecisionItem);
  if (items.length !== value.items.length) {
    throw new ResponseShapeError(
      "Сервер вернул неожиданный ответ на сохранение. Обновите страницу и повторите отправку.",
    );
  }
  return { items, csv: typeof value.csv === "string" ? value.csv : "" };
}

export function decisionPayload(rows: OrderRow[]): DecisionItemPayload[] {
  return rows.map(row => ({
    recommendation_id: row.id,
    final_qty: row.qty,
    action: actionFor(row),
    comment: row.comment.trim() ? row.comment.trim() : null,
  }));
}


export function responseConfirms(
  payload: DecisionItemPayload[],
  saved: Array<{ recommendation_id: number }>,
): boolean {
  if (payload.length === 0 || saved.length !== payload.length) return false;
  const expected = new Set(payload.map(item => item.recommendation_id));
  const seen = new Set<number>();
  for (const item of saved) {
    if (!expected.has(item.recommendation_id) || seen.has(item.recommendation_id)) return false;
    seen.add(item.recommendation_id);
  }
  return seen.size === expected.size;
}


export function saveBlockedReason(rows: OrderRow[], dirty: boolean, saving: boolean): string | null {
  if (saving) return "Отправляем заказ";
  if (rows.length === 0) return "Нет позиций для сохранения";
  const totals = orderTotals(rows);
  if (totals.invalid > 0) return `Исправьте количество: ${totals.invalid}`;
  if (totals.pending > 0) return `Осталось проверить: ${totals.pending}`;
  if (!dirty) return "Нет изменений для отправки";
  return null;
}

export type OrderPhase = "idle" | "loading" | "ready" | "error";


export function saveBlockedForPhase(
  phase: OrderPhase,
  rows: OrderRow[],
  dirty: boolean,
  saving: boolean,
): string | null {
  if (phase === "loading") return "Дождитесь загрузки позиций";
  if (phase === "error") return "Повторите загрузку";
  if (phase === "idle") return "Выберите точку и дату";
  return saveBlockedReason(rows, dirty, saving);
}

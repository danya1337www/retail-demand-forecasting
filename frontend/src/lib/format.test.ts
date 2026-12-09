

import { describe, expect, it } from "vitest";

import {
  activeFilterCount,
  categoryGroups,
  nextUnreviewed,
  sortRows,
  visibleRows,
  type FilterState,
} from "./filters";
import {
  deltaPercent,
  fallbackLabel,
  inputQuantity,
  percent,
  plural,
  positions,
  positionsAccusative,
  quantity,
  shortDate,
  signedNumber,
  weekday,
} from "./format";
import { setQuantity, type OrderRow } from "./order";

function row(patch: Partial<OrderRow> = {}): OrderRow {
  return {
    id: 1,
    sku: 1,
    categoryGroup: 0,
    modelVersion: "20240616T120000-initial",
    rec: 2,
    reference: 1.5,
    p50: 1.5,
    p80: 2,
    confidence: "высокая",
    reasons: [],
    fallbackUsed: false,
    fallbackReason: null,
    autopilotEligible: true,
    qty: 2,
    rawQty: "",
    invalid: false,
    error: "",
    status: "pending",
    auto: false,
    comment: "",
    saved: null,
    previous: null,
    ...patch,
  };
}

const baseFilters: FilterState = { search: "", status: "all", category: "all", sort: "attention" };

describe("числа и подписи", () => {
  it("склоняет позиции по русским правилам", () => {
    expect(positions(1)).toBe("1 позиция");
    expect(positions(3)).toBe("3 позиции");
    expect(positions(11)).toBe("11 позиций");
    expect(positions(21)).toBe("21 позиция");
    expect(positions(91)).toBe("91 позиция");
  });

  it("держит один формат чисел и единицу измерения", () => {
    expect(quantity(121.15)).toBe("121,15 ед.");
    expect(signedNumber(0.36)).toBe("+0,36");
    expect(signedNumber(-1.2)).toBe("−1,2");
    expect(signedNumber(0)).toBe("0");
  });

  it("показывает количество в поле с запятой и без группировки", () => {
    expect(inputQuantity(1.11)).toBe("1,11");
    expect(inputQuantity(0.8)).toBe("0,8");
    expect(inputQuantity(1.234)).toBe("1,234");
    expect(inputQuantity(0.800000001)).toBe("0,8");
    expect(inputQuantity(1000)).toBe("1000");
    expect(inputQuantity(0)).toBe("0");
    expect(inputQuantity(Number.NaN)).toBe("");
  });

  it("склоняет позиции в винительном падеже для фразы «скрыли все …»", () => {
    expect(positionsAccusative(1)).toBe("1 позицию");
    expect(positionsAccusative(2)).toBe("2 позиции");
    expect(positionsAccusative(5)).toBe("5 позиций");
    expect(positionsAccusative(11)).toBe("11 позиций");
    expect(positionsAccusative(21)).toBe("21 позицию");
    expect(positionsAccusative(91)).toBe("91 позицию");
  });

  it("переводит код причины fallback в человеческую фразу", () => {
    expect(fallbackLabel("история короче 14 дней")).toBe("история короче 14 дней");
    expect(fallbackLabel("нулевой ориентир по дню недели")).toBe("нулевой ориентир по дню недели");
    expect(fallbackLabel("  обрезанные пробелы  ")).toBe("обрезанные пробелы");
    expect(fallbackLabel(null)).toBe("");
    expect(fallbackLabel("   ")).toBe("");
  });

  it("считает процент отклонения и не делит на ноль", () => {
    expect(percent(deltaPercent(3, 2))).toBe("+50 %");
    expect(percent(deltaPercent(1, 2))).toBe("−50 %");
    expect(deltaPercent(1, 0)).toBeNull();
  });

  it("форматирует даты без зависимости от часового пояса браузера", () => {
    expect(shortDate("2024-07-02")).toBe("02.07.2024");
    expect(shortDate("2024-07-02T12:00:00+10:00")).toBe("02.07.2024");
    expect(weekday("2024-07-02")).toBe("вторник");
    expect(shortDate(null)).toBe("—");
  });

  it("склоняет существительные через общий помощник", () => {
    expect(plural(5, "позиция", "позиции", "позиций")).toBe("позиций");
  });
});

describe("фильтры и порядок", () => {
  const rows = [
    row({ id: 1, sku: 10, categoryGroup: 2, status: "accepted", qty: 2 }),
    row({ id: 2, sku: 3, categoryGroup: 0, status: "pending", qty: 2 }),
    row({ id: 3, sku: 7, categoryGroup: 2, status: "changed", qty: 5, comment: "проверить" }),
    row({ id: 4, sku: 1, categoryGroup: 1, status: "excluded", qty: 0 }),
  ];

  it("фильтрует по статусу, группе и тексту", () => {
    expect(visibleRows(rows, { ...baseFilters, status: "pending" }).map(item => item.sku)).toEqual([3]);
    expect(visibleRows(rows, { ...baseFilters, status: "commented" }).map(item => item.sku)).toEqual([7]);
    expect(visibleRows(rows, { ...baseFilters, category: 2 }).map(item => item.sku)).toEqual([7, 10]);
    expect(visibleRows(rows, { ...baseFilters, search: "товар 1" }).map(item => item.sku)).toEqual([1, 10]);
  });

  it("сортирует «сначала к проверке», затем изменённые", () => {
    expect(sortRows(rows, "attention").map(item => item.id)).toEqual([2, 3, 4, 1]);
    expect(sortRows(rows, "difference").map(item => item.id)).toEqual([3, 4, 1, 2]);
    expect(sortRows(rows, "name").map(item => item.sku)).toEqual([1, 3, 7, 10]);
  });

  it("считает активные фильтры и группы", () => {
    expect(categoryGroups(rows)).toEqual([0, 1, 2]);
    expect(activeFilterCount(baseFilters)).toBe(0);
    expect(activeFilterCount({ ...baseFilters, search: "x", status: "pending" })).toBe(2);
  });

  it("находит следующую непроверенную позицию", () => {
    const checked = rows.map(item => (item.status === "pending" ? setQuantity(item, "2") : item));
    expect(nextUnreviewed(rows)?.sku).toBe(3);
    expect(nextUnreviewed(checked)).toBeNull();
  });
});

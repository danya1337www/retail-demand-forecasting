

import { isReviewed, type OrderRow, type RowStatus } from "./order";

export type StatusFilter = "all" | "pending" | "accepted" | "changed" | "excluded" | "commented";
export type SortOrder = "attention" | "name" | "difference";

export interface FilterState {
  search: string;
  status: StatusFilter;
  category: number | "all";
  sort: SortOrder;
}

export const EMPTY_FILTERS: FilterState = {
  search: "",
  status: "all",
  category: "all",
  sort: "attention",
};

function matchesSearch(row: OrderRow, query: string): boolean {
  if (!query) return true;
  const haystack = `товар ${row.sku} группа ${row.categoryGroup} ${row.reasons.join(" ")}`.toLocaleLowerCase("ru-RU");
  return haystack.includes(query);
}

function matchesStatus(row: OrderRow, status: StatusFilter): boolean {
  if (status === "all") return true;
  if (status === "commented") return row.comment.trim().length > 0;
  return row.status === status;
}

export function filterRows(rows: OrderRow[], filters: FilterState): OrderRow[] {
  const query = filters.search.trim().toLocaleLowerCase("ru-RU");
  return rows.filter(
    row =>
      matchesSearch(row, query) &&
      matchesStatus(row, filters.status) &&
      (filters.category === "all" || row.categoryGroup === filters.category),
  );
}

export function sortRows(rows: OrderRow[], order: SortOrder): OrderRow[] {
  const copy = [...rows];
  if (order === "name") {
    copy.sort((first, second) => first.sku - second.sku);
    return copy;
  }
  if (order === "difference") {
    copy.sort((first, second) => Math.abs(second.qty - second.rec) - Math.abs(first.qty - first.rec));
    return copy;
  }
  const weight = (row: OrderRow): number => {
    if (!isReviewed(row)) return 0;
    if (row.status === "changed") return 1;
    return 2;
  };
  copy.sort((first, second) => weight(first) - weight(second) || first.sku - second.sku);
  return copy;
}

export function visibleRows(rows: OrderRow[], filters: FilterState): OrderRow[] {
  return sortRows(filterRows(rows, filters), filters.sort);
}

export function categoryGroups(rows: OrderRow[]): number[] {
  return [...new Set(rows.map(row => row.categoryGroup))].sort((first, second) => first - second);
}

export function activeFilterCount(filters: FilterState): number {
  return (filters.search ? 1 : 0) + (filters.status !== "all" ? 1 : 0) + (filters.category !== "all" ? 1 : 0);
}


export function nextUnreviewed(rows: OrderRow[]): OrderRow | null {
  return rows.find(row => !isReviewed(row)) ?? null;
}

export function statusLabel(status: RowStatus): string {
  switch (status) {
    case "pending":
      return "Проверить";
    case "accepted":
      return "Принято";
    case "changed":
      return "Изменено";
    case "excluded":
      return "Исключено";
  }
}

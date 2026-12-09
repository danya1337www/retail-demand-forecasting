

const numberFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const percentFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const inputNumberFormat = new Intl.NumberFormat("ru-RU", {
  maximumFractionDigits: 6,
  useGrouping: false,
});

export const UNIT = "ед.";


export function plural(count: number, one: string, few: string, many: string): string {
  const abs = Math.abs(Math.trunc(count)) % 100;
  const last = abs % 10;
  if (abs > 10 && abs < 20) return many;
  if (last === 1) return one;
  if (last >= 2 && last <= 4) return few;
  return many;
}

export function positions(count: number): string {
  return `${numberFormat.format(count)} ${plural(count, "позиция", "позиции", "позиций")}`;
}


export function positionsAccusative(count: number): string {
  return `${numberFormat.format(count)} ${plural(count, "позицию", "позиции", "позиций")}`;
}

export function items(count: number): string {
  return `${numberFormat.format(count)} ${plural(count, "позиция", "позиции", "позиций")}`;
}

export function quantity(value: number): string {
  return `${numberFormat.format(value)} ${UNIT}`;
}

export function number(value: number): string {
  return numberFormat.format(value);
}


export function inputQuantity(value: number): string {
  if (!Number.isFinite(value)) return "";
  return inputNumberFormat.format(value);
}


export function signedNumber(value: number): string {
  if (Math.abs(value) < 1e-9) return "0";
  const formatted = numberFormat.format(Math.abs(value));
  return value > 0 ? `+${formatted}` : `−${formatted}`;
}


export function deltaPercent(qty: number, reference: number): number | null {
  if (Math.abs(reference) < 1e-9) return null;
  return ((qty - reference) / reference) * 100;
}

export function percent(value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${percentFormat.format(Math.abs(value))} %`;
}


export function share(fraction: number | null | undefined): string {
  if (fraction === null || fraction === undefined || !Number.isFinite(fraction)) return "—";
  return `${numberFormat.format(fraction * 100)} %`;
}


export function shortDate(value: string | null | undefined): string {
  if (!value) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (!match) return value;
  const [, year, month, day] = match;
  return `${day}.${month}.${year}`;
}
const weekdayFormat = new Intl.DateTimeFormat("ru-RU", { weekday: "long", timeZone: "UTC" });


export function weekday(value: string | null | undefined): string {
  if (!value) return "";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (!match) return "";
  const [, year, month, day] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
  if (Number.isNaN(date.getTime())) return "";
  return weekdayFormat.format(date);
}


export function monoStamp(value: string | null | undefined): string {
  if (!value) return "";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (!match) return "";
  const [, , month, day] = match;
  const word = weekday(value);
  return `${word ? word.slice(0, 2) : ""} ${day}.${month}`.trim();
}


export function confidenceLabel(value: string): string {
  return value === "низкая" ? "низкая уверенность" : `${value} уверенность`;
}


export function fallbackLabel(reason: string | null | undefined): string {
  return reason?.trim() ? reason.trim() : "";
}


export function modelDate(version: string): string {
  const match = /^(\d{4})(\d{2})(\d{2})T/.exec(version);
  if (!match) return version;
  const [, year, month, day] = match;
  return `${day}.${month}.${year}`;
}

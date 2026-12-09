

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export const PIECE_HEADERS = { "X-Autozakaz-Units": "pieces" };

type QueryValue = string | number | null | undefined;

function buildQuery(params?: Record<string, QueryValue>): string {
  if (!params) return "";
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.append(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

function detailMessage(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map(entry => {
        if (typeof entry !== "object" || entry === null) return String(entry);
        const item = entry as Record<string, unknown>;
        const location = Array.isArray(item.loc) ? item.loc.filter(part => part !== "body").join(".") : "";
        const message = String(item.msg ?? item.message ?? JSON.stringify(item));
        return location ? `${location}: ${message}` : message;
      })
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    const item = detail as Record<string, unknown>;
    return String(item.msg ?? item.message ?? JSON.stringify(detail));
  }
  return "";
}


export function apiErrorMessage(path: string, status: number, detail: unknown): string {
  if (status === 422) {
    if (path === "recommendation" || path === "review") {
      return "Проверьте точку и дату: сервер отклонил параметры запроса.";
    }
    if (path === "decisions") {
      return "Проверьте количества и комментарии: сервер отклонил решения.";
    }
    return "Проверьте параметры запроса: сервер их отклонил.";
  }
  return detailMessage(detail) || `Запрос завершился ошибкой HTTP ${status}.`;
}

export async function api<T>(
  path: string,
  params?: Record<string, QueryValue>,
  init?: RequestInit,
): Promise<T> {
  if (/^(?:[a-z]+:)?\/\//i.test(path)) {
    throw new Error("Обращение к внешнему адресу запрещено: интерфейс работает только с same-origin API.");
  }
  let response: Response;
  try {
    response = await fetch(`/api/${path}${buildQuery(params)}`, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("Не удалось связаться с сервером. Проверьте соединение и повторите запрос.", 0);
  }
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new ApiError(`Сервер вернул некорректный JSON (HTTP ${response.status}).`, response.status);
  }
  if (!response.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(apiErrorMessage(path, response.status, detail), response.status);
  }
  return data as T;
}

export function postJson<T>(path: string, body: unknown, params?: Record<string, QueryValue>): Promise<T> {
  return api<T>(path, params, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(params ? PIECE_HEADERS : {}) },
    body: JSON.stringify(body),
  });
}

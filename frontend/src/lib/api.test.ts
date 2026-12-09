

import { describe, expect, it } from "vitest";

import { apiErrorMessage } from "./api";

const validation = [
  { loc: ["query", "store"], msg: "Input should be a valid integer", type: "int_parsing" },
];

describe("маппинг ошибок API", () => {
  it("объясняет 422 рекомендации через точку и дату", () => {
    expect(apiErrorMessage("recommendation", 422, validation)).toBe(
      "Проверьте точку и дату: сервер отклонил параметры запроса.",
    );
    expect(apiErrorMessage("review", 422, validation)).toBe(
      "Проверьте точку и дату: сервер отклонил параметры запроса.",
    );
  });

  it("объясняет 422 сохранения через количества", () => {
    expect(apiErrorMessage("decisions", 422, validation)).toBe(
      "Проверьте количества и комментарии: сервер отклонил решения.",
    );
  });

  it("оставляет понятный текст сервера для прочих ошибок", () => {
    expect(apiErrorMessage("metrics", 500, "Нет отчёта")).toBe("Нет отчёта");
    expect(apiErrorMessage("metrics", 500, null)).toBe("Запрос завершился ошибкой HTTP 500.");
  });
});

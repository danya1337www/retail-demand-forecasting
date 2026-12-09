

import { describe, expect, it } from "vitest";

import {
  actionFor,
  adjustQuantity,
  applyAutoAccept,
  applyAutoAcceptWithChange,
  decisionPayload,
  excludeRow,
  orderTotals,
  QUANTITY_TOLERANCE,
  readDecisionsResponse,
  readRecommendationResponse,
  responseConfirms,
  ResponseShapeError,
  restoreRow,
  rowsFromResponse,
  saveBlockedReason,
  setQuantity,
  statusForQuantity,
  typeQuantity,
  type OrderRow,
} from "./order";
import type { RecommendationResponse } from "./types";

function row(patch: Partial<OrderRow> = {}): OrderRow {
  return {
    id: 101,
    sku: 101,
    categoryGroup: 1,
    modelVersion: "test",
    rec: 0.8,
    reference: 0.7,
    p50: 0.7,
    p80: 1.0,
    confidence: "средняя",
    reasons: [],
    fallbackUsed: false,
    fallbackReason: null,
    autopilotEligible: true,
    qty: 0.8,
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

describe("допуск количества совпадает с backend", () => {
  it("ниже допуска считается тем же заказом", () => {
    expect(QUANTITY_TOLERANCE).toBe(1e-8);
    const item = row({ qty: 0.800000001, status: "changed" });
    expect(actionFor(item)).toBe("принято");
    expect(statusForQuantity(0.800000001, 0.8)).toBe("accepted");
  });

  it("на границе допуска backend считает количество равным — и мы тоже", () => {
    expect(statusForQuantity(0.80000001, 0.8)).toBe("accepted");
    expect(actionFor(row({ qty: 0.80000001, status: "changed" }))).toBe("принято");
  });

  it("заметное изменение — изменено", () => {
    expect(actionFor(row({ qty: 0.81, status: "changed" }))).toBe("изменено");
    expect(setQuantity(row(), "0.81").status).toBe("changed");
  });

  it("статус и действие используют один и тот же допуск", () => {
    const updated = setQuantity(row(), "0.800000001");
    expect(updated.status).toBe("accepted");
    expect(actionFor(updated)).toBe("принято");
  });
});

describe("нулевое количество", () => {
  it("означает исключение, а не изменение", () => {
    const updated = setQuantity(row(), "0");
    expect(updated.status).toBe("excluded");
    expect(actionFor(updated)).toBe("отклонено");
  });

  it("остаётся принятым, если рекомендация тоже ноль", () => {
    expect(statusForQuantity(0, 0)).toBe("accepted");
  });

  it("некорректный ввод сохраняет строку непроверенной", () => {
    for (const raw of ["", "-1", "abc", "Infinity"]) {
      const updated = setQuantity(row({ status: "accepted" }), raw);
      expect(updated.invalid).toBe(true);
      expect(updated.status).toBe("pending");
      expect(updated.error).not.toBe("");
    }
  });
});

describe("решения по строке", () => {
  it("принятие возвращает рекомендованное количество", () => {
    const updated = setQuantity(row(), "3");
    expect(actionFor(updated)).toBe("изменено");
  });

  it("шаг ±0,1 не накапливает float-хвост", () => {
    const updated = adjustQuantity(row({ rec: 1, qty: 1 }), 0.1);
    expect(updated.qty).toBe(1.1);
  });

  it("исключение и возврат сохраняют прежнее количество и статус", () => {
    const changed = setQuantity(row(), "2");
    const excluded = excludeRow(changed);
    expect(excluded.status).toBe("excluded");
    expect(excluded.qty).toBe(0);
    const restored = restoreRow(excluded);
    expect(restored.qty).toBe(2);
    expect(restored.status).toBe("changed");
  });

  it("автопринятие не трогает ручные решения и сохранённые строки", () => {
    const manual = setQuantity(row({ id: 1 }), "2");
    const savedRow = row({ id: 2, status: "pending", saved: { id: 9, recommendation_id: 2, final_qty: 1, action: "принято", comment: null } });
    const pending = row({ id: 3, status: "pending" });
    const ineligible = row({ id: 4, status: "pending", autopilotEligible: false });
    const result = applyAutoAccept([manual, savedRow, pending, ineligible], true);
    expect(result.map(item => item.status)).toEqual(["changed", "pending", "accepted", "pending"]);
    expect(result[2]?.auto).toBe(true);
    const switchedOff = applyAutoAccept(result, false);
    expect(switchedOff[2]?.status).toBe("pending");
    expect(switchedOff[0]?.status).toBe("changed");
  });

  it("автопринятие при загрузке помечает заказ изменённым", () => {
    const fresh = [row({ id: 1 }), row({ id: 2, autopilotEligible: false })];
    const automatic = applyAutoAcceptWithChange(fresh, true);
    expect(automatic.changed).toBe(true);
    expect(automatic.rows[0]?.status).toBe("accepted");
    expect(automatic.rows[1]?.status).toBe("pending");

    const again = applyAutoAcceptWithChange(automatic.rows, true);
    expect(again.changed).toBe(false);
  });
});

describe("итоги и сохранение", () => {
  it("считает статусы и не суммирует исключённые и некорректные", () => {
    const rows = [
      row({ id: 1, status: "accepted", qty: 2 }),
      row({ id: 2, status: "changed", qty: 1.5 }),
      row({ id: 3, status: "excluded", qty: 0 }),
      row({ id: 4, status: "pending", invalid: true, qty: 0 }),
    ];
    const totals = orderTotals(rows);
    expect(totals).toMatchObject({ total: 4, pending: 1, accepted: 1, changed: 1, excluded: 1, invalid: 1 });
    expect(totals.quantity).toBe(3.5);
  });

  it("отправляет ровно рекомендации строк", () => {
    const payload = decisionPayload([row({ id: 101, qty: 5 }), row({ id: 102, qty: 0.8 })]);
    expect(payload).toEqual([
      { recommendation_id: 101, final_qty: 5, action: "изменено", comment: null },
      { recommendation_id: 102, final_qty: 0.8, action: "принято", comment: null },
    ]);
  });

  it("неполный, дублирующий или чужой ответ не считается сохранением", () => {
    const payload = decisionPayload([row({ id: 101 }), row({ id: 102 })]);
    expect(responseConfirms(payload, [{ recommendation_id: 101 }])).toBe(false);
    expect(responseConfirms(payload, [{ recommendation_id: 101 }, { recommendation_id: 101 }])).toBe(false);
    expect(responseConfirms(payload, [{ recommendation_id: 101 }, { recommendation_id: 103 }])).toBe(false);
    expect(responseConfirms(payload, [{ recommendation_id: 101 }, { recommendation_id: 102 }])).toBe(true);
  });

  it("объясняет, почему сохранение недоступно", () => {
    expect(saveBlockedReason([row({ status: "pending" })], true, false)).toContain("Осталось проверить");
    expect(saveBlockedReason([row({ invalid: true, status: "pending" })], true, false)).toContain("Исправьте");
    expect(saveBlockedReason([row({ status: "accepted" })], false, false)).toContain("Нет изменений");
    expect(saveBlockedReason([row({ status: "accepted" })], true, false)).toBeNull();
    expect(saveBlockedReason([], true, false)).toContain("Нет позиций");
  });

  it("применяет сохранённое решение только к совпавшей рекомендации", () => {
    const base = {
      created_at: "2024-07-01T00:00:00+10:00",
      store: 1,
      delivery_date: "2024-07-03",
      as_of: "2024-07-01T00:00:00+10:00",
      cutoff: "2024-06-30T21:00:00+10:00",
      category_group: 2,
      model_version: "m1",
      reference_qty: 1,
      recommended_qty: 2,
      p50: 1,
      p80: 3,
      confidence: "высокая" as const,
      reasons: ["Акция"],
      fallback_used: false,
      fallback_reason: null,
      autopilot_eligible: true,
    };
    const response: RecommendationResponse = {
      items: [
        { ...base, id: 25, sku: 7 },
        { ...base, id: 26, sku: 7 },
      ],
      latest_decisions: {
        "7": { id: 1, recommendation_id: 24, final_qty: 9, action: "изменено", comment: "старое" },
      },
      weather_enabled: false,
    };
    const imported = rowsFromResponse(response);
    expect(imported.map(item => item.status)).toEqual(["pending", "pending"]);
    expect(imported[0]?.saved).toBeNull();

    const applied = rowsFromResponse({
      ...response,
      latest_decisions: {
        "7": { id: 2, recommendation_id: 25, final_qty: 4, action: "изменено", comment: "проверено" },
      },
    });
    expect(applied[0]?.status).toBe("changed");
    expect(applied[0]?.qty).toBe(4);
    expect(applied[0]?.comment).toBe("проверено");
    expect(applied[1]?.status).toBe("pending");
  });
});

describe("поле количества и форма ответа", () => {
  it("очистка поля оставляет его пустым и объясняет причину", () => {
    const cleared = typeQuantity(row({ qty: 1.11 }), "");
    expect(cleared.invalid).toBe(true);
    expect(cleared.rawQty).toBe("");
    expect(cleared.error).toBe("Введите количество");
    expect(cleared.status).toBe("pending");
  });

  it("незавершённая запятая остаётся в поле, готовое число уходит в общий формат", () => {
    const typing = typeQuantity(row({ qty: 1 }), "1,");
    expect(typing.invalid).toBe(false);
    expect(typing.rawQty).toBe("1,");
    expect(typing.qty).toBe(1);
    const ready = typeQuantity(row({ qty: 1 }), "1,11");
    expect(ready.invalid).toBe(false);
    expect(ready.rawQty).toBe("");
    expect(ready.qty).toBe(1.11);
  });

  it("нечисловой ввод блокирует строку, сохраняя введённый текст", () => {
    const invalid = typeQuantity(row(), "abc");
    expect(invalid.invalid).toBe(true);
    expect(invalid.rawQty).toBe("abc");
    expect(invalid.error).toBe("Введите число не меньше 0");
  });

  it("чужой или пустой ответ рекомендации не читается как данные", () => {
    expect(() => readRecommendationResponse({ latest_decisions: {} })).toThrow(ResponseShapeError);
    expect(() => readRecommendationResponse(null)).toThrow(
      "Сервер вернул данные в неожиданном формате. Обновите страницу и повторите запрос.",
    );
    expect(() => readRecommendationResponse({ items: [{ id: 1 }] })).toThrow(ResponseShapeError);
  });

  it("читает минимально полный ответ и сохраняет решения по совпавшей рекомендации", () => {
    const response = readRecommendationResponse({
      items: [
        {
          id: 25,
          sku: 7,
          category_group: 2,
          model_version: "m1",
          reference_qty: 1,
          recommended_qty: 2,
          p50: 1,
          p80: 3,
          confidence: "высокая",
          reasons: ["Акция"],
          fallback_used: false,
          fallback_reason: null,
          autopilot_eligible: true,
        },
      ],
      latest_decisions: {
        "7": { id: 2, recommendation_id: 25, final_qty: 4, action: "изменено", comment: "проверено" },
      },
      weather_enabled: true,
    });
    expect(response.weather_enabled).toBe(true);
    expect(rowsFromResponse(response)[0]?.status).toBe("changed");
    expect(response.latest_decisions["7"]?.final_qty).toBe(4);
  });

  it("ответ сохранения без items не подтверждает заказ", () => {
    expect(() => readDecisionsResponse({ csv: "" })).toThrow(ResponseShapeError);
    const response = readDecisionsResponse({
      items: [{ id: 1, recommendation_id: 25, final_qty: 4, action: "изменено", comment: null, sku: 7 }],
      csv: "Номенклатура;Количество",
    });
    expect(response.items).toHaveLength(1);
    expect(response.csv).toContain("Номенклатура");
  });
});

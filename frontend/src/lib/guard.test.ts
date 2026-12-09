

import { describe, expect, it, vi } from "vitest";

import { allowContextChange, DISCARD_MESSAGE } from "./guard";

describe("подтверждение потери правок", () => {
  it("не спрашивает, если правок нет", () => {
    const confirm = vi.fn(() => false);
    expect(allowContextChange(false, confirm)).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
  });

  it("спрашивает перед сменой точки или даты и уважает отказ", () => {
    const confirm = vi.fn(() => false);
    expect(allowContextChange(true, confirm)).toBe(false);
    expect(confirm).toHaveBeenCalledWith(DISCARD_MESSAGE);
  });

  it("пропускает смену после согласия", () => {
    expect(allowContextChange(true, () => true)).toBe(true);
  });
});

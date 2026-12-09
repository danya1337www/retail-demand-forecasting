import { useEffect, useRef, useState } from "react";

import { api, PIECE_HEADERS, postJson } from "../lib/api";
import {
  acceptRow, decisionPayload, orderTotals, readDecisionsResponse, readRecommendationResponse,
  responseConfirms, rowsFromResponse, saveBlockedForPhase, setQuantity,
  type OrderPhase, type OrderRow,
} from "../lib/order";
import type { StoresResponse } from "../lib/types";

const SELECTION = "autozakaz:selection";
const draftKey = (store: number, date: string) => `autozakaz:pieces:${store}:${date}`;
type Draft = Record<number, { quantity: string }>;

function readLocal<T>(key: string, fallback: T): T {
  try { return (JSON.parse(localStorage.getItem(key) ?? "null") as T | null) ?? fallback; }
  catch { return fallback; }
}

function writeLocal(key: string, value: unknown) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch {}
}

export function useOrderData() {
  const [stores, setStores] = useState<StoresResponse | null>(null);
  const [store, setStore] = useState<number | null>(null);
  const [date, setDate] = useState("");
  const [rows, setRows] = useState<OrderRow[]>([]);
  const [phase, setPhase] = useState<OrderPhase>("loading");
  const [reload, setReload] = useState(0);
  const [directoryReload, setDirectoryReload] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [savedAt, setSavedAt] = useState(0);
  const [revision, setRevision] = useState(0);
  const rowsRef = useRef<OrderRow[]>([]);
  const draftRef = useRef<Draft>({});
  const storeRef = useRef(store);
  const dateRef = useRef(date);
  const savingRef = useRef(false);
  storeRef.current = store;
  dateRef.current = date;

  function updateRows(next: OrderRow[]) {
    rowsRef.current = next;
    setRows(next);
  }

  useEffect(() => {
    const controller = new AbortController();
    api<StoresResponse>("stores", undefined, { signal: controller.signal }).then(response => {
      if (controller.signal.aborted) return;
      if (!response.stores.length) throw new Error("Нет точек");
      const selection = readLocal<{ store: number; date: string } | null>(SELECTION, null);
      setStores(response);
      setStore(selection && response.stores.includes(selection.store) ? selection.store : response.stores[0] ?? null);
      setDate(selection?.date || response.delivery_date);
    }).catch(() => {
      if (!controller.signal.aborted) setPhase("error");
    });
    return () => controller.abort();
  }, [directoryReload]);

  const outOfRange = Boolean(stores && date && (date < stores.first_delivery || date > stores.last_delivery));
  useEffect(() => {
    if (!store || !date || outOfRange) return;
    const controller = new AbortController();
    const key = draftKey(store, date);
    setPhase("loading");
    api<unknown>("recommendation", { store, delivery_date: date }, {
      signal: controller.signal, headers: PIECE_HEADERS,
    }).then(raw => {
      if (controller.signal.aborted) return;
      const response = readRecommendationResponse(raw);
      const base = rowsFromResponse(response);
      if (base.some(row => ![row.rec, row.reference, row.p50, row.p80, row.qty].every(value =>
        Number.isSafeInteger(value) && value >= 0))) throw new Error("Данные заказа должны быть в штуках");
      const draft = readLocal<Draft>(key, {});
      draftRef.current = {};
      updateRows(base.map(row => {
        const quantity = draft[row.sku]?.quantity;
        if (typeof quantity !== "string" || !/^\d*$/.test(quantity)) return row;
        if (row.saved && quantity !== "" && Number(quantity) === row.qty) return row;
        draftRef.current[row.sku] = { quantity };
        return setQuantity(row, quantity);
      }));
      setDirty(Object.keys(draftRef.current).length > 0);
      setPhase("ready");
    }).catch(() => {
      if (!controller.signal.aborted) setPhase("error");
    });
    return () => controller.abort();
  }, [store, date, outOfRange, reload]);

  useEffect(() => {
    if (!savedAt) return;
    const timer = window.setTimeout(() => setSavedAt(0), 3000);
    return () => window.clearTimeout(timer);
  }, [savedAt]);

  function select(nextStore: number | null, nextDate: string) {
    if (!nextStore || !nextDate || savingRef.current) return;
    if (nextStore === store && nextDate === date) return;
    storeRef.current = nextStore;
    dateRef.current = nextDate;
    writeLocal(SELECTION, { store: nextStore, date: nextDate });
    updateRows([]);
    setDirty(false);
    setSaveError(false);
    setSavedAt(0);
    setPhase("loading");
    setStore(nextStore);
    setDate(nextDate);
  }

  function edit(update: (row: OrderRow) => OrderRow) {
    if (!store || !date || phase !== "ready" || savingRef.current) return;
    const previous = rowsRef.current;
    const next = previous.map(update);
    next.forEach((row, index) => {
      if (row !== previous[index]) {
        draftRef.current[row.sku] = { quantity: row.invalid ? row.rawQty : String(row.qty) };
      }
    });
    writeLocal(draftKey(store, date), draftRef.current);
    updateRows(next);
    setDirty(Object.keys(draftRef.current).length > 0);
    setSaveError(false);
  }

  const saveBlocked = saveBlockedForPhase(phase, rows, dirty, saving);
  async function save() {
    if (saveBlocked !== null || savingRef.current || !store || !date) return;
    const capturedStore = store;
    const capturedDate = date;
    const payload = decisionPayload(rowsRef.current.filter(row => row.sku in draftRef.current));
    if (!payload.length) return;
    savingRef.current = true;
    setSaving(true);
    setSaveError(false);
    try {
      const response = readDecisionsResponse(await postJson<unknown>("decisions", { items: payload }, {
        store: capturedStore, delivery_date: capturedDate,
      }));
      if (!responseConfirms(payload, response.items)) throw new Error("Сохранены не все позиции");
      if (storeRef.current !== capturedStore || dateRef.current !== capturedDate) return;
      writeLocal(draftKey(capturedStore, capturedDate), null);
      draftRef.current = {};
      const saved = new Map(response.items.map(item => [item.recommendation_id, item]));
      updateRows(rowsRef.current.map(row => ({ ...row, saved: saved.get(row.id) ?? row.saved })));
      setDirty(false);
      setSavedAt(Date.now());
      setRevision(value => value + 1);
    } catch {
      setSaveError(true);
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  function retry() {
    setPhase("loading");
    if (!stores) setDirectoryReload(value => value + 1);
    else setReload(value => value + 1);
  }

  return {
    stores, store, date, rows, phase, outOfRange, saving, saveError, savedAt, revision, saveBlocked,
    totals: orderTotals(rows), backup: rows.length > 0 && rows.every(row => row.fallbackUsed),
    selectStore: (next: number) => select(next, date),
    selectDate: (next: string) => select(store, next),
    setRowQuantity: (id: number, raw: string) => {
      if (/^\d*$/.test(raw) && Number.isSafeInteger(Number(raw))) {
        edit(row => row.id === id ? setQuantity(row, raw) : row);
      }
    },
    adjustRowQuantity: (id: number, delta: number) => edit(row => {
      const quantity = Math.min(Number.MAX_SAFE_INTEGER, Math.max(0, (row.invalid ? row.rec : row.qty) + delta));
      return row.id === id ? setQuantity(row, String(quantity)) : row;
    }),
    accept: (id: number) => edit(row => row.id === id ? acceptRow(row) : row),
    acceptAll: () => edit(row => row.status === "pending" ? acceptRow(row) : row),
    retry, save,
  };
}

export type OrderData = ReturnType<typeof useOrderData>;

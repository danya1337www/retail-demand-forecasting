

import { useEffect, useState } from "react";

import { Button, ErrorState, Icon, Spinner } from "../components/ui";
import { ApiError, api } from "../lib/api";
import { number, shortDate } from "../lib/format";
import type { ReviewPayload } from "../lib/types";

type Phase = "loading" | "ready" | "error";

const POLICY_LABELS: Record<string, string> = {
  recommended: "По расчёту модели",
  manager: "По решениям менеджера",
  reference: "По ориентиру прошлой недели",
};

export function SummaryView({ store, date }: { store: number | null; date: string }) {
  const [phase, setPhase] = useState<Phase>("loading");
  const [error, setError] = useState("");
  const [data, setData] = useState<ReviewPayload | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (!store || !date) return;
    const controller = new AbortController();
    setPhase("loading");
    api<ReviewPayload>("review", { store, date }, { signal: controller.signal })
      .then(response => {
        if (controller.signal.aborted) return;
        setData(response);
        setPhase("ready");
      })
      .catch(reason => {
        if (controller.signal.aborted) return;
        setError(reason instanceof ApiError ? reason.message : "Не удалось загрузить итоги дня");
        setPhase("error");
      });
    return () => controller.abort();
  }, [store, date, reload]);

  if (phase === "error") return <ErrorState message={error} onRetry={() => setReload(key => key + 1)} />;

  if (phase === "loading" || !data) {
    return (
      <div className="rounded-xl border border-line bg-surface px-6 py-10">
        <Spinner label="Загрузка итогов дня" />
      </div>
    );
  }

  const totals = Object.entries(data.totals);

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-title font-semibold text-ink">Итоги дня</h1>
        <p className="mt-1 text-secondary text-ink-secondary">
          Точка {store} · {shortDate(date)} · фактические продажи, списания и недобор
        </p>
      </div>

      {data.pending ? (
        <>
          <div className="rounded-xl border border-line bg-surface px-6 py-8">
            <h2 className="text-body font-semibold text-ink">День ещё не закрыт</h2>
            <p className="mt-2 max-w-[60ch] text-secondary text-ink-secondary">
              Фактические итоги появляются после закрытия дня: сервис сверяет сохранённые заказы
              с продажами.
            </p>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            {[
              ["Продажи", "Сколько продано по сохранённым заказам"],
              ["Списания", "Сколько ушло в списание после смены"],
              ["Недобор", "Сколько спроса не закрыли остатками"],
            ].map(([title, note]) => (
              <div key={title} className="rounded-xl border border-dashed border-line-strong px-4 py-3">
                <p className="text-meta text-ink-muted">{title}</p>
                <p className="font-mono text-value text-ink-muted tabular-nums">—</p>
                <p className="mt-1 text-meta text-ink-muted">{note}</p>
              </div>
            ))}
          </div>
        </>
      ) : (
        <>
          <section aria-labelledby="totals-title" className="flex flex-col gap-3">
            <h2 id="totals-title" className="text-body font-semibold text-ink">
              Итоги по политикам
            </h2>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {totals.map(([policy, row]) => (
                <div key={policy} className="rounded-xl border border-line bg-surface px-4 py-3">
                  <p className="text-meta text-ink-muted">{POLICY_LABELS[policy] ?? policy}</p>
                  <p className="font-mono text-value font-medium text-ink tabular-nums">
                    {number(row.rows)} строк
                  </p>
                  <dl className="mt-2 grid grid-cols-3 gap-2 text-meta">
                    {[
                      ["Продажи", row.sold],
                      ["Списания", row.waste],
                      ["Недобор", row.short],
                    ].map(([label, value]) => (
                      <div key={String(label)}>
                        <dt className="text-ink-muted">{label}</dt>
                        <dd className="font-mono text-ink tabular-nums">{number(Number(value))}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ))}
            </div>
          </section>

          {data.items.length > 0 ? (
            <section aria-labelledby="items-title" className="flex flex-col gap-2">
              <h2 id="items-title" className="text-body font-semibold text-ink">
                Позиции дня
              </h2>
              <div className="overflow-x-auto rounded-xl border border-line bg-surface">
                <table className="w-full text-secondary">
                  <thead className="bg-raised text-meta text-ink-muted">
                    <tr>
                      <th scope="col" className="px-4 py-2 text-left font-normal">Товар</th>
                      <th scope="col" className="px-4 py-2 text-right font-normal">Расчёт</th>
                      <th scope="col" className="px-4 py-2 text-right font-normal">Заказ</th>
                      <th scope="col" className="px-4 py-2 text-right font-normal">Продажи</th>
                      <th scope="col" className="px-4 py-2 text-right font-normal">Списания</th>
                      <th scope="col" className="px-4 py-2 text-right font-normal">Недобор</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.slice(0, 100).map(item => (
                      <tr key={item.recommendation.id} className="border-t border-line">
                        <td className="px-4 py-2">Товар {item.recommendation.sku}</td>
                        <td className="px-4 py-2 text-right font-mono tabular-nums">
                          {number(item.recommendation.recommended_qty)}
                        </td>
                        <td className="px-4 py-2 text-right font-mono tabular-nums">
                          {item.decision ? number(item.decision.final_qty) : "—"}
                        </td>
                        <td className="px-4 py-2 text-right font-mono tabular-nums">
                          {item.outcome ? number(item.outcome.actual_sales) : "—"}
                        </td>
                        <td className="px-4 py-2 text-right font-mono tabular-nums">
                          {item.outcome ? number(item.outcome.recommended_waste) : "—"}
                        </td>
                        <td className="px-4 py-2 text-right font-mono tabular-nums">
                          {item.outcome ? number(item.outcome.recommended_short) : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ) : (
            <div className="rounded-xl border border-line bg-surface px-6 py-8">
              <h2 className="text-body font-semibold text-ink">Сохранённых заказов за этот день нет</h2>
              <p className="mt-2 max-w-[60ch] text-secondary text-ink-secondary">
                Итоги строятся по сохранённым заказам и фактам. Без них остаются только нули —
                их мы не рисуем.
              </p>
            </div>
          )}
        </>
      )}

      <Button onClick={() => setReload(key => key + 1)} className="self-start">
        <Icon name="refresh" />
        Обновить
      </Button>
    </div>
  );
}

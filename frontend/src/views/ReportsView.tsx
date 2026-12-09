import { useEffect, useState } from "react";

import { Button } from "../components/ui";
import { api, PIECE_HEADERS } from "../lib/api";
import { plural, shortDate, signedNumber } from "../lib/format";
import type { MetricsPayload, MonthlyResults } from "../lib/types";

const variants = [
  { key: "manager_plan", name: "Базовый заказ" },
  { key: "model", name: "Автозаказ" },
  { key: "goal", name: "Цель" },
] as const;

const whole = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const cents = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const signedDecimal = new Intl.NumberFormat("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 1 });
const pieces = (value: number) => `${whole.format(value)} шт`;
const rubles = (value: number) => `${whole.format(value)} ₽`;
const share = (value: number | null) => value === null ? "—" : `${decimal.format(value * 100)}%`;
const stores = (count: number) => `${whole.format(count)} ${plural(count, "точка", "точки", "точек")}`;

function relativeToBaseline(value: number, baseline: number) {
  return baseline === 0 ? null : `${signedDecimal.format(100 * (value - baseline) / Math.abs(baseline))}% к базе`;
}

function BaselineDelta({ value, baseline }: { value: number; baseline: number }) {
  const change = relativeToBaseline(value, baseline);
  return change !== null && <dd className="baseline-delta">{change}</dd>;
}

function MonthlyCards({ options, economics, order_calibration }: Pick<
  MonthlyResults, "options" | "economics" | "order_calibration"
>) {
  const formula = `Выручка минус себестоимость всего заказа. Цена ${cents.format(economics.price_per_piece)} ₽ за штуку, себестоимость ${cents.format(economics.cost_per_piece)} ₽.`;
  return <section className="result-cards" aria-label="Варианты заказа за месяц">
    {variants.map(({ key, name }) => {
      const stats = options[key];
      const baseline = key === "manager_plan" ? null : options.manager_plan;
      return <article key={key} className={`result-card ${key}`}>
        <h2 title={key === "model" && order_calibration?.accepted ? "После калибровки" : undefined}>{name}</h2>
        <dl>
          <div className="monthly-turnover"><dt title={formula}>Расчётная прибыль за месяц</dt>
            <dd>{rubles(stats.profit_rub)}</dd>
            {baseline && <BaselineDelta value={stats.profit_rub} baseline={baseline.profit_rub} />}
          </div>
          <div><dt>Выручка за месяц</dt><dd>{rubles(stats.revenue_rub)}</dd></div>
          <div><dt>Продано за месяц</dt><dd>{pieces(stats.sold)}</dd></div>
          <div><dt>Заказано</dt><dd>{pieces(stats.ordered)}</dd></div>
          <div><dt>Списано</dt><dd>{pieces(stats.waste)}</dd>
            {baseline && <BaselineDelta value={stats.waste} baseline={baseline.waste} />}
          </div>
          <div><dt>Не хватило товара</dt><dd>{pieces(stats.missed)}</dd>
            {baseline && <BaselineDelta value={stats.missed} baseline={baseline.missed} />}
          </div>
        </dl>
      </article>;
    })}
  </section>;
}

function WasteDetail({ waste_breakdown: waste }: Pick<MonthlyResults, "waste_breakdown">) {
  const [expanded, setExpanded] = useState(false);
  const productRows = expanded ? waste.products : waste.products.slice(0, 10);
  return <section className="report-panel" aria-labelledby="waste-detail-title">
    <h2 id="waste-detail-title">Списания по товарам</h2>
    <p className="report-subtitle"><strong>{signedNumber(waste.net_pieces)} шт</strong> к базовому заказу</p>
    {productRows.length > 0 && <>
      <div className="technical-table waste-table"><table>
        <thead><tr><th>Товар</th><th>Базовый заказ, шт</th><th>Автозаказ, шт</th><th>Разница списаний, шт</th><th>Разница продаж, шт</th><th>Разница прибыли, ₽</th></tr></thead>
        <tbody>{productRows.map(row => <tr key={`${row.sku}-${row.group}`}>
          <th scope="row">{`SKU ${row.sku}`}</th>
          <td>{whole.format(row.baseline_waste)}</td><td>{whole.format(row.model_waste)}</td>
          <td className="extra-waste">{signedNumber(row.extra_waste)}</td><td>{signedNumber(row.added_sales)}</td>
          <td>{signedNumber(Math.round(row.profit_delta_rub))}</td>
        </tr>)}</tbody>
      </table></div>
      {waste.products.length > 10 && <Button className="waste-expand" aria-expanded={expanded}
        onClick={() => setExpanded(current => !current)}>
        {expanded ? "Показать первые 10" : `Все позиции с ростом списаний (${waste.products.length})`}
      </Button>}
    </>}
  </section>;
}

function WapePanel({ options }: Pick<MonthlyResults, "options">) {
  const baseline = options.manager_plan.wape;
  const model = options.model.wape;
  const change = baseline !== null && model !== null ? signedDecimal.format(((model - baseline) * 100)).replace("-", "−") : null;
  return <section className="report-panel" aria-labelledby="wape-title">
    <h2 id="wape-title" title="Излишки и нехватка в штуках, делённые на спрос">Ошибка заказа (WAPE)</h2>
    <dl className="comparison-figures">
      <div><dt>Базовый заказ</dt><dd>{share(baseline)}</dd></div>
      <div><dt>Автозаказ</dt><dd>{share(model)}</dd></div>
      {change !== null && <div><dt>Разница</dt><dd>{change} п. п.</dd></div>}
    </dl>
  </section>;
}

export function ReportsView({ revision }: { revision: number }) {
  const [data, setData] = useState<MetricsPayload | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    setFailed(false);
    async function load() {
      let delay = 30_000;
      try {
        const value = await api<MetricsPayload>("metrics", undefined, { headers: PIECE_HEADERS, signal: controller.signal });
        if (controller.signal.aborted) return;
        setData(value);
        setFailed(false);
        if (value.report_refreshing) delay = 2_000;
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(load, delay);
      }
    }
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [revision, retry]);

  const month = data?.monthly?.economics ? data.monthly : undefined;
  return <section className="results" aria-labelledby="results-title">
    <div className="page-heading"><div><h1 id="results-title">Результаты</h1>
      {month && <p className="report-period">
        <span>{shortDate(month.start)} — {shortDate(month.end)}</span><span>{stores(month.stores)}</span>
      </p>}
      {data?.report_refreshing && <p role="status">Пересчёт отчёта…</p>}
    </div>
      <div className="report-exports">
        {month?.replay_csv && <a className="report-export" href="/api/metrics/export">Расчёт за месяц, CSV</a>}
        <a className="report-export" href="/api/log/export?units=pieces">Журнал заказов, CSV</a>
      </div>
    </div>
    {failed ? <div role="alert" className="notice error"><strong>Нет связи с сервером</strong>
      <Button onClick={() => setRetry(value => value + 1)}>Повторить</Button></div>
      : !data ? <div className="notice" role="status">Загружаем результаты…</div>
      : !month ? (!data.report_refreshing && <div className="notice">Отчёт за полный месяц пока недоступен.</div>)
      : <>
        <MonthlyCards options={month.options} economics={month.economics}
          order_calibration={month.order_calibration} />
        <WasteDetail waste_breakdown={month.waste_breakdown} />
        <WapePanel options={month.options} />
      </>}
  </section>;
}

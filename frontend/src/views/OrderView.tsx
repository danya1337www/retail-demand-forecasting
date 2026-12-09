import { Fragment, useState } from "react";

import { Button, Icon } from "../components/ui";
import type { OrderData } from "../hooks/useOrderData";
import { deltaPercent, number, percent, shortDate, signedNumber } from "../lib/format";
import type { OrderRow } from "../lib/order";

const count = new Intl.NumberFormat("ru-RU");
const fallbackLabels: Record<string, string> = {
  "история короче 14 дней": "История короче 14 дней",
  "нулевой ориентир по дню недели": "Нулевой ориентир продаж",
  "модель недоступна": "Запасное правило",
};

function dataDate(delivery: string, lead: number) {
  const date = new Date(`${delivery}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() - lead);
  return shortDate(date.toISOString());
}


function rangeLabel(p50: number, p80: number) {
  const low = Math.min(p50, p80);
  const high = Math.max(p50, p80);
  return low === high ? count.format(low) : `${count.format(low)}–${count.format(high)}`;
}

function missingReference(row: OrderRow) {
  return row.fallbackUsed && row.reference === 0 && row.salesContext?.lag_7 === undefined;
}

function demandLabel(row: OrderRow, unit = "") {
  return row.fallbackUsed && row.p50 === 0 && row.p80 === 0
    ? "Нет оценки" : `${rangeLabel(row.p50, row.p80)}${unit}`;
}

function RecommendationDetails({ row, delivery, id }: { row: OrderRow; delivery: string; id: string }) {
  const sales = row.salesContext ?? {};
  const confidence = row.confidenceContext;
  const sameWeekday = ([7, 14, 28] as const).flatMap(days => {
    const sold = sales[`lag_${days}`];
    return sold === undefined ? [] : [{ days, date: dataDate(delivery, days).slice(0, 5), sold }];
  });
  const averages = ([7, 14] as const).flatMap(days => {
    const sold = sales[`mean_${days}`];
    return sold === undefined ? [] : [{ days, sold }];
  });
  const historyDays = confidence?.history_days;
  const gap = !row.fallbackUsed && confidence?.upper_gap_pct != null ? confidence.upper_gap_pct : null;
  const confidenceHint = confidence
    ? `Высокая — от ${confidence.required_history_days} дн. истории и разброс не больше ${confidence.max_upper_gap_pct} %`
    : "";

  return <div id={id} className="order-explanation">
    <section aria-label="Расчёт">
      <h3>Расчёт</h3>
      <dl>
        <div><dt>Рекомендация</dt><dd>{count.format(row.rec)} шт</dd></div>
        <div><dt title="Продажи в тот же день недели неделю назад × 1,10">Ориентир</dt>
          <dd>{missingReference(row) ? "Нет данных" : `${count.format(row.reference)} шт`}</dd></div>
        <div><dt title="Нижняя и верхняя оценки спроса в штуках; рекомендация внутри">Спрос</dt>
          <dd>{demandLabel(row, " шт")}</dd></div>
        <div><dt title={confidenceHint}>Уверенность</dt><dd>{row.confidence}</dd></div>
        {historyDays != null && <div><dt title="Календарные дни с первого наблюдения">С первого наблюдения</dt>
          <dd>{historyDays} дн.</dd></div>}
        {gap !== null && <div><dt title="Насколько верхняя оценка спроса выше нижней">Разброс</dt>
          <dd>{number(gap)}%</dd></div>}
        {row.fallbackUsed && row.fallbackReason &&
          <div><dt>Правило</dt><dd>{fallbackLabels[row.fallbackReason] ?? row.fallbackReason}</dd></div>}
      </dl>
    </section>
    <section aria-label="Продажи">
      <h3>Продажи, шт</h3>
      <dl>
        {sameWeekday.map(({ days, date, sold }) => <div key={`day-${days}`}>
          <dt>{date} · тот же день недели</dt><dd>{sold}</dd>
        </div>)}
        {row.referenceStockoutHours !== undefined && row.referenceStockoutHours > 0 &&
          <div><dt>Дефицит {dataDate(delivery, 7).slice(0, 5)}</dt><dd>{number(row.referenceStockoutHours)} ч</dd></div>}
        {averages.map(({ days, sold }) => <div key={`mean-${days}`}>
          <dt>В среднем за {days} дн.</dt><dd>{number(sold)}</dd>
        </div>)}
        {sameWeekday.length === 0 && averages.length === 0 && <div><dt>Недавние продажи</dt><dd>Нет наблюдений</dd></div>}
      </dl>
    </section>
  </div>;
}

function OrderLine({ row, data }: { row: OrderRow; data: OrderData }) {
  const [expanded, setExpanded] = useState(false);
  const difference = row.rec - row.reference;
  const relative = deltaPercent(row.rec, row.reference);
  const verify = row.confidence === "низкая" || Math.abs(relative ?? 0) > 30 || (relative === null && difference !== 0);
  const detailsId = `order-explanation-${row.id}`;
  return (
    <>
    <tr id={`order-row-${row.id}`} className={`order-row${row.confidence === "низкая" ? " confidence-low" : ""}`}>
      <th scope="row">
        <span className="product-name">{row.name}</span>
        <button type="button" className="order-explanation-toggle" aria-expanded={expanded}
          aria-controls={expanded ? detailsId : undefined} onClick={() => setExpanded(current => !current)}>
          <Icon name="chevron" size={12} />Почему {row.rec} шт
        </button>
      </th>
      <td><span className="order-number">{missingReference(row) ? "Нет данных" : count.format(row.reference)}</span>
        {row.referenceStockoutHours !== undefined && row.referenceStockoutHours > 0 &&
          <span className="stockout-note" title="В этот день товар отсутствовал в наличии указанное число часов">
            Дефицит {number(row.referenceStockoutHours)} ч
          </span>}
      </td>
      <td>
        <div className="stepper">
          <button type="button" aria-label={`Уменьшить количество · ${row.name}`} disabled={data.saving || row.qty === 0}
            onClick={() => data.adjustRowQuantity(row.id, -1)}><Icon name="minus" size={14} /></button>
          <input aria-label={`Количество · ${row.name}`} type="text" inputMode="numeric" pattern="[0-9]*"
            disabled={data.saving} aria-invalid={row.invalid || undefined} value={row.invalid ? row.rawQty : row.qty}
            onChange={event => data.setRowQuantity(row.id, event.target.value)} />
          <button type="button" aria-label={`Увеличить количество · ${row.name}`} disabled={data.saving}
            onClick={() => data.adjustRowQuantity(row.id, 1)}><Icon name="plus" size={14} /></button>
          <button type="button" className={`row-check ${row.status !== "pending" && !row.invalid ? "checked" : ""}`}
            title="Принять рекомендацию" aria-label={`Принять рекомендацию · ${row.name}`}
            disabled={data.saving || row.status === "accepted"} onClick={() => data.accept(row.id)}><Icon name="check" /></button>
        </div>
      </td>
      <td className="order-number range">{demandLabel(row)}</td>
      <td>
        <div className="row-difference">
          <span>{missingReference(row) ? "Нет сравнения" : difference === 0 ? "0 шт" : `${signedNumber(difference)} шт${relative === null ? "" : ` (${percent(relative)?.replace(" %", "%")})`}`}</span>
          <div className="row-tags">
            {verify && <span className="tag warning" title="Низкая уверенность, отклонение от ориентира больше 30% или нулевые продажи">Проверьте</span>}
            {row.rec === 0 && !row.fallbackUsed && <span className="tag">Не заказывать</span>}
          </div>
        </div>
      </td>
    </tr>
    {expanded && <tr className="order-explanation-row"><td colSpan={5}>
      <RecommendationDetails row={row} delivery={data.date} id={detailsId} />
    </td></tr>}
    </>
  );
}

export function OrderView({ data }: { data: OrderData }) {
  const [pendingOnly, setPendingOnly] = useState(false);
  const pending = data.rows.filter(row => row.status === "pending");
  const groups = new Map<number, { name: string | undefined; total: number; rows: OrderRow[] }>();
  for (const row of data.rows) {
    const group = groups.get(row.categoryGroup) ?? { name: row.group, total: 0, rows: [] };
    group.total += row.invalid ? 0 : row.qty;
    if (!pendingOnly || row.status === "pending") group.rows.push(row);
    groups.set(row.categoryGroup, group);
  }
  const visibleGroups = [...groups.entries()].filter(([, group]) => group.rows.length);
  const reference = data.rows.reduce((total, row) => total + row.reference, 0);
  const recommended = data.rows.reduce((total, row) => total + row.rec, 0);
  const relative = percent(deltaPercent(recommended, reference))?.replace(" %", "%");
  const ready = data.phase === "ready" && !data.outOfRange;
  const totals = data.totals;
  const stores = data.stores;

  return (
    <section aria-labelledby="order-title">
      <div className="page-heading">
        <div><h1 id="order-title">Заказ</h1>{stores?.demo && data.date &&
          <p>Данные на {dataDate(data.date, stores.lead_days)}</p>}</div>
        {stores && <div className="order-controls">
          <label>Точка<select aria-label="Точка" value={data.store ?? ""} disabled={data.saving}
            onChange={event => data.selectStore(Number(event.target.value))}>
            {stores.stores.map(store => <option key={store} value={store}>Точка {store}</option>)}
          </select></label>
          <label>Дата поставки<input type="date" aria-label="Дата поставки" value={data.date}
            disabled={data.saving} onChange={event => data.selectDate(event.target.value)} /></label>
        </div>}
      </div>
      {data.outOfRange && stores ? <div className="notice warning" role="alert">
        <strong>Данные есть только с {shortDate(stores.first_delivery)} по {shortDate(stores.last_delivery)}</strong>
        <Button onClick={() => data.selectDate(data.date < stores.first_delivery ? stores.first_delivery : stores.last_delivery)}>
          Перейти к ближайшей доступной дате
        </Button>
      </div> : data.phase === "error" ? <div className="notice error" role="alert">
        <strong>Нет связи с сервером</strong><span>Черновик сохранён на этом устройстве.</span>
        <Button onClick={data.retry}>Повторить</Button>
      </div> : !ready ? <div className="notice" role="status">Загружаем заказ…</div> : <>
        <div className="order-kpis">
          <div><span>Позиций</span><strong>{count.format(totals.total)}</strong></div>
          <div><span>К проверке</span><strong>{count.format(totals.pending)}</strong></div>
          <div><span>Всего шт</span><strong>{count.format(totals.quantity)}<small>шт</small></strong></div>
          <div><span title="Рекомендация минус продажи в тот же день недели неделю назад × 1,10">Рекомендация к ориентиру</span>
            <strong>{signedNumber(recommended - reference)}<small>шт{relative && ` · ${relative}`}</small></strong></div>
        </div>
        {data.backup && <div className="notice warning" role="status">Запасное правило: продажи в тот же день недели неделю назад × 1,10</div>}
        <div className="order-layout">
          <div className="order-worklist">
            <div className="list-toolbar">
              <label className="review-toggle"><input type="checkbox" checked={pendingOnly}
                onChange={event => setPendingOnly(event.target.checked)} />Только к проверке</label>
              <Button onClick={data.acceptAll} disabled={!pending.length || data.saving}><Icon name="check" />Принять все рекомендации</Button>
            </div>
            {visibleGroups.length > 0 ? <div className="order-table-scroll">
              <table className="order-table">
                <thead><tr><th>Товар</th>
                  <th title="Продажи в тот же день недели неделю назад × 1,10">Ориентир, шт</th>
                  <th>Рекомендация, шт</th>
                  <th title="Нижняя и верхняя оценки спроса в штуках; рекомендация внутри">Спрос, шт</th>
                  <th title="Рекомендация минус ориентир">Разница, шт</th>
                </tr></thead>
                <tbody>{visibleGroups.map(([id, group]) => (
                  <Fragment key={id}><tr className="product-group"><th colSpan={5} title={`Категория ${id} открытого датасета`}>
                    <span>{group.name}</span><span>{count.format(group.total)} шт в категории</span>
                  </th></tr>{group.rows.map(row => <OrderLine row={row} key={row.id} data={data} />)}</Fragment>
                ))}</tbody>
              </table>
            </div> : <div className="notice">{totals.total ? "Нет позиций к проверке" : "На эту дату нет позиций для заказа"}</div>}
          </div>
          <aside className="order-review" aria-labelledby="review-title">
            <h2 id="review-title">Проверка заказа</h2>
            <div className="review-progress"><strong>{totals.reviewed} из {totals.total}</strong><span>проверено</span></div>
            <progress aria-label="Проверено позиций" value={totals.reviewed} max={Math.max(totals.total, 1)} />
            <dl><div><dt>Осталось проверить</dt><dd>{totals.pending}</dd></div>
              <div><dt>Принято</dt><dd>{totals.accepted}</dd></div>
              <div><dt>Изменено</dt><dd>{totals.changed}</dd></div>
              <div><dt>Исключено</dt><dd>{totals.excluded}</dd></div></dl>
            <Button className="review-button" variant="primary" aria-disabled={data.saveBlocked !== null}
              onClick={() => { if (data.saveBlocked !== null) return; void data.save(); }}>
              {data.saving ? "Сохраняем…" : "Сохранить заказ"}
            </Button>
            {data.saveError && <p className="notice error" role="alert">Заказ не сохранён, значения сохранены на этом устройстве. Повторить?</p>}
          </aside>
        </div>
      </>}
    </section>
  );
}

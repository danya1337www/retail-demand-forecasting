import { useEffect, useState } from "react";

import { useOrderData } from "./hooks/useOrderData";
import { OrderView } from "./views/OrderView";
import { ReportsView } from "./views/ReportsView";

const NAV = ["Заказ", "Результаты"] as const;

export function App() {
  const data = useOrderData();
  const [view, setView] = useState<(typeof NAV)[number]>("Заказ");

  useEffect(() => { document.title = `${view} · Прогноз спроса`; }, [view]);

  return (
    <>
      <a href="#main" className="jump-link">К содержимому</a>
      <header className="shift-header">
        <div className="shift-header-inner">
          <div className="shift-brand">
            <strong>Прогноз спроса</strong>
            <span>автозаказ</span>
          </div>
          <nav aria-label="Разделы">
            {NAV.map(label => <button key={label} type="button" aria-current={view === label ? "page" : undefined}
              onClick={() => setView(label)}>{label}</button>)}
          </nav>
        </div>
      </header>
      <main id="main" className="shift-main">
        {view === "Заказ" ? <OrderView data={data} /> : <ReportsView revision={data.revision} />}
      </main>
      {data.savedAt > 0 && <div role="status" className="order-toast">Заказ сохранён</div>}
    </>
  );
}

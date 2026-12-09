Retail Demand Forecasting

Прогноз спроса на скоропортящиеся товары по SKU и точкам. LightGBM,
восстановление спроса при дефиците, оценки P50 и P80 и симуляция
выручки, списаний и недобора. Интерфейс работает через FastAPI.

Демо: AUTOZAKAZ_TARGET=demo docker compose up --build
Интерфейс: http://127.0.0.1:8001

Локальный запуск (Python 3.12, uv, Node.js 24):
  npm --prefix frontend ci
  npm --prefix frontend run build
  uv sync --project api --locked
  uv run --project api python -m autozakaz all --dataset lt --stores 150
  uv run --project api python -m autozakaz serve --port 8000

Проверки:
  npm --prefix frontend test
  uv run --project api python -m pytest

Демо загружает открытые данные Dingdong-Inc FreshRetailNet (CC BY 4.0).
https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-LT
https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K

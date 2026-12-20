# RetailSense AI

Real-time sales analytics, customer segmentation and demand forecasting for a WooCommerce store.

- **Live data** – every new WooCommerce order reaches the dashboard within seconds, through a signed webhook.
- **Analytics** – revenue, orders, customers, top products, categories and regions, with filters.
- **Customer segments** – RFM analysis + K-Means clustering (K chosen by Elbow / Silhouette).
- **Demand forecasts** – ARIMA and Prophet per category, tested with MAPE and RMSE; the better model is used.
- **Reports** – daily, weekly, monthly or custom-range reports, downloadable as PDF and Excel.
- **Admin login** – bcrypt-hashed passwords and expiring JWT tokens; every page and API route is protected.

```
WooCommerce store ──webhook──▶ FastAPI backend ──▶ PostgreSQL ──▶ analytics / ML / reports ──▶ Streamlit dashboard
        ▲                           (port 8080)                      (APScheduler refreshes)        (port 8501)
        └── order simulator places live test orders
```

## Project layout

| Folder | What it holds |
| --- | --- |
| `backend/` | FastAPI app: login (`auth.py`), database tables (`models.py`), API routes (`routers/`), scheduler |
| `integration/` | WooCommerce REST client and sync (`woo_client.py`), order simulator, demo catalogue |
| `etl/` | Cleaning and loading of one order (`transform.py`) – used by the webhook and the sync |
| `analytics/` | Sales KPIs, trends and rankings |
| `ml/` | `segmentation.py` (RFM + K-Means), `forecasting.py` (ARIMA + Prophet) |
| `reports/` | Report figures (`builder.py`), PDF and Excel export (`export.py`) |
| `frontend/` | Streamlit dashboard with the login page |
| `scripts/` | Demo-history seeder, WooCommerce store setup |
| `tests/` | 71 automated tests and a stand-in WooCommerce server |
| `experiments/` | Evaluation on the UCI Online Retail II dataset and a system benchmark |
| `paper/` | The IEEE-format research paper and the scripts that build it |

## 1. Install

Needs **Python 3.10+** and **PostgreSQL 14+**.

```bash
python -m venv .venv
```

```bash
.venv\Scripts\activate
```

(on Linux/macOS: `source .venv/bin/activate`)

```bash
pip install -r requirements.txt
```

Create the database (in `psql` or pgAdmin):

```sql
CREATE USER retailsense WITH PASSWORD 'choose-a-password';
CREATE DATABASE retailsense OWNER retailsense;
```

Copy `.env.example` to `.env` and fill in `DATABASE_URL`, `JWT_SECRET`, `ADMIN_PASSWORD` and
`WC_WEBHOOK_SECRET` (any long random text). The tables are created automatically at first start.

## 2. Try it without WooCommerce (5 minutes)

This runs everything except the store itself; the simulator sends orders in exactly the format
WooCommerce uses, signed with your webhook secret.

```bash
python -m scripts.seed_demo_data
```

```bash
uvicorn backend.main:app --port 8080
```

```bash
streamlit run frontend/app.py
```

```bash
python -m integration.simulator --target direct
```

Open http://localhost:8501 and log in with the admin account from `.env`. The Overview page updates
by itself every 10 seconds as the simulator places orders. API documentation: http://localhost:8080/docs

About the seeded history: a new test store has no past orders and WooCommerce's API cannot create
back-dated ones, so `seed_demo_data` writes about two years of **synthetic** orders straight into
PostgreSQL (marked `source = seed`). Live orders then arrive on top through the webhook.

## 3. Connect a real WooCommerce store

1. **Install the store.** Install XAMPP, start Apache and MySQL, install WordPress in `htdocs`
   (for example `http://localhost/retailstore`), then install and activate the **WooCommerce** plugin.
2. **Enable pretty permalinks.** WordPress → Settings → Permalinks → *Post name* → Save.
   The WooCommerce REST API does not work with the "Plain" setting.
3. **Create API keys.** WooCommerce → Settings → Advanced → REST API → *Add key*,
   permissions **Read/Write**. Put the two keys and the store address in `.env`:
   `WC_URL`, `WC_CONSUMER_KEY`, `WC_CONSUMER_SECRET`. Restart the backend.
4. **Create the products and webhooks** (uses the keys from step 3):

   ```bash
   python -m scripts.setup_woocommerce_store --delivery-url http://localhost:8080
   ```

   This adds the 48 demo products and registers the *Order created* and *Order updated* webhooks
   with your `WC_WEBHOOK_SECRET`. To do it by hand instead: WooCommerce → Settings → Advanced →
   Webhooks → *Add webhook*, Topic *Order created*, Delivery URL
   `http://localhost:8080/webhooks/woocommerce/order`, Secret = your `WC_WEBHOOK_SECRET`.
5. **Import existing data.** Dashboard → Store & System → *Sync now* (or `python -m integration.woo_client`).
6. **Go live.** Start the simulator; it now places real orders in the store:

   ```bash
   python -m integration.simulator
   ```

   Orders you place yourself in the shop's checkout appear on the dashboard the same way.

### If webhooks do not arrive

Check *Store & System → Recent webhook deliveries* in the dashboard and
WooCommerce → Status → Logs in WordPress.

- **WordPress refuses to call local addresses on unusual ports.** It allows only ports 80, 443 and
  8080 on its own host, which is why the backend runs on **8080**. If you must use another port or
  host, create `wp-content/mu-plugins/retailsense.php`:

  ```php
  <?php
  add_filter('http_request_host_is_external', '__return_true');
  add_filter('http_allowed_safe_ports', fn($ports) => array_merge($ports, [8000]));
  ```
- **Deliveries are slow.** WooCommerce queues webhooks and sends them in the background, which on a
  quiet local site can lag. To send them immediately, add this line to the same file:

  ```php
  add_filter('woocommerce_webhook_deliver_async', '__return_false');
  ```
- **A webhook was missed anyway.** The backend re-syncs through the REST API every
  `RESYNC_INTERVAL_MINUTES` (default 15), so the order still arrives.
- **The store is online, the backend is on your laptop.** Give the backend a public address with a
  tunnel (`ngrok http 8080`) and use that address as the delivery URL.

## 4. Using the dashboard

| Page | What it shows |
| --- | --- |
| Overview | Today's live KPIs, revenue by hour, latest orders; KPIs and trend for any date range |
| Products & Regions | Top / bottom products, revenue by category and by region |
| Customer Segments | Segment sizes, RFM profile, elbow and silhouette curves, customer search |
| Forecasts | Weekly history and 8-week forecast with 95% range, ARIMA vs Prophet test results |
| Reports | Generate a daily / weekly / monthly / custom report; download PDF or Excel |
| Store & System | WooCommerce connection, sync, retrain, webhook log |

Interactive features:

- **Overview:** pause or resume live updates and pick the refresh rate; a pop-up appears for every
  new order; compare the trend with the previous period, add a moving average or a zoom slider.
- **Sidebar:** one-click periods (Today, 7, 30 or 90 days, this month, this year, custom).
- **Products & Regions:** click a category or region bar to drill into its products; rank by revenue
  or units; choose how many; explore the product-mix treemap.
- **Customer Segments:** click a segment, or drag a box or lasso on the customer map, then download
  the selected customers as CSV (for example, an At Risk win-back list).
- **Forecasts:** choose how much history to show, hide or show the 95% range, compare categories,
  and try a planning scenario (for example +10% for a promotion).
- **Reports:** one-click Yesterday / Last week / Last month / This month reports; click a row in the
  history to reopen a report.

Background jobs: segments are recomputed every hour, forecasts retrained every night at 02:00, and
the store is re-synced every 15 minutes. All three can be changed in `.env` or run by hand from
*Store & System*.

## 5. API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/auth/login` | Admin login, returns a JWT |
| POST | `/webhooks/woocommerce/order` | Receives signed WooCommerce order webhooks |
| POST | `/sync/woocommerce` | Import products and orders through the REST API |
| GET | `/sales/summary`, `/sales/today`, `/sales/trends`, `/sales/categories`, `/sales/regions` | Sales analytics |
| GET | `/products/top` | Best or worst selling products |
| GET | `/segments`, `/segments/customers` | Customer segments and lookup |
| GET | `/forecast`, `/forecast/{category}` | Model results and forecasts |
| POST | `/models/retrain` | Recompute segments and forecasts now |
| POST / GET | `/reports`, `/reports/{id}`, `/reports/{id}/download?format=pdf\|xlsx` | Reports |
| GET | `/system/status` | Connection, data and scheduler status |

Everything except `/auth/login`, the webhook and `/health` needs `Authorization: Bearer <token>`.

## 6. Tests

```bash
pytest
```

The tests use an in-memory SQLite database, so they need no setup and never touch your data.
To run them on PostgreSQL, set `TEST_DATABASE_URL` to an empty test database first.

`tests/mock_woocommerce.py` is a small stand-in for a WooCommerce store (products, orders, webhooks).
It is useful for trying the REST sync without WordPress:

```bash
uvicorn tests.mock_woocommerce:app --port 8090
```

then set `WC_URL=http://localhost:8090` with any text as the two keys.

## Admin accounts

The first admin is created from `ADMIN_USERNAME` / `ADMIN_PASSWORD` in `.env` at first start.
To add another admin or reset a password:

```bash
python -m backend.create_admin --username admin
```

## 7. Experiments and the research paper

`experiments/` holds the scripts behind the paper's results. They call the same model code as the
running system.

**Model evaluation on real data.** Download `online_retail_II.xlsx` from the UCI Machine Learning
Repository (https://archive.ics.uci.edu/dataset/502/online+retail+ii), then:

```bash
python experiments/uci_online_retail.py --data path/to/online_retail_II.xlsx
```

It cleans the data with the system's ETL rules, segments the customers (RFM + K-Means) and evaluates
the forecasts over five rolling 8-week test windows against naive baselines. Results go to
`experiments/results/uci_results.json` and the figures to `experiments/results/*.png`
(`--figures-only` redraws the figures from the saved results).

**System benchmark.** Start the backend on a *copy* of your database (the benchmark adds test orders
whose ids start with `BENCH`), then:

```bash
python experiments/benchmark_system.py --orders 500
```

It measures webhook ingestion, dashboard queries, report generation and retraining, and saves
`experiments/results/benchmark.json`.

**Paper.** `paper/build_paper.js` builds `paper/RetailSense_AI_IEEE_Paper.docx` in IEEE conference
layout from those two result files, so re-running the experiments and then this script keeps every
number in the paper consistent (needs Node.js and `npm install docx`):

```bash
node paper/build_paper.js
```

`paper/make_figures.py` draws the architecture figure and crops the dashboard screenshot.

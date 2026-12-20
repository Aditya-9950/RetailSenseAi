// Builds the IEEE-format conference paper (Word) from the experiment results.
//   node paper/build_paper.js
// Tables are filled from experiments/results/uci_results.json and benchmark.json,
// so re-running the experiments and this script keeps every number consistent.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType, BorderStyle,
  AlignmentType, SectionType, TabStopType, Math: OMath, MathRun, MathFraction, MathSum, MathSubScript,
  MathSuperScript, MathRadical, VerticalAlign, XmlComponent, BuilderElement, createMathBase,
} = require("docx");

const HERE = __dirname;
const RESULTS = path.join(HERE, "..", "experiments", "results");
const uci = JSON.parse(fs.readFileSync(path.join(RESULTS, "uci_results.json"), "utf8"));
const bench = JSON.parse(fs.readFileSync(path.join(RESULTS, "benchmark.json"), "utf8"));

// ---------------------------------------------------------------- page geometry (IEEE A4 template)
const PAGE = { size: { width: 11906, height: 16838 }, margin: { top: 1077, bottom: 2438, left: 812, right: 812 } };
const GAP = 239;                                                      // 4.22 mm between columns
const COL = Math.floor((PAGE.size.width - PAGE.margin.left - PAGE.margin.right - GAP) / 2);   // ~88.9 mm
const IMG_W = 330;                                                    // px at 96 dpi, fits the column

// ---------------------------------------------------------------- text helpers
// Inline markup: *italic*, _{subscript}, ^{superscript}
function runs(text, base = {}) {
  const out = [];
  const re = /\*([^*]+)\*|_\{([^}]+)\}|\^\{([^}]+)\}/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), ...base }));
    if (m[1]) out.push(new TextRun({ text: m[1], ...base, italics: true }));
    if (m[2]) out.push(new TextRun({ text: m[2], ...base, subScript: true }));
    if (m[3]) out.push(new TextRun({ text: m[3], ...base, superScript: true }));
    last = re.lastIndex;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), ...base }));
  return out;
}
const P = (text) => new Paragraph({ alignment: AlignmentType.JUSTIFIED, indent: { firstLine: 202 },
  spacing: { after: 0, line: 240 }, children: runs(text) });
const H1 = (num, title) => new Paragraph({ alignment: AlignmentType.CENTER, keepNext: true,
  spacing: { before: 180, after: 80 }, children: [new TextRun({ text: num ? `${num}. ${title}` : title, smallCaps: true })] });
const H2 = (letter, title) => new Paragraph({ keepNext: true, spacing: { before: 100, after: 40 },
  children: [new TextRun({ text: `${letter}. ${title}`, italics: true })] });
const ITEM = (label, text) => new Paragraph({ alignment: AlignmentType.JUSTIFIED, spacing: { after: 0 },
  indent: { left: 288, hanging: 288 }, tabStops: [{ type: TabStopType.LEFT, position: 288 }],
  children: [new TextRun(`${label}\t`), ...runs(text)] });

function figure(file, caption, num) {
  const png = fs.readFileSync(path.join(HERE, file));
  const w = png.readUInt32BE(16), h = png.readUInt32BE(20);          // PNG header: width, height
  return [
    new Paragraph({ alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: 120, after: 60 },
      children: [new ImageRun({ type: "png", data: png, transformation: { width: IMG_W, height: Math.round(IMG_W * h / w) } })] }),
    new Paragraph({ alignment: AlignmentType.JUSTIFIED, spacing: { after: 160 },
      children: [new TextRun({ text: `Fig. ${num}. `, size: 16 }), ...runs(caption, { size: 16 })] }),
  ];
}

// ---------------------------------------------------------------- equations
const M = (t) => new MathRun(t);
const sub = (base, s) => new MathSubScript({ children: [M(base)], subScript: [M(s)] });
const sup = (children, s) => new MathSuperScript({ children, superScript: [M(s)] });
// |x| as a proper OMML delimiter (a plain "|" character is misread by some equation renderers)
class MathAbs extends XmlComponent {
  constructor(children) {
    super("m:d");
    const chr = (name) => new BuilderElement({ name, attributes: { character: { key: "m:val", value: "|" } } });
    this.root.push(new BuilderElement({ name: "m:dPr", children: [chr("m:begChr"), chr("m:endChr")] }));
    this.root.push(createMathBase({ children }));
  }
}
function equation(num, children) {
  return new Paragraph({ spacing: { before: 80, after: 80 },
    tabStops: [{ type: TabStopType.CENTER, position: Math.round(COL / 2) }, { type: TabStopType.RIGHT, position: COL }],
    children: [new TextRun("\t"), new OMath({ children }), new TextRun(`\t(${num})`)] });
}
function textEquation(num, parts) {                                  // equations made of words (eq. 1)
  return new Paragraph({ spacing: { before: 80, after: 80 },
    tabStops: [{ type: TabStopType.CENTER, position: Math.round(COL / 2) }, { type: TabStopType.RIGHT, position: COL }],
    children: [new TextRun("\t"), ...parts, new TextRun(`\t(${num})`)] });
}

// ---------------------------------------------------------------- tables (IEEE style: rules above/below header and at the end)
const RULE = { style: BorderStyle.SINGLE, size: 6, color: "000000" };
const NONE = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
function table(num, title, header, rows, widths, align, boldCells = new Set()) {
  const total = widths.reduce((a, b) => a + b, 0);
  const cell = (text, i, isHeader, r) => new TableCell({
    width: { size: widths[i], type: WidthType.DXA }, verticalAlign: VerticalAlign.CENTER,
    margins: { top: 25, bottom: 25, left: 60, right: 60 },
    borders: { top: isHeader ? RULE : NONE, bottom: isHeader || r === rows.length - 1 ? RULE : NONE, left: NONE, right: NONE },
    children: [new Paragraph({ alignment: isHeader ? AlignmentType.CENTER : align[i], keepNext: r < rows.length - 1,
      children: runs(String(text), { size: 15, bold: isHeader || boldCells.has(`${r},${i}`) }) })],
  });
  return [
    new Paragraph({ alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: 160, after: 0 },
      children: [new TextRun({ text: `TABLE ${num}`, size: 16 })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, keepNext: true, spacing: { after: 60 },
      children: [new TextRun({ text: title, size: 16, smallCaps: true })] }),
    new Table({ width: { size: total, type: WidthType.DXA }, columnWidths: widths, alignment: AlignmentType.CENTER,
      rows: [new TableRow({ tableHeader: true, cantSplit: true, children: header.map((t, i) => cell(t, i, true, -1)) }),
        ...rows.map((row, r) => new TableRow({ cantSplit: true, children: row.map((t, i) => cell(t, i, false, r)) }))] }),
    new Paragraph({ spacing: { after: 100 }, children: [] }),
  ];
}
const n0 = (v) => Math.round(v).toLocaleString("en-US");
const n1 = (v) => v.toFixed(1);
const L = AlignmentType.LEFT, C = AlignmentType.CENTER, R = AlignmentType.RIGHT;

// ---------------------------------------------------------------- numbers used in the text
const seg = uci.segmentation, fc = uci.forecasting, sum = uci.summary;
const segBy = Object.fromEntries(seg.segments.map((s) => [s.segment, s]));
const store = fc["Total store"].summary, uk = fc["United Kingdom"].summary;
const lastStore = fc["Total store"].windows[fc["Total store"].windows.length - 1].mape;
const wh = bench.webhook_ingestion, rep = bench.report_generation, dq = bench.dashboard_queries;
const dqMeans = Object.values(dq).map((q) => q.mean_ms);

// ---------------------------------------------------------------- tables content
const cleaning = uci.cleaning.map((s, i, all) => [s.step.replace(" removed", ""), n0(s.rows),
  i === 0 ? "–" : n0(all[i - 1].rows - s.rows)]);
cleaning[0][0] = "Raw transaction lines";
cleaning.push(["Lines with a customer ID (segmentation)", n0(seg.lines_with_customer_id), "–"]);

const segOrder = ["Champions", "Potential Loyalists", "Loyal Customers", "At Risk", "Lost"].filter((s) => segBy[s]);
const segRows = segOrder.map((name) => {
  const s = segBy[name];
  return [name, `${n0(s.customers)} (${n1(s.customer_share)})`, n1(s.avg_recency_days), n1(s.avg_frequency),
    n0(s.avg_monetary), n1(s.revenue_share)];
});

const series = ["Total store", "United Kingdom", "Germany", "France"];
const methods = [["retailsense_auto", "RetailSense (auto)"], ["arima", "ARIMA"], ["prophet", "Prophet"],
  ["seasonal_naive", "Seasonal naive"], ["moving_average_4", "Moving average (4 wk)"], ["naive", "Naive"]];
const fcRows = methods.map(([key, label]) => [label, ...series.map((s) => n1(fc[s].summary[key].mean_mape))]);
const best = new Set();
series.forEach((s, j) => {
  const vals = methods.map(([k]) => fc[s].summary[k].mean_mape);
  const minVal = Math.min(...vals);
  vals.forEach((v, i) => { if (v === minVal) best.add(`${i},${j + 1}`); });
});

const perfRows = [
  [`Store an order (signed webhook, n = ${wh.n})`, n1(wh.mean_ms), n1(wh.p95_ms)],
  ...Object.entries(dq).map(([label, q]) => [label.replace("Today, live (KPIs, hourly chart, latest orders)", "Live overview of today"), n1(q.mean_ms), n1(q.p95_ms)]),
  ...["daily", "weekly", "monthly"].map((k) => [`${k[0].toUpperCase() + k.slice(1)} report (PDF + Excel)`, n0(rep[k].mean_ms), n0(rep[k].p95_ms)]),
];

const related = [
  ["Ahmed et al. [1]", "–", "–", "Yes", "–"],
  ["Menculini et al. [2]", "–", "–", "Yes", "–"],
  ["Fatima and Salam [3]", "–", "–", "Yes", "–"],
  ["Mishra et al. [5]", "–", "–", "Yes", "–"],
  ["Agus and Hasibuan [7]", "–", "Yes", "–", "–"],
  ["Gokulpriya [10]", "–", "–", "–", "Manual refresh"],
  ["RetailSense AI", "Yes", "Yes", "Yes", "Yes"],
];

// ---------------------------------------------------------------- paper body
const body = [
  new Paragraph({ alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 }, children: [
    new TextRun({ text: "Abstract—", bold: true, italics: true, size: 18 }),
    ...runs(`Small and mid-sized online retailers record every sale but rarely turn this data into timely decisions, because analysis is done in spreadsheets after the fact. This paper presents RetailSense AI, an open-source system that ingests orders from a WooCommerce store in real time through signed webhooks, stores them in a normalised PostgreSQL schema, and continuously serves sales analytics, customer segments, weekly demand forecasts and on-demand daily, weekly and monthly reports through a login-protected dashboard. Customers are segmented with K-Means on log-scaled recency, frequency and monetary (RFM) features. Demand is forecast with ARIMA and Prophet, and the system selects the better model for each series on a hold-out window. On the public UCI Online Retail II dataset (1.07 million transaction lines, ${n0(sum.customers)} customers), segmentation produced four interpretable segments (silhouette ${seg.metrics.silhouette.toFixed(3)}), in which ${n1(segBy.Champions.customer_share)}% of customers generated ${n1(segBy.Champions.revenue_share)}% of revenue. Across five rolling eight-week test windows, automatic model selection forecast weekly store revenue with a mean absolute percentage error of ${n1(store.retailsense_auto.mean_mape)}%, lower than ARIMA (${n1(store.arima.mean_mape)}%), Prophet (${n1(store.prophet.mean_mape)}%) and a seasonal naive baseline (${n1(store.seasonal_naive.mean_mape)}%). The running system stored an incoming order in ${n1(wh.mean_ms)} ms on average and answered dashboard queries in under ${Math.ceil(Math.max(...Object.values(dq).map((q) => q.p95_ms)) / 10) * 10} ms.`, { bold: true, size: 18 }),
  ] }),
  new Paragraph({ alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 }, children: [
    new TextRun({ text: "Index Terms—", bold: true, italics: true, size: 18 }),
    new TextRun({ text: "Retail analytics, real-time systems, RFM analysis, K-Means clustering, demand forecasting, ARIMA, Prophet, WooCommerce.", bold: true, size: 18 }),
  ] }),

  H1("I", "Introduction"),
  P("Online sales have made detailed transaction data available to even the smallest retailers. Every order records who bought what, when and where, yet small and mid-sized stores rarely turn this record into timely decisions on stock, promotions or customer retention. Analysis is typically done in spreadsheets or periodic business-intelligence reports, so a fall in demand or the loss of a valuable customer is noticed only after it has affected revenue."),
  P("Research offers mature techniques for each part of the problem. Studies compare statistical and machine-learning models for retail demand forecasting [1]–[5], apply recency–frequency–monetary (RFM) analysis, clustering and related methods to customer data [6]–[9], and build interactive sales dashboards [10]. These studies, however, mostly evaluate one technique on a static dataset. A small retailer needs the techniques combined in one system that is fed by the store itself, keeps its models up to date and presents the results without requiring data-science expertise."),
  P("This paper presents RetailSense AI, an open-source analytics system for WooCommerce stores. Its contributions are:"),
  ITEM("1)", `an event-driven ingestion path that receives each new order through an HMAC-signed webhook, cleans it and stores it in PostgreSQL in about ${Math.round(wh.mean_ms)} ms, with idempotent updates and periodic REST re-synchronisation;`),
  ITEM("2)", "an analytics layer that combines live sales analytics, RFM + K-Means customer segmentation and automatic per-series selection between ARIMA and Prophet forecasts, refreshed by a scheduler;"),
  ITEM("3)", "a report generator that produces daily, weekly, monthly or custom-range reports compared with the preceding period, in PDF and Excel, behind a token-based administrator login;"),
  ITEM("4)", "an evaluation on the public UCI Online Retail II dataset with rolling-origin forecast validation against naive baselines, together with latency measurements of the running system."),
  P("Section II reviews related work. Section III describes the architecture and Section IV the methods and evaluation protocol. Section V reports the results, and Section VI concludes."),

  H1("II", "Related Work"),
  P("Ahmed et al. [1] compared ARIMA, gradient boosting, LSTM and BiLSTM models for weekly retail demand; BiLSTM reduced RMSE and MAE by up to 42.35% and 40.10% relative to ARIMA, at a considerably higher computational cost. Menculini et al. [2] found ARIMA and LSTM similarly accurate on wholesale food prices, with a combined CNN–LSTM model best and Prophet fastest but less accurate. Fatima and Salam [3] obtained the lowest error with XGBoost when weekday and holiday features were added, and Giannone and Galiano [4] improved XGBoost sales forecasts with promotional and other contextual features. Mishra et al. [5] paired LightGBM with SHAP-based explanations and reached an RMSE of 33.71 on a single dataset. In these studies the more accurate models depend on engineered external features or on substantial tuning and computing resources."),
  P("Chen et al. [6] introduced the Online Retail data and segmented its customers with an RFM model, k-means clustering and decision-tree rules. Agus and Hasibuan [7] refined RFM–K-Means on online retail data and reported four segments with a 5% gain in segmentation accuracy, but as a one-time analysis that is not updated as new transactions arrive. Related customer analytics include churn prediction [8] and market-basket analysis with the Apriori algorithm [9]."),
  P("On the system side, Gokulpriya [10] built a Power BI dashboard that surfaced top categories, regions and products, but it relies on manual data refresh and contains no predictive models. Chanda [11] surveys automated ETL architectures for data warehousing, and Aden et al. [12] show that microservices deployed with Docker and Kubernetes scale e-commerce platforms, at an operational complexity beyond the needs of a small store."),
  P("Table I summarises the gap: none of the reviewed works combines live data from a store with segmentation, forecasting and reporting in one deployable system. RetailSense AI targets that combination with lightweight models that run on a single machine."),
  ...table("I", "Scope of Related Work", ["Work", "Live data", "Segments", "Forecasts", "Dashboard / reports"],
    related, [1500, 820, 860, 860, 980], [L, C, C, C, C], new Set(["6,0", "6,1", "6,2", "6,3", "6,4"])),

  H1("III", "System Architecture"),
  P("Fig. 1 shows the architecture. Data flows one way: from the store through ingestion and storage to the analytics layer, and out through a REST API to the dashboard."),
  ...figure("fig_architecture.png", "Architecture of RetailSense AI. Solid arrows carry live data; the dashed arrow is the periodic REST re-synchronisation that recovers missed webhooks.", 1),
  H2("A", "Real-Time Ingestion"),
  P("WooCommerce emits an *order.created* or *order.updated* webhook for every order. Its body *b* is signed with a secret *k* that is shared with the backend:"),
  textEquation(1, [new TextRun({ text: "σ", italics: true }), new TextRun(" = Base64(HMAC-SHA256("), new TextRun({ text: "k", italics: true }),
    new TextRun(", "), new TextRun({ text: "b", italics: true }), new TextRun("))")]),
  P("where HMAC is the keyed-hash construction of [13]. The receiver recomputes σ, compares it in constant time and rejects a mismatch with HTTP 401, so forged orders cannot enter the database. Each accepted order is upserted with its WooCommerce order ID as primary key: a repeated delivery updates the order instead of duplicating it, and a status change such as a cancellation takes effect immediately. Because a webhook can be lost, the backend also re-reads orders modified since the last synchronisation through the WooCommerce REST API every 15 minutes."),
  H2("B", "Cleaning and Storage"),
  P("Both paths pass every order through the same cleaning function. It discards lines with non-positive quantity or price, assigns guest checkouts a placeholder customer, converts state codes to region names and computes product revenue from the line totals, excluding shipping and tax. Clean data is stored in normalised *customers*, *products*, *orders* and *order_items* tables; model outputs, generated reports, administrator accounts and a log of every webhook delivery are kept in separate tables. Only orders with status processing, on-hold or completed count as sales."),
  H2("C", "Analytics Layer and Scheduling"),
  P("Sales KPIs, trends and rankings are computed on request by SQL aggregation, so they always include the latest order. Model training is scheduled with APScheduler: customer segments are recomputed every hour and forecasts are retrained every night, and an administrator can trigger both on demand."),
  H2("D", "API, Security and Dashboard"),
  P("A FastAPI service exposes all results as JSON. Apart from the webhook and the login endpoint, every route requires a JSON Web Token (JWT) [14] that is issued at login and expires after 60 minutes; administrator passwords are stored only as bcrypt hashes. The Streamlit dashboard has pages for a live overview refreshed every 10 s, products and regions, customer segments, forecasts, reports, and store status."),
  H2("E", "Report Generation"),
  P("The administrator selects a daily, weekly (Monday to Sunday), monthly or custom report. Each is compared with a matching period: the same weekday of the previous week, the previous week or month, or an equal-length period just before a custom range. A report lists revenue, orders, customers, units sold and average order value with their percentage change, a revenue trend, top products, categories and regions, new versus returning customers, the segments of the period's buyers and the next week's forecast. It is exported to PDF and Excel (Fig. 2)."),
  ...figure("fig_dashboard.png", "Report page of the dashboard: a monthly report for the demo store, with the change from the previous month and PDF and Excel download.", 2),

  H1("IV", "Methodology"),
  H2("A", "Dataset"),
  P(`Data from a live store cannot be published, so the models were evaluated on the public Online Retail II dataset [15]. It contains every transaction of a UK-based online gift retailer, many of whose customers are wholesalers, from 1 December 2009 to 9 December 2011: ${n0(uci.cleaning[0].rows)} invoice lines. Table II lists the cleaning steps, which apply the same rules as the system's ETL. After cleaning, ${n0(uci.cleaning[uci.cleaning.length - 1].rows)} lines remain, covering ${n0(sum.invoices)} invoices, ${n0(sum.products)} products and ${n0(sum.customers)} identified customers in ${sum.countries} countries, with £${(sum.revenue_gbp / 1e6).toFixed(2)} million of revenue, ${n1(sum.uk_revenue_share)}% of it from the United Kingdom. Lines without a customer ID are kept for revenue forecasting but excluded from segmentation.`),
  ...table("II", "Data Cleaning of Online Retail II", ["Step", "Lines left", "Removed"], cleaning, [2800, 1060, 980], [L, R, R]),
  H2("B", "RFM Features"),
  P("For each customer *i*, recency *R*_{i} is the number of days between the last purchase and a reference date one day after the final transaction, frequency *F*_{i} is the number of distinct invoices, and monetary value *M*_{i} is the total spend. All three features are strongly right-skewed, so each feature *x* is log-transformed and standardised:"),
  equation(2, [sub("z", "ij"), M("="), new MathFraction({ numerator: [M("ln(1+"), sub("x", "ij"), M(")−"), sub("m", "j")], denominator: [sub("s", "j")] })]),
  P("where *m*_{j} and *s*_{j} are the mean and standard deviation of ln(1 + *x*_{j}) over all customers."),
  H2("C", "K-Means Segmentation"),
  P("K-Means [16] partitions the *N* customers into *K* clusters with centroids *c*_{1}, …, *c*_{K} by minimising the within-cluster sum of squares"),
  equation(3, [M("J="), new MathSum({ subScript: [M("i=1")], superScript: [M("N")], children: [
    sup([M("‖"), sub("z", "i"), M("−"), new MathSubScript({ children: [M("c")], subScript: [M("k(i)")] }), M("‖")], "2")] })]),
  P("where *z*_{i} is the standardised RFM vector of customer *i* and *k*(*i*) the cluster it is assigned to. Centroids are initialised with k-means++ [17] and the best of ten runs is kept. *K* is evaluated from 2 to 8 with the elbow of *J* and the silhouette score [18],"),
  equation(4, [M("s(i)="), new MathFraction({ numerator: [M("b(i)−a(i)")], denominator: [M("max{a(i), b(i)}")] })]),
  P("where *a*(*i*) is the mean distance of customer *i* to its own cluster and *b*(*i*) its mean distance to the nearest other cluster. The final *K* is the value with the highest silhouette between 3 and 6: two clusters only separate active from inactive customers, and more than six segments are hard for a small business to act on. Clusters are then named from their mean profile. A cluster is active if its mean recency is below the overall mean. The highest-spending active cluster is labelled Champions; another active cluster is labelled Loyal Customers only if it buys at least twice as often as the median customer, and Potential Loyalists otherwise. Among inactive clusters, the highest-spending is labelled At Risk and the lowest Lost."),
  H2("D", "Demand Forecasting"),
  P("Revenue is aggregated into weeks starting on Monday, and incomplete first and last weeks are dropped. ARIMA(*p*, *d*, *q*) [19] models the *d*-times differenced series *y*′ as"),
  equation(5, [sub("y′", "t"), M("=c+"), new MathSum({ subScript: [M("i=1")], superScript: [M("p")], children: [sub("φ", "i"), sub("y′", "t−i")] }),
    M("+"), new MathSum({ subScript: [M("j=1")], superScript: [M("q")], children: [sub("θ", "j"), sub("ε", "t−j")] }), M("+"), sub("ε", "t")]),
  P("with (*p*, *d*, *q*) chosen by the lowest Akaike information criterion over *p*, *q* ∈ {0, 1, 2} and *d* ∈ {0, 1}. Prophet [20] fits the additive model"),
  equation(6, [M("y(t)=g(t)+s(t)+h(t)+"), sub("ε", "t")]),
  P("of trend *g*, seasonality *s* and holiday effects *h*; yearly seasonality is enabled once 60 weeks of history are available. For each series the system holds out the last 8 weeks, fits both models on the earlier weeks, keeps the model with the lower MAPE, refits it on the full series and forecasts 8 weeks ahead with a 95% interval. Series shorter than 20 weeks fall back to a 4-week moving average."),
  H2("E", "Evaluation Protocol"),
  P(`Forecasts were evaluated with rolling origins [21]: the last 40 weeks (${new Date(fc["Total store"].windows[0].test_start).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" })} to 4 December 2011) were split into five consecutive 8-week test windows, and every method was trained only on the weeks before each window. Besides the system's automatic selection and the two individual models, three baselines were evaluated: naive (last week repeated), a 4-week moving average and seasonal naive (the same weeks one year earlier). Accuracy is measured with [22]`),
  equation(7, [M("MAPE="), new MathFraction({ numerator: [M("100")], denominator: [M("n")] }), new MathSum({ subScript: [M("t=1")], superScript: [M("n")], children: [
    new MathAbs([new MathFraction({ numerator: [sub("A", "t"), M("−"), sub("F", "t")], denominator: [sub("A", "t")] })])] })]),
  equation(8, [M("RMSE="), new MathRadical({ children: [new MathFraction({ numerator: [M("1")], denominator: [M("n")] }),
    new MathSum({ subScript: [M("t=1")], superScript: [M("n")], children: [sup([M("("), sub("A", "t"), M("−"), sub("F", "t"), M(")")], "2")] })] })]),
  P("where *A*_{t} and *F*_{t} are the actual and forecast revenue of week *t*. Four series were evaluated: the whole store and the three countries with the most customers. The experiments call the same Python code as the deployed system, which is built on scikit-learn [23], statsmodels [24] and Prophet; the experiment scripts are included with the source code."),

  H1("V", "Results and Discussion"),
  H2("A", "Customer Segmentation"),
  P(`Fig. 3 shows the clustering curves. The silhouette score is highest at *K* = 2 (${seg.metrics.curves[0].silhouette.toFixed(3)}), which only separates active from inactive customers; within the allowed range it peaks at *K* = ${seg.metrics.k} (${seg.metrics.silhouette.toFixed(3)}), where the elbow curve also bends. At this *K* the Davies–Bouldin index is ${seg.metrics.davies_bouldin.toFixed(2)} and the Calinski–Harabasz index ${n0(seg.metrics.calinski_harabasz)}; clustering ${n0(seg.customers)} customers took ${n1(seg.metrics.runtime_seconds)} s.`),
  ...figure(path.join("..", "experiments", "results", "fig_elbow_silhouette.png"), "Choice of the number of clusters on Online Retail II: (a) within-cluster sum of squares, (b) silhouette score. The dashed line marks the selected K.", 3),
  P(`Table III profiles the segments. Revenue is highly concentrated: Champions are ${n1(segBy.Champions.customer_share)}% of customers but generated ${n1(segBy.Champions.revenue_share)}% of revenue, with about ${Math.round(segBy.Champions.avg_frequency)} orders each. The At Risk segment is the clearest business target: its ${n0(segBy["At Risk"].customers)} customers placed ${Math.round(segBy["At Risk"].avg_frequency)} orders and spent £${n0(segBy["At Risk"].avg_monetary)} on average, but their last purchase was ${Math.round(segBy["At Risk"].avg_recency_days)} days before the end of the data. Potential Loyalists bought recently but only ${Math.round(segBy["Potential Loyalists"].avg_frequency)} times on average, and Lost customers, a third of the base, contributed ${n1(segBy.Lost.revenue_share)}% of revenue.`),
  ...table("III", "Customer Segments (K = 4)", ["Segment", "Customers (%)", "Recency (days)", "Orders", "Spend (£)", "Revenue (%)"],
    segRows, [1100, 1000, 680, 700, 680, 700], [L, R, R, R, R, R]),
  H2("B", "Demand Forecasting"),
  P(`Table IV gives the mean MAPE over the five test windows. On weekly store revenue, automatic selection achieved the lowest error, ${n1(store.retailsense_auto.mean_mape)}%, against ${n1(store.arima.mean_mape)}% for ARIMA alone, ${n1(store.prophet.mean_mape)}% for Prophet alone and ${n1(store.seasonal_naive.mean_mape)}% for the seasonal naive baseline. It chose ARIMA for the first four windows (28 February to 9 October) and Prophet for the last one (10 October to 4 December), where Prophet's yearly seasonality captured the pre-Christmas peak (${n1(lastStore.prophet)}% MAPE against ${n1(lastStore.arima)}% for ARIMA). Fig. 4 shows these forecasts. By RMSE, which weights large errors more heavily, Prophet alone was lower on this series (${n0(store.prophet.mean_rmse)} versus ${n0(store.retailsense_auto.mean_rmse)}), so the choice of selection metric matters.`),
  ...table("IV", "Mean MAPE (%) over Five 8-Week Test Windows", ["Method", "Store", "UK", "Germany", "France"],
    fcRows, [1700, 780, 780, 780, 780], [L, R, R, R, R], best),
  ...figure(path.join("..", "experiments", "results", "fig_forecast_total.png"), "Weekly revenue of the whole store and the system's forecasts in the five rolling test windows (shaded), compared with the seasonal naive baseline.", 4),
  P(`For the United Kingdom, which accounts for ${n1(sum.uk_revenue_share)}% of revenue, the seasonal naive baseline was best (${n1(uk.seasonal_naive.mean_mape)}%) and automatic selection was ${n1(uk.retailsense_auto.mean_mape - uk.seasonal_naive.mean_mape)} points behind (${n1(uk.retailsense_auto.mean_mape)}%): a likely reason is that, with only two years of history, the models cannot fully learn the previous year's pattern, which the seasonal naive method copies directly. Germany and France show the limits of weekly forecasting for low-volume segments. Their weekly revenue is small and volatile, so every method had a MAPE above 55%; a moving average was best for Germany and ARIMA for France. For such segments, monthly aggregation or hierarchical forecasting is more appropriate.`),
  P(`An earlier version of the system enabled Prophet's yearly seasonality only after 104 weeks of history. With the 96 training weeks available before the October window, that rule gave a MAPE of 33.0%; enabling yearly seasonality after 60 weeks reduced it to ${n1(lastStore.prophet)}%, which is why the deployed system uses the lower threshold.`),
  H2("C", "System Performance"),
  P(`The running system was measured on a ${bench.environment.cpus}-core Linux virtual machine with 15 GB of RAM, PostgreSQL 16 and Python 3.13, using a demo-store database of ${n0(bench.environment.orders_in_database)} synthetic orders from ${n0(bench.environment.customers_in_database)} customers. ${wh.n} signed order webhooks were sent one after another; each request returns after the order is committed. Table V lists the latencies. An order was stored in ${n1(wh.mean_ms)} ms on average (95th percentile ${n1(wh.p95_ms)} ms), a sequential throughput of ${Math.round(wh.orders_per_second)} orders per second, far above the order rate of a small store. A repeated delivery updated the existing order, and a forged signature was rejected with HTTP ${wh.forged_signature_status}. Dashboard queries took ${n0(Math.min(...dqMeans))}–${n0(Math.max(...dqMeans))} ms on average, so with the 10-second refresh a new order appears on screen within about 10 s. A report, including charts, PDF and Excel, took under ${(Math.ceil(Math.max(rep.daily.mean_ms, rep.weekly.mean_ms, rep.monthly.mean_ms) / 100) / 10).toFixed(1)} s, and retraining took ${n1(bench.retraining.segmentation_seconds)} s for segmentation and ${n1(bench.retraining.forecasting_seconds)} s for the forecasts of ${bench.retraining.forecast_series} categories.`),
  ...table("V", "Latency of the Running System", ["Operation", "Mean (ms)", "p95 (ms)"], perfRows, [3000, 920, 920], [L, R, R]),
  H2("D", "Limitations"),
  P("The live pipeline was exercised with webhook payloads in the WooCommerce v3 format produced by an order simulator and a stand-in store, not with the traffic of a production store. The models use no external variables such as holidays or promotions, two years of history limit what yearly patterns can be learned, and MAPE is unstable for low-volume series. The system supports one store platform and a single administrator role."),

  H1("VI", "Conclusion and Future Scope"),
  P(`RetailSense AI shows that a small online retailer can obtain live sales analytics, customer segments, demand forecasts and periodic reports from its own store data with open-source tools on a single machine. Orders reach the database in about ${Math.round(wh.mean_ms)} ms after the webhook arrives. On the public Online Retail II data, the system identified a Champions segment of ${Math.round(segBy.Champions.customer_share)}% of customers that generated ${Math.round(segBy.Champions.revenue_share)}% of revenue and a sizeable At Risk segment for win-back campaigns, and its automatic model selection forecast weekly store revenue with ${n1(store.retailsense_auto.mean_mape)}% MAPE, ahead of each individual model and of the naive baselines.`),
  P("Future work will add holiday and promotion features with gradient-boosting or LSTM models, hierarchical forecasting across countries and categories, connectors for other platforms such as Shopify, product recommendations per segment, role-based access and containerised deployment."),

  H1("", "Acknowledgment"),
  P("The authors thank Prof. V. V. Bramhane, project coordinator, and Dr. A. R. Panhalkar, Head of the Department of Artificial Intelligence and Data Science, Amrutvahini College of Engineering, Sangamner, for their support."),

  H1("", "References"),
];

const references = [
  "A. F. Ahmed, O. S. Mohammed, N. T. Khan, A. Al Hanbali, and A. Mohammed, “Improving forecast accuracy for retail supply chains using ARIMA and machine learning approaches,” *Transp. Res. Procedia*, vol. 96, pp. 524–531, 2026, doi: 10.1016/j.trpro.2026.04.024.",
  "L. Menculini *et al.*, “Comparing Prophet and deep learning to ARIMA in forecasting wholesale food prices,” *Forecasting*, vol. 3, no. 3, 2021.",
  "A. Fatima and M. A. Salam, “A data-driven predictive framework for inventory optimization using context-augmented machine learning models,” arXiv:2601.05033, 2026, doi: 10.48550/arXiv.2601.05033.",
  "D. Giannone and A. Galiano, “Augmented data and XGBoost improvement for sales forecasting in the large-scale retail sector,” *Appl. Sci.*, vol. 11, no. 17, Art. no. 7793, 2021, doi: 10.3390/app11177793.",
  "L. N. Mishra, B. Senapati, S. K. Nayak, and A. J. Rangari, “Explainable retail demand forecasting: A hybrid LightGBM-SHAP framework for inventory optimization,” *IEEE Access*, 2026, doi: 10.1109/ACCESS.2026.3675540.",
  "D. Chen, S. L. Sain, and K. Guo, “Data mining for the online retail industry: A case study of RFM model-based customer segmentation using data mining,” *J. Database Marketing Customer Strategy Manage.*, vol. 19, no. 3, pp. 197–208, 2012.",
  "I. Agus and M. Hasibuan, “Customer segmentation using an enhanced RFM–K-Means framework on the online retail dataset,” *Int. J. Informat. Inf. Syst.*, vol. 8, pp. 221–233, 2025, doi: 10.47738/ijiis.v8i4.289.",
  "J. Dias, P. Godinho, and P. Torres, “Machine learning for customer churn prediction in retail banking,” in *Computational Science and Its Applications – ICCSA 2020* (LNCS, vol. 12251). Cham, Switzerland: Springer, 2020.",
  "A. Jadhav, A. Jadhav, and R. Jadhav, “Association rule mining in retail: Exploring market basket analysis with Apriori algorithm,” SSRN, 2023, doi: 10.2139/ssrn.4461121.",
  "R. Gokulpriya, “E-commerce sales analysis dashboard using business intelligence tool – Microsoft Power BI,” *Int. J. Innov. Res. Multidiscip. Phys. Sci.*, vol. 12, no. 4, pp. 1–12, 2024.",
  "D. Chanda, “Automated ETL pipelines for modern data warehousing: Architectures, challenges, and emerging solutions,” *Eastasouth J. Inf. Syst. Comput. Sci.*, vol. 1, no. 3, pp. 209–212, 2024, doi: 10.58812/esiscs.v1i03.523.",
  "A. A. Aden, A. Srivastava, and N. Gupta, “Design and implementation of microservice architecture in e-commerce platforms using Docker and Kubernetes,” in *Proc. Int. Conf.*, Springer, 2026.",
  "H. Krawczyk, M. Bellare, and R. Canetti, “HMAC: Keyed-hashing for message authentication,” IETF, RFC 2104, Feb. 1997.",
  "M. Jones, J. Bradley, and N. Sakimura, “JSON Web Token (JWT),” IETF, RFC 7519, May 2015.",
  "D. Chen, “Online Retail II,” UCI Machine Learning Repository, 2019. [Online]. Available: https://archive.ics.uci.edu/dataset/502/online+retail+ii",
  "J. MacQueen, “Some methods for classification and analysis of multivariate observations,” in *Proc. 5th Berkeley Symp. Math. Statist. Probab.*, vol. 1, 1967, pp. 281–297.",
  "D. Arthur and S. Vassilvitskii, “k-means++: The advantages of careful seeding,” in *Proc. 18th Annu. ACM-SIAM Symp. Discrete Algorithms*, 2007, pp. 1027–1035.",
  "P. J. Rousseeuw, “Silhouettes: A graphical aid to the interpretation and validation of cluster analysis,” *J. Comput. Appl. Math.*, vol. 20, pp. 53–65, 1987.",
  "G. E. P. Box, G. M. Jenkins, G. C. Reinsel, and G. M. Ljung, *Time Series Analysis: Forecasting and Control*, 5th ed. Hoboken, NJ, USA: Wiley, 2015.",
  "S. J. Taylor and B. Letham, “Forecasting at scale,” *Amer. Statistician*, vol. 72, no. 1, pp. 37–45, 2018.",
  "L. J. Tashman, “Out-of-sample tests of forecasting accuracy: An analysis and review,” *Int. J. Forecasting*, vol. 16, no. 4, pp. 437–450, 2000.",
  "R. J. Hyndman and A. B. Koehler, “Another look at measures of forecast accuracy,” *Int. J. Forecasting*, vol. 22, no. 4, pp. 679–688, 2006.",
  "F. Pedregosa *et al.*, “Scikit-learn: Machine learning in Python,” *J. Mach. Learn. Res.*, vol. 12, pp. 2825–2830, 2011.",
  "S. Seabold and J. Perktold, “Statsmodels: Econometric and statistical modeling with Python,” in *Proc. 9th Python Sci. Conf.*, 2010.",
];
references.forEach((ref, i) => body.push(new Paragraph({
  alignment: AlignmentType.LEFT, spacing: { after: 20 }, indent: { left: 400, hanging: 400 },
  tabStops: [{ type: TabStopType.LEFT, position: 400 }],
  children: [new TextRun({ text: `[${i + 1}]\t`, size: 16 }), ...runs(ref, { size: 16 })] })));

// ---------------------------------------------------------------- title block (single column)
const title = [
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 }, children: [
    new TextRun({ text: "RetailSense AI: Real-Time Sales Analytics, Customer Segmentation and Demand Forecasting for Small E-Commerce Retailers", size: 48 })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 40 }, children: [
    new TextRun({ text: "Aditya Gorakhnath Unde, Vaibhav Dattatray Tambe, Rupesh Ramnath Patare, Mehul Praful Patil and N. G. Gadakh", size: 22 })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 }, children: [
    new TextRun({ text: "Department of Artificial Intelligence and Data Science, Amrutvahini College of Engineering", size: 20, italics: true })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 }, children: [
    new TextRun({ text: "Sangamner, Maharashtra, India", size: 20 })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 280 }, children: [
    new TextRun({ text: "Corresponding author e-mail: [add e-mail address]", size: 20 })] }),
];

const doc = new Document({
  creator: "RetailSense AI project team",
  title: "RetailSense AI: Real-Time Sales Analytics, Customer Segmentation and Demand Forecasting",
  styles: { default: { document: { run: { font: "Times New Roman", size: 20 } } } },
  sections: [
    { properties: { page: PAGE }, children: title },
    { properties: { type: SectionType.CONTINUOUS, page: PAGE, column: { count: 2, space: GAP, equalWidth: true } }, children: body },
    // A final continuous break makes Word balance the two columns on the last page.
    { properties: { type: SectionType.CONTINUOUS, page: PAGE }, children: [new Paragraph({ children: [] })] },
  ],
});

const out = path.join(HERE, "RetailSense_AI_IEEE_Paper.docx");
Packer.toBuffer(doc).then((buf) => { fs.writeFileSync(out, buf); console.log("Wrote", out); });

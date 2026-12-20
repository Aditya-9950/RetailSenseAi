"""Evaluate RetailSense's segmentation and forecasting models on a real public dataset.

Dataset: "Online Retail II", UCI Machine Learning Repository (D. Chen, 2019),
https://archive.ics.uci.edu/dataset/502/online+retail+ii - every transaction of a UK-based
online gift retailer from 01 Dec 2009 to 09 Dec 2011 (two sheets, about 1.07 million rows).

Download online_retail_II.xlsx from that page, then run:

    python experiments/uci_online_retail.py --data path/to/online_retail_II.xlsx

The experiment calls the same model code the running system uses
(ml.segmentation.cluster_rfm, ml.forecasting.forecast_category / mape / rmse), so the
numbers describe the deployed models. Results go to experiments/results/:
uci_results.json (every number reported in the paper) and the figures as PNG.

The dataset has no product categories, so demand is forecast for the whole store and
for the largest countries (the system's "region" dimension) instead of per category.
"""
import argparse
import json
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))          # lets the script import the project's own modules

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import calinski_harabasz_score, davies_bouldin_score
from sklearn.preprocessing import StandardScaler

from ml.forecasting import arima_forecast, forecast_category, mape, prophet_forecast, rmse
from ml.segmentation import cluster_rfm

RESULTS = PROJECT / "experiments" / "results"
HORIZON = 8           # weeks forecast, as in the deployed system
HOLDOUT = 8           # weeks the system holds out to choose between ARIMA and Prophet
ORIGINS = 5           # rolling evaluation: 5 consecutive 8-week test windows (the last 40 weeks)
TOP_COUNTRIES = 3     # countries with the most customers (besides the whole store)

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
                     "font.size": 8,
                     "axes.titlesize": 8, "axes.labelsize": 8, "legend.fontsize": 7,
                     "xtick.labelsize": 7, "ytick.labelsize": 7, "axes.spines.top": False,
                     "axes.spines.right": False})
BLUE, ORANGE, AQUA, GRAY = "#2a78d6", "#eb6834", "#1baf7a", "#6b6a65"


# --------------------------------------------------------------------------- data
def load_raw(path: Path) -> pd.DataFrame:
    """Read both sheets of the Excel file. A parquet copy is cached next to the results."""
    cache = RESULTS / "online_retail_ii.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    sheets = pd.read_excel(path, sheet_name=None, dtype={"Invoice": str, "StockCode": str})
    df = pd.concat(sheets.values(), ignore_index=True)
    df["Description"] = df["Description"].astype("string")
    RESULTS.mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache, index=False)
    return df


def clean(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Apply the same rules as the system's ETL (etl/transform.py) and count what each step removes."""
    steps = [{"step": "Raw transaction lines", "rows": len(df)}]

    def keep(mask, label):
        nonlocal df
        df = df[mask]
        steps.append({"step": label, "rows": len(df)})

    keep(~df.duplicated(), "Exact duplicate lines removed")
    keep(~df["Invoice"].astype(str).str.startswith("C"), "Cancelled invoices removed")
    keep((df["Quantity"] > 0) & (df["Price"] > 0), "Non-positive quantity or price removed")
    # Real products have a 5-digit stock code (optionally with a letter suffix). Postage, bank
    # charges, discounts, manual adjustments and test codes do not, and are not product sales.
    keep(df["StockCode"].astype(str).str.match(r"^\d{5}"), "Non-product codes (postage, fees, adjustments) removed")

    df = df.copy()
    df["Revenue"] = df["Quantity"] * df["Price"]
    df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"])
    return df, steps


# --------------------------------------------------------------------------- segmentation
def segmentation(sales: pd.DataFrame) -> dict:
    known = sales.dropna(subset=["Customer ID"])
    per_customer = known.groupby("Customer ID").agg(
        last=("InvoiceDate", "max"), frequency=("Invoice", "nunique"), monetary=("Revenue", "sum"))
    reference = known["InvoiceDate"].max() + pd.Timedelta(days=1)   # same rule as ml.segmentation
    rfm = pd.DataFrame({
        "recency": (reference - per_customer["last"]).dt.days,
        "frequency": per_customer["frequency"].astype(int),
        "monetary": per_customer["monetary"].astype(float),
    })

    started = time.perf_counter()
    segmented, metrics = cluster_rfm(rfm)
    seconds = time.perf_counter() - started

    features = StandardScaler().fit_transform(np.log1p(rfm[["recency", "frequency", "monetary"]]))
    metrics["davies_bouldin"] = round(float(davies_bouldin_score(features, segmented["cluster_id"])), 4)
    metrics["calinski_harabasz"] = round(float(calinski_harabasz_score(features, segmented["cluster_id"])), 1)
    metrics["runtime_seconds"] = round(seconds, 2)

    total_revenue = segmented["monetary"].sum()
    profile = (segmented.groupby("segment_label")
               .agg(customers=("recency", "size"), recency=("recency", "mean"), frequency=("frequency", "mean"),
                    monetary=("monetary", "mean"), revenue=("monetary", "sum"))
               .sort_values("monetary", ascending=False))
    segments = [
        {"segment": name, "customers": int(r.customers),
         "customer_share": round(100 * r.customers / len(segmented), 1),
         "avg_recency_days": round(float(r.recency), 1), "avg_frequency": round(float(r.frequency), 2),
         "avg_monetary": round(float(r.monetary), 2),
         "revenue_share": round(100 * float(r.revenue) / total_revenue, 1)}
        for name, r in profile.iterrows()
    ]
    return {"customers": int(len(rfm)), "lines_with_customer_id": int(len(known)),
            "metrics": metrics, "segments": segments}


# --------------------------------------------------------------------------- forecasting
def weekly(sales: pd.DataFrame) -> pd.DataFrame:
    """Weekly revenue (weeks start Monday) for the whole store and the largest countries.
    The first and last weeks of the data are incomplete and are dropped."""
    # Countries with the most customers. (The countries with the most revenue after the UK - EIRE and
    # the Netherlands - are dominated by a handful of wholesale buyers and give erratic weekly series.)
    top = sales.groupby("Country")["Customer ID"].nunique().nlargest(TOP_COUNTRIES).index.tolist()
    daily = sales.set_index("InvoiceDate").resample("D")["Revenue"].sum().to_frame("Total store")
    for country in top:
        daily[country] = sales[sales["Country"] == country].set_index("InvoiceDate").resample("D")["Revenue"].sum()
    daily = daily.fillna(0.0)
    week = daily.resample("W-MON", label="left", closed="left").sum()
    first_full = daily.index.min() + pd.offsets.Week(weekday=0) if daily.index.min().weekday() else daily.index.min()
    last_full_end = daily.index.max() - pd.Timedelta(days=(daily.index.max().weekday() + 1) % 7)
    return week[(week.index >= first_full) & (week.index + pd.Timedelta(days=6) <= last_full_end + pd.Timedelta(days=1))]


def predict_all(train: pd.Series, history: pd.Series) -> dict[str, np.ndarray]:
    """Forecast the next HORIZON weeks after `train` with every method compared in the paper."""
    start = len(train)
    preds = {
        # What the deployed system does: hold out the last 8 weeks of `train`, pick ARIMA or
        # Prophet by MAPE on them, refit the winner on all of `train` and forecast.
        "retailsense_auto": forecast_category(train, HORIZON, HOLDOUT)["forecast"]["predicted"].to_numpy(),
        "arima": arima_forecast(train, HORIZON)[0]["predicted"].to_numpy(),
        "prophet": prophet_forecast(train, HORIZON)["predicted"].to_numpy(),
        # Reference forecasts every model should beat.
        "naive": np.repeat(train.iloc[-1], HORIZON),                               # last week repeated
        "moving_average_4": np.repeat(train.tail(4).mean(), HORIZON),              # mean of last 4 weeks
        "seasonal_naive": history.iloc[start - 52:start - 52 + HORIZON].to_numpy(),  # same weeks last year
    }
    return preds


def forecasting(sales: pd.DataFrame) -> dict:
    """Rolling-origin evaluation: the last ORIGINS x HORIZON weeks are split into consecutive
    windows; for each window every method is trained only on the weeks before it."""
    table = weekly(sales)
    results = {}
    for name in table.columns:
        series = table[name]
        windows, per_method = [], {}
        started = time.perf_counter()
        for k in range(ORIGINS, 0, -1):
            cut = len(series) - k * HORIZON
            train, test = series.iloc[:cut], series.iloc[cut:cut + HORIZON]
            preds = predict_all(train, series)
            selected = forecast_category(train, HORIZON, HOLDOUT)["selected"]
            window = {"test_start": test.index[0].date().isoformat(), "train_weeks": int(len(train)),
                      "auto_selected": selected, "actual": test.round(2).tolist(),
                      "mape": {m: round(mape(test, p), 2) for m, p in preds.items()},
                      "rmse": {m: round(rmse(test, p), 2) for m, p in preds.items()},
                      "pred": {m: np.round(p, 2).tolist() for m, p in preds.items()}}
            windows.append(window)
            for m in preds:
                per_method.setdefault(m, {"mape": [], "rmse": []})
                per_method[m]["mape"].append(window["mape"][m])
                per_method[m]["rmse"].append(window["rmse"][m])
        summary = {m: {"mean_mape": round(float(np.mean(v["mape"])), 2),
                       "mean_rmse": round(float(np.mean(v["rmse"])), 2)} for m, v in per_method.items()}
        results[name] = {
            "weeks": int(len(series)), "windows": windows, "summary": summary,
            "runtime_seconds": round(time.perf_counter() - started, 1),
            "history": {"periods": [d.date().isoformat() for d in series.index], "values": series.round(2).tolist()},
        }
    return results


# --------------------------------------------------------------------------- figures
def fig_elbow(seg: dict) -> None:
    curves = pd.DataFrame(seg["metrics"]["curves"])
    k = seg["metrics"]["k"]
    fig, (a, b) = plt.subplots(1, 2, figsize=(3.5, 1.6))
    a.plot(curves["k"], curves["wcss"], marker="o", ms=3.5, color=BLUE, lw=1.4)
    a.set(xlabel="Number of clusters K", ylabel="WCSS", title="(a) Elbow method")
    b.plot(curves["k"], curves["silhouette"], marker="o", ms=3.5, color=BLUE, lw=1.4)
    b.set(xlabel="Number of clusters K", ylabel="Silhouette score", title="(b) Silhouette score")
    for ax in (a, b):
        ax.axvline(k, color=GRAY, ls="--", lw=0.8)
        ax.set_xticks(curves["k"])
        ax.grid(axis="y", color="#e2e2e2", lw=0.5)
    a.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    fig.tight_layout(pad=0.4, w_pad=1.6)
    fig.savefig(RESULTS / "fig_elbow_silhouette.png", dpi=300)
    plt.close(fig)


def fig_forecast(fc: dict, name: str = "Total store") -> None:
    r = fc[name]
    hist = pd.Series(r["history"]["values"], index=pd.to_datetime(r["history"]["periods"])) / 1000
    fig, ax = plt.subplots(figsize=(3.5, 2.05))
    ax.plot(hist.index, hist.values, color=GRAY, lw=1.1, label="Actual")
    for i, w in enumerate(r["windows"]):
        idx = pd.date_range(w["test_start"], periods=len(w["actual"]), freq="W-MON")
        ax.axvspan(idx[0], idx[-1] + pd.Timedelta(days=6), color="#f0f0ee" if i % 2 == 0 else "#e6e6e3", lw=0, zorder=0)
        ax.plot(idx, np.array(w["pred"]["retailsense_auto"]) / 1000, color=BLUE, lw=1.4, marker="o", ms=2.4,
                label="RetailSense forecast" if i == 0 else None)
        ax.plot(idx, np.array(w["pred"]["seasonal_naive"]) / 1000, color=ORANGE, lw=1.0, ls="--",
                label="Seasonal naive" if i == 0 else None)
    ax.set_ylabel("Revenue (thousand GBP)")
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", color="#e2e2e2", lw=0.5)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, frameon=False, fontsize=6.5,
              handlelength=1.8, columnspacing=1.0, borderaxespad=0.2)
    ax.xaxis.set_major_locator(matplotlib.dates.MonthLocator(bymonth=(1, 7)))
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b %Y"))
    ax.set_xlim(hist.index[0] - pd.Timedelta(days=7), hist.index[-1] + pd.Timedelta(days=14))
    fig.tight_layout(pad=0.4)
    fig.savefig(RESULTS / "fig_forecast_total.png", dpi=300)
    plt.close(fig)


# --------------------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, help="path to online_retail_II.xlsx")
    parser.add_argument("--figures-only", action="store_true", help="redraw the figures from uci_results.json")
    args = parser.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    if args.figures_only:
        saved = json.loads((RESULTS / "uci_results.json").read_text())
        fig_elbow(saved["segmentation"])
        fig_forecast(saved["forecasting"])
        print(f"Figures redrawn in {RESULTS}")
        return
    if args.data is None:
        parser.error("--data is required (path to online_retail_II.xlsx)")

    print("Loading data (the first run reads the Excel file, which takes a few minutes) ...")
    raw = load_raw(args.data)
    sales, steps = clean(raw)
    summary = {
        "first_date": sales["InvoiceDate"].min().isoformat(), "last_date": sales["InvoiceDate"].max().isoformat(),
        "invoices": int(sales["Invoice"].nunique()), "products": int(sales["StockCode"].nunique()),
        "countries": int(sales["Country"].nunique()),
        "customers": int(sales["Customer ID"].nunique()), "revenue_gbp": round(float(sales["Revenue"].sum()), 2),
        "uk_revenue_share": round(100 * float(sales.loc[sales["Country"] == "United Kingdom", "Revenue"].sum()
                                              / sales["Revenue"].sum()), 1),
    }
    print("Cleaning:", *[f"  {s['step']}: {s['rows']:,}" for s in steps], sep="\n")

    print("Segmenting customers ...")
    seg = segmentation(sales)
    print(f"  K = {seg['metrics']['k']}, silhouette = {seg['metrics']['silhouette']}")

    print("Forecasting (ARIMA and Prophet for each series) ...")
    fc = forecasting(sales)
    for name, r in fc.items():
        print(f"  {name:<16} mean MAPE over {ORIGINS} windows: " + "  ".join(
            f"{m} {v['mean_mape']}%" for m, v in r["summary"].items())
              + "  | auto picked: " + ", ".join(w["auto_selected"] for w in r["windows"]))

    fig_elbow(seg)
    fig_forecast(fc)
    out = {"dataset": "UCI Online Retail II", "cleaning": steps, "summary": summary,
           "segmentation": seg, "forecasting": fc, "settings": {"horizon_weeks": HORIZON, "holdout_weeks": HOLDOUT, "origins": ORIGINS}}
    (RESULTS / "uci_results.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"Results written to {RESULTS}")


if __name__ == "__main__":
    main()

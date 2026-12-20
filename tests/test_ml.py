"""Segmentation and forecasting (report test cases TC09, TC10, TC14)."""
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import func, select

from backend.models import CustomerSegment, Forecast, ModelMetric
from ml.forecasting import forecast_category, mape, rmse
from ml.segmentation import cluster_rfm, compute_rfm, name_clusters
from scripts.seed_demo_data import seed
from tests.conftest import send_webhook, woo_order


@pytest.fixture()
def seeded(db):
    """About 40 weeks of synthetic history: enough to train and test every model."""
    seed(db, days=290, customers=150, orders_per_day=12)
    return db


# --------------------------------------------------------------------------- RFM
def test_rfm_matches_hand_calculation(client, db):
    send_webhook(client, woo_order(1, "a@example.com", when=datetime(2026, 3, 1, 9), lines=[("X", "X", 100.0, 1)]))
    send_webhook(client, woo_order(2, "a@example.com", when=datetime(2026, 3, 11, 9), lines=[("X", "X", 100.0, 2)]))
    send_webhook(client, woo_order(3, "b@example.com", when=datetime(2026, 3, 21, 9), lines=[("X", "X", 100.0, 5)]))
    send_webhook(client, woo_order(4, "b@example.com", when=datetime(2026, 3, 22, 9), status="cancelled"))
    rfm = compute_rfm(db).sort_values("monetary").reset_index(drop=True)
    # Reference date = day after the latest valid order (22 March 09:00).
    assert rfm.loc[0].tolist() == [11, 2, 300.0]      # customer a: last order 11 March
    assert rfm.loc[1].tolist() == [1, 1, 500.0]       # customer b: the cancelled order is ignored


def test_cluster_names_follow_the_rfm_profile():
    profile = pd.DataFrame({"recency": [5, 20, 200, 400], "frequency": [60, 12, 22, 3],
                            "monetary": [120000, 24000, 44000, 6000]})
    assert name_clusters(profile, overall_recency=140, median_frequency=5) == {
        0: "Champions", 1: "Loyal Customers", 2: "At Risk", 3: "Lost"}


def test_recent_but_infrequent_buyers_are_not_called_loyal():
    # Same shape as the UCI Online Retail II result: a recent group that averages only 3 orders.
    profile = pd.DataFrame({"recency": [28, 28, 227, 393], "frequency": [19.2, 3.0, 5.1, 1.4],
                            "monetary": [10590, 841, 1978, 317]})
    assert name_clusters(profile, overall_recency=150, median_frequency=3) == {
        0: "Champions", 1: "Potential Loyalists", 2: "At Risk", 3: "Lost"}


def test_every_customer_gets_exactly_one_segment(seeded):
    rfm = compute_rfm(seeded)
    segmented, metrics = cluster_rfm(rfm)
    assert len(segmented) == len(rfm) and segmented["segment_label"].notna().all()
    assert segmented["cluster_id"].nunique() == metrics["k"] and 3 <= metrics["k"] <= 6
    assert -1 <= metrics["silhouette"] <= 1 and len(metrics["curves"]) == 7


# --------------------------------------------------------------------------- forecast metrics
def test_mape_and_rmse():
    assert mape([100, 200], [110, 180]) == pytest.approx(10.0)
    assert rmse([100, 200], [110, 180]) == pytest.approx(np.sqrt(250))
    assert mape([0, 100], [50, 100]) == pytest.approx(0.0)      # zero actuals are skipped
    assert mape([0, 0], [1, 2]) is None


def test_forecast_category_returns_horizon_with_bounds():
    weeks = pd.date_range("2025-01-06", periods=60, freq="W-MON")
    rng = np.random.default_rng(0)
    series = pd.Series(1000 + 10 * np.arange(60) + rng.normal(0, 40, 60), index=weeks)
    result = forecast_category(series, horizon=6, holdout=8)
    fc = result["forecast"]
    assert result["selected"] in ("arima", "prophet") and len(fc) == 6
    assert fc.index[0] == weeks[-1] + pd.Timedelta(weeks=1)
    assert (fc["lower"] <= fc["predicted"]).all() and (fc["predicted"] <= fc["upper"]).all()
    assert set(result["metrics"]) == {"arima", "prophet"}
    assert result["metrics"][result["selected"]]["mape"] < 15       # a clean trend should be easy
    assert len(result["holdout"]["actual"]) == 8


def test_short_history_uses_moving_average():
    weeks = pd.date_range("2026-01-05", periods=6, freq="W-MON")
    result = forecast_category(pd.Series([10.0, 12, 11, 13, 12, 14], index=weeks), horizon=4, holdout=8)
    assert result["selected"] == "moving_average" and len(result["forecast"]) == 4
    assert result["forecast"]["predicted"].iloc[0] == pytest.approx(12.5)


# --------------------------------------------------------------------------- end to end
def test_retrain_then_segments_and_forecast_endpoints(client, auth, seeded):
    result = client.post("/models/retrain", headers=auth).json()
    assert result["segmentation"]["status"] == "ok" and result["forecasting"]["status"] == "ok"

    segments = client.get("/segments", headers=auth).json()
    customers = seeded.scalar(select(func.count()).select_from(CustomerSegment))
    assert sum(s["customers"] for s in segments["segments"]) == customers > 0
    assert segments["evaluation"]["k"] == len(segments["segments"])

    overview = client.get("/forecast", headers=auth).json()
    assert len(overview) == 6
    forecast = client.get("/forecast/Groceries", headers=auth).json()
    assert len(forecast["forecast"]) == 8 and forecast["model"] in ("arima", "prophet")
    assert all(f["lower"] <= f["predicted"] <= f["upper"] for f in forecast["forecast"])
    assert forecast["history"] and forecast["evaluation"]["holdout"]


def test_unknown_category_is_404(client, auth):
    assert client.get("/forecast/Nonexistent", headers=auth).status_code == 404


def test_scheduler_jobs_refresh_the_models(client, seeded):
    from backend import scheduler
    scheduler.segmentation_job()
    scheduler.forecasting_job()
    with scheduler.SessionLocal() as fresh:
        assert fresh.scalar(select(func.count()).select_from(CustomerSegment)) > 0
        assert fresh.scalar(select(func.count()).select_from(Forecast)) == 6 * 8
        assert fresh.scalar(select(func.count()).select_from(ModelMetric)) == 7

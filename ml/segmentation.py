"""Customer segmentation: RFM analysis + K-Means clustering.

Steps: RFM per customer -> log transform -> standardise -> K-Means for several K ->
pick K with the Elbow curve / Silhouette Score -> name each cluster from its RFM profile.
"""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import CustomerSegment, ModelMetric, Order

K_RANGE = range(2, 9)          # K values evaluated for the elbow and silhouette curves
K_CHOICES = range(3, 7)        # K values we allow as the final answer (3-6 usable segments)

# Segment names. A cluster is "active" if its customers bought more recently than average.
ACTIVE_NAMES = ["Champions", "Loyal Customers", "Potential Loyalists", "Occasional Buyers", "Low Spenders"]
INACTIVE_NAMES = ["At Risk", "Hibernating", "Dormant", "Lost"]      # first = most valuable, last = least
DISPLAY_ORDER = ACTIVE_NAMES + INACTIVE_NAMES


def name_clusters(profile: pd.DataFrame, overall_recency: float, median_frequency: float | None = None) -> dict[int, str]:
    """Give every cluster a business name from its average recency, frequency and monetary value.

    Active clusters (bought more recently than the average customer), richest first:
        Champions; then "Loyal Customers" only if the cluster buys at least twice as often as the
        median customer, otherwise "Potential Loyalists" (recent, but not yet repeat buyers); then
        Occasional Buyers, Low Spenders.
    Inactive clusters, richest first: At Risk (valuable customers who stopped buying), ..., Lost.
    """
    if median_frequency is None:
        median_frequency = float(profile["frequency"].median())
    active = profile[profile["recency"] <= overall_recency].sort_values("monetary", ascending=False)
    inactive = profile[profile["recency"] > overall_recency].sort_values("monetary", ascending=False)

    names: dict[int, str] = {}
    later = ["Potential Loyalists", "Occasional Buyers", "Low Spenders"]
    for i, cluster in enumerate(active.index):
        if i == 0:
            names[cluster] = "Champions"
        elif "Loyal Customers" not in names.values() and active.loc[cluster, "frequency"] >= 2 * median_frequency:
            names[cluster] = "Loyal Customers"
        else:
            names[cluster] = later.pop(0) if later else f"Active Segment {i + 1}"

    if len(inactive) == 1:
        # A single inactive group: "At Risk" only if it used to spend as much as the typical cluster.
        valuable = inactive["monetary"].iloc[0] >= profile["monetary"].median()
        names[inactive.index[0]] = "At Risk" if valuable else "Lost"
    else:
        for i, cluster in enumerate(inactive.index):
            last = i == len(inactive) - 1
            names[cluster] = "Lost" if last else INACTIVE_NAMES[min(i, len(INACTIVE_NAMES) - 2)]
    return names


def compute_rfm(db: Session) -> pd.DataFrame:
    """One row per customer: recency (days), frequency (orders), monetary (total spent)."""
    rows = db.execute(
        select(
            Order.customer_id,
            func.max(Order.order_date).label("last_order"),
            func.count(Order.order_id).label("frequency"),
            func.sum(Order.total).label("monetary"),
        )
        .where(Order.status.in_(settings.VALID_ORDER_STATUSES))
        .group_by(Order.customer_id)
    ).all()
    if not rows:
        return pd.DataFrame(columns=["recency", "frequency", "monetary"])
    df = pd.DataFrame(rows, columns=["customer_id", "last_order", "frequency", "monetary"]).set_index("customer_id")
    df["last_order"] = pd.to_datetime(df["last_order"])
    reference = df["last_order"].max() + timedelta(days=1)   # the day after the latest order
    df["recency"] = (reference - df["last_order"]).dt.days
    df["frequency"] = df["frequency"].astype(int)
    df["monetary"] = df["monetary"].astype(float)
    return df[["recency", "frequency", "monetary"]]


def cluster_rfm(rfm: pd.DataFrame, random_state: int = 42) -> tuple[pd.DataFrame, dict]:
    """Cluster customers. Returns (rfm with cluster_id + segment_label, evaluation metrics)."""
    features = StandardScaler().fit_transform(np.log1p(rfm[["recency", "frequency", "monetary"]]))

    max_k = min(max(K_RANGE), len(rfm) - 1)
    curves, models = [], {}
    for k in range(2, max_k + 1):
        model = KMeans(n_clusters=k, n_init=10, random_state=random_state).fit(features)
        score = silhouette_score(features, model.labels_, sample_size=min(len(rfm), 10_000),
                                 random_state=random_state)
        curves.append({"k": k, "wcss": round(float(model.inertia_), 2), "silhouette": round(float(score), 4)})
        models[k] = model

    candidates = [c for c in curves if c["k"] in K_CHOICES] or curves
    best = max(candidates, key=lambda c: c["silhouette"])
    k = best["k"]

    out = rfm.copy()
    out["cluster_id"] = models[k].labels_

    profile = out.groupby("cluster_id")[["recency", "frequency", "monetary"]].mean()
    out["segment_label"] = out["cluster_id"].map(
        name_clusters(profile, float(out["recency"].mean()), float(out["frequency"].median())))

    metrics = {"k": k, "silhouette": best["silhouette"], "curves": curves, "customers": int(len(out))}
    return out, metrics


def run_segmentation(db: Session) -> dict:
    """Recompute segments for all customers and store them. Called hourly by the scheduler."""
    rfm = compute_rfm(db)
    if len(rfm) < 10:
        return {"status": "skipped", "reason": "need at least 10 customers with orders"}

    segmented, metrics = cluster_rfm(rfm)
    now = datetime.now()

    db.execute(delete(CustomerSegment))
    db.bulk_insert_mappings(CustomerSegment, [
        {"customer_id": int(cid), "recency": int(r.recency), "frequency": int(r.frequency),
         "monetary": round(float(r.monetary), 2), "cluster_id": int(r.cluster_id),
         "segment_label": r.segment_label, "computed_at": now}
        for cid, r in segmented.iterrows()
    ])
    db.execute(delete(ModelMetric).where(ModelMetric.kind == "segmentation"))
    db.add(ModelMetric(kind="segmentation", key="latest", payload=metrics, computed_at=now))
    db.commit()
    return {"status": "ok", **metrics}


def segment_summary(db: Session) -> list[dict]:
    """Size and average RFM of each segment, best segment first."""
    rows = db.execute(
        select(
            CustomerSegment.segment_label,
            func.count().label("customers"),
            func.avg(CustomerSegment.recency).label("recency"),
            func.avg(CustomerSegment.frequency).label("frequency"),
            func.avg(CustomerSegment.monetary).label("monetary"),
            func.sum(CustomerSegment.monetary).label("revenue"),
        ).group_by(CustomerSegment.segment_label)
    ).all()
    rank = {name: i for i, name in enumerate(DISPLAY_ORDER)}
    rows = sorted(rows, key=lambda r: (rank.get(r.segment_label, 99), -float(r.monetary)))
    total = sum(r.customers for r in rows) or 1
    return [
        {"segment": r.segment_label, "customers": int(r.customers),
         "share": round(100 * r.customers / total, 1),
         "avg_recency_days": round(float(r.recency), 1),
         "avg_frequency": round(float(r.frequency), 2),
         "avg_monetary": round(float(r.monetary), 2),
         "total_revenue": round(float(r.revenue), 2)}
        for r in rows
    ]

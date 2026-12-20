"""Report periods, figures and downloads (report test cases TC11-TC13)."""
import io
from datetime import date, datetime

import pytest
from openpyxl import load_workbook

from reports.builder import comparison_period, pct_change, report_period
from tests.conftest import send_webhook, woo_order


# --------------------------------------------------------------------------- periods
def test_daily_period_is_the_day_itself():
    assert report_period("daily", date(2026, 11, 12)) == (date(2026, 11, 12), date(2026, 11, 12))


@pytest.mark.parametrize("day", [date(2026, 11, 9), date(2026, 11, 12), date(2026, 11, 15)])
def test_weekly_period_is_monday_to_sunday(day):
    assert report_period("weekly", day) == (date(2026, 11, 9), date(2026, 11, 15))


@pytest.mark.parametrize("day, last", [(date(2026, 2, 10), 28), (date(2028, 2, 10), 29), (date(2026, 12, 31), 31)])
def test_monthly_period_is_first_to_last_day(day, last):
    assert report_period("monthly", day) == (day.replace(day=1), day.replace(day=last))


def test_custom_period_needs_a_valid_end():
    assert report_period("custom", date(2026, 7, 1), date(2026, 7, 10)) == (date(2026, 7, 1), date(2026, 7, 10))
    with pytest.raises(ValueError):
        report_period("custom", date(2026, 7, 1))
    with pytest.raises(ValueError):
        report_period("custom", date(2026, 7, 10), date(2026, 7, 1))


def test_comparison_periods():
    assert comparison_period("daily", date(2026, 11, 12), date(2026, 11, 12)) == (date(2026, 11, 5), date(2026, 11, 5))
    assert comparison_period("weekly", date(2026, 11, 9), date(2026, 11, 15)) == (date(2026, 11, 2), date(2026, 11, 8))
    assert comparison_period("monthly", date(2026, 3, 1), date(2026, 3, 31)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert comparison_period("custom", date(2026, 7, 11), date(2026, 7, 20)) == (date(2026, 7, 1), date(2026, 7, 10))


def test_pct_change():
    assert pct_change(150, 100) == 50.0 and pct_change(50, 100) == -50.0
    assert pct_change(10, 0) is None                 # nothing to compare with


# --------------------------------------------------------------------------- through the API
def load(client):
    send_webhook(client, woo_order(1, "a@example.com", when=datetime(2026, 3, 4, 10), lines=[("GRO-001", "Rice", 600.0, 1)]))
    send_webhook(client, woo_order(2, "b@example.com", when=datetime(2026, 3, 11, 15), lines=[("GRO-001", "Rice", 600.0, 2)]))
    send_webhook(client, woo_order(3, "a@example.com", when=datetime(2026, 3, 11, 20), lines=[("ELE-001", "Earbuds", 2000.0, 1)]))


def kpi(report: dict, key: str) -> dict:
    return next(k for k in report["data"]["kpis"] if k["key"] == key)


def test_daily_report_matches_that_days_orders(client, auth):
    load(client)
    report = client.post("/reports", json={"report_type": "daily", "date": "2026-03-11"}, headers=auth).json()
    assert report["start_date"] == report["end_date"] == "2026-03-11"
    assert kpi(report, "revenue")["current"] == 3200.0 and kpi(report, "orders")["current"] == 2
    # Compared with the same weekday one week earlier: 600 -> 3200 = +433.3 %
    assert kpi(report, "revenue")["previous"] == 600.0 and kpi(report, "revenue")["change_pct"] == 433.3
    assert report["data"]["trend_granularity"] == "hour" and len(report["data"]["trend"]) == 24
    assert report["data"]["customers"] == {"new": 1, "returning": 1}


def test_weekly_and_monthly_reports_cover_the_right_dates(client, auth):
    load(client)
    weekly = client.post("/reports", json={"report_type": "weekly", "date": "2026-03-12"}, headers=auth).json()
    assert (weekly["start_date"], weekly["end_date"]) == ("2026-03-09", "2026-03-15")
    assert kpi(weekly, "revenue")["current"] == 3200.0
    monthly = client.post("/reports", json={"report_type": "monthly", "date": "2026-03-20"}, headers=auth).json()
    assert (monthly["start_date"], monthly["end_date"]) == ("2026-03-01", "2026-03-31")
    assert kpi(monthly, "revenue")["current"] == 3800.0 and kpi(monthly, "revenue")["change_pct"] is None


def test_pdf_and_excel_downloads_hold_the_same_figures(client, auth):
    load(client)
    report = client.post("/reports", json={"report_type": "monthly", "date": "2026-03-01"}, headers=auth).json()
    url = f"/reports/{report['report_id']}/download"

    pdf = client.get(url, params={"format": "pdf"}, headers=auth)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 5000

    xlsx = client.get(url, params={"format": "xlsx"}, headers=auth)
    assert xlsx.status_code == 200
    workbook = load_workbook(io.BytesIO(xlsx.content))
    assert workbook.sheetnames == ["Summary", "Trend", "Top products", "Categories", "Regions", "Segments", "Forecast"]
    summary = {row[0]: row[1] for row in workbook["Summary"].iter_rows(min_row=6, values_only=True) if row[0]}
    assert summary["Total revenue"] == 3800.0 and summary["Orders"] == 3
    assert sum(row[1] for row in workbook["Trend"].iter_rows(min_row=2, values_only=True)) == 3800.0


def test_report_for_a_period_without_orders(client, auth):
    report = client.post("/reports", json={"report_type": "daily", "date": "2020-01-01"}, headers=auth).json()
    assert kpi(report, "orders")["current"] == 0
    pdf = client.get(f"/reports/{report['report_id']}/download", headers=auth)
    assert pdf.content.startswith(b"%PDF")


def test_bad_requests_are_rejected(client, auth):
    assert client.post("/reports", json={"report_type": "yearly", "date": "2026-03-01"}, headers=auth).status_code == 422
    assert client.post("/reports", json={"report_type": "custom", "date": "2026-03-01"}, headers=auth).status_code == 422
    assert client.get("/reports/999/download", headers=auth).status_code == 404
    assert client.post("/reports", json={"report_type": "daily", "date": "2026-03-01"}).status_code == 401


def test_generated_reports_are_listed(client, auth):
    load(client)
    for kind in ("daily", "weekly"):
        client.post("/reports", json={"report_type": kind, "date": "2026-03-11"}, headers=auth)
    listed = client.get("/reports", headers=auth).json()
    assert [r["report_type"] for r in listed] == ["weekly", "daily"]       # newest first

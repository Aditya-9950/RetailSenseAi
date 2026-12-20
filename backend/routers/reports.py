"""Generate, list and download analysis reports."""
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth import current_admin
from backend.config import settings
from backend.database import get_db
from backend.models import AdminUser, Report
from reports.builder import REPORT_TYPES, build_report
from reports.export import write_excel, write_pdf

router = APIRouter(prefix="/reports", tags=["Reports"], dependencies=[Depends(current_admin)])

MEDIA = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class ReportRequest(BaseModel):
    report_type: str            # daily | weekly | monthly | custom
    date: date                  # the day, any day of the week / month, or the custom start date
    end_date: date | None = None  # custom reports only


def _meta(r: Report) -> dict:
    return {"report_id": r.report_id, "report_type": r.report_type, "title": r.data.get("title"),
            "start_date": r.start_date, "end_date": r.end_date,
            "created_at": r.created_at.isoformat(timespec="seconds")}


@router.post("")
def generate_report(body: ReportRequest, db: Session = Depends(get_db), admin: AdminUser = Depends(current_admin)):
    """Build the report for the chosen period and save it as PDF and Excel."""
    if body.report_type not in REPORT_TYPES:
        raise HTTPException(422, f"report_type must be one of {', '.join(REPORT_TYPES)}")
    try:
        data = build_report(db, body.report_type, body.date, body.end_date)
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    report = Report(report_type=body.report_type, start_date=date.fromisoformat(data["start_date"]),
                    end_date=date.fromisoformat(data["end_date"]), pdf_path="", xlsx_path="",
                    data=data, created_by=admin.admin_id)
    db.add(report)
    db.flush()                                              # gives us report_id for the file names

    stem = f"report_{report.report_id:05d}_{body.report_type}_{data['start_date']}_to_{data['end_date']}"
    report.pdf_path = str(write_pdf(data, settings.REPORTS_DIR / f"{stem}.pdf"))
    report.xlsx_path = str(write_excel(data, settings.REPORTS_DIR / f"{stem}.xlsx"))
    db.commit()
    return {**_meta(report), "data": data}


@router.get("")
def list_reports(limit: int = Query(30, ge=1, le=200), db: Session = Depends(get_db)):
    """Previously generated reports, newest first."""
    return [_meta(r) for r in db.scalars(select(Report).order_by(Report.report_id.desc()).limit(limit))]


@router.get("/{report_id}")
def get_report(report_id: int, db: Session = Depends(get_db)):
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "Report not found")
    return {**_meta(report), "data": report.data}


@router.get("/{report_id}/download")
def download_report(report_id: int, format: str = Query("pdf", pattern="^(pdf|xlsx)$"),
                    db: Session = Depends(get_db)):
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "Report not found")
    path = Path(report.pdf_path if format == "pdf" else report.xlsx_path)
    if not path.is_file():                                  # file was deleted from disk: rebuild it
        (write_pdf if format == "pdf" else write_excel)(report.data, path)
    return FileResponse(path, media_type=MEDIA[format], filename=path.name)
